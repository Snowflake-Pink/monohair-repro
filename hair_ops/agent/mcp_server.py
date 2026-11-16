"""A planning session's tools over MCP (stdio), so that an agent harness such as Claude Code can plan with them.

    python -m hair_ops.agent.mcp_server --asset-config assets/x/asset.json --target target.npz --out runs/agent/s1 \\
        [--tools inspect_asset,inspect_target,edit_plan,evaluate_plan,finalize] [--max-plan-steps 1]

The transport is newline-delimited JSON-RPC 2.0 on stdin/stdout; only the methods a tool client needs are served
(initialize, ping, tools/list, tools/call). Every call still goes through PlanningSession.call, so budgets,
validation, acceptance rules and the trace are the same as for the scripted policy. The asset loads in the
background while the client starts up; the first tool call waits for it.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading

from .session import Limits, PlanningSession, SessionError
from .tools import TOOLS

PROTOCOL = "2025-06-18"


def parser():
    p = argparse.ArgumentParser(prog="python -m hair_ops.agent.mcp_server", description="剪发规划工具的 MCP 服务（stdio）")
    p.add_argument("--asset-config", required=True)
    p.add_argument("--target", required=True)
    p.add_argument("--out", required=True, help="会话目录（不能已存在）")
    p.add_argument("--root", default=".")
    p.add_argument("--request", default="")
    p.add_argument("--tools", default="", help="逗号分隔的工具名；默认全部")
    p.add_argument("--sample-strands", type=int, default=4000)
    p.add_argument("--max-plan-steps", type=int, default=Limits.max_plan_steps)
    p.add_argument("--max-candidates", type=int, default=Limits.max_candidates)
    p.add_argument("--max-tool-calls", type=int, default=Limits.max_tool_calls)
    p.add_argument("--client-label", default="", help="记进会话报告的调用方，例如 claude-code:haiku")
    return p


class Server:
    def __init__(self, args, names):
        self.names, self.holder = names, {}
        limits = Limits(max_tool_calls=args.max_tool_calls, max_candidates=args.max_candidates, max_plan_steps=args.max_plan_steps)

        def load():
            try:
                self.holder["session"] = PlanningSession(args.asset_config, args.target, args.out, root=args.root,
                                                         request=args.request, sample_strands=args.sample_strands, limits=limits)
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
            result = {"tools": [{"name": n, "description": TOOLS[n][0]["description"], "inputSchema": TOOLS[n][0]["input_schema"]}
                                for n in self.names]}
        elif method == "tools/call":
            payload = self.call(params.get("name"), params.get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, allow_nan=False)}],
                      "isError": not payload.get("ok", False)}
        else:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    def close(self):
        session = self.holder.get("session") if not self.loader.is_alive() else None
        if session is not None and session.status == "running":
            session.abort("客户端断开，没有定稿")


def serve(args, stdin, stdout):
    names = [n for n in args.tools.split(",") if n] or list(TOOLS)
    unknown = sorted(set(names) - set(TOOLS))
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
