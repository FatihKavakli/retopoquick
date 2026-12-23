"""B: limb frame (geometry/anatomy.py) and elbow sleeve (geometry/anatomy_elbow.py) on synthetic limbs."""

import math
import unittest
from collections import Counter
from dataclasses import replace

import bmesh
import numpy as np
from mathutils import Matrix, Vector

from tests.blender import rf_headless
from tests.blender.test_guide_contour import merged, tube


def A(): return rf_headless.module('geometry.anatomy')
def E(): return rf_headless.module('geometry.anatomy_elbow')
def P(): return rf_headless.module('geometry.patch_solver')


def limb(bend, *, noise=0.0, scale=(1, 1, 1), cut=False, **kw):
    """(V, T, upper, lower): a limb of radius 0.5 with its joint at the origin, bent about y, outer side +x."""
    a = math.radians(bend) / 2
    upper, lower = Vector((-math.sin(a), 0, math.cos(a))), Vector((-math.sin(a), 0, -math.cos(a)))
    path = [upper * k for k in (4, 3, 2, 1.4, 1, 0.7)] + [lower * k for k in (0.7, 1, 1.4, 2, 3, 4)]
    V, T = tube(path, **kw)
    V = V * np.array(scale)
    if noise: V = V + np.random.default_rng(1).normal(0, noise, V.shape)
    if cut: T = T[V[T].mean(axis=1)[:, 1] < 0.3]
    s = Vector(scale)
    return V, T, (upper * s).normalized(), (lower * s).normalized()


def click(surface, direction):
    """The hit of a click that looks at the joint from `direction`."""
    d = Vector(direction).normalized()
    hit = surface.raycast(d * 10, -d)
    return [(hit[0], hit[1], 1.0)]


def miss(frame, upper, lower):
    """The larger error of the two bones in degrees, either way round."""
    e = lambda a, b: max(frame.upper.angle(a), frame.lower.angle(b))
    return math.degrees(min(e(upper, lower), e(lower, upper)))


def frame_of(upper, lower, size=1.0):
    """The exact frame of a limb()."""
    return A().Frame(Vector((0, 0, 0)), upper, lower, Vector((1, 0, 0)), size, True)


VIEWS = [(1, y, z) for y in (-1.5, -0.5, 0.3, 1.2) for z in (-0.25, 0.2)]


class TestFrame(unittest.TestCase):
    def errors(self, bend, **kw):
        """Errors of the sure frames, and how many were not sure, over all views."""
        V, T, upper, lower = limb(bend, **kw)
        surface = merged((V, T))
        sure, unsure = [], 0
        for view in VIEWS:
            f = A().estimate(surface, click(surface, view))
            if f.sure: sure.append(miss(f, upper, lower))
            else: unsure += 1
        return sure, unsure

    def test_bones(self):
        for bend in (0, 30, 60, 90):
            for kw in ({}, {'noncircular': 0.3}, {'noise': 0.008}, {'scale': (1, 0.8, 1.3)}):
                with self.subTest(bend=bend, **kw):
                    sure, unsure = self.errors(bend, **kw)
                    self.assertLessEqual(unsure, 2)
                    self.assertLess(float(np.median(sure)), 5)
                    self.assertLess(max(sure), 15)

    def test_sharp_bend_is_right_or_unsure(self):
        self.assertLess(max(self.errors(120)[0], default=0), 20)

    def test_outer_side_and_order(self):
        V, T, upper, lower = limb(70)
        surface = merged((V, T))
        for along in ((0, 0, -1), (0, 0, 1)):
            f = A().estimate(surface, click(surface, (0.6, 1, 0)), along=along)
            self.assertGreater((f.lower - f.upper).dot(Vector(along)), 0)
            self.assertLess(math.degrees(f.outer.angle(Vector((1, 0, 0)))), 10)
            self.assertAlmostEqual(f.size, 1.0, delta=0.15)

    def test_faces_around_the_limb(self):
        V, T, upper, lower = limb(45)
        surface = merged((V, T))
        hits = [h for a in range(8) for h in click(surface, (math.cos(a * math.pi / 4), math.sin(a * math.pi / 4), 0))]
        f = A().estimate(surface, hits)
        self.assertFalse(f.sure)
        self.assertLess(miss(f, upper, lower), 15)

    def test_no_limb(self):
        ball = merged(tube([(0, 0, -0.2), (0, 0, 0.2)]))
        f = A().estimate(ball, click(ball, (1, 0, 0)), along=(0, 0, 1))
        self.assertFalse(f.sure)
        plane = merged((np.array([(0, -1, -1), (0, 1, -1), (0, 1, 1), (0, -1, 1)], float), np.array([(0, 1, 2), (0, 2, 3)])))
        for hits in ([], click(plane, (1, 0, 0))):
            with self.assertRaises(A().FrameError): A().estimate(plane, hits)


class TestElbow(unittest.TestCase):
    def assertClean(self, sleeve, surface, tol=1e-3):
        """Valid quads on the surface that pass the shared commit checks."""
        self.assertTrue(sleeve.valid, sleeve.problems)
        B = sleeve.build
        self.assertEqual({len(f) for f in B.faces}, {4})
        self.assertLess(max(surface.nearest(p)[3] for p in B.items), tol)
        bm = bmesh.new()
        try: self.assertEqual(P().validate(bm, B, to_world=Vector, to_local=Vector), [])
        finally: bm.free()

    def poles(self, sleeve, segments):
        """Valence counts of the inner points; the border must be the two end rings and nothing else."""
        edges = Counter(frozenset(x) for f in sleeve.build.faces for x in zip(f, f[1:] + f[:1]))
        self.assertLessEqual(max(edges.values()), 2)
        border = set().union(*(e for e, k in edges.items() if k == 1))
        self.assertEqual(border, set(sleeve.ends[0]) | set(sleeve.ends[1]))
        self.assertEqual([len(set(r)) for r in sleeve.ends], [segments] * 2)
        self.assertEqual(len(border), 2 * segments)
        valence = Counter(i for e in edges for i in e)
        self.assertEqual(set(valence), set(range(len(sleeve.build.items))))
        return Counter(k for i, k in valence.items() if i not in border)

    def test_pattern(self):
        """Every density: quads only, end rings of N, as many 3-poles as 5-poles and none higher."""
        V, T, *bones = limb(40, segments=32, spacing=0.2)
        surface, frame = merged((V, T)), frame_of(*bones)
        for n in (8, 9, 12, 16, 32):
            for rows in range(3, 10):
                for extra in (0, 2, 4):
                    for side in ('OUTER', 'INNER'):
                        if extra >= rows or (side == 'INNER' and n != 12): continue
                        with self.subTest(n=n, rows=rows, extra=extra, side=side):
                            s = E().build(E().guess(frame, segments=n, rows=rows, extra=extra, side=side), surface)
                            self.assertClean(s, surface)
                            v = self.poles(s, n)
                            self.assertEqual((v[3], v[5]), (2 * extra, 2 * extra))
                            self.assertEqual(set(v) - {3, 4, 5}, set())
                            self.assertEqual(len(s.build.faces), n * rows + (extra // 2) * (2 * (n // 2 - 1) + 6))

    def test_bends(self):
        for bend in (0, 30, 60, 90, 120):
            for kw in ({}, {'noncircular': 0.3}, {'scale': (1, 0.8, 1.3)}):
                with self.subTest(bend=bend, **kw):
                    V, T, *bones = limb(bend, **kw)
                    surface = merged((V, T))
                    self.assertClean(E().build(E().guess(frame_of(*bones)), surface), surface)

    def test_extra_loops_are_on_their_side(self):
        V, T, *bones = limb(60)
        surface = merged((V, T))
        front = {side: sum(p.x > 0 for p in E().build(E().guess(frame_of(*bones), side=side), surface).build.items)
                 for side in ('OUTER', 'INNER')}
        self.assertGreater(front['OUTER'], front['INNER'] + 6)

    def test_offset_and_smooth(self):
        V, T, *bones = limb(60)
        surface = merged((V, T))
        e = E().guess(frame_of(*bones))
        plain, smooth = (E().build(replace(e, smooth=k), surface) for k in (0.0, 1.0))
        self.assertClean(smooth, surface)
        for i in plain.ends[0] + plain.ends[1]:
            self.assertLess((plain.build.items[i] - smooth.build.items[i]).length, 1e-5)
        raised = E().build(replace(e, offset=0.05), surface)
        self.assertTrue(raised.valid, raised.problems)
        for a, b in zip(plain.build.items, raised.build.items): self.assertAlmostEqual((a - b).length, 0.05, delta=1e-4)

    def test_from_a_click(self):
        V, T, *_ = limb(75, noncircular=0.2, noise=0.004)
        surface = merged((V, T))
        for view in VIEWS:
            self.assertClean(E().build(E().guess(A().estimate(surface, click(surface, view))), surface), surface)

    def test_a_limb_next_to_it_and_a_layer_around_it(self):
        V, T, *bones = limb(50)
        e = E().guess(frame_of(*bones))
        for other in ((V + np.array((0, 1.1, 0)), T), limb(50, radius=0.6)[:2]):
            alone = merged((V, T))
            self.assertClean(E().build(e, merged((V, T), other)), alone)

    def refused(self, e, surface, text):
        """No valid sleeve, and the reason says `text`."""
        s = E().build(e, surface)
        self.assertFalse(s.valid)
        self.assertIn(text, ' / '.join(p.text for p in s.problems))

    def test_refusals(self):
        V, T, *bones = limb(100)
        surface, e = merged((V, T)), E().guess(frame_of(*bones))
        self.refused(replace(e, zone=0.05), surface, 'Joint Zone is too short')
        self.refused(replace(e, upper=tuple(bones[0] * 9)), surface, 'past the source')
        self.refused(replace(e, center=(9, 9, 9), upper=(9, 9, 11), lower=(9, 9, 7)), surface, 'does not cross')
        self.refused(replace(e, upper=e.lower), surface, 'fold')
        self.refused(replace(e, rows=3, extra=4), surface, 'extra loops need')
        self.refused(replace(e, rows=2), surface, 'at least 3 rows')
        self.refused(replace(e, arc=11), surface, 'free')
        V, T, *bones = limb(50, cut=True)
        self.refused(E().guess(frame_of(*bones)), merged((V, T)), 'closed limb')


class TestWidget(unittest.TestCase):
    """The stored form of an Elbow, and what its handles do."""

    def setUp(self):
        self.e = E().Elbow((-0.4, 0, 1.0), (0, 0, 0), (-0.4, 0, -1.0), (1, 0, 0), 0.8, offset=0.1)

    def near(self, a, b): self.assertLess((Vector(a) - Vector(b)).length, 1e-5)

    def test_text(self):
        self.assertEqual(E().loads(E().dumps(self.e)), self.e)
        for text in ('', '{', '[]', '{"kind": "KNEE"}', E().dumps(self.e).replace('0.8', '"x"'), E().dumps(self.e)[:-9]):
            with self.assertRaises(ValueError, msg=text): E().loads(text)

    def test_moved_and_back(self):
        m = Matrix.Translation((3, 1, 2)) @ Matrix.Rotation(0.7, 4, 'X') @ Matrix.Scale(2, 4)
        there = E().moved(self.e, m, 2)
        self.assertAlmostEqual(there.zone, 1.6)
        self.assertAlmostEqual(there.offset, 0.2)
        self.assertAlmostEqual(Vector(there.outer).length, 1, places=5)
        back = E().moved(there, m.inverted(), 0.5)
        for name in E().POINTS: self.near(getattr(back, name), getattr(self.e, name))

    def test_drag(self):
        e, drag = self.e, E().drag
        self.assertEqual([h.id for h in E().handles(e)], ['center', 'upper', 'lower', 'hinge', 'zone'])
        moved = drag(e, 'center', (0, 1, 0))
        self.near(moved.upper, (-0.4, 1, 1)); self.near(moved.lower, (-0.4, 1, -1))
        self.assertEqual(drag(e, 'center', (0.1, 0, 0), alone=True).upper, e.upper)
        self.near(drag(e, 'hinge', math.pi / 2).outer, (0, -1, 0))     # (about the line from the upper to the lower end)
        self.assertAlmostEqual(drag(e, 'zone', 0.1).zone, 1.0)
        self.assertGreater(drag(e, 'zone', -50).zone, 0)
        self.assertEqual(drag(e, 'upper', e.lower).upper, e.upper)       # (no joint left: refused)
        turned = drag(e, 'upper', (0, 0.4, 1.0))
        self.assertAlmostEqual(Vector(turned.outer).length, 1, places=5)

    def test_a_drag_confirms_the_guess(self):
        guess = replace(self.e, sure=False)
        self.assertTrue(E().drag(guess, 'zone', 0.1).sure)

    def test_flipped(self):
        f = E().flipped(self.e)
        self.assertEqual((f.upper, f.lower, f.outer), (self.e.lower, self.e.upper, self.e.outer))
