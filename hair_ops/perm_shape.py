"""How permed hair hangs once the rods are out: a geometric model of the settled curl, not a simulation.

The perm operator (hair_ops.operators._perm) changes a strand's rest shape towards the rod's helix, scaled by how far
the perm set. With no physics solver, the settled look is modelled directly:

  curl      the strand winds as a helix whose curvature and torsion are the rod's, times the setting (a looser
            setting gives a wider, longer curl). Its radius and pitch follow from those two numbers.
  axis      the helix winds round the strand's former path, smoothed so the old waves go and the new curl takes
            over; the curl starts after the protected root length and grows in over `transition`.
  shrink    a helix uses more hair per centimetre of axis, so the curled strand reaches less far: its axis is the
            former path shortened by pitch / sqrt(pitch^2 + (2 pi radius)^2).
  lift      rods wound on base hold the roots up; the first part of the strand is turned towards the scalp
            normal by `lift_deg`, fading out over `lift_m`, which carries the rest of the strand outwards.
  clumps    curly hair forms ringlets: strands rooted close together (one rod's worth of a section) share a phase
            and gather round the axis of the clump's longest strand, keeping a quarter of their root spacing.

Arc lengths are kept: the operator's edge lengths are unchanged, and so is every strand's length here.
"""
from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter1d

from .geometry import helix_parameters, unit
from .operators import setting_amount

PLACEMENT_LIFT_DEG = {"on_base": 36., "half_off_base": 18., "off_base": 0.}
SAMPLES = 64


def settled_helix(rod_diameter_mm, pitch_mm, time_s, **kinetics):
    """Radius and pitch (m) of the settled curl for a rod, a spiral pitch and a processing time."""
    amount = setting_amount(time_s, **kinetics)
    curvature, torsion = helix_parameters(rod_diameter_mm, pitch_mm)
    curvature, torsion = curvature * amount, torsion * amount
    denominator = curvature * curvature + torsion * torsion
    return curvature / denominator, 2 * np.pi * torsion / denominator, amount


def rod_for(radius_m, pitch_m, time_s, **kinetics):
    """Inverse of settled_helix: the rod diameter and spiral pitch (mm) that settle into this curl."""
    amount = setting_amount(time_s, **kinetics)
    return 2 * radius_m * amount * 1000, pitch_m * amount * 1000


def _rotate(v, axis, angle):
    c, s = np.cos(angle)[..., None], np.sin(angle)[..., None]
    return v * c + np.cross(axis, v) * s + axis * (axis * v).sum(-1, keepdims=True) * (1 - c)


def _interp(curve, x):
    """curve (n, M, 3) sampled at integer positions; values at fractional positions x (n, K)."""
    i = np.clip(np.floor(x).astype(int), 0, curve.shape[1] - 2)
    f = np.clip(x - i, 0, 1)[..., None]
    rows = np.arange(len(curve))[:, None]
    return curve[rows, i] * (1 - f) + curve[rows, i + 1] * f


def clumps(roots, spacing_m=.009, seed=0):
    """Clump index per strand: roots grouped round seeds about `spacing_m` apart (farthest-point sampling)."""
    from scipy.spatial import cKDTree
    rng = np.random.default_rng(seed)
    pool = roots[rng.choice(len(roots), min(len(roots), 20000), replace=False)]
    chosen = [0]
    distance = np.linalg.norm(pool - pool[0], axis=1)
    while distance.max() > spacing_m and len(chosen) < 5000:
        chosen.append(int(np.argmax(distance)))
        distance = np.minimum(distance, np.linalg.norm(pool - pool[chosen[-1]], axis=1))
    return cKDTree(pool[chosen]).query(roots)[1]


def settle(curves, lengths, normals, *, radius, pitch, start_m, lift_deg, transition_m=.012, lift_m=.045,
           smooth_m=.008, handedness=None, phase=None, active=None, clump=None, gather=.85, spread=.25, centred=False):
    """Settled shapes of permed strands.

    curves   (n, M, 3) every strand resampled at M evenly spaced arc lengths from root to tip (working frame, metres)
    lengths  (n,) arc lengths; normals (n, 3) scalp normals at the roots
    radius, pitch, start_m, lift_deg: per strand (or scalars); `active` False leaves a strand as it was
    centred  the curl winds round the path itself (a path already styled to where the hair should be) instead of
             hanging off the outer side of the strand's former path
    """
    n, m, _ = curves.shape
    per = lambda value: np.broadcast_to(np.asarray(value, float), (n,)).copy()
    radius, pitch, start_m, lift = per(radius), per(pitch), per(start_m), np.radians(per(lift_deg))
    handedness = np.where(per(1. if handedness is None else handedness) < 0, -1., 1.)
    phase = per(np.pi if phase is None else phase)              # pi: the curl hangs outside the former path
    active = np.ones(n, bool) if active is None else np.asarray(active, bool)
    ds = np.maximum(lengths, 1e-9) / (m - 1)
    s = ds[:, None] * np.arange(m)

    tangent = np.diff(curves, axis=1) / ds[:, None, None]
    normal = unit(normals, [0, 0, 1.])[:, None, :]

    # lift: tangents near the root turn towards the scalp normal
    mid = .5 * (s[:, 1:] + s[:, :-1])
    fade = 1 - np.clip(mid / lift_m, 0, 1) ** 2 * (3 - 2 * np.clip(mid / lift_m, 0, 1))
    between = np.arccos(np.clip((unit(tangent, [0, 0, -1.]) * normal).sum(-1), -1, 1))
    angle = np.minimum(lift[:, None] * fade, between)
    axis = unit(np.cross(tangent, normal), [1., 0, 0])
    tangent = _rotate(tangent, axis, angle)
    path = np.concatenate((curves[:, :1], curves[:, :1] + np.cumsum(tangent * ds[:, None, None], axis=1)), axis=1)

    # the old waves go: smooth the path beyond the protected root length, fully 3 cm further on (sigma in samples
    # differs per strand, so bin by it); point-reflected ends keep a straight path straight
    sigma = smooth_m / ds
    smooth = path.copy()
    for value in np.unique(np.round(sigma * 2) / 2):
        pick = np.round(sigma * 2) / 2 == value
        if value > 0:
            pad = int(min(np.ceil(4 * value), m - 1))
            part = path[pick]
            ahead = 2 * part[:, :1] - part[:, pad:0:-1]
            behind = 2 * part[:, -1:] - part[:, -2:-pad - 2:-1]
            padded = np.concatenate((ahead, part, behind), axis=1)
            smooth[pick] = gaussian_filter1d(padded, value, axis=1, mode="nearest")[:, pad:pad + m]
    blend = np.clip((s - start_m[:, None]) / .03, 0, 1)[..., None]
    axis_path = path * (1 - blend) + smooth * blend
    axis_path[:, 0] = curves[:, 0]

    if clump is not None:                    # gather each clump round its longest strand's axis
        clump = np.asarray(clump)
        order = np.lexsort((-lengths, clump))
        first = np.r_[True, clump[order][1:] != clump[order][:-1]]
        leader_of = np.empty(len(clump), np.int64)
        leader_of[order] = order[first][np.cumsum(first) - 1]
        lead = axis_path[leader_of]
        x = np.minimum(s / ds[leader_of][:, None], m - 1)
        follow = _interp(lead, x) + (curves[:, :1] - curves[leader_of][:, :1]) * spread
        pull = gather * np.clip((s - .008) / .03, 0, 1)[..., None]
        axis_path = axis_path * (1 - pull) + follow * pull

    # the helix round the shortened axis
    b = pitch / (2 * np.pi)
    turn = np.sqrt(radius ** 2 + b ** 2)
    shrink = b / np.maximum(turn, 1e-12)
    inside = np.maximum(s - start_m[:, None], 0)
    u = np.where(s > start_m[:, None], start_m[:, None] + inside * shrink[:, None], s)
    centre = _interp(axis_path, u / ds[:, None])
    along = unit(_interp(axis_path, np.minimum(u / ds[:, None] + .5, m - 1)) - _interp(axis_path, np.maximum(u / ds[:, None] - .5, 0)),
                 [0, 0, -1.])
    # a frame that turns as little as possible along the axis, starting from the scalp normal
    first = normals - along[:, 0] * (normals * along[:, 0]).sum(1, keepdims=True)
    frame_n = np.empty_like(along)
    frame_n[:, 0] = unit(first, [1., 0, 0])
    for j in range(1, m):
        v = frame_n[:, j - 1] - along[:, j] * (frame_n[:, j - 1] * along[:, j]).sum(1, keepdims=True)
        frame_n[:, j] = unit(v, frame_n[:, j - 1])
    frame_b = np.cross(along, frame_n)
    grow = np.clip((s - start_m[:, None]) / transition_m, 0, 1)
    grow = grow * grow * (3 - 2 * grow)
    phi = phase[:, None] + handedness[:, None] * inside / np.maximum(turn, 1e-9)[:, None]
    # start the circle at the axis: offset by -r along the starting direction, so the curl grows out of the path
    anchor = 0. if centred else 1.
    offset = radius[:, None, None] * grow[..., None] * ((np.cos(phi)[..., None] - anchor * np.cos(phase)[:, None, None]) * frame_n
                                                        + (np.sin(phi)[..., None] - anchor * np.sin(phase)[:, None, None]) * frame_b)
    out = centre + offset
    out[~active] = curves[~active]
    return out


def resample(sample, keep, count=SAMPLES):
    """Every strand of a planner sample cut to `keep`, at `count` evenly spaced arc lengths."""
    return np.stack([sample.point_at(keep * f) for f in np.linspace(0, 1, count)], axis=1)


def push_out(curves, field, *, clearance=.002, passes=3):
    """Move points that fall inside the head back out (field: hair_ops.compose.signed_distance_grid of the bust)."""
    from .compose import sample_grid
    flat = curves.reshape(-1, 3).copy()
    low = field["low"]
    high = low + field["step"] * (np.array(field["values"].shape) - 1)
    for _ in range(passes):
        near = np.flatnonzero(np.all((flat > low) & (flat < high), axis=1))
        distance = sample_grid(field, flat[near])
        inside = distance < clearance
        if not inside.any():
            break
        ids = near[inside]
        flat[ids] += unit(sample_grid(field, flat[ids], "gradient"), [0, 0, 1.]) * (clearance - distance[inside])[:, None]
    out = flat.reshape(curves.shape)
    out[:, 0] = curves[:, 0]
    return out
