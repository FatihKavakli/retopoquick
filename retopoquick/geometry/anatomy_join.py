# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
'''
Joins the end rings of an Anatomical Topology sleeve to the open loops of the mesh around it.

    borders         the closed open loops of a BMesh in world space
    facing          the Border a station looks at, and how far away it is
    around          the Border a patch lies in
    phase           how far a ring turns to meet a Border of the same size vertex by vertex
    counts          vertices per row on the way from one count to another
    join            faces between a ring and a Border
    weld            the vertices of a Border in place of a ring

A row takes the difference between two counts back with 3-to-1 quad patterns, never two of them next to
each other: what does not fit goes to the next row, the first one right at the Border, away from the
joint. Two counts of which one is odd leave one triangle. The vertices of the mesh never move.
'''

import math
from collections import namedtuple

import numpy as np
from mathutils import Vector

from . import mesh_ops
from .guide_strip import BRANCH_RATIO, _area, _encloses, _flat, loop_length
from .patch_solver import connect_rows

# `verts` in walking order, `points` their world positions (n x 3), `lean` from the loop to its own faces (zero for a wire)
Border = namedtuple('Border', 'verts points lean')
# a Border seen from a station: `verts` and `points` counterclockwise about its tangent, `distance` along the axis
Facing = namedtuple('Facing', 'verts points distance')


def borders(bme, to_world):
    '''The Borders of a BMesh: closed loops of boundary or of wire edges, hidden ones left out.'''
    out = []
    for faces in (1, 0):
        for verts, closed in mesh_ops.boundary_loops([e for e in bme.edges if len(e.link_faces) == faces and not e.hide]):
            if not closed: continue
            points = np.array([tuple(to_world(v.co)) for v in verts])
            lean = Vector()
            for a, b in zip(verts, verts[1:] + verts[:1]) if faces else ():
                face = mesh_ops.edge_between(a, b).link_faces[0]
                lean += Vector(to_world(face.calc_center_median())) - Vector(to_world((a.co + b.co) / 2))
            out.append(Border(verts, points, lean))
    return out


def facing(found, station, side, size, low, high):
    '''
    The nearest Border around the axis of a station, between the distances `low` and `high` along it (`side` 1) or
    against it (-1), or None. `size` is the thickness of the limb: a loop of quite another size, or one whose own
    faces lie toward the station, belongs to something else.
    '''
    best, way = None, station.tangent * side
    for b in found:
        distance = float(((b.points - np.asarray(station.origin)) @ np.asarray(way)).mean())
        if not low <= distance <= high or (best and best.distance <= distance) or b.lean.dot(way) < 0: continue
        x, y = _flat(b.points, station)
        ratio = loop_length(b.points, True) / (math.pi * size)
        if not _encloses(x, y) or not 1 / BRANCH_RATIO <= ratio <= BRANCH_RATIO: continue
        turn = 1 if _area(x, y) > 0 else -1
        best = Facing(b.verts[::turn], b.points[::turn], distance)
    return best


def around(found, station, ring, *, least=0.9):
    '''
    The smallest Border around the outer loop `ring` (n x 3) of a patch, or None; the station is in the middle of the patch and
    looks out of the surface, `least` is how long the Border is at least beside the ring. Its `distance` is the mean gap between the two.
    '''
    best, size, length = None, float(np.linalg.norm(np.ptp(ring, axis=0))), loop_length(ring, True)
    for b in found:
        x, y = _flat(b.points, station)
        long = loop_length(b.points, True)
        if not _encloses(x, y) or not least <= long / length <= BRANCH_RATIO or (best and best[0] <= long): continue
        if abs(float(((b.points - np.asarray(station.origin)) @ np.asarray(station.tangent)).mean())) > size / 2: continue
        turn = 1 if _area(x, y) > 0 else -1
        dense = at(b.points, np.arange(8 * len(b.points)) / 8)
        gap = float(np.linalg.norm(ring[:, None] - dense[None], axis=2).min(axis=1).mean())
        best = long, Facing(b.verts[::turn], b.points[::turn], gap)
    return best and best[1]


def at(P, i):
    '''Points of the closed polygon P at fractional indices.'''
    k = np.floor(i).astype(int)
    f = (i - k)[:, None]
    return P[k % len(P)] * (1 - f) + P[(k + 1) % len(P)] * f


def _start(ring, points):
    '''The index of the Border point that belongs to the first one of the ring: the least sum of squared distances.'''
    n, m = len(ring), len(points)
    steps = np.arange(n) * (m / n)
    return min(range(m), key=lambda s: float(((at(points, s + steps) - ring) ** 2).sum()))


def phase(ring, points):
    '''The mean way along the ring to the Border points, in ring steps and half a one at most; 0 when the counts differ.'''
    if len(ring) != len(points): return 0.0
    off = np.roll(points, -_start(ring, points), axis=0) - ring
    along = np.roll(ring, -1, axis=0) - np.roll(ring, 1, axis=0)
    length = np.maximum(np.linalg.norm(along, axis=1), 1e-30)
    return min(max(float(((off * along).sum(axis=1) / length).mean() / (length.mean() / 2)), -0.5), 0.5)


def counts(n, m):
    '''Vertices per row from a ring of n to one of m, the steps are next to m.'''
    out = [m]
    while out[-1] != n:
        c = out[-1]
        if n > c: r = min(n, c + c // 2 * 2)
        else:
            r = max(n, (c + 1) // 2)
            while (c - r + 1) // 2 > r // 2 or (r != n and (c - r) % 2): r += 1
        out.append(r)
    return out[::-1]


def join(B, row, border, side, edge, *, plain=False):
    '''
    Faces in the Build from the ring `row` (point indices) out to a Facing, in rows of about `edge`; `side` as in
    facing(), `plain`: no pattern touches the ring, it has poles already. Returns the point indices of the Border.
    '''
    P = np.array([tuple(B.pos(i)) for i in row])
    s = _start(P, border.points)
    Q = np.roll(border.points, -s, axis=0)
    sizes = counts(len(P), len(Q))
    steps = max(1, len(sizes) - 1 + (plain and len(sizes) > 1), round(border.distance / edge))
    sizes = [len(P)] * (steps + 1 - len(sizes)) + sizes
    for j in range(1, steps + 1):
        if j == steps: after = [B.old(v) for v in border.verts[s:] + border.verts[:s]]
        else:
            k, f = np.arange(sizes[j]) / sizes[j], j / steps
            after = [B.new(p) for p in at(P, k * len(P)) * (1 - f) + at(Q, k * len(Q)) * f]
        connect_rows(B, *((row, after) if side > 0 else (after, row)), cyclic=True)
        row = after
    return row


def weld(B, row, border):
    '''Puts the vertices of a Facing in the Build in place of a ring with as many.'''
    s = _start(np.array([tuple(B.pos(i)) for i in row]), border.points)
    for k, i in enumerate(row):
        B.items[i] = v = border.verts[(s + k) % len(row)]
        B.index[v] = i
