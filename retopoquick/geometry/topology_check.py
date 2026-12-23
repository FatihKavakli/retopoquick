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
Validation of geometry an operation has just generated (HOTFIX 13A, shared by PolyStrips,
Strokes and PolyPen). The tool runs the operation inside its undo step, calls check() on the
faces it created, and rolls back (undo cancel) with the first problem as feedback when the
list is not empty, instead of leaving broken topology behind.

Checks, all restricted to the new faces and what they touch (not only element counts):
    - faces with repeated / too few vertices, faces without area (degenerate)
    - zero-length edges
    - duplicate faces (same vertex set as another face, new or existing)
    - duplicate vertices (a vertex of a new face on top of another vertex)
    - overlapping faces (a new face lies on an existing face it does not share a vertex with)
    - non-manifold edges (more than two faces)
    - inconsistent winding with a neighbouring face across a shared edge
    - mirror plane violations (vertices on the mirrored side, beyond the symmetry threshold)
Coordinates: BMesh (target local) space; `to_world` is used for distances so tolerances are
in world units.
'''

from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from . import mesh_ops

# local axis, sign of the mirrored side (RF convention: x < 0, y > 0, z < 0 are mirrored)
MIRRORED_SIDE = {'x': (0, -1.0), 'y': (1, 1.0), 'z': (2, -1.0)}


def mirror_spec(rftarget):
    '''(enabled mirror axes, symmetry threshold in target-local units) of an RF target.'''
    mm = getattr(rftarget, 'mirror_mod', None)
    axes = tuple(a for a in 'xyz' if mm and getattr(mm, a))
    th = mm.symmetry_threshold * rftarget.unit_scaling_factor / 2.0 * 1.01 + 1e-9 if axes else 0.0
    return axes, th


def _faces(faces):
    return [f for f in (mesh_ops.unwrap(f) for f in faces) if mesh_ops.is_alive(f)]


def _world(to_world, co):
    return Vector(to_world(co)) if to_world else Vector(co)


def check(bme, faces, *, to_world=None, mirror_axes=(), mirror_threshold=0.0, eps=None, overlap=True,
          covered=None):
    '''
    Problems with the new `faces` (plain-language strings; empty list = OK).
    mirror_axes: enabled mirror axes ('x', 'y', 'z'); mirror_threshold: target-local distance.
    eps: world distance under which points are "the same" (default: 1e-4 x mean new edge length).
    covered: a set that gets the existing faces the new ones lie on.
    '''
    faces = _faces(faces)
    problems = []
    if not faces: return problems
    new = set(faces)
    verts = {v for f in faces for v in f.verts}
    edges = {e for f in faces for e in f.edges}
    lengths = [(_world(to_world, e.verts[0].co) - _world(to_world, e.verts[1].co)).length for e in edges]
    mean_len = sum(lengths) / len(lengths) if lengths else 1.0
    if eps is None: eps = max(mean_len * 1e-4, 1e-9)

    # degenerate faces, zero-length edges, duplicates, non-manifold (mesh_ops.validate)
    problems += mesh_ops.validate(bme, faces=faces)
    short = sum(1 for l in lengths if l <= eps)
    if short: problems.append(f'{short} zero-length edge(s)')
    for f in faces:
        others = [g for g in mesh_ops.faces_with_verts(list(f.verts), exact=True) if g is not f]
        if others:
            problems.append(f'face {f.index} duplicates an existing face')
            break

    # duplicate vertices: a vertex of a new face on top of another vertex
    # only the neighbourhood of the new faces matters: existing verts / faces in their bounding
    # box grown by the longest new edge (keeps the check local on dense meshes)
    nw = [_world(to_world, v.co) for v in verts]
    grow = max(lengths) if lengths else 0.0
    lo = Vector((min(p.x for p in nw), min(p.y for p in nw), min(p.z for p in nw))) - Vector((grow, grow, grow))
    hi = Vector((max(p.x for p in nw), max(p.y for p in nw), max(p.z for p in nw))) + Vector((grow, grow, grow))
    wcache = {}
    def Wv(v):
        w = wcache.get(v)
        if w is None: w = wcache[v] = _world(to_world, v.co)
        return w
    def near(v):
        w = Wv(v)
        return lo.x <= w.x <= hi.x and lo.y <= w.y <= hi.y and lo.z <= w.z <= hi.z
    allv = [v for v in bme.verts if v in verts or near(v)]
    kd = KDTree(len(allv))
    for i, v in enumerate(allv): kd.insert(_world(to_world, v.co), i)
    kd.balance()
    dup = 0
    for v in verts:
        for _, i, d in kd.find_range(_world(to_world, v.co), eps):
            if allv[i] is not v: dup += 1
    if dup: problems.append(f'{dup // 2 or 1} vertex pair(s) on top of each other (duplicate vertices)')

    # overlapping edges: a new edge running over an existing vertex (T junction / an edge laid
    # on top of existing edges, e.g. a quad side spanning a neighbour's two boundary edges)
    over = 0
    for e in edges:
        a, b = _world(to_world, e.verts[0].co), _world(to_world, e.verts[1].co)
        length = (b - a).length
        if length <= eps: continue
        tol = max(eps, 0.02 * length)
        for t in (0.25, 0.5, 0.75):
            hit = next((allv[i] for _, i, d in kd.find_range(a.lerp(b, t), tol) if allv[i] not in e.verts), None)
            if hit is not None:
                over += 1
                break
    if over: problems.append(f'{over} new edge(s) run over an existing vertex (overlapping edges)')

    # winding: across every shared edge the two faces must run in opposite directions
    bad_winding = 0
    for e in edges:
        if len(e.link_loops) != 2: continue
        l0, l1 = e.link_loops
        if (l0.face in new or l1.face in new) and l0.vert is l1.vert: bad_winding += 1
    if bad_winding: problems.append(f'{bad_winding} edge(s) between faces with opposite winding (flipped normals)')

    # overlap: points inside each new face that lie on an existing face it shares no vertex with
    if overlap:
        old = list({f for v in allv for f in v.link_faces if f not in new and not f.hide})
        if old:
            ws = {}
            def W(v):
                if v not in ws: ws[v] = _world(to_world, v.co)
                return ws[v]
            polys = [[W(v) for v in f.verts] for f in old]
            pverts, pfaces = [], []
            for poly in polys:
                base = len(pverts)
                pverts += poly
                pfaces.append(list(range(base, base + len(poly))))
            bvh = BVHTree.FromPolygons(pverts, pfaces, all_triangles=False)
            hits = 0
            for f in faces:
                pts = [W(v) for v in f.verts]
                c = sum(pts, Vector()) / len(pts)
                shortest = min((pts[i] - pts[i - 1]).length for i in range(len(pts)))
                tol = max(0.2 * shortest, eps)
                fverts = set(f.verts)
                samples = [c] + [c + (p - c) * 0.5 for p in pts]
                for s in samples:
                    for co, nrm, idx, d in bvh.find_nearest_range(s, tol):
                        if idx is None: continue
                        g = old[idx]
                        if fverts & set(g.verts): continue      # neighbours touch, they do not overlap
                        hits += 1
                        if covered is not None: covered.add(g)
                        break
                    else:
                        continue
                    break
            if hits: problems.append(f'{hits} new face(s) overlap existing faces')

    # mirror plane: no vertex on the mirrored side beyond the threshold
    if mirror_axes:
        out = 0
        for v in verts:
            for a in mirror_axes:
                i, sign = MIRRORED_SIDE[a]
                if v.co[i] * sign > mirror_threshold: out += 1; break
        if out: problems.append(f'{out} vertex(es) cross the mirror plane')
    return problems
