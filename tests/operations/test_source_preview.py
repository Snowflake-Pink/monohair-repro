"""The original-model viewer must not run a haircut or impersonate a result."""
from http.client import HTTPConnection
import json
import threading

import numpy as np
import pytest

from hair_ops import io
from hair_ops import operators
from hair_ops import server as implementation
from hair_ops.model import load_asset
from hair_ops.pipeline import apply_plan
from hair_ops.preview import build_process_preview, build_source_preview
from conftest import make_plan


@pytest.fixture
def source_server(asset):
    backend = implementation.Backend(asset['root'])
    server = implementation.Server(('127.0.0.1', 0), backend)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, backend
    server.shutdown(); server.server_close(); backend.close(); thread.join()


def post(server, endpoint='/api/source-preview', body=None, headers=None):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
    connection.request('POST', endpoint, json.dumps({'asset_id': 'tiny'} if body is None else body),
                       {'Content-Type': 'application/json', **(headers or {})})
    response = connection.getresponse(); result = json.loads(response.read())
    connection.close()
    return response.status, result


def get(server, path):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
    connection.request('GET', path)
    response = connection.getresponse(); content = response.read()
    connection.close()
    return response.status, content


def finish(backend, response):
    backend.worker.submit(lambda: None).result(timeout=10)
    return backend.jobs[response['job_id']]


def arrays(folder):
    descriptor = io.read_json(folder / 'preview.json')
    raw = (folder / 'preview.bin').read_bytes()
    values = {name: np.frombuffer(raw, field['dtype'], count=int(np.prod(field['shape'])),
                                 offset=field['byte_offset']).reshape(field['shape'])
              for name, field in descriptor['arrays'].items()}
    return descriptor, values


def test_source_contains_unmodified_original_ids_and_operator_reference_coordinates(asset, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('viewing an original model must not execute any operation')
    monkeypatch.setattr(operators, 'execute', forbidden)
    original_hash = io.digest(asset['directory'] / 'source.hair')
    folder = asset['root'] / 'source-preview'
    result = build_source_preview(asset['config'], folder, root=asset['root'], preview_strands=3)
    descriptor, data = arrays(folder)
    state = load_asset(asset['config'], asset['root'])
    assert result == {'id': 'source-preview', 'displayed_strands': 3, 'total_strands': 11}
    assert set(path.name for path in folder.iterdir()) == {'preview.json', 'preview.bin'}
    assert descriptor['source_only'] is True and descriptor['units'] == 'm'
    assert descriptor['nose_z_m'] == state.nose_z
    assert descriptor['region_center_m'] == state.region_center.tolist()
    assert descriptor['coordinate_system'] == 'blender_z_up_centered_v1'
    assert len(descriptor['stages']) == 1
    stage = descriptor['stages'][0]
    assert stage['label'] == 'Original' and stage['current'] == stage['rest']
    for i, strand_id in enumerate(data['strand_ids']):
        curve = data[stage['current']][data[stage['offsets']][i]:data[stage['offsets']][i + 1]]
        assert np.allclose(curve, io.working(state.current[strand_id], state.shift), atol=1e-7)
        assert data['regions'][i] == state.labels[strand_id]
        assert np.allclose(data['root_normals'][i], state.root_normals[strand_id])
    assert io.digest(asset['directory'] / 'source.hair') == original_hash


def test_source_sampling_matches_process_preview_fixed_original_ids(asset):
    source = asset['root'] / 'source-preview'
    process = asset['root'] / 'process-preview'
    build_source_preview(asset['config'], source, root=asset['root'], preview_strands=3)
    build_process_preview(asset['config'], make_plan({'id': 'cut', 'type': 'cut_length', 'length_mm': 100}),
                          process, root=asset['root'], preview_strands=3)
    sd, sa = arrays(source); pd, pa = arrays(process)
    assert pd['source_only'] is False
    assert np.array_equal(sa['strand_ids'], pa['strand_ids'])
    assert np.array_equal(sa[sd['stages'][0]['current']], pa[pd['stages'][0]['current']])


def test_full_workbench_source_and_legacy_result_keep_all_drawable_strands(source_server, asset):
    server, backend = source_server
    code, response = post(server, body={"asset_id": "tiny", "all_strands": True})
    assert code == 202
    source = finish(backend, response)
    descriptor, values = arrays(backend.output / source["preview_run_id"])
    assert descriptor["all_strands"] is True
    state = load_asset(asset["config"], asset["root"])
    expected = [i for i, curve in enumerate(state.current) if len(curve) >= 2]
    assert values["strand_ids"].tolist() == expected
    assert descriptor["total_strands"] == len(state.current)

    old = backend.output / "legacy"
    plan = make_plan({"id": "cut", "type": "cut_length", "length_mm": 100})
    apply_plan(asset["config"], plan, old, root=asset["root"], preview_strands=3)
    original = io.digest(old / "preview.bin")
    for _ in range(2):
        code, response = post(server, "/api/result-preview", {"run_id": old.name})
        assert code == 202
        rebuilt = finish(backend, response)
        descriptor, values = arrays(backend.output / rebuilt["preview_run_id"])
        assert descriptor["all_strands"] is True
        assert values["strand_ids"].tolist() == expected
    assert io.digest(old / "preview.bin") == original


def test_all_strands_preview_preserves_every_drawable_id_and_endpoints(asset):
    config = io.read_json(asset['config'])
    config.update(preview_strands='all', preview_points_per_strand=16)
    io.save_json(asset['config'], config)
    original_hash = io.digest(asset['directory'] / 'source.hair')
    for kind in ('source', 'process'):
        folder = asset['root'] / kind
        if kind == 'source':
            build_source_preview(asset['config'], folder, root=asset['root'], preview_strands=3)
        else:
            build_process_preview(asset['config'], make_plan({'id': 'color', 'type': 'dye', 'color': '#593b30', 'strength': .5}), folder, root=asset['root'], preview_strands=3)
        descriptor, data = arrays(folder)
        assert descriptor['displayed_strands'] == 9
        assert descriptor['total_strands'] == 11
        assert data['strand_ids'].tolist() == list(range(9))
        state = load_asset(asset['config'], asset['root'])
        stage = descriptor['stages'][0]
        offsets = data[stage['offsets']]
        assert np.diff(offsets).max() == 16
        for i, strand_id in enumerate(data['strand_ids']):
            curve = data[stage['current']][offsets[i]:offsets[i + 1]]
            expected = io.working(state.current[strand_id], state.shift)
            assert np.allclose(curve[[0, -1]], expected[[0, -1]], atol=1e-7)
    assert io.digest(asset['directory'] / 'source.hair') == original_hash


def test_source_http_is_read_only_no_plan_result_or_full_pipeline(source_server, monkeypatch):
    server, backend = source_server
    def forbidden(*args, **kwargs):
        pytest.fail('source viewer must not run the plan or full pipeline')
    monkeypatch.setattr(implementation, 'build_process_preview', forbidden)
    monkeypatch.setattr(implementation, 'apply_plan', forbidden)
    code, response = post(server)
    assert code == 202 and response['kind'] == 'source' and response['preview_only'] is True
    job = finish(backend, response)
    assert job['status'] == 'completed' and job['source_only'] is True
    assert 'run_id' not in job and job['result']['total_strands'] == 11
    assert job['preview_run_id'].startswith('_source_')
    folder = backend.output / job['preview_run_id']
    assert set(path.name for path in folder.iterdir()) == {'preview.json', 'preview.bin'}
    for name in ('preview.json', 'preview.bin'):
        assert get(server, f'/runs/{folder.name}/{name}')[0] == 200
    for name in ('plan.json', 'manifest.json', 'verification.json', 'current.hair', 'rest.hair', 'rod_state.npz'):
        (folder / name).write_bytes(b'not an original-view export')
        assert get(server, f'/runs/{folder.name}/{name}')[0] == 404
    assert backend.catalog()['history'] == []


@pytest.mark.parametrize('body', [{}, {'asset_id': 'missing'}, {'asset_id': []}, [],
                                  {'asset_id': 'tiny', 'plan': {}}, {'asset_id': 'tiny', 'path': '../file'}])
def test_source_rejects_invalid_browser_input_without_scheduling(source_server, body):
    server, backend = source_server
    assert post(server, body=body)[0] == 400
    assert backend.jobs == {} and not backend.output.exists()


def test_source_keeps_same_origin_and_request_size_boundary(source_server):
    server, backend = source_server
    assert post(server, headers={'Origin': 'https://unrelated.example'})[0] == 403
    assert post(server, body={'asset_id': 'tiny', 'padding': 'x' * 65536})[0] == 400
    assert backend.jobs == {} and not backend.output.exists()


def test_source_cache_reuses_only_current_input_without_new_geometry(source_server, monkeypatch):
    server, backend = source_server
    _, first = post(server); job = finish(backend, first)
    def forbidden(*args, **kwargs):
        pytest.fail('an unchanged source should reuse its preview')
    monkeypatch.setattr(implementation, 'build_source_preview', forbidden)
    code, second = post(server)
    assert code == 202 and second['job_id'] == first['job_id']
    assert backend.jobs[second['job_id']]['preview_run_id'] == job['preview_run_id']
    assert len(backend.jobs) == 1


@pytest.mark.parametrize('name', ['asset.json', 'source.hair', 'bust.obj', 'scalp.obj'])
def test_source_cache_invalidates_when_any_input_content_changes(source_server, asset, name):
    server, backend = source_server
    _, first = post(server); previous = finish(backend, first)
    path = asset['directory'] / name
    if name == 'source.hair':
        points, offsets = io.read_hair(path)
        points[0, 0] += .001
        io.write_hair(path, points, offsets)
    else:
        with path.open('a', encoding='utf-8') as stream:
            stream.write('\n')
    code, second = post(server); latest = finish(backend, second)
    assert code == 202 and latest['status'] == 'completed'
    assert second['job_id'] != first['job_id']
    assert latest['preview_run_id'] != previous['preview_run_id']


def test_deleted_source_cache_file_is_rebuilt(source_server):
    server, backend = source_server
    _, first = post(server); previous = finish(backend, first)
    (backend.output / previous['preview_run_id'] / 'preview.bin').unlink()
    code, second = post(server)
    assert code == 202 and second['job_id'] != first['job_id']
    assert finish(backend, second)['status'] == 'completed'


def test_source_does_not_relabel_a_changed_asset_declaration(source_server, asset):
    server, backend = source_server
    config = io.read_json(asset['config'])
    config['asset_id'] = 'other'
    io.save_json(asset['config'], config)
    code, response = post(server)
    job = finish(backend, response)
    assert code == 202 and job['status'] == 'failed'
    assert '资产' in job['error'] and 'preview_run_id' not in job
    assert backend.source_cache == {}


def test_source_and_plan_work_share_busy_guard_and_failure_can_retry(source_server, monkeypatch):
    server, backend = source_server
    started, release = threading.Event(), threading.Event()
    build = implementation.build_source_preview
    def paused(*args, **kwargs):
        started.set()
        assert release.wait(8)
        raise RuntimeError('source read failed')
    monkeypatch.setattr(implementation, 'build_source_preview', paused)
    payload = {'asset_id': 'tiny', 'plan': make_plan({'id': 'cut', 'type': 'cut_length', 'length_mm': 100})}
    try:
        _, first = post(server)
        assert started.wait(3)
        assert post(server)[0] == 400
        for endpoint in ('/api/preview', '/api/run'):
            code, error = post(server, endpoint, payload)
            assert code == 400 and '等待' in error['error']
        assert post(server, '/api/validate', payload)[0] == 200
    finally:
        release.set()
    job = finish(backend, first)
    assert job['status'] == 'failed' and 'source read failed' in job['error']
    assert backend.source_cache == {} and 'run_id' not in job
    monkeypatch.setattr(implementation, 'build_source_preview', build)
    code, retry = post(server)
    assert code == 202 and finish(backend, retry)['status'] == 'completed'


def test_many_source_views_do_not_evict_complete_result_from_history(source_server):
    _, backend = source_server
    full = backend.output / 'complete'
    full.mkdir(parents=True)
    io.save_json(full / 'manifest.json', {'status': 'ready', 'asset_id': 'tiny', 'created_at': 'test', 'operations': [], 'total_strands': 11})
    io.save_json(full / 'verification.json', {'passed': True})
    for i in range(105):
        folder = backend.output / f'_source_{i}'
        folder.mkdir()
        io.save_json(folder / 'manifest.json', {'status': 'ready', 'asset_id': 'tiny', 'created_at': 'test', 'operations': [], 'total_strands': 11})
        io.save_json(folder / 'verification.json', {'passed': True})
    assert [item['id'] for item in backend.catalog()['history']] == ['complete']
