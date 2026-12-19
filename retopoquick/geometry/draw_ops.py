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
PolyPen: what a Ctrl+click does (`decide`) and the topology operations behind it.

Works on a BMesh in its own coordinates; the caller turns the mouse into positions (surface
hit, snapping) and a view direction. Headless-testable (bmesh/mathutils, mesh_ops, selection).

Insert modes (RetopoFlow 4 names in brackets):
    'Tri/Quad'    [Tri / Quad] vertex -> edge -> triangle -> quad (a selected triangle becomes
                  a quad with the clicked fourth corner)
    'Quad-Only'   [Quad]       one click on a selected edge (chain) makes quads
    'Tri-Only'    [Triangle]   triangles, never converted into quads
    'Edge-Only'   [Edge]       vertices and edges, no faces
    'Vertex-Only' [Vertex]     unconnected vertices only

Operations (each atomic through mesh_ops.transaction: on failure nothing changes):
    insert_vertex        new vertex, optionally splitting the edge under it
    connect              selected vertex -> vertex / point on an edge / point in a face:
                         an edge, or a knife cut (through as many faces as needed) when both
                         ends are on the mesh; a cut ending inside a face leaves loose edges that
                         split the face once a later cut reaches another side
    edge_triangle        triangle from a selected edge and a point / vertex
    triangle_to_quad     the selected triangle gets a fourth corner
    edge_quad            quad from a selected edge towards a point (Quad mode)
    fill_edges           quad between two edges (edge-to-edge fill)
    extrude_edges        a selected boundary edge chain extruded by an offset (Quad mode)
    loop_cut             knife between two edges of the same face loop with "Knife Loop Cuts":
                         a partial edge loop instead of a straight cut
    quad_junction        knife from one side of a quad to an adjacent side with "Knife
                         Junctions": the quad becomes three quads
    loop_rails / slide_loop   Tweak Loops: slide an edge loop along its side edges
'''

from mathutils import Vector
from mathutils.geometry import intersect_line_plane

from . import mesh_ops
from . import selection

MODES = ('Tri/Quad', 'Quad-Only', 'Tri-Only', 'Edge-Only', 'Vertex-Only')
RF4_NAMES = {'Tri/Quad': 'Tri / Quad', 'Quad-Only': 'Quad', 'Tri-Only': 'Triangle',
             'Edge-Only': 'Edge', 'Vertex-Only': 'Vertex'}


class DrawError(mesh_ops.MeshOpError):
    pass


# ----------------------------------------------------------------------------- helpers

def _u(e):
    return mesh_ops.unwrap(e)


def is_boundary(edge):
    return len(edge.link_faces) <= 1


def _sel(bme):
    v, e, f = selection.selected(bme)
    return v, e, f


def island_of(v):
    return selection.linked_verts([v])


def edge_chain(edges):
    '''Ordered vertices of a simple open chain of edges, or None (branching, closed, split).'''
    edges = list(dict.fromkeys(_u(e) for e in edges))
    if not edges: return None
    count = {}
    for e in edges:
        for v in e.verts: count[v] = count.get(v, 0) + 1
    if any(c > 2 for c in count.values()): return None
    ends = [v for v, c in count.items() if c == 1]
    if len(ends) != 2: return None
    order, prev, cur = [ends[0]], None, ends[0]
    remaining = set(edges)
    while remaining:
        nxt = next((e for e in cur.link_edges if e in remaining), None)
        if nxt is None: return None
        remaining.discard(nxt)
        cur = nxt.other_vert(cur)
        order.append(cur)
    return order


def closest_on_edge(edge, co):
    '''(point, factor from edge.verts[0]) of the point of `edge` closest to `co`.'''
    a, b = edge.verts[0].co, edge.verts[1].co
    ab = b - a
    t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (Vector(co) - a).dot(ab) / ab.length_squared))
    return a + ab * t, t


def split_edge_at(bme, edge, co):
    '''New vertex on `edge` at the point closest to `co` (kept strictly inside the edge).'''
    _, t = closest_on_edge(edge, co)
    t = min(max(t, 0.02), 0.98)
    v0 = edge.verts[0]
    _, nv = mesh_ops.split_edge(bme, edge, v0, t)
    return nv


# ----------------------------------------------------------------------------- decision

def decide(mode, bme, *, hover_vert=None, hover_edge=None, hover_face=None, insert_edge=None):
    '''
    What Ctrl+click does with the current selection and what is under the mouse.
    hover_*: elements within the merge distance; insert_edge: edge within the insert distance.
    Returns an action name (see apply()).
    '''
    if mode not in MODES:
        raise ValueError(f'unknown PolyPen insert mode {mode!r}')
    hover_vert, hover_edge, hover_face, insert_edge = (
        None if x is None else _u(x) for x in (hover_vert, hover_edge, hover_face, insert_edge))
    sv, se, sf = _sel(bme)
    nv, ne, nf = len(sv), len(se), len(sf)

    if mode == 'Vertex-Only':
        return 'vertex'

    if insert_edge is not None and insert_edge.select and mode != 'Edge-Only':
        return 'split selected edge'

    if mode == 'Edge-Only':
        return 'vertex' if nv == 0 else 'edge'

    if nv == 1 and ne == 0 and nf == 0:
        return 'connect'                                     # edge, or knife on the mesh

    if ne and nf == 0 or (ne and mode == 'Quad-Only'):
        fill = (hover_vert is None and hover_edge is not None and is_boundary(hover_edge)
                and not any(v in sv for v in hover_edge.verts)
                and not any(e in f.edges for v in hover_edge.verts for f in v.link_faces for e in se))
        if fill and mode != 'Tri-Only' or (fill and mode == 'Tri-Only' and ne == 1):
            return 'fill edges'
        if mode == 'Quad-Only':
            chain = edge_chain(se)
            if chain and len(chain) > 2 and all(is_boundary(e) for e in se):
                return 'extrude edges'
            return 'edge quad'
        return 'edge triangle'

    if nv == 3 and ne == 3 and nf == 1:
        return 'triangle to quad' if mode == 'Tri/Quad' else 'edge triangle'

    return 'vertex'


# ----------------------------------------------------------------------------- operations

def insert_vertex(bme, co, *, edge=None):
    '''New vertex at `co`; with `edge`, the edge is split there instead (vertex on the edge).'''
    with mesh_ops.transaction(bme, 'insert vertex'):
        if edge is not None:
            return split_edge_at(bme, _u(edge), co)
        return mesh_ops.create_vert(bme, Vector(co))


def connect(bme, v0, *, vert=None, edge=None, co=None, face=None, view_dir=None):
    '''
    Selected vertex v0 to a target: an existing vertex, a point `co` on `edge`, or a point
    `co` inside `face`, or free space (`co` only). Returns the end vertex.

    - Same face: the face is split (a cut through one face).
    - Both on the same mesh island but not sharing a face: knife through the faces in between
      (needs `view_dir`, the view direction at the cut, to define the cut plane).
    - Inside a face (not reachable as a split): the new vertex is connected by a loose edge;
      when a later cut from it reaches the face boundary the face is split along the path.
    - Otherwise: a new edge.
    '''
    v0 = _u(v0)
    with mesh_ops.transaction(bme, 'PolyPen connect'):
        if vert is not None:
            v1 = _u(vert)
            if v1 is v0: return v0
        elif edge is not None:
            edge = _u(edge)
            if v0 in edge.verts:
                return split_edge_at(bme, edge, co)
            v1 = None
        else:
            v1 = None

        # end inside a face: a loose cut (completed later)
        if v1 is None and edge is None and face is not None:
            v1 = mesh_ops.create_vert(bme, Vector(co))
            mesh_ops.create_edge(bme, v0, v1)
            return v1

        # the end vertex on an edge is created here (it may end up being a knife exit)
        if v1 is None and edge is not None:
            v1 = split_edge_at(bme, edge, co)
        if v1 is None:
            v1 = mesh_ops.create_vert(bme, Vector(co))
            mesh_ops.create_edge(bme, v0, v1)
            return v1

        if mesh_ops.edge_between(v0, v1): return v1
        shared = [f for f in v0.link_faces if f in v1.link_faces]
        if shared:
            mesh_ops.split_face(bme, shared[0], v0, v1)
            return v1
        if _completes_loose_cut(bme, v0, v1):
            return v1
        if v0.link_faces and v1.link_faces and v1 in island_of(v0) and view_dir is not None:
            knife(bme, v0, v1, view_dir)
            return v1
        mesh_ops.create_edge(bme, v0, v1)
        return v1


def _loose_chain_back(v):
    '''From a loose-edge end: the chain of loose verts back to a vertex with faces, or None.'''
    chain, prev, cur = [v], None, v
    while True:
        loose = [e for e in cur.link_edges if not e.link_faces]
        nxt = [e.other_vert(cur) for e in loose if e.other_vert(cur) is not prev]
        if len(nxt) != 1: return None
        prev, cur = cur, nxt[0]
        chain.append(cur)
        if cur.link_faces: return list(reversed(chain))     # boundary vertex first
        if len(chain) > 10000: return None


def _completes_loose_cut(bme, v0, v1):
    '''v0 ends a loose cut that started on a face F; v1 is on F: split F along the cut.'''
    if v0.link_faces: return False
    chain = _loose_chain_back(v0)
    if not chain: return False
    b0 = chain[0]
    faces = [f for f in b0.link_faces if f in v1.link_faces]
    if not faces or b0 is v1: return False
    coords = [v.co.copy() for v in chain[1:]]
    for v in chain[1:]:
        bme.verts.remove(v)                                  # loose path replaced by the split
    mesh_ops.refresh_tables(bme)
    mesh_ops.split_face(bme, faces[0], b0, v1, coords=coords)
    return True


def knife(bme, v_start, v_end, view_dir, *, max_faces=1000):
    '''
    Cut from v_start to v_end through the faces between them, along the plane that contains
    both points and the view direction (what the user sees as a straight cut). Every edge
    the plane crosses on the way is split and each face is split along the cut.
    Returns the list of vertices on the cut (start..end).
    '''
    a, b = v_start.co.copy(), v_end.co.copy()
    d = b - a
    n = d.cross(Vector(view_dir))
    if n.length < 1e-9:
        raise DrawError('knife: the cut is parallel to the view')
    n.normalize()
    side = lambda p: n.dot(p - a)

    path = [v_start]
    cur = v_start
    for _ in range(max_faces):
        prev = path[-2] if len(path) > 1 else None
        faces = [f for f in cur.link_faces if prev is None or prev not in f.verts]
        target_faces = [f for f in faces if v_end in f.verts]
        if target_faces:
            if not mesh_ops.edge_between(cur, v_end):
                mesh_ops.split_face(bme, target_faces[0], cur, v_end)
            path.append(v_end)
            return path
        best = None
        for f in faces:
            for e in f.edges:
                if cur in e.verts: continue
                p0, p1 = e.verts[0].co, e.verts[1].co
                s0, s1 = side(p0), side(p1)
                if s0 * s1 > 0 or abs(s0 - s1) < 1e-12: continue
                t = s0 / (s0 - s1)
                pt = p0 + (p1 - p0) * t
                along = (pt - a).dot(d) / d.length_squared
                if (pt - cur.co).dot(d) <= 1e-9 or along > 1.0 + 1e-6: continue
                if best is None or along < best[0]:
                    best = (along, f, e, t, pt)
        if best is None:
            raise DrawError('knife: the cut does not reach the end point through faces')
        _, f, e, t, pt = best
        if t < 1e-4 or t > 1 - 1e-4:
            nv = e.verts[0] if t < 0.5 else e.verts[1]           # crosses at a vertex
        else:
            _, nv = mesh_ops.split_edge(bme, e, e.verts[0], t)
            nv.co = pt
        if not mesh_ops.edge_between(cur, nv):
            shared = [g for g in cur.link_faces if g in nv.link_faces]
            if not shared:
                raise DrawError('knife: lost the face while cutting')
            mesh_ops.split_face(bme, shared[0], cur, nv)
        path.append(nv)
        cur = nv
    raise DrawError('knife: too many faces')


def edge_triangle(bme, edge, *, vert=None, co=None):
    edge = _u(edge)
    with mesh_ops.transaction(bme, 'PolyPen triangle'):
        v2 = _u(vert) if vert is not None else mesh_ops.create_vert(bme, Vector(co))
        if v2 in edge.verts: raise DrawError('edge triangle: the vertex is on the edge')
        f = mesh_ops.create_face(bme, [edge.verts[0], edge.verts[1], v2])
        return f, v2


def triangle_to_quad(bme, face, edge, *, vert=None, co=None):
    '''Split `edge` of the triangle `face` and put the new corner at `co` (or merge into `vert`).'''
    face, edge = _u(face), _u(edge)
    if len(face.verts) != 3 or edge not in face.edges:
        raise DrawError('triangle to quad: needs a triangle and one of its edges')
    with mesh_ops.transaction(bme, 'PolyPen triangle to quad'):
        _, nv = mesh_ops.split_edge(bme, edge, edge.verts[0], 0.5)
        if vert is not None and _u(vert) is not nv:
            nv = mesh_ops.merge_verts(bme, [_u(vert), nv], co=_u(vert).co.copy())
        else:
            nv.co = Vector(co)
        return nv


def _orient_pair(a0, a1, b0, b1):
    '''Order b so that the quad a0, a1, b1, b0 does not cross (shorter sides).'''
    straight = (a0.co - b0.co).length + (a1.co - b1.co).length
    crossed = (a0.co - b1.co).length + (a1.co - b0.co).length
    return (b0, b1) if straight <= crossed else (b1, b0)


def fill_edges(bme, e0, e1):
    '''Quad between two edges (edge-to-edge fill).'''
    e0, e1 = _u(e0), _u(e1)
    if set(e0.verts) & set(e1.verts):
        raise DrawError('fill edges: the edges share a vertex')
    a0, a1 = e0.verts
    b0, b1 = _orient_pair(a0, a1, *e1.verts)
    with mesh_ops.transaction(bme, 'PolyPen fill'):
        return mesh_ops.create_face(bme, [a0, a1, b1, b0])


def edge_quad(bme, edge, co_a1, co_a0, *, vert_a1=None, vert_a0=None):
    '''Quad from `edge` (a0, a1) to new/existing corners next to a1 and a0.'''
    edge = _u(edge)
    a0, a1 = edge.verts
    with mesh_ops.transaction(bme, 'PolyPen quad'):
        b1 = _u(vert_a1) if vert_a1 is not None else mesh_ops.create_vert(bme, Vector(co_a1))
        b0 = _u(vert_a0) if vert_a0 is not None else mesh_ops.create_vert(bme, Vector(co_a0))
        f = mesh_ops.create_face(bme, [a0, a1, b1, b0])
        return f, (b0, b1)


def extrude_edges(bme, edges, offset_fn=None, *, positions=None):
    '''
    Extrude a chain of boundary edges: every chain vertex v gets a copy at offset_fn(v.co)
    (e.g. moved by the mouse delta and projected onto the surface), or at positions[v], joined by quads.
    Returns (new edges along the extruded side, new verts in chain order).
    '''
    chain = edge_chain(edges)
    if not chain: raise DrawError('extrude: the selected edges are not a simple chain')
    if not all(is_boundary(_u(e)) for e in edges):
        raise DrawError('extrude: only boundary edges can be extruded')
    with mesh_ops.transaction(bme, 'PolyPen extrude'):
        new = [mesh_ops.create_vert(bme, Vector(positions[v] if positions is not None else offset_fn(v.co.copy()))) for v in chain]
        for (a0, a1), (b0, b1) in zip(zip(chain, chain[1:]), zip(new, new[1:])):
            # wind opposite to the existing face on the shared edge (HOTFIX 13A: the extruded
            # quads had flipped normals when the existing face ran a0 -> a1)
            e = mesh_ops.edge_between(a0, a1)
            same_dir = e is not None and e.link_loops and e.link_loops[0].vert is a0
            mesh_ops.create_face(bme, [a1, a0, b0, b1] if same_dir else [a0, a1, b1, b0])
        side = [mesh_ops.edge_between(b0, b1) for b0, b1 in zip(new, new[1:])]
        return side, new


def extrude_frame(chain_world, normals, inside, *, miter_max=2.0):
    '''
    Unit-width offsets for a constant-width extrusion of a chain (world space). Each chain edge
    pushes out along its perpendicular in the surface (normal x tangent), away from `inside`
    (per edge: a point on the existing face's side, or None for a wire edge); a vertex between two
    edges gets the mitered average so both edges keep the width, capped at miter_max.
    Returns one offset Vector per chain vertex; vertex i moves to chain_world[i] + offset * width.
    '''
    pts = [Vector(p) for p in chain_world]
    perps = []
    for i, (a, b) in enumerate(zip(pts, pts[1:])):
        t = b - a
        n = (Vector(normals[i]) + Vector(normals[i + 1]))
        p = n.cross(t)
        if p.length < 1e-12: p = t.orthogonal()
        p.normalize()
        if inside[i] is not None and p.dot(Vector(inside[i]) - (a + b) / 2) > 0: p = -p
        perps.append(p)
    for i in range(1, len(perps)):
        # (wire edges have no side: follow the neighbour so the chain does not fold)
        if inside[i] is None and perps[i].dot(perps[i - 1]) < 0: perps[i] = -perps[i]
    out = []
    for i in range(len(pts)):
        ps = perps[max(i - 1, 0):i + 1]
        d = sum(ps, Vector((0, 0, 0)))
        if d.length < 1e-12: d = ps[0].copy()
        d.normalize()
        c = min(d.dot(p) for p in ps)
        out.append(d * min(1.0 / c, miter_max) if c > 1e-6 else d * miter_max)
    return out


def extrude_width(chain_world, offsets, hit):
    '''Width that puts the extruded side under `hit`: measured from the nearest chain vertex.'''
    i = min(range(len(chain_world)), key=lambda k: (Vector(hit) - Vector(chain_world[k])).length)
    o = offsets[i]
    return (Vector(hit) - Vector(chain_world[i])).dot(o) / max(o.length_squared, 1e-12)


def ring_between(e0, e1):
    '''Edges of the face loop (edge ring) from e0 to e1 inclusive, or None.'''
    e0, e1 = _u(e0), _u(e1)
    ring, closed = selection.edge_ring(e0)
    if e1 not in ring: return None
    i0, i1 = ring.index(e0), ring.index(e1)
    if i0 <= i1: path = ring[i0:i1 + 1]
    else: path = list(reversed(ring[i1:i0 + 1]))
    if closed:
        alt = ring[i1:] + ring[:i0 + 1] if i0 < i1 else ring[i0:] + ring[:i1 + 1]
        if len(alt) < len(path): path = list(reversed(alt)) if i0 < i1 else alt
    return path


def loop_cut(bme, e0, e1, co0, co1):
    '''
    Knife Loop Cuts: a partial edge loop across the quads between e0 and e1 (same face loop).
    The cut position along each ring edge blends linearly from the point at co0 (on e0) to
    the point at co1 (on e1). Returns the new vertices in order.
    '''
    ring = ring_between(e0, e1)
    if not ring or len(ring) < 2: raise DrawError('loop cut: the edges are not in the same face loop')
    _, t0 = closest_on_edge(ring[0], co0)
    _, t1 = closest_on_edge(ring[-1], co1)
    # orient each ring edge consistently (verts on the same side as ring[0].verts[0])
    sides = [ring[0].verts[0]]
    for prev, e in zip(ring, ring[1:]):
        f = next(g for g in prev.link_faces if e in g.edges)
        ref = sides[-1]
        # the vertex of e connected to ref by an edge of f (not prev/e)
        nxt = next(v for v in e.verts if any(x in f.edges and ref in x.verts and v in x.verts for x in v.link_edges))
        sides.append(nxt)
    if ring[-1].verts[0] is not sides[-1]: t1 = 1 - t1
    with mesh_ops.transaction(bme, 'PolyPen loop cut'):
        n = len(ring) - 1
        new = []
        for i, (e, s) in enumerate(zip(ring, sides)):
            t = t0 + (t1 - t0) * (i / n if n else 0)
            t = min(max(t, 0.02), 0.98)
            _, nv = mesh_ops.split_edge(bme, e, s, t)
            new.append(nv)
        for a, b in zip(new, new[1:]):
            f = next((g for g in a.link_faces if b in g.verts), None)
            if f is None: raise DrawError('loop cut: consecutive cut points do not share a face')
            mesh_ops.split_face(bme, f, a, b)
        return new


def quad_junction(bme, face, ea, eb, co_a, co_b):
    '''
    Knife Junctions: a cut from side ea to the adjacent side eb of the quad `face` turns it into
    three quads: points a (on ea), b (on eb), a center c, and edges a-c, b-c, c-opposite corner.
    '''
    face, ea, eb = _u(face), _u(ea), _u(eb)
    if len(face.verts) != 4: raise DrawError('junction: needs a quad')
    corner = set(ea.verts) & set(eb.verts)
    if len(corner) != 1 or ea not in face.edges or eb not in face.edges:
        raise DrawError('junction: the edges must be adjacent sides of the quad')
    v1 = corner.pop()
    v0 = ea.other_vert(v1)
    v2 = eb.other_vert(v1)
    v3 = next(v for v in face.verts if v not in (v0, v1, v2))
    with mesh_ops.transaction(bme, 'PolyPen junction'):
        mesh_ops.delete_faces(bme, [face], delete_loose_edges=False, delete_loose_verts=False)
        a = split_edge_at(bme, ea, co_a)
        b = split_edge_at(bme, eb, co_b)
        c = mesh_ops.create_vert(bme, ((a.co + b.co) / 2 + (v1.co + v3.co) / 2) / 2)
        faces = [
            mesh_ops.create_face(bme, [v1, b, c, a]),
            mesh_ops.create_face(bme, [a, c, v3, v0]),
            mesh_ops.create_face(bme, [c, b, v2, v3]),
        ]
        return faces, (a, b, c)


# ----------------------------------------------------------------------------- tweak loops

def loop_rails(loop_edges):
    '''
    For an edge loop: every loop vertex with its two side neighbours (the other ends of its
    non-loop edges in the quads on either side of the loop), consistently labelled along the
    loop. {vert: (side_a_vert, side_b_vert)}; a side is None at a boundary.
    '''
    edges = [_u(e) for e in loop_edges]
    lset = set(edges)
    # walk the loop in order (open or closed)
    order = edge_chain(edges)
    if order is None:
        start = edges[0].verts[0]
        order, cur, prev_e = [start], start, None
        while True:
            nxt = next((e for e in cur.link_edges if e in lset and e is not prev_e), None)
            if nxt is None: break
            cur, prev_e = nxt.other_vert(cur), nxt
            if cur is start: break
            order.append(cur)
        closed = True
    else:
        closed = False
    def side_vert(v, f, loop_e):
        e = next((x for x in f.edges if v in x.verts and x is not loop_e and x not in lset), None)
        return e.other_vert(v) if e else None
    rails = {}
    pairs = list(zip(order, order[1:] + ([order[0]] if closed else [])))
    face_a = None
    for v, w in pairs:
        e = mesh_ops.edge_between(v, w)
        faces = list(e.link_faces)
        if face_a is None:
            fa = faces[0] if faces else None
        else:
            # the face on side a shares the side-a rail edge of v
            ra = rails.get(v, (None, None))[0]
            fa = next((f for f in faces if ra is not None and ra in f.verts), faces[0] if faces else None)
        fb = next((f for f in faces if f is not fa), None)
        face_a = fa
        for x in (v, w):
            a_old, b_old = rails.get(x, (None, None))
            a = side_vert(x, fa, e) if fa else None
            b = side_vert(x, fb, e) if fb else None
            rails[x] = (a_old or a, b_old or b)
    return rails


def slide_loop(rails, origin, t):
    '''Move loop verts along their rails: t in [-1, 1] (negative towards side a). origin: {v: co}.'''
    for v, (a, b) in rails.items():
        o = origin[v]
        target = a if t < 0 else b
        if target is None: v.co = o; continue
        v.co = o + (target.co - o) * abs(t)
