from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from . import io
from .appearance import initial_colors
from .geometry import arclength, unit

REGIONS = ("right", "back", "left", "front")


@dataclass
class HairState:
    current: list
    rest: list
    material_s: list
    roots: np.ndarray
    root_normals: np.ndarray
    root_distance: np.ndarray
    labels: np.ndarray
    region_center: np.ndarray
    shift: np.ndarray
    bust_v: np.ndarray
    bust_f: np.ndarray
    nose_z: float
    source_path: Path
    config_path: Path
    config: dict
    inputs: dict
    colors_linear: np.ndarray | None = None

    @property
    def count(self):
        return len(self.current)

    def lengths(self):
        return np.array([float(arclength(q)[-1]) if len(q) else 0. for q in self.current])


def load_asset(config_path, root):
    root, config_path = Path(root).resolve(), Path(config_path).resolve()
    cfg = io.read_json(config_path)
    if cfg.get("input_units") != "m" or cfg.get("input_coordinate_system") != "monohair_y_up" or cfg.get("point_order", "root_to_tip") != "root_to_tip":
        raise ValueError("asset must declare metres, monohair_y_up and root_to_tip order")
    if cfg.get("working_coordinate_system", "blender_z_up_centered_v1") != "blender_z_up_centered_v1":
        raise ValueError("unsupported working coordinate system")
    resolve = lambda value: Path(value).resolve() if Path(value).is_absolute() else (root / value).resolve()
    inputs = {"asset_config": config_path, "hair": resolve(cfg["hair_path"]), "bust": resolve(cfg["bust_path"])}
    if cfg.get("scalp_path"):
        inputs["scalp"] = resolve(cfg["scalp_path"])
    if cfg.get("bust_texture_path"):
        inputs["bust_texture"] = resolve(cfg["bust_texture_path"])
    hashes = {key: io.digest(path) for key, path in inputs.items()}
    p, off = io.read_hair(inputs["hair"])
    if not len(p) or not np.any(np.diff(off) >= 2):
        raise ValueError("asset has no usable curves")
    bv, bf = io.read_obj(inputs["bust"])
    rotated = io.working(p)
    bust = io.working(bv)
    shift = np.array([(rotated[:, 0].min() + rotated[:, 0].max()) / 2,
                      (rotated[:, 1].min() + rotated[:, 1].max()) / 2, bust[:, 2].min()])
    del rotated
    bust -= shift
    head = bust[bust[:, 2] >= bust[:, 2].max() - .25]
    nose_z = float(head[np.argmin(head[:, 1]), 2])
    curves = [p[off[i]:off[i + 1]] for i in range(len(off) - 1)]
    nonempty = np.diff(off) > 0
    roots = np.zeros((len(curves), 3))
    roots[nonempty] = io.working(p[off[:-1][nonempty]], shift)
    if "scalp" in inputs:
        sv, sf = io.read_obj(inputs["scalp"])
        sv = io.working(sv, shift)
    else:
        sv, sf = bust, bf
    center = (sv.min(0) + sv.max(0)) * .5
    normals = np.zeros_like(sv)
    face_n = np.cross(sv[sf[:, 1]] - sv[sf[:, 0]], sv[sf[:, 2]] - sv[sf[:, 0]])
    for k in range(3):
        np.add.at(normals, sf[:, k], face_n)
    radial = unit(sv - center, [0, 0, 1])
    normals = unit(normals, radial)
    normals *= np.where(np.sum(normals * radial, 1) < 0, -1, 1)[:, None]
    distances, nearest = cKDTree(sv).query(roots)
    root_normals = normals[nearest]
    phi = np.arctan2(roots[:, 1] - center[1], roots[:, 0] - center[0])
    labels = (np.floor((phi + np.pi / 4) / (np.pi / 2)).astype(int) % 4).astype(np.int8)
    labels[~nonempty] = -1
    return HairState(curves, list(curves), [arclength(q) for q in curves], roots, root_normals,
                     distances, labels, center, shift, bust, bf, nose_z, inputs["hair"], config_path, cfg,
                     {k: {"path": str(v), "sha256": hashes[k]} for k, v in inputs.items()},
                     initial_colors(cfg, len(curves)))


def select(state, selection):
    result = state.labels >= 0
    names = selection.get("regions", ["all"])
    if "all" not in names:
        result &= np.isin(state.labels, [REGIONS.index(name) for name in names])
    if "strand_ids" in selection:
        ids = np.asarray(selection["strand_ids"], dtype=np.int64)
        if np.any(ids >= state.count) or len(np.unique(ids)) != len(ids):
            raise ValueError("selection strand IDs must be unique original IDs within the asset")
        result &= np.isin(np.arange(state.count), ids)
    if "root_height_mm" in selection:
        lo, hi = np.array(selection["root_height_mm"]) / 1000
        if lo > hi:
            raise ValueError("root height interval is reversed")
        result &= (state.roots[:, 2] >= lo) & (state.roots[:, 2] <= hi)
    if "azimuth_deg" in selection:
        start, end = selection["azimuth_deg"]
        center = state.region_center
        phi = np.degrees(np.arctan2(state.roots[:, 1] - center[1], state.roots[:, 0] - center[0])) % 360
        span = (end - start) % 360
        if abs(end - start) >= 360 - 1e-9:
            span = 360.
        result &= (phi - start) % 360 < span
    if "root_brush" in selection:
        # A brush refers to original roots in working coordinates. Replaying
        # the same stamps on the full asset and on display IDs therefore picks
        # the same material, even after preceding cuts or rest-shape changes.
        brush = np.zeros(state.count, dtype=bool)
        for stamp in selection["root_brush"]:
            delta = state.roots - np.asarray(stamp["center_mm"], dtype=float) / 1000
            within = np.einsum("ij,ij->i", delta, delta) <= (stamp["radius_mm"] / 1000) ** 2
            if stamp["mode"] == "add":
                brush |= within
            elif stamp["mode"] == "subtract":
                brush &= ~within
            else:
                raise ValueError("unknown root brush mode")
        result &= brush
    return result
