"""G (profiling): viewport cost of every mirror (symmetry) display mode in a live RetopoFlow session.

    blender --factory-startup --python tests/gui/gui_profile_mirror.py -- --out tests/_out/mirror_profile.json [--faces 262144]

For each mode (None, Plane, Edge, Face) and mirror axes (x / xyz), with a dense source:
  - ms per full window redraw (DRAW_WIN_SWAP, includes GPU work),
  - how often source GPU buffers were (re)built, and the size of the cached mirror geometry,
  - simulated mouse movement (tool update + redraw) per event.
Writes JSON; exits Blender.
"""

import json
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bpy  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'mirror_profile.json'
FACES = int(ARGS[ARGS.index('--faces') + 1]) if '--faces' in ARGS else 262144
MODES = ['None', 'Plane', 'Edge', 'Face']
FRAMES = 30
results = {'meta': {'blender': bpy.app.version_string, 'faces': FACES}, 'runs': [], 'errors': []}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def setup():
    from tests.fixtures.generate import fast_uv_sphere, quad_plane
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    u = int((FACES / 2) ** 0.5 * 2) // 2 * 2
    v = max(8, FACES // u)
    src = fast_uv_sphere('prof_source', u, v, radius=1.0)
    tgt = quad_plane('prof_target')
    tgt.location = (0, 0, 1.02)
    tgt.scale = (0.5, 0.5, 0.5)
    m = tgt.modifiers.new('Mirror', 'MIRROR')
    m.use_axis = (True, False, False)
    m.use_clip = True
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.view3d.view_selected()
    results['meta']['source_faces'] = len(src.data.polygons)


def redraw(n):
    win, area, region = view3d()
    t0 = time.perf_counter()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=n)
    return (time.perf_counter() - t0) * 1000 / n


def driver():
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    opts = sys.modules['retopoflow.config.options'].options
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    t0 = time.time()
    while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
        if time.time() - t0 > 120: raise RuntimeError('RF did not load')
        yield 0.2
    rf = RF.instance
    saved = opts['symmetry view']
    # instrumentation (counts and CPU time of RF's per-frame drawing work)
    stats = {'draw_ms': 0.0, 'draws': 0, 'frames': 0, 'source_gathers': 0}
    orig_draw = type(rf).draw_target_and_sources
    def timed(self):
        t = time.perf_counter()
        r = orig_draw(self)
        stats['draw_ms'] += (time.perf_counter() - t) * 1000; stats['draws'] += 1
        return r
    rf.draw_target_and_sources = timed.__get__(rf)
    rf.drawcallbacks = type(rf.drawcallbacks)(rf)
    orig_frame = type(rf.rftarget).get_frame
    def frame_counter(self):
        stats['frames'] += 1
        return orig_frame(self)
    type(rf.rftarget).get_frame = frame_counter
    for d in rf.rfsources_draw:
        og = d._gather_data
        def g(og=og):
            stats['source_gathers'] += 1
            return og()
        d._gather_data = g
    yield 2.0                                      # let async source buffers finish
    redraw(5)
    for axes in (('x',), ('x', 'y', 'z')):
        rf.rftarget.mirror_mod.x = 'x' in axes
        rf.rftarget.mirror_mod.y = 'y' in axes
        rf.rftarget.mirror_mod.z = 'z' in axes
        for mode in MODES:
            opts['symmetry view'] = mode
            rf.mirror_viz_update() if hasattr(rf, 'mirror_viz_update') else None   # (what a modal event does)
            yield 0.3
            redraw(3)                              # warm up (first use builds caches)
            for k in stats: stats[k] = 0 if isinstance(stats[k], int) else 0.0
            ms = redraw(FRAMES)
            gathers = stats['source_gathers']
            # simulated mouse movement: move the mouse, run RF's update, redraw
            xs = [region.width * (0.3 + 0.4 * i / 19) for i in range(20)]
            t = time.perf_counter()
            for x in xs:
                rf.actions.mouse = sys.modules['retopoflow.addon_common.common.maths'].Point2D((x, region.height / 2))
                rf.update(timer=False)
                redraw(1)
            move_ms = (time.perf_counter() - t) * 1000 / len(xs)
            geo = getattr(getattr(rf, '_mirror_viz', None), 'geometry', None)
            drawn = {a: len(g) for a, g in geo['axes'].items()} if geo else None
            results['runs'].append({'axes': ''.join(axes), 'mode': mode, 'redraw_ms': round(ms, 2), 'mirror_elements': drawn,
                                    'source_buffer_rebuilds': gathers, 'mouse_move_ms': round(move_ms, 2)})
            print('PROFILE', results['runs'][-1])
    opts['symmetry view'] = saved
    opts.clean(force=True)
    type(rf.rftarget).get_frame = orig_frame
    rf.done(cancel=True)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            opts = sys.modules['retopoflow.config.options'].options
            opts['source filter mode'] = 'ALL'
            setup()
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print('PROFILE_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
