"""Plan a cut and a perm that turn one reconstructed hairstyle into another.

    python -m hair_ops.restyle --asset-config assets/me_big_wavy1/asset.json \\
        --target assets/short_curly1/asset.json --out runs/restyle/me_to_short_curly1

The target is another reconstruction on another head (hair_ops.target_style re-expresses it on this asset). The
plan is found the way a stylist works backwards from a picture:

  rods       each perm zone takes the rod whose settled curl (hair_ops.perm_shape) matches the target's curl there,
             rounded to a stock rod size, with a 20-minute process
  lengths    every strand starts at the target's arc length; the cut + perm result is predicted and, sector by sector
             round the head, lengths are corrected until the hemline sits where the target's does (curls shrink, so
             permed hair is cut longer)
  placement  rods sit on base, half off base or off base, whichever puts the hair as far out from the head as the
             target's, zone by zone
  cuts       the corrected length map is turned into a short sequence of salon cuts by hair_ops.planner.fit_plan

Everything is predicted with the same models the film shows: the planner's forward model for the cuts and the
settled-curl model for the perm. The report compares the prediction with the target from three views (front, side, top).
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
from .compose import Surface, signed_distance_grid
from .model import load_asset
from .planner.fit import Options, fit_plan
from .planner.forward import keep_lengths, selection_mask
from .planner.sample import from_state, valid_ids
from .target_style import build as build_target, curl_of, helix, target_strands

ROD_SIZES_MM = (8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 32)
TIME_S = 1200.
ROOT_PROTECT_MM = 18.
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


def permed(sample, keep, perm_ops, clump_of, field=None):
    """Settled shapes (n, SAMPLES, 3) of a sample cut to `keep` and permed by `perm_ops` (working frame)."""
    curves = ps.resample(sample, keep)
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
    out = ps.settle(curves, keep, sample.normals, radius=radius, pitch=pitch, start_m=start, lift_deg=lift,
                    handedness=hand, phase=phase, active=active, clump=clump)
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


def sector_weights(sample):
    """Each strand's weight in the 8 sectors (linear between neighbouring sector centres)."""
    x = sample.azimuth_deg / 45
    k0 = np.floor(x).astype(int) % 8
    f = x - np.floor(x)
    w = np.zeros((sample.count, 8))
    w[np.arange(sample.count), k0] = 1 - f
    w[np.arange(sample.count), (k0 + 1) % 8] += f
    return w


def plan(state, style, target, *, clump_of, field, fit_strands=12000, cut_strands=4000, max_cuts=8, rounds=4, log=print):
    zones = zone_selections(state)
    sample = from_state(state, max_strands=fit_strands, seed=3)
    base_length = np.minimum(sample.length, style.length_m[sample.ids])
    weights = sector_weights(sample)
    radius_t, pitch_t = helix(style.curvature[sample.ids], style.torsion[sample.ids])

    # per zone: the target's curl, read as a helix, gives the rod (rounded to stock sizes); a zone with few long target
    # strands reads unreliably, so its curvature is kept within a factor of the head's
    masks = {zone: selection_mask(sample, zones[zone]) for zone, _ in ZONES}
    head_kappa = float(np.median(style.curvature[sample.ids]))
    record, rods = {"zones": {}}, {}
    for zone, label in ZONES:
        mask = masks[zone]
        kappa = float(np.clip(np.median(style.curvature[sample.ids][mask]), .7 * head_kappa, 1.4 * head_kappa))
        tau = float(np.median(style.torsion[sample.ids][mask]))
        r, p = helix(kappa, tau)
        rod, rod_pitch = ps.rod_for(r, p, TIME_S)
        stock = min(ROD_SIZES_MM, key=lambda d: abs(d - rod))
        rods[zone] = (stock, float(np.clip(5 * round(rod_pitch / 5), 10, 100)), rod)
        record["zones"][zone] = {"name": label, "strands_in_fit_sample": int(mask.sum()), "target_curvature": kappa, "target_torsion": tau,
                                 "target_curl_radius_mm": r * 1000, "target_curl_pitch_mm": p * 1000}
        log(f"  {label}: target curl r {r * 1000:.1f} mm, pitch {p * 1000:.0f} mm -> rod {stock} mm (exact {rod:.1f}), spiral pitch {rods[zone][1]:.0f} mm")

    def rod_of(zone):
        return rods[zone]

    def operations(placement):
        return [perm_operation(z, zones[z], *rods[z][:2], placement[z], -1 if z == "left" else 1) for z, _ in ZONES]

    placement = {zone: "half_off_base" for zone, _ in ZONES}
    correction = np.zeros(8)                                    # mm added to the cut length, per sector
    history = []
    zone_sector = {zone: weights[masks[zone]].sum(0) / max(masks[zone].sum(), 1) for zone, _ in ZONES}
    for round_index in range(rounds):
        keep = np.minimum(sample.length, np.maximum(base_length + weights @ correction / 1000, .02))
        trials = {}
        for choice in ("off_base", "half_off_base", "on_base"):
            out = permed(sample, keep, operations({z: choice for z, _ in ZONES}), clump_of, field)
            trials[choice] = (*sector_profile(out.reshape(-1, 3), target.center), float(np.percentile(out[..., 2], 99.5) * 1000))
        for zone, _ in ZONES:                                   # placement: match how far out the zone's hair stands
            w = zone_sector[zone]
            if zone == "top":                                   # the top: how high the hair stands over the crown
                error = {c: abs(trials[c][2] - target.top) for c in trials}
            else:
                error = {c: float(np.nansum(w * np.abs(trials[c][1] - target.wide))) for c in trials}
            placement[zone] = min(error, key=error.get)
        out = permed(sample, keep, operations(placement), clump_of, field)
        low, wide = sector_profile(out.reshape(-1, 3), target.center)
        miss = np.nan_to_num(low - target.low)                  # positive: the hair ends too high
        history.append({"round": round_index + 1, "placement": dict(placement), "correction_mm": correction.round(1).tolist(),
                        "hemline_error_mm": float(np.mean(np.abs(miss))), "width_error_mm": float(np.nanmean(np.abs(wide - target.wide))),
                        "rods_mm": {z: rod_of(z)[0] for z, _ in ZONES}})
        log(f"  round {round_index + 1}: hemline off by {np.mean(np.abs(miss)):.1f} mm, width by {history[-1]['width_error_mm']:.1f} mm, "
            f"placement {placement}, rods {history[-1]['rods_mm']}")
        correction = np.clip(correction + .8 * miss, -40, 90)
    record["rounds"] = history
    record["length_correction_mm"] = dict(zip(SECTORS, correction.round(1).tolist()))

    # the corrected length map on every strand, then salon cuts for it
    full = from_state(state, ids=valid_ids(state))
    goal = np.minimum(full.length, np.maximum(np.minimum(full.length, style.length_m[full.ids]) + sector_weights(full) @ correction / 1000, .02))
    cut_sample = from_state(state, max_strands=cut_strands, seed=7)
    order = np.searchsorted(full.ids, cut_sample.ids)
    began = time.time()
    proposal = fit_plan(cut_sample, goal[order], Options(max_steps=max_cuts))
    log(f"  cuts: {len(proposal.plan['operations'])} operations in {time.time() - began:.0f}s, mean |error| "
        f"{proposal.metrics['mean_abs_mm']:.1f} mm on the fit sample")
    record["cut_fit"] = {"metrics": proposal.metrics, "steps": proposal.steps, "seconds": time.time() - began}
    perm_ops = operations(placement)
    for op in perm_ops:
        zone = op["id"][5:]
        stock, rod_pitch, exact = rods[zone]
        settled_r, settled_p, amount = ps.settled_helix(stock, rod_pitch, TIME_S)
        record["zones"][zone].update({"placement": op["base_placement"], "rod_mm": stock, "rod_exact_mm": exact, "rod_pitch_mm": rod_pitch,
                                      "setting": amount, "settled_radius_mm": settled_r * 1000, "settled_pitch_mm": settled_p * 1000})
    result_plan = {**proposal.plan, "operations": proposal.plan["operations"] + perm_ops}
    return result_plan, goal, full, record


def evaluate(state, plan_, full, target, clump_of, field, goal=None):
    """The plan's result on every strand: cut lengths, settled shapes and the comparison with the target."""
    cuts = [op for op in plan_["operations"] if op["type"] != "perm"]
    perms = [op for op in plan_["operations"] if op["type"] == "perm"]
    keep = keep_lengths(full, cuts)
    shapes = permed(full, keep, perms, clump_of, field)
    rng = np.random.default_rng(0)
    pick = rng.choice(full.count, min(6000, full.count), replace=False)
    result_curl = [curl_of(shapes[i]) for i in pick if keep[i] > .04]
    target_pick = rng.choice(len(target.offsets) - 1, min(6000, len(target.offsets) - 1), replace=False)
    target_curl = [curl_of(target.points[target.offsets[i]:target.offsets[i + 1]]) for i in target_pick]
    curl = {}
    for name, values in (("result", result_curl), ("target", target_curl)):
        values = np.array([v for v in values if np.isfinite(v[0])])
        r, p = helix(values[:, 0], values[:, 1])
        curl[name] = {"curvature_p50": float(np.median(values[:, 0])), "radius_mm_p50": float(np.median(r) * 1000),
                      "pitch_mm_p50": float(np.median(p) * 1000), "strands": int(len(values))}
    report = compare(shapes.reshape(-1, 3), target, curls=curl)
    if goal is not None:
        error = (keep - goal) * 1000
        report["length_vs_goal_mm"] = {"mean_abs": float(np.mean(np.abs(error))), "p90_abs": float(np.quantile(np.abs(error), .9)),
                                       "too_short_over_2mm": float(np.mean(error < -2))}
    return keep, shapes, report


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


def run(asset_config, target_config, out, *, root=".", log=print):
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
    plan_, goal, full, record = plan(state, style, target, clump_of=clump_of, field=field, log=log)
    plan_["asset_id"] = state.config["asset_id"]
    io.save_json(out / "plan.json", plan_)
    np.savez_compressed(out / "length_goal.npz", strand_ids=full.ids, keep_length_m=goal)
    log("evaluating every strand ...")
    keep, shapes, report = evaluate(state, plan_, full, target, clump_of, field, goal)
    cut_only = compare(ps.resample(full, keep).reshape(-1, 3), target)
    before = compare(ps.resample(full, full.length).reshape(-1, 3), target)
    write_result(state, full, shapes, out, f"{state.config['asset_id']}_as_{style.target_id}")
    np.save(out / "clumps.npy", clump_of)
    summary = {"source": str(asset_config), "target": str(target_config), "target_style": style.report, "planning": record,
               "result": report, "cut_only": cut_only, "before": before, "seconds": round(time.time() - began, 1),
               "models": {"cuts": "hair_ops.planner forward model (same as the operators)",
                          "perm": "hair_ops.perm_shape settled-curl model: a geometric prediction, no physics, gravity or hair-hair contact"}}
    io.save_json(out / "report.json", summary)
    log(f"silhouette IoU {report['iou_mean']:.3f} (before {before['iou_mean']:.3f}, cut only {cut_only['iou_mean']:.3f}); "
        f"hemline off by {report['hemline_error_mm']:.1f} mm, width by {report['width_error_mm']:.1f} mm; "
        f"curl radius {report['curl']['result']['radius_mm_p50']:.1f} vs {report['curl']['target']['radius_mm_p50']:.1f} mm")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m hair_ops.restyle", description="以另一份重建的发型为目标，规划剪发和烫发")
    parser.add_argument("--asset-config", required=True)
    parser.add_argument("--target", required=True, help="目标发型的 asset.json（另一份重建）")
    parser.add_argument("--out", required=True)
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    try:
        run(args.asset_config, args.target, args.out, root=args.root)
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
