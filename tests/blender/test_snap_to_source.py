"""B: Snap to Source (operators.RETOPOQUICK_OT_helper_snap_to_source) and the SourceIndex transform cache
following a source that was rotated after the index was built."""

import math
import unittest

import bpy
import bmesh
from mathutils import Matrix, Vector

from tests.blender import rf_headless


def ops():
    return rf_headless.module('operators')


def sphere(name, radius, loc=(0, 0, 0)):
    '''A UV sphere object linked to the scene.'''
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=radius)
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    o = bpy.data.objects.new(name, me); o.location = loc
    bpy.context.scene.collection.objects.link(o)
    return o


class TestSnapToSource(unittest.TestCase):
    '''A target sphere of radius 1.5 around a source sphere of radius 1: snapped vertices land on radius 1.'''

    def setUp(self):
        O = ops()
        self.hidden = [o for o in bpy.context.view_layer.objects if o.visible_get()]
        for o in self.hidden: o.hide_set(True)
        if not hasattr(bpy.types, 'RETOPOQUICK_OT_helper_snap_to_source'):
            bpy.utils.register_class(O.RETOPOQUICK_OT_helper_snap_to_source)
        self.src = sphere('sts_source', 1.0)
        self.tgt = sphere('sts_target', 1.5)
        self.tgt.scale = (2.0, 2.0, 2.0)
        self.tgt.data.transform(Matrix.Scale(0.5, 4))
        for o in bpy.context.view_layer.objects: o.select_set(False)
        bpy.context.view_layer.objects.active = self.tgt
        self.tgt.select_set(True)
        bpy.ops.object.mode_set(mode='EDIT')

    def tearDown(self):
        if bpy.context.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
        for o in (self.src, self.tgt): bpy.data.objects.remove(o, do_unlink=True)
        for o in self.hidden: o.hide_set(False)

    def radii(self, only_selected=None):
        '''World-space distances of the target vertices from the origin (Object Mode data).'''
        bpy.ops.object.mode_set(mode='OBJECT')
        M = self.tgt.matrix_world
        r = [(M @ v.co).length for v in self.tgt.data.vertices if only_selected is None or v.select == only_selected]
        bpy.ops.object.mode_set(mode='EDIT')
        return r

    def test_snap_all_puts_every_vertex_on_the_source(self):
        bpy.ops.mesh.select_all(action='DESELECT')
        self.assertEqual(bpy.ops.retopoquick.helper_snap_to_source(selected_only=False), {'FINISHED'})
        self.assertTrue(all(abs(r - 1.0) < 0.02 for r in self.radii()))

    def test_selected_only_leaves_the_others(self):
        bm = bmesh.from_edit_mesh(self.tgt.data)
        for v in bm.verts: v.select = v.co.z > 0
        bm.select_flush(True); bmesh.update_edit_mesh(self.tgt.data)
        bpy.ops.retopoquick.helper_snap_to_source(selected_only=True)
        self.assertTrue(all(abs(r - 1.0) < 0.02 for r in self.radii(only_selected=True)))
        self.assertTrue(all(abs(r - 1.5) < 1e-4 for r in self.radii(only_selected=False)))

    def test_rotated_source_after_index_built(self):
        SQ = rf_headless.module('geometry.source_query')
        bpy.ops.object.mode_set(mode='OBJECT')
        self.src.location = (3, 0, 0)
        bpy.context.view_layer.update()
        index = SQ.SourceIndex([self.src], context=bpy.context)
        p = Vector((3, 0, 2))
        self.assertAlmostEqual(index.nearest(p).location.z, 1.0, delta=0.02)
        self.src.rotation_euler = (0, 0, math.pi / 2)
        self.src.location = (0, 3, 0)
        bpy.context.view_layer.update()
        hit = index.nearest(Vector((0, 3, 2)))
        self.assertAlmostEqual((hit.location - Vector((0, 3, 1))).length, 0.0, delta=0.02)
        bpy.ops.object.mode_set(mode='EDIT')


if __name__ == '__main__':
    unittest.main()
