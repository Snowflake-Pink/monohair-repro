"""Independent tiny geometry checks for saved-haircut animation fidelity."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.haircut_animation_data import prepare_animation, frame_state, validate_saved_haircut
from scripts.haircut_tool import read_hair, sha256_file, write_hair


def pack(curves):
    arrays = [np.asarray(c, dtype=np.float32).reshape(-1, 3) for c in curves]
    return np.concatenate(arrays), np.r_[0, np.cumsum([len(c) for c in arrays])].astype(np.int64)


@pytest.fixture
def saved_cut(tmp_path):
    curves = [
        [[.10, 1.6, .10], [.11, 1.4, .10], [.12, 1.2, .10], [.13, 1.1, .10]],
        [[-.10, 1.6, -.10], [-.11, 1.4, -.10], [-.12, 1.2, -.10]],
        [[.10, 1.6, -.10], [.11, 1.4, -.10], [.12, 1.2, -.10]],
        [],
        [[0, 1.65, 0]],
        [[-.10, 1.6, .10], [-.11, 1.4, .10], [-.12, 1.2, .10]],
        [[.15, 1.6, 0], [.16, 1.4, 0], [.17, 1.2, 0]],
    ]
    arrays = [np.asarray(c, dtype=np.float32).reshape(-1, 3) for c in curves]
    after = [a.copy() for a in arrays]
    after[0] = np.vstack((arrays[0][:2], (arrays[0][1] + arrays[0][2]) / 2))
    after[1] = arrays[1][:2].copy()  # Cut exactly at an existing vertex.
    after[5][-1] = (arrays[5][1] + arrays[5][2]) / 2  # Equal counts, shorter last segment.
    after[6] = arrays[6][:1].copy()  # A saved one-point retained curve.
    p, off = pack(arrays)
    a, aoff = pack(after)
    source_path, after_path = tmp_path / 'source.hair', tmp_path / 'after.hair'
    write_hair(source_path, p, off)
    write_hair(after_path, a, aoff)
    bust = tmp_path / 'bust.obj'
    bust.write_text('v -.1 1 -.1\nv .1 1 -.1\nv 0 1.5 .1\nf 1 2 3\n', encoding='utf-8')
    config = tmp_path / 'asset.json'
    config.write_text(json.dumps({'asset_id': 'tiny', 'hair_path': str(source_path),
                                  'bust_path': str(bust), 'input_units': 'm',
                                  'input_coordinate_system': 'monohair_y_up', 'point_order': 'root_to_tip'}),
                      encoding='utf-8')
    return {'config': config, 'after': after_path, 'source': source_path, 'bust': bust,
            'p': p, 'off': off, 'a': a, 'aoff': aoff, 'out': tmp_path / 'animation.npz'}


def prepare(fixture, **kwargs):
    return prepare_animation(fixture['config'], fixture['after'], fixture['out'],
                             n_strands=99, fps=24, frames=50, sweep_start=10, sweep_end=30, **kwargs)


def working(curve, shift):
    result = np.column_stack((curve[:, 0], -curve[:, 2], curve[:, 1])).astype(np.float32)
    result -= shift.astype(np.float32)
    return result


def test_first_frame_is_original_and_last_frame_is_exact_saved_after(saved_cut):
    result = prepare(saved_cut)
    assert result['model_calls'] == 0
    assert result['verification']['changed_strands'] == 4
    assert result['verification']['validated_strands'] == 7
    with np.load(saved_cut['out'], allow_pickle=False) as data:
        start, finish = frame_state(data, 1), frame_state(data, 50)
        assert not start['cut_mask'].any()
        assert not start['clip_visible'].any()
        np.testing.assert_array_equal(start['pos'], data['pos'])
        np.testing.assert_array_equal(finish['pos'], data['after_pos_for_fixed_topology'])
        np.testing.assert_array_equal(finish['cut_mask'], data['cut_mask'])
        assert finish['clip_visible'].all()
        for i, sid in enumerate(data['ids']):
            m = int(data['after_counts'][i])
            first, end = data['off'][i:i + 2]
            expected = working(saved_cut['a'][saved_cut['aoff'][sid]:saved_cut['aoff'][sid + 1]], data['shift'])
            np.testing.assert_array_equal(finish['pos'][first:first + m], expected)
            np.testing.assert_array_equal(finish['pos'][first], start['pos'][first])
            if end > first + m:
                np.testing.assert_array_equal(finish['pos'][first + m:end], np.tile(expected[-1], (end - first - m, 1)))


def test_tails_begin_at_exact_saved_tip_and_continue_original_geometry(saved_cut):
    prepare(saved_cut)
    with np.load(saved_cut['out'], allow_pickle=False) as data:
        np.testing.assert_array_equal(data['ids'], [0, 1, 2, 5, 6])
        np.testing.assert_array_equal(data['cut_mask'], [True, True, False, True, True])
        np.testing.assert_array_equal(data['clip_owner'], [0, 1, 3, 4])
        for i, owner in enumerate(data['clip_owner']):
            first, end = data['clip_off'][i:i + 2]
            tail = data['clip_pos'][first:end]
            source_start, source_end = data['off'][owner:owner + 2]
            retained = data['after_counts'][owner]
            np.testing.assert_array_equal(tail[0], data['cut_points'][owner])
            np.testing.assert_array_equal(tail[1:], data['pos'][source_start + retained - 1:source_end])
            instant = frame_state(data, int(data['clip_cut_frame'][i]))
            np.testing.assert_array_equal(instant['clip_pos'][first:end], tail)
            assert instant['clip_visible'][i]
            assert not frame_state(data, int(data['clip_cut_frame'][i]) - 1)['clip_visible'][i]
        # Existing-vertex clipping intentionally repeats that vertex once.
        vertex_clip = data['clip_pos'][data['clip_off'][1]:data['clip_off'][2]]
        np.testing.assert_array_equal(vertex_clip[0], vertex_clip[1])


def test_saved_inputs_and_output_coordinates_are_unchanged(saved_cut):
    hashes = {k: sha256_file(saved_cut[k]) for k in ('config', 'source', 'after', 'bust')}
    result = prepare(saved_cut)
    for k in hashes:
        assert sha256_file(saved_cut[k]) == hashes[k]
    assert result['sha256']['after_hair'] == hashes['after']
    assert result['sha256']['source_hair'] == hashes['source']
    with np.load(saved_cut['out'], allow_pickle=False) as data:
        assert data['pos'].dtype == np.float32
        assert data['bust_v'].dtype == np.float32
        assert data['after_pos_for_fixed_topology'].dtype == np.float32
        expected_shift = np.array([(.17 - .12) / 2, 0, 1.])
        np.testing.assert_allclose(data['shift'], expected_shift, atol=1e-8)


def test_same_seed_selects_same_original_viewer_ids_and_all_arrays(saved_cut):
    prepare(saved_cut)
    path1 = saved_cut['out']
    saved_cut['out'] = path1.with_name('other.npz')
    prepare(saved_cut)
    with np.load(path1, allow_pickle=False) as first, np.load(saved_cut['out'], allow_pickle=False) as second:
        assert set(first.files) == set(second.files)
        for name in first.files:
            np.testing.assert_array_equal(first[name], second[name])
    few_path = saved_cut['out'].with_name('few.npz')
    prepare_animation(saved_cut['config'], saved_cut['after'], few_path, n_strands=3)
    expected = np.sort(np.random.default_rng(7).choice([0, 1, 2, 5, 6], 3, replace=False))
    with np.load(few_path, allow_pickle=False) as few:
        np.testing.assert_array_equal(few['ids'], expected)


def test_cut_times_follow_single_angular_sweep_and_unchanged_curves_never_cut(saved_cut):
    prepare(saved_cut)
    with np.load(saved_cut['out'], allow_pickle=False) as data:
        angles = np.arctan2(data['cut_points'][:, 1], data['cut_points'][:, 0])
        u = np.mod(-np.pi / 2 - angles, 2 * np.pi) / (2 * np.pi)
        expected = 10 + np.ceil(u * 20).astype(np.int32)
        np.testing.assert_array_equal(data['cut_frame'][data['cut_mask']], expected[data['cut_mask']])
        assert (data['cut_frame'][~data['cut_mask']] == -1).all()
        assert data['cut_frame'].max() <= 30
        for frame in range(1, 51):
            state = frame_state(data, frame)
            assert not state['cut_mask'][~data['cut_mask']].any()


def test_falling_tails_follow_documented_acceleration_radial_drift_and_floor(saved_cut):
    result = prepare(saved_cut)
    assert result['gravity_m_s2'] == 1.6
    assert result['radial_speed_m_s'] == .12
    assert result['floor_z_m'] == -.045
    with np.load(saved_cut['out'], allow_pickle=False) as data:
        state = frame_state(data, 50)
        age = (50 - data['clip_cut_frame']) / 24
        direction = data['clip_centers'].astype(np.float64)
        direction[:, 2] = 0
        direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-12)
        translation = direction * (.12 * age[:, None])
        translation[:, 2] -= .5 * 1.6 * age ** 2
        expected = data['clip_pos'] + np.repeat(translation, data['clip_counts'], axis=0).astype(np.float32)
        expected[:, 2] = np.maximum(expected[:, 2], -.043)
        np.testing.assert_array_equal(state['clip_pos'], expected)
        assert state['clip_pos'][:, 2].min() >= np.float32(-.043)


@pytest.mark.parametrize('problem', ['root', 'prefix', 'off_segment', 'extended_tip', 'growth', 'deleted', 'strand_ids'])
def test_invalid_saved_geometry_is_rejected_before_output(saved_cut, problem):
    a, off = read_hair(saved_cut['after'])
    if problem == 'root':
        a[0, 0] += .01
    elif problem == 'prefix':
        a[1, 0] += .01
    elif problem == 'off_segment':
        a[2, 2] += .01
    elif problem == 'extended_tip':
        a[2] = [1, 1, 1]
    elif problem == 'growth':
        a = np.vstack((a[:3], a[2], a[3:]))
        off[1:] += 1
        a = np.vstack((a[:4], a[3], a[4:]))
        off[1:] += 1
    elif problem == 'deleted':
        a = a[3:]
        off[1:] -= 3
    elif problem == 'strand_ids':
        off = np.r_[off, off[-1]]
    write_hair(saved_cut['after'], a, off)
    with pytest.raises(ValueError):
        prepare(saved_cut)
    assert not saved_cut['out'].exists()


@pytest.mark.parametrize('options', [
    {'n_strands': 0}, {'n_strands': True}, {'seed': -1}, {'seed': 1.5},
    {'fps': 0}, {'frames': 2}, {'sweep_start': 1}, {'sweep_start': 300},
    {'sweep_end': 300}, {'sweep_start': 20, 'sweep_end': 20},
])
def test_invalid_animation_parameters_are_rejected(saved_cut, options):
    with pytest.raises(ValueError):
        prepare_animation(saved_cut['config'], saved_cut['after'], saved_cut['out'], **options)
    assert not saved_cut['out'].exists()


def test_output_is_fresh_npz_and_cannot_overwrite_an_input(saved_cut):
    saved_cut['out'].write_bytes(b'preserve me')
    with pytest.raises(FileExistsError):
        prepare(saved_cut)
    assert saved_cut['out'].read_bytes() == b'preserve me'
    with pytest.raises(ValueError, match='npz'):
        prepare_animation(saved_cut['config'], saved_cut['after'], saved_cut['after'])


def test_unsupported_coordinates_and_point_order_are_rejected(saved_cut):
    cfg = json.loads(saved_cut['config'].read_text())
    cfg['point_order'] = 'tip_to_root'
    saved_cut['config'].write_text(json.dumps(cfg))
    with pytest.raises(ValueError, match='root-to-tip'):
        prepare(saved_cut)
    cfg['point_order'] = 'root_to_tip'
    cfg['input_units'] = 'mm'
    saved_cut['config'].write_text(json.dumps(cfg))
    with pytest.raises(ValueError, match='metres'):
        prepare(saved_cut)


def test_uncut_source_has_no_tails_and_never_changes(saved_cut):
    source, off = read_hair(saved_cut['source'])
    write_hair(saved_cut['after'], source, off)
    result = prepare(saved_cut)
    assert result['displayed_cut_strands'] == 0
    with np.load(saved_cut['out'], allow_pickle=False) as data:
        assert data['clip_pos'].shape == (0, 3)
        np.testing.assert_array_equal(data['clip_off'], [0])
        np.testing.assert_array_equal(frame_state(data, 50)['pos'], data['pos'])
        assert len(frame_state(data, 50)['clip_visible']) == 0


def test_frame_bounds_and_invalid_motion_are_rejected(saved_cut):
    prepare(saved_cut)
    with np.load(saved_cut['out'], allow_pickle=False) as data:
        for frame in (0, 51, True, 1.5):
            with pytest.raises(ValueError):
                frame_state(data, frame)
        for kwargs in ({'gravity': -1}, {'radial_speed': float('nan')}, {'floor_z': float('inf')}):
            with pytest.raises(ValueError):
                frame_state(data, 5, **kwargs)


def test_full_validation_checks_strands_outside_preview_sample(saved_cut):
    a, off = read_hair(saved_cut['after'])
    # With one displayed strand seed 7 picks sid 6; corrupt undisplayed sid 0.
    a[0, 0] += .01
    write_hair(saved_cut['after'], a, off)
    with pytest.raises(ValueError, match='root moved'):
        prepare_animation(saved_cut['config'], saved_cut['after'], saved_cut['out'], n_strands=1)
