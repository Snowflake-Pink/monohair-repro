"""Agent protocol tests use a simulated Claude executable; never a live model."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest


def config(tmp_path):
    base = tmp_path/'base'
    base.mkdir()
    head, asset = base/'head', base/'asset'
    head.mkdir(); asset.mkdir()
    (head/'head.obj').write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n')
    (head/'head.glb').write_bytes(b'original')
    (asset/'asset.json').write_text('{}')
    return dict(folder=str(tmp_path/'session'), base_head=str(head), base_asset=str(asset),
                job_root=str(tmp_path), job_id='job', revision_id='r001', request='鼻子平滑一点',
                head_agent={'enabled':True, 'max_tool_calls':12, 'max_candidates':2})


def test_capabilities_require_explicit_configuration_and_cli(tmp_path, monkeypatch):
    from hair_ops import head_agent, reconstruction_runtime
    monkeypatch.setattr(reconstruction_runtime, 'configuration', lambda root: {'head_agent':{}})
    assert head_agent.capabilities(tmp_path)['available'] is False
    monkeypatch.setattr(reconstruction_runtime, 'configuration', lambda root: {'head_agent':{'enabled':True,'cli':'missing-head-claude'}})
    assert head_agent.capabilities(tmp_path)['available'] is False
    monkeypatch.setattr(reconstruction_runtime, 'configuration', lambda root: {'head_agent':{'enabled':True,'cli':sys.executable}})
    assert head_agent.capabilities(tmp_path)['available'] is True


def test_strict_tool_schema_and_invalid_calls_never_publish(tmp_path):
    from hair_ops.head_agent import HeadReviewSession, TOOL_SPECS
    from hair_ops.head_agent_mcp import Server
    session = HeadReviewSession(config(tmp_path))
    server = Server(session)
    tools = server.handle({'jsonrpc':'2.0','id':1,'method':'tools/list'})['result']['tools']
    assert {t['name'] for t in tools} == {'inspect_head','inspect_observations','preview_head_adjustment',
        'evaluate_head_revision','compare_head_revisions','select_review_revision','undo_head_adjustment'}
    assert all(t['inputSchema']['additionalProperties'] is False for t in tools)
    assert set(TOOL_SPECS) == {t['name'] for t in tools}
    for name, arguments in [('accept',{}), ('inspect_head',{'path':'/etc/passwd'}),
                            ('preview_head_adjustment',{'operation':{'type':'shell','region':'nose'}}),
                            ('preview_head_adjustment',{'operation':{'type':'offset','region':'nose','amount_mm':3}}),
                            ('select_review_revision',{'candidate':'../c001'})]:
        assert session.call(name, arguments)['ok'] is False
    assert session.selected is None
    trace = json.loads((Path(session.folder)/'session.json').read_text())
    assert len(trace['calls']) == 5 and all(not c['ok'] for c in trace['calls'])
    with pytest.raises(ValueError, match='未选择|selected'):
        session.result()


def test_real_tool_trace_selection_undo_and_failed_geometry(tmp_path, monkeypatch):
    from hair_ops.head_agent import HeadReviewSession
    from hair_ops import head_adjust
    def compute(cfg, emit=lambda **event:None):
        folder = Path(cfg['folder']); (folder/'head').mkdir(); (folder/'asset').mkdir()
        (folder/'head/head.obj').write_text('v 0 0 0\n')
        (folder/'head/head.glb').write_bytes(b'actual candidate')
        (folder/'asset/asset.json').write_text('{}')
        return {'head_dir':str(folder/'head'),'asset_directory':str(folder/'asset'),
                'report':{'passed':True,'changed_vertices':3,'maximum_displacement_mm':.1}}
    monkeypatch.setattr(head_adjust,'compute',compute)
    session = HeadReviewSession(config(tmp_path))
    first = session.call('preview_head_adjustment',{'operation':{'type':'smooth','region':'nose'}})
    assert first['ok'] and first['candidate']=='c001'
    assert session.call('select_review_revision',{'candidate':'c001'})['ok']
    assert Path(session.result()['head_dir'],'head.glb').read_bytes()==b'actual candidate'
    assert session.call('compare_head_revisions',{'left':'original','right':'c001'})['ok']
    assert session.call('undo_head_adjustment',{})['ok'] and session.selected is None
    def fail(cfg, emit=lambda **event:None): raise ValueError('No usable observed frame')
    monkeypatch.setattr(head_adjust,'compute',fail)
    failure=session.call('preview_head_adjustment',{'operation':{'type':'texture_reproject','region':'left_eye'}})
    assert failure['ok'] is False and 'No usable' in failure['error']
    assert session.call('select_review_revision',{'candidate':'c002'})['ok'] is False
    assert session.call('preview_head_adjustment',{'operation':{'type':'smooth','region':'nose'}})['ok'] is False
    assert len(json.loads((Path(session.folder)/'session.json').read_text())['calls'])==7


def test_mcp_handles_malformed_protocol_and_preserves_limits(tmp_path):
    from hair_ops.head_agent import HeadReviewSession
    from hair_ops.head_agent_mcp import Server, serve
    from io import StringIO
    cfg=config(tmp_path);cfg['head_agent']['max_tool_calls']=1
    session=HeadReviewSession(cfg)
    output=StringIO()
    serve(session, StringIO('[]\n{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"inspect_head","arguments":{}}}\n{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"inspect_head","arguments":{}}}\n'), output)
    responses=[json.loads(line) for line in output.getvalue().splitlines()]
    assert responses[0]['error']['code']==-32600
    assert responses[1]['result']['isError'] is False
    assert responses[2]['result']['isError'] is True
    assert Server(session).handle({'jsonrpc':'2.0','id':3,'method':'resources/read'})['error']['code']==-32601


def test_simulated_claude_subprocess_uses_real_mcp_and_no_selection_fails(tmp_path):
    from hair_ops.head_agent import worker
    cfg=config(tmp_path)
    executable=tmp_path/'simulated-claude'
    executable.write_text('''#!'''+sys.executable+'''\nimport json, os, subprocess, sys
args=sys.argv[1:]
assert args[args.index('--tools')+1] == ''
assert '--strict-mcp-config' in args
assert '--allowedTools' in args
spec=json.load(open(args[args.index('--mcp-config')+1]))['mcpServers']['head']
env=dict(os.environ, **spec['env'])
proc=subprocess.Popen([spec['command'],*spec['args']],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=env)
message={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'inspect_head','arguments':{}}}
proc.stdin.write(json.dumps(message)+'\\n');proc.stdin.flush()
reply=json.loads(proc.stdout.readline())
assert reply['result']['isError'] is False
proc.stdin.close();assert proc.wait(timeout=10)==0
print(json.dumps({'type':'result','is_error':False,'result':'SIMULATED transport only'}))
''')
    executable.chmod(0o700)
    cfg['python']=sys.executable
    cfg['head_agent'].update(cli=str(executable), model='haiku')
    path=tmp_path/'config.json';path.write_text(json.dumps(cfg))
    with pytest.raises(ValueError,match='未选择|selected'):
        worker(path)
    session=json.loads((Path(cfg['folder'])/'agent/session.json').read_text())
    assert session['calls'][0]['name']=='inspect_head' and session['calls'][0]['ok']
    command=json.loads((Path(cfg['folder'])/'agent/command.json').read_text())
    assert Path(command['cwd']).name=='workspace'
    assert command['argv'][command['argv'].index('--model')+1]=='haiku'


def test_agent_timeout_terminates_simulated_client_and_its_mcp_children(tmp_path):
    from hair_ops.head_agent import worker
    import time
    cfg=config(tmp_path)
    executable=tmp_path/'simulated-slow-claude'
    pid_file=tmp_path/'child.pid'
    executable.write_text('#!'+sys.executable+'\nimport subprocess, sys, time\nfrom pathlib import Path\n'
                          +'p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(30)"])\n'
                          +'Path('+repr(str(pid_file))+').write_text(str(p.pid))\ntime.sleep(30)\n')
    executable.chmod(0o700)
    cfg['python']=sys.executable
    cfg['head_agent'].update(cli=str(executable),timeout=1)
    path=tmp_path/'config.json';path.write_text(json.dumps(cfg))
    try:
        with pytest.raises(TimeoutError):worker(path)
        pid=int(pid_file.read_text())
        # A reparented zombie is already terminated; a running child is a leak.
        result=subprocess.run(['ps','-o','stat=','-p',str(pid)],capture_output=True,text=True)
        assert result.returncode!=0 or result.stdout.strip().startswith('Z')
    finally:
        if pid_file.exists():
            try:os.kill(int(pid_file.read_text()),9)
            except ProcessLookupError:pass


@pytest.mark.parametrize('event_type', ['result','assistant','long_result'])
def test_simulated_provider_without_candidate_exposes_reason_and_remedy(tmp_path, capsys, event_type):
    from hair_ops.head_agent import worker
    cfg=config(tmp_path)
    explanation='没有合格的睁眼观测画面，当前工具不能重建眼睑；请补拍清晰睁眼视频。'
    if event_type=='long_result':explanation+='请补拍。'*500
    event=({'type':'result','is_error':False,'result':explanation} if event_type!='assistant' else
           {'type':'assistant','message':{'content':[{'type':'text','text':explanation}]}})
    executable=tmp_path/'simulated-explaining-claude'
    executable.write_text('#!'+sys.executable+'\nimport json\nprint('+repr(json.dumps(event,ensure_ascii=False))+')\n')
    executable.chmod(0o700)
    cfg['python']=sys.executable
    cfg['head_agent'].update(cli=str(executable))
    path=tmp_path/'config.json';path.write_text(json.dumps(cfg))
    with pytest.raises(ValueError) as failure:worker(path)
    messages=[json.loads(line[11:]) for line in capsys.readouterr().out.splitlines() if line.startswith('HEAD_EVENT ')]
    assert any(m.get('kind')=='agent_message' and m.get('message')==explanation[:1000] for m in messages)
    assert explanation[:1000] in str(failure.value)
    assert len(str(failure.value))<=1200
    assert not (Path(cfg['folder'])/'result.json').exists()


def test_nested_metrics_and_tool_failures_do_not_expose_absolute_paths(tmp_path, monkeypatch):
    from hair_ops.head_agent import HeadReviewSession
    from hair_ops import head_adjust
    session=HeadReviewSession(config(tmp_path))
    private='/Users/private/person/head.png'
    session.candidates['c001']={'head_dir':str(session.base_head),'asset_directory':str(session.base_asset),
                              'report':{'passed':False,'observations':{private:1,'usable_frames':0}},'parent':'original'}
    metrics=session.call('evaluate_head_revision',{'candidate':'c001'})
    assert private not in json.dumps(metrics)
    assert metrics['report']['observations']['usable_frames']==0
    def fail(cfg,emit=lambda **event:None):raise ValueError('No usable observation in '+private)
    monkeypatch.setattr(head_adjust,'compute',fail)
    error=session.call('preview_head_adjustment',{'operation':{'type':'texture_reproject','region':'left_eye'}})
    assert not error['ok'] and 'No usable observation' in error['error']
    assert '/Users/' not in json.dumps(error)
