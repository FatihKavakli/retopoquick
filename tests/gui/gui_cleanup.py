"""G: mesh cleanup operators and the Topology Health panel (M20) as real Blender operators.

    blender --factory-startup --python tests/gui/gui_cleanup.py -- --out tests/_out/gui_cleanup.json

Registration, analysis does not change the mesh, select category, every repair run through bpy.ops
in Edit Mode (one undo step: undo restores, redo reapplies), scope = selected, a non-uniformly
scaled object, a refused repair leaves the mesh unchanged, the preview dialog (invoke) changes
nothing, the panel draws the cached analysis with select / fix buttons. Writes JSON; exits Blender.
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

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_cleanup.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}
OPS = ['retopoflow_helper_cleanup_analyze', 'retopoflow_helper_cleanup_select', 'retopoflow_helper_cleanup_repair']
GEN = None


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def ctx():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return bpy.context.temp_override(window=win, area=area, region=region)


def H(): return sys.modules['retopoflow.retopoflow.helper_operators']
def C(): return sys.modules['retopoflow.retopoflow.rfmesh.cleanup']


def clear():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)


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


def quad(bm, x, y, d=0.0, z=0.0):
    vs = [bm.verts.new((x + d, y, z)), bm.verts.new((x + 1 + d, y, z)), bm.verts.new((x + 1 + d, y + 1, z)),
          bm.verts.new((x + d, y + 1, z))]
    return bm.faces.new(vs)


def scene(bm):
    # 3x3 grid with the centre missing: one hole
    vs = {}
    def V(i, j):
        if (i, j) not in vs: vs[(i, j)] = bm.verts.new((i, j, 0))
        return vs[(i, j)]
    for i in range(3):
        for j in range(3):
            if (i, j) != (1, 1): bm.faces.new((V(i, j), V(i + 1, j), V(i + 1, j + 1), V(i, j + 1)))
    # a quad and its near duplicate (4 duplicate groups)
    quad(bm, 10, 0); quad(bm, 10, 0, d=1e-5)
    # loose vertex, loose edge
    bm.verts.new((20, 0, 0))
    bm.edges.new((bm.verts.new((22, 0, 0)), bm.verts.new((23, 0, 0))))
    # two faces with inconsistent winding
    a, b, c, d = (bm.verts.new(p) for p in ((0, 30, 0), (1, 30, 0), (1, 31, 0), (0, 31, 0)))
    e, f = bm.verts.new((2, 30, 0)), bm.verts.new((2, 31, 0))
    bm.faces.new((a, b, c, d)); bm.faces.new((c, f, e, b))


def state(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(tuple(round(c, 6) for c in v.co) for v in bm.verts),
            tuple(tuple(v.index for v in f.verts) for f in bm.faces))


def counts(obj, *cats, scope='ALL'):
    bm = bmesh.from_edit_mesh(obj.data)
    R = C().analyze(bm, to_world=lambda co: obj.matrix_world @ co, scope=scope, categories=list(cats))
    return {c: R.count(c) for c in cats}


def valid(obj):
    return C().mesh_ops.validate(bmesh.from_edit_mesh(obj.data)) == []


def run(op, mode='EXEC_DEFAULT', **props):
    with ctx():
        r = getattr(bpy.ops.cgcookie, op)(mode, **props)
    if r == {'FINISHED'} and 'UNDO' in getattr(bpy.types, 'CGCOOKIE_OT_' + op).bl_options:
        bpy.ops.ed.undo_push(message=op)
    return r


def undo_redo(obj, before, after):
    with ctx(): bpy.ops.ed.undo()
    u = state(obj) == before
    with ctx(): bpy.ops.ed.redo()
    return u, state(obj) == after


def repair_cycle(name, obj, check, **props):
    before = state(obj)
    r = run('retopoflow_helper_cleanup_repair', **props)
    after = state(obj)
    ok, detail = check(obj)
    u, rd = undo_redo(obj, before, after)
    record(f'{name}: FINISHED, repaired, valid, one undo step (undo restores, redo reapplies)',
           r == {'FINISHED'} and ok and valid(obj) and u and rd and before != after,
           dict(detail, result=list(r), undo=u, redo=rd))


# ----------------------------------------------------------------------------- scenarios

def test_registration():
    have = [hasattr(bpy.types, 'CGCOOKIE_OT_' + o) for o in OPS] + [hasattr(bpy.types, 'VIEW3D_PT_retopoquick_repair')]
    record('cleanup operators and the Repair and Topology Health section (Properties > Tool > RetopoQuick) are registered', all(have), {'have': have})
    clear()
    bpy.ops.mesh.primitive_cube_add()
    with ctx():
        p_obj = bpy.ops.cgcookie.retopoflow_helper_cleanup_analyze.poll()
    bpy.ops.object.mode_set(mode='EDIT')
    with ctx():
        p_edit = bpy.ops.cgcookie.retopoflow_helper_cleanup_analyze.poll()
    record('poll: unavailable in Object Mode, available in Edit Mode', not p_obj and p_edit, {'object': p_obj, 'edit': p_edit})


def test_analyze_select():
    clear()
    obj = make('Scene', scene)
    before = state(obj)
    r = run('retopoflow_helper_cleanup_analyze')
    rows = H().HEALTH.get(obj.name, {}).get('rows', {})
    exp = {'DUPLICATE_VERTS': 4, 'LOOSE_VERTS': 1, 'LOOSE_EDGES': 1, 'HOLES': 1, 'FLIPPED_FACES': 1}
    got = {k: rows.get(k, (0,))[0] for k in exp}
    record('analyze: finds the issues, caches them for the panel, changes nothing (no undo step)',
           r == {'FINISHED'} and got == exp and state(obj) == before and
           'UNDO' not in bpy.types.CGCOOKIE_OT_retopoflow_helper_cleanup_analyze.bl_options,
           {'got': got, 'expected': exp})
    r = run('retopoflow_helper_cleanup_select', category='DUPLICATE_VERTS')
    bm = bmesh.from_edit_mesh(obj.data)
    sel = sorted(round(v.co.x) for v in bm.verts if v.select)
    record('select category: exactly the duplicate vertices are selected (and framed)',
           r == {'FINISHED'} and len(sel) == 8 and set(sel) == {10, 11}, {'selected x': sel})
    r = run('retopoflow_helper_cleanup_select', category='HOLES')
    bm = bmesh.from_edit_mesh(obj.data)
    sel = sorted((round(v.co.x), round(v.co.y)) for v in bm.verts if v.select)
    record('select category: the hole border is selected', sel == [(1, 1), (1, 2), (2, 1), (2, 2)], {'selected': sel})


def test_panel():
    clear()
    obj = make('Scene', scene)
    run('retopoflow_helper_cleanup_analyze')

    class Btn:
        def __init__(self, log, kind, kw): self.__dict__['_log'] = log; log.append((kind, kw, self))
        def __setattr__(self, k, v): self.__dict__[k] = v
        def __getattr__(self, k):
            if k in ('row', 'column', 'box'): return lambda *a, **kw: Btn(self._log, 'layout', kw)
            if k in ('label', 'operator', 'prop', 'separator'): return lambda *a, **kw: Btn(self._log, k, dict(kw, args=a))
            raise AttributeError(k)
    log = []
    fake = type('P', (), {})()
    fake.layout = Btn(log, 'layout', {})
    with ctx():
        H().VIEW3D_PT_retopoflow_health.draw(fake, bpy.context)
    selects = {b.__dict__.get('category') for k, kw, b in log if k == 'operator' and kw['args'][0].endswith('cleanup_select')}
    fixes = {b.__dict__.get('operation') for k, kw, b in log if k == 'operator' and kw['args'][0].endswith('cleanup_repair')}
    record('panel: one select button per category found, fix buttons for the repairable ones',
           {'DUPLICATE_VERTS', 'LOOSE_VERTS', 'HOLES', 'FLIPPED_FACES'} <= selects and
           {'MERGE', 'LOOSE', 'HOLES', 'NORMALS'} <= fixes, {'select': sorted(map(str, selects)), 'fix': sorted(map(str, fixes))})
    bm = bmesh.from_edit_mesh(obj.data)
    bm.verts.new((50, 50, 50)); bmesh.update_edit_mesh(obj.data)
    log.clear()
    fake.layout = Btn(log, 'layout', {})
    with ctx():
        H().VIEW3D_PT_retopoflow_health.draw(fake, bpy.context)
    texts = [kw.get('text', '') for k, kw, b in log if k == 'label']
    record('panel: says the cached analysis is out of date after the mesh changes', any('Out of date' in t for t in texts), {'labels': texts})


def test_repairs():
    clear()
    obj = make('Scene', scene)

    def merged(o):
        c = counts(o, 'DUPLICATE_VERTS'); return c['DUPLICATE_VERTS'] == 0, c
    repair_cycle('merge by distance', obj, merged, operation='MERGE')

    def filled(o):
        c = counts(o, 'HOLES'); return c['HOLES'] == 0, c
    repair_cycle('fill holes (Patch Solver)', obj, filled, operation='HOLES')

    def loose(o):
        c = counts(o, 'LOOSE_VERTS', 'LOOSE_EDGES'); return c == {'LOOSE_VERTS': 0, 'LOOSE_EDGES': 1}, c
    repair_cycle('delete loose (vertices; loose edge kept by default)', obj, loose, operation='LOOSE')

    def normals(o):
        c = counts(o, 'FLIPPED_FACES'); return c['FLIPPED_FACES'] == 0, c
    repair_cycle('recalculate normals', obj, normals, operation='NORMALS')

    rows = H().HEALTH[obj.name]['rows']
    record('after repairs the cached analysis is refreshed (only the kept loose edge is left of these)',
           'DUPLICATE_VERTS' not in rows and 'HOLES' not in rows and 'FLIPPED_FACES' not in rows and 'LOOSE_VERTS' not in rows
           and rows.get('LOOSE_EDGES', (0,))[0] == 1, {'rows': {k: v[0] for k, v in rows.items()}})


def test_scope_scale_refusal():
    clear()

    def two(bm):
        quad(bm, 0, 0); quad(bm, 0, 0, d=1e-5)
        quad(bm, 5, 0); quad(bm, 5, 0, d=1e-5)
    obj = make('Two', two)
    bm = bmesh.from_edit_mesh(obj.data)
    for v in bm.verts: v.select = v.co.x < 3
    bm.select_flush(True); bmesh.update_edit_mesh(obj.data); bpy.ops.ed.undo_push(message='select')
    r = run('retopoflow_helper_cleanup_repair', operation='MERGE', scope='SELECTED')
    c = counts(obj, 'DUPLICATE_VERTS')
    record('scope selected: only the selected duplicates are merged', r == {'FINISHED'} and c['DUPLICATE_VERTS'] == 4,
           {'left': c, 'verts': len(bmesh.from_edit_mesh(obj.data).verts)})

    # merge distance is in world units: x 0.00005 local is a duplicate, z 0.00005 * 10 is not
    def scaled(bm):
        a = bm.verts.new((0, 0, 0)); b = bm.verts.new((0.00005, 0, 0))
        c = bm.verts.new((3, 0, 0)); d = bm.verts.new((3, 0, 0.00005))
        bm.edges.new((a, bm.verts.new((1, 0, 0)))); bm.edges.new((b, bm.verts.new((1, 1, 0))))
        bm.edges.new((c, bm.verts.new((4, 0, 0)))); bm.edges.new((d, bm.verts.new((4, 1, 0))))
    clear()
    obj = make('Scaled', scaled, scale=(1, 1, 10))
    r = run('retopoflow_helper_cleanup_repair', operation='MERGE')
    n = len(bmesh.from_edit_mesh(obj.data).verts)
    record('non-uniform scale: merge distance measured in world space', r == {'FINISHED'} and n == 7, {'verts': n})

    clear()
    obj = make('Lonely', lambda bm: quad(bm, 0, 0, z=0.5))
    before = state(obj)
    r = run('retopoflow_helper_cleanup_repair', operation='SNAP', max_deviation=0.01)
    record('refusal: snap without source objects is cancelled, mesh unchanged', r == {'CANCELLED'} and state(obj) == before,
           {'result': list(r)})


def test_invoke_preview():
    clear()
    obj = make('Scene', scene)
    before = state(obj)
    r = run('retopoflow_helper_cleanup_repair', mode='INVOKE_DEFAULT', operation='MERGE')
    yield 0.5
    record('preview dialog (invoke): opens without changing the mesh', 'FINISHED' not in r and state(obj) == before,
           {'result': list(r)})


def driver():
    for fn in (test_registration, test_analyze_select, test_panel, test_repairs, test_scope_scale_refusal, test_invoke_preview):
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
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('CL_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
