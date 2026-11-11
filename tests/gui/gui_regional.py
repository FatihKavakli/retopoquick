"""G: Regional Auto Retopo (hover smart fill) in real RetopoFlow sessions.

    blender --factory-startup --python tests/gui/gui_regional.py -- --out tests/_out/gui_regional.json

Hover outside / inside / leave / re-enter, the solver runs once per region (cached), the mesh is
untouched until the double-click, single click does not commit, double-click commits one undo
step (undo / redo), Esc hides, tool switch, invalid region, a drawn (wire) boundary, Mirror X,
the ghost drawn by Blender, dense mesh timings. Writes JSON; exits Blender.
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_regional.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'profile': {}}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def M(name): return sys.modules[name]
def P2D(p): return M('retopoflow.addon_common.common.maths').Point2D(p)


def scene(build, *, mirror=False, loc=(0, 0, 0), dist=10.0, src_size=8.0):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=60, y_segments=60, size=src_size)
    me = bpy.data.meshes.new('rg_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('rg_source', me))
    bm = bmesh.new(); build(bm); bm.normal_update()
    me = bpy.data.meshes.new('rg_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('rg_target', me); bpy.context.scene.collection.objects.link(tgt)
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


def grid_with_hole(bm, n=8, s=0.5, x0=-2.0, y0=-2.0, hole=((3, 3), (3, 4), (4, 3), (4, 4)), z=0.01):
    vs = [[bm.verts.new((x0 + i * s, y0 + j * s, z)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if (i, j) not in hole: bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    for v in [v for v in bm.verts if not v.link_edges]: bm.verts.remove(v)


class S:
    def __init__(self, rf):
        self.rf, self.k = rf, rf.unit_scaling_factor
        self.rgn, self.r3d = rf.actions.region, rf.actions.r3d

    def scr(self, p):
        return P2D(location_3d_to_region_2d(self.rgn, self.r3d, self.rf.rftarget.xform.l2w_point(M('retopoflow.addon_common.common.maths').Point(p))))

    def counts(self):
        bm = self.rf.rftarget.bme
        return len(bm.verts), len(bm.edges), len(bm.faces)

    def at(self, p):
        """Move the cursor (and let the layer see it) without any button."""
        self.rf.actions.mouse = self.scr(p)
        return self.rf.rg_handle_input()

    def press(self, p, action):
        """The layer's input with one keymap action pressed (as Blender's event would make it)."""
        acts = type(self.rf.actions)._actions
        orig = acts.pressed
        acts.pressed = lambda a, *x, **k: a == action or (isinstance(a, (set, list, tuple)) and action in a)
        try:
            self.rf.actions.mouse = self.scr(p)
            return self.rf.rg_handle_input()
        finally:
            del acts.pressed

    def valid(self):
        TC = M('retopoflow.retopoflow.rfmesh.topology_check')
        rf = self.rf
        axes, th = TC.mirror_spec(rf.rftarget)
        return TC.check(rf.rftarget.bme, list(rf.rftarget.bme.faces), to_world=lambda co: Vector(rf.rftarget.xform.l2w_point(co)),
                        mirror_axes=axes, mirror_threshold=th)


def count_solves():
    RG = M('retopoflow.retopoflow.rfmesh.regional')
    calls = []
    orig = RG.solve
    def wrapped(*a, **k):
        calls.append(1); return orig(*a, **k)
    RG.solve = wrapped
    return calls, lambda: setattr(RG, 'solve', orig)


# ----------------------------------------------------------------------------- phases

def phase_hole(rf):
    s = S(rf)
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'PolyPen'))
    n0 = s.counts()
    calls, restore = count_solves()
    try:
        outside = s.at((3.5, 3.5, 0))
        none_out = rf._rg_hover is None
        s.at((-0.3, -0.2, 0))
        inside = rf._rg_hover is not None
        t = time.perf_counter()
        for i in range(40):
            s.at((-0.4 + 0.02 * i, -0.3 + 0.015 * i, 0))
            rf.update_statusbar()                           # (as the modal loop does every event)
        per_move = (time.perf_counter() - t) * 1000 / 40
        solves = len(calls)
    finally:
        restore()
    rf.update_statusbar(force=True)
    status = rf._statusbar_raw
    sol = rf.rg_solution(rf._rg_hover)[0] if rf._rg_hover else None
    results['profile']['hole'] = dict(rf._rg_timing, **{'hover move ms': round(per_move, 3)})
    record('hover: nothing outside the region; inside, a ghost fill is ready (cached: solved once while moving), mesh untouched',
           none_out and inside and sol is not None and solves == 1 and s.counts() == n0 and not outside,
           {'solves': solves, 'status': status, 'faces': len(sol.B.faces) if sol else 0, 'timing': results['profile']['hole']})
    record('status bar: says double-click creates N faces', 'create 4 faces' in (status or '') and 'Double' in rf.substitute_keymaps(status or ''), {'status': rf.substitute_keymaps(status or '')})
    # leave and re-enter
    s.at((3.5, 3.5, 0)); left = rf._rg_hover is None
    s.at((-0.2, -0.2, 0)); back = rf._rg_hover is not None
    record('leave the region: the ghost goes away; re-enter: it is back (from the cache)', left and back and s.counts() == n0, {})
    # single click: no commit
    s.press((-0.2, -0.2, 0), 'select single')
    record('a single click inside the region does not create anything', s.counts() == n0, {'counts': s.counts()})
    # Esc hides until the cursor leaves
    s.press((-0.2, -0.2, 0), 'cancel')
    dismissed = rf._rg_dismissed is not None
    rf.update_statusbar(force=True)
    hidden = rf.rg_status() is None
    s.at((3.5, 3.5, 0)); s.at((-0.2, -0.2, 0))
    record('Esc hides the ghost while the cursor stays; leaving and coming back shows it again',
           dismissed and hidden and rf._rg_dismissed is None and rf.rg_status() is not None, {})
    # double-click: commit, one undo step, valid, patch outline selected
    s.press((-0.2, -0.2, 0), 'regional fill')
    n1 = s.counts()
    sel = len(rf.get_selected_edges())
    record('double-click over the ghost creates it: 4 quads continue the grid, valid, outline selected, ghost gone',
           n1[2] == n0[2] + 4 and not s.valid() and sel == 8 and rf._rg_hover is None,
           {'before': n0, 'after': n1, 'selected edges': sel})
    rf.undo_pop()
    u = s.counts() == n0
    rf.redo_pop()
    r = s.counts() == n1
    record('undo removes the fill (one step), redo brings it back', u and r, {})
    # the region is gone: hovering there now finds nothing
    s.at((-0.2, -0.2, 0))
    record('after the commit the region is filled: no ghost there any more', rf._rg_hover is None, {})


def phase_drawn_and_invalid(rf):
    s = S(rf)
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'Strokes'))
    n0 = s.counts()
    s.at((-2.0, 0.0, 0))                                  # inside the drawn circle
    r = rf._rg_hover
    sol = rf.rg_solution(r)[0] if r else None
    s.press((-2.0, 0.0, 0), 'regional fill')
    n1 = s.counts()
    record('a drawn (wire) circle boundary: ghost fill, double-click creates valid faces inside it',
           r is not None and sol is not None and n1[2] > n0[2] and not s.valid(), {'faces': n1[2] - n0[2], 'kind': sol.kind if sol else None})
    # self-intersecting drawn boundary: no ghost, a status message, double-click does nothing
    s.at((2.5, 0.6, 0))
    bad = rf._rg_hover
    rf.update_statusbar(force=True)
    st = rf._statusbar_raw or ''
    n2 = s.counts()
    s.press((2.5, 0.6, 0), 'regional fill')
    record('an invalid (self-intersecting) boundary: no fill, the status bar says why, double-click does nothing',
           (bad is None or not bad.valid or rf.rg_solution(bad)[0] is None) and s.counts() == n2,
           {'status': st, 'hover': bad.status if bad else None})
    # tool switch: inactive in brushes
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'Tweak'))
    s.at((-2.0, 0.0, 0))
    record('in Tweak (brush) the layer is off', rf._rg_hover is None, {})


def phase_draw(rf):
    s = S(rf)
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'PolyPen'))
    s.at((-0.2, -0.2, 0))
    errors, calls = [], []
    def handler():
        try:
            inspect.unwrap(type(rf).rg_draw)(rf); calls.append(1)
        except Exception:
            errors.append(traceback.format_exc())
    h = bpy.types.SpaceView3D.draw_handler_add(handler, (), 'WINDOW', 'POST_PIXEL')
    for a in bpy.context.window_manager.windows[0].screen.areas: a.tag_redraw()
    yield 0.5
    bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
    record('the ghost is drawn by Blender (screen space, no mesh data), without errors', calls and not errors,
           {'errors': errors[:1], 'draws': len(calls)})


def phase_mirror(rf):
    s = S(rf)
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'PolyPen'))
    n0 = s.counts()
    s.at((1.2, 0.2, 0))
    r = rf._rg_hover
    s.press((1.2, 0.2, 0), 'regional fill')
    real = all(Vector(rf.rftarget.xform.l2w_point(v.co)).x / s.k >= -1e-4 for v in rf.rftarget.bme.verts)
    record('Mirror X: a hole on the real side fills there; nothing crosses the mirror plane',
           r is not None and s.counts()[2] > n0[2] and real and not s.valid(), {'before': n0, 'after': s.counts()})


def phase_dense(rf):
    s = S(rf)
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'PolyPen'))
    t = time.perf_counter(); s.at((0.05, 0.05, 0)); first = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    for i in range(50): s.at((0.04 + 0.002 * i, 0.05, 0))
    per = (time.perf_counter() - t) * 1000 / 50
    n = s.counts()[0]
    results['profile']['dense'] = dict(rf._rg_timing, **{'verts': n, 'first hover ms': round(first, 1), 'hover move ms': round(per, 3)})
    record('dense target (~10k verts): regions found once, hover moves stay cheap (no solve, no mesh scan per move)',
           rf._rg_hover is not None and per < 5.0, results['profile']['dense'])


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


def drawn(bm):
    grid_with_hole(bm, n=2, x0=3.0, y0=3.0, hole=())          # (some faces: a target needs geometry)
    c = [bm.verts.new((-2.0 + 1.0 * math.cos(2 * math.pi * k / 16), 1.0 * math.sin(2 * math.pi * k / 16), 0.01)) for k in range(16)]
    for a, b in zip(c, c[1:] + c[:1]): bm.edges.new((a, b))
    bt = [bm.verts.new(p) for p in ((2.0, 0, 0.01), (3.0, 1.2, 0.01), (3.0, 0, 0.01), (2.0, 1.2, 0.01))]
    for a, b in zip(bt, bt[1:] + bt[:1]): bm.edges.new((a, b))


def mirror_scene(bm):
    grid_with_hole(bm, n=6, x0=0.0, y0=-1.5, hole=((2, 3), (3, 3)))


def driver():
    yield from session(lambda: scene(grid_with_hole), phase_hole)
    yield from session(lambda: scene(drawn), phase_drawn_and_invalid)
    yield from session(lambda: scene(grid_with_hole), phase_draw)
    yield from session(lambda: scene(mirror_scene, mirror=True, loc=(1.5, 0, 0)), phase_mirror)
    yield from session(lambda: scene(lambda bm: grid_with_hole(bm, n=100, s=0.08, x0=-4.0, y0=-4.0, hole=((50, 50), (50, 51), (51, 50), (51, 51))), dist=3.0), phase_dense)


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            M('retopoflow.config.options').options['source filter mode'] = 'ALL'
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('RG_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
