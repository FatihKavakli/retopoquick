"""G: phase 3b, native Trace in real Blender: no session, each gesture a Blender operator / undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_trace.py -- --out tests/_out/gui_native_trace.json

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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_trace.json'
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
    me = bpy.data.meshes.new('nt_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nt_source', me))
    tgt = bpy.data.objects.new('nt_target', bpy.data.meshes.new('nt_target')); bpy.context.scene.collection.objects.link(tgt)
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
    bm = bmesh.from_edit_mesh(bpy.data.objects['nt_target'].data)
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


def edge_row(n=8, y=0.0, x0=-1.4, x1=1.4):
    """A selected row of edges on the target (what Trace extends)."""
    obj = bpy.data.objects['nt_target']
    bm = bmesh.from_edit_mesh(obj.data)
    bm.clear()
    vs = [bm.verts.new((x0 + (x1 - x0) * i / n, y, 0.0)) for i in range(n + 1)]
    for a, b in zip(vs, vs[1:]): bm.edges.new((a, b))
    for e in list(bm.verts) + list(bm.edges): e.select = True
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test row')


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -3)); yield 0.3
    N().set_active_tool('retopoquick.trace')
    yield 1.0
    record('choosing Trace in the toolbar starts no session', RF().instance is None and N().active_tool_idname() == 'retopoquick.trace', {})
    # Ctrl drag on the empty target: an edge strip on the surface
    c0 = counts()
    yield from stroke([(-1.5, -1.5), (0.0, -1.4), (1.5, -1.5)], steps=6)
    c1 = counts()
    bm = bmesh.from_edit_mesh(bpy.data.objects['nt_target'].data)
    zmax = max((abs(v.co.z) for v in bm.verts), default=1.0)
    record('Ctrl drag with Trace on the empty target makes a strip of edges on the surface (edit mesh), no session',
           c1[0] >= 3 and c1[1] >= 2 and zmax < 1e-3 and RF().instance is None, {'counts': [c0, c1], 'max |z|': zmax})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c2 = counts()
    record("Blender's undo takes the stroke back", c2 == c0, {'counts': c2})
    # a stroke beside a selected edge row: a strip of quads between them
    edge_row()
    yield 0.3
    c3 = counts()
    yield from stroke([(-1.4, 0.9), (0.0, 0.95), (1.4, 0.9)], steps=8)
    c4 = counts()
    record('a stroke beside the selected edge row makes quads between them', c4[2] > c3[2], {'counts': [c3, c4]})
    # = : one more row / segment of the strip just made (the tool's replay)
    t = N().session_tool('Strokes')
    loops0, cross0 = (t.strip_loops, t.strip_crosses) if t else (None, None)
    ev('MOUSEMOVE', 'NOTHING', P(0.0, -2.5)); yield 0.2
    yield from key('EQUAL', P(0.0, -2.5))
    c5 = counts()
    record('= changes the strip just made (cross / loop count), one Blender undo step', c5 != c4 and c5[2] > c4[2], {'counts': [c4, c5], 'loops / crosses': [loops0, cross0]})
    # the Properties panel's counts are the native tool's
    s = bpy.context.window_manager.retopoquick
    t = N().session_tool('Strokes')
    n0 = s.s_Strokes_loop_count if t is not None else None
    if t is not None and n0: s.s_Strokes_loop_count = n0 + 1
    yield 0.4
    c6 = counts()
    record('Properties > Active Tool > Loop Count changes the strip just made (native Trace)', t is not None and bool(n0) and c6[2] > c5[2], {'loop count': n0, 'counts': [c5, c6]})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c7 = counts()
    record("Blender's undo takes the panel change back (one step)", c7 == c5, {'counts': c7})
    # Shift Q: the span mode pie (Blender's own pie menu); Esc closes it
    n0 = NC().trace_count()
    NC().NativePie.entries = []
    ev('MOUSEMOVE', 'NOTHING', P(0.0, -2.0)); yield 0.15
    yield from key('Q', P(0.0, -2.0), shift=True)
    pie = list(NC().NativePie.entries)
    ends = [x for x in NC().trace_since(n0) if x[0] == 'gesture end']
    yield from key('ESC', P(0.0, -2.0))
    record('Shift Q with Trace opens the span mode pie menu (a Blender pie with the span modes; no mesh change)', len(pie) >= 2 and counts() == c7, {'entries': pie})
    # drag a selected edge: it moves on the surface
    bm = bmesh.from_edit_mesh(bpy.data.objects['nt_target'].data)
    sel = [e for e in bm.edges if e.select]
    if sel:
        e = sel[len(sel) // 2]
        mid = (e.verts[0].co + e.verts[1].co) / 2
        before = [v.co.copy() for v in bm.verts]
        p0 = P(mid.x, mid.y)
        yield from drag(p0, (p0[0], p0[1] + 25))
        bm = bmesh.from_edit_mesh(bpy.data.objects['nt_target'].data)
        moved = sum(1 for v, b in zip(bm.verts, before) if (v.co - b).length > 1e-3)
        zmax = max(abs(v.co.z) for v in bm.verts)
        record('dragging a selected edge moves its vertices on the surface', moved >= 2 and zmax < 1e-3 and counts() == c7, {'moved': moved})
    else:
        record('dragging a selected edge moves its vertices on the surface', False, {'selected edges': 0})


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
    print('NT_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
