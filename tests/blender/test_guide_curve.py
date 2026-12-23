"""B: guide curve of the Contour tool (geometry/guide_curve.py): data, curve, frames, stations."""

import json
import math
import unittest

from mathutils import Vector

from tests.blender import rf_headless


def G():
    return rf_headless.module('geometry.guide_curve')


S_CURVE = [(0, 0, 0), (1, 0, 1), (0, 0.5, 2), (-1, 0, 3), (0, 0, 4), (1, 1, 5)]


class TestGuideCurve(unittest.TestCase):
    def test_passes_through_the_points(self):
        for kind in ('SMOOTH', 'LINEAR'):
            curve = G().evaluate(S_CURVE, interpolation=kind)
            for p, sm in zip(S_CURVE, curve.samples):
                self.assertLess((sm[0].co - Vector(p)).length, 1e-5)
            self.assertLess((curve.samples[-1][-1].co - Vector(S_CURVE[-1])).length, 1e-5)

    def test_a_moved_point_changes_at_most_four_spans(self):
        pts = [(math.sin(i), math.cos(i * 0.7), i) for i in range(10)]
        a = G().evaluate(pts)
        pts[5] = (3, 3, 5)
        b = G().evaluate(pts)
        changed = [i for i, (x, y) in enumerate(zip(a.spans, b.spans))
                   if any((Vector(p) - Vector(q)).length > 1e-9 for p, q in zip(x, y))]
        self.assertEqual(changed, [3, 4, 5, 6])

    def test_repeated_points(self):
        curve = G().evaluate([(0, 0, 0), (0, 0, 0), (0, 0, 1), (0, 0, 1)])
        self.assertEqual((len(curve.spans), curve.starts), (1, [0, 2]))
        self.assertEqual(G().stations(G().evaluate([(1, 1, 1)] * 3), 0.1), [])
        self.assertEqual(G().stations(G().evaluate([]), 0.1), [])

    def test_a_ring_lies_on_every_control_point(self):
        for closed in (False, True):
            sts = G().stations(G().evaluate(S_CURVE, closed=closed), 0.3)
            for p in S_CURVE:
                self.assertLess(min((st.origin - Vector(p)).length for st in sts), 1e-5)

    def test_frames_are_orthonormal_and_never_flip(self):
        for pts in ([(0, 0, 0), (0, 0, 1), (0, 0, 5)], S_CURVE):
            sts = G().stations(G().evaluate(pts), 0.1)
            for a, b in zip(sts, sts[1:]):
                self.assertAlmostEqual(a.u.length, 1, places=5)
                self.assertAlmostEqual(a.u.dot(a.tangent), 0, places=5)
                self.assertGreater(a.u.dot(b.u), 0.8)

    def test_straight_curve_does_not_twist(self):
        sts = G().stations(G().evaluate([(0, 0, 0), (1, 1, 1), (3, 3, 3)]), 0.2)
        self.assertTrue(all(st.u.dot(sts[0].u) > 0.99999 for st in sts))

    def test_closed_frame_closes(self):
        pts = [(math.cos(a), math.sin(a), 0.6 * math.sin(2 * a + 0.4)) for a in (2 * math.pi * k / 8 for k in range(8))]
        sts = G().stations(G().evaluate(pts, closed=True), 0.05)
        steps = [a.tangent.rotation_difference(b.tangent) @ a.u for a, b in zip(sts, sts[1:] + sts[:1])]
        angles = [s.angle(b.u, 0) for s, b in zip(steps, sts[1:] + sts[:1])]
        self.assertLess(max(angles), 0.1)
        self.assertLess(angles[-1], 2 * sorted(angles)[len(angles) // 2] + 0.02)

    def test_spacing_for(self):
        for closed in (False, True):
            for adaptive in (0.0, 1.0):
                curve = G().evaluate(S_CURVE, closed=closed)
                for rings in (12, 40):
                    n = len(G().stations(curve, G().spacing_for(curve, rings, adaptive), adaptive=adaptive))
                    self.assertLessEqual(abs(n - rings), 5)
        line = G().evaluate([(0, 0, 0), (0, 0, 1)])
        for rings in (2, 7, 33):
            self.assertEqual(len(G().stations(line, G().spacing_for(line, rings))), rings)

    def test_every_step_changes_the_ring_count(self):
        '''Even spans skip numbers: a step of one still has to get past them, up and down.'''
        for points in ([(0, 0, 0), (0, 0, 1), (0, 0, 2)], [(0, 0, i) for i in range(5)], S_CURVE):
            for closed in (False, True):
                for adaptive in (0.0, 1.0):
                    curve = G().evaluate(points, closed=closed)
                    count = lambda s: len(G().stations(curve, s, adaptive=adaptive))
                    n = count(G().spacing_for(curve, 1, adaptive))
                    seen = [n]
                    for _ in range(8):
                        n = count(G().spacing_for(curve, n + 1, adaptive, n))
                        self.assertGreater(n, seen[-1])
                        seen.append(n)
                    for _ in range(8):
                        m = count(G().spacing_for(curve, n - 1, adaptive, n))
                        self.assertLess(m, n)
                        n = m

    def test_adaptive_is_denser_in_the_bend(self):
        curve = G().evaluate([(0, 0, 0), (0, 0, 3), (0.4, 0, 3.6), (1, 0, 4), (4, 0, 4)])
        plain, dense = (G().stations(curve, 0.25, adaptive=a) for a in (0.0, 1.0))
        bend = lambda sts: sum(1 for st in sts if st.span in (1, 2))
        self.assertGreater(bend(dense), bend(plain))
        self.assertGreater(bend(dense) / len(dense), bend(plain) / len(plain))

    def test_ring_count_is_limited(self):
        curve = G().evaluate(S_CURVE)
        for adaptive in (0.0, 1.0):
            self.assertLessEqual(len(G().stations(curve, 1e-9, adaptive=adaptive)), G().MAX_RINGS + len(S_CURVE))

    def test_linear_corner_uses_the_bisector_and_axis_is_kept(self):
        curve = G().evaluate([(0, 0, 0), (0, 0, 2), (2, 0, 2)], interpolation='LINEAR')
        corner = [st for st in G().stations(curve, 0.5) if (st.origin - Vector((0, 0, 2))).length < 1e-5][0]
        self.assertGreater(corner.tangent.dot(Vector((1, 0, 1)).normalized()), 0.9999)
        for st in G().stations(G().evaluate(list(reversed(S_CURVE))), 0.5, axis=(0, 0, 1)):
            self.assertAlmostEqual(st.tangent.z, -1, places=5)

    def test_relax_tangents(self):
        sts = G().stations(G().evaluate([(0, 0, 0), (0, 0, 2), (2, 0, 2)], interpolation='LINEAR'), 0.5)
        out = G().relax_tangents(sts, [3], False)
        self.assertGreater(out[3].tangent.angle(sts[3].tangent), 0.1)
        self.assertAlmostEqual(out[3].tangent.dot(out[3].u), 0, places=5)
        self.assertEqual(out[1], sts[1])

    def test_crosses_itself(self):
        loop = [(0, 0, 0), (2, 0, 0), (2, 2, 0), (1, 1, 0), (1, -2, 0)]
        self.assertTrue(G().crosses_itself(G().evaluate(loop), 0.2))
        self.assertFalse(G().crosses_itself(G().evaluate(S_CURVE), 0.2))


class TestGuideData(unittest.TestCase):
    def test_round_trip(self):
        g = G().Guide(points=[(0.0, 1.0, 2.0), (3.0, 4.0, 5.0)], closed=True, interpolation='LINEAR', spacing=0.25,
                      count=9, twist=-15, adaptive=0.5, offset=0.01, smoothing=0.3, orientation='Y')
        s = G().GuideSet(revision=7, active=0, guides=[g])
        self.assertEqual(G().loads(s.dumps()), s)

    def test_copy_is_independent(self):
        s = G().GuideSet(1, 0, [G().Guide(points=[(0, 0, 0)])])
        c = s.copy()
        c.guides[0].points.append((1, 1, 1))
        self.assertEqual(len(s.guides[0].points), 1)

    def test_damaged_data_is_rejected(self):
        ok = json.loads(G().GuideSet(1, 0, [G().Guide(points=[(0.0, 0.0, 0.0)])]).dumps())
        def broken(**changes): return json.dumps({**ok, **changes})
        def guide(**changes): return broken(guides=[{**ok['guides'][0], **changes}])
        for text in ('', '{', '[]', 'null', broken(version=2), broken(guides=3), broken(guides=[1]), broken(active='x'),
                     guide(points=[[1, 2]]), guide(points=[[1, 2, 'a']]), guide(points=[[1, 2, float('nan')]]),
                     guide(points=None), guide(interpolation='B'), guide(orientation=[]), guide(closed=1), guide(count='9')):
            with self.assertRaises(G().GuideError, msg=text): G().loads(text)

    def test_out_of_range_values_are_clamped(self):
        text = G().GuideSet(1, 5, [G().Guide(points=[(0.0, 0.0, 0.0)], count=1, smoothing=9.0)]).dumps()
        s = G().loads(text)
        self.assertEqual((s.active, s.guides[0].count, s.guides[0].smoothing), (-1, 3, 1.0))


if __name__ == '__main__':
    unittest.main()
