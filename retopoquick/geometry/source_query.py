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
Source geometry query engine: which objects are sources, and where their surface is.

- Identification and filtering: `find_sources()` with `SourceFilter` (all / object /
  collection / selected / selectable), visibility in the view layer, never the objects
  being edited.
- Geometry is the *evaluated* object (modifiers, shape keys, armatures; curves, surfaces
  and text when they produce faces), read through the depsgraph. Source objects and their
  data are never written to.
- Queries take and return WORLD-space values. Ray casts run in object space (exact for any
  affine transform). Nearest-point queries run in object space only for similarity
  transforms; for non-uniform scale/shear they use a world-space BVH, because the nearest
  point in object space is not the nearest point in world space there.
- Caching: BVHs are cached per object (building one costs about 0.3 s per million
  triangles and RetopoQuick queries every frame). An entry is invalidated by depsgraph
  geometry updates of the object or its data (mesh edits, modifier changes, shape keys,
  re-evaluation after unhide), by a changed object identity or data block, and wholesale on
  undo/redo/file load. Transforms are never cached: the matrix is read at query time.
  Visibility and filtering are re-evaluated on every `SourceIndex` refresh.

Depends on bpy/mathutils only (headless-testable).
'''

import math
from dataclasses import dataclass, field
from typing import Optional

import bpy
from bpy.app.handlers import persistent
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree

SUPPORTED_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META', 'CURVES'}


# ----------------------------------------------------------------------------- identification

@dataclass
class SourceFilter:
    '''
    mode:
      'ALL'        every visible candidate
      'OBJECT'     only the object named `name`
      'COLLECTION' only objects in the collection named `name` (nested collections included)
      'SELECTED'   only selected objects
      'SELECTABLE' only objects that are selectable (not disabled for selection in the outliner)
    '''
    mode: str = 'ALL'
    name: str = ''

    def accepts(self, obj, view_layer):
        if self.mode == 'ALL':
            return True
        if self.mode == 'OBJECT':
            return obj.name == self.name
        if self.mode == 'COLLECTION':
            coll = bpy.data.collections.get(self.name)
            return coll is not None and obj.name in coll.all_objects
        if self.mode == 'SELECTED':
            return obj.select_get(view_layer=view_layer)
        if self.mode == 'SELECTABLE':
            return not obj.hide_select
        raise ValueError(f'unknown source filter mode {self.mode!r}')


def _evaluated_has_faces(obj, depsgraph):
    eobj = obj.evaluated_get(depsgraph)
    try:
        me = eobj.to_mesh()
    except RuntimeError:
        return False
    try:
        return me is not None and len(me.polygons) > 0
    finally:
        eobj.to_mesh_clear()


def is_source_candidate(obj, *, view_layer, depsgraph=None, exclude=(), mesh_only=False):
    '''
    Rules: in the view layer and visible there, supported type, not excluded (the objects
    being edited), and producing faces after evaluation. Non-mesh types and meshes whose
    faces only come from modifiers are checked through the depsgraph.
    '''
    if obj is None or obj in exclude:
        return False
    if obj.type not in SUPPORTED_TYPES or (mesh_only and obj.type != 'MESH'):
        return False
    if view_layer.objects.get(obj.name) is not obj:
        return False
    if not obj.visible_get(view_layer=view_layer):
        return False
    if obj.mode == 'EDIT':
        return False
    if obj.type == 'MESH' and len(obj.data.polygons) > 0:
        return True
    if obj.type == 'MESH' and not obj.modifiers:
        return False
    depsgraph = depsgraph or bpy.context.evaluated_depsgraph_get()
    return _evaluated_has_faces(obj, depsgraph)


def find_sources(context=None, *, exclude=(), source_filter=None, mesh_only=False):
    '''Source objects in the context's view layer, sorted by name.'''
    context = context or bpy.context
    view_layer = context.view_layer
    source_filter = source_filter or SourceFilter()
    depsgraph = None
    out = []
    for obj in view_layer.objects:
        if not source_filter.accepts(obj, view_layer):
            continue
        if obj.type != 'MESH' or not obj.data.polygons:
            depsgraph = depsgraph or context.evaluated_depsgraph_get()
        if is_source_candidate(obj, view_layer=view_layer, depsgraph=depsgraph, exclude=exclude, mesh_only=mesh_only):
            out.append(obj)
    return sorted(out, key=lambda o: o.name)


# ----------------------------------------------------------------------------- geometry

def _is_similarity(m3, tol=1e-6):
    '''True for rotation * uniform scale (nearest points in object space map to world space).'''
    c = [m3.col[i] for i in range(3)]
    l2 = [x.length_squared for x in c]
    if max(l2) <= 0:
        return False
    if max(abs(l2[0] - l2[1]), abs(l2[0] - l2[2])) > tol * max(l2):
        return False
    return all(abs(c[i].dot(c[j])) <= tol * max(l2) for i, j in ((0, 1), (0, 2), (1, 2)))


@dataclass
class Hit:
    location: Vector            # world space
    normal: Vector              # world space, unit length, as stored on the face (not flipped toward the ray)
    face_index: int             # polygon index of the evaluated mesh
    distance: float             # world-space distance from the query point / ray origin
    object: object = None       # source bpy.types.Object


def geometry_checksum(obj, depsgraph):
    """What the evaluated geometry is (vertex and face counts, a hash of the vertex positions): about
    10 ms for a million vertices. Blender reports every object's geometry as updated after an undo /
    redo; this tells whether a source really changed."""
    try:
        import numpy as np
        me = obj.evaluated_get(depsgraph).data
        if not isinstance(me, bpy.types.Mesh): return None
        n = len(me.vertices)
        co = np.empty(n * 3, dtype=np.float32)
        me.vertices.foreach_get('co', co)
        return (n, len(me.polygons), hash(co.tobytes()))
    except Exception:
        return None


class SourceGeometry:
    '''Evaluated geometry of one source object, in object space, with an object-space BVH.'''

    def __init__(self, obj, depsgraph):
        self.name = obj.name
        self.session_uid = obj.session_uid
        self.data_name = obj.data.name if obj.data else None
        self.data_ptr = obj.data.as_pointer() if obj.data else 0
        self.bvh = BVHTree.FromObject(obj, depsgraph)      # evaluated, object space, polygon indices
        self.checksum = geometry_checksum(obj, depsgraph)
        self._face_data = None                               # read lazily from the evaluated mesh
        self._world_bvh = None                               # (matrix key, BVH) for non-similarity transforms

    # --- evaluated mesh data (read only when face information is requested) -----------

    def _face_data_for(self, obj, depsgraph):
        if self._face_data is None:
            eobj = obj.evaluated_get(depsgraph)
            me = eobj.to_mesh()
            try:
                verts = [v.co.copy() for v in me.vertices]
                polys = [tuple(p.vertices) for p in me.polygons]
                normals = [p.normal.copy() for p in me.polygons]
            finally:
                eobj.to_mesh_clear()
            self._face_data = (verts, polys, normals)
        return self._face_data

    def world_bvh(self, obj, depsgraph):
        key = tuple(round(x, 9) for row in obj.matrix_world for x in row)
        if self._world_bvh is None or self._world_bvh[0] != key:
            verts, polys, _ = self._face_data_for(obj, depsgraph)
            m = obj.matrix_world
            self._world_bvh = (key, BVHTree.FromPolygons([m @ v for v in verts], polys))
        return self._world_bvh[1]


class SourceCache:
    '''
    Per-object geometry cache, invalidated through depsgraph updates.

    `install()` registers the handlers (idempotent); `uninstall()` removes them. Without the
    handlers (e.g. before install) entries are still validated by object identity and data
    block, but edits of mesh data would go unnoticed, so callers must install first.
    '''

    def __init__(self):
        self._entries = {}
        self._dirty = set()
        self._edit_undo = False          # right after an Edit Mode undo / redo step (see _on_undo)
        self._generation = {}          # object name -> count of its geometry changes (depsgraph)
        self._content = {}               # object name -> count of real changes of its geometry (rebuilds)
        self.stats = {'builds': 0, 'hits': 0, 'invalidations': 0, 'clears': 0}

    # --- handlers ---------------------------------------------------------------------

    def install(self):
        # every installed cache is notified (the handlers used to update only the global
        # CACHE, so any other instance silently kept stale geometry)
        _INSTALLED.add(self)
        for lst, fn in _handler_pairs():
            if fn not in lst:
                lst.append(fn)

    def uninstall(self):
        _INSTALLED.discard(self)
        if not _INSTALLED:
            for lst, fn in _handler_pairs():
                while fn in lst:
                    lst.remove(fn)
        self.clear()

    def is_installed(self):
        return self in _INSTALLED and all(fn in lst for lst, fn in _handler_pairs())

    def note_depsgraph(self, depsgraph):
        edit_undo = self._edit_undo
        for u in depsgraph.updates:
            if not u.is_updated_geometry:
                continue
            idb = u.id
            if edit_undo and not _in_edit_mode(idb):
                # Blender reports every object as updated after an undo / redo; an Edit Mode step
                # changes only the meshes in Edit Mode (checking a million-vertex source took ~50 ms)
                continue
            if isinstance(idb, bpy.types.Object):
                self._mark(idb.name)
            elif isinstance(idb, bpy.types.ID):
                # data block (mesh, curve, ...) changed: every cached object using it is stale
                for name, entry in list(self._entries.items()):
                    if entry.data_name == idb.name:
                        self._mark(name)

    def _mark(self, name):
        self._dirty.add(name)
        self._generation[name] = self._generation.get(name, 0) + 1

    def generation(self, name):
        '''How many times the object's geometry changed (depsgraph): a key for data derived from it.'''
        return self._generation.get(name, 0)

    def revalidate(self):
        '''After Blender's undo / redo: drop only the entries whose object is gone or whose data block
        was replaced (undo re-reads the data blocks it changes; the ones it does not change keep their
        address). Rebuilding every source BVH on each undo froze dense scenes for seconds.'''
        for name, entry in list(self._entries.items()):
            obj = bpy.data.objects.get(name)
            ptr = obj.data.as_pointer() if (obj is not None and obj.data) else 0
            if obj is None or obj.session_uid != entry.session_uid or ptr != entry.data_ptr:
                del self._entries[name]
                self._mark(name)

    def clear(self):
        self._edit_undo = False
        self._entries.clear()
        self._dirty.clear()
        self.stats['clears'] += 1

    # --- access -----------------------------------------------------------------------

    def get(self, obj, depsgraph):
        name = obj.name
        entry = self._entries.get(name)
        stale = (entry is None or name in self._dirty
                 or entry.session_uid != obj.session_uid
                 or entry.data_name != (obj.data.name if obj.data else None)
                 or entry.data_ptr != (obj.data.as_pointer() if obj.data else 0))
        if (stale and entry is not None and name in self._dirty and entry.session_uid == obj.session_uid
                and entry.data_name == (obj.data.name if obj.data else None)
                and entry.data_ptr == (obj.data.as_pointer() if obj.data else 0)
                and entry.checksum is not None and geometry_checksum(obj, depsgraph) == entry.checksum):
            # reported as updated (e.g. after an undo), but the same geometry: kept
            self._dirty.discard(name)
            self.stats['kept'] = self.stats.get('kept', 0) + 1
            stale = False
        if stale:
            if entry is not None:
                self.stats['invalidations'] += 1
            entry = SourceGeometry(obj, depsgraph)
            self._entries[name] = entry
            self._dirty.discard(name)
            self.stats['builds'] += 1
            self._content[name] = self._content.get(name, 0) + 1
        else:
            self.stats['hits'] += 1
        return entry

    def content_version(self, name):
        """Changes when the cached geometry of the object was really rebuilt: a key for derived data."""
        return self._content.get(name, 0)

    def prune(self, keep_names):
        '''Drop entries of objects that are no longer sources (deleted, hidden, filtered out).'''
        for name in list(self._entries):
            if name not in keep_names:
                del self._entries[name]
                self._dirty.discard(name)


_INSTALLED = set()
CACHE = SourceCache()


def _handler_pairs():
    h = bpy.app.handlers
    return ((h.depsgraph_update_post, _on_depsgraph_update),
            (h.undo_pre, _on_undo_pre), (h.redo_pre, _on_undo_pre),
            (h.undo_post, _on_undo), (h.redo_post, _on_undo), (h.load_post, _on_reset))


@persistent
def _on_depsgraph_update(scene, depsgraph):
    for cache in list(_INSTALLED):
        cache.note_depsgraph(depsgraph)


@persistent
def _on_reset(*_args):
    # a file was loaded: nothing cached can be trusted
    for cache in list(_INSTALLED):
        cache.clear()


def _edit_state():
    '''(mode, names of the objects in Edit Mode): the same before and after an undo / redo step means
    the step was an Edit Mode step (leaving or entering Edit Mode changes it).'''
    try:
        ctx = bpy.context
        if ctx.mode != 'EDIT_MESH': return (ctx.mode, frozenset())
        return (ctx.mode, frozenset(o.name for o in ctx.view_layer.objects if o.mode == 'EDIT'))
    except Exception:
        return None


def _in_edit_mode(idb):
    if isinstance(idb, bpy.types.Object): return idb.mode == 'EDIT'
    return bool(getattr(idb, 'is_editmode', False))


_UNDO_PRE = [None]


@persistent
def _on_undo_pre(*_args):
    _UNDO_PRE[0] = _edit_state()


def _end_edit_undo():
    for cache in list(_INSTALLED):
        cache._edit_undo = False
    return None


@persistent
def _on_undo(*_args):
    # undo / redo replace only the data blocks they change
    state, pre = _edit_state(), _UNDO_PRE[0]
    _UNDO_PRE[0] = None
    edit_undo = state is not None and state == pre and state[0] == 'EDIT_MESH'
    for cache in list(_INSTALLED):
        cache.revalidate()
        cache._edit_undo = edit_undo
    if edit_undo:
        # the updates Blender reports for this step come with the next depsgraph evaluation (before
        # the next timer); a real change after that is noted as usual
        if bpy.app.timers.is_registered(_end_edit_undo): bpy.app.timers.unregister(_end_edit_undo)
        bpy.app.timers.register(_end_edit_undo, first_interval=0.0)


def uninstall_all():
    '''Remove every handler (add-on unregister).'''
    for cache in list(_INSTALLED):
        cache.uninstall()
    for lst, fn in _handler_pairs():
        while fn in lst:
            lst.remove(fn)


# ----------------------------------------------------------------------------- queries

class WorldBVH:
    '''Object-space BVHs of similarity-transformed sources, asked in world space like one BVHTree.'''

    def __init__(self, parts):
        '''parts: [(bvh, matrix_world)]'''
        self._parts = []
        for bvh, m in parts:
            m3 = m.to_3x3()
            facing = m3 if m3.determinant() > 0 else m3 * -1.0          # (the winding's normal, also when mirrored)
            self._parts.append((bvh, m.copy(), m.inverted(), facing, m3.col[0].length))

    def ray_cast(self, origin, direction, max_dist=1.0e30):
        '''Like BVHTree.ray_cast; the index is the polygon's in its own source.'''
        best = (None, None, None, None)
        for bvh, m, inv, facing, scale in self._parts:
            hit = bvh.ray_cast(inv @ origin, inv.to_3x3() @ direction, max_dist / scale)
            best = self._nearer(best, hit, origin, m, facing)
        return best

    def find_nearest(self, point, max_dist=1.0e30):
        '''Like BVHTree.find_nearest; the index is the polygon's in its own source.'''
        best = (None, None, None, None)
        for bvh, m, inv, facing, scale in self._parts:
            best = self._nearer(best, bvh.find_nearest(inv @ point, max_dist / scale), point, m, facing)
        return best

    @staticmethod
    def _nearer(best, hit, origin, m, facing):
        if hit[0] is None: return best
        p = m @ hit[0]
        dist = (p - origin).length
        if best[0] is not None and best[3] <= dist: return best
        return p, (facing @ hit[1]).normalized(), hit[2], dist


def shared_bvh(objects, depsgraph=None, cache=None):
    '''The cached BVHs of the sources as one world-space BVH, or None when a transform rules it out
    (non-uniform scale: the nearest point differs between the spaces).'''
    depsgraph = depsgraph or bpy.context.evaluated_depsgraph_get()
    parts = [((cache or CACHE).get(o, depsgraph).bvh, o.matrix_world) for o in objects]
    if len(parts) == 1 and parts[0][1] == Matrix.Identity(4): return parts[0][0]
    if not parts or not all(_is_similarity(m.to_3x3()) for _, m in parts): return None
    return WorldBVH(parts)


class SourceIndex:
    '''
    World-space queries against a set of source objects.

    Build with `SourceIndex.from_context(...)` (finds sources by the rules above) or with
    an explicit object list. Call `refresh()` after the scene may have changed; queries
    themselves always use the current transforms.
    '''

    def __init__(self, objects, *, context=None, cache=None):
        self.context = context or bpy.context
        self.cache = cache or CACHE
        self.cache.install()
        self._names = [o.name for o in objects]
        self._finder = None            # set by from_context(): re-identifies sources on refresh
        self._sources = []
        self._xforms = {}              # name -> derived matrices, recomputed whenever matrix_world differs
        self.refresh()

    @classmethod
    def from_context(cls, context=None, *, exclude=(), source_filter=None, mesh_only=False, cache=None):
        context = context or bpy.context
        exclude_names = {o.name for o in exclude}
        def finder():
            excl = [bpy.data.objects[n] for n in exclude_names if n in bpy.data.objects]
            return find_sources(context, exclude=excl, source_filter=source_filter, mesh_only=mesh_only)
        index = cls(finder(), context=context, cache=cache)
        index._finder = finder
        return index

    def refresh(self):
        '''
        Re-identify sources (visibility, filter, deletion) and revalidate cached geometry.
        An index built from an explicit object list keeps that list, minus objects that were
        deleted or are no longer visible in the view layer.
        '''
        depsgraph = self.context.evaluated_depsgraph_get()     # runs pending evaluation -> handlers
        self.depsgraph = depsgraph
        view_layer = self.context.view_layer
        if self._finder is not None:
            objs = self._finder()
            self._names = [o.name for o in objs]
        else:
            objs = [bpy.data.objects.get(n) for n in self._names]
            objs = [o for o in objs if o is not None and view_layer.objects.get(o.name) is o
                    and o.visible_get(view_layer=view_layer)]
        self._sources = [(o, self.cache.get(o, depsgraph)) for o in objs]
        self.cache.prune(set(bpy.data.objects.keys()))           # forget deleted objects
        return self

    @property
    def objects(self):
        return [o for o, _ in self._sources]

    # --- coordinate conversion --------------------------------------------------------

    def _xf(self, obj):
        '''(M, M^-1, M^-1 3x3, normal matrix, is_similarity, uniform scale) for the CURRENT matrix.'''
        m = obj.matrix_world.copy()        # copy: the RNA matrix is a live view, a stored one always compares equal
        cached = self._xforms.get(obj.name)
        if cached is None or cached[0] != m:
            minv = m.inverted_safe()
            m3 = m.to_3x3()
            sim = _is_similarity(m3)
            cached = (m, minv, minv.to_3x3(), m3.inverted_safe().transposed(), sim, m3.col[0].length)
            self._xforms[obj.name] = cached
        return cached

    @staticmethod
    def world_to_local(obj, point):
        return obj.matrix_world.inverted_safe() @ Vector(point)

    @staticmethod
    def local_to_world(obj, point):
        return obj.matrix_world @ Vector(point)

    @staticmethod
    def local_normal_to_world(obj, normal):
        n = obj.matrix_world.to_3x3().inverted_safe().transposed() @ Vector(normal)
        return n.normalized() if n.length > 0 else n

    # --- ray casting --------------------------------------------------------------------

    def _raycast_one(self, obj, geom, origin, direction, max_distance):
        m, minv, minv3, nrm, _, _ = self._xf(obj)
        o_l = minv @ origin
        d_l = minv3 @ direction
        scale = d_l.length
        if scale <= 0:
            return None
        d_l /= scale
        max_l = max_distance * scale if math.isfinite(max_distance) else max_distance
        p_l, n_l, idx, _ = geom.bvh.ray_cast(o_l, d_l, max_l if math.isfinite(max_l) else 1.0e30)
        if p_l is None:
            return None
        p_w = m @ p_l
        n_w = nrm @ n_l
        if n_w.length > 0: n_w.normalize()
        return Hit(p_w, n_w, idx, (p_w - origin).length, obj)

    def raycast(self, origin, direction, max_distance=math.inf, *, ignore_backface=False, max_backface_skips=20):
        '''Closest hit over all sources (world space), or None.'''
        origin, direction = Vector(origin), Vector(direction).normalized()
        best = None
        for obj, geom in self._sources:
            o, remaining = origin.copy(), max_distance
            for _ in range(max_backface_skips + 1):
                hit = self._raycast_one(obj, geom, o, direction, remaining)
                if hit is None:
                    break
                if ignore_backface and hit.normal.dot(direction) > 0:
                    step = (hit.location - o).length + 1e-6
                    o = hit.location + direction * 1e-6
                    remaining = remaining - step if math.isfinite(remaining) else remaining
                    continue
                hit.distance = (hit.location - origin).length
                if best is None or hit.distance < best.distance:
                    best = hit
                break
        return best

    def raycast_all(self, origin, direction, max_distance=math.inf):
        '''Every surface crossing along the ray over all sources, nearest first.'''
        origin, direction = Vector(origin), Vector(direction).normalized()
        hits = []
        for obj, geom in self._sources:
            o, remaining = origin.copy(), max_distance
            last = None
            for _ in range(10000):
                hit = self._raycast_one(obj, geom, o, direction, remaining)
                if hit is None:
                    break
                hit.distance = (hit.location - origin).length
                # a ray through a vertex or edge hits every face sharing it at the same point:
                # that is one surface crossing, not several
                if last is None or abs(hit.distance - last) > 1e-5 * max(1.0, hit.distance):
                    hits.append(hit)
                    last = hit.distance
                step = (hit.location - o).length + 1e-6
                o = hit.location + direction * 1e-6
                if math.isfinite(remaining):
                    remaining -= step
                    if remaining <= 0:
                        break
        return sorted(hits, key=lambda h: h.distance)

    def hit_any(self, origin, direction, max_distance=math.inf, *, ignore_backface=False):
        return self.raycast(origin, direction, max_distance, ignore_backface=ignore_backface) is not None

    # --- nearest point --------------------------------------------------------------------

    def nearest(self, point, max_distance=math.inf):
        '''Closest surface point over all sources (world space), or None.'''
        point = Vector(point)
        best = None
        for obj, geom in self._sources:
            m, minv, _, nrm, sim, s = self._xf(obj)
            if sim:
                p_l = minv @ point
                max_l = max_distance / s if math.isfinite(max_distance) else 1.0e30
                p_l, n_l, idx, _ = geom.bvh.find_nearest(p_l, max_l)
                if p_l is None:
                    continue
                p_w, n_w = m @ p_l, (nrm @ n_l).normalized()
            else:
                p_w, n_w, idx, _ = geom.world_bvh(obj, self.depsgraph).find_nearest(
                    point, max_distance if math.isfinite(max_distance) else 1.0e30)
                if p_w is None:
                    continue
                n_w = n_w.normalized()
            d = (p_w - point).length
            if d <= max_distance and (best is None or d < best.distance):
                best = Hit(p_w, n_w, idx, d, obj)
        return best

    # --- face and edge information ---------------------------------------------------------

    def face_info(self, hit):
        '''World-space vertices, edges and normal of the evaluated face a Hit refers to.'''
        geom = next(g for o, g in self._sources if o == hit.object)
        verts, polys, normals = geom._face_data_for(hit.object, self.depsgraph)
        m = hit.object.matrix_world
        idx = list(polys[hit.face_index])
        wv = [m @ verts[i] for i in idx]
        return {
            'vertices': wv,
            'edges': [(wv[i], wv[(i + 1) % len(wv)]) for i in range(len(wv))],
            'normal': self.local_normal_to_world(hit.object, normals[hit.face_index]),
        }
