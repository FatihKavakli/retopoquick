# SPDX-License-Identifier: GPL-3.0-or-later
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''
Native Blender UI, phase 1 (see docs/milestones/NATIVE_UI_PHASE1.md):

- Edit Mode toolbar: seven WorkSpaceTools (Draw, Build, Trace, Contour, Patch, Sculpt, Relax).
  Choosing one starts the RetopoQuick session with that tool (a timer watches the active tool:
  Blender has no "tool activated" callback). During the session the target is out of Edit Mode
  (the session edits its own copy), so the session's own tool switching applies (phase 2 / 3);
  when the session ends the active tool goes back to Select Box, so it does not start again.
- Properties > Tool tab (and the 3D View sidebar Tool tab, the same panels: Blender shows the
  View3D "Tool" category in both): RetopoQuick > Active Tool (the active tool's real settings),
  Symmetry (the target's Mirror modifier and the symmetry display options), Smart Fill, Repair
  and Topology Health, Advanced.

Settings are the add-on's own options (config.options), exposed as properties on the window
manager whose get / set read and write those options: one source of truth. A tool's controls
are generated from that tool's existing options panel (the same option keys, labels, tooltips,
ranges and choices), so nothing is shown that the tool does not have.
'''

import html.parser
import re
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty

from ..config.options import options
from ..config import identity

# toolbar tool -> internal RFTool name (order = toolbar order)
TOOLS = [
    ('retopoquick.draw',    'PolyPen',    'ops.mesh.polybuild_hover'),
    ('retopoquick.build',   'PolyStrips', 'ops.curve.draw'),
    ('retopoquick.trace',   'Strokes',    'ops.gpencil.draw'),
    ('retopoquick.contour', 'Contours',   'ops.mesh.loopcut_slide'),
    ('retopoquick.patch',   'Patches',    'ops.mesh.inset'),
    ('retopoquick.sculpt',  'Tweak',      'brush.uv_sculpt.grab'),
    ('retopoquick.relax',   'Relax',      'brush.uv_sculpt.relax'),
]
IDNAME_TO_TOOL = {i: n for i, n, _ in TOOLS}
TOOL_TO_IDNAME = {n: i for i, n, _ in TOOLS}
FALLBACK_TOOL = 'builtin.select_box'

# options panel files (the tool's existing settings UI); Draw also shows its Alt Cut settings
ROOT = Path(__file__).resolve().parent
PANEL_FILES = {
    'PolyPen':    ['rftool_polypen/polypen_options.html', 'rftool_knife/knife_options.html'],
    'PolyStrips': ['rftool_polystrips/polystrips_options.html'],
    'Strokes':    ['rftool_strokes/strokes_options.html'],
    'Contours':   ['rftool_contours/contours_options.html'],
    'Patches':    ['rftool_patches/patches_options.html'],
    'Tweak':      ['rftool_tweak/tweak_options.html'],
    'Relax':      ['rftool_relax/relax_options.html'],
}
# brush settings that the session panels set through the brush itself (F / Shift F), not the options panel
BRUSH = {
    'PolyStrips': [('Brush', 'int', 'polystrips radius', 'Brush Size', 'Brush radius in pixels (strip width with the Brush size method)', (1, 500))],
    'Strokes':    [('Brush', 'int', 'strokes radius', 'Brush Size', 'Brush radius in pixels', (1, 500))],
    'Tweak':      [('Brush', 'int', 'tweak radius', 'Radius', 'Brush radius in pixels', (1, 1000)),
                   ('Brush', 'float', 'tweak strength', 'Strength', 'How much the brush moves the vertices', (0.01, 1.0)),
                   ('Brush', 'float', 'tweak falloff', 'Falloff', 'How quickly the effect falls off toward the brush edge', (0.0, 100.0))],
    'Relax':      [('Brush', 'int', 'relax radius', 'Radius', 'Brush radius in pixels', (1, 1000)),
                   ('Brush', 'float', 'relax strength', 'Strength', 'How strongly the brush relaxes', (0.01, 1.0)),
                   ('Brush', 'float', 'relax falloff', 'Falloff', 'How quickly the effect falls off toward the brush edge', (0.0, 100.0))],
}
SYMMETRY_DISPLAY = [
    ('enum',  'symmetry view', 'Display', 'How the symmetry plane is shown',
     [('None', 'None', 'No symmetry display'), ('Plane', 'Plane', 'The mirror planes as colored quads'),
      ('Edge', 'Edge', 'The line where the source meets the mirror plane'), ('Face', 'Face', 'The mirrored side of the source colored')]),
    ('float', 'symmetry effect', 'Source Effect', 'How strongly the mirror plane is shown on the source surface', (0.0, 1.0)),
    ('float', 'target alpha mirror', 'Target Effect', 'Opacity of the mirrored half of the target', (0.0, 1.0)),
    ('bool',  'symmetry mirror input', 'Mirror Input', 'Input is mirrored to the real side (off: clamped)', None),
]
SMART_FILL = [('bool', 'regional fill', 'Smart Fill', 'Hover an empty closed region to see a ghost fill; double-click it to create it', None)]
ADVANCED = [
    ('int',   'action dist', 'Action Distance', 'Pixels from the mouse within which tools act on geometry', (1, 200)),
    ('int',   'select dist', 'Select Distance', 'Pixels from the mouse within which geometry is selected', (1, 200)),
]
# the former options window: its settings go to Advanced, by section. Not taken: what only the removed
# in-viewport interface used (hiding Blender's header / panels, its tooltips), and what Symmetry shows
OPTIONS_WINDOW = 'html/options_dialog.html'
OPTIONS_WINDOW_SKIP = {'hide header panel', 'hide panels no overlap', 'show tooltips', 'tooltip delay',
                       'symmetry view', 'symmetry effect', 'target alpha mirror', 'symmetry mirror input'}


# ----------------------------------------------------------------------------- tool panels -> controls

BOUND = re.compile(r"Bound(Bool|Float|Int|String)\('''options\['([^']+)'\]'''(.*)\)\s*$", re.S)


class _PanelParser(html.parser.HTMLParser):
    '''Controls of an options panel, in order: (heading, kind, key, label, tooltip, extra).'''
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.labels, self.heading, self._head, self._lab = [], {}, '', None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ('summary', 'h1'): self._head = ''
        elif tag == 'label': self._lab.append({'for': a.get('for'), 'text': '', 'inputs': []})
        elif tag == 'input':
            expr = a.get('checked') if a.get('type') in ('checkbox', 'radio') else a.get('value')
            m = BOUND.match(expr or '')
            if not m: return
            kind, key, rest = m.groups()
            ctl = {'heading': self.heading, 'kind': kind, 'key': key, 'label': '', 'tooltip': a.get('title', ''),
                   'value': a.get('value'), 'id': a.get('id'), 'rest': rest}
            self.out.append(ctl)
            if self._lab: self._lab[-1]['inputs'].append(ctl)

    def handle_endtag(self, tag):
        if tag in ('summary', 'h1') and self._head is not None:
            self.heading, self._head = ' '.join(self._head.split()), None
        elif tag == 'label' and self._lab:
            lab = self._lab.pop()
            text = ' '.join(lab['text'].split())
            for c in lab['inputs']: c['label'] = text
            if lab['for']: self.labels[lab['for']] = text

    def handle_data(self, d):
        if self._head is not None: self._head += d
        elif self._lab: self._lab[-1]['text'] += d


def _num(rest, name, default):
    m = re.search(rf'{name}\s*=\s*([-0-9.eE]+)', rest or '')
    return float(m.group(1)) if m else default


def tool_controls(name):
    '''[(heading, kind, key, label, tooltip, extra)] of a tool, radios merged into one enum.'''
    return parse_panels(PANEL_FILES.get(name, []), [list(b) for b in BRUSH.get(name, [])])


def parse_panels(files, out, skip=()):
    enums = {}
    for rel in files:
        p = _PanelParser()
        p.feed((ROOT / rel).read_text(encoding='utf-8'))
        for c in p.out:
            label = c['label'] or p.labels.get(c['id'] or '', '') or c['key']
            if c['key'] in skip: continue
            if c['kind'] == 'String' and c['value'] and c['value'].startswith('Bound'):
                out.append([c['heading'], 'text', c['key'], label if label != c['key'] else 'Name', c['tooltip'], None])
            elif c['kind'] == 'String':
                if c['key'] not in enums:
                    enums[c['key']] = [c['heading'], 'enum', c['key'], c['heading'] or label, c['tooltip'], []]
                    out.append(enums[c['key']])
                enums[c['key']][5].append((c['value'], label, c['tooltip']))
            elif c['key'] in skip:
                continue
            elif c['kind'] == 'Bool':
                out.append([c['heading'], 'bool', c['key'], label, c['tooltip'], None])
            else:
                kind = 'float' if c['kind'] == 'Float' else 'int'
                out.append([c['heading'], kind, c['key'], label, c['tooltip'], (_num(c['rest'], 'min_value', None), _num(c['rest'], 'max_value', None))])
    seen, uniq = set(), []
    for c in out:                                   # one control per option
        if c[2] in seen: continue
        seen.add(c[2]); uniq.append(tuple(c))
    return uniq


# ----------------------------------------------------------------------------- option-backed properties

def prop_name(key): return 'o_' + re.sub(r'\W', '_', key)


def _make_prop(kind, key, label, tip, extra):
    if kind == 'text':
        return bpy.props.StringProperty(name=label, description=tip, get=lambda self: str(options[key]), set=lambda self, v: options.__setitem__(key, str(v)))
    if kind == 'bool':
        return BoolProperty(name=label, description=tip, get=lambda self: bool(options[key]), set=lambda self, v: options.__setitem__(key, bool(v)))
    if kind in ('float', 'int'):
        lo, hi = extra or (None, None)
        kw = {}
        if lo is not None: kw['min'] = kw['soft_min'] = lo
        if hi is not None: kw['max'] = kw['soft_max'] = hi
        if kind == 'float':
            return FloatProperty(name=label, description=tip, get=lambda self: float(options[key]), set=lambda self, v: options.__setitem__(key, float(v)), **kw)
        return IntProperty(name=label, description=tip, get=lambda self: int(options[key]), set=lambda self, v: options.__setitem__(key, int(v)),
                           **{k: int(v) for k, v in kw.items()})
    items = [(str(v), str(l), str(t or l)) for v, l, t in extra]
    values = [i[0] for i in items]
    def get(self):
        try: return values.index(str(options[key]))
        except ValueError: return 0
    return EnumProperty(name=label, description=tip, items=items, get=get, set=lambda self, i: options.__setitem__(key, values[i]))


def all_controls():
    ctl = {name: tool_controls(name) for name in PANEL_FILES}
    globals_ = [(h, *c) for h, cs in (('Symmetry', SYMMETRY_DISPLAY), ('Smart Fill', SMART_FILL), ('Advanced', ADVANCED)) for c in cs]
    return ctl, globals_


class RetopoQuickSettings(bpy.types.PropertyGroup):
    pass


def _build_settings():
    ctl, glob = all_controls()
    ann = {}
    for name, cs in ctl.items():
        for heading, kind, key, label, tip, extra in cs:
            if key in options.default_options: ann[prop_name(key)] = _make_prop(kind, key, label, tip, extra)
    for heading, kind, key, label, tip, extra in glob:
        if key in options.default_options: ann[prop_name(key)] = _make_prop(kind, key, label, tip, extra)
    global ADVANCED_CONTROLS
    ADVANCED_CONTROLS = parse_panels([OPTIONS_WINDOW], [], skip=OPTIONS_WINDOW_SKIP)      # (heading = its section)
    for heading, kind, key, label, tip, extra in ADVANCED_CONTROLS:
        if key in options.default_options: ann[prop_name(key)] = _make_prop(kind, key, label, tip, extra)
    for tool, vals in SESSION_VALUES.items():
        for attr, kind, label, tip, lo, hi in vals: ann[session_prop_name(tool, attr)] = _make_session_prop(tool, attr, label, tip, lo, hi)
    from .native_core import native_actions
    for action in native_actions(): ann[keymap_prop_name(action)] = _make_keymap_prop(action)
    RetopoQuickSettings.__annotations__ = ann
    return ctl, glob


CONTROLS, GLOBAL_CONTROLS, ADVANCED_CONTROLS = {}, [], []


# ----------------------------------------------------------------------------- keymap (the former keymap editor window)

MODS = ('CTRL', 'SHIFT', 'ALT', 'OSKEY')
SUFFIXES = ('CLICK', 'DRAG', 'DOUBLE')


def keymap_prop_name(action): return 'k_' + re.sub(r'[^a-z0-9]+', '_', action.lower())


def _valid_key(k):
    from .native_core import _event_types
    parts = k.split('+')
    rest = [x for x in parts if x not in MODS and x not in SUFFIXES]
    return len(rest) == 1 and rest[0] in _event_types()


def _make_keymap_prop(action):
    from bpy.props import StringProperty
    def get(self):
        from ..config.keymaps import get_keymaps
        return ', '.join(get_keymaps().get(action, []))
    def set(self, v):
        from ..config.keymaps import get_keymaps, save_custom_keymaps
        keys = [k.strip().upper().replace(' ', '') for k in v.split(',') if k.strip()]
        bad = [k for k in keys if not _valid_key(k)]
        if bad:
            print(f'RetopoQuick keymap: {action}: not a key: {", ".join(bad)} (kept the old keys)')
            return
        get_keymaps()[action] = keys
        save_custom_keymaps()
        rebuild_tool_keymaps()
    return StringProperty(name=action.title(), get=get, set=set,
                          description=f'Keys of "{action}", comma separated (e.g. CTRL+SHIFT+F, SHIFT+WHEELUPMOUSE)')


def rebuild_tool_keymaps():
    """The tools' keymaps are made from the RetopoQuick keymap: re-register the tools after a change."""
    cur = active_tool_idname()
    from .native_core import RQNative
    RQNative.free_instance()                 # (its user actions read the keymap when made)
    for cls in reversed(TOOL_CLASSES):
        try: bpy.utils.unregister_tool(cls)
        except Exception: pass
    prev = None
    for i, cls in enumerate(TOOL_CLASSES):
        cls.bl_keymap = _native_keymap(IDNAME_TO_TOOL[cls.bl_idname])
        bpy.utils.register_tool(cls, after={prev or 'builtin.poly_build'} if prev else None, separator=(i == 0), group=False)
        prev = cls.bl_idname
    if cur: set_active_tool(cur)


class RETOPOQUICK_OT_keymap_reset(bpy.types.Operator):
    """Give this action its default keys back (all actions: Reset All)"""
    bl_idname = 'retopoquick.keymap_reset'
    bl_label = 'Reset Keys'
    bl_options = {'INTERNAL'}
    action: bpy.props.StringProperty()

    def execute(self, context):
        from ..config.keymaps import reset_keymap, reset_all_keymaps, save_custom_keymaps
        if self.action: reset_keymap(self.action)
        else: reset_all_keymaps()
        save_custom_keymaps()
        rebuild_tool_keymaps()
        return {'FINISHED'}


# ----------------------------------------------------------------------------- session values / actions of the tools

# (tool, attribute, kind, label, tooltip, min, max): the tool's own attribute (its setter re-solves / rebuilds)
SESSION_VALUES = {
    'Patches':    [('var_solution', 'int', 'Strategy', 'Which of the valid topology strategies (also Shift Wheel)', 0, 100),
                   ('var_rings', 'int', 'Density (rings)', 'Rings of quads inside a hole (also = / -)', 0, 20),
                   ('var_flow', 'int', 'Flow', 'Rotate the flow of the fill along its boundary (also Ctrl Alt Wheel)', -50, 50),
                   ('var_smooth', 'int', 'Smoothing', 'Relax the generated vertices; the boundary stays (also Ctrl Wheel)', 0, 20),
                   ('var_offset', 'int', 'Transition', 'Where the transition sits along the boundary (also Alt Wheel)', -50, 50),
                   ('var_segments', 'int', 'Segments', 'Segments of a bridge / loft', 1, 500),
                   ('var_steps', 'int', 'Steps', 'Steps of an open fill', 1, 500),
                   ('var_twist', 'int', 'Twist', 'Twist of a bridge between loops', -50, 50)],
    'PolyStrips': [('var_cut_count', 'int', 'Cut Count', 'Segments along the selected strip', 2, 500)],
    'Contours':   [('var_cut_count', 'int', 'Cut Count', 'Vertices around the selected loop', 3, 500)],
    'Strokes':    [('cross_count', 'int', 'Cross Count', 'Edges across the strip just made', 1, 500),
                   ('loop_count', 'int', 'Loop Count', 'Loops along the strip just made', 1, 500)],
}
# (tool, method, argument, label, icon): buttons of the old panels
SESSION_ACTIONS = {
    'Patches':  [('fill_patch', None, 'Create Patch', 'CHECKMARK'), ('autofill', None, 'Auto Fill', 'AUTO'),
                 ('toggle_interpolation', None, 'Toggle Interpolation', 'IPO_BEZIER'), ('reset_corners', None, 'Reset Corners', 'LOOP_BACK')],
    'Contours': [('twist_selected', -1, 'Twist Left', 'TRIA_LEFT'), ('twist_selected', 1, 'Twist Right', 'TRIA_RIGHT')],
    'Tweak':    [('reset_current_brush', None, 'Reset Brush', 'LOOP_BACK')] + [(m, n, f'{t} {n}', i) for n in (1, 2, 3, 4) for m, t, i in (('copy_preset_to_current', 'Use Preset', 'IMPORT'), ('copy_current_to_preset', 'Save to Preset', 'EXPORT'))],
    'Relax':    [('reset_current_brush', None, 'Reset Brush', 'LOOP_BACK'), ('reset_algorithm_options', None, 'Reset Algorithm', 'LOOP_BACK'),
                 ('disable_all_options', None, 'Disable All', 'X')] + [(m, n, f'{t} {n}', i) for n in (1, 2, 3, 4) for m, t, i in (('copy_preset_to_current', 'Use Preset', 'IMPORT'), ('copy_current_to_preset', 'Save to Preset', 'EXPORT'))],
}


def session_tool(name=None):
    '''The running session's active tool (if it is `name`); without a session, the native tool's.'''
    rf = _session()
    if rf is None:
        from .native_core import RQNative
        rf = RQNative.instance
    t = getattr(rf, 'rftool', None) if rf is not None else None
    return t if t is not None and (name is None or t.name == name) else None


def session_prop_name(tool, attr): return f's_{tool}_{attr}'


def _make_session_prop(tool, attr, label, tip, lo, hi):
    def get(self):
        t = session_tool(tool)
        try: return int(getattr(t, attr)) if t is not None else 0
        except Exception: return 0
    def set(self, v):
        t = session_tool(tool)
        if t is None: return
        try:
            setattr(t, attr, int(v))
            from ..addon_common.common.blender import tag_redraw_all
            if _session() is None:
                # a native tool: the change is written to the edit mesh and is one Blender undo step
                from .native_core import RQNative
                rq = RQNative.instance
                if rq is not None:
                    rq.write()
                    try: bpy.ops.ed.undo_push(message=f'RetopoQuick {label}')
                    except Exception as e: print(f'RetopoQuick: undo step: {e}')
            tag_redraw_all('RetopoQuick panel value')
        except Exception as e:
            print(f'RetopoQuick: {tool}.{attr}: {e}')
    return IntProperty(name=label, description=tip, min=lo, max=hi, get=get, set=set)


# ----------------------------------------------------------------------------- toolbar tools

def _is_native(name):
    from .native_core import NATIVE_TOOLS
    return name in NATIVE_TOOLS


def _native_keymap(name):
    from .native_core import tool_keymap
    return tool_keymap(name) if _is_native(name) else ()


def _make_tool(idname, name, icon):
    label = identity.tool_label(name)
    desc = identity.tool_description(name)
    return type(f'RETOPOQUICK_TOOL_{label}', (bpy.types.WorkSpaceTool,), {
        'bl_space_type': 'VIEW_3D', 'bl_context_mode': 'EDIT_MESH',
        'bl_idname': idname, 'bl_label': label,
        'bl_description': f'{desc}.' if _is_native(name) else f'{desc}.\nStarts {identity.PRODUCT_NAME} with {label}',
        'bl_icon': icon, 'bl_widget': None,
        # phase 3b: a native tool's keymap calls its gestures; the others start the session
        'bl_keymap': _native_keymap(name),
    })


TOOL_CLASSES = [_make_tool(*t) for t in TOOLS]


def active_tool_idname(context=None):
    context = context or bpy.context
    ws = getattr(context, 'workspace', None)
    if ws is None: return None
    try:
        t = ws.tools.from_space_view3d_mode('EDIT_MESH', create=False)
    except Exception:
        return None
    return t.idname if t else None


def _view3d_override(context):
    win = context.window or (context.window_manager.windows[0] if context.window_manager.windows else None)
    if win is None: return None
    for area in win.screen.areas:
        if area.type == 'VIEW_3D':
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region: return {'window': win, 'area': area, 'region': region}
    return None


def set_active_tool(idname, context=None):
    context = context or bpy.context
    ov = _view3d_override(context)
    if ov is None: return False
    try:
        with context.temp_override(**ov):
            bpy.ops.wm.tool_set_by_id(name=idname, space_type='VIEW_3D')
        return True
    except Exception as e:
        print(f'RetopoQuick: could not set the active tool {idname}: {e}')
        return False


_state = {'refused': None, 'ended': None, 'session': None, 'user_tool': None, 'native_after': None}


def _session():
    from .retopoflow import RetopoFlow
    return RetopoFlow.instance


def watch_tools():
    '''Timer: the active Edit Mode tool <-> the session.'''
    try:
        ctx = bpy.context
        rf = _session()
        idname = active_tool_idname(ctx)
        if rf is not None:
            if _state.get('session') is not rf:
                # the tool the user had when the session started (started from the menu / shortcut,
                # not from the toolbar): given back at the end
                _state['session'] = rf
                _state['user_tool'] = idname or None          # (a RetopoQuick tool too: they are native tools)
            if not getattr(rf, 'loading_done', False) or getattr(rf, 'rftool', None) is None: return 0.2
            g = getattr(rf, '_guard', None) or {}
            if g.get('workspace') and ctx.window and ctx.window.workspace.name != g['workspace']:
                return 0.2           # (another workspace's toolbar: not a choice made for this session; the guard ends it)
            if ctx.mode != 'EDIT_MESH':
                # (the old path, 'edit mesh session' off: the target is out of Edit Mode; Blender shows
                # Object Mode tools, the session's own switching and the Properties tool row apply)
                return 0.25
            # phase 3a: the target stays in Edit Mode, the toolbar is the session's tool switch
            cur = rf.rftool.host if getattr(rf.rftool, 'embedded', False) else rf.rftool.name
            want = IDNAME_TO_TOOL.get(idname)
            from .native_core import NATIVE_TOOLS
            if want in NATIVE_TOOLS and want != cur and idname != _state.get('last_idname'):
                # a native tool chosen during a session: the session ends (its work kept), the tool runs natively
                _state['last_idname'] = idname
                _state['native_after'] = idname          # (the session's end restores the toolbar: this tool again)
                rf.done()
                return 0.2
            if want and want != cur and idname != _state.get('last_idname'):
                tool = next((t for t in rf.rftools if t.name == want), None)          # toolbar -> session
                if tool: rf.select_rftool(tool)
            elif cur in TOOL_TO_IDNAME and idname != TOOL_TO_IDNAME[cur] and not getattr(rf.rftool, 'embedded', False):
                set_active_tool(TOOL_TO_IDNAME[cur], ctx)                           # session -> toolbar
                idname = TOOL_TO_IDNAME[cur]
            _state['last_idname'] = idname
            return 0.2
        _state['last_idname'] = idname
        if _state['ended'] is not None:
            if idname == _state['ended']: return 0.25         # the tool the session just ended with: not again
            _state['ended'] = None
        from .native_core import NATIVE_TOOLS, RQNative
        if IDNAME_TO_TOOL.get(idname) in NATIVE_TOOLS:
            return 0.25                                   # (phase 3b: a native tool, no session)
        if RQNative.instance is not None and IDNAME_TO_TOOL.get(idname) not in NATIVE_TOOLS:
            RQNative.free_instance()                       # another tool: the native context goes
        if idname not in IDNAME_TO_TOOL or ctx.mode != 'EDIT_MESH':
            _state['refused'] = None
            return 0.25
        if _state['refused'] == (idname, ctx.edit_object.name if ctx.edit_object else None): return 0.25
        name = IDNAME_TO_TOOL[idname]
        op = getattr(bpy.ops.cgcookie, f'retopoflow_{name.lower()}')
        ov = _view3d_override(ctx)
        if ov is None: return 0.25
        with ctx.temp_override(**ov):
            if op.poll():
                op('INVOKE_DEFAULT')
                _state['refused'] = None
            else:
                # (no source to snap to, the edited object is not a valid target, ...): once per tool and object
                _state['refused'] = (idname, ctx.edit_object.name if ctx.edit_object else None)
                ctx.workspace.status_text_set(f'{identity.PRODUCT_NAME}: cannot start here (it needs a visible mesh to snap to and a mesh in Edit Mode)')
                bpy.app.timers.register(lambda: (bpy.context.workspace.status_text_set(None) if bpy.context.workspace else None), first_interval=4.0)
    except Exception as e:
        print(f'RetopoQuick: tool watcher: {e}')
    return 0.25


def on_session_end():
    '''The session ended: the toolbar goes back to Select Box (else the watcher would start it again).'''
    _state['ended'] = active_tool_idname()           # until the toolbar shows another tool
    back = _state.get('user_tool') or FALLBACK_TOOL
    native_after, _state['native_after'] = _state.get('native_after'), None
    _state['session'] = _state['user_tool'] = None
    def later():
        try:
            from .native_core import NATIVE_TOOLS
            cur = active_tool_idname()
            if native_after:
                if cur != native_after: set_active_tool(native_after)
                _state['ended'] = None
            elif cur in IDNAME_TO_TOOL: set_active_tool(back)       # (the toolbar followed the session's tool)
        except Exception as e:
            print(f'RetopoQuick: could not reset the active tool: {e}')
        return None
    bpy.app.timers.register(later, first_interval=0.05)


# ----------------------------------------------------------------------------- panels (Properties > Tool tab, sidebar Tool tab)

class RQPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Tool'
    bl_context = '.mesh_edit'


class VIEW3D_PT_retopoquick(RQPanel, bpy.types.Panel):
    bl_label = identity.PRODUCT_NAME

    def draw(self, context):
        rf = _session()
        col = self.layout.column(align=True)
        if rf is None:
            col.label(text='Choose a tool in the toolbar to start', icon='TOOL_SETTINGS')
            return
        # during the session the target is out of Edit Mode (Blender shows Object Mode tools): the tools are here
        cur = _active_tool_name(context)
        grid = col.grid_flow(columns=4, align=True, even_columns=True)
        for idname, name, icon in TOOLS:
            grid.operator(RETOPOQUICK_OT_session_tool.bl_idname, text=identity.tool_label(name), depress=(name == cur)).tool = name
        T = getattr(rf, 'rftarget', None)
        if T is not None:
            col.label(text=f'Vertices {T.get_vert_count()}   Edges {T.get_edge_count()}   Faces {T.get_face_count()}')


def _active_tool_name(context):
    rf = _session()
    if rf is not None and getattr(rf, 'rftool', None) is not None:
        t = rf.rftool
        return t.host if getattr(t, 'embedded', False) else t.name
    return IDNAME_TO_TOOL.get(active_tool_idname(context))


def _draw_controls(layout, settings, controls):
    heading = None
    for h, kind, key, label, tip, extra in controls:
        if key not in options.default_options: continue
        if h and h != heading and kind != 'enum':
            heading = h
            layout.label(text=h)
        if kind == 'enum':
            heading = h
            layout.label(text=label)
            layout.row().prop(settings, prop_name(key), expand=True)
        else:
            layout.prop(settings, prop_name(key), text=label)


class VIEW3D_PT_retopoquick_tool(RQPanel, bpy.types.Panel):
    bl_label = 'Active Tool'
    bl_parent_id = 'VIEW3D_PT_retopoquick'

    def draw(self, context):
        name = _active_tool_name(context)
        layout = self.layout
        if not name:
            layout.label(text='No RetopoQuick tool is active')
            return
        layout.label(text=identity.tool_label(name), icon='TOOL_SETTINGS')
        s = context.window_manager.retopoquick
        if session_tool(name) is not None and (SESSION_VALUES.get(name) or SESSION_ACTIONS.get(name)):
            box = layout.box()
            t = session_tool(name)
            for attr, kind, label, tip, lo, hi in SESSION_VALUES.get(name, []):
                bv = getattr(t, ('_' + attr) if attr.startswith('var_') else ('_var_' + attr), None)   # the tool's own enable state
                row = box.row(); row.enabled = not getattr(bv, 'disabled', False)
                row.prop(s, session_prop_name(name, attr), text=label)
            grid = box.grid_flow(columns=2, align=True, even_columns=True)
            for method, arg, label, icon in SESSION_ACTIONS.get(name, []):
                op = grid.operator(RETOPOQUICK_OT_session_action.bl_idname, text=label, icon=icon)
                op.tool, op.method = name, method
                if arg is not None: op.arg, op.has_arg = arg, True
        controls = CONTROLS.get(name, [])
        if controls: _draw_controls(layout.column(), s, controls)
        else: layout.label(text='This tool has no settings')
        # the mesh actions (P / Alt P / Shift Alt P / Shift S with a RetopoQuick tool)
        from .native_core import ACTIONS
        box = layout.box()
        box.label(text='Selection')
        grid = box.grid_flow(columns=2, align=True, even_columns=True)
        for a, label, _, icon in ACTIONS:
            grid.operator('retopoquick.native_action', text=label, icon=icon).action = a


def _target_object(context):
    rf = _session()
    if rf is not None and getattr(rf, 'rftarget', None) is not None: return rf.rftarget.obj
    return context.edit_object


class RETOPOQUICK_OT_session_action(bpy.types.Operator):
    """Run this action of the active RetopoQuick tool"""
    bl_idname = 'retopoquick.session_action'
    bl_label = 'RetopoQuick Tool Action'
    bl_options = {'INTERNAL'}
    tool: bpy.props.StringProperty()
    method: bpy.props.StringProperty()
    arg: bpy.props.IntProperty(default=0)
    has_arg: bpy.props.BoolProperty(default=False)

    @classmethod
    def poll(cls, context): return session_tool() is not None      # (a session's tool or a native tool)

    def execute(self, context):
        allowed = {m for acts in SESSION_ACTIONS.values() for m, *_ in acts}
        t = session_tool(self.tool)
        if t is None or self.method not in allowed: return {'CANCELLED'}
        fn = getattr(t, self.method)
        fn(self.arg) if self.has_arg else fn()
        from ..addon_common.common.blender import tag_redraw_all
        if _session() is None:
            # a native tool: written to the edit mesh; this operator is not an undo step itself, so one is pushed
            from .native_core import RQNative
            rq = RQNative.instance
            if rq is not None:
                rq.write()
                try: bpy.ops.ed.undo_push(message=f'RetopoQuick {self.method}')
                except Exception as e: print(f'RetopoQuick: undo step: {e}')
        tag_redraw_all('RetopoQuick panel action')
        return {'FINISHED'}


class RETOPOQUICK_OT_session_tool(bpy.types.Operator):
    """Switch the running RetopoQuick session to this tool"""
    bl_idname = 'retopoquick.session_tool'
    bl_label = 'RetopoQuick Tool'
    bl_options = {'INTERNAL'}
    tool: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context): return _session() is not None

    def execute(self, context):
        rf = _session()
        t = next((x for x in rf.rftools if x.name == self.tool), None)
        if t is None: return {'CANCELLED'}
        rf.select_rftool(t)
        return {'FINISHED'}


class RETOPOQUICK_OT_session_symmetry(bpy.types.Operator):
    """Toggle symmetry on this axis (the session's Mirror modifier)"""
    bl_idname = 'retopoquick.session_symmetry'
    bl_label = 'Symmetry Axis'
    bl_options = {'INTERNAL'}
    axis: bpy.props.EnumProperty(items=[('x', 'X', ''), ('y', 'Y', ''), ('z', 'Z', '')])

    @classmethod
    def poll(cls, context): return _session() is not None

    def execute(self, context):
        rf = _session()
        mm = rf.rftarget.mirror_mod
        rf.undo_push('symmetry')
        setattr(mm, self.axis, not getattr(mm, self.axis))       # (the session's wrapper writes the modifier)
        rf.rftarget.dirty()
        from ..addon_common.common.blender import tag_redraw_all
        tag_redraw_all('RetopoQuick symmetry')
        return {'FINISHED'}


class RETOPOQUICK_OT_symmetry_add(bpy.types.Operator):
    """Add symmetry (a Mirror modifier with clipping) to the retopology mesh"""
    bl_idname = 'retopoquick.symmetry_add'
    bl_label = 'Add Symmetry'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = _target_object(context)
        return ob is not None and ob.type == 'MESH' and not any(m.type == 'MIRROR' for m in ob.modifiers)

    def execute(self, context):
        ob = _target_object(context)
        m = ob.modifiers.new('Mirror', type='MIRROR')      # as the session creates it (blender.ModifierWrapper_Mirror)
        m.use_axis = (True, False, False)
        m.use_clip = True
        m.use_mirror_merge = True
        m.show_on_cage = True
        return {'FINISHED'}


class VIEW3D_PT_retopoquick_symmetry(RQPanel, bpy.types.Panel):
    bl_label = 'Symmetry'
    bl_parent_id = 'VIEW3D_PT_retopoquick'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        rf = _session()
        if rf is not None and getattr(rf, 'rftarget', None) is not None:
            mm = rf.rftarget.mirror_mod                     # the session holds the axes: go through it
            row = layout.row(align=True)
            for a in 'xyz':
                row.operator(RETOPOQUICK_OT_session_symmetry.bl_idname, text=a.upper(), depress=bool(getattr(mm, a))).axis = a
            _draw_controls(layout.column(), context.window_manager.retopoquick, [c for c in GLOBAL_CONTROLS if c[0] == 'Symmetry'])
            return
        ob = _target_object(context)
        mod = next((m for m in ob.modifiers if m.type == 'MIRROR'), None) if ob else None
        if mod is None:
            layout.operator(RETOPOQUICK_OT_symmetry_add.bl_idname, icon='MOD_MIRROR')
        else:
            row = layout.row(align=True)
            for i, a in enumerate('XYZ'): row.prop(mod, 'use_axis', index=i, text=a, toggle=True)
            layout.prop(mod, 'use_clip', text='Clipping')
            row = layout.row(align=True)
            row.prop(mod, 'use_mirror_merge', text='Merge')
            sub = row.row(); sub.active = mod.use_mirror_merge; sub.prop(mod, 'merge_threshold', text='')
        _draw_controls(layout.column(), context.window_manager.retopoquick, [c for c in GLOBAL_CONTROLS if c[0] == 'Symmetry'])


class VIEW3D_PT_retopoquick_smartfill(RQPanel, bpy.types.Panel):
    bl_label = 'Smart Fill'
    bl_parent_id = 'VIEW3D_PT_retopoquick'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        s = context.window_manager.retopoquick
        layout.prop(s, prop_name('regional fill'), text='Show ghost fills')
        col = layout.column(); col.active = options['regional fill']
        col.label(text='Hover an empty closed boundary: ghost fill')
        col.label(text='Double-click it: create it; Esc: hide it')
        col.label(text=f'Corner angle: the Patch setting ({options["patches angle"]:g}°)')


class VIEW3D_PT_retopoquick_repair(RQPanel, bpy.types.Panel):
    bl_label = 'Repair and Topology Health'
    bl_parent_id = 'VIEW3D_PT_retopoquick'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from . import helper_operators as H
        layout = self.layout
        if _session() is not None:
            layout.label(text='Available outside a session (it edits the Blender mesh)')
            return
        H.VIEW3D_PT_retopoflow_health.draw(self, context)       # the existing Topology Health panel (M20)
        layout.operator_menu_enum(H.MESH_OT_RetopoFlow_CleanupRepair.bl_idname, 'operation', text='Repair', icon='TOOL_SETTINGS')


class VIEW3D_PT_retopoquick_advanced(RQPanel, bpy.types.Panel):
    bl_label = 'Advanced'
    bl_parent_id = 'VIEW3D_PT_retopoquick'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        _draw_controls(self.layout.column(), context.window_manager.retopoquick, [c for c in GLOBAL_CONTROLS if c[0] == 'Advanced'] + ADVANCED_CONTROLS)


class VIEW3D_PT_retopoquick_keymap(RQPanel, bpy.types.Panel):
    '''The keys of the RetopoQuick tools (the former keymap editor window): LMB gestures are the tools'
    own; these are the extra keys. A change is saved and the toolbar tools take it at once.'''
    bl_label = 'Keymap'
    bl_parent_id = 'VIEW3D_PT_retopoquick'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from .native_core import native_actions
        s = context.window_manager.retopoquick
        col = self.layout.column(align=True)
        for action in native_actions():
            row = col.row(align=True)
            row.prop(s, keymap_prop_name(action), text=action.title())
            row.operator(RETOPOQUICK_OT_keymap_reset.bl_idname, text='', icon='LOOP_BACK').action = action
        self.layout.operator(RETOPOQUICK_OT_keymap_reset.bl_idname, text='Reset All', icon='LOOP_BACK').action = ''


OPERATORS = [RETOPOQUICK_OT_keymap_reset, RETOPOQUICK_OT_symmetry_add, RETOPOQUICK_OT_session_action, RETOPOQUICK_OT_session_tool, RETOPOQUICK_OT_session_symmetry]
PANELS = [VIEW3D_PT_retopoquick, VIEW3D_PT_retopoquick_tool, VIEW3D_PT_retopoquick_symmetry,
          VIEW3D_PT_retopoquick_smartfill, VIEW3D_PT_retopoquick_repair, VIEW3D_PT_retopoquick_advanced,
          VIEW3D_PT_retopoquick_keymap]


# ----------------------------------------------------------------------------- register

def register():
    global CONTROLS, GLOBAL_CONTROLS
    CONTROLS, GLOBAL_CONTROLS = _build_settings()
    bpy.utils.register_class(RetopoQuickSettings)
    bpy.types.WindowManager.retopoquick = bpy.props.PointerProperty(type=RetopoQuickSettings)
    for cls in OPERATORS: bpy.utils.register_class(cls)
    from . import native_core
    native_core.register()
    for cls in PANELS: bpy.utils.register_class(cls)
    prev = None
    for i, cls in enumerate(TOOL_CLASSES):
        bpy.utils.register_tool(cls, after={prev or 'builtin.poly_build'} if prev else None, separator=(i == 0), group=False)
        prev = cls.bl_idname
    if not bpy.app.timers.is_registered(watch_tools):
        bpy.app.timers.register(watch_tools, first_interval=0.5, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(watch_tools): bpy.app.timers.unregister(watch_tools)
    from . import native_core
    native_core.unregister()
    for cls in reversed(TOOL_CLASSES):
        try: bpy.utils.unregister_tool(cls)
        except Exception: pass
    for cls in reversed(PANELS):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
    for cls in reversed(OPERATORS):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
    if hasattr(bpy.types.WindowManager, 'retopoquick'): del bpy.types.WindowManager.retopoquick
    try: bpy.utils.unregister_class(RetopoQuickSettings)
    except Exception: pass
