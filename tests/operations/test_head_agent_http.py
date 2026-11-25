"""Local fake HTTP protocol tests; no team endpoint or paid model is contacted."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading

import pytest


@contextmanager
def fake_http(responses):
    requests=[]
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body=self.rfile.read(int(self.headers['Content-Length']))
            requests.append({'path':self.path,'headers':dict(self.headers),'body':json.loads(body)})
            code,payload,headers=responses.pop(0)
            encoded=payload if isinstance(payload,bytes) else json.dumps(payload).encode()
            self.send_response(code)
            for key,value in headers.items():self.send_header(key,value)
            self.send_header('Content-Length',str(len(encoded)));self.end_headers();self.wfile.write(encoded)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield 'http://127.0.0.1:'+str(server.server_port)+'/agent',requests
    finally:server.shutdown();server.server_close();thread.join()


def config(tmp_path,endpoint,provider='team_http'):
    head=tmp_path/'head';asset=tmp_path/'asset';head.mkdir();asset.mkdir()
    (head/'head.obj').write_text('v 0 0 0\nf 1 1 1\n');(head/'head.glb').write_bytes(b'original')
    (asset/'asset.json').write_text('{}')
    return {'folder':str(tmp_path/'adjustment'),'base_head':str(head),'base_asset':str(asset),
            'job_id':'job','job_root':str(tmp_path),'revision_id':'r001','request':'鼻子平滑些',
            'head_agent':{'enabled':True,'provider':provider,'endpoint':endpoint,'model':'simulated-group-model','timeout':2}}


def actual_candidate(cfg,emit=lambda **event:None):
    emit(progress=.3,message='正在计算局部几何')
    folder=Path(cfg['folder']);head=folder/'head';asset=folder/'asset';head.mkdir();asset.mkdir()
    (head/'head.obj').write_text('v 0 0 0\n');(head/'head.glb').write_bytes(b'computed by simulated geometry boundary')
    (asset/'asset.json').write_text('{}')
    return {'head_dir':str(head),'asset_directory':str(asset),'report':{'passed':True,'changed_vertices':4}}


def save_config(tmp_path,cfg):
    path=tmp_path/'agent_config.json';path.write_text(json.dumps(cfg));return path


def test_http_capabilities_require_explicit_endpoint_not_claude_or_default_url(tmp_path,monkeypatch):
    from hair_ops import head_agent,reconstruction_runtime
    settings={'enabled':True,'provider':'team_http','cli':'missing-claude'}
    monkeypatch.setattr(reconstruction_runtime,'configuration',lambda root:{'head_agent':settings})
    assert not head_agent.capabilities(tmp_path)['available']
    settings['endpoint']='http://127.0.0.1:9/not-contacted'
    assert head_agent.capabilities(tmp_path)['available']
    settings['max_turns']=17
    assert not head_agent.capabilities(tmp_path)['available']
    settings.pop('max_turns');settings['api_key_env']='SIMULATED_TEAM_KEY'
    monkeypatch.delenv('SIMULATED_TEAM_KEY',raising=False)
    assert not head_agent.capabilities(tmp_path)['available']
    monkeypatch.setenv('SIMULATED_TEAM_KEY','test-secret')
    assert head_agent.capabilities(tmp_path)['available']
    settings['provider']='unknown'
    assert not head_agent.capabilities(tmp_path)['available']


def test_team_http_runs_local_operations_without_media_paths_or_credential_echo(tmp_path,monkeypatch,capsys):
    from hair_ops.head_agent_http import worker
    from hair_ops import head_adjust
    monkeypatch.setattr(head_adjust,'compute',actual_candidate)
    secret='test-team-token-only-for-local-fixture'
    monkeypatch.setenv('SIMULATED_TEAM_KEY',secret)
    with fake_http([(200,{'operations':[{'type':'smooth','region':'nose','strength':.3}],
                               'message':'已生成候选 '+secret}, {})]) as (endpoint,requests):
        cfg=config(tmp_path,endpoint);cfg['head_agent']['api_key_env']='SIMULATED_TEAM_KEY'
        result=worker(save_config(tmp_path,cfg))
    assert result['report']['passed'] and Path(result['head_dir'],'head.glb').is_file()
    body=requests[0]['body'];encoded=json.dumps(body)
    assert body['schema_version']=='1.0' and body['request']=='鼻子平滑些'
    assert '/Users/' not in encoded and str(tmp_path) not in encoded and secret not in encoded
    assert {s['name'] for s in body['tools']}=={'inspect_head','inspect_observations','preview_head_adjustment',
        'evaluate_head_revision','compare_head_revisions','select_review_revision','undo_head_adjustment'}
    assert requests[0]['headers']['Authorization']=='Bearer '+secret
    output=capsys.readouterr().out
    assert secret not in output
    events=[json.loads(line[11:]) for line in output.splitlines() if line.startswith('HEAD_EVENT ')]
    assert any(e.get('phase')=='progress' and e.get('progress')==.3 for e in events)
    trace=json.loads((Path(cfg['folder'])/'agent/session.json').read_text())
    assert [call['name'] for call in trace['calls']][-4:]==['preview_head_adjustment','evaluate_head_revision','compare_head_revisions','select_review_revision']
    assert not result['report'].get('workbench_confirmed',False)


@pytest.mark.parametrize('provider',['openai_chat','openai_responses'])
def test_openai_tool_loop_executes_only_session_tools_and_preserves_call_ids(tmp_path,monkeypatch,provider):
    from hair_ops.head_agent_http import worker
    from hair_ops import head_adjust
    monkeypatch.setattr(head_adjust,'compute',actual_candidate)
    def response(calls,text=''):
        if provider=='openai_chat':
            return {'choices':[{'message':{'role':'assistant','content':text or None,
                'tool_calls':[{'id':ident,'type':'function','function':{'name':name,'arguments':json.dumps(args)}} for ident,name,args in calls]}}]}
        return {'output':[{'type':'function_call','call_id':ident,'name':name,'arguments':json.dumps(args)} for ident,name,args in calls]
                         +([{'type':'message','role':'assistant','content':[{'type':'output_text','text':text}]}] if text else [])}
    replies=[response([('call-preview','preview_head_adjustment',{'operation':{'type':'smooth','region':'nose'}})]),
             response([('call-evaluate','evaluate_head_revision',{'candidate':'c001'}),('call-select','select_review_revision',{'candidate':'c001'})]),
             response([],'仅供用户审阅，未进入工作台')]
    with fake_http([(200,reply,{}) for reply in replies]) as (endpoint,requests):
        cfg=config(tmp_path,endpoint,provider)
        result=worker(save_config(tmp_path,cfg))
    assert result['report']['passed'] and len(requests)==3
    second=requests[1]['body']
    if provider=='openai_chat':
        outputs=[m for m in second['messages'] if m.get('role')=='tool']
        assert outputs[0]['tool_call_id']=='call-preview' and json.loads(outputs[0]['content'])['candidate']=='c001'
    else:
        outputs=[m for m in second['input'] if m.get('type')=='function_call_output']
        assert outputs[0]['call_id']=='call-preview' and json.loads(outputs[0]['output'])['candidate']=='c001'
    assert str(tmp_path) not in json.dumps([r['body'] for r in requests])


@pytest.mark.parametrize('status,payload,headers',[
    (500,{'error':'DO NOT ECHO PROVIDER BODY OR KEY'},{}),
    (302,{}, {'Location':'http://127.0.0.1:9/must-not-follow'}),
    (200,b'x'*(2*1024*1024+1),{}),
    (200,b'not json',{}),
    (200,{'operations':[{'type':'shell','region':'nose'}]},{}),
],ids=['server-error','redirect','oversized','invalid-json','forbidden-operation'])
def test_http_failure_never_falls_back_to_claude_or_creates_result(tmp_path,status,payload,headers,capsys):
    from hair_ops.head_agent_http import worker
    with fake_http([(status,payload,headers)]) as (endpoint,requests):
        cfg=config(tmp_path,endpoint)
        with pytest.raises(ValueError) as failure:worker(save_config(tmp_path,cfg))
    assert len(requests)==1 and not (Path(cfg['folder'])/'result.json').exists()
    assert 'DO NOT ECHO' not in str(failure.value)+capsys.readouterr().out


def test_http_no_candidate_preserves_remote_explanation_and_local_original(tmp_path,capsys):
    from hair_ops.head_agent_http import worker
    explanation='缺少睁眼观测，请补拍清晰睁眼视频。'
    with fake_http([(200,{'operations':[],'message':explanation},{})]) as (endpoint,requests):
        cfg=config(tmp_path,endpoint)
        with pytest.raises(ValueError,match='缺少睁眼观测'):worker(save_config(tmp_path,cfg))
    assert explanation in capsys.readouterr().out
    assert Path(cfg['base_head'],'head.glb').read_bytes()==b'original'
    assert not (Path(cfg['folder'])/'result.json').exists()


def test_http_run_uses_managed_worker_and_propagates_cancellation(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from hair_ops import head_agent,reconstruction_runtime
    from hair_ops.reconstruction_jobs import Cancelled
    cfg=config(tmp_path,'http://127.0.0.1:9/not-contacted')
    monkeypatch.setattr(reconstruction_runtime,'configuration',lambda root:dict(cfg,python='configured-python'))
    folder=Path(cfg['folder']);folder.mkdir()
    called=[]
    def process(args,cwd):
        called.append((args,cwd))
        raise Cancelled('simulated cancellation at managed process boundary')
    context=SimpleNamespace(job_id='job',manager=SimpleNamespace(jobs=SimpleNamespace(root=tmp_path,folder=lambda jid:tmp_path)),
        folder=folder,base_head=Path(cfg['base_head']),base_asset=Path(cfg['base_asset']),revision_id='r001',
        record={'request':'鼻子平滑些'},check=lambda:None,emit=lambda **event:None,process=process)
    with pytest.raises(Cancelled):head_agent.run(context)
    assert called[0][0][:3]==['configured-python','-m','hair_ops.head_agent_http']


def test_openai_forbidden_tool_cannot_traverse_paths_and_turn_budget_is_enforced(tmp_path):
    from hair_ops.head_agent_http import worker
    reply={'choices':[{'message':{'tool_calls':[{'id':'call-forbidden','type':'function',
        'function':{'name':'accept','arguments':'{"path":"/etc/passwd"}'}}]}}]}
    with fake_http([(200,reply,{})]) as (endpoint,requests):
        cfg=config(tmp_path,endpoint,'openai_chat');cfg['head_agent']['max_turns']=1
        with pytest.raises(ValueError,match='最大调用轮数'):worker(save_config(tmp_path,cfg))
    state=json.loads((Path(cfg['folder'])/'agent/session.json').read_text())
    assert not state['calls'][-1]['ok'] and state['selected'] is None
    assert Path(cfg['base_head'],'head.glb').read_bytes()==b'original'
    assert not (Path(cfg['folder'])/'result.json').exists()
