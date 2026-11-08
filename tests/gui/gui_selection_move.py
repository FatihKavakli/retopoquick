"""G: moving the selection (M16A) in a live RetopoFlow session.

    blender --factory-startup --python tests/gui/gui_selection_move.py -- --out tests/_out/gui_selection_move.json

A selected vertex, edge or face region is moved with RF's move state (G / drag), in every tool's
selection model (the selection is the vertex set the move works on). Checked: exactly the selected
elements' vertices move, by the same screen delta; topology is unchanged (no duplicated geometry);
a concave quad produced by the move is kept as a quad. Writes JSON; exits Blender.
"""

import inspect
import json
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
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_selection_move.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def build():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=30, y_segments=30, size=10)
    me = bpy.data.meshes.new('sm_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('sm_source', me); bpy.context.scene.collection.objects.link(src)
    bm = bmesh.new()
    n = 6
    vs = [[bm.verts.new((i - n / 2, j - n / 2, 0.02)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    me = bpy.data.meshes.new('sm_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('sm_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0))
    r3d.view_location = (0, 0, 0); r3d.view_distance = 12


def body(rf):
    opts = sys.modules['retopoflow.config.options'].options
    maths = sys.modules['retopoflow.addon_common.common.maths']
    saved = opts['automerge']
    opts['automerge'] = False
    k = rf.unit_scaling_factor
    W = lambda v: Vector(rf.rftarget.xform.l2w_point(v.co)) / k
    def near(p):
        return min(rf.rftarget.bme.verts, key=lambda v: (W(v) - Vector(p)).length)
    def topo():
        bm = rf.rftarget.bme
        return (len(bm.verts), len(bm.edges), len(bm.faces))
    def move(select_fn, delta_px, name):
        rf.deselect_all()
        sel_idx = select_fn()
        bm = rf.rftarget.bme
        before = {v.index: W(v) for v in bm.verts}
        t0 = topo()
        rf.undo_push('move test')
        rf.prep_move()
        start = rf.actions.mouse = maths.Point2D(location_3d_to_region_2d(rf.actions.region, rf.actions.r3d, Vector((0, 0, 0))))
        rf.move_settings.mousedown = start
        inspect.unwrap(type(rf).move_enter)(rf)
        rf.actions.mouse = maths.Point2D((start.x + delta_px[0], start.y + delta_px[1]))
        inspect.unwrap(type(rf).modal_move)(rf)
        inspect.unwrap(type(rf).move_exit)(rf)
        rf.dirty()
        bm = rf.rftarget.bme
        bm.verts.ensure_lookup_table()
        moved = {v.index for v in bm.verts if (W(v) - before[v.index]).length > 1e-6}
        ds = [W(bm.verts[i]) - before[i] for i in moved]
        same = all((d - ds[0]).length < 1e-4 for d in ds) if ds else False
        ok = moved == set(sel_idx) and same and topo() == t0
        record(f'move selected {name}: exactly its vertices move together, topology unchanged', ok,
               {'selected verts': len(sel_idx), 'moved': len(moved), 'topology': [t0, topo()]})
        return moved
    sel_v = lambda: (rf.select(rf.rftarget._wrap_bmvert(near((0, 0, 0))), only=True), [near((0, 0, 0)).index])[1]
    def sel_e():
        a, b = near((0, 0, 0)), near((1, 0, 0))
        e = next(e for e in a.link_edges if e.other_vert(a) == b)
        rf.select(rf.rftarget._wrap_bmedge(e), only=True)
        return [a.index, b.index]
    def sel_f():
        fs = [f for f in rf.rftarget.bme.faces if all(-1.01 <= W(v).x <= 1.01 and -1.01 <= W(v).y <= 1.01 for v in f.verts)]
        rf.select([rf.rftarget._wrap_bmface(f) for f in fs], only=True)
        return sorted({v.index for f in fs for v in f.verts})
    for name, fn in (('vertex', sel_v), ('edge', sel_e), ('face region (2 x 2)', sel_f)):
        move(fn, (25, 15), name)
        rf.undo_pop()
    # concave quad: the corner (2, 2) of the cell (1..2, 1..2) pushed inward stays a quad
    px = (location_3d_to_region_2d(rf.actions.region, rf.actions.r3d, Vector((1, 1, 0)) * k) -
          location_3d_to_region_2d(rf.actions.region, rf.actions.r3d, Vector((0, 0, 0)) * k))
    def sel_corner():
        v = near((2, 2, 0))
        rf.select(rf.rftarget._wrap_bmvert(v), only=True)
        return [v.index]
    move(sel_corner, (-0.7 * px.x, -0.7 * px.y), 'corner into a concave quad')
    S = sys.modules['retopoflow.retopoflow.rfmesh.relax_solver']
    v = near((1.3, 1.3, 0))
    cell = [f for f in v.link_faces if all(0.99 <= W(w).x <= 2.01 or abs(W(w).x - 1.3) < 0.01 for w in f.verts)
            and all(0.99 <= W(w).y <= 2.01 or abs(W(w).y - 1.3) < 0.01 for w in f.verts)]
    ps = [W(w) for w in cell[0].verts] if cell else []
    state = S.face_state(ps, Vector((0, 0, 1))) if ps else None
    reflex = (len(ps) - S.good_corners(ps, Vector((0, 0, 1)))) if ps else None
    record('concave quad kept as a quad (one reflex corner; not triangulated, not snapped back)',
           len(ps) == 4 and state == 'OK' and reflex == 1 and len(rf.rftarget.bme.faces) == 36,
           {'faces': len(rf.rftarget.bme.faces), 'state': state, 'reflex corners': reflex})
    opts['automerge'] = saved


GEN = None


def driver():
    build()
    yield 0.3
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    t0 = time.time()
    while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
        if time.time() - t0 > 120: raise RuntimeError('RF did not load')
        yield 0.2
    rf = RF.instance
    yield 0.5
    try:
        body(rf)
    except Exception:
        results['errors'].append(traceback.format_exc())
    rf.done(cancel=True)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2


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
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('SM_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
