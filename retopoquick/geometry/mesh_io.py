'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore
Modified for RetopoQuick by Fatih Kavaklı, 2026 (see README.md, Attribution).

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.
'''

'''
Mesh I/O between Blender objects and RetopoQuick BMeshes.

This module is the single owner of reading object data into a BMesh and writing a
BMesh back to an object. Rules (see docs/architecture/ARCHITECTURE.md):

- Reading never modifies the object or its mesh data. Corrupt mesh data is repaired
  on a temporary copy, never on the user's mesh (RF3-006).
- Writing updates the object's existing mesh data in place, so the datablock (and any
  other object that shares it) stays alive (RF3-001).

It depends only on bpy/bmesh, so it can be imported and tested headless.
'''

import math

import bpy
import bmesh


def _has_nonfinite_coords(mesh):
    co = [0.0] * (3 * len(mesh.vertices))
    mesh.vertices.foreach_get('co', co)
    return not all(math.isfinite(c) for c in co)


def bmesh_from_object(obj, *, deform=False, repair=True):
    '''
    Return a new BMesh built from `obj`. The caller owns (and must free) the BMesh.

    deform=True reads the evaluated object (modifiers, shape keys, armatures applied)
    through the depsgraph; Blender produces that data itself, so no repair is done.

    deform=False reads obj.data. When `repair` is set, the data is first checked by
    validating a temporary copy: if Mesh.validate() would change anything, the BMesh is
    built from the repaired copy. The user's mesh is never changed.
    Returns (bmesh, repaired: bool).
    '''
    bme = bmesh.new()
    if deform:
        depsgraph = bpy.context.evaluated_depsgraph_get()
        bme.from_object(obj, depsgraph)
        return bme, False

    mesh = obj.data
    if not repair:
        bme.from_mesh(mesh)
        return bme, False

    tmp = mesh.copy()
    try:
        changed = tmp.validate(verbose=False, clean_customdata=False)
        changed |= _has_nonfinite_coords(tmp)      # validate() zeroes NaN coords in recent versions; be explicit
        bme.from_mesh(tmp if changed else mesh)
    finally:
        bpy.data.meshes.remove(tmp)
    if changed:
        print(f'RetopoQuick: mesh data of "{obj.name}" is invalid; working on a repaired copy (original untouched)')
    return bme, changed


def write_bmesh_to_object(bme, obj):
    '''
    Write `bme` into obj.data in place.

    The Mesh datablock keeps its identity, name and users: objects that share the mesh
    see the new geometry (the same as editing shared mesh data anywhere in Blender) and
    are never deleted. Selection, hide state and custom data layers present in the
    BMesh are written by BMesh.to_mesh().
    '''
    mesh = obj.data
    bme.to_mesh(mesh)
    mesh.update()
    return mesh
