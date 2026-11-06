"""Deterministic test-fixture meshes, built with bmesh inside Blender.

Every fixture is fully procedural (no randomness, no files), so it can be rebuilt
at any time and produces the same geometry fingerprint on the same Blender version.

Use from tests:
    from tests.fixtures.generate import FIXTURES, build_fixture
    obj = build_fixture('sphere')

Use from the command line (writes a .blend with every fixture for manual inspection):
    blender -b --factory-startup --python tests/fixtures/generate.py -- --save tests/_out/fixtures.blend
"""

import math
import sys

import bpy
import bmesh
from mathutils import Vector

FIXTURE_COLLECTION = 'RF_TEST_FIXTURES'


# --------------------------------------------------------------------------- helpers

def _grid(bm, nx, ny, fn_xyz):
    """Quad grid of (nx+1)*(ny+1) verts; fn_xyz(u, v) -> (x, y, z) with u, v in [0, 1]."""
    rows = []
    for j in range(ny + 1):
        rows.append([bm.verts.new(fn_xyz(i / nx, j / ny)) for i in range(nx + 1)])
    faces = []
    for j in range(ny):
        for i in range(nx):
            faces.append(bm.faces.new((rows[j][i], rows[j][i + 1], rows[j + 1][i + 1], rows[j + 1][i])))
    return rows, faces


def _tube(bm, segments, rings, fn_center, fn_frame, radius, *, caps=True):
    """Tube around a parametric centre line. fn_center(t)->Vector, fn_frame(t)->(n, b) unit vectors."""
    loops = []
    for r in range(rings + 1):
        t = r / rings
        c = fn_center(t)
        n, b = fn_frame(t)
        loop = []
        for s in range(segments):
            a = 2.0 * math.pi * s / segments
            loop.append(bm.verts.new(c + radius * (math.cos(a) * n + math.sin(a) * b)))
        loops.append(loop)
    for r in range(rings):
        lo, hi = loops[r], loops[r + 1]
        for s in range(segments):
            s1 = (s + 1) % segments
            bm.faces.new((lo[s], lo[s1], hi[s1], hi[s]))
    if caps:
        # side quads walk each ring s -> s+1 on the low ring and s+1 -> s on the high ring;
        # each cap must walk its ring in the opposite direction for consistent winding
        for loop, t, bottom in ((loops[0], 0.0, True), (loops[-1], 1.0, False)):
            cv = bm.verts.new(fn_center(t))
            for s in range(segments):
                s1 = (s + 1) % segments
                tri = (cv, loop[s1], loop[s]) if bottom else (cv, loop[s], loop[s1])
                bm.faces.new(tri)
    return loops


def _finish(bm, name, *, recalc_normals=False, collection=None):
    if recalc_normals:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    coll = collection or _collection()
    coll.objects.link(obj)
    return obj


def _collection():
    coll = bpy.data.collections.get(FIXTURE_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(FIXTURE_COLLECTION)
        bpy.context.scene.collection.children.link(coll)
    return coll


# --------------------------------------------------------------------------- builders

def quad_plane(name):
    bm = bmesh.new()
    _grid(bm, 10, 10, lambda u, v: (2 * u - 1, 2 * v - 1, 0.0))
    return _finish(bm, name)


def dense_tri_surface(name, n=200):
    bm = bmesh.new()
    _, faces = _grid(bm, n, n, lambda u, v: (2 * u - 1, 2 * v - 1,
                                              0.1 * math.sin(3 * (2 * u - 1)) * math.cos(3 * (2 * v - 1))))
    bmesh.ops.triangulate(bm, faces=faces, quad_method='FIXED', ngon_method='BEAUTY')
    return _finish(bm, name)


def cylinder(name):
    bm = bmesh.new()
    _tube(bm, 32, 16, lambda t: Vector((0, 0, 2 * t - 1)),
          lambda t: (Vector((1, 0, 0)), Vector((0, 1, 0))), 0.5)
    return _finish(bm, name)


def curved_cylinder(name):
    R = 2.0
    def center(t):
        a = 0.5 * math.pi * t
        return Vector((R * math.cos(a) - R, 0.0, R * math.sin(a)))
    def frame(t):
        a = 0.5 * math.pi * t
        tangent = Vector((-math.sin(a), 0.0, math.cos(a)))
        n = Vector((math.cos(a), 0.0, math.sin(a)))          # points away from the arc centre
        b = tangent.cross(n)
        return n, b
    bm = bmesh.new()
    _tube(bm, 24, 32, center, frame, 0.3)
    return _finish(bm, name, recalc_normals=True)


def sphere(name):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0)
    return _finish(bm, name, recalc_normals=True)


def thin_curved_surface(name):
    """Closed thin shell (2 mm thick) bent like a half pipe: tests snapping to the wrong side."""
    bm = bmesh.new()
    _, faces = _grid(bm, 40, 20, lambda u, v: (math.sin(math.pi * (u - 0.5)), 2 * v - 1,
                                                -math.cos(math.pi * (u - 0.5))))
    bm.normal_update()                       # solidify offsets along normals; new faces have none yet
    bmesh.ops.solidify(bm, geom=faces, thickness=0.002)
    return _finish(bm, name, recalc_normals=True)


def mesh_with_poles(name):
    """Quad sphere (eight valence-3 poles) plus a separate disc with one valence-5 pole."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=5, use_grid_fill=True)
    for v in bm.verts:
        v.co = v.co.normalized()
    # valence-5 pole: five quads around a centre vertex
    c = bm.verts.new((3.0, 0.0, 0.0))
    mids, corners = [], []
    for k in range(5):
        a0 = 2 * math.pi * k / 5
        a1 = 2 * math.pi * (k + 0.5) / 5
        mids.append(bm.verts.new((3.0 + 0.5 * math.cos(a0), 0.5 * math.sin(a0), 0.0)))
        corners.append(bm.verts.new((3.0 + 0.7 * math.cos(a1), 0.7 * math.sin(a1), 0.0)))
    for k in range(5):
        bm.faces.new((c, mids[k], corners[k], mids[(k + 1) % 5]))
    return _finish(bm, name, recalc_normals=True)


def open_boundary(name):
    bm = bmesh.new()
    _tube(bm, 32, 8, lambda t: Vector((0, 0, 2 * t - 1)),
          lambda t: (Vector((1, 0, 0)), Vector((0, 1, 0))), 0.5, caps=False)
    return _finish(bm, name)


def non_manifold(name):
    """4x4 grid + a fin face on an interior edge + a wire edge + a loose vertex."""
    bm = bmesh.new()
    rows, _ = _grid(bm, 4, 4, lambda u, v: (2 * u - 1, 2 * v - 1, 0.0))
    a, b = rows[2][1], rows[2][2]                                  # interior edge
    top_a = bm.verts.new(a.co + Vector((0, 0, 0.5)))
    top_b = bm.verts.new(b.co + Vector((0, 0, 0.5)))
    bm.faces.new((a, b, top_b, top_a))
    w0 = bm.verts.new((2.0, 0.0, 0.0))
    w1 = bm.verts.new((2.5, 0.0, 0.0))
    bm.edges.new((w0, w1))
    bm.verts.new((3.0, 0.0, 0.0))
    return _finish(bm, name)


def disconnected_islands(name):
    bm = bmesh.new()
    for k in range(3):
        res = bmesh.ops.create_cube(bm, size=2.0)
        bmesh.ops.translate(bm, vec=Vector((3.0 * k, 0, 0)), verts=res['verts'])
    return _finish(bm, name, recalc_normals=True)


def hard_surface(name):
    """Box with a rectangular pocket in the top face; edges sharper than 30 deg are marked sharp."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.faces.ensure_lookup_table()
    top = max(bm.faces, key=lambda f: f.calc_center_median().z)
    bmesh.ops.inset_individual(bm, faces=[top], thickness=0.4)   # `top` becomes the inner face
    ext = bmesh.ops.extrude_face_region(bm, geom=[top])
    new_verts = [g for g in ext['geom'] if isinstance(g, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, vec=Vector((0, 0, -0.5)), verts=new_verts)
    bmesh.ops.delete(bm, geom=[top], context='FACES_ONLY')        # open the pocket at the top
    obj = _finish(bm, name, recalc_normals=True)
    me = obj.data
    me.update()
    for e in me.edges:
        fs = [p for p in me.polygons if e.key in p.edge_keys]
        if len(fs) == 2 and fs[0].normal.angle(fs[1].normal) > math.radians(30):
            e.use_edge_sharp = True
    return obj


def _sphere_flipped(name, predicate):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bmesh.ops.reverse_faces(bm, faces=[f for f in bm.faces if predicate(f)])
    return _finish(bm, name)


def flipped_normals_partial(name):
    return _sphere_flipped(name, lambda f: f.calc_center_median().z > 0.5)


def flipped_normals_all(name):
    return _sphere_flipped(name, lambda f: True)


# --------------------------------------------------------------------------- catalog
#
# `expect` uses tests.meshcheck.compare_expectations keys. Values are derived from the
# construction above (not copied from a run); a mismatch means the generator or the
# checker changed and must be investigated.

FIXTURES = {
    'quad_plane': dict(build=quad_plane, description='10x10 quad grid, 2x2 m, open',
        expect=dict(verts=121, faces=100, quads=100, boundary_edges=40, islands=1,
                    closed_islands=0, problems_free=True, poles={})),
    'dense_tri_surface': dict(build=dense_tri_surface, description='200x200 wavy grid, triangulated (80k tris)',
        expect=dict(verts=201 * 201, faces=80000, tris=80000, boundary_edges=800, islands=1,
                    problems_free=True)),
    'cylinder': dict(build=cylinder, description='capped cylinder r=0.5 h=2, 32 segments, 16 rings',
        expect=dict(verts=32 * 17 + 2, faces=32 * 16 + 64, closed_islands=1, boundary_edges=0,
                    volume_sign=1, problems_free=True, poles={32: 2})),
    'curved_cylinder': dict(build=curved_cylinder, description='capped tube bent 90 deg along R=2 arc',
        expect=dict(verts=24 * 33 + 2, faces=24 * 32 + 48, closed_islands=1, volume_sign=1,
                    problems_free=True)),
    'sphere': dict(build=sphere, description='UV sphere 32x16, r=1',
        expect=dict(verts=32 * 15 + 2, faces=32 * 16, tris=64, quads=32 * 14, closed_islands=1,
                    volume_sign=1, problems_free=True, poles={32: 2})),
    'thin_curved_surface': dict(build=thin_curved_surface, description='half-pipe shell, 2 mm thick, closed',
        expect=dict(verts=2 * 41 * 21, faces=2 * 40 * 20 + 2 * (40 + 20), closed_islands=1,
                    volume_sign=1, problems_free=True)),
    'mesh_with_poles': dict(build=mesh_with_poles, description='quad sphere (8 valence-3 poles) + 5-pole disc',
        expect=dict(islands=2, closed_islands=1, problems_free=True, poles={3: 8, 5: 1})),
    'open_boundary': dict(build=open_boundary, description='open tube, two boundary loops',
        expect=dict(verts=32 * 9, faces=32 * 8, boundary_edges=64, closed_islands=0, problems_free=True)),
    'non_manifold': dict(build=non_manifold, description='grid + fin face + wire edge + loose vertex',
        expect=dict(nonmanifold_edges=1, wire_edges=1, loose_verts=1, islands=3,
                    has_problems=['non-manifold', 'wire edge', 'loose vert'])),
    'disconnected_islands': dict(build=disconnected_islands, description='three separate 2 m cubes',
        expect=dict(verts=24, faces=18, islands=3, closed_islands=3, volume_sign=1, problems_free=True)),
    'hard_surface': dict(build=hard_surface, description='box with a top pocket, sharp edges marked',
        expect=dict(closed_islands=1, islands=1, volume_sign=1, problems_free=True)),
    'flipped_normals_partial': dict(build=flipped_normals_partial, description='UV sphere, faces above z=0.5 flipped',
        expect=dict(closed_islands=1, has_problems=['inconsistent face winding'])),
    'flipped_normals_all': dict(build=flipped_normals_all, description='UV sphere with all normals inward',
        expect=dict(closed_islands=1, inconsistent_edges=0, volume_sign=-1, has_problems=['inward'])),
}


def fast_uv_sphere(name, u, v, radius=1.0):
    """
    UV sphere with the same topology as bmesh.ops.create_uvsphere (u segments, v rings,
    triangle fans at the poles), built with numpy. bmesh.ops.create_uvsphere is very slow at
    high resolution in Blender 5.2 (1024 x 512: about 3 minutes), this takes well under a second.
    """
    import numpy as np
    rings = np.arange(1, v) * np.pi / v                       # v-1 vertex rings
    seg = np.arange(u) * 2 * np.pi / u
    th, ph = np.meshgrid(rings, seg, indexing='ij')
    ring_co = np.stack([np.sin(th) * np.cos(ph), np.sin(th) * np.sin(ph), np.cos(th)], -1).reshape(-1, 3) * radius
    co = np.vstack([[0, 0, radius], ring_co, [0, 0, -radius]])
    top, bottom = 0, len(co) - 1
    idx = (np.arange(v - 1)[:, None] * u + np.arange(u)[None, :]) + 1     # ring vertex indices
    nxt = np.roll(idx, -1, axis=1)
    # winding chosen so normals point outward (positive volume)
    quads = np.stack([idx[:-1], idx[1:], nxt[1:], nxt[:-1]], -1).reshape(-1, 4)
    tri_top = np.stack([np.full(u, top), idx[0], nxt[0]], -1)
    tri_bot = np.stack([np.full(u, bottom), nxt[-1], idx[-1]], -1)
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(co)); me.vertices.foreach_set('co', co.ravel())
    loops = np.concatenate([tri_top.ravel(), quads.ravel(), tri_bot.ravel()])
    sizes = np.concatenate([np.full(u, 3), np.full(len(quads), 4), np.full(u, 3)])
    me.loops.add(len(loops)); me.loops.foreach_set('vertex_index', loops)
    me.polygons.add(len(sizes))
    me.polygons.foreach_set('loop_start', np.concatenate([[0], np.cumsum(sizes)[:-1]]))
    me.update(calc_edges=True)
    me.validate()
    obj = bpy.data.objects.new(name, me)
    _collection().objects.link(obj)
    return obj


def build_fixture(name, *, obj_name=None, collection=None):
    spec = FIXTURES[name]
    obj = spec['build'](obj_name or f'fx_{name}')
    if collection is not None and obj.users_collection[0] is not collection:
        for c in list(obj.users_collection):
            c.objects.unlink(obj)
        collection.objects.link(obj)
    return obj


def build_all():
    return {name: build_fixture(name) for name in FIXTURES}


def remove_object(obj):
    me = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if me is not None and me.users == 0:
        bpy.data.meshes.remove(me)


if __name__ == '__main__':
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    objs = build_all()
    for i, obj in enumerate(objs.values()):          # lay out side by side for viewing
        obj.location.x = 6.0 * (i % 5)
        obj.location.y = -6.0 * (i // 5)
    if '--save' in argv:
        path = argv[argv.index('--save') + 1]
        bpy.ops.wm.save_as_mainfile(filepath=bpy.path.abspath(path), check_existing=False)
        print(f'saved {len(objs)} fixtures to {path}')
