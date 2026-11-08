"""B: Relax solver (rfmesh/relax_solver.py, M17), acceptance matrix with before / after metrics.

Fixtures: regular grid, irregular (jittered) quads, curved surfaces (sphere, cylinder), poles
(quad sphere valence 3, UV sphere fans), boundaries (exclude / slide / include), thin surface,
high density. Metrics: edge length CV, quad corner angle deviation, surface deviation (analytic
source or BVH), boundary length, area, flipped faces, topology signature. All numbers are written
to tests/_out/relax_metrics.json.
"""

import json
import math
import random
import time
import unittest
from pathlib import Path

import bmesh
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from tests.blender import rf_headless

OUT = Path(__file__).resolve().parents[1] / '_out' / 'relax_metrics.json'
METRICS = {}


def R():
    return rf_headless.module('retopoflow.rfmesh.relax_solver')


# ----------------------------------------------------------------------------- sources

class Plane:
    def surface(self, p): return Vector((p.x, p.y, 0.0)), Vector((0, 0, 1))
    def deviation(self, p): return abs(p.z)
    def normal(self, p): return Vector((0, 0, 1))


class Sphere:
    def __init__(self, r=2.0): self.r = r
    def surface(self, p):
        if p.length < 1e-9: return None
        n = p.normalized()
        return n * self.r, n
    def deviation(self, p): return abs(p.length - self.r)
    def normal(self, p): return p.normalized()


class Cylinder:
    """Axis Y, radius r."""
    def __init__(self, r=2.0): self.r = r
    def surface(self, p):
        q = Vector((p.x, 0, p.z))
        if q.length < 1e-9: return None
        n = q.normalized()
        return Vector((n.x * self.r, p.y, n.z * self.r)), n
    def deviation(self, p): return abs(Vector((p.x, 0, p.z)).length - self.r)
    def normal(self, p): return Vector((p.x, 0, p.z)).normalized()


class ThinSlab:
    """Two sheets 0.01 apart: top z=0 (normal +z), bottom z=-0.01 (normal -z), as a real BVH."""
    def __init__(self, size=20.0, gap=0.01):
        bm = bmesh.new()
        s = size
        top = [bm.verts.new(c) for c in ((-s, -s, 0), (s, -s, 0), (s, s, 0), (-s, s, 0))]
        bot = [bm.verts.new(c) for c in ((-s, -s, -gap), (-s, s, -gap), (s, s, -gap), (s, -s, -gap))]
        bm.faces.new(top); bm.faces.new(bot)
        bm.normal_update()
        self.bvh = BVHTree.FromBMesh(bm)
        self.gap = gap
        bm.free()
    def surface(self, p):
        loc, n, _, _ = self.bvh.find_nearest(p)
        return (Vector(loc), Vector(n)) if loc is not None else None
    def deviation(self, p): return abs(p.z)
    def normal(self, p): return Vector((0, 0, 1))


# ----------------------------------------------------------------------------- meshes

def grid(n=10, spacing=1.0, jitter=0.0, seed=1, origin=(0, 0)):
    rnd = random.Random(seed)
    bm = bmesh.new()
    vs = [[None] * (n + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(n + 1):
            x, y = origin[0] + i * spacing, origin[1] + j * spacing
            if 0 < i < n and 0 < j < n and jitter:
                x += rnd.uniform(-jitter, jitter) * spacing
                y += rnd.uniform(-jitter, jitter) * spacing
            vs[i][j] = bm.verts.new((x, y, 0))
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    bm.normal_update()
    return bm


def on_cylinder(bm, r=2.0):
    """Grid (x along arc, y along axis) wrapped on the cylinder, convex side up (+z)."""
    xs = [v.co.x for v in bm.verts]
    cx = (min(xs) + max(xs)) / 2
    for v in bm.verts:
        a = (v.co.x - cx) / r
        v.co = Vector((r * math.sin(a), v.co.y, r * math.cos(a)))
    bm.normal_update()
    return bm


def quad_sphere(cuts=6, r=2.0, jitter=0.0, seed=2):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True)
    rnd = random.Random(seed)
    for v in bm.verts:
        p = v.co.normalized()
        if jitter:
            t = Vector((rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(-1, 1)))
            t -= p * t.dot(p)
            p = (p + t * jitter).normalized()
        v.co = p * r
    bm.normal_update()
    return bm


def uv_sphere(u=16, v=12, r=2.0, jitter=0.0, seed=3):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=u, v_segments=v, radius=r)
    rnd = random.Random(seed)
    for vert in bm.verts:
        p = vert.co.normalized()
        if jitter and abs(p.z) < 0.999:
            t = Vector((rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(-1, 1)))
            t -= p * t.dot(p)
            p = (p + t * jitter).normalized()
        vert.co = p * r
    bm.normal_update()
    return bm


# ----------------------------------------------------------------------------- measuring

def boundary_verts(bm):
    return {v for v in bm.verts if any(len(e.link_faces) == 1 for e in v.link_edges)}


def boundary_length(bm, M=Matrix.Identity(4)):
    return sum((M @ e.verts[0].co - M @ e.verts[1].co).length for e in bm.edges if len(e.link_faces) == 1)


def area(bm, M=Matrix.Identity(4)):
    tot = 0.0
    for f in bm.faces:
        ps = [M @ v.co for v in f.verts]
        c = sum(ps, Vector()) / len(ps)
        n = Vector()
        for a, b in zip(ps, ps[1:] + ps[:1]): n += (a - c).cross(b - c)
        tot += n.length / 2
    return tot


def flipped(bm, src, M=Matrix.Identity(4)):
    '''Faces flipped against the source normal or folded (bow-tie); a concave quad is neither.'''
    RS = R()
    cnt = 0
    for f in bm.faces:
        ps = [M @ v.co for v in f.verts]
        c = sum(ps, Vector()) / len(ps)
        if RS.face_state(ps, src.normal(c)) != 'OK': cnt += 1
    return cnt


def snapshot(bm, src, M=Matrix.Identity(4)):
    RS = R()
    to_world = lambda co: M @ Vector(co)
    d = RS.distribution(bm.faces, to_world)
    devs = [src.deviation(M @ v.co) for v in bm.verts]
    d.update({'dev mean': sum(devs) / len(devs), 'dev max': max(devs), 'boundary len': boundary_length(bm, M),
              'area': area(bm, M), 'flipped': flipped(bm, src, M)})
    return {k: round(v, 6) if isinstance(v, float) else v for k, v in d.items()}


def run(bm, src, *, verts=None, frames=30, dt=1 / 30, M=Matrix.Identity(4), slides=None, **settings):
    """Relax `verts` (default: all) with weight 1 for `frames` frames; writes the BMesh."""
    RS = R()
    K = rf_headless.module('retopoflow.rfmesh.tweak_brush')
    Mi = M.inverted()
    to_world = lambda co: M @ Vector(co)
    st = RS.RelaxStroke(RS.Settings(**settings), to_world=to_world, surface=src.surface)
    verts = list(bm.verts) if verts is None else list(verts)
    chains = K.boundary_chains(slides, to_world, depth=3) if slides else {}
    t0 = time.perf_counter()
    for _ in range(frames):
        moves = st.step({v: 1.0 for v in verts}, dt=dt, slides=slides, chains=chains)
        for v, p in moves.items(): v.co = Mi @ p
        bm.normal_update()
        if slides:
            chains = K.boundary_chains(slides, to_world, depth=3)
    ms = (time.perf_counter() - t0) * 1000 / frames
    return st, ms


class Base(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        OUT.parent.mkdir(parents=True, exist_ok=True)
        old = {}
        if OUT.exists():
            try: old = json.loads(OUT.read_text(encoding='utf-8'))
            except Exception: old = {}
        old.update(METRICS)
        OUT.write_text(json.dumps(old, indent=2), encoding='utf-8')

    def record(self, name, before, after, **extra):
        METRICS[name] = {'before': before, 'after': after, **extra}

    def topo(self, bm):
        return R().topology_signature(bm)


class TestRelaxAcceptance(Base):

    def test_01_regular_grid_stays_regular(self):
        src = Plane()
        bm = grid(10)
        interior = [v for v in bm.verts if v not in boundary_verts(bm)]
        t0 = self.topo(bm)
        b = snapshot(bm, src)
        co0 = {v: v.co.copy() for v in bm.verts}
        run(bm, src, verts=interior)
        a = snapshot(bm, src)
        drift = max((v.co - co0[v]).length for v in bm.verts)
        self.record('01 regular grid', b, a, max_drift=round(drift, 6))
        self.assertLess(drift, 1e-3, 'an already even grid must not drift')
        self.assertEqual(self.topo(bm), t0)

    def test_02_irregular_quads_become_even(self):
        src = Plane()
        bm = grid(12, jitter=0.35)
        interior = [v for v in bm.verts if v not in boundary_verts(bm)]
        t0 = self.topo(bm)
        b = snapshot(bm, src)
        run(bm, src, verts=interior, frames=60)
        a = snapshot(bm, src)
        self.record('02 irregular quads (plane)', b, a)
        self.assertLess(a['edge cv'], b['edge cv'] * 0.5)
        self.assertLess(a['quad angle dev deg'], b['quad angle dev deg'] * 0.5)
        self.assertEqual(a['flipped'], 0)
        self.assertAlmostEqual(a['area'], b['area'], delta=b['area'] * 1e-6)    # boundary fixed -> same area
        self.assertEqual(self.topo(bm), t0)

    def test_03_curved_sphere_keeps_shape(self):
        src = Sphere(2.0)
        bm = quad_sphere(cuts=6, jitter=0.12)
        t0 = self.topo(bm)
        b = snapshot(bm, src)
        _, ms = run(bm, src, frames=60)
        a = snapshot(bm, src)
        self.record('03 sphere, irregular quads, poles valence 3', b, a, ms_per_frame=round(ms, 2))
        self.assertLess(a['edge cv'], b['edge cv'] * 0.7)
        self.assertLess(a['dev max'], 1e-5, 'vertices stay on the source surface')
        self.assertEqual(a['flipped'], 0)
        self.assertAlmostEqual(a['area'], b['area'], delta=b['area'] * 0.03)          # no volume collapse
        self.assertEqual(self.topo(bm), t0)

    def test_04_volume_without_snapping(self):
        '''Tangential flow vs plain averaging, no surface snapping at all (worst case).'''
        src = Sphere(2.0)
        RS = R()
        bm = quad_sphere(cuts=6, jitter=0.12)
        r0 = sum(v.co.length for v in bm.verts) / len(bm.verts)
        nrm = {v: v.co.normalized() for v in bm.verts}
        st = RS.RelaxStroke(RS.Settings(), to_world=lambda co: Vector(co), surface=None)
        st.n0 = {}
        st.remember(bm.verts)
        st.n0 = dict(nrm)                    # surface normals without snapping
        for _ in range(60):
            for v, p in st.step({v: 1.0 for v in bm.verts}, dt=1 / 30).items(): v.co = p
        r_tan = sum(v.co.length for v in bm.verts) / len(bm.verts)
        bm2 = quad_sphere(cuts=6, jitter=0.12)
        for _ in range(60):                  # naive umbrella smoothing, same step budget
            new = {v: v.co.lerp(sum((e.other_vert(v).co for e in v.link_edges), Vector()) / len(v.link_edges), 0.5)
                   for v in bm2.verts}
            for v, p in new.items(): v.co = p
        r_lap = sum(v.co.length for v in bm2.verts) / len(bm2.verts)
        METRICS['04 volume without snapping'] = {'radius start': round(r0, 5), 'relax (tangential)': round(r_tan, 5),
                                                  'plain averaging': round(r_lap, 5)}
        self.assertGreater(r_tan / r0, 0.97, 'tangential relax must not shrink the shape')
        self.assertLess(r_lap / r0, 0.9, 'reference: plain averaging shrinks (sanity of the measure)')

    def test_05_poles_uv_sphere(self):
        src = Sphere(2.0)
        bm = uv_sphere(jitter=0.08)
        val0 = sorted(len(v.link_edges) for v in bm.verts)
        t0 = self.topo(bm)
        b = snapshot(bm, src)
        run(bm, src, frames=60)
        a = snapshot(bm, src)
        self.record('05 UV sphere (triangle fan poles)', b, a)
        self.assertEqual(sorted(len(v.link_edges) for v in bm.verts), val0)
        self.assertEqual(a['flipped'], 0)
        self.assertLess(a['dev max'], 1e-5)
        # a UV sphere cannot have even edges (rings shrink towards the poles): measure shape quality
        self.assertLess(a['quad angle dev deg'], b['quad angle dev deg'])
        self.assertGreater(a['edge min/max'], b['edge min/max'])
        self.assertEqual(self.topo(bm), t0)

    def boundary_case(self, mode):
        src = Cylinder(3.0)
        bm = on_cylinder(grid(10, spacing=0.4, jitter=0.3, seed=5), 3.0)
        bverts = boundary_verts(bm)
        bpos = {v: v.co.copy() for v in bverts}
        chain_before = [(e.verts[0].co.copy(), e.verts[1].co.copy()) for e in bm.edges if len(e.link_faces) == 1]
        if mode == 'EXCLUDE': verts, slides = [v for v in bm.verts if v not in bverts], None
        elif mode == 'SLIDE': verts, slides = list(bm.verts), bverts
        else: verts, slides = list(bm.verts), None
        b = snapshot(bm, src)
        run(bm, src, verts=verts, frames=60, slides=slides)
        a = snapshot(bm, src)
        off = 0.0
        for v in bverts:
            d = min((v.co - _closest_seg(v.co, p, q)).length for p, q in chain_before)
            off = max(off, d)
        self.record(f'06 boundary {mode} (cylinder patch)', b, a, boundary_off_line=round(off, 6),
                    boundary_moved=round(max((v.co - bpos[v]).length for v in bverts), 6))
        return b, a, off, bpos, bverts, bm

    def test_06a_boundary_exclude(self):
        b, a, off, bpos, bverts, bm = self.boundary_case('EXCLUDE')
        self.assertTrue(all((v.co - bpos[v]).length < 1e-9 for v in bverts))
        self.assertLess(a['edge cv'], b['edge cv'])
        self.assertEqual(a['flipped'], 0)

    def test_06b_boundary_slide(self):
        b, a, off, bpos, bverts, bm = self.boundary_case('SLIDE')
        self.assertLess(off, 0.02, 'boundary vertices stay on the boundary line')
        self.assertGreater(a['boundary len'], b['boundary len'] * 0.98, 'no boundary shrinkage')
        self.assertLess(a['edge cv'], b['edge cv'])
        self.assertEqual(a['flipped'], 0)
        self.assertLess(a['dev max'], 1e-5)

    def test_06c_boundary_include(self):
        b, a, off, bpos, bverts, bm = self.boundary_case('INCLUDE')
        self.assertGreater(a['area'], b['area'] * 0.95, 'no boundary shrinkage')
        self.assertEqual(a['flipped'], 0)
        self.assertLess(a['dev max'], 1e-5)

    def test_07_thin_surface(self):
        src = ThinSlab(gap=0.01)
        bm = grid(10, spacing=0.5, jitter=0.3, origin=(-2.5, -2.5))
        interior = [v for v in bm.verts if v not in boundary_verts(bm)]
        b = snapshot(bm, src)
        st, _ = run(bm, src, verts=interior, frames=40)
        a = snapshot(bm, src)
        self.record('07 thin surface (sheets 0.01 apart)', b, a, rejected=dict(st.rejected))
        self.assertTrue(all(abs(v.co.z) < 1e-6 for v in bm.verts), 'no vertex jumps to the back sheet')
        self.assertLess(a['edge cv'], b['edge cv'])
        self.assertEqual(a['flipped'], 0)

    def test_08_high_density_brush(self):
        '''100 x 100 grid; the brush covers ~300 vertices (falloff weights); time per frame.'''
        src = Plane()
        bm = grid(100, spacing=0.1, jitter=0.3)
        c = Vector((5, 5, 0))
        rad = 1.0
        weights = {v: (1 - ((v.co - c).length / rad) ** 1.5) for v in bm.verts if (v.co - c).length < rad}
        region_faces = {f for v in weights for f in v.link_faces}
        RS = R()
        b = RS.distribution(region_faces, lambda co: Vector(co))
        t0 = self.topo(bm)
        out = {}
        for method in ('STEPS', 'RK4'):
            bmx = bm.copy()
            bm.verts.index_update()
            bmx.verts.ensure_lookup_table()
            w ={bmx.verts[v.index]: wt for v, wt in weights.items()}
            st = RS.RelaxStroke(RS.Settings(method=method), to_world=lambda co: Vector(co), surface=src.surface)
            t = time.perf_counter()
            for _ in range(20):
                for v, p in st.step(w, dt=1 / 30).items(): v.co = p
            ms = (time.perf_counter() - t) * 1000 / 20
            fx = {f for v in w for f in v.link_faces}
            a = RS.distribution(fx, lambda co: Vector(co))
            out[method] = {'ms per frame': round(ms, 2), 'edge cv': round(a['edge cv'], 4),
                           'angle dev': round(a['quad angle dev deg'], 3), 'flipped': flipped(bmx, src)}
            self.assertEqual(self.topo(bmx), t0)
            self.assertEqual(out[method]['flipped'], 0)
            self.assertLess(a['edge cv'], b['edge cv'])
            bmx.free()
        METRICS['08 high density 10k (brush ~300 verts)'] = {'brush verts': len(weights), 'before edge cv': round(b['edge cv'], 4),
                                                             'before angle dev': round(b['quad angle dev deg'], 3), **out}
        self.assertLess(out['STEPS']['ms per frame'], 150)

    def test_09_methods_and_frame_rate(self):
        '''STEPS and RK4 both converge; 2 s at 60 fps ~ 2 s at 15 fps.'''
        src = Plane()
        res = {}
        for method in ('STEPS', 'RK4'):
            for fps in (15, 60):
                bm = grid(10, jitter=0.35, seed=9)
                interior = [v for v in bm.verts if v not in boundary_verts(bm)]
                run(bm, src, verts=interior, frames=2 * fps, dt=1 / fps, method=method, strength=0.3)
                res[f'{method} {fps}fps'] = snapshot(bm, src)['edge cv']
        base = snapshot(grid(10, jitter=0.35, seed=9), src)['edge cv']
        METRICS['09 methods / frame rate (edge cv)'] = {'before': base, **res}
        for k, v in res.items(): self.assertLess(v, base * 0.7, k)
        for method in ('STEPS', 'RK4'):
            a, b = res[f'{method} 15fps'], res[f'{method} 60fps']
            self.assertLess(abs(a - b), 0.35 * base, f'{method}: frame-rate dependent')

    def test_10_flipped_faces_corrected(self):
        src = Plane()
        bm = grid(8)
        bm.verts.ensure_lookup_table()
        v = next(v for v in bm.verts if (v.co - Vector((4, 4, 0))).length < 1e-9)
        v.co = Vector((5.4, 5.3, 0))                 # past its diagonal neighbour: faces fold
        bm.normal_update()
        b = snapshot(bm, src)
        self.assertGreater(b['flipped'], 0)
        interior = [w for w in bm.verts if w not in boundary_verts(bm)]
        run(bm, src, verts=interior, frames=60)
        a = snapshot(bm, src)
        self.record('10 flipped faces corrected', b, a)
        self.assertEqual(a['flipped'], 0)

    def test_11_masked_vertices_never_move(self):
        '''Only vertices with a weight move (pins / selection / islands are masked by the caller).'''
        src = Plane()
        bm = grid(10, jitter=0.35)
        bm.verts.ensure_lookup_table()
        fixed = {bm.verts[i] for i in (30, 31, 32, 45, 60)}
        pos = {v: v.co.copy() for v in fixed}
        interior = [v for v in bm.verts if v not in boundary_verts(bm) and v not in fixed]
        run(bm, src, verts=interior, frames=20)
        self.assertTrue(all((v.co - pos[v]).length == 0 for v in fixed))

    def test_12_non_uniform_scale(self):
        '''World-space evenness under object scale (1, 2, 0.5): world edges become even.'''
        src = Plane()
        M = Matrix.Diagonal((1.0, 2.0, 0.5, 1.0))
        bm = grid(10, spacing=1.0, jitter=0.3)
        # world-even target: local y spacing half of x
        for v in bm.verts: v.co.y *= 0.5
        interior = [v for v in bm.verts if v not in boundary_verts(bm)]
        b = snapshot(bm, src, M)
        run(bm, src, verts=interior, frames=60, M=M)
        a = snapshot(bm, src, M)
        self.record('12 non-uniform scale (1, 2, 0.5)', b, a)
        self.assertLess(a['edge cv'], b['edge cv'] * 0.5)
        self.assertEqual(a['flipped'], 0)

    def test_13_experimental_off_by_default(self):
        RS = R()
        s = RS.Settings()
        for name in RS.EXPERIMENTAL: self.assertFalse(s.enabled(name), name)
        with self.assertRaises(ValueError): RS.Settings(method='EULER')
        with self.assertRaises(ValueError): RS.Settings(bogus=True)

    def test_14_each_influence_alone_is_stable(self):
        '''Every influence on its own (incl. experimental face_lengths, measured) keeps the mesh valid.'''
        RS = R()
        src = Sphere(2.0)
        res = {}
        for name in RS.INFLUENCES:
            bm = quad_sphere(cuts=5, jitter=0.12, seed=4)
            b = snapshot(bm, src)
            only = {k: (k == name) for k in RS.INFLUENCES}
            run(bm, src, frames=40, **only)
            a = snapshot(bm, src)
            res[name] = {'edge cv': (b['edge cv'], a['edge cv']), 'angle dev': (b['quad angle dev deg'], a['quad angle dev deg']),
                         'flipped / folded': (b['flipped'], a['flipped']), 'dev max': a['dev max']}
            # alone, an influence must not create folds (only 'flipped' is expected to remove them)
            self.assertLessEqual(a['flipped'], b['flipped'], name)
            if name == 'flipped': self.assertEqual(a['flipped'], 0)
            self.assertLess(a['dev max'], 1e-5, name)
        METRICS['14 influences alone (sphere)'] = res


def _closest_seg(p, a, b):
    ab = b - a
    t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return a + ab * t


if __name__ == '__main__':
    unittest.main()
