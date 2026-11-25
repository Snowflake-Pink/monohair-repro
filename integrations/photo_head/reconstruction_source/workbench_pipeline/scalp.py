"""Fresh-subject anatomy and protection shared by parameterized scalp stages."""
import json
from pathlib import Path
import sys

import numpy as np
from scipy.spatial import cKDTree


def anatomical_frame(landmarks):
    lm = np.asarray(landmarks, float)
    if lm.shape != (68, 3) or not np.isfinite(lm).all():
        raise ValueError('无效的当前人物关键点')
    left, right = lm[36:42].mean(0), lm[42:48].mean(0)
    distance = float(np.linalg.norm(left-right))
    if not .035 < distance < .1:
        raise ValueError(f'当前人物眼距异常：{distance:.4f}m，请检查扫描朝向和裁切')
    center = (left+right)/2
    return dict(lm=lm, scale=distance/.063, eye_y=float(center[1]), mid_x=float(center[0]), nose_z=float(lm[30, 2]))


def protected_vertices(vertices, faces, votes, frame):
    v, f, lm = np.asarray(vertices), np.asarray(faces), frame['lm']
    labels = votes.argmax(1); conf = votes.max(1)/np.maximum(votes.sum(1), 1)
    centers = v[f].mean(1); scale = frame['scale']
    distance, nearest = cKDTree(lm[17:27, :2]).query(centers[:, :2])
    brows = np.isin(labels, [2, 3])&(distance < .005*scale)&(centers[:, 2] < lm[17:27, 2][nearest]+.006*scale)
    anterior = centers[:, 2] > min(lm[0, 2], lm[16, 2])-.015*scale
    lower = centers[:, 1] < frame['eye_y']+.008*scale
    features = ((np.isin(labels, [1, 4, 5, 6, 9, 10, 11, 12, 13])&anterior&lower)|brows)&(conf > .35)
    features |= np.isin(labels, [7, 8])&(conf > .4)&(centers[:, 1] < lm[17:27, 1].max())
    result = np.zeros(len(v), bool); result[np.unique(f[features])] = True
    result |= (abs(v[:, 0]-frame['mid_x']) < .063*scale)&(v[:, 2] > min(lm[0, 2], lm[16, 2])-.004*scale)&(v[:, 1] < frame['eye_y']+.002*scale)&(v[:, 1] > lm[8, 1]-.01*scale)
    return result


def semantic_views(config, scan, dest, emit):
    import cv2
    from PIL import Image
    from .segment import Parser
    from geometry import sample_texture
    from rendering import render_mesh
    v, f, uv = np.asarray(scan.vertices), np.asarray(scan.faces), np.asarray(scan.visual.uv)
    texture = np.asarray(scan.visual.material.image.convert('RGB'))
    dest.mkdir(parents=True, exist_ok=True)
    parser = Parser(config, saliency=False); votes = np.zeros((len(f), 19), np.float64)
    views = [(yaw, 0) for yaw in range(0, 360, 45)]+[(0, 60), (180, 60)]
    for index, (yaw, pitch) in enumerate(views):
        a, b = np.radians([yaw, pitch]); ry = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
        rx = np.array([[1, 0, 0], [0, np.cos(b), -np.sin(b)], [0, np.sin(b), np.cos(b)]])
        points = (v-[0, .14, 0])@(rx@ry).T
        size, span = 640, .35
        xy = np.column_stack([points[:, 0]/span*size+size/2, -points[:, 1]/span*size+size/2]).round().astype(np.int32)
        ids = np.full((size, size), -1, np.int32)
        for j in np.argsort(points[f, 2].mean(1)):
            cv2.fillConvexPoly(ids, xy[f[j]], int(j))
        # Original per-pixel atlas preserves brows that centroid colours erase.
        image = render_mesh(points, f, yaw=0, size=size, bounds=(np.zeros(3), span), uv=uv, texture=texture)
        labels = parser.predict(image); visible = ids >= 0
        np.add.at(votes, (ids[visible], labels[visible]), 1)
        overlay = image.copy(); hair = labels == 17
        overlay[hair] = (.4*overlay[hair]+.6*np.array([205, 100, 65])).astype(np.uint8)
        file = dest/f'semantic-{index}.jpg'; Image.fromarray(overlay).save(file, quality=88)
        emit(stage='scalp', progress=(index+1)/len(views)*.25, kind='semantic', key=f'semantic-{index}', path=str(file), message='区分真实面部、双耳与待替换的头发表面')
    np.save(dest/'semantic_votes.npy', votes)
    return votes


def build_scalp(config, emit):
    import trimesh
    root = Path(config['job_root']); source = Path(config['source_root'])
    sys.path[:0] = [str(source), str(source/'video_colmap')]
    from fit_anatomical import main as fit
    from build_bald import prepare
    from export_bald import main as seed
    from build_anatomical import build
    scan_path = root/'scan/head.obj'; work = root/'work'; work.mkdir(exist_ok=True)
    anatomical = work/'anatomical'; anatomical.mkdir(exist_ok=True)
    semantic = work/'semantic'; scan = trimesh.load(scan_path, process=False)
    emit(stage='scalp', progress=0., message='定位当前人物五官，拟合独立头壳')
    fit(scan_path=scan_path, work=anatomical, asset_dir=config['model_assets'])
    frame = anatomical_frame(np.load(anatomical/'template_fit.npz')['scan_landmarks'])
    votes = semantic_views(config, scan, semantic, emit)
    identity = protected_vertices(scan.vertices, scan.faces, votes, frame)
    np.save(semantic/'identity_protected.npy', identity)
    case = dict(root=root, scan=scan_path, semantic=semantic, work=anatomical, seed=work/'seed', output=root/'head',
                assets=Path(config['model_assets']), frame=frame, identity=identity)
    emit(stage='scalp', progress=.3, message='保留真实五官、耳朵和颈部，移除头发表面')
    prepare(case=case)
    emit(stage='scalp', progress=.45, message='构建与真实面部连续连接的估计头皮')
    seed(case=case)
    emit(stage='scalp', progress=.65, message='平滑头皮接缝，融合边界肤色，保护眉眼鼻口')
    build(case=case)
    mapping = np.load(root/'head/source_mapping.npz')
    retained = mapping['source_vertex_ids']
    if not np.isin(np.flatnonzero(identity), retained).all():
        raise ValueError('面部保护区域在头皮替换时缺失，未发布模型')
    displacement = mapping['source_vertex_displacement'][identity[retained]]
    maximum = float(np.abs(displacement).max()) if len(displacement) else float('inf')
    if maximum > 1e-7:
        raise ValueError('面部保护区域被意外移动，未发布模型')
    report = dict(protected_vertices=int(identity.sum()), max_coordinate_change_m=maximum,
                  passed=True, scope='current semantic/landmark identity mask; not a guarantee of source scan quality')
    (root/'head/identity_validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    emit(stage='scalp', progress=1., message='无发头部与独立生发头皮已导出')
    return root/'head'
