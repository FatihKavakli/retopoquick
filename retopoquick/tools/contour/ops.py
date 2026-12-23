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

import math
from itertools import chain

import bpy
from mathutils import Matrix

from ...core.tool import RQTool

from ...lib.boundvar import BoundBool
from ...lib.utils import max_index, iter_pairs
from ...lib.maths import Point, Point2D, Vec, Plane
from ...geometry import mesh_ops
from ...lib.debug import dprint
from ...config.options import options
from ...geometry import contour_ops, source_query

from .utils import (
    Contour_Loop,
    find_loops, find_strings, find_parallel_loops,
    loop_plane, loop_length, string_length,
    edges_between_loops,
)


class Contour_Ops:
    _ct_surface_shared = None
    _ct_crawl_cache = []            # [(key, crawl)], the last few sections (count changes recompute the same one)

    # ------------------------------------------------------------------ section methods (M14)

    def _ct_surface(self):
        '''World-space triangles + BVH of the snappable sources, cached while their transforms hold.'''
        rf = self.rfcontext
        srcs = [rfs for rfs in rf.rfsources if rf.get_rfsource_snap(rfs)]
        # (shared source arrays; the surface is kept across tool contexts: the context is rebuilt after
        # each Blender undo, and building the BVH of a dense source took seconds each time)
        from ...core.parts.sources import source_arrays, source_arrays_key
        key = tuple(source_arrays_key(rfs.obj) for rfs in srcs)
        cached = Contour_Ops._ct_surface_shared
        if cached and cached[0] == key: return cached[1]
        parts = [source_arrays(rfs.obj, normals=False)[:2] for rfs in srcs]
        bvh = source_query.shared_bvh([rfs.obj for rfs in srcs])       # (built already, for snapping)
        surface = contour_ops.Surface.from_parts(parts, bvh) if parts else None
        Contour_Ops._ct_surface_shared = (key, surface)
        return surface

    def _ct_view_rays(self, stroke2D):
        '''Fast: view rays through the stroke centre and its two sample dots.'''
        if not stroke2D: return []
        xy0, xy1 = stroke2D
        c = xy0 + (xy1 - xy0) / 2
        d = (xy1 - xy0)
        if d.length < 1e-6: return []
        d = d / d.length * self.rfcontext.drawing.scale(options['contours fast sample width'])
        rays = []
        for xy in (c, c - d, c + d):
            r = self.rfcontext.Point2D_to_Ray(xy)
            if r: rays.append((Point(r.o), Vec(r.d)))
        return rays

    def _ct_crawl(self, ray, plane, *, stroke2D=None):
        '''
        The source section by `plane` near `ray` with the chosen method (Walk / SDF / Fast,
        rfmesh/contour_ops.py), in RF3's crawl format [(face before, point, face after)]: the
        first entry's face is None for an open section.
        '''
        rf = self.rfcontext
        method = options['contours method']
        surface = self._ct_surface()
        if surface is None: return []
        sk = Contour_Ops._ct_surface_shared[0] if Contour_Ops._ct_surface_shared else None   # (the sources' geometry and transforms)
        key = (sk, method, options['contours sdf grid size'], options['contours sdf subdivisions'],
               options['contours fast rays'], options['contours fast ray depth'], options['contours refinement'],
               tuple(ray.o), tuple(ray.d), tuple(plane.o), tuple(plane.n),
               tuple(tuple(p) for p in stroke2D) if stroke2D else None)
        for k, crawl in Contour_Ops._ct_crawl_cache:
            if k == key: return list(crawl)
        crawl = self._ct_crawl_compute(ray, plane, method, surface, stroke2D)
        if crawl:
            Contour_Ops._ct_crawl_cache = ([(key, crawl)] + Contour_Ops._ct_crawl_cache)[:6]
        return list(crawl)

    def _ct_crawl_compute(self, ray, plane, method, surface, stroke2D):
        rf = self.rfcontext
        hit = rf.raycast_sources_Ray(ray)
        start = hit[0] if hit and hit[0] is not None else plane.o
        try:
            pts, closed, info = contour_ops.section(
                surface, method, plane.o, plane.n, start,
                grid_size=options['contours sdf grid size'] * rf.unit_scaling_factor,
                subdivisions=options['contours sdf subdivisions'],
                outward=-Vec(ray.d),
                view_rays=self._ct_view_rays(stroke2D),
                fast_rays=options['contours fast rays'],
                ray_depth=options['contours fast ray depth'],
                refinement=options['contours refinement'],
            )
        except contour_ops.ContourError as e:
            dprint(f'Contours ({method}): {e}')
            if hasattr(rf, 'show_overlay'):
                rf.show_overlay('error', f'Contour ({method}): {e}', rf.ERROR_MESSAGE_DURATION)
            return []
        self.ct_last_info = dict(info, method=method, closed=closed)
        mark = True if closed else None
        return [(mark if i == 0 else True, Point(p), True) for i, p in enumerate(pts)]

    @RQTool.dirty_when_done
    def twist_selected(self, steps):
        '''Twist the selected loops along their section by `steps` vertex steps (RF4: Shift Scroll / Alt T).'''
        rf = self.rfcontext
        loops = find_loops(rf.get_selected_edges())
        if not loops: return
        rf.undo_push('twist contours')
        moved = 0
        for loop in loops:
            cl = Contour_Loop(loop, True)
            xy = rf.Point_to_Point2D(cl.plane.o)
            ray = rf.Point2D_to_Ray(xy) if xy else None
            if not ray: continue
            crawl = self._ct_crawl(ray, cl.plane)
            if not crawl: continue
            pts = [c for _, c, _ in crawl]
            closed = crawl[0][0] is not None
            new = contour_ops.twist(pts, closed, [v.co for v in loop], steps)
            for v, p in zip(loop, new):
                v.co = p
                rf.snap_vert(v)
            moved += 1
        if not moved: rf.undo_cancel()

    @RQTool.dirty_when_done
    def new_cut(self, ray, plane, count=None, walk_to_plane=True, check_hit=None, perform_nonmanifold_check=None, stroke2D=None):
        self.pts = []
        self.cut_pts = []
        self.cuts = []
        self.connected = False

        crawl = self._ct_crawl(ray, plane, stroke2D=stroke2D)
        if not crawl: return

        # get crawl data (over source)
        pts = [c for (f0,c,f1) in crawl]
        connected_preclip = crawl[0][0] is not None
        center = Point.average(pts)
        pts,connected = self.rfcontext.clip_pointloop(pts, connected_preclip)
        if not pts: return

        self.rfcontext.undo_push('cut')

        cl_cut = Contour_Loop(pts, connected)
        self.cuts = [cl_cut]
        self.cut_pts = pts
        self.connected = connected
        sel_edges = self.rfcontext.get_selected_edges()

        if check_hit:
            # if ray hits target, include the loops, too!
            visible_faces = self.rfcontext.visible_faces()
            hit_face,_ = self.rfcontext.nearest2D_face(point=check_hit, faces=visible_faces)
            if hit_face and hit_face.is_quad():
                # considering loops only at the moment
                edges = hit_face.edges
                eseqs = [self.rfcontext.get_quadwalk_edgesequence(edge) for edge in edges]
                eloops = [eseq.get_edges() if len(eseq) else None for eseq in eseqs]
                cloops = [Contour_Loop(eseq.get_verts(), eseq.is_loop()) if eseq else None for eseq in eseqs]

                # use loop that is most parallel to cut
                norm = cl_cut.plane.n
                idx0 = max_index([abs(norm.dot(cloop.plane.n)) if cloop else -1 for cloop in cloops])
                idx1 = (idx0 + 2) % 4
                sel_edges |= set(eloops[idx0]) | set(eloops[idx1])

        sel_loop_pos,sel_loop_neg = None,None
        sel_string_pos,sel_string_neg = None,None

        if connected:
            # find two closest selected loops, one on each side
            sel_loops = find_loops(sel_edges)
            # find loops running parallel to selection
            par_loops = [ploop for loop in sel_loops for ploop in find_parallel_loops(loop)]

            sel_loop_planes = [(loop, loop_plane(loop)) for loop in sel_loops]
            par_loop_planes = [(loop, loop_plane(loop)) for loop in par_loops]

            def get_closest(loop_planes, positive):
                nonlocal center, plane
                mult = 1 if positive else -1
                loops = sorted([
                    # loop, distance to loop, segment count of loop, loop circumference
                    #(loop, plane.distance_to(p.o), len(loop), loop_length(loop))
                    (loop, (loop_plane.o - center).length, len(loop), loop_length(loop))
                    for loop,loop_plane in loop_planes if plane.side(loop_plane.o)*mult > 0
                    ], key=lambda data:data[1])
                return next(iter(loops), None)
            # (loop, plane.distance_to(p.o), len(loop), loop_length(loop))
            # for loop,p in zip(sel_loops, sel_loop_planes) if plane.side(p.o) > 0

            sel_loop_pos = get_closest(sel_loop_planes, True)
            sel_loop_neg = get_closest(sel_loop_planes, False)
            par_loop_pos = get_closest(par_loop_planes, True)
            par_loop_neg = get_closest(par_loop_planes, False)

            # if we've got only one selected loop, see if any parallel loops are closer
            if sel_loop_pos and par_loop_pos:
                if par_loop_pos[1] < sel_loop_pos[1]:
                    sel_loop_pos = par_loop_pos
            if sel_loop_neg and par_loop_neg:
                if par_loop_neg[1] < sel_loop_neg[1]:
                    sel_loop_neg = par_loop_neg

            if sel_loop_pos and sel_loop_neg:
                if sel_loop_pos[2] != sel_loop_neg[2]:
                    # selected loops do not have same count of vertices
                    # choosing the closer loop
                    if sel_loop_pos[1] < sel_loop_neg[1]:
                        sel_loop_neg = None
                    else:
                        sel_loop_pos = None
        else:
            # find two closest selected strings, one on each side
            sel_strings = find_strings(sel_edges)
            parallel_strings = [pstring for string in sel_strings for pstring in find_parallel_loops(string, False)]
            sel_strings += parallel_strings

            sel_string_planes = [loop_plane(string) for string in sel_strings]
            sel_strings_pos = sorted([
                (string, plane.distance_to(p.o), len(string), string_length(string))
                for string,p in zip(sel_strings, sel_string_planes) if plane.side(p.o) > 0
                ], key=lambda data:data[1])
            sel_strings_neg = sorted([
                (string, plane.distance_to(p.o), len(string), string_length(string))
                for string,p in zip(sel_strings, sel_string_planes) if plane.side(p.o) < 0
                ], key=lambda data:data[1])
            sel_string_pos = next(iter(sel_strings_pos), None)
            sel_string_neg = next(iter(sel_strings_neg), None)
            if sel_string_pos and sel_string_neg:
                if sel_string_pos[2] != sel_string_neg[2]:
                    # selected strings do not have same count of vertices
                    # choosing the closer string
                    if sel_string_pos[1] < sel_string_neg[1]:
                        sel_string_neg = None
                    else:
                        sel_string_pos = None

        if not count:
            count = self._var_init_count.value
            if connected != connected_preclip:
                count = int(math.ceil(count / 2)) + 1
        #count = count or self.get_count()
        count = sel_loop_pos[2] if sel_loop_pos else sel_loop_neg[2] if sel_loop_neg else count
        count = sel_string_pos[2] if sel_string_pos else sel_string_neg[2] if sel_string_neg else count

        if count <= 2:
            # too few verts for a cut!  need at least 3
            # possible fix for issue #856
            return

        if connected:
            cl_pos = Contour_Loop(sel_loop_pos[0], True) if sel_loop_pos else None
            cl_neg = Contour_Loop(sel_loop_neg[0], True) if sel_loop_neg else None
        else:
            cl_pos = Contour_Loop(sel_string_pos[0], False) if sel_string_pos else None
            cl_neg = Contour_Loop(sel_string_neg[0], False) if sel_string_neg else None

        if cl_pos: self.cuts += [cl_pos]
        if cl_neg: self.cuts += [cl_neg]

        if connected:
            if cl_pos and cl_neg:
                verts0 = list(cl_pos.verts)
                verts1 = list(cl_neg.verts)
                v0 = verts0[0]
                offset = None
                for i,v1 in enumerate(verts1):
                    if v0.share_edge(v1): offset = i
                if offset is not None:
                    verts1 = verts1[offset:] + verts1[:offset]
                    if verts0[1].share_edge(verts1[-1]):
                        verts1 = [verts1[0]] + list(reversed(verts1[1:]))

                    new_edges = []
                    def split_face(v0, v1):
                        nonlocal new_edges
                        f0 = next(iter(v0.shared_faces(v1)), None)
                        if not f0:
                            self.rfcontext.alert_user('The new cut could not be connected: two of its vertices do not share a face. The cut was undone; try cutting the loop at a different place.', title='Contour', level='warning')
                            self.rfcontext.undo_cancel()
                            return
                        f1 = f0.split(v0, v1)
                        new_edges.append(f0.shared_edge(f1))

                    nvs = []
                    for v0,v2 in zip(verts0, verts1):
                        e1 = v0.shared_edge(v2)
                        assert e1
                        intersection = cl_cut.plane.line_intersection(v0.co, v2.co)
                        v0,v2 = e1.verts
                        e0,v1 = e1.split()
                        assert v0 in e0.verts
                        assert v2 in e1.verts
                        v1.co = intersection
                        self.rfcontext.snap_vert(v1)
                        nvs.append(v1)

                    for v0,v1 in iter_pairs(nvs, wrap=True):
                        split_face(v0, v1)

                    self.rfcontext.select(new_edges)
                    #self.update()

                    return

                cl_neg.align_to(cl_pos)
                cl_cut.align_to(cl_pos)
                if options['contours uniform']:
                    step_size = cl_cut.circumference / count
                    dists = [0] + [step_size for i in range(count-1)]
                else:
                    lc,lp,ln = cl_cut.circumference,cl_pos.circumference,cl_neg.circumference
                    dists = [0] + [lc * (d0/lp + d1/ln)/2 for d0,d1 in zip(cl_pos.dists,cl_neg.dists)]
                    dists = dists[:-1]
            elif cl_pos:
                cl_cut.align_to(cl_pos)
                if options['contours uniform']:
                    step_size = cl_cut.circumference / count
                    dists = [0] + [step_size for i in range(count-1)]
                else:
                    lc,lp = cl_cut.circumference,cl_pos.circumference
                    dists = [0] + [lc * (d/lp) for d in cl_pos.dists]
                    dists = dists[:-1]
            elif cl_neg:
                cl_cut.align_to(cl_neg)
                if options['contours uniform']:
                    step_size = cl_cut.circumference / count
                    dists = [0] + [step_size for i in range(count-1)]
                else:
                    lc,ln = cl_cut.circumference,cl_neg.circumference
                    dists = [0] + [lc * (d/ln) for d in cl_neg.dists]
                    dists = dists[:-1]
            else:
                step_size = cl_cut.circumference / count
                dists = [0] + [step_size for i in range(count-1)]
        else:
            if cl_pos and cl_neg:
                cl_neg.align_to(cl_pos)
                cl_cut.align_to(cl_pos)
                lc,lp,ln = cl_cut.circumference,cl_pos.circumference,cl_neg.circumference
                dists = [0] + [0.999 * lc * (d0/lp + d1/ln)/2 for d0,d1 in zip(cl_pos.dists,cl_neg.dists)]
            elif cl_pos:
                cl_cut.align_to(cl_pos)
                lc,lp = cl_cut.circumference,cl_pos.circumference
                dists = [0] + [0.999 * lc * (d/lp) for d in cl_pos.dists]
            elif cl_neg:
                cl_cut.align_to(cl_neg)
                lc,ln = cl_cut.circumference,cl_neg.circumference
                dists = [0] + [0.999 * lc * (d/ln) for d in cl_neg.dists]
            else:
                step_size = cl_cut.circumference / (count-1)
                dists = [0] + [0.999 * step_size for i in range(count-1)]
        dists[0] = cl_cut.offset

        # M14 curvature-aware placement for a free loop (no neighbour to match): denser where the
        # section bends, its sharpest corners exact vertices
        positions = None
        if options['contours placement'] == 'CURVATURE' and not (cl_pos or cl_neg):
            try:
                positions = contour_ops.resample(cl_cut.pts, connected, count, placement='CURVATURE',
                                                 corner_angle=options['contours corner angle'])
            except contour_ops.ContourError:
                positions = None

        # where new verts, edges, and faces are stored
        verts,edges,faces = [],[],[]

        if sel_loop_pos and sel_loop_neg:
            edges_between = edges_between_loops(sel_loop_pos[0], sel_loop_neg[0])
            self.rfcontext.delete_edges(edges_between)
        if sel_string_pos and sel_string_neg:
            edges_between = edges_between_loops(sel_string_pos[0], sel_string_neg[0])
            self.rfcontext.delete_edges(edges_between)

        if positions is not None and len(positions) == len(dists):
            for p in positions:
                p = Point(p)
                self.pts += [p]
                verts += [self.rfcontext.new_vert_point(p)]
        else:
            i,dist = 0,dists[0]
            for c0,c1 in cl_cut.iter_pts(repeat=True):
                if c0 == c1: continue
                d = (c1 - c0).length
                while dist - d <= 0:
                    # create new vert between c0 and c1
                    p = c0 + (c1 - c0) * (dist / d)
                    self.pts += [p]
                    verts += [self.rfcontext.new_vert_point(p)]
                    i += 1
                    if i == len(dists): break
                    dist += dists[i]
                dist -= d
                if i == len(dists): break
        assert len(dists)==len(verts), '%d != %d' % (len(dists), len(verts))
        for v0,v1 in iter_pairs(verts, connected):
            edges += [self.rfcontext.new_edge((v0, v1))]

        # M14 Cuts: in-between loops when the new cut extends one selected loop (interpolated
        # between the two, projected onto the source)
        cuts = options['contours cuts']
        one = (cl_pos if not cl_neg else cl_neg) if bool(cl_pos) != bool(cl_neg) else None
        if one is not None and cuts > 0 and None not in verts and len(one.verts) == len(verts):
            project = lambda p: self.rfcontext.nearest_sources_Point(Point(p))[0]
            rows = contour_ops.interpolate_loops([v.co for v in one.verts], [v.co for v in verts], cuts, project=project)
            chain = [list(one.verts)]
            for row in rows:
                rv = [self.rfcontext.new_vert_point(Point(p)) for p in row]
                for v0, v1 in iter_pairs(rv, connected):
                    self.rfcontext.new_edge((v0, v1))
                chain.append(rv)
            chain.append(verts)
            for a, b in zip(chain, chain[1:]):
                self.rfcontext.bridge_vertloop(b, a, connected)
        else:
            if cl_pos: self.rfcontext.bridge_vertloop(verts, cl_pos.verts, connected)
            if cl_neg: self.rfcontext.bridge_vertloop(verts, cl_neg.verts, connected)

        self.rfcontext.select(edges)

        # Get mirror axes.
        mirror_axes = []
        mirror_mod = self.rfcontext.rftarget.mirror_mod
        if mirror_mod:
            if mirror_mod.x: mirror_axes.append(('x', 0))
            if mirror_mod.y: mirror_axes.append(('y', 1))
            if mirror_mod.z: mirror_axes.append(('z', 2))

        # Post-process: snap vertices to symmetry plane if very close.
        if mirror_mod:
            for v in verts:
                co = v.co
                for axis, idx in mirror_axes:
                    # If very close to mirror plane (within 0.0001), snap to it.
                    if abs(co[idx]) < 0.0001:
                        co[idx] = 0.0
                v.co = co

        if perform_nonmanifold_check is None or perform_nonmanifold_check:
            if options['contours non-manifold check'] and not connected and (verts[0].co - verts[-1].co).length < 0.01:
                opt_nonmanifold = '''options['contours non-manifold check']'''
                self.rfcontext.alert_user('\n'.join([
                    'The stroke has cut across a non-manifold edge in the source mesh and results may not be as expected. Please double check your source for duplicate vertices, un-merged symmetry, and holes.',
                    '',
                    '''<label><input type="checkbox" checked="BoundBool(opt_nonmanifold)">Perform this check</label>'''
                ]), level='warning')

        # If one of the endpoints is snapped to the symmetry plane and the other is not,
        # and symmetry is enabled, then snap endpoints to symmetry planes.
        if (verts[0].co - verts[-1].co).length > 0.0001 and mirror_axes:
            # Snap first and last vertices
            v0, v1 = verts[0], verts[-1]
            co0, co1 = v0.co, v1.co
            for i in range(2):
                if co0[i] == 0.0 and co1[i] != 0.0:
                    co1[i] = 0.0
                elif co0[i] != 0.0 and co1[i] == 0.0:
                    co0[i] = 0.0
                else:
                    continue
            v0.co = co0
            v1.co = co1

    @RQTool.dirty_when_done
    def fill(self):
        sel_edges = self.rfcontext.get_selected_edges()
        sel_loops = find_loops(sel_edges)

        if len(sel_loops) != 2:
            self.rfcontext.alert_user('In order to fill, select exactly 2 loops of the same edge count')
            return
        loop0, loop1 = sel_loops
        if len(loop0) != len(loop1):
            self.rfcontext.alert_user('In order to fill, select exactly 2 loops of the same edge count')
            return
        if any(v0.share_edge(v1) for v0 in loop0 for v1 in loop1):
            self.rfcontext.alert_user('In order to fill, the 2 selected loops cannot share an edge')
            return

        self.rfcontext.undo_push('fill')
        cl_pos = Contour_Loop(loop0, True)
        cl_neg = Contour_Loop(loop1, True)
        cl_neg.align_to_with_perpendiculars(cl_pos)
        faces = self.rfcontext.bridge_vertloop(cl_neg.verts, cl_pos.verts, True)
        #self.dirty()
        #self.rfcontext.select(faces)

    @RQTool.dirty_when_done
    def change_count(self, *, count=None, delta=None):
        assert count is not None or delta is not None, 'Contours.change_count: Must specify either count or delta!'
        sel_edges = self.rfcontext.get_selected_edges()
        loops = find_loops(sel_edges)
        strings = find_strings(sel_edges)
        if len(loops) == 1 and len(strings) == 0:
            self._change_loop_count(loops[0], count=count, delta=delta)
        elif len(strings) == 1 and len(loops) == 0:
            self._change_string_count(strings[0], count=count, delta=delta)
        else:
            print('Contours.change_count: expected either 1 loop+0 strings or 1 string+0 loops, but found %d loops and %d strings' % (len(loops), len(strings)))

    def _change_loop_count(self, loop, *, count=None, delta=None):
        count_cur = len(loop)
        if count is not None: count_new = count
        else: count_new = count_cur + delta
        count_new = max(3, count_new)
        if count_cur == count_new: return
        if any(len(v.link_edges) != 2 for v in loop): return
        ray, plane = self._ct_count_place(loop, True)
        self.rfcontext.delete_edges(e for v in loop for e in v.link_edges)
        self.new_cut(ray, plane, walk_to_plane=True, count=count_new)
        self._ct_count_remember(ray, plane)

    def _change_string_count(self, string, *, count=None, delta=None):
        count_cur = len(string)
        if count is not None: count_new = count
        else: count_new = count_cur + delta
        count_new = max(3, count_new)
        if count_cur == count_new: return
        if any(len(v.link_edges) != 2 for v in string[1:-1]):
            print('Contours._change_string_count: string is connected to other geometry')
            return
        if any(len(v.link_edges) != 1 for v in string[:1] + string[-1:]):
            print('Contours._change_string_count: string is connected to other geometry')
            return
        ray, plane = self._ct_count_place(string, False)
        self.rfcontext.delete_edges(e for v in string for e in v.link_edges)
        self.new_cut(ray, plane, walk_to_plane=True, count=count_new, perform_nonmanifold_check=False)
        self._ct_count_remember(ray, plane)

    def _ct_count_place(self, verts, connected):
        '''The plane and ray to cut the loop / string again with: the ones of the previous count change
        when it made this loop (so the section is the same one: cached, and the loop does not drift as
        its plane is fitted again to the new vertices at every step), else fitted to it.'''
        memo = getattr(self, '_ct_count_memo', None)
        vs = frozenset(mesh_ops.unwrap(v) for v in verts)
        if memo is not None and memo[0] == vs: return memo[1], memo[2]
        cl = Contour_Loop(verts, connected)
        avg = Point.average(v.co for v in verts)
        return self.rfcontext.Point2D_to_Ray(self.rfcontext.Point_to_Point2D(avg)), cl.plane

    def _ct_count_remember(self, ray, plane):
        verts = {v for e in self.rfcontext.get_selected_edges() for v in e.verts}
        self._ct_count_memo = (frozenset(mesh_ops.unwrap(v) for v in verts), ray, plane) if verts else None




