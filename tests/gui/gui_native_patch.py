"""G: phase 3b, native Patch in real Blender: no session, each gesture a Blender operator / undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_patch.py -- --out tests/_out/gui_native_patch.json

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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_patch.json'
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
    me = bpy.data.meshes.new('np_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('np_source', me))
    tgt = bpy.data.objects.new('np_target', bpy.data.meshes.new('np_target')); bpy.context.scene.collection.objects.link(tgt)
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
    bm = bmesh.from_edit_mesh(bpy.data.objects['np_target'].data)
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


def hole_target():
    """A 6 x 6 quad grid with a 2 x 2 hole in the middle (its middle vertex removed), nothing selected."""
    obj = bpy.data.objects['np_target']
    bm = bmesh.from_edit_mesh(obj.data)
    bm.clear()
    n, sz = 6, 0.5
    vs = [[bm.verts.new((-1.5 + i * sz, -1.5 + j * sz, 0.0)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if not (2 <= i < 4 and 2 <= j < 4): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    bm.verts.remove(vs[3][3])
    for e in list(bm.verts) + list(bm.edges) + list(bm.faces): e.select = False
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test hole')


def tool():
    rq = NC().RQNative.instance
    return next((t for t in rq.rftools if t.name == 'Patches'), None) if rq else None


def wheel(up, xy, **mods):
    ev('WHEELUPMOUSE' if up else 'WHEELDOWNMOUSE', 'PRESS', xy, **mods); yield 0.3


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -3)); yield 0.3
    hole_target()
    yield 0.3
    N().set_active_tool('retopoquick.patch')
    yield 1.0
    record('choosing Patch in the toolbar starts no session', RF().instance is None and N().active_tool_idname() == 'retopoquick.patch', {})
    # Alt click on an edge of the hole: Blender's own loop select (Patch leaves Alt LMB to Blender) selects the
    # hole's boundary loop; Patch shows its fill preview
    bpy.context.tool_settings.mesh_select_mode = (False, True, False)
    p = P(0.0, 0.5)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.15
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1])); yield 0.15
    ev('LEFT_ALT', 'PRESS', p, alt=True); yield 0.05
    ev('LEFTMOUSE', 'PRESS', p, alt=True); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', p, alt=True); yield 0.05
    ev('LEFT_ALT', 'RELEASE', p); yield 0.2
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 2, p[1])); yield 0.3
    bm = bmesh.from_edit_mesh(bpy.data.objects['np_target'].data)
    sel = sum(1 for e in bm.edges if e.select)
    t = tool()
    n = len(t.ps_solutions) if t else 0
    record('Alt click on the hole edge (Blender loop select) selects its boundary loop; Patch shows its fill preview (no mesh change)',
           sel == 8 and n >= 1 and counts()[2] == 32, {'selected edges': sel, 'strategies': n})
    # Shift wheel: the next strategy; = : one ring more
    s0, r0 = t.ps_params['solution'], t.ps_params['rings']
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 2, p[1])); yield 0.15
    yield from wheel(True, (p[0] + 2, p[1]), shift=True)
    s1 = t.ps_params['solution']
    yield from key('EQUAL', (p[0] + 2, p[1]))
    r1 = t.ps_params['rings']
    record('Shift wheel picks the next strategy, = adds a ring (the preview follows; no mesh change)',
           (n == 1 or s1 != s0) and r1 == r0 + 1 and counts()[2] == 32, {'solution': [s0, s1], 'rings': [r0, r1], 'strategies': n})
    # F: create the patch (one Blender undo step)
    c0 = counts()
    yield from key('F', (p[0] + 2, p[1]))
    c1 = counts()
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c2 = counts()
    record('F creates the patch; Blender undo takes it back', c1[2] > c0[2] and c2 == c0, {'counts': [c0, c1, c2]})
    # after the undo the selection (the boundary) is back: Properties > Create Patch makes it again
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 3, p[1])); yield 0.2
    with bpy.context.temp_override(**ov()):
        r = bpy.ops.retopoquick.session_action(tool='Patches', method='fill_patch')
    yield 0.3
    c3 = counts()
    record('Properties > Active Tool > Create Patch (native Patch) makes the patch', 'FINISHED' in r and c3[2] > c0[2], {'counts': [c0, c3]})
    # Properties > Density is the tool's value
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 4, p[1])); yield 0.2
    st = bpy.context.window_manager.retopoquick
    t = tool()
    st.s_Patches_var_rings = 2
    yield 0.2
    record('Properties > Active Tool > Density (rings) is the native tool value', t is not None and t.ps_params['rings'] == 2, {'rings': t.ps_params['rings'] if t else None})
    # F with nothing to fill goes to Blender (its own Fill, F): select nothing, F, no RetopoQuick step
    n0 = NC().trace_count()
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 5, p[1])); yield 0.15
    yield from key('A', (p[0] + 5, p[1]), alt=True)          # (Blender: select none)
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 5, p[1])); yield 0.2
    yield from key('F', (p[0] + 5, p[1]))
    ends = [x for x in NC().trace_since(n0) if x[0] == 'gesture end']
    bm = bmesh.from_edit_mesh(bpy.data.objects['np_target'].data)
    nsel = sum(1 for e in bm.edges if e.select)
    record('Alt A (Blender select none), then F with no boundary selected is passed on to Blender (no RetopoQuick undo step)', nsel == 0 and ends and ends[-1][1] is True, {'selected': nsel, 'ends': [list(map(str, e)) for e in ends]})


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
    print('NP_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
