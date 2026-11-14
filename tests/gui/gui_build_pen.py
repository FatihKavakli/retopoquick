"""G: Build with the Snapped size method is a pen (Illustrator style): click / drag points, Enter builds the strip.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_build_pen.py -- --out tests/_out/gui_build_pen.json

Real events (window.event_simulate) go through Blender's own keymaps to the tool's keymap.
Writes JSON; exits.
"""

import json
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
from bpy_extras.view3d_utils import location_3d_to_region_2d  # noqa: E402
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_build_pen.json'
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
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=30, y_segments=30, size=4.0)
    me = bpy.data.meshes.new('nb_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nb_source', me))
    # another object in front of (above) the source, over the occluder scenario's stroke
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=0.4)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0, -3.2, 1.0))
    me = bpy.data.meshes.new('nb_occluder'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nb_occluder', me))
    tgt = bpy.data.objects.new('nb_target', bpy.data.meshes.new('nb_target')); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = 10.0
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test scene')


def P(x, y):
    win, area, region = view3d()
    return location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, 0)))


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def counts():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    return (len(bm.verts), len(bm.edges), len(bm.faces))


def stroke(pts, steps=4):
    ps = [P(*p) for p in pts]
    ev('MOUSEMOVE', 'NOTHING', ps[0]); yield 0.1
    ev('LEFT_CTRL', 'PRESS', ps[0], ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (ps[0][0] + 1, ps[0][1]), ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'PRESS', ps[0], ctrl=True); yield 0.1
    for a, b in zip(ps, ps[1:]):
        for i in range(1, steps + 1):
            ev('MOUSEMOVE', 'NOTHING', (a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps), ctrl=True); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', ps[-1], ctrl=True); yield 0.2
    ev('LEFT_CTRL', 'RELEASE', ps[-1]); yield 0.4


def key(k, xy, **mods):
    ev(k, 'PRESS', xy, **mods); yield 0.1
    ev(k, 'RELEASE', xy, **mods); yield 0.3


def drag(p0, p1, steps=6):
    ev('MOUSEMOVE', 'NOTHING', p0); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (p0[0] + 1, p0[1])); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', p0); yield 0.1
    ev('LEFTMOUSE', 'PRESS', p0); yield 0.1
    for i in range(1, steps + 1):
        ev('MOUSEMOVE', 'NOTHING', (p0[0] + (p1[0] - p0[0]) * i / steps, p0[1] + (p1[1] - p0[1]) * i / steps)); yield 0.06
    ev('LEFTMOUSE', 'RELEASE', p1); yield 0.4


def W():
    rq = NC().RQToolContext.instance
    return rq.rftool.rfwidgets['brushstroke'] if rq and rq.rftool else None


def click(xy, drag_to=None, **mods):
    ev('MOUSEMOVE', 'NOTHING', xy, **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', xy, **mods); yield 0.1
    end = xy
    if drag_to is not None:
        for i in range(1, 5):
            end = (xy[0] + (drag_to[0] - xy[0]) * i / 4, xy[1] + (drag_to[1] - xy[1]) * i / 4)
            ev('MOUSEMOVE', 'NOTHING', end, **mods); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', end, **mods); yield 0.3


def driver():
    scene()
    yield 0.5
    ev('MOUSEMOVE', 'NOTHING', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -3)); yield 0.3
    opts = M('retopoquick.config.options').options
    keep = {k: opts[k] for k in ('polystrips size method', 'polystrips radius')}     # (options persist: put back at the end)
    opts['polystrips size method'] = 'SNAPPED'
    opts['polystrips radius'] = 40
    N().set_active_tool('retopoquick.build')
    yield 1.0
    ev('MOUSEMOVE', 'NOTHING', P(-1.5, 0)); yield 0.3
    record('Snapped: no brush (the widget is a pen)', W() is not None and W().pen_on(), {})
    c0 = counts()
    # Ctrl click: a corner; click + drag: a smooth point; click: a corner
    ev('LEFT_CTRL', 'PRESS', P(-1.5, 0), ctrl=True); yield 0.1
    yield from click(P(-1.5, 0), ctrl=True)
    ev('LEFT_CTRL', 'RELEASE', P(-1.5, 0)); yield 0.2
    yield from click(P(0, 0.6), drag_to=P(0.6, 0.6))
    yield from click(P(1.5, 0))
    w = W()
    n = len(w.pen_pts) if w else None
    smooth = w is not None and n == 3 and (w.pen_pts[1][1] - w.pen_pts[1][0]).length > 0.1
    record('Ctrl click, then click / drag: three pen points (the dragged one has handles), nothing built yet',
           n == 3 and smooth and counts() == c0, {'points': n, 'state': w._fsm.state if w else None})
    ev('MOUSEMOVE', 'NOTHING', P(1.8, -0.8)); yield 0.3
    if SHOT: shot('pen')
    yield from key('BACK_SPACE', P(1.8, -0.8))
    record('Backspace removes the last point (not the delete menu of Blender)', len(W().pen_pts) == 2 and counts() == c0, {'points': len(W().pen_pts)})
    yield from click(P(1.5, 0))
    yield from key('RET', P(1.5, 0))
    c1 = counts()
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    ys = [v.co.y for v in bm.verts]
    record('Enter builds a strip of quads along the curve (it bends up through the dragged point)',
           c1[2] >= 2 and W()._fsm.state == 'main' and max(ys, default=0) > 0.3, {'counts': [c0, c1], 'max y': max(ys, default=None)})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    record("Blender's undo takes the strip back", counts() == c0, {'counts': counts()})
    # Esc drops the curve
    ev('LEFT_CTRL', 'PRESS', P(-1.5, -2), ctrl=True); yield 0.1
    yield from click(P(-1.5, -2), ctrl=True)
    ev('LEFT_CTRL', 'RELEASE', P(-1.5, -2)); yield 0.2
    yield from click(P(1.5, -2))
    yield from key('ESC', P(1.5, -2))
    record('Esc drops the curve: nothing built', counts() == c0 and W()._fsm.state == 'main' and not W().pen_pts, {'counts': counts()})
    # click the first point again: a closed ring
    ring = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    ev('LEFT_CTRL', 'PRESS', P(*ring[0]), ctrl=True); yield 0.1
    yield from click(P(*ring[0]), ctrl=True)
    ev('LEFT_CTRL', 'RELEASE', P(*ring[0])); yield 0.2
    for q in ring[1:]: yield from click(P(*q))
    yield from click(P(*ring[0]))
    c2 = counts()
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    boundary = sum(1 for e in bm.edges if e.is_boundary)
    record('clicking the first point closes the curve: a ring of quads (no open ends)',
           c2[2] >= 4 and c2[0] == 2 * c2[2] and W()._fsm.state == 'main', {'counts': c2, 'boundary edges': boundary})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    # another object passing in front of the curve: the strip stays on the surface it started on
    ev('LEFT_CTRL', 'PRESS', P(-1.5, -3.2), ctrl=True); yield 0.1
    yield from click(P(-1.5, -3.2), ctrl=True)
    ev('LEFT_CTRL', 'RELEASE', P(-1.5, -3.2)); yield 0.2
    yield from click(P(1.5, -3.2))
    yield from key('RET', P(1.5, -3.2))
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    zs = [v.co.z for v in bm.verts]
    record('an object in front of the curve: the strip stays on the source behind it (no jump onto the object)',
           counts()[2] >= 2 and max((abs(z) for z in zs), default=1) < 0.05, {'counts': counts(), 'max |z|': max((abs(z) for z in zs), default=None)})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    # Brush size method: the brush again
    opts['polystrips size method'] = 'BRUSH'
    yield from stroke([(-1.5, 0.0), (0.0, 0.2), (1.5, 0.0)])
    record('Brush size method: Ctrl drag is the brush stroke again', counts()[2] >= 2 and not W().pen_on(), {'counts': counts()})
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
