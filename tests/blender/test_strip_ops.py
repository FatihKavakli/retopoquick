"""B: PolyStrips strip generation (rfmesh/strip_ops.py, M12) and the milestone's acceptance scenarios."""

import math
import random
import unittest

import bmesh
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from tests.blender import rf_headless

IDENT = lambda p: Vector(p)


def S():
    return rf_headless.module('geometry.build_ops')


def O():
    return rf_headless.module('geometry.mesh_ops')


# ----------------------------------------------------------------------------- sources

class Plane:
    def project(self, p): return Vector((p.x, p.y, 0.0))
    def normal(self, p): return Vector((0, 0, 1))


class Cylinder:
    """Axis z, radius r: surface normal points outward."""
    def __init__(self, r=1.0): self.r = r
    def project(self, p):
        d = Vector((p.x, p.y, 0))
        if d.length < 1e-12: return None
        d.normalize()
        return Vector((d.x * self.r, d.y * self.r, p.z))
    def normal(self, p):
        d = Vector((p.x, p.y, 0)); d.normalize(); return d


class MeshSource:
    """A real source mesh through a BVH (uneven / variable density tessellations)."""
    def __init__(self, bm):
        self.bvh = BVHTree.FromBMesh(bm)
    def project(self, p):
        loc, nrm, _, _ = self.bvh.find_nearest(Vector(p))
        return loc
    def normal(self, p):
        loc, nrm, _, _ = self.bvh.find_nearest(Vector(p))
        n = Vector(nrm)
        return n if n.z >= 0 else -n


def wavy(x, y): return 0.05 * math.sin(2 * x) * math.cos(2 * y)


def uneven_source(seed=1, n=12, density_split=False):
    """Wavy surface with jittered, uneven quads (optionally dense on x<0, coarse on x>0)."""
    rnd = random.Random(seed)
    bm = bmesh.new()
    xs = sorted({-2 + 4 * i / n for i in range(n + 1)} | ({-2 + 2 * i / (4 * n) for i in range(4 * n)} if density_split else set()))
    ys = [-2 + 4 * j / n for j in range(n + 1)]
    grid = []
    for j, y in enumerate(ys):
        row = []
        for i, x in enumerate(xs):
            jx = 0 if i in (0, len(xs) - 1) else rnd.uniform(-0.3, 0.3) * (xs[1] - xs[0])
            jy = 0 if j in (0, n) else rnd.uniform(-0.3, 0.3) * (ys[1] - ys[0])
            row.append(bm.verts.new((x + jx, y + jy, wavy(x + jx, y + jy))))
        grid.append(row)
    for j in range(len(ys) - 1):
        for i in range(len(xs) - 1):
            bm.faces.new((grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]))
    bm.normal_update()
    return bm


def line(a, b, n=60):
    a, b = Vector(a), Vector(b)
    return [a + (b - a) * (i / n) for i in range(n + 1)]


def arc(r, a0, a1, n=120, z=0.0):
    return [Vector((r * math.cos(a0 + (a1 - a0) * i / n), r * math.sin(a0 + (a1 - a0) * i / n), z)) for i in range(n + 1)]


class StripTestCase(unittest.TestCase):
    def setUp(self):
        self.S, self.O = S(), O()
        self.bm = bmesh.new()

    def tearDown(self):
        self.bm.free()

    def build(self, pts, src, **kw):
        kw.setdefault('width', 0.2)
        kw.setdefault('to_world', IDENT)
        kw.setdefault('to_local', IDENT)
        return self.S.build(self.bm, pts, project=src.project, normal=src.normal, **kw)

    def q(self, faces, src, to_world=IDENT):
        return self.S.quality(faces, to_world=to_world, normal=src.normal)

    def valid(self):
        self.assertEqual(self.O.validate(self.bm), [])
        self.assertTrue(all(len(e.link_faces) <= 2 for e in self.bm.edges))


# ----------------------------------------------------------------------------- stroke processing

class TestStroke(unittest.TestCase):
    def test_resample_spacing(self):
        S_ = S()
        pts = S_.resample(line((0, 0, 0), (1, 0, 0), 7), 0.1)
        d = [(b - a).length for a, b in zip(pts, pts[1:])]
        self.assertTrue(all(abs(x - 0.1) < 1e-6 for x in d[:-1]))
        self.assertAlmostEqual(pts[-1].x, 1.0)

    def test_corners_and_split_angle(self):
        S_ = S()
        pts = S_.resample(line((0, 0, 0), (1, 0, 0)) + line((1, 0, 0), (1, 1, 0))[1:], 0.02)
        c = S_.corner_indices(pts, 60, 0.15)
        self.assertEqual(len(c), 1)
        self.assertLess((pts[c[0]] - Vector((1, 0, 0))).length, 0.05)
        self.assertEqual(S_.corner_indices(pts, 100, 0.15), [])            # 90 deg < split angle
        smooth = S_.resample(arc(1, 0, math.pi), 0.02)
        self.assertEqual(S_.corner_indices(smooth, 30, 0.15), [])

    def test_curve_fit(self):
        S_ = S()
        pts = arc(1, 0, math.pi / 2, 40)
        pieces = S_.fit_curve(pts, 0.002)
        path = S_.Path(pieces)
        self.assertAlmostEqual(path.length, math.pi / 2, places=2)
        for k in range(11):
            p, t = path.at(path.length * k / 10)
            self.assertAlmostEqual(Vector((p.x, p.y)).length, 1.0, places=2)


# ----------------------------------------------------------------------------- acceptance scenarios

class TestAcceptance(StripTestCase):
    def test_straight_strip(self):
        r = self.build(line((0, 0, 0), (2, 0, 0)), Plane())
        q = self.q(r['faces'], Plane())
        self.assertEqual(q['count'], 10)                                    # square quads
        self.assertLess(q['width_cv'], 1e-6); self.assertAlmostEqual(q['width_mean'], 0.2, places=5)
        self.assertLess(q['spacing_cv'], 1e-3)
        self.assertAlmostEqual(q['aspect_min'], 1.0, places=2); self.assertAlmostEqual(q['aspect_max'], 1.0, places=2)
        self.assertGreater(q['min_angle'], 89.9); self.assertLess(q['max_twist'], 0.01)
        self.assertEqual(q['flipped'], 0)
        self.valid()

    def test_curved_strip(self):
        r = self.build(arc(1, 0, math.pi), Plane())
        q = self.q(r['faces'], Plane())
        self.assertEqual(q['count'], 16)                                    # pi / 0.2
        self.assertLess(q['width_cv'], 0.01)
        self.assertLess(q['spacing_cv'], 0.05)                              # inner/outer rails differ, centers even
        self.assertGreater(q['min_angle'], 75); self.assertLess(q['max_twist'], 15)
        self.assertEqual(q['flipped'], 0)
        self.valid()

    def test_tight_corner(self):
        pts = line((0, 0, 0), (1, 0, 0)) + line((1, 0, 0), (1, 1, 0))[1:]
        r = self.build(pts, Plane(), split_angle=60)
        q = self.q(r['faces'], Plane())
        self.assertEqual(q['count'], 10)
        widths = [(a.co - b.co).length for a, b in zip(r['left'], r['right'])]
        corner = max(range(len(widths)), key=lambda i: widths[i])
        self.assertAlmostEqual(widths[corner], 0.2 * math.sqrt(2), places=2)          # mitred corner
        others = [w for i, w in enumerate(widths) if i != corner]
        self.assertTrue(all(abs(w - 0.2) < 1e-3 for w in others))
        self.assertLess(abs((r['left'][corner].co + r['right'][corner].co) / 2 - Vector((1, 0, 0))).length if False else
                        ((r['left'][corner].co + r['right'][corner].co) / 2 - Vector((1, 0, 0))).length, 0.03)
        self.assertGreater(q['min_angle'], 44); self.assertEqual(q['flipped'], 0)
        self.valid()
        # without corner detection the bend is rounded instead (no mitred section)
        bm2 = bmesh.new()
        r2 = self.S.build(bm2, pts, width=0.2, project=Plane().project, normal=Plane().normal,
                          to_world=IDENT, to_local=IDENT, split_angle=180)
        w2 = [(a.co - b.co).length for a, b in zip(r2['left'], r2['right'])]
        self.assertLess(max(w2), 0.2 * 1.05)
        bm2.free()

    def test_uneven_source_quads(self):
        src_bm = uneven_source(seed=3)
        src = MeshSource(src_bm)
        r = self.build(line((-1.5, -0.3, 0), (1.5, 0.4, 0)), src, width=0.25)
        q = self.q(r['faces'], src)
        self.assertLess(q['width_cv'], 0.03)
        self.assertLess(q['spacing_cv'], 0.05)
        self.assertEqual(q['flipped'], 0)
        for v in r['left'] + r['right']:                                    # on the surface
            self.assertLess((src.project(v.co) - v.co).length, 1e-5)
        self.valid()
        src_bm.free()

    def test_variable_source_density(self):
        src_bm = uneven_source(seed=5, density_split=True)
        src = MeshSource(src_bm)
        r = self.build(line((-1.6, 0.2, 0), (1.6, 0.2, 0)), src, width=0.2)
        widths = [(a.co - b.co).length for a, b in zip(r['left'], r['right'])]
        dense = [w for w, a in zip(widths, r['left']) if a.co.x < -0.2]
        coarse = [w for w, a in zip(widths, r['left']) if a.co.x > 0.2]
        self.assertAlmostEqual(sum(dense) / len(dense), sum(coarse) / len(coarse), delta=0.01)
        q = self.q(r['faces'], src)
        self.assertLess(q['spacing_cv'], 0.05)
        self.valid()
        src_bm.free()

    def test_non_uniform_object_scale(self):
        """Target scaled (3, 0.5, 1): strips in x and y have the same WORLD width and spacing."""
        M = Matrix.Diagonal((3, 0.5, 1, 1))
        Mi = M.inverted()
        to_world = lambda co: M @ Vector(co)
        to_local = lambda p: Mi @ Vector(p)
        for a, b in (((0, 0, 0), (2, 0, 0)), ((0, 0, 0), (0, 2, 0))):
            bm = bmesh.new()
            r = self.S.build(bm, line(a, b), width=0.2, project=Plane().project, normal=Plane().normal,
                             to_world=to_world, to_local=to_local)
            q = self.S.quality(r['faces'], to_world=to_world, normal=Plane().normal)
            self.assertAlmostEqual(q['width_mean'], 0.2, places=4)
            self.assertAlmostEqual(q['spacing_mean'], 0.2, places=3)
            self.assertEqual(q['count'], 10)
            self.assertGreater(q['min_angle'], 89.5)
            # local coordinates really are scaled (written through to_local)
            v = r['left'][-1]
            self.assertAlmostEqual((to_world(v.co) - Vector(b)).length, 0.1, places=4)
            bm.free()

    def test_twist_on_cylinder(self):
        cyl = Cylinder(1.0)
        pts = [Vector((math.cos(a), math.sin(a), 0.3 * a)) for a in (i * 2 * math.pi / 200 for i in range(201))]
        r = self.build(pts, cyl, width=0.2)
        q = self.q(r['faces'], cyl)
        self.assertEqual(q['flipped'], 0)
        self.assertLess(q['max_twist'], 15)                                  # no flips between sections
        self.assertLess(q['width_cv'], 0.02)
        for v in r['left'] + r['right']:
            self.assertAlmostEqual(Vector((v.co.x, v.co.y)).length, 1.0, places=5)
        self.valid()


class TestAttachment(StripTestCase):
    def grid(self):
        """2x2 quads on z=0, x in [-0.4, 0], y in [-0.2, 0.2] (boundary edges on every side)."""
        bm = self.bm
        rows = [[bm.verts.new((-0.4 + 0.2 * x, -0.2 + 0.2 * y, 0)) for x in range(3)] for y in range(3)]
        for y in range(2):
            for x in range(2):
                bm.faces.new((rows[y][x], rows[y][x + 1], rows[y + 1][x + 1], rows[y + 1][x]))
        bm.normal_update()
        return rows

    def test_boundary_edge_attachment_and_snapped_width(self):
        rows = self.grid()
        edge_x0 = [e for e in self.bm.edges if len(e.link_faces) == 1 and all(abs(v.co.x) < 1e-9 for v in e.verts)]
        start = self.S.boundary_edge_near(edge_x0, Vector((0.01, 0.1, 0)), 0.05, IDENT)
        self.assertIsNotNone(start)
        nv = len(self.bm.verts)
        r = self.build(line((0.0, 0.1, 0), (1.0, 0.1, 0)), Plane(), width=0.5, start_edge=start, size_method='SNAPPED')
        self.assertAlmostEqual(r['width'], 0.2)                              # inherited from the edge
        self.assertEqual(set(start.verts), {r['left'][0], r['right'][0]})    # verts reused
        self.assertEqual(len(self.bm.verts), nv + 2 * r['count'])
        self.assertEqual(len(start.link_faces), 2)                           # now an interior edge
        q = self.q(r['faces'], Plane())
        self.assertLess(q['width_cv'], 1e-3); self.assertEqual(q['flipped'], 0)
        self.valid()

    def test_both_ends_attached(self):
        rows = self.grid()
        a = next(e for e in self.bm.edges if len(e.link_faces) == 1 and {rows[1][2], rows[2][2]} == set(e.verts))
        # a second patch to connect to
        far = [self.bm.verts.new((1.0, 0.0, 0)), self.bm.verts.new((1.2, 0.0, 0)),
               self.bm.verts.new((1.2, 0.2, 0)), self.bm.verts.new((1.0, 0.2, 0))]
        self.bm.faces.new(far)
        b = next(e for e in self.bm.edges if set(e.verts) == {far[0], far[3]})
        r = self.build(line((0.0, 0.1, 0), (1.0, 0.1, 0)), Plane(), width=0.2, start_edge=a, end_edge=b, size_method='SNAPPED')
        self.assertEqual(len(a.link_faces), 2); self.assertEqual(len(b.link_faces), 2)
        self.assertEqual(r['count'], 5)
        self.valid()

    def test_attached_end_leaves_the_edge_square(self):
        """A stroke that starts beside the attached edge (an L turn) or leaves it at an angle: the
        first quad continues the faces behind the edge (square to it), it is not a skewed parallelogram."""
        for stroke in (line((0.2, 0.15, 0), (0.25, 1.2, 0)),           # starts out from the edge, turns up (L turn)
                       line((0.02, 0.1, 0), (0.9, 0.7, 0))):           # leaves the edge at about 35 degrees
            self.tearDown(); self.setUp()
            rows = self.grid()
            start = next(e for e in self.bm.edges if len(e.link_faces) == 1 and set(e.verts) == {rows[1][2], rows[2][2]})
            r = self.build(stroke, Plane(), width=0.2, start_edge=start, size_method='SNAPPED')
            # the first quad's corners on the edge are about square (it was a skewed parallelogram)
            l0, r0, l1, r1 = (v.co for v in (r['left'][0], r['right'][0], r['left'][1], r['right'][1]))
            for a, b, c in ((l0, r0, l1), (r0, l0, r1)):
                ang = math.degrees((b - a).angle(c - a))
                self.assertLess(abs(ang - 90), 12, f'first quad corner {ang:.1f} for stroke to {tuple(stroke[-1])}')
            q = self.q(r['faces'], Plane())
            self.assertGreater(q['min_angle'], 40, f'stroke to {tuple(stroke[-1])}: {q}'); self.assertEqual(q['flipped'], 0)
            self.valid()

    def test_face_attachment(self):
        """A stroke starting inside a face attaches to the boundary edge it leaves through."""
        self.grid()
        face = next(f for f in self.bm.faces if all(v.co.x >= -0.2 - 1e-5 for v in f.verts) and all(v.co.y >= -1e-5 for v in f.verts))
        e = self.S.face_exit_edge(face, Vector((1, 0, 0)), IDENT)
        self.assertTrue(all(abs(v.co.x) < 1e-5 for v in e.verts))
        r = self.build(line((-0.1, 0.1, 0), (0.8, 0.1, 0)), Plane(), start_edge=e, size_method='SNAPPED')
        self.assertEqual(len(e.link_faces), 2)
        self.valid()

    def test_alongside_boundary_chain(self):
        rows = self.grid()
        chain = [rows[0][2], rows[1][2], rows[2][2]]                         # the x=0 side
        r = self.S.alongside(self.bm, chain, width=0.15, side_hint=Vector((0.3, 0, 0)),
                             project=Plane().project, normal=Plane().normal, to_world=IDENT, to_local=IDENT)
        self.assertEqual(len(r['faces']), 2)
        self.assertTrue(all(abs(v.co.x - 0.15) < 1e-6 for v in r['new']))   # on the stroke's side, width away
        self.assertTrue(all(len(e.link_faces) == 2 for e in self.bm.edges if all(abs(v.co.x) < 1e-9 for v in e.verts)))
        self.valid()

    def test_alongside_meets_the_edge_at_a_corner(self):
        """Beside a strip that hangs from another one (a T): the chain turns the corner onto the top
        strip's edge. Only the straight side is followed and the last quad connects to the top strip's
        next vertex (it made a skewed extra quad around the corner)."""
        bm = self.bm
        top = [bm.verts.new((0.2 * x, 0.0, 0)) for x in range(4)]               # top strip: y in [0, 0.2]
        up = [bm.verts.new((0.2 * x, 0.2, 0)) for x in range(4)]
        for x in range(3): bm.faces.new((top[x], top[x + 1], up[x + 1], up[x]))
        col = [top[0]] + [bm.verts.new((0.0, -0.2 * y, 0)) for y in range(1, 4)]  # hanging strip, x in [-0.2, 0]
        col_l = [top[0]] + [bm.verts.new((-0.2, -0.2 * y, 0)) for y in range(1, 4)]
        col_l[0] = bm.verts.new((-0.2, 0.0, 0))
        bm.faces.new((col_l[0], top[0], up[0], bm.verts.new((-0.2, 0.2, 0))))
        for y in range(3): bm.faces.new((col_l[y + 1], col[y + 1], col[y], col_l[y]))
        bm.normal_update()
        chain = [col[3], col[2], col[1], top[0], top[1]]                        # the side, then the corner
        r = self.S.alongside(bm, chain, width=0.2, side_hint=Vector((0.1, -0.3, 0)),
                             project=Plane().project, normal=Plane().normal, to_world=IDENT, to_local=IDENT)
        self.assertEqual(len(r['faces']), 3)
        self.assertIn(top[1], r['new'])                                         # connects to the top strip
        self.assertEqual(len(bm.edges.get((top[0], top[1])).link_faces), 2)
        q = self.q(r['faces'], Plane())
        self.assertGreater(q['min_angle'], 80); self.assertEqual(q['flipped'], 0)
        self.valid()

    def test_failure_rolls_back(self):
        """A failure part way (here: the source gives no valid point) leaves the mesh unchanged."""
        rows = self.grid()
        start = next(e for e in self.bm.edges if len(e.link_faces) == 1 and all(abs(v.co.x) < 1e-5 for v in e.verts))
        class Broken(Plane):
            def project(self, p):
                return Vector((float('nan'),) * 3) if p.x > 0.5 else Vector((p.x, p.y, 0))
        n = (len(self.bm.verts), len(self.bm.edges), len(self.bm.faces))
        with self.assertRaises(self.O.MeshOpError):
            self.build(line((0.0, 0.1, 0), (1.0, 0.1, 0)), Broken(), start_edge=start)
        self.assertEqual((len(self.bm.verts), len(self.bm.edges), len(self.bm.faces)), n)
        self.valid()


class TestEditing(StripTestCase):
    def test_change_segment_count(self):
        r = self.build(arc(1, 0, math.pi / 2), Plane())
        ends = (r['left'][0], r['right'][0], r['left'][-1], r['right'][-1])
        out = self.S.rebuild(self.bm, r['faces'], count=4, project=Plane().project, normal=Plane().normal,
                             to_world=IDENT, to_local=IDENT)
        q = self.q(out['faces'], Plane())
        self.assertEqual(q['count'], 4)
        self.assertEqual((out['left'][0], out['right'][0], out['left'][-1], out['right'][-1]), ends)
        self.assertLess(q['spacing_cv'], 0.05); self.assertEqual(q['flipped'], 0)
        self.assertEqual(len(self.bm.faces), 4)
        self.valid()

    def test_count_refused_when_sides_attached(self):
        r = self.build(line((0, 0, 0), (1, 0, 0)), Plane())
        # another face attached to the side of the strip
        v = r['left'][2]
        extra = self.bm.verts.new(v.co + Vector((0, 0.3, 0)))
        self.bm.edges.new((v, extra))
        n = (len(self.bm.verts), len(self.bm.faces))
        with self.assertRaises(self.S.StripError):
            self.S.rebuild(self.bm, r['faces'], count=3, project=Plane().project, normal=Plane().normal,
                           to_world=IDENT, to_local=IDENT)
        self.assertEqual((len(self.bm.verts), len(self.bm.faces)), n)

    def test_width_change_evens_uneven_quads(self):
        r = self.build(line((0, 0, 0), (2, 0, 0)), Plane())
        rnd = random.Random(7)
        for v in r['left'] + r['right']:
            v.co.y *= rnd.uniform(0.5, 1.6)                                  # uneven
        self.assertGreater(self.q(r['faces'], Plane())['width_cv'], 0.1)
        self.S.rebuild(self.bm, r['faces'], width=0.3, project=Plane().project, normal=Plane().normal,
                       to_world=IDENT, to_local=IDENT)
        q = self.q(r['faces'], Plane())
        self.assertAlmostEqual(q['width_mean'], 0.3, places=5)
        self.assertLess(q['width_cv'], 1e-5)
        self.valid()

    def test_width_change_keeps_attached_verts(self):
        rows_bm = self.bm
        a0, a1 = rows_bm.verts.new((0, -0.1, 0)), rows_bm.verts.new((0, 0.1, 0))
        b0, b1 = rows_bm.verts.new((-0.2, 0.1, 0)), rows_bm.verts.new((-0.2, -0.1, 0))
        rows_bm.faces.new((a0, a1, b0, b1))
        start = next(e for e in rows_bm.edges if set(e.verts) == {a0, a1})
        r = self.build(line((0, 0, 0), (1, 0, 0)), Plane(), start_edge=start, size_method='SNAPPED')
        before = (a0.co.copy(), a1.co.copy())
        self.S.rebuild(self.bm, r['faces'], width=0.4, project=Plane().project, normal=Plane().normal,
                       to_world=IDENT, to_local=IDENT)
        self.assertEqual((a0.co, a1.co), before)
        widths = [(a.co - b.co).length for a, b in zip(r['left'], r['right'])][1:]
        self.assertTrue(all(abs(w - 0.4) < 1e-6 for w in widths))
        self.valid()

    def test_curve_handles_reshape(self):
        r = self.build(line((0, 0, 0), (2, 0, 0)), Plane())
        pieces = self.S.center_curve(r['faces'], IDENT)
        self.assertEqual(len(pieces), 1)
        b = pieces[0]
        b.p[1] = b.p[1] + Vector((0, 0.6, 0)); b.p[2] = b.p[2] + Vector((0, 0.6, 0))       # drag the handles
        b._table = None
        self.S.reshape(self.bm, r['faces'], pieces, project=Plane().project, normal=Plane().normal,
                       to_world=IDENT, to_local=IDENT)
        q = self.q(r['faces'], Plane())
        self.assertEqual(q['count'], 10)
        self.assertLess(q['width_cv'], 0.01)                                  # width kept
        mid = (r['left'][5].co + r['right'][5].co) / 2
        self.assertAlmostEqual(mid.y, b.eval(0.5).y, delta=0.05)              # follows the curve
        self.assertGreater(mid.y, 0.3)
        self.assertEqual(q['flipped'], 0)
        self.valid()



class TestClosedStrips(StripTestCase):
    """Rings (circle, ellipse, irregular closed shapes): the last cross section is the first one."""

    def ring(self, rx, ry, n=60, gap=0.05, wobble=0.0):
        return [Vector((rx * math.cos(a) * (1 + wobble * math.sin(3 * a)), ry * math.sin(a) * (1 + wobble * math.sin(3 * a)), 0))
                for a in (2 * math.pi * k / n * (1 - gap) for k in range(n + 1))]

    def test_rings_close(self):
        for label, pts in (('circle', self.ring(1, 1)), ('ellipse', self.ring(1.6, 0.7)), ('irregular', self.ring(1.2, 1, wobble=0.15))):
            self.bm.free(); self.bm = bmesh.new()
            r = self.build(pts, Plane(), closed=True)
            faces = r['faces']
            self.assertTrue(r['closed'], label)
            self.valid()
            # a ring: no open ends, every vertex in exactly 2 faces, as many verts as 2 x faces
            self.assertTrue(all(len(v.link_faces) == 2 for v in self.bm.verts), label)
            self.assertEqual(len(self.bm.verts), 2 * len(faces), label)
            self.assertEqual(sum(1 for e in self.bm.edges if len(e.link_faces) == 1), 2 * len(faces), label)

    def test_tiny_ring_is_refused(self):
        with self.assertRaises(self.S.StripError):
            self.build(self.ring(0.04, 0.04, n=12), Plane(), closed=True, width=0.2)
        self.assertEqual(len(self.bm.verts), 0)


if __name__ == '__main__':
    unittest.main()
