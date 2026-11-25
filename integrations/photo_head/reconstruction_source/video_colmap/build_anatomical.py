"""Anatomical scalp prior, wide-band fairing, and continuous skin appearance.

Keep the actual scan's face/ear triangles and UVs. Only the uncertain joining
band can move; high-confidence features are fixed exactly. All inputs are read-only.
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import trimesh
from PIL import Image
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix, diags, eye
from scipy.sparse.linalg import spsolve

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
from anatomical_surface import RadialHead
from export_bald import write_obj, blend_rim
from geometry import sample_texture, vertex_normals
from glb_export import write_glb
from rendering import render_mesh, save_rgb, add_label
from viewer import write_viewer

OUT = BASE.parent / 'outputs/me_anatomical_head'
WORK = BASE / 'anatomical_work'


def smoothstep(x):
    x = np.clip(x, 0, 1)
    return x*x*(3-2*x)


def fair_band(vertices, faces, target, fixed, attraction):
    # Cotangent curvature with lumped areas is independent of sampling density.
    # A graph-average Laplacian leaves ridges where scan triangles meet dense rings.
    tri = vertices[faces]
    twice_area = np.linalg.norm(np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0]), axis=1)
    mass = np.zeros(len(vertices))
    rows, cols, weights = [], [], []
    for j in range(3):
        a, b, c = faces[:, j], faces[:, (j+1)%3], faces[:, (j+2)%3]
        cot = ((vertices[b]-vertices[a])*(vertices[c]-vertices[a])).sum(1)/np.maximum(twice_area, 1e-14)
        cot = np.clip(cot, -100, 100)*.5
        rows.extend([b, c]); cols.extend([c, b]); weights.extend([cot, cot])
        np.add.at(mass, a, twice_area/6)
    adjacency = coo_matrix((np.concatenate(weights), (np.concatenate(rows), np.concatenate(cols))),
                           shape=(len(vertices), len(vertices))).tocsr()
    lap = diags(np.asarray(adjacency.sum(1)).ravel())-adjacency
    curvature = lap.T@diags(1/np.maximum(mass, 1e-12))@lap
    data_weight = attraction*mass*1e10
    system = (curvature+diags(data_weight)).tocsr()
    rhs = data_weight[:, None]*target
    free = ~fixed
    rhs = rhs[free]-system[free][:, fixed]@vertices[fixed]
    solution = vertices.copy()
    solution[free] = spsolve(system[free][:, free].tocsc(), rhs)
    return solution


def bake_chart(chart_uv, faces, vertex_colors, width=2048, height=4096):
    # A ring chart, continuous at U=0/1, independent of the source texture chart.
    texture = np.empty((height, width, 3), np.uint8)
    texture[:] = np.median(vertex_colors, axis=0).astype(np.uint8)
    xy = chart_uv*np.array([width-1, -(height-1)])+np.array([0, height-1])
    for face in faces:
        tri = xy[face]
        lo = np.maximum(np.floor(tri.min(0)).astype(int), 0)
        hi = np.minimum(np.ceil(tri.max(0)).astype(int), [width-1, height-1])
        a, b, c = tri
        det = (b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(det)<1e-10 or (hi<lo).any():
            continue
        x, y = np.meshgrid(np.arange(lo[0], hi[0]+1), np.arange(lo[1], hi[1]+1))
        aa = ((b[1]-c[1])*(x-c[0])+(c[0]-b[0])*(y-c[1]))/det
        bb = ((c[1]-a[1])*(x-c[0])+(a[0]-c[0])*(y-c[1]))/det
        cc = 1-aa-bb
        ok = (aa>=-1e-6)&(bb>=-1e-6)&(cc>=-1e-6)
        rgb = aa[..., None]*vertex_colors[face[0]]+bb[..., None]*vertex_colors[face[1]]+cc[..., None]*vertex_colors[face[2]]
        texture[lo[1]:hi[1]+1, lo[0]:hi[0]+1][ok] = np.clip(rgb[ok], 0, 255).astype(np.uint8)
    return texture


def unfold_local_scalp(vertices, faces, source_face_count, fixed, origin):
    """Remove tiny inward scalp folds without relaxing the protected face."""
    triangles = vertices[faces[source_face_count:]]
    normals = np.cross(triangles[:, 1]-triangles[:, 0], triangles[:, 2]-triangles[:, 0])
    norm = np.linalg.norm(normals, axis=1)
    normal = normals/np.maximum(norm[:, None], 1e-16)
    centers = triangles.mean(1)
    bad = ((normal*(centers-origin)).sum(1)<-.001)&(centers[:, 1]>.080)
    if not bad.any():
        return vertices
    distance = cKDTree(centers[bad]).query(vertices)[0]
    weight = smoothstep(1-distance/.008)
    weight[fixed] = 0
    e = np.unique(np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1), axis=0)
    e = np.concatenate([e, e[:, ::-1]])
    # Uniform one-ring relaxation is used only on this tiny defective region.
    adjacency = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(len(vertices), len(vertices))).tocsr()
    degree = np.asarray(adjacency.sum(1)).ravel()
    result = vertices.copy()
    for _ in range(60):
        result += .4*weight[:, None]*(adjacency@result/degree[:, None]-result)
    print('Localized scalp fold repair', int(bad.sum()), 'triangles', flush=True)
    return result


def build(case=None):
    OUT=case['output'] if case else BASE.parent/'outputs/me_anatomical_head'
    WORK=case['work'] if case else BASE/'anatomical_work'
    semantic=case['semantic'] if case else BASE/'bald_work'
    seed_dir=case['seed'] if case else OUT.parent/'me_video_bald'
    frame=case['frame'] if case else None
    scale=frame['scale'] if case else 1.
    def Y(value):return frame['eye_y']+(value-.125)*scale if frame else value
    def Z(value):return frame['nose_z']+(value-.11)*scale if frame else value
    OUT.mkdir(exist_ok=True)
    scan = trimesh.load(case['scan'] if case else OUT.parent/'me_video_scan/head.obj', process=False)
    source_v, source_f = np.asarray(scan.vertices), np.asarray(scan.faces)
    source_uv = np.asarray(scan.visual.uv)
    source_texture = np.asarray(scan.visual.material.image.convert('RGB'))
    seed = trimesh.load(seed_dir/'head.obj', process=False)
    vertices, faces, uv = np.asarray(seed.vertices).copy(), np.asarray(seed.faces), np.asarray(seed.visual.uv).copy()
    mapping = np.load(seed_dir/'source_mapping.npz')
    nv, nf = int(mapping['scalp_vertex_start']), int(mapping['scalp_face_start'])
    source_ids, source_faces = mapping['source_vertex_ids'], mapping['source_face_ids']
    chart_uv = uv[nv:].copy()
    chart_uv[:, 0] = (chart_uv[:, 0]*6143-4096)/2047
    physical, first, inverse = np.unique(np.round(vertices, 9), axis=0, return_index=True, return_inverse=True)
    physical = vertices[first].copy()
    pf = inverse[faces]
    boundary_ids = inverse[nv:nv+len(mapping['boundary_original_physical_ids'])]
    # Patch has N+1 UV seam vertices; first N are the boundary ring.
    boundary = physical[boundary_ids]
    distance = cKDTree(boundary).query(physical)[0]
    fit = np.load(WORK/'template_fit.npz')
    matrix = fit['matrix']
    origin = np.array([0, 1.54, -.04])@matrix[:3, :3].T+matrix[:3, 3]
    template_v, template_f = fit['vertices'], fit['faces']
    # One Loop subdivision gives a smooth anatomical prior rather than flat triangles.
    template_v, template_f = trimesh.remesh.subdivide_loop(template_v, template_f, iterations=1)
    radial = RadialHead(template_v, template_f, origin)
    target = physical.copy()
    scalp = np.zeros(len(physical), bool)
    scalp[inverse[nv:]] = True
    print('Projecting anatomical scalp', int(scalp.sum()), flush=True)
    reference = radial.project(physical[scalp])
    far = np.linalg.norm(reference-physical[scalp], axis=1)>.030
    if far.any():
        reference[far] = radial.surface.nearest(physical[scalp][far])[0]
    target[scalp] = reference
    votes = np.load(semantic/'semantic_votes.npy')
    labels = votes.argmax(1)
    conf = votes.max(1)/np.maximum(votes.sum(1), 1)
    centers = source_v[source_f].mean(1)
    # Freeze the identity-bearing scan and ear anatomy, including brows.
    landmarks = fit['scan_landmarks']
    brow = landmarks[17:27]
    # Semantic masks confuse hanging hair with brows. Restrict brow protection
    # to the detected anatomical brow curves, not all pixels labelled eyebrow.
    brow_distance = np.full(len(centers), np.inf)
    for curve in [brow[:5, :2], brow[5:, :2]]:
        for a, b in zip(curve[:-1], curve[1:]):
            t = np.clip(((centers[:, :2]-a)*(b-a)).sum(1)/np.sum((b-a)**2), 0, 1)
            brow_distance = np.minimum(brow_distance, np.linalg.norm(centers[:, :2]-a-t[:, None]*(b-a), axis=1))
    brow_feature = np.isin(labels, [2, 3])&(brow_distance<.0065)
    features = (np.isin(labels, [4, 5, 7, 8, 10, 11, 12, 13])|brow_feature)&(conf>.55)&(centers[:, 1]<Y(.168))
    # Brows retain their photographed texture; their raised scan fringe can be
    # faired. Fixing those vertices would freeze the very forehead folds to fix.
    geometry_features = features&(~np.isin(labels, [2, 3])|(brow_distance<.0035))
    scan_feature = np.zeros(len(source_v), bool)
    scan_feature[np.unique(source_f[geometry_features])] = True
    if case:scan_feature|=case['identity']
    protected = np.zeros(len(physical), bool)
    protected[inverse[:nv][scan_feature[source_ids]]] = True
    ear_faces = np.isin(labels, [7, 8])&(conf>.35)&(centers[:, 1]<Y(.16))
    ear_points = source_v[np.unique(source_f[ear_faces])]
    if len(ear_points):
        protected |= (cKDTree(ear_points).query(physical)[0]<.003*scale)&(abs(physical[:, 0]-(frame['mid_x'] if frame else 0))>.06*scale)&(physical[:, 2]<Z(.075))
    # Let the outermost ear/skin join unfold; a fixed cut through the ear rim
    # otherwise forces a folded cap, even with a smooth crown and forehead.
    protected &= distance>.004
    if case:
        # Current identity observations remain immutable even immediately at a seam.
        protected[inverse[:nv][case['identity'][source_ids]]]=True
    scan_vertices = np.zeros(len(physical), bool)
    scan_vertices[inverse[:nv]] = True
    fixed = scan_vertices&((distance>(.026 if case else .022)*scale)|protected|(physical[:, 1]<Y(.018)))
    fixed |= scan_vertices&(physical[:, 2]>Z(.065))&(physical[:, 1]<Y(.135))
    # Data anchors fade across 22 mm of scan and 25 mm of new scalp.
    attraction = np.zeros(len(physical))
    attraction[scalp] = .006*smoothstep(distance[scalp]/.030)**4
    attraction[scan_vertices&~fixed] = .00002
    attraction[fixed] = 1
    target[fixed] = physical[fixed]
    print('Fairing transition; fixed scan vertices', int(fixed.sum()), flush=True)
    adjusted = fair_band(physical, pf, target, fixed, attraction)
    adjusted = unfold_local_scalp(adjusted, pf, nf, fixed, origin)
    vertices = adjusted[inverse]
    norms = vertex_normals(adjusted, pf)[inverse]
    # Clean skin, avoiding hair shadow, eyes, brows, lips and ears.
    color = sample_texture(source_texture, source_uv[source_f].mean(1))
    clean = np.isin(labels, [1, 14])&(conf>.5)&(color[:, 0]>185)&(color[:, 0]>color[:, 2]+5)
    clean &= np.isin(np.arange(len(source_f)), source_faces)
    if case:
        clean=np.isin(labels,[1,14])&(conf>.5)&np.isin(np.arange(len(source_f)),source_faces)
        if clean.sum()<48:raise ValueError('Insufficient photographed skin for natural scalp transition')
        brightness=color.mean(1);lo,hi=np.quantile(brightness[clean],[.12,.98])
        clean&=(brightness>=lo)&(brightness<=hi)
    cheek = clean&(centers[:, 1]>Y(.065))&(centers[:, 1]<Y(.125))&(centers[:, 2]>Z(.075))
    crown = np.median(color[cheek if cheek.any() else clean], axis=0)
    ct = cKDTree(centers[clean])

    def skin_field(points):
        dd, ii = ct.query(points, k=min(48,int(clean.sum())))
        ww = 1/(dd+.006)**2
        cc = (color[clean][ii]*ww[..., None]).sum(1)/ww.sum(1)[:, None]
        # Forehead/upper scalp share neutral cheek skin brightness, not hair shadow.
        upper = smoothstep((points[:, 1]-Y(.115))/(.070*scale))
        front = smoothstep((points[:, 2]-Z(.00))/(.07*scale))
        mix = upper*(.60+.30*front)
        return cc*(1-mix[:, None])+crown*mix[:, None]

    patch_colors = skin_field(vertices[nv:])
    skin = bake_chart(chart_uv, faces[nf:]-nv, patch_colors)
    bd = cKDTree(boundary).query(source_v)[0]
    alpha = smoothstep(1-bd/.024)
    # Protect all feature chart islands; geometry blending never paints over identity.
    alpha[scan_feature] = 0
    alpha[(source_v[:, 2]>Z(.06))&(source_v[:, 1]<Y(.132))] = 0
    target_color = skin_field(vertices[:nv])
    source_targets = np.zeros_like(source_v)
    source_targets[source_ids] = target_color
    repaired = blend_rim(source_texture, source_v, source_f[source_faces], source_uv,
                         alpha, source_targets)
    feature_mask = np.zeros(source_texture.shape[:2], np.uint8)
    xy = np.column_stack([source_uv[:, 0]*4095, (1-source_uv[:, 1])*4095]).round().astype(np.int32)
    if case:features|=case['identity'][source_f].any(1)
    for face in source_f[features]:
        cv2.fillConvexPoly(feature_mask, xy[face], 1)
    core = fixed[inverse[:nv]]&(source_v[source_ids, 2]>Z(.065))&(source_v[source_ids, 1]<Y(.132))
    for pixel in xy[source_ids[core]]:
        cv2.circle(feature_mask, tuple(pixel), 2, 1, -1)
    feature_mask = cv2.dilate(feature_mask, np.ones((5, 5), np.uint8))>0
    repaired[feature_mask] = source_texture[feature_mask]
    atlas = np.concatenate([repaired, skin], axis=1)
    Image.fromarray(atlas).save(OUT/'head_texture.png')
    write_obj(OUT/'head.obj', vertices, faces, uv, norms)
    (OUT/'head.mtl').write_text('newmtl Skin\nKa 0 0 0\nKd 1 1 1\nKs 0 0 0\nd 1\nillum 1\nmap_Kd head_texture.png\n')
    extras = dict(method='MonoHair anatomical head prior + scan face + wide-band biharmonic fairing',
                  source='me_video_scan/head.obj', template='assets/head_template.obj',
                  scalp='estimated, not measured bare scalp',
                  face='original scan triangles and UV; protected feature positions unchanged',
                  transition_band_m=.022, texture_band_m=.024,
                  scale='inherited assumed scale, NOT measured', hair_integration='not verified with team hair asset')
    if case:
        extras.update(source='scan/head.obj',template='shared anatomical prior; fitted to this subject',
                      transition_band_m=.026*scale,job_root_id=case['root'].name,
                      protected_identity_vertices=int(case['identity'].sum()))
    write_glb(OUT/'head.glb', vertices, faces, uv, atlas, extras=extras, normals=norms)
    # Growth scalp excludes reconstructed forehead and lower sideburn/ear skin.
    patch_v = vertices[nv:]
    pfaces = faces[nf:]-nv
    local = (patch_v-matrix[:3, 3])@np.linalg.inv(matrix[:3, :3]).T
    # Estimate natural hairline in the template frame, higher anteriorly.
    frontness = smoothstep((local[:, 2]+.040)/.080)
    hairline = 1.475 + .105*frontness
    growth = (local[:, 1]-hairline)[pfaces].mean(1)>.002
    used, inv = np.unique(pfaces[growth], return_inverse=True)
    sf = inv.reshape(-1, 3)
    write_obj(OUT/'scalp.obj', patch_v[used], sf, uv[nv:][used], norms[nv:][used])
    write_glb(OUT/'scalp.glb', patch_v[used], sf, uv[nv:][used], atlas,
              extras=dict(extras, purpose='estimated growth surface; forehead excluded'), normals=norms[nv:][used])
    np.savez_compressed(OUT/'source_mapping.npz', source_vertex_ids=source_ids,
                        source_face_ids=source_faces, scalp_vertex_start=nv, scalp_face_start=nf,
                        source_vertex_displacement=vertices[:nv]-source_v[source_ids],
                        fixed_source_vertices=fixed[inverse[:nv]],
                        growth_head_vertex_ids=used+nv, growth_head_face_ids=np.flatnonzero(growth)+nf,
                        physical_vertices=adjusted, physical_faces=pf,
                        boundary_physical_ids=boundary_ids, boundary_distance=distance,
                        vertex_to_physical=inverse)
    mesh = trimesh.Trimesh(adjusted, pf, process=False)
    delta = np.linalg.norm(vertices[:nv]-source_v[source_ids], axis=1)
    report = dict(extras, vertices=len(vertices), triangles=len(faces),
                  fixed_scan_vertices=int(fixed[inverse[:nv]].sum()),
                  moved_scan_vertices=int((delta>1e-9).sum()), max_transition_displacement_m=float(delta.max()),
                  template_anchor_rmse_m=json.loads((WORK/'fit.json').read_text())['anchor_rmse_m'],
                  open_neck_radial_fallbacks=radial.open_neck_fallbacks,
                  growth_vertices=len(used), growth_triangles=len(sf),
                  watertight=bool(mesh.is_watertight), winding_consistent=bool(mesh.is_winding_consistent),
                  skin_color_reference_rgb=crown.tolist())
    (OUT/'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    colors = sample_texture(atlas, uv)
    write_viewer(OUT/'viewer.html', [('head', vertices, faces, colors)],
                 model_textures={'head': (atlas, uv)}, default_model='head',
                 model_labels={'head': '本人头部 · 解剖头壳与连续过渡'}, model_normals={'head': norms})
    page = (OUT/'viewer.html').read_text().replace('面部重建 · 课程展示', '本人头部 · 衔接修复')
    page = page.replace('人脸为单目模型估计；完整头部与头皮包含模板先验。',
                        '本人视频扫描面部，结合解剖头壳补全与宽带衔接。')
    page = page.replace('眼距默认按 63 mm 归一化，仅用于展示比例。纹理来自源照片投影，包含原图光照和眼镜等遮挡物；当前未与真实发丝资产完成对齐。',
                        '五官采用扫描数据；头皮为估计补全，尺寸非实测。生发区域已排除额头，尚待组员真实发丝配准。')
    (OUT/'viewer.html').write_text(page)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    np.savez_compressed(WORK/'render_data.npz', vertices=vertices, faces=faces, uv=uv)
    return vertices, faces, uv, atlas


def render(v, f, uv, atlas, size=540):
    for clay in [True, False]:
        panels = []
        for label, yaw, pitch in [('Front', 0, 0), ('Side L', 90, 0), ('Back', 180, 0),
                                  ('Side R', 270, 0), ('Top', 0, 55), ('Below', 0, -40)]:
            a = np.radians(pitch)
            rotation = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
            p = (v-[0, .125, 0])@rotation.T
            im = render_mesh(p, f, yaw=yaw, size=size, clay=clay, uv=uv, texture=atlas,
                             bounds=(np.zeros(3), .30))
            suffix = '_clay' if clay else ''
            save_rgb(OUT/(label.lower().replace(' ', '_')+suffix+'.png'), im)
            panels.append(add_label(im, label))
            print('Rendered', label, 'clay' if clay else 'texture', flush=True)
        grid = np.concatenate([np.concatenate(panels[:3], axis=1), np.concatenate(panels[3:], axis=1)])
        save_rgb(OUT/('overview_clay.jpg' if clay else 'overview.jpg'), grid)


if __name__ == '__main__':
    if '--render-only' in sys.argv:
        m = trimesh.load(OUT/'head.obj', process=False)
        render(m.vertices, m.faces, m.visual.uv, np.asarray(m.visual.material.image.convert('RGB')))
    else:
        data = build()
        if '--render' in sys.argv:
            render(*data)
