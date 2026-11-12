"""G (informational): how long the native tools take per event on a dense scene, in real Blender.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_profile_native.py -- --out tests/_out/profile_native.json [--faces 500000]

A dense source (UV sphere) and a retopology grid on it; for every toolbar tool, real mouse moves
(window.event_simulate) go through Blender's keymaps to the tool. Measured: time in the hover
operator per event (context lookup + the tool), in the tools' draw handlers per redraw, the wall time
for the moves, and the top functions (cProfile) of the hover path. Baseline: Blender's Select Box.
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
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'profile_native.json'
FACES = int(ARGS[ARGS.index('--faces') + 1]) if '--faces' in ARGS else 500_000
results = {'meta': {'blender': bpy.app.version_string, 'source faces': None}, 'tools': {}, 'errors': []}
MOVES = 40


def M(name): return sys.modules[name]
def N(): return M('retopoquick.ui.interface')
def NC(): return M('retopoquick.core.context')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    v = max(8, int(math.sqrt(FACES / 2)))
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=2 * v, v_segments=v, radius=2.0)
    me = bpy.data.meshes.new('pf_source'); bm.to_mesh(me); bm.free()
    results['meta']['source faces'] = len(me.polygons)
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('pf_source', me))
    # a retopology grid on the front of the sphere (z towards the view)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=40, y_segments=40, size=1.2)
    for vv in bm.verts:
        x, y = vv.co.x, vv.co.y
        vv.co.z = math.sqrt(max(0.0, 4.0 - x * x - y * y)) + 0.001
    me = bpy.data.meshes.new('pf_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('pf_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'PERSP'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = 7.0
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='profile scene')
    return tgt


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


class Timings:
    def __init__(self):
        self.reset()

    def reset(self):
        self.hover, self.draw, self.feed, self.get = [], [], [], []
        self.builds = []
        self.parts = {}
        self.prof = None


T = Timings()
ALL_BUILDS = []
STAGE = ['start']


def instrument():
    C = NC().RQToolContext
    orig_feed, orig_draw, orig_get = C.feed, C.draw, C.get.__func__

    def feed(self, context, event):
        t = time.perf_counter()
        try:
            if T.prof is not None and event.type == 'MOUSEMOVE':
                T.prof.enable()
                try: return orig_feed(self, context, event)
                finally: T.prof.disable()
            return orig_feed(self, context, event)
        finally:
            if event.type == 'MOUSEMOVE': T.feed.append(time.perf_counter() - t)

    def draw(self, phase):
        t = time.perf_counter()
        try: return orig_draw(self, phase)
        finally: T.draw.append(time.perf_counter() - t)

    def get(cls, context, tool_name):
        t = time.perf_counter()
        if T.prof is not None: T.prof.enable()
        try: return orig_get(cls, context, tool_name)
        finally:
            if T.prof is not None: T.prof.disable()
            T.get.append(time.perf_counter() - t)

    C.feed, C.draw, C.get = feed, draw, classmethod(get)
    orig_init = C.__init__

    def init(self, context):
        t = time.perf_counter()
        # the parts of a context build
        for name in ('_setup_target', '_setup_sources', 'setup_sources_symmetry', '_make_tools', 'update_overlay_theme'):
            fn = getattr(self, name)            # (bound)
            def timed(*a, _fn=fn, _name=name, **kw):
                t1 = time.perf_counter()
                try: return _fn(*a, **kw)
                finally: T.parts[_name] = round(1000 * (time.perf_counter() - t1), 1)
            setattr(self, name, timed)
        try: return orig_init(self, context)
        finally:
            T.builds.append(time.perf_counter() - t)
            ALL_BUILDS.append((STAGE[0], round(1000 * (time.perf_counter() - t), 1), dict(T.parts)))
    C.__init__ = init


def stats(xs):
    if not xs: return None
    xs = sorted(xs)
    return {'n': len(xs), 'mean ms': round(1000 * sum(xs) / len(xs), 2), 'median ms': round(1000 * xs[len(xs) // 2], 2),
            'max ms': round(1000 * xs[-1], 2)}


def moves():
    win, area, region = view3d()
    cx, cy = region.width / 2, region.height / 2
    pts = [(cx - 150 + 300 * i / MOVES, cy - 60 + 120 * math.sin(i / 4)) for i in range(MOVES)]
    t0 = time.perf_counter()
    for p in pts:
        ev('MOUSEMOVE', 'NOTHING', p)
        yield 0.016          # (one event per frame: Blender processes it and redraws)
    yield 0.05
    return time.perf_counter() - t0 - 0.016 * len(pts) - 0.05   # (time beyond the frame waits)


def profile_tool(idname):
    STAGE[0] = idname
    N().set_active_tool(idname)
    yield 0.5
    # warm-up: the context is built on the first event (sources BVH, tools)
    win, area, region = view3d()
    t0 = time.perf_counter()
    ev('MOUSEMOVE', 'NOTHING', (region.width / 2, region.height / 2)); yield 0.3
    build = time.perf_counter() - t0
    for _ in range(3):
        ev('MOUSEMOVE', 'NOTHING', (region.width / 2 + 5, region.height / 2)); yield 0.05
    T.reset()
    T.prof = cProfile.Profile()
    gen = moves()
    wall = None
    try:
        while True: yield next(gen)
    except StopIteration as s:
        wall = s.value
    prof, T.prof = T.prof, None
    buf = io.StringIO()
    pstats.Stats(prof, stream=buf).sort_stats('cumulative').print_stats(18)
    top = [l for l in buf.getvalue().splitlines() if l.strip() and ('{' in l or '.py' in l)][:18]
    results['tools'][idname] = {
        'context build (first event) ms': round(1000 * build, 1),
        'context lookup per event': stats(T.get), 'tool per mouse move': stats(T.feed),
        'draw per call': stats(T.draw), 'draw calls': len(T.draw),
        f'wall for {MOVES} moves ms': round(1000 * wall, 1), 'per move wall ms': round(1000 * wall / MOVES, 1),
        'top (cumulative)': top,
    }
    print('PROFILE', idname, json.dumps({k: v for k, v in results['tools'][idname].items() if k != 'top (cumulative)'}))


def undo_cost():
    '''Blender's undo after a gesture: the context is freed and rebuilt on the next event.'''
    win, area, region = view3d()
    N().set_active_tool('retopoquick.draw'); yield 0.5
    cx, cy = region.width / 2, region.height / 2
    ev('MOUSEMOVE', 'NOTHING', (cx, cy)); yield 0.3
    T.builds.clear(); T.parts = {}
    # a Draw gesture (Ctrl click), timed
    t0 = time.perf_counter()
    ev('LEFT_CTRL', 'PRESS', (cx, cy), ctrl=True); yield 0.05
    ev('MOUSEMOVE', 'NOTHING', (cx + 1, cy), ctrl=True); yield 0.05
    ev('LEFTMOUSE', 'PRESS', (cx, cy), ctrl=True); yield 0.05
    ev('LEFTMOUSE', 'RELEASE', (cx, cy), ctrl=True); yield 0.05
    ev('LEFT_CTRL', 'RELEASE', (cx, cy)); yield 0.3
    with bpy.context.temp_override(window=win, area=area, region=region):
        STAGE[0] = 'after undo'
        t1 = time.perf_counter(); bpy.ops.ed.undo(); t_undo = time.perf_counter() - t1
    yield 0.2
    T.builds.clear(); T.parts = {}
    ev('MOUSEMOVE', 'NOTHING', (cx + 3, cy)); yield 0.5
    results['undo'] = {'blender undo ms': round(1000 * t_undo, 1),
                       'context rebuilds after undo': len(T.builds),
                       'rebuild ms': [round(1000 * b, 1) for b in T.builds], 'rebuild parts ms': dict(T.parts)}
    # switching to another tool and back (the context is freed when a non-RetopoQuick tool is chosen)
    N().set_active_tool('builtin.select_box'); yield 0.6
    STAGE[0] = 'switch back'
    N().set_active_tool('retopoquick.draw'); yield 0.2
    T.builds.clear(); T.parts = {}
    ev('MOUSEMOVE', 'NOTHING', (cx + 6, cy)); yield 0.5
    results['tool switch back'] = {'rebuild ms': [round(1000 * b, 1) for b in T.builds], 'parts ms': dict(T.parts)}
    print('PROFILE undo', results['undo']); print('PROFILE switch', results['tool switch back'])


def driver():
    scene()
    yield 0.5
    win, area, region = view3d()
    ev('MOUSEMOVE', 'NOTHING', (20, 20)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', (20, 20)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', (20, 20)); yield 0.3
    instrument()
    T.builds.clear()
    # baseline: Blender's own tool
    N().set_active_tool('builtin.select_box'); yield 0.5
    T.reset()
    gen = moves(); wall = None
    try:
        while True: yield next(gen)
    except StopIteration as s:
        wall = s.value
    results['tools']['builtin.select_box'] = {f'wall for {MOVES} moves ms': round(1000 * wall, 1), 'per move wall ms': round(1000 * wall / MOVES, 1)}
    print('PROFILE baseline', results['tools']['builtin.select_box'])
    for idname in ['retopoquick.draw', 'retopoquick.build', 'retopoquick.trace', 'retopoquick.contour',
                   'retopoquick.patch', 'retopoquick.sculpt', 'retopoquick.relax']:
        yield from profile_tool(idname)
    yield from undo_cost()


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            GEN = driver()
        return next(GEN)
    except StopIteration:
        finish(); return None
    except Exception:
        results['errors'].append(traceback.format_exc()); print(traceback.format_exc())
        finish(); return None


def finish():
    results['all builds'] = ALL_BUILDS
    print('PROFILE builds', ALL_BUILDS)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=1), encoding='utf-8')
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=1.0)
