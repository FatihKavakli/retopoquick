"""G: phase 3b, native Draw in real Blender: no session, each gesture a Blender operator / undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_draw.py -- --out tests/_out/gui_native_draw.json

Real events (window.event_simulate) go through Blender's own keymaps to the tool's keymap.
Writes JSON; exits.
"""

import json
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
from bpy_extras.view3d_utils import location_3d_to_region_2d  # noqa: E402
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
LOGFILE = ARGS[ARGS.index('--log') + 1] if '--log' in ARGS else None
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_draw.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def M(name): return sys.modules[name]
def N(): return M('retopoquick.ui.interface')
def NC(): return M('retopoquick.core.context')
class _NoSession:
    """(phase 3c) The modal session is removed: no session can be running."""
    instance = None


def RF(): return _NoSession          # (the modal session was removed in phase 3c: never running)


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=30, y_segments=30, size=4.0)
    me = bpy.data.meshes.new('nd_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nd_source', me))
    me = bpy.data.meshes.new('nd_target')
    tgt = bpy.data.objects.new('nd_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = 10.0
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='test scene')
    return tgt


def P(x, y):
    win, area, region = view3d()
    return location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, 0)))


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def ctrl_click(x, y):
    p = P(x, y)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.1
    ev('LEFT_CTRL', 'PRESS', p, ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1]), ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'PRESS', p, ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', p, ctrl=True); yield 0.1
    ev('LEFT_CTRL', 'RELEASE', p); yield 0.1
    yield 0.3


def counts(obj):
    obj = bpy.data.objects['nd_target']        # (Blender's undo replaces the object)
    bm = bmesh.from_edit_mesh(obj.data)
    return (len(bm.verts), len(bm.edges), len(bm.faces))


def driver():
    tgt = scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -3)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -3)); yield 0.3
    N().set_active_tool('retopoquick.draw')
    yield 1.0
    record('choosing Draw in the toolbar starts no session (no modal operator)', RF().instance is None and N().active_tool_idname() == 'retopoquick.draw',
           {'session': RF().instance is not None})
    # Ctrl click: a vertex on the surface
    c0 = counts(tgt)
    yield from ctrl_click(0.5, 0.5)
    c1 = counts(tgt)
    bm = bmesh.from_edit_mesh(bpy.data.objects['nd_target'].data)
    v = bm.verts[0].co.copy() if bm.verts else None
    record('Ctrl click with Draw puts a vertex on the surface, in the edit mesh, no session',
           c1[0] == c0[0] + 1 and v is not None and abs(v.x - 0.5) < 0.05 and abs(v.y - 0.5) < 0.05 and RF().instance is None,
           {'counts': [c0, c1], 'vertex': list(v) if v else None})
    yield from ctrl_click(1.5, 0.5)
    c2 = counts(tgt)
    record('a second Ctrl click adds a vertex and an edge to it', c2[0] == c1[0] + 1 and c2[1] == c1[1] + 1, {'counts': [c1, c2]})
    # Blender's own undo / redo
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    yield 0.5
    c3 = counts(tgt)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.redo()
    yield 0.5
    c4 = counts(tgt)
    record("Blender's undo takes the last gesture back, redo puts it back (each gesture one Blender undo step)",
           c3 == c1 and c4 == c2, {'after undo': c3, 'after redo': c4})
    # after undo / redo the tool keeps working (the context follows Blender's new edit mesh)
    yield from ctrl_click(1.5, 1.5)
    c5 = counts(tgt)
    record('after undo / redo Draw keeps working on the edit mesh', c5[0] == c4[0] + 1, {'counts': [c4, c5]})
    # Blender's own operators work with the tool active (no session lock): select all, delete
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.delete(type='VERT')
    yield 0.3
    yield from ctrl_click(-1.0, -1.0)
    c6 = counts(tgt)
    record("Blender's own operators work while Draw is active; Draw continues on their result", c6 == (1, 0, 0), {'counts': c6})
    # Ctrl + Z: Ctrl alone already starts Draw's insert preview, then undo frees the edit mesh under it
    errors = lambda: M('retopoquick.lib.debug').Debugger._exception_count
    yield from ctrl_click(-1.0, 1.0)
    n, p = errors(), P(1.0, -1.0)
    ev('LEFT_CTRL', 'PRESS', p, ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1]), ctrl=True); yield 0.2
    state = NC().RQToolContext.instance.rftool._fsm.state
    ev('Z', 'PRESS', p, ctrl=True); yield 0.1
    ev('Z', 'RELEASE', p, ctrl=True); yield 0.3
    ev('LEFT_CTRL', 'RELEASE', p); yield 0.3
    c7 = counts(tgt)
    record('Ctrl + Z during the insert preview undoes without an error', state == 'previs insert' and c7 == c6 and errors() == n,
           {'state': state, 'counts': [c6, c7], 'errors': errors() - n})
    yield from driver_more()


def grid_target(n=4, size=0.5, z=0.0):
    """Replace the target's edit mesh with an n x n quad grid (centered), all deselected."""
    obj = bpy.data.objects['nd_target']
    bm = bmesh.from_edit_mesh(obj.data)
    bm.clear()
    vs = [[bm.verts.new(((i - n / 2) * size, (j - n / 2) * size, z)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    for e in list(bm.verts) + list(bm.edges) + list(bm.faces): e.select = False
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='test grid')


class V:
    '''A vertex's state, read at once (a BMVert reference does not survive Blender's undo).'''
    def __init__(self, v): self.co, self.select = v.co.copy(), v.select


def vert_at(x, y):
    bm = bmesh.from_edit_mesh(bpy.data.objects['nd_target'].data)
    bm.verts.ensure_lookup_table()
    return V(min(bm.verts, key=lambda v: (v.co.x - x) ** 2 + (v.co.y - y) ** 2))


def click(x, y, **mods):
    p = P(x, y)
    ev('MOUSEMOVE', 'NOTHING', p, **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', p, **mods); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', p, **mods); yield 0.3


def drag(x0, y0, x1, y1, steps=6, cancel=False):
    p0, p1 = P(x0, y0), P(x1, y1)
    ev('MOUSEMOVE', 'NOTHING', p0); yield 0.1
    ev('LEFTMOUSE', 'PRESS', p0); yield 0.1
    for i in range(1, steps + 1):
        ev('MOUSEMOVE', 'NOTHING', (p0[0] + (p1[0] - p0[0]) * i / steps, p0[1] + (p1[1] - p0[1]) * i / steps)); yield 0.08
    if cancel:
        ev('ESC', 'PRESS', p1); yield 0.1
        ev('ESC', 'RELEASE', p1); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', p1); yield 0.3


def with_mod(key, flag, x, y, clicks):
    p = P(x, y)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.1
    ev(key, 'PRESS', p, **{flag: True}); yield 0.1
    for (cx, cy) in clicks:
        q = P(cx, cy)
        ev('MOUSEMOVE', 'NOTHING', q, **{flag: True}); yield 0.15
        ev('MOUSEMOVE', 'NOTHING', (q[0] + 1, q[1]), **{flag: True}); yield 0.15
        ev('LEFTMOUSE', 'PRESS', q, **{flag: True}); yield 0.1
        ev('LEFTMOUSE', 'RELEASE', q, **{flag: True}); yield 0.25
    ev(key, 'RELEASE', p); yield 0.3


def driver_more():
    win, area, region = view3d()
    grid_target()
    yield 0.3
    # click on a vertex selects it (the edit mesh's own selection)
    yield from click(0.0, 0.0)
    v = vert_at(0.0, 0.0)
    sel = [x for x in bmesh.from_edit_mesh(bpy.data.objects['nd_target'].data).verts if x.select]
    record('click on a vertex selects it (the edit mesh selection, what Blender shows and uses)', v.select and len(sel) == 1, {'selected': len(sel)})
    # drag the selected vertex: it moves along the surface; one undo step
    yield from drag(0.0, 0.0, 0.2, 0.15)
    v = vert_at(0.2, 0.15)
    record('dragging the selected vertex moves it on the surface', abs(v.co.x - 0.2) < 0.06 and abs(v.co.y - 0.15) < 0.06 and abs(v.co.z) < 1e-3, {'vertex': list(v.co)})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    yield 0.4
    v = vert_at(0.0, 0.0)
    record("Blender's undo puts the dragged vertex back", v.co.length < 1e-4, {'vertex': list(v.co)})
    # Esc during the drag cancels it
    yield from click(0.0, 0.0)
    yield from drag(0.0, 0.0, 0.2, 0.2, cancel=True)
    v = vert_at(0.0, 0.0)
    record('Esc during the drag cancels the move', v.co.length < 1e-4, {'vertex': list(v.co)})
    # drag the selected vertex onto its neighbour: released there, the two merge (automerge)
    m0 = counts(None)
    yield from click(0.0, 0.0)
    yield from drag(0.0, 0.0, 0.5, 0.0)
    m1 = counts(None)
    record('dragging a vertex onto another vertex merges them on release', m1[0] == m0[0] - 1, {'counts': [m0, m1]})
    if m1 != m0:
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.ed.undo()
        yield 0.4
    # G: Draw's own move: snaps onto the neighbour and merges on the confirming click; Esc cancels
    for cancel in (False, True):
        yield from click(0.0, 0.0)
        m0 = counts(None)
        p0, p1 = P(0.0, 0.0), P(0.5, 0.0)
        ev('MOUSEMOVE', 'NOTHING', p0); yield 0.1
        ev('G', 'PRESS', p0); yield 0.1
        ev('G', 'RELEASE', p0); yield 0.1
        for i in range(1, 7):
            ev('MOUSEMOVE', 'NOTHING', (p0[0] + (p1[0] - p0[0]) * i / 6, p0[1])); yield 0.08
        key = 'ESC' if cancel else 'LEFTMOUSE'
        ev(key, 'PRESS', p1); yield 0.1
        ev(key, 'RELEASE', p1); yield 0.3
        m1 = counts(None)
        v = vert_at(0.0, 0.0)
        if cancel:
            record('G then Esc: the vertex stays where it was, nothing merges', m1 == m0 and v.co.length < 1e-4,
                   {'counts': [m0, m1], 'vertex': list(v.co)})
        else:
            record('G onto another vertex and click: they merge (Draw automerge, like a drag)', m1[0] == m0[0] - 1,
                   {'counts': [m0, m1]})
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.ed.undo()
            yield 0.4
            v = vert_at(0.0, 0.0)
            record("Blender's undo takes the G merge back", counts(None) == m0 and v.co.length < 1e-4, {'counts': counts(None)})
    # G with nothing selected is Blender's (Draw does not take it)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.mesh.select_all(action='DESELECT')
    yield 0.2
    ev('G', 'PRESS', P(0.0, 0.0)); yield 0.1
    ev('G', 'RELEASE', P(0.0, 0.0)); yield 0.2
    ev('ESC', 'PRESS', P(0.0, 0.0)); yield 0.1
    ev('ESC', 'RELEASE', P(0.0, 0.0)); yield 0.2
    record('G with nothing selected: no Draw move (the mesh is unchanged)', counts(None) == m0, {'counts': counts(None)})
    # Shift click: no loop cut any more (it only adds to the selection)
    c0 = counts(None)
    yield from with_mod('LEFT_SHIFT', 'shift', 0.1, 0.4, [(0.1, 0.4)])
    record('Shift click on the quad grid does not change the mesh', counts(None) == c0, {'counts': [c0, counts(None)]})
    # Ctrl R with the mouse inside a quad (away from its edges): the preview; then a click on a quad strip: an edge loop
    bm = bmesh.from_edit_mesh(bpy.data.objects['nd_target'].data)
    fc = min((f.calc_center_median() for f in bm.faces if len(f.verts) == 4), key=lambda c: (c - Vector((0.1, 0.4, 0))).length)
    p = P(fc.x, fc.y)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.1
    ev('LEFT_CTRL', 'PRESS', p, ctrl=True); yield 0.1
    ev('R', 'PRESS', p, ctrl=True); yield 0.1
    ev('R', 'RELEASE', p, ctrl=True); yield 0.1
    ev('LEFT_CTRL', 'RELEASE', p); yield 0.1
    rq = NC().RQToolContext.instance
    drawn = []
    if rq:
        fns = rq.rftool._draw._fns['post2d']
        fns[:] = [(lambda f: (lambda o: (drawn.append(f.__name__), f(o))[1]))(f) for f in fns]
    G = M('retopoquick.lib.globals').Globals
    _ls, strips = G.drawing.draw2D_linestrip, []
    G.drawing.draw2D_linestrip = lambda pts, *a, **k: (strips.append([tuple(round(v) for v in q) for q in pts][:4] + [a, k]), _ls(pts, *a, **k))[1]
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1])); yield 0.15
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.15
    for _ in range(3):
        with bpy.context.temp_override(window=win, area=area, region=region): region.tag_redraw()
        yield 0.1
    lc_state = (rq.rftool._fsm.state, bool(getattr(rq.rftool, 'lc_edges_', None))) if rq else None
    G.drawing.draw2D_linestrip = _ls
    record('Ctrl R in Draw inside a quad: loop cut state with a preview drawn', lc_state == ('loop cut', True) and bool(strips),
           {'state': lc_state, 'drawn': sorted(set(drawn)), 'strips': len(strips), 'modal': [o.bl_idname for o in win.modal_operators]})
    yield from click(0.1, 0.4)
    c1 = counts(None)
    blender_lc = [o.bl_idname for o in win.modal_operators if o.bl_idname == 'MESH_OT_loopcut_slide']
    record('Ctrl R then click on the quad grid inserts an edge loop (Draw loop cut, not Blender loopcut)', c1[2] > c0[2] and c1[0] > c0[0] and not blender_lc,
           {'counts': [c0, c1], 'blender loopcut': blender_lc})
    # K: Cut; two clicks across a face split it; Esc is Draw again
    c2 = counts(None)
    n0k = NC().trace_count()
    p = P(-0.25, -0.75)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.1
    ev('K', 'PRESS', p); yield 0.1
    ev('K', 'RELEASE', p); yield 0.2
    kmods = [o.bl_idname for o in win.modal_operators]
    rqk = NC().RQToolContext.instance
    kstate = (rqk.rftool.name, rqk.rftool._fsm.state) if rqk else None
    for (cx, cy) in [(-0.25, -1.0), (-0.25, -0.5)]:
        q = P(cx, cy)
        ev('MOUSEMOVE', 'NOTHING', q); yield 0.15
        ev('MOUSEMOVE', 'NOTHING', (q[0] + 1, q[1])); yield 0.15
        ev('LEFTMOUSE', 'PRESS', q); yield 0.1
        ev('LEFTMOUSE', 'RELEASE', q); yield 0.25
    ev('ESC', 'PRESS', p); yield 0.1
    ev('ESC', 'RELEASE', p); yield 0.3
    c3 = counts(None)
    rq = NC().RQToolContext.instance
    record('K with Draw: Cut; clicks cut across a face; Esc is Draw again', c3[1] > c2[1] and rq is not None and rq.rftool.name == 'PolyPen',
           {'counts': [c2, c3], 'tool': rq.rftool.name if rq else None, 'modal': kmods, 'state': kstate, 'trace': [list(map(str, x)) for x in NC().trace_since(n0k)]})
    # Alt click on an inner edge: Blender's edge loop select (more than the one edge)
    bm = bmesh.from_edit_mesh(bpy.data.objects['nd_target'].data)
    inner = [e for e in bm.edges if len(e.link_faces) == 2 and all(len(f.verts) == 4 for f in e.link_faces)]
    if inner:
        e = min(inner, key=lambda e: ((e.verts[0].co + e.verts[1].co) / 2 - Vector((0.1, 0.4, 0))).length)
        mid = (e.verts[0].co + e.verts[1].co) / 2
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.mesh.select_all(action='DESELECT')
        yield 0.2
        yield from with_mod('LEFT_ALT', 'alt', mid.x, mid.y, [(mid.x, mid.y)])
        bm = bmesh.from_edit_mesh(bpy.data.objects['nd_target'].data)
        n_sel = sum(1 for e in bm.edges if e.select)
        record("Alt click on an edge: Blender's edge loop select", n_sel > 1 and counts(None) == c3, {'selected edges': n_sel})
    else:
        record("Alt click on an edge: Blender's edge loop select", False, {'reason': 'no inner quad edge'})
    # Ctrl R loop cut in every tool but Contour (the same as Draw's); Blender's undo takes it back
    for tid in ('build', 'trace', 'patch', 'sculpt', 'relax'):
        N().set_active_tool('retopoquick.' + tid)
        yield 0.6
        c0 = counts(None)
        p = P(0.1, 0.4)
        ev('MOUSEMOVE', 'NOTHING', p); yield 0.1
        ev('LEFT_CTRL', 'PRESS', p, ctrl=True); yield 0.1
        ev('R', 'PRESS', p, ctrl=True); yield 0.1
        ev('R', 'RELEASE', p, ctrl=True); yield 0.1
        ev('LEFT_CTRL', 'RELEASE', p); yield 0.1
        ev('MOUSEMOVE', 'NOTHING', (p[0] + 1, p[1])); yield 0.15
        ev('MOUSEMOVE', 'NOTHING', p); yield 0.15
        yield from click(0.1, 0.4)
        c1 = counts(None)
        blender_lc = [o.bl_idname for o in win.modal_operators if o.bl_idname == 'MESH_OT_loopcut_slide']
        rq = NC().RQToolContext.instance
        state = (rq.rftool.name, rq.rftool._fsm.state) if rq else None
        record(f'Ctrl R then click in {tid}: an edge loop (RetopoQuick loop cut)', c1[2] > c0[2] and c1[0] > c0[0] and not blender_lc and state and state[1] == 'main',
               {'counts': [c0, c1], 'blender loopcut': blender_lc, 'state': state})
        if c1 != c0:
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.ed.undo()
            yield 0.4
    N().set_active_tool('retopoquick.draw')
    yield 0.6
    errs = [l for l in open(LOGFILE, encoding='utf-8', errors='replace')] if LOGFILE else []
    yield from driver_smartfill()
    record('the tool previews draw without errors (draw handler)', not any('RetopoQuick native draw' in l for l in errs), {})


def hole_target():
    """A 6 x 6 quad grid with a 2 x 2 hole in the middle (an empty closed region for Smart Fill)."""
    obj = bpy.data.objects['nd_target']
    bm = bmesh.from_edit_mesh(obj.data)
    bm.clear()
    n, sz = 6, 0.5
    vs = [[bm.verts.new((-1.5 + i * sz, -1.5 + j * sz, 0.0)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if not (2 <= i < 4 and 2 <= j < 4): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    bm.verts.remove(vs[3][3])                        # (the hole's middle vertex has no faces: not part of the mesh)
    for e in list(bm.verts) + list(bm.edges) + list(bm.faces): e.select = False
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='test hole')


def driver_smartfill():
    hole_target()
    yield 0.3
    p = P(0.1, 0.15)
    for k in range(3):
        ev('MOUSEMOVE', 'NOTHING', (p[0] + k, p[1])); yield 0.15
    rq = NC().RQToolContext.instance
    hover = getattr(rq, '_rg_hover', None) if rq else None
    status = getattr(rq, '_statusbar_raw', None) if rq else None
    record('Smart Fill with native Draw: hovering the empty region shows its ghost fill and the hint in the status bar',
           hover is not None and status and 'Smart Fill' in status, {'status': status})
    c0 = counts(None)
    n0 = NC().trace_count()
    ev('LEFTMOUSE', 'PRESS', p); yield 0.03
    ev('LEFTMOUSE', 'RELEASE', p); yield 0.03
    ev('LEFTMOUSE', 'PRESS', p); yield 0.03
    ev('LEFTMOUSE', 'RELEASE', p); yield 0.4
    c1 = counts(None)
    results['meta']['dbl'] = [list(map(str, x)) for x in NC().trace_since(n0)]
    record('double-click over the ghost creates the fill (one Blender undo step)', c1[2] > c0[2], {'counts': [c0, c1]})
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    yield 0.4
    c2 = counts(None)
    record("Blender's undo takes the fill back", c2 == c0, {'counts': c2})


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options
            o['welcome'] = False
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    try: results['trace'] = [list(map(str, x)) for x in NC().TRACE[-120:]]
    except Exception: pass
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('ND_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
