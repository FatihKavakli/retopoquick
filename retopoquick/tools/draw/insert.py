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


from mathutils import Vector

from mathutils.geometry import intersect_line_line_2d as intersect2d_segment_segment
from mathutils.geometry import intersect_line_line

from ...core.tool import RQTool
from ...geometry import draw_ops as polypen_ops
from ...geometry import mesh_ops
from ...geometry import topology_check

from ...lib import gpustate
from ...lib.drawing import CC_DRAW, CC_2D_POINTS, CC_2D_LINES, CC_2D_LINE_LOOP, CC_2D_TRIANGLE_FAN
from ...lib.profiler import profiler
from ...lib.maths import Point, Point2D, Vec, Direction2D, intersection2d_line_line
from ...lib.fsm import FSM
from ...lib.globals import Globals
from ...lib.utils import iter_pairs
from ...lib.blender import tag_redraw_all
from ...lib.drawing import DrawCallbacks
from ...lib.debug import dprint


from ...config.options import options, themes


class Draw_Insert():
    @RQTool.on_events('target change')
    @FSM.onlyinstate('previs insert')
    @RQTool.not_while_navigating
    def gather_selection(self):
        self.sel_verts, self.sel_edges, self.sel_faces = self.rfcontext.get_selected_geom()
        self.num_sel_verts, self.num_sel_edges, self.num_sel_faces = len(self.sel_verts), len(self.sel_edges), len(self.sel_faces)

    @RQTool.on_events('target change', 'view change')
    @FSM.onlyinstate('previs insert')
    @RQTool.not_while_navigating
    def gather_visible(self):
        self.vis_verts, self.vis_edges, self.vis_faces = self.rfcontext.get_vis_geom()

    @FSM.on_state('previs insert', 'enter')
    def modal_previs_enter(self):
        self.draw_coords = []
        self.gather_visible()
        self.gather_selection()
        self.set_next_state()
        self.rfcontext.fast_update_timer.enable(True)
        self.modal_previs_mousemove()
        tag_redraw_all('PolyPen insert mouse move')

    @RQTool.on_mouse_move
    @FSM.onlyinstate('previs insert')
    def modal_previs_mousemove(self):
        if self.next_state == 'knife selected edge':
            self.set_widget('knife')
        else:
            self.set_widget('insert')

    @FSM.on_state('previs insert')
    def modal_previs(self):
        if self.handle_inactive_passthrough(): return

        if self.actions.pressed('insert'):
            return 'insert'

        # (Ctrl is held here, so Ctrl R arrives in this state, not in main)
        if self.actions.pressed('draw loop cut') and self.lc_compute():
            return 'loop cut'

        if not self.actions.using_onlymods('insert'):
            return 'main'


    @FSM.on_state('previs insert', 'exit')
    def modal_previs_exit(self):
        self.rfcontext.fast_update_timer.enable(False)


    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate('previs insert')
    @RQTool.not_while_navigating
    def draw_postpixel(self):
        gpustate.blend('ALPHA')
        CC_DRAW.stipple(pattern=[4,4])
        CC_DRAW.point_size(8)
        CC_DRAW.line_width(2)

        poly_alpha = 0.2
        line_color = themes['new']
        poly_color = [line_color[0], line_color[1], line_color[2], line_color[3] * poly_alpha]

        for coords in self.draw_coords:
            coords = [self.rfcontext.Point_to_Point2D(co) for co in coords]
            if not all(coords): return

            match len(coords):
                case 1:
                    with Globals.drawing.draw(CC_2D_POINTS) as draw:
                        draw.color(line_color)
                        for c in coords:
                            draw.vertex(c)
                case 2:
                    with Globals.drawing.draw(CC_2D_LINES) as draw:
                        draw.color(line_color)
                        draw.vertex(coords[0])
                        draw.vertex(coords[1])
                case _:
                    with Globals.drawing.draw(CC_2D_LINE_LOOP) as draw:
                        draw.color(line_color)
                        for co in coords: draw.vertex(co)

                    with Globals.drawing.draw(CC_2D_TRIANGLE_FAN) as draw:
                        draw.color(poly_color)
                        draw.vertex(coords[0])
                        for co1,co2 in iter_pairs(coords[1:], False):
                            draw.vertex(co1)
                            draw.vertex(co2)

        CC_DRAW.stipple()


    @FSM.on_state('insert')
    def insert(self):
        self.rfcontext.undo_push('insert')
        bm = self.rfcontext.rftarget.bme
        before = set(bm.faces)
        ret = self._insert()
        # HOTFIX 13A shared validation: faces this click created must be clean topology
        bm = self.rfcontext.rftarget.bme
        new = [f for f in bm.faces if f not in before]
        if new and ret != 'main':
            axes, th = topology_check.mirror_spec(self.rfcontext.rftarget)
            to_world = lambda co: Vector(self.rfcontext.rftarget.xform.l2w_point(Point(co)))
            problems = topology_check.check(bm, new, to_world=to_world, mirror_axes=axes, mirror_threshold=th)
            if problems:
                dprint(f'Draw: not created: {problems}')
                self.rfcontext.undo_cancel()
                if hasattr(self.rfcontext, 'show_overlay'):
                    self.rfcontext.show_overlay('error', f'Draw: not created: {problems[0]}', self.rfcontext.ERROR_MESSAGE_DURATION)
                return 'main'
        return ret


    @RQTool.on_mouse_move
    @RQTool.once_per_frame
    # @RQTool.on_events('new frame')
    @RQTool.not_while_navigating
    @FSM.onlyinstate('previs insert')
    def set_next_state(self):
        '''
        determines what the next state will be, based on selected mode, selected geometry, and hovered geometry
        '''

        self.draw_coords = []
        self.nearest_vert, self.nearest_edge, self.nearest_face, self.nearest_geom = None, None, None, None
        self.insert_edge = None

        if not self.actions.mouse: return
        hit_pos = self.actions.hit_pos
        if not hit_pos: return

        with profiler.code('getting nearest geometry'):
            self.nearest_vert,_ = self.rfcontext.accel_nearest2D_vert(max_dist=options['polypen merge dist'])
            self.nearest_edge,_ = self.rfcontext.accel_nearest2D_edge(max_dist=options['polypen merge dist'])
            self.nearest_face,_ = self.rfcontext.accel_nearest2D_face(max_dist=options['polypen merge dist'])
            self.nearest_geom = self.nearest_vert or self.nearest_edge or self.nearest_face
            self.insert_edge,_ = self.rfcontext.accel_nearest2D_edge(max_dist=options['polypen insert dist'])

        action = polypen_ops.decide(
            options['polypen insert mode'], self.rfcontext.rftarget.bme,
            hover_vert=self.nearest_vert, hover_edge=self.nearest_edge, hover_face=self.nearest_face,
            insert_edge=self.insert_edge,
        )
        self.next_state = self.ACTION_STATES[action]
        if action == 'vertex' and options['polypen insert mode'] == 'Vertex-Only':
            self.next_state = 'new vertex only'


        tag_redraw_all('PolyPen next state')

        match self.next_state:
            case 'unset':
                return

            case 'knife selected edge':
                bmv1,bmv2 = self.insert_edge.verts
                faces = self.insert_edge.link_faces
                if faces:
                    for f in faces:
                        lco = []
                        for v0,v1 in iter_pairs(f.verts, True):
                            lco.append(v0.co)
                            if (v0 == bmv1 and v1 == bmv2) or (v0 == bmv2 and v1 == bmv1):
                                lco.append(hit_pos)
                        self.draw_coords.append(lco)
                else:
                    self.draw_coords.append([bmv1.co, hit_pos])
                    self.draw_coords.append([bmv2.co, hit_pos])
                return

            case 'new vertex only':
                self.draw_coords.append([hit_pos])
                return

            case 'edge-extrude':
                chain = polypen_ops.edge_chain(self.sel_edges)
                if not chain: return
                frame = self._pp_extrude_frame(chain)
                pts, offsets, _ = frame
                w = self._pp_extrude_width(frame, hit_pos)
                moved = [p + o * w for p, o in zip(pts, offsets)]
                for (a0, a1), (b0, b1) in zip(zip(pts, pts[1:]), zip(moved, moved[1:])):
                    self.draw_coords.append([a0, a1, b1, b0])
                return

            case 'new vertex':
                p0 = hit_pos
                if self.insert_edge:
                    bmv1,bmv2 = self.insert_edge.verts
                    if f := next(iter(self.insert_edge.link_faces), None):
                        lco = []
                        for v0,v1 in iter_pairs(f.verts, True):
                            lco.append(v0.co)
                            if (v0 == bmv1 and v1 == bmv2) or (v0 == bmv2 and v1 == bmv1):
                                lco.append(p0)
                        self.draw_coords.append(lco)
                    else:
                        self.draw_coords.append([bmv1.co, hit_pos])
                        self.draw_coords.append([bmv2.co, hit_pos])
                else:
                    self.draw_coords.append([hit_pos])
                return

            case 'vert-edge' | 'vert-edge-vert':
                bmv0,_ = self.rfcontext.nearest2D_vert(verts=self.sel_verts)
                if self.nearest_vert:
                    p0 = self.nearest_vert.co
                elif self.next_state == 'vert-edge':
                    p0 = hit_pos
                    if self.insert_edge:
                        bmv1,bmv2 = self.insert_edge.verts
                        if f := next(iter(self.insert_edge.link_faces), None):
                            lco = []
                            for v0,v1 in iter_pairs(f.verts, True):
                                lco.append(v0.co)
                                if (v0 == bmv1 and v1 == bmv2) or (v0 == bmv2 and v1 == bmv1):
                                    lco.append(p0)
                            self.draw_coords.append(lco)
                        else:
                            self.draw_coords.append([bmv1.co, p0])
                            self.draw_coords.append([bmv2.co, p0])
                elif self.next_state == 'vert-edge-vert':
                    p0 = hit_pos
                else:
                    return
                if bmv0: self.draw_coords.append([bmv0.co, p0])
                return

            case 'edge-face':
                e0,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
                e1 = self.insert_edge
                if not e0: return
                if e1 and e0 == e1:
                    bmv1,bmv2 = e1.verts
                    p0 = hit_pos
                    f = next(iter(e1.link_faces), None)
                    if f:
                        lco = []
                        for v0,v1 in iter_pairs(f.verts, True):
                            lco.append(v0.co)
                            if (v0 == bmv1 and v1 == bmv2) or (v0 == bmv2 and v1 == bmv1):
                                lco.append(p0)
                        self.draw_coords.append(lco)
                    else:
                        self.draw_coords.append([bmv1.co, hit_pos])
                        self.draw_coords.append([bmv2.co, hit_pos])
                else:
                    # self.draw_coords.append([hit_pos])
                    bmv1,bmv2 = e0.verts
                    if self.nearest_vert and not self.nearest_vert.select:
                        p0 = self.nearest_vert.co
                    else:
                        p0 = hit_pos
                    self.draw_coords.append([p0, bmv1.co, bmv2.co])
                return

            case 'edge-quad':
                # a Desmos construction of how this works: https://www.desmos.com/geometry/bmmx206thi
                xy0, xy1, xy2, xy3 = self._get_edge_quad_verts()
                if xy0 is None: return
                co0 = self.rfcontext.raycast_sources_Point2D(xy0)[0]
                co1 = self.rfcontext.raycast_sources_Point2D(xy1)[0]
                co2 = self.rfcontext.raycast_sources_Point2D(xy2)[0]
                co3 = self.rfcontext.raycast_sources_Point2D(xy3)[0]
                self.draw_coords.append([co1, co2, co3, co0])
                return

            case 'edge-quad-snap':
                e0,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
                e1 = self.nearest_edge
                if not e0 or not e1: return
                bmv0,bmv1 = e0.verts
                bmv2,bmv3 = e1.verts
                p0,p1 = self.rfcontext.Point_to_Point2D(bmv0.co),self.rfcontext.Point_to_Point2D(bmv1.co)
                p2,p3 = self.rfcontext.Point_to_Point2D(bmv2.co),self.rfcontext.Point_to_Point2D(bmv3.co)
                if intersect2d_segment_segment(p1, p2, p3, p0): bmv2,bmv3 = bmv3,bmv2
                # if e0.vector2D(self.rfcontext.Point_to_Point2D).dot(e1.vector2D(self.rfcontext.Point_to_Point2D)) > 0:
                #     bmv2,bmv3 = bmv3,bmv2
                self.draw_coords.append([bmv0.co, bmv1.co, bmv2.co, bmv3.co])
                return

            case 'tri-quad':
                if self.nearest_vert and not self.nearest_vert.select:
                    p0 = self.nearest_vert.co
                else:
                    p0 = hit_pos
                e1,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
                if not e1: return
                bmv1,bmv2 = e1.verts
                f = next(iter(e1.link_faces), None)
                if not f: return
                lco = []
                for v0,v1 in iter_pairs(f.verts, True):
                    lco.append(v0.co)
                    if (v0 == bmv1 and v1 == bmv2) or (v0 == bmv2 and v1 == bmv1):
                        lco.append(p0)
                self.draw_coords.append(lco)
                #self.draw_coords.append([p0, bmv1.co, bmv2.co])
                return

            case _:
                pass

        # case 'edges-face':
        #     if self.nearest_vert and not self.nearest_vert.select:
        #         p0 = self.nearest_vert.co
        #     else:
        #         p0 = hit_pos
        #     e1,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
        #     bmv1,bmv2 = e1.verts
        #     self.draw_coords.append([p0, bmv1.co, bmv2.co])

        # if self.actions.shift and not self.actions.ctrl:
        #     # TODO: ALTERNATIVE INSERT, BUT NOT BEING USED!?!?
        #     #       not in docs, not in main polypen.py FSM state
        #     match self.next_state:
        #         case 'edge-face' | 'edge-quad' | 'edge-quad-snap' | 'tri-quad':
        #             nearest_sel_vert,_ = self.rfcontext.nearest2D_vert(verts=self.sel_verts, max_dist=options['polypen merge dist'])
        #             if nearest_sel_vert:
        #                 self.draw_coords.append([nearest_sel_vert.co, hit_pos])
        #             return
        #         case _:
        #             return


    ACTION_STATES = {
        'vertex':              'new vertex',
        'split selected edge': 'knife selected edge',
        'connect':             'vert-edge',
        'edge':                'vert-edge-vert',
        'edge triangle':       'edge-face',
        'triangle to quad':    'tri-quad',
        'edge quad':           'edge-quad',
        'fill edges':          'edge-quad-snap',
        'extrude edges':       'edge-extrude',
    }

    # ---------------------------------------------------------------- helpers (target space)

    def _pp_local(self, world):
        return self.rfcontext.rftarget.xform.w2l_point(world)

    def _pp_mouse_co(self):
        """Surface point under the mouse (snapped when snapping is on), in target space."""
        xy = self.actions.mouse
        snapped = self.rfcontext.snap2D(xy)
        xyz = snapped[0] if snapped else self.rfcontext.raycast_sources_Point2D(xy)[0]
        return self._pp_local(xyz) if xyz else None

    def _pp_view_dir(self):
        """View direction at the mouse, in target space (defines the knife plane)."""
        ray = self.rfcontext.Point2D_to_Ray(self.actions.mouse)
        if not ray: return None
        o = Point(ray.o)
        return self._pp_local(o + Vec(ray.d)) - self._pp_local(o)

    def _pp_edge_point(self, edge, fallback):
        """
        Point of `edge` under the mouse (closest to the view ray), in target space: the knife
        ends where the cursor is on screen. The source hit can be far from the edge in depth
        (target above the surface, grazing views), so its closest point drifted along the edge.
        """
        ray = self.rfcontext.Point2D_to_Ray(self.actions.mouse)
        if not ray: return fallback
        o = Vector(self._pp_local(Point(ray.o)))
        d = Vector(self._pp_local(Point(ray.o) + Vec(ray.d))) - o
        a, b = edge.verts[0].co, edge.verts[1].co
        hit = intersect_line_line(a, b, o, o + d)
        return hit[0] if hit else fallback

    def _pp_wrap(self, bmv):
        return self.rfcontext.rftarget._wrap_bmvert(mesh_ops.unwrap(bmv))

    def _insert_connect(self):
        """
        Selected vertex -> what is under the mouse: an edge, a split of a shared face, a knife
        cut through the faces between them, a loose cut into a face (completed when a later cut
        reaches another side), a partial edge loop (Knife Loop Cuts) or a quad junction (Knife
        Junctions).
        """
        bmv0,_ = self.rfcontext.nearest2D_vert(verts=self.sel_verts)
        if not bmv0:
            self.rfcontext.undo_cancel()
            return 'main'
        bm = self.rfcontext.rftarget.bme
        s = mesh_ops.unwrap(bmv0)
        co = self._pp_mouse_co()
        view_dir = self._pp_view_dir()
        target = {}
        constrain = None
        if self.nearest_vert and mesh_ops.unwrap(self.nearest_vert) is not s:
            target = {'vert': self.nearest_vert}
        elif self.nearest_vert:
            self.prep_move(bmverts=[bmv0], action_confirm=(lambda: self.actions.released('insert')))
            return 'move'
        elif (hover_edge := self.nearest_edge or self.insert_edge) and co is not None:
            # the edge the preview shows (insert distance) is the edge that is cut: RF3 previewed
            # the split up to 'polypen insert dist' but cut only within 'polypen merge dist'
            e1 = mesh_ops.unwrap(hover_edge)
            special = self._try_knife_special(bm, s, e1, co)
            if special is not None:
                return special
            target = {'edge': e1, 'co': self._pp_edge_point(e1, co)}
            constrain = e1.verts[0].co.copy(), e1.verts[1].co.copy()
        elif self.nearest_face and co is not None and (s in mesh_ops.unwrap(self.nearest_face).verts or not s.link_faces):
            target = {'face': mesh_ops.unwrap(self.nearest_face), 'co': co}
        elif co is not None:
            target = {'co': co}
        else:
            self.rfcontext.undo_cancel()
            return 'main'
        try:
            v1 = polypen_ops.connect(bm, s, view_dir=view_dir, **target)
        except mesh_ops.MeshOpError as e:
            dprint(f'PolyPen: connect failed: {e}')
            self.rfcontext.undo_cancel()
            return 'main'
        bme = mesh_ops.edge_between(s, v1) if s.is_valid else None
        if bme is not None and not bme.link_faces:
            self.rfcontext.select(bme)
        else:
            self.rfcontext.select(v1)
        rv1 = self._pp_wrap(v1)
        self.prep_move(bmverts=[rv1], action_confirm=(lambda: self.actions.released('insert')))
        if constrain and options['polypen knife constrain']:
            self.move_constrain = constrain
        return 'move'

    def _try_knife_special(self, bm, s, e1, co1):
        """
        The selected vertex s was inserted on an edge (two collinear edges, inside faces).
        Knife Loop Cuts: e1 in the same face loop -> partial edge loop.
        Knife Junctions: e1 an adjacent side of the same quad -> quad junction.
        Checked on the topology first, so nothing changes when neither applies.
        """
        loops, junctions = options['polypen knife loop cuts'], options['polypen knife junctions']
        if not (loops or junctions): return None
        if len(s.link_edges) != 2 or not s.link_faces or e1 in s.link_edges: return None
        n1, n2 = (e.other_vert(s) for e in s.link_edges)
        if mesh_ops.edge_between(n1, n2): return None
        faces = [f for f in s.link_faces if n1 in f.verts and n2 in f.verts and len(f.verts) == 5]
        if not faces: return None
        def opposite(f):
            es = [e for e in f.edges if not ({n1, n2, s} & set(e.verts))]
            return es[0] if len(es) == 1 else None
        kind = None
        if loops:
            ring = set()
            for f in faces:
                o = opposite(f)
                if o is not None: ring |= set(polypen_ops.selection.edge_ring(o)[0])
            if e1 in ring: kind = 'loop'
        if kind is None and junctions and len(faces) >= 1:
            f = next((f for f in faces if e1 in f.edges and ({n1, n2} & set(e1.verts))), None)
            if f is not None: kind = 'junction'
        if kind is None: return None
        s_co = s.co.copy()
        try:
            mesh_ops.dissolve_verts(bm, [s])
            e0 = mesh_ops.edge_between(n1, n2)
            if kind == 'loop':
                new = polypen_ops.loop_cut(bm, e0, e1, s_co, co1)
                self.rfcontext.select([self._pp_wrap(v) for v in new])
                end = new[-1]
            else:
                quad = next(f for f in e0.link_faces if e1 in f.edges)
                _, (a, b, c) = polypen_ops.quad_junction(bm, quad, e0, e1, s_co, co1)
                self.rfcontext.select(self._pp_wrap(b))
                end = b
        except mesh_ops.MeshOpError as e:
            dprint(f'PolyPen: {kind} failed: {e}')
            self.rfcontext.undo_cancel()
            return 'main'
        self.prep_move(bmverts=[self._pp_wrap(end)], action_confirm=(lambda: self.actions.released('insert')))
        return 'move'

    def _insert_extrude(self):
        """Quad mode, a chain of boundary edges selected: extrude it towards the mouse."""
        chain = polypen_ops.edge_chain(self.sel_edges)
        hit = self.actions.hit_pos
        if not chain or hit is None:
            self.rfcontext.undo_cancel()
            return 'main'
        frame = self._pp_extrude_frame(chain)
        place = self._pp_extrude_place(frame)
        width = self._pp_extrude_width(frame, hit)
        positions = {mesh_ops.unwrap(v): place(i, width) for i, v in enumerate(chain)}
        try:
            side, new = polypen_ops.extrude_edges(self.rfcontext.rftarget.bme, self.sel_edges, positions=positions)
        except mesh_ops.MeshOpError as e:
            dprint(f'PolyPen: extrude failed: {e}')
            self.rfcontext.undo_cancel()
            return 'main'
        self.rfcontext.select([self.rfcontext.rftarget._wrap_bmedge(e) for e in side], subparts=True)
        self.prep_move(bmverts=[self._pp_wrap(v) for v in new], action_confirm=(lambda: self.actions.released('insert')))
        self.move_extrude = (frame, place, new)
        return 'move'

    def _pp_extrude_frame(self, chain):
        """World chain, unit-width offsets and whether the chain has faces (constant-width extrude)."""
        xform = self.rfcontext.rftarget.xform
        chain = [mesh_ops.unwrap(v) for v in chain]
        cw = [Vector(xform.l2w_point(v.co)) for v in chain]
        normals = []
        for v, p in zip(chain, cw):
            n = self.rfcontext.nearest_sources_Point(Point(p))[1]
            normals.append(Vector(n) if n is not None else Vector(xform.l2w_normal(v.normal)))
        inside = []
        for a, b in zip(chain, chain[1:]):
            e = mesh_ops.edge_between(a, b)
            f = e.link_faces[0] if e is not None and e.link_faces else None
            inside.append(sum((Vector(xform.l2w_point(x.co)) for x in f.verts), Vector((0, 0, 0))) / len(f.verts) if f else None)
        return cw, polypen_ops.extrude_frame(cw, normals, inside), all(x is not None for x in inside)

    def _pp_extrude_width(self, frame, hit):
        cw, offsets, faced = frame
        w = polypen_ops.extrude_width(cw, offsets, hit)
        # (a chain with faces only grows outward; a wire chain extrudes to either side)
        return max(w, 1e-4 * max((b - a).length for a, b in zip(cw, cw[1:]))) if faced else w

    def _pp_extrude_place(self, frame):
        """place(i, width): local position of extruded vertex i, snapped back onto the surface."""
        cw, offsets, _ = frame
        xform = self.rfcontext.rftarget.xform
        nearest = self.rfcontext.nearest_sources_Point
        def place(i, width):
            p = cw[i] + offsets[i] * width
            q = nearest(Point(p))[0]
            return Vector(xform.w2l_point(Point(q if q is not None else p)))
        return place

    def _get_edge_quad_verts(self):
        '''
        this function is used in quad-only mode to find positions of quad verts based on selected edge and mouse position
        a Desmos construction of how this works: https://www.desmos.com/geometry/5w40xowuig
        '''
        e0,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
        if not e0: return (None, None, None, None)
        bmv0,bmv1 = e0.verts
        xy0 = self.rfcontext.Point_to_Point2D(bmv0.co)
        xy1 = self.rfcontext.Point_to_Point2D(bmv1.co)
        d01 = (xy0 - xy1).length
        mid01 = xy0 + (xy1 - xy0) / 2
        mid23 = self.actions.mouse
        mid0123 = mid01 + (mid23 - mid01) / 2
        between = mid23 - mid01
        if between.length < 0.0001: return (None, None, None, None)
        perp = Direction2D((-between.y, between.x))
        if perp.dot(xy1 - xy0) < 0: perp.reverse()
        #pts = intersect_line_line(xy0, xy1, mid0123, mid0123 + perp)
        #if not pts: return (None, None, None, None)
        #intersection = pts[1]
        intersection = intersection2d_line_line(xy0, xy1, mid0123, mid0123 + perp)
        if not intersection: return (None, None, None, None)
        intersection = Point2D(intersection)

        toward = Direction2D(mid23 - intersection)
        if toward.dot(perp) < 0: d01 = -d01

        # push intersection out just a bit to make it more stable (prevent crossing) when |between| < d01
        between_len = between.length * Direction2D(xy1 - xy0).dot(perp)

        for tries in range(32):
            v = toward * (d01 / 2)
            xy2, xy3 = mid23 + v, mid23 - v

            # try to prevent quad from crossing
            v03 = xy3 - xy0
            if v03.dot(between) < 0 or v03.length < between_len:
                xy3 = xy0 + Direction2D(v03) * (between_len * (-1 if v03.dot(between) < 0 else 1))
            v12 = xy2 - xy1
            if v12.dot(between) < 0 or v12.length < between_len:
                xy2 = xy1 + Direction2D(v12) * (between_len * (-1 if v12.dot(between) < 0 else 1))

            if self.rfcontext.raycast_sources_Point2D(xy2)[0] and self.rfcontext.raycast_sources_Point2D(xy3)[0]: break
            d01 /= 2
        else:
            return (None, None, None, None)

        nearest_vert,_ = self.rfcontext.nearest2D_vert(point=xy2, verts=self.vis_verts, max_dist=options['polypen merge dist'])
        if nearest_vert: xy2 = self.rfcontext.Point_to_Point2D(nearest_vert.co)
        nearest_vert,_ = self.rfcontext.nearest2D_vert(point=xy3, verts=self.vis_verts, max_dist=options['polypen merge dist'])
        if nearest_vert: xy3 = self.rfcontext.Point_to_Point2D(nearest_vert.co)

        return (xy0, xy1, xy2, xy3)

    @RQTool.dirty_when_done
    def _insert(self):
        if self.actions.shift and not self.actions.ctrl and not self.next_state in ['new vertex', 'vert-edge']:
            self.next_state = 'vert-edge'
            nearest_vert,_ = self.rfcontext.nearest2D_vert(verts=self.sel_verts, max_dist=options['polypen merge dist'])
            self.rfcontext.select(nearest_vert)

        sel_verts = self.sel_verts
        sel_edges = self.sel_edges
        sel_faces = self.sel_faces

        if self.next_state == 'knife selected edge':            # overriding: if hovering over a selected edge, knife it!
            # self.nearest_edge and self.nearest_edge.select:
            #print('knifing selected, hovered edge')
            bmv = self.rfcontext.new2D_vert_mouse()
            if not bmv:
                self.rfcontext.undo_cancel()
                return 'main'
            bme0,bmv2 = self.insert_edge.split()
            bmv.merge(bmv2)
            self.rfcontext.select(bmv)
            self.mousedown = self.actions.mousedown
            xy = self.rfcontext.Point_to_Point2D(bmv.co)
            if not xy:
                #print('Could not insert: ' + str(bmv.co))
                self.rfcontext.undo_cancel()
                return 'main'
            self.prep_move(
                bmverts=[bmv],
                action_confirm=(lambda: self.actions.released('insert')),
            )
            return 'move'

        if self.next_state == 'new vertex only':
            # Vertex mode: a vertex that is not connected to anything (no edge is split)
            bmv = self.rfcontext.new2D_vert_mouse()
            if not bmv:
                self.rfcontext.undo_cancel()
                return 'main'
            self.rfcontext.select(bmv)
            self.prep_move(bmverts=[bmv], action_confirm=(lambda: self.actions.released('insert')))
            return 'move'

        if self.next_state == 'edge-extrude':
            return self._insert_extrude()

        if self.next_state == 'vert-edge':
            return self._insert_connect()

        if self.next_state in {'vert-edge', 'vert-edge-vert'}:
            bmv0,_ = self.rfcontext.nearest2D_vert(verts=self.sel_verts)
            if not bmv0:
                self.rfcontext.undo_cancel()
                return 'main'

            if self.next_state == 'vert-edge':
                if self.nearest_vert:
                    bmv1 = self.nearest_vert
                    if bmv0 == bmv1:
                        self.prep_move(
                            bmverts=[bmv0],
                            action_confirm=(lambda: self.actions.released('insert')),
                        )
                        return 'move'
                    lbmf = bmv0.shared_faces(bmv1)
                    bme = bmv0.shared_edge(bmv1)
                    if len(lbmf) == 1 and not bmv0.share_edge(bmv1):
                        # split face
                        bmf = lbmf[0]
                        bmf.split(bmv0, bmv1)
                        self.rfcontext.select(bmv1)
                        return 'main'
                    if not bme:
                        bme = self.rfcontext.new_edge((bmv0, bmv1))
                    self.rfcontext.select(bme)
                    self.prep_move(
                        bmverts=[bmv1],
                        action_confirm=(lambda: self.actions.released('insert')),
                    )
                    return 'move'

                bmv1 = self.rfcontext.new2D_vert_mouse()
                if not bmv1:
                    self.rfcontext.undo_cancel()
                    return 'main'
                if self.nearest_edge:
                    if bmv0 in self.nearest_edge.verts:
                        # selected vert already part of edge; split
                        bme0,bmv2 = self.nearest_edge.split()
                        bmv1.merge(bmv2)
                        self.rfcontext.select(bmv1)
                    else:
                        bme0,bmv2 = self.nearest_edge.split()
                        bmv1.merge(bmv2)
                        bmf = next(iter(bmv0.shared_faces(bmv1)), None)
                        if bmf:
                            if not bmv0.share_edge(bmv1):
                                bmf.split(bmv0, bmv1)
                        if not bmv0.share_face(bmv1):
                            bme = self.rfcontext.new_edge((bmv0, bmv1))
                            self.rfcontext.select(bme)
                        self.rfcontext.select(bmv1)
                else:
                    bme = self.rfcontext.new_edge((bmv0, bmv1))
                    self.rfcontext.select(bme)

            elif self.next_state == 'vert-edge-vert':
                if self.nearest_vert:
                    bmv1 = self.nearest_vert
                elif self.insert_edge and bmv0 not in self.insert_edge.verts:
                    # Edge mode: the hovered edge is split and joined by an edge, no face is made
                    bmv1 = self.rfcontext.new2D_vert_mouse()
                    if not bmv1:
                        self.rfcontext.undo_cancel()
                        return 'main'
                    _, bmv2 = self.insert_edge.split()
                    bmv1.merge(bmv2)
                else:
                    bmv1 = self.rfcontext.new2D_vert_mouse()
                    if not bmv1:
                        self.rfcontext.undo_cancel()
                        return 'main'
                if bmv0 == bmv1:
                    return 'main'
                bme = bmv0.shared_edge(bmv1) or self.rfcontext.new_edge((bmv0, bmv1))
                self.rfcontext.select(bmv1)

            else:
                return 'main'

            self.mousedown = self.actions.mousedown
            xy = self.rfcontext.Point_to_Point2D(bmv1.co)
            if not xy:
                dprint('Could not insert: ' + str(bmv1.co))
                self.rfcontext.undo_cancel()
                return 'main'
            self.prep_move(
                bmverts=[bmv1],
                action_confirm=(lambda: self.actions.released('insert')),
            )
            return 'move'

        if self.next_state == 'edge-face':
            bme,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
            if not bme: return
            bmv0,bmv1 = bme.verts

            if self.nearest_vert and not self.nearest_vert.select:
                bmv2 = self.nearest_vert
                bmf = self.rfcontext.new_face([bmv0, bmv1, bmv2])
                self.rfcontext.clean_duplicate_bmedges(bmv2)
            else:
                bmv2 = self.rfcontext.new2D_vert_mouse()
                if not bmv2:
                    self.rfcontext.undo_cancel()
                    return 'main'
                bmf = self.rfcontext.new_face([bmv0, bmv1, bmv2])

            if bmf: self.rfcontext.select(bmf)
            self.mousedown = self.actions.mousedown
            xy = self.rfcontext.Point_to_Point2D(bmv2.co)
            if not xy:
                dprint('Could not insert: ' + str(bmv2.co))
                self.rfcontext.undo_cancel()
                return 'main'
            self.prep_move(
                bmverts=[bmv2],
                action_confirm=(lambda: self.actions.released('insert')),
            )
            return 'move'

        if self.next_state == 'edge-quad':
            xy0,xy1,xy2,xy3 = self._get_edge_quad_verts()
            if xy0 is None or xy1 is None or xy2 is None or xy3 is None: return
            # a Desmos construction of how this works: https://www.desmos.com/geometry/bmmx206thi
            e0,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
            if not e0: return
            bmv0,bmv1 = e0.verts

            bmv2,_ = self.rfcontext.nearest2D_vert(point=xy2, verts=self.vis_verts, max_dist=options['polypen merge dist'])
            if not bmv2: bmv2 = self.rfcontext.new2D_vert_point(xy2)
            bmv3,_ = self.rfcontext.nearest2D_vert(point=xy3, verts=self.vis_verts, max_dist=options['polypen merge dist'])
            if not bmv3: bmv3 = self.rfcontext.new2D_vert_point(xy3)
            if not bmv2 or not bmv3:
                self.rfcontext.undo_cancel()
                return 'main'
            e1 = bmv2.shared_edge(bmv3)
            if not e1: e1 = self.rfcontext.new_edge([bmv2, bmv3])
            self.rfcontext.new_face([bmv0, bmv1, bmv2, bmv3])
            bmes = [bmv1.shared_edge(bmv2), bmv0.shared_edge(bmv3), bmv2.shared_edge(bmv3)]
            self.rfcontext.select(bmes, subparts=False)
            self.mousedown = self.actions.mousedown
            self.prep_move(
                bmverts=[bmv2, bmv3],
                action_confirm=(lambda: self.actions.released('insert')),
            )
            return 'move'

        if self.next_state == 'edge-quad-snap':
            e0,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
            e1 = self.nearest_edge
            if not e0 or not e1: return
            bmv0,bmv1 = e0.verts
            try:
                face = polypen_ops.fill_edges(self.rfcontext.rftarget.bme, e0, e1)
            except mesh_ops.MeshOpError as e:
                dprint(f'PolyPen: fill failed: {e}')
                self.rfcontext.undo_cancel()
                return 'main'
            bmv2 = next(v for v in face.verts if v not in (mesh_ops.unwrap(bmv0), mesh_ops.unwrap(bmv1)) and mesh_ops.edge_between(v, mesh_ops.unwrap(bmv1)))
            bmv3 = next(v for v in face.verts if v not in (mesh_ops.unwrap(bmv0), mesh_ops.unwrap(bmv1), bmv2))
            wrap = self.rfcontext.rftarget._wrap_bmvert
            bmv2, bmv3 = wrap(bmv2), wrap(bmv3)
            # select all non-manifold edges that share vertex with e1
            bmes = [e for e in bmv2.link_edges + bmv3.link_edges if not e.is_manifold and not e.share_face(e1)]
            if not bmes:
                bmes = [bmv1.shared_edge(bmv2), bmv0.shared_edge(bmv3)]
            self.rfcontext.select(bmes, subparts=False)
            return 'main'

        if self.next_state == 'tri-quad':
            hit_pos = self.actions.hit_pos
            if not hit_pos:
                self.rfcontext.undo_cancel()
                return 'main'
            if not self.sel_edges:
                return 'main'
            bme0,_ = self.rfcontext.nearest2D_edge(edges=self.sel_edges)
            if not bme0: return
            bmv0,bmv2 = bme0.verts
            bme1,bmv1 = bme0.split()
            bme0.select = True
            bme1.select = True
            self.rfcontext.select(bmv1.link_edges)
            if self.nearest_vert and not self.nearest_vert.select:
                self.nearest_vert.merge(bmv1)
                bmv1 = self.nearest_vert
                self.rfcontext.clean_duplicate_bmedges(bmv1)
                for bme in bmv1.link_edges: bme.select &= len(bme.link_faces)==1
                bme01,bme12 = bmv0.shared_edge(bmv1),bmv1.shared_edge(bmv2)
                if len(bme01.link_faces) == 1: bme01.select = True
                if len(bme12.link_faces) == 1: bme12.select = True
            else:
                bmv1.co = hit_pos
            self.mousedown = self.actions.mousedown
            self.rfcontext.select(bmv1, only=False)
            xy = self.rfcontext.Point_to_Point2D(bmv1.co)
            if not xy:
                dprint('Could not insert: ' + str(bmv1.co))
                self.rfcontext.undo_cancel()
                return 'main'
            self.prep_move(
                bmverts=[bmv1],
                action_confirm=(lambda: self.actions.released('insert')),
            )
            return 'move'

        nearest_edge,d = self.rfcontext.nearest2D_edge(edges=self.vis_edges)
        bmv = self.rfcontext.new2D_vert_mouse()
        if not bmv:
            self.rfcontext.undo_cancel()
            return 'main'
        if d is not None and d < self.rfcontext.drawing.scale(options['polypen insert dist']):
            bme0,bmv2 = nearest_edge.split()
            bmv.merge(bmv2)
        self.rfcontext.select(bmv)
        self.mousedown = self.actions.mousedown
        xy = self.rfcontext.Point_to_Point2D(bmv.co)
        if not xy:
            dprint('Could not insert: ' + str(bmv.co))
            self.rfcontext.undo_cancel()
            return 'main'
        self.prep_move(
                bmverts=[bmv],
                action_confirm=(lambda: self.actions.released('insert')),
            )
        return 'move'

