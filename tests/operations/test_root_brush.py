"""A saved brush selects real original material, not only display curves."""
import copy

import numpy as np
import pytest

from conftest import make_plan
from hair_ops import io
from hair_ops.model import load_asset, select
from hair_ops.operators import execute
from hair_ops.plan import validate_plan
from hair_ops.preview import build_process_preview


def stamp(center, radius=5, mode="add"):
    return {"center_mm": list(center), "radius_mm": radius, "mode": mode}


def at_root(state, sid, radius=5, mode="add"):
    return stamp(state.roots[sid] * 1000, radius, mode)


def test_missing_brush_keeps_region_mode_but_empty_or_first_subtract_selects_nothing(asset):
    state = load_asset(asset["config"], asset["root"])
    assert select(state, {}).any()
    assert not select(state, {"root_brush": []}).any()
    assert not select(state, {"root_brush": [at_root(state, 0, mode="subtract")]}).any()


def test_ordered_add_subtract_readd_and_duplicate_stamp_are_deterministic(asset):
    state = load_asset(asset["config"], asset["root"])
    a, b = at_root(state, 0), at_root(state, 1)
    subtract_a = {**a, "mode": "subtract"}
    def ids(stamps): return np.flatnonzero(select(state, {"root_brush": stamps})).tolist()
    assert ids([a, a, b]) == [0, 1]
    assert ids([a, b, subtract_a]) == [1]
    assert ids([a, b, subtract_a, a]) == [0, 1]
    assert ids([a, {**a, "mode": "subtract"}]) == []


def test_brush_intersects_every_existing_filter_and_preserves_original_ids(asset):
    state = load_asset(asset["config"], asset["root"])
    brush = [at_root(state, i) for i in range(8)]
    assert np.flatnonzero(select(state, {"root_brush": brush, "regions": ["right"]})).tolist() == [0, 7]
    selected = {"root_brush": brush, "regions": ["all"], "strand_ids": [0, 1, 2],
                "root_height_mm": [290, 310], "azimuth_deg": [-45, 45]}
    assert np.flatnonzero(select(state, selected)).tolist() == [0]
    assert not select(state, {**selected, "root_height_mm": [400, 500]}).any()
    assert not select(state, {"root_brush": [at_root(state, 0)], "regions": ["left"]}).any()


def test_brush_sphere_uses_mm_inclusive_boundary_and_excludes_empty_curves(asset):
    state = load_asset(asset["config"], asset["root"])
    state.roots = np.zeros_like(state.roots)
    state.roots[0, 0] = .005
    state.roots[1, 0] = .005001
    mask = select(state, {"root_brush": [stamp([0, 0, 0], 5)]})
    assert mask[0] and not mask[1]
    assert not mask[-1]  # Empty material must never become selected.


def test_saved_brush_operates_on_all_neighbour_roots_not_a_sample_id_list(asset):
    state = load_asset(asset["config"], asset["root"])
    # A real loaded state can contain several roots in the same small bundle.
    # They retain their original IDs even if only one was used as the UI anchor.
    state.roots[1] = state.roots[0] + [0.001, 0, 0]
    brush = [at_root(state, 0)]
    assert np.flatnonzero(select(state, {"root_brush": brush})).tolist() == [0, 1]
    assert np.flatnonzero(select(state, {"root_brush": brush, "strand_ids": [0]})).tolist() == [0]


@pytest.mark.parametrize("kind", ["cut_length", "perm"])
def test_real_local_cut_and_perm_leave_every_outside_curve_and_material_unchanged(asset, kind):
    state = load_asset(asset["config"], asset["root"])
    before_current = [q.copy() for q in state.current]
    before_rest = [q.copy() for q in state.rest]
    before_material = [q.copy() for q in state.material_s]
    roots = state.roots.copy()
    operation = {"id": "local", "type": kind, "selection": {"root_brush": [at_root(state, 0)]}}
    if kind == "cut_length":
        operation["length_mm"] = 100
    else:
        operation.update(rod_diameter_mm=24, time_s=900, zone={"from_tip_mm": 60})
    validate_plan(make_plan(operation))
    result = execute(state, operation, asset["root"])
    assert result["selected_strands"] == 1
    assert result["changed_ids"] == [0]
    assert result["changed_strands"] == 1
    for i in range(1, state.count):
        assert np.array_equal(state.current[i], before_current[i])
        assert np.array_equal(state.rest[i], before_rest[i])
        assert np.array_equal(state.material_s[i], before_material[i])
    assert np.array_equal(state.roots, roots)
    assert np.array_equal(np.flatnonzero(select(state, operation["selection"])), [0])


def test_brush_coordinates_are_centered_working_roots_not_native_asset_points(asset):
    config, directory = asset["config"], asset["directory"]
    translation = io.native(np.array([[.4, -.25, .7]]))[0]
    points, offsets = io.read_hair(directory / "source.hair")
    io.write_hair(directory / "source.hair", points + translation, offsets)
    for name in ("bust.obj", "scalp.obj"):
        vertices, faces = io.read_obj(directory / name)
        lines = ["v " + " ".join(map(str, p)) for p in vertices + translation]
        lines += ["f " + " ".join(str(x + 1) for x in face) for face in faces]
        (directory / name).write_text("\n".join(lines) + "\n")
    state = load_asset(config, asset["root"])
    root = io.working(points[:1] + translation, state.shift)[0]
    assert np.allclose(root, state.roots[0])
    assert np.flatnonzero(select(state, {"root_brush": [stamp(root * 1000)]})).tolist() == [0]
    assert not select(state, {"root_brush": [stamp((points[0] + translation) * 1000)]}).any()


def test_sampled_preview_matches_full_execution_for_same_saved_root_brush(asset):
    state = load_asset(asset["config"], asset["root"])
    valid = np.array([i for i, curve in enumerate(state.current) if len(curve) >= 2])
    display_ids = np.sort(np.random.default_rng(7).choice(valid, 4, replace=False))
    anchor = int(next(i for i in display_ids if i < 8))
    operation = {"id": "local", "type": "cut_length", "length_mm": 100,
                 "selection": {"root_brush": [at_root(state, anchor)]}}
    result = execute(state, operation, asset["root"])
    assert result["changed_ids"] == [anchor]
    out = asset["root"] / "brush_preview"
    build_process_preview(asset["config"], make_plan(operation), out, root=asset["root"], preview_strands=4)
    descriptor, raw = io.read_json(out / "preview.json"), (out / "preview.bin").read_bytes()
    def array(name):
        spec = descriptor["arrays"][name]
        return np.frombuffer(raw, spec["dtype"], count=int(np.prod(spec["shape"])),
                             offset=spec["byte_offset"]).reshape(spec["shape"])
    assert np.array_equal(array("strand_ids"), display_ids)
    expected, expected_offsets = io.pack([state.current[i] for i in display_ids])
    final = descriptor["stages"][-1]
    assert np.array_equal(array(final["offsets"]), expected_offsets)
    assert np.array_equal(array(final["current"]), io.working(expected, state.shift).astype("<f4"))


OPERATIONS = [
    {"type": "cut_plane", "height_below_nose_mm": 100},
    {"type": "cut_lifted", "guide": {"type": "plane", "point_mm": [210, 0, 0], "normal": [1, 0, 0]}},
    {"type": "cut_length", "length_mm": 100},
    {"type": "thin", "probability": .3, "keep_fraction_range": [.6, .9]},
    {"type": "perm", "rod_diameter_mm": 24, "time_s": 900},
]


@pytest.mark.parametrize("operation", OPERATIONS)
def test_every_operation_schema_accepts_empty_and_ordered_root_brush(operation):
    for brush in ([], [stamp([80, 0, 300]), stamp([80, 0, 300], mode="subtract")]):
        plan = make_plan({"id": "local", **copy.deepcopy(operation), "selection": {"root_brush": brush}})
        assert validate_plan(plan) == plan


@pytest.mark.parametrize("bad", [
    None, {}, [None], [stamp([0, 0])], [stamp([0, 0, 0, 0])],
    [stamp([float("nan"), 0, 0])], [stamp([float("inf"), 0, 0])],
    [stamp([0, 0, 0], 0)], [stamp([0, 0, 0], 30.01)], [stamp([0, 0, 0], True)],
    [stamp([0, 0, 0], mode="toggle")], [{**stamp([0, 0, 0]), "path": "anything"}],
    [{"center_mm": [0, 0, 0], "radius_mm": 8}], [stamp([0, 0, 0])] * 129,
])
def test_invalid_or_oversized_brush_is_rejected_by_authoritative_schema(bad):
    plan = make_plan({"id": "local", "type": "cut_length", "length_mm": 100,
                      "selection": {"root_brush": bad}})
    with pytest.raises(ValueError):
        validate_plan(plan)
