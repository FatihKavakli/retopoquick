# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2023 CG Cookie / Orange Turbine (RetopoFlow; parts of this file come from it)
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''Selection helpers the tools call (formerly with the session's state machine; they only use the
target and the view).'''

from ...config.options import options
from ...geometry.mesh_wrapper import RQVert, RQEdge, RQFace
from ...geometry import selection as selection_ops


class RQContext_Selection:
    def select_path(self, bmelem_types, fn_filter_bmelem=None, kwargs_select=None, kwargs_filter=None, **kwargs):
        vis_accel = self.get_accel_visible()
        nearest2D_vert = self.accel_nearest2D_vert
        nearest2D_edge = self.accel_nearest2D_edge
        nearest2D_face = self.accel_nearest2D_face

        kwargs_filter = kwargs_filter or {}
        def fn_filter(bmelem):
            if not bmelem: return False
            if not fn_filter_bmelem: return True
            return fn_filter_bmelem(bmelem, **kwargs_filter)
        def get_bmelem(*args, **kwargs):
            if 'vert' in bmelem_types:
                bmelem, _ = nearest2D_vert(*args, vis_accel=vis_accel, **kwargs)
                if fn_filter(bmelem): return bmelem
            if 'edge' in bmelem_types:
                bmelem, _ = nearest2D_edge(*args, vis_accel=vis_accel, **kwargs)
                if fn_filter(bmelem): return bmelem
            if 'face' in bmelem_types:
                bmelem, _ = nearest2D_face(*args, vis_accel=vis_accel, **kwargs)
                if fn_filter(bmelem): return bmelem
            return None

        bmelem = get_bmelem(max_dist=options['select dist'])  # find what's under the mouse
        if not bmelem:
            # print('found nothing under mouse')
            return   # nothing there; leave!

        bmelem_types = { RQVert: {'vert'}, RQEdge: {'edge'}, RQFace: {'face'} }[type(bmelem)]
        kwargs_select   = kwargs_select   or {}
        kwargs.update(kwargs_select)
        kwargs['only'] = False

        # find all other visible elements
        vis_elems = self.accel_vis_verts | self.accel_vis_edges | self.accel_vis_faces

        # shortest path by edge length (Blender's default) through visible, filter-accepted
        # geometry to the nearest selected element (RF3 used to count hops)
        # (the tool's filter applies to elements of the path's kind, as before; vertex paths
        # also need the visible edges between them)
        kind = type(bmelem)
        unwrap = lambda e: e.bmelem if hasattr(e, 'bmelem') else e
        allowed = {unwrap(e) for e in vis_elems if type(e) is kind and fn_filter(e)}
        if kind is RQVert:
            allowed |= {unwrap(e) for e in self.accel_vis_edges}
        path = selection_ops.shortest_path_to_selected(bmelem, allowed=allowed)
        if not path:
            return

        self.undo_push('select path')
        wrap = {RQVert: self.rftarget._wrap_bmvert, RQEdge: self.rftarget._wrap_bmedge, RQFace: self.rftarget._wrap_bmface}[type(bmelem)]
        for e in path:
            self.select(wrap(e), **kwargs)
