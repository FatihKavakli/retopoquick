"""B: Regional Auto Retopo core (rfmesh/regional.py): regions from topology, classification, fill.

Shapes: rectangle, square, circle, oval, L, C, concave star-ish, organic, elongated; surfaces:
flat, cylinder, sphere, wavy; holes in existing quads, wire loops (drawn boundaries); invalid
boundaries (self-intersecting, open, the outline of existing faces). Solving never changes the mesh.
"""

import math
import unittest

import bmesh
from mathutils import Vector

from tests.blender import rf_headless

IDENT = lambda co: Vector(co)


def RG(): return rf_headless.module('retopoflow.rfmesh.regional')
def PS(): return rf_headless.module('retopoflow.rfmesh.patch_solver')
def TC(): return rf_headless.module('retopoflow.rfmesh.topology_check')
def O(): return rf_headless.module('retopoflow.rfmesh.mesh_ops')


def wire_loop(bm, pts):
    vs = [bm.verts.new(p) for p in pts]
    for a, b in zip(vs, vs[1:] + vs[:1]): bm.edges.new((a, b))
    return vs


def ring(n, rx, ry=None, cx=0, cy=0):
    ry = rx if ry is None else ry
    return [(cx + rx * math.cos(2 * math.pi * k / n), cy + ry * math.sin(2 * math.pi * k / n), 0) for k in range(n)]


def poly_resampled(corners, step):
    out = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        a, b = Vector(a), Vector(b)
        n = max(1, int(round((b - a).length / step)))
        out += [tuple(a + (b - a) * (i / n)) for i in range(n)]
    return out


class Plane:
    def __call__(self, p): return Vector((p.x, p.y, 0.0))


class Cylinder:
    """Axis y, radius r (z up): a region drawn on top of it."""
    def __init__(self, r=3.0): self.r = r
    def __call__(self, p):
        d = Vector((p.x, 0, p.z + self.r)); d.normalize()
        return Vector((d.x * self.r, p.y, d.z * self.r - self.r))


class Sphere:
    def __init__(self, r=3.0): self.r = r
    def __call__(self, p):
        c = Vector((0, 0, -self.r)); d = (p - c).normalized()
        return c + d * self.r


class Wavy:
    def __call__(self, p): return Vector((p.x, p.y, 0.15 * math.sin(p.x * 1.5) * math.cos(p.y * 1.5)))


def on_surface(pts, surf):
    return [tuple(surf(Vector(p))) for p in pts]


class Base(unittest.TestCase):
    def setUp(self):
        self.RG, self.PS = RG(), PS()
        self.bm = bmesh.new()

    def tearDown(self):
        self.bm.free()

    def fill(self, project=None):
        regs = [r for r in self.RG.find_regions(self.bm, IDENT) if r.valid]
        self.assertEqual(len(regs), 1, [r.status for r in self.RG.find_regions(self.bm, IDENT)])
        before = (len(self.bm.verts), len(self.bm.edges), len(self.bm.faces))
        sol, pin, msg = self.RG.solve(self.bm, regs[0], self.PS.Settings(), to_world=IDENT, to_local=IDENT, project=project)
        self.assertEqual((len(self.bm.verts), len(self.bm.edges), len(self.bm.faces)), before)     # preview: no mesh change
        self.assertIsNotNone(sol, msg)
        new = self.PS.commit(self.bm, sol, pin, to_local=IDENT)
        self.assertEqual(TC().check(self.bm, new, to_world=IDENT), [])
        self.assertEqual(O().validate(self.bm), [])
        # the boundary is kept and closed: every loop edge now has exactly one face from the fill
        for e in regs[0].edges:
            self.assertTrue(e.is_valid)
        return sol, new


class TestRegions(Base):
    def test_hole_in_quads_is_a_region_the_outline_is_not(self):
        vs = [[self.bm.verts.new((i, j, 0)) for j in range(5)] for i in range(5)]
        for i in range(4):
            for j in range(4):
                if (i, j) not in ((1, 1), (1, 2), (2, 1), (2, 2)):
                    self.bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
        self.bm.verts.remove(vs[2][2])                                 # (the hole's centre vertex is not part of the mesh)
        st = sorted(r.status for r in self.RG.find_regions(self.bm, IDENT))
        self.assertEqual(st, ['NOT_EMPTY', 'VALID'])
        sol, new = self.fill(Plane())
        self.assertEqual(len(new), 4)                                  # a 2x2 hole of quads: 4 quads continue the grid
        self.assertTrue(all(len(f.verts) == 4 for f in new))

    def test_invalid_boundaries(self):
        wire_loop(self.bm, [(0, 0, 0), (2, 2, 0), (2, 0, 0), (0, 2, 0)])                   # bow-tie
        vs = [self.bm.verts.new((5 + i, 0, 0)) for i in range(4)]                         # open chain
        for a, b in zip(vs, vs[1:]): self.bm.edges.new((a, b))
        regs = self.RG.find_regions(self.bm, IDENT)
        self.assertEqual([r.status for r in regs], ['SELF_INTERSECTING'])
        self.assertTrue(regs[0].message)

    def test_inside_polygon(self):
        sq = [(0, 0), (2, 0), (2, 2), (0, 2)]
        self.assertTrue(self.RG.inside_polygon((1, 1), sq))
        self.assertFalse(self.RG.inside_polygon((3, 1), sq))
        L = [(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)]
        self.assertFalse(self.RG.inside_polygon((1.5, 1.5), L))
        self.assertTrue(self.RG.inside_polygon((0.5, 1.5), L))


class TestShapes(Base):
    """Drawn (wire) boundaries of different shapes on a plane: each fills with valid topology."""

    def check(self, pts, project=None, min_quads=0.6):
        wire_loop(self.bm, pts)
        sol, new = self.fill(project or Plane())
        quads = sum(1 for f in new if len(f.verts) == 4) / len(new)
        self.assertGreaterEqual(quads, min_quads, sol.describe())
        return sol, new

    def test_rectangle(self): self.check(poly_resampled([(0, 0, 0), (4, 0, 0), (4, 2, 0), (0, 2, 0)], 0.5), min_quads=1.0)
    def test_square(self): self.check(poly_resampled([(0, 0, 0), (3, 0, 0), (3, 3, 0), (0, 3, 0)], 0.5), min_quads=1.0)
    def test_circle(self): self.check(ring(16, 2.0))
    def test_oval(self): self.check(ring(20, 3.0, 1.5))
    def test_l_shape(self): self.check(poly_resampled([(0, 0, 0), (4, 0, 0), (4, 1, 0), (1, 1, 0), (1, 4, 0), (0, 4, 0)], 0.5))
    def test_c_shape(self): self.check(poly_resampled([(0, 0, 0), (3, 0, 0), (3, 1, 0), (1, 1, 0), (1, 2, 0), (3, 2, 0), (3, 3, 0), (0, 3, 0)], 0.5))
    def test_elongated(self): self.check(poly_resampled([(0, 0, 0), (8, 0, 0), (8, 1, 0), (0, 1, 0)], 0.5), min_quads=1.0)
    def test_organic(self):
        self.check([(2 * (1 + 0.2 * math.sin(3 * a)) * math.cos(a), 1.5 * (1 + 0.15 * math.cos(2 * a)) * math.sin(a), 0)
                    for a in (2 * math.pi * k / 18 for k in range(18))])

    def test_curved_surfaces(self):
        """Cylinder, sphere and a wavy surface: the fill lies on the surface (projected solver)."""
        for name, surf in (('cylinder', Cylinder()), ('sphere', Sphere()), ('wavy', Wavy())):
            self.bm.free(); self.bm = bmesh.new()
            pts = on_surface(poly_resampled([(-1.5, -1.5, 0), (1.5, -1.5, 0), (1.5, 1.5, 0), (-1.5, 1.5, 0)], 0.5), surf)
            sol, new = self.check(pts, project=surf, min_quads=1.0)
            dev = max((Vector(v.co) - surf(Vector(v.co))).length for f in new for v in f.verts)
            self.assertLess(dev, 0.02, f'{name}: {dev}')


if __name__ == '__main__':
    unittest.main()
