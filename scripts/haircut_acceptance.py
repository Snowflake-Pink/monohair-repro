"""Run a manifest of independent static haircut baselines without a model.

All relative paths resolve from the repository root. Output must be a new
directory. This is geometric baseline acceptance, not an Astra experiment or
physical hair simulation.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import quote


REPO_ROOT = Path(__file__).resolve().parents[1]
STATUSES = {"completed", "partial", "failed"}
SCRIPT_NAMES = ("haircut_acceptance.py", "haircut_planner.py", "haircut_tool.py", "haircut_preview.py")


def resolve_path(value):
    path = Path(value)
    return path.resolve() if path.is_absolute() else (REPO_ROOT / path).resolve()


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def plan_cut(*args, **kwargs):
    """Lazy import keeps manifest validation and mocked tests model independent."""
    if __package__:
        from .haircut_planner import plan_cut as planner
    else:
        from haircut_planner import plan_cut as planner
    return planner(*args, **kwargs)


def _read_manifest(path):
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "1.0":
        raise ValueError("manifest 须为对象且 schema_version=1.0")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("manifest.cases 必须是非空列表")
    seen = set()
    normalized = []
    windows_reserved = {"CON", "PRN", "AUX", "NUL"}
    windows_reserved.update(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10))
    for index, case in enumerate(cases, 1):
        if not isinstance(case, dict):
            raise ValueError(f"case {index} 必须是对象")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", case_id):
            raise ValueError(f"case {index} 的 id 仅允许 1–64 个英文字母、数字、下划线和短横线")
        if case_id.upper() in windows_reserved:
            raise ValueError(f"case id {case_id} 是 Windows 保留文件名")
        if case_id.lower() in seen:
            raise ValueError(f"case id 重复（忽略大小写）：{case_id}")
        seen.add(case_id.lower())
        for field in ("asset_config", "target"):
            if not isinstance(case.get(field), str) or not case[field].strip():
                raise ValueError(f"case {case_id} 缺少非空路径 {field}")
        expected = case.get("expected_status", ["completed"])
        if not isinstance(expected, list) or not expected or any(
            not isinstance(value, str) or value not in STATUSES for value in expected
        ):
            raise ValueError(f"case {case_id} 的 expected_status 必须是 completed/partial/failed 的非空列表")
        offsets = case.get("offsets_mm", [-25, 0, 25])
        if not isinstance(offsets, list) or not offsets or any(
            isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in offsets
        ):
            raise ValueError(f"case {case_id} 的 offsets_mm 必须是有限数字组成的非空列表")
        if not isinstance(case.get("preview", False), bool):
            raise ValueError(f"case {case_id} 的 preview 必须是 true 或 false")
        normalized.append({**case, "expected_status": expected, "offsets_mm": offsets,
                           "preview": case.get("preview", False)})
    return manifest, normalized


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _input_snapshot(config_path, target_path):
    return {"asset_config": {"path": str(config_path), "sha256": sha256_file(config_path)},
            "target": {"path": str(target_path), "sha256": sha256_file(target_path)}}


def _selected_result(result):
    selected_id = result.get("selected_candidate")
    candidates = result.get("candidates", [])
    if not isinstance(selected_id, str) or not isinstance(candidates, list):
        raise ValueError("没有选定候选或候选列表无效")
    matches = [candidate for candidate in candidates
               if isinstance(candidate, dict) and candidate.get("candidate_id") == selected_id]
    if len(matches) != 1:
        raise ValueError("选定候选未在 candidates 中唯一出现")
    selected = matches[0]
    metrics = selected.get("metrics")
    if not isinstance(metrics, dict) or metrics.get("constraints_passed") is not True:
        raise ValueError("选定候选的 constraints_passed 必须为 true")
    after_value = result.get("after_hair") or selected.get("after_hair")
    if not isinstance(after_value, str) or not resolve_path(after_value).is_file():
        raise ValueError("选定候选的剪后发丝文件不存在")
    return selected, metrics, str(resolve_path(after_value))


def _run_case(case, case_dir, preview):
    started = time.perf_counter()
    config_path, target_path = resolve_path(case["asset_config"]), resolve_path(case["target"])
    record = {
        "id": case["id"], "expected_status": case["expected_status"],
        "status": "failed", "accepted": False, "model_calls": 0,
        "selected_candidate": None, "after_hair": None,
        "metrics": {}, "error": None, "case_dir": str(case_dir),
        "offsets_mm": case["offsets_mm"], "preview_requested": bool(preview and case["preview"]),
        "inputs": {},
    }
    errors = []
    try:
        record["inputs"] = _input_snapshot(config_path, target_path)
        result = plan_cut(config_path, target_path, case_dir,
                          offsets=tuple(case["offsets_mm"]), preview=record["preview_requested"])
        if not isinstance(result, dict):
            raise ValueError("planner 返回值必须是对象")
        record["status"] = result.get("status", "failed")
        record["model_calls"] = result.get("model_calls")
        record["selected_candidate"] = result.get("selected_candidate")
        if record["status"] not in case["expected_status"]:
            errors.append(f"实际状态 {record['status']} 不在预期 {case['expected_status']} 中")
        if type(record["model_calls"]) is not int or record["model_calls"] != 0:
            errors.append("planner 必须明确报告 model_calls=0")
        if record["preview_requested"]:
            if result.get("preview_error"):
                record["preview_error"] = str(result["preview_error"])
                errors.append("预览生成失败：" + record["preview_error"])
            comparison = case_dir / "preview" / "comparison.png"
            record["preview_comparison"] = str(comparison)
            if not comparison.is_file():
                errors.append("已要求生成预览，但 preview/comparison.png 不存在")
        try:
            selected, metrics, after_path = _selected_result(result)
            record["metrics"], record["after_hair"] = metrics, after_path
            record["selected_run_dir"] = selected.get("run_dir") or result.get("selected_run_dir")
        except (ValueError, TypeError, OSError) as exc:
            errors.append(str(exc))
        after_snapshot = _input_snapshot(config_path, target_path)
        record["inputs_after"] = after_snapshot
        if after_snapshot != record["inputs"]:
            errors.append("运行期间输入配置或目标发生变化，不能冻结为基线")
        if result.get("error"):
            record["planner_error"] = str(result["error"])
        record["accepted"] = not errors
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    record["error"] = "; ".join(errors) or None
    record["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    # The planner receives a nonexistent case_dir. On failure it may leave a
    # partial directory; keep its evidence and add an independent verdict.
    case_dir.mkdir(parents=True, exist_ok=True)
    _write_json(case_dir / "acceptance.json", record)
    return record


def _markdown_cell(value):
    return str(value if value is not None else "—").replace("|", "\\|").replace("\n", " ")


def _link(label, path, report_dir):
    relative = Path(os.path.relpath(path, report_dir)).as_posix()
    return f"[{label}]({quote(relative, safe='/.-_')})"


def _write_tables(out, summary):
    columns = ["id", "expected_status", "status", "accepted", "selected_candidate", "cut_strands",
               "protected_strands", "unreachable_strands", "target_coverage", "elapsed_seconds", "model_calls", "error"]
    with (out / "summary.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for case in summary["cases"]:
            metrics = case["metrics"]
            writer.writerow({**{key: case.get(key) for key in columns},
                             "expected_status": "/".join(case["expected_status"]),
                             **{key: metrics.get(key) for key in (
                                 "cut_strands", "protected_strands", "unreachable_strands", "target_coverage")}})
    lines = ["# Astra 运行前的离线几何验收", "",
             f"总状态：**{summary['status']}**；通过 {summary['accepted_count']}/{len(summary['cases'])} 个用例。", "",
             f"本次流程为确定性参数搜索；报告的模型调用数：{summary['model_calls']}。",
             "本验收不读取 API 凭据，不请求模型，不执行头发下落或回弹模拟，不能作为 Astra 实验记录。", "",
             "通过条件：状态符合预期、model_calls=0、有真实剪后文件的选定候选、选定候选几何约束通过，且配置及目标未变化。",
             "预期 partial 的用例可以通过本验收，但剪发目标依然只是部分达成；覆盖率须结合受保护和不可达数量阅读。", "",
             "| 用例 | 预期 | 实际 | 验收 | 选定候选 | 剪短根数 | 受保护 | 不可达 | 可达覆盖率 | 耗时（秒） |",
             "|---|---|---|---|---|---:|---:|---:|---:|---:|"]
    for case in summary["cases"]:
        metrics = case["metrics"]
        values = [case["id"], "/".join(case["expected_status"]), case["status"],
                  "通过" if case["accepted"] else "失败", case["selected_candidate"],
                  metrics.get("cut_strands"), metrics.get("protected_strands"),
                  metrics.get("unreachable_strands"), metrics.get("target_coverage"), case["elapsed_seconds"]]
        lines.append("| " + " | ".join(_markdown_cell(value) for value in values) + " |")
    lines += ["", "## 结果文件", ""]
    for case in summary["cases"]:
        case_dir = Path(case["case_dir"])
        links = [_link("验收记录", case_dir / "acceptance.json", out)]
        for label, path in (("方案说明", case_dir / "instructions.md"), ("搜索记录", case_dir / "summary.json"),
                            ("三视图对比", case_dir / "preview" / "comparison.png")):
            if path.is_file():
                links.append(_link(label, path, out))
        if case["after_hair"]:
            links.append(_link("剪后发丝", Path(case["after_hair"]), out))
        lines.append(f"- `{case['id']}`：" + "；".join(links))
        if case["error"]:
            lines.append(f"  失败原因：{_markdown_cell(case['error'])}")
    lines += ["", "## 基线来源", "",
              f"manifest SHA-256：`{summary['provenance']['manifest_sha256']}`。", "",
              "每个用例的输入配置与目标 SHA-256、输入前后比对及耗时保存在 summary.json 和各 acceptance.json 中。", "",
              "| 脚本 | SHA-256 |", "|---|---|"]
    for name, digest in summary["provenance"]["script_sha256"].items():
        lines.append(f"| `{name}` | `{digest or '文件缺失'}` |")
    lines += ["", "再次运行请使用新的输出目录。每个用例都从自身的原始输入启动，异常用例不阻止其余用例执行。", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run_acceptance(manifest_path, out_dir, preview=False):
    """Run independent cases; invalid manifests and existing outputs are rejected."""
    source = resolve_path(manifest_path)
    manifest, cases = _read_manifest(source)
    manifest_sha = sha256_file(source)
    out = resolve_path(out_dir)
    # This check also preserves existing output when it is empty.
    out.mkdir(parents=True, exist_ok=False)
    (out / "cases").mkdir()
    _write_json(out / "manifest.json", manifest)
    started = time.perf_counter()
    script_hashes = {}
    for filename in SCRIPT_NAMES:
        path = resolve_path(Path("scripts") / filename)
        script_hashes[filename] = sha256_file(path) if path.is_file() else None
    records = [_run_case(case, out / "cases" / case["id"], preview) for case in cases]
    accepted = sum(case["accepted"] for case in records)
    known_calls = sum(case["model_calls"] for case in records if type(case["model_calls"]) is int)
    summary = {
        "schema_version": "1.0", "status": "ready" if accepted == len(cases) else "blocked",
        "mode": "offline_acceptance", "model_calls": known_calls,
        "accepted_count": accepted, "blocking_count": len(cases) - accepted,
        "cases": records, "elapsed_seconds": round(time.perf_counter() - started, 3),
        "out_dir": str(out), "manifest_path": str(source),
        "provenance": {"manifest_sha256": manifest_sha, "script_sha256": script_hashes},
        "limitation": "仅验收静态几何剪发基线；无 Astra 调用，无物理仿真；partial 依然表示目标仅部分达成。",
    }
    _write_json(out / "summary.json", summary)
    _write_tables(out, summary)
    return summary


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, help="用例 manifest；相对路径从仓库根目录解析")
    parser.add_argument("--out", required=True, help="新的输出目录，不能覆盖既有目录")
    parser.add_argument("--preview", action="store_true", help="仅为 manifest 中 preview=true 的用例生成预览")
    args = parser.parse_args(argv)
    try:
        summary = run_acceptance(args.manifest, args.out, preview=args.preview)
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"status": "blocked", "model_calls": 0, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if summary["status"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
