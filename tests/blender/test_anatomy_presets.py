"""B: topology presets of the Anatomy tool (geometry/anatomy_preset.py, core/anatomy_presets.py) on synthetic sources."""

import json
import math
import os
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

import bmesh
import numpy as np
from mathutils import Matrix, Vector

from tests.blender import rf_headless
from tests.blender.test_anatomy import frame_of, limb
from tests.blender.test_guide_contour import merged


def G(): return rf_headless.module('geometry.anatomy_preset')
def J(): return rf_headless.module('geometry.anatomy_join')
def E(): return rf_headless.module('geometry.anatomy_elbow')
def C(): return rf_headless.module('core.anatomy_presets')


def sleeve(rows=6, n=12, *, bend=0.0, radius=0.5, half=1.0):
    """A modelled tube of quads along z, bent about y with its outer side +x; vertex r * n + k."""
    V, a = [], math.radians(bend) / 2
    for r in range(rows + 1):
        s = 1 - 2 * r / rows
        c = Vector((-math.sin(a) * abs(s), 0, math.cos(a) * s)) * half
        turn = Matrix.Rotation(-a * s, 3, 'Y')
        V += [tuple(c + turn @ Vector((math.cos(t), math.sin(t), 0)) * radius) for t in (2 * math.pi * k / n for k in range(n))]
    return V, [(r * n + k, r * n + (k + 1) % n, (r + 1) * n + (k + 1) % n, (r + 1) * n + k) for r in range(rows) for k in range(n)]


def ring(loops=3, n=12, *, inner=0.2, outer=0.5):
    """A flat eye ring in the xz plane that looks to -y; vertex r * n + k, the hole first."""
    V = [(math.cos(t) * r, 0, math.sin(t) * r) for r in np.linspace(inner, outer, loops + 1) for t in (2 * math.pi * k / n for k in range(n))]
    return V, [(r * n + k, (r + 1) * n + k, (r + 1) * n + (k + 1) % n, r * n + (k + 1) % n) for r in range(loops) for k in range(n)]


def grid(n=4):
    """A flat grid that looks to +z; vertex y * (n + 1) + x."""
    m = n + 1
    return [(x / n, y / n, 0) for y in range(m) for x in range(m)], [(y * m + x, y * m + x + 1, (y + 1) * m + x + 1, (y + 1) * m + x) for y in range(n) for x in range(n)]


def ball(radius=2.0, cuts=5):
    """A sphere as a source."""
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=cuts, radius=radius)
    V, T = np.array([v.co[:] for v in bm.verts]), np.array([[v.index for v in f.verts] for f in bm.faces])
    bm.free()
    return merged((V, T))


class TestShape(unittest.TestCase):
    def refused(self, text, *args):
        with self.assertRaisesRegex(G().PresetError, text): G().Shape(*args)

    def test_tube_or_patch(self):
        for bend in (0, 90):
            s = G().Shape(*sleeve(bend=bend))
            self.assertTrue(s.tube)
            self.assertAlmostEqual(s.size, 1.0, delta=0.12)
            self.assertAlmostEqual(s.ways[0], s.ways[1], delta=0.1)
            self.assertAlmostEqual(s.coords[:, 2].min(), -1, delta=0.01)
        self.assertLess(np.abs(s.coords[::12, 1]).max(), 0.05, 'the outer side of a bent tube is angle zero')
        for shape in (ring(), grid()): self.assertFalse(G().Shape(*shape).tube)

    def test_refusals(self):
        V, F = grid(2)
        self.refused('no faces', V, [])
        self.refused('connected', V + [(x + 5, y, z) for x, y, z in V], F + [tuple(i + 9 for i in f) for f in F])
        self.refused('more than two', V + [(0.5, 0.5, 1), (0.5, 0, 1)], F + [(1, 4, 9, 10)])
        self.refused('quads and tri', V, [(0, 1, 2, 5, 4, 3), *F[2:]])
        self.refused('not a number', [(math.nan, 0, 0), *V[1:]], F)
        self.refused('missing', V, F[:3])
        V, F = grid(4)
        self.refused('meet in one', V, [f for i, f in enumerate(F) if i not in (5, 10)])
        bm = bmesh.new(); bmesh.ops.create_cube(bm)
        self.refused('closed', [v.co[:] for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces])
        bm.free()

    def test_winding_is_mended(self):
        V, F = sleeve()
        s = G().Shape(V, [f[::-1] if i % 3 else f for i, f in enumerate(F)])
        for f in s.faces:
            a, b, c = (Vector(V[i]) for i in f[:3])
            middle = sum((Vector(V[i]) for i in f), Vector()) / 4
            self.assertGreater((b - a).cross(c - a).dot(Vector((middle.x, middle.y, 0))), 0)

    def test_data_there_and_back(self):
        s = G().mark_loops(G().mark_points(G().Shape(*sleeve()), [0, 40]), [12, 24, 36], 'Knee')
        t = G().read(json.loads(json.dumps(s.data())))
        self.assertEqual((t.points, t.loops, t.faces), (s.points, s.loops, s.faces))
        for change in ({'version': 9}, {'verts': None}, {'faces': [[0, 1, 9999]]}, {'faces': [['a', 1, 2]]}, {'points': [-1]}, {'points': [1.5]},
                       {'loops': [{'name': 'x', 'path': [0, 99]}]}, {'loops': 3}, {'verts': [[0, 0]]}, {'verts': [[10 ** 400, 0, 0]] * 84}):
            with self.subTest(change), self.assertRaises(G().PresetError): G().read({**s.data(), **change})

    def test_loop_counts(self):
        s = G().mark_loops(G().Shape(*sleeve(6, 12)), [12, 24, 36], 'Height')
        s = G().mark_loops(s, [0, 1, 2], 'Around')
        self.assertEqual(s.counts, (2, 2))
        for h, a in ((2, 2), (1, 1), (5, 2), (2, 6), (4, 3), (64, 1)):
            with self.subTest(h=h, a=a):
                m = s.at((h, a))
                self.assertEqual(len(m.faces), (4 + h) * (10 + a))
                self.assertEqual([len(r) for r in m.rings], [10 + a] * 2)
                self.assertEqual(len(m.coords), (5 + h) * (10 + a))
        np.testing.assert_allclose(s.at((2, 2)).coords, s.coords)
        g = G().mark_loops(G().Shape(*grid(4)), [6, 7, 8], '')
        self.assertEqual(len(g.at((5,)).faces), 28)

    def test_loop_refusals(self):
        s = G().mark_loops(G().Shape(*sleeve()), [12, 24, 36], '')
        for path in ([24, 36], [24, 36, 48], [0], [0, 2], [0, 13]):
            with self.subTest(path), self.assertRaises(G().PresetError): G().mark_loops(s, path, '')
        V, F = grid(2)
        with self.assertRaisesRegex(G().PresetError, 'pole or a triangle'): G().mark_loops(G().Shape(V, [*F[:3], (4, 5, 8), (4, 8, 7)]), [1, 2], '')

    def test_a_loop_keeps_three_edges(self):
        s = G().Shape(*sleeve())
        self.assertEqual(len(G().mark_loops(s, list(range(11)), '').at((1,)).rings[0]), 3)
        with self.assertRaisesRegex(G().PresetError, 'leave two edges'): G().mark_loops(s, list(range(12)), '')
        with self.assertRaisesRegex(G().PresetError, 'leave two edges'): G().mark_loops(G().mark_loops(s, list(range(7)), ''), [*range(6, 12), 0], '')
        with self.assertRaisesRegex(G().PresetError, 'leave two edges'): G().mark_loops(G().Shape(*ring()), list(range(12)), '')

    def test_marks_survive_an_update(self):
        V, F = sleeve()
        s = G().mark_loops(G().mark_points(G().Shape(V, F), [3, 40]), [12, 24, 36], 'Height')
        t = G().make([(x * 1.02, y, z) for x, y, z in V], F, like=s)
        self.assertEqual((t.points, t.loops), (s.points, s.loops))
        self.assertEqual(s.find([V[7]]), [7])
        with self.assertRaisesRegex(G().PresetError, 'Update'): s.find([(9, 9, 9)])

    def test_marks_survive_a_move(self):
        V, F = ring(4, 12)
        s = G().mark_loops(G().mark_points(G().Shape(V, F), [3, 9, 38, 46]), [12, 24, 36], '')
        away = lambda P: [(x * 2 + 0.3, y, z * 2) for x, y, z in P]
        t = G().make(away(V), F, like=s)
        self.assertEqual((t.points, t.loops), (s.points, s.loops))
        ids = list(dict.fromkeys(i for f in s.faces for i in f))
        t = G().make(away([V[i] for i in ids]), [tuple(ids.index(i) for i in f) for f in s.faces], like=s)
        self.assertEqual([ids[i] for i in t.points], list(s.points), 'the mesh was made again by Edit')
        self.assertEqual([ids[i] for i in t.loops[0].path], list(s.loops[0].path))

    def test_chain(self):
        self.assertIn(G().chain([(3, 1), (5, 3), (1, 0)]), ([0, 1, 3, 5], [5, 3, 1, 0]))
        for edges in ([], [(0, 1), (2, 3)], [(0, 1), (1, 2), (2, 0)], [(0, 1), (1, 2), (1, 3)], [(0, 1), (2, 3), (3, 4), (4, 2)]):
            with self.assertRaises(G().PresetError): G().chain(edges)


class TestPlaced(unittest.TestCase):
    def assertClean(self, out, surface, tol=2e-3):
        self.assertTrue(out.valid, out.problems)
        B = out.build
        sides = [e for f in B.faces for e in zip(f, f[1:] + f[:1])]
        self.assertEqual(len(sides), len(set(sides)), 'the faces have one winding')
        for i in range(len(B.items)):
            if B.is_new(i): self.assertLess(surface.nearest(B.pos(i))[3], tol)

    def on_limb(self, shape, bend, **kw):
        V, T, upper, lower = limb(bend)
        return merged((V, T)), G().guess_tube('x', shape, frame_of(upper, lower), **kw)

    def test_tube_follows_the_bend(self):
        for own in (0, 60):
            shape = G().Shape(*sleeve(8, 16, bend=own))
            for bend in (0, 45, 90):
                with self.subTest(own=own, bend=bend):
                    surface, e = self.on_limb(shape, bend)
                    out = G().build(e, shape, surface)
                    self.assertClean(out, surface)
                    self.assertEqual(len(out.build.faces), 128)

    def test_same_limb_same_place(self):
        V, F = sleeve(8, 16)
        shape = G().Shape(V, F)
        surface, e = self.on_limb(shape, 0)
        out = G().build(replace(e, smooth=0), shape, surface)
        P = np.array([out.build.pos(i) for i in range(len(V))])
        gap = np.linalg.norm(P[:, None] - np.array(V)[None], axis=2).min(axis=1)
        self.assertLess(gap.max(), 0.04)

    def test_pulled_point(self):
        for shape, make in ((sleeve(8, 16), 'tube'), (ring(4, 16), 'patch')):
            with self.subTest(make):
                shape = G().mark_points(G().Shape(*shape), [36, 44])
                surface, e = self.on_limb(shape, 0) if make == 'tube' else (ball(), G().guess_patch('x', shape, (0, -2, 0), (0, -1, 0), (0, 0, 1)))
                e = replace(e, smooth=0)
                rest = G().build(e, shape, surface)
                goal = surface.nearest(rest.spots[0][1] + Vector((0.01, 0.0, 0.08)))[0]
                pulled = G().build(G().drag(e, 'point0', goal, shape, rest.spots), shape, surface)
                self.assertClean(pulled, surface)
                self.assertLess((pulled.build.pos(36) - goal).length, 5e-3)
                self.assertLess((pulled.build.pos(44) - rest.build.pos(44)).length, 5e-3)
                move = [(pulled.build.pos(i) - rest.build.pos(i)).length for i in range(len(rest.build.items))]
                self.assertLess(min(move), 1e-3)

    def test_patch(self):
        surface = ball()
        shape = G().Shape(*ring())
        for normal in ((0, -1, 0), (1, 1, 0.3), (0, 0, 1)):
            n = Vector(normal).normalized()
            e = G().guess_patch('x', shape, n * 2, n, (0, 0, 1) if normal[2] < 1 else (0, 1, 0))
            out = G().build(e, shape, surface)
            self.assertClean(out, surface)
            self.assertEqual(len(out.build.faces), 36)
            f = out.build.faces[0]
            a, b, c = (out.build.pos(i) for i in f[:3])
            self.assertGreater((b - a).cross(c - a).dot(n), 0)
        big = G().drag(e, 'upper', Vector(e.center) + (Vector(e.upper) - Vector(e.center)) * 1.5, shape)
        self.assertAlmostEqual((Vector(big.upper) - Vector(big.lower)).length, 1.5, delta=1e-4)
        slid = G().drag(e, 'center', Vector((0, -2, 0)), shape, normal=Vector((0, -1, 0)))
        self.assertClean(G().build(slid, shape, surface), surface)
        self.assertNotIn('hinge', [h.id for h in G().handles(e, shape)])

    def test_new_points_can_be_pulled(self):
        shape, surface = G().Shape(*ring()), ball()
        e = G().guess_patch('x', shape, (0, -2, 0), (0, -1, 0), (0, 0, 1))
        shape = G().mark_points(shape, [36, 42])
        spots = G().build(e, shape, surface).spots
        pulled = G().drag(e, 'point1', spots[1][0] + Vector((0.1, 0, 0)), shape, spots)
        np.testing.assert_allclose(pulled.pulls, ((0, 0, 0), (0.1, 0, 0)), atol=1e-6)

    def test_pulls_turn_with_the_shape(self):
        shape = G().mark_points(G().Shape(*ring()), [36])
        e = replace(G().guess_patch('x', shape, (0, -2, 0), (0, -1, 0), (0, 0, 1)), pulls=((0.1, 0.0, 0.0),))
        def same(e, pull): np.testing.assert_allclose(e.pulls[0], pull, atol=1e-6)
        same(G().drag(e, 'center', Vector((2, 0, 0)), shape, normal=Vector((1, 0, 0))), (0, 0.1, 0))
        half = (Vector(e.upper) - Vector(e.lower)).length / 2
        same(G().drag(e, 'upper', Vector(e.center) + Vector((2 * half, 0, 0)), shape), (0, 0, -0.2))
        same(G().flipped(e), (-0.1, 0, 0))
        tube = G().mark_points(G().Shape(*sleeve()), [36])
        _, e = self.on_limb(tube, 0)
        out, axis = Vector(e.outer), (Vector(e.lower) - Vector(e.upper)).normalized()
        turned = G().drag(replace(e, pulls=(tuple(out * 0.1),)), 'hinge', math.pi / 2, tube)
        same(turned, Vector(turned.outer) * 0.1)
        self.assertAlmostEqual(axis.cross(out).dot(Vector(turned.outer)), 1, delta=1e-6)

    def test_text_and_space(self):
        shape = G().mark_points(G().Shape(*ring()), [0])
        e = replace(G().guess_patch('Göz', shape, (0, -2, 0), (0, -1, 0), (0, 0, 1)), pulls=((0.1, 0.0, 0.0),))
        self.assertEqual(G().loads(E().dumps(e)), e)
        m = Matrix.Scale(2, 4)
        self.assertAlmostEqual(G().moved(e, m, 2).pulls[0][0], 0.2, delta=1e-6)
        for text in ('{"preset": "x"}', '[]', '3', E().dumps(e).replace('0.1', '"a"'), E().dumps(e).replace('0.1', '1' + '0' * 400)):
            with self.assertRaises(ValueError): G().loads(text)


class TestPresetJoin(unittest.TestCase):
    def setUp(self): self.bm = bmesh.new()

    def tearDown(self): self.bm.free()

    def loop(self, surface, place, count):
        """An open strip of quads whose inner loop is at place(angle, 0)."""
        rows = [[self.bm.verts.new(surface.nearest(Vector(place(2 * math.pi * k / count, r)))[0]) for k in range(count)] for r in (0, 1)]
        for k in range(count): self.bm.faces.new((rows[0][k], rows[0][(k + 1) % count], rows[1][(k + 1) % count], rows[1][k]))
        self.bm.normal_update()
        return rows[0]

    def assertMet(self, out, loop):
        self.assertTrue(out.valid, out.problems)
        B = out.build
        used = {id(B.items[i]) for f in B.faces for i in f if not B.is_new(i)}
        self.assertEqual(used, {id(v) for v in loop})
        self.assertTrue(all(len(f) == 4 for f in B.faces))
        sides = [e for f in B.faces for e in zip(f, f[1:] + f[:1])]
        self.assertEqual(len(sides), len(set(sides)))

    def test_patch_in_a_loop(self):
        surface = ball()
        shape = G().Shape(*ring())
        for count, radius in ((12, 0.8), (16, 0.8), (20, 0.9), (12, 0.52)):
            with self.subTest(count=count, radius=radius):
                self.tearDown(); self.setUp()
                loop = self.loop(surface, lambda t, r: ((radius + 0.2 * r) * math.cos(t), -2, (radius + 0.2 * r) * math.sin(t)), count)
                e = G().guess_patch('x', shape, (0, -2, 0), (0, -1, 0), (0, 0, 1))
                found = J().borders(self.bm, Vector)
                self.assertMet(G().build(G().fit_patch(e, shape, found), shape, surface, borders=found, to_world=Vector), loop)

    def test_patch_shrinks_to_fit(self):
        surface = ball()
        shape = G().Shape(*ring(outer=1.0))
        loop = self.loop(surface, lambda t, r: ((0.6 + 0.2 * r) * math.cos(t), -2, (0.6 + 0.2 * r) * math.sin(t)), 16)
        e = G().guess_patch('x', shape, (0, -2, 0), (0, -1, 0), (0, 0, 1))
        found = J().borders(self.bm, Vector)
        fit = G().fit_patch(e, shape, found)
        self.assertLess((Vector(fit.upper) - Vector(fit.lower)).length, 1.3)
        self.assertMet(G().build(fit, shape, surface, borders=found, to_world=Vector), loop)

    def test_tube_between_loops(self):
        V, T, upper, lower = limb(0)
        surface = merged((V, T))
        shape = G().Shape(*sleeve(6, 12))
        for count, z in ((12, 1.5), (16, 1.5), (12, 1.02), (16, 1.02), (16, 1.0), (14, 0.9), (20, 0.9)):
            with self.subTest(count=count, z=z):
                self.tearDown(); self.setUp()
                loops = [self.loop(surface, lambda t, r: (math.cos(t), math.sin(t), side * (z + 0.3 * r)), count) for side in (1, -1)]
                found, frame = J().borders(self.bm, Vector), frame_of(upper, lower)
                out = G().build(E().fit(G().guess_tube('x', shape, frame), frame.size, found), shape, surface, borders=found, to_world=Vector)
                self.assertMet(out, loops[0] + loops[1])

    def test_odd(self):
        surface = ball()
        shape = G().Shape(*ring())
        self.loop(surface, lambda t, r: ((0.8 + 0.2 * r) * math.cos(t), -2, (0.8 + 0.2 * r) * math.sin(t)), 15)
        e = G().guess_patch('x', shape, (0, -2, 0), (0, -1, 0), (0, 0, 1))
        self.assertFalse(G().build(e, shape, surface, borders=J().borders(self.bm, Vector), to_world=Vector).valid)
        self.assertTrue(G().build(replace(e, triangle=True), shape, surface, borders=J().borders(self.bm, Vector), to_world=Vector).valid)


class TestFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        patch = mock.patch.object(C(), 'folder', lambda: self.dir.name)
        patch.start()
        self.addCleanup(patch.stop)

    def test_files(self):
        shape = G().Shape(*ring())
        self.assertEqual(C().add('Göz: 1/2', shape), 'Göz 12')
        self.assertEqual(C().add('göz 12', shape), 'göz 12 2')
        self.assertEqual(C().add('..', shape), 'Preset')
        self.assertEqual(C().add('con', shape), 'con_')
        self.assertEqual(C().rename('Preset', 'Göz 12'), 'Göz 12 3')
        self.assertEqual(C().rename('con_', '../x'), 'x')
        self.assertEqual(len(C().usable()), 4)
        C().save('x', G().mark_points(shape, [1]))
        self.assertEqual(C().get('x').points, (1,))
        C().remove('x')
        self.assertIsNone(C().get('x'))
        self.assertEqual(sorted(os.listdir(self.dir.name)), sorted(f'{n}.json' for n in C().names()))

    def test_broken_files(self):
        for name, text in (('a', '{'), ('b', '[]'), ('c', '{"version": 1}'), ('d', '[' * 100000)):
            with open(os.path.join(self.dir.name, f'{name}.json'), 'w') as f: f.write(text)
        self.assertEqual(C().usable(), [])
        self.assertTrue(all(C().problem(n) for n in 'abcd'))

    def test_names_stay_in_the_folder(self):
        for name in ('../x', '..\\x', '\\\\host\\share\\x', '/x', 'C:x', 'a\0b'):
            with self.subTest(name), mock.patch('os.stat', side_effect=AssertionError('the file was looked at')):
                self.assertIsNone(C().get(name))

    def test_renamed(self):
        shape = G().Shape(*ring())
        for name in ('A', 'B'): C().add(name, shape)
        C().rename('A', 'C'); C().rename('C', 'D')
        self.assertEqual([C().current(n) for n in ('A', 'C', 'D', 'B', 'none')], ['D', 'D', 'D', 'B', 'none'])
        C().add('A', shape)
        self.assertEqual(C().current('A'), 'A')
        self.assertEqual(C().rename('D', 'A'), 'A 2')
        C().rename('B', 'b')
        self.assertIsNotNone(C().get('b'))


class TestFolder(unittest.TestCase):
    def test_no_folder(self):
        with mock.patch.object(C().bpy.utils, 'user_resource', lambda *a, **kw: ''):
            self.assertEqual(C().names(), [])
            with self.assertRaises(OSError): C().add('x', G().Shape(*ring()))
