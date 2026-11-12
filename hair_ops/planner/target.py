"""A haircut target as one keep length per original strand ID."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .. import io
from ..geometry import arclength
from ..plan import validate_plan
from . import sample as sampling
from .forward import keep_lengths


@dataclass
class LengthTarget:
    strand_ids: np.ndarray
    keep_length_m: np.ndarray
    source: dict = field(default_factory=dict)

    def __post_init__(self):
        self.strand_ids = np.asarray(self.strand_ids, dtype=np.int64)
        self.keep_length_m = np.asarray(self.keep_length_m, dtype=float)
        if (self.strand_ids.ndim != 1 or self.keep_length_m.shape != self.strand_ids.shape
                or len(np.unique(self.strand_ids)) != len(self.strand_ids)
                or not np.isfinite(self.keep_length_m).all() or np.any(self.keep_length_m < 0)):
            raise ValueError("target needs unique strand IDs and finite, non-negative keep lengths")

    def on(self, sample):
        """Target lengths aligned with a sample's strands."""
        order = np.argsort(self.strand_ids)
        position = np.searchsorted(self.strand_ids[order], sample.ids)
        position = np.minimum(position, len(order) - 1)
        if not np.array_equal(self.strand_ids[order][position], sample.ids):
            raise ValueError("target does not cover every sampled strand")
        return self.keep_length_m[order][position]

    def save(self, path):
        """Same arrays a `cut_length` operation accepts as `length_map`."""
        np.savez_compressed(path, strand_ids=self.strand_ids, keep_length_m=self.keep_length_m)

    @classmethod
    def from_npz(cls, path):
        """A saved target, or the `length_map.npz` of an operation bundle."""
        with np.load(path, allow_pickle=False) as data:
            key = "keep_length_m" if "keep_length_m" in data.files else "keep_lengths_m"
            return cls(data["strand_ids"], data[key], {"kind": "length_map", "path": str(path), "sha256": io.digest(path)})

    @classmethod
    def from_hair(cls, path):
        """A strand file with the same strands, in the same order, as the asset."""
        points, offsets = io.read_hair(path)
        lengths = [float(arclength(points[a:b])[-1]) if b > a else 0. for a, b in zip(offsets[:-1], offsets[1:])]
        return cls(np.arange(len(offsets) - 1), lengths, {"kind": "hair", "path": str(path), "sha256": io.digest(path)})

    @classmethod
    def from_plan(cls, state, plan, *, chunk=20000):
        """Self-made problem: what a known plan leaves on every strand of the asset."""
        plan = validate_plan(plan)
        keep = state.lengths()
        for part in sampling.chunks(state, chunk):
            keep[part.ids] = keep_lengths(part, plan["operations"])
        return cls(np.arange(state.count), keep, {"kind": "plan", "operations": len(plan["operations"])})


def load_target(spec, state=None):
    """`.npz` length map, operation bundle directory, `.hair` file, or a plan `.json` (needs the asset state)."""
    path = Path(spec)
    if path.is_dir():
        return LengthTarget.from_npz(path / "length_map.npz")
    if path.suffix == ".npz":
        return LengthTarget.from_npz(path)
    if path.suffix == ".hair":
        return LengthTarget.from_hair(path)
    if path.suffix == ".json":
        if state is None:
            raise ValueError("a plan target needs the loaded asset")
        return LengthTarget.from_plan(state, io.read_json(path))
    raise ValueError("target must be a length map .npz, a bundle directory, a .hair file or a plan .json")
