from io import BytesIO
import json
from pathlib import Path
import shutil
import threading
import pytest
from hair_ops.reconstruction_jobs import ReconstructionJobs


def completed(tmp_path):
    def runner(ctx):
        head=ctx.folder/'head';head.mkdir()
        for name in ('head.obj','head.glb','head_texture.png','scalp.obj'):(head/name).write_bytes(name.encode())
        asset=ctx.folder/'asset';asset.mkdir()
        (asset/'asset.json').write_text(json.dumps({'asset_id':'head_'+ctx.id,'head_adapter':{'reconstruction_verified':True,'reconstruction_job_id':ctx.id}}))
        return {'asset_id':'head_'+ctx.id,'asset_directory':str(asset)}
    published=[]
    jobs=ReconstructionJobs(tmp_path,runner=runner,capabilities=lambda:{'available':True},publish=published.append)
    job=jobs.create({})
    for slot in ('level','high','low'):jobs.upload(job['id'],slot,BytesIO(b'video'),5,filename=slot+'.mov')
    jobs.start(job['id']);jobs.worker.submit(lambda:None).result(timeout=3)
    return jobs,job['id'],published


def test_completed_computation_is_not_published_without_user_acceptance(tmp_path):
    jobs,jid,published=completed(tmp_path)
    try:
        assert jobs.snapshot(jid)['status']=='completed'
        assert published==[] and 'asset_id' not in jobs.snapshot(jid)
        from hair_ops.head_review import HeadReviews
        review=HeadReviews(jobs,publish=published.append)
        state=review.open(jid)
        assert state['status']=='unconfirmed' and state['selected_revision_id']=='r000'
        assert state['revisions'][0]['model_url'].startswith('/reconstruction/'+jid+'/')
        assert 'head_dir' not in state['revisions'][0]
        with pytest.raises(ValueError):review.accept(jid,'../r000')
        accepted=review.accept(jid,'r000')
        assert accepted['review']['status']=='confirmed' and accepted['asset_id']=='head_'+jid
        assert len(published)==1
        review.accept(jid,'r000');assert len(published)==1
        review.close()
        reopened=HeadReviews(jobs,publish=published.append)
        assert reopened.open(jid)['confirmed_revision_id']=='r000'
        reopened.close()
    finally:jobs.close()


def test_trial_hair_uses_declared_complete_style_over_legacy_file(tmp_path):
    import numpy as np
    from hair_ops import io
    from hair_ops.head_review import HeadReviews
    jobs,jid,published=completed(tmp_path)
    directory=jobs.folder(jid)/'asset'
    points=np.array([[0,0,0],[0,.1,0],[.01,0,0],[.01,.1,0]],np.float32)
    io.write_hair(directory/'style.hair',points[:2],np.array([0,2]))
    io.write_hair(directory/'complete.hair',points,np.array([0,2,4]))
    config=io.read_json(directory/'asset.json');config['hair_path']=str(directory/'complete.hair')
    io.save_json(directory/'asset.json',config)
    review=HeadReviews(jobs,publish=published.append)
    try:
        result=review.hair(jid,'r000')
        assert result['total_strands']==2
        assert result['sampled_strands']==2
    finally:review.close();jobs.close()


def test_adjustments_are_immutable_and_cannot_publish_or_select_stale_versions(tmp_path):
    jobs,jid,published=completed(tmp_path)
    from hair_ops.head_review import HeadReviews
    started,release=threading.Event(),threading.Event()
    def runner(context):
        started.set();release.wait(3);context.check()
        target=context.folder/'head';shutil.copytree(context.base_head,target)
        (target/'head.glb').write_bytes(b'new actual candidate')
        asset=context.folder/'asset';shutil.copytree(context.base_asset,asset)
        return {'head_dir':str(target),'asset_directory':str(asset),'report':{'passed':True,'changed_vertices':12}}
    review=HeadReviews(jobs,publish=published.append,runner=runner)
    try:
        review.open(jid)
        with pytest.raises(ValueError):review.select(jid,'r999')
        adjustment=review.adjust(jid,{'base_revision_id':'r000','operation':{'type':'smooth','region':'nose','strength':.3}})
        assert started.wait(2)
        with pytest.raises(ValueError,match='调整'):review.accept(jid,'r000')
        release.set();review.worker.submit(lambda:None).result(timeout=4)
        state=review.open(jid);assert len(state['revisions'])==2 and state['selected_revision_id']=='r001'
        assert published==[]
        with pytest.raises(ValueError):review.accept(jid,'r000')
        review.select(jid,'r000');assert review.open(jid)['selected_revision_id']=='r000'
        assert (jobs.folder(jid)/'head/head.glb').read_bytes()==b'head.glb'
        review.select(jid,'r001');review.accept(jid,'r001');assert len(published)==1
    finally:release.set();review.close();jobs.close()


def test_cancel_and_failed_adjustment_keep_last_good_revision(tmp_path):
    jobs,jid,published=completed(tmp_path)
    from hair_ops.head_review import HeadReviews
    def fail(context):raise ValueError('No valid observed eye frame')
    review=HeadReviews(jobs,publish=published.append,runner=fail)
    try:
        with pytest.raises(ValueError):review.adjust(jid,{'base_revision_id':'r000','operation':{'type':'shell','region':'nose'}})
        a=review.adjust(jid,{'base_revision_id':'r000','operation':{'type':'texture_reproject','region':'left_eye','strength':.5}})
        review.worker.submit(lambda:None).result(timeout=3)
        state=review.open(jid);assert state['selected_revision_id']=='r000' and len(state['revisions'])==1
        assert state['adjustment']['status']=='failed' and 'No valid' in state['adjustment']['message']
    finally:review.close();jobs.close()


def test_cancel_kills_descendants_even_when_the_parent_exits_first(tmp_path):
    import os,signal,subprocess,sys,time
    pidfile=tmp_path/'child.pid'
    child="import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)"
    parent="import subprocess,sys,time;from pathlib import Path;p=subprocess.Popen([sys.executable,'-c',sys.argv[2]]);Path(sys.argv[1]).write_text(str(p.pid));time.sleep(30)"
    process=subprocess.Popen([sys.executable,'-c',parent,str(pidfile),child],start_new_session=True)
    try:
        until=time.time()+3
        while not pidfile.exists() and time.time()<until:time.sleep(.01)
        assert pidfile.exists();pid=int(pidfile.read_text());time.sleep(.1)
        ReconstructionJobs._terminate(process)
        status=subprocess.run(['ps','-p',str(pid),'-o','stat='],capture_output=True,text=True).stdout.strip()
        assert not status or status.startswith('Z')
    finally:
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        process.wait()


def test_modified_preview_cannot_be_accepted_and_restart_keeps_good_version(tmp_path):
    jobs,jid,published=completed(tmp_path)
    from hair_ops.head_review import HeadReviews
    review=HeadReviews(jobs,publish=published.append)
    try:
        review.open(jid)
        (jobs.folder(jid)/'head/head.glb').write_bytes(b'changed outside review')
        with pytest.raises(ValueError,match='发生变化'):review.accept(jid,'r000')
        assert not published
    finally:review.close();jobs.close()


@pytest.mark.parametrize("restart", [False, True])
def test_accept_recovers_after_asset_move_before_confirmation_is_saved(tmp_path,restart):
    jobs,jid,published=completed(tmp_path)
    from hair_ops.head_review import HeadReviews
    destination=tmp_path/'assets'/('head_'+jid)
    def interrupted_publish(result):
        destination.parent.mkdir(parents=True,exist_ok=True)
        Path(result['asset_directory']).rename(destination)
        raise RuntimeError('simulated crash after atomic asset install')
    review=HeadReviews(jobs,publish=interrupted_publish)
    try:
        review.open(jid)
        with pytest.raises(RuntimeError,match='simulated crash'):
            review.accept(jid,'r000')
        assert not published
        if restart:
            review.close()
            reopened=HeadReviews(jobs,publish=published.append)
        else:
            reopened=review
            reopened.publish=published.append
        try:
            assert reopened.open(jid)['status']=='unconfirmed'
            accepted=reopened.accept(jid,'r000')
            assert accepted['review']['status']=='confirmed'
            assert len(published)==1 and published[0]['already_installed'] is True
            reopened.accept(jid,'r000')
            assert len(published)==1
        finally:reopened.close()
    finally:review.close();jobs.close()
