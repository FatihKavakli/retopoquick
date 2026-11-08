"""G: PolyStrips stroke scenarios of HOTFIX 13A (Issues 3 / 4) in a live RetopoFlow session.

    blender --factory-startup --python tests/gui/gui_polystrips_hotfix.py -- --out tests/_out/polystrips_hotfix.json

The real stroke handler (PolyStrips.new_brushstroke) with synthetic screen strokes over a flat
source, top view. Every scenario starts from the same state (undo) and checks the result with
the shared validation (topology_check) plus scenario-specific expectations:
endpoint start, interior start, reversed stroke, repeated identical stroke, sideways overlap,
T junction from a strip's interior, alongside a boundary, uneven quads (snapped width),
connecting two previously generated strips, Mirror X with clipping (crossing / near the plane),
non-uniform object transform. Writes JSON; exits Blender.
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'polystrips_hotfix.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def make_scene(*, mirror=False, scale=(1, 1, 1), rotz=0.0, uneven=False):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=70, y_segments=40, size=1.0)
    bmesh.ops.scale(bm, vec=(7.0, 4.0, 1.0), verts=bm.verts)
    me = bpy.data.meshes.new('ps_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('ps_source', me)
    bpy.context.scene.collection.objects.link(src)
    bm = bmesh.new()
    if uneven:
        # two existing quads with different edge lengths facing each other (x = 3.0 and x = 5.0)
        for x0, x1, h in ((2.6, 3.0, 0.15), (5.0, 5.4, 0.4)):
            vs = [bm.verts.new(p) for p in ((x0, -h, 0), (x1, -h, 0), (x1, h, 0), (x0, h, 0))]
            bm.faces.new(vs)
    else:
        # one far-away quad (an empty target cannot start a session)
        vs = [bm.verts.new(p) for p in ((6.0, 3.0, 0), (6.2, 3.0, 0), (6.2, 3.2, 0), (6.0, 3.2, 0))]
        bm.faces.new(vs)
    bm.normal_update()
    me = bpy.data.meshes.new('ps_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('ps_target', me)
    bpy.context.scene.collection.objects.link(tgt)
    tgt.scale = scale
    tgt.rotation_euler = (0, 0, math.radians(rotz))
    if mirror:
        m = tgt.modifiers.new('Mirror', 'MIRROR')
        m.use_axis = (True, False, False)
        m.use_clip = True
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    r3d.view_rotation = Quaternion((1, 0, 0, 0))
    r3d.view_location = (1.5, 0.0, 0.0)
    r3d.view_distance = 6.0
    return tgt


class Session:
    def __init__(self, rf):
        self.rf = rf
        self.tool = next(t for t in rf.rftools if t.name == 'PolyStrips')
        self.opts = sys.modules['retopoflow.config.options'].options
        self.maths = sys.modules['retopoflow.addon_common.common.maths']
        self.TC = sys.modules['retopoflow.retopoflow.rfmesh.topology_check']
        self.ST = sys.modules['retopoflow.retopoflow.rfmesh.strip_ops']
        rf.select_rftool(self.tool)
        self.to_world, self.to_local, self.project, self.normal = self.tool._ps_space()
        rgn, r3d = rf.actions.region, rf.actions.r3d
        self.rgn, self.r3d = rgn, r3d
        p0 = location_3d_to_region_2d(rgn, r3d, Vector((0, 0, 0)))
        p1 = location_3d_to_region_2d(rgn, r3d, Vector((1, 0, 0)))
        self.px_per_unit = (p1 - p0).length
        self.dpi = rf.drawing.get_dpi_mult()
        self.k = rf.unit_scaling_factor          # RF scales the scene while it runs: test values are user units

    def scr(self, w):
        return location_3d_to_region_2d(self.rgn, self.r3d, Vector(w))

    def stroke_world(self, pts, n=50):
        """Screen points along the world polyline `pts` (z = 0)."""
        out = []
        for a, b in zip(pts, pts[1:]):
            a, b = Vector((*a, 0)) * self.k, Vector((*b, 0)) * self.k
            for i in range(n):
                out.append(self.scr(a + (b - a) * i / n))
        out.append(self.scr(Vector((*pts[-1], 0)) * self.k))
        return out

    def set_width(self, w):
        self.tool.rfwidgets['brushstroke'].radius = w * self.k * self.px_per_unit / (2 * self.dpi)

    def sig(self, f):
        return frozenset(tuple(round(c, 5) for c in self.to_world(v.co)) for v in f.verts)

    def stroke(self, pts, method='SNAPPED'):
        rf = self.rf
        self.opts['polystrips size method'] = method
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        before = {self.sig(f) for f in rf.rftarget.bme.faces}
        rf.overlays.clear()
        w = self.tool.rfwidgets['brushstroke']
        w.stroke2D = [self.maths.Point2D(p) for p in self.stroke_world(pts)]
        self.tool.new_brushstroke()
        rf.dirty()
        bm = rf.rftarget.bme
        new = [f for f in bm.faces if self.sig(f) not in before]
        return new, rf.overlays.get('error')

    def problems(self, faces):
        mm = self.rf.rftarget.mirror_mod
        axes = tuple(a for a in 'xyz' if getattr(mm, a))
        th = mm.symmetry_threshold * self.rf.rftarget.unit_scaling_factor / 2.0 * 1.01 + 1e-9
        return self.TC.check(self.rf.rftarget.bme, faces, to_world=self.to_world, mirror_axes=axes, mirror_threshold=th)

    def whole_mesh_ok(self):
        bm = self.rf.rftarget.bme
        return self.TC.check(bm, list(bm.faces), to_world=self.to_world, overlap=True)

    def widths(self, faces):
        try:
            left, right = self.ST.strip_rails(faces)
        except Exception:
            return []
        return [(self.to_world(a.co) - self.to_world(b.co)).length / self.k for a, b in zip(left, right)]

    def shares_verts_with(self, new, faces_ref):
        ref = {v for f in faces_ref for v in f.verts if f.is_valid}
        return len({v for f in new for v in f.verts} & ref)

    def faces_where(self, pred):
        return [f for f in self.rf.rftarget.bme.faces if pred(f)]


def record(name, ok, detail):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail)


def wx(S, f):
    """World center x/y of a face."""
    c = sum((S.to_world(v.co) for v in f.verts), Vector()) / len(f.verts)
    return c


def run_strip_scenarios(S, label, W=0.4):
    """Scenarios around a first strip S1 from (-2, 0) to (0, 0), each undone afterwards."""
    rf = S.rf
    S.set_width(W)
    s1, msg = S.stroke([(-2, 0), (0, 0)], 'BRUSH')
    p = S.problems(s1)
    record(f'{label}: first strip', s1 and not p, {'faces': len(s1), 'problems': p, 'msg': msg})
    if not s1: return
    depth = len(rf._undostack._undo)
    s1_sigs = {S.sig(f) for f in s1}
    S1 = lambda: [f for f in rf.rftarget.bme.faces if S.sig(f) in s1_sigs]
    w1 = sum(S.widths(S1())) / max(len(S.widths(S1())), 1)
    def reset():
        while len(rf._undostack._undo) > depth: rf.undo_pop()
        rf.deselect_all()

    # endpoint start: from the end edge outward (snapped: same width as the strip it extends)
    new, msg = S.stroke([(0.0, 0), (2, 0)])
    p = S.problems(new)
    ws = S.widths(new)
    record(f'{label}: endpoint start', new and not p and S.shares_verts_with(new, S1()) == 2
           and ws and all(abs(w - w1) < 0.05 * w1 for w in ws),
           {'faces': len(new), 'problems': p, 'width': [round(w, 3) for w in ws[:3]], 'strip width': round(w1, 3), 'msg': msg})
    reset()

    # interior start: begins over the middle of S1, continues past its end
    new, msg = S.stroke([(-1.2, 0), (2, 0)])
    p = S.problems(new)
    minx = min((S.to_world(v.co).x / S.k for f in new for v in f.verts), default=None)
    record(f'{label}: interior start (trimmed, attached at the end edge)', new and not p and S.shares_verts_with(new, S1()) == 2
           and minx is not None and minx > -0.02 and not S.whole_mesh_ok(),
           {'faces': len(new), 'problems': p, 'min x': minx and round(minx, 3), 'msg': msg})
    reset()

    # reversed: from outside, ending inside S1
    new, msg = S.stroke([(2, 0), (-0.6, 0)])
    p = S.problems(new)
    record(f'{label}: reversed stroke ending inside the strip', new and not p and S.shares_verts_with(new, S1()) == 2,
           {'faces': len(new), 'problems': p, 'msg': msg})
    reset()

    # repeated identical stroke: nothing new, existing strip selected
    nf = len(rf.rftarget.bme.faces)
    new, msg = S.stroke([(-2, 0), (0, 0)], 'BRUSH')
    sel = [f for f in rf.rftarget.bme.faces if f.select]
    record(f'{label}: repeated identical stroke creates nothing (reuses the strip)',
           not new and len(rf.rftarget.bme.faces) == nf and {S.sig(f) for f in sel} == s1_sigs and msg,
           {'new': len(new), 'selected': len(sel), 'msg': msg})
    reset()

    # sideways overlap: parallel stroke 0.7 widths beside S1 (its quads would cover half of S1)
    nf = len(rf.rftarget.bme.faces)
    new, msg = S.stroke([(-2, 0.7 * w1), (0, 0.7 * w1)], 'BRUSH')
    # M16A: not refused: the nearest valid strip (beside S1, sharing its boundary) is built instead
    p = S.problems(new)
    record(f'{label}: overlapping parallel stroke builds the nearest valid strip beside it (no overlap)',
           new and not p and not S.whole_mesh_ok() and S.shares_verts_with(new, S1()) >= 2,
           {'new': len(new), 'problems': p, 'adjusted': getattr(S.tool, 'ps_last_adjustment', None), 'msg': msg})
    reset()

    # T junction: from the interior of S1, perpendicular (attaches to a side edge)
    new, msg = S.stroke([(-1.0, 0.0), (-1.0, 1.6)])
    p = S.problems(new)
    record(f'{label}: T junction from the strip interior attaches to its side', new and not p and S.shares_verts_with(new, S1()) == 2,
           {'faces': len(new), 'problems': p, 'msg': msg})
    reset()

    # alongside the boundary of S1
    S.opts['polystrips alongside'] = True
    new, msg = S.stroke([(-1.9, 0.5 * w1 + 0.05), (-0.1, 0.5 * w1 + 0.05)], 'BRUSH')
    S.opts['polystrips alongside'] = False
    p = S.problems(new)
    record(f'{label}: alongside the strip boundary', new and not p and S.shares_verts_with(new, S1()) >= 3,
           {'faces': len(new), 'problems': p, 'msg': msg})
    reset()

    # connecting two previously generated strips: S2 up from S1's end, then S3 from S2's end back to S1's start
    # S2 leaves S1's end edge outward, then turns up (leaving parallel to the end edge would fold the
    # first quad: the validation rejects that, see the folded-start scenario)
    s2, s2msg = S.stroke([(0.0, 0), (1.0, 0), (1.0, 1.6)])
    s2_sigs = {S.sig(f) for f in s2}
    # from inside S2's last quad, around, down into S1 through its side
    new, msg = S.stroke([(1.0, 1.4), (1.0, 2.4), (-1.0, 2.4), (-1.0, -0.05)])
    S2 = [f for f in rf.rftarget.bme.faces if S.sig(f) in s2_sigs]
    p = S.problems(new)
    record(f'{label}: strip connecting previously generated strips', s2 and new and not p
           and S.shares_verts_with(new, S2) == 2 and S.shares_verts_with(new, S1()) == 2 and not S.whole_mesh_ok(),
           {'s2': len(s2), 's2 msg': s2msg, 'faces': len(new), 'problems': p, 'msg': msg, 'mesh': S.whole_mesh_ok()[:2]})
    reset()

    # folded start: a strip leaving an end edge parallel to it would fold its first quad -> rejected
    nf = len(rf.rftarget.bme.faces)
    new, msg = S.stroke([(0.0, 0), (0.0, 0.05), (0.0, 1.6)])
    record(f'{label}: folded start (parallel to the end edge): no folded quad (nearest valid strip, or feedback)',
           not S.whole_mesh_ok() and ((new and not S.problems(new)) or (not new and msg)),
           {'new': len(new), 'adjusted': getattr(S.tool, 'ps_last_adjustment', None), 'msg': msg})
    reset()


def coverage(S, pts):
    S.rf._draw_count += 1
    S.rf.get_accel_visible(force=True)
    mp = S.maths
    return ''.join('#' if S.tool._ps_face_at(mp.Point2D(p)) is not None else ('.' if p is not None else ' ')
                   for p in S.stroke_world(pts, 25))


def run_edge_only(S, W=0.4):
    '''M16A: face-less (edge-only) topology is continued by PolyStrips.'''
    rf = S.rf
    O = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    maths = sys.modules['retopoflow.addon_common.common.maths']
    opts = sys.modules['retopoflow.config.options'].options
    S.set_width(W)
    depth = len(rf._undostack._undo)
    def wire(points):
        rf.undo_push('wire chain')
        bm = rf.rftarget.bme
        vs = [O.create_vert(bm, Vector(rf.rftarget.xform.w2l_point(maths.Point((x * S.k, y * S.k, 0.0))))) for x, y in points]
        for a, b2 in zip(vs, vs[1:]): O.create_edge(bm, a, b2)
        rf.dirty()
        return [tuple(round(c, 5) for c in S.to_world(v.co)) for v in vs]
    def uses(new, keys):
        got = {tuple(round(c, 5) for c in S.to_world(v.co)) for f in new for v in f.verts}
        return len(got & set(keys))
    def reset():
        while len(rf._undostack._undo) > depth: rf.undo_pop()
        rf.deselect_all()
    # A: a chain of wire edges (no faces at all) continued alongside
    opts['polystrips alongside'] = True
    keys = wire([(-2 + 0.5 * i, 1.0) for i in range(5)])
    new, msg = S.stroke([(-2, 1.25), (0, 1.25)], 'BRUSH')
    record('edge-only A: a chain of face-less edges is continued (strip alongside it)',
           len(new) == 4 and not S.problems(new) and uses(new, keys) == 5, {'faces': len(new), 'chain verts used': uses(new, keys), 'msg': msg})
    reset()
    # C: an edge chain next to existing faces, continued from either side
    s1, _ = S.stroke([(-2, 0), (0, 0)], 'BRUSH')
    keys = wire([(-2 + 0.5 * i, -1.0) for i in range(5)])
    sides = []
    for y in (-0.75, -1.25):
        nf = len(rf.rftarget.bme.faces)
        new, msg = S.stroke([(-2, y), (0, y)], 'BRUSH')
        sides.append((len(new), uses(new, keys), not S.problems(new) and not S.whole_mesh_ok()))
        rf.undo_pop()
    record('edge-only C: a chain beside existing faces is continued from either side',
           all(n == 4 and u == 5 and ok for n, u, ok in sides), {'sides (faces, chain verts, valid)': sides})
    reset()
    # D: a strip starting at a single face-less edge attaches to it
    opts['polystrips alongside'] = False
    keys = wire([(3.0, -W / 2), (3.0, W / 2)])
    new, msg = S.stroke([(3.0, 0.0), (5.0, 0.0)], 'SNAPPED')
    record('edge-only D: a strip started on a face-less edge attaches to it',
           new and not S.problems(new) and uses(new, keys) == 2, {'faces': len(new), 'edge verts used': uses(new, keys), 'msg': msg})
    reset()


def run_uneven(S):
    rf = S.rf
    S.set_width(0.3)
    depth = len(rf._undostack._undo)
    new, msg = S.stroke([(3.0, 0), (5.0, 0)])
    p = S.problems(new)
    ws = S.widths(new)
    steps = [b / a for a, b in zip(ws, ws[1:])] if len(ws) > 1 else []
    record('uneven quads: snapped width interpolates 0.3 -> 0.8, both ends attached',
           new and not p and ws and abs(ws[0] - 0.3) < 0.01 and abs(ws[-1] - 0.8) < 0.01 and all(0.75 < r < 1.35 for r in steps),
           {'faces': len(new), 'problems': p, 'widths': [round(w, 3) for w in ws], 'msg': msg})
    while len(rf._undostack._undo) > depth: rf.undo_pop()
    new, msg = S.stroke([(2.8, 0), (5.2, 0)], 'BRUSH')        # starts/ends inside the existing quads
    p = S.problems(new)
    ws = S.widths(new)
    steps = [b / a for a, b in zip(ws, ws[1:])] if len(ws) > 1 else []
    record('uneven quads: stroke from inside one quad into the other (brush width, eased ends)',
           new and not p and ws and abs(ws[0] - 0.3) < 0.01 and abs(ws[-1] - 0.8) < 0.01 and all(0.6 < r < 1.6 for r in steps),
           {'faces': len(new), 'problems': p, 'widths': [round(w, 3) for w in S.widths(new)], 'msg': msg})
    while len(rf._undostack._undo) > depth: rf.undo_pop()


def run_mirror(S):
    rf = S.rf
    W = 0.4
    S.set_width(W)
    depth = len(rf._undostack._undo)
    th = rf.rftarget.mirror_mod.symmetry_threshold * rf.rftarget.unit_scaling_factor / 2.0
    # crossing the plane: stroke from +x to -x
    new, msg = S.stroke([(1.5, 1.0), (-1.0, 1.0)], 'BRUSH')
    p = S.problems(new)
    xs = [v.co.x for f in new for v in f.verts]
    on_plane = [x for x in xs if abs(x) <= th * 1.01]
    record('mirror X clip: stroke crossing the plane stops on it', new and not p and min(xs) >= -th * 1.01 and len(on_plane) >= 2,
           {'faces': len(new), 'problems': p, 'min local x': round(min(xs), 5) if xs else None, 'on plane': len(on_plane), 'msg': msg})
    while len(rf._undostack._undo) > depth: rf.undo_pop()
    # near the plane: parallel to it, 0.3 widths away (the far rail would cross)
    new, msg = S.stroke([(0.3 * W, -1.5), (0.3 * W, 0.5)], 'BRUSH')
    p = S.problems(new)
    xs = [v.co.x for f in new for v in f.verts]
    record('mirror X clip: strip along the plane keeps its vertices on the real side', new and not p and min(xs) >= -th * 1.01,
           {'faces': len(new), 'problems': p, 'min local x': round(min(xs), 5) if xs else None, 'msg': msg})
    while len(rf._undostack._undo) > depth: rf.undo_pop()


def driver():
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    opts = sys.modules['retopoflow.config.options'].options
    saved = {k: opts[k] for k in ('polystrips size method', 'polystrips alongside')}
    phases = [
        ('plain', {}),
        ('non-uniform transform', {'scale': (1.6, 0.7, 1.0), 'rotz': 20.0}),
        ('uneven', {'uneven': True}),
        ('mirror', {'mirror': True}),
    ]
    for name, kw in phases:
        make_scene(**kw)
        yield 0.3
        win, area, region = view3d()
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
        t0 = time.time()
        while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
            if time.time() - t0 > 120: raise RuntimeError('RF did not load')
            yield 0.2
        rf = RF.instance
        yield 0.5
        opts['polystrips alongside'] = False
        try:
            S = Session(rf)
            if name in ('plain', 'non-uniform transform'):
                run_strip_scenarios(S, name)
                if name == 'plain': run_edge_only(S)
            elif name == 'uneven':
                run_uneven(S)
            else:
                run_mirror(S)
        except Exception:
            results['errors'].append(f'{name}: ' + traceback.format_exc())
        for k, v in saved.items(): opts[k] = v
        rf.done(cancel=True)
        t0 = time.time()
        while RF.instance and time.time() - t0 < 30: yield 0.2
        yield 0.3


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
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('PS_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
