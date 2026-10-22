"""Render the simulated-haircut demo in Blender 5.2 (Cycles) from haircut_prep.py's .npz.

blender -b --factory-startup --python haircut_render.py -- --data X.npz --out DIR [--frames 1-300]
        [--samples 128] [--pct 100] [--melanin 0.25] [--redness 0.55]
Every frame is computed from the precomputed data alone, so ranges can be rendered in parallel.
"""
import argparse
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector

ap = argparse.ArgumentParser()
ap.add_argument('--data', required=True)
ap.add_argument('--out', required=True)
ap.add_argument('--frames', default='1-300')
ap.add_argument('--samples', type=int, default=128)
ap.add_argument('--pct', type=int, default=100)
ap.add_argument('--melanin', type=float, default=0.35)
ap.add_argument('--redness', type=float, default=0.35)
ap.add_argument('--overwrite', action='store_true')
ap.add_argument('--no-denoise', action='store_true')
A = ap.parse_args(sys.argv[sys.argv.index('--') + 1:])

D = np.load(A.data)
FPS, F, F0, F1, PHI0, ZC, SLOPE, G, FLOOR, THETA_MAX = D['meta']
FPS, F, F0, F1 = int(FPS), int(F), int(F0), int(F1)
off, ci, Pc, tcut = D['off'], D['ci'], D['Pc'], D['tcut']
pos0, rad0 = D['pos'], D['rad']
S, P = len(off) - 1, len(pos0)
sid = np.repeat(np.arange(S, dtype=np.int32), np.diff(off))
kk = (np.arange(P) - off[sid]).astype(np.int32)
cs, cpos0, coff, crad0 = D['cut_strands'], D['cpos'], D['coff'], D['crad']
K, Q = len(cs), len(cpos0)
piece = np.repeat(np.arange(K, dtype=np.int32), np.diff(coff))
cen, vel, axis, omega = D['cen'], D['vel'], D['axis'], D['omega']
land_dt, lift = D['land_dt'], D['lift']
spread, land_floor = D['spread'], D['land_floor']
t_piece = tcut[cs]
v_land = np.where(np.isfinite(land_dt), G * land_dt, 0).astype(np.float32)   # vertical speed when they touch down
jit = np.random.default_rng(3).uniform(0.0004, 0.0022, Q).astype(np.float32)  # thickness of the pile on the floor
rmax = D['rmax']


def smooth(u):
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def blade_phi(f):
    return PHI0 + 2 * math.pi * smooth((f - F0) / (F1 - F0))


def blade_radius(phi):
    u = ((phi - PHI0) % (2 * math.pi)) / (2 * math.pi) * len(rmax)
    i = int(u) % len(rmax)
    return float(rmax[i] + (u - int(u)) * (rmax[(i + 1) % len(rmax)] - rmax[i]))


def zcut(x, y):
    return ZC + SLOPE * y


# ---------------------------------------------------------------- scene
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
sc.cycles.use_denoising = not A.no_denoise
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
sc.frame_start, sc.frame_end = 1, F
sc.view_settings.view_transform = 'AgX'
sc.view_settings.exposure = 0.0


def with_nodes(idblock):
    if idblock.node_tree is None:          # Blender 5.x creates node trees by default; use_nodes is deprecated
        idblock.use_nodes = True
    return idblock


world = with_nodes(bpy.data.worlds.new('World')); sc.world = world
bg = next(n for n in world.node_tree.nodes if n.type == 'BACKGROUND')
bg.inputs['Color'].default_value = (0.006, 0.007, 0.009, 1)
bg.inputs['Strength'].default_value = 1.0


def output_node(m):
    out = next((n for n in m.node_tree.nodes if n.type == 'OUTPUT_MATERIAL'), None)
    return out or m.node_tree.nodes.new('ShaderNodeOutputMaterial')


def shader_node(m, ntype, idname):
    """Find (or create and wire up) the material's surface shader of the given type."""
    n = next((n for n in m.node_tree.nodes if n.type == ntype), None)
    if n is None:
        n = m.node_tree.nodes.new(idname)
        m.node_tree.links.new(n.outputs[0], output_node(m).inputs['Surface'])
    return n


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


def hair_material():
    m = with_nodes(bpy.data.materials.new('Hair'))
    nt = m.node_tree
    for n in list(nt.nodes):
        if n.type != 'OUTPUT_MATERIAL':
            nt.nodes.remove(n)
    h = nt.nodes.new('ShaderNodeBsdfHairPrincipled')
    h.model = 'CHIANG'
    h.parametrization = 'MELANIN'
    h.inputs['Melanin'].default_value = A.melanin
    h.inputs['Melanin Redness'].default_value = A.redness
    h.inputs['Roughness'].default_value = 0.28
    h.inputs['Radial Roughness'].default_value = 0.35
    h.inputs['Coat'].default_value = 0.1
    h.inputs['Random Color'].default_value = 0.08
    h.inputs['Random Roughness'].default_value = 0.1
    nt.links.new(h.outputs[0], output_node(m).inputs['Surface'])
    return m


def mesh_obj(name, verts, faces, mat, smooth_shade=True):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts.tolist() if hasattr(verts, 'tolist') else verts, [], faces.tolist() if hasattr(faces, 'tolist') else faces)
    me.update()
    if smooth_shade:
        me.polygons.foreach_set('use_smooth', np.ones(len(me.polygons), bool))
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me); sc.collection.objects.link(ob)
    return ob


def curves_obj(name, sizes, pos, rad, mat):
    c = bpy.data.hair_curves.new(name)
    c.add_curves(sizes.tolist())
    c.position_data.foreach_set('vector', pos.ravel())
    r = c.attributes.get('radius') or c.attributes.new('radius', 'FLOAT', 'POINT')
    r.data.foreach_set('value', rad)
    c.materials.append(mat)
    ob = bpy.data.objects.new(name, c); sc.collection.objects.link(ob)
    return ob


hair_mat = hair_material()
bust = mesh_obj('Bust', D['bust_v'], D['bust_f'], principled('Clay', (0.30, 0.31, 0.33), 0.5))
floor = mesh_obj('Floor', np.array([[-6, -6, FLOOR], [6, -6, FLOOR], [6, 6, FLOOR], [-6, 6, FLOOR]]), np.array([[0, 1, 2, 3]]),
                 principled('Floor', (0.012, 0.013, 0.015), 0.92, specular=0.15), smooth_shade=False)
hair = curves_obj('Hair', np.diff(off), pos0, rad0, hair_mat)
clips = curves_obj('Clippings', np.diff(coff), cpos0, np.zeros(Q, np.float32), hair_mat)

# scissors: two thin tapered blades meeting at a pivot, in the horizontal cutting plane
steel = principled('Steel', (0.85, 0.86, 0.88), 0.18, metallic=1.0)
blade_v = np.array([[0, -0.0045, -0.0012], [0.11, -0.0005, -0.0006], [0.11, 0.0005, -0.0006], [0, 0.0045, -0.0012],
                    [0, -0.0045, 0.0012], [0.11, -0.0005, 0.0006], [0.11, 0.0005, 0.0006], [0, 0.0045, 0.0012]])
blade_f = np.array([[0, 1, 2, 3], [4, 7, 6, 5], [0, 4, 5, 1], [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 4, 0]])
scissors = bpy.data.objects.new('Scissors', None); sc.collection.objects.link(scissors)
blades = []
for i in range(2):
    b = mesh_obj(f'Blade{i}', blade_v - [0.03, 0, 0], blade_f, steel, smooth_shade=False)
    b.parent = scissors
    blades.append(b)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.006, segments=24, ring_count=12)
pivot = bpy.context.active_object; pivot.data.materials.append(steel); pivot.parent = scissors
scissors.scale = (1.6, 1.6, 1.6)

# glowing guide along the cut line, revealed as the blade advances
glow = principled('Guide', (0.0, 0.0, 0.0), 0.5, emission=(1.0, 0.55, 0.25), strength=6.0)
glow_bsdf = shader_node(glow, 'BSDF_PRINCIPLED', 'ShaderNodeBsdfPrincipled')
cu = bpy.data.curves.new('CutLine', 'CURVE'); cu.dimensions = '3D'
sp = cu.splines.new('POLY')
phis = np.linspace(PHI0, PHI0 + 2 * math.pi, 361)
sp.points.add(len(phis) - 1)
for p, ph in zip(sp.points, phis):
    r = blade_radius(ph) - 0.004
    x, y = r * math.cos(ph), r * math.sin(ph)
    p.co = (x, y, zcut(x, y), 1)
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


def cam_azimuth(f):
    a_in, a_sw0 = math.radians(-110), PHI0 - math.radians(30)
    if f <= F0:
        return a_in + (a_sw0 - a_in) * smooth((f - 1) / (F0 - 1))
    if f <= F1:
        return blade_phi(f) - math.radians(30)
    a_end = a_sw0 + 2 * math.pi
    return a_end + math.radians(35) * smooth((f - F1) / (F - F1))


# ---------------------------------------------------------------- per frame
def update(f):
    # hair: strands the blade has passed lose everything from point ci on
    cutnow = tcut <= f
    m = cutnow[sid] & (kk >= ci[sid])
    pos = pos0.copy(); rad = rad0.copy()
    pos[m] = Pc[sid[m]]
    rad[m] = 0.0
    tip = m & (kk == ci[sid]) & (kk > 0)
    rad[tip] = rad0[np.nonzero(tip)[0] - 1]
    hair.data.position_data.foreach_set('vector', pos.ravel())
    hair.data.attributes['radius'].data.foreach_set('value', rad)
    hair.data.update_tag()

    # clippings: rigid fall from the cut frame until they land
    act = t_piece <= f
    dt = np.clip((f - t_piece) / FPS, 0, land_dt)
    dtp, pa = dt[piece], act[piece]
    th = np.clip(omega[piece] * dtp, -THETA_MAX, THETA_MAX)[:, None]
    kx = axis[piece]
    v = cpos0 - cen[piece]
    v = v * np.cos(th) + np.cross(kx, v) * np.sin(th) + kx * np.sum(kx * v, 1, keepdims=True) * (1 - np.cos(th))
    cp = cen[piece] + v + vel[piece] * dtp[:, None]
    cp[:, 2] -= 0.5 * G * dtp ** 2
    t_rel = (f - t_piece) / FPS
    landed = act & (t_rel >= land_dt)
    cp[:, 2] += np.where(landed, lift, 0)[piece]
    # floor landings: every point keeps falling to the floor, and the piece spreads out as it lies down
    col = (landed & land_floor)[piece]
    after = np.where(landed, t_rel - land_dt, 0)[piece]
    z = cp[:, 2] - np.where(col, v_land[piece] * after + 0.5 * G * after ** 2, 0)
    gnd = FLOOR + jit
    excess = np.where(col, np.maximum(0, gnd - z), 0)
    cp[:, :2] += spread[piece] * (0.35 * np.minimum(excess, 0.25))[:, None]
    cp[:, 2] = np.where(col, np.maximum(z, gnd), z)
    cp = np.where(pa[:, None], cp, cpos0).astype(np.float32)
    clips.data.position_data.foreach_set('vector', cp.ravel())
    clips.data.attributes['radius'].data.foreach_set('value', np.where(pa, crad0, 0).astype(np.float32))
    clips.data.update_tag()

    # scissors and guide
    sweeping = F0 <= f <= F1
    ph = blade_phi(f)
    r = blade_radius(ph) + 0.012
    x, y = r * math.cos(ph), r * math.sin(ph)
    scissors.location = (x, y, zcut(x, y))
    scissors.rotation_euler = (0, 0, ph + math.pi)          # blades point in towards the hair
    snip = math.radians(14) * abs(math.sin(math.pi * f / 6))
    blades[0].rotation_euler = (0, 0, snip)
    blades[1].rotation_euler = (0, 0, -snip)
    for o in [scissors, pivot] + blades:
        o.hide_render = not sweeping
    cu.bevel_factor_end = smooth((f - F0) / (F1 - F0))
    glow_bsdf.inputs['Emission Strength'].default_value = 6.0 * (1 - 0.85 * smooth((f - F1) / 30))
    guide.hide_render = f < F0

    # camera orbit and camera-relative lights
    az = cam_azimuth(f)
    dist = 1.65 + 0.15 * smooth((f - F1) / (F - F1))
    target = (0.0, 0.0, ZC + 0.03)
    camloc = (dist * math.cos(az), dist * math.sin(az), ZC + 0.14)
    aim(cam, camloc, target)
    aim(key, (1.2 * math.cos(az - 0.7), 1.2 * math.sin(az - 0.7), ZC + 0.75), target)
    aim(fill, (1.4 * math.cos(az + 0.9), 1.4 * math.sin(az + 0.9), ZC + 0.10), target)
    aim(rim, (1.0 * math.cos(az + math.pi - 0.3), 1.0 * math.sin(az + math.pi - 0.3), ZC + 0.55), target)


frames = []
for part in A.frames.split(','):                     # "1-300" or "1,120,250" or a mix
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
