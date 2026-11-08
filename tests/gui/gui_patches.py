"""G: Patches / Patch Solver / AutoFill (M15) in a live RetopoFlow session + visual regression.

    blender --factory-startup --python tests/gui/gui_patches.py -- --out tests/_out/gui_patches.json

One target with representative boundaries over a flat source (top view): simple hole, long
hole, L hole, C hole, notched hole, irregular hole, unequal bridge, n-gon, plus two scenes with
loops (two-loop loft, three-loop loft). For each case, with the real Patches tool:
  - preview: the BMesh is unchanged (counts and coordinates) while the solution is shown,
  - parameter changes (offset / segments / solution) re-solve without re-analysing the selection,
  - the previewed solution is valid; Fill commits it; the result validates (topology_check),
  - RF undo restores the exact previous mesh, RF redo reapplies it,
  - cancel (deselect) clears the preview and leaves the mesh unchanged,
  - a screenshot of the preview is saved (tests/_out/patches_visual/<case>.png) with its
    structural description (faces, triangles, poles, kind) in the JSON.
Then the standalone AutoFill operator (Edit Mode, no RetopoFlow): fills a hole as one Blender
undo step, its redo with another Offset, and refuses an unsupported selection.
Writes JSON (scenarios); exits Blender.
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
OUT = Path(ARGS[ARGS.index('--out') + 1]) if '--out' in ARGS else REPO / 'tests' / '_out' / 'gui_patches.json'
SHOTS = OUT.resolve().parent / 'patches_visual'
results = {'meta': {'blender': bpy.app.version_string}, 'scenarios': [], 'errors': [], 'visual': {}}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def record(name, ok, detail):
    results['scenarios'].append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('SCENARIO', 'ok  ' if ok else 'FAIL', name, detail)


# ----------------------------------------------------------------------------- scenes

CASES = {
    # name: (origin x, origin y, nx, ny, hole cells)
    'simple hole':    (0, 0, 3, 3, {(1, 1)}),
    'long hole':      (5, 0, 8, 4, {(i, j) for i in range(1, 7) for j in (1, 2)}),
    'L hole':         (15, 0, 7, 7, {(i, 1) for i in range(1, 6)} | {(i, 2) for i in range(1, 6)} | {(1, j) for j in range(1, 6)} | {(2, j) for j in range(1, 6)}),
    'C hole':         (0, 9, 8, 8, {(i, 1) for i in range(1, 7)} | {(i, 6) for i in range(1, 7)} | {(1, j) for j in range(1, 7)}),
    'notched hole':   (10, 9, 8, 5, {(i, j) for i in range(1, 7) for j in (1, 2)} | {(3, 3), (4, 3)}),
    'concave hole':   (20, 9, 7, 6, {(1, 1), (2, 1), (3, 1), (3, 2), (3, 3), (2, 3), (4, 3), (5, 3)}),
    'irregular hole': (0, 19, 7, 7, {(i, j) for i in range(2, 5) for j in range(2, 5)}),
}


def build_grid_scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=20, y_segments=20, size=1.0)
    bmesh.ops.scale(bm, vec=(20.0, 20.0, 1.0), verts=bm.verts)
    bmesh.ops.translate(bm, vec=(14.0, 14.0, -0.01), verts=bm.verts)
    me = bpy.data.meshes.new('pt_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('pt_source', me)
    bpy.context.scene.collection.objects.link(src)
    bm = bmesh.new()
    import random
    rnd = random.Random(3)
    for name, (ox, oy, nx, ny, holes) in CASES.items():
        vs = {}
        def V(i, j):
            if (i, j) not in vs:
                jit = (rnd.uniform(-0.2, 0.2), rnd.uniform(-0.2, 0.2)) if name == 'irregular hole' and 0 < i < nx and 0 < j < ny else (0, 0)
                vs[(i, j)] = bm.verts.new((ox + i + jit[0], oy + j + jit[1], 0.0))
            return vs[(i, j)]
        for i in range(nx):
            for j in range(ny):
                if (i, j) in holes: continue
                bm.faces.new((V(i, j), V(i + 1, j), V(i + 1, j + 1), V(i, j + 1)))
    # unequal bridge: strip of 6 below, strip of 4 above
    a = [bm.verts.new((10 + i, 19, 0)) for i in range(7)]; a2 = [bm.verts.new((10 + i, 18, 0)) for i in range(7)]
    for i in range(6): bm.faces.new((a2[i], a2[i + 1], a[i + 1], a[i]))
    b = [bm.verts.new((10 + i * 1.5, 24, 0)) for i in range(5)]; b2 = [bm.verts.new((10 + i * 1.5, 25, 0)) for i in range(5)]
    for i in range(4): bm.faces.new((b[i], b[i + 1], b2[i + 1], b2[i]))
    # n-gon: a 4 x 4 patch with a dissolved 2 x 2 middle
    ng = {}
    def N(i, j):
        if (i, j) not in ng: ng[(i, j)] = bm.verts.new((20 + i, 19 + j, 0))
        return ng[(i, j)]
    inner = []
    for i in range(4):
        for j in range(4):
            f = bm.faces.new((N(i, j), N(i + 1, j), N(i + 1, j + 1), N(i, j + 1)))
            if 1 <= i <= 2 and 1 <= j <= 2: inner.append(f)
    bmesh.ops.dissolve_faces(bm, faces=inner)
    bm.normal_update()
    me = bpy.data.meshes.new('pt_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('pt_target', me)
    bpy.context.scene.collection.objects.link(tgt)
    return tgt


def build_loop_scene(n_loops):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=False, segments=48, radius1=1.02, radius2=1.02, depth=12.0)
    me = bpy.data.meshes.new('pt_source'); bm.to_mesh(me); bm.free()
    src = bpy.data.objects.new('pt_source', me)
    bpy.context.scene.collection.objects.link(src)
    bm = bmesh.new()
    zs = {2: [-3.0, 3.0], 3: [-4.0, 0.0, 4.0]}[n_loops]
    counts = {2: [12, 12], 3: [12, 12, 12]}[n_loops]
    for z, n in zip(zs, counts):
        lo = [bm.verts.new((math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n), z)) for i in range(n)]
        hi = [bm.verts.new((math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n), z + 0.5)) for i in range(n)]
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    bm.normal_update()
    me = bpy.data.meshes.new('pt_target'); bm.to_mesh(me); bm.free()
    tgt = bpy.data.objects.new('pt_target', me)
    bpy.context.scene.collection.objects.link(tgt)
    return tgt


def enter_edit(tgt, view):
    bpy.context.view_layer.update()
    for o in bpy.context.view_layer.objects: o.select_set(False)
    tgt.select_set(True)
    bpy.context.view_layer.objects.active = tgt
    bpy.ops.object.mode_set(mode='EDIT')
    win, area, region = view3d()
    r3d = area.spaces.active.region_3d
    r3d.view_perspective = 'ORTHO'
    if view == 'top':
        r3d.view_rotation = Quaternion((1, 0, 0, 0))
        r3d.view_location = (14.0, 14.0, 0.0)
        r3d.view_distance = 34.0
    else:
        r3d.view_rotation = Quaternion((math.cos(math.pi / 4), math.sin(math.pi / 4), 0, 0))
        r3d.view_location = (0, 0, 0)
        r3d.view_distance = 14.0


# ----------------------------------------------------------------------------- helpers in the session

def mesh_state(rf):
    bm = rf.rftarget.bme
    return (len(bm.verts), len(bm.edges), len(bm.faces), tuple(tuple(round(c, 6) for c in v.co) for v in bm.verts))


def select_edges(rf, edges, faces=()):
    rf.deselect_all()
    T = rf.rftarget
    if edges: rf.select([T._wrap_bmedge(e) for e in edges], supparts=False, only=False)
    if faces: rf.select([T._wrap_bmface(f) for f in faces], supparts=False, only=False)


def hole_edges_near(bm, ox, oy, nx, ny):
    return [e for e in bm.edges if len(e.link_faces) == 1 and all(ox + 0.5 <= v.co.x <= ox + nx - 0.5 + 0.21 and oy + 0.5 <= v.co.y <= oy + ny - 0.5 + 0.21 for v in e.verts)
            and all(ox < v.co.x < ox + nx and oy < v.co.y < oy + ny for v in e.verts)]


def zoom_to(rf, pts, pad=1.5):
    r3d = rf.actions.r3d
    c = sum(pts, Vector()) / len(pts)
    size = max(max((p - c).length for p in pts), 1.0)
    r3d.view_location = c
    r3d.view_distance = size * 2 * pad


def screenshot(name):
    """Window screenshot of the live preview (PNG)."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    win, area, region = view3d()
    path = SHOTS / (name.replace(' ', '_') + '.png')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        try:
            bpy.ops.screen.screenshot(filepath=str(path))
        except Exception as e:
            return f'screenshot failed: {e}'
    return str(path)


def svg(name, rf, sol, flatten):
    """Structural drawing of the solution and the existing faces around it (SVG)."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    pv = sol.preview()
    pts = [flatten(Vector(p)) for p in pv['points']]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pad = max(x1 - x0, y1 - y0) * 0.25 + 0.5
    x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
    W = 640
    k = W / max(x1 - x0, y1 - y0)
    T = lambda p: ((p[0] - x0) * k, (y1 - p[1]) * k)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{W}" viewBox="0 0 {W} {W}">',
           '<rect width="100%" height="100%" fill="#1d1f24"/>']
    l2w = rf.rftarget.xform.l2w_point
    for f in rf.rftarget.bme.faces:
        ps = [T(flatten(Vector(l2w(v.co)))) for v in f.verts]
        if any(not (-50 <= x <= W + 50 and -50 <= y <= W + 50) for x, y in ps): continue
        out.append('<polygon points="%s" fill="#3a3f4a" stroke="#8a90a0" stroke-width="1"/>' % ' '.join(f'{x:.1f},{y:.1f}' for x, y in ps))
    for f in pv['faces']:
        ps = [T(pts[i]) for i in f]
        col = '#3fbf6f' if len(f) == 4 else '#f08a1c'
        out.append('<polygon points="%s" fill="%s" fill-opacity="0.55" stroke="#c9ffd9" stroke-width="1.5"/>' % (' '.join(f'{x:.1f},{y:.1f}' for x, y in ps), col))
    for i in pv['poles']:
        x, y = T(pts[i]); out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="#ff40ff"/>')
    q = sol.quality
    out.append(f'<text x="10" y="20" fill="#ffffff" font-family="monospace" font-size="13">{name}: {sol.kind}, {q["faces"]} faces, {q["tris"]} tri, {q["poles"]} poles, aspect max {q["aspect_max"]:.2f}</text>')
    out.append('</svg>')
    # the same drawing as PNG (rasterized here: screenshots do not work when driven from a timer)
    from tests.common.raster import Canvas
    cv = Canvas(W, W)
    for f in rf.rftarget.bme.faces:
        fl = [flatten(Vector(l2w(v.co))) for v in f.verts]
        if max(q[0] for q in fl) - min(q[0] for q in fl) > 3.0: continue
        ps = [T(q) for q in fl]
        if any(not (-50 <= x <= W + 50 and -50 <= y <= W + 50) for x, y in ps): continue
        cv.polygon(ps, (58, 63, 74))
        for a2, b2 in zip(ps, ps[1:] + ps[:1]): cv.line(a2, b2, (138, 144, 160))
    seam = lambda f: max(pts[i][0] for i in f) - min(pts[i][0] for i in f) > 3.0     # cylinder unwrap seam
    for f in pv['faces']:
        if seam(f): continue
        ps = [T(pts[i]) for i in f]
        cv.polygon(ps, (63, 191, 111) if len(f) == 4 else (240, 138, 28), 0.55)
    for f in pv['faces']:
        if seam(f): continue
        ps = [T(pts[i]) for i in f]
        for a2, b2 in zip(ps, ps[1:] + ps[:1]): cv.line(a2, b2, (201, 255, 217), 2)
    for i in pv['poles']: cv.dot(T(pts[i]), (255, 64, 255), 5)
    cv.png(str(SHOTS / (name.replace(' ', '_') + '.png')))
    path = SHOTS / (name.replace(' ', '_') + '.svg')
    path.write_text(chr(10).join(out), encoding='utf-8')
    return str(path)


def run_case(rf, tool, name, edges=(), faces=(), params=None):
    TC = sys.modules['retopoflow.retopoflow.rfmesh.topology_check']
    O = sys.modules['retopoflow.retopoflow.rfmesh.mesh_ops']
    bm = rf.rftarget.bme
    if edges or faces:
        pts = [Vector(rf.rftarget.xform.l2w_point(v.co)) for e in (list(edges) + list(faces)) for v in e.verts]
        zoom_to(rf, pts)
    select_edges(rf, edges, faces)
    rf._draw_count += 1
    rf.get_accel_visible(force=True)
    tool.ps_params.update(solution=0, offset=0, segments=0, twist=0, steps=1, smooth=0)
    for k, v in (params or {}).items(): tool.ps_params[k] = v
    s0 = mesh_state(rf)
    t = time.perf_counter()
    tool.update()
    ms_full = (time.perf_counter() - t) * 1000
    sol = tool.ps_current()
    unchanged = mesh_state(rf) == s0
    pin_obj = tool.ps_input
    # parameter change: only the solutions are rebuilt
    t = time.perf_counter()
    tool.var_offset = tool.ps_params['offset'] + 1
    ms_param = (time.perf_counter() - t) * 1000
    same_input = tool.ps_input is pin_obj
    still = mesh_state(rf) == s0
    tool.var_offset = tool.ps_params['offset'] - 1
    sol = tool.ps_current()
    shot = None      # (window screenshots block / come out empty when driven from a timer; the SVG is the record)
    flatten = (lambda p: (p.x, p.y)) if 'loft' not in name else (lambda p: (math.atan2(p.y, p.x) * 1.0, p.z))
    drawing = svg(name, rf, sol, flatten) if sol else None
    desc = {'kind': sol.kind if sol else None, 'valid': sol.valid if sol else None,
            'solution': sol.describe() if sol else tool.ps_message, 'solutions': len(tool.ps_solutions),
            'classification': sys.modules['retopoflow.retopoflow.rfmesh.patch_solver'].classify(tool.ps_input) if tool.ps_input else None,
            'quality': {k: (round(v, 3) if isinstance(v, float) else v) for k, v in (sol.quality or {}).items() if k != 'pole_points'} if sol else None,
            'screenshot': shot, 'drawing': drawing}
    results['visual'][name] = desc
    ok_preview = bool(sol and sol.valid and unchanged and still and same_input)
    record(f'{name}: preview (mesh unchanged, valid, params re-solve only)', ok_preview,
           dict(desc, ms_full=round(ms_full, 1), ms_param=round(ms_param, 1)))
    if not ok_preview: return
    # M16A: Shift + Wheel cycles the strategies, Alt + Wheel moves the transitions (preview only)
    n = len(tool.ps_solutions)
    if n > 1:
        names = []
        for _ in range(n):
            names.append((tool.ps_current().name, tuple(tool.ps_current().B.faces)))
            tool.next_solution(+1)
        record(f'{name}: Shift + Wheel cycles {n} strategies and wraps around', len(set(names)) == n and tool.ps_params['solution'] % n == 0
               and mesh_state(rf) == s0, {'strategies': [x[0] for x in names]})
    pv0 = tool.ps_current().preview()
    moved = False
    for _ in range(3):
        tool.next_offset(+1)
        pv1 = tool.ps_current().preview() if tool.ps_current() else None
        if pv1 and (pv1['faces'] != pv0['faces'] or any((a - b).length > 1e-6 for a, b in zip(pv1['points'], pv0['points']))): moved = True
    tool.var_offset = 0
    results['visual'][name]['transition movable'] = moved
    nf0 = len(bm.faces)
    depth = len(rf._undostack._undo)
    before_faces = set(bm.faces)
    tool.fill_patch()
    bm = rf.rftarget.bme
    new = [f for f in bm.faces if f not in before_faces]
    border = set(sys.modules['retopoflow.retopoflow.rfmesh.patch_solver'].patch_border(new))
    sel_e = {e for e in bm.edges if e.select}
    record(f'{name}: after the commit only the outer edges of the patch are selected (faces not)',
           sel_e == border and not any(f.select for f in bm.faces), {'outer edges': len(border), 'selected edges': len(sel_e)})
    tool.update()
    record(f'{name}: no ghost preview after the commit', tool.ps_current() is None, {'preview': tool.ps_current() and tool.ps_current().name})
    # re-patch the same area: the solver sees the real (filled) mesh, not the previous patch
    select_edges(rf, [e for e in edges if e.is_valid], [f for f in faces if f.is_valid] if faces else ())
    tool.update()
    again = tool.ps_current()
    record(f'{name}: re-patching the filled area shows no stale patch', again is None or not any(
        set(f) <= set(range(len(again.B.items))) and all(not again.B.is_new(i) for i in f) for f in again.B.faces),
        {'preview': again and again.name})
    rf.deselect_all()
    probs = TC.check(bm, new, to_world=lambda co: Vector(rf.rftarget.xform.l2w_point(co)))
    after = mesh_state(rf)
    committed = len(bm.faces) - nf0 + (len(faces) if faces else 0) == sol.quality['faces'] and not probs and O.validate(bm) == []
    record(f'{name}: fill commits a valid patch', committed, {'new faces': len(bm.faces) - nf0, 'problems': probs[:3]})
    rf.undo_pop()
    undone = mesh_state(rf) == s0
    rf.redo_pop()
    redone = mesh_state(rf) == after
    record(f'{name}: undo restores, redo reapplies', undone and redone, {'undo': undone, 'redo': redone})
    rf.undo_pop()
    # cancel: deselect -> no preview, mesh unchanged
    rf.deselect_all()
    tool.update()
    record(f'{name}: cancel (deselect) clears the preview', tool.ps_current() is None and mesh_state(rf) == s0, {})


def grid_cases(rf, tool):
    bm = rf.rftarget.bme
    for name, (ox, oy, nx, ny, holes) in CASES.items():
        bm = rf.rftarget.bme
        run_case(rf, tool, name, edges=hole_edges_near(bm, ox, oy, nx, ny))
    bm = rf.rftarget.bme
    e0 = [e for e in bm.edges if len(e.link_faces) == 1 and all(abs(v.co.y - 19) < 1e-6 for v in e.verts) and all(v.co.x >= 9.9 and v.co.x <= 16.1 for v in e.verts)]
    e1 = [e for e in bm.edges if len(e.link_faces) == 1 and all(abs(v.co.y - 24) < 1e-6 for v in e.verts)]
    run_case(rf, tool, 'unequal bridge', edges=e0 + e1, params={'segments': 4})
    bm = rf.rftarget.bme
    ngon = [f for f in bm.faces if len(f.verts) > 4]
    run_case(rf, tool, 'n-gon replacement', faces=ngon)


def loop_cases(rf, tool, n):
    bm = rf.rftarget.bme
    ends = sorted({round(v.co.z, 3) for v in bm.verts})
    inner = ends[1:-1]                                     # loops facing each other
    edges = [e for e in bm.edges if len(e.link_faces) == 1 and round(e.verts[0].co.z, 3) in inner and round(e.verts[1].co.z, 3) in inner]
    run_case(rf, tool, f'{n}-loop loft', edges=edges, params={'segments': 3})


def autofill_operator():
    """The standalone operator (Edit Mode, RetopoFlow not running): Blender undo / redo."""
    tgt = build_grid_scene()
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='autofill test scene')       # (the scene was built through bpy.data)
    enter_edit(tgt, 'top')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='edit mode')
    tgt = bpy.data.objects['pt_target']
    bm = bmesh.from_edit_mesh(tgt.data)
    ox, oy, nx, ny, holes = CASES['long hole']
    for e in bm.edges: e.select_set(False)
    hole = hole_edges_near(bm, ox, oy, nx, ny)
    for e in hole: e.select_set(True)
    bmesh.update_edit_mesh(tgt.data)
    nf0 = len(bm.faces)
    win, area, region = view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo_push(message='before autofill')
    with bpy.context.temp_override(window=win, area=area, region=region):
        r = bpy.ops.cgcookie.retopoflow_autofill('EXEC_DEFAULT', True)    # (undo=True: as a UI call)
    tgt = bpy.data.objects['pt_target']
    bm = bmesh.from_edit_mesh(tgt.data)
    filled = len(bm.faces) - nf0
    record('AutoFill operator fills the selected hole', r == {'FINISHED'} and filled == 12, {'result': list(r), 'new faces': filled})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    tgt = bpy.data.objects['pt_target']
    bm = bmesh.from_edit_mesh(tgt.data)
    record('AutoFill operator: Blender undo restores', len(bm.faces) == nf0, {'faces': len(bm.faces), 'before': nf0})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.redo()
    tgt = bpy.data.objects['pt_target']
    bm = bmesh.from_edit_mesh(tgt.data)
    record('AutoFill operator: Blender redo reapplies', len(bm.faces) == nf0 + 12, {'faces': len(bm.faces)})
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
        # redo panel: the same operator run again with another setting (what the panel does)
        r2 = bpy.ops.cgcookie.retopoflow_autofill('EXEC_DEFAULT', True, smooth=2)
    tgt = bpy.data.objects['pt_target']
    bm = bmesh.from_edit_mesh(tgt.data)
    record('AutoFill operator: re-run with redo panel settings', r2 == {'FINISHED'} and len(bm.faces) == nf0 + 12, {'faces': len(bm.faces)})
    # unsupported: two separate open boundaries far apart and unrelated -> refuses, unchanged
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.ed.undo()
    tgt = bpy.data.objects['pt_target']
    bm = bmesh.from_edit_mesh(tgt.data)
    for e in bm.edges: e.select_set(False)
    for f in bm.faces: f.select_set(False)
    border = [e for e in bm.edges if len(e.link_faces) == 1]
    picks = [border[0], border[len(border) // 3], border[2 * len(border) // 3]]
    for e in picks: e.select_set(True)
    bmesh.update_edit_mesh(tgt.data)
    n1 = len(bm.faces)
    with bpy.context.temp_override(window=win, area=area, region=region):
        r3 = bpy.ops.cgcookie.retopoflow_autofill('EXEC_DEFAULT', True)
    tgt = bpy.data.objects['pt_target']
    bm = bmesh.from_edit_mesh(tgt.data)
    record('AutoFill operator refuses an ambiguous selection (mesh unchanged)', r3 == {'CANCELLED'} and len(bm.faces) == n1, {'result': list(r3)})
    bpy.ops.object.mode_set(mode='OBJECT')


def driver():
    RF = sys.modules['retopoflow.retopoflow.retopoflow'].RetopoFlow
    phases = [('grid', lambda: (build_grid_scene(), 'top')), ('loft2', lambda: (build_loop_scene(2), 'front')),
              ('loft3', lambda: (build_loop_scene(3), 'front'))]
    for name, make in phases:
        tgt, view = make()
        enter_edit(tgt, view)
        yield 0.3
        win, area, region = view3d()
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.cgcookie.retopoflow('INVOKE_DEFAULT')
        t0 = time.time()
        while not (RF.instance and getattr(RF.instance, 'loading_done', False)):
            if time.time() - t0 > 180: raise RuntimeError('RF did not load')
            yield 0.2
        rf = RF.instance
        yield 0.5
        try:
            tool = next(t for t in rf.rftools if t.name == 'Patches')
            rf.select_rftool(tool)
            yield 0.2
            if name == 'grid': grid_cases(rf, tool)
            else: loop_cases(rf, tool, 2 if name == 'loft2' else 3)
        except Exception:
            results['errors'].append(f'{name}: ' + traceback.format_exc())
        rf.done(cancel=True)
        t0 = time.time()
        while RF.instance and time.time() - t0 < 30: yield 0.2
        yield 0.3
    try:
        autofill_operator()
    except Exception:
        results['errors'].append('autofill operator: ' + traceback.format_exc())


GEN = None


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
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
    print('PT_DONE', OUT)
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=1.0)
