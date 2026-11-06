"""G: Contours (M14) in a live RetopoFlow session: the real line-cut handler for every method.

    blender --factory-startup --python tests/gui/gui_contours.py -- --out tests/_out/gui_contours.json

Sources (one scene per phase): a cylinder (axis X, seen from the front), a box (sharp corners),
a cylinder made of two disconnected halves, and a dense cylinder. For each method (Walk, SDF,
Fast) a cut stroke across the source must give a closed loop of `count` vertices lying on the
source. Then, with Walk / SDF: extension of the selected loop with 2 in-between cuts (faces and
rows), twist +1 step, segment count change, curvature placement on the box (corners as
vertices), a cut over existing faces (loop cut). Times per method are recorded.
Writes JSON (scenarios like the other G scripts); exits Blender.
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_contours.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def source(kind):
    bm = bmesh.new()
    if kind == 'box':
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(4.0, 1.2, 0.8), verts=bm.verts)
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=4, use_grid_fill=True)
    else:
        segs, rings = (512, 256) if kind == 'dense' else (48, 16)
        bmesh.ops.create_cone(bm, cap_ends=True, segments=segs, radius1=0.6, radius2=0.6, depth=4.0)
        side = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-6]
        bmesh.ops.subdivide_edges(bm, edges=side, cuts=rings - 1, use_grid_fill=True)
        bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=__import__('mathutils').Matrix.Rotation(math.pi / 2, 3, 'Y'))
        if kind == 'halves':
            geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
            bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, 0, 0), plane_no=(0, 0, 1))
            es = [e for e in bm.edges if all(abs(v.co.z) < 1e-6 for v in e.verts)]
            bmesh.ops.split_edges(bm, edges=es)
            for v in bm.verts:
                side_z = sum(f.calc_center_median().z for f in v.link_faces)
                v.co.z += 0.004 if side_z > 0 else -0.004
    me = bpy.data.meshes.new('ct_source'); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new('ct_source', me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_scene(kind):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    src = source(kind)
    me = bpy.data.meshes.new('ct_target')
    tgt = bpy.data.objects.new('ct_target', me)
    bm = bmesh.new()
    vs = [bm.verts.new(p) for p in ((5, 5, 5), (5.1, 5, 5), (5.1, 5.1, 5))]     # far away (a target needs geometry)
    bm.faces.new(vs); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'          # (a cut plane is then x = const: exact expected corners)
    r3d.view_rotation = Quaternion((math.cos(math.pi / 4), math.sin(math.pi / 4), 0, 0))      # front view (looking +Y)
    r3d.view_location = (0.0, 0.0, 0.0)
    r3d.view_distance = 7.0
    return src


def record(name, ok, detail):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail)


class S:
    def __init__(self, rf):
        self.rf = rf
        self.tool = next(t for t in rf.rftools if t.name == 'Contours')
        rf.select_rftool(self.tool)
        self.opts = sys.modules['retopoflow.config.options'].options
        self.maths = sys.modules['retopoflow.addon_common.common.maths']
        self.k = rf.unit_scaling_factor
        self.rgn, self.r3d = rf.actions.region, rf.actions.r3d

    def scr(self, p):
        return location_3d_to_region_2d(self.rgn, self.r3d, Vector(p) * self.k)

    def cut(self, x, z0=-1.2, z1=1.2):
        """A stroke across the source at world x (user units), vertical on screen."""
        rf = self.rf
        rf._draw_count += 1
        rf.get_accel_visible(force=True)
        a, b = self.scr((x, 0, z0)), self.scr((x, 0, z1))
        w = self.tool.rfwidgets['cut']
        w.line2D = [self.maths.Point2D(a), self.maths.Point2D(b)]
        before = set(rf.rftarget.bme.verts)
        t = time.perf_counter()
        self.tool.new_line()
        ms = (time.perf_counter() - t) * 1000
        rf.dirty()
        bm = rf.rftarget.bme
        new = [v for v in bm.verts if v not in before]
        return new, ms

    def on_surface(self, verts):
        rf = self.rf
        errs = []
        for v in verts:
            w = rf.rftarget.xform.l2w_point(v.co)
            p = rf.nearest_sources_Point(w)[0]
            errs.append((Vector(p) - Vector(w)).length / self.k if p is not None else 1e9)
        return max(errs) if errs else None

    def sel_loops(self):
        U = sys.modules['retopoflow.retopoflow.rftool_contours.contours_utils']
        return U.find_loops(self.rf.get_selected_edges())


def run(rf, kind):
    s = S(rf)
    opts = s.opts
    saved = {k: opts[k] for k in ('contours method', 'contours count', 'contours cuts', 'contours placement',
                                  'contours refinement', 'contours sdf grid size')}
    opts['contours count'] = 16
    opts['contours cuts'] = 0
    opts['contours placement'] = 'UNIFORM'
    opts['contours sdf grid size'] = 0.02
    depth = len(rf._undostack._undo)
    try:
        for method in ('WALK', 'SDF', 'FAST'):
            opts['contours method'] = method
            new, ms = s.cut(0.3)
            loops = s.sel_loops()
            err = s.on_surface(new)
            expect_closed = not (kind == 'halves' and method == 'WALK')
            info = getattr(s.tool, 'ct_last_info', {})
            if expect_closed:
                ok = len(new) == 16 and len(loops) == 1 and err is not None and err < 0.01
            else:
                ok = len(new) == 0 or not info.get('closed', True)        # Walk stops at the split
            record(f'{kind}: {method} cut', ok, {'new verts': len(new), 'loops': len(loops), 'max dist to source': err and round(err, 5),
                                                 'ms': round(ms, 1), 'section': {k: (round(v, 3) if isinstance(v, float) else v) for k, v in info.items()}})
            while len(rf._undostack._undo) > depth: rf.undo_pop()
            rf.deselect_all()

        if kind in ('cylinder', 'box'):
            for method in ('WALK', 'SDF'):
                opts['contours method'] = method
                # extension with in-between cuts
                first, _ = s.cut(-0.8)
                opts['contours cuts'] = 2
                second, _ = s.cut(0.8)
                bm = rf.rftarget.bme
                faces = [f for f in bm.faces if all(v in set(first) | set(second) or v not in set(bm.verts) or True for v in f.verts)]
                nf = len(bm.faces) - 1                     # (the far-away triangle)
                record(f'{kind}: {method} extension with 2 in-between cuts', len(first) == 16 and len(second) == 16 * 3 and nf == 16 * 3,
                       {'first': len(first), 'second+rows': len(second), 'faces': nf})
                opts['contours cuts'] = 0
                while len(rf._undostack._undo) > depth: rf.undo_pop()
                rf.deselect_all()
            # twist +1 step on a free loop
            opts['contours method'] = 'WALK'
            new, _ = s.cut(0.0)
            pos0 = [v.co.copy() for v in new]
            s.tool.twist_selected(1)
            moved = [(v.co - p).length for v, p in zip(new, pos0)]
            step = sum((pos0[i] - pos0[(i + 1) % 16]).length for i in range(16)) / 16
            record(f'{kind}: twist +1 step', new and all(abs(m - step) < step * 0.5 for m in moved) and s.on_surface(new) < 0.01,
                   {'mean move': round(sum(moved) / len(moved), 4), 'step': round(step, 4)})
            # segment count change
            s.tool.change_count(delta=4)
            loops = s.sel_loops()
            record(f'{kind}: segment count +4', loops and len(loops[0]) == 20, {'loop verts': len(loops[0]) if loops else None})
            while len(rf._undostack._undo) > depth: rf.undo_pop()
            rf.deselect_all()
            # cut over existing faces (loop cut between two loops)
            a, _ = s.cut(-0.8)
            b, _ = s.cut(0.8)
            rf.deselect_all()
            nv = len(rf.rftarget.bme.verts)
            mid, _ = s.cut(0.0)
            record(f'{kind}: cut over existing faces inserts a loop', len(rf.rftarget.bme.verts) == nv + 16,
                   {'new verts': len(rf.rftarget.bme.verts) - nv})
            while len(rf._undostack._undo) > depth: rf.undo_pop()
            rf.deselect_all()

        if kind == 'box':
            # curvature placement: the 4 corners of the box section become vertices
            opts['contours method'] = 'WALK'
            opts['contours placement'] = 'CURVATURE'
            new, _ = s.cut(0.3)
            co = [rf.rftarget.xform.l2w_point(v.co) / s.k for v in new]
            corners = [Vector((0.3, y * 0.6, z * 0.4)) for y in (-1, 1) for z in (-1, 1)]
            cerr = max(min((Vector(c) - Vector(p)).length for p in co) for c in corners) if co else None
            opts['contours placement'] = 'UNIFORM'
            record('box: curvature placement keeps the 4 corners', cerr is not None and cerr < 1e-4, {'corner error': cerr})
            while len(rf._undostack._undo) > depth: rf.undo_pop()
    finally:
        for k, v in saved.items(): opts[k] = v


def driver():
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    for kind in ('cylinder', 'box', 'halves', 'dense'):
        make_scene(kind)
        yield 0.3
        win, area, region = view3d()
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
        t0 = time.time()
        while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
            if time.time() - t0 > 180: raise RuntimeError('RF did not load')
            yield 0.2
        rf = RF.instance
        yield 0.5
        try:
            run(rf, kind)
        except Exception:
            results['errors'].append(f'{kind}: ' + traceback.format_exc())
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
    print('CT_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
