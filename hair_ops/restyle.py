"""Plan a cut, a perm and a styling that turn one reconstructed hairstyle into another.

    python -m hair_ops.restyle --asset-config assets/me_big_wavy1/asset.json \\
        --target assets/short_curly1/asset.json --out runs/restyle/me_to_short_curly1

The target is another reconstruction on another head (hair_ops.target_style re-expresses it on this asset). The plan
is worked out backwards from the target, the way a stylist works from a picture:

  rods       each perm zone takes the rod whose settled curl (hair_ops.perm_shape) has the target's curvature there,
             rounded to a stock size, with a 20-minute process
  direction  cutting and perming cannot move hair; the rods are wound, and the hair dried, along the target's flow
             (hair_ops.styling): every strand follows the target's direction field from its root
  lengths    the space the target's hair fills is the line to cut to: a strand ends where its styled path leaves that
             volume, lengthened by what its curl takes up (curls shrink). Hair beyond it is hair the target lacks.
  placement  on base, half off base or off base, from how steeply the styled hair leaves the scalp in each zone
  cuts       the length map, plus a margin, is turned into a short sequence of salon cuts by hair_ops.planner.fit_plan
  dry trim   after the perm and the styling, every curl is trimmed where it leaves the target's volume (a cut_length
             operation with the length map): the mismatch with the target decides the last cut

The result is predicted with the planner's forward model for the cuts and the settled-curl model round the styled
paths. The report compares it with the target from three views (front, side, top), next to the same cuts and perm
without the styling, and to a ceiling: the nearest target strand copied onto every root.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.ndimage import binary_closing, binary_dilation

from . import io
from . import perm_shape as ps
from . import styling
from .compose import Surface, signed_distance_grid
from .geometry import unit
from .model import load_asset
from .planner.fit import Options, fit_plan
from .plan import validate_plan
from .planner.forward import keep_lengths, selection_mask, use_length_maps
from .planner.sample import from_state, valid_ids
from .target_style import build as build_target, curl_of, helix, target_strands

ROD_SIZES_MM = (8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 32)
TIME_S = 1200.
ROOT_PROTECT_MM = 18.
REACH_M = .36                       # styled paths are traced this far at most
TRIM_MARGIN_MM = 30.                # the salon cuts leave this much for the dry trim
LENGTH_MAP = "length_goal.npz"
SECTORS = ("左", "左后", "后", "右后", "右", "右前", "前", "左前")        # every 45 deg from +x (the subject's left)
ZONES = (("fringe", "刘海区"), ("top", "顶区"), ("left", "左侧区"), ("right", "右侧区"), ("back", "后区"))
VIEWS = {"正面": (0, 2), "侧面": (1, 2), "顶面": (0, 1)}


# ---- zones and perm operations -------------------------------------------------------------------------------

def zone_selections(state):
    """Perm zones as plan selections, the way perm sections are laid out: the fringe (the front of the head, above the
    temples), the top behind it, then left, right and back below the top. Every strand belongs to exactly one."""
    crown = float(state.roots[:, 2].max()) * 1000
    split = round(crown - 48)
    front = 270.                                                   # working frame: the face looks towards -y
    fringe_arc = [front - 50, front + 50]
    rest = lambda region: {"regions": [region], "root_height_mm": [-200, split], "azimuth_deg": [front + 50, front - 50]}
    return {"fringe": {"azimuth_deg": fringe_arc, "root_height_mm": [round(crown - 95), round(crown + 20)]},
            "top": {"root_height_mm": [split, round(crown + 20)], "azimuth_deg": [front + 50, front - 50]},
            "left": rest("left"), "right": rest("right"), "back": rest("back")}


def perm_operation(zone, selection, rod_mm, pitch_mm, placement, handedness):
    op = {"id": f"perm_{zone}", "type": "perm", "selection": selection, "rod_diameter_mm": float(rod_mm), "wrap": "spiral",
          "pitch_mm": float(pitch_mm), "handedness": int(handedness), "direction": "inward", "time_s": TIME_S,
          "root_protect_mm": ROOT_PROTECT_MM, "transition_mm": 12., "zone": {"start_fraction": 0., "end_fraction": 1.},
          "base_placement": placement}
    return op


def stable_unit(values, seed):
    x = (np.asarray(values, np.uint64) * np.uint64(0x9E3779B97F4A7C15) + np.uint64(seed)) & np.uint64((1 << 64) - 1)
    x ^= x >> np.uint64(31)
    return (x % np.uint64(1 << 24)).astype(float) / (1 << 24)


def permed(sample, keep, perm_ops, clump_of, field=None, paths=None):
    """Settled shapes (n, SAMPLES, 3) of a sample cut to `keep` and permed by `perm_ops` (working frame).

    `paths` (n, SAMPLES, 3), when given, are the styled paths over [0, keep]: the curl winds round them, centred, with
    no further root lift (the path already leaves the scalp the styled way). Otherwise the curl hangs off each strand's
    own path, lifted by the rod placement.
    """
    curves = ps.resample(sample, keep) if paths is None else np.asarray(paths, float)
    n = sample.count
    radius, pitch, lift, start, hand = np.zeros(n), np.ones(n), np.zeros(n), np.zeros(n), np.ones(n)
    active = np.zeros(n, bool)
    for op in perm_ops:
        mask = selection_mask(sample, op.get("selection", {})) & (keep > op["root_protect_mm"] / 1000 + .015)
        r, p, _ = ps.settled_helix(op["rod_diameter_mm"], op["pitch_mm"], op["time_s"])
        radius[mask], pitch[mask], start[mask] = r, p, op["root_protect_mm"] / 1000
        lift[mask], hand[mask], active[mask] = ps.PLACEMENT_LIFT_DEG[op.get("base_placement", "half_off_base")], op.get("handedness", 1), True
    clump = clump_of[sample.ids]
    radius *= 1 + .16 * (stable_unit(clump, 5) - .5)
    phase = np.pi + 1.4 * (stable_unit(clump, 11) - .5) + .5 * (stable_unit(sample.ids, 13) - .5)
    out = ps.settle(curves, keep, sample.normals, radius=radius, pitch=pitch, start_m=start, lift_deg=lift if paths is None else 0.,
                    handedness=hand, phase=phase, active=active, clump=clump, centred=paths is not None)
    return ps.push_out(out, field) if field is not None else out


# ---- comparing with the target -------------------------------------------------------------------------------

def silhouettes(points, center, pixel=.002, size=280):
    out = {}
    for name, (a, b) in VIEWS.items():
        low = np.array([center[a] - size * pixel / 2, (center[b] - size * pixel / 2) if b != 2 else .1])
        ij = ((points[:, [a, b]] - low) / pixel).astype(int)
        ok = (ij >= 0).all(1) & (ij < size).all(1)
        mask = np.zeros((size, size), bool)
        mask[ij[ok, 0], ij[ok, 1]] = True
        out[name] = binary_closing(binary_dilation(mask, iterations=2), iterations=3)
    return out


def sector_profile(points, center):
    """Per 45-degree sector round the head: how low the hair reaches (10th percentile height) and how far out it
    stands (97th percentile distance from the head axis), mm."""
    azimuth = np.degrees(np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])) % 360
    radial = np.hypot(points[:, 0] - center[0], points[:, 1] - center[1])
    sector = np.round(azimuth / 45).astype(int) % 8
    low = np.array([np.percentile(points[sector == k, 2], 10) if (sector == k).any() else np.nan for k in range(8)]) * 1000
    wide = np.array([np.percentile(radial[sector == k], 97) if (sector == k).any() else np.nan for k in range(8)]) * 1000
    return low, wide


class Target:
    """The target as this asset sees it: its points for silhouettes, its profile and its curl, zone by zone."""

    def __init__(self, state, style, target_config, root):
        points, offsets, _ = target_strands(target_config, root, style.target_to_source)
        self.points = io.working(points, state.shift)
        self.offsets = offsets
        self.center = np.asarray(state.region_center, float)
        self.views = silhouettes(self.points, self.center)
        self.low, self.wide = sector_profile(self.points, self.center)
        self.top = float(np.percentile(self.points[:, 2], 99.5) * 1000)


def compare(result_points, target, *, curls=None):
    views = silhouettes(result_points, target.center)
    iou = {k: float((views[k] & target.views[k]).sum() / max((views[k] | target.views[k]).sum(), 1)) for k in VIEWS}
    low, wide = sector_profile(result_points, target.center)
    out = {"iou": iou, "iou_mean": float(np.mean(list(iou.values()))),
           "hemline_mm": {name: {"result": round(float(a), 1), "target": round(float(b), 1)} for name, a, b in zip(SECTORS, low, target.low)},
           "width_mm": {name: {"result": round(float(a), 1), "target": round(float(b), 1)} for name, a, b in zip(SECTORS, wide, target.wide)},
           "hemline_error_mm": float(np.nanmean(np.abs(low - target.low))), "width_error_mm": float(np.nanmean(np.abs(wide - target.wide))),
           "top_mm": {"result": float(np.percentile(result_points[:, 2], 99.5) * 1000), "target": target.top}}
    if curls is not None:
        out["curl"] = curls
    return out


# ---- planning ------------------------------------------------------------------------------------------------

def head_field(state):
    """Signed distance field of the upper bust, for keeping curls out of the head."""
    v, f = state.bust_v, state.bust_f
    upper = f[v[f].mean(1)[:, 2] > state.nose_z - .16]
    used, inverse = np.unique(upper, return_inverse=True)
    return signed_distance_grid(Surface(v[used], inverse.reshape(-1, 3)), margin=.02, step=.003)


def zone_rods(style, ids, masks):
    """Per perm zone: the rod (stock size, spiral pitch, exact size) whose settled curl has the target's curvature there.

    Each zone's target curvature is kept within a factor of the head's (zones with few long target strands read
    unreliably); the helix steepness is the head's (reconstructed torsion is too noisy to read per zone)."""
    curvature, torsion = style.curvature[ids], style.torsion[ids]
    head_kappa = float(np.median(curvature))
    steep = float(np.median(torsion / np.maximum(curvature, 1e-6)))
    record, rods = {"zones": {}, "helix_steepness": steep}, {}
    for zone, label in ZONES:
        kappa = float(np.clip(np.median(curvature[masks[zone]]), .7 * head_kappa, 1.4 * head_kappa))
        r, p = helix(kappa, kappa * steep)
        rod, rod_pitch = ps.rod_for(r, p, TIME_S)
        stock = min(ROD_SIZES_MM, key=lambda d: abs(d - rod))
        rods[zone] = (stock, float(np.clip(5 * round(rod_pitch * stock / max(rod, 1e-6) / 5), 10, 100)), rod)
        settled_r, settled_p, amount = ps.settled_helix(*rods[zone][:2], TIME_S)
        record["zones"][zone] = {"name": label, "strands": int(masks[zone].sum()), "target_curvature": kappa,
                                 "target_curl_radius_mm": r * 1000, "target_curl_pitch_mm": p * 1000, "rod_mm": stock, "rod_exact_mm": rod,
                                 "rod_pitch_mm": rods[zone][1], "setting": amount, "settled_radius_mm": settled_r * 1000,
                                 "settled_pitch_mm": settled_p * 1000}
    return rods, record


def curl_shrink(rod_mm, pitch_mm, time_s=TIME_S):
    """How much of a strand's length its settled curl keeps as reach (pitch over the length of one turn)."""
    r, p, _ = ps.settled_helix(rod_mm, pitch_mm, time_s)
    return (p / (2 * np.pi)) / np.hypot(r, p / (2 * np.pi))


def styled_paths(target, full, field):
    """Every strand's path along the target's flow, how far it may go, and where it leaves the target's hair volume."""
    flow, volume = styling.FlowField(target.points, target.offsets), styling.Volume(target.points)
    reach = np.minimum(full.length, REACH_M)
    paths, exit_at = styling.trace(full.roots, full.normals, reach, flow, head=field, volume=volume)
    return paths, exit_at, reach


def volume_lengths(exit_at, reach, length, shrink, margin_m=0.):
    """The length to cut to: where the styled path leaves the target's volume, plus what the curl takes up (and a
    margin). Where the target has no hair, a stubble. Returns (goal, strands too short to reach the volume's edge)."""
    start = ROOT_PROTECT_MM / 1000
    want = np.where(exit_at > start, start + (exit_at - start) / shrink, exit_at)
    short = (exit_at >= reach - 1e-6) & (reach < REACH_M) | (length < want - .002)   # the strand ran out before the volume did
    want = np.minimum(want, reach) + margin_m
    return np.minimum(length, np.maximum(want, .002)), short


def styled_elevation(paths, full):
    """How steeply each styled path leaves the scalp, degrees above the scalp's tangent plane."""
    lead = unit(np.asarray(paths[:, 5], float) - full.roots, [0, 0, -1.])
    return np.degrees(np.arcsin(np.clip((lead * unit(full.normals, [0, 0, 1.])).sum(1), -1, 1)))


def placement_for(angle):
    return "on_base" if angle > 40 else "half_off_base" if angle > 20 else "off_base"


def plan(state, style, target, *, clump_of, field, cut_strands=4000, max_cuts=8, trim_margin_mm=TRIM_MARGIN_MM, over_weight=25.,
         perm=True, log=print):
    zones = zone_selections(state)
    full = from_state(state, ids=valid_ids(state))
    masks = {zone: selection_mask(full, zones[zone]) for zone, _ in ZONES}

    if perm:
        rods, record = zone_rods(style, full.ids, masks)
    else:                                                  # a straight target: cut, blow-dry along its flow, dry trim
        rods, record = {}, {"zones": {}, "perm": "none (straight target: cut, styling and dry trim only)"}
        log("  no perm: cut, styling along the target's flow and dry trim")
    for zone, label in (ZONES if perm else []):
        z = record["zones"][zone]
        log(f"  {label}: target curl r {z['target_curl_radius_mm']:.1f} mm, pitch {z['target_curl_pitch_mm']:.0f} mm -> rod "
            f"{rods[zone][0]} mm (exact {rods[zone][2]:.1f}), spiral pitch {rods[zone][1]:.0f} mm")

    # direction: every strand's path along the target's flow, and where that path leaves the target's hair
    began = time.time()
    paths, exit_at, reach = styled_paths(target, full, field)
    log(f"  styled paths for {full.count:,} strands in {time.time() - began:.0f}s; they leave the target's volume after "
        f"{np.median(exit_at) * 1000:.0f} mm (median)")

    # lengths: to the volume's edge, plus what the curl takes up
    shrink = np.ones(full.count)
    for zone, _ in (ZONES if perm else []):
        shrink[masks[zone]] = curl_shrink(*rods[zone][:2])
    goal, short = volume_lengths(exit_at, reach, full.length, shrink)
    want = np.where(exit_at > ROOT_PROTECT_MM / 1000, ROOT_PROTECT_MM / 1000 + (exit_at - ROOT_PROTECT_MM / 1000) / shrink, exit_at)
    record["lengths"] = {"exit_mm": dict(zip(("p10", "p50", "p90"), np.percentile(exit_at, [10, 50, 90]) * 1000)),
                         "wanted_mm": dict(zip(("p10", "p50", "p90"), np.percentile(np.minimum(want, reach), [10, 50, 90]) * 1000)),
                         "too_short_fraction": float(np.mean(short)),
                         "rule": "cut where the styled path leaves the target's hair volume, plus the length the curl takes up"}

    # placement: how steeply the styled hair leaves the scalp
    elevation = styled_elevation(paths, full)
    placement = {}
    for zone, _ in (ZONES if perm else []):
        angle = float(np.median(elevation[masks[zone]]))
        placement[zone] = placement_for(angle)
        record["zones"][zone].update({"placement": placement[zone], "styled_root_elevation_deg": angle})

    # cuts for the length map
    cut_sample = from_state(state, max_strands=cut_strands, seed=7)
    order = np.searchsorted(full.ids, cut_sample.ids)
    began = time.time()
    proposal = fit_plan(cut_sample, goal[order], Options(max_steps=max_cuts, margin_mm=trim_margin_mm, over_weight=over_weight))
    record["trim_margin_mm"] = trim_margin_mm
    log(f"  cuts: {len(proposal.plan['operations'])} operations in {time.time() - began:.0f}s, mean |error| "
        f"{proposal.metrics['mean_abs_mm']:.1f} mm on the fit sample")
    record["cut_fit"] = {"metrics": proposal.metrics, "steps": proposal.steps, "seconds": time.time() - began}
    perm_ops = [perm_operation(z, zones[z], *rods[z][:2], placement[z], -1 if z == "left" else 1) for z, _ in ZONES] if perm else []
    trim = {"id": "dry_trim", "type": "cut_length", "length_map": LENGTH_MAP, "min_keep_length_mm": 1.}
    result_plan = {**proposal.plan, "operations": proposal.plan["operations"] + perm_ops + [trim]}
    return result_plan, goal, full, record, (paths, reach)


def curl_summary(shapes, keep, target):
    rng = np.random.default_rng(0)
    pick = rng.choice(len(shapes), min(6000, len(shapes)), replace=False)
    result_curl = [curl_of(shapes[i]) for i in pick if keep[i] > .04]
    target_pick = rng.choice(len(target.offsets) - 1, min(6000, len(target.offsets) - 1), replace=False)
    target_curl = [curl_of(target.points[target.offsets[i]:target.offsets[i + 1]]) for i in target_pick]
    curl = {}
    for name, values in (("result", result_curl), ("target", target_curl)):
        values = np.array([v for v in values if np.isfinite(v[0])])
        r, p = helix(values[:, 0], values[:, 1])
        curl[name] = {"curvature_p50": float(np.median(values[:, 0])), "radius_mm_p50": float(np.median(r) * 1000),
                      "pitch_mm_p50": float(np.median(p) * 1000), "strands": int(len(values))}
    return curl


def truncate(shapes, length, keep):
    """Curves sampled evenly over [0, length], cut back to `keep` (<= length) and resampled evenly again."""
    m = shapes.shape[1]
    x = (keep / np.maximum(length, 1e-9))[:, None] * np.linspace(0, m - 1, m)[None]
    i = np.clip(np.floor(x).astype(int), 0, m - 2)
    f = np.clip(x - i, 0, 1)[..., None]
    rows = np.arange(len(shapes))[:, None]
    return shapes[rows, i] * (1 - f) + shapes[rows, i + 1] * f


def split(plan_):
    """Cuts before the first perm, the perms, and the trims after them. Without a perm, the dry trim (a cut_length with
    a length map) still comes after the styling."""
    kinds = [op["type"] for op in plan_["operations"]]
    trims_at = [i for i, op in enumerate(plan_["operations"]) if op["type"] == "cut_length" and "length_map" in op]
    first = kinds.index("perm") if "perm" in kinds else trims_at[0] if trims_at else len(kinds)
    perms = [op for op in plan_["operations"] if op["type"] == "perm"]
    return plan_["operations"][:first], perms, [op for op in plan_["operations"][first:] if op["type"] != "perm"]


def evaluate(state, plan_, full, target, clump_of, field, styled, goal=None):
    """The plan's result on every strand (cut, styled and settled, trimmed) compared with the target, and the same plan
    without the styling. Length maps must be loaded (planner.forward.use_length_maps)."""
    cuts, perms, trims = split(plan_)
    keep = keep_lengths(full, cuts)
    final = keep_lengths(full, trims, start=keep)
    paths, reach = styled
    axis = styling.resample_paths(paths, np.minimum(keep, reach))
    shapes = truncate(permed(full, keep, perms, clump_of, field, paths=axis), keep, final)
    report = compare(shapes.reshape(-1, 3), target, curls=curl_summary(shapes, final, target))
    if goal is not None:
        error = (final - goal) * 1000
        report["length_vs_goal_mm"] = {"mean_abs": float(np.mean(np.abs(error))), "p90_abs": float(np.quantile(np.abs(error), .9)),
                                       "too_short_over_2mm": float(np.mean(error < -2))}
        struct = (keep - goal) * 1000
        report["salon_cuts_vs_goal_mm"] = {"mean_abs": float(np.mean(np.abs(struct))), "left_for_trim_mean": float(np.mean(np.maximum(struct, 0))),
                                           "too_short_over_2mm": float(np.mean(struct < -2))}
    unstyled = compare(truncate(permed(full, keep, perms, clump_of, field), keep, final).reshape(-1, 3), target)
    return keep, final, shapes, axis, report, unstyled


def ceiling(state, target):
    """The nearest long target strand copied onto every root: what placing each hair freely could reach."""
    from scipy.spatial import cKDTree
    points, offsets = target.points, target.offsets
    lengths = np.add.reduceat(np.r_[np.linalg.norm(np.diff(points, axis=0), axis=1), 0], offsets[:-1])
    long = np.flatnonzero(lengths > .03)
    _, nearest = cKDTree(points[offsets[:-1]][long]).query(state.roots)
    copied = np.vstack([points[offsets[j]:offsets[j + 1]] - points[offsets[j]] + r for j, r in zip(long[nearest], state.roots)])
    return compare(copied, target)


def write_result(state, full, shapes, out, asset_id):
    """The predicted hairstyle as an asset (same bust, scalp and texture as the source)."""
    points = io.native(shapes.reshape(-1, 3), state.shift).astype(np.float32)
    offsets = np.arange(0, (full.count + 1) * shapes.shape[1], shapes.shape[1])
    io.write_hair(out / "result.hair", points, offsets)
    config = dict(state.config)
    for key, name in (("bust_path", "bust"), ("scalp_path", "scalp"), ("bust_texture_path", "bust_texture")):
        if key in config:
            config[key] = str(Path(state.inputs[name]["path"]))
    config.update({"asset_id": asset_id, "hair_path": str((out / "result.hair").resolve())})
    io.save_json(out / "result_asset.json", config)
    np.save(out / "result_strand_ids.npy", full.ids)


def run(asset_config, target_config, out, *, root=".", trim_margin_mm=TRIM_MARGIN_MM, over_weight=25., max_cuts=8, perm=True, log=print):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    began = time.time()
    state = load_asset(asset_config, root)
    log("target ...")
    style = build_target(state, target_config, root, log=log)
    style.save(out / "target_style.npz")
    target = Target(state, style, target_config, root)
    field = head_field(state)
    clump_of = ps.clumps(state.roots)
    log(f"{clump_of.max() + 1} curl clumps; planning ...")
    plan_, goal, full, record, styled = plan(state, style, target, clump_of=clump_of, field=field, trim_margin_mm=trim_margin_mm,
                                             over_weight=over_weight, max_cuts=max_cuts, perm=perm, log=log)
    plan_["asset_id"] = state.config["asset_id"]
    every = np.ones(state.count)                          # the operator needs every selected strand: unusable ones are left alone
    every[full.ids] = goal
    np.savez_compressed(out / LENGTH_MAP, strand_ids=np.arange(state.count), keep_length_m=every)
    io.save_json(out / "plan.json", validate_plan(plan_))
    use_length_maps(plan_, out)
    log("evaluating every strand ...")
    keep, final, shapes, axis, report, unstyled = evaluate(state, plan_, full, target, clump_of, field, styled, goal)
    np.savez_compressed(out / "styled_paths.npz", strand_ids=full.ids, keep_length_m=keep, paths=axis.astype(np.float32))
    cut_only = compare(ps.resample(full, final).reshape(-1, 3), target)
    before = compare(ps.resample(full, full.length).reshape(-1, 3), target)
    best = ceiling(state, target)
    write_result(state, full, shapes, out, f"{state.config['asset_id']}_as_{style.target_id}")
    np.save(out / "clumps.npy", clump_of)
    summary = {"source": str(asset_config), "target": str(target_config), "target_style": style.report, "planning": record,
               "result": report, "without_styling": unstyled, "cut_only": cut_only, "before": before, "ceiling": best,
               "seconds": round(time.time() - began, 1),
               "models": {"cuts": "hair_ops.planner forward model (same as the operators)",
                          "styling": "hair_ops.styling: paths along the target's smoothed flow field; cut where they leave the target's volume",
                          "perm": "hair_ops.perm_shape settled-curl model: a geometric prediction, no physics, gravity or hair-hair contact"
                                  if perm else "none (--no-perm)",
                          "ceiling": "nearest long target strand copied onto every root"}}
    io.save_json(out / "report.json", summary)
    log(f"silhouette IoU {report['iou_mean']:.3f} (before {before['iou_mean']:.3f}, cut only {cut_only['iou_mean']:.3f}, "
        f"cut + perm without styling {unstyled['iou_mean']:.3f}, ceiling {best['iou_mean']:.3f}); hemline off by "
        f"{report['hemline_error_mm']:.1f} mm, width by {report['width_error_mm']:.1f} mm")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.restyle", description="以另一份重建的发型为目标，规划剪发和烫发")
    parser.add_argument("--asset-config", required=True)
    parser.add_argument("--target", required=True, help="目标发型的 asset.json（另一份重建）")
    parser.add_argument("--out", required=True)
    parser.add_argument("--root", default=".")
    parser.add_argument("--trim-margin-mm", type=float, default=TRIM_MARGIN_MM, help="常规剪法给干剪留的余量")
    parser.add_argument("--over-weight", type=float, default=25., help="规划剪法时，剪得过短相对留得过长的代价")
    parser.add_argument("--max-cuts", type=int, default=8, help="常规剪法最多几步")
    parser.add_argument("--no-perm", action="store_true", help="目标是直发时不烫：只剪、按目标发流吹干定型、干剪")
    args = parser.parse_args(argv)
    try:
        run(args.asset_config, args.target, args.out, root=args.root, trim_margin_mm=args.trim_margin_mm, over_weight=args.over_weight,
            max_cuts=args.max_cuts, perm=not args.no_perm)
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
