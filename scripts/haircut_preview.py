#!/usr/bin/env python
"""Render reproducible, CPU-only geometry previews of a MonoHair haircut.

This is an orthographic geometry preview, not a physically based hair renderer.
It needs only NumPy and Matplotlib; no Blender, GPU, network or API is used.
Input coordinates remain MonoHair's metres, Y-up, face towards +Z. All six
panels use the original scene bounds and the same sampled strand IDs.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np


# Screen horizontal, screen vertical, camera-facing depth in MonoHair space.
VIEWS = {
    "front": np.array(((1, 0, 0), (0, 1, 0), (0, 0, 1)), dtype=float),
    "side": np.array(((0, 0, -1), (0, 1, 0), (1, 0, 0)), dtype=float),
    "back": np.array(((-1, 0, 0), (0, 1, 0), (0, 0, -1)), dtype=float),
}
BACKGROUND = np.array((0.965, 0.958, 0.942))


def _readers():
    # Work both as `python scripts/haircut_preview.py` and an imported module.
    try:
        from .haircut_tool import read_hair, read_obj
    except ImportError:
        from haircut_tool import read_hair, read_obj
    return read_hair, read_obj


def _check_geometry(points, offsets, label):
    points = np.asarray(points)
    offsets = np.asarray(offsets)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError(f"{label}: expected finite points with shape (N, 3)")
    if (offsets.ndim != 1 or len(offsets) < 2 or offsets[0] != 0
            or offsets[-1] != len(points) or np.any(np.diff(offsets) < 0)):
        raise ValueError(f"{label}: invalid strand offsets")
    if not np.issubdtype(offsets.dtype, np.integer):
        raise ValueError(f"{label}: strand offsets must be integers")


def _segments(points, offsets, strand_ids):
    """Gather only the sampled segments, keeping all root-to-tip geometry."""
    starts = [np.arange(offsets[i], offsets[i + 1] - 1, dtype=np.int64)
              for i in strand_ids if offsets[i + 1] - offsets[i] >= 2]
    if not starts:
        return np.empty((0, 2, 3), dtype=np.float32)
    starts = np.concatenate(starts)
    return np.stack((points[starts], points[starts + 1]), axis=1)


def _mesh_image(vertices, faces, frame, resolution=720):
    """Rasterize a shaded bust and its z-buffer for true bust/hair occlusion.

    Matplotlib's 3D collections sort an entire strand collection at once. A
    small software z-buffer instead keeps hair behind the face out of view.
    """
    u0, u1, v0, v1 = frame
    width = u1 - u0
    screen = np.empty_like(vertices, dtype=float)
    screen[:, 0] = (vertices[:, 0] - u0) / width * resolution - 0.5
    screen[:, 1] = (v1 - vertices[:, 1]) / (v1 - v0) * resolution - 0.5
    screen[:, 2] = vertices[:, 2]
    depth = np.full((resolution, resolution), -np.inf)
    rgb = np.broadcast_to(BACKGROUND, (resolution, resolution, 3)).copy()
    light = np.array((-0.35, 0.65, 0.68))
    light /= np.linalg.norm(light)
    skin = np.array((0.76, 0.70, 0.62))
    for face in faces:
        p = screen[face]
        xmin = max(0, int(np.ceil(p[:, 0].min())))
        xmax = min(resolution - 1, int(np.floor(p[:, 0].max())))
        ymin = max(0, int(np.ceil(p[:, 1].min())))
        ymax = min(resolution - 1, int(np.floor(p[:, 1].max())))
        if xmin > xmax or ymin > ymax:
            continue
        a, b, c = p
        denom = ((b[1] - c[1]) * (a[0] - c[0])
                 + (c[0] - b[0]) * (a[1] - c[1]))
        if abs(denom) < 1e-12:
            continue
        yy, xx = np.mgrid[ymin:ymax + 1, xmin:xmax + 1]
        wa = ((b[1] - c[1]) * (xx - c[0])
              + (c[0] - b[0]) * (yy - c[1])) / denom
        wb = ((c[1] - a[1]) * (xx - c[0])
              + (a[0] - c[0]) * (yy - c[1])) / denom
        wc = 1.0 - wa - wb
        z = wa * a[2] + wb * b[2] + wc * c[2]
        target = depth[ymin:ymax + 1, xmin:xmax + 1]
        visible = ((wa >= -1e-9) & (wb >= -1e-9) & (wc >= -1e-9)
                   & (z > target))
        if not visible.any():
            continue
        q = vertices[face]
        normal = np.cross(q[1] - q[0], q[2] - q[0])
        magnitude = np.linalg.norm(normal)
        if magnitude <= 1e-15:
            continue
        normal /= magnitude
        if normal[2] < 0:
            normal = -normal
        shade = 0.48 + 0.52 * max(0.0, float(normal @ light))
        target[visible] = z[visible]
        rgb[ymin:ymax + 1, xmin:xmax + 1][visible] = skin * shade
    return rgb, depth


def _visible_segments(segments, frame, mesh_depth):
    """Split long edges before testing visibility against the head z-buffer."""
    if not len(segments):
        return np.empty((0, 2, 2), dtype=np.float32)
    u0, u1, v0, v1 = frame
    resolution = mesh_depth.shape[0]
    delta = segments[:, 1] - segments[:, 0]
    projected_pixels = np.linalg.norm(delta[:, :2], axis=1) / (u1 - u0) * resolution
    # At most 1.5 pixels per piece; do not let long edges cross the bust.
    pieces = np.maximum(1, np.ceil(projected_pixels / 1.5).astype(np.int64))
    owner = np.repeat(np.arange(len(segments)), pieces)
    first = np.repeat(np.cumsum(pieces) - pieces, pieces)
    local = np.arange(len(owner)) - first
    t0 = local / pieces[owner]
    t1 = (local + 1) / pieces[owner]
    start = segments[owner, 0]
    d = delta[owner]
    midpoint = start + ((t0 + t1) * 0.5)[:, None] * d
    col = np.floor((midpoint[:, 0] - u0) / (u1 - u0) * resolution).astype(np.int64)
    row = np.floor((v1 - midpoint[:, 1]) / (v1 - v0) * resolution).astype(np.int64)
    in_frame = ((col >= 0) & (col < resolution) & (row >= 0) & (row < resolution))
    visible = np.zeros(len(owner), dtype=bool)
    visible[in_frame] = (midpoint[in_frame, 2] >=
                         mesh_depth[row[in_frame], col[in_frame]] - 0.0005)
    a = start[visible, :2] + t0[visible, None] * d[visible, :2]
    b = start[visible, :2] + t1[visible, None] * d[visible, :2]
    return np.stack((a, b), axis=1)


def _panel(segments, frame, bust_rgb, bust_depth, title, sample_count, path):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.collections import LineCollection
    from matplotlib.figure import Figure

    fig = Figure(figsize=(6, 7), dpi=120, facecolor=BACKGROUND)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes((0.025, 0.09, 0.95, 0.83))
    ax.set_facecolor(BACKGROUND)
    u0, u1, v0, v1 = frame
    ax.imshow(bust_rgb, extent=(u0, u1, v0, v1), origin="upper", interpolation="nearest")
    visible = _visible_segments(segments, frame, bust_depth)
    ax.add_collection(LineCollection(visible, colors=(0.14, 0.10, 0.075, 0.55),
                                     linewidths=0.42, antialiaseds=True))
    ax.set(xlim=(u0, u1), ylim=(v0, v1), aspect="equal")
    ax.set_axis_off()
    span = u1 - u0
    bar = 0.10 if span >= 0.35 else 0.01
    x = u0 + span * 0.06
    y = v0 + span * 0.055
    ax.plot((x, x + bar), (y, y), color="#4d4944", lw=2)
    ax.text(x + bar / 2, y + span * 0.016, f"{bar * 100:g} cm",
            ha="center", va="bottom", fontsize=9, color="#4d4944")
    fig.text(0.5, 0.963, title, ha="center", va="top", fontsize=17,
             fontweight="bold", color="#292522")
    fig.text(0.5, 0.047, "Geometry preview | fixed orthographic camera and scale",
             ha="center", fontsize=9, color="#5b554e")
    fig.text(0.5, 0.023, f"Same {sample_count:,} strand IDs | no physics or material rendering",
             ha="center", fontsize=8, color="#5b554e")
    canvas.draw()
    rgba = np.asarray(canvas.buffer_rgba()).copy()
    canvas.print_png(str(path))
    fig.clear()
    return rgba


def render_comparison(before_path, after_path, bust_path, out_dir,
                      n_strands=6000, seed=7):
    """Write six fixed-camera PNGs and one 2x3 before/after comparison.

    Each strand is uniformly sampled by ID, and retains every original point;
    this never clips the hair to suggest a shorter haircut. The cutter must
    preserve strand count and order so before/after samples remain comparable.
    The full original hair+bust bounding box sets framing, not the trimmed hair.
    Returns JSON-serializable paths and sampling/framing information.
    """
    if not isinstance(n_strands, (int, np.integer)) or n_strands < 1:
        raise ValueError("n_strands must be a positive integer")
    if not isinstance(seed, (int, np.integer)) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    read_hair, read_obj = _readers()
    before, before_off = read_hair(before_path)
    after, after_off = read_hair(after_path)
    _check_geometry(before, before_off, "before")
    _check_geometry(after, after_off, "after")
    if len(before_off) != len(after_off):
        raise ValueError("Before/after strand counts differ; preserve strand IDs for a fair comparison")
    vertices, faces = read_obj(bust_path)
    vertices, faces = np.asarray(vertices), np.asarray(faces)
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not len(vertices)
            or not np.isfinite(vertices).all()):
        raise ValueError("Bust must contain finite vertices with shape (N, 3)")
    if (faces.ndim != 2 or faces.shape[1] != 3 or not len(faces)
            or not np.issubdtype(faces.dtype, np.integer)
            or faces.min() < 0 or faces.max() >= len(vertices)):
        raise ValueError("Bust must contain valid triangular faces")
    if not len(before):
        raise ValueError("Original hair is empty")
    minimum = np.minimum(before.min(axis=0), vertices.min(axis=0))
    maximum = np.maximum(before.max(axis=0), vertices.max(axis=0))
    center = (minimum + maximum) / 2
    span = max(float((maximum - minimum).max()) * 1.12, 0.01)
    # Allow only floating-point roundoff outside the original range. Quietly
    # cropping moved/lengthened geometry would make the comparison misleading.
    tolerance = max(span * 1e-5, 1e-7)
    if len(after) and (np.any(after.min(axis=0) < minimum - tolerance)
                       or np.any(after.max(axis=0) > maximum + tolerance)):
        raise ValueError("After geometry leaves the original scene bounds; cannot use fixed original framing")
    candidates = np.flatnonzero(np.diff(before_off) >= 2)
    if not len(candidates):
        raise ValueError("Original hair has no strands with at least two points")
    sample_ids = np.sort(np.random.default_rng(seed).choice(
        candidates, size=min(n_strands, len(candidates)), replace=False))
    before_segments = _segments(before, before_off, sample_ids)
    after_segments = _segments(after, after_off, sample_ids)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    panels, paths = {}, {}
    for view, basis in VIEWS.items():
        projected_center = center @ basis.T
        u, v = projected_center[:2]
        frame = (u - span / 2, u + span / 2, v - span / 2, v + span / 2)
        mesh_rgb, mesh_depth = _mesh_image(vertices @ basis.T, faces, frame)
        for state, segments in (("before", before_segments), ("after", after_segments)):
            key = f"{state}_{view}"
            path = out / f"{key}.png"
            title = f"{'Before' if state == 'before' else 'After'} haircut - {view}"
            panels[key] = _panel(segments @ basis.T, frame, mesh_rgb, mesh_depth,
                                  title, len(sample_ids), path)
            paths[key] = str(path.resolve())
    fig = Figure(figsize=(18, 14), dpi=100, facecolor=BACKGROUND)
    canvas = FigureCanvasAgg(fig)
    for row, state in enumerate(("before", "after")):
        for col, view in enumerate(VIEWS):
            ax = fig.add_axes((col / 3, (1 - row) / 2, 1 / 3, 1 / 2))
            ax.imshow(panels[f"{state}_{view}"])
            ax.set_axis_off()
    path = out / "comparison.png"
    canvas.print_png(str(path))
    fig.clear()
    paths["comparison"] = str(path.resolve())
    return {
        "paths": paths,
        "sampled_strands": int(len(sample_ids)),
        "total_strands": int(len(before_off) - 1),
        "seed": int(seed),
        "coordinate_system": "MonoHair: metres, Y-up, face +Z",
        "framing": {"original_min_m": minimum.tolist(), "original_max_m": maximum.tolist(),
                    "center_m": center.tolist(), "width_and_height_m": span},
        "preview_type": "orthographic geometry, bust occlusion, no physics or material rendering",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--before", type=Path, required=True, help="Original MonoHair .hair")
    parser.add_argument("--after", type=Path, required=True, help="Trimmed MonoHair .hair with matching strand IDs")
    parser.add_argument("--bust", type=Path, required=True, help="Matching MonoHair-space head/bust OBJ")
    parser.add_argument("--out", type=Path, required=True, help="Directory for seven preview PNGs")
    parser.add_argument("--strands", type=int, default=6000, help="Maximum uniformly sampled strands (default: 6000)")
    parser.add_argument("--seed", type=int, default=7, help="Reproducible sample seed (default: 7)")
    args = parser.parse_args(argv)
    try:
        result = render_comparison(args.before, args.after, args.bust, args.out,
                                   n_strands=args.strands, seed=args.seed)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Preview failed: {exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
