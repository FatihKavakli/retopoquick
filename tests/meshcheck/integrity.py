"""Mesh integrity checks that run in plain Python (no bpy, no numpy).

The checker works on a minimal, backend-neutral representation:

    MeshData(verts=[(x, y, z), ...], faces=[(i0, i1, i2, ...), ...], edges=[(a, b), ...])

`edges` only needs to list edges that are not already implied by faces
(wire / loose edges). Edges implied by faces are derived automatically.

Use `check_mesh(mesh)` to get a `MeshReport`, `report.problems()` for a list of
human readable issues, and `compare_expectations(report, expect)` to verify a
fixture's documented properties.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Vec3 = Tuple[float, float, float]


@dataclass
class MeshData:
    verts: Sequence[Vec3]
    faces: Sequence[Sequence[int]]
    edges: Sequence[Tuple[int, int]] = ()
    name: str = 'mesh'


@dataclass
class MeshReport:
    name: str
    verts: int = 0
    edges: int = 0
    faces: int = 0
    tris: int = 0
    quads: int = 0
    ngons: int = 0
    loose_verts: int = 0
    wire_edges: int = 0
    boundary_edges: int = 0
    nonmanifold_edges: int = 0          # edges used by more than two faces
    inconsistent_edges: int = 0         # manifold edges whose two faces disagree on winding
    duplicate_verts: int = 0            # vertices closer than the merge tolerance to an earlier vertex
    degenerate_faces: int = 0           # repeated vertex index, < 3 unique verts, or ~zero area
    duplicate_faces: int = 0            # faces with exactly the same vertex set as an earlier face
    out_of_range_indices: int = 0       # face/edge indices that do not refer to an existing vertex
    nonfinite_verts: int = 0            # NaN / inf coordinates
    islands: int = 0                    # connected components (over edges), loose verts included
    closed_islands: int = 0             # islands with faces and no boundary / non-manifold / wire edges
    poles: Dict[int, int] = field(default_factory=dict)   # valence -> count for interior irregular verts
    pole_regular_valence: int = 4       # 4 for quad-dominant meshes, 6 for triangle-dominant meshes
    signed_volume: Optional[float] = None   # sum over closed islands; > 0 means normals point outward
    euler_characteristic: int = 0
    tolerance: float = 0.0

    def as_dict(self) -> dict:
        d = asdict(self)
        d['poles'] = {str(k): v for k, v in sorted(self.poles.items())}
        return d

    def problems(self) -> List[str]:
        """Plain-language list of integrity problems (empty means the mesh is clean)."""
        p = []
        if self.out_of_range_indices:
            p.append(f'{self.out_of_range_indices} face/edge index(es) point at vertices that do not exist (corrupt mesh)')
        if self.nonfinite_verts:
            p.append(f'{self.nonfinite_verts} vertex/vertices have NaN or infinite coordinates')
        if self.nonmanifold_edges:
            p.append(f'{self.nonmanifold_edges} non-manifold edge(s): shared by more than two faces')
        if self.wire_edges:
            p.append(f'{self.wire_edges} wire edge(s): edges without any face')
        if self.loose_verts:
            p.append(f'{self.loose_verts} loose vertex/vertices: not used by any edge or face')
        if self.duplicate_verts:
            p.append(f'{self.duplicate_verts} duplicate vertex/vertices within {self.tolerance:g} of another vertex')
        if self.degenerate_faces:
            p.append(f'{self.degenerate_faces} degenerate face(s): repeated vertices or ~zero area')
        if self.duplicate_faces:
            p.append(f'{self.duplicate_faces} duplicate face(s): same vertices as another face')
        if self.inconsistent_edges:
            p.append(f'{self.inconsistent_edges} edge(s) with inconsistent face winding: neighbouring normals are flipped')
        if self.signed_volume is not None and self.signed_volume < 0:
            p.append('closed geometry has negative volume: normals point inward')
        return p

    def summary_lines(self) -> List[str]:
        lines = [
            f'{self.name}: V={self.verts} E={self.edges} F={self.faces} '
            f'(tris={self.tris} quads={self.quads} ngons={self.ngons})',
            f'  islands={self.islands} closed_islands={self.closed_islands} '
            f'boundary_edges={self.boundary_edges} euler={self.euler_characteristic}',
        ]
        if self.poles:
            lines.append(f'  poles, valence:count (regular valence {self.pole_regular_valence}): '
                         + ', '.join(f'{k}:{v}' for k, v in sorted(self.poles.items())))
        if self.signed_volume is not None:
            lines.append(f'  signed volume of closed islands = {self.signed_volume:.6g}')
        probs = self.problems()
        lines.append('  OK: no integrity problems' if not probs else '  PROBLEMS:')
        lines.extend(f'    - {x}' for x in probs)
        return lines


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, a: int) -> int:
        parent = self.parent
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _newell_area(pts: Sequence[Vec3]) -> float:
    """Area of a (possibly non-planar) polygon via Newell's method."""
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def _bbox_diagonal(verts: Sequence[Vec3]) -> float:
    if not verts:
        return 0.0
    xs, ys, zs = zip(*verts)
    return math.dist((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))


def check_mesh(mesh: MeshData, *, merge_tolerance: Optional[float] = None,
               area_tolerance: Optional[float] = None) -> MeshReport:
    """Run every integrity check and return a report.

    merge_tolerance: distance under which two vertices count as duplicates.
        Default: 1e-6 * bounding-box diagonal (scale independent), at least 1e-9.
    area_tolerance: area under which a face counts as degenerate.
        Default: merge_tolerance ** 2.
    """
    verts = [tuple(map(float, v)) for v in mesh.verts]
    faces = [tuple(int(i) for i in f) for f in mesh.faces]
    nv = len(verts)
    diag = _bbox_diagonal([v for v in verts if all(math.isfinite(c) for c in v)])
    tol = merge_tolerance if merge_tolerance is not None else max(1e-9, diag * 1e-6)
    area_tol = area_tolerance if area_tolerance is not None else tol * tol

    r = MeshReport(name=mesh.name, verts=nv, faces=len(faces), tolerance=tol)
    r.nonfinite_verts = sum(1 for v in verts if not all(math.isfinite(c) for c in v))

    # ---- edges and face usage -------------------------------------------------
    # edge key (min, max) -> list of (face index, direction) ; direction True when face walks min->max
    edge_faces: Dict[Tuple[int, int], List[Tuple[int, bool]]] = {}
    face_keys = set()
    vert_used = [False] * nv
    for fi, f in enumerate(faces):
        n = len(f)
        if any(i < 0 or i >= nv for i in f):
            r.out_of_range_indices += sum(1 for i in f if i < 0 or i >= nv)
            r.degenerate_faces += 1
            continue
        if n == 3: r.tris += 1
        elif n == 4: r.quads += 1
        else: r.ngons += 1
        uniq = set(f)
        degenerate = len(uniq) != n or len(uniq) < 3
        if not degenerate and _newell_area([verts[i] for i in f]) <= area_tol:
            degenerate = True
        if degenerate:
            r.degenerate_faces += 1
        key = frozenset(f)
        if key in face_keys:
            r.duplicate_faces += 1
        face_keys.add(key)
        for k in range(n):
            a, b = f[k], f[(k + 1) % n]
            vert_used[a] = True
            if a == b:
                continue
            ek = (a, b) if a < b else (b, a)
            edge_faces.setdefault(ek, []).append((fi, a < b))

    wire = set()
    for a, b in mesh.edges:
        a, b = int(a), int(b)
        if a < 0 or a >= nv or b < 0 or b >= nv:
            r.out_of_range_indices += 1
            continue
        if a == b:
            continue
        ek = (a, b) if a < b else (b, a)
        vert_used[a] = vert_used[b] = True
        if ek not in edge_faces:
            wire.add(ek)

    r.edges = len(edge_faces) + len(wire)
    r.wire_edges = len(wire)
    r.loose_verts = sum(1 for used in vert_used if not used)

    boundary_verts = set()
    for (a, b), uses in edge_faces.items():
        c = len(uses)
        if c == 1:
            r.boundary_edges += 1
            boundary_verts.update((a, b))
        elif c > 2:
            r.nonmanifold_edges += 1
            boundary_verts.update((a, b))
        elif uses[0][1] == uses[1][1]:
            # two faces walking the shared edge in the same direction -> opposite winding
            r.inconsistent_edges += 1

    # ---- islands --------------------------------------------------------------
    uf = _UnionFind(nv)
    for a, b in edge_faces:
        uf.union(a, b)
    for a, b in wire:
        uf.union(a, b)
    roots = {uf.find(i) for i in range(nv)}
    r.islands = len(roots)

    bad_roots = {uf.find(a) for (a, b) in wire}
    for (a, b), uses in edge_faces.items():
        if len(uses) != 2:
            bad_roots.add(uf.find(a))
    face_roots = {}
    for fi, f in enumerate(faces):
        if f and all(0 <= i < nv for i in f):
            face_roots.setdefault(uf.find(f[0]), []).append(fi)
    closed = [root for root in face_roots if root not in bad_roots]
    r.closed_islands = len(closed)

    # ---- signed volume of closed islands -------------------------------------
    if closed:
        vol = 0.0
        for root in closed:
            for fi in face_roots[root]:
                f = faces[fi]
                p0 = verts[f[0]]
                for k in range(1, len(f) - 1):        # fan triangulation
                    p1, p2 = verts[f[k]], verts[f[k + 1]]
                    vol += (p0[0] * (p1[1] * p2[2] - p1[2] * p2[1])
                            - p0[1] * (p1[0] * p2[2] - p1[2] * p2[0])
                            + p0[2] * (p1[0] * p2[1] - p1[1] * p2[0])) / 6.0
        r.signed_volume = vol

    # ---- poles ------------------------------------------------------------------
    # interior vertices whose valence differs from the regular valence of the dominant
    # face type (4 for quad-dominant meshes, 6 for triangle-dominant meshes); vertices on
    # boundaries, non-manifold edges or wire edges are excluded
    regular = 6 if r.tris > r.quads else 4
    r.pole_regular_valence = regular
    valence = [0] * nv
    for a, b in edge_faces:
        valence[a] += 1
        valence[b] += 1
    wire_verts = {i for e in wire for i in e}
    for i in range(nv):
        if valence[i] and valence[i] != regular and i not in boundary_verts and i not in wire_verts:
            r.poles[valence[i]] = r.poles.get(valence[i], 0) + 1

    # ---- duplicate vertices (spatial hash) ------------------------------------
    if tol > 0 and nv:
        cell = tol
        grid: Dict[Tuple[int, int, int], List[int]] = {}
        dup = 0
        tol2 = tol * tol
        for i, v in enumerate(verts):
            if not all(math.isfinite(c) for c in v):
                continue
            cx, cy, cz = (int(math.floor(c / cell)) for c in v)
            found = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in grid.get((cx + dx, cy + dy, cz + dz), ()):
                            w = verts[j]
                            if (v[0] - w[0]) ** 2 + (v[1] - w[1]) ** 2 + (v[2] - w[2]) ** 2 <= tol2:
                                found = True
                                break
                        if found: break
                    if found: break
                if found: break
            if found:
                dup += 1
            grid.setdefault((cx, cy, cz), []).append(i)
        r.duplicate_verts = dup

    r.euler_characteristic = r.verts - r.edges + r.faces
    return r


# Keys that `compare_expectations` understands besides plain MeshReport fields.
_SPECIAL = {'volume_sign', 'problems_free', 'has_problems', 'min_faces', 'max_faces', 'poles_at_least'}


def compare_expectations(report: MeshReport, expect: dict) -> List[str]:
    """Return a list of mismatches between a report and expected properties.

    `expect` maps MeshReport field names to exact values, plus:
        volume_sign: +1 / -1 / None (None = no closed geometry expected)
        problems_free: True  -> report.problems() must be empty
        has_problems: [substr, ...] -> each substring must appear in some problem text
        min_faces / max_faces: bounds on face count
        poles_at_least: {valence: minimum count}
    """
    out = []
    for key, want in expect.items():
        if key == 'volume_sign':
            sv = report.signed_volume
            got = None if sv is None else (1 if sv > 0 else -1 if sv < 0 else 0)
            if got != want:
                out.append(f'volume_sign: expected {want}, got {got} (signed_volume={sv})')
        elif key == 'problems_free':
            probs = report.problems()
            if want and probs:
                out.append('expected no integrity problems, got: ' + '; '.join(probs))
        elif key == 'has_problems':
            probs = report.problems()
            for sub in want:
                if not any(sub in p for p in probs):
                    out.append(f'expected a problem mentioning "{sub}", got: {probs}')
        elif key == 'min_faces':
            if report.faces < want:
                out.append(f'faces: expected >= {want}, got {report.faces}')
        elif key == 'max_faces':
            if report.faces > want:
                out.append(f'faces: expected <= {want}, got {report.faces}')
        elif key == 'poles_at_least':
            for val, cnt in want.items():
                got = report.poles.get(int(val), 0)
                if got < cnt:
                    out.append(f'poles valence {val}: expected >= {cnt}, got {got}')
        else:
            got = getattr(report, key)
            if got != want:
                out.append(f'{key}: expected {want}, got {got}')
    return out


def _canonical_face(f):
    """Rotate a face so it starts at its smallest vertex index (winding preserved)."""
    f = [int(i) for i in f]
    k = f.index(min(f))
    return tuple(f[k:] + f[:k])


def geometry_fingerprint(mesh: MeshData, digits: int = 6) -> str:
    """Stable hash of rounded coordinates and topology, for determinism checks.

    Vertex order matters; face order and each face's starting vertex do not (some bmesh
    operators emit faces in a different order on every run), but winding does.
    """
    import hashlib
    h = hashlib.sha256()
    for v in mesh.verts:
        # +0.0 turns -0.0 into 0.0 so the sign of zero never changes the hash
        h.update((','.join(f'{round(float(c), digits) + 0.0:.{digits}f}' for c in v) + ';').encode())
    h.update(b'|')
    for f in sorted(_canonical_face(f) for f in mesh.faces):
        h.update((','.join(str(i) for i in f) + ';').encode())
    h.update(b'|')
    for e in sorted(tuple(sorted((int(a), int(b)))) for a, b in mesh.edges):
        h.update(f'{e[0]},{e[1]};'.encode())
    return h.hexdigest()


def format_reports(reports: Iterable[MeshReport]) -> str:
    return '\n'.join(line for r in reports for line in r.summary_lines())
