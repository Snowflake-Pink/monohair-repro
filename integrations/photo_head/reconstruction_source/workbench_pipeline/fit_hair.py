"""Fit an installed hairstyle to a fresh head; never reuse another registration."""
import hashlib
import json
from pathlib import Path
import shutil
import sys

import numpy as np
from scipy.spatial import cKDTree
import trimesh
from trimesh.triangles import closest_point


class Surface:
    """Candidate triangle query in millimetres, avoiding metre tolerance collapse."""
    def __init__(self, vertices, faces):
        self.triangles = vertices[faces]
        self.normals = trimesh.Trimesh(vertices, faces, process=False).face_normals
        self.tree = cKDTree(self.triangles.mean(1))

    def nearest(self, points):
        result, normals = [], []
        k = min(16, len(self.triangles))
        for start in range(0, len(points), 1024):
            batch = points[start:start+1024]
            ids = np.asarray(self.tree.query(batch, k=k)[1]).reshape(-1, k)
            triangles = self.triangles[ids].reshape(-1, 3, 3)
            near = closest_point(triangles*1000, np.repeat(batch, k, axis=0)*1000).reshape(-1, k, 3)/1000
            best = ((near-batch[:, None])**2).sum(2).argmin(1); rows = np.arange(len(batch))
            result.append(near[rows, best]); normals.append(self.normals[ids[rows, best]])
        return np.concatenate(result), np.concatenate(normals)


def fit_hairstyle(config, emit):
    repository = Path(config['source_root']).parents[2]
    sys.path.insert(0, str(repository))
    from hair_ops import io
    root, data = Path(config['job_root']), Path(config['data_root'])
    source = json.loads((data/'assets'/config['hairstyle']/'asset.json').read_text())
    def path(key):
        value = Path(source[key]); return value if value.is_absolute() else data/value
    points, offsets = io.read_hair(path('hair_path'))
    sv, sf = io.read_obj(path('scalp_path')); tv, tf = io.read_obj(root/'head/scalp.obj')
    source_lo, source_hi = np.quantile(sv, [.02, .98], axis=0)
    target_lo, target_hi = np.quantile(tv, [.02, .98], axis=0)
    source_center, target_center = (source_lo+source_hi)/2, (target_lo+target_hi)/2
    axis_scale = (target_hi-target_lo)/np.maximum(source_hi-source_lo, 1e-8)
    if not np.isfinite(axis_scale).all() or np.any(axis_scale < .4) or np.any(axis_scale > 2.5):
        raise ValueError('发型与目标头皮尺度不匹配，不能自动适配')
    points = ((points-source_center)*axis_scale+target_center).astype(np.float32)
    valid = np.diff(offsets) >= 2
    if not valid.all():
        points, offsets = io.pack([points[a:b] for a, b in zip(offsets[:-1], offsets[1:]) if b-a >= 2])
    roots = points[offsets[:-1]].copy(); surface = Surface(tv, tf)
    emit(stage='hair', progress=.05, message='重新配准发型与当前人物头皮')
    near, normals = surface.nearest(roots)
    target_roots = near+normals*.00015
    displacement = target_roots-roots
    sizes = np.diff(offsets)
    # Bounded per-strand batches avoid a second giant strand-index array.
    for first in range(0, len(sizes), 4096):
        last = min(first+4096, len(sizes)); start, end = offsets[first], offsets[last]
        ids = np.repeat(np.arange(first, last), sizes[first:last])
        steps = np.linalg.norm(np.diff(points[start:end], axis=0), axis=1)
        boundaries = offsets[first+1:last]-start-1; steps[boundaries] = 0
        arc = np.r_[0, np.cumsum(steps)]
        local = arc-arc[offsets[first:last]-start][ids-first]
        points[start:end] += displacement[ids]*np.exp(-local/.10)[:, None]
    points[offsets[:-1]] = target_roots
    emit(stage='hair', progress=.35, message='发根已绑定新头皮，检查头部附近发丝')
    hv, hf = io.read_obj(root/'head/head.obj'); head = Surface(hv, hf)
    low, high = hv.min(0)-.003, hv.max(0)+.003
    repaired = 0
    for iteration in range(2):
        candidates = np.flatnonzero(np.all((points >= low)&(points <= high), axis=1))
        root_mask = np.zeros(len(points), bool); root_mask[offsets[:-1]] = True
        candidates = candidates[~root_mask[candidates]]
        for start in range(0, len(candidates), 16000):
            ids = candidates[start:start+16000]; near, normals = head.nearest(points[ids])
            signed = ((points[ids]-near)*normals).sum(1)
            inward = signed < .0003
            # Correct only points in the neighbourhood of the closed head.
            repaired += int(inward.sum())
            points[ids[inward]] = near[inward]+normals[inward]*.0005
        emit(stage='hair', progress=.4+.2*(iteration+1), message=f'头部近邻穿插修正 {iteration+1}/2')
    asset_id = 'head_'+config['job_id']
    staging = root/'asset'; staging.mkdir(exist_ok=False)
    for name in ('head.obj', 'head.mtl', 'head_texture.png', 'scalp.obj', 'head.glb'):
        shutil.copyfile(root/'head'/name, staging/name)
    io.write_hair(staging/'style.hair', points, offsets)
    check = np.linspace(0, len(offsets)-2, min(2000, len(offsets)-1)).round().astype(int)
    exact = trimesh.Trimesh(tv*1000, tf, process=False)
    _, distances, _ = trimesh.proximity.closest_point(exact, points[offsets[check]]*1000)
    if not np.isfinite(distances).all() or np.quantile(distances, .95) > 1.:
        raise ValueError('发根接触检查失败，模型尚未发布')
    np.savez_compressed(staging/'registration.npz', source_center=source_center, target_center=target_center,
                        axis_scale=axis_scale, root_displacement=displacement)
    config_asset = dict(source, asset_id=asset_id, hair_path=f'assets/{asset_id}/style.hair',
                        bust_path=f'assets/{asset_id}/head.obj', scalp_path=f'assets/{asset_id}/scalp.obj',
                        bust_texture_path=f'assets/{asset_id}/head_texture.png',
                        description=config['name']+' · 视频重建 / 发型试戴')
    config_asset['head_adapter'] = dict(reconstruction_job_id=config['job_id'], reconstruction_verified=True,
                         hair_kind='reconstructed', sample_wig_transplant=True, personal_hair_reconstruction=False,
                         source_hairstyle=config['hairstyle'], source_hair_sha256=io.digest(path('hair_path')),
                         source_hair_provenance=source.get('head_adapter', {}).get('source_hair', {}),
                         source_provenance=json.loads((root/'head/manifest.json').read_text()),
                         root_contact_sample_size=len(check), root_distance_p95_mm=float(np.quantile(distances, .95)),
                         near_head_point_corrections=repaired,
                         contact_limitations='sampled nearest-surface distances; not a physical collision proof')
    io.save_json(staging/'asset.json', config_asset)
    result = dict(asset_id=asset_id, asset_directory=str(staging), triangles=len(hf), strands=len(offsets)-1)
    emit(stage='hair', progress=1., message='新人物与发型已适配；这是试戴发型，非视频中真实发丝恢复')
    return result
