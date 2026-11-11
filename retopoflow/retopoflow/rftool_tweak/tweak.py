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

from ..rftool import RFTool
from ..rfwidgets.rfwidget_default import RFWidget_Default_Factory
from ..rfwidgets.rfwidget_brushfalloff import RFWidget_BrushFalloff_Factory

from ...addon_common.common.drawing import (
    CC_DRAW,
    CC_2D_POINTS,
    CC_2D_LINES, CC_2D_LINE_LOOP,
    CC_2D_TRIANGLES, CC_2D_TRIANGLE_FAN,
)

from ...addon_common.common.boundvar import BoundBool, BoundInt, BoundFloat, BoundString
from ...addon_common.common.profiler import profiler
from ...addon_common.common.maths import Point, Point2D, Vec2D, Color, closest_point_segment
from ...addon_common.common.fsm import FSM
from ...addon_common.common.globals import Globals
from ...addon_common.common.utils import iter_pairs, delay_exec
from ...addon_common.common.blender import tag_redraw_all
from ...addon_common.common.drawing import DrawCallbacks

from ...config.options import options, themes
from ...config import identity
from ...addon_common.common.debug import dprint
from ..rfmesh import tweak_brush, mesh_ops
from mathutils import Vector, Matrix
from mathutils.kdtree import KDTree
import time


class Tweak(RFTool):
    name        = 'Tweak'
    label       = identity.tool_label(name)          # display name (the internal `name` is kept)
    description = identity.tool_description(name)
    icon        = 'tweak-icon.png'
    help        = 'tweak.md'
    shortcut    = 'tweak tool'
    quick_shortcut = 'tweak quick'
    statusbar_states = {'move': 'Tweaking: release to finish\t{{cancel}} Cancel the stroke'}
    statusbar   = '{{brush}} Sculpt (panel mode, Grab by default)\t{{brush pinch}} Pinch\t{{brush magnify}} Magnify\t{{brush radius}} Brush size\t{{brush strength}} Brush strength\t{{brush falloff}} Brush falloff'
    ui_config   = 'tweak_options.html'

    RFWidget_Default      = RFWidget_Default_Factory.create()
    RFWidget_BrushFalloff = RFWidget_BrushFalloff_Factory.create(
        'Tweak brush',
        BoundInt('''options['tweak radius']''', min_value=1),
        BoundFloat('''options['tweak falloff']''', min_value=0.00, max_value=100.0),
        BoundFloat('''options['tweak strength']''', min_value=0.01, max_value=1.0),
        fill_color=themes['tweak'],
    )

    @RFTool.on_init
    def init(self):
        self.rfwidgets = {
            'default':     self.RFWidget_Default(self),
            'brushstroke': self.RFWidget_BrushFalloff(self),
        }
        self.rfwidget = None

    def reset_current_brush(self):
        options.reset(keys={'tweak radius', 'tweak falloff', 'tweak strength'})
        self.document.body.getElementById(f'tweak-current-radius').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'tweak-current-strength').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'tweak-current-falloff').dirty(cause='copied preset to current brush')

    def update_preset_name(self, n):
        name = options[f'tweak preset {n} name']
        self.document.body.getElementById(f'tweak-preset-{n}-summary').innerText = f'Preset: {name}'

    def copy_current_to_preset(self, n):
        options[f'tweak preset {n} radius']   = options['tweak radius']
        options[f'tweak preset {n} strength'] = options['tweak strength']
        options[f'tweak preset {n} falloff']  = options['tweak falloff']
        self.document.body.getElementById(f'tweak-preset-{n}-radius').dirty(cause='copied current brush to preset')
        self.document.body.getElementById(f'tweak-preset-{n}-strength').dirty(cause='copied current brush to preset')
        self.document.body.getElementById(f'tweak-preset-{n}-falloff').dirty(cause='copied current brush to preset')

    def copy_preset_to_current(self, n):
        options['tweak radius']   = options[f'tweak preset {n} radius']
        options['tweak strength'] = options[f'tweak preset {n} strength']
        options['tweak falloff']  = options[f'tweak preset {n} falloff']
        self.document.body.getElementById(f'tweak-current-radius').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'tweak-current-strength').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'tweak-current-falloff').dirty(cause='copied preset to current brush')

    @RFTool.on_ui_setup
    def ui(self):
        self.update_preset_name(1)
        self.update_preset_name(2)
        self.update_preset_name(3)
        self.update_preset_name(4)

    @RFTool.on_reset
    def reset(self):
        self.sel_only = False

    @FSM.on_state('main')
    def main(self):
        # the brush stays visible with the modifiers of every brush action held (Ctrl: pinch, Shift: magnify)
        if self.actions.using_onlymods(['brush', 'brush pinch', 'brush magnify', 'brush radius', 'brush falloff', 'brush strength']):
            self.set_widget('brushstroke')
        else:
            self.set_widget('default')

        # LMB: the panel's brush mode (Grab by default), Ctrl LMB: Pinch, Shift LMB: Magnify (one gesture each)
        if self.rfcontext.actions.pressed(['brush', 'brush pinch', 'brush magnify'], unpress=False):
            using = self.rfcontext.actions.using
            self._tw_gesture = 'PINCH' if using('brush pinch') else ('MAGNIFY' if using('brush magnify') else None)
            self.sel_only = False
            self.loops_held = bool(self.actions.alt)
            self.rfcontext.actions.unpress()
            return 'move'

        if self.rfcontext.actions.pressed('pie menu alt0', unpress=False):
            def callback(option):
                if option is None: return
                self.copy_preset_to_current(option)
            self.rfcontext.show_pie_menu([
                (f'Preset: {options["tweak preset 1 name"]}', 1),
                (f'Preset: {options["tweak preset 2 name"]}', 2),
                (f'Preset: {options["tweak preset 3 name"]}', 3),
                (f'Preset: {options["tweak preset 4 name"]}', 4),
            ], callback)
            return


    # ------------------------------------------------------------------ M16 brush

    def _tw_mode(self):
        gesture = getattr(self, '_tw_gesture', None)
        if gesture: return gesture
        mode = options['tweak brush mode']
        if mode == 'NUDGE' and getattr(self, 'loops_held', False): mode = 'NUDGE_LOOPS'     # RF4: Alt toggles Loops
        return mode if mode in tweak_brush.MODES else 'NUDGE'

    def _tw_masking(self):
        return tweak_brush.Masking(
            boundary=options['tweak mask boundary'].upper(),
            selected='ONLY' if self.sel_only else options['tweak mask selected'].upper(),
            corners=options['tweak mask corners'], seams=options['tweak mask seams'], sharps=options['tweak mask sharps'],
            creases=options['tweak mask creases'], pinned=options['tweak mask pinned'],
            occluded=(options['tweak mask occluded'] == 'include'), island=options['tweak mask island'])

    def _tw_space(self):
        rf = self.rfcontext
        xform = rf.rftarget.xform
        mm = rf.rftarget.mirror_mod
        to_world = lambda co: Vector(xform.l2w_point(Point(co)))
        if mm and (mm.x or mm.y or mm.z) and options['tweak mask symmetry'] != 'include':
            to_local = lambda p: Vector(rf.rftarget.symmetry_real(Point(p), from_world=True, to_world=False))
        else:
            to_local = lambda p: Vector(xform.w2l_point(Point(p)))
        def project(p):
            q = rf.nearest_sources_Point(Point(p))[0]
            return Vector(q) if q is not None else None
        def normal(p):
            n = rf.nearest_sources_Point(Point(p))[1]
            return Vector(n) if n is not None else None
        return to_world, to_local, project, normal

    def _tw_islands(self):
        bm = self.rfcontext.rftarget.bme
        key = (id(bm), self.rfcontext.rftarget.get_version(selection=False), len(bm.verts), len(bm.edges))
        cached = getattr(self, '_tw_island_cache', None)
        if cached and cached[0] == key: return cached[1]
        isl = tweak_brush.islands(bm)
        self._tw_island_cache = (key, isl)
        return isl

    def _tw_build_index(self):
        bm = self.rfcontext.rftarget.bme
        verts = [v for v in bm.verts if not v.hide]
        kd = KDTree(len(verts))
        for i, v in enumerate(verts): kd.insert(self._tw_to_world(v.co), i)
        kd.balance()
        self._tw_kd, self._tw_kd_verts = kd, verts
        self._tw_kd_steps = 0

    def _tw_candidates(self, xy):
        '''Vertices within the brush circle (screen distance), from a world-space KD query.'''
        t = time.perf_counter()
        view = self._tw_view
        hit = self.rfcontext.raycast_sources_Point2D(xy)[0]
        center = Vector(hit) if hit is not None else self._tw_last_center
        if center is None: return [], None
        r_px = self._tw_radius_px
        r_w = r_px * max(view.pixel_size(center), 1e-9) * 1.6
        out = []
        for co, i, d in self._tw_kd.find_range(center, r_w):
            v = self._tw_kd_verts[i]
            if not v.is_valid: continue
            p2 = view.project(self._tw_to_world(v.co))
            if p2 is None: continue
            dd = (p2 - Vector(xy)).length
            if dd <= r_px: out.append((v, dd / r_px))
        self._tw_prof['candidates'] += (time.perf_counter() - t) * 1000
        return out, center

    def _tw_masked(self, cands):
        t = time.perf_counter()
        visible = None
        if not self._tw_mask.occluded:
            is_vis = self.rfcontext.gen_is_visible(occlusion_test_override=True)
            # facing test with the SOURCE normal at the vertex: tells the two sides of a thin surface
            # apart (target vertex normals are not reliable right after an undo restore)
            nearest = self.rfcontext.nearest_sources_Point
            def visible(v):
                p = Point(self._tw_to_world(v.co))
                n = nearest(p)[1]
                return is_vis(p, n)
        sym = options['tweak mask symmetry']
        if sym == 'exclude':
            planes = self.rfcontext.symmetry_planes_for_point
            cands = [(v, d) for v, d in cands if not planes(Point(self._tw_to_world(v.co)))]
        masked = tweak_brush.mask(cands, self._tw_mask, self._tw_attrs, visible=visible,
                                  island_of=self._tw_island_of, island=self._tw_island)
        self._tw_prof['masks'] += (time.perf_counter() - t) * 1000
        return masked

    def _tw_weights(self, masked):
        pressure = self.actions.pressure if options['tweak pressure'] else 1.0
        return tweak_brush.influences(masked, falloff_exp=options['tweak falloff'],
                                      strength=options['tweak strength'], pressure=pressure)

    @FSM.on_state('move', 'can enter')
    def move_can_enter(self):
        radius = self.rfwidgets['brushstroke'].get_scaled_radius()
        nearest = self.rfcontext.nearest_verts_mouse(radius)
        if not nearest: return False

    @FSM.on_state('move', 'enter')
    def move_enter(self):
        rf = self.rfcontext
        self._tw_prof = {k: 0.0 for k in ('candidates', 'masks', 'deform', 'guard', 'write', 'events')}
        self._tw_to_world, self._tw_to_local, project, normal = self._tw_space()
        M = Matrix(rf.rftarget.xform.mx_p)
        self._tw_to_world = lambda co: M @ co                     # (fast path; same as xform.l2w_point)
        def surface(p):
            r = rf.nearest_sources_Point(Point(p))
            return (Vector(r[0]), Vector(r[1])) if r[0] is not None and r[1] is not None else None
        self._tw_view = tweak_brush.View.from_region(rf.actions.region, rf.actions.r3d)
        self._tw_radius_px = rf.drawing.scale(options['tweak radius'])
        self._tw_mask = self._tw_masking()
        self._tw_attrs = tweak_brush.Attributes(rf.rftarget.bme, rf.rftarget.layer_pin)
        self._tw_island_of = self._tw_islands()
        self._tw_last_center = None
        self._tw_build_index()
        self.mousedown = Vector(self.actions.mouse)
        self._tw_prev = Vector(self.actions.mouse)
        mode = self._tw_mode()
        self._tw_stroke = tweak_brush.Stroke(mode, self._tw_view, to_world=self._tw_to_world,
                                             radius_px=self._tw_radius_px, falloff_exp=options['tweak falloff'],
                                             strength=options['tweak strength'], surface=surface)
        cands, center = self._tw_candidates(self.actions.mouse)
        self._tw_last_center = center
        # the island: the one of the vertex nearest to the brush centre (topology, not screen)
        self._tw_island = None
        if cands:
            v0 = min(cands, key=lambda c: c[1])[0]
            self._tw_island = self._tw_island_of.get(v0)
        masked = self._tw_masked(cands)
        self._tw_touched = set()
        if mode == 'GRAB':
            self._tw_stroke.begin_grab(masked, self._tw_weights(masked))
        self._tw_loops = None
        self._tw_slide_chain = {}
        self._timer = self.start_timer(120.0)
        self._tw_split_center = center
        self._tw_split_verts = set()
        self._tw_split()
        # the brush finds its vertices through its own KD tree: the visibility accel structure
        # (a raycast per vertex) is not rebuilt on every brush event (profiled: the main redraw cost)
        rf.set_accel_defer(True)
        rf.undo_push('tweak ' + mode.lower().replace('_', ' '))

    def _tw_split(self):
        '''Only the geometry near the brush is redrawn while dragging (split target buffers).'''
        c = self._tw_split_center
        if c is None: return
        st = self._tw_stroke
        if st is not None and st.mode == 'GRAB' and st.grab is not None:
            # Grab only ever moves the vertices picked at press time
            verts = [v for v, *_ in st.grab]
        else:
            # vertices the brush can reach before the next re-split (re-split when the brush moves > r)
            r = self._tw_radius_px * max(self._tw_view.pixel_size(c), 1e-9) * 2
            verts = [self._tw_kd_verts[i] for _, i, _ in self._tw_kd.find_range(c, r)]
            if st is not None and st.mode == 'NUDGE_LOOPS' and verts:
                # Nudge Loops moves whole loops: include the loops through the region in both
                # screen directions up front, so the buffers are not re-split on every event
                view, xy = self._tw_view, self._tw_view.project(c)
                if xy is not None:
                    xy = Vector(xy)
                    extra = set()
                    for d in ((1, 0), (0, 1)):
                        w = view.unproject(xy + Vector(d), c) - view.unproject(xy, c)
                        if w.length < 1e-12: continue
                        for lp in tweak_brush.loops_through(verts, w.normalized(), self._tw_to_world)[1]:
                            extra.update(lp)
                    verts = list(set(verts) | extra)
        # vertices already moved by this stroke stay dynamic (Nudge Loops moves whole loops,
        # far outside the brush): the static buffers must never show a stale position
        verts = set(verts) | {v for v in self._tw_touched if v.is_valid}
        if not verts: return
        self._tw_split_verts = verts
        T = self.rfcontext.rftarget
        self.rfcontext.split_target_visualization(verts=[T._wrap_bmvert(v) for v in verts if v.is_valid])

    @FSM.on_state('move')
    def move(self):
        if self.rfcontext.actions.released(['brush', 'brush pinch', 'brush magnify']):
            self.tweak_finish()
            return 'main'

        if self.rfcontext.actions.pressed('cancel'):
            self.rfcontext.undo_cancel()
            self.actions.unuse('brush', ignoremods=True, ignoremulti=True)
            self.actions.unuse('brush pinch', ignoremods=True, ignoremulti=True)
            self.actions.unuse('brush magnify', ignoremods=True, ignoremulti=True)
            return 'main'

    def tweak_finish(self):
        '''Release: validate the touched region (stronger check than during the drag); a stroke
        that left a collapsed face is reverted as a whole (its undo step is cancelled).'''
        faces = {f for v in self._tw_touched if v.is_valid for f in v.link_faces}
        problems = tweak_brush.validate_region(faces, self._tw_to_world)
        if problems:
            self.rfcontext.undo_cancel()
            dprint(f'Tweak: stroke reverted: {problems[0]}')
            if hasattr(self.rfcontext, 'show_overlay'):
                self.rfcontext.show_overlay('error', f'Sculpt: stroke reverted ({problems[0]})', self.rfcontext.ERROR_MESSAGE_DURATION)
        self.last_stroke_profile = dict(self._tw_prof, moved=len(self._tw_touched), problems=problems)
        return problems

    @RFTool.on_events('mouse move')
    @RFTool.once_per_frame
    @FSM.onlyinstate('move')
    @RFTool.dirty_when_done
    def move_doit(self):
        if self.actions.mouse_prev == self.actions.mouse: return
        self.tweak_step(Vector(self.actions.mouse))

    def tweak_step(self, xy):
        '''One brush step to region point `xy` (also used by tests).'''
        t0 = time.perf_counter()
        st = self._tw_stroke
        prev = self._tw_prev
        if (xy - prev).length < 1e-6 and st.mode != 'GRAB': return
        if st.mode == 'GRAB':
            moves = st.apply(mouse0=self.mousedown, mouse1=xy)
            slides = {v for v, _, _, slide in (st.grab or []) if slide}
        else:
            self._tw_kd_steps += 1
            if self._tw_kd_steps > 30: self._tw_build_index()
            cands, center = self._tw_candidates(xy)
            if center is not None: self._tw_last_center = center
            masked = self._tw_masked(cands)
            weights = self._tw_weights(masked)
            slides = {v for v, _, slide in masked if slide}
            if st.mode == 'NUDGE_LOOPS' and weights:
                c = self._tw_last_center
                drag = self._tw_view.unproject(xy, c) - self._tw_view.unproject(prev, c)
                if drag.length > 1e-12:
                    loops = tweak_brush.loops_through(list(weights), drag.normalized(), self._tw_to_world)
                    loop_verts = {w for lp in loops[1] for w in lp}
                    # the whole loops move: mask them too (pins, selection, island ... stay protected)
                    allowed = {v for v, _, _ in tweak_brush.mask([(w, 0.0) for w in loop_verts], self._tw_mask,
                                                                 self._tw_attrs, island_of=self._tw_island_of,
                                                                 island=self._tw_island)}
                    loops = (loops[0], [[w for w in lp if w in allowed] for lp in loops[1]])
                else:
                    loops = ({}, [])
            else:
                loops = None
            td = time.perf_counter()
            moves = st.apply(mouse0=prev, mouse1=xy, center_world=self._tw_last_center, masked=masked,
                             weights=weights, loops=loops)
            self._tw_prof['deform'] += (time.perf_counter() - td) * 1000
            # keep the split region around the brush
            if self._tw_last_center is not None and self._tw_split_center is not None:
                r = self._tw_radius_px * max(self._tw_view.pixel_size(self._tw_last_center), 1e-9)
                if (self._tw_last_center - self._tw_split_center).length > r:
                    self._tw_split_center = self._tw_last_center
                    self._tw_split()
        tg = time.perf_counter()
        if slides:
            missing = [v for v in slides if v not in self._tw_slide_chain]
            self._tw_slide_chain.update(tweak_brush.boundary_chains(missing, self._tw_to_world))
        moves = st.guard(moves, slides=slides, boundary_chain=self._tw_slide_chain)
        self._tw_prof['guard'] += (time.perf_counter() - tg) * 1000
        tw = time.perf_counter()
        to_local = self._tw_to_local
        faces = set()
        for v, p in moves.items():
            if not v.is_valid: continue
            v.co = to_local(p)
            self._tw_touched.add(v)
            faces.update(v.link_faces)
        if any(v not in self._tw_split_verts for v in moves):
            self._tw_split()        # a vertex outside the dynamic buffers moved
        for f in faces: f.normal_update()
        for v in moves: v.normal_update() if v.is_valid else None
        self._tw_prof['write'] += (time.perf_counter() - tw) * 1000
        self._tw_prof['events'] += 1
        self._tw_prev = xy
        tag_redraw_all('Tweak brush')

    @FSM.on_state('move', 'exit')
    def move_exit(self):
        self.rfcontext.clear_split_target_visualization()
        self.rfcontext.set_accel_defer(False)
        self._timer.done()

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate('main')
    def draw_mode_label(self):
        '''Brush mode and active restrictions next to the brush cursor.'''
        if not self.actions.mouse or self.rfwidget is not self.rfwidgets.get('brushstroke'): return
        m = self._tw_mode().replace('_', ' ').title()
        bits = []
        if options['tweak mask selected'] != 'all': bits.append(f"sel:{options['tweak mask selected']}")
        if options['tweak mask boundary'] != 'include': bits.append(f"bnd:{options['tweak mask boundary']}")
        if options['tweak mask occluded'] == 'include': bits.append('occluded')
        if options['tweak mask island']: bits.append('island')
        xy = self.actions.mouse + Vec2D((self.rfcontext.drawing.scale(options['tweak radius']) * 0.75, -self.rfcontext.drawing.scale(options['tweak radius']) * 0.75))
        self.rfcontext.drawing.set_font_size(11)
        self.rfcontext.drawing.text_draw2D(m + ('  ' + ' '.join(bits) if bits else ''), xy, color=(1, 0.75, 0.3, 0.9), dropshadow=(0, 0, 0, 0.6))
