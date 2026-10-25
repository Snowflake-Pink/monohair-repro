from http.client import HTTPConnection
import json
import threading

import pytest

from hair_ops import io
from hair_ops.server import Backend, Server
from conftest import make_plan


@pytest.fixture
def local_server(asset):
    backend=Backend(asset['root']);server=Server(('127.0.0.1',0),backend)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield server,backend
    server.shutdown();server.server_close();backend.close();thread.join()


def http(server, method, path, body=None, headers=None):
    connection=HTTPConnection('127.0.0.1',server.server_port,timeout=10)
    connection.request(method,path,body,headers or {})
    response=connection.getresponse();raw=response.read();connection.close()
    return response.status,raw


def test_browser_submits_complete_asset_job_and_can_fetch_result(local_server):
    server,backend=local_server
    plan=make_plan({'id':'cut','type':'cut_length','length_mm':150},
                   {'id':'perm','type':'perm','rod_diameter_mm':24,'time_s':900})
    code,raw=http(server,'POST','/api/run',json.dumps({'asset_id':'tiny','plan':plan}),{'Content-Type':'application/json'})
    assert code==202
    job=json.loads(raw)['job_id']
    # Wait for the queued executor task, without relying on timing or polling.
    backend.worker.submit(lambda:None).result(timeout=10)
    code,raw=http(server,'GET','/api/jobs/'+job)
    assert code==200 and json.loads(raw)['status']=='completed'
    preview=json.loads(raw)['preview_run_id']
    assert http(server,'GET',f'/runs/{preview}/preview.json')[0]==200
    assert http(server,'GET','/process-core.mjs')[0]==200
    code,raw=http(server,'GET',f'/runs/{job}/verification.json')
    assert code==200 and json.loads(raw)['passed']
    assert backend.catalog()['history'][0]['total_strands']==11
    assert len(backend.catalog()['history'])==1


@pytest.mark.parametrize('path',['/runs/../../source.hair','/%2e%2e/README.md','/runs/nope/source.hair','/vendor/../../.env'])
def test_server_does_not_expose_workspace_paths(local_server,path):
    assert http(local_server[0],'GET',path)[0]==404


def test_cross_origin_mutation_is_blocked(local_server):
    server,_=local_server
    code,_=http(server,'POST','/api/run','{}',{'Content-Type':'application/json','Origin':'https://unrelated.example'})
    assert code==403


def test_bad_encoding_is_a_normal_validation_error(local_server):
    assert http(local_server[0],'POST','/api/run',b'\xff',{'Content-Type':'application/json'})[0]==400


def test_browser_cannot_load_server_side_auxiliary_paths(local_server):
    _,backend=local_server
    plan=make_plan({'id':'map','type':'cut_length','length_map':'../../something.npz'})
    with pytest.raises(ValueError,match='CLI'):backend.submit({'asset_id':'tiny','plan':plan})
