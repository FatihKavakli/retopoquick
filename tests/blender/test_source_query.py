"""B: source geometry query engine (rfmesh/source_query.py, M06).

Reference answers are computed independently: a world-space BVH built from the evaluated
mesh's world-space vertices (`reference_bvh`), so coordinate-space mistakes in the engine
cannot cancel out in the test.
"""

import math
import unittest

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from tests.blender import bl_mesh, rf_headless
from tests.fixtures.generate import build_fixture, remove_object


def sq():
    return rf_headless.module('geometry.source_query')


def reference_bvh(obj):
    return bl_mesh.bvh_world(obj)        # evaluated mesh, world space, built independently


def fresh_cache():
    c = sq().SourceCache()
    c.install()
    return c


class Scene(unittest.TestCase):
    def setUp(self):
        self.made = []
        self.cache = fresh_cache()

    def tearDown(self):
        self.cache.uninstall()
        for o in self.made:
            obj = bpy.data.objects.get(o)
            if obj is not None:
                bpy.data.objects.remove(obj, do_unlink=True)

    def fixture(self, kind, name, matrix=None):
        obj = build_fixture(kind, obj_name=name)
        if matrix is not None:
            obj.matrix_world = matrix
        self.made.append(obj.name)
        bpy.context.view_layer.update()
        return obj

    def index(self, objs):
        return sq().SourceIndex(objs, cache=self.cache)


class TestIdentification(Scene):
    def test_rules_and_filters(self):
        S = sq()
        a = self.fixture('sphere', 'src_a')
        b = self.fixture('cylinder', 'src_b', Matrix.Translation((4, 0, 0)))
        hidden = self.fixture('sphere', 'src_hidden'); hidden.hide_viewport = True
        target = self.fixture('quad_plane', 'src_target')
        loose = bpy.data.objects.new('src_nofaces', bpy.data.meshes.new('src_nofaces'))
        bpy.context.scene.collection.objects.link(loose); self.made.append(loose.name)
        coll = bpy.data.collections.new('src_coll'); bpy.context.scene.collection.children.link(coll)
        coll.objects.link(b)
        try:
            names = lambda **kw: [o.name for o in S.find_sources(exclude=[target], **kw) if o.name.startswith('src_')]
            self.assertEqual(names(), ['src_a', 'src_b'])
            self.assertEqual(names(source_filter=S.SourceFilter('OBJECT', 'src_b')), ['src_b'])
            self.assertEqual(names(source_filter=S.SourceFilter('COLLECTION', 'src_coll')), ['src_b'])
            for o in bpy.context.view_layer.objects: o.select_set(False)
            a.select_set(True)
            self.assertEqual(names(source_filter=S.SourceFilter('SELECTED')), ['src_a'])
            b.hide_select = True
            self.assertEqual(names(source_filter=S.SourceFilter('SELECTABLE')), ['src_a'])
        finally:
            bpy.data.collections.remove(coll)

    def test_modifier_and_curve_sources(self):
        S = sq()
        # mesh with no faces whose faces come from a modifier
        me = bpy.data.meshes.new('src_skin'); me.from_pydata([(0, 0, 0), (0, 0, 1)], [(0, 1)], [])
        skin = bpy.data.objects.new('src_skin', me); bpy.context.scene.collection.objects.link(skin)
        skin.modifiers.new('skin', 'SKIN'); self.made.append(skin.name)
        # curve with bevel depth produces faces
        cu = bpy.data.curves.new('src_curve', 'CURVE'); cu.dimensions = '3D'; cu.bevel_depth = 0.2
        sp = cu.splines.new('POLY'); sp.points.add(1); sp.points[1].co = (2, 0, 0, 1)
        curve = bpy.data.objects.new('src_curve', cu); bpy.context.scene.collection.objects.link(curve)
        self.made.append(curve.name)
        bpy.context.view_layer.update()
        names = [o.name for o in S.find_sources() if o.name.startswith('src_')]
        self.assertEqual(names, ['src_curve', 'src_skin'])
        self.assertEqual([o.name for o in S.find_sources(mesh_only=True) if o.name.startswith('src_')], ['src_skin'])
        hit = self.index([curve]).raycast((1, 0, 5), (0, 0, -1))
        self.assertIsNotNone(hit)
        self.assertAlmostEqual(hit.location.z, 0.2, places=2)


class TestQueries(Scene):
    def test_multiple_sources_nearest_object_wins(self):
        near = self.fixture('sphere', 'src_near', Matrix.Translation((0, 0, 0)))
        far = self.fixture('sphere', 'src_far', Matrix.Translation((0, 0, -5)))
        idx = self.index([far, near])
        hit = idx.raycast((0, 0, 10), (0, 0, -1))
        self.assertEqual(hit.object, near)
        self.assertAlmostEqual(hit.distance, 9.0, places=2)
        hits = idx.raycast_all((0, 0, 10), (0, 0, -1))
        self.assertEqual([h.object.name for h in hits], ['src_near', 'src_near', 'src_far', 'src_far'])
        n = idx.nearest((0, 0, -3.5))
        self.assertEqual(n.object, far)

    def test_transformed_source_matches_world_reference(self):
        M = (Matrix.Translation((1, -2, 0.5)) @ Matrix.Rotation(0.6, 4, 'Z') @ Matrix.Rotation(0.3, 4, 'X')
             @ Matrix.Diagonal((2.0, 0.7, 1.3, 1.0)))
        obj = self.fixture('curved_cylinder', 'src_xform', M)
        idx = self.index([obj])
        ref = reference_bvh(obj)
        center = M.translation
        for k in range(40):
            th = math.acos(1 - 2 * (k + 0.5) / 40); ph = 2.4 * k
            d = Vector((math.sin(th) * math.cos(ph), math.sin(th) * math.sin(ph), math.cos(th)))
            o = center + d * 8
            got = idx.raycast(o, -d)
            want = ref.ray_cast(o, -d)
            self.assertEqual(got is None, want[0] is None, k)
            if got is None: continue
            self.assertLess((got.location - want[0]).length, 1e-4, k)
            self.assertAlmostEqual(got.distance, want[3], places=4)
            self.assertAlmostEqual(abs(got.normal.dot(want[1].normalized())), 1.0, places=4)
            self.assertAlmostEqual(got.normal.length, 1.0, places=5)
        # nearest point under non-uniform scale must be the true world-space nearest point
        for k in range(30):
            q = center + Vector((math.cos(k) * 3, math.sin(k * 1.3) * 3, math.cos(k * 0.7) * 2))
            got = idx.nearest(q)
            want = ref.find_nearest(q)
            self.assertAlmostEqual(got.distance, want[3], places=4)

    def test_modifier_geometry_is_used(self):
        obj = self.fixture('disconnected_islands', 'src_mod')
        obj.modifiers.new('sub', 'SUBSURF').levels = 2
        bpy.context.view_layer.update()
        idx = self.index([obj])
        d = Vector((1, 1, 1)).normalized()
        hit = idx.raycast(d * 10, -d)                  # toward the first cube's corner
        self.assertLess(hit.location.length, math.sqrt(3) - 0.1)       # rounded corner, not the base cube's
        self.assertLess((hit.location - reference_bvh(obj).ray_cast(d * 10, -d)[0]).length, 1e-4)

    def test_backface_skip_and_face_info(self):
        sphere = self.fixture('sphere', 'src_ball')
        idx = self.index([sphere])
        # from the centre outward every hit is a back face (normals point outward, along the ray)
        plain = idx.raycast((0, 0, 0), (0, 0, 1))
        self.assertIsNotNone(plain)
        self.assertGreater(plain.normal.dot(Vector((0, 0, 1))), 0)
        self.assertIsNone(idx.raycast((0, 0, 0), (0, 0, 1), ignore_backface=True))
        # from outside the first hit faces the ray and is kept
        front = idx.raycast((0, 0, 5), (0, 0, -1), ignore_backface=True)
        self.assertLess(front.normal.dot(Vector((0, 0, -1))), 0)
        info = idx.face_info(front)
        self.assertGreaterEqual(len(info['vertices']), 3)
        self.assertEqual(len(info['edges']), len(info['vertices']))
        self.assertAlmostEqual(abs(info['normal'].dot(front.normal)), 1.0, places=4)


class TestCacheInvalidation(Scene):
    def test_reuse_then_every_kind_of_change(self):
        obj = self.fixture('sphere', 'src_cache')
        c = self.cache
        idx = self.index([obj])
        self.assertEqual(c.stats['builds'], 1)
        idx.refresh()
        self.assertEqual((c.stats['builds'], c.stats['hits']), (1, 1))            # reused

        def top(i):
            return i.raycast((0, 0, 10), (0, 0, -1)).location.z

        # 1. mesh edit (move every vertex up by 1)
        for v in obj.data.vertices: v.co.z += 1.0
        obj.data.update()
        self.assertAlmostEqual(top(idx.refresh()), 2.0, places=3)
        self.assertEqual(c.stats['builds'], 2)
        # 2. transform: no rebuild, result follows the matrix
        obj.location.z = 3.0
        bpy.context.view_layer.update()
        self.assertAlmostEqual(top(idx.refresh()), 5.0, places=3)
        self.assertEqual(c.stats['builds'], 2)
        # 3. modifier added, 4. modifier setting changed
        mod = obj.modifiers.new('disp', 'DISPLACE'); mod.mid_level = 0.0; mod.strength = 0.5
        self.assertAlmostEqual(top(idx.refresh()), 5.5, places=2)
        mod.strength = 1.0
        self.assertAlmostEqual(top(idx.refresh()), 6.0, places=2)
        self.assertEqual(c.stats['builds'], 4)
        # 5. data block swapped
        other = bpy.data.meshes.new('src_cache_other'); other.from_pydata(
            [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
        old = obj.data
        obj.data = other
        obj.modifiers.remove(mod)
        self.assertAlmostEqual(top(idx.refresh()), 3.0, places=3)
        obj.data = old
        bpy.data.meshes.remove(other)
        # 6. hidden: dropped from a context-built index
        S = sq()
        ctx_idx = S.SourceIndex.from_context(source_filter=S.SourceFilter('OBJECT', 'src_cache'), cache=c)
        self.assertEqual([o.name for o in ctx_idx.objects], ['src_cache'])
        obj.hide_viewport = True
        self.assertEqual(ctx_idx.refresh().objects, [])
        self.assertEqual(idx.refresh().objects, [])
        obj.hide_viewport = False
        # 7. deleted: dropped, and its cache entry pruned
        remove_object(obj)
        self.assertEqual(idx.refresh().objects, [])
        self.assertNotIn('src_cache', c._entries)

    def test_undo_keeps_unchanged_sources_and_drops_replaced_data(self):
        """Blender's undo / redo: a source whose data block is unchanged keeps its BVH (rebuilding every
        source on each undo froze dense scenes); one whose data block was replaced is rebuilt."""
        S = sq()
        a = self.fixture('sphere', 'src_undo_a')
        b = self.fixture('sphere', 'src_undo_b')
        S.SourceIndex([a, b], cache=S.CACHE)
        ga = S.CACHE._entries['src_undo_a']
        b.data = b.data.copy()                           # (what undo does to a data block it changes)
        S._on_undo()
        self.assertIs(S.CACHE._entries.get('src_undo_a'), ga)
        self.assertNotIn('src_undo_b', S.CACHE._entries)
        self.assertGreater(S.CACHE.generation('src_undo_b'), 0)
        # the stale entry is never handed out: a lookup builds it again from the new data
        e = S.CACHE.get(b, bpy.context.evaluated_depsgraph_get())
        self.assertEqual(e.data_ptr, b.data.as_pointer())

    def test_edit_mode_undo_ignores_reported_source_updates(self):
        """After an Edit Mode undo / redo step Blender reports every object as updated; only the meshes in
        Edit Mode can have changed, so the sources are not checked again (~50 ms per million vertices).
        A step that leaves Edit Mode, or a change after the step, is noted as before."""
        S = sq()
        c = self.cache
        src = self.fixture('sphere', 'src_eu')
        tgt = self.fixture('sphere', 'tgt_eu')
        S.SourceIndex([src], cache=c)

        class Update:
            def __init__(self, idb): self.id, self.is_updated_geometry = idb, True

        class Depsgraph:
            def __init__(self, *ids): self.updates = [Update(i) for i in ids]

        for o in bpy.context.view_layer.objects: o.select_set(False)
        tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            S._on_undo_pre(); S._on_undo()               # Edit Mode before and after: an Edit Mode step
            self.assertTrue(c._edit_undo)
            c.note_depsgraph(Depsgraph(src, src.data, tgt))
            self.assertNotIn('src_eu', c._dirty)
            self.assertIn('tgt_eu', c._dirty)
            S._end_edit_undo()                           # (the timer after the step)
            c.note_depsgraph(Depsgraph(src))
            self.assertIn('src_eu', c._dirty)            # a change after the step is noted
            S._on_undo_pre()
            bpy.ops.object.mode_set(mode='OBJECT')       # the step left Edit Mode
            S._on_undo()
            self.assertFalse(c._edit_undo)
        finally:
            if bpy.app.timers.is_registered(S._end_edit_undo): bpy.app.timers.unregister(S._end_edit_undo)
            S._end_edit_undo()
            if bpy.context.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')

    def test_reset_handler_and_uninstall(self):
        S = sq()
        obj = self.fixture('sphere', 'src_reset')
        S.SourceIndex([obj], cache=S.CACHE)
        self.assertTrue(S.CACHE._entries)
        S._on_reset()                                    # what load_post calls
        self.assertEqual(S.CACHE._entries, {})
        S.CACHE.uninstall()
        self.assertFalse(S.CACHE.is_installed())
        # handlers stay while another cache (this test's) is installed ...
        self.assertIn(S._on_depsgraph_update, bpy.app.handlers.depsgraph_update_post)
        # ... and add-on unregister removes all of them
        S.uninstall_all()
        for lst in (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.undo_post,
                    bpy.app.handlers.redo_post, bpy.app.handlers.load_post):
            self.assertNotIn(S._on_depsgraph_update, lst)
            self.assertNotIn(S._on_reset, lst)
            self.assertNotIn(S._on_undo, lst)
        self.cache.install()                             # tearDown uninstalls it again


class TestSourcesNeverModified(Scene):
    def test_build_and_query_leave_sources_untouched(self):
        objs = [self.fixture('sphere', 'src_untouched_a', Matrix.Diagonal((1, 2, 3, 1))),
                self.fixture('hard_surface', 'src_untouched_b', Matrix.Translation((4, 0, 0)))]
        objs[1].modifiers.new('bevel', 'BEVEL')
        bpy.context.view_layer.update()
        before = [bl_mesh.fingerprint(o) for o in objs]
        idx = self.index(objs)
        for k in range(20):
            idx.raycast((k * 0.2, 0, 10), (0, 0, -1))
            hit = idx.nearest((k * 0.2, 1, 1))
            idx.face_info(hit)
        idx.refresh()
        self.assertEqual([bl_mesh.fingerprint(o) for o in objs], before)


class TestSharedBVH(Scene):
    def test_answers_like_a_world_space_bvh(self):
        turn = Matrix.Rotation(0.7, 4, Vector((1, 2, 3)).normalized())
        cases = {
            'identity': Matrix.Identity(4),
            'similar': Matrix.Translation((1, -2, 0.5)) @ turn @ Matrix.Scale(2.5, 4),
            'mirrored': Matrix.Translation((1, 0, 0)) @ turn @ Matrix.Scale(-1, 4, (1, 0, 0)),
        }
        contour = rf_headless.module('geometry.contour_ops')
        for name, m in cases.items():
            obj = self.fixture('sphere', 'src_shared_' + name, m)
            V, T = contour.mesh_arrays(obj.data, m)
            ref = BVHTree.FromPolygons(V.tolist(), T.tolist(), all_triangles=True)
            got = sq().shared_bvh([obj], cache=self.cache)
            centre, size = m.translation, m.to_scale().length
            for k in range(12):
                d = Vector((math.cos(k * 1.3), math.sin(k * 1.3), math.cos(k * 0.7))).normalized()
                for a, b in ((got.ray_cast(centre + d * size * 3, -d), ref.ray_cast(centre + d * size * 3, -d)),
                             (got.find_nearest(centre + d * size), ref.find_nearest(centre + d * size))):
                    self.assertLess((a[0] - b[0]).length, 1e-3, name)
                    self.assertGreater(a[1].dot(b[1]), 0.9, name)
                    self.assertAlmostEqual(a[3], b[3], places=3, msg=name)
            self.assertIsNone(got.find_nearest(centre + Vector((size * 9, 0, 0)), size)[0])

    def test_nearest_of_two_sources_and_non_uniform_scale(self):
        a = self.fixture('sphere', 'src_pair_a')
        b = self.fixture('sphere', 'src_pair_b', Matrix.Translation((5, 0, 0)))
        got = sq().shared_bvh([a, b], cache=self.cache)
        self.assertAlmostEqual(got.ray_cast(Vector((10, 0, 0)), Vector((-1, 0, 0)))[0].x, 6.0, places=2)
        self.assertAlmostEqual(got.find_nearest(Vector((-3, 0, 0)))[0].x, -1.0, places=2)
        c = self.fixture('sphere', 'src_squashed', Matrix.Scale(2, 4, (0, 0, 1)))
        self.assertIsNone(sq().shared_bvh([a, c], cache=self.cache))


if __name__ == '__main__':
    unittest.main()
