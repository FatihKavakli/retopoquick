'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson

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
import random
from mathutils import Matrix, Vector

from ..core.widget import RQWidget

from ..lib.fsm import FSM
from ..lib.globals import Globals
from ..lib import gpustate
from ..lib.blender import tag_redraw_all
from ..lib.drawing import DrawCallbacks
from ..lib.boundvar import BoundBool, BoundInt, BoundFloat
from ..lib.maths import Vec, Point, Point2D, Direction, Color, Vec2D
from ..config.options import themes


RING_INNER = 0.63     # inner / outer radius of the filled ring (the Relax brush at its default falloff)


class RQWidget_BrushStroke_Factory:
    '''
    This is a class factory.  It is needed, because the FSM is shared across instances.
    RFTools might need to share RFWidgets that are independent of each other.
    '''

    @staticmethod
    def create(action_name, radius, outer_border_color=Color((0,0,0,0.5)), outer_color=Color((1,1,1,1)), inner_color=Color((1,1,1,0.5)), below_alpha=Color((1,1,1,0.25)), fill_color=None):
        class RQWidget_BrushStroke(RQWidget):
            rfw_name = 'Brush Stroke'
            rfw_cursor = 'CROSSHAIR'

            @RQWidget.on_init
            def init(self):
                self.action_name = action_name
                self.stroke2D = []
                self.tightness = 0.95
                self.redraw_on_mouse = True
                self.sizing_pos = None
                self.outer_border_color = outer_border_color
                self.outer_color = outer_color
                self.inner_color = inner_color
                self.color_mult_below = below_alpha
                self.last_mouse = None
                self.last_view = None
                self.hit = False
                self.hit_scale = 1.0
                self.inner_radius = 10.0
                self.fill_color = fill_color     # set: drawn as a filled ring, like the Relax / Sculpt brushes

            @FSM.on_state('main', 'enter')
            def modal_main_enter(self):
                self.rfw_cursor = 'CROSSHAIR'
                tag_redraw_all('BrushStroke main_enter')

            @FSM.on_state('main')
            def modal_main(self):
                self.update_mouse()

                if self.actions.pressed('insert'):
                    return 'stroking'

                if self.rfcontext.actions.pressed('brush radius increase'):
                    self.radius += 10
                    tag_redraw_all('BrushStroke increase radius')
                    return
                if self.rfcontext.actions.pressed('brush radius decrease'):
                    self.radius -= 10
                    tag_redraw_all('BrushStroke decrease radius')
                    return

                if self.actions.pressed('brush radius'):
                    return 'brush sizing'

            def inactive_passthrough(self):
                if self.actions.pressed('brush radius'):
                    self._fsm.force_set_state('brush sizing')
                    return True

            @FSM.on_state('stroking', 'enter')
            def modal_line_enter(self):
                xy = self.actions.mouse
                p,n,_,_ = self.rfcontext.raycast_sources_mouse()
                if p: xy = self.rfcontext.Point_to_Point2D(p)
                self.stroke2D = [xy]
                tag_redraw_all('BrushStroke line_enter')

            @FSM.on_state('stroking')
            def modal_line(self):
                self.update_mouse()

                if self.actions.released('insert', ignoreshift=True):      # Shift may be added mid-stroke (Strokes: precise circle)
                    # TODO: tessellate the last steps?
                    xy = self.actions.mouse
                    p,n,_,_ = self.rfcontext.raycast_sources_mouse()
                    if p: xy = self.rfcontext.Point_to_Point2D(p)
                    self.stroke2D.append(xy)
                    self.callback_actions(self.action_name)
                    return 'main'

                if self.actions.pressed('cancel'):
                    self.stroke2D = []
                    self.actions.unuse('insert', ignoremods=True, ignoremulti=True)
                    return 'main'

                xy = self.actions.mouse
                p,n,_,_ = self.rfcontext.raycast_sources_mouse()
                if p: xy = self.rfcontext.Point_to_Point2D(p)
                lpos, cpos = self.stroke2D[-1], xy
                npos = lpos + (cpos - lpos) * (1 - self.tightness)
                self.stroke2D.append(npos)
                tag_redraw_all('BrushStroke line')
                self.callback_actioning(self.action_name)

            @FSM.on_state('stroking', 'exit')
            def modal_line_exit(self):
                tag_redraw_all('BrushStroke line_exit')

            @FSM.on_state('brush sizing', 'enter')
            def modal_brush_sizing_enter(self):
                if self.actions.mouse.x > self.actions.size.x / 2:
                    self.sizing_pos = self.actions.mouse - Vec2D((self.radius, 0))
                else:
                    self.sizing_pos = self.actions.mouse + Vec2D((self.radius, 0))
                self.rfw_cursor = 'MOVE_X'
                tag_redraw_all('BrushStroke brush_sizing_enter')

            @FSM.on_state('brush sizing')
            def modal_brush_sizing(self):
                if self.actions.pressed('confirm'):
                    self.radius = (self.sizing_pos - self.actions.mouse).length
                    return 'main'
                if self.actions.pressed('cancel'):
                    return 'main'


            ###################
            # radius

            @property
            def radius(self):
                return radius.get()
            @radius.setter
            def radius(self, v):
                radius.set(max(1, float(v)))

            def get_radius_boundvar(self):
                return radius


            ###################
            # draw functions

            @DrawCallbacks.on_draw('post3d')
            @FSM.onlyinstate({'main','stroking'})
            def draw_brush(self):
                if not self.hit: return

                p, n = self.hit_p, self.hit_n
                ro = self.radius * self.hit_scale
                rh = self.inner_radius * self.hit_scale # ro * 0.5
                co, ci, cb = self.outer_color, self.inner_color, self.outer_border_color

                gpustate.depth_mask(False)

                fwd = Direction(self.rfcontext.Vec_forward()) * (self.hit_depth * 0.0005)

                if self.fill_color is not None:
                    ri = ro * RING_INNER
                    rm, w2 = (ro + ri) / 2.0, 2 * self.hit_scale
                    # below the surface (dimmed), then above
                    for test, m in (('GREATER', self.color_mult_below), ('LESS_EQUAL', Color((1,1,1,1)))):
                        gpustate.depth_test(test)
                        Globals.drawing.draw3D_circle(p - fwd * 1.0, rm, self.fill_color * m, n=n, width=ro - ri)
                        Globals.drawing.draw3D_circle(p - fwd * 2.0, ro, co * m, n=n, width=w2)
                        Globals.drawing.draw3D_circle(p - fwd * 2.0, ri, ci * m, n=n, width=w2)
                    gpustate.depth_test('LESS_EQUAL')
                    gpustate.depth_mask(True)
                    return

                # draw below
                gpustate.depth_test('GREATER_EQUAL')
                Globals.drawing.draw3D_circle(p - fwd * 1.0, ro, cb * self.color_mult_below, n=n, width=8*self.hit_scale)
                Globals.drawing.draw3D_circle(p - fwd * 2.0, ro, co * self.color_mult_below, n=n, width=2*self.hit_scale)
                Globals.drawing.draw3D_circle(p - fwd * 2.0, rh, ci * self.color_mult_below, n=n, width=2*self.hit_scale)

                # draw above
                gpustate.depth_test('LESS_EQUAL')
                Globals.drawing.draw3D_circle(p - fwd * 1.0, ro, cb, n=n, width=8*self.hit_scale)
                Globals.drawing.draw3D_circle(p - fwd * 2.0, ro, co, n=n, width=2*self.hit_scale)
                Globals.drawing.draw3D_circle(p - fwd * 2.0, rh, ci, n=n, width=2*self.hit_scale)

                # reset
                gpustate.depth_test('LESS_EQUAL')
                gpustate.depth_mask(True)

            @DrawCallbacks.on_draw('post2d')
            @FSM.onlyinstate({'main','stroking'})
            def draw_brush_offsurface(self):
                # off the source the 3D brush has nothing to lie on: drawn in screen space instead
                if self.hit or self.actions.mouse is None: return
                gpustate.blend('ALPHA')
                self._draw_2D(self.actions.mouse, self.radius)

            @DrawCallbacks.on_draw('post2d')
            @FSM.onlyinstate('stroking')
            def draw_line(self):
                # draw brush strokes (screen space)
                #cr,cg,cb,ca = self.line_color
                gpustate.blend('ALPHA')
                # the stored stroke is smoothed (tightness) and lags the mouse: the drawn line always ends
                # at the real cursor, so the feedback shows where the input actually is
                pts = list(self.stroke2D)
                if pts and self.actions.mouse is not None: pts.append(self.actions.mouse)
                Globals.drawing.draw2D_linestrip(pts, themes['stroke'], width=2, stipple=[5, 5])

            @DrawCallbacks.on_draw('post2d')
            @FSM.onlyinstate('brush sizing')
            def draw_brush_sizing(self):
                gpustate.blend('ALPHA')
                self._draw_2D(self.sizing_pos, (self.sizing_pos - self.actions.mouse).length)

            def _draw_2D(self, xy, r):
                if self.fill_color is not None:
                    ri = r * RING_INNER
                    Globals.drawing.draw2D_circle(xy, (r + ri) / 2, self.fill_color, width=r - ri)
                    Globals.drawing.draw2D_circle(xy, r,  self.outer_color, width=2)
                    Globals.drawing.draw2D_circle(xy, ri, self.inner_color, width=1)
                    return
                Globals.drawing.draw2D_circle(xy, r, self.outer_border_color, width=7)
                Globals.drawing.draw2D_circle(xy, r, self.outer_color, width=1)
                Globals.drawing.draw2D_circle(xy, self.inner_radius, self.inner_color, width=1)

            ##################
            # mouse

            def update_mouse(self):
                recompute = False
                recompute |= (self.last_mouse != self.actions.mouse)
                recompute |= (self.last_view  != self.rfcontext.get_view_version())
                if not recompute: return
                self.last_mouse = self.actions.mouse
                self.last_view  = self.rfcontext.get_view_version()

                self.hit = False

                p,n,_,_ = self.rfcontext.raycast_sources_mouse()
                if not p: return
                depth = self.rfcontext.Point_to_depth(p)
                if not depth: return
                scale = self.rfcontext.size2D_to_size(1.0, depth)
                if scale is None: return

                self.hit = True
                self.hit_scale = scale
                self.hit_p = p
                self.hit_n = n
                self.hit_depth = depth

        return RQWidget_BrushStroke
