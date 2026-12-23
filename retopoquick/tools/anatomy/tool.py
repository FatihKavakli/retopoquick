# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
'''
Anatomical Topology tool: a joint is picked on the source, a widget with handles shows the topology it
will get, Enter makes it into mesh.

The widget is an `Elbow` (geometry/anatomy_elbow.py) in the space of the retopo object, stored on it by
core/guide_store.py: every change is one Blender undo step and the mesh stays as it is until the commit.
The handles are gizmos (gizmos.py); `elbow_live` is the widget while one of them is pulled.
'''

import time
from dataclasses import replace

import bmesh
import bpy
from mathutils import Vector

from ...config import identity
from ...config.options import options
from ...core import guide_store
from ...core.parts.sources import shared_surface
from ...core.tool import RQTool
from ...geometry import anatomy, anatomy_elbow, contour_ops, guide_strip, mesh_ops, topology_check
from ...lib import gpustate
from ...lib.blender import tag_redraw_all
from ...lib.drawing import DrawCallbacks
from ...lib.fsm import FSM
from ...lib.globals import Globals
from ...lib.maths import Point, Point2D
from ...widgets.default import RQWidget_Default_Factory

LIMITS = {'rows': (3, 64), 'segments': (6, 256), 'smooth': (0.0, 1.0)}
SETTLE = 0.15                                   # seconds without a change before the exact sections are cut
BONE_COLOR = (0.35, 0.75, 1.0, 0.9)
STATUS_COLORS = {guide_strip.WARNING: (1.0, 0.55, 0.1, 1.0), guide_strip.ERROR: (1.0, 0.2, 0.2, 1.0)}
ALWAYS = {'anatomy_type', 'anatomy_rows', 'anatomy_segments', 'anatomy_extra'}      # (also set what the next widget starts with)


def _setting(name, option=None):
    '''A setting of the widget; without a widget the one the next starts with (`option`).'''
    def get(self):
        e = self.elbow
        if e is not None: return getattr(e, name)
        return options[option] if option else getattr(anatomy_elbow.Elbow, name)
    def set(self, value): self.anatomy_change(**{name: value})
    return property(get, set)


def _settle():
    '''Timer: exact sections once the widget rests.'''
    from ...core.context import RQToolContext
    rq = RQToolContext.instance
    tool = getattr(rq, 'rftool', None)
    if not isinstance(tool, AnatomyTool): return None
    try:
        wait = tool.anatomy_settle()
        if wait is None: rq.redraw_view()
        return wait
    except ReferenceError:
        return None


class AnatomyTool(RQTool):
    name        = 'Anatomy'
    label       = identity.tool_label(name)
    description = identity.tool_description(name)
    help        = 'anatomy.md'
    shortcut    = 'anatomy tool'
    statusbar_states = {'main': lambda tool: tool.anatomy_status()}
    statusbar   = 'Click the joint on the source'

    RQWidget_Default = RQWidget_Default_Factory.create()

    anatomy_type     = property(lambda self: anatomy_elbow.KIND, lambda self, value: None)
    anatomy_rows     = _setting('rows', 'anatomy rows')
    anatomy_segments = _setting('segments', 'anatomy segments')
    anatomy_side     = _setting('side')
    anatomy_arc      = _setting('arc')
    anatomy_offset   = _setting('offset')
    anatomy_smooth   = _setting('smooth')
    _extra           = _setting('extra', 'anatomy extra')

    @property
    def anatomy_extra(self):
        '''The extra loops as an item of the panel.'''
        return f'EXTRA_{self._extra}'

    @anatomy_extra.setter
    def anatomy_extra(self, value): self._extra = int(value.rsplit('_', 1)[1])

    @RQTool.on_init
    def init(self):
        self.rfwidgets = {'default': self.RQWidget_Default(self)}
        self.clear_widget()
        self.guide_revision = 0                 # (changes with every store: the gesture is an undo step)
        self.elbow_live = None
        self._read = ('', None)
        self._picks = []
        self._preview = None
        self._exact = False
        self._changed = 0.0

    # ------------------------------------------------------------------ the widget

    @property
    def elbow(self):
        '''The widget's Elbow in the space of the retopo object, or None.'''
        if self.elbow_live is not None: return self.elbow_live
        text = guide_store.ANATOMY.text(self.rfcontext.rftarget.obj)
        if text != self._read[0]:
            try: e = anatomy_elbow.loads(text) if text else None
            except ValueError as x:
                e = None
                self._say(str(x))
            self._read = (text, e)
        return self._read[1]

    def elbow_world(self, e=None):
        '''The widget (or `e`) in world space.'''
        e = e or self.elbow
        m = self.rfcontext.rftarget.obj.matrix_world
        return e and anatomy_elbow.moved(e, m, m.median_scale)

    def elbow_local(self, e):
        '''A world space Elbow in the space of the retopo object.'''
        m = self.rfcontext.rftarget.obj.matrix_world
        return anatomy_elbow.moved(e, m.inverted(), 1 / m.median_scale)

    def _say(self, text):
        '''Message to the user.'''
        rf = self.rfcontext
        rf.show_overlay('error', f'{self.label}: {text}', rf.ERROR_MESSAGE_DURATION)

    def anatomy_store(self, e):
        '''Stores the widget, or takes it away (None): one revision, one Blender undo step.'''
        rf = self.rfcontext
        self.elbow_live = None
        text = anatomy_elbow.dumps(e) if e else ''
        self.guide_revision = guide_store.ANATOMY.write(rf.rftarget.obj, rf.rftarget.bme, text)
        self._read = (text, e)
        if e is None: self._picks = []
        tag_redraw_all('anatomy')

    def anatomy_change(self, **changes):
        '''Changes settings of the widget; the density also becomes the start of the next one.'''
        for name, (lo, hi) in LIMITS.items():
            if name in changes: changes[name] = min(max(changes[name], lo), hi)
        e = self.elbow
        rows, extra = changes.get('rows', self.anatomy_rows), changes.get('extra', self._extra)
        if extra >= rows: changes['rows'] = extra + 1
        for name in ('rows', 'segments', 'extra'):
            if name in changes: options[f'anatomy {name}'] = changes[name]
        if e is None: return
        out = replace(e, **changes)
        out = replace(out, arc=min(max(out.arc, 0), out.segments - 2))
        if out != e: self.anatomy_store(out)

    # ------------------------------------------------------------------ picking

    def _estimate(self, hits):
        '''A new widget at the picked hits; the settings of the one it replaces stay.'''
        surface = shared_surface(self.rfcontext)[1]
        if surface is None: return self._say('there is no source to look at')
        down = self.rfcontext.actions.r3d.view_rotation @ Vector((0, -1, 0))
        try: frame = anatomy.estimate(surface, hits, along=down)
        except anatomy.FrameError as x: return self._say(str(x))
        old = self.elbow
        keep = {k: getattr(old, k) for k in ('side', 'arc', 'smooth')} if old else {}
        world = anatomy_elbow.guess(frame, rows=self.anatomy_rows, segments=self.anatomy_segments, extra=self._extra, **keep)
        if old: world = replace(world, offset=self.elbow_world(old).offset)
        self.anatomy_store(self.elbow_local(world))
        if not frame.sure: self._say('the axis is a guess, check the handles')

    def _pick(self, *, add=False):
        '''Picks the joint under the mouse; `add`: one more place on the same joint.'''
        p, n, _, _ = self.rfcontext.raycast_sources_mouse()
        if p is None: return
        self._picks = (self._picks if add else []) + [(Vector(p), Vector(n), 1.0)]
        self._estimate(self._picks)

    def anatomy_from_selection(self):
        '''Puts the widget where the selected faces of the retopo mesh are.'''
        rf = self.rfcontext
        to_world = rf.target_space()[0]
        hits = []
        for f in rf.rftarget.bme.faces:
            if not f.select or f.hide: continue
            p, n, _, _ = rf.nearest_sources_Point(Point(to_world(f.calc_center_median())))
            if p is not None: hits.append((Vector(p), Vector(n), f.calc_area()))
        if not hits: return self._say('select faces around the joint, or click it on the source')
        self._picks = hits
        self._estimate(hits)

    def anatomy_flip(self):
        '''Swaps the upper and the lower end.'''
        if self.elbow: self.anatomy_store(anatomy_elbow.flipped(self.elbow))

    def anatomy_cancel(self):
        '''Takes the widget away.'''
        if self.elbow: self.anatomy_store(None)

    # ------------------------------------------------------------------ preview and commit

    def _fast(self, surface, st):
        '''Approximate section around a station, enough while the widget changes.'''
        try:
            return guide_strip.as_arrays([contour_ops.slice_fast(
                surface, st.origin, st.tangent, st.origin, rays=max(48, 4 * self.anatomy_segments))])
        except contour_ops.ContourError:
            return []

    def anatomy_preview(self):
        '''(Sleeve, data for draw_patch_preview) of the widget, built again only after a change.'''
        surface = shared_surface(self.rfcontext)[1]
        if surface is None or self.elbow is None: return None, None
        world = self.elbow_world()
        if self._preview is None or self._preview[0] != (world, id(surface)):
            self._exact, self._changed = False, time.monotonic()
            self._show(world, surface, anatomy_elbow.build(world, surface, self._fast))
        if not self._exact and self.elbow_live is None and not bpy.app.background and not bpy.app.timers.is_registered(_settle):
            bpy.app.timers.register(_settle, first_interval=SETTLE)
        return self._preview[1:]

    def _show(self, world, surface, sleeve):
        '''Keeps a sleeve as the preview.'''
        b = sleeve.build
        self._preview = ((world, id(surface)), sleeve, {
            'points': b.items, 'faces': b.faces, 'new': [True] * len(b.items), 'poles': [], 'valid': sleeve.valid})

    def anatomy_settle(self):
        '''Cuts the exact sections of the preview; the seconds to wait while the widget still changes.'''
        if self._exact or self.elbow is None or self.elbow_live is not None: return None
        left = self._changed + SETTLE - time.monotonic()
        if left > 0: return left
        surface = shared_surface(self.rfcontext)[1]
        if surface is None: return None
        world = self.elbow_world()
        self._show(world, surface, anatomy_elbow.build(world, surface))
        self._exact = True
        return None

    def anatomy_commit(self):
        '''Makes the widget into mesh: exact sections, checked in a copy, then one undo step.'''
        rf = self.rfcontext
        surface = shared_surface(self.rfcontext)[1]
        if self.elbow is None or surface is None: return
        sleeve = anatomy_elbow.build(self.elbow_world(), surface)
        if not sleeve.valid: return self._say(f'not created: {sleeve.problems[0].text}')
        bme, made = rf.rftarget.bme, sleeve.build
        to_world, to_local, _, _ = rf.target_space()
        axes, threshold = topology_check.mirror_spec(rf.rftarget)
        turn = -1 if rf.rftarget.obj.matrix_world.determinant() < 0 else 1

        def build(bm):
            '''The sleeve in a BMesh, and what is wrong with it there.'''
            verts = [mesh_ops.create_vert(bm, to_local(p)) for p in made.items]
            faces = [mesh_ops.create_face(bm, [verts[i] for i in f[::turn]], covering_face='error') for f in made.faces]
            return verts, faces, topology_check.check(bm, faces, to_world=to_world, mirror_axes=axes, mirror_threshold=threshold)

        alone = bmesh.new()
        try:
            problems = build(alone)[2]
            if problems: raise mesh_ops.MeshOpError(problems[0])
            with mesh_ops.transaction(bme, self.label): verts, faces, over = build(bme)
        except mesh_ops.MeshOpError as x:
            rf.dirty()
            return self._say(f'not created: {x}')
        finally:
            alone.free()
        if over: self._say(f'created over geometry that was already there: {over[0]}')
        for v in verts: v.normal_update()
        rf.deselect_all()
        rf.select([rf.rftarget._wrap_bmface(f) for f in faces], supparts=False, only=False)
        self.anatomy_store(None)
        rf.dirty()

    # ------------------------------------------------------------------ interface

    def panel_state(self, name):
        '''(shown, enabled) of a value or an action in the sidebar.'''
        if name in ALWAYS: return True, True
        if name == 'anatomy_from_selection': return True, self.rfcontext.rftarget.obj.data.total_face_sel > 0
        return True, self.elbow is not None

    def anatomy_status(self):
        '''What the keys do now, for the status bar.'''
        if self.elbow is None: return 'Click the joint on the source\t{{confirm}} Use the selected faces'
        return ('Drag the handles\t{{select single add}} Pick one more place\t{{insert}} Pick another joint\t'
                '{{increase width}} More rings\t{{decrease width}} Fewer rings\t{{increase count}} More segments\t'
                '{{decrease count}} Fewer segments\t{{confirm}} Create\t{{cancel}} Cancel')

    @FSM.on_state('main')
    def main(self):
        self.set_widget('default')
        if self.handle_inactive_passthrough(): return
        rf, actions = self.rfcontext, self.actions
        if actions.pressed('insert'): return self._pick()
        if actions.pressed({'select single', 'select single add'}, unpress=False):
            only = actions.pressed('select single')
            actions.unpress()
            face, _ = rf.accel_nearest2D_face(max_dist=1)
            if face is not None: return rf.select(face, only=only)
            if not only or self.elbow is None: self._pick(add=not only)
            return
        if not actions.just_pressed: return
        for action, name, step in (('increase width', 'rows', 1), ('decrease width', 'rows', -1),
                                   ('increase count', 'segments', 1), ('decrease count', 'segments', -1)):
            if actions.pressed(action): return self.anatomy_change(**{name: getattr(self, f'anatomy_{name}') + step})
        if 'MOUSE' in actions.just_pressed: return
        if actions.pressed('confirm'):
            if self.elbow is not None: self.anatomy_commit()
            elif rf.rftarget.obj.data.total_face_sel: self.anatomy_from_selection()
        elif actions.pressed('cancel'): self.anatomy_cancel()

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate({'main'})
    def draw_widget(self):
        if not getattr(self.rfcontext, 'loading_done', False): return
        e = self.elbow_world()
        if e is None: return
        rf, draw = self.rfcontext, Globals.drawing
        gpustate.blend('ALPHA')
        sleeve, data = self.anatomy_preview()
        if sleeve is not None and sleeve.build.faces: rf.draw_patch_preview(data, fill_alpha=0.15, point_size=3)
        bones = [rf.Point_to_Point2D(Point(p)) for p in (e.upper, e.center, e.lower)]
        if None not in bones: draw.draw2D_linestrip(bones, BONE_COLOR, width=2, stipple=[6, 3])
        if sleeve is None or bones[0] is None: return
        lines = [(f'Rings {e.rows} \u00b7 {e.segments}', (1, 1, 1, 0.9))]
        lines += [(s.text, STATUS_COLORS[s.level]) for s in sleeve.problems[:1]]
        rf.drawing.set_font_size(12)
        for n, (line, color) in enumerate(lines):
            at = Point2D((bones[0][0] + rf.drawing.scale(24), bones[0][1] - rf.drawing.scale(16 * n)))
            rf.drawing.text_draw2D(line, at, color=color, dropshadow=(0, 0, 0, 0.8))
