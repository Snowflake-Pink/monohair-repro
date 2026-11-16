import json
import subprocess
import sys

from jsonschema import Draft202012Validator
import numpy as np
import pytest

from hair_ops import io
from hair_ops.agent import (AssistantTurn, Limits, ModelPolicy, PlanningSession, ReplayPolicy, ScriptedPolicy, SessionError,
                            ToolCall, run_session)
from hair_ops.agent.tools import TOOLS
from hair_ops.model import load_asset
from hair_ops.plan import validate_plan
from hair_ops.planner import LengthTarget
from planner_assets import make_dome, plan_of

TRUTH = [{"id": "a", "type": "cut_plane", "height_below_nose_mm": 90, "slope": -.1},
         {"id": "c", "type": "cut_length", "length_mm": 120, "selection": {"regions": ["front"]}}]


@pytest.fixture(scope="module")
def dome(tmp_path_factory):
    asset = make_dome(tmp_path_factory.mktemp("agent"))
    asset["state"] = load_asset(asset["config"], asset["root"])
    asset["target"] = LengthTarget.from_plan(asset["state"], plan_of("dome", *TRUTH))
    asset["count"] = 0
    return asset


def open_session(dome, **kw):
    dome["count"] += 1
    return PlanningSession(dome["config"], dome["target"], dome["root"] / f"session{dome['count']}", root=dome["root"],
                           state=dome["state"], **kw)


def events(session):
    return [json.loads(line) for line in (session.out / "trace.jsonl").read_text(encoding="utf-8").splitlines()]


def test_scripted_policy_plans_verifies_and_finalizes(dome):
    session = open_session(dome, request="前面剪短一些")
    report = run_session(session, ScriptedPolicy(verify_full=True))
    assert report["status"] == "finalized" and report["target_status"] == "pass"
    assert report["model_calls"] == 0 and report["api_called"] is False and report["full_verifications"] == 1
    assert report["final_metrics"]["mean_abs_mm"] < .05 and report["final_metrics_full"]["mean_abs_mm"] < .05
    final = io.read_json(session.out / "final/report.json")
    assert final["full_verification"]["files_verified"] and final["full_verification"]["forward_model_max_diff_mm"] < 1e-3
    assert final["full_verification"]["compared_strands"] == dome["state"].count
    validate_plan(io.read_json(session.out / "final/plan.json"))
    assert "## 第 2 步" in (session.out / "final/operation_sheet.md").read_text(encoding="utf-8")
    names = [e["name"] for e in events(session) if e["event"] == "tool_call"]
    assert names == ["inspect_asset", "inspect_target", "propose_plan", "evaluate_plan", "verify_full", "finalize"]
    assert io.read_json(session.out / "session.json")["status"] == "finalized"
    with pytest.raises(SessionError):
        session.call("inspect_asset")                                   # a finalized session accepts nothing more


def test_policy_mistakes_come_back_as_results(dome):
    session = open_session(dome)
    assert session.call("cut_everything")["error_type"] == "ValueError"
    assert "max_steps" in session.call("propose_plan", {"max_steps": 99})["error"]
    assert not session.call("propose_plan", {"path": "/etc/passwd"})["ok"]
    assert "没有候选方案" in session.call("evaluate_plan", {"candidate": "c07"})["error"]
    first = session.call("propose_plan")
    assert first["ok"] and first["candidate"] == "c01" and first["target_status"] == "pass"
    assert "evaluate_plan" in session.call("finalize", {"candidate": "c01", "summary": "x"})["error"]
    assert session.status == "running" and session.tool_calls == 6
    failed = [e for e in events(session) if e["event"] == "tool_result" and not e["result"]["ok"]]
    assert len(failed) == 5


def test_edits_make_new_candidates_and_overcut_cannot_be_finalized(dome):
    session = open_session(dome)
    base = session.call("propose_plan")
    level = next(s["id"] for s in base["steps"] if s["operation"]["type"] == "cut_plane")
    shorter = session.call("edit_plan", {"base_candidate": "c01", "edits": [{"action": "set", "step": level, "changes": {"height_below_nose_mm": 40}}]})
    assert shorter["candidate"] == "c02" and not shorter["constraints_passed"] and shorter["metrics"]["too_short_fraction"] > .5
    assert session.candidate("c01").plan["operations"] == [s["operation"] for s in base["steps"]]       # the base is untouched
    session.call("evaluate_plan", {"candidate": "c02"})
    refused = session.call("finalize", {"candidate": "c02", "summary": "x"})
    assert not refused["ok"] and "过短" in refused["error"] and session.status == "running"
    removed = session.call("edit_plan", {"base_candidate": "c01", "edits": [{"action": "remove", "step": level}]})
    assert removed["operations"] == base["operations"] - 1 and removed["target_status"] == "partial"
    added = session.call("edit_plan", {"base_candidate": removed["candidate"], "edits": [
        {"action": "add", "operation": {"type": "cut_plane", "height_below_nose_mm": 90, "slope": -.1}}]})
    assert added["ok"] and added["metrics"]["mean_abs_mm"] < .05 and added["steps"][-1]["id"] == "e01"
    assert "is not valid" in session.call("edit_plan", {"base_candidate": "c01", "edits": [{"action": "add", "operation": {"type": "shave"}}]})["error"]
    perm = {"type": "perm", "rod_diameter_mm": 20, "time_s": 600}
    assert "cut operations only" in session.call("edit_plan", {"base_candidate": "c01", "edits": [{"action": "add", "operation": perm}]})["error"]
    assert "没有步骤" in session.call("edit_plan", {"base_candidate": "c01", "edits": [{"action": "remove", "step": "nope"}]})["error"]
    assert list(session.candidates) == ["c01", "c02", "c03", "c04"]


def test_budgets_are_enforced(dome):
    session = open_session(dome, limits=Limits(max_tool_calls=4, max_candidates=1, max_full_verifications=0))
    assert session.call("propose_plan")["ok"]
    assert session.call("propose_plan")["error_type"] == "limit"
    assert session.call("verify_full", {"candidate": "c01"})["error_type"] == "limit"
    session.call("inspect_asset")
    with pytest.raises(SessionError):
        session.call("inspect_asset")
    assert session.status == "aborted" and "上限" in session.report()["abort_reason"]


def test_refinement_focuses_on_the_worst_area(dome):
    session = open_session(dome)
    solved = session.call("propose_plan")
    uniform = next(s["id"] for s in solved["steps"] if s["operation"]["type"] == "cut_length")
    session.call("edit_plan", {"base_candidate": "c01", "edits": [{"action": "remove", "step": uniform}]})
    checked = session.call("evaluate_plan", {"candidate": "c02"})
    assert checked["target_status"] == "partial" and checked["worst"][0]["region"] == "front"
    assert checked["by_region"]["front"]["too_long_fraction"] > .5 and checked["by_region"]["back"]["too_long_fraction"] == 0
    cell = checked["worst"][0]
    refined = session.call("propose_plan", {"base_candidate": "c02", "focus": {"regions": [cell["region"]]}})
    assert refined["ok"] and refined["operations"] == 2 and refined["target_status"] == "pass"
    assert refined["steps"][0]["operation"] == checked["steps"][0]["operation"] and cell["too_long_mean_mm"] > 5
    nothing = session.call("propose_plan", {"base_candidate": refined["candidate"]})
    assert not nothing["ok"] and "没有找到" in nothing["error"]


class FakeAdapter:
    """Stands in for a model provider: replies with prepared turns and records what it was sent."""
    name = "fake-model"

    def __init__(self, turns):
        self.turns, self.seen = list(turns), []

    def complete(self, *, instructions, messages, tools):
        self.seen.append({"instructions": instructions, "messages": json.loads(json.dumps(messages)), "tools": tools})
        return self.turns.pop(0)


def turn(*calls, text=""):
    return AssistantTurn(text, [ToolCall(f"call{i}", name, arguments) for i, (name, arguments) in enumerate(calls)])


def test_model_policy_runs_the_tool_loop(dome):
    adapter = FakeAdapter([turn(("inspect_asset", {}), ("inspect_target", {}), text="先看资产和目标"),
                           turn(("propose_plan", {"max_steps": 4})),
                           turn(("finalize", {"candidate": "c01", "summary": "直接定稿"})),          # too early: comes back as an error
                           turn(("evaluate_plan", {"candidate": "c01"})),
                           turn(("finalize", {"candidate": "c01", "summary": "两步完成，仅静态几何。"}))])
    session = open_session(dome, request="前面剪短一些")
    report = run_session(session, ModelPolicy(adapter))
    assert report["status"] == "finalized" and report["model_calls"] == 5 and report["api_called"] and report["model"] == "fake-model"
    assert adapter.seen[0]["messages"] == [{"role": "user", "content": json.dumps(session.brief(), ensure_ascii=False)}]
    assert [t["name"] for t in adapter.seen[0]["tools"]] == list(TOOLS) and "宁可多留" in adapter.seen[0]["instructions"]
    replies = [m for m in adapter.seen[3]["messages"] if m["role"] == "tool"]
    assert [m["name"] for m in replies] == ["inspect_asset", "inspect_target", "propose_plan", "finalize"]
    assert json.loads(replies[-1]["content"])["ok"] is False and replies[0]["tool_call_id"] == "call0"
    assert [e["event"] for e in events(session)].count("model_turn") == 5


def test_model_that_stops_or_loops_is_recorded_as_aborted(dome):
    quiet = open_session(dome)
    assert run_session(quiet, ModelPolicy(FakeAdapter([turn(text="我觉得不用剪")])))["status"] == "aborted"
    assert "没有定稿" in quiet.report()["abort_reason"]
    looping = open_session(dome)
    report = run_session(looping, ModelPolicy(FakeAdapter([turn(("inspect_asset", {}))] * 3), max_rounds=3))
    assert report["status"] == "aborted" and "3 轮" in report["abort_reason"] and report["final_candidate"] is None


def test_replay_reproduces_a_recorded_run(dome):
    original = open_session(dome)
    run_session(original, ScriptedPolicy())
    again = open_session(dome)
    report = run_session(again, ReplayPolicy(original.out / "trace.jsonl"))
    assert report["status"] == "finalized"
    assert io.read_json(again.out / "final/plan.json") == io.read_json(original.out / "final/plan.json")


def test_tool_specs_are_neutral_json_schema_and_examples_are_valid_operations(dome):
    for spec, _ in TOOLS.values():
        assert set(spec) == {"name", "description", "input_schema"}
        Draft202012Validator.check_schema(spec["input_schema"])
        assert spec["input_schema"]["additionalProperties"] is False
    session = open_session(dome)
    asset = session.call("inspect_asset")
    for technique in asset["techniques"]:
        validate_plan(plan_of("dome", {"id": "x", **technique["example_operation"]}))
    target = session.call("inspect_target")
    assert 0 < target["needs_cut_fraction"] < 1 and {row["region"] for row in target["grid"]} == {"front", "back", "left", "right"}
    json.dumps([asset, target], allow_nan=False)


def test_partial_target_and_cli(dome, tmp_path):
    some = np.sort(np.random.default_rng(0).choice(dome["target"].strand_ids[:360], 200, replace=False))
    LengthTarget(some, dome["target"].keep_length_m[some]).save(tmp_path / "target.npz")
    command = [sys.executable, "-m", "hair_ops.agent", "run", "--asset-config", str(dome["config"]), "--root", str(dome["root"]),
               "--target", str(tmp_path / "target.npz"), "--out", str(tmp_path / "session"), "--verify-full"]
    done = subprocess.run(command, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    report = json.loads(done.stdout)
    assert report["status"] == "finalized" and report["sampled_strands"] == 200 and report["final_metrics_full"]["strands"] == 200
    listed = json.loads(subprocess.run([sys.executable, "-m", "hair_ops.agent", "tools"], capture_output=True, text=True).stdout)
    assert [t["name"] for t in listed["tools"]] == list(TOOLS) and listed["instructions"]
    assert subprocess.run(command, capture_output=True, text=True).returncode == 1                  # the session directory is kept


def mcp_target(dome, tmp_path):
    path = tmp_path / "target.npz"
    np.savez(path, strand_ids=dome["target"].strand_ids, keep_length_m=dome["target"].keep_length_m)
    return path


def test_edit_plan_can_start_from_an_empty_plan(dome):
    session = open_session(dome, limits=Limits(max_plan_steps=1))
    first = session.call("edit_plan", {"edits": [{"action": "add", "operation": TRUTH[0]}]})
    assert first["ok"] and first["operations"] == 1
    validate_plan(session.candidate(first["candidate"]).plan)
    more = session.call("edit_plan", {"base_candidate": first["candidate"], "edits": [{"action": "add", "operation": TRUTH[1]}]})
    assert not more["ok"] and "上限" in more["error"]


def test_mcp_server_serves_only_the_whitelisted_tools(dome, tmp_path):
    import io as text_io
    from hair_ops.agent import mcp_server
    args = mcp_server.parser().parse_args(["--asset-config", str(dome["config"]), "--target", str(mcp_target(dome, tmp_path)),
                                           "--out", str(tmp_path / "s"), "--root", str(dome["root"]), "--max-plan-steps", "1",
                                           "--tools", "inspect_asset,edit_plan,evaluate_plan,finalize", "--client-label", "test-client"])
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "propose_plan", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "edit_plan", "arguments": {"edits": [{"action": "add", "operation": TRUTH[0]}]}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "evaluate_plan", "arguments": {"candidate": "c01"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "resources/list"}]
    out = text_io.StringIO()
    mcp_server.serve(args, [json.dumps(r) + "\n" for r in requests] + ["not json\n"], out)
    replies = {r["id"]: r for r in map(json.loads, out.getvalue().splitlines())}
    assert set(replies) == {1, 2, 3, 4, 5, 6, None}                     # no reply to the notification
    tools = replies[2]["result"]["tools"]
    assert [t["name"] for t in tools] == ["inspect_asset", "edit_plan", "evaluate_plan", "finalize"]
    for spec in tools:
        Draft202012Validator.check_schema(spec["inputSchema"])
    def payload(i):
        return replies[i]["result"]["isError"], json.loads(replies[i]["result"]["content"][0]["text"])
    assert payload(3)[0] and "propose_plan" in payload(3)[1]["error"]
    assert payload(4) == (False, payload(4)[1]) and payload(4)[1]["candidate"] == "c01"
    assert not payload(5)[0] and payload(5)[1]["metrics"]["mean_abs_mm"] >= 0
    assert replies[6]["error"]["code"] == -32601 and replies[None]["error"]["code"] == -32700
    report = io.read_json(tmp_path / "s" / "session.json")
    assert report["status"] == "aborted" and report["model"] == "test-client" and report["tool_calls"] == 2


FAKE_CLAUDE = r'''
import json, subprocess, sys
argv = sys.argv[1:]
config = json.load(open(argv[argv.index("--mcp-config") + 1]))["mcpServers"]["hair"]
import os
server = subprocess.Popen([config["command"], *config["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          env={**os.environ, **config["env"]})
def rpc(i, method, params):
    server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n"); server.stdin.flush()
    return json.loads(server.stdout.readline())["result"]
rpc(0, "initialize", {"protocolVersion": "2025-06-18"})
names = [t["name"] for t in rpc(1, "tools/list", {})["tools"]]
calls = [("inspect_asset", {}), ("edit_plan", {"edits": [{"action": "add", "operation": {"type": "cut_plane", "height_below_nose_mm": 90, "slope": -0.1}}]}),
         ("evaluate_plan", {"candidate": "c01"}), ("finalize", {"candidate": "c01", "summary": "测试"})]
for k, (name, arguments) in enumerate(calls):
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__hair__" + name, "input": arguments}]}}))
    rpc(10 + k, "tools/call", {"name": name, "arguments": arguments})
server.stdin.close(); server.wait()
print(json.dumps({"type": "result", "result": "完成 " + ",".join(names), "num_turns": 5, "total_cost_usd": 0.0, "is_error": False,
                  "modelUsage": {"fake-model": {}}}))
'''


def test_claude_code_runner_drives_the_session_through_the_mcp_server(dome, tmp_path):
    from hair_ops.agent import claude_code
    fake = tmp_path / "fake_claude"
    fake.write_text(f"#!{sys.executable}\n" + FAKE_CLAUDE)
    fake.chmod(0o755)
    import argparse
    record = claude_code.run(argparse.Namespace(
        asset_config=str(dome["config"]), target=str(mcp_target(dome, tmp_path)), out=str(tmp_path / "run"), root=str(dome["root"]),
        model="fake", mode="design", request="一步", max_plan_steps=1, max_candidates=4, max_tool_calls=10, sample_strands=4000,
        server_prefix="", claude=str(fake), timeout=300., max_budget_usd=0.))
    assert record["exit_code"] == 0 and record["models"] == ["fake-model"]
    assert record["tool_uses"] == {"inspect_asset": 1, "edit_plan": 1, "evaluate_plan": 1, "finalize": 1}
    assert record["final_text"] == "完成 inspect_asset,inspect_target,edit_plan,evaluate_plan,finalize"   # design mode: no solver
    session = record["session"]
    assert session["status"] == "finalized" and session["model"] == "claude-code:fake" and session["final_candidate"] == "c01"
    command = io.read_json(tmp_path / "run" / "command.json")["argv"]
    assert command[command.index("--tools") + 1] == "" and command[command.index("--allowedTools") + 1] == "mcp__hair"
