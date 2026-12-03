"""Loopback-only interactive haircut demo; all geometry runs through real tools.

Start with ``python scripts/haircut_demo_server.py`` and open the printed URL.
No model, API key, cloud request, shell command, or arbitrary file path is accepted.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import importlib
import json
import math
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit
import uuid

REPO_ROOT = Path(__file__).resolve().parents[1]
ASSETS = {"big_wavy1": "大波浪长发", "short_curly1": "短卷发"}
REGIONS = ("all", "front", "back", "left", "right")
LIMITS = {
    "cut_below_nose_mm": [0, 300], "cut_slope": [-1, 1],
    "min_keep_length_mm": [1, 200], "softness_mm": [0, 20],
    "seed": [0, 2147483647], "display_strands": 6000,
}
PREEXISTING = {
    "big_wavy_original": "blender_original", "big_wavy_flat85": "blender_after",
    "big_wavy_soft85": "blender_soft_after", "simulated_c02": "blender_simulated_agent_after",
    "regional_c02": "blender_regional_after", "short_curly_original": "blender_short_curly_original",
    "short_curly_bob": "blender_short_curly_after",
}
ANIMATIONS = {"simulated_c02": "haircut_animation_001", "regional_c02": "regional_animation_001"}


def _module(name):
    return importlib.import_module((__package__ + "." if __package__ else "") + name)


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def validate_cut(body):
    """Validate before queuing work, including bools, nonfinite values, and extras."""
    if not isinstance(body, dict):
        raise ValueError("请求必须是 JSON 对象")
    allowed = {"asset_id", "operation", "region", *LIMITS} - {"display_strands"}
    if set(body) - allowed:
        raise ValueError("不支持的参数：" + ", ".join(sorted(set(body) - allowed)))
    result = dict(body)
    if result.get("asset_id") not in ASSETS:
        raise ValueError("请选择已有的 big_wavy1 或 short_curly1 资产")
    result.setdefault("operation", "cut_soft")
    result.setdefault("region", "all")
    if result["operation"] not in ("cut_soft", "cut_plane") or result["region"] not in REGIONS:
        raise ValueError("剪发方式或分区不支持")
    defaults = {"cut_below_nose_mm": 105, "cut_slope": .18, "min_keep_length_mm": 30}
    if result["operation"] == "cut_soft":
        defaults.update(softness_mm=10, seed=23)
    elif "softness_mm" in result or "seed" in result:
        raise ValueError("平面剪发不使用 softness_mm 或 seed")
    for name, default in defaults.items():
        value = result.setdefault(name, default)
        lo, hi = LIMITS[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(f"{name} 必须是 {lo} 到 {hi} 之间的有限数字")
        if name == "seed" and not isinstance(value, int):
            raise ValueError("seed 必须是整数")
    return result


def make_target(parameters):
    soft = parameters["operation"] == "cut_soft"
    fields = ("cut_below_nose_mm", "cut_slope", "softness_mm", "seed") if soft else ("cut_below_nose_mm", "cut_slope")
    return {"schema_version": "1.0", "asset_id": parameters["asset_id"],
            "template": "bob_soft" if soft else "bob_plane", "region": parameters["region"],
            "target": {key: parameters[key] for key in fields},
            "constraints": {"min_keep_length_mm": parameters["min_keep_length_mm"],
                            "allow_length_increase": False, "preserve_roots": True}}


class DemoBackend:
    """One geometry worker keeps memory bounded; HTTP and status remain responsive."""

    def __init__(self, root=REPO_ROOT, *, data_module=None, core_module=None, simulation=None):
        self.root = Path(root).resolve()
        self.data = data_module or _module("haircut_demo_data")
        self.core = core_module or _module("haircut_tool")
        self.simulation = simulation
        self.lock = threading.RLock()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="haircut-demo")
        self.jobs = {}
        self.presets = {}
        self.datasets = {}
        self.files = {}
        self.file_tokens = {}
        self.load_jobs = {}
        self.blender_jobs = {}
        self.output = self.root / "runs" / "interactive_demo"
        self.registry_records = {}
        self.rejected_presets = []
        for preset in self.data.catalog():
            self.presets[preset["id"]] = deepcopy(preset)
        self._restore_presets()

    def close(self):
        self.worker.shutdown(wait=True, cancel_futures=False)

    def resolve(self, path):
        result = (self.root / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
        if not result.is_relative_to(self.root):
            raise ValueError("文件必须位于本项目内")
        return result

    def public_preset(self, preset):
        # Only explicitly public metadata is returned; raw paths stay server-side.
        keys = ("id", "asset_id", "label", "description", "group", "kind", "parameters", "metrics", "tags", "region", "available", "is_original")
        return {key: deepcopy(preset[key]) for key in keys if key in preset}

    def catalog(self):
        with self.lock:
            return {"assets": [{"id": key, "label": label} for key, label in ASSETS.items()],
                    "presets": [self.public_preset(value) for value in self.presets.values()],
                    "rejected_presets": deepcopy(self.rejected_presets),
                    "limits": LIMITS, "model_calls": 0, "api_called": False,
                    "note": "本地真实几何；模拟 Agent 使用预设策略，不调用大模型。"}

    def _dynamic_layout(self, preset_id):
        match = re.fullmatch(r"job_([a-f0-9]{32})_(custom|c01|c02)", preset_id or "")
        if not match:
            raise ValueError("历史方案 ID 不合法")
        job_id, candidate = match.groups()
        folder = self.resolve(self.output / "jobs" / job_id)
        if folder != self.output / "jobs" / job_id:
            raise ValueError("历史方案目录不得通过链接跳转到 jobs 以外")
        run = folder / ("cut" if candidate == "custom" else f"simulation/candidates/{candidate}")
        # Resolving each file below also rejects symlink/junction escapes.
        return folder, run, folder / "target.json", candidate

    def _dynamic_file(self, path, folder):
        path = self.resolve(path)
        if not path.is_relative_to(folder) or not path.is_file():
            raise ValueError("历史方案文件缺失或超出本轮 jobs 目录")
        return path

    @staticmethod
    def _digest(path, cache=None):
        path = Path(path)
        if cache is not None and path in cache:
            return cache[path]
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                digest.update(block)
        value = digest.hexdigest()
        if cache is not None:
            cache[path] = value
        return value

    def _read_dynamic(self, preset_id, record=None, cache=None):
        """Rebuild a private preset from canonical job files, never registry paths."""
        folder, run, target_path, candidate = self._dynamic_layout(preset_id)
        paths = {name: self._dynamic_file(run / filename, folder) for name, filename in
                 (("after", "after.hair"), ("plan", "plan.json"), ("metrics", "metrics.json"), ("meta", "run_meta.json"))}
        paths["target"] = self._dynamic_file(target_path, folder)
        plan, metrics, meta, target = (_json(paths[key]) for key in ("plan", "metrics", "meta", "target"))
        asset_id = plan.get("asset_id")
        if asset_id not in ASSETS or any(item.get("asset_id") != asset_id for item in (meta, metrics, target)):
            raise ValueError("历史方案资产不匹配或不受支持")
        validators = _module("haircut_tool")
        params = validators.validate_plan(plan, asset_id)
        target_params = validators.validate_target(target, asset_id)
        validators._check_target_style(params, target_params)
        parameters = validate_cut({"asset_id": asset_id, "operation": plan["operations"][0]["op"], **params})
        if meta.get("operation") != parameters["operation"] or meta.get("parameters") != params:
            raise ValueError("历史方案执行参数与计划不匹配")
        if metrics.get("selected_region", "all") != parameters["region"]:
            raise ValueError("历史方案评估分区不匹配")
        if not isinstance(metrics.get("constraints_passed"), bool) or metrics.get("target_status") not in ("pass", "fail", "partial"):
            raise ValueError("历史方案缺少真实评估状态")
        expected_target = target_path if candidate == "custom" else folder / "simulation/target.json"
        paths["plan_target"] = self._dynamic_file(expected_target, folder)
        if self.resolve(plan.get("source_target", "")) != paths["plan_target"] or self.resolve(metrics.get("target_file", "")) != paths["plan_target"]:
            raise ValueError("历史方案固定目标路径不匹配")
        if self.resolve(metrics.get("after_hair", "")) != paths["after"]:
            raise ValueError("历史方案评估输出路径不匹配")
        target_hash = self._digest(paths["target"], cache)
        after_hash = self._digest(paths["after"], cache)
        if (self._digest(paths["plan_target"], cache) != target_hash or meta.get("source_target_sha256") != target_hash
                or metrics.get("target_sha256") != target_hash or meta.get("after_sha256") != after_hash
                or metrics.get("after_sha256") != after_hash):
            raise ValueError("历史方案发丝或固定目标哈希不匹配")
        config_path = self.resolve(f"assets/{asset_id}/asset.json")
        config = _json(config_path)
        if config.get("asset_id") != asset_id or self.resolve(meta.get("source_asset_config", "")) != config_path:
            raise ValueError("历史方案原始资产配置不匹配")
        paths.update(asset_config=config_path, source_hair=self.resolve(config["hair_path"]), bust=self.resolve(config["bust_path"]))
        if meta.get("hair_sha256") != self._digest(paths["source_hair"], cache) or meta.get("bust_sha256") != self._digest(paths["bust"], cache):
            raise ValueError("历史方案原始资产哈希不匹配")
        for filename in ("region_labels.npz", "strand_ids.npz"):
            if (run / filename).exists():
                paths[filename] = self._dynamic_file(run / filename, folder)
        summary = None
        if candidate != "custom":
            paths["summary"] = self._dynamic_file(folder / "simulation/summary.json", folder)
            summary = _json(paths["summary"])
            values = summary.get("candidates", {})
            if (summary.get("mode") != "scripted_agent_simulation" or summary.get("status") != "completed"
                    or summary.get("model_calls") != 0 or summary.get("api_called") is not False
                    or summary.get("selected_candidate") not in ("c01", "c02")
                    or not isinstance(values, dict) or candidate not in values
                    or values[candidate].get("metrics") != metrics):
                raise ValueError("历史模拟流程或候选评估不一致")
        relative = lambda value: self.resolve(value).relative_to(self.root).as_posix()
        actual = {"id": preset_id, "asset_id": asset_id, "run_dir": relative(run), "target_path": relative(target_path),
                  "sha256": {key: self._digest(path, cache) for key, path in paths.items()}}
        if record is not None and record != actual:
            raise ValueError("历史方案注册记录、路径或文件哈希已改变")
        preset = {"id": preset_id, "asset_id": asset_id, "label": "自定义试剪" if candidate == "custom" else f"本轮模拟 {candidate}",
                  "group": "custom", "description": "从原始输入生成，独立检查固定目标与保留约束。",
                  "after_path": relative(paths["after"]), "run_dir": relative(run),
                  "plan_path": relative(paths["plan"]), "metrics_path": relative(paths["metrics"]),
                  "target_path": relative(target_path), "parameters": parameters, "metrics": metrics,
                  "region": parameters["region"], "available": True}
        if summary:
            preset["workflow"] = {key: deepcopy(summary.get(key)) for key in ("mode", "steps", "selected_candidate", "model_calls", "api_called")}
        return preset, actual

    def _wire_dynamic_candidates(self):
        for preset in self.presets.values():
            if not re.fullmatch(r"job_[a-f0-9]{32}_c0[12]", preset["id"]):
                continue
            prefix = preset["id"].rsplit("_", 1)[0] + "_"
            candidates = [{"preset_id": item["id"], "candidate_id": item["id"].rsplit("_", 1)[1],
                           "label": "保守试剪" if item["id"].endswith("c01") else "按目标修剪",
                           "metrics": deepcopy(item["metrics"]), "parameters": deepcopy(item["parameters"])}
                          for item in self.presets.values() if item["id"].startswith(prefix)]
            preset["candidates"] = candidates
            preset["workflow"]["candidates"] = deepcopy(candidates)

    def _persist_presets(self):
        """Atomic replacement under the same lock used for preset registration."""
        with self.lock:
            if self.resolve(self.output) != self.output:
                raise ValueError("历史方案注册目录不得跳转")
            self.output.mkdir(parents=True, exist_ok=True)
            destination = self.output / "presets.json"
            temporary = self.output / f".presets.{uuid.uuid4().hex}.tmp"
            try:
                with temporary.open("x", encoding="utf-8") as stream:
                    json.dump({"schema_version": 1, "presets": list(self.registry_records.values())}, stream,
                              ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)

    def _restore_presets(self):
        registry = self.output / "presets.json"
        bootstrap = not registry.exists()
        if bootstrap:
            records = []
            jobs = self.output / "jobs"
            if jobs.is_dir():
                for folder in sorted(jobs.iterdir()):
                    if folder.is_dir() and re.fullmatch(r"[a-f0-9]{32}", folder.name):
                        for candidate, suffix in (("custom", "cut"), ("c01", "simulation/candidates/c01"), ("c02", "simulation/candidates/c02")):
                            if (folder / suffix).is_dir():
                                records.append({"id": f"job_{folder.name}_{candidate}"})
        else:
            try:
                source = _json(registry)
                if not isinstance(source, dict) or source.get("schema_version") != 1 or not isinstance(source.get("presets"), list):
                    raise ValueError("注册文件格式不支持")
                records = source["presets"]
            except (OSError, ValueError) as exc:
                self.rejected_presets.append({"id": "registry", "reason": f"历史方案注册文件无法读取：{exc}"})
                return
        cache = {}
        for record in records:
            preset_id = record.get("id") if isinstance(record, dict) else None
            try:
                if preset_id in self.registry_records:
                    raise ValueError("重复的历史方案 ID")
                preset, checked = self._read_dynamic(preset_id, None if bootstrap else record, cache)
                self.presets[preset_id], self.registry_records[preset_id] = preset, checked
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                self.rejected_presets.append({"id": str(preset_id or "invalid"), "reason": str(exc)})
        self._wire_dynamic_candidates()
        if bootstrap and self.registry_records:
            self._persist_presets()

    def preset(self, preset_id):
        if not isinstance(preset_id, str):
            raise ValueError("preset_id 必须是字符串")
        with self.lock:
            if preset_id not in self.presets:
                raise ValueError("没有这个方案，请从方案列表选择")
            return deepcopy(self.presets[preset_id])

    def register_file(self, path, label=None, kind=None):
        path = self.resolve(path)
        if not path.is_file():
            return None
        with self.lock:
            token = self.file_tokens.get(str(path))
            if token is None:
                token = uuid.uuid4().hex
                self.file_tokens[str(path)] = token
                self.files[token] = path
        return {"label": label or path.name, "filename": path.name,
                "kind": kind or path.suffix.lstrip("."), "url": f"/files/{token}",
                "download_url": f"/files/{token}?download=1", "bytes": path.stat().st_size}

    def _downloads(self, preset):
        records = []
        for field, label in (("after_path", "发丝数据 .hair"), ("plan_path", "剪发方案"),
                             ("metrics_path", "独立评估"), ("target_path", "固定目标"),
                             ("workflow_path", "模拟流程")):
            if preset.get(field):
                records.append(self.register_file(preset[field], label))
        run_dir = preset.get("run_dir")
        if run_dir:
            for filename, label in (("run_meta.json", "执行信息"), ("region_labels.npz", "分区标签")):
                records.append(self.register_file(self.resolve(run_dir) / filename, label))
        for link in preset.get("links", []):
            if isinstance(link, dict) and link.get("path"):
                records.append(self.register_file(link["path"], link.get("label")))
        folder = PREEXISTING.get(preset["id"])
        if folder:
            for path in sorted((self.root / "runs" / folder).glob("*.blend")):
                records.append(self.register_file(path, "Blender 完整模型" if "full" in path.stem else "Blender 轻量模型"))
        folder = ANIMATIONS.get(preset["id"])
        if folder:
            for name, label in (("haircut_animation.mp4", "剪发动画视频"), ("haircut_animation.gif", "剪发动画 GIF"),
                                ("haircut_process.blend", "Blender 动画场景")):
                records.append(self.register_file(self.root / "runs" / folder / name, label))
        dedup = {}
        for item in records:
            if item:
                dedup[item["url"]] = item
        return list(dedup.values())

    def _workflow(self, preset):
        if preset.get("workflow"):
            return deepcopy(preset["workflow"])
        run_dir = self.resolve(preset["run_dir"]) if preset.get("run_dir") else None
        if run_dir and run_dir.parent.name == "candidates":
            summary = run_dir.parent.parent / "summary.json"
            if summary.is_file():
                source = _json(summary)
                if (not isinstance(source, dict)
                        or source.get("mode") not in ("deterministic_search", "scripted_agent_simulation")
                        or source.get("model_calls", 0) != 0 or source.get("api_called", False) is not False
                        or not isinstance(source.get("steps", []), list)):
                    raise ValueError("历史流程 summary.json 格式或执行模式不支持")
                values = source.get("candidates")
                if isinstance(values, dict):
                    items = list(values.items())
                elif isinstance(values, list):
                    # Deterministic planner reports predate the Agent's mapping
                    # format. Candidate IDs, never list indexes, identify runs.
                    items = [(value.get("candidate_id"), value) if isinstance(value, dict) else (None, value)
                             for value in values]
                else:
                    raise ValueError("历史流程 candidates 必须是候选对象列表或候选 ID 映射")
                candidates = []
                seen = set()
                for key, value in items:
                    if (not isinstance(key, str) or not re.fullmatch(r"c[0-9]{2}", key)
                            or key in seen or not isinstance(value, dict)
                            or value.get("candidate_id", key) != key
                            or not isinstance(value.get("metrics"), dict)
                            or not isinstance(value.get("parameters"), dict)):
                        raise ValueError("历史流程候选 ID、参数或评估格式不支持")
                    seen.add(key)
                    entry = {"candidate_id": key, "label": value.get("label", key),
                             "metrics": value.get("metrics", {}), "parameters": value.get("parameters", {})}
                    expected = run_dir.parent / key / "after.hair"
                    for field, path in (("after_hair", expected), ("run_dir", expected.parent), ("plan_path", expected.parent / "plan.json")):
                        if value.get(field) and self.resolve(value[field]) != path.resolve():
                            raise ValueError("历史流程候选路径与候选 ID 不一致")
                    with self.lock:
                        match = next((item for item in self.presets.values()
                                      if self.resolve(item["after_path"]) == expected.resolve()), None)
                    if match:
                        entry["preset_id"] = match["id"]
                    candidates.append(entry)
                if source.get("selected_candidate") is not None and source["selected_candidate"] not in seen:
                    raise ValueError("历史流程选定候选不在候选列表中")
                return {"mode": source.get("mode"), "model_calls": 0, "api_called": False,
                        "selected_candidate": source.get("selected_candidate"), "steps": source.get("steps", []),
                        "candidates": candidates}
        return {"mode": "existing_geometry", "model_calls": 0, "api_called": False,
                "steps": [{"event": "loaded_preset", "explanation": preset.get("description", preset.get("label", preset["id"]))}]}

    def _update(self, job_id, stage, message, progress=None):
        with self.lock:
            self.jobs[job_id].update(stage=stage, message=message)
            if progress is not None:
                self.jobs[job_id]["progress"] = progress
            self.jobs[job_id]["events"].append({"stage": stage, "message": message})

    def _submit(self, kind, action):
        job_id = uuid.uuid4().hex
        with self.lock:
            self.jobs[job_id] = {"id": job_id, "kind": kind, "status": "queued", "stage": "queued",
                                 "message": "已排队，等待本地几何工作线程", "progress": 0, "events": [],
                                 "created_at": datetime.now(timezone.utc).isoformat()}

        def run():
            with self.lock:
                self.jobs[job_id]["status"] = "running"
            try:
                result = action(job_id)
                with self.lock:
                    self.jobs[job_id].update(status="completed", stage="completed", message="已完成", progress=1, result=result)
            except Exception as exc:
                # The real evaluation failure is retained; no invented success or substitute data.
                with self.lock:
                    self.jobs[job_id].update(status="failed", stage="failed", message=str(exc),
                                             error=f"{type(exc).__name__}: {exc}")
        self.worker.submit(run)
        return {"job_id": job_id}

    def job(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError("任务不存在")
            return deepcopy(self.jobs[job_id])

    def load(self, body):
        self._keys(body, {"preset_id"}, {"preset_id"})
        preset = self.preset(body["preset_id"])
        with self.lock:
            existing = self.load_jobs.get(preset["id"])
            if existing and self.jobs[existing]["status"] != "failed":
                return {"job_id": existing}
            response = self._submit("load", lambda job_id: self._export(job_id, preset))
            self.load_jobs[preset["id"]] = response["job_id"]
            return response

    def dataset_location(self, preset):
        """Bind a persistent cache to exact inputs and generating source code.

        This only reads files. The exporter remains responsible for validating
        any existing descriptor/binary before reusing it; a corrupt cache is
        reported rather than overwritten. Old cache directories are preserved.
        """
        if isinstance(preset, str):
            preset = self.preset(preset)
        config_path = self.resolve(preset.get("asset_config") or f"assets/{preset['asset_id']}/asset.json")
        config = _json(config_path)
        after_path = self.resolve(preset["after_path"])
        files = {"asset_config": config_path, "source_hair": self.resolve(config["hair_path"]),
                 "bust": self.resolve(config["bust_path"]), "after_hair": after_path}
        # These are also part of the exporter's provenance checks. A changed
        # target or sidecar gets a fresh folder even if hair bytes are identical.
        for name in ("run_meta.json", "plan.json", "metrics.json", "region_labels.npz", "strand_ids.npz"):
            path = after_path.parent / name
            if path.is_file():
                files[name] = path
        if preset.get("target_path"):
            files["catalog_target"] = self.resolve(preset["target_path"])
        if (after_path.parent / "plan.json").is_file():
            plan = _json(after_path.parent / "plan.json")
            if plan.get("source_target"):
                files["plan_target"] = self.resolve(plan["source_target"])
        if preset.get("animation_npz"):
            files["animation_reference"] = self.resolve(preset["animation_npz"])

        def digest(path):
            result = hashlib.sha256()
            with Path(path).open("rb") as stream:
                for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                    result.update(block)
            return result.hexdigest()

        generators = {"exporter": self.data, "animation_data": _module("haircut_animation_data"), "core": self.core}
        generator_hashes = {key: digest(module.__file__) if getattr(module, "__file__", None) else "injected-test-adapter"
                            for key, module in generators.items()}
        identity = {"schema": "haircut-demo-persistent-cache-v1", "asset_id": preset["asset_id"],
                    "display_strands": LIMITS["display_strands"], "seed": 7,
                    "inputs": {key: digest(path) for key, path in files.items()}, "generators": generator_hashes}
        dataset_id = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()[:32]
        return dataset_id, self.output / "datasets" / dataset_id

    def _export(self, job_id, preset):
        self._update(job_id, "export", "从真实发丝抽取同一组 ID，准备可交互几何", .78)
        dataset_id, folder = self.dataset_location(preset)
        animation = preset.get("animation_npz")
        manifest = self.data.export_dataset(preset["asset_id"], preset["after_path"], folder,
                                            n_strands=LIMITS["display_strands"], animation_npz=animation)
        with self.lock:
            self.datasets[dataset_id] = folder
        metrics = preset.get("metrics")
        if metrics is None and preset.get("metrics_path"):
            metrics = _json(self.resolve(preset["metrics_path"]))
        parameters = preset.get("parameters")
        if parameters is None and preset.get("plan_path"):
            parameters = _json(self.resolve(preset["plan_path"]))["operations"][0]
        result = {"preset_id": preset["id"], "preset": self.public_preset(preset),
                  "dataset_url": f"/data/{dataset_id}/dataset.json", "descriptor_url": f"/data/{dataset_id}/dataset.json",
                  "metrics": metrics or {}, "parameters": parameters or {}, "downloads": self._downloads(preset),
                  "workflow": self._workflow(preset), "model_calls": 0, "api_called": False}
        if result["workflow"].get("candidates"):
            result["candidates"] = result["workflow"]["candidates"]
        if preset.get("candidates"):
            result["candidates"] = deepcopy(preset["candidates"])
        # Record the request/result alongside this job without changing any source artifact.
        _save(self.output / "jobs" / job_id / "result.json", result)
        return result

    def _new_preset(self, job_id, candidate, parameters, run_dir, target_path, *, workflow=None, metrics=None):
        preset_id = f"job_{job_id}_{candidate}"
        with self.lock:
            # Validate exactly what was written before making this run durable.
            validated, record = self._read_dynamic(preset_id)
            self.registry_records[preset_id] = record
            try:
                self._persist_presets()
            except Exception:
                self.registry_records.pop(preset_id, None)
                raise
            self.presets[preset_id] = validated
            self._wire_dynamic_candidates()
        return self.presets[preset_id]

    def cut(self, body):
        parameters = validate_cut(body)
        def work(job_id):
            folder = self.output / "jobs" / job_id
            target_path = folder / "target.json"
            _save(target_path, make_target(parameters))
            _save(folder / "request.json", parameters)
            operation = {"op": parameters["operation"], **{key: value for key, value in parameters.items() if key not in ("asset_id", "operation")}}
            plan = {"schema_version": "1.0", "asset_id": parameters["asset_id"], "source_target": str(target_path), "operations": [operation]}
            self._update(job_id, "cut", "按参数对原始发丝执行真实几何剪裁", .15)
            run_dir = folder / "cut"
            config = self.root / "assets" / parameters["asset_id"] / "asset.json"
            self.core.apply_plan(config, plan, run_dir)
            self._update(job_id, "evaluate", "独立评估：发根、长度、分区保留与固定目标", .58)
            metrics = self.core.evaluate_run(config, run_dir, target_path)
            preset = self._new_preset(job_id, "custom", parameters, run_dir, target_path, metrics=metrics)
            return self._export(job_id, preset)
        return self._submit("cut", work)

    def simulate(self, body):
        parameters = validate_cut(body)
        def work(job_id):
            folder = self.output / "jobs" / job_id
            target_path = folder / "target.json"
            _save(target_path, make_target(parameters))
            conservative = {"cut_below_nose_mm": min(300, parameters["cut_below_nose_mm"] + 20),
                            "cut_slope": parameters["cut_slope"] / 2,
                            "min_keep_length_mm": parameters["min_keep_length_mm"]}
            exact = {key: parameters[key] for key in ("cut_below_nose_mm", "cut_slope", "min_keep_length_mm")}
            scenario = {"schema_version": "1.0", "planning_source": "assistant_authored_simulation", "id": job_id,
                        "asset_config": str(self.root / "assets" / parameters["asset_id"] / "asset.json"),
                        "target": str(target_path), "request": f"演示用户确认的 {parameters['region']} 区剪发目标，先保守试剪再按反馈达到固定目标。",
                        "candidates": [
                            {"label": "保守试剪", "reason": "先保留更多长度，按固定目标读取真实评估；如果已经通过就结束。", "parameters": conservative},
                            {"label": "按目标修剪", "reason": "只有上一候选未通过时才应用已确认目标。", "parameters": exact}]}
            scenario_path = folder / "scenario.json"
            _save(scenario_path, scenario)
            self._update(job_id, "simulate", "执行离线模拟策略：检查、试剪、评估、必要时调整", .12)
            execute = self.simulation or _module("haircut_simulate_agent").run_simulation
            result = execute(scenario_path, folder / "simulation", preview=False, core=self.core)
            if result.get("status") == "failed" or not result.get("selected_candidate"):
                raise RuntimeError(result.get("error") or "所有模拟候选均未达到固定目标；请查看本轮 summary.json")
            workflow = {key: deepcopy(result.get(key)) for key in ("mode", "steps", "selected_candidate", "model_calls", "api_called")}
            candidates = []
            created = {}
            for candidate, value in result.get("candidates", {}).items():
                actual = dict(parameters)
                actual.update(value.get("parameters", {}))
                # Parameters in a session are nested under the recorded plan in older runs.
                run_dir = folder / "simulation" / "candidates" / candidate
                if (run_dir / "plan.json").is_file():
                    actual.update({key: value for key, value in _json(run_dir / "plan.json")["operations"][0].items() if key != "op"})
                preset = self._new_preset(job_id, candidate, actual, run_dir, target_path, workflow=workflow, metrics=value.get("metrics", {}))
                candidates.append({"preset_id": preset["id"], "candidate_id": candidate,
                                   "label": value.get("label", candidate), "metrics": value.get("metrics", {}), "parameters": actual})
                created[candidate] = preset
            for preset in created.values():
                preset["candidates"] = candidates
            selected = created[result["selected_candidate"]]
            return self._export(job_id, selected)
        return self._submit("simulate", work)

    def blender(self, body):
        self._keys(body, {"preset_id", "full"}, {"preset_id"})
        if "full" in body and not isinstance(body["full"], bool):
            raise ValueError("full 必须是布尔值")
        preset = self.preset(body["preset_id"])
        full = body.get("full", False)
        cache_key = (preset["id"], full)
        with self.lock:
            existing = self.blender_jobs.get(cache_key)
            if existing and self.jobs[existing]["status"] != "failed":
                return {"job_id": existing}
            def work(job_id):
                downloads = self._downloads(preset)
                ready = [item for item in downloads if item["kind"] == "blend" and (("full" in item["filename"]) if full else ("preview" in item["filename"]))]
                if ready:
                    return {"preset_id": preset["id"], "downloads": ready, "reused": True}
                candidates = [Path(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe")]
                installed = shutil.which("blender")
                if installed:
                    candidates.insert(0, Path(installed))
                executable = next((path for path in candidates if path.is_file()), None)
                if executable is None:
                    raise RuntimeError("未找到 Blender。请安装到常规目录或将 blender 加入 PATH。")
                self._update(job_id, "blender", "后台创建独立 Blender 场景（不会操作当前窗口）", .2)
                folder = self.output / "jobs" / job_id / "blender"
                folder.mkdir(parents=True)
                command = [str(executable), "--background", "--factory-startup", "--disable-autoexec", "--python",
                           str(self.root / "scripts" / "haircut_blender_view.py"), "--", "--asset-config",
                           str(self.root / "assets" / preset["asset_id"] / "asset.json"), "--out", str(folder), "--preview-strands", "6000"]
                original = preset["id"] in ("big_wavy_original", "short_curly_original")
                command += ["--state", "original" if original else "after"]
                if not original:
                    command += ["--hair", str(self.resolve(preset["after_path"]))]
                if not full:
                    command += ["--skip-full"]
                with (folder / "blender.log").open("w", encoding="utf-8") as log:
                    completed = subprocess.run(command, cwd=self.root, stdout=log, stderr=subprocess.STDOUT, timeout=1800,
                                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if completed.returncode:
                    raise RuntimeError("Blender 导出失败，详见本轮 blender/blender.log")
                files = [self.register_file(path, "Blender 模型") for path in sorted(folder.glob("*.blend"))]
                if not files:
                    raise RuntimeError("Blender 结束但没有生成场景文件")
                return {"preset_id": preset["id"], "downloads": files, "reused": False}
            response = self._submit("blender", work)
            self.blender_jobs[cache_key] = response["job_id"]
            return response

    @staticmethod
    def _keys(body, allowed, required):
        if not isinstance(body, dict) or set(body) - allowed or required - set(body):
            raise ValueError("请求参数缺失或包含不支持的字段")


class DemoHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, backend, static_root=None):
        if address[0] != "127.0.0.1":
            raise ValueError("交互 Demo 只允许绑定 127.0.0.1")
        self.backend = backend
        self.static_root = (Path(static_root) if static_root else backend.root / "web" / "haircut-demo").resolve()
        super().__init__(address, DemoHandler)


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "MonoHairLocalDemo/1.0"

    def log_message(self, fmt, *args):
        # Avoid printing tokens or arbitrary user-controlled URL contents.
        if args and str(args[0]).startswith("GET /api/jobs/"):
            return
        super().log_message(fmt, *args)

    def _json(self, status, value):
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _local_request(self):
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if host not in allowed:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {f"http://{item}" for item in allowed}:
            return False
        return self.headers.get("Sec-Fetch-Site") not in ("cross-site",)

    def do_POST(self):
        if not self._local_request():
            self._json(403, {"error": "只允许本地同源页面提交请求"})
            return
        try:
            if self.headers.get("Transfer-Encoding"):
                raise ValueError("不支持分块请求")
            if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
                raise ValueError("请发送 application/json")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError("请求内容为空或超过 64 KB")
            body = json.loads(self.rfile.read(length).decode("utf-8"), parse_constant=lambda _: (_ for _ in ()).throw(ValueError("不支持 NaN 或 Infinity")))
            route = urlsplit(self.path).path
            action = {"/api/load": self.server.backend.load, "/api/cut": self.server.backend.cut,
                      "/api/simulate": self.server.backend.simulate, "/api/blender": self.server.backend.blender}.get(route)
            if action is None:
                self._json(404, {"error": "接口不存在"})
                return
            self._json(202, action(body))
        except (ValueError, UnicodeError) as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._local_request():
            self._json(403, {"error": "只允许本地页面读取"})
            return
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        backend = self.server.backend
        try:
            if path == "/api/health":
                self._json(200, {"status": "ready", "model_calls": 0, "api_called": False})
            elif path == "/api/catalog":
                self._json(200, backend.catalog())
            elif re.fullmatch(r"/api/jobs/[a-f0-9]{32}", path):
                self._json(200, backend.job(path.rsplit("/", 1)[1]))
            elif path.startswith("/api/"):
                self._json(404, {"error": "接口或任务不存在"})
            elif re.fullmatch(r"/data/[a-f0-9]{32}/(dataset\.json|geometry\.bin)", path):
                _, _, dataset_id, name = path.split("/")
                with backend.lock:
                    folder = backend.datasets.get(dataset_id)
                if folder is None:
                    raise KeyError("数据集不存在")
                self._file(folder / name, download=False)
            elif re.fullmatch(r"/files/[a-f0-9]{32}", path):
                with backend.lock:
                    file_path = backend.files.get(path.rsplit("/", 1)[1])
                if file_path is None:
                    raise KeyError("文件不存在")
                self._file(file_path, download=parsed.query == "download=1")
            else:
                # Static root is the only general-purpose path mapping. No repo browsing.
                if "\\" in path or "\x00" in path or any(part == ".." for part in path.split("/")):
                    raise KeyError("路径不可用")
                relative = "index.html" if path == "/" else path.lstrip("/")
                file_path = (self.server.static_root / relative).resolve()
                if not file_path.is_relative_to(self.server.static_root) or file_path.is_dir():
                    raise KeyError("路径不可用")
                self._file(file_path, download=False)
        except (KeyError, FileNotFoundError, NotADirectoryError):
            self._json(404, {"error": "资源不存在"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _file(self, path, *, download):
        if not Path(path).is_file():
            raise FileNotFoundError(path)
        size = path.stat().st_size
        start, end = 0, size - 1
        byte_range = self.headers.get("Range")
        if byte_range:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", byte_range)
            if not match or not any(match.groups()):
                self.send_error(416)
                return
            first, last = match.groups()
            if first:
                start = int(first)
                end = min(int(last), size - 1) if last else size - 1
            else:
                suffix = int(last)
                start, end = max(0, size - suffix), size - 1
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        self.send_response(206 if byte_range else 200)
        content_type = {".bin": "application/octet-stream", ".js": "text/javascript; charset=utf-8", ".mp4": "video/mp4"}.get(path.suffix.lower())
        self.send_header("Content-Type", content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(max(0, end - start + 1)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache" if path.suffix in (".html", ".js", ".css", ".json") else "private, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        if byte_range:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            from urllib.parse import quote
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as stream:
            stream.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                data = stream.read(min(1024 * 1024, remaining))
                if not data:
                    break
                self.wfile.write(data)
                remaining -= len(data)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=["127.0.0.1"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port 必须在 1 到 65535 之间")
    backend = DemoBackend()
    server = DemoHTTPServer((args.host, args.port), backend)
    print(f"MonoHair 交互 Demo：http://127.0.0.1:{server.server_port}/", flush=True)
    print("仅在本机提供服务；Ctrl+C 停止。剪发和评估使用真实工具，不调用 Astra。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        backend.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
