"""B: Edit Mode session state capture / restore (M04), in background mode.

The oracle (`user_state`) reads Blender properties directly, independently of the add-on's
BlenderSettings getters, so a bug in a getter cannot hide a bug in the matching setter.
"""

import math
import unittest

import bpy
from mathutils import Matrix

from tests.blender import rf_headless
from tests.fixtures.generate import build_fixture, remove_object


def bs_cls():
    return rf_headless.module('addon_common.common.blender').BlenderSettings


def view3d():
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    return area, area.spaces[0]


def make_active(obj):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def user_state(obj):
    ts = bpy.context.scene.tool_settings
    _, sp = view3d()
    ov, sh = sp.overlay, sp.shading
    r = lambda v: round(v, 6)
    return {
        'select_mode': tuple(ts.mesh_select_mode),
        'use_snap': ts.use_snap, 'snap_base': sorted(ts.snap_elements_base),
        'snap_individual': sorted(ts.snap_elements_individual), 'snap_target': ts.snap_target,
        'snap_backface': ts.use_snap_backface_culling, 'snap_steps': ts.snap_face_nearest_steps,
        'automerge': ts.use_mesh_automerge, 'automerge_split': ts.use_mesh_automerge_and_split,
        'automerge_threshold': r(ts.double_threshold),
        'retopo': ov.show_retopology, 'retopo_offset': r(ov.retopology_offset),
        'fade': ov.show_fade_inactive, 'fade_alpha': r(ov.fade_inactive_alpha),
        'face_orientation': ov.show_face_orientation, 'crease': ov.show_edge_crease,
        'seams': ov.show_edge_seams, 'wireframes': ov.show_wireframes,
        'overlays': ov.show_overlays,
        'shading': (sh.type, sh.show_xray, sh.show_backface_culling, sh.show_shadows, sh.show_cavity),
        'clip': (r(sp.clip_start), r(sp.clip_end)),
        'obj': (obj.show_wire, obj.show_all_edges, obj.show_in_front, obj.hide_viewport, obj.hide_render),
        'active': bpy.context.view_layer.objects.active.name if bpy.context.view_layer.objects.active else None,
        'selected': sorted(o.name for o in bpy.context.view_layer.objects if o.select_get()),
        'scene_scale': r(bpy.context.scene.unit_settings.scale_length),
    }


def set_user_settings(obj):
    """Non-default 'user' settings that the session must give back exactly."""
    ts = bpy.context.scene.tool_settings
    _, sp = view3d()
    ts.mesh_select_mode = (False, True, True)
    ts.use_snap = True
    # note: base and individual snap elements are mutually exclusive in Blender (setting one
    # clears the other), so a user state has one or the other
    ts.snap_elements_base = {'VERTEX', 'EDGE'}
    ts.snap_target = 'ACTIVE'
    ts.use_snap_backface_culling = True
    ts.snap_face_nearest_steps = 3
    ts.use_mesh_automerge = True
    ts.use_mesh_automerge_and_split = True
    ts.double_threshold = 0.005
    sp.overlay.show_retopology = True
    sp.overlay.retopology_offset = 0.2
    sp.overlay.show_fade_inactive = True
    sp.overlay.fade_inactive_alpha = 0.7
    sp.overlay.show_face_orientation = True
    sp.overlay.show_edge_crease = False
    sp.overlay.show_wireframes = True
    sp.shading.show_xray = True
    sp.clip_start, sp.clip_end = 0.05, 500.0
    obj.show_wire = True
    obj.show_in_front = True
    obj.hide_render = True


def scramble(obj, space=None):
    """Change everything, as RetopoFlow, its tools or the user would during a session (in `space`)."""
    ts = bpy.context.scene.tool_settings
    sp = space or view3d()[1]
    ts.mesh_select_mode = (True, False, False)
    ts.use_snap = False
    ts.snap_elements_individual = {'FACE_NEAREST'}       # clears the user's base elements
    ts.snap_target = 'CLOSEST'
    ts.use_snap_backface_culling = False
    ts.snap_face_nearest_steps = 1
    ts.use_mesh_automerge = False
    ts.use_mesh_automerge_and_split = False
    ts.double_threshold = 0.0001
    sp.overlay.show_retopology = False
    sp.overlay.retopology_offset = 0.01
    sp.overlay.show_fade_inactive = False
    sp.overlay.fade_inactive_alpha = 0.1
    sp.overlay.show_face_orientation = False
    sp.overlay.show_edge_crease = True
    sp.overlay.show_wireframes = False
    sp.overlay.show_overlays = False
    sp.shading.show_xray = False
    sp.shading.type = 'WIREFRAME'
    sp.clip_start, sp.clip_end = 1.0, 10.0
    obj.show_wire = False
    obj.show_in_front = False
    obj.hide_viewport = True
    obj.hide_render = False
    bpy.context.scene.unit_settings.scale_length = 3.0


class SessionTestCase(unittest.TestCase):
    def setUp(self):
        self.BS = bs_cls()
        self.obj = build_fixture('quad_plane', obj_name='session_target')
        make_active(self.obj)
        self.default_state = user_state(self.obj)
        set_user_settings(self.obj)
        self.prefs_before = (bpy.context.preferences.system.viewport_aa,
                             bpy.context.preferences.edit.use_enter_edit_mode)
        self.BS.storerestore_init()
        self.BS.bind_session(bpy.context)
        self.BS._storerestore.store_all()

    def tearDown(self):
        self.BS.unbind_session()
        if bpy.data.objects.get('session_target'):
            remove_object(self.obj)
        # put shared screen/scene settings back to factory values for other tests
        ts = bpy.context.scene.tool_settings
        _, sp = view3d()
        ts.mesh_select_mode = (True, False, False)
        ts.use_snap = False
        ts.use_mesh_automerge = False
        sp.overlay.show_overlays = True
        sp.shading.type = 'SOLID'
        bpy.context.scene.unit_settings.scale_length = 1.0


class TestSessionRestore(SessionTestCase):
    def test_every_state_restored_exactly(self):
        before = user_state(self.obj)
        scramble(self.obj)
        self.assertNotEqual(user_state(self.obj), before)
        report = self.BS._storerestore.restore_all()
        self.assertEqual(report['failed'], {})
        self.assertEqual(user_state(self.obj), before)

    def test_repeated_cycles(self):
        before = user_state(self.obj)
        for _ in range(5):
            self.BS.storerestore_init()
            self.BS.bind_session(bpy.context)
            self.BS._storerestore.store_all()
            scramble(self.obj)
            self.assertEqual(self.BS._storerestore.restore_all()['failed'], {})
            self.assertEqual(user_state(self.obj), before)

    def test_nothing_written_when_nothing_changed(self):
        report = self.BS._storerestore.restore_all()
        self.assertEqual(report['restored'], [])
        self.assertEqual(report['failed'], {})

    def test_user_preferences_never_changed(self):
        scramble(self.obj)
        self.BS.viewaa_simplify()          # RF3 used to write Preferences > Viewport > Anti-Aliasing
        self.BS._storerestore.restore_all()
        self.assertEqual((bpy.context.preferences.system.viewport_aa,
                          bpy.context.preferences.edit.use_enter_edit_mode), self.prefs_before)
        self.assertNotIn('viewaa', self.BS._storerestore._bindings)


class TestSessionRobustness(SessionTestCase):
    def test_deleted_object_is_skipped_others_restored(self):
        before = user_state(self.obj)
        scramble(self.obj)
        remove_object(self.obj)
        report = self.BS._storerestore.restore_all()
        self.assertIn('edit object display', report['failed'])
        self.assertIn('object active', report['failed'])
        ts = bpy.context.scene.tool_settings
        self.assertEqual(tuple(ts.mesh_select_mode), before['select_mode'])
        self.assertTrue(ts.use_mesh_automerge)
        self.assertEqual(view3d()[1].overlay.show_retopology, before['retopo'])

    def test_closed_area_is_skipped_and_nothing_written_elsewhere(self):
        scramble(self.obj)
        self.BS._bound_area_ptr = 1          # the session's 3D View no longer exists
        report = self.BS._storerestore.restore_all()
        viewport_keys = {'shading type', 'shading xray', 'overlays', 'retopology overlay',
                         'fade inactive', 'mesh overlays', 'clip distances'}
        self.assertTrue(viewport_keys <= set(report['failed']), report['failed'])
        _, sp = view3d()
        self.assertFalse(sp.overlay.show_retopology)          # open 3D View left as it was
        self.assertEqual(sp.shading.type, 'WIREFRAME')
        self.assertTrue(bpy.context.scene.tool_settings.use_mesh_automerge)   # scene keys still restored

    def test_new_objects_left_alone(self):
        new = build_fixture('cylinder', obj_name='created_during_session')
        try:
            new.hide_viewport = False
            new.select_set(True)
            self.BS._storerestore.restore_all()
            self.assertFalse(new.hide_viewport)              # RF3 used to hide objects created in-session
            self.assertTrue(new.select_get())
        finally:
            remove_object(new)

    def test_object_outside_view_layer_does_not_abort(self):
        other = bpy.data.scenes.new('other_scene')
        me = bpy.data.meshes.new('elsewhere')
        o = bpy.data.objects.new('elsewhere', me)
        other.collection.objects.link(o)
        try:
            self.BS._storerestore.store_all(only_new=False)
            scramble(self.obj)
            report = self.BS._storerestore.restore_all()
            self.assertEqual(report['failed'], {})
        finally:
            bpy.data.objects.remove(o); bpy.data.meshes.remove(me); bpy.data.scenes.remove(other)

    def test_active_object_restore_keeps_it_unselected(self):
        self.obj.select_set(False)
        self.BS._storerestore.store_all(only_new=False)
        other = build_fixture('sphere', obj_name='other_active')
        try:
            make_active(other)
            self.BS._storerestore.restore_all()
            self.assertIs(bpy.context.view_layer.objects.active, self.obj)
            self.assertFalse(self.obj.select_get())
        finally:
            remove_object(other)

    def test_storage_survives_json(self):
        """Stored values go through the .blend text block (crash recovery) as JSON."""
        import json
        storage = json.loads(json.dumps(self.BS._storerestore._storage, default=list))
        scramble(self.obj)
        bs = self.BS
        bs.storerestore_init(init_storage=storage)
        bs.bind_session(bpy.context)
        report = bs._storerestore.restore_all()
        self.assertEqual(report['failed'], {})
        self.assertEqual(tuple(bpy.context.scene.tool_settings.mesh_select_mode), (False, True, True))
        self.assertEqual(sorted(bpy.context.scene.tool_settings.snap_elements_base), ['EDGE', 'VERTEX'])


class TestNormalizeRestore(unittest.TestCase):
    """Unit-box normalization writes matrix_world of sources and target; restore must be exact."""

    def test_exact_matrices_and_no_double_scaling(self):
        norm = rf_headless.module('retopoflow.rf.rf_normalize').RetopoFlow_Normalize
        parent = build_fixture('sphere', obj_name='norm_parent')
        child = build_fixture('cylinder', obj_name='norm_child')
        child.parent = parent
        parent.matrix_world = (Matrix.Translation((1, 2, 3)) @ Matrix.Rotation(0.7, 4, 'Y')
                               @ Matrix.Diagonal((1.0, 2.5, 0.4, 1.0)))
        child.matrix_world = Matrix.Translation((-2, 0.5, 1)) @ Matrix.Rotation(1.1, 4, 'X')
        bpy.context.view_layer.update()
        try:
            objs = [parent, child]
            stored = norm._store_matrices(objs)
            child_world = child.matrix_world.copy()
            # apply: only top-level objects are scaled; the child follows its parent once
            top = norm._top_level_objects(objs)
            self.assertEqual([o.name for o in top], ['norm_parent'])
            M = Matrix.Scale(7.0, 4)
            for o in top:
                o.matrix_world = M @ o.matrix_world
            bpy.context.view_layer.update()
            expected_child = M @ child_world
            for a, b in zip(child.matrix_world, expected_child):
                for x, y in zip(a, b):
                    self.assertAlmostEqual(x, y, places=4)
            # restore: exact original world matrices
            norm._restore_matrices(stored)
            bpy.context.view_layer.update()
            for o in objs:
                got = [x for row in o.matrix_world for x in row]
                for x, y in zip(got, stored[o.name]):
                    self.assertTrue(math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-6), (o.name, got, stored[o.name]))
        finally:
            remove_object(child)
            remove_object(parent)


if __name__ == '__main__':
    unittest.main()
