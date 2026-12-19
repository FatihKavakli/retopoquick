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
Strokes: edge strips, loops and fills from strokes on the source (headless-testable).

World space throughout (like strip_ops): spacing is a world distance along the stroke, so it
does not depend on how far away or from which angle the stroke was drawn. Positions are written
in target space through `to_local`; the source is reached through `project(p)` / `normal(p)`.

Stroke processing:  stabilize -> resample -> corners (split angle) -> curve per corner-free piece
                    -> distribution (corners are always vertices, even spacing in between)
Span count:         FIXED (a count), BRUSH (brush width), AVERAGE (average length of the
                    selected edges, brush as fallback), LENGTH (fixed world distance)
Geometry:           edge strip / closed loop (optionally circularised), Equals strip (extrude a
                    selected edge strip to the stroke, interpolated loops with smoothing and
                    spacing), T strip (extrude perpendicular from a selected vertex, Flat or Adapt
                    extrapolation), loop extrusion (Equals loop)
Safety:             stroke points over existing vertices reuse them (no overlapping vertices when
                    a stroke crosses a hole); side vertices merge with nearby boundary vertices
                    only when that cannot collapse a face; every operation is atomic.
'''

import math

from mathutils import Vector

from . import mesh_ops
from .build_ops import resample, corner_indices, fit_curve, Path, polyline_length, StripError

COUNT_METHODS = ('FIXED', 'BRUSH', 'AVERAGE', 'LENGTH')
EXTRAPOLATION = ('FLAT', 'ADAPT')


class StrokeError(StripError):
    pass


# ----------------------------------------------------------------------------- stroke processing

def stabilize(points, window):
    '''
    Moving average over `window` (world distance) that keeps the end points and pulls jitter out
    of the stroke (lazy-mouse style stabilisation). window <= 0: unchanged.
    '''
    pts = [Vector(p) for p in points]
    if window <= 0 or len(pts) < 3: return pts
    pts = resample(pts, window / 6)
    out = [pts[0]]
    k = 3
    for i in range(1, len(pts) - 1):
        lo, hi = max(0, i - k), min(len(pts), i + k + 1)
        out.append(sum(pts[lo:hi], Vector((0, 0, 0))) / (hi - lo))
    out.append(pts[-1])
    return out


def is_closed(points, tolerance):
    '''The stroke ends where it starts (and goes somewhere in between).'''
    if len(points) < 4: return False
    a, b = Vector(points[0]), Vector(points[-1])
    return (a - b).length <= tolerance and max((Vector(p) - a).length for p in points) > 2 * tolerance


def closes(points, *, min_tol, rel=0.15):
    '''
    Is a hand-drawn stroke meant to be closed? Its ends must be near each other relative to its own
    size (gap <= max(min_tol, rel x length)), and it must go away from its start (extent > 2 x gap,
    > 2 x min_tol). An imperfect circle, oval or rounded shape closes; a C or an arc does not.
    '''
    if len(points) < 4: return False
    ps = [Vector(p) for p in points]
    gap = (ps[0] - ps[-1]).length
    length = sum((b - a).length for a, b in zip(ps, ps[1:]))
    extent = max((p - ps[0]).length for p in ps)
    return gap <= max(min_tol, rel * length) and extent > 2 * gap and extent > 2 * min_tol


def close_seam(points, blend=0.08):
    """
    A hand-drawn closed stroke made into a smooth loop at its seam (only there): an overshoot past
    the start is cut at the point nearest the start, then the last and first `blend` fraction of the
    length are replaced by a cubic bridge tangent to the stroke on both sides (no kink, no
    doubling back, no sudden spacing change). Returns the loop points without repeating the first.
    """
    pts = [Vector(p) for p in points]
    if len(pts) < 8: return pts
    n = len(pts)
    j0 = int(n * 0.6)
    j = min(range(j0, n), key=lambda k: (pts[k] - pts[0]).length)
    if (pts[j] - pts[0]).length < (pts[-1] - pts[0]).length: pts = pts[:j + 1]      # overshoot: cut it
    # already smooth where it closes (gap like the stroke's own spacing, no kink): left as it is
    segs = sorted((b - a).length for a, b in zip(pts, pts[1:]))
    turns = sorted((pts[k] - pts[k - 1]).angle(pts[k + 1] - pts[k], 0.0) for k in range(1, len(pts) - 1))
    seg_med, turn_med = segs[len(segs) // 2], turns[len(turns) // 2]
    chord = pts[0] - pts[-1]
    if chord.length <= 2 * seg_med + 1e-12:
        if chord.length < 1e-12: return pts[:-1]
        a_in = (pts[-1] - pts[-2]).angle(chord, 0.0)
        a_out = chord.angle(pts[1] - pts[0], 0.0)
        if max(a_in, a_out) <= 2 * turn_med + 0.05: return pts
    L = polyline_length(pts)
    w = L * blend
    def cut(seq):
        acc, k = 0.0, 0
        while k < len(seq) - 2 and acc < w:
            acc += (seq[k + 1] - seq[k]).length; k += 1
        return k
    h = cut(pts)                         # first kept index at the head
    t = len(pts) - 1 - cut(pts[::-1])    # last kept index at the tail
    if t - h < 4: return pts
    a, b = pts[t], pts[h]
    ta = (pts[t] - pts[max(t - 3, h)]).normalized()
    tb = (pts[min(h + 3, t)] - pts[h]).normalized()
    d = (b - a).length / 3
    c1, c2 = a + ta * d, b - tb * d
    m = max(2, int(round((cut(pts) + cut(pts[::-1])) or 4)))
    bridge = []
    for i in range(1, m):
        u = i / m
        bridge.append(a * (1 - u) ** 3 + c1 * 3 * u * (1 - u) ** 2 + c2 * 3 * u * u * (1 - u) + b * u ** 3)
    return pts[h:t + 1] + bridge


def rail_span(rail, points):
    '''
    The part of an ordered rail (vertex positions) a stroke drawn along it covers: the stroke points
    projected onto the rail polyline give a parameter range (in edge units), rounded to vertex indices.
    Returns (i0, i1) with i1 > i0, so a short stroke continues only the edges it actually runs along.
    '''
    rail = [Vector(p) for p in rail]
    n = len(rail) - 1
    if n < 1: return 0, max(0, n)
    def param(p):
        best = None
        for k in range(n):
            a, b = rail[k], rail[k + 1]
            ab = b - a
            t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
            d = (a + ab * t - p).length
            if best is None or d < best[0]: best = (d, k + t)
        return best[1]
    ts = [param(Vector(p)) for p in points]
    i0, i1 = int(round(min(ts))), int(round(max(ts)))
    if i1 <= i0:
        i0, i1 = (i0 - 1, i0) if i0 >= n else (i0, i0 + 1)
    return max(0, i0), min(n, i1)


def span_count(length, method, *, count=1, brush_width=None, average_edge=None, spacing=None):
    '''Number of spans for a stroke of world `length` with the given count method.'''
    if method not in COUNT_METHODS: raise ValueError(f'unknown count method {method!r}')
    if method == 'FIXED':
        return max(1, int(count))
    if method == 'AVERAGE':
        step = average_edge if average_edge else brush_width
    elif method == 'LENGTH':
        step = spacing
    else:
        step = brush_width
    if not step or step <= 0: raise StrokeError(f'{method}: no spacing to use')
    return max(1, int(round(length / step)))


def distribute(points, count, *, closed=False, split_angle=60.0, smooth=0.0):
    '''
    `count` spans along the stroke (count+1 points; a closed stroke gives `count` points).
    Sharp corners (turning more than split_angle) are always vertices; each corner-free piece
    is a fitted curve (smooth: allowed fit error as a fraction of the piece length) and gets
    spans in proportion to its length with even arc-length spacing.
    '''
    pts = [Vector(p) for p in points]
    if closed:
        pts = close_seam(pts)                     # smooth, local seam (no kink / overshoot where it closes)
        if (pts[0] - pts[-1]).length > 1e-9: pts.append(pts[0].copy())
    L = polyline_length(pts)
    if L < 1e-12: raise StrokeError('stroke too short')
    pts = resample(pts, L / max(200, count * 8))
    corners = corner_indices(pts, split_angle, window=L / max(count, 1) * 0.5) if split_angle < 180 else []
    bounds = [0] + corners + [len(pts) - 1]
    pieces = [pts[a:b + 1] for a, b in zip(bounds, bounds[1:]) if b > a]
    paths = [Path(fit_curve(pc, max(polyline_length(pc) * smooth, 1e-9) if smooth > 0 else polyline_length(pc) * 1e-4)) for pc in pieces]
    lens = [p.length for p in paths]
    total = sum(lens)
    n_pieces = len(paths)
    if count < n_pieces:
        count = n_pieces                          # every corner needs to be a vertex
    alloc = [max(1, int(round(count * l / total))) for l in lens]
    diff = count - sum(alloc)
    order = sorted(range(n_pieces), key=lambda i: -lens[i] / alloc[i])
    i = 0
    while diff != 0:
        j = order[i % n_pieces]
        if diff > 0: alloc[j] += 1; diff -= 1
        elif alloc[j] > 1: alloc[j] -= 1; diff += 1
        i += 1
        if i > 100000: break
    out = []
    for pi, (path, n) in enumerate(zip(paths, alloc)):
        for k in range(n + 1):
            if pi > 0 and k == 0: continue
            out.append(path.at(path.length * k / n)[0])
    if closed: out = out[:-1]
    return out


def circularize(points, amount=1.0):
    '''
    Blend a closed loop towards a circle in its best-fit plane (same center, mean radius, the
    points keep their angular order and even angles). amount 0: unchanged, 1: a circle.
    '''
    pts = [Vector(p) for p in points]
    n = len(pts)
    if n < 3 or amount <= 0: return pts
    c = sum(pts, Vector((0, 0, 0))) / n
    nrm = Vector((0, 0, 0))
    for a, b in zip(pts, pts[1:] + pts[:1]):            # Newell's method
        nrm += (a - c).cross(b - c)
    if nrm.length < 1e-12: return pts
    nrm.normalize()
    u = (pts[0] - c); u -= nrm * u.dot(nrm)
    if u.length < 1e-12: return pts
    u.normalize()
    v = nrm.cross(u)
    r = sum(((p - c) - nrm * (p - c).dot(nrm)).length for p in pts) / n
    a0 = math.atan2((pts[0] - c).dot(v), (pts[0] - c).dot(u))
    out = []
    for i, p in enumerate(pts):
        a = a0 + 2 * math.pi * i / n
        q = c + (u * math.cos(a) + v * math.sin(a)) * r
        out.append(p.lerp(q, amount))
    return out


# ----------------------------------------------------------------------------- geometry helpers

class _VertIndex:
    '''KD-tree of the target's visible vertices in world space (built once per operation).'''
    def __init__(self, bme, to_world):
        from mathutils.kdtree import KDTree
        self.verts = [v for v in bme.verts if not v.hide]
        self.tree = KDTree(len(self.verts))
        for i, v in enumerate(self.verts): self.tree.insert(to_world(v.co), i)
        self.tree.balance()

    def near(self, p, tol, exclude=()):
        hits = sorted(self.tree.find_range(p, tol), key=lambda h: h[2]) if tol > 0 else []
        for co, i, d in hits:
            v = self.verts[i]
            if v.is_valid and v not in exclude: return v
        return None


def _place(bme, pts, *, project, to_world, to_local, snap_tol, ends=(None, None), reuse_existing=True):
    '''
    Vertices for stroke points: projected new verts, the given end verts, or (no overlapping
    vertices) an existing vertex already at that place. A vertex is never used twice.
    '''
    verts, used = [], set()
    index = _VertIndex(bme, to_world) if reuse_existing and snap_tol > 0 else None
    for i, p in enumerate(pts):
        given = ends[0] if i == 0 else (ends[1] if i == len(pts) - 1 else None)
        if given is not None:
            v = given
        else:
            q = project(p)
            q = Vector(q) if q is not None else Vector(p)
            v = index.near(q, snap_tol, exclude=used) if index is not None else None
            if v is None: v = mesh_ops.create_vert(bme, to_local(q))
        if v in used: raise StrokeError('the stroke reuses a vertex twice')
        used.add(v)
        verts.append(v)
    return verts


def _face(bme, verts):
    return mesh_ops.create_face(bme, verts, covering_face='error')


def _orient(faces, normal, to_world):
    '''
    New faces are consistent with each other (built row by row); flip them together so they
    match the existing faces they share edges with (HOTFIX 13A: no flipped seams), or, when
    they touch none, face away from the source (majority).
    '''
    faces = [f for f in faces if f.is_valid]
    if not faces: return
    new = set(faces)
    votes = []
    for f in faces:
        for e in f.edges:
            if len(e.link_loops) != 2: continue
            l0, l1 = e.link_loops
            if (l0.face in new) == (l1.face in new): continue
            votes.append(l0.vert is l1.vert)
    if votes:
        flip = sum(votes) > len(votes) / 2
    else:
        score = 0
        for f in faces:
            ws = [to_world(v.co) for v in f.verts]
            c = sum(ws, Vector((0, 0, 0))) / len(ws)
            fn = (ws[1] - ws[0]).cross(ws[2] - ws[0])
            score += 1 if fn.dot(Vector(normal(c))) < 0 else -1
        flip = score > 0
    for f in faces:
        if flip: f.normal_flip()
        f.normal_update()


def average_edge_length(edges, to_world):
    edges = [mesh_ops.unwrap(e) for e in edges]
    if not edges: return None
    return sum((to_world(e.verts[0].co) - to_world(e.verts[1].co)).length for e in edges) / len(edges)


# ----------------------------------------------------------------------------- edge strip / loop

def edge_strip(bme, points, *, spans, project, normal, to_world, to_local, closed=False,
               split_angle=60.0, smooth=0.0, circle=0.0, start_vert=None, end_vert=None, snap_tol=0.0):
    '''
    An edge strip (or a closed loop) with `spans` even spans along the stroke. Its ends can be
    existing vertices (snapping); points over existing vertices reuse them (snap_tol, world).
    Returns {'verts', 'edges'}.
    '''
    pts = distribute(points, spans, closed=closed, split_angle=split_angle, smooth=smooth)
    if closed and circle > 0:
        pts = circularize(pts, circle)
    with mesh_ops.transaction(bme, 'Strokes edge strip'):
        verts = _place(bme, pts, project=project, to_world=to_world, to_local=to_local, snap_tol=snap_tol,
                       ends=(None, None) if closed else (start_vert, end_vert))
        pairs = list(zip(verts, verts[1:] + (verts[:1] if closed else [])))
        edges = [mesh_ops.create_edge(bme, a, b) for a, b in pairs]
        return {'verts': verts, 'edges': edges}


# ----------------------------------------------------------------------------- extrusions

def _blend_ts(loops, spacing):
    '''Parameters of the interpolated loops: even (spacing 0) or closer near both ends.'''
    out = []
    for j in range(loops + 1):
        u = j / loops
        s = u * u * (3 - 2 * u)                 # smoothstep: denser near the ends
        out.append(u * (1 - spacing) + s * spacing)
    return out


def _smooth_rows(rows, smoothing, fixed_rows):
    '''Laplacian smoothing of interior row points along each row (keeps the end columns).'''
    if smoothing <= 0: return rows
    for _ in range(int(math.ceil(smoothing * 4))):
        new = []
        for r, row in enumerate(rows):
            if r in fixed_rows:
                new.append(row); continue
            nr = [row[0]]
            for i in range(1, len(row) - 1):
                nr.append(row[i].lerp((row[i - 1] + row[i + 1]) / 2, min(1.0, smoothing)))
            nr.append(row[-1])
            new.append(nr)
        rows = new
    return rows


def equals_rows(rail_world, points, *, loops, smoothing=0.0, spacing=0.0, split_angle=60.0):
    '''
    World rows of an Equals strip (row 0 = the rail): the stroke is divided like the rail (by its
    relative edge lengths, so the quads line up), `loops` rows in between.
    Returns (rows, reversed): reversed = the stroke was drawn against the rail's direction.
    '''
    rw = [Vector(p) for p in rail_world]
    n = len(rw) - 1
    pts = [Vector(p) for p in points]
    rev = (pts[0] - rw[0]).length + (pts[-1] - rw[-1]).length > (pts[-1] - rw[0]).length + (pts[0] - rw[-1]).length
    if rev: pts.reverse()
    seg = [(b - a).length for a, b in zip(rw, rw[1:])]
    tot = sum(seg)
    fr = [0.0]
    for s in seg: fr.append(fr[-1] + s / tot)
    dense = distribute(pts, max(n * 8, 64), split_angle=split_angle)
    path = Path(fit_curve(dense, polyline_length(dense) * 1e-4))
    target = [path.at(path.length * f)[0] for f in fr]
    ts = _blend_ts(loops, spacing)
    rows = [[a.lerp(b, t) for a, b in zip(rw, target)] for t in ts]
    rows = _smooth_rows(rows, smoothing, fixed_rows={0, loops})
    return rows, rev


def t_rows(rail_world, start_index, points, *, spans, normal, extrapolation='FLAT', split_angle=60.0):
    '''World rows of a T strip (row 0 = the rail). See extrude_t.'''
    if extrapolation not in EXTRAPOLATION: raise ValueError(f'unknown extrapolation {extrapolation!r}')
    rw = [Vector(p) for p in rail_world]
    anchor = rw[start_index]
    pts = distribute([anchor] + [Vector(p) for p in points], spans, split_angle=split_angle)
    offsets = [p - anchor for p in pts]
    dists = [0.0]
    for a, b in zip(pts, pts[1:]): dists.append(dists[-1] + (b - a).length)
    out_dir = offsets[-1].normalized() if offsets[-1].length > 1e-12 else Vector((0, 0, 1))
    perps = []
    for i, p in enumerate(rw):
        t = rw[min(i + 1, len(rw) - 1)] - rw[max(i - 1, 0)]
        side = Vector(normal(p)).cross(t)
        if side.length < 1e-12: side = out_dir.copy()
        side.normalize()
        if side.dot(out_dir) < 0: side = -side
        perps.append(side)
    if len(perps) >= 3:
        # the end vertices only have one neighbour: continue the rail's curvature instead
        q = perps[2].rotation_difference(perps[1])
        perps[0] = (q @ perps[1]).normalized()
        q = perps[-3].rotation_difference(perps[-2])
        perps[-1] = (q @ perps[-2]).normalized()
    rows = [rw]
    for k in range(1, len(pts)):
        if extrapolation == 'FLAT':
            rows.append([p + offsets[k] for p in rw])
        else:
            rows.append([p + perps[i] * dists[k] for i, p in enumerate(rw)])
    return rows


def _is_boundary_vert(v):
    return any(len(e.link_faces) <= 1 for e in v.link_edges)


def side_connections(bme, rail, rows, *, to_world, tol, index=None):
    '''
    Existing vertices the two sides of a new strip connect to (HOTFIX 13A, Strokes neighbours).
    rows: world rows (row 0 = `rail`). For each side column (the rail's first / last vertex,
    i.e. left / right of the selected edges as seen along the stroke) the column points of rows
    1.. are matched, in order, to existing boundary vertices within `tol` (world):
      - the first match is edge-connected to the rail's end vertex (continues the topology that
        is already there),
      - or the matches form a chain of boundary vertices joined by boundary edges along the
        WHOLE column (at least two rows: a neighbouring boundary running alongside, e.g.
        another island);
    each following match must be joined to the previous one by a boundary edge (the column
    follows the existing boundary, never jumps). A lone vertex that merely happens to be near
    is not connected. Returns {(row, column): vert} with column 0 or -1.
    Several possible chains for a side (e.g. the continuation of the existing faces and another
    boundary nearby) are ranked predictably: connected to the rail first, then the longer
    chain, then the smaller mean distance.
    '''
    rail = [mesh_ops.unwrap(v) for v in rail]
    railset = set(rail)
    index = index or _VertIndex(bme, to_world)
    out = {}
    taken = set()
    def candidates(p, exclude, prev):
        for co, i, d in sorted(index.tree.find_range(Vector(p), tol), key=lambda h: h[2]):
            v = index.verts[i]
            if not v.is_valid or v in railset or v in taken or v in exclude or v.hide: continue
            if not _is_boundary_vert(v): continue
            if prev is not None:
                e = mesh_ops.edge_between(prev, v)
                if e is None or len(e.link_faces) > 1: continue
            yield v, d
    for c in (0, -1):
        anchor = rail[c]
        best = None
        for first, d0 in candidates(rows[1][c], (), None):
            chain, dists = [first], [d0]
            for j in range(2, len(rows)):
                nxt = next(candidates(rows[j][c], chain, chain[-1]), None)
                if nxt is None: break
                chain.append(nxt[0]); dists.append(nxt[1])
            e0 = mesh_ops.edge_between(anchor, first)
            adjacent = e0 is not None and len(e0.link_faces) <= 1
            if not (adjacent or (len(chain) >= 2 and len(chain) == len(rows) - 1)): continue
            key = (0 if adjacent else 1, -len(chain), sum(dists) / len(dists))
            if best is None or key < best[0]: best = (key, chain)
        if best is None: continue
        for j, v in enumerate(best[1], start=1):
            out[(j, c)] = v
            taken.add(v)
    return out


def column_rows_hint(rail, end_points, *, to_world, tol, max_steps=64):
    '''
    Loops for an Equals strip so its sides match the neighbouring columns (vertex count
    matching): from each rail end, walk along the existing boundary away from the rail; when
    the walk reaches the stroke's end point for that side (within `tol`) after k edges, the
    side wants k rows. Returns k when the sides agree (or only one side has a column), else None.
    end_points: world points where the strip's last row meets each side (first, last).
    '''
    rail = [mesh_ops.unwrap(v) for v in rail]
    railset = set(rail)
    hints = []
    for c, target in zip((0, -1), end_points):
        anchor = rail[c]
        prev, cur = None, anchor
        best = None
        for step in range(1, max_steps + 1):
            nxt = [e.other_vert(cur) for e in cur.link_edges
                   if len(e.link_faces) == 1 and e.other_vert(cur) is not prev and e.other_vert(cur) not in railset]
            if len(nxt) != 1: break
            prev, cur = cur, nxt[0]
            d = (Vector(to_world(cur.co)) - Vector(target)).length
            if d <= tol and (best is None or d < best[0]): best = (d, step)
        if best: hints.append(best[1])
    if not hints: return None
    return hints[0] if len(set(hints)) == 1 else None


def _row_ends(conn, j, given=(None, None)):
    return (given[0] or conn.get((j, 0)), given[1] or conn.get((j, -1)))


def extrude_equals(bme, rail, points, *, loops=1, project, normal, to_world, to_local,
                   smoothing=0.0, spacing=0.0, split_angle=60.0, snap_tol=0.0, end_verts=(None, None),
                   connect_tol=0.0):
    '''
    Equals strip: the selected edge strip `rail` (ordered verts) is extruded to the stroke, which
    is divided into as many spans as the rail (by the rail's relative edge lengths, so the
    quads line up), with `loops` rows of quads in between. end_verts: existing verts the stroke
    ends snapped to. connect_tol > 0: the strip's sides connect to neighbouring boundary
    vertices (side_connections). Returns {'faces', 'rows', 'connections'}.
    '''
    rail = [mesh_ops.unwrap(v) for v in rail]
    n = len(rail) - 1
    if n < 1: raise StrokeError('Equals strip: select an edge strip to extrude')
    rw = [Vector(to_world(v.co)) for v in rail]
    rows, rev = equals_rows(rw, points, loops=loops, smoothing=smoothing, spacing=spacing, split_angle=split_angle)
    if rev: end_verts = (end_verts[1], end_verts[0])
    conn = side_connections(bme, rail, rows, to_world=to_world, tol=connect_tol) if connect_tol > 0 else {}
    with mesh_ops.transaction(bme, 'Strokes equals strip'):
        vrows = [rail]
        for j in range(1, loops + 1):
            ends = _row_ends(conn, j, end_verts if j == loops else (None, None))
            # every new row reuses existing vertices at its points (a fill across a hole must not
            # put vertices on top of the hole's own vertices)
            vrows.append(_place(bme, rows[j], project=project, to_world=to_world, to_local=to_local,
                                snap_tol=snap_tol, ends=ends))
        faces = []
        for j in range(loops):
            for i in range(n):
                faces.append(_face(bme, [vrows[j][i], vrows[j][i + 1], vrows[j + 1][i + 1], vrows[j + 1][i]]))
        _orient(faces, normal, to_world)
        return {'faces': faces, 'rows': vrows, 'connections': conn}


def extrude_t(bme, rail, start_index, points, *, spans, project, normal, to_world, to_local,
              extrapolation='FLAT', split_angle=60.0, connect_tol=0.0):
    '''
    T strip: the stroke starts at rail[start_index] and goes away from the selected edge strip
    `rail`; the whole strip is extruded along it in `spans` rows.
    FLAT: every row is the rail moved by the stroke's offset (edges extruded in a straight line).
    ADAPT: every rail vertex moves along its own perpendicular by the stroke's distance, so the
    rows fan out and keep the rail's curvature.
    connect_tol > 0: the strip's sides connect to neighbouring boundary vertices.
    Returns {'faces', 'rows', 'connections'}.
    '''
    rail = [mesh_ops.unwrap(v) for v in rail]
    if len(rail) < 2: raise StrokeError('T strip: select an edge strip')
    rw = [Vector(to_world(v.co)) for v in rail]
    rows = t_rows(rw, start_index, points, spans=spans, normal=normal, extrapolation=extrapolation, split_angle=split_angle)
    conn = side_connections(bme, rail, rows, to_world=to_world, tol=connect_tol) if connect_tol > 0 else {}
    with mesh_ops.transaction(bme, 'Strokes T strip'):
        vrows = [rail] + [_place(bme, row, project=project, to_world=to_world, to_local=to_local, snap_tol=0.0,
                                 ends=_row_ends(conn, j)) for j, row in enumerate(rows[1:], start=1)]
        faces = []
        for j in range(len(vrows) - 1):
            for i in range(len(rail) - 1):
                faces.append(_face(bme, [vrows[j][i], vrows[j][i + 1], vrows[j + 1][i + 1], vrows[j + 1][i]]))
        _orient(faces, normal, to_world)
        return {'faces': faces, 'rows': vrows, 'connections': conn}


def bridge_rows(rail0_world, a0, rail1_world, a1, points, *, spans, split_angle=60.0):
    '''
    World rows of a U / I bridge (row 0 = rail0, last row = rail1) and the bridged column range.
    The stroke runs from rail0[a0] to rail1[a1]; rail1 runs the same way as rail0. Column c pairs
    rail0[a0 + c] with rail1[a1 + c] over the columns both rails have; each row follows the stroke
    and blends the two rails' shapes. Returns (rows, lo, hi) with columns c in lo..hi.
    '''
    r0 = [Vector(p) for p in rail0_world]
    r1 = [Vector(p) for p in rail1_world]
    lo = -min(a0, a1)
    hi = min(len(r0) - 1 - a0, len(r1) - 1 - a1)
    if hi - lo < 1: raise StrokeError('bridge: the strips share no edge to bridge')
    pts = distribute([r0[a0]] + [Vector(p) for p in points] + [r1[a1]], spans, split_angle=split_angle)
    pts[0], pts[-1] = r0[a0].copy(), r1[a1].copy()
    cols = range(lo, hi + 1)
    d0 = [r0[a0 + c] - r0[a0] for c in cols]
    d1 = [r1[a1 + c] - r1[a1] for c in cols]
    n = len(pts) - 1
    rows = []
    for k, q in enumerate(pts):
        t = k / n
        rows.append([q + a.lerp(b, t) for a, b in zip(d0, d1)])
    return rows, lo, hi


def extrude_bridge(bme, rail0, a0, rail1, a1, points, *, spans, project, normal, to_world, to_local,
                   split_angle=60.0, shift=0):
    '''
    U / I strip: the stroke joins rail0[a0] to rail1[a1] (two separate selected edge strips) and
    `spans` rows of quads bridge them. U: both anchors are strip ends; I: anywhere on the strips.
    rail1 is reversed when it runs against rail0. `shift` slides rail1's anchor along it (Alt Scroll),
    clamped so at least one column stays bridged. Returns {'faces', 'rows', 'anchor', 'shift'}, anchor:
    the column index in the rows that the stroke runs along, shift: the shift used.
    '''
    rail0 = [mesh_ops.unwrap(v) for v in rail0]
    rail1 = [mesh_ops.unwrap(v) for v in rail1]
    if len(rail0) < 2 or len(rail1) < 2: raise StrokeError('bridge: select two edge strips')
    if set(rail0) & set(rail1): raise StrokeError('bridge: the stroke must join two separate edge strips')
    r0 = [Vector(to_world(v.co)) for v in rail0]
    r1 = [Vector(to_world(v.co)) for v in rail1]
    if a0 in (0, len(r0) - 1) and a1 in (0, len(r1) - 1):
        same = (a0 == 0) == (a1 == 0)                     # U: both strips leave their anchors the same way
    else:
        same = (r0[-1] - r0[0]).dot(r1[-1] - r1[0]) >= 0
    if not same:
        rail1, r1, a1 = rail1[::-1], r1[::-1], len(rail1) - 1 - a1
    def bridged(b): return 0 <= b < len(r1) and min(len(r0) - 1 - a0, len(r1) - 1 - b) + min(a0, b) >= 1
    while shift and not bridged(a1 + shift): shift -= 1 if shift > 0 else -1
    if shift:
        # bend the stroke gradually towards the new anchor (a jump at its end would leave a kink)
        delta, n = r1[a1 + shift] - r1[a1], len(points) + 1
        points = [Vector(p) + delta * ((i + 1) / n) for i, p in enumerate(points)]
        a1 += shift
    rows, lo, hi = bridge_rows(r0, a0, r1, a1, points, spans=spans, split_angle=split_angle)
    with mesh_ops.transaction(bme, 'Strokes bridge'):
        vrows = [rail0[a0 + lo:a0 + hi + 1]]
        vrows += [_place(bme, row, project=project, to_world=to_world, to_local=to_local, snap_tol=0.0)
                  for row in rows[1:-1]]
        vrows.append(rail1[a1 + lo:a1 + hi + 1])
        faces = []
        for j in range(len(vrows) - 1):
            for i in range(hi - lo):
                faces.append(_face(bme, [vrows[j][i], vrows[j][i + 1], vrows[j + 1][i + 1], vrows[j + 1][i]]))
        _orient(faces, normal, to_world)
        return {'faces': faces, 'rows': vrows, 'anchor': -lo, 'shift': shift}


def extrude_loop(bme, loop, points, *, loops=1, project, normal, to_world, to_local, smoothing=0.0,
                 spacing=0.0, circle=0.0):
    '''
    Equals loop: the selected closed edge loop `loop` (ordered verts) is extruded to a closed
    stroke drawn inside or outside it, with `loops` rows; points correspond by arc length from
    the stroke point nearest to loop[0], in the same winding. Returns {'faces', 'rows'}.
    '''
    loop = [mesh_ops.unwrap(v) for v in loop]
    n = len(loop)
    if n < 3: raise StrokeError('loop extrusion: select a closed edge loop')
    lw = [Vector(to_world(v.co)) for v in loop]
    pts = [Vector(p) for p in points]
    if (pts[0] - pts[-1]).length > 1e-9: pts.append(pts[0].copy())
    c = sum(lw, Vector((0, 0, 0))) / n
    nrm = Vector((0, 0, 0))
    for a, b in zip(lw, lw[1:] + lw[:1]): nrm += (a - c).cross(b - c)
    def winding(ps):
        w = Vector((0, 0, 0))
        cc = sum(ps, Vector((0, 0, 0))) / len(ps)
        for a, b in zip(ps, ps[1:] + ps[:1]): w += (a - cc).cross(b - cc)
        return w.dot(nrm)
    if winding(pts[:-1]) < 0: pts.reverse()
    ring = distribute(pts, n * 8, closed=True, split_angle=180)
    start = min(range(len(ring)), key=lambda i: (ring[i] - lw[0]).length)
    ring = ring[start:] + ring[:start] + [ring[start]]
    path = Path(fit_curve(ring, polyline_length(ring) * 1e-4))
    seg = [(b - a).length for a, b in zip(lw, lw[1:] + lw[:1])]
    tot = sum(seg)
    fr = [0.0]
    for s in seg[:-1]: fr.append(fr[-1] + s / tot)
    target = [path.at(path.length * f)[0] for f in fr]
    if circle > 0: target = circularize(target, circle)
    ts = _blend_ts(loops, spacing)
    rows = [[a.lerp(b, t) for a, b in zip(lw, target)] for t in ts]
    with mesh_ops.transaction(bme, 'Strokes loop extrusion'):
        vrows = [loop] + [_place(bme, rows[j], project=project, to_world=to_world, to_local=to_local, snap_tol=0.0)
                          for j in range(1, loops + 1)]
        faces = []
        for j in range(loops):
            for i in range(n):
                i1 = (i + 1) % n
                faces.append(_face(bme, [vrows[j][i], vrows[j][i1], vrows[j + 1][i1], vrows[j + 1][i]]))
        _orient(faces, normal, to_world)
        return {'faces': faces, 'rows': vrows}


def merge_sides(bme, verts, tol, to_world):
    '''
    Safe side merging (hole filling): every vertex in `verts` that lies within `tol` (world) of
    another, unselected boundary vertex merges into it, unless both are in one face (merging
    would collapse it) or the target was already merged into. Returns the number of merges.
    '''
    merged = 0
    targets = set()
    for v in list(verts):
        if not v.is_valid: continue
        p = to_world(v.co)
        best = None
        for o in bme.verts:
            if o is v or o in verts or o in targets or o.hide: continue
            if not any(len(e.link_faces) <= 1 for e in o.link_edges): continue
            d = (to_world(o.co) - p).length
            if d <= tol and (best is None or d < best[0]): best = (d, o)
        if best is None: continue
        o = best[1]
        if set(v.link_faces) & set(o.link_faces): continue
        if mesh_ops.edge_between(v, o): continue
        co = o.co.copy()
        mesh_ops.merge_verts(bme, [o, v], co=co)
        targets.add(o)
        merged += 1
    return merged


# ----------------------------------------------------------------------------- quality
