# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
'''
Presets of the Anatomical Topology tool: topology the user modelled, put on another place of a source.

    make / read         faces, or the data of a file, in; a checked Shape out
    mark_points,        what the user can set later: vertices that become handles, bands of loops
    mark_loops          whose number can change
    Placed              the widget of a preset: an Elbow with the name, the pulls on the handles, the numbers
    guess, drag, build  as in anatomy_elbow.py

A Shape is one of two. A tube goes around a limb: every vertex is an angle and a way along the axis, so it
follows a limb that is bent in another way. A patch lies on the surface: it keeps its form and is pressed on.
A pulled handle takes the vertices around it along (Wendland's function, nothing moves past its reach).
'''

import heapq
import json
import math
from collections import Counter, defaultdict, namedtuple
from dataclasses import asdict, dataclass, replace

import numpy as np
from mathutils import Vector

from . import anatomy_elbow
from .anatomy import bend
from .anatomy_elbow import Elbow, Handle, Sleeve, _between, _borders_at, _exact, _finish, _folded, _reasons, _stations
from .anatomy_join import around, join, weld
from .guide_curve import Station, across
from .guide_strip import ERROR, WARNING, Status, build as build_strip
from .patch_solver import Build

VERSION = 1
MAX_VERTS, MAX_POINTS, MAX_LOOPS, MAX_COUNT = 5000, 32, 4, 64
MAX_NAME = 40
FLAT = 0.5                              # sum of the face normals over the area: above it the shape is a patch
LEVELS = 17                             # cuts along a tube that give its axis
END_CUTS, FAN_CUTS, COLUMNS = 4, 7, 64  # cuts of the source for a tube, and the points on each
BENT = math.radians(15)                 # from here the bend of a tube tells its outer side
REACH = 0.75                            # of the size of the shape: how far a handle takes vertices along
SAME = 1e-4                             # of the size of the shape: closer is the same vertex

Loop = namedtuple('Loop', 'name path')
# `coords`: n x 3 (see Shape), `rings`: open loops by index, a tube has the upper and the lower one, a patch the outer one first
Mesh = namedtuple('Mesh', 'coords faces rings normals')


class PresetError(ValueError):
    '''Faces, or a file, that cannot be a preset.'''


# ----------------------------------------------------------------------------- plain topology

def _around(f): return zip(f, f[1:] + f[:1])


def _oriented(faces):
    '''The faces with one winding; PresetError when they are not one sheet.'''
    at = defaultdict(list)
    for i, f in enumerate(faces):
        for e in _around(f): at[frozenset(e)].append(i)
    if any(len(v) > 2 for v in at.values()): raise PresetError('an edge has more than two faces')
    out, todo = {0: faces[0]}, [0]
    while todo:
        i = todo.pop()
        for a, b in _around(out[i]):
            for j in at[frozenset((a, b))]:
                if j == i: continue
                if j not in out:
                    out[j] = faces[j][::-1] if (a, b) in _around(faces[j]) else faces[j]
                    todo.append(j)
                elif (a, b) in _around(out[j]): raise PresetError('the faces have no common side')
    if len(out) != len(faces): raise PresetError('the faces are not connected, a preset is one piece')
    return [out[i] for i in range(len(faces))]


def _rings(faces):
    '''The open loops, each in the direction of its faces.'''
    directed = {e for f in faces for e in _around(f)}
    after = {}
    for a, b in directed:
        if (b, a) in directed: continue
        if a in after: raise PresetError('two open edges meet in one vertex')
        after[a] = b
    out = []
    while after:
        ring = [next(iter(after))]
        while ring[-1] in after: ring.append(after.pop(ring[-1]))
        out.append(ring[:-1])
    return out


def _band(faces, path):
    '''
    (columns, cyclic): the vertices along the path and along every edge row beside it, to the open edge or
    around. PresetError where the loops the path crosses do not run on in quads.
    '''
    sides = {e: (f, k) for f in faces for k, e in enumerate(_around(f))}
    def beside(column):
        row = []
        for a, b in zip(column, column[1:]):
            f, k = sides.get((a, b), (None, 0))
            row.append(None if f is None else (f[k - 1], f[(k + 2) % len(f)]) if len(f) == 4 else ())
        if not any(x is not None for x in row): return None
        if not all(row) or any(p[1] != q[0] for p, q in zip(row, row[1:])): raise PresetError('these loops run into a pole or a triangle')
        return [row[0][0], *(p[1] for p in row)]
    out, seen = [list(path)], set(path)
    for back in (False, True):
        column = out[0][::-1] if back else out[-1]
        while (column := beside(column)) is not None:
            row = column[::-1] if back else column
            if row == out[0] and not back: return out, True
            if not seen.isdisjoint(row): raise PresetError('these loops cross themselves')
            seen.update(row)
            out.insert(0, row) if back else out.append(row)
    return out, False


def _resampled(coords, faces, columns, cyclic, count):
    '''The coordinates and faces with `count` edges in the columns of a band.'''
    n, new = len(coords), []
    rows = []
    for c in columns:
        P = coords[c]
        way = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))])
        t = np.linspace(0, way[-1], count + 1)[1:-1]
        rows.append([c[0], *range(n + len(new), n + len(new) + count - 1), c[-1]])
        new += list(np.stack([np.interp(t, way, P[:, k]) for k in range(3)], axis=1))
    old = {frozenset((a, b, d, c)) for p, q in zip(columns, columns[1:] + columns[:cyclic]) for a, b, c, d in zip(p, p[1:], q, q[1:])}
    faces = [f for f in faces if frozenset(f) not in old]
    for p, q in zip(rows, rows[1:] + rows[:cyclic]): faces += [(a, b, d, c) for a, b, c, d in zip(p, p[1:], q, q[1:])]
    return np.vstack([coords, *new]) if new else coords, faces


def _normals(P, faces):
    '''The area vector at every vertex.'''
    F = np.array([f if len(f) == 4 else (*f, f[2]) for f in faces])
    n = np.cross(P[F[:, 2]] - P[F[:, 0]], P[F[:, 3]] - P[F[:, 1]]) / 2
    out = np.zeros_like(P)
    for f, k in zip(faces, n): out[list(f)] += k
    return out, n


# ----------------------------------------------------------------------------- the shape

class Shape:
    '''
    A checked preset. `verts` (n x 3) where they were modelled, `faces`, `points` (vertex indices of the handles),
    `loops` [Loop]. `tube`: whether it goes around a limb; `size`: thickness of a tube, extent of a patch; `ways`: the
    lengths above and below the joint. `coords`: of a tube (cos, sin of the angle from the outer side, way along the
    axis from -1 to 1 with the joint at 0), of a patch (right, up, out) from its middle.
    '''

    def __init__(self, verts, faces, points=(), loops=()):
        self.verts = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
        if not faces: raise PresetError('there are no faces')
        if len(self.verts) > MAX_VERTS: raise PresetError(f'more than {MAX_VERTS} vertices')
        if not np.isfinite(self.verts).all() or np.abs(self.verts).max() > 1e9: raise PresetError('a coordinate is not a number')
        if any(len(f) not in (3, 4) or len(set(f)) != len(f) for f in faces): raise PresetError('only quads and triangles can be used')
        if {i for f in faces for i in f} != set(range(len(self.verts))): raise PresetError('a face or a vertex is missing')
        self.faces = _oriented([tuple(f) for f in faces])
        self.extent = float(np.linalg.norm(np.ptp(self.verts, axis=0)))
        rings = _rings(self.faces)
        if not rings: raise PresetError('the shape is closed, it needs an open edge')
        self._open = len(rings)
        _, n = _normals(self.verts, self.faces)
        area = np.linalg.norm(n, axis=1).sum()
        if area <= 1e-12 * self.extent ** 2: raise PresetError('the faces have no area')
        self.tube = len(rings) == 2 and float(np.linalg.norm(n.sum(axis=0)) / area) < FLAT
        self.points = tuple(points)
        self.loops = ()
        self._cache = (None, None)
        (self._as_tube if self.tube else self._as_patch)(rings, n)
        if len(self.points) > MAX_POINTS: raise PresetError(f'at most {MAX_POINTS} points')
        if not all(0 <= i < len(self.verts) for i in self.points): raise PresetError('a point is missing')
        bands = []
        for name, path in loops:
            bands.append(self._checked(name, path, bands))
            self.loops += (Loop(name, tuple(path)),)
        self._bands = bands
        if bands: self.at((1,) * len(bands))

    def _checked(self, name, path, bands):
        '''The band of a path that can be a number.'''
        if len(self.loops) >= MAX_LOOPS: raise PresetError(f'at most {MAX_LOOPS} loop counts')
        if not 2 <= len(path) <= MAX_COUNT + 1 or len(set(path)) != len(path) or not all(0 <= i < len(self.verts) for i in path):
            raise PresetError('select edges in a row that go across the loops')
        columns, cyclic = _band(self.faces, path)
        if len(columns) < 2: raise PresetError('select edges in a row that go across the loops')
        edges = {frozenset(e) for c in columns for e in zip(c, c[1:])}
        if any(edges & other for *_, other in bands): raise PresetError('these loops have a count already')
        return columns, cyclic, edges

    def _as_patch(self, rings, n):
        '''Middle, up side and coordinates of a patch.'''
        out = Vector(n.sum(axis=0))
        if out.length < 1e-6 * self.extent ** 2: raise PresetError('the faces look to all sides, leave one end of the shape open')
        out.normalize()
        up = across(Vector((0, 0, 1)) if abs(out.z) < 0.9 else Vector((0, 1, 0)), out)
        area = np.linalg.norm(n, axis=1)
        middle = (np.array([self.verts[list(f)].mean(axis=0) for f in self.faces]) * area[:, None]).sum(axis=0) / area.sum()
        self.coords = (self.verts - middle) @ np.array([up.cross(out), up, out]).T
        self.size = float(np.ptp(self.coords, axis=0).max())
        self.ways = (self.size / 2, self.size / 2)

    def _as_tube(self, rings, n):
        '''Axis, joint, outer side and coordinates of a tube.'''
        upper, lower = sorted(rings, key=lambda r: -self.verts[r][:, 2].mean())
        a, b = self._way(upper), self._way(lower)
        t = a / (a + b)
        axis, length = self._axis(t, upper, lower)
        way = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(axis, axis=0), axis=1))])
        if way[-1] < 1e-6 * self.extent: raise PresetError('the open ends lie in each other')
        chord = (axis[-1] - axis[0]) / max(np.linalg.norm(axis[-1] - axis[0]), 1e-30)
        off = axis - axis[0] - np.outer((axis - axis[0]) @ chord, chord)
        k = int(np.argmax(np.linalg.norm(off, axis=1)))
        bent = 0 < k < LEVELS - 1 and bend(Vector(axis[0] - axis[k]), Vector(axis[-1] - axis[k])) > BENT
        joint = way[k] if bent else way[-1] / 2
        at = np.interp(t, np.linspace(0, 1, LEVELS), way)
        middle = np.stack([np.interp(at, way, axis[:, i]) for i in range(3)], axis=1)
        slope = np.gradient(axis, way, axis=0)
        tangent = np.stack([np.interp(at, way, slope[:, i]) for i in range(3)], axis=1)
        tangent /= np.linalg.norm(tangent, axis=1)[:, None]
        spoke = self.verts - middle
        spoke -= (spoke * tangent).sum(axis=1)[:, None] * tangent
        unit = spoke / np.maximum(np.linalg.norm(spoke, axis=1), 1e-30)[:, None]
        outer = off[k] if bent else unit.mean(axis=0)
        if not bent and np.linalg.norm(outer) < 0.02: outer = np.array((0.0, -1.0, 0.0))
        u = across(Vector(outer), Vector(chord))
        U = np.asarray(u) - (tangent @ np.asarray(u))[:, None] * tangent
        U /= np.maximum(np.linalg.norm(U, axis=1), 1e-30)[:, None]
        x, y = (unit * U).sum(axis=1), (unit * np.cross(tangent, U)).sum(axis=1)
        self.coords = np.stack([x, y, np.where(at < joint, (at - joint) / joint, (at - joint) / (way[-1] - joint))], axis=1)
        self.size, self.ways = float(np.median(length)) / math.pi, (float(joint), float(way[-1] - joint))
        centers = np.array([spoke[list(f)].mean(axis=0) for f in self.faces])
        if (n * centers).sum() < 0: self.faces = [f[::-1] for f in self.faces]
        self._upper = set(upper)

    def _way(self, ring):
        '''The shortest way along the edges from a loop to every vertex.'''
        near = defaultdict(set)
        for f in self.faces:
            for a, b in _around(f): near[a].add(b); near[b].add(a)
        V, best = self.verts, np.full(len(self.verts), np.inf)
        best[ring] = 0
        todo = [(0.0, i) for i in ring]
        while todo:
            d, i = heapq.heappop(todo)
            if d > best[i]: continue
            for j in near[i]:
                e = d + float(np.linalg.norm(V[i] - V[j]))
                if e < best[j]: best[j] = e; heapq.heappush(todo, (e, j))
        return best

    def _axis(self, t, upper, lower):
        '''The middles of the lines of equal `t`, and how long the lines are.'''
        T = np.array([x for f in self.faces for x in ((f[:3],) if len(f) == 3 else (f[:3], (f[0], f[2], f[3])))])
        V, middles, lengths = self.verts, [], []
        for level in np.linspace(0, 1, LEVELS):
            if level in (0, 1):
                ring = upper if level == 0 else lower
                p, q = V[ring], V[ring[1:] + ring[:1]]
            else:
                p, q = [], []
                for tri in T[(t[T].min(axis=1) < level) & (t[T].max(axis=1) >= level)]:
                    ends = [V[a] + (V[b] - V[a]) * ((level - t[a]) / (t[b] - t[a])) for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))
                            if (t[a] < level) != (t[b] < level)]
                    p.append(ends[0]); q.append(ends[1])
                p, q = np.array(p), np.array(q)
            size = np.linalg.norm(q - p, axis=1)
            middles.append(((p + q) / 2 * size[:, None]).sum(axis=0) / size.sum())
            lengths.append(size.sum())
        return np.array(middles), np.array(lengths)

    @property
    def counts(self):
        '''The loop counts as modelled.'''
        return tuple(len(l.path) - 1 for l in self.loops)

    def at(self, counts):
        '''The Mesh with these loop counts.'''
        if self._cache[0] == counts: return self._cache[1]
        coords, faces = self.coords, self.faces
        for (columns, _, _), was, count in zip(self._bands, self.counts, counts):
            if count == was: continue
            used, sides = {i for f in faces for i in f}, {e for f in faces for x in _around(f) for e in (x, x[::-1])}
            path = next(c for c in columns if used.issuperset(c) and all(e in sides for e in zip(c, c[1:])))
            coords, faces = _resampled(coords, faces, *_band(faces, path), count)
        used = sorted({i for f in faces for i in f})
        to = {old: new for new, old in enumerate(used)}
        coords, faces = coords[used], [tuple(to[i] for i in f) for f in faces]
        rings = _rings(faces)
        if len(rings) != self._open or min(map(len, rings)) < 3: raise PresetError('leave two edges of every loop out of the loop counts')
        if self.tube:
            rings.sort(key=lambda r: coords[r][:, 2].mean())
            rings[1].reverse()
            normals = None
        else:
            rings.sort(key=lambda r: -np.linalg.norm(coords[r] - coords[r[1:] + r[:1]], axis=1).sum())
            normals = _normals(coords, faces)[0]
            normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-30)[:, None]
        self._cache = counts, Mesh(coords, faces, rings, normals)
        return self._cache[1]

    def data(self):
        '''What a file holds.'''
        return {'version': VERSION, 'verts': np.round(self.verts, 7).tolist(), 'faces': [list(f) for f in self.faces], 'points': list(self.points),
                'loops': [{'name': l.name, 'path': list(l.path)} for l in self.loops]}

    def find(self, positions):
        '''The vertices at these places; PresetError when one has none.'''
        out = []
        for p in positions:
            d = np.linalg.norm(self.verts - np.asarray(p), axis=1)
            i = int(np.argmin(d))
            if d[i] > SAME * self.extent: raise PresetError('the selection is not on the preset; after a change of its mesh use Update first')
            out.append(i)
        return out


def _bad(): raise PresetError('it is damaged')


def _whole(values):
    '''The values as a tuple; PresetError unless all of them are whole numbers.'''
    return tuple(values) if all(type(v) is int for v in values) else _bad()


def read(data):
    '''The Shape of a file's data; PresetError when it cannot be one.'''
    try:
        if data['version'] != VERSION: raise PresetError('it was made by another version')
        verts, faces = data['verts'], data['faces']
        if len(verts) > MAX_VERTS or len(faces) > 2 * MAX_VERTS: raise PresetError(f'more than {MAX_VERTS} vertices')
        if any(len(v) != 3 for v in verts): _bad()
        loops = [(str(l['name'])[:MAX_NAME], _whole(l['path'])) for l in data['loops']]
        return Shape(verts, [_whole(f) for f in faces], _whole(data['points']), loops)
    except PresetError: raise
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as x: raise PresetError('it is damaged') from x


def _same_mesh(faces, like):
    '''The vertex of `faces` for every vertex of `like` when they are one mesh, in the order of either; None when they are not.'''
    for order in (range(max(map(max, like)) + 1), dict.fromkeys(i for f in like for i in f)):
        to = {old: new for new, old in enumerate(order)}
        if faces == [tuple(to[i] for i in f) for f in like]: return to


def make(verts, faces, like=None, looks=None):
    '''
    The Shape of these faces, with the points and the loop counts of the Shape `like` it replaces, where they still fit: on
    the same vertices when the mesh was only moved, else on the nearest ones.
    `looks`: a direction per face that is out of the surface, a patch is turned to most of them.
    '''
    shape = Shape(verts, faces)
    if looks is not None and not shape.tube and (_normals(shape.verts, shape.faces)[1] * np.asarray(looks)).sum() < 0:
        shape = Shape(verts, [f[::-1] for f in shape.faces])
    if like is None: return shape
    to = _same_mesh(shape.faces, like.faces)
    near = lambda ids: [to[i] if to else int(np.argmin(np.linalg.norm(shape.verts - like.verts[i], axis=1))) for i in ids]
    shape = Shape(shape.verts, shape.faces, dict.fromkeys(near(like.points)))
    for name, path in like.loops:
        try: shape = mark_loops(shape, near(path), name)
        except PresetError: pass
    return shape


def mark_points(shape, ids):
    '''The Shape with these vertices as handles too.'''
    return Shape(shape.verts, shape.faces, dict.fromkeys((*shape.points, *ids)), shape.loops)


def mark_loops(shape, path, name):
    '''The Shape with the number of edges in this path as a setting.'''
    return Shape(shape.verts, shape.faces, shape.points, (*shape.loops, Loop(name, tuple(path))))


def chain(edges):
    '''The vertices along edges in a row; PresetError when they are not one row with two ends.'''
    near = defaultdict(list)
    for a, b in edges: near[a].append(b); near[b].append(a)
    ends = [i for i, n in near.items() if len(n) == 1]
    if len(ends) != 2: raise PresetError('select edges in a row that go across the loops')
    out, last = [ends[0]], None
    while out[-1] != ends[1]:
        step = [i for i in near[out[-1]] if i != last]
        last = out[-1]
        out.append(step[0])
    if len(out) != len(near) or max(map(len, near.values())) > 2: raise PresetError('select edges in a row that go across the loops')
    return out


# ----------------------------------------------------------------------------- the widget

@dataclass(frozen=True)
class Placed(Elbow):
    '''A preset on a limb or on a surface. Of a patch `outer` points out of the surface and `upper`, `lower` are the ends of its
    height. `pulls`: how far every point was dragged; `counts`: the number of every loop setting.'''
    preset: str = ''
    pulls: tuple = ()
    counts: tuple = ()


def loads(text):
    '''The Elbow or the Placed in a JSON text; ValueError when it is damaged.'''
    try:
        d = json.loads(text)
        if 'preset' not in d: return anatomy_elbow.loads(text)
        extra = {'preset': str(d.pop('preset')), 'pulls': tuple(tuple(float(v) for v in p) for p in d.pop('pulls')), 'counts': _whole(d.pop('counts'))}
        if any(len(p) != 3 or not all(map(math.isfinite, p)) for p in extra['pulls']): _bad()
        return Placed(**asdict(anatomy_elbow.loads(json.dumps(d))), **extra)
    except (TypeError, KeyError, AttributeError, OverflowError) as x: raise ValueError(f'the stored preset cannot be read ({x})') from x


def moved(e, matrix, scale):
    '''The widget in the space `matrix` leads to; lengths grow by `scale`.'''
    out = anatomy_elbow.moved(e, matrix, scale)
    if not isinstance(e, Placed): return out
    turn = matrix.to_3x3()
    return replace(out, pulls=tuple(tuple(turn @ Vector(p)) for p in e.pulls))


def _carried(old, new):
    '''The widget `new` with its pulls turned and scaled as it was from `old`.'''
    if not new.pulls: return new
    k = (Vector(new.upper) - Vector(new.lower)).length / ((Vector(old.upper) - Vector(old.lower)).length or 1.0)
    return replace(new, pulls=tuple(map(tuple, (np.array(old.pulls) @ _frame(old).T @ _frame(new) * k).tolist())))


def flipped(e):
    '''The widget with its ends swapped.'''
    out = anatomy_elbow.flipped(e)
    return _carried(e, out) if isinstance(e, Placed) else out


def with_shape(e, shape):
    '''The widget with as many pulls and counts as the Shape has.'''
    pulls = e.pulls if len(e.pulls) == len(shape.points) else ((0.0, 0.0, 0.0),) * len(shape.points)
    counts = tuple(min(max(c, 1), MAX_COUNT) for c in e.counts) if len(e.counts) == len(shape.counts) else shape.counts
    return replace(e, pulls=pulls, counts=counts)


def guess_tube(name, shape, frame, **settings):
    '''A tube on a limb frame, as long as it was modelled relative to the thickness.'''
    e, k = anatomy_elbow.guess(frame), frame.size / shape.size
    ends = {way: tuple(Vector(e.center) + getattr(frame, way) * length * k) for way, length in zip(('upper', 'lower'), shape.ways)}
    return with_shape(Placed(**{**asdict(e), **ends, **settings}, preset=name), shape)


def guess_patch(name, shape, point, normal, up, **settings):
    '''A patch at a place of the surface, as large as it was modelled; `up` tells how it is turned.'''
    normal = Vector(normal).normalized()
    up = across(Vector(up), normal) * shape.ways[0]
    e = Placed(tuple(Vector(point) + up), tuple(point), tuple(Vector(point) - up), tuple(normal), 1.0, preset=name)
    return with_shape(replace(e, **settings), shape)


def fit_patch(e, shape, borders):
    '''The patch small enough for the open loop it is put in.'''
    mesh = shape.at(e.counts)
    P = _on_plane(e, shape, mesh.coords)[mesh.rings[0]]
    f = around(borders, _seat(e), P, least=0.4)
    if f is None: return e
    c = np.asarray(e.center)
    mine, theirs = (float(np.linalg.norm(X - c, axis=1).mean()) for X in (P, f.points))
    edge = 2 * math.pi * theirs / len(f.points)
    if mine <= theirs + edge * (0.4 if len(P) == len(f.points) else -0.5): return e
    k = max(theirs - edge, 0.55 * theirs) / mine
    return replace(e, **{n: tuple(Vector(e.center).lerp(Vector(getattr(e, n)), k)) for n in ('upper', 'lower')})


def handles(e, shape, spots=()):
    '''The Handles of the widget; `spots` are the places of its points (Sleeve.spots).'''
    out = anatomy_elbow.handles(e)
    if not shape.tube: out = [h for h in out if h.id not in ('hinge', 'zone')]
    return out + [Handle(f'point{i}', 'point', p, None) for i, (_, p) in enumerate(spots)]


def drag(e, handle, value, shape, spots=(), *, normal=None, alone=False):
    '''The widget after a pull on a handle. `normal`: of the source at the new place, a patch turns to it.'''
    e = with_shape(e, shape)
    if handle.startswith('point'):
        i = int(handle[5:])
        pull = tuple(Vector(value) - spots[i][0])
        return replace(e, pulls=e.pulls[:i] + (pull,) + e.pulls[i + 1:])
    if shape.tube or handle not in ('center', 'upper', 'lower'):
        out = anatomy_elbow.drag(e, handle, value, alone=alone)
        return _carried(e, out) if handle == 'hinge' else out
    c, half = Vector(e.center), Vector(e.upper) - Vector(e.lower)
    if handle == 'center':
        out = Vector(normal) if normal is not None else Vector(e.outer)
        half = Vector(e.outer).rotation_difference(out) @ half / 2
        return _carried(e, replace(e, center=tuple(value), upper=tuple(Vector(value) + half), lower=tuple(Vector(value) - half), outer=tuple(out.normalized())))
    way = Vector(value) - c
    way = (way - Vector(e.outer) * way.dot(Vector(e.outer))) * (1 if handle == 'upper' else -1)
    if way.length < 0.01 * half.length: return e
    return _carried(e, replace(e, upper=tuple(c + way), lower=tuple(c - way)))


# ----------------------------------------------------------------------------- on the source

def _seat(e):
    '''The station of a patch: its middle, looking out, the up side first.'''
    out = Vector(e.outer).normalized()
    return Station(Vector(e.center), out, across(Vector(e.upper) - Vector(e.lower), out), 0)


def _frame(e):
    '''The right, up and out directions of a widget as rows.'''
    st = _seat(e)
    return np.array([st.u.cross(st.tangent), st.u, st.tangent])


def _on_plane(e, shape, coords, turn_only=False):
    '''The coordinates of a patch, or directions in them, in space.'''
    R = _frame(e)
    if turn_only: return coords @ R
    k = (Vector(e.upper) - Vector(e.lower)).length / sum(shape.ways)
    return np.asarray(e.center) + coords @ R * k


def _pressed(surface, P, N, far):
    '''The places on the source along the normals, or next to them, and the normals there.'''
    Q, M = np.empty_like(P), np.empty_like(P)
    for i, (p, n) in enumerate(zip(map(Vector, P), map(Vector, N))):
        hits = [h for d in (n, -n) for h in (surface.raycast(p - d * 1e-5 * far, d, far),) if h is not None and h[1].dot(n) > 0]
        hit = min(hits, key=lambda h: h[3]) if hits else surface.nearest(p)
        Q[i], M[i] = hit[0], hit[1] if hit[1].dot(n) >= 0 else -hit[1]
    return Q, M


def _tube_cuts(e):
    '''[(way along the axis from -1 to 1, station)], or None when the bones fold.'''
    ends = _stations(replace(e, rows=3, extra=0))
    if ends is None: return None
    top, first, last, bottom = ends
    c, near = Vector(e.center), []
    for st, end in ((first, e.upper), (last, e.lower)): near.append(min((st.origin - c).length / (Vector(end) - c).length, 0.99))
    out = []
    for i in range(END_CUTS):
        f = i / END_CUTS
        out.append((-1 + (1 - near[0]) * f, Station(top.origin.lerp(first.origin, f), top.tangent, top.u, 0)))
    for i in range(FAN_CUTS):
        t = i / (FAN_CUTS - 1)
        o = c + (first.origin - c) * (1 - t) ** 2 + (last.origin - c) * t ** 2
        out.append((-near[0] * (1 - 2 * t) if t < 0.5 else near[1] * (2 * t - 1), _between(first, last, t, o)))
    for i in range(1, END_CUTS + 1):
        f = i / END_CUTS
        out.append((near[1] + (1 - near[1]) * f, Station(last.origin.lerp(bottom.origin, f), bottom.tangent, bottom.u, 0)))
    return out


class _Wrap:
    '''The source around a limb as a sheet: angle and way along the axis in, points out.'''

    def __init__(self, ways, rings):
        self.ways, sheet, self.middles = np.array(ways), [], []
        turns = 2 * math.pi * np.arange(COLUMNS) / COLUMNS
        for ring in rings:
            st, P = ring.station, np.asarray(ring.points)
            g = P.mean(axis=0)
            u, v = np.asarray(st.u), np.asarray(st.tangent.cross(st.u))
            a = np.arctan2((P - g) @ v, (P - g) @ u)
            sheet.append(np.stack([np.interp(turns, a, P[:, k], period=2 * math.pi) for k in range(3)], axis=1))
            self.middles.append(g)
        self.sheet, self.middles = np.array(sheet), np.array(self.middles)

    def _rows(self, s):
        i = np.clip(np.searchsorted(self.ways, s) - 1, 0, len(self.ways) - 2)
        return i, np.clip((s - self.ways[i]) / (self.ways[i + 1] - self.ways[i]), 0, 1)[:, None]

    def __call__(self, coords):
        '''(points, spokes from the axis).'''
        i, f = self._rows(coords[:, 2])
        turn = np.arctan2(coords[:, 1], coords[:, 0]) / (2 * math.pi) * COLUMNS % COLUMNS
        j = np.floor(turn).astype(int) % COLUMNS
        g, k = (turn - np.floor(turn))[:, None], (j + 1) % COLUMNS
        S = self.sheet
        P = (S[i, j] * (1 - g) + S[i, k] * g) * (1 - f) + (S[i + 1, j] * (1 - g) + S[i + 1, k] * g) * f
        return P, P - (self.middles[i] * (1 - f) + self.middles[i + 1] * f)


def _spread_pulls(P, spots, pulls, reach):
    '''The way every point goes when the spots go by their pulls.'''
    def near(A, B):
        r = np.minimum(np.linalg.norm(A[:, None] - B[None], axis=2) / reach, 1)
        return (1 - r) ** 4 * (4 * r + 1)
    return near(P, spots) @ np.linalg.solve(near(spots, spots) + 1e-9 * np.eye(len(spots)), pulls)


def _edge(P): return float(np.linalg.norm(P - np.roll(P, -1, axis=0), axis=1).mean())


def _tube_on(e, shape, mesh, surface, section, borders):
    '''(points, spokes, ends [(Facing, station, side, welded)], what puts coordinates on the source, problems).'''
    counts = [len(r) for r in mesh.rings]
    for retry in (True, False):
        cuts = _tube_cuts(e)
        if cuts is None: return None, None, [], None, [Status(ERROR, 'the bones fold onto each other')]
        strip = build_strip([st for _, st in cuts], lambda st: section(surface, st), count=COLUMNS)
        problems = _reasons(strip, len(cuts))
        if any(s.level >= ERROR for s in problems): return None, None, [], None, problems
        found, unmet = _borders_at(e, strip, borders, counts)
        short, ends = {}, []
        for (f, _), side, end, name, n in zip(found, (-1, 1), (0, -1), ('upper', 'lower'), counts):
            edge = strip.rings[end].length / n
            close = f is not None and f.distance < edge / 2
            if close and len(f.verts) != n and retry:
                bone = Vector(getattr(e, name)) - Vector(e.center)
                short[name] = tuple(Vector(e.center) + bone * max(1 - (edge - f.distance) / bone.length, 0.2))
            ends.append((f, strip.rings[end].station, side, close and len(f.verts) == n))
        if not short: break
        e = replace(e, **short)
    wrap = _Wrap([s for s, _ in cuts], strip.rings)
    return *wrap(mesh.coords), ends, wrap, problems + unmet


def _patch_on(e, shape, mesh, surface, borders):
    '''As _tube_on; the outer loop is the only end.'''
    size = (Vector(e.upper) - Vector(e.lower)).length
    P, out = _pressed(surface, _on_plane(e, shape, mesh.coords), _on_plane(e, shape, mesh.normals, True), size)
    ids = shape.points
    whole = shape.at(shape.counts)
    def place(coords):
        N = np.array([whole.normals[i] for i in ids])
        return _pressed(surface, _on_plane(e, shape, coords), _on_plane(e, shape, N, True), size)
    problems, ring = [], P[mesh.rings[0]]
    f, n, edge = around(borders, _seat(e), ring), len(ring), _edge(ring)
    if f and (len(f.verts) - n) % 2 and not e.triangle:
        problems.append(Status(ERROR, f'the {n} vertices of the preset cannot meet the {len(f.verts)} of the loop around it in quads: '
                                      'change a loop count or turn on Allow Triangle'))
        f = None
    welded = f is not None and f.distance < edge / 2 and len(f.verts) == n
    if f and f.distance < edge / 4 and not welded: problems.append(Status(ERROR, 'the loop around the preset is too close, make the preset smaller'))
    return P, out * size, [(f, _seat(e), -1, welded)], place, problems


def build(e, shape, surface, section=_exact, *, borders=(), to_world=None):
    '''The Sleeve of a preset on the surface, as anatomy_elbow.build; its `spots` are (place without a pull, place) of every point.'''
    e = with_shape(e, shape)
    B, mesh = Build(to_world), shape.at(e.counts)
    args = (e, shape, mesh, surface)
    P, outward, ends, place, problems = _tube_on(*args, section, borders) if shape.tube else _patch_on(*args, borders)
    if not e.sure: problems.append(Status(WARNING, 'the axis is a guess, check the handles'))
    if P is None: return Sleeve(B, ((), ()), problems)
    spots, rest, pulls = [], shape.coords[list(shape.points)], np.array(e.pulls).reshape(-1, 3)
    if len(rest):
        rest = place(rest)[0]
        spots = [(Vector(p), Vector(p + d)) for p, d in zip(rest, pulls)]
        if np.abs(pulls).max() > 0:
            P = P + _spread_pulls(P, rest, pulls, REACH * (Vector(e.upper) - Vector(e.lower)).length)
    for p in P: B.new(p)
    B.faces = list(mesh.faces)
    outward, locked = [Vector(o) for o in outward], [i for r in mesh.rings[len(ends):] for i in r]
    valence = Counter(i for x in {frozenset(x) for f in mesh.faces for x in _around(f)} for i in x)
    done = []
    for (f, st, side, welded), row in zip(ends, mesh.rings):
        if f and welded: weld(B, row, f)
        elif f:
            row = join(B, row, f, side, _edge(P[row]), plain=any(valence[i] > 3 for i in row))
            for i in range(len(outward), len(B.items)):
                away = B.pos(i) - st.origin
                if shape.tube: outward.append(away - st.tangent * away.dot(st.tangent))
                else: outward.append(_pressed(surface, np.array([B.pos(i)]), np.array([st.tangent]), away.length)[1][0])
        done.append(tuple(row))
        locked += row
    outward = [Vector(o) for o in outward]
    _finish(e, B, outward, locked, surface)
    folded = _folded(B, outward)
    if folded: problems.append(Status(ERROR, f'{folded} face(s) fold over, move the points or the ends or lower the loop counts'))
    out = Sleeve(B, tuple(done), problems, tuple(bool(f) for f, *_ in ends))
    out.spots = spots
    return out
