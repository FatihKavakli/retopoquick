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

    Elbow           what the widget edits, as plain data
    guess           limb frame -> Elbow with sizes that fit the limb
    fit             that Elbow between the open loops of the mesh around it
    dumps / loads   Elbow <-> JSON text
    moved, flipped  Elbow in another space, with its ends swapped
    handles, drag   what the user can grab, and the Elbow after a pull on it
    build           Elbow + surface -> Sleeve (points and faces for the patch solver, and what is wrong with them),
                    joined to the open loops next to its ends (anatomy_join.py)

Rings run across the limb. The extra loops exist on one side only: there every column has `extra`
edges more, and 3-to-1 quad patterns on the medial and lateral side take them back. The end rings
have `segments` vertices, so the extra loops never reach the neighbouring topology.
State and surface are in the same space.
'''

import json
import math
from collections import namedtuple
from dataclasses import asdict, dataclass, fields, replace

import numpy as np
from mathutils import Quaternion, Vector

from .anatomy import FOLDED, bend
from .anatomy_join import at, facing, join, phase
from .contour_ops import slice_loops
from .guide_curve import Station, across
from .guide_strip import CROSSED, ERROR, SMOOTH_PASSES, WARNING, Status, as_arrays, build as build_strip
from .patch_solver import Build, _spread, connect_rows

SIDES = ('OUTER', 'INNER')
EXTRAS = (0, 2, 4)
ROOM = 1.6                              # the fan line over the radius it must clear, above 1 for oval limbs
NEAR = 0.25                             # of the thickness: a loop closer to the joint is not where an end goes
KIND = 'ELBOW'
POINTS = ('upper', 'center', 'lower', 'outer')

# kind: 'point' (value: its new place), 'arrow' (value: distance pulled along direction) or 'ring'
# (value: radians turned about direction)
Handle = namedtuple('Handle', 'id kind position direction')


@dataclass(frozen=True)
class Elbow:
    '''The joint, both ends and the density. `outer` points to the tip of the elbow, `zone` is the
    length the bend is spread over, `arc` the columns with extra loops (0: half of the segments),
    `sure` False while the bones are a guess nobody has corrected, `triangle` whether an end may
    join a loop with one triangle when an odd number of vertices is between their counts.'''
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
    sure: bool = True
    triangle: bool = False


class Sleeve:
    '''`build` (patch_solver.Build), `ends` (point indices of the first and last ring), `problems` [Status],
    `joined` (whether each end meets the mesh).'''

    def __init__(self, build, ends, problems, joined=(False, False)):
        self.build, self.ends, self.joined = build, ends, joined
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
                 tuple(frame.center + frame.lower * reach), tuple(frame.outer), zone, sure=frame.sure, **settings)


def fit(e, size, borders):
    '''The Elbow with its ends moved in to the loops they would run over, and with the density of the nearest loop.'''
    middle = _middle(e)
    if middle is None: return e
    c, near = Vector(e.center), []
    for name in ('upper', 'lower'):
        bone = Vector(getattr(e, name)) - c
        way = bone.normalized()
        f = facing(borders, Station(c, way, across(way.orthogonal(), way), 0), 1, size, NEAR * size, bone.length + size)
        if f is None: continue
        near.append((abs(f.distance - bone.length), len(f.verts)))
        if f.distance < bone.length: e = replace(e, **{name: tuple(c + way * f.distance)})
    return replace(e, segments=max(6, min(near)[1])) if near else e


def dumps(e):
    '''The Elbow as JSON text.'''
    return json.dumps({'type': KIND, **asdict(e)})


def loads(text):
    '''The Elbow in a JSON text; ValueError when it is damaged.'''
    try:
        d = json.loads(text)
        if d.pop('type') != KIND: raise ValueError('unknown type')
        for f in fields(Elbow):
            if f.name in POINTS:
                d[f.name] = tuple(float(v) for v in d[f.name])
                if len(d[f.name]) != 3: raise ValueError(f.name)
            elif type(d[f.name]) is not f.type and not (f.type is float and type(d[f.name]) is int): raise ValueError(f.name)
        e = Elbow(**d)
        if not all(map(math.isfinite, (*e.upper, *e.center, *e.lower, *e.outer, e.zone, e.offset, e.smooth))): raise ValueError('not finite')
        if _wrong(e): raise ValueError(_wrong(e))
        return e
    except (TypeError, KeyError, AttributeError, ValueError) as x:
        raise ValueError(f'the stored elbow cannot be read ({x})') from x


def moved(e, matrix, scale):
    '''The Elbow in the space `matrix` leads to; lengths grow by `scale`.'''
    return replace(e, **{k: tuple(matrix @ Vector(getattr(e, k))) for k in ('upper', 'center', 'lower')},
                   outer=tuple((matrix.to_3x3() @ Vector(e.outer)).normalized()), zone=e.zone * scale, offset=e.offset * scale)


def flipped(e):
    '''The Elbow with its ends swapped.'''
    return replace(e, upper=e.lower, lower=e.upper)


def handles(e):
    '''The Handles of an Elbow; the arrow stands beside the limb, on the outer side.'''
    c, a, b = Vector(e.center), Vector(e.upper), Vector(e.lower)
    down = (b - c).normalized()
    return [Handle('center', 'point', c, None), Handle('upper', 'point', a, None), Handle('lower', 'point', b, None),
            Handle('hinge', 'ring', c, (b - a).normalized()),
            Handle('zone', 'arrow', c + down * e.zone / 2 + Vector(e.outer) * (0.4 * (b - a).length), down)]


def drag(e, handle, value, *, alone=False):
    '''The Elbow after a pull on a handle, from the state before the pull. `alone`: the joint moves without the ends.'''
    e = replace(e, sure=True)
    a, b = Vector(e.upper), Vector(e.lower)
    if handle == 'hinge': return replace(e, outer=tuple(Quaternion((b - a).normalized(), value) @ Vector(e.outer)))
    if handle == 'zone':
        return replace(e, zone=max(e.zone + 2 * value, 0.01 * (b - a).length))
    if handle == 'center' and not alone:
        by = Vector(value) - Vector(e.center)
        return replace(e, upper=tuple(a + by), center=tuple(value), lower=tuple(b + by))
    out = replace(e, **{handle: tuple(value)})
    before, after = _middle(e), _middle(out)
    if before is None or after is None: return e
    return replace(out, outer=tuple(before.rotation_difference(after) @ Vector(e.outer)))


def _middle(e):
    '''Direction along the limb at the joint, or None when a bone has no length or they fold onto each other.'''
    a, b = Vector(e.upper) - Vector(e.center), Vector(e.lower) - Vector(e.center)
    if min(a.length, b.length) < 1e-9 or bend(a, b) > math.radians(175): return None
    return (b.normalized() - a.normalized()).normalized()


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
    middle = _middle(e)
    if middle is None: return None
    d0, d1 = a.normalized(), b.normalized()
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
    P = np.array([tuple(B.pos(i)) for i in range(len(B.items))])
    if e.smooth > 0:
        edges = np.array(sorted({tuple(sorted(x)) for f in B.faces for x in zip(f, f[1:] + f[:1])}))
        count = np.bincount(edges.ravel(), minlength=len(P)).clip(1)[:, None]
        for _ in range(SMOOTH_PASSES):
            total = np.zeros_like(P)
            np.add.at(total, edges[:, 0], P[edges[:, 1]])
            np.add.at(total, edges[:, 1], P[edges[:, 0]])
            move = total / count - P
            move[locked] = 0
            P += move * e.smooth
    for i, out in enumerate(outward):
        if not B.is_new(i): continue
        hit = surface.nearest(B.items[i])
        if e.smooth > 0:
            moved = surface.nearest(P[i])
            if moved[1].dot(hit[1]) > 0 and moved[3] < out.length: hit = moved
        n = hit[1] if hit[1].dot(out) >= 0 else -hit[1]
        B.items[i] = hit[0] + n * e.offset


def _folded(B, outward):
    '''Number of faces that look into the limb.'''
    P, O = np.array([tuple(B.pos(i)) for i in range(len(B.items))]), np.array([tuple(o) for o in outward])
    F = np.array([f if len(f) == 4 else (*f, f[2]) for f in B.faces])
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


def _exact(surface, st):
    '''The sections of the surface at a station.'''
    return as_arrays(slice_loops(surface, st.origin, st.tangent))


def _borders_at(e, strip, borders):
    '''The loops at the upper and the lower end (Facing or None), and what keeps them from being joined.'''
    out, problems = [], []
    for name, side, end, inner in (('upper', -1, 0, 1), ('lower', 1, -1, -2)):
        ring = strip.rings[end]
        row = float(np.linalg.norm(ring.points - strip.rings[inner].points, axis=1).mean())
        close = min(ring.length / e.segments, row) / 2
        size = ring.length / math.pi
        f = facing(borders, ring.station, side, size, -close, size)
        if f and (len(f.verts) - e.segments) % 2 and not e.triangle:
            problems.append(Status(ERROR, f'{e.segments} segments cannot meet the {len(f.verts)} vertices at the {name} end in quads: '
                                          'change Segments by one or turn on Allow Triangle'))
            f = None
        out.append((f, bool(f) and f.distance <= close))
    return out, problems


def _without(B, drop, rings):
    '''Takes the points in `drop` out of the Build; the rings with the new indices.'''
    keep = [i for i in range(len(B.items)) if i not in drop]
    to = {old: new for new, old in enumerate(keep)}
    B.items = [B.items[i] for i in keep]
    B.index = {v: to[i] for v, i in B.index.items()}
    B.faces = [tuple(to[i] for i in f) for f in B.faces]
    return tuple(tuple(to[i] for i in r) for r in rings)


def build(e, surface, section=_exact, *, borders=(), to_world=None):
    '''The Sleeve of an Elbow on the surface; `section` replaces the exact cuts, section(surface, station) -> loops.
    An end next to one of the `borders` (anatomy_join.Border, `to_world` places its vertices) is joined to it.
    One with an ERROR among its problems has no faces or bad ones.'''
    B = Build(to_world)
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
    strip = build_strip(stations, lambda st: section(surface, st), count=2 * n)
    problems = _reasons(strip, len(stations))
    if not e.sure: problems.append(Status(WARNING, 'the axis is a guess, check the handles'))
    if any(s.level >= ERROR for s in problems): return Sleeve(B, ((), ()), problems)

    arc = e.arc or n // 2
    first = (0 if e.side == 'OUTER' else n) - (arc - 1)
    steps = first + 2 * np.arange(n)
    found, unmet = _borders_at(e, strip, borders)
    problems += unmet
    turns = [2 * phase(at(strip.rings[i].points, steps), f.points) if f else None for i, (f, _) in zip((0, -1), found)]
    turns = [t if t is not None else other or 0.0 for t, other in zip(turns, turns[::-1])]
    points = [at(ring.points, steps + turn) for ring, turn in zip(strip.rings, np.linspace(*turns, len(stations)))]
    outward, columns = [], []
    for k in range(n):
        column = []
        for i in range(len(stations)) if k < arc else main:
            column.append(B.new(points[i][k]))
            outward.append(B.items[-1] - strip.rings[i].station.origin)
        columns.append(column)
    for k, column in enumerate(columns):
        after = columns[(k + 1) % n]
        connect_rows(B, after, column)
        if len(after) != len(column):
            short = min(after, column, key=len)
            outward += [outward[short[s]] for s in slots for _ in range(2)]
    ends, drop = [], set()
    for (f, close), side, end, inner, split in zip(found, (-1, 1), (0, -1), (1, -2), (1, e.rows - 2)):
        ring = strip.rings[end]
        row = [c[end] for c in columns]
        if f:
            if close:
                drop |= set(row)
                B.faces = [q for q in B.faces if drop.isdisjoint(q)]
                row = [c[inner] for c in columns]
            row = join(B, row, f, side, ring.length / n, plain=close and split in slots)
            for i in range(len(outward), len(B.items)):
                away = B.pos(i) - ring.station.origin
                outward.append(away - ring.station.tangent * away.dot(ring.station.tangent))
        ends.append(row)
    _finish(e, B, outward, ends[0] + ends[1], surface)
    folded = _folded(B, outward)
    if folded: problems.append(Status(ERROR, f'{folded} face(s) fold over, lengthen the Joint Zone or lower the density'))
    return Sleeve(B, _without(B, drop, ends), problems, tuple(bool(f) for f, _ in found))
