"""python -m hair_ops.agent run|tools"""
from __future__ import annotations

import argparse
import json
import sys

from .policy import ReplayPolicy, ScriptedPolicy, run_session
from .prompts import SYSTEM_INSTRUCTIONS
from .session import Limits, PlanningSession
from .tools import TOOLS


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.agent", description="D 剪发规划 Agent 的操作环境")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="运行一次规划会话")
    run.add_argument("--asset-config", required=True)
    run.add_argument("--target", required=True, help="长度图 .npz、结果目录、.hair，或一份方案 .json（自己出题）")
    run.add_argument("--out", required=True, help="会话目录（不能已存在）")
    run.add_argument("--root", default=".")
    run.add_argument("--request", default="", help="用户的文字需求，原样交给策略")
    run.add_argument("--policy", choices=["scripted", "replay"], default="scripted")
    run.add_argument("--trace", help="replay：要回放的 trace.jsonl")
    run.add_argument("--sample-strands", type=int, default=4000)
    run.add_argument("--verify-full", action="store_true", help="scripted：定稿前在完整资产上核对")
    sub.add_parser("tools", help="打印工具定义和系统提示词，供接入模型时使用")
    args = parser.parse_args(argv)
    try:
        if args.command == "tools":
            print(json.dumps({"instructions": SYSTEM_INSTRUCTIONS, "tools": [spec for spec, _ in TOOLS.values()]}, ensure_ascii=False, indent=2))
            return 0
        if args.policy == "replay" and not args.trace:
            raise ValueError("replay 需要 --trace")
        policy = ReplayPolicy(args.trace) if args.policy == "replay" else ScriptedPolicy(verify_full=args.verify_full)
        session = PlanningSession(args.asset_config, args.target, args.out, root=args.root, request=args.request,
                                  sample_strands=args.sample_strands, limits=Limits())
        report = run_session(session, policy)
        print(json.dumps({**report, "session": str(session.out)}, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if report["status"] == "finalized" else 1
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
