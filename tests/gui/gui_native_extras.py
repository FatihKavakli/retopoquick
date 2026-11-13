"""G: phase 3b, native extras (phase 3c-1) in real Blender: no session, each gesture a Blender operator / undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_extras.py -- --out tests/_out/gui_native_extras.json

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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_extras.json'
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
    me = bpy.data.meshes.new('nx_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nx_source', me))
    tgt = bpy.data.objects.new('nx_target', bpy.data.meshes.new('nx_target')); bpy.context.scene.collection.objects.link(tgt)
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
    bm = bmesh.from_edit_mesh(bpy.data.objects['nx_target'].data)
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


def grid_target(n=8, size=0.3):
    obj = bpy.data.objects['nx_target']
    bm = bmesh.from_edit_mesh(obj.data)
    bm.clear()
    vs = [[bm.verts.new(((i - n / 2) * size, (j - n / 2) * size, 0.0)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    for e in list(bm.verts) + list(bm.edges) + list(bm.faces): e.select = False
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test grid')


def vert_near(x, y):
    bm = bmesh.from_edit_mesh(bpy.data.objects['nx_target'].data)
    bm.verts.ensure_lookup_table()
    v = min(bm.verts, key=lambda v: (v.co.x - x) ** 2 + (v.co.y - y) ** 2)
    layer = bm.verts.layers.int.get('pin')
    return v.index, v.co.copy(), v.select, (v[layer] if layer is not None else None)


def click(x, y, **mods):
    p = P(x, y)
    ev('MOUSEMOVE', 'NOTHING', p, **mods); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1]), **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', p, **mods); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', p, **mods); yield 0.3


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -3)); yield 0.3
    opts = M('retopoquick.config.options').options
    grid_target()
    yield 0.3
    N().set_active_tool('retopoquick.draw')
    yield 0.8
    ev('MOUSEMOVE', 'NOTHING', P(2.5, 2.5)); yield 0.2
    rq = NC().RQToolContext.instance
    msg = (rq._overlay or ('',))[0] if rq else ''
    record('the first native tool use in an unsaved file shows the save warning in the status bar (once)', 'not saved' in msg, {'message': msg})
    # pin: click a vertex (Draw selects it), P pins it; Sculpt leaves it where it is; Alt P unpins
    yield from click(0.0, 0.0)
    i0, co0, sel, pin = vert_near(0.0, 0.0)
    yield from key('P', P(0.0, 0.0))
    _, _, _, pin1 = vert_near(0.0, 0.0)
    record('P with a RetopoQuick tool pins the selected vertex (the pin attribute is made then)', sel and pin1 == 1, {'selected': sel, 'pin before / after': [pin, pin1]})
    N().set_active_tool('retopoquick.sculpt')
    yield 0.6
    yield from click(-3.0, 2.8)                          # (deselect: nothing selected, the brush acts on everything)
    p0, p1 = P(-0.3, 0.0), P(0.3, 0.1)
    ev('MOUSEMOVE', 'NOTHING', p0); yield 0.1
    ev('LEFTMOUSE', 'PRESS', p0); yield 0.1
    for k in range(1, 9):
        ev('MOUSEMOVE', 'NOTHING', (p0[0] + (p1[0] - p0[0]) * k / 8, p0[1] + (p1[1] - p0[1]) * k / 8)); yield 0.04
    ev('LEFTMOUSE', 'RELEASE', p1); yield 0.4
    bm = bmesh.from_edit_mesh(bpy.data.objects['nx_target'].data)
    bm.verts.ensure_lookup_table()
    pinned_co = bm.verts[i0].co.copy()
    neighbour_moved = any((v.co - v.co).length > 0 for v in bm.verts)     # (placeholder, see below)
    record('Sculpt leaves the pinned vertex where it is', (pinned_co - co0).length < 1e-5, {'pinned moved by': (pinned_co - co0).length})
    N().set_active_tool('retopoquick.draw')
    yield 0.6
    yield from click(0.0, 0.0)
    yield from key('P', P(0.0, 0.0), alt=True)
    _, _, _, pin2 = vert_near(0.0, 0.0)
    record('Alt P unpins the selected vertex', pin2 == 0, {'pin': pin2})
    # symmetry display: a Mirror modifier (X) and Display Edge: the mirror line on the source is drawn
    with bpy.context.temp_override(**ov()): bpy.ops.retopoquick.symmetry_add()
    opts['symmetry view'] = 'Edge'
    ev('MOUSEMOVE', 'NOTHING', P(1.0, 1.0)); yield 0.2
    ev('MOUSEMOVE', 'NOTHING', P(1.1, 1.0)); yield 0.3
    rq = NC().RQToolContext.instance
    mb = sys.modules['retopoquick.core.parts.overlays']._MV['batches'] if rq else None   # (shared across contexts)
    record('Symmetry display with native tools: the mirror line on the source (Edge) is drawn', bool(mb and mb.get('batches')), {'batches': list((mb or {}).get('batches', {}).keys())})
    # status bar: the tool's hint (as in the session), once the save warning is gone
    if rq and rq._overlay: rq._clear_overlay()
    ev('MOUSEMOVE', 'NOTHING', P(1.2, 1.0)); yield 0.3
    rq = NC().RQToolContext.instance
    raw = getattr(rq, '_statusbar_raw', None) if rq else None
    record("the status bar shows the native tool's hint", bool(raw) and 'Draw' in raw, {'status': raw})
    # keymap panel: Increase Count gets J too; the toolbar tools' keymaps take it at once
    s = bpy.context.window_manager.retopoquick
    s.k_increase_count = s.k_increase_count + ', J'
    yield 0.3
    cls = next(c for c in N().TOOL_CLASSES if c.bl_idname == 'retopoquick.build')
    has_j = any(item[1].get('type') == 'J' for item in cls.bl_keymap)
    from_rq = 'J' in M('retopoquick.config.keymaps').get_keymaps()['increase count']
    with bpy.context.temp_override(**ov()): bpy.ops.retopoquick.keymap_reset(action='increase count')
    yield 0.3
    cls = next(c for c in N().TOOL_CLASSES if c.bl_idname == 'retopoquick.build')
    gone = not any(item[1].get('type') == 'J' for item in cls.bl_keymap)
    record('Properties > RetopoQuick > Keymap: a key added to Increase Count is in the Build tool keymap at once; Reset takes it out',
           has_j and from_rq and gone and N().active_tool_idname() == 'retopoquick.draw', {'added': has_j, 'rq keymap': from_rq, 'reset': gone})
    s.k_increase_count = 'NOT_A_KEY'
    record('Keymap: a key Blender does not know is refused (the old keys kept)', 'NOT_A_KEY' not in s.k_increase_count, {'keys': s.k_increase_count})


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
    print('NX_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
