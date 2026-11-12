import json
import subprocess
import sys

import numpy as np
import pytest

from hair_ops import io
from hair_ops.model import load_asset
from hair_ops.operators import execute
from hair_ops.plan import validate_plan
from hair_ops.planner import LengthTarget, Options, fit_plan, from_state, keep_lengths
from hair_ops.planner import bench, sections
from hair_ops.planner.sheet import operation_sheet
from planner_assets import make_dome, plan_of

BACK, FRONT = {"regions": ["back"]}, {"regions": ["front"]}
SINGLE = {
    "level": {"type": "cut_plane", "height_below_nose_mm": 40, "slope": .2},
    "plane": {"type": "cut_plane", "guide": {"type": "plane", "point_mm": [10, 0, 250], "normal": [.3, -.2, 1]}},
    "uniform": {"type": "cut_length", "length_mm": 150, "selection": BACK},
    "lifted": {"type": "cut_lifted", "elevation_deg": 60, "overdirection_deg": 25,
               "guide": {"type": "plane", "point_mm": [0, 0, 520], "normal": [0, .2, 1]}},
    "stationary": {"type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [0, -60, 470]}, "selection": FRONT},
}
LAYERED = [{"id": "a", "type": "cut_plane", "height_below_nose_mm": 90, "slope": -.1},
           {"id": "b", "type": "cut_lifted", "elevation_deg": 90, "guide": {"type": "plane", "point_mm": [0, 0, 560], "normal": [0, 0, 1]}, "selection": BACK},
           {"id": "c", "type": "cut_length", "length_mm": 120, "selection": FRONT}]


@pytest.fixture(scope="module")
def dome(tmp_path_factory):
    asset = make_dome(tmp_path_factory.mktemp("planner"))
    asset["sample"] = from_state(load_asset(asset["config"], asset["root"]))
    return asset


@pytest.mark.parametrize("family", SINGLE)
def test_one_operation_is_recovered_with_its_family_and_section(dome, family):
    sample = dome["sample"]
    truth = {"id": "t", **SINGLE[family]}
    target = keep_lengths(sample, [truth])
    proposal = fit_plan(sample, target)
    assert len(proposal.plan["operations"]) == 1 and proposal.steps[0]["family"] == family
    assert proposal.metrics["mean_abs_mm"] < .05 and proposal.metrics["too_short_fraction"] == 0
    assert proposal.plan["operations"][0].get("selection", {}) == truth.get("selection", {})
    assert validate_plan(proposal.plan) is proposal.plan


def test_overlapping_operations_are_recovered_and_agree_with_real_operators(dome):
    sample = dome["sample"]
    target = keep_lengths(sample, LAYERED)
    proposal = fit_plan(sample, target)
    assert sorted(step["family"] for step in proposal.steps) == ["level", "lifted", "uniform"]
    assert proposal.metrics["mean_abs_mm"] < .05 and proposal.metrics["within_tol_fraction"] == 1
    assert [point["event"] for point in proposal.curve][0] == "start" and proposal.curve[-1]["mean_abs_mm"] < .05
    state = load_asset(dome["config"], dome["root"])
    for operation in proposal.plan["operations"]:
        execute(state, operation, dome["root"])
    assert np.allclose(state.lengths()[sample.ids], target, atol=1e-4)          # the plan, run for real, hits the target


def test_section_outside_the_standard_partings_is_found(dome):
    sample = dome["sample"]
    truth = {"id": "t", "type": "cut_plane", "height_below_nose_mm": 30, "selection": {"azimuth_deg": [20, 170], "root_height_mm": [300, 380]}}
    target = keep_lengths(sample, [truth])
    proposal = fit_plan(sample, target)
    selection = proposal.plan["operations"][0]["selection"]
    assert proposal.metrics["mean_abs_mm"] < .05 and len(proposal.plan["operations"]) == 1
    assert abs(selection["azimuth_deg"][0] - 20) < 3 and abs(selection["azimuth_deg"][1] - 170) < 3
    assert abs(selection["root_height_mm"][0] - 300) < 3 and abs(selection["root_height_mm"][1] - 380) < 3


def test_plan_never_cuts_below_a_jittered_target_by_much(dome):
    sample = dome["sample"]
    target = keep_lengths(sample, [{"id": "t", "type": "cut_plane", "height_below_nose_mm": 60, "jitter_mm": 10, "seed": 3}])
    proposal = fit_plan(sample, target, Options(max_steps=2))
    assert proposal.metrics["too_short_fraction"] < .15 and proposal.metrics["too_short_max_mm"] < 10
    safer = fit_plan(sample, target, Options(max_steps=2, margin_mm=10))
    assert safer.metrics["too_short_fraction"] == 0
    assert safer.metrics["too_long_mean_mm"] > proposal.metrics["too_long_mean_mm"]


def test_base_operations_are_kept_and_focus_limits_new_ones(dome):
    sample = dome["sample"]
    target = keep_lengths(sample, LAYERED)
    proposal = fit_plan(sample, target, base_operations=[LAYERED[0]], focus=FRONT)
    assert proposal.plan["operations"][0] == LAYERED[0]
    added = proposal.plan["operations"][1:]
    front = sample.labels == 3
    assert added and not any((keep_lengths(sample, [op]) < sample.length - 1e-9)[~front].any() for op in added)
    assert proposal.metrics["too_long_fraction"] > 0                                # the back layers were out of focus
    assert np.allclose(keep_lengths(sample, proposal.plan["operations"])[front], target[front], atol=1e-4)


def test_nothing_to_cut_and_impossible_targets(dome):
    sample = dome["sample"]
    untouched = fit_plan(sample, sample.length)
    assert untouched.plan["operations"] == [] and untouched.metrics["mean_abs_mm"] == 0
    longer = fit_plan(sample, sample.length + .05)
    assert longer.infeasible_strands == sample.count and longer.plan["operations"] == []


def test_fitted_box_spares_strands_to_avoid(dome):
    sample = dome["sample"]
    members = (sample.labels == 1) & (sample.root_height * 1000 > 330)
    avoid = (sample.labels == 3) | ((sample.labels == 1) & (sample.root_height * 1000 < 320))
    tight, wide = sections.box(sample, members), sections.box(sample, members, avoid)
    for section in (tight, wide):
        mask = sections.selection_mask(sample, section.selection())
        assert mask[members].all() and not mask[avoid].any()
    assert sections.selection_mask(sample, wide.selection()).sum() >= sections.selection_mask(sample, tight.selection()).sum()


def test_bench_recovers_random_plans(dome):
    report = bench.run(dome["sample"], cases=3, steps=(1, 2), seed=4)
    assert report["summary"]["cases"] == 3 and report["summary"]["mean_abs_mm"] < 1
    assert report["summary"]["too_short_fraction_max"] < .02
    assert all(validate_plan({**plan_of("dome"), "operations": row["truth"]}) for row in report["rows"])


def test_sheet_names_every_step(dome):
    sample = dome["sample"]
    proposal = fit_plan(sample, keep_lengths(sample, LAYERED))
    text = operation_sheet(proposal.plan, proposal.steps, proposal.metrics)
    assert text.count("## 第") == 3 and "提拉 90°" in text and "鼻尖下方 90 mm" in text and "保留 120 mm" in text


def test_cli_fit_writes_a_valid_plan(dome, tmp_path):
    state = load_asset(dome["config"], dome["root"])
    LengthTarget.from_plan(state, plan_of("dome", *LAYERED)).save(tmp_path / "target.npz")
    command = [sys.executable, "-m", "hair_ops.planner", "fit", "--asset-config", str(dome["config"]), "--root", str(dome["root"]),
               "--target", str(tmp_path / "target.npz"), "--out", str(tmp_path / "plan.json"), "--sheet", str(tmp_path / "sheet.md")]
    done = subprocess.run(command, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["operations"] == 3 and result["metrics"]["mean_abs_mm"] < .05
    validate_plan(io.read_json(tmp_path / "plan.json"))
    assert (tmp_path / "sheet.md").read_text(encoding="utf-8").startswith("# 剪发操作单")
    assert subprocess.run(command, capture_output=True, text=True).returncode == 1          # never overwrites a plan


def test_targets_load_from_bundle_hair_file_and_plan(dome, tmp_path):
    from hair_ops.pipeline import apply_plan
    from hair_ops.planner import load_target
    plan = plan_of("dome", *LAYERED)
    io.save_json(tmp_path / "truth.json", plan)
    apply_plan(dome["config"], plan, tmp_path / "bundle", root=dome["root"])
    state = load_asset(dome["config"], dome["root"])
    sample = dome["sample"]
    expected = keep_lengths(sample, LAYERED)
    for spec in (tmp_path / "bundle", tmp_path / "bundle/length_map.npz", tmp_path / "bundle/current.hair", tmp_path / "truth.json"):
        target = load_target(spec, state)
        assert len(target.strand_ids) == state.count
        assert np.allclose(target.on(sample), expected, atol=2e-6), spec           # .hair stores float32 coordinates
    with pytest.raises(ValueError, match="needs the loaded asset"):
        load_target(tmp_path / "truth.json")
    with pytest.raises(ValueError, match="target must be"):
        load_target(tmp_path / "bundle/manifest.txt")
