"""DIY draft validation and sampled previews must not run a full asset job."""
from http.client import HTTPConnection
import json
import threading

import pytest

from hair_ops import io
from hair_ops import server as implementation
from conftest import make_plan


@pytest.fixture
def diy_server(asset):
    backend = implementation.Backend(asset['root'])
    server = implementation.Server(('127.0.0.1', 0), backend)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, backend
    server.shutdown(); server.server_close(); backend.close(); thread.join()


def post(server, endpoint, body, *, origin=None):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
    headers = {'Content-Type': 'application/json'}
    if origin: headers['Origin'] = origin
    connection.request('POST', endpoint, json.dumps(body), headers)
    response = connection.getresponse()
    result = json.loads(response.read())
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


def request_plan():
    return {'asset_id': 'tiny', 'plan': make_plan(
        {'id': 'cut', 'type': 'cut_length', 'length_mm': 150},
        {'id': 'perm', 'type': 'perm', 'rod_diameter_mm': 24, 'time_s': 900})}


def test_preview_only_runs_real_sampled_operators_and_never_full_pipeline(diy_server, asset, monkeypatch):
    server, backend = diy_server
    source_before = io.digest(asset['directory'] / 'source.hair')

    def forbidden(*args, **kwargs):
        pytest.fail('a DIY preview must never run the full-asset pipeline')

    monkeypatch.setattr(implementation, 'apply_plan', forbidden)
    code, response = post(server, '/api/preview', request_plan())
    assert code == 202 and response['kind'] == 'preview' and response['preview_only'] is True
    result = finish(backend, response)
    assert result['status'] == 'completed' and result['progress'] == 1
    assert result['kind'] == 'preview' and result['preview_only'] is True
    assert 'run_id' not in result
    assert result['result']['total_strands'] == 11
    folder = backend.output / result['preview_run_id']
    descriptor = io.read_json(folder / 'preview.json')
    assert len(descriptor['stages']) == 3
    assert descriptor['displayed_strands'] == 9
    assert set(path.name for path in folder.iterdir()) == {'preview.json', 'preview.bin', 'plan.json'}
    assert not (backend.output / response['job_id']).exists()
    assert get(server, f'/runs/{folder.name}/preview.bin')[0] == 200
    for name in ('current.hair', 'rest.hair', 'verification.json', 'rod_state.npz'):
        assert get(server, f'/runs/{folder.name}/{name}')[0] == 404
    assert backend.catalog()['history'] == []
    assert io.digest(asset['directory'] / 'source.hair') == source_before


def test_validate_returns_a_snapshot_without_jobs_or_result_files(diy_server):
    server, backend = diy_server
    payload = request_plan()
    code, response = post(server, '/api/validate', payload)
    assert code == 200 and response == {'valid': True, 'plan': payload['plan']}
    assert backend.jobs == {} and not backend.output.exists()
    snapshot = backend.validate(payload)['plan']
    payload['plan']['operations'][0]['length_mm'] = 250
    assert snapshot['operations'][0]['length_mm'] == 150


@pytest.mark.parametrize('endpoint', ['/api/validate', '/api/preview', '/api/run'])
@pytest.mark.parametrize('bad', [
    {'asset_id': 'unknown', 'plan': {}},
    {'asset_id': [], 'plan': {}},
    {'asset_id': 'tiny', 'plan': {'operations': []}},
    {'asset_id': 'tiny', 'plan': make_plan({'id': 'bad', 'type': 'cut_length', 'length_mm': -1})},
])
def test_all_draft_entry_points_reject_invalid_inputs_without_work(diy_server, endpoint, bad):
    server, backend = diy_server
    code, response = post(server, endpoint, bad)
    assert code == 400 and 'error' in response
    assert backend.jobs == {} and not backend.output.exists()


@pytest.mark.parametrize('endpoint', ['/api/validate', '/api/preview'])
@pytest.mark.parametrize('operation', [
    {'id': 'map', 'type': 'cut_length', 'length_map': '../../lengths.npz'},
    {'id': 'curl', 'type': 'perm', 'rod_diameter_mm': 24, 'time_s': 900, 'calibration_file': '../../calibration.json'},
])
def test_diy_cannot_resolve_auxiliary_files(diy_server, endpoint, operation):
    server, backend = diy_server
    code, response = post(server, endpoint, {'asset_id': 'tiny', 'plan': make_plan(operation)})
    assert code == 400 and 'CLI' in response['error']
    assert backend.jobs == {} and not backend.output.exists()


@pytest.mark.parametrize('endpoint', ['/api/preview', '/api/validate'])
def test_diy_same_origin_boundary_is_unchanged(diy_server, endpoint):
    server, backend = diy_server
    code, _ = post(server, endpoint, request_plan(), origin='https://unrelated.example')
    assert code == 403 and backend.jobs == {}


def test_preview_and_full_work_share_one_busy_guard_but_validation_remains_available(diy_server, monkeypatch):
    server, backend = diy_server
    started, release = threading.Event(), threading.Event()
    build = implementation.build_process_preview

    def paused(*args, **kwargs):
        started.set()
        assert release.wait(8)
        return build(*args, **kwargs)

    monkeypatch.setattr(implementation, 'build_process_preview', paused)
    try:
        code, first = post(server, '/api/preview', request_plan())
        assert code == 202 and started.wait(3)
        for endpoint in ('/api/preview', '/api/run'):
            code, error = post(server, endpoint, request_plan())
            assert code == 400 and '等待' in error['error']
        assert post(server, '/api/validate', request_plan())[0] == 200
    finally:
        release.set()
    assert finish(backend, first)['status'] == 'completed'


def test_preview_failure_is_reported_and_a_new_attempt_can_run(diy_server, monkeypatch):
    server, backend = diy_server
    build = implementation.build_process_preview

    def fail(*args, **kwargs):
        raise RuntimeError('bad preview')

    monkeypatch.setattr(implementation, 'build_process_preview', fail)
    code, response = post(server, '/api/preview', request_plan())
    assert code == 202
    job = finish(backend, response)
    assert job['status'] == 'failed' and job['kind'] == 'preview'
    assert 'bad preview' in job['error'] and 'run_id' not in job
    monkeypatch.setattr(implementation, 'build_process_preview', build)
    code, retry = post(server, '/api/preview', request_plan())
    assert code == 202 and finish(backend, retry)['status'] == 'completed'


def test_preview_directories_cannot_be_mistaken_for_verified_outputs(diy_server):
    server, backend = diy_server
    folder = backend.output / '_preview_saved'
    folder.mkdir(parents=True)
    io.save_json(folder / 'manifest.json', {'status': 'ready', 'asset_id': 'tiny', 'created_at': 'test', 'operations': [], 'total_strands': 11})
    io.save_json(folder / 'verification.json', {'passed': True})
    (folder / 'rest.hair').write_bytes(b'not-a-complete-asset')
    io.save_json(folder / 'plan.json', request_plan()['plan'])
    assert backend.catalog()['history'] == []
    assert get(server, '/runs/_preview_saved/rest.hair')[0] == 404
    assert get(server, '/runs/_preview_saved/verification.json')[0] == 404
    assert get(server, '/runs/_preview_saved/plan.json')[0] == 200


def test_many_recent_diy_previews_do_not_hide_a_complete_result(diy_server):
    _, backend = diy_server
    full = backend.output / 'full_result'
    full.mkdir(parents=True)
    io.save_json(full / 'manifest.json', {'status': 'ready', 'asset_id': 'tiny', 'created_at': 'test', 'operations': [], 'total_strands': 11})
    io.save_json(full / 'verification.json', {'passed': True})
    for index in range(105):
        (backend.output / f'_preview_{index}').mkdir()
    assert [item['id'] for item in backend.catalog()['history']] == ['full_result']


COMPLETE_ARTIFACTS = ('current.hair', 'rest.hair', 'rod_state.npz', 'length_map.npz',
                      'material.json', 'preview.json', 'preview.bin', 'comparison.png')


@pytest.mark.parametrize('status,verification', [
    ('building', {'passed': True}),
    ('failed', {'passed': True}),
    ('ready', {'passed': False}),
    ('ready', {'passed': 1}),
    ('ready', None),
    (None, {'passed': True}),
])
def test_unverified_full_result_cannot_be_displayed_or_downloaded(diy_server, status, verification):
    server, backend = diy_server
    folder = backend.output / 'incomplete_full'
    folder.mkdir(parents=True)
    io.save_json(folder / 'plan.json', request_plan()['plan'])
    if status is not None: io.save_json(folder / 'manifest.json', {'status': status})
    if verification is not None: io.save_json(folder / 'verification.json', verification)
    for name in COMPLETE_ARTIFACTS:
        (folder / name).write_bytes(b'incomplete artifact')
        assert get(server, '/runs/incomplete_full/' + name)[0] == 404
        assert get(server, '/runs/incomplete_full/' + name + '?download=1')[0] == 404
    # Diagnostic files remain available to explain or reproduce a failure.
    assert get(server, '/runs/incomplete_full/plan.json')[0] == 200
    if status is not None: assert get(server, '/runs/incomplete_full/manifest.json')[0] == 200
    if verification is not None: assert get(server, '/runs/incomplete_full/verification.json')[0] == 200


def test_verified_full_result_artifacts_are_readable_after_the_guard(diy_server):
    server, backend = diy_server
    folder = backend.output / 'ready_full'
    folder.mkdir(parents=True)
    io.save_json(folder / 'manifest.json', {'status': 'ready'})
    io.save_json(folder / 'verification.json', {'passed': True})
    for name in COMPLETE_ARTIFACTS:
        (folder / name).write_bytes(b'checked artifact')
        assert get(server, '/runs/ready_full/' + name) == (200, b'checked artifact')


def test_export_rejects_invalid_drafts_without_creating_output(diy_server):
    server, backend = diy_server
    bad_payloads = [
        {'asset_id': 'unknown', 'plan': {}},
        {'asset_id': 'tiny', 'plan': make_plan({'id': 'bad', 'type': 'cut_length', 'length_mm': -2})},
        {'asset_id': 'tiny', 'plan': make_plan({'id': 'bad', 'type': 'cut_length', 'length_map': '../secret.npz'})},
    ]
    for payload in bad_payloads:
        assert post(server, '/api/export-plan', payload)[0] == 400
    assert post(server, '/api/export-plan', request_plan(), origin='https://unrelated.example')[0] == 403
    assert not backend.output.exists() and backend.jobs == {}


def test_repeated_exports_preserve_each_previous_plan(diy_server):
    _, backend = diy_server
    payload = request_plan()
    first = backend.export_plan(payload)
    first_file = backend.output / first['url'].split('/')[2] / 'plan.json'
    before = first_file.read_bytes()
    payload['plan']['operations'][0]['length_mm'] = 200
    second = backend.export_plan(payload)
    second_file = backend.output / second['url'].split('/')[2] / 'plan.json'
    assert first['url'] != second['url']
    assert first_file.read_bytes() == before
    assert io.read_json(first_file)['operations'][0]['length_mm'] == 150
    assert io.read_json(second_file)['operations'][0]['length_mm'] == 200
    assert [path.name for path in first_file.parent.iterdir()] == ['plan.json']


def test_export_saves_a_deep_snapshot_of_the_validated_plan(diy_server, monkeypatch):
    _, backend = diy_server
    payload = request_plan()
    save = io.save_json

    def mutate_original_then_write(path, value):
        payload['plan']['operations'][0]['length_mm'] = 222
        save(path, value)

    monkeypatch.setattr(io, 'save_json', mutate_original_then_write)
    result = backend.export_plan(payload)
    saved = backend.output / result['url'].split('/')[2] / 'plan.json'
    assert io.read_json(saved)['operations'][0]['length_mm'] == 150
    assert payload['plan']['operations'][0]['length_mm'] == 222


def test_http_export_is_a_real_json_attachment_without_geometry_or_worker_jobs(diy_server, monkeypatch):
    server, backend = diy_server

    def forbidden(*args, **kwargs):
        pytest.fail('exporting a plan must not compute or schedule geometry')

    monkeypatch.setattr(implementation, 'apply_plan', forbidden)
    monkeypatch.setattr(implementation, 'build_process_preview', forbidden)
    monkeypatch.setattr(backend.worker, 'submit', forbidden)
    payload = request_plan()
    code, exported = post(server, '/api/export-plan', payload)
    assert code == 200 and exported['filename'] == 'tiny-diy.json'
    assert exported['url'].startswith('/runs/_plan_') and exported['url'].endswith('/plan.json?download=1')
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
    connection.request('GET', exported['url'])
    response = connection.getresponse()
    assert response.status == 200
    assert response.getheader('Content-Type') == 'application/json; charset=utf-8'
    assert response.getheader('Content-Disposition') == 'attachment; filename="tiny-diy.json"'
    assert json.loads(response.read()) == payload['plan']
    connection.close()
    assert backend.jobs == {} and backend.catalog()['history'] == []
    result_folder = backend.output / exported['url'].split('/')[2]
    assert [path.name for path in result_folder.iterdir()] == ['plan.json']


def test_many_plan_exports_do_not_hide_an_older_complete_result(diy_server):
    _, backend = diy_server
    full = backend.output / 'full_result'
    full.mkdir(parents=True)
    io.save_json(full / 'manifest.json', {'status': 'ready', 'asset_id': 'tiny', 'created_at': 'test', 'operations': [], 'total_strands': 11})
    io.save_json(full / 'verification.json', {'passed': True})
    for index in range(105):
        (backend.output / f'_plan_{index}').mkdir()
    assert [item['id'] for item in backend.catalog()['history']] == ['full_result']


def test_catalog_asset_ready_requires_both_geometry_files(tmp_path):
    """Availability follows root-relative or absolute paths, not config-relative paths."""
    hair = tmp_path / 'geometry' / 'source.hair'
    hair.parent.mkdir()
    hair.touch()
    bust = tmp_path / 'geometry' / 'head.obj'
    bust.touch()
    for asset_id, bust_path in [('ready', str(bust)), ('missing', 'geometry/missing.obj')]:
        folder = tmp_path / 'assets' / asset_id
        folder.mkdir(parents=True)
        (folder / 'asset.json').write_text(json.dumps({
            'asset_id': asset_id, 'hair_path': 'geometry/source.hair', 'bust_path': bust_path,
        }))
    backend = implementation.Backend(tmp_path)
    try:
        catalog = backend.catalog()
        assert catalog['asset_ready'] == {'ready': True, 'missing': False}
        assert set(catalog) == {'assets', 'asset_names', 'asset_ready', 'presets', 'history', 'model_calls'}
        hair.unlink()
        assert backend.catalog()['asset_ready'] == {'ready': False, 'missing': False}
    finally:
        backend.close()
