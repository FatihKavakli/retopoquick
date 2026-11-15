"""G: native UI in real Blender: Edit Mode toolbar tools (native, phase 3c: no session), Properties >
Tool > RetopoQuick panels (they follow the toolbar tool and the native tool context).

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
def N(): return M('retopoquick.ui.interface')
def NC(): return M('retopoquick.core.context')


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
    def menu(self, menu, **kw): self.log.append(('menu', menu))
    def template_list(self, ui, list_id, data, prop, adata, aprop, **kw): self.log.append(('list', prop, aprop)); getattr(data, prop); getattr(adata, aprop)
    def panel(self, idname, default_closed=False): self.log.append(('panel', idname, default_closed)); return self, self


def draw_panel(cls, part='draw'):
    log = []
    fake = type('PanelSelf', (), {'layout': Layout(log)})()
    getattr(cls, part)(fake, bpy.context)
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
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    with bpy.context.temp_override(window=win, area=area):
        bpy.ops.ed.undo_push(message='test scene')         # (Ctrl Z is Blender's undo: it stops here)
    return tgt


def wait(cond, timeout=60):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout: yield 0.1


def no_session():
    """(phase 3c) The modal session is gone: its module and operator do not exist."""
    return not any(m.endswith('.retopoflow') for m in sys.modules if m.startswith('retopoquick')) and not hasattr(bpy.types, 'CGCOOKIE_OT_retopoflow')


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


def phase_advanced():
    # Advanced: the former options window
    s = bpy.context.window_manager.retopoquick
    adv = N().ADVANCED_CONTROLS
    opts = M('retopoquick.config.options').options
    d0 = opts['snap dist']
    s.o_snap_dist = d0 + 3
    ok = opts['snap dist'] == d0 + 3
    s.o_snap_dist = d0
    keys = {c[2] for c in adv}
    record('Advanced: the former options window settings, by section (not the ones only the removed windows used)',
           len(adv) >= 60 and ok and 'hide header panel' not in keys and 'show tooltips' not in keys, {'settings': len(adv)})
    yield 0.1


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

    # --- choosing a tool: a native tool (no session exists)
    tgt = scene()
    yield 0.5
    N().set_active_tool('retopoquick.patch')
    yield 1.0
    record('choosing Patch in the toolbar: a native tool; the session (its module, its operator) does not exist any more',
           no_session() and N().active_tool_idname() == 'retopoquick.patch', {})
    from tests.gui import native_session
    rf = native_session.start('Patches')
    record('the native tool context starts for the edit object (Patch)', rf is not None and rf.rftool.name == 'Patches', {'tool': rf.rftool.label if rf else None})
    if not rf: return
    # --- panels: Active Tool follows the toolbar tool, only its real settings
    per_tool = {}
    for idname, name, _ in N().TOOLS:
        rf.select_rftool(next(t for t in rf.rftools if t.name == name))
        N().set_active_tool(idname)                      # (the panel follows the toolbar tool; the test holds the context)
        yield 0.1
        log = draw_panel(N().VIEW3D_PT_retopoquick_tool)
        props = [x[1] for x in log if x[0] == 'prop' and x[1].startswith('o_')]     # (option settings; s_*: session values)
        want = [N().prop_name(c[2]) for c in N().sidebar_controls(name)]   # (the header ones are above it)
        head = draw_panel(N().VIEW3D_PT_retopoquick_tool, 'draw_header')         # (the tool's name is the panel title)
        per_tool[name] = (head[0][1] if head else None, len(props), props == want)
    record('Active Tool panel: follows the toolbar tool and shows exactly its settings (generated from its own options panel) except the header ones, for all seven',
           all(lbl == M('retopoquick.config.identity').tool_label(n) and same for n, (lbl, cnt, same) in per_tool.items()),
           {n: v[:2] for n, v in per_tool.items()})
    # a setting changed in the panel is the tool's setting
    s = bpy.context.window_manager.retopoquick
    opts = M('retopoquick.config.options').options
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'Tweak'))
    N().set_active_tool('retopoquick.sculpt')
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
    record('all RetopoQuick panels draw with the native tool context', not errors, {'errors': errors})

    # --- less clutter: the header, the sections, the preset list, the Selection menu, Smart Fill in the main panel
    hdr = {}
    for idname, name, _ in N().TOOLS:
        log = []
        N().draw_header_settings(name, bpy.context, Layout(log))
        hdr[name] = [x[1] for x in log if x[0] == 'prop']
    record('tool header: each tool shows its main settings there (and they are its sidebar settings too)',
           all(hdr[n] == [N().prop_name(k) for k in N().HEADER[n]] and set(hdr[n]) <= {N().prop_name(c[2]) for c in N().CONTROLS[n]}
               for n in hdr), hdr)
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'Relax'))
    N().set_active_tool('retopoquick.relax')
    yield 0.1
    log = draw_panel(N().VIEW3D_PT_retopoquick_tool)
    panels = [x for x in log if x[0] == 'panel']
    uses = [x for x in log if x == ('op', 'retopoquick.tool_action')]
    head = draw_panel(N().VIEW3D_PT_retopoquick_tool, 'draw_header_preset')
    record('Relax sidebar: Presets first (open, a list), then its settings in closed sections (Masking, Algorithm with its Reset / Disable All); Selection is a menu in the panel header',
           [p[1].rsplit('_', 1)[-1] for p in panels] == ['presets', 'masking', 'algorithm']
           and [p[2] for p in panels] == [False, True, True]
           and ('list', 'relax_presets', 'relax_preset_index') in log and len(uses) == 2
           and ('menu', 'RETOPOQUICK_MT_selection') in head,
           {'panels': panels, 'tool actions': len(uses), 'header': head})
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'PolyPen'))
    N().set_active_tool('retopoquick.draw')
    yield 0.1
    log = draw_panel(N().VIEW3D_PT_retopoquick_tool)
    record('Draw sidebar (few settings): shown all at once, no sections, no presets', not any(x[0] in ('panel', 'list') for x in log), {})
    sel = draw_panel(N().RETOPOQUICK_MT_selection)
    record('Selection menu: the mesh actions',
           len(sel) == len(NC().ACTIONS) and all(x == ('op', 'retopoquick.mesh_action') for x in sel), {'entries': len(sel)})

    # --- brush presets: a list the user grows, names, orders; click uses one
    P = M('retopoquick.config.brush_presets')
    s0 = list(opts['relax presets'])
    opts['relax presets'] = []
    wm = bpy.context.window_manager
    st = wm.retopoquick
    def op(action, index=-1): return bpy.ops.retopoquick.preset(tool='Relax', action=action, index=index)
    opts['relax radius'], opts['relax strength'], opts['relax falloff'] = 40, 0.3, 2.0
    op('ADD')
    opts['relax radius'] = 120
    op('ADD')
    items = st.relax_presets
    items[0].name = 'Small'                                              # (double-click rename in the list)
    names = [p['name'] for p in opts['relax presets']]
    st.relax_preset_index = 0                                            # (a click in the list uses it)
    used = (opts['relax radius'], opts['relax strength'], opts['relax falloff'])
    opts['relax radius'] = 77
    op('SAVE', 1)
    saved = opts['relax presets'][1]['radius']
    op('UP', 1)
    moved = [p['name'] for p in opts['relax presets']]
    N().set_active_tool('retopoquick.relax')                              # (the header menu is the active tool's)
    hm = draw_panel(M('retopoquick.ui.presets').RETOPOQUICK_MT_presets)
    op('REMOVE', 0)
    left = [p['name'] for p in opts['relax presets']]
    record('presets: + adds the current brush (named Preset N), double-click renames, a click uses it, Save stores the brush, Up moves, - deletes; the list items follow',
           names == ['Small', 'Preset 2'] and used == (40, 0.3, 2.0) and saved == 77 and moved == ['Preset 2', 'Small']
           and left == ['Small'] and len(st.relax_presets) == 1 and len(hm) == 3,
           {'names': names, 'used': used, 'saved': saved, 'moved': moved, 'left': left, 'header menu': hm})
    db = {'tweak preset 2 name': 'Fine', 'tweak preset 2 radius': 12, 'relax presets': [{'name': 'kept'}]}
    M('retopoquick.config.options')._migrate_presets(db)
    record('presets: the old fixed presets the user changed become list entries once (unchanged ones are not added)',
           db['tweak presets'] == [{'name': 'Fine', 'radius': 12, 'strength': 0.5, 'falloff': 1.5}] and db['relax presets'] == [{'name': 'kept'}], db)
    opts['relax presets'] = s0
    P.reset_brush('Relax')
    M('retopoquick.ui.presets').sync()
    main = draw_panel(N().VIEW3D_PT_retopoquick)
    record('Smart Fill: its toggle is in the main RetopoQuick panel (no panel of its own)',
           ('prop', 'o_regional_fill', 'Smart Fill') in main and not hasattr(N(), 'VIEW3D_PT_retopoquick_smartfill'), {})

    native_session.end(rf)
    N().set_active_tool('builtin.select_box')
    yield 0.5
    record('another toolbar tool: the native tool context is freed (nothing left running)', NC().RQToolContext.instance is None, {})

    # --- Symmetry, Smart Fill (main panel), Repair / Topology Health, Advanced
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
        bpy.ops.ed.undo_push(message='before symmetry')     # (a step to undo back to)
        pre = (bpy.context.edit_object.name if bpy.context.edit_object else None, bpy.context.object.mode if bpy.context.object else None)
        r = bpy.ops.retopoquick.symmetry_add()
    mod = next((m for m in ob.modifiers if m.type == 'MIRROR'), None)
    after = draw_panel(N().VIEW3D_PT_retopoquick_symmetry)
    record('Symmetry: no mirror -> "Add Symmetry" makes the Mirror modifier (X, clipping); then its X / Y / Z, clipping, merge are shown (the modifier itself)',
           sym_ops and 'FINISHED' in r and mod is not None and tuple(mod.use_axis) == (True, False, False) and mod.use_clip
           and ('prop', 'use_axis', 'X') in after and ('prop', 'use_clip', 'Clipping') in after, {'errors': errors})
    rep = logs.get('VIEW3D_PT_retopoquick_repair', [])
    record('Repair and Topology Health: the existing Analyze / Repair operators are there',
           ('op', 'retopoquick.helper_cleanup_analyze') in rep and any(x[0] == 'enum' for x in rep), {'entries': rep[:4]})
    s.o_regional_fill = False
    sf = opts['regional fill']
    s.o_regional_fill = True
    record('Smart Fill: the Properties toggle is the Smart Fill option', sf is False and opts['regional fill'] is True and not errors, {})
    with bpy.context.temp_override(window=win, area=area):
        bpy.ops.ed.undo()
    yield 0.3
    ob = bpy.context.edit_object
    # (Edit Mode undo is the mesh's: like Blender's own Add Modifier in Edit Mode, the modifier stays;
    #  the undo stays in the edit session, nothing else is lost)
    record('Undo after Add Symmetry in Edit Mode: as the Blender Add Modifier there (the modifier stays, Edit Mode undo is the mesh); the edit object and the scene stay',
           ob is not None and ob.name == pre[0] and ob.mode == 'EDIT' and any(m.type == 'MIRROR' for m in ob.modifiers),
           {'mode': getattr(ob, 'mode', None), 'mods': [m.type for m in ob.modifiers] if ob else None})
    if ob is not None:
        for m in [m for m in ob.modifiers if m.type == 'MIRROR']: ob.modifiers.remove(m)

    # --- Edit Mode -> Object Mode -> Edit Mode: the native context is made again for the new edit mesh
    rf = native_session.start('Tweak')
    old = rf
    bpy.ops.object.mode_set(mode='OBJECT'); yield 0.3
    bpy.ops.object.mode_set(mode='EDIT'); yield 0.5
    rf = native_session.start('Tweak')
    record('Edit -> Object -> Edit: a new native tool context on the new edit mesh (nothing stale)',
           rf is not None and rf is not old and rf.rftarget.bme.is_valid and rf.rftool.name == 'Tweak',
           {'rf': rf is not None, 'same': rf is old, 'valid': rf.rftarget.bme.is_valid if rf else None, 'tool': rf.rftool.name if rf else None})
    native_session.end(rf)

    # --- cannot start (no source): no repeated attempts, a status message
    scene(with_source=False)
    yield 0.5
    N().set_active_tool('retopoquick.sculpt')
    yield 1.0
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        rq = NC().RQToolContext.get(bpy.context, 'Tweak')
    record('no surface to snap to: no native tool context (the tool does nothing there), the tool stays selected',
           rq is None and N().active_tool_idname() == 'retopoquick.sculpt', {})
    N().set_active_tool('builtin.select_box'); yield 0.5

    # --- Add > Mesh > RetopoQuick: Draw is the toolbar tool
    tgt = scene()
    bpy.ops.object.mode_set(mode='OBJECT')
    src = bpy.data.objects['nu_source']
    for o in bpy.context.view_layer.objects: o.select_set(False)
    src.select_set(True); bpy.context.view_layer.objects.active = src
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.retopoquick.add_mesh('INVOKE_DEFAULT')
    yield 1.0
    record('Add > Mesh > RetopoQuick: Draw is the active tool (native)', N().active_tool_idname() == 'retopoquick.draw',
           {'toolbar': N().active_tool_idname()})
    yield from phase_advanced()


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options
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
