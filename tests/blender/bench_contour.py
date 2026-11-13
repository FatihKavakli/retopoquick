"""Benchmark (informational, not a test): Contour's section methods on a dense source, in background.

    blender -b --factory-startup --python tests/blender/bench_contour.py -- --faces 1000000 [--out result.json] [--profile]

A tall closed surface (a stretched UV sphere, built with numpy), sections across it with WALK / SDF /
FAST at the default options. Prints the time per section and writes the section points (rounded),
so a change of the implementation can be checked to give the same result.
"""

import cProfile
import io
import json
import math
import pstats
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))

import numpy as np  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
FACES = int(ARGS[ARGS.index('--faces') + 1]) if '--faces' in ARGS else 1_000_000
OUT = ARGS[ARGS.index('--out') + 1] if '--out' in ARGS else None
PROFILE = '--profile' in ARGS


def sphere_arrays(faces, radius=1.0, stretch=3.0):
    '''V (n, 3), T (m, 3) of a UV sphere with about `faces` quads, split into triangles.'''
    rings = max(8, int(math.sqrt(faces / 2)))
    segs = 2 * rings
    th = np.linspace(0, math.pi, rings + 1)[1:-1]
    ph = np.linspace(0, 2 * math.pi, segs, endpoint=False)
    T_, P_ = np.meshgrid(th, ph, indexing='ij')
    V = np.stack([radius * np.sin(T_) * np.cos(P_), radius * np.sin(T_) * np.sin(P_), stretch * radius * np.cos(T_)], -1).reshape(-1, 3)
    V = np.vstack([V, [[0, 0, stretch * radius], [0, 0, -stretch * radius]]])
    top, bot = len(V) - 2, len(V) - 1
    idx = np.arange((rings - 1) * segs).reshape(rings - 1, segs)
    a, b = idx[:-1], np.roll(idx[:-1], -1, axis=1)
    c, d = np.roll(idx[1:], -1, axis=1), idx[1:]
    T = np.concatenate([np.stack([a, b, c], -1).reshape(-1, 3), np.stack([a, c, d], -1).reshape(-1, 3)])
    caps_t = np.stack([np.full(segs, top), idx[0], np.roll(idx[0], -1)], -1)
    caps_b = np.stack([np.full(segs, bot), np.roll(idx[-1], -1), idx[-1]], -1)
    return V, np.concatenate([T, caps_t, caps_b])


def main():
    import importlib
    importlib.import_module('retopoquick.config.options')
    from retopoquick.config.options import options
    from retopoquick.geometry import contour_ops
    out = {'faces': None}
    t = time.perf_counter()
    V, T = sphere_arrays(FACES // 2)
    out['triangles'] = len(T)
    surf = contour_ops.Surface(V, T)
    out['surface build ms'] = round(1000 * (time.perf_counter() - t), 1)
    common = dict(grid_size=options['contours sdf grid size'], subdivisions=options['contours sdf subdivisions'],
                  outward=(0, -1, 0), view_rays=[], fast_rays=options['contours fast rays'],
                  ray_depth=options['contours fast ray depth'], refinement=options['contours refinement'])
    planes = [((0, 0, z), (0, 0.15 * s, 1)) for z, s in ((0.3, 0), (1.2, 1), (-1.5, -1))]
    results = {}
    for m in ('WALK', 'SDF', 'FAST'):
        times, pts_all = [], []
        prof = cProfile.Profile() if PROFILE and m != 'FAST' else None
        for (o, n) in planes:
            start = (1.0, 0.0, o[2])
            t = time.perf_counter()
            if prof: prof.enable()
            pts, closed, info = contour_ops.section(surf, m, o, n, start, **common)
            if prof: prof.disable()
            times.append(time.perf_counter() - t)
            pts_all.append([[round(c, 5) for c in p] for p in pts])
        out[f'{m} ms per section'] = [round(1000 * x, 1) for x in times]
        out[f'{m} points'] = [len(p) for p in pts_all]
        results[m] = pts_all
        if prof:
            buf = io.StringIO()
            pstats.Stats(prof, stream=buf).sort_stats('tottime').print_stats(12)
            print(f'--- {m} profile (tottime)')
            print('\n'.join(l for l in buf.getvalue().splitlines() if l.strip())[:3500])
    print('BENCH', json.dumps(out))
    if OUT: Path(OUT).write_text(json.dumps({'meta': out, 'points': results}), encoding='utf-8')


main()
