"""B: shared Curve Handle System core (rfmesh/curve_handles.py, M19)."""

import math
import unittest

import bmesh
from mathutils import Matrix, Vector

from tests.blender import rf_headless

IDENT = lambda co: Vector(co)


def C():
    return rf_headless.module('retopoflow.rfmesh.curve_handles')


def chain(bm, pts, closed=False):
    vs = [bm.verts.new(p) for p in pts]
    es = [bm.edges.new((a, b)) for a, b in zip(vs, vs[1:] + (vs[:1] if closed else []))]
    for e in es: e.smooth = True; e.select = True
    for v in vs: v.select = True
    return vs, es


def grid(n, m=None):
    m = n if m is None else m
    bm = bmesh.new()
    vs = [[bm.verts.new((i, j, 0)) for j in range(m + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(m):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    return bm, vs


def topo(bm):
    bm.verts.index_update()
    return (len(bm.verts), len(bm.edges), len(bm.faces), sorted(tuple(sorted(v.index for v in e.verts)) for e in bm.edges))


class Base(unittest.TestCase):
    def setUp(self):
        self.C = C()

    def one(self, bm, M=Matrix.Identity(4)):
        paths = self.C.paths_from_selection(bm, lambda co: M @ Vector(co))
        self.assertEqual(len(paths), 1)
        return paths[0], self.C.CurveHandleSet(paths[0], spacing=3)

    def start(self, path, M=Matrix.Identity(4)):
        return {v: M @ v.co for v, _, _ in path.followers}

    def samples(self, hs):
        return [p.copy() for p in hs.sample(10)]


class TestCore(Base):
    def curved(self, closed=False, n=13):
        bm = bmesh.new()
        if closed:
            pts = [(2 * math.cos(2 * math.pi * k / n), 1.2 * math.sin(2 * math.pi * k / n), 0) for k in range(n)]
        else:
            pts = [(k * 0.5, math.sin(k * 0.4), 0) for k in range(n)]
        vs, es = chain(bm, pts, closed)
        return bm, vs

    def test_no_edit_no_movement(self):
        for closed in (False, True):
            bm, vs = self.curved(closed)
            path, hs = self.one(bm)
            st = self.start(path)
            new = self.C.apply(hs, st)
            self.assertLess(max((new[v] - st[v]).length for v in st), 1e-9)
            bm.free()

    def test_move_point_is_local_and_exact(self):
        bm, vs = self.curved(False, n=19)
        path, hs = self.one(bm)
        t0 = topo(bm)
        k = len(hs.ctrl) // 2
        i = hs.ctrl[k].index
        d = Vector((0, 0.7, 0))
        hs.move_point(k, hs.ctrl[k].pos + d)
        st = self.start(path)
        new = self.C.apply(hs, st)
        self.assertLess((new[vs[i]] - (st[vs[i]] + d)).length, 1e-6)              # the control's vertex follows exactly
        far = [vs[j] for j in range(len(vs)) if abs(j - i) > 2 * 3 + 1]
        self.assertTrue(far and all((new[v] - st[v]).length < 1e-9 for v in far))   # 2 segments each side at most
        self.assertEqual(topo(bm), t0)
        bm.free()

    def test_closed_loop_continuity(self):
        bm, vs = self.curved(True, n=12)
        path, hs = self.one(bm)
        self.assertLess(len(hs.ctrl), len(vs))
        s_last = hs.segments() - 1
        self.assertLess((hs.eval_param(s_last, 1.0) - hs.eval_param(0, 0.0)).length, 1e-9)   # seam closes
        hs.move_point(0, hs.ctrl[0].pos + Vector((0.5, 0, 0)))
        a, b = hs.eval_param(s_last, 0.999), hs.eval_param(0, 0.001)
        self.assertLess((a - b).length, 0.02)                                                # no kink / gap at the seam
        bm.free()

    def test_insert_keeps_the_curve_and_the_mesh(self):
        for closed in (False, True):
            bm, vs = self.curved(closed)
            path, hs = self.one(bm)
            on_curve = hs.eval_param(1, 0.37)
            before = self.samples(hs)
            n0 = len(hs.ctrl)
            k = hs.insert(1, 0.37)
            self.assertEqual(len(hs.ctrl), n0 + 1)
            st = self.start(path)
            new = self.C.apply(hs, st)
            self.assertLess(max((new[v] - st[v]).length for v in st), 1e-6)
            self.assertLess((hs.eval_param(k, 0.0) - on_curve).length, 1e-6)              # the new point is on the old curve (float32)
            after = [hs.eval_param(s, t) for s in range(hs.segments()) for t in (0.25, 0.5, 0.75)]
            self.assertLess(max(min((a - b).length for b in self.C.CurveHandleSet(path, spacing=3).sample(200) ) for a in after[:6]), 0.02)
            bm.free()

    def test_insert_on_the_closed_wrap_segment_and_then_move(self):
        '''Hotfix: insertion on the segment from the last control point back to the first (closed
        loops), then moving the inserted point: the curve is unchanged by the insertion, the seam
        stays closed, only the inserted point's neighbourhood moves, the topology never changes.'''
        bm, vs = self.curved(True, n=18)                                  # (path points inside the wrap segment)
        path, hs = self.one(bm)
        t0 = topo(bm)
        s = hs.segments() - 1
        on_curve = hs.eval_param(s, 0.42)
        st = self.start(path)
        k = hs.insert(s, 0.42)
        self.assertEqual(k, len(hs.ctrl) - 1)                                        # appended after the last point
        self.assertLess((hs.ctrl[k].pos - on_curve).length, 1e-6)
        new = self.C.apply(hs, st)
        self.assertLess(max((new[v] - st[v]).length for v in st), 1e-6)              # no mesh change by inserting
        self.assertLess((hs.eval_param(hs.segments() - 1, 1.0) - hs.ctrl[0].pos).length, 1e-9)   # seam still closed
        hi, ho = hs.handles(k)
        self.assertLess((ho - hs.ctrl[k].pos).normalized().dot((hs.ctrl[k].pos - hi).normalized()), 1.0 + 1e-9)
        self.assertGreater((ho - hs.ctrl[k].pos).normalized().dot((hs.ctrl[k].pos - hi).normalized()), 0.999)   # smooth (aligned handles)
        hs.move_point(k, hs.ctrl[k].pos + Vector((0.3, 0.3, 0)))
        new = self.C.apply(hs, st)
        moved = [i for i, v in enumerate(vs) if (new[v] - st[v]).length > 1e-6]
        self.assertTrue(moved and len(moved) < len(vs))                               # local
        self.assertEqual(topo(bm), t0)
        bm.free()

    def test_remove_point(self):
        bm, vs = self.curved(False, n=19)
        path, hs = self.one(bm)
        with self.assertRaises(self.C.CurveError): hs.remove(0)
        with self.assertRaises(self.C.CurveError): hs.remove(len(hs.ctrl) - 1)
        n0 = len(hs.ctrl)
        hs.remove(2)
        self.assertEqual(len(hs.ctrl), n0 - 1)
        st = self.start(path)
        new = self.C.apply(hs, st)
        new2 = self.C.apply(hs, st)
        self.assertEqual([tuple(new[v]) for v in vs], [tuple(new2[v]) for v in vs])       # deterministic
        self.assertTrue((new[vs[0]] - st[vs[0]]).length < 1e-9 and (new[vs[-1]] - st[vs[-1]]).length < 1e-9)
        bm.free()

    def test_type_switching(self):
        bm, vs = self.curved(False, n=19)
        path, hs = self.one(bm)
        k = 2
        before = self.samples(hs)
        for kind in ('VECTOR', 'CORNER'):
            hs.set_kind(k, kind)
            after = self.samples(hs)
            self.assertLess(max((a - b).length for a, b in zip(before, after)), 1e-9, kind)   # unchanged
        others = [c.copy() for j, c in enumerate(hs.ctrl) if j != k]
        hs.move_handle(k, 'out', hs.handles(k)[1] + Vector((0, 0.5, 0)))
        self.assertEqual(hs.ctrl[k].kind, 'CORNER')
        self.assertTrue(all((a.pos - b.pos).length == 0 for a, b in zip(others, [c for j, c in enumerate(hs.ctrl) if j != k])))
        hs.set_kind(4, 'AUTO')                                                            # (already auto: no-op)
        hs.move_handle(4, 'in', hs.handles(4)[0] + Vector((0, 0.3, 0)))
        self.assertEqual(hs.ctrl[4].kind, 'VECTOR')                                       # dragging an auto handle aligns it
        hi, ho = hs.handles(4)
        c = hs.ctrl[4].pos
        self.assertLess(abs((hi - c).normalized().dot((ho - c).normalized()) + 1), 1e-6)  # aligned
        bm.free()

    def test_sharp_corner_is_a_corner_point(self):
        bm = bmesh.new()
        vs, es = chain(bm, [(0, 0, 0), (1, 0, 0), (2, 0, 0), (3, 0, 0), (3, 1, 0), (3, 2, 0), (3, 3, 0)])
        path, hs = self.one(bm)
        ks = [c for c in hs.ctrl if c.index == 3]
        self.assertTrue(ks and ks[0].kind == 'CORNER')
        bm.free()

    def test_stale_after_topology_change(self):
        bm, vs = self.curved(False)
        path, hs = self.one(bm)
        self.assertFalse(path.stale())
        bmesh.ops.delete(bm, geom=[vs[4]], context='VERTS')
        self.assertTrue(path.stale())
        bm.free()


class TestAdapters(Base):
    def test_selection_kinds(self):
        bm, vs = grid(4)
        vs[1][1].select = True
        self.assertEqual(self.C.paths_from_selection(bm, IDENT), [])                      # a single vertex: no handles
        for e in bm.edges:
            e.select = all(abs(v.co.y - 2) < 1e-6 for v in e.verts) or all(abs(v.co.x - 2) < 1e-6 and v.co.y >= 2 for v in e.verts)
        kinds = [p.kind for p in self.C.paths_from_selection(bm, IDENT)]
        self.assertEqual(kinds, ['EDGES'] * 3)                                           # a T: split at the branch
        bm.free()

    def test_face_strip_width(self):
        bm, vs = grid(5, 1)
        for f in bm.faces: f.select = True
        path, hs = self.one(bm)
        self.assertEqual(path.kind, 'FACE_STRIP')
        t0 = topo(bm)
        for k in range(len(hs.ctrl)): hs.scale_point(k, 2.0)
        st = self.start(path)
        new = self.C.apply(hs, st)
        for v in st:
            self.assertAlmostEqual(abs(new[v].y - 0.5), 1.0, places=5)                     # width doubled about the centre line
            self.assertAlmostEqual(new[v].x, st[v].x, places=5)
        self.assertEqual(topo(bm), t0)
        bm.free()

    def test_face_selection_rules(self):
        """1 or 2 faces, an L-turn and a 2x2 patch give no curve; 3+ quads in a row give a face strip."""
        bm, vs = grid(6)
        def sel(pred):
            for f in bm.faces: f.select = pred(f)
            return [p.kind for p in self.C.paths_from_selection(bm, IDENT)]
        cx = lambda f: f.calc_center_median().x
        cy = lambda f: f.calc_center_median().y
        self.assertEqual(sel(lambda f: cx(f) < 1 and cy(f) < 1), [])                                   # 1 face
        self.assertEqual(sel(lambda f: cx(f) < 2 and cy(f) < 1), [])                                   # 2 faces
        self.assertEqual(sel(lambda f: cx(f) < 3 and cy(f) < 1), ['FACE_STRIP'])                       # 3 in a row
        self.assertEqual(sel(lambda f: cy(f) < 1), ['FACE_STRIP'])                                     # a long strip
        self.assertEqual(sel(lambda f: (cx(f) < 2 and cy(f) < 1) or (1 < cx(f) < 2 and cy(f) < 2)), [])  # an L-turn
        self.assertEqual(sel(lambda f: cx(f) < 2 and cy(f) < 2), [])                                   # a 2x2 patch
        path = self.C.paths_from_selection(bm, IDENT) if sel(lambda f: cy(f) < 1) else []
        self.assertEqual(len(path[0].points), 6)                                                        # ordered: one point per face
        bm.free()

    def test_non_uniform_scale_and_surface(self):
        M = Matrix.Diagonal((1.0, 2.0, 0.5, 1.0)) @ Matrix.Rotation(0.6, 4, 'Z')
        bm = bmesh.new()
        vs, es = chain(bm, [M.inverted() @ Vector((k, 0, 0.02)) for k in range(9)])
        path, hs = self.one(bm, M)
        k = len(hs.ctrl) // 2
        i = hs.ctrl[k].index
        hs.move_point(k, hs.ctrl[k].pos + Vector((0, 1, 0)))
        st = self.start(path, M)
        surface = lambda p: (Vector((p.x, p.y, 0)), Vector((0, 0, 1)))
        new = self.C.apply(hs, st, surface=surface, offsets={v: 0.02 for v in st})
        self.assertLess((new[vs[i]] - (st[vs[i]] + Vector((0, 1, 0)))).length, 1e-5)      # world delta, offset kept
        self.assertTrue(all(abs(p.z - 0.02) < 1e-9 for p in new.values()))
        bm.free()


if __name__ == '__main__':
    unittest.main()
