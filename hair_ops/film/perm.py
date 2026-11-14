"""The perm in the film: sections wound on rods, processed, rinsed and unwound into curls.

All perm operations of a plan become one step, as in a salon where every zone is wound before the lotion goes on:

  wind     zone by zone, section by section: the comb lifts the section to the angle its rod placement asks for
           (on base: past the scalp normal, half off base: along it, off base: halfway down), then the rod rolls from
           the ends down to the protected root length, winding the hair round it
  process  all rods in, the lotion works for the plan's processing time (shown sped up, with a clock)
  rinse    rinse and neutralise
  remove   rods come out one after another, last wound first; each section drops into its settled curl

Where every strand ends up comes from the same settled-curl model as the plan's prediction (hair_ops.perm_shape via
hair_ops.restyle.permed). Poses, timing and rods are presentation.
"""
from __future__ import annotations

import numpy as np

from ..geometry import unit
from ..operators import lifted_directions
from ..planner.forward import selection_mask
from . import scene as sc

WIND = (1.05, 2.05)          # nominal seconds of a pass: the rod rolls from the ends to the scalp
PERM_NEXT = 2.25
PROCESS, RINSE = 5.0, 2.2    # seconds of film for the processing and the rinse
REMOVE_GAP = .11             # between rods coming out
UNWIND = .7                  # a section drops into its curl over this long
ELEVATION = {"on_base": 112., "half_off_base": 90., "off_base": 50.}
ZONE_NAMES = {"fringe": "刘海区", "top": "顶区", "left": "左侧区", "right": "右侧区", "back": "后区", "front": "前区"}
PLACEMENT_ZH = {"on_base": "压底（发根最蓬）", "half_off_base": "半压底", "off_base": "不压底（发根贴伏）"}
# rods are colour coded by diameter, like a salon set
ROD_COLOURS = {8: (.62, .18, .22), 10: (.86, .52, .16), 12: (.86, .30, .52), 14: (.36, .52, .86), 16: (.95, .82, .24),
               18: (.45, .72, .40), 20: (.55, .38, .78), 22: (.92, .92, .9), 25: (.3, .3, .32), 28: (.2, .55, .6), 32: (.6, .45, .3)}


def rod_colour(diameter):
    return ROD_COLOURS.get(int(round(diameter)), (.7, .7, .72))


def zone_of(operation):
    return operation["id"][5:] if operation["id"].startswith("perm_") else operation["id"]


def build_perm_step(sample, index, operations, keep, post, options, head):
    """One film step for every perm operation (in plan order); `post` holds the settled curls (n, CURVE, 3)."""
    n = sample.count
    passes, groups, rods = [], [], []
    selected = np.zeros(n, bool)
    strand = {"direction": np.zeros((n, 3)), "c_max": np.zeros(n), "finger_arc": np.zeros(n), "squeeze": np.zeros((n, 3)),
              "bun": np.zeros((n, 3)), "moving": np.zeros(n, bool), "clipped": np.zeros(n, bool), "comb_time": np.ones(n),
              "t_lift": np.full(n, sc.NEVER), "t_cut": np.full(n, sc.NEVER), "t_release": np.full(n, sc.NEVER),
              "t_drop": np.full(n, sc.NEVER), "rod": np.zeros((n, 4)), "axis": np.zeros((n, 4)), "wind": np.zeros((n, 4))}
    t, k = sc.STEP_INTRO, 0
    detail = int(options.get("detail", 2))
    rng = np.random.default_rng(300 + index)
    technique = []
    for operation in operations:
        zone = zone_of(operation)
        members = selection_mask(sample, operation.get("selection", {})) & (keep > operation.get("root_protect_mm", 18) / 1000 + .015)
        members &= ~selected
        selected |= members
        placement = operation.get("base_placement", "half_off_base")
        technique.append((ZONE_NAMES.get(zone, zone), f"{operation['rod_diameter_mm']:.0f} mm 卷杠 · {PLACEMENT_ZH[placement]}"))
        base = lifted_directions(sample.normals, ELEVATION[placement], 0)
        never_cut = np.zeros(n, bool)
        for group in sc._subsections(sample, members, "held", {"width_deg": options.get("width_deg", 24), "piece_m": .045, "max_passes": 14}):
            part, geo = sc._held_pass(sample, group, keep, keep, never_cut, base, False)
            scale = 1. if k < detail else sc.FAST
            p = sc.Pass(k, group, t, scale, k < detail, False, 0, **geo)
            radius = operation["rod_diameter_mm"] / 2000
            start_arc = operation.get("root_protect_mm", 18) / 1000 + radius
            jitter = rng.random(len(group))
            strand["moving"][group] = True
            strand["direction"][group] = part["direction"]
            strand["c_max"][group] = keep[group]
            strand["t_lift"][group] = p.at(sc.COMB[0]) + .06 * scale * jitter
            strand["comb_time"][group] = (sc.COMB[1] - sc.COMB[0]) * scale
            reach = float(keep[group].max())
            side = unit(np.cross(p.axis, p.lift), p.normal)
            strand["rod"][group] = np.c_[np.tile(side, (len(group), 1)), np.full(len(group), radius)]
            strand["axis"][group] = np.c_[np.tile(p.axis, (len(group), 1)), np.full(len(group), p.at(WIND[0]))]
            strand["wind"][group] = np.c_[np.full(len(group), reach), np.full(len(group), start_arc),
                                          np.full(len(group), (WIND[1] - WIND[0]) * scale), np.zeros(len(group))]
            roots = sample.roots[group]
            rods.append({"pass": k, "zone": zone, "diameter_mm": operation["rod_diameter_mm"], "radius": radius, "axis": p.axis,
                         "side": side, "lift": p.lift, "root": roots.mean(0), "direction": unit(part["direction"].mean(0), p.lift),
                         "reach": reach, "start_arc": start_arc, "half_width": p.half_width, "colour": rod_colour(operation["rod_diameter_mm"]),
                         "t_wind": p.at(WIND[0]), "wind_time": (WIND[1] - WIND[0]) * scale, "t_comb": p.at(sc.COMB[0]),
                         "placement": placement})
            passes.append(p)
            groups.append(group)
            t = p.at(PERM_NEXT)
            k += 1
    wound = t + .4
    process = (wound, wound + PROCESS)
    rinse = (process[1], process[1] + RINSE)
    removal = rinse[1] + .3
    for j, rod in enumerate(reversed(rods)):              # the last rod wound comes out first
        rod["t_remove"] = removal + j * REMOVE_GAP
        strand["wind"][groups[rod["pass"]], 3] = rod["t_remove"]
    end = removal + len(rods) * REMOVE_GAP + UNWIND + .6
    title = options.get("title", "烫发")
    purpose = options.get("purpose", "按目标发型的卷度选卷杠：卷越紧，卷杠越细。分区上杠，药水作用后拆杠出卷。")
    step = sc.Step(index, {"id": "perm", "type": "perm", "operations": operations}, "perm", title, purpose, "各区", title,
                   options.get("phase", "烫发"), purpose, technique, selected, np.zeros(n, bool), keep, keep, passes, strand,
                   None, end + sc.SETTLE, float(selected.mean()), 0., detail)
    step.perm = {"rods": rods, "process": process, "rinse": rinse, "removal": removal, "wound": wound, "post": post,
                 "time_s": max(op["time_s"] for op in operations)}
    return step


def rod_position(rod, local):
    """Centre of a rod at step-local time, or None when it is not on the head."""
    if local < rod["t_wind"] - .08 or local > rod["t_remove"] + .35:
        return None
    w = sc._ease((local - rod["t_wind"]) / rod["wind_time"])
    d = rod["reach"] + (rod["start_arc"] - rod["reach"]) * w
    centre = rod["root"] + rod["direction"] * d + rod["side"] * rod["radius"]
    if local > rod["t_remove"]:                          # slides out sideways
        centre = centre + rod["axis"] * (rod["half_width"] + .03) * sc._ease((local - rod["t_remove"]) / .35)
    return centre


def camera_keys(step, start, center, radius, head_center, previous):
    """An overview, close-ups of the first rods, a glide over the rest, a turn round all rods while the lotion works,
    and a closer look as the rods come out."""
    keys, last = [], previous
    view = lambda d: sc._view_from(d)
    zone = unit(np.r_[step.passes[0].root[:2] - head_center[:2], 0.], [0, -1., 0])
    azimuth = sc._turn(last, view(zone)[0] + 20)
    keys.append((start + 1.4, azimuth, 16., center, radius * .9))
    last = azimuth
    for p in step.passes:
        if not p.detail:
            continue
        outward = unit(np.r_[p.finger[:2] - head_center[:2], 0.], p.hair)
        side = unit(p.normal * .7 + outward * .7 + np.array([0, 0, .2]))
        az = sc._turn(last, view(side)[0])
        target = .5 * p.finger + .5 * p.root
        keys.append((start + p.at(sc.COMB[0]) - .1, az, 14., target, .2))
        keys.append((start + p.at(WIND[1]) + .1, az + 6, 14., target, .2))
        last = az + 6
    fast = [p for p in step.passes if not p.detail]
    if fast:
        facing = lambda p: view(unit(np.r_[p.root[:2] - head_center[:2], 0.], [0, -1., 0]))[0]
        a0 = sc._turn(last, facing(fast[0]) + 15)
        keys.append((start + fast[0].start + .35, a0, 18., center, radius * .85))
        a1 = a0
        for p in fast[1:]:
            a1 = sc._turn(a1, facing(p) + 15)
        keys.append((start + fast[-1].at(PERM_NEXT), a1, 18., center, radius * .85))
        last = a1
    process = step.perm["process"]
    keys.append((start + process[0], last + 10, 20., center, radius * .9))
    keys.append((start + step.perm["rinse"][1], last + 250, 20., center, radius * .9))
    last += 250
    keys.append((start + step.perm["removal"] + .3, last + 15, 12., center, radius * .85))
    keys.append((start + step.duration - .5, last + 40, 10., center, radius * .9))
    return keys, last + 40
