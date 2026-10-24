"""Small offline regressions for frozen-target, independent candidate search."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import haircut_planner as planner


TARGET = {
    "schema_version": "1.0", "asset_id": "planner_fixture", "template": "bob_plane",
    "target": {"cut_below_nose_mm": 100, "cut_slope": 0},
    "constraints": {"min_keep_length_mm": 20, "allow_length_increase": False,
                    "preserve_roots": True},
}


def test_package_import_succeeds_in_a_fresh_python_process():
    repo = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", "import scripts.haircut_planner as p; assert callable(p.plan_cut)"],
        cwd=repo, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("offsets", [[], [0] * 6, [True], ["0"], [float("nan")], [float("inf")], "0"])
def test_candidate_offsets_reject_bad_types_counts_and_nonfinite_values(offsets):
    with pytest.raises(ValueError):
        planner.candidate_parameters(copy.deepcopy(TARGET), offsets)


def test_candidates_are_deduplicated_bounded_and_capped():
    original = copy.deepcopy(TARGET)
    params = planner.candidate_parameters(original, [-1000, 0, 0, 200, 1000])
    assert [p["cut_below_nose_mm"] for p in params] == [100, 300]
    assert original == TARGET
    assert len(planner.candidate_parameters(original, [-2, -1, 0, 1, 2])) == 5
    with pytest.raises(ValueError):
        planner.candidate_parameters(original, [-1000, 1000])


@pytest.mark.parametrize("change", ["unknown_constraint", "unknown_geometry", "unsupported_version", "nonobject_geometry"])
def test_planner_rejects_unimplemented_target_semantics(change):
    target = copy.deepcopy(TARGET)
    if change == "unknown_constraint":
        target["constraints"]["protect_bangs"] = True
    elif change == "unknown_geometry":
        target["target"]["region"] = "bangs"
    elif change == "unsupported_version":
        target["schema_version"] = "99"
    else:
        target["target"] = []
    with pytest.raises(ValueError):
        planner.candidate_parameters(target)


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError, match="profile"):
        planner.target_from_profile("planner_fixture", "this_profile_does_not_exist")


@pytest.fixture
def planner_case(tmp_path, monkeypatch):
    """Mock geometry only; the planner's persistence and validation remain real."""
    hair, bust = tmp_path / "source.hair", tmp_path / "bust.obj"
    hair.write_bytes(b"original source hair fixture")
    bust.write_bytes(b"original source bust fixture")
    config = tmp_path / "asset.json"
    config.write_text(json.dumps({"asset_id": TARGET["asset_id"],
                                  "hair_path": str(hair), "bust_path": str(bust)}), encoding="utf-8")
    target_path = tmp_path / "target_source.json"
    target_path.write_text(json.dumps(TARGET), encoding="utf-8")
    calls = {"inspect": [], "apply": [], "evaluate": []}

    def inspect(config_path):
        calls["inspect"].append(str(config_path))
        return {"asset_id": TARGET["asset_id"], "strands": 1}

    def apply(config_path, plan, out_dir):
        calls["apply"].append((str(config_path), copy.deepcopy(plan), str(out_dir)))
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True)
        (out_dir / "after.hair").write_bytes(b"derived candidate")
        (out_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        return {"run_dir": str(out_dir), "after_hair": str(out_dir / "after.hair"),
                "plan_path": str(out_dir / "plan.json")}

    def evaluate(config_path, run_dir, target_file):
        calls["evaluate"].append((str(config_path), str(run_dir), str(target_file)))
        assert json.loads(Path(target_file).read_text(encoding="utf-8")) == TARGET
        plan = json.loads((Path(run_dir) / "plan.json").read_text(encoding="utf-8"))
        deviation = abs(plan["operations"][0]["cut_below_nose_mm"] - 100)
        return {"constraints_passed": True, "target_status": "pass" if not deviation else "fail",
                "target_coverage": 1.0 if not deviation else 0.0,
                "tip_plane_error_mean_mm": deviation, "cut_strands": 1,
                "max_root_displacement_mm": 0.0, "protected_strands": 0,
                "unreachable_strands": 0}

    monkeypatch.setattr(planner, "inspect_asset", inspect)
    monkeypatch.setattr(planner, "apply_plan", apply)
    monkeypatch.setattr(planner, "evaluate_run", evaluate)
    return {"config": config, "target": target_path, "hair": hair, "bust": bust,
            "out": tmp_path / "result", "calls": calls, "evaluate": evaluate, "apply": apply}


def test_candidates_use_original_asset_and_one_immutable_target(planner_case):
    case = planner_case
    original = {key: case[key].read_bytes() for key in ("config", "target", "hair", "bust")}
    result = planner.plan_cut(case["config"], case["target"], case["out"])

    assert result["status"] == "completed"
    assert result["model_calls"] == 0
    assert result["selected_candidate"] == "c02"
    applies = case["calls"]["apply"]
    assert len(applies) == 3
    assert {call[0] for call in applies} == {str(case["config"].resolve())}
    assert len({call[2] for call in applies}) == 3
    assert {call[1]["source_target"] for call in applies} == {str(case["out"] / "target.json")}
    assert {call[1]["asset_id"] for call in applies} == {TARGET["asset_id"]}
    assert len(case["calls"]["evaluate"]) == 4  # All candidates plus selected recheck.
    assert json.loads((case["out"] / "target.json").read_text(encoding="utf-8")) == TARGET
    for key, content in original.items():
        assert case[key].read_bytes() == content


def test_frozen_target_mutation_stops_search(planner_case, monkeypatch):
    case = planner_case
    source_before = case["target"].read_bytes()

    def mutate(config_path, plan, out_dir):
        result = case["apply"](config_path, plan, out_dir)
        Path(plan["source_target"]).write_text("{}", encoding="utf-8")
        return result

    monkeypatch.setattr(planner, "apply_plan", mutate)
    result = planner.plan_cut(case["config"], case["target"], case["out"])
    assert result["status"] == "failed"
    assert result["selected_candidate"] is None
    assert "target" in result["error"]
    assert case["target"].read_bytes() == source_before
    assert case["calls"]["evaluate"] == []


@pytest.mark.parametrize("failure", ["exception", "constraints", "target_fail", "unknown_status"])
def test_selected_candidate_must_pass_a_fresh_valid_check(planner_case, monkeypatch, failure):
    case = planner_case
    evaluations = 0

    def evaluate(config_path, run_dir, target_file):
        nonlocal evaluations
        evaluations += 1
        metrics = case["evaluate"](config_path, run_dir, target_file)
        if evaluations == 2:  # One candidate, then its mandatory final recheck.
            if failure == "exception":
                raise ValueError("output changed after initial evaluation")
            if failure == "constraints":
                metrics["constraints_passed"] = False
            else:
                metrics["target_status"] = "fail" if failure == "target_fail" else "not_a_valid_status"
        return metrics

    monkeypatch.setattr(planner, "evaluate_run", evaluate)
    result = planner.plan_cut(case["config"], case["target"], case["out"], offsets=[0])
    assert result["status"] == "failed"
    assert result["selected_candidate"] is None
    assert result["after_hair"] is None
    saved = json.loads((case["out"] / "summary.json").read_text(encoding="utf-8"))
    assert saved["status"] == "failed"


def test_no_qualified_candidate_produces_failure(planner_case, monkeypatch):
    case = planner_case

    def reject(config_path, run_dir, target_file):
        metrics = case["evaluate"](config_path, run_dir, target_file)
        metrics["constraints_passed"] = False
        return metrics

    monkeypatch.setattr(planner, "evaluate_run", reject)
    result = planner.plan_cut(case["config"], case["target"], case["out"])
    assert result["status"] == "failed"
    assert result["selected_candidate"] is None
    assert result["after_hair"] is None
    assert not any(c["accepted"] for c in result["candidates"])
    assert (case["out"] / "instructions.md").exists()


def test_existing_output_directory_is_not_reused(planner_case):
    case = planner_case
    case["out"].mkdir()
    marker = case["out"] / "existing_result.txt"
    marker.write_text("keep this result", encoding="utf-8")
    with pytest.raises(FileExistsError):
        planner.plan_cut(case["config"], case["target"], case["out"])
    assert marker.read_text(encoding="utf-8") == "keep this result"
    assert case["calls"] == {"inspect": [], "apply": [], "evaluate": []}
