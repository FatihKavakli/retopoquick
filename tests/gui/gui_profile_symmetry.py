"""G (informational): costs with symmetry on, in real Blender (a dense symmetric source, a target with
a Mirror modifier): hover on the real and on the mirrored side, Blender undo / redo, the symmetry
display rebuild.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_profile_symmetry.py -- --out tests/_out/profile_symmetry.json [--faces 400000]

Writes JSON; exits. Not pass / fail.
"""

import cProfile
import io
import json
import math
import pstats
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from bpy_extras.view3d_utils import location_3d_to_region_2d  # noqa: E402
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'profile_symmetry.json'
FACES = int(ARGS[ARGS.index('--faces') + 1]) if '--faces' in ARGS else 400_000
results = {'meta': {'blender': bpy.app.version_string}, 'errors': []}


def M(name): return sys.modules[name]
def N(): return M('retopoquick.ui.interface')
def NC(): return M('retopoquick.core.context')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def P(x, y, z):
    win, area, region = view3d()
    return location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, z)))


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()
    # a dense UV sphere (symmetric in x), from numpy (fast)
    rings = max(8, int(math.sqrt(FACES / 2))); segs = 2 * rings
    th = np.linspace(0, math.pi, rings + 1)[1:-1]; ph = np.linspace(0, 2 * math.pi, segs, endpoint=False)
    T_, P_ = np.meshgrid(th, ph, indexing='ij')
    V = np.stack([np.sin(T_) * np.cos(P_), np.sin(T_) * np.sin(P_), np.cos(T_)], -1).reshape(-1, 3) * 2.0
    idx = np.arange((rings - 1) * segs).reshape(rings - 1, segs)
    quads = np.stack([idx[:-1], np.roll(idx[:-1], -1, axis=1), np.roll(idx[1:], -1, axis=1), idx[1:]], -1).reshape(-1, 4)
    me = bpy.data.meshes.new('ps_source')
    me.vertices.add(len(V)); me.vertices.foreach_set('co', V.astype(np.float32).ravel())
    me.loops.add(len(quads) * 4); me.loops.foreach_set('vertex_index', quads.ravel().astype(np.int32))
    me.polygons.add(len(quads)); me.polygons.foreach_set('loop_start', np.arange(0, len(quads) * 4, 4, dtype=np.int32))
    me.update(calc_edges=True)
    results['meta']['source faces'] = len(me.polygons)
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('ps_source', me))
    # the retopology mesh: a grid on the front (+y side faces the view), across x = 0, with a Mirror (X)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=0.8)
    for v in bm.verts:
        x, z = v.co.x, v.co.y
        v.co = Vector((x, -math.sqrt(max(0.0, 4.0 - x * x - z * z)) - 0.002, z))
    me = bpy.data.meshes.new('ps_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('ps_target', me); bpy.context.scene.collection.objects.link(tgt)
    m = tgt.modifiers.new('Mirror', 'MIRROR'); m.use_axis = (True, False, False); m.use_clip = True
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    r3d.view_rotation = Quaternion((math.cos(math.pi / 4), math.sin(math.pi / 4), 0, 0))     # front (looking +y)
    r3d.view_location = (0, 0, 0); r3d.view_distance = 6.0
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='profile scene')


TIMES = {'feed': [], 'build': [], 'draw': [], 'mirror': []}
PROF = [None]


def instrument():
    C = NC().RQToolContext
    of, od, oi = C.feed, C.draw, C.__init__

    def feed(self, context, event):
        t = time.perf_counter()
        if PROF[0] is not None: PROF[0].enable()
        try: return of(self, context, event)
        finally:
            if PROF[0] is not None: PROF[0].disable()
            TIMES['feed'].append(time.perf_counter() - t)

    def draw(self, phase):
        t = time.perf_counter()
        try: return od(self, phase)
        finally: TIMES['draw'].append(time.perf_counter() - t)

    def init(self, context):
        t = time.perf_counter()
        try: return oi(self, context)
        finally: TIMES['build'].append(time.perf_counter() - t)
    C.feed, C.draw, C.__init__ = feed, draw, init
    O = M('retopoquick.core.parts.overlays').RQContext_Overlays
    om = O.mirror_viz_update

    def mvu(self, *a, **k):
        t = time.perf_counter()
        try: return om(self, *a, **k)
        finally:
            dt = time.perf_counter() - t
            if dt > 0.002: TIMES['mirror'].append(dt)
    O.mirror_viz_update = mvu


def stat(xs):
    if not xs: return None
    return {'n': len(xs), 'mean ms': round(1000 * sum(xs) / len(xs), 2), 'max ms': round(1000 * max(xs), 2)}


def reset():
    for k in TIMES: TIMES[k].clear()


def hover(x0, x1, label, prof=False):
    reset()
    PROF[0] = cProfile.Profile() if prof else None
    for i in range(20):
        x = x0 + (x1 - x0) * i / 19
        ev('MOUSEMOVE', 'NOTHING', P(x, -2.0, 0.1 * math.sin(i)), ctrl=False); yield 0.03
    yield 0.1
    results[label] = {'feed': stat(TIMES['feed']), 'draw': stat(TIMES['draw'])}
    if prof:
        buf = io.StringIO(); pstats.Stats(PROF[0], stream=buf).sort_stats('cumulative').print_stats(25)
        results[label]['top'] = [l.strip()[:200] for l in buf.getvalue().splitlines() if '.py' in l or '{' in l][:25]
    PROF[0] = None
    print('PROFILE', label, results[label]['feed'], results[label]['draw'])


def driver():
    scene()
    yield 0.5
    ev('MOUSEMOVE', 'NOTHING', (30, 30)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', (30, 30)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', (30, 30)); yield 0.3
    instrument()
    N().set_active_tool('retopoquick.draw'); yield 0.5
    ev('MOUSEMOVE', 'NOTHING', P(0.4, -2, 0)); yield 1.0
    results['first build ms'] = [round(1000 * t, 1) for t in TIMES['build']]
    yield from hover(0.2, 0.7, 'hover real side (+x)')
    yield from hover(-0.2, -0.7, 'hover mirrored side (-x)', prof=True)
    # Ctrl held (Draw's insert preview) on both sides
    p = P(0.4, -2, 0)
    ev('LEFT_CTRL', 'PRESS', p, ctrl=True); yield 0.1
    reset()
    for i in range(20):
        x = 0.6 - 1.2 * i / 19
        ev('MOUSEMOVE', 'NOTHING', P(x, -2, 0.05), ctrl=True); yield 0.03
    ev('LEFT_CTRL', 'RELEASE', p); yield 0.2
    results['ctrl hover across'] = {'feed': stat(TIMES['feed']), 'draw': stat(TIMES['draw'])}
    print('PROFILE ctrl', results['ctrl hover across'])
    # symmetry snapping (a point on the mirror plane, as an insert near it does): first use, again
    rq = NC().RQToolContext.instance
    S = M('retopoquick.core.parts.sources')
    from mathutils import Vector as V3
    def sym():
        t = time.perf_counter()
        rq.rftarget.symmetry_real(M('retopoquick.lib.maths').Point((0.0001, -1.99, 0.2)), from_world=True, to_world=True)
        return round(1000 * (time.perf_counter() - t), 1)
    pr = cProfile.Profile(); pr.enable(); first = sym(); pr.disable()
    results['symmetry snap ms (first, again)'] = [first, sym()]
    buf = io.StringIO(); pstats.Stats(pr, stream=buf).sort_stats('tottime').print_stats(10)
    print('SYMPROF')
    for l in buf.getvalue().splitlines():
        if '.py' in l or '{' in l: print(l.strip()[-150:])
    print('PROFILE symmetry snap', results['symmetry snap ms (first, again)'])
    yield 0.1
    # undo / redo: context rebuild and the symmetry display
    win, area, region = view3d()
    SQ = M('retopoquick.geometry.source_query')
    SRC = M('retopoquick.core.parts.sources')
    OV = M('retopoquick.core.parts.overlays')
    def snap_state():
        src = bpy.data.objects['ps_source']
        return {'stats': dict(SQ.CACHE.stats), 'content': SQ.CACHE.content_version('ps_source'), 'gen': SQ.CACHE.generation('ps_source'),
                'dirty': sorted(SQ.CACHE._dirty), 'arrays key': str(SRC._ARRAYS.get('ps_source', (None,))[0])[:200],
                'mv key': str(OV._MV['cache'].key)[:300], 'ptr': src.data.as_pointer(), 'uid': src.session_uid}
    # a Draw gesture (Ctrl click on the source): what undo / redo then take back / put back
    q = P(0.45, -2, 0.3)
    ev('MOUSEMOVE', 'NOTHING', q); yield 0.1
    ev('LEFT_CTRL', 'PRESS', q, ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', (q[0] + 1, q[1]), ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'PRESS', q, ctrl=True); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', q, ctrl=True); yield 0.1
    ev('LEFT_CTRL', 'RELEASE', q); yield 0.4
    for label, op in (('undo', 'undo'), ('redo', 'redo')):
        results[label + ' state before'] = snap_state()
        reset()
        t = time.perf_counter()
        with bpy.context.temp_override(window=win, area=area, region=region):
            getattr(bpy.ops.ed, op)()
        t_op = time.perf_counter() - t
        yield 0.2
        PROF[0] = cProfile.Profile()
        ev('MOUSEMOVE', 'NOTHING', P(0.3, -2, 0)); yield 0.6
        prof, PROF[0] = PROF[0], None
        top = []
        try:
            buf = io.StringIO(); pstats.Stats(prof, stream=buf).sort_stats('cumulative').print_stats(20)
            top = [l.strip()[:200] for l in buf.getvalue().splitlines() if '.py' in l or '{' in l][:20]
        except TypeError:
            pass                                    # (nothing was profiled)
        results[label] = {'blender op ms': round(1000 * t_op, 1), 'rebuilds ms': [round(1000 * x, 1) for x in TIMES['build']],
                          'first feed ms': round(1000 * TIMES['feed'][0], 1) if TIMES['feed'] else None,
                          'mirror display ms': [round(1000 * x, 1) for x in TIMES['mirror']], 'draws': len(TIMES['draw']), 'top': top}
        print('PROFILE', label, {k: v for k, v in results[label].items() if k != 'top'})
        results[label + ' state after'] = snap_state()
        print('STATE', label, results[label + ' state before'], ' AFTER', results[label + ' state after'])
        rq = NC().RQToolContext.instance
        if rq is not None:
            t = time.perf_counter()
            rq.rftarget.symmetry_real(M('retopoquick.lib.maths').Point((0.0001, -1.99, 0.2)), from_world=True, to_world=True)
            results[label]['symmetry snap after it ms'] = round(1000 * (time.perf_counter() - t), 1)
            print('PROFILE', label, 'symmetry snap after it', results[label]['symmetry snap after it ms'])


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            M('retopoquick.config.options').options['symmetry view'] = 'Edge'
            GEN = driver()
        return next(GEN)
    except StopIteration:
        finish(); return None
    except Exception:
        results['errors'].append(traceback.format_exc()); print(traceback.format_exc())
        finish(); return None


def finish():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=1), encoding='utf-8')
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=1.0)
