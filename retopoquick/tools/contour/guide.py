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
Guide Curve mode of the Contour tool: a curve through the inside of the source makes the rings.

    edit     Ctrl click adds a point half way through the source, drag moves it, I / double click
             inserts, X removes; every edit is stored on the object (core/guide_store.py)
    preview  geometry/guide_curve.py stations -> sections -> geometry/guide_strip.py, never in the mesh
    apply    the preview with exact sections becomes quads, the curve stays on the object, inactive

The preview is built when it is drawn and its key changed. Sections missing from the cache are cut
with fast rays first, then a timer replaces them by exact ones, one per step.
'''

import math
import statistics
import time

import bmesh
import bpy
from mathutils import Vector

from ...config.options import options
from ...core import guide_store
from ...core.parts.curve_handles import (
    ACTIVE_COLOR, CURVE_COLOR, HIT_MIN, HOVER_COLOR, POINT_HOT, POINT_SIZE,
)
from ...core.tool import RQTool
from ...geometry import contour_ops, guide_curve, guide_strip, mesh_ops, topology_check
from ...geometry.guide_curve import Guide
from ...lib import gpustate
from ...lib.blender import tag_redraw_all
from ...lib.drawing import DrawCallbacks
from ...lib.fsm import FSM
from ...lib.globals import Globals
from ...lib.maths import Point, Point2D

POINT_COLOR = (0.35, 0.8, 1.0, 1.0)
FAINT_COLOR = (0.35, 0.8, 1.0, 0.35)
STATUS_COLORS = {guide_strip.WARNING: (1.0, 0.55, 0.1, 1.0), guide_strip.ERROR: (1.0, 0.2, 0.2, 1.0)}
CACHE_SIZE = 4000
AXES = {'X': 0, 'Y': 1, 'Z': 2}


def _section_enclosing(loops, station):
    '''Whether one of the closed sections goes around the station.'''
    loop, status = guide_strip.pick_loop(loops, station)
    return loop is not None and loop[1] and status.level == guide_strip.OK


def _setting(name):
    '''Tool property for a setting of the active guide; setting it is one stored edit.'''
    def get(self):
        guide = self.guide
        return getattr(guide or Guide(), name)

    def set(self, value):
        self.guide_change(**{name: value})

    return property(get, set)


def _settle():
    '''Timer: cuts one missing exact section of the shown preview, until none is missing.'''
    from ...core.context import RQToolContext
    rq = RQToolContext.instance
    tool = getattr(rq, 'rftool', None)
    if not isinstance(tool, Contour_Guide) or not tool.guide_mode or tool.guide_dragging: return None
    try:
        more = tool.guide_settle_step()
    except ReferenceError:
        return None
    if more: return 0.0
    rq.redraw_view()
    return None


class Contour_Guide:
    guide_count = _setting('count')
    guide_twist = _setting('twist')
    guide_closed = _setting('closed')
    guide_interpolation = _setting('interpolation')
    guide_adaptive = _setting('adaptive')
    guide_smoothing = _setting('smoothing')
    guide_orientation = _setting('orientation')

    # exact sections by plane, shared because the tool is built again after every Blender undo
    _guide_sections = {}

    @RQTool.on_init
    def init_guide(self):
        self.guide_revision = 0
        self.guide_hover = None
        self.guide_dragging = None
        self._guide_read = None
        self._guide_curves = {}
        self._guide_strip = None
        self._guide_missing = []

    # ------------------------------------------------------------------ stored curves

    @property
    def guide_mode(self):
        '''Whether the tool works with the guide curve (else with line cuts).'''
        return options['contours mode'] == 'GUIDE'

    @property
    def guides(self):
        '''The object's GuideSet, read again when its stored text changed.'''
        ob = self.rfcontext.rftarget.obj
        text = guide_store.text(ob)
        if self._guide_read is None or text != self._guide_read[0]:
            guides, error = guide_store.read(ob)
            self._guide_read = (text, guides)
            self.guide_hover = None
            if error: self._guide_say(f'the stored curves cannot be read ({error})')
        return self._guide_read[1]

    @property
    def guide(self):
        '''The curve being edited, or None.'''
        gs = self.guides
        return gs.guides[gs.active] if gs.active >= 0 else None

    def _guide_say(self, text):
        '''Message to the user.'''
        rf = self.rfcontext
        rf.show_overlay('error', f'Guide curve: {text}', rf.ERROR_MESSAGE_DURATION)

    def _guide_store(self):
        '''Stores the curves as they are now: one revision, one Blender undo step.'''
        rf = self.rfcontext
        gs = self.guides
        guide = self.guide
        if guide is not None and guide.spacing <= 0 and len(guide.points) > 1:
            guide.spacing = self._guide_first_spacing(guide)
        guide_store.write(rf.rftarget.obj, rf.rftarget.bme, gs)
        self._guide_read = (guide_store.text(rf.rftarget.obj), gs)
        self.guide_revision = gs.revision
        tag_redraw_all('guide curve')

    def guide_change(self, **changes):
        '''Changes settings of the active curve.'''
        guide = self.guide
        if guide is None: return
        for name, value in changes.items():
            if name in guide_curve.LIMITS:
                lo, hi = guide_curve.LIMITS[name]
                value = min(max(value, lo), hi)
            changes[name] = value
        if all(getattr(guide, k) == v for k, v in changes.items()): return
        for name, value in changes.items(): setattr(guide, name, value)
        self._guide_store()

    @property
    def guide_rings(self):
        '''Rings along the active curve.'''
        guide = self.guide
        if guide is None or len(guide.points) < 2: return 0
        return len(self._guide_stations(guide))

    @guide_rings.setter
    def guide_rings(self, rings):
        guide = self.guide
        if guide is None or len(guide.points) < 2: return
        world = guide_curve.spacing_for(self._guide_curve(guide), rings, guide.adaptive, self.guide_rings)
        self.guide_change(spacing=world / self._guide_scale())

    @property
    def guide_offset(self):
        '''Distance of the vertices from the source, in world units.'''
        guide = self.guide
        return guide.offset * self._guide_scale() if guide else 0.0

    @guide_offset.setter
    def guide_offset(self, value):
        self.guide_change(offset=value / self._guide_scale())

    # ------------------------------------------------------------------ actions

    def guide_new(self):
        '''Puts the active curve aside; it stays on the object.'''
        gs = self.guides
        if gs.active < 0: return
        if len(self.guide.points) < 2: del gs.guides[gs.active]
        gs.active = -1
        self._guide_store()

    def guide_next(self):
        '''Edits the next stored curve.'''
        gs = self.guides
        if not gs.guides: return
        self._guide_activate((gs.active if gs.active >= 0 else len(gs.guides)) - 1)

    def _guide_activate(self, index):
        gs = self.guides
        gs.active = index % len(gs.guides)
        self._guide_store()

    def guide_delete(self):
        '''Deletes the active curve from the object.'''
        gs = self.guides
        if gs.active < 0: return
        del gs.guides[gs.active]
        gs.active = -1
        self._guide_store()

    def _guide_remove_point(self, k):
        '''Deletes a control point; the curve goes with its last one.'''
        guide = self.guide
        del guide.points[k]
        self.guide_hover = None
        if not guide.points: return self.guide_delete()
        if len(guide.points) < 3: guide.closed = False
        self._guide_store()

    def guide_apply(self):
        '''Makes the previewed strip into mesh and puts the curve aside.'''
        rf = self.rfcontext
        guide = self.guide
        if guide is None: return
        strip = self._guide_build(guide, exact=True)
        if strip is None: return self._guide_say('needs a source and at least two points')
        if not strip.valid:
            return self._guide_say(strip.problems[0].text if strip.problems else 'there is nothing to create')
        bme = rf.rftarget.bme
        to_world, to_local, _, _ = rf.target_space()
        axes, threshold = topology_check.mirror_spec(rf.rftarget)
        flip = -1 if rf.rftarget.obj.matrix_world.determinant() < 0 else 1
        def build(bm):
            verts = [mesh_ops.create_vert(bm, to_local(p)) for p in strip.points]
            faces = [mesh_ops.create_face(bm, [verts[i] for i in f[::flip]], covering_face='error') for f in strip.faces]
            return verts, faces, topology_check.check(bm, faces, to_world=to_world, mirror_axes=axes, mirror_threshold=threshold)
        alone = bmesh.new()
        try:
            problems = build(alone)[2]
            if problems: raise mesh_ops.MeshOpError(problems[0])
            with mesh_ops.transaction(bme, 'Guide curve'):
                verts, faces, over = build(bme)
        except mesh_ops.MeshOpError as e:
            rf.dirty()
            return self._guide_say(f'not created: {e}')
        finally:
            alone.free()
        if over: self._guide_say(f'created over geometry that was already there: {over[0]}')
        for v in verts: v.normal_update()
        rf.deselect_all()
        rf.select([rf.rftarget._wrap_bmface(f) for f in faces], supparts=False, only=False)
        self.guides.active = -1
        self._guide_store()
        rf.dirty()

    def guide_status(self):
        '''Status bar text of the Guide Curve mode, None in the other one.'''
        if not self.guide_mode: return None
        if self.guide is None: return '{{insert}} Start a guide curve inside the source, or edit the curve under the mouse'
        if self.guide_hover and self.guide_hover[0] == 'point': return '{{action}} Move point\t{{curve handle remove}} Remove point'
        return ('{{insert}} Add point\t{{curve handle insert}} Insert on the curve\t{{increase count}} More segments\t'
                '{{decrease count}} Fewer segments\t{{increase width}} More rings\t{{decrease width}} Fewer rings\t{{confirm}} Apply\t{{cancel}} Put aside')

    def panel_state(self, name):
        '''(shown, enabled) of a value or an action in the sidebar.'''
        if not name.startswith('guide_'): return True, True
        if not self.guide_mode: return False, False
        if name == 'guide_next': return True, bool(self.guides.guides)
        if name in ('guide_rings', 'guide_apply'): return True, self.guide is not None and len(self.guide.points) > 1
        return True, self.guide is not None

    # ------------------------------------------------------------------ input

    def _guide_find(self, xy):
        '''('point', k), ('curve', k, world point) or ('other', guide index) under the mouse, or None;
        k of a curve hit is the control point before it.'''
        if xy is None: return None
        rf = self.rfcontext
        xy, P2 = Vector(xy), rf.Point_to_Point2D
        reach = rf.drawing.scale(max(options['action dist'], HIT_MIN))
        gs, best = self.guides, (reach, None)
        if gs.active >= 0:
            for k, p in enumerate(self._guide_world(self.guide)):
                q = P2(Point(p))
                if q is not None and (Vector(q) - xy).length < best[0]: best = ((Vector(q) - xy).length, ('point', k))
            if best[1]: return best[1]
        for i, guide in enumerate(gs.guides):
            line = self._guide_curve(guide).polyline()
            flat = [P2(Point(p)) for _, p in line]
            for (k, a), (_, b), qa, qb in zip(line, line[1:], flat, flat[1:]):
                if qa is None or qb is None: continue
                qa, ab = Vector(qa), Vector(qb) - Vector(qa)
                f = min(max((xy - qa).dot(ab) / max(ab.length_squared, 1e-12), 0.0), 1.0)
                d = (qa + ab * f - xy).length
                if d < best[0]: best = (d, ('curve', k, a.lerp(b, f)) if i == gs.active else ('other', i))
        return best[1]

    def guide_input(self):
        '''Input of the Guide Curve mode; a state to go to, True when used up, None for the tool.'''
        rf, actions = self.rfcontext, self.actions
        dragged = actions.just_pressed and actions.mousedown_drag and actions.mousedown
        found = self._guide_find(actions.mousedown if dragged else actions.mouse)
        if found != self.guide_hover:
            self.guide_hover = found
            rf.redraw_view()
        kind = found[0] if found else None
        if actions.pressed('insert'): return self._guide_click(found)
        if kind == 'point':
            if actions.pressed('action'): return self._guide_grab(found[1], grabbed=True)
            if actions.pressed('curve handle remove'):
                self._guide_remove_point(found[1])
                return True
            if actions.pressed('select single'): return True
        if kind == 'curve':
            press, click = rf.ch_double_keys()
            if actions.just_pressed in press and rf.ch_second_press() or actions.pressed('curve handle insert', unpress=False):
                actions.unpress()
                rf._ch_click = None
                return self._guide_insert(found)
            if click and actions.pressed(click):
                rf._ch_click = (time.time(), Vector(actions.mouse))
                return True
        if self.guide is None or not actions.just_pressed: return None
        if 'MOUSE' not in actions.just_pressed:
            if actions.pressed('confirm'):
                self.guide_apply()
                return True
            if actions.pressed('cancel'):
                self.guide_new()
                return True
        for action, step in (('increase width', 1), ('decrease width', -1)):
            if actions.pressed(action):
                self.guide_rings += step
                return True
        if not self.loops_data and not self.strings_data:
            for action, step in (('increase count', 1), ('decrease count', -1)):
                if actions.pressed(action):
                    self.guide_count += step
                    return True
        return None

    def _guide_click(self, found):
        '''Ctrl click: reopen a curve, close, insert, or add a point; the point follows the mouse.'''
        kind = found[0] if found else None
        if kind == 'other':
            self._guide_activate(found[1])
            return True
        guide = self.guide
        if kind == 'point':
            if found[1] == 0 and len(guide.points) > 2 and not guide.closed:
                self.guide_change(closed=True)
                return True
            return self._guide_grab(found[1])
        if kind == 'curve': return self._guide_insert(found)
        at = self._guide_place(self.actions.mouse, guide)
        if at is None:
            self._guide_say('start over the source')
            return True
        gs = self.guides
        before = gs.copy()
        if guide is None:
            gs.active = len(gs.guides)
            guide = Guide(count=options['contours count'])
            gs.guides.append(guide)
        k = len(guide.points)
        guide.points.append(self._guide_local(at))
        return self._guide_grab(k, before=before)

    def _guide_insert(self, found):
        '''A new control point where the curve was hit.'''
        before = self.guides.copy()
        self.guide.points.insert(found[1] + 1, self._guide_local(found[2]))
        return self._guide_grab(found[1] + 1, before=before)

    def _guide_place(self, xy, guide):
        '''World point under the mouse: half way through the source, else as deep as the last point.'''
        rf = self.rfcontext
        hits = [Vector(h[0]) for h in rf.raycast_sources_Point2D_all(xy) if h[0] is not None]
        if len(hits) > 1: return (hits[0] + hits[1]) / 2
        if guide is not None and guide.points:
            last = self._guide_world(guide)[-1]
            return Vector(rf.Point2D_to_Point(Point2D(xy), rf.Point_to_depth(Point(last))))
        return hits[0] if hits else None

    def _guide_grab(self, k, *, before=None, grabbed=False):
        '''Starts moving control point k. `before`: the curves without the point just added.'''
        rf, actions = self.rfcontext, self.actions
        origin = Point(self._guide_world(self.guide)[k])
        start = actions.mousedown if grabbed and actions.mousedown else actions.mouse
        self.guide_dragging = {
            'k': k, 'before': before or self.guides.copy(), 'changed': before is not None, 'mouse': Vector(start),
            'depth': rf.Point_to_depth(origin), 'offset': Vector(rf.Point_to_Point2D(origin)) - Vector(start),
        }
        self.guide_hover = ('point', k)
        return 'guide drag'

    @FSM.on_state('guide drag')
    def guide_drag_main(self):
        rf, actions, drag = self.rfcontext, self.actions, self.guide_dragging
        if actions.pressed('cancel', ignoremods=True):
            self._guide_read = (self._guide_read[0], drag['before'])
            return 'main'
        mouse = Vector(actions.mouse) if actions.mouse else drag['mouse']
        if mouse != drag['mouse']:
            drag['mouse'], drag['changed'] = mouse, True
            at = rf.Point2D_to_Point(Point2D(mouse + drag['offset']), drag['depth'])
            self.guide.points[drag['k']] = self._guide_local(Vector(at))
            rf.redraw_view()
        if actions.released('action', ignoremods=True):
            actions.unpress()
            if drag['changed']: self._guide_store()
            return 'main'

    @FSM.on_state('guide drag', 'exit')
    def guide_drag_exit(self):
        self.guide_dragging = None
        self.guide_hover = None
        tag_redraw_all('guide curve')

    # ------------------------------------------------------------------ preview

    def _guide_scale(self):
        '''World length of one object unit.'''
        return self.rfcontext.rftarget.obj.matrix_world.median_scale or 1.0

    def _guide_world(self, guide):
        '''The control points in world space.'''
        M = self.rfcontext.rftarget.obj.matrix_world
        return [M @ Vector(p) for p in guide.points]

    def _guide_local(self, p):
        '''A world point as a control point.'''
        return tuple(self.rfcontext.rftarget.obj.matrix_world.inverted_safe() @ Vector(p))

    def _guide_curve(self, guide):
        '''The evaluated curve in world space.'''
        pts = tuple(tuple(p) for p in self._guide_world(guide))
        key = (pts, guide.closed, guide.interpolation, options['contours curve resolution'])
        curve = self._guide_curves.get(key)
        if curve is None:
            if len(self._guide_curves) > 32: self._guide_curves.clear()
            curve = self._guide_curves[key] = guide_curve.evaluate(
                pts, closed=guide.closed, interpolation=guide.interpolation, resolution=options['contours curve resolution'])
        return curve

    def _guide_axis(self, guide):
        '''World direction of a fixed cut orientation, or None.'''
        if guide.orientation not in AXES: return None
        return self.rfcontext.rftarget.obj.matrix_world.to_3x3().col[AXES[guide.orientation]].normalized()

    def _guide_stations(self, guide):
        '''Where the rings of the curve are cut.'''
        curve = self._guide_curve(guide)
        spacing = guide.spacing * self._guide_scale() or curve.length / 8
        return guide_curve.stations(curve, spacing, adaptive=guide.adaptive, axis=self._guide_axis(guide))

    def _guide_first_spacing(self, guide):
        '''Object space ring spacing which makes the quads about square.'''
        curve = self._guide_curve(guide)
        surface = self._ct_surface()
        sizes = []
        for st in guide_curve.stations(curve, curve.length / 4) if surface else ():
            loop, status = guide_strip.pick_loop(self._guide_fast(surface, st), st)
            if loop is not None and status.level == guide_strip.OK:
                sizes.append(guide_strip.loop_length(loop[0], loop[1]) / guide.count)
        return (statistics.median(sizes) if sizes else curve.length / 8) / self._guide_scale()

    def _guide_fast(self, surface, st, rays=None):
        '''Approximate section around a station. `rays`: at most so many, for the preview.'''
        most = options['contours fast rays']
        try:
            return guide_strip.as_arrays([contour_ops.slice_fast(
                surface, st.origin, st.tangent, st.origin, rays=min(most, rays or most), ray_depth=options['contours fast ray depth'])])
        except contour_ops.ContourError:
            return []

    def _guide_exact(self, surface, st):
        '''The sections at a station with the chosen method; Walk goes on with SDF where it met a hole.'''
        method = options['contours method']
        if method == 'FAST': return self._guide_fast(surface, st)
        loops = guide_strip.as_arrays(contour_ops.slice_loops(surface, st.origin, st.tangent))
        loop, _ = guide_strip.pick_loop(loops, st)
        if loop is None or method == 'WALK' and not loop[2]['stop']: return loops
        try:
            sdf = guide_strip.as_arrays([contour_ops.slice_sdf(
                surface, st.origin, st.tangent, Vector(loop[0][0]),
                grid_size=options['contours sdf grid size'] * self.rfcontext.unit_scaling_factor,
                subdivisions=options['contours sdf subdivisions'])])
        except contour_ops.ContourError:
            return loops
        return sdf if _section_enclosing(sdf, st) else loops

    def _guide_method_key(self):
        '''What the exact sections depend on besides their plane.'''
        cached = type(self)._ct_surface_shared
        return (cached and cached[0], options['contours method'], options['contours sdf grid size'],
                options['contours sdf subdivisions'], options['contours fast rays'], options['contours fast ray depth'])

    def _guide_build(self, guide, *, exact=False):
        '''The Strip of the curve, None without a source or a curve. Stations cut with fast rays because
        their exact section is not known yet are left in _guide_missing.'''
        surface = self._ct_surface()
        curve = self._guide_curve(guide)
        if surface is None or not curve.spans: return None
        rf = self.rfcontext
        cache, method = Contour_Guide._guide_sections, self._guide_method_key()
        missing, quick, digits = [], {}, 6 - math.floor(math.log10(max(surface.size, 1e-9)))

        def section(st):
            key = (method, tuple(round(x, digits) for x in st.origin), tuple(round(x, 7) for x in st.tangent))
            loops = cache.get(key, quick.get(key))
            if loops is None:
                if not exact:
                    missing.append((key, st))
                    quick[key] = self._guide_fast(surface, st, max(48, 3 * guide.count))
                    return quick[key]
                loops = self._guide_remember(key, surface, st)
            return loops

        mirror = rf.rftarget.mirror_mod
        clip = ends = None
        if mirror.x or mirror.y or mirror.z:
            symmetry = {a for a in 'xyz' if getattr(mirror, a)}

            def clip(points, closed):
                points, closed = rf.clip_pointloop([Point(p) for p in points], closed)
                return [Vector(p) for p in points], closed

            def ends(p):
                on = rf.symmetry_planes_for_point(Point(p)) or min(
                    ({a} for a in symmetry), key=lambda s: (Vector(rf.snap_to_symmetry(Point(p), s)) - p).length)
                return Vector(rf.snap_to_symmetry(Point(p), on))

        strip = guide_strip.build(
            self._guide_stations(guide), section, count=guide.count, closed=curve.closed, twist=math.radians(guide.twist),
            fixed_axis=guide.orientation in AXES, clip=clip, ends=ends, project=surface.nearest, smoothing=guide.smoothing,
            offset=guide.offset * self._guide_scale(), tolerance=surface.size * 1e-5)
        self._guide_missing = missing
        lengths = [r.length for r in strip.rings if r.points is not None]
        if lengths and not missing and guide_curve.crosses_itself(curve, statistics.median(lengths) / math.tau):
            strip.notes.append(guide_strip.Status(guide_strip.WARNING, 'The curve comes too close to itself'))
        return strip

    def _guide_remember(self, key, surface, st):
        '''Cuts and caches the exact sections of a station.'''
        cache = Contour_Guide._guide_sections
        if len(cache) >= CACHE_SIZE:
            for old in list(cache)[:CACHE_SIZE // 4]: del cache[old]
        loops = cache[key] = self._guide_exact(surface, st)
        return loops

    def guide_preview(self):
        '''(strip, preview data to draw) of the active curve, built again only when something changed.'''
        guide = self.guide
        if guide is None: return None, None
        self._ct_surface()
        mirror = self.rfcontext.rftarget.mirror_mod
        key = (repr(guide), tuple(map(tuple, self.rfcontext.rftarget.obj.matrix_world)), self._guide_method_key(),
               options['contours curve resolution'], options['contours fast preview'], mirror.x, mirror.y, mirror.z)
        if self._guide_strip is None or self._guide_strip[0] != key:
            strip = self._guide_build(guide, exact=not options['contours fast preview'])
            data = strip and {'points': strip.points, 'faces': strip.faces, 'new': [True] * len(strip.points), 'poles': [], 'valid': True}
            self._guide_strip = (key, strip, data)
        if self._guide_missing and not self.guide_dragging and not bpy.app.background and not bpy.app.timers.is_registered(_settle):
            bpy.app.timers.register(_settle, first_interval=0.0)
        return self._guide_strip[1:]

    def guide_settle_step(self):
        '''Cuts one missing exact section; whether more are missing.'''
        if not self._guide_missing: return False
        surface = self._ct_surface()
        key, st = self._guide_missing.pop(0)
        if surface is not None and key[0] == self._guide_method_key(): self._guide_remember(key, surface, st)
        if self._guide_missing: return True
        self._guide_strip = None
        return False

    # ------------------------------------------------------------------ drawing

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate({'main', 'guide drag'})
    def draw_guides(self):
        if not self.guide_mode or not getattr(self.rfcontext, 'loading_done', False): return
        rf, draw = self.rfcontext, Globals.drawing
        P2, gs, found = rf.Point_to_Point2D, self.guides, self.guide_hover
        if not gs.guides: return
        gpustate.blend('ALPHA')
        strip, data = self.guide_preview()
        if strip:
            rf.draw_patch_preview(data, fill_alpha=0.15, point_size=3)
            for ring in strip.rings:
                if ring.status.level and ring.points is not None:
                    line = [q for q in (P2(Point(p)) for p in ring.points) if q is not None]
                    if ring.closed and line: line.append(line[0])
                    if len(line) > 1: draw.draw2D_linestrip(line, STATUS_COLORS[ring.status.level], width=3)
        for i, guide in enumerate(gs.guides):
            line = [q for q in (P2(Point(p)) for _, p in self._guide_curve(guide).polyline()) if q is not None]
            color = CURVE_COLOR if i == gs.active else HOVER_COLOR if found == ('other', i) else FAINT_COLOR
            if len(line) > 1: draw.draw2D_linestrip(line, color, width=2, stipple=None if i == gs.active else [6, 3])
        if gs.active < 0: return
        if found and found[0] == 'curve':
            q = P2(Point(found[2]))
            if q is not None: draw.draw2D_point(q, HOVER_COLOR, radius=POINT_SIZE * 0.6, border=2, borderColor=(0, 0, 0, 0.9))
        for k, p in enumerate(self._guide_world(self.guide)):
            q = P2(Point(p))
            if q is None: continue
            hot = found == ('point', k)
            color = ACTIVE_COLOR if hot and self.guide_dragging else HOVER_COLOR if hot else POINT_COLOR
            draw.draw2D_point(q, color, radius=POINT_HOT if hot else POINT_SIZE, border=2.5, borderColor=(0, 0, 0, 0.9))
        mouse = self.actions.mouse
        if strip is None or mouse is None: return
        lines = [f'Rings {len(strip.rings)} \u00b7 {self.guide.count}'] + [s.text for s in strip.problems[:1]]
        rf.drawing.set_font_size(12)
        for n, line in enumerate(lines):
            color = (1, 1, 1, 0.9) if n == 0 else STATUS_COLORS[strip.problems[0].level]
            rf.drawing.text_draw2D(line, Point2D((mouse[0] + rf.drawing.scale(20), mouse[1] - rf.drawing.scale(16 * n))),
                                   color=color, dropshadow=(0, 0, 0, 0.8))
