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
Shared topology operations on a BMesh, with validation and consistent failure behavior.

Rules (docs/architecture/ARCHITECTURE.md):
- Every operation validates its inputs BEFORE changing anything and raises MeshOpError
  (a ValueError) when it cannot be performed. A raised MeshOpError means the mesh is
  unchanged.
- Operations made of several BMesh steps run inside `transaction()`: if any step fails
  the BMesh is restored in place to its state before the operation (same BMesh object).
  After a rollback every element reference taken before it is invalid; callers must
  re-query (`alive()` filters references).
- Returned elements are always valid BMesh elements; nothing invalid is returned.
- Operations accept BMesh elements or RetopoQuick wrappers (anything with `.bmelem`) and
  always return raw BMesh elements; wrapping is the caller's business.
- No undo is implemented here: session undo stays with the caller (RetopoQuick's undo
  stack / Blender undo). `transaction()` only makes one operation atomic.

Depends on bmesh/mathutils only (headless-testable).
'''

import math
from contextlib import contextmanager

import bpy
import bmesh
from bmesh.types import BMVert, BMEdge, BMFace
from mathutils import Vector
from mathutils.geometry import normal as polygon_normal


class MeshOpError(ValueError):
    '''An operation could not be performed; the mesh was not changed.'''


# ----------------------------------------------------------------------------- helpers

def unwrap(elem):
    '''RetopoQuick wrapper (RQVert/RQEdge/RQFace) or BMesh element -> BMesh element.'''
    return getattr(elem, 'bmelem', elem)


def is_alive(elem):
    elem = unwrap(elem)
    return elem is not None and elem.is_valid


def alive(elems):
    '''
    Filter a collection down to distinct elements that are still valid (removes stale
    references and duplicates, keeps order). Removing the same element twice raises in
    BMesh, so every operation goes through this.
    '''
    return list(dict.fromkeys(unwrap(e) for e in elems if is_alive(e)))


def _require_valid(label, elems):
    bad = [i for i, e in enumerate(elems) if not is_alive(e)]
    if bad:
        raise MeshOpError(f'{label}: element(s) {bad} are missing or no longer valid')


def _require_finite(label, co):
    if co is None or len(co) != 3 or not all(math.isfinite(c) for c in co):
        raise MeshOpError(f'{label}: invalid coordinate {co!r}')


def refresh_tables(bme):
    '''Rebuild lookup tables and indices (needed before index-based access).'''
    bme.verts.ensure_lookup_table(); bme.edges.ensure_lookup_table(); bme.faces.ensure_lookup_table()
    bme.verts.index_update(); bme.edges.index_update(); bme.faces.index_update()


def edge_between(v0, v1):
    v0, v1 = unwrap(v0), unwrap(v1)
    for e in v0.link_edges:
        if e.other_vert(v0) is v1:
            return e
    return None


def faces_with_verts(verts, *, exact=False):
    '''Faces that use all of `verts` (exact=True: exactly these verts and no others).'''
    verts = [unwrap(v) for v in verts]
    if not verts:
        return []
    common = set(verts[0].link_faces)
    for v in verts[1:]:
        common &= set(v.link_faces)
    if exact:
        vs = set(verts)
        common = {f for f in common if set(f.verts) == vs}
    return [f for f in common if f.is_valid]


def _face_area(co_list):
    if len(co_list) < 3:
        return 0.0
    nx = ny = nz = 0.0
    n = len(co_list)
    for i in range(n):
        x0, y0, z0 = co_list[i]
        x1, y1, z1 = co_list[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


# ----------------------------------------------------------------------------- transaction

class _Transaction:
    def __init__(self, bme):
        self.bme = bme
        self.rolled_back = False


@contextmanager
def transaction(bme, label='mesh operation'):
    '''
    Make a multi-step operation atomic. On any exception the BMesh is restored in place
    (same object, so holders of `bme` stay valid; element references do not) and the
    exception is re-raised as MeshOpError.
    '''
    snapshot = bme.copy()
    tx = _Transaction(bme)
    try:
        yield tx
    except Exception as e:
        _restore_in_place(bme, snapshot)
        tx.rolled_back = True
        if isinstance(e, MeshOpError):
            raise
        raise MeshOpError(f'{label} failed and was rolled back: {type(e).__name__}: {e}') from e
    finally:
        snapshot.free()


def _restore_in_place(bme, snapshot):
    tmp = bpy.data.meshes.new('~rf_mesh_ops_rollback')
    try:
        snapshot.to_mesh(tmp)
        bme.clear()
        bme.from_mesh(tmp)
        bme.select_mode = snapshot.select_mode
        refresh_tables(bme)
    finally:
        bpy.data.meshes.remove(tmp)


# ----------------------------------------------------------------------------- creation

def create_vert(bme, co):
    _require_finite('create_vert', co)
    return bme.verts.new(co)


def create_edge(bme, v0, v1):
    '''Edge between two distinct valid verts; an existing edge is returned instead of a duplicate.'''
    _require_valid('create_edge', [v0, v1])
    v0, v1 = unwrap(v0), unwrap(v1)
    if v0 is v1:
        raise MeshOpError('create_edge: both vertices are the same')
    existing = edge_between(v0, v1)
    if existing is not None:
        return existing
    return bme.edges.new((v0, v1))


def create_face(bme, verts, *, min_area=0.0, covering_face='return'):
    '''
    Face through `verts` (duplicates removed, order kept). Missing edges are created.

    - Fewer than 3 distinct valid verts, or area <= min_area: MeshOpError.
    - A face with exactly these verts already exists: it is returned.
    - covering_face='return': if an existing face already uses all of `verts` (e.g. 3 verts
      of an existing quad), that face is returned instead of creating an overlapping face
      (RetopoQuick 3's behavior). covering_face='error' raises instead.
    '''
    verts = [unwrap(v) for v in verts if v is not None]
    _require_valid('create_face', verts)
    uniq = list(dict.fromkeys(verts))
    if len(uniq) < 3:
        raise MeshOpError(f'create_face: needs at least 3 distinct vertices, got {len(uniq)}')
    exact = faces_with_verts(uniq, exact=True)
    if exact:
        return exact[0]
    covering = faces_with_verts(uniq)
    if covering:
        if covering_face == 'return':
            return covering[0]
        raise MeshOpError('create_face: an existing face already uses all of these vertices')
    if _face_area([v.co for v in uniq]) <= min_area:
        raise MeshOpError('create_face: the face would have no area')
    face = bme.faces.new(uniq)
    face.normal_update()
    return face


# ----------------------------------------------------------------------------- merging / splitting

def merge_verts(bme, verts, co=None):
    '''
    Merge vertices into one (bmesh pointmerge). Returns the surviving vertex.
    co: merge position (default: average). Faces that become degenerate are removed by BMesh.
    '''
    verts = list(dict.fromkeys(unwrap(v) for v in verts))
    _require_valid('merge_verts', verts)
    if len(verts) < 2:
        raise MeshOpError('merge_verts: needs at least 2 distinct vertices')
    if co is None:
        co = sum((v.co for v in verts), Vector()) / len(verts)
    _require_finite('merge_verts', co)
    with transaction(bme, 'merge_verts'):
        bmesh.ops.pointmerge(bme, verts=verts, merge_co=Vector(co))
        survivor = next((v for v in verts if v.is_valid), None)
        if survivor is None:
            raise MeshOpError('merge_verts: no vertex survived the merge')
        survivor.normal_update()
        for f in survivor.link_faces:
            f.normal_update()
    return survivor


def split_edge(bme, edge, vert=None, fac=0.5):
    '''Split `edge` at `fac` measured from `vert` (default: its first vertex). Returns (new_edge, new_vert).'''
    _require_valid('split_edge', [edge])
    edge = unwrap(edge)
    vert = unwrap(vert) if vert is not None else edge.verts[0]
    if vert not in edge.verts:
        raise MeshOpError('split_edge: the reference vertex is not on the edge')
    if not (0.0 < fac < 1.0):
        raise MeshOpError(f'split_edge: factor must be strictly between 0 and 1, got {fac}')
    was_selected = edge.select
    new_edge, new_vert = bmesh.utils.edge_split(edge, vert, fac)
    if was_selected:
        new_vert.select = True          # both halves keep the edge's selection; so must the new vert
    return new_edge, new_vert


def split_face(bme, face, v0, v1, coords=()):
    '''Split `face` with a new edge between two of its non-adjacent vertices. Returns the new face.'''
    _require_valid('split_face', [face, v0, v1])
    face, v0, v1 = unwrap(face), unwrap(v0), unwrap(v1)
    fverts = list(face.verts)
    if v0 not in fverts or v1 not in fverts:
        raise MeshOpError('split_face: both vertices must belong to the face')
    if v0 is v1:
        raise MeshOpError('split_face: both vertices are the same')
    i0, i1, n = fverts.index(v0), fverts.index(v1), len(fverts)
    if (i0 - i1) % n in (1, n - 1):
        raise MeshOpError('split_face: the vertices are adjacent (already joined by an edge of the face)')
    for c in coords:
        _require_finite('split_face', c)
    was_selected = face.select
    new_face, new_loop = bmesh.utils.face_split(face, v0, v1, coords=[Vector(c) for c in coords])
    if was_selected:                    # the dividing edge (and its new verts) belong to the selection
        face.select = True; new_face.select = True
    face.normal_update(); new_face.normal_update()
    return new_face


# ----------------------------------------------------------------------------- dissolving / deleting

def dissolve_edges(bme, edges, *, use_verts=True, use_face_split=False):
    edges = alive(edges)
    if not edges:
        return []
    with transaction(bme, 'dissolve_edges'):
        ret = bmesh.ops.dissolve_edges(bme, edges=edges, use_verts=use_verts, use_face_split=use_face_split)
    return alive(ret.get('region', []))


def dissolve_verts(bme, verts, *, use_face_split=False, use_boundary_tear=False):
    verts = alive(verts)
    if not verts:
        return
    with transaction(bme, 'dissolve_verts'):
        bmesh.ops.dissolve_verts(bme, verts=verts, use_face_split=use_face_split, use_boundary_tear=use_boundary_tear)


def dissolve_faces(bme, faces, *, use_verts=True):
    faces = alive(faces)
    if not faces:
        return []
    with transaction(bme, 'dissolve_faces'):
        ret = bmesh.ops.dissolve_faces(bme, faces=faces, use_verts=use_verts)
    return alive(ret.get('region', []))


def delete_faces(bme, faces, *, delete_loose_edges=True, delete_loose_verts=True, skip_hidden=True):
    '''Remove faces; optionally also edges/verts left without faces. Returns the number of faces removed.'''
    faces = [f for f in alive(faces) if not (skip_hidden and f.hide)]
    edges = {e for f in faces for e in f.edges}
    verts = {v for f in faces for v in f.verts}
    for f in faces:
        bme.faces.remove(f)
    if delete_loose_edges:
        for e in edges:
            if e.is_valid and not e.link_faces:
                bme.edges.remove(e)
    if delete_loose_verts:
        for v in verts:
            if v.is_valid and not v.link_faces:
                bme.verts.remove(v)
    return len(faces)


def delete_edges(bme, edges, *, delete_loose_verts=True, skip_hidden=True):
    edges = [e for e in alive(edges) if not (skip_hidden and e.hide)]
    verts = {v for e in edges for v in e.verts}
    for e in edges:
        if e.is_valid:          # removing an edge also removes its faces, never other edges
            bme.edges.remove(e)
    if delete_loose_verts:
        for v in verts:
            if v.is_valid and not v.link_edges:
                bme.verts.remove(v)
    return len(edges)


def delete_verts(bme, verts, *, skip_hidden=True):
    verts = [v for v in alive(verts) if not (skip_hidden and v.hide)]
    for v in verts:
        bme.verts.remove(v)
    return len(verts)


# ----------------------------------------------------------------------------- boundaries


def boundary_edges(bme, edges=None):
    edges = alive(edges) if edges is not None else bme.edges
    return [e for e in edges if len(e.link_faces) == 1]


def boundary_loops(edges):
    '''
    Order boundary/wire edges into vertex chains. Returns [(verts, closed)], each chain a
    list of BMVerts in walking order. Branching vertices end a chain.
    '''
    edges = set(alive(edges))
    loops = []
    while edges:
        start = next(iter(edges))
        chain_edges = {start}
        verts = list(start.verts)
        for forward in (True, False):
            while True:
                end = verts[-1] if forward else verts[0]
                nxt = [e for e in end.link_edges if e in edges and e not in chain_edges]
                if len(nxt) != 1:
                    break
                e = nxt[0]
                chain_edges.add(e)
                other = e.other_vert(end)
                if other is (verts[0] if forward else verts[-1]):
                    break           # closed
                if forward: verts.append(other)
                else: verts.insert(0, other)
        closed = len(verts) > 2 and edge_between(verts[0], verts[-1]) in chain_edges
        edges -= chain_edges
        loops.append((verts, closed))
    return loops


# ----------------------------------------------------------------------------- normals

def orient_face(face, reference_normal):
    '''Flip `face` if its normal points away from `reference_normal` (e.g. summed vertex normals).'''
    face = unwrap(face)
    n = polygon_normal([v.co for v in face.verts])
    if Vector(reference_normal).dot(n) < 0:
        face.normal_flip()
    face.normal_update()
    return face


def winding_vote(face):
    '''Neighbors' say on `face`'s winding: (agree, disagree) over the edges it shares with other
    faces (a consistent neighbor walks a shared edge the other way).'''
    face = unwrap(face)
    agree = disagree = 0
    for l in face.loops:
        for o in l.link_loops:
            if o.face is face: continue
            if o.vert is l.vert: disagree += 1
            else: agree += 1
    return agree, disagree


def orient_face_to_neighbors(face, reference_normal):
    '''Wind `face` as the faces around it are (a quad that closes a hole between faces); with no
    neighbors, or a tie, by `reference_normal` (orient_face).'''
    agree, disagree = winding_vote(face)
    if agree == disagree: return orient_face(face, reference_normal)
    face = unwrap(face)
    if disagree > agree: face.normal_flip()
    face.normal_update()
    return face


def update_normals(bme, *, faces=None, verts=None):
    '''Recompute normals of the given faces/verts and of everything touching them.'''
    faces = set(alive(faces or []))
    for v in alive(verts or []):
        faces |= set(v.link_faces)
    touched = {v for f in faces for v in f.verts} | set(alive(verts or []))
    for f in faces:
        f.normal_update()
    for v in touched:
        if not v.is_wire:
            v.normal_update()


def recalc_face_normals(bme, faces):
    faces = alive(faces)
    if faces:
        bmesh.ops.recalc_face_normals(bme, faces=faces)
        update_normals(bme, faces=faces)


# ----------------------------------------------------------------------------- validation

def validate(bme, *, faces=None, edges=None, min_area=0.0):
    '''
    Check (part of) the mesh; returns a list of plain-language problems (empty = OK).
    Checks: invalid references, faces with repeated or < 3 verts, faces without area,
    duplicate faces (same vertex set), edges shared by more than two faces.
    '''
    problems = []
    whole_mesh = faces is None
    if faces is None: faces = list(bme.faces)
    if edges is None: edges = list(bme.edges) if whole_mesh else {e for f in alive(faces) for e in f.edges}
    stale = [f for f in faces if not is_alive(f)]
    if stale:
        problems.append(f'{len(stale)} face reference(s) are no longer valid')
    seen = {}
    for f in alive(faces):
        vs = list(f.verts)
        if len(set(vs)) != len(vs) or len(vs) < 3:
            problems.append(f'face {f.index}: repeated or too few vertices')
        elif _face_area([v.co for v in vs]) <= min_area:
            problems.append(f'face {f.index}: no area')
        key = frozenset(vs)
        if key in seen:
            problems.append(f'faces {seen[key]} and {f.index}: same vertices (duplicate face)')
        seen[key] = f.index
    for e in alive(edges):
        if len(e.link_faces) > 2:
            problems.append(f'edge {e.index}: used by {len(e.link_faces)} faces (non-manifold)')
    return problems
