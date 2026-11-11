"""G: real input events (Blender's event simulation) for curve point insertion and Patch wheel input.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_input_events.py -- --out tests/_out/gui_input_events.json

Unlike the other G scripts (which inject keymap actions into a tool's handler), every input here is a
window event (`Window.event_simulate`): mouse moves, LMB press / release (double-click timing from
Blender's preferences), modifier keys, mouse wheel, Esc, Enter, Ctrl Z / Ctrl Shift Z. They go
through Blender's window manager, RetopoFlow's modal operator, its action mapping, navigation
pass-through and UI, exactly as a user's input does. (With --enable-event-simulate Blender ignores
real input, so the run cannot be disturbed.)

Curve insertion: open straight path, curved open path, closed circle, oval, irregular closed loop,
face strip (PolyStrips), mirror; double-click between points, zoomed in / out; immediate drag while
held; Esc; undo / redo; single click; topology. Patch: Shift Wheel up / down, repeated cycling,
Alt Wheel (transition, not the strategy), Ctrl Wheel, Ctrl Alt Wheel, confirm, undo.
Writes JSON; exits.
"""

import json
import math
import random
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_input_events.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'profile': {}}
STEP = 0.06             # s between simulated events (well inside the double-click time)


def M(name): return sys.modules[name]


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


# ----------------------------------------------------------------------------- events

KEYS = {'ctrl': 'LEFT_CTRL', 'shift': 'LEFT_SHIFT', 'alt': 'LEFT_ALT'}


class Input:
    '''Window events at region coordinates; modifier keys are pressed / released around the event.'''
    def __init__(self):
        self.win, self.area, self.region = view3d()
        self.xy = (self.region.width // 2, self.region.height // 2)

    def _ev(self, type, value, mods=(), **kw):
        x, y = self.xy
        self.win.event_simulate(type, value, x=int(round(self.region.x + x)), y=int(round(self.region.y + y)),
                                **{m: True for m in mods}, **kw)

    def move(self, xy):
        self.xy = (float(xy[0]), float(xy[1]))
        self._ev('MOUSEMOVE', 'NOTHING')
        yield STEP

    def press(self, type='LEFTMOUSE', mods=()):
        held = []
        for m in mods:
            self._ev(KEYS[m], 'PRESS', held); held.append(m)
            yield STEP
        self._ev(type, 'PRESS', mods)
        yield STEP
        for m in reversed(mods):
            held.remove(m); self._ev(KEYS[m], 'RELEASE', held)
            yield STEP

    def release(self, type='LEFTMOUSE'):
        self._ev(type, 'RELEASE')
        yield STEP

    def click(self, type='LEFTMOUSE'):
        yield from self.press(type)
        yield from self.release(type)

    def double_click(self):
        yield from self.click()
        yield from self.click()

    def key(self, type, mods=()):
        yield from self.press(type, mods)
        yield from self.release(type)

    def wheel(self, up=True, mods=()):
        yield from self.press('WHEELUPMOUSE' if up else 'WHEELDOWNMOUSE', mods)


# ----------------------------------------------------------------------------- scenes

def base_scene(build, *, mirror=False, loc=(0, 0, 0), dist=12.0):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=60, y_segments=60, size=12.0)
    me = bpy.data.meshes.new('ie_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('ie_source', me))
    bm = bmesh.new(); build(bm); bm.normal_update()
    me = bpy.data.meshes.new('ie_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('ie_target', me); bpy.context.scene.collection.objects.link(tgt)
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


def wire(pts, closed):
    def build(bm):
        vs = [bm.verts.new((x, y, 0.02)) for x, y in pts]
        for a, b in zip(vs, vs[1:] + (vs[:1] if closed else [])): bm.edges.new((a, b))
    return build


def grid_build(bm, n=8, s=1.0, x0=-4.0, y0=-4.0):
    vs = [[bm.verts.new((x0 + i * s, y0 + j * s, 0.02)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))


def strip_build(bm, n=10):
    '''A curved strip of quads (PolyStrips face strip).'''
    rows = []
    for i in range(n + 1):
        a = -1.2 + 2.4 * i / n
        c, s_ = math.cos(a), math.sin(a)
        rows.append((bm.verts.new((3.5 * s_ - 0.0, 3.5 * c - 3.0 - 0.3 * c, 0.02)), bm.verts.new((4.1 * s_, 4.1 * c - 3.0 - 0.3 * c, 0.02))))
    for (a0, a1), (b0, b1) in zip(rows, rows[1:]): bm.faces.new((a0, b0, b1, a1))


CIRCLE = [(3 * math.cos(2 * math.pi * k / 24), 3 * math.sin(2 * math.pi * k / 24)) for k in range(24)]
OVAL = [(4 * math.cos(2 * math.pi * k / 28), 1.8 * math.sin(2 * math.pi * k / 28)) for k in range(28)]
_rnd = random.Random(7)
IRREGULAR = [((2.6 + _rnd.uniform(-0.6, 0.6)) * math.cos(2 * math.pi * k / 22) + 0.4,
              (2.0 + _rnd.uniform(-0.5, 0.5)) * math.sin(2 * math.pi * k / 22)) for k in range(22)]
SINE = [(-4.5 + 0.45 * k, 1.6 * math.sin(0.5 * k)) for k in range(21)]
STRAIGHT = [(-4.0 + 0.5 * k, 0.5) for k in range(17)]


# ----------------------------------------------------------------------------- helpers

class Ctx:
    def __init__(self, rf):
        self.rf = rf
        self.k = rf.unit_scaling_factor
        self.inp = Input()

    def tool(self, name, handles=True):
        rf = self.rf
        rf.select_rftool(next(t for t in rf.rftools if t.name == name))
        key = rf.ch_option_key()
        M('retopoflow.config.options').options[key] = handles
        rf.ch_invalidate()

    def select_all_edges(self, faces=False):
        rf, T = self.rf, self.rf.rftarget
        rf.deselect_all()
        if faces: rf.select([T._wrap_bmface(f) for f in T.bme.faces], supparts=True, only=False)
        else: rf.select([T._wrap_bmedge(e) for e in T.bme.edges], supparts=False, only=False)
        rf.dirty()

    def scr(self, world):
        r = self.inp.region
        return Vector(location_3d_to_region_2d(r, self.inp.area.spaces.active.region_3d, Vector(world)))

    def state(self):
        bm = self.rf.rftarget.bme
        return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(tuple(round(c, 5) for c in v.co) for v in bm.verts))

    def topo(self):
        bm = self.rf.rftarget.bme
        return (len(bm.verts), len(bm.edges), len(bm.faces))

    def hs(self):
        sets = self.rf.ch_sets()
        return sets[0] if sets else None

    def between(self, hs, s=None, t=0.37):
        '''A world point on the curve between two control points (segment s at t). Without s: the
        segment nearest the middle whose two points show no handles (handle tips of earlier
        insertions are grabbed first, like a user would).'''
        if s is None:
            m = hs.segments()
            free = [j for j in range(m) if hs.ctrl[j].kind == 'AUTO' and hs.ctrl[(j + 1) % len(hs.ctrl)].kind == 'AUTO'
                    and (hs.path.closed or 0 < j < m - 1)]
            s = min(free, key=lambda j: abs(j - m // 2)) if free else m // 2
        return s, t, Vector(hs.eval_param(s, t))

    def neutral(self):
        '''A region point over the bare viewport: no RetopoFlow UI element and no curve under it.'''
        rf, r = self.rf, self.inp.region
        P = M('retopoflow.addon_common.common.maths').Point2D
        for fy in (0.12, 0.88, 0.3, 0.7):
            for fx in (0.5, 0.35, 0.65, 0.2, 0.8):
                xy = (r.width * fx, r.height * fy)
                if rf.document._body.get_under_mouse(P(xy)) in (None, rf.document._body) and rf.ch_hover(xy) is None:
                    return xy
        return (r.width * 0.5, r.height * 0.12)

    def wait_state(self, state, timeout=1.0):
        '''Events are handled after the timer step that sent them: wait until RF reached state.'''
        t0 = time.time()
        while self.rf.fsm.state != state and time.time() - t0 < timeout: yield 0.03

    def wait_main(self):
        t0 = time.time()
        while self.rf.fsm.state != 'main' and time.time() - t0 < 3: yield 0.05


# ----------------------------------------------------------------------------- curve insertion

def insert_case(c, label, *, s=None, t=0.37, drag=(0, 40), zoom=None):
    '''Double-click the curve between two points, drag while held, release; then undo / redo.
    Returns a dict of measurements (also used by the callers' assertions).'''
    rf, inp = c.rf, c.inp
    r3d = inp.area.spaces.active.region_3d
    if zoom:
        r3d.view_distance *= zoom
        inp.area.tag_redraw()
        yield 0.3
    yield from inp.move(c.neutral())
    hs = c.hs()
    n0 = len(hs.ctrl)
    s, t, w = c.between(hs, s, t)
    p = c.scr(w)
    st0, sel0 = c.state(), rf.rftarget.get_version(selection=True)
    undo0 = len(rf.undo_stack_actions())
    yield from inp.move(p)
    hov = rf.ch_hover(p)
    cls = type(rf)
    orig_ins, cost = cls.ch_insert_drag, []
    def timed(self, *a, **k):
        t1 = time.perf_counter(); r = orig_ins(self, *a, **k); cost.append((time.perf_counter() - t1) * 1000); return r
    cls.ch_insert_drag = timed
    yield from inp.click()
    t_click = time.time()
    single_ok = len(c.hs().ctrl) == n0 and c.state() == st0 and rf.rftarget.get_version(selection=True) == sel0
    yield from inp.press()                                          # second press: inserted, dragging
    gap_ms = (time.time() - t_click) * 1000                       # click release -> second press handled (test timing)
    yield from c.wait_state('curve handle')
    cls.ch_insert_drag = orig_ins
    insert_ms = cost[0] if cost else -1.0          # the insertion itself (undo push, split), not the event wait
    hs = c.hs()
    dragging = rf.fsm.state == 'curve handle'
    n1 = len(hs.ctrl)
    k = rf._ch_drag[2] if dragging else None
    at_click = (c.scr(hs.ctrl[k].pos) - p).length if k is not None else None
    on_curve = hs.ctrl[k].kind == 'VECTOR' if k is not None else None
    same_mesh = c.state() == st0
    for j in range(1, 5):                                           # drag while held
        yield from inp.move((p.x + drag[0] * j / 4, p.y + drag[1] * j / 4))
    moved_to = (c.scr(hs.ctrl[k].pos) - Vector((p.x + drag[0], p.y + drag[1]))).length if k is not None else None
    yield from inp.release()
    yield from c.wait_main()
    yield 0.1
    st1 = c.state()
    topo_same = st1[:3] == st0[:3]
    steps = rf.undo_stack_actions()[:len(rf.undo_stack_actions()) - undo0]
    hs1 = c.hs()
    n_after = len(hs1.ctrl) if hs1 else 0
    pos_after = Vector(hs1.ctrl[k].pos) if hs1 and k is not None and k < len(hs1.ctrl) else None
    # undo / redo with Ctrl Z / Ctrl Shift Z
    yield from inp.move(c.neutral())
    yield from inp.key('Z', ('ctrl',)); yield 0.2
    undo_detail = (c.state() == st0, len(c.hs().ctrl) if c.hs() else None)
    undone = undo_detail == (True, n0)
    yield from inp.key('Z', ('ctrl', 'shift')); yield 0.2
    hs2 = c.hs()
    redone = (c.state() == st1 and hs2 is not None and len(hs2.ctrl) == n_after
              and pos_after is not None and (Vector(hs2.ctrl[k].pos) - pos_after).length < 1e-5)
    yield from inp.key('Z', ('ctrl',)); yield 0.2              # leave the curve as it was for the next case
    if zoom:
        r3d.view_distance /= zoom
        inp.area.tag_redraw()
        yield 0.3
    d = dict(hover=hov[1] if hov else None, controls=[n0, n1, n_after], single_click_no_change=single_ok, dragging=dragging,
             new_point_px_from_click=round(at_click, 2) if at_click is not None else None, smooth_point=on_curve,
             mesh_unchanged_by_insert=same_mesh, followed_mouse_px=round(moved_to, 2) if moved_to is not None else None,
             topology_same=topo_same, undo_steps=steps, undo=undone, undo_mesh_and_controls=undo_detail, redo=redone,
             insert_ms=round(insert_ms, 1), click_to_press_ms=round(gap_ms, 1))
    ok = (hov is not None and hov[1] == 'curve' and single_ok and dragging and n1 == n0 + 1 and at_click is not None and at_click < 1.5
          and same_mesh and moved_to is not None and moved_to < 2.0 and topo_same and n_after == n0 + 1
          and steps == ['insert curve point'] and undone and redone)
    record(f'{label}: double-click between points inserts there, drag while held, one undo step, undo / redo', ok, d)
    return d


def cancel_case(c, label):
    rf, inp = c.rf, c.inp
    hs = c.hs()
    n0 = len(hs.ctrl)
    _, _, w = c.between(hs, t=0.6)
    p = c.scr(w)
    st0 = c.state()
    undo0 = len(rf.undo_stack_actions())
    yield from inp.move(p)
    yield from inp.click()
    yield from inp.press()
    yield from c.wait_state('curve handle')
    dragging = rf.fsm.state == 'curve handle'
    yield from inp.move((p.x + 25, p.y + 30))
    yield from inp.key('ESC')
    yield from inp.release()
    yield from c.wait_main()
    yield 0.1
    ok = dragging and c.state() == st0 and c.hs() is not None and len(c.hs().ctrl) == n0 and len(rf.undo_stack_actions()) == undo0
    record(f'{label}: Esc during the drag removes the inserted point and restores the mesh exactly', ok,
           {'dragging': dragging, 'controls': [n0, len(c.hs().ctrl) if c.hs() else None], 'mesh exact': c.state() == st0,
            'undo steps': rf.undo_stack_actions()[:len(rf.undo_stack_actions()) - undo0]})


def phase_curves(rf):
    c = Ctx(rf)
    c.tool('Strokes')
    c.select_all_edges()
    yield 0.2
    hs = c.hs()
    record('Strokes (Alt C on): a straight open edge path gets a curve', hs is not None and not hs.path.closed, {})
    # warm-up: the first events of a fresh Blender (shader compiles, first draws) can be slower than
    # the double-click time; move and wait until event handling is steady before timing clicks
    for i in range(6): yield from c.inp.move(c.neutral())
    yield 1.5
    if hs is None: return
    d = yield from insert_case(c, 'straight open path')
    results['profile']['insert ms (undo step + split)'] = d['insert_ms']
    yield from insert_case(c, 'straight open path, zoomed in', zoom=0.4, t=0.55)
    yield from insert_case(c, 'straight open path, zoomed out', zoom=2.5, t=0.5, drag=(0, 20))
    yield from cancel_case(c, 'straight open path')
    # hover cost: cached projection (same view, same set)
    hs = c.hs()
    _, _, w = c.between(hs, t=0.5)
    p = c.scr(w)
    rf.ch_hover(p)
    t0 = time.perf_counter()
    for i in range(50): rf.ch_hover((p.x + (i % 5), p.y + 3))
    hover_ms = (time.perf_counter() - t0) * 1000 / 50
    results['profile']['curve hover ms (cached)'] = round(hover_ms, 3)
    record('curve hover is cheap per mouse move (cached projection, no mesh scan)', hover_ms < 3.0, {'ms': round(hover_ms, 3)})


def phase_shapes(rf, label, closed):
    c = Ctx(rf)
    c.tool('Strokes')
    c.select_all_edges()
    yield 0.2
    hs = c.hs()
    record(f'{label}: the path gets a curve ({"closed" if closed else "open"})', hs is not None and hs.path.closed == closed, {})
    if hs is None: return
    yield from insert_case(c, label)
    hs = c.hs()
    last = hs.segments() - 1
    if closed and hs.ctrl[last].kind == 'AUTO' and hs.ctrl[0].kind == 'AUTO':   # the wrap-around segment (last point -> first)
        yield from insert_case(c, f'{label}, wrap-around segment', s=c.hs().segments() - 1, t=0.5, drag=(15, 15))


def phase_strip(rf):
    c = Ctx(rf)
    c.tool('PolyStrips')
    c.select_all_edges(faces=True)
    yield 0.2
    hs = c.hs()
    record('PolyStrips: a face strip gets a curve (default on)', hs is not None and hs.path.kind == 'FACE_STRIP', {})
    if hs is None: return
    yield from insert_case(c, 'PolyStrips face strip', t=0.5, drag=(0, 25))
    # away from the curve, a double-click keeps its tool meaning (no insertion)
    n0 = len(c.hs().ctrl)
    yield from c.inp.move((30, 30))
    yield from c.inp.double_click()
    yield from c.wait_main()
    record('a double-click away from the curve inserts nothing', len(c.hs().ctrl) == n0 if c.hs() else False, {})


def phase_mirror(rf):
    c = Ctx(rf)
    c.tool('Strokes')
    c.select_all_edges()
    yield 0.2
    if c.hs() is None:
        record('Mirror X: the path gets a curve', False, {}); return
    yield from insert_case(c, 'Mirror X (real side)', t=0.5, drag=(-60, 0))
    xs = [rf.rftarget.xform.l2w_point(v.co).x for v in rf.rftarget.bme.verts]
    record('Mirror X: dragging an inserted point toward the plane keeps vertices on the real side', min(xs) >= -1e-4, {'min x': round(min(xs), 5)})


def phase_dense(rf):
    """10k-vertex target, one edge row selected: hover and insertion stay local (no mesh scan, no
    rebuild of the handle sets while hovering)."""
    c = Ctx(rf)
    c.tool('Strokes')
    T = rf.rftarget
    W = lambda v: Vector(T.xform.l2w_point(v.co)) / c.k
    rf.deselect_all()
    rf.select([T._wrap_bmedge(e) for e in T.bme.edges if all(abs(W(v).y - 0.06) < 1e-3 for v in e.verts)], supparts=False, only=False)
    rf.dirty()
    yield 0.2
    hs = c.hs()
    record('dense target: the selected row gets a curve', hs is not None, {'verts': len(T.bme.verts)})
    if hs is None: return
    builds = []
    orig = M('retopoflow.retopoflow.rfmesh.curve_handles').paths_from_selection
    mod = M('retopoflow.retopoflow.rfmesh.curve_handles')
    mod.paths_from_selection = lambda *a, **k: (builds.append(1), orig(*a, **k))[1]
    _, _, w = c.between(hs, t=0.5)
    p = c.scr(w)
    t0 = time.perf_counter()
    for i in range(40): rf.ch_hover((p.x + (i % 7) - 3, p.y + (i % 3)))
    hover_ms = (time.perf_counter() - t0) * 1000 / 40
    mod.paths_from_selection = orig
    d = yield from insert_case(c, 'dense target (10k verts), zoomed in', t=0.5, drag=(0, 20), zoom=0.4)
    results['profile']['dense hover ms'] = round(hover_ms, 3)
    results['profile']['dense insert ms (undo step + split)'] = d['insert_ms']
    record('dense target: hovering never rebuilds the handle sets; hover per move stays cheap',
           not builds and hover_ms < 3.0, {'rebuilds while hovering': len(builds), 'hover ms': round(hover_ms, 3), 'insert ms': d['insert_ms']})


def dense_build(bm):
    n = 99
    vs = [[bm.verts.new((-5 + 10 * i / n, -5 + 10 * j / n + 0.01, 0.02)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))


# ----------------------------------------------------------------------------- Patch wheel input

def phase_patch(rf):
    c = Ctx(rf)
    tool = next(t for t in rf.rftools if t.name == 'Patches')
    rf.select_rftool(tool)
    T = rf.rftarget
    loops = M('retopoflow.retopoflow.rfmesh.mesh_ops').boundary_loops([e for e in T.bme.edges if len(e.link_faces) == 1])
    outer = min(T.bme.verts, key=lambda v: v.co.x + v.co.y)
    edges = []
    for vs, closed in loops:
        if not closed or outer in vs: continue
        edges += [e for a, b in zip(vs, vs[1:] + vs[:1]) for e in a.link_edges if e.other_vert(a) is b]
    rf.deselect_all()
    rf.select([T._wrap_bmedge(e) for e in edges], supparts=False, only=False)
    rf.get_accel_visible(force=True)
    tool.update()
    yield 0.2
    inp = c.inp
    yield from inp.move((inp.region.width * 0.8, inp.region.height * 0.8))      # over the viewport, away from the hole
    p = tool.ps_params
    n = len(tool.ps_solutions)
    st0 = c.state()
    key = lambda: (p['solution'] % max(1, len(tool.ps_solutions)), p['offset'], p['flow'], p['smooth'])
    sol_faces = lambda: frozenset(frozenset(tuple(round(x, 4) for x in tool.ps_current().B.pos(i)) for i in f) for f in tool.ps_current().B.faces)
    record('Patches: the hole has several strategies to cycle', n >= 2, {'strategies': n})
    s0, f0 = key(), sol_faces()
    yield from inp.wheel(True, ('shift',)); yield 0.1
    s1, f1 = key(), sol_faces()
    yield from inp.wheel(False, ('shift',)); yield 0.1
    s2 = key()
    record('Shift + Wheel Up: next strategy, the preview updates; Shift + Wheel Down: previous', s1[0] == (s0[0] + 1) % n and f1 != f0 and s2 == s0,
           {'solution': [s0[0], s1[0], s2[0]]})
    for _ in range(n): yield from inp.wheel(True, ('shift',))
    yield 0.1
    record('Shift + Wheel repeated: cycles through all strategies and wraps around', key() == s0, {'after n steps': key()[0]})
    yield from inp.wheel(True, ('alt',)); yield 0.1
    s3 = key()
    record('Alt + Wheel does not cycle strategies (it moves the transition offset)', s3[0] == s0[0] and s3[1] == s0[1] + 1, {'solution': s3[0], 'offset': s3[1]})
    yield from inp.wheel(False, ('alt',)); yield 0.1
    yield from inp.wheel(True, ('ctrl',)); yield 0.1
    s4 = key()
    yield from inp.wheel(False, ('ctrl',)); yield 0.1
    yield from inp.wheel(True, ('ctrl', 'alt')); yield 0.1
    s5 = key()
    yield from inp.wheel(False, ('ctrl', 'alt')); yield 0.1
    record('Ctrl + Wheel (smoothing) and Ctrl + Alt + Wheel (flow) reach the tool; neither changes the strategy',
           s4[3] == 1 and s5[2] == 1 and s4[0] == s5[0] == s0[0] and key() == s0, {'smooth': s4[3], 'flow': s5[2]})
    sb = rf.substitute_keymaps(rf.statusbar_text() or '', wrap='', pre='', post=':', separator='/', onlyfirst=2)
    record('status bar: Shift Wheel is shown for Strategy, Alt Wheel for Transition', 'Shift+WheelUp: Strategy' in sb and 'Alt+WheelUp: Transition' in sb, {'text': sb[:200]})
    record('the wheel input never changed the mesh (preview only)', c.state() == st0, {})
    yield from inp.wheel(True, ('shift',)); yield 0.1
    chosen = tool.ps_current()
    yield from inp.key('RET'); yield 0.3
    made = len(rf.rftarget.bme.faces) - st0[2]
    record('Enter confirms the cycled strategy (its faces are created, valid)', chosen is not None and chosen.valid and made == len(chosen.B.faces), {'faces': made})
    yield from inp.key('Z', ('ctrl',)); yield 0.3
    record('Ctrl Z undoes the patch exactly', c.state() == st0, {})


# ----------------------------------------------------------------------------- driver

def session(make, body, *args):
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
    if '--debug' in ARGS:
        cls = type(rf)
        orig = cls.ch_handle_input
        def traced(self):
            jp = self.actions.just_pressed
            r = orig(self)
            if jp and ('MOUSE' in jp or 'Z' in jp or 'ESC' in jp) and 'MOVE' not in jp:
                h = getattr(self, '_ch_hover', None)
                print('TRACE', jp, 'hover', h[1] if h else None, 'ret', r, 'click', getattr(self, '_ch_click', None), 'fsm', self.fsm.state, 'tool', self.rftool._fsm.state, 'undo', self.undo_stack_actions()[:3])
            return r
        cls.ch_handle_input = traced
        A = type(rf.actions)._actions
        oupd = A.update
        def upd(context, event, *a, **k):
            r = oupd(context, event, *a, **k)
            if event.type not in ('TIMER', 'TIMER_REPORT', 'NONE', 'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'WINDOW_DEACTIVATE'):
                print('EVT', event.type, event.value, 'ctrl', event.ctrl, 'just', A.just_pressed, 'fsm', rf.fsm.state)
            return r
        A.update = upd
        opr = A.pressed
        import traceback as _tb
        def pr(actions, *a, **k):
            jp = A.just_pressed
            r = opr(actions, *a, **k)
            if r and jp and 'Z' in jp:
                print('PRESSED', jp, actions, ' <- '.join(f'{f.name}:{f.lineno}' for f in _tb.extract_stack(limit=5)[:-1]))
            return r
        A.pressed = pr
        oui = rf._cc_ui_update
        def uu(*a, **k):
            jp = A.just_pressed
            r = oui(*a, **k)
            if jp and 'Z' in jp: print('UIUPD', jp, r, rf.document._under_mouse)
            return r
        rf._cc_ui_update = uu
    # an alert raised while loading (in a new scene: the "unsaved Blender file" warning) or the welcome window of a fresh options
    # file (the `welcome` option only applies from the next session) sits over the viewport: close it, so the
    # simulated events reach the view like a user's after dismissing it
    for e in list(rf.document.body.children):
        if 'alertdialog' in str(e) or 'id="helpsystem"' in str(e):     # (+ the first session's welcome window)
            results['meta'].setdefault('alerts closed', []).append(str(e)[:80])
            rf.document.body.delete_child(e)
    yield 0.2
    try:
        yield from body(rf, *args)
    except Exception:
        results['errors'].append(f'{body.__name__}: ' + traceback.format_exc())
    rf.done(cancel=True)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2
    yield 0.3


def hole_build(bm):
    n, s, x0 = 10, 0.5, -2.5
    vs = [[bm.verts.new((x0 + i * s, x0 + j * s, 0.01)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if not (3 <= i < 7 and 3 <= j < 7): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    for v in [v for v in bm.verts if not v.link_edges]: bm.verts.remove(v)


def driver():
    if '--only' in ARGS:
        only = ARGS[ARGS.index('--only') + 1]
        if only == 'straight': yield from session(lambda: base_scene(wire(STRAIGHT, False)), phase_curves)
        if only == 'sine': yield from session(lambda: base_scene(wire(SINE, False)), phase_shapes, 'curved open path', False)
        return
    yield from session(lambda: base_scene(wire(STRAIGHT, False)), phase_curves)
    yield from session(lambda: base_scene(wire(SINE, False)), phase_shapes, 'curved open path', False)
    yield from session(lambda: base_scene(wire(CIRCLE, True)), phase_shapes, 'closed circle', True)
    yield from session(lambda: base_scene(wire(OVAL, True)), phase_shapes, 'oval', True)
    yield from session(lambda: base_scene(wire(IRREGULAR, True)), phase_shapes, 'irregular closed loop', True)
    yield from session(lambda: base_scene(strip_build), phase_strip)
    yield from session(lambda: base_scene(wire([(0.5 + 0.4 * k, 1.0 + 0.6 * math.sin(0.6 * k)) for k in range(14)], False), mirror=True, loc=(3, 0, 0)), phase_mirror)
    yield from session(lambda: base_scene(hole_build, dist=9.0), phase_patch)
    yield from session(lambda: base_scene(dense_build), phase_dense)


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            if not bpy.app.use_event_simulate:
                raise RuntimeError('run with --enable-event-simulate')
            import retopoflow
            retopoflow.register()
            opts = M('retopoflow.config.options').options
            opts['source filter mode'] = 'ALL'
            opts['welcome'] = False
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('IE_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
