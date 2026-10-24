"""Rebuild the local demo's historical presets, entirely offline.

Run after acquiring the two original assets. Existing outputs are independently
checked in temporary candidate directories and are never overwritten. The web
viewer prepares its own display cache on first use; Blender/video exports are
optional and are not rebuilt here.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

import numpy as np

if __package__:
    from . import haircut_tool as core
else:
    import haircut_tool as core

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Task:
    name: str
    asset: str
    folder: str
    source: str
    driver: str
    selected: str
    # Candidate ID, base distance, slope, expected fixed-target status.
    candidates: tuple
    offsets: tuple = (0,)


TASKS = (
    Task('flat85', 'big_wavy1', 'runs/bob_rules_001', 'examples/target_bob.json',
         'rules', 'c01', (('c01', 85, 0, 'pass'),)),
    Task('soft85', 'big_wavy1', 'runs/bob_soft_001', 'examples/target_bob_soft.json',
         'planner', 'c01', (('c01', 85, 0, 'pass'),)),
    Task('simulated_all', 'big_wavy1', 'runs/simulated_agent_001', 'examples/simulated_agent_front_long.json',
         'simulation', 'c02', (('c01', 125, .08, 'fail'), ('c02', 105, .18, 'pass'))),
    Task('simulated_back', 'big_wavy1', 'runs/regional_agent_001', 'examples/simulated_agent_regional_back.json',
         'simulation', 'c02', (('c01', 125, .08, 'fail'), ('c02', 105, .18, 'pass'))),
    Task('short_bob', 'short_curly1', 'runs/pre_astra_001/cases/short_curly_bob',
         'examples/target_short_curly_bob.json', 'planner', 'c02',
         (('c01', 60, 0, 'fail'), ('c02', 85, 0, 'pass'), ('c03', 110, 0, 'fail')), (-25, 0, 25)),
    Task('short_protected', 'short_curly1', 'runs/pre_astra_001/cases/short_curly_protected',
         'examples/target_short_curly_protected.json', 'planner', 'c01', (('c01', 0, 0, 'partial'),)),
)


def _json(path):
    result = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(result, dict):
        raise ValueError(f'JSON 顶层必须是对象：{path}')
    return result


def _inside(root, value):
    path = Path(value)
    path = (path if path.is_absolute() else root / path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f'路径在当前项目之外，请在本机重新生成，不要直接复制旧 runs：{value}')
    return path


def _target(root, task):
    source = _json(root / task.source)
    return _json(_inside(root, source['target'])) if task.driver == 'simulation' else source


def _check_contract(task, target):
    """Pin the demo's documented targets, including every protection setting."""
    minimum = 30 if task.driver == 'simulation' else 200 if task.name == 'short_protected' else 20
    geometry = {'cut_below_nose_mm': 105 if task.driver == 'simulation' else 0 if task.name == 'short_protected' else 85,
                'cut_slope': .18 if task.driver == 'simulation' else 0}
    soft = task.name == 'soft85' or task.driver == 'simulation'
    if soft:
        geometry.update(softness_mm=12 if task.name == 'soft85' else 10,
                        seed=7 if task.name == 'soft85' else 23)
    expected = {'schema_version': '1.0', 'asset_id': task.asset,
                'template': 'bob_soft' if soft else 'bob_plane', 'target': geometry,
                'constraints': {'min_keep_length_mm': minimum, 'allow_length_increase': False, 'preserve_roots': True}}
    if task.name == 'simulated_back':
        expected['region'] = 'back'
    # An explicit `all` and the historical implicit all-region contract agree.
    actual = dict(target)
    if actual.get('region') == 'all':
        actual.pop('region')
    if actual != expected:
        raise ValueError(f'{task.name} 的目标与已交付方案不符；本脚本不会降低保护或改验收目标')
    core.validate_target(target, task.asset)


def _check_inputs(root):
    for asset in ('big_wavy1', 'short_curly1'):
        config_path = root / 'assets' / asset / 'asset.json'
        config = _json(config_path)
        if config.get('asset_id') != asset or config.get('input_units') != 'm' or config.get('input_coordinate_system') != 'monohair_y_up':
            raise ValueError(f'资产配置不匹配：{config_path}')
        for field in ('hair_path', 'bust_path', 'scalp_path'):
            if field not in config or not _inside(root, config[field]).is_file():
                raise FileNotFoundError(f'缺少 {asset} 的 {field}；先按交接指南补齐原始资产')
    for task in TASKS:
        _check_contract(task, _target(root, task))


def _run_task(root, task):
    """Only explicitly offline entry points are used; no model runner is called."""
    config, out = root / 'assets' / task.asset / 'asset.json', root / task.folder
    if out.exists():
        raise FileExistsError(f'拒绝覆盖现有目录：{out}')
    if task.driver == 'rules':
        if __package__:
            from .haircut_agent import AgentSession
        else:
            from haircut_agent import AgentSession
        session = AgentSession(mode='rules', asset_config=config, target_path=root / task.source,
                               request='按已冻结的 85 mm 水平齐剪目标执行，保留发根和最短长度。',
                               out_dir=out, preview=False)
        return session.run()
    if task.driver == 'planner':
        if __package__:
            from .haircut_planner import plan_cut
        else:
            from haircut_planner import plan_cut
        return plan_cut(config, root / task.source, out, offsets=task.offsets, preview=False)
    if __package__:
        from .haircut_simulate_agent import run_simulation
    else:
        from haircut_simulate_agent import run_simulation
    return run_simulation(root / task.source, out, preview=False)


def _check_regions(config, run, meta):
    if meta['parameters'].get('region', 'all') == 'all':
        return
    asset = core.load_asset(config)
    labels, partition = core.partition_asset(asset)
    del asset
    with np.load(run / 'region_labels.npz', allow_pickle=False) as saved:
        if (saved['labels'].dtype != np.dtype('int8') or saved['selected_mask'].dtype != np.dtype('bool')
                or saved['original_id'].dtype.kind not in 'iu'
                or not np.array_equal(saved['labels'], labels)
                or not np.array_equal(saved['selected_mask'], labels == core.REGION_NAMES.index(meta['parameters']['region']))
                or not np.array_equal(saved['original_id'], np.arange(len(labels)))
                or meta.get('partition') != partition):
            raise ValueError(f'分区标签或区域不符：{run}')


def _verify_task(root, task):
    """Evaluate scratch hard links, preserving every original output byte."""
    folder = root / task.folder
    target_path = folder / 'target.json'
    expected = _target(root, task)
    _check_contract(task, expected)
    if _json(target_path) != expected:
        raise ValueError('已保存的冻结目标与交付目标不一致')
    state = _json(folder / ('session.json' if task.driver == 'rules' else 'summary.json'))
    expected_status = 'partial' if task.name == 'short_protected' else 'completed'
    if state.get('status') != expected_status or state.get('selected_candidate') != task.selected:
        raise ValueError('流程没有完整结束，或选中的候选不符')
    if state.get('api_called', False) is not False or state.get('model_calls', 0) != 0:
        raise ValueError('本准备流程只接受零模型调用的离线结果')
    expected_mode = {'rules': 'rules', 'planner': 'deterministic_search', 'simulation': 'scripted_agent_simulation'}[task.driver]
    if state.get('mode') != expected_mode:
        raise ValueError('历史流程来源不匹配')
    config = root / 'assets' / task.asset / 'asset.json'
    parameters = core.validate_target(expected, task.asset)
    records = []
    for candidate, height, slope, status in task.candidates:
        run = folder / 'candidates' / candidate
        plan, meta, saved_metrics = (_json(run / name) for name in ('plan.json', 'run_meta.json', 'metrics.json'))
        if _inside(root, plan.get('source_target', '')) != target_path.resolve():
            raise ValueError(f'{candidate} 保留着其他机器/目录的目标路径；请备份后重建')
        candidate_params = core.validate_plan(plan, task.asset)
        wanted = {**parameters, 'cut_below_nose_mm': float(height), 'cut_slope': float(slope)}
        if candidate_params != wanted or meta.get('parameters') != wanted:
            raise ValueError(f'{candidate} 的剪发参数与预设不一致')
        _check_regions(config, run, meta)
        with tempfile.TemporaryDirectory(prefix='.demo_prepare_check_', dir=root / 'runs') as temporary:
            scratch = Path(temporary)
            for name in ('plan.json', 'run_meta.json'):
                shutil.copyfile(run / name, scratch / name)
            try:
                os.link(run / 'after.hair', scratch / 'after.hair')
            except OSError:
                shutil.copyfile(run / 'after.hair', scratch / 'after.hair')
            metrics = core.evaluate_run(config, scratch, target_path)
        if metrics.get('constraints_passed') is not True or metrics.get('target_status') != status:
            raise ValueError(f'{candidate} 独立验收不符：{metrics.get("target_status")}，预期 {status}')
        keys = ('after_sha256', 'target_sha256', 'constraints_passed', 'target_status', 'cut_strands',
                'total_strands', 'target_coverage', 'max_root_displacement_mm', 'protected_strands', 'unreachable_strands')
        if any(saved_metrics.get(key) != metrics.get(key) for key in keys):
            raise ValueError(f'{candidate} 保存的指标与独立重算不一致')
        records.append({'candidate_id': candidate, 'after_sha256': metrics['after_sha256'],
                        'target_status': status, 'cut_strands': metrics['cut_strands']})
    return records


def _recovery(folder):
    return (f'现有目录已保留，未覆盖：{folder}。先停止其他写入该目录的任务；'
            '将这个目录整体改名备份（例如追加 .backup_日期），再重新运行本脚本。'
            '不要只删除 metrics/plan，也不要修改目标来通过检查。')


def prepare(root=ROOT, *, runner=None, verifier=None):
    root = Path(root).resolve()
    runner, verifier = runner or _run_task, verifier or _verify_task
    report = {'schema_version': '1.0', 'mode': 'offline_demo_prepare', 'model_calls': 0,
              'api_called': False, 'root': str(root), 'status': 'blocked', 'tasks': [],
              'started_at': datetime.now(timezone.utc).isoformat(),
              'scope': '10 个历史方案的几何输入；网页首次加载自行生成缓存；不含 MP4/Blender 和个人自定义历史'}
    try:
        _check_inputs(root)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report['error'] = str(exc)
        return report
    pending = []
    # Audit all pre-existing outputs before generating anything new.
    for task in TASKS:
        if not (root / task.folder).exists():
            pending.append(task)
            continue
        record = {'name': task.name, 'folder': task.folder}
        report['tasks'].append(record)
        try:
            print(f'CHECK {task.name}', flush=True)
            record.update(status='reused', candidates=verifier(root, task))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            record.update(status='blocked', error=str(exc), recovery=_recovery(root / task.folder))
    if any(item['status'] == 'blocked' for item in report['tasks']):
        return report
    for task in pending:
        record = {'name': task.name, 'folder': task.folder}
        report['tasks'].append(record)
        try:
            print(f'BUILD {task.name}', flush=True)
            runner(root, task)
            record.update(status='created', candidates=verifier(root, task))
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            record.update(status='blocked', error=str(exc), recovery=_recovery(root / task.folder))
            return report
    report.update(status='ready', historical_presets=10, finished_at=datetime.now(timezone.utc).isoformat())
    return report


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', help='新的 JSON 报告路径；已存在时拒绝开始')
    args = parser.parse_args(argv)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:8]
    try:
        destination = _inside(ROOT, args.report or f'runs/demo_prepare_{stamp}.json')
        if destination.exists():
            raise FileExistsError(f'拒绝覆盖现有报告：{destination}')
        report = prepare()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
        print(json.dumps({'status': report['status'], 'report': str(destination), 'model_calls': 0,
                          'error': report.get('error')}, ensure_ascii=False, indent=2))
        if report['status'] != 'ready':
            for item in report['tasks']:
                if item['status'] == 'blocked':
                    print(item['error'] + '\n' + item['recovery'], file=sys.stderr)
        return 0 if report['status'] == 'ready' else 1
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
