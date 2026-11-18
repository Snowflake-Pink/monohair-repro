"""A labelled procedural stubble check, and an adapter for real MonoHair files.

No generated strands are presented as the user's reconstructed hair. A real
MonoHair asset must have a measured/registered transform into head coordinates.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np
import trimesh

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
from anatomical_surface import TriangleSurface
from geometry import sample_texture, vertex_normals, transform_points
from glb_export import write_glb
from rendering import render_mesh, save_rgb, add_label
from viewer import write_viewer

OUT = BASE.parent/'outputs/me_anatomical_head'


def read_monohair(path):
    data = Path(path).read_bytes()
    if len(data)<8:
        raise ValueError('Truncated hair header')
    strands, total = struct.unpack_from('<II', data)
    lengths = np.frombuffer(data, '<u2', count=strands, offset=8).copy()
    if int(lengths.sum())!=total or (lengths<2).any():
        raise ValueError('Invalid MonoHair strand lengths or total count')
    offset = 8+2*strands
    if len(data)!=offset+total*12:
        raise ValueError('Unexpected MonoHair file size')
    points = np.frombuffer(data, '<f4', count=total*3, offset=offset).reshape(-1, 3).copy()
    if not np.isfinite(points).all():
        raise ValueError('Nonfinite strand points')
    return lengths, points


def write_monohair(path, lengths, points):
    with Path(path).open('wb') as stream:
        stream.write(struct.pack('<II', len(lengths), len(points)))
        stream.write(np.asarray(lengths, dtype='<u2').tobytes())
        stream.write(np.asarray(points, dtype='<f4').tobytes())


def sample_roots(head, scalp, count=12000):
    rng = np.random.default_rng(20261111)
    mesh = trimesh.Trimesh(scalp.vertices, scalp.faces, process=False)
    ids = rng.choice(len(scalp.faces), count, p=mesh.area_faces/mesh.area)
    u, v = rng.random((2, count))
    su = np.sqrt(u)
    bary = np.column_stack([1-su, su*(1-v), su*v])
    mapping = np.load(OUT/'source_mapping.npz')
    head_ids = mapping['growth_head_vertex_ids'][scalp.faces[ids]]
    normals = (head.vertex_normals[head_ids]*bary[..., None]).sum(1)
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    roots = (scalp.vertices[scalp.faces[ids]]*bary[..., None]).sum(1)
    return roots, normals, ids, bary


def demo():
    head = trimesh.load(OUT/'head.obj', process=False)
    scalp = trimesh.load(OUT/'scalp.obj', process=False)
    roots, normals, root_faces, root_bary = sample_roots(head, scalp)
    count = len(roots)
    rng = np.random.default_rng(18)
    lengths = rng.uniform(.004, .007, count)
    tips = roots+normals*lengths[:, None]
    # Four-sided tubes are a visibility aid, not a hair appearance reconstruction.
    helper = np.tile([0., 1., 0.], (count, 1))
    helper[abs(normals[:, 1])>.9] = [1., 0., 0.]
    a = np.cross(normals, helper)
    a /= np.linalg.norm(a, axis=1, keepdims=True)
    b = np.cross(normals, a)
    angles = np.arange(4)*np.pi/2
    radius = .000055
    circle = radius*(a[:, None]*np.cos(angles)[None, :, None]+b[:, None]*np.sin(angles)[None, :, None])
    hv = np.concatenate([roots[:, None]+circle, tips[:, None]+circle*.35], axis=1).reshape(-1, 3)
    hf = []
    for i in range(count):
        start = i*8
        for k in range(4):
            j = (k+1)%4
            hf.extend([[start+k, start+j, start+j+4], [start+k, start+j+4, start+k+4]])
        hf.extend([[start+4, start+5, start+6], [start+4, start+6, start+7]])
    hf = np.asarray(hf)
    texture = np.asarray(head.visual.material.image.convert('RGB'))
    h, w = texture.shape[:2]
    atlas = np.concatenate([texture, np.full((h, 16, 3), [27, 24, 22], np.uint8)], axis=1)
    uv = head.visual.uv.copy()
    uv[:, 0] *= (w-1)/(w+15)
    huv = np.tile([(w+8)/(w+15), .5], (len(hv), 1))
    vertices = np.vstack([head.vertices, hv])
    faces = np.vstack([head.faces, hf+len(head.vertices)])
    all_uv = np.vstack([uv, huv])
    extras = dict(purpose='Procedural 4-7 mm stubble CONTACT CHECK ONLY',
                  reconstructed_personal_hair=False, real_monohair_integration=False,
                  strands=count, tube_radius_m=radius)
    write_glb(OUT/'procedural_stubble_check.glb', vertices, faces, all_uv, atlas,
              extras=extras, normals=vertex_normals(vertices, faces))
    np.savez_compressed(OUT/'procedural_roots.npz', roots=roots, normals=normals,
                        scalp_face_ids=root_faces, barycentric=root_bary, tips=tips)
    hair = np.stack([roots, tips], axis=1)
    write_monohair(OUT/'procedural_contact_check.hair', np.full(count, 2), hair.reshape(-1, 3))
    n, recovered = read_monohair(OUT/'procedural_contact_check.hair')
    assert len(n)==count and abs(recovered-hair.reshape(-1, 3)).max()<1e-7
    # Independently query roots/tips against saved head triangles (not the sampler).
    surface = TriangleSurface(head.vertices, head.faces)
    cp, _, _ = surface.nearest(roots[::12])
    root_error = np.linalg.norm(cp-roots[::12], axis=1)
    cp, fid, _ = surface.nearest(tips[::12])
    tip_signed = ((tips[::12]-cp)*head.face_normals[fid]).sum(1)
    report = dict(extras, checked_roots=len(root_error), root_max_distance_m=float(root_error.max()),
                  tested_tip_min_outward_distance_m=float(tip_signed.min()),
                  note='Diagnostic geometry; cannot substitute for a real reconstructed hair asset.')
    assert root_error.max()<1e-7
    assert tip_signed.min()>0, 'Test strand tips penetrate the head'
    (OUT/'hair_contact_check.json').write_text(json.dumps(report, indent=2))
    write_viewer(OUT/'viewer.html',
                 [('head', head.vertices, head.faces, sample_texture(texture, head.visual.uv)),
                  ('stubble', vertices, faces, sample_texture(atlas, all_uv))],
                 model_textures={'head': (texture, head.visual.uv), 'stubble': (atlas, all_uv)},
                 default_model='head', model_labels={'head': '本人头部 · 无发检查',
                                                     'stubble': '程序化短发 · 仅贴合测试，非本人头发重建'},
                 model_normals={'head': head.vertex_normals, 'stubble': vertex_normals(vertices, faces)})
    page = (OUT/'viewer.html').read_text().replace('面部重建 · 课程展示', '本人头部 · 衔接与发根检查')
    page = page.replace('人脸为单目模型估计；完整头部与头皮包含模板先验。',
                        '本人扫描面部＋估计头壳；可切换无发和程序化短发检查。')
    page = page.replace('眼距默认按 63 mm 归一化，仅用于展示比例。纹理来自源照片投影，包含原图光照和眼镜等遮挡物；当前未与真实发丝资产完成对齐。',
                        '短发为程序化贴合测试，非本人头发重建。裸头壳和发际线为估计，尺寸非实测；组员真实发丝仍待配准。')
    (OUT/'viewer.html').write_text(page)
    panels = []
    for label, yaw in [('Front', 0), ('Side', 90), ('Back', 180)]:
        im = render_mesh(vertices-[0, .125, 0], faces, yaw=yaw, size=540,
                         bounds=(np.zeros(3), .30), uv=all_uv, texture=atlas)
        panels.append(add_label(im, label+' - PROCEDURAL TEST'))
        print('Rendered contact', label, flush=True)
    save_rgb(OUT/'procedural_stubble_check.jpg', np.concatenate(panels, axis=1))
    print(json.dumps(report, indent=2), flush=True)


def inspect_real(hair, matrix_path):
    lengths, points = read_monohair(hair)
    matrix = np.asarray(json.loads(Path(matrix_path).read_text()), dtype=float)
    if matrix.shape!=(4, 4) or not np.allclose(matrix[3], [0, 0, 0, 1]):
        raise ValueError('Provide a 4x4 hair-to-exported-head matrix as a JSON array')
    points = transform_points(points, matrix)
    roots = points[np.r_[0, np.cumsum(lengths, dtype=np.int64)[:-1]]]
    scalp = trimesh.load(OUT/'scalp.obj', process=False)
    cp, _, _ = TriangleSurface(scalp.vertices, scalp.faces).nearest(roots)
    errors = np.linalg.norm(roots-cp, axis=1)
    report = dict(input=str(Path(hair).resolve()), strands=len(lengths),
                  root_distance_median_m=float(np.median(errors)),
                  root_distance_p95_m=float(np.quantile(errors, .95)),
                  root_distance_max_m=float(errors.max()),
                  note='Root distance only; visual checks and penetration checks still required.')
    write_monohair(OUT/'team_hair_transformed.hair', lengths, points)
    (OUT/'team_hair_contact.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--hair')
    parser.add_argument('--matrix', help='JSON 4x4 hair coordinates -> exported head coordinates')
    args = parser.parse_args()
    if args.hair:
        if not args.matrix:
            parser.error('--hair requires --matrix; no implicit guess of scale/coordinates')
        inspect_real(args.hair, args.matrix)
    else:
        demo()
