"""Who decides the next tool call: a fixed script, a recorded trace, or a language model.

Every policy drives the same `PlanningSession.call`, so a model run can be
compared with the scripted baseline on identical problems.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Protocol

from .prompts import SYSTEM_INSTRUCTIONS
from .session import SessionError


class ScriptedPolicy:
    """No model. Solver proposal, then a few targeted refinements of the worst area: the reference loop."""
    name = "scripted"

    def __init__(self, *, refine_rounds=2, verify_full=False):
        self.refine_rounds, self.verify_full = refine_rounds, verify_full

    def run(self, session):
        session.call("inspect_asset")
        session.call("inspect_target")
        proposed = session.call("propose_plan")
        if not proposed["ok"]:
            raise SessionError(proposed["error"])
        best = session.call("evaluate_plan", {"candidate": proposed["candidate"]})
        for _ in range(self.refine_rounds):
            if best["target_status"] == "pass" or not best["worst"]:
                break
            cell = best["worst"][0]
            refined = session.call("propose_plan", {"base_candidate": best["candidate"], "max_steps": 2,
                                                    "focus": {"regions": [cell["region"]], "root_height_mm": cell["root_height_mm"]}})
            if not refined["ok"]:
                break
            checked = session.call("evaluate_plan", {"candidate": refined["candidate"]})
            if not checked["constraints_passed"] or checked["metrics"]["mean_abs_mm"] >= best["metrics"]["mean_abs_mm"]:
                break
            best = checked
        if not best["constraints_passed"]:
            raise SessionError("没有满足“剪得过短”上限的候选：" + "；".join(best["reasons"]))
        if self.verify_full:
            session.call("verify_full", {"candidate": best["candidate"]})
        m = best["metrics"]
        done = session.call("finalize", {"candidate": best["candidate"], "summary":
            f"脚本策略：求解器拟合 {best['operations']} 步，抽样平均误差 {m['mean_abs_mm']:.2f} mm，"
            f"偏长 {m['too_long_fraction']:.1%}，过短 {m['too_short_fraction']:.1%}。仅为静态几何结果，未做物理仿真。"})
        if not done["ok"]:
            raise SessionError(done["error"])


class ReplayPolicy:
    """Re-issue the tool calls of a recorded trace: demos without a model, and regression checks."""
    name = "replay"

    def __init__(self, trace_path):
        events = [json.loads(line) for line in Path(trace_path).read_text(encoding="utf-8").splitlines() if line.strip()]
        self.calls = [(e["name"], e["arguments"]) for e in events if e["event"] == "tool_call"]

    def run(self, session):
        for name, arguments in self.calls:
            session.call(name, arguments)
            if session.finalized:
                return
        raise SessionError("回放的轨迹没有定稿")


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class AssistantTurn:
    """One model reply. `raw` is whatever the provider needs passed back verbatim on the next request."""
    text: str = ""
    tool_calls: list = field(default_factory=list)
    raw: Any = None


class ModelAdapter(Protocol):
    """The single seam to a model provider.

    `messages` is the neutral history built by ModelPolicy:
      {"role": "user", "content": str}
      {"role": "assistant", "content": str, "tool_calls": [{"id", "name", "arguments"}], "raw": Any}
      {"role": "tool", "tool_call_id": str, "name": str, "content": str}      # JSON text of the tool result
    `tools` is `PlanningSession.tool_specs()`: [{"name", "description", "input_schema"}].
    An adapter converts both to its API's format, sends one request, and returns an AssistantTurn.
    It must read its credential from the environment and must not fall back to another policy on failure.
    """
    name: str

    def complete(self, *, instructions: str, messages: list, tools: list) -> AssistantTurn: ...


class ModelPolicy:
    """Tool-calling loop for a language model behind a ModelAdapter."""

    def __init__(self, adapter, *, max_rounds=24, instructions=SYSTEM_INSTRUCTIONS):
        self.adapter, self.max_rounds, self.instructions = adapter, max_rounds, instructions
        self.name = f"model:{adapter.name}"

    def run(self, session):
        messages = [{"role": "user", "content": json.dumps(session.brief(), ensure_ascii=False)}]
        for _ in range(self.max_rounds):
            turn = self.adapter.complete(instructions=self.instructions, messages=messages, tools=session.tool_specs())
            calls = [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in turn.tool_calls]
            session.record_model_turn(self.adapter.name, turn.text, calls)
            messages.append({"role": "assistant", "content": turn.text, "tool_calls": calls, "raw": turn.raw})
            if not calls:
                raise SessionError("模型没有定稿就结束了回复")
            for call in turn.tool_calls:
                result = session.call(call.name, call.arguments) if not session.finalized else \
                    {"ok": False, "error_type": "finalized", "error": "方案已经定稿"}
                messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                                 "content": json.dumps(result, ensure_ascii=False, allow_nan=False)})
            if session.finalized:
                return
        raise SessionError(f"达到 {self.max_rounds} 轮上限，模型仍未定稿")


def run_session(session, policy):
    """Drive a session to its end and return the report; a failed run is recorded as aborted, not raised."""
    session.trace("policy", name=policy.name)
    try:
        policy.run(session)
    except SessionError as exc:
        session.abort(exc)
    if session.status == "running":
        session.abort("策略结束时没有定稿")
    return session.report()
