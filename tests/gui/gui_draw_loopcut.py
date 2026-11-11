"""G: Draw's Shift edge loop cut (the Loops tool is gone) and Smart Fill staying quiet while you work.

    blender --factory-startup --enable-event-simulate --python tests/gui/gui_draw_loopcut.py -- --out tests/_out/gui_draw_loopcut.json

Real window events (Blender's event simulation): hold Shift, Shift LMB press / drag / release,
Esc, Ctrl Z. Writes JSON; exits.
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
from bpy_extras.view3d_utils import location_3d_to_region_2d  # noqa: E402
from mathutils import Quaternion, Vector  # noqa: E402

ARGS = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_draw_loopcut.json'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': []}
STEP = 0.07


def M(name): return sys.modules[name]


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail=None):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail or {}})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail or '')


class Ev:
    def __init__(self):
        self.win, self.area, self.region = view3d()
        self.xy = (10, 10); self.mods = set()

    def _e(self, t, v, **kw):
        x, y = self.xy
        self.win.event_simulate(t, v, x=int(self.region.x + x), y=int(self.region.y + y), **{m: True for m in self.mods}, **kw)

    def move(self, xy):
        self.xy = (float(xy[0]), float(xy[1])); self._e('MOUSEMOVE', 'NOTHING'); yield STEP

    def hold(self, mod):
        self.mods.add(mod)                                          # (as Blender sends it: the flag is on the key event too)
        self._e({'shift': 'LEFT_SHIFT', 'ctrl': 'LEFT_CTRL', 'alt': 'LEFT_ALT'}[mod], 'PRESS'); self._e('MOUSEMOVE', 'NOTHING'); yield STEP

    def let_go(self, mod):
        self.mods.discard(mod); self._e({'shift': 'LEFT_SHIFT', 'ctrl': 'LEFT_CTRL', 'alt': 'LEFT_ALT'}[mod], 'RELEASE'); yield STEP

    def press(self, t='LEFTMOUSE'): self._e(t, 'PRESS'); yield STEP
    def release(self, t='LEFTMOUSE'): self._e(t, 'RELEASE'); yield STEP

    def key(self, t, mods=()):
        for m in mods: yield from self.hold(m)
        yield from self.press(t); yield from self.release(t)
        for m in mods: yield from self.let_go(m)


def scene(build):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT': bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new(); bmesh.ops.create_grid(bm, x_segments=50, y_segments=50, size=8.0)
    me = bpy.data.meshes.new('lc_source'); bm.to_mesh(me); bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new('lc_source', me))
    bm = bmesh.new(); build(bm)
    me = bpy.data.meshes.new('lc_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('lc_target', me); bpy.context.scene.collection.objects.link(tgt)
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True); bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'; r3d.view_rotation = Quaternion((1, 0, 0, 0)); r3d.view_location = (0, 0, 0); r3d.view_distance = 10


def grid(bm, n=4, s=1.0, holes=(), wire=False):
    x0 = -n * s / 2
    vs = [[bm.verts.new((x0 + i * s, x0 + j * s, 0.01)) for j in range(n + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if (i, j) not in holes: bm.faces.new((vs[i][j], vs[i + 1][j], vs[i + 1][j + 1], vs[i][j + 1]))
    for v in [v for v in bm.verts if not v.link_edges]: bm.verts.remove(v)
    if wire:                                                        # a loose wire edge away from the quads
        a, b = bm.verts.new((3.0, -2.0, 0.01)), bm.verts.new((3.0, 2.0, 0.01)); bm.edges.new((a, b))


def counts(rf):
    bm = rf.rftarget.bme
    return (len(bm.verts), len(bm.edges), len(bm.faces))


def session(make, body):
    make()
    yield 0.3
    RF = M('retopoflow.retopoflow.retopoflow').RetopoFlow
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
    t0 = time.time()
    while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
        if time.time() - t0 > 120: raise RuntimeError('RF did not load')
        yield 0.2
    rf = RF.instance
    yield 0.5
    for e in list(rf.document.body.children):
        if 'alertdialog' in str(e) or 'id="helpsystem"' in str(e): rf.document.body.delete_child(e)
    yield 0.2
    try:
        yield from body(rf)
    except Exception:
        results['errors'].append(f'{body.__name__}: ' + traceback.format_exc())
    rf.done(cancel=True)
    t0 = time.time()
    while RF.instance and time.time() - t0 < 30: yield 0.2
    yield 0.3


def wait_state(rf, tool, state, timeout=1.0):
    t0 = time.time()
    while tool._fsm.state != state and time.time() - t0 < timeout: yield 0.03


def phase_tools(rf):
    names = [t.name for t in rf.rftools]
    shown = [t.name for t in rf.rftools if not t.embedded]
    km = M('retopoflow.config.keymaps').get_keymaps()
    buttons = [i for i, n, _ in M('retopoflow.retopoflow.native_ui').TOOLS]      # the Edit Mode toolbar tools
    record('Loops and Cut are no tools of their own any more (no toolbar button, pie entry, shortcut or start operator); 7 toolbar tools',
           'Loops' not in names and 'Knife' not in shown and len(shown) == 8 and len(buttons) == 7      # (toolbar: the seven RetopoQuick tools; Select is Blender's own selection)
           and not hasattr(bpy.types, 'CGCOOKIE_OT_retopoflow_loops') and not hasattr(bpy.types, 'CGCOOKIE_OT_retopoflow_knife')
           and 'loops tool' not in km and 'knife tool' not in km and 'knife quick' not in km,
           {'tools': [t.label for t in rf.rftools if not t.embedded], 'toolbar buttons': len(buttons)})
    yield 0.1


def phase_loopcut(rf):
    tool = next(t for t in rf.rftools if t.name == 'PolyPen')
    rf.select_rftool(tool)
    ev = Ev()
    win, area, region = view3d()
    P = lambda x, y: location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, 0.01)) * rf.unit_scaling_factor)
    rf.deselect_all(); rf.dirty()
    c0 = counts(rf)
    # hover an edge of the middle column (x = 0, between y = 0 and 1), hold Shift: the preview
    yield from ev.move(P(0.0, 0.3))
    yield from ev.hold('shift')
    yield from wait_state(rf, tool, 'loop cut')
    prev = tool._fsm.state == 'loop cut' and bool(getattr(tool, 'lc_edges_', None))
    record('Draw: holding Shift over a quad strip shows the edge loop preview (mesh unchanged)', prev and counts(rf) == c0,
           {'state': tool._fsm.state, 'preview edges': len(tool.lc_edges_ or [])})
    # Shift LMB: insert, drag to slide, release
    yield from ev.press()
    yield from wait_state(rf, tool, 'loop cut slide')
    c1 = counts(rf)
    sliding = tool._fsm.state == 'loop cut slide'
    yield from ev.move(P(0.15, 0.3)); yield from ev.move(P(0.3, 0.3)); yield 0.2
    yield from ev.release()
    yield from ev.let_go('shift')
    yield from wait_state(rf, tool, 'main')
    c2 = counts(rf)
    TC = M('retopoflow.retopoflow.rfmesh.topology_check')
    probs = TC.check(rf.rftarget.bme, list(rf.rftarget.bme.faces))
    sel = len([e for e in rf.rftarget.bme.edges if e.select])
    record('Shift LMB inserts the edge loop across the whole strip (4 new quads), it slides with the mouse, release confirms; valid',
           sliding and c1[2] == c0[2] + 4 and c2 == c1 and tool._fsm.state == 'main' and not probs and sel == 4,
           {'before / inserted / after': [c0, c1, c2], 'selected edges': sel, 'problems': probs[:1]})
    # one undo step
    yield from ev.move((region.width * 0.5, region.height * 0.12))     # bare viewport (no RF panel under the mouse)
    yield from ev.key('Z', ('ctrl',)); yield 0.3
    record('Ctrl Z removes the inserted loop in one step', counts(rf) == c0, {'after undo': counts(rf)})
    # Esc while sliding removes it
    yield from ev.move(P(0.0, -0.6))
    yield from ev.hold('shift')
    yield from wait_state(rf, tool, 'loop cut')
    yield from ev.press()
    yield from wait_state(rf, tool, 'loop cut slide')
    inserted = counts(rf)[2] > c0[2]
    yield from ev.move(P(0.2, -0.6))
    yield from ev.key('ESC')
    yield from ev.release()
    yield from ev.let_go('shift')
    yield from wait_state(rf, tool, 'main')
    record('Esc while sliding removes the new loop (mesh as before)', inserted and counts(rf) == c0, {'after Esc': counts(rf)})
    # Shift + click away from quads (the wire edge): selection add, no loop
    rf.deselect_all(); rf.dirty()
    W = lambda v: Vector(rf.rftarget.xform.l2w_point(v.co)) / rf.unit_scaling_factor
    first = next(v for v in rf.rftarget.bme.verts if abs(W(v).x + 2) < 1e-3 and abs(W(v).y + 2) < 1e-3)
    rf.select(rf.rftarget._wrap_bmvert(first), only=True); rf.dirty()
    yield from ev.move(P(3.0, 0.0))
    yield from ev.hold('shift')
    yield 0.2
    state = tool._fsm.state
    yield from ev.press(); yield from ev.release()
    yield from ev.let_go('shift')
    yield 0.3
    wire = next((e for e in rf.rftarget.bme.edges if not e.link_faces), None)
    record('Shift over a wire edge (no quad strip): no preview; Shift click still adds to the selection',
           state == 'main' and wire is not None and wire.select and first.select and counts(rf) == c0, {'state while Shift': state, 'wire selected': bool(wire and wire.select), 'first still selected': first.select, 'counts': counts(rf)})


def phase_cut(rf):
    draw = next(t for t in rf.rftools if t.name == 'PolyPen')
    rf.select_rftool(draw)
    ev = Ev()
    win, area, region = view3d()
    P = lambda x, y: location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, 0.01)) * rf.unit_scaling_factor)
    rf.deselect_all(); rf.dirty()
    c0 = counts(rf)
    if '--debug' in ARGS:
        import traceback as _tb
        kn = next(t for t in rf.rftools if t.name == 'Knife')
        kn._fsm._transition_listeners.append(lambda o, n: print('KNIFE', o, '->', n, 'from_draw', getattr(kn, 'from_draw', None), 'alt', rf.actions.alt, ' <- '.join(f'{f.name}:{f.lineno}' for f in _tb.extract_stack(limit=7)[:-2])))
    yield from ev.move(P(0.4, -1.0))
    yield from ev.hold('alt')
    t0 = time.time()
    while rf.rftool.name != 'Knife' and time.time() - t0 < 1: yield 0.03
    knife = rf.rftool
    held = knife.name == 'Knife'
    yield 0.2
    state = knife._fsm.state
    btn = M('retopoflow.retopoflow.native_ui')._active_tool_name(bpy.context) == 'PolyPen'
    record('Draw: holding Alt switches to Cut (Properties > RetopoQuick still shows Draw as the tool)', held and state == 'insert' and btn,
           {'tool': rf.rftool.label, 'state': state})
    # Alt LMB on an edge, then Alt LMB on the next edge across a quad: the quad is cut in two
    yield from ev.press(); yield from ev.release(); yield 0.2
    yield from ev.move(P(0.6, 0.0))
    yield from ev.press(); yield from ev.release(); yield 0.3
    c1 = counts(rf)
    TC = M('retopoflow.retopoflow.rfmesh.topology_check')
    probs = TC.check(rf.rftarget.bme, list(rf.rftarget.bme.faces))
    yield from ev.let_go('alt')
    t0 = time.time()
    while rf.rftool.name != 'PolyPen' and time.time() - t0 < 1: yield 0.03
    yield 0.2
    record('Alt LMB on two edges cuts the quad between them (2 new verts, 1 new face); releasing Alt returns to Draw',
           c1[0] == c0[0] + 2 and c1[2] == c0[2] + 1 and not probs and rf.rftool.name == 'PolyPen' and counts(rf) == c1,
           {'before / after': [c0, c1], 'tool after': rf.rftool.label, 'problems': probs[:1]})
    yield from ev.move((region.width * 0.5, region.height * 0.12))
    for _ in range(4):
        if counts(rf) == c0: break
        yield from ev.key('Z', ('ctrl',)); yield 0.3
    record('Ctrl Z takes the cut back; the tool is Draw again (not the hidden Cut)', counts(rf) == c0 and rf.rftool.name == 'PolyPen', {'after undo': counts(rf), 'tool': rf.rftool.label})
    # Esc while Alt is held: the cut in progress is dropped (nothing cut); releasing Alt returns to Draw
    yield from ev.move(P(0.4, 1.0))
    yield from ev.hold('alt')
    t0 = time.time()
    while rf.rftool.name != 'Knife' and time.time() - t0 < 1: yield 0.03
    yield from ev.press(); yield from ev.release(); yield 0.2       # first cut point (splits the edge)
    started = rf.rftool.knife_start is not None or counts(rf) != c0
    yield from ev.key('ESC'); yield 0.2
    dropped = rf.rftool.knife_start is None
    yield from ev.move(P(0.6, 2.0)); yield 0.2
    still = rf.rftool.name
    yield from ev.let_go('alt')
    t0 = time.time()
    while rf.rftool.name != 'PolyPen' and time.time() - t0 < 1: yield 0.03
    record('Esc while holding Alt drops the cut in progress (no line to the next point); releasing Alt returns to Draw',
           started and dropped and still == 'Knife' and rf.rftool.name == 'PolyPen', {'tool while Alt': still, 'tool after': rf.rftool.label, 'knife state': rf.rftool._fsm.state, 'from_draw': getattr(rf.rftool, 'from_draw', None), 'alt': rf.actions.alt, 'started': started, 'dropped': dropped, 'fsm': rf.fsm.state})


def phase_smart_fill(rf):
    tool = next(t for t in rf.rftools if t.name == 'PolyStrips')
    rf.select_rftool(tool)
    win, area, region = view3d()
    P = lambda x, y: location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector((x, y, 0.01)) * rf.unit_scaling_factor)
    bm = rf.rftarget.bme
    W = lambda v: Vector(rf.rftarget.xform.l2w_point(v.co)) / rf.unit_scaling_factor
    hole_boundary = [v for v in bm.verts if len(v.link_faces) < 4 and max(abs(W(v).x), abs(W(v).y)) < 1.5]
    rf.select([rf.rftarget._wrap_bmvert(v) for v in hole_boundary], only=True); rf.dirty()
    yield 0.2
    xy = P(0.5, 0.5)
    busy = rf.rg_hover(xy)
    rf.deselect_all(); rf.dirty()
    yield 0.2
    free = rf.rg_hover(xy)
    record('Smart Fill: no ghost over a boundary you are working on (its vertices selected, e.g. a ring Build just made); it shows once deselected',
           busy is None and free is not None, {'selected boundary verts': len(hole_boundary)})


def driver():
    yield from session(lambda: scene(lambda bm: grid(bm, wire=True)), phase_tools)
    yield from session(lambda: scene(lambda bm: grid(bm, wire=True)), phase_loopcut)
    yield from session(lambda: scene(lambda bm: grid(bm)), phase_cut)
    yield from session(lambda: scene(lambda bm: grid(bm, holes={(2, 2)})), phase_smart_fill)


GEN = None


def tick():
    global GEN
    try:
        if GEN is None:
            import retopoflow
            retopoflow.register()
            opts = M('retopoflow.config.options').options
            opts['source filter mode'] = 'ALL'; opts['welcome'] = False
            GEN = driver()
            return 0.5
        return next(GEN)
    except StopIteration:
        pass
    except Exception:
        results['errors'].append(traceback.format_exc())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('LC_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
