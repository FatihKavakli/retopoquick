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
Shared Curve Handle System (M19): control points and handles over a topology path, used by every
RetopoFlow tool (through rf/rf_curvehandles.py) and by Edit as Curve outside RetopoFlow.

    selection --adapter--> CurvePath (ordered path points + which mesh vertices follow them)
              --> CurveHandleSet (control points: AUTO / VECTOR / CORNER handles, piecewise cubic Bezier)
              --> edit (move point / handle, set type, insert, remove, scale)
              --> deformation: every vertex moves by (curve now - curve at creation) at its parameter
              --> caller: surface snap (offset kept), to_local (mirror clamp), validation, commit

The deformation is a displacement field: with no edit nothing moves (no fake handles), detail
between control points is kept, and the topology is never changed (positions only). A set is bound
to the exact vertices it was built from (element hashes + counts): `stale()` tells when the mesh
changed under it (undo, a tool's topology change, ...) so it is rebuilt instead of editing reused
elements. World space throughout (non-uniform object scale is the caller's to_world / to_local).
Imports only helper_ops (paths, corners) from the add-on.
'''

import math

from mathutils import Vector

from . import helper_ops

AUTO, VECTOR, CORNER = 'AUTO', 'VECTOR', 'CORNER'
KINDS = (AUTO, VECTOR, CORNER)
EPS = 1e-12


class CurveError(ValueError):
    pass


# ----------------------------------------------------------------------------- control points

class Control:
    '''A control point. h_in / h_out: handle offsets from pos (None for AUTO: derived).'''
    __slots__ = ('pos', 'kind', 'h_in', 'h_out', 'scale', 'index')

    def __init__(self, pos, kind, index):
        self.pos = Vector(pos)
        self.kind = kind
        self.h_in = self.h_out = None
        self.scale = 1.0
        self.index = index                    # path point index it was created at (-1: inserted)

    def copy(self):
        c = Control(self.pos, self.kind, self.index)
        c.h_in = self.h_in.copy() if self.h_in is not None else None
        c.h_out = self.h_out.copy() if self.h_out is not None else None
        c.scale = self.scale
        return c


def _bezier(p0, p1, p2, p3, t):
    u = 1.0 - t
    return p0 * (u * u * u) + p1 * (3 * u * u * t) + p2 * (3 * u * t * t) + p3 * (t * t * t)


# ----------------------------------------------------------------------------- path

class CurvePath:
    '''
    The topology a handle set controls: ordered path points (world) and, for every mesh vertex
    that follows the path, how it follows: [(vert, [(path index, weight)], side offset)].
    side offset (face strips): the vertex's offset from its path point, scaled by the width.
    '''
    def __init__(self, kind, points, closed, followers, *, elements, corners=()):
        self.kind = kind                      # 'EDGES' | 'FACE_STRIP' | 'PATCH'
        self.points = [Vector(p) for p in points]
        self.closed = closed
        self.followers = followers
        self.elements = elements              # the BMesh elements it was built from (staleness)
        self.corners = set(corners)
        self.key = tuple(hash(e) for e in elements)

    def stale(self):
        return any(not e.is_valid for e in self.elements) or tuple(hash(e) for e in self.elements) != self.key


# ----------------------------------------------------------------------------- handle set

class CurveHandleSet:
    def __init__(self, path, *, spacing=4):
        n = len(path.points)
        if n < 2 or (path.closed and n < 3): raise CurveError('a path needs at least two points')
        total = sum((b - a).length for a, b in zip(path.points, path.points[1:] + (path.points[:1] if path.closed else [])))
        if total < 1e-9: raise CurveError('zero-length path')
        self.path = path
        idx = set(path.corners)
        if not path.closed: idx |= {0, n - 1}
        step = max(1, int(spacing))
        idx |= set(range(0, n, step))
        if path.closed and len(idx) < 3: idx |= {0, n // 3, (2 * n) // 3}
        idx = sorted(i for i in idx if 0 <= i < n)
        self.ctrl = []
        for i in idx:
            end = not path.closed and i in (0, n - 1)
            kind = CORNER if (i in path.corners and not end) else AUTO
            self.ctrl.append(Control(path.points[i], kind, i))
        for c in self.ctrl:
            if c.kind == CORNER:                                  # straight (vector) handles at corners
                hi, ho = self._auto_handles(self.ctrl.index(c), straight=True)
                c.h_in, c.h_out = hi - c.pos, ho - c.pos
        self._param_points()
        self.base = [self.eval_param(*pr) for pr in self.params]
        self.version = 0

    # --- parameters --------------------------------------------------------------------------
    def _param_points(self):
        '''(segment, t) of every path point: arc-length fraction between its two control points.'''
        P, n = self.path.points, len(self.path.points)
        cidx = [c.index for c in self.ctrl]
        self.params = [None] * n
        segs = len(self.ctrl) if self.path.closed else len(self.ctrl) - 1
        for s in range(segs):
            a, b = cidx[s], cidx[(s + 1) % len(cidx)]
            span = [(a + k) % n for k in range(((b - a) % n or n) + 1)] if self.path.closed else list(range(a, b + 1))
            ls = [0.0]
            for p, q in zip(span, span[1:]): ls.append(ls[-1] + (P[q] - P[p]).length)
            tot = ls[-1] or 1.0
            for j, k in enumerate(span):
                if self.params[k] is None or j < len(span) - 1:
                    self.params[k] = (s, ls[j] / tot)
        if not self.path.closed: self.params[n - 1] = (segs - 1, 1.0)

    def segments(self):
        return len(self.ctrl) if self.path.closed else len(self.ctrl) - 1

    # --- handles -----------------------------------------------------------------------------
    def _nbr(self, k, d):
        m = len(self.ctrl)
        j = k + d
        if self.path.closed: return self.ctrl[j % m]
        return self.ctrl[j] if 0 <= j < m else None

    def _auto_handles(self, k, straight=False):
        c = self.ctrl[k]
        prv, nxt = self._nbr(k, -1), self._nbr(k, +1)
        d_in = (c.pos - prv.pos).length if prv else 0.0
        d_out = (nxt.pos - c.pos).length if nxt else 0.0
        if straight:
            hi = c.pos + (prv.pos - c.pos) / 3 if prv else c.pos.copy()
            ho = c.pos + (nxt.pos - c.pos) / 3 if nxt else c.pos.copy()
            return hi, ho
        if prv and nxt: T = nxt.pos - prv.pos
        elif nxt: T = nxt.pos - c.pos
        else: T = c.pos - prv.pos
        if T.length < EPS: return c.pos.copy(), c.pos.copy()
        T.normalize()
        return c.pos - T * (d_in / 3), c.pos + T * (d_out / 3)

    def handles(self, k):
        '''(in tip, out tip) world positions of control point k.'''
        c = self.ctrl[k]
        if c.kind == AUTO: return self._auto_handles(k)
        return c.pos + c.h_in, c.pos + c.h_out

    def eval_param(self, s, t):
        a, b = s, (s + 1) % len(self.ctrl)
        _, ho = self.handles(a)
        hi, _ = self.handles(b)
        return _bezier(self.ctrl[a].pos, ho, hi, self.ctrl[b].pos, t)

    def scale_param(self, s, t):
        a, b = self.ctrl[s], self.ctrl[(s + 1) % len(self.ctrl)]
        return a.scale + (b.scale - a.scale) * t

    def sample(self, per_segment=12):
        '''Polyline of the curve (drawing).'''
        out = []
        for s in range(self.segments()):
            out.extend(self.eval_param(s, k / per_segment) for k in range(per_segment))
        if not self.path.closed: out.append(self.ctrl[-1].pos.copy())
        return out

    # --- edits (each bumps the version; the caller snapshots for cancel / undo) -------------
    def snapshot(self):
        return ([c.copy() for c in self.ctrl], list(self.params), list(self.base))

    def restore(self, snap):
        ctrl, params, base = snap
        self.ctrl = [c.copy() for c in ctrl]
        self.params, self.base = list(params), list(base)
        self.version += 1

    def move_point(self, k, pos):
        self.ctrl[k].pos = Vector(pos)
        self.version += 1

    def move_handle(self, k, side, tip):
        '''Drag a handle tip ('in' / 'out'). An AUTO point becomes VECTOR (aligned) first.'''
        c = self.ctrl[k]
        if c.kind == AUTO: self.set_kind(k, VECTOR)
        off = Vector(tip) - c.pos
        if c.kind == VECTOR:
            other = c.h_in if side == 'out' else c.h_out
            ln = other.length
            if off.length > EPS:
                other_new = -off.normalized() * ln
                if side == 'out': c.h_out, c.h_in = off, other_new
                else: c.h_in, c.h_out = off, other_new
        else:
            if side == 'out': c.h_out = off
            else: c.h_in = off
        self.version += 1

    def set_kind(self, k, kind):
        '''
        Switch a control point's handle type, changing the curve as little as possible:
        AUTO -> VECTOR / CORNER keeps the current handles (no change); VECTOR -> CORNER keeps them
        (no change); CORNER -> VECTOR aligns them (average direction); -> AUTO recomputes them.
        Only this point's handles change.
        '''
        if kind not in KINDS: raise CurveError(f'unknown handle type {kind}')
        c = self.ctrl[k]
        if c.kind == kind: return
        hi, ho = self.handles(k)
        if kind == AUTO:
            c.h_in = c.h_out = None
        elif c.kind == AUTO or kind == CORNER:
            c.h_in, c.h_out = hi - c.pos, ho - c.pos
        else:                                              # CORNER -> VECTOR: align
            d = (ho - c.pos).normalized() - (hi - c.pos).normalized()
            if d.length < EPS: d = (ho - hi)
            d.normalize()
            c.h_in, c.h_out = -d * (hi - c.pos).length, d * (ho - c.pos).length
        c.kind = kind
        self.version += 1

    def insert(self, s, t):
        '''
        Insert a control point on segment s at t (de Casteljau split): the curve is unchanged. The
        new point and its two neighbours keep the split handles (neighbours that were AUTO become
        VECTOR so their handles stay exactly where the split put them).
        '''
        if not (0.0 < t < 1.0): raise CurveError('insert inside a segment')
        a, b = s, (s + 1) % len(self.ctrl)
        p0, p3 = self.ctrl[a].pos, self.ctrl[b].pos
        _, p1 = self.handles(a)
        p2, _ = self.handles(b)
        q0, q1, q2 = p0.lerp(p1, t), p1.lerp(p2, t), p2.lerp(p3, t)
        r0, r1 = q0.lerp(q1, t), q1.lerp(q2, t)
        m = r0.lerp(r1, t)
        for k, keep_in in ((a, True), (b, False)):
            ck = self.ctrl[k]
            hi, ho = self.handles(k)
            if ck.kind == AUTO: ck.kind = VECTOR
            ck.h_in, ck.h_out = hi - ck.pos, ho - ck.pos
        self.ctrl[a].h_out = q0 - p0
        self.ctrl[b].h_in = q2 - p3
        new = Control(m, VECTOR, -1)
        new.h_in, new.h_out = r0 - m, r1 - m
        new.scale = self.scale_param(s, t)
        self.ctrl.insert(s + 1, new)
        # remap the path points of segment s
        params = []
        for (ss, tt) in self.params:
            if ss < s: params.append((ss, tt))
            elif ss > s: params.append((ss + 1, tt))
            elif tt < t: params.append((s, tt / t))
            else: params.append((s + 1, (tt - t) / (1 - t)))
        self.params = params
        self.version += 1
        return s + 1

    def remove(self, k):
        '''
        Remove an interior control point: its two segments become one (parameters by arc length);
        the neighbours keep their handle types. Endpoints of open paths cannot be removed.
        '''
        m = len(self.ctrl)
        if not self.path.closed and k in (0, m - 1): raise CurveError('the ends of an open path stay')
        if m <= (3 if self.path.closed else 2): raise CurveError('too few control points left')
        s0, s1 = (k - 1) % m, k
        l0 = sum((self.eval_param(s0, (j + 1) / 8) - self.eval_param(s0, j / 8)).length for j in range(8))
        l1 = sum((self.eval_param(s1, (j + 1) / 8) - self.eval_param(s1, j / 8)).length for j in range(8))
        f = l0 / (l0 + l1) if l0 + l1 > EPS else 0.5
        del self.ctrl[k]
        params = []
        for (ss, tt) in self.params:
            if ss == s0: params.append((s0 if s0 < k else s0 - 1, tt * f))
            elif ss == s1: params.append((s0 if s0 < k else s0 - 1, f + tt * (1 - f)))
            elif ss > k: params.append((ss - 1, tt))
            else: params.append((ss, tt))
        self.params = params
        self.version += 1

    def scale_point(self, k, factor):
        self.ctrl[k].scale = max(0.05, self.ctrl[k].scale * factor)
        self.version += 1

    def nearest_segment(self, p, per_segment=16):
        '''(segment, t, distance) of the curve point nearest to p (world).'''
        best = None
        for s in range(self.segments()):
            for j in range(per_segment + 1):
                t = j / per_segment
                d = (self.eval_param(s, t) - p).length
                if best is None or d < best[2]: best = (s, t, d)
        return best

    # --- deformation -------------------------------------------------------------------------
    def displacements(self):
        return [self.eval_param(*pr) - b for pr, b in zip(self.params, self.base)]


def apply(handle_set, start, *, surface=None, offsets=None):
    '''
    New world positions of the followers: start position + displacement (+ the scaled side offset
    for face strips), then back onto the surface keeping each vertex's offset from it.
    start: {vert: world position at creation}; offsets: {vert: signed distance from the surface}.
    '''
    hs = handle_set
    disp = hs.displacements()
    out = {}
    for v, weights, side in hs.path.followers:
        d = Vector()
        for i, w in weights: d += disp[i] * w
        p = start[v] + d
        if side is not None:
            i0 = weights[0][0]
            sc = hs.scale_param(*hs.params[i0])
            p += side * (sc - 1.0)
        if surface is not None:
            r = surface(p)
            if r is not None:
                loc, n = Vector(r[0]), Vector(r[1])
                if n.length > EPS: n.normalize()
                p = loc + n * (offsets.get(v, 0.0) if offsets else 0.0)
        out[v] = p
    return out


# ----------------------------------------------------------------------------- adapters (selection -> paths)

def _edge_path(verts, closed, to_world, corners):
    pts = [Vector(to_world(v.co)) for v in verts]
    edges = [e for a, b in zip(verts, verts[1:] + (verts[:1] if closed else [])) for e in a.link_edges if e.other_vert(a) is b]
    return CurvePath('EDGES', pts, closed, [(v, [(i, 1.0)], None) for i, v in enumerate(verts)],
                     elements=list(verts) + edges, corners=corners)


def _face_strip(faces):
    '''Ordered faces of a strip (each face shares an edge with at most two others), or None.'''
    fs = set(faces)
    nbr = {f: [g for e in f.edges for g in e.link_faces if g is not f and g in fs] for f in faces}
    if any(len(set(n)) > 2 for n in nbr.values()): return None
    ends = [f for f, n in nbr.items() if len(set(n)) <= 1]
    closed = not ends
    start = ends[0] if ends else faces[0]
    order, prev, cur = [start], None, start
    while True:
        nxt = [g for g in set(nbr[cur]) if g is not prev]
        if not nxt: break
        g = nxt[0]
        if g is start: break
        order.append(g); prev, cur = cur, g
    if len(order) != len(fs): return None
    return order, closed


def _region_components(faces):
    '''Connected components, in the order of `faces` (deterministic: Apply rebuilds the same paths).'''
    fs, out = set(faces), []
    for f0 in faces:
        if f0 not in fs: continue
        fs.discard(f0)
        comp, stack = [f0], [f0]
        while stack:
            f = stack.pop()
            for e in f.edges:
                for g in e.link_faces:
                    if g in fs: fs.discard(g); comp.append(g); stack.append(g)
        out.append(comp)
    return out


def paths_from_selection(bm, to_world, *, corner_angle=45.0):
    '''
    The paths the current selection represents (RF4 Curve Handles):
      a continuous path of edges         -> handles along the edges (split at branches)
      a continuous strip of faces        -> handles at the face centres (width = face scale)
      a connected patch of faces         -> handles around its perimeter; the inside follows
    Anything else (single vertices, ambiguous regions) gives no path.
    '''
    out = []
    faces = [f for f in bm.faces if f.select and f.is_valid]
    if faces:
        for comp in _region_components(faces):
            strip = _face_strip(comp) if len(comp) >= 2 else None
            if strip and all(len(f.verts) == 4 for f in comp):
                order, closed = strip
                cs = [f.calc_center_median() for f in order]
                pts = [Vector(to_world(c)) for c in cs]
                fol = {}
                for i, f in enumerate(order):
                    for v in f.verts: fol.setdefault(v, []).append(i)
                followers = []
                m = len(pts)
                def tangent(i):
                    a = pts[(i - 1) % m] if (closed or i > 0) else pts[i]
                    b = pts[(i + 1) % m] if (closed or i < m - 1) else pts[i]
                    t = b - a
                    return t.normalized() if t.length > EPS else Vector()
                for v, idxs in fol.items():
                    w = 1.0 / len(idxs)
                    centre = sum((pts[i] for i in idxs), Vector()) / len(idxs)
                    off = Vector(to_world(v.co)) - centre
                    T = sum((tangent(i) for i in idxs), Vector())
                    if T.length > EPS:
                        T.normalize()
                        off -= T * off.dot(T)          # the width is across the strip, not along it
                    followers.append((v, [(i, w) for i in idxs], off))
                verts = [v for f in order for v in f.verts]
                out.append(CurvePath('FACE_STRIP', pts, closed, followers, elements=list(order) + list(dict.fromkeys(verts))))
                continue
            # a patch: the perimeter as a closed loop, the inside interpolated
            fs = set(comp)
            bedges = [e for f in comp for e in f.edges if sum(1 for g in e.link_faces if g in fs) == 1]
            loops = [(p, c) for p, c in helper_ops.edge_paths(bedges) if c]
            if len(loops) != 1 or sum(len(p) for p, _ in helper_ops.edge_paths(bedges)) != len(loops[0][0]):
                continue                                               # holes / pinched: ambiguous
            loop = loops[0][0]
            pts = [Vector(to_world(v.co)) for v in loop]
            corners = helper_ops.corners(loop, True, to_world, angle=corner_angle, sharp=False)
            followers = [(v, [(i, 1.0)], None) for i, v in enumerate(loop)]
            lset = set(loop)
            inner = [v for v in dict.fromkeys(v for f in comp for v in f.verts) if v not in lset]
            for v in inner:
                p = Vector(to_world(v.co))
                ws = [1.0 / max((p - q).length_squared, 1e-12) for q in pts]
                tot = sum(ws)
                followers.append((v, [(i, w / tot) for i, w in enumerate(ws)], None))
            out.append(CurvePath('PATCH', pts, True, followers, elements=list(comp) + loop + inner, corners=corners))
        return out
    edges = [e for e in bm.edges if e.select and e.is_valid]
    for verts, closed in helper_ops.edge_paths(edges):
        if len(verts) < (3 if closed else 2): continue
        corners = helper_ops.corners(verts, closed, to_world, angle=corner_angle, sharp=True)
        out.append(_edge_path(verts, closed, to_world, corners))
    return out
