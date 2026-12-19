"""G: Retopology View in real Blender: the 3D View's shading and overlay, the object colors, and back.

    blender --factory-startup --python tests/gui/gui_retopology_view.py -- --out tests/_out/gui_retopology_view.json

Writes JSON; exits.
"""

import json
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_retopology_view.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def close(a, b): return all(abs(x - y) < 1e-4 for x, y in zip(a, b))


def driver():
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0)
    me = bpy.data.meshes.new('rv_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('rv_source', me); bpy.context.scene.collection.objects.link(src)
    me = bpy.data.meshes.new('rv_target')
    tgt = bpy.data.objects.new('rv_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    yield 0.5
    win, area, region = view3d()
    sp = area.spaces.active
    before = (sp.shading.type, sp.shading.color_type, sp.overlay.show_retopology, tuple(src.color), tuple(tgt.color), tgt.show_in_front)
    extras = lambda: (sp.shading.show_specular_highlight, sp.overlay.show_floor, sp.overlay.show_axis_x, sp.overlay.show_axis_y, sp.overlay.show_axis_z,
                      sp.overlay.show_extras, sp.overlay.show_cursor, sp.overlay.show_object_origins)
    extras0 = extras()
    R = sys.modules['retopoquick.ui.retopology_view']
    with bpy.context.temp_override(window=win, area=area, region=region):
        r = bpy.ops.retopoquick.retopology_view()
    yield 0.3
    record('Retopology View on: Solid with object colors, the Retopology overlay; sources dark, the retopology mesh orange, not in front',
           'FINISHED' in r and sp.shading.type == 'SOLID' and sp.shading.color_type == 'OBJECT' and sp.overlay.show_retopology
           and close(src.color, R.DARK) and close(tgt.color, R.target_color()) and not tgt.show_in_front,
           {'shading': (sp.shading.type, sp.shading.color_type), 'retopology overlay': sp.overlay.show_retopology})
    # the header button shows it on (the operator's depress state reads the scene)
    record('the header / panel button shows the state', R.is_on(bpy.context.scene), {})
    record('Retopology View on: no specular highlights, floor grid, X / Y / Z axes, extras, 3D cursor or object origins',
           extras() == (False,) * 8, {'specular, floor, x, y, z, extras, cursor, origins': extras()})
    opts = sys.modules['retopoquick.config.options'].options
    record("the retopology mesh has the color theme's color: Orange by default (the main color)",
           opts['color theme'] == 'Orange' and tgt.color[0] > 0.9 and tgt.color[2] < 0.4, {'theme': opts['color theme'], 'color': [round(c, 3) for c in tgt.color]})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.retopoquick.retopology_view()
    yield 0.3
    after = (sp.shading.type, sp.shading.color_type, sp.overlay.show_retopology, tuple(src.color), tuple(tgt.color), tgt.show_in_front)
    record('Retopology View off: specular, floor, axes, extras, cursor and origins back as they were', extras() == extras0, {'before': extras0, 'after': extras()})
    record('Retopology View off: the view and the objects exactly as before',
           after[:3] == before[:3] and close(after[3], before[3]) and close(after[4], before[4]) and after[5] == before[5] and not R.is_on(bpy.context.scene),
           {'before': [str(x) for x in before], 'after': [str(x) for x in after]})
    # Wireframe before: it comes back as Wireframe
    sp.shading.type = 'WIREFRAME'
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.retopoquick.retopology_view(); bpy.ops.retopoquick.retopology_view()
    yield 0.2
    record('a view that was in Wireframe goes back to Wireframe', sp.shading.type == 'WIREFRAME', {'type': sp.shading.type})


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
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=1), encoding='utf-8')
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=1.0)
