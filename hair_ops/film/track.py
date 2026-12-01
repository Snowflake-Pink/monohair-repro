"""A film scene as data for the browser's 3D player (hair_ops/web/track-player.js).

The film renderer computes every strand's motion in its vertex shader from per-strand textures and places the comb,
the hand, the scissors and the rods with one matrix each. The browser player runs the same shaders, so a track holds
exactly what the renderer reads, and nothing is rendered here:

  track.json   the manifest: timing constants, camera keys, zones, every step with its passes (where the fingers,
               the comb and the scissors are), rods, guides, texts; and where each array sits in track.bin
  track.bin    the arrays, each zlib-compressed: strand curves (64 samples per strand, int16 offsets from the root,
               delta-coded along the strand), the settled curves after styling or a perm, per-step strand state
               (the rows of four floats the shaders fetch), the bust, the prop meshes, the target's strands and the
               three-view silhouette masks (target only / prediction only / overlap) of a restyle
  bust.jpg     the head's photo texture, when it has one

    python -m hair_ops.film.track --restyle runs/restyle/NAME --out DIR [--strands 12000]
    python -m hair_ops.film.track --asset-config assets/A/asset.json --plan plan.json [--script s.json] --out DIR
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import zlib

import numpy as np

from .. import io
from . import perm as perm_film
from . import render
from . import scene as sc

FORMAT = 1
STAGES = (("before", "原来"), ("cut_only", "只剪"), ("result", "结果"))


class Writer:
    """Arrays appended to one binary file, each compressed on its own so the player can unpack them when needed."""

    def __init__(self):
        self.blobs, self.index, self.offset = [], {}, 0

    def add(self, name, array, dtype):
        array = np.ascontiguousarray(array, dtype=np.dtype(dtype).newbyteorder("<"))
        raw = zlib.compress(array.tobytes(), 6)
        self.index[name] = {"dtype": np.dtype(dtype).name, "shape": list(array.shape), "offset": self.offset, "bytes": len(raw)}
        self.blobs.append(raw)
        self.offset += len(raw)


def _numbers(values, digits=5):
    return [round(float(v), digits) for v in np.asarray(values, float).ravel()]


def _pack_curves(writer, name, curves, roots):
    """Curves as int16 offsets from their roots, delta-coded along the strand; returns metres per unit."""
    offset = np.asarray(curves, float) - np.asarray(roots, float)[:, None, :]
    scale = max(float(np.abs(offset).max()), 1e-6) / 32767
    steps = np.round(offset / scale).astype(np.int16)
    delta = steps.copy()
    delta[:, 1:] = steps[:, 1:] - steps[:, :-1]                 # int16 arithmetic wraps; the player adds it back the same way
    writer.add(name, delta, "int16")
    return scale


def _pass(p):
    return {"index": int(p.index), "start": round(float(p.start), 4), "scale": float(p.scale), "detail": bool(p.detail),
            "clipped": bool(p.clipped), "cuts": int(p.cuts), "strands": int(len(p.members)), "finger": _numbers(p.finger),
            "axis": _numbers(p.axis), "normal": _numbers(p.normal), "hair": _numbers(p.hair), "half_width": round(float(p.half_width), 5),
            "comb_path": _numbers(p.comb_path), "cut_offset": float(p.cut_offset), "root": _numbers(p.root), "fall": _numbers(p.fall),
            "lift": _numbers(p.lift), "elevation": round(float(p.elevation), 1)}


def _step(scene, step, writer):
    i = step.index
    for name, values in render.step_state(scene, step).items():
        writer.add(f"step{i}.{name}", values, "float32")
    writer.add(f"step{i}.tails", step.changed, "uint8")
    perm = getattr(step, "perm", None)
    styling = bool(perm and perm.get("styling"))
    trim = bool(getattr(step, "trim", False))
    info = {"index": i, "id": step.operation.get("id"), "type": step.operation.get("type"), "kind": step.kind,
            "beat": "styling" if styling else "perm" if step.kind == "perm" else "trim" if trim else "cut",
            "title": step.title, "phase": step.phase, "purpose": step.purpose, "technique": [list(row) for row in step.technique],
            "duration": round(float(step.duration), 4), "share": round(float(step.share_cut), 4),
            "removed_mm": round(float(step.mean_removed_mm), 1), "selected_share": round(float(step.selected.mean()), 4),
            "passes": [_pass(p) for p in step.passes], "guide": None, "perm": None}
    if step.guide:
        guide = step.guide
        info["guide"] = ({"type": "point", "at": _numbers(guide["at"])} if guide["type"] == "point" else
                         {"type": "line", "points": _numbers(guide["points"]), "closed": bool(guide["closed"])})
    if perm:
        rods = [{"pass": int(r["pass"]), "zone": r["zone"], "diameter_mm": float(r["diameter_mm"]), "radius": float(r["radius"]),
                 "axis": _numbers(r["axis"]), "side": _numbers(r["side"]), "root": _numbers(r["root"]), "direction": _numbers(r["direction"]),
                 "reach": float(r["reach"]), "start_arc": float(r["start_arc"]), "half_width": float(r["half_width"]),
                 "colour": _numbers(r["colour"]), "t_wind": float(r["t_wind"]), "wind_time": float(r["wind_time"]),
                 "t_remove": float(r["t_remove"])} for r in perm["rods"]]
        diameters = [float(op["rod_diameter_mm"]) for op in step.operation.get("operations", [])]
        info["perm"] = {"rods": rods, "process": _numbers(perm["process"]), "rinse": _numbers(perm["rinse"]),
                        "removal": float(perm["removal"]), "wound": float(perm["wound"]), "time_s": float(perm["time_s"]),
                        "styled": bool(perm.get("styled")), "styling": styling,
                        "rod_mm": [min(diameters), max(diameters)] if diameters else None}
    return info


def resample_strands(points, offsets, pick, count=sc.CURVE):
    """Strands `pick` of a packed point list at `count` evenly spaced arc lengths: curves and their lengths."""
    curves, length = np.zeros((len(pick), count, 3)), np.zeros(len(pick))
    for row, k in enumerate(pick):
        p = points[offsets[k]:offsets[k + 1]]
        arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
        length[row] = arc[-1]
        at = np.linspace(0, arc[-1], count)
        curves[row] = np.column_stack([np.interp(at, arc, p[:, j]) for j in range(3)])
    return curves, length


def target_curves(restyle, state, root=".", strands=12000, seed=7):
    """The target's strands registered onto this head (working frame), a random `strands` of them."""
    from ..target_style import TargetStyle, target_strands
    restyle = Path(restyle)
    report = io.read_json(restyle / "report.json")
    style = TargetStyle.load(restyle / "target_style.npz")
    points, offsets, _ = target_strands(report["target"], root, style.target_to_source)
    points = io.working(points, state.shift)
    usable = np.flatnonzero(np.diff(offsets) >= 2)
    if strands and len(usable) > strands:
        usable = np.sort(np.random.default_rng(seed).choice(usable, strands, replace=False))
    curves, length = resample_strands(points, offsets, usable)
    keep = length > .005
    return {"id": style.target_id, "curves": curves[keep], "length": length[keep], "total": int(len(offsets) - 1)}


def view_masks(restyle, state, root=".", log=print):
    """Front, side and top silhouettes of each stage against the target, as the report scores them: per stage and view an
    image of classes (0 nothing, 1 target only, 2 prediction only, 3 both), cropped the same way for every stage."""
    from .. import perm_shape as ps
    from ..planner.forward import keep_lengths, use_length_maps
    from ..planner.sample import from_state
    from ..restyle import VIEWS, Target, silhouettes, split
    from ..target_style import TargetStyle
    restyle = Path(restyle)
    report, plan = io.read_json(restyle / "report.json"), io.read_json(restyle / "plan.json")
    target = Target(state, TargetStyle.load(restyle / "target_style.npz"), report["target"], root)
    full = from_state(state)
    use_length_maps(plan, restyle)
    cuts, _, trims = split(plan)
    final = keep_lengths(full, trims, start=keep_lengths(full, cuts))
    points = {"before": ps.resample(full, full.length).reshape(-1, 3), "cut_only": ps.resample(full, final).reshape(-1, 3)}
    if (restyle / "result.hair").is_file():
        points["result"] = io.working(io.read_hair(restyle / "result.hair")[0], state.shift)
    stages, classes = [], {}
    for key, label in STAGES:
        if key not in points:
            continue
        views = silhouettes(points[key], target.center)
        iou = {name: float((views[name] & target.views[name]).sum() / max((views[name] | target.views[name]).sum(), 1)) for name in VIEWS}
        said = report.get(key, {}).get("iou")
        if said and max(abs(iou[name] - said[name]) for name in VIEWS) > .005:
            log(f"masks: {key} IoU {iou} differs from the report's {said}")
        stages.append({"key": key, "label": label, "iou": [round(iou[name], 3) for name in VIEWS], "iou_mean": round(float(np.mean(list(iou.values()))), 3)})
        classes[key] = {name: target.views[name].astype(np.uint8) + 2 * views[name].astype(np.uint8) for name in VIEWS}
    images = {}
    for index, name in enumerate(VIEWS):
        used = np.any([classes[s["key"]][name] > 0 for s in stages], axis=0)
        rows, cols = np.flatnonzero(used.any(1)), np.flatnonzero(used.any(0))
        r0, r1 = max(rows[0] - 6, 0), min(rows[-1] + 7, used.shape[0])
        c0, c1 = max(cols[0] - 6, 0), min(cols[-1] + 7, used.shape[1])
        for s in stages:                                  # first axis runs right, second up: transpose and flip to image rows
            images[(s["key"], index)] = classes[s["key"]][name][r0:r1, c0:c1].T[::-1]
    return {"views": list(VIEWS), "stages": stages, "pixel_mm": 2.}, images


def export(scene, out, *, target=None, masks=None, meta=None, texture_size=2048):
    """Write track.json, track.bin (and bust.jpg) for `scene` into the folder `out`; returns the manifest."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    sample, writer = scene.sample, Writer()
    n = sample.count
    writer.add("root", np.c_[sample.roots, np.random.default_rng(11).random(n)], "float32")       # xyz and the strand's seed
    writer.add("length", sample.length, "float32")
    curve_scale = _pack_curves(writer, "curve", scene.curves, sample.roots)
    post_scale = None
    if scene.post_curves is not None:
        post_scale = _pack_curves(writer, "post", scene.post_curves, sample.roots)
        writer.add("permed", scene.permed, "uint8")
        writer.add("post_length", render.post_length(scene), "float32")
    writer.add("final_keep", scene.final_keep, "float32")
    zone_of = np.full(n, 255, np.uint8)
    zones = []
    for k, zone in enumerate(scene.zones):
        zone_of[zone.mask] = k
        if zone.mask.any():
            roots = sample.roots[zone.mask]
            anchor = roots.mean(0) + render.unit(roots.mean(0) - scene.head_center) * .06
        else:
            anchor = scene.head
        zones.append({"name": zone.name, "color": _numbers(zone.color), "share": round(float(zone.mask.mean()), 4), "anchor": _numbers(anchor)})
    writer.add("zone", zone_of, "uint8")
    steps = [_step(scene, step, writer) for step in scene.steps]

    bust = {"texture": None, "uv": False}
    writer.add("bust.v", scene.bust_v, "float32")
    writer.add("bust.n", render._vertex_normals(np.asarray(scene.bust_v, float), np.asarray(scene.bust_f)), "float32")
    writer.add("bust.f", scene.bust_f, "uint32")
    if scene.bust_uv is not None:
        from PIL import Image
        writer.add("bust.uv", scene.bust_uv, "float32")
        atlas = Image.open(scene.bust_texture).convert("RGB")
        atlas.thumbnail((texture_size, texture_size))
        atlas.save(out / "bust.jpg", quality=88)
        bust = {"texture": "bust.jpg", "uv": True}
    blade, ring = render._scissor_half()
    for name, mesh in (("hand", render.hand_mesh()), ("comb", render.comb_mesh()), ("blade", blade), ("ring", ring), ("rod", render.rod_mesh())):
        writer.add(f"prop.{name}", mesh, "float32")           # rows of position and normal

    manifest = {
        "format": FORMAT, "asset_id": scene.asset_id, "title": scene.title, "strands": int(n), "total_strands": int(scene.total_strands),
        "curve_samples": sc.CURVE, "curve_scale": curve_scale, "post_scale": post_scale, "duration": round(float(scene.duration), 4),
        "constants": {"NEVER": sc.NEVER, "DROP": sc.DROP, "COMB": list(sc.COMB), "FINGERS": list(sc.FINGERS), "CUT": list(sc.CUT),
                      "RELEASE": sc.RELEASE, "NEXT": sc.NEXT, "FAST": sc.FAST, "STEP_INTRO": sc.STEP_INTRO, "SETTLE": sc.SETTLE,
                      "INTRO": sc.INTRO, "SECTIONS": sc.SECTIONS, "OUTRO": sc.OUTRO, "CLIP": list(sc.CLIP), "FALL": sc.FALL,
                      "WIND": list(perm_film.WIND), "UNWIND": render.UNWIND, "SCISSORS": render.SCISSORS, "LAYERS": list(render.LAYERS)},
        "colors": {"hair": list(render.HAIR_COLOR), "tint": list(render.TINT_COLOR), "guide": list(render.GUIDE_COLOR), "skin": list(render.SKIN)},
        "center": _numbers(scene.center), "radius": round(float(scene.radius), 5), "head": _numbers(scene.head),
        "head_center": _numbers(scene.head_center), "head_radii": _numbers(scene.head_radii), "floor_z": float(scene.floor_z),
        "camera_keys": [[round(float(t), 4), round(float(az), 3), round(float(el), 3), *_numbers(at), round(float(r), 5)]
                        for t, az, el, at, r in scene.camera_keys],
        "zones": zones, "steps": steps, "chapters": sc.chapters(scene), "skipped": list(scene.skipped), "bust": bust,
        "target": None, "masks": None,
    }
    shorter = scene.final_keep < sample.length - 1e-6
    manifest["summary"] = {"steps": len(scene.steps), "shorter_share": round(float(shorter.mean()), 4),
                           "removed_mm": round(float((sample.length - scene.final_keep)[shorter].mean() * 1000), 1) if shorter.any() else 0.,
                           "styled_share": round(float(scene.permed.mean()), 4) if scene.permed is not None else None,
                           "styling_only": any(s["beat"] == "styling" for s in steps),
                           "permed": any(s["beat"] == "perm" for s in steps)}
    if target is not None:
        roots = target["curves"][:, 0]
        writer.add("target.root", np.c_[roots, np.random.default_rng(12).random(len(roots))], "float32")
        writer.add("target.length", target["length"], "float32")
        manifest["target"] = {"id": target["id"], "strands": int(len(roots)), "total_strands": int(target["total"]),
                              "curve_scale": _pack_curves(writer, "target.curve", target["curves"], roots)}
    if masks is not None:
        info, images = masks
        for (stage, view), image in images.items():
            writer.add(f"mask.{stage}.{view}", image, "uint8")
        manifest["masks"] = info
    manifest.update(meta or {})
    manifest["arrays"] = writer.index
    (out / "track.bin").write_bytes(b"".join(writer.blobs))
    (out / "track.json").write_text(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return manifest


def build_restyle(restyle, *, root=".", strands=12000, log=print):
    """The scene, the target's strands and the silhouette masks of a restyle result (python -m hair_ops.restyle or the
    restyle agent's final folder)."""
    from ..model import load_asset
    from ..planner.forward import use_length_maps
    from .restyle_film import script_for
    restyle = Path(restyle)
    report, plan = io.read_json(restyle / "report.json"), io.read_json(restyle / "plan.json")
    state = load_asset(report["source"], root)
    use_length_maps(plan, restyle)
    styled = restyle / "styled_paths.npz"
    if not any(op["type"] == "perm" for op in plan["operations"]):
        report.setdefault("planning", {}).setdefault("perm", "none")
    script = script_for(plan, state, report, styled if styled.is_file() else None)
    scene = sc.build(state, plan, strands=strands or None, script=script)
    log(f"scene: {scene.sample.count:,} of {scene.total_strands:,} strands, {len(scene.steps)} steps, {scene.duration:.1f}s")
    target = target_curves(restyle, state, root, strands or 0)
    masks = view_masks(restyle, state, root, log)
    return scene, target, masks


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.film.track", description="把剪发方案导出成浏览器里的 3D 步骤演示数据")
    parser.add_argument("--restyle", help="python -m hair_ops.restyle 的输出目录（带目标发型和轮廓对照）")
    parser.add_argument("--asset-config")
    parser.add_argument("--plan")
    parser.add_argument("--script", help="分区、每步的标题、目的和分片方式（JSON）")
    parser.add_argument("--out", required=True, help="输出目录：track.json、track.bin、bust.jpg")
    parser.add_argument("--root", default=".")
    parser.add_argument("--strands", type=int, default=12000, help="演示里的发丝根数；0 表示全部")
    args = parser.parse_args(argv)
    started = time.time()
    if args.restyle:
        scene, target, masks = build_restyle(args.restyle, root=args.root, strands=args.strands)
        manifest = export(scene, args.out, target=target, masks=masks)
    else:
        if not args.asset_config or not args.plan:
            parser.error("--restyle, or --asset-config and --plan, are required")
        from ..model import load_asset
        state = load_asset(args.asset_config, args.root)
        scene = sc.build(state, io.read_json(args.plan), strands=args.strands or None, script=io.read_json(args.script) if args.script else None)
        if not scene.steps:
            raise SystemExit("这份方案里没有会改变长度的剪发步骤")
        manifest = export(scene, args.out)
    size = (Path(args.out) / "track.bin").stat().st_size / 1e6
    print(f"{args.out}: {manifest['strands']:,} strands, {len(manifest['steps'])} steps, {manifest['duration']:.1f}s, "
          f"{size:.1f} MB ({time.time() - started:.0f}s)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
