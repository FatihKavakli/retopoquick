"""G: the tools' live feedback in real Blender: previews redrawn while the mouse moves, continuous brushes.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_native_preview.py -- --out tests/_out/gui_native_preview.json

The session redrew the 3D View after every event; the native tools must too, or their previews
(Draw's Ctrl insert preview, the stroke while Build / Trace / Contour drag, the brush circle of
Sculpt / Relax, Patch's hover preview) only show when the mesh happens to change. Real events
(window.event_simulate); the tools' draw callbacks are counted. Writes JSON; exits.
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
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_location_3d  # noqa: E402
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_native_preview.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}
STEPS = 10


def M(name): return sys.modules[name]
def N(): return M('retopoquick.ui.interface')
def NC(): return M('retopoquick.core.context')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def P(x, y):
    win, area, region = view3d()
    return location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, 0)))


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


DRAWS = {'post2d': 0, 'post3d': 0}
T0 = [0]


WRITES = [0]


def instrument():
    T = M('retopoquick.geometry.mesh').RQTarget
    orig_clean = T._clean_mesh

    def clean(self, *a, **kw):
        WRITES[0] += 1
        return orig_clean(self, *a, **kw)
    T._clean_mesh = clean
    C = NC().RQToolContext
    orig = C.draw

    def draw(self, phase):
        DRAWS[phase] = DRAWS.get(phase, 0) + 1
        return orig(self, phase)
    C.draw = draw


def reset_draws():
    for k in DRAWS: DRAWS[k] = 0


def scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=40, y_segments=40, size=4.0)
    me = bpy.data.meshes.new('pv_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('pv_source', me))
    # the retopology mesh: a small patch of quads (Sculpt / Relax have vertices to move), raised a bit
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=6, y_segments=6, size=1.0)
    for i, v in enumerate(bm.verts):
        v.co.z = 0.01
        # uneven spacing (fixed): Relax has something to even out for the whole test
        v.co.x += 0.04 * ((i * 7919) % 13 - 6) / 6
        v.co.y += 0.04 * ((i * 104729) % 11 - 5) / 5
    me = bpy.data.meshes.new('pv_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('pv_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = 8.0
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.ed.undo_push(message='preview scene')
    return tgt


def target_coords():
    bm = bmesh.from_edit_mesh(bpy.data.objects['pv_target'].data)
    return [tuple(v.co) for v in bm.verts]


def displayed_coords():
    '''The mesh Blender shows (the evaluated edit mesh), not the BMesh the tool edits.'''
    obj = bpy.data.objects['pv_target']
    dg = bpy.context.evaluated_depsgraph_get()
    eobj = obj.evaluated_get(dg)
    me = eobj.to_mesh()
    try:
        return [tuple(v.co) for v in me.vertices]
    finally:
        eobj.to_mesh_clear()


def moved(a, b):
    return max((abs(x - y) for p, q in zip(a, b) for x, y in zip(p, q)), default=0.0)


def path(x0, y0, x1, y1):
    return [P(x0 + (x1 - x0) * i / STEPS, y0 + (y1 - y0) * i / STEPS) for i in range(STEPS + 1)]


def use(idname):
    N().set_active_tool(idname)
    yield 0.4
    p = P(2.5, 2.5)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.2


def draw_phase():
    yield from use('retopoquick.draw')
    # a selected vertex to connect to (the dashed preview goes from it to the mouse)
    win, area, region = view3d()
    obj = bpy.data.objects['pv_target']
    bm = bmesh.from_edit_mesh(obj.data)
    for v in bm.verts: v.select = False
    corner = min(bm.verts, key=lambda v: (v.co.x - 0.5) ** 2 + (v.co.y - 0.5) ** 2)
    corner.select = True; bm.select_flush(True); bmesh.update_edit_mesh(obj.data)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='select a vertex')
    pts = path(1.2, 1.2, 2.4, 1.8)
    ev('MOUSEMOVE', 'NOTHING', pts[0]); yield 0.1
    ev('LEFT_CTRL', 'PRESS', pts[0], ctrl=True); yield 0.15
    reset_draws()
    follow, states = [], []
    for p in pts[1:]:
        ev('MOUSEMOVE', 'NOTHING', p, ctrl=True); yield 0.05
        rq = NC().RQToolContext.instance
        tool = rq.rftool if rq else None
        states.append(tool._fsm.state if tool else None)
        coords = getattr(tool, 'draw_coords', None) or []
        # the preview's new point: where the mouse is on the surface (z = 0 plane of the source)
        hit = region_2d_to_location_3d(region, area.spaces.active.region_3d, Vector(p), Vector((0, 0, 0)))
        last = coords[-1][-1] if coords and coords[-1] else None
        follow.append(None if last is None else round((Vector(last).xy - hit.xy).length, 4))
    draws = DRAWS['post2d']
    record('Draw, Ctrl held: the insert preview is drawn while the mouse moves (a redraw per move)',
           draws >= STEPS * 0.8 and all(s == 'previs insert' for s in states), {'draws': draws, 'moves': STEPS, 'states': sorted(set(map(str, states)))})
    record('Draw, Ctrl held: the preview point is where the mouse is on the surface, at every move',
           follow and all(d is not None and d < 0.02 for d in follow), {'distance to the mouse': follow})
    c0 = target_coords()
    ev('LEFTMOUSE', 'PRESS', pts[-1], ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', pts[-1], ctrl=True); yield 0.2
    ev('LEFT_CTRL', 'RELEASE', pts[-1]); yield 0.3
    c1 = target_coords()
    new = [c for c in c1 if c not in c0]
    hit = region_2d_to_location_3d(region, area.spaces.active.region_3d, Vector(pts[-1]), Vector((0, 0, 0)))
    record('Draw: the click puts the vertex where the preview was', len(new) == 1 and (Vector(new[0]).xy - hit.xy).length < 0.02,
           {'new': new, 'mouse on surface': list(hit.xy)})
    rq = NC().RQToolContext.instance
    record('Draw: after Ctrl is released the insert preview is gone', rq is not None and rq.rftool._fsm.state == 'main', {'state': rq.rftool._fsm.state if rq else None})


def stroke_phase(idname, label):
    yield from use(idname)
    pts = path(-2.6, -1.0, -1.2, -2.2)
    ev('MOUSEMOVE', 'NOTHING', pts[0]); yield 0.1
    ev('LEFT_CTRL', 'PRESS', pts[0], ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (pts[0][0] + 1, pts[0][1]), ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'PRESS', pts[0], ctrl=True); yield 0.1
    reset_draws()
    for p in pts[1:]:
        ev('MOUSEMOVE', 'NOTHING', p, ctrl=True); yield 0.05
    draws = DRAWS['post2d']
    ev('LEFTMOUSE', 'RELEASE', pts[-1], ctrl=True); yield 0.2
    ev('LEFT_CTRL', 'RELEASE', pts[-1]); yield 0.3
    record(f'{label}: the stroke is drawn while it is dragged (a redraw per move)', draws >= STEPS * 0.8, {'draws': draws, 'moves': STEPS})
    # Blender's undo: the stroke's result (if any) goes, the next phases start from the same mesh
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    yield 0.3


def cancel_phase():
    """Escape during a Build drag: nothing is made, the tool is back to hover, the stroke is gone."""
    yield from use('retopoquick.build')
    c0 = target_coords()
    T0[0] = NC().trace_count()
    pts = path(-2.6, -1.0, -1.2, -2.2)
    ev('MOUSEMOVE', 'NOTHING', pts[0]); yield 0.1
    ev('LEFT_CTRL', 'PRESS', pts[0], ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (pts[0][0] + 1, pts[0][1]), ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'PRESS', pts[0], ctrl=True); yield 0.1
    for p in pts[1:6]:
        ev('MOUSEMOVE', 'NOTHING', p, ctrl=True); yield 0.05
    # (Escape without Ctrl: 'cancel' is plain Esc / right click, as in RetopoFlow; Esc with Ctrl held
    #  is Ctrl+Esc and does not cancel there either)
    ev('ESC', 'PRESS', pts[5]); yield 0.1
    ev('ESC', 'RELEASE', pts[5]); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', pts[5], ctrl=True); yield 0.1
    ev('LEFT_CTRL', 'RELEASE', pts[5]); yield 0.3
    rq = NC().RQToolContext.instance
    w = rq.rftool.rfwidget if rq else None
    record('Build: Escape (no modifier) during the drag makes nothing; the tool and its stroke widget are back to hover',
           target_coords() == c0 and rq is not None and rq.tool_idle() and (w is None or w._fsm.state == 'main'),
           {'tool': rq.rftool._fsm.state if rq else None, 'widget': w._fsm.state if w else None,
            'verts before / after': [len(c0), len(target_coords())], 'moved': moved(c0, target_coords()) if len(c0) == len(target_coords()) else None,
            'trace': [t for t in NC().trace_since(T0[0])][-25:]})


def switch_phase():
    """Another tool while Draw shows its preview: the context goes and the view is redrawn (no stale preview)."""
    yield from use('retopoquick.draw')
    p = P(1.5, 1.5)
    ev('MOUSEMOVE', 'NOTHING', p); yield 0.1
    ev('LEFT_CTRL', 'PRESS', p, ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (p[0] + 2, p[1]), ctrl=True); yield 0.1
    seen = {'n': 0}
    h = bpy.types.SpaceView3D.draw_handler_add(lambda: seen.__setitem__('n', seen['n'] + 1), (), 'WINDOW', 'POST_PIXEL')
    yield 0.1
    seen['n'] = 0
    N().set_active_tool('builtin.select_box')
    yield 0.6
    bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
    ev('LEFT_CTRL', 'RELEASE', p); yield 0.1
    reset_draws()
    record('switching to another tool during a preview: the context is freed and the view redrawn without it',
           NC().RQToolContext.instance is None and seen['n'] >= 1, {'redraws after the switch': seen['n']})


def hover_phase(idname, label):
    yield from use(idname)
    reset_draws()
    WRITES[0] = 0
    for p in path(-0.3, -0.3, 0.3, 0.3)[1:]:
        ev('MOUSEMOVE', 'NOTHING', p); yield 0.05
    draws = DRAWS['post2d'] + DRAWS['post3d']
    record(f'{label}: hovering redraws the tool (its hover feedback follows the mouse)', DRAWS['post2d'] >= STEPS * 0.8, {'draws': dict(DRAWS), 'moves': STEPS})
    record(f'{label}: hovering does not write the edit mesh (no geometry update per mouse move)', WRITES[0] == 0, {'writes': WRITES[0]})


def brush_phase(idname, label):
    yield from hover_phase(idname, label)
    c0 = target_coords()
    pts = path(-0.3, 0.0, 0.3, 0.1)
    ev('MOUSEMOVE', 'NOTHING', pts[0]); yield 0.1
    ev('LEFTMOUSE', 'PRESS', pts[0]); yield 0.1
    reset_draws()
    changes, shown = [], []
    for p in pts[1:]:
        before, before_shown = target_coords(), displayed_coords()
        ev('MOUSEMOVE', 'NOTHING', p); yield 0.05
        changes.append(moved(before, target_coords()) > 1e-7)
        shown.append(moved(before_shown, displayed_coords()) > 1e-7)
    draws = DRAWS['post2d']
    record(f'{label}: what Blender shows changes during the drag, not only at the release', sum(shown) >= max(1, sum(changes) * 0.8),
           {'moves that changed the shown mesh': sum(shown), 'moves that changed the BMesh': sum(changes)})
    # held still: a continuous brush keeps working on its timer
    still0 = target_coords(); yield 0.6
    still1 = target_coords()
    ev('LEFTMOUSE', 'RELEASE', pts[-1]); yield 0.2
    after0 = target_coords(); yield 0.5
    after1 = target_coords()
    record(f'{label}: dragging changes the mesh at the moves and redraws the brush', sum(changes) >= STEPS * 0.6 and draws >= STEPS * 0.8,
           {'moves that changed it': sum(changes), 'moves': STEPS, 'draws': draws})
    if idname == 'retopoquick.relax':
        record('Relax: held still, it keeps relaxing (continuous, on its timer)', moved(still0, still1) > 1e-6, {'moved while held': moved(still0, still1)})
    record(f'{label}: releasing stops it at once', moved(after0, after1) < 1e-9, {'moved after release': moved(after0, after1)})
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    yield 0.3


def curve_phase():
    '''Build's curve handles: Blender's own G moves the strip and the blue curve follows; dragging a
    curve point updates the mesh Blender shows while dragging.'''
    yield from use('retopoquick.build')
    win, area, region = view3d()
    obj = bpy.data.objects['pv_target']
    bm = bmesh.from_edit_mesh(obj.data)
    for f in bm.faces: f.select = False
    for e in bm.edges: e.select = False
    for v in bm.verts: v.select = False
    # one row of quads (the grid's rows are 1/3 apart; the vertices are jittered by up to 0.04)
    yc = min((f.calc_center_median().y for f in bm.faces), key=lambda y: abs(y - 0.17))
    row = sorted((f for f in bm.faces if abs(f.calc_center_median().y - yc) < 0.1), key=lambda f: f.calc_center_median().x)
    for f in row: f.select = True
    bm.select_flush(True); bmesh.update_edit_mesh(obj.data)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='select a strip')
    ev('MOUSEMOVE', 'NOTHING', P(2.5, -2.5)); yield 0.2
    rq = NC().RQToolContext.instance
    sets = rq.ch_sets() if rq else []
    c0 = [tuple(c.pos) for hs in sets for c in hs.ctrl]
    # Blender's own G (not the tool): the curve must follow the strip
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.transform.translate(value=(0.0, 0.5, 0.0))
    yield 0.2
    area.tag_redraw(); yield 0.1
    sets = rq.ch_sets() if rq else []
    c1 = [tuple(c.pos) for hs in sets for c in hs.ctrl]
    # (the set is built again from the moved strip: its points may come in another order; their
    #  middle moves with the strip)
    mid = lambda cs: sum(c[1] for c in cs) / len(cs) if cs else None
    dy = round(mid(c1) - mid(c0), 4) if c0 and c1 else None
    record("Build curve handles: after Blender's G the blue curve is where the strip is (it follows the mesh)",
           len(row) >= 3 and dy is not None and abs(dy - 0.5) < 0.02, {'faces': len(row), 'curve moved by (y)': dy, 'mesh moved by (y)': 0.5,
            'c0': [[round(x, 3) for x in c] for c in c0], 'c1': [[round(x, 3) for x in c] for c in c1],
            'row y after': [round(f.calc_center_median().y, 3) for f in row if f.is_valid], 'same context': NC().RQToolContext.instance is rq})
    # drag a middle control point: the shown mesh changes while dragging
    if sets:
        hs = sets[0]
        k = len(hs.ctrl) // 2
        q = rq.Point_to_Point2D(hs.ctrl[k].pos)
        ev('MOUSEMOVE', 'NOTHING', (q[0], q[1])); yield 0.15
        ev('LEFTMOUSE', 'PRESS', (q[0], q[1])); yield 0.1
        shown = []
        for i in range(1, 6):
            b = displayed_coords()
            ev('MOUSEMOVE', 'NOTHING', (q[0] + 4 * i, q[1] + 6 * i)); yield 0.06
            shown.append(moved(b, displayed_coords()) > 1e-7)
        ev('LEFTMOUSE', 'RELEASE', (q[0] + 20, q[1] + 30)); yield 0.3
        record('Build curve handles: dragging a curve point moves the mesh Blender shows at the moves (live)', sum(shown) >= 3,
               {'moves that changed the shown mesh': sum(shown), 'moves': 5})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo(); bpy.ops.ed.undo(); bpy.ops.ed.undo()
    yield 0.4


def paint_phase():
    '''Build: Shift drag over quads selects the strip it crosses (the session's selection painting).'''
    yield from use('retopoquick.build')
    win, area, region = view3d()
    obj = bpy.data.objects['pv_target']
    bm = bmesh.from_edit_mesh(obj.data)
    for f in bm.faces: f.select = False
    for e in bm.edges: e.select = False
    for v in bm.verts: v.select = False
    bmesh.update_edit_mesh(obj.data)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='nothing selected')
    # face centers of one row, from left to right
    yc = min((f.calc_center_median().y for f in bm.faces), key=lambda y: abs(y - 0.17))
    row = sorted((f for f in bm.faces if abs(f.calc_center_median().y - yc) < 0.1), key=lambda f: f.calc_center_median().x)
    cs = [f.calc_center_median() for f in row]
    a, b = P(cs[0].x, cs[0].y), P(cs[3].x, cs[3].y)
    ev('MOUSEMOVE', 'NOTHING', a); yield 0.1
    ev('LEFT_SHIFT', 'PRESS', a, shift=True); yield 0.1
    ev('LEFTMOUSE', 'PRESS', a, shift=True); yield 0.1
    for i in range(1, 11):
        ev('MOUSEMOVE', 'NOTHING', (a[0] + (b[0] - a[0]) * i / 10, a[1] + (b[1] - a[1]) * i / 10), shift=True); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', b, shift=True); yield 0.1
    ev('LEFT_SHIFT', 'RELEASE', b); yield 0.3
    bm = bmesh.from_edit_mesh(bpy.data.objects['pv_target'].data)
    sel = [f for f in bm.faces if f.select]
    centers = sorted(round(f.calc_center_median().x, 2) for f in sel)
    record('Build: Shift drag over quads selects the strip it crossed (selection painting)',
           len(sel) == 4 and all(abs(f.calc_center_median().y - yc) < 0.1 for f in sel), {'selected faces': len(sel), 'x': centers})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    yield 0.3


def wheel_phase():
    '''Build: Shift + wheel after a strip changes its segment count (increase / decrease count).'''
    yield from use('retopoquick.build')
    pts = path(-2.6, -1.0, -1.2, -2.2)
    ev('MOUSEMOVE', 'NOTHING', pts[0]); yield 0.1
    ev('LEFT_CTRL', 'PRESS', pts[0], ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (pts[0][0] + 1, pts[0][1]), ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'PRESS', pts[0], ctrl=True); yield 0.1
    for p in pts[1:]:
        ev('MOUSEMOVE', 'NOTHING', p, ctrl=True); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', pts[-1], ctrl=True); yield 0.2
    ev('LEFT_CTRL', 'RELEASE', pts[-1]); yield 0.3
    n0 = len(target_coords())
    t0 = NC().trace_count()
    ev('LEFT_SHIFT', 'PRESS', pts[-1], shift=True); yield 0.1
    ev('WHEELUPMOUSE', 'PRESS', pts[-1], shift=True); yield 0.3
    n1 = len(target_coords())
    ev('WHEELDOWNMOUSE', 'PRESS', pts[-1], shift=True); yield 0.3
    n2 = len(target_coords())
    ev('LEFT_SHIFT', 'RELEASE', pts[-1]); yield 0.2
    record('Build: Shift + wheel up / down changes the segment count of the strip just made',
           n1 > n0 and n2 < n1, {'verts': [n0, n1, n2], 'trace': [t for t in NC().trace_since(t0)][-12:]})
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo(); bpy.ops.ed.undo(); bpy.ops.ed.undo()
    yield 0.3
    # a closed ring of 8 quads (what a closed Build stroke makes), selected: Shift + wheel too
    import math
    obj = bpy.data.objects['pv_target']
    bm = bmesh.from_edit_mesh(obj.data)
    for f in bm.faces: f.select = False
    for e in bm.edges: e.select = False
    for v in bm.verts: v.select = False
    cx, cy, n = 1.9, -1.9, 8          # (away from the tool shelf at the left edge)
    inner = [bm.verts.new((cx + 0.6 * math.cos(2 * math.pi * i / n), cy + 0.6 * math.sin(2 * math.pi * i / n), 0.01)) for i in range(n)]
    outer = [bm.verts.new((cx + 0.9 * math.cos(2 * math.pi * i / n), cy + 0.9 * math.sin(2 * math.pi * i / n), 0.01)) for i in range(n)]
    ring = [bm.faces.new((inner[i], outer[i], outer[(i + 1) % n], inner[(i + 1) % n])) for i in range(n)]
    for f in ring: f.select = True
    bm.select_flush(True); bmesh.update_edit_mesh(obj.data)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='a selected ring')
    q = P(cx, cy + 0.75)
    ev('MOUSEMOVE', 'NOTHING', q); yield 0.2
    ring_faces = lambda: sum(1 for f in bmesh.from_edit_mesh(bpy.data.objects['pv_target'].data).faces if f.select)
    r0 = ring_faces()
    tr0 = NC().trace_count()
    ev('LEFT_SHIFT', 'PRESS', q, shift=True); yield 0.1
    ev('WHEELUPMOUSE', 'PRESS', q, shift=True); yield 0.3
    r1 = ring_faces()
    ev('WHEELDOWNMOUSE', 'PRESS', q, shift=True); yield 0.3
    r2 = ring_faces()
    ev('LEFT_SHIFT', 'RELEASE', q); yield 0.2
    rq = NC().RQToolContext.instance
    record('Build: Shift + wheel changes the segment count of a closed ring too', (r0, r1, r2) == (8, 9, 8), {'ring quads': [r0, r1, r2],
           'overlay': getattr(rq, '_overlay', None), 'strips': len(getattr(rq.rftool, 'strips', []) or []) if rq else None,
           'rings': len(rq.rftool._ps_selected_rings()) if rq else None, 'trace': NC().trace_since(tr0)[-10:],
           'tool': N().active_tool_idname(), 'operating': getattr(rq, '_operating', None), 'mode': bpy.context.mode, 'trace n': [tr0, NC().trace_count()]})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo(); bpy.ops.ed.undo(); bpy.ops.ed.undo()
    yield 0.3


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation)
    ev('MOUSEMOVE', 'NOTHING', P(-3.5, 3.5)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3.5, 3.5)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3.5, 3.5)); yield 0.3
    instrument()
    # control: does this window redraw its 3D View at all when the view is tagged?
    seen = {'n': 0}
    h = bpy.types.SpaceView3D.draw_handler_add(lambda: seen.__setitem__('n', seen['n'] + 1), (), 'WINDOW', 'POST_PIXEL')
    win, area, region = view3d()
    for i in range(5):
        area.tag_redraw(); yield 0.05
    tagged = seen['n']; seen['n'] = 0
    for i in range(5):
        ev('MOUSEMOVE', 'NOTHING', P(-3.0 + 0.1 * i, 3.0)); yield 0.05
    untagged = seen['n']
    bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
    record('(control) the window draws its 3D View when it is tagged; mouse moves alone do not redraw it', tagged >= 4,
           {'draws when tagged (5)': tagged, 'draws on plain mouse moves (5)': untagged})
    yield from draw_phase()
    yield from stroke_phase('retopoquick.build', 'Build')
    yield from stroke_phase('retopoquick.trace', 'Trace')
    yield from stroke_phase('retopoquick.contour', 'Contour')
    yield from hover_phase('retopoquick.draw', 'Draw (no modifier)')
    yield from hover_phase('retopoquick.build', 'Build')
    yield from cancel_phase()
    yield from switch_phase()
    yield from hover_phase('retopoquick.patch', 'Patch')
    yield from wheel_phase()
    yield from paint_phase()
    yield from curve_phase()
    yield from brush_phase('retopoquick.sculpt', 'Sculpt')
    yield from brush_phase('retopoquick.relax', 'Relax')


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options      # (options persist between runs: the ones this test needs)
            o['polystrips size method'] = 'BRUSH'               # (the brush stroke; Snapped is the pen: gui_build_pen.py)
            o['polystrips radius'] = 40
            o['contours mode'] = 'CUT'
            GEN = driver()
        return next(GEN)
    except StopIteration:
        finish(); return None
    except Exception:
        results['errors'].append(traceback.format_exc()); print(traceback.format_exc())
        finish(); return None


def finish():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=1), encoding='utf-8')
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=1.0)
