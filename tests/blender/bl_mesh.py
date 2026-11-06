"""Blender-side adapters for tests.meshcheck plus geometry helpers (requires bpy)."""

import bpy
from mathutils.bvhtree import BVHTree

from tests.meshcheck import MeshData, check_mesh, geometry_fingerprint


def mesh_data(obj, *, world=False, evaluated=False):
    """Extract MeshData from a mesh object (loose/wire edges included)."""
    if evaluated:
        dg = bpy.context.evaluated_depsgraph_get()
        eobj = obj.evaluated_get(dg)
        me = eobj.to_mesh()
    else:
        me = obj.data
    try:
        mat = obj.matrix_world if world else None
        verts = [tuple(mat @ v.co) if mat else tuple(v.co) for v in me.vertices]
        faces = [tuple(p.vertices) for p in me.polygons]
        face_edges = {k for p in me.polygons for k in p.edge_keys}
        edges = [tuple(e.vertices) for e in me.edges if e.key not in face_edges]
        return MeshData(verts, faces, edges, name=obj.name)
    finally:
        if evaluated:
            obj.evaluated_get(dg).to_mesh_clear()


def report(obj, **kw):
    return check_mesh(mesh_data(obj), **kw)


def fingerprint(obj):
    """Geometry fingerprint plus object-level state that tests must not change."""
    me = obj.data
    return {
        'geometry': geometry_fingerprint(mesh_data(obj)),
        'matrix_world': [round(x, 9) for row in obj.matrix_world for x in row],
        'modifiers': [(m.name, m.type) for m in obj.modifiers],
        'mesh_name': me.name if me else None,
        'hide_viewport': obj.hide_viewport,
        'hide_render': obj.hide_render,
        'id_props': sorted(obj.keys()),
    }


def bvh_world(obj):
    """BVH of the evaluated mesh in WORLD space (BVHTree.FromObject is object-local)."""
    dg = bpy.context.evaluated_depsgraph_get()
    eobj = obj.evaluated_get(dg)
    me = eobj.to_mesh()
    try:
        mat = obj.matrix_world
        verts = [mat @ v.co for v in me.vertices]
        polys = [tuple(p.vertices) for p in me.polygons]
    finally:
        eobj.to_mesh_clear()
    return BVHTree.FromPolygons(verts, polys)


def max_distance_to_surface(points, bvh):
    """Largest distance from any point to the nearest surface point of `bvh` (world space)."""
    worst = 0.0
    for p in points:
        hit = bvh.find_nearest(p)
        if hit[0] is None:
            return float('inf')
        worst = max(worst, (hit[0] - p).length)
    return worst
