"""The environment an agent plans a haircut in.

A session fixes one asset and one target, exposes a small set of whitelisted
tools, enforces budgets and acceptance rules, and writes every call to a
trace. Policies (a script, a replay, a language model) only ever act through
`PlanningSession.call`, so their runs are comparable and replayable.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from jsonschema import Draft202012Validator
import numpy as np

from .. import io
from ..model import load_asset
from ..planner import metrics
from ..planner.sample import from_state, valid_ids
from ..planner.target import LengthTarget, load_target


class SessionError(RuntimeError):
    """The run cannot continue: budget exhausted, or the policy stopped without finalizing."""


@dataclass
class Limits:
    max_tool_calls: int = 40
    max_candidates: int = 12
    max_full_verifications: int = 2
    max_plan_steps: int = 12
    too_short_fraction: float = .02     # constraint: share of strands cut more than tol below the target
    too_long_fraction: float = .05      # goal: share of strands left more than tol above the target


@dataclass
class Candidate:
    id: str
    plan: dict
    origin: dict
    metrics: dict
    steps: list
    keep: np.ndarray
    evaluated: bool = False
    full: dict | None = None
    extra: dict = field(default_factory=dict)


def _now():
    return datetime.now(timezone.utc).isoformat()


class PlanningSession:
    def __init__(self, asset_config, target, out_dir, *, root=".", request="", sample_strands=4000, limits=None,
                 tol_mm=2., seed=7, state=None):
        self.root = Path(root).resolve()
        config = Path(asset_config)
        self.asset_config = config if config.is_absolute() else self.root / config
        self.out = Path(out_dir).resolve()
        if self.out.exists():
            raise FileExistsError(f"preserving existing output directory: {self.out}")
        self.request, self.limits, self.tol_mm = request, limits or Limits(), tol_mm
        state = state or load_asset(self.asset_config, self.root)
        self.target = target if isinstance(target, LengthTarget) else load_target(target, state)
        covered = np.intersect1d(valid_ids(state), self.target.strand_ids)
        if not len(covered):
            raise ValueError("target covers no usable strand of the asset")
        if len(covered) > sample_strands:
            covered = np.sort(np.random.default_rng(seed).choice(covered, sample_strands, replace=False))
        self.sample = from_state(state, covered)
        self.goal = np.minimum(self.target.on(self.sample), self.sample.length)
        self.infeasible = int(np.count_nonzero(self.target.on(self.sample) > self.sample.length + 1e-6))
        self.candidates, self.final = {}, None
        self.status, self.abort_reason = "running", None
        self.tool_calls = self.full_verifications = self.model_calls = 0
        self.model_name = None
        self._sequence, self._began = 0, time.perf_counter()
        (self.out / "candidates").mkdir(parents=True)
        self.trace("session_start", asset_id=self.sample.asset_id, asset_config=str(self.asset_config), request=request,
                   target=self.target.source, total_strands=self.sample.total_strands, sampled_strands=self.sample.count,
                   infeasible_strands=self.infeasible, limits=asdict(self.limits), tol_mm=tol_mm)
        self.checkpoint()

    # ---- bookkeeping -------------------------------------------------------------------------------------
    @property
    def finalized(self):
        return self.status == "finalized"

    def trace(self, event, **data):
        self._sequence += 1
        record = {"seq": self._sequence, "time": _now(), "event": event, **data}
        with (self.out / "trace.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")

    def report(self):
        final = self.candidates.get(self.final)
        return {"schema_version": "1.0", "status": self.status, "abort_reason": self.abort_reason,
                "asset_id": self.sample.asset_id, "request": self.request, "target": self.target.source,
                "sampled_strands": self.sample.count, "total_strands": self.sample.total_strands,
                "tool_calls": self.tool_calls, "candidates": list(self.candidates), "full_verifications": self.full_verifications,
                "model_calls": self.model_calls, "api_called": self.model_calls > 0, "model": self.model_name,
                "final_candidate": self.final, "final_metrics": final.metrics if final else None,
                "final_metrics_full": final.full["metrics_full"] if final and final.full else None,
                "target_status": self.judge(final.metrics)["target_status"] if final else None,
                "elapsed_seconds": time.perf_counter() - self._began, "limits": asdict(self.limits)}

    def checkpoint(self):
        io.save_json(self.out / "session.json", self.report())

    def abort(self, reason):
        if self.status == "running":
            self.status, self.abort_reason = "aborted", str(reason)
            self.trace("abort", reason=str(reason))
            self.checkpoint()

    def brief(self):
        """What a model is told before its first turn."""
        return {"request": self.request or "把这顶头发剪成目标发型。", "asset_id": self.sample.asset_id,
                "note": "目标发型是固定的逐根保留长度，不可修改；先 inspect_asset 和 inspect_target。"}

    def record_model_turn(self, model, text, tool_calls):
        self.model_calls += 1
        self.model_name = model
        self.trace("model_turn", model=model, text=text, tool_calls=tool_calls)

    # ---- acceptance --------------------------------------------------------------------------------------
    def judge(self, m):
        reasons = []
        if m["too_short_fraction"] > self.limits.too_short_fraction:
            reasons.append(f"剪得过短的发丝占 {m['too_short_fraction']:.1%}，超过上限 {self.limits.too_short_fraction:.0%}")
        constraints = not reasons
        if m["too_long_fraction"] > self.limits.too_long_fraction:
            reasons.append(f"仍然偏长的发丝占 {m['too_long_fraction']:.1%}，超过目标 {self.limits.too_long_fraction:.0%}")
        return {"constraints_passed": constraints, "target_status": "pass" if not reasons else "partial", "reasons": reasons}

    # ---- candidates --------------------------------------------------------------------------------------
    def add_candidate(self, plan, steps, keep, origin, **extra):
        if len(self.candidates) >= self.limits.max_candidates:
            raise SessionError(f"已达到候选方案上限 {self.limits.max_candidates}")
        if len(plan["operations"]) > self.limits.max_plan_steps:
            raise ValueError(f"方案有 {len(plan['operations'])} 步，超过上限 {self.limits.max_plan_steps}")
        name = f"c{len(self.candidates) + 1:02d}"
        candidate = Candidate(name, plan, origin, metrics.compare(keep, self.goal, self.sample.length, tol_mm=self.tol_mm),
                              steps, keep, extra=extra)
        self.candidates[name] = candidate
        directory = self.out / "candidates" / name
        directory.mkdir()
        io.save_json(directory / "plan.json", plan)
        io.save_json(directory / "metrics.json", {"origin": origin, "metrics": candidate.metrics, "steps": steps, **self.judge(candidate.metrics)})
        return candidate

    def candidate(self, name):
        if name not in self.candidates:
            raise ValueError(f"没有候选方案 {name}；现有：{', '.join(self.candidates) or '无'}")
        return self.candidates[name]

    # ---- the only way a policy acts ------------------------------------------------------------------------
    def tool_specs(self):
        from .tools import TOOLS
        return [spec for spec, _ in TOOLS.values()]

    def call(self, name, arguments=None):
        """Run one tool. Mistakes a policy can make come back as `{"ok": false, ...}`, never as exceptions."""
        from .tools import TOOLS
        arguments = {} if arguments is None else arguments
        if self.status != "running":
            raise SessionError(f"session is {self.status}")
        if self.tool_calls >= self.limits.max_tool_calls:
            self.abort(f"工具调用达到上限 {self.limits.max_tool_calls}")
            raise SessionError(self.abort_reason)
        self.tool_calls += 1
        self.trace("tool_call", name=name, arguments=arguments)
        began = time.perf_counter()
        try:
            if name not in TOOLS:
                raise ValueError(f"未知工具 {name}；可用：{', '.join(TOOLS)}")
            spec, handler = TOOLS[name]
            errors = sorted(Draft202012Validator(spec["input_schema"]).iter_errors(arguments), key=lambda e: str(list(e.path)))
            if errors:
                raise ValueError(f"参数 {'/'.join(map(str, errors[0].path)) or '/'}: {errors[0].message}")
            result = {"ok": True, **handler(self, arguments)}
        except SessionError as exc:
            result = {"ok": False, "error_type": "limit", "error": str(exc)}
        except (ValueError, KeyError, TypeError, OSError) as exc:
            result = {"ok": False, "error_type": type(exc).__name__, "error": str(exc)}
        self.trace("tool_result", name=name, seconds=time.perf_counter() - began, result=result)
        self.checkpoint()
        return result
