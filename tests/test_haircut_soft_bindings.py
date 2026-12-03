"""Offline orchestration contracts for fixed, reproducible soft tips."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import haircut_agent as agent
import haircut_planner as planner


TARGET = {
    "schema_version": "1.0", "asset_id": "soft_fixture", "template": "bob_soft",
    "target": {"cut_below_nose_mm": 85, "cut_slope": 0, "softness_mm": 12, "seed": 7},
    "constraints": {"min_keep_length_mm": 20, "allow_length_increase": False,
                    "preserve_roots": True},
}
PARAMS = {"cut_below_nose_mm": 85, "cut_slope": 0, "min_keep_length_mm": 20}


def metrics():
    return {"constraints_passed": True, "target_status": "pass", "target_coverage": 1.,
            "tip_target_error_mean_mm": 0., "tip_plane_error_mean_mm": 6.,
            "cut_strands": 2, "max_root_displacement_mm": 0., "protected_strands": 0,
            "unreachable_strands": 0}


class SoftCore:
    def __init__(self):
        self.plans = []

    def inspect_asset(self, _):
        return {"asset_id": "soft_fixture"}

    def apply_plan(self, config_path, plan, out_dir):
        self.plans.append(copy.deepcopy(plan))
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True)
        (out_dir / "after.hair").write_bytes(b"independent soft fixture")
        (out_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        return {"run_dir": str(out_dir), "after_hair": str(out_dir / "after.hair"),
                "plan_path": str(out_dir / "plan.json")}

    def evaluate_run(self, config_path, run_dir, target_path):
        assert json.loads(Path(target_path).read_text(encoding="utf-8")) == TARGET
        return metrics()


@pytest.fixture
def soft_case(tmp_path):
    config, target = tmp_path / "asset.json", tmp_path / "target.json"
    config.write_text(json.dumps({"asset_id": TARGET["asset_id"]}), encoding="utf-8")
    target.write_text(json.dumps(TARGET), encoding="utf-8")
    return config, target, tmp_path / "run"


def test_soft_rules_mode_injects_fixed_parameters_without_exposing_them_to_model(soft_case):
    config, target, out = soft_case
    core = SoftCore()
    session = agent.AgentSession(mode="rules", asset_config=config, target_path=target,
                                 request="发尾自然一点", out_dir=out, core=core)
    result = session.run()
    assert result["status"] == "completed", result.get("error")
    assert result["api_called"] is False
    assert core.plans[0]["operations"] == [
        {"op": "cut_soft", "region": "all", **PARAMS, "softness_mm": 12, "seed": 7}]
    text = (out / "instructions.md").read_text(encoding="utf-8")
    assert "软化发尾" in text and "固定强度 12 mm" in text and "固定种子 7" in text


@pytest.mark.parametrize("extra", [{"softness_mm": 4}, {"seed": 42},
                                   {"softness_mm": 12, "seed": 7}])
def test_model_cannot_supply_or_override_fixed_soft_settings(soft_case, extra):
    config, target, out = soft_case
    core = SoftCore()
    session = agent.AgentSession(mode="rules", asset_config=config, target_path=target,
                                 request="soft", out_dir=out, core=core)
    session.initialize()
    assert session.execute_tool("inspect_asset", {})["ok"]
    assert not session.execute_tool("apply_cut", {**PARAMS, **extra})["ok"]
    assert core.plans == []
    assert session.execute_tool("apply_cut", PARAMS)["ok"]
    operation = core.plans[0]["operations"][0]
    assert operation["seed"] == 7 and operation["softness_mm"] == 12


def test_tool_schema_still_exposes_exactly_three_numeric_choices():
    schema = next(s for s in agent.tool_schemas() if s["name"] == "apply_cut")
    assert set(schema["parameters"]["properties"]) == set(PARAMS)
    assert "softness_mm" not in schema["parameters"]["properties"]


def test_profile_soft_fields_become_a_soft_target(monkeypatch):
    catalog = {"profiles": [{"id": "soft", "template": "bob_soft",
                              "parameters": {**PARAMS, "softness_mm": 12, "seed": 7}}]}
    monkeypatch.setattr(planner, "read_json", lambda _: catalog)
    assert planner.target_from_profile(TARGET["asset_id"], "soft") == TARGET


def test_offset_search_preserves_fixed_strength_and_seed():
    original = copy.deepcopy(TARGET)
    candidates = planner.candidate_parameters(original, [-25, 0, 25])
    assert [p["cut_below_nose_mm"] for p in candidates] == [60., 85., 110.]
    assert all(p["seed"] == 7 and p["softness_mm"] == 12 for p in candidates)
    assert original == TARGET


def test_ranking_uses_fixed_soft_target_error_before_legacy_plane_distance():
    target_params = {**PARAMS, "softness_mm": 12, "seed": 7}
    good = metrics()
    bad = {**metrics(), "tip_target_error_mean_mm": 4., "tip_plane_error_mean_mm": 0.}
    assert planner.rank_candidate(good, target_params, target_params) < planner.rank_candidate(bad, target_params, target_params)
    legacy = dict(good)
    del legacy["tip_target_error_mean_mm"]
    assert planner.rank_candidate(legacy, target_params, target_params)[2] == 6.


def test_planner_emits_soft_operations_and_reports_soft_settings(soft_case, monkeypatch):
    config, target, out = soft_case
    core = SoftCore()
    monkeypatch.setattr(planner, "inspect_asset", core.inspect_asset)
    monkeypatch.setattr(planner, "apply_plan", core.apply_plan)
    monkeypatch.setattr(planner, "evaluate_run", core.evaluate_run)
    result = planner.plan_cut(config, target, out, offsets=[0])
    assert result["status"] == "completed", result.get("error")
    assert result["model_calls"] == 0
    assert core.plans[0]["operations"] == [
        {"op": "cut_soft", "region": "all", **PARAMS, "softness_mm": 12, "seed": 7}]
    text = (out / "instructions.md").read_text(encoding="utf-8")
    assert "软化发尾" in text and "固定强度 12 mm" in text and "固定种子 7" in text
    assert "仅支持全头平面" not in text
