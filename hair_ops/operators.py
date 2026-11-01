"""Sequential C operators. Selection always uses ORIGINAL roots and IDs."""
from __future__ import annotations

from pathlib import Path
import math

import numpy as np

from . import io
from .appearance import hex_to_linear, initial_colors
from .geometry import (arclength, helix_parameters, interpolate, normal_to,
                       perm_batch, truncate_pair, unit)
from .model import select


def stable_random(ids, seed):
    mask = (1 << 64) - 1
    code = np.asarray(ids, np.uint64) ^ np.uint64(((seed + 1) * 0x9e3779b97f4a7c15) & mask)
    with np.errstate(over="ignore"):
        code = (code ^ (code >> 30)) * np.uint64(0xbf58476d1ce4e5b9)
        code = (code ^ (code >> 27)) * np.uint64(0x94d049bb133111eb)
    return ((code ^ (code >> 31)) >> 11).astype(float) / (1 << 53)


def setting_amount(time_s, tau_set_s=600., max_setting=.85, washes=0, wash_decay_cycles=20., springback_fraction=0.):
    return float(max_setting * (-math.expm1(-time_s / tau_set_s))
                 * math.exp(-washes / wash_decay_cycles) * (1 - springback_fraction))


def lifted_directions(normals, elevation_deg, overdirection_deg):
    n = unit(normals, [0, 0, 1])
    fall = normal_to(n, np.array([0., 0., -1.]))
    across = np.cross(n, fall)
    phi, elevation = np.radians(overdirection_deg), np.radians(elevation_deg)
    comb = np.cos(phi) * fall + np.sin(phi) * across
    return unit(np.cos(elevation) * comb + np.sin(elevation) * n)


def _cut(state, operation, mask, plan_dir):
    before = state.lengths()
    wanted = before.copy()
    reasons = {"protected": 0, "unreachable": 0, "no_intersection": 0}
    ids = np.flatnonzero(mask)
    kind = operation["type"]
    jitter = (2 * stable_random(np.arange(state.count), operation.get("seed", 7)) - 1) * operation.get("jitter_mm", 0) / 1000
    if kind == "cut_length":
        if "length_map" in operation:
            path = (Path(plan_dir) / operation["length_map"]).resolve()
            with np.load(path, allow_pickle=False) as data:
                if set(data.files) != {"strand_ids", "keep_length_m"}:
                    raise ValueError("length map needs exactly strand_ids and keep_length_m")
                original_ids, lengths = data["strand_ids"], data["keep_length_m"]
                if (original_ids.dtype.kind not in "iu" or original_ids.ndim != 1 or lengths.shape != original_ids.shape
                        or len(np.unique(original_ids)) != len(original_ids) or np.any(original_ids >= state.count)
                        or np.any(original_ids < 0) or not np.isfinite(lengths).all() or np.any(lengths <= 0)):
                    raise ValueError("invalid original strand IDs or lengths in length map")
                if not np.isin(ids, original_ids).all():
                    raise ValueError("length map must cover every selected original strand ID")
                wanted[original_ids] = lengths
        else:
            wanted[ids] = operation["length_mm"] / 1000
        wanted += jitter
    elif kind == "thin":
        probability = stable_random(np.arange(state.count), operation.get("seed", 7))
        mask = mask & (probability < operation["probability"])
        ids = np.flatnonzero(mask)
        lo, hi = operation["keep_fraction_range"]
        fraction = lo + (hi - lo) * stable_random(ids, operation.get("seed", 7) + 1)
        wanted[ids] = before[ids] * fraction
    elif kind == "cut_lifted":
        guide = operation["guide"]
        if guide["type"] == "stationary":
            wanted[ids] = np.linalg.norm(np.asarray(guide["point_mm"]) / 1000 - state.roots[ids], axis=1) + jitter[ids]
        else:
            direction = lifted_directions(state.root_normals[ids], operation.get("elevation_deg", 90), operation.get("overdirection_deg", 0))
            normal = unit(guide["normal"])
            numerator = (np.asarray(guide["point_mm"]) / 1000 - state.roots[ids]) @ normal
            denominator = direction @ normal
            distances = np.divide(numerator, denominator, out=np.full(len(ids), np.inf), where=np.abs(denominator) > 1e-10)
            unreachable = (~np.isfinite(distances)) | (distances <= 0)
            reasons["unreachable"] += int(unreachable.sum())
            wanted[ids] = np.where(unreachable, before[ids], distances + jitter[ids])
    else:
        guide = operation.get("guide")
        normal = unit(guide["normal"]) if guide else unit([0, -operation.get("slope", 0), 1])
        point = np.asarray(guide["point_mm"]) / 1000 if guide else np.array([0., 0., state.nose_z - operation["height_below_nose_mm"] / 1000])
        for sid in ids:
            pose = state.rest[sid] if operation.get("pose", "current") == "rest_preview" else state.current[sid]
            q = io.working(pose, state.shift)
            if len(q) < 2:
                continue
            f = (q - point) @ normal - jitter[sid]
            if f[0] < -1e-10:
                reasons["unreachable"] += 1
                continue
            hits = np.flatnonzero((f[:-1] >= 0) & (f[1:] < 0))
            if not len(hits):
                reasons["no_intersection"] += 1
                continue
            j = int(hits[0]); fraction = f[j] / (f[j] - f[j + 1])
            s = arclength(state.current[sid])
            wanted[sid] = s[j] + fraction * (s[j + 1] - s[j])
    minimum = operation.get("min_keep_length_mm", 20) / 1000
    changed = []
    for sid in ids:
        if len(state.current[sid]) < 2:
            continue
        if wanted[sid] < minimum - 1e-12:
            reasons["protected"] += 1
            continue
        if wanted[sid] >= before[sid] - 1e-10:
            continue
        c, r, s = truncate_pair(state.current[sid], state.rest[sid], state.material_s[sid], wanted[sid])
        state.current[sid], state.rest[sid], state.material_s[sid] = c, r, s
        changed.append(int(sid))
    return {"selected_strands": int(mask.sum()), "changed_strands": len(changed), "changed_ids": changed,
            "removed_length_m": float(np.maximum(0, before - state.lengths()).sum()), **reasons}


def _perm(state, operation, mask, plan_dir, progress):
    ids = np.flatnonzero(mask)
    params = {"tau_set_s": 600., "max_setting": .85, "wash_decay_cycles": 20.}
    provenance = "assumed_demo_parameters"
    if "calibration_file" in operation:
        calibrated = io.read_json((Path(plan_dir) / operation["calibration_file"]).resolve())
        if calibrated.get("schema_version") != "1.0" or calibrated.get("model") != "first_order_effective_curvature":
            raise ValueError("unsupported calibration model")
        if not isinstance(calibrated.get("parameters"), dict) or set(calibrated["parameters"]) != set(params):
            raise ValueError("calibration parameters must contain exactly tau_set_s, max_setting and wash_decay_cycles")
        params.update(calibrated["parameters"])
        provenance = calibrated.get("data_source", "unverified")
    params.update({key: operation[key] for key in params if key in operation})
    if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) for v in params.values()) or not 0 <= params["max_setting"] <= 1 or min(params["tau_set_s"], params["wash_decay_cycles"]) <= 0:
        raise ValueError("invalid kinetics parameters")
    amount = setting_amount(operation["time_s"], **params, washes=operation.get("washes", 0), springback_fraction=operation.get("springback_fraction", 0))
    curvature, torsion = helix_parameters(operation["rod_diameter_mm"], operation.get("pitch_mm", 0) if operation.get("wrap", "planar") == "spiral" else 0, operation.get("handedness", 1))
    result = {"selected_strands": len(ids), "changed_strands": 0, "changed_ids": [], "too_short": 0,
              "effective_setting": amount, "rod_curvature_m_inv": curvature, "rod_geometric_torsion_m_inv": torsion,
              "kinetics": params, "parameter_source": provenance, "springback_model": "optional empirical curvature loss; not force-based rebound"}
    if amount <= 1e-15:
        return result
    step = min(operation.get("step_mm", 2) / 1000, (operation["rod_diameter_mm"] / 2000) * np.pi / 12)
    zone = operation.get("zone", {"from_tip_mm": 60})
    point_total = sum(len(q) for q in state.current)
    for start in range(0, len(ids), 2048):
        prepared, segments, preferences = [], [], []
        for sid in ids[start:start + 2048]:
            current, rest = state.current[sid], state.rest[sid]
            s = arclength(current)
            if len(s) < 3 or s[-1] <= 1e-9:
                result["too_short"] += 1
                continue
            length = s[-1]
            if "from_tip_mm" in zone:
                lo, hi = max(0., length - zone["from_tip_mm"] / 1000), length
            elif "start_fraction" in zone:
                lo, hi = zone["start_fraction"] * length, zone["end_fraction"] * length
            else:
                lo, hi = zone["start_mm"] / 1000, min(length, zone["end_mm"] / 1000)
            lo = max(lo, operation.get("root_protect_mm", 20) / 1000)
            if hi - lo < step * 2:
                result["too_short"] += 1
                continue
            grid = np.unique(np.r_[s, lo, hi, np.arange(lo, hi, step)])
            if len(grid) > 65535 or point_total + len(grid) - len(s) > 50_000_000:
                raise ValueError("perm sampling exceeds the declared 50M point / uint16 strand budget; use a coarser step or smaller selection")
            c, r = interpolate(current, s, grid), interpolate(rest, s, grid)
            material = np.interp(grid, s, state.material_s[sid])
            a, b = int(np.searchsorted(grid, lo)), int(np.searchsorted(grid, hi))
            segment = io.working(r[a:b + 1], state.shift)
            preference = state.root_normals[sid] * (-1 if operation.get("direction", "inward") == "inward" else 1)
            segments.append(segment); preferences.append(preference)
            prepared.append((int(sid), c, r, material, a, b))
            point_total += len(grid) - len(s)
        if not prepared:
            continue
        edited, rotations = perm_batch(segments, preferences, curvature=curvature, torsion=torsion, amount=amount,
                                       transition_m=operation.get("transition_mm", 10) / 1000, return_rotation=True)
        for item, q, rotation in zip(prepared, edited, rotations):
            sid, c, r, material, a, b = item
            old_end = io.working(r[b:b + 1], state.shift)[0]
            if b + 1 < len(r):
                tail = io.working(r[b + 1:], state.shift)
                tail = (tail - old_end) @ rotation.T + q[-1]
                r[b + 1:] = io.native(tail, state.shift)
            original_anchor = r[a].copy()
            r[a:b + 1] = io.native(q, state.shift)
            r[a] = original_anchor
            state.current[sid], state.rest[sid], state.material_s[sid] = c, r, material
            result["changed_ids"].append(sid)
        if progress:
            progress(min(start + 2048, len(ids)) / max(1, len(ids)))
    result["changed_strands"] = len(result["changed_ids"])
    return result


def _dye(state, operation, mask):
    target = hex_to_linear(operation["color"])
    strength = operation.get("strength", 1.)
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not math.isfinite(strength) or not 0 <= strength <= 1:
        raise ValueError("dye strength must be between 0 and 1")
    if state.colors_linear is None:
        state.colors_linear = initial_colors(state.config, state.count)
    ids = np.flatnonzero(mask)
    before = state.colors_linear[ids].copy()
    after = (before * (1 - strength) + target * strength).astype("<f4")
    changed = ids[np.any(np.abs(after - before) > 1e-7, axis=1)]
    state.colors_linear[ids] = after
    return {"selected_strands": len(ids), "changed_strands": len(changed), "changed_ids": changed.tolist(),
            "color": operation["color"].lower(), "strength": strength, "color_space": "linear_srgb",
            "appearance_model": "whole_strand_color_blend; not pigment or bleaching chemistry"}


def execute(state, operation, plan_dir, progress=None):
    mask = select(state, operation.get("selection", {}))
    if operation["type"] == "dye":
        return _dye(state, operation, mask)
    if operation["type"] == "perm":
        return _perm(state, operation, mask, plan_dir, progress)
    return _cut(state, operation, mask, plan_dir)
