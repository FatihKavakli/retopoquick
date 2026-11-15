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
Geometry of the mirror (symmetry) visualization on the sources, computed once and cached.

RF3 drew every source mesh twice per frame with the full mesh shader to show the mirror, even
in 'Edge' mode where only the line where the source crosses the mirror plane is visible. Here
the visible part is computed once (numpy) and drawn as a small batch:

    Edge: the segments where the source surface crosses each enabled mirror plane
    Face: the source triangles on the mirrored side of each enabled plane

Inputs are world-space vertex/triangle arrays; outputs are world-space coordinates, nudged off
the surface along the triangle normals so they are not hidden by depth fighting.
'''

import numpy as np

# RF3's convention (bmesh_render shader): the mirrored side is x < 0, y > 0, z < 0 in target space
MIRRORED_SIDE = {'x': -1.0, 'y': 1.0, 'z': -1.0}
AXES = ('x', 'y', 'z')


def mesh_arrays(mesh, matrix_world):
    '''(V world float64 (n,3), T int (m,3), N unit triangle normals world (m,3)) of a Mesh.'''
    mesh.calc_loop_triangles()
    nv, nt = len(mesh.vertices), len(mesh.loop_triangles)
    co = np.empty(nv * 3, dtype=np.float64)
    mesh.vertices.foreach_get('co', co)
    co = co.reshape(nv, 3)
    tri = np.empty(nt * 3, dtype=np.int64)
    mesh.loop_triangles.foreach_get('vertices', tri)
    tri = tri.reshape(nt, 3)
    M = np.array(matrix_world, dtype=np.float64)
    V = co @ M[:3, :3].T + M[:3, 3]
    return V, tri, triangle_normals(V, tri)


def triangle_normals(V, T):
    if len(T) == 0: return np.zeros((0, 3))
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    n = np.cross(b - a, c - a)
    l = np.linalg.norm(n, axis=1, keepdims=True)
    l[l == 0] = 1.0
    return n / l


def plane_segments(V, T, N, origin, normal, offset=0.0):
    '''Line segments (k, 2, 3) where the triangles cross the plane (origin, normal).'''
    if len(T) == 0: return np.zeros((0, 2, 3))
    normal = np.asarray(normal, dtype=np.float64)
    normal = normal / (np.linalg.norm(normal) or 1.0)
    s = (V - np.asarray(origin, dtype=np.float64)) @ normal
    # float32 noise around the plane (symmetric meshes: a vertex row at +-1e-7) counts as on it
    s[np.abs(s) < 1e-6 * max(float(np.ptp(V, axis=0).max()), 1e-9)] = 0.0
    # a vertex exactly on the plane counts as the + side, so a source edge lying in the plane
    # (common: symmetric meshes have a vertex row at x = 0) is drawn once, by its - side triangle.
    # Crossing: some vertex below and some not below (= min < 0 and max >= 0), counted on the vertices'
    # signs (one int8 gather instead of float min / max over every triangle)
    below = (s < 0).view(np.int8) if (s < 0).dtype == np.bool_ else (s < 0).astype(np.int8)
    nb = below[T].sum(axis=1, dtype=np.int8)
    crossing = (nb > 0) & (nb < 3)
    T, N = T[crossing], N[crossing]
    st = s[T]
    if len(T) == 0: return np.zeros((0, 2, 3))
    pts = []
    for i, j in ((0, 1), (1, 2), (2, 0)):
        sa, sb = st[:, i], st[:, j]
        hit = (sa < 0) != (sb < 0)
        denom = np.where(hit, sa - sb, 1.0)
        t = np.where(hit, sa / denom, 0.0)[:, None]
        p = V[T[:, i]] + t * (V[T[:, j]] - V[T[:, i]])
        pts.append((hit, p))
    segs = np.zeros((len(T), 2, 3))
    count = np.zeros(len(T), dtype=np.int64)
    for hit, p in pts:
        first, second = hit & (count == 0), hit & (count == 1)
        segs[first, 0] = p[first]
        segs[second, 1] = p[second]
        count += hit.astype(np.int64)
    ok = count == 2
    # a triangle touching the plane at one vertex only gives a point, not a line
    ok &= np.linalg.norm(segs[:, 1] - segs[:, 0], axis=1) > 1e-12
    segs, N = segs[ok], N[ok]
    if offset: segs = segs + N[:, None, :] * offset
    return segs


def side_triangles(V, T, N, origin, normal, side, offset=0.0):
    '''Triangles (j, 3, 3) whose centroid lies on `side` (+1/-1) of the plane.'''
    if len(T) == 0: return np.zeros((0, 3, 3))
    normal = np.asarray(normal, dtype=np.float64)
    normal = normal / (np.linalg.norm(normal) or 1.0)
    tri = V[T]                                              # (m, 3, 3)
    c = tri.mean(axis=1)
    keep = ((c - np.asarray(origin)) @ normal) * side > 0
    out = tri[keep]
    if offset: out = out + N[keep][:, None, :] * offset
    return out


class MirrorVizCache:
    '''
    Cached Edge / Face geometry per (sources, their matrices, the target frame, axes, mode).
    rebuild_if_needed() is called outside drawing; draw code only reads `geometry`.
    '''

    def __init__(self):
        self.key = None
        self.geometry = None            # {'mode': ..., 'axes': {axis: array}}
        self.builds = 0

    def clear(self):
        self.key = None
        self.geometry = None

    def rebuild_if_needed(self, key, compute):
        if key == self.key and self.geometry is not None:
            return False
        self.geometry = compute()
        self.key = key
        self.builds += 1
        return True
