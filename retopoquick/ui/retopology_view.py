# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''
Retopology View: one toggle for a view made for retopology.

- the 3D Views: Solid shading with object colors, no specular highlights (the sources reflected
  too much), no floor grid, no X / Y / Z axes (as in Sculpt Mode), no extras, 3D cursor or object
  origins, Blender's Retopology overlay on
- the other visible objects (the model): dark
- the retopology meshes (the objects in Edit Mode): the color theme's color (Orange: RetopoQuick's main
  color), always in front

Turning it off puts back what it changed. What it changed is kept in the scene (so it can be
put back after the file is saved and opened again); a value the user changed in the meantime is
left as the user set it. Blender's theme (a user preference) is not touched: edit-mode edge and
vertex colors stay the theme's.
'''

import bpy

KEY = 'retopoquick_view'
ORANGE = (1.0, 0.42, 0.02, 1.0)
DARK = (0.075, 0.075, 0.085, 1.0)


def is_on(scene):
    return KEY in scene


def _same(a, b):
    if isinstance(a, (str, bool, int)) or isinstance(b, (str, bool, int)) or a is None or b is None:
        return a == b
    try:
        a, b = list(a), list(b)
        return len(a) == len(b) and all(abs(float(x) - float(y)) < 1e-4 for x, y in zip(a, b))
    except (TypeError, ValueError):
        return a == b


def _view_spaces(window):
    out = []
    if window is None: return out           # (background mode: no views)
    for i, area in enumerate(window.screen.areas):
        if area.type != 'VIEW_3D': continue
        for sp in area.spaces:
            if sp.type == 'VIEW_3D': out.append((f'{window.screen.name}/{i}', sp))
    return out


GEOMETRY = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT'}


def _sources(targets):
    '''Every other visible object with a surface (not only the snapping sources: a target made with
    Add > Mesh > RetopoQuick snaps to one object, but the whole model is darkened).'''
    return [o for o in bpy.context.visible_objects if o.type in GEOMETRY and o not in targets]


def _targets(context):
    '''The retopology meshes: every mesh in Edit Mode (multi-object editing), else the active one.'''
    objs = list(getattr(context, 'objects_in_mode', None) or []) or [context.edit_object or context.active_object]
    return [o for o in objs if o is not None and o.type == 'MESH']


# what is changed: (attribute, value) per kind
SPACE_SET = [('shading.type', 'SOLID'), ('shading.color_type', 'OBJECT'), ('shading.show_specular_highlight', False),
             ('overlay.show_floor', False), ('overlay.show_axis_x', False), ('overlay.show_axis_y', False),
             ('overlay.show_axis_z', False), ('overlay.show_extras', False), ('overlay.show_cursor', False),
             ('overlay.show_object_origins', False), ('overlay.show_retopology', True)]


def target_color():
    '''The color theme's selection color (Orange by default), opaque.'''
    try:
        from ..config.options import themes
        c = tuple(themes['select'])
        return (c[0], c[1], c[2], 1.0)
    except Exception:
        return ORANGE


def _get(obj, path):
    for part in path.split('.')[:-1]: obj = getattr(obj, part)
    return getattr(obj, path.split('.')[-1])


def _set(obj, path, value):
    for part in path.split('.')[:-1]: obj = getattr(obj, part)
    setattr(obj, path.split('.')[-1], value)


def _plain(v):
    return list(v) if hasattr(v, '__len__') and not isinstance(v, str) else v


def turn_on(context):
    scene, window = context.scene, context.window
    targets = _targets(context)
    saved = {'objects': {}, 'spaces': {}}
    for key, sp in _view_spaces(window):
        before = {}
        for path, value in SPACE_SET:
            try:
                before[path] = _plain(_get(sp, path))
                _set(sp, path, value)
            except AttributeError:
                pass            # (an older Blender without the Retopology overlay)
        saved['spaces'][key] = before
    objs = [(o, {'color': target_color(), 'show_in_front': True}) for o in targets]
    objs += [(o, {'color': DARK}) for o in _sources(targets)]
    for o, values in objs:
        before = {}
        for attr, value in values.items():
            before[attr] = _plain(getattr(o, attr))
            setattr(o, attr, value)
        saved['objects'][o.name] = {'before': before, 'set': {k: _plain(v) for k, v in values.items()}}
    scene[KEY] = saved
    _redraw()


def turn_off(context):
    scene = context.scene
    saved = scene.get(KEY)
    if saved is None: return
    saved = saved.to_dict() if hasattr(saved, 'to_dict') else dict(saved)
    for key, sp in _view_spaces(context.window):
        before = saved.get('spaces', {}).get(key)
        if not before: continue
        for path, value in SPACE_SET:
            if path not in before: continue
            try:
                if _same(_get(sp, path), value): _set(sp, path, before[path])
            except AttributeError:
                pass
    for name, rec in saved.get('objects', {}).items():
        o = bpy.data.objects.get(name)
        if o is None: continue
        for attr, value in rec.get('set', {}).items():
            # only what is still as this view set it (the user may have changed it since)
            if _same(getattr(o, attr), value): setattr(o, attr, tuple(rec['before'][attr]) if isinstance(rec['before'][attr], list) else rec['before'][attr])
    del scene[KEY]
    _redraw()


def _redraw():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D': area.tag_redraw()


class RETOPOQUICK_OT_retopology_view(bpy.types.Operator):
    """Retopology View: dark sources, the retopology mesh orange and always in front (click again to put the view back)"""
    bl_idname = 'retopoquick.retopology_view'
    bl_label = 'Retopology View'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        if is_on(context.scene): turn_off(context)
        else: turn_on(context)
        return {'FINISHED'}


def draw_button(layout, context):
    on = is_on(context.scene)
    layout.operator(RETOPOQUICK_OT_retopology_view.bl_idname, text='Retopology View', icon='SHADING_SOLID', depress=on)


def draw_header(self, context):
    # (the 3D View header, in Edit Mode of a mesh)
    if context.mode != 'EDIT_MESH': return
    self.layout.operator(RETOPOQUICK_OT_retopology_view.bl_idname, text='', icon='SHADING_SOLID', depress=is_on(context.scene))


CLASSES = [RETOPOQUICK_OT_retopology_view]


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)
    bpy.types.VIEW3D_HT_header.append(draw_header)


def unregister():
    try: bpy.types.VIEW3D_HT_header.remove(draw_header)
    except Exception: pass
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
