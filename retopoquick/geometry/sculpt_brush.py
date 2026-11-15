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
Tweak brush core (M16): what the brush touches and how each mode moves it.

    candidates (screen radius around the brush)
      -> occlusion -> island -> selection -> boundary / corners -> seams -> sharps -> creases -> pins
      -> falloff (screen distance) x strength x pressure  = influence per vertex
      -> mode: GRAB / NUDGE / NUDGE_LOOPS / PINCH / MAGNIFY  (new world positions)
      -> guards: boundary slide, no collapse (edge length floor), no flipped faces
      -> surface: back onto the source keeping each vertex's offset from it

The order follows RF4's masking: whether a vertex may move at all (visibility, island,
selection, protected attributes, pins) is decided before how much (falloff, strength,
pressure). Falloff uses the screen distance, so the affected area is the circle drawn.

Coordinates: positions are world space; `View` converts world <-> region (pixels) for the
current 3D view; BMesh coordinates are only touched by the caller through to_local.
This module imports nothing from the add-on except mesh_ops / selection.
'''

import math

from mathutils import Vector

from . import mesh_ops

MODES = ('GRAB', 'NUDGE', 'NUDGE_LOOPS', 'PINCH', 'MAGNIFY')
BOUNDARY = ('EXCLUDE', 'SLIDE', 'INCLUDE')
SELECTED = ('EXCLUDE', 'ONLY', 'ALL')


# ----------------------------------------------------------------------------- settings

class Masking:
    def __init__(self, *, boundary='INCLUDE', selected='ALL', corners=True, seams=True, sharps=True,
                 creases=True, pinned=False, occluded=False, island=True):
        if boundary not in BOUNDARY: raise ValueError(boundary)
        if selected not in SELECTED: raise ValueError(selected)
        self.boundary, self.selected = boundary, selected
        self.corners, self.seams, self.sharps, self.creases = corners, seams, sharps, creases
        self.pinned, self.occluded, self.island = pinned, occluded, island


def falloff(t, exponent):
    '''Influence at normalised distance t (0 centre .. 1 rim): 1 - t^exponent (RF3's curve).'''
    if t >= 1.0: return 0.0
    if t <= 0.0: return 1.0
    return max(0.0, 1.0 - t ** max(exponent, 1e-4))


# ----------------------------------------------------------------------------- view

class View:
    '''World <-> region pixels for one 3D view (perspective or orthographic).'''
    def __init__(self, persp_matrix, width, height, view_origin, is_perspective):
        self.M = persp_matrix.copy()          # region_3d.perspective_matrix
        self.Mi = persp_matrix.inverted_safe()
        self.w, self.h = width, height
        self.origin = Vector(view_origin)     # eye (perspective) / any point (ortho)
        self.persp = is_perspective

    @classmethod
    def from_region(cls, region, r3d):
        vi = r3d.view_matrix.inverted()
        return cls(r3d.perspective_matrix, region.width, region.height, vi.translation, r3d.is_perspective)

    def project(self, p):
        v = self.M @ Vector((p[0], p[1], p[2], 1.0))
        if v.w <= 1e-12: return None
        return Vector(((v.x / v.w + 1) * 0.5 * self.w, (v.y / v.w + 1) * 0.5 * self.h))

    def unproject(self, xy, ref):
        '''Region point -> world point at the same view depth as `ref`.'''
        r = self.M @ Vector((ref[0], ref[1], ref[2], 1.0))
        if r.w <= 1e-12: return Vector(ref)
        z = r.z / r.w
        nx, ny = xy[0] / self.w * 2 - 1, xy[1] / self.h * 2 - 1
        q = self.Mi @ Vector((nx, ny, z, 1.0))
        return Vector((q.x / q.w, q.y / q.w, q.z / q.w))

    def pixel_size(self, p):
        '''World size of one pixel at the depth of p.'''
        xy = self.project(p)
        if xy is None: return 0.0
        return (self.unproject(xy + Vector((1, 0)), p) - self.unproject(xy, p)).length


# ----------------------------------------------------------------------------- vertex attributes

class Attributes:
    '''Read-only attribute access for masking (seams, sharp, creases, pins, boundaries, corners).'''
    def __init__(self, bme, pin_layer=None, corner_angle=135.0):
        self.pin = pin_layer
        self.vcrease = bme.verts.layers.float.get('crease_vert')
        self.ecrease = bme.edges.layers.float.get('crease_edge')
        self.corner_angle = corner_angle

    def boundary(self, v): return any(len(e.link_faces) == 1 for e in v.link_edges) or not v.link_faces

    def corner(self, v):
        '''A boundary vertex where the boundary turns (inner or outer corner).'''
        be = [e for e in v.link_edges if len(e.link_faces) == 1]
        if len(be) != 2: return len(be) > 2
        a, b = (e.other_vert(v).co - v.co for e in be)
        if a.length < 1e-12 or b.length < 1e-12: return False
        return math.degrees(a.angle(b)) < self.corner_angle

    def seam(self, v): return any(e.seam for e in v.link_edges)
    def sharp(self, v): return any(not e.smooth for e in v.link_edges)

    def creased(self, v):
        if self.vcrease is not None and v[self.vcrease] > 0: return True
        return self.ecrease is not None and any(e[self.ecrease] > 0 for e in v.link_edges)

    def pinned(self, v): return bool(self.pin is not None and v[self.pin])


def islands(bme):
    '''Component id per vertex (edge connectivity).'''
    comp = {}
    cid = 0
    for v0 in bme.verts:
        if v0 in comp: continue
        stack = [v0]
        comp[v0] = cid
        while stack:
            v = stack.pop()
            for e in v.link_edges:
                w = e.other_vert(v)
                if w not in comp:
                    comp[w] = cid; stack.append(w)
        cid += 1
    return comp


def mask(candidates, masking, attrs, *, visible=None, island_of=None, island=None):
    '''
    candidates: [(vert, normalised screen distance t)] -> [(vert, t, slide)]: the vertices the
    brush may move (slide = boundary vertex that may only slide along its boundary).
    '''
    out = []
    for v, t in candidates:
        if not masking.occluded and visible is not None and not visible(v): continue
        if masking.island and island is not None and island_of is not None and island_of.get(v) != island: continue
        if masking.selected == 'EXCLUDE' and v.select: continue
        if masking.selected == 'ONLY' and not v.select: continue
        slide = False
        if attrs.boundary(v):
            if masking.boundary == 'EXCLUDE': continue
            if not masking.corners and attrs.corner(v): continue
            slide = masking.boundary == 'SLIDE'
        if not masking.seams and attrs.seam(v): continue
        if not masking.sharps and attrs.sharp(v): continue
        if not masking.creases and attrs.creased(v): continue
        if not masking.pinned and attrs.pinned(v): continue
        out.append((v, t, slide))
    return out


def influences(masked, *, falloff_exp, strength, pressure=1.0):
    p = max(0.0, min(1.0, pressure if pressure is not None else 1.0))
    return {v: falloff(t, falloff_exp) * strength * p for v, t, _ in masked}


# ----------------------------------------------------------------------------- loops (Nudge Loops)

def ring_step(v, direction, to_world):
    '''The edge from v whose world direction is the most aligned with `direction` (sign kept).'''
    best = None
    pv = to_world(v.co)
    for e in v.link_edges:
        d = to_world(e.other_vert(v).co) - pv
        if d.length < 1e-12: continue
        s = d.normalized().dot(direction)
        if best is None or abs(s) > abs(best[0]): best = (s, e, d.normalized())
    return best


def loops_through(verts, direction, to_world, *, max_len=100000):
    '''
    Edge loops crossing the drag: for each brushed vertex the loop that runs ACROSS the drag
    direction (topology-derived: the edge most perpendicular to the drag, continued straight
    through quads; stops at poles, boundaries and n-gons). Returns {vert: loop id} and loops.
    '''
    from .selection import edge_loop
    loop_of, loops = {}, []
    for v in verts:
        if v in loop_of: continue
        pv = to_world(v.co)
        best = None
        for e in v.link_edges:
            d = to_world(e.other_vert(v).co) - pv
            if d.length < 1e-12: continue
            s = abs(d.normalized().dot(direction))
            if best is None or s < best[0]: best = (s, e)
        if best is None: continue
        try:
            edges, _closed = edge_loop(best[1])
        except Exception:
            edges = [best[1]]
        lv = []
        seen = set()
        for e in edges[:max_len]:
            for w in e.verts:
                if w not in seen: seen.add(w); lv.append(w)
        k = len(loops)
        loops.append(lv)
        for w in lv: loop_of.setdefault(w, k)
    return loop_of, loops


# ----------------------------------------------------------------------------- modes

class Stroke:
    '''
    One brush stroke (press .. release). Positions are cached world positions; `apply` returns
    new world positions for the moved vertices (the caller writes them through to_local).
    Movement is driven by the mouse displacement, not by the number of events, so the same
    gesture gives the same result at any frame rate (GRAB: from the press position; NUDGE /
    LOOPS: the sum of the steps equals the drag; PINCH / MAGNIFY: proportional to the distance
    the brush travelled).
    '''
    def __init__(self, mode, view, *, to_world, radius_px, falloff_exp, strength, project=None,
                 normal=None, surface=None, min_edge_ratio=0.25):
        if mode not in MODES: raise ValueError(mode)
        self.mode, self.view, self.to_world = mode, view, to_world
        self.radius_px, self.falloff_exp, self.strength = radius_px, falloff_exp, strength
        self.project, self.normal = project, normal
        # surface(p) -> (location, normal) or None: ONE source query per point (profiled: two
        # separate nearest queries per moved vertex were a large part of a brush step)
        if surface is None and project is not None:
            def surface(p):
                q = project(p)
                if q is None: return None
                n = normal(Vector(q)) if normal else None
                return Vector(q), (Vector(n) if n is not None else None)
        self.surface = surface
        self.min_edge_ratio = min_edge_ratio
        self.start = {}            # vert -> world position at stroke start (cancel / grab / guards)
        self.offset = {}           # vert -> signed distance from the surface at stroke start
        self.nrm = {}              # vert -> surface normal at stroke start (guards: no queries)
        self.grab = None           # GRAB: [(vert, xy0, weight, slide)]
        self.travel = 0.0

    def remember(self, verts):
        for v in verts:
            if v in self.start: continue
            p = Vector(self.to_world(v.co))
            self.start[v] = p
            if self.surface:
                r = self.surface(p)
                if r is not None and r[1] is not None:
                    q, n = r
                    self.offset[v] = (p - q).dot(n)
                    self.nrm[v] = n
                else:
                    self.offset[v] = 0.0

    def begin_grab(self, masked, weights):
        self.remember([v for v, _, _ in masked])
        self.grab = [(v, self.view.project(self.start[v]), weights[v], slide) for v, _, slide in masked]

    def _surface(self, v, p):
        if not self.surface: return p
        r = self.surface(p)
        if r is None: return p
        q, n = r
        off = self.offset.get(v, 0.0)
        return q + (n * off if (n is not None and off) else Vector((0, 0, 0)))

    def apply(self, *, mouse0, mouse1, center_world=None, masked=None, weights=None, loops=None):
        '''
        New world positions for this event. mouse0 / mouse1: previous / current mouse (region
        px); GRAB uses mouse1 - press position (mouse0 = press). Returns {vert: world pos}.
        '''
        out = {}
        d2 = Vector(mouse1) - Vector(mouse0)
        if self.mode == 'GRAB':
            for v, xy0, w, slide in self.grab or []:
                if xy0 is None or w <= 0: continue
                out[v] = self.view.unproject(xy0 + d2 * w, self.start[v])
        elif self.mode == 'NUDGE':
            for v, w in weights.items():
                if w <= 0: continue
                p = Vector(self.to_world(v.co))
                xy = self.view.project(p)
                if xy is None: continue
                out[v] = self.view.unproject(xy + d2 * w, p)
        elif self.mode == 'NUDGE_LOOPS':
            if d2.length < 1e-9 or center_world is None: return out
            c = Vector(center_world)
            dw = self.view.unproject(self.view.project(c) + d2, c) - c        # the drag, in world
            if dw.length < 1e-12: return out
            loop_of, lv = loops
            wl = {}
            for v, w in weights.items():
                k = loop_of.get(v)
                if k is not None: wl[k] = max(wl.get(k, 0.0), w)
            dirn = dw.normalized()
            for k, w in wl.items():
                # every vertex of the loop slides along its own ring edge (topology direction),
                # the edge whose direction is closest to the drag at that vertex
                for v in lv[k]:
                    st = ring_step(v, dirn, self.to_world)
                    if st is None: continue
                    s, e, d = st
                    d = d if s >= 0 else -d
                    along = max(0.0, d.dot(dw))
                    p = Vector(self.to_world(v.co))
                    elen = (Vector(self.to_world(e.other_vert(v).co)) - p).length
                    out[v] = p + d * min(along * w, elen * 0.45)
        else:
            if center_world is None: return out
            c = Vector(center_world)
            rc = self.surface(c) if self.surface else None
            n = rc[1] if rc is not None else None
            travel = d2.length
            self.travel += travel
            if travel <= 0: return out
            rate = min(0.25, 2.0 * travel / max(self.radius_px, 1.0))     # per pixel of brush travel
            sign = 1.0 if self.mode == 'PINCH' else -1.0
            px = self.view.pixel_size(c)
            r_world = self.radius_px * px
            for v, w in weights.items():
                if w <= 0: continue
                p = Vector(self.to_world(v.co))
                to_c = c - p
                if n is not None: to_c = to_c - n * n.dot(to_c)            # in the surface tangent plane
                dist = to_c.length
                if dist < 1e-12: continue
                step = to_c * (sign * rate * w)
                if sign < 0 and (dist + step.length) > r_world:               # magnify stays inside the brush
                    step = step.normalized() * max(0.0, r_world - dist) if dist < r_world else step * 0
                if sign > 0 and step.length > dist * 0.5:                     # pinch never passes the centre
                    step = step.normalized() * dist * 0.5
                out[v] = p + step
        # back onto the surface (keeping each vertex's offset) and remember start positions
        self.remember(out.keys())
        return {v: self._surface(v, p) for v, p in out.items()}

    # --- guards ------------------------------------------------------------------------

    def guard(self, moves, *, slides=None, boundary_chain=None, surface_normal=None):
        '''
        Drop / shorten moves that would: leave a boundary (slide mode), shrink an edge below
        min_edge_ratio of its stroke-start length (collapse), or fold / flip a face. The face
        test uses the surface normals cached at the stroke start (`surface_normal` overrides,
        for tests); no source queries happen here. Returns the safe moves.
        '''
        safe = dict(moves)
        if slides:
            for v in list(safe):
                if v in slides and boundary_chain is not None:
                    safe[v] = _closest_on_chain(safe[v], boundary_chain.get(v, []))
        cur = {}
        def P(v):
            p = cur.get(v)
            if p is None:
                p = cur[v] = Vector(self.to_world(v.co))
            return p
        for v in list(safe):
            p_new = safe[v]
            sv = self.start.get(v) or P(v)
            for e in v.link_edges:
                w = e.other_vert(v)
                pw = safe.get(w) or P(w)
                l0 = ((self.start.get(w) or P(w)) - sv).length
                if l0 > 0 and (pw - p_new).length < l0 * self.min_edge_ratio:
                    safe.pop(v, None)
                    break
        for v in list(safe):
            for f in v.link_faces:
                if surface_normal is not None:
                    sn = surface_normal
                else:
                    ns = [self.nrm[w] for w in f.verts if w in self.nrm]
                    sn = (sum(ns, Vector()) / len(ns)) if ns else f.normal
                if not _face_ok(f, safe, P, sn):
                    safe.pop(v, None)
                    break
        return safe


def _face_ok(f, moves, pos, surface_normal):
    '''
    The face keeps its shape class after the moves: no corner turns the other way (a convex
    corner becoming reflex means the face folded or twisted), no collapse. Corner turns are
    measured about the surface normal. pos(v): current world position of a vertex.
    '''
    old = [pos(v) for v in f.verts]
    new = [moves.get(v, o) for v, o in zip(f.verts, old)]
    c = sum(new, Vector()) / len(new)
    s = Vector(surface_normal(c)) if callable(surface_normal) else Vector(surface_normal)
    def turns(ps):
        m = len(ps)
        return [s.dot((ps[(i + 1) % m] - ps[i]).cross(ps[i - 1] - ps[i])) for i in range(m)]
    t0, t1 = turns(old), turns(new)
    scale = max((a - b).length for a, b in zip(old, old[1:] + old[:1])) ** 2 or 1.0
    # area orientation about the surface normal (twice the signed area): must stay positive
    area = lambda ps: sum(s.dot(ps[k].cross(ps[(k + 1) % len(ps)])) for k in range(len(ps)))
    if area(old) > 0 and area(new) <= 1e-9 * scale: return False         # flipped / collapsed
    # a concave quad (one reflex corner) is a valid face: only more reflex corners than the face
    # can have without folding (bow-tie, twisted) are refused
    reflex = lambda ts: sum(1 for t in ts if t <= 1e-6 * scale)
    allowed = 1 if len(new) == 4 else max(0, len(new) - 3)
    return reflex(t1) <= max(reflex(t0), allowed)


def boundary_chains(verts, to_world, depth=3):
    '''For boundary vertices: the nearby boundary polyline they may slide along.'''
    out = {}
    for v in verts:
        chain = [v]
        for side in (0, 1):
            prev, cur = None, v
            for _ in range(depth):
                be = [e for e in cur.link_edges if len(e.link_faces) == 1 and e.other_vert(cur) is not prev]
                if not be: break
                e = be[min(side, len(be) - 1)] if prev is None else be[0]
                prev, cur = cur, e.other_vert(cur)
                if side == 0: chain.append(cur)
                else: chain.insert(0, cur)
        out[v] = [Vector(to_world(w.co)) for w in chain]
    return out


def _closest_on_chain(p, chain):
    if len(chain) < 2: return p
    best = None
    for a, b in zip(chain, chain[1:]):
        ab = b - a
        t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
        q = a + ab * t
        d = (q - p).length
        if best is None or d < best[0]: best = (d, q)
    return best[1]


def validate_region(faces, to_world):
    '''Light check of the faces a stroke touched: no collapsed faces, no coincident verts.'''
    problems = []
    faces = [f for f in faces if f.is_valid]
    loops = [[Vector(to_world(v.co)) for v in f.verts] for f in faces]
    # thresholds relative to the region's own edge length: the mesh is in real units (no unit-box
    # scaling since phase 3), and points that land on each other keep a little floating-point noise
    lens = [(a - b).length for ps in loops for a, b in zip(ps, ps[1:] + ps[:1])]
    avg = (sum(lens) / len(lens)) if lens else 1.0
    tol_len, tol_area = max(1e-9, avg * 1e-5), max(1e-12, (avg * 1e-5) ** 2)
    for f, ps in zip(faces, loops):
        for a, b in zip(ps, ps[1:] + ps[:1]):
            if (a - b).length < tol_len:
                problems.append(f'face {f.index}: zero-length edge'); break
        c = sum(ps, Vector()) / len(ps)
        n = Vector((0, 0, 0))
        for a, b in zip(ps, ps[1:] + ps[:1]): n += (a - c).cross(b - c)
        if n.length < tol_area: problems.append(f'face {f.index}: no area')
    return problems
