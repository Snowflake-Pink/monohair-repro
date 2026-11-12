"""Self-made planning problems: cut the asset with a known random plan, then ask the planner to recover it."""
from __future__ import annotations

import time

import numpy as np

from . import sections
from .fit import Options, fit_plan
from .forward import keep_lengths

FAMILY_ODDS = {"level": .3, "plane": .15, "lifted": .25, "stationary": .1, "uniform": .2}


def _random_section(sample, rng, library, free):
    if rng.random() < .4:
        return {}
    if not free:
        return library[rng.integers(1, len(library))][0].selection()
    start, height = rng.uniform(0, 360), np.sort(rng.uniform(*np.quantile(sample.root_height * 1000, [0, 1]), 2))
    selection = {"azimuth_deg": [round(float(start), 1), round(float((start + rng.uniform(70, 220)) % 360), 1)]}
    if rng.random() < .5 and height[1] - height[0] > 25:
        selection["root_height_mm"] = [round(float(height[0]), 1), round(float(height[1]), 1)]
    return selection


def _random_operation(sample, rng, family):
    nose, top = sample.nose_z * 1000, sample.root_height.max() * 1000
    tilt = lambda: [round(float(rng.uniform(-.3, .3)), 3), round(float(rng.uniform(-.3, .3)), 3), 1.]
    if family == "level":
        return {"type": "cut_plane", "height_below_nose_mm": round(float(rng.uniform(10, 200)), 1), "slope": round(float(rng.uniform(-.3, .4)), 3)}
    if family == "plane":
        return {"type": "cut_plane", "guide": {"type": "plane", "point_mm": [0., 0., round(float(nose - rng.uniform(10, 200)), 1)], "normal": tilt()}}
    if family == "lifted":
        return {"type": "cut_lifted", "elevation_deg": round(float(rng.uniform(60, 180)), 1), "overdirection_deg": round(float(rng.uniform(-30, 30)), 1),
                "guide": {"type": "plane", "point_mm": [0., 0., round(float(top + rng.uniform(60, 240)), 1)], "normal": tilt()}}
    if family == "stationary":
        return {"type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [round(float(rng.uniform(-50, 50)), 1),
                round(float(rng.uniform(-150, 50)), 1), round(float(top + rng.uniform(20, 140)), 1)]}}
    return {"type": "cut_length", "length_mm": round(float(rng.uniform(50, max(60, .9 * np.median(sample.length) * 1000))), 1)}


def random_plan(sample, rng, steps, *, free_sections=False, min_share=.03):
    """A plan whose every operation is the one that decides the length of a real share of the strands."""
    library = sections.dictionary(sample)
    names, odds = zip(*FAMILY_ODDS.items())
    for _ in range(40):                                       # an early aggressive cut can leave no room: start over
        operations = []
        for _ in range(60):
            if len(operations) == steps:
                break
            operation = {"id": f"t{len(operations) + 1:02d}", **_random_operation(sample, rng, rng.choice(names, p=odds))}
            selection = _random_section(sample, rng, library, free_sections)
            if selection:
                operation["selection"] = selection
            trial = operations + [operation]
            keep = keep_lengths(sample, trial)
            deciding = [np.mean(keep_lengths(sample, trial[:k] + trial[k + 1:]) > keep + 1e-6) for k in range(len(trial))]
            if min(deciding) >= min_share and np.mean(keep < sample.length - 1e-6) <= .97:
                operations = trial
        if len(operations) == steps:
            break
    else:
        raise ValueError("could not draw a plan with that many effective operations")
    return {"schema_version": "1.0", "asset_id": sample.asset_id, "units": "mm",
            "coordinate_system": "blender_z_up_centered_v1", "operations": operations}


def run(sample, *, cases=12, steps=(1, 2, 3), free_sections=False, options=None, seed=0, progress=None):
    """Recover `cases` random plans; one row per case plus a summary."""
    options = options or Options()
    rng = np.random.default_rng(seed)
    rows = []
    for case in range(cases):
        truth = random_plan(sample, rng, steps[case % len(steps)], free_sections=free_sections)
        target = keep_lengths(sample, truth["operations"])
        began = time.perf_counter()
        proposal = fit_plan(sample, target, options)
        m = proposal.metrics
        rows.append({"case": case, "truth_operations": len(truth["operations"]), "found_operations": len(proposal.plan["operations"]),
                     "mean_abs_mm": m["mean_abs_mm"], "p95_abs_mm": m["p95_abs_mm"], "too_short_fraction": m["too_short_fraction"],
                     "too_short_max_mm": m["too_short_max_mm"], "too_long_fraction": m["too_long_fraction"],
                     "removal_done_fraction": m["removal_done_fraction"], "seconds": time.perf_counter() - began,
                     "truth": truth["operations"], "found": proposal.plan["operations"], "curve": proposal.curve})
        if progress:
            progress(rows[-1])
    column = lambda name: np.array([row[name] for row in rows], float)
    summary = {"cases": cases, "sampled_strands": sample.count, "free_sections": free_sections,
               "mean_abs_mm": float(column("mean_abs_mm").mean()), "median_abs_mm": float(np.median(column("mean_abs_mm"))),
               "worst_mean_abs_mm": float(column("mean_abs_mm").max()),
               "recovered_within_half_mm": float(np.mean(column("mean_abs_mm") < .5)),
               "too_short_fraction_mean": float(column("too_short_fraction").mean()),
               "too_short_fraction_max": float(column("too_short_fraction").max()),
               "extra_operations_mean": float((column("found_operations") - column("truth_operations")).mean()),
               "seconds_mean": float(column("seconds").mean())}
    return {"schema_version": "1.0", "asset_id": sample.asset_id, "options": proposal.options if rows else {}, "summary": summary, "rows": rows}
