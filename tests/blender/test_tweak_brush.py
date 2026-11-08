"""B: Tweak brush core (rfmesh/tweak_brush.py, M16): falloff, masking pipeline, the five modes,
frame-rate independence, guards (collapse / flip / boundary slide), surface offset, transforms."""

import math
import unittest

import bmesh
from mathutils import Matrix, Vector

from tests.blender import rf_headless


def K():
    return rf_headless.module('retopoflow.rfmesh.tweak_brush')


def ortho_view(px_per_unit=100.0, size=1000):
    """Top view: world (x, y) -> region pixels, px_per_unit pixels per unit, origin at (0, 0)."""
    s = 2 * px_per_unit / size
    M = Matrix(((s, 0, 0, -1), (0, s, 0, -1), (0, 0, -0.01, 0), (0, 0, 0, 1)))
    return K().View(M, size, size, (0, 0, 100), False)


def grid(n=8, spacing=1.0, M=Matrix.Identity(4), layers=()):
    bm = bmesh.new()
    for kind, name in layers:
        getattr(bm.verts.layers if kind.startswith('v') else bm.edges.layers, kind[1:]).new(name)
    vs = [[bm.verts.new((i * spacing, j * spacing, 0)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    bm.normal_update()
    to_world = lambda co: M @ Vector(co)
    return bm, vs, to_world


class Base(unittest.TestCase):
    def setUp(self):
        self.K = K()

    def candidates(self, bm, view, to_world, center_px, radius_px):
        out = []
        for v in bm.verts:
            xy = view.project(to_world(v.co))
            d = (xy - Vector(center_px)).length
            if d <= radius_px: out.append((v, d / radius_px))
        return out

    def stroke(self, mode, bm, vs, to_world, *, center, path, radius=150, strength=1.0, falloff=1.5,
               masking=None, project=None, normal=None, steps_per_segment=1, pin_layer=None):
        K = self.K
        view = ortho_view()
        masking = masking or K.Masking()
        attrs = K.Attributes(bm, pin_layer)
        Mi = None
        st = K.Stroke(mode, view, to_world=to_world, radius_px=radius, falloff_exp=falloff, strength=strength,
                      project=project, normal=normal)
        # inverse for writing back
        def write(moves):
            for v, p in moves.items(): v.co = to_local(p)
        to_local = getattr(to_world, 'inverse', None) or (lambda p: p)
        pts = [Vector(center)]
        for a, b in zip(path, path[1:]):
            for k in range(1, steps_per_segment + 1):
                pts.append(Vector(a).lerp(Vector(b), k / steps_per_segment))
        press = pts[0]
        cand = self.candidates(bm, view, to_world, press, radius)
        masked = K.mask(cand, masking, attrs)
        w = K.influences(masked, falloff_exp=falloff, strength=strength)
        if mode == 'GRAB':
            st.begin_grab(masked, w)
        loops = None
        if mode == 'NUDGE_LOOPS' and len(pts) > 1:
            drag = view.unproject(pts[-1], to_world(vs[0][0].co)) - view.unproject(pts[0], to_world(vs[0][0].co))
            loops = K.loops_through([v for v, _, _ in masked], drag.normalized(), to_world)
        for a, b in zip(pts, pts[1:]):
            if mode == 'GRAB':
                moves = st.apply(mouse0=press, mouse1=b)
            else:
                cand = self.candidates(bm, view, to_world, b, radius)
                masked = K.mask(cand, masking, attrs)
                w = K.influences(masked, falloff_exp=falloff, strength=strength)
                c = view.unproject(b, Vector((0, 0, 0)))
                moves = st.apply(mouse0=a, mouse1=b, center_world=c, masked=masked, weights=w, loops=loops)
            moves = st.guard(moves, surface_normal=Vector((0, 0, 1)))
            write(moves)
        return st

    def valid(self, bm):
        O = rf_headless.module('retopoflow.rfmesh.mesh_ops')
        self.assertEqual(O.validate(bm), [])
        for f in bm.faces:
            self.assertGreater(f.normal.z if f.calc_area() > 0 else 1, 0, 'flipped face')
            self.assertGreater(f.calc_area(), 1e-6, 'collapsed face')


class TestCore(Base):
    def test_falloff_curve(self):
        f = self.K.falloff
        self.assertEqual(f(0, 1.5), 1.0)
        self.assertEqual(f(1, 1.5), 0.0)
        self.assertEqual(f(1.2, 1.5), 0.0)
        xs = [f(t / 10, 1.5) for t in range(11)]
        self.assertTrue(all(a >= b for a, b in zip(xs, xs[1:])))           # monotonic
        self.assertGreater(f(0.5, 4.0), f(0.5, 1.0))                        # higher exponent: flatter centre

    def test_view_round_trip(self):
        v = ortho_view()
        p = Vector((3.2, 4.7, 0.3))
        self.assertLess((v.unproject(v.project(p), p) - p).length, 1e-5)
        self.assertAlmostEqual(v.pixel_size(p), 0.01, places=5)

    def test_masks(self):
        K = self.K
        bm, vs, tw = grid(4, layers=(('vint', 'pin'), ('efloat', 'crease_edge'), ('vfloat', 'crease_vert')))
        pin = bm.verts.layers.int['pin']
        cv = bm.verts.layers.float['crease_vert']
        vs[2][2][pin] = 1
        vs[1][2].select = True
        e_seam = next(e for e in vs[3][2].link_edges); e_seam.seam = True
        e_sharp = next(e for e in vs[2][3].link_edges); e_sharp.smooth = False
        vs[2][1][cv] = 0.75
        attrs = K.Attributes(bm, pin)
        cand = [(v, 0.5) for v in bm.verts]
        def moved(**kw):
            return {v for v, _, _ in K.mask(cand, K.Masking(**kw), attrs)}
        self.assertNotIn(vs[2][2], moved())                                  # pinned by default
        self.assertIn(vs[2][2], moved(pinned=True))
        self.assertEqual(moved(selected='ONLY'), {vs[1][2]})
        self.assertNotIn(vs[1][2], moved(selected='EXCLUDE'))
        self.assertNotIn(vs[0][0], moved(boundary='EXCLUDE'))
        self.assertIn(vs[0][2], moved(boundary='INCLUDE'))
        self.assertNotIn(vs[0][0], moved(corners=False))                    # corner of the grid
        self.assertIn(vs[0][2], moved(corners=False))                       # straight boundary
        self.assertFalse(moved(seams=False) & set(e_seam.verts))
        self.assertFalse(moved(sharps=False) & set(e_sharp.verts))
        self.assertNotIn(vs[2][1], moved(creases=False))
        self.assertIn(vs[2][1], moved(creases=True))
        hidden = {vs[3][3]}
        self.assertNotIn(vs[3][3], {v for v, _, _ in K.mask(cand, K.Masking(), attrs, visible=lambda v: v not in hidden)})
        self.assertIn(vs[3][3], {v for v, _, _ in K.mask(cand, K.Masking(occluded=True), attrs, visible=lambda v: v not in hidden)})
        # crease values untouched by masking
        self.assertAlmostEqual(vs[2][1][cv], 0.75)

    def test_island_mask(self):
        K = self.K
        bm, vs, tw = grid(2)
        other = [bm.verts.new((10 + x, y, 0)) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
        bm.faces.new(other)
        isl = K.islands(bm)
        cand = [(v, 0.5) for v in bm.verts]
        attrs = K.Attributes(bm)
        kept = {v for v, _, _ in K.mask(cand, K.Masking(), attrs, island_of=isl, island=isl[vs[1][1]])}
        self.assertFalse(kept & set(other))
        kept = {v for v, _, _ in K.mask(cand, K.Masking(island=False), attrs, island_of=isl, island=isl[vs[1][1]])}
        self.assertTrue(set(other) <= kept)


class TestModes(Base):
    def test_grab_follows_drag_with_falloff_and_is_frame_rate_independent(self):
        res = []
        for steps in (1, 10):
            bm, vs, tw = grid(8)
            self.stroke('GRAB', bm, vs, tw, center=(400, 400), path=[(400, 400), (450, 400)], steps_per_segment=steps)
            res.append([tuple(round(c, 6) for c in v.co) for v in bm.verts])
            c, near, rim = vs[4][4].co.x - 4, vs[5][4].co.x - 5, vs[4][5].co.x - 4
            self.assertAlmostEqual(c, 0.5, places=5)                          # centre follows the drag
            self.assertTrue(0 < near < 0.5)
            self.assertAlmostEqual(vs[0][0].co.x, 0.0)                        # outside the brush: untouched
            self.valid(bm)
        self.assertEqual(res[0], res[1])

    def test_nudge_is_local_and_cumulative(self):
        bm, vs, tw = grid(8)
        self.stroke('NUDGE', bm, vs, tw, center=(400, 400), path=[(400, 400), (430, 400)], radius=80, steps_per_segment=6)
        self.assertGreater(vs[4][4].co.x, 4.0)
        self.assertAlmostEqual(vs[2][4].co.x, 2.0)                            # beyond the small brush: untouched
        self.valid(bm)
        # similar result for coarse / fine event rates
        bm2, vs2, tw2 = grid(8)
        self.stroke('NUDGE', bm2, vs2, tw2, center=(400, 400), path=[(400, 400), (430, 400)], radius=80, steps_per_segment=1)
        self.assertLess(abs(vs[4][4].co.x - vs2[4][4].co.x), 0.08)

    def test_nudge_differs_from_grab(self):
        bmg, vg, tg = grid(8)
        self.stroke('GRAB', bmg, vg, tg, center=(400, 400), path=[(400, 400), (520, 400)], radius=150, steps_per_segment=12)
        bmn, vn, tn = grid(8)
        self.stroke('NUDGE', bmn, vn, tn, center=(400, 400), path=[(400, 400), (520, 400)], radius=150, steps_per_segment=12)
        self.assertNotAlmostEqual(vg[4][4].co.x, vn[4][4].co.x, places=2)

    def _loops(self, M):
        bm, vs, tw = grid(8, M=M)
        Mi = M.inverted()
        tw.inverse = lambda p: Mi @ Vector(p)
        view = ortho_view()
        c = view.project(tw(vs[4][4].co))
        d = view.project(tw(vs[5][4].co)) - c                                  # along the grid's i direction (screen)
        d = d.normalized() * 40
        before = {v: v.co.copy() for v in bm.verts}
        self.stroke('NUDGE_LOOPS', bm, vs, tw, center=tuple(c), path=[tuple(c), tuple(c + d)], radius=60)
        moved = [v for v in bm.verts if (v.co - before[v]).length > 1e-6]
        return bm, vs, moved, before

    def test_nudge_loops_moves_whole_loops_along_topology(self):
        for M in (Matrix.Identity(4),
                  Matrix.Rotation(0.6, 4, 'Z') @ Matrix.Diagonal((1.0, 2.0, 0.5, 1.0))):
            bm, vs, moved, before = self._loops(M)
            cols = {round(before[v].x) for v in moved}
            self.assertTrue(moved)
            # whole loop(s) across the drag: every vertex of the brushed column(s), end to end
            for i in cols:
                self.assertTrue(all(vs[i][j] in moved for j in range(9)), (i, M))
            # each moved vertex slid along its ring edge: local y unchanged
            self.assertTrue(all(abs(v.co.y - before[v].y) < 1e-5 for v in moved), M)
            self.valid(bm)

    def test_pinch_and_magnify_do_not_collapse(self):
        for mode, sign in (('PINCH', -1), ('MAGNIFY', 1)):
            bm, vs, tw = grid(8)
            d0 = (vs[5][4].co - vs[4][4].co).length
            path = [(400 + 30 * math.cos(a / 6), 400 + 30 * math.sin(a / 6)) for a in range(60)]
            self.stroke(mode, bm, vs, tw, center=(400, 400), path=[(400, 400)] + path, radius=200, strength=1.0,
                        steps_per_segment=1)
            # moved towards / away from the brush centre, nothing collapsed or flipped
            r = (vs[6][4].co - Vector((4, 4, 0))).length
            self.assertTrue((r < 2.0) if sign < 0 else (r > 2.0), (mode, r))
            for e in bm.edges:
                self.assertGreater(e.calc_length(), 0.2 * d0 * 0.9, mode)
            self.valid(bm)

    def test_surface_offset_is_kept(self):
        bm, vs, tw = grid(8)
        for v in bm.verts: v.co.z = 0.1                                        # 0.1 above the source plane z = 0
        project = lambda p: Vector((p.x, p.y, 0.0))
        normal = lambda p: Vector((0, 0, 1))
        self.stroke('NUDGE', bm, vs, tw, center=(400, 400), path=[(400, 400), (440, 420)], radius=120,
                    project=project, normal=normal, steps_per_segment=4)
        self.assertTrue(all(abs(v.co.z - 0.1) < 1e-6 for v in bm.verts))

    def test_pinned_vertex_stays(self):
        bm, vs, tw = grid(8, layers=(('vint', 'pin'),))
        pin = bm.verts.layers.int['pin']
        vs[4][4][pin] = 1
        self.stroke('GRAB', bm, vs, tw, center=(400, 400), path=[(400, 400), (440, 400)], pin_layer=pin)
        self.assertEqual(tuple(vs[4][4].co), (4.0, 4.0, 0.0))
        self.assertGreater(vs[5][4].co.x, 5.0)

    def test_boundary_slide(self):
        bm, vs, tw = grid(4)
        K = self.K
        view = ortho_view()
        st = K.Stroke('NUDGE', view, to_world=tw, radius_px=80, falloff_exp=1.5, strength=1.0)
        v = vs[2][0]                                                           # bottom boundary
        chains = K.boundary_chains([v], tw)
        moves = {v: Vector((2.3, -0.4, 0))}                                    # pushed off the boundary
        st.remember([v])
        safe = st.guard(moves, slides={v}, boundary_chain=chains)
        self.assertAlmostEqual(safe[v].y, 0.0, places=6)
        self.assertAlmostEqual(safe[v].x, 2.3, places=6)

    def test_guard_refuses_flip(self):
        bm, vs, tw = grid(2)
        K = self.K
        st = K.Stroke('NUDGE', ortho_view(), to_world=tw, radius_px=80, falloff_exp=1.5, strength=1.0)
        v = vs[1][1]
        st.remember([v])
        safe = st.guard({v: Vector((2.6, 1.0, 0))}, surface_normal=Vector((0, 0, 1)))   # over its neighbours
        self.assertNotIn(v, safe)

    def test_concave_quad_is_allowed_bow_tie_is_not(self):
        '''M16A: pushing one quad corner inward gives a valid concave quad (kept); crossing the
        opposite edge would fold it (refused).'''
        K = self.K
        bm = bmesh.new()
        a, b, c, d = (bm.verts.new(p) for p in ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)))
        bm.faces.new((a, b, c, d))
        to_world = lambda co: Vector(co)
        st = K.Stroke('NUDGE', ortho_view(), to_world=to_world, radius_px=100, falloff_exp=1.0, strength=1.0)
        st.remember([a, b, c, d])
        n = Vector((0, 0, 1))
        self.assertIn(c, st.guard({c: Vector((0.35, 0.35, 0))}, surface_normal=n), 'concave quad refused')
        self.assertNotIn(c, st.guard({c: Vector((-0.4, -0.4, 0))}, surface_normal=n), 'folded quad accepted')
        bm.free()

    def test_concave_quad_triangulation(self):
        '''Drawing: a concave quad is split through its reflex corner (both triangles inside).'''
        R = rf_headless.module('addon_common.common.bmesh_render')
        bm = bmesh.new()
        vs = [bm.verts.new(p) for p in ((0, 0, 0), (1, 0, 0), (0.3, 0.3, 0), (0, 1, 0))]   # reflex at index 2
        for order in (vs, vs[1:] + vs[:1], vs[2:] + vs[:2], vs[3:] + vs[:3]):
            tris = list(R.triangulateFace(order))
            ns = [(t[1].co - t[0].co).cross(t[2].co - t[0].co).z for t in tris]
            self.assertTrue(all(z > 0 for z in ns), f'triangle outside the face for start {order[0].co[:]}')
        bm.free()

    def test_validate_region(self):
        bm, vs, tw = grid(2)
        self.assertEqual(self.K.validate_region(bm.faces, tw), [])
        vs[1][1].co = vs[0][1].co.copy()
        self.assertTrue(self.K.validate_region(bm.faces, tw))


if __name__ == '__main__':
    unittest.main()
