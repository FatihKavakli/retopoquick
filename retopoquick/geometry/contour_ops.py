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
Contours (M14): the section of the source surface by a cut plane, found with one of three
methods that are deliberately different, plus what is done with that section.

    Walk  crosses the triangles under the stroke one by one, edge to edge, around the plane:
          the exact section of the connected surface (corners land on mesh edges exactly).
          Stops at non-manifold edges and boundaries (open result); cost ~ number of vertices
          (one vectorised pass) + number of crossed triangles.
    SDF   samples the unsigned distance to the surface (a "distance field", through the BVH)
          on a grid in the plane (cell = grid_size / 2**subdivisions), only in the band within
          grid_size of the surface, flood-filled from the stroke; the iso-line at grid_size / 2
          (marching squares) is put back onto the exact plane section with in-plane raycasts.
          Bridges gaps narrower than ~grid_size (split edges, disconnected parts), ignores
          normals, cost ~ perimeter / cell (independent of the polycount). Concave details
          narrower than the grid size are bridged / smoothed; an open sheet is traced on both
          sides.
    Fast  finds a volume centre from up to three view rays (front / back surface midpoints)
          and casts rays in the plane from it in all directions; each ray keeps the outermost
          of its first `ray_depth` surface crossings. Constant cost; only star-shaped
          sections around the centre are complete (concave parts are missed, behind-centre
          overhangs are cut short).
    Refinement (SDF, Fast) halves the segments whose midpoint is furthest from the surface and
    snaps the new points, for a number of passes.

Everything is in world space. The surface is given as triangle arrays and a BVH (Surface);
this module imports nothing from the add-on.
'''

import math
import time

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

METHODS = ('WALK', 'SDF', 'FAST')
PLACEMENTS = ('UNIFORM', 'CURVATURE')
BLOCK = 256             # consecutive triangles sharing one bounding box (Surface.near_plane)


class ContourError(ValueError):
    pass


# ----------------------------------------------------------------------------- surface

def mesh_arrays(mesh, matrix_world):
    '''(V world (n,3) float64, T (m,3) int64) of a Mesh's loop triangles.'''
    mesh.calc_loop_triangles()
    nv, nt = len(mesh.vertices), len(mesh.loop_triangles)
    co = np.empty(nv * 3, dtype=np.float32)
    mesh.vertices.foreach_get('co', co)
    co = co.reshape(nv, 3).astype(np.float64)
    tri = np.empty(nt * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get('vertices', tri)
    tri = tri.astype(np.int64)
    M = np.array(matrix_world, dtype=np.float64)
    return co @ M[:3, :3].T + M[:3, 3], tri.reshape(nt, 3)


class Surface:
    '''World-space triangles of the sources with a BVH (built once per session / transform).'''

    def __init__(self, V, T, bvh=None):
        '''bvh: a world-space BVH of the same surface, when there is one already.'''
        self.V = np.asarray(V, dtype=np.float64).reshape(-1, 3)
        self.T = np.asarray(T, dtype=np.int64).reshape(-1, 3)
        self.bvh = bvh or BVHTree.FromPolygons(self.V.tolist(), self.T.tolist(), all_triangles=True)
        ext = self.V.max(axis=0) - self.V.min(axis=0) if len(self.V) else np.ones(3)
        self.size = float(np.linalg.norm(ext)) or 1.0
        self._blocks = self._block_bounds()

    @classmethod
    def from_parts(cls, parts, bvh=None):
        '''parts: iterable of (V, T) (each with its own vertex numbering).'''
        Vs, Ts, off = [], [], 0
        for V, T in parts:
            Vs.append(np.asarray(V, dtype=np.float64)); Ts.append(np.asarray(T, dtype=np.int64) + off)
            off += len(V)
        if not Vs: raise ContourError('no source surface')
        if len(Vs) == 1: return cls(Vs[0], Ts[0], bvh)
        return cls(np.concatenate(Vs), np.concatenate(Ts), bvh)

    def raycast(self, o, d, max_dist=1.0e30):
        loc, nrm, idx, dist = self.bvh.ray_cast(Vector(o), Vector(d).normalized(), max_dist)
        return None if loc is None else (loc, nrm, idx, dist)

    def raycast_all(self, o, d, max_dist=1.0e30, limit=64):
        '''Distinct surface crossings along the ray, nearest first.'''
        d = Vector(d).normalized()
        o = Vector(o)
        out, travelled, cur = [], 0.0, o.copy()
        eps = self.size * 1e-7
        for _ in range(limit * 4):
            hit = self.bvh.ray_cast(cur, d, max_dist - travelled)
            if hit[0] is None: break
            loc = hit[0]
            t = (loc - o).dot(d)
            if not out or t - out[-1][1] > eps * 10:
                out.append((loc, t))
                if len(out) >= limit: break
            travelled = t + eps
            cur = o + d * travelled
            if travelled >= max_dist: break
        return out

    def nearest(self, p):
        loc, nrm, idx, dist = self.bvh.find_nearest(Vector(p))
        return None if loc is None else (loc, nrm, idx, dist)

    def _block_bounds(self):
        '''Bounding box (centre, half size) of every BLOCK consecutive triangles: neighbours in a mesh
        are mostly neighbours in space, so a plane reaches few blocks.'''
        if not len(self.T): return np.zeros((0, 3)), np.zeros((0, 3))
        starts = np.arange(0, len(self.T), BLOCK)
        corners = [self.V[self.T[:, k]] for k in range(3)]
        lo = np.minimum.reduce([np.minimum.reduceat(c, starts) for c in corners])
        hi = np.maximum.reduce([np.maximum.reduceat(c, starts) for c in corners])
        return (lo + hi) / 2, (hi - lo) / 2

    def near_plane(self, origin, normal, dist):
        '''Indices of the triangles that come within `dist` of the plane, in order.'''
        centre, half = self._blocks
        o, n = np.asarray(origin, dtype=np.float64), np.asarray(normal, dtype=np.float64)
        blocks = np.nonzero(np.abs((centre - o) @ n) <= half @ np.abs(n) + dist)[0]
        ids = (blocks[:, None] * BLOCK + np.arange(BLOCK)).ravel()
        ids = ids[ids < len(self.T)]
        many = len(ids) * 4 >= len(self.T)
        d = ((self.V - o) @ n)[self.T[ids]] if many else (self.V[self.T[ids]] - o) @ n
        return ids[(d.min(axis=1) <= dist) & (d.max(axis=1) >= -dist)]

    def slab(self, origin, normal, dist):
        '''The surface as seen from the plane (origin, normal), answering from the triangles within
        `dist` of it only, with the same results as the whole surface for points of the plane:
        - nearest(p): the nearest triangle of a point of the plane at distance <= dist is within
          dist of the plane, so it is in the slab; a farther answer is asked of the whole surface
        - raycast(p, d) with p and d in the plane: every triangle such a ray can hit crosses the
          plane, so it is in the slab'''
        ids = self.near_plane(origin, normal, dist)
        return _Slab(self, ids, dist) if len(ids) else self


class _Slab:
    def __init__(self, surface, ids, dist):
        T = surface.T[ids]
        used, inv = np.unique(T, return_inverse=True)
        self.V, self.T = surface.V[used], inv.reshape(-1, 3)
        self.bvh = BVHTree.FromPolygons(self.V.tolist(), self.T.tolist(), all_triangles=True)
        self.size, self.reach, self.whole = surface.size, dist, surface

    def find_nearest(self, p):
        r = self.bvh.find_nearest(p)
        return r if (r[0] is not None and r[3] <= self.reach) else self.whole.bvh.find_nearest(p)

    def nearest(self, p):
        loc, nrm, idx, dist = self.find_nearest(Vector(p))
        return None if loc is None else (loc, nrm, idx, dist)

    def raycast(self, o, d, max_dist=1.0e30):
        loc, nrm, idx, dist = self.bvh.ray_cast(Vector(o), Vector(d).normalized(), max_dist)
        return None if loc is None else (loc, nrm, idx, dist)


def plane_basis(n):
    n = Vector(n).normalized()
    u = n.orthogonal().normalized()
    return n, u, n.cross(u).normalized()


def _in_plane(p, o, n):
    p = Vector(p)
    return p - n * n.dot(p - o)


# ----------------------------------------------------------------------------- Walk

def _crossing(surface, origin, normal):
    '''Every segment where the plane crosses a triangle, as [(keyA, keyB, pA, pB, tri)], and the
    segments at each key. Raises ContourError when there are none.'''
    o, n = Vector(origin), Vector(normal).normalized()
    V, T = surface.V, surface.T
    # only triangles that reach the plane can cross it (a triangle with a vertex
    # within the on-plane tolerance counts as crossing: the margin covers it); the plane distances
    # are needed at their vertices only
    cand = surface.near_plane(o, n, 2e-9 * surface.size)
    vs = np.unique(T[cand])
    s = np.zeros(len(V))
    s[vs] = (V[vs] - np.asarray(o)) @ np.asarray(n)
    s[vs[np.abs(s[vs]) < 1e-9 * surface.size]] = 0.0          # on the plane: counts as + side
    tn = s[T[cand]] < 0
    cross = tn.any(axis=1) & ~tn.all(axis=1)
    ids = cand[cross]
    if len(ids) == 0: raise ContourError('the plane does not cross the surface')
    # crossing points of every crossing triangle, keyed exactly (edge or vertex on the plane); the
    # per-edge values are computed for all triangles at once, in the same order and arithmetic
    A = T[ids]
    edges = []
    for p_, q_ in ((0, 1), (1, 2), (2, 0)):
        i, j = A[:, p_], A[:, q_]
        hit = (s[i] < 0) != (s[j] < 0)
        lo, hi = np.minimum(i, j), np.maximum(i, j)
        slo, shi = s[lo], s[hi]
        kind = np.where(slo == 0.0, 1, np.where(shi == 0.0, 2, 0))       # 1: vertex lo, 2: vertex hi, 0: edge
        with np.errstate(divide='ignore', invalid='ignore'):
            f = slo / (slo - shi)
            P = np.where((kind == 1)[:, None], V[lo], np.where((kind == 2)[:, None], V[hi], V[lo] + (V[hi] - V[lo]) * f[:, None]))
        edges.append((hit.tolist(), lo.tolist(), hi.tolist(), kind.tolist(), P.tolist()))
    segs = []                                                # (keyA, keyB, pA, pB, tri)
    for r, t in enumerate(ids.tolist()):
        pts = []
        for hit, lo, hi, kind, P in edges:
            if not hit[r]: continue
            k = kind[r]
            key = ('v', lo[r]) if k == 1 else (('v', hi[r]) if k == 2 else ('e', lo[r], hi[r]))
            pts.append((key, P[r]))
        if len(pts) == 2 and pts[0][0] != pts[1][0]:
            segs.append((pts[0][0], pts[1][0], pts[0][1], pts[1][1], t))
    if not segs: raise ContourError('the plane only touches the surface')
    graph = {}
    for k, (ka, kb, pa, pb, t) in enumerate(segs):
        graph.setdefault(ka, []).append(k)
        graph.setdefault(kb, []).append(k)
    return segs, graph


def _trace(segs, graph, k0):
    '''The connected section through segment k0: (points, closed, stop, segments used).'''
    used = set()

    def follow(k_first, key_from):
        out, k, key = [], k_first, key_from
        seen = {k_first}
        try:
            while True:
                ka, kb, pa, pb, _ = segs[k]
                nxt = kb if key == ka else ka
                out.append((nxt, pb if key == ka else pa))
                links = [x for x in graph[nxt] if x != k]
                if len(links) == 0: return out, False, 'boundary'
                if len(links) > 1: return out, False, 'non-manifold'
                k = links[0]
                if k == k_first: return out, True, None
                if k in seen: return out, False, 'non-manifold'
                seen.add(k)
                key = nxt
        finally:
            used.update(seen)

    ka, kb, pa, pb, _ = segs[k0]
    fwd, closed, stop = follow(k0, ka)
    pts = [Vector(pa)] + [Vector(p) for _, p in fwd]
    if closed:
        pts = pts[:-1]
    else:
        back, _, stop2 = follow(k0, kb)
        pts = [Vector(p) for _, p in reversed(back)][:-1] + pts if back else pts
        # (the backward walk starts with pa again: drop its duplicate)
        stop = stop or stop2
    return pts, closed, stop, used


def slice_walk(surface, origin, normal, start):
    '''
    Exact section of the connected surface through `start` (a point on the surface near the
    plane). Returns (points, closed, info). info['stop'] tells why an open result stopped
    ('boundary' / 'non-manifold').
    '''
    t0 = time.perf_counter()
    segs, graph = _crossing(surface, origin, normal)
    # start: the segment nearest to `start`
    P0 = np.array([sg[2] for sg in segs]); P1 = np.array([sg[3] for sg in segs])
    st = np.asarray(Vector(start))
    d = P1 - P0
    L2 = np.maximum((d * d).sum(axis=1), 1e-30)
    tt = np.clip(((st - P0) * d).sum(axis=1) / L2, 0, 1)
    k0 = int(np.argmin(((P0 + d * tt[:, None] - st) ** 2).sum(axis=1)))

    pts, closed, stop, _ = _trace(segs, graph, k0)
    info = {'segments': len(segs), 'crossed': len(pts), 'stop': stop, 'ms': (time.perf_counter() - t0) * 1000}
    return _dedupe(pts, closed, surface.size * 1e-9), closed, info


def slice_loops(surface, origin, normal):
    '''Every connected section of the surface by the plane, as [(points, closed, info)] like
    slice_walk; empty when the plane misses the surface.'''
    try:
        segs, graph = _crossing(surface, origin, normal)
    except ContourError:
        return []
    out, used = [], set()
    for k0 in range(len(segs)):
        if k0 in used: continue
        pts, closed, stop, part = _trace(segs, graph, k0)
        used |= part
        out.append((_dedupe(pts, closed, surface.size * 1e-9), closed, {'stop': stop}))
    return out


# ----------------------------------------------------------------------------- SDF

def slice_sdf(surface, origin, normal, start, *, grid_size, subdivisions=2, outward=None, max_nodes=400000, slab=None):
    '''
    Section through a distance field in the cut plane. The unsigned distance to the surface is
    sampled (BVH) on a grid of cell grid_size / 2**subdivisions, only in the narrow band of
    cells within `grid_size` of the surface, flood-filled from the start (so it "walks around"
    the surface and crosses gaps narrower than the band). The iso-line at grid_size / 2 is
    extracted with marching squares; the loop on the outer side (towards `outward`) is kept and
    every point is put onto the exact plane section (in-plane raycast towards the surface).
    Returns (points, closed, info).
    '''
    t0 = time.perf_counter()
    if grid_size <= 0: raise ContourError('SDF: grid size must be positive')
    n, u, v = plane_basis(normal)
    o = Vector(origin)
    h = float(grid_size) / (2 ** max(0, int(subdivisions)))
    iso, band = float(grid_size) * 0.5, float(grid_size)
    base = _in_plane(start, o, n)
    if slab is None: slab = surface.slab(o, n, sdf_reach(grid_size))
    surface = slab                  # (the same answers for points of the plane, see Surface.slab)
    near = surface.nearest(base)
    if near is None: raise ContourError('SDF: no surface')
    if near[3] > iso:
        # the start is off the section (e.g. projected onto an oblique plane): find the section
        # point in the plane towards the nearest surface point
        snapped = _snap_sdf(surface, base, o, n, near[3] * 4 + band)
        if snapped is not None: base = snapped
        near = surface.nearest(base)
    out = Vector(outward) if outward is not None else Vector(near[1])
    out = out - n * n.dot(out)
    if out.length < 1e-12: out = u.copy()
    out.normalize()
    node_cache = {}
    # the distance samples on the triangles near the plane only: a node of a cell the band keeps is
    # within band + h*sqrt(2) of the surface, so its nearest triangle is in the slab (same value); a
    # node the slab puts farther than its thickness is asked of the whole surface (exact again)
    near_fn = surface.find_nearest if isinstance(surface, _Slab) else surface.bvh.find_nearest
    def node(i, j):
        key = (i, j)
        val = node_cache.get(key)
        if val is None:
            q = base + u * (i * h) + v * (j * h)
            r = near_fn(q)
            val = (r[3] if r[0] is not None else 1.0e30) - iso
            node_cache[key] = val
        return val
    # flood fill of the band, from the start cell
    start_cell = (0, 0)
    cells, queue, seen = [], [start_cell], {start_cell}
    get = node_cache.get
    while queue:
        i, j = queue.pop()
        i1, j1 = i + 1, j + 1
        c = (get((i, j)) if (i, j) in node_cache else node(i, j), get((i1, j)) if (i1, j) in node_cache else node(i1, j),
             get((i1, j1)) if (i1, j1) in node_cache else node(i1, j1), get((i, j1)) if (i, j1) in node_cache else node(i, j1))
        if min(c) + iso > band and (i, j) != start_cell: continue
        cells.append((i, j, c))
        if len(node_cache) > max_nodes: raise ContourError('SDF: too many grid samples (grid size too small for this cut)')
        for nb in ((i1, j), (i - 1, j), (i, j1), (i, j - 1)):
            if nb not in seen:
                seen.add(nb); queue.append(nb)
    # marching squares on the band; crossing points keyed by grid edge (shared exactly)
    def cross(a, b, fa, fb, key):
        t = fa / (fa - fb)
        return key, a.lerp(b, t)
    def P(i, j): return base + u * (i * h) + v * (j * h)
    segs = []
    for i, j, (f00, f10, f11, f01) in cells:
        s00 = f00 < 0
        if s00 == (f10 < 0) == (f11 < 0) == (f01 < 0): continue      # (no iso-line in this cell)
        corners = [((i, j), f00), ((i + 1, j), f10), ((i + 1, j + 1), f11), ((i, j + 1), f01)]
        edges = [(('h', i, j), 0, 1), (('v', i + 1, j), 1, 2), (('h', i, j + 1), 3, 2), (('v', i, j), 0, 3)]
        xs = []
        for key, ka, kb in edges:
            (ia, fa), (ib, fb) = corners[ka], corners[kb]
            if (fa < 0) != (fb < 0):
                xs.append(cross(P(*ia), P(*ib), fa, fb, key))
        if len(xs) == 2:
            segs.append((xs[0], xs[1]))
        elif len(xs) == 4:
            centre = (f00 + f10 + f11 + f01) / 4
            # saddle: pair the crossings so the inside (negative) corners stay joined or apart
            if (centre < 0) == (f00 < 0):
                segs += [(xs[0], xs[1]), (xs[2], xs[3])]
            else:
                segs += [(xs[0], xs[3]), (xs[1], xs[2])]
    if not segs: raise ContourError('SDF: no iso-line around the start (grid size too large or too small)')
    graph = {}
    for k, ((ka, _), (kb, _)) in enumerate(segs):
        graph.setdefault(ka, []).append(k); graph.setdefault(kb, []).append(k)
    used, loops = set(), []
    for k0 in range(len(segs)):
        if k0 in used: continue
        (ka, pa), (kb, pb) = segs[k0]
        chain, key, k, closed = [pa], ka, k0, False
        while True:
            used.add(k)
            (x0, p0), (x1, p1) = segs[k]
            nxt, pn = (x1, p1) if x0 == key else (x0, p0)
            chain.append(pn)
            nk = [x for x in graph[nxt] if x not in used]
            if nxt == ka: closed = True; break
            if not nk: break
            k, key = nk[0], nxt
        loops.append((chain[:-1] if closed else chain, closed))
    target = base + out * iso
    def dist_to(loop):
        return min((q - target).length for q in loop[0])
    pts_iso, closed = min(loops, key=dist_to)
    pts = [_snap_sdf(surface, q, o, n, band) for q in pts_iso]
    pts = _dedupe([q for q in pts if q is not None], closed, h * 0.25)
    info = {'cell': h, 'iso': iso, 'band cells': len(cells), 'samples': len(node_cache), 'loops': len(loops),
            'ms': (time.perf_counter() - t0) * 1000}
    if not closed: info['stop'] = 'open iso-line'
    return pts, closed, info


def sdf_reach(grid_size):
    '''How far from the plane SDF looks: its samples (band + a cell) and its snaps (up to 3 x their
    distance 3 x grid size) stay within it.'''
    return 9.0 * float(grid_size)


def _snap_sdf(surface, p, o, n, d0):
    '''
    The plane-section point next to p (p in the plane): an in-plane raycast towards the nearest
    surface point, no longer than about twice that distance (a point already on the surface
    stays: a ray along its numerically random direction would hit the far side).
    '''
    r = surface.nearest(p)
    if r is None: return None
    q, dist = r[0], r[3]
    if dist <= max(d0 * 1e-3, surface.size * 1e-9): return _in_plane(q, o, n)
    d = q - p
    d = d - n * n.dot(d)
    if d.length < 1e-12: return _in_plane(q, o, n)
    hit = surface.raycast(p, d, min(d0 * 3.0, dist * 2.0 + d0 * 0.05))
    return Vector(hit[0]) if hit else _in_plane(q, o, n)


# ----------------------------------------------------------------------------- Fast

def volume_center(surface, rays, origin, normal):
    '''
    Centre of the cut volume from up to three view rays [(o, d)] (the stroke's centre and its
    two sample dots): the midpoint of each ray's first two crossings (front and back of the
    volume), averaged and put in the plane. None if no ray hits.
    '''
    o_p, n = Vector(origin), Vector(normal).normalized()
    mids = []
    for ro, rd in rays:
        hits = surface.raycast_all(ro, rd, limit=2)
        if len(hits) >= 2: mids.append((hits[0][0] + hits[1][0]) / 2)
        elif hits: mids.append(hits[0][0])
    if not mids: return None
    c = sum(mids, Vector((0, 0, 0))) / len(mids)
    return _in_plane(c, o_p, n)


def slice_fast(surface, origin, normal, center, *, rays=128, ray_depth=1):
    '''
    Section by casting `rays` in-plane rays from `center`; each keeps the outermost of its first
    `ray_depth` crossings. Always a closed polygon around the centre (missed directions are left
    out). Returns (points, closed, info).
    '''
    t0 = time.perf_counter()
    n, u, v = plane_basis(normal)
    c = _in_plane(center, Vector(origin), n)
    pts, missed = [], 0
    for k in range(int(rays)):
        a = 2 * math.pi * k / rays
        d = u * math.cos(a) + v * math.sin(a)
        p = _fast_hit(surface, c, d, ray_depth)
        if p is None: missed += 1
        else: pts.append(p)
    if len(pts) < 3: raise ContourError('Fast: the rays from the centre do not reach the surface')
    info = {'rays': rays, 'missed rays': missed, 'center': tuple(c), 'ms': (time.perf_counter() - t0) * 1000}
    return pts, True, info


def _fast_hit(surface, c, d, ray_depth):
    if ray_depth <= 1: return surface.bvh.ray_cast(c, d)[0]
    hits = surface.raycast_all(c, d, limit=int(ray_depth))
    return Vector(hits[-1][0]) if hits else None


# ----------------------------------------------------------------------------- refinement

def refine(points, closed, snap, *, passes=2, fraction=0.5, tol=0.0):
    '''
    Divide the worst-fitting segments and snap the new points (SDF / Fast refinement): per pass,
    every segment's midpoint is snapped with `snap(m)`; the `fraction` of segments with the
    largest error (above `tol`) get the snapped midpoint inserted.
    Returns (points, max error of the last pass).
    '''
    pts = [Vector(p) for p in points]
    worst = 0.0
    for _ in range(max(0, int(passes))):
        m = len(pts)
        pairs = [(i, (i + 1) % m) for i in range(m if closed else m - 1)]
        cand = []
        for i, j in pairs:
            mid = (pts[i] + pts[j]) / 2
            q = snap(mid)
            if q is None: continue
            cand.append(((q - mid).length, i, q))
        if not cand: break
        cand.sort(key=lambda c: -c[0])
        worst = cand[0][0]
        k = max(1, int(len(cand) * fraction))
        chosen = {i: q for e, i, q in cand[:k] if e > tol}
        if not chosen: break
        out = []
        for i, p in enumerate(pts):
            out.append(p)
            if i in chosen: out.append(chosen[i])
        pts = out
    return pts, worst


def snap_for(method, surface, origin, normal, *, grid_size=None, center=None, ray_depth=1):
    '''The point-to-section snap used by refinement for SDF / Fast.'''
    o, n = Vector(origin), Vector(normal).normalized()
    if method == 'SDF':
        return lambda m: _snap_sdf(surface, _in_plane(m, o, n), o, n, max(grid_size or 0.0, 1e-9) * 3)
    if method == 'FAST':
        c = Vector(center)
        def snap(m):
            d = _in_plane(m, o, n) - c
            return _fast_hit(surface, c, d, ray_depth) if d.length > 1e-12 else None
        return snap
    raise ValueError(method)


# ----------------------------------------------------------------------------- one call

def section(surface, method, origin, normal, start, *, grid_size=None, subdivisions=2, outward=None,
            view_rays=(), fast_rays=128, ray_depth=1, refinement=0):
    '''Section by `method` (+ refinement for SDF / Fast). Returns (points, closed, info).'''
    if method not in METHODS: raise ValueError(f'unknown contour method {method!r}')
    if method == 'WALK':
        return slice_walk(surface, origin, normal, start)
    if method == 'SDF':
        if not grid_size: grid_size = surface.size * 0.01
        slab = surface.slab(Vector(origin), Vector(normal).normalized(), sdf_reach(grid_size))
        pts, closed, info = slice_sdf(surface, origin, normal, start, grid_size=grid_size,
                                      subdivisions=subdivisions, outward=outward, slab=slab)
        snap = snap_for('SDF', slab, origin, normal, grid_size=grid_size)
    else:
        c = volume_center(surface, view_rays, origin, normal) if view_rays else None
        if c is None: c = _in_plane(start, Vector(origin), Vector(normal).normalized())
        pts, closed, info = slice_fast(surface, origin, normal, c, rays=fast_rays, ray_depth=ray_depth)
        snap = snap_for('FAST', surface, origin, normal, center=c, ray_depth=ray_depth)
    if refinement:
        t0 = time.perf_counter()
        pts, err = refine(pts, closed, snap, passes=refinement)
        info['refine ms'] = (time.perf_counter() - t0) * 1000
        info['refine last error'] = err
    return pts, closed, info


# ----------------------------------------------------------------------------- loops

def _dedupe(pts, closed, eps):
    out = []
    for p in pts:
        if not out or (p - out[-1]).length > eps: out.append(p)
    if closed and len(out) > 1 and (out[0] - out[-1]).length <= eps: out.pop()
    return out


def polyline_length(pts, closed):
    m = len(pts)
    segs = [(pts[(i + 1) % m] - pts[i]).length for i in range(m if closed else m - 1)]
    return sum(segs), segs


def turning_angles(pts, closed):
    '''Turning angle (radians) at every point (0 at open ends).'''
    m = len(pts)
    out = []
    for i in range(m):
        if not closed and (i == 0 or i == m - 1): out.append(0.0); continue
        a, b = pts[i] - pts[i - 1], pts[(i + 1) % m] - pts[i]
        if a.length < 1e-12 or b.length < 1e-12: out.append(0.0); continue
        out.append(a.angle(b))
    return out


def _sample(pts, closed, ds):
    '''Points at arc lengths ds along the polyline.'''
    total, segs = polyline_length(pts, closed)
    m = len(pts)
    out, acc, i = [], 0.0, 0
    nseg = len(segs)
    for d in ds:
        d = d % total if closed else min(max(d, 0.0), total)
        while i < nseg - 1 and acc + segs[i] < d:
            acc += segs[i]; i += 1
        while i > 0 and acc > d:
            i -= 1; acc -= segs[i]
        f = 0.0 if segs[i] == 0 else (d - acc) / segs[i]
        a, b = pts[i], pts[(i + 1) % m]
        out.append(a.lerp(b, min(max(f, 0.0), 1.0)))
    return out


def resample(points, closed, count, *, placement='UNIFORM', corner_angle=45.0, curvature=1.0, offset=0.0):
    '''
    `count` points along the section.
    UNIFORM: equal arc lengths (RF3), starting at arc length `offset`.
    CURVATURE: spacing shrinks where the section bends (weight 1 + curvature x turning angle per
    unit length), and the sharpest corners (turning angle above `corner_angle`) become vertices
    exactly, as many as `count` allows; the points between them are spaced by the weights.
    '''
    if placement not in PLACEMENTS: raise ValueError(f'unknown placement {placement!r}')
    pts = [Vector(p) for p in points]
    if len(pts) < 2: raise ContourError('section too short')
    total, segs = polyline_length(pts, closed)
    if total <= 0: raise ContourError('section has no length')
    m = len(pts)
    if placement == 'UNIFORM' or count < 3:
        n_out = count if closed else count
        step = total / count if closed else total / max(count - 1, 1)
        return _sample(pts, closed, [offset + step * i for i in range(n_out)])
    ang = turning_angles(pts, closed)
    nseg = len(segs)
    mean = total / nseg
    # weight of each segment: its length plus the turning at its two ends (curvature density)
    w = [sl + curvature * mean * (ang[k] + ang[(k + 1) % m]) / (math.pi / 4) for k, sl in enumerate(segs)]
    W = [0.0]
    for x in w: W.append(W[-1] + x)
    Wt = W[-1]
    def at_weight(x):
        if closed: x %= Wt
        x = min(max(x, 0.0), Wt)
        lo, hi = 0, nseg - 1
        while lo < hi:                                   # last k with W[k] <= x
            mid = (lo + hi + 1) // 2
            if W[mid] <= x: lo = mid
            else: hi = mid - 1
        k = lo
        f = 0.0 if w[k] <= 0 else (x - W[k]) / w[k]
        return pts[k].lerp(pts[(k + 1) % m], min(max(f, 0.0), 1.0))
    # the sharpest corners become vertices (as many as the count allows)
    limit = count if closed else max(count - 2, 0)
    corners = sorted((k for k in range(m) if math.degrees(ang[k]) >= corner_angle), key=lambda k: -ang[k])[:limit]
    if closed:
        anchors = sorted(corners) or [0]
    else:
        anchors = [0] + sorted(k for k in corners if 0 < k < m - 1) + [m - 1]
    A = len(anchors)
    spans = []
    for i in range(A if closed else A - 1):
        a, b = anchors[i], anchors[(i + 1) % A]
        wa, wb = W[a], W[b]
        if closed and wb <= wa: wb += Wt
        spans.append((a, wa, wb - wa))
    free = max(0, count - A)
    tw = sum(sp[2] for sp in spans) or 1.0
    alloc = [free * sp[2] / tw for sp in spans]
    ints = [int(math.floor(x)) for x in alloc]
    for i in sorted(range(len(alloc)), key=lambda i: -(alloc[i] - ints[i]))[:free - sum(ints)]: ints[i] += 1
    out = []
    for (a, wa, span), k_in in zip(spans, ints):
        out.append(pts[a])
        for j in range(k_in):
            out.append(at_weight(wa + span * (j + 1) / (k_in + 1)))
    if not closed: out.append(pts[-1])
    return out


def twist(points, closed, loop_points, steps):
    '''
    Twist a loop along its section: every loop point moves along the section polyline by
    `steps` x (section length / number of loop points), keeping the loop's spacing.
    Returns the new positions (same order as loop_points).
    '''
    pts = [Vector(p) for p in points]
    total, segs = polyline_length(pts, closed)
    m = len(pts)
    def arc_of(q):
        best, acc = None, 0.0
        for k, sl in enumerate(segs):
            a, b = pts[k], pts[(k + 1) % m]
            ab = b - a
            f = 0.0 if sl == 0 else max(0.0, min(1.0, (q - a).dot(ab) / (sl * sl)))
            d = (a + ab * f - q).length
            if best is None or d < best[0]: best = (d, acc + sl * f)
            acc += sl
        return best[1]
    shift = steps * total / max(len(loop_points), 1)
    return _sample(pts, closed, [arc_of(Vector(q)) + shift for q in loop_points])


def interpolate_loops(loop_a, loop_b, cuts, project=None):
    '''`cuts` loops between two loops with corresponding points (index i <-> i), projected.'''
    out = []
    for k in range(1, cuts + 1):
        t = k / (cuts + 1)
        row = [Vector(a).lerp(Vector(b), t) for a, b in zip(loop_a, loop_b)]
        if project is not None:
            row = [Vector(project(p)) if project(p) is not None else p for p in row]
        out.append(row)
    return out
