"""G (informational): the tool ring's frame rate on a dense scene, in real Blender.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_profile_ring.py -- --out tests/_out/profile_ring.json [--faces 500000]

Holds R over a dense source with a retopology grid, moves the mouse over the slices, releases.
Measured per ring redraw: the interval between redraws (the frame rate the user sees) and the time
in the ring's own draw function. Writes JSON; exits. Not pass / fail.
"""

import json
import math
import statistics
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Quaternion  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'profile_ring.json'
FACES = int(ARGS[ARGS.index('--faces') + 1]) if '--faces' in ARGS else 500_000
results = {'meta': {'blender': bpy.app.version_string}, 'runs': {}, 'errors': []}
STAMPS = []


def M(name): return sys.modules[name]


def view3d():
    """The window, 3D View area and its main region."""
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def scene(faces):
    """A UV sphere source of about `faces` faces and a 40 x 40 grid on its front, in Edit Mode."""
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    v = max(8, int(math.sqrt(faces / 2)))
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=2 * v, v_segments=v, radius=2.0)
    me = bpy.data.meshes.new('pr_source'); bm.to_mesh(me); bm.free()
    results['meta'].setdefault('faces', {})[str(faces)] = len(me.polygons)
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('pr_source', me))
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=40, y_segments=40, size=1.2)
    for vv in bm.verts: vv.co.z = math.sqrt(max(0.0, 4.0 - vv.co.x ** 2 - vv.co.y ** 2)) + 0.001
    me = bpy.data.meshes.new('pr_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('pr_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'PERSP'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = 7.0


def ev(kind, value, xy):
    """One simulated event at region coordinates."""
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]))


def instrument():
    """Wrap the ring's draw function to record when each redraw happens and how long it takes."""
    pie = M('retopoquick.ui.tool_pie')
    orig = pie._draw
    def timed(op):
        t0 = time.perf_counter(); orig(op); STAMPS.append((t0, time.perf_counter() - t0))
    pie._draw = timed


def summarize(name):
    """Frame intervals and draw times of the ring redraws recorded since the last call."""
    t = [s[0] for s in STAMPS]
    iv = [(b - a) * 1000 for a, b in zip(t, t[1:])]
    dr = [s[1] * 1000 for s in STAMPS]
    results['runs'][name] = {
        'redraws': len(STAMPS),
        'interval ms median / p90 / max': [round(statistics.median(iv), 1), round(sorted(iv)[int(len(iv) * 0.9)], 1), round(max(iv), 1)] if iv else None,
        'fps (median)': round(1000 / statistics.median(iv), 1) if iv else None,
        'ring draw ms median / max': [round(statistics.median(dr), 2), round(max(dr), 2)] if dr else None,
    }
    print('RING', name, results['runs'][name])
    STAMPS.clear()


def hold_ring(name):
    """Hold R, sweep the mouse around the ring, release over a slice; records the run."""
    win, area, region = view3d()
    c = (region.width // 2, region.height // 2)
    ev('MOUSEMOVE', 'NOTHING', c); yield 0.2
    STAMPS.clear()
    ev('R', 'PRESS', c); yield 0.6
    shot = OUT.resolve().with_name(OUT.stem + f'_{name.split()[0]}.png')
    with bpy.context.temp_override(window=win, area=area): bpy.ops.screen.screenshot_area(filepath=str(shot))
    results['runs'].setdefault('screenshots', []).append(str(shot))
    for k in range(60):
        a = k / 60 * 2 * math.pi
        ev('MOUSEMOVE', 'NOTHING', (c[0] + 120 * math.cos(a), c[1] + 120 * math.sin(a))); yield 0.016
    ev('ESC', 'PRESS', c); yield 0.05
    ev('ESC', 'RELEASE', c); yield 0.05
    ev('R', 'RELEASE', c); yield 0.5
    summarize(name)


def driver():
    """Light scene, then dense scene: one ring run each."""
    win, area, region = view3d()
    c = (region.width // 2, region.height // 2)
    ev('MOUSEMOVE', 'NOTHING', c); yield 0.1
    ev('LEFTMOUSE', 'PRESS', c); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', c); yield 0.3
    instrument()
    for faces in (2_000, FACES):
        scene(faces); yield 1.0
        M('retopoquick.ui.interface').set_active_tool('retopoquick.draw'); yield 1.5
        yield from hold_ring(f'{faces} source faces')
    # Contours binds R to its own rotate: held R still opens the ring, a tap reaches the tool
    M('retopoquick.ui.interface').set_active_tool('retopoquick.contour'); yield 1.5
    yield from hold_ring('contour ring')
    gesture = M('retopoquick.core.context').RETOPOQUICK_OT_gesture
    taps, orig = [], gesture._tap
    gesture._tap = lambda self, context, event: (taps.append(self.press_key), orig(self, context, event))[1]
    c = (region.width // 2, region.height // 2)
    ev('R', 'PRESS', c); yield 0.03
    ev('R', 'RELEASE', c); yield 0.5
    ev('ESC', 'PRESS', c); yield 0.05
    ev('ESC', 'RELEASE', c); yield 0.3
    gesture._tap = orig
    results['runs']['contour tap reaches the tool'] = taps == ['R']
    print('RING contour tap', taps)


GEN = None


def tick():
    """Timer step: registers the add-on, then advances the driver."""
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            M('retopoquick.config.options').options['welcome'] = False
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('PR_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
