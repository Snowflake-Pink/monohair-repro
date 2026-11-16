"""The tools a planning policy may call, as provider-neutral specs plus handlers.

A spec is `{"name", "description", "input_schema"}` with a plain JSON Schema;
every model API's tool format can be built from those three fields. Handlers
return compact JSON-able dicts: summaries and tables, never raw arrays.
Candidates are referred to by ID, so no tool takes a file path.
"""
from __future__ import annotations

import copy

import numpy as np

from .. import io
from ..model import REGIONS
from ..pipeline import apply_plan, verify_bundle
from ..plan import validate_plan
from ..planner import metrics
from ..planner.families import FAMILIES
from ..planner.fit import Options, fit_plan
from ..planner.forward import keep_lengths
from ..planner.sections import describe
from ..planner.sheet import operation_sheet, step_text

TOOLS = {}

FOCUS = {"type": "object", "description": "限定新步骤必须覆盖的区域",
         "properties": {"regions": {"type": "array", "items": {"enum": ["all", "front", "back", "left", "right"]}, "minItems": 1},
                        "root_height_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                        "azimuth_deg": {"type": "array", "items": {"type": "number", "minimum": -360, "maximum": 360}, "minItems": 2, "maxItems": 2}},
         "additionalProperties": False}
CANDIDATE = {"type": "string", "pattern": "^c[0-9]{2}$", "description": "候选方案编号，如 c01"}


def tool(name, description, properties=None, required=()):
    def register(handler):
        TOOLS[name] = ({"name": name, "description": description,
                        "input_schema": {"type": "object", "properties": properties or {}, "required": list(required),
                                         "additionalProperties": False}}, handler)
        return handler
    return register


def _brief(m):
    keys = ("mean_abs_mm", "p95_abs_mm", "within_tol_fraction", "too_long_fraction", "too_long_mean_mm",
            "too_short_fraction", "too_short_max_mm", "removal_done_fraction")
    return {key: round(m[key], 4) for key in keys}


def _steps(plan, records):
    rows = []
    for operation, record in zip(plan["operations"], records):
        name, how = step_text(operation)
        rows.append({"id": operation["id"], "technique": name, "section": describe(operation.get("selection", {})), "how": how,
                     "changed_strands": record["changed_strands"], "mean_removed_mm": round(record["mean_removed_mm"], 1),
                     "operation": operation})
    return rows


def _summary(session, candidate):
    return {"candidate": candidate.id, "operations": len(candidate.plan["operations"]), "steps": candidate.steps,
            "metrics": _brief(candidate.metrics), **session.judge(candidate.metrics)}


def _records(session, plan):
    keep, records = keep_lengths(session.sample, plan["operations"], detail=True)
    for record in records:
        record.pop("changed")
    return keep, records


@tool("inspect_asset", "查看这顶头发：数量、长度、坐标约定，以及可用的剪发手法和它们的参数。")
def inspect_asset(session, args):
    s = session.sample
    length = s.length * 1000
    return {"asset_id": s.asset_id, "total_strands": s.total_strands, "sampled_strands": s.count,
            "units": "长度 mm，角度 °", "coordinate_system": "+X 右，+Y 后，+Z 上；原点在头模底部中心",
            "nose_height_mm": round(s.nose_z * 1000, 1),
            "root_height_mm": [round(float(s.root_height.min()) * 1000, 1), round(float(s.root_height.max()) * 1000, 1)],
            "length_mm": {"mean": round(float(length.mean()), 1), "median": round(float(np.median(length)), 1),
                          "p95": round(float(np.percentile(length, 95)), 1), "max": round(float(length.max()), 1)},
            "regions": {name: {"strands": int((s.labels == i).sum()), "mean_length_mm": round(float(length[s.labels == i].mean()), 1)}
                        for i, name in enumerate(REGIONS) if (s.labels == i).any()},
            "techniques": [{"family": f.name, "name": f.label, "what": f.hint, "example_operation": f.example} for f in FAMILIES.values()],
            "selection": "每一步可加 selection 限定分区：regions（front/back/left/right）、root_height_mm [低, 高]、azimuth_deg [起, 止)，取交集",
            "rules": "剪发只会剪短；每根发丝的最终长度是选中它的各步保留长度的最小值，与步骤顺序无关（打薄除外）。"
                     "剪得过短无法复原，宁长勿短。",
            "limits": {"max_candidates": session.limits.max_candidates, "max_plan_steps": session.limits.max_plan_steps,
                       "max_tool_calls": session.limits.max_tool_calls, "max_full_verifications": session.limits.max_full_verifications}}


@tool("inspect_target", "查看目标发型：哪些区域要剪、剪多少。按 4 个区域 × 3 个发根高度带给出原始长度和目标长度。")
def inspect_target(session, args):
    s, goal = session.sample, session.goal
    uncut = metrics.compare(s.length, goal, s.length, tol_mm=session.tol_mm)
    return {"needs_cut_fraction": round(uncut["needs_cut_fraction"], 4), "mean_removal_mm": round(uncut["too_long_mean_mm"], 1),
            "infeasible_strands": session.infeasible, "infeasible_note": "目标比现有头发长的发丝无法实现，已按现有长度处理",
            "grid": [{k: (round(v, 1) if isinstance(v, float) else v) for k, v in row.items() if k not in ("kept_mm", "too_short_mean_mm")}
                     for row in metrics.grid(s, s.length, goal)],
            "grid_note": "band 0 是发根最低的一带（发际线附近），band 2 最高（头顶）；too_long_mean_mm 是还需要剪掉的平均长度"}


@tool("propose_plan", "让求解器拟合一份方案，生成一个新候选。给出 base_candidate 时，在它的基础上继续追加步骤（可用 focus 限定区域）。",
      {"max_steps": {"type": "integer", "minimum": 1, "maximum": 12, "description": "本次最多新增几步，默认 8"},
       "margin_mm": {"type": "number", "minimum": 0, "maximum": 50, "description": "每根额外多留的长度，默认 0"},
       "over_weight": {"type": "number", "minimum": 1, "maximum": 200, "description": "剪得过短相对于留得过长的惩罚倍数，默认 25；越大越保守"},
       "families": {"type": "array", "items": {"enum": list(FAMILIES)}, "minItems": 1, "uniqueItems": True, "description": "只用这些手法"},
       "base_candidate": CANDIDATE, "focus": FOCUS})
def propose_plan(session, args):
    base = session.candidate(args["base_candidate"]).plan["operations"] if "base_candidate" in args else []
    room = session.limits.max_plan_steps - len(base)
    if room < 1:
        raise ValueError(f"基础方案已有 {len(base)} 步，达到上限")
    options = Options(max_steps=min(args.get("max_steps", 8), room), margin_mm=args.get("margin_mm", 0.),
                      over_weight=args.get("over_weight", 25.), tol_mm=session.tol_mm,
                      families=tuple(args.get("families", Options().families)))
    proposal = fit_plan(session.sample, session.goal, options, base_operations=base, focus=args.get("focus"))
    if not proposal.plan["operations"]:
        raise ValueError("目标不需要任何修剪，没有可生成的方案")
    if len(proposal.plan["operations"]) == len(base):
        raise ValueError("求解器没有找到值得追加的步骤；可以放宽 focus、增大 max_steps，或直接编辑方案")
    keep, records = _records(session, proposal.plan)
    candidate = session.add_candidate(proposal.plan, _steps(proposal.plan, records), keep,
                                      {"tool": "propose_plan", "arguments": args}, curve=proposal.curve)
    return {**_summary(session, candidate), "solver_seconds": round(proposal.elapsed_seconds, 1),
            "curve": [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in point.items()} for point in proposal.curve]}


EDIT = {"type": "object", "properties": {
    "action": {"enum": ["set", "remove", "add"]},
    "step": {"type": "string", "description": "要修改或删除的步骤编号（set / remove）"},
    "changes": {"type": "object", "description": "set：要覆盖的字段，如 {\"height_below_nose_mm\": 90}；值为 null 表示删除该字段"},
    "operation": {"type": "object", "description": "add：一步完整的操作，字段同方案 JSON（type、参数、selection）；id 可省略"}},
    "required": ["action"], "additionalProperties": False}


@tool("edit_plan", "手动写方案，生成新候选：在一个候选的基础上改某一步的参数（set）、删除一步（remove）、追加一步（add）；"
      "不给 base_candidate 时从空方案开始（只能 add）。",
      {"base_candidate": CANDIDATE, "edits": {"type": "array", "items": EDIT, "minItems": 1, "maxItems": 16}},
      required=("edits",))
def edit_plan(session, args):
    if "base_candidate" in args:
        plan = copy.deepcopy(session.candidate(args["base_candidate"]).plan)
    else:
        plan = {"schema_version": "1.0", "asset_id": session.sample.asset_id, "units": "mm",
                "coordinate_system": "blender_z_up_centered_v1", "operations": []}
    operations = plan["operations"]
    def find(step):
        for index, operation in enumerate(operations):
            if operation["id"] == step:
                return index
        raise ValueError(f"方案里没有步骤 {step}")
    for edit in args["edits"]:
        if edit["action"] == "add":
            operation = dict(edit.get("operation") or {})
            taken = {op["id"] for op in operations}
            operation.setdefault("id", next(f"e{k:02d}" for k in range(1, 99) if f"e{k:02d}" not in taken))
            operations.append(operation)
        elif edit["action"] == "remove":
            del operations[find(edit.get("step"))]
        else:
            target = operations[find(edit.get("step"))]
            for key, value in (edit.get("changes") or {}).items():
                if key == "id":
                    raise ValueError("步骤编号不能修改")
                if value is None:
                    target.pop(key, None)
                else:
                    target[key] = value
    if not operations:
        raise ValueError("方案至少要有一步")
    validate_plan(plan)
    keep, records = _records(session, plan)
    candidate = session.add_candidate(plan, _steps(plan, records), keep, {"tool": "edit_plan", "arguments": args})
    return _summary(session, candidate)


@tool("evaluate_plan", "详细检查一个候选：总体误差、各区域误差、区域 × 高度带的长度对比、误差最大的位置、每一步的作用。定稿前必须先检查。",
      {"candidate": CANDIDATE}, required=("candidate",))
def evaluate_plan(session, args):
    candidate = session.candidate(args["candidate"])
    s = session.sample
    rows = [{k: (round(v, 1) if isinstance(v, float) else v) for k, v in row.items()} for row in metrics.grid(s, candidate.keep, session.goal)]
    worst = sorted(rows, key=lambda r: -(r["too_long_mean_mm"] + 5 * r["too_short_mean_mm"]))[:3]
    candidate.evaluated = True
    return {**_summary(session, candidate),
            "by_region": {name: _brief(m) for name, m in metrics.by_region(s, candidate.keep, session.goal, tol_mm=session.tol_mm).items() if m["strands"]},
            "grid": rows, "worst": [r for r in worst if r["too_long_mean_mm"] + r["too_short_mean_mm"] > .1],
            "metrics_note": "too_long 是还偏长（可以再剪），too_short 是已经剪过头（不可逆）；误差为保留长度减目标长度"}


@tool("verify_full", "用真实算子在完整资产（全部发丝）上执行候选方案并做文件校验。耗时较长，次数有限，建议只对准备定稿的候选使用。",
      {"candidate": CANDIDATE}, required=("candidate",))
def verify_full(session, args):
    from .session import SessionError
    candidate = session.candidate(args["candidate"])
    if candidate.full is None:
        if session.full_verifications >= session.limits.max_full_verifications:
            raise SessionError(f"完整校验次数已用完（上限 {session.limits.max_full_verifications}）")
        session.full_verifications += 1
        bundle = session.out / "candidates" / candidate.id / "bundle"
        manifest = apply_plan(session.asset_config, candidate.plan, bundle, root=session.root)
        check = verify_bundle(bundle, asset_config=session.asset_config, root=session.root)
        with np.load(bundle / "length_map.npz") as data:
            keep, original = data["keep_lengths_m"], data["original_lengths_m"]
        ids = session.target.strand_ids
        goal = np.minimum(session.target.keep_length_m, original[ids])
        full = metrics.compare(keep[ids], goal, original[ids], tol_mm=session.tol_mm)
        candidate.full = {"bundle": str(bundle.relative_to(session.out)), "files_verified": bool(check["passed"]),
                          "metrics_full": full, "compared_strands": int(len(ids)),
                          "forward_model_max_diff_mm": float(np.abs(keep[session.sample.ids] - candidate.keep).max() * 1000),
                          "elapsed_seconds": round(float(manifest["elapsed_seconds"]), 1)}
    full = candidate.full
    return {"candidate": candidate.id, "bundle": full["bundle"], "files_verified": full["files_verified"],
            "compared_strands": full["compared_strands"], "metrics_full": _brief(full["metrics_full"]),
            "forward_model_max_diff_mm": round(full["forward_model_max_diff_mm"], 6), **session.judge(full["metrics_full"]),
            "elapsed_seconds": full["elapsed_seconds"]}


@tool("finalize", "选定最终方案并结束。只能选已经 evaluate_plan 检查过、且没有超过“剪得过短”上限的候选；未完全达到目标要如实说明。",
      {"candidate": CANDIDATE, "summary": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "用中文简要说明结果和局限"}},
      required=("candidate", "summary"))
def finalize(session, args):
    candidate = session.candidate(args["candidate"])
    if not candidate.evaluated:
        raise ValueError("先用 evaluate_plan 检查这个候选")
    verdict = session.judge(candidate.metrics)
    if candidate.full:
        full = session.judge(candidate.full["metrics_full"])
        verdict = {"constraints_passed": verdict["constraints_passed"] and full["constraints_passed"],
                   "target_status": "pass" if verdict["target_status"] == full["target_status"] == "pass" else "partial",
                   "reasons": verdict["reasons"] + [f"完整资产：{r}" for r in full["reasons"]]}
        if not candidate.full["files_verified"]:
            raise ValueError("完整校验的文件检查没有通过，不能定稿")
    if not verdict["constraints_passed"]:
        raise ValueError("这个候选剪得过短的发丝超过上限，不能定稿：" + "；".join(verdict["reasons"]))
    final = session.out / "final"
    final.mkdir()
    io.save_json(final / "plan.json", candidate.plan)
    sheet = operation_sheet(candidate.plan, candidate.steps, candidate.metrics)
    (final / "operation_sheet.md").write_text(sheet, encoding="utf-8")
    session.final, session.status = candidate.id, "finalized"
    io.save_json(final / "report.json", {**session.report(), **verdict, "summary": args["summary"],
                                         "full_verification": candidate.full,
                                         "scope": "静态几何剪发；没有重力、碰撞和回弹的物理仿真"})
    session.trace("finalize", candidate=candidate.id, summary=args["summary"], **verdict)
    return {"status": "finalized", "final_candidate": candidate.id, **verdict,
            "files": {"plan": "final/plan.json", "operation_sheet": "final/operation_sheet.md", "report": "final/report.json"}}
