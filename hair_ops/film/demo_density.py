"""Build full-density browser tracks for the installed demonstration samples."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import zlib

import numpy as np

from .. import io, styling
from ..compose import register
from ..model import load_asset
from ..planner.forward import keep_lengths, use_length_maps
from ..planner.sample import from_state
from ..restyle import head_field, split, styled_paths
from ..target_style import target_strands
from . import scene, track
from .restyle_film import script_for


def stored_masks(job, manifest):
    if not manifest.get("masks"):
        return None
    masks = {}
    with (job / "track.bin").open("rb") as stream:
        for name, entry in manifest["arrays"].items():
            if name.startswith("mask."):
                _, stage, view = name.split(".")
                stream.seek(entry["offset"])
                data = zlib.decompress(stream.read(entry["bytes"]))
                masks[(stage, int(view))] = np.frombuffer(data, np.uint8).reshape(entry["shape"])
    return manifest["masks"], masks


def rebuild_planner(job, root, work):
    report = io.read_json(job / "report.json")
    plan = io.read_json(job / "plan.json")
    state = load_asset(root / report["source"], root)
    use_length_maps(plan, job)

    target_config = root / report["target"]
    target_asset = io.read_json(target_config)
    target_v, target_f = io.read_obj(root / target_asset["bust_path"])
    matrix, _ = register(target_v, target_f, io.native(state.bust_v, state.shift), state.bust_f)
    points, offsets, _ = target_strands(target_config, root, matrix)
    points = io.working(points, state.shift)
    full = from_state(state)
    print(f"  定型发流：{full.count:,} 根", flush=True)
    paths, _, reach = styled_paths(SimpleNamespace(points=points, offsets=offsets), full, head_field(state))
    cuts, _, _ = split(plan)
    keep = keep_lengths(full, cuts)
    styled = work / "styled_paths.npz"
    np.savez(styled, strand_ids=full.ids, keep_length_m=keep,
             paths=styling.resample_paths(paths, np.minimum(keep, reach)).astype(np.float32))
    del paths, full
    result = scene.build(state, plan, script=script_for(plan, state, report, styled))
    usable = np.flatnonzero(np.diff(offsets) >= 2)
    curves, length = track.resample_strands(points, offsets, usable)
    keep = length > .005
    return result, {"id": target_asset["asset_id"], "curves": curves[keep], "length": length[keep], "total": len(offsets) - 1}


def build_demo(root, spec):
    key = spec["key"]
    job = root / "demos/restyle" / key / ("plan" if spec.get("restyle") else "track")
    original = io.read_json(job / "track.json")
    job_id = io.read_json(job / "state.json")["id"]
    out = root / "runs/demo-density" / job_id
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        print(f"{key}: 已有全量轨道", flush=True)
        return
    print(f"{key}: 生成全量轨道", flush=True)
    with TemporaryDirectory(prefix=job_id + "-", dir=out.parent) as temp:
        work = Path(temp)
        full_result = root / spec["restyle"] if spec.get("restyle") else None
        if full_result and all((full_result / name).is_file() for name in ("target_style.npz", "styled_paths.npz")):
            result, target, _ = track.build_restyle(full_result, root=root, strands=0)
        elif full_result:
            result, target = rebuild_planner(job, root, work)
        else:
            state = load_asset(root / spec["asset_config"], root)
            result = scene.build(state, io.read_json(job / "plan.json"), script=io.read_json(root / spec["script"]))
            target = None
        if result.total_strands != original["total_strands"]:
            raise ValueError(f"{key}: 原始发丝文件和样例轨道的总数不一致")
        data = work / "track"
        manifest = track.export(result, data, target=target, masks=stored_masks(job, original))
        data.rename(out)
        print(f"{key}: {manifest['strands']:,} / {manifest['total_strands']:,} 根", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--only", action="append", default=[])
    args = parser.parse_args()
    root = args.root.resolve()
    specs = io.read_json(root / "examples/restyle_demos.json")["demos"]
    failures = []
    for spec in specs:
        if not args.only or spec["key"] in args.only:
            try:
                build_demo(root, spec)
            except (OSError, ValueError, AttributeError) as error:
                failures.append(spec["key"])
                print(f"{spec['key']}: {error}", flush=True)
    if failures:
        raise SystemExit("无法生成：" + ", ".join(failures))


if __name__ == "__main__":
    main()
