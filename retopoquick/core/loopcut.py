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

'''
Edge loop cut with Ctrl R, as Blender's (the former Loops tool), in every tool but Contour.

    Ctrl R over an edge of a quad strip / loop -> preview of the new loop, following the mouse
    LMB -> the loop is inserted at that spot, selected, and slides with the mouse while the button is
    held; release confirms (one undo step: the insert). Esc / RMB before the click: nothing changes
    Ctrl R over anything that has no quad strip -> Blender's own Ctrl R

States 'loop cut' (preview) and 'loop cut slide'. The insertion / slide logic is the Loops tool's.
'''

from .tool import RQTool

from ..lib import gpustate
from ..lib.maths import Point, Point2D, Vec, Normal, Direction, Direction2D, clamp
from ..lib.blender import tag_redraw_all
from ..lib.drawing import DrawCallbacks
from ..lib.fsm import FSM
from ..lib.globals import Globals

from ..config.options import options, themes


# the status bar of the loop cut states (each tool adds them to its statusbar_states)
LC_STATUSBAR = {
    'loop cut':       '{{quick insert}} Insert edge loop here, then drag to slide\t{{cancel}} Stop',
    'loop cut slide': 'Sliding the new loop: release to confirm\t{{cancel}} Cancel (removes it)',
}


class Draw_LoopCut():

    def lc_start(self):
        '''Ctrl R: the 'loop cut' state; its preview follows the quad strip under the mouse, as Blender's.'''
        if self.actions.pressed('draw loop cut'):
            self.lc_compute()                               # (nothing under the mouse yet: the preview appears on hover, as Blender's)
            return 'loop cut'

    def lc_widget(self, *names):
        '''The first of the tool's widgets named, else its default one (the tools have different sets).'''
        return next((self.rfwidgets[n] for n in names if n in self.rfwidgets), self.rfwidgets['default'])

    # ------------------------------------------------------------------ preview

    def lc_compute(self):
        '''The quad strip / loop through the edge under the mouse and where the cut would go
        (self.lc_edges_: [(edge, co0, co1)], self.lc_percent). False when there is none.'''
        self.lc_edges_ = None
        self.lc_nearest = None
        mouse = self.actions.mouse
        if mouse is None: return False
        edge, _ = self.rfcontext.accel_nearest2D_edge(max_dist=options['action dist'])
        if not edge or not edge.is_valid:
            edge = self.lc_face_edge(mouse)                  # (inside a face, away from its edges: its nearest edge, as Blender's)
        if not edge or not edge.is_valid: return False
        edges, is_loop = self.rfcontext.get_face_loop(edge)
        if not edges: return False
        cp0, cp1 = edges[0].verts[0].co, edges[0].verts[1].co
        out = []
        for ec in edges:
            cc0, cc1 = ec.verts[0].co, ec.verts[1].co
            if (cp1 - cp0).dot(cc1 - cc0) < 0: cc0, cc1 = cc1, cc0
            cp0, cp1 = cc0, cc1
            out.append((ec, cc0, cc1))
        c0, c1 = next(((a, b) for e, a, b in out if e == edge), (None, None))
        if c0 is None: return False                 # (diamond quads: the edge is not on its own strip)
        p0, p1 = self.rfcontext.Point_to_Point2D(c0), self.rfcontext.Point_to_Point2D(c1)
        if p0 is None or p1 is None: return False
        a, b = p1 - p0, mouse - p0
        if a.dot(a) <= 1e-7: return False
        self.lc_percent = clamp(a.dot(b) / a.dot(a), 0.02, 0.98)
        self.lc_edges_, self.lc_is_loop, self.lc_nearest = out, is_loop, edge
        return True

    def lc_face_edge(self, mouse):
        '''The edge of the face under the mouse nearest to it on screen, or None.'''
        face, _ = self.rfcontext.accel_nearest2D_face(max_dist=options['action dist'])
        if not face or not face.is_valid: return None
        P2 = self.rfcontext.Point_to_Point2D
        best, best_d = None, None
        for e in face.edges:
            p0, p1 = P2(e.verts[0].co), P2(e.verts[1].co)
            if p0 is None or p1 is None: continue
            a = p1 - p0
            t = clamp(a.dot(mouse - p0) / a.dot(a), 0, 1) if a.dot(a) > 1e-7 else 0
            d = (p0 + a * t - mouse).length
            if best_d is None or d < best_d: best, best_d = e, d
        return best

    @RQTool.on_events('mouse move', 'target change', 'view change')
    @RQTool.not_while_navigating
    @FSM.onlyinstate('loop cut')
    def lc_update(self):
        self.lc_compute()
        tag_redraw_all('Draw loop cut preview')

    @FSM.on_state('loop cut', 'enter')
    def lc_enter(self):
        self.set_widget(self.lc_widget('insert', 'hover'))
        self.rfcontext.fast_update_timer.enable(True)

    @FSM.on_state('loop cut')
    def lc_main(self):
        if self.actions.pressed({'cancel', 'draw loop cut'}, ignoremods=True): return 'main'
        if self.actions.pressed('quick insert', unpress=False, ignoremods=True):
            self.actions.unpress()
            if not self.lc_compute(): return                # (no quad strip under the click: keep looking)
            return self.lc_insert()
        if self.actions.mousemove: self.lc_compute()

    @FSM.on_state('loop cut', 'exit')
    def lc_exit(self):
        self.rfcontext.fast_update_timer.enable(False)
        tag_redraw_all('Draw loop cut done')

    # ------------------------------------------------------------------ insert

    def lc_insert(self):
        rf = self.rfcontext
        edge, percent = self.lc_nearest, self.lc_percent
        rf.undo_push('insert edge loop')
        is_looped = rf.is_quadstrip_looped(edge)
        new_verts, new_edges = [], []
        failed = False

        def split_face(v0, v1):
            nonlocal failed
            f0 = next(iter(v0.shared_faces(v1)), None)
            if not f0:
                failed = True
                return
            f1 = f0.split(v0, v1)
            new_edges.append(f0.shared_edge(f1))

        # the cut position along the hovered edge, carried along the strip (same as the preview)
        for e, flipped in rf.iter_quadstrip(edge):
            v0, v1 = e.verts
            if flipped: v0, v1 = v1, v0
            _, nv = e.split()
            nv.co = v0.co + (v1.co - v0.co) * percent
            rf.snap_vert(nv)
            if new_verts: split_face(new_verts[-1], nv)
            if failed: break
            new_verts.append(nv)
        if not failed and is_looped and len(new_verts) > 2: split_face(new_verts[-1], new_verts[0])
        if failed:
            rf.undo_cancel()
            rf.alert_user('The edge loop could not be inserted: two of its vertices do not share a face. Nothing was changed; try a different quad strip.', title=self.label, level='warning')
            return 'main'
        rf.dirty()
        rf.deselect_all()
        rf.select(new_edges)
        self.lc_prep_slide()
        if not self.lc_slide_ok: return 'main'          # (inserted, but nothing to slide along)
        return 'loop cut slide'

    # ------------------------------------------------------------------ slide (Loops tool's slide)

    def lc_prep_slide(self):
        self.lc_slide_ok = False
        P2 = self.rfcontext.Point_to_Point2D
        sel_verts = self.rfcontext.get_selected_verts()
        sel_edges = self.rfcontext.get_selected_edges()
        if not sel_verts or not sel_edges: return
        vis_verts = self.rfcontext.visible_verts(verts=sel_verts)
        vis_edges = self.rfcontext.visible_edges(verts=vis_verts, edges=sel_edges)
        edge_d = None
        for edge in vis_edges:
            p0, p1 = P2(edge.verts[0].co), P2(edge.verts[1].co)
            if not p0 or not p1: continue
            v = Direction2D(p1 - p0)
            if not edge_d: edge_d = v
            elif edge_d.dot(v) < 0: edge_d -= v
            else: edge_d += v
        if not edge_d: return
        pts = [p for p in (P2(v.co) for v in vis_verts) if p]
        if not pts: return
        self.lc_slide_point = Point2D.average(pts)
        self.lc_slide_direction = Direction2D((-edge_d.y, edge_d.x))
        self.lc_slide_vector = self.lc_slide_direction * self.drawing.scale(40)

        slide_data = {}
        working = set(sel_edges)
        while working:
            crawl = {(next(iter(working)), 1)}
            strip = set()
            while crawl:
                bme, side = crawl.pop()
                v0, v1 = bme.verts
                co0, co1 = v0.co, v1.co
                if bme not in working: continue
                working.discard(bme)
                for bmv in bme.verts:
                    if bmv not in slide_data:
                        slide_data[bmv] = {'left': [], 'orig': bmv.co, 'right': [], 'other': set(), 'flip': False}
                fl, fr = bme.get_left_right_link_faces()
                el0, el1 = (fl.neighbor_edges(bme) if fl else None) or (None, None)
                er0, er1 = (fr.neighbor_edges(bme) if fr else None) or (None, None)
                vl0 = el0.other_vert(v0) if el0 else None
                vl1 = el1.other_vert(v1) if el1 else None
                vr0 = er1.other_vert(v0) if er1 else None
                vr1 = er0.other_vert(v1) if er0 else None
                col0, col1 = (vl0.co if vl0 else None), (vl1.co if vl1 else None)
                cor0, cor1 = (vr0.co if vr0 else None), (vr1.co if vr1 else None)
                if col0 and cor0: pass
                elif col0: cor0 = co0 + (co0 - col0)
                elif cor0: col0 = co0 + (co0 - cor0)
                else: continue
                if col1 and cor1: pass
                elif col1: cor1 = co1 + (co1 - col1)
                elif cor1: col1 = co1 + (co1 - cor1)
                else: continue
                strip |= {v0, v1}
                if side < 0: col0, cor0, col1, cor1 = cor0, col0, cor1, col1
                for v, other, key, vec in ((v0, vl0, 'left', col0 - co0), (v0, vr0, 'right', co0 - cor0),
                                           (v1, vl1, 'left', col1 - co1), (v1, vr1, 'right', co1 - cor1)):
                    if other not in slide_data[v]['other']:
                        slide_data[v][key].append(vec)
                        slide_data[v]['other'].add(other)
                for bmn in {bme.get_next_edge_in_strip(bmv) for bmv in bme.verts}:
                    if bmn not in working: continue
                    n0, n1 = bmn.verts
                    crawl.add((bmn, side * (1 if (v1 == n0 or v0 == n1) else -1)))

            def fn(bmv, key):
                if not self.rfcontext.is_visible(bmv.co, occlusion_test_override=True): return
                p0 = P2(bmv.co)
                if not p0: return
                m = 1 if key == 'left' else -1
                for v in slide_data[bmv][key]:
                    p1 = P2(bmv.co + v * m)
                    if p1: yield p1 - p0
            l = [v for b in strip for v in fn(b, 'left')]
            r = [v for b in strip for v in fn(b, 'right')]
            wrong = [v for v in l if self.lc_slide_direction.dot(v) < 0] + [v for v in r if self.lc_slide_direction.dot(v) > 0]
            if len(wrong) > (len(l) + len(r)) / 2:
                for b in strip: slide_data[b]['flip'] = not slide_data[b]['flip']
        self.lc_slide_data = slide_data
        self.lc_mouse_down = self.actions.mouse
        self.lc_slide_ok = True

    @FSM.on_state('loop cut slide', 'enter')
    def lc_slide_enter(self):
        self.rfcontext.split_target_visualization_selected()
        self.rfcontext.set_accel_defer(True)
        self.set_widget(self.lc_widget('hidden' if options['hide cursor on tweak'] else 'hover'))
        self.rfcontext.fast_update_timer.enable(True)
        tag_redraw_all('Draw loop slide')

    @FSM.on_state('loop cut slide')
    def lc_slide(self):
        if self.actions.released('quick insert', ignoremods=True) or self.actions.pressed('confirm'):
            return 'main'
        if self.actions.pressed('cancel', ignoremods=True):
            self.rfcontext.undo_cancel()                    # the inserted loop is removed too
            self.actions.unuse('quick insert', ignoremods=True, ignoremulti=True)
            return 'main'
        if not self.actions.mousemove_stop: return
        a, b = self.lc_slide_vector, (self.actions.mouse - self.lc_mouse_down).project(self.lc_slide_direction)
        percent = clamp(a.dot(b) / a.dot(a), -1, 1)
        for bmv, d in self.lc_slide_data.items():
            mp = -percent if d['flip'] else percent
            vecs = d['left' if mp > 0 else 'right']
            if not vecs: continue
            bmv.co = d['orig'] + sum((v * mp for v in vecs), Vec((0, 0, 0))) / len(vecs)
            self.rfcontext.snap_vert(bmv)
        self.rfcontext.dirty()

    @FSM.on_state('loop cut slide', 'exit')
    def lc_slide_exit(self):
        self.rfcontext.fast_update_timer.enable(False)
        self.rfcontext.set_accel_defer(False)
        self.rfcontext.clear_split_target_visualization()
        tag_redraw_all('Draw loop slide done')

    # ------------------------------------------------------------------ drawing

    @DrawCallbacks.on_draw('post2d')
    @RQTool.not_while_navigating
    @FSM.onlyinstate('loop cut')
    def lc_draw(self):
        if not getattr(self, 'lc_edges_', None): return
        P2, t = self.rfcontext.Point_to_Point2D, self.lc_percent
        pts = [p for p in (P2(c0 + (c1 - c0) * t) for _, c0, c1 in self.lc_edges_) if p]
        if self.lc_is_loop and pts: pts.append(pts[0])
        if len(pts) < 2: return
        gpustate.blend('ALPHA')
        Globals.drawing.draw2D_linestrip(pts, themes['new'], width=2, stipple=[6, 3])

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate('loop cut slide')
    def lc_draw_slide(self):
        gpustate.blend('ALPHA')
        Globals.drawing.draw2D_line(
            self.lc_slide_point + self.lc_slide_vector * 1000, self.lc_slide_point - self.lc_slide_vector * 1000,
            (0.1, 1.0, 1.0, 1.0), color1=(0.1, 1.0, 1.0, 0.0), width=2, stipple=[2, 2])
