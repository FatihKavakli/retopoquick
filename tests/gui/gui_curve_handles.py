"""G: shared curve handles inside RetopoFlow (M19).

    blender --factory-startup --python tests/gui/gui_curve_handles.py -- --out tests/_out/gui_curve_handles.json

The real RF layer (rf/rf_curvehandles.py): handle sets from the selection in Strokes / PolyStrips,
hover, drag (state enter / drag / release / cancel), handle type, insert, remove, face strip
width, patch, visibility, tool switching, stale sets after undo, Mirror X clipping, a scaled
target, timing on a dense target. Writes JSON; exits Blender.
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_curve_handles.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'profile': {}}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def scene(n=10, z=0.02, scale=(1, 1, 1), mirror=False, x0=None, dist=16.0):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=60, y_segments=60, size=15)
    me = bpy.data.meshes.new('ch_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('ch_source', me))
    bm = bmesh.new()
    off = -n / 2 if x0 is None else x0
    vs = [[bm.verts.new((off + i, -n / 2 + j, z)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    me = bpy.data.meshes.new('ch_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('ch_target', me); bpy.context.scene.collection.objects.link(tgt)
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
    r3d.view_location = (0, 0, 0) if x0 is None else (n / 2, 0, 0); r3d.view_distance = dist


class S:
    def __init__(self, rf):
        self.rf = rf
        self.k = rf.unit_scaling_factor
        self.opts = sys.modules['retopoquick.config.options'].options

    def tool(self, name):
        self.rf.select_rftool(next(t for t in self.rf.rftools if t.name == name))

    def W(self, v):
        return Vector(self.rf.rftarget.xform.l2w_point(v.co)) / self.k

    def scr(self, p):
        return Vector(location_3d_to_region_2d(self.rf.actions.region, self.rf.actions.r3d, Vector(p) * self.k))

    def select(self, pred_e=None, pred_f=None):
        rf, T = self.rf, self.rf.rftarget
        rf.deselect_all()
        if pred_f: rf.select([T._wrap_bmface(f) for f in T.bme.faces if pred_f(f)], supparts=True, only=False)
        if pred_e: rf.select([T._wrap_bmedge(e) for e in T.bme.edges if pred_e(e)], supparts=False, only=False)
        rf.dirty()

    def state(self):
        bm = self.rf.rftarget.bme
        return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(tuple(round(c, 5) for c in v.co) for v in bm.verts))

    def drag(self, hs, k, to_world_point, cancel=False, kind='point', side=None):
        rf = self.rf
        rf._ch_drag = (hs, kind, k, side)
        inspect.unwrap(type(rf).ch_drag_enter)(rf)
        t = time.perf_counter()
        rf.ch_drag_to(self.scr(to_world_point))
        ms = (time.perf_counter() - t) * 1000
        problems = None
        if cancel: rf.ch_drag_cancel()
        else: problems = rf.ch_drag_finish()
        inspect.unwrap(type(rf).ch_drag_exit)(rf)
        rf.dirty()
        return ms, problems


def phase_main(rf):
    s = S(rf)
    s.tool('Strokes')
    on_row = lambda e: all(abs(s.W(v).y) < 1e-4 for v in e.verts)
    s.select(pred_e=on_row)
    record('Strokes: curve handles are off by default (clean strokes); Alt C turns them on', rf.ch_sets() == [] and not rf.ch_visible())
    rf.ch_toggle()
    before = s.state()
    t = time.perf_counter(); sets = rf.ch_sets(); build_ms = (time.perf_counter() - t) * 1000
    record('Strokes: an edge path selection gets one curve with handles; creating it moves nothing',
           len(sets) == 1 and sets[0].path.kind == 'EDGES' and len(sets[0].ctrl) >= 3 and s.state() == before,
           {'sets': len(sets), 'controls': len(sets[0].ctrl) if sets else 0, 'build ms': round(build_ms, 2)})
    hs = sets[0]
    k = len(hs.ctrl) // 2
    c = hs.ctrl[k].pos / s.k
    hov = rf.ch_hover(s.scr(c))
    record('hover: the control point under the cursor is found (screen space); empty space finds nothing',
           hov is not None and hov[1] == 'point' and hov[2] == k and rf.ch_hover(s.scr(c + Vector((0, 3, 0)))) is None)
    # zoom: the hit area stays the same in pixels (12 px off the dot still grabs it, zoomed in and out)
    r3d = rf.actions.r3d
    d0 = r3d.view_distance
    zoom_hits = {}
    for dist in (d0 * 0.4, d0 * 2.5):
        r3d.view_distance = dist
        bpy.context.view_layer.update()
        p = s.scr(c)
        h = rf.ch_hover(p + Vector((12, 0)))
        zoom_hits[round(dist, 1)] = h is not None and h[1] == 'point' and h[2] == k
    r3d.view_distance = d0
    record('hover: 12 px off a control point still grabs it, zoomed in and out (screen-space hit area)', all(zoom_hits.values()), zoom_hits)
    # drag a control point 1 unit up: the path follows locally, offset to the source kept, topology same
    i = hs.ctrl[k].index
    pv = hs.path.followers[i][0]
    z0 = {v.index: s.W(v).z for v in rf.rftarget.bme.verts}
    ms, problems = s.drag(hs, k, c + Vector((0, 0.4, 0)))
    bm = rf.rftarget.bme
    moved = [v for v in bm.verts if abs(s.W(v).y - before[3][v.index][1] / 1) > 1e-4 and abs(round(s.W(v).y, 4)) > 1e-4]
    after = s.state()
    top_ok = after[:3] == before[:3]
    zs = max(abs(s.W(v).z - z0[v.index]) for v in bm.verts)
    rows = {round(before[3][v.index][1], 3) for v in bm.verts if (Vector(after[3][v.index]) - Vector(before[3][v.index])).length > 1e-6}
    record('drag a point: only the path moves (topology same, source offset kept, no fold)',
           not problems and top_ok and zs < 1e-4 and rows == {0.0},
           {'drag ms': round(ms, 2), 'rows moved': sorted(rows), 'z change': round(zs, 6), 'problems': problems})
    after_drag = s.state()
    rf.undo_pop(); undone = s.state() == before
    rf.redo_pop(); redone = s.state() == after_drag
    record('the drag is one undo step: undo restores, redo reapplies', undone and redone)
    rf.undo_pop()
    # a drag that collapses an edge (onto the next row) is reverted on release, mesh unchanged
    s.select(pred_e=on_row)
    hs = rf.ch_sets()[0]
    s0 = s.state()
    _, problems = s.drag(hs, k, hs.ctrl[k].pos / s.k + Vector((0, 1, 0)))
    record('a drag that would collapse an edge is reverted on release (mesh unchanged)', problems and s.state() == s0,
           {'problems': problems[:1] if problems else None})
    # cancel restores exactly
    s.select(pred_e=on_row)
    hs = rf.ch_sets()[0]
    s0 = s.state()
    s.drag(hs, k, hs.ctrl[k].pos / s.k + Vector((0, 1.5, 0)), cancel=True)
    record('Esc during a drag restores the exact mesh', s.state() == s0)
    # handle type, insert, remove: one-shot edits keep the set (not rebuilt), mesh unchanged where the curve is
    s.select(pred_e=on_row)
    hs = rf.ch_sets()[0]
    s0 = s.state()
    k0 = hs.ctrl[k].kind
    rf.ch_edit(lambda: hs.set_kind(k, 'VECTOR'), 'type', hs)
    kept = rf.ch_sets()[0] is hs and hs.ctrl[k].kind == 'VECTOR'
    rf.undo_pop(); back = rf.ch_sets()[0].ctrl[k].kind == k0
    rf.redo_pop(); hs = rf.ch_sets()[0]; again = hs.ctrl[k].kind == 'VECTOR'
    record('the handle type survives undo / redo (undo: old type, redo: VECTOR)', k0 != 'VECTOR' and back and again,
           {'before': k0, 'undo': back, 'redo': again})
    n0 = len(hs.ctrl)
    rf.ch_edit(lambda: hs.insert(0, 0.5), 'insert', hs)
    ins = len(rf.ch_sets()[0].ctrl) == n0 + 1
    record('V (type AUTO -> VECTOR) and I (insert) keep the set and do not move the mesh',
           kept and ins and s.state() == s0, {'kept': kept, 'inserted': ins})
    rf.ch_edit(lambda: hs.remove(1), 'remove', hs)
    record('X removes an interior point (mesh stays valid, topology same)', len(rf.ch_sets()[0].ctrl) == n0 and s.state()[:3] == s0[:3])
    rf.ch_edit(lambda: hs.remove(0), 'remove end', hs)
    record('removing an end of an open path is refused, nothing changes', len(rf.ch_sets()[0].ctrl) == n0)
    for _ in range(4): rf.undo_pop()
    # visibility and tool switching
    s.select(pred_e=on_row)
    vis = len(rf.ch_sets()) == 1
    rf.ch_toggle(); hidden = rf.ch_sets() == []
    rf.ch_toggle(); shown = len(rf.ch_sets()) == 1
    s.tool('PolyPen'); polypen = rf.ch_sets() == []
    s.tool('Tweak'); tweak = rf.ch_sets() == []
    s.tool('PolyStrips'); ps = len(rf.ch_sets()) == 1
    s.tool('Strokes')
    record('Alt C hides / shows; PolyPen (off by default) and brushes (never) show none; PolyStrips shows them',
           vis and hidden and shown and polypen and tweak and ps)
    # stale after undo: the set is rebuilt, the old one is not used
    old = rf.ch_sets()[0]
    rf.undo_push('x'); rf.undo_pop()
    new = rf.ch_sets()
    record('after an undo (new BMesh) the old set is stale and replaced', old.path.stale() and new and new[0] is not old)
    # face strip (PolyStrips): width
    s.tool('PolyStrips')
    s.select(pred_f=lambda f: all(0 - 1e-4 <= s.W(v).y <= 1 + 1e-4 for v in f.verts) and all(-3 - 1e-4 <= s.W(v).x <= 3 + 1e-4 for v in f.verts))
    sets = rf.ch_sets()
    ok_kind = len(sets) == 1 and sets[0].path.kind == 'FACE_STRIP'
    if ok_kind:
        hs = sets[0]
        w0 = [abs(s.W(v).y - 0.5) for v, _, _ in hs.path.followers]
        rf.ch_edit(lambda: [hs.scale_point(j, 1.5) for j in range(len(hs.ctrl))], 'width', hs)
        w1 = [abs(s.W(v).y - 0.5) for v, _, _ in hs.path.followers]
        ok_kind = all(abs(b - a * 1.5) < 1e-3 for a, b in zip(w0, w1))
        rf.undo_pop()
    record('PolyStrips: a face strip gets handles at the face centres; scaling them scales the width', ok_kind)
    # a 4x4 patch and a single face are not strips: no handles, the status bar says why
    s.select(pred_f=lambda f: all(-2 - 1e-4 <= s.W(v).x <= 2 + 1e-4 and -2 - 1e-4 <= s.W(v).y <= 2 + 1e-4 for v in f.verts))
    patch = rf.ch_sets() == [] and bool(getattr(rf, '_ch_note', None))
    s.select(pred_f=lambda f: all(0 - 1e-4 <= s.W(v).x <= 1 + 1e-4 and 0 - 1e-4 <= s.W(v).y <= 1 + 1e-4 for v in f.verts))
    single = rf.ch_sets() == [] and len(rf.get_selected_faces()) == 1
    rf.update_statusbar(force=True)
    record('a face patch or a single face gets no curve handles (vertices stay editable); the status bar explains',
           patch and single and '3+ quads in a row' in (rf._statusbar_raw or ''), {'status': rf._statusbar_raw})
    # handle dots: screen-space size and a hit area larger than the dot, independent of zoom
    CH = sys.modules['retopoquick.core.parts.curve_handles']
    record('handle dots are large and their hit area is larger than the dot (screen space)',
           CH.POINT_SIZE >= 14 and rf.drawing.scale(max(s.opts['action dist'], CH.HIT_MIN)) > rf.drawing.scale(CH.POINT_SIZE) / 2,
           {'dot': CH.POINT_SIZE, 'hit': max(s.opts['action dist'], CH.HIT_MIN)})


def phase_mirror(rf):
    s = S(rf)
    s.tool('Strokes')
    s.select(pred_e=lambda e: all(abs(s.W(v).y) < 1e-4 for v in e.verts))
    hs = rf.ch_sets()[0]
    k = 0                                                  # the end on the mirror plane (x = 0)
    s.drag(hs, k, Vector((-1.5, 0.5, 0)))
    crossed = [v for v in rf.rftarget.bme.verts if s.W(v).x < -1e-4]
    record('Mirror X with clipping: dragging across the plane keeps every vertex on the real side', not crossed,
           {'crossed': len(crossed)})


def phase_scaled(rf):
    s = S(rf)
    s.tool('Strokes')
    s.select(pred_e=lambda e: all(abs(s.W(v).y) < 1e-4 for v in e.verts))
    hs = rf.ch_sets()[0]
    k = len(hs.ctrl) // 2
    i = hs.ctrl[k].index
    v = hs.path.followers[i][0]
    w0 = s.W(v)
    s.drag(hs, k, w0 + Vector((0, 1, 0)))
    d = s.W(v) - w0
    record('target scaled (1, 2, 0.5): the dragged point follows the cursor in world space', abs(d.y - 1) < 0.02 and abs(d.x) < 0.02,
           {'delta': [round(x, 4) for x in d]})


def phase_dense(rf):
    s = S(rf)
    s.tool('Strokes')
    s.select(pred_e=lambda e: all(abs(s.W(v).y + 0.5) < 1e-4 for v in e.verts))       # (a grid row of the odd grid)
    t = time.perf_counter(); hs = rf.ch_sets()[0]; build = (time.perf_counter() - t) * 1000
    k = len(hs.ctrl) // 2
    c = hs.ctrl[k].pos / s.k
    rf._ch_drag = (hs, 'point', k, None)
    inspect.unwrap(type(rf).ch_drag_enter)(rf)
    t = time.perf_counter()
    for j in range(10): rf.ch_drag_to(s.scr(c + Vector((0, 0.05 * (j + 1), 0))))
    step = (time.perf_counter() - t) * 1000 / 10
    rf.ch_drag_finish(); inspect.unwrap(type(rf).ch_drag_exit)(rf)
    results['profile']['dense 10k: path of 100 vertices'] = {'build ms': round(build, 2), 'drag step ms': round(step, 2)}
    record('dense target (10k verts): building the set and a drag step stay fast (no full-mesh work per move)',
           step < 50, {'build ms': round(build, 2), 'drag step ms': round(step, 2)})


def session(make, body, **kw):
    make()
    yield 0.3
    win, area, region = view3d()
    from tests.gui import native_session          # (phase 3c: the native tool context, no session)
    rf = native_session.start()
    if rf is None: raise RuntimeError('the native tool context did not start')
    yield 0.5
    try:
        body(rf)
    except Exception:
        results['errors'].append(traceback.format_exc())
    native_session.end(rf)
    yield 0.3


def driver():
    yield from session(lambda: scene(), phase_main)
    yield from session(lambda: scene(n=6, mirror=True, x0=0.0), phase_mirror)
    yield from session(lambda: scene(scale=(1, 2, 0.5), dist=24), phase_scaled)
    yield from session(lambda: scene(n=99, dist=120), phase_dense)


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
    print('CH_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
