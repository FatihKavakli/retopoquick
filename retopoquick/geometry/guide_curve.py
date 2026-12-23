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
Guide curve of the Contour tool: a 3D curve through the inside of the source, kept as plain data.

    Guide / GuideSet   control points and settings, stored as JSON in the retopo object
    evaluate           control points -> Curve (centripetal Catmull-Rom as cubic Bezier spans)
    stations           Curve -> where the rings are cut (origin, tangent, transported u axis)

Points and lengths are in the space of the points given. A ring lies on every control point and the
rings between are spaced per span, so moving a point changes the sections of at most four spans.
'''

import json
import math
from bisect import bisect_right
from collections import namedtuple
from dataclasses import asdict, dataclass, field, fields, replace

import numpy as np
from mathutils import Quaternion, Vector

from ..lib.bezier import CubicBezier

VERSION = 1
INTERPOLATIONS = ('SMOOTH', 'LINEAR')
ORIENTATIONS = ('CURVE', 'X', 'Y', 'Z')
MAX_RINGS = 500
MAX_POINTS = 1000
MAX_WEIGHT = 4.0
# radius a ring is taken to have for the adaptive density, in ring spacings (square quads, 16 around)
ADAPTIVE_RADIUS = 16 / (2 * math.pi)


class GuideError(ValueError):
    '''Stored guide data that cannot be used.'''


@dataclass
class Guide:
    '''One guide curve: control points in object space and the settings of its rings.'''
    points: list = field(default_factory=list)
    closed: bool = False
    interpolation: str = 'SMOOTH'
    spacing: float = 0.0
    count: int = 16
    twist: int = 0
    adaptive: float = 0.0
    offset: float = 0.0
    smoothing: float = 0.0
    orientation: str = 'CURVE'

    def copy(self, **changes):
        '''An independent copy, with `changes` applied.'''
        return replace(self, **{'points': list(self.points), **changes})


@dataclass
class GuideSet:
    '''The guide curves of one object; `active` indexes the edited one (-1: none).'''
    revision: int = 0
    active: int = -1
    guides: list = field(default_factory=list)

    def copy(self):
        '''An independent copy.'''
        return GuideSet(self.revision, self.active, [g.copy() for g in self.guides])

    def dumps(self):
        '''The set as JSON text.'''
        return json.dumps({'version': VERSION, **asdict(self)}, separators=(',', ':'))


# valid range of the numeric settings of a Guide
LIMITS = {'spacing': (0.0, 1e9), 'count': (3, 500), 'twist': (-180, 180), 'adaptive': (0.0, 1.0),
          'offset': (-1e9, 1e9), 'smoothing': (0.0, 1.0)}
_CHOICES = {'interpolation': INTERPOLATIONS, 'orientation': ORIENTATIONS}


def _number(v, name):
    '''`v` when it is a finite number, else GuideError.'''
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise GuideError(f'{name} is not a number')
    return v


def _load_guide(data):
    '''A validated Guide from decoded JSON.'''
    if not isinstance(data, dict): raise GuideError('a guide is not an object')
    pts = data.get('points')
    if not isinstance(pts, list) or len(pts) > MAX_POINTS: raise GuideError('bad guide points')
    for p in pts:
        if not isinstance(p, list) or len(p) != 3: raise GuideError('bad guide point')
    out = Guide(points=[tuple(float(_number(x, 'point')) for x in p) for p in pts])
    for f in fields(Guide):
        if f.name == 'points' or f.name not in data: continue
        v = data[f.name]
        if f.name in LIMITS:
            lo, hi = LIMITS[f.name]
            v = type(getattr(out, f.name))(min(max(_number(v, f.name), lo), hi))
        elif f.name in _CHOICES:
            if v not in _CHOICES[f.name]: raise GuideError(f'unknown {f.name}')
        elif not isinstance(v, bool): raise GuideError(f'{f.name} is not a boolean')
        setattr(out, f.name, v)
    return out


def loads(text):
    '''The GuideSet of JSON text; GuideError when the text is damaged or from a newer version.'''
    try:
        data = json.loads(text)
    except (TypeError, ValueError, RecursionError) as e:
        raise GuideError(f'not JSON: {e}') from e
    if not isinstance(data, dict): raise GuideError('not a guide set')
    if data.get('version') != VERSION: raise GuideError(f'unknown version {data.get("version")!r}')
    if not isinstance(data.get('guides'), list): raise GuideError('no guides')
    guides = [_load_guide(g) for g in data['guides']]
    active, revision = int(_number(data.get('active', -1), 'active')), int(_number(data.get('revision', 0), 'revision'))
    return GuideSet(revision, active if 0 <= active < len(guides) else -1, guides)


# ----------------------------------------------------------------------------- curve

Sample = namedtuple('Sample', 'co tangent s')               # s: arc length from the start of the span
Station = namedtuple('Station', 'origin tangent u span')


class Curve:
    '''Evaluated curve: Bezier `spans`, the control point each `starts` at, and `samples` per span.'''

    def __init__(self, spans, starts, closed, linear, resolution):
        self.spans, self.starts, self.closed, self.linear = spans, starts, closed, linear
        self.samples = [_sample_span(cb, 1 if linear else resolution) for cb in spans]
        self.length = sum(sm[-1].s for sm in self.samples)

    def polyline(self):
        '''[(control point before, point)] along the whole curve (drawing and hit tests).'''
        out = [(i, q.co) for i, sm in zip(self.starts, self.samples) for q in sm[:-1]]
        if self.samples: out.append((self.starts[-1], self.samples[-1][-1].co))
        return out


def _sample_span(cb, resolution):
    '''Samples of one span; a vanishing derivative falls back to the span's chord.'''
    chord = Vector(cb.p3) - Vector(cb.p0)
    out, s, last = [], 0.0, None
    for k in range(resolution + 1):
        t = k / resolution
        co = Vector(cb.eval(t))
        d = Vector(cb.eval_derivative(t))
        if d.length <= chord.length * 1e-6: d = chord
        if last is not None: s += (co - last).length
        out.append(Sample(co, d.normalized(), s))
        last = co
    return out


def _bezier_span(p0, p1, p2, p3):
    '''Centripetal Catmull-Rom from p1 to p2 as a cubic Bezier.'''
    d1, d2, d3 = (math.sqrt((b - a).length) for a, b in ((p0, p1), (p1, p2), (p2, p3)))
    eps = 1e-6 * max(d1, d2, d3, 1e-30)
    b1 = p1 + (p2 - p1) / 3 if d1 <= eps else (
        p2 * d1 ** 2 - p0 * d2 ** 2 + p1 * (2 * d1 ** 2 + 3 * d1 * d2 + d2 ** 2)) / (3 * d1 * (d1 + d2))
    b2 = p2 + (p1 - p2) / 3 if d3 <= eps else (
        p1 * d3 ** 2 - p3 * d2 ** 2 + p2 * (2 * d3 ** 2 + 3 * d3 * d2 + d2 ** 2)) / (3 * d3 * (d3 + d2))
    return CubicBezier(p1, b1, b2, p2)


def evaluate(points, *, closed=False, interpolation='SMOOTH', resolution=16):
    '''The Curve through `points` (repeated ones count once); fewer than two give no spans.'''
    pts, starts = [], []
    for i, p in enumerate(points):
        p = Vector(p)
        if pts and (p - pts[-1]).length < 1e-9: continue
        pts.append(p); starts.append(i)
    if closed and len(pts) > 1 and (pts[0] - pts[-1]).length < 1e-9: pts.pop()
    n = len(pts)
    closed = closed and n >= 3
    linear = interpolation == 'LINEAR'
    spans = []
    for i in range(n if closed else n - 1):
        p1, p2 = pts[i], pts[(i + 1) % n]
        if linear:
            spans.append(CubicBezier(p1, p1.lerp(p2, 1 / 3), p1.lerp(p2, 2 / 3), p2))
            continue
        p0 = pts[i - 1] if i or closed else p1 * 2 - p2
        p3 = pts[(i + 2) % n] if i + 2 < n or closed else p2 * 2 - p1
        spans.append(_bezier_span(p0, p1, p2, p3))
    return Curve(spans, starts, closed, linear, max(1, int(resolution)))


def _transport(x0, t0, r0, x1, t1):
    '''r0 carried from (x0, t0) to (x1, t1) by double reflection (rotation minimizing frame).'''
    v1 = x1 - x0
    c1 = v1.dot(v1)
    if c1 < 1e-24: return t0.rotation_difference(t1) @ r0
    rl, tl = r0 - v1 * (2 / c1 * v1.dot(r0)), t0 - v1 * (2 / c1 * v1.dot(t0))
    v2 = t1 - tl
    c2 = v2.dot(v2)
    r = rl if c2 < 1e-24 else rl - v2 * (2 / c2 * v2.dot(rl))
    return across(r, t1)


def across(u, t):
    '''Unit vector next to `u` perpendicular to the unit vector `t`.'''
    r = u - t * t.dot(u)
    return r.normalized() if r.length > 1e-9 else t.orthogonal().normalized()


def _weights(samples, spacing, adaptive):
    '''Cumulated ring density of one span: arc length, stretched where the curve bends.'''
    acc = [0.0]
    for a, b in zip(samples, samples[1:]):
        ds = b.s - a.s
        turn = a.tangent.angle(b.tangent, 0.0) * adaptive * ADAPTIVE_RADIUS * spacing
        acc.append(acc[-1] + min(ds + turn, ds * MAX_WEIGHT))
    return acc


def _span_rings(weights, spacing):
    '''Rings a span gets, counted without the ring on its end point.'''
    return 0 if weights[-1] <= 0 else max(1, round(weights[-1] / spacing))


def _density(curve, spacing, adaptive):
    '''(weights per span, rings per span), at most about MAX_RINGS in all.'''
    spacing = max(spacing, curve.length / (MAX_RINGS / MAX_WEIGHT if adaptive else MAX_RINGS), 1e-12)
    weights = [_weights(sm, spacing, adaptive) for sm in curve.samples]
    return weights, [_span_rings(w, spacing) for w in weights]


def spacing_for(curve, rings, adaptive=0.0, now=0):
    '''The spacing which gives `rings` rings, or the next reachable number below; above it if that is no step up from `now`.'''
    extra = 0 if curve.closed else 1
    count = lambda spacing: sum(_density(curve, spacing, adaptive)[1]) + extra
    lo, hi = curve.length / MAX_RINGS, curve.length * MAX_WEIGHT
    for _ in range(40):
        mid = (lo + hi) / 2
        if count(mid) > rings: lo = mid
        else: hi = mid
    return lo if rings > now and count(hi) <= now else hi


def stations(curve, spacing, *, adaptive=0.0, axis=None):
    '''
    The Stations along the curve. `axis` fixes the cut direction instead of the curve's tangent.
    The u axes are transported without twist; a closed curve spreads its closing angle evenly.
    '''
    if curve.length <= 0: return []
    weights, counts = _density(curve, spacing, adaptive)
    if axis is not None:
        chord = curve.samples[-1][-1].co - curve.samples[0][0].co
        axis = Vector(axis).normalized()
        if axis.dot(chord) < 0: axis = -axis
    first = curve.samples[0][0]
    x, t = first.co, axis or first.tangent
    u = across(Vector((0, 0, 1)) if abs(t.z) < 0.9 else Vector((1, 0, 0)), t)
    out, arcs, before = [], [], 0.0
    last_span = len(curve.spans) - 1
    for i, (cb, sm, w, n) in enumerate(zip(curve.spans, curve.samples, weights, counts)):
        res, at = len(sm) - 1, 0
        for j in range(n + (i == last_span and not curve.closed)):
            goal = w[-1] * j / n
            k = min(bisect_right(w, goal) - 1, res - 1)
            f = (goal - w[k]) / (w[k + 1] - w[k]) if w[k + 1] > w[k] else 0.0
            for q in sm[at:k + 1]:
                qt = axis or q.tangent
                u, x, t = _transport(x, t, u, q.co, qt), q.co, qt
            at = k + 1
            tt = (k + f) / res
            co = Vector(cb.eval(tt))
            d = axis or (sm[k].tangent.lerp(sm[k + 1].tangent, f)).normalized()
            if curve.linear and j == 0 and axis is None and (i or curve.closed):
                both = curve.samples[i - 1][-1].tangent + d
                if both.length > 1e-6: d = both.normalized()
            u, x, t = _transport(x, t, u, co, d), co, d
            out.append(Station(co, d, u, i))
            arcs.append(before + sm[k].s + (sm[k + 1].s - sm[k].s) * f)
        for q in sm[at:]:
            qt = axis or q.tangent
            u, x, t = _transport(x, t, u, q.co, qt), q.co, qt
        before += sm[-1].s
    if curve.closed and out:
        s0 = out[0]
        end = _transport(x, t, u, s0.origin, s0.tangent)
        gap = math.atan2(s0.tangent.dot(end.cross(s0.u)), end.dot(s0.u))
        out = [st._replace(u=Quaternion(st.tangent, gap * a / curve.length) @ st.u) for st, a in zip(out, arcs)]
    return out


def relax_tangents(sts, ids, closed):
    '''The stations with the tangents of `ids` averaged with their neighbours (planes that cross).'''
    n = len(sts)
    out = list(sts)
    for i in ids:
        near = [sts[k % n].tangent for k in (i - 1, i, i + 1) if closed or 0 <= k < n]
        t = sum(near, Vector((0, 0, 0)))
        if t.length < 1e-6: continue
        t.normalize()
        out[i] = sts[i]._replace(tangent=t, u=across(sts[i].u, t))
    return out


def crosses_itself(curve, radius):
    '''Whether two parts of the curve that are not neighbours come closer than `radius`.'''
    pts, arcs, before = [], [], 0.0
    for sm in curve.samples:
        pts += [q.co for q in sm[:-1]]
        arcs += [before + q.s for q in sm[:-1]]
        before += sm[-1].s
    if len(pts) < 3 or radius <= 0: return False
    P, S = np.array(pts), np.array(arcs)
    apart = np.abs(S[:, None] - S[None, :])
    if curve.closed: apart = np.minimum(apart, curve.length - apart)
    near = ((P[:, None] - P[None, :]) ** 2).sum(axis=2) < radius * radius
    return bool((near & (apart > math.pi * radius)).any())
