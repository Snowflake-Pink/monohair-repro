"""Prepare a faithful animation of an already saved haircut, without cutting again.

Only NumPy and the local .hair / OBJ readers are required.  The original and
after files remain untouched.  Each displayed curve keeps its original point
topology; after its cut frame the removed points collapse onto the saved exact
after tip.  This renders the same retained polyline as the saved haircut.

Detached tails can use a deliberately simple outward / falling illustration.
It is a presentation animation, not a strand dynamics or collision simulation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

try:
    from .haircut_tool import read_hair, read_json, read_obj, resolve_path, sha256_file
except ImportError:
    from haircut_tool import read_hair, read_json, read_obj, resolve_path, sha256_file


PHI0 = -math.pi / 2
ENDPOINT_TOLERANCE_M = 1e-6


def _integer(value, name, minimum=0):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or value < minimum:
        raise ValueError(f'{name} must be an integer >= {minimum}')
    return int(value)


def validate_saved_haircut(source, source_off, after, after_off):
    """Reject growth, changed roots/prefixes, or tips off the original segment.

    Validation covers every source strand, including those not selected for the
    preview.  Empty and one-point strands must remain identical.  A nonempty
    source curve may never disappear.  Native float32 prefix points are exact;
    only endpoint-to-segment distance allows 1 micrometre roundoff tolerance.
    """
    if len(source_off) != len(after_off):
        raise ValueError('saved haircut must preserve original strand IDs')
    source_counts, after_counts = np.diff(source_off), np.diff(after_off)
    if np.any(after_counts > source_counts):
        raise ValueError('saved haircut contains point growth')
    if not np.array_equal(source_counts > 0, after_counts > 0):
        raise ValueError('saved haircut removes or adds a nonempty strand')
    changed = np.zeros(len(source_counts), dtype=bool)
    max_endpoint_error = 0.0
    for sid in range(len(source_counts)):
        a = source[source_off[sid]:source_off[sid + 1]]
        b = after[after_off[sid]:after_off[sid + 1]]
        if np.array_equal(a, b):
            continue
        if len(a) < 2 or not len(b):
            raise ValueError(f'strand {sid}: degenerate curve changed')
        if not np.array_equal(a[0], b[0]):
            raise ValueError(f'strand {sid}: root moved')
        if not np.array_equal(a[:len(b) - 1], b[:-1]):
            raise ValueError(f'strand {sid}: retained prefix changed')
        if len(b) == 1:
            # A cut exactly at an existing root has no retained segment.
            error = float(np.linalg.norm(b[0].astype(np.float64) - a[0]))
        else:
            start, end = a[len(b) - 2:len(b)].astype(np.float64)
            tip = b[-1].astype(np.float64)
            vector = end - start
            length2 = float(vector @ vector)
            t = float(np.clip((tip - start) @ vector / length2, 0, 1)) if length2 else 0.0
            error = float(np.linalg.norm(tip - (start + t * vector)))
        max_endpoint_error = max(max_endpoint_error, error)
        if error > ENDPOINT_TOLERANCE_M:
            raise ValueError(f'strand {sid}: saved tip is off its original segment ({error:g} m)')
        changed[sid] = True
    return changed, {'root_displacement_mm': 0.0, 'prefix_violations': 0,
                     'endpoint_violations': 0, 'max_endpoint_segment_error_mm': max_endpoint_error * 1000,
                     'validated_strands': len(source_counts), 'changed_strands': int(changed.sum())}


def _working_float32(raw, shift):
    # Match the established Blender viewer: float32 rotation and subtraction.
    result = np.column_stack((raw[:, 0], -raw[:, 2], raw[:, 1])).astype(np.float32)
    result -= shift.astype(np.float32)
    return result


def prepare_animation(asset_config, after_hair, out_path, n_strands=12000, seed=7,
                      fps=24, frames=288, sweep_start=49, sweep_end=216):
    """Save a self-contained NPZ for a 360-degree sequential haircut animation.

    NPZ fields use metres, Blender Z-up coordinates, and zero-based indices.
    ``ids`` maps displayed strand indices to the original asset; ``clip_owner``
    maps each detached curve to its displayed strand.  ``cut_frame`` is -1 for
    strands unchanged in the saved after file.  ``after_counts`` is retained
    vertex count; ``off`` always addresses the original fixed topology.
    """
    n_strands = _integer(n_strands, 'n_strands', 1)
    seed = _integer(seed, 'seed')
    fps = _integer(fps, 'fps', 1)
    frames = _integer(frames, 'frames', 3)
    sweep_start = _integer(sweep_start, 'sweep_start', 2)
    sweep_end = _integer(sweep_end, 'sweep_end', 3)
    if not sweep_start < sweep_end <= frames:
        raise ValueError('expected 2 <= sweep_start < sweep_end <= frames')
    output = resolve_path(out_path)
    if output.suffix.lower() != '.npz':
        raise ValueError('animation output must be an .npz file')
    if output.exists():
        raise FileExistsError(f'preserving existing animation data: {output}')
    config_path = resolve_path(asset_config)
    cfg = read_json(config_path)
    if cfg.get('input_units') != 'm' or cfg.get('input_coordinate_system') != 'monohair_y_up':
        raise ValueError('expected MonoHair Y-up coordinates in metres')
    if cfg.get('working_coordinate_system', 'blender_z_up_centered_v1') != 'blender_z_up_centered_v1':
        raise ValueError('unsupported working coordinate system')
    if cfg.get('point_order', 'root_to_tip') != 'root_to_tip':
        raise ValueError('animation requires root-to-tip strand point order')
    source_path, after_path = resolve_path(cfg['hair_path']), resolve_path(after_hair)
    bust_path = resolve_path(cfg['bust_path'])
    input_paths = {'asset_config': config_path, 'source_hair': source_path,
                   'after_hair': after_path, 'bust': bust_path}
    hashes = {key: sha256_file(path) for key, path in input_paths.items()}
    source, source_off = read_hair(source_path)
    after, after_off = read_hair(after_path)
    changed, verification = validate_saved_haircut(source, source_off, after, after_off)
    bust_raw, bust_faces = read_obj(bust_path)
    selected_region, partition = 'all', None
    region_labels_all = np.full(len(changed), -1, dtype=np.int8)
    region_mask_all = np.ones(len(changed), dtype=bool)
    execution_metadata = after_path.parent / 'run_meta.json'
    if execution_metadata.is_file():
        saved_meta = read_json(execution_metadata)
        selected_region = saved_meta.get('parameters', {}).get('region', 'all')
        if selected_region != 'all':
            try:
                from .haircut_tool import REGION_NAMES, load_asset, partition_asset
            except ImportError:
                from haircut_tool import REGION_NAMES, load_asset, partition_asset
            if selected_region not in REGION_NAMES:
                raise ValueError('saved haircut has an unsupported selected region')
            if (saved_meta.get('hair_sha256') != hashes['source_hair']
                    or saved_meta.get('after_sha256') != hashes['after_hair']):
                raise ValueError('regional run metadata does not match original/after hair')
            labels_path = after_path.parent / 'region_labels.npz'
            input_paths.update(regional_metadata=execution_metadata, region_labels=labels_path)
            hashes.update({k: sha256_file(input_paths[k]) for k in ('regional_metadata', 'region_labels')})
            with np.load(labels_path, allow_pickle=False) as labels_file:
                region_labels_all = labels_file['labels']
                region_mask_all = labels_file['selected_mask']
                original_ids = labels_file['original_id']
            if (region_labels_all.dtype != np.dtype('int8') or region_mask_all.dtype != np.dtype('bool')
                    or original_ids.dtype.kind not in 'iu'):
                raise ValueError('regional labels, mask and original IDs require their declared integer/boolean types')
            if (region_labels_all.shape != changed.shape or region_mask_all.shape != changed.shape
                    or not np.array_equal(original_ids, np.arange(len(changed)))):
                raise ValueError('regional labels must preserve all original strand IDs')
            partition = saved_meta['partition']
            if hashlib.sha256(region_labels_all.tobytes()).hexdigest() != partition['labels_sha256']:
                raise ValueError('regional label checksum differs from the fixed partition')
            if not np.array_equal(region_mask_all, region_labels_all == REGION_NAMES.index(selected_region)):
                raise ValueError('regional selection mask disagrees with labels')
            # The animation independently reconstructs the original partition;
            # the sidecar alone cannot authorize cutting a different region.
            asset = load_asset(config_path)
            expected_labels, expected_partition = partition_asset(asset)
            del asset
            if not np.array_equal(expected_labels, region_labels_all) or expected_partition != partition:
                raise ValueError('saved partition differs from the original asset')
            if np.any(changed & ~region_mask_all):
                raise ValueError('regional animation cannot change protected outside-region strands')
            verification['outside_region_changes'] = 0
    valid = np.flatnonzero(np.diff(source_off) >= 2)
    if not len(valid):
        raise ValueError('asset contains no displayable source strands')
    ids = np.sort(np.random.default_rng(seed).choice(valid, min(n_strands, len(valid)), replace=False))
    counts = np.diff(source_off)[ids].astype(np.int64)
    after_counts = np.diff(after_off)[ids].astype(np.int64)
    off = np.r_[0, np.cumsum(counts)].astype(np.int64)

    # Derive framing once from the original asset, never from the shorter hair.
    source_rotated = np.column_stack((source[:, 0], -source[:, 2], source[:, 1]))
    bust_rotated = np.column_stack((bust_raw[:, 0], -bust_raw[:, 2], bust_raw[:, 1]))
    shift = np.array([(source_rotated[:, 0].min() + source_rotated[:, 0].max()) / 2,
                      (source_rotated[:, 1].min() + source_rotated[:, 1].max()) / 2,
                      bust_rotated[:, 2].min()], dtype=np.float64)
    original_min = np.minimum(source_rotated.min(0) - shift, bust_rotated.min(0) - shift)
    original_max = np.maximum(source_rotated.max(0) - shift, bust_rotated.max(0) - shift)
    del source_rotated, bust_rotated

    pos = np.empty((int(off[-1]), 3), dtype=np.float32)
    final = np.empty_like(pos)
    cut_mask = changed[ids]
    region_labels, region_mask = region_labels_all[ids], region_mask_all[ids]
    anchors = np.zeros((len(ids), 2), dtype=np.float64)
    cut_points = np.empty((len(ids), 3), dtype=np.float32)
    clip_parts, clip_owners = [], []
    for owner, sid in enumerate(ids):
        source_curve = _working_float32(source[source_off[sid]:source_off[sid + 1]], shift)
        after_curve = _working_float32(after[after_off[sid]:after_off[sid + 1]], shift)
        start, end = off[owner:owner + 2]
        pos[start:end] = source_curve
        final[start:end] = source_curve
        cut_points[owner] = after_curve[-1]
        if partition is not None:
            native = source[source_off[sid]:source_off[sid + 1]].astype(np.float64)
            q = np.column_stack((native[:, 0], -native[:, 2], native[:, 1])) - np.asarray(saved_meta['working_shift_m'])
            d = q[:, 2] - partition['reference_z_m']
            hits = np.flatnonzero((d[:-1] >= 0) & (d[1:] < 0))
            if len(hits):
                j = int(hits[0])
                anchors[owner] = q[j, :2] + d[j] / (d[j] - d[j + 1]) * (q[j + 1, :2] - q[j, :2])
            else:
                anchors[owner] = q[int(np.argmin(np.abs(d))), :2]
        if cut_mask[owner]:
            retained = int(after_counts[owner])
            final[start:start + retained] = after_curve
            final[start + retained - 1:end] = after_curve[-1]
            tail = np.concatenate((after_curve[-1:], source_curve[retained - 1:]))
            clip_parts.append(tail)
            clip_owners.append(owner)
    sweep_center = np.asarray(partition['center_xy_m'] if partition else [0., 0.])
    sweep_start_phi = (partition['region_names'].index(selected_region) * math.pi / 2 + math.pi / 4
                       if partition else PHI0)
    sweep_span = math.pi / 2 if partition else 2 * math.pi
    if partition:
        angles = np.arctan2(anchors[:, 1] - sweep_center[1], anchors[:, 0] - sweep_center[0])
        sweep_u = np.mod(sweep_start_phi - angles, 2 * math.pi) / sweep_span
    else:
        # Keep the original float32 angular calculation and ceil timing exactly.
        angles = np.arctan2(cut_points[:, 1], cut_points[:, 0])
        sweep_u = np.mod(PHI0 - angles, 2 * math.pi) / (2 * math.pi)
    if partition and np.any(sweep_u[cut_mask] > 1 + 1e-10):
        raise ValueError('a regional cutting anchor lies outside its fixed angular sector')
    if partition:
        sweep_u = np.where(region_mask, np.clip(sweep_u, 0, 1), 0.)
    cut_frame = np.full(len(ids), -1, dtype=np.int32)
    cut_frame[cut_mask] = sweep_start + np.ceil(sweep_u[cut_mask] * (sweep_end - sweep_start)).astype(np.int32)
    clip_owner = np.asarray(clip_owners, dtype=np.int64)
    clip_counts = np.asarray([len(part) for part in clip_parts], dtype=np.int64)
    clip_off = np.r_[0, np.cumsum(clip_counts)].astype(np.int64)
    clip_pos = np.concatenate(clip_parts) if clip_parts else np.empty((0, 3), dtype=np.float32)
    clip_centers = (np.asarray([part.mean(axis=0) for part in clip_parts], dtype=np.float32)
                    if clip_parts else np.empty((0, 3), dtype=np.float32))
    meta = {
        'schema_version': '1.0', 'asset_id': cfg['asset_id'], 'model_calls': 0,
        'input_paths': {key: str(path) for key, path in input_paths.items()}, 'sha256': hashes,
        'source_strands': len(source_off) - 1, 'source_points': len(source), 'after_points': len(after),
        'displayed_strands': len(ids), 'displayed_points': len(pos),
        'displayed_cut_strands': int(cut_mask.sum()), 'displayed_clipping_points': len(clip_pos),
        'sampling_seed': seed, 'sampling_policy': 'sorted random sample of original curves with >=2 points; no resampling',
        'fps': fps, 'frames': frames, 'sweep_start': sweep_start, 'sweep_end': sweep_end,
        'phi0': PHI0, 'sweep_direction': 'decreasing angle, one full turn',
        'selected_region': selected_region, 'partition': partition,
        'sweep_phi_start': sweep_start_phi, 'sweep_angle_span': sweep_span,
        'sweep_center_xy_m': sweep_center.tolist(),
        'timeline': {'before': [1, sweep_start - 1], 'cutting': [sweep_start, sweep_end],
                     'after': [sweep_end + 1, frames]},
        'coordinate_transform': '(x,y,z) -> (x,-z,y) - shift; float32 hair positions', 'units': 'm',
        'original_bounds_m': [original_min.tolist(), original_max.tolist()],
        'verification': verification, 'method': 'animate the exact saved haircut; no new cut operation',
        'clipping_motion': 'illustrative downward acceleration and radial drift, no collision or physical solve',
        'gravity_m_s2': 1.6, 'radial_speed_m_s': 0.12, 'floor_z_m': -0.045,
        'displayed_after_equivalence': 'same retained polyline as saved after file; trailing duplicate points collapse at saved tip',
    }
    if partition:
        meta['sweep_direction'] = 'decreasing angle, selected fixed region only'
        meta['displayed_selected_strands'] = int(region_mask.sum())
    # Protect provenance against inputs being replaced while preparation runs.
    for key, path in input_paths.items():
        if sha256_file(path) != hashes[key]:
            raise ValueError(f'input changed during animation preparation: {key}')
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output, pos=pos, off=off, counts=counts,
                        after_pos_for_fixed_topology=final, after_counts=after_counts,
                        ids=ids, cut_mask=cut_mask, cut_frame=cut_frame, cut_points=cut_points,
                        region_labels=region_labels, region_mask=region_mask, sweep_u=sweep_u.astype(np.float32),
                        clip_pos=clip_pos, clip_off=clip_off, clip_counts=clip_counts,
                        clip_owner=clip_owner, clip_cut_frame=cut_frame[clip_owner],
                        clip_centers=clip_centers, bust_v=_working_float32(bust_raw, shift),
                        bust_f=bust_faces.astype(np.int32), shift=shift,
                        meta=np.asarray(json.dumps(meta, ensure_ascii=False, sort_keys=True, allow_nan=False)))
    return {**meta, 'npz_path': str(output), 'npz_sha256': sha256_file(output),
            'file_bytes': output.stat().st_size}


def frame_state(data, frame, gravity=None, radial_speed=None, floor_z=None):
    """Return current hair/tails and a per-tail visibility mask for one frame.

    ``data`` is an open ``np.load(..., allow_pickle=False)`` or equivalent dict.
    The optional falling motion is illustrative.  At the instant of cutting a
    detached tail starts exactly at its original position, with zero jump.
    """
    meta = json.loads(str(data['meta']))
    gravity = meta['gravity_m_s2'] if gravity is None else gravity
    radial_speed = meta['radial_speed_m_s'] if radial_speed is None else radial_speed
    floor_z = meta['floor_z_m'] if floor_z is None else floor_z
    frame = _integer(frame, 'frame', 1)
    if frame > meta['frames']:
        raise ValueError('frame exceeds animation duration')
    if not all(math.isfinite(float(v)) and v >= 0 for v in (gravity, radial_speed)):
        raise ValueError('gravity and radial_speed must be finite and nonnegative')
    if not math.isfinite(float(floor_z)):
        raise ValueError('floor_z must be finite')
    hair = data['pos'].copy()
    active = data['cut_mask'] & (frame >= data['cut_frame'])
    active_points = np.repeat(active, data['counts'])
    hair[active_points] = data['after_pos_for_fixed_topology'][active_points]
    visible = frame >= data['clip_cut_frame']
    age = np.maximum(0, frame - data['clip_cut_frame']) / meta['fps']
    directions = data['clip_centers'].astype(np.float64)
    directions[:, 2] = 0
    radii = np.linalg.norm(directions, axis=1, keepdims=True)
    directions /= np.maximum(radii, 1e-12)
    translation = directions * (radial_speed * age[:, None])
    translation[:, 2] -= 0.5 * gravity * age ** 2
    tails = data['clip_pos'] + np.repeat(translation, data['clip_counts'], axis=0).astype(np.float32)
    tails[:, 2] = np.maximum(tails[:, 2], floor_z + .002)
    return {'pos': hair, 'clip_pos': tails, 'clip_visible': visible, 'cut_mask': active}


evaluate_frame = frame_state


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asset-config', default='assets/big_wavy1/asset.json')
    parser.add_argument('--after', default='runs/simulated_agent_001/candidates/c02/after.hair')
    parser.add_argument('--out', required=True)
    parser.add_argument('--strands', type=int, default=12000)
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--fps', type=int, default=24)
    parser.add_argument('--frames', type=int, default=288)
    parser.add_argument('--sweep-start', type=int, default=49)
    parser.add_argument('--sweep-end', type=int, default=216)
    args = parser.parse_args()
    result = prepare_animation(args.asset_config, args.after, args.out, args.strands,
                               args.seed, args.fps, args.frames, args.sweep_start, args.sweep_end)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
