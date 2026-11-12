'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.
'''

# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)
#
# Phase 3c: the add-on's Blender registration. The modal session (its start operators, header popover,
# help / keymap / updater windows, auto save recovery) is gone: the tools are native WorkSpaceTools
# (native_ui, native_core); here are Add > Mesh > RetopoQuick, Auto Fill and the helper operators.

import bpy

from bpy.types import Operator
from bpy.props import IntProperty, FloatProperty

from ..config import identity


import_succeeded = False

try:
    from ..config import options as configoptions
    from . import rftool
    options = configoptions.options
    import_succeeded = True
except ModuleNotFoundError as e:
    print('RetopoQuick: ModuleNotFoundError caught when trying to enable add-on!')
    print(e)
except Exception as e:
    print('RetopoQuick: Unexpected Exception caught when trying to enable add-on!')
    print(e)
    from ..addon_common.common.debug import Debugger
    message, h = Debugger.get_exception_info_and_hash()
    print('\n'.join('- %s' % l for l in message.splitlines()))


# the classes to register/unregister
RF_classes = []
def add_to_registry(cls_or_list):
    if isinstance(cls_or_list, list):
        RF_classes.extend(cls_or_list)
    else:
        RF_classes.append(cls_or_list)
        return cls_or_list


if import_succeeded:
    '''
    M15: Patch AutoFill as a normal Blender Edit Mode operator: the same Patch Solver as the Patch
    tool, one Blender undo step, its settings in the redo panel.
    '''

    # M18: one space / projection helper for AutoFill and the other standalone helper operators
    from . import helper_operators
    _autofill_space = helper_operators.edit_space
    add_to_registry(helper_operators.CLASSES)

    @add_to_registry
    class MESH_OT_RetopoFlow_AutoFill(Operator):
        """Fill the selected boundary (hole, edges, loops, n-gon, corner) with the RetopoQuick Patch Solver's best valid solution"""
        bl_idname = 'cgcookie.retopoflow_autofill'
        bl_label = 'Auto Fill'
        bl_description = 'Fill the selection with the RetopoQuick Patch Solver (does nothing if the boundary is unsupported or ambiguous)'
        bl_options = {'REGISTER', 'UNDO'}

        solution: IntProperty(name='Solution', description='Valid solution, best ranked first', min=0, default=0)
        offset: IntProperty(name='Offset', description='Variant of the solution', default=0)
        segments: IntProperty(name='Segments', description='Bridge rows / loft cuts (0 = automatic)', min=0, default=0)
        twist: IntProperty(name='Twist', description='Loft vertex correspondence', default=0)
        steps: IntProperty(name='Steps', description='Face steps for straight edges', min=1, default=1)
        split_angle: FloatProperty(name='Split Angle', description='Corner threshold (degrees)', min=0.0, max=180.0, default=120.0)
        smooth: IntProperty(name='Smooth', description='Relax the new vertices', min=0, max=50, default=0)

        @classmethod
        def poll(cls, context):
            return context.mode == 'EDIT_MESH' and context.edit_object is not None

        def execute(self, context):
            import bmesh
            from .rfmesh import patch_solver, mesh_ops
            obj = context.edit_object
            bm = bmesh.from_edit_mesh(obj.data)
            edges = [e for e in bm.edges if e.select and len(e.link_faces) <= 1]
            ngons = [f for f in bm.faces if f.select and len(f.verts) > 4]
            verts = [v for v in bm.verts if v.select]
            sel = {'edges': edges} if edges else ({'faces': ngons} if ngons else ({'verts': verts} if len(verts) == 1 else {}))
            if not sel:
                self.report({'WARNING'}, 'Auto Fill: select boundary edges, a corner vertex or an n-gon')
                return {'CANCELLED'}
            to_world, to_local, project, axes, th = _autofill_space(context, obj)
            st = patch_solver.Settings(split_angle=self.split_angle, solution=self.solution, offset=self.offset,
                                       segments=self.segments, twist=self.twist, steps=self.steps, smooth=self.smooth)
            try:
                new, sol, pin = patch_solver.autofill(bm, settings=st, to_world=to_world, to_local=to_local,
                                                      project=project, mirror_axes=axes, mirror_threshold=th, **sel)
            except mesh_ops.MeshOpError as e:
                self.report({'WARNING'}, f'Auto Fill: {e}')
                return {'CANCELLED'}
            # M16A / M18: like the Patches tool, the patch's outer edges are selected (not its faces)
            for x in list(bm.faces) + list(bm.edges) + list(bm.verts): x.select = False
            for e in patch_solver.patch_border(new):
                e.select = True
                for v in e.verts: v.select = True
            bmesh.update_edit_mesh(obj.data)
            self.report({'INFO'}, f'Auto Fill: {sol.describe()}')
            return {'FINISHED'}

    def _autofill_menu(self, context):
        self.layout.operator('cgcookie.retopoflow_autofill', text='Auto Fill (RetopoQuick)')

    def _autofill_menu(self, context):
        self.layout.operator('cgcookie.retopoflow_autofill', text='Auto Fill (RetopoQuick)')

    @add_to_registry
    class VIEW3D_OT_RetopoQuick_AddMesh(Operator):
        """Create an empty retopology mesh over the active mesh, enter Edit Mode on it, with the Draw tool"""
        bl_idname = "cgcookie.retopoflow_add_mesh"
        bl_label = "RetopoQuick"
        bl_options = {'REGISTER', 'UNDO'}

        TARGET_NAME = 'RetopoQuick_Retopo'

        @classmethod
        def poll(cls, context):
            return context.mode in {'OBJECT', 'EDIT_MESH'}

        @staticmethod
        def find_source(context):
            '''(source, reason): the object being edited (Edit Mode) or the active object; never a guess.'''
            src = context.edit_object if context.mode == 'EDIT_MESH' else context.view_layer.objects.active
            if src is None: return None, 'no active object: select the high-poly mesh first'
            if src.type != 'MESH': return None, f'the active object "{src.name}" is not a mesh'
            if getattr(src, 'retopoquick_is_target', False) and getattr(src, 'retopoquick_source', None) is not None:
                return None, f'"{src.name}" is a RetopoQuick target: select its source mesh instead'
            return src, ''

        def execute(self, context):
            from .rfmesh.source_query import is_source_candidate
            src, reason = self.find_source(context)             # captured before anything changes
            if src is None:
                self.report({'ERROR'}, f'RetopoQuick: {reason}')
                return {'CANCELLED'}
            was_editing = context.mode == 'EDIT_MESH'
            prev_active = context.view_layer.objects.active
            prev_selected = [o for o in context.view_layer.objects if o.select_get()]
            if was_editing: bpy.ops.object.mode_set(mode='OBJECT')      # (the source's edits are written)
            if not src.data.polygons or not is_source_candidate(src, view_layer=context.view_layer, mesh_only=True):
                if was_editing: bpy.ops.object.mode_set(mode='EDIT')
                self.report({'ERROR'}, f'RetopoQuick: "{src.name}" cannot be a source (it needs faces and must be visible)')
                return {'CANCELLED'}
            mesh = obj = None
            try:
                mesh = bpy.data.meshes.new(self.TARGET_NAME)            # empty: 0 vertices, 0 edges, 0 faces
                obj = bpy.data.objects.new(self.TARGET_NAME, mesh)      # (Blender makes the name unique)
                scene_colls = [context.scene.collection] + list(context.scene.collection.children_recursive)
                colls = [c for c in src.users_collection if c in scene_colls]
                (colls[0] if colls else context.collection).objects.link(obj)
                obj.matrix_world = src.matrix_world.copy()              # same origin: symmetry planes match the source
                obj.retopoquick_is_target = True
                obj.retopoquick_source = src
                for o in context.view_layer.objects: o.select_set(False)
                obj.select_set(True)
                context.view_layer.objects.active = obj
                bpy.ops.object.mode_set(mode='EDIT')
            except Exception as e:
                # nothing half-made stays: remove the target, put selection / mode back
                try:
                    if context.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
                    if obj is not None: bpy.data.objects.remove(obj, do_unlink=True)
                    if mesh is not None and mesh.users == 0: bpy.data.meshes.remove(mesh)
                    for o in prev_selected: o.select_set(True)
                    context.view_layer.objects.active = prev_active
                    if was_editing: bpy.ops.object.mode_set(mode='EDIT')
                except Exception as e2:
                    print(f'RetopoQuick: could not fully restore after a failed target creation: {e2}')
                self.report({'ERROR'}, f'RetopoQuick: could not create the retopology mesh ({e})')
                return {'CANCELLED'}
            self.report({'INFO'}, f'RetopoQuick: "{obj.name}" on "{src.name}"')
            # Draw is the active tool (phase 3b: a native tool, no session); without a 3D View (background)
            # the target stays ready in Edit Mode
            try:
                bpy.ops.ed.undo_push(message='Add RetopoQuick')
                from . import native_ui
                native_ui.set_active_tool('retopoquick.draw', context)
            except Exception as e:
                print(f'RetopoQuick: target created; Draw could not be selected: {e}')
            return {'FINISHED'}

    def _add_mesh_menu(self, context):
        self.layout.separator()
        self.layout.operator('cgcookie.retopoflow_add_mesh', text='RetopoQuick', icon='MOD_DATA_TRANSFER')

    def _add_mesh_menu(self, context):
        self.layout.separator()
        self.layout.operator('cgcookie.retopoflow_add_mesh', text='RetopoQuick', icon='MOD_DATA_TRANSFER')


def register():
    for cls in RF_classes: bpy.utils.register_class(cls)
    if import_succeeded:
        bpy.types.VIEW3D_MT_edit_mesh_faces.append(_autofill_menu)
        bpy.types.VIEW3D_MT_edit_mesh_edges.append(_autofill_menu)
        helper_operators.register_menus()
        from . import native_ui
        native_ui.register()                # the toolbar tools (native) + Properties > Tool > RetopoQuick panels
        # Add > Mesh > RetopoQuick (Shift A, Object and Edit Mode); a target keeps its identity and source
        # as object properties (they survive renaming, saving and reloading)
        bpy.types.Object.retopoquick_is_target = bpy.props.BoolProperty(
            name='RetopoQuick Target', description='This object is a RetopoQuick retopology mesh', default=False)
        bpy.types.Object.retopoquick_source = bpy.props.PointerProperty(
            name='RetopoQuick Source', description='The surface this retopology mesh is built on', type=bpy.types.Object)
        bpy.types.VIEW3D_MT_mesh_add.append(_add_mesh_menu)


def unregister():
    if import_succeeded:
        from . import native_ui
        native_ui.unregister()
        helper_operators.unregister_menus()
        for menu in (bpy.types.VIEW3D_MT_edit_mesh_faces, bpy.types.VIEW3D_MT_edit_mesh_edges):
            try: menu.remove(_autofill_menu)
            except Exception: pass
        try: bpy.types.VIEW3D_MT_mesh_add.remove(_add_mesh_menu)
        except Exception: pass
        for prop in ('retopoquick_is_target', 'retopoquick_source'):
            if hasattr(bpy.types.Object, prop): delattr(bpy.types.Object, prop)
        try:
            options.clean(force=True)    # flush option changes still waiting for the write timer
        except Exception as e:
            print(f'RetopoQuick: could not save options while unregistering: {e}')
        from .rfmesh.source_query import uninstall_all as _uninstall_source_cache
        _uninstall_source_cache()        # remove depsgraph/undo/load handlers of the source cache
    try:
        from ..addon_common.common.timerhandler import TimerHandler
        stopped = TimerHandler.stop_all()
        if stopped: print(f'RetopoQuick: stopped {stopped} timer(s) while unregistering')
    except Exception as e:
        print(f'RetopoQuick: could not stop timers while unregistering: {e}')
    try:
        from ..addon_common.common import draw_registry
        for token, err in draw_registry.remove_all().items():
            print(f'RetopoQuick: removing draw handler {token} while unregistering failed: {err}')
    except Exception as e:
        print(f'RetopoQuick: could not remove draw handlers while unregistering: {e}')
    for cls in reversed(RF_classes): bpy.utils.unregister_class(cls)
