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
Selection semantics and topology walks on a BMesh, following Blender's conventions.

- Hidden elements are never selected, inverted, walked through or returned.
- BMesh ignores selection changes of hidden elements, and flushes on assignment: deselecting an edge or face (in vertex select mode) also
  deselects its vertices. Selection states are therefore rebuilt by clearing everything and
  then only *setting* elements, never by assigning False to individual edges/faces.
- Selecting a face selects its edges and vertices; selecting an edge selects its vertices
  (`flush_from`), and an edge/face counts as selected when all of its vertices are (vertex
  mode flush). `validate()` reports selection states that break these rules.
- Edge loops follow Blender: through vertices with exactly 4 edges (and 4 faces when inside
  the mesh), stopping at poles, boundaries and non-manifold edges; on a boundary edge the
  loop follows the boundary. Edge rings cross quads to the opposite edge.
- Shortest paths use edge length (Blender's default), optionally restricted to a set of
  allowed elements (e.g. the visible ones).
- Region selection (box, lasso, circle/paint) works with a caller-supplied projection and an
  optional visibility test, with Blender's modes: SET, ADD, SUB, XOR (box), AND.

Depends on bmesh/mathutils only (headless-testable).
'''

import heapq
from collections import deque

from bmesh.types import BMVert, BMEdge, BMFace
from mathutils import Vector


def _unwrap(e):
    return getattr(e, 'bmelem', e)


def _visible(e):
    return e is not None and e.is_valid and not e.hide


# ----------------------------------------------------------------------------- basic operations

def flush_from(elems):
    '''Select elements and their sub-elements (face -> edges, verts; edge -> verts).'''
    for e in map(_unwrap, elems):
        if not _visible(e):
            continue
        e.select = True
        if isinstance(e, BMEdge):
            for v in e.verts: v.select = True
        elif isinstance(e, BMFace):
            for x in e.edges: x.select = True
            for v in e.verts: v.select = True


def set_vertex_selection(bme, verts):
    '''
    Select exactly `verts` (visible ones), plus every visible edge/face whose vertices are all
    selected (vertex select mode). Everything else ends up unselected.
    '''
    verts = {v for v in map(_unwrap, verts) if _visible(v)}
    deselect_all(bme)
    for v in verts:
        v.select = True
    for e in bme.edges:
        if not e.hide and e.verts[0] in verts and e.verts[1] in verts:
            e.select = True
    for f in bme.faces:
        if not f.hide and all(v in verts for v in f.verts):
            f.select = True


def flush_vertex_mode(bme):
    '''Edges/faces are selected exactly when all their (visible) vertices are.'''
    set_vertex_selection(bme, [v for v in bme.verts if v.select])


def select_all(bme):
    for seq in (bme.verts, bme.edges, bme.faces):
        for e in seq:
            if not e.hide:
                e.select = True


def deselect_all(bme):
    for seq in (bme.faces, bme.edges, bme.verts):
        for e in seq:
            if not e.select:
                continue
            if e.hide:
                # BMesh ignores (de)selection of hidden elements; `hide` is a plain flag, so
                # lift it for the moment of deselecting (geometry hidden while selected)
                e.hide = False
                e.select = False
                e.hide = True
            else:
                e.select = False


def hide(elems):
    '''
    Hide elements, deselecting them first (Blender's hide deselects; BMesh cannot deselect an
    element once it is hidden). All deselection happens before any hiding. As in Blender, a
    hidden vertex hides its edges and faces, and a hidden edge its faces.
    '''
    elems = {e for e in map(_unwrap, elems) if e is not None and e.is_valid}
    for e in list(elems):
        if isinstance(e, BMVert):
            elems.update(e.link_edges); elems.update(e.link_faces)
        elif isinstance(e, BMEdge):
            elems.update(e.link_faces)
    # deselecting a face/edge also deselects its vertices, including ones that stay visible
    # (shared with neighbours): remember those and restore them and their elements afterwards
    border = {v for e in elems if not isinstance(e, BMVert) for v in e.verts if v not in elems}
    keep = {v for v in border if v.select and not v.hide}
    order = {BMFace: 0, BMEdge: 1, BMVert: 2}
    elems = sorted(elems, key=lambda e: order[type(e)])
    for e in elems:
        if e.select and not e.hide:
            e.select = False
    for e in elems:
        e.hide = True
    for v in keep:
        v.select = True
    for v in keep:
        for e in v.link_edges:
            if not e.hide and all(x.select for x in e.verts): e.select = True
        for f in v.link_faces:
            if not f.hide and all(x.select for x in f.verts): f.select = True


def invert(bme):
    '''Invert the vertex selection of visible geometry; hidden elements stay unselected.'''
    set_vertex_selection(bme, [v for v in bme.verts if not v.select])


def selected(bme):
    return ([v for v in bme.verts if v.select and not v.hide],
            [e for e in bme.edges if e.select and not e.hide],
            [f for f in bme.faces if f.select and not f.hide])


# ----------------------------------------------------------------------------- connectivity

def linked_verts(seeds, *, delimit_seam=False):
    '''Vertices connected (through visible edges) to the seed elements.'''
    work = deque()
    for s in map(_unwrap, seeds):
        if not _visible(s):
            continue
        work.extend([s] if isinstance(s, BMVert) else [v for v in s.verts if not v.hide])
    seen = set(work)
    while work:
        v = work.popleft()
        for e in v.link_edges:
            if e.hide or (delimit_seam and e.seam):
                continue
            o = e.other_vert(v)
            if o not in seen and not o.hide:
                seen.add(o)
                work.append(o)
    return seen


def select_linked(seeds, *, select=True, delimit_seam=False):
    verts = linked_verts(seeds, delimit_seam=delimit_seam)
    if not select:
        # deselecting an edge/face also deselects its vertices, including neighbours across a
        # seam or a hidden edge: remember those and restore them afterwards
        keep = {o for v in verts for e in v.link_edges for o in e.verts if o not in verts and o.select}
        for v in verts:
            for f in v.link_faces: f.select = False
            for e in v.link_edges: e.select = False
            v.select = False
        for o in keep:
            o.select = True
        return verts
    for v in verts:
        v.select = True
        for e in v.link_edges:
            if not e.hide and all(x.select for x in e.verts):
                e.select = True
        for f in v.link_faces:
            if not f.hide and all(x.select for x in f.verts):
                f.select = True
    return verts


def islands(bme):
    '''Connected components of visible geometry, as lists of vertices (stable order).'''
    seen, out = set(), []
    for v in bme.verts:
        if v.hide or v in seen:
            continue
        comp = linked_verts([v])
        seen |= comp
        out.append(sorted(comp, key=lambda x: x.index))
    return out


# ----------------------------------------------------------------------------- loops and rings

def _is_boundary(e):
    return len(e.link_faces) == 1


def _next_in_loop(e, v):
    '''Next edge of the loop through vertex v after edge e (Blender rules), or None.'''
    if _is_boundary(e):
        # boundary loop: the other boundary edge at v (only when unambiguous)
        cands = [x for x in v.link_edges if x is not e and _is_boundary(x) and not x.hide]
        return cands[0] if len(cands) == 1 else None
    if len(e.link_faces) != 2:
        return None                     # wire or non-manifold
    if len(v.link_edges) != 4 or len(v.link_faces) != 4:
        return None                     # pole or boundary vertex: the loop ends here
    faces = set(e.link_faces)
    for x in v.link_edges:
        if x is not e and not (set(x.link_faces) & faces) and not x.hide:
            return x
    return None


def edge_loop(edge):
    '''(edges, closed): the edge loop through `edge`, ordered.'''
    edge = _unwrap(edge)
    if not _visible(edge):
        return [], False
    v_a, v_b = edge.verts
    fwd, e, v = [], edge, v_b
    while True:
        n = _next_in_loop(e, v)
        if n is None:
            break
        if n is edge:
            return [edge] + fwd, True
        if n in fwd:
            break                       # a branch closed on itself (P shape): stop
        fwd.append(n)
        v, e = n.other_vert(v), n
    back, e, v = [], edge, v_a
    while True:
        n = _next_in_loop(e, v)
        if n is None or n is edge or n in back or n in fwd:
            break
        back.append(n)
        v, e = n.other_vert(v), n
    return list(reversed(back)) + [edge] + fwd, False


def _opposite_in_quad(f, e):
    vs = set(e.verts)
    for x in f.edges:
        if not (set(x.verts) & vs):
            return x
    return None


def edge_ring(edge):
    '''(edges, closed): edges opposite each other across quads, ordered.'''
    edge = _unwrap(edge)
    if not _visible(edge):
        return [], False
    def walk(start_face):
        out, e, f = [], edge, start_face
        while f is not None and len(f.verts) == 4 and not f.hide:
            n = _opposite_in_quad(f, e)
            if n is None or n.hide:
                break
            if n is edge:
                return out, True
            if n in out:
                break
            out.append(n)
            nf = [x for x in n.link_faces if x is not f]
            f = nf[0] if len(n.link_faces) == 2 else None
            e = n
        return out, False
    faces = list(edge.link_faces)
    if not faces:
        return [edge], False
    fwd, closed = walk(faces[0])
    if closed:
        return [edge] + fwd, True
    back = []
    if len(faces) == 2:
        back, _ = walk(faces[1])
    return list(reversed(back)) + [edge] + fwd, False


def boundary_loop(edge):
    '''Boundary loop through a boundary edge: (edges, closed), or ([], False) otherwise.'''
    edge = _unwrap(edge)
    if not _visible(edge) or not _is_boundary(edge):
        return [], False
    return edge_loop(edge)


# ----------------------------------------------------------------------------- shortest path

def shortest_path_to_selected(start, *, allowed=None):
    '''
    Shortest path (edge length) from `start` to the nearest already-selected element of the
    same kind. Returns the ordered elements start..selected, or [] when none is reachable.
    '''
    start = _unwrap(start)
    if not _visible(start):
        return []
    return _dijkstra(start, lambda x: x is not start and x.select, allowed)


def shortest_path(start, end, *, allowed=None):
    '''
    Shortest path by edge length between two vertices, two edges or two faces of the same
    kind. Returns the ordered list of elements (start..end), or [] if they are not connected
    through visible (and `allowed`, if given) elements.
    '''
    start, end = _unwrap(start), _unwrap(end)
    if type(start) is not type(end) or not (_visible(start) and _visible(end)):
        return []
    return _dijkstra(start, lambda x: x is end, allowed)


def _dijkstra(start, is_goal, allowed):
    ok = (lambda x: _visible(x) and (allowed is None or x in allowed))

    if isinstance(start, BMVert):
        def nbrs(v):
            for e in v.link_edges:
                if ok(e):
                    o = e.other_vert(v)
                    if ok(o):
                        yield o, e.calc_length()
    elif isinstance(start, BMEdge):
        def center(e): return (e.verts[0].co + e.verts[1].co) * 0.5
        def nbrs(e):
            c = center(e)
            for v in e.verts:
                for x in v.link_edges:
                    if x is not e and ok(x):
                        yield x, (center(x) - c).length
    else:
        def nbrs(f):
            c = f.calc_center_median()
            for x in f.edges:
                for g in x.link_faces:
                    if g is not f and ok(g):
                        yield g, (g.calc_center_median() - c).length

    dist, prev, counter = {start: 0.0}, {}, 0
    heap = [(0.0, 0, start)]
    end = None
    while heap:
        d, _, x = heapq.heappop(heap)
        if d > dist.get(x, float('inf')):
            continue
        if is_goal(x):
            end = x
            break
        for y, w in nbrs(x):
            nd = d + w
            if nd < dist.get(y, float('inf')):
                dist[y], prev[y] = nd, x
                counter += 1
                heapq.heappush(heap, (nd, counter, y))
    if end is None:
        return []
    path = [end]
    while path[-1] is not start:
        path.append(prev[path[-1]])
    return list(reversed(path))


# ----------------------------------------------------------------------------- region selection

def _point_in_polygon(p, poly):
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / ((y1 - y0) or 1e-30) + x0:
            inside = not inside
    return inside


def region_select(bme, *, to_screen, mode='SET', domain='VERT', box=None, lasso=None, circle=None, is_visible=None):
    '''
    Select vertices / edges / faces whose screen position is inside a box ((x0, y0, x1, y1)),
    a lasso (list of 2D points) or a circle ((center, radius); paint selection calls this per
    stroke sample with mode ADD). Edges use their midpoint, faces their center.
    is_visible(world point) -> bool filters occluded elements.
    mode: SET (replace), ADD, SUB (remove), XOR (toggle), AND (intersect).
    Returns the set of elements that were inside the region.
    '''
    if box is not None:
        x0, y0, x1, y1 = box
        x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        inside = lambda s: x0 <= s.x <= x1 and y0 <= s.y <= y1
    elif lasso is not None:
        poly = [tuple(p) for p in lasso]
        inside = lambda s: _point_in_polygon((s.x, s.y), poly)
    elif circle is not None:
        c, r = Vector(circle[0]), circle[1]
        inside = lambda s: (Vector((s.x, s.y)) - c).length <= r
    else:
        raise ValueError('region_select needs box, lasso or circle')

    if domain == 'VERT':
        items = [(v, v.co) for v in bme.verts if not v.hide]
    elif domain == 'EDGE':
        items = [(e, (e.verts[0].co + e.verts[1].co) * 0.5) for e in bme.edges if not e.hide]
    else:
        items = [(f, f.calc_center_median()) for f in bme.faces if not f.hide]
    hit = set()
    for elem, co in items:
        s = to_screen(co)
        if s is None or not inside(s):
            continue
        if is_visible is not None and not is_visible(co):
            continue
        hit.add(elem)

    if mode == 'ADD':
        # only adds: everything selected before stays selected, in every domain
        if domain == 'VERT':
            for v in hit: v.select = True
            for e in {e for v in hit for e in v.link_edges}:
                if not e.hide and all(x.select for x in e.verts): e.select = True
            for f in {f for v in hit for f in v.link_faces}:
                if not f.hide and all(x.select for x in f.verts): f.select = True
        else:
            flush_from(hit)
        return hit
    if mode == 'SET':
        new_sel = hit
    elif mode == 'SUB':
        new_sel = {x for x, _ in items if x.select} - hit
    elif mode == 'XOR':
        new_sel = {x for x, _ in items if x.select} ^ hit
    elif mode == 'AND':
        new_sel = {x for x, _ in items if x.select} & hit
    else:
        raise ValueError(f'unknown mode {mode!r}')
    _apply_domain_selection(bme, domain, new_sel)
    return hit


def _apply_domain_selection(bme, domain, new_sel):
    '''Set the selection from a set of elements of one domain, with Blender-style flushing.'''
    if domain == 'VERT':
        set_vertex_selection(bme, new_sel)
    else:
        deselect_all(bme)
        flush_from(new_sel)


# ----------------------------------------------------------------------------- validation

def validate(bme):
    '''Problems with the selection state (empty list = consistent).'''
    p = []
    hidden_sel = sum(1 for seq in (bme.verts, bme.edges, bme.faces) for e in seq if e.hide and e.select)
    if hidden_sel:
        p.append(f'{hidden_sel} hidden element(s) are selected')
    bad_e = sum(1 for e in bme.edges if e.select and not all(v.select for v in e.verts))
    if bad_e:
        p.append(f'{bad_e} selected edge(s) have an unselected vertex')
    bad_f = sum(1 for f in bme.faces if f.select and not all(v.select for v in f.verts))
    if bad_f:
        p.append(f'{bad_f} selected face(s) have an unselected vertex')
    return p
