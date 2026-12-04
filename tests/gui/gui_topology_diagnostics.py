"""G: topology diagnostics in real Blender: n-gons red, triangles yellow, live while the mesh changes.

    blender --factory-startup --python tests/gui/gui_topology_diagnostics.py -- --out tests/_out/gui_topology_diagnostics.json [--shot PATH]

Writes JSON (and a screenshot of the 3D View with --shot); exits.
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
from mathutils import Quaternion  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_topology_diagnostics.json'
SHOT = ARGS[ARGS.index('--shot') + 1] if '--shot' in ARGS else None
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def D(): return sys.modules['retopoquick.ui.topology_diagnostics']


def driver():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()
    # a 4 x 4 quad grid; one quad split into two triangles, two quads joined into an n-gon (6 sides)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=1.5)
    bm.faces.ensure_lookup_table()
    f = bm.faces[0]
    bmesh.ops.triangulate(bm, faces=[f])
    bm.faces.ensure_lookup_table()
    quads = [q for q in bm.faces if len(q.verts) == 4]
    a = quads[-1]
    b = next(q for q in quads if q is not a and len(set(q.verts) & set(a.verts)) == 2)
    bmesh.utils.face_join([a, b])
    me = bpy.data.meshes.new('td_mesh'); bm.to_mesh(me); bm.free()
    # a source just under it (as a retopology mesh sits on its source): the tint must show over it
    bs = bmesh.new(); bmesh.ops.create_grid(bs, x_segments=2, y_segments=2, size=3.0)
    for v in bs.verts: v.co.z = -0.002
    ms = bpy.data.meshes.new('td_source'); bs.to_mesh(ms); bs.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('td_source', ms))
    obj = bpy.data.objects.new('td_mesh', me); bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    obj.select_set(True); bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = 5.0
    area.tag_redraw(); yield 0.4
    record('off while Retopology View is off', not D().enabled(bpy.context), {})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.retopoquick.retopology_view()
    record('on with Retopology View', D().enabled(bpy.context), {})
    area.tag_redraw(); yield 0.2
    batch, counts = D().current(bpy.context)
    record('n-gons and triangles are found in the edit mesh (on by default)', bpy.context.scene.retopoquick_diagnostics and counts == (1, 2) and batch is not None,
           {'n-gons, triangles': counts})
    if SHOT:
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.screen.screenshot_area(filepath=SHOT)
    # Blender's own G: the tint follows (rebuilt from the moved mesh)
    k0 = D()._cache['batch']
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.transform.translate(value=(0.4, 0.0, 0.0))
    area.tag_redraw(); yield 0.3
    D().current(bpy.context)
    record("after Blender's G the tint is rebuilt (follows the mesh)", D()._cache['batch'] is not k0, {})
    # topology changes: the triangles dissolved into a quad -> one triangle fewer... (here: triangulate all)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.quads_convert_to_tris()
    area.tag_redraw(); yield 0.3
    _, counts2 = D().current(bpy.context)
    nfaces = len(bmesh.from_edit_mesh(obj.data).faces)
    record('after triangulating everything every face is a triangle (live)', counts2 == (0, nfaces), {'n-gons, triangles': counts2, 'faces': nfaces})
    bpy.context.scene.retopoquick_diagnostics = False
    area.tag_redraw(); yield 0.2
    record('the toggle turns it off', not D().enabled(bpy.context), {})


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
