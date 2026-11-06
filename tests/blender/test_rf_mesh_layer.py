"""B: RetopoFlow 3 mesh layer (RFSource / RFTarget) on fixtures, in background mode.

These exercise real RF3 code paths that do not need a 3D View: source loading,
BVH raycast / nearest, plane crawling (Contours core), target setup, commit and the
deep copy used by undo. Tool interaction itself is not covered (needs a live viewport).
"""

import copy
import math
import unittest

import bpy
from mathutils import Matrix, Vector

from tests.blender import bl_mesh, rf_headless
from tests.common.known_issues import known_issue
from tests.fixtures.generate import FIXTURES, build_fixture, remove_object

SOURCE_FIXTURES = [n for n in FIXTURES if n not in {'non_manifold'}]


def rf():
    rf_headless.load()
    rfmesh = rf_headless.module('retopoflow.rfmesh.rfmesh')
    maths = rf_headless.module('addon_common.common.maths')
    return rfmesh, maths


def make_active(obj):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


class TestRFSource(unittest.TestCase):
    def test_source_loading_does_not_modify_valid_sources(self):
        """RFSource.new leaves geometry, transform, modifiers and properties of valid sources untouched."""
        rfmesh, _ = rf()
        changed = {}
        for name in SOURCE_FIXTURES:
            obj = build_fixture(name)
            try:
                before = bl_mesh.fingerprint(obj)
                rfmesh.RFSource.new(obj)
                after = bl_mesh.fingerprint(obj)
                if before != after:
                    changed[name] = [k for k in before if before[k] != after[k]]
            finally:
                remove_object(obj)
        self.assertEqual(changed, {})

    @known_issue('RF3-006')
    def test_source_loading_does_not_validate_user_mesh(self):
        """RFSource.new must not 'repair' the user's mesh data (it runs Mesh.validate())."""
        rfmesh, _ = rf()
        me = bpy.data.meshes.new('invalid_src')
        # two faces using the same vertices: Mesh.validate() removes the duplicate
        me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3), (0, 1, 2, 3)])
        obj = bpy.data.objects.new('invalid_src', me)
        bpy.context.scene.collection.objects.link(obj)
        try:
            faces_before = len(me.polygons)
            rfmesh.RFSource.new(obj)
            self.assertEqual(len(obj.data.polygons), faces_before)
        finally:
            remove_object(obj)

    def test_raycast_hits_lie_on_surface(self):
        """Rays toward a transformed sphere hit it, and every hit lies on the world-space surface."""
        rfmesh, maths = rf()
        obj = build_fixture('sphere')
        obj.matrix_world = Matrix.Translation((1.0, -2.0, 0.5)) @ Matrix.Rotation(0.4, 4, 'Z') @ Matrix.Diagonal((1.5, 1.5, 0.75, 1.0))
        bpy.context.view_layer.update()
        try:
            src = rfmesh.RFSource.new(obj)
            center = obj.matrix_world.translation
            hits = []
            for k in range(26):
                theta = math.pi * (k + 0.5) / 26
                phi = 2.4 * k
                d = Vector((math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi), math.cos(theta)))
                origin = center + 6.0 * d
                p, n, i, dist = src.raycast(maths.Ray(origin, -d))
                self.assertIsNotNone(p, f'ray {k} missed')
                hits.append(Vector(p))
                self.assertGreater(Vector(n).dot(d), 0.0, f'ray {k}: hit normal does not face the ray origin')
            self.assertLess(bl_mesh.max_distance_to_surface(hits, bl_mesh.bvh_world(obj)), 1e-5)
        finally:
            remove_object(obj)

    def test_nearest_is_on_surface(self):
        rfmesh, maths = rf()
        obj = build_fixture('curved_cylinder')
        try:
            src = rfmesh.RFSource.new(obj)
            bvh = bl_mesh.bvh_world(obj)
            pts = []
            for k in range(30):
                q = Vector((math.cos(k) * 2.5 - 2.0, math.sin(k * 0.7) * 0.8, 0.07 * k))
                p, n, i, d = src.nearest(maths.Point(q))
                self.assertIsNotNone(p)
                pts.append(Vector(p))
            self.assertLess(bl_mesh.max_distance_to_surface(pts, bvh), 1e-5)
        finally:
            remove_object(obj)

    def test_plane_crawl_on_cylinder_makes_closed_ring(self):
        """Contours core: crawling a horizontal plane around the cylinder returns a closed ring."""
        rfmesh, maths = rf()
        obj = build_fixture('cylinder')
        try:
            src = rfmesh.RFSource.new(obj)
            z = 0.3
            plane = maths.Plane(maths.Point((0, 0, z)), maths.Normal((0, 0, 1)))
            ray = maths.Ray(maths.Point((3, 0, z)), maths.Direction((-1, 0, 0)))
            crawl = src.plane_intersection_crawl(ray, plane)
            pts = [Vector(c) for (_, c, _) in crawl]
            self.assertGreaterEqual(len(pts), 32)
            self.assertIsNotNone(crawl[0][0], 'crawl is not closed')
            for p in pts:
                self.assertAlmostEqual(p.z, z, places=5)
                r = math.hypot(p.x, p.y)
                self.assertTrue(0.5 * math.cos(math.pi / 32) - 1e-6 <= r <= 0.5 + 1e-6, r)
        finally:
            remove_object(obj)


class TestRFTarget(unittest.TestCase):
    def new_target(self, fixture='quad_plane', name=None):
        rfmesh, _ = rf()
        obj = build_fixture(fixture, obj_name=name)
        make_active(obj)
        return rfmesh, obj

    @known_issue('RF3-005')
    def test_target_setup_does_not_add_modifiers(self):
        rfmesh, obj = self.new_target()
        try:
            before = [(m.name, m.type) for m in obj.modifiers]
            rfmesh.RFTarget.new(obj, 1.0)
            self.assertEqual([(m.name, m.type) for m in obj.modifiers], before)
        finally:
            remove_object(obj)

    def test_target_setup_keeps_geometry(self):
        rfmesh, obj = self.new_target()
        try:
            before = bl_mesh.fingerprint(obj)['geometry']
            rfmesh.RFTarget.new(obj, 1.0)
            self.assertEqual(bl_mesh.fingerprint(obj)['geometry'], before)
        finally:
            remove_object(obj)

    def test_commit_writes_edit_to_object(self):
        """Editing the target BMesh and committing (clean) updates the object's mesh; topology stays valid."""
        rfmesh, obj = self.new_target()
        try:
            t = rfmesh.RFTarget.new(obj, 1.0)
            t.bme.verts.ensure_lookup_table()
            t.bme.verts[60].co.z = 0.25
            t.dirty()
            t.clean()
            self.assertAlmostEqual(obj.data.vertices[60].co.z, 0.25, places=6)
            rep = bl_mesh.report(obj)
            self.assertEqual((rep.verts, rep.faces), (121, 100))
            self.assertEqual(rep.problems(), [])
        finally:
            remove_object(obj)

    @known_issue('RF3-001')
    def test_commit_preserves_shared_mesh_users(self):
        """Committing a target whose mesh is shared must keep the other object and its mesh intact."""
        rfmesh, obj = self.new_target(name='shared_a')
        other = bpy.data.objects.new('shared_b', obj.data)
        bpy.context.scene.collection.objects.link(other)
        other_name, mesh_name = other.name, obj.data.name
        verts_before = len(other.data.vertices)
        try:
            t = rfmesh.RFTarget.new(obj, 1.0)
            t.bme.verts.ensure_lookup_table()
            t.bme.verts[0].co.z = 0.1
            t.dirty()
            t.clean()
            survivor = bpy.data.objects.get(other_name)
            self.assertIsNotNone(survivor, f'object {other_name!r} sharing mesh {mesh_name!r} was deleted by the commit')
            self.assertEqual(len(survivor.data.vertices), verts_before)
        finally:
            if bpy.data.objects.get(other_name) is not None:
                bpy.data.objects.remove(bpy.data.objects[other_name], do_unlink=True)
            remove_object(obj)

    def test_undo_copy_is_independent(self):
        """The deep copy used for undo snapshots is unaffected by later edits."""
        rfmesh, obj = self.new_target()
        try:
            t = rfmesh.RFTarget.new(obj, 1.0)
            snap = copy.deepcopy(t)
            t.bme.verts.ensure_lookup_table()
            t.bme.verts[5].co.z = 1.0
            snap.bme.verts.ensure_lookup_table()
            self.assertAlmostEqual(snap.bme.verts[5].co.z, 0.0)
            self.assertEqual(len(snap.bme.faces), len(t.bme.faces))
        finally:
            remove_object(obj)


if __name__ == '__main__':
    unittest.main()
