"""Execute an explicitly authored Agent workflow without contacting any model.

The scenario and candidate policy are written before execution. Tool results
come from real geometry. AgentSession's rules mode provides the same validated
tools used by the optional API runner; its run()/run_astra() are never called.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

if __package__:
    from .haircut_agent import AgentSession, _validate_parameters
    from .haircut_tool import read_json, resolve_path, save_json, sha256_file, validate_target
else:
    from haircut_agent import AgentSession, _validate_parameters
    from haircut_tool import read_json, resolve_path, save_json, sha256_file, validate_target


def _scenario(path):
    scenario = read_json(path)
    if scenario.get('schema_version') != '1.0' or scenario.get('planning_source') != 'assistant_authored_simulation':
        raise ValueError('scenario must explicitly declare v1.0 and assistant_authored_simulation')
    for name in ('id', 'asset_config', 'target', 'request'):
        if not isinstance(scenario.get(name), str) or not scenario[name].strip():
            raise ValueError(f'scenario requires nonempty {name}')
    candidates = scenario.get('candidates')
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 5:
        raise ValueError('scenario requires 1 to 5 candidate plans')
    cfg = read_json(scenario['asset_config'])
    target = read_json(scenario['target'])
    parameters = validate_target(target, cfg['asset_id'])
    for candidate in candidates:
        if not isinstance(candidate, dict) or set(candidate) != {'label', 'reason', 'parameters'}:
            raise ValueError('candidate requires label, reason and parameters only')
        if any(not isinstance(candidate[k], str) or not candidate[k].strip() for k in ('label', 'reason')):
            raise ValueError('candidate label and reason must be nonempty strings')
        _validate_parameters(candidate['parameters'], parameters['min_keep_length_mm'])
    return scenario, target


def _workflow(scenario, target):
    lines = ['# 执行前写好的模拟 Agent 规划', '',
             '规划来源：由助手预先编写的模拟策略。未使用 Astra、API 响应或模型自主生成记录。', '',
             '## 中文需求', '', scenario['request'], '',
             '## 已确认的目标', '', '```json', json.dumps(target, ensure_ascii=False, indent=2), '```', '',
             'cut_below_nose_mm 指工作坐标 y=0 处的中心基准；倾斜后鼻尖所在前后位置的距离会不同。',
             '工作坐标脸朝 -Y，因此正斜率表示前低后高，前部保留得较长。', '',
             '## 计划的工具与反馈顺序', '', '1. inspect_asset：检查真实原始资产与坐标。']
    for index, candidate in enumerate(scenario['candidates'], 1):
        lines += [f"{index + 1}. 候选 {index}：{candidate['label']}。",
                  f"   - 事先安排的参数：`{json.dumps(candidate['parameters'], ensure_ascii=False)}`。",
                  f"   - 规划说明：{candidate['reason']}",
                  '   - apply_cut 从原始资产生成；evaluate_cut 按同一个固定目标检查。']
    lines += ['', '分支策略：几何约束失败立即停止；目标 fail 才尝试下一候选；pass 重新检查后 finalize；',
              'partial 可以选定，但必须明确报告受保护/不可达数量。所有候选都来自原始输入，不在试剪结果上继续剪。',
              '如果所有候选都未达到目标，就报告失败，不能强行选一个。', '',
              '这些是预先编写的决策规则；实际观察和结果另存于日志及 report.md。', '']
    return '\n'.join(lines)


def _report(result, scenario):
    lines = ['# 模拟 Agent 剪发：真实执行报告', '',
             '**本次是助手预先设计需求和策略，再用脚本调用真实工具；没有接入 Astra。**', '',
             f"- 执行状态：`{result['status']}`；模型调用数：`{result['model_calls']}`；API 请求：`{result['api_called']}`。",
             '- 执行前规划见 workflow.md，真实工具记录见 agent_trace.jsonl，观察和分支决策见 simulation_trace.jsonl。', '',
             '## 需求', '', scenario['request'], '', '## 真实执行过程', '',
             '| 候选 | 方案 | 剪短根数 | 几何约束 | 固定目标 | 可达覆盖率 | 平均目标误差 mm |',
             '| --- | --- | ---: | --- | --- | --- | ---: |']
    for candidate_id, c in result['candidates'].items():
        m = c.get('metrics', {})
        lines += [f"| {candidate_id} | {c.get('label', '')} | {m.get('cut_strands')} | {m.get('constraints_passed')} | {m.get('target_status')} | {m.get('target_coverage')} | {m.get('tip_target_error_mean_mm', m.get('tip_plane_error_mean_mm'))} |"]
    lines += ['', '## 根据真实结果作出的分支决定', '']
    for step in result['steps']:
        if step['event'] == 'decision':
            lines.append('- ' + step['explanation'])
    selected = result.get('selected_candidate')
    if selected:
        c = result['candidates'][selected]
        m = c['metrics']
        lines += ['', '## 交付结果', '', f"- 最终选择：`{selected}`；目标状态：`{m['target_status']}`。",
                  f"- 剪后发丝：[{Path(c['after_hair']).name}](candidates/{selected}/after.hair)。",
                  f"- 方案和指标：[plan.json](candidates/{selected}/plan.json)、[metrics.json](candidates/{selected}/metrics.json)。",
                  f"- 发根最大位移：{m.get('max_root_displacement_mm')} mm。",
                  f"- 受保护数量：{m.get('protected_strands')}；不可达数量：{m.get('unreachable_strands')}。"]
        if result.get('preview'):
            lines += ['', '上排原始长发，下排选定结果；左到右为正面、侧面、背面。', '',
                      '![剪前剪后](preview/comparison.png)']
    if result.get('error'):
        lines += ['', '失败原因：' + result['error']]
    if result.get('preview_error'):
        lines += ['', '预览生成失败：' + result['preview_error']]
    lines += ['', '## 能说明什么', '',
              '本次验证了模拟策略能够通过现有接口完成真实剪发、读取反馈、调整和选定结果。',
              '首个保守候选是特意设计的对照，不能把它解释成真实模型的错误，也不能据此评价模型能力。',
              '未验证自然语言解析、模型端点或模型自主规划。剪发为静态几何，不包含剪刀、提拉或物理回弹。', '']
    return '\n'.join(lines)


def run_simulation(scenario_path, out_dir, *, preview=False, n_preview=6000, core=None):
    source = resolve_path(scenario_path)
    scenario, target = _scenario(source)
    out = resolve_path(out_dir)
    if out.exists():
        raise FileExistsError('simulation output must be a new directory')
    # Keep the existing tools in their explicitly offline rules mode. A distinct
    # driver label separates this staged workflow from the one-shot rule baseline.
    session = AgentSession(mode='rules', asset_config=resolve_path(scenario['asset_config']),
                           target_path=resolve_path(scenario['target']), request=scenario['request'],
                           out_dir=out, preview=False, core=core)
    session.state.update(execution_driver='scripted_agent_simulation', model_calls=0,
                         planning_source='assistant_authored_simulation',
                         note='预先写好的模拟决策；工具结果来自真实运行，不是实际模型响应。')
    save_json(out / 'workflow_plan.json', scenario)
    (out / 'workflow.md').write_text(_workflow(scenario, target), encoding='utf-8')
    result = {'schema_version': '1.0', 'mode': 'scripted_agent_simulation',
              'planning_source': 'assistant_authored_simulation', 'status': 'running',
              'model_calls': 0, 'api_called': False, 'selected_candidate': None,
              'after_hair': None, 'steps': [], 'candidates': {},
              'started_at': datetime.now(timezone.utc).isoformat(),
              'scenario_sha256': sha256_file(source),
              'driver_sha256': sha256_file(Path(__file__)),
              'agent_sha256': sha256_file(resolve_path('scripts/haircut_agent.py')),
              'tool_sha256': sha256_file(resolve_path('scripts/haircut_tool.py'))}
    started = time.perf_counter()

    def event(kind, **data):
        record = {'event': kind, **data}
        result['steps'].append(record)
        with (out / 'simulation_trace.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')

    def call(name, args, reason):
        event('planned_action', tool=name, arguments=args, explanation=reason)
        observed = session.execute_tool(name, args)
        event('observed_tool_result', tool=name, result=observed)
        if not observed['ok']:
            raise RuntimeError(f"{name}: {observed['error']}")
        return observed

    try:
        session.initialize()
        call('inspect_asset', {}, '先检查真实原始资产、坐标和可用操作。')
        for index, candidate in enumerate(scenario['candidates'], 1):
            generated = call('apply_cut', candidate['parameters'], candidate['reason'])
            candidate_id = generated['candidate_id']
            session.state['candidates'][candidate_id]['label'] = candidate['label']
            checked = call('evaluate_cut', {'candidate_id': candidate_id}, '按同一份冻结目标独立检查这份候选。')
            metrics = checked['metrics']
            print(f"SIMULATED_CANDIDATE {candidate_id} {metrics.get('target_status')}", flush=True)
            if metrics.get('constraints_passed') is not True:
                event('decision', explanation=f'{candidate_id} 几何约束未通过，立即停止，不能用改目标或降低保护长度解决。')
                raise RuntimeError('geometry constraint failure; stopping for diagnosis')
            status = metrics.get('target_status')
            if status == 'fail':
                event('decision', explanation=f'{candidate_id} 几何约束通过，但固定目标未达成；保留检查记录，下一候选从原始头发重做。')
                continue
            if status not in {'pass', 'partial'}:
                raise ValueError('evaluator returned an unknown target_status')
            event('decision', explanation=(f'{candidate_id} 达到固定目标，准备重新检查并选定。' if status == 'pass'
                  else f"{candidate_id} 仅部分达成：受保护 {metrics.get('protected_strands')}、不可达 {metrics.get('unreachable_strands')}，按 partial 选定并如实说明。"))
            call('finalize', {'candidate_id': candidate_id}, '重新验证真实文件和固定目标，合格后选定。')
            result.update(status='completed' if session.state['target_status'] == 'pass' else 'partial',
                          selected_candidate=candidate_id, after_hair=session.state['candidates'][candidate_id]['after_hair'])
            break
        if result['selected_candidate'] is None:
            raise RuntimeError('all planned candidates failed the fixed target; no result selected')
        if preview:
            try:
                if __package__:
                    from .haircut_preview import render_comparison
                else:
                    from haircut_preview import render_comparison
                cfg = read_json(scenario['asset_config'])
                result['preview'] = render_comparison(resolve_path(cfg['hair_path']), result['after_hair'],
                                                       resolve_path(cfg['bust_path']), out / 'preview',
                                                       n_strands=n_preview, seed=7)
            except Exception as exc:
                result['preview_error'] = f'{type(exc).__name__}: {exc}'
    except (Exception, KeyboardInterrupt) as exc:
        result['status'] = 'failed'
        result['error'] = f'{type(exc).__name__}: {exc}'
        event('execution_failed', error=result['error'])
    finally:
        result['candidates'] = copy.deepcopy(session.state['candidates'])
        result['elapsed_seconds'] = time.perf_counter() - started
        result['finished_at'] = datetime.now(timezone.utc).isoformat()
        session.state.update(status=result['status'], finished_at=result['finished_at'])
        if result.get('error'):
            session.state['error'] = result['error']
        session.checkpoint()
        save_json(out / 'summary.json', result)
        (out / 'report.md').write_text(_report(result, scenario), encoding='utf-8')
    return result


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--scenario', default='examples/simulated_agent_front_long.json')
    ap.add_argument('--out', required=True)
    ap.add_argument('--preview', action='store_true')
    ap.add_argument('--preview-strands', type=int, default=6000)
    args = ap.parse_args(argv)
    try:
        result = run_simulation(args.scenario, args.out, preview=args.preview, n_preview=args.preview_strands)
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({'status': 'failed', 'model_calls': 0, 'api_called': False, 'error': str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({k: result.get(k) for k in ('status', 'mode', 'model_calls', 'api_called', 'selected_candidate', 'after_hair', 'error')}, ensure_ascii=False, indent=2))
    return 1 if result['status'] == 'failed' else 0


if __name__ == '__main__':
    raise SystemExit(main())
