"""Local, provider-neutral head tools and an isolated Claude Code MCP harness.

Only structured metrics and the user's text cross the model boundary. Choosing
an Agent candidate requests a preview; publishing remains a separate user action.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import sys
import time

from . import reconstruction_runtime
from .head_review import OPERATIONS, REGIONS, operation
from .reconstruction_jobs import atomic_json

SERVER = 'head'
CODE_ROOT = Path(__file__).resolve().parents[1]


def _schema(properties=None, required=()):
    return {'type':'object', 'properties':properties or {}, 'required':list(required), 'additionalProperties':False}


CANDIDATE = {'type':'string', 'pattern':r'^(original|c[0-9]{3})$'}
OPERATION_SCHEMA = _schema({
    'type':{'type':'string','enum':list(OPERATIONS)},
    'region':{'type':'string','enum':list(REGIONS)},
    'strength':{'type':'number','minimum':.05,'maximum':1},
    'amount_mm':{'type':'number','minimum':-2,'maximum':2},
}, ('type','region'))
TOOL_SPECS = {
    'inspect_head': {'description':'Inspect current head numeric mesh metrics and existing validation. No images or file paths are returned.', 'inputSchema':_schema()},
    'inspect_observations': {'description':'Inspect locally available video observation metadata without sending media.', 'inputSchema':_schema()},
    'preview_head_adjustment': {'description':'Compute a bounded local candidate. Failed checks cannot be selected. Uses the selected candidate or original as its base.', 'inputSchema':_schema({'operation':OPERATION_SCHEMA}, ('operation',))},
    'evaluate_head_revision': {'description':'Read validation and numeric metrics for a candidate or original.', 'inputSchema':_schema({'candidate':CANDIDATE}, ('candidate',))},
    'compare_head_revisions': {'description':'Compare numeric reports for original/candidates.', 'inputSchema':_schema({'left':CANDIDATE,'right':CANDIDATE}, ('left','right'))},
    'select_review_revision': {'description':'Select a passed computed candidate for USER REVIEW ONLY. Does not accept or publish to the workbench.', 'inputSchema':_schema({'candidate':CANDIDATE}, ('candidate',))},
    'undo_head_adjustment': {'description':'Return preview selection to its parent candidate or original. History remains intact.', 'inputSchema':_schema()},
}
INSTRUCTIONS = '''You are a head reconstruction review assistant. Use only the head tools.
Inspect the head and observations first. Turn the user request into a bounded, explicit operation
only when supported. Never claim an image, eyelid geometry, missing topology, or visual quality
was inspected from numeric metrics. Do not send or request local media via other tools.
Generate actual candidates, inspect validation, compare with original, then select a passed
candidate for user review. A selected candidate is NOT accepted for workbench use; tell the user
to compare it and click Enter Workbench themselves. If observations or supported geometry cannot
fulfil the request, explain the limitation honestly; never invent a successful candidate.
Available operations: scalp_blend at scalp_seam; smooth/offset at an explicitly selected region;
texture_reproject at left_eye/right_eye/eyebrows/lips with actual usable observations only.
Displacement is bounded to 2 mm and strength to 0.05..1. Do not broaden the requested region.
Tool errors are real: failed candidates cannot be used. Keep tool calls within the stated budget.'''


def capabilities(root):
    try:
        settings = reconstruction_runtime.configuration(root).get('head_agent', {})
        if not isinstance(settings, dict) or settings.get('enabled') is not True:
            return {'available':False, 'missing':'头部 Agent 未启用；请在本机 reconstruction.local.json 配置 head_agent.enabled'}
        provider = settings.get('provider','claude_code')
        if provider in {'openai_chat','openai_responses','team_http'}:
            from .head_agent_http import settings as http_settings
            http_settings(settings)
            return {'available':True, 'missing':''}
        if provider != 'claude_code':
            return {'available':False, 'missing':'不支持的头部 Agent provider；请配置组内 HTTP 接口或 Claude Code'}
        cli = settings.get('cli', 'claude')
        if not isinstance(cli, str) or not cli or not shutil.which(cli):
            return {'available':False, 'missing':'未找到头部 Agent 的 Claude Code CLI；请配置 head_agent.cli'}
        return {'available':True, 'missing':''}
    except (OSError, ValueError, TypeError) as error:
        return {'available':False, 'missing':'头部 Agent 配置不可用：'+str(error)[:250]}


def _numeric(value):
    """Deliberately exclude paths, text, encoded media and image payloads."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value
    if isinstance(value, dict):
        return {str(k):v for k,item in value.items()
                if '/' not in str(k) and '\\' not in str(k) and (v := _numeric(item)) is not None}
    if isinstance(value, list):
        return [v for item in value[:100] if (v := _numeric(item)) is not None]
    return None


def _safe_text(value, maximum=1000):
    """Bound user-visible/model-visible text and remove local absolute paths."""
    text = re.sub(r'''(?:file://)?/(?:[^\s\[\]'";:,]+)''', '<local>', str(value))
    text = re.sub(r'''[A-Za-z]:\\[^\s\[\]'";:,]+''', '<local>', text)
    return ' '.join(text.split())[:maximum]


def _transcript_result(path):
    assistant_text, result_text, failed = '', '', False
    with Path(path).open(encoding='utf-8', errors='replace') as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get('type') == 'assistant':
                message = event.get('message')
                if isinstance(message, dict) and isinstance(message.get('content'), list):
                    parts = [item['text'] for item in message['content'] if isinstance(item, dict)
                             and item.get('type') == 'text' and isinstance(item.get('text'), str)]
                    text = ' '.join(parts).strip()
                    if text:
                        assistant_text = _safe_text(text)
            elif event.get('type') == 'result':
                failed = failed or bool(event.get('is_error'))
                if isinstance(event.get('result'), str) and event['result'].strip():
                    result_text = _safe_text(event['result'])
    return result_text or assistant_text, failed


def _limit(settings, name, default, maximum):
    value = settings.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f'{name} must be between 1 and {maximum}')
    return value


class HeadReviewSession:
    """Bound to a single local head. Tools never accept filesystem paths."""
    def __init__(self, config, emit=None):
        self.config = copy.deepcopy(config)
        self.folder = Path(config['folder']).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        if (self.folder/'session.json').exists():
            raise FileExistsError('preserving existing head Agent session')
        self.candidate_root = Path(config.get('candidate_root', self.folder/'candidates')).resolve()
        self.candidate_root.mkdir(parents=True, exist_ok=True)
        self.base_head = Path(config['base_head']).resolve()
        self.base_asset = Path(config['base_asset']).resolve()
        settings = config.get('head_agent', {})
        self.max_calls = _limit(settings, 'max_tool_calls', 24, 100)
        self.max_candidates = _limit(settings, 'max_candidates', 4, 12)
        self.calls, self.candidates, self.selected = [], {}, None
        self.emit = emit or (lambda **event:None)
        self._save()

    def _save(self):
        atomic_json(self.folder/'session.json', dict(selected=self.selected, calls=self.calls,
                    candidates=self.candidates, max_tool_calls=self.max_calls, max_candidates=self.max_candidates))

    def _lookup(self, name):
        if name == 'original':
            return dict(head_dir=str(self.base_head), asset_directory=str(self.base_asset),
                        report={'passed':True,'original':True}, parent=None)
        if not isinstance(name, str) or name not in self.candidates:
            raise ValueError('unknown candidate in this head session')
        return self.candidates[name]

    def _metrics(self, name):
        item = self._lookup(name)
        head = Path(item['head_dir'])
        vertices = faces = 0
        obj = head/'head.obj'
        if obj.is_file():
            with obj.open(errors='replace') as stream:
                for line in stream:
                    vertices += line.startswith('v ')
                    faces += line.startswith('f ')
        return {'candidate':name, 'vertices':vertices, 'faces':faces, 'report':_numeric(item['report'])}

    def _validate(self, name, arguments):
        if name not in TOOL_SPECS:
            raise ValueError('unknown or forbidden head tool')
        if not isinstance(arguments, dict):
            raise ValueError('tool arguments must be an object')
        schema = TOOL_SPECS[name]['inputSchema']
        if set(arguments)-set(schema['properties']) or set(schema['required'])-set(arguments):
            raise ValueError('invalid head tool arguments')
        for key in ('candidate','left','right'):
            if key in arguments:
                self._lookup(arguments[key])

    def call(self, name, arguments=None):
        began = time.time()
        entry = {'name':str(name), 'started_at':began}
        self._trace(dict(entry, phase='started'))
        # Do not persist arbitrary attempted path/media arguments from an untrusted caller.
        try:
            if len(self.calls) >= self.max_calls:
                raise ValueError('head tool call limit reached')
            self._validate(name, arguments)
            if name == 'preview_head_adjustment':
                entry['operation'] = operation(arguments['operation'])
            result = self._call(name, arguments)
            payload = {'ok':True, **result}
        except Exception as error:
            payload = {'ok':False, 'error_type':type(error).__name__, 'error':_safe_text(error, 800)}
        entry.update(ok=payload['ok'], seconds=round(time.time()-began, 3))
        if 'operation' in payload:
            entry['operation'] = payload['operation']
        if 'candidate' in payload:
            entry['candidate'] = payload['candidate']
        if not payload['ok']:
            entry['error'] = payload['error']
        self.calls.append(entry)
        self._save()
        self._trace(dict(entry, phase='completed'))
        self.emit(kind='agent_tool', tool=str(name), ok=payload['ok'], candidate=payload.get('candidate'),
                  message=f'{name}：'+('完成' if payload['ok'] else payload['error']))
        return payload

    def _trace(self, entry):
        with (self.folder/'trace.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(entry, ensure_ascii=False, allow_nan=False)+'\n')
        if entry.get('phase') in {'started','progress'}:
            self.emit(kind='agent_tool',tool=entry['name'],phase=entry['phase'],
                      candidate=entry.get('candidate'),progress=entry.get('progress'),
                      message=entry.get('message',entry['name']+'：正在执行'))

    def _call(self, name, arguments):
        if name == 'inspect_head':
            return self._metrics(self.selected or 'original')
        if name == 'inspect_observations':
            job_root = Path(self.config['job_root'])
            state_path = job_root/'state.json'
            state = json.loads(state_path.read_text()) if state_path.is_file() else {}
            videos = state.get('videos', {})
            return {'slots':{slot:{'available':bool(videos.get(slot)),
                             'duration_seconds':_numeric(videos.get(slot,{}).get('duration'))}
                             for slot in ('level','high','low')},
                    'media_sent':False, 'alignment_and_visibility_checked_during_compute':True}
        if name == 'preview_head_adjustment':
            op = operation(arguments['operation'])
            if len(self.candidates) >= self.max_candidates:
                raise ValueError('head candidate limit reached')
            candidate = f'c{len(self.candidates)+1:03d}'
            parent = self.selected or 'original'
            base = self._lookup(parent)
            folder = self.candidate_root/candidate
            folder.mkdir(exist_ok=False)
            item = dict(parent=parent, operation=op, head_dir=str(folder/'head'),
                        asset_directory=str(folder/'asset'), report={'passed':False})
            self.candidates[candidate] = item  # failed attempts also consume the budget
            self._save()
            from .head_adjust import compute
            cfg = dict(self.config, folder=str(folder), base_head=base['head_dir'],
                       base_asset=base['asset_directory'], operation=op)
            def progress(**event):
                self._trace({'name':name,'phase':'progress','candidate':candidate,
                             'progress':_numeric(event.get('progress')),'message':event.get('message','正在计算候选')})
            result = compute(cfg, emit=progress)
            head, asset = self._validate_result(result, folder)
            item.update(head_dir=str(head), asset_directory=str(asset), report=result['report'])
            return {'candidate':candidate, 'operation':op, 'report':_numeric(result['report'])}
        if name == 'evaluate_head_revision':
            return self._metrics(arguments['candidate'])
        if name == 'compare_head_revisions':
            return {'left':self._metrics(arguments['left']), 'right':self._metrics(arguments['right'])}
        if name == 'select_review_revision':
            candidate = arguments['candidate']
            if candidate == 'original':
                self.selected = None
                return {'candidate':'original','selected_for_review':True,'workbench_confirmed':False}
            item = self._lookup(candidate)
            self._validate_result(item, self.candidate_root/candidate)
            self.selected = candidate
            return {'candidate':candidate,'selected_for_review':True,'workbench_confirmed':False}
        if name == 'undo_head_adjustment':
            parent = self._lookup(self.selected)['parent'] if self.selected else 'original'
            self.selected = None if parent == 'original' else parent
            return {'candidate':self.selected or 'original','workbench_confirmed':False}
        raise ValueError('unknown head tool')

    @staticmethod
    def _validate_result(result, folder):
        if not isinstance(result, dict) or result.get('report',{}).get('passed') is not True:
            raise ValueError('head candidate did not pass validation')
        head, asset = Path(result['head_dir']).resolve(), Path(result['asset_directory']).resolve()
        folder = Path(folder).resolve()
        if not head.is_relative_to(folder) or not asset.is_relative_to(folder):
            raise ValueError('candidate output escaped its immutable directory')
        if not all(p.is_file() and p.stat().st_size for p in [head/'head.obj', head/'head.glb', asset/'asset.json']):
            raise ValueError('candidate is missing actual head/asset output files')
        return head, asset

    def result(self):
        if self.selected is None:
            raise ValueError('Agent 未选择已通过检查的候选；保留原版本')
        item = self._lookup(self.selected)
        self._validate_result(item, self.candidate_root/self.selected)
        return {k:copy.deepcopy(item[k]) for k in ('head_dir','asset_directory','report')}


def _event(**event):
    print('HEAD_EVENT '+json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)


def _terminate_tree(process):
    """Normal timeout cleanup; external cancellation terminates the worker group."""
    descendants = set()
    try:
        listing = subprocess.run(['ps','-axo','pid=,ppid='],capture_output=True,text=True,timeout=5,check=True)
        pairs = [tuple(map(int,line.split())) for line in listing.stdout.splitlines() if len(line.split())==2]
        parents = {process.pid}
        while True:
            children = {pid for pid,ppid in pairs if ppid in parents}-descendants
            if not children:
                break
            descendants.update(children)
            parents = children
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    for pid in descendants:
        try:
            os.kill(pid,signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        process.terminate()
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill(); process.wait()
    for pid in descendants:
        try:
            os.kill(pid,signal.SIGKILL)
        except ProcessLookupError:
            pass


def run(context):
    context.check()
    config = reconstruction_runtime.configuration(context.manager.jobs.root)
    caps = capabilities(context.manager.jobs.root)
    if not caps['available']:
        raise ValueError(caps['missing'])
    config.update(job_id=context.job_id, job_root=str(context.manager.jobs.folder(context.job_id)),
                  folder=str(context.folder), base_head=str(context.base_head), base_asset=str(context.base_asset),
                  revision_id=context.revision_id, request=context.record['request'])
    path = context.folder/'agent_config.json'
    atomic_json(path, config)
    context.emit(kind='agent', message='启动头部 Agent；仅发送文字与结构化指标', progress=None)
    module = ('hair_ops.head_agent_http' if config.get('head_agent',{}).get('provider')
              in {'openai_chat','openai_responses','team_http'} else 'hair_ops.head_agent')
    context.process([config['python'], '-m', module, 'worker', str(path)], cwd=CODE_ROOT)
    context.check()
    result = json.loads((context.folder/'result.json').read_text())
    HeadReviewSession._validate_result(result, context.folder)
    return result


def worker(config_path):
    """Runs inside the cancellation-managed worker process, with no live API in tests."""
    config = json.loads(Path(config_path).read_text())
    out = Path(config['folder']).resolve()
    agent = out/'agent'
    agent.mkdir(mode=0o700, parents=True, exist_ok=False)
    workspace = agent/'workspace'
    workspace.mkdir(mode=0o700)
    settings = config.get('head_agent', {})
    cli = settings.get('cli', 'claude')
    if not isinstance(cli, str) or not shutil.which(cli):
        raise ValueError('Claude Code CLI is unavailable')
    model = settings.get('model','haiku')
    _limit(settings, 'max_tool_calls', 24, 100)
    _limit(settings, 'max_candidates', 4, 12)
    session_config = dict(config, folder=str(agent), candidate_root=str(out/'candidates'))
    session_path = agent/'config.json'
    atomic_json(session_path, session_config)
    server = [config.get('python',sys.executable), '-m', 'hair_ops.head_agent_mcp', '--config', str(session_path)]
    pythonpath = os.pathsep.join(filter(None, (str(CODE_ROOT), os.environ.get('PYTHONPATH',''))))
    mcp_path = agent/'mcp.json'
    atomic_json(mcp_path, {'mcpServers':{SERVER:{'type':'stdio','command':server[0],'args':server[1:],
                   'env':{'PYTHONPATH':pythonpath,'OPENBLAS_NUM_THREADS':'1'}}}})
    command = [cli, '-p', '用户调整要求：'+config['request']+'\n最多 '+str(settings.get('max_tool_calls',24))+' 次工具调用。',
               '--model', model, '--tools', '', '--mcp-config', str(mcp_path), '--strict-mcp-config',
               '--allowedTools', ','.join(f'mcp__{SERVER}__{name}' for name in TOOL_SPECS),
               '--append-system-prompt', INSTRUCTIONS, '--output-format', 'stream-json', '--verbose',
               '--no-session-persistence', '--setting-sources', '', '--disable-slash-commands']
    budget = settings.get('max_budget_usd')
    if budget is not None:
        if isinstance(budget,bool) or not isinstance(budget,(int,float)) or not math.isfinite(budget) or budget<=0:
            raise ValueError('max_budget_usd must be positive')
        command += ['--max-budget-usd', str(budget)]
    atomic_json(agent/'command.json', {'argv':command,'cwd':str(workspace)})
    timeout = settings.get('timeout', 900)
    if isinstance(timeout,bool) or not isinstance(timeout,(int,float)) or not math.isfinite(timeout) or not 1<=timeout<=3600:
        raise ValueError('head Agent timeout must be 1..3600 seconds')
    environment = {k:v for k,v in os.environ.items() if k not in ('CLAUDE_EFFORT','CLAUDE_CODE_CHILD_SESSION','CLAUDECODE')}
    environment.setdefault('MCP_TOOL_TIMEOUT','900000')
    environment['PYTHONPATH'] = pythonpath
    began = time.monotonic()
    offset = 0
    def relay():
        nonlocal offset
        trace = agent/'trace.jsonl'
        if not trace.exists():
            return
        with trace.open(encoding='utf-8') as stream:
            stream.seek(offset)
            while True:
                line = stream.readline()
                if not line or not line.endswith('\n'):
                    break
                offset = stream.tell()
                call = json.loads(line)
                if call.get('phase')=='progress':
                    _event(kind='agent_tool',tool=call['name'],phase='progress',candidate=call.get('candidate'),
                           progress=call.get('progress'),message=call.get('message','正在计算候选'))
                    continue
                started = call.get('phase')=='started'
                _event(kind='agent_tool', tool=call['name'], phase=call.get('phase'), ok=call.get('ok'), candidate=call.get('candidate'),
                       operation=call.get('operation'), message=call['name']+'：'+('正在执行' if started else '完成' if call['ok'] else call.get('error','失败')))
    with (agent/'transcript.jsonl').open('w') as output, (agent/'claude_stderr.log').open('w') as errors:
        process = subprocess.Popen(command,cwd=workspace,stdin=subprocess.DEVNULL,stdout=output,stderr=errors,env=environment)
        try:
            while process.poll() is None:
                relay()
                if time.monotonic()-began > timeout:
                    raise TimeoutError('头部 Agent 调用超时；保留原版本')
                time.sleep(.1)
            relay()
        finally:
            if process.poll() is None:
                _terminate_tree(process)
    final_text, model_failed = _transcript_result(agent/'transcript.jsonl')
    if final_text:
        _event(kind='agent_message',message=final_text)
    explanation = '：'+final_text if final_text else ''
    if process.returncode or model_failed:
        raise ValueError('Claude Code 调用失败；保留原版本'+explanation)
    state_path = agent/'session.json'
    if not state_path.is_file():
        raise ValueError('Agent 没有调用头部工具；保留原版本'+explanation)
    state = json.loads(state_path.read_text())
    candidate = state.get('selected')
    if not candidate or candidate not in state.get('candidates',{}):
        raise ValueError('Agent 未选择已通过检查的候选；保留原版本'+explanation)
    result = state['candidates'][candidate]
    HeadReviewSession._validate_result(result, out/'candidates'/candidate)
    result = {k:result[k] for k in ('head_dir','asset_directory','report')}
    result['report'] = dict(result['report'], agent_tool_calls=len(state['calls']))
    atomic_json(out/'result.json',result)
    _event(kind='agent', message='Agent 候选已就绪，等待用户对比确认',progress=1.)
    return result


def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['worker'])
    parser.add_argument('config')
    args=parser.parse_args(argv)
    worker(args.config)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
