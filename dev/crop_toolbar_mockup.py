"""Cuts the toolbar mockup (dev/icon_art/toolbar_mockup.png: the tools' tiles one under another, drawn
by the user) into one PNG per tool (4x, smoothed), the input of dev/make_tool_icon.py:

    blender -b --factory-startup --python dev/crop_toolbar_mockup.py -- dev/icon_art/toolbar_mockup.png dev/icon_art
    blender -b --factory-startup --python dev/make_tool_icon.py -- dev/icon_art/build.png retopoquick/assets/icons/build.dat --bg 42,42,42 --min-area 0.0002
"""
import bpy, numpy as np, sys, os
src, outdir = sys.argv[-2], sys.argv[-1]
img = bpy.data.images.load(src); w,h = img.size
px = np.empty(w*h*4, np.float32); img.pixels.foreach_get(px)
px = px.reshape(h,w,4)[::-1].copy()            # top row first
g = (px[...,:3]*255+.5).astype(int)
tile = (np.abs(g - 42).sum(-1) <= 3) | (np.abs(g - 30).sum(-1) > 9)   # tile gray or drawing (not the dark frame)
dark = np.abs(g - 30).sum(-1) <= 3
rows = (~dark).sum(1) > 60
cols = (~dark).sum(0) > 300
x0, x1 = np.nonzero(cols)[0][[0,-1]]
runs, cur = [], None
for y, r in enumerate(rows):
    if r and cur is None: cur = y
    if not r and cur is not None: runs.append((cur, y)); cur = None
if cur is not None: runs.append((cur, h))
runs = [r for r in runs if r[1]-r[0] > 40]
print('x', x0, x1, 'tiles', runs)
names = ['draw', 'build', 'trace', 'contour', 'patch', 'sculpt', 'relax']
for name, (y0, y1) in zip(names, runs):
    c = px[y0+2:y1-2, x0+2:x1-1].copy()
    gg = (c[...,:3]*255+.5).astype(int)
    c[np.abs(gg-30).sum(-1) <= 9, :3] = 42/255          # (dark frame bits -> tile gray)
    # 4x bilinear upscale: smoother traced outlines
    H, W = c.shape[:2]; S = 4
    yy = np.clip((np.arange(H*S)+.5)/S-.5, 0, H-1); xx = np.clip((np.arange(W*S)+.5)/S-.5, 0, W-1)
    y0i = np.floor(yy).astype(int); x0i = np.floor(xx).astype(int)
    y1i = np.minimum(y0i+1, H-1); x1i = np.minimum(x0i+1, W-1)
    fy = (yy-y0i)[:,None,None]; fx = (xx-x0i)[None,:,None]
    up = (c[y0i][:,x0i]*(1-fy)*(1-fx) + c[y0i][:,x1i]*(1-fy)*fx + c[y1i][:,x0i]*fy*(1-fx) + c[y1i][:,x1i]*fy*fx)
    up[...,3] = 1
    o = bpy.data.images.new(name, W*S, H*S); o.pixels.foreach_set(np.ascontiguousarray(up[::-1], dtype=np.float32).ravel())
    o.filepath_raw = os.path.join(outdir, name + '.png'); o.file_format = 'PNG'; o.save()
    print('saved', name, W*S, H*S)
