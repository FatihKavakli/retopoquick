"""B: shared topology operations (rfmesh/mesh_ops.py) and their use by RFTarget (M05).

Every failing operation must leave the mesh exactly as it was (`state()` fingerprint),
every successful one must leave a valid mesh (mesh_ops.validate + tests.meshcheck).
"""

import copy
import unittest

import bmesh
import bpy
from mathutils import Vector

from tests.blender import rf_headless
from tests.fixtures.generate import build_fixture, remove_object
from tests.meshcheck import MeshData, check_mesh


def ops():
    return rf_headless.module('retopoflow.rfmesh.mesh_ops')


def grid_bmesh(n=3):
    bm = bmesh.new()
    rows = [[bm.verts.new((x, y, 0.0)) for x in range(n + 1)] for y in range(n + 1)]
    for y in range(n):
        for x in range(n):
            bm.faces.new((rows[y][x], rows[y][x + 1], rows[y + 1][x + 1], rows[y + 1][x]))
    bm.normal_update()
    return bm, rows


def state(bm):
    """Order-independent fingerprint of geometry and topology."""
    verts = sorted(tuple(round(c, 6) for c in v.co) for v in bm.verts)
    key = {v: tuple(round(c, 6) for c in v.co) for v in bm.verts}
    edges = sorted(tuple(sorted((key[e.verts[0]], key[e.verts[1]]))) for e in bm.edges)
    faces = sorted(tuple(sorted(key[v] for v in f.verts)) for f in bm.faces)
    return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(verts), tuple(edges), tuple(faces))


def integrity(bm):
    bm.verts.index_update()
    data = MeshData([tuple(v.co) for v in bm.verts],
                    [tuple(v.index for v in f.verts) for f in bm.faces],
                    [tuple(v.index for v in e.verts) for e in bm.edges if not e.link_faces])
    return check_mesh(data)


class OpsTestCase(unittest.TestCase):
    def setUp(self):
        self.ops = ops()
        self.bm, self.rows = grid_bmesh(3)

    def tearDown(self):
        self.bm.free()

    def assertFailsUnchanged(self, fn, *args, **kwargs):
        before = state(self.bm)
        with self.assertRaises(self.ops.MeshOpError):
            fn(*args, **kwargs)
        self.assertEqual(state(self.bm), before, 'a failed operation changed the mesh')

    def assertValid(self):
        self.assertEqual(self.ops.validate(self.bm), [])
        rep = integrity(self.bm)
        self.assertEqual([p for p in rep.problems() if 'inward' not in p], [])


class TestCreation(OpsTestCase):
    def test_vert(self):
        v = self.ops.create_vert(self.bm, (5, 5, 5))
        self.assertTrue(v.is_valid)
        self.assertFailsUnchanged(self.ops.create_vert, self.bm, (float('nan'), 0, 0))

    def test_edge_and_existing_edge(self):
        a, b = self.rows[0][0], self.rows[0][1]
        existing = self.ops.edge_between(a, b)
        self.assertIs(self.ops.create_edge(self.bm, a, b), existing)          # no duplicate, no exception
        e = self.ops.create_edge(self.bm, self.rows[0][0], self.rows[3][3])
        self.assertTrue(e.is_valid)
        self.assertFailsUnchanged(self.ops.create_edge, self.bm, a, a)

    def test_face_rules(self):
        r = self.rows
        quad = [r[0][0], r[0][1], r[1][1], r[1][0]]
        existing = self.ops.faces_with_verts(quad, exact=True)[0]
        self.assertIs(self.ops.create_face(self.bm, quad), existing)
        self.ops.delete_verts(self.bm, [])                                     # empty input is a no-op
        self.assertIs(self.ops.create_face(self.bm, quad[:3]), existing)     # covered: no overlapping tri
        self.assertFailsUnchanged(self.ops.create_face, self.bm, quad[:3], covering_face='error')
        self.assertFailsUnchanged(self.ops.create_face, self.bm, [r[0][0], r[0][0], r[0][1]])
        line = [self.ops.create_vert(self.bm, (10 + i, 0, 0)) for i in range(3)]
        before = state(self.bm)
        with self.assertRaises(self.ops.MeshOpError):
            self.ops.create_face(self.bm, line)                               # no area
        self.assertEqual(state(self.bm), before)
        self.ops.delete_verts(self.bm, line)
        far = [self.ops.create_vert(self.bm, co) for co in ((10, 10, 0), (11, 10, 0), (11, 11, 0))]
        f = self.ops.create_face(self.bm, far)
        self.assertEqual(len(f.verts), 3)
        self.assertValid()

    def test_stale_reference_rejected(self):
        v = self.rows[3][3]
        self.bm.verts.remove(v)
        self.assertFailsUnchanged(self.ops.create_edge, self.bm, v, self.rows[0][0])
        self.assertFailsUnchanged(self.ops.create_face, self.bm, [v, self.rows[0][0], self.rows[0][1]])


class TestMergeSplit(OpsTestCase):
    def test_merge_verts(self):
        a, b = self.rows[1][1], self.rows[1][2]
        s = self.ops.merge_verts(self.bm, [a, b])
        self.assertTrue(s.is_valid)
        self.assertEqual(len(self.bm.verts), 15)
        self.assertAlmostEqual(s.co.x, 1.5)
        self.assertValid()
        self.assertFailsUnchanged(self.ops.merge_verts, self.bm, [s])

    def test_split_edge(self):
        e = self.ops.edge_between(self.rows[0][0], self.rows[0][1])
        ne, nv = self.ops.split_edge(self.bm, e, fac=0.25)
        self.assertTrue(ne.is_valid and nv.is_valid)
        self.assertAlmostEqual(nv.co.x, 0.25)
        self.assertEqual(len(self.bm.verts), 17)
        self.assertFailsUnchanged(self.ops.split_edge, self.bm, ne, fac=1.0)
        self.assertFailsUnchanged(self.ops.split_edge, self.bm, ne, vert=self.rows[3][3])

    def test_split_face(self):
        r = self.rows
        f = self.ops.faces_with_verts([r[0][0], r[1][1]])[0]
        nf = self.ops.split_face(self.bm, f, r[0][0], r[1][1])
        self.assertTrue(nf.is_valid)
        self.assertEqual(len(self.bm.faces), 10)
        self.assertValid()
        f2 = self.ops.faces_with_verts([r[2][2], r[2][3]])[0]
        self.assertFailsUnchanged(self.ops.split_face, self.bm, f2, r[2][2], r[2][3])     # adjacent
        self.assertFailsUnchanged(self.ops.split_face, self.bm, f2, r[2][2], r[0][0])     # not in face


class TestDissolveDelete(OpsTestCase):
    def test_dissolve_edges(self):
        e = self.ops.edge_between(self.rows[1][1], self.rows[1][2])
        region = self.ops.dissolve_edges(self.bm, [e])
        self.assertEqual(len(self.bm.faces), 8)
        self.assertTrue(all(f.is_valid for f in region))
        self.assertValid()

    def test_delete_faces_cleans_loose_and_skips_stale(self):
        r = self.rows
        f = self.ops.faces_with_verts([r[0][0], r[1][1]])[0]
        corner = r[0][0]
        self.assertEqual(self.ops.delete_faces(self.bm, [f, f]), 1)
        self.assertFalse(corner.is_valid)                  # left without faces -> removed
        self.assertEqual(self.ops.delete_faces(self.bm, [f]), 0)   # stale reference: skipped
        self.assertValid()

    def test_delete_edges_and_verts(self):
        e = self.ops.edge_between(self.rows[3][2], self.rows[3][3])
        self.ops.delete_edges(self.bm, [e, e])
        self.assertEqual(len(self.bm.faces), 8)
        # like Blender's "Delete Edges": the removed face's other boundary edge stays as a wire edge
        self.assertEqual(sum(1 for x in self.bm.edges if not x.link_faces), 1)
        self.ops.delete_verts(self.bm, [self.rows[0][0]])
        self.assertEqual(len(self.bm.faces), 7)
        self.assertEqual(self.ops.validate(self.bm), [])


class TestTransaction(OpsTestCase):
    def test_failure_rolls_back_in_place(self):
        before = state(self.bm)
        ref = self.rows[1][1]
        bm_id = id(self.bm)
        with self.assertRaises(self.ops.MeshOpError):
            with self.ops.transaction(self.bm, 'test') as tx:
                self.ops.create_vert(self.bm, (9, 9, 9))
                self.bm.faces.remove(self.ops.faces_with_verts([self.rows[0][0], self.rows[1][1]])[0])
                raise RuntimeError('step 3 failed')
        self.assertTrue(tx.rolled_back)
        self.assertEqual(id(self.bm), bm_id)
        self.assertEqual(state(self.bm), before)
        self.assertFalse(ref.is_valid)                        # references from before are stale
        self.assertEqual(self.ops.alive([ref]), [])
        self.assertValid()

    def test_success_keeps_changes(self):
        with self.ops.transaction(self.bm) as tx:
            self.ops.create_vert(self.bm, (9, 9, 9))
        self.assertFalse(tx.rolled_back)
        self.assertEqual(len(self.bm.verts), 17)

    def test_rollback_keeps_custom_layers_and_selection(self):
        layer = self.bm.verts.layers.int.new('pin')
        # adding a layer invalidates element references: look the vertex up again
        target = next(v for v in self.bm.verts if tuple(v.co) == (2.0, 2.0, 0.0))
        target[layer] = 1
        target.select = True
        with self.assertRaises(self.ops.MeshOpError):
            with self.ops.transaction(self.bm):
                self.bm.verts.remove(target)
                raise RuntimeError('x')
        self.ops.refresh_tables(self.bm)
        layer = self.bm.verts.layers.int['pin']
        pinned = [v for v in self.bm.verts if v[layer]]
        self.assertEqual(len(pinned), 1)
        self.assertTrue(pinned[0].select)
        self.assertEqual(tuple(pinned[0].co), (2.0, 2.0, 0.0))


class TestBoundaryNormalsValidation(OpsTestCase):
    def test_boundary_loops(self):
        loops = self.ops.boundary_loops(self.ops.boundary_edges(self.bm))
        self.assertEqual(len(loops), 1)
        verts, closed = loops[0]
        self.assertTrue(closed)
        self.assertEqual(len(verts), 12)

    def test_open_chain(self):
        vs = [self.ops.create_vert(self.bm, (20 + i, 0, 0)) for i in range(4)]
        es = [self.ops.create_edge(self.bm, a, b) for a, b in zip(vs, vs[1:])]
        (chain, closed), = self.ops.boundary_loops(es)
        self.assertFalse(closed)
        self.assertEqual(set(chain), set(vs))
        self.assertIn(chain[0], (vs[0], vs[-1]))

    def test_orient_face(self):
        self.bm.faces.ensure_lookup_table()
        f = self.bm.faces[0]
        f.normal_update()
        self.assertGreater(f.normal.z, 0)
        self.ops.orient_face(f, Vector((0, 0, -1)))
        self.assertLess(f.normal.z, 0)

    def test_validate_reports_nonmanifold_and_degenerate(self):
        # (BMesh itself refuses a second face with the same vertices, so duplicates cannot occur)
        r = self.rows
        top = [self.ops.create_vert(self.bm, (x, 0, 1)) for x in (0, 1)]
        self.bm.faces.new((r[0][0], r[0][1], top[1], top[0]))           # fin on a boundary edge: ok
        self.assertEqual(self.ops.validate(self.bm), [])
        top2 = [self.ops.create_vert(self.bm, (x, 0, -1)) for x in (0, 1)]
        self.bm.faces.new((r[0][1], r[0][0], top2[0], top2[1]))         # third face on that edge
        flat = [self.ops.create_vert(self.bm, (30 + i, 0, 0)) for i in range(3)]
        self.bm.faces.new(flat)                                          # zero area
        problems = self.ops.validate(self.bm)
        self.assertTrue(any('non-manifold' in p for p in problems), problems)
        self.assertTrue(any('no area' in p for p in problems), problems)


class TestRFTargetUsesOps(unittest.TestCase):
    """The RFTarget API used by the tools, now backed by mesh_ops (no regressions)."""

    def setUp(self):
        self.rfmesh = rf_headless.module('retopoflow.rfmesh.rfmesh')
        self.obj = build_fixture('quad_plane', obj_name='ops_target')
        for o in bpy.context.view_layer.objects:
            o.select_set(False)
        self.obj.select_set(True)
        bpy.context.view_layer.objects.active = self.obj
        self.t = self.rfmesh.RFTarget.new(self.obj, 1.0)
        self.t.bme.verts.ensure_lookup_table()
        self.v = self.t.bme.verts

    def tearDown(self):
        remove_object(self.obj)

    def test_new_face_semantics(self):
        t, v = self.t, self.v
        self.assertIsNone(t.new_face([v[0], v[0], v[1]]))                       # < 3 distinct: None (as before)
        f = t.new_face([v[0], v[1], v[12]])                                     # covered by existing quad
        self.assertEqual(len(f.verts), 4)
        self.assertEqual(len(t.bme.faces), 100)

    def test_new_edge_existing_is_returned(self):
        e0 = next(iter(self.v[0].link_edges))
        e = self.t.new_edge([self.v[0], e0.other_vert(self.v[0])])
        self.assertEqual(e.bmelem, e0)
        self.assertIsNone(self.t.new_edge([self.v[0], None]))

    def test_new_face_on_free_verts(self):
        t = self.t
        a = t.new_vert(Vector((5, 5, 0)), Vector((0, 0, 1)))
        b = t.new_vert(Vector((6, 5, 0)), Vector((0, 0, 1)))
        c = t.new_vert(Vector((6, 6, 0)), Vector((0, 0, 1)))
        f = t.new_face([a, b, c])
        f.bmelem.normal_update()
        self.assertGreater(f.bmelem.normal.z, 0)                                 # oriented to vertex normals
        self.assertEqual(self.rfmesh.mesh_ops.validate(t.bme), [])

    def test_merge_vertices_and_delete(self):
        t, v = self.t, self.v
        s = t.merge_vertices(t._wrap_bmvert(v[60]), t._wrap_bmvert(v[61]))
        self.assertTrue(s.is_valid)
        self.assertEqual(len(t.bme.verts), 120)
        faces = list(t.bme.faces)[:3]
        t.delete_faces(faces + faces)                                            # duplicates/stale skipped
        self.assertEqual(self.rfmesh.mesh_ops.validate(t.bme), [])

    def test_undo_redo_with_rf_snapshots(self):
        """RetopoFlow's undo snapshots (deep copies) restore topology exactly after mesh_ops changes."""
        t = self.t
        before = state(t.bme)
        snap = copy.deepcopy(t)                                   # what undo_push stores
        t.bme.verts.ensure_lookup_table()
        e = next(iter(t.bme.verts[55].link_edges))
        t._wrap_bmedge(e).split()
        t.bme.verts.ensure_lookup_table()                         # topology changed: refresh before indexing
        t.dissolve_edges([next(iter(t.bme.verts[20].link_edges))])
        after = state(t.bme)
        self.assertNotEqual(after, before)
        redo = copy.deepcopy(t)
        self.assertEqual(state(snap.bme), before)                 # undo target
        self.assertEqual(state(redo.bme), after)                  # redo target
        snap.dirty(); snap.clean()                                # restoring writes the snapshot back
        self.assertEqual(len(self.obj.data.vertices), before[0])


if __name__ == '__main__':
    unittest.main()
