'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore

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
Curve handles inside RetopoFlow (M19): ONE layer for every non-brush tool, driven by the selection
(rfmesh/curve_handles.py builds the paths: edge paths from PolyPen / Strokes / any edge selection,
face strips from PolyStrips, face patches). Visibility per tool (on by default in PolyStrips and
Strokes, RF4), Alt C toggles it.

    hover (screen space, UI-scaled radius) -> LMB drag a control point (on the surface) or a handle
    tip (view plane at its depth) -> the selection's vertices follow (curve_handles.apply: positions
    only, offset to the source kept, mirror-clamped through to_local) -> release validates (a fold
    reverts the drag) / Esc restores exactly
    V on a point: handle type AUTO -> VECTOR -> CORNER; I on the curve: insert a point;
    X / Del on a point: remove it. Every edit is one RF undo step.

Handle sets are rebuilt only when the target version (topology / selection), the tool or the
visibility changes, or when a set's elements went stale (undo, another tool's edit). Drawing uses
the cached sets; nothing scans the mesh per frame.
'''

from mathutils import Vector, Matrix

from ...addon_common.common.drawing import DrawCallbacks
from ...addon_common.common.fsm import FSM
from ...addon_common.common.globals import Globals
from ...addon_common.common.maths import Point, Point2D
from ...addon_common.common.blender import tag_redraw_all
from ...config.options import options
from ..rfmesh import curve_handles

BRUSH_TOOLS = {'Tweak', 'Relax'}
COLORS = {'AUTO': (0.95, 0.95, 0.95, 1.0), 'VECTOR': (1.0, 0.75, 0.2, 1.0), 'CORNER': (1.0, 0.35, 0.35, 1.0)}
CURVE_COLOR = (0.35, 0.8, 1.0, 0.8)
HOVER_COLOR = (1.0, 1.0, 0.3, 1.0)
ACTIVE_COLOR = (0.3, 1.0, 0.45, 1.0)
# screen-space sizes (px before UI scale; the point shader's `radius` is the dot's diameter)
POINT_SIZE, POINT_HOT, TIP_SIZE, HIT_MIN = 16, 20, 11, 16


class RetopoFlow_CurveHandles:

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

    def ch_sets(self):
        '''The handle sets of the current selection (cached; rebuilt when it changed or went stale).'''
        if not self.ch_visible(): return []
        if getattr(self, '_ch_dragging', False): return self._ch_sets
        key = self.ch_key()
        sets = getattr(self, '_ch_sets', None)
        if getattr(self, '_ch_key', None) == key and sets is not None and not any(hs.path.stale() for hs in sets):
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
            print(f'RetopoFlow curve handles: {e}')
            self._ch_sets = []
        # faces selected but no ordered strip among them: say why there are no handles (status bar)
        self._ch_note = None
        if not self._ch_sets and any(f.select for f in self.rftarget.bme.faces):
            self._ch_note = 'Curve handles need 3+ quads in a row'
        self._ch_key = key
        return self._ch_sets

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
        for hs in self.ch_sets():                               # the curve itself (insertion)
            for s in range(hs.segments()):
                for j in range(13):
                    t = j / 12
                    q = P2(Point(hs.eval_param(s, t)))
                    if q is not None: consider((Vector(q) - xy).length, (hs, 'curve', s, t))
        return best[1] if best else None

    def ch_shows_handles(self, hs, k):
        c = hs.ctrl[k]
        end = not hs.path.closed and k in (0, len(hs.ctrl) - 1)
        return c.kind != 'AUTO' or end

    # ------------------------------------------------------------------ input (from modal_main)

    def ch_handle_input(self):
        '''Curve handle input before the tool sees the event. Returns an FSM state, True (consumed)
        or None.'''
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
        if kind == 'curve' and self.actions.pressed('curve handle insert'):
            if 0.0 < side < 1.0:
                self.ch_edit(lambda: hs.insert(k, side), 'insert curve point', hs)
            return True
        return None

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
            if hasattr(self, 'show_overlay'): self.show_overlay('error', f'Curve handles: {e}', self.ERROR_MESSAGE_DURATION)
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
        return faces

    # ------------------------------------------------------------------ drag state

    @FSM.on_state('curve handle', 'enter')
    def ch_drag_enter(self):
        hs, kind, k, side = self._ch_drag
        self.ch_prepare(hs)
        self._ch_snap = hs.snapshot()
        c = hs.ctrl[k]
        self._ch_origin = c.pos.copy() if kind == 'point' else (hs.handles(k)[0 if side == 'in' else 1]).copy()
        self._ch_origin2D = self.Point_to_Point2D(Point(self._ch_origin))
        m = self.actions.mouse
        self._ch_mousedown = Vector(m) if m is not None else Vector(self._ch_origin2D)
        self._ch_dragging = True
        self.undo_push('curve handle')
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
            return 'main'
        if self.actions.released('action', ignoredrag=True) or self.actions.pressed('confirm'):
            self.ch_drag_finish()
            return 'main'
        if not self.actions.mousemove: return
        delta = Vector(self.actions.mouse) - self._ch_mousedown
        self.ch_drag_to(Vector(self._ch_origin2D) + delta)

    def ch_drag_finish(self):
        '''Release: a drag that folded a face is reverted (its undo step is cancelled).'''
        from ..rfmesh import tweak_brush
        hs = self._ch_drag[0]
        to_world, _ = self.ch_space()
        faces = {f for v in hs.start if v.is_valid for f in v.link_faces}
        problems = tweak_brush.validate_region(faces, to_world)
        if problems:
            self.ch_drag_cancel()
            if hasattr(self, 'show_overlay'): self.show_overlay('error', f'Curve handles: reverted ({problems[0]})', self.ERROR_MESSAGE_DURATION)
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
