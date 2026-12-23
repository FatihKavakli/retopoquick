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
Elbow of the Anatomical Topology tool: a sleeve of quads around a bent limb.

    Elbow    what the widget edits, as plain data
    guess    limb frame -> Elbow with sizes that fit the limb
    build    Elbow + surface -> Sleeve (points and faces for the patch solver, and what is wrong with them)

Rings run across the limb. The extra loops exist on one side only: there every column has `extra`
edges more, and 3-to-1 quad patterns on the medial and lateral side take them back. The end rings
always have `segments` vertices, so the extra loops never reach the neighbouring topology.
State and surface are in the same space.
'''

import math
from dataclasses import dataclass

import numpy as np
from mathutils import Vector

from .anatomy import FOLDED, bend
from .contour_ops import slice_loops
from .guide_curve import Station, across
from .guide_strip import CROSSED, ERROR, SMOOTH_PASSES, Status, as_arrays, build as build_strip
from .patch_solver import Build, _spread, connect_rows

SIDES = ('OUTER', 'INNER')
EXTRAS = (0, 2, 4)
ROOM = 1.6                              # the fan line over the radius it must clear, above 1 for oval limbs


@dataclass(frozen=True)
class Elbow:
    '''The joint, both ends and the density. `outer` points to the tip of the elbow, `zone` is the
    length the bend is spread over, `arc` the columns with extra loops (0: half of the segments).'''
    upper: tuple
    center: tuple
    lower: tuple
    outer: tuple
    zone: float
    rows: int = 5
    segments: int = 12
    extra: int = 2
    side: str = 'OUTER'
    arc: int = 0
    offset: float = 0.0
    smooth: float = 0.0


class Sleeve:
    '''`build` (patch_solver.Build), `ends` (point indices of the first and last ring), `problems` [Status].'''

    def __init__(self, build, ends, problems):
        self.build, self.ends = build, ends
        self.problems = sorted(problems, key=lambda s: -s.level)

    @property
    def valid(self):
        '''Whether it can be made into mesh.'''
        return bool(self.build.faces) and all(s.level < ERROR for s in self.problems)


def guess(frame, **settings):
    '''The Elbow for a limb frame; a sharper bend gets a longer zone: the cuts fan about a line that must stay outside the limb.'''
    zone = frame.size * max(1.0, ROOM * math.tan(min(bend(frame.upper, frame.lower), FOLDED) / 2))
    reach = (zone + frame.size) / 2
    return Elbow(tuple(frame.center + frame.upper * reach), tuple(frame.center),
                 tuple(frame.center + frame.lower * reach), tuple(frame.outer), zone, **settings)


def _wrong(e):
    '''Why the settings cannot give a sleeve, or None.'''
    if e.side not in SIDES or e.extra not in EXTRAS: return 'unknown extra loop setting'
    if e.rows < 3 or e.segments < 6: return 'at least 3 rows and 6 segments are needed'
    if e.extra >= e.rows: return f'{e.extra} extra loops need at least {e.extra + 1} rows'
    if e.arc and not 1 <= e.arc <= e.segments - 2: return 'the extra loops must leave two columns free'
    if e.zone <= 0: return 'the joint zone has no length'
    return None


def _stations(e):
    '''Where the rings are cut: across the bones at the ends, fanned out over the joint zone.'''
    c = Vector(e.center)
    a, b = Vector(e.upper) - c, Vector(e.lower) - c
    if min(a.length, b.length) < 1e-9 or bend(a, b) > math.radians(175): return None
    d0, d1 = a.normalized(), b.normalized()
    middle = (d1 - d0).normalized()
    outer = across(Vector(e.outer), middle)
    q0, q1 = d0 * min(e.zone / 2, a.length * 0.75), d1 * min(e.zone / 2, b.length * 0.75)
    top, first, last, bottom = (Station(o, t, across(middle.rotation_difference(t) @ outer, t), 0)
                                for o, t in ((c + a, -d0), (c + q0, -d0), (c + q1, d1), (c + b, d1)))
    out = [top]
    for i in range(e.rows - 1):
        t = i / (e.rows - 2)
        out.append(_between(first, last, t, c + q0 * (1 - t) ** 2 + q1 * t ** 2))
    return out + [bottom]


def _between(a, b, f, near=None):
    '''The station at fraction f from a to b, its origin next to `near`. Its plane holds the line where theirs
    meet, so they never cross on the way.'''
    n = a.tangent.lerp(b.tangent, f)
    o = a.origin.lerp(b.origin, f) if near is None else near
    away = a.tangent.dot(a.origin) * (1 - f) + b.tangent.dot(b.origin) * f - n.dot(o)
    return Station(o + n * (away / n.length_squared), n.normalized(), across(a.u.lerp(b.u, f), n.normalized()), 0)


def _finish(e, B, outward, locked, surface):
    '''Even out the points on the surface, the locked ones stay; then offset along its normals.'''
    P = np.array([tuple(p) for p in B.items])
    if e.smooth > 0:
        edges = np.array(sorted({tuple(sorted(x)) for f in B.faces for x in zip(f, f[1:] + f[:1])}))
        count = np.bincount(edges.ravel(), minlength=len(P))[:, None]
        for _ in range(SMOOTH_PASSES):
            total = np.zeros_like(P)
            np.add.at(total, edges[:, 0], P[edges[:, 1]])
            np.add.at(total, edges[:, 1], P[edges[:, 0]])
            move = total / count - P
            move[locked] = 0
            P += move * e.smooth
    for i, out in enumerate(outward):
        hit = surface.nearest(B.items[i])
        if e.smooth > 0:
            moved = surface.nearest(P[i])
            if moved[1].dot(hit[1]) > 0 and moved[3] < out.length: hit = moved
        n = hit[1] if hit[1].dot(out) >= 0 else -hit[1]
        B.items[i] = hit[0] + n * e.offset


def _folded(B, outward):
    '''Number of faces that look into the limb.'''
    P, O = np.array([tuple(p) for p in B.items]), np.array([tuple(o) for o in outward])
    F = np.array(B.faces)
    n = np.cross(P[F[:, 2]] - P[F[:, 0]], P[F[:, 3]] - P[F[:, 1]])
    return int(((n * O[F].sum(axis=1)).sum(axis=1) <= 0).sum())


def _reasons(strip, wanted):
    '''What is wrong with the cuts, in the words of the widget, each reason once.'''
    out = []
    for s in [r.status for r in strip.rings if r.status.level] + strip.notes:
        if s.text == CROSSED: s = Status(ERROR, 'Joint Zone is too short for this bend')
        if s not in out: out.append(s)
    if any(r.points is not None and not r.closed for r in strip.rings):
        out.append(Status(ERROR, 'the source is open here, a sleeve needs a closed limb'))
    if len(strip.rings) != wanted: out.append(Status(ERROR, 'an end is past the source, move it closer to the joint'))
    return out


def build(e, surface):
    '''The Sleeve of an Elbow on the surface. One with an ERROR among its problems has no faces or bad ones.'''
    B = Build(None)
    text = _wrong(e)
    mains = None if text else _stations(e)
    if mains is None: return Sleeve(B, ((), ()), [Status(ERROR, text or 'the bones fold onto each other')])
    slots = _spread(e.extra // 2, e.rows, 0)
    stations, main = [], []
    for i, st in enumerate(mains):
        main.append(len(stations))
        stations.append(st)
        if i in slots: stations += [_between(st, mains[i + 1], f) for f in (1 / 3, 2 / 3)]
    n = e.segments
    strip = build_strip(stations, lambda st: as_arrays(slice_loops(surface, st.origin, st.tangent)), count=2 * n)
    problems = _reasons(strip, len(stations))
    if any(s.level >= ERROR for s in problems): return Sleeve(B, ((), ()), problems)

    arc = e.arc or n // 2
    first = (0 if e.side == 'OUTER' else n) - (arc - 1)
    outward, columns = [], []
    for k in range(n):
        column = []
        for i in range(len(stations)) if k < arc else main:
            ring = strip.rings[i]
            column.append(B.new(ring.points[(first + 2 * k) % (2 * n)]))
            outward.append(B.items[-1] - ring.station.origin)
        columns.append(column)
    for k, column in enumerate(columns):
        after = columns[(k + 1) % n]
        connect_rows(B, after, column)
        if len(after) != len(column):
            short = min(after, column, key=len)
            outward += [outward[short[s]] for s in slots for _ in range(2)]
    ends = tuple(c[0] for c in columns), tuple(c[-1] for c in columns)
    _finish(e, B, outward, list(ends[0] + ends[1]), surface)
    folded = _folded(B, outward)
    if folded: problems.append(Status(ERROR, f'{folded} face(s) fold over, lengthen the Joint Zone or lower the density'))
    return Sleeve(B, ends, problems)
