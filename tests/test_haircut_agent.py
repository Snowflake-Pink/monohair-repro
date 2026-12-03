"""Offline agent orchestration tests. No API key or network is required."""
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from haircut_agent import AgentSession, MAX_CANDIDATES, tool_schemas


TARGET = {
    "schema_version": "1.0", "asset_id": "synthetic", "template": "bob_plane",
    "target": {"cut_below_nose_mm": 85, "cut_slope": 0},
    "constraints": {"min_keep_length_mm": 20, "preserve_roots": True,
                    "allow_length_increase": False},
}
PARAMS = {"cut_below_nose_mm": 85, "cut_slope": 0, "min_keep_length_mm": 20}


class FakeCore:
    def __init__(self, target_status="pass", constraints_passed=True):
        self.target_status = target_status
        self.constraints_passed = constraints_passed
        self.calls = []
        self.fail_apply = False

    def inspect_asset(self, config_path):
        self.calls.append(("inspect", str(config_path)))
        return {"asset_id": "synthetic", "total_strands": 3}

    def apply_plan(self, config_path, plan, out_dir):
        self.calls.append(("apply", str(config_path), copy.deepcopy(plan), str(out_dir)))
        self.original_config = Path(config_path).read_bytes()
        Path(out_dir).mkdir(parents=True)
        if self.fail_apply:
            raise RuntimeError("mock geometry failure")
        after = Path(out_dir) / "after.hair"
        after.write_bytes(b"synthetic fixture, not a real hair asset")
        plan_path = Path(out_dir) / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        return {"run_dir": str(out_dir), "after_hair": str(after), "plan_path": str(plan_path)}

    def evaluate_run(self, config_path, run_dir, target_path):
        self.calls.append(("evaluate", str(config_path), str(run_dir), str(target_path)))
        assert json.loads(Path(target_path).read_text(encoding="utf-8")) == TARGET
        if Path(config_path).read_bytes() != self.original_config:
            raise ValueError("source asset changed since apply")
        if (Path(run_dir) / "after.hair").read_bytes() != b"synthetic fixture, not a real hair asset":
            raise ValueError("output hash changed since apply")
        metrics = {
            "constraints_passed": self.constraints_passed, "target_status": self.target_status,
            "target_coverage": 1.0, "cut_strands": 2, "total_strands": 3,
            "max_root_displacement_mm": 0.0, "max_length_increase_mm": 0.0,
            "tip_plane_error_mean_mm": 0.0, "tip_plane_error_max_mm": 0.0,
            "protected_strands": int(self.target_status == "partial"),
            "unreachable_strands": int(self.target_status == "partial"),
        }
        (Path(run_dir) / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
        return metrics


class FakeResponses:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(copy.deepcopy(kwargs))
        output = next(self.outputs)
        if isinstance(output, Exception):
            raise output
        return SimpleNamespace(output=output, id=f"resp_{len(self.requests)}", status="completed",
                               usage={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})


def client_for(*outputs):
    return SimpleNamespace(responses=FakeResponses(outputs))


def call(name, args, call_id):
    return {"type": "function_call", "name": name,
            "arguments": json.dumps(args), "call_id": call_id, "id": f"fc_{call_id}"}


@pytest.fixture
def session_factory(tmp_path):
    config = tmp_path / "asset.json"
    config.write_text(json.dumps({"asset_id": "synthetic"}), encoding="utf-8")
    target = tmp_path / "target_source.json"
    target.write_text(json.dumps(TARGET), encoding="utf-8")
    counter = 0

    def factory(**kwargs):
        nonlocal counter
        counter += 1
        options = dict(mode="rules", asset_config=config, target_path=target,
                       request="把头发剪成波波头", out_dir=tmp_path / f"run_{counter}", core=FakeCore())
        options.update(kwargs)
        return AgentSession(**options)
    return factory


def test_rules_uses_only_fixed_target_and_preserves_source(session_factory):
    session = session_factory(request="剪到鼻尖下 120 mm，和 target 冲突")
    source = session.target_source.read_bytes()
    result = session.run()
    assert result["status"] == "completed"
    assert result["mode"] == "rules" and result["api_called"] is False
    assert result["model"] is None
    assert session.target_source.read_bytes() == source
    plan = session.core.calls[1][2]
    assert plan["operations"][0] == {"op": "cut_plane", "region": "all", **PARAMS}
    assert Path(plan["source_target"]) == session.target_path
    instructions = (session.out_dir / "instructions.md").read_text(encoding="utf-8")
    assert "没有调用 Astra" in instructions
    assert "冲突" in instructions
    assert (session.out_dir / "request.txt").read_text(encoding="utf-8").startswith("剪到鼻尖下")


def test_partial_is_never_reported_as_pass(session_factory):
    session = session_factory(core=FakeCore(target_status="partial"))
    result = session.run()
    assert result["status"] == "partial"
    assert result["target_status"] == "partial"
    text = (session.out_dir / "instructions.md").read_text(encoding="utf-8")
    assert "目标仅部分达成" in text
    assert "不能声称所有发梢都达到目标" in text


def test_missing_key_does_not_fall_back_or_generate_hair(session_factory, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    session = session_factory(mode="astra")
    result = session.run()
    assert result["mode"] == "astra" and result["status"] == "failed"
    assert result["api_called"] is False
    assert "OPENAI_API_KEY" in result["error"]
    assert session.core.calls == []
    assert json.loads((session.out_dir / "session.json").read_text(encoding="utf-8"))["status"] == "failed"


def test_astra_preserves_reasoning_and_matching_tool_outputs(session_factory):
    reasoning = {"type": "reasoning", "id": "rs_one", "summary": [], "encrypted_content": "encrypted-fixture"}
    client = client_for(
        [reasoning, call("inspect_asset", {}, "one")],
        [call("apply_cut", PARAMS, "two")],
        [call("evaluate_cut", {"candidate_id": "c01"}, "three")],
        [call("finalize", {"candidate_id": "c01"}, "four")],
    )
    session = session_factory(mode="astra")
    result = session.run(client)
    assert result["status"] == "completed"
    assert result["rounds"] == 4 and result["api_called"] is True
    assert result["usage"] == {"input_tokens": 40, "output_tokens": 20, "total_tokens": 60}
    second_input = client.responses.requests[1]["input"]
    assert reasoning in second_input
    feedback = [item for item in second_input if item.get("type") == "function_call_output"]
    assert feedback[0]["call_id"] == "one"
    assert json.loads(feedback[0]["output"])["ok"] is True
    assert all(request["parallel_tool_calls"] is False for request in client.responses.requests)
    assert all(request["store"] is False for request in client.responses.requests)
    trace = [json.loads(line) for line in (session.out_dir / "agent_trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert trace[1]["event"] == "model_response" and trace[1]["output"][0] == reasoning
    outputs = [event for event in trace if event["event"] == "function_call_output"]
    assert [event["call_id"] for event in outputs] == ["one", "two", "three", "four"]


def test_invalid_arguments_return_error_then_astra_can_recover(session_factory):
    bad = {**PARAMS, "min_keep_length_mm": 1}
    client = client_for(
        [call("inspect_asset", {}, "1")], [call("apply_cut", bad, "2")],
        [call("apply_cut", PARAMS, "3")],
        [call("finalize", {"candidate_id": "c01"}, "4")],
        [call("evaluate_cut", {"candidate_id": "c01"}, "5")],
        [call("finalize", {"candidate_id": "c01"}, "6")],
    )
    session = session_factory(mode="astra")
    assert session.run(client)["status"] == "completed"
    third_input = client.responses.requests[2]["input"]
    error = json.loads(third_input[-1]["output"])
    assert not error["ok"] and "保护长度" in error["error"]
    fifth_input = client.responses.requests[4]["input"]
    assert "尚未 evaluate_cut" in json.loads(fifth_input[-1]["output"])["error"]
    assert len(session.state["candidates"]) == 1


def test_malformed_json_and_unknown_tool_are_feedback_not_execution(session_factory):
    malformed = call("apply_cut", {}, "bad_json")
    malformed["arguments"] = "not json"
    client = client_for([malformed], [call("run_shell", {"command": "anything"}, "unknown")])
    session = session_factory(mode="astra", max_rounds=2)
    result = session.run(client)
    assert result["status"] == "failed" and "轮上限" in result["error"]
    assert not json.loads(client.responses.requests[1]["input"][-1]["output"])["ok"]
    assert session.core.calls == []


def test_candidates_always_use_same_original_asset_and_cap_at_five(session_factory):
    session = session_factory()
    session.initialize()
    assert session.execute_tool("inspect_asset", {})["ok"]
    for index in range(MAX_CANDIDATES):
        result = session.execute_tool("apply_cut", {**PARAMS, "cut_below_nose_mm": 80 + index})
        assert result["ok"]
        assert result["candidate_id"] == f"c{index + 1:02d}"
    assert not session.execute_tool("apply_cut", PARAMS)["ok"]
    applies = [call for call in session.core.calls if call[0] == "apply"]
    assert len({call[1] for call in applies}) == 1
    assert len({call[3] for call in applies}) == MAX_CANDIDATES


def test_failed_generation_is_recorded_and_candidate_id_is_not_reused(session_factory):
    session = session_factory()
    session.initialize()
    session.execute_tool("inspect_asset", {})
    session.core.fail_apply = True
    assert not session.execute_tool("apply_cut", PARAMS)["ok"]
    assert session.state["candidates"]["c01"]["status"] == "failed"
    session.core.fail_apply = False
    assert session.execute_tool("apply_cut", PARAMS)["candidate_id"] == "c02"


@pytest.mark.parametrize("constraints_passed,target_status", [(False, "pass"), (True, "fail")])
def test_invalid_candidate_cannot_finalize(session_factory, constraints_passed, target_status):
    session = session_factory(core=FakeCore(constraints_passed=constraints_passed, target_status=target_status))
    result = session.run()
    assert result["status"] == "failed" and result["selected_candidate"] is None


def test_modified_fixed_target_stops_evaluation(session_factory):
    session = session_factory()
    session.initialize()
    session.execute_tool("inspect_asset", {})
    session.execute_tool("apply_cut", PARAMS)
    session.target_path.write_text("{}", encoding="utf-8")
    error = session.execute_tool("evaluate_cut", {"candidate_id": "c01"})
    assert not error["ok"] and "目标文件发生改变" in error["error"]


@pytest.mark.parametrize("changed_file", ["target", "after", "source"])
def test_finalize_rechecks_target_and_results_after_evaluate(session_factory, changed_file):
    session = session_factory()
    session.initialize()
    session.execute_tool("inspect_asset", {})
    generated = session.execute_tool("apply_cut", PARAMS)
    assert session.execute_tool("evaluate_cut", {"candidate_id": "c01"})["ok"]
    path = {"target": session.target_path, "after": Path(generated["after_hair"]),
            "source": session.asset_config}[changed_file]
    path.write_bytes(b"changed after evaluation")
    error = session.execute_tool("finalize", {"candidate_id": "c01"})
    assert not error["ok"]
    assert session.state["selected_candidate"] is None


def test_finalize_uses_new_metrics_instead_of_cached_pass(session_factory):
    session = session_factory()
    session.initialize()
    session.execute_tool("inspect_asset", {})
    session.execute_tool("apply_cut", PARAMS)
    assert session.execute_tool("evaluate_cut", {"candidate_id": "c01"})["metrics"]["constraints_passed"]
    session.core.constraints_passed = False
    error = session.execute_tool("finalize", {"candidate_id": "c01"})
    assert not error["ok"]
    assert session.state["candidates"]["c01"]["metrics"]["constraints_passed"] is False
    assert session.state["selected_candidate"] is None


def test_api_error_persists_real_failure_and_redacts_secret(session_factory):
    session = session_factory(mode="astra")
    session.secret = "sk-testsecret0123456789"
    client = client_for(RuntimeError("mock API failure: sk-testsecret0123456789"))
    result = session.run(client)
    assert result["status"] == "failed" and result["api_called"] is True
    assert result["selected_candidate"] is None
    for name in ("session.json", "agent_trace.jsonl", "instructions.md"):
        text = (session.out_dir / name).read_text(encoding="utf-8")
        assert "sk-testsecret0123456789" not in text
        assert "REDACTED_API_KEY" in text


def test_strict_schema_has_no_arbitrary_file_or_command_tools():
    schemas = tool_schemas()
    assert {schema["name"] for schema in schemas} == {"inspect_asset", "apply_cut", "evaluate_cut", "finalize"}
    for schema in schemas:
        assert schema["type"] == "function" and schema["strict"] is True
        assert schema["parameters"]["additionalProperties"] is False
        assert set(schema["parameters"]["required"]) == set(schema["parameters"]["properties"])


@pytest.mark.parametrize("invalid", [
    {**PARAMS, "cut_slope": float("nan")},
    {**PARAMS, "cut_below_nose_mm": True},
    {**PARAMS, "min_keep_length_mm": 0},
    {**PARAMS, "extra": "forbidden"},
])
def test_runtime_parameter_validation_rejects_unsafe_values(session_factory, invalid):
    session = session_factory()
    session.initialize()
    session.execute_tool("inspect_asset", {})
    # JSON logs must remain standards compliant even for malformed NaN arguments.
    result = session.execute_tool("apply_cut", invalid)
    assert not result["ok"]
    assert session.state["candidates"] == {}


def test_existing_output_directory_is_preserved(session_factory, tmp_path):
    out = tmp_path / "already_exists"
    out.mkdir()
    marker = out / "keep.txt"
    marker.write_text("original", encoding="utf-8")
    with pytest.raises(FileExistsError):
        session_factory(out_dir=out)
    assert marker.read_text(encoding="utf-8") == "original"
