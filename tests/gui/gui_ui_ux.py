"""G: UI / UX (M21) in a real RetopoFlow session and in Edit Mode.

    blender --factory-startup --python tests/gui/gui_ui_ux.py -- --out tests/_out/gui_ui_ux.json

Contextual status bar (idle text per tool, quick switch, tool states, widget states, curve handle
hover / drag, no stale text after switching back, written only when it changes), header text per
tool, tool settings survive tool switches and a new session, panels (Tweak masking collapsible,
every tool's options built), error messages say what to do (rip), pie menu lists every tool,
Blender side: start-operator tooltips show the in-session shortcut, the RetopoFlow edit-mesh menu
has the cleanup entries, the Topology Health panel is hidden during a session. Writes JSON; exits.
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
from mathutils import Quaternion  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_ui_ux.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'profile': {}}
TOOLS = ['Contours', 'PolyStrips', 'Strokes', 'Patches', 'PolyPen', 'Tweak', 'Relax', 'Select']     # (Loops: Shift in Draw; Cut: Alt in Draw)


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def opts(): return sys.modules['retopoflow.config.options'].options


def scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=30, y_segments=30, size=10)
    me = bpy.data.meshes.new('ux_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('ux_source', me))
    bm = bmesh.new()
    vs = [[bm.verts.new((i - 3, j - 3, 0.02)) for j in range(7)] for i in range(7)]
    for i in range(6):
        for j in range(6): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    me = bpy.data.meshes.new('ux_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('ux_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_distance = 14


def tool(rf, name): return next(t for t in rf.rftools if t.name == name)


def shown(rf):
    '''The status bar text as written (keys substituted).'''
    return rf.substitute_keymaps(rf._statusbar_raw, wrap='', pre='', post=':', separator='/', onlyfirst=2)


def with_state(fsm, state, fn):
    old = fsm._state
    fsm._state = state
    try: return fn()
    finally: fsm._state = old


# ----------------------------------------------------------------------------- session phases

def phase_statusbar(rf):
    headers = []
    rf.header_text_set = lambda s=None: headers.append(s)          # capture (instance attribute)
    texts = {}
    for name in TOOLS:
        rf.select_rftool(tool(rf, name))
        texts[name] = shown(rf)
    LABEL = lambda n: tool(rf, n).label                              # display names (RetopoQuick)
    ok = all(texts[n].startswith(f'{LABEL(n)}:') for n in TOOLS) and all('{{' not in t for t in texts.values())
    record('status bar: each tool shows its own idle text with the current keys (no raw {{...}})', ok, texts)
    record('header shows the active tool', headers[-len(TOOLS):] == [f'RetopoQuick: {LABEL(n)}' for n in TOOLS], {'headers': headers[-3:]})
    record('status bar: Select tool has no doubled colon after keys', '::' not in texts['Select'], {'Select': texts['Select']})
    record('status bar: curve handle tools mention the Alt C toggle, brushes do not',
           'Hide Curve' in texts['PolyStrips'] and 'Show Curve' in texts['PolyPen'] and 'Curve' not in texts['Tweak'],
           {k: texts[k] for k in ('PolyStrips', 'PolyPen', 'Tweak')})

    # quick switch: "A -> B" in status and header, back to A's own text afterwards
    rf.select_rftool(tool(rf, 'PolyPen'))
    rf.quick_select_rftool(tool(rf, 'Tweak'))
    q, qh = shown(rf), headers[-1]
    rf.quick_restore_rftool()
    back = shown(rf)
    record('quick switch: status bar and header say PolyPen → Tweak, then PolyPen again (no stale text)',
           q.startswith('Draw → Sculpt:') and 'quick switch' in qh and back.startswith('Draw:') and '→' not in back,
           {'quick': q[:60], 'header': qh, 'after': back[:60]})

    # tool states: the text follows the state and goes back to idle (resolution in the live session)
    pp = tool(rf, 'PolyPen')
    mv = with_state(pp._fsm, 'move', lambda: (rf.update_statusbar(), shown(rf))[1])
    opts()['polypen insert mode'] = 'Quad-Only'
    pv = with_state(pp._fsm, 'previs insert', lambda: (rf.update_statusbar(), shown(rf))[1])
    rf.update_statusbar()
    idle = shown(rf)
    record('status bar: PolyPen moving shows confirm / cancel keys, insert preview shows the insert mode, idle text comes back',
           mv.startswith('Draw: Moving:') and 'Cancel' in mv and 'Esc' in mv and 'Quad-Only' in pv and idle.startswith('Draw:') and 'Moving' not in idle,
           {'move': mv, 'previs': pv, 'idle': idle[:50]})
    rf.select_rftool(tool(rf, 'Tweak'))
    tw = with_state(tool(rf, 'Tweak')._fsm, 'move', lambda: (rf.update_statusbar(), shown(rf))[1])
    rf.select_rftool(tool(rf, 'Contours'))
    ct = with_state(tool(rf, 'Contours')._fsm, 'rotate plane', lambda: (rf.update_statusbar(), shown(rf))[1])
    rf.select_rftool(tool(rf, 'Strokes'))
    stt = tool(rf, 'Strokes')
    keep, stt.rfwidget = stt.rfwidget, stt.rfwidgets['brush']
    st = with_state(stt.rfwidget._fsm, 'stroking', lambda: (rf.update_statusbar(), shown(rf))[1])
    stt.rfwidget = keep
    record('status bar: Tweak brushing, Contours plane rotation and a Strokes stroke each get their own instructions',
           'release to finish' in tw and 'Rotate in screen space' in ct and 'release to create geometry' in st,
           {'tweak': tw, 'contours': ct, 'strokes': st})

    # curve handles: hover and drag texts
    rf.select_rftool(tool(rf, 'PolyStrips'))
    rf._ch_hover = (None, 'point', 0, None)
    hp = (rf.update_statusbar(), shown(rf))[1] if rf.ch_visible() else ''
    rf._ch_hover = None
    rf.update_statusbar()
    record('status bar: hovering a curve point lists its keys (type / remove), leaving it restores the tool text',
           'Curve point' in hp and 'Handle type' in hp and shown(rf).startswith('Build:'), {'hover': hp, 'after': shown(rf)[:40]})

    # written only on change: cheap per event
    n = 2000
    t = time.perf_counter()
    for _ in range(n): rf.update_statusbar()
    per = (time.perf_counter() - t) * 1e6 / n
    t = time.perf_counter()
    for _ in range(50): rf.update_statusbar(force=True)
    forced = (time.perf_counter() - t) * 1e6 / 50
    results['profile']['status bar'] = {'unchanged update us': round(per, 2), 'forced update us': round(forced, 2)}
    record('status bar: an event without a state change costs only the text resolution (< 50 µs, no write)',
           per < 50, results['profile']['status bar'])
    del rf.header_text_set


def phase_settings_panels(rf):
    o = opts()
    before = (o['polypen insert mode'], o['tweak mask boundary'] if 'tweak mask boundary' in o.default_options else None)
    o['polypen insert mode'] = 'Tri-Only'
    for name in ('Tweak', 'Relax', 'Strokes', 'PolyPen'): rf.select_rftool(tool(rf, name))
    record('settings survive tool switching (PolyPen insert mode set, switched through 3 tools and back)',
           o['polypen insert mode'] == 'Tri-Only', {'mode': o['polypen insert mode']})

    # (native UI phase 2: the tool settings are in Properties > Tool > RetopoQuick, not an in-viewport window)
    NU = sys.modules['retopoflow.retopoflow.native_ui']
    def drawn(panel):
        log = []
        class L:
            def __getattr__(self, name): return (lambda *a, **k: self)
            def prop(self, data, prop, **k): log.append(prop); return self
            def label(self, text='', **k): log.append(('label', text)); return self
        panel.draw(type('P', (), {'layout': L()})(), bpy.context)
        return log
    rf.select_rftool(tool(rf, 'Tweak'))
    tw = drawn(NU.VIEW3D_PT_retopoquick_tool)
    record('Sculpt settings (Properties): brush type and the masking settings are there',
           'o_tweak_brush_mode' in tw and 'o_tweak_mask_boundary' in tw and 'o_tweak_radius' in tw, {'settings': len([x for x in tw if isinstance(x, str)])})
    built = {n: len(cs) for n, cs in NU.CONTROLS.items()}
    record('every toolbar tool has its settings in Properties (Patch: its split angle; its live values during a session)',
           all(v >= 1 for v in built.values()) and len(built) == 7, built)
    record('Properties shows only the active tool\'s settings (Sculpt: no Relax settings)',
           not any(isinstance(x, str) and x.startswith('o_relax') for x in tw), {})

    # messages: rip without a selection explains what to do (captured; no dialog)
    msgs = []
    rf.alert_user = lambda message=None, title=None, level=None, msghash=None: msgs.append((message, title, level))
    rf.deselect_all()
    rf.rip()
    del rf.alert_user
    record('error message: rip without a selected edge says what happened and what to do',
           msgs and 'no edge is selected' in msgs[0][0] and 'Select a single edge' in msgs[0][0] and msgs[0][1] == 'Rip',
           {'messages': msgs})

    # pie menu: every tool, current tool highlighted
    got = {}
    real = rf.show_pie_menu
    rf.show_pie_menu = lambda options, fn, highlighted=None, **kw: got.update(n=len(options), hl=highlighted, names=[x['text'] for x in options])
    acts = type(rf.actions)._actions                    # (rf.actions is a proxy to this object)
    acts.pressed = (lambda orig: (lambda a, *x, **k: a == 'pie menu' or orig(a, *x, **k)))(acts.pressed)
    try:
        from inspect import unwrap
        unwrap(type(rf).modal_main)(rf)
    finally:
        del acts.pressed
        rf.show_pie_menu = real
        del rf.show_pie_menu
    record('pie menu (Q): lists every tool once, the active tool highlighted',
           sorted(got.get('names', [])) == sorted(tool(rf, n).label for n in TOOLS) and got.get('hl') == rf.rftool, {k: v for k, v in got.items() if k != 'hl'})
    o['polypen insert mode'] = before[0]


def phase_restart_check(rf):
    record('settings restored in a new session (PolyPen insert mode kept)', opts()['polypen insert mode'] == 'Tri-Only',
           {'mode': opts()['polypen insert mode']})
    rf.select_rftool(tool(rf, 'PolyPen'))


def health_poll():
    H = sys.modules['retopoflow.retopoflow.helper_operators']
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        return H.VIEW3D_PT_retopoflow_health.poll(bpy.context)


def session(body):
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
    in_session_poll = health_poll()
    try:
        body(rf)
    except Exception:
        results['errors'].append(traceback.format_exc())
    rf.done(cancel=True)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2
    yield 0.3
    return in_session_poll


def phase_blender():
    # start-operator tooltips: what the tool does and its in-session keys (current keymap)
    descs = {n: getattr(bpy.types, f'CGCOOKIE_OT_retopoflow_{n.lower()}').description(bpy.context, None) for n in ('PolyPen', 'Tweak')}
    record('start operators: tooltip says what the tool does and its RetopoFlow shortcut (and the quick key)',
           'In RetopoQuick:' in descs['PolyPen'] and '5' in descs['PolyPen'] and 'quick switch' in descs['Tweak'], descs)
    # RetopoFlow edit-mesh menu: cleanup entries
    H = sys.modules['retopoflow.retopoflow.helper_operators']
    log = []

    class L:
        def operator(self, idname, **kw): log.append(('op', idname)); return type('P', (), {})()
        def operator_menu_enum(self, idname, prop, **kw): log.append(('enum', idname, prop))
        def separator(self): pass
    fake = type('M', (), {'layout': L()})()
    H.VIEW3D_MT_retopoflow_helpers.draw(fake, bpy.context)
    ids = [x[1] for x in log]
    record('RetopoFlow edit-mesh menu: Analyze Topology and the Repair Topology submenu are there, no duplicates',
           'cgcookie.retopoflow_helper_cleanup_analyze' in ids and ('enum', 'cgcookie.retopoflow_helper_cleanup_repair', 'operation') in log
           and len(ids) == len(set(ids)), {'entries': ids})


def driver():
    o = opts()
    saved = o['polypen insert mode']
    scene()
    yield 0.3
    out_poll = health_poll()
    in_poll = yield from session(phase_statusbar)
    record('Topology Health panel: shown in Edit Mode, hidden during a RetopoFlow session', out_poll and not in_poll,
           {'edit mode': out_poll, 'in session': in_poll})
    yield from session(phase_settings_panels)
    # persistence: written to the options file and read back (what a Blender restart does), then a new session
    o['polypen insert mode'] = 'Tri-Only'
    o.clean(force=True)
    type(o).db = {}
    o.read()
    record('settings are written to the options file and read back (as after a Blender restart)',
           o['polypen insert mode'] == 'Tri-Only', {'mode': o['polypen insert mode']})
    yield from session(phase_restart_check)
    o['polypen insert mode'] = saved
    phase_blender()


GEN = None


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
    print('UX_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
