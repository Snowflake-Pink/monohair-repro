"""Conservative template completion; scalp/back are priors, not observed geometry."""
import hashlib
import json
from pathlib import Path
import cv2
import numpy as np
from PIL import Image
from scipy.interpolate import RBFInterpolator
from scipy.spatial import cKDTree
from geometry import read_obj, fit_similarity, transform_points

ROOT = Path(__file__).resolve().parent


def complete_head(face, template_path=None):
    template_path = Path(template_path or ROOT / 'assets/head_template.obj')
    calibration = json.loads((ROOT / 'assets/template_landmarks.json').read_text())
    if hashlib.sha256(template_path.read_bytes()).hexdigest() != calibration['template_sha256']:
        raise ValueError('Template differs from calibrated MonoHair template; recalibration required.')
    vertices, faces, uv, face_uv = read_obj(template_path)
    ids = np.array(calibration['indices_68'])
    # A few high-confidence anatomical anchors, independent of most expression changes.
    selected = np.array([0, 8, 16, 27, 30, 36, 39, 42, 45, 48, 54])
    matrix, rmse = fit_similarity(vertices[ids[selected]], face['landmarks'][selected])
    rigid = transform_points(vertices, matrix)
    mask_path = template_path.parent / 'scalp_mask.png'
    mask_image = np.array(Image.open(mask_path).convert('L'))
    mask_image = cv2.dilate(mask_image, np.ones((5, 5), np.uint8))
    h, w = mask_image.shape
    # The scalp mask uses the template UV layout; UV seams need face-corner indices.
    px = np.clip(np.rint(uv[:, 0] * (w - 1)).astype(int), 0, w - 1)
    py = np.clip(np.rint((1 - uv[:, 1]) * (h - 1)).astype(int), 0, h - 1)
    scalp_uv = mask_image[py, px] > 128
    scalp_face_mask = scalp_uv[face_uv].all(axis=1)
    scalp_vertices = np.zeros(len(vertices), dtype=bool)
    scalp_vertices[np.unique(faces[scalp_face_mask])] = True
    # Interpolate only observed facial displacements. Protect the entire scalp explicitly.
    source = rigid[ids]
    displacement = face['landmarks'] - source
    # Some mouth/eye anchors share a template vertex; average them before interpolation.
    unique, inverse = np.unique(source, axis=0, return_inverse=True)
    accum = np.zeros_like(unique)
    np.add.at(accum, inverse, displacement)
    accum /= np.bincount(inverse)[:, None]
    interpolator = RBFInterpolator(unique, accum, kernel='thin_plate_spline', smoothing=1e-5,
                                   neighbors=min(32, len(unique)))
    delta = interpolator(rigid)
    length = np.linalg.norm(delta, axis=1)
    delta *= np.minimum(1, .018 / np.maximum(length, 1e-10))[:, None]
    chin = face['landmarks'][8, 1]
    weight = np.clip((rigid[:, 2] + .025) / .05, 0, 1)
    weight *= np.clip((rigid[:, 1] - chin + .015) / .025, 0, 1)
    weight *= np.clip((.09 - rigid[:, 1]) / .025, 0, 1)
    distance, _ = cKDTree(face['vertices']).query(rigid)
    weight *= np.clip((.025 - distance) / .015, 0, 1)
    weight[scalp_vertices] = 0
    personalized = rigid + delta * weight[:, None]
    return dict(vertices=personalized, rigid_vertices=rigid, faces=faces, uv=uv,
                face_uv=face_uv, scalp_faces=faces[scalp_face_mask],
                scalp_vertex_mask=scalp_vertices, template_to_face=matrix,
                face_to_template=np.linalg.inv(matrix), anchor_rmse_m=rmse)
