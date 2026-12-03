import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class HeadContracts(unittest.TestCase):
    def test_head_completion_preserves_template_scalp(self):
        from head_completion import complete_head
        # Real inference catches topology mismatches and template UV seam mistakes.
        from reconstruction import FaceReconstructor
        import cv2
        root = Path(__file__).resolve().parents[1]
        result = FaceReconstructor().reconstruct(cv2.imread(str(root / 'examples/sample.jpg')))
        head = complete_head(result)
        self.assertGreater(len(head['faces']), 5000)
        self.assertTrue(np.isfinite(head['vertices']).all())
        mask = head['scalp_vertex_mask']
        self.assertGreater(mask.sum(), 200)
        np.testing.assert_allclose(head['vertices'][mask], head['rigid_vertices'][mask], atol=1e-10)
        self.assertGreater(np.max(np.linalg.norm(head['vertices'] - head['rigid_vertices'], axis=1)), .001)
        self.assertGreater(len(head['scalp_faces']), 300)
        self.assertLess(head['anchor_rmse_m'], .025)


if __name__ == '__main__':
    unittest.main()
