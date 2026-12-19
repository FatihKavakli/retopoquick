"""B: PolyPen decisions and topology operations (rfmesh/polypen_ops.py, M11)."""

import unittest

import bmesh
from mathutils import Vector

from tests.blender import rf_headless

DOWN = Vector((0, 0, -1))           # view direction for a top view of the XY grids


def pp():
    return rf_headless.module('geometry.draw_ops')


def ops():
    return rf_headless.module('geometry.mesh_ops')


def sel_mod():
    return rf_headless.module('geometry.selection')


def grid(n=4):
    bm = bmesh.new()
    rows = [[bm.verts.new((x, y, 0.0)) for x in range(n + 1)] for y in range(n + 1)]
    for y in range(n):
        for x in range(n):
            bm.faces.new((rows[y][x], rows[y][x + 1], rows[y + 1][x + 1], rows[y + 1][x]))
    bm.normal_update()
    return bm, rows


def edge(a, b):
    return next(e for e in a.link_edges if e.other_vert(a) is b)


def face_with(*verts):
    return next(f for f in verts[0].link_faces if all(v in f.verts for v in verts))


def counts(bm):
    return (len(bm.verts), len(bm.edges), len(bm.faces))


class PPTestCase(unittest.TestCase):
    def setUp(self):
        self.P, self.O, self.S = pp(), ops(), sel_mod()
        self.bm, self.rows = grid(4)

    def tearDown(self):
        self.bm.free()

    def valid(self):
        self.assertEqual(self.O.validate(self.bm), [])

    def select(self, *elems):
        self.S.deselect_all(self.bm)
        self.S.flush_from(elems)


class TestDecide(PPTestCase):
    def test_vertex_mode_never_connects(self):
        r = self.rows
        self.select(edge(r[0][0], r[0][1]))
        self.assertEqual(self.P.decide('Vertex-Only', self.bm, hover_edge=edge(r[2][0], r[2][1])), 'vertex')

    def test_edge_mode(self):
        self.S.deselect_all(self.bm)
        self.assertEqual(self.P.decide('Edge-Only', self.bm), 'vertex')
        self.select(self.rows[0][0])
        self.assertEqual(self.P.decide('Edge-Only', self.bm), 'edge')

    def test_tri_quad_sequence(self):
        r, D = self.rows, self.P.decide
        self.S.deselect_all(self.bm)
        self.assertEqual(D('Tri/Quad', self.bm), 'vertex')
        self.select(r[0][0])
        self.assertEqual(D('Tri/Quad', self.bm), 'connect')
        self.select(edge(r[0][0], r[0][1]))
        self.assertEqual(D('Tri/Quad', self.bm), 'edge triangle')
        bm2 = bmesh.new()
        a, b, c = (bm2.verts.new(p) for p in ((0, 0, 0), (1, 0, 0), (0, 1, 0)))
        f = bm2.faces.new((a, b, c))
        self.S.flush_from([f])
        self.assertEqual(D('Tri/Quad', bm2), 'triangle to quad')
        self.assertEqual(D('Tri-Only', bm2), 'edge triangle')        # never converted to a quad
        bm2.free()

    def test_fill_and_quad_modes(self):
        r, D = self.rows, self.P.decide
        e0 = edge(r[0][0], r[0][1])                  # boundary
        e1 = edge(r[0][3], r[0][4])                  # boundary, not touching e0's faces
        self.select(e0)
        self.assertEqual(D('Tri/Quad', self.bm, hover_edge=e1), 'fill edges')
        self.assertEqual(D('Quad-Only', self.bm, hover_edge=e1), 'fill edges')
        self.assertEqual(D('Quad-Only', self.bm), 'edge quad')
        self.select(edge(r[0][0], r[0][1]), edge(r[0][1], r[0][2]), edge(r[0][2], r[0][3]))
        self.assertEqual(D('Quad-Only', self.bm), 'extrude edges')
        inner = edge(r[2][1], r[2][2])               # interior edge: not a fill target
        self.select(e0)
        self.assertEqual(D('Tri/Quad', self.bm, hover_edge=inner), 'edge triangle')

    def test_hovering_selected_edge_splits_it(self):
        r = self.rows
        e = edge(r[0][0], r[0][1])
        self.select(e)
        self.assertEqual(self.P.decide('Tri/Quad', self.bm, insert_edge=e), 'split selected edge')
        with self.assertRaises(ValueError):
            self.P.decide('Bogus', self.bm)


class TestCreation(PPTestCase):
    def test_insert_vertex_free_and_on_edge(self):
        n0 = counts(self.bm)
        v = self.P.insert_vertex(self.bm, (10, 10, 0))
        self.assertFalse(v.link_edges)
        e = edge(self.rows[0][0], self.rows[0][1])
        v2 = self.P.insert_vertex(self.bm, (0.3, 0.2, 0), edge=e)
        self.assertAlmostEqual(v2.co.y, 0.0)
        self.assertAlmostEqual(v2.co.x, 0.3, places=5)
        self.assertEqual(counts(self.bm), (n0[0] + 2, n0[1] + 1, n0[2]))
        self.valid()

    def test_edge_triangle_and_triangle_to_quad(self):
        bm = bmesh.new()
        a, b = bm.verts.new((0, 0, 0)), bm.verts.new((1, 0, 0))
        e = bm.edges.new((a, b))
        f, c = self.P.edge_triangle(bm, e, co=(0.5, 1, 0))
        self.assertEqual(len(f.verts), 3)
        bc = edge(b, c)
        v = self.P.triangle_to_quad(bm, f, bc, co=(1.2, 1.1, 0))
        self.assertEqual(len(bm.faces), 1)
        self.assertEqual(len(bm.faces[:][0].verts), 4)
        self.assertEqual(tuple(round(x, 5) for x in v.co), (1.2, 1.1, 0))
        self.assertEqual(self.O.validate(bm), [])
        bm.free()

    def test_edge_quad_and_fill(self):
        r = self.rows
        e0 = edge(r[0][0], r[0][1])
        f, (b0, b1) = self.P.edge_quad(self.bm, e0, (1, -1, 0), (0, -1, 0))
        self.assertEqual(len(f.verts), 4)
        self.valid()
        # edge-to-edge fill between two boundary edges, given in crossing order: not crossed
        bm = bmesh.new()
        a0, a1 = bm.verts.new((0, 0, 0)), bm.verts.new((1, 0, 0))
        c0, c1 = bm.verts.new((0, 1, 0)), bm.verts.new((1, 1, 0))
        ea, eb = bm.edges.new((a0, a1)), bm.edges.new((c1, c0))
        q = self.P.fill_edges(bm, ea, eb)
        order = list(q.verts)
        i = order.index(a0)
        cyc = order[i:] + order[:i]
        self.assertIn(cyc, ([a0, a1, c1, c0], [a0, c0, c1, a1]))
        bm.free()

    def test_extrude_chain(self):
        r = self.rows
        chain = [edge(r[0][0], r[0][1]), edge(r[0][1], r[0][2]), edge(r[0][2], r[0][3])]
        n0 = counts(self.bm)
        side, new = self.P.extrude_edges(self.bm, chain, lambda co: co + Vector((0, -1, 0)))
        self.assertEqual(len(new), 4)
        self.assertEqual(counts(self.bm), (n0[0] + 4, n0[1] + 7, n0[2] + 3))
        self.assertTrue(all(abs(v.co.y + 1) < 1e-6 for v in new))
        self.assertEqual(len(side), 3)
        self.valid()
        # HOTFIX 13A: the extruded quads wind like their neighbours (no flipped seam)
        TC = rf_headless.module('geometry.topology_check')
        new_faces = {f for v in new for f in v.link_faces}
        self.assertEqual(TC.check(self.bm, list(new_faces), to_world=lambda co: Vector(co)), [])

    def test_extrude_frame_constant_width(self):
        '''An L-shaped chain keeps the same width from every edge, pointing away from the faces.'''
        pts = [Vector((0, 0, 0)), Vector((1, 0, 0)), Vector((2, 0, 0)), Vector((2, 1, 0))]
        up = [Vector((0, 0, 1))] * 4
        inside = [Vector((0.5, 1, 0)), Vector((1.5, 1, 0)), Vector((1, 0.5, 0))]
        offs = self.P.extrude_frame(pts, up, inside)
        w = 0.25
        moved = [p + o * w for p, o in zip(pts, offs)]
        self.assertTrue(all(abs(m.y + w) < 1e-6 for m in moved[:3]))
        self.assertTrue(all(abs(m.x - (2 + w)) < 1e-6 for m in moved[2:]))
        self.assertAlmostEqual(self.P.extrude_width(pts, offs, Vector((1, -0.4, 0))), 0.4)
        sharp = self.P.extrude_frame([Vector((0, 0, 0)), Vector((1, 0, 0)), Vector((0, 0.05, 0))], up[:3], [None, None])
        self.assertLessEqual(sharp[1].length, 2.0 + 1e-9)

    def test_failures_leave_mesh_unchanged(self):
        r = self.rows
        n0 = counts(self.bm)
        with self.assertRaises(self.O.MeshOpError):
            self.P.fill_edges(self.bm, edge(r[0][0], r[0][1]), edge(r[0][1], r[0][2]))
        inner = [edge(r[2][1], r[2][2])]
        with self.assertRaises(self.O.MeshOpError):
            self.P.extrude_edges(self.bm, inner, lambda co: co)
        self.assertEqual(counts(self.bm), n0)
        self.valid()


class TestConnectAndKnife(PPTestCase):
    def test_same_face_split(self):
        r = self.rows
        n0 = counts(self.bm)
        self.P.connect(self.bm, r[1][1], vert=r[2][2])
        self.assertEqual(counts(self.bm), (n0[0], n0[1] + 1, n0[2] + 1))
        self.valid()

    def test_multi_face_knife(self):
        """Vertex to vertex three faces away: every crossed edge split, every face split."""
        r = self.rows
        n0 = counts(self.bm)
        a, b = r[1][0], r[2][3]                       # left side -> two columns away, one row up
        end = self.P.connect(self.bm, a, vert=b, view_dir=DOWN)
        self.assertIs(end, b)
        self.valid()
        n1 = counts(self.bm)
        self.assertGreater(n1[2], n0[2] + 1)          # several faces were split
        # a connected path of edges now leads from a to b, all close to the straight line
        path = self.S.shortest_path(a, b)
        self.assertTrue(path)
        line = b.co - a.co
        for v in path:
            off = (v.co - a.co) - line * ((v.co - a.co).dot(line) / line.length_squared)
            self.assertLess(off.length, 1e-5)

    def test_knife_to_point_on_edge(self):
        r = self.rows
        e = edge(r[3][3], r[4][3])                    # vertical edge, top right area
        end = self.P.connect(self.bm, r[0][0], edge=e, co=(3, 3.5, 0), view_dir=DOWN)
        self.assertAlmostEqual(end.co.x, 3.0, places=5)
        self.assertTrue(end.link_faces)
        self.valid()

    def test_interior_cut_then_reaches_other_side(self):
        """A cut ending inside a face stays loose; continuing to the other side splits the face."""
        r = self.rows
        f = face_with(r[1][1], r[2][2])
        n0 = counts(self.bm)
        mid = self.P.connect(self.bm, r[1][1], face=f, co=(1.5, 1.4, 0))
        self.assertFalse(mid.link_faces)
        self.assertEqual(counts(self.bm), (n0[0] + 1, n0[1] + 1, n0[2]))
        end = self.P.connect(self.bm, mid, vert=r[2][2])
        self.assertIs(end, r[2][2])
        self.assertEqual(counts(self.bm), (n0[0] + 1, n0[1] + 2, n0[2] + 1))
        self.assertTrue(all(v.link_faces for v in self.bm.verts))       # nothing loose left
        self.valid()

    def test_parallel_cut_rolls_back(self):
        r = self.rows
        n0 = counts(self.bm)
        with self.assertRaises(self.O.MeshOpError):
            self.P.connect(self.bm, r[1][0], vert=r[2][3], view_dir=(r[2][3].co - r[1][0].co))
        self.assertEqual(counts(self.bm), n0)

    def test_different_islands_get_an_edge(self):
        r = self.rows
        lone = self.bm.verts.new((9, 9, 0))
        self.P.connect(self.bm, r[0][0], vert=lone, view_dir=DOWN)
        self.assertIsNotNone(self.O.edge_between(r[0][0], lone))


class TestLoopsAndJunctions(PPTestCase):
    def test_loop_cut_across_quads(self):
        r = self.rows
        e0 = edge(r[1][0], r[2][0])                   # vertical edges of row 1 of quads...
        e1 = edge(r[1][3], r[2][3])
        n0 = counts(self.bm)
        new = self.P.loop_cut(self.bm, e0, e1, (0, 1.3, 0), (3, 1.7, 0))
        self.assertEqual(len(new), 4)
        self.assertEqual(counts(self.bm), (n0[0] + 4, n0[1] + 4 + 3, n0[2] + 3))
        ys = [round(v.co.y, 4) for v in new]
        self.assertEqual(ys, sorted(ys))              # blends from 1.3 to 1.7
        self.assertAlmostEqual(ys[0], 1.3, places=3); self.assertAlmostEqual(ys[-1], 1.7, places=3)
        self.valid()
        with self.assertRaises(self.O.MeshOpError):
            self.P.loop_cut(self.bm, edge(r[0][0], r[0][1]), edge(r[3][4], r[4][4]), (0, 0, 0), (0, 0, 0))

    def test_quad_junction_three_quads(self):
        r = self.rows
        f = face_with(r[1][1], r[2][2])
        ea, eb = edge(r[1][1], r[1][2]), edge(r[1][2], r[2][2])        # adjacent sides at r[1][2]
        n0 = counts(self.bm)
        faces, (a, b, c) = self.P.quad_junction(self.bm, f, ea, eb, (1.5, 1, 0), (2, 1.5, 0))
        self.assertEqual([len(x.verts) for x in faces], [4, 4, 4])
        self.assertEqual(counts(self.bm)[2], n0[2] + 2)
        self.valid()
        with self.assertRaises(self.O.MeshOpError):
            g = face_with(r[3][1], r[4][2])
            self.P.quad_junction(self.bm, g, edge(r[3][1], r[3][2]), edge(r[4][1], r[4][2]), (0, 0, 0), (0, 0, 0))


class TestTweakLoops(PPTestCase):
    def test_rails_and_slide(self):
        r = self.rows
        loop, _ = self.S.edge_loop(edge(r[2][1], r[2][2]))
        rails = self.P.loop_rails(loop)
        self.assertEqual(len(rails), 5)
        # side a and b are the rows above/below, consistently for every loop vertex
        sides = {tuple(sorted((round(a.co.y), round(b.co.y)))) for a, b in rails.values()}
        self.assertEqual(sides, {(1, 3)})
        dirs = {round(a.co.y) for a, b in rails.values()}
        self.assertEqual(len(dirs), 1)
        origin = {v: v.co.copy() for v in rails}
        self.P.slide_loop(rails, origin, 0.5)
        target_y = 2 + 0.5 * (next(iter(rails.values()))[1].co.y - 2)
        self.assertTrue(all(abs(v.co.y - target_y) < 1e-6 for v in rails))
        self.P.slide_loop(rails, origin, 0.0)
        self.assertTrue(all((v.co - origin[v]).length < 1e-9 for v in rails))
        self.valid()


if __name__ == '__main__':
    unittest.main()
