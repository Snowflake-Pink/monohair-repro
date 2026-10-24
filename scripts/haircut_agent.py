"""Run the deterministic haircut baseline or a real Astra tool-calling session.

The rules mode never calls a model. The Astra mode requires OPENAI_API_KEY and
never silently falls back to rules. Both modes call the same geometry tools.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
from typing import Any


PARAMETERS = {
    "cut_below_nose_mm": (0.0, 300.0),
    "cut_slope": (-1.0, 1.0),
    "min_keep_length_mm": (1.0, 200.0),
}
MAX_CANDIDATES = 5
MAX_ROUNDS = 24
SYSTEM_INSTRUCTIONS = """你是本项目的几何剪发 Agent。调用工具完成真实的剪发与检查。
原始要求仅提供上下文；给定的结构化 target 是已确认且不可修改的目标，冲突时明确说明以 target 为准。
先 inspect_asset，再 apply_cut，再 evaluate_cut，最后 finalize。最多尝试 5 个候选。
每个候选都从原始头发重新剪，不能在上个候选上继续剪，不能修改目标或绕过保护约束。
只允许调用提供的 4 个工具，不执行代码、命令或任意文件操作。所有长度参数单位为 mm。
支持 bob_plane 平面齐剪和 bob_soft 软化发尾；模板由固定 target 决定，不能切换。
剪线以头模鼻尖高度为参考，cut_slope 是工作坐标中沿前后轴的升高斜率；0 为水平基准线。
bob_soft 在基准线附近形成有限的发尾长度差；softness_mm 和 seed 已由 target 固定，工具自动注入，不能更改。
操作区域 region 由固定 target 指定（省略时为 all）；工具自动注入，只能修改该区域内的发丝，不能扩大或切换区域。
工具返回的数值是唯一验收依据；失败时读取错误再改正，不能编造文件、指标、图片或成功结论。
finalize 只能选择已经 evaluate_cut 且 constraints_passed=true 的候选。
target_status=partial 表示仅部分达成，必须如实报告 protected_strands 和 unreachable_strands，不能声称 pass。
若候选目标未达成，可参考指标调整参数；不要为了变成 pass 而改 target。
工具已经提供确定性总结，完成后简要用中文说明结果与局限。该几何 demo 不包含物理仿真。
"""


def _tool(name: str, description: str, properties: dict) -> dict:
    return {
        "type": "function", "name": name, "description": description,
        "strict": True,
        "parameters": {
            "type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False,
        },
    }


def tool_schemas() -> list[dict]:
    numeric = {
        key: {"type": "number", "minimum": bounds[0], "maximum": bounds[1]}
        for key, bounds in PARAMETERS.items()
    }
    candidate = {"candidate_id": {"type": "string", "pattern": "^c0[1-5]$"}}
    return [
        _tool("inspect_asset", "检查固定原始发丝、头模和坐标说明。", {}),
        _tool("apply_cut", "从原始头发生成一个独立候选，最多 5 个。按固定 target 选择区域及平面齐剪或软化发尾；区域、软化强度与种子由工具固定。", numeric),
        _tool("evaluate_cut", "按固定目标和几何约束检查指定候选。", candidate),
        _tool("finalize", "选定已检查、几何约束通过的候选；partial 必须如实报告。", candidate),
    ]


def _read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON 顶层必须是对象：{path}")
    return value


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return f"[INVALID_NONFINITE:{value}]"
    return value


def _validate_parameters(params: dict, minimum: float = 1.0) -> dict:
    if not isinstance(params, dict) or set(params) != set(PARAMETERS):
        raise ValueError(f"剪发参数必须恰好包含 {', '.join(PARAMETERS)}")
    result = {}
    for name, (lower, upper) in PARAMETERS.items():
        value = params[name]
        if isinstance(value, bool) or not isinstance(value, (float, int)):
            raise ValueError(f"{name} 必须是数字")
        if not math.isfinite(value) or not lower <= value <= upper:
            raise ValueError(f"{name} 必须在 {lower} 到 {upper} 之间")
        result[name] = float(value)
    if result["min_keep_length_mm"] < minimum:
        raise ValueError(f"min_keep_length_mm 不能低于固定目标的保护长度 {minimum} mm")
    return result


def _target_parameters(target: dict) -> dict:
    from haircut_tool import validate_target
    return validate_target(target)


class AgentSession:
    def __init__(self, *, mode: str, asset_config: Path, target_path: Path,
                 request: str, out_dir: Path, model: str = "gpt-6-astra",
                 max_rounds: int = 8, preview: bool = False, core: Any = None):
        if mode not in {"rules", "astra"}:
            raise ValueError("mode 必须是 rules 或 astra")
        if not 1 <= max_rounds <= MAX_ROUNDS:
            raise ValueError(f"max_rounds 必须在 1 到 {MAX_ROUNDS} 之间")
        self.mode, self.model = mode, model
        self.asset_config = Path(asset_config).resolve()
        self.target_source = Path(target_path).resolve()
        self.out_dir = Path(out_dir).resolve()
        # A fresh directory keeps previous results and their provenance intact.
        self.out_dir.mkdir(parents=True, exist_ok=False)
        self.target_path = self.out_dir / "target.json"
        self.request, self.max_rounds, self.preview = request, max_rounds, preview
        self.core = core
        self.target: dict = {}
        self.parameters: dict = {}
        self.inspected = False
        self.secret = ""
        self.state = {
            "schema_version": "1.0", "mode": mode, "model": model if mode == "astra" else None,
            "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
            "asset_config": str(self.asset_config), "target_source": str(self.target_source),
            "target_path": str(self.target_path), "request_policy": "structured_target_is_authoritative",
            "api_called": False, "rounds": 0, "candidate_limit": MAX_CANDIDATES,
            "candidates": {}, "selected_candidate": None,
            "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            "note": "规则模式只执行结构化目标，不从自然语言猜参数。发生冲突时以 target.json 为准。",
        }
        (self.out_dir / "request.txt").write_text(request + "\n", encoding="utf-8")
        (self.out_dir / "agent_trace.jsonl").touch()
        self.checkpoint()

    def _redact(self, text: str) -> str:
        if self.secret:
            text = text.replace(self.secret, "[REDACTED_API_KEY]")
        return re.sub(r"sk-[A-Za-z0-9_-]{12,}", "[REDACTED_API_KEY]", text)

    def _write_json(self, path: Path, value: Any) -> None:
        payload = json.dumps(_jsonable(value), ensure_ascii=False, indent=2, allow_nan=False)
        path.write_text(self._redact(payload) + "\n", encoding="utf-8")

    def trace(self, event: str, **data: Any) -> None:
        record = {"time": datetime.now(timezone.utc).isoformat(), "event": event, **data}
        payload = json.dumps(_jsonable(record), ensure_ascii=False, allow_nan=False)
        with (self.out_dir / "agent_trace.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(self._redact(payload) + "\n")

    def checkpoint(self) -> None:
        self._write_json(self.out_dir / "session.json", self.state)

    def initialize(self) -> None:
        if self.core is None:
            import haircut_tool
            self.core = haircut_tool
        self.target = _read_json(self.target_source)
        self.parameters = _target_parameters(self.target)
        self._write_json(self.target_path, self.target)
        self.target_bytes = self.target_path.read_bytes()
        self.state["target_sha256"] = hashlib.sha256(self.target_bytes).hexdigest()
        self.trace("session_started", mode=self.mode, target=self.target,
                   note=self.state["note"])
        self.checkpoint()

    def _verify_target(self) -> None:
        if self.target_path.read_bytes() != self.target_bytes:
            raise RuntimeError("固定目标文件发生改变，停止检查")

    def _candidate(self, args: dict) -> dict:
        if set(args) != {"candidate_id"} or not isinstance(args["candidate_id"], str):
            raise ValueError("参数必须仅包含 candidate_id 字符串")
        candidate = self.state["candidates"].get(args["candidate_id"])
        if candidate is None or candidate.get("status") == "failed":
            raise ValueError("候选不存在或生成失败")
        return candidate

    def _plan(self, params: dict) -> dict:
        operation = {"op": "cut_plane", **params,
                     "region": self.target.get("region", "all")}
        if self.target["template"] == "bob_soft":
            operation.update(op="cut_soft", softness_mm=self.parameters["softness_mm"],
                             seed=self.parameters["seed"])
        return {
            "schema_version": "1.0", "asset_id": self.target["asset_id"],
            "source_target": str(self.target_path),
            "operations": [operation],
        }

    def execute_tool(self, name: str, args: dict) -> dict:
        """Validate and dispatch a whitelisted call; errors become tool results."""
        try:
            if not isinstance(args, dict):
                raise ValueError("工具参数必须是 JSON 对象")
            if name not in {tool["name"] for tool in tool_schemas()}:
                raise ValueError(f"工具不在白名单中：{name}")
            if self.state["selected_candidate"] is not None:
                raise ValueError("已经 finalize，本会话不再接受其他工具调用")
            if name == "inspect_asset":
                if args:
                    raise ValueError("inspect_asset 不接收参数")
                value = self.core.inspect_asset(self.asset_config)
                self.inspected = True
                self.state["inspection"] = value
                result = {"ok": True, "asset": value}
            elif name == "apply_cut":
                if not self.inspected:
                    raise ValueError("请先调用 inspect_asset")
                params = _validate_parameters(args, self.parameters["min_keep_length_mm"])
                candidates = self.state["candidates"]
                if len(candidates) >= MAX_CANDIDATES:
                    raise ValueError(f"最多生成 {MAX_CANDIDATES} 个候选")
                candidate_id = f"c{len(candidates) + 1:02d}"
                candidate_dir = self.out_dir / "candidates" / candidate_id
                candidate = {"candidate_id": candidate_id, "status": "building", "parameters": params}
                candidates[candidate_id] = candidate
                self.checkpoint()
                try:
                    generated = self.core.apply_plan(self.asset_config, self._plan(params), candidate_dir)
                    candidate.update(_jsonable(generated))
                    candidate["status"] = "generated"
                except Exception as exc:
                    candidate["status"] = "failed"
                    candidate["error"] = str(exc)
                    raise
                result = {"ok": True, **candidate}
            elif name == "evaluate_cut":
                candidate = self._candidate(args)
                candidate['status'] = 'evaluating'
                candidate.pop('metrics', None)
                try:
                    self._verify_target()
                    metrics = self.core.evaluate_run(self.asset_config, candidate["run_dir"], self.target_path)
                    if not isinstance(metrics, dict):
                        raise ValueError("evaluate_run 必须返回 metrics 对象")
                except Exception:
                    candidate['status'] = 'evaluation_failed'
                    raise
                candidate["metrics"] = metrics
                candidate["status"] = "evaluated"
                result = {"ok": True, "candidate_id": args["candidate_id"], "metrics": metrics}
            else:
                candidate = self._candidate(args)
                self._verify_target()
                if candidate["status"] != "evaluated":
                    raise ValueError("候选尚未 evaluate_cut，不允许 finalize")
                # Files may have changed since evaluate_cut. Recompute against
                # the immutable target; the core verifies source/output hashes.
                candidate["status"] = "evaluating"
                candidate.pop("metrics", None)
                try:
                    metrics = self.core.evaluate_run(self.asset_config, candidate["run_dir"], self.target_path)
                except Exception:
                    candidate["status"] = "evaluation_failed"
                    raise
                candidate["metrics"] = metrics
                candidate["status"] = "evaluated"
                if metrics.get("constraints_passed") is not True:
                    raise ValueError("候选几何保护约束未通过，不允许 finalize")
                if metrics.get("target_status") not in {"pass", "partial", "fail"}:
                    raise ValueError("检查结果缺少合法的 target_status")
                if metrics["target_status"] == "fail":
                    raise ValueError("目标检查失败，不允许 finalize；可尝试其他候选或报告失败")
                self.state["selected_candidate"] = args["candidate_id"]
                self.state["target_status"] = metrics["target_status"]
                result = {"ok": True, "candidate_id": args["candidate_id"],
                          "target_status": metrics["target_status"], "metrics": metrics,
                          "after_hair": candidate["after_hair"]}
        except Exception as exc:
            result = {"ok": False, "error_type": type(exc).__name__, "error": str(exc)}
        self.trace("tool_result", name=name, arguments=args, result=result)
        self.checkpoint()
        return result

    def run_rules(self) -> None:
        params = {name: self.parameters[name] for name in PARAMETERS}
        for name, args in [("inspect_asset", {}), ("apply_cut", params),
                           ("evaluate_cut", {"candidate_id": "c01"}),
                           ("finalize", {"candidate_id": "c01"})]:
            result = self.execute_tool(name, args)
            if not result["ok"]:
                raise RuntimeError(f"{name}: {result['error']}")

    def run_astra(self, client: Any = None) -> None:
        if client is None:
            # Only this environment variable is used as a credential. Do not read
            # Codex login files, browser sessions, or other accounts' credentials.
            self.secret = os.environ.get("OPENAI_API_KEY", "").strip()
            if not self.secret:
                raise RuntimeError("未设置 OPENAI_API_KEY，未调用 Astra API。请设置自己的 API key 后重试；不会降级成规则模式。")
            from openai import OpenAI
            client = OpenAI(api_key=self.secret, base_url="https://api.openai.com/v1",
                            timeout=90.0, max_retries=1)
        conversation = [{"role": "user", "content": json.dumps({
            "request": self.request, "fixed_target": self.target,
            "request_policy": "结构化目标已确认；如与文字要求冲突，以此 target 为准。",
        }, ensure_ascii=False)}]
        seen_calls: set[str] = set()
        for round_no in range(1, self.max_rounds + 1):
            self.state["rounds"] = round_no
            self.state["api_called"] = True
            self.checkpoint()
            response = client.responses.create(
                model=self.model, instructions=SYSTEM_INSTRUCTIONS,
                input=copy.deepcopy(conversation), tools=tool_schemas(),
                parallel_tool_calls=False, max_output_tokens=8192,
                store=False, include=["reasoning.encrypted_content"],
            )
            output = [_jsonable(item) for item in response.output]
            usage = _jsonable(getattr(response, "usage", None)) or {}
            for key in self.state["usage"]:
                self.state["usage"][key] += usage.get(key, 0) or 0
            self.trace("model_response", round=round_no, response_id=getattr(response, "id", None),
                       status=getattr(response, "status", None), output=output, usage=usage)
            # Keep ALL response items, including reasoning / encrypted_content,
            # before adding matching function_call_output items to the next turn.
            conversation.extend(output)
            calls = [item for item in output if item.get("type") == "function_call"]
            if len(calls) > 8:
                raise RuntimeError("单轮工具调用数超过限制 8")
            if not calls:
                raise RuntimeError("Astra 未 finalize 就结束回复，未认定剪发成功")
            for call in calls:
                call_id = call.get("call_id")
                if not isinstance(call_id, str) or not call_id:
                    raise RuntimeError("Astra 返回的工具调用缺少 call_id")
                try:
                    if call_id in seen_calls:
                        raise ValueError("重复 call_id，不重复执行工具")
                    seen_calls.add(call_id)
                    arguments = json.loads(call.get("arguments", ""))
                    result = self.execute_tool(call.get("name", ""), arguments)
                except (ValueError, TypeError) as exc:
                    result = {"ok": False, "error_type": type(exc).__name__, "error": str(exc)}
                    self.trace("tool_argument_error", call_id=call_id, name=call.get("name"), result=result)
                conversation.append({"type": "function_call_output", "call_id": call_id,
                                     "output": json.dumps(result, ensure_ascii=False, allow_nan=False)})
                self.trace("function_call_output", call_id=call_id, result=result)
            self.checkpoint()
            if self.state["selected_candidate"] is not None:
                return
        raise RuntimeError(f"已达到 {self.max_rounds} 轮上限，Astra 尚未选定合格候选")

    def render_preview(self) -> None:
        from haircut_preview import render_comparison
        config = _read_json(self.asset_config)
        def resolve_path(name: str) -> Path:
            value = Path(config[name])
            return value if value.is_absolute() else (Path(__file__).resolve().parents[1] / value).resolve()
        candidate = self.state["candidates"][self.state["selected_candidate"]]
        self.state["preview"] = render_comparison(
            resolve_path("hair_path"), candidate["after_hair"], resolve_path("bust_path"),
            self.out_dir / "preview", n_strands=6000, seed=7,
        )

    def write_instructions(self) -> None:
        selected = self.state["selected_candidate"]
        lines = ["# 本次剪发结果", "", f"- 运行模式：`{self.mode}`。",
                 f"- 会话状态：`{self.state['status']}`。",
                 "- 以本目录 `target.json` 为固定目标；原始文字要求保存在 `request.txt`。",
                 "- 文字要求与结构化目标冲突时，以结构化目标为准；规则模式不解析自然语言。"]
        region = self.target.get("region", "all")
        region_label = {"all": "全头", "front": "前区", "back": "后区",
                        "left": "左区", "right": "右区"}.get(region, region)
        lines += [f"- 固定操作区域：{region_label}（`{region}`）。"]
        if region != "all":
            lines += ["- 仅剪该区域内的发丝；按原始发束在固定参考高度附近的位置确定分区，区域外发丝保持原始几何。"]
        if self.mode == "rules":
            lines += ["- 本次为确定性规则基线，没有调用 Astra，不能作为 Astra 实验记录。"]
        else:
            lines += [f"- 选择的 API 模型：`{self.model}`；实际发起 API 请求：{self.state['api_called']}。"]
        if selected:
            candidate = self.state["candidates"][selected]
            params, metrics = candidate["parameters"], candidate["metrics"]
            label = {"pass": "目标通过", "partial": "目标仅部分达成", "fail": "目标未达成"}
            lines += ["", f"选定候选：`{selected}`；{label[metrics['target_status']]}。",
                      "", f"剪线：鼻尖下方 {params['cut_below_nose_mm']:g} mm；斜率 {params['cut_slope']:g}；"
                      f"保护长度 {params['min_keep_length_mm']:g} mm。",
                      "", f"- 剪后发丝：`{candidate['after_hair']}`",
                      f"- 方案：`{candidate['plan_path']}`",
                      f"- 指标：`{Path(candidate['run_dir']) / 'metrics.json'}`",
                      f"- 几何约束通过：{metrics['constraints_passed']}",
                      f"- 可达集合目标覆盖率：{metrics.get('target_coverage', '未提供')}",
                      f"- 受保护发丝：{metrics.get('protected_strands', '未提供')}；"
                      f"不可达发丝：{metrics.get('unreachable_strands', '未提供')}。"]
            if self.target.get("template") == "bob_soft":
                lines += [f"- 发尾模式：软化发尾；固定强度 {self.parameters['softness_mm']:g} mm；"
                          f"固定种子 {self.parameters['seed']}。",
                          "- 软化只调整发尾截断位置，产生有限的长短差；不包含物理回弹。"]
            else:
                lines += ["- 发尾模式：平面齐剪。"]
            if metrics["target_status"] == "partial":
                lines += ["", "本次不能声称所有发梢都达到目标。部分发丝受到最短保留长度、原有长度或发根位置限制；"
                          "覆盖率只统计可达集合，需结合不可达数量阅读。"]
        if "error" in self.state:
            lines += ["", "失败原因：" + self.state["error"]]
        if "preview_error" in self.state:
            lines += ["", "剪发结果已保存，但预览失败：" + self.state["preview_error"]]
        lines += ["", "本次仅执行几何截断，保留发根与原始坐标，不包含头发下落、回弹或真实理发操作。",
                  "API 工具调用及错误见 `agent_trace.jsonl`；会话状态与 token 用量见 `session.json`。", ""]
        (self.out_dir / "instructions.md").write_text(self._redact("\n".join(lines)), encoding="utf-8")

    def run(self, client: Any = None) -> dict:
        try:
            self.initialize()
            if self.mode == "rules":
                self.run_rules()
            else:
                self.run_astra(client)
            self.state["status"] = "completed" if self.state["target_status"] == "pass" else "partial"
            if self.preview:
                try:
                    self.render_preview()
                except Exception as exc:
                    self.state["preview_error"] = str(exc)
                    self.trace("preview_failed", error=str(exc))
        except (Exception, KeyboardInterrupt) as exc:
            self.state["status"] = "failed"
            self.state["error"] = self._redact(str(exc) or type(exc).__name__)
            self.trace("session_failed", error_type=type(exc).__name__, error=self.state["error"])
        finally:
            self.state["finished_at"] = datetime.now(timezone.utc).isoformat()
            self.checkpoint()
            self.write_instructions()
        return copy.deepcopy(self.state)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["rules", "astra"])
    parser.add_argument("--asset-config", required=True, type=Path)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument("--request", required=True)
    parser.add_argument("--out", required=True, type=Path, help="新建结果目录，不能已存在")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--model", default="gpt-6-astra")
    parser.add_argument("--max-rounds", type=int, default=8)
    args = parser.parse_args(argv)
    try:
        session = AgentSession(mode=args.mode, asset_config=args.asset_config,
                               target_path=args.target, request=args.request, out_dir=args.out,
                               model=args.model, max_rounds=args.max_rounds, preview=args.preview)
        result = session.run()
    except Exception as exc:
        print(f"无法开始会话：{exc}", file=sys.stderr)
        return 1
    print(json.dumps({"mode": result["mode"], "status": result["status"],
                      "session": str(session.out_dir / "session.json"),
                      "error": result.get("error")}, ensure_ascii=False, indent=2))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
