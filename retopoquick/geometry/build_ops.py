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
PolyStrips: quad strips from strokes on the source surface (headless-testable).

Everything is computed in WORLD space, so a strip's width and spacing do not depend on zoom,
on the view angle or on a non-uniform object scale; vertices are written in the target's
local space through `to_local`. The source surface is reached through callables:

    project(p) -> point on the source surface nearest to p (or None)
    normal(p)  -> unit surface normal near p

Pipeline:  stroke points -> resample -> corners (split angle) -> curve (cubic Bezier spans)
           -> cross sections (count, width, twist control, mitred corners) -> rails -> quads

Attachment: a strip can start / end at an existing boundary edge (its two verts are reused and,
with SNAPPED sizing, its length is the width), and a strip can run alongside a chain of
boundary edges (one rail is the existing chain). Existing strips can be rebuilt with another
segment count (only when their sides are not connected to other geometry, as in RF4) or
width (vertices connected to other geometry keep their place).
'''

import math

from mathutils import Vector

from . import mesh_ops

SIZE_METHODS = ('BRUSH', 'SNAPPED', 'FIXED')


class StripError(mesh_ops.MeshOpError):
    pass


# ----------------------------------------------------------------------------- stroke

def polyline_length(points):
    return sum((b - a).length for a, b in zip(points, points[1:]))


def resample(points, spacing):
    '''Points every `spacing` along the polyline (first and last kept).'''
    pts = [Vector(p) for p in points]
    pts = [p for i, p in enumerate(pts) if i == 0 or (p - pts[i - 1]).length > 1e-12]
    if len(pts) < 2 or spacing <= 0: return pts
    out = [pts[0]]
    carry = 0.0
    for a, b in zip(pts, pts[1:]):
        seg = (b - a).length
        d = spacing - carry
        while d <= seg:
            out.append(a + (b - a) * (d / seg))
            d += spacing
        carry = seg - (d - spacing)
    if (out[-1] - pts[-1]).length > spacing * 0.25:
        out.append(pts[-1])
    else:
        out[-1] = pts[-1]
    return out


def turning_angle(points, i, window):
    '''Angle (degrees) between the directions arriving at and leaving point i, `window` away.'''
    p = points[i]
    j = i
    while j > 0 and (points[j] - p).length < window: j -= 1
    k = i
    while k < len(points) - 1 and (points[k] - p).length < window: k += 1
    if j == i or k == i: return 0.0
    a, b = (p - points[j]), (points[k] - p)
    if a.length < 1e-12 or b.length < 1e-12: return 0.0
    c = max(-1.0, min(1.0, a.normalized().dot(b.normalized())))
    return math.degrees(math.acos(c))


def corner_indices(points, split_angle, window):
    '''Interior points where the stroke turns by more than `split_angle` degrees (local maxima).'''
    angles = [turning_angle(points, i, window) for i in range(len(points))]
    corners = []
    i = 1
    while i < len(points) - 1:
        if angles[i] > split_angle:
            # the sharpest point of this bend
            j = i
            while j + 1 < len(points) - 1 and (points[j + 1] - points[i]).length < window * 2:
                j += 1
            best = max(range(i, j + 1), key=lambda x: angles[x])
            if all((points[best] - points[c]).length > window for c in corners):
                corners.append(best)
            i = j + 1
        else:
            i += 1
    return corners


# ----------------------------------------------------------------------------- curves

class CubicBezier:
    def __init__(self, p0, p1, p2, p3):
        self.p = [Vector(p0), Vector(p1), Vector(p2), Vector(p3)]
        self._table = None

    def eval(self, t):
        p0, p1, p2, p3 = self.p
        u = 1 - t
        return p0 * (u * u * u) + p1 * (3 * u * u * t) + p2 * (3 * u * t * t) + p3 * (t * t * t)

    def tangent(self, t):
        p0, p1, p2, p3 = self.p
        u = 1 - t
        d = (p1 - p0) * (3 * u * u) + (p2 - p1) * (6 * u * t) + (p3 - p2) * (3 * t * t)
        if d.length < 1e-12: d = p3 - p0
        return d.normalized()

    def table(self, n=64):
        if self._table is None:
            ts = [i / n for i in range(n + 1)]
            pts = [self.eval(t) for t in ts]
            acc = [0.0]
            for a, b in zip(pts, pts[1:]): acc.append(acc[-1] + (b - a).length)
            self._table = (ts, acc)
        return self._table

    @property
    def length(self):
        return self.table()[1][-1]

    def t_at(self, d):
        ts, acc = self.table()
        if d <= 0: return 0.0
        if d >= acc[-1]: return 1.0
        lo, hi = 0, len(acc) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if acc[mid] < d: lo = mid
            else: hi = mid
        f = (d - acc[lo]) / max(acc[hi] - acc[lo], 1e-12)
        return ts[lo] + (ts[hi] - ts[lo]) * f

    def handles(self):
        return list(self.p)


def fit_cubic(points):
    '''Least-squares cubic Bezier through `points` with fixed ends (chord-length parameters).'''
    pts = [Vector(p) for p in points]
    p0, p3 = pts[0], pts[-1]
    if len(pts) < 3:
        return CubicBezier(p0, p0 + (p3 - p0) / 3, p0 + (p3 - p0) * 2 / 3, p3)
    acc = [0.0]
    for a, b in zip(pts, pts[1:]): acc.append(acc[-1] + (b - a).length)
    total = acc[-1] or 1.0
    ts = [a / total for a in acc]
    # unknown inner control points p1, p2: minimise sum |B(t) - P|^2 (2x2 normal equations per axis)
    a11 = a12 = a22 = 0.0
    r1, r2 = Vector((0, 0, 0)), Vector((0, 0, 0))
    for t, p in zip(ts, pts):
        u = 1 - t
        b0, b1, b2, b3 = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
        rest = p - p0 * b0 - p3 * b3
        a11 += b1 * b1; a12 += b1 * b2; a22 += b2 * b2
        r1 += rest * b1; r2 += rest * b2
    det = a11 * a22 - a12 * a12
    if abs(det) < 1e-12:
        return CubicBezier(p0, p0 + (p3 - p0) / 3, p0 + (p3 - p0) * 2 / 3, p3)
    p1 = (r1 * a22 - r2 * a12) / det
    p2 = (r2 * a11 - r1 * a12) / det
    return CubicBezier(p0, p1, p2, p3)


def fit_error(bez, points):
    pts = [Vector(p) for p in points]
    acc = [0.0]
    for a, b in zip(pts, pts[1:]): acc.append(acc[-1] + (b - a).length)
    total = acc[-1] or 1.0
    return max(((bez.eval(a / total) - p).length for a, p in zip(acc, pts)), default=0.0)


def fit_curve(points, max_error, *, depth=6):
    '''Cubic Bezier pieces through `points`, split until each fits within `max_error`.'''
    bez = fit_cubic(points)
    if depth <= 0 or len(points) < 7 or fit_error(bez, points) <= max_error:
        return [bez]
    mid = len(points) // 2
    return fit_curve(points[:mid + 1], max_error, depth=depth - 1) + fit_curve(points[mid:], max_error, depth=depth - 1)


class Path:
    '''Bezier pieces joined end to end; evaluated by distance along it.'''

    def __init__(self, pieces):
        self.pieces = list(pieces)
        self.lengths = [b.length for b in self.pieces]
        self.length = sum(self.lengths)

    def at(self, d):
        '''(point, unit tangent) at distance d.'''
        for b, l in zip(self.pieces, self.lengths):
            if d <= l or b is self.pieces[-1]:
                t = b.t_at(max(0.0, min(d, l)))
                return b.eval(t), b.tangent(t)
            d -= l
        raise StripError('empty path')

    def handles(self):
        return [b.handles() for b in self.pieces]


# ----------------------------------------------------------------------------- strip layout

def auto_count(length, width):
    '''Segments for roughly square quads.'''
    if width <= 0: return 1
    return max(1, int(round(length / width)))


def plan(points, *, width, split_angle=60.0, count=None, smooth_error=None, segment_length=None):
    '''
    The layout of a strip along a stroke: a list of spans (one per corner-free piece) with their
    Path and segment count. count=None: quads `segment_length` long (default: square, = width);
    otherwise distributed by span length.
    '''
    spacing = max(width / 8, 1e-6)
    pts = resample(points, spacing)
    if len(pts) < 2 or polyline_length(pts) < 1e-9:
        raise StripError('stroke too short')
    corners = corner_indices(pts, split_angle, window=width * 0.75) if split_angle < 180 else []
    bounds = [0] + corners + [len(pts) - 1]
    err = smooth_error if smooth_error is not None else width * 0.05
    spans = []
    for a, b in zip(bounds, bounds[1:]):
        seg = pts[a:b + 1]
        if len(seg) < 2: continue
        spans.append(Path(fit_curve(seg, err)))
    total = sum(s.length for s in spans)
    if count is None:
        counts = [auto_count(s.length, segment_length or width) for s in spans]
    else:
        counts = [max(1, int(round(count * s.length / total))) for s in spans]
        diff = count - sum(counts)
        i = 0
        while diff != 0 and spans:
            j = i % len(spans)
            if diff > 0: counts[j] += 1; diff -= 1
            elif counts[j] > 1: counts[j] -= 1; diff += 1
            i += 1
            if i > 10000: break
    return [{'path': s, 'count': c} for s, c in zip(spans, counts)]


def cross_sections(spans, *, width, normal, start_side=None, max_miter=2.0, width_at=None):
    '''
    Center, side direction and half width of every cross section (edge across the strip).
    The side direction lies in the surface tangent plane (normal x tangent) and never flips
    between neighbours (no twist); at a corner between spans the section is mitred: it lies on
    the bisector and is longer by 1/cos(half angle) (capped), so the strip keeps its width.
    width_at(f): width at fraction f (0..1) of the strip's length (default: constant `width`).
    '''
    sections = []
    prev_side = Vector(start_side) if start_side is not None else None
    total = sum(span['path'].length for span in spans) or 1.0
    before = 0.0
    for si, span in enumerate(spans):
        path, n = span['path'], span['count']
        for i in range(n + 1):
            if si > 0 and i == 0: continue          # shared with the previous span's end
            d = path.length * i / n
            c, t = path.at(d)
            hw = (width_at((before + d) / total) if width_at else width) / 2
            if i == n and si < len(spans) - 1:
                # corner: bisector of the incoming and outgoing directions
                t_out = spans[si + 1]['path'].at(0.0)[1]
                bis = (t + t_out)
                if bis.length > 1e-9:
                    cos_half = max(t.normalized().dot(bis.normalized()), 1.0 / max_miter)
                    t = bis.normalized()
                    hw = hw / cos_half
            nrm = Vector(normal(c))
            side = nrm.cross(t)
            if side.length < 1e-9:
                side = prev_side.copy() if prev_side is not None else t.orthogonal()
            side.normalize()
            if prev_side is not None and side.dot(prev_side) < 0:
                side = -side
            sections.append((c, side, hw))
            prev_side = side
        before += path.length
    return sections


def rails(sections, project):
    '''Left and right rail points (projected onto the source surface).'''
    left, right = [], []
    for c, side, hw in sections:
        a, b = c + side * hw, c - side * hw
        pa, pb = project(a), project(b)
        left.append(Vector(pa) if pa is not None else a)
        right.append(Vector(pb) if pb is not None else b)
    return left, right


# ----------------------------------------------------------------------------- attachment helpers

def boundary_edge_near(edges, p, max_dist, to_world, *, wire=False):
    '''Nearest boundary edge (world distance from p to the segment) within max_dist, or None.
    wire=True also accepts face-less (wire) edges: edge-only topology can be continued.'''
    best = None
    for e in edges:
        if len(e.link_faces) != 1 and not (wire and not e.link_faces): continue
        a, b = to_world(e.verts[0].co), to_world(e.verts[1].co)
        ab = b - a
        t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
        d = (a + ab * t - p).length
        if d <= max_dist and (best is None or d < best[0]):
            best = (d, e)
    return best[1] if best else None


def edge_chain(edges):
    '''Ordered verts of a simple open chain of edges, or None.'''
    edges = list(dict.fromkeys(mesh_ops.unwrap(e) for e in edges))
    count = {}
    for e in edges:
        for v in e.verts: count[v] = count.get(v, 0) + 1
    if not edges or any(c > 2 for c in count.values()): return None
    ends = [v for v, c in count.items() if c == 1]
    if len(ends) != 2: return None
    order, cur, left = [ends[0]], ends[0], set(edges)
    while left:
        nxt = next((e for e in cur.link_edges if e in left), None)
        if nxt is None: return None
        left.discard(nxt)
        cur = nxt.other_vert(cur)
        order.append(cur)
    return order


def face_exit_edge(face, direction, to_world):
    '''The boundary edge of `face` the stroke leaves through (most aligned with `direction`).'''
    c = sum((to_world(v.co) for v in face.verts), Vector((0, 0, 0))) / len(face.verts)
    best = None
    for e in face.edges:
        if len(e.link_faces) != 1: continue
        m = (to_world(e.verts[0].co) + to_world(e.verts[1].co)) / 2
        out = m - c
        if out.length < 1e-12: continue
        s = out.normalized().dot(Vector(direction).normalized())
        if best is None or s > best[0]: best = (s, e)
    return best[1] if best else None


# ----------------------------------------------------------------------------- building

def _pair_for_section(edge, center, side, to_world):
    '''The edge's two verts ordered (left, right) for a section with this side direction.'''
    v0, v1 = edge.verts
    return (v0, v1) if (to_world(v0.co) - center).dot(side) >= (to_world(v1.co) - center).dot(side) else (v1, v0)


def _leave_edge(edge, m, L, pts, project, normal, to_world):
    '''
    The stroke `pts` (starting next to the attached `edge`) with a start that leaves the edge's
    midpoint `m` the way the faces behind it flow (across the edge, away from its face) and bends
    into the stroke. A straight line from `m` to a stroke that starts beside the edge or crosses it
    at an angle made the first quad a skewed parallelogram (an L turn, a stroke started off to one side).
    '''
    face = edge.link_faces[0] if len(edge.link_faces) == 1 else None
    if face is None: return [m] + pts                       # (a wire edge: no flow to continue)
    a, b = to_world(edge.verts[0].co), to_world(edge.verts[1].co)
    out = Vector(normal(m)).cross(b - a)
    c = sum((to_world(v.co) for v in face.verts), Vector((0, 0, 0))) / len(face.verts)
    if out.length < 1e-12: return [m] + pts
    out.normalize()
    if out.dot(m - c) < 0: out = -out
    # the stroke point where the bend ends: about two and a half edge lengths away
    k = next((i for i, p in enumerate(pts) if (p - m).length >= 2.5 * L), len(pts) - 1)
    J = pts[k]
    if (J - m).length < 2 * L or out.dot(J - m) <= 0:
        return [m] + pts                                    # (too short to bend / goes back over the face: as drawn)
    # one quad straight out of the edge (the first quad is square to it), then a bend into the stroke
    q0 = Vector(project(m + out * L) or (m + out * L))
    d = J - q0
    tJ = (pts[k + 1] - J) if k + 1 < len(pts) else d
    tJ = tJ.normalized() if tJ.length > 1e-12 else d.normalized()
    h = d.length * 0.4
    p1, p2 = q0 + out * h, J - tJ * h
    bend = [m]
    for i in range(16):
        t = i / 16
        s = 1 - t
        q = q0 * (s ** 3) + p1 * (3 * s * s * t) + p2 * (3 * s * t * t) + J * (t ** 3)
        pq = project(q) if i else None
        bend.append(Vector(pq) if pq is not None else q)
    return bend + pts[k:]


def build(bme, points, *, width, project, normal, to_world, to_local, split_angle=60.0, count=None,
          start_edge=None, end_edge=None, size_method='BRUSH', closed=False):
    '''
    Create a quad strip along the stroke `points` (world). With start_edge / end_edge (existing
    boundary edges) the strip attaches there, reusing their verts; with SNAPPED sizing their length
    sets the width. Returns {'faces', 'left', 'right', 'width', 'count'}.
    '''
    if size_method not in SIZE_METHODS: raise ValueError(f'unknown size method {size_method!r}')
    pts = [Vector(p) for p in points]
    def edge_len(e): return (to_world(e.verts[0].co) - to_world(e.verts[1].co)).length
    def edge_mid(e): return (to_world(e.verts[0].co) + to_world(e.verts[1].co)) / 2
    L0 = edge_len(start_edge) if start_edge is not None else None
    L1 = edge_len(end_edge) if end_edge is not None else None
    segment_length = None
    if size_method == 'SNAPPED':
        snapped = [l for l in (L0, L1) if l is not None]
        if snapped: width = sum(snapped) / len(snapped)
        hints = [h for h in (spacing_hint(e, to_world) for e in (start_edge, end_edge) if e is not None) if h]
        if hints: segment_length = sum(hints) / len(hints)     # quads as long as the strip it extends
    if width <= 0: raise StripError('strip width must be positive')
    # attached ends: the strip starts / ends at the edge's midpoint
    if closed:
        # a ring: the stroke is planned as a path from its start back to its start; the last cross
        # section is the first one again (no attachment at the ends of a closed strip)
        start_edge = end_edge = None
        if (pts[0] - pts[-1]).length > 1e-9: pts = pts + [pts[0].copy()]
    # attached ends: stroke points closer to the edge than ~3/4 of its length are dropped first, so the
    # strip runs into the edge midpoint smoothly (a tiny last kink twisted the end quad at junctions)
    if start_edge is not None:
        m = edge_mid(start_edge)
        while len(pts) > 2 and (pts[0] - m).length < 0.75 * L0: pts.pop(0)
        pts = _leave_edge(start_edge, m, L0, pts, project, normal, to_world)
    if end_edge is not None:
        m = edge_mid(end_edge)
        while len(pts) > 2 and (pts[-1] - m).length < 0.75 * L1: pts.pop()
        pts = _leave_edge(end_edge, m, L1, pts[::-1], project, normal, to_world)[::-1]
    spans = plan(pts, width=width, split_angle=split_angle, count=count, segment_length=segment_length)
    secs = cross_sections(spans, width=width, normal=normal,
                          width_at=width_profile(width, L0, L1, size_method, sum(s['path'].length for s in spans)))
    if closed:
        if len(secs) < 4: raise StripError('closed strip too short: draw a bigger loop or use a smaller brush')
        if secs[-1][1].dot(secs[0][1]) < 0: raise StripError('closed strip would twist where it closes')
        secs = secs[:-1]
    left, right = rails(secs, project)
    n = len(secs)
    with mesh_ops.transaction(bme, 'PolyStrips stroke'):
        lv, rv = [], []
        for i, ((c, side, hw), pl, pr) in enumerate(zip(secs, left, right)):
            edge = start_edge if i == 0 else (end_edge if i == n - 1 else None)
            if edge is not None:
                a, b = _pair_for_section(edge, c, side, to_world)
            else:
                a = mesh_ops.create_vert(bme, to_local(pl))
                b = mesh_ops.create_vert(bme, to_local(pr))
            lv.append(a); rv.append(b)
        faces = []
        for i in range(n if closed else n - 1):
            j = (i + 1) % n
            f = mesh_ops.create_face(bme, [lv[i], rv[i], rv[j], lv[j]], covering_face='error')
            faces.append(f)
        _orient_like_neighbours(faces, normal, to_world)
        return {'faces': faces, 'left': lv, 'right': rv, 'width': width, 'count': len(faces), 'closed': closed}


def spacing_hint(edge, to_world):
    '''Length of the quads the edge's face continues (its edges leaving `edge`), or None.'''
    edge = mesh_ops.unwrap(edge)
    ls = []
    for f in edge.link_faces:
        for e in f.edges:
            if e is edge: continue
            if len(set(e.verts) & set(edge.verts)) == 1:
                ls.append((to_world(e.verts[0].co) - to_world(e.verts[1].co)).length)
    return sum(ls) / len(ls) if ls else None


def width_profile(width, L0, L1, size_method, length):
    '''
    Width along the strip (fraction 0..1). Attached ends keep their edge's length; SNAPPED
    interpolates linearly between the attached edges (uneven neighbours), otherwise the width
    eases from the edge's length to `width` over two of the larger widths (no sudden step at the end).
    '''
    if L0 is None and L1 is None: return None
    if size_method == 'SNAPPED':
        if L0 is not None and L1 is not None: return lambda f: L0 + (L1 - L0) * f
        L = L0 if L0 is not None else L1
        return lambda f: L
    # blend over twice the larger of the two widths (each end), at most half the strip
    b0 = min(0.5, 2 * max(width, L0) / length) if L0 is not None and length > 0 else 0.5
    b1 = min(0.5, 2 * max(width, L1) / length) if L1 is not None and length > 0 else 0.5
    ease = lambda t: t * t * (3 - 2 * t)
    def w(f):
        out = width
        if L0 is not None and f < b0: out = L0 + (out - L0) * ease(f / b0)
        if L1 is not None and f > 1 - b1: out = L1 + (out - L1) * ease((1 - f) / b1)
        return out
    return w


def _orient_like_neighbours(faces, normal, to_world):
    '''
    One orientation for the whole strip (its faces are consistent with each other): the same
    winding as attached existing faces across shared edges, otherwise facing away from the
    source (majority of the faces, so a twisting surface does not flip single faces).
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
            votes.append(l0.vert is l1.vert)                 # same direction: needs a flip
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
    if flip:
        for f in faces: f.normal_flip()
    for f in faces: f.normal_update()


def _longest_straight_run(chain, to_world, max_turn=50.0):
    '''The longest piece of the vertex chain without a turn sharper than `max_turn` degrees.'''
    ws = [Vector(to_world(v.co)) for v in chain]
    runs, cur = [], [0]
    for i in range(1, len(ws) - 1):
        cur.append(i)
        a, b = ws[i] - ws[i - 1], ws[i + 1] - ws[i]
        if a.length > 1e-12 and b.length > 1e-12 and math.degrees(a.angle(b)) > max_turn:
            runs.append(cur); cur = [i]
    cur.append(len(ws) - 1); runs.append(cur)
    best = max(runs, key=lambda r: sum((ws[b] - ws[a]).length for a, b in zip(r, r[1:])))
    return [chain[i] for i in best]


def alongside(bme, chain, *, width, side_hint, project, normal, to_world, to_local):
    '''
    A strip whose one side is the existing boundary chain `chain` (ordered BMVerts): every chain
    vertex gets a partner `width` away on the side of `side_hint` (a world point, e.g. the stroke's
    middle), in the surface tangent plane. Returns {'faces', 'new'}.
    '''
    if len(chain) < 2: raise StripError('alongside: needs at least two boundary vertices')
    # a chain that turns a corner (a strip's side, then the edge of the strip it meets): only the
    # longest straight run is followed; the strip meets the other edge at the corner (below)
    chain = _longest_straight_run(chain, to_world)
    ws = [Vector(to_world(v.co)) for v in chain]
    hint = Vector(side_hint)
    new_pts, sides = [], []
    prev = None
    for i, p in enumerate(ws):
        t = (ws[min(i + 1, len(ws) - 1)] - ws[max(i - 1, 0)])
        t.normalize()
        side = Vector(normal(p)).cross(t)
        if side.length < 1e-9: side = prev or t.orthogonal()
        side.normalize()
        if prev is None:
            if (hint - p).dot(side) < 0: side = -side
        elif side.dot(prev) < 0:
            side = -side
        prev = side
        q = project(p + side * width)
        new_pts.append(Vector(q) if q is not None else p + side * width)
        sides.append(side)
    # at a chain end where a boundary edge leaves toward the new side (the edge of the strip the chain
    # meets), the strip connects to that edge's other vertex instead of making a skewed extra corner
    meet = {}
    for i, j in ((0, 1), (len(chain) - 1, len(chain) - 2)):
        v, best = chain[i], None
        for e in v.link_edges:
            o = e.other_vert(v)
            if o is chain[j] or o in chain or len(e.link_faces) > 1: continue
            d = Vector(to_world(o.co)) - ws[i]
            if not (0.4 * width < d.length < 2.5 * width): continue
            s = d.normalized().dot(sides[i])
            if s > 0.7 and (best is None or s > best[0]): best = (s, o)
        if best: meet[i] = best[1]
    with mesh_ops.transaction(bme, 'PolyStrips alongside'):
        new = [meet.get(i) or mesh_ops.create_vert(bme, to_local(q)) for i, q in enumerate(new_pts)]
        faces = [mesh_ops.create_face(bme, [chain[i], chain[i + 1], new[i + 1], new[i]], covering_face='error')
                 for i in range(len(chain) - 1)]
        _orient_like_neighbours(faces, normal, to_world)
        return {'faces': faces, 'new': new}


# ----------------------------------------------------------------------------- existing strips

def order_faces(faces):
    '''Quads of a strip in chain order (any input order), or StripError if they are no chain.'''
    faces = [mesh_ops.unwrap(f) for f in faces]
    fset = set(faces)
    nbrs = {f: [g for e in f.edges for g in e.link_faces if g is not f and g in fset] for f in faces}
    if any(len(n) > 2 for n in nbrs.values()): raise StripError('strip: faces branch')
    ends = [f for f in faces if len(nbrs[f]) <= 1]
    start = ends[0] if ends else faces[0]
    order, prev = [start], None
    while len(order) < len(faces):
        nxt = next((g for g in nbrs[order[-1]] if g is not prev and g not in order), None)
        if nxt is None: raise StripError('strip: faces are not one chain')
        prev = order[-1]
        order.append(nxt)
    return order


def strip_rails(faces):
    '''
    Ordered rails of a chain of quads: (left verts, right verts), each of len(faces)+1, so that
    face i is (left[i], right[i], right[i+1], left[i+1]).
    '''
    faces = [mesh_ops.unwrap(f) for f in faces]
    if not faces or any(len(f.verts) != 4 for f in faces): raise StripError('strip: needs quads')
    faces = order_faces(faces)
    if len(faces) == 1:
        a, b, c, d = faces[0].verts
        return [a, d], [b, c]
    # shared edges between consecutive faces
    shared = []
    for f, g in zip(faces, faces[1:]):
        e = next((x for x in f.edges if x in g.edges), None)
        if e is None: raise StripError('strip: faces are not consecutive')
        shared.append(e)
    first = next(x for x in faces[0].edges if not (set(x.verts) & set(shared[0].verts)))
    last = next(x for x in faces[-1].edges if not (set(x.verts) & set(shared[-1].verts)))
    cross = [first] + shared + [last]
    left, right = [], []
    for e in cross:
        a, b = e.verts
        if left:
            # keep each rail on its side: a must be connected to the previous left vertex
            if not mesh_ops.edge_between(left[-1], a): a, b = b, a
        left.append(a); right.append(b)
    return left, right


def _attached(v, faces):
    return any(f not in faces for f in v.link_faces) or any(len(e.link_faces) == 0 for e in v.link_edges)


def rebuild(bme, faces, *, count=None, width=None, project, normal, to_world, to_local):
    '''
    Change the segment count and/or width of an existing strip (chain of quads).
    - count: only when the strip's sides are free (not connected to other geometry), as in RF4;
      the end edges stay where they are.
    - width: every cross section is reset to exactly `width` around its center (so uneven quads
      become even); vertices connected to other geometry keep their place.
    Returns {'faces', 'left', 'right'}.
    '''
    faces = order_faces(faces)
    fset = set(faces)
    left, right = strip_rails(faces)
    if count is not None and count != len(faces):
        inner = left[1:-1] + right[1:-1]
        if any(_attached(v, fset) for v in inner):
            raise StripError('the segment count can only change when the strip sides are not attached')
        if count < 1: raise StripError('count must be at least 1')
        lw = [Vector(to_world(v.co)) for v in left]
        rw = [Vector(to_world(v.co)) for v in right]
        centers = [(a + b) / 2 for a, b in zip(lw, rw)]
        widths = [(a - b).length for a, b in zip(lw, rw)]
        w = width if width is not None else sum(widths) / len(widths)
        path = Path(fit_curve(centers, w * 0.02))
        spans = [{'path': path, 'count': count}]
        secs = cross_sections(spans, width=w, normal=normal)
        lp, rp = rails(secs, project)
        # new rails on the same sides as the existing end edges
        if (lw[0] - rw[0]).dot(secs[0][1]) < 0:
            lp, rp = rp, lp
        with mesh_ops.transaction(bme, 'PolyStrips segment count'):
            ends = (left[0], right[0], left[-1], right[-1])
            mesh_ops.delete_faces(bme, faces, delete_loose_edges=True, delete_loose_verts=False)
            for v in inner:
                if v.is_valid: bme.verts.remove(v)
            mesh_ops.refresh_tables(bme)
            nl, nr = [ends[0]], [ends[1]]
            # keep the end edges' orientation consistent with the new sections
            for pl, pr in zip(lp[1:-1], rp[1:-1]):
                nl.append(mesh_ops.create_vert(bme, to_local(pl)))
                nr.append(mesh_ops.create_vert(bme, to_local(pr)))
            nl.append(ends[2]); nr.append(ends[3])
            new_faces = [mesh_ops.create_face(bme, [nl[i], nr[i], nr[i + 1], nl[i + 1]], covering_face='error')
                         for i in range(count)]
            _orient_like_neighbours(new_faces, normal, to_world)
            faces, left, right = new_faces, nl, nr
    if width is not None:
        for a, b in zip(left, right):
            wa, wb = Vector(to_world(a.co)), Vector(to_world(b.co))
            c = (wa + wb) / 2
            side = wa - wb
            if side.length < 1e-12: continue
            side.normalize()
            fa, fb = _attached(a, set(faces)), _attached(b, set(faces))
            if fa and fb: continue
            if fa:      # keep a, put b `width` away from it
                pb = project(wa - side * width); pa = None
            elif fb:
                pa = project(wb + side * width); pb = None
            else:
                pa, pb = project(c + side * width / 2), project(c - side * width / 2)
            if pa is not None: a.co = to_local(pa)
            if pb is not None: b.co = to_local(pb)
        for f in faces: f.normal_update()
    return {'faces': faces, 'left': left, 'right': right}


def ring_faces(faces):
    """The quads in ring order if they form one closed ring (each with exactly two neighbours in the
    set, across opposite edges), else None."""
    faces = [mesh_ops.unwrap(f) for f in faces]
    if len(faces) < 3 or any(len(f.verts) != 4 for f in faces): return None
    fset = set(faces)
    for f in faces:
        shared = [e for e in f.edges if any(g is not f and g in fset for g in e.link_faces)]
        if len(shared) != 2 or set(shared[0].verts) & set(shared[1].verts): return None
    try:
        order = order_faces(faces)
    except StripError:
        return None
    first, last = order[0], order[-1]
    return order if any(e in last.edges for e in first.edges) else None


def rebuild_ring(bme, faces, *, count=None, width=None, project, normal, to_world, to_local):
    """Segment count / width of a closed ring of quads (Build draws them with a closed stroke).
    Its centre line is drawn again as a closed strip (build(..., closed=True)), only when the ring
    is free (not connected to other geometry), as for open strips."""
    order = ring_faces(faces)
    if order is None: raise StripError('not a closed ring of quads')
    fset = set(order)
    if any(_attached(v, fset) for f in order for v in f.verts):
        raise StripError('the segment count can only change when the strip sides are not attached')
    n = len(order)
    shared = [next(e for e in order[i].edges if e in order[(i + 1) % n].edges) for i in range(n)]
    ends = [(Vector(to_world(e.verts[0].co)), Vector(to_world(e.verts[1].co))) for e in shared]
    centers = [(a + b) / 2 for a, b in ends]
    w = width if width is not None else sum((a - b).length for a, b in ends) / n
    cnt = max(4, count if count is not None else n)
    with mesh_ops.transaction(bme, 'PolyStrips ring'):
        verts = {v for f in order for v in f.verts}
        mesh_ops.delete_faces(bme, order, delete_loose_edges=True, delete_loose_verts=False)
        for v in verts:
            if v.is_valid: bme.verts.remove(v)
        mesh_ops.refresh_tables(bme)
        out = build(bme, centers, width=w, project=project, normal=normal, to_world=to_world, to_local=to_local,
                    count=cnt, closed=True)
    return out


def reshape(bme, faces, path_pieces, *, project, normal, to_world, to_local):
    '''
    Curve handles: move the strip so its center follows the given Bezier pieces (e.g. after a
    handle was dragged), keeping its segment count and width. Attached verts keep their place.
    '''
    faces = [mesh_ops.unwrap(f) for f in faces]
    left, right = strip_rails(faces)
    widths = [(Vector(to_world(a.co)) - Vector(to_world(b.co))).length for a, b in zip(left, right)]
    w = sum(widths) / len(widths)
    secs = cross_sections([{'path': Path(path_pieces), 'count': len(faces)}], width=w, normal=normal)
    lp, rp = rails(secs, project)
    fset = set(faces)
    for v, p in zip(left + right, lp + rp):
        if not _attached(v, fset): v.co = to_local(p)
    for f in faces: f.normal_update()
    return {'faces': faces}


def center_curve(faces, to_world, max_error=None):
    '''Bezier pieces through the strip's cross-section centers (its curve handles).'''
    left, right = strip_rails(faces)
    centers = [(Vector(to_world(a.co)) + Vector(to_world(b.co))) / 2 for a, b in zip(left, right)]
    w = sum((Vector(to_world(a.co)) - Vector(to_world(b.co))).length for a, b in zip(left, right)) / len(left)
    return fit_curve(centers, max_error if max_error is not None else w * 0.02)


# ----------------------------------------------------------------------------- quality

def quality(faces, *, to_world, normal):
    '''
    Quad quality of a strip: widths (cross-section lengths), spacing (center distances), aspect
    ratios, the smallest corner angle, the largest twist (angle between consecutive cross
    edges in the surface plane), and faces whose normal points into the source.
    '''
    left, right = strip_rails(faces)
    lw = [Vector(to_world(v.co)) for v in left]
    rw = [Vector(to_world(v.co)) for v in right]
    widths = [(a - b).length for a, b in zip(lw, rw)]
    centers = [(a + b) / 2 for a, b in zip(lw, rw)]
    spacing = [(b - a).length for a, b in zip(centers, centers[1:])]
    aspects = [s / ((widths[i] + widths[i + 1]) / 2) for i, s in enumerate(spacing)]
    min_angle = 180.0
    flipped = 0
    for f in faces:
        f = mesh_ops.unwrap(f)
        ws = [Vector(to_world(v.co)) for v in f.verts]
        n = len(ws)
        for i in range(n):
            a, b, c = ws[i - 1], ws[i], ws[(i + 1) % n]
            u, v = a - b, c - b
            if u.length > 1e-12 and v.length > 1e-12:
                min_angle = min(min_angle, math.degrees(u.angle(v)))
        fc = sum(ws, Vector((0, 0, 0))) / n
        fn = (ws[1] - ws[0]).cross(ws[2] - ws[0])
        if fn.dot(Vector(normal(fc))) < 0: flipped += 1
    twist = 0.0
    sides = [(a - b) for a, b in zip(lw, rw)]
    for s0, s1 in zip(sides, sides[1:]):
        if s0.length > 1e-12 and s1.length > 1e-12:
            twist = max(twist, math.degrees(s0.angle(s1)))
    mean = lambda xs: sum(xs) / len(xs) if xs else 0.0
    def cv(xs):
        m = mean(xs)
        return (math.sqrt(mean([(x - m) ** 2 for x in xs])) / m) if m else 0.0
    return {
        'count': len(faces), 'width_mean': mean(widths), 'width_cv': cv(widths),
        'width_min': min(widths), 'width_max': max(widths),
        'spacing_mean': mean(spacing), 'spacing_cv': cv(spacing),
        'aspect_min': min(aspects) if aspects else 0, 'aspect_max': max(aspects) if aspects else 0,
        'min_angle': min_angle, 'max_twist': twist, 'flipped': flipped,
    }
