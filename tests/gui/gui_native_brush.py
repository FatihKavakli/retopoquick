"""G: phase 3b, native Sculpt and Relax in real Blender: no session, each gesture a Blender operator / undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_brush.py -- --out tests/_out/gui_native_brush.json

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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_brush.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def M(name): return sys.modules[name]
def N(): return M('retopoflow.retopoflow.native_ui')
def NC(): return M('retopoflow.retopoflow.native_core')
class _NoSession:
    """(phase 3c) The modal session is removed: no session can be running."""
    instance = None


def RF(): return M('retopoflow.retopoflow.retopoflow').RetopoFlow if 'retopoflow.retopoflow.retopoflow' in sys.modules else _NoSession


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
    me = bpy.data.meshes.new('nr_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nr_source', me))
    tgt = bpy.data.objects.new('nr_target', bpy.data.meshes.new('nr_target')); bpy.context.scene.collection.objects.link(tgt)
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
    bm = bmesh.from_edit_mesh(bpy.data.objects['nr_target'].data)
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


def grid_target(n=10, size=0.25, jitter=0.0):
    """An n x n quad grid on the source plane (optionally jittered in x / y), nothing selected."""
    import random
    random.seed(7)
    obj = bpy.data.objects['nr_target']
    bm = bmesh.from_edit_mesh(obj.data)
    bm.clear()
    vs = [[bm.verts.new(((i - n / 2) * size + (random.uniform(-jitter, jitter) if 0 < i < n and 0 < j < n else 0),
                         (j - n / 2) * size + (random.uniform(-jitter, jitter) if 0 < i < n and 0 < j < n else 0), 0.0))
           for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    for e in list(bm.verts) + list(bm.edges) + list(bm.faces): e.select = False
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test grid')


def coords():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nr_target'].data)
    return [v.co.copy() for v in bm.verts]


def moved(a, b):
    return sum(1 for p, q in zip(a, b) if (p - q).length > 1e-4) if len(a) == len(b) else -1


def spacing_var():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nr_target'].data)
    ls = [e.calc_length() for e in bm.edges]
    m = sum(ls) / len(ls)
    return sum((l - m) ** 2 for l in ls) / len(ls)


def brush_drag(pts, hold=0.0, steps=8, **mods):
    ps = [P(*p) for p in pts]
    ev('MOUSEMOVE', 'NOTHING', ps[0], **mods); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (ps[0][0] + 1, ps[0][1]), **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', ps[0], **mods); yield 0.1
    for a, b in zip(ps, ps[1:]):
        for i in range(1, steps + 1):
            ev('MOUSEMOVE', 'NOTHING', (a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps), **mods); yield 0.04
    if hold: yield hold
    ev('LEFTMOUSE', 'RELEASE', ps[-1], **mods); yield 0.4


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -3)); yield 0.3
    opts = M('retopoflow.config.options').options
    grid_target()
    yield 0.3
    N().set_active_tool('retopoquick.sculpt')
    yield 1.0
    record('choosing Sculpt in the toolbar starts no session', RF().instance is None and N().active_tool_idname() == 'retopoquick.sculpt', {})
    # Sculpt: a drag moves the vertices under the brush along the surface
    a = coords()
    yield from brush_drag([(-0.4, 0.0), (0.4, 0.1)])
    b = coords()
    zmax = max(abs(v.z) for v in b)
    record('a Sculpt drag moves the vertices under the brush (they stay on the surface); no session',
           moved(a, b) > 0 and zmax < 1e-3 and RF().instance is None, {'moved': moved(a, b), 'max |z|': zmax})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c = coords()
    record("Blender's undo takes the whole Sculpt stroke back (one step)", moved(a, c) == 0, {'still moved': moved(a, c)})
    # F: brush size (move the mouse, click to confirm)
    r0 = opts['tweak radius']
    p = P(0.0, -2.0)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.15
    n0 = NC().trace_count()
    ev('F', 'PRESS', p); yield 0.1
    ev('F', 'RELEASE', p); yield 0.2
    for i in range(1, 6):
        ev('MOUSEMOVE', 'NOTHING', (p[0] + i * 12, p[1])); yield 0.08
    q = (p[0] + 60, p[1])
    ev('LEFTMOUSE', 'PRESS', q); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', q); yield 0.4
    r1 = opts['tweak radius']
    results['meta']['F trace'] = [list(map(str, x)) for x in NC().trace_since(n0) if x[0] != 'feed' or x[1] != 'TIMER'][:40]
    record('F with Sculpt: the brush radius follows the mouse, a click confirms it (no mesh change)', r1 != r0 and moved(a, coords()) == 0, {'radius': [r0, r1]})
    # Relax: a jittered grid gets more even under a held stroke
    grid_target(jitter=0.08)
    yield 0.3
    N().set_active_tool('retopoquick.relax')
    yield 0.8
    record('choosing Relax in the toolbar starts no session', RF().instance is None and N().active_tool_idname() == 'retopoquick.relax', {})
    v0 = spacing_var()
    a = coords()
    yield from brush_drag([(-0.6, -0.3), (0.6, 0.3), (-0.6, 0.3)], hold=0.6)
    v1 = spacing_var()
    b = coords()
    zmax = max(abs(v.z) for v in b)
    record('a Relax stroke evens the jittered grid (edge length variance down), on the surface',
           v1 < v0 * 0.9 and zmax < 1e-3, {'variance': [round(v0, 6), round(v1, 6)], 'moved': moved(a, b)})
    # holding the brush still keeps relaxing (its timer)
    p = P(0.0, 0.0)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1])); yield 0.1
    c0 = coords()
    ev('LEFTMOUSE', 'PRESS', p); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 2, p[1])); yield 0.1
    c1 = coords()
    yield 0.8
    c2 = coords()
    ev('LEFTMOUSE', 'RELEASE', p); yield 0.4
    record('holding the Relax brush still keeps relaxing (the tool timer runs during the gesture)', moved(c1, c2) > 0, {'moved while held': moved(c1, c2)})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c = coords()
    record("Blender's undo takes the Relax strokes back", moved(a, c) == 0, {'still moved': moved(a, c)})


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            o = M('retopoflow.config.options').options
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
    print('NR_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
