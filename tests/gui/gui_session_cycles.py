"""G: GUI acceptance test for Edit Mode session management (runs INSIDE a windowed Blender).

Launched by tests/gui/run_gui_acceptance.py:
    blender --factory-startup --python tests/gui/gui_session_cycles.py -- --out <json>

The real RetopoFlow modal operator runs in a real 3D View. Each cycle:
  1. enter RetopoFlow (INVOKE_DEFAULT in the 3D View)
  2. change many Blender settings during the session (as a user/tool would)
  3. switch through every RetopoFlow tool, plus a quick switch and restore
  4. cancel an operation (undo_push, edit, undo_cancel)
  5. exit by commit / cancel / emergency bail, or fail during loading (injected exception)
then compares the full Blender state with the snapshot taken before the first cycle.
The oracle reads Blender properties directly and never uses the add-on's own getters.
"""

import json
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import bpy  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_results.json'
CYCLES = ['commit', 'cancel', 'bail', 'commit', 'load_error', 'cancel', 'blender_undo', 'source_filter', 'cad_snap',
          'selection']
STEP_TIMEOUT = 60.0

results = {'meta': {'blender': bpy.app.version_string, 'started': time.strftime('%Y-%m-%dT%H:%M:%S')},
           'cycles': [], 'errors': []}
handler_counts = {'add': 0, 'remove': 0}


# ------------------------------------------------------------------------------------ oracle

def full_state():
    from tests.blender.test_session_state import user_state
    target = bpy.data.objects['gui_target']
    st = user_state(target)
    st['mode'] = bpy.context.mode
    st['objects'] = sorted(o.name for o in bpy.data.objects)
    st['meshes'] = sorted(m.name for m in bpy.data.meshes)
    # RetopoFlow_log.txt is RF's error report, written on purpose when an exception occurs
    # (tracked separately below); any other text block left behind is a leak
    st['texts'] = sorted(t.name for t in bpy.data.texts if t.name != 'RetopoFlow_log.txt')
    st['matrices'] = {o.name: [round(x, 5) for row in o.matrix_world for x in row] for o in bpy.data.objects}
    st['hidden'] = {o.name: (o.hide_viewport, o.hide_render) for o in bpy.data.objects}
    st['target_modifiers'] = [(m.name, m.type) for m in target.modifiers]
    from tests.blender import bl_mesh
    st['source_geometry'] = {n: bl_mesh.fingerprint(bpy.data.objects[n])['geometry']
                             for n in ('gui_source', 'gui_source_child')}
    st['target_id_props'] = sorted(target.keys())
    st['prefs'] = (bpy.context.preferences.system.viewport_aa,
                   bpy.context.preferences.edit.use_enter_edit_mode)
    ws = bpy.context.window.workspace
    tool = ws.tools.from_space_view3d_mode('EDIT_MESH', create=False)
    st['edit_tool'] = tool.idname if tool else None
    st['workspace'] = ws.name
    area = next(a for a in bpy.context.window.screen.areas if a.type == 'VIEW_3D')
    st['regions'] = {r.type: (r.width > 1 and r.height > 1) for r in area.regions if r.type in {'HEADER', 'TOOLS', 'UI'}}
    st['view'] = [round(x, 4) for x in area.spaces[0].region_3d.view_location] + [round(area.spaces[0].region_3d.view_distance, 4)]
    return st


def diff(a, b, prefix=''):
    out = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        if isinstance(x, dict) and isinstance(y, dict):
            out += diff(x, y, f'{prefix}{k}.')
        elif x != y:
            out.append(f'{prefix}{k}: {x!r} -> {y!r}')
    return out


# ------------------------------------------------------------------------------------ setup

def setup_scene():
    from tests.fixtures.generate import build_fixture
    from tests.blender.test_session_state import set_user_settings
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()
    src = build_fixture('sphere', obj_name='gui_source')
    src.scale = (2.0, 2.0, 1.5)
    child = build_fixture('cylinder', obj_name='gui_source_child')
    child.parent = src
    child.location = (0.0, 0.0, 1.0)
    tgt = build_fixture('quad_plane', obj_name='gui_target')
    tgt.location = (0.0, 0.0, 1.6)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects:
        if o is not None:
            o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.context.view_layer.update()
    bpy.ops.object.mode_set(mode='EDIT')
    set_user_settings(tgt)
    tgt.hide_render = True          # user setting that RF3 used to clear on exit
    # a non-default Edit Mode tool, set the way a user would
    win, area, region = view3d_context()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.tool_set_by_id(name='builtin.knife')


def view3d_context():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return win, area, region


def count_draw_handlers():
    """Count SpaceView3D draw handler adds/removes made while RF runs (leak check)."""
    space = bpy.types.SpaceView3D
    orig_add, orig_remove = space.draw_handler_add, space.draw_handler_remove
    def add(*a, **k):
        h = orig_add(*a, **k)          # count only handlers that were actually added
        handler_counts['add'] += 1
        return h
    def remove(*a, **k):
        handler_counts['remove'] += 1
        return orig_remove(*a, **k)
    try:
        space.draw_handler_add = add
        space.draw_handler_remove = remove
        return True
    except (AttributeError, TypeError) as e:
        results['meta']['handler_count'] = f'not measurable: {e}'
        return False


# ------------------------------------------------------------------------------------ cycle driver

def rf_module():
    return sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow


def cc_module():
    return sys.modules['retopoflow.addon_common.cookiecutter.cookiecutter'].CookieCutter


def scramble_during_session():
    from tests.blender.test_session_state import scramble
    scramble(bpy.data.objects['gui_target'])


def driver():
    """Generator stepping through all cycles; each `yield` waits for the next timer tick."""
    RF = rf_module()
    CC = cc_module()
    for i, kind in enumerate(CYCLES):
        rec = {'cycle': i, 'kind': kind, 'steps': []}
        results['cycles'].append(rec)
        adds_before, removes_before = handler_counts['add'], handler_counts['remove']
        injected = None
        opts = sys.modules['retopoflow.config.options'].options
        if kind == 'source_filter':
            opts['source filter mode'] = 'OBJECT'
            opts['source filter name'] = 'gui_source'
        if kind == 'load_error':
            injected = RF.setup_grease
            def boom(self): raise RuntimeError('injected failure during loading')
            RF.setup_grease = boom

        win, area, region = view3d_context()
        with bpy.context.temp_override(window=win, area=area, region=region):
            r = bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
        rec['steps'].append(f'invoke -> {sorted(r)}')

        if kind == 'load_error':
            t0 = time.time()
            while (CC.is_running or RF.instance) and time.time() - t0 < STEP_TIMEOUT:
                yield 0.1
            RF.setup_grease = injected
            rec['steps'].append(f'session ended after injected error: running={CC.is_running} instance={RF.instance is not None}')
        else:
            t0 = time.time()
            while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
                if time.time() - t0 > STEP_TIMEOUT:
                    rec['steps'].append('TIMEOUT waiting for RetopoFlow to load')
                    break
                yield 0.1
            rf = RF.instance
            if rf and rf.loading_done:
                rec['steps'].append('loaded')
                scramble_during_session()
                rec['steps'].append('changed settings during session')
                for tool in rf.rftools:
                    rf.select_rftool(tool)
                    yield 0.05
                rec['steps'].append(f'switched through {len(rf.rftools)} tools')
                rf.quick_select_rftool(rf.rftools[-1])
                rf.quick_restore_rftool()
                rec['steps'].append(f'quick switch restored, return tool cleared={rf._rftool_return is None}')
                # cancel an operation: push undo, edit the target, cancel
                verts_before = len(rf.rftarget.bme.verts)
                rf.undo_push('gui test operation')
                rf.rftarget.bme.verts.ensure_lookup_table()
                bmv = rf.rftarget.bme.verts[0]
                rf.rftarget.bme.verts.remove(bmv)
                rf.rftarget.dirty()
                rf.undo_cancel()
                rec['steps'].append(f'operation cancelled: verts {verts_before} -> {len(rf.rftarget.bme.verts)}')
                rec['mesh_ops_ok'] = check_mesh_ops_and_undo(rf, rec)
                rec['source_queries_ok'] = check_source_queries(rf, rec, kind)
                if kind == 'cad_snap':
                    rec['cad_snap_ok'] = check_cad_snapping(rf, rec)
                if kind == 'selection':
                    sel_state = {}
                    yield from check_selection(rf, rec, sel_state)
                    rec['selection_ok'] = sel_state.get('ok', False)
                if kind == 'blender_undo':
                    # leave a committed face so Blender's undo has something to revert
                    rf.undo_push('gui test: committed face')
                    make_face(rf.rftarget, x=4.0)
                    rf.rftarget.dirty()
                yield 0.2
                if kind in {'commit', 'blender_undo', 'source_filter', 'cad_snap', 'selection'}: rf.done()
                elif kind == 'cancel': rf.done(cancel=True)
                elif kind == 'bail': rf.done(emergency_bail=True)
                t0 = time.time()
                while (CC.is_running or RF.instance) and time.time() - t0 < STEP_TIMEOUT:
                    yield 0.1
                rec['steps'].append(f'exited ({kind}): running={CC.is_running} instance={RF.instance is not None}')
        if kind == 'source_filter':
            opts['source filter mode'] = 'ALL'          # options persist: put the default back
            opts['source filter name'] = ''
            opts.clean(force=True)
        yield 0.3
        if kind == 'blender_undo':
            rec['blender_undo_ok'] = check_blender_undo(rec)
            yield 0.3
        after = full_state()
        rec['state_diff'] = diff(ORACLE, after)
        rec['error_log_present'] = 'RetopoFlow_log.txt' in bpy.data.texts
        rec['draw_handlers'] = {'added': handler_counts['add'] - adds_before,
                                'removed': handler_counts['remove'] - removes_before}
        rec['ok'] = (not rec['state_diff'] and not CC.is_running and RF.instance is None
                     and rec['draw_handlers']['added'] == rec['draw_handlers']['removed']
                     and rec.get('mesh_ops_ok', True) and rec.get('blender_undo_ok', True)
                     and rec.get('source_queries_ok', True) and rec.get('cad_snap_ok', True)
                     and rec.get('selection_ok', True))
    finish()


def counts(t):
    return (len(t.bme.verts), len(t.bme.edges), len(t.bme.faces))


def make_face(t, x=3.0):
    from mathutils import Vector
    n = Vector((0, 0, 1))
    vs = [t.new_vert(Vector(co), n) for co in ((x, 3.0, 1.6), (x + 1, 3.0, 1.6), (x + 1, 4.0, 1.6))]
    return t.new_face(vs)


def check_mesh_ops_and_undo(rf, rec):
    """Shared mesh operations inside a real session: RF undo/redo and rollback of a failed action."""
    ops = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    ok = True
    n0 = counts(rf.rftarget)
    rf.undo_push('gui test: new face')
    make_face(rf.rftarget)
    rf.rftarget.dirty()
    n1 = counts(rf.rftarget)
    rf.undo_pop()                                   # rftarget is replaced by the snapshot
    after_undo = counts(rf.rftarget)
    rf.redo_pop()
    after_redo = counts(rf.rftarget)
    rf.undo_pop()                                   # leave the mesh as it was
    ok &= (n1 == (n0[0] + 3, n0[1] + 3, n0[2] + 1) and after_undo == n0 and after_redo == n1
           and counts(rf.rftarget) == n0)
    rec['steps'].append(f'face via mesh_ops {n0}->{n1}; undo -> {after_undo}; redo -> {after_redo}')
    # an action that fails half way is rolled back through RF's undo stack
    rf.undo_mark_event()
    rf.undo_push('gui test: failing action')
    make_face(rf.rftarget, x=6.0)
    rf.rftarget.dirty()
    rf._handle_exception(RuntimeError('injected failure in a tool action'), 'gui test')
    rolled = counts(rf.rftarget)
    ok &= rolled == n0 and getattr(rf, 'last_rolled_back_action', None) == 'gui test: failing action'
    rec['steps'].append(f'failed action rolled back: {rolled} (expected {n0})')
    problems = ops.validate(rf.rftarget.bme)
    ok &= not problems
    rec['steps'].append(f'mesh validation after operations: {problems or "ok"}')
    return bool(ok)


def check_source_queries(rf, rec, kind):
    """RF's source queries in a live session vs. an independent world-space reference."""
    from mathutils import Vector
    from tests.blender import bl_mesh
    maths = sys.modules['retopoflow.addon_common.common.maths']
    names = sorted(o.name for o in rf.source_index.objects)
    expected = ['gui_source'] if kind == 'source_filter' else ['gui_source', 'gui_source_child']
    ok = names == expected
    refs = [bl_mesh.bvh_world(bpy.data.objects[n]) for n in expected]     # current (normalized) transforms
    src = bpy.data.objects['gui_source'].matrix_world.translation
    worst = 0.0
    for k in range(12):
        o = src + Vector((0.3 * (k % 4) - 0.45, 0.3 * (k // 4) - 0.3, 50.0))
        d = Vector((0, 0, -1))
        got = rf.raycast_sources_Ray(maths.Ray(maths.Point(o), maths.Direction(d)), correct_mirror=False)[0]
        want = min((h for h in (r.ray_cast(o, d) for r in refs) if h[0] is not None),
                   key=lambda h: h[3], default=(None,))[0]
        if (got is None) != (want is None):
            ok = False; continue
        if got is not None:
            worst = max(worst, (Vector(got) - want).length)
        q = src + Vector((k * 0.4 - 2.0, 1.5, 0.7))
        n_got = rf.nearest_sources_Point(maths.Point(q))[0]
        n_want = min((r.find_nearest(q) for r in refs), key=lambda h: h[3])[0]
        worst = max(worst, (Vector(n_got) - n_want).length)
    ok &= worst < 1e-4
    rec['steps'].append(f'source queries: sources={names} worst deviation from reference={worst:.2e}')
    return bool(ok)


def check_cad_snapping(rf, rec):
    """Placing a vertex a few pixels off the cylinder's sharp top rim: snapped onto it only with CAD snapping on."""
    import math
    from mathutils import Vector
    opts = sys.modules['retopoflow.config.options'].options
    maths = sys.modules['retopoflow.addon_common.common.maths']
    child = bpy.data.objects['gui_source_child']
    M = child.matrix_world
    rim = [M @ Vector((0.5 * math.cos(a), 0.5 * math.sin(a), 1.0)) for a in (2 * math.pi * k / 32 for k in range(32))]
    centre = M @ Vector((0, 0, 1.0))
    def dist_to_rim(p):
        best = 1e9
        for a, b in zip(rim, rim[1:] + rim[:1]):
            ab = b - a
            t = max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
            best = min(best, (p - (a + ab * t)).length)
        return best
    # pick a rim point that is visible from the view (RF's own ray cast lands on it)
    chosen = None
    for k in range(0, 32, 2):
        p = (rim[k] + rim[(k + 1) % 32]) * 0.5
        xy = rf.Point_to_Point2D(maths.Point(p))
        if xy is None: continue
        hit = rf.raycast_sources_Point2D(xy, correct_mirror=False)[0]
        if hit is not None and (Vector(hit) - p).length < 0.02 * (M.to_3x3() @ Vector((1, 0, 0))).length:
            chosen = (p, xy); break
    if chosen is None:
        rec['steps'].append('cad snapping: no visible rim point from this view (not tested)')
        return False
    p, xy = chosen
    c_xy = rf.Point_to_Point2D(maths.Point(centre))
    off = (maths.Vec2D(c_xy) - maths.Vec2D(xy)).normalized() * 4.0      # 4 px inside the top cap
    cursor = maths.Point2D(maths.Vec2D(xy) + off)
    results = {}
    for enabled in (False, True):
        opts['snap features'] = enabled
        rf.undo_push('gui test: snapped vert')
        v = rf.new2D_vert_point(cursor)
        results[enabled] = (dist_to_rim(Vector(v.co)) if v else None,
                            rf._last_snap[0].kind if getattr(rf, '_last_snap', None) else None)
        rf.undo_pop()
    opts['snap features'] = False
    opts.clean(force=True)
    scale = (M.to_3x3() @ Vector((1, 0, 0))).length
    off_d, on_d = results[False][0], results[True][0]
    rec['steps'].append(f'cad snapping: rim distance off={off_d:.2e} on={on_d:.2e} (kind {results[True][1]}), object scale {scale:.3f}')
    return (on_d is not None and off_d is not None and on_d < 1e-4 * max(scale, 1)
            and off_d > 10 * on_d and results[True][1] in {'FEATURE_EDGE', 'FEATURE_MIDPOINT'})


def check_selection(rf, rec, out):
    """
    Selection in a live session (generator: tool switching needs timer ticks):
    preserved across all tool switches, loop / ring / path picked under the mouse through
    RF's own handlers, hide + select all + invert, validity after RF operations, undo.
    """
    from mathutils import Vector
    S = sys.modules['retopoflow.retopoflow.rfmesh.selection']
    maths = sys.modules['retopoflow.addon_common.common.maths']
    obj = bpy.data.objects['gui_target']
    depth = len(rf._undostack._undo)
    n0 = counts(rf.rftarget)
    ok = True
    def t(): return rf.rftarget
    def snap():
        b = t().bme
        return (frozenset(v for v in b.verts if v.select), frozenset(e for e in b.edges if e.select),
                frozenset(f for f in b.faces if f.select))
    def to2d(co):
        return rf.Point_to_Point2D(maths.Point(obj.matrix_world @ Vector(co)))
    def chk(i, cond):
        if not cond:
            rec['steps'].append(f'selection check #{i} FAILED')
        return bool(cond)
    def valid(label):
        nonlocal ok
        probs = S.validate(t().bme)
        ok &= chk(1, not probs)
        rec['steps'].append(f'selection valid after {label}: {probs or "ok"}')

    # 1. selection survives switching through every tool (and quick switch)
    rf.undo_push('gui test: selection')
    rf.deselect_all()
    faces = [f for f in t().bme.faces if f.calc_center_median().x < -0.3 and f.calc_center_median().y < 0.1]
    rf.select([t()._wrap_bmface(f) for f in faces])
    before = snap()
    for tool in rf.rftools:
        rf.select_rftool(tool)
        yield 0.05
    rf.quick_select_rftool(rf.rftools[-1]); yield 0.05
    rf.quick_restore_rftool(); yield 0.05
    rf.select_rftool(rf.rftools[0]); yield 0.05
    same = snap() == before
    ok &= chk(2, same and len(before[2]) == len(faces) > 0)
    rec['steps'].append(f'selection of {len(faces)} faces unchanged after switching {len(rf.rftools)} tools: {same}')

    # 2. loop and ring under the mouse (Alt+click / Ctrl+Alt+click handlers)
    rf.get_accel_visible()
    vis = [e.bmelem for e in (rf.accel_vis_edges or []) if len(e.bmelem.link_faces) == 2]
    picked = None
    for e in sorted(vis, key=lambda e: ((e.verts[0].co + e.verts[1].co) * 0.5).length):
        xy = to2d((e.verts[0].co + e.verts[1].co) * 0.5)
        if xy is None: continue
        rf.actions.mouse = maths.Point2D(xy)
        near, _ = rf.accel_nearest2D_edge(max_dist=2)
        if near is not None and near.bmelem is e:
            picked = (e, xy); break
    rec['steps'].append(f'visible interior edges: {len(vis)}')
    if picked is None:
        ok = False
        rec['steps'].append('loop/ring: no visible interior edge under the mouse (not tested)')
    else:
        e, xy = picked
        rf.actions.mouse = maths.Point2D(xy)
        loop = rf.select_loop_under_mouse() or []
        sv, se, _ = snap()
        exp_loop, closed = S.edge_loop(e)
        ok &= chk(3, set(loop) == set(exp_loop) and se == frozenset(exp_loop) and len(exp_loop) == 10 and not closed)
        rec['steps'].append(f'loop under mouse: {len(loop)} edges, selected edges {len(se)} (expected 10)')
        rf.actions.mouse = maths.Point2D(xy)
        ring = rf.select_loop_under_mouse(ring=True, add=True) or []
        sv, se, _ = snap()
        ok &= chk(4, len(ring) == 11 and se >= frozenset(ring) | frozenset(exp_loop))
        rec['steps'].append(f'ring added under mouse: {len(ring)} edges (expected 11), selected edges {len(se)}')
        valid('loop + ring')

    # 3. shortest path to the selection (Ctrl+click handler), weighted by edge length
    rf.deselect_all()
    rf.get_accel_visible()
    vis_v = [v.bmelem for v in (rf.accel_vis_verts or [])]
    if len(vis_v) >= 2:
        a = min(vis_v, key=lambda v: (v.co.x + v.co.y))
        b = max(vis_v, key=lambda v: (v.co.x + v.co.y))
        rf.select(t()._wrap_bmvert(a))
        rf.actions.mouse = maths.Point2D(to2d(b.co))
        rf.select_path({'vert'})
        expected = S.shortest_path(b, a)
        got = {v for v in t().bme.verts if v.select}
        # a grid has many equally short paths: the selection must be one of them
        within = S.shortest_path(b, a, allowed=got | {e for v in got for e in v.link_edges})
        def plen(path): return sum((x.co - y.co).length for x, y in zip(path, path[1:]))
        ok &= chk(5, a in got and b in got and len(got) == len(expected) >= 2
                  and len(within) == len(got) and abs(plen(within) - plen(expected)) < 1e-6)
        rec['steps'].append(f'path under mouse: {len(got)} verts selected, expected {len(expected)}')
        valid('path')
    else:
        ok = False
        rec['steps'].append('path: fewer than 2 visible verts (not tested)')

    # 4. hide selected / select all / invert / reveal
    rf.deselect_all()
    rf.select([t()._wrap_bmface(f) for f in t().bme.faces if f.calc_center_median().x < -0.5])
    rf.hide_selected()
    valid('hide selected')
    rf.deselect_all()
    rf.select_toggle()                              # 'select all' (A) with nothing selected
    hidden_sel = sum(1 for seq in (t().bme.verts, t().bme.edges, t().bme.faces) for x in seq if x.hide and x.select)
    ok &= chk(6, hidden_sel == 0 and any(v.hide for v in t().bme.verts))
    valid('select all with hidden geometry')
    rf.select_invert()
    ok &= chk(7, not any(v.select for v in t().bme.verts))
    rf.select_invert()
    ok &= chk(8, all(v.select for v in t().bme.verts if not v.hide))
    valid('invert twice')
    rf.reveal_hidden()
    valid('reveal')

    # 5. topology changes on a selection
    rf.deselect_all()
    rf.select([t()._wrap_bmface(f) for f in t().bme.faces if f.calc_center_median().y > 0.5])
    rf.delete_selection()
    valid('delete selection')
    sv = [v for v in t().bme.verts if v.co.y < -0.5]
    rf.select([t()._wrap_bmvert(v) for v in sv])
    v0 = sv[0]
    v1 = v0.link_edges[0].other_vert(v0)
    t().merge_vertices(t()._wrap_bmvert(v0), t()._wrap_bmvert(v1))
    valid('merge')

    # 6. undo brings back the mesh as it was
    while len(rf._undostack._undo) > depth:
        rf.undo_pop()
    ok &= chk(9, counts(rf.rftarget) == n0)
    rec['steps'].append(f'undo back to start: {counts(rf.rftarget)} (expected {n0})')
    out['ok'] = bool(ok)


def check_blender_undo(rec):
    """After a committed session, Blender's own undo/redo reverts and re-applies the session."""
    win, area, region = view3d_context()
    obj = bpy.data.objects['gui_target']
    def nverts():
        obj.update_from_editmode()
        return len(obj.data.vertices)
    committed = nverts()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
        undone = nverts()
        bpy.ops.ed.redo()
        redone = nverts()
        bpy.ops.ed.undo()                           # back to the original for the state comparison
        final = nverts()
    rec['steps'].append(f'Blender undo/redo of the session: committed={committed} undo={undone} redo={redone} final={final}')
    return committed == undone + 3 and redone == committed and final == undone


def finish():
    results['ok'] = (all(c.get('ok', False) for c in results['cycles']) and len(results['cycles']) == len(CYCLES)
                     and not results['errors'])
    results['meta']['finished'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print(f'GUI_RESULT ok={results["ok"]} -> {OUT}')
    bpy.ops.wm.quit_blender()


GEN = None
ORACLE = None


def tick():
    global GEN, ORACLE
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            # never depend on options persisted by an earlier (possibly interrupted) run
            opts = sys.modules['retopoflow.config.options'].options
            opts['source filter mode'] = 'ALL'
            opts['source filter name'] = ''
            opts.clean(force=True)
            setup_scene()
            count_draw_handlers()
            ORACLE = full_state()
            results['oracle'] = ORACLE
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        return None
    except Exception:
        results['errors'].append(traceback.format_exc())
        try:
            finish()
        except Exception:
            bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(tick, first_interval=1.0)
