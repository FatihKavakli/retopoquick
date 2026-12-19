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

from itertools import chain

from ...core.tool import RQTool
from ...core.loopcut import Draw_LoopCut, LC_STATUSBAR
from ...widgets.default import RQWidget_Default_Factory
from ...widgets.hidden import RQWidget_Hidden_Factory

from ...lib.drawing import CC_DRAW
from ...lib.maths import Point, Direction, Point2D, Vec2D, mid
from ...lib import gpustate
from ...lib.fsm import FSM
from ...lib.blender import tag_redraw_all
from ...lib.boundvar import BoundInt
from ...lib.drawing import DrawCallbacks

from ...config.options import options, themes, visualization
from ...config import identity
from ...geometry import patch_solver
from ...geometry import mesh_ops
from ...geometry import topology_check

CORNER_DOT, CORNER_HOT, CORNER_HIT = 14, 18, 16      # screen px (UI scaled); the shader's radius is a diameter
POLE_DOT, POLE_HOT = 10, 14
from mathutils import Vector

class PatchTool(RQTool, Draw_LoopCut):
    name        = 'Patches'
    label       = identity.tool_label(name)          # display name (the internal `name` is kept)
    description = identity.tool_description(name)
    help        = 'patches.md'
    shortcut    = 'patches tool'
    statusbar   = '{{fill}} Create patch\t{{increase count}} Density\t{{strategy next}} Strategy\t{{patch flow next}} Flow\t{{patch smooth more}} Smoothing\t{{increase width}} Transition\t{{action}} Drag a corner or pole\t{{action alt1}} Toggle corner'
    # the current solution in the status bar (not as text in the viewport)
    statusbar_states = {
        'main':        lambda tool: tool.ps_statusbar(),
        'corner drag': 'Moving corner along the boundary: release to place\t{{cancel}} Cancel',
        'pole drag':   'Moving the transition: release to place\t{{cancel}} Cancel',
        **LC_STATUSBAR,
    }

    RQWidget_Default = RQWidget_Default_Factory.create()
    RQWidget_Move    = RQWidget_Default_Factory.create(cursor='HAND')
    RQWidget_Hidden  = RQWidget_Hidden_Factory.create()

    @RQTool.on_init
    def init(self):
        self.rfwidgets = {
            'default': self.RQWidget_Default(self),
            'hover':   self.RQWidget_Move(self),
            'hidden':  self.RQWidget_Hidden(self),
        }
        self.rfwidget = None
        self.corners = {}
        self.crosses = None
        self._var_angle = BoundInt('''options['patches angle']''', min_value=0, max_value=180)
        self._var_crosses = BoundInt('''self.var_crosses''', min_value=1, max_value=500)
        # M15 Patch Solver: parameters that only change the solutions (the selection analysis
        # is cached separately and rebuilt only when the selection / corners / split angle change)
        self.ps_params = {'solution': 0, 'offset': 0, 'segments': 0, 'twist': 0, 'steps': 1, 'smooth': 0,
                          'interpolation': 'COONS', 'flow': 0, 'rings': 0}
        self.ps_input = None
        self.ps_input_key = None
        self.ps_solutions = []
        self.ps_message = ''
        self.ps_timing = {}

    @RQTool.on_reset
    def reset(self):
        self.defer_recomputing = False

    def _ps_param(name, lo, hi):
        def get(self): return self.ps_params[name]
        def set(self, v):
            v = max(lo, min(hi, int(v)))
            if self.ps_params[name] == v: return
            self.ps_params[name] = v
            self._ps_solve()
        return property(get, set)
    var_solution = _ps_param('solution', 0, 999)
    var_offset   = _ps_param('offset', -999, 999)
    var_segments = _ps_param('segments', 0, 500)
    var_twist    = _ps_param('twist', -999, 999)
    var_steps    = _ps_param('steps', 1, 100)
    var_smooth   = _ps_param('smooth', 0, 50)
    var_flow     = _ps_param('flow', -999, 999)
    var_rings    = _ps_param('rings', 0, 50)

    @property
    def var_crosses(self):
        if self.crosses is None: return 1
        return self.crosses - 1
    @var_crosses.setter
    def var_crosses(self, v):
        nv = max(1, int(v)+1)
        if self.crosses == nv: return
        self.crosses = nv
        self._recompute()

    def update_ui(self):
        self._var_crosses.disabled = (self.crosses is None)
        el = self.document.body.getElementById('patches-solution-info') if getattr(self, 'document', None) else None
        if el:
            el.innerText = self.ps_status_text()

    def filter_edge_selection(self, bme, no_verts_select=True, ratio=0.33):
        if bme.select:
            # edge is already selected
            return True
        bmv0, bmv1 = bme.verts
        s0, s1 = bmv0.select, bmv1.select
        if s0 and s1:
            # both verts are selected, so return True
            return True
        if not s0 and not s1:
            if no_verts_select:
                # neither are selected, so return True by default
                return True
            else:
                # return True if none are selected; otherwise return False
                return self.rfcontext.none_selected()
        # if mouse is at least a ratio of the distance toward unselected vert, return True
        if s1: bmv0, bmv1 = bmv1, bmv0
        p = self.actions.mouse
        p0 = self.rfcontext.Point_to_Point2D(bmv0.co)
        p1 = self.rfcontext.Point_to_Point2D(bmv1.co)
        v01 = p1 - p0
        l01 = v01.length
        d01 = v01 / l01
        dot = d01.dot(p - p0)
        return dot / l01 > ratio

    @RQTool.on_reset
    @RQTool.on_target_change
    def update(self):
        if self.defer_recomputing: return
        if RQTool.defer_recomputing: return
        self.rfcontext.get_accel_visible()
        self.crosses = None
        self._recompute()
        self.update_ui()

    @FSM.on_state('main')
    def main(self):
        self.hovering_sel_edge,_ = self.rfcontext.accel_nearest2D_edge(max_dist=options['action dist'], selected_only=True)
        self.hovering_sel_face,_ = self.rfcontext.accel_nearest2D_face(max_dist=options['action dist'], selected_only=True)

        if self.hovering_sel_edge or self.hovering_sel_face:
            self.set_widget('hover')
        else:
            self.set_widget('default')

        if self.handle_inactive_passthrough(): return

        if (lc := self.lc_start()): return lc

        # a corner handle under the cursor: drag it along the boundary (before the edge move below)
        self._ps_hot_corner = self.ps_corner_at(self.actions.mouse)
        if self._ps_hot_corner is not None:
            self.set_widget('hover')
            if self.actions.pressed('action'):
                return 'corner drag'
        # a pole of the preview under the cursor: drag it to where the transition should sit
        self._ps_hot_pole = self.ps_pole_at(self.actions.mouse) if self._ps_hot_corner is None else None
        if self._ps_hot_pole is not None:
            self.set_widget('hover')
            if self.actions.pressed('action'):
                return 'pole drag'

        if self.hovering_sel_edge or self.hovering_sel_face:
            if self.actions.pressed('action'):
                self.move_done_pressed = None
                self.move_done_released = 'action'
                self.move_cancelled = 'cancel'
                return 'move'

        if self.rfcontext.actions.pressed('action alt1'):
            vert,_ = self.rfcontext.accel_nearest2D_vert(max_dist=10)
            if not vert or not vert.select: return
            if mesh_ops.unwrap(vert) in self.shapes['corners']:
                self.corners[vert] = False
            else:
                self.corners[vert] = not self.corners.get(vert, False)
            self.update()
            return

        if self.rfcontext.actions.pressed('fill'):
            self.fill_patch()
            return

        if self.rfcontext.actions.pressed('grab'):
            self.move_done_pressed = 'confirm'
            self.move_done_released = None
            self.move_cancelled = 'cancel'
            return 'move'

        # Shift + Wheel: cycle the topology strategies (the preview updates at once); the same
        # wheel event also matches 'increase / decrease count', so it is handled first
        if self.rfcontext.actions.pressed('strategy next'):
            self.next_solution(+1)
            return
        if self.rfcontext.actions.pressed('strategy prev'):
            self.next_solution(-1)
            return

        # Ctrl + Wheel: local relaxation of the generated vertices; Ctrl + Alt + Wheel: rotate the flow
        if self.rfcontext.actions.pressed('patch flow next'):
            self.var_flow = self.ps_params['flow'] + 1
            return
        if self.rfcontext.actions.pressed('patch flow prev'):
            self.var_flow = self.ps_params['flow'] - 1
            return
        if self.rfcontext.actions.pressed('patch smooth more'):
            self.var_smooth = self.ps_params['smooth'] + 1
            return
        if self.rfcontext.actions.pressed('patch smooth less'):
            self.var_smooth = self.ps_params['smooth'] - 1
            return

        # Alt + Wheel: move where the transitions (triangle / step positions) sit along the boundary
        if self.rfcontext.actions.pressed('increase width'):
            self.next_offset(+1)
            return
        if self.rfcontext.actions.pressed('decrease width'):
            self.next_offset(-1)
            return

        if self.rfcontext.actions.pressed('increase count'):
            self.ps_adjust_count(+1)

        if self.rfcontext.actions.pressed('decrease count'):
            self.ps_adjust_count(-1)

        if self.rfcontext.actions.pressed('cancel') and self.corners:
            self.reset_corners()
            return

        if self.actions.pressed({'select path add'}):
            return self.rfcontext.select_path(
                {'edge'},
                fn_filter_bmelem=self.filter_edge_selection,
                kwargs_select={'supparts': False},
            )

        if self.actions.pressed({'select paint', 'select paint add'}, unpress=False):
            sel_only = self.actions.pressed('select paint')
            self.actions.unpress()
            return self.rfcontext.setup_smart_selection_painting(
                {'edge'},
                use_select_tool=True,
                selecting=not sel_only,
                deselect_all=sel_only,
                # fn_filter_bmelem=self.filter_edge_selection,
                kwargs_select={'supparts': False},
                kwargs_deselect={'subparts': False},
            )

        if self.actions.pressed({'select single', 'select single add'}, unpress=False):
            sel_only = self.actions.pressed('select single')
            hovering_edge,_ = self.rfcontext.accel_nearest2D_edge(max_dist=options['action dist'])
            if not sel_only and not hovering_edge: return
            self.rfcontext.undo_push('select')
            if sel_only: self.rfcontext.deselect_all()
            if not hovering_edge: return
            if sel_only or hovering_edge.select == False:
                self.rfcontext.select(hovering_edge, supparts=False, only=False)
            else:
                self.rfcontext.deselect(hovering_edge)
            return

        if self.rfcontext.actions.pressed({'select smart', 'select smart add'}, unpress=False):
            sel_only = self.rfcontext.actions.pressed('select smart')
            self.rfcontext.actions.unpress()

            self.rfcontext.undo_push('select smart')
            selectable_edges = [e for e in self.rfcontext.visible_edges() if len(e.link_faces) < 2]
            edge,_ = self.rfcontext.nearest2D_edge(edges=selectable_edges, max_dist=options['action dist'])
            if not edge: return
            #self.rfcontext.select_inner_edge_loop(edge, supparts=False, only=sel_only)
            self.rfcontext.select_edge_loop(edge, supparts=False, only=sel_only)

    # ------------------------------------------------------------------ corner handles

    def ps_corner_handles(self):
        '''[(boundary, index, screen point)] of the corners of the cached input.'''
        pin = self.ps_input
        if pin is None: return []
        P2 = self.rfcontext.Point_to_Point2D
        out = []
        for b in pin.boundaries:
            for i in b.corners:
                p = P2(Point(b.pos[i]))
                if p is not None: out.append((b, i, p))
        return out

    def ps_corner_at(self, xy):
        if xy is None: return None
        r = self.rfcontext.drawing.scale(max(options['action dist'], CORNER_HIT))
        best = None
        for b, i, p in self.ps_corner_handles():
            d = (Vec2D(p) - Vec2D(xy)).length
            if d <= r and (best is None or d < best[0]): best = (d, (b, i))
        return best[1] if best else None

    def ps_pole_points(self):
        '''World points of the poles (3-to-1 transitions) of the current solution.'''
        sol = self.ps_current()
        if sol is None or not sol.quality: return []
        return [sol.B.pos(i) for i in sol.quality.get('pole_points', [])]

    def ps_pole_at(self, xy):
        '''Index of the pole handle under xy (screen), or None.'''
        if xy is None: return None
        r = self.rfcontext.drawing.scale(max(options['action dist'], CORNER_HIT))
        P2 = self.rfcontext.Point_to_Point2D
        best = None
        for k, w in enumerate(self.ps_pole_points()):
            p = P2(Point(w))
            if p is None: continue
            d = (Vec2D(p) - Vec2D(xy)).length
            if d <= r and (best is None or d < best[0]): best = (d, k)
        return best[1] if best else None

    @FSM.on_state('pole drag', 'enter')
    def pole_drag_enter(self):
        to_world, to_local, project, axes, th = self._ps_space()
        variants = patch_solver.pole_variants(self.rfcontext.rftarget.bme, self.ps_input, self._ps_settings(),
                                              to_world=to_world, to_local=to_local, project=project,
                                              mirror_axes=axes, mirror_threshold=th)
        self._ps_pole_drag = {'saved': self.ps_params['offset'], 'variants': variants}
        self.set_widget('hover')

    @FSM.on_state('pole drag')
    def pole_drag_main(self):
        if self.actions.pressed('cancel'):
            self.var_offset = self._ps_pole_drag['saved']
            return 'main'
        if self.actions.released('action'):
            return 'main'
        if not self.actions.mousemove: return
        self.ps_pole_drag_to(self.actions.mouse)

    def ps_pole_drag_to(self, xy):
        '''The Offset whose nearest pole lies closest to the cursor (screen space) wins; the preview
        re-solves only when that Offset changes. Returns True when it changed.'''
        P2 = self.rfcontext.Point_to_Point2D
        best = None
        for off, pts in self._ps_pole_drag['variants']:
            for w in pts:
                p = P2(Point(w))
                if p is None: continue
                d = (Vec2D(p) - Vec2D(xy)).length
                if best is None or d < best[0]: best = (d, off)
        if best is None or best[1] == self.ps_params['offset']: return False
        self.var_offset = best[1]
        return True

    @FSM.on_state('corner drag', 'enter')
    def corner_drag_enter(self):
        b, i = self._ps_hot_corner
        self._ps_drag = {'b': b, 'i': i, 'saved': dict(self.corners), 'verts': list(b.verts)}
        self.set_widget('hover')

    @FSM.on_state('corner drag')
    def corner_drag_main(self):
        if self.actions.pressed('cancel'):
            self.corners = self._ps_drag['saved']
            self._recompute()
            return 'main'
        if self.actions.released('action'):
            return 'main'
        if not self.actions.mousemove: return
        self.ps_corner_drag_to(self.actions.mouse)

    def ps_corner_drag_to(self, xy):
        '''The dragged corner goes to the boundary vertex nearest the cursor (screen space): the
        old one stops being a corner, the new one becomes one (overrides of the automatic detection);
        the preview re-solves only when that vertex changes.'''
        d = self._ps_drag
        P2 = self.rfcontext.Point_to_Point2D
        best = None
        for k, v in enumerate(d['verts']):
            if not v.is_valid: continue
            p = P2(Point(self.rfcontext.rftarget.xform.l2w_point(v.co)))
            if p is None: continue
            dist = (Vec2D(p) - Vec2D(xy)).length
            if best is None or dist < best[0]: best = (dist, k)
        if best is None or best[1] == d['i']: return False
        b = d['b']
        if best[1] in b.corners: return False                      # onto another corner: no change
        W = self.rfcontext.rftarget._wrap_bmvert
        new_v = d['verts'][best[1]]
        self.corners[W(d['verts'][d['i']])] = False
        self.corners[W(new_v)] = True
        self._recompute()
        pin = self.ps_input
        bb = next((x for x in (pin.boundaries if pin else ()) if new_v in x.verts), None)
        if bb is not None:                                         # follow the re-extracted boundary
            d['b'], d['verts'] = bb, list(bb.verts)
            d['i'] = d['verts'].index(new_v)
        return True

    @FSM.on_state('move', 'enter')
    def move_enter(self):
        self.sel_verts = self.rfcontext.get_selected_verts()
        self.vis_accel = self.rfcontext.get_accel_visible()
        self.vis_verts = self.rfcontext.accel_vis_verts
        Point_to_Point2D = self.rfcontext.Point_to_Point2D

        self.bmverts = [(bmv, Point_to_Point2D(bmv.co)) for bmv in self.sel_verts]
        self.vis_bmverts = [(bmv, Point_to_Point2D(bmv.co)) for bmv in self.vis_verts if bmv and bmv not in self.sel_verts]
        self.mousedown = self.rfcontext.actions.mouse
        self.defer_recomputing = True

        self.rfcontext.undo_push('move grabbed')

        self.rfcontext.set_accel_defer(True)

        self._timer = self.start_timer(120)

        if options['hide cursor on tweak']: self.set_widget('hidden')

    @FSM.on_state('move')
    def move_main(self):
        released = self.rfcontext.actions.released
        if self.move_done_pressed and self.rfcontext.actions.pressed(self.move_done_pressed):
            self.defer_recomputing = False
            self.update()
            return 'main'
        if self.actions.released(self.move_done_released, ignoredrag=True):
            self.defer_recomputing = False
            self.update()
            return 'main'
        if self.move_cancelled and self.rfcontext.actions.pressed('cancel'):
            self.defer_recomputing = False
            self.actions.unuse(self.move_done_released, ignoremods=True, ignoremulti=True)
            self.rfcontext.undo_cancel()
            return 'main'

        if not self.actions.mousemove_stop: return
        # if not self.rfcontext.actions.timer: return
        # if self.actions.mouse_prev == self.actions.mouse: return
        # # if not self.actions.mousemove: return

        delta = Vec2D(self.actions.mouse - self.mousedown)
        set2D_vert = self.rfcontext.set2D_vert
        for bmv,xy in self.bmverts:
            xy_updated = xy + delta
            set2D_vert(bmv, xy_updated)
            # # check if xy_updated is "close" to any visible verts (in image plane)
            # # if so, snap xy_updated to vert position (in image plane)
            # if options['polypen automerge']:
            #     for bmv1,xy1 in self.vis_bmverts:
            #         if (xy_updated - xy1).length < self.rfcontext.drawing.scale(10):
            #             set2D_vert(bmv, xy1)
            #             break
            #     else:
            #         set2D_vert(bmv, xy_updated)
            # else:
            #     set2D_vert(bmv, xy_updated)
        self.rfcontext.update_verts_faces(v for v,_ in self.bmverts)

        self.rfcontext.dirty()

    @FSM.on_state('move', 'exit')
    def move_exit(self):
        self._timer.done()
        self.rfcontext.set_accel_defer(False)

    # ------------------------------------------------------------------ M15 Patch Solver

    def _ps_space(self):
        rf = self.rfcontext
        to_world, to_local, project, _ = rf.target_space()
        axes, th = topology_check.mirror_spec(rf.rftarget)
        return to_world, to_local, project, axes, th

    def _ps_settings(self):
        p = self.ps_params
        side = self.rfcontext.actions.hit_pos if self.rfcontext.actions.hit_pos else None
        return patch_solver.Settings(
            split_angle=options['patches angle'], solution=p['solution'], offset=p['offset'],
            segments=p['segments'], twist=p['twist'], steps=p['steps'], smooth=p['smooth'],
            interpolation=p['interpolation'], flow=p['flow'], rings=p['rings'],
            corner_overrides={mesh_ops.unwrap(v): c for v, c in self.corners.items() if v.is_valid},
            side_hint=Vector(side) if side else None,
        )

    def _ps_selection(self):
        rf = self.rfcontext
        edges = [mesh_ops.unwrap(e) for e in rf.get_selected_edges()]
        bedges = [e for e in edges if len(e.link_faces) <= 1]
        faces = [mesh_ops.unwrap(f) for f in rf.get_selected_faces()]
        ngons = [f for f in faces if len(f.verts) > 4]
        verts = [mesh_ops.unwrap(v) for v in rf.get_selected_verts()]
        if bedges: return {'edges': bedges}
        if ngons: return {'faces': ngons}
        if len(verts) == 1: return {'verts': verts}
        return {}

    def _ps_sel_key(self, sel=None):
        sel = self._ps_selection() if sel is None else sel
        # hash() of a BMesh element is its C pointer (stable); id() is the transient Python proxy
        return (tuple(sorted(hash(x) for k in ('edges', 'faces', 'verts') for x in sel.get(k, ()))),
                tuple(sorted((hash(mesh_ops.unwrap(v)), c) for v, c in self.corners.items() if v.is_valid)))

    def _ps_analyse(self):
        '''Selection -> PatchInput, cached by selection, corners and split angle.'''
        sel = self._ps_selection()
        key = self._ps_sel_key(sel) + (
               options['patches angle'], id(self.rfcontext.rftarget.bme),
               self.rfcontext.rftarget.get_version(selection=True))     # ids are reused after frees / undo
        if key == self.ps_input_key and self.ps_input is not None: return self.ps_input
        import time
        t = time.perf_counter()
        to_world = self._ps_space()[0]
        self.ps_input = patch_solver.extract(self.rfcontext.rftarget.bme, to_world=to_world,
                                             settings=self._ps_settings(), **sel) if sel else None
        self.ps_input_key = key
        self.ps_timing['analyse ms'] = (time.perf_counter() - t) * 1000
        return self.ps_input

    def _ps_solve(self):
        '''Solutions for the cached input and the current parameters (preview only).'''
        import time
        pin = self.ps_input
        self.ps_solutions = []
        self.ps_message = ''
        quiet = getattr(self, '_ps_quiet', None)
        if quiet is not None and self._ps_sel_key() != quiet:
            self._ps_quiet = quiet = None             # the selection changed since the commit
        if pin is None or quiet is not None:
            pass            # nothing selected, or the selection a commit just left (no new preview)
        elif pin.kind in (None, 'NONE'):
            self.ps_message = pin.message
        else:
            t = time.perf_counter()
            to_world, to_local, project, axes, th = self._ps_space()
            try:
                self.ps_solutions = patch_solver.solve(self.rfcontext.rftarget.bme, pin, self._ps_settings(),
                                                       to_world=to_world, to_local=to_local, project=project,
                                                       mirror_axes=axes, mirror_threshold=th)
            except mesh_ops.MeshOpError as e:
                self.ps_message = str(e)
            if not self.ps_solutions and not self.ps_message:
                self.ps_message = f'no solution for this selection ({patch_solver.classify(pin)})'
            self.ps_timing['solve ms'] = (time.perf_counter() - t) * 1000
        tag_redraw_all('Patches solve')
        try: self.update_ui()
        except Exception: pass

    def ps_current(self):
        if not self.ps_solutions: return None
        return self.ps_solutions[self.ps_params['solution'] % len(self.ps_solutions)]

    def ps_statusbar(self):
        '''Status bar while Patches is idle: the keys, then the current solution (or why there is none).'''
        keys = self.statusbar
        pin = self.ps_input
        if pin is None: return keys + '\tSelect boundary edges, a corner vertex or an n-gon'
        if self.ps_message: return keys + '\t' + self.ps_message
        sol = self.ps_current()
        if sol is None: return keys
        n = len(self.ps_solutions)
        p = self.ps_params
        bits = [f'{sol.describe()} ({p["solution"] % n + 1}/{n})']
        if p['rings']: bits.append(f'rings {p["rings"]}' + ('' if sol.info.get('rings') == p['rings'] else ' (needs an even boundary of 8+ edges, no concave corner)'))
        if p['flow']: bits.append(f'flow {p["flow"]:+d}')
        if p['smooth']: bits.append(f'smoothing {p["smooth"]}')
        if not sol.valid: bits.append('INVALID: ' + '; '.join(sol.problems))
        return keys + '\t' + ' | '.join(bits)

    def ps_status_text(self):
        pin = self.ps_input
        if pin is None: return 'Select boundary edges, a corner vertex or an n-gon'
        if self.ps_message: return self.ps_message
        sol = self.ps_current()
        if sol is None: return ''
        n = len(self.ps_solutions)
        txt = f'{patch_solver.classify(pin)} | solution {self.ps_params["solution"] % n + 1}/{n}: {sol.describe()}'
        if not sol.valid: txt += ' | INVALID: ' + '; '.join(sol.problems)
        return txt

    def ps_adjust_count(self, d):
        pin = self.ps_input
        if pin is None: return
        if pin.kind == 'OPEN':
            self.var_steps = self.ps_params['steps'] + d
        elif pin.kind in ('HOLES', 'REPLACE'):
            # a hole's boundary is fixed (the surrounding density): density is the rings along it
            self.ps_params['solution'] = 0
            self.var_rings = self.ps_params['rings'] + d
        else:
            cur = self.ps_params['segments']
            if cur == 0:
                sol = self.ps_current()
                segs = (sol.info.get('segments') if sol else 0) or 1
                cur = segs[0] - 1 if isinstance(segs, list) else segs
            self.var_segments = max(1, cur + d)

    def next_solution(self, d=1): self.var_solution = (self.ps_params['solution'] + d) % max(1, len(self.ps_solutions))
    def next_offset(self, d=1): self.var_offset = self.ps_params['offset'] + d

    def toggle_interpolation(self):
        self.ps_params['interpolation'] = 'LINEAR' if self.ps_params['interpolation'] == 'COONS' else 'COONS'
        self._ps_solve()

    def reset_corners(self):
        self.corners = {}
        self.update()

    @RQTool.dirty_when_done
    def fill_patch(self):
        '''Commit the previewed solution (only a valid one), as one undo step.'''
        rf = self.rfcontext
        sol = self.ps_current()
        if sol is None or not sol.valid:
            if hasattr(rf, 'show_overlay'):
                rf.show_overlay('error', 'Patch: ' + (('invalid solution: ' + '; '.join(sol.problems)) if sol else (self.ps_message or 'nothing to fill')),
                                rf.ERROR_MESSAGE_DURATION)
            return
        to_world, to_local, project, axes, th = self._ps_space()
        rf.undo_push('patch')
        try:
            new = patch_solver.commit(rf.rftarget.bme, sol, self.ps_input, to_local=to_local)
        except mesh_ops.MeshOpError as e:
            rf.undo_cancel()
            if hasattr(rf, 'show_overlay'): rf.show_overlay('error', f'Patch: {e}', rf.ERROR_MESSAGE_DURATION)
            return
        problems = topology_check.check(rf.rftarget.bme, new, to_world=to_world, mirror_axes=axes, mirror_threshold=th)
        if problems:
            rf.undo_cancel()
            if hasattr(rf, 'show_overlay'): rf.show_overlay('error', f'Patch: not created: {problems[0]}', rf.ERROR_MESSAGE_DURATION)
            return
        rf.deselect_all()
        outer = patch_solver.patch_border(new)
        if outer:       # the patch's outer edges only (faces stay unselected); none -> nothing selected
            rf.select([rf.rftarget._wrap_bmedge(e) for e in outer], supparts=False, only=False)
        self.corners = {}
        self.ps_params.update(solution=0, offset=0, twist=0)
        self.ps_input = self.ps_input_key = None
        self.ps_solutions = []
        self.update()
        # no preview (ghost topology) on the selection the commit left, until the selection changes
        self._ps_quiet = self._ps_sel_key()
        self.ps_solutions, self.ps_message = [], ''

    @RQTool.dirty_when_done
    def autofill(self):
        '''AutoFill: the Patch Solver's best valid solution for the selection, committed directly.'''
        self.ps_params['solution'] = 0
        self.ps_input_key = None
        self._ps_analyse()
        self._ps_solve()
        self.fill_patch()

    def draw_solution(self, sol, alpha=0.2):
        self.rfcontext.draw_patch_preview(sol.preview(), fill_alpha=alpha)

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate('main')
    def draw_postpixel(self):
        P2 = self.rfcontext.Point_to_Point2D
        self.rfcontext.drawing.set_font_size(12)
        gpustate.blend('ALPHA')
        CC_DRAW.stipple(pattern=[4, 4])
        CC_DRAW.line_width(2)
        sol = self.ps_current()
        if sol is not None: self.draw_solution(sol)
        CC_DRAW.stipple()
        self.draw_corner_handles()

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate({'corner drag', 'pole drag'})
    def draw_corner_drag(self):
        gpustate.blend('ALPHA')
        CC_DRAW.stipple(pattern=[4, 4])
        CC_DRAW.line_width(2)
        sol = self.ps_current()
        if sol is not None: self.draw_solution(sol)
        CC_DRAW.stipple()
        self.draw_corner_handles()

    def draw_corner_handles(self):
        '''Corner handles (drag along the boundary; Ctrl Shift click toggles, Esc resets): large dots,
        yellow, hovered brighter, the dragged one green. The first side of the fill (its flow) is
        marked so a flow rotation (Ctrl Alt Wheel) is visible.'''
        pin = self.ps_input
        if pin is None or not pin.boundaries: return
        d = self.rfcontext.drawing
        P2 = self.rfcontext.Point_to_Point2D
        hot = getattr(self, '_ps_hot_corner', None)
        drag = getattr(self, '_ps_drag', None) if self._fsm.state == 'corner drag' else None
        flow = self.ps_params['flow']
        for b in pin.boundaries:
            m = len(b.pos)
            if b.closed and len(b.corners) >= 2 and pin.kind in ('HOLES', 'REPLACE'):
                cs = sorted((c + flow) % m for c in b.corners)
                i0, i1 = cs[0], cs[1]
                k, side = i0, []
                while True:
                    p = P2(Point(b.pos[k]))
                    if p is not None: side.append(p)
                    if k == i1: break
                    k = (k + 1) % m
                if len(side) > 1: d.draw2D_linestrip(side, (0.3, 0.9, 1.0, 0.8), width=4)
            for i in b.corners:
                p = P2(Point(b.pos[i]))
                if p is None: continue
                is_hot = hot is not None and hot[0] is b and hot[1] == i
                is_drag = drag is not None and drag['b'] is b and drag['i'] == i
                color = (0.3, 1.0, 0.45, 1.0) if is_drag else ((1.0, 1.0, 0.45, 1.0) if is_hot else (1.0, 0.85, 0.1, 1.0))
                d.draw2D_point(p, color, radius=CORNER_HOT if (is_hot or is_drag) else CORNER_DOT, border=2.5, borderColor=(0, 0, 0, 0.9))
        state = self._fsm.state
        hot_pole = getattr(self, '_ps_hot_pole', None) if state == 'main' else None
        for k, w in enumerate(self.ps_pole_points()):
            p = P2(Point(w))
            if p is None: continue
            big = state == 'pole drag' or k == hot_pole
            d.draw2D_point(p, (1.0, 0.3, 1.0, 1.0), radius=POLE_HOT if big else POLE_DOT, border=2.5, borderColor=(0, 0, 0, 0.9))

    def _clear_shapes(self):
        self.shapes = {'corners': []}
        self.previz = []

    def _recompute(self):
        '''(RF3 entry point) analysis when the selection changed, then solutions; nothing is created.'''
        self._clear_shapes()
        self.corners = {v: c for (v, c) in self.corners.items() if v.is_valid and v.select}
        self._ps_analyse()
        self._ps_solve()
        pin = self.ps_input
        if pin is not None:
            self.shapes['corners'] = [b.verts[i] for b in pin.boundaries for i in b.corners]
