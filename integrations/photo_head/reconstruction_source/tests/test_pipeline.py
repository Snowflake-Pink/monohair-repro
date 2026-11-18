import json
import base64
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class PipelineContracts(unittest.TestCase):
    def test_cli_exports_loadable_assets_and_explicit_prior_provenance(self):
        from geometry import read_obj
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'result'
            process = subprocess.run([sys.executable, str(ROOT / 'run.py'), '--input',
                str(ROOT / 'examples/sample.jpg'), '--output', str(output), '--skip-preview'],
                capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            manifest = json.loads((output / 'manifest.json').read_text())
            self.assertEqual(manifest['coordinates']['unit'], 'meter')
            self.assertEqual(manifest['head_completion']['status'], 'template_prior')
            self.assertEqual(manifest['hair_alignment']['status'], 'not_aligned')
            v, f, uv, ft = read_obj(output / 'face.obj')
            self.assertGreater(len(v), 10000)
            self.assertTrue(np.isfinite(v).all())
            self.assertEqual(len(uv), len(v))
            self.assertTrue((f == ft).all())
            self.assertTrue((output / 'face_texture.png').is_file())
            self.assertTrue((output / 'head_proxy.obj').is_file())
            self.assertTrue((output / 'scalp.obj').is_file())
            self.assertTrue((output / 'viewer.html').is_file())
            html = (output / 'viewer.html').read_text()
            data = json.loads(re.search(r'const DATA=(.*);\n', html).group(1))['face']
            self.assertTrue('texture' in data, 'Viewer must embed the exported photo texture')
            embedded = Image.open(io.BytesIO(base64.b64decode(data['texture'].split(',', 1)[1])))
            np.testing.assert_array_equal(np.asarray(embedded), np.asarray(Image.open(output / 'face_texture.png')))
            np.testing.assert_allclose(np.frombuffer(base64.b64decode(data['uv']), '<f4').reshape(-1, 2), uv, atol=1e-7)

    def test_video_selection_prefers_sharp_frame_over_blurred_frame(self):
        from input_media import load_source
        from reconstruction import FaceReconstructor
        image = cv2.imread(str(ROOT / 'examples/sample.jpg'))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.avi'
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 5,
                                    (image.shape[1], image.shape[0]))
            self.assertTrue(writer.isOpened())
            for i in range(10):
                writer.write(cv2.GaussianBlur(image, (51, 51), 12) if i < 5 else image)
            writer.release()
            selected, info, result = load_source(path, FaceReconstructor(), max_frames=10)
            self.assertEqual(info['type'], 'video')
            self.assertGreaterEqual(info['selected_frame'], 5)
            self.assertEqual(len(info['candidates']), 10)
            self.assertGreater(len(result['vertices']), 10000)


if __name__ == '__main__':
    unittest.main()
