"""Durable head revisions. Computing, previewing and accepting are distinct actions."""
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import threading
import time
import uuid

from .reconstruction_jobs import atomic_json, Cancelled, ReconstructionJobs

ACTIVE={'queued','running','cancelling'}
REVISION=re.compile(r'r\d{3,5}')
REGIONS=['scalp_seam','nose','cheeks','left_eye','right_eye','eyebrows','lips']
OPERATIONS=['scalp_blend','smooth','offset','texture_reproject']


def operation(value):
    if not isinstance(value,dict) or set(value)-{'type','region','strength','amount_mm'}:
        raise ValueError('无效的局部调整参数')
    result=dict(value);result.setdefault('strength',.5);result.setdefault('amount_mm',.5)
    if result.get('type') not in OPERATIONS or result.get('region') not in REGIONS:
        raise ValueError('不支持的调整或部位')
    for key,lo,hi in [('strength',.05,1.),('amount_mm',-2.,2.)]:
        number=result[key]
        if isinstance(number,bool) or not isinstance(number,(int,float)) or not lo<=number<=hi:
            raise ValueError('调整强度需为 0.05–1，位移不超过 2 mm')
    if result['type']=='scalp_blend' and result['region']!='scalp_seam':
        raise ValueError('头皮衔接工具仅用于头皮过渡区')
    if result['type']=='texture_reproject' and result['region'] not in ['left_eye','right_eye','eyebrows','lips']:
        raise ValueError('真实画面修复支持眼睛、眉毛和嘴唇')
    return result


def hashes(folder):
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(folder).iterdir()
            if p.is_file() and p.name in {'head.obj','head.glb','head_texture.png','scalp.obj'}}


class AdjustmentContext:
    def __init__(self,manager,jid,record,base):
        self.manager,self.job_id,self.id=manager,jid,record['id']
        self.folder=manager.jobs.folder(jid)/'review'/self.id
        self.folder.mkdir(parents=True,exist_ok=False)
        self.base_head=Path(base['head_dir']);self.base_asset=Path(base['asset_directory'])
        self.record=record;self.revision_id=record['revision_id']
        self.cancel=manager.cancellations[self.id]
    def check(self):
        if self.cancel.is_set():raise Cancelled('已取消调整')
    def emit(self,**event):
        self.check();self.manager.event(self.job_id,self.id,**event)
    def process(self,args,cwd):
        self.check()
        with (self.folder/'process.log').open('a') as log:
            proc=subprocess.Popen(list(map(str,args)),cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT,text=True,bufsize=1,start_new_session=True)
            with self.manager.lock:
                self.manager.processes[self.id]=proc
                self.record['worker_pgid']=proc.pid
                self.manager._save(self.job_id)
            try:
                if self.cancel.is_set():ReconstructionJobs._terminate(proc)
                for line in proc.stdout:
                    log.write(line);log.flush()
                    if line.startswith('HEAD_EVENT '):self.emit(**json.loads(line[11:]))
                    self.check()
                code=proc.wait();self.check()
                if code:
                    lines=(self.folder/'process.log').read_text(errors='replace').splitlines()
                    detail=next((line for line in reversed(lines) if line.strip()),'处理失败')
                    raise ValueError(detail[:550])
            finally:
                if proc.poll() is None:ReconstructionJobs._terminate(proc)
                with self.manager.lock:
                    self.manager.processes.pop(self.id,None)
                    self.record.pop('worker_pgid',None)
                    self.manager._save(self.job_id)


class HeadReviews:
    def __init__(self,jobs,*,publish,runner=None):
        self.jobs,self.publish,self.runner=jobs,publish,runner
        self.lock=threading.RLock();self.states={};self.cancellations={};self.processes={}
        self.worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix='head-adjustment')
    def _save(self,jid):
        state=self.states[jid]
        atomic_json(self.jobs.folder(jid)/'review.json',state)
        with self.jobs.lock:
            self.jobs.states[jid]['review']={k:state[k] for k in ['status','selected_revision_id','confirmed_revision_id','asset_id']}
            self.jobs._save(jid)
    def _reap_interrupted(self,jid,item):
        pgid=item.pop('worker_pgid',None)
        if isinstance(pgid,int) and pgid>1:
            # Verify the recorded group still contains our unique task path;
            # never kill a PID reused by an unrelated application.
            marker=str(self.jobs.folder(jid)/'review'/item['id'])
            result=subprocess.run(['ps','-axo','pgid=,command='],capture_output=True,text=True,timeout=5)
            owned=any(line.strip().split(None,1)[0]==str(pgid) and marker in line for line in result.stdout.splitlines() if line.strip())
            if owned:
                try:os.killpg(pgid,signal.SIGKILL)
                except ProcessLookupError:pass
        item.update(status='interrupted',message='服务重启，调整已中断；原版本保留')
    def _load(self,jid):
        if jid in self.states:return self.states[jid]
        job=self.jobs.snapshot(jid)
        if job['status']!='completed':raise ValueError('请等待头部重建完成')
        root=self.jobs.folder(jid);file=root/'review.json'
        if file.is_file():
            state=json.loads(file.read_text())
            for item in state['adjustments'].values():
                if item['status'] in ACTIVE:self._reap_interrupted(jid,item)
        else:
            legacy=job.get('asset_id');asset=self.jobs.root/'assets'/legacy if legacy else None
            if asset is None or not (asset/'asset.json').is_file():
                result=json.loads((root/'result.json').read_text());asset=Path(result['asset_directory'])
            head=root/'head'
            if not (head/'head.glb').is_file():raise ValueError('任务缺少完整头部预览')
            state=dict(job_id=jid,status='unconfirmed',selected_revision_id='r000',confirmed_revision_id=None,asset_id=None,
                       next_revision=1,adjustments={},latest_adjustment_id=None,
                       revisions=[dict(id='r000',label='原始重建',parent_id=None,created_at=job.get('finished_at',time.time()),passed=True,
                                       head_dir=str(head),asset_directory=str(asset),hashes=hashes(head),report={'passed':True,'original':True},operation=None)])
        for rev in state['revisions']:
            self._recover_asset(jid,rev)
            if 'asset_hashes' not in rev:rev['asset_hashes']=self._asset_hashes(rev['asset_directory'])
            texture=Path(rev['head_dir'])/'head_texture.png'
            if texture.is_file():
                with texture.open('rb') as stream:header=stream.read(24)
                if header.startswith(b'\x89PNG\r\n\x1a\n') and min(struct.unpack('>II',header[16:24]))<64:
                    rev['passed']=False;rev['report'].update(passed=False,error='缺少有效照片纹理；该候选不可采用')
                    if state['selected_revision_id']==rev['id']:state.update(selected_revision_id='r000',status='unconfirmed')
        self.states[jid]=state;self._save(jid);return state
    def _recover_asset(self,jid,rev):
        # Installation moves the staged directory atomically. A crash before
        # review.json is saved leaves a valid, deliberately unregistered
        # destination; recover its location for hash checks and user retry.
        if not (Path(rev['asset_directory'])/'asset.json').is_file():
            aid='head_'+jid+('' if rev['id']=='r000' else '_'+rev['id'])
            destination=self.jobs.root/'assets'/aid
            config=destination/'asset.json'
            if config.is_file():
                cfg=json.loads(config.read_text());meta=cfg.get('head_adapter',{})
                if (cfg.get('asset_id')==aid and meta.get('reconstruction_job_id')==jid
                        and meta.get('confirmed_revision_id')==rev['id'] and meta.get('review_confirmed') is True):
                    rev['asset_directory']=str(destination)
    def _revision(self,state,rid):
        if not isinstance(rid,str) or not REVISION.fullmatch(rid):raise ValueError('无效版本 ID')
        item=next((r for r in state['revisions'] if r['id']==rid and r['passed']),None)
        if item is None:raise ValueError('该人物没有这个可用版本')
        return item
    def _asset_hashes(self,directory):
        directory=Path(directory);cfg=json.loads((directory/'asset.json').read_text());result={}
        for key in ['hair_path','bust_path','scalp_path','bust_texture_path']:
            if key not in cfg:continue
            file=directory/Path(cfg[key]).name
            if not file.is_file():
                file=Path(cfg[key]);file=file if file.is_absolute() else self.jobs.root/file
            with file.open('rb') as stream:result[key]=hashlib.file_digest(stream,'sha256').hexdigest()
        return result
    def _busy(self,state):return any(a['status'] in ACTIVE for a in state['adjustments'].values())
    def _register(self,jid,item):
        key='review-'+item['id'];path=Path(item['head_dir'])/'head.glb'
        if not path.resolve().is_relative_to(self.jobs.folder(jid)) or not path.is_file():raise ValueError('无效模型产物')
        with self.jobs.lock:
            self.jobs.states[jid]['artifacts'][key]={'path':str(path.relative_to(self.jobs.folder(jid))),'kind':'review'}
            self.jobs._save(jid)
        return '/reconstruction/'+jid+'/'+key
    def open(self,jid):
        with self.lock:
            state=self._load(jid);public=copy.deepcopy(state)
            public.pop('next_revision',None);public.pop('adjustments',None)
            for item in public['revisions']:
                item['model_url']=self._register(jid,item)
                for key in ['head_dir','asset_directory','hashes','asset_hashes']:item.pop(key,None)
            ident=state['latest_adjustment_id'];public['adjustment']=copy.deepcopy(state['adjustments'].get(ident))
            if public['adjustment']:public['adjustment'].pop('worker_pgid',None)
            from .head_agent import capabilities
            public['capabilities']={'agent':capabilities(self.jobs.root),'operations':OPERATIONS,'regions':REGIONS}
            return public
    def select(self,jid,rid):
        with self.lock:
            state=self._load(jid)
            if self._busy(state):raise ValueError('请等待或取消当前调整')
            self._revision(state,rid);state['selected_revision_id']=rid
            state['status']='confirmed' if rid==state['confirmed_revision_id'] else 'unconfirmed'
            self._save(jid)
            return self.open(jid)
    def hair(self,jid,rid):
        """Lazy bounded display sample; the full fitted hairstyle stays local."""
        from . import io
        import numpy as np
        with self.lock:
            state=self._load(jid);rev=self._revision(state,rid)
            file=self.jobs.folder(jid)/'review'/('hair-'+rid+'.json')
            if file.is_file():return json.loads(file.read_text())
            asset=Path(rev['asset_directory']);cfg=json.loads((asset/'asset.json').read_text())
            source=asset/Path(cfg.get('hair_path','style.hair')).name
            if not source.is_file():
                source=Path(cfg['hair_path']);source=source if source.is_absolute() else self.jobs.root/source
            points,offsets=io.read_hair(source);ids=np.flatnonzero(np.diff(offsets)>=2)
            ids=ids[np.linspace(0,len(ids)-1,min(1200,len(ids))).round().astype(int)]
            curves=[]
            for i in ids:
                curve=points[offsets[i]:offsets[i+1]];steps=np.linspace(0,len(curve)-1,min(32,len(curve))).round().astype(int)
                curves.append(curve[steps].round(6).tolist())
            result=dict(revision_id=rid,kind='fitted_sample',curves=curves,sampled_strands=len(curves),total_strands=len(offsets)-1)
            file.parent.mkdir(exist_ok=True);atomic_json(file,result);return result
    def accept(self,jid,rid):
        with self.lock:
            state=self._load(jid)
            if self._busy(state):raise ValueError('调整仍在运行，请等待或取消')
            rev=self._revision(state,rid)
            if state['selected_revision_id']!=rid:raise ValueError('版本已变化，请确认当前选中的版本')
            if hashes(rev['head_dir'])!=rev['hashes']:raise ValueError('模型文件发生变化，禁止采用')
            self._recover_asset(jid,rev)
            if self._asset_hashes(rev['asset_directory'])!=rev['asset_hashes']:raise ValueError('头部或试戴发型文件发生变化，禁止采用')
            if state['status']=='confirmed' and state['confirmed_revision_id']==rid:
                return self.jobs.snapshot(jid)
            aid='head_'+jid+('' if rid=='r000' else '_'+rid)
            destination=self.jobs.root/'assets'/aid
            if not (destination/'asset.json').is_file():
                stage=Path(rev['asset_directory'])
                cfg=json.loads((stage/'asset.json').read_text());cfg['asset_id']=aid
                for key in ['hair_path','bust_path','scalp_path','bust_texture_path']:
                    if key in cfg:cfg[key]=f'assets/{aid}/'+Path(cfg[key]).name
                cfg.setdefault('head_adapter',{}).update(reconstruction_job_id=jid,reconstruction_verified=True,
                                                        confirmed_revision_id=rid,review_confirmed=True)
                atomic_json(stage/'asset.json',cfg)
                self.publish({'asset_id':aid,'asset_directory':str(stage)})
            else:
                cfg=json.loads((destination/'asset.json').read_text())
                meta=cfg.get('head_adapter',{})
                if cfg.get('asset_id')!=aid or meta.get('reconstruction_job_id')!=jid:
                    raise ValueError('已有资产与当前人物不一致')
                for name,key in [('head.obj','bust_path'),('head_texture.png','bust_texture_path'),('scalp.obj','scalp_path')]:
                    if name in rev['hashes'] and key in cfg:
                        p=Path(cfg[key]);p=p if p.is_absolute() else self.jobs.root/p
                        if hashlib.sha256(p.read_bytes()).hexdigest()!=rev['hashes'][name]:raise ValueError('已安装资产与选定版本不一致')
                self.publish({'asset_id':aid,'asset_directory':str(destination),'already_installed':True})
            if destination.is_dir():rev['asset_directory']=str(destination)
            rev['accepted_asset_id']=aid
            state.update(status='confirmed',confirmed_revision_id=rid,asset_id=aid)
            self._save(jid)
            with self.jobs.lock:
                self.jobs.states[jid].update(asset_id=aid,review={k:state[k] for k in ['status','selected_revision_id','confirmed_revision_id','asset_id']})
                self.jobs._save(jid)
            return self.jobs.snapshot(jid)
    def adjust(self,jid,body,*,agent=False):
        if not isinstance(body,dict) or set(body)-({'base_revision_id','request'} if agent else {'base_revision_id','operation'}):raise ValueError('无效调整请求')
        value=None if agent else operation(body.get('operation'))
        request=body.get('request','')
        if agent and (not isinstance(request,str) or not 1<=len(request.strip())<=2000):raise ValueError('请输入 1–2000 字调整意见')
        with self.lock:
            state=self._load(jid)
            if self._busy(state):raise ValueError('已有调整正在运行')
            base=self._revision(state,body.get('base_revision_id'))
            if base['id']!=state['selected_revision_id']:raise ValueError('基础版本已变化，请刷新后重试')
            if agent:
                from .head_agent import capabilities
                caps=capabilities(self.jobs.root)
                if not caps['available']:raise ValueError(caps['missing'])
            ident=uuid.uuid4().hex;rid=f'r{state["next_revision"]:03d}';state['next_revision']+=1
            record=dict(id=ident,status='queued',base_revision_id=base['id'],revision_id=rid,operation=value,
                        request=request,agent=agent,message='等待调整',progress=None,events=[],created_at=time.time())
            state['adjustments'][ident]=record;state['latest_adjustment_id']=ident;self.cancellations[ident]=threading.Event()
            self._save(jid);self.worker.submit(self._run,jid,ident)
            return copy.deepcopy(record)
    def event(self,jid,ident,**event):
        with self.lock:
            record=self._load(jid)['adjustments'][ident]
            record['events'].append({**event,'at':time.time()})
            for key in ['message','progress']:
                if key in event:record[key]=event[key]
            self._save(jid)
    def _run(self,jid,ident):
        with self.lock:
            state=self._load(jid);record=state['adjustments'][ident];record['status']='running';self._save(jid)
            base=self._revision(state,record['base_revision_id']);context=AdjustmentContext(self,jid,record,base)
        try:
            context.check()
            if self.runner:result=self.runner(context)
            elif record['agent']:
                from .head_agent import run
                result=run(context)
            else:
                from .head_adjust import run
                result=run(context)
            context.check()
            with self.lock:
                context.check()
                head=Path(result['head_dir']).resolve();asset=Path(result['asset_directory']).resolve()
                if not head.is_relative_to(context.folder) or not asset.is_relative_to(context.folder):raise ValueError('调整输出不属于本任务')
                if not result.get('report',{}).get('passed'):raise ValueError('候选未通过检查')
                asset_hashes=self._asset_hashes(asset)
                state['revisions'].append(dict(id=record['revision_id'],parent_id=base['id'],label=record.get('request') or {'scalp_blend':'头皮衔接','smooth':'局部平滑','offset':'形状微调','texture_reproject':'真实画面修复'}[record['operation']['type']],
                                              created_at=time.time(),passed=True,head_dir=str(head),asset_directory=str(asset),hashes=hashes(head),report=result['report'],operation=record['operation']))
                state['revisions'][-1]['asset_hashes']=asset_hashes
                state.update(selected_revision_id=record['revision_id'],status='unconfirmed')
                record.update(status='completed',progress=1.,message='候选已就绪；对比满意后点击进入工作台')
                self._save(jid)
        except (Exception,) as error:
            with self.lock:
                record.update(status='cancelled' if isinstance(error,Cancelled) else 'failed',progress=None,message=str(error)[:1200])
                self._save(jid)
    def adjustment(self,jid,ident):
        with self.lock:
            state=self._load(jid)
            if ident not in state['adjustments']:raise FileNotFoundError('调整不存在')
            return copy.deepcopy(state['adjustments'][ident])
    def cancel(self,jid,ident):
        with self.lock:
            record=self._load(jid)['adjustments'].get(ident)
            if record is None:raise FileNotFoundError('调整不存在')
            if record['status'] not in ACTIVE:return copy.deepcopy(record)
            self.cancellations[ident].set();record['status']='cancelling';self._save(jid);proc=self.processes.get(ident)
        if proc:ReconstructionJobs._terminate(proc)
        return self.adjustment(jid,ident)
    def close(self):
        for jid,state in list(self.states.items()):
            for ident,record in list(state['adjustments'].items()):
                if record['status'] in ACTIVE:self.cancel(jid,ident)
        self.worker.shutdown(wait=True)
