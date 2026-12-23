"""B: Contours section methods (rfmesh/contour_ops.py, M14) and their comparison on identical fixtures.

Fixtures (world space, built with bmesh): smooth cylinder, cube (sharp corners), tilted cut
through the cube, U-shaped prism (concave / overhang section), cylinder with split edges (an
unmerged seam), cylinder in two disconnected halves, cylinder with flipped normals, dense
cylinder (~262k triangles). The reference section is Walk on the intact version of the same
fixture (exact plane / mesh intersection).

Metrics per method and fixture (written to tests/_out/contours_methods.json):
  ms            processing time of the section (+ refinement)
  closed        whether a closed loop was found
  max_err       vertex placement error: max over result points of max(distance to the surface,
                distance to the plane)
  missed        fraction of the reference section farther than 1% of the fixture size from the result
  corner_err    (cube) max distance from a true corner to the nearest result point; and after
                resampling to 16 vertices with UNIFORM and CURVATURE placement
"""

import json
import math
import time
import unittest
from pathlib import Path

import bmesh
import numpy as np
from mathutils import Matrix, Vector

from tests.blender import rf_headless

OUT = Path(__file__).resolve().parents[1] / '_out' / 'contours_methods.json'


def C():
    return rf_headless.module('geometry.contour_ops')


def to_arrays(bm):
    bm.verts.ensure_lookup_table()
    tris = bm.calc_loop_triangles()
    V = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
    T = np.array([[l.vert.index for l in t] for t in tris], dtype=np.int64)
    return V, T


def cylinder(segments=64, rings=8, r=1.0, h=4.0, caps=True):
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=caps, cap_tris=False, segments=segments, radius1=r, radius2=r, depth=h)
    if rings > 1:
        side = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-6]
        bmesh.ops.subdivide_edges(bm, edges=side, cuts=rings - 1, use_grid_fill=True)
    bm.verts.index_update()
    return bm


def cube(size=2.0):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)
    bm.verts.index_update()
    return bm


def u_prism():
    """U shape in xy (outer 2 x 2, slot 1 wide, 1.4 deep from the top), extruded along z (-2..2)."""
    pts = [(-1, -1), (1, -1), (1, 1), (0.5, 1), (0.5, -0.4), (-0.5, -0.4), (-0.5, 1), (-1, 1)]
    bm = bmesh.new()
    bot = [bm.verts.new((x, y, -2)) for x, y in pts]
    f = bm.faces.new(bot)
    res = bmesh.ops.extrude_face_region(bm, geom=[f])
    top = [g for g in res['geom'] if isinstance(g, bmesh.types.BMVert)]
    for v in top: v.co.z = 2
    side = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-6]
    bmesh.ops.subdivide_edges(bm, edges=side, cuts=5)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.verts.index_update()
    return bm


def split_seam(bm):
    """Unmerge the vertical edges at angle 0 (x > 0, y ~ 0): split edges / duplicate vertices."""
    es = [e for e in bm.edges if all(v.co.x > 0.5 and abs(v.co.y) < 1e-6 for v in e.verts)]
    bmesh.ops.split_edges(bm, edges=es)
    bm.verts.index_update()
    return bm


def two_halves(bm, gap=0.01):
    """Cut the cylinder into two disconnected halves (x < 0 / x > 0) with a gap."""
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, 0), plane_no=(1, 0, 0))
    es = [e for e in bm.edges if all(abs(v.co.x) < 1e-6 for v in e.verts)]
    bmesh.ops.split_edges(bm, edges=es)
    for v in bm.verts:
        # each side moves away from the plane by gap / 2 (the duplicated seam verts go with their faces)
        side = sum(f.calc_center_median().x for f in v.link_faces)
        v.co.x += gap / 2 if side > 0 else -gap / 2
    bm.verts.index_update()
    return bm


def flip_half(bm):
    for f in bm.faces:
        if f.calc_center_median().y > 0: f.normal_flip()
    return bm


class Fixture:
    def __init__(self, name, bm, origin, normal, start, outward, view, corners=None, reference=None):
        V, T = to_arrays(bm)
        self.name = name
        self.surface = C().Surface(V, T)
        self.origin, self.normal = Vector(origin), Vector(normal).normalized()
        self.start, self.outward = Vector(start), Vector(outward)
        self.view = view                       # [(o, d)] view rays for Fast
        self.corners = corners or []
        self.reference = reference             # reference section points (exact)
        bm.free()

    def run(self, method, refinement=2, grid=None):
        t = time.perf_counter()
        pts, closed, info = C().section(self.surface, method, self.origin, self.normal, self.start,
                                        grid_size=grid or self.surface.size * 0.004, subdivisions=2,
                                        outward=self.outward, view_rays=self.view, fast_rays=256,
                                        ray_depth=1, refinement=refinement if method != 'WALK' else 0)
        return pts, closed, (time.perf_counter() - t) * 1000, info

    def metrics(self, pts, closed, ms):
        s = self.surface
        errs = [max(s.nearest(p)[3], abs(self.normal.dot(p - self.origin))) for p in pts]
        tol = s.size * 0.01
        missed = None
        if self.reference:
            segs = list(zip(pts, pts[1:] + (pts[:1] if closed else [])))
            def dist(q):
                best = min((q - p).length for p in pts)
                for a, b in segs:
                    ab = b - a
                    L = ab.length_squared
                    if L == 0: continue
                    f = max(0.0, min(1.0, (q - a).dot(ab) / L))
                    best = min(best, (a + ab * f - q).length)
                return best
            ref = self.reference
            missed = sum(1 for q in ref if dist(q) > tol) / len(ref)
        m = {'ms': round(ms, 2), 'closed': closed, 'points': len(pts), 'max_err': max(errs) if errs else None,
             'missed': missed}
        if self.corners:
            m['corner_err'] = max(min((c - p).length for p in pts) for c in self.corners)
            for placement in ('UNIFORM', 'CURVATURE'):
                loop = C().resample(pts, closed, 16, placement=placement)
                m[f'corner_err_16_{placement.lower()}'] = max(min((c - p).length for p in loop) for c in self.corners)
        return m


def reference_walk(bm_builder, origin, normal, start, n=400):
    bm = bm_builder()
    V, T = to_arrays(bm)
    bm.free()
    s = C().Surface(V, T)
    pts, closed, _ = C().slice_walk(s, origin, normal, start)
    total, _ = C().polyline_length(pts, closed)
    return C()._sample(pts, closed, [total * i / n for i in range(n)])


def fixtures():
    z0 = 0.37                                   # a cut between rings
    o, nz = (0, 0, z0), (0, 0, 1)
    side_view = [(Vector((6, y, z0)), Vector((-1, 0, 0))) for y in (0.0, -0.25, 0.25)]
    ref_cyl = reference_walk(cylinder, o, nz, (1, 0, z0))
    tilt = Vector((0.35, 0.1, 1)).normalized()
    fx = [
        Fixture('cylinder', cylinder(), o, nz, (1, 0, z0), (1, 0, 0), side_view, reference=ref_cyl),
        Fixture('cube (sharp corners)', cube(), o, nz, (1, 0, z0), (1, 0, 0), side_view,
                corners=[Vector((x, y, z0)) for x in (-1, 1) for y in (-1, 1)],
                reference=reference_walk(cube, o, nz, (1, 0, z0))),
        Fixture('cube, tilted cut', cube(), (0, 0, 0.1), tilt, (1, 0, 0.1 - 0.35 / tilt.z * 0 + 0), (1, 0, 0), side_view,
                reference=reference_walk(cube, (0, 0, 0.1), tilt, (1, 0, 0.1))),
        Fixture('U prism (concave section)', u_prism(), o, nz, (0, -1, z0), (0, -1, 0),
                [(Vector((0, -6, z0)), Vector((0, 1, 0))), (Vector((-0.75, -6, z0)), Vector((0, 1, 0))), (Vector((0.75, -6, z0)), Vector((0, 1, 0)))],
                reference=reference_walk(u_prism, o, nz, (0, -1, z0))),
        Fixture('cylinder, split edges', split_seam(cylinder()), o, nz, (-1, 0, z0), (-1, 0, 0),
                [(Vector((-6, y, z0)), Vector((1, 0, 0))) for y in (0.0, -0.25, 0.25)], reference=ref_cyl),
        Fixture('cylinder, two disconnected halves', two_halves(cylinder()), o, nz, (0, -1, z0), (0, -1, 0),
                [(Vector((y, -6, z0)), Vector((0, 1, 0))) for y in (0.0, -0.25, 0.25)], reference=ref_cyl),
        Fixture('cylinder, flipped normals (half)', flip_half(cylinder()), o, nz, (1, 0, z0), (1, 0, 0), side_view,
                reference=ref_cyl),
        Fixture('dense cylinder (~262k tris)', cylinder(segments=512, rings=256), o, nz, (1, 0, z0), (1, 0, 0), side_view,
                reference=ref_cyl),
    ]
    return fx


class TestMethodComparison(unittest.TestCase):
    """Same fixtures, three methods: correctness bounds per method + the metrics report."""

    @classmethod
    def setUpClass(cls):
        cls.results = {}
        for f in fixtures():
            row = {}
            for method in ('WALK', 'SDF', 'FAST'):
                try:
                    pts, closed, ms, info = f.run(method)
                    row[method] = f.metrics(pts, closed, ms)
                    row[method]['stop'] = info.get('stop')
                except Exception as e:                     # recorded, asserted per fixture below
                    row[method] = {'error': f'{type(e).__name__}: {e}'}
            cls.results[f.name] = row
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(cls.results, indent=2, default=str), encoding='utf-8')

    def r(self, fixture, method):
        return self.results[fixture][method]

    def test_walk_is_exact_on_manifold_fixtures(self):
        for name in ('cylinder', 'cube (sharp corners)', 'cube, tilted cut', 'U prism (concave section)',
                     'cylinder, flipped normals (half)', 'dense cylinder (~262k tris)'):
            r = self.r(name, 'WALK')
            self.assertTrue(r.get('closed'), (name, r))
            self.assertLess(r['max_err'], 1e-6, (name, r))
            self.assertEqual(r['missed'], 0.0, (name, r))

    def test_walk_finds_exact_corners(self):
        r = self.r('cube (sharp corners)', 'WALK')
        self.assertLess(r['corner_err'], 1e-6)
        self.assertLess(r['corner_err_16_curvature'], 1e-6, r)        # corners kept as vertices
        self.assertGreater(r['corner_err_16_uniform'], 1e-3, r)       # uniform spacing cuts them

    def test_walk_stops_at_split_edges_and_gaps(self):
        for name in ('cylinder, split edges', 'cylinder, two disconnected halves'):
            r = self.r(name, 'WALK')
            self.assertFalse(r.get('closed'), (name, r))
            self.assertEqual(r.get('stop'), 'boundary', (name, r))

    def test_sdf_closes_over_split_edges_and_gaps(self):
        for name in ('cylinder', 'cylinder, split edges', 'cylinder, two disconnected halves',
                     'cylinder, flipped normals (half)', 'dense cylinder (~262k tris)', 'cube (sharp corners)',
                     'cube, tilted cut', 'U prism (concave section)'):
            r = self.r(name, 'SDF')
            self.assertTrue(r.get('closed'), (name, r))
            self.assertLess(r['missed'], 0.02, (name, r))
            self.assertLess(r['max_err'], 1e-4 * 8, (name, r))         # points snapped onto the section

    def test_fast_on_convex_sections_and_its_limit_on_concave(self):
        for name in ('cylinder', 'cylinder, split edges', 'cylinder, two disconnected halves',
                     'cylinder, flipped normals (half)', 'dense cylinder (~262k tris)', 'cube (sharp corners)'):
            r = self.r(name, 'FAST')
            self.assertTrue(r.get('closed'), (name, r))
            self.assertLess(r['missed'], 0.02, (name, r))
            self.assertLess(r['max_err'], 1e-4, (name, r))
        u = self.r('U prism (concave section)', 'FAST')
        self.assertGreater(u['missed'], 0.05, u)                      # documented limitation
        self.assertLess(self.r('U prism (concave section)', 'SDF')['missed'], 0.02)

    def test_sdf_and_fast_time_do_not_follow_polycount(self):
        for m in ('SDF', 'FAST'):
            coarse, dense = self.r('cylinder', m)['ms'], self.r('dense cylinder (~262k tris)', m)['ms']
            self.assertLess(dense, coarse * 4 + 50, (m, coarse, dense))


class TestRefinementAndLoops(unittest.TestCase):
    def setUp(self):
        bm = cylinder()
        V, T = to_arrays(bm)
        bm.free()
        self.s = C().Surface(V, T)
        self.o, self.n = Vector((0, 0, 0.37)), Vector((0, 0, 1))

    def chord_error(self, pts, closed):
        snap = C().snap_for('SDF', self.s, self.o, self.n, grid_size=0.05)
        m = len(pts)
        return max((snap((pts[i] + pts[(i + 1) % m]) / 2) - (pts[i] + pts[(i + 1) % m]) / 2).length for i in range(m))

    def test_sdf_refinement_does_not_jump_across(self):
        """Snapping a midpoint that is already on the surface keeps it there (not the far side)."""
        pts, closed, info = C().section(self.s, 'SDF', self.o, self.n, Vector((1, 0, 0.37)), grid_size=0.04,
                                        outward=Vector((1, 0, 0)), refinement=3)
        self.assertLess(info['refine last error'], 0.01)
        gaps = [(pts[(i + 1) % len(pts)] - pts[i]).length for i in range(len(pts))]
        self.assertLess(max(gaps), 0.05)

    def test_refinement_reduces_the_worst_segment_error(self):
        pts, closed, _ = C().slice_fast(self.s, self.o, self.n, self.o, rays=12)
        before = self.chord_error(pts, closed)
        snap = C().snap_for('FAST', self.s, self.o, self.n, center=self.o)
        ref, _ = C().refine(pts, closed, snap, passes=3)
        self.assertGreater(len(ref), len(pts))
        self.assertLess(self.chord_error(ref, closed), before * 0.5)

    def test_uniform_resample_is_even(self):
        pts, closed, _ = C().slice_walk(self.s, self.o, self.n, Vector((1, 0, 0.37)))
        loop = C().resample(pts, closed, 16)
        d = [(loop[(i + 1) % 16] - loop[i]).length for i in range(16)]
        self.assertLess((max(d) - min(d)) / (sum(d) / 16), 0.05)

    def test_twist_moves_every_point_one_step(self):
        pts, closed, _ = C().slice_walk(self.s, self.o, self.n, Vector((1, 0, 0.37)))
        loop = C().resample(pts, closed, 16)
        tw = C().twist(pts, closed, loop, 1)
        for i in range(16):
            self.assertLess((tw[i] - loop[(i + 1) % 16]).length, 0.02)

    def test_interpolated_loops_are_projected(self):
        a = [Vector((math.cos(t), math.sin(t), 0)) for t in (0, 1, 2)]
        b = [Vector((math.cos(t), math.sin(t), 1)) for t in (0, 1, 2)]
        rows = C().interpolate_loops(a, b, 3, project=lambda p: Vector((p.x * 2, p.y * 2, p.z)))
        self.assertEqual(len(rows), 3)
        self.assertAlmostEqual(rows[1][0].z, 0.5)
        self.assertAlmostEqual(rows[1][0].x, 2.0)

    def test_errors(self):
        with self.assertRaises(C().ContourError):
            C().slice_walk(self.s, Vector((0, 0, 50)), self.n, Vector((0, 0, 50)))
        with self.assertRaises(ValueError):
            C().section(self.s, 'NOPE', self.o, self.n, self.o)


class TestNearPlane(unittest.TestCase):
    def check(self, V, T):
        s = C().Surface(V, T)
        rng = np.random.default_rng(1)
        for _ in range(20):
            o, n = rng.uniform(-1, 1, 3), rng.normal(size=3)
            n /= np.linalg.norm(n)
            for dist in (0.0, 0.05, 5.0):
                d = (V[T] - o) @ n
                want = np.nonzero((d.min(axis=1) <= dist) & (d.max(axis=1) >= -dist))[0]
                self.assertEqual(s.near_plane(o, n, dist).tolist(), want.tolist())

    def test_same_triangles_as_brute_force(self):
        V, T = to_arrays(cylinder(segments=48, rings=20))
        self.check(V, T)
        self.check(V, np.random.default_rng(2).permutation(T))

    def test_empty_surface(self):
        s = C().Surface(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64))
        self.assertEqual(len(s.near_plane((0, 0, 0), (0, 0, 1), 1.0)), 0)


if __name__ == '__main__':
    unittest.main()
