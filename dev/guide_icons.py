"""The toolbar icons (retopoquick/assets/icons/*.dat) as transparent PNGs for the guide (4x supersampled):

    blender -b --factory-startup --python dev/guide_icons.py -- retopoquick/assets/icons retopoquick/help/icons
"""
import bpy, numpy as np, sys, os
src_dir, dst_dir = sys.argv[-2], sys.argv[-1]
N, SS = 96, 4
for name in ['draw', 'build', 'trace', 'contour', 'patch', 'sculpt', 'relax', 'anatomy']:
    b = open(os.path.join(src_dir, name + '.dat'), 'rb').read()
    w, h = b[4], b[5]; data = b[8:]
    nt = len(data) // (6 + 12)
    co, cl = data[:nt * 6], data[nt * 6:]
    M = N * SS
    out = np.zeros((M, M, 4), np.float32)
    yy, xx = np.mgrid[0:M, 0:M] + 0.5
    xx = xx / M * w; yy = yy / M * h
    for t in range(nt):
        ax, ay, bx, by, cx, cy = co[6*t:6*t+6]
        d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if d == 0: continue
        x0, x1 = min(ax, bx, cx), max(ax, bx, cx); y0, y1 = min(ay, by, cy), max(ay, by, cy)
        i0, i1 = int(y0 / h * M), int(y1 / h * M) + 2; j0, j1 = int(x0 / w * M), int(x1 / w * M) + 2
        X, Y = xx[i0:i1, j0:j1], yy[i0:i1, j0:j1]
        l1 = ((by - cy) * (X - cx) + (cx - bx) * (Y - cy)) / d
        l2 = ((cy - ay) * (X - cx) + (ax - cx) * (Y - cy)) / d
        ins = (l1 >= 0) & (l2 >= 0) & (1 - l1 - l2 >= 0)
        sub = out[i0:i1, j0:j1]
        sub[ins, :3] = np.array(list(cl[12*t:12*t+3]), np.float32) / 255; sub[ins, 3] = 1
    # downsample (premultiplied)
    pm = out.copy(); pm[..., :3] *= pm[..., 3:4]
    small = pm.reshape(N, SS, N, SS, 4).mean(axis=(1, 3))
    a = small[..., 3:4]; small[..., :3] = np.where(a > 0, small[..., :3] / np.maximum(a, 1e-6), 0)
    img = bpy.data.images.new(name, N, N, alpha=True)
    img.pixels.foreach_set(np.ascontiguousarray(small, dtype=np.float32).ravel())   # (y up, as the .dat)
    img.filepath_raw = os.path.join(dst_dir, name + '.png'); img.file_format = 'PNG'; img.save()
    print('ok', name)
