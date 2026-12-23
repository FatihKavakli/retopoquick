# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''The user's topology presets of the Anatomy tool in the sidebar: made from selected faces, their points and loop
counts marked on the mesh, picked in the Joint list and in the bar (core/anatomy_presets.py has the files).'''

import bmesh
import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

from ..core import anatomy_presets as files
from ..geometry import anatomy_preset
from ..geometry.anatomy_preset import PresetError

# action -> (label, icon, tooltip)
ACTIONS = {
    'NEW':    ('New From Faces', 'ADD', 'Make a preset of the selected faces: a tube goes around a limb, any other shape lies on the surface'),
    'POINTS': ('Add Points', 'VERTEXSEL', 'Make every selected vertex a handle you can drag when the preset is placed'),
    'LOOPS':  ('Add Loop Count', 'EDGESEL', 'Make the number of loops a setting: select the edges in a row that go across them'),
    'CLEAR':  ('Clear Settings', 'X', 'Take all points and loop counts off the preset'),
    'EDIT':   ('Edit', 'EDITMODE_HLT', 'Put the faces of the preset back where they were modelled and select them'),
    'UPDATE': ('Update', 'FILE_REFRESH', 'Give the preset the selected faces; its points and loop counts stay where they still fit'),
    'DELETE': ('Delete', 'TRASH', 'Delete the preset and its file'),
    'FOLDER': ('Open Folder', 'FILE_FOLDER', 'Open the folder of the preset files, to share them or to add some'),
}
FREE = {'NEW', 'FOLDER'}                # (the others need a preset)
# action that changes the only file of a preset -> (question, what goes)
ASK = {
    'UPDATE': ('Update the preset {}?', 'The selected faces replace the ones in its file, this cannot be undone.'),
    'CLEAR':  ('Clear the settings of {}?', 'All its points and loop counts go, this cannot be undone.'),
    'DELETE': ('Delete the preset {}?', 'Its file goes too, this cannot be undone.'),
}


def _tool():
    from .interface import session_tool
    return session_tool('Anatomy')


def _current():
    '''The name of the preset in the bar, or an empty text.'''
    t = _tool()
    return t.preset if t is not None else ''


def _use(name):
    '''Puts a preset, or the elbow, in the bar without changing a widget.'''
    from ..config.options import options
    from ..lib.blender import tag_redraw_all
    from ..tools.anatomy.tool import PRESET
    options['anatomy type'] = PRESET + name if name else 'ELBOW'
    tag_redraw_all('RetopoQuick anatomy preset', only_tag=False)


def _faces(ob, bm):
    '''(places, faces by index, directions that are out of the surface) of the selected faces, in world space.'''
    from ..core.parts.sources import shared_surface
    m, turn = ob.matrix_world, ob.matrix_world.inverted_safe().transposed().to_3x3()
    picked = [f for f in bm.faces if f.select and not f.hide]
    if not picked: raise PresetError('select the faces of the preset')
    if len(picked) > 2 * anatomy_preset.MAX_VERTS: raise PresetError(f'more than {anatomy_preset.MAX_VERTS} vertices')
    ids = {v: i for i, v in enumerate(dict.fromkeys(v for f in picked for v in f.verts))}
    places = [m @ v.co for v in ids]
    surface = shared_surface(_tool().rfcontext)[1]
    size, looks = max((p - places[0]).length for p in places), []
    for f in picked:
        hit = surface.nearest(m @ f.calc_center_median()) if surface is not None else None
        looks.append(tuple(hit[1] if hit is not None and hit[3] < size / 4 else (turn @ f.normal).normalized()))
    return [tuple(p) for p in places], [tuple(ids[v] for v in f.verts) for f in picked], looks


def _put_back(ob, bm, shape):
    '''Selects the mesh a preset was made of, made again when it is not there.'''
    m, tree = ob.matrix_world, KDTree(len(bm.verts))
    bm.verts.ensure_lookup_table()
    for v in bm.verts: tree.insert(m @ v.co, v.index)
    tree.balance()
    near = [tree.find(p) for p in shape.verts]
    there = all(d is not None and d <= anatomy_preset.SAME * shape.extent for *_, d in near)
    verts = [bm.verts[i] for _, i, _ in near] if there else [bm.verts.new(m.inverted() @ Vector(p)) for p in shape.verts]
    for seq in (bm.faces, bm.edges, bm.verts):
        for x in seq: x.select = False
    bm.select_history.clear()
    for f in shape.faces:
        face = bm.faces.get([verts[i] for i in f]) or bm.faces.new([verts[i] for i in f])
        face.hide = False
        face.select = True
        face.normal_update()
    bm.select_flush_mode()


class RETOPOQUICK_OT_anatomy_preset(bpy.types.Operator):
    '''A topology preset action'''
    bl_idname = 'retopoquick.anatomy_preset'
    bl_label = 'Topology Preset'
    bl_options = {'UNDO', 'INTERNAL'}

    action: bpy.props.EnumProperty(items=[(a, label, tip) for a, (label, _, tip) in ACTIONS.items()], options={'SKIP_SAVE'})
    name: bpy.props.StringProperty(name='Name', maxlen=anatomy_preset.MAX_NAME, options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, props): return ACTIONS[props.action][2]

    @classmethod
    def poll(cls, context): return context.mode == 'EDIT_MESH' and _tool() is not None

    def invoke(self, context, event):
        wm = context.window_manager
        if self.action in ASK:
            title, message = ASK[self.action]
            return wm.invoke_confirm(self, event, title=title.format(_current()), message=message, confirm_text=ACTIONS[self.action][0], icon='WARNING')
        if self.action not in {'NEW', 'LOOPS'}: return self.execute(context)
        if not self.name: self.name = files.free('Preset') if self.action == 'NEW' else 'Loops'
        return wm.invoke_props_dialog(self, title=ACTIONS[self.action][0], confirm_text='Add')

    def draw(self, context):
        self.layout.activate_init = True
        self.layout.prop(self, 'name')

    def execute(self, context):
        try: self.run(context)
        except (PresetError, OSError) as x:
            self.report({'ERROR'}, f'Preset: {x}')
            return {'CANCELLED'}
        return {'FINISHED'}

    def run(self, context):
        '''The action; PresetError or OSError when it cannot be done.'''
        a, name, ob = self.action, _current(), context.edit_object
        if a == 'FOLDER': return bpy.ops.wm.path_open(filepath=files.folder())
        bm = bmesh.from_edit_mesh(ob.data)
        if a == 'NEW':
            verts, faces, looks = _faces(ob, bm)
            name = files.add(self.name, anatomy_preset.make(verts, faces, looks=looks))
            _tool().anatomy_cancel()
            self.report({'INFO'}, f'{name} is in the bar: add points and loop counts, or click the place on the source')
            return _use(name)
        shape = files.get(name) if name else None
        if shape is None: raise PresetError('pick a preset first')
        if a == 'EDIT':
            _put_back(ob, bm, shape)
            return bmesh.update_edit_mesh(ob.data)
        if a == 'DELETE':
            files.remove(name)
            _tool().anatomy_cancel()
            return _use('')
        if a == 'CLEAR': new = anatomy_preset.Shape(shape.verts, shape.faces)
        elif a == 'UPDATE':
            verts, faces, looks = _faces(ob, bm)
            new = anatomy_preset.make(verts, faces, like=shape, looks=looks)
            lost = len(shape.points) - len(new.points), len(shape.loops) - len(new.loops)
            if any(lost): self.report({'WARNING'}, f'{lost[0]} point(s) and {lost[1]} loop count(s) do not fit the new faces and are gone')
        else:
            m = ob.matrix_world
            if a == 'POINTS':
                picked = [v for v in bm.verts if v.select and not v.hide]
                if not picked: raise PresetError('select the vertices to make into points')
                if len(picked) > anatomy_preset.MAX_POINTS: raise PresetError(f'at most {anatomy_preset.MAX_POINTS} points')
                new = anatomy_preset.mark_points(shape, shape.find([m @ v.co for v in picked]))
            else:
                picked = [e for e in bm.edges if e.select and not e.hide]
                if not 0 < len(picked) <= anatomy_preset.MAX_COUNT: raise PresetError('select edges in a row that go across the loops')
                ids = shape.find([m @ v.co for e in picked for v in e.verts])
                new = anatomy_preset.mark_loops(shape, anatomy_preset.chain(list(zip(ids[::2], ids[1::2]))), self.name.strip() or 'Loops')
        files.save(name, new)
        _use(name)


def _get_name(self): return _current()


def _set_name(self, value):
    t, old = _tool(), _current()
    if t is None or not old: return
    try: new = files.rename(old, value)
    except OSError as x:
        t._say(str(x))
        return
    if new != old: t.anatomy_renamed(old, new)


def _button(layout, action):
    label, icon, _ = ACTIONS[action]
    row = layout.row(align=True)
    row.operator_context = 'INVOKE_DEFAULT'
    row.enabled = action in FREE or bool(_current())
    row.operator(RETOPOQUICK_OT_anatomy_preset.bl_idname, text=label, icon=icon).action = action


def draw(layout, s):
    '''The section My Presets of the sidebar.'''
    from .interface import _section
    if _tool() is None: return
    body = _section(layout, 'Anatomy', 'My Presets', closed=False)
    if body is None: return
    name = _current()
    shape = files.get(name) if name else None
    _button(body, 'NEW')
    if shape is not None:
        body.prop(s, 'anatomy_preset_name', text='', icon='PRESET')
        counts = ', '.join(l.name for l in shape.loops)
        body.label(text=f'{"Tube" if shape.tube else "Patch"}, {len(shape.points)} points' + (f', {counts}' if counts else ''))
        for pair in (('POINTS', 'LOOPS'), ('EDIT', 'UPDATE'), ('CLEAR', 'DELETE')):
            row = body.row(align=True)
            for a in pair: _button(row, a)
    elif files.usable(): body.label(text='Pick a preset in Joint to change it', icon='INFO')
    else: body.label(text='Select the faces you modelled first', icon='INFO')
    _button(body, 'FOLDER')
    for n in files.names():
        if files.problem(n): body.label(text=f'{n}: {files.problem(n)}', icon='ERROR')


def annotations():
    '''The settings' property of the section (added to RetopoQuickSettings).'''
    return {'anatomy_preset_name': bpy.props.StringProperty(name='Name', description='The name of the preset', maxlen=anatomy_preset.MAX_NAME,
                                                            get=_get_name, set=_set_name)}


def register(): bpy.utils.register_class(RETOPOQUICK_OT_anatomy_preset)


def unregister(): bpy.utils.unregister_class(RETOPOQUICK_OT_anatomy_preset)
