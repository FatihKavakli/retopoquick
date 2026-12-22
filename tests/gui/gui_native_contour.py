"""G: phase 3b, native Contour in real Blender: no session, each gesture a Blender operator / undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_contour.py -- --out tests/_out/gui_native_contour.json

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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_contour.json'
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
    import math
    from mathutils import Matrix
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=48, radius1=0.6, radius2=0.6, depth=4.0)
    side = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-6]
    bmesh.ops.subdivide_edges(bm, edges=side, cuts=15, use_grid_fill=True)
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2, 3, 'Y'))
    me = bpy.data.meshes.new('nc_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nc_source', me))
    tgt = bpy.data.objects.new('nc_target', bpy.data.meshes.new('nc_target')); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    r3d.view_rotation = Quaternion((math.cos(math.pi / 4), math.sin(math.pi / 4), 0, 0))      # front view (looking +Y)
    r3d.view_location = (0, 0, 0); r3d.view_distance = 7.0
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test scene')

def P(x, y):
    win, area, region = view3d()
    return location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, 0, y)))     # (x, z on the front view)


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def counts():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data)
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


def cut(x):
    yield from stroke([(x, -1.3), (x, 1.3)], steps=6)


def coords():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data)
    return [v.co.copy() for v in bm.verts]


def moved(a, b):
    return sum(1 for p, q in zip(a, b) if (p - q).length > 1e-4) if len(a) == len(b) else -1


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -2)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -2)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -2)); yield 0.3
    N().set_active_tool('retopoquick.contour')
    yield 1.0
    record('choosing Contour in the toolbar starts no session', RF().instance is None and N().active_tool_idname() == 'retopoquick.contour', {})
    c0 = counts()
    yield from cut(-1.0)
    c1 = counts()
    record('Ctrl drag across the cylinder with Contour makes a closed loop around it (edit mesh), no session',
           c1[0] >= 6 and c1[1] == c1[0] and c1[2] == 0 and RF().instance is None, {'counts': [c0, c1]})
    # Shift + wheel with SDF: the count changes at every step; the section is computed once (the
    # steps reuse the first step's plane, cached)
    opts = M('retopoquick.config.options').options
    method0 = opts['contours method']; opts['contours method'] = 'SDF'
    Ops = M('retopoquick.tools.contour.ops').Contour_Ops
    orig, computed = Ops._ct_crawl_compute, []
    Ops._ct_crawl_compute = lambda self, *a, **k: (computed.append(1), orig(self, *a, **k))[1]
    q = P(2.5, 1.8)
    ev('MOUSEMOVE', 'NOTHING', q); yield 0.2
    ev('LEFT_SHIFT', 'PRESS', q, shift=True); yield 0.1
    steps = []
    for _ in range(3):
        ev('WHEELUPMOUSE', 'PRESS', q, shift=True); yield 0.3
        steps.append(counts()[0])
    ev('LEFT_SHIFT', 'RELEASE', q); yield 0.2
    Ops._ct_crawl_compute = orig
    opts['contours method'] = method0
    record('Shift + wheel (SDF): one more vertex per step; the section is computed once for the three steps',
           steps == [c1[0] + 1, c1[0] + 2, c1[0] + 3] and len(computed) == 1, {'verts': [c1[0]] + steps, 'sections computed': len(computed)})
    with bpy.context.temp_override(**ov()):
        for _ in range(3): bpy.ops.ed.undo()
    yield 0.4
    # = : one more vertex around the selected (free) loop; Blender undo takes it back
    ev('MOUSEMOVE', 'NOTHING', P(2.5, 1.8)); yield 0.2
    yield from key('EQUAL', P(2.5, 1.8))
    ce = counts()
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    cu = counts()
    record('= adds a vertex around the selected loop (one Blender undo step)', ce[0] == c1[0] + 1 and cu == c1, {'counts': [c1, ce, cu]})
    yield from cut(0.0)
    c2 = counts()
    record('a second cut next to the selected loop is connected to it (a ring of quads)', c2[2] >= 6, {'counts': [c1, c2]})
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c3 = counts()
    with bpy.context.temp_override(**ov()): bpy.ops.ed.redo()
    yield 0.4
    c4 = counts()
    record("Blender's undo takes the second cut back, redo puts it back", c3 == c1 and c4 == c2, {'undo': c3, 'redo': c4})
    c5 = c4
    # the panel: Twist Right (an action of the tool) is one Blender undo step
    a = coords()
    with bpy.context.temp_override(**ov()):
        r = bpy.ops.retopoquick.tool_action(tool='Contours', method='twist_selected', arg=1, has_arg=True)
    yield 0.3
    b = coords()
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
    yield 0.4
    c = coords()
    record('Properties > Active Tool > Twist Right turns the selected loop (native Contour); Blender undo takes it back',
           'FINISHED' in r and moved(a, b) > 0 and moved(a, c) == 0, {'moved by twist': moved(a, b), 'after undo': moved(a, c)})
    # R: rotate the loop in its plane (move the mouse, click to confirm)
    a = coords()
    p = P(0.5, 1.6)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.15
    ev('R', 'PRESS', p); yield 0.1
    ev('R', 'RELEASE', p); yield 0.2
    for i in range(1, 6):
        ev('MOUSEMOVE', 'NOTHING', (p[0] + i * 10, p[1] - i * 6)); yield 0.08
    q = (p[0] + 50, p[1] - 30)
    ev('LEFTMOUSE', 'PRESS', q); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', q); yield 0.4
    b = coords()
    rq = NC().RQToolContext.instance
    record('R with Contour rotates the selected loop about its plane normal; a click confirms', moved(a, b) > 0 and counts() == c5 and rq is not None and rq.tool_idle(),
           {'moved': moved(a, b)})
    # drag the selected loop: it slides along the cylinder
    a = coords()
    bm = bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data)
    e = next(e for e in bm.edges if e.select)
    mid = (e.verts[0].co + e.verts[1].co) / 2
    p0 = P(mid.x, mid.z)
    yield from drag(p0, (p0[0] + 40, p0[1]))
    b = coords()
    record('dragging the selected loop slides it along the surface', moved(a, b) > 0 and counts() == c5, {'moved': moved(a, b)})


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options
            o['welcome'] = False
            o['contours mode'] = 'CUT'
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
    print('NC_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
