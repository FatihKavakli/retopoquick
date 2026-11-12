"""G: critical tool behavior fixes, in real RetopoFlow sessions.

    blender --factory-startup --python tests/gui/gui_tool_fixes.py -- --out tests/_out/gui_tool_fixes.json

Shared proximity merge (snap + preview + validated merge on commit, cancel, undo, zoom, scale, mirror,
islands), PolyStrips rings (circle, ellipse, closed) / junction attachment / connection preview,
Strokes circle seam, Tweak gestures (LMB grab, Ctrl LMB pinch, Shift LMB magnify), the brush drawn
off the source, no Displace modifier. Writes JSON; exits Blender.
"""

import inspect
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_tool_fixes.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'profile': {}}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def M(name): return sys.modules[name]
def opts(): return M('retopoflow.config.options').options
def P2D(p): return M('retopoflow.addon_common.common.maths').Point2D(p)


def scene(build, *, scale=(1, 1, 1), mirror=False, loc=(1.5, 0, 0), dist=8.0):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=80, y_segments=60, size=1.0)
    bmesh.ops.scale(bm, vec=(8.0, 6.0, 1.0), verts=bm.verts)
    me = bpy.data.meshes.new('fx_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('fx_source', me))
    bm = bmesh.new(); build(bm); bm.normal_update()
    me = bpy.data.meshes.new('fx_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('fx_target', me); bpy.context.scene.collection.objects.link(tgt)
    tgt.scale = scale
    if mirror:
        m = tgt.modifiers.new('Mirror', 'MIRROR'); m.use_axis = (True, False, False); m.use_clip = True
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0))
    r3d.view_location = loc; r3d.view_distance = dist
    return tgt


def quad(bm, x0, y0, s=1.0, z=0.0):
    vs = [bm.verts.new(p) for p in ((x0, y0, z), (x0 + s, y0, z), (x0 + s, y0 + s, z), (x0, y0 + s, z))]
    return bm.faces.new(vs)


def grid(bm, x0, y0, nx, ny, s=0.5, z=0.0):
    vs = [[bm.verts.new((x0 + i * s, y0 + j * s, z)) for j in range(ny + 1)] for i in range(nx + 1)]
    for i in range(nx):
        for j in range(ny): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))


class S:
    def __init__(self, rf):
        self.rf, self.k = rf, rf.unit_scaling_factor
        self.rgn, self.r3d = rf.actions.region, rf.actions.r3d

    def scr(self, p):       # user units (object space at scale 1) -> screen
        return location_3d_to_region_2d(self.rgn, self.r3d, self.rf.rftarget.xform.l2w_point(M('retopoflow.addon_common.common.maths').Point(p)))

    def W(self, v):         # a vertex in user units (world / RF unit scaling)
        return Vector(self.rf.rftarget.xform.l2w_point(v.co)) / self.k

    def tool(self, name):
        t = next(t for t in self.rf.rftools if t.name == name)
        self.rf.select_rftool(t)
        return t

    def counts(self):
        bm = self.rf.rftarget.bme
        return len(bm.verts), len(bm.edges), len(bm.faces)

    def valid(self, faces=None):
        TC, rf = M('retopoflow.retopoflow.rfmesh.topology_check'), self.rf
        axes, th = TC.mirror_spec(rf.rftarget)
        fs = faces if faces is not None else list(rf.rftarget.bme.faces)
        return TC.check(rf.rftarget.bme, fs, to_world=lambda co: Vector(rf.rftarget.xform.l2w_point(co)),
                        mirror_axes=axes, mirror_threshold=th)

    def move_vert(self, v, to_user, dist=10):
        """The shared automerge path a tool's move takes: snap while moving, merge on commit."""
        rf = self.rf
        rf.deselect_all(); rf.select([rf.rftarget._wrap_bmvert(v)])
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        vis = rf.get_custom_vis_accel(selection_only=False, include_edges=False, include_faces=False, symmetry=False)
        rv = rf.rftarget._wrap_bmvert(v)
        rf.undo_push('move')
        xy = rf.automerge_snap(rv, P2D(self.scr(to_user)), vis, dist)
        rf.set2D_vert(rv, xy)
        rf.update_verts_faces([rv])
        raw = rv.bmelem
        preview = {b: t for b, t in rf.__dict__.get('_merge_preview', {}).items() if getattr(b, 'bmelem', None) is raw}
        return rv, preview

    def commit(self, rv, dist=10):
        self.rf.merge_verts_by_dist([rv], dist)
        self.rf.dirty()


# ----------------------------------------------------------------------------- merge

def phase_merge(rf):
    s = S(rf)
    s.tool('PolyPen')
    bm = rf.rftarget.bme
    # quad A at x 0..1, quad B at x 1.3..2.3: drag A's corner (1, 0) onto B's corner (1.3, 0)
    a = next(v for v in bm.verts if (s.W(v) - Vector((1, 0, 0))).length < 1e-4)
    n0 = s.counts()
    rv, preview = s.move_vert(a, (1.3 + 0.02, 0.01, 0))
    target = next(iter(preview.values()), None)
    snapped = target is not None and (s.W(rv) - s.W(target)).length < 0.05
    s.commit(rv)
    n1 = s.counts()
    record('merge: a vertex dragged near another snaps onto it (preview pair), merges on release, mesh valid',
           snapped and n1[0] == n0[0] - 1 and n1[2] == n0[2] and not s.valid(),
           {'before': n0, 'after': n1, 'snapped': snapped})
    rf.undo_pop()
    record('merge: undo restores the separate vertices', s.counts() == n0, {'after undo': s.counts()})
    # cancel: the move is undone, nothing merges and the preview is not drawn any more
    a = next(v for v in rf.rftarget.bme.verts if (s.W(v) - Vector((1, 0, 0))).length < 1e-4)
    rv, preview = s.move_vert(a, (1.32, 0.0, 0))
    rf.undo_cancel()
    pairs = rf.__dict__.get('_merge_preview', {})
    live = [1 for b, t in pairs.items() if b.is_valid and t.is_valid and (rf.Point_to_Point2D(b.co) - rf.Point_to_Point2D(t.co)).length <= 1.5]
    record('merge: cancel leaves the vertices as they were, no preview left', s.counts() == n0 and not live, {'counts': s.counts()})
    # far on screen: no snap, no merge
    a = next(v for v in rf.rftarget.bme.verts if (s.W(v) - Vector((1, 0, 0))).length < 1e-4)
    rv, preview = s.move_vert(a, (1.15, 0.0, 0))
    s.commit(rv)
    record('merge: a vertex released away from others (beyond the merge distance) does not merge', s.counts() == n0 and not preview,
           {'counts': s.counts()})
    rf.undo_pop()
    # zoom: the merge distance is in pixels: zoomed out the same world gap is within it
    r3d = rf.actions.r3d
    d0 = r3d.view_distance
    r3d.view_distance = d0 * 6
    bpy.context.view_layer.update()
    for ar in bpy.context.window_manager.windows[0].screen.areas: ar.tag_redraw()
    yield 0.5
    a = next(v for v in rf.rftarget.bme.verts if (s.W(v) - Vector((1, 0, 0))).length < 1e-4)
    rv, preview = s.move_vert(a, (1.2, 0.0, 0))
    s.commit(rv)
    zoomed_out = s.counts()[0] == n0[0] - 1
    rf.undo_pop()
    r3d.view_distance = d0
    bpy.context.view_layer.update()
    for ar in bpy.context.window_manager.windows[0].screen.areas: ar.tag_redraw()
    yield 0.5
    record('merge: zoomed out, a gap that is small on screen merges (screen-space threshold, zoom aware)', zoomed_out, {})
    # context check: a vertex that coincides on screen but is far in the world (another layer) is not merged
    MO = type(rf)
    tgt_far = rf.rftarget.bme.verts.new((1.3, 0.0, 0.8 / s.k * s.k))
    mid = next(v for v in rf.rftarget.bme.verts if (s.W(v) - Vector((0, 0, 0))).length < 1e-4)
    far_ok = MO.merge_ok(rf.rftarget._wrap_bmvert(mid), rf.rftarget._wrap_bmvert(tgt_far))
    rf.rftarget.bme.verts.remove(tgt_far)
    record('merge: vertices close on screen but far apart in the world (other layer / island) are not merged', not far_ok, {})


def phase_merge_scaled(rf):
    s = S(rf)
    s.tool('PolyPen')
    a = next(v for v in rf.rftarget.bme.verts if abs(s.W(v).x - 1) < 1e-3 and abs(s.W(v).y) < 1e-3)
    n0 = s.counts()
    rv, preview = s.move_vert(a, (1.32, 0.0, 0))
    s.commit(rv)
    record('merge: non-uniformly scaled object merges like an unscaled one', s.counts()[0] == n0[0] - 1 and not s.valid(),
           {'before': n0, 'after': s.counts()})


def phase_merge_mirror(rf):
    s = S(rf)
    s.tool('PolyPen')
    bm = rf.rftarget.bme
    a = next(v for v in bm.verts if (s.W(v) - Vector((1.5, 0, 0))).length < 1e-4)
    n0 = s.counts()
    rv, preview = s.move_vert(a, (1.82, 0.0, 0))
    s.commit(rv)
    on_real = all(s.W(v).x >= -1e-4 for v in rf.rftarget.bme.verts)
    record('merge with Mirror X: merges on the real side, nothing crosses the mirror plane',
           s.counts()[0] == n0[0] - 1 and on_real and not s.valid(), {'before': n0, 'after': s.counts()})


# ----------------------------------------------------------------------------- PolyStrips / Strokes

def ps_stroke(rf, s, tool, pts_user, radius_px=10):
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    rf.overlays.clear()
    before = {frozenset(tuple(round(c, 5) for c in s.W(v)) for v in f.verts) for f in rf.rftarget.bme.faces}
    w = tool.rfwidgets['brushstroke']
    w.radius = radius_px
    w.stroke2D = [P2D(s.scr(p)) for p in pts_user]
    tool.new_brushstroke()
    rf.dirty()
    new = [f for f in rf.rftarget.bme.faces if frozenset(tuple(round(c, 5) for c in s.W(v)) for v in f.verts) not in before]
    return new, rf.overlays.get('error')


def ring_pts(cx, cy, rx, ry, n=90, turn=0.96):
    return [(cx + rx * math.cos(2 * math.pi * t * turn), cy + ry * math.sin(2 * math.pi * t * turn), 0) for t in (k / n for k in range(n + 1))]


def is_ring(faces):
    fs = set(faces)
    vs = {v for f in faces for v in f.verts}
    return bool(faces) and all(sum(1 for f in v.link_faces if f in fs) == 2 for v in vs) and len(vs) == 2 * len(faces)


def phase_polystrips(rf):
    s = S(rf)
    tool = s.tool('PolyStrips')
    o = opts()
    o['polystrips size method'] = 'BRUSH'
    out = {}
    for label, pts in (('circle', ring_pts(-2.5, 0, 1.2, 1.2)), ('ellipse', ring_pts(0.5, 0, 1.6, 0.8)),
                       ('closed irregular', [(4 + (1.0 + 0.2 * math.sin(3 * a)) * math.cos(a), (1.0 + 0.2 * math.sin(3 * a)) * 1.1 * math.sin(a), 0)
                                             for a in (2 * math.pi * k / 90 * 1.04 for k in range(91))])):
        new, err = ps_stroke(rf, s, tool, pts)
        out[label] = (len(new), is_ring(new), not s.valid(new), err)
    record('PolyStrips: circle, ellipse and an irregular closed stroke (gap / overshoot) become closed, valid rings',
           all(n >= 4 and ring and ok and not err for n, ring, ok, err in out.values()), {k: list(v[:3]) for k, v in out.items()})
    new, err = ps_stroke(rf, s, tool, [(-3 + 0.1 * i, -2.3, 0) for i in range(41)])
    record('PolyStrips: a straight stroke still makes an open strip', new and not is_ring(new) and not s.valid(new) and not err,
           {'faces': len(new), 'error': err})


def phase_junction(rf):
    s = S(rf)
    tool = s.tool('PolyStrips')
    opts()['polystrips size method'] = 'SNAPPED'
    bm = rf.rftarget.bme
    existing = {tuple(round(c, 4) for c in s.W(v)) for v in bm.verts}
    # a 2x2 grid at x 3.5..4.5: the stroke ends at its left side next to the middle vertex (3.5, 0),
    # where the inner edge (3.5,0)-(4,0) is as near as the boundary edges
    pts = [(1.0 + 0.0607 * i, 0.0, 0) for i in range(41)]
    pts[-1] = (3.47, 0.0, 0)
    w = tool.rfwidgets['brushstroke']
    w.radius = 14
    # connection preview while drawing (computed in the draw callback: here its ranking directly)
    xys = [P2D(s.scr(p)) for p in pts]
    d0, d1 = tool._ps_end_directions(xys)
    cand = tool._ps_boundary_edge_at(xys[-1], w.radius, toward=d1)
    cand_ok = cand is not None and len(cand.link_faces) == 1
    cand_at = [tuple(round(c, 3) for c in s.W(v)) for v in cand.verts] if cand else None
    n0 = s.counts()
    new, err = ps_stroke(rf, s, tool, pts, radius_px=14)
    reused = {tuple(round(c, 4) for c in s.W(v)) for f in new for v in f.verts} & existing
    record('PolyStrips junction: the stroke end at a 4-edge junction attaches to a ranked boundary edge (reuses its verts), valid',
           cand_ok and new and len(reused) == 2 and not s.valid() and not err,
           {'faces': len(new), 'reused verts': sorted(reused), 'error': err, 'counts': (n0, s.counts()), 'cand': cand_ok,
            'adjusted': getattr(tool, 'ps_last_adjustment', None), 'cand edge': cand_at})


def phase_preview_draw(rf):
    """The connection preview and the off-surface brush, called by Blender's own drawing."""
    s = S(rf)
    tool = s.tool('PolyStrips')
    w = tool.rfwidgets['brushstroke']
    tool.set_widget('brushstroke')
    errors, calls = [], []
    pts = [(1.0 + 0.06 * i, 0.0, 0) for i in range(41)] + [(3.47, 0, 0)]
    w.stroke2D = [P2D(s.scr(p)) for p in pts]
    w.radius = 14
    rf.actions.mouse = P2D(s.scr(pts[-1]))             # (the cursor is where the stroke currently ends)
    old_state = w._fsm._state
    w._fsm._state = 'stroking'
    def handler():
        try:
            # (set at draw time: an event in between, a timer or the real mouse, lets the tool pick its widget again)
            tool.set_widget('brushstroke'); w._fsm._state = 'stroking'
            w.stroke2D = [P2D(s.scr(p)) for p in pts]; w.radius = 14
            rf.actions.mouse = P2D(s.scr(pts[-1]))
            inspect.unwrap(type(tool).draw_connection_preview)(tool)
            calls.append('preview')
        except Exception:
            errors.append(traceback.format_exc())
    h = bpy.types.SpaceView3D.draw_handler_add(handler, (), 'WINDOW', 'POST_PIXEL')
    for a in bpy.context.window_manager.windows[0].screen.areas: a.tag_redraw()
    yield 0.5
    bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
    w._fsm._state = old_state
    closes, ends = getattr(tool, '_ps_preview', (None, []))
    record('PolyStrips connection preview: drawn while stroking, shows the boundary edge the strip will attach to, mesh untouched',
           calls and not errors and closes is False and len(ends) >= 1, {'errors': errors[:1], 'ends': len(ends)})

    # the brush off the source surface: drawn in screen space (Tweak), no error
    tw = s.tool('Tweak')
    tw.set_widget('brushstroke')
    bw = tw.rfwidget
    r3d = rf.actions.r3d
    loc0 = r3d.view_location.copy()
    r3d.view_location = (60 * s.k, 0, 0)                # nothing of the source in view
    for ar in bpy.context.window_manager.windows[0].screen.areas: ar.tag_redraw()
    yield 0.5
    rf.actions.mouse = P2D((200, 200))
    bw.last_mouse = None
    bw.update_mouse()
    off_hit = bw.hit
    errors, calls = [], []
    def handler2():
        try:
            inspect.unwrap(type(bw).draw_brush_offsurface)(bw)
            calls.append('brush')
        except Exception:
            errors.append(traceback.format_exc())
    h = bpy.types.SpaceView3D.draw_handler_add(handler2, (), 'WINDOW', 'POST_PIXEL')
    for a in bpy.context.window_manager.windows[0].screen.areas: a.tag_redraw()
    yield 0.5
    bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
    t = time.perf_counter()
    for i in range(200):
        rf.actions.mouse = P2D((5 + i % 7, 5))
        bw.update_mouse()
    per = (time.perf_counter() - t) * 1000 / 200
    results['profile']['brush update ms (off surface)'] = round(per, 3)
    r3d.view_location = loc0
    record('brush: off the source (empty viewport) it is still drawn (screen space), cheaply',
           off_hit is False and calls and not errors and per < 2.0, {'errors': errors[:1], 'update ms': round(per, 3)})


def phase_strokes(rf):
    s = S(rf)
    tool = s.tool('Strokes')
    rf.deselect_all()
    o = opts()
    for k, v in (('strokes snap stroke', False), ('strokes automerge', False), ('strokes circle', False)): o[k] = v
    out = {}
    for label, pts in (('circle with a gap', ring_pts(-2.5, 0, 1.2, 1.2, turn=0.95)), ('circle with an overshoot', ring_pts(0.5, 0, 1.2, 1.2, turn=1.1))):
        rf.deselect_all()
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        nv = len(rf.rftarget.bme.verts)
        w = tool.rfwidgets['brush']
        w.radius = 10
        w.stroke2D = [P2D(s.scr(p)) for p in pts]
        tool.connection_pre = tool.connection_post = None
        tool.strip_crosses = None; tool.strip_loops = None
        tool.stroke()
        rf.dirty()
        new = list(rf.rftarget.bme.verts)[nv:]
        if len(new) < 4:
            out[label] = {'verts': len(new)}; continue
        # order the new loop through its edges
        loop, prev = [new[0]], None
        while True:
            nxt = [e.other_vert(loop[-1]) for e in loop[-1].link_edges if e.other_vert(loop[-1]) is not prev and e.other_vert(loop[-1]) in new]
            if not nxt or nxt[0] is loop[0]: break
            prev = loop[-1]; loop.append(nxt[0])
        P = [s.W(v) for v in loop]
        n = len(P)
        lens = [(P[(i + 1) % n] - P[i]).length for i in range(n)]
        turns = [math.degrees((P[i] - P[i - 1]).angle(P[(i + 1) % n] - P[i], 0)) for i in range(n)]
        out[label] = {'verts': n, 'closed': n == len(new), 'spacing ratio': round(max(lens) / min(lens), 3),
                      'max turn': round(max(turns), 1), 'even turn': round(360 / n, 1)}
    ok = all(d.get('closed') and d['spacing ratio'] < 1.35 and d['max turn'] < 1.8 * d['even turn'] for d in out.values())
    record('Strokes: a circle drawn with a gap or an overshoot closes smoothly (even spacing, no kink at the seam)', ok, out)


# ----------------------------------------------------------------------------- Tweak

def phase_tweak(rf):
    s = S(rf)
    tool = s.tool('Tweak')
    km = M('retopoflow.config.keymaps').get_keymaps()
    keys = ('CTRL+LEFTMOUSE' in km['brush pinch'], 'SHIFT+LEFTMOUSE' in km['brush magnify'], 'LEFTMOUSE' in km['brush'])
    o = opts()
    default = o.default_options['tweak brush mode']
    o['tweak brush mode'] = default                     # (the options file may hold an older choice)
    modes = {}
    for g in (None, 'PINCH', 'MAGNIFY'):
        tool._tw_gesture = g
        modes[str(g)] = tool._tw_mode()
    tool._tw_gesture = None
    record('Tweak: LMB grabs (default panel mode), Ctrl LMB pinches, Shift LMB magnifies (no mode switch needed)',
           all(keys) and modes == {'None': 'GRAB', 'PINCH': 'PINCH', 'MAGNIFY': 'MAGNIFY'} and o['tweak brush mode'] == 'GRAB',
           {'keys': keys, 'modes': modes})

    # real strokes: pinch converges, magnify expands around the brush centre; valid; cancel; undo
    bm = rf.rftarget.bme
    c = Vector((0, 0, 0))
    def spread():
        vs = [s.W(v) for v in rf.rftarget.bme.verts if (s.W(v) - c).length < 1.0]
        return sum((v - c).length for v in vs) / max(len(vs), 1)
    def stroke(gesture, cancel=False):
        tool._tw_gesture = gesture
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        p = s.scr(c)
        rf.actions.mouse = P2D(p)
        tool.rfwidgets['brushstroke'].radius = 60
        inspect.unwrap(type(tool).move_enter)(tool)
        for i in range(1, 25):
            q = Vector(p) + Vector((3 * math.cos(i), 3 * math.sin(i)))
            rf.actions.mouse = P2D(q)
            tool.tweak_step(q)
        if cancel:
            rf.undo_cancel(); problems = []
        else:
            problems = tool.tweak_finish()
        inspect.unwrap(type(tool).move_exit)(tool)
        tool._tw_gesture = None
        rf.dirty()
        return problems
    s0 = spread(); n0 = s.counts()
    p1 = stroke('PINCH'); s1 = spread()
    rf.undo_pop()
    p2 = stroke('MAGNIFY'); s2 = spread()
    rf.undo_pop()
    p3 = stroke('PINCH', cancel=True); s3 = spread()
    record('Tweak: pinch pulls vertices towards the brush centre, magnify pushes them away; valid; topology unchanged',
           s1 < s0 - 1e-3 and s2 > s0 + 1e-3 and not p1 and not p2 and not s.valid() and s.counts() == n0,
           {'spread': [round(x, 4) for x in (s0, s1, s2)], 'problems': [p1, p2]})
    record('Tweak: cancel restores, undo restores', abs(s3 - s0) < 1e-6, {'after cancel': round(s3, 5)})
    obj = bpy.data.objects['fx_target']
    record('no Displace (or any other) modifier is added to the target by a session with brush strokes',
           all(m.type != 'DISPLACE' for m in obj.modifiers), {'modifiers': [m.type for m in obj.modifiers]})


# ----------------------------------------------------------------------------- driver

def session(make, body):
    make()
    yield 0.3
    RF = M('retopoflow.retopoflow.retopoflow').RetopoFlow
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    t0 = time.time()
    while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
        if time.time() - t0 > 120: raise RuntimeError('RF did not load')
        yield 0.2
    rf = RF.instance
    yield 0.5
    try:
        r = body(rf)
        if hasattr(r, '__next__'): yield from r
    except Exception:
        results['errors'].append(f'{body.__name__}: ' + traceback.format_exc())
    rf.done(cancel=True)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2
    yield 0.3


def two_quads(bm):
    quad(bm, 0, 0); quad(bm, 1.3, 0)
    quad(bm, -3, 2)                       # another island far away


def driver():
    yield from session(lambda: scene(two_quads), phase_merge)
    yield from session(lambda: scene(two_quads, scale=(1, 2, 0.5), dist=12), phase_merge_scaled)
    yield from session(lambda: scene(lambda bm: (quad(bm, 0, 0, 1.5), quad(bm, 1.8, 0)), mirror=True), phase_merge_mirror)
    yield from session(lambda: scene(lambda bm: quad(bm, 6.5, 3, 0.2), loc=(0.5, 0, 0), dist=14), phase_polystrips)
    yield from session(lambda: scene(lambda bm: grid(bm, 3.5, -0.5, 2, 2)), phase_junction)
    yield from session(lambda: scene(lambda bm: grid(bm, 3.5, -0.5, 2, 2)), phase_preview_draw)
    yield from session(lambda: scene(lambda bm: quad(bm, 6.5, 3, 0.2), loc=(-1, 0, 0), dist=10), phase_strokes)
    yield from session(lambda: scene(lambda bm: grid(bm, -2, -2, 16, 16, s=0.25, z=0.02), loc=(0, 0, 0), dist=8), phase_tweak)


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            opts()['source filter mode'] = 'ALL'
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('FX_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
