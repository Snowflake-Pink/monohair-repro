"""Run with Blender --background --python THIS_FILE -- --bundle ... --out ...

Consumes only the small fixed-ID preview, without importing any reconstruction
or simulation code. Both columns use the same input IDs and camera.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np


def material(name, color, roughness=.5):
    value = bpy.data.materials.new(name); value.diffuse_color = (*color, 1)
    value.use_nodes = True
    node = value.node_tree.nodes.get("Principled BSDF")
    node.inputs['Base Color'].default_value = (*color, 1)
    node.inputs['Roughness'].default_value = roughness
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bundle', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--render', help='optional PNG destination')
    parser.add_argument('--pose', choices=['rest','current'], default='rest')
    parser.add_argument('--max-strands', type=int, default=2000)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    bundle, destination = Path(args.bundle).resolve(), Path(args.out).resolve()
    if destination.suffix.lower() != '.blend' or destination.exists():
        raise ValueError('choose a new .blend destination')
    if not 1 <= args.max_strands <= 12000: raise ValueError('max-strands must be in [1,12000]')
    if args.render and Path(args.render).exists(): raise FileExistsError(args.render)
    descriptor = json.loads((bundle/'preview.json').read_text())
    if descriptor.get('schema_version') != '1.0' or descriptor.get('units') != 'm':
        raise ValueError('unsupported preview schema')
    raw = (bundle/'preview.bin').read_bytes()
    def array(key):
        field = descriptor['arrays'][key]
        return np.frombuffer(raw, field['dtype'], count=int(np.prod(field['shape'])), offset=field['byte_offset']).reshape(field['shape'])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene['scope'] = 'Rest geometry preview; gravity/contact/elastic relaxation NOT solved'
    scene['parameter_validation'] = 'Uncalibrated unless manifest explicitly cites experiment data'
    scene['source_bundle'] = str(bundle)
    head_mat = material('Head · neutral', (.25,.32,.34), .75)
    hair_mat = material('Hair · reference display color', (.115,.055,.022), .38)
    text_mat = material('Labels', (.7,.85,.8), .65)
    bust, faces = array('bust_v'), array('bust_f')
    stages = descriptor['stages']
    original = array(stages[0]['current'])
    lo = np.minimum(original.min(0), bust.min(0)); hi = np.maximum(original.max(0), bust.max(0))
    mid = (lo+hi)/2; width=max(float(hi[0]-lo[0]),.25)
    separation = width*1.5
    for col,(stage,label) in enumerate(((stages[0],'INPUT'),(stages[-1],'EDITED REST' if args.pose=='rest' else 'CURRENT POSE'))):
        collection = bpy.data.collections.new(label); scene.collection.children.link(collection)
        dx = (-.5 if col==0 else .5)*separation
        mesh = bpy.data.meshes.new(label+' bust'); mesh.from_pydata(bust.tolist(),[],faces.tolist()); mesh.update()
        head = bpy.data.objects.new(label+' head',mesh); collection.objects.link(head); head.location.x=dx; head.data.materials.append(head_mat)
        for polygon in mesh.polygons: polygon.use_smooth=True
        points, off = array(stage[args.pose]), array(stage['offsets'])
        ids = array('strand_ids')
        selected = np.linspace(0,len(off)-2,min(args.max_strands,len(off)-1),dtype=int)
        data = bpy.data.curves.new(label+' fixed-ID sample','CURVE');data.dimensions='3D';data.resolution_u=1
        data.bevel_depth=.00016;data.bevel_resolution=1;data.resolution_u=1
        for sid in selected:
            curve = points[off[sid]:off[sid+1]]
            if len(curve)<2:continue
            spline = data.splines.new('POLY');spline.points.add(len(curve)-1)
            spline.points.foreach_set('co',np.column_stack((curve,np.ones(len(curve)))).ravel())
        obj = bpy.data.objects.new(label+' hair',data);collection.objects.link(obj);obj.location.x=dx;data.materials.append(hair_mat)
        obj['original_strand_ids'] = ids[selected].tolist();obj['sampled_for_display_only']=True
        text = bpy.data.curves.new(label+' label','FONT');text.body=label;text.align_x='CENTER';text.size=.023;text.extrude=0
        caption = bpy.data.objects.new(label+' caption',text);collection.objects.link(caption)
        caption.location=(mid[0]+dx,mid[1],hi[2]+.06);caption.rotation_euler=(np.pi/2,0,0);text.materials.append(text_mat)
    bpy.ops.object.camera_add(location=(mid[0],mid[1]-2.5,mid[2]+.06))
    camera=bpy.context.object;camera.name='Shared comparison camera';camera.rotation_euler=(Vector(mid)-camera.location).to_track_quat('-Z','Y').to_euler()
    camera.data.type='ORTHO';camera.data.ortho_scale=max(separation+width*1.3,(hi[2]-lo[2]+.18)*1.8);scene.camera=camera
    for name, location, energy, size in [('Key',(-.7,-.7,1.5),110,1.),('Fill',(.8,-.2,.9),65,.8),('Rim',(0,.6,1.),130,.7)]:
        bpy.ops.object.light_add(type='AREA',location=location);light=bpy.context.object;light.name=name;light.data.energy=energy;light.data.shape='DISK';light.data.size=size
        light.rotation_euler=(Vector(mid)-light.location).to_track_quat('-Z','Y').to_euler()
    world = bpy.data.worlds.new('Dark studio');world.use_nodes=True;world.node_tree.nodes['Background'].inputs[0].default_value=(.035,.05,.06,1);world.node_tree.nodes['Background'].inputs[1].default_value=.4;scene.world=world
    scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=24;scene.cycles.use_denoising=True
    scene.render.resolution_x=1600;scene.render.resolution_y=900;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='AgX'
    # A helpful initial viewport even when opening without rendering.
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':area.spaces.active.region_3d.view_perspective='CAMERA'
    destination.parent.mkdir(parents=True,exist_ok=True)
    if args.render:scene.render.filepath=str(Path(args.render).resolve())
    bpy.ops.wm.save_as_mainfile(filepath=str(destination))
    if args.render:bpy.ops.render.render(write_still=True)
    print(json.dumps({'blend':str(destination),'preview_sample':len(selected),'physics_solved':False}))


if __name__=='__main__':main()
