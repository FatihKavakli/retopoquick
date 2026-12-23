# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2023 CG Cookie / Orange Turbine (RetopoFlow; parts of this file come from it)
# Copyright (C) 2026 Fatih Kavaklı (RetopoQuick)
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''
Native tools, phase 3b (see docs/milestones/NATIVE_UI_PHASE3B.md).

No modal session: a native tool is a Blender WorkSpaceTool whose keymap calls short operators.

- RQToolContext: the tool context, kept while a native tool is active in Edit Mode. It holds the
  source surfaces (BVH queries) and the target (Blender's own edit BMesh, wrapped). Nothing is
  scaled, hidden, marked or drawn in its place: Blender draws the edit mesh, the context only
  draws the tool's previews (a draw handler).
- retopoquick.hover (MOUSEMOVE, modifier keys; passes the event on): updates the tool's
  hover state (nearest geometry, previews).
- retopoquick.gesture (LMB, the tool's keys): one gesture, from the press until the tool
  is idle again. It is a normal Blender operator with UNDO: each gesture is one step in
  Blender's own undo history (Ctrl Z / Shift Ctrl Z, Edit > Undo History).

The tools' interaction code (their state machines, mesh operations, previews) is the same code
the session ran; the session framework around it (the modal operator, its event loop, the HTML
interface, its own undo stack between gestures, the unit-box scaling) is not used.
'''

import time
import traceback

import bpy
import bmesh

from ..config.options import options
from ..config.keymaps import get_keymaps
from ..lib.blender import tag_redraw_all
from ..lib.globals import Globals
from ..lib.useractions import ActionHandler
from ..lib.utils import Dict
from ..lib.blender_context import BlenderContext

from . import guide_store
from .parts.blender_objects import RQContext_Blender_Objects
from .parts.sources import RQContext_Sources, SourceRef, clear_source_arrays
from .parts.spaces import RQContext_Spaces
from .parts.target import RQContext_Target
from .parts.tools import RQContext_Tools
from .parts.undo import RQContext_Undo
from .parts.selection import RQContext_Selection
from .parts.overlays import RQContext_Overlays
from .parts.regional import RQContext_Regional
from .parts.curve_handles import RQContext_CurveHandles
from .parts.statusbar import RQContext_StatusBar
from ..geometry.mesh import RQSource, RQTarget
from ..lib.maths import BBox
from ..geometry.source_query import SourceIndex
from ..geometry.snapping import Snapper

# the internal names of the tools (all of them run natively)
NATIVE_TOOLS = ['PolyPen', 'PolyStrips', 'Strokes', 'Contours', 'Patches', 'Tweak', 'Relax', 'Anatomy']
# tools a native tool hands over to internally (Draw: K for Cut)
NATIVE_HELPERS = {'PolyPen': ('Knife',)}
# states in which a tool only shows what a click would do (hover / modifier previews): a gesture
# ends when its button is released and the tool is in one of them
HOVER_STATES = {
    'PolyPen': {'main', 'previs insert'},
    'Knife':   {'main', 'insert'},
    'PolyStrips': {'main'},
    'Strokes':    {'main', 'previs insert'},
    'Contours':   {'main'},
    'Patches':    {'main'},
    'Tweak':      {'main'},
    'Relax':      {'main'},
    'Anatomy':    {'main'},
}
# the tool's own snapshots kept between gestures (Trace's = / - re-make the strip just made from the one
# before it); Blender's undo is the undo history
NATIVE_UNDO_KEEP = 3
# a script drives the context itself (tests): the hover / gesture operators leave events alone and the
# tool watcher does not free the context
HELD = False
# recent native events (op, event, tool state), for tests and bug reports
TRACE = []
_TRACE_DROPPED = [0]


def trace(*a):
    TRACE.append(a)
    if len(TRACE) > 800:
        _TRACE_DROPPED[0] += len(TRACE) - 400
        del TRACE[:-400]


def trace_count():
    '''How many entries were ever traced (a position for trace_since).'''
    return _TRACE_DROPPED[0] + len(TRACE)


def trace_since(n):
    '''The entries traced after trace_count() returned n (those still kept).'''
    return TRACE[max(0, n - _TRACE_DROPPED[0]):]


class RQToolContext(
    RQContext_Selection,
    RQContext_Overlays,
    RQContext_CurveHandles,
    RQContext_Regional,
    RQContext_Undo,
    RQContext_Tools,
    RQContext_Target,
    RQContext_Sources,
    RQContext_Spaces,
    RQContext_Blender_Objects,
    BlenderContext,
):
    instance = None

    # the contextual status bar (tool / widget / curve / Smart Fill texts with the user's keys)
    statusbar_text = RQContext_StatusBar.statusbar_text
    update_statusbar = RQContext_StatusBar.update_statusbar
    substitute_keymaps = RQContext_StatusBar.substitute_keymaps

    class _State:
        '''What the session's state machine said (asked by the status bar, Smart Fill's drawing): natively
        'curve handle' while a curve handle is dragged, else idle between events.'''
        def __init__(self, ctx): self.ctx = ctx
        @property
        def state(self): return 'curve handle' if getattr(self.ctx, '_ch_state', False) else 'main'
    ERROR_MESSAGE_DURATION = 3.0
    SNAP_MARKER_DURATION = 0.75

    # ------------------------------------------------------------------ life

    @classmethod
    def get(cls, context, tool_name):
        '''The context for this edit object and tool; built or rebuilt when needed. None when
        native tools cannot run here (no surface to snap to, not a mesh in Edit Mode).'''
        obj = context.edit_object
        if context.mode != 'EDIT_MESH' or obj is None or obj.type != 'MESH': return None
        inst = cls.instance
        if inst is not None and not inst._still_valid(context):
            inst.free()
            inst = None
        if inst is None:
            inst = cls(context)
            if not inst.ok:
                inst.free()
                return None
            cls.instance = inst
            inst._save_warning(context)
        inst._set_context(context)
        inst._ensure_tool(tool_name)
        return inst

    @classmethod
    def free_instance(cls):
        had = cls.instance is not None
        if had: cls.instance.free()
        cls.instance = None
        if had:
            # the tool's last preview must not stay on screen (another tool, undo, a file loaded)
            try:
                for win in bpy.context.window_manager.windows:
                    for area in win.screen.areas:
                        if area.type == 'VIEW_3D': area.tag_redraw()
            except Exception:
                pass

    def __init__(self, context):
        self.ok = False
        self.context = context
        self.obj = context.edit_object
        self.document = None
        self.loading_done = True
        self.unit_scaling_factor = 1.0              # (no unit-box scaling: real units)
        self.rftool = None
        self._rftool_return = None
        self._overlay = None
        self._operating = False                     # a gesture is running
        self._nav = False                           # (navigation is Blender's own, never inside a tool event)
        self._nav_time = 0.0
        self._hover_ui = False
        self.fsm = RQToolContext._State(self)
        self.grease_marks = []                      # (the session's grease pencil marks: not used natively)
        self._ch_state = False                      # a curve handle is being dragged
        self.consumed = self.consumed_by_state = False
        self._set_context(context)
        self.fast_update_timer = self.actions.start_timer(120.0, enabled=False)
        sources = [o for o in self.get_sources(ignore_unused_mark=True) if o is not self.obj]
        if not sources: return
        self._source_key = self._sources_key(sources)
        self._setup_target()
        self._setup_sources(sources)
        self.setup_sources_symmetry()
        self.init_undo()
        self._make_tools()
        from ..geometry import mirror_viz
        from .overlay import DrawMemo, TransientOverlays
        self.overlays = TransientOverlays()
        self._draw_memo = DrawMemo(max_entries=64)
        self.update_overlay_theme()
        self._known = self._mesh_sig()
        layout = RQToolContext._layouts.get(self.mesh_key())
        if layout: self.ch_restore_layout(layout)        # (a state Blender's undo / redo came back to)
        self.ok = True

    _warned_files = set()

    def _save_warning(self, context):
        """Once per file: Blender's Auto Save is off, or the file was never saved (the session's checks,
        same options). Natively Blender's own auto save runs as usual."""
        key = bpy.data.filepath or '<unsaved>'
        if key in RQToolContext._warned_files: return
        RQToolContext._warned_files.add(key)
        msgs = []
        try:
            if options['check auto save'] and not context.preferences.filepaths.use_auto_save_temporary_files:
                msgs.append('Auto Save is off in Preferences > Save & Load: changes are not saved automatically')
        except Exception: pass
        if options['check unsaved'] and not bpy.data.filepath:
            msgs.append('this file is not saved yet')
        if msgs: self.show_overlay('warning', '; '.join(msgs), 8.0)

    def free(self):
        trace('free')
        try:
            if getattr(self, '_statusbar_raw', None) is not None: bpy.context.workspace.status_text_set(None)
        except Exception: pass
        for t in getattr(self, 'rftools', []):
            try: t.deactivate('native context freed')
            except Exception: pass
        from .tool import RQTool
        if RQTool.rfcontext is self:
            for attr in ('rfcontext', 'drawing', 'actions', 'document'): setattr(RQTool, attr, None)
        try: self.fast_update_timer.done()
        except Exception: pass
        # the user-action state (one Actions object for everything) is not handed on to a session that
        # starts next: it begins with its own
        try:
            if hasattr(self, 'actions'): self.actions.done()
        except Exception: pass
        for attr in ('snapper', 'source_index', 'rftarget', 'rfsources', 'rftools', '_undostack'):
            if hasattr(self, attr):
                try: delattr(self, attr)
                except Exception: pass

    def _sources_key(self, sources):
        return tuple((o.name, o.data.as_pointer() if o.data else 0, tuple(map(tuple, o.matrix_world)), len(o.data.polygons) if o.data else 0)
                     for o in sorted(sources, key=lambda o: o.name))

    def _still_valid(self, context):
        try:
            if context.edit_object is not self.obj: return False
            if not self.rftarget.bme.is_valid: return False
            # (Blender's undo / redo is caught by its handlers; leaving Edit Mode frees the BMesh: is_valid)
            if tuple(map(tuple, self.obj.matrix_world)) != self._target_matrix: return False
            if self._mirror_sig() != self._target_mirror: return False      # (symmetry added / changed)
            sources = [o for o in self.get_sources(ignore_unused_mark=True) if o is not self.obj]
            return self._sources_key(sources) == self._source_key
        except (ReferenceError, AttributeError):
            return False

    # ------------------------------------------------------------------ setup (no drawing, hiding, marking or scaling)

    def _setup_target(self):
        self.rftarget = RQTarget.new(self.obj, self.unit_scaling_factor, auto_pin_layer=False)
        self.rftarget_draw = _NoRender()            # (Blender draws the edit mesh)
        assert self.rftarget.edit_backed, 'native tools need the target in Edit Mode'
        self._target_matrix = tuple(map(tuple, self.obj.matrix_world))
        self._target_mirror = self._mirror_sig()
        self.rftarget_version = None
        self.accel_defer_recomputing = False
        self.accel_data_all   = Dict(get_default=None)
        self.accel_data_sel   = Dict(get_default=None)
        self.accel_data_unsel = Dict(get_default=None)
        self.accel_recompute = True
        self._draw_count = 0

    def _mirror_sig(self):
        return tuple((m.name, tuple(m.use_axis), m.show_viewport) for m in self.obj.modifiers if m.type == 'MIRROR')

    def _setup_sources(self, sources):
        self.rfsources = [SourceRef(o) for o in sources]     # (no mesh copy: see parts/sources.py)
        self.source_index = SourceIndex([rfs.obj for rfs in self.rfsources], context=bpy.context)
        def ray(xy):
            r = self.Point2D_to_Ray(xy, min_dist=self.drawing.space.clip_start)
            return r.o, r.d
        self.snapper = Snapper(self.source_index, to_screen=self.Point_to_Point2D, ray=ray)
        self._last_snap = None
        self.sources_bbox = BBox.merge(rfs.get_bbox() for rfs in self.rfsources)
        self._detected_bad_normals = False
        self._warned_bad_normals = False

    def _make_tools(self):
        from .tool import RQTool
        wanted = set(NATIVE_TOOLS) | {h for hs in NATIVE_HELPERS.values() for h in hs}
        RQTool.defer_recomputing = True
        self.rftools = [cls(self) for cls in RQTool.registry if cls.name in wanted]
        RQTool.defer_recomputing = False

    def _set_context(self, context):
        self.context = context
        if not hasattr(self, 'actions'):
            self.actions = ActionHandler(context, get_keymaps(force_reload=False))
        self.actions.update_context(context)
        self.drawing = Globals.drawing
        sp = context.space_data if context.space_data and context.space_data.type == 'VIEW_3D' else None
        if sp is not None and context.region is not None:
            self.drawing.set_region(context.area, sp, context.region, sp.region_3d, context.window)
        from .tool import RQTool
        RQTool.rfcontext, RQTool.drawing, RQTool.actions, RQTool.document = self, self.drawing, self.actions, None

    def _ensure_tool(self, name):
        tool = next((t for t in self.rftools if t.name == name), None)
        if tool is None: return
        cur = self.rftool
        if cur is not None and (cur is tool or getattr(cur, 'host', None) == name): return
        self._select_rftool(tool)

    # ------------------------------------------------------------------ what the session provided, natively

    def _update_rftool_ui(self):
        tag_redraw_all('RetopoQuick tool changed')

    def update_ui(self): pass
    def header_text_set(self, *args, **kwargs): pass
    def instrument_write(self, action): pass
    def split_target_visualization(self, *a, **kw): pass         # (Blender draws the edit mesh)
    def split_target_visualization_selected(self): pass
    def clear_split_target_visualization(self): pass
    def dirty_render(self): pass
    def hide_target(self): pass

    def show_overlay(self, kind, text, duration=None):
        # (the session's transient overlays, read by tools and tests; natively the text goes to the status bar)
        try: self.overlays.push(kind, text, duration or self.ERROR_MESSAGE_DURATION)
        except Exception: pass
        self._overlay = (text, time.time() + (duration or self.ERROR_MESSAGE_DURATION))
        try: bpy.context.workspace.status_text_set(f'RetopoQuick: {text}')
        except Exception: pass
        bpy.app.timers.register(self._clear_overlay, first_interval=duration or self.ERROR_MESSAGE_DURATION)

    def _clear_overlay(self):
        self._overlay = None
        self._statusbar_raw = None                  # (the tool's hint is written again on the next event)
        try: bpy.context.workspace.status_text_set(None)
        except Exception: pass
        return None

    def alert_user(self, message=None, *args, level='warning', **kwargs):
        self.show_overlay(level, ' '.join(str(message or '').split())[:200])

    def show_pie_menu(self, entries, callback, highlighted=None, **kwargs):
        '''A Blender pie menu with the entries; choosing one calls the tool's callback.'''
        NativePie.entries = [e if isinstance(e, str) else e[0] for e in entries]
        NativePie.values = [e if isinstance(e, str) else (e[1] if len(e) > 1 else e[0]) for e in entries]
        NativePie.callback = callback
        bpy.ops.wm.call_menu_pie(name=RETOPOQUICK_MT_pie.bl_idname)

    def setup_smart_selection_painting(self, bmelem_types, *, use_select_tool=False, selecting=True, deselect_all=False,
                                       fn_filter_bmelem=None, kwargs_select=None, kwargs_deselect=None, kwargs_filter=None, **kwargs):
        '''Selection painting (the session's): a drag that starts on an element selects the connected
        path from it to the element under the mouse (Build: Shift drag over quads selects a strip).
        Natively it runs in the context, as the curve handles do: feed() drives it until the
        release. A drag that starts on nothing is Blender's own (box select): the session switched
        to its Select tool there.'''
        from collections import deque
        from functools import partial
        from ..geometry.mesh_wrapper import RQVert, RQEdge, RQFace
        vis_accel = self.get_accel_visible()
        kwargs_filter, kwargs_select, kwargs_deselect = kwargs_filter or {}, kwargs_select or {}, kwargs_deselect or {}

        def fn_filter(bmelem):
            if not bmelem: return False
            return True if not fn_filter_bmelem else fn_filter_bmelem(bmelem, **kwargs_filter)

        def get_bmelem(*a, **kw):
            for kind, nearest in (('vert', self.accel_nearest2D_vert), ('edge', self.accel_nearest2D_edge), ('face', self.accel_nearest2D_face)):
                if kind in bmelem_types:
                    bmelem, _ = nearest(*a, vis_accel=vis_accel, **kw)
                    if fn_filter(bmelem): return bmelem
            return None

        bmelem_first = get_bmelem(max_dist=options['select dist'])
        if not bmelem_first: return None
        bmelem_type, vis_elems = {
            RQVert: ('vert', self.accel_vis_verts),
            RQEdge: ('edge', self.accel_vis_edges),
            RQFace: ('face', self.accel_vis_faces),
        }[type(bmelem_first)]
        bmelem_types = {bmelem_type}
        selecting |= not bmelem_first.select
        kwargs.update(kwargs_select if selecting else kwargs_deselect)
        if selecting: kwargs['only'] = False
        # walk from the first element to all connected visible geometry
        path_to_first, working = {}, deque()
        def add(frm, to):
            if to not in vis_elems or to in path_to_first or not fn_filter(to): return
            working.append((frm, to))
        add(None, bmelem_first)
        while working:
            frm, el = working.popleft()
            if el in path_to_first: continue
            path_to_first[el] = frm
            if bmelem_type == 'vert':
                for e in el.link_edges:
                    for v in e.verts: add(el, v)
            elif bmelem_type == 'edge':
                for v in el.verts:
                    for e in v.link_edges: add(el, e)
            else:
                for e in el.edges:
                    for f in e.link_faces: add(el, f)
        fn_select = partial((self.select if selecting else self.deselect), **kwargs)
        self._paint = Dict(fn_get_bmelem=get_bmelem, path_to_first=path_to_first, fn_select=fn_select,
                           previous_selection=[], last_bmelem=bmelem_first)
        self.undo_push('smart select' if selecting else 'smart deselect')
        if deselect_all: self.deselect_all()
        fn_select(bmelem_first)
        self.set_accel_defer(True)
        return None             # (the tool stays where it is; the context paints until the release)

    def _paint_update(self):
        opts = self._paint
        bmelem = opts.fn_get_bmelem()
        if not bmelem or bmelem not in opts.path_to_first or bmelem == opts.last_bmelem: return
        opts.last_bmelem = bmelem
        for (bme, sel) in opts.previous_selection: bme.select = sel
        current = []
        while bmelem:
            current.append(bmelem)
            bmelem = opts.path_to_first[bmelem]
        opts.previous_selection = [(b, b.select) for b in current]
        opts.fn_select(current)

    def _paint_step(self):
        '''One event of selection painting; False when it ended.'''
        if self.actions.pressed('cancel'):
            self.undo_cancel()
            self.actions.unuse('select paint', ignoremods=True, ignoremulti=True)
            self.actions.unuse('select paint add', ignoremods=True, ignoremulti=True)
            return False
        if not self.actions.using({'select paint', 'select paint add'}, ignoremods=True):
            return False
        if self.actions.mousemove: self._paint_update()
        return True

    def _paint_end(self):
        self._paint = None
        self.set_accel_defer(False)

    # ------------------------------------------------------------------ events

    def feed(self, context, event):
        '''One event for the tool (Blender event -> the tool's actions -> its state machine).'''
        self._set_context(context)
        self.actions.update(context, event)
        self.actions.hit_pos, self.actions.hit_norm, _, _ = self.raycast_sources_mouse()
        tool = self.rftool
        if tool is None: return None
        # every event is a new frame for the tools' once-per-frame updates (the session counted redraws)
        from .tool import RQTool
        self._draw_count += 1
        tool._new_frame()
        sig = self._mesh_sig()
        if sig != self._known:
            # a selection-only operator keeps the geometry: no BVH / visibility rebuild (it froze dense meshes on every click)
            selection_only = sig[:3] == self._known[:3] and _last_op_is_selection()
            self._known = sig                       # Blender's own operators (or a script) changed the mesh
            self.undo_clear()                       # (the tool's snapshots are of the mesh before that change)
            self.dirty(selectionOnly=selection_only)
        if event.type == 'TIMER':
            # (the session called the tools' timer callbacks on its timer events)
            tool._callback('timer')
            if tool.rfwidget: tool.rfwidget._callback_widget('timer')
        try: self.mirror_viz_update()               # (cached: rebuilt only when mode / axes / sources change)
        except Exception as e: print(f'RetopoQuick symmetry display: {e}')
        view = self.get_view_version()
        if getattr(self, 'view_version', None) != view:
            self.view_version = view
            tool._callback('view change')
            if tool.rfwidget: tool.rfwidget._callback_widget('view change')
        version = self.rftarget.get_version()
        if self.rftarget_version != version:
            self.rftarget_version = version
            tool._callback('target change')
            if tool.rfwidget: tool.rfwidget._callback_widget('target change')
        # the shared curve handles (Build: on), then Smart Fill (hover an empty closed region: ghost fill,
        # double-click creates it) see the event before the tool, as in the session
        if getattr(self, '_paint', None) is not None:
            if not self._paint_step(): self._paint_end()
            return self._handled()
        if self._ch_state:
            if _state_fn(RQContext_CurveHandles.ch_drag_main)(self) == 'main':
                _state_fn(RQContext_CurveHandles.ch_drag_exit)(self)
                self._ch_state = False
            return self._handled()
        if self.tool_idle():
            ch = self.ch_handle_input()
            if ch == 'curve handle':
                _state_fn(RQContext_CurveHandles.ch_drag_enter)(self)
                self._ch_state = True
                return self._handled()
            if ch: return self._handled()
            if self.rg_handle_input(): return self._handled()
        v0 = self.rftarget.get_version()
        ret = self._steps()
        if event.value == 'RELEASE':
            # a click's release is seen by released() only after the next unpress (the session got
            # a timer or mouse event right after it): settle it here
            self.actions.unpress()
            ret = self._steps()
        if self.rftarget.get_version() != v0: self.consumed = True
        tool = self.rftool
        trace('feed', event.type, event.value, event.ctrl, tool.name if tool else None, tool._fsm.state if tool else None, len(self.rftarget.bme.verts))
        self.write()                                # (writes the edit mesh: Blender redraws it)
        self._show_status()
        self.redraw_view()
        return ret

    def redraw_view(self):
        '''Redraw the 3D View the event came from: the tools' previews follow the mouse. (The session
        redrew it after every event; tag_redraw_all only marks a redraw, which nothing performs
        natively, so previews showed only when the mesh changed.) One area only: cheap.'''
        area = getattr(self.context, 'area', None)
        try:
            if area is not None and area.type == 'VIEW_3D':
                area.tag_redraw()
                return
            win = getattr(self.context, 'window', None) or bpy.context.window
            for a in (win.screen.areas if win else ()):
                if a.type == 'VIEW_3D': a.tag_redraw()
        except ReferenceError:
            pass

    def write(self):
        '''Writes the target to the edit mesh when it changed (and remembers it as known).'''
        self.rftarget.clean()
        self._known = self._mesh_sig()

    # the curve handles' edited layouts (inserted points, handle types) by mesh state: Blender's undo /
    # redo rebuild the context, which then gets the layout of the state it finds (the session kept them
    # in its own undo steps)
    _layouts = {}

    def mesh_key(self):
        bm = self.rftarget.bme
        return (self.obj.name, len(bm.verts), len(bm.edges), len(bm.faces), hash(tuple(tuple(v.co) for v in bm.verts)),
                tuple(i for i, e in enumerate(bm.edges) if e.select))

    def remember_layout(self):
        try: layout = self.ch_layout_state()
        except Exception: layout = None
        if not layout: return
        RQToolContext._layouts[self.mesh_key()] = layout
        while len(RQToolContext._layouts) > 64: RQToolContext._layouts.pop(next(iter(RQToolContext._layouts)))

    def content_sig(self):
        '''The mesh as the user sees it (elements, positions, selection): did a key do anything? (The
        target's version is not enough: some tool actions mark it changed even when they did nothing.)'''
        bm = self.rftarget.bme
        simple = (int, float, str, bool, type(None))
        def values(d):
            out = []
            for k, v in sorted(d.items()):
                if isinstance(v, simple): out.append((k, v))
                elif isinstance(v, dict): out.append((k, tuple((kk, vv) for kk, vv in sorted(v.items(), key=lambda x: str(x[0])) if isinstance(vv, simple))))
            return tuple(out)
        tool = values(self.rftool.__dict__) if self.rftool is not None else ()    # (Patch's strategy, rings, ...)
        return (len(bm.verts), len(bm.edges), len(bm.faces), hash(tuple(tuple(v.co) for v in bm.verts)),
                sum(1 for v in bm.verts if v.select), sum(1 for e in bm.edges if e.select), sum(1 for f in bm.faces if f.select),
                hash(tool), hash(tuple((k, options[k]) for k in sorted(options.keys()) if isinstance(options[k], simple))))

    def _mesh_sig(self):
        '''What tells that the mesh changed outside the tool: its element counts and the last of
        Blender's operators that ran (not ours). An outside change resets the tool's state (e.g. Trace's
        "the strip just made"); our own writes must not look like one (the depsgraph reports them too).'''
        bm = self.rftarget.bme
        op = None
        try:
            ops = bpy.context.window_manager.operators
            if len(ops):
                last = ops[-1]
                op = getattr(self, '_known', (None,) * 4)[3] if last.bl_idname.startswith('RETOPOQUICK_OT') else last.as_pointer()
        except Exception:
            pass
        return (len(bm.verts), len(bm.edges), len(bm.faces), op)

    def _handled(self):
        '''The curve handles or Smart Fill took the event (not the tool).'''
        self.consumed = self.consumed_by_state = True
        self.write()
        self._show_status()
        self.redraw_view()
        return None

    def _show_status(self):
        '''The tool's contextual hint in Blender's status bar (as in the session); a message shown by
        show_overlay (an error) stays until it times out.'''
        if self._overlay is not None: return
        try: self.update_statusbar()
        except Exception as e: print(f'RetopoQuick status bar: {e}')

    def _steps(self):
        ret = None
        # the session ran a state machine step per event and saw several events per gesture (the
        # modifier key, then the mouse); here one event may have to carry the tool through more
        # than one state (main -> previs insert -> insert): steps until the state settles
        def pending(fsm):
            return fsm._state_next is not None and fsm._state_next != fsm._state
        for _ in range(6):
            tool = self.rftool
            if tool is None: break
            st = tool._fsm.state
            w = tool.rfwidget
            if w is not None:
                ws = w._fsm.state
                w._fsm_update()
                if w._fsm.state != ws or pending(w._fsm): self.consumed = self.consumed_by_state = True
                if w._fsm.state != 'main': break          # (the widget is busy: like the session, the tool waits)
            ret = tool._fsm_update()
            if tool._fsm.state != st or pending(tool._fsm):
                self.consumed = self.consumed_by_state = True
                if tool._fsm.state != st: trace('step', tool.name, st, '->', tool._fsm.state)
            # state machines change state on their next update (a pending transition), and a tool that
            # switched its widget has a widget that has not seen the event yet (F with Sculpt: the brush
            # widget then starts the brush sizing): step again until nothing is pending
            if (self.rftool is tool and tool._fsm.state == st and tool.rfwidget is w
                    and not pending(tool._fsm) and not (w is not None and pending(w._fsm))):
                break
        return ret

    def tool_timers(self):
        '''A tool timer runs (Sculpt / Relax apply their brush on its ticks while the button is held).'''
        from ..lib.timerhandler import TimerHandler
        return TimerHandler.live_count() > 0

    def tool_idle(self):
        tool = self.rftool
        if tool is None: return True
        if self._ch_state or getattr(self, '_paint', None) is not None: return False
        w = tool.rfwidget
        return tool._fsm.state in HOVER_STATES.get(tool.name, {'main'}) and (w is None or w._fsm.state in getattr(w, 'idle_states', {'main'}))

    # ------------------------------------------------------------------ drawing (the tool's previews only)

    def draw(self, phase):
        tool = self.rftool
        if tool is None: return
        try:
            if phase == 'post3d':
                self.draw_symmetry()                     # (the mirror display on the sources)
                tool._draw.reset_pre()                   # (a new frame: the tools' predraw runs again)
                if tool.rfwidget: tool.rfwidget._draw.reset_pre()
                tool._draw_post3d()
                if tool.rfwidget: tool.rfwidget._draw_post3d()
            else:
                if self.tool_idle(): self.rg_draw()       # (the Smart Fill ghost)
                self.ch_draw()                           # (the curve handles)
                tool._draw_post2d()
                if tool.rfwidget: tool.rfwidget._draw_post2d()
        except Exception as e:
            print(f'RetopoQuick native draw: {type(e).__name__}: {e}')


class _NoRender:
    '''Where the session's own target renderer was called: Blender draws the edit mesh.'''
    split = None                                    # (no split visualization buffers)
    def replace_rfmesh(self, *a, **kw): pass
    def dirty(self, *a, **kw): pass
    def split_visualization(self, *a, **kw): pass
    def replace_opts(self, *a, **kw): pass


# ----------------------------------------------------------------------------- pie menu

class NativePie:
    entries, values, callback = [], [], None


class RETOPOQUICK_MT_pie(bpy.types.Menu):
    bl_idname = 'RETOPOQUICK_MT_pie'
    bl_label = 'RetopoQuick'

    def draw(self, context):
        pie = self.layout.menu_pie()
        for i, label in enumerate(NativePie.entries):
            pie.operator(RETOPOQUICK_OT_pie_choose.bl_idname, text=label).index = i


class RETOPOQUICK_OT_pie_choose(bpy.types.Operator):
    bl_idname = 'retopoquick.pie_choose'
    bl_label = 'Choose'
    bl_options = {'INTERNAL'}
    index: bpy.props.IntProperty()

    def execute(self, context):
        if NativePie.callback and 0 <= self.index < len(NativePie.values):
            NativePie.callback(NativePie.values[self.index])
        tag_redraw_all('RetopoQuick pie')
        return {'FINISHED'}


# ----------------------------------------------------------------------------- operators

def _state_fn(fn):
    '''A session state machine handler, called directly (natively there is no session FSM).'''
    return getattr(fn, '__wrapped__', fn)


def _native_tool_name(context):
    if HELD: return None
    from ..ui.interface import active_tool_idname, IDNAME_TO_TOOL
    name = IDNAME_TO_TOOL.get(active_tool_idname(context))
    return name if name in NATIVE_TOOLS else None


def _last_op_is_selection():
    '''Whether Blender's last registered operator only changes the selection (click, box, lasso, loop, select menu).'''
    try:
        ops = bpy.context.window_manager.operators
        if not len(ops): return False
        idname = ops[-1].bl_idname
    except Exception:
        return False
    return idname.startswith('VIEW3D_OT_select') or (idname.startswith('MESH_OT_') and 'select' in idname) or idname == 'MESH_OT_shortest_path_pick'


def _keep_vertex_select(context):
    '''With a RetopoQuick tool, Vertex select stays on beside the user's mode (2: vertex + edge):
    Blender draws the vertex dots only then, and a click near a vertex picks the vertex.'''
    ts = context.tool_settings
    if not ts.mesh_select_mode[0]:
        ts.mesh_select_mode = (True, *ts.mesh_select_mode[1:])


class RETOPOQUICK_OT_hover(bpy.types.Operator):
    '''Updates the RetopoQuick tool under the mouse (nearest geometry, previews)'''
    bl_idname = 'retopoquick.hover'
    bl_label = 'RetopoQuick Hover'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        name = _native_tool_name(context)
        if name is None: return {'PASS_THROUGH'}
        _keep_vertex_select(context)
        if RQToolContext.instance is not None and RQToolContext.instance._operating: return {'PASS_THROUGH'}
        rq = RQToolContext.get(context, name)
        if rq is None: return {'PASS_THROUGH'}
        try:
            if rq.tool_idle(): rq.feed(context, event)
        except Exception as e:
            print(f'RetopoQuick native hover: {type(e).__name__}: {e}')
            traceback.print_exc(limit=4)
        return {'PASS_THROUGH'}


class _KeyEvent:
    '''A Blender event seen as another key's press / release (the rest, mouse and modifiers, is the real event's).'''
    __slots__ = ('_event', 'type', 'value')

    def __init__(self, event, type, value):
        self._event, self.type, self.value = event, type, value

    def __getattr__(self, name): return getattr(self._event, name)


def tool_uses_key(name, key):
    '''Whether the native tool `name` has an action on the plain `key`.'''
    return (key, {}) in tool_keys(name)


class RETOPOQUICK_OT_gesture(bpy.types.Operator):
    '''Uses the RetopoQuick tool (one click / drag; one undo step)'''
    bl_idname = 'retopoquick.gesture'
    bl_label = 'RetopoQuick'
    bl_options = {'REGISTER', 'UNDO'}
    press_key: bpy.props.StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        if self.press_key:
            return self._tap(context, event)
        return self._start(context, event)

    def _start(self, context, event):
        name = _native_tool_name(context)
        trace('gesture invoke', event.type, event.value, name)
        if name is None: return {'PASS_THROUGH'}
        rq = RQToolContext.get(context, name)
        if rq is None:
            self.report({'WARNING'}, 'RetopoQuick needs a visible mesh to snap to')
            return {'CANCELLED'}
        self.rq = rq
        self.key = event.type
        self.v0 = rq.rftarget.get_version()
        self.g0 = getattr(rq.rftool, 'guide_revision', 0)
        self.content0 = rq.content_sig() if event.type not in {'LEFTMOUSE', 'RIGHTMOUSE'} else None
        rq._operating = True
        rq.consumed = rq.consumed_by_state = False
        self.depth0 = len(rq._undostack._undo)   # (cancel goes back to here, not into earlier gestures)
        ret = self._step(context, event)
        if ret is not None: return ret
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _tap(self, context, event):
        '''A key already pressed and released elsewhere (the ring's R tap): the tool sees its press and release.'''
        key = self.press_key
        ret = self._start(context, _KeyEvent(event, key, 'PRESS'))
        if ret != {'RUNNING_MODAL'}: return ret
        ret = self._step(context, _KeyEvent(event, key, 'RELEASE'))
        return ret if ret is not None else {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type in {'TIMER_REPORT', 'NONE'}: return {'RUNNING_MODAL'}
        if event.type == 'TIMER' and not self.rq.tool_timers():
            return {'RUNNING_MODAL'}            # (no tool timer runs: another timer's tick)
        ret = self._step(context, event)
        return ret if ret is not None else {'RUNNING_MODAL'}

    def _step(self, context, event):
        rq = self.rq
        try:
            rq.feed(context, event)
        except Exception as e:
            print(f'RetopoQuick native gesture: {type(e).__name__}: {e}')
            traceback.print_exc(limit=6)
            return self._end(cancel=True)
        released = event.type == self.key and event.value == 'RELEASE'
        held = any(v for k, v in rq.actions.now_pressed.items() if k in {'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE'})
        if rq.tool_idle() and (released or not held) and event.value != 'PRESS':
            return self._end()
        if rq.tool_idle() and event.type == self.key and event.value == 'PRESS' and self.key not in {'LEFTMOUSE', 'RIGHTMOUSE'}:
            if not rq.consumed_by_state and rq.content_sig() == self.content0:
                # a key the tool did nothing with here (X off a curve point, F without a brush, ...): Blender's
                self._end(cancel=True)
                return {'PASS_THROUGH'}
            return self._end()
        return None

    def _end(self, cancel=False):
        rq = self.rq
        trace('gesture end', cancel)
        rq._operating = False
        if cancel:
            try:
                while len(rq._undostack._undo) > self.depth0: rq.undo_cancel()   # back to the state before the gesture
            except Exception as e:
                print(f'RetopoQuick native gesture rollback: {e}')
        changed = rq.rftarget.get_version() != self.v0 or getattr(rq.rftool, 'guide_revision', 0) != self.g0
        # the tool's own snapshots stay for the next gestures (Trace's = / - re-make the strip just made from
        # the snapshot before it), a few only; Blender's undo is the undo history
        st = rq._undostack
        del st._undo[:-NATIVE_UNDO_KEEP]
        st._redo.clear()
        try: rq.write()
        except Exception: pass
        rq.remember_layout()
        rq.redraw_view()                            # (the preview of the state it ends in, e.g. back to hover)
        return {'FINISHED'} if (changed and not cancel) else {'CANCELLED'}


ACTIONS = [
    ('PIN',         'Pin',              'Pin the selected vertices: Sculpt, Relax and the other tools leave them where they are', 'PINNED'),
    ('UNPIN',       'Unpin',            'Unpin the selected vertices', 'UNPINNED'),
    ('UNPIN_ALL',   'Unpin All',        'Unpin every vertex', 'UNPINNED'),
    ('SMOOTH_FLOW', 'Smooth Edge Flow', 'Even out the selected edge loops / strips along the surface', 'MOD_SMOOTH'),
]


class RETOPOQUICK_OT_mesh_action(bpy.types.Operator):
    """A RetopoQuick mesh action on the selection (one undo step)"""
    bl_idname = 'retopoquick.mesh_action'
    bl_label = 'RetopoQuick Action'
    bl_options = {'REGISTER', 'UNDO'}
    action: bpy.props.EnumProperty(items=[(a, l, d) for a, l, d, _ in ACTIONS])

    @classmethod
    def description(cls, context, props):
        return next((d for a, l, d, _ in ACTIONS if a == props.action), cls.__doc__)

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and _native_tool_name(context) is not None

    def execute(self, context):
        rq = RQToolContext.get(context, _native_tool_name(context))
        if rq is None:
            self.report({'WARNING'}, 'RetopoQuick needs a visible mesh to snap to')
            return {'CANCELLED'}
        sig = rq.content_sig()
        pins = None
        layer = rq.rftarget.bme.verts.layers.int.get('pin')
        if layer is not None: pins = [v[layer] for v in rq.rftarget.bme.verts]
        if self.action == 'PIN': rq.pin_selected()
        elif self.action == 'UNPIN': rq.unpin_selected()
        elif self.action == 'UNPIN_ALL': rq.unpin_all()
        else: rq.smooth_edge_flow(iterations=options['smooth edge flow iterations'])
        rq.undo_clear()                       # (Blender's undo step is this operator)
        rq.write()
        layer = rq.rftarget.bme.verts.layers.int.get('pin')
        pins1 = [v[layer] for v in rq.rftarget.bme.verts] if layer is not None else None
        tag_redraw_all('RetopoQuick action')
        return {'FINISHED'} if (rq.content_sig() != sig or pins1 != pins) else {'CANCELLED'}


# ----------------------------------------------------------------------------- tool keymap, drawing, handlers

RING_KEY = 'R'   # held: the tool ring (ui/tool_pie); tapped: the tool's own R action, else Blender's Rotate

MODIFIER_KEYS = ('LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_ALT', 'RIGHT_ALT', 'OSKEY')


def tool_keymap(name):
    '''The WorkSpaceTool keymap of a native tool: its gestures and hover. Other keys (R S, X, Tab,
    Ctrl Z, menus, navigation, and G except in Draw) are Blender's own.'''
    hover = 'retopoquick.hover'
    gesture = 'retopoquick.gesture'
    # only the modifier combinations the tools use: Alt LMB (and Ctrl Alt, Shift Alt) stay Blender's
    # (edge loop / ring select)
    km = [(gesture, {'type': 'LEFTMOUSE', 'value': 'PRESS', **m}, None) for m in LMB_MODS]
    km.append((hover, {'type': 'MOUSEMOVE', 'value': 'ANY', 'any': True}, None))
    for k in MODIFIER_KEYS:
        km.append((hover, {'type': k, 'value': 'ANY', 'any': True}, None))
    seen = {(RING_KEY, ())}                   # (plain R belongs to the tool ring; its tap comes back here as press_key)
    for key, mods in tool_keys(name):
        k = (key, tuple(sorted(mods)))
        if k in seen: continue
        seen.add(k)
        km.append((gesture, {'type': key, 'value': 'PRESS', **mods}, None))
    for rq_action, action in ACTION_KEYS:
        for key, mods in keys_of(rq_action):
            km.append(('retopoquick.mesh_action', {'type': key, 'value': 'PRESS', **mods}, {'properties': [('action', action)]}))
    return tuple(km)


# the mesh actions of every tool: (RetopoQuick keymap action, native action)
ACTION_KEYS = [('pin', 'PIN'), ('unpin', 'UNPIN'), ('unpin all', 'UNPIN_ALL'), ('smooth edge flow', 'SMOOTH_FLOW')]
# LMB: every tool leaves Alt LMB to Blender (loop / ring select)
LMB_MODS = [{}, {'shift': True}, {'ctrl': True}, {'ctrl': True, 'shift': True}]
# the tools' own keys beside LMB, as RetopoQuick keymap actions (Properties > RetopoQuick > Keymap
# changes them; their keys come from the RetopoQuick keymap and the user's keymap file). A key the
# tool does not use at that moment (e.g. X off a curve point) is passed on to Blender.
COUNT = ['increase count', 'decrease count']
BRUSH = ['brush radius', 'brush radius increase', 'brush radius decrease']
CURVE = ['curve handles toggle', 'curve handle type', 'curve handle insert', 'curve handle remove']
TOOL_ACTIONS = {
    'PolyPen':    ['pie menu alt0', 'grab', 'draw loop cut', 'draw cut',
                   'cancel', 'confirm', 'confirm quick'],                                # G: Draw's own move; Ctrl R loop cut, K cut (Esc / Enter / Space end them)
    'PolyStrips': COUNT + BRUSH + ['increase width', 'decrease width',
                   'confirm', 'confirm quick', 'delete', 'cancel', 'draw loop cut'],                      # (the pen of Snapped: Enter / Space, Backspace, Esc)
    'Strokes':    COUNT + BRUSH + ['pie menu alt0', 'draw loop cut', 'cancel', 'confirm',
                                   'increase width', 'decrease width'],                         # span mode; Alt Scroll: shift a bridge
    'Contours':   COUNT + ['increase width', 'decrease width', 'rotate plane', 'rotate screen', 'fill', 'cancel', 'confirm'],   # Alt Scroll: rings of the guide curve
    'Patches':    COUNT + ['fill', 'strategy next', 'strategy prev', 'patch smooth more', 'patch smooth less',
                           'patch flow next', 'patch flow prev', 'increase width', 'decrease width', 'cancel',
                           'draw loop cut', 'confirm'],
    'Tweak':      BRUSH + ['brush falloff', 'brush strength', 'pie menu alt0', 'draw loop cut', 'cancel', 'confirm'],          # presets pie
    'Relax':      BRUSH + ['brush falloff', 'brush strength', 'pie menu alt0', 'draw loop cut', 'cancel', 'confirm'],
    'Anatomy':    COUNT + ['increase width', 'decrease width', 'cancel', 'confirm'],      # Alt Scroll: rings
}
MOUSE_BUTTONS = {'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE'}       # (LMB is the gesture key itself)


_EVENT_TYPES = None


def _event_types():
    global _EVENT_TYPES
    if _EVENT_TYPES is None: _EVENT_TYPES = {e.identifier for e in bpy.types.Event.bl_rna.properties['type'].enum_items}
    return _EVENT_TYPES


def keys_of(action):
    """[(event type, modifiers)] of a RetopoQuick keymap action ('CTRL+SHIFT+F' -> ('F', ctrl, shift))."""
    out = []
    for k in get_keymaps().get(action, []):
        parts = k.split('+')
        mods = {m.lower(): True for m in parts if m in {'CTRL', 'SHIFT', 'ALT', 'OSKEY'}}
        rest = [m for m in parts if m not in {'CTRL', 'SHIFT', 'ALT', 'OSKEY', 'CLICK', 'DRAG', 'DOUBLE'}]
        if len(rest) != 1 or rest[0] in MOUSE_BUTTONS: continue
        if rest[0] not in _event_types(): continue            # (a name Blender's keymaps do not know, e.g. PLUS)
        out.append((rest[0], mods))
    return out


def tool_keys(name):
    return [km for a in TOOL_ACTIONS.get(name, []) + CURVE for km in keys_of(a)]


def native_actions():
    """Every RetopoQuick keymap action a native tool uses (for the Keymap panel), in a stable order."""
    seen, out = set(), []
    for a in [a for n in NATIVE_TOOLS for a in TOOL_ACTIONS.get(n, [])] + CURVE + [a for a, _ in ACTION_KEYS]:
        if a not in seen: seen.add(a); out.append(a)
    return out

_draw_handles = []


_UNDO_REBUILD = [False]          # an undo / redo freed the context; it is built again on the next timer


def _draw(phase):
    rq = RQToolContext.instance
    ctx = bpy.context
    if rq is None:
        if _UNDO_REBUILD[0] and phase == 'post3d' and ctx.mode == 'EDIT_MESH' and _native_tool_name(ctx) is not None:
            if options['symmetry view'] in {'Edge', 'Face'}:
                from .parts.overlays import draw_kept_mirror_display
                draw_kept_mirror_display(ctx.edit_object, ctx.region)
        return
    if ctx.mode != 'EDIT_MESH' or _native_tool_name(ctx) is None: return
    rq.draw(phase)


@bpy.app.handlers.persistent
def _on_undo_redo(*args):
    # Blender's undo / redo replaced the edit BMesh: the context is built again, right away (not on
    # the next mouse move: the symmetry display would be gone until then)
    RQToolContext.free_instance()
    guide_store.on_undo()
    _UNDO_REBUILD[0] = True
    if not bpy.app.background and not bpy.app.timers.is_registered(_rebuild_after_undo):
        bpy.app.timers.register(_rebuild_after_undo, first_interval=0.0)


def _rebuild_after_undo():
    try:
        return _rebuild_context()
    finally:
        _UNDO_REBUILD[0] = False


def _rebuild_context():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type != 'VIEW_3D': continue
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                if region is None: continue
                with bpy.context.temp_override(window=win, area=area, region=region):
                    ctx = bpy.context
                    if RQToolContext.instance is not None or HELD or ctx.mode != 'EDIT_MESH': return None
                    name = _native_tool_name(ctx)
                    if name is None: return None
                    rq = RQToolContext.get(ctx, name)
                    if rq is not None:
                        rq.mirror_viz_update()
                        area.tag_redraw()
                    return None
    except Exception as e:
        print(f'RetopoQuick: rebuild after undo: {e}')
    return None


@bpy.app.handlers.persistent
def _on_load(*args):
    RQToolContext.free_instance()
    clear_source_arrays()
    from .parts.overlays import clear_mirror_display
    clear_mirror_display()


CLASSES = [RETOPOQUICK_MT_pie, RETOPOQUICK_OT_pie_choose, RETOPOQUICK_OT_hover, RETOPOQUICK_OT_gesture,
           RETOPOQUICK_OT_mesh_action]
HANDLERS = [(bpy.app.handlers.undo_post, _on_undo_redo), (bpy.app.handlers.redo_post, _on_undo_redo),
            (bpy.app.handlers.load_post, _on_load)]


def register():
    for cls in CLASSES: bpy.utils.register_class(cls)
    for lst, fn in HANDLERS:
        if fn not in lst: lst.append(fn)
    if not bpy.app.background:
        _draw_handles.append(bpy.types.SpaceView3D.draw_handler_add(_draw, ('post3d',), 'WINDOW', 'POST_VIEW'))
        _draw_handles.append(bpy.types.SpaceView3D.draw_handler_add(_draw, ('post2d',), 'WINDOW', 'POST_PIXEL'))


def unregister():
    RQToolContext.free_instance()
    clear_source_arrays()
    while _draw_handles:
        try: bpy.types.SpaceView3D.draw_handler_remove(_draw_handles.pop(), 'WINDOW')
        except Exception: pass
    for lst, fn in HANDLERS:
        if fn in lst: lst.remove(fn)
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
