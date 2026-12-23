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
Patch Solver (M15): one topology-solving core for Patches and AutoFill.

    selection -> boundaries (ordered, oriented, stable) -> corners -> classification ->
    candidate solutions (strategies) -> geometric ranking -> validation (in a BMesh copy)
    -> preview / commit

Nothing here modifies the real BMesh except commit(). Positions are world space; the caller
passes to_world / to_local (target transform, mirror clamp) and project (surface) callables.

Strategies (each candidate knows what it is):
    GRID        4-sided, opposite sides equal: transfinite (Coons) grid, all quads.
    ROWS        4-sided, one pair of opposite sides unequal: rows between the equal pair whose
                counts change by 2 with a 3-to-1 quad pattern (two poles), all quads; an odd
                difference adds one controlled triangle. Offset moves where the patterns sit.
    CORNER SHIFT  4 corners with both pairs unequal: a corner moved along the boundary so one
                pair matches (corner positioning), then GRID / ROWS.
    VIRTUAL CORNERS  fewer than 4 corners (round / eye / triangular holes): corners added on
                the longest spans or (no corners) chosen to balance the sides; Offset rotates
                where they start.
    SPLIT       concave / notched / L / C holes and holes with many corners: chords from
                concave corners (along an incident edge's direction, inside the hole) split the
                boundary into simpler holes, solved recursively; chord counts keep the parity.
    BRIDGE      two open boundaries: ROWS between them with Segments rows.
    LOFT        closed loops facing each other: Segments in-between loops, Twist = vertex
                correspondence; several loops in sequence; unequal counts by cyclic ROWS.
    STEP / L / C  one open boundary with 0 / 1 / 2 inner corners: face step(s) outwards, an L
                rectangle, a C fill.
    CORNER QUAD  one selected vertex between two boundary edges at an angle.
    REPLACE     selected faces (n-gon / region): its boundary is solved as a hole, the faces are
                removed only on commit.
'''

import math

from mathutils import Vector

from . import mesh_ops
from . import topology_check

KINDS = ('GRID', 'ROWS', 'BRIDGE', 'LOFT', 'STEP', 'L', 'C', 'CORNER', 'SPLIT')


class PatchError(mesh_ops.MeshOpError):
    pass


# ----------------------------------------------------------------------------- settings

class Settings:
    def __init__(self, *, split_angle=120.0, solution=0, offset=0, segments=0, twist=0, steps=1,
                 step_width=0.0, smooth=0, interpolation='COONS', corner_overrides=None, side_hint=None,
                 topology_corners=True, validate_top=6, max_aspect=12.0, min_angle=4.0, flow=0, rings=0):
        self.split_angle = float(split_angle)
        self.solution = int(solution)
        self.offset = int(offset)
        self.segments = int(segments)        # bridge / loft cuts, 0 = automatic
        self.twist = int(twist)
        self.steps = max(1, int(steps))
        self.step_width = float(step_width)  # 0 = average edge length
        self.smooth = max(0, int(smooth))
        self.interpolation = interpolation
        self.corner_overrides = dict(corner_overrides or {})   # BMVert -> bool
        self.side_hint = side_hint           # world point on the side to fill (wire edges)
        self.topology_corners = topology_corners
        self.validate_top = validate_top
        self.max_aspect = max_aspect
        self.min_angle = min_angle
        # Patch controls (0 = automatic; Regional Auto Retopo / AutoFill use the automatic solution)
        self.flow = int(flow)                # holes: the fill's corners shifted along the boundary by this many
                                             # vertices -> the grid's flow rotates on the surface
        self.rings = max(0, int(rings))      # holes: rings of quads along the boundary before the inside is
                                             # filled (density inside a hole whose boundary is fixed)


# ----------------------------------------------------------------------------- boundaries

class Boundary:
    '''
    An ordered boundary: verts (no repeat for closed), world positions, orientation such that
    the area to fill is on the left of the traversal about `normal` (existing faces on the
    right), interior angle per vertex, corner indices.
    '''
    def __init__(self, verts, closed, to_world):
        self.verts = list(verts)
        self.closed = closed
        self.pos = [Vector(to_world(v.co)) for v in self.verts]
        self.normal = Vector((0, 0, 1))
        self.angles = [180.0] * len(self.verts)
        self.corners = []

    def __len__(self): return len(self.verts)

    @property
    def edges_count(self): return len(self.verts) if self.closed else len(self.verts) - 1

    def avg_edge(self):
        m = len(self.pos)
        ls = [(self.pos[(i + 1) % m] - self.pos[i]).length for i in range(self.edges_count)]
        return sum(ls) / len(ls) if ls else 0.0


def _chains(edges):
    '''Connected chains of edges: list of (ordered verts, closed) or raise for branching.'''
    edges = set(edges)
    adj = {}
    for e in edges:
        for v in e.verts: adj.setdefault(v, []).append(e)
    if any(len(es) > 2 for es in adj.values()):
        raise PatchError('the selected edges branch (a vertex has more than two selected edges)')
    seen, out = set(), []
    for e0 in edges:
        if e0 in seen: continue
        # walk to one end
        comp = set()
        stack = [e0]
        while stack:
            e = stack.pop()
            if e in comp: continue
            comp.add(e)
            for v in e.verts:
                stack.extend(x for x in adj[v] if x not in comp)
        seen |= comp
        ends = [v for v in {v for e in comp for v in e.verts} if len(adj[v]) == 1]
        start = min(ends, key=lambda v: v.index) if ends else min((v for e in comp for v in e.verts), key=lambda v: v.index)
        order, prev_e, cur = [start], None, start
        while True:
            nxt = [e for e in adj[cur] if e is not prev_e and e in comp]
            if not nxt: break
            prev_e = nxt[0]
            cur = prev_e.other_vert(cur)
            if cur is start: break
            order.append(cur)
        out.append((order, not ends))
    return out


def _orient(b, to_world, side_hint=None):
    '''Traversal with the existing faces on the right; stable start for closed loops.'''
    vs = b.verts
    m = len(vs)
    votes = 0
    for i in range(b.edges_count):
        e = mesh_ops.edge_between(vs[i], vs[(i + 1) % m])
        if e is None or len(e.link_loops) != 1: continue
        votes += 1 if e.link_loops[0].vert is vs[i] else -1      # existing face runs i -> i+1: on the left
    if votes > 0:
        b.verts.reverse()
    # normal: average of the adjacent existing face normals (world), else Newell / side hint
    fs = {f for v in b.verts for f in v.link_faces}
    n = Vector((0, 0, 0))
    for f in fs:
        ws = [Vector(to_world(v.co)) for v in f.verts]
        c = sum(ws, Vector()) / len(ws)
        for a, bb in zip(ws, ws[1:] + ws[:1]): n += (a - c).cross(bb - c)
    b.pos = [Vector(to_world(v.co)) for v in b.verts]
    newell = Vector((0, 0, 0))
    pts = b.pos
    c = sum(pts, Vector()) / len(pts)
    for a, bb in zip(pts, pts[1:] + pts[:1]): newell += (a - c).cross(bb - c)
    if n.length < 1e-12:
        n = newell.copy()
        if not b.closed and side_hint is not None and len(pts) >= 2:
            d = pts[-1] - pts[0]
            side = Vector(side_hint) - c
            n = d.cross(side)              # fill (left of traversal) towards the hint
        if n.length < 1e-12: n = Vector((0, 0, 1))
    elif not fs and b.closed and newell.dot(n) < 0:
        b.verts.reverse(); b.pos.reverse()
    b.normal = n.normalized()
    if b.closed and not fs and newell.dot(b.normal) < 0:
        b.verts.reverse(); b.pos.reverse()
    if b.closed:
        # stable start: the lowest-index vertex (corners rotate it later)
        k = min(range(len(b.verts)), key=lambda i: b.verts[i].index)
        b.verts = b.verts[k:] + b.verts[:k]
        b.pos = b.pos[k:] + b.pos[:k]


def interior_angles(pos, closed, normal):
    '''Interior angle (degrees, fill side on the left about `normal`) at every point.'''
    m = len(pos)
    out = []
    for i in range(m):
        if not closed and (i == 0 or i == m - 1):
            out.append(180.0); continue
        e1 = pos[i] - pos[i - 1]
        e2 = pos[(i + 1) % m] - pos[i]
        if e1.length < 1e-12 or e2.length < 1e-12:
            out.append(180.0); continue
        turn = math.degrees(math.atan2(normal.dot(e1.cross(e2)), e1.dot(e2)))
        out.append(180.0 - turn)
    return out


def detect_corners(b, settings):
    '''
    Corners: an angle between the two boundary edges below the split angle (convex and concave
    both), open ends, existing topology (a boundary vertex whose number of existing faces
    differs from the boundary's usual one, with a noticeable bend: hole corners in a quad mesh
    have 3 faces, side verts 2), and user overrides.
    '''
    b.angles = interior_angles(b.pos, b.closed, b.normal)
    sa = settings.split_angle
    fc = [len(v.link_faces) for v in b.verts]
    typical = max(set(fc), key=fc.count) if fc else 0
    corners = []
    for i, v in enumerate(b.verts):
        between = min(b.angles[i], 360.0 - b.angles[i])           # unsigned angle between the edges
        c = between < sa
        if not c and settings.topology_corners and fc[i] and fc[i] != typical and between < min(170.0, sa + 40.0):
            c = True
        if not b.closed and (i == 0 or i == len(b.verts) - 1): c = True
        if v in settings.corner_overrides: c = settings.corner_overrides[v]
        if c: corners.append(i)
    b.corners = corners
    return corners


class PatchInput:
    '''Everything extracted from the selection (cached by the tool; settings that only affect
    the solutions do not rebuild it).'''
    def __init__(self):
        self.kind = None             # 'HOLES', 'LOFT', 'BRIDGE', 'OPEN', 'CORNER', 'REPLACE', 'NONE'
        self.boundaries = []
        self.replace_faces = []
        self.corner_vert = None
        self.message = ''


def extract(bme, *, edges=(), verts=(), faces=(), to_world, settings):
    '''Selection -> PatchInput (no solving).'''
    pin = PatchInput()
    faces = [f for f in faces if f.is_valid]
    if faces:
        fset = set(faces)
        bedges = [e for f in faces for e in f.edges if sum(1 for g in e.link_faces if g in fset) == 1]
        chains = _chains(set(bedges))
        if len(chains) != 1 or not chains[0][1]:
            pin.kind, pin.message = 'NONE', 'the selected faces do not have one closed outer boundary'
            return pin
        b = Boundary(chains[0][0], True, to_world)
        # orientation from the faces being replaced: they are on the LEFT of the fill traversal
        vs = b.verts
        votes = 0
        for i in range(len(vs)):
            e = mesh_ops.edge_between(vs[i], vs[(i + 1) % len(vs)])
            for l in e.link_loops:
                if l.face in fset: votes += 1 if l.vert is vs[i] else -1
        if votes < 0: b.verts.reverse()
        b.pos = [Vector(to_world(v.co)) for v in b.verts]
        n = Vector((0, 0, 0))
        for f in faces:
            ws = [Vector(to_world(v.co)) for v in f.verts]
            c = sum(ws, Vector()) / len(ws)
            for a, bb in zip(ws, ws[1:] + ws[:1]): n += (a - c).cross(bb - c)
        b.normal = n.normalized() if n.length > 1e-12 else Vector((0, 0, 1))
        k = min(range(len(b.verts)), key=lambda i: b.verts[i].index)
        b.verts = b.verts[k:] + b.verts[:k]; b.pos = b.pos[k:] + b.pos[:k]
        detect_corners(b, settings)
        pin.kind, pin.boundaries, pin.replace_faces = 'REPLACE', [b], faces
        return pin
    edges = [e for e in edges if e.is_valid and len(e.link_faces) <= 1]
    if not edges:
        vs = [v for v in verts if v.is_valid]
        if len(vs) == 1:
            v = vs[0]
            be = [e for e in v.link_edges if len(e.link_faces) == 1]
            if len(be) == 2:
                pin.kind, pin.corner_vert = 'CORNER', v
                b = Boundary([be[0].other_vert(v), v, be[1].other_vert(v)], False, to_world)
                _orient(b, to_world, settings.side_hint)
                b.angles = interior_angles(b.pos, False, b.normal)
                pin.boundaries = [b]
                return pin
        pin.kind, pin.message = 'NONE', 'select boundary edges (or a corner vertex, or faces to replace)'
        return pin
    try:
        chains = _chains(edges)
    except PatchError as e:
        pin.kind, pin.message = 'NONE', str(e)
        return pin
    bs = []
    for order, closed in chains:
        if len(order) < 2: continue
        b = Boundary(order, closed, to_world)
        _orient(b, to_world, settings.side_hint)
        detect_corners(b, settings)
        bs.append(b)
    pin.boundaries = bs
    closed = [b for b in bs if b.closed]
    opened = [b for b in bs if not b.closed]
    if closed and opened:
        pin.kind, pin.message = 'NONE', 'mixed selection: closed and open boundaries together are ambiguous'
    elif len(closed) >= 2 and _loftable(closed):
        pin.kind = 'LOFT'
    elif closed:
        pin.kind = 'HOLES'
    elif len(opened) == 2:
        pin.kind = 'BRIDGE'
    elif len(opened) == 1:
        pin.kind = 'OPEN'
    else:
        pin.kind, pin.message = 'NONE', f'{len(opened)} separate open boundaries are ambiguous (select one or two)'
    return pin


def _center(b): return sum(b.pos, Vector()) / len(b.pos)


def _loop_normal(b):
    c = _center(b)
    n = Vector((0, 0, 0))
    for a, bb in zip(b.pos, b.pos[1:] + b.pos[:1]): n += (a - c).cross(bb - c)
    return n.normalized() if n.length > 1e-12 else Vector((0, 0, 1))


def order_loops(loops):
    '''Closed loops in sequence along the line through their centres (None if they do not line up).'''
    cs = [_center(b) for b in loops]
    c0 = sum(cs, Vector()) / len(cs)
    # principal direction of the centres
    axis = max(((c - c0) for c in cs), key=lambda v: v.length)
    if axis.length < 1e-12: return None
    axis.normalize()
    order = sorted(range(len(loops)), key=lambda i: (cs[i] - c0).dot(axis))
    return [loops[i] for i in order]


def _loftable(loops):
    '''Loops facing each other along the line through their centres, with similar sizes.'''
    seq = order_loops(loops)
    if seq is None: return False
    for a, b in zip(seq, seq[1:]):
        d = _center(b) - _center(a)
        if d.length < 1e-12: return False
        na, nb = _loop_normal(a), _loop_normal(b)
        if abs(na.dot(d.normalized())) < 0.5 or abs(nb.dot(d.normalized())) < 0.5: return False
        ra = sum((p - _center(a)).length for p in a.pos) / len(a.pos)
        rb = sum((p - _center(b)).length for p in b.pos) / len(b.pos)
        if d.length > 6 * max(ra, rb) or min(ra, rb) / max(ra, rb, 1e-12) < 0.2: return False
    return True


def classify(pin):
    '''A readable classification of the input (for display / reports; strategies use the data).'''
    if pin.kind in ('NONE', None): return 'invalid'
    if pin.kind == 'CORNER': return 'corner vertex'
    if pin.kind == 'BRIDGE': return 'two open boundaries (bridge)'
    if pin.kind == 'LOFT': return f'{len(pin.boundaries)} closed loops (loft)'
    out = []
    for b in pin.boundaries:
        if not b.closed:
            spans = len(b.corners) - 1
            out.append({1: 'straight edges (step)', 2: 'L shape', 3: 'C shape'}.get(spans, f'open boundary with {spans} spans'))
            continue
        k = len(b.corners)
        concave = sum(1 for i in b.corners if b.angles[i] > 200)
        if concave:
            notch = concave >= 2
            out.append(('notched' if notch else 'concave / L-shaped') + f' hole ({k} corners, {concave} concave)')
        elif k == 0: out.append('hole without corners')
        elif k == 4: out.append('quad-like hole')
        else: out.append(f'hole with {k} corners')
    if pin.kind == 'REPLACE': return 'faces to replace: ' + ', '.join(out)
    return ', '.join(out)


# ----------------------------------------------------------------------------- building blocks

class Build:
    '''Points (existing BMVerts or new world positions) and faces by point index.'''
    def __init__(self, to_world):
        self.to_world = to_world
        self.items, self.index, self.faces = [], {}, []
        self.notes = []

    def old(self, v):
        if v in self.index: return self.index[v]
        self.items.append(v); self.index[v] = len(self.items) - 1
        return len(self.items) - 1

    def new(self, p):
        self.items.append(Vector(p)); return len(self.items) - 1

    def pos(self, i):
        it = self.items[i]
        return Vector(self.to_world(it.co)) if hasattr(it, 'co') else it

    def is_new(self, i): return not hasattr(self.items[i], 'co')

    def face(self, idxs):
        idxs = list(idxs)
        if len(set(idxs)) != len(idxs): raise PatchError('internal: repeated vertex in a face')
        self.faces.append(tuple(idxs))


def _arc_fracs(pts):
    d = [0.0]
    for a, b in zip(pts, pts[1:]): d.append(d[-1] + (b - a).length)
    t = d[-1] or 1.0
    return [x / t for x in d]


def _sample(pts, f):
    '''Point at arc fraction f along the polyline pts.'''
    fr = _arc_fracs(pts)
    for k in range(len(pts) - 1):
        if fr[k + 1] >= f or k == len(pts) - 2:
            span = fr[k + 1] - fr[k]
            t = 0.0 if span <= 0 else (f - fr[k]) / span
            return pts[k].lerp(pts[k + 1], min(max(t, 0.0), 1.0))
    return pts[-1].copy()


def _spread(count, slots, offset):
    '''`count` distinct slot indices out of `slots`, evenly spread, rotated by `offset`.'''
    if count <= 0: return []
    if count > slots: return None
    out = sorted({(int((k + 0.5) * slots / count) + offset) % slots for k in range(count)})
    return out if len(out) == count else None


def connect_rows(B, rowA, rowB, offset=0, cyclic=False):
    '''
    Faces between two rows of point indices (rowA[i] above rowB[i] in the same direction).
    Equal edge counts: quads. Otherwise every 2 edges of difference use a 3-to-1 quad pattern
    (2 new points, 2 poles) and an odd difference one triangle. Returns (tris, patterns) or None.
    '''
    nA = len(rowA) - (0 if cyclic else 1)
    nB = len(rowB) - (0 if cyclic else 1)
    flip = False
    if nA < nB:
        rowA, rowB, nA, nB, flip = rowB, rowA, nB, nA, True
    d = nA - nB
    pairs, tri = d // 2, d % 2
    slots = _spread(pairs + tri, nB, offset)
    if slots is None: return None
    tri_slot = slots[len(slots) // 2] if tri else None
    kinds = {s: ('T' if s == tri_slot else 'P') for s in slots}
    A = lambda i: rowA[i % len(rowA)]
    Bi = lambda i: rowB[i % len(rowB)]
    ia = 0
    added = []
    for ib in range(nB):
        k = kinds.get(ib)
        b0, b1 = Bi(ib), Bi(ib + 1)
        if k is None:
            added.append((A(ia), A(ia + 1), b1, b0)); ia += 1
        elif k == 'T':
            added.append((A(ia), A(ia + 1), b0))
            added.append((A(ia + 1), A(ia + 2), b1, b0)); ia += 2
        else:
            a0, a1, a2, a3 = A(ia), A(ia + 1), A(ia + 2), A(ia + 3)
            pb0, pb1 = B.pos(b0), B.pos(b1)
            m1 = B.new((B.pos(a1) + pb0.lerp(pb1, 1 / 3)) / 2)
            m2 = B.new((B.pos(a2) + pb0.lerp(pb1, 2 / 3)) / 2)
            added += [(a0, a1, m1, b0), (a1, a2, m2, m1), (a2, a3, b1, m2), (m1, m2, b1, b0)]
            ia += 3
    if ia != nA: return None
    for f in added: B.face(tuple(reversed(f)) if flip else f)
    return tri, pairs


def fill4(B, sides, settings, *, offset=0):
    '''
    4-sided patch. sides: 4 lists of point indices following the loop (S0: c0->c1, S1: c1->c2,
    S2: c2->c3, S3: c3->c0). GRID when opposite sides match, ROWS when one pair matches (the
    other pair may differ; parity mismatch -> one triangle). Returns a dict or None.
    '''
    for rot in (0, 1):
        S = sides[rot:] + sides[:rot]
        bottom, right, top, left = S[0], S[1], list(reversed(S[2])), list(reversed(S[3]))
        a, b, c, d = len(bottom) - 1, len(right) - 1, len(top) - 1, len(left) - 1
        if b != d or b < 1 or a < 1 or c < 1: continue
        P = lambda i: B.pos(i)
        bp, tp = [P(i) for i in bottom], [P(i) for i in top]
        c00, c10, c01, c11 = bp[0], bp[-1], tp[0], tp[-1]
        rows = [list(bottom)]
        # row counts from a to c, changing by an even amount per strip (odd remainder once)
        delta = c - a
        pairs, tri = abs(delta) // 2, abs(delta) % 2
        steps = [0] * b
        for k in range(pairs):                       # 2-edge changes spread over the strips
            steps[(int((k + 0.5) * b / pairs) + offset) % b] += 2
        if tri: steps[(b // 2 + offset) % b] += 1    # odd difference: one controlled triangle
        sign = 1 if delta >= 0 else -1
        counts = [a]
        for st in steps: counts.append(counts[-1] + sign * st)
        if counts[-1] != c or min(counts) < 1: return None
        for j in range(1, b):
            n = counts[j]
            v = j / b
            L, R = P(left[j]), P(right[j])
            row = [left[j]]
            for i in range(1, n):
                t = i / n
                if settings.interpolation == 'LINEAR':
                    q = L.lerp(R, t)
                else:
                    q = ((1 - v) * _sample(bp, t) + v * _sample(tp, t) + (1 - t) * L + t * R
                         - ((1 - t) * (1 - v) * c00 + t * (1 - v) * c10 + (1 - t) * v * c01 + t * v * c11))
                row.append(B.new(q))
            row.append(right[j])
            rows.append(row)
        rows.append(list(top))
        tris = poles = 0
        for j in range(b):
            # faces wind along the loop: the lower row forwards, the upper one backwards
            r = connect_rows(B, rows[j], rows[j + 1], offset=offset)
            if r is None: return None
            tris += r[0]; poles += 2 * r[1]
        kind = 'GRID' if a == c else 'ROWS'
        return {'kind': kind, 'tris': tris, 'poles_pattern': poles}
    return None


def _flip_faces(B):
    B.faces = [tuple(reversed(f)) for f in B.faces]


# ----------------------------------------------------------------------------- hole strategies

def _spans(loop, corners):
    '''Index spans of a closed loop between consecutive corner positions (inclusive ends).'''
    m = len(loop)
    cs = sorted(corners)
    out = []
    for k in range(len(cs)):
        a, b = cs[k], cs[(k + 1) % len(cs)]
        span, i = [loop[a]], a
        while True:
            i = (i + 1) % m
            span.append(loop[i])
            if i == b: break
        out.append(span)
    return out


def _poly2d(pts, normal):
    n = normal.normalized()
    u = n.orthogonal().normalized()
    v = n.cross(u)
    c = sum(pts, Vector()) / len(pts)
    return [((p - c).dot(u), (p - c).dot(v)) for p in pts]


def _seg_cross(p1, p2, q1, q2):
    def o(a, b, c): return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2, d3, d4 = o(q1, q2, p1), o(q1, q2, p2), o(p1, p2, q1), o(p1, p2, q2)
    return (d1 * d2 < 0) and (d3 * d4 < 0)


def _inside(pt, poly):
    x, y = pt
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi: inside = not inside
    return inside


def _chords(B, loop, corner_set, normal, angles):
    '''Candidate chords from concave corners: (i, j, alignment) inside the hole.'''
    pts = [B.pos(i) for i in loop]
    m = len(loop)
    p2 = _poly2d(pts, normal)
    out = []
    concave = [i for i in range(m) if angles[i] > 200]
    for i in concave:
        for d_edge in (pts[i] - pts[i - 1], pts[i] - pts[(i + 1) % m]):
            if d_edge.length < 1e-12: continue
            dirn = d_edge.normalized()                       # extend the incident edge into the hole
            best = None
            for j in range(m):
                if abs(j - i) <= 1 or abs(j - i) == m - 1: continue
                v = pts[j] - pts[i]
                if v.length < 1e-12: continue
                al = dirn.dot(v.normalized())
                if al < 0.7: continue
                a2, b2 = p2[i], p2[j]
                if any(_seg_cross(a2, b2, p2[k], p2[(k + 1) % m]) for k in range(m)
                       if k not in (i, j) and (k + 1) % m not in (i, j)):
                    continue
                mid = ((a2[0] + b2[0]) / 2, (a2[1] + b2[1]) / 2)
                if not _inside(mid, p2): continue
                score = al - 0.3 * v.length / (sum((pts[(k + 1) % m] - pts[k]).length for k in range(m)) / m) / m
                if j in corner_set: score += 0.2
                if best is None or score > best[0]: best = (score, j)
            if best: out.append((i, best[1], best[0]))
    out.sort(key=lambda c: -c[2])
    return out


def _clone(B):
    C = Build(B.to_world)
    C.items, C.index, C.faces = list(B.items), dict(B.index), list(B.faces)
    return C


def _loop_candidates(B, loop, corners, normal, settings, offset, depth=0):
    '''
    All candidate fills of the closed loop `loop` (point indices) in Build `B` (not modified):
    yields (name, kind, Build, info).
    '''
    m = len(loop)
    pts = [B.pos(i) for i in loop]
    angles = interior_angles(pts, True, normal)
    corners = sorted(set(corners))
    concave = [i for i in corners if angles[i] > 200]
    out = []

    def try4(cs, name, extra=None):
        if len(cs) != 4: return
        if settings.flow:
            cs = sorted((c + settings.flow) % m for c in cs)      # flow: the corners move along the boundary
            if len(set(cs)) != 4: return
            name = f'{name}, flow {settings.flow:+d}'
        sides = _spans(loop, cs)
        C = _clone(B)
        r = fill4(C, sides, settings, offset=offset)
        if r: out.append((name, r['kind'], C, dict(r, **(extra or {}))))

    if m < 3: return out
    if m == 4:
        # a concave quad is a valid face (only a folded / self-intersecting one is not: validation
        # rejects that), so a 4-edge hole is one quad, not two triangles
        C = _clone(B)
        C.face(loop)
        out.append(('single quad', 'GRID', C, {'tris': 0}))
        return out
    if m == 3:
        C = _clone(B)
        C.face(loop)
        out.append(('single triangle', 'GRID', C, {'tris': 1}))
        return out

    # split concave holes (L, C, notched) along chords from the concave corners
    if concave and depth < 6:
        for (i, j, al) in _chords(B, loop, set(corners), normal, angles)[:3]:
            vi, vj = loop[i], loop[j]
            length = (pts[j] - pts[i]).length
            avg = sum((pts[(k + 1) % m] - pts[k]).length for k in range(m)) / m
            e1 = (j - i) % m                 # boundary edges i -> j
            e2 = m - e1
            mm = max(1, int(round(length / avg)))
            if (e1 + mm) % 2: mm += 1                # both halves even: all-quad still possible
            C = _clone(B)
            chord = [vi] + [C.new(pts[i].lerp(pts[j], k / mm)) for k in range(1, mm)] + [vj]
            l1 = [loop[(i + k) % m] for k in range(e1 + 1)] + list(reversed(chord[1:-1]))
            l2 = [loop[(j + k) % m] for k in range(e2 + 1)] + chord[1:-1]
            def cs_for(sub):
                pos = {idx: n for n, idx in enumerate(sub)}
                return [pos[loop[c]] for c in corners if loop[c] in pos] + [pos[vi], pos[vj]]
            D, ok, tris = C, True, 0
            for sub in (l1, l2):
                cands = _loop_candidates(D, sub, cs_for(sub), normal, settings, offset, depth + 1)
                if not cands: ok = False; break
                n0 = len(D.faces)
                cands.sort(key=lambda c: (c[3].get('tris', 0), _quick_cost(c[2], c[2].faces[n0:])))
                D = cands[0][2]
                tris += cands[0][3].get('tris', 0)
            if ok:
                out.append((f'split at concave corner ({len(l1) - 1} + {len(l2) - 1} edges)', 'SPLIT', D, {'tris': tris}))
        if out: return out

    if depth == 0 and m >= 8 and m % 2 == 0 and not concave:
        # INSET: rings of quads along the boundary, then the inner loop filled like the hole itself
        # (poles move off the boundary). settings.rings > 0 is an explicit density request (Patch:
        # Wheel): that many rings, and only this candidate; 0 offers one ring next to the grid.
        n_rings = settings.rings or 1
        C = _clone(B)
        c = sum(pts, Vector()) / m
        avg = sum((pts[(k + 1) % m] - pts[k]).length for k in range(m)) / m
        prev, prev_pts = list(loop), list(pts)
        for r in range(n_rings):
            inner = []
            for p in prev_pts:
                d = c - p
                # each ring steps inward about one edge length, never past ~60 % of the way to the centre
                t = min(0.6 / (n_rings - r + 0.5), avg / d.length) if d.length > 1e-12 else 0.0
                inner.append(C.new(p + d * t))
            for k in range(m):
                C.face((prev[k], prev[(k + 1) % m], inner[(k + 1) % m], inner[k]))
            prev, prev_pts = inner, [C.pos(i) for i in inner]
        n0 = len(C.faces)
        cands = _loop_candidates(C, prev, corners, normal, settings, offset, depth + 1)
        if cands:
            cands.sort(key=lambda cd: (cd[3].get('tris', 0), _quick_cost(cd[2], cd[2].faces[n0:])))
            label = 'inset ring' if n_rings == 1 else f'{n_rings} inset rings'
            out.append((label + ' + ' + cands[0][0], 'INSET', cands[0][2], {'tris': cands[0][3].get('tris', 0), 'rings': n_rings}))
            if settings.rings: return out

    if len(corners) == 4 and not concave:
        try4(corners, 'grid on the corners')
        if not out:
            # corner positioning: move one corner along the boundary so a pair of sides matches
            for ci in range(4):
                for s in (-1, 1, -2, 2):
                    cs = list(corners)
                    cs[ci] = (cs[ci] + s) % m
                    if len(set(cs)) == 4:
                        try4(sorted(cs), f'grid, corner {ci + 1} moved by {s}', {'corner_shift': (ci, s)})
    if len(corners) > 4 and not concave:
        # drop the flattest corners down to 4
        keep = sorted(sorted(corners, key=lambda i: angles[i])[:4])
        try4(keep, 'grid on the 4 sharpest corners')
    if len(corners) < 4:
        cands = []
        if not corners:
            # balance four sides; Offset rotates where the corners start
            half = m // 2
            aa = sorted({max(1, round(m / 4) + k) for k in (-1, 0, 1)})
            for a in aa:
                b = half - a
                if b < 1: continue
                for s0 in range(m) if m <= 24 else range(0, m, max(1, m // 24)):
                    s = (s0 + offset) % m
                    if m % 2 == 0:
                        cs = [s, s + a, s + a + b, s + 2 * a + b]
                    else:
                        cs = [s, s + a, s + a + b, s + 2 * a + b + 1]
                    cs = sorted(c % m for c in cs)
                    if len(set(cs)) == 4: cands.append((cs, f'grid {a} x {b}, start {s}'))
        else:
            # keep the real corners, add virtual ones in the middle of the longest spans
            cs = _virtual_corners(corners, m, offset)
            if len(cs) == 4: cands.append((cs, 'grid with virtual corners'))
        seen = set()
        for cs, name in cands:
            key = tuple(cs)
            if key in seen: continue
            seen.add(key)
            try4(cs, name)
    return out


def _virtual_corners(corners, m, offset):
    '''1 to 3 real corners of an m-edge loop topped up to 4 with points inside the longest spans.'''
    cs = sorted(set(corners))
    while len(cs) < 4:
        length, a = max(((cs[(k + 1) % len(cs)] - cs[k]) % m or m, cs[k]) for k in range(len(cs)))
        if length < 2: break
        # strictly inside (a, a + length): Offset rotates it there, never onto an existing corner
        cs = sorted(cs + [(a + 1 + (length // 2 - 1 + offset) % (length - 1)) % m])
    return cs


def _quick_cost(B, faces):
    '''Cheap geometric cost of faces (aspect ratio + angle) for ranking candidates.'''
    if not faces: return 0.0
    cost = 0.0
    for f in faces:
        ps = [B.pos(i) for i in f]
        ls = [(ps[(k + 1) % len(ps)] - ps[k]).length for k in range(len(ps))]
        if min(ls) <= 1e-12: return 1e9
        cost += max(ls) / min(ls)
        if len(ps) == 4:
            d1, d2 = (ps[2] - ps[0]).length, (ps[3] - ps[1]).length
            cost += abs(d1 - d2) / max(d1, d2, 1e-12)
    return cost / len(faces)


# ----------------------------------------------------------------------------- other strategies

def _bridge(B, b0, b1, settings):
    '''Two open boundaries: rows between them.'''
    s0, s1 = [B.old(v) for v in b0.verts], [B.old(v) for v in b1.verts]
    p0, p1 = [B.pos(i) for i in s0], [B.pos(i) for i in s1]
    if (p0[0] - p1[0]).length + (p0[-1] - p1[-1]).length > (p0[0] - p1[-1]).length + (p0[-1] - p1[0]).length:
        s1.reverse(); p1.reverse()
    dist = sum((p0[0] - p1[0]).length for _ in [0]) / 2 + (p0[-1] - p1[-1]).length / 2
    avg = (b0.avg_edge() + b1.avg_edge()) / 2 or 1.0
    seg = settings.segments if settings.segments > 0 else max(1, int(round(dist / avg)))
    left = [s0[0]] + [B.new(p0[0].lerp(p1[0], k / seg)) for k in range(1, seg)] + [s1[0]]
    right = [s0[-1]] + [B.new(p0[-1].lerp(p1[-1], k / seg)) for k in range(1, seg)] + [s1[-1]]
    r = fill4(B, [s0, right, list(reversed(s1)), list(reversed(left))], settings, offset=settings.offset)
    if r is None: return None
    r['segments'] = seg
    return r


def _loft(B, loops, settings):
    '''Closed loops in sequence: in-between loops, twist, smooth interpolation.'''
    seq = order_loops(loops)
    axis = _center(seq[-1]) - _center(seq[0])
    rows_all = []
    # orient every loop the same way about the axis; twist aligns starts
    idx_loops = []
    for k, b in enumerate(seq):
        vs = list(b.verts)
        if _loop_normal(b).dot(axis) < 0: vs.reverse()
        idx_loops.append([B.old(v) for v in vs])
    for k in range(1, len(idx_loops)):
        prev, cur = idx_loops[k - 1], idx_loops[k]
        p0 = B.pos(prev[0])
        start = min(range(len(cur)), key=lambda i: (B.pos(cur[i]) - p0).length)
        start = (start + (settings.twist if k == 1 else 0)) % len(cur)
        idx_loops[k] = cur[start:] + cur[:start]
    avg = sum(b.avg_edge() for b in seq) / len(seq) or 1.0
    tris = poles = 0
    segs = []
    for k in range(len(idx_loops) - 1):
        A, Bl = idx_loops[k], idx_loops[k + 1]
        if _joined(seq[k], seq[k + 1]):
            segs.append(0)
            continue                              # two sides of one existing band: nothing between
        dist = (_center(seq[k + 1]) - _center(seq[k])).length
        seg = settings.segments + 1 if settings.segments > 0 else max(1, int(round(dist / avg)))
        segs.append(seg)
        pa = [B.pos(i) for i in A] + [B.pos(A[0])]
        pb = [B.pos(i) for i in Bl] + [B.pos(Bl[0])]
        # smooth interpolation (Catmull-Rom through the neighbouring loops when there are any)
        pm = ([B.pos(i) for i in idx_loops[k - 1]] + [B.pos(idx_loops[k - 1][0])]) if k > 0 else None
        pn = ([B.pos(i) for i in idx_loops[k + 2]] + [B.pos(idx_loops[k + 2][0])]) if k + 2 < len(idx_loops) else None
        rows = [A]
        na, nb = len(A), len(Bl)
        for j in range(1, seg):
            v = j / seg
            n = int(round(na + (nb - na) * v))
            if (n - na) % 2 and (nb - na) % 2 == 0: n += 1
            row = []
            for i in range(n):
                t = i / n
                a, b = _sample(pa, t), _sample(pb, t)
                p = a.lerp(b, v)
                if pm is not None or pn is not None:
                    m0 = _sample(pm, t) if pm is not None else a + (a - b)
                    m3 = _sample(pn, t) if pn is not None else b + (b - a)
                    p = _catmull(m0, a, b, m3, v)
                row.append(B.new(p))
            rows.append(row)
        rows.append(Bl)
        for j in range(len(rows) - 1):
            r = connect_rows(B, rows[j + 1], rows[j], offset=settings.offset, cyclic=True)
            if r is None: return None
            tris += r[0]; poles += 2 * r[1]
    return {'kind': 'LOFT', 'tris': tris, 'poles_pattern': poles, 'segments': segs}


def _joined(a, b):
    '''Are two boundaries the two sides of existing faces (any face touching both)?'''
    vb = set(b.verts)
    return any(w in vb for v in a.verts for f in v.link_faces for w in f.verts)


def _catmull(p0, p1, p2, p3, t):
    t2, t3 = t * t, t * t * t
    return 0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2 + (-p0 + 3 * p1 - 3 * p2 + p3) * t3)


def _open(B, b, settings, project, normal_fn):
    '''One open boundary: STEP (straight), L (1 inner corner), C (2 inner corners).'''
    idx = [B.old(v) for v in b.verts]
    pts = [B.pos(i) for i in idx]
    cs = b.corners
    inner = [c for c in cs if 0 < c < len(idx) - 1]
    avg = b.avg_edge() or 1.0
    if len(inner) == 0:
        width = settings.step_width or avg
        rows = [idx]
        prev_pts = pts
        for k in range(1, settings.steps + 1):
            row = []
            for i, p in enumerate(pts):
                t = pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]
                side = b.normal.cross(t)                      # left of the traversal: the fill side
                if side.length < 1e-12: return None
                side.normalize()
                row.append(B.new(p + side * width * k))
            # F2-like: a step ending next to a boundary corner uses that corner's neighbour
            if k == 1:
                for end, inward in ((0, 1), (len(idx) - 1, -1)):
                    v = b.verts[end]
                    nb = [e.other_vert(v) for e in v.link_edges if len(e.link_faces) == 1
                          and e.other_vert(v) not in b.verts]
                    for w in nb:
                        d = Vector(B.to_world(w.co)) - pts[end]
                        if d.length > 1e-12 and d.normalized().dot((B.pos(row[end]) - pts[end]).normalized()) > 0.7:
                            row[end] = B.old(w)
            rows.append(row)
        for j in range(len(rows) - 1):
            r = connect_rows(B, rows[j + 1], rows[j])
            if r is None: return None
        return {'kind': 'STEP', 'tris': 0, 'steps': settings.steps}
    if len(inner) == 1:
        c = inner[0]
        s0, s1 = idx[:c + 1], idx[c:]                    # p0 .. corner, corner .. p1
        P0, C0, P1 = pts[0], pts[c], pts[-1]
        far = B.new(P0 + P1 - C0)
        side_a = [s1[-1]] + [B.new(B.pos(i) + (P1 - C0)) for i in list(reversed(s0))[1:-1]] + [far]
        side_b = [far] + [B.new(B.pos(i) + (P0 - C0)) for i in list(reversed(s1))[1:-1]] + [s0[0]]
        r = fill4(B, [s0, s1, side_a, side_b], settings, offset=settings.offset)
        if r: r['kind'] = 'L'
        return r
    if len(inner) == 2:
        c1, c2 = inner
        legA, base, legB = idx[:c1 + 1], idx[c1:c2 + 1], idx[c2:]
        top = [legB[-1]] + [B.new(pts[-1].lerp(pts[0], k / (len(base) - 1))) for k in range(1, len(base) - 1)] + [legA[0]]
        r = fill4(B, [legA, base, legB, top], settings, offset=settings.offset)
        if r: r['kind'] = 'C'
        return r
    return None


# ----------------------------------------------------------------------------- quality & validation

def finish(B, project=None, smooth=0):
    '''Project new points onto the surface and relax them (boundary points never move).'''
    if project:
        for i, it in enumerate(B.items):
            if not hasattr(it, 'co'):
                q = project(it)
                if q is not None: B.items[i] = Vector(q)
    if smooth:
        nbr = {}
        for f in B.faces:
            for k in range(len(f)):
                a, b = f[k], f[(k + 1) % len(f)]
                nbr.setdefault(a, set()).add(b); nbr.setdefault(b, set()).add(a)
        for _ in range(smooth):
            new = {}
            for i, it in enumerate(B.items):
                if hasattr(it, 'co') or i not in nbr: continue
                avg = sum((B.pos(j) for j in nbr[i]), Vector()) / len(nbr[i])
                new[i] = it.lerp(avg, 0.5)
            for i, p in new.items():
                q = project(p) if project else None
                B.items[i] = Vector(q) if q is not None else p


def quality(B, faces=None, project=None):
    faces = B.faces if faces is None else faces
    aspects, angles, areas, devs = [], [], [], []
    tris = sum(1 for f in faces if len(f) == 3)
    ngons = sum(1 for f in faces if len(f) > 4)
    for f in faces:
        ps = [B.pos(i) for i in f]
        ls = [(ps[(k + 1) % len(ps)] - ps[k]).length for k in range(len(ps))]
        aspects.append(max(ls) / max(min(ls), 1e-12))
        for k in range(len(ps)):
            a, b = ps[k - 1] - ps[k], ps[(k + 1) % len(ps)] - ps[k]
            if a.length > 1e-12 and b.length > 1e-12: angles.append(math.degrees(a.angle(b)))
        c = sum(ps, Vector()) / len(ps)
        n = Vector((0, 0, 0))
        for a, b in zip(ps, ps[1:] + ps[:1]): n += (a - c).cross(b - c)
        areas.append(n.length / 2)
        if project:
            # surface deviation of the new vertices (relative to the face's edge length; the
            # sag of a planar face over a curved surface is not a placement error)
            for i in f:
                if B.is_new(i):
                    q = project(B.pos(i))
                    if q is not None: devs.append((Vector(q) - B.pos(i)).length / max(sum(ls) / len(ls), 1e-12))
    deg = {}
    for f in faces:
        for k in range(len(f)):
            a, b = sorted((f[k], f[(k + 1) % len(f)]))
            deg[(a, b)] = deg.get((a, b), 0) + 1
    val, on_rim = {}, set()
    for (a, b), cnt in deg.items():
        val[a] = val.get(a, 0) + 1; val[b] = val.get(b, 0) + 1
        if cnt == 1: on_rim |= {a, b}
    # poles: new interior vertices without 4 edges, new rim vertices (patch border) without 3
    poles = [i for i, k in val.items() if B.is_new(i) and k != (3 if i in on_rim else 4)]
    mean_area = sum(areas) / len(areas) if areas else 0
    flow = flow_error(B, faces)
    area_cv = (math.sqrt(sum((x - mean_area) ** 2 for x in areas) / len(areas)) / mean_area) if mean_area else 0
    return {'faces': len(faces), 'tris': tris, 'ngons': ngons, 'poles': len(poles), 'pole_points': poles,
            'aspect_mean': sum(aspects) / len(aspects) if aspects else 0, 'aspect_max': max(aspects) if aspects else 0,
            'angle_min': min(angles) if angles else 0, 'area_cv': area_cv,
            'surface_dev': max(devs) if devs else 0.0, 'flow': flow}


def flow_error(B, faces=None):
    '''
    How well the patch follows the surrounding topology: at each border vertex that has edges into
    the existing mesh, the new interior edge should continue one of them straight across the border.
    Per vertex (1 + cos) / 2 of the best pair (0 = straight continuation, 1 = folded back);
    returns the mean (0 when there is nothing to follow).
    '''
    faces = B.faces if faces is None else faces
    nbr = {}
    for f in faces:
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            nbr.setdefault(a, set()).add(b); nbr.setdefault(b, set()).add(a)
    old_items = {B.items[i] for i in nbr if not B.is_new(i)}
    errs = []
    for i, js in nbr.items():
        if B.is_new(i): continue
        v = B.items[i]
        news = [j for j in js if B.is_new(j)]
        ext = [e.other_vert(v) for e in v.link_edges if e.other_vert(v) not in old_items]
        if not news or not ext: continue
        p = B.pos(i)
        best = 1.0
        for w in ext:
            de = Vector(B.to_world(w.co)) - p
            if de.length < 1e-12: continue
            for j in news:
                dn = B.pos(j) - p
                if dn.length < 1e-12: continue
                best = min(best, (1 + de.normalized().dot(dn.normalized())) / 2)
        errs.append(best)
    return sum(errs) / len(errs) if errs else 0.0


def score(q):
    '''Lower is better.'''
    return ((q['aspect_mean'] - 1) * 1.0 + max(0, q['aspect_max'] - 3) * 0.5 + q['tris'] * 1.5 + q['ngons'] * 3.0
            + q['poles'] * 0.15 + q['area_cv'] * 1.0 + max(0, 30 - q['angle_min']) * 0.05 + q['surface_dev'] * 2.0
            + q.get('flow', 0.0) * 2.0)



def orient_like_neighbours(B):
    '''One winding for the solution, matching existing faces across boundary edges.'''
    votes = 0
    for f in B.faces:
        for k in range(len(f)):
            a, b = B.items[f[k]], B.items[f[(k + 1) % len(f)]]
            if not (hasattr(a, 'co') and hasattr(b, 'co')): continue
            e = mesh_ops.edge_between(a, b)
            if e is None or len(e.link_loops) != 1: continue
            votes += 1 if e.link_loops[0].vert is a else -1        # same direction: wrong
    if votes > 0: _flip_faces(B)


def build_into(bme, B, to_local, replace_faces=()):
    '''Create the solution in `bme` (the real mesh or a copy). Returns the new faces.'''
    if replace_faces:
        mesh_ops.delete_faces(bme, [f for f in replace_faces if f.is_valid])
    new_verts = {}
    for i, it in enumerate(B.items):
        if not hasattr(it, 'co'):
            new_verts[i] = mesh_ops.create_vert(bme, Vector(to_local(it)))
    vert = lambda i: new_verts[i] if i in new_verts else B.items[i]
    faces = []
    for f in B.faces:
        faces.append(mesh_ops.create_face(bme, [vert(i) for i in f], covering_face='error'))
    for f in faces: f.normal_update()
    return faces


def validate(bme, B, *, to_world, to_local, replace_faces=(), mirror_axes=(), mirror_threshold=0.0, settings=None,
             covered=None):
    '''
    Build the solution in a COPY of the BMesh and run the shared topology validation; plus the
    solution's own quality limits. Returns a list of problems (empty = valid).
    `covered`: a set that gets the faces of `bme` the solution lies on.
    '''
    problems = []
    vs, fs = list(bme.verts), list(bme.faces)
    vidx = {v: k for k, v in enumerate(vs)}
    fidx = {f: k for k, f in enumerate(fs)}
    cp = bme.copy()
    try:
        cp.verts.ensure_lookup_table(); cp.faces.ensure_lookup_table()
        was, under = list(cp.faces), set()
        C = Build(B.to_world)
        C.items = [cp.verts[vidx[it]] if hasattr(it, 'co') else it for it in B.items]
        C.faces = list(B.faces)
        rep = [cp.faces[fidx[f]] for f in replace_faces if f in fidx]
        try:
            new = build_into(cp, C, to_local, rep)
        except mesh_ops.MeshOpError as e:
            return [f'cannot build: {e}']
        problems += topology_check.check(cp, new, to_world=to_world, mirror_axes=mirror_axes,
                                         mirror_threshold=mirror_threshold, covered=under)
        if covered is not None: covered |= {f for f, c in zip(fs, was) if c in under}
    finally:
        cp.free()
    if settings is not None:
        q = quality(B)
        if q['aspect_max'] > settings.max_aspect: problems.append(f'stretched faces (aspect {q["aspect_max"]:.1f})')
        if q['angle_min'] < settings.min_angle: problems.append(f'collapsed corner (angle {q["angle_min"]:.1f} deg)')
    return problems


# ----------------------------------------------------------------------------- the solver

class Solution:
    def __init__(self, name, kind, B, info):
        self.name, self.kind, self.B, self.info = name, kind, B, info
        self.quality = None
        self.score = None
        self.problems = None

    @property
    def valid(self): return self.problems == []

    def describe(self):
        q = self.quality or {}
        bits = [self.kind.lower(), f"{q.get('faces', 0)} faces"]
        if q.get('tris'): bits.append(f"{q['tris']} tri")
        if q.get('ngons'): bits.append(f"{q['ngons']} n-gon")
        if q.get('poles'): bits.append(f"{q['poles']} poles")
        return f'{self.name}: ' + ', '.join(bits)

    # preview data (no BMesh references needed by the drawing code beyond positions)
    def preview(self):
        return {'points': [self.B.pos(i) for i in range(len(self.B.items))], 'faces': list(self.B.faces),
                'new': [self.B.is_new(i) for i in range(len(self.B.items))],
                'poles': list((self.quality or {}).get('pole_points', [])), 'valid': self.valid,
                'problems': list(self.problems or []), 'kind': self.kind, 'name': self.name}


def generate(bme, pin, settings, *, to_world, project=None):
    '''All candidate solutions for the input (not validated), unsorted.'''
    out = []
    if pin.kind in (None, 'NONE'): return out
    if pin.kind == 'CORNER':
        b = pin.boundaries[0]
        B = Build(to_world)
        i0, i1, i2 = (B.old(v) for v in b.verts)
        p0, p1, p2 = (B.pos(i) for i in (i0, i1, i2))
        if min(b.angles[1], 360 - b.angles[1]) > 165:
            return out
        far = B.new(p0 + p2 - p1)
        B.face((i0, i1, i2, far))
        out.append(Solution('quad at the corner', 'CORNER', B, {}))
    elif pin.kind == 'BRIDGE':
        B = Build(to_world)
        r = _bridge(B, pin.boundaries[0], pin.boundaries[1], settings)
        if r: out.append(Solution('bridge', 'BRIDGE', B, r))
    elif pin.kind == 'LOFT':
        B = Build(to_world)
        r = _loft(B, pin.boundaries, settings)
        if r: out.append(Solution(f'loft through {len(pin.boundaries)} loops', 'LOFT', B, r))
    elif pin.kind == 'OPEN':
        B = Build(to_world)
        r = _open(B, pin.boundaries[0], settings, project, None)
        if r: out.append(Solution({'STEP': 'face step', 'L': 'L fill', 'C': 'C fill'}[r['kind']], r['kind'], B, r))
    elif pin.kind in ('HOLES', 'REPLACE'):
        # every closed boundary is its own hole; candidates are combined per boundary
        per = []
        for b in pin.boundaries:
            B = Build(to_world)
            loop = [B.old(v) for v in b.verts]
            cands = _loop_candidates(B, loop, b.corners, b.normal, settings, settings.offset)
            per.append(cands)
        if not all(per): return out
        if len(per) == 1:
            for name, kind, B, info in per[0]:
                out.append(Solution(name, kind, B, info))
        else:
            # several holes: the best candidate of each, combined (independent fills)
            B = Build(to_world)
            for cands in per:
                cands.sort(key=lambda c: (c[3].get('tris', 0), _quick_cost(c[2], c[2].faces)))
                C = cands[0][2]
                base = len(B.items)
                remap = {}
                for i, it in enumerate(C.items):
                    remap[i] = B.old(it) if hasattr(it, 'co') else B.new(it)
                for f in C.faces: B.face(tuple(remap[i] for i in f))
            out.append(Solution(f'{len(per)} holes', 'GRID', B, {}))
    return out


def solve(bme, pin, settings, *, to_world, to_local, project=None, mirror_axes=(), mirror_threshold=0.0):
    '''
    Candidates -> finish (projection, smoothing) -> quality / score -> validation of the best
    `validate_top` by score. Returns the solutions sorted: valid by score, then invalid.
    '''
    sols = generate(bme, pin, settings, to_world=to_world, project=project)
    for s in sols:
        finish(s.B, project, settings.smooth)
        orient_like_neighbours(s.B)
        s.quality = quality(s.B, project=project)
        s.score = score(s.quality)
    sols.sort(key=lambda s: s.score)
    # de-duplicate identical topologies (same faces by position)
    uniq, seen = [], set()
    for s in sols:
        key = tuple(sorted(tuple(sorted(tuple(round(c, 5) for c in s.B.pos(i)) for i in f)) for f in s.B.faces))
        if key in seen: continue
        seen.add(key); uniq.append(s)
    sols = uniq
    for s in sols[:settings.validate_top]:
        s.problems = validate(bme, s.B, to_world=to_world, to_local=to_local, replace_faces=pin.replace_faces,
                              mirror_axes=mirror_axes, mirror_threshold=mirror_threshold, settings=settings)
    for s in sols[settings.validate_top:]:
        s.problems = ['not validated (lower ranked)']
    return sorted(sols, key=lambda s: (not s.valid, s.score))


POLE_SPAN_MAX = 64      # shortcut: at most this many offsets are tried per pole drag; raise if long boundaries need more


def pole_variants(bme, pin, settings, *, to_world, to_local, project=None, mirror_axes=(), mirror_threshold=0.0):
    '''Pole drag: [(offset, [world pole points])] for each Offset over one boundary period whose valid
    solution (at settings.solution) puts the poles somewhere new; the current offset comes first.'''
    span = min(POLE_SPAN_MAX, max((b.edges_count for b in pin.boundaries), default=0))
    out, seen = [], set()
    saved = settings.offset
    try:
        for k in range(span):
            settings.offset = saved + k
            sols = solve(bme, pin, settings, to_world=to_world, to_local=to_local, project=project,
                         mirror_axes=mirror_axes, mirror_threshold=mirror_threshold)
            if not sols: continue
            s = sols[settings.solution % len(sols)]
            if not s.valid: continue
            pts = [s.B.pos(i) for i in s.quality.get('pole_points', [])]
            key = tuple(sorted(tuple(round(c, 5) for c in p) for p in pts))
            if not pts or key in seen: continue
            seen.add(key)
            out.append((settings.offset, pts))
    finally:
        settings.offset = saved
    return out


def patch_border(faces):
    '''The outermost edges of a set of faces (edges used by exactly one of them).'''
    fs = set(faces)
    return [e for e in {e for f in fs if f.is_valid for e in f.edges} if sum(1 for g in e.link_faces if g in fs) == 1]


def commit(bme, solution, pin, *, to_local):
    '''Create the chosen (validated) solution in the real BMesh, atomically. Returns new faces.'''
    if not solution.valid: raise PatchError('the solution is not valid: ' + '; '.join(solution.problems or []))
    with mesh_ops.transaction(bme, 'Patch'):
        return build_into(bme, solution.B, to_local, pin.replace_faces)


def autofill(bme, *, edges=(), verts=(), faces=(), settings, to_world, to_local, project=None,
             mirror_axes=(), mirror_threshold=0.0):
    '''
    AutoFill = the same solver: extract, solve, take the best VALID solution (or the one at
    settings.solution), commit. Returns (new faces, solution, input) or raises PatchError with
    the reason when nothing can be filled safely.
    '''
    pin = extract(bme, edges=edges, verts=verts, faces=faces, to_world=to_world, settings=settings)
    if pin.kind in (None, 'NONE'): raise PatchError(pin.message or 'nothing to fill')
    sols = solve(bme, pin, settings, to_world=to_world, to_local=to_local, project=project,
                 mirror_axes=mirror_axes, mirror_threshold=mirror_threshold)
    valid = [s for s in sols if s.valid]
    if not valid:
        why = sols[0].problems[0] if sols and sols[0].problems else 'no solution for this boundary'
        raise PatchError(f'unsupported or ambiguous boundary ({classify(pin)}): {why}')
    sol = valid[min(max(settings.solution, 0), len(valid) - 1)]
    return commit(bme, sol, pin, to_local=to_local), sol, pin
