"""B: mirror (symmetry) display geometry, HOTFIX 13A Issue 1 (rfmesh/mirror_viz.py)."""

import time
import unittest

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

from tests.blender import rf_headless


def MV():
    return rf_headless.module('geometry.mirror_viz')


def sphere_mesh(name='mv_sphere', u=32, v=16, radius=1.0):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=u, v_segments=v, radius=radius)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


class TestMirrorVizGeometry(unittest.TestCase):
    def setUp(self):
        self.me = sphere_mesh()

    def tearDown(self):
        bpy.data.meshes.remove(self.me)

    def arrays(self, M=Matrix.Identity(4)):
        V, T = rf_headless.module('geometry.contour_ops').mesh_arrays(self.me, M)
        return V, T, MV().triangle_normals(V, T)

    def test_arrays_world_space(self):
        V, T, N = self.arrays(Matrix.Translation((5, 0, 0)))
        self.assertEqual(V.shape[1], 3)
        self.assertAlmostEqual(V[:, 0].mean(), 5.0, places=3)
        self.assertEqual(len(T), len(N))
        self.assertTrue(np.allclose(np.linalg.norm(N, axis=1), 1.0))

    def test_plane_segments_lie_on_plane_and_form_the_circle(self):
        V, T, N = self.arrays()
        for normal in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0)):
            segs = MV().plane_segments(V, T, N, (0, 0, 0), normal)
            n = np.array(normal, float) / np.linalg.norm(normal)
            self.assertGreater(len(segs), 16, normal)
            self.assertLess(abs(segs.reshape(-1, 3) @ n).max(), 1e-6, normal)
            # a closed loop around the sphere: total length near the circle, nothing missing
            length = np.linalg.norm(segs[:, 1] - segs[:, 0], axis=1).sum()
            self.assertGreater(length, 2 * np.pi * 0.95, (normal, length))
            self.assertLess(length, 2 * np.pi * 1.01, (normal, length))

    def test_vertices_exactly_on_plane_are_not_dropped(self):
        """A UV sphere has a vertex row in the x = 0 plane: the crossing line is drawn once, complete."""
        V, T, N = self.arrays()
        V = V.copy()
        V[np.abs(V[:, 0]) < 1e-6, 0] = 0.0
        segs = MV().plane_segments(V, T, N, (0, 0, 0), (1, 0, 0))
        length = np.linalg.norm(segs[:, 1] - segs[:, 0], axis=1).sum()
        self.assertGreater(length, 2 * np.pi * 0.95)
        self.assertLess(length, 2 * np.pi * 1.01)          # not drawn twice

    def test_plane_missing_the_mesh_gives_nothing(self):
        V, T, N = self.arrays()
        self.assertEqual(len(MV().plane_segments(V, T, N, (0, 0, 5), (0, 0, 1))), 0)
        self.assertEqual(len(MV().plane_segments(V, np.zeros((0, 3), int), N[:0], (0, 0, 0), (1, 0, 0))), 0)

    def test_offset_along_normals(self):
        V, T, N = self.arrays()
        segs = MV().plane_segments(V, T, N, (0, 0, 0), (1, 0, 0), offset=0.01)
        r = np.linalg.norm(segs.reshape(-1, 3), axis=1)
        self.assertTrue((r > 0.99).all())                    # nudged outward, off the surface

    def test_side_triangles(self):
        V, T, N = self.arrays()
        for axis, side in MV().MIRRORED_SIDE.items():
            normal = {'x': (1, 0, 0), 'y': (0, 1, 0), 'z': (0, 0, 1)}[axis]
            tris = MV().side_triangles(V, T, N, (0, 0, 0), normal, side)
            c = tris.mean(axis=1) @ np.array(normal, float)
            self.assertTrue((c * side > 0).all(), axis)
            self.assertTrue(0.4 * len(T) < len(tris) < 0.6 * len(T), (axis, len(tris), len(T)))

    def test_transformed_plane(self):
        """The mirror plane follows the target's frame (origin, rotated normal)."""
        V, T, N = self.arrays()
        R = Matrix.Rotation(0.5, 3, 'Z')
        normal = tuple(R @ __import__('mathutils').Vector((1, 0, 0)))
        segs = MV().plane_segments(V, T, N, (0.2, 0, 0), normal)
        d = (segs.reshape(-1, 3) - np.array((0.2, 0, 0))) @ np.array(normal)
        self.assertLess(abs(d).max(), 1e-6)

    def test_dense_mesh_is_fast(self):
        """262k-face source: Edge and Face geometry each well under a second (done once, not per frame)."""
        bpy.data.meshes.remove(self.me)
        self.me = sphere_mesh(u=724, v=362)
        V, T, N = self.arrays()
        t = time.perf_counter()
        segs = MV().plane_segments(V, T, N, (0, 0, 0), (1, 0, 0))
        t_edge = time.perf_counter() - t
        t = time.perf_counter()
        tris = MV().side_triangles(V, T, N, (0, 0, 0), (1, 0, 0), -1)
        t_face = time.perf_counter() - t
        self.assertGreater(len(segs), 0)
        self.assertGreater(len(tris), 0)
        self.assertLess(t_edge, 1.0)
        self.assertLess(t_face, 1.0)


class TestMirrorVizCache(unittest.TestCase):
    def test_rebuild_only_on_key_change(self):
        c = MV().MirrorVizCache()
        calls = []
        def compute():
            calls.append(1)
            return {'mode': 'Edge', 'axes': {}}
        self.assertTrue(c.rebuild_if_needed(('Edge', ('x',)), compute))
        for _ in range(5):
            self.assertFalse(c.rebuild_if_needed(('Edge', ('x',)), compute))
        self.assertTrue(c.rebuild_if_needed(('Edge', ('x', 'y')), compute))
        self.assertTrue(c.rebuild_if_needed(('Face', ('x', 'y')), compute))
        self.assertEqual(len(calls), 3)
        c.clear()
        self.assertIsNone(c.geometry)
        self.assertTrue(c.rebuild_if_needed(('Face', ('x', 'y')), compute))


if __name__ == '__main__':
    unittest.main()
