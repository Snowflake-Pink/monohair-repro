"""Fresh-clone preparation, immutable reuse, and recovery on tiny real curves."""
from pathlib import Path
import json
import shutil
import socket
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import haircut_demo_prepare as prepare
import haircut_tool as core
import haircut_agent as agent

REPO = Path(__file__).resolve().parents[1]


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()}


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    for folder in ('examples', 'scripts'):
        shutil.copytree(REPO / folder, tmp_path / folder, ignore=shutil.ignore_patterns('__pycache__'))
    for asset in ('big_wavy1', 'short_curly1'):
        directory = tmp_path / 'assets' / asset
        directory.mkdir(parents=True)
        # Four directions; all cross both trial and final planes. The nose-level
        # protected cut has insufficient retained length and must stay partial.
        curves = [np.array([[x, 1.1, -y], [x, 1., -y], [x, .7, -y]], dtype=np.float32)
                  for x, y in ((.1, 0), (0, .1), (-.1, 0), (0, -.1))]
        source = directory / 'connected_strands.hair'
        core.write_hair(source, np.concatenate(curves), np.arange(0, 13, 3))
        bust = directory / 'bust_long_tsfm.obj'
        bust.write_text('v -.2 1 .2\nv .2 1 .2\nv .2 1 -.2\nv -.2 1 -.2\nv 0 0 0\nf 1 2 3\nf 1 3 4\n')
        shutil.copyfile(bust, directory / 'scalp_tsfm.obj')
        save(directory / 'asset.json', {'asset_id': asset, 'input_units': 'm',
             'input_coordinate_system': 'monohair_y_up', 'hair_path': str(source),
             'bust_path': str(bust), 'scalp_path': str(directory / 'scalp_tsfm.obj')})
    monkeypatch.setattr(core, 'REPO_ROOT', tmp_path)
    monkeypatch.setattr(prepare, 'ROOT', tmp_path)

    def forbidden(*args, **kwargs):
        raise AssertionError('no network or model calls are permitted')

    monkeypatch.setattr(socket, 'create_connection', forbidden)
    monkeypatch.setattr(agent.AgentSession, 'run_astra', forbidden)
    return tmp_path


@pytest.fixture
def ready(tiny):
    result = prepare.prepare(tiny)
    assert result['status'] == 'ready', result
    return tiny


def test_cold_build_and_validated_reuse_preserve_every_output_byte(tiny):
    original = snapshot(tiny / 'assets')
    first = prepare.prepare(tiny)
    assert first['status'] == 'ready', first
    assert first['historical_presets'] == 10
    assert first['api_called'] is False and first['model_calls'] == 0
    assert [item['status'] for item in first['tasks']] == ['created'] * 6
    back = next(item for item in first['tasks'] if item['name'] == 'simulated_back')
    assert [c['target_status'] for c in back['candidates']] == ['fail', 'pass']
    assert back['candidates'][1]['cut_strands'] == 1
    protected = next(item for item in first['tasks'] if item['name'] == 'short_protected')
    assert protected['candidates'][0]['target_status'] == 'partial'
    assert snapshot(tiny / 'assets') == original
    before = snapshot(tiny / 'runs')

    def never_build(*args):
        pytest.fail('a complete result must be verified and reused')

    second = prepare.prepare(tiny, runner=never_build)
    assert second['status'] == 'ready', second
    assert all(item['status'] == 'reused' for item in second['tasks'])
    assert snapshot(tiny / 'runs') == before
    assert not list((tiny / 'runs').glob('.demo_prepare_check_*'))


def test_partial_output_blocks_all_new_builds_without_overwriting(tiny):
    folder = tiny / prepare.TASKS[0].folder
    folder.mkdir(parents=True)
    (folder / 'keep.txt').write_text('valuable partial run')
    before = snapshot(tiny)
    result = prepare.prepare(tiny, runner=lambda *args: pytest.fail('must audit before building'))
    assert result['status'] == 'blocked'
    assert '改名备份' in result['tasks'][0]['recovery']
    assert snapshot(tiny) == before


@pytest.mark.parametrize('field,value', [('min_keep_length_mm', 1), ('preserve_roots', False), ('allow_length_increase', True)])
def test_fixed_protection_cannot_be_weakened(tiny, field, value):
    path = tiny / 'examples/target_bob.json'
    target = json.loads(path.read_text(encoding='utf-8'))
    target['constraints'][field] = value
    save(path, target)
    result = prepare.prepare(tiny, runner=lambda *args: pytest.fail('changed contract must block'))
    assert result['status'] == 'blocked'
    assert '不会降低保护' in result['error']
    assert not (tiny / 'runs').exists()


def test_missing_original_asset_is_actionable(tiny):
    (tiny / 'assets/short_curly1/connected_strands.hair').unlink()
    result = prepare.prepare(tiny)
    assert result['status'] == 'blocked'
    assert 'short_curly1' in result['error'] and 'hair_path' in result['error']


def test_corrupt_saved_metrics_are_not_silently_repaired(ready):
    path = ready / prepare.TASKS[0].folder / 'candidates/c01/metrics.json'
    metrics = json.loads(path.read_text(encoding='utf-8'))
    metrics['cut_strands'] += 1
    save(path, metrics)
    before = snapshot(ready / 'runs')
    result = prepare.prepare(ready)
    assert result['status'] == 'blocked'
    assert '独立重算不一致' in result['tasks'][0]['error']
    assert snapshot(ready / 'runs') == before


def test_changed_hair_rejected_and_original_files_preserved(ready):
    path = ready / prepare.TASKS[0].folder / 'candidates/c01/after.hair'
    data = bytearray(path.read_bytes())
    data[-1] ^= 1
    path.write_bytes(data)
    before = snapshot(ready / 'runs')
    result = prepare.prepare(ready)
    assert result['status'] == 'blocked'
    assert 'provenance' in result['tasks'][0]['error']
    assert snapshot(ready / 'runs') == before


def test_cross_machine_target_path_rejected_with_rebuild_guidance(ready):
    path = ready / prepare.TASKS[0].folder / 'candidates/c01/plan.json'
    plan = json.loads(path.read_text(encoding='utf-8'))
    plan['source_target'] = str(ready.parent / 'old_machine' / 'target.json')
    save(path, plan)
    before = snapshot(ready / 'runs')
    result = prepare.prepare(ready)
    assert result['status'] == 'blocked'
    assert '当前项目之外' in result['tasks'][0]['error']
    assert snapshot(ready / 'runs') == before


def test_tampered_regional_sidecar_is_not_reused(ready):
    path = ready / prepare.TASKS[3].folder / 'candidates/c02/region_labels.npz'
    with np.load(path, allow_pickle=False) as stored:
        values = {key: stored[key].copy() for key in stored.files}
    values['selected_mask'][:] = True
    np.savez(path, **values)
    before = snapshot(ready / 'runs')
    result = prepare.prepare(ready)
    assert result['status'] == 'blocked'
    bad = next(item for item in result['tasks'] if item['name'] == 'simulated_back')
    assert '分区标签' in bad['error']
    assert snapshot(ready / 'runs') == before


def test_failed_new_build_preserves_partial_files_for_diagnosis(tiny):
    def fail_after_create(root, task):
        folder = root / task.folder
        folder.mkdir(parents=True)
        (folder / 'keep.txt').write_text('partial diagnostics')
        raise RuntimeError('disk or geometry failure')
    result = prepare.prepare(tiny, runner=fail_after_create)
    assert result['status'] == 'blocked'
    assert '改名备份' in result['tasks'][0]['recovery']
    assert (tiny / prepare.TASKS[0].folder / 'keep.txt').read_text() == 'partial diagnostics'
    assert not (tiny / prepare.TASKS[1].folder).exists()


def test_existing_report_refuses_work_before_any_geometry(tiny, monkeypatch):
    report = tiny / 'existing.json'
    report.write_text('do not replace')
    monkeypatch.setattr(prepare, 'prepare', lambda *args: pytest.fail('must reject report collision first'))
    assert prepare.main(['--report', 'existing.json']) == 1
    assert report.read_text() == 'do not replace'


def test_report_path_must_stay_inside_project(tiny, monkeypatch):
    monkeypatch.setattr(prepare, 'prepare', lambda *args: pytest.fail('must reject outside path first'))
    assert prepare.main(['--report', str(tiny.parent / 'outside.json')]) == 1
    assert not (tiny.parent / 'outside.json').exists()


def test_cli_writes_new_report_after_success(tiny, monkeypatch):
    monkeypatch.setattr(prepare, 'prepare', lambda: {'status': 'ready', 'tasks': [], 'model_calls': 0})
    assert prepare.main(['--report', 'runs/new_prepare_report.json']) == 0
    result = json.loads((tiny / 'runs/new_prepare_report.json').read_text(encoding='utf-8'))
    assert result['status'] == 'ready'
