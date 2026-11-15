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
Shared snapping: where should a point go, given a cursor (screen space) or a 3D point
(world space)?

Targets (SnapKind):
  SURFACE          source surface under the cursor (ray cast)
  NEAREST          nearest source surface point (world-space snapping)
  SOURCE_VERTEX    a vertex of the evaluated source mesh
  FEATURE_VERTEX   a corner of the detected feature edges (CAD)
  FEATURE_EDGE     closest point on a detected feature edge (CAD)
  FEATURE_MIDPOINT midpoint of a detected feature edge (CAD)
  TARGET_VERTEX / TARGET_EDGE / TARGET_MIDPOINT   retopology geometry supplied by the caller

Rules
- Sources come from a SourceIndex: hidden, filtered-out and excluded objects are never
  candidates.
- Screen-space tolerance is in pixels and therefore independent of zoom; world-space
  tolerance is a distance. A candidate exactly at the tolerance is accepted.
- Priority: candidates are grouped by kind; the first kind in `priority` that has a
  candidate within tolerance wins, and within a kind the closest candidate wins. Ties are
  broken by a stable order (distance, then kind order, then element index).
- Screen-space element snapping needs a surface point under the cursor: candidates are
  searched in world space around that point (radius = tolerance converted to world size at
  that depth) and must be visible from the eye (not behind other source geometry).
- Retopology candidates listed in `exclude` (e.g. the vertices being moved and their edges)
  are never offered: no self-snapping.
- Feature detection is optional and lazy. Results are stored on the cached SourceGeometry,
  so they share its invalidation (mesh edits, modifier changes, undo, ...). Organic
  workflows that do not enable feature snapping pay nothing.

Depends on bpy/mathutils/numpy and rfmesh.source_query only.
'''

import math
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

import numpy as np
from mathutils import Vector
from mathutils.kdtree import KDTree
from mathutils.geometry import intersect_point_line

from .source_query import SourceIndex


class SnapKind:
    SURFACE = 'SURFACE'
    NEAREST = 'NEAREST'
    SOURCE_VERTEX = 'SOURCE_VERTEX'
    FEATURE_VERTEX = 'FEATURE_VERTEX'
    FEATURE_EDGE = 'FEATURE_EDGE'
    FEATURE_MIDPOINT = 'FEATURE_MIDPOINT'
    TARGET_VERTEX = 'TARGET_VERTEX'
    TARGET_EDGE = 'TARGET_EDGE'
    TARGET_MIDPOINT = 'TARGET_MIDPOINT'


PRIORITY_PRESETS = {
    # points first (corners, vertices), then edges, then the plain surface
    'VERTEX_FIRST': (SnapKind.TARGET_VERTEX, SnapKind.FEATURE_VERTEX, SnapKind.SOURCE_VERTEX,
                     SnapKind.FEATURE_MIDPOINT, SnapKind.TARGET_MIDPOINT,
                     SnapKind.TARGET_EDGE, SnapKind.FEATURE_EDGE, SnapKind.SURFACE, SnapKind.NEAREST),
    # edges first: slide along hard edges, corners only when exactly on them
    'EDGE_FIRST':   (SnapKind.TARGET_VERTEX, SnapKind.FEATURE_EDGE, SnapKind.TARGET_EDGE,
                     SnapKind.FEATURE_VERTEX, SnapKind.SOURCE_VERTEX, SnapKind.FEATURE_MIDPOINT,
                     SnapKind.TARGET_MIDPOINT, SnapKind.SURFACE, SnapKind.NEAREST),
}

FEATURE_SHARP = 1
FEATURE_CREASE = 2
FEATURE_SEAM = 4
FEATURE_MARKED_SHARP = 8
FEATURE_BOUNDARY = 16


# ----------------------------------------------------------------------------- feature detection

@dataclass(frozen=True)
class FeatureSettings:
    sharp_angle_deg: float = 30.0      # dihedral angle above which an edge is a feature (<= 0: off)
    crease: bool = True                # edges with crease > 0
    seam: bool = True                  # UV seams
    marked_sharp: bool = True          # edges marked sharp
    boundary: bool = False             # open boundary edges


class Features:
    '''Feature edges and corner vertices of one source, in object space.'''

    def __init__(self, verts, edges, flags):
        self.verts = verts                  # (N, 3) float64, object space
        self.edges = edges                  # (M, 2) int, feature edges only
        self.flags = flags                  # (M,) bitmask of FEATURE_*
        m = len(edges)
        a, b = (verts[edges[:, 0]], verts[edges[:, 1]]) if m else (np.zeros((0, 3)), np.zeros((0, 3)))
        self.mid = (a + b) * 0.5
        self.half_len = np.linalg.norm(b - a, axis=1) * 0.5 if m else np.zeros(0)
        self.max_half_len = float(self.half_len.max()) if m else 0.0
        self.kd_mid = KDTree(m)
        for i, p in enumerate(self.mid):
            self.kd_mid.insert(p, i)
        self.kd_mid.balance()
        # corners: feature-edge endpoints that do not continue straight through
        corners = []
        if m:
            inc = {}
            for i, (u, v) in enumerate(edges):
                inc.setdefault(int(u), []).append((i, int(v)))
                inc.setdefault(int(v), []).append((i, int(u)))
            for vi, lst in inc.items():
                if len(lst) != 2:
                    corners.append(vi)
                    continue
                d0 = verts[lst[0][1]] - verts[vi]
                d1 = verts[lst[1][1]] - verts[vi]
                n0, n1 = np.linalg.norm(d0), np.linalg.norm(d1)
                if n0 == 0 or n1 == 0 or np.dot(d0, d1) / (n0 * n1) > -math.cos(math.radians(30)):
                    corners.append(vi)          # bends by more than 30 degrees
        self.corners = np.array(sorted(corners), dtype=np.int64)
        self.kd_corner = KDTree(len(self.corners))
        for i, vi in enumerate(self.corners):
            self.kd_corner.insert(verts[vi], i)
        self.kd_corner.balance()

    def __len__(self):
        return len(self.edges)

    def count(self, flag):
        return int(np.count_nonzero(self.flags & flag))


def _read_bool(collection, attr, n):
    out = np.zeros(n, dtype=bool)
    if n:
        try:
            collection.foreach_get(attr, out)
        except (AttributeError, TypeError, RuntimeError):
            pass
    return out


def detect_features(mesh, settings: FeatureSettings) -> Features:
    '''Vectorized feature-edge detection on an (evaluated) bpy Mesh.'''
    nv, ne, nl, npoly = len(mesh.vertices), len(mesh.edges), len(mesh.loops), len(mesh.polygons)
    co = np.empty(nv * 3, dtype=np.float64); mesh.vertices.foreach_get('co', co); co = co.reshape(-1, 3)
    ev = np.empty(ne * 2, dtype=np.int64); mesh.edges.foreach_get('vertices', ev); ev = ev.reshape(-1, 2)
    flags = np.zeros(ne, dtype=np.int64)
    # faces per edge (count, and the first two faces) from loops
    loop_edge = np.empty(nl, dtype=np.int64); mesh.loops.foreach_get('edge_index', loop_edge)
    lstart = np.empty(npoly, dtype=np.int64); mesh.polygons.foreach_get('loop_start', lstart)
    ltotal = np.empty(npoly, dtype=np.int64); mesh.polygons.foreach_get('loop_total', ltotal)
    loop_poly = np.repeat(np.arange(npoly), ltotal)
    counts = np.bincount(loop_edge, minlength=ne)
    if settings.boundary:
        flags[counts == 1] |= FEATURE_BOUNDARY
    if settings.sharp_angle_deg > 0 and npoly:
        pn = np.empty(npoly * 3, dtype=np.float64); mesh.polygons.foreach_get('normal', pn); pn = pn.reshape(-1, 3)
        order = np.argsort(loop_edge, kind='stable')
        e_sorted, p_sorted = loop_edge[order], loop_poly[order]
        first = np.searchsorted(e_sorted, np.arange(ne), side='left')
        two = counts == 2
        idx = np.nonzero(two)[0]
        f0 = p_sorted[first[idx]]
        f1 = p_sorted[first[idx] + 1]
        cosang = np.einsum('ij,ij->i', pn[f0], pn[f1])
        sharp = cosang < math.cos(math.radians(settings.sharp_angle_deg))
        flags[idx[sharp]] |= FEATURE_SHARP
    if settings.seam:
        flags[_read_bool(mesh.edges, 'use_seam', ne)] |= FEATURE_SEAM
    if settings.marked_sharp:
        flags[_read_bool(mesh.edges, 'use_edge_sharp', ne)] |= FEATURE_MARKED_SHARP
    if settings.crease:
        attr = mesh.attributes.get('crease_edge')
        if attr is not None and attr.domain == 'EDGE' and ne:
            cr = np.empty(ne, dtype=np.float32); attr.data.foreach_get('value', cr)
            flags[cr > 0] |= FEATURE_CREASE
    keep = np.nonzero(flags)[0]
    return Features(co, ev[keep], flags[keep])


def features_for(index: SourceIndex, obj, geom, settings: FeatureSettings) -> Features:
    '''Features of a source, cached on its SourceGeometry (same invalidation as the BVH).'''
    cache = geom.__dict__.setdefault('_features', {})
    if settings not in cache:
        eobj = obj.evaluated_get(index.depsgraph)
        me = eobj.to_mesh()
        try:
            cache[settings] = detect_features(me, settings)
        finally:
            eobj.to_mesh_clear()
    return cache[settings]


def _source_vertex_tree(index, obj, geom):
    if getattr(geom, '_vert_kd', None) is None:
        verts, _, _ = geom._face_data_for(obj, index.depsgraph)
        kd = KDTree(len(verts))
        for i, v in enumerate(verts):
            kd.insert(v, i)
        kd.balance()
        geom._vert_kd = kd
    return geom._vert_kd


# ----------------------------------------------------------------------------- projection strategy

def choose_projection(vert_normals: Sequence[Vector], view_direction: Vector, *, many=32, facing_dot=0.2):
    '''
    Automatic strategy for putting moved vertices back on the source (RetopoFlow 4 behavior):
    'PROJECT' (cast along the view ray) for a few vertices facing the viewer, otherwise
    'NEAREST' (closest surface point), which keeps vertices that face away or that are moved
    in large numbers from jumping to whatever surface is in front of them.
    '''
    if len(vert_normals) > many:
        return 'NEAREST'
    v = Vector(view_direction).normalized()
    if any(Vector(n).dot(-v) < facing_dot for n in vert_normals):
        return 'NEAREST'
    return 'PROJECT'


# ----------------------------------------------------------------------------- snapping

@dataclass
class SnapResult:
    kind: str
    location: Vector                  # world space
    normal: Optional[Vector]          # world space (surface normal at the location), may be None
    screen_distance: Optional[float]  # pixels (screen-space snapping)
    world_distance: float             # from the query point / surface hit
    object: object = None             # source object, or None for retopology targets
    element: object = None            # vertex/edge index (source) or caller's element (target)
    feature_flags: int = 0


@dataclass
class TargetGeometry:
    '''Retopology elements offered for snapping (world space). Elements in `exclude` are skipped.'''
    verts: Sequence = ()              # [(element, Vector)]
    edges: Sequence = ()              # [(element, Vector a, Vector b, (vert_elem_a, vert_elem_b))]
    exclude: set = field(default_factory=set)


@dataclass
class SnapSettings:
    kinds: tuple = (SnapKind.SURFACE,)          # which targets are enabled
    priority: tuple = PRIORITY_PRESETS['VERTEX_FIRST']
    pixel_tolerance: float = 10.0
    world_tolerance: float = 0.01
    features: FeatureSettings = FeatureSettings()
    occlusion: bool = True                      # screen space: skip candidates hidden behind sources
    ignore_backface: bool = False


class Snapper:
    '''
    Screen-space snapping needs two callables from the view:
        to_screen(world Vector) -> 2D Vector (pixels) or None (behind the eye)
        ray(screen xy) -> (origin Vector, direction Vector)   (world space)
    '''

    def __init__(self, index: SourceIndex, *, to_screen: Callable = None, ray: Callable = None):
        self.index = index
        self.to_screen = to_screen
        self.ray = ray
        self.stats = {'queries': 0, 'candidates': 0}

    # --- helpers ---------------------------------------------------------------------------

    def _visible(self, eye, point, obj_tol):
        '''No source surface between the eye and the point (except at the point itself).'''
        d = point - eye
        dist = d.length
        if dist <= obj_tol:
            return True
        hit = self.index.raycast(eye, d / dist, dist - obj_tol)
        return hit is None

    def _sources(self):
        return self.index._sources

    # --- screen space ------------------------------------------------------------------------

    def snap_screen(self, xy, settings: SnapSettings, target: TargetGeometry = None) -> Optional[SnapResult]:
        self.stats['queries'] += 1
        xy = Vector(xy)
        origin, direction = self.ray(xy)
        origin, direction = Vector(origin), Vector(direction).normalized()
        surface = self.index.raycast(origin, direction, ignore_backface=settings.ignore_backface)
        enabled = set(settings.kinds)
        cands = {k: [] for k in settings.priority}

        def offer(kind, loc, normal, obj, elem, flags=0, world_d=0.0):
            if kind not in enabled or kind not in cands:
                return
            s = self.to_screen(loc)
            if s is None:
                return
            sd = (Vector(s) - xy).length
            if sd <= settings.pixel_tolerance:
                self.stats['candidates'] += 1
                cands[kind].append(SnapResult(kind, Vector(loc), normal, sd, world_d, obj, elem, flags))

        if surface is not None:
            offer(SnapKind.SURFACE, surface.location, surface.normal, surface.object, surface.face_index,
                  world_d=surface.distance)
            # world radius matching the pixel tolerance at the surface depth
            s0 = self.to_screen(surface.location)
            probe = surface.location + (direction.orthogonal().normalized() * max(surface.distance, 1e-6) * 1e-3)
            s1 = self.to_screen(probe)
            if s0 is not None and s1 is not None and (Vector(s1) - Vector(s0)).length > 0:
                world_per_px = (probe - surface.location).length / (Vector(s1) - Vector(s0)).length
            else:
                world_per_px = 0.0
            radius = settings.pixel_tolerance * world_per_px * 1.5
            if radius > 0:
                self._offer_source_elements(surface.location, radius, settings, origin, offer)
        if target is not None:
            self._offer_target(target, settings, offer, xy)

        for kind in settings.priority:
            if cands.get(kind):
                order = {k: i for i, k in enumerate(settings.priority)}
                return min(cands[kind], key=lambda r: (r.screen_distance, order[r.kind], str(r.element)))
        return None

    def _offer_source_elements(self, center_w, radius_w, settings, eye, offer):
        enabled = set(settings.kinds)
        want_feat = enabled & {SnapKind.FEATURE_EDGE, SnapKind.FEATURE_VERTEX, SnapKind.FEATURE_MIDPOINT}
        want_vert = SnapKind.SOURCE_VERTEX in enabled
        if not (want_feat or want_vert):
            return
        for obj, geom in self._sources():
            m, minv, _, nrm, sim, scale = self.index._xf(obj)
            c_l = minv @ center_w
            # local search radius: conservative for any scaling of this object
            sx = [m.to_3x3().col[i].length for i in range(3)]
            r_l = radius_w / max(min(sx), 1e-12)
            occl_tol = radius_w * 0.05 + 1e-6
            if want_vert:
                for co_l, vi, _ in _source_vertex_tree(self.index, obj, geom).find_range(c_l, r_l):
                    p = m @ co_l
                    if not settings.occlusion or self._visible(eye, p, occl_tol):
                        offer(SnapKind.SOURCE_VERTEX, p, None, obj, vi)
            if want_feat:
                f = features_for(self.index, obj, geom, settings.features)
                if not len(f):
                    continue
                if SnapKind.FEATURE_VERTEX in enabled:
                    for co_l, ci, _ in f.kd_corner.find_range(c_l, r_l):
                        p = m @ co_l
                        if not settings.occlusion or self._visible(eye, p, occl_tol):
                            offer(SnapKind.FEATURE_VERTEX, p, None, obj, int(f.corners[ci]))
                for _, ei, _ in f.kd_mid.find_range(c_l, r_l + f.max_half_len):
                    a = Vector(f.verts[f.edges[ei, 0]]); b = Vector(f.verts[f.edges[ei, 1]])
                    flags = int(f.flags[ei])
                    if SnapKind.FEATURE_MIDPOINT in enabled:
                        p = m @ ((a + b) * 0.5)
                        if not settings.occlusion or self._visible(eye, p, occl_tol):
                            offer(SnapKind.FEATURE_MIDPOINT, p, None, obj, ei, flags)
                    if SnapKind.FEATURE_EDGE in enabled:
                        # closest point on the edge to the cursor ray, in world space
                        p = _closest_on_segment_to_ray(m @ a, m @ b, eye, (center_w - eye).normalized())
                        if not settings.occlusion or self._visible(eye, p, occl_tol):
                            offer(SnapKind.FEATURE_EDGE, p, None, obj, ei, flags)

    def _offer_target(self, target, settings, offer, xy):
        ex = target.exclude
        for elem, co in target.verts:
            if elem not in ex:
                offer(SnapKind.TARGET_VERTEX, Vector(co), None, None, elem)
        for elem, a, b, vs in target.edges:
            if elem in ex or any(v in ex for v in vs):
                continue                      # an edge of a moving vertex would follow the cursor
            a, b = Vector(a), Vector(b)
            offer(SnapKind.TARGET_MIDPOINT, (a + b) * 0.5, None, None, elem)
            sa, sb = self.to_screen(a), self.to_screen(b)
            if sa is None or sb is None:
                continue
            # closest point in screen space, mapped back proportionally onto the 3D edge
            if (Vector(sb) - Vector(sa)).length_squared == 0:
                continue
            _, t = intersect_point_line(xy.to_3d(), Vector(sa).to_3d(), Vector(sb).to_3d())
            t = min(max(t, 0.0), 1.0)
            offer(SnapKind.TARGET_EDGE, a.lerp(b, t), None, None, elem)

    # --- world space -------------------------------------------------------------------------

    def snap_world(self, point, settings: SnapSettings, target: TargetGeometry = None) -> Optional[SnapResult]:
        '''Snap a 3D point using world distances (no view needed).'''
        self.stats['queries'] += 1
        point = Vector(point)
        enabled = set(settings.kinds)
        tol = settings.world_tolerance
        cands = {k: [] for k in settings.priority}

        def offer(kind, loc, normal, obj, elem, flags=0):
            if kind in enabled and kind in cands:
                d = (Vector(loc) - point).length
                if d <= tol:
                    cands[kind].append(SnapResult(kind, Vector(loc), normal, None, d, obj, elem, flags))

        if SnapKind.NEAREST in enabled or SnapKind.SURFACE in enabled:
            hit = self.index.nearest(point, tol)
            if hit is not None:
                offer(SnapKind.NEAREST if SnapKind.NEAREST in enabled else SnapKind.SURFACE,
                      hit.location, hit.normal, hit.object, hit.face_index)
        for obj, geom in self._sources():
            m, minv, _, _, _, _ = self.index._xf(obj)
            p_l = minv @ point
            sx = [m.to_3x3().col[i].length for i in range(3)]
            r_l = tol / max(min(sx), 1e-12)
            if SnapKind.SOURCE_VERTEX in enabled:
                for co_l, vi, _ in _source_vertex_tree(self.index, obj, geom).find_range(p_l, r_l):
                    offer(SnapKind.SOURCE_VERTEX, m @ co_l, None, obj, vi)
            if enabled & {SnapKind.FEATURE_EDGE, SnapKind.FEATURE_VERTEX, SnapKind.FEATURE_MIDPOINT}:
                f = features_for(self.index, obj, geom, settings.features)
                if not len(f):
                    continue
                for co_l, ci, _ in f.kd_corner.find_range(p_l, r_l):
                    offer(SnapKind.FEATURE_VERTEX, m @ co_l, None, obj, int(f.corners[ci]))
                for _, ei, _ in f.kd_mid.find_range(p_l, r_l + f.max_half_len):
                    a = m @ Vector(f.verts[f.edges[ei, 0]]); b = m @ Vector(f.verts[f.edges[ei, 1]])
                    offer(SnapKind.FEATURE_MIDPOINT, (a + b) * 0.5, None, obj, ei, int(f.flags[ei]))
                    q, t = intersect_point_line(point, a, b)
                    offer(SnapKind.FEATURE_EDGE, a.lerp(b, min(max(t, 0.0), 1.0)), None, obj, ei, int(f.flags[ei]))
        if target is not None:
            for elem, co in target.verts:
                if elem not in target.exclude:
                    offer(SnapKind.TARGET_VERTEX, co, None, None, elem)
            for elem, a, b, vs in target.edges:
                if elem in target.exclude or any(v in target.exclude for v in vs):
                    continue
                a, b = Vector(a), Vector(b)
                offer(SnapKind.TARGET_MIDPOINT, (a + b) * 0.5, None, None, elem)
                _, t = intersect_point_line(point, a, b)
                offer(SnapKind.TARGET_EDGE, a.lerp(b, min(max(t, 0.0), 1.0)), None, None, elem)
        for kind in settings.priority:
            if cands.get(kind):
                order = {k: i for i, k in enumerate(settings.priority)}
                return min(cands[kind], key=lambda r: (r.world_distance, order[r.kind], str(r.element)))
        return None


def _closest_on_segment_to_ray(a, b, ray_o, ray_d):
    '''Point on segment ab closest to the ray (used for sliding along edges under the cursor).'''
    u = b - a
    w0 = a - ray_o
    A, B, C = u.dot(u), u.dot(ray_d), ray_d.dot(ray_d)
    D, E = u.dot(w0), ray_d.dot(w0)
    den = A * C - B * B
    t = 0.0 if den <= 1e-18 else (B * E - C * D) / den
    t = min(max(t, 0.0), 1.0)
    return a + u * t
