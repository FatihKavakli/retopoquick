"""G: native UI phases 1 and 2, in real Blender: Edit Mode toolbar tools, Properties > Tool panels,
no in-viewport windows / Blender lock during the session.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_ui.py -- --out tests/_out/gui_native_ui.json

The toolbar is driven the way Blender's own toolbar button does it (wm.tool_set_by_id); the
panels are drawn into a recording layout (their real draw functions, the real properties).
Writes JSON; exits.
"""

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

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_ui.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}
SEVEN = ['retopoquick.draw', 'retopoquick.build', 'retopoquick.trace', 'retopoquick.contour', 'retopoquick.patch', 'retopoquick.sculpt', 'retopoquick.relax']


def M(name): return sys.modules[name]
def N(): return M('retopoflow.retopoflow.native_ui')
def RF(): return M('retopoflow.retopoflow.retopoflow').RetopoFlow


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


class Layout:
    '''Records what a panel draws (labels, properties, operators).'''
    def __init__(self, log): self.log = log; self.active = True
    def row(self, **kw): return self
    def column(self, **kw): return self
    def box(self): return self
    def split(self, **kw): return self
    def grid_flow(self, **kw): return self
    def separator(self, **kw): pass
    def label(self, text='', **kw): self.log.append(('label', text))
    def prop(self, data, prop, **kw): self.log.append(('prop', prop, kw.get('text'))); getattr(data, prop)
    def operator(self, idname, **kw): self.log.append(('op', idname)); return type('P', (), {})()
    def operator_menu_enum(self, idname, prop, **kw): self.log.append(('enum', idname))
    def menu(self, *a, **kw): pass


def draw_panel(cls):
    log = []
    fake = type('PanelSelf', (), {'layout': Layout(log)})()
    cls.draw(fake, bpy.context)
    return log


def scene(with_source=True):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    if with_source:
        bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=30, y_segments=30, size=4.0)
        me = bpy.data.meshes.new('nu_source'); bm.to_mesh(me); bm.free()
        bpy.context.scene.collection.objects.link(bpy.data.objects.new('nu_source', me))
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=3, y_segments=3, size=1.0)
    for v in bm.verts: v.co.z = 0.01
    me = bpy.data.meshes.new('nu_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('nu_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    return tgt


def wait(cond, timeout=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout: yield 0.1


def session_ready(): return RF().instance is not None and getattr(RF().instance, 'loading_done', False)


def clean_session_ui():
    rf = RF().instance
    for e in list(rf.document.body.children):
        if 'alertdialog' in str(e) or 'id="helpsystem"' in str(e): rf.document.body.delete_child(e)


def start_session(tool):
    """The session with this tool, started like the menu / shortcut does (the toolbar tools are native)."""
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    op = getattr(bpy.ops.cgcookie, f'retopoflow_{tool.lower()}')
    with bpy.context.temp_override(window=win, area=area, region=region):
        op('INVOKE_DEFAULT')
    yield from wait(session_ready)


def end_session():
    if RF().instance: RF().instance.done(cancel=True)
    yield from wait(lambda: RF().instance is None, 30)
    yield 0.5


def hole_scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=30, y_segments=30, size=4.0)
    me = bpy.data.meshes.new('nu_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nu_source', me))
    bm = bmesh.new()
    n, sz = 6, 0.5
    vs = [[bm.verts.new((-1.5 + i * sz, -1.5 + j * sz, 0.01)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if not (2 <= i < 4 and 2 <= j < 4): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    me = bpy.data.meshes.new('nu_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('nu_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')


def phase2():
    hole_scene()
    yield 0.5
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    tools_w0 = next(r for r in area.regions if r.type == 'TOOLS').width
    yield from start_session('Tweak')
    rf = RF().instance
    if rf is None:
        record('phase 2: session started', False, {}); return
    clean_session_ui()
    yield 0.3
    ids = ('maindialog', 'tinydialog', 'optionsdialog', 'optionsdialog-minimized', 'geometrydialog', 'geometrydialog-minimized')
    found = [i for i in ids if rf.document.body.getElementById(i) is not None]
    record('during the session: no in-viewport windows (tool buttons, options, geometry), no darkened Blender areas',
           not found and rf.ui_main is None and not hasattr(rf, '_region_darkened'), {'found': found})
    tools_w = next(r for r in area.regions if r.type == 'TOOLS').width
    record('the Blender toolbar region stays (not hidden by the session)', tools_w0 > 1 and tools_w > 1, {'toolbar width before / during': [tools_w0, tools_w]})
    # events over another area go to Blender; over the view to the session
    props = next((a for a in win.screen.areas if a.type == 'PROPERTIES'), None)
    view = next(r for r in area.regions if r.type == 'WINDOW')
    win.event_simulate('MOUSEMOVE', 'NOTHING', x=view.x + view.width // 3, y=view.y + view.height // 3)
    yield 0.3
    m0 = rf.actions.mouse
    if props is not None:
        win.event_simulate('MOUSEMOVE', 'NOTHING', x=props.x + props.width // 2, y=props.y + props.height // 2)
        yield 0.3
    m1 = rf.actions.mouse
    win.event_simulate('MOUSEMOVE', 'NOTHING', x=view.x + view.width // 2, y=view.y + view.height // 2)
    yield 0.3
    m2 = rf.actions.mouse
    record('mouse events over the Properties editor are passed to Blender; over the view the session gets them',
           props is not None and m1 == m0 and m2 is not None and m2 != m1, {'mouse before / over Properties / over view': [str(m0), str(m1), str(m2)]})
    # the panel switches the session's tool
    ov = {'window': win, 'area': area, 'region': view}
    with bpy.context.temp_override(**ov):
        bpy.ops.retopoquick.session_tool(tool='Patches')
    yield 0.3
    record('Properties > RetopoQuick tool row switches the session tool (Patch)', rf.rftool.name == 'Patches', {'tool': rf.rftool.label})
    # Patch session values from the panel: strategy, density; Create Patch
    tool = rf.rftool
    T = rf.rftarget
    mesh_ops = M('retopoflow.retopoflow.rfmesh.mesh_ops')
    loops = mesh_ops.boundary_loops([e for e in T.bme.edges if len(e.link_faces) == 1])
    outer = min(T.bme.verts, key=lambda v: v.co.x + v.co.y)
    edges = []
    for vs, closed in loops:
        if not closed or outer in vs: continue
        edges += [e for a, b in zip(vs, vs[1:] + vs[:1]) for e in a.link_edges if e.other_vert(a) is b]
    rf.deselect_all(); rf.select([T._wrap_bmedge(e) for e in edges], supparts=False, only=False)
    rf.get_accel_visible(force=True); tool.update()
    yield 0.3
    s = bpy.context.window_manager.retopoquick
    n = len(tool.ps_solutions)
    sol0 = tool.ps_params['solution']
    s.s_Patches_var_solution = (sol0 + 1) % max(1, n)
    sol1 = tool.ps_params['solution']
    s.s_Patches_var_rings = 1
    rings = tool.ps_params['rings']
    f0 = len(T.bme.faces)
    with bpy.context.temp_override(**ov):
        bpy.ops.retopoquick.session_action(tool='Patches', method='fill_patch')
    yield 0.3
    f1 = len(rf.rftarget.bme.faces)
    record('Patch in Properties during the session: Strategy and Density (rings) are the tool values; Create Patch makes the patch',
           n >= 1 and (n == 1 or sol1 != sol0) and rings == 1 and f1 > f0, {'strategies': n, 'solution': [sol0, sol1], 'rings': rings, 'faces': [f0, f1]})
    # symmetry through the session
    x0 = rf.rftarget.mirror_mod.x
    with bpy.context.temp_override(**ov):
        bpy.ops.retopoquick.session_symmetry(axis='x')
    x1 = rf.rftarget.mirror_mod.x
    log = draw_panel(N().VIEW3D_PT_retopoquick_symmetry)
    record('Symmetry in Properties during the session toggles the session symmetry (X)', x1 != x0 and any(e[0] == 'op' for e in log), {'x': [x0, x1]})
    # Advanced: the former options window
    adv = N().ADVANCED_CONTROLS
    opts = M('retopoflow.config.options').options
    d0 = opts['snap dist']
    s.o_snap_dist = d0 + 3
    ok = opts['snap dist'] == d0 + 3
    s.o_snap_dist = d0
    keys = {c[2] for c in adv}
    record('Advanced: the former options window settings, by section (not the ones only the removed windows used)',
           len(adv) >= 60 and ok and 'hide header panel' not in keys and 'show tooltips' not in keys, {'settings': len(adv)})
    yield from end_session()


def phase3a():
    # phase 3a: the session edits Blender's own edit mesh; the target stays in Edit Mode
    hole_scene()
    tgt = bpy.data.objects['nu_target']
    bpy.context.tool_settings.mesh_select_mode = (True, False, False)
    yield 0.5
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    view = next(r for r in area.regions if r.type == 'WINDOW')
    ov = {'window': win, 'area': area, 'region': view}
    yield from start_session('Tweak')
    rf = RF().instance
    if rf is None:
        record('phase 3a: session started', False, {}); return
    clean_session_ui()
    yield 0.5
    T = rf.rftarget
    ebm = bmesh.from_edit_mesh(tgt.data)
    record('3a: during the session the target stays in Edit Mode and the session edits its edit mesh (no copy)',
           tgt.mode == 'EDIT' and bpy.context.mode == 'EDIT_MESH' and getattr(T, 'edit_backed', False)
           and len(ebm.faces) == len(T.bme.faces) and 'RetopoFlow_Rotate' not in bpy.data.objects,
           {'mode': tgt.mode, 'context': bpy.context.mode, 'edit backed': getattr(T, 'edit_backed', None)})
    # session -> toolbar
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'Contours'))
    yield from wait(lambda: N().active_tool_idname() == 'retopoquick.contour', 5)
    record('3a: switching the tool in the session moves the toolbar with it (Contour)', N().active_tool_idname() == 'retopoquick.contour', {'toolbar': N().active_tool_idname()})
    with bpy.context.temp_override(**ov):
        bpy.ops.retopoquick.session_tool(tool='Patches')
    yield 0.3
    # an edit in the session is in Blender's edit mesh; undo restores it there
    tool = rf.rftool
    T = rf.rftarget
    mesh_ops = M('retopoflow.retopoflow.rfmesh.mesh_ops')
    loops = mesh_ops.boundary_loops([e for e in T.bme.edges if len(e.link_faces) == 1])
    outer = min(T.bme.verts, key=lambda v: v.co.x + v.co.y)
    edges = []
    for vs, closed in loops:
        if not closed or outer in vs: continue
        edges += [e for a, b in zip(vs, vs[1:] + vs[:1]) for e in a.link_edges if e.other_vert(a) is b]
    rf.deselect_all(); rf.select([T._wrap_bmedge(e) for e in edges], supparts=False, only=False)
    rf.get_accel_visible(force=True); tool.update()
    yield 0.3
    f0 = len(bmesh.from_edit_mesh(tgt.data).faces)
    with bpy.context.temp_override(**ov):
        bpy.ops.retopoquick.session_action(tool='Patches', method='fill_patch')
    yield 0.5
    f1 = len(bmesh.from_edit_mesh(tgt.data).faces)
    record('3a: Create Patch in the session adds the faces to the edit mesh itself', f1 > f0, {'edit mesh faces': [f0, f1]})
    rf.undo_pop()
    yield 0.5
    f2 = len(bmesh.from_edit_mesh(tgt.data).faces)
    ok_undo = f2 == f0
    record('3a: undo in the session takes the faces out of the edit mesh again', ok_undo and getattr(rf.rftarget, 'edit_backed', False), {'edit mesh faces': f2})
    rf.redo_pop()
    yield 0.5
    f3 = len(bmesh.from_edit_mesh(tgt.data).faces)
    record('3a: redo puts them back', f3 == f1, {'edit mesh faces': f3})
    # end: still in Edit Mode, the patch is in the mesh, the user's select mode is back, no pin layer added
    rf.done()
    yield from wait(lambda: RF().instance is None, 30)
    yield 0.5
    bm = bmesh.from_edit_mesh(tgt.data)
    record('3a: after the session the target is still in Edit Mode with the result, the select mode is the one the user had (vertex), no pin layer was added',
           tgt.mode == 'EDIT' and len(bm.faces) == f1 and tuple(bpy.context.tool_settings.mesh_select_mode) == (True, False, False)
           and bm.verts.layers.int.get('pin') is None,
           {'mode': tgt.mode, 'faces': len(bm.faces), 'select mode': tuple(bpy.context.tool_settings.mesh_select_mode),
            'pin layer': bm.verts.layers.int.get('pin') is not None})
    N().set_active_tool('builtin.select_box'); yield 0.5


def phase3b():
    hole_scene()
    tgt = bpy.data.objects['nu_target']
    yield 0.5
    yield from start_session('Tweak')
    rf = RF().instance
    if rf is None:
        record('phase 3b: session started', False, {}); return
    clean_session_ui()
    yield 0.3
    f0 = len(bmesh.from_edit_mesh(tgt.data).faces)
    N().set_active_tool('retopoquick.draw')
    yield from wait(lambda: RF().instance is None, 15)
    yield 1.0
    record('3b: choosing Draw during a session ends the session (its work kept, still in Edit Mode); Draw stays the tool, natively',
           RF().instance is None and N().active_tool_idname() == 'retopoquick.draw' and tgt.mode == 'EDIT'
           and len(bmesh.from_edit_mesh(tgt.data).faces) == f0,
           {'session': RF().instance is not None, 'toolbar': N().active_tool_idname(), 'mode': tgt.mode})
    N().set_active_tool('builtin.select_box'); yield 0.5


def driver():
    # --- toolbar
    from bl_ui.space_toolsystem_common import ToolSelectPanelHelper
    cls = ToolSelectPanelHelper._tool_class_from_space_type('VIEW_3D')
    flat = []
    def walk(items):
        for t in items:
            if t is None: continue
            if hasattr(t, 'idname'): flat.append(t.idname)              # (ToolDef is a namedtuple)
            elif isinstance(t, (tuple, list)): walk(t)
    walk(cls._tools['EDIT_MESH'])
    ours = [i for i in flat if i.startswith('retopoquick.')]
    labels = [N().TOOL_CLASSES[k].bl_label for k in range(len(N().TOOL_CLASSES))]
    record('Edit Mode toolbar: exactly the seven RetopoQuick tools, in order (no Cut, Loop, Symmetry, Smart Fill, Repair, Curve tools)',
           ours == SEVEN and labels == ['Draw', 'Build', 'Trace', 'Contour', 'Patch', 'Sculpt', 'Relax'], {'tools': ours, 'labels': labels})

    # --- choosing a tool starts the session with it; choosing another switches it
    tgt = scene()
    yield 0.5
    N().set_active_tool('retopoquick.patch')
    yield 1.0
    record('choosing Patch in the toolbar starts no session (every RetopoQuick tool is native)', RF().instance is None
           and N().active_tool_idname() == 'retopoquick.patch', {'session': RF().instance is not None})
    yield from start_session('Patches')
    rf = RF().instance
    if rf: clean_session_ui()
    record('the session operator (menu / shortcut) starts RetopoQuick with Patch', rf is not None and rf.rftool.name == 'Patches', {'tool': rf.rftool.label if rf else None})
    if not rf: return
    # --- panels: Active Tool follows the tool, only its real settings
    per_tool = {}
    for idname, name, _ in N().TOOLS:
        rf.select_rftool(next(t for t in rf.rftools if t.name == name))      # (the session's own switch)
        yield 0.1
        log = draw_panel(N().VIEW3D_PT_retopoquick_tool)
        props = [x[1] for x in log if x[0] == 'prop' and x[1].startswith('o_')]     # (option settings; s_*: session values)
        want = [N().prop_name(c[2]) for c in N().CONTROLS[name]]
        per_tool[name] = (log[0][1] if log else None, len(props), props == want)
    record('Active Tool panel: follows the session tool and shows exactly its settings (generated from its own options panel), for all seven',
           all(lbl == M('retopoflow.config.identity').tool_label(n) and same for n, (lbl, cnt, same) in per_tool.items()),
           {n: v[:2] for n, v in per_tool.items()})
    # a setting changed in the panel is the tool's setting
    s = bpy.context.window_manager.retopoquick
    opts = M('retopoflow.config.options').options
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'Tweak'))
    yield 0.3
    s.o_tweak_radius = 77
    s.o_tweak_brush_mode = 'PINCH'
    yield 0.3
    w = rf.rftool.rfwidgets.get('brush') if hasattr(rf.rftool, 'rfwidgets') else None
    radius = getattr(w, 'radius', None) if w else None
    record('Sculpt: Radius and Brush Type changed in Properties are what the brush uses (the same options)',
           opts['tweak radius'] == 77 and opts['tweak brush mode'] == 'PINCH' and (radius is None or round(radius) == 77),
           {'option radius': opts['tweak radius'], 'brush radius': radius, 'mode': opts['tweak brush mode']})
    s.o_tweak_radius = 50; s.o_tweak_brush_mode = 'GRAB'
    errors = []
    for P in N().PANELS:
        try: draw_panel(P)
        except Exception as e: errors.append(f'{P.__name__}: {e}')
    record('all RetopoQuick panels draw during a session', not errors, {'errors': errors})

    # --- the session ends: toolbar back to Select Box, nothing restarts, nothing left running
    yield from end_session()
    yield 1.0
    record('ending the session gives the toolbar back the tool it had before (Patch, native); nothing starts again by itself',
           RF().instance is None and N().active_tool_idname() == 'retopoquick.patch', {'toolbar': N().active_tool_idname()})

    # --- outside a session: Symmetry, Smart Fill, Repair / Topology Health, Advanced
    errors = []
    logs = {}
    for P in N().PANELS:
        try: logs[P.__name__] = draw_panel(P)
        except Exception as e: errors.append(f'{P.__name__}: {e}')
    ob = bpy.context.edit_object
    sym_ops = [x for x in logs.get('VIEW3D_PT_retopoquick_symmetry', []) if x[0] == 'op']
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    with bpy.context.temp_override(window=win, area=area):
        r = bpy.ops.retopoquick.symmetry_add()
    mod = next((m for m in ob.modifiers if m.type == 'MIRROR'), None)
    after = draw_panel(N().VIEW3D_PT_retopoquick_symmetry)
    record('Symmetry: no mirror -> "Add Symmetry" makes the Mirror modifier (X, clipping); then its X / Y / Z, clipping, merge are shown (the modifier itself)',
           sym_ops and 'FINISHED' in r and mod is not None and tuple(mod.use_axis) == (True, False, False) and mod.use_clip
           and ('prop', 'use_axis', 'X') in after and ('prop', 'use_clip', 'Clipping') in after, {'errors': errors})
    rep = logs.get('VIEW3D_PT_retopoquick_repair', [])
    record('Repair and Topology Health: the existing Analyze / Repair operators are there outside a session',
           ('op', 'cgcookie.retopoflow_helper_cleanup_analyze') in rep and any(x[0] == 'enum' for x in rep), {'entries': rep[:4]})
    s.o_regional_fill = False
    sf = opts['regional fill']
    s.o_regional_fill = True
    record('Smart Fill: the Properties toggle is the Smart Fill option', sf is False and opts['regional fill'] is True and not errors, {})
    with bpy.context.temp_override(window=win, area=area):
        bpy.ops.ed.undo()
    yield 0.3
    ob = bpy.context.edit_object
    record('Undo removes the added symmetry', ob is not None and not any(m.type == 'MIRROR' for m in ob.modifiers), {})

    # --- Edit Mode -> Object Mode -> Edit Mode: nothing stale, the toolbar starts it again
    bpy.ops.object.mode_set(mode='OBJECT'); yield 0.3
    bpy.ops.object.mode_set(mode='EDIT'); yield 1.0
    stale = RF().instance is not None
    yield from start_session('Tweak')
    rf = RF().instance
    record('Edit -> Object -> Edit: no session left or started by itself; the session operator starts it again (Sculpt)',
           not stale and rf is not None and rf.rftool.name == 'Tweak', {'tool': rf.rftool.label if rf else None})
    if rf: clean_session_ui()
    yield from end_session()

    # --- cannot start (no source): no repeated attempts, a status message
    scene(with_source=False)
    yield 0.5
    N().set_active_tool('retopoquick.sculpt')
    yield 1.0
    NC = M('retopoflow.retopoflow.native_core')
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        rq = NC.RQNative.get(bpy.context, 'Tweak')
    record('no surface to snap to: no session and no native tool context (the tool does nothing there), the tool stays selected',
           RF().instance is None and rq is None and N().active_tool_idname() == 'retopoquick.sculpt', {})
    N().set_active_tool('builtin.select_box'); yield 0.5

    # --- Add > Mesh > RetopoQuick: the session starts with Draw and the toolbar shows Draw
    tgt = scene()
    bpy.ops.object.mode_set(mode='OBJECT')
    src = bpy.data.objects['nu_source']
    for o in bpy.context.view_layer.objects: o.select_set(False)
    src.select_set(True); bpy.context.view_layer.objects.active = src
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow_add_mesh('INVOKE_DEFAULT')
    yield 1.0
    record('Add > Mesh > RetopoQuick: Draw is the active tool, natively (no session)', RF().instance is None
           and N().active_tool_idname() == 'retopoquick.draw', {'toolbar': N().active_tool_idname(), 'session': RF().instance is not None})
    yield from phase2()
    yield from phase3a()
    yield from phase3b()


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            o = M('retopoflow.config.options').options
            o['welcome'] = False; o['source filter mode'] = 'ALL'
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('NU_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
