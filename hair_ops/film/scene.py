"""What moves when in the haircut film, derived from an asset, a plan and an optional script.

A plan says how long every strand ends up after each cut. A stylist also
decides how to get there: how to split the zone into subsections, how far to
lift each one, where to hold it and in what order to work. This module turns
each cut into such a procedure, a sequence of passes over subsections, and
schedules every pass: the comb lifts the subsection off the scalp, the
fingers take it, the scissors cut along the fingers, the tails drop and the
subsection is released. Horizontal subsections that wait their turn are
clipped up out of the way.

Keep lengths come from the planner's forward model, so the film ends at the
plan's result. Poses, timing and props are presentation.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..geometry import unit
from ..operators import lifted_directions
from ..planner import sample as sampling
from ..planner.forward import CUT_TYPES, apply_operation, selection_mask
from ..planner.sections import describe
from ..planner.sheet import step_text

NEVER = 1e6
# a pass at full speed, in seconds from its start (see Pass.at)
DROP = .55                  # a clipped subsection falls from its clip before it is combed
COMB = (.15, 1.0)           # the comb travels from the roots to where the fingers will hold
FINGERS = (.7, 1.05)        # the fingers slide in and close on the subsection
CUT = (1.25, 1.95)          # the scissors travel along the fingers
RELEASE = 2.1               # the fingers open and the subsection falls back, roots first
NEXT = 2.45                 # the next pass starts
FAST = .34                  # time scale of the passes after the first detailed ones
STEP_INTRO, SETTLE = 2.6, 1.8
INTRO, SECTIONS, OUTRO = 3.8, 5.2, 8.0
CLIP = (.6, 1.6)            # waiting subsections are clipped up, step-local seconds
FALL = 1.4                  # cut tails are drawn this long
CURVE = 64                  # samples per strand of the natural curve texture

PHASE_OF = {"cut_plane": "定外轮廓", "cut_lifted": "层次", "cut_length": "层次", "thin": "质感"}


@dataclass
class Pass:
    index: int
    members: np.ndarray         # strand indices of the subsection
    start: float                # step-local seconds
    scale: float                # seconds per nominal second: 1 when shown in detail
    detail: bool
    clipped: bool               # the subsection waited in a clip and drops first
    cuts: int                   # strands of the subsection this pass shortens
    finger: np.ndarray          # middle of the finger line
    axis: np.ndarray            # along the fingers and the cut line
    normal: np.ndarray          # across the subsection (the fingers lie on either side)
    hair: np.ndarray            # along the strands at the fingers, towards the tips
    half_width: float
    comb_path: np.ndarray       # comb positions from the roots to the fingers
    cut_offset: float           # how far beyond the fingers the cut line lies
    root: np.ndarray            # middle of the subsection's roots
    fall: np.ndarray            # 0 degrees there: down along the scalp
    lift: np.ndarray            # mean held direction
    elevation: float            # degrees between the two

    def at(self, nominal):
        return self.start + (DROP if self.clipped else 0.) * self.scale + nominal * self.scale

    @property
    def end(self):
        return self.at(RELEASE) + .9 * self.scale + .5


@dataclass
class Step:
    index: int
    operation: dict
    kind: str                   # "fall": cut in natural fall; "held": lifted; "point": point cutting
    name: str
    how: str
    section: str
    title: str
    phase: str
    purpose: str
    technique: list
    selected: np.ndarray
    changed: np.ndarray
    keep_before: np.ndarray
    keep_after: np.ndarray
    passes: list
    strand: dict                # per-strand schedule and poses (arrays over the sample)
    guide: dict | None
    duration: float
    share_cut: float
    mean_removed_mm: float
    detail_passes: int

    def current_pass(self, local):
        """The latest pass that has started (the first one before any has)."""
        started = [p for p in self.passes if p.start <= local]
        return started[-1] if started else (self.passes[0] if self.passes else None)


@dataclass
class Zone:
    name: str
    color: tuple
    mask: np.ndarray


@dataclass
class Scene:
    sample: object
    curves: np.ndarray          # (strands, CURVE, 3) natural shape of every strand
    steps: list
    zones: list
    bust_v: np.ndarray
    bust_f: np.ndarray
    center: np.ndarray          # head axis and mid height of the hair
    radius: float
    head: np.ndarray            # middle of the scalp
    head_center: np.ndarray     # ellipsoid around the skull, to keep moving hair outside it
    head_radii: np.ndarray
    floor_z: float
    asset_id: str
    total_strands: int
    skipped: list
    title: str
    camera_keys: list           # (t, azimuth, elevation, target, radius), film time
    bust_uv: np.ndarray | None = None       # (triangles, 3, 2) texture coordinates of a photo-textured head
    bust_texture: str | None = None         # path of its atlas
    post_curves: np.ndarray | None = None   # (strands, CURVE, 3) settled curls after the perm, over the final keep length
    permed: np.ndarray | None = None        # strands the perm curls
    post_length: np.ndarray | None = None   # the length each settled curl is sampled over (the length at perm time)

    @property
    def step_start(self):
        starts, t = [], INTRO + SECTIONS
        for step in self.steps:
            starts.append(t)
            t += step.duration
        return starts

    @property
    def duration(self):
        return INTRO + SECTIONS + sum(step.duration for step in self.steps) + OUTRO

    @property
    def final_keep(self):
        return self.steps[-1].keep_after if self.steps else self.sample.length


def _ease(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _arc(azimuth):
    """Start and span (deg) of the shortest arc holding these azimuths; a nearly full circle starts at the front left."""
    ordered = np.sort(azimuth % 360)
    gaps = np.diff(np.r_[ordered, ordered[0] + 360])
    cut = int(np.argmax(gaps))
    if gaps[cut] < 40:
        return 235., 360.
    start = ordered[(cut + 1) % len(ordered)]
    return float(start), float((ordered[cut] - start) % 360)


def _principal(points, fallback):
    centred = points - points.mean(0)
    if len(points) < 3 or not np.isfinite(centred).all() or np.abs(centred).max() < 1e-9:
        return unit(fallback)
    _, _, vt = np.linalg.svd(centred, full_matrices=False)
    return vt[0]


def natural_curves(sample, count=CURVE):
    """Every strand's natural shape resampled at `count` evenly spaced arc lengths."""
    return np.stack([sample.point_at(sample.length * f) for f in np.linspace(0, 1, count)], axis=1)


def _head_ellipsoid(sample):
    low, high = sample.roots.min(0), sample.roots.max(0)
    radii = np.array([(high[0] - low[0]) / 2 + .004, (high[1] - low[1]) / 2 + .004, .11])
    center = np.array([(high[0] + low[0]) / 2, (high[1] + low[1]) / 2, high[2] + .004 - radii[2]])
    return center, radii


def _on_ellipsoid(center, radii, direction, scale=1.):
    direction = unit(direction)
    return center + direction * scale / np.sqrt(((direction / radii) ** 2).sum())


def _points_at(sample, members, arcs):
    full = np.zeros(sample.count)
    full[members] = arcs
    return sample.point_at(full)[members]


# ---- subsections ---------------------------------------------------------------------------------------------

def _subsections(sample, members, kind, options, split=True):
    """Groups of strand indices in working order. Long vertical subsections are held in an upper and a lower part."""
    index = np.flatnonzero(members)
    if not len(index):
        return []
    azimuth, height = sample.azimuth_deg[index], sample.root_height[index]
    start, span = _arc(azimuth)
    along = (azimuth - start) % 360
    if options.get("reverse"):
        along = span - along
    if kind in ("held", "point"):
        width = options.get("width_deg", 34 if kind == "held" else 30)
        count = int(np.clip(round(span / width), 2, options.get("max_passes", 10)))
        slot = np.minimum((along / (span + 1e-6) * count).astype(int), count - 1)
        groups = []
        for k in range(count):
            group = index[slot == k]
            reach = np.ptp(sample.root_height[group]) if len(group) else 0.
            pieces = int(np.ceil(reach / options.get("piece_m", .07))) if kind == "held" and split and reach > 0 else 1
            if pieces <= 1:
                groups.append(group)
                continue
            level = sample.root_height[group]
            cut = np.minimum(((level.max() - level) / (reach + 1e-9) * pieces).astype(int), pieces - 1)
            groups += [group[cut == j] for j in range(pieces)]                  # top part first
    else:
        chunks = max(1, int(np.ceil(span / options.get("chunk_deg", 70))))
        chunk = np.minimum((along / (span + 1e-6) * chunks).astype(int), chunks - 1)
        low, high = height.min(), height.max()
        bands = int(np.clip(round((high - low) / options.get("band_m", .03)), 2, options.get("max_bands", 5)))
        band = np.minimum(((height - low) / (high - low + 1e-9) * bands).astype(int), bands - 1)
        groups = []
        if span > 150:                       # far round the head: finish one side before moving on
            for c in range(chunks):
                groups += [index[(chunk == c) & (band == b)] for b in range(bands)]
        else:                                # one zone: a whole band at a time, back and forth
            for b in range(bands):
                order = range(chunks) if b % 2 == 0 else range(chunks - 1, -1, -1)
                groups += [index[(chunk == c) & (band == b)] for c in order]
    groups = [g for g in groups if len(g)]
    floor = max(25, int(.2 * np.median([len(g) for g in groups])))
    merged = []
    for group in groups:                     # a handful of strands is not a subsection of its own
        if merged and len(group) < floor:
            merged[-1] = np.concatenate((merged[-1], group))
        else:
            merged.append(group)
    if len(merged) > 1 and len(merged[0]) < floor:
        merged[1] = np.concatenate((merged[0], merged[1]))
        merged = merged[1:]
    return merged


def _base_directions(sample, operation):
    if operation["type"] == "cut_lifted":
        guide = operation["guide"]
        if guide["type"] == "stationary":
            return unit(np.asarray(guide["point_mm"], float) / 1000 - sample.roots, [0, 0, 1.])
        return lifted_directions(sample.normals, operation.get("elevation_deg", 90), operation.get("overdirection_deg", 0))
    return unit(sample.normals, [0, 0, 1.])                      # uniform layers: straight out from the scalp


def _fall_direction(normal):
    down = np.array([0, 0, -1.])
    return unit(down - normal * np.dot(normal, down), [0, -1., 0])


def _held_pass(sample, members, before, after, changed, base, converge):
    """A subsection combed out and held: towards one point when the guide is a point, else nearly parallel."""
    roots = sample.roots[members]
    cut = changed[members]
    reach = np.where(cut, after[members], before[members])          # held straight up to the cut, or to the tip
    lift = unit(base[members].mean(0))
    towards = base[members] if converge else unit(.2 * base[members] + .8 * lift)
    ends = roots + towards * reach[:, None]
    middle = ends[cut].mean(0) if cut.any() else ends.mean(0)
    spread = roots - roots.mean(0)
    spread -= np.outer(spread @ lift, lift)
    axis = _principal(spread, np.cross(lift, [0, 0, 1.]))
    normal = unit(np.cross(lift, axis), [1., 0, 0])
    axis = unit(np.cross(normal, lift))
    if axis[2] > 0:                                                  # fingers point down when the line is upright
        axis, normal = -axis, -normal
    flat = ends - np.outer((ends - middle) @ normal, normal) * .85    # the subsection is combed flat at the cut
    direction = unit(flat - roots, lift)
    finger_arc = np.where(cut, after[members] - .014, reach)
    hold = roots + direction * finger_arc[:, None]
    finger = hold[cut].mean(0) if cut.any() else (roots + direction * (reach[:, None] - .014)).mean(0)
    offsets = (hold[cut] if cut.any() else hold) - finger
    half = float(np.quantile(np.abs(offsets @ axis), .97)) + .006
    stops = np.median(finger_arc[cut]) if cut.any() else np.median(reach)
    comb = np.array([(roots + direction * (f * stops)).mean(0) for f in np.linspace(.04, 1, 16)])
    fall = _fall_direction(unit(sample.normals[members].mean(0)))
    strand = {"direction": direction, "c_max": np.where(cut, np.minimum(before[members], after[members] + .035), reach),
              "finger_arc": finger_arc, "squeeze": np.zeros((len(members), 3)), "along": (hold - finger) @ axis}
    elevation = float(np.degrees(np.arccos(np.clip(np.dot(fall, lift), -1, 1))))
    return strand, dict(finger=finger, axis=axis, normal=normal, hair=lift, half_width=half, comb_path=comb, cut_offset=.014,
                        root=roots.mean(0), fall=fall, lift=lift, elevation=elevation)


def _fall_pass(sample, members, before, after, changed, head_axis, kind):
    cut = changed[members]
    finger_arc = np.where(cut, after[members] - (.016 if kind == "point" else .012), before[members])
    hold = _points_at(sample, members, finger_arc)
    focus = hold[cut] if cut.any() else hold
    outward = unit(np.c_[focus[:, :2] - head_axis[:2], np.zeros(len(focus))].mean(0), [0, 1., 0])
    above = _points_at(sample, members, np.maximum(finger_arc - .01, 0))
    hair = unit((hold - above)[cut].mean(0) if cut.any() else np.array([0, 0, -1.]), [0, 0, -1.])
    hair = unit(hair - outward * np.dot(hair, outward), [0, 0, -1.])
    axis = unit(np.cross(hair, outward), [1., 0, 0])
    centre = focus.mean(0)
    squeeze = np.where(cut[:, None], -np.outer((hold - centre) @ outward, outward) * .9, 0.)
    held = hold + squeeze
    finger = held[cut].mean(0) if cut.any() else held.mean(0)
    half = float(np.quantile(np.abs(((held[cut] if cut.any() else held) - finger) @ axis), .97)) + .006
    pick = cut if cut.any() else np.ones(len(members), bool)
    comb = np.array([_points_at(sample, members, f * finger_arc)[pick].mean(0) for f in np.linspace(.04, 1, 16)])
    fall = _fall_direction(unit(sample.normals[members].mean(0)))
    strand = {"direction": np.zeros((len(members), 3)), "c_max": finger_arc, "finger_arc": finger_arc, "squeeze": squeeze,
              "along": (held - finger) @ axis}
    return strand, dict(finger=finger, axis=axis, normal=outward, hair=hair, half_width=half, comb_path=comb,
                        cut_offset=.012 if kind == "fall" else .016, root=sample.roots[members].mean(0), fall=fall, lift=fall,
                        elevation=0.)


# ---- steps ---------------------------------------------------------------------------------------------------

DEFAULT_TECHNIQUE = {
    "fall": [("分片", "水平分片，自下而上"), ("角度", "0°，梳顺后自然下垂")],
    "held": [("分片", "垂直分片，依次推进"), ("角度", "按方案提拉")],
    "point": [("分片", "绕头一周"), ("剪法", "剪刀竖着剪进发尾")],
}


def _schedule(groups, geometry, parts, sample, changed, clip, detail, rng):
    """Times of every pass and of every strand in it."""
    n = sample.count
    times = {name: np.full(n, NEVER) for name in ("t_lift", "t_cut", "t_release", "t_drop")}
    comb_time = np.ones(n)
    passes, t = [], STEP_INTRO
    for k, (members, geo, part) in enumerate(zip(groups, geometry, parts)):
        scale = 1. if k < detail else FAST
        p = Pass(k, members, t, scale, k < detail, clip and k > 0, int(changed[members].sum()), **geo)
        jitter = rng.random(len(members))
        if p.clipped:
            times["t_drop"][members] = p.start
        times["t_lift"][members] = p.at(COMB[0]) + .06 * scale * jitter
        comb_time[members] = (COMB[1] - COMB[0]) * scale
        along = part["along"]
        span = max(float(along.max() - along.min()), 1e-6)
        q = np.clip((along - along.min()) / span + (jitter - .5) * .08, 0, 1)
        times["t_cut"][members] = np.where(changed[members], p.at(CUT[0] + (CUT[1] - CUT[0]) * q), NEVER)
        times["t_release"][members] = p.at(RELEASE) + .05 * scale * jitter
        passes.append(p)
        t = p.at(NEXT)
    return passes, times, comb_time


def build_step(sample, index, operation, before, options, head):
    after, changed = apply_operation(sample, operation, before)
    if not changed.any():
        return None, after
    kind = {"cut_plane": "fall", "thin": "point"}.get(operation["type"], "held")
    selected = selection_mask(sample, operation.get("selection", {}))
    name, how = step_text(operation)
    members = selected & (before > .015)
    converge = operation["type"] == "cut_lifted" and operation["guide"]["type"] == "stationary"
    groups = _subsections(sample, members, kind, options, split=not converge)
    base = _base_directions(sample, operation) if kind == "held" else None
    geometry, parts = [], []
    for group in groups:
        if kind == "held":
            part, geo = _held_pass(sample, group, before, after, changed, base, converge)
        else:
            part, geo = _fall_pass(sample, group, before, after, changed, head["axis"], kind)
        parts.append(part)
        geometry.append(geo)
    clip = kind == "fall" and options.get("clip", True) and len(groups) > 1
    detail = int(options.get("detail", 2 if index == 0 else 1))
    passes, times, comb_time = _schedule(groups, geometry, parts, sample, changed, clip, detail, np.random.default_rng(100 + index))

    n = sample.count
    strand = {"direction": np.zeros((n, 3)), "c_max": np.zeros(n), "finger_arc": np.zeros(n), "squeeze": np.zeros((n, 3)),
              "bun": np.zeros((n, 3)), "moving": np.zeros(n, bool), "clipped": np.zeros(n, bool), "comb_time": comb_time, **times}
    for p, part in zip(passes, parts):
        m = p.members
        strand["moving"][m] = True
        strand["clipped"][m] = p.clipped
        for key in ("direction", "c_max", "finger_arc", "squeeze"):
            strand[key][m] = part[key]
        if p.clipped:
            towards = np.r_[p.root[:2] - head["center"][:2], 0.]
            strand["bun"][m] = _on_ellipsoid(head["center"], head["radii"], unit(towards, [0, 1., 0]) * .55 + [0, 0, 1.], 1.1)
    changed = changed & strand["moving"]
    after = np.where(changed, after, before)
    end = max(p.end for p in passes) if passes else STEP_INTRO
    removed = (before - after)[changed]
    technique = [tuple(row) for row in options.get("technique", DEFAULT_TECHNIQUE[kind])]
    step = Step(index, operation, kind, name, how, describe(operation.get("selection", {})),
                options.get("title", name), options.get("phase", PHASE_OF.get(operation["type"], "")), options.get("purpose", how),
                technique, selected, changed, before, after, passes, strand, _guide(sample, operation, kind, after, changed),
                end + SETTLE, float(changed.mean()), float(removed.mean() * 1000) if len(removed) else 0., detail)
    return step, after


def _guide(sample, operation, kind, after, changed):
    """What to draw for the whole step: the perimeter line or the guide point."""
    if operation["type"] == "cut_lifted" and operation["guide"]["type"] == "stationary":
        return {"type": "point", "at": np.asarray(operation["guide"]["point_mm"], float) / 1000}
    if kind != "fall" or not changed.any():
        return None
    ends = sample.point_at(after)[changed]
    centre = sample.region_center
    azimuth = np.degrees(np.arctan2(ends[:, 1] - centre[1], ends[:, 0] - centre[0])) % 360
    start, span = _arc(azimuth)
    bins = 48
    slot = np.minimum((((azimuth - start) % 360) / max(span, 1e-6) * bins).astype(int), bins - 1)
    points = []
    for b in range(bins):
        here = ends[slot == b]
        if len(here):
            phi = np.radians(start + (b + .5) / bins * span)
            radial = np.quantile(np.hypot(here[:, 0] - centre[0], here[:, 1] - centre[1]), .85) + .01
            points.append([centre[0] + radial * np.cos(phi), centre[1] + radial * np.sin(phi), np.median(here[:, 2])])
    if len(points) < 2:
        return None
    points = np.array(points)
    kernel = np.ones(5) / 5
    smooth = np.column_stack([np.convolve(np.pad(points[:, k], 2, mode="edge"), kernel, "valid") for k in range(3)])
    return {"type": "line", "points": smooth, "closed": span >= 359}


# ---- the film ------------------------------------------------------------------------------------------------

def _zones(sample, script):
    zones, taken = [], np.zeros(sample.count, bool)
    specs = script.get("zones") or [{"name": n, "selection": {"regions": [r]}, "color": c} for n, r, c in (
        ("后区", "back", (.95, .55, .25)), ("右侧区", "right", (.35, .75, .95)), ("左侧区", "left", (.55, .85, .45)),
        ("前区", "front", (.95, .45, .65)))]
    for spec in specs:
        mask = selection_mask(sample, spec.get("selection", {})) & ~taken
        taken |= mask
        zones.append(Zone(spec["name"], tuple(spec.get("color", (.9, .6, .3))), mask))
    return zones


def _turn(previous, azimuth):
    return previous + (azimuth - previous + 180) % 360 - 180


def _view_from(direction):
    return float(np.degrees(np.arctan2(direction[1], direction[0]))), float(np.degrees(np.arcsin(np.clip(direction[2], -1, 1))))


def _step_camera(center, radius, step, start, head_center, previous):
    """Camera keys for a step: an overview of the zone, close-ups of the detailed passes, a glide over the rest."""
    keys = []
    roots = np.vstack([p.root for p in step.passes])
    zone = unit(np.r_[roots.mean(0)[:2] - head_center[:2], 0.], [0, -1., 0])
    azimuth = _turn(previous, _view_from(zone)[0] + 20)
    if step.guide and step.guide["type"] == "point":
        target = .5 * (center + step.guide["at"])
        keys.append((start + 1.4, azimuth, 14., target, max(radius, np.linalg.norm(step.guide["at"] - center) + .06)))
    else:
        keys.append((start + 1.4, azimuth, 14., center, radius * .92))
    last = azimuth
    for p in step.passes:
        if not p.detail:
            continue
        outward = unit(np.r_[p.finger[:2] - head_center[:2], 0.], p.hair)
        if step.kind == "held":                     # from the side, to see how far the subsection is lifted
            views = [unit(sign * p.normal * .8 + outward * .6 + np.array([0, 0, .18])) for sign in (1., -1.)]
            low, high = 4, 22
        else:                                       # from straight outside, level with the cut
            views = [unit(outward + sign * p.axis * .2 + np.array([0, 0, .04])) for sign in (1., -1.)]
            low, high = 0, 8
        turns = [_turn(last, _view_from(v)[0]) for v in views]
        pick = int(np.argmin([abs(a - last) for a in turns]))
        view_az, view_el = turns[pick], float(np.clip(_view_from(views[pick])[1], low, high))
        if step.kind == "held":
            target = .45 * p.finger + .55 * p.root
            framed = float(np.clip(.6 * np.linalg.norm(p.finger - p.root) + .1, .16, .3))
        else:
            target, framed = p.finger + np.array([0, 0, .05]), .2
        keys.append((start + p.at(COMB[0]) - .1, view_az, view_el, target, framed))
        keys.append((start + p.at(RELEASE) - .1, view_az + 6, view_el, target, framed))
        last = view_az + 6
    fast = [p for p in step.passes if not p.detail]
    if fast:
        def facing(p):
            return _view_from(unit(np.r_[p.root[:2] - head_center[:2], 0.], [0, -1., 0]))[0]
        a0 = _turn(last, facing(fast[0]) + 15)
        a1 = _turn(a0, facing(fast[-1]) + 15)
        if len(fast) > 4 and abs(a1 - a0) < 40:
            a1 = a0 + (40 if a1 >= a0 else -40)
        keys.append((start + fast[0].start + .35, a0, 15., center, radius * .8))
        keys.append((start + fast[-1].at(RELEASE), a1, 15., center, radius * .8))
        last = a1
    keys.append((start + step.duration - .5, last + 12, 12., center, radius * .92))
    return keys, last + 12


def build(state, plan, *, strands=None, seed=7, script=None):
    """Scene for a plan's cuts, thinning and perms (all perms after the cuts, shown as one step); dye is listed in
    `skipped`."""
    script = script or {}
    sample = sampling.from_state(state, max_strands=strands, seed=seed)
    head_center, head_radii = _head_ellipsoid(sample)
    head = {"center": head_center, "radii": head_radii, "axis": sample.region_center}
    steps, skipped, keep = [], [], sample.length.copy()
    settings = script.get("steps", {})
    perms = [op for op in plan["operations"] if op["type"] == "perm"]
    dry = [op for op in plan["operations"] if op["type"] == "cut_length" and "length_map" in op]
    styling_only = not perms and bool(script.get("styled"))                   # cut, blow-dry along the target's flow, dry trim
    later = (plan["operations"][plan["operations"].index(perms[0]):] if perms
             else plan["operations"][plan["operations"].index(dry[0]):] if styling_only else [])
    trims = [op for op in later if op["type"] != "perm"]
    if any(op["type"] != "cut_length" or "length_map" not in op for op in trims):
        raise ValueError("after a perm the film shows only dry trims (cut_length with a length map); move other cuts before it")
    for operation in plan["operations"][:len(plan["operations"]) - len(later)]:
        if operation["type"] not in CUT_TYPES and operation["type"] != "thin":
            if operation["type"] != "perm":
                skipped.append(operation["id"])
            continue
        step, keep = build_step(sample, len(steps), operation, keep, settings.get(operation["id"], {}), head)
        if step is None:
            skipped.append(operation["id"])
        else:
            steps.append(step)
    post, permed_mask, post_length = None, None, None
    if perms or styling_only:
        from . import perm as perm_film
        from .. import perm_shape
        from ..restyle import head_field, permed
        paths = None
        if script.get("styled"):                         # styled paths from hair_ops.restyle, over the planned keep lengths
            with np.load(script["styled"]) as styled:
                rows = np.searchsorted(styled["strand_ids"], sample.ids)
                if not np.array_equal(styled["strand_ids"][rows], sample.ids) or not np.allclose(styled["keep_length_m"][rows], keep, atol=1e-6):
                    raise ValueError("styled paths do not belong to this plan's cut lengths")
                paths = styled["paths"][rows].astype(float)
        post = permed(sample, keep, perms, perm_shape.clumps(state.roots), head_field(state), paths=paths)
        if perms:
            step = perm_film.build_perm_step(sample, len(steps), perms, keep, post, settings.get("perm", {}), head,
                                             wind_towards=None if paths is None else paths[:, min(6, paths.shape[1] - 1)] - paths[:, 0])
        else:
            step = perm_film.build_style_step(sample, len(steps), keep, post, settings.get("styling", {}), head)
        steps.append(step)
        permed_mask, post_length = step.selected, keep.copy()
        for operation in trims:                          # curls trimmed dry, where they leave the target's shape
            trim, keep = perm_film.build_trim_step(sample, len(steps), operation, keep, post, settings.get(operation["id"], {}), head)
            if trim is not None:
                steps.append(trim)
    low, high = sample.points.min(0), sample.points.max(0)
    center = np.array([sample.region_center[0], sample.region_center[1], (max(low[2], 0.) + high[2]) / 2])
    radius = float(max(np.linalg.norm(sample.points[:, :2] - center[:2], axis=1).max(), (high[2] - max(low[2], 0.)) / 2))
    scalp = np.r_[sample.region_center[:2], sample.roots[:, 2].mean()]

    # camera: a turn for the original, a full turn over the zones, the steps, a slow turn for the comparison
    keys = [(0., 200., 9., center, radius), (INTRO - .2, 250., 9., center, radius),
            (INTRO + .4, 250., 12., center, radius), (INTRO + SECTIONS - .4, 550., 14., center, radius)]
    t, last = INTRO + SECTIONS, 550.
    for step in steps:
        if step.kind == "perm":
            from . import perm as perm_film
            step_keys, last = perm_film.camera_keys(step, t, center, radius, head_center, last)
        else:
            step_keys, last = _step_camera(center, radius, step, t, head_center, last)
        keys += step_keys
        t += step.duration
    keys += [(t + .8, last, 9., center, radius), (t + OUTRO, last + 280, 9., center, radius)]
    keys.sort(key=lambda key: key[0])
    unwrapped, previous = [], keys[0][1]
    for key in keys:
        previous = _turn(previous, key[1])
        unwrapped.append((key[0], previous, key[2], np.asarray(key[3], float), float(key[4])))
    uv, texture = None, None
    if "bust_texture" in state.inputs:                   # a photographed head: keep its UVs and atlas for the renderer
        from ..head_surface import triangle_uv
        uv, texture = triangle_uv(state.inputs["bust"]["path"]), state.inputs["bust_texture"]["path"]
        if uv.shape != (len(state.bust_f), 3, 2):
            raise ValueError("bust UVs do not match its triangles")
    return Scene(sample, natural_curves(sample), steps, _zones(sample, script), np.asarray(state.bust_v, float), np.asarray(state.bust_f),
                 center, radius, scalp, head_center, head_radii, 0., state.config["asset_id"], state.count, skipped,
                 script.get("title", "逐步剪发过程"), unwrapped, uv, texture, post, permed_mask, post_length)


def chapters(scene, offset=0.):
    """Where every beat of the film starts (seconds, plus `offset`), for a player's chapter list."""
    out = [{"kind": "intro", "title": "方案总览", "start": round(offset, 2)},
           {"kind": "sections", "title": "分区", "start": round(offset + INTRO, 2)}]
    t = offset + INTRO + SECTIONS
    for step in scene.steps:
        styling = bool(getattr(step, "perm", None) and step.perm.get("styling"))
        out.append({"kind": "styling" if styling else "perm" if step.kind == "perm" else "trim" if getattr(step, "trim", False) else "cut",
                    "title": step.title, "phase": step.phase, "start": round(t, 2), "share": round(float(step.share_cut), 4),
                    "removed_mm": round(float(step.mean_removed_mm), 1)})
        t += step.duration
    out.append({"kind": "outro", "title": "剪前 / 剪后", "start": round(t, 2)})
    return out


def moment(scene, t):
    """Which beat of the film a time falls in: (kind, step or None, seconds into that step or beat)."""
    if t < INTRO:
        return "intro", None, t
    if t < INTRO + SECTIONS:
        return "sections", None, t - INTRO
    t -= INTRO + SECTIONS
    for step in scene.steps:
        if t < step.duration:
            return "step", step, t
        t -= step.duration
    return "outro", None, t


def camera(scene, t):
    """Azimuth and elevation (deg), look-at point and framed radius at a time, eased between keys."""
    keys = scene.camera_keys
    if t <= keys[0][0]:
        return keys[0][1:]
    for a, b in zip(keys, keys[1:]):
        if t <= b[0]:
            w = _ease((t - a[0]) / max(b[0] - a[0], 1e-6))
            return a[1] + w * (b[1] - a[1]), a[2] + w * (b[2] - a[2]), a[3] + w * (b[3] - a[3]), a[4] + w * (b[4] - a[4])
    return keys[-1][1:]
