'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson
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


PEN_CLOSE_PX = 10      # a pen click this close to the first point closes the curve
RING_INNER = 0.63     # inner / outer radius of the filled ring (the Relax brush at its default falloff)


class RQWidget_BrushStroke_Factory:
    '''
    This is a class factory.  It is needed, because the FSM is shared across instances.
    RFTools might need to share RFWidgets that are independent of each other.
    '''

    @staticmethod
    def create(action_name, radius, outer_border_color=Color((0,0,0,0.5)), outer_color=Color((1,1,1,1)), inner_color=Color((1,1,1,0.5)), below_alpha=Color((1,1,1,0.25)), fill_color=None, pen=None):
        '''pen: a callable; while it returns True the widget is a pen (Illustrator style) instead of a brush.'''
        class RQWidget_BrushStroke(RQWidget):
            rfw_name = 'Brush Stroke'
            rfw_cursor = 'CROSSHAIR'
            idle_states = {'main', 'pen'}     # (between pen clicks the tool is idle: navigation, hover)

            @RQWidget.on_init
            def init(self):
                self.action_name = action_name
                self.stroke2D = []
                self.stroke3D = None             # set (world points on the source) while a pen curve is built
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
                # pen anchors: [point, out handle] in world space on the source (they follow view changes);
                # the in handle mirrors the out handle, a corner has out == point
                self.pen_pts = []

            @FSM.on_state('main', 'enter')
            def modal_main_enter(self):
                self.rfw_cursor = 'CROSSHAIR'
                tag_redraw_all('BrushStroke main_enter')

            @FSM.on_state('main')
            def modal_main(self):
                self.update_mouse()

                if self.actions.pressed('insert'):
                    if self.pen_on():
                        return 'pen drag' if self._pen_add() == 'added' else None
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

            ###################
            # pen: Ctrl click places a corner, Ctrl drag pulls out the handles of a smooth point; then
            # click / drag the next points (Ctrl or not), click the first point to close, Enter / Space
            # builds the strip from the curve, Backspace removes the last point, Esc drops the curve

            def pen_on(self):
                return pen is not None and bool(pen())

            def _pen_add(self):
                p,_,_,_ = self.rfcontext.raycast_sources_mouse()
                if not p: return None                      # (the strip lies on the source: off it, no point)
                if len(self.pen_pts) >= 2 and self._pen_near_first(): return 'close'
                self.pen_pts.append([p, Point(p)])
                tag_redraw_all('BrushStroke pen point')
                return 'added'

            def _pen_near_first(self):
                p0 = self.rfcontext.Point_to_Point2D(self.pen_pts[0][0]) if self.pen_pts else None
                m = self.actions.mouse
                return p0 is not None and m is not None and (m - p0).length <= PEN_CLOSE_PX

            def _pen_anchors2D(self):
                P2 = self.rfcontext.Point_to_Point2D
                out = []
                for p, h in self.pen_pts:
                    a, o = P2(p), P2(h)
                    if a is None or o is None: continue
                    a, o = Vector((a.x, a.y)), Vector((o.x, o.y))
                    out.append((a, 2 * a - o, o))                      # (point, in handle, out handle)
                return out

            def pen_path3D(self, *, closed=False):
                '''
                The curve in the model's space: the Bezier between the anchors and their handles in world
                space, each sample put on the nearest source surface. It does not depend on the view (a
                curve sampled on screen and cast from the camera bent with the perspective and jumped
                onto whatever was in front). Samples about 2 px apart on screen; cached per curve and view.
                '''
                if not self.pen_pts: return []
                P2 = self.rfcontext.Point_to_Point2D
                an = [(Vector(p), 2 * Vector(p) - Vector(h), Vector(h)) for p, h in self.pen_pts]   # (point, in, out)
                if closed and len(an) > 2: an = an + an[:1]
                scr = [P2(Point(q)) for a in an for q in a]
                key = (tuple(tuple(q) for a in an for q in a), tuple((round(s.x, 1), round(s.y, 1)) if s else None for s in scr))
                if getattr(self, '_pen3D_cache', (None,))[0] == key: return self._pen3D_cache[1]
                nearest = self.rfcontext.nearest_sources_Point
                out = [an[0][0]]
                for (p0, _, c0), (p1, c1, _) in zip(an, an[1:]):
                    s = [P2(Point(q)) for q in (p0, c0, c1, p1)]
                    L = sum((Vector(b) - Vector(a)).length for a, b in zip(s, s[1:])) if all(x is not None for x in s) else 400
                    n = max(2, min(2000, int(L / 2)))
                    for i in range(1, n + 1):
                        t = i / n; u = 1 - t
                        out.append(p0 * (u*u*u) + c0 * (3*u*u*t) + c1 * (3*u*t*t) + p1 * (t*t*t))
                pts = []
                for q in out:
                    hit = nearest(Point(q))[0]
                    pts.append(Point(hit) if hit is not None else Point(q))
                self._pen3D_cache = (key, pts)
                return pts

            def _pen_tail2D(self):
                '''The dashed preview from the last point to the mouse (screen space), without its start.'''
                an = self._pen_anchors2D()
                if not an or self.actions.mouse is None: return []
                p0, _, c0 = an[-1]
                m = Vector((self.actions.mouse.x, self.actions.mouse.y))
                n = max(2, int(((c0 - p0).length + (m - c0).length) / 4))
                return [Point2D(p0 * ((1-t)**3) + c0 * (3*(1-t)**2*t) + m * (3*(1-t)*t*t + t**3)) for t in (i / n for i in range(1, n + 1))]

            def pen_path2D(self, *, closed=False, to_mouse=False):
                '''The curve (pen_path3D) on screen; to_mouse: with the segment to the mouse.'''
                P2 = self.rfcontext.Point_to_Point2D
                pts = [xy for xy in (P2(p) for p in self.pen_path3D(closed=closed)) if xy is not None]
                if to_mouse and pts: pts += self._pen_tail2D()
                return pts

            def _pen_finish(self, closed=False):
                pts = self.pen_path3D(closed=closed)
                xys = self.pen_path2D(closed=closed)
                self.pen_pts = []
                if len(pts) >= 2 and len(xys) >= 2:
                    self.stroke2D, self.stroke3D = xys, pts     # (the tool builds from stroke3D)
                    try: self.callback_actions(self.action_name)
                    finally: self.stroke3D = None
                tag_redraw_all('BrushStroke pen finish')
                return 'main'

            def preview_stroke2D(self):
                '''The stroke as it would be built now (the tool's connection preview).'''
                st = self._fsm.state
                if st == 'stroking':
                    return list(self.stroke2D) + ([self.actions.mouse] if self.actions.mouse is not None else [])
                if st in {'pen', 'pen drag'}: return self.pen_path2D(to_mouse=(st == 'pen'))
                return []

            @FSM.on_state('pen drag')
            def modal_pen_drag(self):
                p, _ = self.pen_pts[-1]
                a, m = self.rfcontext.Point_to_Point2D(p), self.actions.mouse
                d = self.rfcontext.Point_to_depth(p)
                if a is not None and m is not None and d and (m - a).length > 3:
                    self.pen_pts[-1][1] = Point(self.rfcontext.Point2D_to_Point(m, d))   # (the handle at the point's depth)
                else:
                    self.pen_pts[-1][1] = Point(p)
                tag_redraw_all('BrushStroke pen drag')
                if self.actions.pressed('cancel'):
                    self.pen_pts = []
                    return 'main'
                if self.actions.released(['insert', 'quick insert'], ignoremods=True):
                    return 'pen'

            @FSM.on_state('pen')
            def modal_pen(self):
                self.update_mouse()
                tag_redraw_all('BrushStroke pen')
                if not self.pen_pts: return 'main'
                if self.actions.pressed(['insert', 'quick insert']):
                    r = self._pen_add()
                    if r == 'close': return self._pen_finish(closed=True)
                    return 'pen drag' if r == 'added' else None
                if self.actions.pressed(['confirm', 'confirm quick'], ignoremouse=True):
                    return self._pen_finish()
                if self.actions.pressed('delete'):
                    self.pen_pts.pop()
                    self.rfcontext.consumed_by_state = True     # (the key did something: not passed on to Blender)
                    return None if self.pen_pts else 'main'
                if self.actions.pressed('cancel'):
                    self.pen_pts = []
                    return 'main'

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
                if not self.hit or self.pen_on(): return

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
                if self.hit or self.actions.mouse is None or self.pen_on(): return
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
            @FSM.onlyinstate({'pen', 'pen drag'})
            def draw_pen(self):
                gpustate.blend('ALPHA')
                D = Globals.drawing
                placed = self.pen_path2D()
                if len(placed) >= 2: D.draw2D_linestrip(placed, themes['stroke'], width=2)
                an = self._pen_anchors2D()
                if not an: return
                if self._fsm.state == 'pen' and self.actions.mouse is not None and placed:
                    tail = [placed[-1]] + self._pen_tail2D()
                    if len(tail) >= 2: D.draw2D_linestrip(tail, themes['stroke'], width=1, stipple=[5, 5])
                a, i, o = an[-1]                             # (the last point's handles)
                if (o - a).length > 1:
                    D.draw2D_line(Point2D(i), Point2D(o), (1, 1, 1, 0.7), width=1)
                    D.draw2D_points([Point2D(i), Point2D(o)], (1, 1, 1, 1), radius=3)
                D.draw2D_points([Point2D(x[0]) for x in an], (1, 1, 1, 1), radius=4, border=1, borderColor=(0, 0, 0, 0.8))
                if self._fsm.state == 'pen' and len(an) > 2 and self._pen_near_first():
                    D.draw2D_point(Point2D(an[0][0]), (0.3, 1.0, 0.5, 0.3), radius=PEN_CLOSE_PX, border=2, borderColor=(0.3, 1.0, 0.5, 1.0))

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
