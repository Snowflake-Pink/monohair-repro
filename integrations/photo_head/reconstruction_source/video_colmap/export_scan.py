"""Export the inspected RealityKit scan without replacing its face geometry.

Run with the face-colmap-venv Python. Raw outputs remain in apple_full/.
"""
import json
import sys
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import trimesh
from PIL import Image

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
from geometry import sample_texture, vertex_normals
from glb_export import write_glb
from rendering import render_mesh, add_label, save_rgb
from viewer import write_viewer


def clip_neck(vertices, faces, uv, height=.975):
    """Sutherland-Hodgman clipping with shared UV-preserving edge vertices."""
    points, texcoords, output = list(vertices), list(uv), []
    intersections = {}

    def intersect(a, b):
        key = tuple(sorted((a, b)))
        if key not in intersections:
            t = (height - vertices[a, 1]) / (vertices[b, 1] - vertices[a, 1])
            p = vertices[a] + t * (vertices[b] - vertices[a])
            p[1] = height
            intersections[key] = len(points)
            points.append(p)
            texcoords.append(uv[a] + t * (uv[b] - uv[a]))
        return intersections[key]

    for face in faces:
        # Visually verified disconnected floating fragment, far beside the head.
        if np.mean(vertices[face, 0]) > .5:
            continue
        poly = []
        for a, b in zip(face, np.roll(face, -1)):
            ai, bi = vertices[a, 1] >= height, vertices[b, 1] >= height
            if ai:
                poly.append(a)
            if ai != bi:
                poly.append(intersect(a, b))
        for i in range(1, len(poly)-1):
            output.append([poly[0], poly[i], poly[i+1]])
    f = np.asarray(output)
    used, inv = np.unique(f, return_inverse=True)
    return np.asarray(points)[used], inv.reshape(-1, 3), np.asarray(texcoords)[used]


def cap_neck(vertices, faces, uv, texture):
    """Close only the inspected planar neck cut; do not fill facial features."""
    _, welded = np.unique(np.round(vertices, 9), axis=0, return_inverse=True)
    directed = np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
    physical = np.sort(welded[directed],axis=1)
    _, inverse, counts = np.unique(physical,axis=0,return_inverse=True,return_counts=True)
    boundary = directed[counts[inverse]==1]
    assert np.allclose(vertices[boundary,1],vertices[:,1].min()), 'Unexpected non-neck hole'
    ring = np.unique(boundary)
    rgb = sample_texture(texture,uv[ring])
    median = np.median(rgb,axis=0)
    cap_uv = uv[ring[np.argmin(np.sum((rgb-median)**2,axis=1))]]
    new_v, new_uv, cap_faces = list(vertices), list(uv), []
    center_id = len(new_v)
    new_v.append(vertices[ring].mean(0));new_uv.append(cap_uv)
    duplicate = {}
    for a,b in boundary:
        for i in [a,b]:
            key = welded[i]
            if key not in duplicate:
                duplicate[key] = len(new_v)
                new_v.append(vertices[i]);new_uv.append(cap_uv)
        cap_faces.append([duplicate[welded[b]],duplicate[welded[a]],center_id])
    return np.asarray(new_v),np.concatenate([faces,np.array(cap_faces)]),np.asarray(new_uv),len(cap_faces)


def main():
    out = BASE.parent / 'outputs/me_video_scan'
    out.mkdir(parents=True, exist_ok=True)
    mesh = trimesh.load(BASE/'apple_full/head.obj', force='mesh', process=False)
    texture = np.array(mesh.visual.material.image.convert('RGB'))
    vertices, faces, uv = clip_neck(mesh.vertices, mesh.faces, mesh.visual.uv)
    vertices, faces, uv, cap_count = cap_neck(vertices,faces,uv,texture)
    center = (vertices.min(0)+vertices.max(0))/2
    center[1] = vertices[:, 1].min()
    factor = .28 / np.ptp(vertices[:, 1])
    vertices = (vertices-center)*factor
    normals = vertex_normals(vertices, faces)
    colors = sample_texture(texture, uv)
    Image.fromarray(texture).save(out/'head_texture.png')
    with (out/'head.obj').open('w') as f:
        f.write('# Video photogrammetry; assumed height 0.28m, not measured.\nmtllib head.mtl\no Personal_head_scan\n')
        for v in vertices:
            f.write('v %.8f %.8f %.8f\n' % tuple(v))
        for t in uv:
            f.write('vt %.8f %.8f\n' % tuple(t))
        for n in normals:
            f.write('vn %.8f %.8f %.8f\n' % tuple(n))
        f.write('usemtl Photo\n')
        for face in faces+1:
            f.write('f '+' '.join(f'{i}/{i}/{i}' for i in face)+'\n')
    (out/'head.mtl').write_text('newmtl Photo\nKa 0 0 0\nKd 1 1 1\nKs 0 0 0\nd 1\nillum 1\nmap_Kd head_texture.png\n')
    extras = dict(engine='Apple RealityKit PhotogrammetrySession',
                  inputs='IMG_2982.MOV, IMG_2985.MOV, IMG_2986.MOV',
                  selected_frames=150, submitted_frames=142, registered_cameras=102,
                  scale='assumed 0.28 m head and short neck height, NOT measured',
                  preprocessing='UV-preserving neck crop, isolated fragment removal, planar neck-base cap',
                  geometry='photogrammetry, no face template or Hunyuan generation',
                  limitation='planar artificial neck-base cap; hair surface, not individual strands')
    write_glb(out/'head.glb', vertices, faces, uv, texture, extras=extras, normals=normals)
    write_viewer(out/'viewer.html', [('head',vertices,faces,colors)],
                 model_textures={'head':(texture,uv)}, default_model='head',
                 model_labels={'head':'本人完整头部 · 视频摄影测量'}, model_normals={'head':normals})
    page = (out/'viewer.html').read_text()
    page = page.replace('面部重建 · 课程展示','本人完整头部 · 视频扫描')
    page = page.replace('人脸为单目模型估计；完整头部与头皮包含模板先验。',
                        '三段环绕视频重建，保留真实五官、双耳与后脑照片贴图。')
    page = page.replace('眼距默认按 63 mm 归一化，仅用于展示比例。纹理来自源照片投影，包含原图光照和眼镜等遮挡物；当前未与真实发丝资产完成对齐。',
                        '头及短颈高度暂按 28 cm 缩放，尚未实测。颈底为裁切后的平面封口；头发为表面扫描，头顶有拉伸，非发丝。')
    (out/'viewer.html').write_text(page)
    check = trimesh.Trimesh(vertices, faces, process=False)
    check.merge_vertices(merge_tex=True, merge_norm=True)
    edges, counts = np.unique(np.sort(check.edges,axis=1),axis=0,return_counts=True)
    sources = {x['id']:x for x in json.loads((BASE/'apple_full/sample_sources.json').read_text())}
    poses = json.loads((BASE/'apple_full/poses.json').read_text())
    provenance = Counter(sources[x['id']]['video'] for x in poses)
    manifest = dict(extras, vertices=len(vertices), triangles=len(faces), texture_size=list(texture.shape[:2]),
                    native_to_export_translation=(-center).tolist(), native_to_export_scale=factor,
                    registered_by_video=dict(provenance), open_boundary_edges=int(sum(counts==1)),
                    nonmanifold_edges=int(sum(counts>2)), watertight=bool(check.is_watertight),
                    planar_neck_cap_triangles=cap_count, winding_consistent=bool(check.is_winding_consistent))
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    print(json.dumps(manifest,ensure_ascii=False,indent=2),flush=True)
    panels=[]
    for label,yaw,pitch in [('Front',0,0),('Side L',90,0),('Back',180,0),('Side R',270,0),('Top',0,55),('Nose below',0,-50)]:
        a=np.radians(pitch)
        r=np.array([[1,0,0],[0,np.cos(a),-np.sin(a)],[0,np.sin(a),np.cos(a)]])
        v=(vertices-np.array([0,.14,0]))@r.T
        print('Rendering',label,flush=True)
        im=render_mesh(v,faces,colors,yaw=yaw,size=600,uv=uv,texture=texture)
        save_rgb(out/(label.lower().replace(' ','_')+'.png'),im)
        panels.append(add_label(im,label))
    save_rgb(out/'overview.jpg',np.concatenate([np.concatenate(panels[:3],axis=1),np.concatenate(panels[3:],axis=1)],axis=0))


if __name__ == '__main__':
    main()
