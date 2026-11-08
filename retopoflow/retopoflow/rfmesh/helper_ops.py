'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore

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
Helper operations (M18): the algorithms behind the standalone Edit Mode operators (Relax, Even,
Twist Loops, Diamond Bevel, Rotate Topology, Edit as Curve; AutoFill is patch_solver.autofill).
They work on a BMesh + to_world / to_local and reuse the shared cores:

    relax_solver  -> Relax, Even (faces)          contour_ops  -> arc-length sampling, loop twist
    patch_solver  -> Rotate Topology (REPLACE)     mesh_ops     -> transactions, edits, validation
    topology_check -> validation of new / moved faces

Positions are computed in world space (non-uniform object scale is handled by to_world /
to_local); every topology change runs in a mesh_ops transaction and is rolled back when the
result does not validate. Nothing here depends on a RetopoFlow session.
'''

import math

from mathutils import Vector, Matrix
from mathutils.geometry import interpolate_bezier

from . import mesh_ops, contour_ops, relax_solver, patch_solver, topology_check


class HelperError(mesh_ops.MeshOpError):
    pass


# ----------------------------------------------------------------------------- selection analysis

def edge_paths(edges, *, split_at=()):
    '''
    Selected edges -> simple paths [(verts, closed)]. A path ends at a branch (a vertex with other
    than two selected edges), at an open end, or at a vertex in `split_at` (corners); cycles with
    no such vertex are closed loops. Unrelated components never join.
    '''
    edges = [e for e in edges if e.is_valid]
    adj = {}
    for e in edges:
        a, b = e.verts
        adj.setdefault(a, []).append(e); adj.setdefault(b, []).append(e)
    split = set(split_at)
    node = lambda v: len(adj[v]) != 2 or v in split
    used, out = set(), []
    for v0 in adj:
        if not node(v0): continue
        for e0 in adj[v0]:
            if e0 in used: continue
            path, v, e = [v0], v0, e0
            while True:
                used.add(e)
                v = e.other_vert(v)
                path.append(v)
                if node(v): break
                e = next(x for x in adj[v] if x is not e)
                if e in used: break
            out.append((path, False))
    for e0 in edges:                                           # remaining: closed loops
        if e0 in used: continue
        v0 = e0.verts[0]
        path, v, e = [v0], v0, e0
        while True:
            used.add(e)
            v = e.other_vert(v)
            if v is v0: break
            path.append(v)
            e = next(x for x in adj[v] if x is not e)
        out.append((path, True))
    return out


def turning_degrees(pts, i, closed):
    n = len(pts)
    if not closed and (i == 0 or i == n - 1): return 0.0
    a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
    d0, d1 = b - a, c - b
    if d0.length < 1e-12 or d1.length < 1e-12: return 0.0
    return math.degrees(d0.angle(d1))


def corners(verts, closed, to_world, *, angle=None, sharp=True):
    '''Indices of a path's important corners: turns sharper than `angle` degrees, vertices where
    the path meets a sharp-marked edge, and where its boundary status changes.'''
    pts = [Vector(to_world(v.co)) for v in verts]
    out = set()
    for i, v in enumerate(verts):
        if angle is not None and turning_degrees(pts, i, closed) > angle: out.add(i)
        if sharp and any(not e.smooth for e in v.link_edges): out.add(i)
    for i in range(len(verts) - (0 if closed else 1)):
        if 0 < i or closed:
            a, b, c = verts[i - 1], verts[i], verts[(i + 1) % len(verts)]
            e0, e1 = mesh_ops.edge_between(a, b), mesh_ops.edge_between(b, c)
            if e0 and e1 and e0.is_boundary != e1.is_boundary: out.add(i)
    return out


# ----------------------------------------------------------------------------- Even

def _cubic_path(seg, sub=8):
    '''
    A smooth curve through the points (cubic Hermite, tangents scaled by the chord lengths, so
    unevenly spaced vertices do not make it overshoot: points on a straight line stay on it).
    '''
    out = []
    m = len(seg)
    def tangent(i, d):
        a, b = seg[max(i - 1, 0)], seg[min(i + 1, m - 1)]
        da, db = (seg[i] - a).length, (b - seg[i]).length
        if da + db < 1e-12: return Vector()
        return (b - a) / (da + db) * d
    for k in range(m - 1):
        p1, p2 = seg[k], seg[k + 1]
        d = (p2 - p1).length
        m1, m2 = tangent(k, d), tangent(k + 1, d)
        for s in range(sub):
            t = s / sub
            t2, t3 = t * t, t * t * t
            out.append((2 * t3 - 3 * t2 + 1) * p1 + (t3 - 2 * t2 + t) * m1 + (-2 * t3 + 3 * t2) * p2 + (t3 - t2) * m2)
    out.append(seg[-1])
    return out


def even_positions(pts, closed, fixed, smooth=False):
    '''
    Evenly spaced positions along the polyline `pts` (world) by arc length, the `fixed` indices
    kept (open ends always). Each span between fixed points is redistributed on its own path,
    so corners are never cut. smooth: along a cubic through the vertices (curved loops stay on
    their curve instead of sagging onto the chords).
    '''
    n = len(pts)
    fixed = sorted(set(fixed) | (set() if closed else {0, n - 1}))
    if closed and not fixed: fixed = [0]
    new = list(pts)
    spans = list(zip(fixed, fixed[1:] + ([fixed[0] + n] if closed else [])))
    for a, b in spans:
        idx = [k % n for k in range(a, b + 1)]
        seg = [pts[k] for k in idx]
        if smooth and len(seg) > 2:
            if closed and len(fixed) == 1:                 # wrap the neighbours of the seam
                ext = [pts[(a - 1) % n]] + seg + [pts[(b + 1) % n]]
                dense = _cubic_path(ext)[8:-8]
            else:
                dense = _cubic_path(seg)
            seg_path = dense
        else:
            seg_path = seg
        total, _ = contour_ops.polyline_length(seg_path, False)
        m = len(idx) - 1
        if m < 2 or total <= 0: continue
        arcs = [total * k / m for k in range(m + 1)]
        res = contour_ops._sample(seg_path, False, arcs)
        for k, p in zip(idx[1:-1], res[1:-1]): new[k] = Vector(p)
    return new


def even_edges(bme, edges, *, to_world, to_local, project=None, angle=None, sharp=True, smooth=False):
    '''Even spacing along every selected path (corners / branches / ends kept). Returns moved verts.'''
    paths = edge_paths(edges)
    moved = {}
    for verts, closed in paths:
        cs = corners(verts, closed, to_world, angle=angle, sharp=sharp)
        pts = [Vector(to_world(v.co)) for v in verts]
        new = even_positions(pts, closed, cs, smooth=smooth)
        for v, p, q in zip(verts, pts, new):
            if (p - q).length > 1e-9:
                if project is not None:
                    r = project(q)
                    if r is not None: q = Vector(r)
                moved[v] = q
    for v, p in moved.items(): v.co = to_local(p)
    return moved, paths


# ----------------------------------------------------------------------------- Relax (and Even for faces)

def relax(bme, verts, *, to_world, to_local, surface=None, iterations=5, strength=0.5, boundary='SLIDE',
          influences=None, fixed=()):
    '''
    The Relax Brush's solver (relax_solver) on a selection: every selected vertex has weight 1;
    unselected neighbours hold the selection in place. boundary: FIXED (mesh-boundary vertices do
    not move), SLIDE (they slide along their boundary), FREE. One iteration = one solver step at
    alpha = 0.5 x strength, so more iterations relax progressively more.
    '''
    from . import tweak_brush
    fixed = set(fixed)
    verts = [v for v in verts if v.is_valid and v not in fixed]
    bset = {v for v in verts if any(len(e.link_faces) < 2 for e in v.link_edges)}
    if boundary == 'FIXED': verts = [v for v in verts if v not in bset]
    slides = bset if boundary == 'SLIDE' else set()
    st = relax_solver.Settings(method='STEPS', iterations=1, strength=strength, rate=1.0, **(influences or {}))
    stroke = relax_solver.RelaxStroke(st, to_world=to_world, surface=surface)
    chains = tweak_brush.boundary_chains(list(slides), to_world, depth=3) if slides else {}
    weights = {v: 1.0 for v in verts}
    total = {}
    for _ in range(max(1, int(iterations))):
        mv = stroke.step(weights, dt=1.0, slides=slides, chains=chains)
        for v, p in mv.items():
            v.co = to_local(p)
            total[v] = p
        for f in {f for v in mv for f in v.link_faces}: f.normal_update()
    return total


def even_faces(bme, faces, *, to_world, to_local, surface=None, iterations=10, mode='EDGES'):
    '''
    Even for a face selection: the region's inner vertices are relaxed with only the equalizing
    influences (mode EDGES: edge lengths; ANGLES: face angles + radii); the region's border stays.
    '''
    fs = set(faces)
    inner = {v for f in fs for v in f.verts if v.link_faces and not v.is_boundary and all(g in fs for g in v.link_faces)}
    border = {v for f in fs for v in f.verts} - inner
    if mode == 'EDGES':
        infl = dict(edge_length=True, face_radius=False, face_angles=False, straighten=False, flipped=True)
    else:
        infl = dict(edge_length=False, face_radius=True, face_angles=True, straighten=False, flipped=True)
    return relax(bme, inner, to_world=to_world, to_local=to_local, surface=surface, iterations=iterations,
                 strength=1.0, boundary='FREE', influences=infl, fixed=border)


# ----------------------------------------------------------------------------- Twist Loops

def loop_sequence(edges):
    '''
    Closed loops in the selected edges, ordered along the topology path that connects them
    (consecutive loops are joined by edges between them). Raises HelperError when the loops do
    not form one unambiguous sequence.
    '''
    loops = [verts for verts, closed in edge_paths(edges) if closed]
    if not loops: raise HelperError('Twist Loops: select one or more closed edge loops')
    of = {v: i for i, lp in enumerate(loops) for v in lp}
    nbr = {i: set() for i in range(len(loops))}
    for i, lp in enumerate(loops):
        for v in lp:
            for e in v.link_edges:
                j = of.get(e.other_vert(v))
                if j is not None and j != i: nbr[i].add(j)
    if len(loops) == 1: return loops
    ends = [i for i, s in nbr.items() if len(s) == 1]
    if any(len(s) > 2 for s in nbr.values()) or len(ends) != 2 or any(not s for s in nbr.values()):
        raise HelperError('Twist Loops: the selected loops do not form one sequence of cross sections')
    order, prev, cur = [ends[0]], None, ends[0]
    while len(order) < len(loops):
        nxt = next(j for j in nbr[cur] if j != prev)
        order.append(nxt); prev, cur = cur, nxt
    return [loops[i] for i in order]


def _newell(ps):
    n = Vector((0.0, 0.0, 0.0))
    for a, b in zip(ps, ps[1:] + ps[:1]):
        n.x += (a.y - b.y) * (a.z + b.z); n.y += (a.z - b.z) * (a.x + b.x); n.z += (a.x - b.x) * (a.y + b.y)
    return n


def twist_loops(bme, edges, *, angle, to_world, to_local, retain_shape=True, project=None, reverse=False):
    '''
    Twist the selected cross-section loops progressively: the first loop by 0, the last by `angle`
    (one loop: by `angle`), interpolated linearly in between. Each loop turns about its own axis
    (centroid + Newell normal: the topology's local frame, not a world axis). retain_shape slides
    the vertices along the loop's own curve; otherwise the loop rotates rigidly.
    '''
    loops = loop_sequence(edges)
    if reverse: loops = loops[::-1]               # which end of the sequence stays (0)
    n = len(loops)
    moved = {}
    for i, lp in enumerate(loops):
        t = 1.0 if n == 1 else i / (n - 1)
        a = angle * t
        if abs(a) < 1e-12: continue
        pts = [Vector(to_world(v.co)) for v in lp]
        if retain_shape:
            new = contour_ops.twist(pts, True, pts, a / (2 * math.pi) * len(pts))
        else:
            c = sum(pts, Vector()) / len(pts)
            ax = _newell(pts)
            if ax.length < 1e-12: raise HelperError('Twist Loops: a loop has no area to turn about')
            R = Matrix.Rotation(a, 3, ax.normalized())
            new = [c + R @ (p - c) for p in pts]
        for v, q in zip(lp, new):
            if project is not None:
                r = project(Vector(q))
                if r is not None: q = r
            moved[v] = Vector(q)
    for v, p in moved.items(): v.co = to_local(p)
    return moved, loops


# ----------------------------------------------------------------------------- Diamond Bevel

def _side_edge(v, face, exclude):
    '''The edge of `face` at `v` other than `exclude`.'''
    return next(e for e in face.edges if v in e.verts and e is not exclude)


def diamond_bevel(bme, edges, *, width=0.25, to_world, to_local):
    '''
    RF4 Diamond Bevel on a selected edge chain in quad topology: two edge rows parallel to the
    chain (a crease), each end inside the mesh capped with a diamond quad, an end on the mesh
    boundary running straight off. Supported: one simple open chain whose vertices have valence 4
    (an inner end) or 3 (an end on the boundary), all faces around it quads. Otherwise HelperError
    and the mesh is unchanged. Returns the new edges (the two rows).
    '''
    paths = edge_paths(edges)
    if len(paths) != 1 or paths[0][1]:
        raise HelperError('Diamond Bevel: select one connected, open chain of edges')
    chain = paths[0][0]
    n = len(chain) - 1
    cedges = [mesh_ops.edge_between(chain[i], chain[i + 1]) for i in range(n)]
    for e in cedges:
        if len(e.link_faces) != 2 or any(len(f.verts) != 4 for f in e.link_faces):
            raise HelperError('Diamond Bevel: every chain edge needs a quad on both sides')
    for i, v in enumerate(chain):
        inner = 0 < i < n
        val = len(v.link_edges)
        if inner and (val != 4 or any(len(f.verts) != 4 for f in v.link_faces) or v.is_boundary):
            raise HelperError('Diamond Bevel: the chain must run through regular (valence 4) vertices')
        if not inner and val not in (3, 4):
            raise HelperError('Diamond Bevel: unsupported vertex at a chain end (poles are not supported)')
        if not inner and val == 4 and any(len(f.verts) != 4 for f in v.link_faces):
            raise HelperError('Diamond Bevel: unsupported faces around a chain end')
    # left / right faces of every chain edge, consistently
    sides = []
    f0 = cedges[0].link_faces
    left = f0[0]
    for i, e in enumerate(cedges):
        fa, fb = e.link_faces
        if i > 0:
            prev_side = _side_edge(chain[i], sides[-1][0], cedges[i - 1])
            left = fa if prev_side in fa.edges else (fb if prev_side in fb.edges else None)
            if left is None: raise HelperError('Diamond Bevel: the chain does not follow an edge loop')
        right = fb if left is fa else fa
        sides.append((left, right))
    # side edges per chain vertex (left, right), from the faces next to the chain
    def side_edges(i):
        out = []
        for s in (0, 1):
            if i < n: out.append(_side_edge(chain[i], sides[i][s], cedges[i]))
            else: out.append(_side_edge(chain[i], sides[i - 1][s], cedges[i - 1]))
        return out
    with mesh_ops.transaction(bme, 'Diamond Bevel'):
        new_rows = ([], [])
        split = {}
        for i, v in enumerate(chain):
            for s, se in enumerate(side_edges(i)):
                ne, nv = mesh_ops.split_edge(bme, se, v, width)
                split[(i, s)] = nv
        new_edges = []
        # rows: split the chain-side faces along the new vertices
        for i in range(n):
            for s in (0, 1):
                f = next(f for f in cedges[i].link_faces if split[(i, s)] in f.verts and split[(i + 1, s)] in f.verts)
                mesh_ops.split_face(bme, f, split[(i, s)], split[(i + 1, s)])
                e = mesh_ops.edge_between(split[(i, s)], split[(i + 1, s)])
                new_edges.append(e); new_rows[s].append(e)
        # inner ends: diamond quad
        for i, j in ((0, 1), (n, n - 1)):
            v = chain[i]
            if v.is_boundary: continue                      # runs straight off the boundary
            nxt = chain[j]
            cont = next(e for e in v.link_edges if e.other_vert(v) not in (nxt, split[(i, 0)], split[(i, 1)]))
            w = cont.other_vert(v)
            for s in (0, 1):
                f = next(f for f in cont.link_faces if split[(i, s)] in f.verts)
                mesh_ops.split_face(bme, f, split[(i, s)], w)
                new_edges.append(mesh_ops.edge_between(split[(i, s)], w))
            mesh_ops.dissolve_edges(bme, [cont], use_verts=False)
            # the end vertex moves into the chain so the diamond is a real rhombus
            p, q = Vector(to_world(v.co)), Vector(to_world(nxt.co))
            v.co = to_local(p + (q - p) * width)
        new_edges = [e for e in new_edges if e.is_valid]
        faces = {f for e in new_edges for f in e.link_faces} | {f for v in chain for f in v.link_faces}
        probs = topology_check.check(bme, list(faces), to_world=to_world)
        if probs: raise HelperError(f'Diamond Bevel: result not valid ({probs[0]})')
        return new_edges


# ----------------------------------------------------------------------------- Rotate Topology

def rotate_topology(bme, faces, *, steps=1, to_world, to_local, project=None):
    '''
    Rotate the topology of a face region: its boundary keeps every vertex, the corners the
    region's grid hangs on move `steps` vertices along the boundary, and the inside is re-solved
    by the Patch Solver (REPLACE) and projected back onto the region's original surface.
    Returns the new faces. HelperError (mesh unchanged) when the region cannot be re-filled.
    '''
    faces = [f for f in faces if f.is_valid]
    if not faces: raise HelperError('Rotate Topology: select faces')
    settings = patch_solver.Settings()
    pin = patch_solver.extract(bme, faces=faces, to_world=to_world, settings=settings)
    if pin.kind != 'REPLACE' or len(pin.boundaries) != 1:
        raise HelperError(f'Rotate Topology: {pin.message or "select one region of faces with one outer boundary"}')
    b = pin.boundaries[0]
    m = len(b.verts)
    cs = sorted(b.corners)
    if len(cs) != 4: raise HelperError('Rotate Topology: the region needs four corners')
    new_cs = sorted((c + steps) % m for c in cs)
    overrides = {b.verts[c]: False for c in cs}
    overrides.update({b.verts[c]: True for c in new_cs})
    settings = patch_solver.Settings(corner_overrides=overrides)
    pin = patch_solver.extract(bme, faces=faces, to_world=to_world, settings=settings)
    sols = patch_solver.solve(bme, pin, settings, to_world=to_world, to_local=to_local, project=project)
    valid = [s for s in sols if s.valid and s.kind == 'GRID']
    if not valid:
        why = sols[0].problems[0] if sols and sols[0].problems else 'no grid for these corners'
        raise HelperError(f'Rotate Topology: {why}')
    return patch_solver.commit(bme, valid[0], pin, to_local=to_local)


# ----------------------------------------------------------------------------- Edit as Curve

def bezier_polyline(points, handles_l, handles_r, closed, resolution=24):
    '''Polyline of a Bezier spline (world).'''
    n = len(points)
    out = []
    for k in range(n if closed else n - 1):
        a, b = k, (k + 1) % n
        seg = interpolate_bezier(points[a], handles_r[a], handles_l[b], points[b], resolution + 1)
        out.extend(seg[:-1])
    if not closed: out.append(points[-1])
    return [Vector(p) for p in out]


def arc_params(pts, closed):
    '''Normalised arc-length parameter of every point of a polyline (0 .. 1; closed: 0 .. < 1).'''
    total, segs = contour_ops.polyline_length(pts, closed)
    acc, out = 0.0, []
    for k in range(len(pts)):
        out.append(acc / total if total else 0.0)
        if k < len(segs): acc += segs[k]
    return out


def apply_curve(path_verts, closed, params, curve_points, to_local):
    '''Move a path's vertices onto the edited curve at their original arc-length parameters.'''
    total, _ = contour_ops.polyline_length(curve_points, closed)
    pos = contour_ops._sample(curve_points, closed, [p * total for p in params])
    for v, p in zip(path_verts, pos): v.co = to_local(Vector(p))
    return pos
