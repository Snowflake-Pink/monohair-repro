import sys
import unittest
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class GeometryContracts(unittest.TestCase):
    def test_hidden_side_texture_uses_visible_mirrored_surface(self):
        from geometry import mirror_unseen_uv
        vertices = np.array([[-1., -1., 0.], [-1., 1., 0.], [-1., 0., 1.],
                             [1., -1., 0.], [1., 1., 0.], [1., 0., 1.]])
        faces = np.array([[0, 2, 1], [3, 4, 5]])
        uv = np.array([[0., 0.]] * 3 + [[1., 1.]] * 3)
        a = np.sqrt(.5)
        rotation = np.array([[a, 0, a], [0, 1, 0], [-a, 0, a]])
        corrected, inferred = mirror_unseen_uv(vertices, faces, uv, rotation)
        np.testing.assert_array_equal(corrected, np.zeros((6, 2)))
        np.testing.assert_array_equal(inferred, [False, False, False, True, True, True])

    def test_texture_sampling_handles_dense_mesh_and_flips_v(self):
        from geometry import sample_texture
        image = np.array([[[10, 20, 30], [40, 50, 60]],
                          [[70, 80, 90], [100, 110, 120]]], np.uint8)
        uv = np.tile([[0., 1.], [1., 0.], [.5, .5]], (15000, 1))
        colors = sample_texture(image, uv)
        np.testing.assert_allclose(colors[:3], [[10, 20, 30], [100, 110, 120], [55, 65, 75]])
        self.assertEqual(colors.shape, (45000, 3))

    def test_similarity_recovers_known_rotation_scale_translation(self):
        from geometry import fit_similarity, transform_points
        source = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])
        target = np.array([[3., 4., 5.], [3., 6., 5.], [1., 4., 5.], [3., 4., 7.]])
        matrix, rmse = fit_similarity(source, target)
        np.testing.assert_allclose(transform_points(source, matrix), target, atol=1e-9)
        self.assertLess(rmse, 1e-9)
        self.assertGreater(np.linalg.det(matrix[:3, :3]), 0)

    def test_similarity_rejects_collinear_or_nonfinite_anchors(self):
        from geometry import fit_similarity
        for points in (np.zeros((3, 3)), np.array([[0., 0., 0.], [1., 0., 0.], [2., 0., 0.]]),
                       np.array([[0., 0., 0.], [1., 0., 0.], [0., np.nan, 0.]])):
            with self.assertRaises(ValueError):
                fit_similarity(points, points)

    def test_monohair_dat_applies_offset_and_transposed_storage(self):
        from geometry import read_monohair_transform, transform_points
        matrix = np.array([[2., 0., 0., 1.], [0., 2., 0., 2.], [0., 0., 2., 3.], [0., 0., 0., 1.]])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'model_tsfm.dat'
            matrix.T.astype(np.float32).tofile(path)
            actual = transform_points(np.array([[0., 0., 0.]]), read_monohair_transform(path))
        np.testing.assert_allclose(actual, [[1.006, .356, 3.010]], atol=1e-6)

    def test_obj_roundtrip_preserves_uv_seams_and_triangulates_quad(self):
        from geometry import read_obj, write_obj
        obj = ('v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n'
               'vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvt .5 .5\n'
               'f 1/1 2/2 3/3 4/4\nf 1/5 3/3 2/2\n')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.obj'
            path.write_text(obj)
            vertices, faces, uv, face_uv = read_obj(path)
            self.assertEqual(faces.shape, (3, 3))
            np.testing.assert_array_equal(face_uv[2], [4, 2, 1])
            out = Path(folder) / 'out.obj'
            write_obj(out, vertices, faces, uv, face_uv)
            v2, f2, uv2, fu2 = read_obj(out)
            np.testing.assert_allclose(v2, vertices)
            np.testing.assert_array_equal(f2, faces)
            np.testing.assert_allclose(uv2, uv)
            np.testing.assert_array_equal(fu2, face_uv)


if __name__ == '__main__':
    unittest.main()
