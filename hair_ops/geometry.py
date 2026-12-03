"""Arc-length operations and finite-rotation rest-rod geometry.

Frames use columns (normal, binormal, tangent). Perm editing interpolates local
rotation increments, then integrates UNIT tangents with the original edge
lengths. It is a rest-geometry editor, not a gravity/contact solver.
"""
from __future__ import annotations

import numpy as np

EPS = 1e-12


def unit(v, fallback=None):
    v = np.asarray(v, float)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    result = np.divide(v, n, out=np.zeros_like(v), where=n > EPS)
    if fallback is not None:
        result = np.where(n > EPS, result, np.broadcast_to(fallback, v.shape))
    return result


def arclength(q):
    return np.r_[0., np.cumsum(np.linalg.norm(np.diff(np.asarray(q, float), axis=0), axis=1))] if len(q) else np.empty(0)


def interpolate(q, s, at):
    """Interpolate a material coordinate; duplicate vertices are harmless."""
    if not len(q):
        return np.empty((0, 3))
    unique = np.r_[True, np.diff(s) > EPS]
    return np.column_stack([np.interp(at, s[unique], np.asarray(q)[unique, k]) for k in range(3)])


def truncate_pair(current, rest, material, length):
    s = arclength(current)
    if len(current) < 2 or length >= s[-1] - 1e-12:
        return current, rest, material
    j = int(np.searchsorted(s, length, side="right") - 1)
    j = max(0, min(j, len(current) - 2))
    t = (length - s[j]) / max(s[j + 1] - s[j], EPS)
    if t <= 1e-12:
        return current[:j + 1], rest[:j + 1], material[:j + 1]
    append = lambda q: np.concatenate((q[:j + 1], (q[j] + t * (q[j + 1] - q[j]))[None]))
    return append(current), append(rest), np.r_[material[:j + 1], material[j] + t * (material[j + 1] - material[j])]


def normal_to(tangents, preference):
    t = unit(tangents, [0, 0, 1])
    p = np.broadcast_to(preference, t.shape).astype(float)
    candidate = p - np.sum(p * t, axis=-1, keepdims=True) * t
    axis = np.eye(3)[np.argmin(np.abs(t), axis=-1)]
    fallback = unit(axis - np.sum(axis * t, axis=-1, keepdims=True) * t)
    return unit(candidate, fallback)


def rotate(v, rotvec):
    """Batched Rodrigues exponential; stable at zero rotation."""
    theta = np.linalg.norm(rotvec, axis=-1, keepdims=True)
    axis = unit(rotvec)
    c, s = np.cos(theta), np.sin(theta)
    return v * c + np.cross(axis, v) * s + axis * np.sum(axis * v, axis=-1, keepdims=True) * (1 - c)


def tangent_rotation(a, b, normal):
    cross = np.cross(a, b)
    sine = np.linalg.norm(cross, axis=-1)
    cosine = np.clip(np.sum(a * b, axis=-1), -1, 1)
    rv = unit(cross) * np.arctan2(sine, cosine)[..., None]
    # At an exact reversal choose the existing normal, rather than NaNs.
    reverse = (sine < EPS) & (cosine < 0)
    rv[reverse] = unit(normal[reverse]) * np.pi
    return rv


def helix_parameters(diameter_mm, pitch_mm=0., handedness=1):
    radius, b = diameter_mm / 2000., pitch_mm / (2000 * np.pi)
    denominator = radius * radius + b * b
    return radius / denominator, handedness * b / denominator


def perm_batch(curves, preferred_normals, *, curvature, torsion, amount, transition_m, return_rotation=False):
    """Vectorized across strands, with a scan along each local rest curve.

    The first edge fixes the attachment tangent. Original Bishop increments
    blend into a rod's constant (0,kappa,tau) generator over a smooth entry.
    All edge lengths, the first point and the first edge remain unchanged.
    """
    if not curves or amount == 0:
        return (curves, np.tile(np.eye(3), (len(curves), 1, 1))) if return_rotation else curves
    counts = np.array([len(q) for q in curves]); offsets = np.r_[0, np.cumsum(counts)]
    p = np.concatenate(curves).astype(float)
    out = p.copy()
    n = len(curves)
    starts = offsets[:-1]
    first = unit(p[starts + 1] - p[starts], [0, 0, -1])
    normal = normal_to(first, np.asarray(preferred_normals))
    old_n, old_t = normal.copy(), first.copy()
    new_n, new_b, new_t = normal.copy(), unit(np.cross(first, normal)), first.copy()
    previous_ds = np.linalg.norm(p[starts + 1] - p[starts], axis=1)
    distance = previous_ds.copy()
    for j in range(1, int(counts.max()) - 1):
        ids = np.flatnonzero(counts > j + 1)
        a = starts[ids] + j
        ds = np.linalg.norm(p[a + 1] - p[a], axis=1)
        tangent = unit(p[a + 1] - p[a], old_t[ids])
        rv = tangent_rotation(old_t[ids], tangent, old_n[ids])
        old_b = np.cross(old_t[ids], old_n[ids])
        local = np.column_stack((np.sum(rv * old_n[ids], 1), np.sum(rv * old_b, 1), np.sum(rv * old_t[ids], 1)))
        h = (previous_ds[ids] + ds) * .5
        ramp = np.clip(distance[ids] / max(transition_m, EPS), 0, 1) if transition_m else np.ones(len(ids))
        ramp = ramp * ramp * (3 - 2 * ramp)
        w = amount * ramp
        target = np.column_stack((np.zeros(len(ids)), curvature * h, torsion * h))
        local = (1 - w[:, None]) * local + w[:, None] * target
        world_rv = new_n[ids] * local[:, :1] + new_b[ids] * local[:, 1:2] + new_t[ids] * local[:, 2:3]
        new_t[ids] = unit(rotate(new_t[ids], world_rv), old_t[ids])
        new_n[ids] = normal_to(new_t[ids], rotate(new_n[ids], world_rv))
        new_b[ids] = unit(np.cross(new_t[ids], new_n[ids]))
        out[a + 1] = out[a] + new_t[ids] * ds[:, None]
        old_n[ids] = normal_to(tangent, rotate(old_n[ids], rv))
        old_t[ids], previous_ds[ids] = tangent, ds
        distance[ids] += ds
    result = [out[offsets[i]:offsets[i + 1]] for i in range(n)]
    if return_rotation:
        before = np.stack((old_n, np.cross(old_t, old_n), old_t), axis=2)
        after = np.stack((new_n, new_b, new_t), axis=2)
        return result, after @ before.transpose(0, 2, 1)
    return result


def edge_lengths(points, offsets):
    result = np.zeros(len(points))
    result[:-1] = np.linalg.norm(np.diff(np.asarray(points, float), axis=0), axis=1)
    ends = offsets[1:] - 1
    result[ends[ends >= 0]] = 0
    return result


def curvature_fields(points, offsets, *, return_valid=False):
    """DER curvature binormal / dual length; geometric torsion is not material twist."""
    p = np.asarray(points, float)
    edge = np.zeros_like(p); edge[:-1] = np.diff(p, axis=0)
    ends = offsets[1:] - 1
    edge[ends[ends >= 0]] = 0
    lengths = np.linalg.norm(edge, axis=1)
    t = unit(edge)
    kb = np.zeros_like(p)
    curvature_valid = np.zeros(len(p), bool)
    if len(p) > 2:
        denominator = 1 + np.sum(t[:-1] * t[1:], axis=1)
        dual = .5 * (lengths[:-1] + lengths[1:])
        valid = (lengths[:-1] > EPS) & (lengths[1:] > EPS) & (denominator > 1e-8)
        curvature_valid[1:] = valid
        kb[1:] = np.divide(2 * np.cross(t[:-1], t[1:]), (np.maximum(denominator, 1e-8) * np.maximum(dual, EPS))[:, None])
        kb[1:][~valid] = 0
    curvature = np.linalg.norm(kb, axis=1)
    torsion = np.zeros(len(p)); torsion_valid = np.zeros(len(p), bool)
    if len(p) > 3:
        normals = unit(np.cross(t[:-1], t[1:]))
        valid = (np.linalg.norm(normals[:-1], axis=1) > .5) & (np.linalg.norm(normals[1:], axis=1) > .5) & (lengths[1:-1] > EPS)
        angle = np.arctan2(np.sum(np.cross(normals[:-1], normals[1:]) * t[1:-1], axis=1), np.sum(normals[:-1] * normals[1:], axis=1))
        torsion[1:-1] = np.where(valid, angle / np.maximum(lengths[1:-1], EPS), 0)
        torsion_valid[1:-1] = valid
    result = (lengths, curvature, torsion, torsion_valid)
    return (*result, curvature_valid) if return_valid else result
