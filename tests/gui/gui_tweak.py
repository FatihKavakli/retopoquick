"""G: Tweak brush (M16) in a live RetopoFlow session.

    blender --factory-startup --python tests/gui/gui_tweak.py -- --out tests/_out/gui_tweak.json

The real Tweak tool (move state entry, per-event brush step, release validation, RF undo)
driven with region coordinates over a flat source, top orthographic view. Phases:
  modes      Grab / Nudge / Nudge Loops / Pinch / Magnify on a regular grid: expected
             direction, only vertices under the brush move, mesh valid; Grab frame-rate
             independence; pen pressure pathway; drawings in tests/_out/tweak_visual/
  masks      selection only / exclude, pins, seams, sharps, creases, islands, boundary
             exclude / slide, corners
  integrity  vertex / edge creases 0.25 .. 1.0, seams, sharps through strokes, cancel, confirm,
             undo, redo, tool switching and session end; RF's 'pin' attribute not left behind
  occlusion  thin plate: sheets above and below, occluded excluded / included
  transform  target scaled (1, 2, 0.5) and rotated: Grab / Loops consistent in screen space
  mirror     Mirror X: nothing crosses x = 0, plane vertices stay on it; step time with the
             mirror display in Face mode
  dense      1k / 5k / 10k vertex targets: time per brush step by component
Writes JSON (scenarios + profile); exits Blender.
"""

import inspect
import json
import os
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
from mathutils import Matrix, Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_tweak.json'
SHOTS = OUT.resolve().parent / 'tweak_visual'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'profile': {}}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


# ----------------------------------------------------------------------------- scenes

def source_plate(size=30.0, thick=0.0):
    bm = bmesh.new()
    if thick:
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(size, size, thick), verts=bm.verts)
    else:
        bmesh.ops.create_grid(bm, x_segments=60, y_segments=60, size=size / 2)
    me = bpy.data.meshes.new('tw_source'); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new('tw_source', me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def target_grid(n, spacing=1.0, z=0.02, *, extra=None, scale=(1, 1, 1), rotz=0.0, mirror=False, x0=None, layers=False):
    bm = bmesh.new()
    if layers:                          # (custom data layers first: adding one later invalidates element refs)
        bm.verts.layers.float.new('crease_vert')
        bm.edges.layers.float.new('crease_edge')
    off = -n * spacing / 2 if x0 is None else x0
    vs = [[bm.verts.new((off + i * spacing, -n * spacing / 2 + j * spacing, z)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    if extra: extra(bm, vs)
    bm.normal_update()
    me = bpy.data.meshes.new('tw_target'); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new('tw_target', me)
    bpy.context.scene.collection.objects.link(obj)
    obj.scale = scale
    obj.rotation_euler = (0, 0, math.radians(rotz))
    if mirror:
        m = obj.modifiers.new('Mirror', 'MIRROR')
        m.use_axis = (True, False, False)
        m.use_clip = True
    return obj


def reset_scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)


def enter(tgt, dist=24.0, loc=(0, 0, 0)):
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    r3d.view_rotation = Quaternion((1, 0, 0, 0))
    r3d.view_location = loc
    r3d.view_distance = dist


def start_rf():
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    return RF


# ----------------------------------------------------------------------------- driving the tool

DEFAULT_MASKS = {'tweak mask selected': 'all', 'tweak mask boundary': 'include', 'tweak mask occluded': 'exclude',
                 'tweak mask symmetry': 'maintain', 'tweak mask corners': True, 'tweak mask seams': True,
                 'tweak mask sharps': True, 'tweak mask creases': True, 'tweak mask pinned': False,
                 'tweak mask island': True, 'tweak pressure': True}


class TW:
    def __init__(self, rf):
        self.rf = rf
        self.tool = next(t for t in rf.rftools if t.name == 'Tweak')
        rf.select_rftool(self.tool)
        self.opts = sys.modules['retopoflow.config.options'].options
        self.k = rf.unit_scaling_factor
        self.saved = {k: self.opts[k] for k in list(self.opts.keys()) if str(k).startswith('tweak')} if hasattr(self.opts, 'keys') else {}

    def scr(self, p_world_user):
        rgn, r3d = self.rf.actions.region, self.rf.actions.r3d
        return Vector(location_3d_to_region_2d(rgn, r3d, Vector(p_world_user) * self.k))

    def world_of(self, v):
        return Vector(self.rf.rftarget.xform.l2w_point(v.co)) / self.k

    def stroke(self, path, *, mode='NUDGE', steps=1, alt=False, sel_only=False, pressure=1.0, cancel=False, **opts):
        rf, tool = self.rf, self.tool
        o = self.opts
        o['tweak brush mode'] = mode
        for k, v in DEFAULT_MASKS.items(): o[k] = v          # options are global and saved: start every stroke clean
        for k, v in opts.items(): o[k.replace('_', ' ')] = v
        pts = [Vector(path[0])]
        for a, b in zip(path, path[1:]):
            for i in range(1, steps + 1): pts.append(Vector(a).lerp(Vector(b), i / steps))
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        rf.actions.mouse = sys.modules['retopoflow.addon_common.common.maths'].Point2D(pts[0])
        rf.actions.pressure = pressure
        tool.sel_only, tool.loops_held = sel_only, alt
        inspect.unwrap(type(tool).move_enter)(tool)
        t = time.perf_counter()
        for p in pts[1:]:
            rf.actions.mouse = sys.modules['retopoflow.addon_common.common.maths'].Point2D(p)
            tool.tweak_step(Vector(p))
        ms = (time.perf_counter() - t) * 1000
        if cancel:
            rf.undo_cancel()
            problems = []
        else:
            problems = tool.tweak_finish()
        inspect.unwrap(type(tool).move_exit)(tool)
        rf.dirty()
        prof = dict(getattr(tool, 'last_stroke_profile', {}) or {})
        prof['ms_total'] = ms
        prof['steps'] = len(pts) - 1
        return prof, problems


def mesh_valid(rf):
    O = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    bm = rf.rftarget.bme
    probs = O.validate(bm)
    bad = [f for f in bm.faces if f.calc_area() < 1e-9]
    return not probs and not bad, (probs[:2], len(bad))


def snapshot(rf):
    return {v.index: v.co.copy() for v in rf.rftarget.bme.verts}


def moved_verts(rf, snap, eps=1e-6):
    bm = rf.rftarget.bme
    bm.verts.ensure_lookup_table()
    return [v for v in bm.verts if (v.co - snap[v.index]).length > eps]


# ----------------------------------------------------------------------------- drawings

def draw(name, rf, tw, before):
    from tests.common.raster import Canvas
    SHOTS.mkdir(parents=True, exist_ok=True)
    bm = rf.rftarget.bme
    W = 520
    pts = [tw.world_of(v) for v in bm.verts]
    xs, ys = [p.x for p in pts], [p.y for p in pts]
    x0, x1, y0, y1 = min(xs) - 0.5, max(xs) + 0.5, min(ys) - 0.5, max(ys) + 0.5
    k = W / max(x1 - x0, y1 - y0)
    T = lambda p: ((p.x - x0) * k, (y1 - p.y) * k)
    cv = Canvas(W, W)
    l2w = lambda co: Vector(rf.rftarget.xform.l2w_point(co)) / tw.k
    for f in bm.faces:
        ps = [T(l2w(before[v.index])) for v in f.verts]
        for a, b in zip(ps, ps[1:] + ps[:1]): cv.line(a, b, (90, 96, 110))
    for f in bm.faces:
        ps = [T(l2w(v.co)) for v in f.verts]
        moved = any((v.co - before[v.index]).length > 1e-6 for v in f.verts)
        if moved: cv.polygon(ps, (229, 137, 26), 0.35)
        for a, b in zip(ps, ps[1:] + ps[:1]): cv.line(a, b, (201, 255, 217) if moved else (150, 156, 170))
    path = SHOTS / (name.replace(' ', '_') + '.png')
    cv.png(str(path))
    return str(path)


# ----------------------------------------------------------------------------- phases

def phase_modes(rf):
    tw = TW(rf)
    depth = len(rf._undostack._undo)
    c = tw.scr((0, 0, 0))
    unit = (tw.scr((1, 0, 0)) - c).length                       # pixels per grid cell
    base = dict(tweak_radius=int(unit * 2.5 / rf.drawing.get_dpi_mult()), tweak_strength=1.0, tweak_falloff=1.5)
    cases = {
        'GRAB':        [tuple(c), tuple(c + Vector((unit, 0)))],
        'NUDGE':       [tuple(c), tuple(c + Vector((unit, 0)))],
        'NUDGE_LOOPS': [tuple(c), tuple(c + Vector((unit * 0.6, 0)))],
        'PINCH':       [tuple(c + Vector((unit * 0.3 * math.cos(a / 4), unit * 0.3 * math.sin(a / 4)))) for a in range(40)],
        'MAGNIFY':     [tuple(c + Vector((unit * 0.3 * math.cos(a / 4), unit * 0.3 * math.sin(a / 4)))) for a in range(40)],
    }
    for mode, path in cases.items():
        before = snapshot(rf)
        prof, problems = tw.stroke(path, mode=mode, steps=6, **base)
        mv = moved_verts(rf, before)
        ok_valid, det = mesh_valid(rf)
        center_v = min(rf.rftarget.bme.verts, key=lambda v: tw.world_of(v).length)
        d = tw.world_of(center_v) - Vector(rf.rftarget.xform.l2w_point(before[center_v.index])) / tw.k
        r_world = base['tweak_radius'] * rf.drawing.get_dpi_mult() / unit          # brush radius in grid cells
        far = [v for v in mv if tw.world_of(v).length > r_world * 2.2]
        if mode in ('GRAB', 'NUDGE'):
            expect = d.x > 0.2
        elif mode == 'NUDGE_LOOPS':
            col = {round(Vector(rf.rftarget.xform.l2w_point(before[v.index])).x / tw.k, 3) for v in mv}
            expect = bool(mv) and all(abs(tw.world_of(v).y - Vector(rf.rftarget.xform.l2w_point(before[v.index])).y / tw.k) < 1e-4 for v in mv)
        elif mode == 'PINCH':
            ring = [v for v in rf.rftarget.bme.verts if abs((Vector(rf.rftarget.xform.l2w_point(before[v.index])) / tw.k).length - 1.0) < 1e-3]
            expect = ring and all(tw.world_of(v).length < 1.0 for v in ring)
        else:
            ring = [v for v in rf.rftarget.bme.verts if abs((Vector(rf.rftarget.xform.l2w_point(before[v.index])) / tw.k).length - 1.0) < 1e-3]
            expect = ring and all(tw.world_of(v).length > 1.0 for v in ring)
        drawing = draw(f'{mode.lower()}', rf, tw, before)
        loops_ok = True
        if mode == 'NUDGE_LOOPS':
            # whole loops: every vertex of a moved column moved
            cols = {}
            for v in rf.rftarget.bme.verts:
                cols.setdefault(round(Vector(rf.rftarget.xform.l2w_point(before[v.index])).x / tw.k, 3), []).append(v)
            mvs = set(mv)
            loops_ok = all(all(w in mvs for w in cols[x]) for x in {round(Vector(rf.rftarget.xform.l2w_point(before[v.index])).x / tw.k, 3) for v in mv})
        record(f'{mode}: moves as expected, only near the brush, mesh valid', expect and not far and ok_valid and not problems and loops_ok,
               {'moved': len(mv), 'far moved': len(far), 'centre delta': [round(x, 3) for x in d], 'valid': det,
                'step ms': round(prof['ms_total'] / max(prof['steps'], 1), 2), 'drawing': drawing})
        rf.undo_pop()
    # Grab: frame-rate independence (1 event vs 12 events for the same drag)
    res = []
    for steps in (1, 12):
        before = snapshot(rf)
        tw.stroke([tuple(c), tuple(c + Vector((unit * 1.2, unit * 0.5)))], mode='GRAB', steps=steps, **base)
        res.append({v.index: tuple(round(x, 5) for x in v.co) for v in rf.rftarget.bme.verts})
        rf.undo_pop()
    record('GRAB: same result for 1 or 12 mouse events', res[0] == res[1])
    # Nudge: approximately independent of the event rate
    res = []
    for steps in (2, 12):
        tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='NUDGE', steps=steps, **base)
        cv = min(rf.rftarget.bme.verts, key=lambda v: (tw.world_of(v) - Vector((0.5, 0, 0))).length)
        res.append(tw.world_of(cv).x)
        rf.undo_pop()
    record('NUDGE: similar result for 2 or 12 mouse events', abs(res[0] - res[1]) < 0.12, {'x': [round(x, 3) for x in res]})
    # pen pressure pathway: half pressure, about half the Nudge displacement
    disp = []
    for pr in (1.0, 0.5):
        before = snapshot(rf)
        tw.stroke([tuple(c), tuple(c + Vector((unit * 0.5, 0)))], mode='NUDGE', steps=4, pressure=pr, **base)
        cv = min(rf.rftarget.bme.verts, key=lambda v: (tw.world_of(v)).length)
        disp.append((tw.world_of(cv) - Vector(rf.rftarget.xform.l2w_point(before[cv.index])) / tw.k).length)
        rf.undo_pop()
    record('pen pressure scales the brush (0.5 -> about half)', 0.3 < disp[1] / max(disp[0], 1e-9) < 0.7, {'disp': [round(x, 4) for x in disp]})
    # cancel restores exactly; confirm + undo / redo
    before = snapshot(rf)
    tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='GRAB', cancel=True, **base)
    record('cancel restores the exact mesh', not moved_verts(rf, before, eps=0.0))
    tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='GRAB', **base)
    after = snapshot(rf)
    rf.undo_pop()
    undone = not moved_verts(rf, before, eps=0.0)
    rf.redo_pop()
    redone = not moved_verts(rf, after, eps=0.0)
    record('one undo step per stroke: undo restores, redo reapplies', undone and redone)
    rf.undo_pop()
    while len(rf._undostack._undo) > depth: rf.undo_pop()


def build_mask_scene():
    reset_scene()
    source_plate()
    def extra(bm, vs):
        # a second island 0.4 cells to the right of the grid's right edge
        n = len(vs) - 1
        x = vs[n][0].co.x + 0.4
        isl = [[bm.verts.new((x + i, -2 + j, vs[0][0].co.z)) for j in range(5)] for i in range(3)]
        for i in range(2):
            for j in range(4): bm.faces.new((isl[i][j], isl[i + 1][j], isl[i + 1][j + 1], isl[i][j + 1]))
        cl = bm.verts.layers.float['crease_vert']
        ce = bm.edges.layers.float['crease_edge']
        for k, val in zip(range(4), (0.25, 0.5, 0.75, 1.0)):
            vs[2 + k][2][cl] = val
        bm.edges.ensure_lookup_table()
        for k, e in enumerate(e for e in bm.edges if e.verts[0].co.y < -2.5 and abs(e.verts[0].co.y - e.verts[1].co.y) < 1e-6):
            e[ce] = (0.25, 0.5, 0.75, 1.0)[k % 4]
        for e in vs[4][4].link_edges: e.seam = True
        for e in vs[6][6].link_edges: e.smooth = False
    tgt = target_grid(8, extra=extra, layers=True)
    return tgt


def attr_state(mesh):
    """Creases, seams, sharps as stored on the Blender mesh."""
    a = mesh.attributes
    def vals(name, dom):
        if name not in a: return None
        return [round(d.value, 6) for d in a[name].data]
    seams = [e.use_seam for e in mesh.edges]
    sharp = vals('sharp_edge', 'EDGE')
    return {'crease_vert': vals('crease_vert', 'POINT'), 'crease_edge': vals('crease_edge', 'EDGE'),
            'seams': seams, 'sharp': sharp, 'pin': 'pin' in a}


def phase_masks(rf, tgt_name):
    tw = TW(rf)
    depth = len(rf._undostack._undo)
    bm = rf.rftarget.bme
    T = rf.rftarget
    c = tw.scr((0, 0, 0))
    unit = (tw.scr((1, 0, 0)) - c).length
    base = dict(tweak_radius=int(unit * 2.5 / rf.drawing.get_dpi_mult()), tweak_strength=1.0, tweak_falloff=1.5)
    def near(p):
        rf.rftarget.bme.verts.index_update()
        return min(rf.rftarget.bme.verts, key=lambda v: (tw.world_of(v) - Vector(p)).length)
    # selection only / exclude
    rf.deselect_all()
    sel = near((0, 0, 0.02))
    rf.select(T._wrap_bmvert(sel), only=True)
    sel_i = sel.index
    before = snapshot(rf)
    tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='NUDGE', steps=4, tweak_mask_selected='only', **base)
    mv = moved_verts(rf, before)
    record('mask selected ONLY: only the selected vertex moves', [v.index for v in mv] == [sel_i], {'moved': len(mv)})
    rf.undo_pop()
    tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='NUDGE', steps=4, tweak_mask_selected='exclude', **base)
    mv = moved_verts(rf, before)
    record('mask selected EXCLUDE: the selected vertex stays', mv and all(v.index != sel_i for v in mv), {'moved': len(mv)})
    rf.undo_pop()
    rf.deselect_all()
    # pins
    pv = near((0, 0, 0.02))
    pv_i = pv.index
    rf.select(T._wrap_bmvert(pv), only=True)
    rf.pin_selected()
    rf.deselect_all()
    before = snapshot(rf)
    tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='GRAB', steps=4, tweak_mask_pinned=False, **base)
    mv = moved_verts(rf, before)
    record('pinned vertex stays, its neighbours move', mv and all(v.index != pv_i for v in mv), {'moved': len(mv)})
    rf.undo_pop()
    tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='GRAB', steps=4, tweak_mask_pinned=True, **base)
    mv = moved_verts(rf, before)
    record('Transform Pinned on: the pinned vertex moves too', any(v.index == pv_i for v in mv))
    rf.undo_pop()
    # seams / sharps / creases toggles (vertices on them stay when the toggle is off)
    for key, probe in (('tweak_mask_seams', (0, 0, 0.02)), ('tweak_mask_sharps', (2, 2, 0.02)), ('tweak_mask_creases', (-2, -2, 0.02))):
        v0 = near(probe)
        v0_i = v0.index
        cc = tw.scr(tuple(tw.world_of(v0)))
        before = snapshot(rf)
        tw.stroke([tuple(cc), tuple(cc + Vector((unit * 0.6, 0)))], mode='GRAB', steps=3, **{key: False}, **base)
        mv = moved_verts(rf, before)
        record(f'{key.split("_")[-1]} toggle off: that vertex stays', mv and all(v.index != v0_i for v in mv), {'moved': len(mv)})
        rf.undo_pop()
    # islands: brush on the grid's right edge overlapping the other island
    edge = tw.scr((4.0, 0, 0))
    before = snapshot(rf)
    tw.stroke([tuple(edge), tuple(edge + Vector((0, unit * 0.8)))], mode='NUDGE', steps=4, tweak_mask_island=True, **base)
    mv = moved_verts(rf, before)
    other = [v for v in mv if tw.world_of(v).x > 4.2]
    record('island mask: the other island is untouched', mv and not other, {'moved': len(mv), 'other island moved': len(other)})
    rf.undo_pop()
    tw.stroke([tuple(edge), tuple(edge + Vector((0, unit * 0.8)))], mode='NUDGE', steps=4, tweak_mask_island=False, **base)
    mv = moved_verts(rf, before)
    record('island mask off: both islands move', any(tw.world_of(v).x > 4.2 for v in mv))
    rf.undo_pop()
    # boundary exclude / slide
    bnd = tw.scr((0, -4.0, 0))
    bverts = {v.index for v in rf.rftarget.bme.verts if abs(tw.world_of(v).y + 4.0) < 1e-4}
    tw.stroke([tuple(bnd), tuple(bnd + Vector((unit * 0.5, unit * 0.5)))], mode='NUDGE', steps=4, tweak_mask_boundary='exclude', **base)
    mv = moved_verts(rf, before)
    record('boundary EXCLUDE: boundary vertices stay', mv and not ({v.index for v in mv} & bverts))
    rf.undo_pop()
    tw.stroke([tuple(bnd), tuple(bnd + Vector((unit * 0.5, unit * 0.5)))], mode='NUDGE', steps=4, tweak_mask_boundary='slide', **base)
    mv = [v for v in moved_verts(rf, before) if v.index in bverts]
    record('boundary SLIDE: boundary vertices stay on the boundary line', mv and all(abs(tw.world_of(v).y + 4.0) < 1e-4 for v in mv), {'moved boundary': len(mv)})
    ok_valid, det = mesh_valid(rf)
    record('mesh valid after boundary strokes', ok_valid, {'det': det})
    rf.undo_pop()
    while len(rf._undostack._undo) > depth: rf.undo_pop()
    # unpin for the integrity phase
    rf.deselect_all()


def phase_integrity():
    """Creases / seams / sharps survive strokes, cancel, undo, redo, tool switching and session end; no leftover 'pin' attribute."""
    tgt = build_mask_scene()
    before = attr_state(tgt.data)
    enter(tgt)
    return tgt, before


def phase_occlusion(rf):
    tw = TW(rf)
    c = tw.scr((0, 0, 0))
    unit = (tw.scr((1, 0, 0)) - c).length
    base = dict(tweak_radius=int(unit * 2.5 / rf.drawing.get_dpi_mult()), tweak_strength=1.0, tweak_falloff=1.5)
    res = {}
    for occl in ('exclude', 'include'):
        before = snapshot(rf)
        tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='NUDGE', steps=4, tweak_mask_occluded=occl, tweak_mask_island=False, **base)
        mv = moved_verts(rf, before)
        res[occl] = (sum(1 for v in mv if tw.world_of(v).z > 0), sum(1 for v in mv if tw.world_of(v).z < 0))
        rf.undo_pop()
    record('occluded EXCLUDE: only the front sheet moves', res['exclude'][0] > 0 and res['exclude'][1] == 0, {'front, back': res['exclude']})
    record('occluded INCLUDE: the back sheet moves too', res['include'][1] > 0, {'front, back': res['include']})


def phase_transform(rf):
    tw = TW(rf)
    tgtobj = rf.rftarget.obj
    v0 = min(rf.rftarget.bme.verts, key=lambda v: tw.world_of(v).length)
    c = tw.scr(tuple(tw.world_of(v0)))
    unit = 40.0
    base = dict(tweak_radius=int(unit * 2 / rf.drawing.get_dpi_mult()), tweak_strength=1.0, tweak_falloff=1.5)
    before = snapshot(rf)
    s0 = tw.scr(tuple(tw.world_of(v0)))
    tw.stroke([tuple(c), tuple(c + Vector((unit, 0)))], mode='GRAB', steps=5, **base)
    s1 = tw.scr(tuple(tw.world_of(v0)))
    record('scaled (1, 2, 0.5) + rotated target: Grab moves the centre vertex with the mouse on screen',
           abs((s1 - s0).x - unit) < 2.0 and abs((s1 - s0).y) < 2.0, {'screen delta': [round(x, 2) for x in (s1 - s0)]})
    ok_valid, det = mesh_valid(rf)
    rf.undo_pop()
    tw.stroke([tuple(c), tuple(c + Vector((unit * 0.4, 0)))], mode='NUDGE_LOOPS', steps=3, **base)
    mv = moved_verts(rf, before)
    ok2, det2 = mesh_valid(rf)
    record('scaled + rotated target: Nudge Loops moves loops, mesh valid', bool(mv) and ok_valid and ok2, {'moved': len(mv)})
    rf.undo_pop()


def phase_mirror(rf):
    tw = TW(rf)
    opts = tw.opts
    plane_x = Vector(rf.rftarget.xform.l2w_point(Vector((0, 0, 0)))).x / tw.k
    c = tw.scr((plane_x + 0.3, 0, 0))
    unit = (tw.scr((plane_x + 1.3, 0, 0)) - c).length
    base = dict(tweak_radius=int(unit * 2 / rf.drawing.get_dpi_mult()), tweak_strength=1.0, tweak_falloff=1.5)
    before = snapshot(rf)
    plane_verts = [v.index for v in rf.rftarget.bme.verts if abs(v.co.x) < 1e-6]
    tw.stroke([tuple(c), tuple(c - Vector((unit * 2, 0)))], mode='GRAB', steps=6, **base)
    xs = [v.co.x for v in rf.rftarget.bme.verts]
    rf.rftarget.bme.verts.ensure_lookup_table()
    on_plane = all(abs(rf.rftarget.bme.verts[i].co.x) < 1e-6 for i in plane_verts)
    record('mirror X: Grab towards the plane, nothing crosses it, plane vertices stay on it', min(xs) >= -1e-6 and on_plane,
           {'min local x': round(min(xs), 6)})
    rf.undo_pop()
    # step time with the mirror display (Face) on: the mirror cache is not rebuilt by the brush
    saved = opts['symmetry view']
    opts['symmetry view'] = 'Face'
    rf.mirror_viz_update()
    b0 = rf._mirror_viz.builds
    prof, _ = tw.stroke([tuple(c), tuple(c + Vector((unit, unit)))], mode='NUDGE', steps=20, **base)
    rf.mirror_viz_update()
    record('mirror display cache is not rebuilt by brush strokes', rf._mirror_viz.builds == b0,
           {'builds during stroke': rf._mirror_viz.builds - b0, 'step ms': round(prof['ms_total'] / prof['steps'], 2)})
    results['profile']['mirror face display'] = {'step ms': round(prof['ms_total'] / prof['steps'], 2)}
    opts['symmetry view'] = saved
    rf.undo_pop()


def phase_dense(rf, n_verts):
    """Per mouse event: brush step (by component) and the redraw that follows it."""
    tw = TW(rf)
    tool = tw.tool
    c = tw.scr((0, 0, 0))
    base = dict(tweak_radius=60, tweak_strength=0.7, tweak_falloff=1.5)
    win, area, region = view3d()
    def redraw():
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
    redraw(); redraw()                                          # warm: buffers built before measuring
    t = time.perf_counter()
    for _ in range(5): redraw()
    results['profile'][f'{n_verts} verts idle redraw ms'] = round((time.perf_counter() - t) * 1000 / 5, 2)
    out = {}
    M = sys.modules['retopoflow.addon_common.common.maths']
    o = tw.opts
    for mode in ('GRAB', 'NUDGE', 'NUDGE_LOOPS', 'PINCH', 'MAGNIFY'):
        o['tweak brush mode'] = mode
        for k, v in DEFAULT_MASKS.items(): o[k] = v
        for k, v in base.items(): o[k.replace('_', ' ')] = v
        path = [c + Vector((60 * math.cos(a / 5), 60 * math.sin(a / 5))) for a in range(17)]
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        rf.actions.mouse = M.Point2D(path[0]); rf.actions.pressure = 1.0
        tool.sel_only, tool.loops_held = False, False
        t = time.perf_counter()
        inspect.unwrap(type(tool).move_enter)(tool)
        enter_ms = (time.perf_counter() - t) * 1000
        redraw()
        step_ms, draw_ms = 0.0, 0.0
        # optional: RF_TW_PROF=1 prints a cProfile of the 10k Grab stroke
        prof_on = os.environ.get('RF_TW_PROF') and n_verts == 10000 and mode == 'GRAB'
        if prof_on:
            import cProfile, pstats, io
            pr = cProfile.Profile(); pr.enable()
        for p in path[1:]:
            rf.actions.mouse = M.Point2D(p)
            t = time.perf_counter(); tool.tweak_step(Vector(p)); step_ms += (time.perf_counter() - t) * 1000
            rf.dirty()
            t = time.perf_counter(); redraw(); draw_ms += (time.perf_counter() - t) * 1000
        if prof_on:
            pr.disable()
            sio = io.StringIO(); pstats.Stats(pr, stream=sio).sort_stats('cumulative').print_stats(30)
            print('CPROFILE', sio.getvalue())
        sp = rf.rftarget_draw.split
        dyn = {v.index for v in sp['dynamic verts']} if sp else set()
        stale = sum(1 for v in tool._tw_touched if v.is_valid and v.index not in dyn)
        problems = tool.tweak_finish()
        inspect.unwrap(type(tool).move_exit)(tool)
        rf.dirty()
        prof = tool.last_stroke_profile
        n = len(path) - 1
        out[mode] = {'press ms': round(enter_ms, 1), 'step ms': round(step_ms / n, 2), 'redraw ms': round(draw_ms / n, 2),
                     'event ms (step + redraw)': round((step_ms + draw_ms) / n, 2),
                     'candidates ms': round(prof.get('candidates', 0) / n, 2), 'masks ms': round(prof.get('masks', 0) / n, 2),
                     'deform ms': round(prof.get('deform', 0) / n, 2), 'guard ms': round(prof.get('guard', 0) / n, 2),
                     'write ms': round(prof.get('write', 0) / n, 2), 'moved': prof.get('moved'),
                     'moved outside dynamic buffers': stale}
        ok_valid, det = mesh_valid(rf)
        rf.undo_pop()
        redraw()
        if not ok_valid or problems: out[mode]['invalid'] = det
        if stale: out[mode]['invalid'] = f'{stale} moved vertices drawn from stale static buffers'
    results['profile'][f'{n_verts} verts'] = out
    record(f'dense {n_verts} verts: all modes valid, event time measured', all('invalid' not in v for v in out.values()),
           {m: v['event ms (step + redraw)'] for m, v in out.items()})


# ----------------------------------------------------------------------------- driver

def session(make, body, *, dist=24.0, loc=(0, 0, 0)):
    tgt = make()
    enter(tgt, dist, loc)
    yield 0.3
    RF = start_rf()
    t0 = time.time()
    while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
        if time.time() - t0 > 180: raise RuntimeError('RF did not load')
        yield 0.2
    rf = RF.instance
    yield 0.5
    try:
        r = body(rf)
        if hasattr(r, '__next__'): yield from r
    except Exception:
        results['errors'].append(traceback.format_exc())
    rf.done(cancel=False)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2
    yield 0.3


PHASES = set(os.environ.get('RF_TW_PHASES', 'modes,masks,pins,occlusion,transform,mirror,dense').split(','))


def driver():
    if 'modes' in PHASES:
        def mk():
            reset_scene(); source_plate(); return target_grid(8)
        yield from session(mk, phase_modes)
    if 'masks' in PHASES:
        # masks + integrity (creases, seams, sharps; tool switching; session end)
        state = {}
        def mk2():
            tgt = build_mask_scene()
            state['before'] = attr_state(tgt.data)
            return tgt
        def body2(rf):
            phase_masks(rf, 'tw_target')
            rf.unpin_all()                    # nothing pinned at the end: the 'pin' attribute must go
            rf.deselect_all()
            for name in ('PolyPen', 'PolyStrips', 'Strokes', 'Contours', 'Patches', 'Tweak'):
                rf.select_rftool(next(t for t in rf.rftools if t.name == name))
        yield from session(mk2, body2)
        tgt = bpy.data.objects['tw_target']
        if tgt.mode == 'EDIT': bpy.ops.object.mode_set(mode='OBJECT')
        after, b = attr_state(tgt.data), state['before']
        record('crease / seam / sharp data identical after strokes, cancel, undo, redo, tool switching, session end',
               after['crease_vert'] == b['crease_vert'] and after['crease_edge'] == b['crease_edge']
               and after['seams'] == b['seams'] and after['sharp'] == b['sharp'],
               {'vert creases': after['crease_vert'] and [x for x in after['crease_vert'] if x][:4]})
        record("no 'pin' attribute left on the mesh (nothing pinned at the end)", not after['pin'] and not b['pin'])
    if 'pins' in PHASES:
        state_pins = {}
        def mk3():
            reset_scene(); source_plate(); return target_grid(4)
        def body3(rf):
            rf.deselect_all()
            rf.rftarget.bme.verts.ensure_lookup_table()
            rf.select(rf.rftarget._wrap_bmvert(rf.rftarget.bme.verts[0]), only=True)
            rf.pin_selected()
            lay = rf.rftarget.bme.verts.layers.int.get('pin')
            state_pins['in session'] = sum(v[lay] for v in rf.rftarget.bme.verts) if lay else None
            state_pins['existed'] = rf.rftarget._pin_attr_existed
            state_pins['obj'] = rf.rftarget.obj.name

        yield from session(mk3, body3)
        tgt = bpy.data.objects['tw_target']
        if tgt.mode == 'EDIT': bpy.ops.object.mode_set(mode='OBJECT')
        pins = [d.value for d in tgt.data.attributes['pin'].data] if 'pin' in tgt.data.attributes else []
        record("user pins are kept on the mesh ('pin' attribute with the pinned vertex)", sum(pins) == 1,
               dict(state_pins, pinned=sum(pins), attrs=[a.name for a in tgt.data.attributes]))
    if 'occlusion' in PHASES:
        def mk4():
            reset_scene(); source_plate(thick=0.05)
            def extra(bm, vs):
                n = len(vs) - 1
                back = [[bm.verts.new((vs[i][j].co.x, vs[i][j].co.y, -0.05)) for j in range(n + 1)] for i in range(n + 1)]
                for i in range(n):
                    for j in range(n): bm.faces.new((back[i][j], back[i][j + 1], back[i + 1][j + 1], back[i + 1][j]))
            return target_grid(8, z=0.05, extra=extra)
        yield from session(mk4, phase_occlusion)
    if 'transform' in PHASES:
        def mk5():
            reset_scene(); source_plate(); return target_grid(8, scale=(1, 2, 0.5), rotz=25, z=0.04)
        yield from session(mk5, phase_transform)
    if 'mirror' in PHASES:
        def mk6():
            reset_scene(); source_plate(); return target_grid(6, mirror=True, x0=0.0)
        yield from session(mk6, phase_mirror, loc=(3, 0, 0))
    if 'dense' in PHASES:
        for n, cells in ((1000, 31), (5000, 70), (10000, 99)):
            def mk7(cells=cells):
                reset_scene(); source_plate(size=40); return target_grid(cells, spacing=20.0 / cells)
            yield from session(mk7, lambda rf, n=n: phase_dense(rf, n), dist=30.0)


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            sys.modules['retopoflow.config.options'].options['source filter mode'] = 'ALL'
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    try:
        o = sys.modules['retopoflow.config.options'].options
        for k, v in DEFAULT_MASKS.items(): o[k] = v
        o['tweak brush mode'] = 'NUDGE'
        o.clean(force=True)
    except Exception:
        pass
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('TW_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
