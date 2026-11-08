"""G: standalone helper operators (M18) as real Blender operators, outside and inside RetopoFlow.

    blender --factory-startup --python tests/gui/gui_helper_operators.py -- --out tests/_out/gui_helper_operators.json

Registration / unregistration / re-registration, poll (Object Mode, non-mesh, Edit Mode, while a
RetopoFlow session runs), every operator run through bpy.ops in Edit Mode (as F3 does), one undo
step (undo restores, redo reapplies), redo-panel settings change the result, refusals leave the mesh
unchanged, a non-uniformly scaled object. Writes JSON; exits Blender.
"""

import json
import math
import random
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_helper_operators.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}
OPS = ['retopoflow_helper_relax', 'retopoflow_helper_even', 'retopoflow_helper_twist_loops', 'retopoflow_helper_diamond_bevel',
       'retopoflow_helper_rotate_topology', 'retopoflow_helper_edit_as_curve', 'retopoflow_autofill']


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def ctx():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return bpy.context.temp_override(window=win, area=area, region=region)


def clear():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    for c in list(bpy.data.curves): bpy.data.curves.remove(c)


def make(name, build, scale=(1, 1, 1)):
    bm = bmesh.new()
    build(bm)
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    obj.scale = scale
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    obj.select_set(True); bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.ed.undo_push(message='setup')
    return obj


def grid(n, jitter=0.0, seed=1, holes=()):
    def build(bm):
        rnd = random.Random(seed)
        vs = {}
        def V(i, j):
            if (i, j) not in vs:
                d = (rnd.uniform(-jitter, jitter), rnd.uniform(-jitter, jitter)) if 0 < i < n and 0 < j < n else (0, 0)
                vs[(i, j)] = bm.verts.new((i + d[0], j + d[1], 0))
            return vs[(i, j)]
        for i in range(n):
            for j in range(n):
                if (i, j) in holes: continue
                bm.faces.new((V(i, j), V(i + 1, j), V(i + 1, j + 1), V(i, j + 1)))
    return build


def select(obj, pred_v=None, pred_e=None, pred_f=None):
    bm = bmesh.from_edit_mesh(obj.data)
    for x in list(bm.verts) + list(bm.edges) + list(bm.faces): x.select = False
    if pred_f:
        for f in bm.faces:
            if pred_f(f):
                f.select = True
                for e in f.edges: e.select = True
                for v in f.verts: v.select = True
    if pred_e:
        for e in bm.edges:
            if pred_e(e):
                e.select = True
                for v in e.verts: v.select = True
    if pred_v:
        for v in bm.verts:
            if pred_v(v): v.select = True
    bmesh.update_edit_mesh(obj.data)
    bpy.ops.ed.undo_push(message='select')


def state(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(tuple(round(c, 5) for c in v.co) for v in bm.verts))


def run(op, **props):
    '''As F3 does: execute, then the undo step Blender pushes for an operator with the UNDO flag
    (operators called from a script do not push one themselves).'''
    with ctx():
        r = getattr(bpy.ops.cgcookie, op)('EXEC_DEFAULT', **props)
    if r == {'FINISHED'}:
        assert 'UNDO' in getattr(bpy.types, 'CGCOOKIE_OT_' + op).bl_options, op
        bpy.ops.ed.undo_push(message=op)
    return r


def undo_redo(obj, before, after):
    with ctx():
        bpy.ops.ed.undo()
    u = state(obj) == before
    with ctx():
        bpy.ops.ed.redo()
    r = state(obj) == after
    return u, r


def edge_cv(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    M = obj.matrix_world
    ls = [(M @ e.verts[0].co - M @ e.verts[1].co).length for e in bm.edges]
    m = sum(ls) / len(ls)
    return (sum((l - m) ** 2 for l in ls) / len(ls)) ** 0.5 / m


def valid(obj):
    O = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    return O.validate(bmesh.from_edit_mesh(obj.data)) == []


def standard_cycle(name, obj, op, check, **props):
    '''run -> check -> undo restores -> redo reapplies'''
    before = state(obj)
    r = run(op, **props)
    after = state(obj)
    ok, detail = check(obj)
    u, rd = undo_redo(obj, before, after)
    record(f'{name}: FINISHED, result correct, valid, one undo step (undo restores, redo reapplies)',
           r == {'FINISHED'} and ok and valid(obj) and u and rd and before != after,
           dict(detail, result=list(r), undo=u, redo=rd))


# ----------------------------------------------------------------------------- scenarios

def test_registration():
    have = lambda: [hasattr(bpy.types, 'CGCOOKIE_OT_' + o) for o in OPS]
    first = have()
    import retopoflow
    retopoflow.unregister()
    gone = have()
    retopoflow.register()
    again = have()
    record('registration: all operators registered, removed on unregister, re-registered without duplicates',
           all(first) and not any(gone) and all(again), {'registered': first, 'after unregister': gone})


def test_poll():
    clear()
    obj = make('pl', grid(2))
    with ctx():
        edit = [getattr(bpy.ops.cgcookie, o).poll() for o in OPS]
    bpy.ops.object.mode_set(mode='OBJECT')
    with ctx():
        objmode = [getattr(bpy.ops.cgcookie, o).poll() for o in OPS]
    cu = bpy.data.curves.new('c', 'CURVE'); co = bpy.data.objects.new('c', cu); bpy.context.scene.collection.objects.link(co)
    for o in bpy.context.view_layer.objects: o.select_set(False)
    co.select_set(True); bpy.context.view_layer.objects.active = co
    with ctx():
        curve = [getattr(bpy.ops.cgcookie, o).poll() for o in OPS[:-1]]
    record('poll: Edit Mode mesh yes; Object Mode no; a curve no', all(edit) and not any(objmode) and not any(curve),
           {'edit': edit, 'object mode': objmode, 'curve': curve})


def test_even():
    clear()
    def chain(bm):
        vs = [bm.verts.new((x, 0, 0)) for x in (0, 0.3, 1.9, 2.2, 4.0)]
        for a, b in zip(vs, vs[1:]): bm.edges.new((a, b))
    obj = make('ev', chain, scale=(1, 2, 0.5))
    select(obj, pred_e=lambda e: True)
    def check(o):
        M = o.matrix_world
        xs = sorted(round((M @ v.co).x, 4) for v in bmesh.from_edit_mesh(o.data).verts)
        return xs == [0, 1, 2, 3, 4], {'world x': xs}
    standard_cycle('Even (open chain, object scaled 1 / 2 / 0.5)', obj, 'retopoflow_helper_even', check, snap='NONE')
    # branch (T): each branch evened on its own, the junction kept
    clear()
    def tee(bm):
        a = [bm.verts.new((x, 0, 0)) for x in (0, 0.2, 2.0, 2.6, 4.0)]
        for p, q in zip(a, a[1:]): bm.edges.new((p, q))
        b = [a[2]] + [bm.verts.new((2.0, y, 0)) for y in (0.3, 2.0)]
        for p, q in zip(b, b[1:]): bm.edges.new((p, q))
    obj = make('tee', tee)
    select(obj, pred_e=lambda e: True)
    r = run('retopoflow_helper_even', snap='NONE', preserve_sharp=False)
    bm = bmesh.from_edit_mesh(obj.data)
    junction = [v for v in bm.verts if len(v.link_edges) == 3]
    xs = sorted(round(v.co.x, 4) for v in bm.verts if abs(v.co.y) < 1e-6)
    ys = sorted(round(v.co.y, 4) for v in bm.verts if abs(v.co.x - 2) < 1e-6)
    record('Even: a branch splits into paths, the junction stays, each path evened',
           r == {'FINISHED'} and junction and tuple(junction[0].co) == (2.0, 0.0, 0.0) and xs == [0, 1, 2, 3, 4] and ys == [0, 1, 2],
           {'x on the bar': xs, 'y on the stem': ys})
    # nothing selected: refused, mesh unchanged
    select(obj)
    before = state(obj)
    r = run('retopoflow_helper_even')
    record('Even: no selection is refused with a message, mesh unchanged', r == {'CANCELLED'} and state(obj) == before, {'result': list(r)})
    # faces
    clear()
    obj = make('evf', grid(6, jitter=0.3))
    select(obj, pred_f=lambda f: True)
    c0 = edge_cv(obj)
    def check_f(o):
        return edge_cv(o) < c0 * 0.6, {'edge cv': [round(c0, 3), round(edge_cv(o), 3)]}
    standard_cycle('Even (face region: edge lengths equalized, border kept)', obj, 'retopoflow_helper_even', check_f, snap='ORIGINAL')


def test_relax():
    clear()
    obj = make('rx', grid(8, jitter=0.35))
    res = {}
    for it in (1, 10):
        select(obj, pred_v=lambda v: True)
        before = state(obj)
        run('retopoflow_helper_relax', iterations=it, boundary='FIXED')
        res[it] = edge_cv(obj)
        with ctx(): bpy.ops.ed.undo()
    c0 = edge_cv(obj)
    record('Relax: redo-panel Iterations changes the result (10 relaxes more than 1)', res[10] < res[1] < c0,
           {'edge cv': [round(c0, 3), round(res[1], 3), round(res[10], 3)]})
    bnd = {i for i, v in enumerate(bmesh.from_edit_mesh(obj.data).verts) if v.is_boundary}
    b0 = [v.co.copy() for v in bmesh.from_edit_mesh(obj.data).verts]
    def check(o):
        bm = bmesh.from_edit_mesh(o.data)
        bm.verts.ensure_lookup_table()
        fixed = all((bm.verts[i].co - b0[i]).length == 0 for i in bnd)
        return fixed and edge_cv(o) < c0, {'boundary fixed': fixed}
    select(obj, pred_v=lambda v: True)
    standard_cycle('Relax (boundary fixed)', obj, 'retopoflow_helper_relax', check, iterations=10, boundary='FIXED')


def test_twist():
    clear()
    def tube(bm):
        k, n = 8, 4
        rings = [[bm.verts.new((math.cos(2 * math.pi * j / k), math.sin(2 * math.pi * j / k), i)) for j in range(k)] for i in range(n)]
        for i in range(n - 1):
            for j in range(k):
                bm.faces.new((rings[i][j], rings[i][(j + 1) % k], rings[i + 1][(j + 1) % k], rings[i + 1][j]))
    obj = make('tw', tube)
    select(obj, pred_e=lambda e: abs(e.verts[0].co.z - e.verts[1].co.z) < 1e-6)
    p0 = [v.co.copy() for v in bmesh.from_edit_mesh(obj.data).verts]
    def check(o):
        bm = bmesh.from_edit_mesh(o.data)
        moved = {round(p.z) for v, p in zip(bm.verts, p0) if (v.co - p).length > 1e-6}
        return len(moved) == 3, {'rings moved (z)': sorted(moved)}
    standard_cycle('Twist Loops (4 rings: one end stays, the others turn progressively)', obj, 'retopoflow_helper_twist_loops', check,
                   angle=math.radians(90))
    select(obj, pred_e=lambda e: e.verts[0].co.z == 0 and e.verts[1].co.z == 1)
    before = state(obj)
    r = run('retopoflow_helper_twist_loops')
    record('Twist Loops: a selection without loops is refused, mesh unchanged', r == {'CANCELLED'} and state(obj) == before)


def test_diamond():
    clear()
    obj = make('dm', grid(6))
    select(obj, pred_e=lambda e: all(abs(v.co.y - 3) < 1e-6 and 2 <= v.co.x <= 5 for v in e.verts))
    def check(o):
        bm = bmesh.from_edit_mesh(o.data)
        quads = all(len(f.verts) == 4 for f in bm.faces)
        sel = [e for e in bm.edges if e.select]
        return quads and len(sel) > 0, {'faces': len(bm.faces), 'selected new edges': len(sel)}
    standard_cycle('Diamond Bevel (inner chain: all quads, diamond ends)', obj, 'retopoflow_helper_diamond_bevel', check)
    select(obj, pred_e=lambda e: all(abs(v.co.y - 3) < 1e-6 and 2 <= v.co.x <= 4 for v in e.verts)
           or all(abs(v.co.x - 3) < 1e-6 and 3 <= v.co.y <= 4 for v in e.verts))
    before = state(obj)
    r = run('retopoflow_helper_diamond_bevel')
    record('Diamond Bevel: unsupported (branched) selection refused, mesh unchanged', r == {'CANCELLED'} and state(obj) == before)


def test_rotate_topology():
    clear()
    obj = make('rt', grid(5))
    select(obj, pred_f=lambda f: all(1 <= v.co.x <= 4 and 1 <= v.co.y <= 4 for v in f.verts))
    def check(o):
        bm = bmesh.from_edit_mesh(o.data)
        sel = [f for f in bm.faces if f.select]
        return len(sel) == 9 and len(bm.faces) == 25 and all(abs(v.co.z) < 1e-6 for v in bm.verts), {'selected faces': len(sel)}
    standard_cycle('Rotate Topology (3 x 3 region re-routed, boundary and surface kept)', obj, 'retopoflow_helper_rotate_topology', check)


def test_autofill():
    clear()
    obj = make('af', grid(6, holes={(2, 2), (3, 2), (2, 3), (3, 3)}))
    select(obj, pred_e=lambda e: e.is_boundary and all(1.9 <= v.co.x <= 4.1 and 1.9 <= v.co.y <= 4.1 for v in e.verts))
    def check(o):
        bm = bmesh.from_edit_mesh(o.data)
        return (len(bm.faces) == 36 and not any(f.select for f in bm.faces) and sum(e.select for e in bm.edges) > 0,
                {'faces': len(bm.faces), 'selected edges': sum(e.select for e in bm.edges)})
    standard_cycle('AutoFill (Patch Solver; outer edges selected, faces not)', obj, 'retopoflow_autofill', check)


def test_edit_as_curve():
    clear()
    def chain(bm):
        vs = [bm.verts.new((x, 0, 0)) for x in (0, 0.5, 2.0, 3.0, 4.0)]
        for a, b in zip(vs, vs[1:]): bm.edges.new((a, b))
    obj = make('ec', chain)
    select(obj, pred_e=lambda e: True)
    r = run('retopoflow_helper_edit_as_curve')
    cobj = bpy.context.active_object
    made = r == {'FINISHED'} and cobj.type == 'CURVE' and cobj.mode == 'EDIT' and len(cobj.data.splines) == 1
    # an unedited round trip moves nothing (the curve is exactly the shared handle set)
    run('retopoflow_helper_apply_curve', snap='NONE')
    bm0 = bmesh.from_edit_mesh(obj.data)
    untouched = [round(v.co.x, 5) for v in bm0.verts] == [0, 0.5, 2.0, 3.0, 4.0] and all(abs(v.co.y) < 1e-6 for v in bm0.verts)
    select(obj, pred_e=lambda e: True)
    run('retopoflow_helper_edit_as_curve')
    cobj = bpy.context.active_object
    cobj.location.y += 1.0                                  # the edit: the whole curve moved by 1
    r2 = run('retopoflow_helper_apply_curve', snap='NONE')
    bm = bmesh.from_edit_mesh(obj.data)
    ys = [round(v.co.y, 4) for v in bm.verts]
    xs = [round(v.co.x, 4) for v in bm.verts]
    record('Edit as Curve -> edit -> Apply Curve: the path follows the curve, spacing kept, curve removed',
           made and untouched and r2 == {'FINISHED'} and all(y == 1.0 for y in ys) and xs == [0, 0.5, 2.0, 3.0, 4.0]
           and bpy.context.active_object is obj and obj.mode == 'EDIT' and not [o for o in bpy.data.objects if o.type == 'CURVE'],
           {'y': ys, 'x': xs})


def test_inside_rf():
    clear()
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=10, y_segments=10, size=10)
    me = bpy.data.meshes.new('src'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('src', me); src.location.z = -0.01
    bpy.context.scene.collection.objects.link(src)
    obj = make('in', grid(4))
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    with ctx():
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    t0 = time.time()
    while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
        if time.time() - t0 > 60: raise RuntimeError('RF did not load')
        yield 0.2
    rf = RF.instance
    with ctx():
        inside = [getattr(bpy.ops.cgcookie, o).poll() for o in OPS[:-2]]
    v0 = len(rf.rftarget.bme.verts)
    rf.done(cancel=False)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2
    yield 0.3
    if bpy.context.object.mode != 'EDIT': bpy.ops.object.mode_set(mode='EDIT')
    with ctx():
        after = [getattr(bpy.ops.cgcookie, o).poll() for o in OPS[:-2]]
    record('inside a RetopoFlow session the standalone mesh operators are not offered (RF owns the mesh copy); available again after',
           not any(inside) and all(after) and v0 == 25, {'inside': inside, 'after': after})


GEN = None


def driver():
    for fn in (test_registration, test_poll, test_even, test_relax, test_twist, test_diamond, test_rotate_topology,
               test_autofill, test_edit_as_curve, test_inside_rf):
        try:
            r = fn()
            if hasattr(r, '__next__'): yield from r
        except Exception:
            results['errors'].append(f'{fn.__name__}: ' + traceback.format_exc())
        yield 0.1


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
    print('HO_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
