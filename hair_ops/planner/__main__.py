"""python -m hair_ops.planner fit|bench"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .. import io
from ..model import load_asset
from . import bench
from .fit import Options, fit_plan
from .sample import from_state
from .sheet import operation_sheet
from .target import load_target


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.planner", description="D 自动规划：从目标长度图拟合剪发步骤")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("fit", "为一个目标发型规划剪发步骤"), ("bench", "自己出题：随机方案 → 目标 → 还原")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--asset-config", required=True)
        p.add_argument("--root", default=".", help="资产配置中路径的基准目录")
        p.add_argument("--out", required=True)
        p.add_argument("--sample-strands", type=int, default=4000)
        p.add_argument("--max-steps", type=int, default=8)
        p.add_argument("--margin-mm", type=float, default=0.)
        p.add_argument("--over-weight", type=float, default=25.)
    fit = sub.choices["fit"]
    fit.add_argument("--target", required=True, help="长度图 .npz、结果目录、.hair，或一份方案 .json（自己出题）")
    fit.add_argument("--sheet", help="另存一份中文操作单 .md")
    run = sub.choices["bench"]
    run.add_argument("--cases", type=int, default=12)
    run.add_argument("--steps", default="1,2,3", help="每题真值方案的步数，循环使用")
    run.add_argument("--free-sections", action="store_true", help="真值分区不取自标准分区")
    run.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        out = Path(args.out)
        if out.exists():
            raise FileExistsError(f"preserving existing file: {out}")
        state = load_asset(args.asset_config, args.root)
        options = Options(max_steps=args.max_steps, margin_mm=args.margin_mm, over_weight=args.over_weight)
        if args.command == "fit":
            target = load_target(args.target, state)
            sample = from_state(state, max_strands=args.sample_strands)
            proposal = fit_plan(sample, target.on(sample), options)
            io.save_json(out, proposal.plan)
            if args.sheet:
                Path(args.sheet).write_text(operation_sheet(proposal.plan, proposal.steps, proposal.metrics), encoding="utf-8")
            result = {"plan": str(out.resolve()), "operations": len(proposal.plan["operations"]), "sampled_strands": sample.count,
                      "infeasible_strands": proposal.infeasible_strands, "elapsed_seconds": proposal.elapsed_seconds,
                      "metrics": proposal.metrics, "curve": proposal.curve}
        else:
            sample = from_state(state, max_strands=args.sample_strands)
            def progress(row):
                print(json.dumps({k: row[k] for k in ("case", "truth_operations", "found_operations", "mean_abs_mm", "too_short_fraction", "seconds")}), flush=True)
            report = bench.run(sample, cases=args.cases, steps=tuple(int(s) for s in args.steps.split(",")), free_sections=args.free_sections,
                               options=options, seed=args.seed, progress=progress)
            io.save_json(out, report)
            result = {"report": str(out.resolve()), **report["summary"]}
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
