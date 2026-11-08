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
import bpy
from math import isnan
from typing import List

from contextlib import contextmanager

from mathutils import Vector, Matrix
from mathutils.geometry import intersect_point_tri_2d
from bmesh.types import BMEdge, BMVert

from ..rftool import RFTool
from ..rfwidget import RFWidget
from ..rfwidgets.rfwidget_default     import RFWidget_Default_Factory
from ..rfwidgets.rfwidget_brushstroke import RFWidget_BrushStroke_Factory
from ..rfwidgets.rfwidget_hidden      import RFWidget_Hidden_Factory

from ...addon_common.common import gpustate
from ...addon_common.common.debug import dprint
from ...addon_common.common.fsm import FSM
from ...addon_common.common.globals import Globals
from ...addon_common.common.profiler import profiler
from ...addon_common.common.maths import (
    Point, Vec, Direction,
    Point2D, Vec2D,
    clamp, mid,
    Color,
)
from ...addon_common.common.bezier import CubicBezierSpline, CubicBezier
from ...addon_common.common.utils import iter_pairs, iter_running_sum, min_index, max_index, has_duplicates
from ...addon_common.common.boundvar import BoundBool, BoundInt, BoundFloat
from ...addon_common.common.drawing import DrawCallbacks
from ...addon_common.common.timerhandler import StopwatchHandler
from ...addon_common.terminal.term_printer import sprint
from ...config.options import options, themes
from ..rfmesh import stroke_ops, mesh_ops, topology_check

from .strokes_utils import (
    process_stroke_filter, process_stroke_source,
    find_edge_cycles,
    find_edge_strips, get_strip_verts,
    restroke, walk_to_corner,
)


class Strokes_Insert():
    @FSM.on_state('previs insert', 'enter')
    def modal_previs_enter(self):
        self.set_widget('brush')
        self.rfcontext.fast_update_timer.enable(True)
        self.rfwidget.inner_color = Color((1, 1, 1, 0.5)) if options['strokes snap stroke'] else Color((1, 1, 1, 0.0625))
        self.rfwidget.inner_radius = options['strokes snap dist']

        self.connection_pre = None
        self.connection_post = None
        self._sk_conn_preview = None

    def _nearest_connection(self):
        if not options['strokes snap stroke']: return None
        vert, _ = self.rfcontext.accel_nearest2D_vert(max_dist=options['strokes snap dist'])
        if not vert: return None
        return (vert, (self.rfcontext.Point_to_Point2D(vert.co), self.actions.mouse))

    @FSM.on_state('previs insert')
    def modal_previs(self):
        if self.handle_inactive_passthrough(): return

        if self.actions.pressed('insert'):
            return 'insert'

        if not self.actions.using_onlymods('insert'):
            return 'main'

    @FSM.on_state('previs insert', 'exit')
    def modal_previs_exit(self):
        self.rfcontext.fast_update_timer.enable(False)

    @RFTool.on_events('mouse move')
    @RFTool.once_per_frame
    @FSM.onlyinstate('previs insert')
    def update_connection_prepost(self):
        # only called when in insert previs but not stroking...
        self.connection_pre = self._nearest_connection()


    @contextmanager
    def defer_recomputing_while(self):
        try:
            self.defer_recomputing = True
            yield
        finally:
            self.defer_recomputing = False
            self.update()


    @RFWidget.on_actioning('Strokes stroke')
    def stroking(self):
        self.connection_post = self._nearest_connection()
        self._sk_preview_connections()

    def _sk_preview_connections(self):
        '''
        HOTFIX 13A: while the stroke is drawn, the neighbouring vertices the new strip's sides
        will connect to (Equals / T extrusion of the selected edges) are computed (throttled,
        outside drawing) and drawn as dashed lines; nothing is created yet.
        '''
        if not options['strokes connect neighbors']:
            self._sk_conn_preview = None
            return
        now = time.time()
        if now - getattr(self, '_sk_preview_time', 0.0) < 0.08: return
        self._sk_preview_time = now
        rf = self.rfcontext
        stroke2D = list(self.rfwidgets['brush'].stroke2D)
        if len(stroke2D) < 4: return
        step = max(1, len(stroke2D) // 24)
        pts = [rf.raycast_sources_Point2D(p)[0] for p in stroke2D[::step] + stroke2D[-1:]]
        pts = [Vector(p) for p in pts if p]
        edges = self.get_edges_for_extrude()
        if len(pts) < 2 or not edges:
            self._sk_conn_preview = None
            return
        try:
            to_world, _, _, normal = self._sk_space()
            avg = stroke_ops.average_edge_length(edges, to_world) or 0.0
            if not avg: return
            conn_vert = self.connection_pre[0] if self.connection_pre else None
            rail = None
            if conn_vert is not None and conn_vert.select:
                start = mesh_ops.unwrap(conn_vert)
                for strip in find_edge_strips(edges):
                    verts = [mesh_ops.unwrap(v) for v in get_strip_verts(strip)]
                    if start in verts: rail = verts
                if rail is None: return
                rw = [to_world(v.co) for v in rail]
                L = stroke_ops.polyline_length([rw[rail.index(start)]] + pts)
                rows = stroke_ops.t_rows(rw, rail.index(start), pts, spans=max(1, int(round(L / avg))), normal=normal,
                                         extrapolation=options['strokes extrapolation'])
            else:
                rail = self._sk_best_strip(pts)
                if not rail: return
                rail = [mesh_ops.unwrap(v) for v in rail]
                rw = [to_world(v.co) for v in rail]
                rows, _ = stroke_ops.equals_rows(rw, pts, loops=self._sk_equals_loops(rail, rw, pts, avg))
            conn = stroke_ops.side_connections(rf.rftarget.bme, rail, rows, to_world=to_world, tol=avg * self.CONNECT_TOL)
            self._sk_conn_preview = [(rows[j][c], to_world(v.co)) for (j, c), v in conn.items()]
        except Exception as e:
            dprint(f'Strokes: connection preview failed: {e}')
            self._sk_conn_preview = None

    @DrawCallbacks.on_draw('post2d')
    def draw_postpixel_neighbor_connections(self):
        pv = getattr(self, '_sk_conn_preview', None)
        if not pv: return
        P = self.rfcontext.Point_to_Point2D
        gpustate.blend('ALPHA')
        for a, b in pv:
            pa, pb = P(Point(a)), P(Point(b))
            if pa is None or pb is None: continue
            Globals.drawing.draw2D_linestrip([pa, pb], themes['stroke'], width=2, stipple=[4, 4])
            Globals.drawing.draw2D_point(pb, themes['stroke'], radius=5)

    @RFWidget.on_action('Strokes stroke')
    def stroke(self):
        # called when artist finishes a stroke

        Point_to_Point2D        = self.rfcontext.Point_to_Point2D
        raycast_sources_Point2D = self.rfcontext.raycast_sources_Point2D
        accel_nearest2D_vert    = self.rfcontext.accel_nearest2D_vert

        # filter stroke down where each pt is at least 1px away to eliminate local wiggling
        radius = self.rfwidgets['brush'].radius
        stroke = self.rfwidgets['brush'].stroke2D
        stroke = process_stroke_filter(stroke)
        stroke = process_stroke_source(
            stroke,
            raycast_sources_Point2D,
            Point_to_Point2D=Point_to_Point2D,
            clamp_point_to_symmetry=self.rfcontext.clamp_point_to_symmetry,
        )
        stroke3D = [raycast_sources_Point2D(s)[0] for s in stroke]
        stroke3D = [s for s in stroke3D if s]

        # bail if there aren't enough stroke data points to work with
        if len(stroke3D) < 2: return

        sel_verts = self.rfcontext.get_selected_verts()
        sel_edges = self.rfcontext.get_selected_edges()
        s0, s1 = Point_to_Point2D(stroke3D[0]), Point_to_Point2D(stroke3D[-1])
        bmv0 = self.connection_pre[0]  if self.connection_pre  else None
        bmv1 = self.connection_post[0] if self.connection_post else None
        if not options['strokes snap stroke']:
            if bmv0 and not bmv0.select: bmv0 = None
            if bmv1 and not bmv1.select: bmv1 = None
        bmv0_sel = bmv0 and bmv0 in sel_verts
        bmv1_sel = bmv1 and bmv1 in sel_verts

        if bmv0:
            stroke3D = [bmv0.co] + stroke3D
        if bmv1:
            stroke3D = stroke3D + [bmv1.co]

        self.strip_stroke3D = stroke3D
        self.strip_crosses = None
        self.strip_loops = None
        self.strip_edges = False
        self.replay = None

        boundary_edges = self.get_edges_for_extrude()

        # are we extruding or creating a new edge strip/loop?
        extrude = bool(boundary_edges)

        # closed shape? judged relative to the stroke's own size (an imperfect circle / oval / rounded
        # or irregular loop closes without exact end-to-end contact); Shift held = a precise circle
        self.strip_force_circle = bool(self.actions.shift)
        cyclic = stroke_ops.closes(stroke, min_tol=radius) or (self.strip_force_circle and not extrude)

        # need to determine shape of extrusion
        # key: |- stroke  (‾_/\)
        #      C  corner in stroke (roughly 90° angle, but not easy to detect.  what if the stroke loops over itself?)
        #      ǁ= selected boundary or wire edges
        #      O  vertex under stroke
        #      X  corner vertex (edges change direction)
        # notes:
        # - vertex under stroke must be at beginning or ending of stroke
        # - vertices are "under stroke" if they are selected or if "Snap Stroke to Unselected" is enabled

        #  Strip   Cycle    L-shape   C-shape   T-shape   U-shape   I-shape   Equals   O-shape   D-shape
        #    |     /‾‾‾\    |         O------   ===O===   ǁ     ǁ   ===O===   ======   X=====O   O-----C
        #    |    |     |   |         ǁ            |      ǁ     ǁ      |               ǁ     |   ǁ     |
        #    |     \___/    O======   X======      |      O-----O   ===O===   ------   X=====O   O-----C

        # so far only Strip, Cycle, L, U, Strip are implemented.  C, T, I, O, D are not yet implemented

        # L vs C: there is a corner vertex in the edges (could we extend the L shape??)
        # D has corners in the stroke, which will be tricky to determine... use acceleration?

        face_islands = list(self.get_edge_connected_faces(boundary_edges))
        # print(f'stroke: {len(boundary_edges)} {len(face_islands)}')
        # print(face_islands)

        if extrude:
            if cyclic:
                # print(f'Extrude Cycle')
                self.replay = self.extrude_cycle_ws
            else:
                if any([bmv0_sel, bmv1_sel]):
                    if not all([bmv0_sel, bmv1_sel]):
                        bmv = bmv0 if bmv0_sel else bmv1
                        if len(set(bmv.link_edges) & sel_edges) == 1:
                            # print(f'Extrude L or C')
                            self.replay = self.extrude_l
                        else:
                            # print(f'Extrude T')
                            self.replay = self.extrude_t_ws
                    else:
                        # print(f'Extrude U or O or I')
                        # XXX: I-shaped extrusions?
                        self.replay = self.extrude_u
                else:
                    # print(f'Extrude Equals')
                    self.replay = self.extrude_equals_ws
        else:
            if cyclic:
                # print(f'Create Cycle')
                self.replay = self.create_cycle_ws
            else:
                # print(f'Create Strip')
                self.replay = self.create_strip_ws

        self._sk_conn_pre = (bmv0,) if bmv0 else None
        self._sk_conn_post = (bmv1,) if bmv1 else None
        self.connection_pre = None
        self.connection_post = None

        self._sk_conn_preview = None
        if self.replay: self.replay()

    # ------------------------------------------------------------------ world-space strokes (M13)

    SPAN_METHODS = {'Brush Size': 'BRUSH', 'Fixed': 'FIXED', 'Average': 'AVERAGE', 'Length': 'LENGTH'}
    CONNECT_TOL = 0.4           # neighbour connection distance, x average selected edge length

    def _sk_space(self):
        rf = self.rfcontext
        xform = rf.rftarget.xform
        mm = rf.rftarget.mirror_mod
        def to_world(co): return Vector(xform.l2w_point(Point(co)))
        if mm and (mm.x or mm.y or mm.z):
            # new vertices stay on the real side of the mirror (on the plane when they reach it)
            def to_local(p): return Vector(rf.rftarget.symmetry_real(Point(p), from_world=True, to_world=False))
        else:
            def to_local(p): return Vector(xform.w2l_point(Point(p)))
        def project(p):
            hit = rf.nearest_sources_Point(Point(p))[0]
            return Vector(hit) if hit is not None else None
        def normal(p):
            n = rf.nearest_sources_Point(Point(p))[1]
            return Vector(n) if n is not None else Vector((0, 0, 1))
        return to_world, to_local, project, normal

    def _sk_brush_width(self, p_world):
        """World width of the brush (2 x radius) at the depth of p_world."""
        rf = self.rfcontext
        xy = rf.Point_to_Point2D(Point(p_world))
        if xy is None: return None
        r0, r1 = rf.Point2D_to_Ray(xy), rf.Point2D_to_Ray(Point2D((xy.x + 1, xy.y)))
        if not r0 or not r1: return None
        d = (Vector(p_world) - Vector(r0.o)).length
        pix = (Vector(r0.o) + Vector(r0.d) * d - Vector(r1.o) - Vector(r1.d) * d).length
        return 2 * self.rfwidgets['brush'].radius * self.drawing.get_dpi_mult() * pix

    def _sk_stroke(self):
        """The stroke in world space, stabilised, and the spacing for the count method."""
        pts = [Vector(p) for p in self.strip_stroke3D]
        to_world, _, _, _ = self._sk_space()
        method = self.SPAN_METHODS.get(options['strokes span insert mode'], 'BRUSH')
        brush = self._sk_brush_width(pts[0]) or 0.0
        avg = stroke_ops.average_edge_length(self.rfcontext.get_selected_edges(), to_world)
        length = options['strokes span length'] * self.rfcontext.unit_scaling_factor
        step = {'BRUSH': brush, 'AVERAGE': avg or brush, 'LENGTH': length}.get(method, brush)
        if options['strokes stabilize'] > 0 and step:
            pts = stroke_ops.stabilize(pts, options['strokes stabilize'] * step)
        return pts, method, brush, avg, length, step

    def _sk_spans(self, length, method, brush, avg, spacing):
        return stroke_ops.span_count(length, method, count=options['strokes span count'], brush_width=brush,
                                     average_edge=avg, spacing=spacing)

    def _sk_undo(self, label, repeat):
        if repeat: self.rfcontext.undo_repush(label)
        else: self.rfcontext.undo_push(label)

    def _sk_equals_loops(self, rail, rw, pts, unit):
        '''
        Rows of an Equals strip: as many as the neighbouring columns have between the selected
        edges and the stroke when they reach it (HOTFIX 13A: vertex count matching), otherwise
        the distance to the stroke divided by the edge length (RF3 / M13).
        '''
        dist = min((p - q).length for p in (pts[0], pts[len(pts) // 2], pts[-1]) for q in rw)
        loops = max(1, int(round(dist / unit)))
        if options['strokes connect neighbors']:
            to_world = self._sk_space()[0]
            last = stroke_ops.equals_rows(rw, pts, loops=1)[0][-1]
            hint = stroke_ops.column_rows_hint(rail, (last[0], last[-1]), to_world=to_world, tol=unit * self.CONNECT_TOL)
            if hint: loops = hint
        return loops

    def _sk_validate(self, faces, to_world):
        '''Shared topology validation (topology_check) of generated faces; True when clean.'''
        axes, th = topology_check.mirror_spec(self.rfcontext.rftarget)
        problems = topology_check.check(self.rfcontext.rftarget.bme, faces, to_world=to_world,
                                        mirror_axes=axes, mirror_threshold=th)
        if problems:
            self._sk_fail(stroke_ops.StrokeError(f'not created: {problems[0]}'))
            return False
        return True

    def _sk_fail(self, e):
        dprint(f'Strokes: {e}')
        self.rfcontext.undo_cancel()
        if hasattr(self.rfcontext, 'show_overlay'):
            self.rfcontext.show_overlay('error', f'Strokes: {e}', self.rfcontext.ERROR_MESSAGE_DURATION)

    @RFTool.dirty_when_done
    def create_strip_ws(self):
        """Edge strip, evenly spaced in world space, ends snapped to existing vertices."""
        self._sk_undo('create strip', self.strip_crosses is not None)
        to_world, to_local, project, normal = self._sk_space()
        pts, method, brush, avg, length, step = self._sk_stroke()
        L = stroke_ops.polyline_length(pts)
        if self.strip_crosses is None:
            self.strip_crosses = self._sk_spans(L, method, brush, avg, length)
        ends = [mesh_ops.unwrap(c[0]) if c else None for c in (self._sk_conn_pre, self._sk_conn_post)]
        try:
            res = stroke_ops.edge_strip(self.rfcontext.rftarget.bme, pts, spans=self.strip_crosses,
                                        project=project, normal=normal, to_world=to_world, to_local=to_local,
                                        split_angle=options['strokes split angle'],
                                        start_vert=ends[0], end_vert=ends[1],
                                        snap_tol=(L / self.strip_crosses) * 0.25)
        except mesh_ops.MeshOpError as e:
            return self._sk_fail(e)
        with self.defer_recomputing_while():
            self.rfcontext.select([self.rfcontext.rftarget._wrap_bmedge(e) for e in res['edges']])
            self.just_created = True

    @RFTool.dirty_when_done
    def create_cycle_ws(self):
        """Closed loop (optionally a circle)."""
        self._sk_undo('create cycle', self.strip_crosses is not None)
        to_world, to_local, project, normal = self._sk_space()
        pts, method, brush, avg, length, step = self._sk_stroke()
        L = stroke_ops.polyline_length(pts + pts[:1])
        if self.strip_crosses is None:
            self.strip_crosses = max(3, self._sk_spans(L, method, brush, avg, length))
        try:
            res = stroke_ops.edge_strip(self.rfcontext.rftarget.bme, pts, spans=self.strip_crosses, closed=True,
                                        project=project, normal=normal, to_world=to_world, to_local=to_local,
                                        split_angle=options['strokes split angle'],
                                        circle=1.0 if (options['strokes circle'] or getattr(self, 'strip_force_circle', False)) else 0.0,
                                        snap_tol=(L / self.strip_crosses) * 0.25)
        except mesh_ops.MeshOpError as e:
            return self._sk_fail(e)
        with self.defer_recomputing_while():
            self.rfcontext.select([self.rfcontext.rftarget._wrap_bmedge(e) for e in res['edges']])
            self.just_created = True

    def _sk_best_strip(self, pts):
        """The selected edge strip the stroke extrudes from (closest and best aligned)."""
        to_world = self._sk_space()[0]
        edges = self.get_edges_for_extrude()
        best, best_score = None, float('inf')
        d = (pts[-1] - pts[0])
        for strip in find_edge_strips(edges):
            verts = get_strip_verts(strip)
            a, b = to_world(mesh_ops.unwrap(verts[0]).co), to_world(mesh_ops.unwrap(verts[-1]).co)     # (wrapped .co is world already)
            align = abs((b - a).normalized().dot(d.normalized())) if d.length and (b - a).length else 0
            score = min((pts[0] - a).length + (pts[-1] - b).length, (pts[0] - b).length + (pts[-1] - a).length) * (1.1 - align)
            if score < best_score: best, best_score = verts, score
        if best and len(best) > 2:
            # the selection is a candidate, not an instruction: only the part of the strip the stroke
            # runs along is continued (a short stroke next to a long selection extrudes a short piece)
            i0, i1 = stroke_ops.rail_span([to_world(mesh_ops.unwrap(v).co) for v in best], pts)
            best = best[i0:i1 + 1]
        return best

    @RFTool.dirty_when_done
    def extrude_equals_ws(self):
        """Equals strip: extrude the selected edge strip to the stroke, `strip_loops` rows (hole fill)."""
        self._sk_undo('extrude strip', self.strip_loops is not None)
        to_world, to_local, project, normal = self._sk_space()
        pts, method, brush, avg, length, step = self._sk_stroke()
        rail = self._sk_best_strip(pts)
        if not rail:
            return self._sk_fail(stroke_ops.StrokeError('select an edge strip to extrude'))
        rail = [mesh_ops.unwrap(v) for v in rail]
        if self.strip_loops is None:
            rw = [to_world(v.co) for v in rail]
            self.strip_loops = self._sk_equals_loops(rail, rw, pts, avg or step or 1.0)
        ends = [mesh_ops.unwrap(c[0]) if c else None for c in (self._sk_conn_pre, self._sk_conn_post)]
        ends = [e if e is not None and e not in rail else None for e in ends]
        try:
            res = stroke_ops.extrude_equals(self.rfcontext.rftarget.bme, rail, pts, loops=self.strip_loops,
                                            project=project, normal=normal, to_world=to_world, to_local=to_local,
                                            smoothing=options['strokes smoothing'], spacing=options['strokes spacing'],
                                            split_angle=options['strokes split angle'],
                                            snap_tol=(avg or step or 0.0) * 0.25, end_verts=tuple(ends),
                                            connect_tol=(avg or step or 0.0) * self.CONNECT_TOL if options['strokes connect neighbors'] else 0.0)
            if options['strokes automerge']:
                side = [r[0] for r in res['rows'][1:-1]] + [r[-1] for r in res['rows'][1:-1]]
                side = [v for v in side if v not in set(res['connections'].values())]
                stroke_ops.merge_sides(self.rfcontext.rftarget.bme, side, (avg or step or 0.0) * 0.25, to_world)
        except mesh_ops.MeshOpError as e:
            return self._sk_fail(e)
        if not self._sk_validate(res['faces'], to_world): return
        with self.defer_recomputing_while():
            last = [v for v in res['rows'][-1] if v.is_valid]
            edges = [mesh_ops.edge_between(a, b) for a, b in zip(last, last[1:])]
            self.rfcontext.select([self.rfcontext.rftarget._wrap_bmedge(e) for e in edges if e])
            self.just_created = True

    @RFTool.dirty_when_done
    def extrude_t_ws(self):
        """T strip: the stroke starts on a selected vertex and extrudes its whole edge strip along it."""
        self._sk_undo('extrude T', self.strip_crosses is not None)
        to_world, to_local, project, normal = self._sk_space()
        pts, method, brush, avg, length, step = self._sk_stroke()
        conn = self._sk_conn_pre or self._sk_conn_post
        start = mesh_ops.unwrap(conn[0]) if conn else None
        if self._sk_conn_post and not self._sk_conn_pre: pts = list(reversed(pts))
        rail = None
        for strip in find_edge_strips(self.get_edges_for_extrude()):
            verts = [mesh_ops.unwrap(v) for v in get_strip_verts(strip)]
            if start in verts: rail = verts
        if not rail:
            return self._sk_fail(stroke_ops.StrokeError('T strip: start on a vertex of the selected edges'))
        L = stroke_ops.polyline_length([to_world(start.co)] + pts)
        if self.strip_crosses is None:
            self.strip_crosses = self._sk_spans(L, method, brush, avg, length)
        try:
            res = stroke_ops.extrude_t(self.rfcontext.rftarget.bme, rail, rail.index(start), pts[1:] if len(pts) > 2 else pts,
                                       spans=self.strip_crosses, project=project, normal=normal,
                                       to_world=to_world, to_local=to_local,
                                       extrapolation=options['strokes extrapolation'],
                                       split_angle=options['strokes split angle'],
                                       connect_tol=(avg or brush or 0.0) * self.CONNECT_TOL if options['strokes connect neighbors'] else 0.0)
        except mesh_ops.MeshOpError as e:
            return self._sk_fail(e)
        if not self._sk_validate(res['faces'], to_world): return
        with self.defer_recomputing_while():
            last = res['rows'][-1]
            edges = [mesh_ops.edge_between(a, b) for a, b in zip(last, last[1:])]
            self.rfcontext.select([self.rfcontext.rftarget._wrap_bmedge(e) for e in edges if e])
            self.just_created = True

    @RFTool.dirty_when_done
    def extrude_cycle_ws(self):
        """Equals loop: extrude the selected edge loop to a closed stroke inside or outside it."""
        self._sk_undo('extrude cycle', self.strip_loops is not None)
        to_world, to_local, project, normal = self._sk_space()
        pts, method, brush, avg, length, step = self._sk_stroke()
        best, best_d = None, float('inf')
        c = sum(pts, Vector((0, 0, 0))) / len(pts)
        for cycle in find_edge_cycles(self.get_edges_for_extrude()):
            verts = [mesh_ops.unwrap(v) for v in get_strip_verts(cycle)[:-1]]
            vc = sum((to_world(v.co) for v in verts), Vector((0, 0, 0))) / len(verts)
            if (vc - c).length < best_d: best, best_d = verts, (vc - c).length
        if not best:
            return self._sk_fail(stroke_ops.StrokeError('select a closed edge loop to extrude'))
        if self.strip_loops is None:
            rw = [to_world(v.co) for v in best]
            gap = sum(min((p - q).length for p in pts) for q in rw) / len(rw)
            self.strip_loops = max(1, int(round(gap / (avg or step or gap or 1.0))))
        try:
            res = stroke_ops.extrude_loop(self.rfcontext.rftarget.bme, best, pts, loops=self.strip_loops,
                                          project=project, normal=normal, to_world=to_world, to_local=to_local,
                                          smoothing=options['strokes smoothing'], spacing=options['strokes spacing'],
                                          circle=1.0 if (options['strokes circle'] or getattr(self, 'strip_force_circle', False)) else 0.0)
        except mesh_ops.MeshOpError as e:
            return self._sk_fail(e)
        with self.defer_recomputing_while():
            last = res['rows'][-1]
            edges = [mesh_ops.edge_between(a, b) for a, b in zip(last, last[1:] + last[:1])]
            self.rfcontext.select([self.rfcontext.rftarget._wrap_bmedge(e) for e in edges if e])
            self.just_created = True

    def get_edges_for_extrude(self, only_closest=None):
        edges = { e for e in self.rfcontext.get_selected_edges() if e.is_boundary or e.is_wire }
        if not only_closest:
            return edges
        # TODO: find vert-connected-edge-island that has the edge closest to stroke
        return edges

    def get_vert_connected_edges(self, edges):
        edges = set(edges)
        while edges:
            island = set()
            working = { next(iter(edges)) }
            while working:
                edge = working.pop()
                if edge not in edges: continue
                edges.remove(edge)
                island.add(edge)
                working |= { e for v in edge.verts for e in v.link_edges }
            yield island

    def get_edge_connected_faces(self, edges):
        edges = set(edges)
        while edges:
            island = set()
            working = { next(iter(edges)) }
            while working:
                edge = working.pop()
                if edge not in edges: continue
                edges.remove(edge)
                faces = set(edge.link_faces)
                island |= faces
                working |= { e2 for f in faces for e in f.edges for f2 in e.link_faces for e2 in f2.edges }
            yield island

    @RFTool.dirty_when_done
    def extrude_u(self):
        Point_to_Point2D = self.rfcontext.Point_to_Point2D
        new2D_vert_point = self.rfcontext.new2D_vert_point
        new_face = self.rfcontext.new_face

        stroke = [Point_to_Point2D(s) for s in self.strip_stroke3D]
        if not all(stroke): return  # part of stroke cannot project

        if self.strip_crosses is not None:
            self.rfcontext.undo_repush('extrude U')
        else:
            self.rfcontext.undo_push('extrude U')

        self.rfcontext.get_accel_visible(force=True)

        # get selected edges that we can extrude
        edges = self.get_edges_for_extrude()
        sel_verts = {v for e in edges for v in e.verts}

        s0, s1 = stroke[0], stroke[-1]
        bmv0,_ = self.rfcontext.accel_nearest2D_vert(point=s0, max_dist=options['strokes merge dist']) # self.rfwidgets['brush'].radius)
        bmv1,_ = self.rfcontext.accel_nearest2D_vert(point=s1, max_dist=options['strokes merge dist']) # self.rfwidgets['brush'].radius)
        bmv0 = bmv0 if bmv0 in sel_verts else None
        bmv1 = bmv1 if bmv1 in sel_verts else None
        if bmv0 is None and bmv1 is None:
            self.rfcontext.alert_user(
                'Could not find suitable vertices to extrude from. Make sure your selection is accurate (vertices from selected edges).'
            )
            return

        edges0,verts0 = [],[bmv0]
        while True:
            bmes = set(verts0[-1].link_edges) & edges
            if edges0: bmes.remove(edges0[-1])
            if len(bmes) != 1: break
            bme = bmes.pop()
            edges0.append(bme)
            verts0.append(bme.other_vert(verts0[-1]))
        points0 = [Point_to_Point2D(v.co) for v in verts0]
        diffs0 = [(p1 - points0[0]) for p1 in points0]

        edges1,verts1 = [],[bmv1]
        while True:
            bmes = set(verts1[-1].link_edges) & edges
            if edges1: bmes.remove(edges1[-1])
            if len(bmes) != 1: break
            bme = bmes.pop()
            edges1.append(bme)
            verts1.append(bme.other_vert(verts1[-1]))
        points1 = [Point_to_Point2D(v.co) for v in verts1]
        diffs1 = [(p1 - points1[0]) for p1 in points1]

        if len(diffs0) != len(diffs1):
            self.rfcontext.alert_user(
                'Selections must contain same number of edges'
            )
            return

        if self.strip_crosses is None:
            if options['strokes span insert mode'] == 'Brush Size':
                stroke_len = sum((s1 - s0).length for (s0, s1) in iter_pairs(stroke, wrap=False))
                self.strip_crosses = max(1, math.ceil(stroke_len / (2 * self.rfwidgets['brush'].radius)))
            else:
                self.strip_crosses = options['strokes span count']
        crosses = self.strip_crosses
        percentages = [i / crosses for i in range(crosses+1)]
        nstroke = restroke(stroke, percentages)
        nsegments = len(diffs0)

        with self.defer_recomputing_while():
            nedges = []
            nverts = None
            for istroke,s in enumerate(nstroke):
                pverts = nverts
                if istroke == 0:
                    nverts = verts0
                elif istroke == crosses:
                    nverts = verts1
                else:
                    p = istroke / crosses
                    offsets = [diffs0[i] * (1 - p) + diffs1[i] * p for i in range(nsegments)]
                    nverts = [new2D_vert_point(s + offset) for offset in offsets]
                if pverts:
                    for i in range(len(nverts)-1):
                        lst = [pverts[i], pverts[i+1], nverts[i+1], nverts[i]]
                        if all(lst) and not has_duplicates(lst):
                            new_face(lst)
                    bmv1 = nverts[0]
                    nedges.append(bmv0.shared_edge(bmv1))
                    bmv0 = bmv1

            self.rfcontext.select(nedges)
            self.just_created = True

    @RFTool.dirty_when_done
    def extrude_l(self):
        Point_to_Point2D = self.rfcontext.Point_to_Point2D
        stroke = [Point_to_Point2D(s) for s in self.strip_stroke3D]
        if not all(stroke): return  # part of stroke cannot project

        if self.strip_crosses is not None:
            self.rfcontext.undo_repush('extrude L')
        else:
            self.rfcontext.undo_push('extrude L')

        self.rfcontext.get_accel_visible(force=True)

        new2D_vert_point = self.rfcontext.new2D_vert_point
        new_face = self.rfcontext.new_face

        # get selected edges that we can extrude
        edges = self.get_edges_for_extrude()
        sel_verts = { v for e in edges for v in e.verts }

        s0, s1 = stroke[0], stroke[-1]
        bmv0,_ = self.rfcontext.accel_nearest2D_vert(point=s0, max_dist=options['strokes merge dist']) # self.rfwidgets['brush'].radius)
        bmv1,_ = self.rfcontext.accel_nearest2D_vert(point=s1, max_dist=options['strokes merge dist']) # self.rfwidgets['brush'].radius)
        bmv0 = bmv0 if bmv0 in sel_verts else None
        bmv1 = bmv1 if bmv1 in sel_verts else None
        if bmv1 in sel_verts:
            # reverse stroke
            stroke.reverse()
            s0, s1 = s1, s0
            bmv0, bmv1 = bmv1, None
        if not bmv0:
            # possible fix for issue #870?
            # could not find a vert to extrude from?
            self.rfcontext.undo_cancel()
            return
        nedges,nverts = [],[bmv0]
        while True:
            bmes = set(nverts[-1].link_edges) & edges
            if nedges: bmes.remove(nedges[-1])
            if len(bmes) != 1: break
            bme = next(iter(bmes))
            nedges.append(bme)
            nverts.append(bme.other_vert(nverts[-1]))
        npoints = [Point_to_Point2D(v.co) for v in nverts]
        ndiffs = [(p1 - npoints[0]) for p1 in npoints]

        if self.strip_crosses is None:
            if options['strokes span insert mode'] == 'Brush Size':
                stroke_len = sum((s1 - s0).length for (s0, s1) in iter_pairs(stroke, wrap=False))
                self.strip_crosses = max(1, math.ceil(stroke_len / (2 * self.rfwidgets['brush'].radius)))
            else:
                self.strip_crosses = options['strokes span count']
        crosses = self.strip_crosses
        percentages = [i / crosses for i in range(crosses+1)]
        nstroke = restroke(stroke, percentages)

        with self.defer_recomputing_while():
            nedges = []
            for s in nstroke[1:]:
                pverts = nverts
                nverts = [new2D_vert_point(s+d) for d in ndiffs]
                for i in range(len(nverts)-1):
                    lst = [pverts[i], pverts[i+1], nverts[i+1], nverts[i]]
                    if all(lst) and not has_duplicates(lst):
                        new_face(lst)
                bmv1 = nverts[0]
                if bmv0 and bmv1:
                    nedges.append(bmv0.shared_edge(bmv1))
                bmv0 = bmv1

            self.rfcontext.select(nedges)
            self.just_created = True

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate('previs insert')
    def draw_postpixel_strokeconnect(self):
        gpustate.blend('ALPHA')

        if self.connection_pre:
            Globals.drawing.draw2D_linestrip(self.connection_pre[1], themes['stroke'], width=2, stipple=[4,4])
        if self.connection_post:
            Globals.drawing.draw2D_linestrip(self.connection_post[1], themes['stroke'], width=2, stipple=[4,4])

