"""Fit the existing anatomical head prior to landmarks on the actual scan.

The detector is used only for correspondence; its predicted face is not exported.
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import trimesh
from scipy.spatial import cKDTree

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
from geometry import read_obj, fit_similarity, transform_points, sample_texture
from reconstruction import FaceReconstructor
from rendering import render_mesh, save_rgb, add_label

WORK = BASE / 'anatomical_work'


def main(scan_path=None, work=None, asset_dir=None):
    WORK = Path(work) if work is not None else BASE / 'anatomical_work'
    asset_dir = Path(asset_dir) if asset_dir is not None else BASE.parent / 'assets'
    WORK.mkdir(exist_ok=True)
    scan = trimesh.load(scan_path or BASE.parent / 'outputs/me_video_scan/head.obj', process=False)
    sv, sf = np.asarray(scan.vertices), np.asarray(scan.faces)
    texture = np.asarray(scan.visual.material.image.convert('RGB'))
    size, span = 900, .340
    center = np.array([0., .140, 0.])
    image = render_mesh(sv, sf, yaw=0, size=size, bounds=(center, span),
                        uv=scan.visual.uv, texture=texture)
    result = FaceReconstructor(asset_dir=asset_dir).reconstruct(cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
    image_points = result['image_landmarks'][:, :2]
    xy = np.column_stack([(sv[:, 0] - center[0]) / span * size + size/2,
                          -(sv[:, 1] - center[1]) / span * size + size/2])
    # Recover actual scan depth at each 2D landmark, favoring visible points.
    tree = cKDTree(xy)
    triangles_xy = xy[sf]
    a, b, c = triangles_xy[:, 0], triangles_xy[:, 1], triangles_xy[:, 2]
    det = (b[:, 1]-c[:, 1])*(a[:, 0]-c[:, 0]) + (c[:, 0]-b[:, 0])*(a[:, 1]-c[:, 1])
    det[np.abs(det)<1e-10] = np.nan
    landmarks = []
    for pt in image_points:
        aa = ((b[:, 1]-c[:, 1])*(pt[0]-c[:, 0])+(c[:, 0]-b[:, 0])*(pt[1]-c[:, 1]))/det
        bb = ((c[:, 1]-a[:, 1])*(pt[0]-c[:, 0])+(a[:, 0]-c[:, 0])*(pt[1]-c[:, 1]))/det
        cc = 1-aa-bb
        hit = (aa>=0)&(bb>=0)&(cc>=0)
        depth = aa*sv[sf[:, 0], 2] + bb*sv[sf[:, 1], 2] + cc*sv[sf[:, 2], 2]
        if hit.any():
            z = depth[hit].max()
        else:
            _, nearby = tree.query(pt, k=8)
            z = sv[nearby, 2].max()
        p = np.array([0., 0., z])
        # Use exact pixel x/y to avoid pulling anchors into mesh vertices.
        p[:2] = [(pt[0]-size/2)*span/size+center[0],
                 -(pt[1]-size/2)*span/size+center[1]]
        landmarks.append(p)
    landmarks = np.asarray(landmarks)
    tv, tf, tuv, tft = read_obj(asset_dir / 'head_template.obj')
    calibration = json.loads((asset_dir / 'template_landmarks.json').read_text())
    ids = np.array(calibration['indices_68'])
    # Jaw silhouette points drift into the neck on this scan; use inner features.
    selected = np.array([27, 30, 31, 35, 36, 39, 42, 45, 48, 54])
    matrix, rmse = fit_similarity(tv[ids[selected]], landmarks[selected])
    fitted = transform_points(tv, matrix)
    np.savez_compressed(WORK/'template_fit.npz', vertices=fitted, faces=tf,
                        uv=tuv, face_uv=tft, matrix=matrix,
                        scan_landmarks=landmarks, template_landmark_ids=ids,
                        image_landmarks=image_points)
    for i, p in enumerate(image_points):
        cv2.circle(image, tuple(p.round().astype(int)), 2, (255, 80, 30), -1)
        if i in selected:
            cv2.putText(image, str(i), tuple(p.round().astype(int)),
                        cv2.FONT_HERSHEY_SIMPLEX, .35, (255, 0, 0), 1)
    save_rgb(WORK/'scan_landmarks.jpg', image)
    panels = []
    for yaw in [0, 90, 180, 270]:
        im = render_mesh(fitted, tf, yaw=yaw, size=500, clay=True,
                         bounds=(np.array([0., .125, 0.]), .30))
        panels.append(add_label(im, f'Template {yaw}'))
    save_rgb(WORK/'template_fit.jpg', np.concatenate(panels, axis=1))
    report = dict(anchor_rmse_m=float(rmse), template_to_scan=matrix.tolist(),
                  template_bounds=[fitted.min(0).tolist(), fitted.max(0).tolist()],
                  scan_landmarks=landmarks.tolist(),
                  note='Anatomical prior; approximate landmark calibration, not ground truth.')
    (WORK/'fit.json').write_text(json.dumps(report, indent=2))
    print('Anchor RMSE', rmse, 'bounds', fitted.min(0), fitted.max(0), flush=True)


if __name__ == '__main__':
    main()
