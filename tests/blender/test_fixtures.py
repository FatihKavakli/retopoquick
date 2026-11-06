"""B: fixture generation is repeatable and every fixture has its documented properties."""

import unittest

import bpy

from tests.blender import bl_mesh
from tests.fixtures.generate import FIXTURES, build_fixture, remove_object
from tests.meshcheck import compare_expectations


class TestFixtures(unittest.TestCase):
    def test_every_fixture_matches_expectations(self):
        failures = {}
        for name, spec in FIXTURES.items():
            obj = build_fixture(name)
            try:
                rep = bl_mesh.report(obj)
                expect = dict(spec['expect'])
                poles = expect.pop('poles', None)
                mism = compare_expectations(rep, expect)
                if poles is not None and rep.poles != poles:
                    mism.append(f'poles: expected {poles}, got {rep.poles}')
                if mism:
                    failures[name] = mism
            finally:
                remove_object(obj)
        self.assertEqual(failures, {})

    def test_generation_is_deterministic(self):
        diffs = []
        for name in FIXTURES:
            a = build_fixture(name, obj_name=f'det_a_{name}')
            b = build_fixture(name, obj_name=f'det_b_{name}')
            try:
                if bl_mesh.fingerprint(a)['geometry'] != bl_mesh.fingerprint(b)['geometry']:
                    diffs.append(name)
            finally:
                remove_object(a)
                remove_object(b)
        self.assertEqual(diffs, [])

    def test_hard_surface_has_marked_sharp_edges(self):
        obj = build_fixture('hard_surface')
        try:
            sharp = sum(1 for e in obj.data.edges if e.use_edge_sharp)
            # 12 box edges + 4 pocket rim + 4 pocket bottom + 4 pocket vertical edges
            self.assertEqual(sharp, 24)
        finally:
            remove_object(obj)

    def test_fast_uv_sphere_matches_bmesh_sphere(self):
        """The numpy sphere used for dense tests has create_uvsphere's counts and is clean and outward."""
        from tests.fixtures.generate import fast_uv_sphere
        obj = fast_uv_sphere('fast_sphere_check', 32, 16)
        try:
            rep = bl_mesh.report(obj)
            self.assertEqual((rep.verts, rep.faces, rep.tris, rep.quads), (482, 512, 64, 448))
            self.assertEqual(rep.problems(), [])
            self.assertGreater(rep.signed_volume, 4.0)
        finally:
            remove_object(obj)

    def test_fixtures_leave_no_orphan_data(self):
        before = (len(bpy.data.objects), len(bpy.data.meshes))
        for name in FIXTURES:
            remove_object(build_fixture(name))
        self.assertEqual((len(bpy.data.objects), len(bpy.data.meshes)), before)


if __name__ == '__main__':
    unittest.main()
