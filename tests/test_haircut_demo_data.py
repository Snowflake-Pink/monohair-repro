"""Browser data protocol checks against independently read saved tiny curves."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import haircut_demo_data as demo
from scripts import haircut_tool as core


@pytest.fixture
def local_asset(tmp_path, monkeypatch):
    root = tmp_path / 'project'
    root.mkdir()
    # Four cardinal regions, with a nonzero origin and a tiny real triangle bust.
    curves = [np.array([[x, 1.1, -y], [x, .95, -y], [x, .8, -y], [x, .65, -y]], np.float32)
              for x, y in ((.13, .02), (.03, .12), (-.07, .02), (.03, -.08))]
    source = root / 'source.hair'
    core.write_hair(source, np.concatenate(curves), np.arange(0, 17, 4))
    bust = root / 'bust.obj'
    bust.write_text('v -.17 1 .18\nv .23 1 .18\nv .23 1 -.22\nv -.17 1 -.22\nv .03 0 -.02\nf 1 2 3\nf 1 3 4\n')
    config = root / 'asset.json'
    config.write_text(json.dumps({'asset_id': 'tiny', 'hair_path': str(source), 'bust_path': str(bust),
                                  'input_units': 'm', 'input_coordinate_system': 'monohair_y_up',
                                  'point_order': 'root_to_tip'}))
    monkeypatch.setattr(demo, 'REPO_ROOT', root)
    monkeypatch.setattr(demo, 'ASSET_CONFIGS', {'tiny': 'asset.json'})
    demo._original_partition.cache_clear()
    return {'root': root, 'source': source, 'config': config, 'curves': curves}


def saved_cut(asset, name='cut', region='all', height=150):
    run = asset['root'] / name
    plan = {'schema_version': '1.0', 'asset_id': 'tiny', 'operations': [
        {'op': 'cut_plane', 'region': region, 'cut_below_nose_mm': height,
         'cut_slope': 0., 'min_keep_length_mm': 20.}]}
    core.apply_plan(asset['config'], plan, run)
    return run


def decode(descriptor):
    binary = Path(descriptor['binary_path']).read_bytes()
    return {name: np.frombuffer(binary, dtype=field['dtype'], count=int(np.prod(field['shape'])),
                                offset=field['byte_offset']).reshape(field['shape'])
            for name, field in descriptor['arrays'].items()}


def transform(raw, shift):
    result = np.column_stack((raw[:, 0], -raw[:, 2], raw[:, 1])).astype(np.float32)
    result -= np.asarray(shift, np.float32)
    return result


def test_binary_roundtrip_displays_exact_source_and_retained_saved_segments(local_asset):
    case = local_asset
    run = saved_cut(case)
    original_hash = core.sha256_file(case['source'])
    after_hash = core.sha256_file(run / 'after.hair')
    result = demo.export_dataset('tiny', run / 'after.hair', case['root'] / 'cache', n_strands=99)
    arrays = decode(result)
    original, original_off = core.read_hair(case['source'])
    after, after_off = core.read_hair(run / 'after.hair')
    asset = core.load_asset(case['config'])
    for owner, sid in enumerate(arrays['ids']):
        a, b = arrays['off'][owner:owner + 2]
        np.testing.assert_array_equal(arrays['pos'][a:b],
                                      transform(original[original_off[sid]:original_off[sid + 1]], asset['shift']))
        expected = transform(after[after_off[sid]:after_off[sid + 1]], asset['shift'])
        retained = int(arrays['after_counts'][owner])
        final = arrays['after_pos_for_fixed_topology'][a:b]
        np.testing.assert_array_equal(final[:retained], expected)
        np.testing.assert_array_equal(final[retained:], np.tile(expected[-1], (b - a - retained, 1)))
        np.testing.assert_array_equal(final[0], arrays['pos'][a])
    for field in result['arrays'].values():
        assert field['byte_offset'] % 4 == 0
        assert field['byte_length'] == int(np.prod(field['shape'])) * np.dtype(field['dtype']).itemsize
    assert set(arrays) == set(demo.ARRAY_DTYPES)
    assert result['sha256'] == core.sha256_file(result['binary_path'])
    assert core.sha256_file(case['source']) == original_hash
    assert core.sha256_file(run / 'after.hair') == after_hash
    assert result['meta']['verification']['validated_strands'] == 4


def test_labels_come_from_original_and_are_stable_across_candidate_height_and_sampling(local_asset):
    case = local_asset
    all_run, regional = saved_cut(case), saved_cut(case, 'back', 'back', 180)
    expected_labels, partition = core.partition_asset(core.load_asset(case['config']))
    np.testing.assert_array_equal(expected_labels, [0, 1, 2, 3])
    original = demo.export_dataset('tiny', case['source'], case['root'] / 'original', 3)
    all_data = demo.export_dataset('tiny', all_run / 'after.hair', case['root'] / 'all', 3)
    regional_data = demo.export_dataset('tiny', regional / 'after.hair', case['root'] / 'regional', 3)
    decoded = [decode(item) for item in (original, all_data, regional_data)]
    for descriptor, arrays in zip((original, all_data, regional_data), decoded):
        np.testing.assert_array_equal(arrays['ids'], decoded[0]['ids'])
        np.testing.assert_array_equal(arrays['region_labels'], expected_labels[arrays['ids']])
        assert descriptor['meta']['partition'] == partition
    assert decoded[0]['region_mask'].all() and decoded[1]['region_mask'].all()
    np.testing.assert_array_equal(decoded[2]['region_mask'], decoded[2]['region_labels'] == 1)
    assert not np.any(decoded[2]['cut_mask'] & ~decoded[2]['region_mask'].astype(bool))
    for owner in np.flatnonzero(~decoded[2]['region_mask'].astype(bool)):
        a, b = decoded[2]['off'][owner:owner + 2]
        np.testing.assert_array_equal(decoded[2]['pos'][a:b], decoded[2]['after_pos_for_fixed_topology'][a:b])
    assert original['is_original'] and not decoded[0]['cut_mask'].any()
    assert not len(decoded[0]['clip_owner'])


def test_complete_saved_haircut_is_validated_even_when_bad_strand_is_not_displayed(local_asset):
    case = local_asset
    run = saved_cut(case)
    after, off = core.read_hair(run / 'after.hair')
    sampled = np.random.default_rng(7).choice(4, 1, replace=False)
    bad_sid = next(sid for sid in range(4) if sid not in sampled)
    after[off[bad_sid], 0] += .01
    core.write_hair(run / 'after.hair', after, off)
    out = case['root'] / 'bad'
    with pytest.raises(ValueError, match='root moved'):
        demo.export_dataset('tiny', run / 'after.hair', out, 1)
    assert not (out / 'dataset.json').exists()
    assert not (out / 'geometry.bin').exists()


def test_valid_cached_dataset_is_reused_and_corruption_is_not_silently_overwritten(local_asset):
    case = local_asset
    run, out = saved_cut(case), case['root'] / 'cached'
    first = demo.export_dataset('tiny', run / 'after.hair', out, 3)
    second = demo.export_dataset('tiny', run / 'after.hair', out, 3)
    assert first == second
    binary = Path(first['binary_path'])
    binary.write_bytes(b'corrupt')
    with pytest.raises(FileExistsError):
        demo.export_dataset('tiny', run / 'after.hair', out, 3)
    assert binary.read_bytes() == b'corrupt'


@pytest.mark.parametrize('strands', [True, 0, -1, 24001, 1.5])
def test_bad_density_is_rejected(local_asset, strands):
    case = local_asset
    with pytest.raises(ValueError, match='n_strands'):
        demo.export_dataset('tiny', case['source'], case['root'] / 'bad', strands)


def test_paths_and_asset_id_cannot_escape_project(local_asset, tmp_path):
    case = local_asset
    with pytest.raises(ValueError, match='unsupported'):
        demo.export_dataset('other', case['source'], case['root'] / 'bad')
    with pytest.raises(ValueError, match='inside'):
        demo.export_dataset('tiny', case['source'], tmp_path / 'outside')
    with pytest.raises(ValueError, match='inside'):
        demo.export_dataset('tiny', tmp_path / 'outside.hair', case['root'] / 'bad')


def test_existing_reference_animation_is_preserved_and_not_trusted_instead_of_validation(local_asset):
    case = local_asset
    run = saved_cut(case)
    reference = case['root'] / 'reference.npz'
    np.savez(reference, marker=np.array([42]))
    reference_hash = core.sha256_file(reference)
    result = demo.export_dataset('tiny', run / 'after.hair', case['root'] / 'cache', 3, reference)
    assert core.sha256_file(reference) == reference_hash
    assert result['source']['reference_animation_used'] is False
    assert result['meta']['verification']['validated_strands'] == 4


def test_real_catalog_paths_and_metadata_describe_saved_candidates():
    entries = demo.catalog()
    assert len(entries) == 10
    assert len({entry['id'] for entry in entries}) == len(entries)
    for entry in entries:
        assert entry['available']
        assert demo._path(entry['after_path']).is_file()
        if not entry['is_original']:
            actual = core.read_json(demo._path(entry['plan_path']))['operations'][0]
            for key, value in actual.items():
                assert entry['parameters'][key] == value
            assert demo._path(entry['metrics_path']).is_file()
        for link in entry['links']:
            assert demo._path(link['path']).is_file()
