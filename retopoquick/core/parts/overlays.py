# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2023 CG Cookie / Orange Turbine (RetopoFlow; parts of this file come from it)
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''What the native tools draw besides their own previews (formerly with the session's drawing): the
mirror display on the sources, the patch / Smart Fill preview, the overlay theme; the view version.'''

import bpy
import gpu
from mathutils import Vector

from ...lib import gpustate
from ...lib.drawing import CC_DRAW, CC_2D_POINTS
from ...lib.globals import Globals
from ...lib.hasher import Hasher
from ...lib.maths import Point, Point2D
from ...config.options import options, visualization, themes
from ..overlay import OverlayTheme
from ...geometry import mirror_viz


# the mirror display (geometry, source triangles, per-axis parts, GPU batches) is kept across tool
# contexts: the context is built again after each Blender undo / redo, and computing it again took
# most of a second on a dense source (the line also went away until then)
_MV = {'cache': mirror_viz.MirrorVizCache(), 'batches': None, 'src': (None,), 'parts': {}}


def clear_mirror_display():
    _MV['cache'].clear(); _MV['batches'] = None; _MV['src'] = (None,); _MV['parts'] = {}; _MV.pop('look', None)


def _draw_mirror_batches(mb, colors, line_width, size):
    gpustate.blend('ALPHA')
    gpustate.depth_test('LESS_EQUAL')
    gpustate.depth_mask(False)
    for a, (shader, batch) in mb['batches'].items():
        shader.bind()
        shader.uniform_float('color', colors[a])
        if mb['mode'] == 'Edge':
            shader.uniform_float('lineWidth', line_width)
            shader.uniform_float('viewportSize', size)
        batch.draw(shader)
    gpustate.depth_mask(True)


def draw_kept_mirror_display(obj, region):
    '''The last drawn mirror display, while the tool context is built again after an undo / redo (the
    display stays on screen instead of going away for a frame). Only while `obj` still has symmetry.'''
    mb, look = _MV['batches'], _MV.get('look')
    if not mb or not look or obj is None: return
    if not any(m.type == 'MIRROR' and m.show_viewport and any(m.use_axis) for m in obj.modifiers): return
    if set(mb['batches']) - set(look['colors']): return
    _draw_mirror_batches(mb, look['colors'], look['line width'], (region.width, region.height))


class RQContext_Overlays:
    def get_view_version(self):
        return Hasher(self.actions.r3d.view_matrix, self.actions.space.lens, self.actions.r3d.view_distance, self.actions.area.width, self.actions.area.height)

    def _mirror_viz_key(self):
        mode = options['symmetry view']
        mm = getattr(self.rftarget, 'mirror_mod', None)
        axes = tuple(a for a in mirror_viz.AXES if mm and getattr(mm, a))
        if mode not in {'Edge', 'Face'} or not axes: return None
        mx = lambda M: tuple(round(v, 6) for row in M for v in row)
        from .sources import source_arrays_key          # (the sources' geometry too, not only where they are)
        return (mode, axes, mx(self.rftarget.xform.mx_p),
                tuple(source_arrays_key(rfs.obj) for rfs in self.rfsources),
                round(visualization.get_source_settings().get('normal offset', 0.0), 9))

    def mirror_viz_update(self):
        '''Rebuild the cached mirror geometry when mode, axes, sources or transforms changed (not in a draw callback).'''
        if not getattr(self, 'loading_done', False) or not hasattr(self, 'rfsources'): return
        key = self._mirror_viz_key()
        if key is None:
            _MV['cache'].clear(); _MV['batches'] = None
            return
        mode, axes = key[0], key[1]
        def compute():
            import numpy as np
            # source triangles are cached per source set / transforms (key[3]); switching display mode
            # or axes reuses them, and each (mode, axis) result is kept, so toggling back is free
            if _MV['src'][0] != key[3]:
                from .sources import source_arrays          # (shared, cached per source geometry)
                Vs, Ts, Ns, off = [], [], [], 0
                for rfs in self.rfsources:
                    V, T, N = source_arrays(rfs.obj)
                    Vs.append(V); Ts.append(T + off); Ns.append(N); off += len(V)
                V = np.concatenate(Vs) if Vs else np.zeros((0, 3))
                T = np.concatenate(Ts) if Ts else np.zeros((0, 3), dtype=np.int64)
                N = np.concatenate(Ns) if Ns else np.zeros((0, 3))
                _MV['src'] = (key[3], V, T, N)
                _MV['parts'] = {}
            _, V, T, N = _MV['src']
            parts = _MV['parts']
            origin = tuple(self.rftarget.xform.l2w_point(Point((0, 0, 0))))
            offset = key[4] * 2
            out = {}
            for a in axes:
                nrm = tuple(self.rftarget.xform.l2w_normal(Vector({'x': (1, 0, 0), 'y': (0, 1, 0), 'z': (0, 0, 1)}[a])))
                pk = (mode, a, key[2], offset)
                if pk not in parts:
                    if mode == 'Edge':
                        parts[pk] = mirror_viz.plane_segments(V, T, N, origin, nrm, offset=offset)
                    else:
                        parts[pk] = mirror_viz.side_triangles(V, T, N, origin, nrm, mirror_viz.MIRRORED_SIDE[a], offset=offset)
                out[a] = parts[pk]
            return {'mode': mode, 'axes': out}
        if _MV['cache'].rebuild_if_needed(key, compute) or _MV['batches'] is None:
            _MV['batches'] = self._make_mirror_batches(_MV['cache'].geometry)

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

    def draw_mirror_viz(self):
        mb = _MV['batches']
        if not mb: return
        effect = options['symmetry effect']
        colors = {a: self.overlay_theme.color(f'symmetry {a}', effect) for a in mb['batches']}
        line_width = 3.0 * self.drawing.get_dpi_mult()
        _MV['look'] = {'colors': colors, 'line width': line_width}
        _draw_mirror_batches(mb, colors, line_width, self.drawing.get_screensize())

    def update_overlay_theme(self):
        self.overlay_theme = OverlayTheme(themes.overlay_theme_values(), options['overlay color overrides'])
        for problem in self.overlay_theme.problems:
            print(f'RetopoQuick: overlay color override ignored: {problem}')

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

    def _draw2D_batch(self, kind, points, color):
        '''Many screen-space 'LINES' or 'TRIS' of one color in one draw call.'''
        if not points or bpy.app.background: return
        from gpu_extras.batch import batch_for_shader
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR' if kind == 'LINES' else 'UNIFORM_COLOR')
        batch = batch_for_shader(shader, kind, {'pos': [(p[0], p[1], 0.0) for p in points]})
        shader.bind()
        shader.uniform_float('color', color)
        if kind == 'LINES':
            shader.uniform_float('lineWidth', self.drawing.scale(1))
            shader.uniform_float('viewportSize', self.drawing.get_screensize())
        batch.draw(shader)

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
        edges, quads, others = [], [], []
        for f in pv['faces']:
            co = [pts[i] for i in f]
            for a, b in zip(co, co[1:] + co[:1]):
                if a and b: edges += (a, b)
            if not all(co): continue
            tris = quads if len(f) == 4 else others
            for a, b in zip(co[1:], co[2:]): tris += (co[0], a, b)
        self._draw2D_batch('LINES', edges, line)
        self._draw2D_batch('TRIS', quads, fill)
        self._draw2D_batch('TRIS', others, odd)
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
