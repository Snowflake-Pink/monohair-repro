import numpy as np
import pytest

from hair_ops.model import load_asset
from hair_ops.operators import execute
from hair_ops.planner import sample as sampling
from hair_ops.planner.forward import keep_lengths, selection_mask
from hair_ops.planner.target import LengthTarget
from planner_assets import make_dome, plan_of


@pytest.fixture
def dome(tmp_path):
    return make_dome(tmp_path)


def real_lengths(dome, operations):
    state = load_asset(dome["config"], dome["root"])
    for operation in operations:
        execute(state, operation, dome["root"])
    return state.lengths()


def planned_lengths(dome, operations, **kw):
    state = load_asset(dome["config"], dome["root"])
    sample = sampling.from_state(state, **kw)
    return sample, keep_lengths(sample, operations)


BACK = {"regions": ["back"]}
OPERATIONS = {
    "level_plane": [{"id": "a", "type": "cut_plane", "height_below_nose_mm": 40, "slope": .2}],
    "guide_plane": [{"id": "a", "type": "cut_plane", "guide": {"type": "plane", "point_mm": [10, 0, 250], "normal": [.3, -.2, 1]}}],
    "plane_jitter": [{"id": "a", "type": "cut_plane", "height_below_nose_mm": 60, "jitter_mm": 8, "seed": 11}],
    "plane_region": [{"id": "a", "type": "cut_plane", "height_below_nose_mm": 20, "selection": {"regions": ["front", "left"]}}],
    "uniform": [{"id": "a", "type": "cut_length", "length_mm": 150, "jitter_mm": 5}],
    "uniform_protected": [{"id": "a", "type": "cut_length", "length_mm": 15, "selection": BACK}],
    "lifted_plane": [{"id": "a", "type": "cut_lifted", "elevation_deg": 60, "overdirection_deg": 25,
                      "guide": {"type": "plane", "point_mm": [0, 0, 520], "normal": [0, .2, 1]}}],
    "lifted_low": [{"id": "a", "type": "cut_lifted", "elevation_deg": 10, "jitter_mm": 3,
                    "guide": {"type": "plane", "point_mm": [0, 0, 180], "normal": [0, 0, 1]}, "min_keep_length_mm": 5}],
    "stationary": [{"id": "a", "type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [0, -60, 470]},
                    "selection": {"azimuth_deg": [200, 340], "root_height_mm": [330, 400]}}],
    "thin": [{"id": "a", "type": "thin", "probability": .4, "keep_fraction_range": [.5, .9], "seed": 5}],
    "sequence": [{"id": "a", "type": "cut_plane", "height_below_nose_mm": 90, "slope": -.1},
                 {"id": "b", "type": "cut_lifted", "elevation_deg": 90, "guide": {"type": "plane", "point_mm": [0, 0, 560], "normal": [0, 0, 1]}, "selection": BACK},
                 {"id": "c", "type": "thin", "probability": .3, "keep_fraction_range": [.6, .95]},
                 {"id": "d", "type": "cut_plane", "height_below_nose_mm": 60, "selection": {"regions": ["front"]}},
                 {"id": "e", "type": "dye", "color": "#aa5522"},
                 {"id": "f", "type": "cut_length", "length_mm": 120, "selection": {"root_height_mm": [380, 500]}}],
}


@pytest.mark.parametrize("name", OPERATIONS)
def test_forward_model_matches_real_operators(dome, name):
    operations = OPERATIONS[name]
    sample, planned = planned_lengths(dome, operations)
    real = real_lengths(dome, operations)[sample.ids]
    assert np.allclose(planned, real, atol=1e-9, rtol=0)
    if name != "uniform_protected":
        assert np.count_nonzero(planned < sample.length - 1e-6) > 10          # the case really cuts something


def test_protected_strands_stay_whole(dome):
    sample, planned = planned_lengths(dome, OPERATIONS["uniform_protected"])
    assert np.array_equal(planned, sample.length)


def test_subsample_uses_original_ids_and_agrees_with_full_sample(dome):
    operations = OPERATIONS["sequence"]
    full, planned_full = planned_lengths(dome, operations)
    part, planned_part = planned_lengths(dome, operations, max_strands=90)
    assert part.count == 90 and np.all(np.isin(part.ids, full.ids))
    assert np.array_equal(planned_part, planned_full[np.searchsorted(full.ids, part.ids)])
    chosen = {"strand_ids": part.ids[:20].tolist(), "regions": ["back", "left"]}
    assert np.array_equal(selection_mask(part, chosen)[:20], np.isin(part.labels[:20], [1, 2]))
    assert not selection_mask(part, chosen)[20:].any()


def test_point_at_follows_the_strand(dome):
    state = load_asset(dome["config"], dome["root"])
    sample = sampling.from_state(state)
    assert np.allclose(sample.point_at(np.zeros(sample.count)), sample.roots)
    assert np.allclose(sample.point_at(sample.length + 1), sample.points[sample.offsets[1:] - 1])
    half = sample.point_at(np.full(sample.count, .0525))          # between the 11th and 12th vertex
    assert np.allclose(half, .5 * (sample.points[sample.offsets[:-1] + 10] + sample.points[sample.offsets[:-1] + 11]), atol=1e-6)   # float32 file


def test_perm_is_refused(dome):
    with pytest.raises(ValueError, match="cut operations only"):
        planned_lengths(dome, [{"id": "p", "type": "perm", "rod_diameter_mm": 20, "time_s": 600}])


def test_plan_target_covers_every_strand_and_round_trips(dome, tmp_path):
    state = load_asset(dome["config"], dome["root"])
    target = LengthTarget.from_plan(state, plan_of("dome", *OPERATIONS["sequence"][:2]))
    assert len(target.strand_ids) == state.count
    assert np.allclose(target.keep_length_m, real_lengths(dome, OPERATIONS["sequence"][:2]), atol=1e-9)
    target.save(tmp_path / "target.npz")
    again = LengthTarget.from_npz(tmp_path / "target.npz")
    sample = sampling.from_state(state, max_strands=50)
    assert np.array_equal(again.on(sample), target.keep_length_m[sample.ids])
    with pytest.raises(ValueError, match="cover"):
        LengthTarget(sample.ids[:10], np.ones(10)).on(sample)
