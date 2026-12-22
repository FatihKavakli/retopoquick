# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)

'''
Topology diagnostics: in Edit Mode the mesh's n-gons are tinted red and its triangles yellow,
live, while it is edited (RetopoQuick's tools or Blender's own). Colors only, no text.

The tinted faces are rebuilt only when the edit mesh changed (a depsgraph geometry update of the
edit object), not on every redraw. A toggle in Properties > Tool > RetopoQuick (per scene, on by
default).
'''

import bpy
import bmesh
import gpu
from gpu_extras.batch import batch_for_shader

PROP = 'retopoquick_diagnostics'
NGON = (1.0, 0.05, 0.03, 0.6)           # red
TRI = (1.0, 0.86, 0.0, 0.6)             # yellow

_handle = None
_cache = {'key': None, 'batch': None, 'counts': (0, 0)}
_dirty = [True]


def enabled(context):
    '''On, and only while Retopology View is on.'''
    from .retopology_view import is_on
    scene = getattr(context, 'scene', None)
    return bool(scene is not None and getattr(scene, PROP, False) and is_on(scene))


def _build(obj):
    '''Triangles (world space, lifted a little along the face normals) of the n-gons and triangles.'''
    bm = bmesh.from_edit_mesh(obj.data)
    M = obj.matrix_world
    N3 = M.to_3x3().inverted_safe().transposed()
    # lift: a small fraction of the mesh size, so the tint sits on the faces (no z-fighting)
    dims = obj.dimensions
    lift = max(max(dims) if dims else 0.0, 1e-3) * 0.0008
    coords, colors = [], []
    flip = M.determinant() < 0
    n_ngon = n_tri = 0
    for f in bm.faces:
        k = len(f.verts)
        if k == 4 or f.hide: continue
        color = TRI if k == 3 else NGON
        if k == 3: n_tri += 1
        else: n_ngon += 1
        n = (N3 @ f.normal).normalized() * lift
        vs = [M @ v.co + n for v in f.verts]
        if flip: vs.reverse()           # (a mirrored object: keep the front faces counter-clockwise)
        # a fan from the first vertex (n-gons are mostly convex in retopology; a concave one still
        # gets its area tinted, maybe a little past an inner corner)
        for i in range(1, k - 1):
            coords += [vs[0], vs[i], vs[i + 1]]
            colors += [color, color, color]
    if not coords: return None, (n_ngon, n_tri)
    shader = gpu.shader.from_builtin('SMOOTH_COLOR')
    return batch_for_shader(shader, 'TRIS', {'pos': coords, 'color': colors}), (n_ngon, n_tri)


def _key(obj):
    return (obj.name, obj.data.as_pointer(), tuple(map(tuple, obj.matrix_world)))


def current(context):
    '''(batch, (n-gons, triangles)) for the edit object, rebuilt when it changed.'''
    obj = context.edit_object
    if obj is None or obj.type != 'MESH': return None, (0, 0)
    key = _key(obj)
    if _dirty[0] or _cache['key'] != key:
        try:
            _cache['batch'], _cache['counts'] = _build(obj)
        except Exception as e:
            print(f'RetopoQuick diagnostics: {e}')
            _cache['batch'], _cache['counts'] = None, (0, 0)
        _cache['key'] = key
        _dirty[0] = False
    return _cache['batch'], _cache['counts']


def _draw():
    ctx = bpy.context
    if ctx.mode != 'EDIT_MESH' or not enabled(ctx): return
    batch, _ = current(ctx)
    if batch is None: return
    shader = gpu.shader.from_builtin('SMOOTH_COLOR')
    # on top of the source (the retopology mesh sits on it, Blender draws it in front): no depth test,
    # the faces turned away from the view are not tinted (the far side of the mesh does not show)
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    gpu.state.depth_mask_set(False)
    gpu.state.face_culling_set('BACK')
    shader.bind()
    batch.draw(shader)
    gpu.state.face_culling_set('NONE')
    gpu.state.blend_set('NONE')


@bpy.app.handlers.persistent
def _on_depsgraph(scene, depsgraph):
    # (bpy.context has no edit_object without a window: while a file loads, in timers)
    obj = depsgraph.view_layer.objects.active
    if obj is None or obj.mode != 'EDIT': return
    for u in depsgraph.updates:
        if u.is_updated_geometry and getattr(u.id, 'name', None) in (obj.name, obj.data.name):
            _dirty[0] = True
            return


@bpy.app.handlers.persistent
def _on_reset(*_):
    _dirty[0] = True
    _cache['key'] = None


def _toggled(self, context):
    _dirty[0] = True
    for win in context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D': area.tag_redraw()


def draw_toggle(layout, context):
    from .retopology_view import is_on
    layout = layout.row(align=True)
    layout.active = is_on(context.scene)                # (greyed: it shows only with Retopology View)
    layout.prop(context.scene, PROP, text='Diagnostics', icon='MESH_DATA', toggle=True)


HANDLERS = [(bpy.app.handlers.depsgraph_update_post, _on_depsgraph), (bpy.app.handlers.undo_post, _on_reset),
            (bpy.app.handlers.redo_post, _on_reset), (bpy.app.handlers.load_post, _on_reset)]


def register():
    global _handle
    bpy.types.Scene.retopoquick_diagnostics = bpy.props.BoolProperty(
        name='Topology Diagnostics', default=True, update=_toggled,
        description='In Edit Mode with Retopology View on, tint the n-gons red and the triangles yellow')
    for lst, fn in HANDLERS:
        if fn not in lst: lst.append(fn)
    if not bpy.app.background and _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')


def unregister():
    global _handle
    if _handle is not None:
        try: bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        except Exception: pass
        _handle = None
    for lst, fn in HANDLERS:
        while fn in lst: lst.remove(fn)
    if hasattr(bpy.types.Scene, PROP): del bpy.types.Scene.retopoquick_diagnostics
    _cache.update(key=None, batch=None, counts=(0, 0))
