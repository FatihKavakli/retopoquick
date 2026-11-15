'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore
Modified for RetopoQuick by Fatih Kavaklı, 2026 (see README.md, Attribution).

    This program is free software: you can redistribute it and/or modify
    it under the terms of the GNU General Public License as published by
    the Free Software Foundation, either version 3 of the License, or
    (at your option) any later version.

    This program is distributed in the hope that it will be useful,
    but WITHOUT ANY WARRANTY; without even the implied warranty of
    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
    GNU General Public License for more details.

    You should have received a copy of the GNU General Public License
    along with this program.  If not, see <http://www.gnu.org/licenses/>.
'''

'''
Curve handles inside RetopoQuick (M19): ONE layer for every non-brush tool, driven by the selection
(rfmesh/curve_handles.py builds the paths: edge paths from PolyPen / Strokes / any edge selection,
face strips from PolyStrips, face patches). Visibility per tool (on by default in PolyStrips and
Strokes, RF4), Alt C toggles it.

    hover (screen space, UI-scaled radius) -> LMB drag a control point (on the surface) or a handle
    tip (view plane at its depth) -> the selection's vertices follow (curve_handles.apply: positions
    only, offset to the source kept, mirror-clamped through to_local) -> release validates (a fold
    reverts the drag) / Esc restores exactly
    V on a point: handle type AUTO -> VECTOR -> CORNER; I on the curve: insert a point;
    X / Del on a point: remove it. Every edit is one RF undo step.
    Double-click the curve (anywhere between points): a point is inserted where it was clicked
    (de Casteljau split: the curve keeps its shape) and follows the mouse while the button is
    held; Esc removes it again. A single click on the curve belongs to the curve layer (it starts
    the double-click) instead of selecting under it. Control points only: an insertion never
    changes the mesh topology.

Handle sets are rebuilt only when the target version (topology / selection), the tool or the
visibility changes, or when a set's elements went stale (undo, another tool's edit). Drawing uses
the cached sets; nothing scans the mesh per frame. Edited sets are stored with every RF undo step
(by vertex index) and put back on undo / redo, so inserted points and handle types come back with
the mesh. The curve's screen projection (hover) is cached per set edit and view.
'''

import time

from mathutils import Vector, Matrix

from ...lib.drawing import DrawCallbacks
from ...lib.fsm import FSM
from ...lib.globals import Globals
from ...lib.maths import Point, Point2D
from ...lib.blender import tag_redraw_all
from ...lib import blender_preferences as bprefs
from ...config.options import options
from ...geometry import curve_handles

BRUSH_TOOLS = {'Tweak', 'Relax'}
COLORS = {'AUTO': (0.95, 0.95, 0.95, 1.0), 'VECTOR': (1.0, 0.75, 0.2, 1.0), 'CORNER': (1.0, 0.35, 0.35, 1.0)}
CURVE_COLOR = (0.35, 0.8, 1.0, 0.8)
HOVER_COLOR = (1.0, 1.0, 0.3, 1.0)
ACTIVE_COLOR = (0.3, 1.0, 0.45, 1.0)
# screen-space sizes (px before UI scale; the point shader's `radius` is the dot's diameter)
POINT_SIZE, POINT_HOT, TIP_SIZE, HIT_MIN = 16, 20, 11, 16
CURVE_SAMPLES = 16          # projected samples per segment for the curve hit test (then refined)
DOUBLE_DIST = 8             # px: the second press of a double-click must be this close to the first
INSERT_EPS = 1e-3           # an insertion this close to a control point is that point (no insert)


class RQContext_CurveHandles:

    # ------------------------------------------------------------------ state

    def ch_option_key(self):
        name = self.rftool.name.lower() if getattr(self, 'rftool', None) else ''
        return f'curve handles {name}'

    def ch_visible(self):
        if not getattr(self, 'rftool', None) or self.rftool.name in BRUSH_TOOLS: return False
        key = self.ch_option_key()
        return key in options.default_options and bool(options[key])

    def ch_toggle(self):
        key = self.ch_option_key()
        if key in options.default_options:
            options[key] = not options[key]
            self.ch_invalidate()
            tag_redraw_all('curve handles toggled')

    def ch_invalidate(self):
        self._ch_key = None

    def ch_space(self):
        M = Matrix(self.rftarget.xform.mx_p)
        to_world = lambda co: M @ Vector(co)
        mm = self.rftarget.mirror_mod
        if mm and (mm.x or mm.y or mm.z):
            to_local = lambda p: Vector(self.rftarget.symmetry_real(Point(p), from_world=True, to_world=False))
        else:
            Mi = M.inverted_safe()
            to_local = lambda p: Mi @ Vector(p)
        return to_world, to_local

    def ch_key(self):
        return (self.rftarget.get_version(selection=True), self.rftool.name, id(self.rftarget.bme),
                options['curve handles spacing'], options['curve handles corner angle'])

    def ch_prepare(self, hs):
        '''Positions (and offsets from the source) of a set's vertices when it was created: every
        edit is a displacement from these, so successive drags do not accumulate errors.'''
        if hasattr(hs, 'start'): return
        to_world, _ = self.ch_space()
        hs.start = {v: Vector(to_world(v.co)) for v, _, _ in hs.path.followers}
        hs.offsets = {}
        for v, p in hs.start.items():
            r = self.nearest_sources_Point(Point(p))
            if r[0] is not None and r[1] is not None:
                hs.offsets[v] = (p - Vector(r[0])).dot(Vector(r[1]).normalized())

    @staticmethod
    def ch_geom_sig(sets):
        '''Where the sets' vertices are: Blender's own tools (G, R, S, ...) move the edit mesh without
        a change of the target's version, and the curve must follow them (it did in the session,
        whose moves were its own).'''
        return tuple(round(c, 6) for hs in sets for v, _, _ in hs.path.followers if v.is_valid for c in v.co)

    def ch_selection_sig(self):
        '''The selection as Blender keeps it (its own selecting does not change the target's version):
        its counts, read in O(1) (hashing every edge cost 3 ms per hover on a 10k-vertex target).
        A selection that changes with the same counts comes from a Blender operator, which the
        context already notices.'''
        me = self.rftarget.obj.data
        return (len(self.rftarget.bme.verts), me.total_vert_sel, me.total_edge_sel, me.total_face_sel)

    def ch_sets(self):
        '''The handle sets of the current selection (cached; rebuilt when it changed or went stale).'''
        if not self.ch_visible(): return []
        if getattr(self, '_ch_dragging', False): return self._ch_sets
        key = self.ch_key()
        sets = getattr(self, '_ch_sets', None)
        sel = self.ch_selection_sig()
        if (getattr(self, '_ch_key', None) == key and sets is not None and not any(hs.path.stale() for hs in sets)
                and getattr(self, '_ch_geom', None) == self.ch_geom_sig(sets) and getattr(self, '_ch_sel', None) == sel):
            return sets
        to_world, _ = self.ch_space()
        self._ch_sets = []
        try:
            for path in curve_handles.paths_from_selection(self.rftarget.bme, to_world,
                                                           corner_angle=options['curve handles corner angle']):
                try:
                    self._ch_sets.append(curve_handles.CurveHandleSet(path, spacing=options['curve handles spacing']))
                except curve_handles.CurveError:
                    pass
        except Exception as e:
            print(f'RetopoQuick curve handles: {e}')
            self._ch_sets = []
        self._ch_screen = {}
        pending, self._ch_pending = getattr(self, '_ch_pending', None), None
        if pending: self.ch_layout_apply(pending)
        # faces selected but no ordered strip among them: say why there are no handles (status bar)
        self._ch_note = None
        if not self._ch_sets and any(f.select for f in self.rftarget.bme.faces):
            self._ch_note = 'Curve needs 3+ quads in a row'
        self._ch_key = key
        self._ch_geom = self.ch_geom_sig(self._ch_sets)
        self._ch_sel = sel
        return self._ch_sets

    # ------------------------------------------------------------------ undo / redo of the curve state

    def ch_layout_state(self):
        '''The edited handle sets (control points, parameters, creation positions and offsets) keyed
        by their vertices' indices; stored with every RF undo step (None: nothing edited).'''
        sets = [hs for hs in (getattr(self, '_ch_sets', None) or []) if hs.version and not hs.path.stale()]
        if not sets: return None
        index = {v: i for i, v in enumerate(self.rftarget.bme.verts)}
        out = {}
        for hs in sets:
            key = tuple(index.get(v, -1) for v, _, _ in hs.path.followers)
            ctrl, params, base = hs.snapshot()
            out[key] = (ctrl, params, base,
                        {index[v]: Vector(p) for v, p in getattr(hs, 'start', {}).items() if v in index},
                        {index[v]: o for v, o in getattr(hs, 'offsets', {}).items() if v in index},
                        hs.version)
        return out

    def ch_restore_layout(self, layout):
        '''Undo / redo restored a state: its curve layout is applied when the sets are rebuilt.'''
        self._ch_pending = layout
        self.ch_invalidate()

    def ch_layout_apply(self, layout):
        verts = list(self.rftarget.bme.verts)
        index = {v: i for i, v in enumerate(verts)}
        for hs in self._ch_sets:
            rec = layout.get(tuple(index.get(v, -1) for v, _, _ in hs.path.followers))
            if rec is None: continue
            ctrl, params, base, start, offsets, version = rec
            if len(params) != len(hs.path.points) or not start: continue
            hs.restore((ctrl, params, base))
            hs.version = version
            hs.start = {verts[i]: Vector(p) for i, p in start.items() if i < len(verts)}
            hs.offsets = {verts[i]: o for i, o in offsets.items() if i < len(verts)}

    # ------------------------------------------------------------------ hover

    def ch_hover(self, xy=None):
        '''(set, kind, k, side) nearest to the mouse within the action distance: kind 'point' /
        'handle' / 'curve' (s, t), or None.'''
        xy = xy if xy is not None else self.actions.mouse
        if xy is None: return None
        xy = Vector(xy)
        P2 = self.Point_to_Point2D
        r = self.drawing.scale(max(options['action dist'], HIT_MIN))      # hit area larger than the dots
        best = None
        def consider(d, item):
            nonlocal best
            if d <= r and (best is None or d < best[0]): best = (d, item)
        for hs in self.ch_sets():
            for k, c in enumerate(hs.ctrl):
                p = P2(Point(c.pos))
                if p is not None: consider((Vector(p) - xy).length * 0.75, (hs, 'point', k, None))   # points win ties
                if self.ch_shows_handles(hs, k):
                    hi, ho = hs.handles(k)
                    for side, tip in (('in', hi), ('out', ho)):
                        q = P2(Point(tip))
                        if q is not None: consider((Vector(q) - xy).length, (hs, 'handle', k, side))
        if best: return best[1]
        hit = self.ch_curve_hit(xy, r)                          # the curve itself (insertion)
        return (hit[0], 'curve', hit[1], hit[2]) if hit else None

    def ch_curve_hit(self, xy, r):
        '''(set, segment, t, px) of the curve point nearest to region point xy within r px: the
        distance to the projected curve (a polyline of CURVE_SAMPLES per segment, so straight and
        curved segments, open and closed paths alike), then t refined on the curve itself, so the
        result is the clicked spot (not a sample, the segment middle or a vertex).'''
        xy = Vector(xy)
        P2 = self.Point_to_Point2D
        view = self.get_view_version()
        cache = self.__dict__.setdefault('_ch_screen', {})
        best = None
        for hs in self.ch_sets():
            ent = cache.get(id(hs))
            if ent is None or ent[0] is not hs or ent[1] != (view, hs.version):
                segs = []
                for s in range(hs.segments()):
                    pts = [P2(Point(hs.eval_param(s, j / CURVE_SAMPLES))) for j in range(CURVE_SAMPLES + 1)]
                    segs.append([Vector(p) if p is not None else None for p in pts])
                ent = cache[id(hs)] = (hs, (view, hs.version), segs)
            for s, pts in enumerate(ent[2]):
                for j in range(CURVE_SAMPLES):
                    a, b = pts[j], pts[j + 1]
                    if a is None or b is None: continue
                    ab = b - a
                    l2 = ab.length_squared
                    u = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, (xy - a).dot(ab) / l2))
                    d = (a + ab * u - xy).length
                    if d <= r and (best is None or d < best[3]): best = (hs, s, (j + u) / CURVE_SAMPLES, d)
        if best is None: return None
        hs, s, t, d = best
        def dist(tt):
            q = P2(Point(hs.eval_param(s, tt)))
            return (Vector(q) - xy).length if q is not None else float('inf')
        lo, hi = max(0.0, t - 1.0 / CURVE_SAMPLES), min(1.0, t + 1.0 / CURVE_SAMPLES)
        g = 0.3819660112501051
        a, b = lo + g * (hi - lo), hi - g * (hi - lo)
        fa, fb = dist(a), dist(b)
        for _ in range(30):                                     # golden-section search on the curve
            if fa <= fb:
                hi, b, fb = b, a, fa
                a = lo + g * (hi - lo); fa = dist(a)
            else:
                lo, a, fa = a, b, fb
                b = hi - g * (hi - lo); fb = dist(b)
        tt = (lo + hi) / 2
        dt = dist(tt)
        return (hs, s, tt, dt) if dt <= d + 1e-6 else (hs, s, t, d)

    def ch_shows_handles(self, hs, k):
        c = hs.ctrl[k]
        end = not hs.path.closed and k in (0, len(hs.ctrl) - 1)
        return c.kind != 'AUTO' or end

    # ------------------------------------------------------------------ input (from modal_main)

    def ch_handle_input(self):
        '''Curve handle input before the tool sees the event. Returns an FSM state, True (consumed)
        or None.'''
        if getattr(self, '_ch_eat', False):
            jp = self.actions.just_pressed or ''
            if '+CLICK' in jp or '+DOUBLE' in jp:               # the release of the drag's button
                self._ch_eat = False
                self.actions.unpress()
                return True
            if not self.actions.using('action', ignoredrag=True): self._ch_eat = False
        if self.actions.pressed('curve handles toggle'):
            self.ch_toggle()
            return True
        if not self.ch_visible(): return None
        hov = self.ch_hover()
        self._ch_hover = hov
        if hov is None: return None
        hs, kind, k, side = hov
        if kind in ('point', 'handle') and self.actions.pressed('action', unpress=False):
            self.actions.unpress()
            self._ch_drag = hov
            return 'curve handle'
        if kind == 'point' and self.actions.pressed('curve handle type'):
            end = not hs.path.closed and k in (0, len(hs.ctrl) - 1)
            if not end:
                order = ['AUTO', 'VECTOR', 'CORNER']
                self.ch_edit(lambda: hs.set_kind(k, order[(order.index(hs.ctrl[k].kind) + 1) % 3]), 'curve handle type', hs)
            return True
        if kind == 'point' and self.actions.pressed('curve handle remove'):
            self.ch_edit(lambda: hs.remove(k), 'remove curve point', hs)
            return True
        if kind == 'curve':
            inside = INSERT_EPS < side < 1.0 - INSERT_EPS
            press, click = self.ch_double_keys()
            # second press of a double-click on the curve: insert where it was clicked and drag it
            if self.actions.just_pressed in press and self.ch_second_press():
                self.actions.unpress()
                self._ch_click = None
                return self.ch_insert_drag(hs, k, side) if inside else True
            # the first click on the curve is the curve layer's (no selection change under it)
            if click and self.actions.pressed(click, unpress=False):
                self.actions.unpress()
                self._ch_click = (time.time(), Vector(self.actions.mouse))
                return True
            # I (or a double-click whose second press was not caught above): insert, no drag
            if self.actions.pressed('curve handle insert'):
                if inside: self.ch_edit(lambda: hs.insert(k, side), 'insert curve point', hs)
                return True
        return None

    def ch_double_keys(self):
        '''(second press, single click) actions of the double-click bindings of 'curve handle insert'
        (the keymap's LEFTMOUSE+DOUBLE gives LEFTMOUSE and LEFTMOUSE+CLICK).'''
        dbl = [a[:-len('+DOUBLE')] for a in self.actions.convert('curve handle insert') if a.endswith('+DOUBLE')]
        return set(dbl), {a + '+CLICK' for a in dbl}

    def ch_second_press(self):
        c = getattr(self, '_ch_click', None)
        m = self.actions.mouse
        if not c or m is None: return False
        return (time.time() - c[0] <= bprefs.mouse_doubleclick()
                and (Vector(m) - c[1]).length <= self.drawing.scale(DOUBLE_DIST))

    def ch_insert_drag(self, hs, s, t):
        '''Double-click on the curve: one undo step; a control point inserted at (s, t) (de Casteljau:
        the curve, so the mesh, is unchanged), made active and dragged while the button is held.
        Cancel restores the state before the insertion.'''
        self.undo_push('insert curve point')
        self.ch_prepare(hs)
        pre = hs.snapshot()
        try:
            k = hs.insert(s, t)
        except curve_handles.CurveError:
            hs.restore(pre)
            self.undo_cancel()
            return True
        self._ch_drag = self._ch_hover = (hs, 'point', k, None)
        self._ch_inserted = pre
        tag_redraw_all('curve point inserted')
        return 'curve handle'

    def ch_edit(self, fn, label, hs):
        '''A one-shot edit (type / insert / remove): one undo step; refused edits change nothing.'''
        self.undo_push(label)
        self.ch_prepare(hs)
        snap = hs.snapshot()
        try:
            fn()
        except curve_handles.CurveError as e:
            hs.restore(snap)
            self.undo_cancel()
            if hasattr(self, 'show_overlay'): self.show_overlay('error', f'Curve: {e}', self.ERROR_MESSAGE_DURATION)
            return
        self.ch_write(hs)
        tag_redraw_all('curve handle edit')

    def ch_write(self, hs):
        to_world, to_local = self.ch_space()
        def surface(p):
            r = self.nearest_sources_Point(Point(p))
            return (Vector(r[0]), Vector(r[1])) if r[0] is not None and r[1] is not None else None
        new = curve_handles.apply(hs, hs.start, surface=surface, offsets=hs.offsets)
        faces = set()
        for v, p in new.items():
            if not v.is_valid: continue
            v.co = to_local(p)
            faces.update(v.link_faces)
        for f in faces: f.normal_update()
        for v in new: v.normal_update() if v.is_valid else None
        self.dirty()
        self._ch_key = self.ch_key()            # our own edit: keep the set (types, inserted points)
        self._ch_geom = self.ch_geom_sig(getattr(self, '_ch_sets', None) or [hs])
        return faces

    # ------------------------------------------------------------------ drag state

    @FSM.on_state('curve handle', 'enter')
    def ch_drag_enter(self):
        hs, kind, k, side = self._ch_drag
        self.ch_prepare(hs)
        pre, self._ch_inserted = getattr(self, '_ch_inserted', None), None
        self._ch_snap = pre if pre is not None else hs.snapshot()     # (an insertion: before it)
        c = hs.ctrl[k]
        self._ch_origin = c.pos.copy() if kind == 'point' else (hs.handles(k)[0 if side == 'in' else 1]).copy()
        self._ch_origin2D = self.Point_to_Point2D(Point(self._ch_origin))
        m = self.actions.mouse
        self._ch_mousedown = Vector(m) if m is not None else Vector(self._ch_origin2D)
        self._ch_dragging = True
        if pre is None: self.undo_push('curve handle')          # (an insertion pushed its own step)
        self.update_statusbar()
        self.split_target_visualization(verts=[self.rftarget._wrap_bmvert(v) for v in hs.start if v.is_valid])
        self.set_accel_defer(True)

    def ch_drag_to(self, xy):
        '''Move the dragged point / handle so it sits under region point xy (also used by tests).'''
        hs, kind, k, side = self._ch_drag
        if kind == 'point':
            p = self.raycast_sources_Point2D(Point2D(xy))[0]
            if p is None:
                depth = self.Point_to_depth(Point(self._ch_origin))
                p = self.Point2D_to_Point(Point2D(xy), depth)
            if p is None: return
            hs.move_point(k, Vector(p))
        else:
            depth = self.Point_to_depth(Point(self._ch_origin))
            p = self.Point2D_to_Point(Point2D(xy), depth)
            if p is None: return
            hs.move_handle(k, side, Vector(p))
        self.ch_write(hs)
        tag_redraw_all('curve handle drag')

    @FSM.on_state('curve handle')
    def ch_drag_main(self):
        if self.actions.pressed('cancel'):
            self.ch_drag_cancel()
            self.ch_eat_release()
            return 'main'
        if self.actions.released('action', ignoredrag=True) or self.actions.pressed('confirm'):
            self.ch_drag_finish()
            self.ch_eat_release()
            return 'main'
        if not self.actions.mousemove: return
        delta = Vector(self.actions.mouse) - self._ch_mousedown
        self.ch_drag_to(Vector(self._ch_origin2D) + delta)

    def ch_eat_release(self):
        '''The drag ended (Esc / Enter) with the mouse button still held: its release belongs to the
        drag, not to the tool (a double-click's release would otherwise smart-select).'''
        self._ch_eat = self.actions.using('action', ignoredrag=True)

    def ch_drag_finish(self):
        '''Release: a drag that folded a face is reverted (its undo step is cancelled).'''
        from ...geometry import sculpt_brush as tweak_brush
        hs = self._ch_drag[0]
        to_world, _ = self.ch_space()
        faces = {f for v in hs.start if v.is_valid for f in v.link_faces}
        problems = tweak_brush.validate_region(faces, to_world)
        if problems:
            self.ch_drag_cancel()
            if hasattr(self, 'show_overlay'): self.show_overlay('error', f'Curve: reverted ({problems[0]})', self.ERROR_MESSAGE_DURATION)
        return problems

    def ch_drag_cancel(self):
        hs = self._ch_drag[0]
        self.undo_cancel()                      # the mesh exactly as before the drag
        hs.restore(self._ch_snap)
        self.ch_invalidate()                    # (the restored mesh has new elements: rebuild)

    @FSM.on_state('curve handle', 'exit')
    def ch_drag_exit(self):
        self._ch_dragging = False
        self.clear_split_target_visualization()
        self.set_accel_defer(False)
        tag_redraw_all('curve handle done')

    # ------------------------------------------------------------------ drawing

    @DrawCallbacks.on_draw('post2d')
    def ch_draw(self):
        if not getattr(self, 'loading_done', False) or not self.ch_visible(): return
        sets = self.ch_sets()
        if not sets: return
        P2 = self.Point_to_Point2D
        d = Globals.drawing
        hov = getattr(self, '_ch_hover', None)
        drag = self._ch_drag if getattr(self, '_ch_dragging', False) else None
        if hov is not None and hov[1] == 'curve' and drag is None:     # where a point would be inserted
            q = P2(Point(hov[0].eval_param(hov[2], hov[3])))
            if q is not None: d.draw2D_point(q, HOVER_COLOR, radius=TIP_SIZE, border=2, borderColor=(0, 0, 0, 0.9))
        for hs in sets:
            pts = [P2(Point(p)) for p in hs.sample(10)]
            pts = [p for p in pts if p is not None]
            if hs.path.closed and pts: pts.append(pts[0])
            if len(pts) > 1: d.draw2D_linestrip(pts, CURVE_COLOR, width=2, stipple=[6, 3])
            for k, c in enumerate(hs.ctrl):
                p = P2(Point(c.pos))
                if p is None: continue
                if self.ch_shows_handles(hs, k):
                    for tip in hs.handles(k):
                        q = P2(Point(tip))
                        if q is not None and (Vector(q) - Vector(p)).length > 1:
                            tip_hot = hov is not None and hov[0] is hs and hov[2] == k and hov[1] == 'handle'
                            d.draw2D_line(p, q, COLORS[c.kind], width=2)
                            d.draw2D_point(q, HOVER_COLOR if tip_hot else COLORS[c.kind], radius=TIP_SIZE, border=2, borderColor=(0, 0, 0, 0.9))
                hot = hov is not None and hov[0] is hs and hov[2] == k and hov[1] == 'point'
                active = drag is not None and drag[0] is hs and drag[2] == k
                # bordered dots, bigger than mesh vertices; hover = yellow, being dragged = green
                color = ACTIVE_COLOR if active else (HOVER_COLOR if hot else COLORS[c.kind])
                d.draw2D_point(p, color, radius=POINT_HOT if (hot or active) else POINT_SIZE, border=2.5, borderColor=(0, 0, 0, 0.9))
