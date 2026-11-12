"""G: Add > Mesh > RetopoQuick (native mesh creation workflow), in real Blender sessions.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_add_mesh.py -- --out tests/_out/gui_add_mesh.json

The operator is run as the Add menu runs it (in a 3D View window region). Drawing on the empty
target uses real window events (Ctrl LMB clicks through Blender's event simulation), so the Draw
tool itself makes the first vertex, edge and face. Writes JSON; exits.
"""

import json
import sys
import tempfile
import time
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_add_mesh.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}
OP = 'retopoflow_add_mesh'


def M(name): return sys.modules[name]
def RF(): return M('retopoflow.retopoflow.retopoflow').RetopoFlow


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def run_op():
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        try:
            return bpy.ops.cgcookie.retopoflow_add_mesh('INVOKE_DEFAULT')
        except RuntimeError as e:                                   # a reported ERROR (refusal): nothing was created
            results['meta'].setdefault('reports', []).append(str(e).strip()[:160])
            return {'CANCELLED'}


def reset_scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    for m in list(bpy.data.meshes):
        if not m.users: bpy.data.meshes.remove(m)


def add_mesh_object(name, *, loc=(0, 0, 0), kind='grid', coll=None):
    bm = bmesh.new()
    if kind == 'grid': bmesh.ops.create_grid(bm, x_segments=40, y_segments=40, size=4.0)
    else: bmesh.ops.create_cube(bm, size=2.0)
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me); ob.location = loc
    (coll or bpy.context.scene.collection).objects.link(ob)
    return ob


def activate(ob, also=()):
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects:
        if o is not None: o.select_set(False)
    for o in (ob, *also):
        if o: o.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.context.view_layer.update()


def top_view(dist=14.0):
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = dist


def new_target(before):
    return next((o for o in bpy.data.objects if o.retopoquick_is_target and o.name not in before), None)


def geom(ob): return (len(ob.data.vertices), len(ob.data.edges), len(ob.data.polygons))
def snapshot(ob): return (geom(ob), tuple(tuple(round(c, 6) for c in v.co) for v in ob.data.vertices), [m.type for m in ob.modifiers], tuple(ob.location))


def wait_session(timeout=120):
    t0 = time.time()
    while not (RF().instance and getattr(RF().instance, 'loading_done', False)):
        if time.time() - t0 > timeout: raise RuntimeError('RF did not load')
        yield 0.2
    yield 0.5
    rf = RF().instance
    for e in list(rf.document.body.children):                       # (unsaved-file alert, welcome window)
        if 'alertdialog' in str(e) or 'id="helpsystem"' in str(e): rf.document.body.delete_child(e)
    yield 0.2


def native_sources():
    '''The sources a native tool uses here (the same rule as the native tool context).'''
    BO = M('retopoflow.retopoflow.rf.rf_blender_objects').RetopoFlow_Blender_Objects
    ed = bpy.context.edit_object
    return sorted(o.name for o in BO.get_sources(ignore_unused_mark=True) if o is not ed)


def wait_draw():
    '''Add > Mesh > RetopoQuick ends with Draw as the active tool (phase 3b: native, no session).'''
    t0 = time.time()
    while M('retopoflow.retopoflow.native_ui').active_tool_idname() != 'retopoquick.draw' and time.time() - t0 < 10: yield 0.2
    yield 0.5


def end_session(cancel=False):
    rf = RF().instance
    if rf is None: return
    rf.done(cancel=cancel)
    t0 = time.time()
    while RF().instance and time.time() - t0 < 30: yield 0.2
    yield 0.3


def click(xy, ctrl=False):
    win, area, region = view3d()
    kw = dict(x=int(region.x + xy[0]), y=int(region.y + xy[1]))
    win.event_simulate('MOUSEMOVE', 'NOTHING', **kw); yield 0.08
    if ctrl:                                                       # (as Blender sends it: the modifier flag is set on the key event too)
        win.event_simulate('LEFT_CTRL', 'PRESS', ctrl=True, **kw); yield 0.08
        win.event_simulate('MOUSEMOVE', 'NOTHING', ctrl=True, **kw); yield 0.08
    win.event_simulate('LEFTMOUSE', 'PRESS', ctrl=ctrl, **kw); yield 0.08
    win.event_simulate('LEFTMOUSE', 'RELEASE', ctrl=ctrl, **kw); yield 0.08
    if ctrl: win.event_simulate('LEFT_CTRL', 'RELEASE', **kw); yield 0.08
    yield 0.25


# ----------------------------------------------------------------------------- phases

def phase_menu():
    funcs = getattr(bpy.types.VIEW3D_MT_mesh_add.draw, '_draw_funcs', [])
    log = []

    class L:
        def separator(self): pass
        def operator(self, idname, **kw): log.append((idname, kw.get('text'))); return type('P', (), {})()
    for f in funcs:
        if f.__name__ == '_add_mesh_menu': f(type('Menu', (), {'layout': L()})(), bpy.context)
    record('Add > Mesh (Shift A, Object and Edit Mode) has one native entry "RetopoQuick"',
           log == [('cgcookie.retopoflow_add_mesh', 'RetopoQuick')], {'entries': log})
    yield 0.1


def phase_basic():
    reset_scene(); top_view()
    coll = bpy.data.collections.new('HighPoly'); bpy.context.scene.collection.children.link(coll)
    src = add_mesh_object('HighPoly_Head', coll=coll)
    other = add_mesh_object('HighPoly_Body', loc=(0, 0, -3))
    sub = src.modifiers.new('Subdivision', 'SUBSURF')
    activate(src, also=(other,))                                   # several selected: the active one is the source
    before = snapshot(src)
    yield 0.3
    before_objs = {o.name for o in bpy.data.objects}
    r = run_op()
    yield from wait_draw()
    tgt = new_target(before_objs)
    record('target: created empty (0 / 0 / 0), named RetopoQuick_Retopo, in the source collection (Edit Mode: checked after the session below)',
           'FINISHED' in r and tgt is not None and tgt.name == 'RetopoQuick_Retopo' and geom(tgt) == (0, 0, 0)
           and coll in tgt.users_collection,
           {'result': sorted(r), 'name': tgt.name if tgt else None, 'geometry': geom(tgt) if tgt else None, 'collections': [c.name for c in tgt.users_collection] if tgt else None})
    record('identity: the target stores that it is a target and which object is its source (object properties, not names)',
           tgt.retopoquick_is_target and tgt.retopoquick_source == src and not src.retopoquick_is_target, {})
    record('source: unchanged (geometry, modifier not applied, transform), still visible',
           snapshot(src) == before and src.visible_get() and src.modifiers.get('Subdivision') is not None, {'modifiers': [m.type for m in src.modifiers]})
    names = native_sources()
    NU = M('retopoflow.retopoflow.native_ui')
    record('Draw is the active tool (native, no session); its only source is the captured object (not the other selected mesh, not the target)',
           RF().instance is None and NU.active_tool_idname() == 'retopoquick.draw' and tgt.mode == 'EDIT' and names == ['HighPoly_Head'],
           {'toolbar': NU.active_tool_idname(), 'sources': names})
    # draw on the empty target with real Ctrl LMB clicks (Draw tool): first vertex, edge, face
    win, area, region = view3d()
    P = lambda x, y: location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, 0)))
    counts = []
    for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        yield from click(P(x, y), ctrl=True)
        bm = bmesh.from_edit_mesh(tgt.data)
        counts.append((len(bm.verts), len(bm.edges), len(bm.faces)))
    zs = [abs((tgt.matrix_world @ v.co).z) for v in bmesh.from_edit_mesh(tgt.data).verts] or [1.0]
    record('empty target: Ctrl LMB with Draw makes the first vertex, then an edge, then a face, snapped to the source',
           counts[0] == (1, 0, 0) and counts[1] == (2, 1, 0) and counts[-1][2] >= 1 and max(zs) < 1e-3, {'verts / edges / faces after each click': counts, 'max |z|': round(max(zs), 6)})
    bpy.ops.object.mode_set(mode='OBJECT'); bpy.ops.object.mode_set(mode='EDIT')       # (the edit mesh is written)
    drawn = geom(tgt)
    record('the drawn mesh is the Edit Mode mesh itself; no session at any point', drawn[2] >= 1 and RF().instance is None and tgt.mode == 'EDIT', {'geometry': drawn})
    # Tab out, rename both, Tab back, continue: still recognised, same source
    bpy.ops.object.mode_set(mode='OBJECT')
    tgt.name = 'Head_LowPoly'; src.name = 'Head_Sculpt'
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    yield from wait_session()
    rf = RF().instance
    names = sorted(s.obj.name for s in rf.rfsources) if rf else None
    record('Tab out, rename target and source, Tab back, continue: the target still knows its source',
           tgt.retopoquick_is_target and tgt.retopoquick_source == src and names == ['Head_Sculpt'] and len(rf.rftarget.bme.faces) == drawn[2], {'sources': names})
    yield from end_session()
    # save / reload
    bpy.ops.object.mode_set(mode='OBJECT')
    path = str(Path(tempfile.gettempdir()) / 'rq_add_mesh_test.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False)
    bpy.ops.wm.open_mainfile(filepath=path)
    yield 0.5
    t2, s2 = bpy.data.objects.get('Head_LowPoly'), bpy.data.objects.get('Head_Sculpt')
    record('save and reload: target flag, source link and the mesh are kept',
           t2 is not None and t2.retopoquick_is_target and t2.retopoquick_source == s2 and geom(t2) == drawn, {'geometry': geom(t2) if t2 else None})
    # running it on a target is refused; delete the target: the source is untouched, nothing stale
    activate(t2)
    n = len(bpy.data.objects)
    r = run_op()
    record('on a RetopoQuick target the operator is refused (its source is not guessed)', 'CANCELLED' in r and len(bpy.data.objects) == n, {})
    bpy.data.objects.remove(t2, do_unlink=True)
    record('deleting the target leaves the source and no session', bpy.data.objects.get('Head_Sculpt') is not None and RF().instance is None, {})
    Path(path).unlink(missing_ok=True)


def phase_edit_mode_and_names():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    yield 0.5
    top_view()
    src = add_mesh_object('Statue')
    existing = add_mesh_object('RetopoQuick_Retopo', loc=(6, 0, 0))     # the default name is taken
    activate(src)
    bpy.ops.object.mode_set(mode='EDIT')                                # Shift A in Edit Mode of the source
    yield 0.3
    before_objs = {o.name for o in bpy.data.objects}
    r = run_op()
    yield from wait_draw()
    tgt = new_target(before_objs)
    names = native_sources()
    record('from Edit Mode of the source: the edited object is the source; the name is made unique (.001), nothing overwritten',
           'FINISHED' in r and tgt.name == 'RetopoQuick_Retopo.001' and tgt.retopoquick_source == src and src.mode == 'OBJECT'
           and bpy.data.objects.get('RetopoQuick_Retopo') == existing and names == ['Statue'], {'target': tgt.name, 'sources': names})


def phase_undo():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    yield 0.5
    top_view()
    src = add_mesh_object('Source')
    activate(src)
    bpy.ops.ed.undo_push(message='before')
    yield 0.2
    run_op()
    yield from wait_draw()
    made = bpy.data.objects.get('RetopoQuick_Retopo') is not None
    win, area, region = view3d()
    steps = 0
    with bpy.context.temp_override(window=win, area=area, region=region):
        while bpy.data.objects.get('RetopoQuick_Retopo') is not None and steps < 4:
            bpy.ops.ed.undo(); steps += 1
    yield 0.3
    gone = bpy.data.objects.get('RetopoQuick_Retopo') is None
    src_ok = bpy.data.objects.get('Source') is not None and bpy.context.mode == 'OBJECT'
    orphans = [m.name for m in bpy.data.meshes if m.name.startswith('RetopoQuick') and not m.users]
    with bpy.context.temp_override(window=win, area=area, region=region):
        for _ in range(steps): bpy.ops.ed.redo()
    yield 0.3
    t = bpy.data.objects.get('RetopoQuick_Retopo')
    redone = t is not None and t.retopoquick_is_target and t.retopoquick_source == bpy.data.objects.get('Source')
    record('undo removes the created target (source and Object Mode back, no orphan mesh, no session); redo brings it back with its source link',
           made and gone and src_ok and not orphans and RF().instance is None and redone, {'undo steps': steps, 'gone': gone, 'orphans': orphans, 'redo': redone})


def phase_failures():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    yield 0.5
    add_mesh_object('NotActive')
    bpy.context.view_layer.objects.active = None
    n = len(bpy.data.objects)
    r1 = run_op()
    cam = bpy.data.objects.new('Camera', bpy.data.cameras.new('Camera')); bpy.context.scene.collection.objects.link(cam)
    activate(cam)
    n2 = len(bpy.data.objects)
    r2 = run_op()
    empty = bpy.data.objects.new('NoFaces', bpy.data.meshes.new('NoFaces')); bpy.context.scene.collection.objects.link(empty)
    activate(empty)
    n3 = len(bpy.data.objects)
    r3 = run_op()
    yield 0.3
    record('failures: no active object, a non-mesh active object and a mesh without faces are refused; nothing is created, no session',
           'CANCELLED' in r1 and 'CANCELLED' in r2 and 'CANCELLED' in r3 and len(bpy.data.objects) == n3 and n2 == n + 1 and RF().instance is None
           and not [m for m in bpy.data.meshes if m.name.startswith('RetopoQuick')], {'results': [sorted(r1), sorted(r2), sorted(r3)]})


def driver():
    # (the window's first simulated click is taken by the window activation: one before the test)
    reset_scene()
    yield from click((30, 30))
    yield from phase_menu()
    yield from phase_basic()
    yield from phase_edit_mode_and_names()
    yield from phase_undo()
    yield from phase_failures()


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            opts = M('retopoflow.config.options').options
            opts['welcome'] = False
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('AM_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
