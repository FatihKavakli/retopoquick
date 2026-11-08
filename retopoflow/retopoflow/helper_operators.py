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

'''
Standalone Edit Mode helper operators (M18): Relax, Even, Twist Loops, Diamond Bevel, Rotate
Topology, Edit as Curve / Apply Curve (AutoFill: blenderregister, M15). Normal Blender operators:
F3, menus, Python, one undo step, redo panel. They do not need a RetopoFlow session.

Pipeline of every mesh operator (HelperOperator.execute):
    poll (mesh object in Edit Mode)
    -> selection analysis (in the operator)
    -> operation (rfmesh.helper_ops: the shared cores relax_solver, patch_solver, contour_ops,
       mesh_ops) in world space (non-uniform scale safe)
    -> validation (topology_check on the affected faces; on failure: the mesh is restored)
    -> bmesh.update_edit_mesh
    -> selection: restored as before, or the documented result selection
'''

import bpy
import bmesh
from bpy.types import Operator, Menu
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def edit_space(context, obj):
    '''(to_world, to_local, project(p) -> point | None, mirror axes, mirror threshold) for `obj`.
    to_local clamps to the Mirror modifier's real side when it clips (RetopoFlow's convention).'''
    M = obj.matrix_world.copy()
    Mi = M.inverted_safe()
    mirror = next((m for m in obj.modifiers if m.type == 'MIRROR' and m.show_viewport), None)
    axes = tuple(a for a, on in zip('xyz', mirror.use_axis) if on) if mirror else ()
    clip = bool(mirror and mirror.use_clip)
    side = {'x': (0, -1.0), 'y': (1, 1.0), 'z': (2, -1.0)}       # RetopoFlow's mirrored sides
    def to_world(co): return M @ Vector(co)
    def to_local(p):
        q = Mi @ Vector(p)
        if clip:
            for a in axes:
                i, s = side[a]
                if q[i] * s > 0: q[i] = 0.0
        return q
    project = None
    try:
        from .rfmesh.source_query import SourceIndex
        index = SourceIndex.from_context(context, exclude=[obj], mesh_only=True)
        if index.objects:
            def project(p):
                h = index.nearest(p)
                return h.location if h is not None else None
            project.surface = lambda p: (lambda h: (h.location, h.normal) if h is not None else None)(index.nearest(p))
    except Exception as e:
        print(f'RetopoFlow helper operators: no source projection ({e})')
    th = (mirror.merge_threshold if mirror else 0.0) * 1.01 + 1e-9
    return to_world, to_local, project, (axes if clip else ()), th


def rf_session_running():
    '''A RetopoFlow session holds its own copy of the target mesh: editing the Blender mesh under it
    would be overwritten / desynchronise it, so the standalone operators are not offered then.'''
    import sys
    mod = sys.modules.get(__package__ + '.retopoflow')
    rf = getattr(mod, 'RetopoFlow', None) if mod else None
    return bool(rf is not None and getattr(rf, 'instance', None) is not None)


SNAP_ITEMS = [
    ('ORIGINAL', 'Original Mesh', 'Keep the vertices on the mesh surface as it was before the operation'),
    ('SOURCES', 'Sources', 'Snap to the nearest surface of the other visible mesh objects'),
    ('NONE', 'None', 'No snapping'),
]


def original_surface(bm, to_world):
    '''(project, surface) on the mesh as it is now (world space BVH of a copy).'''
    cp = bm.copy()
    for v in cp.verts: v.co = to_world(v.co)
    cp.normal_update()
    bvh = BVHTree.FromBMesh(cp)
    cp.free()
    def surface(p):
        loc, n, _, _ = bvh.find_nearest(Vector(p))
        return (Vector(loc), Vector(n)) if loc is not None else None
    def project(p):
        r = surface(p)
        return r[0] if r else None
    return project, surface


class HelperOperator:
    '''Shared pipeline. Subclasses implement operate(context, bm, space) -> (message, selection)
    where selection is None (keep the selection as it was) or (verts, edges, faces) to select.'''
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = context.edit_object
        return context.mode == 'EDIT_MESH' and obj is not None and obj.type == 'MESH' and not rf_session_running()

    def surface_for(self, bm, space, mode):
        to_world, _, project, _, _ = space
        if mode == 'ORIGINAL': return original_surface(bm, to_world)
        if mode == 'SOURCES' and project is not None: return project, project.surface
        return None, None

    def execute(self, context):
        from .rfmesh import mesh_ops, topology_check
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table(); bm.edges.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        space = edit_space(context, obj)
        sel_before = ([v.index for v in bm.verts if v.select], [e.index for e in bm.edges if e.select],
                      [f.index for f in bm.faces if f.select])
        snapshot = bm.copy()
        try:
            message, selection = self.operate(context, bm, space)
            touched = getattr(self, '_touched_faces', None)
            if touched:
                probs = topology_check.check(bm, [f for f in touched if f.is_valid], to_world=space[0], overlap=False)
                if probs: raise mesh_ops.MeshOpError(f'{self.bl_label}: result not valid, nothing changed ({probs[0]})')
        except mesh_ops.MeshOpError as e:
            mesh_ops._restore_in_place(bm, snapshot)
            snapshot.free()
            bmesh.update_edit_mesh(obj.data)
            self.report({'WARNING'}, str(e))
            return {'CANCELLED'}
        snapshot.free()
        # selection after: as before (index based: the operation may have re-created elements) or the result
        for seq in (bm.verts, bm.edges, bm.faces):
            seq.ensure_lookup_table()
        if selection is None:
            for f in bm.faces: f.select = False
            for e in bm.edges: e.select = False
            for v in bm.verts: v.select = False
            for seq, idx in zip((bm.verts, bm.edges, bm.faces), sel_before):
                for i in idx:
                    if i < len(seq): seq[i].select = True
        else:
            for f in bm.faces: f.select = False
            for e in bm.edges: e.select = False
            for v in bm.verts: v.select = False
            verts, edges, faces = selection
            for x in list(verts) + list(edges) + list(faces):
                if x.is_valid: x.select = True
            for e in edges:
                if e.is_valid:
                    for v in e.verts: v.select = True
            for f in faces:
                if f.is_valid:
                    for e in f.edges: e.select = True
                    for v in f.verts: v.select = True
        bm.normal_update()
        bmesh.update_edit_mesh(obj.data)
        if message: self.report({'INFO'}, f'{self.bl_label}: {message}')
        return {'FINISHED'}

    @staticmethod
    def faces_around(verts):
        return {f for v in verts for f in v.link_faces}


class MESH_OT_RetopoFlow_Relax(HelperOperator, Operator):
    """Relax the selected vertices towards an even arrangement on the surface (the Relax Brush's algorithm)"""
    bl_idname = 'cgcookie.retopoflow_helper_relax'
    bl_label = 'Relax (RetopoFlow)'

    iterations: IntProperty(name='Iterations', description='Relax steps (more = stronger)', min=1, max=200, default=5)
    strength: FloatProperty(name='Strength', description='How far each step moves', min=0.0, max=1.0, default=0.5)
    boundary: EnumProperty(name='Boundary', items=[
        ('SLIDE', 'Slide', 'Mesh-boundary vertices slide along their boundary'),
        ('FIXED', 'Fixed', 'Mesh-boundary vertices do not move'),
        ('FREE', 'Free', 'Mesh-boundary vertices relax like the others')], default='SLIDE')
    snap: EnumProperty(name='Snap', items=SNAP_ITEMS, default='ORIGINAL')

    def operate(self, context, bm, space):
        from .rfmesh import helper_ops
        to_world, to_local, _, _, _ = space
        verts = [v for v in bm.verts if v.select]
        if not verts: raise helper_ops.HelperError('Relax: select the vertices to relax')
        _, surface = self.surface_for(bm, space, self.snap)
        moved = helper_ops.relax(bm, verts, to_world=to_world, to_local=to_local, surface=surface,
                                 iterations=self.iterations, strength=self.strength, boundary=self.boundary)
        self._touched_faces = self.faces_around(moved)
        return f'{len(moved)} vertices relaxed', None


class MESH_OT_RetopoFlow_Even(HelperOperator, Operator):
    """Evenly space the selection: edge paths along their curve (corners kept), face regions by equalizing their faces"""
    bl_idname = 'cgcookie.retopoflow_helper_even'
    bl_label = 'Even (RetopoFlow)'

    preserve_sharp: BoolProperty(name='Preserve Sharp Angles', description='Corners sharper than the angle (and sharp-marked edges) stay', default=True)
    sharp_angle: FloatProperty(name='Sharp Angle', subtype='ANGLE', min=0.0, max=3.14159, default=0.7854)
    smooth_loops: BoolProperty(name='Smooth Loops', description='Space along a smooth curve through the vertices (off: along the edges)', default=True)
    equalize_faces: EnumProperty(name='Equalize Faces', items=[
        ('EDGES', 'Edge Lengths', 'Faces: average the edge lengths'),
        ('ANGLES', 'Angles and Areas', 'Faces: average the corner angles and face sizes')], default='EDGES')
    iterations: IntProperty(name='Face Iterations', description='Face selections: equalizing steps', min=1, max=200, default=20)
    snap: EnumProperty(name='Snap', items=SNAP_ITEMS, default='ORIGINAL')

    def operate(self, context, bm, space):
        import math
        from .rfmesh import helper_ops
        to_world, to_local, _, _, _ = space
        faces = [f for f in bm.faces if f.select]
        edges = [e for e in bm.edges if e.select]
        project, surface = self.surface_for(bm, space, self.snap)
        if faces:
            moved = helper_ops.even_faces(bm, faces, to_world=to_world, to_local=to_local, surface=surface,
                                          iterations=self.iterations, mode=self.equalize_faces)
            self._touched_faces = self.faces_around(moved)
            return f'{len(moved)} vertices of {len(faces)} faces evened', None
        if not edges: raise helper_ops.HelperError('Even: select edges (paths, loops) or faces')
        angle = math.degrees(self.sharp_angle) if self.preserve_sharp else None
        moved, paths = helper_ops.even_edges(bm, edges, to_world=to_world, to_local=to_local,
                                             project=project if self.snap != 'NONE' else None,
                                             angle=angle, sharp=self.preserve_sharp, smooth=self.smooth_loops)
        self._touched_faces = self.faces_around(moved)
        return f'{len(paths)} path(s), {len(moved)} vertices evened', None


class MESH_OT_RetopoFlow_TwistLoops(HelperOperator, Operator):
    """Twist the selected edge loops about their own axes, interpolated from the first loop (0) to the last (full angle)"""
    bl_idname = 'cgcookie.retopoflow_helper_twist_loops'
    bl_label = 'Twist Loops (RetopoFlow)'

    angle: FloatProperty(name='Angle', subtype='ANGLE', default=0.7854)
    retain_shape: BoolProperty(name='Retain Shape', description='Slide the vertices along each loop (off: turn each loop rigidly)', default=True)
    reverse: BoolProperty(name='Reverse', description='Start the interpolation at the other end of the loop sequence', default=False)
    snap: EnumProperty(name='Snap', items=SNAP_ITEMS, default='NONE')

    def operate(self, context, bm, space):
        from .rfmesh import helper_ops
        to_world, to_local, _, _, _ = space
        edges = [e for e in bm.edges if e.select]
        project, _ = self.surface_for(bm, space, self.snap)
        moved, loops = helper_ops.twist_loops(bm, edges, angle=self.angle, to_world=to_world, to_local=to_local,
                                              retain_shape=self.retain_shape, project=project, reverse=self.reverse)
        self._touched_faces = self.faces_around(moved)
        return f'{len(loops)} loop(s) twisted', None


class MESH_OT_RetopoFlow_DiamondBevel(HelperOperator, Operator):
    """Crease the selected edge chain: two parallel edge rows, inner ends capped with diamond quads (RetopoFlow Diamond Bevel)"""
    bl_idname = 'cgcookie.retopoflow_helper_diamond_bevel'
    bl_label = 'Diamond Bevel (RetopoFlow)'

    width: FloatProperty(name='Width', description='Offset of the new rows, as a fraction of the side edges', min=0.05, max=0.45, default=0.25)

    def operate(self, context, bm, space):
        from .rfmesh import helper_ops
        to_world, to_local, _, _, _ = space
        edges = [e for e in bm.edges if e.select]
        new = helper_ops.diamond_bevel(bm, edges, width=self.width, to_world=to_world, to_local=to_local)
        self._touched_faces = {f for e in new for f in e.link_faces}
        return f'{len(new)} new edges', ((), new, ())


class MESH_OT_RetopoFlow_RotateTopology(HelperOperator, Operator):
    """Rotate the topology of the selected face region along its boundary (the shape and the boundary stay)"""
    bl_idname = 'cgcookie.retopoflow_helper_rotate_topology'
    bl_label = 'Rotate Topology (RetopoFlow)'

    steps: IntProperty(name='Steps', description='Boundary vertices the grid corners move', min=-32, max=32, default=1)

    def operate(self, context, bm, space):
        from .rfmesh import helper_ops
        to_world, to_local, _, _, _ = space
        faces = [f for f in bm.faces if f.select]
        project, _ = original_surface(bm, to_world)
        new = helper_ops.rotate_topology(bm, faces, steps=self.steps, to_world=to_world, to_local=to_local, project=project)
        self._touched_faces = set(new) | {g for f in new for v in f.verts for g in v.link_faces}
        return f'{len(new)} faces', ((), (), new)


class MESH_OT_RetopoFlow_EditAsCurve(Operator):
    """Edit the selection with curve handles (edge paths, face strips, face patches): a Bezier curve object made by the shared Curve Handle System; apply it with Apply Curve"""
    bl_idname = 'cgcookie.retopoflow_helper_edit_as_curve'
    bl_label = 'Edit as Curve (RetopoFlow)'
    bl_options = {'REGISTER', 'UNDO'}

    spacing: IntProperty(name='Spacing', description='A control point every N path points (plus corners and ends)', min=1, max=64, default=4)
    corner_angle: FloatProperty(name='Corner Angle', description='Turns sharper than this are corner points (degrees)', min=0.0, max=180.0, default=45.0)

    @classmethod
    def poll(cls, context):
        return HelperOperator.poll.__func__(cls, context)

    def execute(self, context):
        from .rfmesh import curve_handles
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        M = obj.matrix_world.copy()
        to_world = lambda co: M @ Vector(co)
        sets = []
        for path in curve_handles.paths_from_selection(bm, to_world, corner_angle=self.corner_angle):
            try: sets.append(curve_handles.CurveHandleSet(path, spacing=self.spacing))
            except curve_handles.CurveError: pass
        if not sets:
            self.report({'WARNING'}, 'Edit as Curve: select edge paths, face strips or a face patch')
            return {'CANCELLED'}
        for seq in (bm.verts, bm.edges, bm.faces): seq.index_update()
        cu = bpy.data.curves.new(f'{obj.name}_EditCurve', 'CURVE')
        cu.dimensions = '3D'
        for hs in sets:
            sp = cu.splines.new('BEZIER')
            sp.bezier_points.add(len(hs.ctrl) - 1)
            last = len(hs.ctrl) - 1
            for k, (bp, c) in enumerate(zip(sp.bezier_points, hs.ctrl)):
                hi, ho = hs.handles(k)
                end = not hs.path.closed and k in (0, last)
                # the unused outer handle of an open end mirrors the inner one: Blender rewrites
                # zero-length handles (and with them the neighbouring one)
                if end and k == 0: hi = c.pos - (ho - c.pos)
                if end and k == last: ho = c.pos - (hi - c.pos)
                bp.co = c.pos
                # explicit handle positions: the curve is exactly the handle set's (automatic handles
                # computed by Blender would differ and move the mesh on an unedited Apply)
                bp.handle_left_type = bp.handle_right_type = 'FREE' if (c.kind == 'CORNER' or end) else 'ALIGNED'
                bp.handle_left, bp.handle_right = hi, ho
            sp.use_cyclic_u = hs.path.closed
        cobj = bpy.data.objects.new(cu.name, cu)
        context.collection.objects.link(cobj)
        cobj['rf_edit_target'] = obj.name
        cobj['rf_edit_selection'] = {'verts': [v.index for v in bm.verts if v.select],
                                     'edges': [e.index for e in bm.edges if e.select],
                                     'faces': [f.index for f in bm.faces if f.select]}
        cobj['rf_edit_counts'] = [len(bm.verts), len(bm.edges), len(bm.faces)]
        cobj['rf_edit_settings'] = [self.spacing, self.corner_angle]
        bpy.ops.object.mode_set(mode='OBJECT')
        for o in context.selected_objects: o.select_set(False)
        cobj.select_set(True)
        context.view_layer.objects.active = cobj
        bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, f'Edit as Curve: {len(sets)} curve(s); edit them, then run Apply Curve')
        return {'FINISHED'}


class CURVE_OT_RetopoFlow_ApplyCurve(Operator):
    """Move the mesh onto the edited curve (shared Curve Handle System deformation) and remove the curve"""
    bl_idname = 'cgcookie.retopoflow_helper_apply_curve'
    bl_label = 'Apply Curve (RetopoFlow)'
    bl_options = {'REGISTER', 'UNDO'}

    snap: EnumProperty(name='Snap', items=SNAP_ITEMS, default='ORIGINAL')

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type == 'CURVE' and 'rf_edit_target' in o

    def execute(self, context):
        from .rfmesh import curve_handles
        cobj = context.active_object
        target = bpy.data.objects.get(cobj['rf_edit_target'])
        if target is None or target.type != 'MESH':
            self.report({'WARNING'}, 'Apply Curve: the edited mesh no longer exists')
            return {'CANCELLED'}
        if cobj.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
        bm = bmesh.new()
        bm.from_mesh(target.data)
        for seq in (bm.verts, bm.edges, bm.faces): seq.ensure_lookup_table()
        if [len(bm.verts), len(bm.edges), len(bm.faces)] != list(cobj['rf_edit_counts']):
            bm.free()
            self.report({'WARNING'}, 'Apply Curve: the mesh changed since Edit as Curve; nothing applied')
            return {'CANCELLED'}
        sel = cobj['rf_edit_selection']
        for x in list(bm.verts) + list(bm.edges) + list(bm.faces): x.select = False
        for name, seq in (('verts', bm.verts), ('edges', bm.edges), ('faces', bm.faces)):
            for i in sel[name]: seq[i].select = True
        spacing, corner_angle = cobj['rf_edit_settings']
        M = target.matrix_world.copy()
        Mi = M.inverted_safe()
        to_world = lambda co: M @ Vector(co)
        sets = []
        for path in curve_handles.paths_from_selection(bm, to_world, corner_angle=corner_angle):
            try: sets.append(curve_handles.CurveHandleSet(path, spacing=int(spacing)))
            except curve_handles.CurveError: pass
        splines = list(cobj.data.splines)
        if len(sets) != len(splines) or any(len(hs.ctrl) != len(sp.bezier_points) for hs, sp in zip(sets, splines)):
            bm.free()
            self.report({'WARNING'}, 'Apply Curve: control points or splines were added / removed; nothing applied '
                                     '(insert / remove points with the RetopoFlow curve handles instead)')
            return {'CANCELLED'}
        Mc = cobj.matrix_world
        surface = None
        if self.snap == 'ORIGINAL':
            surface = original_surface(bm, to_world)[1]
        elif self.snap == 'SOURCES':
            proj = edit_space(context, target)[2]
            surface = proj.surface if proj is not None else None
        for hs, sp in zip(sets, splines):
            for k, (c, bp) in enumerate(zip(hs.ctrl, sp.bezier_points)):
                c.pos = Mc @ bp.co
                c.kind = 'CORNER' if bp.handle_left_type in {'FREE', 'VECTOR'} else 'VECTOR'
                c.h_in, c.h_out = (Mc @ bp.handle_left) - c.pos, (Mc @ bp.handle_right) - c.pos
            start = {v: to_world(v.co) for v, _, _ in hs.path.followers}
            offsets = {}
            if surface is not None:
                for v, p in start.items():
                    r = surface(p)
                    if r is not None: offsets[v] = (p - r[0]).dot(r[1].normalized())
            for v, p in curve_handles.apply(hs, start, surface=surface, offsets=offsets).items():
                v.co = Mi @ p
        bm.to_mesh(target.data)
        bm.free()
        target.data.update()
        for o in context.selected_objects: o.select_set(False)
        cu = cobj.data
        bpy.data.objects.remove(cobj)
        bpy.data.curves.remove(cu)
        target.select_set(True)
        context.view_layer.objects.active = target
        bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, 'Apply Curve: done')
        return {'FINISHED'}


class VIEW3D_MT_retopoflow_helpers(Menu):
    bl_idname = 'VIEW3D_MT_retopoflow_helpers'
    bl_label = 'RetopoFlow'

    def draw(self, context):
        layout = self.layout
        for op in (MESH_OT_RetopoFlow_Relax, MESH_OT_RetopoFlow_Even, MESH_OT_RetopoFlow_TwistLoops,
                   MESH_OT_RetopoFlow_DiamondBevel, MESH_OT_RetopoFlow_RotateTopology, MESH_OT_RetopoFlow_EditAsCurve):
            layout.operator(op.bl_idname, text=op.bl_label.replace(' (RetopoFlow)', ''))
        layout.operator('cgcookie.retopoflow_autofill', text='AutoFill')


def menu_func(self, context):
    self.layout.menu(VIEW3D_MT_retopoflow_helpers.bl_idname)


def curve_menu_func(self, context):
    self.layout.operator(CURVE_OT_RetopoFlow_ApplyCurve.bl_idname, text='Apply Curve (RetopoFlow)')


CLASSES = [MESH_OT_RetopoFlow_Relax, MESH_OT_RetopoFlow_Even, MESH_OT_RetopoFlow_TwistLoops,
           MESH_OT_RetopoFlow_DiamondBevel, MESH_OT_RetopoFlow_RotateTopology, MESH_OT_RetopoFlow_EditAsCurve,
           CURVE_OT_RetopoFlow_ApplyCurve, VIEW3D_MT_retopoflow_helpers]
MESH_MENUS = ('VIEW3D_MT_edit_mesh_context_menu', 'VIEW3D_MT_edit_mesh_vertices', 'VIEW3D_MT_edit_mesh_edges',
              'VIEW3D_MT_edit_mesh_faces')
CURVE_MENUS = ('VIEW3D_MT_edit_curve_context_menu', 'VIEW3D_MT_object_context_menu')


def register_menus():
    for name in MESH_MENUS: getattr(bpy.types, name).append(menu_func)
    for name in CURVE_MENUS: getattr(bpy.types, name).append(curve_menu_func)


def unregister_menus():
    for name in MESH_MENUS:
        try: getattr(bpy.types, name).remove(menu_func)
        except Exception: pass
    for name in CURVE_MENUS:
        try: getattr(bpy.types, name).remove(curve_menu_func)
        except Exception: pass
