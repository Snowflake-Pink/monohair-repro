"""The film of a restyle: the target first, then every cut and the perm, then the result beside the target.

    python -m hair_ops.film.restyle_film --restyle runs/restyle/me_to_short_curly1 --out runs/film/me_to_short_curly1.mp4

Three parts, rendered by parallel workers into one frame sequence:

  target    the target hairstyle on this head (its reconstruction, registered here), turning slowly
  process   the plan as a procedure (hair_ops.film): sections, the cuts the planner found, the perm, before/after
  compare   result and target side by side from the same camera, going once round the head, with the numbers

`--restyle` is the output directory of `python -m hair_ops.restyle`.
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
from ..planner.families import family_of
from ..planner.sheet import step_text
from . import scene as sc

TARGET_SECONDS, COMPARE_SECONDS = 6., 12.
ZONE_COLOURS = {"fringe": (.95, .45, .65), "top": (.95, .78, .3), "left": (.55, .85, .45), "right": (.35, .75, .95), "back": (.95, .55, .25)}
DIRECTIONS = ("左", "左后", "后", "右后", "右", "右前", "前", "左前")


def _where(selection, crown_mm):
    """A few words for where a selection lies on the head."""
    words = []
    if "regions" in selection:
        words.append("、".join({"front": "前", "back": "后", "left": "左", "right": "右"}[r] for r in selection["regions"]) + "区")
    if "azimuth_deg" in selection:
        a, b = selection["azimuth_deg"]
        span = (b - a) % 360 or 360
        if span < 300:
            middle = (a + span / 2) % 360
            words.append(DIRECTIONS[int(round(middle / 45)) % 8] + ("侧" if span < 150 else "半圈"))
    if "root_height_mm" in selection:
        low, high = selection["root_height_mm"]
        top = crown_mm - high < 15
        words.append("顶部" if top and crown_mm - low < 60 else "上半部" if top else "中部" if crown_mm - low < 110 else "下部")
    return " · ".join(words) or "整头"


def _name(config_path):
    """A short name for an asset from its asset.json path (assets/ytz_head/asset.json -> ytz)."""
    name = Path(str(config_path)).parent.name
    return name[:-5] if name.endswith("_head") else name


def script_for(plan, state, report, styled=None):
    """Titles, phases and technique rows for every cut the planner found, and the perm zones as the film's sections."""
    crown = float(state.roots[:, 2].max()) * 1000
    perm = any(op["type"] == "perm" for op in plan["operations"])
    steps = {}
    cut_records = {s["id"]: s for s in report["planning"]["cut_fit"]["steps"]}
    for op in plan["operations"]:
        if op["type"] == "perm":
            continue
        if op["type"] == "cut_length" and "length_map" in op:
            piece = "卷" if perm else "缕"
            steps[op["id"]] = {"title": "干剪修形", "phase": "修形",
                               "purpose": f"定型以后拿结果对照目标的三维轮廓：哪一{piece}伸出了目标的范围，就从那里剪掉。要剪掉的部分先用红色标出。",
                               "technique": [("方法", f"干剪，逐{piece}修剪"), ("依据", "超出目标头发体积的部分"), ("顺序", "从脸前开始绕头一周")]}
            continue
        family = family_of(op)
        name, how = step_text(op)
        where = _where(op.get("selection", {}), crown)
        record = cut_records.get(op["id"], {})
        heavy = record.get("mean_removed_mm", 0) > 80
        keep_note = "烫后会回缩，这里按回缩留了长度。" if perm else "这里先多留一点，吹干定型以后再干剪到目标轮廓。"
        if family.name in ("level", "plane"):
            technique = [("分片", "水平分片，自下而上"), ("角度", "0°，梳顺后自然下垂"), ("剪线", how.split("沿", 1)[-1].rstrip("。"))]
            title, purpose = "定外轮廓", "头发自然下垂，剪出这一区的外轮廓。" + keep_note
        elif family.name == "lifted":
            elevation, over = op.get("elevation_deg", 90), op.get("overdirection_deg", 0)
            sideways = abs(over) >= 30 and elevation >= 45
            technique = [("分片", "垂直分片，依次推进"), ("角度", f"方案参数：提拉 {elevation:.0f}°" + (f"、侧偏 {over:+.0f}°" if abs(over) >= 1 else "")),
                         ("引导", "剪到规划器找到的引导面")]
            title = "侧向拉出剪" if sideways else f"提拉 {elevation:.0f}°"
            purpose = "发片按规划器给的方向拉出，剪到一个引导面上：离引导面越远的发根，留得越长。" + keep_note
        elif family.name == "stationary":
            technique = [("分片", "放射状分片"), ("角度", "全部拉向一个固定点"), ("引导", "离引导点越远留得越长")]
            title, purpose = "拉向一点剪", "把这一区的发片都拉向同一点剪齐，做出由短到长的层次。" + keep_note
        else:
            technique = [("分片", "绕头一周"), ("剪法", f"每根保留 {op['length_mm']:.0f} mm")]
            title, purpose = "统一长度", f"把还长于 {op['length_mm']:.0f} mm 的头发统一剪到这个长度，收掉剩下的长发。"
        steps[op["id"]] = {"title": f"{title} · {where}", "phase": "去长度" if heavy else "修层次", "purpose": purpose, "technique": technique}
    zones = report["planning"]["zones"]
    perm_ops = [op for op in plan["operations"] if op["type"] == "perm"]
    if not perm:
        steps["styling"] = {"title": "吹干定型", "phase": "定型",
                            "purpose": "剪不能改变头发的走向，走向靠吹干定型：顺着目标发型的发流，从脸前开始绕头一周，每一区边梳边吹，从发根顺到发尾。"}
        script = {"title": f"剪发 + 吹干定型：换成 {_name(report['target'])} 的发型", "zones": [], "steps": steps}
        if styled:
            script["styled"] = str(styled)
        return script
    steps["perm"] = {"title": "烫发 + 定型", "phase": "烫发",
                     "purpose": "卷杠按目标各区的卷度选，并顺着目标的发流方向排。药水作用后冲水中和，拆杠后顺着目标发流吹干定型。"
                                if styled else "卷杠按目标发型各区的卷度选：卷越紧，卷杠越细。分区上杠，药水作用后冲水中和，拆杠出卷。烫后会回缩，所以前面的剪发已经留了长度。"}
    zone_specs = [{"name": z["name"], "selection": op["selection"], "color": ZONE_COLOURS.get(op["id"][5:], (.8, .7, .5))}
                  for op, z in zip(perm_ops, [zones[op["id"][5:]] for op in perm_ops])]
    script = {"title": "剪 + 烫成短卷发", "zones": zone_specs, "steps": steps}
    if styled:
        script["styled"] = str(styled)
    return script


def target_asset(restyle, state, work):
    """The target's strands, registered onto this head, as an asset with this head's bust and photo."""
    from ..target_style import TargetStyle, target_strands
    report = io.read_json(Path(restyle) / "report.json")
    style = TargetStyle.load(Path(restyle) / "target_style.npz")
    points, offsets, _ = target_strands(report["target"], ".", style.target_to_source)
    io.write_hair(work / "target.hair", points.astype(np.float32), offsets)
    config = dict(state.config)
    for key, name in (("bust_path", "bust"), ("scalp_path", "scalp"), ("bust_texture_path", "bust_texture")):
        if key in config:
            config[key] = str(state.inputs[name]["path"])
    config.update({"asset_id": f"{style.target_id}（目标）", "hair_path": str((work / "target.hair").resolve())})
    io.save_json(work / "target_asset.json", config)
    return work / "target_asset.json"


def _turntable(start, span, scene, duration):
    framed = scene.radius * .95
    return lambda t: (start + span * sc._ease(t / duration) if span < 300 else start + span * t / duration, 9., scene.center, framed)


def clip_frame(kind, index, fps, main, target, renderers, overlay, report, size):
    """One frame of the target clip or the comparison clip."""
    from PIL import Image, ImageDraw
    from .overlay import ACCENT, WHITE
    t = index / fps
    if kind == "target":
        renderer = renderers["target"]
        renderer.camera = _turntable(235., 70., main, TARGET_SECONDS)
        image = renderer.render(0., keep=target.sample.length, key="target").astype(np.float32)
        image *= overlay.vignette * (1 - overlay.scrim)
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        show = min(sc._ease(t / .7), sc._ease((TARGET_SECONDS - t) / .5))
        no_perm = "perm" in report["planning"]
        row = overlay._heading(draw, 112, 200, "目标发型", f"{_name(report['target'])} 的发型" if no_perm else "短卷发", show)
        style = report["target_style"]
        lines = ([f"{_name(report['target'])} 的头发，用同样的流程从手机视频重建（MonoHair），对齐到 {_name(report['source'])} 的头上。",
                  f"接下来用剪发和吹风定型，把 {_name(report['source'])} 现在的发型变成它。"] if no_perm else
                 [f"另一份 MonoHair 重建（{_name(report['target'])}），对齐到这颗头上。",
                  "接下来用剪发、烫发和吹风定型，把现在的长卷发变成它。"])
        for line in lines:
            row = overlay._paragraph(draw, 112, row, line, 28, 560, show * .85) + 10
        row += 20
        facts = [("长度", f"中位 {style['length_mm']['p50']:.0f} mm（10%–90%：{style['length_mm']['p10']:.0f}–{style['length_mm']['p90']:.0f} mm）"
                  if "length_mm" in style else None),
                 ("卷", f"卷径约 {style['curl_radius_mm']['p50']:.0f} mm，每圈 {style['curl_pitch_mm']['p50']:.0f} mm"
                  if "curl_radius_mm" in style else None)][:1 if no_perm else 2]
        facts = [fact for fact in facts if fact[1]]                 # plans prepared before the style report was saved
        for label, body in facts:
            overlay.text(draw, (112, row + 4), label, 22, ACCENT, show * .9, spacing=2)
            row = overlay._paragraph(draw, 196, row, body, 27, 480, show * .9) + 12
        overlay.text(draw, (112, 84), "HAIR OPERATIONS", 20, ACCENT, .8, spacing=4)
    else:
        half = (size[0] // 2, size[1])
        azimuth = 250. + 360. * t / COMPARE_SECONDS
        camera = lambda _t: (azimuth, 8., main.center, main.radius * .82)
        renderers["result"].camera = renderers["target_half"].camera = camera
        left = renderers["result"].render(0., keep=main.final_keep, key="result", permed=True)
        right = renderers["target_half"].render(0., keep=target.sample.length, key="target")
        image = np.hstack((left, right)).astype(np.float32)
        image *= overlay.vignette
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        show = sc._ease(t / .6)
        draw.rectangle([half[0] - 1, 120 * overlay.k, half[0] + 1, size[1] - 150 * overlay.k], fill=(*ACCENT, int(200 * show)))
        no_perm = "perm" in report["planning"]
        overlay.text(draw, (half[0] / overlay.k - 40, 130), "结果：剪 + 定型" if no_perm else "结果：剪 + 烫 + 定型" if "without_styling" in report else "结果：剪 + 烫",
                     34, ACCENT, show, anchor="ra")
        overlay.text(draw, (half[0] / overlay.k + 40, 130), "目标", 34, WHITE, show)
        result, cut_only, before = report["result"], report["cut_only"], report["before"]
        if no_perm:
            first = (f"三视图轮廓重合度 IoU {result['iou_mean']:.2f}（原来 {before['iou_mean']:.2f}，只剪不定型 {cut_only['iou_mean']:.2f}，"
                     f"上限约 {report['ceiling']['iou_mean']:.2f}）")
        elif "without_styling" in report:
            first = (f"三视图轮廓重合度 IoU {result['iou_mean']:.2f}（原来 {before['iou_mean']:.2f}，剪 + 烫但不定型 "
                     f"{report['without_styling']['iou_mean']:.2f}，上限约 {report['ceiling']['iou_mean']:.2f}）")
        else:
            first = f"三视图轮廓重合度 IoU {result['iou_mean']:.2f}（原来 {before['iou_mean']:.2f}，只剪不烫 {cut_only['iou_mean']:.2f}）"
        lines = ([first, f"发尾高度平均差 {result['hemline_error_mm']:.0f} mm · 蓬松宽度平均差 {result['width_error_mm']:.0f} mm",
                  "结果由规划器的剪发模型和定型发流预测，不是物理仿真"] if no_perm else
                 [first,
                  f"发尾高度平均差 {result['hemline_error_mm']:.0f} mm · 蓬松宽度平均差 {result['width_error_mm']:.0f} mm · "
                  f"卷曲率 {result['curl']['result']['curvature_p50']:.0f} / {result['curl']['target']['curvature_p50']:.0f} 每米",
                  "结果由规划器的剪发模型、定型发流和烫后外观模型预测，不是物理仿真"])
        for i, line in enumerate(lines):                     # centred under the two pictures
            width = overlay.measure(line, 24 if i < 2 else 20)
            overlay.text(draw, (size[0] / overlay.k / 2 - width / 2, 1080 - 156 + 40 * i), line, 24 if i < 2 else 20, WHITE,
                         show * (.9 if i < 2 else .55))
        overlay.text(draw, (112, 84), "HAIR OPERATIONS", 20, ACCENT, .8, spacing=4)
    layer = np.asarray(layer, dtype=np.float32)
    alpha = layer[..., 3:] / 255
    return np.clip(image * (1 - alpha) + layer[..., :3] * alpha + .5, 0, 255).astype(np.uint8)


def render_clips(work, indices, fps, size, supersample, log):
    from PIL import Image
    from .overlay import Overlay
    from .render import Renderer
    main = pickle.loads((work / "scene.pkl").read_bytes())
    target = pickle.loads((work / "target_scene.pkl").read_bytes())
    report = io.read_json(work / "restyle_report.json")
    half = (size[0] // 2, size[1])
    renderers, overlay = {}, Overlay(main, size)
    n_target = int(round(TARGET_SECONDS * fps))
    for index in indices:
        kind, local = ("target", index) if index < n_target else ("compare", index - n_target)
        path = work / kind / f"{local:05d}.jpg"
        if path.exists():
            continue
        if kind == "target" and "target" not in renderers:
            renderers["target"] = Renderer(target, size[0], size[1], supersample)
        if kind == "compare" and "result" not in renderers:
            renderers["result"] = Renderer(main, half[0], half[1], supersample)
            renderers["target_half"] = Renderer(target, half[0], half[1], supersample)
        started = time.time()
        image = clip_frame(kind, local, fps, main, target, renderers, overlay, report, size)
        path.parent.mkdir(exist_ok=True)
        Image.fromarray(image).save(path.with_suffix(".part"), "JPEG", quality=96, subsampling=0)
        path.with_suffix(".part").rename(path)
        log(f"{kind} {local} {time.time() - started:.1f}s")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.film.restyle_film", description="以目标发型为终点的剪发 + 烫发成片")
    parser.add_argument("--restyle", help="python -m hair_ops.restyle 的输出目录")
    parser.add_argument("--out", required=True)
    parser.add_argument("--strands", type=int, default=80000)
    parser.add_argument("--size", default="1920x1080")
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--supersample", type=int, default=2)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--crf", type=int, default=17, help="H.264 质量（越大文件越小），默认 17")
    parser.add_argument("--chapters-only", action="store_true", help="只搭场景、写章节表（<out>.chapters.json），不渲染")
    parser.add_argument("--clip-worker", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    out = Path(args.out)
    work = out.with_name(out.stem + "_work")
    size = tuple(int(v) for v in args.size.lower().split("x"))
    n_clip = int(round((TARGET_SECONDS + COMPARE_SECONDS) * args.fps))
    if args.clip_worker:
        offset, count = (int(v) for v in args.clip_worker.split("/"))
        render_clips(work, range(offset, n_clip, count), args.fps, size, args.supersample, lambda line: print(f"[{offset}] {line}", flush=True))
        return 0
    if not args.restyle:
        parser.error("--restyle is required")
    started = time.time()
    restyle = Path(args.restyle)
    report = io.read_json(restyle / "report.json")
    state = load_asset(report["source"], ".")
    plan = io.read_json(restyle / "plan.json")
    from ..planner.forward import use_length_maps
    use_length_maps(plan, restyle)
    styled = restyle / "styled_paths.npz"
    if not any(op["type"] == "perm" for op in plan["operations"]):        # captions without a perm (also for an agent's plan)
        report.setdefault("planning", {}).setdefault("perm", "none")
    script = script_for(plan, state, report, styled if styled.is_file() else None)
    scene = sc.build(state, plan, strands=args.strands or None, script=script)
    total = int(np.ceil(scene.duration * args.fps))
    marks = [{"kind": "target", "title": "目标发型", "start": 0.}, *sc.chapters(scene, TARGET_SECONDS),
             {"kind": "compare", "title": "结果与目标", "start": round(TARGET_SECONDS + scene.duration, 2)}]
    marks[1]["title"] = "原始发型"
    io.save_json(out.with_suffix(".chapters.json"), {"duration": round(TARGET_SECONDS + scene.duration + COMPARE_SECONDS, 2),
                                                     "displayed_strands": int(scene.sample.count), "total_strands": int(scene.total_strands),
                                                     "chapters": marks})
    if args.chapters_only:
        print(f"{out.with_suffix('.chapters.json')}: {len(marks)} chapters, {TARGET_SECONDS + scene.duration + COMPARE_SECONDS:.2f}s", flush=True)
        return 0
    work.mkdir(parents=True, exist_ok=True)
    io.save_json(work / "script.json", script)
    io.save_json(work / "restyle_report.json", report)
    (work / "scene.pkl").write_bytes(pickle.dumps(scene, protocol=4))
    target_state = load_asset(target_asset(restyle, state, work), ".")
    target = sc.build(target_state, {"operations": []}, strands=args.strands or None)
    (work / "target_scene.pkl").write_bytes(pickle.dumps(target, protocol=4))
    print(f"scenes ready in {time.time() - started:.0f}s: process {scene.duration:.1f}s ({total} frames), "
          f"{len(scene.steps)} steps; clips {n_clip} frames", flush=True)

    frames = work / "frames"
    frames.mkdir(exist_ok=True)
    for stale in list(frames.glob("*")) + list((work / "target").glob("*")) + list((work / "compare").glob("*")):
        stale.unlink()
    environment = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    environment.setdefault("LP_NUM_THREADS", "2")
    main_workers = max(1, int(round(args.workers * total / (total + 2 * n_clip))))
    clip_workers = max(1, args.workers - main_workers)
    common = ["--out", str(out), "--size", args.size, "--fps", str(args.fps), "--supersample", str(args.supersample)]
    logs, processes = [], []
    for i in range(main_workers):
        logs.append(open(work / f"worker_{i:02d}.log", "w"))
        processes.append(subprocess.Popen([sys.executable, "-m", "hair_ops.film", *common, "--worker", f"{i}/{main_workers}"],
                                          stdout=logs[-1], stderr=subprocess.STDOUT, env=environment))
    for i in range(clip_workers):
        logs.append(open(work / f"clip_worker_{i:02d}.log", "w"))
        processes.append(subprocess.Popen([sys.executable, "-m", "hair_ops.film.restyle_film", *common, "--clip-worker", f"{i}/{clip_workers}"],
                                          stdout=logs[-1], stderr=subprocess.STDOUT, env=environment))
    reported = time.time()
    while any(p.poll() is None for p in processes):
        time.sleep(2)
        if time.time() - reported > 10:
            done = len(list(frames.glob("*.jpg"))) + len(list(work.glob("target/*.jpg"))) + len(list(work.glob("compare/*.jpg")))
            print(f"  {done}/{total + n_clip} frames, {time.time() - started:.0f}s", flush=True)
            reported = time.time()
    for log in logs:
        log.close()
    sequence = [*sorted((work / "target").glob("*.jpg")), *[frames / f"{i:05d}.jpg" for i in range(total)], *sorted((work / "compare").glob("*.jpg"))]
    missing = [p for p in sequence if not p.exists()]
    if any(p.returncode for p in processes) or missing or len(sequence) != total + n_clip:
        raise SystemExit(f"rendering failed: {len(missing)} frames missing; see {work}/*worker_*.log")
    joined = work / "joined"
    joined.mkdir(exist_ok=True)
    for stale in joined.glob("*"):
        stale.unlink()
    for i, path in enumerate(sequence):
        (joined / f"{i:05d}.jpg").symlink_to(path.resolve())
    from .__main__ import encode
    encode(joined, out, args.fps, args.crf)
    print(f"{out}  {out.stat().st_size / 1e6:.1f} MB  {len(sequence)} frames  {time.time() - started:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
