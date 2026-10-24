"""Build and render a native, self-contained haircut animation in Blender.

Run with Blender --background --python this_file -- --data ... --out ... .
Geometry Nodes use scene time, so the saved .blend plays without Python handlers
or external data files. Original/after geometry comes from the selected result.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from haircut_blender_view import material
from haircut_tool import save_json, sha256_file


def mesh_object(name, vertices, faces, mat, smooth=True):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(np.asarray(vertices).tolist(), [], faces.tolist() if hasattr(faces, 'tolist') else faces)
    mesh.update()
    if smooth:
        mesh.polygons.foreach_set('use_smooth', np.ones(len(mesh.polygons), dtype=bool))
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    mesh.materials.append(mat)
    return obj


def curves_object(name, positions, counts, mat, radius=45e-6):
    data = bpy.data.hair_curves.new(name)
    data.add_curves(np.asarray(counts).tolist())
    data.position_data.foreach_set('vector', np.asarray(positions, np.float32).ravel())
    data.set_types(type='POLY')
    attribute(data, 'radius', 'FLOAT', 'POINT', np.full(len(positions), radius, np.float32))
    data.materials.append(mat)
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def attribute(data, name, kind, domain, values):
    attr = data.attributes.get(name) or data.attributes.new(name, kind, domain)
    attr.data.foreach_set('vector' if kind == 'FLOAT_VECTOR' else 'value', np.asarray(values).ravel())
    return attr


def geometry_group(obj, name):
    group = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    group.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    group.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    modifier = obj.modifiers.new(name, 'NODES')
    modifier.node_group = group
    return group, group.nodes.new('NodeGroupInput'), group.nodes.new('NodeGroupOutput')


def named(group, name, kind='FLOAT'):
    node = group.nodes.new('GeometryNodeInputNamedAttribute')
    node.data_type = kind
    node.inputs['Name'].default_value = name
    return node.outputs['Attribute']


def math_node(group, operation, first=None, second=None):
    node = group.nodes.new('ShaderNodeMath')
    node.operation = operation
    for index, value in enumerate((first, second)):
        if value is None:
            continue
        if hasattr(value, 'node'):
            group.links.new(value, node.inputs[index])
        else:
            node.inputs[index].default_value = value
    return node.outputs[0]


def hair_animation(obj, data, meta):
    counts = data['counts']
    frame = np.where(data['cut_mask'], data['cut_frame'], 999999).astype(np.float32)
    attribute(obj.data, 'cut_frame', 'FLOAT', 'CURVE', frame)
    attribute(obj.data, 'after_position', 'FLOAT_VECTOR', 'POINT', data['after_pos_for_fixed_topology'])
    point_owner = np.repeat(np.arange(len(counts)), counts)
    local_index = np.arange(len(point_owner)) - data['off'][point_owner]
    after_radius = np.where(local_index < data['after_counts'][point_owner], 45e-6, 0).astype(np.float32)
    attribute(obj.data, 'after_radius', 'FLOAT', 'POINT', after_radius)
    attribute(obj.data, 'original_strand_id', 'INT', 'CURVE', data['ids'].astype(np.int32))
    group, inp, out = geometry_group(obj, 'Progressively reveal the exact selected haircut')
    scene_time = group.nodes.new('GeometryNodeInputSceneTime')
    cut_now = math_node(group, 'GREATER_THAN', scene_time.outputs['Frame'],
                        math_node(group, 'SUBTRACT', named(group, 'cut_frame'), .5))
    position = group.nodes.new('GeometryNodeInputPosition')
    switch = group.nodes.new('GeometryNodeSwitch')
    switch.input_type = 'VECTOR'
    group.links.new(cut_now, switch.inputs['Switch'])
    group.links.new(position.outputs['Position'], switch.inputs['False'])
    group.links.new(named(group, 'after_position', 'FLOAT_VECTOR'), switch.inputs['True'])
    set_pos = group.nodes.new('GeometryNodeSetPosition')
    group.links.new(inp.outputs['Geometry'], set_pos.inputs['Geometry'])
    group.links.new(switch.outputs['Output'], set_pos.inputs['Position'])
    radius = group.nodes.new('GeometryNodeSetCurveRadius')
    group.links.new(set_pos.outputs['Geometry'], radius.inputs['Curve'])
    group.links.new(cut_now, radius.inputs['Selection'])
    group.links.new(named(group, 'after_radius'), radius.inputs['Radius'])
    if meta.get('selected_region', 'all') != 'all':
        attribute(obj.data, 'region_labels', 'INT', 'CURVE', data['region_labels'].astype(np.int32))
        attribute(obj.data, 'region_mask', 'BOOLEAN', 'CURVE', data['region_mask'].astype(bool))
    group.links.new(radius.outputs['Curve'], out.inputs['Geometry'])


def subset_hair_data(data, selection):
    """Split display objects by original IDs without resampling any curve."""
    owners = np.flatnonzero(selection)
    indices = np.concatenate([np.arange(data['off'][i], data['off'][i + 1]) for i in owners])
    counts = data['counts'][owners]
    subset = {name: data[name][owners] for name in
              ('ids', 'counts', 'after_counts', 'cut_mask', 'cut_frame', 'region_labels', 'region_mask')}
    subset.update(off=np.r_[0, np.cumsum(counts)].astype(np.int64),
                  pos=data['pos'][indices],
                  after_pos_for_fixed_topology=data['after_pos_for_fixed_topology'][indices])
    return subset


def zone_material(name, color, end, frames):
    mat = material(name, (.105, .045, .022))
    for frame, rgb in ((1, (.105, .045, .022)), (24, (.105, .045, .022)),
                       (25, color), (end, color),
                       (end + 1, (.105, .045, .022)), (frames, (.105, .045, .022))):
        mat.diffuse_color = (*rgb, 1)
        mat.keyframe_insert(data_path='diffuse_color', frame=frame)
    return mat


def clipping_animation(obj, data, meta):
    center = data['clip_centers']
    radial = center[:, :2] / np.maximum(np.linalg.norm(center[:, :2], axis=1, keepdims=True), 1e-9)
    velocity = np.column_stack((radial * meta.get('radial_speed_m_s', .12), np.zeros(len(center))))
    attribute(obj.data, 'cut_frame', 'FLOAT', 'CURVE', data['clip_cut_frame'].astype(np.float32))
    attribute(obj.data, 'drift_velocity', 'FLOAT_VECTOR', 'CURVE', velocity.astype(np.float32))
    group, inp, out = geometry_group(obj, 'Detached tails - illustrative gravity and outward drift')
    scene_time = group.nodes.new('GeometryNodeInputSceneTime')
    cut_frame = named(group, 'cut_frame')
    elapsed = math_node(group, 'MAXIMUM', math_node(group, 'SUBTRACT', scene_time.outputs['Frame'], cut_frame), 0)
    dt = math_node(group, 'DIVIDE', elapsed, meta['fps'])
    # A native field evaluated for each point, with one shared time per clipping.
    drift = group.nodes.new('ShaderNodeVectorMath')
    drift.operation = 'SCALE'
    group.links.new(named(group, 'drift_velocity', 'FLOAT_VECTOR'), drift.inputs[0])
    group.links.new(dt, drift.inputs['Scale'])
    drop = math_node(group, 'MULTIPLY', math_node(group, 'MULTIPLY', dt, dt), -.5 * meta.get('gravity_m_s2', 1.6))
    gravity = group.nodes.new('ShaderNodeCombineXYZ')
    group.links.new(drop, gravity.inputs['Z'])
    displacement = group.nodes.new('ShaderNodeVectorMath')
    displacement.operation = 'ADD'
    group.links.new(drift.outputs['Vector'], displacement.inputs[0])
    group.links.new(gravity.outputs['Vector'], displacement.inputs[1])
    pos = group.nodes.new('GeometryNodeInputPosition')
    addition = group.nodes.new('ShaderNodeVectorMath')
    addition.operation = 'ADD'
    group.links.new(pos.outputs['Position'], addition.inputs[0])
    group.links.new(displacement.outputs['Vector'], addition.inputs[1])
    xyz = group.nodes.new('ShaderNodeSeparateXYZ')
    group.links.new(addition.outputs['Vector'], xyz.inputs['Vector'])
    combine = group.nodes.new('ShaderNodeCombineXYZ')
    group.links.new(xyz.outputs['X'], combine.inputs['X'])
    group.links.new(xyz.outputs['Y'], combine.inputs['Y'])
    floor = math_node(group, 'MAXIMUM', xyz.outputs['Z'], meta.get('floor_z_m', -.045) + .002)
    group.links.new(floor, combine.inputs['Z'])
    set_pos = group.nodes.new('GeometryNodeSetPosition')
    group.links.new(inp.outputs['Geometry'], set_pos.inputs['Geometry'])
    group.links.new(combine.outputs['Vector'], set_pos.inputs['Position'])
    hidden = math_node(group, 'LESS_THAN', scene_time.outputs['Frame'], cut_frame)
    delete = group.nodes.new('GeometryNodeDeleteGeometry')
    delete.domain = 'CURVE'
    group.links.new(set_pos.outputs['Geometry'], delete.inputs['Geometry'])
    group.links.new(hidden, delete.inputs['Selection'])
    group.links.new(delete.outputs['Geometry'], out.inputs['Geometry'])


def visible_interval(obj, start, end, total):
    for frame, visible in sorted({1: start <= 1, max(1, start - 1): False, start: True,
                                  end: True, end + 1: False, total + 1: False}.items()):
        obj.hide_render = not visible
        obj.hide_viewport = not visible
        obj.keyframe_insert('hide_render', frame=frame)
        obj.keyframe_insert('hide_viewport', frame=frame)


def camera_text(name, body, camera, location, size, mat, font=None):
    data = bpy.data.curves.new(name, 'FONT')
    data.body, data.size, data.align_x = body, size, 'LEFT'
    data.extrude = 0
    if font:
        data.font = font
    data.materials.append(mat)
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = camera
    obj.location = location
    return obj


def guide_and_scissors(data, meta, mats):
    cuts = data['cut_points'][data['cut_mask']]
    phi0 = float(meta.get('sweep_phi_start', meta.get('phi0', -math.pi / 2)))
    angle_span = float(meta.get('sweep_angle_span', 2 * math.pi))
    center_xy = np.asarray(meta.get('sweep_center_xy_m', [0., 0.]))
    regional = meta.get('selected_region', 'all') != 'all'
    bins = 96
    if 'sweep_u' in data:
        phase = data['sweep_u'][data['cut_mask']]
    else:
        phase = ((phi0 - np.arctan2(cuts[:, 1] - center_xy[1], cuts[:, 0] - center_xy[0])) % (2 * math.pi)) / angle_span
    indices = np.clip((phase * bins).astype(int), 0, bins - 1) if regional else (phase * bins).astype(int) % bins
    radii = np.hypot(cuts[:, 0] - center_xy[0], cuts[:, 1] - center_xy[1])
    envelope = np.full(bins, np.nan)
    for i in range(bins):
        values = radii[indices == i]
        if len(values):
            envelope[i] = np.percentile(values, 97)
    valid = np.flatnonzero(np.isfinite(envelope))
    if not len(valid):
        raise ValueError('animation contains no changed curves')
    if regional:
        envelope = np.interp(np.arange(bins), valid, envelope[valid])
        envelope = np.convolve(np.pad(envelope, 3, mode='edge'), np.ones(7) / 7, 'valid') + .014
    else:
        envelope = np.interp(np.arange(bins), np.r_[valid - bins, valid, valid + bins], np.tile(envelope[valid], 3))
        envelope = np.convolve(np.tile(envelope, 3), np.ones(7) / 7, 'same')[bins:2 * bins] + .014
    params = meta.get('parameters', {})
    base_z = meta.get('plane_z_m')
    slope = float(params.get('cut_slope', .18))
    if base_z is None:
        base_z = float(np.median(cuts[:, 2] - slope * cuts[:, 1]))
    curve = bpy.data.curves.new('Reference cutting path', 'CURVE')
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution = '3D', .00065, 2
    spline = curve.splines.new('POLY')
    angles = phi0 - np.linspace(0, angle_span, bins + 1)
    rr = np.r_[envelope, envelope[-1] if regional else envelope[0]]
    xx, yy = center_xy[0] + rr * np.cos(angles), center_xy[1] + rr * np.sin(angles)
    coords = np.column_stack((xx, yy, base_z + slope * yy, np.ones(len(xx))))
    spline.points.add(len(coords) - 1)
    spline.points.foreach_set('co', coords.ravel())
    curve.materials.append(mats['guide'])
    guide = bpy.data.objects.new('Target path - reference only', curve)
    bpy.context.scene.collection.objects.link(guide)
    visible_interval(guide, 25, meta['sweep_end'] + 12, meta['frames'])

    scissor = bpy.data.objects.new('Scissors - schematic tool path', None)
    bpy.context.scene.collection.objects.link(scissor)
    blade_vertices = [[0, -.004, -.001], [.105, -.0004, -.0005], [.112, 0, 0], [.105, .001, -.0005],
                      [0, .004, -.001], [0, -.004, .001], [.105, -.0004, .0005], [.112, 0, .0004], [.105, .001, .0005], [0, .004, .001]]
    blade_faces = [[0, 1, 2, 3, 4], [5, 9, 8, 7, 6], [0, 5, 6, 1], [1, 6, 7, 2], [2, 7, 8, 3], [3, 8, 9, 4], [4, 9, 5, 0]]
    blades, parts = [], []
    for side in (-1, 1):
        blade = mesh_object(f'Scissor blade {side}', blade_vertices, blade_faces, mats['steel'], False)
        blade.parent = scissor
        blades.append(blade)
        parts.append(blade)
        bpy.ops.mesh.primitive_torus_add(major_radius=.012, minor_radius=.0024, major_segments=24, minor_segments=8)
        ring = bpy.context.object
        ring.name = f'Scissor finger loop {side}'
        ring.parent = blade
        ring.location = (-.034, side * .012, 0)
        ring.data.materials.append(mats['handle'])
        parts.append(ring)
        connector = mesh_object(f'Scissor shank {side}', [[-.034, side * .008, -.0015], [0, -.002, -.0015],
                                [0, .002, -.0015], [-.034, side * .016, -.0015],
                                [-.034, side * .008, .0015], [0, -.002, .0015],
                                [0, .002, .0015], [-.034, side * .016, .0015]],
                                [[0, 1, 2, 3], [4, 7, 6, 5], [0, 4, 5, 1], [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 4, 0]], mats['steel'], False)
        connector.parent = blade
        parts.append(connector)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=.0045)
    pivot = bpy.context.object
    pivot.name, pivot.parent = 'Scissor pivot', scissor
    pivot.data.materials.append(mats['handle'])
    parts.append(pivot)
    for part in parts:
        visible_interval(part, meta['sweep_start'], meta['sweep_end'], meta['frames'])
    normal = Vector((0, -slope, 1)).normalized()
    for frame in range(1, meta['frames'] + 1):
        u = np.clip((frame - meta['sweep_start']) / (meta['sweep_end'] - meta['sweep_start']), 0, 1)
        phi = phi0 - float(u) * angle_span
        sample = float(u) * bins
        r = float(np.interp(sample, np.arange(bins + 1), rr)) + .026
        x, y = center_xy[0] + r * math.cos(phi), center_xy[1] + r * math.sin(phi)
        scissor.location = (x, y, base_z + slope * y + .002)
        forward = Vector((-math.cos(phi), -math.sin(phi), -slope * math.sin(phi))).normalized()
        transverse = normal.cross(forward).normalized()
        forward = transverse.cross(normal).normalized()
        scissor.rotation_euler = Matrix((forward, transverse, normal)).transposed().to_euler()
        scissor.keyframe_insert('location', frame=frame)
        scissor.keyframe_insert('rotation_euler', frame=frame)
        opening = math.radians(17) * (.5 + .5 * math.sin(2 * math.pi * (frame - meta['sweep_start']) / 8))
        for index, blade in enumerate(blades):
            blade.rotation_euler.z = opening * (-1 if index == 0 else 1)
            blade.keyframe_insert('rotation_euler', frame=frame)
    return guide


def build_animation(data_path, out, width=1280, height=960):
    data = np.load(data_path, allow_pickle=False)
    meta = json.loads(str(data['meta']))
    regional = meta.get('selected_region', 'all') != 'all'
    execution_meta = Path(meta['input_paths']['after_hair']).parent / 'run_meta.json'
    if execution_meta.is_file():
        saved = json.loads(execution_meta.read_text(encoding='utf-8'))
        if saved['after_sha256'] != meta['sha256']['after_hair']:
            raise ValueError('saved haircut metadata does not match animation data')
        meta['parameters'], meta['plane_z_m'] = saved['parameters'], saved['plane_z_m']
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system, scene.unit_settings.scale_length = 'METRIC', 1
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    scene.render.fps = meta['fps']
    scene.frame_start, scene.frame_end = 1, meta['frames']
    scene.render.image_settings.file_format = 'PNG'
    scene.render.film_transparent = False
    scene.display.render_aa = '16'
    shading = scene.display.shading
    shading.light, shading.color_type = 'STUDIO', 'MATERIAL'
    shading.background_type, shading.background_color = 'VIEWPORT', (.048, .057, .071)
    shading.show_shadows, shading.show_cavity = True, True
    scene.world = bpy.data.worlds.new('Studio')
    scene.world.color = (.048, .057, .071)
    mats = {name: material(name, rgb) for name, rgb in {
        'hair': (.105, .045, .022), 'clippings': (.30, .13, .055),
        'bust': (.57, .54, .49), 'floor': (.075, .087, .10),
        'steel': (.76, .83, .88), 'handle': (1., .31, .055),
        'guide': (1., .48, .10), 'text': (.89, .91, .94),
        'selected zone': (.65, .235, .045), 'retained zones': (.035, .31, .34),
        'muted': (.47, .55, .64), 'progress': (.11, .75, .64)}.items()}
    mesh_object('Bust - matched source model', data['bust_v'], data['bust_f'], mats['bust'])
    floor_z = meta.get('floor_z_m', -.045)
    mesh_object('Floor', [[-2, -2, floor_z], [2, -2, floor_z], [2, 2, floor_z], [-2, 2, floor_z]], [[0, 1, 2, 3]], mats['floor'], False)
    bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=.215, depth=.044, location=(0, 0, -.023))
    pedestal = bpy.context.object
    pedestal.name = 'Bust plinth'
    pedestal.data.materials.append(mats['floor'])
    if regional:
        # Workbench uses one material per native Hair Curves object. Permanent
        # disjoint groups give reliable colours in both playback and rendering.
        hair_objects = []
        for selected, label, color in ((True, 'selected region', (.65, .235, .045)),
                                       (False, 'retained regions', (.035, .31, .34))):
            group_data = subset_hair_data(data, data['region_mask'] == selected)
            mat = zone_material(label, color, meta['sweep_end'], meta['frames'])
            obj = curves_object('Hair - progressively ' + label, group_data['pos'], group_data['counts'], mat)
            hair_animation(obj, group_data, meta)
            hair_objects.append(obj)
        hair = hair_objects[0]
    else:
        hair = curves_object('Hair - progressively reveals selected c02', data['pos'], data['counts'], mats['hair'])
        hair_animation(hair, data, meta)
        hair_objects = [hair]
    clippings = curves_object('Detached tails - animation illustration', data['clip_pos'], data['clip_counts'], mats['clippings'], 48e-6)
    clipping_animation(clippings, data, meta)
    guide_and_scissors(data, meta, mats)
    cam_data = bpy.data.cameras.new('Camera')
    camera = bpy.data.objects.new('Camera', cam_data)
    scene.collection.objects.link(camera)
    camera.location = {'back': (-1.20, 1.85, .43), 'right': (1.85, -.90, .43),
                       'left': (-1.85, -.90, .43)}.get(meta.get('selected_region'), (-1.20, -1.85, .43))
    camera.rotation_euler = (Vector((0, 0, .25)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type, camera.data.ortho_scale, camera.data.clip_start = 'ORTHO', .88, .001
    scene.camera = camera
    camera.hide_set(True)
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    font = bpy.data.fonts.load(str(font_path)) if font_path.is_file() else None
    camera_text('Title', '分区剪发  /  REGIONAL HAIRCUT' if regional else '剪发过程  /  HAIRCUT PROCESS', camera, (-.405, .290, -1.0), .022, mats['text'], font)
    camera_text('Subtitle', '仅修后区 · 前侧与两侧保留 · 柔和发尾' if regional else '前长后短 · 柔和发尾 · 原始卷曲保留', camera, (-.405, .259, -1.0), .0125, mats['muted'], font)
    intervals = ([(1, 24, '01  剪前：四区发丝均为原始长发'), (25, 48, '02  橙色后区待剪 / 青色其他区域保留'),
                  (49, meta['sweep_end'], '03  仅修后区，其他区域保持原样'),
                  (meta['sweep_end'] + 1, meta['frames'], '04  完成：后区收短，前侧与两侧保留')]
                 if regional else [(1, 24, '01  剪前：原始长卷发'), (25, 48, '02  确认目标剪线'),
                  (49, meta['sweep_end'], '03  逐步剪断，发尾下落'),
                  (meta['sweep_end'] + 1, meta['frames'], '04  完成：前长后短，柔和发尾')])
    for start, end, body in intervals:
        text = camera_text(body, body, camera, (-.405, -.264, -1.0), .016, mats['text'], font)
        visible_interval(text, start, end, meta['frames'])
    camera_text('Footer', '颜色仅标记分区  |  发尾下落为动画示意  |  未调用 Astra' if regional else '真实剪前/剪后几何  |  发尾下落为动画示意  |  未调用 Astra',
                camera, (-.405, -.302, -1.0), .0098, mats['muted'], font)
    # Progress bar is also ordinary keyframed geometry, not an external overlay.
    bar = mesh_object('Cut progress', [[0, 0, 0], [.59, 0, 0], [.59, .0035, 0], [0, .0035, 0]], [[0, 1, 2, 3]], mats['progress'], False)
    bar.parent, bar.location = camera, (-.405, -.283, -1.0)
    total_cut = int(data['cut_mask'].sum())
    for frame in range(1, meta['frames'] + 1):
        fraction = np.count_nonzero(data['cut_mask'] & (data['cut_frame'] <= frame)) / max(1, total_cut)
        bar.scale.x = max(.00001, fraction)
        bar.keyframe_insert('scale', frame=frame)
    for label, frame in [('剪前 / BEFORE', 1), ('目标 / TARGET', 25), ('开始剪发 / CUT', meta['sweep_start']), ('完成 / AFTER', meta['sweep_end'] + 1)]:
        scene.timeline_markers.new(label, frame=frame)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.spaces.active.region_3d.view_perspective = 'CAMERA'
                area.spaces.active.overlay.show_overlays = False
                area.spaces.active.clip_start = .001
    scene['animation_source_information'] = json.dumps(meta, ensure_ascii=False)
    scene['animation_note'] = 'Native Geometry Nodes + keyframes. No Python handlers needed. Detached-tail fall is illustrative, not a collision/elasticity simulation.'
    readme = bpy.data.texts.new('READ_ME - 动画使用说明')
    readme.write('剪发过程动画：按空格播放，Shift+左箭头回到第1帧；小键盘0切换相机视图。\n'
                 '原始长发 -> 目标剪线 -> 剪刀绕头剪发 -> 剪下发尾下落 -> 既定 c02 结果。\n'
                 '几何节点读取场景帧数，不依赖Python脚本、外部npz或允许自动执行。\n'
                 '动画抽样显示12,000根原始发丝；最终造型来自全部173,205根发丝的既定结果。\n'
                 '发尾下落为简化重力/径向漂移动画，无真实碰撞或弹性杆求解。\n')
    scene.frame_set(1)
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = hair
    blend = out / 'haircut_process.blend'
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), compress=True)
    result = {'blend': str(blend), 'data_sha256': sha256_file(data_path),
              'blender_version': bpy.app.version_string, 'frames': meta['frames'], 'fps': meta['fps'],
              'resolution': [width, height], 'displayed_strands': len(data['ids']),
              'displayed_cut_strands': total_cut, 'source': meta,
              'hair_objects': [o.name for o in hair_objects],
              'playback': 'native Geometry Nodes and keyframes; no auto-run or external file needed'}
    save_json(out / 'scene_manifest.json', result)
    print('ANIMATION_SCENE_SAVED', flush=True)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--frames', default='1-288', help='render range or comma-separated frame numbers')
    ap.add_argument('--width', type=int, default=1280)
    ap.add_argument('--height', type=int, default=960)
    ap.add_argument('--load-scene', help='render a previously saved native animation scene')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    frames_dir = out / 'frames'
    frames_dir.mkdir(exist_ok=True)
    if args.load_scene:
        bpy.ops.wm.open_mainfile(filepath=str(Path(args.load_scene).resolve()))
    else:
        if (out / 'haircut_process.blend').exists():
            raise FileExistsError('choose a new output directory or --load-scene to preserve the existing scene')
        build_animation(Path(args.data).resolve(), out, args.width, args.height)
    scene = bpy.context.scene
    frames = []
    for part in args.frames.split(','):
        low, _, high = part.partition('-')
        frames.extend(range(int(low), int(high or low) + 1))
    for frame in frames:
        path = frames_dir / f'frame_{frame:04d}.png'
        if path.exists():
            continue
        start = time.perf_counter()
        scene.frame_set(frame)
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        print(f'ANIMATION_FRAME_DONE {frame} {time.perf_counter()-start:.2f}s', flush=True)
    print('ANIMATION_RENDER_DONE', flush=True)


if __name__ == '__main__':
    main()
