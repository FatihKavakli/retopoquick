"""G: the Anatomy tool in real Blender.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_anatomy.py -- --out tests/_out/gui_anatomy.json [--shots]

Real events (window.event_simulate) go through Blender's gizmos and keymaps. `--shots`: pictures of
the view next to the JSON. Writes JSON; exits.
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
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_anatomy.json'
OUT = OUT.resolve()
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}


def M(name): return sys.modules[name]
def N(): return M('retopoquick.ui.interface')
def NC(): return M('retopoquick.core.context')

def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def ov():
    win, area, region = view3d()
    return dict(window=win, area=area, region=region)


BEND = 50
ARROW, RING = 30, 60            # pixels from the start of the arrow and from the middle of the ring to where they are grabbed


def scene():
    """A bent limb around the y axis (joint at the origin, tip of the elbow to +x) and an empty target in Edit Mode."""
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    a, sides = math.radians(BEND) / 2, 48
    up, low = Vector((-math.sin(a), 0, math.cos(a))), Vector((-math.sin(a), 0, -math.cos(a)))
    ks = [3.2 - 0.1 * i for i in range(29)]
    path = [up * k for k in ks] + [low * k for k in reversed(ks)]
    verts, y = [], Vector((0, 1, 0))
    for i, p in enumerate(path):
        t = (path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]).normalized()
        x = y.cross(t)
        verts += [p + (x * math.cos(w) + y * math.sin(w)) * 0.45 for w in (2 * math.pi * s / sides for s in range(sides))]
    faces = [(i * sides + s, i * sides + (s + 1) % sides, (i + 1) * sides + (s + 1) % sides, (i + 1) * sides + s)
             for i in range(len(path) - 1) for s in range(sides)]
    me = bpy.data.meshes.new('nc_source'); me.from_pydata(verts, [], faces)
    bm = bmesh.new(); bm.from_mesh(me); bmesh.ops.recalc_face_normals(bm, faces=bm.faces); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nc_source', me))
    tgt = bpy.data.objects.new('nc_target', bpy.data.meshes.new('nc_target')); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    r3d = view3d()[1].spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    r3d.view_rotation = Quaternion((math.cos(math.pi / 4), math.sin(math.pi / 4), 0, 0))      # front view (looking +Y)
    r3d.view_location = (0, 0, 0); r3d.view_distance = 7.0
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test scene')


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def bm(): return bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data)
def tool(): return N().session_tool('Anatomy')
def opt(key): return M('retopoquick.config.options').options[key]


def elbow():
    """The stored widget, None without one."""
    text = bpy.data.objects['nc_target'].get('retopoquick_anatomy', '')
    return M('retopoquick.geometry.anatomy_elbow').loads(text) if text else None


def px(p):
    win, area, region = view3d()
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    return tuple(location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector(p)))


def far(a, b): return (Vector(a) - Vector(b)).length


def click(xy, **mods):
    ev('MOUSEMOVE', 'NOTHING', (xy[0] + 1, xy[1]), **mods); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', xy, **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', xy, **mods); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', xy, **mods); yield 0.6


def drag(xy, dx, dy, cancel=False, **mods):
    """LMB pressed at xy, moved by (dx, dy), released; `cancel`: Esc before the release."""
    ev('MOUSEMOVE', 'NOTHING', (xy[0] + 1, xy[1]), **mods); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', xy, **mods); yield 0.2
    ev('LEFTMOUSE', 'PRESS', xy, **mods); yield 0.1
    for i in range(1, 6): ev('MOUSEMOVE', 'NOTHING', (xy[0] + dx * i / 5, xy[1] + dy * i / 5), **mods); yield 0.05
    to = (xy[0] + dx, xy[1] + dy)
    if cancel: ev('ESC', 'PRESS', to); yield 0.1; ev('ESC', 'RELEASE', to); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', to, **mods); yield 0.5


def key(kind, xy, **mods):
    ev('MOUSEMOVE', 'NOTHING', xy); yield 0.1
    ev(kind, 'PRESS', xy, **mods); yield 0.1
    if not kind.startswith('WHEEL'): ev(kind, 'RELEASE', xy, **mods)
    yield 0.8


class Layout:
    """Stands in for a UILayout and notes the properties and operators drawn."""
    def __init__(self, log): self.__dict__['log'] = log
    def __getattr__(self, name):
        def call(*args, **kw):
            if name == 'prop': self.log.append(args[1])
            if name == 'operator': self.log.append(kw.get('text'))
            return (self, self) if name in ('panel', 'panel_prop') else self
        return call
    def __setattr__(self, name, value): pass


def drawn(panel=None):
    """What the tool header, or a panel, shows for the tool now."""
    log = []
    with bpy.context.temp_override(**ov()):
        if panel is None: N().draw_header_settings('Anatomy', bpy.context, Layout(log))
        else: panel.draw(type('Self', (), {'layout': Layout(log), 'bl_space_type': 'VIEW_3D'})(), bpy.context)
    return log


def cuffs(*sizes, start=0.8):
    """Replaces the retopo mesh by a tube of three rings on every bone, `start` from the joint, with these vertex counts."""
    mesh, a, y = bm(), math.radians(BEND) / 2, Vector((0, 1, 0))
    mesh.clear()
    for n, z in zip(sizes, (1, -1)):
        way = Vector((-math.sin(a), 0, z * math.cos(a)))
        x = y.cross(way)
        rings = [[mesh.verts.new(way * (start + 0.25 * r) + (x * math.cos(w) + y * math.sin(w)) * 0.45)
                  for w in (2 * math.pi * (k + 0.3) / n for k in range(n))] for r in range(3)]
        for lo, hi in zip(rings, rings[1:]):
            for k in range(n): mesh.faces.new((lo[k], lo[(k + 1) % n], hi[(k + 1) % n], hi[k]))
    mesh.normal_update()
    bmesh.update_edit_mesh(bpy.data.objects['nc_target'].data)
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='cuffs')


def open_edges(): return sum(len(e.link_faces) == 1 for e in bm().edges)


def shot(name):
    if '--shots' not in ARGS: return
    with bpy.context.temp_override(**ov()): bpy.ops.screen.screenshot_area(filepath=str(OUT.with_name(f'anatomy_{name}.png')))


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    yield from drag((60, 200), 20, 0)
    N().set_active_tool('retopoquick.anatomy'); yield 1.0
    free = px((-2.6, 0, 0.2))                   # (a place without a handle and without the source)
    yield from key('RET', free)
    yield from click(free)
    record('without a joint nothing happens', elbow() is None and not bm().verts)

    yield from click(px((0.1, 0, 0)))
    first = elbow()
    record('a click on the elbow puts the widget there, the mesh stays empty',
           first and far(first.center, (0, 0, 0)) < 0.3 and first.outer[0] > 0.8 and not bm().verts, {'elbow': first})
    if first is None: return
    yield 0.6
    shot('picked')
    names = [N().session_prop_name('Anatomy', v[0]) for v in N().SESSION_VALUES['Anatomy'] if 'count' not in v[0]]
    head, side = drawn(), drawn(N().VIEW3D_PT_retopoquick_tool)
    record('the header shows the main settings, the sidebar all of them and the actions',
           head == [n for n in names if n[len('s_Anatomy_'):] in N().LIVE['Anatomy']] and set(names) <= set(side)
           and {'Create', 'Cancel', 'Flip Ends', 'From Selection'} <= set(side), {'header': head, 'sidebar': side})
    record('the preview is built from the exact sections once it rests', tool()._exact and tool().anatomy_preview()[0].valid,
           {'problems': [p.text for p in tool().anatomy_preview()[0].problems]})

    yield from drag(px(first.upper), 25, 30, cancel=True)
    record('Esc during a drag puts the handle back', elbow() == first and tool().elbow_live is None)
    yield from drag(px(first.upper), 25, 30)
    e = elbow()
    want = Vector(first.upper) + Vector((25, 0, 30)) * (1 / (px((1, 0, 0))[0] - px((0, 0, 0))[0]))
    record('a drag moves the end under the mouse, only that end', far(e.upper, want) < 0.05 and e.center == first.center and e.lower == first.lower,
           {'far': far(e.upper, want)})
    yield from key('Z', free, ctrl=True)
    record('Ctrl Z takes the drag back', elbow() == first, {'elbow': elbow()})
    yield from key('Z', free, ctrl=True, shift=True)
    record('redo brings it again', elbow() == e, {'elbow': elbow()})
    yield from key('Z', free, ctrl=True)

    yield from drag(px(first.center), 20, 10)
    e = elbow()
    moved = Vector(e.center) - Vector(first.center)
    record('the joint takes both ends with it, it wins over the ring behind it',
           moved.length > 0.05 and far(Vector(first.upper) + moved, e.upper) < 1e-4 and far(Vector(first.lower) + moved, e.lower) < 1e-4, {'elbow': e})
    yield from key('Z', free, ctrl=True)
    yield from drag(px(first.center), 20, 10, ctrl=True)
    e = elbow()
    record('Ctrl on the joint: the ends stay', far(e.center, first.center) > 0.05 and far(e.upper, first.upper) < 1e-4, {'elbow': e})
    yield from key('Z', free, ctrl=True)

    m = M('retopoquick.geometry.anatomy_elbow')
    zone = next(h for h in m.handles(first) if h.id == 'zone')
    tip = Vector(px(zone.position)); way = (Vector(px(zone.position + zone.direction)) - tip).normalized()
    yield from drag(tuple(tip + way * ARROW), *(way * 25))
    record('the arrow makes the zone longer', elbow().zone > first.zone * 1.05 and elbow().center == first.center, {'zone': (first.zone, elbow().zone)})
    if elbow() != first: yield from key('Z', free, ctrl=True)
    x, y = px(first.center)
    yield from drag((x + RING, y), 25, 0)       # (the ring is seen from the side: a line)
    record('the ring turns the outer side', far(elbow().outer, first.outer) > 0.05 and elbow().center == first.center, {'outer': (first.outer, elbow().outer)})
    if elbow() != first: yield from key('Z', free, ctrl=True)
    record('undo is back at the first widget', elbow() == first)

    yield from key('WHEELUPMOUSE', free, alt=True)
    yield from key('WHEELUPMOUSE', free, shift=True)
    record('Alt Wheel changes the rings, Shift Wheel the segments', (elbow().rows, elbow().segments) == (first.rows + 1, first.segments + 1),
           {'before': (first.rows, first.segments), 'after': (elbow().rows, elbow().segments)})
    yield from key('WHEELDOWNMOUSE', free, shift=True)
    for _ in range(3): tool().anatomy_change(rows=tool().anatomy_rows - 1)
    tool().anatomy_type = 'KNEE'
    yield 0.6
    sleeve = tool().anatomy_preview()[0]
    record('Joint turns the widget into a knee', tool().elbow.type == 'KNEE' and sleeve.valid, {'problems': [p.text for p in sleeve.problems]})
    shot('knee')
    tool().anatomy_type = 'ELBOW'
    yield 0.3
    tool().anatomy_extra = 'EXTRA_4'
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='extra')
    yield 0.6
    e = elbow()
    record('more extra loops than rings also raises the rings', e.extra == 4 and e.rows > 4, {'rows': e.rows})
    shot('extra')

    sleeve = tool().anatomy_preview()[0]
    yield from key('RET', free)
    mesh = bm()
    made = (len(mesh.verts), len(mesh.faces))
    record('Enter makes the preview into selected quads and takes the widget away',
           elbow() is None and made == (len(sleeve.build.items), len(sleeve.build.faces)) and made[1] and all(len(f.verts) == 4 and f.select for f in mesh.faces)
           and all(f.normal.dot(f.calc_center_median() - Vector(e.center)) > 0 for f in mesh.faces if abs(f.calc_center_median().z) < 0.3), {'made': made})
    shot('created')
    yield from key('Z', free, ctrl=True)
    record('Ctrl Z after Enter: the widget is back, the mesh is gone', elbow() == e and not bm().verts, {'verts': len(bm().verts)})
    yield from key('Z', free, ctrl=True, shift=True)
    record('redo makes the mesh again', elbow() is None and len(bm().faces) == made[1], {'faces': len(bm().faces)})

    yield from key('RET', free)
    e = elbow()
    record('Enter with selected faces puts a widget there', e and far(e.center, first.center) < 0.5 and len(bm().faces) == made[1], {'elbow': e})
    yield from key('ESC', free)
    record('Esc takes the widget away, the mesh stays', elbow() is None and len(bm().faces) == made[1])
    face = min(bm().faces, key=lambda f: f.calc_center_median().y)
    at = px(face.calc_center_median()); i = face.index
    yield from click(at)
    record('a click on a retopo face selects it', [f.index for f in bm().faces if f.select] == [i] and elbow() is None, {'selected': [f.index for f in bm().faces if f.select], 'face': i})

    # neighbours: a loop of 12 above the joint, one of 16 below it
    cuffs(12, 16); yield 0.8
    count, joint = len(bm().faces), px((0.1, 0, 0))
    yield from click(joint)
    yield 0.6
    e, (sleeve, data) = elbow(), tool().anatomy_preview()
    record('between two open loops the ends stop there and the segments are those of a loop',
           e and e.segments in (12, 16) and far(e.upper, (0, 0, 0)) < 1.0 and sleeve.valid and sleeve.joined == (True, True), {'elbow': e, 'problems': [p.text for p in sleeve.problems]})
    record('the preview leaves the mesh as it is', len(bm().faces) == count and open_edges() == 2 * (12 + 16))
    shot('joined')
    yield from key('RET', free)
    record('Enter joins both loops in quads, only the outer ends stay open',
           elbow() is None and len(bm().faces) > count and open_edges() == 12 + 16 and all(len(f.verts) == 4 for f in bm().faces)
           and all(e.is_contiguous for e in bm().edges if len(e.link_faces) == 2), {'open': open_edges(), 'faces': len(bm().faces)})
    shot('joined_created')
    yield from key('Z', free, ctrl=True)
    record('Ctrl Z: the loops are open again, the widget is back', elbow() == e and len(bm().faces) == count and open_edges() == 2 * (12 + 16))
    yield 0.6
    yield from key('WHEELUPMOUSE', free, shift=True)
    yield from key('RET', free)
    record('an odd difference is not made', elbow() is not None and len(bm().faces) == count, {'problems': [p.text for p in tool().anatomy_preview()[0].problems]})
    tool().anatomy_triangle = True
    yield 0.6
    yield from key('RET', free)
    record('Allow Triangle: one triangle per odd loop', elbow() is None and sum(len(f.verts) == 3 for f in bm().faces) == 2 and open_edges() == 12 + 16)

    cuffs(12, 12, start=0.3); yield 0.8
    count = len(bm().faces)
    m = M('retopoquick.geometry.anatomy_elbow')
    way = Vector((-math.sin(math.radians(BEND) / 2), 0, math.cos(math.radians(BEND) / 2)))
    tool().anatomy_store(m.Elbow(tuple(way), (0, 0, 0), (way.x, 0, -way.z), (1, 0, 0), 0.9))
    yield 1.2
    sleeve, data = tool().anatomy_preview()
    record('faces in the way are shown', not sleeve.valid and data['covered'] and 'in the way' in sleeve.problems[0].text, {'problems': [p.text for p in sleeve.problems]})
    shot('covered')
    yield from key('RET', free)
    record('and nothing is made over them', elbow() is not None and len(bm().faces) == count)


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options
            o['welcome'] = False
            for key, value in (('type', 'ELBOW'), ('rows', 6), ('segments', 12), ('extra', -1)): o[f'anatomy {key}'] = value     # (saved by the last run)
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    try: results['trace'] = [list(map(str, x)) for x in NC().TRACE[-150:]]
    except Exception: pass
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('NC_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


if __name__ == '__main__': bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
