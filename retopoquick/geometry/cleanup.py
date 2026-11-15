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
Mesh cleanup and topology repair (M20): one diagnostics / repair core for the standalone operators,
the Topology Health panel and any tool.

    analyze(bme, ...)  -> Report {category: [Issue]}       NEVER modifies the mesh
    repair(bme, op, report, ...) -> result                 explicit, one operation, validated
    (the caller runs it in one undo step and re-analyzes for the before / after counts)

An Issue lists the actual elements (verts / edges / faces), a severity in its topology context
(INFO: likely intentional, e.g. an open boundary or a valid concave quad; WARNING; ERROR: clearly
invalid; CRITICAL: breaks topology operations), the suggested repair, whether that repair is
destructive and how confident the classification is. Scope 'SELECTED' restricts analysis and
repairs to the selection. World space (non-uniform object scale is to_world). Reuses mesh_ops
(validation, edits), patch_solver (hole filling = AutoFill, no second fill algorithm),
relax_solver.good_corners / face_state (concavity / folds) and a caller-provided surface query.
'''

import math

import bmesh
from mathutils import Vector
from mathutils.kdtree import KDTree
from mathutils.geometry import intersect_line_line_2d

from . import mesh_ops
from . import relax_solver
from . import patch_solver

INFO, WARNING, ERROR, CRITICAL = 'INFO', 'WARNING', 'ERROR', 'CRITICAL'
SEVERITIES = (INFO, WARNING, ERROR, CRITICAL)

CATEGORIES = (
    'DUPLICATE_VERTS', 'DEGENERATE_EDGES', 'DEGENERATE_FACES', 'LOOSE_VERTS', 'LOOSE_EDGES',
    'SMALL_ISLANDS', 'NON_MANIFOLD_EDGES', 'NON_MANIFOLD_VERTS', 'FLIPPED_FACES', 'INTERIOR_FACES',
    'HOLES', 'OPEN_BOUNDARIES', 'NGONS', 'CONCAVE_FACES', 'NON_PLANAR_FACES', 'TRIANGLES',
    'SURFACE_DEVIATION',
)


class Issue:
    __slots__ = ('type', 'severity', 'verts', 'edges', 'faces', 'suggested', 'destructive', 'confidence', 'info')

    def __init__(self, type, severity, *, verts=(), edges=(), faces=(), suggested=None, destructive=True,
                 confidence='HIGH', info=None):
        self.type, self.severity = type, severity
        self.verts, self.edges, self.faces = list(verts), list(edges), list(faces)
        self.suggested, self.destructive, self.confidence = suggested, destructive, confidence
        self.info = info or {}

    def __repr__(self):
        return f'<Issue {self.type} {self.severity} v{len(self.verts)} e{len(self.edges)} f{len(self.faces)} {self.info}>'


class Settings:
    def __init__(self, *, merge_distance=1e-4, degenerate=1e-6, small_island_faces=4, planar_tolerance=5.0,
                 max_deviation=None, hole_max_edges=64, mirror_axes=(), mirror_threshold=0.0, to_local=None):
        self.merge_distance = merge_distance          # world units
        self.degenerate = degenerate                  # world length under which an edge is collapsed
        self.small_island_faces = small_island_faces  # islands with at most this many faces are reported
        self.planar_tolerance = planar_tolerance      # degrees between a face's triangle normals
        self.max_deviation = max_deviation            # world distance to the source (None: not checked)
        self.hole_max_edges = hole_max_edges          # holes larger than this are not auto-filled
        self.mirror_axes, self.mirror_threshold = tuple(mirror_axes), mirror_threshold
        self.to_local = to_local


class Report(dict):
    '''{category: [Issue]} + scope / settings it was made with.'''
    def count(self, cat): return len(self.get(cat, ()))
    def elements(self, cat):
        vs, es, fs = set(), set(), set()
        for i in self.get(cat, ()):
            vs.update(i.verts); es.update(i.edges); fs.update(i.faces)
        return vs, es, fs
    def summary(self):
        return {c: len(v) for c, v in self.items() if v}


# ----------------------------------------------------------------------------- helpers

def _newell(ps):
    n = Vector((0.0, 0.0, 0.0))
    for a, b in zip(ps, ps[1:] + ps[:1]):
        n.x += (a.y - b.y) * (a.z + b.z); n.y += (a.z - b.z) * (a.x + b.x); n.z += (a.x - b.x) * (a.y + b.y)
    return n


def _area(ps):
    return _newell(ps).length / 2


def _fan_area(ps):
    '''Unsigned area of the fan triangles: zero only when the face really has no area (a symmetric bow-tie
    has Newell area 0 but real edges: it is self-intersecting, not degenerate).'''
    ps = [Vector(p) for p in ps]
    return sum((b - ps[0]).cross(c - ps[0]).length for b, c in zip(ps[1:], ps[2:])) / 2


def _in_scope(scope):
    if scope == 'SELECTED':
        return (lambda v: v.select), (lambda e: e.select), (lambda f: f.select)
    return (lambda v: True), (lambda e: True), (lambda f: True)


def _components(faces):
    '''Connected face components (through edges), deterministic order.'''
    fs, out = set(faces), []
    for f0 in faces:
        if f0 not in fs: continue
        fs.discard(f0); comp, stack = [f0], [f0]
        while stack:
            f = stack.pop()
            for e in f.edges:
                for g in e.link_faces:
                    if g in fs: fs.discard(g); comp.append(g); stack.append(g)
        out.append(comp)
    return out


def _plane_normal(ps):
    '''Newell normal; a symmetric bow-tie has none (the halves cancel): then the largest fan triangle's.'''
    n = _newell(ps)
    if n.length < 1e-12:
        n = max(((b - ps[0]).cross(c - ps[0]) for b, c in zip(ps[1:], ps[2:])), key=lambda t: t.length)
    return n.normalized() if n.length > 1e-12 else None


def _self_intersecting(ps):
    '''A polygon whose edges cross (projected on its best-fit plane).'''
    n = _plane_normal(ps)
    if n is None: return False
    u = (ps[1] - ps[0]); u -= n * u.dot(n)
    if u.length < 1e-12: return False
    u.normalize(); w = n.cross(u)
    q = [Vector((p.dot(u), p.dot(w))) for p in ps]
    m = len(q)
    for i in range(m):
        for j in range(i + 1, m):
            if abs(i - j) <= 1 or (i == 0 and j == m - 1): continue
            h = intersect_line_line_2d(q[i], q[(i + 1) % m], q[j], q[(j + 1) % m])
            if h is not None: return True
    return False


def _fans(v):
    '''Number of face fans around a vertex (2+ = non-manifold "bow tie").'''
    faces = list(v.link_faces)
    if not faces: return 0
    seen, fans = set(), 0
    for f0 in faces:
        if f0 in seen: continue
        fans += 1
        stack = [f0]; seen.add(f0)
        while stack:
            f = stack.pop()
            for e in f.edges:
                if v not in e.verts or len(e.link_faces) != 2: continue
                for g in e.link_faces:
                    if g not in seen: seen.add(g); stack.append(g)
    return fans


def _mirror_side_ok(a, b, settings):
    '''Two vertices may merge: not across an enabled mirror plane (only the real side is authoritative).'''
    if not settings.mirror_axes or settings.to_local is None: return True
    la, lb = settings.to_local(a), settings.to_local(b)
    th = settings.mirror_threshold
    for ax in settings.mirror_axes:
        i = 'xyz'.index(ax)
        if (la[i] > th and lb[i] < -th) or (la[i] < -th and lb[i] > th): return False
    return True


# ----------------------------------------------------------------------------- analysis (non-destructive)

def analyze(bme, *, to_world, scope='ALL', settings=None, surface=None, categories=None):
    '''Report of the mesh's problems in scope. Does not modify the mesh (positions, topology, selection).'''
    st = settings or Settings()
    cats = set(categories) if categories else set(CATEGORIES)
    in_v, in_e, in_f = _in_scope(scope)
    W = {v: Vector(to_world(v.co)) for v in bme.verts}
    verts = [v for v in bme.verts if in_v(v)]
    edges = [e for e in bme.edges if in_e(e)]
    faces = [f for f in bme.faces if in_f(f)]
    R = Report()
    R.scope = scope
    R.settings = st
    add = lambda c, issue: R.setdefault(c, []).append(issue)

    if 'DUPLICATE_VERTS' in cats and verts:
        kd = KDTree(len(verts))
        for i, v in enumerate(verts): kd.insert(W[v], i)
        kd.balance()
        parent = list(range(len(verts)))
        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]; i = parent[i]
            return i
        for i, v in enumerate(verts):
            for _, j, d in kd.find_range(W[v], st.merge_distance):
                if j != i and _mirror_side_ok(W[v], W[verts[j]], st):
                    a, b = find(i), find(j)
                    if a != b: parent[b] = a
        groups = {}
        for i in range(len(verts)): groups.setdefault(find(i), []).append(verts[i])
        for g in groups.values():
            if len(g) < 2: continue
            dmax = max((W[a] - W[b]).length for a in g for b in g)
            add('DUPLICATE_VERTS', Issue('DUPLICATE_VERTS', ERROR if dmax == 0 else WARNING, verts=g, suggested='MERGE',
                                         info={'max distance': dmax}))

    if 'DEGENERATE_EDGES' in cats:
        for e in edges:
            l = (W[e.verts[0]] - W[e.verts[1]]).length
            if l <= st.degenerate:
                add('DEGENERATE_EDGES', Issue('DEGENERATE_EDGES', ERROR, verts=e.verts, edges=[e], suggested='COLLAPSE',
                                              info={'length': l}))

    for f in faces:
        ps = [W[v] for v in f.verts]
        n = len(ps)
        rep = len({v for v in f.verts}) != n
        if rep or _fan_area(ps) <= st.degenerate * st.degenerate:
            # a degenerate face is reported as such only (never as concave / n-gon / triangle)
            if 'DEGENERATE_FACES' in cats:
                add('DEGENERATE_FACES', Issue('DEGENERATE_FACES', ERROR, verts=f.verts, faces=[f], suggested='DISSOLVE',
                                              info={'area': _fan_area(ps), 'repeated verts': rep}))
            continue
        if n == 3:
            if 'TRIANGLES' in cats:
                add('TRIANGLES', Issue('TRIANGLES', INFO, faces=[f], suggested=None, destructive=False))
            continue
        nn = _plane_normal(ps) or Vector((0, 0, 1))
        concave = relax_solver.good_corners(ps, nn) < n
        selfx = concave and _self_intersecting(ps)
        # planarity: the angle between the normals of the fan triangles
        dev = 0.0
        for k in range(1, n - 1):
            tn = (ps[k] - ps[0]).cross(ps[k + 1] - ps[0])
            # (a reflex fan triangle of a concave face points the other way: that is not non-planarity)
            if tn.length > 1e-12: dev = max(dev, math.degrees(min(tn.angle(nn), tn.angle(-nn))))
        if 'CONCAVE_FACES' in cats and concave:
            sev = ERROR if selfx else INFO
            add('CONCAVE_FACES', Issue('CONCAVE_FACES', sev, faces=[f], suggested='TRIANGULATE' if selfx else None,
                                       info={'self intersecting': selfx, 'sides': n}))
        if 'NON_PLANAR_FACES' in cats and dev > st.planar_tolerance:
            sev = WARNING if dev > 3 * st.planar_tolerance else INFO
            add('NON_PLANAR_FACES', Issue('NON_PLANAR_FACES', sev, faces=[f], suggested='TRIANGULATE',
                                          info={'degrees': dev, 'class': 'strong' if sev == WARNING else 'mild'}))
        if 'NGONS' in cats and n > 4:
            kind = 'non-planar' if dev > st.planar_tolerance else ('concave' if concave else 'planar')
            add('NGONS', Issue('NGONS', WARNING if kind != 'planar' else INFO, faces=[f], suggested='TRIANGULATE',
                               confidence='MEDIUM', info={'sides': n, 'kind': kind}))

    if 'LOOSE_VERTS' in cats:
        for v in verts:
            if not v.link_edges:
                add('LOOSE_VERTS', Issue('LOOSE_VERTS', ERROR, verts=[v], suggested='DELETE'))
    if 'LOOSE_EDGES' in cats:
        for e in edges:
            if not e.link_faces:       # (edge-only topology may be intentional: retopology in progress)
                add('LOOSE_EDGES', Issue('LOOSE_EDGES', INFO, verts=e.verts, edges=[e], suggested='DELETE', confidence='LOW'))

    if 'NON_MANIFOLD_EDGES' in cats:
        for e in edges:
            if len(e.link_faces) > 2:
                add('NON_MANIFOLD_EDGES', Issue('NON_MANIFOLD_EDGES', CRITICAL, verts=e.verts, edges=[e], faces=e.link_faces,
                                                suggested=None, info={'faces': len(e.link_faces)}))
    if 'NON_MANIFOLD_VERTS' in cats:
        for v in verts:
            if v.link_faces and _fans(v) > 1:
                add('NON_MANIFOLD_VERTS', Issue('NON_MANIFOLD_VERTS', ERROR, verts=[v], faces=v.link_faces, suggested=None,
                                                info={'fans': _fans(v)}))

    comps = _components(faces) if faces else []
    if 'FLIPPED_FACES' in cats:
        for comp in comps:
            cset = set(comp)
            orient = {comp[0]: 1}
            stack = [comp[0]]
            while stack:
                f = stack.pop()
                for e in f.edges:
                    if len(e.link_faces) != 2: continue
                    g = e.link_faces[0] if e.link_faces[1] is f else e.link_faces[1]
                    if g not in cset or g in orient: continue
                    lf = next(l for l in f.loops if l.edge is e)
                    lg = next(l for l in g.loops if l.edge is e)
                    same = lf.vert is lg.vert            # same direction along the shared edge: opposite windings
                    orient[g] = -orient[f] if same else orient[f]
                    stack.append(g)
            pos = [f for f, o in orient.items() if o > 0]
            neg = [f for f, o in orient.items() if o < 0]
            minority = neg if len(neg) <= len(pos) else pos
            # with a source surface, the component's orientation is checked against it
            if surface is not None and not minority:
                votes = 0
                for f in comp:
                    c = sum((W[v] for v in f.verts), Vector()) / len(f.verts)
                    r = surface(c)
                    if r is not None:
                        votes += 1 if _newell([W[v] for v in f.verts]).dot(Vector(r[1])) >= 0 else -1
                if votes < 0:
                    add('FLIPPED_FACES', Issue('FLIPPED_FACES', WARNING, faces=comp, suggested='RECALC_NORMALS',
                                               info={'reason': 'component faces away from the source', 'faces': len(comp)}))
                continue
            if minority:
                add('FLIPPED_FACES', Issue('FLIPPED_FACES', ERROR, faces=minority, suggested='RECALC_NORMALS',
                                           info={'reason': 'winding inconsistent with the connected faces', 'faces': len(minority)}))

    if 'INTERIOR_FACES' in cats:
        for f in faces:
            if all(len(e.link_faces) > 2 for e in f.edges):
                add('INTERIOR_FACES', Issue('INTERIOR_FACES', WARNING, verts=f.verts, faces=[f], suggested='DELETE',
                                            confidence='MEDIUM'))

    if 'SMALL_ISLANDS' in cats:
        for comp in comps:
            if len(comp) <= st.small_island_faces and len(comps) > 1:
                vs = {v for f in comp for v in f.verts}
                ps = [W[v] for v in vs]
                lo = Vector((min(p.x for p in ps), min(p.y for p in ps), min(p.z for p in ps)))
                hi = Vector((max(p.x for p in ps), max(p.y for p in ps), max(p.z for p in ps)))
                add('SMALL_ISLANDS', Issue('SMALL_ISLANDS', INFO, verts=vs, faces=comp, suggested='DELETE', confidence='LOW',
                                           info={'faces': len(comp), 'verts': len(vs), 'size': (hi - lo).length}))

    if 'HOLES' in cats or 'OPEN_BOUNDARIES' in cats:
        for comp in comps:
            cset = set(comp)
            bedges = [e for f in comp for e in f.edges if len(e.link_faces) == 1]
            chains = mesh_ops.boundary_loops(list(dict.fromkeys(bedges)))
            loops = [lv for lv, closed in chains if closed]
            for lv, closed in chains:                    # branching / open chains: boundary, never a hole
                if not closed:
                    le = [mesh_ops.edge_between(a, b) for a, b in zip(lv, lv[1:])]
                    add('OPEN_BOUNDARIES', Issue('OPEN_BOUNDARIES', INFO, verts=lv, edges=le, suggested=None, destructive=False,
                                                 info={'edges': len(le), 'closed': False}))
            if not loops: continue
            lens = [sum((W[a] - W[b]).length for a, b in zip(lv, lv[1:] + lv[:1])) for lv in loops]
            outer = max(range(len(loops)), key=lambda i: lens[i])
            # a single loop much shorter than the component's size is a hole in an otherwise closed
            # surface (perimeter < 2 x sqrt(area)), not the edge of an open sheet
            area = sum(_area([W[v] for v in f.verts]) for f in comp)
            if len(loops) == 1 and area > 0 and lens[0] < 2.0 * math.sqrt(area): outer = -1
            for i, lv in enumerate(loops):
                le = [mesh_ops.edge_between(a, b) for a, b in zip(lv, lv[1:] + lv[:1])]
                if i == outer:
                    add('OPEN_BOUNDARIES', Issue('OPEN_BOUNDARIES', INFO, verts=lv, edges=le, suggested=None, destructive=False,
                                                 info={'edges': len(le), 'length': lens[i]}))
                else:
                    kind = 'small' if len(le) <= 8 else ('large' if len(le) > st.hole_max_edges else 'medium')
                    add('HOLES', Issue('HOLES', WARNING, verts=lv, edges=le, suggested='FILL' if len(le) <= st.hole_max_edges else None,
                                       confidence='MEDIUM', info={'edges': len(le), 'kind': kind}))

    if 'SURFACE_DEVIATION' in cats and surface is not None and st.max_deviation is not None:
        ds = []
        for v in verts:
            r = surface(W[v])
            if r is None: continue
            d = (W[v] - Vector(r[0])).length
            ds.append(d)
            if d > st.max_deviation:
                add('SURFACE_DEVIATION', Issue('SURFACE_DEVIATION', WARNING, verts=[v], suggested='SNAP', info={'distance': d}))
        R.deviation = {'max': max(ds) if ds else 0.0, 'mean': sum(ds) / len(ds) if ds else 0.0, 'limit': st.max_deviation}
    return R


# ----------------------------------------------------------------------------- repairs (explicit, validated)

class RepairError(mesh_ops.MeshOpError):
    pass


def _validate(bme, faces):
    faces = [f for f in faces if f.is_valid]
    probs = mesh_ops.validate(bme, faces=faces) if faces else []
    if probs: raise RepairError(f'result not valid: {probs[0]}')


def merge_duplicates(bme, report, *, to_world, preserve_boundaries=True, preserve_seams=False, preserve_sharp=False):
    '''Merge each duplicate group into its centre (or onto its boundary vertex when boundaries are
    preserved). Groups that would merge a seam / sharp vertex with others are skipped when those are
    preserved. Returns (merged groups, skipped groups, surviving vertices).'''
    merged, skipped, survivors = 0, 0, []
    with mesh_ops.transaction(bme, 'merge by distance'):
        for issue in report.get('DUPLICATE_VERTS', ()):
            g = [v for v in issue.verts if v.is_valid]
            if len(g) < 2: continue
            if preserve_seams and any(e.seam for v in g for e in v.link_edges) and not all(any(e.seam for e in v.link_edges) for v in g):
                skipped += 1; continue
            if preserve_sharp and any(not e.smooth for v in g for e in v.link_edges) and not all(any(not e.smooth for e in v.link_edges) for v in g):
                skipped += 1; continue
            bnd = [v for v in g if v.is_boundary]
            co = (bnd[0].co.copy() if (preserve_boundaries and bnd) else sum((v.co for v in g), Vector()) / len(g))
            keep = bnd[0] if (preserve_boundaries and bnd) else g[0]
            bmesh.ops.pointmerge(bme, verts=g, merge_co=co)
            survivors.append(keep if keep.is_valid else next((v for v in g if v.is_valid), None))
            merged += 1
        # merging can leave two faces on the same vertices: keep one
        seen, dup = {}, []
        for f in bme.faces:
            key = frozenset(f.verts)
            if key in seen: dup.append(f)
            else: seen[key] = f
        if dup: mesh_ops.delete_faces(bme, dup, delete_loose_edges=False, delete_loose_verts=False)
        _validate(bme, {f for v in survivors if v and v.is_valid for f in v.link_faces})
    return merged, skipped, [v for v in survivors if v and v.is_valid]


def remove_degenerate(bme, report, *, to_world, dist):
    '''Collapse zero-length edges and dissolve zero-area faces (bmesh dissolve_degenerate on them only).'''
    edges = {e for c in ('DEGENERATE_EDGES', 'DEGENERATE_FACES') for i in report.get(c, ()) for e in (i.edges or [x for f in i.faces for x in f.edges])}
    edges = [e for e in edges if e.is_valid]
    flat = [f for i in report.get('DEGENERATE_FACES', ()) for f in i.faces if f.is_valid]
    if not edges and not flat: return 0
    with mesh_ops.transaction(bme, 'remove degenerate geometry'):
        # edges / verts these faces leave without faces go too (debris). dissolve_degenerate re-creates edges,
        # so they are found again through the verts; edges that were loose before are left alone
        dverts = {v for f in flat for v in f.verts}
        wire_before = {frozenset(e.verts) for v in dverts for e in v.link_edges if not e.link_faces}
        bmesh.ops.dissolve_degenerate(bme, dist=dist, edges=edges)      # dist: LOCAL units (the caller converts)
        # faces without area whose edges are not short (collinear corners): removed
        flat = [f for f in flat if f.is_valid and _fan_area([v.co for v in f.verts]) <= dist * dist]
        if flat: mesh_ops.delete_faces(bme, flat, delete_loose_edges=False, delete_loose_verts=False)
        dverts = [v for v in dverts if v.is_valid]
        debris = {e for v in dverts for e in v.link_edges if not e.link_faces and frozenset(e.verts) not in wire_before}
        dverts = set(dverts) | {v for e in debris for v in e.verts}
        if debris: mesh_ops.delete_edges(bme, debris, delete_loose_verts=False)
        dverts = [v for v in dverts if v.is_valid and not v.link_edges]
        if dverts: mesh_ops.delete_verts(bme, dverts)
    return len(edges) + len(flat)


def delete_loose(bme, report, *, verts=True, edges=False, islands=False):
    with mesh_ops.transaction(bme, 'delete loose'):
        n = 0
        if islands:
            fs = [f for i in report.get('SMALL_ISLANDS', ()) for f in i.faces if f.is_valid]
            if fs: mesh_ops.delete_faces(bme, fs); n += len(fs)
        if edges:
            es = [e for i in report.get('LOOSE_EDGES', ()) for e in i.edges if e.is_valid and not e.link_faces]
            if es: mesh_ops.delete_edges(bme, es); n += len(es)
        if verts:
            vs = [v for i in report.get('LOOSE_VERTS', ()) for v in i.verts if v.is_valid and not v.link_edges]
            if vs: mesh_ops.delete_verts(bme, vs); n += len(vs)
    return n


def recalc_normals(bme, report, *, inside=False, faces=None):
    '''Make winding consistent per connected component (bmesh recalc, outside), only on the components
    that have flipped faces (or `faces`); inside flips the result.'''
    fs = set(faces or ())
    for i in report.get('FLIPPED_FACES', ()): fs.update(f for f in i.faces if f.is_valid)
    comps = _components(list(fs)) if fs else []
    allf = set()
    for comp in comps:
        allf.update(_components_full(comp))
    allf = [f for f in allf if f.is_valid]
    if not allf: return 0
    with mesh_ops.transaction(bme, 'recalculate normals'):
        bmesh.ops.recalc_face_normals(bme, faces=allf)
        if inside: bmesh.ops.reverse_faces(bme, faces=allf)
    return len(allf)


def _components_full(comp):
    '''The whole connected component that contains these faces.'''
    seen, stack = set(comp), list(comp)
    while stack:
        f = stack.pop()
        for e in f.edges:
            for g in e.link_faces:
                if g not in seen: seen.add(g); stack.append(g)
    return seen


def delete_interior(bme, report):
    fs = [f for i in report.get('INTERIOR_FACES', ()) for f in i.faces if f.is_valid]
    if not fs: return 0
    with mesh_ops.transaction(bme, 'delete interior faces'):
        mesh_ops.delete_faces(bme, fs, delete_loose_edges=False, delete_loose_verts=False)
    return len(fs)


def fill_holes(bme, report, *, to_world, to_local, project=None, mirror_axes=(), mirror_threshold=0.0):
    '''Fill each reported hole with the Patch Solver's best valid solution (AutoFill); holes the
    solver cannot fill safely are left open and reported. Returns (filled, skipped [(edges, why)], new faces).'''
    filled, skipped, new = 0, [], []
    for issue in report.get('HOLES', ()):
        if issue.suggested != 'FILL': skipped.append((len(issue.edges), 'too large to fill automatically')); continue
        edges = [e for e in issue.edges if e and e.is_valid and len(e.link_faces) == 1]
        if len(edges) != len(issue.edges): skipped.append((len(issue.edges), 'changed')); continue
        try:
            nf, sol, _ = patch_solver.autofill(bme, edges=edges, settings=patch_solver.Settings(), to_world=to_world,
                                               to_local=to_local, project=project, mirror_axes=mirror_axes,
                                               mirror_threshold=mirror_threshold)
            filled += 1; new.extend(nf)
        except mesh_ops.MeshOpError as e:
            skipped.append((len(edges), str(e)))
    return filled, skipped, new


def triangulate(bme, faces):
    '''Triangulate the given faces (Blender's beauty triangulation: valid for concave faces, keeps the
    boundary and the winding). Returns the new triangles.'''
    faces = [f for f in faces if f.is_valid and len(f.verts) > 3]
    if not faces: return []
    with mesh_ops.transaction(bme, 'triangulate'):
        r = bmesh.ops.triangulate(bme, faces=faces, quad_method='BEAUTY', ngon_method='BEAUTY')
        tris = r['faces']
        _validate(bme, tris)
    return tris


def snap_to_surface(bme, verts, *, to_world, to_local, surface, max_move=None):
    '''Snap vertices to the source surface. A vertex is skipped when it would move further than
    max_move or when the move would flip / fold one of its faces. Returns (snapped, skipped).'''
    snapped, skipped = [], []
    with mesh_ops.transaction(bme, 'snap to surface'):
        for v in verts:
            if not v.is_valid: continue
            p = Vector(to_world(v.co))
            r = surface(p)
            if r is None: skipped.append(v); continue
            q, n = Vector(r[0]), Vector(r[1])
            if max_move is not None and (q - p).length > max_move: skipped.append(v); continue
            before = {f: relax_solver.face_state([Vector(to_world(w.co)) for w in f.verts], n) for f in v.link_faces}
            old = v.co.copy()
            v.co = to_local(q)
            if any(relax_solver.face_state([Vector(to_world(w.co)) for w in f.verts], n) != 'OK' and before[f] == 'OK'
                   for f in v.link_faces):
                v.co = old; skipped.append(v); continue
            snapped.append(v)
        for f in {f for v in snapped for f in v.link_faces}: f.normal_update()
    return snapped, skipped


OPERATIONS = {
    'MERGE': ('DUPLICATE_VERTS',),
    'DEGENERATE': ('DEGENERATE_EDGES', 'DEGENERATE_FACES'),
    'LOOSE': ('LOOSE_VERTS', 'LOOSE_EDGES', 'SMALL_ISLANDS'),
    'NORMALS': ('FLIPPED_FACES',),
    'INTERIOR': ('INTERIOR_FACES',),
    'HOLES': ('HOLES',),
    'TRIANGULATE': ('NGONS', 'CONCAVE_FACES', 'NON_PLANAR_FACES'),
    'SNAP': ('SURFACE_DEVIATION',),
}
