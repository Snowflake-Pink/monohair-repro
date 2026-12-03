import base64
from pathlib import Path

import numpy as np
import pytest

from hair_ops import io
from hair_ops.import_head import import_head
from hair_ops.model import load_asset
from hair_ops.preview import build_source_preview, build_process_preview
from hair_ops.pipeline import apply_plan, verify_bundle
from hair_ops.server import Backend
from conftest import make_plan


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jH1sAAAAASUVORK5CYII=')


@pytest.fixture
def head(asset, tmp_path):
    folder = tmp_path / 'reconstruction'; folder.mkdir()
    # Two faces deliberately use different UVs for their shared vertex.
    obj = ('v 0 .2 0\nv .08 .2 0\nv 0 .3 .02\nv -.08 .2 0\n'
           'vt 0 0\nvt 1 0\nvt 1 1\nvt .4 .6\n'
           'f 1/1 2/2 3/3\nf -4/-1 -2/-2 -1/-3\n')
    (folder / 'head.obj').write_text(obj)
    (folder / 'scalp.obj').write_text(obj)
    (folder / 'head_texture.png').write_bytes(PNG)
    io.save_json(folder / 'manifest.json', {'scalp': 'estimated', 'scale': 'assumed'})
    return folder


def imported(asset, head, tmp_path, **kw):
    return import_head(head, asset['directory']/'source.hair', tmp_path/'data/assets/tiny',
                       asset_id='tiny', hair_kind='procedural_test', **kw)


def test_explicit_alignment_preserves_hair_and_sources(asset, head, tmp_path):
    hair = asset['directory']/'source.hair'; before = io.digest(hair)
    matrix = np.eye(4); matrix[:3,:3] = [[0,-2,0],[2,0,0],[0,0,2]]; matrix[:3,3] = [.1,.2,.3]
    config = imported(asset, head, tmp_path, head_to_hair=matrix)
    cfg = io.read_json(config)
    state = load_asset(config, tmp_path/'data')
    vertices, faces = io.read_obj(head/'head.obj')
    expected = io.working(vertices @ matrix[:3,:3].T + matrix[:3,3], state.shift)
    assert np.allclose(state.bust_v, expected)
    assert np.array_equal(state.bust_f, faces)
    assert io.digest(hair) == before == io.digest(cfg['hair_path'])
    assert (head/'head.obj').read_text().startswith('v 0 .2 0')
    assert cfg['head_adapter']['hair_kind'] == 'procedural_test'
    assert cfg['head_adapter']['source_provenance']['scalp'] == 'estimated'
    assert cfg['head_adapter']['real_hair_contact_verified'] is False
    assert io.digest(cfg['bust_texture_path']) == io.digest(head/'head_texture.png')


@pytest.mark.parametrize('matrix', [np.zeros((4,4)), np.diag([-1,1,1,1]), np.diag([1,2,1,1]),
                                    np.full((4,4), np.nan), np.eye(3)])
def test_bad_alignment_leaves_no_partial_asset(asset, head, tmp_path, matrix):
    with pytest.raises(ValueError): imported(asset, head, tmp_path, head_to_hair=matrix)
    assert not (tmp_path/'data/assets/tiny').exists()


def test_alignment_is_required_and_existing_destinations_preserved(asset, head, tmp_path):
    with pytest.raises(ValueError, match='alignment'): imported(asset, head, tmp_path)
    config = imported(asset, head, tmp_path, hair_in_head_space=True)
    digest = io.digest(config)
    with pytest.raises(FileExistsError): imported(asset, head, tmp_path, hair_in_head_space=True)
    assert io.digest(config) == digest


def read_arrays(out):
    d = io.read_json(out/'preview.json'); raw = (out/'preview.bin').read_bytes()
    return d, {k: np.frombuffer(raw, s['dtype'], count=int(np.prod(s['shape'])), offset=s['byte_offset']).reshape(s['shape'])
               for k,s in d['arrays'].items()}


def test_uv_seam_texture_and_geometry_survive_all_preview_paths(asset, head, tmp_path):
    config = imported(asset, head, tmp_path, hair_in_head_space=True)
    root = tmp_path/'data'
    plan = make_plan({'id':'cut','type':'cut_length','length_mm':100})
    folders = [root/'source', root/'process', root/'complete']
    build_source_preview(config, folders[0], root=root)
    build_process_preview(config, plan, folders[1], root=root)
    apply_plan(config, plan, folders[2], root=root)
    assert verify_bundle(folders[2], asset_config=config, root=root)['passed']
    state = load_asset(config, root)
    assert 'bust_texture' in state.inputs
    for folder in folders:
        d, a = read_arrays(folder)
        assert a['bust_texture_png'].tobytes() == PNG
        assert np.allclose(a['bust_uv'][0], [[0,0],[1,0],[1,1]])
        assert np.allclose(a['bust_uv'][1], [[.4,.6],[1,1],[1,0]])
        assert np.allclose(a['bust_v'], state.bust_v)
        assert np.array_equal(a['bust_f'], state.bust_f)


def test_texture_participates_in_cache_invalidation(asset, head, tmp_path):
    config = imported(asset, head, tmp_path, hair_in_head_space=True)
    backend = Backend(tmp_path/'data')
    try:
        before = backend.source_fingerprint(config)
        texture = io.read_json(config)['bust_texture_path']
        with open(texture,'ab') as stream: stream.write(b'changed')
        assert before != backend.source_fingerprint(config)
    finally: backend.close()


def test_independent_verifier_rejects_changed_source_texture(asset, head, tmp_path):
    config = imported(asset, head, tmp_path, hair_in_head_space=True)
    root = tmp_path/'data'; folder = root/'complete'
    apply_plan(config, make_plan({'id':'cut','type':'cut_length','length_mm':100}), folder, root=root)
    assert verify_bundle(folder, asset_config=config, root=root)['passed']
    Path(io.read_json(config)['bust_texture_path']).write_bytes(b'tampered')
    report = verify_bundle(folder, asset_config=config, root=root)
    assert report['passed'] is False and report['checks']['source_bust_texture_hash'] is False


def test_missing_uv_does_not_silently_export_wrong_face(asset, head, tmp_path):
    path = head/'head.obj'
    path.write_text(path.read_text().replace('1/1 2/2 3/3', '1 2 3'))
    with pytest.raises(ValueError, match='UV'): imported(asset, head, tmp_path, hair_in_head_space=True)
    assert not (tmp_path/'data/assets/tiny').exists()
