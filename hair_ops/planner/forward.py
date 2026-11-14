"""Keep lengths of cut-type operations, computed on a StrandSample.

This mirrors `operators._cut` rule for rule (selection, first plane crossing,
lifted rays, jitter, protection), so a plan can be scored thousands of times
without rebuilding curves. `tests/operations/test_planner_forward.py` holds it
to the real operators. Perm is outside its scope: it never changes a length,
but it resamples the pose that later plane cuts read.
"""
from __future__ import annotations

import numpy as np

from ..geometry import unit
from ..model import select
from ..operators import lifted_directions, stable_random
from .sample import dot3

CUT_TYPES = ("cut_plane", "cut_lifted", "cut_length", "thin")
UNTOUCHED = np.inf
LENGTH_MAPS = {}                    # length_map name -> (sorted strand IDs, keep lengths), see use_length_maps


def use_length_maps(plan, plan_dir):
    """Read the length maps a plan's `cut_length` operations name (relative to the plan's directory), so that the
    forward model can evaluate them like the operators do."""
    from pathlib import Path
    for operation in plan["operations"]:
        if operation.get("type") == "cut_length" and "length_map" in operation:
            with np.load((Path(plan_dir) / operation["length_map"]).resolve(), allow_pickle=False) as data:
                ids, lengths = np.asarray(data["strand_ids"], np.int64), np.asarray(data["keep_length_m"], float)
            order = np.argsort(ids)
            LENGTH_MAPS[operation["length_map"]] = (ids[order], lengths[order])


class _View:
    """The fields `model.select` reads, restricted to the sample."""

    def __init__(self, sample):
        self.labels, self.roots, self.region_center, self.count = sample.labels, sample.roots, sample.region_center, sample.count


def selection_mask(sample, selection):
    selection = dict(selection or {})
    ids = selection.pop("strand_ids", None)
    mask = select(_View(sample), selection)
    if ids is not None:
        mask &= np.isin(sample.ids, np.asarray(ids, dtype=np.int64))
    return mask


def plane_of(sample, operation):
    """(point, unit normal) of a cut_plane operation, in working metres."""
    guide = operation.get("guide")
    if guide:
        return np.asarray(guide["point_mm"], float) / 1000, unit(guide["normal"])
    return (np.array([0., 0., sample.nose_z - operation["height_below_nose_mm"] / 1000]),
            unit([0, -operation.get("slope", 0), 1]))


def first_crossing(sample, point, normal, jitter=None):
    """Material length of each strand's first positive-to-negative plane crossing; UNTOUCHED if none."""
    f = dot3(sample.points, normal) - float(np.dot(point, normal))
    if jitter is not None:
        f = f - np.repeat(jitter, np.diff(sample.offsets))
    start = sample.offsets[:-1]
    hit = np.zeros(len(f), dtype=bool)
    hit[:-1] = (f[:-1] >= 0) & (f[1:] < 0)
    hit[sample.offsets[1:] - 1] = False            # the last point of a strand starts no segment
    index = np.where(hit, np.arange(len(f)), len(f))
    j = np.minimum.reduceat(index, start)
    found = (j < len(f)) & (f[start] >= -1e-10)    # a root already behind the plane is unreachable
    j = np.where(found, j, start)
    fraction = f[j] / np.where(found, f[j] - f[j + 1], 1.)
    return np.where(found, sample.arc[j] + fraction * (sample.arc[j + 1] - sample.arc[j]), UNTOUCHED)


def wanted_lengths(sample, operation, before, mask):
    """Length each strand would keep under ONE operation, before the protection rules."""
    kind = operation["type"]
    if kind not in CUT_TYPES:
        raise ValueError(f"planning-time evaluation covers cut operations only, not {kind}")
    seed = operation.get("seed", 7)
    amount = operation.get("jitter_mm", 0) / 1000
    jitter = (2 * stable_random(sample.ids, seed) - 1) * amount if amount else np.zeros(sample.count)
    wanted = np.full(sample.count, UNTOUCHED)
    if kind == "cut_length":
        if "length_map" in operation:
            if operation["length_map"] not in LENGTH_MAPS:
                raise ValueError("length_map operations need forward.use_length_maps(plan, plan_dir) first")
            ids, lengths = LENGTH_MAPS[operation["length_map"]]
            at = np.minimum(np.searchsorted(ids, sample.ids), len(ids) - 1)
            covered = ids[at] == sample.ids
            wanted[mask & covered] = lengths[at][mask & covered] + jitter[mask & covered]
        else:
            wanted[mask] = operation["length_mm"] / 1000 + jitter[mask]
    elif kind == "thin":
        chosen = mask & (stable_random(sample.ids, seed) < operation["probability"])
        lo, hi = operation["keep_fraction_range"]
        wanted[chosen] = before[chosen] * (lo + (hi - lo) * stable_random(sample.ids[chosen], seed + 1))
    elif kind == "cut_lifted":
        guide = operation["guide"]
        if guide["type"] == "stationary":
            wanted[mask] = np.linalg.norm(np.asarray(guide["point_mm"]) / 1000 - sample.roots[mask], axis=1) + jitter[mask]
        else:
            direction = lifted_directions(sample.normals[mask], operation.get("elevation_deg", 90), operation.get("overdirection_deg", 0))
            normal = unit(guide["normal"])
            numerator = dot3(np.asarray(guide["point_mm"]) / 1000 - sample.roots[mask], normal)
            denominator = dot3(direction, normal)
            distance = np.divide(numerator, denominator, out=np.full(len(numerator), np.inf), where=np.abs(denominator) > 1e-10)
            reachable = np.isfinite(distance) & (distance > 0)
            wanted[mask] = np.where(reachable, distance + jitter[mask], UNTOUCHED)
    else:
        point, normal = plane_of(sample, operation)
        crossing = first_crossing(sample, point, normal, jitter if amount else None)
        wanted[mask] = crossing[mask]
    return wanted


def cut_to(before, wanted, mask, min_keep_m):
    """`_cut`'s final rule: a strand that would end below the protected length stays whole."""
    cut = mask & (wanted >= min_keep_m - 1e-12) & (wanted < before - 1e-10)
    return np.where(cut, wanted, before), cut


def apply_operation(sample, operation, before):
    if operation["type"] == "dye":
        return before, np.zeros(sample.count, dtype=bool)
    mask = selection_mask(sample, operation.get("selection", {}))
    wanted = wanted_lengths(sample, operation, before, mask)
    return cut_to(before, wanted, mask, operation.get("min_keep_length_mm", 20) / 1000)


def keep_lengths(sample, operations, start=None, *, detail=False):
    """Material length kept by every sampled strand after a sequence of operations."""
    keep = sample.length.copy() if start is None else np.asarray(start, float).copy()
    records = []
    for operation in operations:
        keep_next, cut = apply_operation(sample, operation, keep)
        if detail:
            records.append({"id": operation["id"], "type": operation["type"], "changed_strands": int(cut.sum()),
                            "mean_removed_mm": float((keep - keep_next)[cut].mean() * 1000) if cut.any() else 0.,
                            "changed": cut})
        keep = keep_next
    return (keep, records) if detail else keep
