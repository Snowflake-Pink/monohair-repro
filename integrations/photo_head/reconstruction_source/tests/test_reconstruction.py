import sys
import unittest
from pathlib import Path
import numpy as np
import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class ReconstructionContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from reconstruction import FaceReconstructor
        cls.engine = FaceReconstructor(ROOT / 'assets')

    def test_blank_image_rejected_instead_of_exporting_average_face(self):
        with self.assertRaisesRegex(ValueError, 'No face'):
            self.engine.reconstruct(np.zeros((256, 256, 3), np.uint8))

    def test_actual_photo_yields_pose_free_mesh_and_image_uv(self):
        image = cv2.imread(str(ROOT / 'examples/sample.jpg'))
        result = self.engine.reconstruct(image)
        self.assertGreater(len(result['vertices']), 10000)
        self.assertGreater(len(result['faces']), 20000)
        self.assertEqual(result['landmarks'].shape, (68, 3))
        self.assertTrue(np.isfinite(result['vertices']).all())
        self.assertGreater(result['vertices'][:, 1].ptp() if hasattr(result['vertices'][:, 1], 'ptp')
                           else np.ptp(result['vertices'][:, 1]), .10)
        self.assertLess(np.ptp(result['vertices'][:, 1]), .30)
        self.assertTrue((result['uv'] >= 0).all() and (result['uv'] <= 1).all())
        np.testing.assert_allclose((result['landmarks'][36:42].mean(0)
                                    + result['landmarks'][42:48].mean(0)) / 2,
                                   [0, 0, 0], atol=1e-7)
        self.assertGreater(result['landmarks'][30, 2], result['landmarks'][27, 2])
        from geometry import vertex_normals
        normals = vertex_normals(result['vertices'], result['faces'])
        front = ((result['vertices'][:, 2] > .01) & (np.abs(result['vertices'][:, 0]) < .04))
        self.assertGreater(np.median(normals[front, 2]), .3)
        # Independent image-space correspondence: exported UV must invert image Y.
        np.testing.assert_allclose(result['uv'][result['keypoint_ids'][30]],
            [result['image_landmarks'][30, 0] / (image.shape[1] - 1),
             1 - result['image_landmarks'][30, 1] / (image.shape[0] - 1)], atol=1e-5)


if __name__ == '__main__':
    unittest.main()
