"""What moves when in the haircut film, derived from an asset and a plan.

Every cut step gets the same beats: the camera turns to the section, a wave
travels across it in which each strand is combed into the pose it is cut in
(natural fall, lifted, towards a fixed point, or straight out for a uniform
length), is cut as the scissors pass, drops its tail and is released. The
keep lengths come from the planner's forward model, so the film shows the
real result of the plan; comb motion, scissors and falling tails are
presentation only.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..geometry import unit
from ..operators import lifted_directions
from ..planner import sample as sampling
from ..planner.families import _plane_basis, family_of
from ..planner.forward import CUT_TYPES, apply_operation, plane_of, selection_mask
from ..planner.sections import describe
from ..planner.sheet import step_text

# seconds, relative to the moment a strand is cut
LIFT_START, LIFT_DONE, RELEASE_START, RELEASE_DONE = -.45, -.12, .14, .55
FOCUS, LEAD, SETTLE, BEAT, FALL = 1.2, .6, 1.5, .6, 1.2
INTRO, OUTRO = 3.2, 7.0
NEVER = 1e6


@dataclass
class Step:
    index: int
    operation: dict
    name: str
    how: str
    section: str
    held: bool                  # strands are combed out of their natural fall for this cut
    selected: np.ndarray
    changed: np.ndarray
    lifted: np.ndarray
    keep_before: np.ndarray
    keep_after: np.ndarray
    direction: np.ndarray       # comb direction of each strand while held
    cut_time: np.ndarray        # seconds from the start of the step
    cut_before: np.ndarray      # natural-pose position of the strand end before / after this step
    cut_after: np.ndarray
    arc_start: float            # azimuth (deg) where the sweep begins, and how far it travels
    arc_span: float
    sweep: float
    duration: float
    path: np.ndarray            # scissor positions along the sweep
    path_axis: np.ndarray       # direction of the hair there: the blades close across it
    guide: dict | None
    share_cut: float
    mean_removed_mm: float
    frame_center: np.ndarray = None     # what the camera frames during this step
    frame_radius: float = 0.

    @property
    def cut_begin(self):
        return FOCUS + LEAD

    def sweep_fraction(self, t):
        return float(np.clip((t - self.cut_begin) / self.sweep, 0, 1))


@dataclass
class Scene:
    sample: object
    steps: list
    bust_v: np.ndarray
    bust_f: np.ndarray
    center: np.ndarray          # head axis and mid height: what the camera looks at
    radius: float
    head: np.ndarray            # middle of the scalp, for shading and for throwing cut hair outwards
    floor_z: float
    asset_id: str
    total_strands: int
    skipped: list

    @property
    def duration(self):
        return INTRO + sum(step.duration for step in self.steps) + OUTRO


def _arc(azimuth):
    """Start and span (deg) of the shortest arc holding these azimuths; a nearly full circle starts at the front left."""
    ordered = np.sort(azimuth % 360)
    gaps = np.diff(np.r_[ordered, ordered[0] + 360])
    cut = int(np.argmax(gaps))
    if gaps[cut] < 40:
        return 235., 360.
    start = ordered[(cut + 1) % len(ordered)]
    return float(start), float((ordered[cut] - start) % 360)


def _smooth_path(points, valid):
    index = np.arange(len(points))
    filled = np.column_stack([np.interp(index, index[valid], points[valid, k]) for k in range(3)])
    kernel = np.array([1., 2, 3, 2, 1]) / 9
    padded = np.vstack((np.repeat(filled[:1], 2, 0), filled, np.repeat(filled[-1:], 2, 0)))
    return np.column_stack([np.convolve(padded[:, k], kernel, "valid") for k in range(3)])


def _step(sample, index, operation, before):
    after, changed = apply_operation(sample, operation, before)
    if not changed.any():
        return None, after
    selected = selection_mask(sample, operation.get("selection", {}))
    family = family_of(operation)
    name, how = step_text(operation)
    center = sample.region_center
    cut_before, cut_after = sample.point_at(before), sample.point_at(after)
    held = family is not None and family.name in ("lifted", "stationary", "uniform")
    if not held:
        direction = np.zeros((sample.count, 3))
    elif family.name == "lifted":
        direction = lifted_directions(sample.normals, operation.get("elevation_deg", 90), operation.get("overdirection_deg", 0))
    elif family.name == "stationary":
        direction = unit(np.asarray(operation["guide"]["point_mm"]) / 1000 - sample.roots, [0, 0, 1.])
    else:
        direction = unit(sample.normals, [0, 0, 1.])
    # the sweep follows where the cuts are: the cut points for hair cut in its natural fall, the roots otherwise
    azimuth = sample.azimuth_deg if held else np.degrees(np.arctan2(cut_after[:, 1] - center[1], cut_after[:, 0] - center[0])) % 360
    start, span = _arc(azimuth[changed])
    phase = ((azimuth - start) % 360) / max(span, 1e-6)
    inside = phase <= 1
    lifted = held & selected & inside & (before > .02)
    moving = (changed | lifted) & inside
    changed = changed & inside
    after = np.where(changed, after, before)
    cut_after = np.where(changed[:, None], cut_after, cut_before)
    sweep = 2.4 + 2.4 * span / 360
    jitter = (np.random.default_rng(index + 1).random(sample.count) - .5) * .02
    cut_time = np.where(moving, FOCUS + LEAD + np.clip(phase + jitter, 0, 1) * sweep, NEVER)

    # scissor path: one point per slice of the sweep, with fewer slices when few strands are cut
    bins = int(np.clip(changed.sum() // 8, 2, 48))
    slot = np.clip((phase * bins).astype(int), 0, bins - 1)
    points, valid = np.zeros((bins, 3)), np.zeros(bins, dtype=bool)
    guide = None
    if not held:
        point, normal = plane_of(sample, operation) if operation["type"] == "cut_plane" else (None, None)
        radial = np.hypot(cut_after[:, 0] - center[0], cut_after[:, 1] - center[1])
        for b in range(bins):
            members = changed & (slot == b)
            if members.any():
                phi = np.radians(start + (b + .5) / bins * span)
                r = np.quantile(radial[members], .9) + .012
                xy = center[:2] + r * np.array([np.cos(phi), np.sin(phi)])
                z = point[2] - (normal[0] * (xy[0] - point[0]) + normal[1] * (xy[1] - point[1])) / normal[2] if point is not None \
                    else np.median(cut_after[members, 2])
                points[b], valid[b] = [xy[0], xy[1], z], True
        path = _smooth_path(points, valid)
        path_axis = np.tile(normal if point is not None else [0, 0, 1.], (bins, 1))
        if point is not None:
            axis = np.array([center[0], center[1], point[2] - (normal[0] * (center[0] - point[0]) + normal[1] * (center[1] - point[1])) / normal[2]])
            guide = {"type": "fan", "apex": axis, "rim": path + unit(path - axis) * .02, "closed": span >= 359}
    else:
        ends = sample.roots + direction * after[:, None]
        axes = np.zeros((bins, 3))
        for b in range(bins):
            members = changed & (slot == b)
            if members.any():
                points[b], axes[b], valid[b] = ends[members].mean(0), direction[members].mean(0), True
        path, path_axis = _smooth_path(points, valid), unit(_smooth_path(axes, valid), [0, 0, 1.])
        if family.name == "stationary":
            guide = {"type": "point", "at": np.asarray(operation["guide"]["point_mm"], float) / 1000}
        elif family.name == "lifted":
            normal = unit(operation["guide"]["normal"])
            u, v = _plane_basis(normal)
            middle = ends[changed].mean(0)
            offset = ends[changed] - middle
            half = [np.quantile(np.abs(offset @ axis), .97) + .025 for axis in (u, v)]
            guide = {"type": "patch", "corners": np.array([middle + a * half[0] * u + b * half[1] * v
                                                           for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))])}
    removed = (before - after)[changed]
    step = Step(index, operation, name, how, describe(operation.get("selection", {})), held, selected, changed, lifted, before, after,
                direction, cut_time, cut_before, cut_after, start, span, sweep, FOCUS + LEAD + sweep + SETTLE + BEAT, path, path_axis, guide,
                float(changed.mean()), float(removed.mean() * 1000))
    return step, after


def build(state, plan, *, strands=None, seed=7):
    """Scene for a plan's cut operations; anything else (perm, dye) is listed in `skipped`."""
    sample = sampling.from_state(state, max_strands=strands, seed=seed)
    steps, skipped, keep = [], [], sample.length.copy()
    for operation in plan["operations"]:
        if operation["type"] not in CUT_TYPES:
            skipped.append(operation["id"])
            continue
        step, keep = _step(sample, len(steps), operation, keep)
        if step is None:
            skipped.append(operation["id"])
        else:
            steps.append(step)
    low, high = sample.points.min(0), sample.points.max(0)
    center = np.array([sample.region_center[0], sample.region_center[1], (max(low[2], 0.) + high[2]) / 2])
    across = float(np.linalg.norm(sample.points[:, :2] - center[:2], axis=1).max())
    radius = max(across, (high[2] - max(low[2], 0.)) / 2)
    for step in steps:
        step.frame_center, step.frame_radius = center, radius
        if step.held:                       # pull back and up far enough to see the hair held out to the guide
            cut = step.changed
            ends = np.vstack((step.path, sample.roots[cut] + step.direction[cut] * step.keep_after[cut, None]))
            wide = max(across, np.quantile(np.hypot(ends[:, 0] - center[0], ends[:, 1] - center[1]), .98) + .09)
            top = max(high[2], np.quantile(ends[:, 2], .98) + .09)
            bottom = max(0., np.quantile(step.cut_before[:, 2], .02) - .12)
            step.frame_center = np.array([center[0], center[1], (bottom + top) / 2])
            step.frame_radius = float(max(wide, (top - bottom) / 2))
    head = np.r_[sample.region_center[:2], sample.roots[:, 2].mean()]
    return Scene(sample, steps, np.asarray(state.bust_v, float), np.asarray(state.bust_f), center, float(radius), head, 0.,
                 state.config["asset_id"], state.count, skipped)


def _ease(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def moment(scene, t):
    """Which beat of the film a time falls in: (kind, step or None, seconds into that step or beat)."""
    if t < INTRO:
        return "intro", None, t
    t -= INTRO
    for step in scene.steps:
        if t < step.duration:
            return "step", step, t
        t -= step.duration
    return "outro", None, t


def camera(scene, t, lead=32.):
    """Azimuth and elevation (deg), look-at point and framed radius at a time; a pure function of t, so frames render independently."""
    def view(step, u):                      # looking at the scissors from a little ahead of their travel
        return step.arc_start + u * step.arc_span + lead, 21. if step.held else 15., step.frame_center, step.frame_radius

    wide = lambda azimuth: (azimuth, 10., scene.center, scene.radius)
    first = view(scene.steps[0], 0)[0] if scene.steps else 270.
    kind, step, local = moment(scene, t)
    if kind == "intro":
        return wide(first - 70 * (1 - _ease(local / INTRO)))
    if kind == "outro":
        last = view(scene.steps[-1], 1) if scene.steps else wide(270.)
        w = _ease(local / 1.2)
        return (last[0] + 300 * _ease(local / OUTRO), last[1] + w * (10. - last[1]),
                last[2] + w * (scene.center - last[2]), last[3] + w * (scene.radius - last[3]))
    previous = wide(first) if step.index == 0 else view(scene.steps[step.index - 1], 1)
    start = view(step, 0)
    turn = previous[0] + (start[0] - previous[0] + 180) % 360 - 180          # the short way round
    if local < FOCUS:
        w = _ease(local / FOCUS)
        return (previous[0] + w * (turn - previous[0]), previous[1] + w * (start[1] - previous[1]),
                previous[2] + w * (start[2] - previous[2]), previous[3] + w * (start[3] - previous[3]))
    return turn + _ease(step.sweep_fraction(local)) * step.arc_span, start[1], start[2], start[3]
