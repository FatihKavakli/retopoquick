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
Relax solver (M17): moves the vertices under the brush towards an even distribution while
keeping them on the source surface.

Not vertex averaging. Each enabled influence proposes, per vertex, the displacement that would
satisfy its own geometric goal; the proposals are averaged, projected onto the surface tangent
plane and integrated as a gradient-flow ODE  dx/dt = F(x):

    edge_length    each edge towards the mean edge length of the region (spring, Jacobi split)
    face_radius    each face's corner distances towards the mean radius of same-sided faces
    face_angles    each face's corners towards an equal angular spread about its centre
                   (2D shape matching with a best-fit rotation, so faces do not spin)
    face_lengths   each face's edges towards that face's mean edge length (EXPERIMENTAL: can
                   flip faces; off by default)
    straighten     regular vertices (valence 4, four quads) move only across their two edge
                   loops towards the loop line (no sliding along the loop, poles untouched)
    flipped        vertices of faces whose normal opposes the surface: towards the tangential
                   centre of their neighbours (untangling)

Integration (`method`): STEPS = explicit Euler per iteration; RK4 = classical Runge-Kutta per
iteration (four force evaluations; intermediate states unsnapped). Stability:

  * forces are tangential (normal component removed): no volume loss / shrink-wrap
  * step factor per vertex  alpha = min(0.5, strength x weight x rate x dt): the influences are
    projections towards targets, stable for alpha <= 1; 0.5 leaves margin; dt makes the effect
    per second, not per redraw
  * a displacement never exceeds max_step x the shortest incident edge (no tunnelling)
  * after each iteration: boundary slide / caller constraint (symmetry) -> back onto the source
    keeping the vertex's offset from it -> fold guard: a move that turns a face corner the wrong
    way (about the surface normal) is halved once, then dropped. Moves that UNFOLD are allowed.
  * thin surfaces: a source hit whose normal opposes the vertex's start normal is rejected
    (the vertex would jump to the other side)

Only vertex positions change; topology is never touched. Positions are world space; the
caller writes BMesh coordinates. Imports only tweak_brush (shared brush core of M16).
'''

import math

from mathutils import Vector

from . import sculpt_brush as brush

METHODS = ('STEPS', 'RK4')
INFLUENCES = ('edge_length', 'face_radius', 'face_angles', 'face_lengths', 'straighten', 'flipped')
EXPERIMENTAL = frozenset({'face_lengths'})
DEFAULTS = {'edge_length': True, 'face_radius': True, 'face_angles': True,
            'face_lengths': False, 'straighten': True, 'flipped': True}

EPS = 1e-12


class Settings:
    def __init__(self, *, method='STEPS', iterations=2, strength=1.0, rate=8.0, max_step=0.2, **influences):
        if method not in METHODS: raise ValueError(method)
        bad = set(influences) - set(INFLUENCES)
        if bad: raise ValueError(f'unknown influences {sorted(bad)}')
        self.method = method
        self.iterations = max(1, int(iterations))
        self.strength = max(0.0, float(strength))
        self.rate = rate                  # 1 / seconds: how fast the flow runs at strength 1
        self.max_step = max_step          # x shortest incident edge, per iteration
        self.influences = dict(DEFAULTS)
        self.influences.update(influences)

    def enabled(self, name): return bool(self.influences.get(name))


# ----------------------------------------------------------------------------- region topology

def _opposite_pairs(v):
    '''Regular interior vertex (4 edges, 4 quads, manifold): the two loop neighbour pairs.'''
    es = v.link_edges
    if len(es) != 4 or len(v.link_faces) != 4: return None
    if any(len(f.verts) != 4 for f in v.link_faces): return None
    if any(len(e.link_faces) != 2 for e in es): return None
    pairs, used = [], set()
    for e in es:
        if e in used: continue
        fe = set(e.link_faces)
        opp = [e2 for e2 in es if e2 is not e and not (fe & set(e2.link_faces))]
        if len(opp) != 1: return None
        used.update((e, opp[0]))
        pairs.append((e.other_vert(v), opp[0].other_vert(v)))
    return pairs if len(pairs) == 2 else None


class Region:
    '''The moving vertices plus everything the forces read (their faces / edges / neighbours).'''
    def __init__(self, moving, cache=None):
        '''cache: {vert: (neighbours, faces with index, loop pairs)}; topology does not change
        during a stroke, so the stroke keeps it across frames.'''
        cache = {} if cache is None else cache
        self.moving = [v for v in moving if v.is_valid]
        mset = set(self.moving)
        faces, edges = set(), set()
        for v in self.moving:
            faces.update(v.link_faces)
            edges.update(v.link_edges)
        verts = set(mset)
        for f in faces: verts.update(f.verts)
        for e in edges: verts.update(e.verts)
        self.verts = verts
        self.faces = [tuple(f.verts) for f in faces]
        self.edges = [tuple(e.verts) for e in edges]
        self.nbrs, self.vfaces, self.pairs = {}, {}, {}
        for v in self.moving:
            t = cache.get(v)
            if t is None:
                vf = []
                for f in v.link_faces:
                    fv = tuple(f.verts)
                    vf.append((fv, fv.index(v)))     # (face verts, index of v) for the fold guard
                t = cache[v] = ([e.other_vert(v) for e in v.link_edges], vf, _opposite_pairs(v))
            self.nbrs[v], self.vfaces[v] = t[0], t[1]
            if t[2]: self.pairs[v] = t[2]
        self.bad_faces = []          # faces folded / flipped at the frame start (set by the stroke)


# ----------------------------------------------------------------------------- geometry helpers

def _centroid(ps):
    return sum(ps, Vector()) / len(ps)


def _newell(ps):
    n = Vector((0.0, 0.0, 0.0))
    m = len(ps)
    for i in range(m):
        a, b = ps[i], ps[(i + 1) % m]
        n.x += (a.y - b.y) * (a.z + b.z)
        n.y += (a.z - b.z) * (a.x + b.x)
        n.z += (a.x - b.x) * (a.y + b.y)
    return n


def face_state(ps, s):
    '''FLIPPED (orientation against s), FOLDED (more than one reflex corner) or OK.'''
    if _newell(ps).dot(s) <= 0: return 'FLIPPED'
    if good_corners(ps, s) < len(ps) - 1: return 'FOLDED'
    return 'OK'


def good_corners(ps, s):
    '''Number of corners turning the right way about normal s (all of them = not folded).'''
    m = len(ps)
    return sum(1 for i in range(m) if s.dot((ps[(i + 1) % m] - ps[i]).cross(ps[i - 1] - ps[i])) > 0)


# ----------------------------------------------------------------------------- forces

class _Acc:
    __slots__ = ('sum', 'cnt')
    def __init__(self):
        self.sum, self.cnt = {}, {}
    def add(self, v, d):
        s = self.sum.get(v)
        self.sum[v] = d.copy() if s is None else s + d
        self.cnt[v] = self.cnt.get(v, 0) + 1
    def mean(self):
        return {v: s / self.cnt[v] for v, s in self.sum.items()}


def targets(region, P):
    '''Region-wide goals from the current positions (constant during one frame).'''
    ls = [(P[b] - P[a]).length for a, b in region.edges]
    lbar = sum(ls) / len(ls) if ls else 0.0
    by_n = {}
    for fv in region.faces:
        ps = [P[v] for v in fv]
        c = _centroid(ps)
        by_n.setdefault(len(fv), []).extend((p - c).length for p in ps)
    rbar = {n: sum(rs) / len(rs) for n, rs in by_n.items() if rs}
    return {'edge': lbar, 'radius': rbar}


def forces(region, P, N, settings, goals):
    '''Proposed displacement per moving vertex (tangential, before step scaling).'''
    mv = set(region.moving)
    terms = []

    if settings.enabled('edge_length') and goals['edge'] > 0:
        acc, lbar = _Acc(), goals['edge']
        for a, b in region.edges:
            d = P[b] - P[a]
            l = d.length
            if l < EPS: continue
            corr = d * ((l - lbar) / l * 0.5)
            if a in mv: acc.add(a, corr)
            if b in mv: acc.add(b, -corr)
        terms.append(acc.mean())

    need_faces = settings.enabled('face_radius') or settings.enabled('face_angles') or settings.enabled('face_lengths')
    if need_faces:
        acc_r, acc_a, acc_l = _Acc(), _Acc(), _Acc()
        for fv in region.faces:
            if not any(v in mv for v in fv): continue
            ps = [P[v] for v in fv]
            n = len(ps)
            c = _centroid(ps)
            rels = [p - c for p in ps]
            if settings.enabled('face_radius'):
                rt = goals['radius'].get(n)
                if rt:
                    for v, rel in zip(fv, rels):
                        r = rel.length
                        if v in mv and r > EPS: acc_r.add(v, rel * ((rt - r) / r))
            if settings.enabled('face_angles') and n >= 3:
                nf = _newell(ps)
                if nf.length > EPS:
                    nf.normalize()
                    u = rels[0] - nf * rels[0].dot(nf)
                    if u.length > EPS:
                        u.normalize()
                        w = nf.cross(u)
                        step = 2.0 * math.pi / n
                        phis = [math.atan2(r.dot(w), r.dot(u)) for r in rels]
                        sx = sum(math.cos(p - i * step) for i, p in enumerate(phis))
                        sy = sum(math.sin(p - i * step) for i, p in enumerate(phis))
                        phi0 = math.atan2(sy, sx)
                        for i, (v, rel) in enumerate(zip(fv, rels)):
                            if v not in mv: continue
                            r = rel.length
                            a = phi0 + i * step
                            tgt = c + (u * math.cos(a) + w * math.sin(a)) * r
                            acc_a.add(v, tgt - P[v])
            if settings.enabled('face_lengths'):
                ls = [(ps[(i + 1) % n] - ps[i]).length for i in range(n)]
                lf = sum(ls) / n
                for i in range(n):
                    a, b = fv[i], fv[(i + 1) % n]
                    d = P[b] - P[a]
                    l = d.length
                    if l < EPS: continue
                    corr = d * ((l - lf) / l * 0.5)
                    if a in mv: acc_l.add(a, corr)
                    if b in mv: acc_l.add(b, -corr)
        for acc in (acc_r, acc_a, acc_l):
            if acc.sum: terms.append(acc.mean())

    if settings.enabled('straighten') and region.pairs:
        out = {}
        for v, pairs in region.pairs.items():
            d = Vector()
            for a, b in pairs:
                t = P[b] - P[a]
                if t.length < EPS: continue
                t.normalize()
                corr = (P[a] + P[b]) * 0.5 - P[v]
                d += corr - t * corr.dot(t)
            out[v] = d
        terms.append(out)

    untangle = {}
    if settings.enabled('flipped'):
        out = untangle
        for fv in region.bad_faces:
            for v in fv:
                if v in mv and v not in out:
                    nb = region.nbrs[v]
                    if nb: out[v] = _centroid([P[w] for w in nb]) - P[v]

    D = {}
    for v in region.moving:
        # a vertex of a folded / flipped face only untangles (not diluted by the other goals)
        ds = [untangle[v]] if v in untangle else [t[v] for t in terms if v in t]
        if not ds: continue
        d = sum(ds, Vector()) / len(ds)
        n = N.get(v)
        if n is not None: d = d - n * d.dot(n)
        D[v] = d
    return D


# ----------------------------------------------------------------------------- stroke

class RelaxStroke:
    '''
    One brush stroke. `surface(p) -> (location, normal) | None` snaps onto the source;
    `constrain(v, p) -> p` is applied before snapping (symmetry plane, ...).
    '''
    def __init__(self, settings, *, to_world, surface=None, constrain=None):
        self.settings = settings
        self.to_world = to_world
        self.surface = surface
        self.constrain = constrain
        self.offset, self.n0 = {}, {}
        self.touched = set()
        self._topo = {}
        self.rejected = {'fold': 0, 'surface': 0}

    def remember(self, verts):
        for v in verts:
            if v in self.offset or not v.is_valid: continue
            p = Vector(self.to_world(v.co))
            r = self.surface(p) if self.surface else None
            if r is not None:
                loc, n = Vector(r[0]), Vector(r[1])
                if n.length > EPS: n.normalize()
                self.offset[v] = (p - loc).dot(n)
                self.n0[v] = n
            else:
                self.offset[v] = 0.0
                self.n0[v] = None

    def _snap(self, v, q):
        if self.surface is None: return q, self.n0.get(v)
        r = self.surface(q)
        if r is None: return None, None
        loc, n = Vector(r[0]), Vector(r[1])
        if n.length > EPS: n.normalize()
        n0 = self.n0.get(v)
        if n0 is not None and n.dot(n0) < 0.3:
            self.rejected['surface'] += 1          # the other side of a thin surface
            return None, None
        return loc + n * self.offset.get(v, 0.0), n

    def step(self, weights, *, dt, slides=None, chains=None):
        '''Relax for dt seconds. weights: {vert: brush weight}. Returns {vert: new world position}.'''
        st = self.settings
        moving = [v for v, w in weights.items() if w > 0 and v.is_valid]
        if not moving: return {}
        region = Region(moving, self._topo)
        self.remember(region.verts)
        P = {v: Vector(self.to_world(v.co)) for v in region.verts}
        N = {v: self.n0[v] for v in region.verts if self.n0.get(v) is not None}
        goals = targets(region, P)
        if st.enabled('flipped'):
            # the fold guard never lets a face lose a good corner, so no face becomes folded during
            # the frame: the folded / flipped faces are found once per frame
            for fv in region.faces:
                ns = [N[v] for v in fv if v in N]
                s = sum(ns, Vector()) if ns else None
                ps = [P[v] for v in fv]
                if s is not None and (good_corners(ps, s) < len(ps) or _newell(ps).dot(s) <= 0):
                    region.bad_faces.append(fv)
        alpha = {v: min(0.5, st.strength * weights[v] * st.rate * max(dt, 0.0)) for v in region.moving}
        slides = slides or set()
        chains = chains or {}
        moved = {}

        def shifted(base, k, h):
            Q = dict(base)
            for v, d in k.items(): Q[v] = base[v] + d * (alpha[v] * h)
            return Q

        for _ in range(st.iterations):
            if st.method == 'RK4':
                k1 = forces(region, P, N, st, goals)
                k2 = forces(region, shifted(P, k1, 0.5), N, st, goals)
                k3 = forces(region, shifted(P, k2, 0.5), N, st, goals)
                k4 = forces(region, shifted(P, k3, 1.0), N, st, goals)
                D = {v: (k1[v] + (k2.get(v, k1[v]) + k3.get(v, k1[v])) * 2 + k4.get(v, k1[v])) / 6 for v in k1}
            else:
                D = forces(region, P, N, st, goals)
            for v in region.moving:
                d = D.get(v)
                if d is None: continue
                d = d * alpha[v]
                lim = min(((P[w] - P[v]).length for w in region.nbrs[v]), default=0.0) * st.max_step
                if d.length > lim: d = d * (lim / d.length) if d.length > EPS else d
                if d.length < EPS: continue
                for frac in (1.0, 0.5):
                    q = P[v] + d * frac
                    if v in slides: q = brush._closest_on_chain(q, chains.get(v, []))
                    if self.constrain: q = self.constrain(v, q)
                    q, n = self._snap(v, q)
                    if q is None: break
                    if self._fold_ok(v, q, P, N, region):
                        P[v] = q
                        if n is not None: N[v] = n
                        moved[v] = q
                        break
                else:
                    self.rejected['fold'] += 1
        self.touched.update(moved)
        return moved

    def _fold_ok(self, v, q, P, N, region):
        '''Moving v to q must not reduce the good corners of its faces (only the corner at v and
        its two neighbours change). Moves that unfold are allowed.'''
        p = P[v]
        nv = N.get(v)
        for fv, i in region.vfaces[v]:
            m = len(fv)
            s = nv
            if s is None:
                s = _newell([P[w] for w in fv])
            a, b = P[fv[i - 1]], P[fv[(i + 1) % m]]
            aa, bb = P[fv[i - 2]], P[fv[(i + 2) % m]]
            # corner at v, at its previous neighbour a, at its next neighbour b
            def turns(x):
                return ((s.dot((b - x).cross(a - x)) > 0) +
                        (s.dot((x - a).cross(aa - a)) > 0) +
                        (s.dot((bb - b).cross(x - b)) > 0))
            if turns(q) < turns(p): return False
        return True


# ----------------------------------------------------------------------------- metrics

def distribution(faces, to_world):
    '''Quality numbers of a set of faces (world space).'''
    edges = {}
    angles = []
    for f in faces:
        if not f.is_valid: continue
        ps = [Vector(to_world(v.co)) for v in f.verts]
        n = len(ps)
        for i, e in enumerate(f.edges):
            edges[e] = (Vector(to_world(e.verts[0].co)) - Vector(to_world(e.verts[1].co))).length
        if n == 4:
            for i in range(4):
                a, b = ps[i - 1] - ps[i], ps[(i + 1) % 4] - ps[i]
                if a.length > EPS and b.length > EPS:
                    angles.append(abs(math.degrees(a.angle(b)) - 90.0))
    ls = list(edges.values())
    if not ls: return {}
    mean = sum(ls) / len(ls)
    var = sum((l - mean) ** 2 for l in ls) / len(ls)
    return {
        'edges': len(ls),
        'edge mean': mean,
        'edge cv': math.sqrt(var) / mean if mean > 0 else 0.0,
        'edge min/max': (min(ls) / max(ls)) if max(ls) > 0 else 0.0,
        'quad angle dev deg': (sum(angles) / len(angles)) if angles else 0.0,
    }


def topology_signature(bme):
    '''Counts + edge vertex index pairs + face vertex index tuples (positions excluded).'''
    bme.verts.index_update()
    return (len(bme.verts), len(bme.edges), len(bme.faces),
            hash(tuple(sorted(tuple(sorted(v.index for v in e.verts)) for e in bme.edges))),
            hash(tuple(sorted(tuple(v.index for v in f.verts) for f in bme.faces))))
