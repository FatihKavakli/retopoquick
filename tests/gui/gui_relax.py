"""G: Relax engine (M17) in a live RetopoFlow session.

    blender --factory-startup --python tests/gui/gui_relax.py -- --out tests/_out/gui_relax.json

The real Relax tool (relax state entry, per-frame relax step, release validation, RF undo),
brush held over region points of a top orthographic view. Phases (RF_RX_PHASES):
  basic      jittered grid over a flat source: distribution improves under the brush only,
             offset from the source kept, Steps / RK4, frame-rate independence, pressure,
             cancel exact, one undo step; drawings in tests/_out/relax_visual/
  masks      selection only / exclude, pins, boundary exclude / slide, islands, crease / seam /
             sharp data identical after strokes and session end, no 'pin' attribute left
  curved     jittered cap on a sphere source: distribution improves, distance to the source unchanged
  occlusion  thin plate, sheets above and below: only the front sheet relaxes
  transform  target scaled (1, 2, 0.5) and rotated: world-space distribution improves
  mirror     Mirror X: plane vertices stay on x = 0, nothing crosses it
  dense      1k / 5k / 10k targets: time per relax frame by component, and the redraw
Writes JSON (scenarios + profile); exits Blender.
"""

import inspect
import json
import math
import os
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
from mathutils.bvhtree import BVHTree  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_relax.json'
SHOTS = OUT.resolve().parent / 'relax_visual'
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
    me = bpy.data.meshes.new('rx_source'); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new('rx_source', me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def source_sphere(r=5.0):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=96, v_segments=48, radius=r)
    for f in bm.faces: f.smooth = True
    me = bpy.data.meshes.new('rx_source'); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new('rx_source', me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def target_grid(n, spacing=1.0, z=0.02, *, jitter=0.3, seed=7, extra=None, scale=(1, 1, 1), rotz=0.0,
                mirror=False, x0=None, layers=False, onto=None):
    rnd = random.Random(seed)
    bm = bmesh.new()
    if layers:
        bm.verts.layers.float.new('crease_vert')
        bm.edges.layers.float.new('crease_edge')
    off = -n * spacing / 2 if x0 is None else x0
    vs = []
    for i in range(n + 1):
        col = []
        for j in range(n + 1):
            x, y = off + i * spacing, -n * spacing / 2 + j * spacing
            if 0 < i < n and 0 < j < n and jitter:
                x += rnd.uniform(-jitter, jitter) * spacing
                y += rnd.uniform(-jitter, jitter) * spacing
            p = Vector((x, y, z))
            if onto: p = onto(p)
            col.append(bm.verts.new(p))
        vs.append(col)
    for i in range(n):
        for j in range(n):
            bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    if extra: extra(bm, vs)
    bm.normal_update()
    me = bpy.data.meshes.new('rx_target'); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new('rx_target', me)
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

DEFAULTS = {'relax mask selected': 'all', 'relax mask boundary': 'include', 'relax mask occluded': 'exclude',
            'relax mask symmetry': 'maintain', 'relax mask corners': True, 'relax mask seams': True,
            'relax mask sharps': True, 'relax mask creases': True, 'relax mask pinned': False,
            'relax mask island': True, 'relax pressure': True, 'relax method': 'STEPS', 'relax steps': 2,
            'relax force multiplier': 1.5, 'relax strength': 0.5, 'relax falloff': 1.5,
            'relax edge length': True, 'relax face radius': True, 'relax face angles': True, 'relax face sides': False,
            'relax straight edges': True, 'relax correct flipped faces': True}


class RX:
    def __init__(self, rf):
        self.rf = rf
        self.tool = next(t for t in rf.rftools if t.name == 'Relax')
        rf.select_rftool(self.tool)
        self.opts = sys.modules['retopoflow.config.options'].options
        self.k = rf.unit_scaling_factor
        self.S = sys.modules['retopoflow.retopoflow.rfmesh.relax_solver']

    def scr(self, p):
        rgn, r3d = self.rf.actions.region, self.rf.actions.r3d
        return Vector(location_3d_to_region_2d(rgn, r3d, Vector(p) * self.k))

    def world_of(self, v):
        return Vector(self.rf.rftarget.xform.l2w_point(v.co)) / self.k

    def radius_px(self, cells, unit):
        return int(unit * cells / self.rf.drawing.get_dpi_mult())

    def stroke(self, at, *, frames=30, dt=1 / 30, sel_only=False, pressure=1.0, cancel=False, path=None, **opts):
        rf, tool = self.rf, self.tool
        o = self.opts
        for k, v in DEFAULTS.items(): o[k] = v                   # options are global and saved
        for k, v in opts.items(): o[k.replace('_', ' ')] = v
        P2 = sys.modules['retopoflow.addon_common.common.maths'].Point2D
        pts = path or [at] * frames
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        rf.actions.mouse = P2(pts[0]); rf.actions.pressure = pressure
        tool.sel_only = sel_only
        inspect.unwrap(type(tool).relax_enter)(tool)
        t = time.perf_counter()
        for p in pts:
            rf.actions.mouse = P2(p)
            tool.relax_step(Vector(p), dt)
        ms = (time.perf_counter() - t) * 1000
        if cancel:
            rf.undo_cancel(); problems = []
        else:
            problems = tool.relax_finish()
        inspect.unwrap(type(tool).relax_exit)(tool)
        rf.dirty()
        prof = dict(getattr(tool, 'last_stroke_profile', {}) or {})
        prof['ms_total'], prof['frames'] = ms, len(pts)
        return prof, problems

    def quality(self, indices=None):
        '''Distribution of the faces around the given vertex indices (indices survive RF undo).'''
        bm = self.rf.rftarget.bme
        bm.verts.ensure_lookup_table()
        verts = bm.verts if indices is None else [bm.verts[i] for i in indices]
        faces = {f for v in verts for f in v.link_faces}
        M = self.rf.rftarget.xform
        k = self.k
        return self.S.distribution(faces, lambda co: Vector(M.l2w_point(co)) / k)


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


def topo(rf):
    return sys.modules['retopoflow.retopoflow.rfmesh.relax_solver'].topology_signature(rf.rftarget.bme)


def flipped_up(rf):
    '''Faces whose world normal points down (the sources face +z / outwards here).'''
    return sum(1 for f in rf.rftarget.bme.faces if f.normal.z < 0)


def draw(name, rf, rx, before):
    from tests.common.raster import Canvas
    SHOTS.mkdir(parents=True, exist_ok=True)
    bm = rf.rftarget.bme
    W = 520
    l2w = lambda co: Vector(rf.rftarget.xform.l2w_point(co)) / rx.k
    pts = [l2w(v.co) for v in bm.verts] + [l2w(before[v.index]) for v in bm.verts]
    xs, ys = [p.x for p in pts], [p.y for p in pts]
    x0, x1, y0, y1 = min(xs) - 0.5, max(xs) + 0.5, min(ys) - 0.5, max(ys) + 0.5
    k = W / max(x1 - x0, y1 - y0)
    T = lambda p: ((p.x - x0) * k, (y1 - p.y) * k)
    cv = Canvas(W, W)
    for f in bm.faces:
        ps = [T(l2w(before[v.index])) for v in f.verts]
        for a, b in zip(ps, ps[1:] + ps[:1]): cv.line(a, b, (90, 96, 110))
    for f in bm.faces:
        ps = [T(l2w(v.co)) for v in f.verts]
        moved = any((v.co - before[v.index]).length > 1e-6 for v in f.verts)
        if moved: cv.polygon(ps, (0, 135, 255), 0.3)
        for a, b in zip(ps, ps[1:] + ps[:1]): cv.line(a, b, (201, 255, 217) if moved else (150, 156, 170))
    path = SHOTS / (name.replace(' ', '_') + '.png')
    cv.png(str(path))
    return str(path)


def brush_region(rx, center_world, cells):
    return [v.index for v in rx.rf.rftarget.bme.verts if (rx.world_of(v) - Vector(center_world)).length < cells]


# ----------------------------------------------------------------------------- phases

def phase_basic(rf):
    rx = RX(rf)
    depth = len(rf._undostack._undo)
    c = rx.scr((0, 0, 0))
    unit = (rx.scr((1, 0, 0)) - c).length
    base = dict(relax_radius=rx.radius_px(3.0, unit))
    region = brush_region(rx, (0, 0, 0), 2.0)
    t0 = topo(rf)
    q0 = rx.quality(region)
    z0 = {v.index: rx.world_of(v).z for v in rf.rftarget.bme.verts}
    for method in ('STEPS', 'RK4'):
        before = snapshot(rf)
        prof, problems = rx.stroke(tuple(c), frames=45, relax_method=method, **base)
        q1 = rx.quality(region)
        mv = moved_verts(rf, before)
        far = [v for v in mv if rx.world_of(v).length > 3.0 * 1.05]
        ok_valid, det = mesh_valid(rf)
        dz = max(abs(rx.world_of(v).z - z0[v.index]) for v in rf.rftarget.bme.verts)
        drawing = draw(f'relax_{method.lower()}', rf, rx, before)
        record(f'{method}: distribution improves under the brush only, offset to the source kept, mesh valid',
               q1['edge cv'] < q0['edge cv'] * 0.75 and q1['quad angle dev deg'] < q0['quad angle dev deg'] * 0.75
               and not far and ok_valid and not problems and dz < 1e-4 and topo(rf) == t0 and flipped_up(rf) == 0,
               {'edge cv': [round(q0['edge cv'], 4), round(q1['edge cv'], 4)],
                'angle dev': [round(q0['quad angle dev deg'], 2), round(q1['quad angle dev deg'], 2)],
                'moved': len(mv), 'far moved': len(far), 'offset change': round(dz, 6), 'valid': det,
                'ms per frame': round(prof['ms_total'] / prof['frames'], 2), 'drawing': drawing})
        rf.undo_pop()
    # frame-rate independence: 1.5 s at 30 fps vs at 120 fps
    res = []
    for fps in (30, 120):
        rx.stroke(tuple(c), frames=int(1.5 * fps), dt=1 / fps, **base)
        res.append(rx.quality(region)['edge cv'])
        rf.undo_pop()
    record('same relax for the same time at 30 or 120 frames per second', abs(res[0] - res[1]) < 0.25 * q0['edge cv'],
           {'edge cv': [round(x, 4) for x in res], 'before': round(q0['edge cv'], 4)})
    # pressure: half pressure relaxes less
    res = []
    for pr in (1.0, 0.3):
        rx.stroke(tuple(c), frames=8, pressure=pr, **base)
        res.append(rx.quality(region)['edge cv'])
        rf.undo_pop()
    record('pen pressure scales the relax (0.3 relaxes less than 1.0)', res[1] > res[0], {'edge cv': [round(x, 4) for x in res]})
    # cancel exact; one undo step
    before = snapshot(rf)
    rx.stroke(tuple(c), frames=20, cancel=True, **base)
    record('cancel restores the exact mesh', not moved_verts(rf, before, eps=0.0))
    rx.stroke(tuple(c), frames=20, **base)
    after = snapshot(rf)
    rf.undo_pop()
    undone = not moved_verts(rf, before, eps=0.0)
    rf.redo_pop()
    redone = not moved_verts(rf, after, eps=0.0)
    record('one undo step per stroke: undo restores, redo reapplies', undone and redone)
    rf.undo_pop()
    # moving brush (drag across) keeps the mesh valid
    before = snapshot(rf)
    path = [tuple(c + Vector((unit * 3 * math.cos(a / 6), unit * 3 * math.sin(a / 6)))) for a in range(40)]
    prof, problems = rx.stroke(None, path=path, **base)
    ok_valid, det = mesh_valid(rf)
    record('dragging the brush: mesh valid, no flipped faces, topology unchanged',
           ok_valid and not problems and flipped_up(rf) == 0 and topo(rf) == t0,
           {'moved': len(moved_verts(rf, before)), 'valid': det, 'drawing': draw('relax_drag', rf, rx, before)})
    rf.undo_pop()
    while len(rf._undostack._undo) > depth: rf.undo_pop()


def build_mask_scene():
    reset_scene()
    source_plate()
    def extra(bm, vs):
        n = len(vs) - 1
        x = vs[n][0].co.x + 0.4
        rnd = random.Random(3)
        isl = [[bm.verts.new((x + i + (rnd.uniform(-.3, .3) if 0 < i < 3 and 0 < j < 4 else 0), -2 + j, vs[0][0].co.z))
                for j in range(5)] for i in range(4)]
        for i in range(3):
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
    return target_grid(8, extra=extra, layers=True)


def attr_state(mesh):
    a = mesh.attributes
    def vals(name):
        if name not in a: return None
        return [round(d.value, 6) for d in a[name].data]
    return {'crease_vert': vals('crease_vert'), 'crease_edge': vals('crease_edge'),
            'seams': [e.use_seam for e in mesh.edges], 'sharp': vals('sharp_edge'), 'pin': 'pin' in a}


def phase_masks(rf):
    rx = RX(rf)
    depth = len(rf._undostack._undo)
    bm = rf.rftarget.bme
    T = rf.rftarget
    c = rx.scr((0, 0, 0))
    unit = (rx.scr((1, 0, 0)) - c).length
    base = dict(relax_radius=rx.radius_px(3.0, unit))
    near = lambda p: min(rf.rftarget.bme.verts, key=lambda v: (rx.world_of(v) - Vector(p)).length)   # live BMesh (undo replaces it)
    # selection ONLY / EXCLUDE
    v_sel = near((0, 0, 0))
    rf.deselect_all(); rf.select(T._wrap_bmvert(v_sel), only=True)
    before = snapshot(rf)
    rx.stroke(tuple(c), frames=20, relax_mask_selected='only', **base)
    mv = moved_verts(rf, before)
    record('selected ONLY: only the selected vertex moves', {v.index for v in mv} <= {v_sel.index}, {'moved': len(mv)})
    rf.undo_pop()
    before = snapshot(rf)
    rx.stroke(tuple(c), frames=20, relax_mask_selected='exclude', **base)
    record('selected EXCLUDE: the selected vertex stays', v_sel not in set(moved_verts(rf, before)))
    rf.undo_pop()
    rf.deselect_all()
    # pins
    v_pin = near((0.5, 0.5, 0))
    i_pin = v_pin.index
    rf.select(T._wrap_bmvert(v_pin), only=True); rf.pin_selected(); rf.deselect_all()
    bm = rf.rftarget.bme; bm.verts.ensure_lookup_table()
    before = snapshot(rf)
    rx.stroke(tuple(c), frames=20, **base)
    mv = {v.index for v in moved_verts(rf, before)}
    lay = rf.rftarget.bme.verts.layers.int.get('pin')
    pinned = sum(v[lay] for v in rf.rftarget.bme.verts) if lay else 0
    record('pinned vertex stays, its neighbours relax', pinned == 1 and i_pin not in mv and len(mv) > 4, {'moved': len(mv), 'pinned': pinned})
    rf.undo_pop()
    before = snapshot(rf)
    rx.stroke(tuple(c), frames=20, relax_mask_pinned=True, **base)
    record('Transform Pinned on: the pinned vertex relaxes too', i_pin in {v.index for v in moved_verts(rf, before)})
    rf.undo_pop()
    rf.unpin_all()
    # boundary EXCLUDE / SLIDE
    bm = rf.rftarget.bme
    edge_x = max(rx.world_of(v).x for v in bm.verts if abs(rx.world_of(v).y) < 4.1 and rx.world_of(v).x < 4.1)
    b_at = rx.scr((edge_x, 0, 0))
    bverts = [v.index for v in bm.verts if abs(rx.world_of(v).x - edge_x) < 1e-4]
    for mode in ('exclude', 'slide'):
        before = snapshot(rf)
        rx.stroke(tuple(b_at), frames=30, relax_mask_boundary=mode, relax_mask_island=True, **base)
        bm = rf.rftarget.bme; bm.verts.ensure_lookup_table()
        if mode == 'exclude':
            ok = all((bm.verts[i].co - before[i]).length == 0 for i in bverts)
        else:
            ok = all(abs(rx.world_of(bm.verts[i]).x - edge_x) < 1e-3 for i in bverts)
        record(f'boundary {mode.upper()}: boundary vertices ' + ('stay' if mode == 'exclude' else 'stay on the boundary line'), ok)
        rf.undo_pop()
    # island: brush at the right edge of the grid, island 0.4 to the right
    bm = rf.rftarget.bme
    isl_x = edge_x + 0.4
    isl = [v.index for v in bm.verts if rx.world_of(v).x > edge_x + 0.2]
    for on in (True, False):
        before = snapshot(rf)
        rx.stroke(tuple(rx.scr((edge_x - 0.1, 0, 0))), frames=20, relax_mask_island=on, **base)
        bm = rf.rftarget.bme; bm.verts.ensure_lookup_table()
        moved_isl = any((bm.verts[i].co - before[i]).length > 1e-6 for i in isl)
        record(f'island mask {"on: the other island is untouched" if on else "off: the other island relaxes too"}',
               (not moved_isl) if on else moved_isl)
        rf.undo_pop()
    while len(rf._undostack._undo) > depth: rf.undo_pop()


def phase_curved(rf):
    rx = RX(rf)
    src = bpy.data.objects['rx_source']
    dg = bpy.context.evaluated_depsgraph_get()
    bvh = BVHTree.FromObject(src, dg)
    def dist(v):
        p = rx.world_of(v)
        loc = bvh.find_nearest(p)[0]
        return (p - loc).length
    region = brush_region(rx, (0, 0, 5), 2.5)
    d0 = {v.index: dist(v) for v in rf.rftarget.bme.verts}
    q0 = rx.quality(region)
    c = rx.scr((0, 0, 5))
    unit = (rx.scr((1, 0, 5)) - c).length
    before = snapshot(rf)
    prof, problems = rx.stroke(tuple(c), frames=60, relax_radius=rx.radius_px(3.0, unit))
    q1 = rx.quality(region)
    dev = max(abs(dist(v) - d0[v.index]) for v in rf.rftarget.bme.verts)
    ok_valid, det = mesh_valid(rf)
    record('curved source (sphere): distribution improves, distance to the source unchanged',
           q1['edge cv'] < q0['edge cv'] * 0.75 and dev < 2e-3 and ok_valid and not problems,
           {'edge cv': [round(q0['edge cv'], 4), round(q1['edge cv'], 4)],
            'angle dev': [round(q0['quad angle dev deg'], 2), round(q1['quad angle dev deg'], 2)],
            'max change of source distance': round(dev, 6), 'source distance before (max)': round(max(d0.values()), 4),
            'valid': det, 'drawing': draw('relax_sphere', rf, rx, before)})
    rf.undo_pop()


def phase_occlusion(rf):
    rx = RX(rf)
    c = rx.scr((0, 0, 0))
    unit = (rx.scr((1, 0, 0)) - c).length
    base = dict(relax_radius=rx.radius_px(3.0, unit))
    bm = rf.rftarget.bme
    front = [v.index for v in bm.verts if rx.world_of(v).z > 0]
    back = [v.index for v in bm.verts if rx.world_of(v).z < 0]
    for occ in ('exclude', 'include'):
        before = snapshot(rf)
        rx.stroke(tuple(c), frames=20, relax_mask_occluded=occ, relax_mask_island=False, **base)
        bm = rf.rftarget.bme; bm.verts.ensure_lookup_table()
        mf = sum(1 for i in front if (bm.verts[i].co - before[i]).length > 1e-6)
        mb = sum(1 for i in back if (bm.verts[i].co - before[i]).length > 1e-6)
        zs_ok = all(rx.world_of(bm.verts[i]).z > 0 for i in front) and all(rx.world_of(bm.verts[i]).z < 0 for i in back)
        ok = mf > 0 and zs_ok and ((mb == 0) if occ == 'exclude' else (mb > 0))
        record(f'occluded {occ.upper()}: ' + ('only the front sheet relaxes' if occ == 'exclude' else 'the back sheet relaxes too')
               + ', no vertex changes side', ok, {'front moved': mf, 'back moved': mb})
        rf.undo_pop()


def phase_transform(rf):
    rx = RX(rf)
    c = rx.scr((0, 0, 0))
    unit = (rx.scr((1, 0, 0)) - c).length
    region = brush_region(rx, (0, 0, 0), 2.5)
    q0 = rx.quality(region)
    t0 = topo(rf)
    rx.stroke(tuple(c), frames=60, relax_radius=rx.radius_px(4.0, unit))
    q1 = rx.quality(region)
    ok_valid, det = mesh_valid(rf)
    record('scaled (1, 2, 0.5) + rotated target: world-space distribution improves, mesh valid',
           q1['edge cv'] < q0['edge cv'] and ok_valid and topo(rf) == t0 and flipped_up(rf) == 0,
           {'edge cv': [round(q0['edge cv'], 4), round(q1['edge cv'], 4)], 'valid': det})
    rf.undo_pop()


def phase_mirror(rf):
    rx = RX(rf)
    bm = rf.rftarget.bme
    plane = [v.index for v in bm.verts if abs(rx.world_of(v).x) < 1e-4]
    c = rx.scr((0.5, 0, 0))
    unit = (rx.scr((1.5, 0, 0)) - c).length
    rx.stroke(tuple(c), frames=40, relax_radius=rx.radius_px(3.0, unit), relax_mask_boundary='include')
    bm = rf.rftarget.bme; bm.verts.ensure_lookup_table()
    on_plane = all(abs(rx.world_of(bm.verts[i]).x) < 1e-4 for i in plane)
    crossed = [v.index for v in bm.verts if rx.world_of(v).x < -1e-4]
    record('mirror X: plane vertices stay on the plane, nothing crosses it', on_plane and not crossed,
           {'plane verts': len(plane), 'crossed': len(crossed)})
    rf.undo_pop()


def phase_dense(rf, n_verts):
    rx = RX(rf)
    tool = rx.tool
    c = rx.scr((0, 0, 0))
    unit = (rx.scr((1, 0, 0)) - c).length
    win, area, region = view3d()
    def redraw():
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
    redraw(); redraw()
    t = time.perf_counter()
    for _ in range(5): redraw()
    results['profile'][f'{n_verts} verts idle redraw ms'] = round((time.perf_counter() - t) * 1000 / 5, 2)
    o = rx.opts
    out = {}
    P2 = sys.modules['retopoflow.addon_common.common.maths'].Point2D
    for method in ('STEPS', 'RK4'):
        for k, v in DEFAULTS.items(): o[k] = v
        o['relax method'] = method
        o['relax radius'] = 60
        path = [c + Vector((40 * math.cos(a / 5), 40 * math.sin(a / 5))) for a in range(16)]
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        rf.actions.mouse = P2(path[0]); rf.actions.pressure = 1.0
        tool.sel_only = False
        t = time.perf_counter()
        inspect.unwrap(type(tool).relax_enter)(tool)
        enter_ms = (time.perf_counter() - t) * 1000
        redraw()
        step_ms = draw_ms = 0.0
        for p in path:
            rf.actions.mouse = P2(p)
            t = time.perf_counter(); tool.relax_step(Vector(p), 1 / 30); step_ms += (time.perf_counter() - t) * 1000
            t = time.perf_counter(); redraw(); draw_ms += (time.perf_counter() - t) * 1000
        sp = rf.rftarget_draw.split
        dyn = {v.index for v in sp['dynamic verts']} if sp else set()
        stale = sum(1 for v in tool._rx_stroke.touched if v.is_valid and v.index not in dyn)
        problems = tool.relax_finish()
        inspect.unwrap(type(tool).relax_exit)(tool)
        rf.dirty()
        prof = tool.last_stroke_profile
        n = len(path)
        out[method] = {'press ms': round(enter_ms, 1), 'frame ms (relax)': round(step_ms / n, 2), 'redraw ms': round(draw_ms / n, 2),
                       'frame + redraw ms': round((step_ms + draw_ms) / n, 2),
                       'candidates ms': round(prof['candidates'] / n, 2), 'masks ms': round(prof['masks'] / n, 2),
                       'solve ms': round(prof['solve'] / n, 2), 'write ms': round(prof['write'] / n, 2),
                       'moved': prof['moved'], 'moved outside dynamic buffers': stale}
        ok_valid, det = mesh_valid(rf)
        rf.undo_pop(); redraw()
        if not ok_valid or problems or stale: out[method]['invalid'] = [det, problems, stale]
    results['profile'][f'{n_verts} verts'] = out
    record(f'dense {n_verts} verts: valid, time per frame measured', all('invalid' not in v for v in out.values()),
           {m: v['frame + redraw ms'] for m, v in out.items()})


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


PHASES = set(os.environ.get('RF_RX_PHASES', 'basic,masks,curved,occlusion,transform,mirror,dense').split(','))


def driver():
    if 'basic' in PHASES:
        def mk():
            reset_scene(); source_plate(); return target_grid(10)
        yield from session(mk, phase_basic)
    if 'masks' in PHASES:
        state = {}
        def mk2():
            tgt = build_mask_scene()
            state['before'] = attr_state(tgt.data)
            return tgt
        def body2(rf):
            phase_masks(rf)
            rf.unpin_all()
            rf.deselect_all()
            for name in ('PolyPen', 'Tweak', 'Relax'):
                rf.select_rftool(next(t for t in rf.rftools if t.name == name))
        yield from session(mk2, body2)
        tgt = bpy.data.objects['rx_target']
        if tgt.mode == 'EDIT': bpy.ops.object.mode_set(mode='OBJECT')
        after, b = attr_state(tgt.data), state['before']
        record('crease / seam / sharp data identical after relax strokes, undo, tool switching, session end',
               after['crease_vert'] == b['crease_vert'] and after['crease_edge'] == b['crease_edge']
               and after['seams'] == b['seams'] and after['sharp'] == b['sharp'])
        record("no 'pin' attribute left on the mesh (nothing pinned at the end)", not after['pin'] and not b['pin'])
    if 'curved' in PHASES:
        def mk3():
            reset_scene(); source_sphere(5.0)
            def onto(p):
                q = Vector((p.x, p.y, 0))
                return Vector((p.x, p.y, math.sqrt(max(0.0, 5.02 ** 2 - q.length_squared))))   # 0.02 above
            return target_grid(8, spacing=0.6, onto=onto, jitter=0.3)
        yield from session(mk3, phase_curved, dist=14.0, loc=(0, 0, 5))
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
            reset_scene(); source_plate(); return target_grid(10, scale=(1, 2, 0.5), rotz=25, z=0.04)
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
        for k, v in DEFAULTS.items(): o[k] = v
        o['relax radius'] = 50
        o.clean(force=True)
    except Exception:
        pass
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('RX_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
