"""Offline bounded parameter search; no LLM, API key, or network is used.

Every candidate starts from the original asset and is independently evaluated
against one frozen target. Only the selected candidate is optionally rendered.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import time

if __package__:
    from .haircut_tool import (inspect_asset, apply_plan, evaluate_run, read_json,
                               resolve_path, save_json, sha256_file, validate_target)
else:
    from haircut_tool import (inspect_asset, apply_plan, evaluate_run, read_json,
                              resolve_path, save_json, sha256_file, validate_target)


PROFILE_PATH = 'examples/haircut_profiles.json'


def target_from_profile(asset_id, profile_id):
    catalog = read_json(PROFILE_PATH)
    matches = [p for p in catalog['profiles'] if p['id'] == profile_id]
    if len(matches) != 1:
        raise ValueError(f'unknown or duplicate profile: {profile_id}')
    p = matches[0]['parameters']
    soft = 'softness_mm' in p or 'seed' in p
    geometry = {'cut_below_nose_mm': p['cut_below_nose_mm'], 'cut_slope': p['cut_slope']}
    if soft:
        geometry.update(softness_mm=p['softness_mm'], seed=p['seed'])
    target = {'schema_version': '1.0', 'asset_id': asset_id, 'template': 'bob_soft' if soft else 'bob_plane',
              'target': geometry,
              'constraints': {'min_keep_length_mm': p['min_keep_length_mm'],
                              'allow_length_increase': False, 'preserve_roots': True}}
    validate_target(target)
    return target


def candidate_parameters(target, offsets=(-25, 0, 25)):
    params = validate_target(target)
    if not isinstance(offsets, (tuple, list)) or not 1 <= len(offsets) <= 5:
        raise ValueError('provide between 1 and 5 candidate offsets')
    result = []
    for offset in offsets:
        if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset):
            raise ValueError('candidate offsets must be finite numbers in millimetres')
        height = params['cut_below_nose_mm'] + offset
        if not 0 <= height <= 300:
            continue
        candidate = {**params, 'cut_below_nose_mm': float(height)}
        if candidate not in result:
            result.append(candidate)
    if not result:
        raise ValueError('all candidate offsets leave the supported height range [0, 300] mm')
    return result


def rank_candidate(metrics, params, target_params):
    """Lexicographic ordering; hard validity and fixed-target status come first."""
    if metrics.get('constraints_passed') is not True:
        return [3, 1., 1e9, 1e9]
    status_rank = {'pass': 0, 'partial': 1, 'fail': 2}.get(metrics.get('target_status'), 3)
    coverage = metrics.get('target_coverage')
    coverage_penalty = 1. if coverage is None else 1. - float(coverage)
    error = metrics.get('tip_target_error_mean_mm')
    if error is None:
        error = metrics.get('tip_plane_error_mean_mm')
    error = 1e9 if error is None else float(error)
    deviation = abs(params['cut_below_nose_mm'] - target_params['cut_below_nose_mm'])
    deviation += 100 * abs(params['cut_slope'] - target_params['cut_slope'])
    return [status_rank, coverage_penalty, error, deviation]


def _instructions(summary):
    region = summary['target_parameters'].get('region', 'all')
    region_label = {'all': '全头', 'front': '前区', 'back': '后区',
                    'left': '左区', 'right': '右区'}.get(region, region)
    if summary.get('template') == 'bob_soft':
        geometry = summary['target_parameters']
        mode = (f"- 本次为软化发尾，固定强度 {geometry['softness_mm']:g} mm，固定种子 {geometry['seed']}；"
                "在基准线附近形成有限长短差。")
    else:
        mode = '- 本次为平面齐剪。'
    lines = ['# 离线规划结果', '', '- 本次使用确定性参数搜索，模型调用次数为 0。',
             '- 目标在 target.json 中冻结；每个候选都从原始资产开始。',
             f'- 固定操作区域：{region_label}（`{region}`），不由候选搜索切换。',
             mode, '- 本次只执行几何截断，不包含提拉、回弹或真实理发效果预测。', '',
             f"状态：`{summary['status']}`；选定候选：`{summary.get('selected_candidate')}`。"]
    if region != 'all':
        lines += ['', '只修改目标区域内发丝；按原始发束在固定参考高度附近的位置确定分区，区域外发丝保留原始几何。']
    selected = next((c for c in summary['candidates'] if c['candidate_id'] == summary.get('selected_candidate')), None)
    if selected:
        m, p = selected['metrics'], selected['parameters']
        lines += ['', f"- 剪线：鼻尖下方 {p['cut_below_nose_mm']:g} mm；斜率 {p['cut_slope']:g}。",
                  f"- 最短保留长度：{p['min_keep_length_mm']:g} mm。",
                  f"- 实际改变：{m['cut_strands']} 根；发根位移：{m['max_root_displacement_mm']:g} mm。",
                  f"- 可达交点覆盖率：{m['target_coverage']}；保护数量：{m['protected_strands']}；不可达数量：{m['unreachable_strands']}。",
                  f"- 剪后文件：`{selected['after_hair']}`",
                  f"- 独立检查：`{Path(selected['run_dir']) / 'metrics.json'}`"]
        if summary['status'] == 'partial':
            lines += ['', '目标仅部分达成，需阅读保护/不可达/无交点数量；不能把可达集合覆盖率说成全部发丝均达到目标。']
    if summary.get('error'):
        lines += ['', '未完成原因：' + summary['error']]
    if summary.get('preview_error'):
        lines += ['', '几何结果已保留；预览错误：' + summary['preview_error']]
    lines += ['', '## 候选比较', '', '| 候选 | 鼻尖下方 mm | 几何检查 | 目标状态 | 覆盖率 | 平均末端误差 mm |',
              '| --- | --- | --- | --- | --- | --- |']
    for c in summary['candidates']:
        m = c.get('metrics', {})
        error = m.get('tip_target_error_mean_mm')
        if error is None:
            error = m.get('tip_plane_error_mean_mm')
        lines += [f"| {c['candidate_id']} | {c['parameters']['cut_below_nose_mm']:g} | {m.get('constraints_passed')} | {m.get('target_status', 'error')} | {m.get('target_coverage')} | {error} |"]
    return '\n'.join(lines) + '\n'


def plan_cut(config_path, target_path, out_dir, offsets=(-25, 0, 25), preview=False, n_preview=3000):
    config_path = resolve_path(config_path)
    cfg = read_json(config_path)
    target = copy.deepcopy(target_path) if isinstance(target_path, dict) else read_json(target_path)
    target_params = validate_target(target, cfg['asset_id'])
    parameters = candidate_parameters(target, offsets)
    out = resolve_path(out_dir)
    if out.exists():
        raise FileExistsError('planner output must be a new directory')
    out.mkdir(parents=True)
    target_file = out / 'target.json'
    save_json(target_file, target)
    frozen_bytes = target_file.read_bytes()
    summary = {'schema_version': '1.0', 'mode': 'deterministic_search', 'model_calls': 0,
               'status': 'running', 'asset_id': cfg['asset_id'], 'asset_config': str(config_path),
               'template': target['template'], 'target_parameters': copy.deepcopy(target_params),
               'target_path': str(target_file), 'target_sha256': sha256_file(target_file),
               'started_at': datetime.now(timezone.utc).isoformat(),
               'selected_candidate': None, 'selected_run_dir': None, 'after_hair': None,
               'candidates': [], 'ranking': 'hard validity, fixed-target status, coverage, mean target error (legacy plane fallback), parameter deviation',
               'tool_sha256': sha256_file(resolve_path('scripts/haircut_tool.py')),
               'planner_sha256': sha256_file(Path(__file__))}
    start = time.perf_counter()

    def checkpoint(event, **payload):
        with (out / 'planner_trace.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps({'event': event, 'model_calls': 0, **payload}, ensure_ascii=False, allow_nan=False) + '\n')
        save_json(out / 'summary.json', summary)

    def unchanged_target():
        if target_file.read_bytes() != frozen_bytes:
            raise ValueError('fixed target snapshot changed; stopping planner')

    try:
        summary['inspection'] = inspect_asset(config_path)
        save_json(out / 'inspection.json', summary['inspection'])
        checkpoint('inspected')
        for index, params in enumerate(parameters, 1):
            unchanged_target()
            candidate_id = f'c{index:02d}'
            candidate_dir = out / 'candidates' / candidate_id
            c = {'candidate_id': candidate_id, 'parameters': params, 'accepted': False}
            summary['candidates'].append(c)
            t0 = time.perf_counter()
            try:
                plan = {'schema_version': '1.0', 'asset_id': cfg['asset_id'], 'source_target': str(target_file),
                        'operations': [{'op': 'cut_soft' if target['template'] == 'bob_soft' else 'cut_plane',
                                        **params, 'region': target.get('region', 'all')}]}
                c.update(apply_plan(config_path, plan, candidate_dir))
                unchanged_target()
                c['metrics'] = evaluate_run(config_path, candidate_dir, target_file)
                c['rank'] = rank_candidate(c['metrics'], params, target_params)
                c['accepted'] = c['metrics']['constraints_passed'] and c['metrics']['target_status'] in {'pass', 'partial'}
            except Exception as exc:
                c['error'] = f'{type(exc).__name__}: {exc}'
                c['rank'] = [4, 1., 1e9, 1e9]
            c['elapsed_seconds'] = time.perf_counter() - t0
            checkpoint('candidate_checked', candidate_id=candidate_id, accepted=c['accepted'], rank=c['rank'])
            print(f"CANDIDATE_DONE {candidate_id} {c.get('metrics', {}).get('target_status', 'error')}", flush=True)
        accepted = [c for c in summary['candidates'] if c['accepted']]
        if not accepted:
            raise RuntimeError('no candidate meets the fixed target and geometry checks; review candidates instead of claiming success')
        winner = min(accepted, key=lambda c: (c['rank'], c['candidate_id']))
        # Recheck the selected result, so cached metrics cannot outlive a changed file.
        unchanged_target()
        winner['metrics'] = evaluate_run(config_path, winner['run_dir'], target_file)
        if (not isinstance(winner['metrics'], dict)
                or winner['metrics'].get('constraints_passed') is not True
                or winner['metrics'].get('target_status') not in {'pass', 'partial'}):
            raise RuntimeError('selected candidate no longer passes independent evaluation')
        summary.update(selected_candidate=winner['candidate_id'], selected_run_dir=winner['run_dir'],
                       after_hair=winner['after_hair'], status='completed' if winner['metrics']['target_status'] == 'pass' else 'partial')
        if preview:
            try:
                if __package__:
                    from .haircut_preview import render_comparison
                else:
                    from haircut_preview import render_comparison
                summary['preview'] = render_comparison(resolve_path(cfg['hair_path']), winner['after_hair'],
                                                       resolve_path(cfg['bust_path']), out / 'preview', n_strands=n_preview)
            except Exception as exc:
                summary['preview_error'] = f'{type(exc).__name__}: {exc}'
    except Exception as exc:
        summary['status'] = 'failed'
        summary['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        summary['elapsed_seconds'] = time.perf_counter() - start
        summary['finished_at'] = datetime.now(timezone.utc).isoformat()
        checkpoint('finished', status=summary['status'])
        (out / 'instructions.md').write_text(_instructions(summary), encoding='utf-8')
    return summary


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--asset-config', default='assets/big_wavy1/asset.json')
    group = ap.add_mutually_exclusive_group()
    group.add_argument('--target')
    group.add_argument('--profile')
    ap.add_argument('--list-profiles', action='store_true')
    ap.add_argument('--out')
    ap.add_argument('--offsets', default='-25,0,25', help='comma-separated height offsets, at most five')
    ap.add_argument('--preview', action='store_true')
    ap.add_argument('--preview-strands', type=int, default=3000)
    args = ap.parse_args(argv)
    try:
        if args.list_profiles:
            print(json.dumps(read_json(PROFILE_PATH), ensure_ascii=False, indent=2))
            return 0
        if not args.out or not (args.target or args.profile):
            ap.error('--out and exactly one of --target / --profile are required')
        target = args.target
        if args.profile:
            target = target_from_profile(read_json(args.asset_config)['asset_id'], args.profile)
        result = plan_cut(args.asset_config, target, args.out,
                          offsets=[float(x) for x in args.offsets.split(',')],
                          preview=args.preview, n_preview=args.preview_strands)
        print(json.dumps({k: result.get(k) for k in ['status', 'model_calls', 'selected_candidate', 'after_hair', 'error']}, ensure_ascii=False, indent=2))
        return 1 if result['status'] == 'failed' else 0
    except (ValueError, OSError, KeyError) as exc:
        print(f'PLANNER_ERROR: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
