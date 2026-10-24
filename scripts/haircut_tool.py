"""Deterministic MonoHair inspection, plane/soft-edge cutting and evaluation.

Files stay in the original MonoHair frame (metres, Y up, face +Z).
Only plane calculations use the fixed Blender frame (X, -Z, Y) - shift.
All paths in an asset configuration are relative to the repository root.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
REGION_NAMES = ('right', 'back', 'left', 'front')


def resolve_path(path):
    path = Path(path)
    return path.resolve() if path.is_absolute() else (REPO_ROOT / path).resolve()


def read_json(path):
    value = json.loads(resolve_path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ValueError('JSON root must be an object')
    return value


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _validate_arrays(points, offsets):
    points, offsets = np.asarray(points), np.asarray(offsets)
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError('points must have shape (N, 3)')
    if offsets.ndim != 1 or len(offsets) < 1 or not np.issubdtype(offsets.dtype, np.integer):
        raise ValueError('offsets must be an integer vector')
    if offsets[0] != 0 or offsets[-1] != len(points) or np.any(np.diff(offsets) < 0):
        raise ValueError('invalid offsets: expected monotone boundaries from 0 to N')
    if not np.isfinite(points).all():
        raise ValueError('non-finite point coordinates')
    return points, offsets.astype(np.int64, copy=False)


def read_hair(path):
    path = Path(path)
    with path.open('rb') as f:
        header = f.read(8)
        if len(header) != 8:
            raise ValueError('invalid or truncated .hair header')
        strands, total = struct.unpack('<II', header)
        if path.stat().st_size != 8 + 2 * strands + 12 * total:
            raise ValueError('.hair file size does not match header (truncated or wrong format)')
        counts = np.frombuffer(f.read(2 * strands), dtype='<u2').astype(np.int64)
        if int(counts.sum()) != total:
            raise ValueError('.hair point counts do not match total')
        points = np.fromfile(f, dtype='<f4', count=3 * total).reshape(-1, 3)
    offsets = np.r_[0, np.cumsum(counts)]
    return _validate_arrays(points, offsets)


def write_hair(path, points, offsets):
    points, offsets = _validate_arrays(points, offsets)
    counts = np.diff(offsets)
    if len(counts) > np.iinfo(np.uint32).max or len(points) > np.iinfo(np.uint32).max:
        raise ValueError('.hair uint32 count overflow')
    if np.any(counts > np.iinfo(np.uint16).max):
        raise ValueError('.hair strand point count exceeds uint16 limit')
    with np.errstate(over='ignore'):
        points32 = points.astype('<f4', copy=False)
    if not np.isfinite(points32).all():
        raise ValueError('coordinates overflow float32')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('wb') as f:
        f.write(struct.pack('<II', len(counts), len(points)))
        counts.astype('<u2').tofile(f)
        points32.tofile(f)


def read_obj(path):
    vertices, faces = [], []
    with Path(path).open(encoding='utf-8-sig') as f:
        for line in f:
            parts = line.split()
            if not parts or parts[0].startswith('#'):
                continue
            if parts[0] == 'v':
                if len(parts) < 4:
                    raise ValueError('invalid OBJ vertex')
                vertices.append([float(v) for v in parts[1:4]])
            elif parts[0] == 'f':
                indices = []
                for token in parts[1:]:
                    if token.startswith('#'):
                        break
                    index = int(token.split('/')[0])
                    if index == 0:
                        raise ValueError('OBJ indices are one-based')
                    index = index - 1 if index > 0 else len(vertices) + index
                    if index < 0 or index >= len(vertices):
                        raise ValueError('OBJ face index out of range')
                    indices.append(index)
                if len(indices) < 3:
                    raise ValueError('OBJ face needs at least three vertices')
                faces.extend([indices[0], indices[i], indices[i + 1]] for i in range(1, len(indices) - 1))
    vertices = np.asarray(vertices, np.float64).reshape(-1, 3)
    faces = np.asarray(faces, np.int64).reshape(-1, 3)
    if not len(vertices) or not len(faces) or not np.isfinite(vertices).all():
        raise ValueError('OBJ must contain finite vertices and faces')
    return vertices, faces


def to_blender(points):
    result = np.asarray(points)[:, [0, 2, 1]].astype(np.float64)
    result[:, 1] *= -1
    return result


def from_blender(points, shift):
    p = np.asarray(points, np.float64) + shift
    return np.column_stack((p[:, 0], p[:, 2], -p[:, 1])).astype(np.float32)


def strand_lengths(points, offsets):
    """Float64 accumulation without making a full float64 copy of the asset."""
    if not len(points):
        return np.zeros(len(offsets) - 1)
    distances = np.zeros(len(points), np.float64)
    for start in range(0, len(points) - 1, 500_000):
        end = min(start + 500_000, len(points) - 1)
        distances[start:end] = np.linalg.norm(
            points[start + 1:end + 1].astype(np.float64) - points[start:end].astype(np.float64), axis=1)
    ends = offsets[1:] - 1
    distances[ends[ends >= 0]] = 0
    prefix = np.r_[0., np.cumsum(distances)]
    return prefix[offsets[1:]] - prefix[offsets[:-1]]


def _curve_crossing(q, plane_z, slope):
    """First above/on -> strictly below crossing; touching and rising is not a cut."""
    f = q[:, 2] - plane_z - slope * q[:, 1]
    hits = np.flatnonzero((f[:-1] >= 0) & (f[1:] < 0))
    if not len(hits):
        return None
    j = int(hits[0])
    t = float(f[j] / (f[j] - f[j + 1]))
    point = q[j] + t * (q[j + 1] - q[j])
    arc = float(np.linalg.norm(np.diff(q[:j + 1], axis=0), axis=1).sum())
    arc += float(np.linalg.norm(point - q[j]))
    return j, point, arc


def cut_strands(points, offsets, plane_z, slope=0.0, min_keep_m=0.02):
    if not all(math.isfinite(float(v)) for v in (plane_z, slope, min_keep_m)) or min_keep_m < 0:
        raise ValueError('cut parameters must be finite; min_keep_m must be nonnegative')
    return _cut_at_heights(points, offsets, np.full(len(offsets) - 1, float(plane_z)), slope, min_keep_m)


def _validate_softness(softness_mm, seed):
    if (isinstance(softness_mm, bool) or not isinstance(softness_mm, (int, float))
            or not math.isfinite(softness_mm) or not 0 <= softness_mm <= 20):
        raise ValueError('softness_mm must be a finite number in [0, 20]')
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2147483647:
        raise ValueError('seed must be an integer in [0, 2147483647]')


def soft_cut_heights(points, offsets, plane_z, slope=0.0, softness_mm=12, seed=7):
    """Bounded, reproducible per-curve heights derived ONLY from original curves.

    Most variation is shared by neighbouring baseline crossing locations. A
    smaller strand-ID hash term breaks up the edge without moving any point.
    softness_mm bounds the vertical offset, rather than claiming physical accuracy.
    """
    points, offsets = _validate_arrays(points, offsets)
    _validate_softness(softness_mm, seed)
    if not all(math.isfinite(float(v)) for v in (plane_z, slope)):
        raise ValueError('plane parameters must be finite')
    count = len(offsets) - 1
    if softness_mm == 0:
        return np.full(count, float(plane_z))
    reference = np.zeros((count, 2), np.float64)
    for sid, (a, b) in enumerate(zip(offsets[:-1], offsets[1:])):
        q = points[a:b]
        if not len(q):
            continue
        f = q[:, 2] - plane_z - slope * q[:, 1]
        hits = np.flatnonzero((f[:-1] >= 0) & (f[1:] < 0))
        if len(hits):
            j = int(hits[0])
            t = f[j] / (f[j] - f[j + 1])
            reference[sid] = q[j, :2] + t * (q[j + 1, :2] - q[j, :2])
        else:
            reference[sid] = q[int(np.argmin(np.abs(f))), :2]
    # SplitMix64-style integer mixing: independent of Python hash randomization,
    # candidate iteration order, NumPy RNG state and other cuts in this session.
    mask = (1 << 64) - 1
    code = np.arange(1, count + 1, dtype=np.uint64) ^ np.uint64(((seed + 1) * 0x9E3779B97F4A7C15) & mask)
    code = (code ^ (code >> 30)) * np.uint64(0xBF58476D1CE4E5B9)
    code = (code ^ (code >> 27)) * np.uint64(0x94D049BB133111EB)
    code ^= code >> 31
    jitter = (code >> 11).astype(np.float64) / (1 << 53) * 2 - 1
    x, y = reference.T
    phase = (seed % 65536) * 2 * math.pi / 65536
    smooth = (np.sin(2 * math.pi * (x + .37 * y) / .045 + phase)
              + .6 * np.sin(2 * math.pi * (-.35 * x + .94 * y) / .027 + 1.7 * phase)
              + .4 * np.sin(2 * math.pi * (.7 * x - .6 * y) / .070 + 2.3 * phase)) / 2
    return plane_z + softness_mm / 1000 * (.7 * smooth + .3 * jitter)


def cut_soft_strands(points, offsets, plane_z, slope=0.0, min_keep_m=0.02, softness_mm=12, seed=7):
    _validate_softness(softness_mm, seed)
    if not math.isfinite(float(min_keep_m)) or min_keep_m < 0:
        raise ValueError('min_keep_m must be finite and nonnegative')
    if softness_mm == 0:
        return cut_strands(points, offsets, plane_z, slope, min_keep_m)
    heights = soft_cut_heights(points, offsets, plane_z, slope, softness_mm, seed)
    return _cut_at_heights(points, offsets, heights, slope, min_keep_m)


def _cut_at_heights(points, offsets, heights, slope, min_keep_m, selected_mask=None):
    points, offsets = _validate_arrays(points, offsets)
    if selected_mask is None:
        selected_mask = np.ones(len(offsets) - 1, dtype=bool)
    else:
        selected_mask = np.asarray(selected_mask)
        if selected_mask.dtype != np.bool_ or selected_mask.shape != (len(offsets) - 1,):
            raise ValueError('selected_mask must be one boolean per original strand')
    report = {key: [] for key in ('cut_ids', 'protected_ids', 'unreachable_ids', 'crossing_ids', 'degenerate_ids')}
    pieces, counts = [], []
    for sid, (a, b) in enumerate(zip(offsets[:-1], offsets[1:])):
        plane_z = heights[sid]
        q = points[a:b].astype(np.float64)
        kept = q
        if not selected_mask[sid]:
            pass
        elif len(q) < 2 or not np.any(np.diff(q, axis=0)):
            report['degenerate_ids'].append(sid)
        else:
            hit = _curve_crossing(q, plane_z, slope)
            if hit is not None:
                report['crossing_ids'].append(sid)
            if q[0, 2] - plane_z - slope * q[0, 1] < -1e-12:
                report['unreachable_ids'].append(sid)
            elif hit is not None:
                j, point, arc = hit
                if arc + 1e-12 < min_keep_m:
                    report['protected_ids'].append(sid)
                else:
                    # Do not insert a duplicate endpoint when the crossing is at an existing vertex.
                    kept = q[:j + 1]
                    if np.linalg.norm(point - kept[-1]) > 1e-12:
                        kept = np.vstack((kept, point))
                    if len(kept) < len(q) or not np.array_equal(kept, q):
                        report['cut_ids'].append(sid)
        pieces.append(kept)
        counts.append(len(kept))
    result = np.concatenate(pieces) if pieces else np.empty((0, 3), np.float64)
    return result, np.r_[0, np.cumsum(counts, dtype=np.int64)], report


def load_asset(config_path):
    cfg = read_json(config_path)
    if cfg.get('input_units') != 'm' or cfg.get('input_coordinate_system') != 'monohair_y_up':
        raise ValueError('this version requires confirmed original monohair_y_up coordinates in metres')
    if cfg.get('working_coordinate_system', 'blender_z_up_centered_v1') != 'blender_z_up_centered_v1':
        raise ValueError('unsupported working coordinate system')
    hair_path, bust_path = resolve_path(cfg['hair_path']), resolve_path(cfg['bust_path'])
    native, off = read_hair(hair_path)
    vertices, faces = read_obj(bust_path)
    if not len(native) or not np.any(np.diff(off) >= 2):
        raise ValueError('asset contains no usable hair curves')
    work, bust = to_blender(native), to_blender(vertices)
    shift = np.array([(work[:, 0].min() + work[:, 0].max()) / 2,
                      (work[:, 1].min() + work[:, 1].max()) / 2, bust[:, 2].min()])
    work -= shift
    bust -= shift
    head = bust[bust[:, 2] > bust[:, 2].max() - .25]
    nose = head[np.argmin(head[:, 1])]
    return {'config': cfg, 'hair_path': hair_path, 'bust_path': bust_path,
            'native': native, 'off': off, 'work': work, 'bust': bust, 'faces': faces,
            'shift': shift, 'nose': nose}


def partition_asset(asset):
    """Assign original strands to four fixed angular regions.

    Use each curve's first downward crossing of an ORIGINAL, fixed reference
    plane. If it never crosses, use its closest original sample instead. This
    avoids relabelling a curve when candidate height, slope or softness changes.
    In the working frame face is -Y, so +X/right, +Y/back, -X/left, -Y/front.
    Region bins are half-open and start 45 degrees before their centre angle.
    """
    points, offsets = _validate_arrays(asset['work'], asset['off'])
    bust = np.asarray(asset['bust'], dtype=np.float64)
    head = bust[bust[:, 2] > bust[:, 2].max() - .25]
    center = (head[:, :2].min(axis=0) + head[:, :2].max(axis=0)) / 2
    reference_z = float(asset['nose'][2] - .105)
    labels = np.full(len(offsets) - 1, -1, dtype=np.int8)
    for sid, (a, b) in enumerate(zip(offsets[:-1], offsets[1:])):
        q = points[a:b]
        if not len(q):
            continue
        distances = q[:, 2] - reference_z
        crossings = np.flatnonzero((distances[:-1] >= 0) & (distances[1:] < 0))
        if len(crossings):
            j = int(crossings[0])
            fraction = distances[j] / (distances[j] - distances[j + 1])
            xy = q[j, :2] + fraction * (q[j + 1, :2] - q[j, :2])
        else:
            xy = q[int(np.argmin(np.abs(distances))), :2]
        phi = math.atan2(float(xy[1] - center[1]), float(xy[0] - center[0]))
        labels[sid] = math.floor((phi + math.pi / 4) / (math.pi / 2)) % 4
    metadata = {
        'method': 'original first downward crossing at fixed nose minus 105 mm; nearest original sample fallback; half-open angular sectors',
        'reference_z_m': reference_z, 'center_xy_m': center.tolist(),
        'center_method': 'XY bounding-box centre of original bust vertices within top 0.25 m',
        'region_names': list(REGION_NAMES),
        'counts': {**{name: int(np.count_nonzero(labels == code)) for code, name in enumerate(REGION_NAMES)},
                   'unassigned': int(np.count_nonzero(labels < 0))},
        'labels_sha256': hashlib.sha256(labels.tobytes()).hexdigest(),
    }
    return labels, metadata


def _asset_provenance(asset):
    return {'hair_sha256': sha256_file(asset['hair_path']), 'bust_sha256': sha256_file(asset['bust_path']),
            'asset_id': asset['config']['asset_id'], 'working_shift_m': asset['shift'].tolist(),
            'nose_estimate_working_m': asset['nose'].tolist(),
            'input_coordinate_system': 'monohair_y_up', 'output_coordinate_system': 'monohair_y_up',
            'units': 'm', 'coordinate_transform': '(x, y, z) -> (x, -z, y) - shift',
            'nose_method': 'frontmost vertex within top 0.25 m of bust; not a measured chin landmark'}


def inspect_asset(config_path):
    asset = load_asset(config_path)
    p, off = asset['native'], asset['off']
    lengths = strand_lengths(p, off)
    summary = {**_asset_provenance(asset), 'hair_path': str(asset['hair_path']),
               'bust_path': str(asset['bust_path']), 'strands': len(off) - 1, 'points': len(p),
               'bust_vertices': len(asset['bust']), 'bust_faces': len(asset['faces']),
               'file_bytes': asset['hair_path'].stat().st_size,
               'finite_coordinates': True, 'degenerate_curves': int((lengths <= 1e-12).sum()),
               'native_bounds_m': [p.min(0).tolist(), p.max(0).tolist()],
               'working_bounds_m': [asset['work'].min(0).tolist(), asset['work'].max(0).tolist()],
               'length_mm': {'min': float(lengths.min() * 1000), 'median': float(np.median(lengths) * 1000),
                             'p95': float(np.percentile(lengths, 95) * 1000), 'max': float(lengths.max() * 1000)},
               'supported_operations': [f'{op}:{region}' for op in ('cut_plane', 'cut_soft')
                                        for region in ('all', *REGION_NAMES)],
               'fragment_policy': 'preserve IDs and curve starts; below-plane starts are retained and reported unreachable'}
    scalp_path = asset['config'].get('scalp_path')
    if scalp_path:
        from scipy.spatial import cKDTree
        scalp, _ = read_obj(resolve_path(scalp_path))
        nonempty = np.diff(off) > 0
        distances = cKDTree(scalp).query(p[off[:-1][nonempty]])[0]
        summary['scalp_proximity'] = {'method': 'nearest scalp vertex, diagnostic only; not exact surface distance',
                                      'threshold_mm': 15, 'near_curve_starts': int((distances < .015).sum()),
                                      'far_curve_starts': int((distances >= .015).sum()),
                                      'median_distance_mm': float(np.median(distances) * 1000)}
    return summary


def validate_operation(operation):
    if not isinstance(operation, dict):
        raise ValueError('operation must be an object')
    allowed = {'op', 'region', 'cut_below_nose_mm', 'cut_slope', 'min_keep_length_mm'}
    soft = operation.get('op') == 'cut_soft'
    if soft:
        allowed |= {'softness_mm', 'seed'}
    if set(operation) - allowed:
        raise ValueError(f'unsupported operation fields: {sorted(set(operation) - allowed)}')
    if operation.get('op') not in {'cut_plane', 'cut_soft'} or operation.get('region') not in ('all', *REGION_NAMES):
        raise ValueError('unsupported_operation: cut_plane/cut_soft region must be all, front, back, left or right')
    values = {}
    for key, lo, hi in [('cut_below_nose_mm', 0, 300), ('cut_slope', -1, 1), ('min_keep_length_mm', 1, 200)]:
        value = operation.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(f'{key} must be a finite number in [{lo}, {hi}]')
        values[key] = float(value)
    if soft:
        _validate_softness(operation.get('softness_mm'), operation.get('seed'))
        values.update(softness_mm=float(operation['softness_mm']), seed=operation['seed'])
    if operation['region'] != 'all':
        values['region'] = operation['region']
    return values


def validate_target(target, asset_id=None):
    """Reject unsupported requirements instead of silently dropping them."""
    allowed = {'schema_version', 'asset_id', 'template', 'target', 'constraints', 'region'}
    if not isinstance(target, dict) or set(target) - allowed:
        raise ValueError('unsupported target fields or non-object target')
    if target.get('schema_version', '1.0') != '1.0':
        raise ValueError('unsupported target schema_version')
    if not isinstance(target.get('asset_id'), str) or not target['asset_id'].strip():
        raise ValueError('target requires a nonempty asset_id')
    if asset_id is not None and target['asset_id'] != asset_id:
        raise ValueError('target and asset IDs differ')
    if target.get('template') not in {'bob_plane', 'bob_soft'}:
        raise ValueError('unsupported target template')
    geometry, constraints = target.get('target'), target.get('constraints')
    fields = {'cut_below_nose_mm', 'cut_slope'}
    soft = target['template'] == 'bob_soft'
    if soft:
        fields |= {'softness_mm', 'seed'}
    if not isinstance(geometry, dict) or set(geometry) != fields:
        raise ValueError('target geometry has unsupported or missing fields')
    if not isinstance(constraints, dict) or set(constraints) != {'min_keep_length_mm', 'allow_length_increase', 'preserve_roots'}:
        raise ValueError('unsupported or missing target constraints')
    if constraints['allow_length_increase'] is not False or constraints['preserve_roots'] is not True:
        raise ValueError('only no-growth, preserve-roots targets are supported')
    return validate_operation({'op': 'cut_soft' if soft else 'cut_plane', 'region': target.get('region', 'all'), **geometry,
                               'min_keep_length_mm': constraints['min_keep_length_mm']})


def validate_plan(plan, asset_id=None):
    allowed = {'schema_version', 'asset_id', 'source_target', 'operations'}
    if not isinstance(plan, dict) or set(plan) - allowed:
        raise ValueError('unsupported plan fields or non-object plan')
    if plan.get('schema_version', '1.0') != '1.0':
        raise ValueError('unsupported plan schema_version')
    if not isinstance(plan.get('asset_id'), str) or not plan['asset_id'].strip():
        raise ValueError('plan requires a nonempty asset_id')
    if asset_id is not None and plan['asset_id'] != asset_id:
        raise ValueError('plan and asset IDs differ')
    if 'source_target' in plan and (not isinstance(plan['source_target'], str) or not plan['source_target'].strip()):
        raise ValueError('source_target must be a nonempty file path')
    operations = plan.get('operations')
    if not isinstance(operations, list) or len(operations) != 1:
        raise ValueError('this version supports exactly one cut_plane/cut_soft operation')
    return validate_operation(operations[0])


def _check_target_style(plan_params, target_params):
    if plan_params.get('region', 'all') != target_params.get('region', 'all'):
        raise ValueError('plan region does not match fixed target region')
    if ('softness_mm' in plan_params) != ('softness_mm' in target_params):
        raise ValueError('plan operation does not match fixed target style')
    if 'softness_mm' in target_params:
        if any(plan_params[k] != target_params[k] for k in ('softness_mm', 'seed')):
            raise ValueError('plan cannot change fixed target softness_mm or seed')


def _heights_for_parameters(asset, params):
    plane_z = float(asset['nose'][2] - params['cut_below_nose_mm'] / 1000)
    if 'softness_mm' in params:
        return soft_cut_heights(asset['work'], asset['off'], plane_z, params['cut_slope'],
                                params['softness_mm'], params['seed'])
    return np.full(len(asset['off']) - 1, plane_z)


def apply_plan(config_path, plan, out_dir):
    plan = read_json(plan) if not isinstance(plan, dict) else plan
    params = validate_plan(plan)
    target_hash = sha256_file(resolve_path(plan['source_target'])) if plan.get('source_target') else None
    if target_hash is not None:
        target_params = validate_target(read_json(plan['source_target']), plan['asset_id'])
        _check_target_style(params, target_params)
        if params['min_keep_length_mm'] < target_params['min_keep_length_mm']:
            raise ValueError('plan cannot lower the fixed target minimum keep length')
    asset = load_asset(config_path)
    validate_plan(plan, asset['config']['asset_id'])
    out_dir = resolve_path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError('output directory must be new or empty; each candidate starts from the original asset')
    out_dir.mkdir(parents=True, exist_ok=True)
    plane_z = float(asset['nose'][2] - params['cut_below_nose_mm'] / 1000)
    heights = _heights_for_parameters(asset, params)
    partition, selected_mask = None, None
    if params.get('region', 'all') != 'all':
        labels, partition = partition_asset(asset)
        selected_mask = labels == REGION_NAMES.index(params['region'])
        np.savez(out_dir / 'region_labels.npz', labels=labels, selected_mask=selected_mask,
                 original_id=np.arange(len(labels), dtype=np.int64))
    after, off, report = _cut_at_heights(asset['work'], asset['off'], heights, params['cut_slope'],
                                        params['min_keep_length_mm'] / 1000, selected_mask)
    native = from_blender(after, asset['shift'])
    # Preserve the exact original float32 root bits, including uncut curve starts.
    nonempty = np.diff(off) > 0
    native[off[:-1][nonempty]] = asset['native'][asset['off'][:-1][nonempty]]
    if selected_mask is not None:
        # Excluded strands are copied from native source without any coordinate
        # roundtrip; every original float32 coordinate remains bitwise equal.
        for sid in np.flatnonzero(~selected_mask):
            native[off[sid]:off[sid + 1]] = asset['native'][asset['off'][sid]:asset['off'][sid + 1]]
    after_path = out_dir / 'after.hair'
    write_hair(after_path, native, off)
    save_json(out_dir / 'plan.json', plan)
    save_json(out_dir / 'geometry_report.json', report)
    np.savez(out_dir / 'strand_ids.npz', original_id=np.arange(len(off) - 1, dtype=np.int64))
    meta = {**_asset_provenance(asset), 'source_asset_config': str(resolve_path(config_path)),
            'plane_z_m': plane_z, 'parameters': params, 'after_sha256': sha256_file(after_path),
            'tool_sha256': sha256_file(Path(__file__)),
            'cut_strands': len(report['cut_ids']), 'protected_strands': len(report['protected_ids']),
            'unreachable_strands': len(report['unreachable_ids']), 'total_strands': len(off) - 1,
            'original_points': len(asset['native']), 'after_points': len(native),
            'method': 'static geometry; first downward per-strand plane crossing; no lifting, relaxation or physics',
            'operation': plan['operations'][0]['op']}
    if partition is not None:
        meta['partition'] = partition
    if target_hash is not None:
        meta['source_target_sha256'] = target_hash
    save_json(out_dir / 'run_meta.json', meta)
    return {'run_dir': str(out_dir), 'after_hair': str(after_path), 'plan_path': str(out_dir / 'plan.json'),
            'cut_strands': meta['cut_strands'], 'total_strands': meta['total_strands'],
            'protected_strands': meta['protected_strands'], 'unreachable_strands': meta['unreachable_strands']}


def evaluate_run(config_path, run_dir, target_path):
    """Recompute target eligibility from original geometry, not from the chosen plan."""
    asset = load_asset(config_path)
    run_dir = resolve_path(run_dir)
    target = read_json(target_path)
    params = validate_target(target, asset['config']['asset_id'])
    meta = read_json(run_dir / 'run_meta.json')
    plan_params = validate_plan(read_json(run_dir / 'plan.json'), asset['config']['asset_id'])
    _check_target_style(plan_params, params)
    if plan_params != meta.get('parameters'):
        raise ValueError('recorded plan and execution parameters differ')
    if plan_params['min_keep_length_mm'] < params['min_keep_length_mm']:
        raise ValueError('recorded plan lowers the fixed target protection length')
    if meta.get('source_target_sha256') and meta['source_target_sha256'] != sha256_file(resolve_path(target_path)):
        raise ValueError('fixed target changed since apply; cannot fairly evaluate')
    if meta['hair_sha256'] != sha256_file(asset['hair_path']) or meta['bust_sha256'] != sha256_file(asset['bust_path']):
        raise ValueError('source asset changed since apply; cannot fairly evaluate')
    after_path = run_dir / 'after.hair'
    if meta['after_sha256'] != sha256_file(after_path):
        raise ValueError('output asset changed since apply; candidate provenance is invalid')
    after, after_off = read_hair(after_path)
    source, off = asset['native'], asset['off']
    if len(after_off) != len(off):
        raise ValueError('output strand IDs/count changed')
    source_counts, after_counts = np.diff(off), np.diff(after_off)
    selected_region = params.get('region', 'all')
    selected_mask = np.ones(len(off) - 1, dtype=bool)
    partition_counts = {'all': len(off) - 1}
    if selected_region != 'all':
        # Recompute exclusively from the original asset. Saved labels are an
        # explanatory artifact, never the evaluator's source of truth.
        labels, partition = partition_asset(asset)
        selected_mask = labels == REGION_NAMES.index(selected_region)
        partition_counts = partition['counts']
    same_nonempty = bool(np.array_equal(source_counts > 0, after_counts > 0))
    nonempty = (source_counts > 0) & (after_counts > 0)
    roots_delta = after[after_off[:-1][nonempty]].astype(np.float64) - source[off[:-1][nonempty]].astype(np.float64)
    root_error = float(np.linalg.norm(roots_delta, axis=1).max(initial=0) * 1000)
    before_lengths, after_lengths = strand_lengths(source, off), strand_lengths(after, after_off)
    delta = after_lengths - before_lengths
    minimum = params['min_keep_length_mm'] / 1000
    growth = float(delta.max(initial=0) * 1000)
    # Validate that every output is an original prefix plus at most one interpolated endpoint.
    prefix_error, prefix_violations, endpoint_error, endpoint_violations = 0., 0, 0., 0
    operation_violations, excluded_region_violations = 0, 0
    planned_heights = _heights_for_parameters(asset, plan_params)
    changed_mask = np.zeros(len(off) - 1, dtype=bool)
    for sid, (a, b, c, d) in enumerate(zip(off[:-1], off[1:], after_off[:-1], after_off[1:])):
        planned_z = planned_heights[sid]
        count = int(d - c)
        # Independently verify the declared operator's FIRST crossing, not only
        # that some later endpoint lies on the same plane and original segment.
        q = asset['work'][a:b]
        expected_count = len(q)
        expected_tip = q[-1] if len(q) else None
        if selected_mask[sid] and len(q) >= 2 and np.any(np.diff(q, axis=0)):
            above = q[0, 2] - planned_z - plan_params['cut_slope'] * q[0, 1] >= -1e-12
            hit = _curve_crossing(q, planned_z, plan_params['cut_slope']) if above else None
            if hit is not None and hit[2] + 1e-12 >= plan_params['min_keep_length_mm'] / 1000:
                j, expected_tip, _ = hit
                expected_count = j + 1 + int(np.linalg.norm(expected_tip - q[j]) > 1e-12)
        if count != expected_count:
            operation_violations += 1
        elif count:
            actual_tip = np.array([after[d - 1, 0], -after[d - 1, 2], after[d - 1, 1]], np.float64) - asset['shift']
            operation_violations += int(np.linalg.norm(actual_tip - expected_tip) > 1e-6)
        changed_mask[sid] = count != b - a or (count > 0 and not np.array_equal(after[c:d], source[a:b]))
        if not selected_mask[sid]:
            excluded_region_violations += int(not np.array_equal(after[c:d], source[a:b]))
        if count > b - a:
            prefix_violations += 1
        elif count > 1:
            err = float(np.abs(after[c:d - 1].astype(np.float64) - source[a:a + count - 1]).max(initial=0))
            prefix_error = max(prefix_error, err)
            prefix_violations += int(err > 1e-6)
            segment_start = source[a + count - 2].astype(np.float64)
            segment = source[a + count - 1].astype(np.float64) - segment_start
            tip = after[d - 1].astype(np.float64)
            denominator = float(segment @ segment)
            fraction = float((tip - segment_start) @ segment / denominator) if denominator else 0.
            closest = segment_start + np.clip(fraction, 0, 1) * segment
            err = float(np.linalg.norm(tip - closest))
            endpoint_error = max(endpoint_error, err)
            endpoint_violations += int(err > 1e-6)
    changed = np.flatnonzero(changed_mask)
    protected_violations = changed[after_lengths[changed] < minimum - 1e-7]
    constraints_passed = bool(same_nonempty and root_error <= .001 and growth <= .1
                              and not len(protected_violations) and not prefix_violations
                              and not endpoint_violations and not operation_violations
                              and not excluded_region_violations)
    plane_z = float(asset['nose'][2] - params['cut_below_nose_mm'] / 1000)
    target_heights = _heights_for_parameters(asset, params)
    reachable, protected, unreachable, short, errors, matched = [], [], [], 0, [], 0
    base_errors, cut_base_offsets = [], []
    for sid, (a, b) in enumerate(zip(off[:-1], off[1:])):
        if not selected_mask[sid]:
            continue
        q = asset['work'][a:b]
        if len(q) < 2:
            continue
        target_z = target_heights[sid]
        if changed_mask[sid] and after_counts[sid]:
            tip = after[after_off[sid + 1] - 1]
            tip_work = np.array([tip[0], -tip[2], tip[1]], np.float64) - asset['shift']
            cut_base_offsets.append(float((tip_work[2] - plane_z - params['cut_slope'] * tip_work[1]) * 1000))
        if q[0, 2] - target_z - params['cut_slope'] * q[0, 1] < -1e-12:
            unreachable.append(sid)
            continue
        hit = _curve_crossing(q, target_z, params['cut_slope'])
        if hit is None:
            short += 1
            continue
        if hit[2] + 1e-12 < minimum:
            protected.append(sid)
            continue
        reachable.append(sid)
        if after_counts[sid] == 0:
            continue
        tip = after[after_off[sid + 1] - 1]
        tip_work = np.array([tip[0], -tip[2], tip[1]], np.float64) - asset['shift']
        err = abs(tip_work[2] - target_z - params['cut_slope'] * tip_work[1]) / math.sqrt(1 + params['cut_slope'] ** 2)
        errors.append(err * 1000)
        base_errors.append(abs(tip_work[2] - plane_z - params['cut_slope'] * tip_work[1]) / math.sqrt(1 + params['cut_slope'] ** 2) * 1000)
        # Float32 may leave a sub-micrometre crossing bitwise unchanged. It still
        # satisfies the declared 1 mm target tolerance; requiring an arbitrary
        # minimum length reduction would incorrectly reject a valid plane cut.
        matched += int(err <= .001)
    coverage = matched / len(reachable) if reachable else None
    if not constraints_passed or (reachable and coverage < 1 - 1e-12):
        status = 'fail'
    elif protected or unreachable or not reachable:
        status = 'partial'
    else:
        status = 'pass'
    metrics = {'asset_id': asset['config']['asset_id'], 'after_hair': str(after_path),
               'target_file': str(resolve_path(target_path)), 'target_sha256': sha256_file(resolve_path(target_path)),
               'after_sha256': sha256_file(after_path), 'constraints_passed': constraints_passed,
               'target_status': status, 'total_strands': len(off) - 1, 'cut_strands': len(changed),
               'cut_fraction': len(changed) / max(len(off) - 1, 1), 'target_coverage': coverage,
               'target_coverage_applicable': bool(reachable),
               'target_reachable_strands': len(reachable), 'target_matched_strands': matched,
               'protected_strands': len(protected), 'unreachable_strands': len(unreachable),
               'no_crossing_strands': short, 'max_root_displacement_mm': root_error,
               'max_length_increase_mm': growth, 'length_increase_violations': int((delta > .0001).sum()),
               'min_keep_violations': len(protected_violations), 'prefix_violations': prefix_violations,
               'max_prefix_displacement_mm': prefix_error * 1000,
               'endpoint_violations': endpoint_violations, 'max_endpoint_off_segment_mm': endpoint_error * 1000,
               'operation_violations': operation_violations,
               'selected_region': selected_region,
               'selected_region_strands': int(np.count_nonzero(selected_mask)),
               'excluded_region_strands': int(np.count_nonzero(~selected_mask)),
               'excluded_region_violations': excluded_region_violations,
               'partition_counts': partition_counts,
               'tip_target_error_mean_mm': float(np.mean(errors)) if errors else None,
               'tip_target_error_p95_mm': float(np.percentile(errors, 95)) if errors else None,
               'tip_target_error_max_mm': float(np.max(errors)) if errors else None,
               'tip_plane_error_mean_mm': float(np.mean(base_errors)) if base_errors else None,
               'tip_plane_error_p95_mm': float(np.percentile(base_errors, 95)) if base_errors else None,
               'tip_plane_error_max_mm': float(np.max(base_errors)) if base_errors else None,
               'cut_tip_base_offset_min_mm': float(np.min(cut_base_offsets)) if cut_base_offsets else None,
               'cut_tip_base_offset_p05_mm': float(np.percentile(cut_base_offsets, 5)) if cut_base_offsets else None,
               'cut_tip_base_offset_median_mm': float(np.median(cut_base_offsets)) if cut_base_offsets else None,
               'cut_tip_base_offset_p95_mm': float(np.percentile(cut_base_offsets, 95)) if cut_base_offsets else None,
               'cut_tip_base_offset_max_mm': float(np.max(cut_base_offsets)) if cut_base_offsets else None,
               'cut_tip_base_offset_std_mm': float(np.std(cut_base_offsets)) if cut_base_offsets else None,
               'target_style': target['template'],
               'total_removed_length_m': float(np.maximum(0, -delta).sum()),
               'mean_removed_length_per_cut_mm': float(-delta[changed].mean() * 1000) if len(changed) else 0.,
               'limits': {'root_displacement_mm': .001, 'length_increase_mm': .1, 'plane_distance_mm': 1},
               'fragment_policy': 'all curve IDs/start points retained; below-plane starts reported unreachable',
               'interpretation': 'coverage is over feasible crossings only; protected and unreachable counts remain explicit; static geometry, not physical haircut prediction'}
    save_json(run_dir / 'metrics.json', metrics)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ['inspect', 'apply', 'evaluate']:
        ap = sub.add_parser(name)
        ap.add_argument('--asset-config', required=True)
        if name == 'inspect':
            ap.add_argument('--out', help='optional JSON report path')
        elif name == 'apply':
            ap.add_argument('--plan', required=True)
            ap.add_argument('--out', required=True)
        else:
            ap.add_argument('--run', required=True)
            ap.add_argument('--target', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'inspect':
            result = inspect_asset(args.asset_config)
            if args.out:
                save_json(resolve_path(args.out), result)
        elif args.command == 'apply':
            result = apply_plan(args.asset_config, args.plan, args.out)
        else:
            result = evaluate_run(args.asset_config, args.run, args.target)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, KeyError, OSError) as exc:
        print(json.dumps({'error': type(exc).__name__, 'message': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
