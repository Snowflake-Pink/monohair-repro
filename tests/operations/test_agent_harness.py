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
