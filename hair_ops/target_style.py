"""A target hairstyle taken from another reconstruction, re-expressed on the strands of the hair being styled.

The target lives on a different head. Its bust is registered to this asset's bust (similarity ICP on the upper
head, as in hair_ops.compose), its rooted strands are moved along, and each of their roots is projected onto this
asset's scalp. For every strand of this asset, the target strands rooted nearby then say

  length   how long the hair growing there is in the target (a high quantile, so fragments do not shorten it)
  curl     the curvature and torsion of the target's curls, read as a helix (radius, pitch)
  flow     which way the hair leaves the scalp there (from the root to 2 cm along the strand), working frame

Both fields are smoothed over the scalp. Lengths are arc lengths: a curl hides length, so a curly target is matched
by cutting to its arc length and then curling, not by cutting to where its tips end.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree

from . import io
from .compose import Surface, describe_similarity, register, transform

ROOTED_M = .008
STEP_M = .002


def curl_of(points, *, step=STEP_M, smooth_mm=3., skip_fraction=1 / 3):
    """Median curvature and |torsion| (1/m) of one strand beyond its first third, after light smoothing."""
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    if s[-1] < 12 * step:
        return np.nan, np.nan
    grid = np.arange(0, s[-1], step)
    q = np.column_stack([np.interp(grid, s, points[:, k]) for k in range(3)])
    q = gaussian_filter1d(q, smooth_mm / 1000 / step, axis=0, mode="nearest")
    t = np.diff(q, axis=0)
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-12
    angle = np.arccos(np.clip((t[:-1] * t[1:]).sum(1), -1, 1))
    binormal = np.cross(t[:-1], t[1:])
    binormal /= np.linalg.norm(binormal, axis=1, keepdims=True) + 1e-12
    twist = np.arctan2((np.cross(binormal[:-1], binormal[1:]) * t[1:-1]).sum(1), (binormal[:-1] * binormal[1:]).sum(1))
    start = int(len(angle) * skip_fraction)
    return float(np.median(angle[start:]) / step), float(np.median(np.abs(twist[start:])) / step) if len(twist) > start else 0.


def helix(curvature, torsion):
    """Radius and pitch (m) of the helix with this curvature and torsion."""
    denominator = curvature * curvature + torsion * torsion
    return curvature / denominator, 2 * np.pi * torsion / denominator


@dataclass
class TargetStyle:
    target_id: str
    length_m: np.ndarray                 # per strand of the styled asset
    curvature: np.ndarray                # 1/m, per strand
    torsion: np.ndarray                  # 1/m, per strand
    coverage: np.ndarray                 # target roots within reach of each strand's root
    target_to_source: np.ndarray         # 4x4, native frames
    flow: np.ndarray | None = None       # (n, 3) unit, working frame
    report: dict = field(default_factory=dict)

    def save(self, path):
        optional = {} if self.flow is None else {"flow": self.flow}         # None would be a pickled object array
        np.savez_compressed(path, length_m=self.length_m, curvature=self.curvature, torsion=self.torsion, coverage=self.coverage,
                            target_to_source=self.target_to_source, target_id=self.target_id,
                            report_json=json.dumps(self.report, ensure_ascii=False), **optional)

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as data:
            return cls(str(data["target_id"]), data["length_m"], data["curvature"], data["torsion"], data["coverage"],
                       data["target_to_source"], data["flow"] if "flow" in data.files else None,
                       json.loads(str(data["report_json"])) if "report_json" in data.files else {})


def target_strands(target_config, root, matrix):
    """The target's rooted strands moved into the source's native frame: points, offsets, ids in the target file."""
    config = io.read_json(target_config)
    resolve = lambda value: Path(value) if Path(value).is_absolute() else Path(root) / value
    points, offsets = io.read_hair(resolve(config["hair_path"]))
    scalp_v, scalp_f = io.read_obj(resolve(config["scalp_path"]))
    counts = np.diff(offsets)
    roots = points[offsets[:-1]]
    near, _, _ = Surface(scalp_v, scalp_f).nearest(roots)
    rooted = np.flatnonzero((np.linalg.norm(near - roots, axis=1) <= ROOTED_M) & (counts >= 2))
    keep = np.repeat(np.isin(np.arange(len(counts)), rooted), counts)
    points = transform(points[keep], matrix)
    return points, np.r_[0, np.cumsum(counts[rooted])], rooted


def build(state, target_config, root=".", *, neighbours=384, length_quantile=.95, smooth_m=.012, log=print):
    """The target re-expressed on `state` (a loaded HairState)."""
    root = Path(root).resolve()
    target = io.read_json(target_config)
    resolve = lambda value: Path(value) if Path(value).is_absolute() else root / value
    target_bust_v, target_bust_f = io.read_obj(resolve(target["bust_path"]))
    bust_v = io.native(state.bust_v, state.shift)
    matrix, rmse = register(target_bust_v, target_bust_f, bust_v, state.bust_f)
    log(f"target head -> this head: {describe_similarity(matrix)}, ICP rmse {rmse * 1000:.1f} mm")
    points, offsets, ids = target_strands(target_config, root, matrix)
    counts = np.diff(offsets)
    seg = np.linalg.norm(np.diff(points, axis=0), axis=1)
    seg[offsets[1:-1] - 1] = 0
    lengths = np.add.reduceat(np.r_[seg, 0], offsets[:-1])

    # the target's roots, seated on this scalp; every source root reads its nearest target roots
    scalp_v, scalp_f = io.read_obj(state.inputs["scalp"]["path"]) if "scalp" in state.inputs else (bust_v, state.bust_f)
    scalp = Surface(scalp_v, scalp_f)
    target_roots, _, _ = scalp.nearest(points[offsets[:-1]])
    source_roots = io.native(state.roots, state.shift)
    tree = cKDTree(target_roots)
    neighbours = min(neighbours, len(target_roots))
    length, coverage, reach = np.empty(len(source_roots)), np.empty(len(source_roots), np.int64), []
    nearest_all = []
    for start in range(0, len(source_roots), 16384):          # the target's long strands set the visible length
        distance, nearest = tree.query(source_roots[start:start + 16384], k=neighbours)
        distance, nearest = distance.reshape(len(nearest), -1), nearest.reshape(len(nearest), -1)
        length[start:start + 16384] = np.quantile(lengths[nearest], length_quantile, axis=1)
        coverage[start:start + 16384] = (distance < .006).sum(1)
        reach.append(distance[:, -1])
        nearest_all.append(nearest[:, :32])
    reach, nearest = float(np.median(np.concatenate(reach))), np.vstack(nearest_all)
    curl = np.full((len(counts), 2), np.nan)
    long_enough = np.flatnonzero(lengths > .04)
    for i in long_enough:
        curl[i] = curl_of(points[offsets[i]:offsets[i + 1]])
    with np.errstate(invalid="ignore"):
        curvature = np.nanmedian(np.where(np.isnan(curl[nearest, 0]), np.nan, curl[nearest, 0]), axis=1)
        torsion = np.nanmedian(np.where(np.isnan(curl[nearest, 1]), np.nan, curl[nearest, 1]), axis=1)

    # smooth over the scalp: Gaussian averages at a few thousand seed roots, read back from the nearest seeds
    rng = np.random.default_rng(0)
    seeds = source_roots[rng.choice(len(source_roots), min(4000, len(source_roots)), replace=False)]
    members = cKDTree(source_roots).query_ball_point(seeds, r=2 * smooth_m)
    back_d, back_i = cKDTree(seeds).query(source_roots, k=min(8, len(seeds)))
    back_d, back_i = back_d.reshape(len(source_roots), -1), back_i.reshape(len(source_roots), -1)
    back_w = np.exp(-.5 * (back_d / (smooth_m / 2)) ** 2) + 1e-12

    def smooth(values):
        at_seed = np.full(len(seeds), np.nan)
        for j, near in enumerate(members):
            near = np.asarray(near, dtype=np.int64)
            ok = near[np.isfinite(values[near])]
            if len(ok):
                w = np.exp(-.5 * (np.linalg.norm(source_roots[ok] - seeds[j], axis=1) / smooth_m) ** 2)
                at_seed[j] = np.sum(w * values[ok]) / np.sum(w)
        v = at_seed[back_i]
        w = np.where(np.isfinite(v), back_w, 0)
        return np.where(w.sum(1) > 0, np.nansum(v * w, axis=1) / np.maximum(w.sum(1), 1e-30), np.nan)

    # flow: root to 2 cm along each long target strand, averaged over the nearest
    ahead = np.full((len(counts), 3), np.nan)
    for i in np.flatnonzero(lengths > .03):
        q = points[offsets[i]:offsets[i + 1]]
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
        ahead[i] = np.array([np.interp(.02, s, q[:, k]) for k in range(3)]) - q[0]
    ahead = io.working(ahead)                                  # a direction: no shift
    ahead /= np.linalg.norm(ahead, axis=1, keepdims=True) + 1e-12
    with np.errstate(invalid="ignore"):
        flow = np.stack([np.nanmean(ahead[nearest, k], axis=1) for k in range(3)], axis=1)

    length, curvature, torsion = smooth(length), smooth(curvature), smooth(torsion)
    flow = np.stack([smooth(flow[:, k]) for k in range(3)], axis=1)
    flow = np.where(np.isfinite(flow), flow, 0)
    flow /= np.maximum(np.linalg.norm(flow, axis=1, keepdims=True), 1e-9)
    fallback = lambda a: np.where(np.isfinite(a), a, np.nanmedian(a))
    curvature, torsion = fallback(curvature), fallback(torsion)
    radius, pitch = helix(curvature, torsion)
    report = {"target": target.get("asset_id", Path(target_config).parent.name),
              "registration": {**describe_similarity(matrix), "icp_rmse_m": rmse},
              "target_rooted_strands": int(len(ids)),
              "root_reach_mm": float(reach * 1000),
              "length_mm": dict(zip(("p10", "p50", "p90"), np.percentile(length, [10, 50, 90]) * 1000)),
              "curl_radius_mm": dict(zip(("p25", "p50", "p75"), np.percentile(radius, [25, 50, 75]) * 1000)),
              "curl_pitch_mm": dict(zip(("p25", "p50", "p75"), np.percentile(pitch, [25, 50, 75]) * 1000)),
              "method": f"{length_quantile:.0%} quantile of the arc lengths of the {neighbours} nearest target roots (reach about "
                        f"{reach * 1000:.0f} mm; the target has many short fragments, its long strands set the visible length); "
                        f"curl = median over the 32 nearest of each strand's median curvature and "
                        f"|torsion| beyond each strand's first third (3 mm smoothing); both smoothed over the scalp (sigma {smooth_m * 1000:.0f} mm)"}
    log(f"target lengths p10/p50/p90 {report['length_mm']['p10']:.0f}/{report['length_mm']['p50']:.0f}/{report['length_mm']['p90']:.0f} mm, "
        f"curl radius p50 {report['curl_radius_mm']['p50']:.1f} mm, pitch p50 {report['curl_pitch_mm']['p50']:.0f} mm")
    return TargetStyle(report["target"], length, curvature, torsion, coverage, matrix, flow, report)
