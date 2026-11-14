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

from ...core.tool import RQTool

from ...lib.bezier import CubicBezierSpline, CubicBezier
from ...lib.debug import dprint
from ...lib.drawing import Drawing, Cursors
from ...lib.profiler import profiler
from ...lib.utils import iter_pairs

from ...core.widget import RQWidget
from ...geometry import build_ops as strip_ops
from ...geometry import trace_ops as stroke_ops
from ...geometry import mesh_ops
from ...geometry import topology_check
from ...lib.maths import Point, Point2D
from ...config.options import options
from .utils import (
    BuildStrip,
    hash_face_pair,
    crawl_strip,
    is_boundaryvert, is_boundaryedge,
    process_stroke_filter, process_stroke_source,
    process_stroke_get_next, process_stroke_get_marks,
    mark_info,
    )


class Build_Ops:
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
        dprint(f'Build: {message}')
        if hasattr(rf, 'show_overlay'):
            rf.show_overlay('error', f'Build: {message}', rf.ERROR_MESSAGE_DURATION)

    def _ps_pixel_size(self, xy, depth_point):
        """World size of one pixel at the depth of `depth_point` (brush sizing)."""
        rf = self.rfcontext
        r0, r1 = rf.Point2D_to_Ray(xy), rf.Point2D_to_Ray(Point2D((xy.x + 1, xy.y)))
        if not r0 or not r1: return None
        d = (Vector(depth_point) - Vector(r0.o)).length
        return (Vector(r0.o) + Vector(r0.d) * d - Vector(r1.o) - Vector(r1.d) * d).length

    def _ps_boundary_edge_at(self, xy, radius, toward=None):
        """
        The boundary (or face-less wire) edge a free stroke end attaches to, or None. Junction aware:
        every boundary / wire edge within the brush is a candidate, not only the single nearest edge
        (at a junction that is often an inner edge, and the end used to stay unattached). Candidates
        are ranked by screen distance and by how squarely they sit across the stroke direction
        `toward` (a strip continues through an edge, not along it).
        """
        rf = self.rfcontext
        vis = rf.get_accel_visible()
        if not vis: return None
        r = rf.drawing.scale(radius)
        P2 = rf.Point_to_Point2D
        p0 = Vector((xy.x, xy.y))
        best = None
        for e in (vis.get_edges(xy, r) or ()):
            if len(e.link_faces) > 1: continue
            a, b = (P2(v.co) for v in e.verts)
            if a is None or b is None: continue
            a, b = Vector((a.x, a.y)), Vector((b.x, b.y))
            ab = b - a
            t = 0.0 if ab.length_squared == 0 else max(0.0, min(1.0, (p0 - a).dot(ab) / ab.length_squared))
            d = (a + ab * t - p0).length
            if d > r: continue
            score = d / max(r, 1e-6)
            if toward is not None and toward.length > 1e-6 and ab.length > 1e-6:
                score += 0.75 * abs(ab.normalized().dot(Vector((toward.x, toward.y)).normalized()))
            if best is None or score < best[0]: best = (score, e)
        return mesh_ops.unwrap(best[1]) if best else None

    def _ps_end_directions(self, xys):
        """Stroke direction at its start and end (screen), over a few points."""
        k = min(5, len(xys) - 1)
        return (xys[k] - xys[0]), (xys[-1] - xys[-1 - k])

    def _ps_closes(self, xys, radius):
        """Is the stroke meant to be a ring (circle, ellipse, rounded or irregular closed shape)?"""
        return stroke_ops.closes([Vector((p.x, p.y, 0)) for p in xys], min_tol=radius * self.drawing.get_dpi_mult())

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

    @RQWidget.on_action('PolyStrips stroke')
    @RQTool.dirty_when_done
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
        if getattr(widget, 'stroke3D', None):
            # a pen curve (Snapped): already in the model's space, on the source; no casting from the view
            hits = [(rf.Point_to_Point2D(p), p) for p in widget.stroke3D]
            hits = [(xy, p) for xy, p in hits if xy is not None]
            kept = hits[:1]                                     # (samples under 1 px apart: dropped, as for a stroke)
            for h in hits[1:]:
                if (h[0] - kept[-1][0]).length >= 1.0: kept.append(h)
            hits = kept
        else:
            hits = self._ps_stroke_hits(process_stroke_filter(list(widget.stroke2D)))
        hits = [(xy, p) for xy, p in hits if p is not None and not rf.is_point_on_mirrored_side(p)]
        if len(hits) < 2: return
        to_world, to_local, project, normal = self._ps_space()
        method = options['polystrips size method']
        bm = rf.rftarget.bme

        chain = None
        closed = False
        adjusted = []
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
                # closest valid solution: the longest part of the stroke beside the existing faces
                run = self._ps_longest_free_run(hits)
                if not run:
                    self._ps_reject(data)
                    return
                hits, start, end = run, None, None
                adjusted.append('built only the part beside the existing faces')
            else:
                hits, start, end = data
            if len(hits) < 2:
                self._ps_reject('the stroke is too short outside the existing faces')
                return
            xy0, xy1 = hits[0][0], hits[-1][0]
            # a free stroke whose ends meet (relative to its size) is a ring; otherwise a free end near
            # boundary edges (within the brush) attaches to the best ranked one
            closed = start is None and end is None and self._ps_closes([xy for xy, _ in hits], radius)
            if not closed:
                d0, d1 = self._ps_end_directions([xy for xy, _ in hits])
                if start is None: start = self._ps_boundary_edge_at(xy0, radius, toward=d0)
                if end is None: end = self._ps_boundary_edge_at(xy1, radius, toward=d1)
                if end is start: end = None

        pts = [Vector(p) for _, p in hits]
        if closed: pts = stroke_ops.close_seam(pts)          # the shared, local seam smoothing (Strokes too)
        rf.undo_push('stroke')
        pix = self._ps_pixel_size(hits[0][0], pts[0]) or 0.0
        brush_width = 2 * radius * self.drawing.get_dpi_mult() * pix if pix else 0.0
        width = options['polystrips fixed width'] * rf.unit_scaling_factor if method == 'FIXED' else brush_width
        if chain:
            if method == 'SNAPPED': width = brush_width
            attempts = [dict(label='', chain=[Vector(to_world(v.co)) for v in chain], side=pts[len(pts) // 2], width=width)]
        elif closed:
            attempts = [dict(label=label, pts=pts, start=None, end=None, width=width * f, closed=True)
                        for label, f in (('', 1.0), ('width x0.75', 0.75), ('width x0.5', 0.5))]
        else:
            attempts = self._ps_attempts(pts, start, end, width, to_world, [xy for xy, _ in hits], radius)
        faces, first_error = None, None
        for at in attempts:
            label, w = at['label'], at['width']
            bm = rf.rftarget.bme                                 # (an undo_cancel below replaces it)
            try:
                if at.get('chain'):
                    verts = self._ps_verts_at_world(at['chain'], to_world)
                    if verts is None: raise strip_ops.StripError('the edge chain changed')
                    res = strip_ops.alongside(bm, verts, width=w, side_hint=at['side'], project=project,
                                              normal=normal, to_world=to_world, to_local=to_local)
                else:
                    s_e = self._ps_edge_at_world(at['start'], to_world)
                    e_e = self._ps_edge_at_world(at['end'], to_world)
                    res = strip_ops.build(bm, at['pts'], width=w, project=project, normal=normal,
                                          to_world=to_world, to_local=to_local,
                                          split_angle=options['polystrips split angle'],
                                          start_edge=s_e, end_edge=e_e if e_e is not s_e else None, size_method=method,
                                          closed=at.get('closed', False))
                problems = self._ps_validate(res['faces'], to_world)
                if not problems:
                    faces = res['faces']
                    if label: adjusted.append(label)
                    break
                err = f'not created: {problems[0]}'
            except mesh_ops.MeshOpError as e:
                err = str(e)
            first_error = first_error or err
            rf.undo_cancel()                                     # nothing broken is left behind
            rf.undo_push('stroke')
        if faces is None:
            rf.undo_cancel()
            self._ps_reject(first_error or 'no valid strip for this stroke')
            return
        self.ps_last_adjustment = '; '.join(adjusted)
        if adjusted: dprint(f'PolyStrips: adjusted to the nearest valid strip: {self.ps_last_adjustment}')
        rf.select([rf.rftarget._wrap_bmface(f) for f in faces], supparts=False)

    def _ps_stroke_hits(self, stroke2D):
        '''
        The stroke on the source, staying on the surface it started on: the first sample takes the
        front surface, every next one the surface crossing (along its ray) nearest the previous point.
        Taking the front surface at every sample made a strip jump onto another part / object that
        passed in front of the stroke (it depends on the view).
        '''
        rf = self.rfcontext
        skip_back = rf.ray_ignore_backface_sources()
        out, prev = [], None
        for xy in stroke2D:
            ray = rf.Point2D_to_Ray(xy)
            hs = rf.raycast_sources_Point2D_all(xy)
            if skip_back and ray:
                hs = [h for h in hs if h[1] is None or Vector(h[1]).dot(Vector(ray.d)) <= 0] or hs
            if not hs:
                out.append((xy, None)); continue
            if prev is None: p = hs[0][0]                        # (all hits are sorted nearest first)
            else: p = min(hs, key=lambda h: (Vector(h[0]) - prev).length)[0]
            prev = Vector(p)
            out.append((xy, p))
        return out

    def _ps_longest_free_run(self, hits):
        '''The longest consecutive part of the stroke (screen length) outside existing faces.'''
        runs, cur = [], []
        for h in hits:
            if self._ps_face_at(h[0]) is None:
                cur.append(h)
            elif cur:
                runs.append(cur); cur = []
        if cur: runs.append(cur)
        runs = [r for r in runs if len(r) >= 2]
        if not runs: return None
        return max(runs, key=lambda r: sum((b[0] - a[0]).length for a, b in zip(r, r[1:])))

    def _ps_attempts(self, pts, start, end, width, to_world, stroke2D, radius):
        '''
        The requested strip first, then the nearest valid alternatives (PolyStrips must not just refuse):
        an end not attached, narrower, placed beside the faces it would overlap (alongside their
        boundary), and stopping before the collision. Edges / verts are kept as world positions: an
        undo between attempts replaces the BMesh (element references go stale).
        '''
        mid = lambda e: (Vector(to_world(e.verts[0].co)) + Vector(to_world(e.verts[1].co))) / 2 if e is not None else None
        sm, em = mid(start), mid(end)
        A = lambda label, p=pts, s=sm, e=em, w=width: dict(label=label, pts=p, start=s, end=e, width=w)
        out = [A('')]
        if em is not None: out.append(A('end not attached', e=None))
        if sm is not None: out.append(A('start not attached', s=None))
        if sm is not None and em is not None: out.append(A('ends not attached', s=None, e=None))
        for f in (0.75, 0.5): out.append(A(f'width x{f}', w=width * f))
        # beside the existing faces: alongside the boundary chain the stroke runs over, on the far side
        edges = self._ps_alongside_edges(stroke2D, radius * 2)
        chain = strip_ops.edge_chain(edges) if edges else None
        if chain:
            cw = [Vector(to_world(v.co)) for v in chain]
            fs = {f for v in chain for f in v.link_faces}
            m = cw[len(cw) // 2]
            if fs:
                c = sum((Vector(to_world(v.co)) for f in fs for v in f.verts), Vector()) / sum(len(f.verts) for f in fs)
                out.append(dict(label='placed beside the existing faces', chain=cw, side=m + (m - c), width=width))
        n = len(pts)
        for frac in (0.85, 0.7, 0.55):
            k = max(2, int(n * frac))
            if k < n: out.append(A('stopped before the collision', p=pts[:k], e=None))
        return out

    def _ps_verts_at_world(self, positions, to_world):
        '''The target verts at these world positions (after an undo replaced the BMesh), or None.'''
        bm = self.rfcontext.rftarget.bme
        out = []
        for p in positions:
            v = min(bm.verts, key=lambda v: (Vector(to_world(v.co)) - p).length_squared, default=None)
            if v is None or (Vector(to_world(v.co)) - p).length > 1e-5 * max(1.0, p.length): return None
            out.append(v)
        return out

    def _ps_edge_at_world(self, p, to_world):
        if p is None: return None
        bm = self.rfcontext.rftarget.bme
        return strip_ops.boundary_edge_near(bm.edges, p, 1e-6 + 1e-4 * max(1.0, p.length), to_world, wire=True)

    def _ps_alongside_edges(self, stroke2D, radius):
        rf = self.rfcontext
        edges, near = [], 0
        for xy in stroke2D:
            bme, _ = rf.accel_nearest2D_edge(point=xy, max_dist=radius * 1.5)
            if bme is not None and len(bme.link_faces) <= 1:          # boundary or wire (edge-only) chain
                near += 1
                e = mesh_ops.unwrap(bme)
                if e not in edges: edges.append(e)
        if len(edges) < 2 or near < 0.6 * len(stroke2D): return None
        return edges

    def _ps_rebuild_selected(self, *, count=None, delta=None, width_factor=None, label):
        """Segment count / width of the selected strips, rebuilt in world space (strip_ops)."""
        rf = self.rfcontext
        rings = self._ps_selected_rings()
        if not self.strips and not rings: return
        to_world, to_local, project, normal = self._ps_space()
        rf.undo_push(label, repeatable=True)
        changed, refused = 0, 0
        bm = rf.rftarget.bme
        # closed rings (a closed stroke): no ends, so no strips between junctions; drawn again along
        # their centre line
        for ring in rings:
            kw = {'count': max(4, count if count is not None else len(ring) + delta)} if (count is not None or delta is not None) else {}
            if width_factor is not None:
                kw['width'] = None      # (set below from the ring's own width)
                n = len(ring)
                sh = [next(e for e in ring[i].edges if e in ring[(i + 1) % n].edges) for i in range(n)]
                kw['width'] = sum((to_world(e.verts[0].co) - to_world(e.verts[1].co)).length for e in sh) / n * width_factor
            try:
                out = strip_ops.rebuild_ring(bm, ring, project=project, normal=normal, to_world=to_world, to_local=to_local, **kw)
                if self._ps_validate(out['faces'], to_world):
                    raise strip_ops.StripError('the changed ring would not be clean topology')
                changed += 1
                rf.select([rf.rftarget._wrap_bmface(f) for f in out['faces']], supparts=False, only=False)
            except (strip_ops.StripError, mesh_ops.MeshOpError) as e:
                refused += 1
                dprint(f'PolyStrips ring: {e}')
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

    def _ps_selected_rings(self):
        '''The selected quads that form closed rings (each connected group of selected quads).'''
        sel = [mesh_ops.unwrap(f) for f in self.rfcontext.get_selected_faces() if len(f.verts) == 4]
        left, rings = set(sel), []
        while left:
            f0 = left.pop()
            group, todo = {f0}, [f0]
            while todo:
                f = todo.pop()
                for e in f.edges:
                    for g in e.link_faces:
                        if g in left: left.discard(g); group.add(g); todo.append(g)
            ring = strip_ops.ring_faces(group)
            if ring: rings.append(ring)
        return rings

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

    @RQTool.dirty_when_done
    def change_count(self, *, count=None, delta=None):
        '''
        Segment count of the selected strips (RF4 rule: only strips whose sides are free). The
        strips are rebuilt in world space along their center curve with even spacing.
        '''
        self._ps_rebuild_selected(count=count, delta=delta, label='change segment count')
