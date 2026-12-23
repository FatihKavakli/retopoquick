# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''
Native Blender UI, phase 1 (see docs/milestones/NATIVE_UI_PHASE1.md):

- Edit Mode toolbar: eight WorkSpaceTools (Draw, Build, Trace, Contour, Patch, Sculpt, Relax, Anatomy).
  They are native tools (native_core, phase 3b / 3c): their keymaps call the tools' gestures as
  Blender operators; there is no modal session.
- Tool header (the bar above the 3D view): each tool's main settings (HEADER).
- Properties > Tool tab (and the 3D View sidebar Tool tab, the same panels: Blender shows the
  View3D "Tool" category in both): RetopoQuick (Retopology View, the color, Diagnostics, Smart Fill)
  > Active Tool (the active tool's real settings, in sections that open and close, and the
  Selection menu), Symmetry (the target's Mirror modifier and the symmetry display options),
  Repair and Topology Health, Advanced, Keymap.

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

# toolbar tool -> internal RQTool name (order = toolbar order)
# a toolbar icon is a Blender icon name, or the path of an icon file (.dat, colored triangles; without
# the extension). RetopoQuick's own icons: assets/icons/*.dat, made with dev/make_tool_icon.py
_ICONS = Path(__file__).resolve().parent.parent / 'assets' / 'icons'

TOOLS = [
    ('retopoquick.draw',    'PolyPen',    str(_ICONS / 'draw')),
    ('retopoquick.build',   'PolyStrips', str(_ICONS / 'build')),
    ('retopoquick.trace',   'Strokes',    str(_ICONS / 'trace')),
    ('retopoquick.contour', 'Contours',   str(_ICONS / 'contour')),
    ('retopoquick.patch',   'Patches',    str(_ICONS / 'patch')),
    ('retopoquick.sculpt',  'Tweak',      str(_ICONS / 'sculpt')),
    ('retopoquick.relax',   'Relax',      str(_ICONS / 'relax')),
    ('retopoquick.anatomy', 'Anatomy',    str(_ICONS / 'anatomy')),
]
IDNAME_TO_TOOL = {i: n for i, n, _ in TOOLS}
TOOL_TO_IDNAME = {n: i for i, n, _ in TOOLS}
FALLBACK_TOOL = 'builtin.select_box'

# options panel files (the tool's existing settings UI); Draw also shows its K Cut settings
ROOT = Path(__file__).resolve().parent.parent          # (the add-on root)
PANEL_FILES = {
    'PolyPen':    ['tools/draw/options.html', 'tools/knife/options.html'],
    'PolyStrips': ['tools/build/options.html'],
    'Strokes':    ['tools/trace/options.html'],
    'Contours':   ['tools/contour/options.html'],
    'Patches':    ['tools/patch/options.html'],
    'Tweak':      ['tools/sculpt/options.html'],
    'Relax':      ['tools/relax/options.html'],
    'Anatomy':    [],                                  # (all of them are live values, SESSION_VALUES)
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
SMART_FILL = [('bool', 'regional fill', 'Smart Fill', 'Hover an empty closed region to see a ghost fill; double-click it to create it, Esc hides it.\n'
               'Its corners follow the Split Angle of the Patch tool', None)]
# the few settings each tool shows in the tool header (the bar above the 3D view); all of them stay in the sidebar
HEADER = {
    'PolyPen':    ['polypen insert mode', 'polypen automerge'],
    'PolyStrips': ['polystrips radius', 'polystrips size method'],
    'Strokes':    ['strokes radius', 'strokes span insert mode'],
    'Contours':   ['contours mode', 'contours count'],
    'Patches':    ['patches angle'],
    'Tweak':      ['tweak brush mode', 'tweak radius', 'tweak strength', 'tweak falloff'],
    'Relax':      ['relax radius', 'relax strength', 'relax falloff'],
}
# the sidebar groups a tool's settings into sections that open and close (a tool with few settings shows them all);
# a heading not listed here is its own section. They start closed: the main settings are in the header.
FLAT_UP_TO = 8
SECTION_OF = {
    'Brush Type': 'Brush',
    'Transform': 'Masking', 'Surface': 'Masking', 'Boundary': 'Masking', 'Symmetry': 'Masking',
    'Occluded': 'Masking', 'Selected': 'Masking',
    'Method': 'Algorithm', 'Iterations': 'Algorithm', 'Edge': 'Algorithm', 'Face': 'Algorithm', 'Experimental': 'Algorithm',
    'Snap Stroke': 'Snapping', 'Automerge': 'Snapping',
}


# tool actions drawn at the top of a sidebar section (they act on its settings)
SECTION_ACTIONS = {('Relax', 'Algorithm'): {'reset_algorithm_options', 'disable_all_options'}}
# live values of a tool drawn in a sidebar section instead of at the top
SECTION_VALUES = {('Contours', 'Guide Advanced'): {'guide_interpolation', 'guide_adaptive', 'guide_offset', 'guide_smoothing', 'guide_orientation'}}


def section_of(heading):
    return SECTION_OF.get(heading, heading or 'Settings')
ADVANCED = [
    ('int',   'action dist', 'Action Distance', 'Pixels from the mouse within which tools act on geometry', (1, 200)),
    ('int',   'select dist', 'Select Distance', 'Pixels from the mouse within which geometry is selected', (1, 200)),
]
# the former options window: its settings go to Advanced, by section. Not taken: what only the removed
# in-viewport interface used (hiding Blender's header / panels, its tooltips), and what Symmetry shows
OPTIONS_WINDOW = 'ui/advanced_options.html'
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
    cs = parse_panels(PANEL_FILES.get(name, []), [list(b) for b in BRUSH.get(name, [])])
    return [(('Cut', *c[1:3], 'Automerge Cuts', *c[4:]) if c[2] == 'knife automerge' else c) for c in cs]   # (K Cut's own)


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
        for attr, kind, label, tip, lo, hi in vals: ann[session_prop_name(tool, attr)] = _make_session_prop(tool, attr, kind, label, tip, lo, hi)
    from ..core.context import native_actions
    for action in native_actions(): ann[keymap_prop_name(action)] = _make_keymap_prop(action)
    from . import presets
    ann.update(presets.annotations())
    from . import anatomy_presets
    ann.update(anatomy_presets.annotations())
    RetopoQuickSettings.__annotations__ = ann
    return ctl, glob


CONTROLS, GLOBAL_CONTROLS, ADVANCED_CONTROLS = {}, [], []


# ----------------------------------------------------------------------------- keymap (the former keymap editor window)

MODS = ('CTRL', 'SHIFT', 'ALT', 'OSKEY')
SUFFIXES = ('CLICK', 'DRAG', 'DOUBLE')


def keymap_prop_name(action): return 'k_' + re.sub(r'[^a-z0-9]+', '_', action.lower())


def _valid_key(k):
    from ..core.context import _event_types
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
    from ..core.context import RQToolContext
    RQToolContext.free_instance()                 # (its user actions read the keymap when made)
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

JOINTS = [('ELBOW', 'Elbow', 'Elbow: a sleeve whose cap has a 5-pole on either side of the tip'),
          ('KNEE', 'Knee', 'Knee: a sleeve whose cap is a ring of quads around the kneecap')]
_preset_items = {}                      # name -> item: Blender needs the texts of a changing enum to stay alive


def _joints():
    '''The joints and the user's presets.'''
    from ..core import anatomy_presets
    from ..tools.anatomy.tool import PRESET
    return JOINTS + [_preset_items.setdefault(n, (PRESET + n, n, 'Your preset')) for n in anatomy_presets.usable()]


def enum_items(items):
    '''The items of an enum of SESSION_VALUES, where a function makes the ones that change.'''
    return items() if callable(items) else items


# (tool, attribute, kind, label, tooltip, min, max): the tool's own attribute (its setter re-solves / rebuilds);
# an enum has its items, or a function that makes them, in the place of min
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
    'Contours':   [('guide_rings', 'int', 'Rings', 'Rings along the guide curve; the spacing is kept when the curve gets longer (also Alt Wheel, Alt = / -)', 2, 500),
                   ('guide_count', 'int', 'Radial Count', 'Vertices around every ring (also Shift Wheel, = / -)', 3, 500),
                   ('guide_twist', 'float', 'Twist', 'Degrees the rings turn from the start of the curve to its end', -180, 180),
                   ('guide_closed', 'bool', 'Closed', 'Join the end of the curve to its start (three points or more)', None, None),
                   ('guide_interpolation', 'enum', 'Interpolation', 'How the curve goes from point to point',
                    [('SMOOTH', 'Smooth', 'A smooth curve through the points'), ('LINEAR', 'Linear', 'Straight lines between the points')], None),
                   ('guide_adaptive', 'float', 'Adaptive', 'More rings where the curve bends', 0.0, 1.0),
                   ('guide_offset', 'float', 'Surface Offset', 'Distance of the vertices from the source', -1000.0, 1000.0),
                   ('guide_smoothing', 'float', 'Smoothing', 'Smooths along the curve; the vertices stay on the source', 0.0, 1.0),
                   ('guide_orientation', 'enum', 'Orientation', 'Direction the sections are cut in',
                    [('CURVE', 'Curve', 'Across the curve'), ('X', 'X', 'Across the X axis of the object'),
                     ('Y', 'Y', 'Across the Y axis of the object'), ('Z', 'Z', 'Across the Z axis of the object')], None),
                   ('var_cut_count', 'int', 'Cut Count', 'Vertices around the selected loop', 3, 500)],
    'Strokes':    [('cross_count', 'int', 'Cross Count', 'Edges across the strip just made', 1, 500),
                   ('loop_count', 'int', 'Loop Count', 'Loops along the strip just made', 1, 500)],
    'Anatomy':    [('anatomy_type', 'enum', 'Joint', 'The body part or one of your presets', lambda: _joints(), None),
                   *((f'anatomy_count_{i}', 'int', f'Loops {i}', 'How many edges of the preset lie side by side here' + tip, 1, 64)
                     for i, tip in enumerate((' (also Alt Wheel)', ' (also Shift Wheel, = / -)', '', ''), 1)),
                   ('anatomy_rows', 'int', 'Rings', 'Rings from the upper to the lower end, on the side without extra loops (also Alt Wheel)', 3, 64),
                   ('anatomy_segments', 'int', 'Segments', 'Vertices around the limb (also Shift Wheel, = / -)', 6, 256),
                   ('anatomy_extra', 'enum', 'Pattern', 'How the loops run over the joint',
                    [('EXTRA_-1', 'Cap', 'A ring of quads around the tip of the elbow or the kneecap'), ('EXTRA_0', 'Plain Rings', 'The same loops all around'), ('EXTRA_2', '2 Extra Loops', 'Two loops more on one side of the joint'),
                     ('EXTRA_4', '4 Extra Loops', 'Four loops more on one side of the joint')], None),
                   ('anatomy_side', 'enum', 'Pattern Side', 'Where the cap or the extra loops are',
                    [('OUTER', 'Outer', 'Over the tip of the elbow or the kneecap'), ('INNER', 'Inner', 'Through the crease')], None),
                   ('anatomy_arc', 'int', 'Outer Arc', 'Columns with the cap or extra loops, 0 for half of the segments', 0, 254),
                   ('anatomy_offset', 'float', 'Surface Offset', 'Distance of the vertices from the source', -1000.0, 1000.0),
                   ('anatomy_smooth', 'float', 'Smoothing', 'Evens out the quads; the vertices stay on the source', 0.0, 1.0),
                   ('anatomy_triangle', 'bool', 'Allow Triangle', 'Join a loop whose vertex count is odd against Segments with one triangle', None, None)],
}
# the live values that are a tool's main settings: also in the bar at the bottom of the view and, for a tool without
# HEADER settings, in the tool header
LIVE = {
    'Contours': ('guide_rings', 'guide_count'),
    'Anatomy':  ('anatomy_type', 'anatomy_count_1', 'anatomy_count_2', 'anatomy_count_3', 'anatomy_count_4', 'anatomy_rows', 'anatomy_segments', 'anatomy_extra'),
}
# (tool, method, argument, label, icon): buttons of the old panels (SECTION_ACTIONS: drawn in that section)
SESSION_ACTIONS = {
    'Patches':  [('fill_patch', None, 'Create Patch', 'CHECKMARK'), ('autofill', None, 'Auto Fill', 'AUTO'),
                 ('toggle_interpolation', None, 'Toggle Interpolation', 'IPO_BEZIER'), ('reset_corners', None, 'Reset Corners', 'LOOP_BACK')],
    'Contours': [('guide_apply', None, 'Apply', 'CHECKMARK'), ('guide_new', None, 'New Curve', 'ADD'),
                 ('guide_next', None, 'Edit Curve', 'CURVE_DATA'), ('guide_delete', None, 'Delete Curve', 'TRASH'),
                 ('twist_selected', -1, 'Twist Left', 'TRIA_LEFT'), ('twist_selected', 1, 'Twist Right', 'TRIA_RIGHT')],
    'Relax':    [('reset_algorithm_options', None, 'Reset', 'LOOP_BACK'), ('disable_all_options', None, 'Disable All', 'X')],
    'Anatomy':  [('anatomy_commit', None, 'Create', 'CHECKMARK'), ('anatomy_cancel', None, 'Cancel', 'X'),
                 ('anatomy_from_selection', None, 'From Selection', 'FACESEL'), ('anatomy_flip', None, 'Flip Ends', 'ARROW_LEFTRIGHT')],
}


def session_tool(name=None):
    '''The native tool context's active tool (if it is `name`): its live values and actions.'''
    from ..core.context import RQToolContext
    rf = RQToolContext.instance
    t = getattr(rf, 'rftool', None) if rf is not None else None
    return t if t is not None and (name is None or t.name == name) else None


def session_prop_name(tool, attr): return f's_{tool}_{attr}'


def _make_session_prop(tool, attr, kind, label, tip, lo, hi):
    values = lambda: [i[0] for i in enum_items(lo)]
    cast = {'int': int, 'float': float, 'bool': bool, 'enum': lambda v: values().index(v)}[kind]
    zero = 0 if kind == 'enum' else cast(0)
    def get(self):
        t = session_tool(tool)
        try: return cast(getattr(t, attr)) if t is not None else zero
        except Exception: return zero
    def set(self, v):
        t = session_tool(tool)
        if t is None: return
        try:
            setattr(t, attr, values()[v] if kind == 'enum' else cast(v))
            from ..lib.blender import tag_redraw_all
            # the change is written to the edit mesh and is one Blender undo step
            from ..core.context import RQToolContext
            rq = RQToolContext.instance
            if rq is not None:
                rq.write()
                try: bpy.ops.ed.undo_push(message=f'RetopoQuick {label}')
                except Exception as e: print(f'RetopoQuick: undo step: {e}')
            tag_redraw_all('RetopoQuick panel value')
        except Exception as e:
            print(f'RetopoQuick: {tool}.{attr}: {e}')
    if kind == 'enum': return EnumProperty(name=label, description=tip, items=(lambda self, context: lo()) if callable(lo) else lo, get=get, set=set)
    if kind == 'bool': return BoolProperty(name=label, description=tip, get=get, set=set)
    return (FloatProperty if kind == 'float' else IntProperty)(name=label, description=tip, min=lo, max=hi, get=get, set=set)


# ----------------------------------------------------------------------------- toolbar tools

def _is_native(name):
    from ..core.context import NATIVE_TOOLS
    return name in NATIVE_TOOLS


def _native_keymap(name):
    from ..core.context import tool_keymap
    return tool_keymap(name) if _is_native(name) else ()


def _make_tool(idname, name, icon):
    label = identity.tool_label(name)
    desc = identity.tool_description(name)
    return type(f'RETOPOQUICK_TOOL_{label}', (bpy.types.WorkSpaceTool,), {
        'bl_space_type': 'VIEW_3D', 'bl_context_mode': 'EDIT_MESH',
        'bl_idname': idname, 'bl_label': label,
        'bl_description': f'{desc}.' if _is_native(name) else f'{desc}.\nStarts {identity.PRODUCT_NAME} with {label}',
        'bl_icon': icon, 'bl_widget': None,
        'draw_settings': lambda context, layout, tool: draw_header_settings(name, context, layout),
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


def watch_tools():
    """Timer: the native tool context goes when the toolbar shows another tool (it holds the source
    BVH and the tools); Blender has no "tool deactivated" callback."""
    try:
        from ..core import context as native_core
        RQToolContext = native_core.RQToolContext
        if RQToolContext.instance is not None and not native_core.HELD:
            if IDNAME_TO_TOOL.get(active_tool_idname(bpy.context)) not in native_core.NATIVE_TOOLS:
                RQToolContext.free_instance()
    except Exception as e:
        print(f'RetopoQuick: tool watcher: {e}')
    return 0.25


# ----------------------------------------------------------------------------- panels (Properties > Tool tab, sidebar Tool tab)

class RQPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Tool'
    bl_context = '.mesh_edit'


class VIEW3D_PT_retopoquick(RQPanel, bpy.types.Panel):
    bl_label = identity.PRODUCT_NAME

    def draw_header_preset(self, context):
        self.layout.operator('retopoquick.how_to_use', text='', icon='HELP', emboss=False).page = ''

    def draw(self, context):
        layout = self.layout
        s = context.window_manager.retopoquick
        col = layout.column(align=True)
        from . import retopology_view
        retopology_view.draw_button(col, context)
        if prop_name('color theme') in RetopoQuickSettings.__annotations__:
            col.row(align=True).prop(s, prop_name('color theme'), expand=True)   # (the main color)
        row = layout.row(align=True)
        from . import topology_diagnostics
        topology_diagnostics.draw_toggle(row, context)
        row.prop(s, prop_name('regional fill'), text='Smart Fill', icon='MOD_REMESH', toggle=True)
        if _active_tool_name(context) is None:
            layout.label(text='Choose a RetopoQuick tool in the toolbar', icon='INFO')


def _active_tool_name(context):
    return IDNAME_TO_TOOL.get(active_tool_idname(context))


def _draw_controls(layout, settings, controls, heading=None):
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


def header_controls(name):
    '''The controls of a tool's HEADER keys, in that order (the tool header and the bar in the view).'''
    controls = {c[2]: c for c in CONTROLS.get(name, [])}
    return [controls[key] for key in HEADER.get(name, []) if key in controls and prop_name(key) in RetopoQuickSettings.__annotations__]


def draw_header_settings(name, context, layout):
    '''The tool header (the bar above the 3D view): the tool's main settings (HEADER).'''
    s = getattr(context.window_manager, 'retopoquick', None)
    if s is None: return
    for _, _, key, label, _, _ in header_controls(name): layout.prop(s, prop_name(key), text=label)
    if not HEADER.get(name) and session_tool(name) is not None:
        _draw_values(layout, s, session_tool(name), [v for v in SESSION_VALUES.get(name, ()) if v[0] in LIVE.get(name, ())])
    from . import presets
    if name in presets.TOOLS: presets.draw_header_menu(layout, name)


def _sections(controls):
    '''[(section, [controls])] in order; consecutive headings of one section are one section.'''
    out = []
    for c in controls:
        sec = section_of(c[0])
        if out and out[-1][0] == sec: out[-1][1].append(c)
        else: out.append((sec, [c]))
    return out


def sidebar_controls(name):
    '''The settings the Active Tool panel shows: the header ones are left out (Blender draws them
    right above it, in the header and at the top of the Tool tab).'''
    head = set(HEADER.get(name, []))
    return [c for c in CONTROLS.get(name, []) if c[2] not in head]


def _section(layout, name, sec, closed=True):
    header, body = layout.panel(f'retopoquick_{name.lower()}_{re.sub(r"[^a-z0-9]+", "_", sec.lower())}', default_closed=closed)
    header.label(text=sec)
    return body


def _section_methods(name):
    return set().union(*[m for (t, _), m in SECTION_ACTIONS.items() if t == name])


def _draw_section_actions(layout, name, sec):
    methods = SECTION_ACTIONS.get((name, sec))
    if not methods or session_tool(name) is None: return
    row = layout.row(align=True)
    for method, arg, label, icon in SESSION_ACTIONS.get(name, []):
        if method in methods:
            op = row.operator(RETOPOQUICK_OT_tool_action.bl_idname, text=label, icon=icon)
            op.tool, op.method = name, method


def _draw_tool_settings(layout, settings, name, controls):
    from . import presets
    if name in presets.TOOLS:                       # (first, open: the presets the user makes)
        body = _section(layout, name, 'Presets', closed=False)
        if body is not None: presets.draw_list(body, settings, name)
    if len(controls) <= FLAT_UP_TO:
        _draw_controls(layout.column(), settings, controls)
        return
    t = session_tool(name)
    for sec, cs in _sections(controls):
        attrs = SECTION_VALUES.get((name, sec), ())
        if attrs and t is not None and not any(_panel_state(t, a)[0] for a in attrs): continue
        body = _section(layout, name, sec)
        if body is None: continue
        _draw_section_actions(body, name, sec)
        if t is not None: _draw_values(body.column(), settings, t, [v for v in SESSION_VALUES.get(name, []) if v[0] in attrs])
        _draw_controls(body.column(), settings, cs, heading=sec)   # (no label repeating the section)


class RETOPOQUICK_MT_selection(bpy.types.Menu):
    '''The mesh actions on the selection (P / Alt P / Shift Alt P / Shift S with a RetopoQuick tool)'''
    bl_idname = 'RETOPOQUICK_MT_selection'
    bl_label = 'Selection'

    def draw(self, context):
        from ..core.context import ACTIONS
        for a, label, _, icon in ACTIONS:
            self.layout.operator('retopoquick.mesh_action', text=label, icon=icon).action = a


def _panel_state(t, attr):
    '''(shown, enabled) of a live value or an action of the tool.'''
    state = getattr(t, 'panel_state', None)
    if state is not None: return state(attr)
    return True, True


def session_label(t, attr, label):
    '''The label of a live value; a tool can have its own.'''
    own = getattr(t, 'panel_label', None)
    return own(attr, label) if own else label


def _draw_values(layout, s, t, values):
    '''Live values of the tool, greyed out where they do not apply.'''
    for attr, kind, label, tip, lo, hi in values:
        shown, enabled = _panel_state(t, attr)
        if not shown: continue
        bv = getattr(t, ('_' + attr) if attr.startswith('var_') else ('_var_' + attr), None)   # the tool's own enable state
        row = layout.row(); row.enabled = enabled and not getattr(bv, 'disabled', False)
        row.prop(s, session_prop_name(t.name, attr), text=session_label(t, attr, label))


def _draw_session(layout, s, name):
    '''The live values and actions of the tool (they need its native tool context).'''
    t = session_tool(name)
    if t is None: return
    in_section = set().union(*[v for (n, _), v in SECTION_VALUES.items() if n == name])
    values = [v for v in SESSION_VALUES.get(name, []) if v[0] not in in_section]
    actions = [a for a in SESSION_ACTIONS.get(name, []) if a[0] not in _section_methods(name) and _panel_state(t, a[0])[0]]
    if not (values or actions): return
    box = layout.box()
    _draw_values(box, s, t, values)
    if actions:
        grid = box.grid_flow(columns=2, align=True, even_columns=True)
        for method, arg, label, icon in actions:
            cell = grid.row(align=True); cell.enabled = _panel_state(t, method)[1]
            op = cell.operator(RETOPOQUICK_OT_tool_action.bl_idname, text=label, icon=icon)
            op.tool, op.method = name, method
            if arg is not None: op.arg, op.has_arg = arg, True


class VIEW3D_PT_retopoquick_tool(RQPanel, bpy.types.Panel):
    bl_label = ''                     # (the header shows the active tool's name)
    bl_parent_id = 'VIEW3D_PT_retopoquick'

    @classmethod
    def poll(cls, context): return _active_tool_name(context) is not None

    def draw_header(self, context):
        name = _active_tool_name(context)
        self.layout.label(text=identity.tool_label(name) if name else 'Active Tool')

    def draw_header_preset(self, context):
        name = _active_tool_name(context)
        if not name: return
        row = self.layout.row(align=True)
        row.menu(RETOPOQUICK_MT_selection.bl_idname, text='', icon='RESTRICT_SELECT_OFF')
        row.operator('retopoquick.how_to_use', text='', icon='HELP', emboss=False).page = identity.tool_label(name)   # (the guide at this tool)

    def draw(self, context):
        name = _active_tool_name(context)
        layout = self.layout
        if not name:
            layout.label(text='No RetopoQuick tool is active')
            return
        s = context.window_manager.retopoquick
        _draw_session(layout, s, name)
        if name == 'Anatomy':
            from . import anatomy_presets
            anatomy_presets.draw(layout, s)
        controls = sidebar_controls(name)
        if controls: _draw_tool_settings(layout, s, name, controls)
        elif not CONTROLS.get(name): layout.label(text='This tool has no settings')


def _target_object(context):
    return context.edit_object


class RETOPOQUICK_OT_tool_action(bpy.types.Operator):
    """Run this action of the active RetopoQuick tool"""
    bl_idname = 'retopoquick.tool_action'
    bl_label = 'RetopoQuick Tool Action'
    bl_options = {'INTERNAL'}
    tool: bpy.props.StringProperty()
    method: bpy.props.StringProperty()
    arg: bpy.props.IntProperty(default=0)
    has_arg: bpy.props.BoolProperty(default=False)

    @classmethod
    def poll(cls, context): return session_tool() is not None      # (the native tool context's tool)

    def execute(self, context):
        allowed = {m for acts in SESSION_ACTIONS.values() for m, *_ in acts}
        t = session_tool(self.tool)
        if t is None or self.method not in allowed: return {'CANCELLED'}
        fn = getattr(t, self.method)
        fn(self.arg) if self.has_arg else fn()
        from ..lib.blender import tag_redraw_all
        # written to the edit mesh; this operator is not an undo step itself, so one is pushed
        from ..core.context import RQToolContext
        rq = RQToolContext.instance
        if rq is not None:
            rq.write()
            try: bpy.ops.ed.undo_push(message=f'RetopoQuick {self.method}')
            except Exception as e: print(f'RetopoQuick: undo step: {e}')
        tag_redraw_all('RetopoQuick panel action')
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


class VIEW3D_PT_retopoquick_repair(RQPanel, bpy.types.Panel):
    bl_label = 'Repair and Topology Health'
    bl_parent_id = 'VIEW3D_PT_retopoquick'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from .. import operators as H
        layout = self.layout
        H.VIEW3D_PT_retopoquick_health.draw(self, context)       # the existing Topology Health panel (M20)
        layout.operator_menu_enum(H.RETOPOQUICK_OT_helper_cleanup_repair.bl_idname, 'operation', text='Repair', icon='TOOL_SETTINGS')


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
        from ..core.context import native_actions
        s = context.window_manager.retopoquick
        col = self.layout.column(align=True)
        for action in native_actions():
            row = col.row(align=True)
            row.prop(s, keymap_prop_name(action), text=action.title())
            row.operator(RETOPOQUICK_OT_keymap_reset.bl_idname, text='', icon='LOOP_BACK').action = action
        self.layout.operator(RETOPOQUICK_OT_keymap_reset.bl_idname, text='Reset All', icon='LOOP_BACK').action = ''


from .help import CLASSES as _HELP_CLASSES
OPERATORS = [RETOPOQUICK_OT_keymap_reset, RETOPOQUICK_OT_symmetry_add, RETOPOQUICK_OT_tool_action,
             RETOPOQUICK_MT_selection] + _HELP_CLASSES
PANELS = [VIEW3D_PT_retopoquick, VIEW3D_PT_retopoquick_tool, VIEW3D_PT_retopoquick_symmetry,
          VIEW3D_PT_retopoquick_repair, VIEW3D_PT_retopoquick_advanced,
          VIEW3D_PT_retopoquick_keymap]


# ----------------------------------------------------------------------------- register

def register():
    global CONTROLS, GLOBAL_CONTROLS
    CONTROLS, GLOBAL_CONTROLS = _build_settings()
    from . import presets
    for cls in presets.CLASSES: bpy.utils.register_class(cls)      # (the settings hold the preset items)
    bpy.utils.register_class(RetopoQuickSettings)
    bpy.types.WindowManager.retopoquick = bpy.props.PointerProperty(type=RetopoQuickSettings)
    for cls in OPERATORS: bpy.utils.register_class(cls)
    from ..core import context as native_core
    native_core.register()
    from . import retopology_view
    retopology_view.register()
    from . import topology_diagnostics
    topology_diagnostics.register()
    for cls in PANELS: bpy.utils.register_class(cls)
    prev = None
    for i, cls in enumerate(TOOL_CLASSES):
        bpy.utils.register_tool(cls, after={prev or 'builtin.poly_build'} if prev else None, separator=(i == 0), group=False)
        prev = cls.bl_idname
    presets.register()
    from . import tool_pie
    tool_pie.register()                 # (R held in Edit Mode: the tools pie)
    from . import tool_bar
    tool_bar.register()                 # (the tool's main settings at the bottom of the view)
    from ..tools.anatomy import gizmos
    gizmos.register()
    from . import anatomy_presets
    anatomy_presets.register()
    if not bpy.app.timers.is_registered(watch_tools):
        bpy.app.timers.register(watch_tools, first_interval=0.5, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(watch_tools): bpy.app.timers.unregister(watch_tools)
    from . import anatomy_presets
    anatomy_presets.unregister()
    from ..tools.anatomy import gizmos
    gizmos.unregister()
    from . import tool_bar
    tool_bar.unregister()
    from . import tool_pie
    tool_pie.unregister()
    from ..core import context as native_core
    native_core.unregister()
    from . import retopology_view
    retopology_view.unregister()
    from . import topology_diagnostics
    topology_diagnostics.unregister()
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
    from . import presets
    presets.unregister()
    for cls in reversed(presets.CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
