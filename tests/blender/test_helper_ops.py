"""B: helper operations behind the standalone operators (rfmesh/helper_ops.py, M18)."""

import math
import unittest

import bmesh
from mathutils import Matrix, Vector

from tests.blender import rf_headless


def H():
    return rf_headless.module('retopoflow.rfmesh.helper_ops')


def O():
    return rf_headless.module('retopoflow.rfmesh.mesh_ops')


IDENT = lambda co: Vector(co)


def grid(n=6, m=None, size=1.0):
    m = n if m is None else m
    bm = bmesh.new()
    vs = [[bm.verts.new((i * size, j * size, 0)) for j in range(m + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(m):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    bm.normal_update()
    return bm, vs


def chain(bm, pts):
    vs = [bm.verts.new(p) for p in pts]
    es = [bm.edges.new((a, b)) for a, b in zip(vs, vs[1:])]
    for e in es: e.smooth = True                  # (as in Blender meshes: not marked sharp)
    return vs, es


def topo(bm):
    bm.verts.index_update()
    return (len(bm.verts), len(bm.edges), len(bm.faces), sorted(tuple(sorted(v.index for v in e.verts)) for e in bm.edges))


class Base(unittest.TestCase):
    def setUp(self):
        self.H = H()

    def valid(self, bm):
        self.assertEqual(O().validate(bm), [])


class TestSelectionAnalysis(Base):
    def test_paths(self):
        bm = bmesh.new()
        a, ea = chain(bm, [(i, 0, 0) for i in range(4)])
        b, eb = chain(bm, [(i, 5, 0) for i in range(3)])
        branch = bm.verts.new((1, -1, 0)); eb2 = bm.edges.new((a[1], branch))
        paths = self.H.edge_paths(ea + eb + [eb2])
        lens = sorted(len(p) for p, closed in paths)
        self.assertEqual(lens, [2, 2, 3, 3])          # T split at the branch: 1, 2 edges + the other chain
        self.assertTrue(all(not c for _, c in paths))
        ring = [bm.verts.new((math.cos(k), math.sin(k), 3)) for k in range(6)]
        er = [bm.edges.new((ring[k], ring[(k + 1) % 6])) for k in range(6)]
        closed = [p for p, c in self.H.edge_paths(er) if c]
        self.assertEqual(len(closed), 1); self.assertEqual(len(closed[0]), 6)
        bm.free()


class TestEven(Base):
    def test_straight_uneven_chain(self):
        bm = bmesh.new()
        vs, es = chain(bm, [(x, 0, 0) for x in (0, 0.3, 1.9, 2.2, 4.0)])
        self.H.even_edges(bm, es, to_world=IDENT, to_local=IDENT)
        self.assertEqual([round(v.co.x, 5) for v in vs], [0, 1, 2, 3, 4])
        bm.free()

    def test_curved_chain_keeps_its_curve(self):
        bm = bmesh.new()
        angs = [0, 0.1, 0.2, 0.9, 1.0, 1.5]
        vs, es = chain(bm, [(2 * math.cos(a), 2 * math.sin(a), 0) for a in angs])
        self.H.even_edges(bm, es, to_world=IDENT, to_local=IDENT, smooth=True)
        r = [v.co.length for v in vs]
        sag = 2 * (1 - math.cos(0.7 / 2))                                   # the largest original chord's sag
        self.assertTrue(all(2 - sag - 1e-6 <= x <= 2.01 for x in r), r)     # stays on the curve's band
        mid = vs[2].co
        a, c = vs[0].co, vs[-1].co
        self.assertGreater((mid - (a + (c - a) * ((mid - a).dot(c - a) / (c - a).length_squared))).length, 0.3)   # not flattened
        steps = [(b.co - a.co).length for a, b in zip(vs, vs[1:])]
        self.assertLess(max(steps) - min(steps), 0.05)
        bm.free()

    def test_sharp_corner_is_kept(self):
        bm = bmesh.new()
        vs, es = chain(bm, [(0, 0, 0), (0.2, 0, 0), (2, 0, 0), (2, 0.5, 0), (2, 2, 0)])
        self.H.even_edges(bm, es, to_world=IDENT, to_local=IDENT, angle=45)
        self.assertEqual(tuple(round(c, 6) for c in vs[2].co), (2, 0, 0))    # the corner
        self.assertAlmostEqual(vs[1].co.x, 1.0, places=5)
        self.assertAlmostEqual(vs[3].co.y, 1.0, places=5)
        bm.free()

    def test_closed_and_multiple_loops(self):
        bm = bmesh.new()
        es_all = []
        for z in (0, 1):
            angs = [0, 0.6, 1.0, 2.6, 3.6, 5.0]
            vs = [bm.verts.new((math.cos(a), math.sin(a), z)) for a in angs]
            es_all += [bm.edges.new((vs[k], vs[(k + 1) % 6])) for k in range(6)]
        for e in es_all: e.smooth = True
        moved, paths = self.H.even_edges(bm, es_all, to_world=IDENT, to_local=IDENT, smooth=True)
        self.assertEqual(sorted(c for _, c in paths), [True, True])
        for verts, _ in paths:
            steps = [(verts[(k + 1) % 6].co - verts[k].co).length for k in range(6)]
            self.assertLess(max(steps) - min(steps), 0.1)
            self.assertEqual(len({round(v.co.z, 6) for v in verts}), 1)      # loops not mixed
        bm.free()

    def test_non_uniform_scale_world_spacing(self):
        M = Matrix.Diagonal((1.0, 2.0, 0.5, 1.0)) @ Matrix.Rotation(0.4, 4, 'Z')
        Mi = M.inverted()
        bm = bmesh.new()
        vs, es = chain(bm, [Mi @ Vector((x, 0, 0)) for x in (0, 0.2, 2.5, 3.0, 4.0)])
        self.H.even_edges(bm, es, to_world=lambda co: M @ Vector(co), to_local=lambda p: Mi @ Vector(p))
        w = [M @ v.co for v in vs]
        self.assertEqual([round(p.x, 4) for p in w], [0, 1, 2, 3, 4])
        bm.free()

    def test_face_region_evens_inside_border_fixed(self):
        import random
        rnd = random.Random(1)
        bm, vs = grid(6)
        for i in range(1, 6):
            for j in range(1, 6):
                vs[i][j].co.x += rnd.uniform(-0.3, 0.3); vs[i][j].co.y += rnd.uniform(-0.3, 0.3)
        faces = [f for f in bm.faces if all(1 <= v.co.x + 0.5 and v.co.x <= 5.5 for v in f.verts)]
        border0 = {v: v.co.copy() for v in bm.verts if v.is_boundary}
        def cv():
            ls = [e.calc_length() for e in bm.edges]
            m = sum(ls) / len(ls)
            return (sum((l - m) ** 2 for l in ls) / len(ls)) ** 0.5 / m
        c0 = cv()
        t0 = topo(bm)
        surface = lambda p: (Vector((p.x, p.y, 0)), Vector((0, 0, 1)))
        self.H.even_faces(bm, list(bm.faces), to_world=IDENT, to_local=IDENT, surface=surface, iterations=20)
        self.assertLess(cv(), c0 * 0.5)
        self.assertTrue(all((v.co - p).length == 0 for v, p in border0.items()))
        self.assertEqual(topo(bm), t0)
        self.valid(bm)
        bm.free()


class TestRelax(Base):
    def jitter_grid(self):
        import random
        rnd = random.Random(4)
        bm, vs = grid(6)
        for v in bm.verts:
            if not v.is_boundary:
                v.co.x += rnd.uniform(-0.3, 0.3); v.co.y += rnd.uniform(-0.3, 0.3)
            elif 0 < v.co.x < 6 and v.co.y == 0:
                v.co.x += rnd.uniform(-0.3, 0.3)
        return bm

    def cv(self, bm):
        ls = [e.calc_length() for e in bm.edges]
        m = sum(ls) / len(ls)
        return (sum((l - m) ** 2 for l in ls) / len(ls)) ** 0.5 / m

    def test_iterations_are_progressive(self):
        surface = lambda p: (Vector((p.x, p.y, 0)), Vector((0, 0, 1)))
        res = []
        for it in (1, 5, 10):
            bm = self.jitter_grid()
            self.H.relax(bm, list(bm.verts), to_world=IDENT, to_local=IDENT, surface=surface, iterations=it)
            res.append(self.cv(bm)); self.valid(bm); bm.free()
        self.assertTrue(res[0] > res[1] > res[2], res)

    def test_boundary_modes(self):
        surface = lambda p: (Vector((p.x, p.y, 0)), Vector((0, 0, 1)))
        bm = self.jitter_grid()
        b0 = {v: v.co.copy() for v in bm.verts if v.is_boundary}
        self.H.relax(bm, list(bm.verts), to_world=IDENT, to_local=IDENT, surface=surface, iterations=10, boundary='FIXED')
        self.assertTrue(all((v.co - p).length == 0 for v, p in b0.items()))
        bm.free()
        bm = self.jitter_grid()
        self.H.relax(bm, list(bm.verts), to_world=IDENT, to_local=IDENT, surface=surface, iterations=10, boundary='SLIDE')
        bot = [v for v in bm.verts if v.is_boundary and abs(v.co.y) < 0.6 and 0.5 < v.co.x < 5.5]
        self.assertTrue(bot and all(abs(v.co.y) < 1e-6 for v in bot), [tuple(v.co) for v in bot])   # slid along y = 0
        self.valid(bm)
        bm.free()


class TestTwist(Base):
    def rings(self, n=4, k=8, M=Matrix.Identity(4)):
        bm = bmesh.new()
        loops = []
        for i in range(n):
            loops.append([bm.verts.new(M @ Vector((math.cos(2 * math.pi * j / k), math.sin(2 * math.pi * j / k), i))) for j in range(k)])
        for i in range(n - 1):
            for j in range(k):
                a, b = loops[i][j], loops[i][(j + 1) % k]
                bm.faces.new((a, b, loops[i + 1][(j + 1) % k], loops[i + 1][j]))
        edges = []
        for lp in loops:
            for j in range(k):
                e = O().edge_between(lp[j], lp[(j + 1) % k]) or bm.edges.new((lp[j], lp[(j + 1) % k]))
                e.smooth = True
                edges.append(e)
        return bm, loops, edges

    def test_interpolated_twist_about_the_local_axis(self):
        R = Matrix.Rotation(0.7, 4, 'X') @ Matrix.Diagonal((1.0, 2.0, 0.5, 1.0))
        Ri = R.inverted()
        Rr = Matrix.Rotation(0.7, 4, 'X')               # retain shape: a rotated round tube
        Ri = Rr.inverted()
        bm, loops, edges = self.rings(M=Rr)
        p0 = [[Ri @ v.co for v in lp] for lp in loops]
        t0 = topo(bm)
        tw = lambda co: R @ Vector(co); tl = lambda p: Ri @ Vector(p)
        # rigid rotation of a rotated, non-uniformly scaled tube: valid, topology unchanged
        bm2, loops2, edges2 = self.rings(M=R)
        t2 = topo(bm2)
        self.H.twist_loops(bm2, edges2, angle=math.radians(90), to_world=IDENT, to_local=IDENT, retain_shape=False)
        self.valid(bm2)
        self.assertEqual(topo(bm2), t2)
        # retain shape: vertices slide along their own loop; first loop untouched, last by a quarter turn
        self.H.twist_loops(bm, edges, angle=math.radians(90), to_world=IDENT, to_local=IDENT, retain_shape=True)
        now = [[Ri @ v.co for v in lp] for lp in loops]
        still = lambda i: all((a - b).length < 1e-5 for a, b in zip(now[i], p0[i]))
        def shifted(i, s): return all((a - p0[i][(j + s) % 8]).length < 1e-4 for j, a in enumerate(now[i]))
        start, end = (0, 3) if still(0) else (3, 0)                     # either end may be the start
        self.assertTrue(still(start))
        self.assertTrue(shifted(end, 2) or shifted(end, -2))            # 2 of 8 steps = 90 deg
        # interpolation: the inner loops turn 1/3 and 2/3 of the way (30 and 60 degrees)
        import math as _m
        def turn(i): return _m.degrees(_m.atan2(now[i][0].y, now[i][0].x) - _m.atan2(p0[i][0].y, p0[i][0].x)) % 360
        a = [min(turn(i), 360 - turn(i)) for i in range(4)]
        self.assertAlmostEqual(a[start], 0, places=3); self.assertAlmostEqual(a[end], 90, places=3)
        self.assertAlmostEqual(a[1], 30 if start == 0 else 60, delta=0.5)
        self.assertAlmostEqual(a[2], 60 if start == 0 else 30, delta=0.5)
        mid = [Ri @ v.co for v in loops[1]]
        self.assertTrue(all(abs(Vector((a.x, a.y)).length - 1.0) < 1 - math.cos(math.pi / 8) + 1e-4 for a in mid))   # on the octagon (its chord sag)
        self.assertEqual(topo(bm), t0)
        self.valid(bm)

    def test_rigid_rotation_follows_the_loop_axis(self):
        R = Matrix.Rotation(0.9, 4, 'Y')
        bm, loops, edges = self.rings(n=1, M=R)
        axis = R.to_3x3() @ Vector((0, 0, 1))
        c = sum((v.co for v in loops[0]), Vector()) / 8
        before = [v.co.copy() for v in loops[0]]
        self.H.twist_loops(bm, edges, angle=math.radians(45), to_world=IDENT, to_local=IDENT, retain_shape=False)
        for b, v in zip(before, loops[0]):
            self.assertAlmostEqual((b - c).dot(axis), (v.co - c).dot(axis), places=5)   # stays in its plane
        self.assertTrue(all((b - v.co).length > 0.1 for b, v in zip(before, loops[0])))

    def test_ambiguous_selection_is_refused(self):
        bm, loops, edges = self.rings(n=1)
        bm2 = bmesh.new()
        vs, es = chain(bm2, [(0, 0, 0), (1, 0, 0)])
        with self.assertRaises(self.H.HelperError):
            self.H.twist_loops(bm2, es, angle=1.0, to_world=IDENT, to_local=IDENT)


class TestDiamond(Base):
    def test_inner_chain_gives_quads_and_diamonds(self):
        bm, vs = grid(6)
        es = [O().edge_between(vs[i][3], vs[i + 1][3]) for i in range(2, 5)]
        nf = len(bm.faces)
        new = self.H.diamond_bevel(bm, es, width=0.25, to_world=IDENT, to_local=IDENT)
        self.valid(bm)
        self.assertTrue(all(len(f.verts) == 4 for f in bm.faces), [len(f.verts) for f in bm.faces if len(f.verts) != 4])
        self.assertEqual(len(bm.faces), nf + 2 * 3 + 2 - 2 + 2)     # rows (6) + splits at the ends; 2 diamonds
        tc = rf_headless.module('retopoflow.rfmesh.topology_check')
        self.assertEqual(tc.check(bm, list(bm.faces), to_world=IDENT), [])
        self.assertTrue(new)
        bm.free()

    def test_boundary_end_runs_straight_off(self):
        bm, vs = grid(6)
        es = [O().edge_between(vs[i][3], vs[i + 1][3]) for i in range(0, 3)]
        self.H.diamond_bevel(bm, es, width=0.25, to_world=IDENT, to_local=IDENT)
        self.valid(bm)
        self.assertTrue(all(len(f.verts) == 4 for f in bm.faces))
        bm.free()

    def test_unsupported_leaves_the_mesh_unchanged(self):
        bm, vs = grid(6)
        es = [O().edge_between(vs[3][3], vs[4][3]), O().edge_between(vs[3][3], vs[3][4])]     # an L (two paths? no: one bent chain)
        # make the end a pole: extra edge from vs[5][3]... use a branch instead (two paths)
        es.append(O().edge_between(vs[3][3], vs[2][3]))
        t0 = topo(bm)
        with self.assertRaises(self.H.HelperError):
            self.H.diamond_bevel(bm, es, to_world=IDENT, to_local=IDENT)
        self.assertEqual(topo(bm), t0)
        bm.free()


class TestRotateTopology(Base):
    def test_region_rotates_keeps_border_and_surface(self):
        bm, vs = grid(5)
        region = [f for f in bm.faces if all(1 <= v.co.x <= 4 and 1 <= v.co.y <= 4 for v in f.verts)]
        border = {v.co.to_tuple(5) for f in region for v in f.verts if v.co.x in (1, 4) or v.co.y in (1, 4)}
        inner0 = {v.co.to_tuple(5) for f in region for v in f.verts} - border
        new = self.H.rotate_topology(bm, region, steps=1, to_world=IDENT, to_local=IDENT,
                                     project=lambda p: Vector((p.x, p.y, 0)))
        self.valid(bm)
        self.assertEqual(len(new), 9)
        self.assertTrue(all(len(f.verts) == 4 for f in new))
        nb = {v.co.to_tuple(5) for f in new for v in f.verts}
        self.assertTrue(border <= nb)                                           # border kept
        self.assertNotEqual(nb - border, inner0)                                # inside re-routed
        self.assertTrue(all(abs(v.co.z) < 1e-6 for f in new for v in f.verts))  # on the surface
        bm.free()


class TestCurve(Base):
    def test_curve_round_trip_moves_the_path(self):
        bm = bmesh.new()
        vs, es = chain(bm, [(x, 0, 0) for x in (0, 0.5, 2.0, 3.0, 4.0)])
        pts = [v.co.copy() for v in vs]
        params = self.H.arc_params(pts, False)
        # an edited curve: the same line lifted to y = 1 (handles on the line)
        cp = [Vector((p.x, 1, 0)) for p in pts]
        hl = [cp[max(k - 1, 0)].lerp(cp[k], 2 / 3) for k in range(5)]
        hr = [cp[k].lerp(cp[min(k + 1, 4)], 1 / 3) for k in range(5)]
        poly = self.H.bezier_polyline(cp, hl, hr, False)
        self.H.apply_curve(vs, False, params, poly, IDENT)
        self.assertTrue(all(abs(v.co.y - 1) < 1e-6 for v in vs))
        self.assertEqual([round(v.co.x, 4) for v in vs], [round(p.x, 4) for p in pts])      # spacing kept
        bm.free()


if __name__ == '__main__':
    unittest.main()
