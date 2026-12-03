"""Plan with Claude Code as the agent harness: `claude -p` driving a planning session's tools over MCP.

    python -m hair_ops.agent.claude_code --asset-config assets/me_big_wavy1/asset.json --target runs/agent/salon_target.npz \\
        --out runs/agent/haiku_design_1 --model haiku --mode design --max-plan-steps 1

Modes:
  design  no solver: the model writes every operation itself and checks it with the forward model
  solver  the model orchestrates hair_ops.planner.fit_plan (propose_plan) and edits its proposals

Claude Code runs headless with its built-in tools switched off and only this session's MCP server allowed, so the
model can act only through PlanningSession.call. The tool server can be started through a wrapper
(--server-prefix "srun --jobid=... --overlap -N1 -n1 -c4") to compute on another node. Writes, under --out:
transcript.jsonl (Claude Code's event stream), session/ (the session's trace, candidates and final plan) and run.json
(model, turns, cost, tool calls, final metrics).
"""
from __future__ import annotations

import argparse
import collections
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

from .. import io
from .prompts import DESIGN_INSTRUCTIONS, JUDGE_NOTE, RESTYLE_INSTRUCTIONS, SYSTEM_INSTRUCTIONS

MODES = {"design": (["inspect_asset", "inspect_target", "edit_plan", "evaluate_plan", "finalize"], DESIGN_INSTRUCTIONS),
         "solver": (["inspect_asset", "inspect_target", "propose_plan", "edit_plan", "evaluate_plan", "finalize"], SYSTEM_INSTRUCTIONS),
         "restyle": (["inspect", "suggest_cut", "preview_cut", "add_cut", "suggest_perm", "set_perm", "set_styling", "add_trim",
                      "undo", "evaluate", "finalize"], RESTYLE_INSTRUCTIONS),
         # the agent's own judgement: no rod suggestions, pictures of the predicted result
         "restyle_judge": (["inspect", "suggest_cut", "preview_cut", "add_cut", "set_perm", "set_styling", "add_trim",
                            "undo", "evaluate", "render", "finalize"], RESTYLE_INSTRUCTIONS + JUDGE_NOTE)}
SERVER = "hair"


def task_prompt(request, max_steps, mode="design"):
    if mode.startswith("restyle"):
        return f"任务：{request or '把现在的发型剪烫成目标发型。'}\n先 inspect，最后必须调用 finalize 定稿。"
    return (f"任务：{request or '把这顶头发剪成目标发型。'}\n方案最多 {max_steps} 步。先 inspect_asset 和 inspect_target，"
            f"最后必须调用 finalize 定稿。")


def summarise(transcript):
    """Turns, tool uses, cost and the final answer from Claude Code's stream-json output."""
    messages, calls, texts, result = 0, collections.Counter(), [], {}
    lines = transcript.read_text(encoding="utf-8").splitlines() if transcript.exists() else []
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "assistant":
            messages += 1
            for item in event.get("message", {}).get("content", []):
                if item.get("type") == "tool_use":
                    calls[item.get("name", "").removeprefix(f"mcp__{SERVER}__")] += 1
                elif item.get("type") == "text" and item.get("text", "").strip():
                    texts.append(item["text"].strip())
        elif event.get("type") == "result":
            result = event
    return {"assistant_messages": messages, "tool_uses": dict(calls), "num_turns": result.get("num_turns"),
            "is_error": result.get("is_error"), "final_text": result.get("result") or (texts[-1] if texts else ""),
            "cost_usd": result.get("total_cost_usd"), "api_seconds": (result.get("duration_api_ms") or 0) / 1000,
            "models": list((result.get("modelUsage") or {}).keys()), "usage": result.get("modelUsage")}


def run(args):
    out = Path(args.out).resolve()
    if out.exists():
        raise FileExistsError(f"preserving existing output directory: {out}")
    workspace = out / "workspace"                   # an empty working directory: no project files or CLAUDE.md
    workspace.mkdir(parents=True)
    root = Path(args.root).resolve()
    names, instructions = MODES[args.mode]
    label = f"claude-code:{args.model}"
    server = [*shlex.split(args.server_prefix), sys.executable, "-m", "hair_ops.agent.mcp_server", "--out", str(out / "session"),
              "--root", str(root), "--request", args.request, "--tools", ",".join(names), "--client-label", label]
    if args.mode.startswith("restyle"):
        server += ["--env", "restyle", "--prepared", str(Path(args.prepared).resolve()), "--trim-cap-mm", str(args.trim_cap_mm)]
        if args.max_tool_calls:
            server += ["--max-tool-calls", str(args.max_tool_calls)]
    else:
        server += ["--asset-config", str((root / args.asset_config).resolve()), "--target", str(Path(args.target).resolve()),
                   "--sample-strands", str(args.sample_strands), "--max-plan-steps", str(args.max_plan_steps),
                   "--max-candidates", str(args.max_candidates), "--max-tool-calls", str(args.max_tool_calls or 40)]
    # Asset root may be a separate data directory. Import the tools from their
    # actual installation while keeping --root pointed at the selected data.
    code_root = str(Path(__file__).resolve().parents[2])
    python_path = os.pathsep.join(filter(None, (code_root, os.environ.get("PYTHONPATH", ""))))
    io.save_json(out / "mcp.json", {"mcpServers": {SERVER: {"type": "stdio", "command": server[0], "args": server[1:],
                                                             "env": {"OPENBLAS_NUM_THREADS": "1", "PYTHONPATH": python_path}}}})
    command = [args.claude, "-p", task_prompt(args.request, args.max_plan_steps, args.mode), "--model", args.model, "--tools", "",
               "--mcp-config", str(out / "mcp.json"), "--strict-mcp-config", "--allowedTools", f"mcp__{SERVER}",
               "--append-system-prompt", instructions, "--output-format", "stream-json", "--verbose", "--no-session-persistence"]
    if args.max_budget_usd:
        command += ["--max-budget-usd", str(args.max_budget_usd)]
    # a standalone headless session at the model's default effort, not a child of a surrounding Claude Code session
    environment = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_EFFORT", "CLAUDE_CODE_CHILD_SESSION")}
    environment.setdefault("MCP_TOOL_TIMEOUT", "900000")         # finalize evaluates every strand: a few minutes
    io.save_json(out / "command.json", {"argv": command, "cwd": str(workspace)})
    began, exit_code = time.time(), None
    with (out / "transcript.jsonl").open("w") as stream, (out / "claude_stderr.log").open("w") as errors:
        try:
            exit_code = subprocess.run(command, cwd=workspace, stdin=subprocess.DEVNULL, stdout=stream, stderr=errors,
                                       env=environment, timeout=args.timeout).returncode
        except subprocess.TimeoutExpired:
            exit_code = "timeout"
    report_path = out / "session" / "session.json"
    session = io.read_json(report_path) if report_path.exists() else None
    record = {"model_alias": args.model, "mode": args.mode, "tools": names, "max_plan_steps": args.max_plan_steps,
              "request": args.request, "exit_code": exit_code, "wall_seconds": round(time.time() - began, 1),
              **summarise(out / "transcript.jsonl"), "session": session}
    io.save_json(out / "run.json", record)
    return record


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m hair_ops.agent.claude_code", description="用 Claude Code（claude -p）作为 Agent 的操作环境")
    p.add_argument("--asset-config", help="design / solver")
    p.add_argument("--target", help="design / solver：长度图 .npz、结果目录、.hair 或方案 .json")
    p.add_argument("--prepared", help="restyle：hair_ops.agent.restyle_env prepare 的输出目录")
    p.add_argument("--trim-cap-mm", type=float, default=0., help="restyle：干剪每根合计最多剪掉多少，0（默认）为不限")
    p.add_argument("--out", required=True, help="本次运行的目录（不能已存在）")
    p.add_argument("--root", default=".")
    p.add_argument("--model", default="haiku", help="Claude Code 的模型名或别名")
    p.add_argument("--mode", choices=sorted(MODES), default="design")
    p.add_argument("--request", default="")
    p.add_argument("--max-plan-steps", type=int, default=12)
    p.add_argument("--max-candidates", type=int, default=12)
    p.add_argument("--max-tool-calls", type=int, default=0, help="默认：design / solver 40，restyle 90")
    p.add_argument("--sample-strands", type=int, default=4000)
    p.add_argument("--server-prefix", default="", help="启动工具服务的前缀命令，例如 srun ...")
    p.add_argument("--claude", default="claude")
    p.add_argument("--timeout", type=float, default=1800.)
    p.add_argument("--max-budget-usd", type=float, default=0.)
    args = p.parse_args(argv)
    if args.mode.startswith("restyle") and not args.prepared:
        p.error("restyle 需要 --prepared")
    if not args.mode.startswith("restyle") and not (args.asset_config and args.target):
        p.error("design / solver 需要 --asset-config 和 --target")
    record = run(args)
    session = record["session"] or {}
    print(json.dumps({k: record[k] for k in ("model_alias", "models", "mode", "exit_code", "num_turns", "tool_uses", "cost_usd", "wall_seconds")}
                     | {"status": session.get("status"), "final_candidate": session.get("final_candidate"), "final": session.get("final"),
                        "final_metrics": {k: round(v, 4) for k, v in (session.get("final_metrics") or {}).items() if isinstance(v, float)}},
                     ensure_ascii=False, indent=1))
    return 0 if session.get("status") == "finalized" else 1


if __name__ == "__main__":
    raise SystemExit(main())
