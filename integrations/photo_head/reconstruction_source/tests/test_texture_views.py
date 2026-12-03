import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class TextureViewContracts(unittest.TestCase):
    def test_shared_triangle_edges_do_not_blend_primary_twice(self):
        from texture_views import project_primary_details
        background = np.zeros((5, 5, 3), np.uint8)
        photo = np.full((5, 5, 3), 255, np.uint8)
        uv = np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        result = project_primary_details(background, uv, faces, uv, photo, np.full(4, .5))
        np.testing.assert_array_equal(result, np.full((5, 5, 3), 128, np.uint8))

    def test_projected_details_keep_photo_pixels_between_mesh_vertices(self):
        from texture_views import project_primary_details
        background = np.full((8, 8, 3), 9, np.uint8)
        photo = np.zeros((8, 8, 3), np.uint8)
        photo[4, 3] = [200, 50, 20]
        uv = np.array([[0., 0.], [1., 0.], [0., 1.]])
        result = project_primary_details(background, uv, np.array([[0, 1, 2]]),
                                         uv, photo, np.ones(3))
        np.testing.assert_allclose(result[4, 3], [200, 50, 20], atol=1)
        np.testing.assert_array_equal(result[0, 7], [9, 9, 9])

    def test_preserved_feature_uses_primary_even_if_side_faces_camera_better(self):
        from texture_views import blend_view_colors
        colors = np.array([[[120., 80., 60.], [120., 80., 60.]],
                           [[0., 0., 255.], [0., 0., 255.]]])
        fused, weights = blend_view_colors(colors, [[0., 0.], [1., 1.]], [0., 0.],
                                          [99., 99., 99.], primary_preserve_mask=[1., .5])
        np.testing.assert_allclose(fused, [[120, 80, 60], [60, 40, 157.5]])
        np.testing.assert_allclose(weights, [[1, .5], [0, .5]])

    def test_invisible_view_cannot_contaminate_texture(self):
        from texture_views import blend_view_colors
        colors = np.array([[[200., 150., 100.], [20., 30., 40.]],
                           [[0., 255., 0.], [80., 90., 100.]]])
        facing = np.array([[1., -1.], [-1., 1.]])
        fused, weights = blend_view_colors(colors, facing, np.zeros(2), [99., 99., 99.])
        np.testing.assert_allclose(fused, [[200, 150, 100], [80, 90, 100]])
        np.testing.assert_allclose(weights, [[1, 0], [0, 1]])

    def test_unobserved_vertex_uses_explicit_fallback(self):
        from texture_views import blend_view_colors
        colors = np.array([[[0., 0., 0.]], [[255., 0., 0.]]])
        facing = np.array([[-1.], [0.]])
        fused, weights = blend_view_colors(colors, facing, np.zeros(1), [120., 130., 140.])
        np.testing.assert_allclose(fused, [[120, 130, 140]])
        np.testing.assert_allclose(weights, [[0], [0]])


if __name__ == '__main__':
    unittest.main()
