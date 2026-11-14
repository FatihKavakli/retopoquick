"""G: Build (Snapped) pen: the curve is made in the model's space, not on the screen (perspective view of a sphere).

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_build_pen3d.py -- --out tests/_out/gui_build_pen.json

Real events (window.event_simulate) go through Blender's own keymaps to the tool's keymap.
Writes JSON; exits.
"""

import json
import math
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
from bpy_extras.view3d_utils import location_3d_to_region_2d  # noqa: E402
from mathutils import Euler, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_build_pen3d.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def M(name): return sys.modules[name]
def N(): return M('retopoquick.ui.interface')
def NC(): return M('retopoquick.core.context')
class _NoSession:
    """(phase 3c) The modal session is removed: no session can be running."""
    instance = None


def RF(): return _NoSession          # (the modal session was removed in phase 3c: never running)


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def ov():
    win, area, region = view3d()
    return dict(window=win, area=area, region=region)


def scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=64, v_segments=32, radius=2.0)
    me = bpy.data.meshes.new('nb_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nb_source', me))
    tgt = bpy.data.objects.new('nb_target', bpy.data.meshes.new('nb_target')); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'PERSP'; r3d.view_rotation = Euler((math.pi / 2, 0, 0)).to_quaternion(); r3d.view_location = (0, 0, 0); r3d.view_distance = 9.0
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test scene')


def P3(v):
    win, area, region = view3d()
    return location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector(v))


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def W():
    rq = NC().RQToolContext.instance
    return rq.rftool.rfwidgets['brushstroke'] if rq and rq.rftool else None


def click(xy, **mods):
    ev('MOUSEMOVE', 'NOTHING', xy, **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', xy, **mods); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', xy, **mods); yield 0.3


def key(k, xy, **mods):
    ev(k, 'PRESS', xy, **mods); yield 0.1
    ev(k, 'RELEASE', xy, **mods); yield 0.3


def driver():
    scene()
    yield 0.5
    ev('MOUSEMOVE', 'NOTHING', (40, 40)); yield 0.1          # (a first click in the view: the window takes the events)
    ev('LEFTMOUSE', 'PRESS', (40, 40)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', (40, 40)); yield 0.3
    opts = M('retopoquick.config.options').options
    keep = {k: opts[k] for k in ('polystrips size method', 'polystrips radius')}     # (options persist: put back at the end)
    opts['polystrips size method'] = 'SNAPPED'
    opts['polystrips radius'] = 20
    N().set_active_tool('retopoquick.build')
    yield 1.0
    # two corners on the sphere, seen from the front (the view is far off their great circle's plane)
    A = Vector((-0.6, -0.6, 0.5)).normalized() * 2.0
    B = Vector((0.6, -0.6, 0.5)).normalized() * 2.0
    a, b = P3(A), P3(B)
    ev('MOUSEMOVE', 'NOTHING', a); yield 0.3
    ev('LEFT_CTRL', 'PRESS', a, ctrl=True); yield 0.1
    yield from click(a, ctrl=True)
    ev('LEFT_CTRL', 'RELEASE', a); yield 0.2
    yield from click(b)
    w = W(); npts = len(w.pen_pts) if w else None
    yield from key('RET', b)
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    n = A.cross(B).normalized()
    ds = [v.co.dot(n) for v in bm.verts]
    rs = [v.co.length for v in bm.verts]
    mean = sum(ds) / len(ds) if ds else None
    record('a straight pen line on a sphere follows the great circle through its points (made in the model space, not on the screen)',
           len(bm.faces) >= 2 and mean is not None and abs(mean) < 0.03,
           {'pen points': npts, 'faces': len(bm.faces), 'mean offset from the great circle plane': mean, 'max |offset|': max(map(abs, ds), default=None)})
    record('the strip lies on the sphere', bool(rs) and max(abs(r - 2.0) for r in rs) < 0.05, {'radius range': [min(rs, default=0), max(rs, default=0)]})
    for k, v in keep.items(): opts[k] = v


SHOT = ARGS[ARGS.index('--shot') + 1] if '--shot' in ARGS else None


def shot(name):
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=str(Path(SHOT) / (name + '.png')))


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options
            o['welcome'] = False
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    try: results['trace'] = [list(map(str, x)) for x in NC().TRACE[-150:]]
    except Exception: pass
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('NB_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
