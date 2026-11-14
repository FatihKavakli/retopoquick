"""G: RetopoQuick's own toolbar icons load in real Blender (assets/icons/*.dat, one per tool).

    blender --factory-startup --python tests/gui/gui_tool_icons.py -- --out tests/_out/gui_tool_icons.json [--shot PATH]
"""

import json
import os
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bpy  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_tool_icons.json'
SHOT = ARGS[ARGS.index('--shot') + 1] if '--shot' in ARGS else None
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def driver():
    from retopoquick.ui import interface
    for idname, name, icon in interface.TOOLS:
        if os.path.isabs(icon):
            path = icon + '.dat'
            ok = os.path.isfile(path)
            value = bpy.app.icons.new_triangles_from_file(path) if ok else 0
            record(f'{name}: its icon file loads as a Blender icon', ok and value > 0, {'file': os.path.basename(path), 'icon id': value})
    # the toolbar draws it: Edit Mode, Draw active, a screenshot of the 3D View
    bpy.ops.mesh.primitive_plane_add()
    bpy.ops.object.mode_set(mode='EDIT')
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.tool_set_by_id(name='retopoquick.draw')
    yield 0.5
    from bl_ui.space_toolsystem_common import ToolSelectPanelHelper
    cls = ToolSelectPanelHelper._tool_class_from_space_type('VIEW_3D')
    items = {t.idname: t for t in cls._tools_flatten(cls.tools_from_context(bpy.context, mode='EDIT_MESH')) if t}
    for idname, name, icon in interface.TOOLS:
        item = items.get(idname)
        iv = ToolSelectPanelHelper._icon_value_from_icon_handle(item.icon) if item else 0
        record(f'the toolbar gets the own icon of {name} (not the empty one)', iv > 0 and os.path.isabs(icon), {'icon value': iv})
    if SHOT:
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.screen.screenshot_area(filepath=SHOT)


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
