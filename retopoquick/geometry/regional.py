'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson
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
Regional Auto Retopo core (hover smart fill): the empty regions of the target and their fill.
No UI, no drawing; the RF layer (rf/rf_regional.py) and tests use it.

    target topology -> closed loops of boundary / wire edges (helper_ops.edge_paths)
        -> Region (ordered loop, plane, area, status: VALID / NOT_EMPTY / SELF_INTERSECTING / TOO_SMALL)
    a VALID region -> patch_solver.extract (HOLES) -> patch_solver.solve (candidates, quality score,
        validation incl. mirror) -> the best valid solution (preview data, commit)

Regions come from the topology, not from the selection: the first click of a double-click
changes the selection, the region under the cursor must not depend on it.
'''

from mathutils import Vector

from . import helper_ops
from . import patch_solver
from . import cleanup

VALID, NOT_EMPTY, SELF_INTERSECTING, TOO_SMALL = 'VALID', 'NOT_EMPTY', 'SELF_INTERSECTING', 'TOO_SMALL'
MESSAGES = {
    NOT_EMPTY: 'this loop is the outside of existing faces, not an empty region',
    SELF_INTERSECTING: 'the boundary crosses itself',
    TOO_SMALL: 'the boundary needs at least 3 edges',
}


class Region:
    __slots__ = ('verts', 'edges', 'points', 'normal', 'area', 'center', 'status', 'key')

    def __init__(self, verts, edges, points):
        self.verts, self.edges, self.points = verts, edges, points
        n = Vector((0.0, 0.0, 0.0))
        for a, b in zip(points, points[1:] + points[:1]): n += a.cross(b)
        self.area = n.length / 2
        self.normal = n.normalized() if n.length > 1e-12 else Vector((0, 0, 1))
        self.center = sum(points, Vector()) / len(points)
        self.status = None                                     # see classify()
        self.key = tuple(sorted(hash(v) for v in verts))       # hash(): the C pointer, stable

    @property
    def valid(self): return self.status == VALID

    @property
    def message(self): return MESSAGES.get(self.status, '')


def _plane(points, normal):
    u = (points[1] - points[0])
    u = (u - normal * u.dot(normal))
    if u.length < 1e-12: u = normal.orthogonal()
    u.normalize()
    w = normal.cross(u)
    return lambda p: (p.dot(u), p.dot(w))


def inside_polygon(pt, poly):
    '''Point (x, y) inside a 2D polygon [(x, y), ...] (even-odd rule).'''
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]; x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / ((y1 - y0) or 1e-30) + x0:
            inside = not inside
    return inside


def classify(region, to_world):
    """Sets region.status (the checks cost O(n^2) on long loops: done once, when needed)."""
    if region.status is not None: return region.status
    pts, es = region.points, region.edges
    if len(pts) < 3:
        region.status = TOO_SMALL
    elif cleanup._self_intersecting(pts):
        region.status = SELF_INTERSECTING
    else:
        # empty = the faces next to the loop are outside it (a hole); inside = the outline of a patch
        P = _plane(pts, region.normal)
        poly = [P(p) for p in pts]
        inner = outer = 0
        for e in es:
            for f in e.link_faces:
                c = Vector(to_world(f.calc_center_median()))
                if inside_polygon(P(c), poly): inner += 1
                else: outer += 1
        region.status = NOT_EMPTY if inner > outer else VALID
    return region.status


def find_regions(bme, to_world, *, classify_all=True):
    """Closed loops of boundary / wire edges; classified now, or later with classify() (layer: on hover)."""
    edges = [e for e in bme.edges if len(e.link_faces) <= 1 and not e.hide]
    out = []
    for verts, closed in helper_ops.edge_paths(edges):
        if not closed: continue
        es = [next(e for e in a.link_edges if e.other_vert(a) is b) for a, b in zip(verts, verts[1:] + verts[:1])]
        r = Region(verts, es, [Vector(to_world(v.co)) for v in verts])
        if classify_all: classify(r, to_world)
        out.append(r)
    return out


def solve(bme, region, settings, *, to_world, to_local, project=None, mirror_axes=(), mirror_threshold=0.0):
    """
    The best valid fill for a region: (solution or None, input, message). The Patch Solver ranks
    its candidates by quality (quads, spacing, aspect, poles, triangles, flow) and validates them
    against the current mesh (duplicates, overlaps, winding, mirror). A boundary without clear
    corners (organic shapes) is also tried with other corner angles; the best valid candidate of
    all attempts wins. The mesh is not changed.
    """
    if not region.valid: return None, None, region.message
    best, best_pin, why = None, None, ''
    for angle in dict.fromkeys((settings.split_angle, 150.0, 90.0, 179.0)):
        st = patch_solver.Settings(split_angle=angle)
        pin = patch_solver.extract(bme, edges=region.edges, to_world=to_world, settings=st)
        if pin.kind != 'HOLES':
            why = pin.message or f'not a single closed boundary ({pin.kind})'
            continue
        sols = patch_solver.solve(bme, pin, st, to_world=to_world, to_local=to_local, project=project,
                                  mirror_axes=mirror_axes, mirror_threshold=mirror_threshold)
        valid = [s for s in sols if s.valid]
        if not valid:
            why = why or (sols[0].problems[0] if sols and sols[0].problems else 'no solution for this boundary')
            continue
        if best is None or valid[0].score < best.score: best, best_pin = valid[0], pin
    if best is None: return None, None, f'cannot fill this region: {why}'
    return best, best_pin, ''
