"""Small, independent fixtures for the haircut tool's geometry and file contracts.

All distances are metres; geometry supplied to cut_strands is already Z-up.
No downloaded assets or Blender installation are needed to run these tests.
"""

import json
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.haircut_tool import (
    apply_plan,
    cut_strands,
    evaluate_run,
    read_hair,
    read_obj,
    sha256_file,
    write_hair,
)


def pack_strands(*strands):
    arrays = [np.asarray(s, dtype=np.float64).reshape(-1, 3) for s in strands]
    points = np.concatenate(arrays) if arrays else np.empty((0, 3))
    offsets = np.r_[0, np.cumsum([len(s) for s in arrays])].astype(np.int64)
    return points, offsets


def strand_at(points, offsets, index):
    return points[offsets[index]:offsets[index + 1]]


def arc_length(points):
    return np.linalg.norm(np.diff(points, axis=0), axis=1).sum()


def assert_report_ids(report):
    for key in ("cut_ids", "protected_ids", "unreachable_ids", "crossing_ids"):
        assert key in report
        assert isinstance(report[key], list)
        assert all(isinstance(i, (int, np.integer)) for i in report[key])


def test_cut_interpolates_the_plane_instead_of_snapping_to_a_sample():
    points, offsets = pack_strands([[0, 0, 1], [2, 0, -3], [3, 0, -4]])
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    np.testing.assert_allclose(result, [[0, 0, 1], [0.5, 0, 0]], atol=1e-12)
    np.testing.assert_array_equal(result_offsets, [0, 2])
    assert_report_ids(report)
    assert report["cut_ids"] == [0]
    assert arc_length(result) < arc_length(points)


def test_tilted_plane_uses_y_to_compute_the_exact_crossing():
    points, offsets = pack_strands([[0, 0, 1], [0, 2, -1]])
    result, _, report = cut_strands(points, offsets, plane_z=0, slope=0.25)

    np.testing.assert_allclose(result[-1], [0, 0.8, 0.2], atol=1e-12)
    assert result[-1, 2] == pytest.approx(0.25 * result[-1, 1])
    assert report["cut_ids"] == [0]


def test_curly_strand_stops_at_first_downward_crossing():
    points, offsets = pack_strands(
        [[0, 0, 1], [1, 0, -1], [2, 0, 1], [3, 0, -1]]
    )
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    np.testing.assert_allclose(result, [[0, 0, 1], [0.5, 0, 0]])
    np.testing.assert_array_equal(result_offsets, [0, 2])
    assert report["cut_ids"] == [0]


def test_crossing_before_minimum_length_preserves_whole_strand():
    points, offsets = pack_strands([[0, 0, 0.01], [0, 0, -0.10]])
    result, result_offsets, report = cut_strands(
        points, offsets, plane_z=0, min_keep_m=0.02
    )

    np.testing.assert_array_equal(result, points)
    np.testing.assert_array_equal(result_offsets, offsets)
    assert report["cut_ids"] == []
    assert report["protected_ids"] == [0]
    assert report["crossing_ids"] == [0]


def test_minimum_length_is_arc_length_including_the_interpolated_piece():
    # Only 1 cm of vertical drop, but more than 2 cm of retained arc length.
    points, offsets = pack_strands([[0, 0, 0.01], [0.06, 0, -0.01]])
    result, _, report = cut_strands(points, offsets, plane_z=0, min_keep_m=0.02)

    np.testing.assert_allclose(result[-1], [0.03, 0, 0])
    assert arc_length(result) >= 0.02
    assert report["cut_ids"] == [0]
    assert report["protected_ids"] == []


def test_protected_first_crossing_does_not_jump_to_later_crossing():
    points, offsets = pack_strands(
        [[0, 0, 0.01], [0, 0, -0.01], [0.2, 0, 0.05], [0.3, 0, -0.05]]
    )
    result, _, report = cut_strands(points, offsets, plane_z=0, min_keep_m=0.02)

    np.testing.assert_array_equal(result, points)
    assert report["protected_ids"] == [0]
    assert report["cut_ids"] == []


def test_no_crossing_never_extends_the_hair_to_the_plane():
    points, offsets = pack_strands([[0, 0, 0.10], [0.01, 0, 0.05]])
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    np.testing.assert_array_equal(result, points)
    np.testing.assert_array_equal(result_offsets, offsets)
    assert report["cut_ids"] == []
    assert report["crossing_ids"] == []


def test_touching_plane_without_crossing_preserves_the_curve():
    points, offsets = pack_strands([[0, 0, 0.1], [0.1, 0, 0], [0.2, 0, 0.1]])
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    np.testing.assert_array_equal(result, points)
    np.testing.assert_array_equal(result_offsets, offsets)
    assert report["cut_ids"] == []
    assert report["crossing_ids"] == []


def test_root_below_plane_is_unreachable_even_if_the_strand_later_crosses():
    points, offsets = pack_strands([[0, 0, -0.10], [0, 0, 0.10], [0, 0, -0.10]])
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    np.testing.assert_array_equal(result, points)
    np.testing.assert_array_equal(result_offsets, offsets)
    assert report["cut_ids"] == []
    assert report["unreachable_ids"] == [0]


def test_existing_sample_on_plane_does_not_duplicate_the_endpoint():
    points, offsets = pack_strands([[0, 0, 0.1], [0, 0, 0], [0, 0, -0.1]])
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    np.testing.assert_allclose(result, [[0, 0, 0.1], [0, 0, 0]])
    np.testing.assert_array_equal(result_offsets, [0, 2])
    assert report["cut_ids"] == [0]


def test_repeated_points_still_allow_a_finite_exact_cut():
    points, offsets = pack_strands([[0, 0, 0.1], [0, 0, 0.1], [0, 0, -0.1]])
    result, _, report = cut_strands(points, offsets, plane_z=0)

    assert np.isfinite(result).all()
    np.testing.assert_array_equal(result[0], points[0])
    np.testing.assert_allclose(result[-1], [0, 0, 0])
    assert arc_length(result) == pytest.approx(0.1)
    assert report["cut_ids"] == [0]


def test_empty_single_point_and_zero_length_strands_are_preserved():
    points, offsets = pack_strands([], [[1, 2, 3]], [[0, 0, 0.1], [0, 0, 0.1]])
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    np.testing.assert_array_equal(result, points)
    np.testing.assert_array_equal(result_offsets, offsets)
    assert report["cut_ids"] == []
    assert_report_ids(report)


def test_zero_strands_is_a_valid_empty_result():
    points, offsets = pack_strands()
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    assert result.shape == (0, 3)
    np.testing.assert_array_equal(result_offsets, [0])
    assert report["cut_ids"] == []


def test_multiple_strands_keep_ids_roots_and_offset_boundaries():
    points, offsets = pack_strands(
        [[0, 0, 0.1], [0, 0, -0.1]],
        [[1, 0, 0.1], [1, 0, 0.05]],
        [[2, 0, 0.01], [2, 0, -0.1]],
        [[3, 0, -0.1], [3, 0, -0.2]],
    )
    result, result_offsets, report = cut_strands(points, offsets, plane_z=0)

    assert report["cut_ids"] == [0]
    assert report["protected_ids"] == [2]
    assert 3 in report["unreachable_ids"]
    assert len(result_offsets) == len(offsets)
    assert result_offsets[-1] == len(result)
    for i in range(4):
        np.testing.assert_array_equal(
            strand_at(result, result_offsets, i)[0], strand_at(points, offsets, i)[0]
        )
    for i in (1, 2, 3):
        np.testing.assert_array_equal(
            strand_at(result, result_offsets, i), strand_at(points, offsets, i)
        )


def test_candidates_are_independent_and_do_not_mutate_the_original_asset():
    points, offsets = pack_strands([[0, 0, 1], [0, 0, 0.5], [0, 0, -1]])
    original_points, original_offsets = points.copy(), offsets.copy()

    short, _, _ = cut_strands(points, offsets, plane_z=0.6)
    long, _, _ = cut_strands(points, offsets, plane_z=-0.5)
    long_again, _, _ = cut_strands(original_points, original_offsets, plane_z=-0.5)

    np.testing.assert_array_equal(points, original_points)
    np.testing.assert_array_equal(offsets, original_offsets)
    np.testing.assert_array_equal(long, long_again)
    assert short[-1, 2] == pytest.approx(0.6)
    assert long[-1, 2] == pytest.approx(-0.5)
    assert arc_length(long) > arc_length(short)


def test_hair_roundtrip_retains_strands_empty_strands_and_coordinates(tmp_path):
    points, offsets = pack_strands(
        [[0.0123, -0.0456, 0.0789], [0.11, 0.22, 0.33]], [], [[-1, 2, -3]]
    )
    path = tmp_path / "sample.hair"
    write_hair(path, points, offsets)
    recovered, recovered_offsets = read_hair(path)

    np.testing.assert_allclose(recovered, points, rtol=1e-6, atol=1e-8)
    np.testing.assert_array_equal(recovered_offsets, offsets)
    data = path.read_bytes()
    assert struct.unpack("<II", data[:8]) == (3, 3)
    assert struct.unpack("<3H", data[8:14]) == (2, 0, 1)
    assert len(data) == 8 + 2 * 3 + 12 * 3


def test_hair_roundtrip_allows_zero_strands(tmp_path):
    points, offsets = pack_strands()
    path = tmp_path / "empty.hair"
    write_hair(path, points, offsets)
    recovered, recovered_offsets = read_hair(path)

    assert recovered.shape == (0, 3)
    np.testing.assert_array_equal(recovered_offsets, [0])
    assert path.read_bytes() == struct.pack("<II", 0, 0)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        struct.pack("<I", 1),
        struct.pack("<II", 2, 2) + struct.pack("<H", 2),
        struct.pack("<IIH", 1, 2, 2) + struct.pack("<3f", 0, 0, 1),
        # Header declares two points, but the only strand declares one point.
        struct.pack("<IIH", 1, 2, 1) + struct.pack("<6f", 0, 0, 1, 0, 0, 0),
        # Header declares one point while strand counts require two points.
        struct.pack("<IIH", 1, 1, 2) + struct.pack("<3f", 0, 0, 1),
    ],
    ids=["empty", "short_header", "short_counts", "short_points", "too_many_points", "too_few_points"],
)
def test_hair_reader_rejects_truncation_and_inconsistent_point_counts(tmp_path, data):
    path = tmp_path / "broken.hair"
    path.write_bytes(data)

    with pytest.raises(ValueError):
        read_hair(path)


def test_hair_writer_rejects_counts_that_overflow_uint16(tmp_path):
    points = np.zeros((65536, 3))
    with pytest.raises(ValueError):
        write_hair(tmp_path / "overflow.hair", points, np.array([0, len(points)]))


@pytest.mark.parametrize("offsets", [[1, 2], [0, 2, 1], [0, 3]])
def test_hair_writer_rejects_inconsistent_offsets(tmp_path, offsets):
    points = np.array([[0, 0, 1], [0, 0, 0]], dtype=float)
    with pytest.raises(ValueError):
        write_hair(tmp_path / "invalid.hair", points, np.asarray(offsets))


def test_obj_reader_triangulates_faces_and_reads_slash_indices(tmp_path):
    path = tmp_path / "quad.obj"
    path.write_text(
        "# A quad with unrelated UV and normal indices\n"
        "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n"
        "f 1/9/2 2/8/2 3/7/2 4/6/2\n",
        encoding="utf-8",
    )
    vertices, faces = read_obj(path)

    np.testing.assert_allclose(vertices, [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]])
    np.testing.assert_array_equal(faces, [[0, 1, 2], [0, 2, 3]])


def test_obj_reader_resolves_negative_vertex_indices(tmp_path):
    path = tmp_path / "relative.obj"
    path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\n", encoding="utf-8")
    _, faces = read_obj(path)

    np.testing.assert_array_equal(faces, [[0, 1, 2]])


@pytest.fixture
def evaluation_case(tmp_path):
    """A fully specified 3-point asset whose correct cut is easy to inspect."""
    hair = tmp_path / "source.hair"
    points, offsets = pack_strands([[0, 1, 0], [0, 0.5, 0], [0, -1, 0]])
    write_hair(hair, points, offsets)
    bust = tmp_path / "bust.obj"
    bust.write_text("v 0 0 0\nv 0 1 1\nv 1 1 0\nf 1 2 3\n", encoding="utf-8")
    config = tmp_path / "asset.json"
    config.write_text(json.dumps({
        "asset_id": "test_asset", "input_units": "m",
        "input_coordinate_system": "monohair_y_up",
        "hair_path": str(hair), "bust_path": str(bust),
    }), encoding="utf-8")
    operation = {
        "op": "cut_plane", "region": "all", "cut_below_nose_mm": 100,
        "cut_slope": 0, "min_keep_length_mm": 20,
    }
    plan = {"asset_id": "test_asset", "operations": [operation]}
    target = tmp_path / "target.json"
    target.write_text(json.dumps({
        "asset_id": "test_asset", "template": "bob_plane",
        "target": {"cut_below_nose_mm": 100, "cut_slope": 0},
        "constraints": {
            "allow_length_increase": False, "preserve_roots": True,
            "min_keep_length_mm": 20,
        },
    }), encoding="utf-8")
    run = tmp_path / "run"
    plan["source_target"] = str(target)
    apply_plan(config, plan, run)
    return config, target, run, hair


def test_evaluate_accepts_a_real_valid_cut(evaluation_case):
    config, target, run, _ = evaluation_case
    metrics = evaluate_run(config, run, target)

    assert metrics["constraints_passed"] is True
    assert metrics["target_status"] == "pass"
    assert metrics["target_coverage"] == pytest.approx(1)


def test_evaluate_no_feasible_crossing_reports_partial_without_vacuous_coverage(evaluation_case):
    config, target, original_run, source_path = evaluation_case
    # Both samples are above the target plane. Reaching it would require growth.
    points, offsets = pack_strands([[0, 1, 0], [0, 0.95, 0]])
    write_hair(source_path, points, offsets)
    plan = json.loads((original_run / "plan.json").read_text(encoding="utf-8"))
    no_crossing_run = original_run.parent / "no_crossing_run"
    apply_plan(config, plan, no_crossing_run)

    metrics = evaluate_run(config, no_crossing_run, target)

    assert metrics["constraints_passed"] is True
    assert metrics["target_status"] == "partial"
    assert metrics["target_reachable_strands"] == 0
    assert metrics["target_coverage"] is None
    assert metrics["target_coverage_applicable"] is False
    assert metrics["cut_strands"] == 0
    assert metrics["no_crossing_strands"] == 1


def test_evaluate_accepts_target_match_when_float32_quantizes_the_cut_away(evaluation_case):
    config, target, original_run, source_path = evaluation_case
    # This is just below the 0.9 m plane. Writing the exact intersection back
    # to float32 produces the same coordinate, so a minimum-removal threshold
    # would incorrectly fail a geometrically correct target match.
    points, offsets = pack_strands([[0, 1, 0], [0, 0.89999998, 0]])
    write_hair(source_path, points, offsets)
    plan = json.loads((original_run / "plan.json").read_text(encoding="utf-8"))
    quantized_run = original_run.parent / "quantized_cut_run"
    apply_plan(config, plan, quantized_run)

    metrics = evaluate_run(config, quantized_run, target)
    before, before_offsets = read_hair(source_path)
    after, after_offsets = read_hair(quantized_run / "after.hair")

    np.testing.assert_array_equal(after, before)
    np.testing.assert_array_equal(after_offsets, before_offsets)
    assert metrics["constraints_passed"] is True
    assert metrics["target_status"] == "pass"
    assert metrics["target_reachable_strands"] == 1
    assert metrics["target_coverage_applicable"] is True
    assert metrics["target_coverage"] == pytest.approx(1)


def test_evaluate_detects_original_asset_changes(evaluation_case):
    config, target, run, source_path = evaluation_case
    points, offsets = read_hair(source_path)
    points[-1, 0] += 0.2
    write_hair(source_path, points, offsets)

    with pytest.raises(ValueError):
        evaluate_run(config, run, target)


def test_evaluate_detects_a_changed_fixed_target(evaluation_case):
    config, target, run, _ = evaluation_case
    changed_target = json.loads(target.read_text(encoding="utf-8"))
    changed_target["target"]["cut_below_nose_mm"] = 150
    target.write_text(json.dumps(changed_target), encoding="utf-8")

    with pytest.raises(ValueError):
        evaluate_run(config, run, target)


def test_evaluate_detects_after_file_changes(evaluation_case):
    config, target, run, _ = evaluation_case
    after_path = run / "after.hair"
    points, offsets = read_hair(after_path)
    points[-1, 0] = 0.2
    write_hair(after_path, points, offsets)

    with pytest.raises(ValueError):
        evaluate_run(config, run, target)


def test_evaluate_rejects_endpoint_that_leaves_the_original_strand(evaluation_case):
    config, target, run, _ = evaluation_case
    after_path = run / "after.hair"
    points, offsets = read_hair(after_path)
    # Still on the target plane, still shorter, and still has the exact root.
    # It is nevertheless geometrically invalid: x was zero on the entire source.
    points[-1, 0] = 0.2
    write_hair(after_path, points, offsets)
    meta_path = run / "run_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["after_sha256"] = sha256_file(after_path)
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    metrics = evaluate_run(config, run, target)

    assert metrics["constraints_passed"] is False
    assert metrics["target_status"] == "fail"
