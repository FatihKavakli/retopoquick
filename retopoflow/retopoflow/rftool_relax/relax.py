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

import math
import time
from mathutils import Vector, Matrix
from mathutils.kdtree import KDTree

from ..rftool import RFTool
from ..rfwidgets.rfwidget_default import RFWidget_Default_Factory
from ..rfwidgets.rfwidget_brushfalloff import RFWidget_BrushFalloff_Factory

from ...addon_common.common.maths import (
    Vec, Vec2D,
    Point, Point2D,
    Direction,
    Color,
    closest_point_segment,
)
from ...addon_common.common.blender import tag_redraw_all
from ...addon_common.common.boundvar import BoundBool, BoundInt, BoundFloat, BoundString
from ...addon_common.common.fsm import FSM
from ...addon_common.common.profiler import profiler
from ...addon_common.common.utils import iter_pairs, delay_exec
from ...addon_common.common.drawing import DrawCallbacks
from ...addon_common.common.debug import dprint
from ...config.options import options, themes
from ...config import identity
from ..rfmesh import tweak_brush, relax_solver


class Relax(RFTool):
    name        = 'Relax'
    label       = identity.tool_label(name)          # display name (the internal `name` is kept)
    description = identity.tool_description(name)
    icon        = 'relax-icon.png'
    help        = 'relax.md'
    shortcut    = 'relax tool'
    quick_shortcut = 'relax quick'
    statusbar_states = {'relax': 'Relaxing: release to finish\t{{cancel}} Cancel the stroke'}
    statusbar   = '{{brush}} Relax\t{{brush alt}} Relax selection\t{{brush radius}} Brush size\t{{brush strength}} Brush strength\t{{brush falloff}} Brush falloff'
    ui_config   = 'relax_options.html'

    RFWidget_Default      = RFWidget_Default_Factory.create()
    RFWidget_BrushFalloff = RFWidget_BrushFalloff_Factory.create(
        'Relax brush',
        BoundInt('''options['relax radius']''', min_value=1),
        BoundFloat('''options['relax falloff']''', min_value=0.00, max_value=100.0),
        BoundFloat('''options['relax strength']''', min_value=0.01, max_value=1.0),
        fill_color=themes['relax'],
    )

    @RFTool.on_init
    def init(self):
        self.rfwidgets = {
            'default':     self.RFWidget_Default(self),
            'brushstroke': self.RFWidget_BrushFalloff(self),
        }
        self.rfwidget = None

    def reset_algorithm_options(self):
        options.reset(keys=[
            'relax method',
            'relax steps',
            'relax force multiplier',
            'relax edge length',
            'relax face radius',
            'relax face sides',
            'relax face angles',
            'relax correct flipped faces',
            'relax straight edges',
        ])

    def disable_all_options(self):
        for key in [
                'relax edge length',
                'relax face radius',
                'relax face sides',
                'relax face angles',
                'relax correct flipped faces',
                'relax straight edges',
            ]:
            options[key] = False

    def reset_current_brush(self):
        options.reset(keys={'relax radius', 'relax falloff', 'relax strength'})
        self.document.body.getElementById(f'relax-current-radius').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'relax-current-strength').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'relax-current-falloff').dirty(cause='copied preset to current brush')

    def update_preset_name(self, n):
        name = options[f'relax preset {n} name']
        self.document.body.getElementById(f'relax-preset-{n}-summary').innerText = f'Preset: {name}'

    def copy_current_to_preset(self, n):
        options[f'relax preset {n} radius']   = options['relax radius']
        options[f'relax preset {n} strength'] = options['relax strength']
        options[f'relax preset {n} falloff']  = options['relax falloff']
        self.document.body.getElementById(f'relax-preset-{n}-radius').dirty(cause='copied current brush to preset')
        self.document.body.getElementById(f'relax-preset-{n}-strength').dirty(cause='copied current brush to preset')
        self.document.body.getElementById(f'relax-preset-{n}-falloff').dirty(cause='copied current brush to preset')

    def copy_preset_to_current(self, n):
        options['relax radius']   = options[f'relax preset {n} radius']
        options['relax strength'] = options[f'relax preset {n} strength']
        options['relax falloff']  = options[f'relax preset {n} falloff']
        self.document.body.getElementById(f'relax-current-radius').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'relax-current-strength').dirty(cause='copied preset to current brush')
        self.document.body.getElementById(f'relax-current-falloff').dirty(cause='copied preset to current brush')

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
        if self.actions.using_onlymods(['brush', 'brush alt', 'brush radius', 'brush falloff', 'brush strength']):
            self.set_widget('brushstroke')
        else:
            self.set_widget('default')

        if self.rfcontext.actions.pressed(['brush', 'brush alt'], unpress=False):
            self.sel_only = self.rfcontext.actions.using('brush alt')
            self.rfcontext.actions.unpress()
            return 'relax'

        if self.rfcontext.actions.pressed('pie menu alt0', unpress=False):
            def callback(option):
                if option is None: return
                self.copy_preset_to_current(option)
            self.rfcontext.show_pie_menu([
                (f'Preset: {options["relax preset 1 name"]}', 1),
                (f'Preset: {options["relax preset 2 name"]}', 2),
                (f'Preset: {options["relax preset 3 name"]}', 3),
                (f'Preset: {options["relax preset 4 name"]}', 4),
            ], callback)
            return

    # ------------------------------------------------------------------ M17 relax engine

    def _rx_settings(self):
        method = options['relax method'] if options['relax method'] in relax_solver.METHODS else 'STEPS'
        return relax_solver.Settings(
            method=method,
            iterations=options['relax steps'],
            strength=options['relax force multiplier'],
            edge_length=options['relax edge length'],
            face_radius=options['relax face radius'],
            face_angles=options['relax face angles'],
            face_lengths=options['relax face sides'],            # experimental (can flip faces)
            straighten=options['relax straight edges'],
            flipped=options['relax correct flipped faces'],
        )

    def _rx_masking(self):
        return tweak_brush.Masking(
            boundary=options['relax mask boundary'].upper(),
            selected='ONLY' if self.sel_only else options['relax mask selected'].upper(),
            corners=options['relax mask corners'], seams=options['relax mask seams'], sharps=options['relax mask sharps'],
            creases=options['relax mask creases'], pinned=options['relax mask pinned'],
            occluded=(options['relax mask occluded'] == 'include'), island=options['relax mask island'])

    def _rx_islands(self):
        bm = self.rfcontext.rftarget.bme
        key = (id(bm), self.rfcontext.rftarget.get_version(selection=False), len(bm.verts), len(bm.edges))
        cached = getattr(self, '_rx_island_cache', None)
        if cached and cached[0] == key: return cached[1]
        isl = tweak_brush.islands(bm)
        self._rx_island_cache = (key, isl)
        return isl

    def _rx_build_index(self):
        verts = [v for v in self.rfcontext.rftarget.bme.verts if not v.hide]
        kd = KDTree(len(verts))
        for i, v in enumerate(verts): kd.insert(self._rx_to_world(v.co), i)
        kd.balance()
        self._rx_kd, self._rx_kd_verts = kd, verts
        self._rx_kd_frames = 0

    def _rx_candidates(self, xy):
        '''Vertices inside the brush circle (screen distance), found through a world KD query.'''
        view = self._rx_view
        hit = self.rfcontext.raycast_sources_Point2D(xy)[0]
        center = Vector(hit) if hit is not None else None
        if center is None: return [], None
        r_px = self._rx_radius_px
        r_w = r_px * max(view.pixel_size(center), 1e-9) * 1.6
        out = []
        for co, i, d in self._rx_kd.find_range(center, r_w):
            v = self._rx_kd_verts[i]
            if not v.is_valid: continue
            p2 = view.project(self._rx_to_world(v.co))
            if p2 is None: continue
            dd = (p2 - Vector(xy)).length
            if dd <= r_px: out.append((v, dd / r_px))
        return out, center

    def _rx_masked(self, cands):
        visible = None
        if not self._rx_mask.occluded:
            is_vis = self.rfcontext.gen_is_visible(occlusion_test_override=True)
            nearest = self.rfcontext.nearest_sources_Point
            cache = self._rx_visible
            def visible(v):
                # decided once per stroke: relax moves vertices along the surface by a fraction of
                # an edge per frame, which does not change which side of the source they are on
                r = cache.get(v)
                if r is None:
                    p = Point(self._rx_to_world(v.co))
                    r = cache[v] = bool(is_vis(p, nearest(p)[1]))   # source normal: thin-surface sides
                return r
        if options['relax mask symmetry'] == 'exclude':
            planes = self.rfcontext.symmetry_planes_for_point
            cands = [(v, d) for v, d in cands if not planes(Point(self._rx_to_world(v.co)))]
        return tweak_brush.mask(cands, self._rx_mask, self._rx_attrs, visible=visible,
                                island_of=self._rx_island_of, island=self._rx_island)

    def _rx_space(self):
        '''World <-> local; mirror-aware write; symmetry-plane vertices kept on their plane.'''
        rf = self.rfcontext
        M = Matrix(rf.rftarget.xform.mx_p)
        to_world = lambda co: M @ Vector(co)
        mm = rf.rftarget.mirror_mod
        sym = options['relax mask symmetry']
        mirrored = bool(mm and (mm.x or mm.y or mm.z))
        if mirrored and sym != 'include':
            to_local = lambda p: Vector(rf.rftarget.symmetry_real(Point(p), from_world=True, to_world=False))
        else:
            xform = rf.rftarget.xform
            to_local = lambda p: Vector(xform.w2l_point(Point(p)))
        constrain = None
        if mirrored and sym == 'maintain':
            planes = {}
            def constrain(v, p):
                if v not in planes: planes[v] = rf.symmetry_planes_for_point(Point(self._rx_to_world(v.co)))
                pl = planes[v]
                return Vector(rf.snap_to_symmetry(Point(p), pl)) if pl else p
        def surface(p):
            r = rf.nearest_sources_Point(Point(p))
            return (Vector(r[0]), Vector(r[1])) if r[0] is not None and r[1] is not None else None
        return to_world, to_local, constrain, surface

    @FSM.on_state('relax', 'can enter')
    def relax_can_enter(self):
        radius = self.rfwidgets['brushstroke'].get_scaled_radius()
        if not self.rfcontext.nearest_verts_mouse(radius): return False

    @FSM.on_state('relax', 'enter')
    def relax_enter(self):
        rf = self.rfcontext
        self._rx_prof = {k: 0.0 for k in ('candidates', 'masks', 'solve', 'write', 'frames')}
        self._rx_to_world, self._rx_to_local, constrain, surface = self._rx_space()
        self._rx_view = tweak_brush.View.from_region(rf.actions.region, rf.actions.r3d)
        self._rx_radius_px = rf.drawing.scale(options['relax radius'])
        self._rx_mask = self._rx_masking()
        self._rx_attrs = tweak_brush.Attributes(rf.rftarget.bme, rf.rftarget.layer_pin)
        self._rx_island_of = self._rx_islands()
        self._rx_build_index()
        self._rx_stroke = relax_solver.RelaxStroke(self._rx_settings(), to_world=self._rx_to_world,
                                                   surface=surface, constrain=constrain)
        cands, center = self._rx_candidates(self.actions.mouse)
        self._rx_island = None
        if cands:
            v0 = min(cands, key=lambda c: c[1])[0]
            self._rx_island = self._rx_island_of.get(v0)
        self._rx_chains = {}
        self._rx_visible = {}
        self._rx_time = time.perf_counter()
        self._rx_split_center = center
        self._rx_split_verts = set()
        self._rx_split()
        self._timer = self.start_timer(120)
        rf.set_accel_defer(True)
        rf.undo_push('relax')

    def _rx_split(self):
        '''Only the geometry near the brush (and everything this stroke moved) is redrawn.'''
        c = self._rx_split_center
        if c is None: return
        r = self._rx_radius_px * max(self._rx_view.pixel_size(c), 1e-9) * 2
        verts = {self._rx_kd_verts[i] for _, i, _ in self._rx_kd.find_range(c, r)}
        verts |= {v for v in self._rx_stroke.touched if v.is_valid}
        if not verts: return
        self._rx_split_verts = verts
        T = self.rfcontext.rftarget
        self.rfcontext.split_target_visualization(verts=[T._wrap_bmvert(v) for v in verts if v.is_valid])

    @FSM.on_state('relax')
    def relax(self):
        if self.rfcontext.actions.released(['brush', 'brush alt']):
            self.relax_finish()
            return 'main'
        if self.rfcontext.actions.pressed('cancel'):
            self.rfcontext.undo_cancel()
            self.actions.unuse('brush', ignoremods=True, ignoremulti=True)
            self.actions.unuse('brush alt', ignoremods=True, ignoremulti=True)
            return 'main'

    def relax_finish(self):
        '''Release: validate what the stroke touched; a stroke that left a degenerate face is reverted.'''
        faces = {f for v in self._rx_stroke.touched if v.is_valid for f in v.link_faces}
        problems = tweak_brush.validate_region(faces, self._rx_to_world)
        if problems:
            self.rfcontext.undo_cancel()
            dprint(f'Relax: stroke reverted: {problems[0]}')
            if hasattr(self.rfcontext, 'show_overlay'):
                self.rfcontext.show_overlay('error', f'Relax: stroke reverted ({problems[0]})', self.rfcontext.ERROR_MESSAGE_DURATION)
        self.last_stroke_profile = dict(self._rx_prof, moved=len(self._rx_stroke.touched), problems=problems,
                                        rejected=dict(self._rx_stroke.rejected))
        return problems

    @FSM.on_state('relax', 'exit')
    def relax_exit(self):
        self.rfcontext.clear_split_target_visualization()
        self.rfcontext.set_accel_defer(False)
        self._timer.done()

    @RFTool.on_new_frame
    @FSM.onlyinstate('relax')
    def relax_doit(self):
        now = time.perf_counter()
        dt = min(now - self._rx_time, 1 / 15)           # a stalled frame does not jump
        self._rx_time = now
        self.relax_step(Vector(self.actions.mouse), dt)

    def relax_step(self, xy, dt):
        '''One relax frame at region point `xy` for `dt` seconds (also used by tests).'''
        t0 = time.perf_counter()
        self._rx_kd_frames += 1
        if self._rx_kd_frames > 30: self._rx_build_index()
        cands, center = self._rx_candidates(xy)
        t1 = time.perf_counter()
        masked = self._rx_masked(cands)
        pressure = self.actions.pressure if options['relax pressure'] else 1.0
        weights = tweak_brush.influences(masked, falloff_exp=options['relax falloff'],
                                         strength=options['relax strength'], pressure=pressure)
        slides = {v for v, _, slide in masked if slide}
        if slides:
            missing = [v for v in slides if v not in self._rx_chains]
            self._rx_chains.update(tweak_brush.boundary_chains(missing, self._rx_to_world))
        t2 = time.perf_counter()
        moves = self._rx_stroke.step(weights, dt=dt, slides=slides, chains=self._rx_chains)
        t3 = time.perf_counter()
        to_local = self._rx_to_local
        faces = set()
        for v, p in moves.items():
            if not v.is_valid: continue
            v.co = to_local(p)
            faces.update(v.link_faces)
        for f in faces: f.normal_update()
        for v in moves: v.normal_update() if v.is_valid else None
        if center is not None and self._rx_split_center is not None:
            r = self._rx_radius_px * max(self._rx_view.pixel_size(center), 1e-9)
            if (center - self._rx_split_center).length > r:
                self._rx_split_center = center
                self._rx_split()
        if any(v not in self._rx_split_verts for v in moves):
            self._rx_split()
        t4 = time.perf_counter()
        pr = self._rx_prof
        pr['candidates'] += (t1 - t0) * 1000
        pr['masks'] += (t2 - t1) * 1000
        pr['solve'] += (t3 - t2) * 1000
        pr['write'] += (t4 - t3) * 1000
        pr['frames'] += 1
        if moves:
            self.rfcontext.dirty()
            tag_redraw_all('Relax new frame')
        return moves

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate('main')
    def draw_method_label(self):
        '''Method and active restrictions next to the brush cursor.'''
        if not self.actions.mouse or self.rfwidget is not self.rfwidgets.get('brushstroke'): return
        m = 'RK4' if options['relax method'] == 'RK4' else 'Steps'
        bits = [f"x{options['relax steps']}"]
        if options['relax mask selected'] != 'all': bits.append(f"sel:{options['relax mask selected']}")
        if options['relax mask boundary'] != 'include': bits.append(f"bnd:{options['relax mask boundary']}")
        if options['relax mask occluded'] == 'include': bits.append('occluded')
        if options['relax mask island']: bits.append('island')
        r = self.rfcontext.drawing.scale(options['relax radius']) * 0.75
        xy = self.actions.mouse + Vec2D((r, -r))
        self.rfcontext.drawing.set_font_size(11)
        self.rfcontext.drawing.text_draw2D(f'Relax {m} ' + ' '.join(bits), xy, color=(0.4, 0.7, 1.0, 0.9), dropshadow=(0, 0, 0, 0.6))
