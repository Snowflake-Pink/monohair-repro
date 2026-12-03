"""Real upload persistence, cancellation and publication boundaries."""
from io import BytesIO
import json
from pathlib import Path
import threading

import pytest


def manager(tmp_path, **kwargs):
    from hair_ops.reconstruction_jobs import ReconstructionJobs
    return ReconstructionJobs(tmp_path, capabilities=lambda: {'available': True}, **kwargs)


def upload_three(jobs, job):
    for slot in ('level', 'high', 'low'):
        jobs.upload(job['id'], slot, BytesIO(b'video'), 5, filename=slot+'.mov')


def test_incomplete_upload_cannot_start_and_events_are_incremental(tmp_path):
    jobs = manager(tmp_path, runner=lambda *args: pytest.fail('must not run'))
    try:
        job = jobs.create({'name': '我的头部', 'hairstyle': 'tiny'})
        assert job['status'] == 'uploading'
        with pytest.raises(ValueError, match='三段'):
            jobs.start(job['id'])
        snap = jobs.snapshot(job['id'])
        assert snap['sequence'] >= 1
        assert jobs.snapshot(job['id'], after=snap['sequence'])['events'] == []
    finally:
        jobs.close()


def test_upload_is_bounded_atomic_hashed_and_rejects_invalid_slots(tmp_path):
    jobs = manager(tmp_path)
    try:
        job = jobs.create({})
        with pytest.raises(ValueError):
            jobs.upload(job['id'], '../escape', BytesIO(b'video'), 5, filename='x.mov')
        with pytest.raises(ValueError, match='完整'):
            jobs.upload(job['id'], 'level', BytesIO(b'bad'), 5, filename='x.mov')
        assert 'level' not in jobs.snapshot(job['id'])['videos']
        jobs.upload(job['id'], 'level', BytesIO(b'video'), 5, filename='../../person.MOV')
        video = jobs.snapshot(job['id'])['videos']['level']
        assert video['filename'] == 'person.MOV' and video['bytes'] == 5
        assert len(video['sha256']) == 64
        assert jobs.snapshot(job['id'])['status'] == 'uploading'
        assert not list((jobs.folder(job['id'])/'input').glob('*.part'))
    finally:
        jobs.close()


def test_restart_marks_unfinished_computation_interrupted_without_publishing(tmp_path):
    jobs = manager(tmp_path)
    job = jobs.create({})
    upload_three(jobs, job)
    state = jobs.folder(job['id'])/'state.json'
    data = json.loads(state.read_text()); data['status'] = 'running'
    state.write_text(json.dumps(data)); jobs.close()
    restarted = manager(tmp_path)
    try:
        assert restarted.snapshot(job['id'])['status'] == 'interrupted'
        assert restarted.history()[0]['id'] == job['id']
    finally:
        restarted.close()


def test_cancel_cooperative_worker_never_publishes_even_if_runner_returns(tmp_path):
    started, released = threading.Event(), threading.Event()
    published = []
    def runner(context):
        started.set(); context.cancel.wait(5); released.set()
        return {'asset_id': 'fake'}
    jobs = manager(tmp_path, runner=runner, publish=published.append)
    try:
        job = jobs.create({}); upload_three(jobs, job); jobs.start(job['id'])
        assert started.wait(2)
        jobs.cancel(job['id']); assert released.wait(2)
        jobs.worker.submit(lambda: None).result(timeout=3)
        assert jobs.snapshot(job['id'])['status'] == 'cancelled'
        assert published == []
    finally:
        jobs.close()


def test_artifacts_must_be_registered_inside_job_and_failures_are_not_assets(tmp_path):
    def runner(context):
        context.emit(stage='extract', message='actual frame', progress=.3)
        preview = context.folder/'previews'/'frame.jpg'; preview.parent.mkdir()
        preview.write_bytes(b'jpeg')
        context.artifact('frame-1', preview, kind='frame')
        with pytest.raises(ValueError):
            context.artifact('private', tmp_path/'outside.mov', kind='video')
        raise RuntimeError('actual engine error')
    published = []
    jobs = manager(tmp_path, runner=runner, publish=published.append)
    try:
        job = jobs.create({}); upload_three(jobs, job); jobs.start(job['id'])
        jobs.worker.submit(lambda: None).result(timeout=3)
        final = jobs.snapshot(job['id'])
        assert final['status'] == 'failed' and 'actual engine error' in final['error']
        assert jobs.artifact(job['id'], 'frame-1').read_bytes() == b'jpeg'
        with pytest.raises((ValueError, FileNotFoundError, KeyError)):
            jobs.artifact(job['id'], '../state.json')
        assert published == [] and 'asset_id' not in final
    finally:
        jobs.close()


def test_retry_preserves_videos_but_never_reuses_failed_artifacts(tmp_path):
    def fail(context):
        raise RuntimeError('first run failed')
    jobs = manager(tmp_path, runner=fail)
    try:
        old = jobs.create({'name': 'person'}); upload_three(jobs, old); jobs.start(old['id'])
        jobs.worker.submit(lambda: None).result(timeout=3)
        retry = jobs.retry(old['id'])
        assert retry['id'] != old['id'] and retry['status'] == 'ready'
        assert retry['videos'] == jobs.snapshot(old['id'])['videos']
        assert not retry['artifacts'] and not (jobs.folder(retry['id'])/'raw').exists()
        assert jobs.snapshot(old['id'])['status'] == 'failed'
        assert all((jobs.folder(retry['id'])/'input'/f'{slot}.mov').read_bytes() == b'video' for slot in ('level', 'high', 'low'))
    finally:
        jobs.close()
