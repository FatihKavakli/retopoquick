"""B: mesh I/O ownership (rfmesh/mesh_io.py) and deferred Mirror modifier (M03)."""

import copy
import unittest

import bpy

from tests.blender import bl_mesh, rf_headless
from tests.fixtures.generate import build_fixture, remove_object


def mesh_io():
    return rf_headless.module('retopoflow.rfmesh.mesh_io')


def make_active(obj):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def invalid_object(name='invalid'):
    me = bpy.data.meshes.new(name)
    # the second face duplicates the first: Mesh.validate() removes it
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3), (0, 1, 2, 3)])
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


class TestMeshIORead(unittest.TestCase):
    def test_read_valid_mesh_untouched_and_complete(self):
        obj = build_fixture('sphere')
        try:
            before = bl_mesh.fingerprint(obj)
            n_meshes = len(bpy.data.meshes)
            bme, repaired = mesh_io().bmesh_from_object(obj)
            try:
                self.assertFalse(repaired)
                self.assertEqual((len(bme.verts), len(bme.faces)), (len(obj.data.vertices), len(obj.data.polygons)))
            finally:
                bme.free()
            self.assertEqual(bl_mesh.fingerprint(obj), before)
            self.assertEqual(len(bpy.data.meshes), n_meshes, 'temporary repair copy leaked')
        finally:
            remove_object(obj)

    def test_read_invalid_mesh_repairs_copy_only(self):
        obj = invalid_object()
        try:
            faces_before = len(obj.data.polygons)
            n_meshes = len(bpy.data.meshes)
            bme, repaired = mesh_io().bmesh_from_object(obj)
            try:
                self.assertTrue(repaired)
                self.assertEqual(len(bme.faces), 1)                 # BMesh is built from the repaired copy
            finally:
                bme.free()
            self.assertEqual(len(obj.data.polygons), faces_before)  # user's mesh untouched
            self.assertEqual(len(bpy.data.meshes), n_meshes)
        finally:
            remove_object(obj)

    def test_read_deformed_does_not_touch_object(self):
        obj = build_fixture('cylinder')
        mod = obj.modifiers.new('sub', 'SUBSURF')
        mod.levels = 1
        try:
            before = bl_mesh.fingerprint(obj)
            bme, _ = mesh_io().bmesh_from_object(obj, deform=True)
            try:
                self.assertGreater(len(bme.faces), len(obj.data.polygons))   # evaluated data used
            finally:
                bme.free()
            self.assertEqual(bl_mesh.fingerprint(obj), before)
        finally:
            remove_object(obj)


class TestMeshIOWrite(unittest.TestCase):
    def test_write_keeps_datablock_identity_and_sharing(self):
        a = build_fixture('quad_plane', obj_name='io_a')
        b = bpy.data.objects.new('io_b', a.data)
        bpy.context.scene.collection.objects.link(b)
        try:
            mesh, name = a.data, a.data.name
            bme, _ = mesh_io().bmesh_from_object(a)
            bme.verts.ensure_lookup_table()
            bme.verts[0].co.z = 0.5
            mesh_io().write_bmesh_to_object(bme, a)
            bme.free()
            self.assertIs(a.data, mesh)
            self.assertEqual(a.data.name, name)
            self.assertIs(b.data, mesh)
            self.assertAlmostEqual(b.data.vertices[0].co.z, 0.5)
            self.assertEqual(bl_mesh.report(a).problems(), [])
        finally:
            bpy.data.objects.remove(b, do_unlink=True)
            remove_object(a)

    def test_write_preserves_selection(self):
        a = build_fixture('quad_plane', obj_name='io_sel')
        try:
            bme, _ = mesh_io().bmesh_from_object(a)
            bme.verts.ensure_lookup_table()
            for v in bme.verts:
                v.select = False
            bme.verts[7].select = True
            mesh_io().write_bmesh_to_object(bme, a)
            bme.free()
            sel = [v.index for v in a.data.vertices if v.select]
            self.assertEqual(sel, [7])
        finally:
            remove_object(a)


class TestDeferredMirror(unittest.TestCase):
    def setUp(self):
        self.rfmesh = rf_headless.module('retopoflow.rfmesh.rfmesh')
        self.obj = build_fixture('quad_plane', obj_name='mirror_target')
        make_active(self.obj)

    def tearDown(self):
        remove_object(self.obj)

    def mirrors(self):
        return [m for m in self.obj.modifiers if m.type == 'MIRROR']

    def test_enabling_symmetry_creates_modifier_with_axis(self):
        t = self.rfmesh.RFTarget.new(self.obj, 1.0)
        self.assertEqual(self.mirrors(), [])
        t.enable_symmetry('x')
        mods = self.mirrors()
        self.assertEqual(len(mods), 1)
        self.assertEqual(tuple(mods[0].use_axis), (True, False, False))
        self.assertTrue(t.has_symmetry('x'))
        t.disable_symmetry('x')                    # the modifier stays, with the axis off
        self.assertEqual(tuple(self.mirrors()[0].use_axis), (False, False, False))

    def test_commit_without_symmetry_adds_nothing(self):
        t = self.rfmesh.RFTarget.new(self.obj, 1.0)
        t.dirty(); t.clean()
        self.assertEqual([m.type for m in self.obj.modifiers], [])

    def test_existing_user_mirror_is_reused(self):
        m = self.obj.modifiers.new('UserMirror', 'MIRROR')
        m.use_axis = (False, True, False)
        t = self.rfmesh.RFTarget.new(self.obj, 1.0)
        self.assertEqual(t.mirror_mod.xyz, {'y'})
        self.assertEqual(len(self.mirrors()), 1)

    def test_undo_snapshot_rebinds_to_created_modifier(self):
        """A snapshot taken before symmetry was enabled turns the axis off again when restored."""
        t = self.rfmesh.RFTarget.new(self.obj, 1.0)
        snap = copy.deepcopy(t)                    # before: no symmetry
        t.enable_symmetry('z')
        self.assertTrue(self.mirrors()[0].use_axis[2])
        snap.dirty(); snap.clean()                 # restore path writes the snapshot's state
        self.assertEqual(len(self.mirrors()), 1)
        self.assertFalse(self.mirrors()[0].use_axis[2])


if __name__ == '__main__':
    unittest.main()
