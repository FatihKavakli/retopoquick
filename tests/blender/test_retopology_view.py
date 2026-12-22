"""B: Retopology View (ui/retopology_view.py): what it changes on the objects, and that it puts it back.

The 3D View part (shading, the Retopology overlay) needs a window: checked by the G test
gui_retopology_view.py.
"""

import unittest

import bpy
import bmesh

from tests.blender import rf_headless


def rv():
    return rf_headless.module('ui.retopology_view')


def mesh_object(name, loc):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    o = bpy.data.objects.new(name, me); o.location = loc
    bpy.context.scene.collection.objects.link(o)
    return o


class TestRetopologyView(unittest.TestCase):
    def setUp(self):
        self._active = bpy.context.view_layer.objects.active
        self._colors = {o.name: tuple(o.color) for o in bpy.data.objects}
        self.src = mesh_object('rv_source', (0, 0, 0))
        self.tgt = mesh_object('rv_target', (3, 0, 0))
        self.src.color = (0.3, 0.6, 0.9, 1.0)
        self.tgt.color = (0.2, 0.2, 0.2, 1.0)
        self.tgt.show_in_front = False
        bpy.context.view_layer.objects.active = self.tgt
        bpy.context.view_layer.update()
        scene = bpy.context.scene
        if rv().KEY in scene: del scene[rv().KEY]

    def tearDown(self):
        scene = bpy.context.scene
        if rv().KEY in scene: rv().turn_off(bpy.context)
        for o in (self.src, self.tgt): bpy.data.objects.remove(o, do_unlink=True)
        for o in bpy.data.objects:                       # (the other tests' objects as they were)
            if o.name in self._colors: o.color = self._colors[o.name]
        if self._active is not None and self._active.name in bpy.data.objects:
            bpy.context.view_layer.objects.active = self._active

    def test_on_sets_the_colors_off_puts_them_back(self):
        R = rv()
        R.turn_on(bpy.context)
        self.assertTrue(R.is_on(bpy.context.scene))
        self.assertTrue(all(abs(a - b) < 1e-4 for a, b in zip(self.tgt.color, R.target_color())))
        self.assertFalse(self.tgt.show_in_front)
        self.assertTrue(all(abs(a - b) < 1e-4 for a, b in zip(self.src.color, R.DARK)))
        R.turn_off(bpy.context)
        self.assertFalse(R.is_on(bpy.context.scene))
        self.assertTrue(all(abs(a - b) < 1e-4 for a, b in zip(self.src.color, (0.3, 0.6, 0.9, 1.0))))
        self.assertTrue(all(abs(a - b) < 1e-4 for a, b in zip(self.tgt.color, (0.2, 0.2, 0.2, 1.0))))
        self.assertFalse(self.tgt.show_in_front)

    def test_surface_snapping_on_then_put_back(self):
        R, ts = rv(), bpy.context.scene.tool_settings
        ts.use_snap, ts.snap_elements, ts.use_snap_self, ts.use_snap_rotate = False, {'INCREMENT'}, True, False
        R.turn_on(bpy.context)
        self.assertTrue(ts.use_snap)
        self.assertEqual(set(ts.snap_elements), {'FACE_NEAREST'})
        self.assertFalse(ts.use_snap_self)
        self.assertTrue(ts.use_snap_rotate)
        R.turn_off(bpy.context)
        self.assertFalse(ts.use_snap)
        self.assertEqual(set(ts.snap_elements), {'INCREMENT'})
        self.assertTrue(ts.use_snap_self)
        self.assertFalse(ts.use_snap_rotate)

    def test_a_value_the_user_changed_meanwhile_is_kept(self):
        R = rv()
        R.turn_on(bpy.context)
        self.src.color = (1.0, 0.0, 0.0, 1.0)            # (the user picks another color while it is on)
        R.turn_off(bpy.context)
        self.assertTrue(all(abs(a - b) < 1e-4 for a, b in zip(self.src.color, (1.0, 0.0, 0.0, 1.0))))
        self.assertTrue(all(abs(a - b) < 1e-4 for a, b in zip(self.tgt.color, (0.2, 0.2, 0.2, 1.0))))

    def test_the_operator_toggles(self):
        R = rv()
        R.register() if not hasattr(bpy.types, 'RETOPOQUICK_OT_retopology_view') else None
        scene = bpy.context.scene
        try:
            # outside Edit Mode it only arms (it shows in Edit Mode); pressed again it is off
            bpy.ops.retopoquick.retopology_view()
            self.assertFalse(R.is_on(scene)); self.assertIn(R.PAUSED, scene)
            bpy.ops.retopoquick.retopology_view()
            self.assertFalse(R.is_on(scene)); self.assertNotIn(R.PAUSED, scene)
            # in Edit Mode it turns on and off at once
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.retopoquick.retopology_view()
            self.assertTrue(R.is_on(scene))
            bpy.ops.retopoquick.retopology_view()
            self.assertFalse(R.is_on(scene))
        finally:
            if bpy.context.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
            if R.PAUSED in scene: del scene[R.PAUSED]
            R.unregister()


class TestDiagnosticsHandler(unittest.TestCase):
    def test_without_a_window(self):
        """While a file loads and in timers the context has no edit_object: no error, edits still seen."""
        D = rf_headless.module('ui.topology_diagnostics')
        ob = mesh_object('diag_target', (0, 0, 0))
        bpy.context.view_layer.objects.active = ob
        seen = []

        def handler(scene, depsgraph):
            with bpy.context.temp_override(window=None):
                seen.append(hasattr(bpy.context, 'edit_object'))
                D._on_depsgraph(scene, depsgraph)

        bpy.app.handlers.depsgraph_update_post.append(handler)
        try:
            bpy.context.view_layer.update()
            D._dirty[0] = False
            ob.data.update_tag()
            bpy.context.view_layer.update()
            self.assertFalse(D._dirty[0], 'not in Edit Mode')
            bpy.ops.object.mode_set(mode='EDIT')
            D._dirty[0] = False
            bmesh.update_edit_mesh(ob.data)
            bpy.context.view_layer.update()
            self.assertTrue(D._dirty[0])
            self.assertNotIn(True, seen)
        finally:
            bpy.app.handlers.depsgraph_update_post.remove(handler)
            if bpy.context.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
            bpy.data.meshes.remove(ob.data)


if __name__ == '__main__':
    unittest.main()
