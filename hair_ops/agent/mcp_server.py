"""A planning session's tools over MCP (stdio), so that an agent harness such as Claude Code can plan with them.

    python -m hair_ops.agent.mcp_server --asset-config assets/x/asset.json --target target.npz --out runs/agent/s1 \\
        [--tools inspect_asset,inspect_target,edit_plan,evaluate_plan,finalize] [--max-plan-steps 1]
    python -m hair_ops.agent.mcp_server --env restyle --prepared runs/agent/restyle_prep --out runs/agent/r1

`--env length` (default) serves a PlanningSession (cuts to a length map); `--env restyle` a RestyleSession (cuts, perm,
styling and dry trims towards a target hairstyle, see hair_ops.agent.restyle_env).

The transport is newline-delimited JSON-RPC 2.0 on stdin/stdout; only the methods a tool client needs are served
(initialize, ping, tools/list, tools/call). Every call still goes through PlanningSession.call, so budgets,
validation, acceptance rules and the trace are the same as for the scripted policy. The asset loads in the
background while the client starts up; the first tool call waits for it.
"""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import sys
import threading

from .session import Limits, PlanningSession, SessionError
from .tools import TOOLS

PROTOCOL = "2025-06-18"


def parser():
    p = argparse.ArgumentParser(prog="python -m hair_ops.agent.mcp_server", description="剪发规划工具的 MCP 服务（stdio）")
    p.add_argument("--env", choices=["length", "restyle"], default="length")
    p.add_argument("--asset-config", help="length")
    p.add_argument("--target", help="length")
    p.add_argument("--prepared", help="restyle：hair_ops.agent.restyle_env prepare 的输出目录")
    p.add_argument("--eval-strands", type=int, default=40000, help="restyle：快速评估用的发丝数")
    p.add_argument("--trim-cap-mm", type=float, default=0., help="restyle：干剪每根合计最多剪掉多少，0（默认）为不限")
    p.add_argument("--out", required=True, help="会话目录（不能已存在）")
    p.add_argument("--root", default=".")
    p.add_argument("--request", default="")
    p.add_argument("--tools", default="", help="逗号分隔的工具名；默认全部")
    p.add_argument("--sample-strands", type=int, default=4000)
    p.add_argument("--max-plan-steps", type=int, default=Limits.max_plan_steps)
    p.add_argument("--max-candidates", type=int, default=Limits.max_candidates)
    p.add_argument("--max-tool-calls", type=int, help="默认：length 40，restyle 90")
    p.add_argument("--client-label", default="", help="记进会话报告的调用方，例如 claude-code:haiku")
    return p


def registry(env):
    if env == "restyle":
        from .restyle_env import TOOLS as RESTYLE_TOOLS
        return RESTYLE_TOOLS
    return TOOLS


class Server:
    def __init__(self, args, names):
        self.names, self.holder, self.tools = names, {}, registry(args.env)

        def open_session():
            if args.env == "restyle":
                from .restyle_env import RestyleLimits, RestyleSession
                return RestyleSession(args.prepared, args.out, request=args.request, eval_strands=args.eval_strands,
                                      trim_cap_mm=args.trim_cap_mm, tools=names,
                                      limits=RestyleLimits(max_tool_calls=args.max_tool_calls or RestyleLimits.max_tool_calls))
            limits = Limits(max_tool_calls=args.max_tool_calls or Limits.max_tool_calls, max_candidates=args.max_candidates, max_plan_steps=args.max_plan_steps)
            return PlanningSession(args.asset_config, args.target, args.out, root=args.root, request=args.request,
                                   sample_strands=args.sample_strands, limits=limits)

        def load():
            try:
                self.holder["session"] = open_session()
                if args.client_label:                               # model turns happen in the client; only its name is known here
                    self.holder["session"].model_name = args.client_label
            except Exception as exc:                                    # reported on the first tool call
                self.holder["error"] = f"{type(exc).__name__}: {exc}"
        self.loader = threading.Thread(target=load, daemon=True)
        self.loader.start()

    @property
    def session(self):
        self.loader.join()
        return self.holder.get("session")

    def call(self, name, arguments):
        if self.session is None:
            return {"ok": False, "error_type": "setup", "error": self.holder.get("error", "session failed to start")}
        if name not in self.names:
            return {"ok": False, "error_type": "ValueError", "error": f"未知工具 {name}；可用：{', '.join(self.names)}"}
        try:
            return self.session.call(name, arguments)
        except SessionError as exc:
            return {"ok": False, "error_type": "limit", "error": str(exc)}

    def handle(self, message):
        """The response to one JSON-RPC message, or None for a notification."""
        method, ident, params = message.get("method"), message.get("id"), message.get("params") or {}
        if ident is None:
            return None
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", PROTOCOL), "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "hair_ops", "version": "1.0"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [{"name": n, "description": self.tools[n][0]["description"], "inputSchema": self.tools[n][0]["input_schema"]}
                                for n in self.names]}
        elif method == "tools/call":
            payload = dict(self.call(params.get("name"), params.get("arguments") or {}))
            image = payload.pop("image", None)                  # a picture travels as an image, not as a path
            content = [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, allow_nan=False)}]
            if image and Path(image).is_file():
                content.append({"type": "image", "data": base64.b64encode(Path(image).read_bytes()).decode(), "mimeType": "image/jpeg"})
            result = {"content": content, "isError": not payload.get("ok", False)}
        else:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    def close(self):
        session = self.holder.get("session") if not self.loader.is_alive() else None
        if session is not None and session.status == "running":
            session.abort("客户端断开，没有定稿")


def serve(args, stdin, stdout):
    tools = registry(args.env)
    names = [n for n in args.tools.split(",") if n] or list(tools)
    unknown = sorted(set(names) - set(tools))
    if unknown:
        raise ValueError(f"unknown tools: {', '.join(unknown)}")
    server = Server(args, names)
    try:
        for line in stdin:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
            else:
                response = server.handle(message)
            if response is not None:
                stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                stdout.flush()
    finally:
        server.close()
    return server


def main(argv=None):
    args = parser().parse_args(argv)
    protocol = sys.stdout
    sys.stdout = sys.stderr                     # nothing but protocol messages may reach the real stdout
    serve(args, sys.stdin, protocol)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
