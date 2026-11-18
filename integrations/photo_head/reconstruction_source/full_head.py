"""Indexed subdivision and visible face-field utilities for full-head processing."""
import numpy as np
from scipy.ndimage import binary_fill_holes, distance_transform_edt, map_coordinates


def smoothstep(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def subdivide(vertices, faces, uv):
    """Indexed midpoint subdivision; existing vertices and seams stay fixed."""
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    unique, inverse = np.unique(edges, axis=0, return_inverse=True)
    mid = inverse.reshape(3, len(faces)).T + len(vertices)
    a, b, c = faces.T
    ab, bc, ca = mid.T
    new_faces = np.concatenate([np.column_stack([a, ab, ca]), np.column_stack([ab, b, bc]),
                                np.column_stack([ca, bc, c]), np.column_stack([ab, bc, ca])])
    return (np.concatenate([vertices, vertices[unique].mean(1)]), new_faces,
            np.concatenate([uv, uv[unique].mean(1)]))


def raster_face_field(vertices, faces, uv, size=1024):
    lo, hi = vertices[:, :2].min(0), vertices[:, :2].max(0)
    padding = (hi - lo) * .01
    lo, hi = lo - padding, hi + padding
    xy = (vertices[:, :2] - lo) / (hi - lo) * (size - 1)
    depth = np.full((size, size), -np.inf)
    mapped_uv = np.zeros((size, size, 2))
    for face in faces:
        tri = xy[face]
        low = np.maximum(np.floor(tri.min(0)).astype(int), 0)
        high = np.minimum(np.ceil(tri.max(0)).astype(int), size - 1)
        a, b, c = tri
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(det) < 1e-10 or np.any(high < low):
            continue
        x, y = np.meshgrid(np.arange(low[0], high[0] + 1), np.arange(low[1], high[1] + 1))
        u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / det
        w = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / det
        t = 1 - u - w
        z = u * vertices[face[0], 2] + w * vertices[face[1], 2] + t * vertices[face[2], 2]
        patch = depth[low[1]:high[1] + 1, low[0]:high[0] + 1]
        visible = (u >= -1e-6) & (w >= -1e-6) & (t >= -1e-6) & (z > patch)
        patch[visible] = z[visible]
        current_uv = (u[..., None] * uv[face[0]] + w[..., None] * uv[face[1]] + t[..., None] * uv[face[2]])
        mapped_uv[low[1]:high[1] + 1, low[0]:high[0] + 1][visible] = current_uv[visible]
    observed = np.isfinite(depth)
    silhouette = binary_fill_holes(observed)
    nearest = distance_transform_edt(~observed, return_distances=False, return_indices=True)
    depth[~observed] = depth[tuple(nearest[:, ~observed])]
    mapped_uv[~observed] = mapped_uv[tuple(nearest[:, ~observed])]
    edge_distance = distance_transform_edt(silhouette) * np.mean((hi - lo) / (size - 1))
    return dict(lo=lo, hi=hi, depth=depth, uv=mapped_uv, observed=observed.astype(float),
                edge_distance=edge_distance)


def sample_face_field(field, xy):
    shape = field['depth'].shape
    pixels = (np.asarray(xy) - field['lo']) / (field['hi'] - field['lo']) * (np.array(shape[::-1]) - 1)
    coordinates = [pixels[:, 1], pixels[:, 0]]
    result = {key: map_coordinates(field[key], coordinates, order=1, mode='constant', cval=0)
              for key in ['depth', 'observed', 'edge_distance']}
    result['uv'] = np.column_stack([map_coordinates(field['uv'][:, :, i], coordinates,
                                  order=1, mode='nearest') for i in range(2)])
    return result
