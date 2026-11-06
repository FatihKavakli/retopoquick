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
from mathutils import Vector
from mathutils.geometry import intersect_point_tri_2d, intersect_line_line_2d

from ..rftool import RFTool

from ...addon_common.common.bezier import CubicBezierSpline, CubicBezier
from ...addon_common.common.debug import dprint
from ...addon_common.common.drawing import Drawing, Cursors
from ...addon_common.common.profiler import profiler
from ...addon_common.common.utils import iter_pairs

from ..rfwidget import RFWidget
from ..rfmesh import strip_ops, mesh_ops, topology_check
from ...addon_common.common.maths import Point, Point2D
from ...config.options import options
from .polystrips_utils import (
    RFTool_PolyStrips_Strip,
    hash_face_pair,
    crawl_strip,
    is_boundaryvert, is_boundaryedge,
    process_stroke_filter, process_stroke_source,
    process_stroke_get_next, process_stroke_get_marks,
    mark_info,
    )


class PolyStrips_Ops:
    # ------------------------------------------------------------------ world-space strips (M12)

    def _ps_space(self):
        """
        Callables for strip_ops: target <-> world, surface projection and normal. With a Mirror
        modifier, to_local() keeps new vertices on the real side: points on the mirrored side
        or within the symmetry threshold are put on the plane (on the source's cross-section),
        as RF does when a vertex is moved (HOTFIX 13A).
        """
        rf = self.rfcontext
        xform = rf.rftarget.xform
        mm = rf.rftarget.mirror_mod
        def to_world(co): return Vector(xform.l2w_point(Point(co)))
        if mm and (mm.x or mm.y or mm.z):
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

    def _ps_validate(self, faces, to_world):
        """Shared topology validation of generated faces (topology_check): list of problems."""
        rf = self.rfcontext
        mm = rf.rftarget.mirror_mod
        axes = tuple(a for a in 'xyz' if mm and getattr(mm, a))
        th = mm.symmetry_threshold * rf.rftarget.unit_scaling_factor / 2.0 if axes else 0.0
        return topology_check.check(rf.rftarget.bme, faces, to_world=to_world, mirror_axes=axes,
                                    mirror_threshold=th * 1.01 + 1e-9)

    def _ps_reject(self, message):
        rf = self.rfcontext
        dprint(f'PolyStrips: {message}')
        if hasattr(rf, 'show_overlay'):
            rf.show_overlay('error', f'PolyStrips: {message}', rf.ERROR_MESSAGE_DURATION)

    def _ps_pixel_size(self, xy, depth_point):
        """World size of one pixel at the depth of `depth_point` (brush sizing)."""
        rf = self.rfcontext
        r0, r1 = rf.Point2D_to_Ray(xy), rf.Point2D_to_Ray(Point2D((xy.x + 1, xy.y)))
        if not r0 or not r1: return None
        d = (Vector(depth_point) - Vector(r0.o)).length
        return (Vector(r0.o) + Vector(r0.d) * d - Vector(r1.o) - Vector(r1.d) * d).length

    def _ps_boundary_edge_at(self, xy, radius):
        rf = self.rfcontext
        bme, _ = rf.accel_nearest2D_edge(point=xy, max_dist=radius)
        if bme is not None and len(bme.link_faces) == 1:
            return mesh_ops.unwrap(bme)
        return None

    def _ps_face_at(self, xy):
        """The visible target face under the screen point (containment), or None."""
        bmf, _ = self.rfcontext.accel_nearest2D_face(point=xy, max_dist=1)
        return mesh_ops.unwrap(bmf) if bmf is not None else None

    def _ps_crossing_edge(self, face, xy_in, xy_out, to_world):
        """
        The edge of `face` that the screen segment xy_in (inside) -> xy_out (outside) crosses:
        where the stroke leaves the existing geometry. Nearest crossing to xy_in.
        """
        rf = self.rfcontext
        best = None
        a2, b2 = Vector((xy_in.x, xy_in.y)), Vector((xy_out.x, xy_out.y))
        for e in face.edges:
            p = [rf.Point_to_Point2D(Point(to_world(v.co))) for v in e.verts]
            if None in p: continue
            hit = intersect_line_line_2d(a2, b2, Vector((p[0].x, p[0].y)), Vector((p[1].x, p[1].y)))
            if hit is None: continue
            d = (hit - a2).length
            if best is None or d < best[0]: best = (d, e)
        return best[1] if best else None

    def _ps_classify(self, hits, to_world, radius):
        """
        Where the stroke is relative to existing faces (HOTFIX 13A, start position independence).
        Returns (kind, data):
          'free'      -> data = (hits, start_edge, end_edge): stroke part outside existing faces
                         and the boundary edges where it leaves / enters them (None: free end)
          'duplicate' -> data = faces under the whole stroke (same region drawn again)
          'ambiguous' -> data = message (crosses faces in the middle / leaves through an inner edge)
        """
        faces = [self._ps_face_at(xy) for xy, _ in hits]
        covered = [f is not None for f in faces]
        under = [f for f in dict.fromkeys(faces) if f is not None]
        if all(covered):
            return 'duplicate', under
        i0 = covered.index(False)                                   # first point outside faces
        i1 = len(covered) - 1 - covered[::-1].index(False)          # last point outside faces
        if any(covered[i0:i1 + 1]):
            return 'ambiguous', 'the stroke crosses existing faces; end it on the existing geometry or draw it beside it'
        # outside part shorter than the brush radius (e.g. the ends of a stroke redrawn over a
        # strip touch its end edges): the stroke is over the existing faces
        free_px = sum(((b[0] - a[0]).length for a, b in zip(hits[i0:i1 + 1], hits[i0 + 1:i1 + 1])), 0.0)
        if under and free_px < radius:
            return 'duplicate', under
        start_edge = end_edge = None
        if i0 > 0:
            start_edge = self._ps_crossing_edge(faces[i0 - 1], hits[i0 - 1][0], hits[i0][0], to_world)
        if i1 < len(hits) - 1:
            end_edge = self._ps_crossing_edge(faces[i1 + 1], hits[i1 + 1][0], hits[i1][0], to_world)
        for e in (start_edge, end_edge):
            if e is not None and len(e.link_faces) != 1:
                return 'ambiguous', 'the stroke leaves the existing faces through an inner edge'
        if (i0 > 0 and start_edge is None) or (i1 < len(hits) - 1 and end_edge is None):
            return 'ambiguous', 'could not find where the stroke leaves the existing faces'
        return 'free', (hits[i0:i1 + 1], start_edge, end_edge)

    @RFWidget.on_action('PolyStrips stroke')
    @RFTool.dirty_when_done
    def new_brushstroke(self):
        """
        A stroke on the source becomes a quad strip built in world space (strip_ops): width by
        the size method (brush / snapped to the attached edges / fixed world distance), corners
        where the stroke bends more than the split angle, attachment to boundary edges or faces
        at its ends, or alongside a chain of boundary edges.

        HOTFIX 13A: the part of the stroke over existing faces is not built again; the strip
        attaches where the stroke leaves / enters them (any start position: strip end, strip
        interior, a face, ...). A stroke entirely over existing faces selects them instead of
        duplicating them; one crossing faces in the middle is rejected. The result is validated
        (topology_check) and rolled back with feedback when it is not clean.
        """
        rf = self.rfcontext
        widget = self.rfwidgets['brushstroke']
        radius = widget.radius
        stroke2D = process_stroke_filter(list(widget.stroke2D))
        hits = [(xy, rf.raycast_sources_Point2D(xy, correct_mirror=False)[0]) for xy in stroke2D]
        hits = [(xy, p) for xy, p in hits if p is not None and not rf.is_point_on_mirrored_side(p)]
        if len(hits) < 2: return
        to_world, to_local, project, normal = self._ps_space()
        method = options['polystrips size method']
        bm = rf.rftarget.bme

        chain = None
        if options['polystrips alongside']:
            chain_edges = self._ps_alongside_edges([xy for xy, _ in hits], radius)
            chain = strip_ops.edge_chain(chain_edges) if chain_edges else None
        start = end = None
        if not chain:
            kind, data = self._ps_classify(hits, to_world, radius * self.drawing.get_dpi_mult())
            if kind == 'duplicate':
                rf.undo_push('select existing strip')
                rf.select([rf.rftarget._wrap_bmface(f) for f in data], supparts=False)
                self._ps_reject('faces already exist under the whole stroke: selected them, nothing was created')
                return
            if kind == 'ambiguous':
                self._ps_reject(data)
                return
            hits, start, end = data
            if len(hits) < 2:
                self._ps_reject('the stroke is too short outside the existing faces')
                return
            xy0, xy1 = hits[0][0], hits[-1][0]
            # a free end near a boundary edge (within the brush) attaches to it, as before
            if start is None: start = self._ps_boundary_edge_at(xy0, radius)
            if end is None: end = self._ps_boundary_edge_at(xy1, radius)
            if end is start: end = None

        pts = [Vector(p) for _, p in hits]
        rf.undo_push('stroke')
        pix = self._ps_pixel_size(hits[0][0], pts[0]) or 0.0
        brush_width = 2 * radius * self.drawing.get_dpi_mult() * pix if pix else 0.0
        width = options['polystrips fixed width'] * rf.unit_scaling_factor if method == 'FIXED' else brush_width
        try:
            if chain:
                if method == 'SNAPPED': width = brush_width
                mid = pts[len(pts) // 2]
                res = strip_ops.alongside(bm, chain, width=width, side_hint=mid, project=project,
                                          normal=normal, to_world=to_world, to_local=to_local)
            else:
                res = strip_ops.build(bm, pts, width=width, project=project, normal=normal,
                                      to_world=to_world, to_local=to_local,
                                      split_angle=options['polystrips split angle'],
                                      start_edge=start, end_edge=end, size_method=method)
            faces = res['faces']
        except mesh_ops.MeshOpError as e:
            rf.undo_cancel()
            self._ps_reject(str(e))
            return
        problems = self._ps_validate(faces, to_world)
        if problems:
            rf.undo_cancel()                                     # nothing broken is left behind
            self._ps_reject(f'not created: {problems[0]}')
            return
        rf.select([rf.rftarget._wrap_bmface(f) for f in faces], supparts=False)

    def _ps_alongside_edges(self, stroke2D, radius):
        rf = self.rfcontext
        edges, near = [], 0
        for xy in stroke2D:
            bme, _ = rf.accel_nearest2D_edge(point=xy, max_dist=radius * 1.5)
            if bme is not None and len(bme.link_faces) == 1:
                near += 1
                e = mesh_ops.unwrap(bme)
                if e not in edges: edges.append(e)
        if len(edges) < 2 or near < 0.6 * len(stroke2D): return None
        return edges

    def _ps_rebuild_selected(self, *, count=None, delta=None, width_factor=None, label):
        """Segment count / width of the selected strips, rebuilt in world space (strip_ops)."""
        rf = self.rfcontext
        if not self.strips: return
        to_world, to_local, project, normal = self._ps_space()
        rf.undo_push(label, repeatable=True)
        changed, refused = 0, 0
        bm = rf.rftarget.bme
        for strip in list(self.strips):
            faces = [mesh_ops.unwrap(f) for f in strip.bmf_strip]
            if not all(f.is_valid for f in faces): continue
            kw = {}
            if count is not None or delta is not None:
                kw['count'] = max(1, count if count is not None else len(faces) + delta)
            if width_factor is not None:
                left, right = strip_ops.strip_rails(faces)
                ws = [(to_world(a.co) - to_world(b.co)).length for a, b in zip(left, right)]
                kw['width'] = sum(ws) / len(ws) * width_factor
            try:
                out = strip_ops.rebuild(bm, faces, project=project, normal=normal,
                                        to_world=to_world, to_local=to_local, **kw)
                if self._ps_validate(out['faces'], to_world):
                    raise strip_ops.StripError('the changed strip would not be clean topology')
                changed += 1
                rf.select([rf.rftarget._wrap_bmface(f) for f in out['faces']], supparts=False, only=False)
            except strip_ops.StripError as e:
                refused += 1
                dprint(f'PolyStrips: {e}')
        if refused and hasattr(rf, 'show_overlay'):
            rf.show_overlay('error', 'Segment count: only strips whose sides are not attached can change', rf.ERROR_MESSAGE_DURATION)
        if not changed:
            rf.undo_cancel()
        rf.dirty()

    def change_width(self, factor):
        self._ps_rebuild_selected(width_factor=factor, label='change strip width')

    def clear_count_data(self):
        self.count_data = {
            'delta': 0,
            'delta adjust': 0,
            'update fns': [],
            'nfaces': [],
            'splines': [],
            'points': [],
        }

    def setup_change_count(self):
        # (RF3 prepared per-strip curve refits here; strips are now rebuilt by strip_ops.rebuild)
        self.clear_count_data()

    @RFTool.dirty_when_done
    def change_count(self, *, count=None, delta=None):
        '''
        Segment count of the selected strips (RF4 rule: only strips whose sides are free). The
        strips are rebuilt in world space along their center curve with even spacing.
        '''
        self._ps_rebuild_selected(count=count, delta=delta, label='change segment count')
