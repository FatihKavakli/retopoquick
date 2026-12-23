"""G: the user's topology presets of the Anatomy tool in real Blender.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_anatomy_presets.py -- --out tests/_out/gui_anatomy_presets.json [--shots]

The scene, the events and the report are those of gui_anatomy.py; the presets go to a folder of their own.
"""

import math
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

from tests.gui import gui_anatomy as G  # noqa: E402
from tests.gui.gui_anatomy import M, N, bm, click, drag, far, key, open_edges, ov, px, record, shot, tool, view3d  # noqa: E402

FOLDER = tempfile.TemporaryDirectory()


def files(): return M('retopoquick.core.anatomy_presets')
def bar(): return M('retopoquick.ui.tool_bar')
def run(action, **kw): return bpy.ops.retopoquick.anatomy_preset('EXEC_DEFAULT', action=action, **kw)


def act(action, **kw):
    """A preset action as its button does it: ({'FINISHED'} or {'CANCELLED'}, message)."""
    with bpy.context.temp_override(**ov()):
        try: return run(action, **kw), ''
        except RuntimeError as x: return {'CANCELLED'}, str(x)


def widget():
    """The stored widget."""
    text = bpy.data.objects['nc_target'].get('retopoquick_anatomy', '')
    return M('retopoquick.geometry.anatomy_preset').loads(text) if text else None


def cells():
    """What the bar shows: name -> cell."""
    with bpy.context.temp_override(**ov()): return {c.text: c for c in bar().bar_cells(bpy.context)[0]}


def middle(c): return c.x + c.w / 2, c.y + c.h / 2


def model(verts, faces):
    """Replaces the retopo mesh by these faces, selected."""
    mesh = bm()
    mesh.clear()
    vs = [mesh.verts.new(v) for v in verts]
    for f in faces: mesh.faces.new([vs[i] for i in f]).select = True
    mesh.normal_update()
    bmesh.update_edit_mesh(bpy.data.objects['nc_target'].data)
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='model')


def only(kind, chosen):
    """Selects these vertices or edges."""
    bpy.context.tool_settings.mesh_select_mode = (kind == 'VERT', kind == 'EDGE', kind == 'FACE')
    mesh = bm()
    for seq in (mesh.faces, mesh.edges, mesh.verts):
        for x in seq: x.select = False
    mesh.verts.ensure_lookup_table()
    for c in chosen: (mesh.verts[c] if kind == 'VERT' else mesh.edges.get([mesh.verts[i] for i in c])).select = True
    mesh.select_flush_mode()
    bmesh.update_edit_mesh(bpy.data.objects['nc_target'].data)


def tube(n=12, rows=6):
    """A modelled sleeve beside the limb; vertex r * n + k, k = 9 looks to the view."""
    V = [(2.0 + 0.5 * math.cos(t), 0.5 * math.sin(t), 0.8 - 1.6 * r / rows) for r in range(rows + 1) for t in (2 * math.pi * k / n for k in range(n))]
    return V, [(r * n + k, r * n + (k + 1) % n, (r + 1) * n + (k + 1) % n, (r + 1) * n + k) for r in range(rows) for k in range(n)]


def eye(n=12):
    """A ring of quads around a hole that looks away from the view (its winding is the wrong way round)."""
    V = [(2.0 + r * math.cos(t), 0, r * math.sin(t)) for r in (0.08, 0.14, 0.2) for t in (2 * math.pi * k / n for k in range(n))]
    return V, [(r * n + k, r * n + (k + 1) % n, (r + 1) * n + (k + 1) % n, (r + 1) * n + k) for r in range(2) for k in range(n)]


def driver():
    files().folder = lambda: FOLDER.name
    G.scene()
    yield 0.5
    yield from drag((60, 200), 20, 0)
    N().set_active_tool('retopoquick.anatomy'); yield 1.0
    free = px((-2.6, 0, 0.2))
    yield from click(free)
    record('without a preset the bar has the joints', {'Elbow', 'Knee'} <= set(cells()) and 'Sleeve' not in cells())
    done, text = act('NEW', name='x')
    record('no faces: the reason is said, no file', done == {'CANCELLED'} and 'select the faces' in text and not files().names(), {'text': text})

    model(*tube()); yield 0.3
    done, text = act('NEW', name='Sleeve'); yield 0.5
    record('faces become a preset that is in the bar and chosen', done == {'FINISHED'} and files().names() == ['Sleeve'] and 'Sleeve' in cells() and tool().preset == 'Sleeve'
           and 'Rings' not in cells(), {'text': text, 'bar': list(cells())})
    only('VERT', [45]); yield 0.3
    done, text = act('POINTS')
    only('EDGE', [(24, 36), (36, 48)]); yield 0.3
    done2, text2 = act('LOOPS', name='Height'); yield 0.5
    record('a vertex becomes a point, edges a number in the bar', files().get('Sleeve').points == (45,) and 'Height' in cells(), {'text': text + text2, 'bar': list(cells())})
    record('the marks are shown on the mesh', len(tool()._marked()[0]) == 1 and tool()._marked()[1][0][0] == 'Height')
    side = G.drawn(N().VIEW3D_PT_retopoquick_tool)
    record('the sidebar has the section', {'New From Faces', 'Add Points', 'Add Loop Count', 'Edit', 'Update', 'Delete', 'anatomy_preset_name'} <= set(side), {'sidebar': side})
    shot('preset_marks')
    done, text = act('LOOPS', name='Again')
    record('the same loops cannot have two numbers', done == {'CANCELLED'} and 'have a count' in text, {'text': text})

    model((), ()); yield 0.5
    record('no marks without that mesh', tool()._marked() == ((), ()), {'marks': tool()._marked(), 'verts': len(tool().rfcontext.rftarget.bme.verts)})
    done, text = act('EDIT'); yield 0.3
    record('Edit puts the faces back, selected', len(bm().faces) == 72 and all(f.select for f in bm().faces), {'text': text})
    done, text = act('EDIT')
    record('and does not make them twice', len(bm().faces) == 72 and len(bm().verts) == 84)
    for v in bm().verts: v.co.y *= 1.05
    bmesh.update_edit_mesh(bpy.data.objects['nc_target'].data)
    done, text = act('UPDATE')
    s = files().get('Sleeve')
    record('Update keeps the settings', done == {'FINISHED'} and s.points == (45,) and s.counts == (2,) and abs(s.verts[:, 1].max() - 0.525) < 1e-5, {'text': text})
    bm().clear(); bmesh.update_edit_mesh(bpy.data.objects['nc_target'].data)
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='empty')
    yield 0.5

    yield from click(middle(cells()['Elbow']))
    record('a click on Elbow in the bar', tool().anatomy_type == 'ELBOW' and 'Rings' in cells())
    tool().anatomy_rows = 9
    yield from click(px((0.1, 0, 0)))
    first = widget()
    yield from click(middle(cells()['Sleeve']))
    e = widget()
    record('a click on the preset changes the widget, its bones stay', e and getattr(e, 'preset', '') == 'Sleeve' and far(e.center, first.center) < 1e-6 and far(e.upper, first.upper) < 1e-6)
    yield from key('ESC', free)
    yield from click(px((0.1, 0, 0)))
    yield 0.6
    e, sleeve = widget(), tool().anatomy_preview()[0]
    record('a click on the source puts the preset there', e and e.preset == 'Sleeve' and sleeve.valid and len(sleeve.build.faces) == 72 and not bm().verts,
           {'problems': [p.text for p in sleeve.problems]})
    shot('preset_placed')
    yield from click(middle(cells()['Elbow']))
    record('a joint in its place has the rings that were set', widget().type == 'ELBOW' and widget().rows == 9, {'rows': widget().rows})
    yield from key('Z', free, ctrl=True)
    e, sleeve = widget(), tool().anatomy_preview()[0]
    at = sleeve.spots[0][1]
    yield from drag(px(at), -18, 14)
    e2, sleeve = widget(), tool().anatomy_preview()[0]
    want = Vector(px(at)) + Vector((-18, 14))
    record('a pulled point is under the mouse', far(e2.pulls[0], (0, 0, 0)) > 0.02 and (Vector(px(sleeve.spots[0][1])) - want).length < 3 and sleeve.valid,
           {'off': (Vector(px(sleeve.spots[0][1])) - want).length, 'problems': [p.text for p in sleeve.problems]})
    shot('preset_pulled')
    yield from key('Z', free, ctrl=True)
    record('Ctrl Z puts it back', widget() == e)
    yield from key('WHEELUPMOUSE', free, alt=True)
    record('Alt Wheel changes the first number', widget().counts == (3,), {'counts': widget().counts})
    c = cells()['Height']
    yield from click((c.x + c.w - 4, middle(c)[1]))
    record('so does its arrow in the bar', widget().counts == (4,), {'counts': widget().counts})
    yield from key('RET', free)
    record('Enter makes the mesh', widget() is None and len(bm().faces) == 96 and open_edges() == 24, {'faces': len(bm().faces)})
    shot('preset_created')
    yield from key('Z', free, ctrl=True)
    record('Ctrl Z takes it back', widget() is not None and not bm().faces)
    yield from key('ESC', free)

    G.cuffs(12, 16, start=1.0); yield 0.6
    count = len(bm().faces)
    yield from click(px((0.1, 0, 0))); yield 0.6
    sleeve = tool().anatomy_preview()[0]
    record('the ends meet the open loops', sleeve.valid and sleeve.joined == (True, True), {'problems': [p.text for p in sleeve.problems]})
    shot('preset_joined')
    yield from key('RET', free)
    record('and are joined to them in quads', len(bm().faces) > count and open_edges() == 12 + 16 and all(len(f.verts) == 4 for f in bm().faces), {'open': open_edges()})

    model(*eye()); yield 0.3
    yield from click(px((0.1, 0, 0)))
    up = widget() is not None
    done, text = act('NEW', name='Eye'); yield 0.4
    record('a new preset takes the place of a widget', up and widget() is None and tool().preset == 'Eye', {'up': up, 'preset': tool().preset})
    record('a ring around a hole is a patch', files().get('Eye') and not files().get('Eye').tube, {'text': text})
    only('VERT', [27]); act('POINTS'); bm().clear(); bmesh.update_edit_mesh(bpy.data.objects['nc_target'].data); yield 0.4
    yield from click(px((-0.3, 0, 1.0))); yield 0.6
    e, sleeve = widget(), tool().anatomy_preview()[0]
    record('it lies on the source where it was clicked', e and sleeve.valid and len(sleeve.build.faces) == 24 and e.outer[1] < -0.5, {'elbow': e, 'problems': [p.text for p in sleeve.problems]})
    shot('patch_placed')
    yield from drag(px(e.center), 10, -40)
    e2 = widget()
    record('its middle slides on the source', abs(px(e2.center)[1] - px(e.center)[1] + 40) < 4 and tool().anatomy_preview()[0].valid and far(e2.center, e.center) > 0.05)
    s = bpy.context.window_manager.retopoquick
    s.anatomy_preset_name = 'Göz'; yield 0.4
    record('the name can be changed, the widget follows', files().names() == ['Göz', 'Sleeve'] and widget().preset == 'Göz' and 'Göz' in cells(), {'names': files().names()})
    yield from key('Z', free, ctrl=True); yield 0.4
    record('also a widget Ctrl Z brings back', widget().preset == 'Eye' and tool().elbow is not None and tool().preset == 'Göz', {'preset': tool().preset})
    yield from key('RET', free)
    faces = bm().faces
    record('Enter makes it, looking out of the source', len(faces) == 24 and all(f.normal.y < 0 for f in faces), {'faces': len(faces)})

    done, text = act('DELETE'); yield 0.4
    record('Delete takes it out of the bar', files().names() == ['Sleeve'] and 'Göz' not in cells() and tool().anatomy_type == 'ELBOW')

    yield from click(middle(cells()['Sleeve']))
    yield from click(px((0.1, 0, 0)))
    up = tool().elbow is not None
    Path(FOLDER.name, 'Sleeve.json').unlink(); yield 0.4
    record('without its file the widget goes', up and tool().elbow is None and tool().anatomy_status() and tool().anatomy_preview()[0] is None)
    tool().anatomy_rows = 6


G.driver = driver
bpy.app.timers.register(G.tick, first_interval=1.0, persistent=True)
