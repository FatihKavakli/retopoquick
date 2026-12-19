"""G: Patch revision (controlled patch) in real RetopoFlow sessions.

    blender --factory-startup --python tests/gui/gui_patch_controls.py -- --out tests/_out/gui_patch_controls.json

Through the tool's own key handling (keymap actions injected as Blender's events would make them):
Wheel density (rings), Shift Wheel strategy, Ctrl Alt Wheel flow, Ctrl Wheel smoothing, Alt Wheel
transition; corner drag along the boundary (and Esc); the preview never changes the mesh; confirm
(valid, outline selected, one undo step, undo / redo); cancel another patch; tool switch leaves no
ghost; curved surface; Mirror X; status bar text; drawing by Blender. Writes JSON; exits.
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_patch_controls.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'profile': {}}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def M(name): return sys.modules[name]
def P2D(p): return M('retopoquick.lib.maths').Point2D(p)


def scene(build, *, mirror=False, loc=(0, 0, 0), dist=9.0, curved=False):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=80, y_segments=80, size=8.0)
    if curved:
        for v in bm.verts: v.co.z = 0.12 * (v.co.x ** 2 + v.co.y ** 2) ** 0.5 * math.sin(v.co.x)    # uneven bowl / ridge
    me = bpy.data.meshes.new('pc_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('pc_source', me))
    bm = bmesh.new(); build(bm, curved); bm.normal_update()
    me = bpy.data.meshes.new('pc_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('pc_target', me); bpy.context.scene.collection.objects.link(tgt)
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


def grid(bm, curved, *, n=10, s=0.5, x0=-2.5, y0=-2.5, holes=()):
    z = (lambda x, y: 0.12 * (x * x + y * y) ** 0.5 * math.sin(x) + 0.01) if curved else (lambda x, y: 0.01)
    vs = [[bm.verts.new((x0 + i * s, y0 + j * s, z(x0 + i * s, y0 + j * s))) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if (i, j) not in holes: bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    for v in [v for v in bm.verts if not v.link_edges]: bm.verts.remove(v)


HOLE_4x4 = {(i, j) for i in range(3, 7) for j in range(3, 7)}           # 16 boundary edges: rings / flow


class S:
    def __init__(self, rf):
        self.rf = rf
        self.tool = next(t for t in rf.rftools if t.name == 'Patches')
        rf.select_rftool(self.tool)

    def state(self):
        bm = self.rf.rftarget.bme
        return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(tuple(round(c, 6) for c in v.co) for v in bm.verts))

    def select_hole(self):
        rf = self.rf
        T = rf.rftarget
        outer = min(T.bme.verts, key=lambda v: v.co.x + v.co.y)
        loops = M('retopoquick.geometry.mesh_ops').boundary_loops([e for e in T.bme.edges if len(e.link_faces) == 1])
        edges = []
        for vs, closed in loops:
            if not closed or outer in vs: continue
            edges += [e for a, b in zip(vs, vs[1:] + vs[:1]) for e in a.link_edges if e.other_vert(a) is b]
        rf.deselect_all()
        rf.select([T._wrap_bmedge(e) for e in edges], supparts=False, only=False)
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        self.tool.update()
        return edges

    def key(self, action):
        """One keymap action pressed, through the tool's own main state (as the modal loop calls it)."""
        acts = type(self.rf.actions)._actions
        acts.pressed = lambda a, *x, **k: a == action or (isinstance(a, (set, list, tuple)) and action in a)
        try:
            return inspect.unwrap(type(self.tool).main)(self.tool)
        finally:
            del acts.pressed

    def sol_key(self):
        sol = self.tool.ps_current()
        if sol is None: return None
        return frozenset(frozenset(tuple(round(c, 4) for c in sol.B.pos(i)) for i in f) for f in sol.B.faces)

    def valid(self):
        TC = M('retopoquick.geometry.topology_check')
        rf = self.rf
        axes, th = TC.mirror_spec(rf.rftarget)
        return TC.check(rf.rftarget.bme, list(rf.rftarget.bme.faces), to_world=lambda co: Vector(rf.rftarget.xform.l2w_point(co)),
                        mirror_axes=axes, mirror_threshold=th)


# ----------------------------------------------------------------------------- phases

def phase_controls(rf):
    s = S(rf)
    tool = s.tool
    s.select_hole()
    st0 = s.state()
    sol = tool.ps_current()
    base = (s.sol_key(), len(sol.B.faces) if sol else 0)
    record('preview: a hole selection gets a valid ghost patch; the mesh is unchanged', sol is not None and sol.valid and s.state() == st0,
           {'solution': sol.describe() if sol else tool.ps_message})
    # Wheel: density (rings inside the fixed boundary)
    t = time.perf_counter(); s.key('increase count'); ms = (time.perf_counter() - t) * 1000
    r1 = tool.ps_current()
    s.key('increase count')
    r2 = tool.ps_current()
    results['profile']['density step ms'] = round(ms, 1)
    record('Wheel: density adds rings of quads inside the hole (more faces each step), valid, mesh unchanged',
           r1 and r2 and r1.valid and r2.valid and len(r2.B.faces) > len(r1.B.faces) > 0 and tool.ps_params['rings'] == 2 and s.state() == st0,
           {'faces': [base[1], len(r1.B.faces) if r1 else 0, len(r2.B.faces) if r2 else 0], 'ms': round(ms, 1)})
    s.key('decrease count'); s.key('decrease count')
    record('Wheel back: density returns to the automatic fill', tool.ps_params['rings'] == 0 and s.sol_key() == base[0], {})
    # Ctrl Alt Wheel: flow
    s.key('patch flow next')
    f1 = s.sol_key()
    record('Ctrl Alt Wheel: rotates the flow (a different, valid fill), mesh unchanged',
           tool.ps_params['flow'] == 1 and f1 != base[0] and tool.ps_current().valid and s.state() == st0,
           {'solution': tool.ps_current().describe()})
    s.key('patch flow prev')
    # Ctrl Wheel: smoothing (local: only generated vertices move; boundary fixed)
    tool.ps_params['solution'] = 0
    tool.ps_params['rings'] = 1; tool._ps_solve()                  # (rings: generated vertices that smoothing can move)
    def pts():
        pv = tool.ps_current().preview()
        return [(tuple(round(c, 5) for c in p), n) for p, n in zip(pv['points'], pv['new'])]
    p0 = pts()
    s.key('patch smooth more'); s.key('patch smooth more')
    sm = tool.ps_current()
    p1 = pts()
    fixed = [a for a, n in p0 if not n] == [a for a, n in p1 if not n]
    moved = sum(1 for (a, n), (b, _) in zip(p0, p1) if n and a != b)
    record('Ctrl Wheel: smoothing moves generated vertices only; the boundary points stay exactly',
           tool.ps_params['smooth'] == 2 and sm.valid and fixed and moved > 0 and s.state() == st0,
           {'smooth': tool.ps_params['smooth'], 'generated moved': moved, 'boundary fixed': fixed})
    tool.ps_params['rings'] = 0
    s.key('patch smooth less'); s.key('patch smooth less')
    # Shift Wheel: strategy; Alt Wheel: transition
    n = len(tool.ps_solutions)
    s.key('strategy next')
    record('Shift Wheel: next strategy (preview only)', n < 2 or tool.ps_params['solution'] == 1, {'solutions': n})
    s.key('strategy prev')
    s.key('increase width')
    record('Alt Wheel: moves the transition (offset), preview only', tool.ps_params['offset'] == 1 and s.state() == st0, {})
    s.key('decrease width')
    # status bar: keys and the current solution, no viewport text
    rf.update_statusbar(force=True)
    st = rf.substitute_keymaps(rf._statusbar_raw or '')
    record('status bar: the Patch keys and the current solution (no solution text drawn in the viewport)',
           st.startswith('Patch:') and 'Density' in st and 'Flow' in st and ('grid' in st or 'inset' in st), {'status': st[:220]})

    # corner drag: move a corner to the next boundary vertex, preview re-solves, Esc restores
    tool.ps_params.update(solution=0, rings=0, flow=0, smooth=0, offset=0)
    tool.update()
    handles = tool.ps_corner_handles()
    b, i, p = handles[0]
    hit = tool.ps_corner_at(P2D((p.x + 10, p.y)))
    k0 = s.sol_key()
    corners0 = sorted(b.corners)
    tool._ps_hot_corner = hit
    inspect.unwrap(type(tool).corner_drag_enter)(tool)
    j = (i + 1) % len(b.verts)
    q = rf.Point_to_Point2D(M('retopoquick.lib.maths').Point(b.pos[j]))
    moved = tool.ps_corner_drag_to(q)
    k1 = s.sol_key()
    nb = tool.ps_input.boundaries[0]
    record('corner drag: 10 px off grabs the corner; dragged to the next boundary vertex, the corners and the fill change, mesh unchanged',
           hit is not None and moved and sorted(nb.corners) != corners0 and k1 != k0 and s.state() == st0,
           {'corners before': corners0, 'after': sorted(nb.corners)})
    acts = type(rf.actions)._actions
    acts.pressed = lambda a, *x, **k: a == 'cancel'
    try:
        inspect.unwrap(type(tool).corner_drag_main)(tool)
    finally:
        del acts.pressed
    record('corner drag Esc: the automatic corners and the fill come back', sorted(tool.ps_input.boundaries[0].corners) == corners0 and s.sol_key() == k0, {})

    # confirm: valid, outline selected, one undo step
    tool.ps_params['rings'] = 1
    tool._ps_solve()
    nf = len(tool.ps_current().B.faces)
    s.key('fill')
    st1 = s.state()
    sel_e, sel_f = len(rf.get_selected_edges()), len(rf.get_selected_faces())
    record('confirm (Enter / F): the patch is created, valid; only its outer edges are selected; no ghost left',
           st1[2] == st0[2] + nf and not s.valid() and sel_e == 16 and sel_f == 0 and not tool.ps_solutions,
           {'faces added': st1[2] - st0[2], 'selected edges': sel_e, 'selected faces': sel_f})
    rf.undo_pop()
    u = s.state() == st0
    rf.redo_pop()
    record('undo restores the exact state, redo re-creates the patch', u and s.state() == st1, {})


def bridge(bm, curved):
    """Two quad strips facing each other, 6 edges below and 4 above: a bridge with 3-to-1 poles."""
    for n, y0 in ((6, -1.5), (4, 1.0)):
        row = [[bm.verts.new((-1.5 + i * 3.0 / n, y0 + j * 0.5, 0.01)) for i in range(n + 1)] for j in range(2)]
        for i in range(n): bm.faces.new((row[0][i], row[0][i + 1], row[1][i + 1], row[1][i]))


def phase_pole_drag(rf):
    s = S(rf)
    tool = s.tool
    T = rf.rftarget
    edges = [e for e in T.bme.edges if len(e.link_faces) == 1 and all(abs(v.co.y - (-1.0)) < 1e-4 or abs(v.co.y - 1.0) < 1e-4 for v in e.verts)
             and abs(e.verts[0].co.y - e.verts[1].co.y) < 1e-4]
    rf.deselect_all()
    rf.select([T._wrap_bmedge(e) for e in edges], supparts=False, only=False)
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    tool.ps_params['segments'] = 4
    tool.update()
    st0 = s.state()
    poles = tool.ps_pole_points()
    sol = tool.ps_current()
    record('pole drag: the 6 / 4 bridge preview has poles', bool(poles) and sol is not None and sol.valid,
           {'edges': len(edges), 'solution': sol.name if sol else None, 'poles': len(poles)})
    if not poles: return
    p = rf.Point_to_Point2D(M('retopoquick.lib.maths').Point(poles[0]))
    hit = tool.ps_pole_at(P2D((p.x + 8, p.y)))
    off0, k0 = tool.ps_params['offset'], s.sol_key()
    tool._ps_hot_pole = hit
    inspect.unwrap(type(tool).pole_drag_enter)(tool)
    variants = tool._ps_pole_drag['variants']
    target = next(((off, pts) for off, pts in variants if off != off0), None)
    moved = target is not None and tool.ps_pole_drag_to(rf.Point_to_Point2D(M('retopoquick.lib.maths').Point(target[1][0])))
    record('pole drag: 8 px off grabs the pole; dragged onto another pole spot, the transition (offset) and the fill change, mesh unchanged',
           hit is not None and moved and tool.ps_params['offset'] != off0 and s.sol_key() != k0 and s.state() == st0,
           {'variants': len(variants), 'offset': tool.ps_params['offset']})
    acts = type(rf.actions)._actions
    acts.pressed = lambda a, *x, **k: a == 'cancel'
    try:
        inspect.unwrap(type(tool).pole_drag_main)(tool)
    finally:
        del acts.pressed
    record('pole drag Esc: the offset and the fill come back', tool.ps_params['offset'] == off0 and s.sol_key() == k0, {})


def phase_cancel_and_switch(rf):
    s = S(rf)
    tool = s.tool
    s.select_hole()
    st0 = s.state()
    ok_preview = tool.ps_current() is not None
    tool.ps_params['rings'] = 2; tool._ps_solve()
    rf.deselect_all()
    tool.update()
    gone = tool.ps_current() is None
    rf.select_rftool(next(t for t in rf.rftools if t.name == 'PolyPen'))
    record('cancel: deselecting drops the preview, switching tools leaves no ghost and the mesh exactly as it was',
           ok_preview and gone and s.state() == st0 and not s.valid(), {})


def phase_curved(rf):
    s = S(rf)
    tool = s.tool
    s.select_hole()
    tool.ps_params['rings'] = 1; tool._ps_solve()
    sol = tool.ps_current()
    proj = lambda p: rf.nearest_sources_Point(M('retopoquick.lib.maths').Point(p))[0]
    dev = max((Vector(p) - Vector(proj(p))).length for p, new in zip(sol.preview()['points'], sol.preview()['new']) if new) / rf.unit_scaling_factor if sol else None
    s.key('fill')
    record('curved surface: the generated vertices lie on the source, the patch is valid',
           sol is not None and sol.valid and dev is not None and dev < 0.02 and not s.valid(), {'max deviation': dev})


def phase_mirror(rf):
    s = S(rf)
    tool = s.tool
    s.select_hole()
    sol = tool.ps_current()
    s.key('fill')
    real = all(Vector(rf.rftarget.xform.l2w_point(v.co)).x >= -1e-6 for v in rf.rftarget.bme.verts)
    record('Mirror X: the patch stays on the real side, valid, nothing crosses the plane', sol is not None and real and not s.valid(),
           {'solution': sol.describe() if sol else tool.ps_message})


def phase_draw(rf):
    s = S(rf)
    tool = s.tool
    s.select_hole()
    errors, calls = [], []
    def handler():
        try:
            inspect.unwrap(type(tool).draw_postpixel)(tool); calls.append(1)
        except Exception:
            errors.append(traceback.format_exc())
    h = bpy.types.SpaceView3D.draw_handler_add(handler, (), 'WINDOW', 'POST_PIXEL')
    for a in bpy.context.window_manager.windows[0].screen.areas: a.tag_redraw()
    yield 0.5
    bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
    record('the ghost patch, the corner handles and the flow side are drawn by Blender without errors', calls and not errors,
           {'errors': errors[:1]})


def session(make, body):
    make()
    yield 0.3
    win, area, region = view3d()
    from tests.gui import native_session          # (phase 3c: the native tool context, no session)
    rf = native_session.start()
    if rf is None: raise RuntimeError('the native tool context did not start')
    yield 0.5
    try:
        r = body(rf)
        if hasattr(r, '__next__'): yield from r
    except Exception:
        results['errors'].append(f'{body.__name__}: ' + traceback.format_exc())
    native_session.end(rf)
    yield 0.3


def driver():
    hole = lambda bm, curved: grid(bm, curved, holes=HOLE_4x4)
    yield from session(lambda: scene(hole), phase_controls)
    yield from session(lambda: scene(bridge), phase_pole_drag)
    yield from session(lambda: scene(hole), phase_cancel_and_switch)
    yield from session(lambda: scene(hole, curved=True), phase_curved)
    yield from session(lambda: scene(lambda bm, c: grid(bm, c, x0=0.0, holes={(i, j) for i in range(2, 6) for j in range(3, 7)}), mirror=True, loc=(2.5, 0, 0)), phase_mirror)
    yield from session(lambda: scene(hole), phase_draw)


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            M('retopoquick.config.options').options['source filter mode'] = 'ALL'
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('PC_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
