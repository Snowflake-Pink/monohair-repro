"""Operator families the planner fits to a target length map.

Each family turns a few strands that still need cutting into candidate
parameters (a minimal sample fixes the parameters exactly when those strands
are governed by the same operation), and predicts the keep length of every
strand in a section for all candidates at once. Predictions for plane cuts are
first-order around the target ends; `fit.py` re-scores the short list with the
exact forward model.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..geometry import unit
from ..operators import lifted_directions
from .forward import UNTOUCHED
from .sample import dot3


@dataclass
class Problem:
    sample: object
    target: np.ndarray        # keep length wanted for every sampled strand, m
    current: np.ndarray       # keep length under the operations chosen so far, m
    tips: np.ndarray          # where the target end of every strand sits
    tangents: np.ndarray      # unit strand direction there
    tol: float
    min_keep: float
    over_weight: float
    comb: dict = field(default_factory=dict)
    allowed: np.ndarray | None = None     # strands new operations may select (a focus), or None for all

    def comb_directions(self, elevation, over):
        """Lifted comb direction of every sampled strand, computed once per angle pair."""
        key = (elevation, over)
        if key not in self.comb:
            self.comb[key] = lifted_directions(self.sample.normals, elevation, over)
        return self.comb[key]


def problem(sample, target, current, *, tol, min_keep, over_weight):
    j, w = sample.segment_at(target)
    step = sample.points[j + 1] - sample.points[j]
    return Problem(sample, target, current, sample.points[j] + w[:, None] * step, unit(step, [0, 0, -1.]),
                   tol, min_keep, over_weight)


def _plane_basis(normal):
    u = unit(np.cross(normal, [1., 0, 0] if abs(normal[0]) < .9 else [0, 1., 0]))
    return u, np.cross(normal, u)


def _tilt(normal, a, b):
    u, v = _plane_basis(normal)
    return unit(normal + (a * u + b * v) / 100)


def _planes_through(points, index):
    """Unit normals and offsets (n.x = c) of the planes through point triples; degenerate triples dropped."""
    p0, p1, p2 = (points[index[:, k]] for k in range(3))
    normal = np.cross(p1 - p0, p2 - p0)
    size = np.linalg.norm(normal, axis=1)
    keep = size > 1e-8
    normal = normal[keep] / size[keep, None]
    return normal, np.einsum("ij,ij->i", normal, p0[keep])


def _crossing(pb, sec, normal, offset):
    """First-order keep length of a plane cut: the target end moved along the strand onto each plane."""
    f = dot3(pb.tips[sec], normal) - offset                         # >0: target end is still on the root side
    along = np.maximum(np.abs(dot3(pb.tangents[sec], normal)), .3)
    wanted = pb.target[sec][:, None] + f / along
    behind = dot3(pb.sample.roots[sec], normal) - offset < -1e-10   # a root behind the plane is never cut
    return np.where(behind, UNTOUCHED, wanted).T


class Uniform:
    name, label, rank = "uniform", "等长修剪", 0
    hint = "从发根沿发丝量，每根保留同一长度"
    example = {"type": "cut_length", "length_mm": 120}

    def hypotheses(self, pb, sec, act, rng, count):
        t = pb.target[act]
        bins = max(4, int(np.ptp(t) / pb.tol) + 1)
        histogram, edges = np.histogram(t, bins=bins)
        k = int(np.argmax(histogram))
        mode = np.median(t[(t >= edges[k]) & (t <= edges[k + 1])])
        values = np.unique(np.r_[np.quantile(t, np.linspace(.02, .98, 25)), mode])
        return values[:, None], np.broadcast_to(values[:, None], (len(values), len(sec)))

    def operation(self, pb, params):
        return {"type": "cut_length", "length_mm": round(float(params[0]) * 1000, 3)}

    def encode(self, pb, operation):
        return np.array([operation["length_mm"]]), np.array([2.])

    def decode(self, pb, x, operation):
        return {**operation, "length_mm": round(float(x[0]), 3)} if .1 <= x[0] <= 2000 else None


class Level:
    """The workbench's reference cut line: a plane at a height below the nose, rising front to back."""
    name, label, rank = "level", "平面修剪", 1
    hint = "头发自然下垂，沿鼻尖下方某个高度的剪线剪齐；slope 为剪线向后升高的斜率"
    example = {"type": "cut_plane", "height_below_nose_mm": 85, "slope": 0.2}

    def hypotheses(self, pb, sec, act, rng, count):
        y, z = pb.tips[act, 1], pb.tips[act, 2]
        i, j = rng.integers(len(act), size=(2, count))
        dy = y[i] - y[j]
        apart = np.abs(dy) > .01
        slope = np.r_[np.where(apart, (z[i] - z[j]) / np.where(apart, dy, 1.), 0.), np.zeros(9)]
        z0 = np.r_[z[i] - slope[:count] * y[i], np.quantile(z, np.linspace(.1, .9, 9))]
        height = (pb.sample.nose_z - z0) * 1000
        ok = (np.abs(slope) <= 2) & (height >= 0) & (height <= 600)
        slope, z0 = slope[ok], z0[ok]
        normal = unit(np.column_stack((np.zeros_like(slope), -slope, np.ones_like(slope))))
        return np.column_stack((z0, slope)), _crossing(pb, sec, normal, z0 * normal[:, 2])

    def operation(self, pb, params):
        return {"type": "cut_plane", "height_below_nose_mm": round(float(pb.sample.nose_z - params[0]) * 1000, 3),
                "slope": round(float(params[1]), 5)}

    def encode(self, pb, operation):
        return np.array([operation["height_below_nose_mm"], operation["slope"] * 100]), np.array([3., 3.])

    def decode(self, pb, x, operation):
        if not (0 <= x[0] <= 600 and abs(x[1]) <= 200):
            return None
        return {**operation, "height_below_nose_mm": round(float(x[0]), 3), "slope": round(float(x[1]) / 100, 5)}


def _guide(normal, offset):
    return {"type": "plane", "point_mm": [round(float(v), 3) for v in normal * offset * 1000],
            "normal": [round(float(v), 6) for v in normal]}


def _guide_arrays(guide):
    normal = unit(guide["normal"])
    return normal, float(np.asarray(guide["point_mm"]) @ normal) / 1000


class Plane:
    """A cut plane in any orientation, for lines that tilt sideways or sit above the nose."""
    name, label, rank = "plane", "斜面修剪", 3
    hint = "头发自然下垂，沿任意朝向的平面剪齐；发根一侧为法向正方向"
    example = {"type": "cut_plane", "guide": {"type": "plane", "point_mm": [0, 0, 250], "normal": [0.2, 0, 1]}}

    def hypotheses(self, pb, sec, act, rng, count):
        normal, offset = _planes_through(pb.tips[act], rng.integers(len(act), size=(count, 3)))
        flip = np.where(dot3(normal, pb.sample.roots[act].mean(0)) - offset < 0, -1., 1.)   # roots on the positive side
        normal, offset = normal * flip[:, None], offset * flip
        return np.column_stack((normal, offset)), _crossing(pb, sec, normal, offset)

    def operation(self, pb, params):
        return {"type": "cut_plane", "guide": _guide(params[:3], params[3])}

    def encode(self, pb, operation):
        return np.zeros(3), np.array([2., 2., 3.])

    def decode(self, pb, x, operation):
        normal, offset = _guide_arrays(operation["guide"])
        return {**operation, "guide": _guide(_tilt(normal, x[0], x[1]), offset + x[2] / 1000)}


class Lifted:
    """Hair combed to an elevation and cut at a guide plane: graduation and layers."""
    name, label, rank = "lifted", "提拉剪发", 4
    hint = "把发片提拉到 elevation_deg（0 下垂，90 垂直头皮，180 向上）并侧向偏移 overdirection_deg，剪到引导平面"
    example = {"type": "cut_lifted", "elevation_deg": 90, "overdirection_deg": 0,
               "guide": {"type": "plane", "point_mm": [0, 0, 650], "normal": [0, 0, 1]}}
    elevations = (0, 30, 60, 90, 120, 150, 180)
    overdirections = (-60, 0, 60)

    def hypotheses(self, pb, sec, act, rng, count):
        params, wanted = [], []
        per = max(6, count // 3)
        roots = pb.sample.roots[sec]
        for elevation in self.elevations:
            for over in (0,) if elevation == 90 else self.overdirections:      # at 90 deg the comb direction is the normal
                comb = pb.comb_directions(elevation, over)
                direction = comb[sec]
                ends = pb.sample.roots[act] + pb.target[act, None] * comb[act]
                normal, offset = _planes_through(ends, rng.integers(len(act), size=(per, 3)))
                if not len(normal):
                    continue
                numerator = offset[:, None] - dot3(roots, normal).T
                denominator = dot3(direction, normal).T
                distance = np.divide(numerator, denominator, out=np.full(numerator.shape, np.inf), where=np.abs(denominator) > 1e-10)
                wanted.append(np.where(np.isfinite(distance) & (distance > 0), distance, UNTOUCHED))
                params.append(np.column_stack((np.full(len(normal), elevation), np.full(len(normal), over), normal, offset)))
        if not params:
            return np.empty((0, 6)), np.empty((0, len(sec)))
        return np.concatenate(params), np.concatenate(wanted)

    def operation(self, pb, params):
        return {"type": "cut_lifted", "elevation_deg": round(float(params[0]), 3), "overdirection_deg": round(float(params[1]), 3),
                "guide": _guide(params[2:5], params[5])}

    def encode(self, pb, operation):
        return np.array([operation["elevation_deg"], operation["overdirection_deg"], 0, 0, 0]), np.array([8., 8., 2., 2., 3.])

    def decode(self, pb, x, operation):
        if not (0 <= x[0] <= 180 and -180 <= x[1] <= 180):
            return None
        normal, offset = _guide_arrays(operation["guide"])
        return {**operation, "elevation_deg": round(float(x[0]), 3), "overdirection_deg": round(float(x[1]), 3),
                "guide": _guide(_tilt(normal, x[2], x[3]), offset + x[4] / 1000)}


class Stationary:
    """Hair combed to one fixed point: length grows with distance from it (increase layers)."""
    name, label, rank = "stationary", "固定引导点", 2
    hint = "把发片都梳向一个固定点再剪，离该点越远留得越长"
    example = {"type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [0, -100, 560]}}

    def hypotheses(self, pb, sec, act, rng, count):
        index = rng.integers(len(act), size=(count, 4))
        r, t = pb.sample.roots[act][index], pb.target[act][index]
        matrix = 2 * (r[:, :1] - r[:, 1:])
        rhs = t[:, 1:] ** 2 - t[:, :1] ** 2 - np.sum(r[:, 1:] ** 2, axis=2) + np.sum(r[:, :1] ** 2, axis=2)
        # Cramer's rule on the three row vectors
        a, b, c = matrix[:, 0], matrix[:, 1], matrix[:, 2]
        bc, ca, ab = np.cross(b, c), np.cross(c, a), np.cross(a, b)
        det = np.einsum("ij,ij->i", a, bc)
        solvable = np.abs(det) > 1e-9
        point = (rhs[:, :1] * bc + rhs[:, 1:2] * ca + rhs[:, 2:] * ab)[solvable] / det[solvable, None]
        point = point[np.all(np.abs(point) < 5, axis=1)]
        return point, np.linalg.norm(point[:, None] - pb.sample.roots[sec][None], axis=2)

    def operation(self, pb, params):
        return {"type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [round(float(v) * 1000, 3) for v in params]}}

    def encode(self, pb, operation):
        return np.array(operation["guide"]["point_mm"], float), np.array([5., 5., 5.])

    def decode(self, pb, x, operation):
        return {**operation, "guide": {"type": "stationary", "point_mm": [round(float(v), 3) for v in x]}}


FAMILIES = {f.name: f for f in (Uniform(), Level(), Stationary(), Plane(), Lifted())}


def family_of(operation):
    """Which family an operation belongs to; None for anything the planner does not fit (thinning, perm, dye)."""
    if operation["type"] == "cut_length" and "length_map" not in operation:
        return FAMILIES["uniform"]
    if operation["type"] == "cut_plane":
        return FAMILIES["plane" if "guide" in operation else "level"]
    if operation["type"] == "cut_lifted":
        return FAMILIES["stationary" if operation["guide"]["type"] == "stationary" else "lifted"]
    return None
