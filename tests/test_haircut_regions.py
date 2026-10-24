"""Region selection is fixed to original geometry and cannot affect neighbours."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import haircut_tool as core


def pack(*curves):
    arrays = [np.asarray(q, dtype=np.float64).reshape(-1, 3) for q in curves]
    return (np.concatenate(arrays) if arrays else np.empty((0, 3)),
            np.r_[0, np.cumsum([len(q) for q in arrays])].astype(np.int64))


def partition_fixture(*curves):
    points, offsets = pack(*curves)
    return {'work': points, 'off': offsets, 'nose': np.array([0, -.2, 1.]),
            'bust': np.array([[-.2, -.2, 1.], [.2, -.2, 1.], [.2, .2, 1.], [-.2, .2, 1.], [0, 0, 0]])}


def target(region='back', soft=False):
    geometry = {'cut_below_nose_mm': 100, 'cut_slope': 0}
    if soft:
        geometry.update(softness_mm=10, seed=7)
    return {'schema_version': '1.0', 'asset_id': 'regions', 'template': 'bob_soft' if soft else 'bob_plane',
            'region': region, 'target': geometry,
            'constraints': {'min_keep_length_mm': 20, 'allow_length_increase': False, 'preserve_roots': True}}


def op(region='back', soft=False):
    return {'op': 'cut_soft' if soft else 'cut_plane', 'region': region,
            **target(region, soft)['target'], 'min_keep_length_mm': 20}


@pytest.mark.parametrize('region', ['all', *core.REGION_NAMES])
@pytest.mark.parametrize('soft', [False, True])
def test_target_and_operation_agree_and_all_parameters_remain_legacy(region, soft):
    expected = {'cut_below_nose_mm': 100., 'cut_slope': 0., 'min_keep_length_mm': 20.}
    if soft:
        expected.update(softness_mm=10., seed=7)
    if region != 'all':
        expected['region'] = region
    assert core.validate_operation(op(region, soft)) == expected
    assert core.validate_target(target(region, soft)) == expected
    if region == 'all':
        implicit = target(region, soft)
        del implicit['region']
        assert core.validate_target(implicit) == expected


@pytest.mark.parametrize('region', ['bangs', '', None, 1, [], {}])
def test_unknown_regions_are_rejected(region):
    with pytest.raises(ValueError):
        core.validate_operation(op(region))
    with pytest.raises(ValueError):
        core.validate_target(target(region))


def test_region_bins_are_exhaustive_half_open_and_include_empty_curves():
    xy = [(1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1)]
    asset = partition_fixture(*[[[x, y, 1.1], [x, y, .7]] for x, y in xy], [])
    labels, metadata = core.partition_asset(asset)
    np.testing.assert_array_equal(labels, [0, 1, 2, 3, 1, 2, 3, 0, -1])
    assert labels.dtype == np.int8
    assert metadata['region_names'] == ['right', 'back', 'left', 'front']
    assert metadata['counts'] == {'right': 2, 'back': 2, 'left': 2, 'front': 2, 'unassigned': 1}
    assert metadata['reference_z_m'] == pytest.approx(.895)
    assert metadata['center_xy_m'] == [0., 0.]
    assert metadata['labels_sha256'] == hashlib.sha256(labels.tobytes()).hexdigest()


def test_partition_uses_first_reference_crossing_not_root_tip_or_later_crossing():
    asset = partition_fixture(
        [[.1, 0, 1.1], [0, -.1, .8], [0, .1, 1.1], [0, .1, .7]],
        [[.1, 0, 1.1], [0, .1, .9], [0, .1, .7]],
    )
    labels, _ = core.partition_asset(asset)
    np.testing.assert_array_equal(labels, [3, 1])


def test_partition_fallback_uses_nearest_original_reference_sample():
    asset = partition_fixture(
        [[0, -.1, 1.2], [-.1, 0, .96], [0, .1, 1.1]],
        [[0, .1, .8]],
    )
    labels, _ = core.partition_asset(asset)
    np.testing.assert_array_equal(labels, [2, 1])
    repeat, metadata = core.partition_asset(asset)
    np.testing.assert_array_equal(repeat, labels)
    assert metadata['counts']['unassigned'] == 0


def test_partition_center_uses_top_of_bust_not_all_bust_or_hair_bbox():
    asset = partition_fixture([[[-.1, .05, 1.1], [-.1, .05, .7]]])
    asset['bust'][-1] = [100, -100, 0]
    labels, metadata = core.partition_asset(asset)
    assert metadata['center_xy_m'] == [0., 0.]
    assert labels.tolist() == [2]


@pytest.mark.parametrize('mask', [[True], np.array([1, 0]), np.array([[True, False]])])
def test_cut_rejects_misaligned_or_nonboolean_selection(mask):
    points, offsets = pack([[0, 0, 1], [0, 0, 0]], [[1, 0, 1], [1, 0, 0]])
    with pytest.raises(ValueError, match='selected_mask'):
        core._cut_at_heights(points, offsets, [.5, .5], 0, .02, mask)


def test_unselected_geometry_is_never_cut_or_counted_as_protected():
    points, offsets = pack([[0, 0, 1], [0, 0, 0]], [[1, 0, .51], [1, 0, 0]])
    result, result_off, report = core._cut_at_heights(points, offsets, [.5, .5], 0, .02,
                                                    np.array([True, False]))
    assert report['cut_ids'] == [0]
    assert report['crossing_ids'] == [0]
    assert report['protected_ids'] == []
    np.testing.assert_array_equal(result[result_off[1]:], points[offsets[1]:])


@pytest.fixture
def regional_case(tmp_path):
    # Native Y is vertical, and working +Y/back is native -Z.
    xy = [(.1, 0), (0, .1), (-.1, 0), (0, -.1)]
    points, offsets = pack(*[[[x, 1.1, -y], [x, 1., -y], [x, .7, -y]] for x, y in xy], [])
    source = tmp_path / 'source.hair'
    core.write_hair(source, points, offsets)
    bust = tmp_path / 'bust.obj'
    bust.write_text('v -.2 1 .2\nv .2 1 .2\nv .2 1 -.2\nv -.2 1 -.2\nv 0 0 0\nf 1 2 3\nf 1 3 4\n',
                    encoding='utf-8')
    config = tmp_path / 'asset.json'
    core.save_json(config, {'asset_id': 'regions', 'input_units': 'm',
                           'input_coordinate_system': 'monohair_y_up',
                           'hair_path': str(source), 'bust_path': str(bust)})
    return {'config': config, 'source': source, 'root': tmp_path}


def run_case(case, region='back', soft=False):
    target_path = case['root'] / f'target_{region}_{soft}.json'
    core.save_json(target_path, target(region, soft))
    plan = {'asset_id': 'regions', 'source_target': str(target_path), 'operations': [op(region, soft)]}
    out = case['root'] / f'out_{region}_{soft}'
    core.apply_plan(case['config'], plan, out)
    return out, target_path


@pytest.mark.parametrize('region,expected_id', [('right', 0), ('back', 1), ('left', 2), ('front', 3)])
@pytest.mark.parametrize('soft', [False, True])
def test_apply_and_independent_evaluate_only_affect_selected_region(regional_case, region, expected_id, soft):
    case = regional_case
    source_bytes = case['source'].read_bytes()
    out, target_path = run_case(case, region, soft)
    before, before_off = core.read_hair(case['source'])
    after, after_off = core.read_hair(out / 'after.hair')
    metadata = core.read_json(out / 'run_meta.json')
    assert metadata['parameters']['region'] == region
    assert metadata['cut_strands'] == 1
    assert core.read_json(out / 'geometry_report.json')['cut_ids'] == [expected_id]
    for sid in set(range(5)) - {expected_id}:
        np.testing.assert_array_equal(after[after_off[sid]:after_off[sid + 1]].view(np.uint32),
                                      before[before_off[sid]:before_off[sid + 1]].view(np.uint32))
    with np.load(out / 'region_labels.npz') as labels:
        assert labels['labels'].tolist() == [0, 1, 2, 3, -1]
        assert labels['selected_mask'].tolist() == [sid == expected_id for sid in range(5)]
        assert labels['original_id'].tolist() == list(range(5))
    metrics = core.evaluate_run(case['config'], out, target_path)
    assert metrics['target_status'] == 'pass'
    assert metrics['constraints_passed'] is True
    assert metrics['selected_region'] == region
    assert metrics['selected_region_strands'] == 1
    assert metrics['excluded_region_strands'] == 4
    assert metrics['target_reachable_strands'] == 1
    assert metrics['target_coverage'] == 1
    assert metrics['excluded_region_violations'] == 0
    assert metrics['operation_violations'] == 0
    assert case['source'].read_bytes() == source_bytes


def test_apply_refuses_to_widen_fixed_target_region(regional_case):
    case = regional_case
    target_path = case['root'] / 'target.json'
    core.save_json(target_path, target())
    plan = {'asset_id': 'regions', 'source_target': str(target_path), 'operations': [op('all')]}
    with pytest.raises(ValueError, match='region'):
        core.apply_plan(case['config'], plan, case['root'] / 'illegal')
    assert not (case['root'] / 'illegal').exists()


def test_evaluator_recomputes_regions_and_detects_subtolerance_excluded_change(regional_case):
    case = regional_case
    out, target_path = run_case(case)
    points, offsets = core.read_hair(out / 'after.hair')
    # Smaller than the general prefix displacement tolerance, still forbidden
    # outside the selected region. Saved labels are deliberately forged too.
    points[1, 0] = np.nextafter(points[1, 0], np.float32(np.inf))
    core.write_hair(out / 'after.hair', points, offsets)
    metadata = core.read_json(out / 'run_meta.json')
    metadata['after_sha256'] = core.sha256_file(out / 'after.hair')
    core.save_json(out / 'run_meta.json', metadata)
    np.savez(out / 'region_labels.npz', labels=np.ones(5, np.int8), selected_mask=np.ones(5, bool))
    metrics = core.evaluate_run(case['config'], out, target_path)
    assert metrics['constraints_passed'] is False
    assert metrics['target_status'] == 'fail'
    assert metrics['excluded_region_violations'] == 1
    assert metrics['prefix_violations'] == 0
    assert metrics['selected_region_strands'] == 1


def test_explicit_all_and_implicit_all_have_identical_hair_bytes(regional_case):
    case = regional_case
    explicit, _ = run_case(case, 'all', True)
    legacy_target = target('all', True)
    del legacy_target['region']
    target_path = case['root'] / 'legacy_target.json'
    core.save_json(target_path, legacy_target)
    plan = {'asset_id': 'regions', 'source_target': str(target_path), 'operations': [op('all', True)]}
    legacy = case['root'] / 'legacy'
    core.apply_plan(case['config'], plan, legacy)
    assert (explicit / 'after.hair').read_bytes() == (legacy / 'after.hair').read_bytes()
    assert 'region' not in core.read_json(legacy / 'run_meta.json')['parameters']


def test_region_mismatch_is_rejected_before_saved_output_evaluation(regional_case):
    case = regional_case
    out, target_path = run_case(case)
    changed_target = core.read_json(target_path)
    changed_target['region'] = 'all'
    core.save_json(target_path, changed_target)
    with pytest.raises(ValueError, match='region'):
        core.evaluate_run(case['config'], out, target_path)
