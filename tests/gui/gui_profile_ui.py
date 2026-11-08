"""G (profiling, informational): what UI state changes cost in a live session (M16A).

    blender --factory-startup --python tests/gui/gui_profile_ui.py -- --out tests/_out/ui_profile.json

Scene: dense source (UV sphere, ~130k faces) and a 10k-vertex target grid with a Mirror modifier.
For each UI action (mirror axis toggles, mirror display modes, tool switches, option changes) the
action itself and the two redraws after it are timed; with RF_UI_PROF=1 a cProfile of the slowest
actions is printed. The `ui` section of the JSON is also checked as pass / fail with a budget.
"""

import cProfile
import io
import json
import os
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
from mathutils import Quaternion  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'ui_profile.json'
BUDGET_MS = float(os.environ.get('RF_UI_BUDGET_MS', '400'))      # action + 2 redraws (no noticeable freeze)
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'ui': {}}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def build():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=512, v_segments=256, radius=12)
    me = bpy.data.meshes.new('pu_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('pu_source', me); bpy.context.scene.collection.objects.link(src)
    bm = bmesh.new()
    n, sp = 99, 0.2
    vs = [[bm.verts.new((i * sp, -n * sp / 2 + j * sp, 12.05)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n): bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    me = bpy.data.meshes.new('pu_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('pu_target', me); bpy.context.scene.collection.objects.link(tgt)
    m = tgt.modifiers.new('Mirror', 'MIRROR'); m.use_axis = (True, False, False); m.use_clip = True
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0))
    r3d.view_location = (0, 0, 12); r3d.view_distance = 30


def redraw():
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)


def measure(name, fn, prof=False):
    pr = cProfile.Profile() if prof else None
    t0 = time.perf_counter()
    if pr: pr.enable()
    fn()
    t1 = time.perf_counter()
    redraw()
    t2 = time.perf_counter()
    redraw()
    t3 = time.perf_counter()
    if pr:
        pr.disable()
        s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats('cumulative').print_stats(25)
        print(f'CPROFILE {name}\n' + s.getvalue())
    r = {'action ms': round((t1 - t0) * 1000, 1), 'redraw 1 ms': round((t2 - t1) * 1000, 1),
         'redraw 2 ms': round((t3 - t2) * 1000, 1), 'total ms': round((t3 - t0) * 1000, 1)}
    results['ui'][name] = r
    print('UI', name, r)
    return r


SAVED = {}


def body(rf):
    opts = sys.modules['retopoflow.config.options'].options
    for k in ('symmetry view', 'tweak radius', 'relax radius', 'tweak brush mode', 'relax method', 'polystrips max strips',
              'select geometry', 'target alpha', 'symmetry effect', 'starting tool'):
        if k in opts.default_options: SAVED[k] = opts[k]
    prof = bool(os.environ.get('RF_UI_PROF'))
    only = os.environ.get('RF_UI_ONLY')
    for _ in range(4): redraw()
    measure('idle', lambda: None)
    mm = rf.rftarget.mirror_mod
    def mirror(axis, on):
        def f():
            setattr(mm, axis, on)
            rf.check_target_symmetry() if hasattr(rf, 'check_target_symmetry') else None
            rf.mirror_viz_update()          # what the next FSM update does (rf_fsm)
        return f
    actions = []
    for view in ('None', 'Plane', 'Edge', 'Face'):
        actions.append((f'mirror display {view}', lambda view=view: opts.__setitem__('symmetry view', view)))
        for axis in 'xyz':
            actions.append((f'[{view}] mirror {axis.upper()} on', mirror(axis, True)))
            actions.append((f'[{view}] mirror {axis.upper()} off', mirror(axis, False)))
        actions.append((f'[{view}] mirror X on (restore)', mirror('x', True)))
    actions.append(('mirror display None (end)', lambda: opts.__setitem__('symmetry view', 'None')))
    # the visibility acceleration structure, rebuilt after the target / mirror / view changed
    actions.append(('visibility accel rebuild (forced)', lambda: rf.get_accel_visible(force=True)))
    def after_mirror():
        mm.y = not mm.y
        rf._draw_count += 1
        rf.get_accel_visible()          # the first query after a mirror change rebuilds what it needs
    actions.append(('visibility accel after a mirror change', after_mirror))
    actions.append(('visibility accel after a mirror change (back)', after_mirror))
    for name in ('PolyPen', 'PolyStrips', 'Strokes', 'Contours', 'Patches', 'Tweak', 'Relax', 'Select', 'Knife', 'Loops'):
        t = next((t for t in rf.rftools if t.name == name), None)
        if t: actions.append((f'tool {name}', lambda t=t: rf.select_rftool(t)))
    for key, a, b in (('tweak radius', 50, 70), ('relax radius', 50, 70), ('tweak brush mode', 'GRAB', 'NUDGE'),
                      ('relax method', 'RK4', 'STEPS'), ('polystrips max strips', 10, 10),
                      ('select geometry', 'Edges', 'Verts'), ('target alpha', 0.5, 1.0), ('symmetry effect', 0.3, 0.5)):
        if key not in opts.default_options: continue
        actions.append((f'option {key} = {a}', lambda key=key, a=a: opts.__setitem__(key, a)))
        actions.append((f'option {key} = {b}', lambda key=key, b=b: opts.__setitem__(key, b)))
    for name, fn in actions:
        if only and only not in name: continue
        try:
            measure(name, fn, prof=prof and (not os.environ.get('RF_UI_PROF_ONLY') or os.environ['RF_UI_PROF_ONLY'] in name))
        except Exception:
            results['errors'].append(f'{name}: ' + traceback.format_exc())
    worst = sorted(((v['total ms'], k) for k, v in results['ui'].items()), reverse=True)[:8]
    print('WORST', worst)
    for k, v in results['ui'].items():
        if k == 'idle': continue
        record(f'UI change "{k}" within {BUDGET_MS:.0f} ms (action + 2 redraws)', v['total ms'] <= BUDGET_MS, v)


GEN = None


def driver():
    build()
    yield 0.3
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    t0 = time.time()
    while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
        if time.time() - t0 > 300: raise RuntimeError('RF did not load')
        yield 0.2
    rf = RF.instance
    yield 1.0
    try:
        body(rf)
    except Exception:
        results['errors'].append(traceback.format_exc())
    rf.done(cancel=False)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2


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
        for k, v in SAVED.items(): o[k] = v          # options persist: put back what this script changed
        o.clean(force=True)
    except Exception:
        pass
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('PU_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
