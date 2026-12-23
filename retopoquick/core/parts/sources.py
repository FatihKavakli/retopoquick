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

import bpy
import time
from math import isinf, isnan

from ...config.options import visualization, options
from ...lib.maths import BBox
from ...lib.profiler import profiler
from ...lib.debug import dprint
from ...lib.maths import Point, Direction, Normal, Ray, Plane
from ...lib.maths import Point2D
from ...lib.maths_accel import Accel2D
from ...lib.timerhandler import CallGovernor

from ...geometry.mesh import RQSource
from ...geometry.mesh_render import RQMeshRender
from ...geometry.source_query import SourceIndex
from ...geometry import contour_ops, source_query
from ...geometry.snapping import Snapper


# ----------------------------------------------------------------------------- shared source geometry
#
# The tools used to copy every source into a Python BMesh (RQSource) and to intersect it with the
# symmetry planes in Python when their context was built; the context is built again after every
# Blender undo / redo and every return to a RetopoQuick tool. On a million triangles that took
# seconds each time and kept the copies in memory. Now: the source's evaluated triangles as numpy
# arrays, read once per geometry / transform change and shared by everything that needs them
# (symmetry snapping, the mirror display, Contour); queries go through SourceIndex (BVH).

_ARRAYS = {}            # object name -> (key, (V world, T, N or None: not asked for yet))


def _matrix_key(M):
    return tuple(round(v, 7) for row in M for v in row)


def _content_version(obj, depsgraph=None):
    """The source's geometry version, after checking a reported change (source_query: an undo
    reports every object as updated; only a real change gives a new version)."""
    dg = depsgraph or bpy.context.evaluated_depsgraph_get()
    source_query.CACHE.get(obj, dg)
    return source_query.CACHE.content_version(obj.name)


def source_arrays(obj, depsgraph=None, *, normals=True):
    '''(V world (n, 3), T (m, 3), N (m, 3)) of the evaluated source, cached while it is unchanged; N
    may be None without `normals`.'''
    from ...geometry import contour_ops, mirror_viz
    key = (obj.session_uid, obj.data.as_pointer() if obj.data else 0, _matrix_key(obj.matrix_world),
           _content_version(obj, depsgraph))
    hit = _ARRAYS.get(obj.name)
    if hit is not None and hit[0] == key:
        V, T, N = hit[1]
    else:
        dg = depsgraph or bpy.context.evaluated_depsgraph_get()
        eobj = obj.evaluated_get(dg)
        me = eobj.to_mesh()
        try:
            V, T = contour_ops.mesh_arrays(me, obj.matrix_world)
        finally:
            eobj.to_mesh_clear()
        N = None
    if normals and N is None: N = mirror_viz.triangle_normals(V, T)
    _ARRAYS[obj.name] = (key, (V, T, N))
    return V, T, N


def source_arrays_key(obj):
    return (obj.name, obj.session_uid, obj.data.as_pointer() if obj.data else 0, _matrix_key(obj.matrix_world),
            _content_version(obj))


def clear_source_arrays(keep_names=None):
    for name in list(_ARRAYS):
        if keep_names is None or name not in keep_names: del _ARRAYS[name]


_surface = None

def shared_surface(rf):
    '''(key, contour_ops.Surface or None) of the snappable sources in world space, for the tools that cut sections.
    Kept across tool contexts: the context is rebuilt after each Blender undo, a dense source takes seconds.'''
    global _surface
    srcs = [rfs.obj for rfs in rf.rfsources if rf.get_rfsource_snap(rfs)]
    key = tuple(source_arrays_key(ob) for ob in srcs)
    if _surface is None or _surface[0] != key:
        parts = [source_arrays(ob, normals=False)[:2] for ob in srcs]
        bvh = source_query.shared_bvh(srcs)
        _surface = (key, contour_ops.Surface.from_parts(parts, bvh) if parts else None)
    return _surface


class SourceRef:
    '''A source object for the tools (what they used RQSource for), without a copy of its mesh.'''

    def __init__(self, obj):
        self.obj = obj

    def get_obj_name(self):
        return self.obj.name

    def get_bbox(self):
        M = self.obj.matrix_world
        return BBox(from_object=self.obj, xform_point=lambda p: Point(M @ Point(p)))

    def get_local_bbox(self, w2l_point):
        M = self.obj.matrix_world
        return BBox(from_object=self.obj, xform_point=lambda p: w2l_point(Point(M @ Point(p))))

    def plane_intersection(self, plane):
        '''World-space segments (p0, p1) where the source crosses the plane.'''
        from ...geometry import mirror_viz
        V, T, N = source_arrays(self.obj)
        segs = mirror_viz.plane_segments(V, T, N, tuple(plane.o), tuple(plane.n))
        return [(Point(a), Point(b)) for a, b in segs]

    def raycast(self, ray):
        '''(the BMesh copy's ray cast, for code that still asks a single source)'''
        hit = SourceIndex([self.obj], context=bpy.context).raycast(ray.o, ray.d, ray.max)
        if hit is None: return (None, None, None, None)
        return (Point(hit.location), Normal(hit.normal), hit.face_index, hit.distance)

    def __getattr__(self, name):
        # anything else RQSource had (plane crawling, ...): built on first use, kept for this object
        if name.startswith('__') or name == '_full': raise AttributeError(name)
        if self.__dict__.get('_full') is None:
            print(f'RetopoQuick: building a mesh copy of {self.obj.name} for {name}')
            self.__dict__['_full'] = RQSource.new(self.obj)
        return getattr(self.__dict__['_full'], name)


class LazySymmetryAccel:
    '''One of the three symmetry plane accelerations (source edges on the plane, in target space),
    computed the first time symmetry snapping needs them (never without a Mirror modifier).'''

    _cache = {}         # index -> (key, accel): each plane computed when its axis is first used

    def __init__(self, ctx, index):
        self.ctx, self.index, self._accel = ctx, index, None

    def get_edges(self, *args, **kwargs):
        if self._accel is None:
            self._accel = LazySymmetryAccel.build(self.ctx, self.index)
        return self._accel.get_edges(*args, **kwargs)

    @staticmethod
    def build(ctx, index):
        '''The acceleration of one plane (0: xy, 1: xz, 2: yz); kept while the sources' geometry and
        the target's transform hold (also across tool contexts: Blender's undo / redo rebuild them).'''
        rft = ctx.rftarget
        key = (tuple(source_arrays_key(rfs.obj) for rfs in ctx.rfsources), _matrix_key(rft.obj.matrix_world))
        hit = LazySymmetryAccel._cache.get(index)
        if hit is not None and hit[0] == key: return hit[1]
        w2l_point = rft.w2l_point
        plane, proj = (
            (rft.get_xy_plane(), lambda p, _: [Point2D((p.x, p.y))]),
            (rft.get_xz_plane(), lambda p, _: [Point2D((p.x, p.z))]),
            (rft.get_yz_plane(), lambda p, _: [Point2D((p.y, p.z))]),
        )[index]
        edges = [(w2l_point(v0), w2l_point(v1)) for rfs in ctx.rfsources for (v0, v1) in rfs.plane_intersection(plane)]
        accel = Accel2D.simple_edges('RQSource edges', edges, proj)
        LazySymmetryAccel._cache[index] = (key, accel)
        return accel


class RQContext_Sources:
    '''
    functions to work on all source meshes (RQSource)
    '''

    @profiler.function
    def setup_sources(self):
        ''' find all valid source objects, which are mesh objects that are visible and not active '''
        print('  rfsources...')
        self.rfsources = [RQSource.new(src) for src in self.get_sources()]
        # surface queries (raycast / nearest / occlusion) go through the shared query engine;
        # RQSource BMeshes remain for drawing and for Contours' face crawling
        print('  source query index...')
        self.source_index = SourceIndex([rfs.obj for rfs in self.rfsources], context=bpy.context)
        def ray(xy):
            r = self.Point2D_to_Ray(xy, min_dist=self.drawing.space.clip_start)
            return r.o, r.d
        self.snapper = Snapper(self.source_index, to_screen=self.Point_to_Point2D, ray=ray)
        self._last_snap = None
        print('  bboxes...')
        self.sources_bbox = BBox.merge(rfs.get_bbox() for rfs in self.rfsources)
        dprint('%d sources found' % len(self.rfsources))
        opts = visualization.get_source_settings()
        print('  drawing...')
        self.rfsources_draw = [RQMeshRender.new(rfs, opts) for rfs in self.rfsources]
        dprint('%d sources found' % len(self.rfsources))
        print('  done!')
        self._detected_bad_normals = False
        self._warned_bad_normals = False

    @profiler.function
    def setup_sources_symmetry(self):
        # (computed on first use: only symmetry snapping with a Mirror modifier needs them)
        self.rftarget.set_symmetry_accel(*(LazySymmetryAccel(self, i) for i in range(3)))

    ###################################################
    # snap settings

    snap_sources = {}

    @staticmethod
    def set_source_snap(name, val):
        RQContext_Sources.snap_sources[name] = val

    def get_rfsource_snap(self, rfsource):
        n = rfsource.get_obj_name()
        return self.snap_sources.get(n, True)

    ###################################################
    # ray casting functions

    def raycast_sources_Ray(self, ray:Ray, *, correct_mirror=None, ignore_backface=None):
        if correct_mirror is None: correct_mirror = options['symmetry mirror input']
        ignore_backface = self.ray_ignore_backface_sources() if ignore_backface is None else ignore_backface
        hit = self.source_index.raycast(ray.o, ray.d, ray.max, ignore_backface=ignore_backface)
        if hit is None or isinf(hit.distance) or isnan(hit.distance):   # issue #1062
            return (None, None, None, None)
        bp, bn = Point(hit.location), Normal(hit.normal)
        if correct_mirror and bp and bn: bp, bn = self.mirror_point_normal(bp, bn)
        return (bp, bn, hit.face_index, hit.distance)

    def raycast_sources_Ray_all(self, ray:Ray):
        return [
            (Point(h.location), Normal(h.normal), h.face_index, h.distance)
            for h in self.source_index.raycast_all(ray.o, ray.d, ray.max)
        ]

    def raycast_sources_Point2D(self, xy:Point2D, *, correct_mirror=None, ignore_backface=None):
        if xy is None: return None,None,None,None
        return self.raycast_sources_Ray(self.Point2D_to_Ray(xy, min_dist=self.drawing.space.clip_start), correct_mirror=correct_mirror, ignore_backface=ignore_backface)

    def raycast_sources_Point2D_all(self, xy:Point2D):
        if xy is None: return []      # callers iterate hits (a 4-tuple of None looked like 4 hits)
        return self.raycast_sources_Ray_all(self.Point2D_to_Ray(xy, min_dist=self.drawing.space.clip_start))

    def raycast_sources_mouse(self, *, correct_mirror=None, ignore_backface=None):
        return self.raycast_sources_Point2D(self.actions.mouse, correct_mirror=correct_mirror, ignore_backface=ignore_backface)

    def raycast_sources_Point(self, xyz:Point, *, correct_mirror=None, ignore_backface=None):
        if xyz is None: return None,None,None,None
        xy = self.Point_to_Point2D(xyz)
        return self.raycast_sources_Point2D(xy, correct_mirror=correct_mirror, ignore_backface=ignore_backface)


    ###################################################
    # nearest surface point (snapping) functions

    def nearest_sources_Point(self, point:Point, max_dist=float('inf')): #sys.float_info.max):
        # world-space nearest point; exact also for non-uniformly scaled sources
        hit = self.source_index.nearest(point, max_dist)
        if hit is None: return (None, None, None, None)
        return (Point(hit.location), Normal(hit.normal), hit.face_index, hit.distance)


    ###################################################
    # plane intersection

    def plane_intersection_crawl(self, ray:Ray, plane:Plane, walk_to_plane=False):
        bp,bn,bi,bd,bo = None,None,None,None,None
        for rfsource in self.rfsources:
            if not self.get_rfsource_snap(rfsource): continue
            hp,hn,hi,hd = rfsource.raycast(ray)
            if bp is None or (hp is not None and hd < bd):
                bp,bn,bi,bd,bo = hp,hn,hi,hd,rfsource
        if not bo: return []
        return bo.plane_intersection_crawl(ray, plane, walk_to_plane=walk_to_plane)

    def plane_intersections_crawl(self, plane:Plane):
        return [crawl for rfsource in self.rfsources for crawl in rfsource.plane_intersections_crawl(plane) if self.get_rfsource_snap(rfsource)]


    ###################################################
    # visibility testing

    def ray_ignore_backface_sources(self):
        return self.shading_backface_get()

    def _raycast_hit_any(self, ray, ignore_backface):
        return self.source_index.hit_any(ray.o, ray.d, ray.max, ignore_backface=ignore_backface)

    def gen_is_visible(self, *, bbox_factor_override=None, dist_offset_override=None, occlusion_test_override=None, backface_test_override=None):
        backface_test  = options['selection backface test']  if backface_test_override  is None else backface_test_override
        occlusion_test = options['selection occlusion test'] if occlusion_test_override is None else occlusion_test_override
        bbox_factor    = options['visible bbox factor']      if bbox_factor_override    is None else bbox_factor_override
        dist_offset    = options['visible dist offset']      if dist_offset_override    is None else dist_offset_override
        max_dist_offset = self.sources_bbox.get_min_dimension() * bbox_factor + dist_offset
        Point_to_Point2D = self.Point_to_Point2D
        Point_to_Ray = self.Point_to_Ray
        raycast_hit_any = self._raycast_hit_any
        ray_ignore_backface_sources = self.ray_ignore_backface_sources()
        area_x, area_y = self.actions.size.x, self.actions.size.y
        clip_start = self.drawing.space.clip_start
        vec_fwd = self.Vec_forward()

        def is_inside_area(point):
            return (p2D := Point_to_Point2D(point)) and (0 <= p2D.x <= area_x) and (0 <= p2D.y <= area_y)
        def is_facing_correctly(normal):
            return not backface_test or (not normal) or vec_fwd.dot(normal) <= 0
        def is_not_occluded(point):
            return not occlusion_test or ((ray := Point_to_Ray(point, min_dist=clip_start, max_dist_offset=-max_dist_offset)) and not raycast_hit_any(ray, ray_ignore_backface_sources))

        def is_visible(point:Point, normal:Normal=None):
            return is_inside_area(point) and is_facing_correctly(normal) and is_not_occluded(point)

        return is_visible

    def gen_is_nonvisible(self, *args, **kwargs):
        is_visible = self.gen_is_visible(*args, **kwargs)
        def is_nonvisible(*args, **kwargs):
            return not is_visible(*args, **kwargs)
        return is_nonvisible

    def is_visible(self, point:Point, normal:Normal=None, bbox_factor_override=None, dist_offset_override=None, occlusion_test_override=None, backface_test_override=None):
        backface_test  = options['selection backface test']  if backface_test_override  is None else backface_test_override
        occlusion_test = options['selection occlusion test'] if occlusion_test_override is None else occlusion_test_override
        bbox_factor    = options['visible bbox factor']      if bbox_factor_override    is None else bbox_factor_override
        dist_offset    = options['visible dist offset']      if dist_offset_override    is None else dist_offset_override
        max_dist_offset = self.sources_bbox.get_min_dimension() * bbox_factor + dist_offset

        # find where point projects to screen
        p2D = self.Point_to_Point2D(point)
        if not p2D: return False
        if not (0 <= p2D.x <= self.actions.size.x) or not (0 <= p2D.y <= self.actions.size.y): return False

        # compute ray through projection point
        ray = self.Point_to_Ray(point, min_dist=self.drawing.space.clip_start, max_dist_offset=-max_dist_offset)
        if not ray: return False

        # run backfacing test if applicable
        if backface_test and normal and normal.dot(ray.d) >= 0: return False

        # run occlusion test if applicable
        if occlusion_test and self._raycast_hit_any(ray, self.ray_ignore_backface_sources()): return False

        # point is visible!
        return True

    def is_nonvisible(self, *args, **kwargs):
        return not self.is_visible(*args, **kwargs)

    def visibility_preset_normal(self):
        options['visible bbox factor'] = 0.001
        options['visible dist offset'] = 0.1
        self.get_accel_visible()

    def visibility_preset_tiny(self):
        options['visible bbox factor'] = 0.0
        options['visible dist offset'] = 0.0004
        self.get_accel_visible()


    ###################################################
    # normal check

    @CallGovernor.limit(time_limit=0.25)
    def normal_check(self):
        if not options['warning normal check']: return  # user wishes not to do this check :(
        if self._warned_bad_normals: return             # already warned this session
        if not self._detected_bad_normals: return       # no bad normals detected

        # _,hn,_,_ = self.raycast_sources_mouse()
        # vd = self.Point2D_to_Direction(self.actions.mouse)
        # if not hn: return                               # did not hit source mesh
        # if vd.dot(hn) < 0: return                       # facing correct direction (opposite of viewing direction)

        self._warned_bad_normals = True                 # only warn once

        message = ['\n'.join([
            'One of the sources has inward facing normals.',
            'Inward facing normals will cause new geometry to be created incorrectly or to prevent it from being selected.',
            '',
            'Possible fix: exit RetopoQuick, switch to Edit Mode on the source mesh, recalculate normals, then try RetopoQuick again.',
        ])]

        self.alert_user(
            title='Source(s) with inverted normals',
            message='\n\n'.join(message),
            level='warning',
        )

