"""Put a reconstructed head into a reconstructed hairstyle.

    python -m hair_ops.compose --hair assets/big_wavy1/asset.json \\
        --head integrations/photo_head/outputs/me_anatomical_head --out assets/me_big_wavy1 --body

Inputs, both in MonoHair's native frame (metres, Y up, face towards +Z):
  hair  an asset.json from hair reconstruction: the strands, the bust they were reconstructed on and its scalp
  head  a directory from head reconstruction: head.obj with a UV for every face corner, scalp.obj (where hair
        grows) and head_texture.png

The head is brought into the hair's frame, not the other way round: the strands and the bust's shoulders keep
the pose they were reconstructed in, so long hair still rests on the shoulders it was draped over.

  1 register the head to the bust (similarity: rotation, uniform scale, translation), estimated by symmetric
    trimmed ICP on the upper head, or taken from a matrix or a teammate's registration record
  2 keep the strands whose root lies on the hair asset's scalp (drops floating fragments)
  3 seat every root on the head's scalp; the shift fades out along the strand over `fade_m`
  4 push hair that ends up inside the head back out, using a signed distance field of the head
  5 optionally keep the hair asset's bust below the head as neck and shoulders

Steps 2-4 follow the teammate's integrations/photo_head/video_colmap/transplant_team_hair.py, generalised to any
head and hair pair. The output is a regular asset directory for the workbench, the planner and the film.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from scipy.ndimage import map_coordinates
from scipy.spatial import cKDTree

from . import io
from .geometry import unit

ROOT_GAP = .00015          # roots sit this far above the scalp
STRIP = 16                 # rows added to the texture atlas for faces without a photo (the shoulders)


# ---- meshes --------------------------------------------------------------------------------------------------

def read_obj_uv(path):
    """Vertices, triangles, UVs and per-corner UV indices (-1 where a corner has none). Polygons are fanned."""
    vertices, uv, faces, corners = [], [], [], []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        fields = line.split("#", 1)[0].split()
        if not fields:
            continue
        if fields[0] == "v":
            vertices.append([float(x) for x in fields[1:4]])
        elif fields[0] == "vt":
            uv.append([float(x) for x in fields[1:3]])
        elif fields[0] == "f":
            ids = []
            for token in fields[1:]:
                parts = token.split("/")
                v = int(parts[0])
                t = int(parts[1]) if len(parts) > 1 and parts[1] else 0
                ids.append((v - 1 if v > 0 else len(vertices) + v, (t - 1 if t > 0 else len(uv) + t) if t else -1))
            for i in range(1, len(ids) - 1):
                faces.append([ids[0][0], ids[i][0], ids[i + 1][0]])
                corners.append([ids[0][1], ids[i][1], ids[i + 1][1]])
    v, f = np.asarray(vertices, float), np.asarray(faces, np.int64)
    if not len(v) or not len(f) or f.min() < 0 or f.max() >= len(v):
        raise ValueError(f"invalid or empty mesh: {path}")
    return v, f, np.asarray(uv, float).reshape(-1, 2), np.asarray(corners, np.int64)


def write_obj(path, vertices, faces, uv=None, corners=None, material=None):
    lines = [f"mtllib {material}.mtl\nusemtl {material}\n"] if material else []
    lines += [f"v {x:.9f} {y:.9f} {z:.9f}\n" for x, y, z in vertices]
    if uv is not None:
        lines += [f"vt {a:.8f} {b:.8f}\n" for a, b in uv]
        lines += [f"f {a + 1}/{p + 1} {b + 1}/{q + 1} {c + 1}/{r + 1}\n" for (a, b, c), (p, q, r) in zip(faces, corners)]
    else:
        lines += [f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in faces]
    Path(path).write_text("".join(lines), encoding="utf-8")


def transform(points, matrix):
    return np.asarray(points, float) @ matrix[:3, :3].T + matrix[:3, 3]


def similarity(source, target):
    """Least-squares rotation, uniform scale and translation taking source points onto target points (Umeyama)."""
    mu_s, mu_t = source.mean(0), target.mean(0)
    s, t = source - mu_s, target - mu_t
    u, singular, vt = np.linalg.svd(t.T @ s / len(s))
    signs = np.array([1., 1., np.sign(np.linalg.det(u @ vt))])
    rotation = u @ np.diag(signs) @ vt
    scale = (singular * signs).sum() / (s * s).sum() * len(s)
    matrix = np.eye(4)
    matrix[:3, :3] = scale * rotation
    matrix[:3, 3] = mu_t - scale * rotation @ mu_s
    return matrix


def describe_similarity(matrix):
    linear = matrix[:3, :3]
    scale = float(np.cbrt(np.linalg.det(linear)))
    angle = float(np.degrees(np.arccos(np.clip((np.trace(linear / scale) - 1) / 2, -1, 1))))
    return {"scale": scale, "rotation_deg": angle, "translation_m": matrix[:3, 3].tolist()}


def closest_on_triangles(p, a, b, c):
    """Closest point to each p on triangle (a, b, c), row by row (Ericson, Real-Time Collision Detection 5.1.5)."""
    dot = lambda x, y: np.einsum("...i,...i->...", x, y)
    ab, ac, ap, bp, cp = b - a, c - a, p - a, p - b, p - c
    d1, d2, d3, d4, d5, d6 = dot(ab, ap), dot(ac, ap), dot(ab, bp), dot(ac, bp), dot(ab, cp), dot(ac, cp)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    total = va + vb + vc
    total = np.where(np.abs(total) < 1e-30, 1e-30, total)
    out = a + ab * (vb / total)[..., None] + ac * (vc / total)[..., None]
    done = np.zeros(np.broadcast_shapes(p.shape, a.shape)[:-1], bool)

    def take(mask, value):
        nonlocal out, done
        mask = mask & ~done
        out = np.where(mask[..., None], value, out)
        done |= mask

    safe = lambda x: np.where(np.abs(x) < 1e-30, 1e-30, x)
    take((d1 <= 0) & (d2 <= 0), a)
    take((d3 >= 0) & (d4 <= d3), b)
    take((vc <= 0) & (d1 >= 0) & (d3 <= 0), a + ab * (d1 / safe(d1 - d3))[..., None])
    take((d6 >= 0) & (d5 <= d6), c)
    take((vb <= 0) & (d2 >= 0) & (d6 <= 0), a + ac * (d2 / safe(d2 - d6))[..., None])
    take((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0), b + (c - b) * ((d4 - d3) / safe((d4 - d3) + (d5 - d6)))[..., None])
    return out


class Surface:
    """Exact closest points on a triangle mesh, searching the triangles with the nearest centroids."""

    def __init__(self, vertices, faces, candidates=10):
        self.v, self.f, self.k = np.asarray(vertices, float), np.asarray(faces), candidates
        self.tri = self.v[self.f]
        self.tree = cKDTree(self.tri.mean(1))
        normal = np.cross(self.tri[:, 1] - self.tri[:, 0], self.tri[:, 2] - self.tri[:, 0])
        self.face_normals = unit(normal, [0, 1., 0])
        self.vertex_normals = np.zeros_like(self.v)
        for k in range(3):
            np.add.at(self.vertex_normals, self.f[:, k], normal)
        self.vertex_normals = unit(self.vertex_normals, [0, 1., 0])

    def nearest(self, points, chunk=50000):
        """Closest points, their triangles and barycentric weights."""
        points = np.asarray(points, float)
        out, faces = np.empty_like(points), np.empty(len(points), np.int64)
        for start in range(0, len(points), chunk):
            p = points[start:start + chunk]
            _, ids = self.tree.query(p, k=self.k)
            tri = self.tri[ids]
            near = closest_on_triangles(p[:, None, :], tri[..., 0, :], tri[..., 1, :], tri[..., 2, :])
            best = np.argmin(((near - p[:, None, :]) ** 2).sum(-1), axis=1)
            rows = np.arange(len(p))
            out[start:start + chunk], faces[start:start + chunk] = near[rows, best], ids[rows, best]
        return out, faces, self.barycentric(out, faces)

    def barycentric(self, points, faces):
        a, b, c = self.tri[faces, 0], self.tri[faces, 1], self.tri[faces, 2]
        v0, v1, v2 = b - a, c - a, points - a
        d00, d01, d11 = (v0 * v0).sum(1), (v0 * v1).sum(1), (v1 * v1).sum(1)
        d20, d21 = (v2 * v0).sum(1), (v2 * v1).sum(1)
        denom = np.where(np.abs(d00 * d11 - d01 * d01) < 1e-30, 1e-30, d00 * d11 - d01 * d01)
        v, w = (d11 * d20 - d01 * d21) / denom, (d00 * d21 - d01 * d20) / denom
        return np.column_stack((1 - v - w, v, w))

    def smooth_normals(self, faces, bary):
        return unit((self.vertex_normals[self.f[faces]] * bary[..., None]).sum(1), [0, 1., 0])


def signed_distance_grid(surface, margin=.03, step=.002):
    """Signed distance (negative inside) on a regular grid around a closed, outward-wound mesh."""
    low, high = surface.v.min(0) - margin, surface.v.max(0) + margin
    shape = np.ceil((high - low) / step).astype(int) + 1
    axes = [low[k] + step * np.arange(shape[k]) for k in range(3)]
    grid = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
    near, faces, bary = surface.nearest(grid)
    tri = surface.tri
    volume = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6
    orientation = 1. if volume >= 0 else -1.                  # meshes wound inside out still get negative inside
    sign = np.sign(((grid - near) * surface.smooth_normals(faces, bary)).sum(1)) * orientation
    sign[sign == 0] = 1
    distance = (np.linalg.norm(grid - near, axis=1) * sign).reshape(shape)
    return {"low": low, "step": step, "values": distance, "gradient": np.stack(np.gradient(distance, step), -1)}


def sample_grid(field, points, values="values"):
    coords = ((points - field["low"]) / field["step"]).T
    data = field[values]
    if data.ndim == 3:
        return map_coordinates(data, coords, order=1, mode="nearest")
    return np.column_stack([map_coordinates(data[..., k], coords, order=1, mode="nearest") for k in range(3)])


# ---- registration --------------------------------------------------------------------------------------------

def _vertex_normals(vertices, faces):
    normals = np.zeros_like(vertices)
    face = np.cross(vertices[faces[:, 1]] - vertices[faces[:, 0]], vertices[faces[:, 2]] - vertices[faces[:, 0]])
    for k in range(3):
        np.add.at(normals, faces[:, k], face)
    return unit(normals, [0, 1., 0])


def _rotation(omega):
    angle = np.linalg.norm(omega)
    if angle < 1e-12:
        return np.eye(3)
    k = omega / angle
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(angle) * K + (1 - np.cos(angle)) * K @ K


def register(head_v, head_f, bust_v, bust_f, *, head_band=.17, bust_band=.20, iterations=120, keep=.8):
    """Head to bust: symmetric, trimmed point-to-plane ICP with a similarity, started from the tops of the two heads.

    Point-to-plane lets the surfaces slide into place, so rotation is found on smooth, nearly round heads where
    point-to-point ICP stalls.
    """
    head_n, bust_n = _vertex_normals(head_v, head_f), _vertex_normals(bust_v, bust_f)
    pick_h, pick_b = head_v[:, 1] > head_v[:, 1].max() - head_band, bust_v[:, 1] > bust_v[:, 1].max() - bust_band
    head, head_n, bust, bust_n = head_v[pick_h], head_n[pick_h], bust_v[pick_b], bust_n[pick_b]
    scale = np.ptp(bust[:, 0]) / np.ptp(head[:, 0])
    matrix = np.eye(4)
    matrix[:3, :3] *= scale
    top_head = np.array([np.median(head[:, 0]), head[:, 1].max(), np.median(head[:, 2])])
    top_bust = np.array([np.median(bust[:, 0]), bust[:, 1].max(), np.median(bust[:, 2])])
    matrix[:3, 3] = top_bust - scale * top_head
    bust_tree = cKDTree(bust)
    for _ in range(iterations):
        moved = transform(head, matrix)
        moved_n = unit(head_n @ matrix[:3, :3].T, [0, 1., 0])
        d1, i1 = bust_tree.query(moved)
        d2, i2 = cKDTree(moved).query(bust)
        a1, a2 = d1 <= np.quantile(d1, keep), d2 <= np.quantile(d2, keep)
        # pairs (moving point p, fixed point q, normal n): head points against bust normals, and bust points against
        # head normals (the head moves, so those residuals change sign)
        p = np.vstack((moved[a1], moved[i2[a2]]))
        q = np.vstack((bust[i1[a1]], bust[a2]))
        n = np.vstack((bust_n[i1[a1]], moved_n[i2[a2]]))
        centre = p.mean(0)
        r = p - centre
        rows = np.column_stack((np.cross(r, n), (r * n).sum(1), n))
        rhs = -((p - q) * n).sum(1)
        x, *_ = np.linalg.lstsq(rows, rhs, rcond=None)
        update = np.eye(4)
        update[:3, :3] = (1 + x[3]) * _rotation(x[:3])
        update[:3, 3] = centre + x[4:] - update[:3, :3] @ centre
        matrix = update @ matrix
        if np.abs(x).max() < 1e-8:
            break
    moved = transform(head, matrix)
    d1, _ = bust_tree.query(moved)
    d2, _ = cKDTree(moved).query(bust)
    rmse = float(np.sqrt(np.mean(np.r_[d1[d1 <= np.quantile(d1, keep)], d2[d2 <= np.quantile(d2, keep)]] ** 2)))
    return matrix, rmse


# ---- composition ---------------------------------------------------------------------------------------------

def compose(hair_asset, head_dir, out, *, root=".", registration="estimated", seed=None, body=True, root_threshold=.008,
            fade_m=.12, clearance=.001, passes=3, asset_id=None, log=print):
    """Write the composed asset to `out`; returns its asset.json path and the report.

    registration: "estimated" (ICP), "seed" (the teammate's record in `seed`, inverted) or a 4x4 head-to-hair matrix.
    A seed given with another registration is only compared against.
    """
    root, out, head_dir = Path(root).resolve(), Path(out), Path(head_dir)
    config = io.read_json(hair_asset)
    resolve = lambda value: Path(value) if Path(value).is_absolute() else root / value
    hair_path, bust_path, scalp_path = (resolve(config[key]) for key in ("hair_path", "bust_path", "scalp_path"))
    head_paths = {name: head_dir / name for name in ("head.obj", "scalp.obj", "head_texture.png")}
    for path in [hair_path, bust_path, scalp_path, *head_paths.values()]:
        if not path.is_file():
            raise FileNotFoundError(path)
    rel = lambda path: str(Path(path).resolve().relative_to(root)) if Path(path).resolve().is_relative_to(root) else str(Path(path).resolve())
    report = {"inputs": {"hair_asset": rel(hair_asset), "head": rel(head_dir),
                         "sha256": {rel(p): io.digest(p) for p in [hair_path, bust_path, scalp_path, *head_paths.values()]}}}

    head_v, head_f, head_uv, head_corners = read_obj_uv(head_paths["head.obj"])
    if (head_corners < 0).any():
        raise ValueError("the head needs a UV for every face corner")
    scalp_v, scalp_f, _, _ = read_obj_uv(head_paths["scalp.obj"])
    bust_v, bust_f = io.read_obj(bust_path)
    source_scalp_v, source_scalp_f = io.read_obj(scalp_path)

    # 1 registration
    estimated, rmse = register(head_v, head_f, bust_v, bust_f)
    report["registration"] = {"estimated": {**describe_similarity(estimated), "icp_rmse_m": rmse, "matrix": estimated.tolist()}}
    if seed is not None:
        recorded = np.linalg.inv(np.asarray(io.read_json(seed)["global_wig_to_head"], float))
        moved_e, moved_r = transform(head_v, estimated), transform(head_v, recorded)
        report["registration"]["teammate_record"] = {**describe_similarity(recorded), "matrix": recorded.tolist(),
                                                     "head_vertex_difference_mm": {"median": float(np.median(np.linalg.norm(moved_e - moved_r, axis=1)) * 1000),
                                                                                   "max": float(np.linalg.norm(moved_e - moved_r, axis=1).max() * 1000)}}
    if isinstance(registration, str) and registration == "seed":
        if seed is None:
            raise ValueError("registration 'seed' needs the teammate's record")
        matrix, used = recorded, "teammate_record"
    elif isinstance(registration, str):
        matrix, used = estimated, "estimated"
    else:
        matrix, used = np.asarray(registration, float), "given"
    if np.linalg.det(matrix[:3, :3]) <= 0:
        raise ValueError("registration must not mirror")
    report["registration"]["used"] = used
    log(f"registration ({used}): {describe_similarity(matrix)}, ICP rmse {rmse * 1000:.1f} mm")
    head_v, scalp_v = transform(head_v, matrix), transform(scalp_v, matrix)
    head, scalp = Surface(head_v, head_f), Surface(scalp_v, scalp_f)

    # 2 rooted strands only
    points, offsets = io.read_hair(hair_path)
    counts = np.diff(offsets)
    usable = counts >= 2
    roots = points[offsets[:-1][usable]]
    source_scalp = Surface(source_scalp_v, source_scalp_f)
    near, _, _ = source_scalp.nearest(roots)
    rooted = np.zeros(len(counts), bool)
    rooted[np.flatnonzero(usable)] = np.linalg.norm(near - roots, axis=1) <= root_threshold
    keep_points = np.repeat(rooted, counts)
    points, counts = points[keep_points].astype(float), counts[rooted]
    offsets = np.r_[0, np.cumsum(counts)]
    owner = np.repeat(np.arange(len(counts)), counts)
    log(f"strands: {len(rooted):,} in, {int(rooted.sum()):,} rooted on the source scalp, {int((~rooted).sum()):,} dropped")

    # 3 seat the roots on the new scalp, fading the shift along each strand
    roots = points[offsets[:-1]]
    on_scalp, faces, bary = scalp.nearest(roots)
    normals = scalp.smooth_normals(faces, bary)
    outward = np.sign(((on_scalp - head_v.mean(0)) * normals).sum(1, keepdims=True))
    seated = on_scalp + normals * np.where(outward == 0, 1, outward) * ROOT_GAP
    shift = seated - roots
    segment = np.linalg.norm(np.diff(points, axis=0), axis=1)
    segment[offsets[1:-1] - 1] = 0
    arc = np.r_[0, np.cumsum(segment)]
    arc -= arc[offsets[:-1]][owner]
    points += shift[owner] * np.exp(-arc / fade_m)[:, None]
    points[offsets[:-1]] = seated
    log(f"roots moved: median {np.median(np.linalg.norm(shift, axis=1)) * 1000:.1f} mm, max {np.linalg.norm(shift, axis=1).max() * 1000:.1f} mm")

    # 4 keep the hair outside the head
    field = signed_distance_grid(head)
    box_low, box_high = field["low"], field["low"] + field["step"] * (np.array(field["values"].shape) - 1)
    repaired = []
    for _ in range(passes):
        near_head = np.flatnonzero(np.all((points > box_low) & (points < box_high), axis=1))
        near_head = near_head[arc[near_head] > 0]
        distance = sample_grid(field, points[near_head])
        inside = distance < clearance
        moved = np.zeros_like(points)
        if inside.any():
            ids = near_head[inside]
            direction = unit(sample_grid(field, points[ids], "gradient"), [0, 1., 0])
            moved[ids] = direction * (clearance - distance[inside])[:, None]
            for _ in range(3):                       # spread along the strand so it bends instead of kinking
                same = owner[1:] == owner[:-1]
                spread = moved.copy()
                spread[1:] += np.where(same[:, None], moved[:-1], 0) * .5
                spread[:-1] += np.where(same[:, None], moved[1:], 0) * .5
                moved = spread / (1 + np.r_[0, same] * .5 + np.r_[same, 0] * .5)[:, None]
            moved[offsets[:-1]] = 0
            points += moved
        repaired.append(int(inside.sum()))
        if not inside.any():
            break
    final_near = np.flatnonzero(np.all((points > box_low) & (points < box_high), axis=1))
    final_near = final_near[arc[final_near] > .003]
    final = sample_grid(field, points[final_near])
    log(f"clearance passes: {repaired}; hair points inside the head after: {int((final < 0).sum())}")

    # 5 the bust below the head becomes neck and shoulders
    body_v, body_f = np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    if body:
        cut = head_v[:, 1].min() + .02
        lower = bust_v[bust_f].max(axis=1)[:, 1] < cut
        used_v, inverse = np.unique(bust_f[lower], return_inverse=True)
        body_v, body_f = bust_v[used_v], inverse.reshape(-1, 3)
        log(f"shoulders: {len(body_f):,} triangles of the bust below {cut * 1000:.0f} mm")

    # write
    out.mkdir(parents=True, exist_ok=True)
    io.write_hair(out / "hair.hair", points.astype(np.float32), offsets)
    from PIL import Image
    atlas = Image.open(head_paths["head_texture.png"]).convert("RGB")
    width, height = atlas.size
    texture = Image.new("RGB", (width, height + STRIP), (150, 147, 143))
    texture.paste(atlas, (0, STRIP))                         # the new strip is on top: v of the photo shrinks
    texture.save(out / "bust_texture.png", optimize=False)
    uv = head_uv * [1, height / (height + STRIP)]
    grey = len(uv)
    uv = np.vstack((uv, [[.5, 1 - .5 * STRIP / (height + STRIP)]]))
    vertices = np.vstack((head_v, body_v))
    faces = np.vstack((head_f, body_f + len(head_v)))
    corners = np.vstack((head_corners, np.full((len(body_f), 3), grey)))
    write_obj(out / "bust.obj", vertices, faces, uv, corners)
    write_obj(out / "scalp.obj", scalp_v, scalp_f)
    np.savez_compressed(out / "composition.npz", source_strand_ids=np.flatnonzero(rooted), head_to_hair=matrix,
                        root_shift=shift.astype(np.float32), body_triangles=len(body_f), head_triangles=len(head_f))
    asset_id = asset_id or out.name
    report.update({
        "strands": {"source": int(len(rooted)), "kept": int(rooted.sum()), "dropped_unrooted": int((~rooted).sum()),
                    "root_threshold_m": root_threshold},
        "roots": {"shift_mm": {"median": float(np.median(np.linalg.norm(shift, axis=1)) * 1000), "p95": float(np.quantile(np.linalg.norm(shift, axis=1), .95) * 1000),
                               "max": float(np.linalg.norm(shift, axis=1).max() * 1000)}, "fade_m": fade_m},
        "clearance": {"target_m": clearance, "points_moved_per_pass": repaired, "checked_points": int(len(final_near)),
                      "inside_after": int((final < 0).sum()), "min_signed_distance_mm": float(final.min() * 1000) if len(final) else None,
                      "method": "2 mm signed distance grid of the head; not an exhaustive segment test, no strand-strand contact"},
        "body": {"from": "hair asset bust below the head" if body else None, "triangles": int(len(body_f))},
        "note": "The hairstyle is a reconstruction of a different head; it is fitted to this head, not reconstructed from it.",
    })
    io.save_json(out / "report.json", report)
    asset = {"schema_version": "1.0", "asset_id": asset_id, "input_units": "m", "input_coordinate_system": "monohair_y_up",
             "point_order": "root_to_tip", "working_coordinate_system": "blender_z_up_centered_v1",
             "hair_path": rel(out / "hair.hair"), "bust_path": rel(out / "bust.obj"), "scalp_path": rel(out / "scalp.obj"),
             "bust_texture_path": rel(out / "bust_texture.png"),
             "composition": {"hair_asset": rel(hair_asset), "head": rel(head_dir), "registration": used, "report": rel(out / "report.json")}}
    io.save_json(out / "asset.json", asset)
    return out / "asset.json", report


def transfer(spec, source, target, strand_map=None):
    """Re-express a plan, or a film script's zones, made for `source` on `target`: an asset composed from the same hair.

    Both share the hair's native frame, so working coordinates differ only by the centring shift. Guide points and
    root heights move with it, cuts placed below the nose keep the same absolute height, and strand IDs follow the
    composition's map (`source_strand_ids`); strands that were dropped leave the selection.
    """
    import copy
    spec = copy.deepcopy(spec)
    delta = (np.asarray(source.shift) - np.asarray(target.shift)) * 1000         # mm: target = source + delta
    new_id = None if strand_map is None else {int(old): new for new, old in enumerate(strand_map)}

    def selection(sel):
        if "root_height_mm" in sel:
            sel["root_height_mm"] = [float(v + delta[2]) for v in sel["root_height_mm"]]
        if "strand_ids" in sel:
            if new_id is None:
                raise ValueError("strand IDs need the composition's strand map")
            sel["strand_ids"] = [new_id[i] for i in sel["strand_ids"] if i in new_id]
        for stamp in sel.get("root_brush", ()):
            stamp["center_mm"] = [float(v + d) for v, d in zip(stamp["center_mm"], delta)]
        return sel

    for operation in spec.get("operations", ()):
        selection(operation.setdefault("selection", {}))
        if not operation["selection"]:
            del operation["selection"]
        guide = operation.get("guide")
        if guide and "point_mm" in guide:
            guide["point_mm"] = [float(v + d) for v, d in zip(guide["point_mm"], delta)]
        if "height_below_nose_mm" in operation:            # the plane z = nose - h + slope * y stays where it was
            slope = operation.get("slope", 0.)
            operation["height_below_nose_mm"] = float(operation["height_below_nose_mm"] + (target.nose_z - source.nose_z) * 1000
                                                      + slope * delta[1] - delta[2])
    for zone in spec.get("zones", ()):
        selection(zone.setdefault("selection", {}))
    if "asset_id" in spec and "operations" in spec:
        spec["asset_id"] = target.config["asset_id"]
    return spec


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.compose", description="把重建的头部放进重建的发型里，生成工作台可用的资产")
    parser.add_argument("--hair", required=True, help="头发重建的 asset.json")
    parser.add_argument("--head", required=True, help="头部重建目录：head.obj、scalp.obj、head_texture.png")
    parser.add_argument("--out", required=True, help="新资产目录")
    parser.add_argument("--root", default=".")
    parser.add_argument("--asset-id")
    parser.add_argument("--registration", choices=["estimated", "seed"], default="estimated",
                        help="estimated：自动配准（默认）；seed：使用 --seed 给的组员配准记录")
    parser.add_argument("--head-to-hair", help='JSON {"matrix": 4x4}：直接给定头部到头发坐标的变换（列向量），优先于 --registration')
    parser.add_argument("--seed", help="组员的配准记录 registration_seed.json（假发到头部）；不用于配准时只做比较")
    parser.add_argument("--body", action="store_true", help="保留头发资产里头模的脖子和肩膀")
    args = parser.parse_args(argv)
    try:
        registration = io.read_json(args.head_to_hair)["matrix"] if args.head_to_hair else args.registration
        path, _ = compose(args.hair, args.head, args.out, root=args.root, registration=registration, seed=args.seed,
                          body=args.body, asset_id=args.asset_id)
    except (OSError, ValueError, KeyError) as error:
        print(f"组合失败：{error}", file=sys.stderr)
        return 1
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
