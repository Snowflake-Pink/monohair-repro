import sys
import unittest
import tempfile
import json
import struct
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class FullHeadContracts(unittest.TestCase):
    def test_real_head_is_one_closed_consistently_oriented_surface(self):
        from head_stitch import build_stitched_head, boundary_loops
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        base = Path(__file__).resolve().parents[1] / 'outputs/me_nose_clean'
        if not base.exists():
            self.skipTest('Personal reconstruction fixture not installed.')
        head = build_stitched_head(base)
        v, f = head['vertices'], head['faces']
        self.assertTrue(np.isfinite(v).all())
        self.assertFalse(boundary_loops(f))
        directed = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
        edges, inverse, counts = np.unique(np.sort(directed, axis=1), axis=0,
                                           return_inverse=True, return_counts=True)
        self.assertTrue((counts == 2).all())
        signed = np.where(directed[:, 0] < directed[:, 1], 1, -1)
        self.assertTrue((np.bincount(inverse, weights=signed) == 0).all())
        graph = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(len(v), len(v)))
        self.assertEqual(connected_components(graph, directed=False)[0], 1)
        self.assertEqual(len(v) - len(edges) + len(f), 2)
        valid = head['face_source_ids'] >= 0
        source = head['original'][head['face_source_ids'][valid]]
        center = (np.abs(source[:, 0]) < .025) & (source[:, 1] > -.085) & (source[:, 1] < .02)
        delta = np.linalg.norm(v - head['original'], axis=1)
        self.assertLess(delta[head['face_source_ids'][valid][center]].max(), .001)

    def test_bridge_closes_two_different_resolution_loops(self):
        from head_stitch import bridge_loops, boundary_loops
        a = np.linspace(0, 2 * np.pi, 8, endpoint=False)
        b = np.linspace(0, 2 * np.pi, 13, endpoint=False)
        v = np.concatenate([np.column_stack([2 * np.cos(a), 2 * np.sin(a), a * 0]),
                            np.column_stack([np.cos(b), np.sin(b), b * 0])])
        f = bridge_loops(v, np.arange(8), np.arange(8, 21), np.array([0., 0.]))
        self.assertEqual(len(f), 21)
        loops = boundary_loops(f)
        self.assertEqual(sorted(map(len, loops)), [8, 13])
        cross = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
        self.assertTrue((cross[:, 2] > 0).all())

    def test_glb_is_self_contained_and_converts_obj_uv_v(self):
        from glb_export import write_glb
        vertices = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]])
        faces = np.array([[0, 1, 2]])
        uv = np.array([[0., .25], [1., .25], [0., 1.]])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'head.glb'
            write_glb(path, vertices, faces, uv, np.full((4, 4, 3), 128, np.uint8))
            raw = path.read_bytes()
        magic, version, length = struct.unpack_from('<III', raw)
        self.assertEqual((magic, version, length), (0x46546C67, 2, len(raw)))
        json_length, chunk_type = struct.unpack_from('<II', raw, 12)
        self.assertEqual(chunk_type, 0x4E4F534A)
        doc = json.loads(raw[20:20 + json_length])
        offset = 20 + json_length
        bin_length, bin_type = struct.unpack_from('<II', raw, offset)
        self.assertEqual(bin_type, 0x004E4942)
        blob = raw[offset + 8:offset + 8 + bin_length]
        for view in doc['bufferViews']:
            self.assertLessEqual(view['byteOffset'] + view['byteLength'], len(blob))
        accessor = doc['accessors'][doc['meshes'][0]['primitives'][0]['attributes']['TEXCOORD_0']]
        view = doc['bufferViews'][accessor['bufferView']]
        actual = np.frombuffer(blob, '<f4', count=6, offset=view['byteOffset']).reshape(-1, 2)
        np.testing.assert_allclose(actual[:, 1], 1 - uv[:, 1])
        image_view = doc['bufferViews'][doc['images'][0]['bufferView']]
        self.assertEqual(blob[image_view['byteOffset']:image_view['byteOffset'] + 8], b'\x89PNG\r\n\x1a\n')

    def test_subdivision_shares_edges_and_preserves_closed_surface(self):
        from full_head import subdivide
        v = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [0., 0., 1.]])
        f = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
        uv = v[:, :2]
        nv, nf, nuv = subdivide(v, f, uv)
        self.assertEqual(len(nv), 10)
        self.assertEqual(len(nf), 16)
        self.assertEqual(nuv.shape, (10, 2))
        edges = np.sort(np.concatenate([nf[:, [0, 1]], nf[:, [1, 2]], nf[:, [2, 0]]]), axis=1)
        self.assertTrue((np.unique(edges, axis=0, return_counts=True)[1] == 2).all())

    def test_frontal_field_uses_visible_depth_and_preserves_uv_direction(self):
        from full_head import raster_face_field, sample_face_field
        v = np.array([[0., 0., 1.], [1., 0., 1.], [0., 1., 1.],
                      [0., 0., 2.], [1., 0., 2.], [0., 1., 2.]])
        f = np.array([[0, 1, 2], [3, 4, 5]])
        uv = np.array([[0., 0.], [0., 0.], [0., 0.], [0., 0.], [1., 0.], [0., 1.]])
        field = raster_face_field(v, f, uv, size=64)
        points = np.array([[.25, .25], [2., 2.]])
        result = sample_face_field(field, points)
        self.assertAlmostEqual(result['depth'][0], 2., places=5)
        np.testing.assert_allclose(result['uv'][0], [.25, .25], atol=.02)
        self.assertGreater(result['edge_distance'][0], .1)
        self.assertEqual(result['edge_distance'][1], 0.)


if __name__ == '__main__':
    unittest.main()
