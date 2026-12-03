"""Upload endpoints preserve old JSON/same-origin boundaries."""
from http.client import HTTPConnection
import json
import threading

import pytest
from hair_ops.server import Backend, Server


@pytest.fixture
def service(tmp_path):
    backend = Backend(tmp_path)
    server = Server(('127.0.0.1', 0), backend)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    yield server, backend
    server.shutdown(); server.server_close(); backend.close(); thread.join()


def request(server, method, path, body=None, headers=None):
    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse(); raw = response.read(); code = response.status
    connection.close()
    return code, json.loads(raw)


def test_three_stream_uploads_and_missing_input_rejection(service):
    server, _ = service
    code, state = request(server, 'POST', '/api/reconstruction/jobs', '{}', {'Content-Type': 'application/json'})
    assert code == 201
    path = '/api/reconstruction/jobs/'+state['id']
    code, error = request(server, 'POST', path+'/start', '{}', {'Content-Type': 'application/json'})
    assert code == 400 and '三段' in error['error']
    for slot in ('level', 'high', 'low'):
        code, state = request(server, 'PUT', path+'/videos/'+slot, b'video',
                              {'Content-Type': 'application/octet-stream', 'X-Video-Filename': slot+'.mov'})
        assert code == 200
    assert state['status'] == 'ready'
    code, state = request(server, 'GET', path+'?after='+str(state['sequence']))
    assert code == 200 and not state['events']
    assert all('path' not in video for video in state['videos'].values())
    assert request(server, 'GET', '/api/reconstruction/jobs')[0] == 200
    assert request(server, 'GET', '/reconstruction/'+state['id']+'/state')[0] == 404


def test_upload_cannot_bypass_local_origin_or_json_limits(service):
    server, _ = service
    code, _ = request(server, 'PUT', '/api/reconstruction/jobs/'+'a'*32+'/videos/level', b'video',
                      {'Origin': 'https://example.org', 'Content-Type': 'application/octet-stream'})
    assert code == 403
    assert request(server, 'POST', '/api/reconstruction/jobs', 'x'*65537, {'Content-Type': 'application/json'})[0] == 400


def test_successful_asset_requires_acceptance_and_survives_server_restart(asset):
    from io import BytesIO
    from pathlib import Path
    import shutil
    backend = Backend(asset['root'])
    jobs = backend.reconstruction
    jobs.capability_provider = lambda: {'available': True}
    def runner(context):
        stage = context.folder/'asset'; stage.mkdir()
        head = context.folder/'head'; head.mkdir()
        (head/'head.glb').write_bytes(b'preview')
        shutil.copyfile(asset['directory']/'bust.obj', head/'head.obj')
        cfg = json.loads(asset['config'].read_text()); cfg['asset_id'] = 'head_'+context.id
        for key in ('hair_path', 'bust_path', 'scalp_path'):
            name = Path(cfg[key]).name
            shutil.copyfile(asset['directory']/name, stage/name)
            cfg[key] = f'assets/{cfg["asset_id"]}/{name}'
        cfg['head_adapter'] = {'reconstruction_job_id': context.id, 'reconstruction_verified': True}
        (stage/'asset.json').write_text(json.dumps(cfg))
        return {'asset_id': cfg['asset_id'], 'asset_directory': str(stage)}
    jobs.runner = runner
    try:
        job = jobs.create({})
        for slot in ('level', 'high', 'low'):
            jobs.upload(job['id'], slot, BytesIO(b'video'), 5, filename=slot+'.mov')
        jobs.start(job['id']); jobs.worker.submit(lambda: None).result(timeout=5)
        final = jobs.snapshot(job['id'])
        assert final['status'] == 'completed'
        assert 'asset_id' not in final
        expected = 'head_'+job['id']
        assert expected not in backend.catalog()['assets']
        assert backend.head_reviews.open(job['id'])['status'] == 'unconfirmed'
        final = backend.head_reviews.accept(job['id'], 'r000')
        assert final['asset_id'] in backend.catalog()['assets']
    finally:
        backend.close()
    reopened = Backend(asset['root'])
    try:
        assert final['asset_id'] in reopened.catalog()['assets']
        assert reopened.reconstruction.snapshot(job['id'])['status'] == 'completed'
    finally:
        reopened.close()
