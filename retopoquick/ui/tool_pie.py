# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''
R in Edit Mode: a tap is Blender's Rotate as always; held, a pie menu of the RetopoQuick tools
opens (pick one and go on working). Added to the add-on's Mesh keymap, so it works with any tool.
'''

import bpy

from ..config import identity

HOLD = 0.22                      # seconds: shorter is a tap (Rotate)
_keymaps = []
_icons = {}                      # .dat path -> icon value (the toolbar's own icons)


def _icon(path):
    if path not in _icons:
        try: _icons[path] = bpy.app.icons.new_triangles_from_file(path + '.dat')
        except Exception: _icons[path] = 0
    return _icons[path]


class RETOPOQUICK_MT_tool_pie(bpy.types.Menu):
    '''The RetopoQuick tools'''
    bl_idname = 'RETOPOQUICK_MT_tool_pie'
    bl_label = 'RetopoQuick'

    def draw(self, context):
        from .interface import TOOLS, active_tool_idname
        pie = self.layout.menu_pie()
        cur = active_tool_idname(context)
        for idname, name, icon in TOOLS:       # (pie order: W, E, S, N, NW, NE, SW)
            v = _icon(icon)
            kw = {'icon_value': v} if v else {'icon': 'TOOL_SETTINGS'}
            op = pie.operator('wm.tool_set_by_id', text=identity.tool_label(name), depress=idname == cur, **kw)
            op.name = idname
        pie.operator('wm.tool_set_by_id', text='Select Box', icon='RESTRICT_SELECT_OFF').name = 'builtin.select_box'


class RETOPOQUICK_OT_tool_pie(bpy.types.Operator):
    '''Tap: rotate. Hold: the RetopoQuick tools pie'''
    bl_idname = 'retopoquick.tool_pie'
    bl_label = 'RetopoQuick Tool Pie'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context): return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        self.key = event.type
        self.timer = context.window_manager.event_timer_add(0.02, window=context.window)
        self.t = 0.0
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _end(self, context):
        context.window_manager.event_timer_remove(self.timer)

    def modal(self, context, event):
        if event.type == self.key and event.value == 'RELEASE':          # a tap: Blender's Rotate
            self._end(context)
            bpy.ops.transform.rotate('INVOKE_DEFAULT')
            return {'FINISHED'}
        if event.type == 'TIMER':
            self.t += 0.02
            if self.t >= HOLD:
                self._end(context)
                bpy.ops.wm.call_menu_pie(name=RETOPOQUICK_MT_tool_pie.bl_idname)
                return {'FINISHED'}
        return {'RUNNING_MODAL'}                                          # (key repeats and the rest wait)


CLASSES = [RETOPOQUICK_MT_tool_pie, RETOPOQUICK_OT_tool_pie]


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None: return                  # (background mode)
    km = kc.keymaps.new(name='Mesh', space_type='EMPTY')
    _keymaps.append((km, km.keymap_items.new(RETOPOQUICK_OT_tool_pie.bl_idname, 'R', 'PRESS')))


def unregister():
    for km, kmi in _keymaps:
        try: km.keymap_items.remove(kmi)
        except Exception: pass
    _keymaps.clear()
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
