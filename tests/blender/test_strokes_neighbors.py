"""B: Strokes neighbour connection (HOTFIX 13A Issue 5): stroke_ops.side_connections and the
Equals / T extrusions that use it, plus the shared validation of their result.

Directions are relative to the selected edges (the rail): its two ends are the strip's sides
(left / right along the rail), the stroke side is "up" (the last row), the other side "down".
Horizontal rails run along x, vertical rails along y; the object transform is applied through
to_world (rotated / scaled object).
"""

import unittest

import bmesh
from mathutils import Matrix, Vector

from tests.blender import rf_headless

S = 0.5          # grid spacing


def K():
    return rf_headless.module('retopoflow.rfmesh.stroke_ops')


def T():
    return rf_headless.module('retopoflow.rfmesh.topology_check')


class Plane:
    """Source: the plane z = 0 in world space."""
    def project(self, p): return Vector((p.x, p.y, 0.0))
    def normal(self, p): return Vector((0, 0, 1))


class Mesh:
    """A target BMesh in local coordinates (u along the rail, v across it), seen through a matrix."""
    def __init__(self, vertical=False, matrix=Matrix.Identity(4)):
        self.bm = bmesh.new()
        self.vertical = vertical
        self.M = matrix
        self.Mi = matrix.inverted()
        self.verts = {}

    def local(self, u, v):
        return Vector((v, u, 0.0)) if self.vertical else Vector((u, v, 0.0))

    def vert(self, u, v):
        key = (round(u, 6), round(v, 6))
        if key not in self.verts: self.verts[key] = self.bm.verts.new(self.local(u, v))
        return self.verts[key]

    def quads(self, u0, u1, v0, v1):
        """Quads covering [u0, u1] x [v0, v1] (grid S)."""
        nu, nv = round((u1 - u0) / S), round((v1 - v0) / S)
        for i in range(nu):
            for j in range(nv):
                a, b = self.vert(u0 + i * S, v0 + j * S), self.vert(u0 + (i + 1) * S, v0 + j * S)
                c, d = self.vert(u0 + (i + 1) * S, v0 + (j + 1) * S), self.vert(u0 + i * S, v0 + (j + 1) * S)
                self.bm.faces.new((a, b, c, d))
        self.bm.normal_update()

    def row(self, u0, u1, v):
        """Verts of a row along u (loose edges between them when they have none)."""
        vs = [self.vert(u0 + i * S, v) for i in range(round((u1 - u0) / S) + 1)]
        for a, b in zip(vs, vs[1:]):
            if not any(b in e.verts for e in a.link_edges): self.bm.edges.new((a, b))
        return vs

    def world(self, u, v):
        return self.M @ self.local(u, v)

    def stroke(self, u0, u1, v, n=20):
        return [self.world(u0 + (u1 - u0) * i / n, v) for i in range(n + 1)]

    def kw(self):
        src = Plane()
        M, Mi = self.M, self.Mi
        return dict(project=src.project, normal=src.normal, to_world=lambda co: M @ Vector(co),
                    to_local=lambda p: Mi @ Vector(p))

    def problems(self, faces):
        return T().check(self.bm, faces, to_world=lambda co: self.M @ Vector(co))

    def free(self):
        self.bm.free()


class Base(unittest.TestCase):
    vertical = False
    matrix = Matrix.Identity(4)

    def setUp(self):
        self.m = Mesh(self.vertical, self.matrix)

    def tearDown(self):
        self.m.free()

    def equals(self, rail, v_to, loops=2, tol=0.4 * S, snap=0.25 * S):
        m = self.m
        r = K().extrude_equals(m.bm, rail, m.stroke(0, 2, v_to), loops=loops, snap_tol=snap, connect_tol=tol, **m.kw())
        return r

    # --- 1-6: perpendicular neighbours (up / down for horizontal rails, left / right for vertical)
    def test_neighbour_on_stroke_side(self):
        """Existing row on the stroke side (above a horizontal rail / right of a vertical one) is reused."""
        m = self.m
        m.quads(0, 2, 2 * S * 2, 2 * S * 2 + S)            # a strip whose lower boundary is v = 2
        rail = m.row(0, 2, 0.0)
        nv = len(m.bm.verts)
        r = self.equals(rail, 2.0, loops=4)
        self.assertEqual(r['rows'][-1], [m.verts[(round(i * S, 6), 2.0)] for i in range(5)])
        self.assertEqual(len(m.bm.verts), nv + 3 * 5)          # only the 3 interior rows are new
        self.assertEqual(m.problems(r['faces']), [])

    def test_neighbour_on_other_side(self):
        """Existing row on the other side (below / left): the stroke goes there instead."""
        m = self.m
        m.quads(0, 2, -2.0 - S, -2.0)
        rail = m.row(0, 2, 0.0)
        r = self.equals(rail, -2.0, loops=4)
        self.assertEqual(r['rows'][-1], [m.verts[(round(i * S, 6), -2.0)] for i in range(5)])
        self.assertEqual(m.problems(r['faces']), [])

    def test_neighbours_on_both_sides_only_stroke_side_connects(self):
        m = self.m
        m.quads(0, 2, 2.0, 2.0 + S)
        m.quads(0, 2, -2.0 - S, -2.0)
        lower = [m.verts[(round(i * S, 6), -2.0)] for i in range(5)]
        lower_edges = [len(v.link_edges) for v in lower]
        rail = m.row(0, 2, 0.0)
        r = self.equals(rail, 2.0, loops=4)
        self.assertEqual(r['rows'][-1], [m.verts[(round(i * S, 6), 2.0)] for i in range(5)])
        self.assertEqual([len(v.link_edges) for v in lower], lower_edges)      # untouched
        self.assertEqual(m.problems(r['faces']), [])

    # --- sides of the strip (along the rail): continuation of existing faces
    def test_side_column_continues_existing_faces(self):
        """Neighbour columns at both rail ends (a U-shaped opening): the strip's sides reuse them."""
        m = self.m
        m.quads(-S, 2 + S, -S, 0)                           # patch below the rail (rail = its top boundary)
        m.quads(-S, 0, 0, 2 * S)                            # left column going up
        m.quads(2, 2 + S, 0, 2 * S)                         # right column going up
        rail = [m.verts[(round(i * S, 6), 0.0)] for i in range(5)]
        nv = len(m.bm.verts)
        r = self.equals(rail, 2 * S, loops=2)
        self.assertEqual(r['connections'], {(1, 0): m.verts[(0.0, S)], (2, 0): m.verts[(0.0, 2 * S)],
                                            (1, -1): m.verts[(2.0, S)], (2, -1): m.verts[(2.0, 2 * S)]})
        self.assertEqual(len(m.bm.verts), nv + 3 + 3)       # interior points of rows 1 and 2 only
        self.assertEqual(m.problems(r['faces']), [])
        self.assertTrue(all(len(e.link_faces) <= 2 for e in m.bm.edges))

    def test_t_strip_side_connects_to_column(self):
        m = self.m
        m.quads(-S, 0, 0, 3 * S)                            # column left of the rail's first vertex
        rail = m.row(0, 2, 0.0)
        r = K().extrude_t(m.bm, rail, 2, m.stroke(1.0, 1.0, 3 * S)[1:] if False else [m.world(1.0, 3 * S * k / 6) for k in range(1, 7)],
                          spans=3, connect_tol=0.4 * S, **m.kw())
        self.assertEqual({k: v for k, v in r['connections'].items() if k[1] == 0},
                         {(1, 0): m.verts[(0.0, S)], (2, 0): m.verts[(0.0, 2 * S)], (3, 0): m.verts[(0.0, 3 * S)]})
        self.assertEqual(m.problems(r['faces']), [])

    # --- 9: several candidates, ranked predictably
    def test_multiple_candidates_prefer_the_continuation(self):
        m = self.m
        m.quads(-S, 0, 0, 2 * S)                            # left column attached to the rail end
        rail = m.row(0, 2, 0.0)
        # a loose two-vertex boundary (another island) slightly closer to the side points, but partial
        a = m.bm.verts.new(m.local(0.04, S)); b = m.bm.verts.new(m.local(0.04, 1.4 * S))
        m.bm.edges.new((a, b))
        r = self.equals(rail, 2 * S, loops=2)
        self.assertEqual(r['connections'].get((1, 0)), m.verts[(0.0, S)])
        self.assertEqual(r['connections'].get((2, 0)), m.verts[(0.0, 2 * S)])

    # --- 10: uneven existing topology
    def test_uneven_column_within_tolerance_connects_beyond_does_not(self):
        m = self.m
        m.quads(-S, 0, 0, 2 * S)
        m.verts[(0.0, S)].co += m.local(0.0, 0.12) - m.local(0.0, 0.0)     # uneven: 0.12 off the row
        rail = [m.verts[(0.0, 0.0)]] + m.row(S, 2, 0.0)
        m.bm.edges.new((rail[0], rail[1]))
        r = self.equals(rail, 2 * S, loops=2)
        self.assertEqual(r['connections'].get((1, 0)), m.verts[(0.0, S)])
        self.assertEqual(m.problems(r['faces']), [])

    def test_too_far_column_is_not_forced(self):
        m = self.m
        m.quads(-2 * S, -0.3, 0, 2 * S)                     # a column 0.3 away from the side (> tolerance)
        rail = m.row(0, 2, 0.0)
        r = self.equals(rail, 2 * S, loops=2)
        self.assertFalse(any(k[1] == 0 for k in r['connections']))
        self.assertEqual(m.problems(r['faces']), [])

    # --- 11: hole boundaries
    def test_hole_fill_connects_all_four_sides(self):
        m = self.m
        m.quads(-S, 2 + S, -S, 0)                           # below
        m.quads(-S, 2 + S, 2 * S, 3 * S)                    # above
        m.quads(-S, 0, 0, 2 * S)                            # left
        m.quads(2, 2 + S, 0, 2 * S)                         # right: a 4 x 2 hole
        rail = [m.verts[(round(i * S, 6), 0.0)] for i in range(5)]
        nv = len(m.bm.verts)
        r = self.equals(rail, 2 * S, loops=2)
        self.assertEqual(len(m.bm.verts), nv + 3)          # only the 3 interior points of the middle row
        self.assertEqual(m.problems(r['faces']), [])
        inner = [e for e in m.bm.edges if all(0 <= (v.co.y if not self.vertical else v.co.x) <= 2 * S for v in e.verts)
                 and all(0 <= (v.co.x if not self.vertical else v.co.y) <= 2 for v in e.verts)]
        self.assertTrue(all(len(e.link_faces) == 2 for e in inner
                            if not all(abs((v.co.y if not self.vertical else v.co.x)) < 1e-9 or
                                       abs((v.co.y if not self.vertical else v.co.x) - 2 * S) < 1e-9 for v in e.verts)))

    def test_rows_follow_the_neighbour_columns(self):
        """Vertex count matching: the hole's sides have 2 edges, so the fill has 2 rows whatever the spacing."""
        m = self.m
        m.quads(-S, 2 + S, -S, 0); m.quads(-S, 2 + S, 2 * S, 3 * S); m.quads(-S, 0, 0, 2 * S); m.quads(2, 2 + S, 0, 2 * S)
        rail = [m.verts[(round(i * S, 6), 0.0)] for i in range(5)]
        to_world = m.kw()['to_world']
        ends = (m.world(0.0, 2 * S), m.world(2.0, 2 * S))
        self.assertEqual(K().column_rows_hint(rail, ends, to_world=to_world, tol=0.4 * S), 2)
        self.assertIsNone(K().column_rows_hint(rail, (m.world(0.0, 5 * S), m.world(2.0, 5 * S)), to_world=to_world, tol=0.4 * S))
        r1 = self.equals(rail, 2 * S, loops=1)                 # a wrong count: the side would span 2 edges
        self.assertTrue(any('over an existing vertex' in x for x in m.problems(r1['faces'])))

    # --- 12: other islands
    def test_lone_nearby_vertex_is_not_connected(self):
        m = self.m
        rail = m.row(0, 2, 0.0)
        lone = m.bm.verts.new(m.local(0.03, S))
        r = self.equals(rail, 2 * S, loops=2)
        self.assertNotIn(lone, r['connections'].values())

    def test_island_alongside_the_whole_side_connects(self):
        m = self.m
        m.quads(-2 * S, 0.0, 0.0, 2 * S)                     # separate island beside the side ...
        for (u, v), vert in list(m.verts.items()):
            if abs(u) < 1e-9 and v > 0: vert.co += m.local(-0.05, 0) - m.local(0, 0)   # ... 0.05 away, its corner
        m.verts[(0.0, 0.0)].co += m.local(-0.05, 0) - m.local(0, 0)                      # not shared with the rail
        rail = m.row(0, 2, 0.0)
        r = self.equals(rail, 2 * S, loops=2)
        self.assertEqual(len([k for k in r['connections'] if k[1] == 0]), 2)
        self.assertEqual(m.problems(r['faces']), [])

    def test_island_alongside_part_of_the_side_does_not(self):
        m = self.m
        m.quads(-2 * S, 0.0, 2 * S - 0.02, 3 * S)            # its boundary meets only the upper side point
        rail = m.row(0, 2, 0.0)
        r = self.equals(rail, 2 * S, loops=2)
        self.assertFalse(any(k[1] == 0 for k in r['connections']))


class TestVertical(Base):
    """4-6: the same with a vertical selected edge strip (neighbours left / right of it)."""
    vertical = True


class TestRotatedObject(Base):
    """7: object rotated, moved and scaled non-uniformly (directions follow the rail, not world axes)."""
    matrix = Matrix.Translation((0.3, -0.2, 0.0)) @ Matrix.Rotation(0.6, 4, 'Z') @ Matrix.Diagonal((1.3, 0.8, 1.0, 1.0))


class TestRotatedVertical(Base):
    vertical = True
    matrix = Matrix.Rotation(-1.1, 4, 'Z') @ Matrix.Diagonal((0.9, 1.2, 1.0, 1.0))


if __name__ == '__main__':
    unittest.main()
