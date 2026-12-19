"""G: Strokes neighbour connection scenarios of HOTFIX 13A (Issue 5) in a live RetopoFlow session.

    blender --factory-startup --python tests/gui/gui_strokes_hotfix.py -- --out tests/_out/strokes_hotfix.json

Real Strokes tool (stroke handler with selection, preview while drawing) over a flat source:
- a U-shaped opening (patch below, a column at each end of the selected edges, a row above for
  the hole case); the selected edges are the patch's top boundary between the columns,
- preview: the connections are shown while drawing, before any geometry exists,
- Equals extrusion: the sides reuse the columns' vertices, no vertex on top of another,
- hole fill: all four sides reused,
- the same with the view rotated 90 degrees (selected edges vertical on screen), with the
  object rotated and scaled, and with the option off (no connection made).
Writes JSON; exits Blender.
"""

import json
import math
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'strokes_hotfix.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}
S = 0.5


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def make_scene(*, hole=False, rotz=0.0, scale=(1, 1, 1), view_rot=0.0, strips=False):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=60, y_segments=60, size=1.0)
    bmesh.ops.scale(bm, vec=(5.0, 5.0, 1.0), verts=bm.verts)
    me = bpy.data.meshes.new('sk_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('sk_source', me)
    bpy.context.scene.collection.objects.link(src)
    bm = bmesh.new()
    verts = {}
    def V(u, v):
        k = (round(u, 6), round(v, 6))
        if k not in verts: verts[k] = bm.verts.new((u, v, 0.0))
        return verts[k]
    def quads(u0, u1, v0, v1):
        for i in range(round((u1 - u0) / S)):
            for j in range(round((v1 - v0) / S)):
                u, v = u0 + i * S, v0 + j * S
                bm.faces.new((V(u, v), V(u + S, v), V(u + S, v + S), V(u, v + S)))
    if strips:
        # two loose edge strips for L / U / I: bottom y 0, x 0..1.5; top y 1.5, x 0.5..2
        for y, x0 in ((0.0, 0.0), (3 * S, S)):
            row = [V(x0 + i * S, y) for i in range(4)]
            for a, b in zip(row, row[1:]): bm.edges.new((a, b))
    else:
        quads(-S, 2 + S, -S, 0)          # below the selected edges
        quads(-S, 0, 0, 2 * S)           # left column
        quads(2, 2 + S, 0, 2 * S)        # right column
        if hole: quads(-S, 2 + S, 2 * S, 3 * S)
    bm.normal_update()
    for v in bm.verts: v.select = False
    for e in bm.edges:
        e.select = all(abs(v.co.y) < 1e-9 and -1e-9 <= v.co.x <= 2 + 1e-9 for v in e.verts)
        if e.select:
            for v in e.verts: v.select = True
    me = bpy.data.meshes.new('sk_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('sk_target', me)
    bpy.context.scene.collection.objects.link(tgt)
    tgt.location = (-1.0, -0.5, 0.0)
    tgt.rotation_euler = (0, 0, math.radians(rotz))
    tgt.scale = scale
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.context.tool_settings.mesh_select_mode = (False, True, False)
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    r3d.view_rotation = Quaternion((0, 0, 1), math.radians(view_rot))
    r3d.view_location = tgt.matrix_world @ Vector((1.0, 0.5, 0.0))
    r3d.view_distance = 5.0
    return tgt


def record(name, ok, detail):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail)


def scenario(rf, name, *, hole, connect=True):
    tool = next(t for t in rf.rftools if t.name == 'Strokes')
    rf.select_rftool(tool)
    opts = sys.modules['retopoquick.config.options'].options
    maths = sys.modules['retopoquick.lib.maths']
    TC = sys.modules['retopoquick.geometry.topology_check']
    saved = {k: opts[k] for k in ('strokes snap stroke', 'strokes connect neighbors', 'strokes automerge')}
    opts['strokes snap stroke'] = False
    opts['strokes connect neighbors'] = connect
    opts['strokes automerge'] = False
    rgn, r3d = rf.actions.region, rf.actions.r3d
    obj = bpy.data.objects['sk_target']
    k = rf.unit_scaling_factor
    def scr(u, v):
        return location_3d_to_region_2d(rgn, r3d, rf.rftarget.xform.l2w_point(maths.Point((u, v, 0.0))))
    top = 2 * S
    pts2d = [scr(2.0 * i / 30, top) for i in range(31)]
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    w = tool.rfwidgets['brush']
    w.radius = 8
    bm = rf.rftarget.bme
    nv0, nf0 = len(bm.verts), len(bm.faces)
    # preview while drawing (no geometry yet)
    w.stroke2D = [maths.Point2D(p) for p in pts2d]
    tool.connection_pre = None
    tool._sk_preview_time = 0.0
    tool._sk_preview_connections()
    preview = list(tool._sk_conn_preview or [])
    unchanged = (len(bm.verts), len(bm.faces)) == (nv0, nf0)
    # the stroke itself
    tool.connection_pre = tool.connection_post = None
    tool.strip_crosses = None; tool.strip_loops = None
    tool.stroke()
    rf.dirty()
    bm = rf.rftarget.bme
    new_v, new_f = len(bm.verts) - nv0, len(bm.faces) - nf0
    to_world = lambda co: Vector(rf.rftarget.xform.l2w_point(maths.Point(co)))
    probs = TC.check(bm, list(bm.faces), to_world=to_world)
    msg = rf.overlays.get('error')
    rows = tool.strip_loops
    if connect:
        # sides reused: per row only the 3 interior points are new; hole: the last row too
        expect_v = 3 * (rows - 1) if hole else 3 * rows
        exp_preview = 2 * rows
        ok = (len(preview) == exp_preview and unchanged and new_f == 4 * rows and new_v == expect_v and not probs)
    else:
        ok = new_f == 0 or (not preview and unchanged)
    record(name, ok, {'preview connections': len(preview), 'mesh unchanged during preview': unchanged, 'rows': rows,
                      'new verts': new_v, 'new faces': new_f, 'problems': probs[:3], 'msg': msg})
    rf.undo_pop() if new_f else None
    for kk, vv in saved.items(): opts[kk] = vv


def shape_scenarios(rf):
    '''M16A: closed shapes close by their own size (not only exact circles), Shift = precise circle,
    and a short stroke beside a long selection continues only the edges it runs along.'''
    tool = next(t for t in rf.rftools if t.name == 'Strokes')
    rf.select_rftool(tool)
    opts = sys.modules['retopoquick.config.options'].options
    maths = sys.modules['retopoquick.lib.maths']
    saved = {k: opts[k] for k in ('strokes snap stroke', 'strokes connect neighbors', 'strokes automerge', 'strokes circle')}
    opts['strokes snap stroke'] = False; opts['strokes connect neighbors'] = False
    opts['strokes automerge'] = False; opts['strokes circle'] = False
    rgn, r3d = rf.actions.region, rf.actions.r3d
    w = tool.rfwidgets['brush']
    w.radius = 8
    to_world = lambda co: Vector(rf.rftarget.xform.l2w_point(maths.Point(co)))
    def scr_w(x, y): return location_3d_to_region_2d(rgn, r3d, Vector((x, y, 0.0)) * rf.unit_scaling_factor)
    def draw(world_pts, shift=False):
        bm = rf.rftarget.bme
        before = set(bm.verts)
        rf.deselect_all()
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        w.stroke2D = [maths.Point2D(scr_w(*p)) for p in world_pts]
        tool.connection_pre = tool.connection_post = None
        tool.strip_crosses = None; tool.strip_loops = None
        rf.actions.shift = shift
        try:
            tool.stroke()
        finally:
            rf.actions.shift = False
        rf.dirty()
        bm = rf.rftarget.bme
        new = [v for v in bm.verts if v not in before]
        return new
    def closed_loop(new):
        s = set(new)
        return len(new) >= 3 and all(sum(1 for e in v.link_edges if e.other_vert(v) in s) == 2 for v in new)
    cx, cy = 0.0, 3.0
    def ring(fx, fy, gap, n=90):
        return [(cx + fx(k / n * (1 - gap)), cy + fy(k / n * (1 - gap))) for k in range(n + 1)]
    T = 2 * math.pi
    shapes = {
        'imperfect circle (6 % gap)': ring(lambda t: 0.8 * math.cos(T * t), lambda t: 0.8 * math.sin(T * t), 0.06),
        'oval': ring(lambda t: 1.6 * math.cos(T * t), lambda t: 0.5 * math.sin(T * t), 0.04),
        'rounded rectangle': ring(lambda t: 1.4 * math.copysign(abs(math.cos(T * t)) ** 0.3, math.cos(T * t)),
                                  lambda t: 0.6 * math.copysign(abs(math.sin(T * t)) ** 0.3, math.sin(T * t)), 0.05),
        'irregular loop': ring(lambda t: (0.8 + 0.2 * math.sin(3 * T * t)) * math.cos(T * t),
                               lambda t: 1.2 * (0.8 + 0.2 * math.sin(3 * T * t)) * math.sin(T * t), 0.05),
    }
    for name, pts in shapes.items():
        new = draw(pts)
        ws = [to_world(v.co) for v in new]
        xs, ys = [p.x for p in ws] or [0], [p.y for p in ws] or [0]
        aspect = (max(xs) - min(xs)) / max(max(ys) - min(ys), 1e-9)
        exp = {'oval': 3.2, 'rounded rectangle': 2.33}.get(name)
        ok = closed_loop(new) and (exp is None or abs(aspect - exp) < 0.5)
        record(f'closed stroke: {name} becomes a closed loop of its own shape', ok, {'verts': len(new), 'aspect': round(aspect, 2)})
        if new: rf.undo_pop()
    new = draw(shapes['oval'], shift=True)
    ws = [to_world(v.co) for v in new]
    c = sum(ws, Vector()) / max(len(ws), 1)
    rs = [(p - c).length for p in ws]
    cv = (sum((r - sum(rs) / len(rs)) ** 2 for r in rs) / len(rs)) ** 0.5 / (sum(rs) / len(rs)) if rs else 1
    record('Shift + stroke: a precise circle (even the oval stroke)', closed_loop(new) and cv < 0.01, {'radius cv': round(cv, 5)})
    if new: rf.undo_pop()
    record('C-shaped stroke stays open', not closed_loop(draw(ring(lambda t: 0.8 * math.cos(T * t), lambda t: 0.8 * math.sin(T * t), 0.3))), {})
    rf.undo_pop()
    # short stroke beside the 4 selected edges (x 0..2, local): only the 2 edges it runs along continue
    bm = rf.rftarget.bme
    for e in bm.edges:
        e.select = all(abs(v.co.y) < 1e-9 and -1e-9 <= v.co.x <= 2 + 1e-9 for v in e.verts)
    for v in bm.verts: v.select = any(e.select for e in v.link_edges)
    rf.dirty()
    nf0 = len(bm.faces)
    pts = [rf.rftarget.xform.l2w_point(maths.Point((0.5 + 1.0 * i / 20, 2 * S, 0.0))) for i in range(21)]
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    w.stroke2D = [maths.Point2D(location_3d_to_region_2d(rgn, r3d, p)) for p in pts]
    tool.connection_pre = tool.connection_post = None
    tool.strip_crosses = None; tool.strip_loops = None
    tool.stroke()
    rf.dirty()
    bm = rf.rftarget.bme
    newf = [f for f in bm.faces][nf0:]
    rows = tool.strip_loops
    xs = sorted({round(v.co.x, 3) for f in newf for v in f.verts})
    record('short stroke beside a long selection continues only the edges it runs along',
           rows and len(newf) == 2 * rows and xs and xs[0] >= 0.5 - 1e-3 and xs[-1] <= 1.5 + 1e-3,
           {'new faces': len(newf), 'rows': rows, 'x range': xs[:1] + xs[-1:]})
    for kk, vv in saved.items(): opts[kk] = vv


def sweep_bridge_scenarios(rf):
    '''L sweeps the strip from its end vertex, U bridges two strip ends, I bridges two strip middles
    (world-space trace_ops paths, not RF3's screen-space code).'''
    tool = next(t for t in rf.rftools if t.name == 'Strokes')
    rf.select_rftool(tool)
    opts = sys.modules['retopoquick.config.options'].options
    maths = sys.modules['retopoquick.lib.maths']
    TC = sys.modules['retopoquick.geometry.topology_check']
    saved = {k: opts[k] for k in ('strokes snap stroke', 'strokes connect neighbors', 'strokes automerge', 'strokes span insert mode', 'strokes span count')}
    opts['strokes snap stroke'] = True; opts['strokes connect neighbors'] = False; opts['strokes automerge'] = False
    opts['strokes span insert mode'] = 'Fixed'; opts['strokes span count'] = 3
    rgn, r3d = rf.actions.region, rf.actions.r3d
    w = tool.rfwidgets['brush']
    w.radius = 8
    to_world = lambda co: Vector(rf.rftarget.xform.l2w_point(maths.Point(co)))
    def vert_at(u, v):
        bm = rf.rftarget.bme
        return next(x for x in bm.verts if (x.co.xy - Vector((u, v))).length < 1e-6)
    def run(name, sel_y, a, b, expect_faces, check, shift=0):
        bm = rf.rftarget.bme
        for e in bm.edges: e.select = all(any(abs(v.co.y - y) < 1e-6 for y in sel_y) for v in e.verts)
        for v in bm.verts: v.select = any(e.select for e in v.link_edges)
        rf.dirty()
        nf0 = len(bm.faces)
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        pts = [maths.Point2D(location_3d_to_region_2d(rgn, r3d, to_world((a[0] + (b[0] - a[0]) * i / 20, a[1] + (b[1] - a[1]) * i / 20, 0.0)))) for i in range(21)]
        w.stroke2D = pts
        wrap = rf.rftarget._wrap_bmvert
        tool.connection_pre = (wrap(vert_at(*a)), None)
        tool.connection_post = (wrap(vert_at(*b)), None) if sel_y[-1] != sel_y[0] else None
        tool.strip_crosses = None; tool.strip_loops = None
        tool.stroke()
        if shift:                                   # (what Alt Scroll does after the stroke)
            tool.strip_shift += shift; tool.replay()
        rf.dirty()
        bm = rf.rftarget.bme
        newf = list(bm.faces)[nf0:]
        probs = TC.check(bm, newf, to_world=to_world)
        ok = (expect_faces is None or len(newf) == expect_faces) and not probs and check(bm, newf)
        record(name, ok, {'replay': getattr(tool.replay, '__name__', None), 'new faces': len(newf), 'problems': probs[:3], 'msg': rf.overlays.get('error')})
        if newf: rf.undo_pop()
    def paired_offset(fs):
        '''bottom x - top x of the bridged columns (0 without a shift).'''
        xs = lambda y: sorted({round(v.co.x, 3) for f in fs for v in f.verts if abs(v.co.y - y) < 1e-6})
        bot, top = xs(0.0), xs(3 * S)
        return round(bot[0] - top[0], 3) if bot and top and len(bot) == len(top) else None
    top_verts = lambda bm: {vert_at(S * (i + 1), 3 * S) for i in range(4)}
    run('L: stroke from a strip end sweeps the strip (world space)', (0.0,), (0.0, 0.0), (0.0, 2 * S), 9,
        lambda bm, fs: abs(max(v.co.y for f in fs for v in f.verts) - 2 * S) < 1e-3)
    run('U: stroke between two strip ends bridges them', (0.0, 3 * S), (0.0, 0.0), (S, 3 * S), 9,
        lambda bm, fs: top_verts(bm) <= {v for f in fs for v in f.verts})
    run('I: stroke between two strip middles bridges the shared columns', (0.0, 3 * S), (2 * S, 0.0), (2 * S, 3 * S), 6,
        lambda bm, fs: {round(v.co.x, 3) for f in fs for v in f.verts} == {S, 2 * S, 3 * S})
    # (the shift direction follows the strip's vertex order: one way 3 columns, the other 1)
    run('I + Alt Scroll: the shift slides the pairing one column', (0.0, 3 * S), (2 * S, 0.0), (2 * S, 3 * S), None,
        lambda bm, fs: tool.strip_shift == 1 and len(fs) in (3, 9) and paired_offset(fs) in (S, -S), shift=1)
    for kk, vv in saved.items(): opts[kk] = vv


def driver():
    phases = [
        ('equals: sides reuse the neighbour columns (top view)', dict(hole=False), True),
        ('hole fill: all four sides reused (top view)', dict(hole=True), True),
        ('rotated viewport (selected edges vertical on screen)', dict(hole=False, view_rot=90.0), True),
        ('rotated + scaled object, rotated viewport, hole fill', dict(hole=True, rotz=35.0, scale=(1.3, 0.8, 1.0), view_rot=-50.0), True),
        ('option off: no neighbour connection, nothing broken created', dict(hole=False), False),
    ]
    phases.append(('M16A shapes', dict(hole=False), None))
    phases.append(('L / U / I strips', dict(strips=True), 'strips'))
    for name, kw, connect in phases:
        make_scene(**kw)
        if connect is None:
            view3d()[1].spaces.active.region_3d.view_distance = 14.0
        yield 0.3
        win, area, region = view3d()
        from tests.gui import native_session          # (phase 3c: the native tool context, no session)
        rf = native_session.start()
        if rf is None: raise RuntimeError('the native tool context did not start')
        yield 0.5
        try:
            if connect is None: shape_scenarios(rf)
            elif connect == 'strips': sweep_bridge_scenarios(rf)
            else: scenario(rf, name, hole=kw.get('hole', False), connect=connect)
        except Exception:
            results['errors'].append(f'{name}: ' + traceback.format_exc())
        native_session.end(rf)
        yield 0.3


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            sys.modules['retopoquick.config.options'].options['source filter mode'] = 'ALL'
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('SK_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
