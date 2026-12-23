# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
'''
Anatomical Topology tool: a joint is picked on the source, a widget with handles shows the topology it
will get, Enter makes it into mesh, joined to the open loops of the retopo mesh next to its ends.

The widget is an `Elbow` (geometry/anatomy_elbow.py) in the space of the retopo object, stored on it by
core/guide_store.py: every change is one Blender undo step and the mesh stays as it is until the commit.
The handles are gizmos (gizmos.py); `elbow_live` is the widget while one of them is pulled.
'''

import math
import time
from dataclasses import fields, replace

import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

from ...config import identity
from ...config.options import options
from ...core import anatomy_presets, guide_store
from ...core.parts.sources import shared_surface
from ...core.tool import RQTool
from ...geometry import anatomy, anatomy_elbow, anatomy_join, anatomy_preset, contour_ops, guide_strip, mesh_ops, patch_solver, topology_check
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
MARK_COLOR = (1.0, 0.45, 0.85, 1.0)             # what can be set of a preset, on the mesh it was made of
STATUS_COLORS = {guide_strip.WARNING: (1.0, 0.55, 0.1, 1.0), guide_strip.ERROR: (1.0, 0.2, 0.2, 1.0)}
ALWAYS = {'anatomy_type', 'anatomy_rows', 'anatomy_segments', 'anatomy_extra'}      # (also set what the next widget starts with)
BUILT_IN = {'anatomy_rows', 'anatomy_segments', 'anatomy_extra', 'anatomy_side', 'anatomy_arc'}     # (a preset has none of these)
PRESET = 'P:'                                   # before the name of a preset where the type of a joint is meant


def _setting(name, option=None):
    '''A setting of the widget; without a widget, or with a preset that has no such setting, the one the next starts with (`option`).'''
    def get(self):
        e = self.elbow
        if e is not None and not (option and getattr(e, 'preset', '')): return getattr(e, name)
        return options[option] if option else getattr(anatomy_elbow.Elbow, name)
    def set(self, value): self.anatomy_change(**{name: value})
    return property(get, set)


def _count(i):
    '''The number of the loop setting `i` of a preset.'''
    def get(self): return (*self.anatomy_counts, *(1,) * anatomy_preset.MAX_LOOPS)[i]
    def set(self, value):
        counts = self.anatomy_counts
        if i < len(counts): self.anatomy_change(counts=(*counts[:i], min(max(value, 1), anatomy_preset.MAX_COUNT), *counts[i + 1:]))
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

    anatomy_rows     = _setting('rows', 'anatomy rows')
    anatomy_segments = _setting('segments', 'anatomy segments')
    anatomy_side     = _setting('side')
    anatomy_arc      = _setting('arc')
    anatomy_offset   = _setting('offset')
    anatomy_smooth   = _setting('smooth')
    anatomy_triangle = _setting('triangle')
    _extra           = _setting('extra', 'anatomy extra')
    anatomy_count_1, anatomy_count_2, anatomy_count_3, anatomy_count_4 = map(_count, range(anatomy_preset.MAX_LOOPS))

    @property
    def anatomy_extra(self):
        '''The pattern as an item of the panel.'''
        return f'EXTRA_{self._extra}'

    @anatomy_extra.setter
    def anatomy_extra(self, value): self._extra = int(value.rsplit('_', 1)[1])

    @property
    def preset(self):
        '''The name of the preset of the widget, or of the next one; empty for a joint.'''
        e, kind = self.elbow, options['anatomy type']
        if e is not None: return getattr(e, 'preset', '')
        return kind[len(PRESET):] if kind.startswith(PRESET) and anatomy_presets.get(kind[len(PRESET):]) else ''

    @property
    def shape(self):
        '''The Shape of the preset, or None.'''
        return anatomy_presets.get(self.preset) if self.preset else None

    @property
    def anatomy_type(self):
        '''What the widget makes: a joint, or a preset with PRESET before its name.'''
        if self.preset: return PRESET + self.preset
        if self.elbow is not None: return self.elbow.type
        kind = options['anatomy type']
        return 'ELBOW' if kind.startswith(PRESET) else kind

    @anatomy_type.setter
    def anatomy_type(self, value):
        old, was = self.elbow, self.shape
        options['anatomy type'] = value
        if old is None or value == self.anatomy_type: return
        shape, name = (anatomy_presets.get(value[len(PRESET):]), value[len(PRESET):]) if value.startswith(PRESET) else (None, '')
        surface, e = shared_surface(self.rfcontext)[1], self.elbow_world()
        flat = lambda s: s is not None and not s.tube
        if flat(was) != flat(shape):
            if surface is None: return
            hit = None if flat(was) else surface.raycast(e.center, e.outer)
            return self._estimate([(*(hit or surface.nearest(e.center))[:2], 1.0)])
        if flat(shape): world = anatomy_preset.guess_patch(name, shape, e.center, e.outer, Vector(e.upper) - Vector(e.lower), offset=e.offset, triangle=e.triangle)
        else:
            base = {f.name: getattr(e, f.name) for f in fields(anatomy_elbow.Elbow)}
            if shape: world = anatomy_preset.with_shape(anatomy_preset.Placed(**base, preset=name, counts=self._counts.get(name, ())), shape)
            else:
                rows, segments, extra = self.anatomy_rows, self.anatomy_segments, self._extra
                world = anatomy_elbow.Elbow(**{**base, 'type': value, 'rows': rows, 'segments': segments, 'extra': extra, 'arc': min(e.arc, segments - 2)})
        self.anatomy_store(self.elbow_local(world))

    @property
    def anatomy_counts(self):
        '''The numbers of the loop settings of the preset, of the widget or as the next one starts.'''
        shape = self.shape
        if shape is None: return ()
        counts = self.elbow.counts if self.elbow is not None else self._counts.get(self.preset, ())
        return tuple(counts) if len(counts) == len(shape.counts) else shape.counts

    @RQTool.on_init
    def init(self):
        self.rfwidgets = {'default': self.RQWidget_Default(self)}
        self.clear_widget()
        self.guide_revision = 0                 # (changes with every store: the gesture is an undo step)
        self.elbow_live = None
        self._read = ('', None)
        self._picks = []
        self._counts = {}                       # preset -> the numbers its next widget starts with
        self._marks = (None, None)
        self._borders = ((), [])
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
            try: self._read = (text, anatomy_preset.loads(text) if text else None)
            except ValueError as x:
                self._read = (text, None)
                self._say(str(x))
        name = getattr(self._read[1], 'preset', '')
        if name and anatomy_presets.get(name) is None:
            new = anatomy_presets.current(name)
            gone = anatomy_presets.get(new) is None
            self._read = (text, None if gone else replace(self._read[1], preset=new))
            if gone: self._say(f'the preset {name} of this widget is gone')
        return self._read[1]

    def elbow_world(self, e=None):
        '''The widget (or `e`) in world space.'''
        e = e or self.elbow
        m = self.rfcontext.rftarget.obj.matrix_world
        return e and anatomy_preset.moved(e, m, m.median_scale)

    def elbow_local(self, e):
        '''A world space Elbow in the space of the retopo object.'''
        m = self.rfcontext.rftarget.obj.matrix_world
        return anatomy_preset.moved(e, m.inverted(), 1 / m.median_scale)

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
        if self.preset:
            if 'counts' in changes: self._counts[self.preset] = changes['counts']
            if e is not None and replace(e, **changes) != e: self.anatomy_store(replace(e, **changes))
            return
        rows, extra = changes.get('rows', self.anatomy_rows), changes.get('extra', self._extra)
        if rows < anatomy_elbow.least_rows(extra): changes['rows'] = anatomy_elbow.least_rows(extra)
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
        up = self.rfcontext.actions.r3d.view_rotation @ Vector((0, 1, 0))
        old, kind = self.elbow_world(), options['anatomy type']
        name = kind[len(PRESET):] if kind.startswith(PRESET) else ''
        shape = anatomy_presets.get(name) if name else None
        if shape is not None and not shape.tube:
            if up.z > math.cos(math.radians(30)): up = Vector((0, 0, 1))
            hit = surface.nearest(sum((Vector(p) * w for p, _, w in hits), Vector()) / sum(w for *_, w in hits))
            keep = {k: getattr(old, k) for k in ('offset', 'triangle', 'smooth')} if old else {}
            world = anatomy_preset.guess_patch(name, shape, hit[0], hit[1], up, counts=self._counts.get(name, ()), **keep)
            return self.anatomy_store(self.elbow_local(anatomy_preset.fit_patch(world, shape, self.anatomy_borders())))
        try: frame = anatomy.estimate(surface, hits, along=-up)
        except anatomy.FrameError as x: return self._say(str(x))
        keep = {k: getattr(old, k) for k in ('side', 'arc', 'smooth', 'triangle', 'offset')} if old else {}
        if shape is not None: world = anatomy_preset.guess_tube(name, shape, frame, counts=self._counts.get(name, ()), **keep)
        else: world = anatomy_elbow.guess(frame, rows=self.anatomy_rows, segments=self.anatomy_segments, extra=self._extra, type=options['anatomy type'], **keep)
        world = anatomy_elbow.fit(world, frame.size, self.anatomy_borders())
        world = replace(world, arc=min(world.arc, world.segments - 2))
        self.anatomy_store(self.elbow_local(world))
        if not frame.sure: self._say('the axis is a guess, check the handles')

    def _pick(self, *, add=False):
        '''Picks the joint under the mouse; `add`: one more place on the same joint.'''
        p, n, _, _ = self.rfcontext.raycast_sources_mouse()
        if p is None: return
        options['anatomy type'] = self.anatomy_type         # (an undo can have brought another widget)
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
        options['anatomy type'] = self.anatomy_type
        self._picks = hits
        self._estimate(hits)

    def anatomy_renamed(self, old, new):
        '''A preset has another name: the widget and the next one follow.'''
        options['anatomy type'] = PRESET + new
        if old in self._counts: self._counts[new] = self._counts.pop(old)
        if getattr(self.elbow, 'preset', '') in (old, new): self.anatomy_store(replace(self.elbow, preset=new))

    def anatomy_flip(self):
        '''Swaps the upper and the lower end.'''
        if self.elbow: self.anatomy_store(anatomy_preset.flipped(self.elbow))

    def anatomy_handles(self):
        '''The Handles of the widget in world space.'''
        e, shape = self.elbow_world(), self.shape
        if e is None: return []
        if shape is None: return anatomy_elbow.handles(e)
        sleeve = self.anatomy_preview()[0]
        return anatomy_preset.handles(e, shape, sleeve.spots if sleeve else ())

    def on_source(self, handle):
        '''Whether a handle slides on the source.'''
        return handle.id.startswith('point') or handle.id == 'center' and self.shape is not None and not self.shape.tube

    def anatomy_pull(self, start, grabbed, spots, value, ray, *, alone=False):
        '''The live widget while a handle is pulled: from the world space widget `start`, `ray` (origin, direction) under the mouse.'''
        shape, normal = self.shape, None
        if shape is None: e = anatomy_elbow.drag(start, grabbed.id, value, alone=alone)
        else:
            if self.on_source(grabbed):
                surface = shared_surface(self.rfcontext)[1]
                hit = surface.raycast(*ray) or surface.nearest(value)
                value, normal = hit[:2]
            e = anatomy_preset.drag(start, grabbed.id, value, shape, spots, normal=normal, alone=alone)
        self.elbow_live = self.elbow_local(e)

    def anatomy_cancel(self):
        '''Takes the widget away.'''
        if self.elbow: self.anatomy_store(None)

    # ------------------------------------------------------------------ preview and commit

    def _fast(self, surface, st):
        '''Approximate section around a station, enough while the widget changes.'''
        try:
            return guide_strip.as_arrays([contour_ops.slice_fast(
                surface, st.origin, st.tangent, st.origin, rays=anatomy_preset.COLUMNS if self.preset else max(48, 4 * self.anatomy_segments))])
        except contour_ops.ContourError:
            return []

    def anatomy_borders(self):
        '''The open loops of the retopo mesh, read again only after a change of it.'''
        target = self.rfcontext.rftarget
        key = target.get_version(selection=False), id(target.bme), tuple(map(tuple, target.obj.matrix_world))
        if key != self._borders[0] or not all(v.is_valid for b in self._borders[1] for v in b.verts):
            self._borders = key, anatomy_join.borders(target.bme, self.rfcontext.target_space()[0])
        return self._borders[1]

    def _build(self, world, surface, **kw):
        '''The sleeve of a world space Elbow, joined to the retopo mesh.'''
        shape, kw = self.shape, {**kw, 'borders': self.anatomy_borders(), 'to_world': self.rfcontext.target_space()[0]}
        return anatomy_elbow.build(world, surface, **kw) if shape is None else anatomy_preset.build(world, shape, surface, **kw)

    def _checked(self, world, surface):
        '''(the sleeve with exact sections, the retopo faces it lies on); what a copy of the mesh says against it is
        among its problems.'''
        rf, covered = self.rfcontext, set()
        sleeve = self._build(world, surface)
        if not sleeve.valid: return sleeve, covered
        made = sleeve.build
        if rf.rftarget.obj.matrix_world.determinant() < 0: made.faces = [f[::-1] for f in made.faces]
        patch_solver.orient_like_neighbours(made)
        to_world, to_local, _, _ = rf.target_space()
        axes, threshold = topology_check.mirror_spec(rf.rftarget)
        text = patch_solver.validate(rf.rftarget.bme, made, to_world=to_world, to_local=to_local, mirror_axes=axes,
                                     mirror_threshold=threshold, covered=covered)
        if covered: text.insert(0, f'{len(covered)} face(s) are in the way, move the ends or delete them')
        sleeve.problems[:0] = [guide_strip.Status(guide_strip.ERROR, t) for t in text]
        return sleeve, covered

    def anatomy_preview(self):
        '''(Sleeve, data for draw_patch_preview) of the widget, built again only after a change.'''
        surface = shared_surface(self.rfcontext)[1]
        if surface is None or self.elbow is None: return None, None
        world, _ = self.elbow_world(), self.anatomy_borders()
        if self._preview is None or self._preview[0] != (world, id(surface), self._borders[0], self.shape):
            self._exact, self._changed = False, time.monotonic()
            self._show(world, surface, self._build(world, surface, section=self._fast))
        if not self._exact and self.elbow_live is None and not bpy.app.background and not bpy.app.timers.is_registered(_settle):
            bpy.app.timers.register(_settle, first_interval=SETTLE)
        return self._preview[1:]

    def _show(self, world, surface, sleeve, covered=()):
        '''Keeps a sleeve as the preview, and the places of the retopo faces it lies on.'''
        b, to_world = sleeve.build, self.rfcontext.target_space()[0]
        ids = range(len(b.items))
        self._preview = ((world, id(surface), self._borders[0], self.shape), sleeve, {
            'points': [b.pos(i) for i in ids], 'faces': b.faces, 'new': [b.is_new(i) for i in ids], 'poles': [], 'valid': sleeve.valid,
            'covered': [[to_world(v.co) for v in f.verts] for f in covered]})

    def anatomy_settle(self):
        '''Cuts the exact sections of the preview; the seconds to wait while the widget still changes.'''
        if self._exact or self.elbow is None or self.elbow_live is not None: return None
        left = self._changed + SETTLE - time.monotonic()
        if left > 0: return left
        surface = shared_surface(self.rfcontext)[1]
        if surface is None: return None
        world = self.elbow_world()
        self._show(world, surface, *self._checked(world, surface))
        self._exact = True
        return None

    def anatomy_commit(self):
        '''Makes the widget into mesh and joins it to its neighbours: checked in a copy, then one undo step.'''
        rf = self.rfcontext
        surface = shared_surface(self.rfcontext)[1]
        if self.elbow is None or surface is None: return
        sleeve = self._checked(self.elbow_world(), surface)[0]
        if not sleeve.valid: return self._say(f'not created: {sleeve.problems[0].text}')
        bme = rf.rftarget.bme
        try:
            with mesh_ops.transaction(bme, self.label): faces = patch_solver.build_into(bme, sleeve.build, rf.target_space()[1])
        except mesh_ops.MeshOpError as x:
            rf.dirty()
            return self._say(f'not created: {x}')
        for v in {v for f in faces for v in f.verts}: v.normal_update()
        rf.deselect_all()
        rf.select([rf.rftarget._wrap_bmface(f) for f in faces], supparts=False, only=False)
        self.anatomy_store(None)
        rf.dirty()

    # ------------------------------------------------------------------ interface

    def panel_state(self, name):
        '''(shown, enabled) of a value or an action in the sidebar.'''
        if name.startswith('anatomy_count_'): return int(name[-1]) <= len(self.anatomy_counts), True
        if self.preset and name in BUILT_IN: return False, False
        if name in ALWAYS: return True, True
        if name == 'anatomy_from_selection': return True, self.rfcontext.rftarget.obj.data.total_face_sel > 0
        return True, self.elbow is not None

    def panel_label(self, name, label):
        '''The label of a value: the user names the loop settings of a preset.'''
        if not name.startswith('anatomy_count_') or self.shape is None: return label
        loops, i = self.shape.loops, int(name[-1]) - 1
        return loops[i].name if i < len(loops) else label

    def anatomy_status(self):
        '''What the keys do now, for the status bar.'''
        if self.elbow is None: return 'Click the place on the source\t{{confirm}} Use the selected faces'
        if self.preset:
            names = [l.name for l in self.shape.loops[:2]]
            keys = [f'{{{{{k}}}}} {way} {n}' for n, pair in zip(names, (('increase width', 'decrease width'), ('increase count', 'decrease count')))
                    for k, way in zip(pair, ('More', 'Fewer'))]
            return '\t'.join(['Drag the handles', '{{insert}} Pick another place', *keys, '{{confirm}} Create', '{{cancel}} Cancel'])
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
            if not actions.pressed(action): continue
            attr = {'rows': 'anatomy_count_1', 'segments': 'anatomy_count_2'}[name] if self.preset else f'anatomy_{name}'
            return setattr(self, attr, getattr(self, attr) + step)
        if 'MOUSE' in actions.just_pressed: return
        if actions.pressed('confirm'):
            if self.elbow is not None: self.anatomy_commit()
            elif rf.rftarget.obj.data.total_face_sel: self.anatomy_from_selection()
        elif actions.pressed('cancel'): self.anatomy_cancel()

    def _draw_covered(self, data):
        '''Red over the retopo faces that are in the way.'''
        rf, tris = self.rfcontext, []
        for face in data['covered'] if data else ():
            co = [rf.Point_to_Point2D(Point(p)) for p in face]
            if all(co):
                for a, b in zip(co[1:], co[2:]): tris += (co[0], a, b)
        rf._draw2D_batch('TRIS', tris, (1.0, 0.1, 0.1, 0.5))

    def _marked(self):
        '''(places of the points, [(name, places)] of the loops) of the preset in the bar while the mesh it was made of is there.'''
        shape, target = self.shape, self.rfcontext.rftarget
        ids = {*shape.points, *(i for l in shape.loops for i in l.path)} if shape else ()
        if not ids: return (), ()
        key = shape, target.get_version(selection=False), id(target.bme), self.rfcontext._mesh_sig()
        if self._marks[0] != key:
            verts, to_world = target.bme.verts, self.rfcontext.target_space()[0]
            tree = KDTree(len(verts))
            for i, v in enumerate(verts): tree.insert(to_world(v.co), i)
            tree.balance()
            near = [tree.find(shape.verts[i])[2] for i in ids]
            there = all(d is not None and d <= anatomy_preset.SAME * shape.extent for d in near)
            at = lambda path: [Vector(shape.verts[i]) for i in path]
            self._marks = key, (at(shape.points), [(l.name, at(l.path)) for l in shape.loops]) if there else ((), ())
        return self._marks[1]

    def _draw_marks(self):
        '''The points and loop settings of a preset over the mesh it was made of.'''
        rf, draw = self.rfcontext, Globals.drawing
        points, loops = self._marked()
        gpustate.blend('ALPHA')
        rf.drawing.set_font_size(12)
        for name, path in loops:
            path = [rf.Point_to_Point2D(Point(p)) for p in path]
            if None in path: continue
            draw.draw2D_linestrip(path, MARK_COLOR, width=4)
            at = path[len(path) // 2]
            rf.drawing.text_draw2D(name, Point2D((at[0] + rf.drawing.scale(8), at[1])), color=MARK_COLOR, dropshadow=(0, 0, 0, 0.8))
        points = [p for p in (rf.Point_to_Point2D(Point(p)) for p in points) if p]
        if points: draw.draw2D_points(points, MARK_COLOR, radius=6)

    @DrawCallbacks.on_draw('post2d')
    @FSM.onlyinstate({'main'})
    def draw_widget(self):
        if not getattr(self.rfcontext, 'loading_done', False): return
        e = self.elbow_world()
        if e is None: return self._draw_marks()
        rf, draw = self.rfcontext, Globals.drawing
        gpustate.blend('ALPHA')
        sleeve, data = self.anatomy_preview()
        if sleeve is not None and sleeve.build.faces: rf.draw_patch_preview(data, fill_alpha=0.15, point_size=3)
        self._draw_covered(data)
        bones = [rf.Point_to_Point2D(Point(p)) for p in (e.upper, e.center, e.lower)]
        if None not in bones: draw.draw2D_linestrip(bones, BONE_COLOR, width=2, stipple=[6, 3])
        if sleeve is None or bones[0] is None: return
        joined = ' and '.join(name for name, on in zip(('upper', 'lower'), sleeve.joined) if on)
        shape = self.shape
        size = ' \u00b7 '.join([self.preset, *(f'{l.name} {n}' for l, n in zip(shape.loops, self.anatomy_counts))]) if shape else f'Rings {e.rows} \u00b7 {e.segments}'
        if shape and not shape.tube: joined = joined and 'surrounding'
        lines = [(size + (f' \u00b7 joins the {joined} loop' if joined else ''), (1, 1, 1, 0.9))]
        lines += [(s.text, STATUS_COLORS[s.level]) for s in sleeve.problems[:1]]
        rf.drawing.set_font_size(12)
        for n, (line, color) in enumerate(lines):
            at = Point2D((bones[0][0] + rf.drawing.scale(24), bones[0][1] - rf.drawing.scale(16 * n)))
            rf.drawing.text_draw2D(line, at, color=color, dropshadow=(0, 0, 0, 0.8))
