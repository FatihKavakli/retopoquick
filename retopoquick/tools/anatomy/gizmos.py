# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
'''
Handles of the Anatomical Topology widget as native gizmos: one group shows them while the tool is
active, one modal operator pulls them (a pull is one undo step, Esc puts the handle back).
'''

import math

import bpy
from bpy.props import StringProperty
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d, region_2d_to_origin_3d, region_2d_to_vector_3d
from mathutils import Matrix, Vector
from mathutils.geometry import intersect_line_line, intersect_line_plane

from ...geometry.anatomy_preset import MAX_POINTS

EDGE_ON = 0.15                          # sine of the angle between the view and a ring below which its plane is of no use
GIZMOS = {'point': 'GIZMO_GT_move_3d', 'ring': 'GIZMO_GT_dial_3d', 'arrow': 'GIZMO_GT_arrow_3d'}
# handle -> (color, size)
LOOK = {
    'center': ((1.0, 0.8, 0.2), 0.14), 'upper': ((0.3, 0.75, 1.0), 0.12), 'lower': ((0.3, 1.0, 0.6), 0.12),
    'hinge': ((1.0, 0.45, 0.25), 0.9), 'zone': ((0.8, 0.5, 1.0), 0.45),
}
KINDS = {'center': 'point', 'upper': 'point', 'lower': 'point', 'hinge': 'ring', 'zone': 'arrow'}
LOOK.update({f'point{i}': ((1.0, 0.45, 0.85), 0.09) for i in range(MAX_POINTS)})        # (the points of a preset)
KINDS.update({f'point{i}': 'point' for i in range(MAX_POINTS)})


def _tool():
    '''The running Anatomy tool, or None.'''
    from ...ui.interface import session_tool
    return session_tool('Anatomy')


def pull(handle, region, rv3d, start, now, by=Vector((0, 0, 0))):
    '''What `drag` takes for a handle when the mouse goes from start to now (region pixels); None: no answer from this
    view. `by`: pixels from the mouse to a grabbed point.'''
    if handle.kind == 'point': return region_2d_to_location_3d(region, rv3d, Vector(now) + by.to_2d(), handle.position)
    at, axis = handle.position, handle.direction
    rays = [(region_2d_to_origin_3d(region, rv3d, xy), region_2d_to_vector_3d(region, rv3d, xy)) for xy in (start, now)]
    if handle.kind == 'arrow':
        found = [intersect_line_line(at, at + axis, o, o + d) for o, d in rays]
        return None if None in found else (found[1][0] - found[0][0]).dot(axis)
    if abs(rays[0][1].dot(axis)) < EDGE_ON: return (now[0] - start[0]) * 0.01
    a, b = (intersect_line_plane(o, o + d, at, axis) for o, d in rays)
    if a is None or b is None: return None
    a, b = a - at, b - at
    return math.atan2(axis.dot(a.cross(b)), a.dot(b))


class RETOPOQUICK_OT_anatomy_drag(bpy.types.Operator):
    '''Drag to change the joint. Ctrl on the joint: move it without the ends'''
    bl_idname = 'retopoquick.anatomy_drag'
    bl_label = 'Move Joint Handle'
    bl_options = {'UNDO', 'BLOCKING', 'INTERNAL'}

    handle: StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        tool = _tool()
        if tool is None or tool.elbow is None or context.region_data is None: return {'CANCELLED'}
        self.start = tool.elbow_world()
        self.grabbed = next((h for h in tool.anatomy_handles() if h.id == self.handle), None)
        if self.grabbed is None: return {'CANCELLED'}
        sleeve = tool.anatomy_preview()[0]
        self.spots = list(sleeve.spots) if sleeve else []
        self.xy = (event.mouse_region_x, event.mouse_region_y)
        at = location_3d_to_region_2d(context.region, context.region_data, self.grabbed.position)
        self.by = (at - Vector(self.xy)).to_3d() if at else Vector((0, 0, 0))
        self.moved = False
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        tool = _tool()
        if tool is None or tool.elbow is None: return {'CANCELLED'}
        if event.type in {'ESC', 'RIGHTMOUSE'}:
            tool.elbow_live = None
            context.area.tag_redraw()
            return {'CANCELLED'}
        if event.type == 'MOUSEMOVE' or self.moved and event.type in {'LEFT_CTRL', 'RIGHT_CTRL'}:
            now = (event.mouse_region_x, event.mouse_region_y)
            value = pull(self.grabbed, context.region, context.region_data, self.xy, now, self.by)
            if value is not None and (self.moved or now != self.xy):
                self.moved = True
                xy = Vector(now) + self.by.to_2d()
                ray = region_2d_to_origin_3d(context.region, context.region_data, xy), region_2d_to_vector_3d(context.region, context.region_data, xy)
                tool.anatomy_pull(self.start, self.grabbed, self.spots, value, ray, alone=event.ctrl)
                context.area.tag_redraw()
        elif event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            if not self.moved: return {'CANCELLED'}
            tool.anatomy_store(tool.elbow_live)
            return {'FINISHED'}
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        tool = _tool()
        if tool is not None: tool.elbow_live = None


class RETOPOQUICK_GGT_anatomy(bpy.types.GizmoGroup):
    '''The handles of the widget'''
    bl_idname = 'RETOPOQUICK_GGT_anatomy'
    bl_label = 'RetopoQuick Joint Handles'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'3D', 'PERSISTENT', 'SHOW_MODAL_ALL'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'EDIT_MESH': return False
        from ...ui.interface import active_tool_idname
        if active_tool_idname(context) != 'retopoquick.anatomy': return False
        tool = _tool()
        try: return tool is not None and tool.elbow is not None
        except ReferenceError: return False

    def setup(self, context):
        self.shown = {}
        for name, kind in KINDS.items():
            g = self.gizmos.new(GIZMOS[kind])
            g.target_set_operator(RETOPOQUICK_OT_anatomy_drag.bl_idname).handle = name
            g.color, g.scale_basis = LOOK[name]
            g.alpha, g.color_highlight, g.alpha_highlight, g.line_width = 1.0, (1.0, 1.0, 1.0), 1.0, 3.0
            if kind == 'point':
                g.draw_options = {'FILL', 'FILL_SELECT', 'ALIGN_VIEW'}
                g.select_bias = 10.0
            g.use_draw_modal = True
            self.shown[name] = g

    def draw_prepare(self, context):
        tool = _tool()
        found = tool.anatomy_handles() if tool is not None else []
        shown = {h.id for h in found}
        for name, g in self.shown.items(): g.hide = name not in shown
        for h in found:
            m = Matrix.Translation(h.position)
            if h.direction is not None: m = m @ h.direction.to_track_quat('Z', 'Y').to_matrix().to_4x4()
            self.shown[h.id].matrix_basis = m


CLASSES = (RETOPOQUICK_OT_anatomy_drag, RETOPOQUICK_GGT_anatomy)


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES): bpy.utils.unregister_class(cls)
