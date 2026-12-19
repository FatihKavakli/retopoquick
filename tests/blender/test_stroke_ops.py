"""B: Strokes (rfmesh/stroke_ops.py, M13): stroke processing, strips, fills, and the acceptance scenarios."""

import math
import random
import unittest

import bmesh
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from tests.blender import rf_headless
from tests.blender.test_strip_ops import Plane, MeshSource, uneven_source, line, arc

IDENT = lambda p: Vector(p)


def K():
    return rf_headless.module('geometry.trace_ops')


def O():
    return rf_headless.module('geometry.mesh_ops')


class TiltedPlane:
    """Plane through the origin with normal (1, 1, 1): a stroke seen from another view orientation."""
    n = Vector((1, 1, 1)).normalized()
    def project(self, p): return Vector(p) - self.n * Vector(p).dot(self.n)
    def normal(self, p): return self.n


def spacing(pts, closed=False):
    pts = [Vector(p) for p in pts]
    if closed: pts = pts + pts[:1]
    d = [(b - a).length for a, b in zip(pts, pts[1:])]
    m = sum(d) / len(d)
    return m, math.sqrt(sum((x - m) ** 2 for x in d) / len(d)) / m


class KTestCase(unittest.TestCase):
    def setUp(self):
        self.K, self.O = K(), O()
        self.bm = bmesh.new()

    def tearDown(self):
        self.bm.free()

    def kw(self, src=Plane()):
        return dict(project=src.project, normal=src.normal, to_world=IDENT, to_local=IDENT)

    def valid(self):
        self.assertEqual(self.O.validate(self.bm), [])
        self.assertTrue(all(len(e.link_faces) <= 2 for e in self.bm.edges))
        cos = [tuple(round(c, 6) for c in v.co) for v in self.bm.verts]
        self.assertEqual(len(cos), len(set(cos)), 'overlapping vertices')


class TestProcessing(KTestCase):
    def test_span_count_methods(self):
        sc = self.K.span_count
        self.assertEqual(sc(2.0, 'FIXED', count=7), 7)
        self.assertEqual(sc(2.0, 'BRUSH', brush_width=0.25), 8)
        self.assertEqual(sc(2.0, 'AVERAGE', average_edge=0.5, brush_width=0.25), 4)
        self.assertEqual(sc(2.0, 'AVERAGE', average_edge=None, brush_width=0.25), 8)       # brush fallback
        self.assertEqual(sc(2.0, 'LENGTH', spacing=0.1), 20)
        with self.assertRaises(ValueError): sc(1, 'NOPE')
        with self.assertRaises(self.K.StrokeError): sc(1, 'LENGTH', spacing=0)

    def test_stabilize_removes_jitter(self):
        rnd = random.Random(2)
        noisy = [Vector((x / 100, rnd.uniform(-0.03, 0.03), 0)) for x in range(201)]
        st = self.K.stabilize(noisy, 0.2)
        self.assertLess(max(abs(p.y) for p in st[1:-1]), max(abs(p.y) for p in noisy) * 0.5)
        self.assertEqual((st[0], st[-1]), (noisy[0], noisy[-1]))
        self.assertEqual(self.K.stabilize(noisy, 0), noisy)

    def test_closed_detection(self):
        self.assertTrue(self.K.is_closed(arc(1, 0, 2 * math.pi - 0.05), 0.1))
        self.assertFalse(self.K.is_closed(arc(1, 0, math.pi), 0.1))

    def test_circularize(self):
        rnd = random.Random(4)
        pts = [Vector((math.cos(a) * rnd.uniform(0.7, 1.3), math.sin(a) * rnd.uniform(0.7, 1.3), 0.5))
               for a in (2 * math.pi * i / 12 for i in range(12))]
        circ = self.K.circularize(pts, 1.0)
        c = sum(circ, Vector((0, 0, 0))) / 12
        r = [(p - c).length for p in circ]
        self.assertLess(max(r) - min(r), 1e-6)
        self.assertTrue(all(abs(p.z - 0.5) < 1e-6 for p in circ))
        self.assertLess(spacing(circ, closed=True)[1], 1e-6)
        self.assertEqual(self.K.circularize(pts, 0.0), pts)


class TestShapeRecognition(KTestCase):
    '''M16A: closed shapes by relative closure, not only exact circles; rail span of a short stroke.'''

    @staticmethod
    def shape(fn, n=80, gap=0.0):
        '''Points of a closed curve fn(t), t in [0, 1), stopping `gap` (fraction of the turn) short.'''
        return [fn(k / n * (1 - gap)) for k in range(n + 1)]

    def test_closed_shapes_close_without_exact_contact(self):
        K = self.K
        circle = lambda t: Vector((100 * math.cos(2 * math.pi * t), 100 * math.sin(2 * math.pi * t), 0))
        oval = lambda t: Vector((180 * math.cos(2 * math.pi * t), 60 * math.sin(2 * math.pi * t), 0))
        def rounded_rect(t):
            a = 2 * math.pi * t
            c, s = math.cos(a), math.sin(a)
            return Vector((150 * math.copysign(abs(c) ** 0.3, c), 80 * math.copysign(abs(s) ** 0.3, s), 0))
        def irregular(t):
            a = 2 * math.pi * t
            r = 100 + 25 * math.sin(3 * a) + 10 * math.cos(5 * a)
            return Vector((r * math.cos(a), 1.3 * r * math.sin(a), 0))
        for name, fn in (('circle', circle), ('oval', oval), ('rounded rectangle', rounded_rect), ('irregular', irregular)):
            for gap in (0.0, 0.04, 0.08):
                self.assertTrue(K.closes(self.shape(fn, gap=gap), min_tol=20), f'{name} gap {gap}')

    def test_open_strokes_stay_open(self):
        K = self.K
        arc = lambda t: Vector((100 * math.cos(2 * math.pi * t), 100 * math.sin(2 * math.pi * t), 0))
        self.assertFalse(K.closes(self.shape(arc, gap=0.3), min_tol=20), 'C shape')
        self.assertFalse(K.closes([Vector((x, 0, 0)) for x in range(0, 400, 10)], min_tol=20), 'line')
        self.assertFalse(K.closes([Vector((0, 0, 0)), Vector((5, 0, 0)), Vector((10, 0, 0)), Vector((2, 0, 0))], min_tol=20), 'scribble')

    def test_closed_seam_is_smooth(self):
        """A circle drawn with a gap or an overshoot closes without a kink, a fold-back or a spacing jump."""
        K = self.K
        def check(points, label):
            loop = K.distribute(points, 16, closed=True, split_angle=180)
            n = len(loop)
            lens = [(loop[(i + 1) % n] - loop[i]).length for i in range(n)]
            turns = [math.degrees((loop[i] - loop[i - 1]).angle(loop[(i + 1) % n] - loop[i])) for i in range(n)]
            radii = [p.length for p in loop]
            self.assertLess(max(lens) / min(lens), 1.3, f'{label}: spacing {min(lens):.1f}..{max(lens):.1f}')
            self.assertLess(max(turns), 22.5 * 1.6, f'{label}: max turn {max(turns):.1f} (even: 22.5)')
            self.assertLess(max(abs(r - 100) for r in radii), 8, f'{label}: radius {min(radii):.1f}..{max(radii):.1f}')
        circ = lambda t: Vector((100 * math.cos(2 * math.pi * t), 100 * math.sin(2 * math.pi * t), 0))
        check([circ(k / 80 * 0.94) for k in range(81)], 'gap')
        check([circ(k / 80 * 1.12) for k in range(81)], 'overshoot')
        check([circ(k / 80 * 1.12) + Vector((0, 0, 0)) + (Vector((0, 6, 0)) if k > 70 else Vector()) for k in range(81)], 'overshoot, wobbly end')

    def test_rail_span_follows_the_stroke_length(self):
        K = self.K
        rail = [Vector((i, 0, 0)) for i in range(7)]                 # 6 selected edges
        short = [Vector((1.1 + 0.1 * k, 1.0, 0)) for k in range(20)]  # ~2 edges long, beside edges 1..3
        self.assertEqual(K.rail_span(rail, short), (1, 3))
        full = [Vector((-0.3 + 0.1 * k, 1.0, 0)) for k in range(67)]
        self.assertEqual(K.rail_span(rail, full), (0, 6))
        tiny = [Vector((5.95, 1, 0)), Vector((6.0, 1, 0))]
        i0, i1 = K.rail_span(rail, tiny)
        self.assertEqual(i1 - i0, 1)


class TestAcceptance(KTestCase):
    def test_straight(self):
        r = self.K.edge_strip(self.bm, line((0, 0, 0), (2, 0, 0)), spans=10, **self.kw())
        m, cv = spacing([v.co for v in r['verts']])
        self.assertEqual(len(r['verts']), 11); self.assertAlmostEqual(m, 0.2, places=5); self.assertLess(cv, 1e-4)
        self.valid()

    def test_curved(self):
        r = self.K.edge_strip(self.bm, arc(1, 0, math.pi), spans=12, **self.kw())
        self.assertLess(spacing([v.co for v in r['verts']])[1], 0.01)
        self.assertTrue(all(abs(Vector((v.co.x, v.co.y)).length - 1) < 0.01 for v in r['verts']))
        self.valid()

    def test_tight_corner_preserved(self):
        pts = line((0, 0, 0), (1, 0, 0)) + line((1, 0, 0), (1, 1, 0))[1:]
        r = self.K.edge_strip(self.bm, pts, spans=9, split_angle=60, **self.kw())
        self.assertLess(min((v.co - Vector((1, 0, 0))).length for v in r['verts']), 1e-3)     # vertex AT the corner
        m, cv = spacing([v.co for v in r['verts']])
        self.assertLess(cv, 0.15)
        bm2 = bmesh.new()
        r2 = self.K.edge_strip(bm2, pts, spans=9, split_angle=180, **self.kw())
        self.assertGreater(min((v.co - Vector((1, 0, 0))).length for v in r2['verts']), 0.02)  # corner cut
        bm2.free()
        self.valid()

    def test_closed_loop(self):
        pts = arc(1, 0, 2 * math.pi)
        r = self.K.edge_strip(self.bm, pts, spans=16, closed=True, **self.kw())
        self.assertEqual((len(r['verts']), len(r['edges'])), (16, 16))
        self.assertTrue(all(len(v.link_edges) == 2 for v in r['verts']))
        self.assertLess(spacing([v.co for v in r['verts']], closed=True)[1], 0.01)
        self.valid()
        # a wobbly closed stroke made into a circle
        rnd = random.Random(9)
        wob = [Vector((math.cos(a) * (1 + 0.15 * math.sin(5 * a)), math.sin(a) * (1 + 0.15 * math.sin(5 * a)), 0))
               for a in (2 * math.pi * i / 200 for i in range(201))]
        bm2 = bmesh.new()
        r2 = self.K.edge_strip(bm2, wob, spans=12, closed=True, circle=1.0, split_angle=180, **self.kw())
        c = sum((v.co for v in r2['verts']), Vector((0, 0, 0))) / len(r2['verts'])
        rs = [(v.co - c).length for v in r2['verts']]
        self.assertLess(max(rs) - min(rs), 1e-5)
        bm2.free()

    def test_uneven_source_density(self):
        src_bm = uneven_source(seed=11, density_split=True)
        src = MeshSource(src_bm)
        pts = [src.project(p) for p in line((-1.7, 0.3, 0), (1.7, -0.2, 0), 100)]
        r = self.K.edge_strip(self.bm, pts, spans=17, **self.kw(src))
        m, cv = spacing([v.co for v in r['verts']])
        self.assertLess(cv, 0.03)
        self.assertTrue(all((src.project(v.co) - v.co).length < 1e-5 for v in r['verts']))
        src_bm.free()

    def test_drawing_distance_does_not_change_spacing(self):
        """The same world stroke sampled like a near (dense) or far, perspective (uneven) drawing gives the same verts."""
        dense = line((0, 0, 0), (2, 0, 0), 400)
        persp = [Vector((2 * (i / 30) ** 2, 0, 0)) for i in range(31)]          # samples bunch up at one end
        r1 = self.K.edge_strip(self.bm, dense, spans=10, **self.kw())
        bm2 = bmesh.new()
        r2 = self.K.edge_strip(bm2, persp, spans=10, **self.kw())
        for a, b in zip(r1['verts'], r2['verts']):
            self.assertLess((a.co - b.co).length, 1e-4)
        bm2.free()

    def test_view_orientation(self):
        src = TiltedPlane()
        a, b = Vector((1, -1, 0)), Vector((-1, 1, 0))                             # in the tilted plane
        r = self.K.edge_strip(self.bm, line(a, b), spans=8, **self.kw(src))
        self.assertLess(spacing([v.co for v in r['verts']])[1], 1e-4)
        self.assertTrue(all(abs(v.co.dot(src.n)) < 1e-6 for v in r['verts']))
        self.valid()

    def test_snapping_ends_and_crossing_existing_vertices(self):
        a = self.bm.verts.new((0, 0, 0)); b = self.bm.verts.new((2, 0, 0))
        mid = self.bm.verts.new((1.0, 0.01, 0))                                     # stroke passes over it
        r = self.K.edge_strip(self.bm, line((0.02, 0, 0), (1.98, 0, 0)), spans=10, start_vert=a, end_vert=b,
                              snap_tol=0.05, **self.kw())
        self.assertIs(r['verts'][0], a); self.assertIs(r['verts'][-1], b)
        self.assertIn(mid, r['verts'])                                              # reused, not doubled
        self.assertEqual(len(self.bm.verts), 11)
        self.valid()

    def hole_mesh(self):
        """4x4 grid of quads with the middle 2x2 removed: a square hole from (1,1) to (3,3)."""
        bm = self.bm
        rows = [[bm.verts.new((x, y, 0)) for x in range(5)] for y in range(5)]
        for y in range(4):
            for x in range(4):
                if 1 <= x <= 2 and 1 <= y <= 2: continue
                bm.faces.new((rows[y][x], rows[y][x + 1], rows[y + 1][x + 1], rows[y + 1][x]))
        bm.normal_update()
        return rows

    def test_hole_filling_without_overlapping_vertices(self):
        rows = self.hole_mesh()
        rail = [rows[1][1], rows[1][2], rows[1][3]]                                # bottom side of the hole
        nv = len(self.bm.verts)
        r = self.K.extrude_equals(self.bm, rail, line((1, 3, 0), (3, 3, 0)), loops=2, snap_tol=0.1, **self.kw())
        top = r['rows'][-1]
        self.assertEqual(top, [rows[3][1], rows[3][2], rows[3][3]])                  # existing verts reused
        # the middle row lies on the hole's side verts and on the loose vertex in the hole: reused too
        self.assertEqual(r['rows'][1], [rows[2][1], rows[2][2], rows[2][3]])
        self.assertEqual(len(self.bm.verts), nv)
        self.assertEqual(self.K.merge_sides(self.bm, r['rows'][1], 0.1, IDENT), 0)    # nothing left to merge
        self.assertTrue(all(len(e.link_faces) == 2 for e in self.bm.edges
                            if all(1 <= v.co.x <= 3 and 1 <= v.co.y <= 3 for v in e.verts)
                            and not all(v.co.x in (1, 3) and v.co.y in (1, 3) for v in e.verts)))
        self.valid()

    def test_failure_leaves_mesh_unchanged(self):
        a = self.bm.verts.new((1.0, 0, 0))
        n = len(self.bm.verts)
        with self.assertRaises(self.O.MeshOpError):
            # both ends forced onto the same existing vertex: a vertex used twice
            self.K.edge_strip(self.bm, line((0.5, 0, 0), (1.5, 0, 0)), spans=4, start_vert=a, end_vert=a, **self.kw())
        self.assertEqual(len(self.bm.verts), n)


class TestFills(KTestCase):
    def rail(self, pts):
        vs = [self.bm.verts.new(p) for p in pts]
        for a, b in zip(vs, vs[1:]): self.bm.edges.new((a, b))
        return vs

    def test_equals_strip_rows_and_spacing(self):
        rail = self.rail([(x * 0.5, 0, 0) for x in range(5)])
        r = self.K.extrude_equals(self.bm, rail, line((0, 1, 0), (2, 1, 0)), loops=4, **self.kw())
        self.assertEqual(len(r['faces']), 16)
        ys = [r['rows'][j][2].co.y for j in range(5)]
        self.assertTrue(all(abs((ys[j + 1] - ys[j]) - 0.25) < 1e-5 for j in range(4)))   # even loops
        self.assertTrue(all(abs(v.co.x - rail[i].co.x) < 1e-4 for row in r['rows'] for i, v in enumerate(row)))
        bm2 = bmesh.new()
        rail2 = [bm2.verts.new((x * 0.5, 0, 0)) for x in range(5)]
        r2 = self.K.extrude_equals(bm2, rail2, line((0, 1, 0), (2, 1, 0)), loops=4, spacing=1.0, **self.kw())
        ys2 = [r2['rows'][j][2].co.y for j in range(5)]
        self.assertLess(ys2[1] - ys2[0], ys2[2] - ys2[1])                          # denser near the ends
        bm2.free()
        self.valid()

    def test_equals_reversed_stroke_and_smoothing(self):
        rail = self.rail([(x * 0.5, 0, 0) for x in range(5)])
        wavy = [Vector((2 - x / 50, 1 + 0.2 * math.sin(x / 50 * 6), 0)) for x in range(101)]   # drawn backwards
        r = self.K.extrude_equals(self.bm, rail, wavy, loops=4, **self.kw())
        self.assertLess(r['rows'][-1][0].co.x, 0.05)                                 # matched to rail[0]
        bm2 = bmesh.new()
        rail2 = [bm2.verts.new((x * 0.5, 0, 0)) for x in range(5)]
        r2 = self.K.extrude_equals(bm2, rail2, wavy, loops=4, smoothing=1.0, **self.kw())
        def bend(row): return sum(abs((row[i - 1].co + row[i + 1].co) / 2 - row[i].co) .length for i in range(1, len(row) - 1)) if False else \
            sum(((row[i - 1].co + row[i + 1].co) / 2 - row[i].co).length for i in range(1, len(row) - 1))
        self.assertLess(bend(r2['rows'][2]), bend(r['rows'][2]))                     # interior loops smoother
        bm2.free()
        self.valid()

    def test_t_strip_flat_and_adapt(self):
        rail = self.rail(arc(1, math.pi / 4, 3 * math.pi / 4, 4))
        k = 2
        out = Vector(rail[k].co) * 1.6
        r = self.K.extrude_t(self.bm, rail, k, line(rail[k].co, out), spans=3, extrapolation='FLAT', **self.kw())
        self.assertEqual(len(r['faces']), 12)
        off = [r['rows'][-1][i].co - rail[i].co for i in range(5)]
        self.assertTrue(all((o - off[0]).length < 1e-5 for o in off))               # straight, parallel extrusion
        bm2 = bmesh.new()
        rail2 = [bm2.verts.new(p) for p in arc(1, math.pi / 4, 3 * math.pi / 4, 4)]
        for a, b in zip(rail2, rail2[1:]): bm2.edges.new((a, b))
        r2 = self.K.extrude_t(bm2, rail2, k, line(rail2[k].co, out), spans=3, extrapolation='ADAPT', **self.kw())
        rad = [Vector((v.co.x, v.co.y)).length for v in r2['rows'][-1]]
        self.assertLess(max(rad) - min(rad), 1e-4)                                   # fanned: keeps the curvature
        self.assertAlmostEqual(rad[0], 1.6, places=3)
        bm2.free()
        self.valid()

    def test_u_bridge_joins_strip_ends(self):
        left = self.rail([(0, y * 0.5, 0) for y in range(4)])
        right = self.rail([(2, y * 0.5, 0) for y in range(4)][::-1])         # runs the other way
        r = self.K.extrude_bridge(self.bm, left, 0, right, 3, line((0, 0, 0), (2, 0, 0)), spans=4, **self.kw())
        self.assertEqual(len(r['faces']), 12)
        self.assertIs(r['rows'][0][0], left[0])
        self.assertIs(r['rows'][-1][0], right[3])
        self.assertTrue(all(abs(v.co.y - left[i].co.y) < 1e-4 for row in r['rows'] for i, v in enumerate(row)))
        xs = [row[0].co.x for row in r['rows']]
        self.assertTrue(all(abs((b - a) - 0.5) < 1e-4 for a, b in zip(xs, xs[1:])))   # even spans
        self.valid()

    def test_i_bridge_from_strip_middles(self):
        top = self.rail([(x * 0.5, 2, 0) for x in range(5)])
        bottom = self.rail([(x * 0.5 + 0.5, 0, 0) for x in range(3)])
        r = self.K.extrude_bridge(self.bm, top, 2, bottom, 1, line((1, 2, 0), (1, 0, 0)), spans=4, **self.kw())
        self.assertEqual(len(r['faces']), 8)                                 # only the 2 shared columns
        self.assertIs(r['rows'][0][r['anchor']], top[2])
        self.assertIs(r['rows'][-1][r['anchor']], bottom[1])
        with self.assertRaises(self.K.StrokeError):
            self.K.extrude_bridge(self.bm, top, 2, top, 3, line((1, 2, 0), (1.5, 2, 0)), spans=2, **self.kw())
        self.valid()

    def test_i_bridge_shift_slides_pairing(self):
        '''Alt Scroll: shift moves rail1's anchor along it, clamped so a column stays bridged.'''
        top = self.rail([(x * 0.5, 2, 0) for x in range(5)])
        bottom = self.rail([(x * 0.5 + 0.5, 0, 0) for x in range(3)])
        r = self.K.extrude_bridge(self.bm, top, 2, bottom, 1, line((1, 2, 0), (1, 0, 0))[1:-1], spans=2, shift=5, **self.kw())
        self.assertEqual(r['shift'], 1)
        self.assertIs(r['rows'][-1][r['anchor']], bottom[2])
        self.assertIs(r['rows'][0][r['anchor']], top[2])
        self.assertEqual(len(r['faces']), 4)                                 # columns top[0..2] x bottom[0..2]
        self.valid()

    def test_loop_extrusion(self):
        loop = [self.bm.verts.new((math.cos(a), math.sin(a), 0)) for a in (2 * math.pi * i / 8 for i in range(8))]
        for a, b in zip(loop, loop[1:] + loop[:1]): self.bm.edges.new((a, b))
        r = self.K.extrude_loop(self.bm, loop, arc(1.5, 0.3, 0.3 + 2 * math.pi), loops=2, **self.kw())
        self.assertEqual(len(r['faces']), 16)
        for j, rr in ((1, 1.25), (2, 1.5)):
            rs = [Vector((v.co.x, v.co.y)).length for v in r['rows'][j]]
            self.assertTrue(all(abs(x - rr) < 0.01 for x in rs), (j, rs))
        # the outer row starts next to loop[0] (no twist around the loop)
        self.assertLess((r['rows'][2][0].co.normalized() - loop[0].co.normalized()).length, 0.05)
        self.valid()

    def test_merge_sides_is_safe(self):
        a, b, c = self.bm.verts.new((0, 0, 0)), self.bm.verts.new((1, 0, 0)), self.bm.verts.new((0, 1, 0))
        self.bm.faces.new((a, b, c))
        near_b = self.bm.verts.new((1.02, 0, 0))
        near_a = self.bm.verts.new((0.02, 0.0, 0))
        f = self.bm.faces.new((near_a, near_b, self.bm.verts.new((0.5, -1, 0))))        # near_a and near_b share a face
        n = self.K.merge_sides(self.bm, [near_b, near_a], 0.05, IDENT)
        self.assertEqual(n, 2)
        self.valid()
        bm2 = bmesh.new()
        x, y = bm2.verts.new((0, 0, 0)), bm2.verts.new((0.01, 0, 0))
        bm2.faces.new((x, y, bm2.verts.new((0, 1, 0))))                              # same face: never merged
        self.assertEqual(self.K.merge_sides(bm2, [y], 0.05, IDENT), 0)
        bm2.free()


if __name__ == '__main__':
    unittest.main()
