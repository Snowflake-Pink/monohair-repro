"""Local, two-sided ray tests for visibility and geometric ambient occlusion.

These describe the estimated mesh, not measured lighting or hidden anatomy.
NumPy/SciPy only; all lengths use the mesh's coordinate units.
"""
import numpy as np
from scipy.spatial import cKDTree
from geometry import vertex_normals


class SurfaceRays:
    def __init__(self, vertices, faces):
        triangles = np.asarray(vertices, float)[np.asarray(faces, int)]
        self.a = triangles[:, 0]
        self.e1 = triangles[:, 1] - self.a
        self.e2 = triangles[:, 2] - self.a
        centers = triangles.mean(1)
        self.tree = cKDTree(centers)
        self.triangle_radius = np.linalg.norm(triangles - centers[:, None], axis=2).max()

    def occluded(self, origin, directions, max_distance, epsilon=None):
        origin, directions = np.asarray(origin, float), np.asarray(directions, float)
        directions = directions / np.maximum(np.linalg.norm(directions, axis=1, keepdims=True), 1e-15)
        epsilon = max_distance * 1e-5 if epsilon is None else epsilon
        ids = self.tree.query_ball_point(origin, max_distance + self.triangle_radius)
        if not ids:
            return np.zeros(len(directions), bool)
        a, e1, e2 = self.a[ids], self.e1[ids], self.e2[ids]
        # Moller-Trumbore with both triangle orientations acting as occluders.
        h = np.cross(directions[:, None, :], e2[None])
        det = np.einsum('tj,rtj->rt', e1, h)
        valid = np.abs(det) > 1e-14
        inv = np.divide(1., det, out=np.zeros_like(det), where=valid)
        s = origin - a
        u = np.einsum('tj,rtj->rt', s, h) * inv
        q = np.cross(s, e1)
        v = np.einsum('rj,tj->rt', directions, q) * inv
        distance = np.einsum('tj,tj->t', e2, q)[None] * inv
        return np.any(valid & (u >= -1e-7) & (v >= -1e-7) & (u + v <= 1 + 1e-7)
                      & (distance > epsilon) & (distance < max_distance), axis=1)


def observed_vertices(vertices, faces, camera_matrix, indices, radius=.06):
    """Exclude back-facing and self-occluded local surfaces from photo evidence."""
    vertices = np.asarray(vertices, float)
    direction = np.linalg.solve(np.asarray(camera_matrix, float), [0., 0., 1.])
    direction /= np.linalg.norm(direction)
    facing = vertex_normals(vertices, faces) @ direction
    visible = np.ones(len(vertices), bool)
    rays = SurfaceRays(vertices, faces)
    for index in indices:
        visible[index] = facing[index] > .05 and not rays.occluded(
            vertices[index] + direction * 2e-5, direction[None], radius)[0]
    return visible


def ambient_accessibility(vertices, faces, indices, radius=.015, samples=64):
    """Cosine-weighted hemisphere accessibility; 1 is open, 0 fully enclosed."""
    vertices = np.asarray(vertices, float)
    normals = vertex_normals(vertices, faces)
    rays = SurfaceRays(vertices, faces)
    t = (np.arange(samples) + .5) / samples
    phi = np.arange(samples) * (np.pi * (3 - np.sqrt(5)))
    local = np.column_stack([np.sqrt(t) * np.cos(phi), np.sqrt(t) * np.sin(phi), np.sqrt(1 - t)])
    values = []
    for index in indices:
        normal = normals[index]
        reference = [0., 1., 0.] if abs(normal[1]) < .9 else [1., 0., 0.]
        tangent = np.cross(reference, normal)
        tangent /= max(np.linalg.norm(tangent), 1e-15)
        bitangent = np.cross(normal, tangent)
        directions = local[:, :1] * tangent + local[:, 1:2] * bitangent + local[:, 2:] * normal
        blocked = rays.occluded(vertices[index] + normal * radius * .002, directions, radius)
        values.append(1 - blocked.mean())
    return np.asarray(values)
