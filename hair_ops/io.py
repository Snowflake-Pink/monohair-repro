"""Strict SI-unit strand IO; no dependency on another team's Python modules."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile

import numpy as np


def read_json(path):
    def invalid(value):
        raise ValueError(f"non-finite JSON value: {value}")
    with Path(path).open(encoding="utf-8-sig") as stream:
        value = json.load(stream, parse_constant=invalid)
    if not isinstance(value, dict):
        raise ValueError("JSON root must be an object")
    return value


def save_json(path, value):
    path = Path(path)
    raw = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, suffix=".tmp", encoding="utf-8", delete=False) as stream:
            name = stream.name; stream.write(raw)
        os.replace(name, path)
    finally:
        if name and Path(name).exists(): Path(name).unlink()


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def validate_arrays(points, offsets):
    p, o = np.asarray(points), np.asarray(offsets)
    if p.ndim != 2 or p.shape[1] != 3 or not np.isfinite(p).all():
        raise ValueError("expected finite (N,3) coordinates")
    if o.ndim != 1 or not len(o) or o.dtype.kind not in "iu" or o[0] != 0 or o[-1] != len(p) or np.any(o[1:] < o[:-1]):
        raise ValueError("invalid strand offsets")
    return p, o.astype(np.int64, copy=False)


def read_hair(path):
    path = Path(path)
    with path.open("rb") as stream:
        header = stream.read(8)
        if len(header) != 8:
            raise ValueError("truncated hair header")
        n, count = struct.unpack("<II", header)
        if path.stat().st_size != 8 + 2 * n + 12 * count:
            raise ValueError("hair file size differs from header")
        sizes = np.frombuffer(stream.read(2 * n), "<u2").astype(np.int64)
        if sizes.sum() != count:
            raise ValueError("hair strand counts differ from point total")
        p = np.fromfile(stream, "<f4", 3 * count).reshape(-1, 3)
    return validate_arrays(p, np.r_[0, np.cumsum(sizes)])


def write_hair(path, points, offsets):
    p, o = validate_arrays(points, offsets)
    sizes = np.diff(o)
    if len(sizes) > 2**32 - 1 or len(p) > 2**32 - 1 or np.any(sizes > 65535):
        raise ValueError("hair format count overflow")
    with np.errstate(over="ignore"):
        p = p.astype("<f4")
    if not np.isfinite(p).all():
        raise ValueError("coordinates overflow float32")
    with Path(path).open("wb") as stream:
        stream.write(struct.pack("<II", len(sizes), len(p)))
        sizes.astype("<u2").tofile(stream)
        p.tofile(stream)


def read_obj(path):
    vertices, faces = [], []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        parts = line.split("#", 1)[0].split()
        if not parts:
            continue
        if parts[0] == "v":
            if len(parts) < 4:
                raise ValueError("OBJ vertex needs three coordinates")
            vertices.append(list(map(float, parts[1:4])))
        elif parts[0] == "f":
            ids = [int(x.split("/")[0]) for x in parts[1:]]
            if len(ids) < 3 or 0 in ids:
                raise ValueError("invalid OBJ face")
            ids = [i - 1 if i > 0 else len(vertices) + i for i in ids]
            if min(ids) < 0 or max(ids) >= len(vertices):
                raise ValueError("OBJ face index outside vertices")
            faces.extend((ids[0], ids[i], ids[i + 1]) for i in range(1, len(ids) - 1))
    v, f = np.asarray(vertices, float).reshape(-1, 3), np.asarray(faces, np.int64).reshape(-1, 3)
    if not len(v) or not len(f) or not np.isfinite(v).all():
        raise ValueError("OBJ requires finite vertices and faces")
    return v, f


def pack(curves):
    offsets = np.r_[0, np.cumsum([len(q) for q in curves])].astype(np.int64)
    return np.concatenate(curves) if curves else np.empty((0, 3)), offsets


def working(points, shift=None):
    p = np.asarray(points)[:, [0, 2, 1]].astype(float)
    p[:, 1] *= -1
    return p if shift is None else p - shift


def native(points, shift=None):
    p = np.asarray(points) if shift is None else np.asarray(points) + shift
    return np.column_stack((p[:, 0], p[:, 2], -p[:, 1]))


def inside(root, value):
    root = Path(root).resolve()
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError("bundle path escapes its directory")
    return path
