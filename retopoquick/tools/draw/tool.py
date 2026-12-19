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


from mathutils.geometry import intersect_line_line_2d as intersect2d_segment_segment

from ...core.tool import RQTool
from ...widgets.default import RQWidget_Default_Factory
from ...widgets.hidden  import RQWidget_Hidden_Factory

from ...lib import gpustate
from ...lib.maths import Point, Point2D, Vec2D
from ...lib.fsm import FSM
from ...lib.blender import tag_redraw_all
from ...lib.boundvar import BoundBool, BoundFloat, BoundString


from .insert import Draw_Insert
from ...core.loopcut import Draw_LoopCut, LC_STATUSBAR
from ...geometry import draw_ops as polypen_ops
from ...geometry import selection as selection_ops


from ...config.options import options, themes
from ...config import identity


class DrawTool(RQTool, Draw_Insert, Draw_LoopCut):
    name        = 'PolyPen'
    label       = identity.tool_label(name)          # display name (the internal `name` is kept)
    description = identity.tool_description(name)
    help        = 'polypen.md'
    shortcut    = 'polypen tool'
    statusbar   = '{{insert}} Insert (hold for preview)\t{{draw loop cut}} Edge loop\t{{draw cut}} Cut\t{{action}} Drag selection\t{{grab}} Move selection'
    statusbar_states = {
        'previs insert': lambda tool: '{{insert}} Insert (mode: ' + options['polypen insert mode'] + ')\tRelease the modifier to stop',
        **LC_STATUSBAR,
    }

    RQWidget_Default   = RQWidget_Default_Factory.create()
    RQWidget_Crosshair = RQWidget_Default_Factory.create(cursor='CROSSHAIR')
    RQWidget_Move      = RQWidget_Default_Factory.create(cursor='HAND')
    RQWidget_Knife     = RQWidget_Default_Factory.create(cursor='KNIFE')
    RQWidget_Hidden    = RQWidget_Hidden_Factory.create()

    @RQTool.on_init
    def init(self):
        self.rfwidgets = {
            'default': self.RQWidget_Default(self),
            'insert':  self.RQWidget_Crosshair(self),
            'hover':   self.RQWidget_Move(self),
            'knife':   self.RQWidget_Knife(self),
            'hidden':  self.RQWidget_Hidden(self),
        }
        self.rfwidget = None
        self.next_state = 'unset'
        self.nearest_vert, self.nearest_edge, self.nearest_face, self.nearest_geom = None, None, None, None
        self.vis_verts, self.vis_edges, self.vis_faces = [], [], []
        self.update_selection()
        self._var_merge_dist  = BoundFloat( '''options['polypen merge dist'] ''')
        self._var_automerge   = BoundBool(  '''options['polypen automerge']  ''')
        self._var_insert_mode = BoundString('''options['polypen insert mode']''')

    def _fsm_in_main(self):
        # needed so main actions using Ctrl (ex: undo, redo, save) can still work
        return self._fsm.state in {'main', 'previs insert', 'loop cut'}

    def update_insert_mode(self):
        self.rfcontext.update_ui()          # (the insert mode is shown in Properties > Tool > RetopoQuick)


    @RQTool.on_reset
    @RQTool.on_target_change
    @FSM.onlyinstate('main')
    def update_selection(self):
        self.sel_verts, self.sel_edges, self.sel_faces = self.rfcontext.get_selected_geom()

    @RQTool.on_events('reset', 'target change', 'view change', 'mouse move')
    @RQTool.not_while_navigating
    @FSM.onlyinstate('main')
    def update_nearest(self):
        self.nearest_vert,_ = self.rfcontext.accel_nearest2D_vert(max_dist=options['polypen merge dist'], selected_only=True)
        self.nearest_edge,_ = self.rfcontext.accel_nearest2D_edge(max_dist=options['polypen merge dist'], selected_only=True)
        self.nearest_face,_ = self.rfcontext.accel_nearest2D_face(max_dist=options['polypen merge dist'], selected_only=True)
        self.nearest_geom = self.nearest_vert or self.nearest_edge or self.nearest_face

    @FSM.on_state('main', 'enter')
    def main_enter(self):
        self.update_selection()
        self.update_nearest()

    @FSM.on_state('main')
    def main(self):
        if self.actions.using_onlymods('insert'):
            return 'previs insert'
        # K: Cut (the former Cut tool) until Esc / Enter / K; Alt click stays Blender's loop select
        if self.actions.pressed('draw cut'):
            knife = next((t for t in self.rfcontext.rftools if t.name == 'Knife'), None)
            if knife is not None:
                knife.from_draw = True
                self.rfcontext.quick_select_rftool(knife)
                return
        # Ctrl R over a quad strip: edge loop cut (the former Loops tool); elsewhere Blender's own Ctrl R
        if self.actions.pressed('draw loop cut') and self.lc_compute():
            return 'loop cut'

        if self.nearest_geom and self.nearest_geom.select:
            self.set_widget('hover')
        else:
            self.set_widget('default')

        if self.handle_inactive_passthrough(): return

        if self.actions.pressed('pie menu alt0'):
            def callback(option):
                if not option: return
                options['polypen insert mode'] = option
                self.update_insert_mode()
            self.rfcontext.show_pie_menu([
                'Tri/Quad',
                'Quad-Only',
                'Tri-Only',
                'Edge-Only',
                'Vertex-Only',
            ], callback, highlighted=options['polypen insert mode'])
            return

        if options['polypen tweak loops'] and self.actions.pressed('action', unpress=False):
            # Tweak Loops: dragging an edge selects its edge loop and slides it
            bme,_ = self.rfcontext.accel_nearest2D_edge(max_dist=options['select dist'])
            bmv,_ = self.rfcontext.accel_nearest2D_vert(max_dist=options['select dist'])
            if bme and not bmv:
                self.actions.unpress()
                loop, _ = selection_ops.edge_loop(bme)
                if loop:
                    self.rfcontext.undo_push('tweak loop')
                    self.rfcontext.select([self.rfcontext.rftarget._wrap_bmedge(e) for e in loop])
                    self.loop_slide = self._prep_loop_slide(loop)
                    if self.loop_slide: return 'loop slide'
                    self.rfcontext.undo_cancel()

        if self.nearest_geom and self.nearest_geom.select and self.actions.pressed('action'):
            self.rfcontext.undo_push('grab')
            self.prep_move(
                action_confirm=lambda: self.actions.released('action', ignoremods=True),
            )
            return 'move after select'

        if self.rfcontext.get_selected_verts() and self.actions.pressed('grab'):
            # (nothing selected: G is not used here and goes on to Blender)
            self.rfcontext.undo_push('move grabbed')
            self.prep_move(
                action_confirm=lambda: self.actions.pressed({'confirm', 'confirm drag'}),
            )
            return 'move'

        if self.actions.pressed({'select path add'}):
            return self.rfcontext.select_path(
                {'edge', 'face'},
                kwargs_select={'supparts': False},
            )

        if self.actions.pressed({'select paint', 'select paint add'}, unpress=False):
            sel_only = self.actions.pressed('select paint')
            self.actions.unpress()
            return self.rfcontext.setup_smart_selection_painting(
                {'vert','edge','face'},
                use_select_tool=True,
                selecting=not sel_only,
                deselect_all=sel_only,
                kwargs_select={'supparts': False},
                kwargs_deselect={'subparts': False},
            )

        if self.actions.pressed({'select single', 'select single add'}, unpress=False):
            sel_only = self.actions.pressed('select single')
            self.actions.unpress()
            bmv,_ = self.rfcontext.accel_nearest2D_vert(max_dist=options['select dist'])
            bme,_ = self.rfcontext.accel_nearest2D_edge(max_dist=options['select dist'])
            bmf,_ = self.rfcontext.accel_nearest2D_face(max_dist=options['select dist'])
            sel = bmv or bme or bmf
            if not sel_only and not sel: return
            self.rfcontext.undo_push('select')
            if sel_only: self.rfcontext.deselect_all()
            if not sel: return
            if sel.select: self.rfcontext.deselect(sel, subparts=False)
            else:          self.rfcontext.select(sel, supparts=False, only=sel_only)
            return


    @FSM.on_state('move after select')
    def modal_move_after_select(self):
        if self.actions.released('action'):
            return 'main'

        if (self.actions.mouse - self.mousedown).length >= self.rfcontext.drawing.scale(options['move dist']):
            self.rfcontext.undo_push('move after select')
            return 'move'

    def _prep_loop_slide(self, loop):
        rails = polypen_ops.loop_rails(loop)
        if not rails: return None
        P2D, l2w = self.rfcontext.Point_to_Point2D, self.rfcontext.rftarget.xform.l2w_point
        # screen direction of side b: average over the loop
        acc = Vec2D((0, 0)); n = 0
        for v, (a, b) in rails.items():
            if b is None: continue
            p, q = P2D(l2w(v.co)), P2D(l2w(b.co))
            if p and q: acc += (q - p); n += 1
        if n == 0 or acc.length == 0: return None
        return {
            'rails': rails,
            'origin': {v: v.co.copy() for v in rails},
            'dir': acc / n,
            'mousedown': self.actions.mouse,
        }

    @FSM.on_state('loop slide', 'enter')
    def loop_slide_enter(self):
        self._loop_timer = self.start_timer(120.0)
        self.rfcontext.set_accel_defer(True)

    @FSM.on_state('loop slide')
    def loop_slide_main(self):
        if self.actions.released('action', ignoremods=True) or self.actions.pressed('confirm'):
            return 'main'
        if self.actions.pressed('cancel'):
            self.rfcontext.undo_cancel()
            return 'main'
        ls = self.loop_slide
        d = ls['dir']
        t = (self.actions.mouse - ls['mousedown']).dot(d) / d.length_squared
        polypen_ops.slide_loop(ls['rails'], ls['origin'], max(-1.0, min(1.0, t)))
        self.rfcontext.dirty()
        tag_redraw_all('polypen loop slide')

    @FSM.on_state('loop slide', 'exit')
    def loop_slide_exit(self):
        self._loop_timer.done()
        self.rfcontext.set_accel_defer(False)
        self.loop_slide = None

    def prep_move(self, *, bmverts=None, action_confirm=None, action_cancel=None, defer_recomputing=True):
        Point_to_Point2D = self.rfcontext.Point_to_Point2D
        self.bmverts = [bmv for bmv in bmverts if bmv and bmv.is_valid] if bmverts is not None else self.rfcontext.get_selected_verts()
        self.bmverts_xys = [
            (bmv, xy)
            for bmv in self.bmverts
            if bmv and bmv.is_valid and (xy := Point_to_Point2D(bmv.co)) is not None
        ]
        self.move_actions = {
            'confirm': action_confirm or (lambda: self.actions.pressed('confirm')),
            'cancel':  action_cancel  or (lambda: self.actions.pressed('cancel')),
        }
        self.mousedown = self.actions.mouse
        self.last_delta = None
        self.defer_recomputing = defer_recomputing
        self.move_constrain = None          # (co0, co1): keep the moved vertex on this segment
        self.move_extrude = None            # (frame, place, verts): constant-width extrusion follows the mouse

    @FSM.on_state('move', 'enter')
    def move_enter(self):
        self.move_vis_accel = self.rfcontext.get_accel_visible(selected_only=False)
        # if not self.move_done_released and options['hide cursor on tweak']: self.set_widget('hidden')
        if options['hide cursor on tweak']: self.set_widget('hidden')
        self.rfcontext.split_target_visualization_selected()
        self.rfcontext.fast_update_timer.start()
        self.rfcontext.set_accel_defer(True)
        self.last_delta = None

    @FSM.on_state('move')
    def modal_move(self):
        if self.move_actions['confirm']():
            self.defer_recomputing = False
            if options['polypen automerge']:
                self.rfcontext.merge_verts_by_dist(self.bmverts, options['polypen merge dist'])
            return 'main'

        if self.move_actions['cancel']():
            self.defer_recomputing = False
            self.rfcontext.undo_cancel()
            return 'main'

    @RQTool.on_mouse_move
    @RQTool.once_per_frame
    @FSM.onlyinstate('move')
    def modal_move_update(self):
        delta = Vec2D(self.actions.mouse - self.mousedown)
        if delta == self.last_delta: return
        self.last_delta = delta
        set2D_vert = self.rfcontext.set2D_vert

        if getattr(self, "move_extrude", None):
            frame, place, verts = self.move_extrude
            hit = self.rfcontext.raycast_sources_mouse()[0]
            if hit is not None:
                w = self._pp_extrude_width(frame, hit)
                for i, v in enumerate(verts):
                    if v.is_valid: v.co = place(i, w)
                self.rfcontext.update_verts_faces(self.bmverts)
                self.rfcontext.dirty()
                tag_redraw_all('polypen extrude')
            return

        for bmv,xy in self.bmverts_xys:
            if not xy: continue
            dist = options['polypen merge dist'] if options['polypen automerge'] else None
            set2D_vert(bmv, self.rfcontext.automerge_snap(bmv, xy + delta, self.move_vis_accel, dist))
            if self.move_constrain:
                # Knife Constrain: the vertex slides along the edge it was inserted on
                a, b = self.move_constrain
                rv = bmv.bmelem if hasattr(bmv, 'bmelem') else bmv
                ab = b - a
                t = 0.0 if ab.length_squared == 0 else max(0.02, min(0.98, (rv.co - a).dot(ab) / ab.length_squared))
                rv.co = a + ab * t

        self.rfcontext.update_verts_faces(self.bmverts)
        self.rfcontext.dirty()
        tag_redraw_all('polypen mouse move')

    @FSM.on_state('move', 'exit')
    def move_exit(self):
        self.rfcontext.fast_update_timer.stop()
        self.rfcontext.set_accel_defer(False)
        self.rfcontext.clear_split_target_visualization()



