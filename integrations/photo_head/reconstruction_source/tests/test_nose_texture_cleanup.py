import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class NostrilShadowCleanupContracts(unittest.TestCase):
    def test_removes_duplicate_shadow_but_preserves_real_cavity_and_other_skin(self):
        from nose_texture_cleanup import remove_unsupported_shadows
        image = np.full((64, 64, 3), [180, 140, 120], np.uint8)
        image[12:18, 20:35] = [25, 20, 15]  # True cavity, outside repair zone.
        image[38:42, 20:35] = [25, 20, 15]  # Extra photographed nostril shadow.
        eligible = np.zeros((64, 64))
        eligible[32:49, 12:44] = 1
        result, mask = remove_unsupported_shadows(image, eligible, [180, 140, 120])
        np.testing.assert_array_equal(result[12:18, 20:35], image[12:18, 20:35])
        self.assertGreater(result[39:41, 22:33].mean(), 120)
        np.testing.assert_array_equal(result[:5], image[:5])
        self.assertGreater(mask[39, 25], 0)

    def test_no_dark_shadow_keeps_texture_exactly(self):
        from nose_texture_cleanup import remove_unsupported_shadows
        image = np.full((32, 32, 3), [180, 140, 120], np.uint8)
        result, mask = remove_unsupported_shadows(image, np.ones((32, 32)), [180, 140, 120])
        np.testing.assert_array_equal(result, image)
        self.assertFalse(mask.any())


if __name__ == '__main__':
    unittest.main()
