"""Independent invariants for bounded, deterministic soft haircut tips.

Tiny artificial curves prove geometry and provenance contracts without loading
downloaded assets, starting Blender, using network, or calling a model.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import haircut_tool as core


def pack(*curves):
    curves = [np.asarray(curve, dtype=float).reshape(-1, 3) for curve in curves]
    points = np.concatenate(curves) if curves else np.empty((0, 3))
    return points, np.r_[0, np.cumsum([len(curve) for curve in curves])].astype(np.int64)


def curve(points, offsets, sid):
    return points[offsets[sid]:offsets[sid + 1]]


def vertical_bundle(count=201):
    return pack(*[[[x, 0, .1], [x, 0, .05], [x, 0, -.1]]
                  for x in np.linspace(-.1, .1, count)])


def target(asset_id="soft_fixture", softness=12, seed=7):
    return {"schema_version": "1.0", "asset_id": asset_id, "template": "bob_soft",
            "target": {"cut_below_nose_mm": 100, "cut_slope": 0,
                       "softness_mm": softness, "seed": seed},
            "constraints": {"min_keep_length_mm": 20, "allow_length_increase": False,
                            "preserve_roots": True}}


def operation(softness=12, seed=7):
    return {"op": "cut_soft", "region": "all", "cut_below_nose_mm": 100,
            "cut_slope": 0, "min_keep_length_mm": 20,
            "softness_mm": softness, "seed": seed}


def save(path, value):
    Path(path).write_text(json.dumps(value), encoding="utf-8")


def test_soft_target_and_operation_have_explicit_seed_and_spread():
    expected = {"cut_below_nose_mm": 100., "cut_slope": 0., "min_keep_length_mm": 20.,
                "softness_mm": 12., "seed": 7}
    assert core.validate_target(target()) == expected
    assert core.validate_operation(operation()) == expected


@pytest.mark.parametrize("key,value", [
    ("softness_mm", -1), ("softness_mm", 20.01), ("softness_mm", True),
    ("softness_mm", float("nan")), ("softness_mm", float("inf")),
    ("seed", -1), ("seed", 2147483648), ("seed", True), ("seed", 7.0),
    ("seed", "7"), ("seed", float("nan")),
])
def test_soft_validators_reject_bad_values(key, value):
    request = target()
    request["target"][key] = value
    op = operation()
    op[key] = value
    with pytest.raises(ValueError):
        core.validate_target(request)
    with pytest.raises(ValueError):
        core.validate_operation(op)


@pytest.mark.parametrize("key", ["softness_mm", "seed"])
def test_soft_fields_are_required_and_plane_contract_remains_strict(key):
    request = target()
    del request["target"][key]
    with pytest.raises(ValueError):
        core.validate_target(request)
    op = operation()
    del op[key]
    with pytest.raises(ValueError):
        core.validate_operation(op)
    plane = operation()
    plane["op"] = "cut_plane"
    with pytest.raises(ValueError):
        core.validate_operation(plane)


@pytest.mark.parametrize("kwargs", [
    {"softness_mm": -1}, {"softness_mm": 21}, {"softness_mm": True},
    {"softness_mm": float("nan")}, {"seed": -1}, {"seed": 2147483648},
    {"seed": True}, {"seed": 7.0},
])
def test_direct_soft_geometry_api_also_validates_parameters(kwargs):
    points, offsets = vertical_bundle(3)
    for function in (core.soft_cut_heights, core.cut_soft_strands):
        with pytest.raises(ValueError):
            function(points, offsets, 0, **kwargs)


def test_soft_cut_handles_an_empty_asset_without_creating_strands():
    points, offsets = pack()
    heights = core.soft_cut_heights(points, offsets, 0, softness_mm=12)
    assert heights.shape == (0,)
    result, boundaries, report = core.cut_soft_strands(points, offsets, 0, softness_mm=12)
    assert result.shape == (0, 3)
    np.testing.assert_array_equal(boundaries, [0])
    assert report["cut_ids"] == []


@pytest.mark.parametrize("slope", [0, .25, -.2])
def test_zero_softness_is_bitwise_compatible_with_original_plane(slope):
    points, offsets = pack(
        [[0, 0, .1], [1, 1, -.1], [2, 2, .1]],
        [], [[1, 2, 3]], [[0, 0, .01], [0, 0, -.1]],
        [[0, 0, -.1], [0, 0, .1], [0, 0, -.1]],
        [[0, 0, .1], [0, 0, .1]],
    )
    expected = core.cut_strands(points, offsets, 0, slope, .02)
    actual = core.cut_soft_strands(points, offsets, 0, slope, .02, softness_mm=0, seed=0)
    np.testing.assert_array_equal(actual[0], expected[0])
    np.testing.assert_array_equal(actual[1], expected[1])
    assert actual[2] == expected[2]


def test_soft_cut_is_bounded_repeatable_and_varies_with_seed():
    points, offsets = vertical_bundle()
    original_points, original_offsets = points.copy(), offsets.copy()
    first = core.cut_soft_strands(points, offsets, 0, softness_mm=12, seed=7)
    repeat = core.cut_soft_strands(points, offsets, 0, softness_mm=12, seed=7)
    changed = core.cut_soft_strands(points, offsets, 0, softness_mm=12, seed=8)
    np.testing.assert_array_equal(first[0], repeat[0])
    np.testing.assert_array_equal(first[1], repeat[1])
    assert first[2] == repeat[2]
    assert not np.array_equal(first[0], changed[0])
    tips = first[0][first[1][1:] - 1]
    assert np.max(np.abs(tips[:, 2])) <= .012 + 1e-12
    assert np.ptp(tips[:, 2]) > .001
    assert first[2]["cut_ids"] == list(range(len(offsets) - 1))
    np.testing.assert_array_equal(points, original_points)
    np.testing.assert_array_equal(offsets, original_offsets)


def test_space_field_is_not_independent_full_range_jitter():
    # Almost coincident crossing locations must share the dominant smooth term.
    # The remaining +/-30% strand variation can span at most 60% of softness.
    points, offsets = pack(*[[[x, 0, .1], [x, 0, -.1]]
                            for x in np.linspace(0, 1e-9, 100)])
    heights = core.soft_cut_heights(points, offsets, 0, softness_mm=12, seed=7)
    assert heights.shape == (100,)
    assert np.isfinite(heights).all()
    assert np.ptp(heights) <= .6 * .012 + 1e-7
    assert np.ptp(heights) > 1e-8


def test_soft_cut_preserves_source_prefix_roots_and_original_curve_segments():
    points, offsets = pack(*[
        [[x, 0, .1], [x + .01, .01, .05], [x + .03, .03, -.1], [x, 0, -.2]]
        for x in np.linspace(-.1, .1, 20)
    ])
    after, after_offsets, report = core.cut_soft_strands(points, offsets, 0, softness_mm=12)
    assert len(after_offsets) == len(offsets)
    assert report["cut_ids"] == list(range(20))
    for sid in range(20):
        source, result = curve(points, offsets, sid), curve(after, after_offsets, sid)
        np.testing.assert_array_equal(result[0], source[0])
        np.testing.assert_array_equal(result[:-1], source[:len(result) - 1])
        a, b = source[len(result) - 2:len(result)]
        segment = b - a
        t = float((result[-1] - a) @ segment / (segment @ segment))
        assert 0 <= t <= 1
        np.testing.assert_allclose(result[-1], a + t * segment, atol=1e-12)
        assert np.linalg.norm(np.diff(result, axis=0), axis=1).sum() <= np.linalg.norm(np.diff(source, axis=0), axis=1).sum()


def test_soft_cut_uses_first_crossing_and_does_not_skip_protected_crossing():
    points, offsets = pack(
        [[0, 0, .1], [1, 0, -.1], [2, 0, .1], [3, 0, -.1]],
        [[0, 0, .01], [0, 0, -.01], [.2, 0, .05], [.3, 0, -.05]],
    )
    after, after_offsets, report = core.cut_soft_strands(points, offsets, 0, min_keep_m=.03,
                                                       softness_mm=5)
    result = curve(after, after_offsets, 0)
    assert len(result) == 2
    assert .475 <= result[-1, 0] <= .525
    np.testing.assert_array_equal(curve(after, after_offsets, 1), curve(points, offsets, 1))
    assert report["cut_ids"] == [0]
    assert report["protected_ids"] == [1]


def test_soft_cut_preserves_short_unreachable_and_degenerate_curves():
    points, offsets = pack(
        [], [[1, 2, 3]], [[0, 0, .1], [0, 0, .1]],
        [[0, 0, .1], [0, 0, .05]],
        [[0, 0, -.1], [0, 0, .1], [0, 0, -.1]],
    )
    result, boundaries, report = core.cut_soft_strands(points, offsets, 0, softness_mm=12)
    np.testing.assert_array_equal(result, points)
    np.testing.assert_array_equal(boundaries, offsets)
    assert report["cut_ids"] == []
    assert report["unreachable_ids"] == [4]


def test_softness_and_slope_are_both_respected():
    points, offsets = pack(*[[[x, 0, .1], [x, .4, -.1]]
                            for x in np.linspace(-.1, .1, 50)])
    after, boundaries, _ = core.cut_soft_strands(points, offsets, 0, slope=.25,
                                               softness_mm=12)
    tips = after[boundaries[1:] - 1]
    assert np.max(np.abs(tips[:, 2] - .25 * tips[:, 1])) <= .012 + 1e-12


@pytest.fixture
def soft_case(tmp_path):
    source = tmp_path / "source.hair"
    # Native MonoHair is Y-up; these are vertical strands around the 0.9 m cut.
    points, offsets = pack(*[[[x, 1.1, 0], [x, 1., 0], [x, .7, 0]]
                            for x in np.linspace(-.1, .1, 51)])
    core.write_hair(source, points, offsets)
    bust = tmp_path / "bust.obj"
    bust.write_text("v 0 0 0\nv 0 1 1\nv 1 1 0\nf 1 2 3\n", encoding="utf-8")
    config = tmp_path / "asset.json"
    save(config, {"asset_id": "soft_fixture", "input_units": "m",
                  "input_coordinate_system": "monohair_y_up",
                  "hair_path": str(source), "bust_path": str(bust)})
    target_path = tmp_path / "target.json"
    save(target_path, target())
    plan = {"asset_id": "soft_fixture", "source_target": str(target_path),
            "operations": [operation()]}
    return {"root": tmp_path, "config": config, "source": source,
            "target_path": target_path, "plan": plan}


def test_soft_apply_and_independent_evaluate_match_nonplanar_target(soft_case):
    case = soft_case
    source_bytes = case["source"].read_bytes()
    output = case["root"] / "valid"
    core.apply_plan(case["config"], case["plan"], output)
    metrics = core.evaluate_run(case["config"], output, case["target_path"])
    assert metrics["constraints_passed"] is True
    assert metrics["target_status"] == "pass"
    assert metrics["target_coverage"] == pytest.approx(1)
    assert metrics["max_root_displacement_mm"] == 0
    assert metrics["min_keep_violations"] == 0
    assert metrics["operation_violations"] == 0
    assert metrics["tip_target_error_max_mm"] < .001
    assert metrics["tip_plane_error_max_mm"] > 1
    assert case["source"].read_bytes() == source_bytes


@pytest.mark.parametrize("change", ["plane", "seed", "softness"])
def test_bound_soft_target_cannot_be_silently_downgraded(soft_case, change):
    case = soft_case
    plan = copy.deepcopy(case["plan"])
    op = plan["operations"][0]
    if change == "plane":
        op["op"] = "cut_plane"
        del op["softness_mm"], op["seed"]
    elif change == "seed":
        op["seed"] = 8
    else:
        op["softness_mm"] = 0
    output = case["root"] / change
    with pytest.raises(ValueError):
        core.apply_plan(case["config"], plan, output)
    assert not (output / "after.hair").exists()


def test_soft_candidate_wrong_height_fails_fixed_target_but_keeps_geometry_valid(soft_case):
    case = soft_case
    plan = copy.deepcopy(case["plan"])
    plan["operations"][0]["cut_below_nose_mm"] += 25
    output = case["root"] / "wrong_height"
    core.apply_plan(case["config"], plan, output)
    metrics = core.evaluate_run(case["config"], output, case["target_path"])
    assert metrics["constraints_passed"] is True
    assert metrics["target_status"] == "fail"
    assert metrics["target_coverage"] < 1
    assert metrics["tip_target_error_mean_mm"] > 20


def test_evaluator_rejects_flat_tips_falsely_recorded_as_soft_cut(soft_case):
    case = soft_case
    output = case["root"] / "tampered"
    core.apply_plan(case["config"], case["plan"], output)
    asset = core.load_asset(case["config"])
    base = float(asset["nose"][2] - .1)
    flat, boundaries, _ = core.cut_strands(asset["work"], asset["off"], base)
    after_path = output / "after.hair"
    core.write_hair(after_path, core.from_blender(flat, asset["shift"]), boundaries)
    meta_path = output / "run_meta.json"
    meta = core.read_json(meta_path)
    meta["after_sha256"] = core.sha256_file(after_path)
    save(meta_path, meta)
    metrics = core.evaluate_run(case["config"], output, case["target_path"])
    assert metrics["constraints_passed"] is False
    assert metrics["target_status"] == "fail"
    assert metrics["operation_violations"] > 0


def test_soft_apply_same_seed_replays_identical_hair_bytes(soft_case):
    case = soft_case
    first, repeat = case["root"] / "first", case["root"] / "repeat"
    core.apply_plan(case["config"], case["plan"], first)
    core.apply_plan(case["config"], case["plan"], repeat)
    assert (first / "after.hair").read_bytes() == (repeat / "after.hair").read_bytes()
