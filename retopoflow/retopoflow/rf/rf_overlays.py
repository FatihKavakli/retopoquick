# SPDX-License-Identifier: GPL-3.0-or-later
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''What the native tools draw besides their own previews (formerly with the session's drawing): the
mirror display on the sources, the patch / Smart Fill preview, the overlay theme; the view version.'''

import bpy
import gpu
from mathutils import Vector

from ...addon_common.common import gpustate
from ...addon_common.common.drawing import CC_DRAW, CC_2D_POINTS, CC_2D_LINES, CC_2D_TRIANGLES
from ...addon_common.common.globals import Globals
from ...addon_common.common.hasher import Hasher
from ...addon_common.common.maths import Point, Point2D
from ...config.options import options, visualization, themes
from ..overlay import OverlayTheme
from ..rfmesh import mirror_viz


class RetopoFlow_Overlays:
    def get_view_version(self):
        return Hasher(self.actions.r3d.view_matrix, self.actions.space.lens, self.actions.r3d.view_distance, self.actions.area.width, self.actions.area.height)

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
