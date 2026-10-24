"""Offline checks for the scripted Agent exercise, using real AgentSession dispatch.

The tiny injected geometry core makes observed tool outcomes controllable. It
does not impersonate a model or claim that its fixture is a real hair asset.
"""
from __future__ import annotations

import builtins
import copy
import json
import os
from pathlib import Path
import socket
import sys
import urllib.request

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from haircut_agent import AgentSession
from haircut_simulate_agent import run_simulation


TARGET = {
    "schema_version": "1.0", "asset_id": "synthetic", "template": "bob_soft",
    "target": {"cut_below_nose_mm": 105, "cut_slope": .18,
               "softness_mm": 10, "seed": 23},
    "constraints": {"min_keep_length_mm": 30, "allow_length_increase": False,
                    "preserve_roots": True},
}
FIRST = {"cut_below_nose_mm": 125, "cut_slope": .08, "min_keep_length_mm": 30}
SECOND = {"cut_below_nose_mm": 105, "cut_slope": .18, "min_keep_length_mm": 30}
FIXTURE_BYTES = b"small orchestration fixture; not a real .hair file"


def outcome(status="pass", constraints=True, **updates):
    metrics = {
        "constraints_passed": constraints, "target_status": status,
        "target_coverage": 0.25 if status == "fail" else 1.0,
        "target_reachable_strands": 4, "target_matched_strands": 1 if status == "fail" else 4,
        "total_strands": 8, "cut_strands": 4, "protected_strands": 0,
        "unreachable_strands": 0, "no_crossing_strands": 4,
        "max_root_displacement_mm": 0.0, "max_length_increase_mm": 0.0,
        "min_keep_violations": 0, "prefix_violations": 0,
        "endpoint_violations": 0, "operation_violations": 0,
        "tip_target_error_mean_mm": 12.0 if status == "fail" else 0.00003,
        "tip_target_error_max_mm": 25.0 if status == "fail" else 0.00005,
        "tip_plane_error_mean_mm": 12.0 if status == "fail" else 3.0,
        "tip_plane_error_max_mm": 25.0 if status == "fail" else 9.0,
    }
    metrics.update(updates)
    return metrics


class FakeCore:
    """Return one supplied real-tool-style result per evaluation, including finalize."""

    def __init__(self, *evaluations):
        self.evaluations = list(evaluations) or [outcome()]
        self.calls = []
        self.evaluation_index = 0
        self.original_config = None

    def inspect_asset(self, config_path):
        self.calls.append(("inspect", str(config_path)))
        self.original_config = Path(config_path).read_bytes()
        return {"asset_id": "synthetic", "strands": 8, "points": 32,
                "units": "m", "finite_coordinates": True,
                "length_mm": {"min": 5, "median": 100, "max": 300}}

    def apply_plan(self, config_path, plan, out_dir):
        self.calls.append(("apply", str(config_path), copy.deepcopy(plan), str(out_dir)))
        assert Path(config_path).read_bytes() == self.original_config
        Path(out_dir).mkdir(parents=True, exist_ok=False)
        after = Path(out_dir) / "after.hair"
        after.write_bytes(FIXTURE_BYTES)
        plan_path = Path(out_dir) / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        return {"run_dir": str(out_dir), "after_hair": str(after),
                "plan_path": str(plan_path), "cut_strands": 4,
                "total_strands": 8, "protected_strands": 0,
                "unreachable_strands": 0}

    def evaluate_run(self, config_path, run_dir, target_path):
        self.calls.append(("evaluate", str(config_path), str(run_dir), str(target_path)))
        assert Path(config_path).read_bytes() == self.original_config
        assert json.loads(Path(target_path).read_text(encoding="utf-8")) == TARGET
        assert (Path(run_dir) / "after.hair").read_bytes() == FIXTURE_BYTES
        index = min(self.evaluation_index, len(self.evaluations) - 1)
        self.evaluation_index += 1
        result = self.evaluations[index]
        if isinstance(result, Exception):
            raise result
        metrics = copy.deepcopy(result)
        (Path(run_dir) / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
        return metrics


@pytest.fixture
def exercise(tmp_path):
    config = tmp_path / "asset.json"
    config.write_text(json.dumps({"asset_id": "synthetic"}), encoding="utf-8")
    target = tmp_path / "target_source.json"
    target.write_text(json.dumps(TARGET), encoding="utf-8")
    original_target = target.read_bytes()
    scenario = {
        "schema_version": "1.0", "id": "synthetic_soft_front_longer",
        "asset_config": str(config), "target": str(target),
        "request": "保留卷曲，剪成前略长后略短的柔和短发。被剪短的发丝至少留 30 mm。",
        "planning_source": "assistant_authored_simulation",
        "candidates": [
            {"label": "先试较保守长度", "reason": "先运行工具，再以固定目标反馈决定下一步。",
             "parameters": copy.deepcopy(FIRST)},
            {"label": "按目标调整", "reason": "仅当真实目标检查失败时执行。",
             "parameters": copy.deepcopy(SECOND)},
        ],
    }
    scenario_path = tmp_path / "scenario.json"
    output = tmp_path / "result"

    def execute(core=None, changes=None):
        value = copy.deepcopy(scenario)
        if changes:
            changes(value)
        scenario_path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        result = run_simulation(scenario_path, output, core=core or FakeCore())
        assert target.read_bytes() == original_target
        return result

    return execute, scenario, scenario_path, output, config, target


def tool_names(output):
    traces = list(output.rglob("agent_trace.jsonl"))
    assert len(traces) == 1, "the simulation should use one real AgentSession trace"
    events = [json.loads(line) for line in traces[0].read_text(encoding="utf-8").splitlines()]
    return [event["name"] for event in events if event["event"] == "tool_result"]


def assert_offline(result):
    assert result["mode"] == "scripted_agent_simulation"
    assert result["model_calls"] == 0
    assert result["api_called"] is False


def test_target_failure_really_drives_second_candidate_and_finalize(exercise):
    execute, _, _, output, config, target = exercise
    core = FakeCore(outcome("fail"), outcome(), outcome())
    result = execute(core)
    assert_offline(result)
    assert result["status"] == "completed" and result["selected_candidate"] == "c02"
    assert Path(result["after_hair"]).read_bytes() == FIXTURE_BYTES
    assert set(result["candidates"]) == {"c01", "c02"}
    assert result["candidates"]["c01"]["metrics"]["target_status"] == "fail"
    assert result["candidates"]["c02"]["metrics"]["target_status"] == "pass"
    assert tool_names(output) == ["inspect_asset", "apply_cut", "evaluate_cut",
                                  "apply_cut", "evaluate_cut", "finalize"]
    assert [call[0] for call in core.calls] == ["inspect", "apply", "evaluate",
                                              "apply", "evaluate", "evaluate"]
    applies = [call for call in core.calls if call[0] == "apply"]
    assert [call[1] for call in applies] == [str(config), str(config)]
    assert len({call[3] for call in applies}) == 2
    assert result["steps"], "planned decisions and observed feedback should remain reviewable"
    for call, parameters in zip(applies, (FIRST, SECOND)):
        plan = call[2]
        assert plan["operations"][0] == {
            "op": "cut_soft", "region": "all", **parameters, "softness_mm": 10, "seed": 23}
        assert Path(plan["source_target"]) != target
        assert json.loads(Path(plan["source_target"]).read_text(encoding="utf-8")) == TARGET
    summaries = list(output.rglob("summary.json"))
    assert summaries and any(json.loads(path.read_text(encoding="utf-8"))["status"] == "completed"
                             for path in summaries)


def test_first_pass_stops_without_running_preplanned_second_candidate(exercise):
    execute, _, _, output, _, _ = exercise
    core = FakeCore(outcome(), outcome())
    result = execute(core)
    assert result["status"] == "completed" and result["selected_candidate"] == "c01"
    assert set(result["candidates"]) == {"c01"}
    assert sum(call[0] == "apply" for call in core.calls) == 1
    assert tool_names(output) == ["inspect_asset", "apply_cut", "evaluate_cut", "finalize"]


def test_constraint_failure_stops_even_if_target_claims_pass(exercise):
    execute, _, _, output, _, _ = exercise
    core = FakeCore(outcome("pass", constraints=False))
    result = execute(core)
    assert_offline(result)
    assert result["status"] == "failed" and result["selected_candidate"] is None
    assert sum(call[0] == "apply" for call in core.calls) == 1
    assert "finalize" not in tool_names(output)
    assert result["candidates"]["c01"]["metrics"]["constraints_passed"] is False


def test_partial_keeps_real_protected_and_unreachable_counts(exercise):
    execute, _, _, output, _, _ = exercise
    partial = outcome("partial", protected_strands=2, unreachable_strands=3)
    result = execute(FakeCore(partial, partial))
    assert_offline(result)
    assert result["status"] == "partial" and result["selected_candidate"] == "c01"
    metrics = result["candidates"]["c01"]["metrics"]
    assert metrics["target_status"] == "partial"
    assert metrics["protected_strands"] == 2 and metrics["unreachable_strands"] == 3
    assert tool_names(output)[-1] == "finalize"
    assert len(result["candidates"]) == 1


def test_all_valid_geometry_candidates_can_fail_target_without_finalize(exercise):
    execute, _, _, output, _, _ = exercise
    result = execute(FakeCore(outcome("fail"), outcome("fail")))
    assert result["status"] == "failed" and result["selected_candidate"] is None
    assert len(result["candidates"]) == 2
    assert "finalize" not in tool_names(output)
    assert all(item["metrics"]["target_status"] == "fail"
               for item in result["candidates"].values())


def test_unknown_target_status_is_failure_not_permission_to_continue(exercise):
    execute, _, _, output, _, _ = exercise
    core = FakeCore(outcome("unrecognised"))
    result = execute(core)
    assert result["status"] == "failed" and result["selected_candidate"] is None
    assert sum(call[0] == "apply" for call in core.calls) == 1
    assert "finalize" not in tool_names(output)


@pytest.mark.parametrize("final_outcome", [
    RuntimeError("mock output changed during final verification"),
    outcome("pass", constraints=False),
    outcome("fail"),
])
def test_finalize_uses_fresh_result_and_cannot_trust_cached_pass(exercise, final_outcome):
    execute, _, _, output, _, _ = exercise
    core = FakeCore(outcome(), final_outcome)
    result = execute(core)
    assert result["status"] == "failed" and result["selected_candidate"] is None
    assert core.evaluation_index == 2
    assert tool_names(output)[-1] == "finalize"
    assert "error" in result


def test_simulation_never_uses_sdk_network_keys_or_session_run(exercise, monkeypatch):
    execute, _, _, _, _, _ = exercise
    original_import = builtins.__import__

    def offline_import(name, *args, **kwargs):
        if name == "openai" or name.startswith("openai."):
            pytest.fail("the scripted simulation must not import a model SDK")
        return original_import(name, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("the scripted simulation must not access networking or model execution")

    environment_type = type(os.environ)
    original_get = environment_type.get

    def guarded_get(self, key, default=None):
        if key == "OPENAI_API_KEY":
            pytest.fail("offline simulation must not read API credentials")
        return original_get(self, key, default)

    monkeypatch.setattr(builtins, "__import__", offline_import)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(environment_type, "get", guarded_get)
    monkeypatch.setattr(AgentSession, "run", forbidden)
    monkeypatch.setattr(AgentSession, "run_astra", forbidden)
    result = execute(FakeCore(outcome(), outcome()))
    assert result["status"] == "completed"
    assert_offline(result)


def test_candidate_cannot_lower_frozen_minimum_protection(exercise):
    execute, _, _, output, _, _ = exercise
    core = FakeCore()

    def lower_minimum(value):
        value["candidates"][0]["parameters"]["min_keep_length_mm"] = 29

    try:
        result = execute(core, lower_minimum)
    except ValueError:
        assert not output.exists(), "invalid scene validation should precede output creation"
    else:
        assert result["status"] == "failed" and result["selected_candidate"] is None
    assert not any(call[0] == "apply" for call in core.calls)


@pytest.mark.parametrize("mutation", [
    lambda value: value.update(schema_version="999"),
    lambda value: value.update(planning_source="pretend_model_output"),
    lambda value: value.update(candidates=[]),
    lambda value: value.update(candidates=[copy.deepcopy(value["candidates"][0])] * 6),
    lambda value: value["candidates"][0]["parameters"].update(unapproved_tool_argument=1),
])
def test_invalid_scenario_rejected_before_any_output_or_geometry(exercise, mutation):
    execute, _, _, output, _, _ = exercise
    core = FakeCore()
    with pytest.raises(ValueError):
        execute(core, mutation)
    assert not output.exists()
    assert core.calls == []


def test_existing_output_is_preserved_and_rejected_before_geometry(exercise):
    execute, _, _, output, _, _ = exercise
    output.mkdir()
    marker = output / "keep.txt"
    marker.write_text("previous user result", encoding="utf-8")
    core = FakeCore()
    with pytest.raises(FileExistsError):
        execute(core)
    assert marker.read_text(encoding="utf-8") == "previous user result"
    assert core.calls == []
