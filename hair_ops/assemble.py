"""Hair reconstruction + head reconstruction -> one asset -> a haircut film, driven by one JSON file.

    python -m hair_ops.assemble pipelines/me_big_wavy1.json                 # every stage that is not done yet
    python -m hair_ops.assemble pipelines/me_big_wavy1.json --stages film   # one stage
    python -m hair_ops.assemble pipelines/me_big_wavy1.json --run-commands  # also run missing reconstructions

Stages, in order (a stage whose output exists is skipped unless --force):

  hair     the hair reconstruction's asset.json and the files it names (MonoHair: strands, bust, scalp)
  head     the head reconstruction's directory (head.obj with UVs, scalp.obj, head_texture.png)
  compose  the head put into the hairstyle (hair_ops.compose), written as a new asset
  style    a plan and film script made for the hair asset, re-expressed for the new asset
  film     the step-by-step haircut film of that plan (hair_ops.film)

Reconstructions are expensive and run elsewhere (MonoHair on GPUs, the head from a video), so the hair and head
stages only check their outputs. When outputs are missing, the configured `command` runs with --run-commands, and
otherwise the stage stops with the configured `how` text.
"""
from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from . import io

STAGES = ("hair", "head", "compose", "style", "film")
HEAD_FILES = ("head.obj", "scalp.obj", "head_texture.png")


class StageError(RuntimeError):
    pass


def _missing(paths):
    return [str(p) for p in paths if not Path(p).is_file()]


def _reconstruction(name, spec, required, run_commands, root, log):
    missing = _missing(required)
    if not missing:
        return "present"
    if spec.get("command") and run_commands:
        log(f"[{name}] missing {missing[0]} and {len(missing) - 1} more; running: {spec['command']}")
        subprocess.run(shlex.split(spec["command"]), cwd=root, check=True)
        missing = _missing(required)
        if not missing:
            return "reconstructed"
    raise StageError(f"[{name}] missing {', '.join(missing)}. {spec.get('how', '')}".strip())


def hair_files(asset_path, root):
    config = io.read_json(asset_path)
    resolve = lambda value: Path(value) if Path(value).is_absolute() else Path(root) / value
    return [Path(asset_path)] + [resolve(config[key]) for key in ("hair_path", "bust_path", "scalp_path") if key in config]


def run(config_path, *, stages=STAGES, force=False, run_commands=False, root=".", log=print):
    root = Path(root).resolve()
    config = io.read_json(config_path)
    record = {"config": str(config_path), "started": time.strftime("%Y-%m-%d %H:%M:%S"), "stages": {}}
    out = root / config["compose"]["out"]
    hair_asset = root / config["hair"]["asset"]
    head_dir = root / config["head"]["dir"]

    def done(name, status, **extra):
        record["stages"][name] = {"status": status, **extra}
        log(f"[{name}] {status}")

    if "hair" in stages:
        if not hair_asset.is_file():
            _reconstruction("hair", config["hair"], [hair_asset], run_commands, root, log)
        done("hair", _reconstruction("hair", config["hair"], hair_files(hair_asset, root), run_commands, root, log))
    if "head" in stages:
        done("head", _reconstruction("head", config["head"], [head_dir / name for name in HEAD_FILES], run_commands, root, log))

    if "compose" in stages:
        if (out / "asset.json").is_file() and not force:
            done("compose", "kept", asset=str(out / "asset.json"))
        else:
            from .compose import compose
            settings = config["compose"]
            seed = root / settings["seed"] if settings.get("seed") else None
            registration = settings.get("registration", "estimated")
            if isinstance(registration, dict):
                registration = io.read_json(root / registration["matrix_file"])["matrix"]
            started = time.time()
            path, report = compose(hair_asset, head_dir, out, root=root, registration=registration, seed=seed,
                                   body=settings.get("body", True), asset_id=settings.get("asset_id", out.name), log=log)
            done("compose", "written", asset=str(path), seconds=round(time.time() - started, 1),
                 kept_strands=report["strands"]["kept"], root_shift_median_mm=round(report["roots"]["shift_mm"]["median"], 2))

    plan_path, script_path = out / "plan.json", out / "script.json"
    if "style" in stages and "style" in config:
        if plan_path.is_file() and not force:
            done("style", "kept", plan=str(plan_path))
        else:
            from .compose import transfer
            from .model import load_asset
            source, target = load_asset(hair_asset, root), load_asset(out / "asset.json", root)
            composition = out / "composition.npz"
            strand_map = np.load(composition)["source_strand_ids"] if composition.is_file() else None
            io.save_json(plan_path, transfer(io.read_json(root / config["style"]["plan"]), source, target, strand_map))
            if config["style"].get("script"):
                io.save_json(script_path, transfer(io.read_json(root / config["style"]["script"]), source, target, strand_map))
            done("style", "written", plan=str(plan_path))

    if "film" in stages and "film" in config:
        settings = config["film"]
        film = root / settings["out"]
        if film.is_file() and not force:
            done("film", "kept", film=str(film))
        else:
            from .film.__main__ import main as film_main
            if not plan_path.is_file():
                raise StageError("[film] no plan for the composed asset; run the style stage first")
            argv = ["--asset-config", str(out / "asset.json"), "--root", str(root), "--plan", str(plan_path), "--out", str(film),
                    "--strands", str(settings.get("strands", 40000)), "--workers", str(settings.get("workers", 8))]
            if script_path.is_file():
                argv += ["--script", str(script_path)]
            if settings.get("keep_frames"):
                argv.append("--keep-frames")
            started = time.time()
            if film_main(argv) != 0:
                raise StageError("[film] rendering failed")
            done("film", "written", film=str(film), seconds=round(time.time() - started))
    record["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out.mkdir(parents=True, exist_ok=True)
    history = out / "pipeline_run.json"             # stages run earlier keep their entry; this run's replace theirs
    previous = io.read_json(history) if history.is_file() else {}
    io.save_json(history, {**record, "stages": {**previous.get("stages", {}), **record["stages"]}})
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.assemble", description="头发重建 + 头部重建 → 组合资产 → 剪发成片")
    parser.add_argument("config", help="流水线配置 JSON，见 pipelines/")
    parser.add_argument("--stages", default=",".join(STAGES), help="逗号分隔，默认全部：" + ",".join(STAGES))
    parser.add_argument("--force", action="store_true", help="重做已有输出的阶段")
    parser.add_argument("--run-commands", action="store_true", help="重建结果缺失时运行配置里的 command")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    stages = tuple(s.strip() for s in args.stages.split(",") if s.strip())
    unknown = set(stages) - set(STAGES)
    if unknown:
        parser.error(f"unknown stages: {', '.join(sorted(unknown))}")
    try:
        run(args.config, stages=stages, force=args.force, run_commands=args.run_commands, root=args.root)
    except (StageError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
