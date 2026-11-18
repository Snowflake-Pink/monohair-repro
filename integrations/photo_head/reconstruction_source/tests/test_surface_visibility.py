import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class SurfaceVisibilityContracts(unittest.TestCase):
    def test_front_facing_but_covered_vertex_is_not_observed(self):
        from surface_visibility import observed_vertices
        vertices = np.array([[-.01, -.01, 0.], [.01, -.01, 0.], [0., .01, 0.],
                             [-.02, -.02, .005], [.02, -.02, .005], [0., .02, .005]])
        faces = np.array([[0, 1, 2], [3, 4, 5]])
        visible = observed_vertices(vertices, faces, np.eye(3), [0, 1, 2, 3, 4, 5])
        np.testing.assert_array_equal(visible, [False, False, False, True, True, True])

    def test_rays_detect_cover_and_respect_distance(self):
        from surface_visibility import SurfaceRays
        vertices = np.array([[-2., -2., 1.], [2., -2., 1.], [0., 2., 1.]])
        rays = SurfaceRays(vertices, np.array([[0, 1, 2]]))
        directions = np.array([[0., 0., 1.], [0., 0., -1.], [1., 0., 0.]])
        np.testing.assert_array_equal(rays.occluded([0., 0., 0.], directions, 2.), [True, False, False])
        self.assertFalse(rays.occluded([0., 0., 0.], directions[:1], .5)[0])

    def test_open_plane_has_no_self_ambient_shadow(self):
        from surface_visibility import ambient_accessibility
        vertices = np.array([[-1., -1., 0.], [1., -1., 0.], [1., 1., 0.], [-1., 1., 0.], [0., 0., 0.]])
        faces = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
        value = ambient_accessibility(vertices, faces, [4], radius=3., samples=32)
        np.testing.assert_allclose(value, [1.])

    def test_cavity_receives_less_ambient_light_than_open_plane(self):
        from surface_visibility import ambient_accessibility
        vertices = np.array([[-1., -1., 0.], [1., -1., 0.], [1., 1., 0.], [-1., 1., 0.], [0., 0., 0.],
                             [-1., -1., 2.], [1., -1., 2.], [1., 1., 2.], [-1., 1., 2.]])
        faces = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4],
                          [0, 5, 6], [0, 6, 1], [1, 6, 7], [1, 7, 2],
                          [2, 7, 8], [2, 8, 3], [3, 8, 5], [3, 5, 0]])
        value = ambient_accessibility(vertices, faces, [4], radius=4., samples=64)
        self.assertLess(value[0], .35)


if __name__ == '__main__':
    unittest.main()
