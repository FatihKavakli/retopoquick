"""B: Patch Solver (rfmesh/patch_solver.py, M15): the acceptance matrix at solver level.

Every test builds a target BMesh, selects a boundary, runs the solver (preview: the mesh must
not change), checks the best solution's topology / quality, commits it and validates the
result; parameter changes, invalid selections and AutoFill (same solver) are covered too.
"""

import math
import random
import unittest

import bmesh
from mathutils import Matrix, Vector

from tests.blender import rf_headless

IDENT = lambda p: Vector(p)


def P():
    return rf_headless.module('geometry.patch_solver')


def T():
    return rf_headless.module('geometry.topology_check')


def O():
    return rf_headless.module('geometry.mesh_ops')


def grid(nx, ny, *, holes=(), fn=None, size=1.0):
    """nx x ny quads (z = 0, normals +z) without the cells in `holes`; fn maps (x, y) -> co."""
    bm = bmesh.new()
    fn = fn or (lambda x, y: (x * size, y * size, 0.0))
    vs = {}
    def V(i, j):
        if (i, j) not in vs: vs[(i, j)] = bm.verts.new(fn(i, j))
        return vs[(i, j)]
    for i in range(nx):
        for j in range(ny):
            if (i, j) in holes: continue
            bm.faces.new((V(i, j), V(i + 1, j), V(i + 1, j + 1), V(i, j + 1)))
    bm.normal_update()
    bm.verts.index_update()
    return bm, vs


def hole_edges(bm):
    """Boundary edges around holes (every boundary loop except the longest: the outer border)."""
    loops = [vs for vs, closed in O().boundary_loops([e for e in bm.edges if len(e.link_faces) == 1]) if closed]
    # the outer border is the loop through the grid's first corner (lowest x + y)
    corner = min(bm.verts, key=lambda v: (v.co.x + v.co.y, v.co.z))
    out = set()
    for vs in loops:
        if corner in vs: continue
        for a, b in zip(vs, vs[1:] + vs[:1]):
            e = O().edge_between(a, b)
            if e: out.add(e)
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.P = P()

    def solve(self, bm, edges=(), verts=(), faces=(), project=None, mirror=(), **kw):
        st = self.P.Settings(**kw)
        before = (len(bm.verts), len(bm.edges), len(bm.faces), [tuple(v.co) for v in bm.verts])
        pin = self.P.extract(bm, edges=edges, verts=verts, faces=faces, to_world=IDENT, settings=st)
        sols = self.P.solve(bm, pin, st, to_world=IDENT, to_local=IDENT, project=project,
                            mirror_axes=mirror, mirror_threshold=1e-4) if pin.kind not in (None, 'NONE') else []
        after = (len(bm.verts), len(bm.edges), len(bm.faces), [tuple(v.co) for v in bm.verts])
        self.assertEqual(before, after, 'preview / solving modified the mesh')
        return pin, sols, st

    def commit(self, bm, sol, pin, mirror=()):
        n0 = len(bm.faces)
        new = self.P.commit(bm, sol, pin, to_local=IDENT)
        self.assertEqual(T().check(bm, new, to_world=IDENT, mirror_axes=mirror, mirror_threshold=1e-4), [])
        self.assertEqual(O().validate(bm), [])
        return new

    def best(self, sols):
        v = [s for s in sols if s.valid]
        self.assertTrue(v, [s.problems for s in sols][:3])
        return v[0]


class TestAcceptance(Base):
    def test_01_simple_4_edge_hole(self):
        bm, vs = grid(3, 3, holes={(1, 1)})
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm))
        s = self.best(sols)
        self.assertEqual((s.quality['faces'], s.quality['tris'], len([i for i in range(len(s.B.items)) if s.B.is_new(i)])), (1, 0, 0))
        self.commit(bm, s, pin)
        self.assertEqual(len([e for e in bm.edges if len(e.link_faces) == 1]), 12)     # only the outer border

    def test_02_long_rectangular_hole(self):
        bm, vs = grid(8, 4, holes={(i, j) for i in range(1, 7) for j in (1, 2)})
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm))
        s = self.best(sols)
        q = s.quality
        self.assertEqual((q['faces'], q['tris'], q['poles']), (12, 0, 0))
        self.assertLess(q['aspect_max'], 1.05)
        self.commit(bm, s, pin)

    def test_03_bridge_equal_counts_and_segments(self):
        bm, vs = grid(6, 1)
        bm2, _ = None, None
        # a second strip 4 units above
        top = [bm.verts.new((i, 5, 0)) for i in range(7)]
        top2 = [bm.verts.new((i, 6, 0)) for i in range(7)]
        for i in range(6): bm.faces.new((top[i], top[i + 1], top2[i + 1], top2[i]))
        bm.normal_update()
        e0 = [O().edge_between(vs[(i, 1)], vs[(i + 1, 1)]) for i in range(6)]
        e1 = [O().edge_between(top[i], top[i + 1]) for i in range(6)]
        for seg in (4, 2):
            pin, sols, _ = self.solve(bm, edges=e0 + e1, segments=seg)
            self.assertEqual(pin.kind, 'BRIDGE')
            s = self.best(sols)
            self.assertEqual((s.quality['faces'], s.quality['tris'], s.quality['poles']), (6 * seg, 0, 0))
        self.commit(bm, s, pin)

    def test_04_unequal_counts(self):
        for n_top, tris in ((4, 0), (3, 1), (2, 0)):
            bm, vs = grid(6, 1)
            top = [bm.verts.new((i * 6 / n_top, 5, 0)) for i in range(n_top + 1)]
            top2 = [bm.verts.new((i * 6 / n_top, 6, 0)) for i in range(n_top + 1)]
            for i in range(n_top): bm.faces.new((top[i], top[i + 1], top2[i + 1], top2[i]))
            bm.normal_update()
            e0 = [O().edge_between(vs[(i, 1)], vs[(i + 1, 1)]) for i in range(6)]
            e1 = [O().edge_between(top[i], top[i + 1]) for i in range(n_top)]
            pin, sols, _ = self.solve(bm, edges=e0 + e1, segments=4)
            s = self.best(sols)
            self.assertEqual(s.quality['tris'], tris, (n_top, s.describe()))
            self.assertEqual(s.quality['ngons'], 0)
            self.commit(bm, s, pin)
            bm.free()

    def _hole(self, holes, nx=8, ny=8, **kw):
        bm, vs = grid(nx, ny, holes=holes)
        pin, sols, st = self.solve(bm, edges=hole_edges(bm), **kw)
        s = self.best(sols)
        self.commit(bm, s, pin)
        return bm, pin, s, sols

    def test_05_L_shaped_hole(self):
        L = {(i, 1) for i in range(1, 6)} | {(1, j) for j in range(1, 6)} | {(2, j) for j in range(1, 6)} | {(i, 2) for i in range(1, 6)}
        bm, pin, s, _ = self._hole(L)
        self.assertEqual(s.quality['tris'], 0, s.describe())
        self.assertIn(s.kind, ('SPLIT',))

    def test_06_C_shaped_hole(self):
        C = {(i, 1) for i in range(1, 7)} | {(i, 6) for i in range(1, 7)} | {(1, j) for j in range(1, 7)}
        bm, pin, s, _ = self._hole(C)
        self.assertEqual(s.quality['tris'], 0, s.describe())

    def test_07_concave_hole(self):
        holes = {(1, 1), (2, 1), (3, 1), (3, 2), (3, 3), (2, 3), (4, 3), (5, 3)}
        bm, pin, s, _ = self._hole(holes)
        self.assertEqual(s.quality['ngons'], 0)

    def test_08_notched_hole(self):
        holes = {(i, j) for i in range(1, 7) for j in (1, 2)} | {(3, 3), (4, 3)}
        bm, pin, s, _ = self._hole(holes)
        self.assertEqual(s.quality['tris'], 0, s.describe())

    def test_09_irregular_hole(self):
        rnd = random.Random(3)
        jit = {}
        def fn(x, y):
            if (x, y) not in jit: jit[(x, y)] = (x + rnd.uniform(-0.2, 0.2), y + rnd.uniform(-0.2, 0.2), 0.0)
            return jit[(x, y)]
        bm, vs = grid(7, 7, holes={(i, j) for i in range(2, 5) for j in range(2, 5)}, fn=fn)
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm))
        s = self.best(sols)
        self.assertEqual(s.quality['tris'], 0)
        self.commit(bm, s, pin)

    def _ring(self, bm, n, z, r=1.0, h=0.3):
        lo = [bm.verts.new((r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), z)) for i in range(n)]
        hi = [bm.verts.new((r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), z + h)) for i in range(n)]
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
        bm.normal_update()
        return lo, hi

    def test_10_two_parallel_loops(self):
        bm = bmesh.new()
        lo1, hi1 = self._ring(bm, 12, 0.0)
        lo2, hi2 = self._ring(bm, 12, 2.0)
        edges = [O().edge_between(hi1[i], hi1[(i + 1) % 12]) for i in range(12)] + \
                [O().edge_between(lo2[i], lo2[(i + 1) % 12]) for i in range(12)]
        pin, sols, _ = self.solve(bm, edges=edges, segments=3)
        self.assertEqual(pin.kind, 'LOFT')
        s = self.best(sols)
        self.assertEqual((s.quality['faces'], s.quality['tris'], s.quality['poles']), (12 * 4, 0, 0))
        self.commit(bm, s, pin)
        # twist changes the correspondence but stays valid (or is reported invalid, never committed broken)
        bm2 = bmesh.new()
        lo1, hi1 = self._ring(bm2, 12, 0.0); lo2, hi2 = self._ring(bm2, 12, 2.0)
        edges = [O().edge_between(hi1[i], hi1[(i + 1) % 12]) for i in range(12)] + \
                [O().edge_between(lo2[i], lo2[(i + 1) % 12]) for i in range(12)]
        pin2, sols2, _ = self.solve(bm2, edges=edges, segments=3, twist=1)
        self.assertTrue(sols2 and sols2[0].valid)

    def test_11_loops_with_unequal_counts(self):
        bm = bmesh.new()
        lo1, hi1 = self._ring(bm, 16, 0.0)
        lo2, hi2 = self._ring(bm, 12, 2.0)
        edges = [O().edge_between(hi1[i], hi1[(i + 1) % 16]) for i in range(16)] + \
                [O().edge_between(lo2[i], lo2[(i + 1) % 12]) for i in range(12)]
        pin, sols, _ = self.solve(bm, edges=edges, segments=3)
        s = self.best(sols)
        self.assertEqual((s.quality['tris'], s.quality['ngons']), (0, 0))
        self.commit(bm, s, pin)

    def test_12_multiple_loops(self):
        bm = bmesh.new()
        rings = [self._ring(bm, 12, z) for z in (0.0, 2.0, 4.0)]
        edges = [O().edge_between(rings[0][1][i], rings[0][1][(i + 1) % 12]) for i in range(12)]
        for lo, hi in rings[1:2]:
            edges += [O().edge_between(lo[i], lo[(i + 1) % 12]) for i in range(12)]
            edges += [O().edge_between(hi[i], hi[(i + 1) % 12]) for i in range(12)]
        edges += [O().edge_between(rings[2][0][i], rings[2][0][(i + 1) % 12]) for i in range(12)]
        pin, sols, _ = self.solve(bm, edges=edges, segments=2)
        self.assertEqual(pin.kind, 'LOFT')
        s = self.best(sols)
        self.commit(bm, s, pin)
        self.assertEqual(len([e for e in bm.edges if len(e.link_faces) == 1]), 24)     # only the two open ends

    def test_13_ngon_replacement(self):
        bm, vs = grid(4, 4)
        inner = [f for f in bm.faces if all(1 <= v.co.x <= 3 and 1 <= v.co.y <= 3 for v in f.verts)]
        ngon = bmesh.ops.dissolve_faces(bm, faces=inner)['region'][0]
        others = len(bm.faces) - 1
        pin, sols, _ = self.solve(bm, faces=[ngon])
        self.assertEqual(pin.kind, 'REPLACE')
        s = self.best(sols)
        self.commit(bm, s, pin)
        self.assertFalse(ngon.is_valid)
        self.assertEqual(len(bm.faces), others + s.quality['faces'])
        self.assertTrue(all(len(f.verts) == 4 for f in bm.faces))

    def test_14_strong_corners_and_corner_override(self):
        bm, vs = grid(8, 6, holes={(i, j) for i in range(1, 7) for j in range(1, 5)})
        edges = hole_edges(bm)
        pin, sols, st = self.solve(bm, edges=edges)
        self.assertEqual(len(pin.boundaries[0].corners), 4)
        s = self.best(sols)
        self.assertEqual((s.quality['tris'], s.quality['poles']), (0, 0))
        # a corner turned off and another vertex turned on: still a valid fill
        b = pin.boundaries[0]
        ov = {b.verts[b.corners[0]]: False, b.verts[(b.corners[0] + 1) % len(b.verts)]: True}
        pin2, sols2, _ = self.solve(bm, edges=edges, corner_overrides=ov)
        self.assertNotEqual(set(pin2.boundaries[0].corners), set(b.corners))
        self.assertTrue(any(x.valid for x in sols2))

    def test_15_round_hole_without_corners(self):
        n = 16
        bm = bmesh.new()
        inner = [bm.verts.new((math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n), 0)) for i in range(n)]
        outer = [bm.verts.new((2 * math.cos(2 * math.pi * i / n), 2 * math.sin(2 * math.pi * i / n), 0)) for i in range(n)]
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((inner[i], outer[i], outer[j], inner[j]))
        bm.normal_update()
        edges = [O().edge_between(inner[i], inner[(i + 1) % n]) for i in range(n)]
        pin, sols, st = self.solve(bm, edges=edges)
        self.assertEqual(len(pin.boundaries[0].corners), 0)
        s = self.best(sols)
        self.assertEqual(s.quality['tris'], 0)
        names = {x.name for x in sols}
        self.assertGreater(len(names), 1)                     # alternatives exist (offsets / sizes)
        pin2, sols2, _ = self.solve(bm, edges=edges, offset=3)
        self.assertTrue(any(x.valid for x in sols2))
        self.commit(bm, s, pin)

    def test_15b_virtual_corners_terminate_for_every_offset(self):
        vc = P()._virtual_corners
        self.assertEqual(vc([2, 8, 15], 16, 4), [2, 8, 9, 15])    # froze Blender: offset pushed it onto 15
        for m in range(4, 26):
            for n in (1, 2, 3):
                for start in range(m):
                    corners = sorted({(start + k * (m // n)) % m for k in range(n)})
                    for offset in range(12):
                        self.assertEqual(len(set(vc(corners, m, offset))), 4, (m, corners, offset))

    def test_16_boundary_with_poles(self):
        bm, vs = grid(6, 6, holes={(i, j) for i in range(2, 4) for j in range(2, 4)})
        # a pole on the boundary: split a neighbouring quad into two (vertex with 5 edges)
        f = next(f for f in bm.faces if {(2, 1), (3, 1), (3, 2), (2, 2)} == {(round(v.co.x), round(v.co.y)) for v in f.verts})
        bmesh.ops.connect_verts(bm, verts=[vs[(2, 1)], vs[(3, 2)]])
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm))
        s = self.best(sols)
        self.commit(bm, s, pin)

    def test_17_follows_surrounding_quad_flow(self):
        bm, vs = grid(8, 8, holes={(i, j) for i in range(2, 6) for j in range(2, 6)})
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm))
        s = self.best(sols)
        news = [s.B.pos(i) for i in range(len(s.B.items)) if s.B.is_new(i)]
        self.assertEqual(len(news), 9)
        self.assertTrue(all(abs(p.x - round(p.x)) < 1e-6 and abs(p.y - round(p.y)) < 1e-6 for p in news))   # on the grid lines
        self.commit(bm, s, pin)

    def test_18_patch_at_the_mirror_plane(self):
        # target half at x >= 0 with an open hole on the plane (C shape: x = 0 is the mirror)
        bm, vs = grid(6, 6, holes={(i, j) for i in range(0, 3) for j in range(2, 4)})
        edges = [e for e in bm.edges if len(e.link_faces) == 1 and not all(v.co.x == 0 for v in e.verts)
                 and all(0 <= v.co.x <= 3 and 2 <= v.co.y <= 4 for v in e.verts)]
        clamp = lambda p: Vector((max(p.x, 0.0), p.y, p.z))
        st = self.P.Settings()
        pin = self.P.extract(bm, edges=edges, to_world=IDENT, settings=st)
        sols = self.P.solve(bm, pin, st, to_world=IDENT, to_local=clamp, mirror_axes=('x',), mirror_threshold=1e-4)
        s = self.best(sols)
        new = self.P.commit(bm, s, pin, to_local=clamp)
        self.assertTrue(all(v.co.x >= 0 for f in new for v in f.verts))
        self.assertEqual(T().check(bm, new, to_world=IDENT, mirror_axes=('x',), mirror_threshold=1e-4), [])

    def test_19_curved_surface(self):
        R = 3.0
        def fn(x, y):
            a = x / R
            return (R * math.sin(a), y, R * math.cos(a))      # cylinder around y, radius 3
        bm, vs = grid(8, 6, holes={(i, j) for i in range(2, 6) for j in range(2, 4)}, fn=fn)
        def project(p):
            d = Vector((p.x, 0, p.z))
            return Vector((d.normalized().x * R, p.y, d.normalized().z * R)) if d.length > 1e-9 else p
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm), project=project)
        s = self.best(sols)
        self.assertLess(s.quality['surface_dev'], 1e-6)
        self.commit(bm, s, pin)

    def test_20_hard_surface(self):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=2.0)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
        top = [f for f in bm.faces if f.calc_center_median().z > 0.99 and abs(f.calc_center_median().x) < 0.5 and abs(f.calc_center_median().y) < 0.5]
        bmesh.ops.delete(bm, geom=top, context='FACES')
        def project(p):           # back onto the cube surface (nearest face plane)
            q = Vector(p)
            k = max(range(3), key=lambda i: abs(q[i]))
            q[k] = math.copysign(1.0, q[k])
            return q
        edges = [e for e in bm.edges if len(e.link_faces) == 1]
        pin, sols, _ = self.solve(bm, edges=edges, project=project)
        s = self.best(sols)
        self.assertLess(s.quality['surface_dev'], 1e-6)
        self.commit(bm, s, pin)


class TestSafetyAndParameters(Base):
    def test_invalid_selections_are_rejected(self):
        bm, vs = grid(4, 4, holes={(1, 1), (2, 2)})        # two holes touching at a vertex
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm) | {e for e in vs[(2, 2)].link_edges if len(e.link_faces) == 1})
        self.assertEqual(pin.kind, 'NONE')
        bm, vs = grid(4, 4, holes={(1, 1)})
        # mixed closed + open
        hole = hole_edges(bm)
        border = [e for e in bm.edges if len(e.link_faces) == 1 and e not in hole][:2]
        pin, sols, _ = self.solve(bm, edges=list(hole) + border)
        self.assertEqual(pin.kind, 'NONE')
        self.assertTrue(pin.message)

    def test_autofill_uses_the_solver_and_is_safe(self):
        bm, vs = grid(6, 6, holes={(i, j) for i in range(2, 4) for j in range(2, 4)})
        n0 = len(bm.faces)
        st = self.P.Settings()
        new, sol, pin = self.P.autofill(bm, edges=hole_edges(bm), settings=st, to_world=IDENT, to_local=IDENT)
        self.assertEqual(len(bm.faces), n0 + sol.quality['faces'])
        self.assertEqual(T().check(bm, new, to_world=IDENT), [])
        # nothing selected: refuses, mesh unchanged
        n1 = len(bm.faces)
        with self.assertRaises(self.P.PatchError):
            self.P.autofill(bm, edges=(), settings=st, to_world=IDENT, to_local=IDENT)
        self.assertEqual(len(bm.faces), n1)

    def test_parameters_regenerate_without_touching_the_mesh(self):
        bm, vs = grid(8, 4, holes={(i, j) for i in range(1, 7) for j in (1, 2)})
        edges = hole_edges(bm)
        res = []
        for kw in ({}, {'offset': 1}, {'smooth': 3}, {'interpolation': 'LINEAR'}, {'split_angle': 60}):
            pin, sols, _ = self.solve(bm, edges=edges, **kw)
            res.append(self.best(sols))
        self.assertTrue(all(r.valid for r in res))

    def test_corner_vertex_quad(self):
        bm, vs = grid(3, 3, holes={(2, 2)})
        v = vs[(2, 2)]
        pin, sols, _ = self.solve(bm, verts=[v])
        self.assertEqual(pin.kind, 'CORNER')
        s = self.best(sols)
        self.commit(bm, s, pin)

    def test_step_and_L(self):
        bm, vs = grid(4, 2)
        top = [O().edge_between(vs[(i, 2)], vs[(i + 1, 2)]) for i in range(4)]
        pin, sols, _ = self.solve(bm, edges=top, steps=2)
        self.assertEqual(pin.kind, 'OPEN')
        s = self.best(sols)
        self.assertEqual(s.quality['faces'], 8)
        self.commit(bm, s, pin)

    def test_commit_refuses_invalid(self):
        bm, vs = grid(3, 3, holes={(1, 1)})
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm))
        s = sols[0]
        s.problems = ['forced invalid']
        n = len(bm.faces)
        with self.assertRaises(self.P.PatchError):
            self.P.commit(bm, s, pin, to_local=IDENT)
        self.assertEqual(len(bm.faces), n)

    # ---- M16A
    def test_patch_border_selection(self):
        '''Commit selection: the outer edges of the new faces; a closed set of faces has none.'''
        bm, vs = grid(3, 2)
        border = self.P.patch_border(list(bm.faces))
        self.assertEqual(len(border), 2 * (3 + 2))
        cube = bmesh.new()
        bmesh.ops.create_cube(cube, size=1.0)
        self.assertEqual(self.P.patch_border(list(cube.faces)), [])

    def test_strategies_include_inset_and_follow_flow(self):
        '''A square hole in a grid: GRID and INSET are both offered (Shift + Wheel), and the best one
        continues the surrounding edges straight across the border (flow error 0).'''
        bm, vs = grid(6, 6, holes={(i, j) for i in range(1, 5) for j in range(1, 5)})
        pin, sols, _ = self.solve(bm, edges=hole_edges(bm))
        kinds = {s.kind for s in sols if s.valid}
        self.assertIn('GRID', kinds)
        self.assertIn('INSET', kinds)
        best = self.best(sols)
        self.assertEqual(best.kind, 'GRID')
        self.assertLess(best.quality['flow'], 1e-6)
        inset = next(s for s in sols if s.kind == 'INSET')
        self.assertGreater(inset.quality['flow'], best.quality['flow'])
        self.commit(bm, inset, pin)



class TestPatchControls(Base):
    """Patch revision: flow (corner shift), density (rings), concave quad holes, Mirror Y / Z."""

    def faces_key(self, sol):
        return {frozenset(tuple(round(c, 4) for c in sol.B.pos(i)) for i in f) for f in sol.B.faces}

    def test_flow_rotates_the_grid(self):
        # a 4 x 2 hole (12 boundary edges): shifting the corners changes the fill, every variant valid
        bm, vs = grid(8, 6, holes={(i, j) for i in range(2, 6) for j in range(2, 4)})
        keys = []
        for flow in (0, 1, 2):
            pin, sols, st = self.solve(bm, edges=hole_edges(bm), flow=flow)
            s = self.best(sols)
            keys.append(self.faces_key(s))
            if flow: self.assertIn('flow', s.name)
        self.assertNotEqual(keys[0], keys[1])
        self.assertNotEqual(keys[1], keys[2])
        pin, sols, st = self.solve(bm, edges=hole_edges(bm), flow=1)
        self.commit(bm, self.best(sols), pin)

    def test_rings_add_density_inside_a_fixed_boundary(self):
        bm, vs = grid(8, 8, holes={(i, j) for i in range(2, 6) for j in range(2, 6)})
        counts = []
        for rings in (1, 2):
            pin, sols, st = self.solve(bm, edges=hole_edges(bm), rings=rings)
            s = self.best(sols)
            self.assertEqual(s.kind, 'INSET')
            self.assertEqual(s.info.get('rings'), rings)
            counts.append(len(s.B.faces))
        self.assertGreater(counts[1], counts[0])
        pin, sols, st = self.solve(bm, edges=hole_edges(bm), rings=2)
        new = self.commit(bm, self.best(sols), pin)
        self.assertTrue(all(len(f.verts) == 4 for f in new))

    def test_concave_quad_hole_is_one_quad(self):
        bm = bmesh.new()
        pts = [(0, 0, 0), (2, 0, 0), (1, 0.6, 0), (1, 2, 0)]            # an arrow head: concave at (1, 0.6)
        out = [(-1, -1, 0), (3, -1, 0), (3, 3, 0), (-1, 3, 0)]
        vi = [bm.verts.new(p) for p in pts]
        vo = [bm.verts.new(p) for p in out]
        for k in range(4):     # a frame of faces around the concave hole
            bm.faces.new((vo[k], vo[(k + 1) % 4], vi[(k + 1) % 4], vi[k]))
        bm.normal_update()
        edges = [e for e in bm.edges if len(e.link_faces) == 1 and all(v in vi for v in e.verts)]
        pin, sols, st = self.solve(bm, edges=edges)
        s = self.best(sols)
        self.assertEqual((s.name, len(s.B.faces)), ('single quad', 1))
        self.commit(bm, s, pin)

    def test_mirror_y_and_z(self):
        # RF's real sides (topology_check.MIRRORED_SIDE): x >= 0, y <= 0, z >= 0
        for axis, clamp in (('y', lambda p: Vector((p.x, min(p.y, 0.0), p.z))), ('z', None)):
            if axis == 'y':
                bm, vs = grid(6, 6, holes={(i, j) for i in range(2, 4) for j in range(0, 3)}, fn=lambda x, y: (x, -y, 0.0))
                edges = [e for e in bm.edges if len(e.link_faces) == 1 and not all(v.co.y == 0 for v in e.verts)
                         and all(2 <= v.co.x <= 4 and -3 <= v.co.y <= 0 for v in e.verts)]
            else:
                # a hole in a wall standing on the z = 0 mirror plane (x / z grid), open at z = 0
                bm, vs = grid(6, 6, holes={(i, j) for i in range(2, 4) for j in range(0, 3)}, fn=lambda x, y: (x, 0.0, y))
                edges = [e for e in bm.edges if len(e.link_faces) == 1 and not all(v.co.z == 0 for v in e.verts)
                         and all(2 <= v.co.x <= 4 and 0 <= v.co.z <= 3 for v in e.verts)]
                clamp = lambda p: Vector((p.x, p.y, max(p.z, 0.0)))
            st = self.P.Settings()
            pin = self.P.extract(bm, edges=edges, to_world=IDENT, settings=st)
            sols = self.P.solve(bm, pin, st, to_world=IDENT, to_local=clamp, mirror_axes=(axis,), mirror_threshold=1e-4)
            s = self.best(sols)
            new = self.P.commit(bm, s, pin, to_local=clamp)
            k = 'xyz'.index(axis)
            sign = -1 if axis == 'y' else 1
            self.assertTrue(all(v.co[k] * sign >= -1e-9 for f in new for v in f.verts), axis)
            self.assertEqual(T().check(bm, new, to_world=IDENT, mirror_axes=(axis,), mirror_threshold=1e-4), [], axis)
            bm.free()

    def test_pole_variants_move_the_poles(self):
        # 6 against 4 edges: a bridge with 3-to-1 poles; dragging a pole walks the Offset
        bm, vs = grid(6, 1)
        top = [bm.verts.new((i * 1.5, 5, 0)) for i in range(5)]
        top2 = [bm.verts.new((i * 1.5, 6, 0)) for i in range(5)]
        for i in range(4): bm.faces.new((top[i], top[i + 1], top2[i + 1], top2[i]))
        bm.normal_update()
        e0 = [O().edge_between(vs[(i, 1)], vs[(i + 1, 1)]) for i in range(6)]
        e1 = [O().edge_between(top[i], top[i + 1]) for i in range(4)]
        pin, sols, st = self.solve(bm, edges=e0 + e1, segments=4)
        self.assertTrue(self.best(sols).quality['pole_points'])
        before = (len(bm.verts), len(bm.faces), [tuple(v.co) for v in bm.verts])
        vars_ = self.P.pole_variants(bm, pin, st, to_world=IDENT, to_local=IDENT, mirror_axes=(), mirror_threshold=1e-4)
        self.assertEqual(before, (len(bm.verts), len(bm.faces), [tuple(v.co) for v in bm.verts]))
        self.assertEqual(st.offset, 0)
        self.assertGreaterEqual(len(vars_), 2, vars_)
        self.assertEqual(len({off for off, _ in vars_}), len(vars_))
        off, _ = vars_[1]
        st.offset = off
        s = self.best(self.P.solve(bm, pin, st, to_world=IDENT, to_local=IDENT))
        self.commit(bm, s, pin)
        bm.free()


if __name__ == '__main__':
    unittest.main()
