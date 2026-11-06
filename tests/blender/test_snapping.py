"""B: shared snapping (rfmesh/snapping.py, M07): acceptance on organic, low-poly hard-surface,
CAD-like, overlapping, dense and thin sources, plus priority, tolerance, transforms,
self-snapping, hidden/excluded sources and world-space snapping.

Screen-space tests use an independent pinhole camera (`View`), not Blender's 3D View.
"""

import math
import time
import unittest

import bmesh
import bpy
from mathutils import Matrix, Vector

from tests.blender import rf_headless
from tests.fixtures.generate import build_fixture


def sn():
    return rf_headless.module('retopoflow.rfmesh.snapping')


def sq():
    return rf_headless.module('retopoflow.rfmesh.source_query')


class View:
    """Perspective pinhole camera: eye looking at `target`, `fov` degrees, width x height pixels."""

    def __init__(self, eye, target, fov=50.0, size=(1000, 800)):
        self.eye = Vector(eye)
        fwd = (Vector(target) - self.eye).normalized()
        right = fwd.cross(Vector((0, 0, 1)))
        if right.length < 1e-6:
            right = fwd.cross(Vector((0, 1, 0)))
        self.right = right.normalized()
        self.up = self.right.cross(fwd).normalized()
        self.fwd = fwd
        self.w, self.h = size
        self.f = (self.w / 2) / math.tan(math.radians(fov) / 2)

    def to_screen(self, p):
        d = Vector(p) - self.eye
        z = d.dot(self.fwd)
        if z <= 1e-9:
            return None
        return Vector((self.w / 2 + self.f * d.dot(self.right) / z, self.h / 2 + self.f * d.dot(self.up) / z))

    def ray(self, xy):
        x, y = xy
        d = self.fwd + self.right * ((x - self.w / 2) / self.f) + self.up * ((y - self.h / 2) / self.f)
        return self.eye.copy(), d.normalized()


def settings(**kw):
    S = sn()
    base = dict(kinds=(S.SnapKind.SURFACE,), pixel_tolerance=10.0)
    base.update(kw)
    return S.SnapSettings(**base)


CAD = None


class SnapScene(unittest.TestCase):
    def setUp(self):
        self.made = []
        self.cache = sq().SourceCache()
        self.cache.install()

    def tearDown(self):
        self.cache.uninstall()
        for n in self.made:
            o = bpy.data.objects.get(n)
            if o is not None:
                bpy.data.objects.remove(o, do_unlink=True)

    def add(self, kind, name, matrix=None):
        o = build_fixture(kind, obj_name=name)
        if matrix is not None:
            o.matrix_world = matrix
        self.made.append(o.name)
        bpy.context.view_layer.update()
        return o

    def snapper(self, objs, view):
        idx = sq().SourceIndex(objs, cache=self.cache)
        return sn().Snapper(idx, to_screen=view.to_screen, ray=view.ray), idx

    def cad_kinds(self):
        K = sn().SnapKind
        return (K.FEATURE_VERTEX, K.FEATURE_EDGE, K.FEATURE_MIDPOINT, K.SURFACE)


def organic(name, u=128, v=64):
    """Deterministic 'sculpted' blob: sphere with layered sine noise along the normal."""
    import numpy as np
    from tests.fixtures.generate import fast_uv_sphere
    obj = fast_uv_sphere(name, u, v)
    me = obj.data
    co = np.empty(len(me.vertices) * 3); me.vertices.foreach_get('co', co); co = co.reshape(-1, 3)
    x, y, z = co[:, 0], co[:, 1], co[:, 2]
    n = 0.06 * np.sin(7 * x + 2 * y) + 0.04 * np.sin(11 * z + 3 * x) + 0.02 * np.sin(23 * y)
    me.vertices.foreach_set('co', (co * (1.0 + n)[:, None]).ravel())
    me.update()
    return obj


class TestHardSurface(SnapScene):
    def test_lowpoly_box_edge_and_corner(self):
        S = sn()
        obj = self.add('hard_surface', 'snap_box')        # 2 m box with a top pocket, 24 sharp edges
        view = View((3, -6, 5), (0, 0, 0))
        snapper, idx = self.snapper([obj], view)
        feats = S.features_for(idx, obj, idx._sources[0][1], S.FeatureSettings())
        self.assertEqual(feats.count(S.FEATURE_SHARP), 24)
        # cursor a few pixels off the front-top box edge (y=-1, z=1) -> lands exactly on that edge
        on_edge = Vector((0.3, -1.0, 1.0))
        xy = view.to_screen(on_edge) + Vector((0, -4))
        r = snapper.snap_screen(xy, settings(kinds=self.cad_kinds(), priority=S.PRIORITY_PRESETS['VERTEX_FIRST']))
        self.assertEqual(r.kind, S.SnapKind.FEATURE_EDGE)
        self.assertAlmostEqual(r.location.y, -1.0, places=5)
        self.assertAlmostEqual(r.location.z, 1.0, places=5)
        self.assertLessEqual(r.screen_distance, 10.0)
        # near a corner: vertex-first gives the corner, edge-first slides on the edge
        corner = Vector((1.0, -1.0, 1.0))
        xy = view.to_screen(corner) + Vector((-5, 2))
        r1 = snapper.snap_screen(xy, settings(kinds=self.cad_kinds(), priority=S.PRIORITY_PRESETS['VERTEX_FIRST']))
        self.assertEqual(r1.kind, S.SnapKind.FEATURE_VERTEX)
        self.assertLess((r1.location - corner).length, 1e-5)
        r2 = snapper.snap_screen(xy, settings(kinds=self.cad_kinds(), priority=S.PRIORITY_PRESETS['EDGE_FIRST']))
        self.assertEqual(r2.kind, S.SnapKind.FEATURE_EDGE)

    def test_cad_feature_kinds(self):
        """Crease, UV seam and marked-sharp flags are detected independently of the angle."""
        S = sn()
        obj = self.add('cylinder', 'snap_cad')
        me = obj.data
        bm = bmesh.new(); bm.from_mesh(me)
        crease = bm.edges.layers.float.get('crease_edge') or bm.edges.layers.float.new('crease_edge')
        vertical = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.05
                    and abs(e.verts[0].co.x - 0.5) < 1e-6 and abs(e.verts[1].co.x - 0.5) < 1e-6]
        ring = [e for e in bm.edges if abs(e.verts[0].co.z) < 1e-6 and abs(e.verts[1].co.z) < 1e-6
                and e.verts[0].co.xy.length > 0.4]
        for e in vertical: e.seam = True
        for e in ring: e[crease] = 1.0
        ring_hi = [e for e in bm.edges if abs(e.verts[0].co.z - 0.5) < 1e-6 and abs(e.verts[1].co.z - 0.5) < 1e-6
                   and e.verts[0].co.xy.length > 0.4]
        for e in ring_hi: e.smooth = False
        bm.to_mesh(me); bm.free(); me.update()
        bpy.context.view_layer.update()
        idx = sq().SourceIndex([obj], cache=self.cache)
        f = S.features_for(idx, obj, idx._sources[0][1], S.FeatureSettings(sharp_angle_deg=30.0))
        self.assertEqual(f.count(S.FEATURE_SEAM), 16)               # one vertical line, 16 segments
        self.assertEqual(f.count(S.FEATURE_CREASE), 32)             # ring at z = 0
        self.assertEqual(f.count(S.FEATURE_MARKED_SHARP), 32)       # ring at z = 0.5
        self.assertEqual(f.count(S.FEATURE_SHARP), 64)              # the two 90-degree cap rims
        off = S.features_for(idx, obj, idx._sources[0][1],
                             S.FeatureSettings(sharp_angle_deg=0, crease=False, seam=False, marked_sharp=False))
        self.assertEqual(len(off), 0)

    def test_transformed_source_world_exact(self):
        S = sn()
        M = Matrix.Translation((2, 1, -1)) @ Matrix.Rotation(0.5, 4, 'Z') @ Matrix.Diagonal((1.5, 0.6, 2.0, 1))
        obj = self.add('hard_surface', 'snap_xform', M)
        view = View(M @ Vector((2, -6, 5)), M.translation)
        snapper, idx = self.snapper([obj], view)
        a, b = M @ Vector((-1, -1, 1)), M @ Vector((1, -1, 1))          # a world-space feature edge
        for t in (0.25, 0.5, 0.7):
            p = a.lerp(b, t)
            r = snapper.snap_screen(view.to_screen(p) + Vector((2, 3)), settings(kinds=(sn().SnapKind.FEATURE_EDGE,)))
            self.assertIsNotNone(r)
            # the result lies on the world-space segment
            u = (b - a).normalized()
            off = (r.location - a) - u * (r.location - a).dot(u)
            self.assertLess(off.length, 1e-5)


class TestOrganicDenseThin(SnapScene):
    def test_organic_surface_snaps_like_raycast(self):
        S = sn()
        obj = organic('snap_organic'); self.made.append(obj.name)
        view = View((0, -5, 1), (0, 0, 0))
        snapper, idx = self.snapper([obj], view)
        for k in range(20):
            xy = Vector((500 + (k % 5) * 30 - 60, 400 + (k // 5) * 30 - 45))
            r = snapper.snap_screen(xy, settings())
            o, d = view.ray(xy)
            hit = idx.raycast(o, d)
            self.assertEqual(r.kind, S.SnapKind.SURFACE)
            self.assertLess((r.location - hit.location).length, 1e-5)    # float32 BVH precision
        # at the default 30 degrees the noise produces no "hard" edges -> CAD snapping finds nothing extra
        f = S.features_for(idx, obj, idx._sources[0][1], S.FeatureSettings())
        self.assertEqual(f.count(S.FEATURE_SHARP), 0)

    def test_dense_source_performance(self):
        """Feature snapping must stay off the organic fast path; numbers are recorded, not asserted tightly."""
        S = sn()
        obj = organic('snap_dense', u=1024, v=512); self.made.append(obj.name)    # ~524k faces
        view = View((0, -4, 0.5), (0, 0, 0))
        snapper, idx = self.snapper([obj], view)
        pts = [Vector((450 + (k % 10) * 10, 350 + (k // 10) * 10)) for k in range(100)]
        t0 = time.perf_counter()
        for p in pts: snapper.snap_screen(p, settings())
        t_plain = (time.perf_counter() - t0) / len(pts)
        t0 = time.perf_counter()
        f = S.features_for(idx, obj, idx._sources[0][1], S.FeatureSettings())
        t_detect = time.perf_counter() - t0
        t0 = time.perf_counter()
        for p in pts: snapper.snap_screen(p, settings(kinds=self.cad_kinds()))
        t_cad = (time.perf_counter() - t0) / len(pts)
        DENSE_PERF.update(faces=len(obj.data.polygons), surface_snap_ms=t_plain * 1e3,
                          feature_detect_s=t_detect, cad_snap_ms=t_cad * 1e3, feature_edges=len(f))
        print('DENSE_PERF', DENSE_PERF)
        self.assertLess(t_plain, 0.005)          # organic snapping: a ray cast, well under a frame
        self.assertLess(t_detect, 5.0)

    def test_thin_surface_never_snaps_to_hidden_side(self):
        S = sn()
        obj = self.add('thin_curved_surface', 'snap_thin')   # half pipe, 2 mm thick, rim edges are sharp
        view = View((0.0, -0.3, 3.0), (0.0, 0.0, -0.6))      # looking down into the trough
        snapper, idx = self.snapper([obj], view)
        for k in range(15):
            xy = Vector((300 + k * 30, 400))
            r = snapper.snap_screen(xy, settings(kinds=self.cad_kinds(), pixel_tolerance=25.0))
            if r is None:
                continue
            o, d = view.ray(xy)
            # whatever was chosen must be visible from the eye (nothing in front of it)
            dist = (r.location - o).length
            front = idx.raycast(o, (r.location - o).normalized(), dist - 1e-4)
            self.assertIsNone(front, f'snapped to a point behind the visible surface ({r.kind})')


class TestOverlapAndExclusion(SnapScene):
    def test_overlapping_objects_occlusion_and_front_surface(self):
        S = sn()
        front = self.add('hard_surface', 'snap_front', Matrix.Translation((0, 0, 0)))
        back = self.add('hard_surface', 'snap_back', Matrix.Translation((0.5, 1.2, 0.3)))   # overlaps, behind
        view = View((0, -8, 0.0), (0, 0, 0))
        snapper, idx = self.snapper([front, back], view)
        # a back-object edge projected inside the front box silhouette must not be offered
        r = snapper.snap_screen(view.to_screen(Vector((0.4, 0.2, 0.0))), settings(kinds=self.cad_kinds(), pixel_tolerance=15))
        self.assertIsNotNone(r)
        self.assertEqual(r.object, front)
        surf = snapper.snap_screen(Vector((500, 400)), settings())
        self.assertEqual(surf.object, front)

    def test_hidden_and_filtered_sources_never_used(self):
        S = sn(); Q = sq()
        a = self.add('hard_surface', 'snap_vis')
        b = self.add('hard_surface', 'snap_hid', Matrix.Translation((0, 0, 0)))
        b.hide_viewport = True
        view = View((3, -6, 5), (0, 0, 0))
        idx = Q.SourceIndex.from_context(source_filter=Q.SourceFilter('OBJECT', 'snap_vis'), cache=self.cache)
        snapper = S.Snapper(idx, to_screen=view.to_screen, ray=view.ray)
        for k in range(10):
            r = snapper.snap_screen(Vector((420 + 20 * k, 400)), settings(kinds=self.cad_kinds(), pixel_tolerance=20))
            if r is not None:
                self.assertEqual(r.object, a)
        a.hide_viewport = True
        idx.refresh()
        self.assertIsNone(snapper.snap_screen(Vector((500, 400)), settings(kinds=self.cad_kinds())))

    def test_no_self_snapping(self):
        S = sn()
        obj = self.add('quad_plane', 'snap_plane')
        view = View((0, 0, 5), (0, 0, 0))
        snapper, _ = self.snapper([obj], view)
        moving = Vector((0.1, 0.1, 0.0))
        other = Vector((0.5, 0.1, 0.0))
        tg = S.TargetGeometry(verts=[('v_moving', moving), ('v_other', other)],
                              edges=[('e_moving', moving, other, ('v_moving', 'v_other'))],
                              exclude={'v_moving'})
        st = settings(kinds=(S.SnapKind.TARGET_VERTEX, S.SnapKind.TARGET_EDGE, S.SnapKind.TARGET_MIDPOINT, S.SnapKind.SURFACE))
        r = snapper.snap_screen(view.to_screen(moving), st, tg)
        self.assertEqual(r.kind, S.SnapKind.SURFACE)                  # not its own vertex, not its own edge
        r = snapper.snap_screen(view.to_screen(other) + Vector((3, 0)), st, tg)
        self.assertEqual((r.kind, r.element), (S.SnapKind.TARGET_VERTEX, 'v_other'))


class TestToleranceProjectionWorld(SnapScene):
    def test_pixel_tolerance_boundary_and_zoom_independence(self):
        S = sn()
        obj = self.add('hard_surface', 'snap_tol')
        p = Vector((0.0, -1.0, 1.0))                                   # on the front-top edge
        for dist in (6.0, 12.0, 30.0):                                  # zoom out
            view = View(Vector((0, -1, 1)) + Vector((0, -1, 0.6)).normalized() * dist, p)
            snapper, _ = self.snapper([obj], view)
            st = settings(kinds=(S.SnapKind.FEATURE_EDGE,), pixel_tolerance=8.0)
            base = view.to_screen(p)
            # perpendicular to the edge on screen
            e_dir = (view.to_screen(p + Vector((0.1, 0, 0))) - base).normalized()
            perp = Vector((-e_dir.y, e_dir.x))
            if perp.y > 0:
                perp = -perp          # toward the front face (no other feature edge nearby), not the top
            self.assertIsNotNone(snapper.snap_screen(base + perp * 7.0, st), dist)
            self.assertIsNone(snapper.snap_screen(base + perp * 9.5, st), dist)

    def test_world_space_snapping(self):
        S = sn()
        obj = self.add('hard_surface', 'snap_world')
        snapper, _ = self.snapper([obj], View((0, -6, 4), (0, 0, 0)))
        st = settings(kinds=(S.SnapKind.FEATURE_EDGE, S.SnapKind.FEATURE_VERTEX, S.SnapKind.NEAREST),
                      world_tolerance=0.05)
        r = snapper.snap_world(Vector((0.3, -1.03, 1.02)), st)
        self.assertEqual(r.kind, S.SnapKind.FEATURE_EDGE)
        self.assertAlmostEqual(r.location.x, 0.3, places=5)
        self.assertAlmostEqual(r.location.y, -1.0, places=5)
        r = snapper.snap_world(Vector((1.02, -1.01, 0.99)), st)
        self.assertEqual(r.kind, S.SnapKind.FEATURE_VERTEX)
        r = snapper.snap_world(Vector((0.0, -1.03, 0.0)), st)
        self.assertEqual(r.kind, S.SnapKind.NEAREST)
        self.assertIsNone(snapper.snap_world(Vector((0.0, -1.5, 0.0)), st))

    def test_choose_projection(self):
        S = sn()
        view_dir = Vector((0, 0, -1))
        self.assertEqual(S.choose_projection([Vector((0, 0, 1))] * 4, view_dir), 'PROJECT')
        self.assertEqual(S.choose_projection([Vector((0, 0, 1))] * 100, view_dir), 'NEAREST')
        self.assertEqual(S.choose_projection([Vector((0, 0, 1)), Vector((0, 0, -1))], view_dir), 'NEAREST')

    def test_features_invalidate_with_geometry(self):
        S = sn()
        obj = self.add('hard_surface', 'snap_inval')
        idx = sq().SourceIndex([obj], cache=self.cache)
        n0 = len(S.features_for(idx, obj, idx._sources[0][1], S.FeatureSettings()))
        obj.modifiers.new('bev', 'BEVEL').segments = 3              # rounds every sharp edge
        idx.refresh()
        n1 = len(S.features_for(idx, obj, idx._sources[0][1], S.FeatureSettings()))
        self.assertNotEqual(n0, n1)


DENSE_PERF = {}


if __name__ == '__main__':
    unittest.main()
