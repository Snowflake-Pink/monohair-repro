from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from . import io


def main(argv=None):
    parser = argparse.ArgumentParser(description="C 剪烫操作模型：连续操作、静止形状与文件交接")
    sub = parser.add_subparsers(dest="command", required=True)
    apply = sub.add_parser("apply", help="执行完整资产上的连续操作")
    apply.add_argument("--asset-config", required=True)
    apply.add_argument("--plan", required=True)
    apply.add_argument("--out", required=True)
    apply.add_argument("--root", default=".", help="资产配置中路径的基准目录")
    apply.add_argument("--preview-strands", type=int, default=2500)
    apply.add_argument("--render", action="store_true", help="额外生成 PNG 对比图，需要 matplotlib")
    verify = sub.add_parser("verify", help="独立核验输出文件和原始材料坐标")
    verify.add_argument("bundle")
    verify.add_argument("--asset-config")
    verify.add_argument("--root", default=".")
    fit = sub.add_parser("calibrate", help="从 CSV 拟合定型和洗后衰减")
    fit.add_argument("csv")
    fit.add_argument("--out", required=True)
    fit.add_argument("--data-source", choices=["experiment", "synthetic", "unverified"], default="unverified")
    template = sub.add_parser("calibration-template")
    template.add_argument("out")
    render = sub.add_parser("render")
    render.add_argument("bundle")
    serve = sub.add_parser("serve", help="本机交互操作工作台")
    serve.add_argument("--root", default=".")
    serve.add_argument("--port", type=int, default=8770)
    serve.add_argument("--open", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "apply":
            from .pipeline import apply_plan
            def progress(value): print(json.dumps(value, ensure_ascii=False), flush=True)
            result = apply_plan(args.asset_config, args.plan, args.out, root=args.root, preview_strands=args.preview_strands, progress=progress)
            if args.render:
                from .preview import render_summary
                result["summary_image"] = str(render_summary(args.out))
            result = {key: result[key] for key in ("status", "total_strands", "output_points", "changed_length_strands", "elapsed_seconds")}
            result["bundle"] = str(Path(args.out).resolve())
        elif args.command == "verify":
            from .pipeline import verify_bundle
            result = verify_bundle(args.bundle, asset_config=args.asset_config, root=args.root)
            if not result["passed"]:
                print(json.dumps(result, ensure_ascii=False, indent=2)); return 1
        elif args.command == "calibrate":
            from .calibration import fit_csv
            out = Path(args.out)
            if out.exists(): raise FileExistsError(f"preserving existing file: {out}")
            result = fit_csv(args.csv, data_source=args.data_source); io.save_json(out, result)
        elif args.command == "calibration-template":
            from .calibration import write_template
            write_template(args.out); result = {"template": args.out}
        elif args.command == "render":
            from .preview import render_summary
            result = {"image": str(render_summary(args.bundle))}
        else:
            from .server import serve
            serve(Path(args.root), args.port, args.open); return 0
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
