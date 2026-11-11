'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson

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
Regional Auto Retopo (hover smart fill), one layer for the tools that draw boundaries.

    NO REGION       no closed empty boundary in the target
    VALID REGION    regions exist, the cursor is not inside one: nothing drawn
    HOVER           the cursor is inside a region: the ghost preview (cached solution) is drawn
    PREVIEW HOVERED the cursor is over a ghost face: drawn a little stronger
    COMMITTING      double-click over the ghost: revalidated, committed as one undo step
    INVALID         no valid solution: the boundary is outlined red, the status bar says why

Caches (dirty flags by version):
    regions    target topology version (+ BMesh identity: undo replaces it)
    2D outline regions + view version (hit testing is screen space, cheap per mouse move)
    solution   region + topology version + solver settings (the solver runs once per region,
               on first hover; moving the cursor inside the region only redraws)
Nothing is written to the mesh before the double-click; Esc dismisses the ghost until the cursor
leaves the region.
'''

import time

from mathutils import Vector

from ...addon_common.common import gpustate
from ...addon_common.common.blender import tag_redraw_all
from ...addon_common.common.drawing import DrawCallbacks, CC_DRAW, CC_2D_LINE_LOOP
from ...addon_common.common.globals import Globals
from ...addon_common.common.maths import Point
from ...config.options import options
from ..rfmesh import regional, patch_solver, topology_check, mesh_ops

TOOLS = {'PolyPen', 'PolyStrips', 'Strokes', 'Contours', 'Select'}     # brushes, Patches (own preview), Knife (click inserts): off


class RetopoFlow_Regional:

    # ------------------------------------------------------------------ caches

    def rg_active(self):
        return bool(options['regional fill']) and getattr(self, 'rftool', None) is not None and self.rftool.name in TOOLS

    def rg_space(self):
        xform = self.rftarget.xform
        mm = self.rftarget.mirror_mod
        to_world = lambda co: Vector(xform.l2w_point(Point(co)))
        if mm and (mm.x or mm.y or mm.z):
            to_local = lambda p: Vector(self.rftarget.symmetry_real(Point(p), from_world=True, to_world=False))
        else:
            to_local = lambda p: Vector(xform.w2l_point(Point(p)))
        def project(p):
            q = self.nearest_sources_Point(Point(p))[0]
            return Vector(q) if q is not None else None
        axes, th = topology_check.mirror_spec(self.rftarget)
        return to_world, to_local, project, axes, th

    def rg_topo_key(self):
        return (self.rftarget.get_version(selection=False), id(self.rftarget.bme))

    def rg_regions(self):
        key = self.rg_topo_key()
        if getattr(self, '_rg_regions_key', None) != key:
            t = time.perf_counter()
            self._rg_regions = regional.find_regions(self.rftarget.bme, self.rg_space()[0], classify_all=False)
            self._rg_regions_key = key
            self._rg_solutions = {}
            self._rg_timing = {'regions ms': (time.perf_counter() - t) * 1000}
        return self._rg_regions

    def rg_outlines(self):
        regions = self.rg_regions()
        key = (self._rg_regions_key, self.get_view_version())
        if getattr(self, '_rg_outlines_key', None) != key:
            P2 = self.Point_to_Point2D
            outs = []
            for r in regions:
                ps = [P2(Point(p)) for p in r.points]
                if all(p is not None for p in ps):
                    xs, ys = [p.x for p in ps], [p.y for p in ps]
                    outs.append(([(p.x, p.y) for p in ps], (min(xs), min(ys), max(xs), max(ys))))
                else:
                    outs.append(None)
            self._rg_outlines, self._rg_outlines_key = outs, key
        return self._rg_outlines

    def rg_settings(self):
        return patch_solver.Settings(split_angle=options['patches angle'])

    def rg_solution(self, region):
        '''(solution or None, input, message) for a region; solved once per topology version.'''
        cache = self._rg_solutions
        if region.key not in cache:
            t = time.perf_counter()
            to_world, to_local, project, axes, th = self.rg_space()
            try:
                cache[region.key] = regional.solve(self.rftarget.bme, region, self.rg_settings(), to_world=to_world,
                                                   to_local=to_local, project=project, mirror_axes=axes, mirror_threshold=th)
            except mesh_ops.MeshOpError as e:
                cache[region.key] = (None, None, str(e))
            self._rg_timing['solve ms'] = (time.perf_counter() - t) * 1000
        return cache[region.key]

    # ------------------------------------------------------------------ hover / input

    def rg_hover(self, xy=None):
        '''The region under the cursor (the smallest one containing it), or None.'''
        if not self.rg_active(): return None
        xy = xy if xy is not None else self.actions.mouse
        if xy is None: return None
        best = None
        x, y = xy.x, xy.y
        for r, out in zip(self.rg_regions(), self.rg_outlines()):
            if out is None: continue
            poly, (x0, y0, x1, y1) = out
            if not (x0 <= x <= x1 and y0 <= y <= y1) or not regional.inside_polygon((x, y), poly): continue
            # classified only when the cursor is inside (cheap per move); the outline of existing faces is
            # not a region (the cursor is over real geometry)
            if regional.classify(r, self.rg_space()[0]) == regional.NOT_EMPTY: continue
            # a boundary being worked on (e.g. the ring Build just made, a loop being edited: selected)
            # gets no ghost; it shows again once the selection is elsewhere
            if any(v.is_valid and v.select for v in r.verts): continue
            if best is None or r.area < best.area: best = r
        return best

    def rg_over_preview(self, sol, xy):
        P2 = self.Point_to_Point2D
        pv = sol.preview()
        pts = [P2(Point(p)) for p in pv['points']]
        for f in pv['faces']:
            poly = [pts[i] for i in f]
            if all(poly) and regional.inside_polygon((xy.x, xy.y), [(p.x, p.y) for p in poly]): return True
        return False

    def rg_handle_input(self):
        '''Before the tool sees the event (like the curve handles). Returns True when consumed.'''
        if not self.rg_active():
            self._rg_hover = None
            return None
        r = self.rg_hover()
        if r is None or (getattr(self, '_rg_dismissed', None) is not None and r.key != self._rg_dismissed):
            self._rg_dismissed = None                    # left the dismissed region: it may show again
        prev = getattr(self, '_rg_hover', None)
        self._rg_hover = r
        if (prev is None) != (r is None) or (prev is not None and r is not None and prev.key != r.key):
            tag_redraw_all('regional hover changed')
        if r is None or r.key == getattr(self, '_rg_dismissed', None): return None
        if self.actions.pressed('cancel', unpress=False):
            self.actions.unpress()
            self._rg_dismissed = r.key
            tag_redraw_all('regional dismissed')
            return True
        if self.actions.pressed('regional fill', unpress=False):
            sol, pin, msg = self.rg_solution(r)
            if sol is None or not self.rg_over_preview(sol, self.actions.mouse): return None
            self.actions.unpress()
            self.rg_commit(r)
            return True
        return None

    def rg_commit(self, region):
        '''Revalidate against the current mesh, commit as one undo step, select the patch's outline.'''
        sol, pin, msg = self.rg_solution(region)
        to_world, to_local, project, axes, th = self.rg_space()
        def fail(text):
            if hasattr(self, 'show_overlay'): self.show_overlay('error', f'Smart Fill: {text}', self.ERROR_MESSAGE_DURATION)
            return None
        if sol is None: return fail(msg or 'no valid solution')
        sol.problems = patch_solver.validate(self.rftarget.bme, sol.B, to_world=to_world, to_local=to_local,
                                             replace_faces=pin.replace_faces, mirror_axes=axes, mirror_threshold=th)
        if not sol.valid: return fail('not created: ' + sol.problems[0])
        self.undo_push('auto fill region')
        try:
            new = patch_solver.commit(self.rftarget.bme, sol, pin, to_local=to_local)
        except mesh_ops.MeshOpError as e:
            self.undo_cancel()
            return fail(str(e))
        problems = topology_check.check(self.rftarget.bme, new, to_world=to_world, mirror_axes=axes, mirror_threshold=th)
        if problems:
            self.undo_cancel()
            return fail('not created: ' + problems[0])
        self.deselect_all()
        outer = patch_solver.patch_border(new)
        if outer: self.select([self.rftarget._wrap_bmedge(e) for e in outer], supparts=False, only=False)
        self._rg_hover = None
        self.dirty()                                     # topology version: regions, handles, accel rebuild
        tag_redraw_all('auto fill committed')
        return new

    def rg_status(self):
        '''Status bar text while hovering a region (None otherwise).'''
        r = getattr(self, '_rg_hover', None)
        if r is None or r.key == getattr(self, '_rg_dismissed', None): return None
        sol, pin, msg = self.rg_solution(r)
        if sol is None: return f'Smart Fill: {msg}'
        q = sol.quality or {}
        extra = ', '.join(x for x in (f"{q['tris']} tri" if q.get('tris') else '', f"{q['poles']} poles" if q.get('poles') else '') if x)
        return f'Smart Fill: {{{{regional fill}}}} create {q.get("faces", len(sol.B.faces))} faces ({sol.kind.lower()}{", " + extra if extra else ""})\t{{{{cancel}}}} Hide'

    # ------------------------------------------------------------------ drawing

    @DrawCallbacks.on_draw('post2d')
    def rg_draw(self):
        if not getattr(self, 'loading_done', False) or self.fsm.state != 'main': return
        r = getattr(self, '_rg_hover', None)
        if r is None or not self.rg_active() or r.key == getattr(self, '_rg_dismissed', None): return
        sol, pin, msg = self.rg_solution(r)
        gpustate.blend('ALPHA')
        if sol is None:
            # INVALID: the boundary outlined, the reason is in the status bar
            P2 = self.Point_to_Point2D
            CC_DRAW.line_width(2)
            with Globals.drawing.draw(CC_2D_LINE_LOOP) as draw:
                draw.color((1.0, 0.3, 0.3, 0.8))
                for p in r.points:
                    q = P2(Point(p))
                    if q: draw.vertex(q)
            return
        over = self.actions.mouse is not None and self.rg_over_preview(sol, self.actions.mouse)
        CC_DRAW.stipple(pattern=[3, 3])
        CC_DRAW.line_width(1.5)
        # a ghost: faint fill and lines (stronger when the cursor is over it), never like real faces
        self.draw_patch_preview(sol.preview(), fill_alpha=0.16 if over else 0.08, line_alpha=0.75 if over else 0.45, point_size=3)
        CC_DRAW.stipple()
