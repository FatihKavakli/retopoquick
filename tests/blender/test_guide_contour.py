"""B: rings and quads of the Contour tool's guide curve (geometry/guide_strip.py) on tube fixtures."""

import math
import unittest
from collections import Counter

import numpy as np
from mathutils import Vector

from tests.blender import rf_headless
from tests.blender.test_contour_ops import cylinder, to_arrays


def C(): return rf_headless.module('geometry.contour_ops')
def G(): return rf_headless.module('geometry.guide_curve')
def S(): return rf_headless.module('geometry.guide_strip')


ARM = [(0, 0, 0), (0.3, 0, 2), (0, 0, 4), (1.2, 0, 5.5), (3, 0, 6)]
S_PIPE = [(0, 0, 0), (0, 0, 2), (2, 0, 4), (2, 2, 6), (0, 2, 8), (0, 0, 10)]


def tube(points, radius=0.5, segments=48, spacing=0.08, *, linear=False, hole=None, noncircular=0.0):
    """(V, T) of a capped tube around a curve; radius may be a function of the fraction along it;
    `hole` leaves out the faces of (first ring, last ring, first segment, last segment)."""
    curve = G().evaluate(points, interpolation='LINEAR' if linear else 'SMOOTH')
    sts = G().stations(curve, spacing)
    rad = radius if callable(radius) else (lambda f: radius)
    V, T = [], []
    for i, st in enumerate(sts):
        v = st.tangent.cross(st.u)
        r = rad(i / (len(sts) - 1))
        for k in range(segments):
            a = 2 * math.pi * k / segments
            V.append(st.origin + (st.u * math.cos(a) * (1 + noncircular) + v * math.sin(a)) * r)
    for i in range(len(sts) - 1):
        for k in range(segments):
            if hole and hole[0] <= i < hole[1] and hole[2] <= k < hole[3]: continue
            a, b = i * segments + k, i * segments + (k + 1) % segments
            T += [(a, b, b + segments), (a, b + segments, a + segments)]
    for i, st, flip in ((0, sts[0], True), (len(sts) - 1, sts[-1], False)):
        c = len(V)
        V.append(st.origin)
        for k in range(segments):
            a, b = i * segments + k, i * segments + (k + 1) % segments
            T.append((b, a, c) if flip else (a, b, c))
    return np.array([tuple(p) for p in V]), np.array(T, dtype=np.int64)


def merged(*parts):
    """One surface of several (V, T)."""
    return C().Surface.from_parts(parts)


def inner(points, cut=0.1):
    """The control points with the ends moved in, so that the first and last plane miss the caps."""
    p = [Vector(x) for x in points]
    p[0], p[-1] = p[0].lerp(p[1], cut), p[-1].lerp(p[-2], cut)
    return p


class TestGuideStrip(unittest.TestCase):
    def strip(self, surface, points, *, spacing=0.3, count=16, axis=None, interpolation='SMOOTH', closed=False, **kw):
        curve = G().evaluate(points, interpolation=interpolation, closed=closed)
        sts = G().stations(curve, spacing, axis=axis)
        return S().build(sts, lambda st: C().slice_loops(surface, st.origin, st.tangent), count=count,
                         closed=closed, fixed_axis=axis is not None, project=surface.nearest, **kw)

    def assertClean(self, strip, surface, count=16, tol=1e-3):
        """Valid all-quad tube: on the surface, wound outward, no edge with more than two faces."""
        self.assertTrue(strip.valid, strip.problems)
        self.assertEqual({len(f) for f in strip.faces}, {4})
        self.assertLess(max(surface.nearest(p)[3] for p in strip.points), tol)
        edges = Counter()
        directed = Counter()
        for f in strip.faces:
            for a, b in zip(f, f[1:] + f[:1]):
                edges[frozenset((a, b))] += 1
                directed[a, b] += 1
        self.assertLessEqual(max(edges.values()), 2)
        self.assertEqual(max(directed.values()), 1)
        for i, f in enumerate(strip.faces):
            a, b, c, d = (strip.points[k] for k in f)
            mid = (a + b + c + d) / 4
            self.assertGreater((c - a).cross(d - b).dot(surface.nearest(mid)[1]), 0, f'face {i}')

    def slip(self, strip):
        """Largest shift between neighbouring rings, in steps, beyond the straight connection."""
        worst = 0.0
        for a, b in zip(strip.rings, strip.rings[1:]):
            ax, ay = S()._flat(a.points, a.station); bx, by = S()._flat(b.points, b.station)
            d = (np.arctan2(by, bx) - np.arctan2(ay, ax) + math.pi) % (2 * math.pi) - math.pi
            worst = max(worst, abs(d.mean()) * len(ax) / (2 * math.pi))
        return worst

    def test_cylinder(self):
        surface = C().Surface(*to_arrays(cylinder()))
        strip = self.strip(surface, [(0, 0, -1.5), (0, 0, 1.5)])
        self.assertClean(strip, surface)
        self.assertEqual((len(strip.rings), len(strip.faces), strip.problems), (11, 160, []))
        self.assertLess(self.slip(strip), 1e-3)

    def test_arm_and_s_pipe(self):
        for path, kw in ((ARM, {}), (S_PIPE, {}), (ARM, {'noncircular': 0.4}), (ARM, {'radius': lambda f: 0.6 - 0.3 * f})):
            surface = merged(tube(path, **kw))
            strip = self.strip(surface, inner(path))
            self.assertClean(strip, surface)
            self.assertEqual(strip.problems, [])
            self.assertLess(self.slip(strip), 0.5)

    def test_closed_curve(self):
        ring = [(2 * math.cos(a), 2 * math.sin(a), 0) for a in (k * math.pi / 4 for k in range(8))]
        curve = G().evaluate(ring, closed=True)
        V, T = [], []
        n, m = 96, 32
        for i in range(n):
            for k in range(m):
                a, b = 2 * math.pi * i / n, 2 * math.pi * k / m
                V.append(((2 + 0.4 * math.cos(b)) * math.cos(a), (2 + 0.4 * math.cos(b)) * math.sin(a), 0.4 * math.sin(b)))
                p, q, r, s = i * m + k, ((i + 1) % n) * m + k, ((i + 1) % n) * m + (k + 1) % m, i * m + (k + 1) % m
                T += [(p, q, r), (p, r, s)]
        surface = C().Surface(np.array(V), np.array(T))
        strip = self.strip(surface, ring, closed=True)
        self.assertClean(strip, surface)
        self.assertEqual(len(strip.faces), 16 * len(strip.rings))
        self.assertGreater(curve.length, 12)

    def test_the_section_around_the_curve_wins(self):
        """Two parallel tubes cut by the same planes: the rings stay on the tube with the curve."""
        a, b = [(0, 0, 0), (0, 0, 4)], [(1.2, 0, 0), (1.2, 0, 4)]
        surface = merged(tube(a, 0.55), tube(b, 0.3))
        strip = self.strip(surface, [(0.5, 0, 0.5), (0.5, 0, 3.5)])
        self.assertClean(strip, surface)
        self.assertEqual(strip.problems, [])
        self.assertLess(max(p.x for p in strip.points), 0.6)

    def test_twist(self):
        surface = C().Surface(*to_arrays(cylinder()))
        a = self.strip(surface, [(0, 0, -1.5), (0, 0, 1.5)])
        b = self.strip(surface, [(0, 0, -1.5), (0, 0, 1.5)], twist=math.radians(45))
        self.assertClean(b, surface)
        self.assertAlmostEqual(math.degrees(a.points[0].xy.angle(b.points[0].xy)), 45, delta=1)

    def test_ends_past_the_source(self):
        surface = C().Surface(*to_arrays(cylinder()))
        strip = self.strip(surface, [(0, 0, -3), (0, 0, 1.5)])
        self.assertTrue(strip.valid)
        self.assertEqual([s.level for s in strip.problems], [S().WARNING])
        self.assertIn('left out', strip.problems[0].text)
        self.assertFalse(self.strip(surface, [(9, 9, 9), (9, 9, 12)]).valid)

    def test_gap_in_the_middle(self):
        surface = merged(tube([(0, 0, 0), (0, 0, 2)]), tube([(0, 0, 3), (0, 0, 5)]))
        strip = self.strip(surface, [(0, 0, 0.5), (0, 0, 4.5)])
        self.assertFalse(strip.valid)
        self.assertIn('no section', strip.problems[0].text)

    def test_curve_outside(self):
        surface = merged(tube([(0, 0, 0), (0, 0, 4)]))
        strip = self.strip(surface, [(0.7, 0, 0.5), (0.7, 0, 3.5)])
        self.assertTrue(strip.valid)
        self.assertEqual({s.level for s in strip.problems}, {S().WARNING})

    def test_hole(self):
        """Rings through a hole are open: next to closed ones that is an error, alone it is a strip."""
        surface = merged(tube([(0, 0, 0), (0, 0, 4)], hole=(20, 30, 4, 12)))
        strip = self.strip(surface, [(0, 0, 0.5), (0, 0, 3.5)])
        self.assertFalse(strip.valid)
        self.assertIn('open section next to a closed one', ' '.join(s.text for s in strip.problems))
        surface = merged(tube([(0, 0, 0), (0, 0, 4)], hole=(0, 999, 4, 12)))
        strip = self.strip(surface, [(0, 0, 0.5), (0, 0, 3.5)])
        self.assertClean(strip, surface)
        self.assertEqual(len(strip.faces), 15 * (len(strip.rings) - 1))
        self.assertEqual({s.level for s in strip.problems}, {S().WARNING})

    def test_sharp_bend(self):
        """Crossing cuts at a corner are spread; a hairpin tighter than the section is an error."""
        path = [(0, 0, 0), (0, 0, 3), (3, 0, 3)]
        surface = merged(tube([(0, 0, 0), (0, 0, 2.2), (0.8, 0, 3), (3, 0, 3)], 0.5))
        strip = self.strip(surface, inner([(0, 0, 0), (0, 0, 2.2), (0.8, 0, 3), (3, 0, 3)]), spacing=0.15)
        self.assertTrue(strip.valid, strip.problems)
        align, calls = S().align_ring, []
        S().align_ring = lambda *a: calls.append(1) or align(*a)
        try: strip = self.strip(surface, inner([(0, 0, 0), (0, 0, 2.2), (0.8, 0, 3), (3, 0, 3)]), spacing=0.15)
        finally: S().align_ring = align
        self.assertEqual(len(calls), len(strip.rings), 'each ring is aligned once, after the cuts are spread')
        self.assertClean(strip, surface, tol=1e-2)
        ball = C().Surface(*to_arrays(cylinder(r=2.0, h=6.0)))
        strip = self.strip(ball, [(-0.2, 0, -2), (0, 0, 0), (0.2, 0, -2)], spacing=0.2)
        self.assertFalse(strip.valid)
        self.assertIn('too sharp', ' '.join(s.text for s in strip.problems))

    def test_branch_and_narrow(self):
        wide = merged(tube([(0, 0, 0), (0, 0, 4)], lambda f: 0.3 if f < 0.5 else 1.0))
        strip = self.strip(wide, [(0, 0, 0.5), (0, 0, 3.5)])
        self.assertTrue(strip.valid)
        self.assertIn('changes suddenly', strip.problems[0].text)
        strip = self.strip(wide, [(0, 0, 0.5), (0, 0, 1.5)], tolerance=1.0)
        self.assertIn('narrow', strip.problems[0].text)

    def test_smoothing_and_offset(self):
        surface = merged(tube(ARM))
        self.assertClean(self.strip(surface, inner(ARM), smoothing=1.0), surface)
        out = self.strip(surface, inner(ARM), offset=0.1)
        d = [surface.nearest(p) for p in out.points]
        self.assertAlmostEqual(min(x[3] for x in d), 0.1, delta=2e-3)
        self.assertTrue(all((p - x[0]).dot(x[1]) > 0 for p, x in zip(out.points, d)))

    def test_fixed_axis(self):
        surface = merged(tube(ARM))
        strip = self.strip(surface, inner(ARM)[:3], axis=(0, 0, 1))
        self.assertClean(strip, surface)
        for r in strip.rings: self.assertLess(np.ptp(r.points[:, 2]), 1e-6)

    def test_clip(self):
        """Half rings: the count follows the full ring, the ends stay on the mirror plane."""
        surface = C().Surface(*to_arrays(cylinder()))

        def clip(points, closed):
            pts = [Vector(p) for p in points]
            k = next(i for i, p in enumerate(pts) if p.x < 0 <= pts[(i + 1) % len(pts)].x)
            pts = [p for p in pts[k + 1:] + pts[:k + 1] if p.x >= 0]
            pts[0].x = pts[-1].x = 0
            return pts, False

        def ends(p): return Vector((0, p.y, p.z))
        strip = self.strip(surface, [(0, 0, -1.5), (0, 0, 1.5)], clip=clip, ends=ends, offset=0.1)
        self.assertTrue(strip.valid)
        self.assertEqual({len(r.points) for r in strip.rings}, {9})
        for r in strip.rings: self.assertEqual((r.points[0][0], r.points[-1][0]), (0, 0))

    def test_adaptive(self):
        curve = G().evaluate(inner(ARM))
        plain, dense = G().stations(curve, 0.3), G().stations(curve, 0.3, adaptive=1.0)
        self.assertGreater(len(dense), len(plain))

    def test_unequal_rings(self):
        surface = C().Surface(*to_arrays(cylinder()))
        strip = self.strip(surface, [(0, 0, -1), (0, 0, 1)])
        strip.rings[1].points = strip.rings[1].points[:-1]
        with self.assertRaises(ValueError): S().quads(strip.rings, False)


if __name__ == '__main__':
    unittest.main()
