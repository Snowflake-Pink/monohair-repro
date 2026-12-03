"""Tiny real saved cuts prove regional animation timing and outside protection.

These tests run geometry and NPZ preparation only, without Blender or assets.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import haircut_animation_data as animation
import haircut_tool as core


def pack(curves):
    arrays = [np.asarray(curve, np.float32).reshape(-1, 3) for curve in curves]
    return np.concatenate(arrays), np.r_[0, np.cumsum([len(c) for c in arrays])].astype(np.int64)


def write_json(path, value):
    Path(path).write_text(json.dumps(value), encoding='utf-8')


@pytest.fixture
def regional_animation(tmp_path):
    # Work-space +Y is back. The bust centre is deliberately away from (0, 0).
    cx, cy = .04, .06
    working = [
        [[cx + .12, cy, 1.1], [cx + .12, cy, .95], [cx + .12, cy, .7]],
        [[cx, cy + .12, 1.1], [cx, cy + .12, .95], [cx, cy + .12, .89],
         [cx + .20, cy, .84], [cx + .20, cy - .1, .7]],
        [[cx - .12, cy, 1.1], [cx - .12, cy, .95], [cx - .12, cy, .7]],
        [[cx, cy - .12, 1.1], [cx, cy - .12, .95], [cx, cy - .12, .7]],
        [[cx - .04, cy + .12, 1.1], [cx - .04, cy + .12, .95], [cx - .04, cy + .12, .7]],
        [[cx, cy + .10, .83], [cx, cy + .10, .8]],  # Back, but already below cut.
        [],
        [[cx, cy - .1, 1.]],
    ]
    raw_curves = [np.asarray([[x, z, -y] for x, y, z in c], np.float32).reshape(-1, 3)
                  for c in working]
    points, offsets = pack(raw_curves)
    source = tmp_path / 'source.hair'
    core.write_hair(source, points, offsets)
    bust = tmp_path / 'bust.obj'
    bust.write_text('v -.16 1 .14\nv .24 1 .14\nv .24 1 -.26\nv -.16 1 -.26\n'
                    'v .04 0 -.06\nf 1 2 3\nf 1 3 4\n', encoding='utf-8')
    config = tmp_path / 'asset.json'
    write_json(config, {'asset_id': 'regional_animation', 'hair_path': str(source),
                        'bust_path': str(bust), 'input_units': 'm',
                        'input_coordinate_system': 'monohair_y_up', 'point_order': 'root_to_tip'})
    return {'root': tmp_path, 'config': config, 'source': source, 'bust': bust,
            'points': points, 'offsets': offsets}


def saved_run(case, *, height=140, region='back', name='cut'):
    run = case['root'] / name
    plan = {'asset_id': 'regional_animation', 'operations': [
        {'op': 'cut_plane', 'region': region, 'cut_below_nose_mm': height,
         'cut_slope': 0, 'min_keep_length_mm': 20}]}
    core.apply_plan(case['config'], plan, run)
    return run


def prepare(case, run, *, name='animation', n_strands=99):
    out = case['root'] / f'{name}.npz'
    result = animation.prepare_animation(case['config'], run / 'after.hair', out,
                                         n_strands=n_strands, fps=24, frames=50,
                                         sweep_start=10, sweep_end=30)
    return out, result


def assert_rejected(case, run, *, n_strands=99):
    with pytest.raises((ValueError, OSError, KeyError)):
        prepare(case, run, n_strands=n_strands)
    assert not (case['root'] / 'animation.npz').exists()


def test_region_metadata_sampling_and_quarter_turn_sweep(regional_animation):
    case = regional_animation
    run = saved_run(case)
    out, result = prepare(case, run)
    saved = core.read_json(run / 'run_meta.json')
    assert result['selected_region'] == 'back'
    assert result['partition'] == saved['partition']
    np.testing.assert_allclose(result['sweep_center_xy_m'], saved['partition']['center_xy_m'])
    assert result['sweep_phi_start'] == pytest.approx(3 * math.pi / 4)
    assert result['sweep_angle_span'] == pytest.approx(math.pi / 2)
    with np.load(out, allow_pickle=False) as data, np.load(run / 'region_labels.npz') as original:
        assert data['region_labels'].dtype == np.int8
        assert data['region_mask'].dtype == np.bool_
        assert data['sweep_u'].dtype == np.float32
        np.testing.assert_array_equal(data['region_labels'], original['labels'][data['ids']])
        np.testing.assert_array_equal(data['region_mask'], original['selected_mask'][data['ids']])
        assert data['region_mask'].shape == data['ids'].shape
        assert np.all(data['cut_mask'] <= data['region_mask'])
        assert ((data['sweep_u'][data['cut_mask']] >= 0) & (data['sweep_u'][data['cut_mask']] <= 1)).all()
        assert ((data['cut_frame'][data['cut_mask']] >= 10) & (data['cut_frame'][data['cut_mask']] <= 30)).all()
        assert (data['cut_frame'][~data['cut_mask']] == -1).all()


def test_region_and_cut_timing_use_original_reference_anchor_not_saved_tip(regional_animation):
    case = regional_animation
    run = saved_run(case, height=140)
    out, result = prepare(case, run)
    asset = core.load_asset(case['config'])
    reference = asset['nose'][2] - .105
    center = np.asarray(result['sweep_center_xy_m'])
    with np.load(out, allow_pickle=False) as data:
        sid1 = int(np.flatnonzero(data['ids'] == 1)[0])
        # This source strand is back at the reference plane but curls to right
        # below it. The later saved tip must not reassign its region or timing.
        tip_angle = math.atan2(*(data['cut_points'][sid1, :2] - center)[::-1])
        assert abs(tip_angle) < math.pi / 4
        assert data['region_labels'][sid1] == 1
        for owner in np.flatnonzero(data['cut_mask']):
            sid = data['ids'][owner]
            curve = asset['work'][asset['off'][sid]:asset['off'][sid + 1]]
            d = curve[:, 2] - reference
            hits = np.flatnonzero((d[:-1] >= 0) & (d[1:] < 0))
            if len(hits):
                j = hits[0]
                anchor = curve[j, :2] + d[j] / (d[j] - d[j + 1]) * (curve[j + 1, :2] - curve[j, :2])
            else:
                anchor = curve[np.argmin(abs(d)), :2]
            delta = anchor - center
            phi = math.atan2(delta[1], delta[0])
            expected_u = ((3 * math.pi / 4 - phi) % (2 * math.pi)) / (math.pi / 2)
            assert 0 <= expected_u <= 1
            assert data['sweep_u'][owner] == pytest.approx(expected_u, abs=1e-6)
            # Timing is calculated before the presentation float32 conversion.
            assert data['cut_frame'][owner] == 10 + math.ceil(expected_u * 20)


def test_membership_and_sweep_progress_stay_fixed_when_candidate_length_changes(regional_animation):
    case = regional_animation
    first = saved_run(case, height=105, name='shorter')
    second = saved_run(case, height=140, name='longer')
    out1, meta1 = prepare(case, first, name='first')
    out2, meta2 = prepare(case, second, name='second')
    assert meta1['partition'] == meta2['partition']
    with np.load(out1, allow_pickle=False) as a, np.load(out2, allow_pickle=False) as b:
        for name in ('ids', 'region_labels', 'region_mask'):
            np.testing.assert_array_equal(a[name], b[name])
        common_cuts = a['cut_mask'] & b['cut_mask']
        assert common_cuts.any()
        np.testing.assert_array_equal(a['sweep_u'][common_cuts], b['sweep_u'][common_cuts])
        np.testing.assert_array_equal(a['cut_frame'][common_cuts], b['cut_frame'][common_cuts])
        assert not np.array_equal(a['cut_points'], b['cut_points'])


def test_every_frame_protects_outside_and_unchanged_curves_and_has_no_outside_tail(regional_animation):
    case = regional_animation
    out, _ = prepare(case, saved_run(case))
    with np.load(out, allow_pickle=False) as data:
        outside_points = np.repeat(~data['region_mask'], data['counts'])
        unchanged_points = np.repeat(~data['cut_mask'], data['counts'])
        assert outside_points.any() and data['clip_owner'].size > 0
        assert data['region_mask'][data['clip_owner']].all()
        for frame in range(1, 51):
            state = animation.frame_state(data, frame)
            np.testing.assert_array_equal(state['pos'][outside_points], data['pos'][outside_points])
            np.testing.assert_array_equal(state['pos'][unchanged_points], data['pos'][unchanged_points])
            assert not state['cut_mask'][~data['region_mask']].any()
        np.testing.assert_array_equal(animation.frame_state(data, 1)['pos'], data['pos'])
        np.testing.assert_array_equal(animation.frame_state(data, 50)['pos'], data['after_pos_for_fixed_topology'])
        assert animation.frame_state(data, 50)['clip_visible'].all()


@pytest.mark.parametrize('damage', ['missing', 'labels', 'mask', 'ids', 'length', 'dtype'])
def test_missing_or_forged_region_sidecar_is_rejected(regional_animation, damage):
    case = regional_animation
    run = saved_run(case)
    path = run / 'region_labels.npz'
    if damage == 'missing':
        path.unlink()
    else:
        with np.load(path, allow_pickle=False) as data:
            arrays = {name: data[name].copy() for name in data.files}
        if damage == 'labels':
            arrays['labels'][0] = 1
        elif damage == 'mask':
            arrays['selected_mask'][0] = True
        elif damage == 'ids':
            arrays['original_id'][0] = 99
        elif damage == 'length':
            arrays['labels'] = arrays['labels'][:-1]
        else:
            arrays['labels'] = arrays['labels'].astype(np.int64)
        np.savez(path, **arrays)
    assert_rejected(case, run)


@pytest.mark.parametrize('field', ['hair_sha256', 'after_sha256'])
def test_regional_run_requires_matching_source_and_after_provenance(regional_animation, field):
    case = regional_animation
    run = saved_run(case)
    path = run / 'run_meta.json'
    metadata = core.read_json(path)
    metadata[field] = '0' * 64
    write_json(path, metadata)
    assert_rejected(case, run)


def test_legal_but_outside_shortening_is_rejected_even_outside_preview_sample(regional_animation):
    case = regional_animation
    run = saved_run(case)
    after = run / 'after.hair'
    points, offsets = core.read_hair(after)
    # sid 0 is right, not back. This is a geometrically legal cut on the
    # original final segment, so only the regional protection can reject it.
    points[offsets[1] - 1, 1] = .8
    core.write_hair(after, points, offsets)
    metadata = core.read_json(run / 'run_meta.json')
    metadata['after_sha256'] = core.sha256_file(after)
    write_json(run / 'run_meta.json', metadata)
    changed, _ = animation.validate_saved_haircut(case['points'], case['offsets'], points, offsets)
    assert changed[0]
    assert_rejected(case, run, n_strands=1)


def test_old_all_mode_without_sidecar_keeps_full_turn_timing(regional_animation):
    case = regional_animation
    run = saved_run(case, region='all')
    assert not (run / 'region_labels.npz').exists()
    out, result = prepare(case, run)
    with np.load(out, allow_pickle=False) as data:
        angles = np.arctan2(data['cut_points'][:, 1], data['cut_points'][:, 0])
        u = np.mod(-math.pi / 2 - angles, 2 * math.pi) / (2 * math.pi)
        expected = 10 + np.ceil(u * 20).astype(np.int32)
        np.testing.assert_array_equal(data['cut_frame'][data['cut_mask']], expected[data['cut_mask']])
        assert (data['cut_frame'][~data['cut_mask']] == -1).all()
    assert result.get('selected_region', 'all') == 'all'
    assert result.get('sweep_angle_span', 2 * math.pi) == pytest.approx(2 * math.pi)
