# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''
Brush presets of Sculpt and Relax: a list the user grows, names and orders.

The list is the option '<tool> presets' ([{'name', 'radius', 'strength', 'falloff'}]): one source
of truth, saved with the other options. The sidebar shows it as a Blender list (UIList); the list
needs a collection, so the window manager has one item per preset (`sync` keeps the count right)
and an item's name reads and writes the option.
'''

import re

import bpy
from bpy.app.handlers import persistent

from ..config.brush_presets import (TOOLS, presets, is_current, add, remove, save, apply, move, rename,
                                   reset_brush)

_quiet = False                                           # (an index set by an operator does not apply the preset)


# ----------------------------------------------------------------------------- the list in the sidebar

_ITEM_PATH = re.compile(r'(\w+)_presets\[(\d+)\]')


def _where(item):
    m = _ITEM_PATH.search(item.path_from_id())
    tool = next(t for t, k in TOOLS.items() if k == m.group(1))
    return tool, int(m.group(2))


def _get_name(self):
    tool, i = _where(self)
    items = presets(tool)
    return items[i]['name'] if i < len(items) else ''


def _set_name(self, v):
    rename(*_where(self), v)


class RQPresetItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name='Name', description='Double-click to rename', get=_get_name, set=_set_name)


def _make_index(tool):
    def update(self, context):
        if not _quiet: apply(tool, getattr(self, f'{TOOLS[tool]}_preset_index'))
    return bpy.props.IntProperty(name='Preset', description='Click a preset to use it', default=0, min=0, update=update)


def annotations():
    '''The settings' properties of the lists (added to RetopoQuickSettings).'''
    ann = {}
    for tool, k in TOOLS.items():
        ann[f'{k}_presets'] = bpy.props.CollectionProperty(type=RQPresetItem)
        ann[f'{k}_preset_index'] = _make_index(tool)
    return ann


def set_index(s, tool, i):
    global _quiet
    _quiet = True
    try: setattr(s, f'{TOOLS[tool]}_preset_index', max(0, i))
    finally: _quiet = False


def sync(wm=None):
    '''One collection item per preset (the items hold nothing; their names read the option).'''
    wm = wm or bpy.context.window_manager
    s = getattr(wm, 'retopoquick', None)
    if s is None: return
    for tool, k in TOOLS.items():
        coll, n = getattr(s, f'{k}_presets'), len(presets(tool))
        while len(coll) < n: coll.add()
        while len(coll) > n: coll.remove(len(coll) - 1)
        if getattr(s, f'{k}_preset_index') >= max(n, 1): set_index(s, tool, n - 1)


class RETOPOQUICK_UL_presets(bpy.types.UIList):
    '''The brush presets: click to use, double-click to rename'''
    bl_idname = 'RETOPOQUICK_UL_presets'

    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index=0, flt_flag=0):
        tool, i = _where(item)
        items = presets(tool)
        if i >= len(items): return
        p = items[i]
        row = layout.row(align=True)
        row.prop(item, 'name', text='', emboss=False, icon='CHECKMARK' if is_current(tool, p) else 'BRUSH_DATA')
        sub = row.row(align=True)
        sub.alignment = 'RIGHT'
        sub.active = False
        sub.label(text=f'{int(p["radius"])}px  {float(p["strength"]):.2f}  {float(p["falloff"]):.1f}')


ACTIONS = {
    'ADD':    ('ADD',             'Add the current brush as a new preset'),
    'REMOVE': ('REMOVE',          'Delete the selected preset'),
    'SAVE':   ('FILE_REFRESH',    'Save the current brush into the selected preset'),
    'UP':     ('TRIA_UP',         'Move the selected preset up'),
    'DOWN':   ('TRIA_DOWN',       'Move the selected preset down'),
    'APPLY':  ('BRUSH_DATA',      'Use this preset'),
    'RESET':  ('LOOP_BACK',       'Reset the brush to its default size, strength and falloff'),
}


class RETOPOQUICK_OT_preset(bpy.types.Operator):
    '''A brush preset action'''
    bl_idname = 'retopoquick.preset'
    bl_label = 'Brush Preset'
    bl_options = {'INTERNAL'}
    tool: bpy.props.StringProperty()
    action: bpy.props.EnumProperty(items=[(a, a.title(), d) for a, (_, d) in ACTIONS.items()])
    index: bpy.props.IntProperty(default=-1)          # (-1: the selected one)

    @classmethod
    def description(cls, context, props): return ACTIONS[props.action][1]

    @classmethod
    def poll(cls, context): return getattr(context.window_manager, 'retopoquick', None) is not None

    def execute(self, context):
        if self.tool not in TOOLS: return {'CANCELLED'}
        s = context.window_manager.retopoquick
        sel = self.index if self.index >= 0 else getattr(s, f'{TOOLS[self.tool]}_preset_index')
        a, t = self.action, self.tool
        if a == 'ADD': sel = add(t)
        elif a == 'REMOVE': remove(t, sel); sel = min(sel, len(presets(t)) - 1)
        elif a == 'SAVE': save(t, sel)
        elif a in ('UP', 'DOWN'): sel = move(t, sel, -1 if a == 'UP' else 1)
        elif a == 'APPLY': apply(t, sel)
        elif a == 'RESET': reset_brush(t)
        sync(context.window_manager)
        set_index(s, t, sel)
        from ..lib.blender import tag_redraw_all
        tag_redraw_all('RetopoQuick preset')
        return {'FINISHED'}


class RETOPOQUICK_MT_presets(bpy.types.Menu):
    '''The brush presets of the active tool (the tool header)'''
    bl_idname = 'RETOPOQUICK_MT_presets'
    bl_label = 'Presets'

    def draw(self, context):
        from .interface import _active_tool_name
        tool = _active_tool_name(context)
        if tool not in TOOLS: return
        layout = self.layout
        for i, p in enumerate(presets(tool)):
            op = layout.operator(RETOPOQUICK_OT_preset.bl_idname, text=p['name'], icon='CHECKMARK' if is_current(tool, p) else 'BRUSH_DATA')
            op.tool, op.action, op.index = tool, 'APPLY', i
        if presets(tool): layout.separator()
        op = layout.operator(RETOPOQUICK_OT_preset.bl_idname, text='Add Current Brush', icon='ADD')
        op.tool, op.action = tool, 'ADD'


class RETOPOQUICK_MT_preset_specials(bpy.types.Menu):
    '''More preset actions'''
    bl_idname = 'RETOPOQUICK_MT_preset_specials'
    bl_label = 'Preset Actions'

    def draw(self, context):
        from .interface import _active_tool_name
        tool = _active_tool_name(context)
        if tool not in TOOLS: return
        for a, text in (('SAVE', 'Save Brush to Selected Preset'), ('RESET', 'Reset Brush to Defaults')):
            sub = self.layout.row()
            sub.enabled = a != 'SAVE' or bool(presets(tool))
            op = sub.operator(RETOPOQUICK_OT_preset.bl_idname, text=text, icon=ACTIONS[a][0])
            op.tool, op.action = tool, a


def draw_list(layout, s, tool):
    '''The preset list with its buttons (the sidebar, Presets section).'''
    k = TOOLS[tool]
    row = layout.row()
    row.template_list(RETOPOQUICK_UL_presets.bl_idname, k, s, f'{k}_presets', s, f'{k}_preset_index', rows=4)
    col = row.column(align=True)
    def btn(c, a):
        op = c.operator(RETOPOQUICK_OT_preset.bl_idname, text='', icon=ACTIONS[a][0])
        op.tool, op.action = tool, a
    has = bool(presets(tool))
    btn(col, 'ADD')
    sub = col.column(align=True); sub.enabled = has; btn(sub, 'REMOVE')
    col.separator()
    col.menu(RETOPOQUICK_MT_preset_specials.bl_idname, text='', icon='DOWNARROW_HLT')
    col.separator()
    sub = col.column(align=True); sub.enabled = len(presets(tool)) > 1; btn(sub, 'UP'); btn(sub, 'DOWN')
    if not has:
        layout.label(text='+ adds the current brush as a preset', icon='INFO')


def draw_header_menu(layout, tool):
    '''The tool header: a Presets menu (shows the preset in use).'''
    name = next((p['name'] for p in presets(tool) if is_current(tool, p)), 'Presets')
    row = layout.row()
    row.ui_units_x = 7
    row.menu(RETOPOQUICK_MT_presets.bl_idname, text=name, icon='PRESET')


@persistent
def _on_load(*_):
    try: sync()
    except Exception as e: print(f'RetopoQuick presets: {e}')


def _first_sync():
    _on_load(); return None


CLASSES = [RQPresetItem, RETOPOQUICK_UL_presets, RETOPOQUICK_OT_preset, RETOPOQUICK_MT_presets, RETOPOQUICK_MT_preset_specials]


def register():
    if _on_load not in bpy.app.handlers.load_post: bpy.app.handlers.load_post.append(_on_load)
    bpy.app.timers.register(_first_sync, first_interval=0.1)


def unregister():
    if _on_load in bpy.app.handlers.load_post: bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(_first_sync): bpy.app.timers.unregister(_first_sync)
