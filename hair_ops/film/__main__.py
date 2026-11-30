"""Render a plan as a film: python -m hair_ops.film --asset-config ... --plan ... --out film.mp4

The parent builds the scene once, then starts worker processes that each
render every n-th frame, and encodes the frames with ffmpeg. Frames are pure
functions of time, so workers need no coordination and a run can be resumed.
"""
from __future__ import annotations

import argparse
import os
import pickle
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from .. import io
from ..model import load_asset
from . import scene as sc


def frame_image(renderer, overlay, t):
    """One finished frame at time t."""
    scene = renderer.scene
    kind, _, local = sc.moment(scene, t)
    before = None
    if kind == "outro" and scene.steps:
        from .overlay import wipe_position
        if wipe_position(local) is not None:
            before = renderer.render(t, keep=scene.sample.length, key="original")
    image = renderer.render(t)
    return overlay.apply(image, t, before, renderer.anchors)


def render_frames(scene, frames_dir, indices, fps, size, supersample, font=None, log=None):
    from PIL import Image
    from .overlay import Overlay
    from .render import Renderer
    renderer, overlay = Renderer(scene, size[0], size[1], supersample), Overlay(scene, size, font)
    for done, index in enumerate(indices):
        path = frames_dir / f"{index:05d}.jpg"
        if path.exists():
            continue
        started = time.time()
        image = frame_image(renderer, overlay, index / fps)
        partial = path.with_suffix(".part")
        Image.fromarray(image).save(partial, "JPEG", quality=96, subsampling=0)
        partial.rename(path)
        if log:
            log(f"frame {index} ({done + 1}/{len(indices)}) {time.time() - started:.1f}s on {renderer.info}")


def encode(frames_dir, out, fps, crf=17):
    import imageio_ffmpeg
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames_dir / "%05d.jpg"),
               "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    subprocess.run(command, check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.film", description="把剪发方案渲染成逐步过程的视频")
    parser.add_argument("--asset-config")
    parser.add_argument("--plan")
    parser.add_argument("--script", help="分区、每步的标题、目的和分片方式（JSON）；不给则按方案自动生成")
    parser.add_argument("--out", required=True, help=".mp4 路径；中间文件放在同名的 _work 目录里")
    parser.add_argument("--root", default=".")
    parser.add_argument("--strands", type=int, default=40000, help="画面里的发丝根数；0 表示全部")
    parser.add_argument("--size", default="1920x1080")
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--supersample", type=int, default=2)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--stills", help="只渲染这些时刻（秒，逗号分隔）的画面，不出视频")
    parser.add_argument("--font", help="含中文字形的字体文件")
    parser.add_argument("--keep-frames", action="store_true")
    parser.add_argument("--crf", type=int, default=17, help="H.264 质量（越大文件越小），默认 17")
    parser.add_argument("--chapters-only", action="store_true", help="只搭场景、写章节表（<out>.chapters.json），不渲染")
    parser.add_argument("--worker", help=argparse.SUPPRESS)          # "i/n": render frames i, i+n, ... of an existing scene
    args = parser.parse_args(argv)

    out = Path(args.out)
    work = out.with_name(out.stem + "_work")
    frames_dir, scene_file = work / "frames", work / "scene.pkl"
    size = tuple(int(value) for value in args.size.lower().split("x"))

    if args.worker:
        scene = pickle.loads(scene_file.read_bytes())
        offset, count = (int(value) for value in args.worker.split("/"))
        total = int(np.ceil(scene.duration * args.fps))
        render_frames(scene, frames_dir, range(offset, total, count), args.fps, size, args.supersample, args.font,
                      log=lambda line: print(f"[{offset}] {line}", flush=True))
        return 0

    if not args.asset_config or not args.plan:
        parser.error("--asset-config and --plan are required")
    started = time.time()
    state = load_asset(args.asset_config, args.root)
    scene = sc.build(state, io.read_json(args.plan), strands=args.strands or None, script=io.read_json(args.script) if args.script else None)
    if not scene.steps:
        raise SystemExit("这份方案里没有会改变长度的剪发步骤")
    total = int(np.ceil(scene.duration * args.fps))
    io.save_json(out.with_suffix(".chapters.json"), {"duration": round(scene.duration, 2), "displayed_strands": int(scene.sample.count),
                                                     "total_strands": int(scene.total_strands), "chapters": sc.chapters(scene)})
    if args.chapters_only:
        print(f"{out.with_suffix('.chapters.json')}: {len(scene.steps)} steps, {scene.duration:.2f}s", flush=True)
        return 0
    frames_dir.mkdir(parents=True, exist_ok=True)
    scene_file.write_bytes(pickle.dumps(scene, protocol=4))
    print(f"scene: {scene.sample.count:,} of {scene.total_strands:,} strands, {len(scene.steps)} steps, {scene.duration:.1f}s, "
          f"{total} frames ({time.time() - started:.0f}s)", flush=True)
    if scene.skipped:
        print("not shown (no change in length, or not a cut):", ", ".join(scene.skipped), flush=True)

    if args.stills:
        from PIL import Image
        from .overlay import Overlay
        from .render import Renderer
        renderer, overlay = Renderer(scene, size[0], size[1], args.supersample), Overlay(scene, size, args.font)
        for value in args.stills.split(","):
            path = work / f"still_{float(value):06.2f}.jpg"
            Image.fromarray(frame_image(renderer, overlay, float(value))).save(path, quality=95)
            print(path, flush=True)
        return 0

    for stale in frames_dir.glob("*"):                                 # a new scene makes old frames wrong
        stale.unlink()
    workers = max(1, min(args.workers, total))
    environment = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    environment.setdefault("LP_NUM_THREADS", "2")                      # software GL: the workers are the parallelism
    base = [sys.executable, "-m", "hair_ops.film", "--out", str(out), "--size", args.size, "--fps", str(args.fps),
            "--supersample", str(args.supersample)] + (["--font", args.font] if args.font else [])
    logs = [open(work / f"worker_{i:02d}.log", "w") for i in range(workers)]
    processes = [subprocess.Popen(base + ["--worker", f"{i}/{workers}"], stdout=logs[i], stderr=subprocess.STDOUT, env=environment)
                 for i in range(workers)]
    reported = time.time()
    while any(process.poll() is None for process in processes):
        time.sleep(2)
        if time.time() - reported > 10:
            print(f"  {len(list(frames_dir.glob('*.jpg')))}/{total} frames, {time.time() - started:.0f}s", flush=True)
            reported = time.time()
    for log in logs:
        log.close()
    failed = [i for i, process in enumerate(processes) if process.returncode]
    missing = [i for i in range(total) if not (frames_dir / f"{i:05d}.jpg").exists()]
    if failed or missing:
        raise SystemExit(f"rendering failed: workers {failed}, {len(missing)} frames missing; see {work}/worker_*.log")
    encode(frames_dir, out, args.fps, args.crf)
    print(f"{out}  {out.stat().st_size / 1e6:.1f} MB  {total} frames  {time.time() - started:.0f}s", flush=True)
    if not args.keep_frames:
        for file in frames_dir.glob("*"):
            file.unlink()
        frames_dir.rmdir()
        scene_file.unlink()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
