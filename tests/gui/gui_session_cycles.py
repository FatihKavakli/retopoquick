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
import os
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
          'selection', 'viewport', 'polypen', 'polystrips', 'strokes', 'tool_lifecycle', 'guard_mode', 'guard_workspace', 'guard_viewport',
          'addon_disable']
GUARD_KINDS = {'guard_mode': 'mode changed', 'guard_workspace': 'workspace changed', 'guard_viewport': 'viewport closed'}
# RF_GUI_ONLY=polypen,selection runs only those cycles (development); the full list is the acceptance run
if os.environ.get('RF_GUI_ONLY'):
    CYCLES = [c for c in CYCLES if c in os.environ['RF_GUI_ONLY'].split(',')]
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


def view3d_summary(win):
    out = []
    for a in win.screen.areas:
        if a.type != 'VIEW_3D': continue
        sp = a.spaces[0]
        out.append((a.width, round(sp.clip_start, 3), round(sp.clip_end, 1), sp.overlay.show_overlays, sp.shading.type))
    return out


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


def scramble_during_session(rf):
    """The user changes settings in the 3D View RetopoFlow runs in (RF restores them on exit)."""
    from tests.blender.test_session_state import scramble
    scramble(bpy.data.objects['gui_target'], space=rf.actions.space)


def driver():
    """Generator stepping through all cycles; each `yield` waits for the next timer tick."""
    RF = rf_module()
    CC = cc_module()
    def run_cycle(i, kind):
        rec = {'cycle': i, 'kind': kind, 'steps': []}
        RF.last_end = None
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
        if kind in {'viewport', 'guard_viewport'}:
            # run this session in a smaller 3D view: split the area (closed again after the cycle)
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.screen.area_split(direction='VERTICAL', factor=0.35)
            yield 0.3
            views = sorted((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)
            area = views[0]
            region = next(r for r in area.regions if r.type == 'WINDOW')
            rec['steps'].append(f'split 3D view: running in {area.width}x{area.height} (other {views[-1].width}x{views[-1].height})')
            rec['steps'].append(f'3D views before: {view3d_summary(win)}')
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
                scramble_during_session(rf)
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
                if kind == 'viewport':
                    vp_state = {}
                    yield from check_viewport(rf, rec, vp_state)
                    rec['viewport_ok'] = vp_state.get('ok', False)
                if kind == 'strokes':
                    sk_state = {}
                    yield from check_strokes(rf, rec, sk_state)
                    rec['strokes_ok'] = sk_state.get('ok', False)
                if kind == 'polystrips':
                    ps_state = {}
                    yield from check_polystrips(rf, rec, ps_state)
                    rec['polystrips_ok'] = ps_state.get('ok', False)
                if kind == 'polypen':
                    pp_state = {}
                    yield from check_polypen(rf, rec, pp_state)
                    rec['polypen_ok'] = pp_state.get('ok', False)
                if kind in {'tool_lifecycle', 'addon_disable'} or kind in GUARD_KINDS:
                    lc_state = {}
                    if kind == 'tool_lifecycle':
                        yield from check_tool_lifecycle(rf, rec, lc_state)
                    else:
                        tool = next(t for t in rf.rftools if t._fsm.is_state('move'))
                        rf.select_rftool(tool)
                        lc_state['ok'] = start_fake_operation(rf, tool, rec, x=9.0) is not None
                        rec['steps'].append(f'{tool.name} operation running ({timers_live()} timers)')
                    rec['lifecycle_ok'] = lc_state.get('ok', False)
                if kind == 'blender_undo':
                    # leave a committed face so Blender's undo has something to revert
                    rf.undo_push('gui test: committed face')
                    make_face(rf.rftarget, x=4.0)
                    rf.rftarget.dirty()
                yield 0.2
                if kind in {'commit', 'blender_undo', 'source_filter', 'cad_snap', 'selection', 'viewport'}: rf.done()
                elif kind in {'cancel', 'tool_lifecycle', 'polypen', 'polystrips', 'strokes'}: rf.done(cancel=True)
                elif kind == 'guard_mode':
                    # a source is put into Edit Mode behind RetopoFlow's back (e.g. from a script)
                    src = bpy.data.objects['gui_source']
                    bpy.context.view_layer.objects.active = src
                    with bpy.context.temp_override(window=win, area=area, region=region, active_object=src, object=src):
                        bpy.ops.object.mode_set(mode='EDIT')
                elif kind == 'guard_workspace':
                    ws0 = win.workspace
                    win.workspace = bpy.data.workspaces['Modeling']
                elif kind == 'guard_viewport':
                    with bpy.context.temp_override(window=win, area=rf.actions.area):
                        bpy.ops.screen.area_close()
                elif kind == 'addon_disable':
                    import retopoflow as rf_addon
                    rf_addon.unregister()
                    rec['steps'].append(f'add-on unregistered: running={CC.is_running} instance={RF.instance is not None} timers={timers_live()}')
                    rec['lifecycle_ok'] = rec.get('lifecycle_ok', False) and not CC.is_running and RF.instance is None and timers_live() == 0
                    rf_addon.register()
                    rec['steps'].append('add-on registered again')
                elif kind == 'bail': rf.done(emergency_bail=True)
                t0 = time.time()
                while (CC.is_running or RF.instance) and time.time() - t0 < STEP_TIMEOUT:
                    yield 0.1
                rec['steps'].append(f'exited ({kind}): running={CC.is_running} instance={RF.instance is not None}')
                if kind in GUARD_KINDS:
                    tripped = (RF.last_end or {}).get('guard')
                    rec['steps'].append(f'session guard: {tripped}')
                    rec['lifecycle_ok'] = rec.get('lifecycle_ok', False) and tripped == GUARD_KINDS[kind]
                    if kind == 'guard_workspace':
                        # RetopoFlow ends the session in its own workspace (restoring its 3D View
                        # there), then shows the workspace the user switched to
                        t1 = time.time()
                        while win.workspace.name != 'Modeling' and time.time() - t1 < 3:
                            yield 0.1
                        rec['steps'].append(f'after session end: workspace {win.workspace.name}, mode {bpy.context.mode}')
                        rec['lifecycle_ok'] = rec.get('lifecycle_ok', False) and win.workspace.name == 'Modeling'
                        win.workspace = ws0
                        yield 0.5
                        if bpy.context.mode != 'EDIT_MESH':
                            # Blender applies the workspace's stored object mode on switching back
                            # (Object Mode: RetopoFlow ran in it); the user re-enters Edit Mode
                            rec['steps'].append(f'Blender workspace mode sync on switching back: {bpy.context.mode}; re-entering Edit Mode')
                            w2, a2, r2 = view3d_context()
                            with bpy.context.temp_override(window=w2, area=a2, region=r2):
                                bpy.ops.object.mode_set(mode='EDIT')
                            yield 0.3
                report = (RF.last_end or {}).get('lifecycle')
                rec['steps'].append(f'lifecycle at session end: {report}')
                if kind in {'tool_lifecycle', 'addon_disable'} or kind in GUARD_KINDS:
                    rec['lifecycle_ok'] = (rec.get('lifecycle_ok', False) and report is not None
                                           and not report['live resources'])
        if kind == 'source_filter':
            opts['source filter mode'] = 'ALL'          # options persist: put the default back
            opts['source filter name'] = ''
            opts.clean(force=True)
        yield 0.3
        if kind == 'blender_undo':
            rec['blender_undo_ok'] = check_blender_undo(rec)
            yield 0.3
        if kind in {'viewport', 'guard_viewport'}:
            DR = sys.modules['retopoflow.addon_common.common.draw_registry']
            rec['draw_registry_after_exit'] = DR.describe()
            # after exit: nothing of RF draws or waits on a timer any more
            redraw_window(win)
            if kind == 'viewport':
                mc = vp_state.get('mirror_cache')
                freed = mc is not None and mc.geometry is None
                rec['steps'].append(f'{"ok  " if freed else "FAIL"} mirror geometry freed on exit')
                rec['viewport_ok'] = rec.get('viewport_ok', False) and DR.live() == 0 and freed
            rec['steps'].append(f'after exit: registry live={DR.live()} {DR.describe()}')
            rec['steps'].append(f'3D views after exit: {view3d_summary(win)}')
            # join the split back: close the smaller 3D view
            views = sorted((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)
            if len(views) > 1:
                with bpy.context.temp_override(window=win, area=views[0]):
                    bpy.ops.screen.area_close()
                yield 0.3
        after = full_state()
        rec['state_diff'] = diff(ORACLE, after)
        rec['error_log_present'] = 'RetopoFlow_log.txt' in bpy.data.texts
        rec['draw_handlers'] = {'added': handler_counts['add'] - adds_before,
                                'removed': handler_counts['remove'] - removes_before}
        DR = sys.modules['retopoflow.addon_common.common.draw_registry']
        rec['after_exit'] = {'timers': timers_live(), 'draw registry': DR.live()}
        rec['ok'] = (not rec['state_diff'] and not CC.is_running and RF.instance is None
                     and rec['draw_handlers']['added'] == rec['draw_handlers']['removed']
                     and rec.get('mesh_ops_ok', True) and rec.get('blender_undo_ok', True)
                     and rec.get('source_queries_ok', True) and rec.get('cad_snap_ok', True)
                     and rec.get('selection_ok', True) and rec.get('viewport_ok', True)
                     and rec.get('lifecycle_ok', True) and rec.get('polypen_ok', True)
                     and rec.get('polystrips_ok', True) and rec.get('strokes_ok', True)
                     and rec['after_exit'] == {'timers': 0, 'draw registry': 0})
    for i, kind in enumerate(CYCLES):
        try:
            yield from run_cycle(i, kind)
        except ReferenceError as e:
            # the session ended on its own (RF3's HTML UI engine occasionally fails to lay out
            # an alert dialog; see M09 report): record it and go on with the next cycle
            rec = results['cycles'][-1]
            rec['steps'].append(f'SESSION ENDED UNEXPECTEDLY: {e}')
            rec['ok'] = False
            rec['ended_unexpectedly'] = True
            t0 = time.time()
            while (CC.is_running or RF.instance) and time.time() - t0 < STEP_TIMEOUT:
                yield 0.1
            # undo what the interrupted cycle set up (extra windows, split 3D Views) so the
            # following cycles start from the normal layout
            wm = bpy.context.window_manager
            main_win = wm.windows[0]
            for w in list(wm.windows)[1:]:
                with bpy.context.temp_override(window=w):
                    bpy.ops.wm.window_close()
            views = sorted((a for a in main_win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)
            while len(views) > 1:
                with bpy.context.temp_override(window=main_win, area=views[0]):
                    bpy.ops.screen.area_close()
                yield 0.3
                views = sorted((a for a in main_win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)
            yield 0.5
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


def gpu_probe():
    """Record the GPU state Blender hands to draw handlers that run after RF's, per region."""
    import gpu
    seen = {}
    def probe(phase):
        def fn():
            rgn = bpy.context.region
            if rgn is None: return
            st = gpu.state
            seen[(rgn.as_pointer(), phase)] = (st.depth_test_get(), st.depth_mask_get(), st.blend_get(), round(st.line_width_get(), 3))
        return fn
    space = bpy.types.SpaceView3D
    handles = [space.draw_handler_add(probe('view'), (), 'WINDOW', 'POST_VIEW'),
               space.draw_handler_add(probe('pixel'), (), 'WINDOW', 'POST_PIXEL')]
    def remove():
        for h in handles:
            space.draw_handler_remove(h, 'WINDOW')
    return seen, remove


def redraw_window(win):
    area = next((a for a in win.screen.areas if a.type == 'VIEW_3D'), None)
    if area is None: return
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)


def check_viewport(rf, rec, out):
    """
    Viewport drawing in a live session (generator): own region only (second window), region
    size, GPU state left as Blender expects, UI scale, shading modes, tool switching, transient
    overlays expire with their redraw timer, cached draw-time queries, error feedback.
    """
    from mathutils import Vector
    DR = sys.modules['retopoflow.addon_common.common.draw_registry']
    maths = sys.modules['retopoflow.addon_common.common.maths']
    ok = True
    def chk(label, cond, detail=''):
        nonlocal ok
        ok &= bool(cond)
        rec['steps'].append(f'{"ok  " if cond else "FAIL"} {label}{": " + str(detail) if detail else ""}')
    stats = rf._cc_draw_stats
    win = rf.actions.window
    rgn = rf.actions.region
    def redraw(n=1):
        for _ in range(n):
            redraw_window(win)

    # 1. drawing happens, in RF's region, with its real size (smaller split area in this cycle)
    s0 = dict(stats)
    redraw(2)
    chk('overlays drawn', stats['post2d'] > s0['post2d'] and stats['post3d'] > s0['post3d'] and stats['errors'] == 0,
        {k: stats[k] - s0[k] for k in stats})
    other_area_w = max((a.width for a in win.screen.areas if a.type == 'VIEW_3D' and a != rf.actions.area), default=0)
    chk('RF region size used for 2D overlays', tuple(rf.drawing.get_screensize()) == (rgn.width, rgn.height),
        (tuple(rf.drawing.get_screensize()), (rgn.width, rgn.height), f'area {rf.actions.area.width}x{rf.actions.area.height}, other 3D view width {other_area_w}'))
    tgt = bpy.data.objects['gui_target']
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    v = tgt.matrix_world @ tgt.data.vertices[60].co
    p_rf = rf.Point_to_Point2D(maths.Point(v))
    p_bl = location_3d_to_region_2d(rgn, rf.actions.r3d, v)
    chk('projection matches region', p_rf is not None and p_bl is not None and (Vector(p_rf) - p_bl).length < 1e-3
        and 0 <= p_rf.x <= rgn.width and 0 <= p_rf.y <= rgn.height, (p_rf, p_bl))

    # 2. a second 3D view (new window, different size): RF draws nothing there
    n_windows = len(bpy.context.window_manager.windows)
    area = rf.actions.area
    with bpy.context.temp_override(window=win, area=area, region=rgn):
        bpy.ops.wm.window_new()
    yield 0.3
    new_wins = [w for w in bpy.context.window_manager.windows if w != win][-1:]
    if len(bpy.context.window_manager.windows) > n_windows and new_wins:
        w2 = new_wins[0]
        seen, remove_probe = gpu_probe()
        s1 = dict(stats)
        redraw_window(w2); redraw_window(w2); redraw(2)
        yield 0.1
        a2 = next(a for a in w2.screen.areas if a.type == 'VIEW_3D')
        r2 = next(r for r in a2.regions if r.type == 'WINDOW')
        chk('second 3D view not drawn by RF', stats['other region'] > s1['other region'],
            f'skipped {stats["other region"] - s1["other region"]} draws; second view {r2.width}x{r2.height}, RF {rgn.width}x{rgn.height}')
        # 3. GPU state after RF's handlers == state in a region RF does not draw in
        own = {ph: seen.get((rgn.as_pointer(), ph)) for ph in ('view', 'pixel')}
        ref = {ph: seen.get((r2.as_pointer(), ph)) for ph in ('view', 'pixel')}
        chk('GPU state restored after RF drawing', all(own.values()) and own == ref, {'rf region': own, 'other region': ref})
        remove_probe()
        with bpy.context.temp_override(window=w2):
            bpy.ops.wm.window_close()
        yield 0.3
        chk('second window closed', len(bpy.context.window_manager.windows) == n_windows)
    else:
        chk('second window opened', False, 'wm.window_new did not open a window')

    # 4. UI scale: overlays follow Preferences > Resolution Scale on the next redraw
    prefs = bpy.context.preferences
    scale0, dpi0 = prefs.view.ui_scale, rf.drawing.get_dpi_mult()
    prefs.view.ui_scale = scale0 * 2
    yield 0.2
    redraw(1)
    dpi2 = rf.drawing.get_dpi_mult()
    target_dpi = rf.rftarget_draw.opts.get('dpi mult')
    s2 = dict(stats)
    redraw(1)
    prefs.view.ui_scale = scale0
    yield 0.2
    redraw(1)
    chk('UI scale x2 picked up at next redraw', abs(dpi2 - 2 * dpi0) < 0.05 * dpi0 and stats['errors'] == s2['errors'],
        f'dpi {dpi0:.2f} -> {dpi2:.2f} -> {rf.drawing.get_dpi_mult():.2f}; target opts dpi {target_dpi}')
    chk('UI scale restored', abs(rf.drawing.get_dpi_mult() - dpi0) < 1e-6)

    # 5. shading modes and X-ray
    shading = rf.actions.space.shading
    saved = (shading.type, shading.show_xray, shading.show_xray_wireframe)
    for st in ('WIREFRAME', 'SOLID', 'MATERIAL'):
        shading.type = st
        for xray in (False, True):
            if st == 'WIREFRAME': shading.show_xray_wireframe = xray
            else: shading.show_xray = xray
            s3 = dict(stats)
            redraw(1)
            yield 0.05
            chk(f'drawn in {st} xray={xray}', stats['post3d'] > s3['post3d'] and stats['errors'] == s3['errors'])
    shading.type, shading.show_xray, shading.show_xray_wireframe = saved

    # 6. tool switching while drawing; draw-time nearest queries are cached
    rf.actions.mouse = rf.Point_to_Point2D(maths.Point(v))
    h0, m0 = rf._draw_memo.hits, rf._draw_memo.misses
    s4 = dict(stats)
    for tool in rf.rftools:
        rf.select_rftool(tool)
        redraw(3)
        yield 0.02
    # Knife's insert preview queries the nearest vert/edge/face from its draw callback every frame
    knife = next(t for t in rf.rftools if type(t).__name__ == 'Knife')
    rf.select_rftool(knife)
    knife._fsm.force_set_state('insert')
    h1, m1 = rf._draw_memo.hits, rf._draw_memo.misses
    redraw(4)
    yield 0.02
    knife._fsm.force_set_state('main')
    h2, m2 = rf._draw_memo.hits, rf._draw_memo.misses
    rf.select_rftool(rf.rftools[0])
    chk(f'all {len(rf.rftools)} tools drawn without errors', stats['errors'] == s4['errors'] and stats['post2d'] - s4['post2d'] >= 3 * len(rf.rftools),
        f'post2d +{stats["post2d"] - s4["post2d"]}')
    chk('draw-time queries reused (Knife insert preview, 4 redraws)', h2 - h1 >= 3 * (m2 - m1) > 0,
        f'hits +{h2 - h1}, misses +{m2 - m1}; all tools: hits +{h2 - h0}, misses +{m2 - m0}')

    # 7. transient overlays expire and remove their own redraw timer
    snap = type('Snap', (), {'location': tuple(v), 'kind': 'FEATURE_EDGE'})()
    rf.show_overlay('snap', snap, 0.6)
    rf.show_overlay('error', 'gui test: failure feedback', 0.9)
    redraw(1)
    shown = set(rf.overlays.active())
    timers = DR.live(rf, kind='timer')
    t0 = time.time()
    while (rf.overlays.active() or rf.overlay_redraw_pending()) and time.time() - t0 < 3:
        yield 0.1
    chk('transient overlays shown', shown == {'snap', 'error'} and timers == 1, (sorted(shown), timers))
    chk('transient overlays expired, timer gone', not rf.overlays.active() and not rf.overlay_redraw_pending()
        and DR.live(rf, kind='timer') == 0, f'{time.time() - t0:.2f} s')

    # 8. a failing action shows error feedback in the viewport
    rf.undo_mark_event()
    rf.undo_push('gui test: failing viewport action')
    rf._handle_exception(RuntimeError('injected failure for viewport feedback'), 'gui test')
    msg = rf.overlays.get('error')
    redraw(1)
    chk('rolled-back action reported in viewport', msg and 'failing viewport action' in msg, msg)
    rf.overlays.clear()

    # 9. mirror display (HOTFIX 13A): Edge/Face geometry cached outside drawing, invalidated by
    #    mode / axes / source transforms, never rebuilt in a draw callback, freed on exit
    import numpy as np
    opts = sys.modules['retopoflow.config.options'].options
    mm = rf.rftarget.mirror_mod
    saved = (opts['symmetry view'], mm.x, mm.y, mm.z)
    had_mirror = any(m.type == 'MIRROR' for m in rf.rftarget.obj.modifiers)
    cache = rf._mirror_viz
    origin = np.array(tuple(rf.rftarget.xform.l2w_point(maths.Point((0, 0, 0)))))
    mm.x, mm.y, mm.z = True, False, False
    opts['symmetry view'] = 'Edge'
    rf.mirror_viz_update()
    b0 = cache.builds
    segs = cache.geometry['axes']['x'] if cache.geometry else np.zeros((0, 2, 3))
    s9 = dict(stats)
    redraw(3)
    chk('mirror Edge: crossing line built once, drawn from cache', len(segs) > 0 and rf._mirror_batches and cache.builds == b0
        and stats['errors'] == s9['errors'], f'{len(segs)} segments, builds {cache.builds}')
    off = abs((segs.reshape(-1, 3) - origin)[:, 0]).max() if len(segs) else 1
    chk('mirror Edge: segments lie on the mirror plane', off < 0.05, f'max |x - plane| {off:.4f}')
    rf.mirror_viz_update(); rf.mirror_viz_update()
    chk('mirror: unchanged state does not rebuild', cache.builds == b0, cache.builds)
    srcobj = bpy.data.objects['gui_source']
    loc = tuple(srcobj.location)
    srcobj.location.x += 0.3
    bpy.context.view_layer.update()
    rf.mirror_viz_update()
    moved = cache.geometry['axes']['x']
    srcobj.location = loc
    bpy.context.view_layer.update()
    rf.mirror_viz_update()
    chk('mirror: moving a source invalidates the cache', cache.builds == b0 + 2 and len(moved) > 0
        and abs(len(moved) - len(segs)) >= 0, f'builds {cache.builds - b0}')
    opts['symmetry view'] = 'Face'
    rf.mirror_viz_update()
    tris = cache.geometry['axes']['x'] if cache.geometry and cache.geometry['mode'] == 'Face' else np.zeros((0, 3, 3))
    side = ((tris.mean(axis=1) - origin)[:, 0] < 0).all() if len(tris) else False
    redraw(2)
    chk('mirror Face: only mirrored-side (-x) source triangles', len(tris) > 0 and side and stats['errors'] == s9['errors'],
        f'{len(tris)} triangles')
    mm.y = True
    rf.mirror_viz_update()
    chk('mirror: enabling an axis rebuilds for it', set(cache.geometry['axes']) == {'x', 'y'}, sorted(cache.geometry['axes']))
    for mode in ('Plane', 'None'):
        opts['symmetry view'] = mode
        rf.mirror_viz_update()
        redraw(1)
        chk(f'mirror {mode}: cached geometry released', cache.geometry is None and rf._mirror_batches is None)
    opts['symmetry view'] = 'Edge'
    rf.mirror_viz_update()
    opts['symmetry view'], mm.x, mm.y, mm.z = saved
    if not had_mirror:
        # enabling an axis created a Mirror modifier on the target (as the UI does); this test
        # put it there, so it removes it again (the session must leave the object as it was)
        for m in [m for m in rf.rftarget.obj.modifiers if m.type == 'MIRROR']:
            rf.rftarget.obj.modifiers.remove(m)
        mm.mod = None
    rf.mirror_viz_update()
    out['mirror_cache'] = cache
    out['mirror_left_built'] = cache.geometry is not None
    out['draw_live_before_exit'] = DR.live()
    out['ok'] = bool(ok)


OPERATION_STATES = ['move', 'grab', 'relax', 'slide', 'move handle', 'move all', 'rotate plane']


def timers_live():
    return sys.modules['retopoflow.addon_common.common.timerhandler'].TimerHandler.live_count()


# enter callbacks of these read data the click that starts a real drag prepares
ENTER_NEEDS_CLICK_DATA = {'Knife', 'Tweak'}


def start_fake_operation(rf, tool, rec, x):
    """What a tool does when an operation starts: undo step, mesh change, leave its idle state."""
    state = next((st for st in OPERATION_STATES if tool._fsm.is_state(st)), None)
    if state is None: return None
    tool._idle_undo_depth = tool._undo_depth()
    rf.undo_push(f'gui test: {tool.name} {state}')
    make_face(rf.rftarget, x=x)
    rf.rftarget.dirty()
    # enter callback runs (timers, accel defer, split visualization, ...) unless it needs click data
    tool._fsm.force_set_state(state, call_enter=tool.name not in ENTER_NEEDS_CLICK_DATA)
    return state


def raise_in_state(tool, state):
    """Run the tool's state machine once with its state callback raising (the real FSM path)."""
    FSM = sys.modules['retopoflow.addon_common.common.fsm'].FSM
    key = f'{state}__main'
    orig = tool._fsm._fsm_states[key]
    def failing(self): raise RuntimeError(f'injected failure in {tool.name} {state}')
    wrapped = FSM.on_state(state)(failing)
    wrapped._fsm_state['fsm'] = tool._fsm
    tool._fsm._fsm_states[key] = wrapped
    try:
        tool._fsm.update()
    finally:
        tool._fsm._fsm_states[key] = orig


def check_polypen(rf, rec, out):
    """
    PolyPen's real insert path (decision + operation) driven with mouse positions on the source:
    each insert mode, the Tri/Quad sequence, extrusion of an edge chain, a knife across target
    faces; mesh valid after every click, everything undone at the end.
    """
    # (the real mouse cursor over the Properties editor: its events go to Blender since native UI
    # phase 2; keep it over the view so the session state between the steps is the same every run)
    w, ar, rg = view3d_context()
    w.cursor_warp(rg.x + rg.width // 2, rg.y + rg.height // 2)
    from mathutils import Vector
    maths = sys.modules['retopoflow.addon_common.common.maths']
    opts = sys.modules['retopoflow.config.options'].options
    O = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    S = sys.modules['retopoflow.retopoflow.rfmesh.selection']
    RFTool = sys.modules['retopoflow.retopoflow.rftool'].RFTool
    ok = True
    def chk(label, cond, detail=''):
        nonlocal ok
        ok &= bool(cond)
        rec['steps'].append(f'{"ok  " if cond else "FAIL"} {label}{": " + str(detail) if detail else ""}')
    tool = next(t for t in rf.rftools if t.name == 'PolyPen')
    rf.select_rftool(tool)
    yield 0.05
    saved = {k: opts[k] for k in ('polypen insert mode', 'polypen knife constrain', 'polypen automerge')}
    opts['polypen automerge'] = False
    depth = len(rf._undostack._undo)
    n_start = counts(rf.rftarget)
    rgn = rf.actions.region
    def free(xy, margin=40):
        hit = rf.raycast_sources_Point2D(maths.Point2D(xy))[0]
        if hit is None: return False
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        v, _ = rf.accel_nearest2D_vert(point=maths.Point2D(xy), max_dist=margin)
        e, _ = rf.accel_nearest2D_edge(point=maths.Point2D(xy), max_dist=margin)
        return v is None and e is None
    # a free 70 px square on the source, away from the target plane
    square = None
    for y in range(80, rgn.height - 150, 30):
        for x in range(80, rgn.width - 150, 30):
            pts = [(x, y), (x + 70, y), (x + 70, y + 70), (x, y + 70)]
            if all(free(p) for p in pts):
                square = pts; break
        if square: break
    if square is None:
        chk('free area on the source for insertion', False)
        out['ok'] = False
        return
    def click(xy, mode):
        opts['polypen insert mode'] = mode
        xy = maths.Point2D(xy)
        rf.actions.mouse = xy
        rf.actions.hit_pos = rf.raycast_sources_Point2D(xy)[0]
        rf._draw_count += 1                          # a new frame, as between real clicks
        rf.get_accel_visible(force=True)
        tool._fsm.force_set_state('previs insert')
        tool._new_frame()
        tool.gather_selection(); tool.gather_visible()
        import inspect
        tool.next_state = None
        inspect.unwrap(type(tool).set_next_state)(tool)      # (skip the once-per-frame filter)
        state = tool.next_state
        inspect.unwrap(type(tool).insert)(tool)              # the insert state: undo step, operation, validation
        tool._fsm.force_set_state('main')
        rf.dirty()
        return state
    def valid():
        return O.validate(rf.rftarget.bme) == [] and S.validate(rf.rftarget.bme) == []

    # Vertex mode: unconnected vertex
    rf.deselect_all()
    n0 = counts(rf.rftarget)
    st = click(square[0], 'Vertex-Only')
    chk('Vertex mode: unconnected vertex', st == 'new vertex only' and counts(rf.rftarget) == (n0[0] + 1, n0[1], n0[2]) and valid(),
        (st, n0, counts(rf.rftarget)))
    rf.undo_pop()

    # Tri/Quad: vertex -> edge -> triangle -> quad
    rf.deselect_all()
    seq, n_seq = [], [counts(rf.rftarget)]
    for xy in square:
        seq.append(click(xy, 'Tri/Quad'))
        n_seq.append(counts(rf.rftarget))
    a = n_seq[0]
    expect = [(a[0] + 1, a[1], a[2]), (a[0] + 2, a[1] + 1, a[2]), (a[0] + 3, a[1] + 3, a[2] + 1), (a[0] + 4, a[1] + 4, a[2] + 1)]
    rf.rftarget.bme.faces.ensure_lookup_table()
    newest = rf.rftarget.bme.faces[-1]
    chk('Tri/Quad: vertex, edge, triangle, quad', seq == ['new vertex', 'vert-edge', 'edge-face', 'tri-quad']
        and n_seq[1:] == expect and len(newest.verts) == 4,
        (seq, n_seq[1:], f'last face has {len(newest.verts)} verts', O.validate(rf.rftarget.bme), S.validate(rf.rftarget.bme)))
    for _ in range(4): rf.undo_pop()

    # Edge mode: vertex and edges, never a face
    rf.deselect_all()
    n0 = counts(rf.rftarget)
    st = [click(square[i], 'Edge-Only') for i in (0, 1, 2)]
    chk('Edge mode: edges only', st == ['new vertex', 'vert-edge-vert', 'vert-edge-vert']
        and counts(rf.rftarget) == (n0[0] + 3, n0[1] + 2, n0[2]) and valid(), (st, counts(rf.rftarget)))
    for _ in range(3): rf.undo_pop()

    # Quad mode: a strip of two quads, then extrude its outer edge chain
    rf.deselect_all()
    click(square[0], 'Tri/Quad'); click(square[1], 'Tri/Quad')
    edge0 = [e for e in rf.rftarget.bme.edges if e.select]
    sx, sy = square[0]
    mid = [(sx + 35, sy), (sx + 35, sy + 70)]
    n0 = counts(rf.rftarget)
    st1 = click((sx + 140 if free((sx + 140, sy)) else sx, sy + 70), 'Quad-Only')
    sel = [e for e in rf.rftarget.bme.edges if e.select]
    rec['steps'].append(f'     quad from an edge: {st1}, {n0} -> {counts(rf.rftarget)}, {len(sel)} edges selected')
    chain = [e for e in rf.rftarget.bme.edges if e.select]
    from_chain = len(chain)
    # select a 2-edge boundary chain: the quad's side edges opposite the original edge
    quad = next((f for f in rf.rftarget.bme.faces if len(f.verts) == 4 and any(e in f.edges for e in edge0)), None)
    if quad is not None:
        far = [e for e in quad.edges if e not in edge0 and not (set(e.verts) & set(edge0[0].verts))]
        side = [e for e in quad.edges if e not in edge0 and e not in far]
        rf.deselect_all()
        rf.select([rf.rftarget._wrap_bmedge(e) for e in far + side[:1]], only=True)
        n1 = counts(rf.rftarget)
        cands = [(sx - d, sy + 35) for d in (60, 90)] + [(sx + 35, sy + 70 + d) for d in (60, 90)] +                 [(sx + 35, sy - d) for d in (60, 90)] + [(sx + 70 + d, sy + 35) for d in (60, 90)]
        free_pt = next((p for p in cands if free(p, 30)), None)
        if free_pt is not None:
            st2 = click(free_pt, 'Quad-Only')
            chk('Quad mode: extrude a chain of two boundary edges', st2 == 'edge-extrude'
                and counts(rf.rftarget)[2] == n1[2] + 2 and valid(), (st2, n1, counts(rf.rftarget), rf.overlays.get('error')))
        else:
            rec['steps'].append('     extrude: no free point around the strip (not tested)')
    chk('Quad mode: one click makes a quad', st1 == 'edge-quad' and counts(rf.rftarget)[2] >= n0[2] + 1 and valid())
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    # knife across target faces: a visible target vertex to another one several faces away
    rf.deselect_all()
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    def on_surface(v):
        xy = rf.Point_to_Point2D(rf.rftarget._wrap_bmvert(v).co)
        return xy is not None and rf.raycast_sources_Point2D(xy)[0] is not None
    vis_all = [v.bmelem for v in (rf.accel_vis_verts or []) if v.bmelem.link_faces]
    vis = [v for v in vis_all if on_surface(v)]     # PolyPen inserts only where the mouse hits a source
    rec['steps'].append(f'     visible target verts: {len(vis_all)}, over the source surface: {len(vis)}')
    pair = None
    best = None
    for a in vis:
        for b in vis:
            if b is a or any(f in a.link_faces for f in b.link_faces): continue
            d = (b.co - a.co).length
            if best is None or d > best[0]: best = (d, a, b)       # farthest pair: most faces crossed
    if best: pair = best[1:]
    if pair:
        a, b = pair
        rf.rftarget.bme.verts.index_update()
        knife_idx = (a.index, [v.index for v in vis])          # (undo below rebuilds the BMesh)
        rf.select(rf.rftarget._wrap_bmvert(a))
        n0 = counts(rf.rftarget)
        xy = rf.Point_to_Point2D(maths.Point(bpy.data.objects['gui_target'].matrix_world @ b.co)) if False else rf.Point_to_Point2D(rf.rftarget._wrap_bmvert(b).co)
        st = click(xy, 'Tri/Quad')
        n1 = counts(rf.rftarget)
        path = S.shortest_path(a, b)
        chk('knife from a target vertex across several faces', st == 'vert-edge' and n1[2] >= n0[2] + 2 and valid() and len(path) >= 2,
            (st, n0, n1, f'path {len(path)}'))
        rf.undo_pop()
    else:
        chk('knife pair of visible target vertices', False)

    # HOTFIX 13A Issue 2: knife candidates by screen distance (what the preview shows is what is cut)
    if pair:
        yield from check_polypen_knife_distance(rf, rec, chk, click, valid, *knife_idx, maths, opts)

    while len(rf._undostack._undo) > depth: rf.undo_pop()
    chk('everything undone', counts(rf.rftarget) == n_start, counts(rf.rftarget))
    for k, v in saved.items(): opts[k] = v
    opts.clean(force=True)
    out['ok'] = bool(ok)


def check_polypen_knife_distance(rf, rec, chk, click, valid, ia, vis_idx, maths, opts):
    """
    Selected vertex a; the mouse placed at measured screen distances from a target edge e that is
    several faces away: near (4 px) -> knife to e; between merge and insert distance -> the
    previewed edge is the cut edge; inside a face, farther than the insert distance from every
    edge -> no edge is cut; between two edges -> the closer one; same pixel distances at other
    zoom levels. (Elements are looked up by index after every undo: undo rebuilds the BMesh.)
    """
    import inspect
    from mathutils import Vector
    from mathutils.geometry import intersect_point_line
    tool = next(t for t in rf.rftools if t.name == 'PolyPen')
    dpi = rf.drawing.get_dpi_mult()
    xf = rf.rftarget.xform
    scr = lambda co: Vector(rf.Point_to_Point2D(maths.Point(xf.l2w_point(co))))
    bm = rf.rftarget.bme
    bm.verts.ensure_lookup_table()
    a = bm.verts[ia]
    near_a = set(a.link_faces)
    visset = {bm.verts[i] for i in vis_idx}
    faces = [f for f in bm.faces if a not in f.verts and len(f.verts) == 4
             and not (near_a & {g for v in f.verts for g in v.link_faces}) and all(v in visset for v in f.verts)]
    if not faces:
        chk('knife distance: a quad several faces away from the selected vertex', False)
        return
    f = min(faces, key=lambda f: (f.calc_center_median() - a.co).length)     # the nearest quad not touching a's faces
    fv = [v.index for v in f.verts]                       # quad corners in order
    E1, E2 = (fv[0], fv[1]), (fv[2], fv[3])               # opposite sides
    def resolve():
        bm = rf.rftarget.bme
        bm.verts.ensure_lookup_table()
        return bm, bm.verts[ia], [bm.verts[i].co.copy() for i in E1], [bm.verts[i].co.copy() for i in E2],             sum((bm.verts[i].co for i in fv), Vector()) / 4
    def mid_and_perp(E, center):
        p0, p1 = scr(E[0]), scr(E[1])
        m = (p0 + p1) / 2
        d = (p1 - p0).normalized()
        perp = Vector((-d.y, d.x))
        if perp.dot(scr(center) - m) < 0: perp = -perp          # into the face
        return m, perp
    def on_edge(v, E):
        if v is None: return False
        pt, t = intersect_point_line(v.co, E[0], E[1])
        return -1e-6 <= t <= 1 + 1e-6 and (pt - v.co).length < 1e-4 * max(1.0, (E[1] - E[0]).length)
    def select_a():
        bm, va, *_ = resolve()
        rf.deselect_all()
        rf.select(rf.rftarget._wrap_bmvert(va))
    def run(xy):
        select_a()
        bm, va, c1, c2, _ = resolve()
        before = {v.co.to_tuple(6) for v in bm.verts}
        n0 = counts(rf.rftarget)
        st = click(xy, 'Tri/Quad')
        ins = tool.insert_edge is not None
        hit = rf.actions.hit_pos
        bm = rf.rftarget.bme
        new = [v for v in bm.verts if v.co.to_tuple(6) not in before]
        end = min(new, key=lambda v: (scr(v.co) - Vector(xy)).length) if new else None     # the vertex under the mouse
        n1 = counts(rf.rftarget)
        res = {'state': st, 'cut_e1': on_edge(end, c1), 'cut_e2': on_edge(end, c2), 'faces': n1[2] - n0[2],
               'valid': valid(), 'insert_edge': ins,
               'end_px': round((scr(end.co) - Vector(xy)).length, 1) if end else None,
               'end_off_e1': f'{(intersect_point_line(end.co, *c1)[0] - end.co).length:.2e}' if end else None}
        rf.undo_pop()
        return res
    # frame a and the quad so the quad is large enough on screen for pixel distances to mean something
    r3d = rf.actions.r3d
    view0 = (r3d.view_location.copy(), r3d.view_distance)
    _, va, c1, c2, center = resolve()
    wa, wc = Vector(xf.l2w_point(va.co)), Vector(xf.l2w_point(center))
    r3d.view_location = (wa + wc) / 2
    for _ in range(3):
        redraw_window(rf.actions.window)
        sep = (scr(va.co) - scr(center)).length
        if sep > 1: r3d.view_distance *= sep / (0.4 * rf.actions.region.width)
    redraw_window(rf.actions.window)
    yield 0.2
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    _, _, c1, c2, center = resolve()
    m1, p1 = mid_and_perp(c1, center)
    m2, _ = mid_and_perp(c2, center)
    merge, insert = opts['polypen merge dist'] * dpi, opts['polypen insert dist'] * dpi
    r = run(m1 + p1 * 4 * dpi)
    chk('knife: cursor 4 px from an edge several faces away cuts to that edge', r['cut_e1'] and r['faces'] >= 2 and r['valid'], r)
    between = (merge + insert) / 2
    r = run(m1 + p1 * between)
    chk(f'knife: cursor {between:.0f} px (between merge and insert distance) cuts the previewed edge',
        r['insert_edge'] and r['cut_e1'] and r['valid'], r)
    gap = (m2 - m1).length / 2
    if gap > insert + 2:
        r = run((m1 + m2) / 2)
        chk(f'knife: cursor in a face {gap:.0f} px from its sides cuts no edge',
            not r['cut_e1'] and not r['cut_e2'] and r['faces'] == 0 and r['valid'], r)
    else:
        rec['steps'].append(f'     knife far: faces too small on screen ({gap:.0f} px), not tested')
    # two candidate edges within the insert distance: e1 at 5 px, the quad side at its corner at 12 px
    corner, other = scr(c1[0]), scr(c1[1])
    along = (other - corner).normalized()
    r = run(corner + along * 12 * dpi + p1 * 5 * dpi)
    chk('knife: two edges in reach, the closer one is cut', r['cut_e1'] and r['valid'], r)
    # zoom levels: the candidate distance is in screen pixels (with UI scale), not scene units
    dist0 = r3d.view_distance
    for zoom in (0.6, 1.8):
        r3d.view_distance = dist0 * zoom
        redraw_window(rf.actions.window)
        yield 0.2
        _, _, c1, _, center = resolve()
        m1z, p1z = mid_and_perp(c1, center)
        res = []
        for d in (6 * dpi, insert + 6 * dpi):
            select_a()
            xy = maths.Point2D(m1z + p1z * d)
            rf.actions.mouse = xy
            rf.actions.hit_pos = rf.raycast_sources_Point2D(xy)[0]
            rf._draw_count += 1
            rf.get_accel_visible(force=True)
            tool.gather_selection(); tool.gather_visible()
            inspect.unwrap(type(tool).set_next_state)(tool)
            e = tool.insert_edge
            res.append(e is not None and {v.index for v in mesh_unwrap(e).verts} == set(E1))
        chk(f'knife at zoom x{zoom}: edge is a candidate at 6 px, not at insert distance + 6 px', res == [True, False], res)
    r3d.view_location, r3d.view_distance = view0
    redraw_window(rf.actions.window)
    yield 0.2
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    rf.deselect_all()


def mesh_unwrap(e):
    return getattr(e, 'bmelem', e)


def check_polystrips(rf, rec, out):
    """
    PolyStrips' real stroke handler with synthetic strokes on the source: brush and fixed
    sizing, a corner, segment count and width changes on the selected strip, attachment to a
    boundary edge of the target; quality and mesh integrity after each step; all undone.
    """
    from mathutils import Vector
    maths = sys.modules['retopoflow.addon_common.common.maths']
    opts = sys.modules['retopoflow.config.options'].options
    O = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    ST = sys.modules['retopoflow.retopoflow.rfmesh.strip_ops']
    ok = True
    def chk(label, cond, detail=''):
        nonlocal ok
        ok &= bool(cond)
        rec['steps'].append(f'{"ok  " if cond else "FAIL"} {label}{": " + str(detail) if detail else ""}')
    tool = next(t for t in rf.rftools if t.name == 'PolyStrips')
    rf.select_rftool(tool)
    yield 0.05
    saved = {k: opts[k] for k in ('polystrips size method', 'polystrips fixed width', 'polystrips split angle')}
    depth = len(rf._undostack._undo)
    n_start = counts(rf.rftarget)
    rgn = rf.actions.region
    to_world, to_local, project, normal = tool._ps_space()
    rf._draw_count += 1
    rf.get_accel_visible(force=True)                 # once: the target does not change while searching
    def free(xy, margin=30):
        if rf.raycast_sources_Point2D(maths.Point2D(xy))[0] is None: return False
        v, _ = rf.accel_nearest2D_vert(point=maths.Point2D(xy), max_dist=margin)
        e, _ = rf.accel_nearest2D_edge(point=maths.Point2D(xy), max_dist=margin)
        return v is None and e is None
    def stroke(points2d):
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        w = tool.rfwidgets['brushstroke']
        w.stroke2D = [maths.Point2D(p) for p in points2d]
        before = set(rf.rftarget.bme.faces)
        tool.new_brushstroke()
        rf.dirty()
        return [f for f in rf.rftarget.bme.faces if f not in before]
    def seg(a, b, n=40):
        return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]
    def valid():
        return O.validate(rf.rftarget.bme) == [] and all(len(e.link_faces) <= 2 for e in rf.rftarget.bme.edges)
    def quality(faces):
        return ST.quality(faces, to_world=to_world, normal=normal)
    # a free horizontal run on the source
    # free grid (30 px), then the longest horizontal or vertical run of free cells
    step = 30
    xs, ys = list(range(40, rgn.width - 40, step)), list(range(40, rgn.height - 40, step))
    grid = {(x, y): free((x, y)) for x in xs for y in ys}
    run, best = None, 0
    for y in ys:
        k = 0
        for x in xs:
            k = k + 1 if grid[(x, y)] else 0
            if k > best: best, run = k, ((x - (k - 1) * step, y), (x, y))
    for x in xs:
        k = 0
        for y in ys:
            k = k + 1 if grid[(x, y)] else 0
            if k > best: best, run = k, ((x, y - (k - 1) * step), (x, y))
    rec['steps'].append(f'     free run: {best} cells {run}')
    if run is None or best < 6:
        chk('free area on the source for strokes', False, best)
        out['ok'] = False
        return
    (x0, y0), (x1, y1) = run
    L = min(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5, 240)
    ux, uy = ((x1 - x0), (y1 - y0)); norm = (ux * ux + uy * uy) ** 0.5; ux, uy = ux / norm, uy / norm
    A = (x0, y0); B = (x0 + ux * L, y0 + uy * L)
    tool.rfwidgets['brushstroke'].radius = 12

    # brush sizing, straight stroke
    opts['polystrips size method'] = 'BRUSH'
    faces = stroke(seg(A, B))
    q = quality(faces) if faces else None
    pix = tool._ps_pixel_size(maths.Point2D(A), to_world(faces[0].verts[0].co)) if faces else None
    expect_w = 2 * 12 * rf.drawing.get_dpi_mult() * (pix or 0)
    chk('straight strip (brush size)', faces and valid() and q['flipped'] == 0 and q['width_cv'] < 0.05 and q['spacing_cv'] < 0.1
        and abs(q['width_mean'] - expect_w) < 0.15 * expect_w and q['min_angle'] > 60,
        {k: round(v, 3) for k, v in (q or {}).items()} if q else 'no faces')

    # segment count and width after creation (strip selected after the stroke)
    tool.update_target(force=True)
    n_faces = len(faces) if faces else 0
    tool.change_count(delta=2)
    sel = [f for f in rf.rftarget.bme.faces if f.select]
    q2 = quality(sel) if sel else None
    chk('segment count +2 on the selected strip', q2 and q2['count'] == n_faces + 2 and q2['spacing_cv'] < 0.1 and valid(),
        (n_faces, q2 and q2['count']))
    tool.update_target(force=True)
    w0 = q2['width_mean'] if q2 else 0
    tool.change_width(1.5)
    sel = [f for f in rf.rftarget.bme.faces if f.select]
    q3 = quality(sel) if sel else None
    chk('width x1.5 on the selected strip', q3 and abs(q3['width_mean'] - 1.5 * w0) < 0.05 * w0 and q3['width_cv'] < 0.05 and valid(),
        (round(w0, 4), q3 and round(q3['width_mean'], 4)))
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    # fixed world-space size (in the user's units: RF scales the scene while it runs)
    opts['polystrips size method'] = 'FIXED'
    opts['polystrips fixed width'] = 0.1
    rf.deselect_all()
    faces = stroke(seg(A, B))
    q = quality(faces) if faces else None
    user_w = q['width_mean'] / rf.unit_scaling_factor if q else 0
    chk('fixed world width 0.1', faces and abs(user_w - 0.1) < 0.005 and q['width_cv'] < 0.05 and valid(), round(user_w, 4))
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    # a corner: L-shaped stroke with split angle 60
    opts['polystrips size method'] = 'BRUSH'
    rf.deselect_all()
    rf._draw_count += 1
    rf.get_accel_visible(force=True)                 # the target was replaced by undo
    corner_pts, C, turn = None, None, None
    for f_ in (0.5, 0.65, 0.35, 0.8, 0.2):
        C = (A[0] + ux * L * f_, A[1] + uy * L * f_)
        for leg in (90, 70, 50):
            turn = next(((C[0] - uy * s_ * leg, C[1] + ux * s_ * leg) for s_ in (1, -1)
                         if all(free((C[0] - uy * s_ * d, C[1] + ux * s_ * d), 15) for d in range(15, leg + 1, 15))), None)
            if turn: break
        if turn:
            corner_pts = seg(A if f_ >= 0.5 else B, C, 30)[:-1] + seg(C, turn, 30)
            break
    rec['steps'].append(f'     corner stroke: {C} -> {turn}')
    faces = stroke(corner_pts) if corner_pts else None
    q = quality(faces) if faces else None
    chk('strip around a corner', faces and valid() and q['flipped'] == 0 and q['min_angle'] > 30, {k: round(v, 3) for k, v in (q or {}).items()} if q else 'no faces')
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    # attachment to a visible boundary edge of the target (stroke starts on it, goes outward)
    rf.deselect_all()
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    cands = []
    plane_c = rf.Point_to_Point2D(maths.Point(to_world(sum((v.co for v in rf.rftarget.bme.verts), Vector()) / len(rf.rftarget.bme.verts))))
    for e in (rf.accel_vis_edges or []):
        e = e.bmelem
        if len(e.link_faces) != 1: continue
        m = rf.Point_to_Point2D(maths.Point(to_world((e.verts[0].co + e.verts[1].co) / 2)))
        if m is None or plane_c is None: continue
        d = Vector((m.x - plane_c.x, m.y - plane_c.y))
        if d.length < 1: continue
        d.normalize()
        end = (m.x + d.x * 120, m.y + d.y * 120)
        if rf.raycast_sources_Point2D(maths.Point2D((m.x, m.y)))[0] is None: continue
        if all(rf.raycast_sources_Point2D(maths.Point2D(p))[0] is not None for p in seg((m.x, m.y), end, 6)):
            cands.append((e, (m.x, m.y), end))
    if cands:
        e, a, b = cands[0]
        n0 = counts(rf.rftarget)
        opts['polystrips size method'] = 'SNAPPED'
        faces = stroke(seg(a, b, 30))
        edge_len = (to_world(e.verts[0].co) - to_world(e.verts[1].co)).length if e.is_valid else 0
        q = quality(faces) if faces else None
        chk('strip attached to a boundary edge (snapped width)', faces and e.is_valid and len(e.link_faces) == 2 and valid()
            and abs(q['width_mean'] - edge_len) < 0.2 * edge_len, (n0, counts(rf.rftarget), round(edge_len, 4), q and round(q['width_mean'], 4)))
    else:
        chk('visible target boundary edge over the source', False)
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    chk('everything undone', counts(rf.rftarget) == n_start, counts(rf.rftarget))
    for k, v in saved.items(): opts[k] = v
    opts.clean(force=True)
    out['ok'] = bool(ok)


def check_strokes(rf, rec, out):
    """
    Strokes' real stroke handler with synthetic strokes on the source: edge strip (brush and
    world length spacing), span count after creation, Equals strip and loop count, T strip,
    closed circle, and the same world spacing after zooming out and rotating the view.
    """
    import math
    from mathutils import Vector, Quaternion
    maths = sys.modules['retopoflow.addon_common.common.maths']
    opts = sys.modules['retopoflow.config.options'].options
    O = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    ok = True
    def chk(label, cond, detail=''):
        nonlocal ok
        ok &= bool(cond)
        rec['steps'].append(f'{"ok  " if cond else "FAIL"} {label}{": " + str(detail) if detail else ""}')
    tool = next(t for t in rf.rftools if t.name == 'Strokes')
    rf.select_rftool(tool)
    yield 0.05
    keys = ('strokes span insert mode', 'strokes span length', 'strokes circle', 'strokes extrapolation', 'strokes snap stroke')
    saved = {k: opts[k] for k in keys}
    opts['strokes snap stroke'] = False
    depth = len(rf._undostack._undo)
    n_start = counts(rf.rftarget)
    rgn = rf.actions.region
    r3d = rf.actions.r3d
    view0 = (r3d.view_distance, r3d.view_rotation.copy(), r3d.view_location.copy())
    to_world, to_local, project, normal = tool._sk_space()
    def refresh():
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
    def free(xy, margin=30):
        if rf.raycast_sources_Point2D(maths.Point2D(xy))[0] is None: return False
        v, _ = rf.accel_nearest2D_vert(point=maths.Point2D(xy), max_dist=margin)
        e, _ = rf.accel_nearest2D_edge(point=maths.Point2D(xy), max_dist=margin)
        return v is None and e is None
    def find_run():
        refresh()
        step = 30
        xs, ys = list(range(40, rgn.width - 40, step)), list(range(40, rgn.height - 40, step))
        grid = {(x, y): free((x, y)) for x in xs for y in ys}
        best, run = 0, None
        for y in ys:
            k = 0
            for x in xs:
                k = k + 1 if grid[(x, y)] and grid.get((x, y + step)) and grid.get((x, y + 2 * step)) else 0
                if k > best: best, run = k, ((x - (k - 1) * step, y), (x, y))
        return best, run
    def seg(a, b, n=40):
        return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]
    def stroke(points2d, pre=None):
        refresh()
        w = tool.rfwidgets['brush']
        w.stroke2D = [maths.Point2D(q) for q in points2d]
        tool.connection_pre = (pre,) if pre is not None else None
        tool.connection_post = None
        tool.strip_crosses = None; tool.strip_loops = None
        before_v, before_f = set(rf.rftarget.bme.verts), set(rf.rftarget.bme.faces)
        tool.stroke()
        rf.dirty()
        return ([v for v in rf.rftarget.bme.verts if v not in before_v],
                [f for f in rf.rftarget.bme.faces if f not in before_f])
    def sel_chain():
        es = [e for e in rf.rftarget.bme.edges if e.select]
        vs = {v for e in es for v in e.verts}
        ends = [v for v in vs if sum(1 for e in v.link_edges if e in es) == 1]
        if len(ends) != 2: return None
        order, cur = [ends[0]], ends[0]
        while len(order) < len(vs):
            nxt = next((e.other_vert(cur) for e in cur.link_edges if e in es and e.other_vert(cur) not in order), None)
            if nxt is None: break
            order.append(nxt); cur = nxt
        return order
    def spacing(chain):
        ws = [to_world(v.co) for v in chain]
        d = [(b - a).length for a, b in zip(ws, ws[1:])]
        m = sum(d) / len(d)
        return m, (sum((x - m) ** 2 for x in d) / len(d)) ** 0.5 / m
    def valid():
        bm = rf.rftarget.bme
        return O.validate(bm) == [] and all(len(e.link_faces) <= 2 for e in bm.edges)

    best, run = find_run()
    rec['steps'].append(f'     free run: {best} cells {run}')
    if run is None or best < 6:
        chk('free area on the source for strokes', False, best); out['ok'] = False; return
    (x0, y0), (x1, y1) = run
    A, B = (x0, y0), (min(x1, x0 + 240), y0)
    tool.rfwidgets['brush'].radius = 12

    # edge strip, brush size
    opts['strokes span insert mode'] = 'Brush Size'
    rf.deselect_all()
    nv, _ = stroke(seg(A, B))
    chain = sel_chain()
    m, cv = spacing(chain) if chain else (0, 1)
    on_surface = chain and all((Vector(project(to_world(v.co))) - to_world(v.co)).length < 1e-4 for v in chain)
    chk('edge strip (brush size): even spacing on the surface', chain and cv < 0.05 and on_surface and valid(),
        (len(chain or []), round(m, 4), round(cv, 4)))
    # span count after creation
    n0 = len(chain or [])
    tool.cross_count = n0 + 1                       # n0 - 1 spans -> n0 + 1 spans
    chain2 = sel_chain()
    chk('span count +2 after creation', chain2 and len(chain2) == n0 + 2 and spacing(chain2)[1] < 0.05 and valid(),
        (n0, len(chain2 or [])))

    # Equals strip from that strip, then one more loop
    if chain2:
        dy = 60
        nv, nf = stroke(seg((A[0], A[1] + dy), (B[0], B[1] + dy)))
        n_loops = tool.strip_loops or 0
        chk('Equals strip from the selected edges', nf and len(nf) == (len(chain2) - 1) * n_loops and valid(),
            (len(nf), len(chain2) - 1, n_loops))
        tool.loop_count = n_loops + 1
        nf2 = len(rf.rftarget.bme.faces) - n_start[2]
        chk('loop count +1 after creation', nf2 == (len(chain2) - 1) * (n_loops + 1) and valid(), (nf2,))
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    # T strip: from the middle vertex of a strip, perpendicular to it
    rf.deselect_all()
    opts['strokes span insert mode'] = 'Brush Size'
    stroke(seg(A, B))
    chain = sel_chain()
    if chain:
        mid = chain[len(chain) // 2]
        p = rf.Point_to_Point2D(maths.Point(to_world(mid.co)))
        t_end = (p.x, p.y + 60)
        nv, nf = stroke(seg((p.x, p.y), t_end, 20), pre=rf.rftarget._wrap_bmvert(mid))
        chk('T strip extrudes the whole strip', nf and len(nf) == (len(chain) - 1) * (tool.strip_crosses or 0) and valid(),
            (len(nf), len(chain) - 1, tool.strip_crosses))
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    # closed circle
    rf.deselect_all()
    opts['strokes circle'] = True
    cx, cy, R = (A[0] + B[0]) / 2, A[1] + 30, 28
    ring = [(cx + R * math.cos(2 * math.pi * i / 60), cy + R * math.sin(2 * math.pi * i / 60)) for i in range(61)]
    nv, _ = stroke(ring)
    es = [e for e in rf.rftarget.bme.edges if e.select]
    vs = list({v for e in es for v in e.verts})
    closed = vs and all(sum(1 for e in v.link_edges if e in es) == 2 for v in vs)
    if vs:
        ws = [to_world(v.co) for v in vs]
        c = sum(ws, Vector((0, 0, 0))) / len(ws)
        rs = [(w - c).length for w in ws]
    chk('closed stroke -> circle', closed and len(vs) >= 3 and (max(rs) - min(rs)) < 0.1 * (sum(rs) / len(rs)) and valid(),
        (len(vs), vs and round(max(rs) - min(rs), 4)))
    opts['strokes circle'] = False
    while len(rf._undostack._undo) > depth: rf.undo_pop()

    # world spacing does not depend on drawing distance or view orientation (Length mode)
    opts['strokes span insert mode'] = 'Length'
    opts['strokes span length'] = 0.05
    want = 0.05 * rf.unit_scaling_factor
    results = []
    for label, change in (('as is', None), ('closer', 0.7), ('farther', 1.3), ('rotated view', 'rotate')):
        if isinstance(change, float): r3d.view_distance = view0[0] * change
        if change == 'rotate':
            r3d.view_distance = view0[0]
            r3d.view_rotation = view0[1] @ Quaternion((1, 0, 0), 0.35)
        rf.actions.area.tag_redraw(); yield 0.2
        best, run = find_run()
        if not run or best < 3:
            results.append((label, None)); continue
        (a0, b0), (a1, b1) = run
        rf.deselect_all()
        stroke(seg((a0, b0), (min(a1, a0 + 200), b0)))
        chain = sel_chain()
        results.append((label, spacing(chain) if chain else None))
        while len(rf._undostack._undo) > depth: rf.undo_pop()
    r3d.view_distance, r3d.view_rotation, r3d.view_location = view0
    rf.actions.area.tag_redraw(); yield 0.2
    good = [r for r in results if r[1] is not None]
    chk('same world spacing at other drawing distances and view orientations',
        len(good) == len(results) and all(abs(m - want) < 0.15 * want and cv < 0.1 for _, (m, cv) in good),
        [(l, r and (round(r[0] / rf.unit_scaling_factor, 4), round(r[1], 3))) for l, r in results])

    while len(rf._undostack._undo) > depth: rf.undo_pop()
    chk('everything undone', counts(rf.rftarget) == n_start, counts(rf.rftarget))
    for k, v in saved.items(): opts[k] = v
    opts.clean(force=True)
    out['ok'] = bool(ok)


def check_tool_lifecycle(rf, rec, out):
    """
    Every tool: an operation started and ended through each exit route; afterwards the tool is
    idle, the mesh is what the route promises, and no timer, deferred acceleration structure,
    split visualization or fast update timer is left over.
    """
    ok = True
    def chk(label, cond, detail=''):
        nonlocal ok
        ok &= bool(cond)
        rec['steps'].append(f'{"ok  " if cond else "FAIL"} {label}{": " + str(detail) if detail else ""}')
    base_timers = timers_live()
    routes = ['cancel', 'confirm', 'tool switch', 'quick switch', 'exception', 'reset']
    tested = 0
    for i, tool in enumerate(rf.rftools):
        route = routes[i % len(routes)]
        other = rf.rftools[(i + 1) % len(rf.rftools)]
        rf.select_rftool(tool)
        yield 0.02
        n0 = counts(rf.rftarget)
        state = start_fake_operation(rf, tool, rec, x=3.0 + i)
        if state is None:
            rec['steps'].append(f'     {tool.name}: no operation state to test')
            continue
        tested += 1
        n1 = counts(rf.rftarget)
        operating = tool.is_operating
        timers_during = timers_live()
        # (no event may reach the tool before the route: its state callbacks expect the data
        # of a real drag)
        if route == 'cancel':
            tool.cancel_operation('gui test')
            expect = n0
        elif route == 'confirm':
            tool.confirm_operation('gui test')
            expect = n1
        elif route == 'tool switch':
            rf.select_rftool(other)
            expect = n0
        elif route == 'quick switch':
            rf.quick_select_rftool(other)
            expect = n0
        elif route == 'exception':
            raise_in_state(tool, state)
            expect = n0                             # failed operation undone
        else:                                       # 'reset' (undo/redo or re-selecting the tool)
            rf.reset_rftool()
            expect = n1
        yield 0.02
        draw = rf.rftarget_draw
        clean = (not tool.is_operating and tool.lifecycle.live('operation') == 0 and timers_live() == base_timers
                 and not rf.accel_defer_recomputing and not getattr(draw, 'split', None)
                 and not rf.fast_update_timer.running)
        chk(f'{tool.name}: {state} ended by {route}', operating and clean and counts(rf.rftarget) == expect,
            f'mesh {n0}->{n1}->{counts(rf.rftarget)} (expect {expect}), timers {base_timers}/{timers_during}/{timers_live()}, '
            f'log {[e for e, _ in tool.lifecycle.log[-3:]]}')
        if route == 'quick switch': rf.quick_restore_rftool()
        if counts(rf.rftarget) != n0:
            rf.undo_pop()                           # leave the mesh as it was for the next tool
    chk('every tool tested', tested == len(rf.rftools), f'{tested}/{len(rf.rftools)}')
    # RF's own transform operation (G/R/S) is cancelled at session end too
    rf._rf_idle_undo_depth = rf._undo_depth()
    # session guard detection (target removed is not done for real: it would change the scene)
    g = rf._guard
    saved = g['target name']
    g['target name'] = '__removed__'
    chk('guard detects a removed target', rf.check_session_context() == 'target removed')
    g['target name'] = saved
    chk('guard quiet in a normal session', rf.check_session_context() is None)
    # leave an operation running: the session end must cancel it
    tool = next(t for t in rf.rftools if t._fsm.is_state('move'))
    rf.select_rftool(tool)
    out['running op'] = (tool.name, start_fake_operation(rf, tool, rec, x=9.0))
    out['running timers'] = timers_live()
    rec['steps'].append(f'left {out["running op"]} running for session end ({out["running timers"]} timers)')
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
