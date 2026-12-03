"""Regression checks for millimeter-scale geometry used by hair contact QA."""
import sys
import unittest
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'video_colmap'))
from anatomical_surface import TriangleSurface, RadialHead


class AnatomicalSurfaceChecks(unittest.TestCase):
    def test_submillimeter_triangle_projection_retains_interior_barycentric_point(self):
        vertices = np.array([[0., .2, .1], [.0002, .2, .1], [0., .2003, .1]])
        point = np.array([[.00005, .20005, .1004]])
        surface = TriangleSurface(vertices, np.array([[0, 1, 2]]))
        closest, ids, bary = surface.nearest(point)
        np.testing.assert_allclose(closest, [[.00005, .20005, .1]], atol=1e-12)
        np.testing.assert_allclose(bary.sum(1), 1, atol=1e-12)
        np.testing.assert_allclose((vertices[surface.faces[ids]]*bary[..., None]).sum(1), closest, atol=1e-12)

    def test_radial_projection_recovers_known_box_surface(self):
        mesh = trimesh.creation.box(extents=[.16, .20, .18])
        surface = RadialHead(mesh.vertices, mesh.faces, np.zeros(3))
        points = np.array([[.03, .2, .04], [-.2, .02, .01], [.01, .03, -.2]])
        expected = points/np.max(abs(points)/[.08, .10, .09], axis=1)[:, None]
        np.testing.assert_allclose(surface.project(points), expected, atol=1e-10)


if __name__ == '__main__':
    unittest.main()
