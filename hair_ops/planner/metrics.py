"""Length agreement between a planned result and its target."""
from __future__ import annotations

import numpy as np

from ..model import REGIONS


def loss(keep, target, over_weight):
    """Squared length error in m^2; cutting below the target costs `over_weight` times more."""
    error = keep - target
    return float(np.sum(np.where(error >= 0, 1., over_weight) * error * error))


def compare(keep, target, original, *, tol_mm=2.):
    """Signed error is kept - target: positive is still too long, negative is cut too short."""
    if not len(keep):
        return {"strands": 0}
    error = (keep - target) * 1000
    needed = np.maximum(original - target, 0) * 1000
    under, over = np.maximum(error, 0), np.maximum(-error, 0)
    return {"strands": int(len(keep)),
            "mean_abs_mm": float(np.abs(error).mean()), "rmse_mm": float(np.sqrt(np.mean(error * error))),
            "p95_abs_mm": float(np.percentile(np.abs(error), 95)), "max_abs_mm": float(np.abs(error).max()),
            "within_tol_fraction": float(np.mean(np.abs(error) <= tol_mm)),
            "too_long_fraction": float(np.mean(error > tol_mm)), "too_long_mean_mm": float(under.mean()),
            "too_short_fraction": float(np.mean(error < -tol_mm)), "too_short_max_mm": float(over.max()),
            "needs_cut_fraction": float(np.mean(needed > tol_mm)),
            "removal_done_fraction": float(1 - under.sum() / needed.sum()) if needed.sum() > 0 else 1.,
            "tol_mm": tol_mm}


def by_region(sample, keep, target, *, tol_mm=2.):
    return {name: compare(keep[sample.labels == i], target[sample.labels == i], sample.length[sample.labels == i], tol_mm=tol_mm)
            for i, name in enumerate(REGIONS)}


def height_bands(sample, bands=3):
    """Root-height tertiles (low to high) used to describe where on the head something happens."""
    edges = np.quantile(sample.root_height, np.linspace(0, 1, bands + 1))
    index = np.clip(np.searchsorted(edges, sample.root_height, side="right") - 1, 0, bands - 1)
    return index, edges


def grid(sample, keep, target, *, bands=3):
    """Mean lengths and error per region and root-height band: a coarse picture of the head."""
    band, edges = height_bands(sample, bands)
    rows = []
    for i, name in enumerate(REGIONS):
        for b in range(bands):
            cell = (sample.labels == i) & (band == b)
            if not cell.any():
                continue
            error = (keep[cell] - target[cell]) * 1000
            rows.append({"region": name, "band": b, "root_height_mm": [float(edges[b] * 1000), float(edges[b + 1] * 1000)],
                         "strands": int(cell.sum()), "original_mm": float(sample.length[cell].mean() * 1000),
                         "target_mm": float(target[cell].mean() * 1000), "kept_mm": float(keep[cell].mean() * 1000),
                         "too_long_mean_mm": float(np.maximum(error, 0).mean()), "too_short_mean_mm": float(np.maximum(-error, 0).mean())})
    return rows
