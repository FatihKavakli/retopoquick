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
Limb frame of the Anatomical Topology tool: a picked place on the source in, the two bones out.

    estimate   picked hits -> Frame (joint, both bone directions, outer side, thickness)

A normal gives one direction only. The bones come from sections instead: the one with the smallest
perimeter lies across the limb, and the centres of the sections next to it are followed both ways.
Everything is in the space of the surface (contour_ops.Surface).
'''

import math
from collections import namedtuple

import numpy as np
from mathutils import Vector

from .contour_ops import plane_basis
from .guide_curve import across

RAYS = 32
CIRCLE = np.array([(math.cos(2 * math.pi * k / RAYS), math.sin(2 * math.pi * k / RAYS)) for k in range(RAYS)])
DIRECTIONS = 12
MIN_FOUND = 0.6                         # share of the rays that must hit for a usable section
MIN_COHERENCE = 0.5                     # below this the picked normals point all around the limb
TILT = 0.35
STRIDES = ((0.35, TILT), (0.2, 0.8), (0.35, 1.2))       # (step in thicknesses, tilt), the later ones for corners
STEPS = 5
MAX_GROWTH = 1.45                       # perimeter ratio between steps that means another body part was reached
BENT = math.radians(15)                 # from here the bones tell the outer side, below it the picked side does
JOINT_BENT = math.radians(40)           # from here the bone lines meet precisely enough to place the joint
FOLDED = math.radians(140)              # a sharper bend than this is not trusted

# upper / lower: unit vectors from the joint along the bones; size: thickness of the limb;
# sure: False when the directions are a guess the user should look at
Frame = namedtuple('Frame', 'center upper lower outer size sure')


class FrameError(ValueError):
    '''No limb around the picked place.'''


def bend(upper, lower):
    '''Bend of the joint in radians, 0 for a straight limb.'''
    return math.pi - upper.angle(lower)


def _section(surface, p, n, far):
    '''(centroid, perimeter) of the outline seen from p in the plane; missed rays take their neighbours' distance.'''
    _, u, v = plane_basis(n)
    r = np.full(RAYS, np.nan)
    for k, (a, b) in enumerate(CIRCLE.tolist()):
        hit = surface.raycast(p, u * a + v * b, far)
        if hit is not None: r[k] = hit[3]
    ok = np.nonzero(~np.isnan(r))[0]
    if len(ok) < RAYS * MIN_FOUND: raise FrameError('the section is open')
    P = np.interp(np.arange(RAYS), ok, r[ok], period=RAYS)[:, None] * CIRCLE
    Q = np.roll(P, -1, axis=0)
    x = P[:, 0] * Q[:, 1] - P[:, 1] * Q[:, 0]
    if x.sum() <= 0: raise FrameError('the section is empty')
    g = ((P + Q) * x[:, None]).sum(axis=0) / (3 * x.sum())
    return p + u * float(g[0]) + v * float(g[1]), float(np.linalg.norm(Q - P, axis=1).sum())


def _smallest(surface, c, d, far, tilt):
    '''(centroid, perimeter, normal) of the shortest section among d and four tilts of it.'''
    _, u, v = plane_basis(d)
    best = None
    for w in (Vector((0, 0, 0)), u * tilt, u * -tilt, v * tilt, v * -tilt):
        n = (d + w).normalized()
        try: g, length = _section(surface, c, n, far)
        except FrameError: continue
        if best is None or length < best[1]: best = (g, length, n)
    if best is None: raise FrameError('the section is open')
    return best


def _candidates(surface, c, n, far, elevations):
    '''At most three directions across n with the shortest sections, 30 degrees or more apart.'''
    _, u, v = plane_basis(n)
    found = []
    for e in elevations:
        for k in range(DIRECTIONS):
            a = math.pi * k / DIRECTIONS
            d = ((u * math.cos(a) + v * math.sin(a)) * math.cos(e) + n * math.sin(e)).normalized()
            try: found.append((_section(surface, c, d, far)[1], len(found), d))
            except FrameError: pass
    out = []
    for _, _, d in sorted(found):
        if all(abs(d.dot(o)) < 0.87 for o in out): out.append(d)
        if len(out) == 3: break
    return out


def _step(surface, q, d, size, last):
    '''(centroid, perimeter, normal, corner) of the next section along the limb.'''
    for stride, tilt in STRIDES:
        try: g, length, n = _smallest(surface, q + d * size * stride, d, 2.5 * size, tilt)
        except FrameError: continue
        if length <= last * MAX_GROWTH and (g - q).dot(d) > 0: return g, length, n, tilt != TILT
    raise FrameError('the limb ends here')


def _walk(surface, c, axis, far):
    '''Follow the limb both ways from c: (centre, [(last point, direction)] x 2, thickness, clean, whole).'''
    c, first, axis = _smallest(surface, _section(surface, c, axis, far)[0], axis, far, TILT)
    size, clean, whole, ends = first / math.pi, True, True, []
    for sign in (1, -1):
        d, points, last = axis * sign, [c], first
        for _ in range(STEPS):
            try: g, length, n, corner = _step(surface, points[-1], d, size, last)
            except FrameError: break
            clean = clean and not corner
            d = ((g - points[-1]).normalized() + (n if n.dot(d) > 0 else -n)).normalized()
            points.append(g)
            last = max(length, first * 0.8)
        if len(points) < 3: raise FrameError('the limb is too short here')
        if len(points) < 4: whole = False
        ends.append((points[-1], (points[-1] - points[len(points) // 2 if len(points) > 4 else 1]).normalized()))
    if bend(ends[0][1], ends[1][1]) > FOLDED: whole = False
    return c, ends, size, clean and whole, whole


def _joint(c, ends, size):
    '''Where the two bone lines come closest; c when that is not next to it.'''
    (a, d0), (b, d1) = ends
    k, w = d0.dot(d1), a - b
    f = 1 - k * k
    s, t = (k * d1.dot(w) - d0.dot(w)) / f, (d1.dot(w) - k * d0.dot(w)) / f
    p = (a + d0 * s + b + d1 * t) / 2
    return p if (p - c).length < 1.5 * size else c


def _thickness(surface, p, n):
    '''(middle, thickness) of the body under p.'''
    hit = surface.raycast(p - n * (1e-4 * surface.size), -n)
    if hit is None: raise FrameError('there is nothing behind the picked place')
    return (hit[0] + p) / 2, (hit[0] - p).length


def _pick(surface, hits):
    '''(middle, normal, thickness, sure) of the picked hits.'''
    if len(hits) > 1:
        p = sum((Vector(h[0]) for h in hits), Vector((0, 0, 0))) / len(hits)
        total = sum((Vector(h[1]).normalized() * h[2] for h in hits), Vector((0, 0, 0)))
        if total.length < MIN_COHERENCE * sum(h[2] for h in hits):
            n = Vector(hits[0][1]).normalized()
            a, b = surface.raycast(p, n), surface.raycast(p, -n)
            if a is None or b is None: raise FrameError('the picked faces do not surround a limb')
            return (a[0] + b[0]) / 2, n, a[3] + b[3], False
        n = total.normalized()
        near = surface.nearest(p)
        return *_middle(surface, near[0] if near else p, n), True
    p, n = Vector(hits[0][0]), Vector(hits[0][1]).normalized()
    size = _thickness(surface, p, n)[1]
    _, u, v = plane_basis(n)
    total = Vector((0, 0, 0))
    for k in range(16):
        a, r = k * 2.39996, 0.18 * size * math.sqrt((k + 0.5) / 16)
        hit = surface.raycast(p + n * 0.3 * size + (u * math.cos(a) + v * math.sin(a)) * r, -n, size)
        if hit is not None and hit[1].dot(n) > 0: total += hit[1].normalized()
    return *_middle(surface, p, total.normalized() if total.length > 1e-6 else n), True


def _middle(surface, p, n):
    '''(middle, normal, thickness), the order _pick returns.'''
    c, size = _thickness(surface, p, n)
    return c, n, size


def _follow(surface, c, n, size):
    '''The first whole _walk among the candidate axes, with whether it was the very first and a clean one.'''
    far, tried, weak = 2.5 * size, [], None
    for coarse in _candidates(surface, c, n, far, (0.0,)):
        try: base = _section(surface, c, coarse, far)[0]
        except FrameError: continue
        for d in _candidates(surface, base, n, far, (-0.5, 0.0, 0.5)):
            if any(abs(d.dot(o)) > 0.9 for o in tried): continue
            tried.append(d)
            try: found = _walk(surface, base, d, far)
            except FrameError: continue
            if found[4]: return found, found[3] and len(tried) == 1
            weak = weak or found
        if len(tried) > 6: break
    return weak, False


def estimate(surface, hits, *, along=None):
    '''
    The Frame at the picked `hits` [(point, outward normal, area)]; one hit is a click, whose normal is
    averaged over a small disc. `along` is a rough upper-to-lower direction (the last frame's, or one of
    the view): it decides which end is the upper one, and is the axis when none is found.
    Raises FrameError when there is no body behind the hits.
    '''
    if not hits: raise FrameError('nothing is picked')
    c, n, size, sure = _pick(surface, hits)
    found, clean = _follow(surface, c, n, size)
    if found is None:
        lower = across(Vector(along) if along is not None else plane_basis(n)[1], n)
        return Frame(c, -lower, lower, n, size, False)
    c, ends, size, _, _ = found
    if along is not None and (ends[1][1] - ends[0][1]).dot(Vector(along)) < 0: ends.reverse()
    (_, upper), (_, lower) = ends
    angle = bend(upper, lower)
    if angle > JOINT_BENT: c = _joint(c, ends, size)
    outer = -(upper + lower) if angle > BENT else n
    return Frame(c, upper, lower, across(outer, (lower - upper).normalized()), size, sure and clean)
