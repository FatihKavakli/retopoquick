"""Turns a flat-color drawing (PNG) into a Blender toolbar icon (.dat: colored triangles).

    blender -b --factory-startup --python dev/make_tool_icon.py -- IN.png OUT.dat [--bg R,G,B] [--recolor R,G,B=R,G,B ...] [--min-area F] [--preview PNG]

The drawing's colors are found by grouping its pixels (the background, `--bg`, is left out); each
color's region is traced along the pixel edges, simplified and triangulated. The result fills the
icon square (with a small margin), keeping the drawing's proportions. `--recolor` replaces a
color (e.g. black lines, invisible on Blender's dark toolbar, drawn white like Blender's own icons).
"""

import struct
import sys

import bpy
import numpy as np
from mathutils.geometry import tessellate_polygon

ARGS = sys.argv[sys.argv.index('--') + 1:]
SRC, DST = ARGS[0], ARGS[1]
BG = tuple(int(c) for c in ARGS[ARGS.index('--bg') + 1].split(',')) if '--bg' in ARGS else None
RECOLOR = {}
for i, a in enumerate(ARGS):
    if a == '--recolor':
        f, t = ARGS[i + 1].split('=')
        RECOLOR[tuple(int(c) for c in f.split(','))] = tuple(int(c) for c in t.split(','))
SIZE, MARGIN, TOL = 255, 0.06, 1.2      # icon square, margin (fraction), simplification (pixels)
MIN_AREA = float(ARGS[ARGS.index('--min-area') + 1]) if '--min-area' in ARGS else 0.002   # smaller loops: anti-aliasing specks


def load(path):
    import os
    img = bpy.data.images.load(os.path.abspath(path))
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32); img.pixels.foreach_get(px)
    px = (px.reshape(h, w, 4) * 255 + 0.5).astype(np.int32)      # bottom row first (y up)
    return px


def palette(px):
    '''The drawing's colors: the most common ones, each pixel given to the nearest (anti-aliasing).'''
    rgb = px[..., :3].reshape(-1, 3)
    q = (rgb // 16)
    keys, counts = np.unique(q[:, 0] * 256 + q[:, 1] * 16 + q[:, 2], return_counts=True)
    order = np.argsort(-counts)
    cols = []
    for k in keys[order]:
        sel = rgb[(q[:, 0] * 256 + q[:, 1] * 16 + q[:, 2]) == k]
        c = sel.mean(axis=0)
        if counts[np.where(keys == k)[0][0]] < 0.01 * len(rgb): break
        if all(np.abs(c - d).sum() > 90 for d in cols): cols.append(c)     # (white and light gray shading: one color)
    cols = np.array(cols)
    label = np.argmin(((rgb[:, None, :] - cols[None]) ** 2).sum(-1), axis=1).reshape(px.shape[:2])
    return cols, label


def loops(mask):
    '''Closed outlines (pixel-corner coordinates) of a mask, region on the left.'''
    h, w = mask.shape
    nxt, edges = {}, []
    for y, x in zip(*np.nonzero(mask)):
        if y == 0 or not mask[y - 1, x]: edges.append(((x, y), (x + 1, y)))            # below empty: left -> right
        if y == h - 1 or not mask[y + 1, x]: edges.append(((x + 1, y + 1), (x, y + 1)))  # above empty: right -> left
        if x == 0 or not mask[y, x - 1]: edges.append(((x, y + 1), (x, y)))            # left empty: down
        if x == w - 1 or not mask[y, x + 1]: edges.append(((x + 1, y), (x + 1, y + 1)))  # right empty: up
    for a, b in edges: nxt.setdefault(a, []).append(b)
    out = []
    while nxt:
        start = next(iter(nxt)); p = start; loop = [p]
        while True:
            bs = nxt[p]; b = bs.pop()
            if not bs: del nxt[p]
            if b == start: break
            loop.append(b); p = b
        out.append(loop)
    return out


def inside_poly(pt, P):
    '''Even-odd test of a point against a closed polygon (a hole's corner lies on no other outline).'''
    x, y = pt
    xs, ys = P[:, 0], P[:, 1]
    xn, yn = np.roll(xs, -1), np.roll(ys, -1)
    cross = (ys > y) != (yn > y)
    with np.errstate(divide='ignore', invalid='ignore'):
        xi = xs + (y - ys) * (xn - xs) / (yn - ys)
    return bool(np.count_nonzero(cross & (x < xi)) % 2)


def simplify(pts, tol):
    '''Douglas-Peucker on a closed loop.'''
    P = np.array(pts, float)
    if len(P) < 4: return P
    far = int(np.argmax(((P - P[0]) ** 2).sum(1)))

    def rdp(Q):
        if len(Q) < 3: return Q
        d = Q[-1] - Q[0]; n = np.hypot(*d)
        R = Q - Q[0]
        dist = np.abs(d[0] * R[:, 1] - d[1] * R[:, 0]) / n if n else np.hypot(*R.T)
        i = int(np.argmax(dist))
        if dist[i] <= tol: return np.array([Q[0], Q[-1]])
        return np.vstack([rdp(Q[:i + 1])[:-1], rdp(Q[i:])])

    A = rdp(np.vstack([P[:far + 1]]))
    B = rdp(np.vstack([P[far:], P[:1]]))
    return np.vstack([A[:-1], B[:-1]])


def main():
    px = load(SRC)
    cols, label = palette(px)
    bg = int(np.argmin(np.abs(cols - np.array(BG)).sum(1))) if BG else int(np.bincount(label.ravel()).argmax())
    fg = label != bg
    ys, xs = np.nonzero(fg)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    scale = SIZE * (1 - 2 * MARGIN) / max(x1 - x0, y1 - y0)
    ox = (SIZE - (x1 - x0) * scale) / 2 - x0 * scale
    oy = (SIZE - (y1 - y0) * scale) / 2 - y0 * scale
    coords, colors = [], []
    for ci, c in enumerate(cols):
        if ci == bg: continue
        rgb = tuple(int(round(v)) for v in c)
        key = min(RECOLOR, key=lambda k: sum(abs(a - b) for a, b in zip(k, rgb)), default=None)
        if key is not None and sum(abs(a - b) for a, b in zip(key, rgb)) < 90: rgb = RECOLOR[key]
        def sarea(P):
            return 0.5 * (P[:, 0] * np.roll(P[:, 1], -1) - np.roll(P[:, 0], -1) * P[:, 1]).sum()
        # small loops are anti-aliasing at another color's edge, not part of the drawing
        polys = [simplify(l, TOL) for l in loops(label == ci) if abs(sarea(np.array(l, float))) > MIN_AREA * label.size]
        polys = [p for p in polys if len(p) >= 3]
        # each outline (region on its left: counterclockwise) is filled with only the holes inside it;
        # all loops in one tessellation made separate pieces (dashes, dots) holes of each other
        outers = [p for p in polys if sarea(p) > 0]
        groups = [[o] for o in outers]
        for hole in (p for p in polys if sarea(p) <= 0):
            inside = [i for i, o in enumerate(outers) if inside_poly(hole[0], o)]
            if inside: groups[min(inside, key=lambda i: abs(sarea(outers[i])))].append(hole)
        for g in groups:
            g = [[(float(x * scale + ox), float(y * scale + oy), 0.0) for x, y in p] for p in g]
            flat = [v for p in g for v in p]
            for tri in tessellate_polygon(g):
                for i in tri:
                    x, y, _ = flat[i]
                    coords += [max(0, min(255, int(round(x)))), max(0, min(255, int(round(y))))]
                colors += (list(rgb) + [255]) * 3
        print('color', rgb, 'loops', len(polys), 'points', sum(map(len, polys)))
    with open(DST, 'wb') as f:
        f.write(b'VCO'); f.write(struct.pack('<B', 0))          # (as Blender's own icon files)
        f.write(struct.pack('<2B', SIZE, SIZE)); f.write(struct.pack('<2B', 0, 0))
        f.write(bytes(coords)); f.write(bytes(colors))
    print('triangles', len(coords) // 6, '->', DST)
    if '--preview' in ARGS: preview(coords, colors, ARGS[ARGS.index('--preview') + 1])


def preview(coords, colors, path, n=256, bg=(48, 48, 48)):
    '''The triangles drawn on a dark (toolbar-like) background, to look at.'''
    import os
    out = np.zeros((n, n, 4), np.float32); out[..., :3] = np.array(bg) / 255; out[..., 3] = 1
    yy, xx = np.mgrid[0:n, 0:n] + 0.5
    for t in range(len(coords) // 6):
        (ax, ay, bx, by, cx, cy) = coords[6 * t:6 * t + 6]
        d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if d == 0: continue
        l1 = ((by - cy) * (xx - cx) + (cx - bx) * (yy - cy)) / d
        l2 = ((cy - ay) * (xx - cx) + (ax - cx) * (yy - cy)) / d
        inside = (l1 >= 0) & (l2 >= 0) & (1 - l1 - l2 >= 0)
        out[inside, :3] = np.array(colors[12 * t:12 * t + 3]) / 255
    img = bpy.data.images.new('preview', n, n); img.pixels.foreach_set(out.ravel())
    img.filepath_raw = os.path.abspath(path); img.file_format = 'PNG'; img.save()


main()
