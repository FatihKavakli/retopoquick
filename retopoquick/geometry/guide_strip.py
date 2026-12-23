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
Rings and quads of the Contour tool's guide curve: sections in, a strip of quads out.

    pick_loop    the section that belongs to the curve, among all the plane cuts
    align_ring   that section as a ring: same direction and seam as its neighbour, evenly spaced
    build        stations -> Strip (points, quads, the state of every ring)

A ring runs counterclockwise about its station's tangent, so the quads face outward. Its seam always
starts at the station's transported u axis: matching a neighbour moves it by half a step at most and
cannot add up along the strip.
'''

import math
from collections import namedtuple

import numpy as np
from mathutils import Vector

from .contour_ops import ContourError
from .guide_curve import relax_tangents

OK, WARNING, ERROR = 0, 1, 2
RELAX_ROUNDS = 4
SMOOTH_PASSES = 4
# a jump of the section's length between neighbours that means the source probably branches there
BRANCH_RATIO = 2.0
CROSSED = 'the bend is too sharp, its cuts cross each other'

Status = namedtuple('Status', 'level text')
FINE = Status(OK, '')


class Ring:
    '''One cut: `points` (the section's, `count` x 3 once aligned, None when nothing was found) and its Status.'''
    __slots__ = ('station', 'points', 'closed', 'count', 'length', 'status')

    def __init__(self, station, points=None, closed=False, count=0, status=FINE):
        self.station, self.points, self.closed, self.count, self.status = station, points, closed, count, status
        self.length = 0.0

    def flag(self, level, text):
        '''Set the status unless a worse or equal one is there.'''
        if level > self.status.level: self.status = Status(level, text)


class Strip:
    '''`points` and `faces` (quads as point indices), the `rings` they come from, and `notes` about the whole.'''

    def __init__(self, points, faces, rings, notes=()):
        self.points, self.faces, self.rings, self.notes = points, faces, rings, list(notes)

    @property
    def problems(self):
        '''[Status], the worst first; a ring's text starts with its number.'''
        out = [Status(r.status.level, f'Ring {i + 1}: {r.status.text}') for i, r in enumerate(self.rings) if r.status.level]
        return sorted(out + self.notes, key=lambda s: -s.level)

    @property
    def valid(self):
        '''Whether the strip can be made into mesh.'''
        return bool(self.faces) and all(s.level < ERROR for s in self.problems)


def as_arrays(loops):
    '''Sections with their points as arrays: a cached one is read many times.'''
    return [(np.array([tuple(p) for p in points], dtype=np.float64), closed, info) for points, closed, info in loops]


def _next(a):
    '''The array turned by one, np.roll(a, -1, axis=0) without its overhead.'''
    return np.concatenate((a[1:], a[:1]))


def _flat(points, station):
    '''(x, y) of the points in the station's plane: x along u, y along tangent x u.'''
    P = np.asarray(points, dtype=np.float64) - np.asarray(station.origin)
    return P @ np.asarray(station.u), P @ np.asarray(station.tangent.cross(station.u))


def _area(x, y):
    '''Signed area of the polygon.'''
    return float(np.dot(x, _next(y)) - np.dot(_next(x), y)) / 2


def _encloses(x, y):
    '''Whether the polygon winds around the origin.'''
    a = np.arctan2(y, x)
    d = _next(a) - a
    return abs(((d + math.pi) % (2 * math.pi) - math.pi).sum()) > math.pi


def loop_length(points, closed):
    '''Length of the polyline.'''
    P = np.asarray(points)
    return float(np.linalg.norm((_next(P) - P)[:len(P) if closed else -1], axis=1).sum())


def pick_loop(loops, station):
    '''
    The section around the curve: (loop or None, Status). The smallest one enclosing the station wins;
    without any, the nearest one that is not farther than half its own length.
    '''
    around, best, near = None, 0.0, None
    for loop in loops:
        if len(loop[0]) < 3: continue
        x, y = _flat(loop[0], station)
        area = abs(_area(x, y))
        if _encloses(x, y):
            if around is None or area < best: around, best = loop, area
        elif around is None:
            d = float(np.sqrt((x * x + y * y).min()))
            if d <= loop_length(loop[0], loop[1]) / 2 and (near is None or d < near[0]): near = (d, loop)
    if around is not None: return around, FINE
    if near is not None: return near[1], Status(WARNING, 'the curve is outside the source here, the nearest section is used')
    return None, Status(ERROR, 'no section, move the curve inside the source')


def _seam(x, y, seg, starts):
    '''Arc length at which the section crosses the +x axis outermost (else its point closest to it).'''
    y1, x1 = _next(y), _next(x)
    ids = np.nonzero((y < 0) != (y1 < 0))[0]
    if len(ids):
        f = y[ids] / (y[ids] - y1[ids])
        at = x[ids] + (x1[ids] - x[ids]) * f
        k = int(np.argmax(at))
        if at[k] > 0: return float(starts[ids[k]] + seg[ids[k]] * f[k])
    return float(starts[int(np.argmax(x / np.maximum(np.hypot(x, y), 1e-30)))])


def align_ring(points, closed, station, previous, count, twist=0.0):
    '''
    (count x 3 array, length) of the section evenly resampled. `previous` is the neighbour Ring the
    seam is matched to (or None), `twist` turns the seam about the tangent (radians, closed only).
    '''
    P = np.asarray(points, dtype=np.float64)
    x, y = _flat(P, station)
    if closed:
        if _area(x, y) < 0: P, x, y = P[::-1], x[::-1], y[::-1]
        P = np.vstack((P, P[:1]))
    elif float((x[:-1] * y[1:] - x[1:] * y[:-1]).sum()) < 0: P = P[::-1]
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    starts = np.concatenate(((0.0,), np.cumsum(seg)))
    total = float(starts[-1])
    if total <= 0: raise ContourError('the section has no length')

    def sample(at):
        return np.stack([np.interp(at, starts, P[:, k]) for k in range(3)], axis=1)

    if not closed:
        out = sample(np.linspace(0.0, total, count))
        if previous is not None and not previous.closed and len(previous.points) == count:
            here, there = np.stack(_flat(out, station)), np.stack(_flat(previous.points, previous.station))
            if ((here[:, ::-1] - there) ** 2).sum() < ((here - there) ** 2).sum(): out = out[::-1]
        return out, total

    c, s = math.cos(twist), math.sin(twist)
    steps = _seam(x * c + y * s, y * c - x * s, seg, starts) + np.arange(count) * (total / count)
    out = sample(steps % total)
    if previous is None or not previous.closed or len(previous.points) != count: return out, total
    here, there = np.stack(_flat(out, station)), np.stack(_flat(previous.points, previous.station))
    along = np.roll(here, -1, axis=1) - np.roll(here, 1, axis=1)
    along /= np.maximum(np.hypot(*along), 1e-30)
    shift = float((along * (there - here)).sum()) / count
    half = total / count / 2
    return sample((steps + min(max(shift, -half), half)) % total), total


def _cut(station, section, clip, count):
    '''The Ring at a station, its points still those of the section.'''
    loop, status = pick_loop(section(station), station)
    if loop is None: return Ring(station, status=status)
    points, closed, info = loop
    if clip is not None:
        was = closed
        points, closed = clip(points, closed)
        points = np.array([tuple(p) for p in points], dtype=np.float64)
        if len(points) < 2: return Ring(station, status=Status(ERROR, 'the section is behind the mirror plane'))
        if closed != was: count = math.ceil(count / 2) + 1
    elif not closed: status = max(status, Status(WARNING, 'the section is open, the source has a hole here'))
    return Ring(station, points, closed, count, status)


def _align(rings, twist, tolerance):
    '''Resamples the sections of the rings, each matched to the one before it.'''
    previous = None
    for ring in rings:
        if ring.points is None: continue
        try:
            ring.points, ring.length = align_ring(ring.points, ring.closed, ring.station, previous, ring.count, twist)
        except ContourError as e:
            ring.points, ring.status = None, Status(ERROR, str(e))
            continue
        if ring.length / ring.count < tolerance: ring.flag(WARNING, 'very narrow section, lower the count')
        previous = ring


def _pairs(rings, closed):
    '''Neighbouring rings that both have points.'''
    n = len(rings)
    for i in range(n if closed and n > 2 else n - 1):
        a, b = rings[i], rings[(i + 1) % n]
        if a.points is not None and b.points is not None: yield i, (i + 1) % n, a, b


def _crossed(rings, closed):
    '''Indices of rings whose planes meet inside their neighbour's section.'''
    out = set()
    for i, j, a, b in _pairs(rings, closed):
        sa, sb = a.station, b.station
        if ((b.points - np.asarray(sa.origin)) @ np.asarray(sa.tangent)).min() <= 0 or \
           ((a.points - np.asarray(sb.origin)) @ np.asarray(sb.tangent)).max() >= 0:
            out |= {i, j}
    return out


def _finish(rings, closed, project, smoothing, offset, ends):
    '''Smooth between the rings, return to the surface, then offset along its normals.'''
    P = np.array([r.points for r in rings])
    if smoothing > 0 and len(rings) > 2:
        for _ in range(SMOOTH_PASSES):
            mid = (np.roll(P, 1, axis=0) + np.roll(P, -1, axis=0)) / 2 - P
            if not closed: mid[0] = mid[-1] = 0
            P = P + mid * smoothing
    for ring, moved in zip(rings, P):
        o = ring.station.origin
        for k, p in enumerate(moved):
            p, old = Vector(p), Vector(ring.points[k])
            hit = project(p)
            if hit is None: continue
            q, nrm = Vector(hit[0]), Vector(hit[1])
            if smoothing > 0:
                if nrm.dot(old - o) * nrm.dot(q - o) < 0 or (q - p).length > (old - o).length: q = old
            else: q = old
            if offset: q += (nrm if nrm.dot(old - o) >= 0 else -nrm) * offset
            if ends is not None and not ring.closed and k in (0, len(moved) - 1): q = Vector(ends(q))
            ring.points[k] = q


def quads(rings, closed):
    '''(points, faces) between neighbouring rings; a pair with an error gets no faces.'''
    points, first = [], []
    for r in rings:
        first.append(len(points))
        if r.points is not None: points += [Vector(p) for p in r.points]
    faces = []
    for i, j, a, b in _pairs(rings, closed):
        if a.closed != b.closed: continue
        n = len(a.points)
        if len(b.points) != n: raise ValueError(f'rings {i + 1} and {j + 1} have {n} and {len(b.points)} vertices')
        for k in range(n if a.closed else n - 1):
            m = (k + 1) % n
            faces.append((first[i] + k, first[i] + m, first[j] + m, first[j] + k))
    return points, faces


def build(stations, section, *, count, closed=False, twist=0.0, fixed_axis=False, clip=None, project=None,
          smoothing=0.0, offset=0.0, ends=None, tolerance=0.0):
    '''
    The Strip along the stations.

    section(station)        every cut of the plane, as contour_ops.slice_loops returns them
    clip(points, closed)    the part of a cut on the real side of the mirror planes
    project(p)              (point, normal, ...) of the source next to p, for smoothing and offset
    ends(p)                 puts the end points of open rings back on the mirror plane
    '''
    notes = []
    rings = [_cut(st, section, clip, count) for st in stations]
    for _ in range(0 if fixed_axis else RELAX_ROUNDS):
        bad = _crossed(rings, closed)
        if not bad: break
        stations = relax_tangents(stations, bad, closed)
        rings = [r if r.station is st else _cut(st, section, clip, count) for r, st in zip(rings, stations)]
    _align(rings, twist, tolerance)
    if not closed:
        found = [i for i, r in enumerate(rings) if r.points is not None]
        if found and (found[0] > 0 or found[-1] < len(rings) - 1):
            notes.append(Status(WARNING, f'{len(rings) - (found[-1] - found[0] + 1)} ring(s) past the end of the source left out'))
            rings = rings[found[0]:found[-1] + 1]
        elif not found: return Strip([], [], [], [Status(ERROR, 'The curve does not cross the source')])
    for i in _crossed(rings, closed): rings[i].flag(ERROR, CROSSED)
    for _, _, a, b in _pairs(rings, closed):
        if a.closed != b.closed:
            for r in (a, b): r.flag(ERROR, 'an open section next to a closed one')
        elif max(a.length, b.length) > BRANCH_RATIO * min(a.length, b.length):
            (a if a.length > b.length else b).flag(WARNING, 'the section changes suddenly, the source may branch here')
    same = all(r.points is not None and len(r.points) == len(rings[0].points) for r in rings)
    if project is not None and same and (smoothing > 0 or offset): _finish(rings, closed, project, smoothing, offset, ends)
    return Strip(*quads(rings, closed), rings, notes)
