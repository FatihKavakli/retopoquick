"""B: mesh cleanup / topology repair core (rfmesh/cleanup.py, M20).

One regression BMesh holds geometry that SHOULD be repaired and geometry that MUST NOT change;
analysis must not modify anything, each repair is independent and re-validated.
"""

import math
import unittest

import bmesh
from mathutils import Matrix, Vector

from tests.blender import rf_headless

IDENT = lambda co: Vector(co)


def CL():
    return rf_headless.module('retopoflow.rfmesh.cleanup')


def O():
    return rf_headless.module('retopoflow.rfmesh.mesh_ops')


def grid(bm, ox, oy, n, holes=(), z=0.0):
    vs = {}
    def V(i, j):
        if (i, j) not in vs: vs[(i, j)] = bm.verts.new((ox + i, oy + j, z))
        return vs[(i, j)]
    for i in range(n):
        for j in range(n):
            if (i, j) not in holes: bm.faces.new((V(i, j), V(i + 1, j), V(i + 1, j + 1), V(i, j + 1)))
    return vs


def quad(bm, pts):
    return bm.faces.new([bm.verts.new(p) for p in pts])


def scene():
    bm = bmesh.new()
    grid(bm, 0, 0, 5, holes={(2, 2)})                                           # valid open boundary + a hole
    # duplicates: two quads side by side, not connected (exact), and a near duplicate pair
    quad(bm, [(10, 0, 0), (11, 0, 0), (11, 1, 0), (10, 1, 0)])
    quad(bm, [(11, 0, 0), (12, 0, 0), (12, 1, 0), (11, 1, 0)])
    quad(bm, [(10, 3, 0), (11, 3, 0), (11, 4, 0), (10, 4, 0)])
    quad(bm, [(11.00001, 3, 0), (12, 3, 0), (12, 4, 0), (11.00001, 4, 0)])
    # valid close vertices (0.01 apart): must NOT be merged at 1e-4
    quad(bm, [(10, 6, 0), (11, 6, 0), (11, 7, 0), (10, 7, 0)])
    quad(bm, [(11.01, 6, 0), (12, 6, 0), (12, 7, 0), (11.01, 7, 0)])
    # zero-length edge (repeated position) and a zero-area face (collinear)
    quad(bm, [(20, 0, 0), (21, 0, 0), (21, 0, 0), (20, 1, 0)])
    quad(bm, [(20, 3, 0), (21, 3, 0), (22, 3, 0), (23, 3, 0)])
    # loose vertex, loose edge
    bm.verts.new((30, 0, 0))
    a, b = bm.verts.new((30, 2, 0)), bm.verts.new((31, 2, 0)); bm.edges.new((a, b))
    # non-manifold edge: three faces on one edge
    p, q = bm.verts.new((40, 0, 0)), bm.verts.new((40, 1, 0))
    for d in ((1, 0, 0), (-1, 0, 0), (0, 0, 1)):
        bm.faces.new((p, q, bm.verts.new(Vector((40, 1, 0)) + Vector(d)), bm.verts.new(Vector((40, 0, 0)) + Vector(d))))
    # non-manifold vertex (bow tie): two quads sharing one vertex
    c = bm.verts.new((50, 0, 0))
    bm.faces.new((c, bm.verts.new((51, 0, 0)), bm.verts.new((51, 1, 0)), bm.verts.new((50, 1, 0))))
    bm.faces.new((c, bm.verts.new((49, 0, 0)), bm.verts.new((49, -1, 0)), bm.verts.new((50, -1, 0))))
    # flipped face inside a small grid
    g = grid(bm, 60, 0, 3)
    bm.faces.ensure_lookup_table()
    flip = next(f for f in bm.faces if all(61 <= v.co.x <= 62 and 1 <= v.co.y <= 2 for v in f.verts))
    bmesh.ops.reverse_faces(bm, faces=[flip])
    # interior face: two cubes sharing a face (the shared face has 3 faces on every edge)
    P = {}
    def CV(x, y, z):
        if (x, y, z) not in P: P[(x, y, z)] = bm.verts.new((70 + x, y, z))
        return P[(x, y, z)]
    for x0 in (0, 1):
        x1 = x0 + 1
        for fv in (((x0, 0, 0), (x0, 0, 1), (x0, 1, 1), (x0, 1, 0)) if x0 == 0 else (),
                   ((x1, 0, 0), (x1, 1, 0), (x1, 1, 1), (x1, 0, 1)),
                   ((x0, 0, 0), (x1, 0, 0), (x1, 0, 1), (x0, 0, 1)), ((x0, 1, 0), (x0, 1, 1), (x1, 1, 1), (x1, 1, 0)),
                   ((x0, 0, 0), (x0, 1, 0), (x1, 1, 0), (x1, 0, 0)), ((x0, 0, 1), (x1, 0, 1), (x1, 1, 1), (x0, 1, 1))):
            if fv: bm.faces.new([CV(*p) for p in fv])
    # concave quad (valid), convex quad, bow-tie (self intersecting) quad
    quad(bm, [(80, 0, 0), (82, 0, 0), (81, 0.5, 0), (80, 2, 0)])            # concave: reflex at (81, .5)? (convex hull trick)
    quad(bm, [(85, 0, 0), (86, 0, 0), (86, 1, 0), (85, 1, 0)])
    quad(bm, [(90, 0, 0), (91, 1, 0), (91, 0, 0), (90, 1, 0)])               # bow tie
    # n-gons: planar convex, concave, non-planar
    bm.faces.new([bm.verts.new((100 + math.cos(a), math.sin(a), 0)) for a in [k * 2 * math.pi / 6 for k in range(6)]])
    bm.faces.new([bm.verts.new(p) for p in ((110, 0, 0), (113, 0, 0), (113, 3, 0), (111.5, 1, 0), (110, 3, 0))])
    bm.faces.new([bm.verts.new((120 + math.cos(a), math.sin(a), 0.6 * (k % 2))) for k, a in enumerate([k * 2 * math.pi / 6 for k in range(6)])])
    # intentional triangle
    bm.faces.new([bm.verts.new(p) for p in ((130, 0, 0), (131, 0, 0), (130, 1, 0))])
    bm.normal_update()
    return bm


def state(bm):
    bm.verts.index_update()
    return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(tuple(round(c, 6) for c in v.co) for v in bm.verts),
            tuple(v.select for v in bm.verts), tuple(tuple(v.index for v in f.verts) for f in bm.faces))


class Base(unittest.TestCase):
    def setUp(self):
        self.CL = CL()
        self.bm = scene()

    def tearDown(self):
        self.bm.free()

    def an(self, **kw):
        return self.CL.analyze(self.bm, to_world=IDENT, **kw)


class TestAnalysis(Base):
    def test_analysis_is_non_destructive(self):
        s0 = state(self.bm)
        R = self.an(surface=lambda p: (Vector((p.x, p.y, 0)), Vector((0, 0, 1))), settings=self.CL.Settings(max_deviation=0.1))
        self.assertEqual(state(self.bm), s0)
        self.assertTrue(R.summary())

    def test_categories_and_context(self):
        R = self.an()
        c = R.count
        self.assertEqual(c('DUPLICATE_VERTS'), 5)                    # 2 exact + 2 near pairs + the zero-length edge; 0.01 apart not
        self.assertTrue(all(len(i.verts) == 2 for i in R['DUPLICATE_VERTS']))
        self.assertEqual(c('DEGENERATE_EDGES'), 1)
        self.assertGreaterEqual(c('DEGENERATE_FACES'), 1)
        self.assertEqual(c('LOOSE_VERTS'), 1)
        self.assertEqual(c('LOOSE_EDGES'), 1)
        self.assertEqual(R['LOOSE_EDGES'][0].severity, 'INFO')       # edge-only topology may be intentional
        self.assertEqual(c('NON_MANIFOLD_EDGES'), 5)                 # the 3-face edge + the 4 edges of the shared cube face
        self.assertEqual(R['NON_MANIFOLD_EDGES'][0].severity, 'CRITICAL')
        self.assertGreaterEqual(c('NON_MANIFOLD_VERTS'), 1)
        self.assertEqual(c('FLIPPED_FACES'), 1)
        self.assertEqual(len(R['FLIPPED_FACES'][0].faces), 1)
        self.assertEqual(c('INTERIOR_FACES'), 1)
        self.assertEqual(c('HOLES'), 1)                              # the grid's inner hole only
        self.assertTrue(all(i.severity == 'INFO' for i in R['OPEN_BOUNDARIES']))   # boundaries are not errors
        conc = {i.info['self intersecting']: i.severity for i in R['CONCAVE_FACES']}
        self.assertEqual(conc.get(False), 'INFO')                    # a valid concave face is fine
        self.assertEqual(conc.get(True), 'ERROR')                    # a bow tie is not
        kinds = sorted(i.info['kind'] for i in R['NGONS'])
        self.assertEqual(kinds, ['concave', 'non-planar', 'planar'])
        self.assertTrue(any(i.info['class'] == 'strong' for i in R['NON_PLANAR_FACES']))
        self.assertGreaterEqual(c('TRIANGLES'), 1)

    def test_selected_scope(self):
        for v in self.bm.verts: v.select = 10 <= v.co.x <= 12 and v.co.y < 2
        R = self.an(scope='SELECTED')
        self.assertEqual(R.count('DUPLICATE_VERTS'), 2)              # only the selected pair of quads
        self.assertEqual(R.count('LOOSE_VERTS'), 0)

    def test_surface_deviation(self):
        for v in self.bm.verts:
            v.select = v.co.x < 5 and abs(v.co.z) < 1e-9
            if v.select and (v.co.x, v.co.y) == (1, 1): v.co.z = 0.3
        R = self.an(scope='SELECTED', surface=lambda p: (Vector((p.x, p.y, 0)), Vector((0, 0, 1))),
                    settings=self.CL.Settings(max_deviation=0.1), categories=['SURFACE_DEVIATION'])
        self.assertEqual(R.count('SURFACE_DEVIATION'), 1)
        self.assertAlmostEqual(R.deviation['max'], 0.3, places=5)


class TestRepairs(Base):
    def test_merge(self):
        R = self.an(categories=['DUPLICATE_VERTS'])
        close = [v for v in self.bm.verts if abs(v.co.x - 11.01) < 1e-6]
        merged, skipped, surv = self.CL.merge_duplicates(self.bm, R, to_world=IDENT)
        self.assertEqual(merged, 5)
        self.assertEqual(self.an(categories=['DUPLICATE_VERTS']).count('DUPLICATE_VERTS'), 0)
        self.assertTrue(all(v.is_valid and abs(v.co.x - 11.01) < 1e-6 for v in close))          # valid close verts kept
        self.assertEqual(O().validate(self.bm, faces=[f for v in surv for f in v.link_faces]), [])

    def test_merge_selected_only(self):
        for v in self.bm.verts: v.select = 10 <= v.co.x <= 12 and v.co.y < 2
        R = self.an(scope='SELECTED', categories=['DUPLICATE_VERTS'])
        self.CL.merge_duplicates(self.bm, R, to_world=IDENT)
        self.assertEqual(self.an(categories=['DUPLICATE_VERTS']).count('DUPLICATE_VERTS'), 3)     # the unselected ones stay

    def test_merge_respects_mirror(self):
        bm = bmesh.new()
        quad(bm, [(-1, 0, 0), (-0.02, 0, 0), (-0.02, 1, 0), (-1, 1, 0)])
        quad(bm, [(0.02, 0, 0), (1, 0, 0), (1, 1, 0), (0.02, 1, 0)])
        st = self.CL.Settings(merge_distance=0.05, mirror_axes=('x',), mirror_threshold=0.001, to_local=IDENT)
        R = self.CL.analyze(bm, to_world=IDENT, settings=st, categories=['DUPLICATE_VERTS'])
        self.assertEqual(R.count('DUPLICATE_VERTS'), 0)              # not merged across the mirror plane
        bm.free()

    def test_non_uniform_scale_distance(self):
        bm = bmesh.new()
        quad(bm, [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)])
        quad(bm, [(1.00005, 0, 0), (2, 0, 0), (2, 1, 0), (1.00005, 1, 0)])
        M = Matrix.Diagonal((100.0, 1.0, 1.0, 1.0))
        R = self.CL.analyze(bm, to_world=lambda co: M @ Vector(co), categories=['DUPLICATE_VERTS'])
        self.assertEqual(R.count('DUPLICATE_VERTS'), 0)              # 0.005 apart in world space
        R = self.CL.analyze(bm, to_world=IDENT, categories=['DUPLICATE_VERTS'])
        self.assertEqual(R.count('DUPLICATE_VERTS'), 2)
        bm.free()

    def test_degenerate(self):
        R = self.an(categories=['DEGENERATE_EDGES', 'DEGENERATE_FACES', 'LOOSE_EDGES', 'LOOSE_VERTS'])
        loose = (R.count('LOOSE_EDGES'), R.count('LOOSE_VERTS'))
        self.CL.remove_degenerate(self.bm, R, to_world=IDENT, dist=1e-6)
        R2 = self.an(categories=['DEGENERATE_EDGES', 'DEGENERATE_FACES', 'LOOSE_EDGES', 'LOOSE_VERTS'])
        self.assertEqual((R2.count('DEGENERATE_EDGES'), R2.count('DEGENERATE_FACES')), (0, 0))
        # no debris: the removed faces leave no loose edges / verts behind (the pre-existing ones stay)
        self.assertEqual((R2.count('LOOSE_EDGES'), R2.count('LOOSE_VERTS')), loose)

    def test_loose_explicit_choices(self):
        R = self.an(categories=['LOOSE_VERTS', 'LOOSE_EDGES', 'SMALL_ISLANDS'])
        nf = len(self.bm.faces)
        self.CL.delete_loose(self.bm, R, verts=True, edges=False, islands=False)
        R2 = self.an(categories=['LOOSE_VERTS', 'LOOSE_EDGES'])
        self.assertEqual((R2.count('LOOSE_VERTS'), R2.count('LOOSE_EDGES')), (0, 1))          # edges kept unless asked
        self.assertEqual(len(self.bm.faces), nf)                                             # islands kept unless asked

    def test_normals(self):
        R = self.an(categories=['FLIPPED_FACES'])
        self.CL.recalc_normals(self.bm, R)
        self.assertEqual(self.an(categories=['FLIPPED_FACES']).count('FLIPPED_FACES'), 0)

    def test_interior(self):
        R = self.an(categories=['INTERIOR_FACES'])
        self.assertEqual(self.CL.delete_interior(self.bm, R), 1)
        self.assertEqual(self.an(categories=['INTERIOR_FACES']).count('INTERIOR_FACES'), 0)

    def test_hole_fill_uses_the_patch_solver(self):
        R = self.an(categories=['HOLES', 'OPEN_BOUNDARIES'])
        nb = R.count('OPEN_BOUNDARIES')
        filled, skipped, new = self.CL.fill_holes(self.bm, R, to_world=IDENT, to_local=IDENT)
        self.assertEqual(filled, 1)
        self.assertEqual(len(new), 1)
        R2 = self.an(categories=['HOLES', 'OPEN_BOUNDARIES'])
        self.assertEqual(R2.count('HOLES'), 0)
        self.assertEqual(R2.count('OPEN_BOUNDARIES'), nb)                          # outer boundaries untouched

    def test_triangulate_concave_valid(self):
        R = self.an(categories=['CONCAVE_FACES'])
        f = next(i.faces[0] for i in R['CONCAVE_FACES'] if not i.info['self intersecting'])
        tris = self.CL.triangulate(self.bm, [f])
        self.assertEqual(len(tris), 2)
        self.assertTrue(all(t.normal.z > 0 for t in tris))                         # winding kept, inside the face

    def test_snap(self):
        vs = [v for v in self.bm.verts if v.co.x < 5]
        for v in vs: v.co.z = 0.05
        vs[0].co.z = 3.0                                                           # a large jump: skipped
        surf = lambda p: (Vector((p.x, p.y, 0)), Vector((0, 0, 1)))
        snapped, skipped = self.CL.snap_to_surface(self.bm, vs, to_world=IDENT, to_local=IDENT, surface=surf, max_move=1.0)
        self.assertIn(vs[0], skipped)
        self.assertTrue(all(abs(v.co.z) < 1e-9 for v in snapped) and len(snapped) == len(vs) - 1)


class TestCombinations(Base):
    def test_pipeline_then_final_validation(self):
        before = self.an().summary()
        R = self.an(); self.CL.merge_duplicates(self.bm, R, to_world=IDENT)
        R = self.an(); self.CL.remove_degenerate(self.bm, R, to_world=IDENT, dist=1e-6)
        R = self.an(); self.CL.recalc_normals(self.bm, R)
        R = self.an(); self.CL.delete_loose(self.bm, R, verts=True)
        R = self.an(); self.CL.delete_interior(self.bm, R)
        R = self.an(); self.CL.fill_holes(self.bm, R, to_world=IDENT, to_local=IDENT)
        R = self.an(); self.CL.triangulate(self.bm, [f for i in R.get('CONCAVE_FACES', ()) if i.info.get('self intersecting') for f in i.faces])
        after = self.an().summary()
        for cat in ('DUPLICATE_VERTS', 'DEGENERATE_EDGES', 'DEGENERATE_FACES', 'FLIPPED_FACES', 'LOOSE_VERTS', 'INTERIOR_FACES', 'HOLES'):
            self.assertEqual(after.get(cat, 0), 0, cat)
        # what remains invalid is only what has no automatic repair: the non-manifold 3-face edge
        probs = O().validate(self.bm)
        self.assertTrue(probs and all('non-manifold' in p for p in probs), probs)
        self.assertEqual(after.get('NON_MANIFOLD_EDGES'), 1)


if __name__ == '__main__':
    unittest.main()
