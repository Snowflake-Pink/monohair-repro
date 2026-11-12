"""Flat strand arrays of the UNMODIFIED asset, for fast planning-time evaluation.

All coordinates are working coordinates in metres. IDs are original strand IDs.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .. import io
from ..geometry import arclength


@dataclass
class StrandSample:
    ids: np.ndarray
    offsets: np.ndarray
    points: np.ndarray
    arc: np.ndarray
    roots: np.ndarray
    normals: np.ndarray
    labels: np.ndarray
    length: np.ndarray
    region_center: np.ndarray
    nose_z: float
    asset_id: str
    total_strands: int

    def __post_init__(self):
        delta = self.roots[:, :2] - self.region_center[:2]
        self.azimuth_deg = np.degrees(np.arctan2(delta[:, 1], delta[:, 0])) % 360

    @property
    def count(self):
        return len(self.ids)

    @property
    def root_height(self):
        return self.roots[:, 2]

    def strand_of_point(self):
        return np.repeat(np.arange(self.count), np.diff(self.offsets))

    def segment_at(self, lengths):
        """Index of the segment holding a material length on every strand, and the fraction along it."""
        start, last = self.offsets[:-1], self.offsets[1:] - 1
        t = np.clip(lengths, 0, self.arc[last])
        # one global sorted key: strands are separated by more than any hair length
        span = float(self.arc.max()) + 1.
        key = self.arc + span * self.strand_of_point()
        j = np.searchsorted(key, t + span * np.arange(self.count), side="right") - 1
        j = np.clip(j, start, last - 1)
        return j, (t - self.arc[j]) / np.maximum(self.arc[j + 1] - self.arc[j], 1e-12)

    def point_at(self, lengths):
        """Position at a material length along every strand (clamped to the strand)."""
        j, w = self.segment_at(lengths)
        return self.points[j] + w[:, None] * (self.points[j + 1] - self.points[j])


def dot3(a, b):
    """a @ b.T for (N,3) and (M,3) or (3,) arrays, written out.

    These products are small; a threaded BLAS spends far longer waking its
    workers on a many-core machine than doing the arithmetic.
    """
    b = np.asarray(b, float)
    if b.ndim == 1:
        return a[:, 0] * b[0] + a[:, 1] * b[1] + a[:, 2] * b[2]
    return a[:, :1] * b[:, 0] + a[:, 1:2] * b[:, 1] + a[:, 2:] * b[:, 2]


def valid_ids(state):
    return np.array([i for i, q in enumerate(state.current) if len(q) >= 2], dtype=np.int64)


def from_state(state, ids=None, *, max_strands=None, seed=7):
    """Sample a freshly loaded asset. `seed=7` picks the workbench's display strands first."""
    if ids is None:
        ids = valid_ids(state)
        if max_strands is not None and len(ids) > max_strands:
            ids = np.sort(np.random.default_rng(seed).choice(ids, max_strands, replace=False))
    ids = np.asarray(ids, dtype=np.int64)
    curves = [state.current[i] for i in ids]
    if any(len(q) < 2 for q in curves):
        raise ValueError("sampled strands need at least two points")
    points, offsets = io.pack(curves)
    arc = np.concatenate([arclength(q) for q in curves])
    return StrandSample(ids, offsets, io.working(points, state.shift), arc, state.roots[ids], state.root_normals[ids],
                        state.labels[ids], arc[offsets[1:] - 1].copy(), np.asarray(state.region_center, float),
                        float(state.nose_z), state.config["asset_id"], state.count)


def chunks(state, size=20000):
    """Every usable strand of the asset, a bounded number at a time."""
    ids = valid_ids(state)
    for start in range(0, len(ids), size):
        yield from_state(state, ids[start:start + size])
