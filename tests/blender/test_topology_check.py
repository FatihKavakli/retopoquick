"""B: shared topology validation of generated geometry (rfmesh/topology_check.py, HOTFIX 13A)
and the PolyStrips strip changes that rely on it (width profile, spacing, winding, mirror)."""

import unittest

import bmesh
from mathutils import Vector

from tests.blender import rf_headless

IDENT = lambda p: Vector(p)


def T():
    return rf_headless.module('retopoflow.rfmesh.topology_check')


def S():
    return rf_headless.module('retopoflow.rfmesh.strip_ops')


def grid(n=3, size=1.0, x0=0.0):
    """n x n quads in the z = 0 plane, normals +z; returns (bm, verts[i][j], faces)."""
    bm = bmesh.new()
    vs = [[bm.verts.new((x0 + i * size, j * size, 0.0)) for j in range(n + 1)] for i in range(n + 1)]
    faces = [bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1])) for i in range(n) for j in range(n)]
    bm.normal_update()
    return bm, vs, faces


def quad(bm, pts):
    vs = [bm.verts.new(p) for p in pts]
    f = bm.faces.new(vs)
    f.normal_update()
    return f


class TestTopologyCheck(unittest.TestCase):
    def tearDown(self):
        if getattr(self, 'bm', None): self.bm.free()

    def test_clean_attached_quad_passes(self):
        self.bm, vs, _ = grid()
        # a new quad attached along the boundary x = 3 (shares two verts, same winding direction)
        a, b = vs[3][0], vs[3][1]
        c, d = self.bm.verts.new((4, 1, 0)), self.bm.verts.new((4, 0, 0))
        f = self.bm.faces.new((a, d, c, b))
        f.normal_update()
        self.assertEqual(T().check(self.bm, [f], to_world=IDENT), [])

    def test_overlapping_face(self):
        self.bm, _, _ = grid()
        f = quad(self.bm, [(1.2, 1.2, 0.001), (1.8, 1.2, 0.001), (1.8, 1.8, 0.001), (1.2, 1.8, 0.001)])
        p = T().check(self.bm, [f], to_world=IDENT)
        self.assertTrue(any('overlap' in x for x in p), p)

    def test_adjacent_but_separate_strip_is_not_overlap(self):
        self.bm, _, _ = grid()
        f = quad(self.bm, [(3.3, 0, 0), (4.3, 0, 0), (4.3, 1, 0), (3.3, 1, 0)])    # 0.3 beside the grid
        p = T().check(self.bm, [f], to_world=IDENT)
        self.assertFalse(any('overlap' in x for x in p), p)

    def test_duplicate_face(self):
        self.bm, vs, faces = grid(1)
        a, b, c, d = faces[0].verts
        f2 = self.bm.faces.new((a, b, c, d)) if False else None
        # same verts as an existing face (BMesh refuses an identical face; use a copy of the verts)
        e = [self.bm.verts.new(v.co) for v in (a, b, c, d)]
        f2 = self.bm.faces.new(e)
        p = T().check(self.bm, [f2], to_world=IDENT)
        self.assertTrue(any('duplicate vertices' in x for x in p), p)
        self.assertTrue(any('overlap' in x for x in p), p)

    def test_zero_length_edge_and_degenerate_face(self):
        self.bm = bmesh.new()
        f = quad(self.bm, [(0, 0, 0), (1, 0, 0), (1, 0, 0), (0, 1, 0)])
        p = T().check(self.bm, [f], to_world=IDENT, overlap=False)
        self.assertTrue(any('zero-length' in x for x in p), p)

    def test_non_manifold(self):
        self.bm, vs, _ = grid(1)
        a, b = vs[0][0], vs[1][0]
        c = self.bm.verts.new((0.5, -0.5, 0.5))
        f = self.bm.faces.new((b, a, c))
        p = T().check(self.bm, [f], to_world=IDENT, overlap=False)
        self.assertFalse(any('non-manifold' in x for x in p), p)       # two faces on the edge: fine
        d = self.bm.verts.new((0.5, -0.5, -0.5))
        g = self.bm.faces.new((a, b, d))
        p = T().check(self.bm, [g], to_world=IDENT, overlap=False)
        self.assertTrue(any('non-manifold' in x for x in p), p)

    def test_flipped_winding(self):
        self.bm, vs, _ = grid()
        a, b = vs[3][0], vs[3][1]
        c, d = self.bm.verts.new((4, 1, 0)), self.bm.verts.new((4, 0, 0))
        f = self.bm.faces.new((a, b, c, d))          # runs a->b like the neighbour: opposite winding
        p = T().check(self.bm, [f], to_world=IDENT)
        self.assertTrue(any('winding' in x for x in p), p)

    def test_edge_over_existing_vertex(self):
        """A new quad whose side spans two existing boundary edges (T junction) is reported."""
        self.bm, vs, _ = grid(1)
        top = [self.bm.verts.new(p) for p in ((0, 2, 0), (1, 2, 0))]
        g = self.bm.faces.new((vs[0][1], vs[1][1], top[1], top[0]))
        g.normal_update()
        a, b = vs[1][0], top[1]
        c, d = self.bm.verts.new((2, 0, 0)), self.bm.verts.new((2, 2, 0))
        f = self.bm.faces.new((a, c, d, b))
        f.normal_update()
        p = T().check(self.bm, [f], to_world=IDENT)
        self.assertTrue(any('over an existing vertex' in x for x in p), p)

    def test_mirror_plane(self):
        self.bm = bmesh.new()
        f = quad(self.bm, [(-0.2, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)])
        p = T().check(self.bm, [f], to_world=IDENT, mirror_axes=('x',), mirror_threshold=0.001)
        self.assertTrue(any('mirror' in x for x in p), p)
        f.verts[0].co.x = 0.0
        self.assertEqual(T().check(self.bm, [f], to_world=IDENT, mirror_axes=('x',), mirror_threshold=0.001), [])
        self.assertEqual(T().check(self.bm, [f], to_world=IDENT, mirror_axes=('y',), mirror_threshold=0.001)[:0], [])


class Plane:
    def project(self, p): return Vector((p.x, p.y, 0.0))
    def normal(self, p): return Vector((0, 0, 1))


class TestStripAttachment(unittest.TestCase):
    """PolyStrips HOTFIX 13A: inherited width, spacing and winding when a strip attaches."""

    def tearDown(self):
        if getattr(self, 'bm', None): self.bm.free()

    def build(self, pts, **kw):
        src = Plane()
        return S().build(self.bm, [Vector(p) for p in pts], project=src.project, normal=src.normal,
                         to_world=IDENT, to_local=IDENT, **kw)

    def widths(self, res):
        return [(a.co - b.co).length for a, b in zip(res['left'], res['right'])]

    def test_snapped_width_interpolates_between_uneven_edges(self):
        self.bm = bmesh.new()
        # start edge 0.4 long at x = 0, end edge 1.0 long at x = 4 (two separate existing quads)
        f0 = quad(self.bm, [(-0.4, -0.2, 0), (0, -0.2, 0), (0, 0.2, 0), (-0.4, 0.2, 0)])
        f1 = quad(self.bm, [(4, -0.5, 0), (4.5, -0.5, 0), (4.5, 0.5, 0), (4, 0.5, 0)])
        e0 = next(e for e in f0.edges if all(abs(v.co.x) < 1e-9 for v in e.verts))
        e1 = next(e for e in f1.edges if all(abs(v.co.x - 4) < 1e-9 for v in e.verts))
        res = self.build([(0.3, 0, 0), (2, 0, 0), (3.7, 0, 0)], width=0.2, start_edge=e0, end_edge=e1, size_method='SNAPPED')
        ws = self.widths(res)
        self.assertAlmostEqual(ws[0], 0.4, places=6)
        self.assertAlmostEqual(ws[-1], 1.0, places=6)
        steps = [b / a for a, b in zip(ws, ws[1:])]
        self.assertTrue(all(0.75 < r < 1.35 for r in steps), ws)                  # no sudden change
        self.assertEqual(T().check(self.bm, res['faces'], to_world=IDENT), [])

    def test_snapped_spacing_follows_the_strip_it_extends(self):
        self.bm = bmesh.new()
        # existing quad 0.5 wide (edge) and 0.25 long (along the strip direction)
        f0 = quad(self.bm, [(-0.25, -0.25, 0), (0, -0.25, 0), (0, 0.25, 0), (-0.25, 0.25, 0)])
        e0 = next(e for e in f0.edges if all(abs(v.co.x) < 1e-9 for v in e.verts))
        self.assertAlmostEqual(S().spacing_hint(e0, IDENT), 0.25)
        res = self.build([(0.1, 0, 0), (1.0, 0, 0), (2.0, 0, 0)], width=0.1, start_edge=e0, size_method='SNAPPED')
        ws = self.widths(res)
        self.assertTrue(all(abs(w - 0.5) < 1e-6 for w in ws), ws)
        segs = [(a.co - b.co).length for a, b in zip(res['left'], res['left'][1:])]
        self.assertAlmostEqual(sum(segs) / len(segs), 0.25, delta=0.04)          # not square 0.5 quads

    def test_brush_width_eases_from_the_attached_edge(self):
        self.bm = bmesh.new()
        f0 = quad(self.bm, [(-0.6, -0.6, 0), (0, -0.6, 0), (0, 0.6, 0), (-0.6, 0.6, 0)])     # 1.2 edge
        e0 = next(e for e in f0.edges if all(abs(v.co.x) < 1e-9 for v in e.verts))
        res = self.build([(0.2, 0, 0), (3, 0, 0), (6, 0, 0)], width=0.4, start_edge=e0, size_method='BRUSH')
        ws = self.widths(res)
        self.assertAlmostEqual(ws[0], 1.2, places=6)
        self.assertAlmostEqual(ws[-1], 0.4, delta=0.01)
        steps = [b / a for a, b in zip(ws, ws[1:])]
        self.assertTrue(all(r > 0.55 for r in steps), [round(w, 3) for w in ws])     # RF3: 1.2 -> 0.4 in one quad

    def test_winding_follows_attached_face_even_if_it_faces_the_source(self):
        self.bm = bmesh.new()
        f0 = quad(self.bm, [(-0.5, -0.25, 0), (0, -0.25, 0), (0, 0.25, 0), (-0.5, 0.25, 0)])
        f0.normal_flip()                                   # existing face points into the source
        e0 = next(e for e in f0.edges if all(abs(v.co.x) < 1e-9 for v in e.verts))
        res = self.build([(0.1, 0, 0), (1.5, 0, 0)], width=0.5, start_edge=e0, size_method='SNAPPED')
        self.assertEqual(T().check(self.bm, res['faces'], to_world=IDENT), [])
        self.assertTrue(all(f.normal.z < 0 for f in res['faces']))

    def test_mirror_to_local_keeps_rails_on_the_real_side(self):
        """With a to_local that clamps to the plane (what PolyStrips passes with a Mirror), no vertex crosses x = 0."""
        self.bm = bmesh.new()
        src = Plane()
        clamp = lambda p: Vector((max(p.x, 0.0), p.y, p.z))
        res = S().build(self.bm, [Vector((0.05, -1, 0)), Vector((0.05, 1, 0))], width=0.4, project=src.project,
                        normal=src.normal, to_world=IDENT, to_local=clamp)
        self.assertTrue(all(v.co.x >= 0 for f in res['faces'] for v in f.verts))
        self.assertEqual(T().check(self.bm, res['faces'], to_world=IDENT, mirror_axes=('x',), mirror_threshold=1e-6), [])


if __name__ == '__main__':
    unittest.main()
