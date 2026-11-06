"""B: selection semantics (rfmesh/selection.py) and their use by RFTarget (M08).

Loops, rings, boundaries, islands, weighted paths, region (box / lasso / circle) selection,
hidden-element handling, and selection validity after topology changes.
"""

import math
import unittest

import bmesh
import bpy
from mathutils import Vector

from tests.blender import rf_headless
from tests.fixtures.generate import build_fixture, remove_object


def sel():
    return rf_headless.module('retopoflow.rfmesh.selection')


def ops():
    return rf_headless.module('retopoflow.rfmesh.mesh_ops')


def grid_bmesh(n=4, dx=1.0, dy=1.0):
    bm = bmesh.new()
    rows = [[bm.verts.new((x * dx, y * dy, 0.0)) for x in range(n + 1)] for y in range(n + 1)]
    for y in range(n):
        for x in range(n):
            bm.faces.new((rows[y][x], rows[y][x + 1], rows[y + 1][x + 1], rows[y + 1][x]))
    bm.normal_update()
    return bm, rows


def fixture_bmesh(name):
    obj = build_fixture(name)
    try:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.verts.ensure_lookup_table(); bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        return bm
    finally:
        remove_object(obj)


def edge_of(a, b):
    return next(e for e in a.link_edges if e.other_vert(a) is b)


def top_view(co):
    return Vector((co.x, co.y))


class SelTestCase(unittest.TestCase):
    def setUp(self):
        self.sel = sel()
        self.bms = []

    def tearDown(self):
        for bm in self.bms:
            bm.free()

    def keep(self, bm):
        self.bms.append(bm)
        return bm

    def assertChain(self, edges, closed):
        """Edges form one chain (consecutive edges share a vertex), closing back if `closed`."""
        for a, b in zip(edges, edges[1:]):
            self.assertTrue(set(a.verts) & set(b.verts), 'loop is not a connected chain')
        if closed and len(edges) > 2:
            self.assertTrue(set(edges[0].verts) & set(edges[-1].verts))
        self.assertEqual(len(set(edges)), len(edges), 'loop repeats an edge')


class TestLoops(SelTestCase):
    def test_grid_inner_loop_runs_boundary_to_boundary(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        edges, closed = self.sel.edge_loop(edge_of(rows[2][1], rows[2][2]))
        self.assertFalse(closed)
        self.assertEqual(len(edges), 4)
        self.assertTrue(all(abs(v.co.y - 2) < 1e-6 for e in edges for v in e.verts))
        self.assertChain(edges, closed)

    def test_cylinder_horizontal_loop_closed(self):
        bm = self.keep(fixture_bmesh('cylinder'))
        side = [e for e in bm.edges
                if abs(e.verts[0].co.z - e.verts[1].co.z) < 1e-6 and len(e.link_faces) == 2
                and all(4 == len(v.link_edges) for v in e.verts)]
        e0 = min(side, key=lambda e: abs(e.verts[0].co.z))
        edges, closed = self.sel.edge_loop(e0)
        self.assertTrue(closed)
        self.assertEqual(len(edges), 32)
        self.assertChain(edges, closed)

    def test_quad_sphere_equator_loop_and_pole_stop(self):
        bm = self.keep(fixture_bmesh('mesh_with_poles'))
        sphere = [v for v in bm.verts if v.co.length < 1.01 and abs(v.co.length - 1) < 1e-4]
        center = min(sphere, key=lambda v: (v.co - Vector((1, 0, 0))).length)
        e0 = max(center.link_edges, key=lambda e: abs((e.other_vert(center).co - center.co).normalized().y))
        edges, closed = self.sel.edge_loop(e0)
        self.assertTrue(closed)
        self.assertEqual(len(edges), 24)                  # 6 segments per cube face x 4 faces
        self.assertTrue(all(abs(v.co.z) < 1e-5 for e in edges for v in e.verts))

        # every loop through an edge touching a valence-3 pole ends at that pole
        poles = [v for v in sphere if len(v.link_edges) == 3]
        self.assertEqual(len(poles), 8)
        for pole in poles:
            for e in pole.link_edges:
                edges, closed = self.sel.edge_loop(e)
                self.assertFalse(closed)
                ends = [v for v in {v for x in edges for v in x.verts}
                        if sum(1 for x in edges if v in x.verts) == 1]
                self.assertIn(pole, ends)
                inner = {v for x in edges for v in x.verts} - set(ends)
                self.assertTrue(all(len(v.link_edges) == 4 for v in inner))

    def test_valence5_pole_stops_loop(self):
        bm = self.keep(fixture_bmesh('mesh_with_poles'))
        c = next(v for v in bm.verts if (v.co - Vector((3, 0, 0))).length < 1e-6)
        self.assertEqual(len(c.link_edges), 5)
        for e in c.link_edges:
            edges, closed = self.sel.edge_loop(e)
            self.assertEqual((edges, closed), ([e], False))

    def test_boundary_loops(self):
        bm = self.keep(fixture_bmesh('open_boundary'))
        bnd = [e for e in bm.edges if len(e.link_faces) == 1]
        self.assertEqual(len(bnd), 64)
        found = set()
        for e in bnd:
            edges, closed = self.sel.boundary_loop(e)
            self.assertTrue(closed)
            self.assertEqual(len(edges), 32)
            self.assertTrue(all(len(x.link_faces) == 1 for x in edges))
            found.add(frozenset(edges))
        self.assertEqual(len(found), 2)                     # two distinct rims
        inner = next(e for e in bm.edges if len(e.link_faces) == 2)
        self.assertEqual(self.sel.boundary_loop(inner), ([], False))

    def test_plane_boundary_goes_round_corners(self):
        bm = self.keep(fixture_bmesh('quad_plane'))
        e = next(e for e in bm.edges if len(e.link_faces) == 1)
        edges, closed = self.sel.boundary_loop(e)
        self.assertTrue(closed)
        self.assertEqual(len(edges), 40)
        self.assertChain(edges, closed)

    def test_non_manifold_and_wire_edges_stop(self):
        bm = self.keep(fixture_bmesh('non_manifold'))
        fin = next(e for e in bm.edges if len(e.link_faces) == 3)
        wire = next(e for e in bm.edges if not e.link_faces)
        self.assertEqual(self.sel.edge_loop(fin), ([fin], False))
        self.assertEqual(self.sel.edge_loop(wire), ([wire], False))
        # loops on the grid next to the fin never step onto the fin face
        fin_face = next(f for f in fin.link_faces if any(v.co.z > 0.1 for v in f.verts))
        fin_edges = set(fin_face.edges)
        for e in bm.edges:
            if e.link_faces and e not in fin_edges:
                edges, _ = self.sel.edge_loop(e)
                self.assertFalse(set(edges) & fin_edges)
        # the fin's own open boundary (side, top, side) is a loop that ends at the grid
        top = next(e for e in fin_edges if all(v.co.z > 0.1 for v in e.verts))
        edges, closed = self.sel.edge_loop(top)
        self.assertEqual((len(edges), closed), (3, False))

    def test_hidden_edges_end_loops(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        edge_of(rows[2][3], rows[2][4]).hide = True
        edges, closed = self.sel.edge_loop(edge_of(rows[2][0], rows[2][1]))
        self.assertEqual(len(edges), 3)
        self.assertFalse(any(e.hide for e in edges))
        hidden = edge_of(rows[2][3], rows[2][4])
        self.assertEqual(self.sel.edge_loop(hidden), ([], False))


class TestRings(SelTestCase):
    def test_grid_ring(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        edges, closed = self.sel.edge_ring(edge_of(rows[2][1], rows[2][2]))
        self.assertFalse(closed)
        self.assertEqual(len(edges), 5)
        self.assertTrue(all(abs(e.verts[0].co.y - e.verts[1].co.y) < 1e-6 for e in edges))
        xs = {round(v.co.x, 6) for e in edges for v in e.verts}
        self.assertEqual(xs, {1.0, 2.0})

    def test_cylinder_vertical_ring_closed(self):
        bm = self.keep(fixture_bmesh('cylinder'))
        vert = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-6
                and all(abs(Vector((v.co.x, v.co.y)).length - 0.5) < 1e-5 for v in e.verts)]
        edges, closed = self.sel.edge_ring(vert[0])
        self.assertTrue(closed)
        self.assertEqual(len(edges), 32)

    def test_ring_stops_at_triangles(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        f = next(f for f in bm.faces if set(f.verts) == {rows[3][1], rows[3][2], rows[4][1], rows[4][2]})
        bmesh.ops.triangulate(bm, faces=[f])
        edges, _ = self.sel.edge_ring(edge_of(rows[0][1], rows[0][2]))
        self.assertEqual(len(edges), 4)                    # y = 0..3; the triangle row stops it


class TestIslandsAndLinked(SelTestCase):
    def test_islands(self):
        bm = self.keep(fixture_bmesh('disconnected_islands'))
        isl = self.sel.islands(bm)
        self.assertEqual([len(i) for i in isl], [8, 8, 8])
        # hiding one island removes it
        for v in isl[1]:
            v.hide = True
            for e in v.link_edges: e.hide = True
            for f in v.link_faces: f.hide = True
        self.assertEqual(len(self.sel.islands(bm)), 2)

    def test_select_linked_only_touches_its_island(self):
        bm = self.keep(fixture_bmesh('disconnected_islands'))
        isl = self.sel.islands(bm)
        isl[2][0].select = True
        self.sel.select_linked([isl[0][0]])
        self.assertTrue(all(v.select for v in isl[0]))
        self.assertFalse(any(v.select for v in isl[1]))
        self.assertTrue(isl[2][0].select)
        self.assertFalse(any(v.select for v in isl[2][1:]))
        self.assertEqual(self.sel.validate(bm), [])
        # deselect linked
        self.sel.select_linked([isl[0][3]], select=False)
        self.assertFalse(any(v.select for v in isl[0]))
        self.assertEqual(self.sel.validate(bm), [])

    def test_linked_respects_hidden_and_seams(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        for x in range(5):                                  # hide the middle row of vertices
            v = rows[2][x]; v.hide = True
            for e in v.link_edges: e.hide = True
            for f in v.link_faces: f.hide = True
        verts = self.sel.linked_verts([rows[0][0]])
        self.assertEqual(len(verts), 10)                    # rows 0 and 1
        bm2, rows2 = grid_bmesh(4); self.keep(bm2)
        for x in range(4):
            edge_of(rows2[0][x] if False else rows2[2][x], rows2[2][x + 1]).seam = True
        # seams along y=2 split the grid only for edges crossing it: vertical edges stay
        self.assertEqual(len(self.sel.linked_verts([rows2[0][0]], delimit_seam=True)), 25)
        for x in range(5):
            edge_of(rows2[1][x], rows2[2][x]).seam = True
        self.assertEqual(len(self.sel.linked_verts([rows2[0][0]], delimit_seam=True)), 10)


class TestHidden(SelTestCase):
    def make(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        hidden_f = [f for f in bm.faces if f.calc_center_median().x < 1]
        for f in hidden_f:
            f.hide = True
        for e in bm.edges:
            e.hide = all(f.hide for f in e.link_faces)
        for v in bm.verts:
            v.hide = all(e.hide for e in v.link_edges)
        return bm

    def test_select_all_skips_hidden(self):
        bm = self.make()
        self.sel.select_all(bm)
        self.assertFalse(any(e.select for seq in (bm.verts, bm.edges, bm.faces) for e in seq if e.hide))
        self.assertTrue(all(e.select for seq in (bm.verts, bm.edges, bm.faces) for e in seq if not e.hide))
        self.assertEqual(self.sel.validate(bm), [])

    def test_invert(self):
        bm = self.make()
        some = [v for v in bm.verts if not v.hide][:3]
        for v in some: v.select = True
        self.sel.flush_vertex_mode(bm)
        self.sel.invert(bm)
        self.assertFalse(any(v.select for v in some))
        self.assertTrue(all(v.select for v in bm.verts if not v.hide and v not in some))
        self.assertFalse(any(e.select for seq in (bm.verts, bm.edges, bm.faces) for e in seq if e.hide))
        self.assertEqual(self.sel.validate(bm), [])
        # inverting twice restores the original selection
        self.sel.invert(bm)
        self.assertEqual({v for v in bm.verts if v.select}, set(some))

    def test_hide_deselects_in_any_order(self):
        """Hiding selected geometry never leaves hidden elements selected (verts listed first)."""
        bm, rows = grid_bmesh(4); self.keep(bm)
        self.sel.select_all(bm)
        f = next(f for f in bm.faces if rows[1][1] in f.verts and rows[2][2] in f.verts)
        elems = [*f.verts, *f.edges, f]                     # the order that broke RF3's hide
        self.sel.hide(elems)
        self.assertTrue(all(e.hide and not e.select for e in elems))
        self.assertEqual(self.sel.validate(bm), [])

    def test_deselect_all_clears_hidden_selection(self):
        bm, rows = grid_bmesh(2); self.keep(bm)
        self.sel.select_all(bm)
        rows[0][0].hide = True                              # hidden while selected (raw flag)
        self.assertTrue(self.sel.validate(bm))
        self.sel.deselect_all(bm)
        self.assertTrue(rows[0][0].hide)
        self.assertEqual(self.sel.validate(bm), [])

    def test_validate_reports_problems(self):
        bm, rows = grid_bmesh(2); self.keep(bm)
        bm.faces.ensure_lookup_table()
        bm.faces[0].select = True
        rows[0][0].select = False                            # face selected, one vertex not
        rows[0][0].hide = True; rows[0][0].select = True
        probs = self.sel.validate(bm)
        self.assertEqual(len(probs), 2)


class TestPaths(SelTestCase):
    def test_vertex_path_on_grid(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        p = self.sel.shortest_path(rows[0][0], rows[4][4])
        self.assertEqual(len(p), 9)
        self.assertIs(p[0], rows[0][0]); self.assertIs(p[-1], rows[4][4])
        for a, b in zip(p, p[1:]):
            self.assertIsNotNone(next((e for e in a.link_edges if e.other_vert(a) is b), None))

    def test_path_is_weighted_by_length(self):
        """A single long edge loses against several short ones (RF3 counted hops)."""
        bm = bmesh.new(); self.keep(bm)
        a = bm.verts.new((0, 0, 0)); b = bm.verts.new((10, 0, 0))
        x = bm.verts.new((5, 10, 0))                          # 2 hops, ~22.4 long
        c = bm.verts.new((3, 0, 0)); d = bm.verts.new((7, 0, 0))   # 3 hops, 10 long
        for p, q in ((a, x), (x, b), (a, c), (c, d), (d, b)):
            bm.edges.new((p, q))
        self.assertEqual(self.sel.shortest_path(a, b), [a, c, d, b])
        # with the short route not allowed, the long one is used
        allowed = {a, b, x} | {e for e in bm.edges if x in e.verts}
        self.assertEqual(self.sel.shortest_path(a, b, allowed=allowed), [a, x, b])

    def test_path_avoids_hidden_and_reports_unreachable(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        for x in range(5):
            rows[2][x].hide = True
            for e in rows[2][x].link_edges: e.hide = True
        self.assertEqual(self.sel.shortest_path(rows[0][0], rows[4][4]), [])
        rows[2][4].hide = False
        for e in rows[2][4].link_edges:
            if not e.other_vert(rows[2][4]).hide: e.hide = False
        p = self.sel.shortest_path(rows[0][0], rows[4][4])
        self.assertIn(rows[2][4], p)
        self.assertFalse(any(v.hide for v in p))

    def test_face_and_edge_paths(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        f0 = next(f for f in bm.faces if rows[0][0] in f.verts)
        f1 = next(f for f in bm.faces if rows[4][4] in f.verts)
        fp = self.sel.shortest_path(f0, f1)
        self.assertEqual(len(fp), 7)
        for a, b in zip(fp, fp[1:]):
            self.assertTrue(set(a.edges) & set(b.edges))
        e0, e1 = edge_of(rows[0][0], rows[0][1]), edge_of(rows[4][3], rows[4][4])
        ep = self.sel.shortest_path(e0, e1)
        self.assertIs(ep[0], e0); self.assertIs(ep[-1], e1)
        self.assertEqual(self.sel.shortest_path(e0, f1), [])          # mixed kinds

    def test_path_to_nearest_selected(self):
        bm, rows = grid_bmesh(4); self.keep(bm)
        rows[0][0].select = True
        rows[4][1].select = True
        p = self.sel.shortest_path_to_selected(rows[4][4])
        self.assertIs(p[-1], rows[4][1])
        self.assertEqual(len(p), 4)
        self.assertEqual(self.sel.shortest_path_to_selected(rows[0][0])[-1], rows[4][1])

    def test_paths_across_islands_do_not_exist(self):
        bm = self.keep(fixture_bmesh('disconnected_islands'))
        isl = self.sel.islands(bm)
        self.assertEqual(self.sel.shortest_path(isl[0][0], isl[1][0]), [])
        self.assertTrue(self.sel.shortest_path(isl[1][0], isl[1][-1]))


class TestRegionSelect(SelTestCase):
    def plane(self):
        return self.keep(fixture_bmesh('quad_plane'))       # 11x11 verts, -1..1, step 0.2

    def count(self, bm):
        return (sum(v.select for v in bm.verts), sum(e.select for e in bm.edges), sum(f.select for f in bm.faces))

    def test_box_modes(self):
        bm = self.plane()
        S = self.sel
        S.region_select(bm, to_screen=top_view, box=(-0.05, -0.05, 0.45, 0.45))
        self.assertEqual(self.count(bm), (9, 12, 4))
        S.region_select(bm, to_screen=top_view, mode='ADD', box=(-0.45, -0.05, -0.15, 0.45))
        self.assertEqual(self.count(bm)[0], 9 + 6)
        S.region_select(bm, to_screen=top_view, mode='SUB', box=(0.35, -0.05, 0.45, 0.45))
        self.assertEqual(self.count(bm)[0], 15 - 3)
        S.region_select(bm, to_screen=top_view, mode='XOR', box=(-0.05, -0.05, 0.45, 0.05))
        # row y=0: x=0,0.2 were selected (deselected now), x=0.4 was removed (selected now)
        self.assertEqual(self.count(bm)[0], 12 - 2 + 1)
        S.region_select(bm, to_screen=top_view, mode='AND', box=(-0.05, -0.05, 1, 1))
        self.assertEqual(self.count(bm)[0], 5)
        self.assertEqual(S.validate(bm), [])
        S.region_select(bm, to_screen=top_view, box=(5, 5, 6, 6))           # SET with nothing
        self.assertEqual(self.count(bm), (0, 0, 0))

    def test_lasso_and_circle(self):
        bm = self.plane()
        tri = [(-0.05, -0.05), (0.75, -0.05), (-0.05, 0.75)]   # x + y <= 0.7
        hit = self.sel.region_select(bm, to_screen=top_view, lasso=tri)
        # verts with x, y >= 0 and x + y <= 0.6
        self.assertEqual(len(hit), 10)
        hit = self.sel.region_select(bm, to_screen=top_view, circle=((0, 0), 0.21))
        self.assertEqual(len(hit), 5)
        # paint selection = repeated circle ADDs
        for x in (-0.6, -0.4, -0.2):
            self.sel.region_select(bm, to_screen=top_view, mode='ADD', circle=((x, 0), 0.05))
        self.assertEqual(sum(v.select for v in bm.verts), 5 + 2)    # x=-0.2 was already selected
        self.assertEqual(self.sel.validate(bm), [])

    def test_face_and_edge_domains(self):
        bm = self.plane()
        hit = self.sel.region_select(bm, to_screen=top_view, domain='FACE', box=(0, 0, 0.4, 0.4))
        self.assertEqual(len(hit), 4)
        self.assertEqual(self.count(bm), (9, 12, 4))
        hit = self.sel.region_select(bm, to_screen=top_view, domain='EDGE', box=(0.05, -0.05, 0.15, 0.05))
        self.assertEqual(len(hit), 1)
        self.assertEqual(self.count(bm), (2, 1, 0))
        # ADD keeps faces selected in FACE domain
        self.sel.region_select(bm, to_screen=top_view, domain='FACE', box=(0, 0, 0.2, 0.2))
        self.sel.region_select(bm, to_screen=top_view, domain='FACE', mode='ADD', box=(0.6, 0.6, 0.8, 0.8))
        self.assertEqual(self.count(bm)[2], 2)
        self.assertEqual(self.sel.validate(bm), [])

    def test_occlusion_and_hidden(self):
        bm = self.keep(fixture_bmesh('sphere'))
        hit = self.sel.region_select(bm, to_screen=top_view, box=(-2, -2, 2, 2),
                                     is_visible=lambda co: co.z >= -1e-6)
        self.assertTrue(hit)
        self.assertTrue(all(v.co.z >= -1e-6 for v in hit))
        self.assertFalse(any(v.select for v in bm.verts if v.co.z < -1e-6))
        for v in bm.verts:
            if v.co.x > 0.5: v.hide = True
        hit = self.sel.region_select(bm, to_screen=top_view, box=(-2, -2, 2, 2))
        self.assertFalse(any(v.hide for v in hit))
        self.assertFalse(any(v.select for v in bm.verts if v.hide))

    def test_offscreen_points_ignored(self):
        bm = self.plane()
        hit = self.sel.region_select(bm, to_screen=lambda co: None if co.x > 0 else top_view(co),
                                     box=(-2, -2, 2, 2))
        self.assertEqual(len(hit), 66)                        # x <= 0: 6 columns x 11


class TestSelectionAfterTopologyChanges(SelTestCase):
    """mesh_ops keeps the selection state consistent (validate() == [])."""

    def setUp(self):
        super().setUp()
        self.ops = ops()
        self.bm, self.rows = grid_bmesh(4)
        self.keep(self.bm)
        for f in self.bm.faces:
            if f.calc_center_median().x < 2:
                self.sel.flush_from([f])
        self.assertEqual(self.sel.validate(self.bm), [])

    def check(self):
        self.assertEqual(self.sel.validate(self.bm), [])

    def test_split_edge(self):
        e = edge_of(self.rows[2][0], self.rows[2][1])          # selected edge
        self.ops.split_edge(self.bm, e)
        self.check()
        e = edge_of(self.rows[2][3], self.rows[2][4])          # unselected edge
        self.ops.split_edge(self.bm, e)
        self.check()

    def test_split_face(self):
        f = next(f for f in self.bm.faces if self.rows[0][0] in f.verts)
        self.ops.split_face(self.bm, f, self.rows[0][0], self.rows[1][1])
        self.check()

    def test_merge(self):
        self.ops.merge_verts(self.bm, [self.rows[1][1], self.rows[1][2]])
        self.check()
        self.ops.merge_verts(self.bm, [self.rows[3][3], self.rows[3][4]])
        self.check()

    def test_dissolve_and_delete(self):
        self.ops.dissolve_edges(self.bm, [edge_of(self.rows[1][1], self.rows[2][1])])
        self.check()
        self.ops.dissolve_verts(self.bm, [self.rows[3][3]])
        self.check()
        self.ops.delete_verts(self.bm, [self.rows[1][2]])
        self.check()
        self.ops.delete_faces(self.bm, [f for f in self.bm.faces if f.select][:1])
        self.check()
        self.ops.delete_edges(self.bm, [e for e in self.bm.edges if not e.select][:2])
        self.check()

    def test_create(self):
        v = self.ops.create_vert(self.bm, (5, 5, 0))
        self.check()
        self.ops.create_face(self.bm, [self.rows[4][4], v, self.rows[4][3]] if False else
                             [self.rows[0][4], self.ops.create_vert(self.bm, (5, 0, 0)), v, self.rows[1][4]])
        self.check()

    def test_loop_selection_survives_unrelated_edit(self):
        loop, _ = self.sel.edge_loop(edge_of(self.rows[3][0], self.rows[3][1]))
        self.sel.deselect_all(self.bm)
        self.sel.flush_from(loop)
        self.ops.split_edge(self.bm, edge_of(self.rows[0][0], self.rows[0][1]))
        self.assertTrue(all(e.is_valid and e.select for e in loop))
        self.check()


class TestRFTargetSelection(unittest.TestCase):
    """RF3's RFMesh select_all / select_invert / select_linked use the new semantics."""

    def target(self, fixture):
        rf_headless.load()
        rfmesh = rf_headless.module('retopoflow.rfmesh.rfmesh')
        obj = build_fixture(fixture)
        for o in bpy.context.view_layer.objects:
            o.select_set(False)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        self.addCleanup(remove_object, obj)
        return rfmesh.RFTarget.new(obj, 1.0)

    def test_select_all_invert_with_hidden(self):
        t = self.target('quad_plane')
        S = sel()
        hidden = [v for v in t.bme.verts if v.co.x < -0.5]
        for v in hidden:
            v.hide = True
        for e in t.bme.edges:
            e.hide = any(v.hide for v in e.verts)
        for f in t.bme.faces:
            f.hide = any(v.hide for v in f.verts)
        t.select_all()
        self.assertFalse(any(v.select for v in hidden))
        self.assertEqual(S.validate(t.bme), [])
        t.select_invert()
        self.assertFalse(any(v.select for v in t.bme.verts))
        t.select_invert()
        self.assertTrue(all(v.select for v in t.bme.verts if not v.hide))
        self.assertEqual(S.validate(t.bme), [])

    def test_select_linked_islands(self):
        t = self.target('disconnected_islands')
        S = sel()
        isl = S.islands(t.bme)
        t.deselect_all()
        t.select_linked(connected_to=[isl[1][0]])
        self.assertEqual(sum(v.select for v in t.bme.verts), 8)
        self.assertTrue(all(v.select for v in isl[1]))
        self.assertEqual(sum(f.select for f in t.bme.faces), 6)
        self.assertEqual(S.validate(t.bme), [])

    def test_rf_ops_keep_selection_valid(self):
        t = self.target('quad_plane')
        S = sel()
        t.deselect_all()
        faces = [f for f in t.bme.faces if f.calc_center_median().x < 0]
        t.select(faces)
        self.assertEqual(S.validate(t.bme), [])
        sv = [v for v in t.bme.verts if v.select]
        t.merge_vertices(sv[0], [v for v in sv[0].link_edges[0].verts if v is not sv[0]][0])
        self.assertEqual(S.validate(t.bme), [])
        t.dissolve_edges([e for e in t.bme.edges if e.select and len(e.link_faces) == 2][:3])
        self.assertEqual(S.validate(t.bme), [])
        t.delete_selection()
        self.assertEqual(S.validate(t.bme), [])
        self.assertFalse(any(v.select for v in t.bme.verts))


if __name__ == '__main__':
    unittest.main()
