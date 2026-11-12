"""Mesh IO and explicit, column-vector coordinate transforms (no GPU needed)."""
from pathlib import Path
import numpy as np


def transform_points(points, matrix):
    points = np.asarray(points, dtype=np.float64)
    matrix = np.asarray(matrix, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or matrix.shape != (4, 4):
        raise ValueError('Expected Nx3 points and a 4x4 matrix.')
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def fit_similarity(source, target):
    """Least-squares similarity; rejects reflections and collinear anchors."""
    source, target = np.asarray(source, float), np.asarray(target, float)
    if (source.shape != target.shape or source.ndim != 2 or source.shape[1] != 3
            or len(source) < 3 or not np.isfinite(source).all() or not np.isfinite(target).all()):
        raise ValueError('Provide at least three matching finite 3D anchors.')
    src, dst = source - source.mean(0), target - target.mean(0)
    if np.linalg.matrix_rank(src) < 2 or np.linalg.matrix_rank(dst) < 2:
        raise ValueError('Anchor points must not be collinear or coincident.')
    u, singular, vt = np.linalg.svd(dst.T @ src / len(src))
    signs = np.ones(3)
    signs[-1] = np.sign(np.linalg.det(u @ vt))
    rotation = u @ np.diag(signs) @ vt
    scale = (singular * signs).sum() / (src * src).sum() * len(src)
    if scale <= 0:
        raise ValueError('Invalid similarity scale.')
    matrix = np.eye(4)
    matrix[:3, :3] = scale * rotation
    matrix[:3, 3] = target.mean(0) - scale * rotation @ source.mean(0)
    rmse = float(np.sqrt(np.mean(np.sum((transform_points(source, matrix) - target) ** 2, axis=1))))
    return matrix, rmse


def read_monohair_transform(path):
    """Reproduce Utils.Utils.transform_bust exactly, including origin offset."""
    values = np.fromfile(path, dtype=np.float32)
    if values.size != 16 or not np.isfinite(values).all():
        raise ValueError('model_tsfm.dat must contain 16 finite float32 values.')
    matrix = values.reshape(4, 4).T.astype(float)
    if not np.allclose(matrix[3], [0, 0, 0, 1], atol=1e-5):
        raise ValueError('Invalid affine model_tsfm.dat.')
    offset = np.array([.006, -1.644, .010])
    matrix[:3, 3] += matrix[:3, :3] @ offset - offset
    return matrix


def read_obj(path):
    vertices, faces, uv, face_uv = [], [], [], []
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == 'v':
            vertices.append([float(x) for x in parts[1:4]])
        elif parts[0] == 'vt':
            uv.append([float(x) for x in parts[1:3]])
        elif parts[0] == 'f':
            tokens = [p.split('/') for p in parts[1:]]
            vi = [int(p[0]) - 1 if int(p[0]) > 0 else len(vertices) + int(p[0]) for p in tokens]
            ti = [int(p[1]) - 1 if len(p) > 1 and p[1] and int(p[1]) > 0
                  else (len(uv) + int(p[1]) if len(p) > 1 and p[1] else -1) for p in tokens]
            for i in range(1, len(vi) - 1):
                faces.append([vi[0], vi[i], vi[i + 1]])
                face_uv.append([ti[0], ti[i], ti[i + 1]])
    v, f, tex, ft = (np.asarray(vertices, float), np.asarray(faces, int),
                     np.asarray(uv, float).reshape(-1, 2), np.asarray(face_uv, int))
    if not len(v) or not len(f) or not np.isfinite(v).all() or f.min() < 0 or f.max() >= len(v):
        raise ValueError(f'Invalid or empty mesh: {path}')
    return v, f, tex, ft


def write_obj(path, vertices, faces, uv=None, face_uv=None, material=None):
    vertices, faces = np.asarray(vertices), np.asarray(faces)
    if not np.isfinite(vertices).all() or faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError('Cannot export invalid mesh.')
    with Path(path).open('w') as out:
        out.write('# face_reconstruction; units and provenance in manifest.json\n')
        if material:
            out.write(f'mtllib {material}.mtl\nusemtl {material}\n')
        for p in vertices:
            out.write('v %.9f %.9f %.9f\n' % tuple(p))
        if uv is not None:
            for p in uv:
                out.write('vt %.8f %.8f\n' % tuple(p))
        out.write('s 1\n')
        for i, face in enumerate(faces):
            if uv is not None:
                ft = face if face_uv is None else face_uv[i]
                values = [f'{v + 1}/{t + 1}' if t >= 0 else str(v + 1) for v, t in zip(face, ft)]
            else:
                values = [str(v + 1) for v in face]
            out.write('f ' + ' '.join(values) + '\n')


def vertex_normals(vertices, faces):
    triangles = vertices[faces]
    normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    result = np.zeros_like(vertices, dtype=float)
    for j in range(3):
        np.add.at(result, faces[:, j], normal)
    return result / np.maximum(np.linalg.norm(result, axis=1, keepdims=True), 1e-12)


def mirror_unseen_uv(vertices, faces, uv, camera_rotation):
    """Approximate unobserved texture by symmetry, with explicit per-vertex flags."""
    from scipy.spatial import cKDTree
    normals = vertex_normals(vertices, faces) @ np.asarray(camera_rotation).T
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    mirrored = np.asarray(vertices).copy()
    mirrored[:, 0] *= -1
    _, counterpart = cKDTree(vertices).query(mirrored)
    inferred = (normals[:, 2] < .1) & (normals[counterpart, 2] >= .1)
    corrected = np.asarray(uv).copy()
    corrected[inferred] = uv[counterpart[inferred]]
    return corrected, inferred


def sample_texture(image_rgb, uv):
    # NumPy avoids OpenCV remap's 32767-row limit for dense 38k+ vertex meshes.
    uv = np.clip(np.asarray(uv), 0, 1)
    x = uv[:, 0] * (image_rgb.shape[1] - 1)
    y = (1 - uv[:, 1]) * (image_rgb.shape[0] - 1)
    x0, y0 = x.astype(int), y.astype(int)
    x1, y1 = np.minimum(x0 + 1, image_rgb.shape[1] - 1), np.minimum(y0 + 1, image_rgb.shape[0] - 1)
    wx, wy = (x - x0)[:, None], (y - y0)[:, None]
    return ((1 - wx) * (1 - wy) * image_rgb[y0, x0] + wx * (1 - wy) * image_rgb[y0, x1]
            + (1 - wx) * wy * image_rgb[y1, x0] + wx * wy * image_rgb[y1, x1])


def write_ply(path, vertices, faces, colors):
    with Path(path).open('w') as out:
        out.write(f'ply\nformat ascii 1.0\nelement vertex {len(vertices)}\n')
        out.write('property float x\nproperty float y\nproperty float z\n')
        out.write('property uchar red\nproperty uchar green\nproperty uchar blue\n')
        out.write(f'element face {len(faces)}\nproperty list uchar int vertex_indices\nend_header\n')
        for p, c in zip(vertices, np.clip(colors, 0, 255).astype(int)):
            out.write('%.9f %.9f %.9f %d %d %d\n' % (*p, *c))
        for f in faces:
            out.write('3 %d %d %d\n' % tuple(f))
