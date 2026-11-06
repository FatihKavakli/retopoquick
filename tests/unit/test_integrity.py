"""U: unit tests for tests/meshcheck (pure Python)."""

import math
import unittest

from tests.meshcheck import MeshData, check_mesh, compare_expectations, geometry_fingerprint


def cube(offset=(0.0, 0.0, 0.0), size=1.0, flip=False):
    ox, oy, oz = offset
    s = size
    v = [(ox + x * s, oy + y * s, oz + z * s) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    # outward-facing quads (counter-clockwise seen from outside)
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    if flip:
        f = [tuple(reversed(q)) for q in f]
    return v, f


def grid(n=3):
    v = [(float(x), float(y), 0.0) for y in range(n + 1) for x in range(n + 1)]
    f = []
    for y in range(n):
        for x in range(n):
            a = y * (n + 1) + x
            f.append((a, a + 1, a + n + 2, a + n + 1))
    return v, f


class TestCleanMeshes(unittest.TestCase):
    def test_cube_is_clean_closed_outward(self):
        v, f = cube()
        r = check_mesh(MeshData(v, f, name='cube'))
        self.assertEqual((r.verts, r.edges, r.faces), (8, 12, 6))
        self.assertEqual(r.problems(), [])
        self.assertEqual(r.closed_islands, 1)
        self.assertAlmostEqual(r.signed_volume, 1.0, places=9)
        self.assertEqual(r.euler_characteristic, 2)
        self.assertEqual(r.poles, {3: 8})

    def test_open_grid_boundary(self):
        v, f = grid(3)
        r = check_mesh(MeshData(v, f))
        self.assertEqual(r.boundary_edges, 12)
        self.assertEqual(r.closed_islands, 0)
        self.assertIsNone(r.signed_volume)
        self.assertEqual(r.problems(), [])
        self.assertEqual(r.poles, {})        # 4 interior verts, all valence 4


class TestProblemsDetected(unittest.TestCase):
    def test_inverted_cube_negative_volume(self):
        v, f = cube(flip=True)
        r = check_mesh(MeshData(v, f))
        self.assertLess(r.signed_volume, 0)
        self.assertEqual(r.inconsistent_edges, 0)
        self.assertTrue(any('inward' in p for p in r.problems()))

    def test_single_flipped_face_inconsistent(self):
        v, f = cube()
        f[0] = tuple(reversed(f[0]))
        r = check_mesh(MeshData(v, f))
        self.assertEqual(r.inconsistent_edges, 4)

    def test_fin_face_nonmanifold(self):
        v, f = grid(1)
        v = list(v) + [(0.0, 0.0, 1.0), (1.0, 0.0, 1.0)]
        f = list(f) + [(0, 1, 5, 4), (1, 0, 4, 5)[::-1]]
        r = check_mesh(MeshData(v, f))
        self.assertGreaterEqual(r.nonmanifold_edges, 1)
        self.assertTrue(any('non-manifold' in p for p in r.problems()))

    def test_wire_edge_and_loose_vert(self):
        v, f = grid(1)
        v = list(v) + [(5.0, 5.0, 0.0), (6.0, 5.0, 0.0), (9.0, 9.0, 9.0)]
        r = check_mesh(MeshData(v, f, edges=[(4, 5), (0, 1)]))
        self.assertEqual(r.wire_edges, 1)
        self.assertEqual(r.loose_verts, 1)
        self.assertEqual(r.islands, 3)
        self.assertEqual(r.poles, {})                 # wire-edge ends are not poles

    def test_triangle_mesh_regular_valence_is_six(self):
        v, f = grid(4)
        tris = [t for q in f for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))]
        r = check_mesh(MeshData(v, tris))
        self.assertEqual(r.pole_regular_valence, 6)
        self.assertEqual(r.poles, {})                 # every interior vertex has valence 6

    def test_duplicate_vertices(self):
        v, f = grid(1)
        v = list(v) + [(1.0, 0.0, 1e-9)]
        f = list(f) + [(1, 4, 3)]
        r = check_mesh(MeshData(v, f))
        self.assertEqual(r.duplicate_verts, 1)

    def test_degenerate_faces(self):
        v = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0)]
        f = [(0, 1, 2), (0, 1, 1, 3)]          # collinear triangle; repeated index
        r = check_mesh(MeshData(v, f))
        self.assertEqual(r.degenerate_faces, 2)

    def test_duplicate_faces(self):
        v, f = grid(1)
        r = check_mesh(MeshData(v, list(f) + [tuple(reversed(f[0]))]))
        self.assertEqual(r.duplicate_faces, 1)

    def test_out_of_range_and_nan(self):
        v = [(0, 0, 0), (1, 0, 0), (math.nan, 0, 0)]
        r = check_mesh(MeshData(v, [(0, 1, 7)]))
        self.assertEqual(r.out_of_range_indices, 1)
        self.assertEqual(r.nonfinite_verts, 1)

    def test_islands(self):
        v1, f1 = cube()
        v2, f2 = cube(offset=(5, 0, 0))
        f2 = [tuple(i + 8 for i in q) for q in f2]
        r = check_mesh(MeshData(v1 + v2, f1 + f2))
        self.assertEqual(r.islands, 2)
        self.assertEqual(r.closed_islands, 2)
        self.assertAlmostEqual(r.signed_volume, 2.0)


class TestExpectationsAndFingerprint(unittest.TestCase):
    def test_compare_expectations(self):
        v, f = cube()
        r = check_mesh(MeshData(v, f))
        self.assertEqual(compare_expectations(r, {'faces': 6, 'volume_sign': 1, 'problems_free': True,
                                                  'poles_at_least': {3: 8}}), [])
        bad = compare_expectations(r, {'faces': 7, 'volume_sign': -1})
        self.assertEqual(len(bad), 2)

    def test_fingerprint_stable_and_sensitive(self):
        v, f = cube()
        a = geometry_fingerprint(MeshData(v, f))
        self.assertEqual(a, geometry_fingerprint(MeshData(list(v), list(f))))
        v2 = list(v); v2[0] = (0.0, 0.0, 0.001)
        self.assertNotEqual(a, geometry_fingerprint(MeshData(v2, f)))

    def test_fingerprint_ignores_face_order_but_not_winding(self):
        v, f = cube()
        a = geometry_fingerprint(MeshData(v, f))
        rotated = [q[1:] + q[:1] for q in reversed(f)]          # other face order and start vertex
        self.assertEqual(a, geometry_fingerprint(MeshData(v, rotated)))
        flipped = [tuple(reversed(q)) for q in f]
        self.assertNotEqual(a, geometry_fingerprint(MeshData(v, flipped)))
        neg_zero = [(-0.0 if c == 0 else c for c in p) for p in v]
        self.assertEqual(a, geometry_fingerprint(MeshData([tuple(p) for p in neg_zero], f)))


if __name__ == '__main__':
    unittest.main()
