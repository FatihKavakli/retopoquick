"""G: the guide curve of Contour in real Blender: every edit is one Blender undo step.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_guide_contour.py -- --out tests/_out/gui_guide_contour.json

Real events (window.event_simulate) go through Blender's own keymaps to the tool's keymap.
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
from bpy_extras.view3d_utils import location_3d_to_region_2d  # noqa: E402
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_guide_contour.json'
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


def scene(mirror=False):
    import math
    from mathutils import Matrix
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=48, radius1=0.6, radius2=0.6, depth=4.0)
    side = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-6]
    bmesh.ops.subdivide_edges(bm, edges=side, cuts=15, use_grid_fill=True)
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2, 3, 'Y'))
    me = bpy.data.meshes.new('nc_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('nc_source', me))
    tgt = bpy.data.objects.new('nc_target', bpy.data.meshes.new('nc_target')); bpy.context.scene.collection.objects.link(tgt)
    if mirror:
        m = tgt.modifiers.new('Mirror', 'MIRROR'); m.use_axis = (False, True, False); m.use_clip = True
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    r3d.view_rotation = Quaternion((math.cos(math.pi / 4), math.sin(math.pi / 4), 0, 0))      # front view (looking +Y)
    r3d.view_location = (0, 0, 0); r3d.view_distance = 7.0
    with bpy.context.temp_override(**ov()): bpy.ops.ed.undo_push(message='test scene')

def P(x, y):
    win, area, region = view3d()
    return location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, 0, y)))     # (x, z on the front view)


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def counts():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data)
    return (len(bm.verts), len(bm.edges), len(bm.faces))


def key(k, xy, **mods):
    ev(k, 'PRESS', xy, **mods); yield 0.1
    ev(k, 'RELEASE', xy, **mods); yield 0.3


def press_drag(points, ctrl=False, cancel=False):
    """LMB from the first point through the others; `cancel`: Esc before the release."""
    ps = [P(*p) for p in points]
    mods = {'ctrl': True} if ctrl else {}
    ev('MOUSEMOVE', 'NOTHING', (ps[0][0] + 2, ps[0][1])); yield 0.1
    if ctrl: ev('LEFT_CTRL', 'PRESS', ps[0], ctrl=True); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', ps[0], **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', ps[0], **mods); yield 0.1
    for a, b in zip(ps, ps[1:]):
        for i in range(1, 7):
            ev('MOUSEMOVE', 'NOTHING', (a[0] + (b[0] - a[0]) * i / 6, a[1] + (b[1] - a[1]) * i / 6), **mods); yield 0.05
    if cancel: yield from key('ESC', ps[-1], **mods)
    ev('LEFTMOUSE', 'RELEASE', ps[-1], **mods); yield 0.2
    if ctrl: ev('LEFT_CTRL', 'RELEASE', ps[-1])
    yield 0.4


def undo(op=None):
    with bpy.context.temp_override(**ov()): (op or bpy.ops.ed.undo)()
    yield 0.5


def store(): return M('retopoquick.core.guide_store')
def tool(): return NC().RQToolContext.instance.rftool
def guides(): return store().read(bpy.data.objects['nc_target'])[0]
def points(): return [[tuple(round(c, 3) for c in p) for p in g.points] for g in guides().guides]
def near(p, q, eps=0.03): return (Vector(p) - Vector(q)).length < eps


def all_quads():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data)
    return bool(bm.faces) and all(len(f.verts) == 4 for f in bm.faces)


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    ev('MOUSEMOVE', 'NOTHING', P(-3, -2)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -2)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -2)); yield 0.3
    N().set_active_tool('retopoquick.contour')
    yield 1.0
    states = [points()]
    yield from press_drag([(-1.5, 0.2)], ctrl=True)
    states.append(points())
    record('Ctrl click over the source starts a curve half way through it', len(states[-1]) == 1 and near(states[-1][0][0], (-1.5, 0, 0.2)), {'points': states[-1]})
    yield from press_drag([(0.0, 0.0)], ctrl=True); states.append(points())
    yield from press_drag([(1.5, 0.3), (1.5, 0.0)], ctrl=True); states.append(points())
    g = guides().guides[0]
    record('Ctrl click adds points, Ctrl drag places the new one; the spacing is set', len(g.points) == 3 and near(g.points[2], (1.5, 0, 0)) and g.spacing > 0,
           {'points': points(), 'spacing': g.spacing})
    yield from press_drag([(0.0, 0.0), (0.0, 0.2)]); states.append(points())
    record('dragging a point moves it', near(guides().guides[0].points[1], (0, 0, 0.2)), {'points': points()})
    before = points()
    yield from press_drag([(0.0, 0.2), (0.5, -0.4)], cancel=True)
    record('Esc during the drag puts the point back', points() == before and tool()._fsm.state == 'main', {'points': points()})
    q = P(-1.5, 0.2)
    ev('MOUSEMOVE', 'NOTHING', (q[0] + 1, q[1])); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', q); yield 0.1
    yield from key('X', q); states.append(points())
    record('X removes the point under the mouse', len(points()[0]) == 2 and counts() == (0, 0, 0), {'points': points()})
    back = []
    for _ in range(5): yield from undo(); back.append(points())
    record("five edits, five Blender undos: the curve goes back step by step", back == states[-2::-1], {'got': back, 'want': states[-2::-1]})
    fwd = []
    for _ in range(5): yield from undo(bpy.ops.ed.redo); fwd.append(points())
    record('five redos put every edit back', fwd == states[1:], {'got': fwd, 'want': states[1:]})
    yield from undo()
    strip = tool().guide_preview()[0]
    for _ in range(100):
        if not tool()._guide_missing: break
        yield 0.05
    strip = tool().guide_preview()[0]
    record('the preview settles to exact sections, the mesh stays empty', not tool()._guide_missing and strip.valid and counts() == (0, 0, 0),
           {'rings': len(strip.rings), 'problems': [s.text for s in strip.problems]})
    n = guides().guides[0].count
    ev('MOUSEMOVE', 'NOTHING', P(2.6, 1.5)); yield 0.2
    yield from key('EQUAL', P(2.6, 1.5))
    record('= adds a segment to the rings', guides().guides[0].count == n + 1, {'count': guides().guides[0].count})
    n = [tool().guide_rings]
    for kind in ('EQUAL', 'MINUS', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE'):
        ev(kind, 'PRESS', P(2.6, 1.5), alt=True); yield 0.1
        if 'WHEEL' not in kind: ev(kind, 'RELEASE', P(2.6, 1.5), alt=True)
        yield 0.2
        n.append(tool().guide_rings)
    record('Alt = / - and Alt Wheel change the number of rings', n[1] > n[0] and n[2] < n[1] and n[3] > n[2] and n[4] < n[3], {'rings': n})
    with bpy.context.temp_override(**ov()):
        s = bpy.context.window_manager.retopoquick
        s.s_Contours_guide_rings = 9
        yield 0.2
        s.s_Contours_guide_twist = 20.0
        yield 0.2
    record('the panel values change the curve', s.s_Contours_guide_rings == 9 and guides().guides[0].twist == 20.0, {'rings': s.s_Contours_guide_rings})
    rings, count = len(tool().guide_preview()[0].rings), guides().guides[0].count
    yield from key('RET', P(2.6, 1.5))
    c = counts()
    record('Enter makes the preview into quads and puts the curve aside', c[0] == rings * count and all_quads() and guides().active == -1 and len(guides().guides) == 1,
           {'counts': c, 'rings': rings, 'count': count})
    yield from undo()
    record('undo takes the mesh back and the curve is active again', counts() == (0, 0, 0) and guides().active == 0, {'counts': counts(), 'active': guides().active})
    yield from undo(bpy.ops.ed.redo)
    record('redo puts both back', counts() == c and guides().active == -1, {'counts': counts()})
    # save, open, edit the stored curve again, apply it a second time
    kept = points()
    path = OUT.parent / 'guide_contour.blend'
    OUT.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(path)); yield 0.5
    bpy.ops.wm.open_mainfile(filepath=str(path)); yield 1.5
    path.unlink()
    if bpy.context.mode != 'EDIT_MESH':
        with bpy.context.temp_override(**ov()): bpy.ops.object.mode_set(mode='EDIT')
    yield 0.5
    ev('MOUSEMOVE', 'NOTHING', P(-3, -2)); yield 0.1
    ev('LEFTMOUSE', 'PRESS', P(-3, -2)); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', P(-3, -2)); yield 0.3
    N().set_active_tool('retopoquick.contour'); yield 1.0
    record('the curve is in the saved file', points() == kept, {'points': points()})
    a = guides().guides[0].copy()
    line = M('retopoquick.geometry.guide_curve').evaluate(a.points, closed=False, interpolation=a.interpolation).polyline()
    m = line[len(line) // 4][1]
    yield from press_drag([(m[0], m[2])], ctrl=True)
    record('Ctrl click on the stored curve edits it again', guides().active == 0 and points() == kept, {'active': guides().active})
    yield from press_drag([(m[0], m[2])], ctrl=True)
    record('Ctrl click on the active curve inserts a point there', len(points()[0]) == len(kept[0]) + 1, {'points': points()})
    c = counts()
    said, cls = [], M('retopoquick.tools.contour.guide').Contour_Guide
    say, cls._guide_say = cls._guide_say, lambda self, text: said.append(text)
    yield from key('RET', P(2.6, 1.5))
    cls._guide_say = say
    record('applying again adds new geometry, the old one stays', counts()[2] > c[2], {'counts': [c, counts()], 'said': said})
    # the other tools and the other mode
    N().set_active_tool('retopoquick.relax'); yield 0.8
    N().set_active_tool('retopoquick.contour'); yield 0.8
    ev('MOUSEMOVE', 'NOTHING', P(2.4, 1.5)); yield 0.3
    record('changing the tool keeps the curve', len(guides().guides) == 1, {})
    n = len(guides().guides)
    yield from key('ESC', P(2.6, 1.5))
    M('retopoquick.config.options').options['contours mode'] = 'CUT'
    v = counts()
    yield from press_drag([(-1.9, -1.3), (-1.9, 1.3)], ctrl=True)
    record('Line Cut still cuts a ring and leaves the curves alone', counts()[0] > v[0] and len(guides().guides) == n, {'counts': [v, counts()]})
    record('Line Cut hides the values of the curve', tool().panel_state('guide_rings') == (False, False), {})
    M('retopoquick.config.options').options['contours mode'] = 'GUIDE'
    # a mirrored target: half rings that end on the mirror plane
    N().set_active_tool('builtin.select_box'); yield 0.5
    scene(mirror=True); yield 0.5
    N().set_active_tool('retopoquick.contour'); yield 1.0
    yield from press_drag([(-1.5, 0.0)], ctrl=True)
    yield from press_drag([(1.5, 0.0)], ctrl=True)
    strip, half = tool().guide_preview()[0], None
    if strip:
        half = (len(strip.rings), guides().guides[0].count // 2 + 1)
        yield from key('RET', P(2.6, 1.5))
    vs = [v.co.copy() for v in bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data).verts]
    record('a mirrored target gets half rings that end on the mirror plane',
           half and len(vs) == half[0] * half[1] and all_quads() and sum(abs(v.y) < 1e-5 for v in vs) == 2 * half[0] and max(v.y for v in vs) < 1e-5,
           {'counts': counts(), 'rings, half': half, 'on the plane': sum(abs(v.y) < 1e-5 for v in vs), 'y': vs and [min(v.y for v in vs), max(v.y for v in vs)],
            'problems': strip and [x.text for x in strip.problems]})


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoquick
            retopoquick.register()
            o = M('retopoquick.config.options').options
            o['welcome'] = False
            o['contours mode'] = 'GUIDE'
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


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
