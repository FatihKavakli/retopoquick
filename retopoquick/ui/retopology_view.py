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
from bpy.app.handlers import persistent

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
    if window is None: return []            # (background mode: no views)
    return _screen_spaces(window.screen)


def _screen_spaces(screen):
    out = []
    for i, area in enumerate(screen.areas):
        if area.type != 'VIEW_3D': continue
        for sp in area.spaces:
            if sp.type == 'VIEW_3D': out.append((f'{screen.name}/{i}', sp))
    return out


GEOMETRY = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT'}


def _sources(targets):
    '''Every other visible object with a surface (not only the snapping sources: a target made with
    Add > Mesh > RetopoQuick snaps to one object, but the whole model is darkened).'''
    return [o for o in bpy.context.visible_objects if o.type in GEOMETRY and o not in targets]


def _targets(context):
    '''The retopology meshes: every mesh in Edit Mode (multi-object editing), else the active one.'''
    objs = list(getattr(context, 'objects_in_mode', None) or [])
    objs = objs or [o for o in context.view_layer.objects if o.mode == 'EDIT'] or [context.edit_object or context.active_object]
    return [o for o in objs if o is not None and o.type == 'MESH']


# what is changed: (attribute, value) per kind
SPACE_SET = [('shading.type', 'SOLID'), ('shading.color_type', 'OBJECT'), ('shading.show_specular_highlight', False),
             ('overlay.show_floor', False), ('overlay.show_axis_x', False), ('overlay.show_axis_y', False),
             ('overlay.show_axis_z', False), ('overlay.show_extras', False), ('overlay.show_cursor', False),
             ('overlay.show_object_origins', False), ('overlay.show_retopology', True)]
# scene snapping: moved, rotated or scaled vertices slide on the nearest source surface, never on the retopology mesh itself
TOOL_SET = [('use_snap', True), ('snap_elements_base', set()), ('snap_elements_individual', {'FACE_NEAREST'}),
            ('use_snap_self', False), ('use_snap_nonedit', True), ('use_snap_translate', True),
            ('use_snap_rotate', True), ('use_snap_scale', True)]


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
    if isinstance(v, (set, frozenset)): return sorted(v)
    return list(v) if hasattr(v, '__len__') and not isinstance(v, str) else v


def _set_like(obj, path, value):
    '''Set a property from a stored (list) value, back to a set for enum-flag properties.'''
    _set(obj, path, set(value) if isinstance(_get(obj, path), (set, frozenset)) else value)


def _tool_on(scene):
    '''Turn on surface snapping, return what it was.'''
    ts, before = scene.tool_settings, {}
    for path, value in TOOL_SET:
        try:
            before[path] = _plain(_get(ts, path))
            _set(ts, path, value)
        except (AttributeError, TypeError):
            pass
    return before


def _tool_off(scene, before):
    '''Put back the snapping values that are still as the view set them.'''
    ts = scene.tool_settings
    for path, value in TOOL_SET:
        if path not in before: continue
        try:
            if _same(_plain(_get(ts, path)), _plain(value)): _set_like(ts, path, before[path])
        except (AttributeError, TypeError):
            pass


def turn_on(context):
    scene, window = context.scene, context.window
    targets = _targets(context)
    saved = {'objects': {}, 'spaces': {}, 'tool': _tool_on(scene)}
    for key, sp in _view_spaces(window):
        before = {}
        for path, value in SPACE_SET:
            try:
                before[path] = _plain(_get(sp, path))
                _set(sp, path, value)
            except AttributeError:
                pass            # (an older Blender without the Retopology overlay)
        saved['spaces'][key] = before
    # not In Front: that ignores the source's depth, so the far side shows and is selectable through it
    objs = [(o, {'color': target_color()}) for o in targets]
    objs += [(o, {'color': DARK}) for o in _sources(targets)]
    for o, values in objs:
        before = {}
        for attr, value in values.items():
            before[attr] = _plain(getattr(o, attr))
            setattr(o, attr, value)
        saved['objects'][o.name] = {'before': before, 'set': {k: _plain(v) for k, v in values.items()}}
    scene[KEY] = saved
    _redraw()


# Blender's own values, for a record that kept nothing: "before" was already this view's (it was
# turned on twice, e.g. after Ctrl Z undid the scene's record but not the views)
SPACE_DEFAULTS = {'shading.type': 'SOLID', 'shading.color_type': 'MATERIAL', 'shading.show_specular_highlight': True,
                  'overlay.show_floor': True, 'overlay.show_axis_x': True, 'overlay.show_axis_y': True,
                  'overlay.show_axis_z': False, 'overlay.show_extras': True, 'overlay.show_cursor': True,
                  'overlay.show_object_origins': True, 'overlay.show_retopology': False}
TOOL_DEFAULTS = {'use_snap': False, 'snap_elements_base': ['INCREMENT'], 'snap_elements_individual': [],
                 'use_snap_self': True, 'use_snap_nonedit': True, 'use_snap_translate': True,
                 'use_snap_rotate': False, 'use_snap_scale': False}
OBJECT_DEFAULTS = {'color': [1.0, 1.0, 1.0, 1.0], 'show_in_front': False}


def _stuck(before, values):
    return bool(values) and all(k in before and _same(before[k], v) for k, v in values.items())


def turn_off(context):
    scene = context.scene
    saved = scene.get(KEY)
    if saved is None: return
    saved = saved.to_dict() if hasattr(saved, 'to_dict') else dict(saved)
    # (every screen: the user may have switched workspaces while the view was on)
    for key, sp in (s for scr in bpy.data.screens for s in _screen_spaces(scr)):
        before = saved.get('spaces', {}).get(key)
        if not before: continue
        if _stuck(before, dict(SPACE_SET)): before = SPACE_DEFAULTS
        for path, value in SPACE_SET:
            if path not in before: continue
            try:
                if _same(_get(sp, path), value): _set(sp, path, before[path])
            except AttributeError:
                pass
    tool = saved.get('tool') or {}
    _tool_off(scene, TOOL_DEFAULTS if _stuck(tool, {k: _plain(v) for k, v in TOOL_SET}) else tool)
    for name, rec in saved.get('objects', {}).items():
        o = bpy.data.objects.get(name)
        if o is None: continue
        if _stuck(rec['before'], rec.get('set', {})): rec['before'] = OBJECT_DEFAULTS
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
        scene = context.scene
        if is_on(scene) or PAUSED in scene:
            turn_off(context)
            if PAUSED in scene: del scene[PAUSED]
        elif context.mode == 'EDIT_MESH': turn_on(context)
        else: scene[PAUSED] = True              # (outside Edit Mode: it turns on in Edit Mode)
        return {'FINISHED'}


# Only in Edit Mode: leaving it puts the view back (paused), entering it again turns the view on.
PAUSED = 'retopoquick_view_paused'


def _watch():
    try:
        ctx = bpy.context
        scene, wins = ctx.scene, ctx.window_manager.windows
        if scene is None or not wins: return 0.2
        editing = ctx.mode == 'EDIT_MESH'
        if editing == is_on(scene) or (editing and PAUSED not in scene): return 0.2
        with ctx.temp_override(window=wins[0]):
            if editing:
                turn_on(bpy.context); del scene[PAUSED]
            else:
                turn_off(bpy.context); scene[PAUSED] = True
    except Exception as e:
        print(f'RetopoQuick Retopology View: {e}')
    return 0.2


_OWNER = object()


def _on_mode():
    '''msgbus callback: msgbus requires None back, while the timer form returns its interval.'''
    _watch()


def _subscribe():
    '''At once on a mode change (Tab), not at the next timer tick.'''
    bpy.msgbus.clear_by_owner(_OWNER)
    bpy.msgbus.subscribe_rna(key=(bpy.types.Object, 'mode'), owner=_OWNER, args=(), notify=_on_mode)


@persistent
def _on_load(*_):
    _subscribe()                    # (loading a file clears the subscriptions)


def draw_button(layout, context):
    on = is_on(context.scene) or PAUSED in context.scene
    layout.operator(RETOPOQUICK_OT_retopology_view.bl_idname, text='Retopology View', icon='SHADING_SOLID', depress=on)


def draw_header(self, context):
    # (the 3D View header, in Edit Mode of a mesh)
    if context.mode != 'EDIT_MESH': return
    self.layout.operator(RETOPOQUICK_OT_retopology_view.bl_idname, text='', icon='SHADING_SOLID', depress=is_on(context.scene))


CLASSES = [RETOPOQUICK_OT_retopology_view]


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)
    bpy.types.VIEW3D_HT_header.append(draw_header)
    if bpy.app.background: return
    bpy.app.timers.register(_watch, first_interval=0.2, persistent=True)      # (a fallback: msgbus misses some changes)
    _subscribe()
    if _on_load not in bpy.app.handlers.load_post: bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if bpy.app.timers.is_registered(_watch): bpy.app.timers.unregister(_watch)
    bpy.msgbus.clear_by_owner(_OWNER)
    if _on_load in bpy.app.handlers.load_post: bpy.app.handlers.load_post.remove(_on_load)
    try: bpy.types.VIEW3D_HT_header.remove(draw_header)
    except Exception: pass
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
