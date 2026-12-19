'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore
Modified for RetopoQuick by Fatih Kavaklı, 2026 (see README.md, Attribution).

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
F3, menus, Python, one undo step, redo panel. They do not need a RetopoQuick session.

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
import math
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree


def edit_space(context, obj):
    '''(to_world, to_local, project(p) -> point | None, mirror axes, mirror threshold) for `obj`.
    to_local clamps to the Mirror modifier's real side when it clips (RetopoQuick's convention).'''
    M = obj.matrix_world.copy()
    Mi = M.inverted_safe()
    mirror = next((m for m in obj.modifiers if m.type == 'MIRROR' and m.show_viewport), None)
    from .lib.blender import mirror_axis_is_own        # (about another object's plane: Blender's, not clamped here)
    axes = tuple(a for i, (a, on) in enumerate(zip('xyz', mirror.use_axis)) if on and mirror_axis_is_own(obj, mirror, i)) if mirror else ()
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
        from .geometry.source_query import SourceIndex
        index = SourceIndex.from_context(context, exclude=[obj], mesh_only=True)
        if index.objects:
            def project(p):
                h = index.nearest(p)
                return h.location if h is not None else None
            project.surface = lambda p: (lambda h: (h.location, h.normal) if h is not None else None)(index.nearest(p))
    except Exception as e:
        print(f'RetopoQuick helper operators: no source projection ({e})')
    th = (mirror.merge_threshold if mirror else 0.0) * 1.01 + 1e-9
    return to_world, to_local, project, (axes if clip else ()), th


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
        return context.mode == 'EDIT_MESH' and obj is not None and obj.type == 'MESH'

    def surface_for(self, bm, space, mode):
        to_world, _, project, _, _ = space
        if mode == 'ORIGINAL': return original_surface(bm, to_world)
        if mode == 'SOURCES' and project is not None: return project, project.surface
        return None, None

    def execute(self, context):
        from .geometry import mesh_ops
        from .geometry import topology_check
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


class RETOPOQUICK_OT_helper_relax(HelperOperator, Operator):
    """Relax the selected vertices towards an even arrangement on the surface (the Relax Brush's algorithm)"""
    bl_idname = 'retopoquick.helper_relax'
    bl_label = 'Relax (RetopoQuick)'

    iterations: IntProperty(name='Iterations', description='Relax steps (more = stronger)', min=1, max=200, default=5)
    strength: FloatProperty(name='Strength', description='How far each step moves', min=0.0, max=1.0, default=0.5)
    boundary: EnumProperty(name='Boundary', items=[
        ('SLIDE', 'Slide', 'Mesh-boundary vertices slide along their boundary'),
        ('FIXED', 'Fixed', 'Mesh-boundary vertices do not move'),
        ('FREE', 'Free', 'Mesh-boundary vertices relax like the others')], default='SLIDE')
    snap: EnumProperty(name='Snap', items=SNAP_ITEMS, default='ORIGINAL')

    def operate(self, context, bm, space):
        from .geometry import helper_ops
        to_world, to_local, _, _, _ = space
        verts = [v for v in bm.verts if v.select]
        if not verts: raise helper_ops.HelperError('Relax: select the vertices to relax')
        _, surface = self.surface_for(bm, space, self.snap)
        moved = helper_ops.relax(bm, verts, to_world=to_world, to_local=to_local, surface=surface,
                                 iterations=self.iterations, strength=self.strength, boundary=self.boundary)
        self._touched_faces = self.faces_around(moved)
        return f'{len(moved)} vertices relaxed', None


class RETOPOQUICK_OT_helper_snap_to_source(HelperOperator, Operator):
    """Move the vertices onto the nearest surface of the source meshes (after a source was moved, rotated or reshaped)"""
    bl_idname = 'retopoquick.helper_snap_to_source'
    bl_label = 'Snap to Source (RetopoQuick)'

    selected_only: BoolProperty(name='Selected Only', description='Snap only the selected vertices; off: every visible vertex', default=True)

    def operate(self, context, bm, space):
        '''Per source the matrices are folded once (target local -> query space -> target local, or world when the
        mirror clamps), so each vertex costs one BVH lookup and two matrix products per source.'''
        from .geometry import helper_ops
        from .geometry.source_query import SourceIndex
        obj = context.edit_object
        _, to_local, _, clip_axes, _ = space
        verts = [v for v in bm.verts if not v.hide and (v.select or not self.selected_only)]
        if not verts: raise helper_ops.HelperError('Snap to Source: select the vertices to snap')
        index = SourceIndex.from_context(context, exclude=[obj], mesh_only=True)
        if not index.objects: raise helper_ops.HelperError('Snap to Source: no visible source mesh')
        Mt = obj.matrix_world.copy()
        Mti = Mt.inverted_safe()
        sources = []
        for src, geom in index._sources:
            m, minv, _, _, sim, s = index._xf(src)
            if sim: bvh, to_q, from_q, scale = geom.bvh, minv @ Mt, m, s
            else: bvh, to_q, from_q, scale = geom.world_bvh(src, index.depsgraph), Mt, Matrix.Identity(4), 1.0
            sources.append((bvh.find_nearest, to_q, from_q if clip_axes else Mti @ from_q, scale))
        n = 0
        for v in verts:
            best_d, best = math.inf, None
            for find_nearest, to_q, from_q, scale in sources:
                p, _, _, d = find_nearest(to_q @ v.co)
                if p is not None and d * scale < best_d: best_d, best = d * scale, from_q @ p
            if best is None: continue
            v.co = to_local(best) if clip_axes else best
            n += 1
        return f'{n} vertices snapped', None


class RETOPOQUICK_OT_helper_even(HelperOperator, Operator):
    """Evenly space the selection: edge paths along their curve (corners kept), face regions by equalizing their faces"""
    bl_idname = 'retopoquick.helper_even'
    bl_label = 'Even (RetopoQuick)'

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
        from .geometry import helper_ops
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


class RETOPOQUICK_OT_helper_twist_loops(HelperOperator, Operator):
    """Twist the selected edge loops about their own axes, interpolated from the first loop (0) to the last (full angle)"""
    bl_idname = 'retopoquick.helper_twist_loops'
    bl_label = 'Twist (RetopoQuick)'

    angle: FloatProperty(name='Angle', subtype='ANGLE', default=0.7854)
    retain_shape: BoolProperty(name='Retain Shape', description='Slide the vertices along each loop (off: turn each loop rigidly)', default=True)
    reverse: BoolProperty(name='Reverse', description='Start the interpolation at the other end of the loop sequence', default=False)
    snap: EnumProperty(name='Snap', items=SNAP_ITEMS, default='NONE')

    def operate(self, context, bm, space):
        from .geometry import helper_ops
        to_world, to_local, _, _, _ = space
        edges = [e for e in bm.edges if e.select]
        project, _ = self.surface_for(bm, space, self.snap)
        moved, loops = helper_ops.twist_loops(bm, edges, angle=self.angle, to_world=to_world, to_local=to_local,
                                              retain_shape=self.retain_shape, project=project, reverse=self.reverse)
        self._touched_faces = self.faces_around(moved)
        return f'{len(loops)} loop(s) twisted', None


class RETOPOQUICK_OT_helper_diamond_bevel(HelperOperator, Operator):
    """Crease the selected edge chain: two parallel edge rows, inner ends capped with diamond quads (RetopoQuick Diamond)"""
    bl_idname = 'retopoquick.helper_diamond_bevel'
    bl_label = 'Diamond (RetopoQuick)'

    width: FloatProperty(name='Width', description='Offset of the new rows, as a fraction of the side edges', min=0.05, max=0.45, default=0.25)

    def operate(self, context, bm, space):
        from .geometry import helper_ops
        to_world, to_local, _, _, _ = space
        edges = [e for e in bm.edges if e.select]
        new = helper_ops.diamond_bevel(bm, edges, width=self.width, to_world=to_world, to_local=to_local)
        self._touched_faces = {f for e in new for f in e.link_faces}
        return f'{len(new)} new edges', ((), new, ())


class RETOPOQUICK_OT_helper_rotate_topology(HelperOperator, Operator):
    """Rotate the topology of the selected face region along its boundary (the shape and the boundary stay)"""
    bl_idname = 'retopoquick.helper_rotate_topology'
    bl_label = 'Flow Rotate (RetopoQuick)'

    steps: IntProperty(name='Steps', description='Boundary vertices the grid corners move', min=-32, max=32, default=1)

    def operate(self, context, bm, space):
        from .geometry import helper_ops
        to_world, to_local, _, _, _ = space
        faces = [f for f in bm.faces if f.select]
        project, _ = original_surface(bm, to_world)
        new = helper_ops.rotate_topology(bm, faces, steps=self.steps, to_world=to_world, to_local=to_local, project=project)
        self._touched_faces = set(new) | {g for f in new for v in f.verts for g in v.link_faces}
        return f'{len(new)} faces', ((), (), new)


class RETOPOQUICK_OT_helper_edit_as_curve(Operator):
    """Edit the selection with the Curve system (edge paths, face strips, face patches): a Bezier curve object; apply it with Apply Curve"""
    bl_idname = 'retopoquick.helper_edit_as_curve'
    bl_label = 'Curve Edit (RetopoQuick)'
    bl_options = {'REGISTER', 'UNDO'}

    spacing: IntProperty(name='Spacing', description='A control point every N path points (plus corners and ends)', min=1, max=64, default=4)
    corner_angle: FloatProperty(name='Corner Angle', description='Turns sharper than this are corner points (degrees)', min=0.0, max=180.0, default=45.0)

    @classmethod
    def poll(cls, context):
        return HelperOperator.poll.__func__(cls, context)

    def execute(self, context):
        from .geometry import curve_handles
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        M = obj.matrix_world.copy()
        to_world = lambda co: M @ Vector(co)
        sets = []
        for path in curve_handles.paths_from_selection(bm, to_world, corner_angle=self.corner_angle):
            try: sets.append(curve_handles.CurveHandleSet(path, spacing=self.spacing))
            except curve_handles.CurveError: pass
        if not sets:
            self.report({'WARNING'}, 'Curve Edit: select edge paths, face strips or a face patch')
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
        self.report({'INFO'}, f'Curve Edit: {len(sets)} curve(s); edit them, then run Apply Curve')
        return {'FINISHED'}


class RETOPOQUICK_OT_helper_apply_curve(Operator):
    """Move the mesh onto the edited curve (shared Curve Handle System deformation) and remove the curve"""
    bl_idname = 'retopoquick.helper_apply_curve'
    bl_label = 'Apply Curve (RetopoQuick)'
    bl_options = {'REGISTER', 'UNDO'}

    snap: EnumProperty(name='Snap', items=SNAP_ITEMS, default='ORIGINAL')

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return o is not None and o.type == 'CURVE' and 'rf_edit_target' in o

    def execute(self, context):
        from .geometry import curve_handles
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
            self.report({'WARNING'}, 'Apply Curve: the mesh changed since Curve Edit; nothing applied')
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
                                     '(insert / remove points with the RetopoQuick Curve instead)')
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


# ----------------------------------------------------------------------------- M20 cleanup / Topology Health

CATEGORY_LABELS = {
    'DUPLICATE_VERTS': 'Duplicate vertices', 'DEGENERATE_EDGES': 'Degenerate edges', 'DEGENERATE_FACES': 'Degenerate faces',
    'LOOSE_VERTS': 'Loose vertices', 'LOOSE_EDGES': 'Loose edges', 'SMALL_ISLANDS': 'Small islands',
    'NON_MANIFOLD_EDGES': 'Non-manifold edges', 'NON_MANIFOLD_VERTS': 'Non-manifold vertices', 'FLIPPED_FACES': 'Flipped faces',
    'INTERIOR_FACES': 'Interior faces', 'HOLES': 'Holes', 'OPEN_BOUNDARIES': 'Open boundaries', 'NGONS': 'N-gons',
    'CONCAVE_FACES': 'Concave faces', 'NON_PLANAR_FACES': 'Non-planar faces', 'TRIANGLES': 'Triangles',
    'SURFACE_DEVIATION': 'Off the source surface',
}
SEVERITY_ICONS = {'INFO': 'INFO', 'WARNING': 'ERROR', 'ERROR': 'CANCEL', 'CRITICAL': 'CANCEL'}
REPAIR_OF = {c: op for op, cats in {
    'MERGE': ('DUPLICATE_VERTS',), 'DEGENERATE': ('DEGENERATE_EDGES', 'DEGENERATE_FACES'),
    'LOOSE': ('LOOSE_VERTS', 'LOOSE_EDGES', 'SMALL_ISLANDS'), 'NORMALS': ('FLIPPED_FACES',), 'INTERIOR': ('INTERIOR_FACES',),
    'HOLES': ('HOLES',), 'TRIANGULATE': ('NGONS', 'NON_PLANAR_FACES', 'CONCAVE_FACES'), 'SNAP': ('SURFACE_DEVIATION',),
}.items() for c in cats}
SETTING_KEYS = ('merge_distance', 'planar_tolerance', 'small_island_faces', 'max_deviation')
HEALTH = {}
PANEL_TRIANGULATE = {'CONCAVE_FACES': 'INVALID_CONCAVE', 'NON_PLANAR_FACES': 'NON_PLANAR', 'NGONS': 'NGONS'}                 # object name -> {'key', 'scope', 'rows': {category: (count, worst severity)}, 'deviation'}


def health_key(bm):
    '''Changes when the topology changes (the panel then says the analysis is out of date).'''
    return (len(bm.verts), len(bm.edges), len(bm.faces))


def cleanup_settings(op, context, obj):
    from .geometry import cleanup
    to_world, to_local, project, axes, th = edit_space(context, obj)
    st = cleanup.Settings(merge_distance=op.merge_distance, planar_tolerance=op.planar_tolerance,
                          small_island_faces=op.small_island_faces,
                          max_deviation=(op.max_deviation if op.max_deviation > 0 else None),
                          mirror_axes=axes, to_local=to_local,
                          mirror_threshold=th)
    surface = project.surface if project is not None else None
    return st, surface, (to_world, to_local, project, axes, th)


def cleanup_analyze(op, context, bm, categories=None):
    from .geometry import cleanup
    obj = context.edit_object
    st, surface, space = cleanup_settings(op, context, obj)
    R = cleanup.analyze(bm, to_world=space[0], scope=op.scope, settings=st, surface=surface, categories=categories)
    return R, st, surface, space


def store_health(obj, bm, R, scope, op=None):
    order = ('CRITICAL', 'ERROR', 'WARNING', 'INFO')
    rows = {}
    for cat, issues in R.items():
        if issues: rows[cat] = (len(issues), min((i.severity for i in issues), key=order.index))
    settings = {k: getattr(op, k) for k in SETTING_KEYS} if op is not None else {}
    HEALTH[obj.name] = {'key': health_key(bm), 'scope': scope, 'rows': rows, 'deviation': getattr(R, 'deviation', None),
                        'settings': settings}


class CleanupProps:
    scope: EnumProperty(name='Scope', items=[('ALL', 'Entire Mesh', 'Analyze / repair all geometry'),
                                             ('SELECTED', 'Selected', 'Only the selected geometry')], default='ALL')
    merge_distance: FloatProperty(name='Merge Distance', description='World distance under which vertices are duplicates',
                                  min=0.0, default=0.0001, precision=6, step=0.001)
    planar_tolerance: FloatProperty(name='Planar Tolerance', description='Degrees between a face\'s triangles before it counts as non-planar',
                                    min=0.0, max=90.0, default=5.0)
    small_island_faces: IntProperty(name='Small Island Faces', description='Islands with at most this many faces are reported', min=0, default=4)
    max_deviation: FloatProperty(name='Max Surface Deviation', description='World distance from the source surface (0: not checked)',
                                 min=0.0, default=0.0, precision=5)


class RETOPOQUICK_OT_helper_cleanup_analyze(CleanupProps, Operator):
    """Analyze the mesh for cleanup issues (does not change anything); results in the Topology Health panel"""
    bl_idname = 'retopoquick.helper_cleanup_analyze'
    bl_label = 'Analyze Topology (RetopoQuick)'
    bl_options = {'REGISTER'}                    # read only: no undo step

    @classmethod
    def poll(cls, context):
        return HelperOperator.poll.__func__(cls, context)

    def execute(self, context):
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        R, *_ = cleanup_analyze(self, context, bm)
        store_health(obj, bm, R, self.scope, self)
        rows = HEALTH[obj.name]['rows']
        bad = sum(n for c, (n, s) in rows.items() if s in ('ERROR', 'CRITICAL'))
        listed = ', '.join(f'{CATEGORY_LABELS[c]} {n}' for c, (n, s) in rows.items() if s != 'INFO')
        self.report({'INFO'}, f'Topology ({self.scope.lower()}): {bad} error(s); {listed or "no problems"}')
        for area in context.screen.areas:
            if area.type == 'VIEW_3D': area.tag_redraw()
        return {'FINISHED'}


class RETOPOQUICK_OT_helper_cleanup_select(CleanupProps, Operator):
    """Select (and frame) the elements of one cleanup category"""
    bl_idname = 'retopoquick.helper_cleanup_select'
    bl_label = 'Select Topology Issue (RetopoQuick)'
    bl_options = {'REGISTER', 'UNDO'}

    category: EnumProperty(name='Category', items=[(c, CATEGORY_LABELS[c], '') for c in CATEGORY_LABELS])
    frame: BoolProperty(name='Frame', description='Frame the selection in the view', default=True)

    @classmethod
    def poll(cls, context):
        return HelperOperator.poll.__func__(cls, context)

    def execute(self, context):
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        R, *_ = cleanup_analyze(self, context, bm, categories=[self.category])
        vs, es, fs = R.elements(self.category)
        for x in list(bm.verts) + list(bm.edges) + list(bm.faces): x.select = False
        for f in fs: f.select = True
        for e in es: e.select = True
        for v in vs: v.select = True
        for f in fs:
            for e in f.edges: e.select = True
            for v in f.verts: v.select = True
        for e in es:
            for v in e.verts: v.select = True
        bmesh.update_edit_mesh(obj.data)
        n = R.count(self.category)
        if n and self.frame and context.area and context.area.type == 'VIEW_3D':
            try: bpy.ops.view3d.view_selected()
            except RuntimeError: pass
        self.report({'INFO'}, f'{CATEGORY_LABELS[self.category]}: {n} selected')
        return {'FINISHED'}


class RETOPOQUICK_OT_helper_cleanup_repair(CleanupProps, HelperOperator, Operator):
    """Repair one kind of cleanup issue (preview and confirm; one undo step; validated afterwards)"""
    bl_idname = 'retopoquick.helper_cleanup_repair'
    bl_label = 'Repair (RetopoQuick)'

    operation: EnumProperty(name='Operation', items=[
        ('MERGE', 'Merge by Distance', 'Merge duplicate vertices'),
        ('DEGENERATE', 'Remove Degenerate', 'Collapse zero-length edges, remove faces without area'),
        ('LOOSE', 'Delete Loose', 'Delete loose vertices (and optionally loose edges / small islands)'),
        ('NORMALS', 'Recalculate Normals', 'Consistent winding on the components with flipped faces'),
        ('INTERIOR', 'Delete Interior Faces', 'Delete faces whose every edge has more than two faces'),
        ('HOLES', 'Fill Holes', 'Fill holes with the Patch Solver (Auto Fill); ambiguous holes stay open'),
        ('TRIANGULATE', 'Triangulate', 'Triangulate the chosen kind of faces'),
        ('SNAP', 'Snap to Source', 'Move vertices off the source surface back onto it')], default='MERGE')
    preserve_boundaries: BoolProperty(name='Preserve Boundaries', description='Merging onto a boundary vertex keeps the boundary in place', default=True)
    preserve_seams: BoolProperty(name='Preserve Seams', default=False)
    preserve_sharp: BoolProperty(name='Preserve Sharp', default=False)
    loose_edges: BoolProperty(name='Loose Edges', description='Also delete edges without faces (edge-only topology may be intentional)', default=False)
    loose_islands: BoolProperty(name='Small Islands', description='Also delete small disconnected islands', default=False)
    inside: BoolProperty(name='Inside', description='Normals point inside', default=False)
    triangulate: EnumProperty(name='Faces', items=[
        ('INVALID_CONCAVE', 'Self-intersecting', 'Only faces whose edges cross'),
        ('NON_PLANAR', 'Non-planar', 'Strongly non-planar faces'),
        ('NGONS', 'N-gons', 'All n-gons')], default='INVALID_CONCAVE')
    max_move: FloatProperty(name='Max Move', description='Snap: vertices further than this from the surface are left (0: no limit)', min=0.0, default=0.0)

    def invoke(self, context, event):
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        from .geometry import cleanup
        if self.operation == 'SNAP' and self.max_deviation <= 0: self.max_deviation = 1e-6
        R, *_ = cleanup_analyze(self, context, bm, categories=cleanup.OPERATIONS[self.operation])
        self._preview = [f'{self.operation.title()} ({self.scope.lower()})'] + \
                        [f'{CATEGORY_LABELS[c]}: {R.count(c)} ({sum(len(i.verts) for i in R.get(c, ()))} verts, '
                         f'{sum(len(i.faces) for i in R.get(c, ()))} faces)' for c in cleanup.OPERATIONS[self.operation]]
        if self.operation == 'MERGE':
            vs = sum(len(i.verts) for i in R.get('DUPLICATE_VERTS', ()))
            self._preview.append(f'Result: {vs} vertices -> {R.count("DUPLICATE_VERTS")}')
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        col = self.layout.column()
        for line in getattr(self, '_preview', []): col.label(text=line)
        col.separator()
        col.prop(self, 'scope')
        if self.operation == 'MERGE':
            col.prop(self, 'merge_distance'); col.prop(self, 'preserve_boundaries'); col.prop(self, 'preserve_seams'); col.prop(self, 'preserve_sharp')
        elif self.operation == 'LOOSE':
            col.prop(self, 'loose_edges'); col.prop(self, 'loose_islands'); col.prop(self, 'small_island_faces')
        elif self.operation == 'NORMALS':
            col.prop(self, 'inside')
        elif self.operation == 'TRIANGULATE':
            col.prop(self, 'triangulate'); col.prop(self, 'planar_tolerance')
        elif self.operation == 'SNAP':
            col.prop(self, 'max_deviation'); col.prop(self, 'max_move')

    def operate(self, context, bm, space):
        from .geometry import cleanup
        obj = context.edit_object
        cats = cleanup.OPERATIONS[self.operation]
        if self.operation == 'SNAP' and self.max_deviation <= 0: self.max_deviation = 1e-6
        R, st, surface, (to_world, to_local, project, axes, th) = cleanup_analyze(self, context, bm, categories=cats)
        before = {c: R.count(c) for c in cats}
        sel = None
        op = self.operation
        if op == 'MERGE':
            merged, skipped, surv = cleanup.merge_duplicates(bm, R, to_world=to_world, preserve_boundaries=self.preserve_boundaries,
                                                             preserve_seams=self.preserve_seams, preserve_sharp=self.preserve_sharp)
            self._touched_faces = {f for v in surv for f in v.link_faces}
            sel = (surv, (), ())
        elif op == 'DEGENERATE':
            scale = max(obj.matrix_world.to_scale()) or 1.0
            cleanup.remove_degenerate(bm, R, to_world=to_world, dist=1e-6 / scale)
        elif op == 'LOOSE':
            cleanup.delete_loose(bm, R, verts=True, edges=self.loose_edges, islands=self.loose_islands)
        elif op == 'NORMALS':
            cleanup.recalc_normals(bm, R, inside=self.inside)
        elif op == 'INTERIOR':
            cleanup.delete_interior(bm, R)
        elif op == 'HOLES':
            filled, skipped, new = cleanup.fill_holes(bm, R, to_world=to_world, to_local=to_local, project=project,
                                                      mirror_axes=axes, mirror_threshold=th)
            self._touched_faces = set(new)
            sel = ((), (), new)
            if skipped: self.report({'WARNING'}, f'{len(skipped)} hole(s) left open: ' + '; '.join(w for _, w in skipped[:3]))
        elif op == 'TRIANGULATE':
            if self.triangulate == 'INVALID_CONCAVE':
                faces = [f for i in R.get('CONCAVE_FACES', ()) if i.info.get('self intersecting') for f in i.faces]
            elif self.triangulate == 'NON_PLANAR':
                faces = [f for i in R.get('NON_PLANAR_FACES', ()) if i.info.get('class') == 'strong' for f in i.faces]
            else:
                faces = [f for i in R.get('NGONS', ()) for f in i.faces]
            tris = cleanup.triangulate(bm, faces)
            sel = ((), (), tris)
        elif op == 'SNAP':
            if surface is None: raise cleanup.RepairError('Snap to Source: no source objects (other visible meshes) to snap to')
            vs = [v for i in R.get('SURFACE_DEVIATION', ()) for v in i.verts]
            snapped, skipped = cleanup.snap_to_surface(bm, vs, to_world=to_world, to_local=to_local, surface=surface,
                                                       max_move=self.max_move or None)
            self._touched_faces = {f for v in snapped for f in v.link_faces}
            sel = (snapped, (), ())
            if skipped: self.report({'WARNING'}, f'{len(skipped)} vertex(es) left (too far, or the move would fold a face)')
        # post validation: the issues this operation repairs are counted again
        R2, *_ = cleanup_analyze(self, context, bm, categories=cats)
        after = {c: R2.count(c) for c in cats}
        full, *_ = cleanup_analyze(self, context, bm)
        store_health(obj, bm, full, self.scope, self)
        return 'before ' + ', '.join(f'{CATEGORY_LABELS[c]} {before[c]}' for c in cats) + ' | after ' + \
               ', '.join(f'{CATEGORY_LABELS[c]} {after[c]}' for c in cats), sel


class VIEW3D_PT_retopoquick_health(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'RetopoQuick'
    bl_label = 'Topology Health'
    bl_context = 'mesh_edit'

    @classmethod
    def poll(cls, context):
        # its buttons cannot run during a RetopoFlow session (operator poll): hide it then
        return HelperOperator.poll.__func__(cls, context)

    def draw(self, context):
        layout = self.layout
        obj = context.edit_object
        row = layout.row(align=True)
        op = row.operator(RETOPOQUICK_OT_helper_cleanup_analyze.bl_idname, text='Analyze', icon='VIEWZOOM'); op.scope = 'ALL'
        op = row.operator(RETOPOQUICK_OT_helper_cleanup_analyze.bl_idname, text='Selected'); op.scope = 'SELECTED'
        data = HEALTH.get(obj.name) if obj else None
        if not data:
            layout.label(text='Not analyzed yet')
            return
        bm = bmesh.from_edit_mesh(obj.data)
        if data['key'] != health_key(bm):
            layout.label(text='Out of date: the mesh changed', icon='ERROR')
        layout.label(text=f'Scope: {data["scope"].lower()}')
        if not data['rows']: layout.label(text='No issues', icon='CHECKMARK')
        for cat in CATEGORY_LABELS:
            if cat not in data['rows']: continue
            n, sev = data['rows'][cat]
            r = layout.row(align=True)
            s = r.operator(RETOPOQUICK_OT_helper_cleanup_select.bl_idname, text=f'{CATEGORY_LABELS[cat]}  {n}', icon=SEVERITY_ICONS[sev])
            s.category = cat; s.scope = data['scope']
            for k, v in data.get('settings', {}).items(): setattr(s, k, v)
            if cat in REPAIR_OF:
                f = r.operator(RETOPOQUICK_OT_helper_cleanup_repair.bl_idname, text='', icon='TOOL_SETTINGS')
                f.operation = REPAIR_OF[cat]; f.scope = data['scope']
                for k, v in data.get('settings', {}).items(): setattr(f, k, v)
                if cat == 'LOOSE_EDGES': f.loose_edges = True
                if cat == 'SMALL_ISLANDS': f.loose_islands = True
                if cat in PANEL_TRIANGULATE: f.triangulate = PANEL_TRIANGULATE[cat]
        if data.get('deviation'):
            d = data['deviation']
            layout.label(text=f'Source deviation: max {d["max"]:.4f}, mean {d["mean"]:.4f}')


class VIEW3D_MT_retopoquick_helpers(Menu):
    bl_idname = 'VIEW3D_MT_retopoquick_helpers'
    bl_label = 'RetopoQuick'

    def draw(self, context):
        layout = self.layout
        for op in (RETOPOQUICK_OT_helper_relax, RETOPOQUICK_OT_helper_even, RETOPOQUICK_OT_helper_twist_loops,
                   RETOPOQUICK_OT_helper_diamond_bevel, RETOPOQUICK_OT_helper_rotate_topology, RETOPOQUICK_OT_helper_edit_as_curve):
            layout.operator(op.bl_idname, text=op.bl_label.replace(' (RetopoQuick)', ''))
        layout.operator(RETOPOQUICK_OT_helper_snap_to_source.bl_idname, text='Snap Selected to Source').selected_only = True
        layout.operator(RETOPOQUICK_OT_helper_snap_to_source.bl_idname, text='Snap All to Source').selected_only = False
        layout.operator('retopoquick.autofill', text='Auto Fill')
        layout.separator()
        layout.operator(RETOPOQUICK_OT_helper_cleanup_analyze.bl_idname, text='Analyze Topology', icon='VIEWZOOM')
        layout.operator_menu_enum(RETOPOQUICK_OT_helper_cleanup_repair.bl_idname, 'operation', text='Repair')


def menu_func(self, context):
    self.layout.menu(VIEW3D_MT_retopoquick_helpers.bl_idname)


def curve_menu_func(self, context):
    self.layout.operator(RETOPOQUICK_OT_helper_apply_curve.bl_idname, text='Apply Curve (RetopoQuick)')


CLASSES = [RETOPOQUICK_OT_helper_relax, RETOPOQUICK_OT_helper_even, RETOPOQUICK_OT_helper_twist_loops,
           RETOPOQUICK_OT_helper_diamond_bevel, RETOPOQUICK_OT_helper_rotate_topology, RETOPOQUICK_OT_helper_edit_as_curve,
           RETOPOQUICK_OT_helper_apply_curve, RETOPOQUICK_OT_helper_snap_to_source, VIEW3D_MT_retopoquick_helpers,
           RETOPOQUICK_OT_helper_cleanup_analyze, RETOPOQUICK_OT_helper_cleanup_select, RETOPOQUICK_OT_helper_cleanup_repair]
# VIEW3D_PT_retopoquick_health is not registered any more: its draw is the Properties > Tool >
# RetopoQuick > Repair and Topology Health section (native_ui), one place for it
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
