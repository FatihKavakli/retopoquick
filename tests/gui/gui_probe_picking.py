"""G (probe): does click picking return elements that are visually far from the mouse? (HOTFIX 13A, Issues 2 / 6)

    blender --factory-startup --python tests/gui/gui_probe_picking.py -- --out tests/_out/picking_probe.json

In a live RetopoFlow session, for a grid of mouse positions over the viewport and several
setups (target at the origin / moved / rotated, mirror off / X / Z, zoom levels, dense
target), it runs the same nearest-element queries the Select tool and PolyPen use
(accel_nearest2D_vert / _edge / _face with their pixel distances) and checks every returned
element against an independent reference: its screen distance to the mouse, computed with
bpy_extras projection, over the element itself and its mirror images taken in the TARGET's
local frame (what the Mirror modifier shows). A result farther than the threshold is a
"far pick". Writes JSON with counts and examples per setup; exits Blender.
"""

import json
import math
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
from bpy_extras.view3d_utils import location_3d_to_region_2d  # noqa: E402
from mathutils import Matrix, Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'picking_probe.json'
GRID = (36, 24)
results = {'meta': {'blender': bpy.app.version_string}, 'setups': [], 'errors': []}

SETUPS = [
    # name, target location, rotation z (deg), mirror axes, view distance, target grid n
    ('origin, no mirror',          (0.0, 0.0, 3.02), 0,  '',   4.0, 8),
    ('origin, mirror X',           (0.0, 0.0, 3.02), 0,  'x',  4.0, 8),
    ('moved, mirror X',            (0.6, 0.3, 3.02), 0,  'x',  4.0, 8),
    ('moved + rotated, mirror X',  (0.6, 0.3, 3.02), 35, 'x',  4.0, 8),
    ('moved + rotated, mirror XY', (0.6, 0.3, 3.02), 35, 'xy', 4.0, 8),
    ('moved, mirror X, zoom in',   (0.6, 0.3, 3.02), 0,  'x',  1.5, 8),
    ('moved, mirror X, zoom out',  (0.6, 0.3, 3.02), 0,  'x',  12.0, 8),
    ('moved, mirror X, dense',     (0.6, 0.3, 3.02), 0,  'x',  4.0, 40),
    ('thin surface (two sheets)',  (0.6, 0.3, 3.02), 0,  '',   4.0, -8),   # n < 0: thin plate
]


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def make_target(n):
    """Half plane (local x in [0, 1], y in [-0.5, 0.5]) - the usual mirrored-retopo layout."""
    bm = bmesh.new()
    vs = [[bm.verts.new((i / n, j / n - 0.5, 0.0)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    me = bpy.data.meshes.new('probe_target')
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new('probe_target', me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_thin(n, loc):
    """Thin plate source (0.016 thick) and a target with a sheet on each side (back sheet faces -Z)."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(2.4, 2.4, 0.016), verts=bm.verts)
    me = bpy.data.meshes.new('probe_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('probe_source', me)
    bpy.context.scene.collection.objects.link(src)
    src.location = loc
    bm = bmesh.new()
    for z, flip in ((0.01, False), (-0.01, True)):
        vs = [[bm.verts.new((i / n, j / n - 0.5, z)) for j in range(n + 1)] for i in range(n + 1)]
        for i in range(n):
            for j in range(n):
                q = (vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1])
                bm.faces.new(tuple(reversed(q)) if flip else q)
    me = bpy.data.meshes.new('probe_target'); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new('probe_target', me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def setup(loc, rotz, axes, n):
    from tests.fixtures.generate import fast_uv_sphere
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    if n < 0:
        tgt = make_thin(-n, loc)
    else:
        fast_uv_sphere('probe_source', 128, 64, radius=3.0)
        tgt = make_target(n)
    tgt.location = loc
    tgt.rotation_euler = (0, 0, math.radians(rotz))
    if axes:
        m = tgt.modifiers.new('Mirror', 'MIRROR')
        m.use_axis = tuple(a in axes for a in 'xyz')
        m.use_clip = True
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    return tgt


def set_view(dist):
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'PERSP'
    r3d.view_rotation = Quaternion((1, 0, 0, 0))          # top view, looking down -Z
    r3d.view_location = (0.3, 0.0, 3.0)
    r3d.view_distance = dist


def reference_images(obj, axes):
    """World-space reflection matrices of the Mirror modifier (in the object's local frame)."""
    M = obj.matrix_world.copy()
    Mi = M.inverted()
    mats = [Matrix.Identity(4)]
    flips = []
    for k in range(1, 8):
        flip = [(k >> i) & 1 for i in range(3)]
        if any(f and a not in axes for f, a in zip(flip, 'xyz')): continue
        flips.append(flip)
    for flip in flips:
        S = Matrix.Diagonal([(-1 if f else 1) for f in flip] + [1])
        mats.append(M @ S @ Mi)
    return mats


def seg_dist(p, a, b):
    ab = b - a
    l2 = ab.length_squared
    if l2 == 0: return (p - a).length
    t = max(0.0, min(1.0, (p - a).dot(ab) / l2))
    return (p - (a + ab * t)).length


def point_in_poly(p, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if (a.y > p.y) != (b.y > p.y):
            x = a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y)
            if p.x < x: inside = not inside
    return inside


def driver():
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    opts = sys.modules['retopoflow.config.options'].options
    maths = sys.modules['retopoflow.addon_common.common.maths']
    for name, loc, rotz, axes, dist, n in SETUPS:
        tgt = setup(loc, rotz, axes, n)
        set_view(dist)
        yield 0.3
        win, area, region = view3d()
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
        t0 = time.time()
        while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
            if time.time() - t0 > 120: raise RuntimeError('RF did not load')
            yield 0.2
        rf = RF.instance
        yield 0.5
        rgn, r3d = rf.actions.region, rf.actions.r3d
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        yield 0.3
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        obj = rf.rftarget.obj if hasattr(rf.rftarget, 'obj') else bpy.data.objects['probe_target']
        mats = reference_images(obj, axes)
        dpi = rf.drawing.get_dpi_mult()
        def proj(w):
            p = location_3d_to_region_2d(rgn, r3d, w)
            return Vector(p) if p is not None else None
        def images(local_co):
            w0 = obj.matrix_world @ local_co
            return [p for p in (proj(m @ w0) for m in mats) if p is not None]
        rec = {'setup': name, 'mirror': axes, 'dpi': dpi, 'queries': 0, 'back_side': 0, 'far': {'vert': 0, 'edge': 0, 'face': 0},
               'hits': {'vert': 0, 'edge': 0, 'face': 0}, 'examples': []}
        thresholds = {'vert': opts['select dist'], 'edge': opts['select dist'], 'face': opts['select dist']}
        for gi in range(GRID[0]):
            for gj in range(GRID[1]):
                xy = Vector((rgn.width * (0.04 + 0.92 * gi / (GRID[0] - 1)), rgn.height * (0.04 + 0.92 * gj / (GRID[1] - 1))))
                rf.actions.mouse = maths.Point2D(xy)
                rec['queries'] += 1
                for kind in ('vert', 'edge', 'face'):
                    fn = getattr(rf, f'accel_nearest2D_{kind}')
                    elem, _ = fn(max_dist=thresholds[kind])
                    if elem is None: continue
                    rec['hits'][kind] += 1
                    bmelem = getattr(elem, 'bmelem', elem)
                    vco = [bmelem.co] if kind == 'vert' else [v.co for v in bmelem.verts]
                    if all(c.z < 0 for c in vco): rec['back_side'] += 1      # thin plate: the hidden sheet
                    limit = thresholds[kind] * dpi + 1.0
                    if kind == 'vert':
                        d = min(((p - xy).length for p in images(bmelem.co)), default=math.inf)
                        far = d > limit
                    elif kind == 'edge':
                        a_im, b_im = images(bmelem.verts[0].co), images(bmelem.verts[1].co)
                        d = min((seg_dist(xy, a, b) for a, b in zip(a_im, b_im)), default=math.inf)
                        far = d > limit
                    else:
                        polys = list(zip(*[images(v.co) for v in bmelem.verts]))
                        d = 0.0 if any(point_in_poly(xy, poly) for poly in polys) else math.inf
                        if d:
                            d = min((seg_dist(xy, poly[i], poly[(i + 1) % len(poly)]) for poly in polys for i in range(len(poly))), default=math.inf)
                        far = d > limit
                    if far:
                        rec['far'][kind] += 1
                        if len(rec['examples']) < 6:
                            rec['examples'].append({'kind': kind, 'mouse': [round(xy.x), round(xy.y)], 'ref_dist_px': round(d, 1) if d != math.inf else 'inf'})
            if gi % 6 == 5: yield 0.01
        print('PROBE', name, rec['hits'], 'far:', rec['far'], 'back side:', rec['back_side'])
        results['setups'].append(rec)
        rf.done(cancel=True)
        t0 = time.time()
        while RF.instance and time.time() - t0 < 30: yield 0.2
        yield 0.3


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            sys.modules['retopoflow.config.options'].options['source filter mode'] = 'ALL'
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print('PROBE_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
