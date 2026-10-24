"""Build native Blender scenes of the original or an existing cut MonoHair asset.

Run with Blender, not the system Python. No add-on is needed to open the saved
.blend files. Preview sampling selects matching strand IDs; this converter
never cuts or resamples points. Full mode contains every input strand.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from haircut_tool import read_hair, read_obj, resolve_path, sha256_file, save_json


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.0)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (*color, 1)
    bsdf.inputs['Roughness'].default_value = .48
    return mat


def original_selection(points, offsets, ids):
    counts = np.diff(offsets)[ids]
    if len(ids) == len(offsets) - 1 and np.array_equal(ids, np.arange(len(ids))):
        return points, counts
    indices = np.concatenate([np.arange(offsets[i], offsets[i + 1]) for i in ids])
    return points[indices], counts


def build_scene(points, counts, ids, bust_v, bust_f, center, span, filepath, source_info, mode):
    # This script runs in a separate background process, never in the user's open scene.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = 'METRIC'
    sc.unit_settings.scale_length = 1
    sc.world = bpy.data.worlds.new('Neutral studio')
    sc.world.color = (.10, .10, .10)

    mesh = bpy.data.meshes.new('Bust_Mesh')
    mesh.from_pydata(bust_v.tolist(), [], bust_f.tolist())
    mesh.update()
    mesh.polygons.foreach_set('use_smooth', np.ones(len(mesh.polygons), dtype=bool))
    mesh.materials.append(material('Bust - display clay', (.54, .50, .43)))
    bust = bpy.data.objects.new('Bust', mesh)
    sc.collection.objects.link(bust)

    uncut = source_info.get('state', 'original') == 'original'
    state_name = 'Original' if uncut else 'After'
    curves = bpy.data.hair_curves.new(f'{state_name}_MonoHair_Curves')
    curves.add_curves(counts.tolist())
    curves.position_data.foreach_set('vector', points.astype(np.float32, copy=False).ravel())
    if hasattr(curves, 'set_types'):
        curves.set_types(type='POLY')
    else:
        kinds = curves.attributes.get('curve_type') or curves.attributes.new('curve_type', 'INT', 'CURVE')
        kinds.data.foreach_set('value', np.ones(len(counts), dtype=np.int32))
    radius = curves.attributes.get('radius') or curves.attributes.new('radius', 'FLOAT', 'POINT')
    # The source .hair contains no measured radii or colour. These are display choices.
    radius.data.foreach_set('value', np.full(len(points), 45e-6, dtype=np.float32))
    original_id = curves.attributes.new('original_strand_id', 'INT', 'CURVE')
    original_id.data.foreach_set('value', ids.astype(np.int32, copy=False))
    curves.materials.append(material('Hair - illustrative brown', (.105, .045, .022)))
    hair = bpy.data.objects.new(f'Hair_{state_name}', curves)
    sc.collection.objects.link(hair)
    hair['source_file'] = source_info['hair_path']
    hair['source_sha256'] = source_info['hair_sha256']
    hair['uncut'] = uncut
    hair['sampling'] = 'all input strands' if mode == 'full' else 'matching strand subset; no additional cutting or resampling'
    hair['original_strand_count'] = source_info['original_strands']
    hair['displayed_strand_count'] = len(counts)
    hair['display_radius_m'] = 45e-6

    camera_data = bpy.data.cameras.new('Camera')
    camera = bpy.data.objects.new('Camera', camera_data)
    sc.collection.objects.link(camera)
    camera.location = center + np.array([0., -span * 2.5, span * .08])
    camera.rotation_euler = (Vector(center) - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = span
    camera.data.clip_start = .001
    sc.camera = camera
    camera.hide_set(True)

    # Lights also make Material Preview / switching to Eevee useful for exploration.
    for name, relative, energy, size in [
        ('Key', (-.5, -.7, .9), 220., .55),
        ('Fill', (.6, -.4, .5), 110., .65),
        ('Rim', (.2, .5, .8), 180., .4),
    ]:
        data = bpy.data.lights.new(name, 'AREA')
        data.energy, data.shape, data.size = energy, 'DISK', size
        light = bpy.data.objects.new(name, data)
        sc.collection.objects.link(light)
        light.location = Vector(center) + Vector(relative)
        light.rotation_euler = (Vector(center) - light.location).to_track_quat('-Z', 'Y').to_euler()
        light.hide_set(True)

    sc.render.engine = 'BLENDER_WORKBENCH'
    sc.render.resolution_x, sc.render.resolution_y = 900, 1000
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = 'PNG'
    sc.render.filepath = str(filepath.with_suffix('.png'))
    shading = sc.display.shading
    shading.light = 'STUDIO'
    shading.color_type = 'MATERIAL'
    shading.background_type = 'WORLD'
    shading.show_shadows = True
    shading.show_cavity = True
    sc.display.render_aa = '16'
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                space = area.spaces.active
                space.clip_start, space.clip_end = .001, 100
                space.shading.type = 'SOLID'
                space.shading.color_type = 'MATERIAL'
                space.shading.light = 'STUDIO'
                space.overlay.show_floor = False
                space.overlay.show_axis_x = space.overlay.show_axis_y = False
                space.overlay.show_outline_selected = False
                space.region_3d.view_location = Vector(center)
                space.region_3d.view_rotation = camera.rotation_euler.to_quaternion()
                space.region_3d.view_distance = span * 1.5
                space.region_3d.view_perspective = 'PERSP'
    bpy.context.view_layer.objects.active = hair
    hair.select_set(True)
    sc['source_information'] = json.dumps(source_info, ensure_ascii=False)
    sc['scene_mode'] = mode
    sc['displayed_strands'] = len(counts)
    sc['displayed_points'] = len(points)
    sc['uncut'] = uncut
    text = bpy.data.texts.new('READ_ME')
    text.write(
        ('UNCUT' if uncut else 'AFTER HAIRCUT') + ' MonoHair asset - ' + mode + '\n'
        + f'{len(counts):,} input strands, {len(points):,} input points.\n'
        + 'Preview selects matching strand IDs only. This converter performs no additional cutting or resampling.\n'
        + 'Coordinates: (x,y,z) -> (x,-z,y) minus a fixed shift. Units: metres.\n'
        + 'Brown hair and clay bust are illustrative materials, not recovered appearance.\n'
        + 'Display radius is illustrative: 45 micrometres.\n'
        + f'Objects: Hair_{state_name} and Bust. Middle mouse: orbit; wheel: zoom; Shift+middle mouse: pan.\n'
        + 'Full source details are stored in the Scene custom properties.\n'
    )
    bpy.context.view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=str(filepath), compress=True)
    return {'path': str(filepath), 'mode': mode, 'strands': len(counts), 'points': len(points),
            'file_bytes': filepath.stat().st_size, 'uncut': uncut}


def main():
    args_in = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asset-config', default='assets/big_wavy1/asset.json')
    parser.add_argument('--out', default='runs/blender_original')
    parser.add_argument('--state', choices=['original', 'after'], default='original')
    parser.add_argument('--hair', help='existing cut .hair file; required for --state after')
    parser.add_argument('--preview-strands', type=int, default=12000)
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--skip-full', action='store_true')
    parser.add_argument('--render-preview', action='store_true')
    args = parser.parse_args(args_in)
    if args.preview_strands < 1:
        parser.error('--preview-strands must be positive')
    if args.state == 'after' and not args.hair:
        parser.error('--state after requires an existing --hair file')
    if args.state == 'original' and args.hair:
        parser.error('--hair is only used with --state after; original mode uses the asset configuration')
    config = json.loads(resolve_path(args.asset_config).read_text(encoding='utf-8'))
    if config.get('input_coordinate_system') != 'monohair_y_up' or config.get('input_units') != 'm':
        parser.error('expected original monohair_y_up coordinates in metres')
    output = resolve_path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    prefix = f"{config['asset_id']}_{args.state}"
    preview_path = output / f'{prefix}_preview.blend'
    full_path = output / f'{prefix}_full.blend'
    for path in [preview_path] + ([] if args.skip_full else [full_path]):
        if path.exists():
            raise FileExistsError(f'preserving existing scene: {path}; choose a new --out directory')
    raw, offsets = read_hair(resolve_path(config['hair_path']))
    original_points = len(raw)
    bust_raw, bust_f = read_obj(resolve_path(config['bust_path']))
    points = np.column_stack((raw[:, 0], -raw[:, 2], raw[:, 1]))
    bust = np.column_stack((bust_raw[:, 0], -bust_raw[:, 2], bust_raw[:, 1]))
    shift = np.array([(points[:, 0].min() + points[:, 0].max()) / 2,
                      (points[:, 1].min() + points[:, 1].max()) / 2, bust[:, 2].min()])
    points -= shift.astype(np.float32)
    bust -= shift
    minimum = np.minimum(points.min(0), bust.min(0))
    maximum = np.maximum(points.max(0), bust.max(0))
    center = (minimum + maximum) / 2
    span = float((maximum - minimum).max() * 1.15)
    # Sampling and framing always come from the ORIGINAL asset, so before/after
    # files retain the same selected IDs, transform, camera, scale and materials.
    valid = np.flatnonzero(np.diff(offsets) >= 2)
    sample = np.sort(np.random.default_rng(args.seed).choice(valid, min(args.preview_strands, len(valid)), replace=False))
    hair_path = args.hair if args.state == 'after' else config['hair_path']
    if args.state == 'after':
        after_raw, after_offsets = read_hair(resolve_path(hair_path))
        if len(after_offsets) != len(offsets) or not np.array_equal(np.diff(after_offsets) > 0, np.diff(offsets) > 0):
            parser.error('cut hair must preserve the original strand IDs and nonempty curve starts')
        nonempty = np.diff(offsets) > 0
        if not np.array_equal(raw[offsets[:-1][nonempty]], after_raw[after_offsets[:-1][nonempty]]):
            parser.error('cut hair must preserve original curve starts')
        points = np.column_stack((after_raw[:, 0], -after_raw[:, 2], after_raw[:, 1]))
        points -= shift.astype(np.float32)
        offsets = after_offsets
    info = {'asset_id': config['asset_id'], 'hair_path': hair_path,
            'hair_sha256': sha256_file(resolve_path(hair_path)),
            'reference_original_hair_path': config['hair_path'], 'state': args.state,
            'bust_path': config['bust_path'], 'original_strands': len(offsets) - 1,
            'original_points': original_points, 'input_points': len(points),
            'shift_m': shift.tolist(), 'units': 'm',
            'coordinate_transform': '(x,y,z) -> (x,-z,y) - shift',
            'appearance': 'illustrative brown material and 45 micrometre display radius',
            'blender_version': bpy.app.version_string, 'seed': args.seed}
    preview_points, preview_counts = original_selection(points, offsets, sample)
    manifest = {'source': info, 'scenes': []}
    manifest['scenes'].append(build_scene(preview_points, preview_counts, sample, bust, bust_f,
                                          center, span, preview_path, info, 'preview'))
    save_json(output / 'manifest.json', manifest)
    print('BLEND_PREVIEW_SAVED', flush=True)
    if args.render_preview:
        bpy.ops.render.render(write_still=True)
        manifest['preview_image'] = str(preview_path.with_suffix('.png'))
        save_json(output / 'manifest.json', manifest)
        print('BLEND_PREVIEW_RENDERED', flush=True)
    if not args.skip_full:
        full_ids = np.arange(len(offsets) - 1)
        manifest['scenes'].append(build_scene(points, np.diff(offsets), full_ids, bust, bust_f,
                                              center, span, full_path, info, 'full'))
        save_json(output / 'manifest.json', manifest)
        print('BLEND_FULL_SAVED', flush=True)
    print(json.dumps(manifest, ensure_ascii=True, indent=2), flush=True)


if __name__ == '__main__':
    main()
