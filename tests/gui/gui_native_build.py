"""G: phase 3b, native Build in real Blender: no session, each gesture a Blender operator / undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_build.py -- --out tests/_out/gui_native_build.json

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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_build.json'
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


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -3)); yield 0.3
    N().set_active_tool('retopoquick.build')
    yield 1.0
    record('choosing Build in the toolbar starts no session', RF().instance is None and N().active_tool_idname() == 'retopoquick.build', {})
    # Ctrl drag: a strip on the surface
    c0 = counts()
    yield from stroke([(-1.5, 0.0), (0.0, 0.2), (1.5, 0.0)])
    c1 = counts()
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    zmax = max((abs(v.co.z) for v in bm.verts), default=1.0)
    record('Ctrl drag with Build makes a strip of quads on the surface (in the edit mesh), no session',
           c1[2] >= 2 and zmax < 1e-3 and RF().instance is None, {'counts': [c0, c1], 'max |z|': zmax})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c2 = counts()
    with bpy.context.temp_override(**ov()): bpy.ops.ed.redo()
    yield 0.4
    c3 = counts()
    record("Blender's undo takes the strip back, redo puts it back", c2 == c0 and c3 == c1, {'undo': c2, 'redo': c3})
    # = / - : the cut count of the selected strip
    ev('MOUSEMOVE', 'NOTHING', P(0.0, -2.5)); yield 0.2
    yield from key('EQUAL', P(0.0, -2.5))
    c4 = counts()
    yield from key('MINUS', P(0.0, -2.5))
    yield from key('MINUS', P(0.0, -2.5))
    c5 = counts()
    record('= adds a segment to the selected strip, - removes one (each a Blender undo step)', c4[2] == c3[2] + 1 and c5[2] == c4[2] - 2, {'counts': [c3, c4, c5]})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c6 = counts()
    record("Blender's undo takes the last - back", c6[2] == c5[2] + 1, {'counts': c6})
    # the Properties panel's Cut Count is the native tool's
    s = bpy.context.window_manager.retopoquick
    t = N().session_tool('PolyStrips')
    n0 = s.s_PolyStrips_var_cut_count if t is not None else None
    if t is not None: s.s_PolyStrips_var_cut_count = n0 + 2
    yield 0.4
    c7 = counts()
    record('Properties > Active Tool > Cut Count changes the selected strip (native Build)', t is not None and c7[2] == c6[2] + 2, {'cut count': n0, 'counts': [c6, c7]})
    # curve handles (on for Build): drag a control point of the selected strip
    rq = NC().RQToolContext.instance
    sets = rq.ch_sets() if rq else []
    pt = None
    if sets:
        hs = sets[0]
        k = len(hs.ctrl) // 2
        pt = hs.ctrl[k].pos.copy()
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    before = [v.co.copy() for v in bm.verts]
    if pt is not None:
        yield from drag(P(pt.x, pt.y), P(pt.x, pt.y + 0.5))
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    moved = sum(1 for v, b in zip(bm.verts, before) if (v.co - b).length > 1e-3) if len(bm.verts) == len(before) else -1
    zmax = max((abs(v.co.z) for v in bm.verts), default=1.0)
    record('curve handles: dragging a control point of the strip bends it (vertices move, stay on the surface, topology kept)',
           pt is not None and moved > 0 and counts() == c7 and zmax < 1e-3, {'sets': len(sets), 'moved': moved, 'max |z|': zmax})
    # F: brush size (move the mouse, click to confirm); Esc cancels
    opts = M('retopoquick.config.options').options
    r0 = opts['polystrips radius']
    p = P(0.0, -2.0)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.15
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1])); yield 0.15
    ev('F', 'PRESS', (p[0] + 1, p[1])); yield 0.1
    ev('F', 'RELEASE', (p[0] + 1, p[1])); yield 0.2
    for i in range(1, 6):
        ev('MOUSEMOVE', 'NOTHING', (p[0] + 1 + i * 12, p[1])); yield 0.08
    q = (p[0] + 61, p[1])
    ev('LEFTMOUSE', 'PRESS', q); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', q); yield 0.4
    r1 = opts['polystrips radius']
    rq = NC().RQToolContext.instance
    record('F with Build: brush size follows the mouse, a click confirms it (no mesh change)', r1 != r0 and counts() == c7 and rq is not None and rq.tool_idle(),
           {'radius': [r0, r1]})
    # Alt + wheel: the selected strip's width
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    w0 = max(v.co.y for v in bm.verts) - min(v.co.y for v in bm.verts)
    ev('MOUSEMOVE', 'NOTHING', P(0.0, -2.5)); yield 0.15
    ev('WHEELUPMOUSE', 'PRESS', P(0.0, -2.5), alt=True); yield 0.4
    bm = bmesh.from_edit_mesh(bpy.data.objects['nb_target'].data)
    w1 = max(v.co.y for v in bm.verts) - min(v.co.y for v in bm.verts)
    record('Alt + wheel with Build changes the selected strip width (topology kept)', abs(w1 - w0) > 1e-3 and counts() == c7, {'extent': [round(w0, 4), round(w1, 4)]})
    # a key the tool does not use here goes to Blender (V off a curve point: no RetopoQuick step)
    ev('MOUSEMOVE', 'NOTHING', P(-3.0, 2.8)); yield 0.15
    ev('MOUSEMOVE', 'NOTHING', P(-2.9, 2.8)); yield 0.15
    n0 = NC().trace_count()
    yield from key('V', P(-2.9, 2.8))
    ends = [x for x in NC().trace_since(n0) if x[0] == 'gesture end']
    yield 0.3
    # (Blender's rip is modal: Esc ends it if it started)
    yield from key('ESC', P(-3.0, 2.8))
    record('a tool key with nothing to do there (V off a curve point) is passed on to Blender; no RetopoQuick undo step',
           ends and ends[-1][1] is True and counts() == c7, {'gesture ends': [list(map(str, e)) for e in ends]})


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options
            o['welcome'] = False
            o['polystrips size method'] = 'BRUSH'      # (the brush stroke; Snapped is the pen: gui_build_pen.py)
            o['polystrips radius'] = 40                # (options persist between runs)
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
