"""Offline regressions for keeping a fixed region across planning and tool calls."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import haircut_agent as agent
import haircut_planner as planner
import haircut_simulate_agent as simulation
import haircut_tool as core


PARAMS = {"cut_below_nose_mm": 105, "cut_slope": .18, "min_keep_length_mm": 30}


def fixed_target(region="back", template="bob_soft"):
    geometry = {k: PARAMS[k] for k in ("cut_below_nose_mm", "cut_slope")}
    if template == "bob_soft":
        geometry.update(softness_mm=10, seed=23)
    return {"schema_version": "1.0", "asset_id": "regional_fixture", "template": template,
            "region": region, "target": geometry,
            "constraints": {"min_keep_length_mm": 30, "preserve_roots": True,
                            "allow_length_increase": False}}


def write(path, value):
    Path(path).write_text(json.dumps(value), encoding="utf-8")


class RecordedCore:
    def __init__(self):
        self.plans = []

    def inspect_asset(self, config):
        return {"asset_id": "regional_fixture", "total_strands": 4}

    def apply_plan(self, config, plan, out_dir):
        core.validate_plan(plan, "regional_fixture")
        target = core.read_json(plan["source_target"])
        assert plan["operations"][0]["region"] == target.get("region", "all")
        self.plans.append(copy.deepcopy(plan))
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True)
        write(out_dir / "plan.json", plan)
        (out_dir / "after.hair").write_bytes(b"mock geometry output")
        return {"run_dir": str(out_dir), "after_hair": str(out_dir / "after.hair"),
                "plan_path": str(out_dir / "plan.json")}

    def evaluate_run(self, config, run_dir, target_path):
        plan = core.read_json(Path(run_dir) / "plan.json")
        target = core.read_json(target_path)
        assert plan["operations"][0]["region"] == target.get("region", "all")
        return {"constraints_passed": True, "target_status": "pass", "target_coverage": 1.,
                "cut_strands": 1, "max_root_displacement_mm": 0., "protected_strands": 0,
                "unreachable_strands": 0, "tip_target_error_mean_mm": 0.}


def make_session(tmp_path, target):
    config, source = tmp_path / "asset.json", tmp_path / "target_source.json"
    write(config, {"asset_id": "regional_fixture"})
    write(source, target)
    return agent.AgentSession(mode="rules", asset_config=config, target_path=source,
                              request="只剪确认的区域", out_dir=tmp_path / "run", core=RecordedCore())


@pytest.mark.parametrize("region", ["front", "back", "left", "right"])
@pytest.mark.parametrize("template", ["bob_plane", "bob_soft"])
def test_agent_keeps_fixed_region_for_both_styles(tmp_path, region, template):
    target = fixed_target(region, template)
    session = make_session(tmp_path, target)
    result = session.run()
    assert result["status"] == "completed"
    assert result["api_called"] is False
    assert session.core.plans[0]["operations"][0]["region"] == region
    assert session.parameters["region"] == region
    assert set(result["candidates"]["c01"]["parameters"]) == set(PARAMS)
    assert core.read_json(session.target_path) == target
    text = (session.out_dir / "instructions.md").read_text(encoding="utf-8")
    assert f"（`{region}`）" in text
    assert "区域外发丝保持原始几何" in text


@pytest.mark.parametrize("attempted", ["all", "front", "left", "right", "back"])
def test_apply_cut_cannot_override_or_even_redeclare_region(tmp_path, attempted):
    session = make_session(tmp_path, fixed_target())
    session.initialize()
    assert session.execute_tool("inspect_asset", {})["ok"]
    rejected = session.execute_tool("apply_cut", {**PARAMS, "region": attempted})
    assert rejected["ok"] is False
    assert not session.state["candidates"]
    assert session.core.plans == []
    assert session.execute_tool("apply_cut", PARAMS)["ok"]
    assert session.core.plans[0]["operations"][0]["region"] == "back"


@pytest.mark.parametrize("explicit_all", [True, False])
def test_legacy_all_head_target_and_three_number_tools_remain_compatible(tmp_path, explicit_all):
    target = fixed_target("all", "bob_plane")
    if not explicit_all:
        del target["region"]
    session = make_session(tmp_path, target)
    assert session.run()["status"] == "completed"
    assert "region" not in session.parameters
    assert session.core.plans[0]["operations"][0] == {"op": "cut_plane", "region": "all", **PARAMS}
    schema = next(tool for tool in agent.tool_schemas() if tool["name"] == "apply_cut")
    assert set(schema["parameters"]["properties"]) == set(PARAMS)


def test_planner_search_varies_length_without_changing_target_region(tmp_path, monkeypatch):
    target = fixed_target("back")
    before = copy.deepcopy(target)
    config = tmp_path / "asset.json"
    write(config, {"asset_id": "regional_fixture"})
    recorded = RecordedCore()
    monkeypatch.setattr(planner, "inspect_asset", recorded.inspect_asset)
    monkeypatch.setattr(planner, "apply_plan", recorded.apply_plan)
    monkeypatch.setattr(planner, "evaluate_run", recorded.evaluate_run)
    result = planner.plan_cut(config, target, tmp_path / "search", offsets=[20, 0, -20])
    assert result["status"] == "completed"
    assert result["model_calls"] == 0
    assert target == before
    assert len(recorded.plans) == 3
    operations = [plan["operations"][0] for plan in recorded.plans]
    assert {op["region"] for op in operations} == {"back"}
    assert [op["cut_below_nose_mm"] for op in operations] == [125., 105., 85.]
    assert {(op["softness_mm"], op["seed"], op["min_keep_length_mm"]) for op in operations} == {(10., 23, 30.)}
    assert core.read_json(tmp_path / "search" / "target.json") == target
    text = (tmp_path / "search" / "instructions.md").read_text(encoding="utf-8")
    assert "固定操作区域：后区" in text and "区域外发丝保留原始几何" in text


def test_regional_scenario_declares_simulation_and_fixed_back_target():
    scenario, target = simulation._scenario("examples/simulated_agent_regional_back.json")
    assert scenario["planning_source"] == "assistant_authored_simulation"
    assert target["region"] == "back"
    assert target["template"] == "bob_soft"
    assert target["target"] == {"cut_below_nose_mm": 105, "cut_slope": .18, "softness_mm": 10, "seed": 23}
    assert [c["parameters"]["cut_below_nose_mm"] for c in scenario["candidates"]] == [125, 105]
    assert all(set(c["parameters"]) == set(PARAMS) for c in scenario["candidates"])
    assert "前区" in scenario["request"] and "原始" in scenario["request"]
