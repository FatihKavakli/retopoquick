"""G: the settings bar at the bottom of the 3D view, in real Blender.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_tool_bar.py -- --out tests/_out/gui_tool_bar.json [--shots]

Real events (window.event_simulate) go through Blender's gizmos and keymaps. `--shots`: a picture of
the view per tool next to the JSON. Writes JSON; exits.
"""

import json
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_tool_bar.json'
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


def ev(kind, value, xy, **mods):
    win, area, region = view3d()
    win.event_simulate(kind, value, x=int(region.x + xy[0]), y=int(region.y + xy[1]), **mods)


def counts():
    bm = bmesh.from_edit_mesh(bpy.data.objects['nc_target'].data)
    return (len(bm.verts), len(bm.edges), len(bm.faces))


def B(): return M('retopoquick.ui.tool_bar')
def opt(key): return M('retopoquick.config.options').options[key]


def bar():
    """(cells, scale) as the bar draws them now."""
    with bpy.context.temp_override(**ov()): return B().bar_cells(bpy.context)


def at(text, side=0):
    """The middle (or the left / right arrow) of the cell with this text."""
    cells, s = bar()
    c = next(c for c in cells if c.text == text)
    x = c.x + c.w / 2 if side == 0 else c.x + 5 * s if side < 0 else c.x + c.w - 5 * s
    return x, c.y + c.h / 2


def drag(xy, dx=0, cancel=False, **mods):
    """LMB pressed on the bar, moved by dx, released; `cancel`: Esc before the release."""
    ev('MOUSEMOVE', 'NOTHING', (xy[0] + 1, xy[1]), **mods); yield 0.1
    ev('MOUSEMOVE', 'NOTHING', xy, **mods); yield 0.1
    ev('LEFTMOUSE', 'PRESS', xy, **mods); yield 0.1
    for i in range(1, 6 if dx else 1):
        ev('MOUSEMOVE', 'NOTHING', (xy[0] + dx * i / 5, xy[1]), **mods); yield 0.05
    if cancel: ev('ESC', 'PRESS', (xy[0] + dx, xy[1])); yield 0.1; ev('ESC', 'RELEASE', (xy[0] + dx, xy[1])); yield 0.1
    ev('LEFTMOUSE', 'RELEASE', (xy[0] + dx, xy[1]), **mods); yield 0.3


def shot(name):
    if '--shots' not in ARGS: return
    with bpy.context.temp_override(**ov()): bpy.ops.screen.screenshot_area(filepath=str(OUT.with_name(f'tool_bar_{name}.png')))


def driver():
    scene()
    yield 0.5
    # (the window's first simulated click is taken by the window activation: one before the tool)
    yield from drag((60, 200))
    win, area, region = view3d()
    for idname, name, _ in N().TOOLS:
        N().set_active_tool(idname); yield 0.8
        cells, s = bar()
        x0, x1, y0 = B().free_area(area, region)
        shown = list(dict.fromkeys(c.item.label for c in cells))
        want = [c[3] for c in N().header_controls(name)] or [v[2] for v in N().SESSION_VALUES[name] if v[0] in N().LIVE[name] and 'anatomy_count' not in v[0]]
        apart = all(p.y != q.y or p.x + p.w <= q.x + 0.01 for p, q in zip(cells, cells[1:]))
        record(f'{name}: the bar shows the settings of the header, inside the free view',
               shown == want and want and apart and all(x0 <= c.x and c.x + c.w <= x1 and c.y >= y0 for c in (*cells, B().frame(cells, s))), {'shown': shown, 'header': want})
        plain = [c.text for c in cells if c.role != 'number' and (c.value or c.item.prop) not in B().ICONS]
        record(f'{name}: every mode and switch has an icon', not plain, {'no icon': plain})
        choice = next((c for c in cells if c.role == 'pick'), cells[0])
        ev('MOUSEMOVE', 'NOTHING', (choice.x + 4, choice.y + 5)); yield 0.1
        ev('MOUSEMOVE', 'NOTHING', (choice.x + 5, choice.y + 5)); yield 0.3
        shot(name)
    empty = counts()
    N().set_active_tool('retopoquick.contour'); yield 0.8
    yield from drag(at('Line Cut')); cut = opt('contours mode')
    yield from drag(at('Guide Curve'))
    record('a click picks the mode', (cut, opt('contours mode')) == ('CUT', 'GUIDE'), {'after Line Cut': cut, 'after Guide Curve': opt('contours mode')})
    yield from drag(at('Guide Curve'), ctrl=True)
    record('Ctrl click on the bar adds no guide point', not M('retopoquick.core.guide_store').read(bpy.data.objects['nc_target'])[0].guides)
    cells, s = bar(); box = B().frame(cells, s)
    before = opt('contours mode'), opt('contours count')
    for xy in ((box.x + 2 * s, box.y + box.h / 2), (box.x + box.w / 2, box.y + 2 * s)): yield from drag(xy, ctrl=True)
    record('Ctrl click on the edge of the frame changes nothing and does not reach the tool',
           (opt('contours mode'), opt('contours count')) == before and not M('retopoquick.core.guide_store').read(bpy.data.objects['nc_target'])[0].guides)
    before = opt('contours count')
    yield from drag(at('Initial Count', 1)); up = opt('contours count')
    yield from drag(at('Initial Count', -1)); down = opt('contours count')
    yield from drag(at('Initial Count')); same = opt('contours count')
    record('the arrows step a number, a click between them changes nothing', (up, down, same) == (before + 1, before, before), {'values': [before, up, down, same]})

    x, z = region.width / 2, region.height / 2
    for dx in (-120, 120): yield from drag((x + dx, z), ctrl=True)
    labels = [c.text for c in bar()[0]]
    rings = N().session_tool('Contours').guide_count
    record('a guide curve shows its Rings and Radial Count', labels[-2:] == ['Rings', 'Radial Count'] and 'Initial Count' not in labels, {'labels': labels})
    shot('Contours_curve')
    if 'Radial Count' in labels:
        yield from drag(at('Radial Count'), 60); dragged = N().session_tool('Contours').guide_count
        with bpy.context.temp_override(**ov()): bpy.ops.ed.undo()
        yield 0.6
        record('a drag of Radial Count is one undo step', dragged > rings and N().session_tool('Contours').guide_count == rings,
               {'before': rings, 'dragged': dragged, 'after undo': N().session_tool('Contours').guide_count})

    N().set_active_tool('retopoquick.draw'); yield 0.8
    before = opt('polypen automerge')
    yield from drag(at('Automerge' if any(c.text == 'Automerge' for c in bar()[0]) else next(c.text for c in bar()[0] if c.role == 'toggle')))
    record('a click flips a toggle', opt('polypen automerge') is (not before))
    M('retopoquick.config.options').options['polypen automerge'] = before
    yield from drag(at('Edge-Only'), ctrl=True)
    record('Ctrl click on a mode of Draw picks it and draws nothing', opt('polypen insert mode') == 'Edge-Only' and counts() == empty, {'mode': opt('polypen insert mode'), 'mesh': counts()})

    N().set_active_tool('retopoquick.relax'); yield 0.8
    before = opt('relax radius')
    yield from drag(at('Radius'), 60); more = opt('relax radius')
    yield from drag(at('Radius'), -40, cancel=True)
    record('a drag changes the radius, Esc puts it back', more > before and opt('relax radius') == more, {'before': before, 'dragged': more, 'after Esc': opt('relax radius')})
    shot('Relax_drag')

    items = B().bar_items('Relax')
    cells, s = B().layout(items, 200, lambda t, k: 6 * len(t) * k, 1.0)
    record('a narrow view stacks the settings and keeps them inside', len({c.y for c in cells}) == len(items) and all(abs(c.x) <= 100.01 and c.x + c.w <= 100.01 for c in cells), {'scale': s})
    area.spaces.active.show_region_ui = True; yield 0.8
    sidebar = next(r for r in area.regions if r.type == 'UI')
    cells, s = bar()
    before = opt('relax radius')
    yield from drag(at('Radius', 1))
    record('with the sidebar open the bar stays beside it and takes clicks', sidebar.width > 1 and cells[-1].x + cells[-1].w <= sidebar.x - region.x and opt('relax radius') == before + 1,
           {'bar ends': cells[-1].x + cells[-1].w, 'sidebar starts': sidebar.x - region.x})
    shot('Relax_sidebar')
    times = []
    with bpy.context.temp_override(**ov()):
        for _ in range(200):
            t = time.perf_counter(); B().bar_cells(bpy.context); times.append(time.perf_counter() - t)
    results['meta']['layout ms'] = round(sorted(times)[100] * 1000, 3)
    area.spaces.active.show_region_ui = False; yield 0.5
    area.spaces.active.show_gizmo = False; yield 0.4
    before = opt('relax radius')
    yield from drag(at('Radius', 1))
    record('Show Gizmo off hides the bar: it takes no click', opt('relax radius') == before)
    area.spaces.active.show_gizmo = True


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
            o['relax radius'] = 100                 # (saved by the last run)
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
