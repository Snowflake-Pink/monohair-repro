"""Render the physics demo (hair_physics.py demo) in Blender 5.2 / Cycles.

blender -b --factory-startup --python physics_render.py -- --sim DIR --out DIR [--frames 1-300] [--samples 512]
Each strand is drawn as the part that stays on the head plus, for strands that get cut, the tail beyond the cut.
Before its cut the tail starts at the last kept point, so the strand looks continuous; afterwards it is a free piece.
"""
import argparse
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Vector

ap = argparse.ArgumentParser()
ap.add_argument('--sim', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--frames', default='1-300')
ap.add_argument('--samples', type=int, default=512)
ap.add_argument('--pct', type=int, default=100)
ap.add_argument('--melanin', type=float, default=0.35)
ap.add_argument('--redness', type=float, default=0.35)
ap.add_argument('--overwrite', action='store_true')
A = ap.parse_args(sys.argv[sys.argv.index('--') + 1:])

M = np.load(f'{A.sim}/meta.npz')
off, cut_abs, tcut, yaw = M['off'], M['cut_abs'], M['tcut'], M['yaw']
ZC, SLOPE, F0, F1, PHI0 = float(M['zc']), float(M['slope']), int(M['F0']), int(M['F1']), float(M['PHI0'])
QLO, QHI, FPS, F = M['qlo'], M['qhi'], int(M['fps']), int(M['frames'])
S = len(off) - 1
n = np.diff(off)
ci = np.where(cut_abs >= 0, cut_abs - off[:-1], n)          # points kept on the head
cutable = cut_abs >= 0

# attached parts (>= 2 points) and tails (junction point + points beyond the cut)
a_str = np.nonzero(ci >= 2)[0]
a_idx = np.concatenate([np.arange(off[s], off[s] + ci[s]) for s in a_str])
b_str = np.nonzero(cutable)[0]
b_cnt = n[b_str] - ci[b_str] + 1
b_idx = np.concatenate([np.r_[off[s] + max(ci[s] - 1, 0), np.arange(off[s] + ci[s], off[s + 1])] for s in b_str])
b_first = np.r_[0, np.cumsum(b_cnt)[:-1]]                    # junction slots in the tail arrays
b_post = off[b_str] + ci[b_str]                              # after the cut the junction sits on the first tail point
# taper: 45 um at the root to 20 um at the tip along the whole strand
sid = np.repeat(np.arange(S), n)
kk = np.arange(off[-1]) - off[sid]
rad_all = (45e-6 - 25e-6 * kk / np.maximum(n[sid] - 1, 1)).astype(np.float32)
a_rad, b_rad = rad_all[a_idx], rad_all[b_idx]


def load_pos(f):
    q = np.load(f'{A.sim}/pos_{f:04d}.npy').astype(np.float32)
    return QLO.astype(np.float32) + q / 65535.0 * (QHI - QLO).astype(np.float32)


def smooth(u):
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def blade_phi(f):
    return PHI0 + 2 * math.pi * smooth((f - F0) / (F1 - F0))


def zcut(x, y):
    return ZC + SLOPE * y


# ---------------------------------------------------------------- scene (same look as the haircut demo)
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = 'CYCLES'
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'CUDA'
prefs.refresh_devices()
for d in prefs.devices:
    d.use = d.type == 'CUDA'
sc.cycles.device = 'GPU'
sc.cycles.samples = A.samples
sc.cycles.use_denoising = True
try:
    sc.cycles.denoiser = 'OPENIMAGEDENOISE'
    sc.cycles.denoising_use_gpu = True
except Exception:
    pass
sc.cycles.max_bounces = 16
sc.cycles.transparent_max_bounces = 16
sc.cycles_curves.shape = 'RIBBONS'
sc.render.use_persistent_data = True
sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
sc.render.resolution_percentage = A.pct
sc.render.fps = FPS
sc.render.image_settings.file_format = 'PNG'
sc.view_settings.view_transform = 'AgX'
sc.view_settings.exposure = 0.0


def with_nodes(idblock):
    if idblock.node_tree is None:
        idblock.use_nodes = True
    return idblock


def output_node(m):
    out = next((x for x in m.node_tree.nodes if x.type == 'OUTPUT_MATERIAL'), None)
    return out or m.node_tree.nodes.new('ShaderNodeOutputMaterial')


def shader_node(m, ntype, idname):
    x = next((x for x in m.node_tree.nodes if x.type == ntype), None)
    if x is None:
        x = m.node_tree.nodes.new(idname)
        m.node_tree.links.new(x.outputs[0], output_node(m).inputs['Surface'])
    return x


def principled(name, color, rough, metallic=0.0, emission=None, strength=0.0, specular=None):
    m = with_nodes(bpy.data.materials.new(name))
    b = shader_node(m, 'BSDF_PRINCIPLED', 'ShaderNodeBsdfPrincipled')
    b.inputs['Base Color'].default_value = (*color, 1)
    b.inputs['Roughness'].default_value = rough
    b.inputs['Metallic'].default_value = metallic
    if specular is not None:
        b.inputs['Specular IOR Level'].default_value = specular
    if emission is not None:
        b.inputs['Emission Color'].default_value = (*emission, 1)
        b.inputs['Emission Strength'].default_value = strength
    return m


world = with_nodes(bpy.data.worlds.new('World')); sc.world = world
bg = next(x for x in world.node_tree.nodes if x.type == 'BACKGROUND')
bg.inputs['Color'].default_value = (0.006, 0.007, 0.009, 1)

hair_mat = with_nodes(bpy.data.materials.new('Hair'))
for x in list(hair_mat.node_tree.nodes):
    if x.type != 'OUTPUT_MATERIAL':
        hair_mat.node_tree.nodes.remove(x)
h = hair_mat.node_tree.nodes.new('ShaderNodeBsdfHairPrincipled')
h.model, h.parametrization = 'CHIANG', 'MELANIN'
for k, v in {'Melanin': A.melanin, 'Melanin Redness': A.redness, 'Roughness': 0.28, 'Radial Roughness': 0.35,
             'Coat': 0.1, 'Random Color': 0.08, 'Random Roughness': 0.1}.items():
    h.inputs[k].default_value = v
hair_mat.node_tree.links.new(h.outputs[0], output_node(hair_mat).inputs['Surface'])


def mesh_obj(name, verts, faces, mat, smooth_shade=True):
    me = bpy.data.meshes.new(name)
    me.from_pydata(np.asarray(verts).tolist(), [], np.asarray(faces).tolist())
    me.update()
    if smooth_shade:
        me.polygons.foreach_set('use_smooth', np.ones(len(me.polygons), bool))
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me); sc.collection.objects.link(ob)
    return ob


def curves_obj(name, sizes, pos, rad):
    c = bpy.data.hair_curves.new(name)
    c.add_curves(sizes.tolist())
    c.position_data.foreach_set('vector', pos.ravel())
    r = c.attributes.get('radius') or c.attributes.new('radius', 'FLOAT', 'POINT')
    r.data.foreach_set('value', rad)
    c.materials.append(hair_mat)
    ob = bpy.data.objects.new(name, c); sc.collection.objects.link(ob)
    return ob


bust = mesh_obj('Bust', M['bust_v'], M['bust_f'], principled('Clay', (0.30, 0.31, 0.33), 0.5))
mesh_obj('Floor', np.array([[-6, -6, 0], [6, -6, 0], [6, 6, 0], [-6, 6, 0]]), np.array([[0, 1, 2, 3]]),
         principled('Floor', (0.012, 0.013, 0.015), 0.92, specular=0.15), smooth_shade=False)
P1 = load_pos(1)
hair_a = curves_obj('HairOnHead', ci[a_str], P1[a_idx], a_rad)
hair_b = curves_obj('HairTails', b_cnt, P1[b_idx], b_rad)

steel = principled('Steel', (0.85, 0.86, 0.88), 0.18, metallic=1.0)
blade_v = np.array([[0, -0.0045, -0.0012], [0.11, -0.0005, -0.0006], [0.11, 0.0005, -0.0006], [0, 0.0045, -0.0012],
                    [0, -0.0045, 0.0012], [0.11, -0.0005, 0.0006], [0.11, 0.0005, 0.0006], [0, 0.0045, 0.0012]]) - [0.03, 0, 0]
blade_f = np.array([[0, 1, 2, 3], [4, 7, 6, 5], [0, 4, 5, 1], [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 4, 0]])
scissors = bpy.data.objects.new('Scissors', None); sc.collection.objects.link(scissors)
blades = [mesh_obj(f'Blade{i}', blade_v, blade_f, steel, smooth_shade=False) for i in range(2)]
for b in blades:
    b.parent = scissors
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.006, segments=24, ring_count=12)
pivot = bpy.context.active_object; pivot.data.materials.append(steel); pivot.parent = scissors
scissors.scale = (1.6, 1.6, 1.6)

# blade radius per azimuth from where the cut strands cross the line (outermost, smoothed)
pc = P1[np.clip(cut_abs[cutable], 0, None)]
phis = np.arctan2(pc[:, 1], pc[:, 0])
bins = 72
bi = (np.mod(phis - PHI0, 2 * np.pi) / (2 * np.pi) * bins).astype(int) % bins
rr = np.hypot(pc[:, 0], pc[:, 1])
rmax = np.array([np.percentile(rr[bi == j], 97) if (bi == j).any() else np.nan for j in range(bins)])
good = ~np.isnan(rmax); xs = np.arange(bins)
rmax = np.interp(xs, np.r_[xs[good] - bins, xs[good], xs[good] + bins], np.tile(rmax[good], 3))
rmax = np.convolve(np.tile(rmax, 3), np.ones(9) / 9, 'same')[bins:2 * bins] + 0.015


def blade_radius(phi):
    u = ((phi - PHI0) % (2 * math.pi)) / (2 * math.pi) * bins
    i = int(u) % bins
    return float(rmax[i] + (u - int(u)) * (rmax[(i + 1) % bins] - rmax[i]))


glow = principled('Guide', (0.0, 0.0, 0.0), 0.5, emission=(1.0, 0.55, 0.25), strength=6.0)
glow_bsdf = shader_node(glow, 'BSDF_PRINCIPLED', 'ShaderNodeBsdfPrincipled')
cu = bpy.data.curves.new('CutLine', 'CURVE'); cu.dimensions = '3D'
sp = cu.splines.new('POLY')
ring = np.linspace(PHI0, PHI0 + 2 * math.pi, 361)
sp.points.add(len(ring) - 1)
for pt, ph in zip(sp.points, ring):
    r = blade_radius(ph) - 0.004
    x, y = r * math.cos(ph), r * math.sin(ph)
    pt.co = (x, y, zcut(x, y), 1)
cu.bevel_depth = 0.0011
cu.materials.append(glow)
guide = bpy.data.objects.new('CutLine', cu); sc.collection.objects.link(guide)

cam_data = bpy.data.cameras.new('Cam'); cam_data.lens = 50
cam = bpy.data.objects.new('Cam', cam_data); sc.collection.objects.link(cam); sc.camera = cam


def area(name, power, size, color=(1, 1, 1)):
    l = bpy.data.lights.new(name, 'AREA'); l.energy = power; l.size = size; l.color = color
    o = bpy.data.objects.new(name, l); sc.collection.objects.link(o)
    return o


key, rim, fill = area('Key', 16, 0.9, (1.0, 0.97, 0.92)), area('Rim', 22, 0.6, (0.85, 0.92, 1.0)), area('Fill', 4, 1.2)


def aim(ob, loc, target):
    ob.location = loc
    ob.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()


# ---------------------------------------------------------------- per frame
def update(f):
    P = load_pos(f)
    hair_a.data.position_data.foreach_set('vector', P[a_idx].ravel())
    hair_a.data.update_tag()
    bp = P[b_idx]
    after = tcut[b_str] <= f
    bp[b_first[after]] = P[b_post[after]]
    hair_b.data.position_data.foreach_set('vector', bp.ravel())
    hair_b.data.update_tag()

    bust.rotation_euler = (0, 0, float(yaw[f]))
    sweeping = F0 <= f <= F1
    ph = blade_phi(f)
    r = blade_radius(ph) + 0.012
    x, y = r * math.cos(ph), r * math.sin(ph)
    scissors.location = (x, y, zcut(x, y))
    scissors.rotation_euler = (0, 0, ph + math.pi)
    snip = math.radians(14) * abs(math.sin(math.pi * f / 6))
    blades[0].rotation_euler = (0, 0, snip)
    blades[1].rotation_euler = (0, 0, -snip)
    for o in [scissors, pivot] + blades:
        o.hide_render = not sweeping
    cu.bevel_factor_end = smooth((f - F0) / (F1 - F0))
    glow_bsdf.inputs['Emission Strength'].default_value = 6.0 * (1 - smooth((f - F1) / 24))
    guide.hide_render = not (F0 <= f <= F1 + 24)

    # slow camera drift around the front three-quarter view; lights follow the camera
    az = math.radians(-112 + 40 * smooth((f - 1) / (F - 1)))
    dist = 1.75
    target = (0.0, 0.0, ZC + 0.03)
    camloc = (dist * math.cos(az), dist * math.sin(az), ZC + 0.14)
    aim(cam, camloc, target)
    aim(key, (1.2 * math.cos(az - 0.7), 1.2 * math.sin(az - 0.7), ZC + 0.75), target)
    aim(fill, (1.4 * math.cos(az + 0.9), 1.4 * math.sin(az + 0.9), ZC + 0.10), target)
    aim(rim, (1.0 * math.cos(az + math.pi - 0.3), 1.0 * math.sin(az + math.pi - 0.3), ZC + 0.55), target)


frames = []
for part in A.frames.split(','):
    lo, _, hi = part.partition('-')
    frames += list(range(int(lo), int(hi or lo) + 1))
os.makedirs(A.out, exist_ok=True)
for f in frames:
    path = os.path.join(A.out, f'{f:04d}.png')
    if os.path.exists(path) and not A.overwrite:
        continue
    t0 = time.time()
    sc.frame_set(f)
    update(f)
    t1 = time.time()
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    print(f'FRAME_DONE {f} update {t1 - t0:.1f}s render {time.time() - t1:.1f}s', flush=True)
print('RENDER_DONE')
