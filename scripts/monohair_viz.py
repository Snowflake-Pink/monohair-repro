#!/usr/bin/env python
"""Visualize MonoHair results for one case.

Writes into --out:
  turntable_<label>_<style>_<yaw>.png   shaded / orientation-coloured strands on the bust, orbit views
  inputview_<view>.png                  input frame | ours | authors (MonoHair's own renderer and cameras)
  web/<label>.bin, web/bust.bin, web/manifest.json   compact bundle for the three.js viewer
  compare.json                          strand counts and ours-vs-authors geometric agreement

Run from the MonoHair repo root (it imports Utils.*), e.g.
  python /data/src/monohair_scripts/monohair_viz.py --case_root data/big_wavy1 \
      --hair ours=data/big_wavy1/output/10-16/full/connected_strands.hair \
      --hair authors=data/big_wavy1/output_authors/10-16/full/connected_strands.hair --out viz/big_wavy1
"""
import argparse
import json
import os
import struct
import sys

import cv2
import moderngl
import numpy as np
import trimesh
from scipy.spatial import cKDTree


def load_hair(path):
    with open(path, 'rb') as f:
        n, npts = struct.unpack('II', f.read(8))
        seg = np.frombuffer(f.read(2 * n), dtype='<u2').astype(np.int64)
        pts = np.frombuffer(f.read(12 * npts), dtype='<f4').reshape(-1, 3).astype(np.float64)
    off = np.concatenate([[0], np.cumsum(seg)])
    return pts, off


def strands_list(pts, off):
    return [pts[off[i]:off[i + 1]] for i in range(len(off) - 1) if off[i + 1] - off[i] >= 2]


def segments(pts, off):
    """Line-segment endpoints, tangents and strand ids, skipping the joins between consecutive strands."""
    keep = np.ones(len(pts) - 1, bool)
    keep[off[1:-1] - 1] = False
    sid = np.repeat(np.arange(len(off) - 1), np.diff(off))[:-1][keep]
    a, b = pts[:-1][keep], pts[1:][keep]
    return a, b, b - a, sid


def look_at(eye, center, up=(0, 1, 0)):
    f = center - eye
    f /= np.linalg.norm(f)
    s = np.cross(f, up)
    s /= np.linalg.norm(s)
    u = np.cross(s, f)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = s, u, -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


def perspective(fovy_deg, aspect, near, far):
    t = 1.0 / np.tan(np.radians(fovy_deg) / 2)
    m = np.zeros((4, 4))
    m[0, 0], m[1, 1] = t / aspect, t
    m[2, 2], m[2, 3] = (far + near) / (near - far), 2 * far * near / (near - far)
    m[3, 2] = -1
    return m


STRAND_VS = '''
#version 330
uniform mat4 mvp;
in vec3 pos; in vec3 tan; in float jit;
out vec3 T; out vec3 P; out float J;
void main(){ T = tan; P = pos; J = jit; gl_Position = mvp * vec4(pos, 1.0); }
'''
STRAND_FS = '''
#version 330
uniform vec3 eye; uniform vec3 light; uniform vec3 base; uniform int style;
in vec3 T; in vec3 P; in float J;
out vec4 color;
void main(){
  vec3 t = normalize(T);
  if (style == 1) { color = vec4(0.5 + 0.5 * t, 1.0); return; }      // root->tip direction as RGB
  vec3 L = normalize(light); vec3 V = normalize(eye - P); vec3 H = normalize(L + V);
  float tl = dot(t, L), th = dot(t, H);
  float diff = sqrt(max(0.0, 1.0 - tl * tl));
  float spec = pow(sqrt(max(0.0, 1.0 - th * th)), 60.0);
  color = vec4(base * J * (0.30 + 0.70 * diff) + vec3(0.22) * spec, 1.0);
}
'''
MESH_VS = '''
#version 330
uniform mat4 mvp;
in vec3 pos; in vec3 nrm;
out vec3 N;
void main(){ N = nrm; gl_Position = mvp * vec4(pos, 1.0); }
'''
MESH_FS = '''
#version 330
uniform vec3 light;
in vec3 N; out vec4 color;
void main(){ float d = abs(dot(normalize(N), normalize(light))); color = vec4(vec3(0.78, 0.76, 0.74) * (0.35 + 0.65 * d), 1.0); }
'''


class Turntable:
    def __init__(self, size=900, ss=2):
        self.size, self.ss = size, ss
        self.ctx = moderngl.create_context(standalone=True, backend='egl', libgl='libGL.so.1', libegl='libEGL.so.1')
        W = size * ss
        self.fbo = self.ctx.framebuffer(self.ctx.renderbuffer((W, W), 4), self.ctx.depth_renderbuffer((W, W)))
        self.sprog = self.ctx.program(vertex_shader=STRAND_VS, fragment_shader=STRAND_FS)
        self.mprog = self.ctx.program(vertex_shader=MESH_VS, fragment_shader=MESH_FS)
        print('GL renderer:', self.ctx.info['GL_RENDERER'])

    def set_mesh(self, verts, faces):
        m = trimesh.Trimesh(verts, faces, process=False)
        data = np.hstack([m.vertices, m.vertex_normals]).astype('f4')
        self.mvao = self.ctx.vertex_array(self.mprog, [(self.ctx.buffer(data), '3f 3f', 'pos', 'nrm')],
                                          self.ctx.buffer(np.asarray(faces, 'u4')))

    def set_hair(self, pts, off, seed=0):
        a, b, t, sid = segments(pts, off)
        jit = np.random.default_rng(seed).uniform(0.75, 1.15, len(off) - 1)[sid]
        v = np.empty((2 * len(a), 7), 'f4')
        v[0::2, :3], v[1::2, :3] = a, b
        v[0::2, 3:6] = v[1::2, 3:6] = t
        v[0::2, 6] = v[1::2, 6] = jit
        self.svao = self.ctx.vertex_array(self.sprog, [(self.ctx.buffer(v), '3f 3f 1f', 'pos', 'tan', 'jit')])

    def render(self, center, radius, yaw_deg, style, pitch_deg=8.0, base=(0.42, 0.27, 0.16)):
        fov = 24.0
        dist = radius / np.sin(np.radians(fov / 2)) * 1.02
        yaw, pitch = np.radians(yaw_deg), np.radians(pitch_deg)
        eye = center + dist * np.array([np.sin(yaw) * np.cos(pitch), np.sin(pitch), np.cos(yaw) * np.cos(pitch)])
        mvp = perspective(fov, 1.0, dist * 0.05, dist * 4) @ look_at(eye, center)
        light = (eye - center) / dist + np.array([0.3, 0.6, 0.0])
        self.fbo.use()
        self.ctx.enable(moderngl.DEPTH_TEST)
        self.fbo.clear(0.0, 0.0, 0.0, 0.0)
        for prog in (self.sprog, self.mprog):
            prog['mvp'].write(mvp.T.astype('f4').tobytes())
            prog['light'].value = tuple(light)
        self.sprog['eye'].value = tuple(eye)
        self.sprog['base'].value = base
        self.sprog['style'].value = style
        self.mvao.render(moderngl.TRIANGLES)
        self.svao.render(moderngl.LINES)
        W = self.size * self.ss
        # transparent background so the renders sit on either page theme; downsample premultiplied, then unpremultiply
        img = np.frombuffer(self.fbo.read(components=4), np.uint8).reshape(W, W, 4)[::-1].astype(np.float32)
        img[..., :3] *= img[..., 3:] / 255
        img = cv2.resize(img, (self.size, self.size), interpolation=cv2.INTER_AREA)
        img[..., :3] /= np.maximum(img[..., 3:], 1e-3) / 255
        return np.clip(img, 0, 255).astype(np.uint8)


def resample(strand, step, max_pts):
    d = np.linalg.norm(np.diff(strand, axis=0), axis=1)
    s = np.concatenate([[0], np.cumsum(d)])
    n = int(np.clip(np.ceil(s[-1] / step) + 1, 2, max_pts))
    q = np.linspace(0, s[-1], n)
    return np.stack([np.interp(q, s, strand[:, k]) for k in range(3)], 1)


def export_web(hairs, verts, faces, out, n_strands=12000, step=0.003, max_pts=48):
    os.makedirs(out, exist_ok=True)
    allp = np.concatenate([p for p, _ in hairs.values()] + [verts])
    lo, hi = allp.min(0), allp.max(0)
    q = lambda x: np.round((x - lo) / (hi - lo) * 65535).astype('<u2')
    man = {'bbox_min': lo.tolist(), 'bbox_max': hi.tolist(), 'hairs': {}}
    for label, (pts, off) in hairs.items():
        ss = strands_list(pts, off)
        idx = np.random.default_rng(0).permutation(len(ss))[:n_strands]
        rs = [resample(ss[i], step, max_pts) for i in sorted(idx)]
        cnt = np.array([len(r) for r in rs], '<u2')
        with open(os.path.join(out, f'{label}.bin'), 'wb') as f:
            f.write(cnt.tobytes())
            f.write(q(np.concatenate(rs)).tobytes())
        man['hairs'][label] = {'file': f'{label}.bin', 'strands': len(rs), 'points': int(cnt.sum()),
                               'total_strands': len(ss), 'total_points': int(len(pts))}
    m = trimesh.Trimesh(verts, faces, process=True)
    with open(os.path.join(out, 'bust.bin'), 'wb') as f:
        f.write(q(np.asarray(m.vertices)).tobytes())
        f.write(np.asarray(m.faces, '<u4').tobytes())
    man['bust'] = {'file': 'bust.bin', 'vertices': len(m.vertices), 'faces': len(m.faces)}
    json.dump(man, open(os.path.join(out, 'manifest.json'), 'w'), indent=1)
    return man


def compare(h_ours, h_ref, n=300000):
    def sample(pts, off):
        a, b, t, _ = segments(pts, off)
        i = np.random.default_rng(0).integers(0, len(a), min(n, len(a)))
        u = np.random.default_rng(1).random((len(i), 1))
        return a[i] + u * t[i], t[i] / (np.linalg.norm(t[i], axis=1, keepdims=True) + 1e-12)
    po, to = sample(*h_ours)
    pr, tr = sample(*h_ref)
    d_or, j_or = cKDTree(pr).query(po)
    d_ro, _ = cKDTree(po).query(pr)
    cos = np.abs(np.sum(to * tr[j_or], 1))
    return {'chamfer_mm': float(1000 * (d_or.mean() + d_ro.mean()) / 2),
            'ours_to_ref_mm': float(1000 * d_or.mean()), 'ref_to_ours_mm': float(1000 * d_ro.mean()),
            'ours_within_5mm': float((d_or < 0.005).mean()), 'ref_within_5mm': float((d_ro < 0.005).mean()),
            'orientation_abs_cos_mean': float(cos.mean()),
            'orientation_within_15deg': float((cos > np.cos(np.radians(15))).mean())}


def input_views(case_root, hairs, verts, faces, bust_to_origin, out, n_views=3):
    from Utils.Camera_utils import load_cam, parsing_camera
    from Utils.Render_utils import Renderer, StrandsObj, BustObj
    img_dir = os.path.join(case_root, 'capture_images')
    cams = parsing_camera(load_cam(os.path.join(case_root, 'ours/cam_params.json')), img_dir)
    names = sorted(cams)
    pick = [names[int(i)] for i in np.linspace(0, len(names) - 1, n_views + 1)[:-1]]
    first = cv2.imread(os.path.join(img_dir, pick[0] + '.png'))
    H, W = first.shape[:2]
    R = Renderer({k: cams[k] for k in pick}, Width=W, Height=H, Headless=True)
    bust = BustObj(verts + bust_to_origin, faces, R.ctx)
    R.add_mesh(bust)
    bust.set_depthOption(1)  # bust drawn black so it only occludes
    objs = {}
    for label, (pts, off) in hairs.items():
        objs[label] = StrandsObj([s + bust_to_origin for s in strands_list(pts, off)], R.ctx)
        objs[label].makeContext()
        objs[label].set_colorOption(1)
    saved = []
    for v in pick:
        img = cv2.imread(os.path.join(img_dir, v + '.png'))
        panels = [img]
        for label, obj in objs.items():
            R.meshes = [bust, obj]
            R.draw(cams[v], clear_color=[0., 0., 0.])
            col = (np.clip(R.ReadBuffer(), 0, 1)[..., ::-1] * 255).astype(np.uint8)
            hair = col.max(-1) > 8
            comp = (img * 0.35).astype(np.uint8)
            comp[hair] = col[hair]
            cv2.putText(comp, label, (30, 80), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (255, 255, 255), 4)
            panels.append(comp)
        strip = np.hstack(panels)
        scale = 1600 / strip.shape[1]
        p = os.path.join(out, f'inputview_{v}.jpg')
        cv2.imwrite(p, cv2.resize(strip, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA),
                    [cv2.IMWRITE_JPEG_QUALITY, 85])
        saved.append(p)
    return saved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--case_root', required=True)
    ap.add_argument('--hair', action='append', required=True, help='label=path/to/connected_strands.hair')
    ap.add_argument('--bust', default='ours/bust_long_tsfm.obj')
    ap.add_argument('--bust_to_origin', default='0.006,-1.644,0.010')
    ap.add_argument('--out', required=True)
    ap.add_argument('--yaws', default='0,45,90,180,270,315')
    ap.add_argument('--hair_color', default='0.42,0.27,0.16', help='linear-ish RGB base colour for shaded renders')
    a = ap.parse_args()
    sys.path.insert(0, os.getcwd())
    os.makedirs(a.out, exist_ok=True)

    hairs = {}
    for h in a.hair:
        label, path = h.split('=', 1)
        hairs[label] = load_hair(path)
        print(label, path, 'strands', len(hairs[label][1]) - 1, 'points', len(hairs[label][0]))
    mesh = trimesh.load(os.path.join(a.case_root, a.bust), process=False, force='mesh')
    verts, faces = np.asarray(mesh.vertices, np.float64), np.asarray(mesh.faces)
    b2o = np.array([float(x) for x in a.bust_to_origin.split(',')])

    report = {k: {'strands': int(len(o) - 1), 'points': int(len(p))} for k, (p, o) in hairs.items()}
    labels = list(hairs)
    if len(labels) >= 2:
        report['ours_vs_' + labels[1]] = compare(hairs[labels[0]], hairs[labels[1]])
        print(json.dumps(report, indent=1))

    allp = np.concatenate([p for p, _ in hairs.values()])
    lo, hi = np.percentile(allp, 0.2, 0), np.percentile(allp, 99.8, 0)
    center, radius = (lo + hi) / 2, np.linalg.norm(hi - lo) / 2 * 0.9
    tt = Turntable()
    base = tuple(float(x) for x in a.hair_color.split(','))
    tt.set_mesh(verts, faces)
    for label, (pts, off) in hairs.items():
        tt.set_hair(pts, off)
        for yaw in [float(y) for y in a.yaws.split(',')]:
            for style, sname in ((0, 'shaded'), (1, 'orient')):
                rgba = tt.render(center, radius, yaw, style, base=base)
                cv2.imwrite(os.path.join(a.out, f'turntable_{label}_{sname}_{int(yaw):03d}.webp'),
                            rgba[..., [2, 1, 0, 3]], [cv2.IMWRITE_WEBP_QUALITY, 90])
    try:
        report['input_views'] = input_views(a.case_root, hairs, verts, faces, b2o, a.out)
    except Exception as e:  # overlays are a nicety; never lose the rest of the outputs over them
        print('input-view overlay failed:', repr(e))
        report['input_views_error'] = repr(e)
    report['web'] = export_web(hairs, verts, faces, os.path.join(a.out, 'web'))
    json.dump(report, open(os.path.join(a.out, 'compare.json'), 'w'), indent=1)
    print('VIZ_DONE', a.out)


if __name__ == '__main__':
    main()
