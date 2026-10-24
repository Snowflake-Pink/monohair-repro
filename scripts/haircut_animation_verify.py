"""Independently reopen a native haircut .blend and inspect evaluated geometry.

Run in a separate Blender background process with --disable-autoexec.  This
script reads the saved scene and the preparation NPZ, and writes one new JSON
report.  It never saves or modifies the existing .blend or source .hair files.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import traceback

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from haircut_animation_data import frame_state
from haircut_tool import resolve_path, sha256_file


EXPECTED_AFTER_SHA256 = 'eafc7edf03504aa00fdbc419bd1f4cd206a83a5e8f673a1654e9ce9eac598a5a'


def _find_object(prefix):
    found = [obj for obj in bpy.data.objects if obj.name.startswith(prefix)]
    if len(found) != 1:
        raise ValueError(f'expected one {prefix!r} object, found {len(found)}')
    return found[0]


def _positions(curves):
    positions = np.empty((len(curves.position_data), 3), dtype=np.float32)
    curves.position_data.foreach_get('vector', positions.ravel())
    return positions


def _curve_counts(curves):
    """Read evaluated counts rather than inferring them from the input NPZ."""
    if not len(curves.curves):
        return np.empty(0, dtype=np.int64)
    if hasattr(curves, 'curve_offset_data'):
        offset_data = curves.curve_offset_data
        offsets = np.empty(len(offset_data), dtype=np.int32)
        offset_data.foreach_get('value', offsets)
        return np.diff(offsets).astype(np.int64)
    counts = []
    for curve in curves.curves:
        if hasattr(curve, 'points_length'):
            counts.append(curve.points_length)
        elif hasattr(curve, 'points'):
            counts.append(len(curve.points))
        else:
            raise ValueError(f'cannot read evaluated curve counts: {dir(curve)}')
    return np.asarray(counts, dtype=np.int64)


def _float_attr(curves, name):
    attribute = curves.attributes.get(name)
    if attribute is None:
        raise ValueError(f'evaluated curves lack {name!r}')
    values = np.empty(len(attribute.data), dtype=np.float32)
    attribute.data.foreach_get('value', values)
    return values


def _int_attr(curves, name):
    attribute = curves.attributes.get(name)
    if attribute is None:
        raise ValueError(f'evaluated curves lack {name!r}')
    if attribute.domain != 'CURVE' or attribute.data_type != 'INT':
        raise ValueError(f'{name!r} must be an integer attribute on the curve domain')
    values = np.empty(len(attribute.data), dtype=np.int32)
    attribute.data.foreach_get('value', values)
    return values


def _bool_attr(curves, name):
    attribute = curves.attributes.get(name)
    if attribute is None or attribute.domain != 'CURVE' or attribute.data_type != 'BOOLEAN':
        raise ValueError(f'{name!r} must be a boolean attribute on the curve domain')
    values = np.empty(len(attribute.data), dtype=np.bool_)
    attribute.data.foreach_get('value', values)
    return values


def _regional_groups(objects, data):
    """Map two display objects back to the original sampled curve order."""
    ids, counts, off = data['ids'], data['counts'], data['off']
    if len(objects) != 2 or len(np.unique(ids)) != len(ids):
        raise ValueError('regional display must have two hair objects and unique sampled source IDs')
    lookup = {int(sid): index for index, sid in enumerate(ids)}
    seen, groups = set(), []
    for obj in objects:
        local_ids = _int_attr(obj.data, 'original_strand_id')
        if any(int(sid) not in lookup or int(sid) in seen for sid in local_ids):
            raise ValueError('regional hair groups contain missing, duplicate or foreign source IDs')
        if len(np.unique(local_ids)) != len(local_ids):
            raise ValueError('regional hair group contains duplicate source IDs')
        seen.update(int(sid) for sid in local_ids)
        order = np.asarray([lookup[int(sid)] for sid in local_ids], dtype=np.int64)
        local_counts = _curve_counts(obj.data)
        if not np.array_equal(local_counts, counts[order]):
            raise ValueError('regional hair group native counts differ from original source curves')
        mask = _bool_attr(obj.data, 'region_mask')
        if not len(mask) or not np.all(mask == mask[0]):
            raise ValueError('each regional display group must contain only selected or only retained curves')
        point_order = np.concatenate([np.arange(off[i], off[i + 1], dtype=np.int64) for i in order])
        groups.append({'object': obj, 'ids': local_ids, 'order': order, 'point_order': point_order,
                       'counts': local_counts, 'selected': bool(mask[0])})
    if seen != set(lookup) or {group['selected'] for group in groups} != {True, False}:
        raise ValueError('regional hair groups must cover every sampled source curve exactly once')
    return groups


def _regional_geometry(groups, depsgraph, total_points, total_curves):
    positions = np.empty((total_points, 3), dtype=np.float32)
    radii = np.empty(total_points, dtype=np.float32)
    counts = np.empty(total_curves, dtype=np.int64)
    evaluated = []
    for group in groups:
        curves = group['object'].evaluated_get(depsgraph).data
        local_counts = _curve_counts(curves)
        if (not np.array_equal(local_counts, group['counts'])
                or not np.array_equal(_int_attr(curves, 'original_strand_id'), group['ids'])):
            raise ValueError('evaluated regional group changed the native curve order or point counts')
        positions[group['point_order']] = _positions(curves)
        radii[group['point_order']] = _float_attr(curves, 'radius')
        counts[group['order']] = local_counts
        evaluated.append(curves)
    return positions, radii, counts, evaluated


def _regional_materials(groups, evaluated, highlight):
    """Workbench renders one material per native Hair Curves object."""
    result = []
    for group, curves in zip(groups, evaluated):
        expected = ((.65, .235, .045, 1.) if group['selected'] else (.035, .31, .34, 1.))
        if not highlight:
            expected = (.105, .045, .022, 1.)
        actual = list(curves.materials[0].diffuse_color) if len(curves.materials) == 1 else None
        passed = bool(actual is not None and np.max(np.abs(np.asarray(actual) - expected)) <= 1e-6)
        result.append({'object': group['object'].name, 'selected': group['selected'],
                       'material_slots': len(curves.materials), 'actual_rgba': actual,
                       'expected_rgba': list(expected), 'passed': passed})
    return result


def _position_comparison(actual, expected, tolerance):
    same_shape = actual.shape == expected.shape
    max_error = float(np.max(np.abs(actual - expected))) if same_shape and actual.size else 0.0
    return {'actual_points': len(actual), 'expected_points': len(expected),
            'same_shape': same_shape, 'max_coordinate_error_m': max_error if same_shape else None,
            'passed': bool(same_shape and max_error <= tolerance)}


def _external_dependencies():
    """Find playback/display dependencies; provenance text paths are not loads."""
    deps = []
    for library in bpy.data.libraries:
        deps.append({'type': 'linked_library', 'name': library.name, 'path': library.filepath})
    for font in bpy.data.fonts:
        path = font.filepath
        if path and not path.startswith('<builtin>') and not getattr(font, 'packed_file', None):
            deps.append({'type': 'font', 'name': font.name, 'path': path})
    for image in bpy.data.images:
        if image.source in {'FILE', 'SEQUENCE', 'MOVIE', 'TILED'} and image.filepath and not image.packed_file:
            deps.append({'type': 'image', 'name': image.name, 'path': image.filepath})
    for cache in bpy.data.cache_files:
        if cache.filepath:
            deps.append({'type': 'cache', 'name': cache.name, 'path': cache.filepath})
    for obj in bpy.data.objects:
        if obj.instance_type == 'COLLECTION' and obj.instance_collection and obj.instance_collection.library:
            deps.append({'type': 'linked_collection', 'name': obj.name})
        for modifier in obj.modifiers:
            if modifier.type in {'MESH_CACHE', 'MESH_SEQUENCE_CACHE'}:
                deps.append({'type': modifier.type, 'name': obj.name + '/' + modifier.name})
    return deps


def verify_animation(blend_path, data_path, report_path, frames=(1, 80, 155, 216, 288), tolerance=1e-6,
                     expected_after_sha256=None):
    blend_path, data_path, report_path = [resolve_path(p) for p in (blend_path, data_path, report_path)]
    if report_path.exists():
        raise FileExistsError(f'preserving existing verification report: {report_path}')
    if report_path.suffix.lower() != '.json':
        raise ValueError('verification output must be a new .json file')
    expected_after_sha256 = EXPECTED_AFTER_SHA256 if expected_after_sha256 is None else expected_after_sha256
    if (not isinstance(expected_after_sha256, str) or len(expected_after_sha256) != 64
            or any(char not in '0123456789abcdef' for char in expected_after_sha256)):
        raise ValueError('expected_after_sha256 must be a lowercase SHA-256 hexadecimal string')
    before_blend_hash, before_data_hash = sha256_file(blend_path), sha256_file(data_path)
    report = {'schema_version': '1.0', 'status': 'running', 'model_calls': 0,
              'blend': str(blend_path), 'animation_data': str(data_path),
              'blend_sha256': before_blend_hash, 'data_sha256': before_data_hash,
              'blender_version': bpy.app.version_string, 'coordinate_tolerance_m': tolerance,
              'saved_scene_modified': False, 'checks': {}, 'frames': []}
    try:
        # Independent reopen: no production build/render helper is imported.
        bpy.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)
        scene = bpy.context.scene
        with np.load(data_path, allow_pickle=False) as data:
            meta = json.loads(str(data['meta']))
            saved_meta = json.loads(scene['animation_source_information'])
            source_path = Path(meta['input_paths']['after_hair'])
            actual_after_hash = sha256_file(source_path)
            report['checks']['exact_selected_after'] = {
                'passed': bool(actual_after_hash == meta['sha256']['after_hair']
                               == saved_meta['sha256']['after_hair'] == expected_after_sha256),
                'actual_sha256': actual_after_hash, 'expected_sha256': expected_after_sha256}
            report['checks']['timeline'] = {
                'passed': bool(scene.frame_start == 1 and scene.frame_end == meta['frames']
                               and scene.render.fps == meta['fps']),
                'frame_start': scene.frame_start, 'frame_end': scene.frame_end,
                'fps': scene.render.fps}
            handlers = {name: [getattr(fn, '__name__', repr(fn)) for fn in getattr(bpy.app.handlers, name)]
                        for name in ('frame_change_pre', 'frame_change_post')}
            report['checks']['no_frame_handlers'] = {'passed': not any(handlers.values()), 'handlers': handlers}
            dependencies = _external_dependencies()
            report['checks']['self_contained_scene'] = {'passed': not dependencies,
                                                        'external_dependencies': dependencies}
            selected_region = meta.get('selected_region', 'all')
            regional = selected_region != 'all'
            hairs = [obj for obj in bpy.data.objects if obj.name.startswith('Hair - progressively')]
            hair = hairs[0] if regional else _find_object('Hair - progressively')
            clips = _find_object('Detached tails')
            report['checks']['native_geometry_nodes'] = {
                'passed': all(any(mod.type == 'NODES' and mod.node_group and mod.node_group.library is None
                                  for mod in obj.modifiers) for obj in (*hairs, clips)),
                'hair': [obj.name for obj in hairs] if regional else hair.name, 'clippings': clips.name}
            counts, off = data['counts'], data['off']
            owner = np.repeat(np.arange(len(counts)), counts)
            local_index = np.arange(len(owner)) - off[owner]
            expected_after_radius = np.where(local_index < data['after_counts'][owner], 45e-6, 0).astype(np.float32)
            regional_summary = None
            if regional:
                if 'region_mask' not in data or 'region_labels' not in data:
                    raise ValueError('regional animation data must include region_mask and region_labels')
                region_mask = data['region_mask']
                labels = data['region_labels']
                if region_mask.dtype != np.bool_ or region_mask.shape != (len(counts),):
                    raise ValueError('region_mask must contain one boolean for each displayed curve')
                if labels.dtype.kind not in 'iu' or labels.shape != (len(counts),):
                    raise ValueError('region_labels must contain one integer for each displayed curve')
                region_names = meta.get('partition', {}).get('region_names')
                if (not isinstance(region_names, list) or selected_region not in region_names
                        or len(region_names) != len(set(region_names))):
                    raise ValueError('partition.region_names must unambiguously identify the selected region')
                expected_mask = labels == region_names.index(selected_region)
                metadata_keys = ('selected_region', 'partition', 'sweep_phi_start',
                                 'sweep_angle_span', 'sweep_center_xy_m')
                metadata_mismatches = [key for key in metadata_keys
                                       if key not in meta or saved_meta.get(key) != meta[key]]
                report['checks']['regional_saved_metadata'] = {
                    'passed': not metadata_mismatches, 'selected_region': selected_region,
                    'mismatched_fields': metadata_mismatches}
                groups = _regional_groups(hairs, data)
                scene_labels = np.empty(len(counts), dtype=np.int32)
                scene_mask = np.empty(len(counts), dtype=np.bool_)
                native_radii = np.empty(int(off[-1]), dtype=np.float32)
                native_positions = np.empty((int(off[-1]), 3), dtype=np.float32)
                for group in groups:
                    curves = group['object'].data
                    scene_labels[group['order']] = _int_attr(curves, 'region_labels')
                    scene_mask[group['order']] = _bool_attr(curves, 'region_mask')
                    native_radii[group['point_order']] = _float_attr(curves, 'radius')
                    native_positions[group['point_order']] = _positions(curves)
                report['checks']['regional_group_ids'] = {
                    'passed': True, 'source_ids_unique_complete': True,
                    'groups': [{'object': group['object'].name, 'selected': group['selected'],
                                'curves': len(group['order']), 'points': len(group['point_order'])}
                               for group in groups]}
                report['checks']['regional_native_positions'] = _position_comparison(
                    native_positions, data['pos'], tolerance)
                report['checks']['regional_saved_labels'] = {
                    'passed': bool(np.array_equal(scene_labels, labels)
                                   and np.array_equal(scene_mask, region_mask)
                                   and np.array_equal(region_mask, expected_mask)),
                    'labels_match_scene': bool(np.array_equal(scene_labels, labels)),
                    'mask_matches_scene': bool(np.array_equal(scene_mask, region_mask)),
                    'mask_matches_label_encoding': bool(np.array_equal(region_mask, expected_mask)),
                    'displayed_curves': len(labels)}
                outside_changed = int(np.count_nonzero(data['cut_mask'] & ~region_mask))
                outside_points = np.repeat(~region_mask, counts)
                source_positions = data['pos'][outside_points]
                final_positions = data['after_pos_for_fixed_topology'][outside_points]
                original_outside_radius = native_radii[outside_points]
                report['checks']['regional_selection'] = {
                    'passed': bool(outside_changed == 0 and np.array_equal(source_positions, final_positions)),
                    'selected_displayed_strands': int(region_mask.sum()),
                    'outside_displayed_strands': int((~region_mask).sum()),
                    'outside_cut_strands': outside_changed,
                    'outside_final_points_identical': bool(np.array_equal(source_positions, final_positions))}
                regional_summary = {
                    'passed': True, 'checked_frames': 0, 'frame_range': [1, int(meta['frames'])],
                    'max_outside_coordinate_error_m': 0.0, 'max_outside_radius_error_m': 0.0,
                    'outside_position_failed_frames': [], 'outside_radius_failed_frames': [],
                    'material_failed_frames': [], 'highlight_frame_range': [25, int(meta['sweep_end'])],
                    'material_method': 'one material per native display group; scene-frame diffuse RGBA'}
                report['checks']['regional_every_frame'] = regional_summary
            detailed_frames = set(int(frame) for frame in frames)
            if any(frame < 1 or frame > meta['frames'] for frame in detailed_frames):
                raise ValueError('verification frames must lie inside the animation timeline')
            checked_frames = range(1, int(meta['frames']) + 1) if regional else sorted(detailed_frames)
            for frame in checked_frames:
                scene.frame_set(int(frame))
                bpy.context.view_layer.update()
                depsgraph = bpy.context.evaluated_depsgraph_get()
                evaluated_clips = clips.evaluated_get(depsgraph).data
                if regional:
                    actual_hair, actual_radius, actual_counts, evaluated_groups = _regional_geometry(
                        groups, depsgraph, int(off[-1]), len(counts))
                    outside_comparison = _position_comparison(actual_hair[outside_points], source_positions, tolerance)
                    outside_radius = actual_radius[outside_points]
                    outside_radius_error = (float(np.max(np.abs(outside_radius - original_outside_radius)))
                                            if len(outside_radius) else 0.0)
                    material_checks = _regional_materials(groups, evaluated_groups,
                                                          25 <= frame <= meta['sweep_end'])
                    material_ok = all(check['passed'] for check in material_checks)
                    regional_summary['checked_frames'] += 1
                    regional_summary['max_outside_coordinate_error_m'] = max(
                        regional_summary['max_outside_coordinate_error_m'],
                        outside_comparison['max_coordinate_error_m'] or 0.0)
                    regional_summary['max_outside_radius_error_m'] = max(
                        regional_summary['max_outside_radius_error_m'], outside_radius_error)
                    if not outside_comparison['passed']:
                        regional_summary['outside_position_failed_frames'].append(int(frame))
                    if outside_radius_error > 1e-10:
                        regional_summary['outside_radius_failed_frames'].append(int(frame))
                    if not material_ok:
                        regional_summary['material_failed_frames'].append(int(frame))
                    regional_summary['passed'] = not any(regional_summary[key] for key in (
                        'outside_position_failed_frames', 'outside_radius_failed_frames', 'material_failed_frames'))
                    if frame not in detailed_frames:
                        if frame % 24 == 0 or frame == meta['frames']:
                            print(f'REGIONAL_VERIFY_TIMELINE {frame}/{meta["frames"]} '
                                  f'passed={regional_summary["passed"]}', flush=True)
                        continue
                else:
                    evaluated_hair = hair.evaluated_get(depsgraph).data
                    actual_hair = _positions(evaluated_hair)
                    actual_radius = _float_attr(evaluated_hair, 'radius')
                    actual_counts = _curve_counts(evaluated_hair)
                expected = frame_state(data, int(frame))
                actual_clips = _positions(evaluated_clips)
                visible = expected['clip_visible']
                visible_points = np.repeat(visible, data['clip_counts'])
                clip_counts = _curve_counts(evaluated_clips)
                expected_clip_counts = data['clip_counts'][visible]
                active_points = np.repeat(expected['cut_mask'], counts)
                expected_radius = np.full(len(actual_hair), 45e-6, dtype=np.float32)
                expected_radius[active_points] = expected_after_radius[active_points]
                radius_error = (float(np.max(np.abs(actual_radius - expected_radius)))
                                if actual_radius.shape == expected_radius.shape else None)
                item = {'frame': int(frame), 'cut_strands': int(expected['cut_mask'].sum()),
                        'hair_positions': _position_comparison(actual_hair, expected['pos'], tolerance),
                        'hair_counts': {'passed': bool(np.array_equal(actual_counts, counts)),
                                        'actual_curves': len(actual_counts), 'expected_curves': len(counts)},
                        'hair_radii': {'passed': radius_error is not None and radius_error <= 1e-10,
                                       'max_radius_error_m': radius_error,
                                       'retained_radius_m': 45e-6, 'removed_tail_radius_m': 0.0},
                        'clipping_counts': {'passed': bool(np.array_equal(clip_counts, expected_clip_counts)),
                                            'actual_curves': len(clip_counts),
                                            'expected_curves': int(visible.sum())},
                        'clipping_positions': _position_comparison(actual_clips, expected['clip_pos'][visible_points], tolerance)}
                if regional:
                    item['regional_materials'] = {'passed': material_ok, 'groups': material_checks}
                item['passed'] = all(value['passed'] for value in item.values() if isinstance(value, dict) and 'passed' in value)
                report['frames'].append(item)
                print(f'ANIMATION_VERIFY_FRAME {frame} passed={item["passed"]}', flush=True)
            report['checks']['source_hair_unchanged'] = {
                'passed': bool(sha256_file(meta['input_paths']['source_hair']) == meta['sha256']['source_hair'])}
        report['checks']['saved_blend_unchanged'] = {'passed': sha256_file(blend_path) == before_blend_hash}
        report['checks']['npz_unchanged'] = {'passed': sha256_file(data_path) == before_data_hash}
        all_checks = all(check['passed'] for check in report['checks'].values())
        report['status'] = 'passed' if all_checks and all(f['passed'] for f in report['frames']) else 'failed'
    except Exception as exc:
        report['status'], report['error'] = 'failed', f'{type(exc).__name__}: {exc}'
        report['traceback'] = traceback.format_exc()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), flush=True)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--blend', default='runs/haircut_animation_001/haircut_process.blend')
    ap.add_argument('--data', default='runs/haircut_animation_001/animation_data.npz')
    ap.add_argument('--out', required=True)
    ap.add_argument('--frames', default='1,80,155,216,288')
    ap.add_argument('--expected-after', help='selected .hair whose SHA-256 must match the saved scene and NPZ')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    expected_hash = sha256_file(resolve_path(args.expected_after)) if args.expected_after else None
    result = verify_animation(args.blend, args.data, args.out, tuple(int(f) for f in args.frames.split(',')),
                              expected_after_sha256=expected_hash)
    if result['status'] != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
