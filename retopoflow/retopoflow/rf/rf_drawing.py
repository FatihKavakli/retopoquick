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

import os
import bpy
import math
import time
import urllib

import gpu
from mathutils import Vector, Matrix
from gpu_extras.presets import draw_texture_2d

from ...addon_common.cookiecutter.cookiecutter import CookieCutter

from ...addon_common.common import gpustate
from ...addon_common.common.drawing import DrawCallbacks, CC_DRAW, CC_2D_POINTS, CC_2D_LINES, CC_2D_TRIANGLES
from ...addon_common.common.globals import Globals
from ...addon_common.common.profiler import profiler
from ...addon_common.common.debug import tprint
from ...addon_common.common.fsm import FSM
from ...addon_common.common.hasher import Hasher
from ...addon_common.common.maths import Point, Point2D, Vec2D, XForm, clamp
from ...addon_common.common.maths import matrix_normal, Direction
from ...addon_common.terminal.term_printer import sprint
from ...config.options import options, visualization, themes
from ...addon_common.common import draw_registry
from ..overlay import OverlayTheme, TransientOverlays, DrawMemo
from ..rfmesh import mirror_viz


class RetopoFlow_Drawing:
    def get_view_version(self):
        return Hasher(self.actions.r3d.view_matrix, self.actions.space.lens, self.actions.r3d.view_distance, self.actions.area.width, self.actions.area.height)

    def setup_drawing(self):
        def callback():
            Globals.drawing.update_dpi()
            source_opts = visualization.get_source_settings()
            target_opts = visualization.get_target_settings()
            self.rftarget_draw.replace_opts(target_opts)
            # self.document.body.dirty(cause='--> options changed', children=True)
            for d in self.rfsources_draw: d.replace_opts(source_opts)
            self.update_overlay_theme()
            self.mirror_viz_update()            # mirror display mode / effect changed
        options.add_callback(callback)
        self._draw_count = 0
        self.overlays = TransientOverlays()
        self._draw_memo = DrawMemo(max_entries=256)
        self._overlay_timer = None
        self._mirror_viz = mirror_viz.MirrorVizCache()
        self._mirror_batches = None
        self.update_overlay_theme()

    ##################################
    # mirror visualization (Edge / Face): geometry computed once, drawn as small batches

    def _mirror_viz_key(self):
        mode = options['symmetry view']
        mm = getattr(self.rftarget, 'mirror_mod', None)
        axes = tuple(a for a in mirror_viz.AXES if mm and getattr(mm, a))
        if mode not in {'Edge', 'Face'} or not axes: return None
        mx = lambda M: tuple(round(v, 6) for row in M for v in row)
        return (mode, axes, mx(self.rftarget.xform.mx_p),
                tuple((rfs.obj.name, mx(rfs.obj.matrix_world)) for rfs in self.rfsources),
                round(visualization.get_source_settings().get('normal offset', 0.0), 9))

    def mirror_viz_update(self):
        '''Rebuild the cached mirror geometry when mode, axes, sources or transforms changed (not in a draw callback).'''
        if not hasattr(self, '_mirror_viz') or not getattr(self, 'loading_done', False): return
        key = self._mirror_viz_key()
        if key is None:
            self._mirror_viz.clear(); self._mirror_batches = None
            return
        mode, axes = key[0], key[1]
        def compute():
            import numpy as np
            # source triangles are cached per source set / transforms (key[3]); switching display mode
            # or axes reuses them, and each (mode, axis) result is kept, so toggling back is free
            if getattr(self, '_mirror_src', (None,))[0] != key[3]:
                dg = bpy.context.evaluated_depsgraph_get()
                Vs, Ts, Ns, off = [], [], [], 0
                for rfs in self.rfsources:
                    eobj = rfs.obj.evaluated_get(dg)
                    me = eobj.to_mesh()
                    try:
                        V, T, N = mirror_viz.mesh_arrays(me, rfs.obj.matrix_world)
                    finally:
                        eobj.to_mesh_clear()
                    Vs.append(V); Ts.append(T + off); Ns.append(N); off += len(V)
                V = np.concatenate(Vs) if Vs else np.zeros((0, 3))
                T = np.concatenate(Ts) if Ts else np.zeros((0, 3), dtype=np.int64)
                N = np.concatenate(Ns) if Ns else np.zeros((0, 3))
                self._mirror_src = (key[3], V, T, N)
                self._mirror_parts = {}
            _, V, T, N = self._mirror_src
            origin = tuple(self.rftarget.xform.l2w_point(Point((0, 0, 0))))
            offset = key[4] * 2
            out = {}
            for a in axes:
                nrm = tuple(self.rftarget.xform.l2w_normal(Vector({'x': (1, 0, 0), 'y': (0, 1, 0), 'z': (0, 0, 1)}[a])))
                pk = (mode, a, key[2], offset)
                if pk not in self._mirror_parts:
                    if mode == 'Edge':
                        self._mirror_parts[pk] = mirror_viz.plane_segments(V, T, N, origin, nrm, offset=offset)
                    else:
                        self._mirror_parts[pk] = mirror_viz.side_triangles(V, T, N, origin, nrm, mirror_viz.MIRRORED_SIDE[a], offset=offset)
                out[a] = self._mirror_parts[pk]
            return {'mode': mode, 'axes': out}
        if self._mirror_viz.rebuild_if_needed(key, compute) or self._mirror_batches is None:
            self._mirror_batches = self._make_mirror_batches(self._mirror_viz.geometry)

    def _make_mirror_batches(self, geometry):
        if geometry is None or bpy.app.background: return None
        from gpu_extras.batch import batch_for_shader
        batches = {}
        if geometry['mode'] == 'Edge':
            shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
            for a, segs in geometry['axes'].items():
                if len(segs) == 0: continue
                batches[a] = (shader, batch_for_shader(shader, 'LINES', {'pos': segs.reshape(-1, 3).astype('float32')}))
        else:
            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            for a, tris in geometry['axes'].items():
                if len(tris) == 0: continue
                batches[a] = (shader, batch_for_shader(shader, 'TRIS', {'pos': tris.reshape(-1, 3).astype('float32')}))
        return {'mode': geometry['mode'], 'batches': batches}

    def free_mirror_viz(self):
        if hasattr(self, '_mirror_viz'): self._mirror_viz.clear()
        self._mirror_batches = None
        self._mirror_src = (None,)
        self._mirror_parts = {}

    def draw_mirror_viz(self):
        mb = getattr(self, '_mirror_batches', None)
        if not mb: return
        effect = options['symmetry effect']
        gpustate.blend('ALPHA')
        gpustate.depth_test('LESS_EQUAL')
        gpustate.depth_mask(False)
        w, h = self.drawing.get_screensize()
        for a, (shader, batch) in mb['batches'].items():
            color = self.overlay_theme.color(f'symmetry {a}', effect)
            shader.bind()
            shader.uniform_float('color', color)
            if mb['mode'] == 'Edge':
                shader.uniform_float('lineWidth', 3.0 * self.drawing.get_dpi_mult())
                shader.uniform_float('viewportSize', (w, h))
            batch.draw(shader)
        gpustate.depth_mask(True)

    ##################################
    # overlays: theme, short-lived feedback

    def update_overlay_theme(self):
        self.overlay_theme = OverlayTheme(themes.overlay_theme_values(), options['overlay color overrides'])
        for problem in self.overlay_theme.problems:
            print(f'RetopoQuick: overlay color override ignored: {problem}')

    def show_overlay(self, kind, data, duration):
        '''Show transient feedback for `duration` s; one redraw is scheduled to remove it.'''
        if not hasattr(self, 'overlays'): return
        self.overlays.push(kind, data, duration)
        self.tag_view_redraw()
        self._schedule_overlay_redraw()

    def tag_view_redraw(self):
        area = getattr(self.actions, 'area', None)
        try:
            if area: area.tag_redraw()
        except ReferenceError:
            pass

    def _schedule_overlay_redraw(self):
        if self._overlay_timer is not None: return          # one timer at a time
        delay = self.overlays.next_expiry()
        if delay is None: return
        token = None
        def tick():
            self.tag_view_redraw()                          # removes what just expired
            nxt = self.overlays.next_expiry()
            if nxt is None:
                self._overlay_timer = None
                draw_registry.forget_timer(token)
                return None
            return nxt + 0.01
        token = draw_registry.add_timer(self, tick, delay + 0.01)
        self._overlay_timer = token

    def overlay_redraw_pending(self):
        return self._overlay_timer is not None

    @DrawCallbacks.on_predraw()
    def predraw(self):
        # UI scale (Preferences or OS DPI) can change while RetopoFlow runs; RF3 only picked it up
        # on the next input event, so the first redraw after a change used the old scale
        Globals.drawing.update_dpi()
        if not self.loading_done: return
        self.update(timer=False)
        self._draw_count += 1

    def get_view_matrix(self):
        return self.actions.r3d.view_matrix

    def get_projection_matrix(self):
        return None
        # r3d = self.actions.r3d
        # if r3d.view_perspective == 'ORTHO':
        #     xdelta = right - left
        #     ydelta = top - bottom
        #     zdelta = farclip - nearclip
        #     return Matrix([
        #         [2 / xdelta, 0,           0,          -(right   + left)     / xdelta],
        #         [0,          2 / ydelta,  0,          -(top     + bottom)   / ydelta],
        #         [0,          0,          -2 / zdelta, -(farclip + nearclip) / zdelta],
        #         [0,          0,           0,           1],
        #     ])
        # else:
        #     return

    # @DrawCallbacks.on_draw('post2d')
    def draw_selection_buffer(self):
        return
        if not self.scene.camera: return
        sprint(hasattr(self, '_gpuoffscreen'))
        if not hasattr(self, '_gpuoffscreen'):
            self._gpuoffscreen = gpu.types.GPUOffScreen(1, 1) #, format='RGBA8')
            self._gpuoffscreen_draw_count = -1
            if not hasattr(self, '_draw_count'):
                # setup not fully complete yet!
                return

        if self._gpuoffscreen_draw_count == self._draw_count: return

        w, h = int(self.actions.size.x), int(self.actions.size.y)
        if self._gpuoffscreen.width != w or self._gpuoffscreen.height != h:
            sprint(f'RESIZING')
            self._gpuoffscreen.free()
            self._gpuoffscreen = gpu.types.GPUOffScreen(w, h) #, format='RGBA8')

        sprint(f'DRAWING GPUOFFSCREEN')
        self._gpuoffscreen_draw_count = self._draw_count
        print(self.scene.camera)
        print(self.scene.camera.matrix_world)

        view_mat = self.scene.camera.matrix_world.inverted_safe()
        depsgraph = self.context.view_layer.depsgraph # self.context.evaluated_depsgraph_get()
        proj_mat = self.scene.camera.calc_matrix_camera(depsgraph, x=w, y=h)
        print(view_mat)
        print(proj_mat)
        with self._gpuoffscreen.bind():
            self._gpuoffscreen.draw_view3d(
                self.scene,                 # scene to draw
                self.view_layer,            # view layer to draw
                self.actions.space,         # 3D view to get the drawing settings from
                self.actions.region,        # Region of the 3D view
                view_mat,                   # view matrix
                proj_mat,                   # projection matrix
                do_color_management=False,
                draw_background=False,
            )
        gpustate.depth_mask(False)
        gpustate.blend('ALPHA')
        draw_texture_2d(
            self._gpuoffscreen.texture_color,
            (0, 0),
            w, h,
        )

    def draw_symmetry(self):
        '''The mirror display on the sources (Plane / Edge / Face; options) while the target has symmetry.'''
        gpustate.blend('ALPHA')
        if options['symmetry view'] != 'None' and self.rftarget.mirror_mod.xyz:
            if options['symmetry view'] in {'Edge', 'Face'}:
                # RF3 redrew every source mesh (twice) each frame here; the visible part (the
                # crossing line / the mirrored side) is now cached geometry (mirror_viz_update)
                self.draw_mirror_viz()
            elif options['symmetry view'] == 'Plane':
                # draw symmetry planes
                gpustate.depth_test('LESS_EQUAL')
                gpustate.culling('NONE')
                drawing = Globals.drawing
                a = pow(options['symmetry effect'], 2.0) # fudge this value, because effect is different with plane than edge/face
                r = self.overlay_theme.color('symmetry x', a)
                g = self.overlay_theme.color('symmetry y', a)
                b = self.overlay_theme.color('symmetry z', a)
                xform = self.rftarget.xform
                w2l = xform.w2l_point
                l2w = xform.l2w_point
                def plane_extent():
                    # bounding box of all sources in target space, grown by 20%; RF3 recomputed
                    # it every frame (all source bboxes); sources do not change during a session
                    corners = [ c for s in self.rfsources for c in s.get_local_bbox(w2l).corners ]
                    mx, Mx = min(c.x for c in corners), max(c.x for c in corners)
                    my, My = min(c.y for c in corners), max(c.y for c in corners)
                    mz, Mz = min(c.z for c in corners), max(c.z for c in corners)
                    cx, cy, cz = mx + (Mx - mx) / 2, my + (My - my) / 2, mz + (Mz - mz) / 2
                    return (cx + (mx - cx) * 1.2, cx + (Mx - cx) * 1.2,
                            cy + (my - cy) * 1.2, cy + (My - cy) * 1.2,
                            cz + (mz - cz) * 1.2, cz + (Mz - cz) * 1.2)
                key = ('symmetry planes', id(self.rfsources), tuple(round(v, 6) for row in xform.mx_p for v in row))
                mx, Mx, my, My, mz, Mz = self._draw_memo.get(key, plane_extent)
                if self.rftarget.mirror_mod.x:
                    quad = [ l2w(Point((0, my, mz))), l2w(Point((0, my, Mz))), l2w(Point((0, My, Mz))), l2w(Point((0, My, mz))) ]
                    drawing.draw3D_triangles([quad[0], quad[1], quad[2], quad[0], quad[2], quad[3]], [r, r, r, r, r, r])
                if self.rftarget.mirror_mod.y:
                    quad = [ l2w(Point((mx, 0, mz))), l2w(Point((mx, 0, Mz))), l2w(Point((Mx, 0, Mz))), l2w(Point((Mx, 0, mz))) ]
                    drawing.draw3D_triangles([quad[0], quad[1], quad[2], quad[0], quad[2], quad[3]], [g, g, g, g, g, g])
                if self.rftarget.mirror_mod.z:
                    quad = [ l2w(Point((mx, my, 0))), l2w(Point((mx, My, 0))), l2w(Point((Mx, My, 0))), l2w(Point((Mx, my, 0))) ]
                    drawing.draw3D_triangles([quad[0], quad[1], quad[2], quad[0], quad[2], quad[3]], [b, b, b, b, b, b])


    @DrawCallbacks.on_draw('post3d')
    def draw_target_and_sources(self):
        if not self.actions.r3d: return
        if not self.loading_done: return
        # if self.fps_low_warning: return     # skip drawing if low FPS warning is showing

        buf_matrix_target = self.rftarget_draw.rfmesh.xform.mx_p
        buf_matrix_target_inv = self.rftarget_draw.rfmesh.xform.imx_p
        buf_matrix_view = self.actions.r3d.view_matrix
        buf_matrix_view_invtrans = matrix_normal(self.actions.r3d.view_matrix)
        buf_matrix_proj = self.actions.r3d.window_matrix
        view_forward = self.Vec_forward()

        gpustate.blend('ALPHA')

        self.draw_symmetry()

        # render target
        gpustate.blend('ALPHA')
        if True:
            alpha_above,alpha_below = options['target alpha'],options['target hidden alpha']
            cull_backfaces = options['target cull backfaces']
            alpha_backface = options['target alpha backface']
            self.rftarget_draw.draw(
                view_forward, self.unit_scaling_factor,
                buf_matrix_target, buf_matrix_target_inv,
                buf_matrix_view, buf_matrix_view_invtrans, buf_matrix_proj,
                alpha_above, alpha_below,
                cull_backfaces, alpha_backface,
                True, # draw_mirrored
            )

    @DrawCallbacks.on_draw('post3d')
    def draw_greasemarks(self):
        return
        # if not self.actions.r3d: return
        # # THE FOLLOWING CODE NEEDS UPDATED TO NOT USE GLBEGIN!
        # # grease marks
        # b_g_l.glBegin(b_g_l.GL_QUADS)
        # for stroke_data in self.grease_marks:
        #     b_g_l.glColor4f(*stroke_data['color'])
        #     t = stroke_data['thickness']
        #     s0,p0,n0,d0,d1 = None,None,None,None,None
        #     for s1 in stroke_data['marks']:
        #         p1,n1 = s1
        #         if p0 and p1:
        #             v01 = p1 - p0
        #             if d0 is None: d0 = Direction(v01.cross(n0))
        #             d1 = Direction(v01.cross(n1))
        #             b_g_l.glVertex3f(*(p0-d0*t+n0*0.001))
        #             b_g_l.glVertex3f(*(p0+d0*t+n0*0.001))
        #             b_g_l.glVertex3f(*(p1+d1*t+n1*0.001))
        #             b_g_l.glVertex3f(*(p1-d1*t+n1*0.001))
        #         s0,p0,n0,d0 = s1,p1,n1,d1
        # b_g_l.glEnd()


    ##################################
    # RFTool Drawing

    @DrawCallbacks.on_draw('predraw')
    @FSM.onlyinstate({'main', 'quick switch'})
    def tool_new_frame(self):
        if not self.loading_done: return
        # if self.fsm.state == 'pie menu': return
        self.rftool._new_frame()

    @DrawCallbacks.on_draw('pre3d')
    @FSM.onlyinstate({'main', 'quick switch'})
    def draw_tool_pre3d(self):
        if not self.loading_done: return
        # if self.fsm.state == 'pie menu': return
        self.rftool._draw_pre3d()

    @DrawCallbacks.on_draw('post3d')
    @FSM.onlyinstate({'main', 'quick switch'})
    def draw_tool_post3d(self):
        if not self.loading_done: return
        # if self.fsm.state == 'pie menu': return
        self.rftool._draw_post3d()

    SNAP_MARKER_DURATION = 0.75
    ERROR_MESSAGE_DURATION = 3.0

    @DrawCallbacks.on_draw('post2d')
    def draw_snap_marker(self):
        '''Where the last feature/vertex snap put the point (shown briefly, colored by kind).'''
        if not hasattr(self, 'overlays'): return
        res = self.overlays.get('snap')
        if res is None: return
        p = self.Point_to_Point2D(Point(res.location))
        if p is None: return
        theme = self.overlay_theme
        self.drawing.draw2D_point(p, theme.snap_color(res.kind), radius=6, border=2, borderColor=theme['snap border'])

    def draw_patch_preview(self, pv, *, fill_alpha=0.2, line_alpha=1.0, point_size=4):
        """
        Topology that does not exist yet (Patch Solver preview data: points, faces, new, poles,
        valid), in screen space: edges, a fill (triangles / n-gons orange), new vertices, poles.
        Shared by Patches and Regional Auto Retopo; nothing here touches the mesh.
        """
        P2 = self.Point_to_Point2D
        pts = [P2(Point(p)) for p in pv['points']]
        base = themes['new'] if pv['valid'] else (1.0, 0.2, 0.2, 1.0)
        line = (base[0], base[1], base[2], base[3] * line_alpha)
        fill = (base[0], base[1], base[2], base[3] * fill_alpha)
        odd = (1.0, 0.55, 0.1, 0.45 * max(line_alpha, fill_alpha * 2))      # triangles / n-gons: obvious
        with Globals.drawing.draw(CC_2D_LINES) as draw:
            draw.color(line)
            for f in pv['faces']:
                for k in range(len(f)):
                    a, b = pts[f[k]], pts[f[(k + 1) % len(f)]]
                    if a and b:
                        draw.vertex(a); draw.vertex(b)
        with Globals.drawing.draw(CC_2D_TRIANGLES) as draw:
            for f in pv['faces']:
                co = [pts[i] for i in f]
                if not all(co): continue
                draw.color(fill if len(f) == 4 else odd)
                for k in range(1, len(co) - 1):
                    draw.vertex(co[0]); draw.vertex(co[k]); draw.vertex(co[k + 1])
        CC_DRAW.point_size(point_size)
        with Globals.drawing.draw(CC_2D_POINTS) as draw:
            draw.color(line)                          # the new vertices
            for i, is_new in enumerate(pv['new']):
                if is_new and pts[i]: draw.vertex(pts[i])
        CC_DRAW.point_size(point_size + 3)
        with Globals.drawing.draw(CC_2D_POINTS) as draw:
            draw.color((1.0, 0.2, 1.0, line_alpha))   # poles (3 / 5 edges)
            for i in pv['poles']:
                if pts[i]: draw.vertex(pts[i])

    @DrawCallbacks.on_draw('post2d')
    def draw_merge_preview(self):
        """The vertices moved vertices will merge into on release (shared proximity merge)."""
        pairs = self.__dict__.get('_merge_preview')
        if not pairs: return
        P2 = self.Point_to_Point2D
        for bmv, bmv1 in list(pairs.items()):
            if not (bmv.is_valid and bmv1.is_valid): continue
            p, q = P2(bmv1.co), P2(bmv.co)
            if p is None or q is None or (p - q).length > 1.5: continue      # not snapped any more (moved / cancelled)
            self.drawing.draw2D_point(p, (1.0, 0.8, 0.2, 0.25), radius=22, border=2.5, borderColor=(1.0, 0.8, 0.2, 1.0))

    @DrawCallbacks.on_draw('post2d')
    def draw_error_message(self):
        '''Viewport feedback after an action failed and was undone (see rf_undo).'''
        if not hasattr(self, 'overlays'): return
        msg = self.overlays.get('error')
        if not msg: return
        w, h = self.drawing.get_screensize()
        theme = self.overlay_theme
        fs = 12
        tw = self.drawing.get_text_width(msg, fontsize=fs)
        th = self.drawing.get_line_height(msg, fontsize=fs)
        pad = self.drawing.scale(6)
        x, y = (w - tw) / 2, self.drawing.scale(60) + th
        self.drawing.draw2D_line(Point2D((x - pad, y - th / 2)), Point2D((x + tw + pad, y - th / 2)),
                                 theme['error background'], width=self.drawing.unscale(th + 2 * pad))
        self.drawing.text_draw2D(msg, Point2D((x, y)), color=theme['error text'], fontsize=fs)

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate({'main', 'quick switch'})
    def draw_tool_post2d(self):
        if not self.loading_done: return
        # if self.fsm.state == 'pie menu': return
        self.rftool._draw_post2d()


    #############################
    # RFWidget Drawing

    @DrawCallbacks.on_draw('pre3d')
    @FSM.onlyinstate({'main', 'quick switch'})
    def draw_widget_pre3d(self):
        if not self.loading_done: return
        if not self.rftool.rfwidget: return
        if self._nav: return
        if self._hover_ui: return
        # if self.fsm.state == 'pie menu': return
        self.rftool.rfwidget._draw_pre3d()

    @DrawCallbacks.on_draw('post3d')
    @FSM.onlyinstate({'main', 'quick switch'})
    def draw_widget_post3d(self):
        if not self.loading_done: return
        if not self.rftool.rfwidget: return
        if self._nav: return
        if self._hover_ui: return
        # if self.fsm.state == 'pie menu': return
        self.rftool.rfwidget._draw_post3d()

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate({'main', 'quick switch'})
    def draw_widget_post2d(self):
        if not self.loading_done: return
        if not self.rftool.rfwidget: return
        if self._nav: return
        if self._hover_ui: return
        # if self.fsm.state == 'pie menu': return
        self.rftool.rfwidget._draw_post2d()

