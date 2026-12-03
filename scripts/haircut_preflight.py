"""Quick, offline readiness checks for the static haircut demo.

This checks local dependencies, contracts and file structure. It deliberately
does not load all hair coordinates, cut hair, launch Blender or call a model.
Passing is not a substitute for applying and independently evaluating a cut.
Relative configuration, asset and output paths are repository-root relative.
"""
from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import json
import math
from pathlib import Path
import platform
import shutil
import struct
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ASSET_CONFIG = "assets/big_wavy1/asset.json"
EXAMPLE_TARGET = "examples/target_bob.json"
CORE_SCRIPTS = ("haircut_tool.py", "haircut_preview.py", "haircut_agent.py",
                "haircut_planner.py", "haircut_acceptance.py", "haircut_blender_view.py")


def resolve_path(value):
    path = Path(value)
    return path.resolve() if path.is_absolute() else (REPO_ROOT / path).resolve()


def _read_object(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("JSON 顶层必须是对象")
    return value


def _hair_structure(path):
    """Read only the header and strand counts, never the point-coordinate block."""
    with path.open("rb") as stream:
        header = stream.read(8)
        if len(header) != 8:
            raise ValueError(".hair 文件头损坏或不足 8 字节")
        strands, points = struct.unpack("<II", header)
        size = path.stat().st_size
        expected = 8 + 2 * strands + 12 * points
        if size != expected:
            raise ValueError(f".hair 大小与文件头不符：实际 {size}，预期 {expected} 字节")
        if not strands or not points:
            raise ValueError(".hair 没有发丝或点")
        count_sum, usable, remaining = 0, 0, strands
        while remaining:
            chunk_count = min(remaining, 32_768)
            data = stream.read(2 * chunk_count)
            if len(data) != 2 * chunk_count:
                raise ValueError(".hair 发丝点数区不完整")
            for (count,) in struct.iter_unpack("<H", data):
                count_sum += count
                usable += count >= 2
            remaining -= chunk_count
        if count_sum != points:
            raise ValueError(f".hair 发丝点数之和 {count_sum} 与文件头 {points} 不符")
        if not usable:
            raise ValueError(".hair 没有至少包含两个点的曲线")
    return (f"{path}；{strands:,} 根发丝，{points:,} 个点，{size:,} 字节。"
            "仅检查文件头、点数之和及大小；未读取点坐标，未验证有限性、发根朝向或几何配准。")


def _obj_structure(path):
    vertices, faces = 0, 0
    with path.open(encoding="utf-8-sig") as stream:
        for lineno, line in enumerate(stream, 1):
            fields = line.split("#", 1)[0].split()
            if not fields:
                continue
            if fields[0] == "v":
                if len(fields) < 4 or not all(math.isfinite(float(v)) for v in fields[1:4]):
                    raise ValueError(f"OBJ 第 {lineno} 行顶点坐标无效")
                vertices += 1
            elif fields[0] == "f":
                if len(fields) < 4:
                    raise ValueError(f"OBJ 第 {lineno} 行面不足三个顶点")
                for token in fields[1:]:
                    index = int(token.split("/", 1)[0])
                    resolved = index - 1 if index > 0 else vertices + index
                    if index == 0 or resolved < 0 or resolved >= vertices:
                        raise ValueError(f"OBJ 第 {lineno} 行面索引越界或为 0")
                faces += 1
    if not vertices or not faces:
        raise ValueError("OBJ 必须同时包含有效顶点和面")
    return f"{path}；{vertices:,} 个有限顶点，{faces:,} 个面；未验证与头发的几何配准。"


def _validate_config(config):
    if not isinstance(config.get("asset_id"), str) or not config["asset_id"].strip():
        raise ValueError("asset_id 必须是非空字符串")
    if config.get("input_units") != "m":
        raise ValueError("必须明确 input_units=m；不能猜测或自动转换单位")
    if config.get("input_coordinate_system") != "monohair_y_up":
        raise ValueError("必须明确 input_coordinate_system=monohair_y_up")
    if config.get("working_coordinate_system", "blender_z_up_centered_v1") != "blender_z_up_centered_v1":
        raise ValueError("working_coordinate_system 只支持 blender_z_up_centered_v1")
    if config.get("point_order", "root_to_tip") != "root_to_tip":
        raise ValueError("point_order 如有填写必须是 root_to_tip")
    for field in ("hair_path", "bust_path"):
        if not isinstance(config.get(field), str) or not config[field].strip():
            raise ValueError(f"{field} 必须是非空文件路径")
    if "scalp_path" in config and (not isinstance(config["scalp_path"], str) or not config["scalp_path"].strip()):
        raise ValueError("scalp_path 如有填写必须是非空文件路径")
    return (f"asset_id={config['asset_id']}；配置声明米制、MonoHair Y 向上坐标，"
            "工作坐标采用 blender_z_up_centered_v1；此检查不从几何推断配置声明是否真实。")


def _load_core():
    path = resolve_path("scripts/haircut_tool.py")
    spec = importlib.util.spec_from_file_location("_haircut_preflight_core", path)
    if spec is None or spec.loader is None:
        raise ValueError("无法载入 haircut_tool.py")
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    return core


def _example_target():
    path = resolve_path(EXAMPLE_TARGET)
    target = _read_object(path)
    params = _load_core().validate_target(target)
    return f"{path}；已通过核心 validate_target 严格目标校验：{params}；未运行剪发。"


def run_preflight(asset_configs=None):
    """Return an offline report; this function never writes files or reads keys."""
    configs = list(asset_configs) if asset_configs is not None else [DEFAULT_ASSET_CONFIG]
    checks = []

    def check(name, action):
        try:
            detail = action()
        except Exception as exc:
            checks.append({"name": name, "status": "blocked", "detail": f"{type(exc).__name__}: {exc}"})
            return None
        checks.append({"name": name, "status": "pass", "detail": detail})
        return detail

    def python_check():
        if sys.version_info < (3, 9):
            raise ValueError("本地剪发脚本需要 Python 3.9 或更新版本")
        return f"Python {platform.python_version()}；{sys.executable}"

    check("python", python_check)
    for name in ("numpy", "scipy", "matplotlib"):
        def dependency(module_name=name):
            module = importlib.import_module(module_name)
            return f"{module_name} {getattr(module, '__version__', '版本未知')} 可导入"
        check(f"dependency.{name}", dependency)

    for filename in CORE_SCRIPTS:
        def syntax(script=filename):
            path = resolve_path(Path("scripts") / script)
            ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
            return f"{path} 存在且语法可解析；未执行脚本"
        check(f"script.{filename}", syntax)

    if not configs:
        checks.append({"name": "asset_configs", "status": "blocked", "detail": "至少指定一个资产配置"})
    resolved_configs = []
    for index, config_path in enumerate(configs, 1):
        prefix = f"asset[{index}]"
        try:
            path = resolve_path(config_path)
            resolved_configs.append(str(path))
            config = _read_object(path)
            detail = _validate_config(config)
        except Exception as exc:
            checks.append({"name": f"{prefix}.config", "status": "blocked", "detail": f"{config_path}；{type(exc).__name__}: {exc}"})
            continue
        checks.append({"name": f"{prefix}.config", "status": "pass", "detail": f"{path}；{detail}"})
        check(f"{prefix}.hair", lambda c=config: _hair_structure(resolve_path(c["hair_path"])))
        check(f"{prefix}.bust", lambda c=config: _obj_structure(resolve_path(c["bust_path"])))
        if config.get("scalp_path"):
            check(f"{prefix}.scalp", lambda c=config: _obj_structure(resolve_path(c["scalp_path"])))

    check("example_target", _example_target)
    # PATH lookup only. Do not inspect credentials, registry or launch Blender.
    blender = shutil.which("blender")
    checks.append({"name": "blender", "status": "optional", "detail": (
        f"PATH 中找到 {blender}；未启动，版本未经验证。" if blender else
        "PATH 中未找到 Blender；可手动打开已有 .blend 文件，几何工具不依赖 Blender。"
    )})
    blocking_count = sum(item["status"] == "blocked" for item in checks)
    return {
        "schema_version": "1.0", "status": "blocked" if blocking_count else "ready",
        "checks": checks, "blocking_count": blocking_count, "model_calls": 0,
        "environment": {"python": platform.python_version(), "python_executable": sys.executable,
                        "platform": platform.system(), "repo_root": str(REPO_ROOT.resolve()),
                        "asset_configs": resolved_configs, "blender_on_path": blender},
        "scope": "快速本地预检：不联网、不读取 API 凭据、不调用模型、不启动 Blender、不修改输入。",
        "limitation": "ready 只代表基础输入和工具已就绪；不等于剪发验收通过。未检查全部发丝坐标、配准、真实视觉效果或模型端点可用性。",
    }


def _protected_inputs(configs):
    protected = {resolve_path(EXAMPLE_TARGET)}
    protected.update(resolve_path(Path("scripts") / name) for name in CORE_SCRIPTS)
    protected.add(Path(__file__).resolve())
    for value in configs:
        path = resolve_path(value)
        protected.add(path)
        try:
            config = _read_object(path)
        except (ValueError, OSError):
            continue
        for name, asset_path in config.items():
            if name.endswith("_path") and isinstance(asset_path, str) and asset_path:
                protected.add(resolve_path(asset_path))
    return protected


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-config", action="append", help="资产配置，可多次指定；相对路径以仓库根目录为准")
    parser.add_argument("--out", help="可选 JSON 报告路径；相对路径以仓库根目录为准")
    args = parser.parse_args(argv)
    configs = args.asset_config if args.asset_config is not None else [DEFAULT_ASSET_CONFIG]
    report = run_preflight(configs)
    if args.out:
        try:
            out = resolve_path(args.out)
            protected = _protected_inputs(configs)
            if out in protected or (out.exists() and any(p.exists() and out.samefile(p) for p in protected)):
                raise ValueError("--out 不能覆盖资产、配置或脚本输入文件")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError) as exc:
            report["checks"].append({"name": "output", "status": "blocked", "detail": str(exc)})
            report["blocking_count"] += 1
            report["status"] = "blocked"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
