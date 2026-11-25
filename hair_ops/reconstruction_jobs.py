"""Durable local reconstruction jobs, streamed uploads and bounded artifacts.

Algorithm dependencies are loaded only by the separate reconstruction process.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid

SLOTS = ('level', 'high', 'low')
ACTIVE = {'queued', 'running', 'cancelling'}
TERMINAL = {'completed', 'failed', 'cancelled', 'interrupted'}
MAX_VIDEO = 1024**3
ID = re.compile(r'[a-f0-9]{32}')
ARTIFACT = re.compile(r'[A-Za-z0-9_-]{1,100}')


def atomic_json(path, value):
    path = Path(path)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temp.replace(path)


class Cancelled(RuntimeError):
    pass


class JobContext:
    def __init__(self, jobs, job_id):
        self.jobs, self.id = jobs, job_id
        self.folder = jobs.folder(job_id)
        self.cancel = jobs.cancellations[job_id]
        self.spec = jobs.snapshot(job_id)

    def check(self):
        if self.cancel.is_set():
            raise Cancelled('已取消重建')

    def emit(self, **event):
        self.check()
        self.jobs.emit(self.id, **event)

    def artifact(self, key, path, *, kind, **metadata):
        self.check()
        path = Path(path).resolve()
        if (not ARTIFACT.fullmatch(key) or not path.is_relative_to(self.folder)
                or not path.is_file() or path.suffix.lower() not in {'.jpg', '.png', '.json', '.bin', '.glb', '.obj', '.mtl'}
                or path.is_relative_to(self.folder/'input')):
            raise ValueError('invalid reconstruction artifact')
        with self.jobs.lock:
            self.jobs.states[self.id]['artifacts'][key] = {'path': str(path.relative_to(self.folder)), 'kind': kind, **metadata}
            self.jobs._save(self.id)
        self.emit(artifact=key, kind=kind, **metadata)

    def process(self, args, *, cwd=None, event_handler=None):
        """Run a process group; a cancellation kills its compiler/engine children too."""
        self.check()
        with (self.folder/'process.log').open('a', encoding='utf-8') as log:
            proc = subprocess.Popen(list(map(str, args)), cwd=cwd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True)
            with self.jobs.lock:
                self.jobs.processes[self.id] = proc
            if self.cancel.is_set():
                self.jobs._terminate(proc)
            try:
                for line in proc.stdout:
                    log.write(line); log.flush()
                    if line.startswith('HEAD_EVENT '):
                        event = json.loads(line[len('HEAD_EVENT '):])
                        if event_handler:
                            event_handler(event)
                        else:
                            self.emit(**event)
                    self.check()
                code = proc.wait()
                self.check()
                if code:
                    tail = (self.folder/'process.log').read_text(encoding='utf-8', errors='replace')[-2000:]
                    detail = next((line for line in reversed(tail.splitlines()) if line.strip()), '')
                    raise RuntimeError(f'重建未完成（{code}）：{detail[:500]}。详细诊断保存在本机任务 process.log。')
            finally:
                if proc.poll() is None:
                    self.jobs._terminate(proc)
                with self.jobs.lock:
                    self.jobs.processes.pop(self.id, None)


class ReconstructionJobs:
    def __init__(self, root, *, runner=None, capabilities=None, publish=None):
        self.root = Path(root).resolve()
        self.output = self.root/'runs/reconstruction'
        self.lock = threading.RLock()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='head-reconstruction')
        self.states, self.cancellations, self.processes, self.uploading = {}, {}, {}, set()
        self.runner = runner
        self.capability_provider = capabilities
        self.publish = publish or (lambda value: value)
        for path in sorted(self.output.glob('*/state.json')):
            if not ID.fullmatch(path.parent.name):
                continue
            try:
                state = json.loads(path.read_text())
                if state['id'] != path.parent.name:
                    continue
                self.states[state['id']] = state
                self.cancellations[state['id']] = threading.Event()
                if state['status'] in ACTIVE:
                    state.update(status='interrupted', message='服务已重启；本次计算中断，请重新开始。')
                    self._save(state['id'])
            except (ValueError, KeyError, OSError):
                continue

    def capabilities(self):
        if self.capability_provider:
            return self.capability_provider()
        from .reconstruction_runtime import capabilities
        return capabilities(self.root)

    def folder(self, job_id):
        if not isinstance(job_id, str) or not ID.fullmatch(job_id):
            raise ValueError('invalid reconstruction ID')
        return self.output/job_id

    def _state(self, job_id):
        self.folder(job_id)
        if job_id not in self.states:
            raise FileNotFoundError('reconstruction not found')
        return self.states[job_id]

    def _save(self, job_id):
        atomic_json(self.folder(job_id)/'state.json', self.states[job_id])

    def emit(self, job_id, **event):
        with self.lock:
            state = self._state(job_id)
            state['sequence'] += 1
            event = {**event, 'sequence': state['sequence'], 'at': time.time()}
            state['events'].append(event)
            for key in ('stage', 'message', 'progress', 'counts'):
                if key in event:
                    state[key] = {**state.get(key, {}), **event[key]} if key == 'counts' else event[key]
            state['updated_at'] = event['at']
            self._save(job_id)

    def create(self, body):
        if not isinstance(body, dict) or set(body)-{'name', 'hairstyle'}:
            raise ValueError('invalid reconstruction request')
        name = body.get('name', '我的头部')
        hairstyle = body.get('hairstyle')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise ValueError('人物名称需要 1–60 个字符')
        if hairstyle is not None and (not isinstance(hairstyle, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', hairstyle)):
            raise ValueError('invalid hairstyle')
        with self.lock:
            if sum(s['status'] not in TERMINAL for s in self.states.values()) >= 8:
                raise ValueError('待完成任务过多，请先取消不用的任务')
            job_id = uuid.uuid4().hex
            folder = self.folder(job_id); (folder/'input').mkdir(parents=True)
            self.cancellations[job_id] = threading.Event()
            self.states[job_id] = dict(id=job_id, name=name.strip(), hairstyle=hairstyle, status='uploading',
                                       stage='upload', progress=None, message='请选择并上传三段视频', sequence=0,
                                       videos={}, artifacts={}, events=[], created_at=time.time(), updated_at=time.time())
            self.emit(job_id, stage='upload', message='任务已创建，等待三段视频')
            return self.snapshot(job_id)

    def upload(self, job_id, slot, stream, length, *, filename):
        if slot not in SLOTS or not isinstance(length, int) or not 0 < length <= MAX_VIDEO:
            raise ValueError('无效视频槽位或文件超过 1 GiB')
        filename = str(filename).replace('\\', '/').rsplit('/', 1)[-1][:160]
        extension = Path(filename).suffix.lower()
        if extension not in {'.mov', '.mp4', '.m4v'}:
            raise ValueError('请选择 MOV / MP4 视频')
        with self.lock:
            state = self._state(job_id)
            if state['status'] not in {'uploading', 'ready'} or (job_id, slot) in self.uploading:
                raise ValueError('任务运行中或该视频正在上传')
            if shutil.disk_usage(self.root).free < length + 512*1024**2:
                raise ValueError('本机磁盘空间不足')
            self.uploading.add((job_id, slot))
        target = self.folder(job_id)/'input'/f'{slot}{extension}'
        part = target.with_suffix('.part')
        digest = hashlib.sha256()
        try:
            with part.open('wb') as output:
                remaining = length
                while remaining:
                    if self.cancellations[job_id].is_set():
                        raise Cancelled('已取消上传')
                    chunk = stream.read(min(1024**2, remaining))
                    if not chunk:
                        raise ValueError('视频未完整上传，请重新选择')
                    output.write(chunk); digest.update(chunk); remaining -= len(chunk)
            with self.lock:
                if self.cancellations[job_id].is_set():
                    raise Cancelled('已取消上传')
                part.replace(target)
                state['videos'][slot] = dict(filename=filename, bytes=length, sha256=digest.hexdigest(), path=str(target.relative_to(self.folder(job_id))))
                state['status'] = 'ready' if len(state['videos']) == 3 else 'uploading'
                self.emit(job_id, stage='upload', message=f'已上传 {len(state["videos"])}/3 段视频')
        finally:
            part.unlink(missing_ok=True)
            with self.lock:
                self.uploading.discard((job_id, slot))
        return self.snapshot(job_id)

    def start(self, job_id):
        with self.lock:
            state = self._state(job_id)
            if len(state['videos']) != 3:
                raise ValueError('请先完整上传三段视频')
            if state['status'] != 'ready' or any(item[0] == job_id for item in self.uploading):
                raise ValueError('任务不能重复开始，或视频尚未上传完成')
            if any(s['status'] in ACTIVE for s in self.states.values()):
                raise ValueError('已有头部重建正在运行，请等待或取消')
            caps = self.capabilities()
            if not caps.get('available'):
                raise ValueError('重建环境未就绪：' + '；'.join(caps.get('missing', [])))
            state.update(status='queued', started_at=time.time())
            self.emit(job_id, stage='preflight', message='视频已上传，等待环境和素材检查', progress=None)
            self.worker.submit(self._run, job_id)
        return self.snapshot(job_id)

    def retry(self, job_id):
        """Start a fresh attempt with verified local videos; preserve the old result."""
        with self.lock:
            state = self._state(job_id)
            if state['status'] not in {'failed', 'interrupted', 'cancelled', 'ready'} or len(state['videos']) != 3:
                raise ValueError('该任务不能重试，请重新选择三段视频')
            videos = copy.deepcopy(state['videos'])
            for item in videos.values():
                source = self.folder(job_id)/item['path']
                with source.open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != item['sha256']:
                        raise ValueError('原视频校验失败，请重新上传')
            new = self.create({'name': state['name'], 'hairstyle': state['hairstyle']})
            try:
                for slot, item in videos.items():
                    source = self.folder(job_id)/item['path']
                    target = self.folder(new['id'])/item['path']
                    try:
                        os.link(source, target)
                    except OSError:
                        shutil.copyfile(source, target)
                self.states[new['id']].update(videos=videos, status='ready', retry_of=job_id)
                self.emit(new['id'], stage='upload', message='已校验并复用原视频；计算将从头开始')
            except BaseException:
                self.cancel(new['id'])
                raise
            return self.snapshot(new['id'])

    def _run(self, job_id):
        context = JobContext(self, job_id)
        try:
            context.check()
            with self.lock:
                self.states[job_id]['status'] = 'running'; self._save(job_id)
            if self.runner is None:
                from .reconstruction_runtime import run
                result = run(context)
            else:
                result = self.runner(context)
            context.check()
            # Serialize publication against cancellation; no half-asset becomes ready.
            with self.lock:
                context.check()
                atomic_json(context.folder/'result.json', result)
                self.states[job_id].update(status='completed', review={'status':'unconfirmed'}, finished_at=time.time())
                self.emit(job_id, stage='completed', message='头部已重建，请检查与调整后确认使用', progress=1.)
        except Cancelled:
            with self.lock:
                self.states[job_id].update(status='cancelled', finished_at=time.time())
                self.emit(job_id, message='本次重建已取消', progress=None)
        except Exception as error:
            with self.lock:
                self.states[job_id].update(status='failed', error=str(error)[-3000:], finished_at=time.time())
                self.emit(job_id, message=str(error)[-1000:], progress=None)

    @staticmethod
    def _terminate(proc):
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL); proc.wait(timeout=4)
        except ProcessLookupError:
            pass
        finally:
            # The leader may exit before a Claude/MCP/engine child. Its process
            # group still exists and may otherwise keep stdout and GPU work alive.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def cancel(self, job_id):
        with self.lock:
            state = self._state(job_id)
            if state['status'] in TERMINAL:
                return self.snapshot(job_id)
            self.cancellations[job_id].set()
            proc = self.processes.get(job_id)
            state['status'] = 'cancelling' if state['status'] in ACTIVE else 'cancelled'
            self.emit(job_id, message='正在取消重建', progress=None)
        if proc:
            self._terminate(proc)
        return self.snapshot(job_id)

    def snapshot(self, job_id, after=0):
        with self.lock:
            value = copy.deepcopy(self._state(job_id))
        value['events'] = [event for event in value['events'] if event['sequence'] > after]
        for item in value['artifacts'].values():
            item.pop('path', None)
        for item in value['videos'].values():
            item.pop('path', None)
        return value

    def history(self):
        with self.lock:
            return [{key: s[key] for key in ('id', 'name', 'status', 'stage', 'created_at', 'updated_at', 'message', 'asset_id') if key in s}
                    for s in sorted(self.states.values(), key=lambda x: x['created_at'], reverse=True)[:100]]

    def artifact(self, job_id, key):
        with self.lock:
            item = self._state(job_id)['artifacts'].get(key)
            if not ARTIFACT.fullmatch(key) or item is None:
                raise FileNotFoundError('artifact not found')
            path = (self.folder(job_id)/item['path']).resolve()
            if not path.is_relative_to(self.folder(job_id)) or not path.is_file():
                raise FileNotFoundError('artifact not found')
            return path

    def close(self):
        for job_id, state in list(self.states.items()):
            if state['status'] in ACTIVE:
                self.cancel(job_id)
        self.worker.shutdown(wait=True, cancel_futures=False)
