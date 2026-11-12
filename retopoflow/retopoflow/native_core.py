# SPDX-License-Identifier: GPL-3.0-or-later
# RetopoQuick (based on RetopoFlow by CG Cookie / Orange Turbine)

'''
Native tools, phase 3b (see docs/milestones/NATIVE_UI_PHASE3B.md).

No modal session: a native tool is a Blender WorkSpaceTool whose keymap calls short operators.

- RQNative: the tool context, kept while a native tool is active in Edit Mode. It holds the
  source surfaces (BVH queries) and the target (Blender's own edit BMesh, wrapped). Nothing is
  scaled, hidden, marked or drawn in its place: Blender draws the edit mesh, the context only
  draws the tool's previews (a draw handler).
- retopoquick.native_hover (MOUSEMOVE, modifier keys; passes the event on): updates the tool's
  hover state (nearest geometry, previews).
- retopoquick.native_gesture (LMB, the tool's keys): one gesture, from the press until the tool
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
from ..addon_common.common.blender import tag_redraw_all
from ..addon_common.common.globals import Globals
from ..addon_common.common.useractions import ActionHandler
from ..addon_common.common.utils import Dict
from ..addon_common.cookiecutter.cookiecutter_blender import CookieCutter_Blender

from .rf.rf_blender_objects import RetopoFlow_Blender_Objects
from .rf.rf_sources import RetopoFlow_Sources
from .rf.rf_spaces import RetopoFlow_Spaces
from .rf.rf_target import RetopoFlow_Target
from .rf.rf_tools import RetopoFlow_Tools
from .rf.rf_undo import RetopoFlow_Undo
from .rf.rf_fsm import RetopoFlow_FSM
from .rf.rf_drawing import RetopoFlow_Drawing
from .rf.rf_regional import RetopoFlow_Regional
from .rf.rf_curvehandles import RetopoFlow_CurveHandles
from .rf.rf_statusbar import RetopoFlow_StatusBar
from .rf.rf_keymapsystem import RetopoFlow_KeymapSystem
from .rfmesh.rfmesh import RFSource, RFTarget
from ..addon_common.common.maths import BBox
from .rfmesh.source_query import SourceIndex
from .rfmesh.snapping import Snapper

# internal tool names that run natively (the rest still start the session)
NATIVE_TOOLS = ['PolyPen', 'PolyStrips', 'Strokes', 'Contours', 'Patches', 'Tweak', 'Relax']
# tools a native tool hands over to internally (Draw: hold Alt for Cut)
NATIVE_HELPERS = {'PolyPen': ('Knife',)}
# states in which a tool only shows what a click would do (hover / modifier previews): a gesture
# ends when its button is released and the tool is in one of them
HOVER_STATES = {
    'PolyPen': {'main', 'previs insert', 'loop cut'},
    'Knife':   {'main', 'insert'},
    'PolyStrips': {'main'},
    'Strokes':    {'main', 'previs insert'},
    'Contours':   {'main'},
    'Patches':    {'main'},
    'Tweak':      {'main'},
    'Relax':      {'main'},
}
# the tool's own snapshots kept between gestures (Trace's = / - re-make the strip just made from the one
# before it); Blender's undo is the undo history
NATIVE_UNDO_KEEP = 3
# recent native events (op, event, tool state), for tests and bug reports
TRACE = []


def trace(*a):
    TRACE.append(a)
    del TRACE[:-400]


class RQNative(
    RetopoFlow_CurveHandles,
    RetopoFlow_Regional,
    RetopoFlow_Undo,
    RetopoFlow_Tools,
    RetopoFlow_Target,
    RetopoFlow_Sources,
    RetopoFlow_Spaces,
    RetopoFlow_Blender_Objects,
    CookieCutter_Blender,
):
    instance = None

    # selection helpers the tools call (they live with the session's state machine; they only use
    # the target and the view, so they work here unchanged)
    select_path = RetopoFlow_FSM.select_path
    get_view_version = RetopoFlow_Drawing.get_view_version
    draw_patch_preview = RetopoFlow_Drawing.draw_patch_preview
    # the mirror display on the sources (Properties > Symmetry > Display), as in the session
    _mirror_viz_key = RetopoFlow_Drawing._mirror_viz_key
    mirror_viz_update = RetopoFlow_Drawing.mirror_viz_update
    _make_mirror_batches = RetopoFlow_Drawing._make_mirror_batches
    free_mirror_viz = RetopoFlow_Drawing.free_mirror_viz
    draw_mirror_viz = RetopoFlow_Drawing.draw_mirror_viz
    draw_symmetry = RetopoFlow_Drawing.draw_symmetry
    update_overlay_theme = RetopoFlow_Drawing.update_overlay_theme

    # the session's contextual status bar (tool / widget / curve / Smart Fill texts with the user's keys)
    statusbar_text = RetopoFlow_StatusBar.statusbar_text
    update_statusbar = RetopoFlow_StatusBar.update_statusbar
    substitute_keymaps = RetopoFlow_KeymapSystem.substitute_keymaps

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
        if _session_running():
            # a session runs (another tool, or the session operator): it owns the tools (their shared
            # class state) and the mesh; nothing native runs beside it
            cls.free_instance()
            return None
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
        if cls.instance is not None: cls.instance.free()
        cls.instance = None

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
        self.fsm = RQNative._State(self)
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
        from .rfmesh import mirror_viz
        from .overlay import DrawMemo
        self._mirror_viz = mirror_viz.MirrorVizCache()
        self._mirror_batches = None
        self._draw_memo = DrawMemo(max_entries=64)
        self.update_overlay_theme()
        self._known = self._mesh_sig()
        self.ok = True

    _warned_files = set()

    def _save_warning(self, context):
        """Once per file: Blender's Auto Save is off, or the file was never saved (the session's checks,
        same options). Natively Blender's own auto save runs as usual."""
        key = bpy.data.filepath or '<unsaved>'
        if key in RQNative._warned_files: return
        RQNative._warned_files.add(key)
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
        from .rftool import RFTool
        if RFTool.rfcontext is self:
            for attr in ('rfcontext', 'drawing', 'actions', 'document'): setattr(RFTool, attr, None)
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
        self.rftarget = RFTarget.new(self.obj, self.unit_scaling_factor, auto_pin_layer=False)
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
        self.rfsources = [RFSource.new(o) for o in sources]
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
        from .rftool import RFTool
        wanted = set(NATIVE_TOOLS) | {h for hs in NATIVE_HELPERS.values() for h in hs}
        RFTool.defer_recomputing = True
        self.rftools = [cls(self) for cls in RFTool.registry if cls.name in wanted]
        RFTool.defer_recomputing = False

    def _set_context(self, context):
        self.context = context
        if not hasattr(self, 'actions'):
            self.actions = ActionHandler(context, get_keymaps(force_reload=False))
        self.actions.update_context(context)
        self.drawing = Globals.drawing
        sp = context.space_data if context.space_data and context.space_data.type == 'VIEW_3D' else None
        if sp is not None and context.region is not None:
            self.drawing.set_region(context.area, sp, context.region, sp.region_3d, context.window)
        from .rftool import RFTool
        RFTool.rfcontext, RFTool.drawing, RFTool.actions, RFTool.document = self, self.drawing, self.actions, None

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
        bpy.ops.wm.call_menu_pie(name=RETOPOQUICK_MT_native_pie.bl_idname)

    def setup_smart_selection_painting(self, *args, **kwargs):
        # selection painting is the session's own state; natively a drag on empty space is
        # Blender's own box select (the tool keymap passes it on)
        return None

    # ------------------------------------------------------------------ events

    def feed(self, context, event):
        '''One event for the tool (Blender event -> the tool's actions -> its state machine).'''
        self._set_context(context)
        self.actions.update(context, event)
        self.actions.hit_pos, self.actions.hit_norm, _, _ = self.raycast_sources_mouse()
        tool = self.rftool
        if tool is None: return None
        # every event is a new frame for the tools' once-per-frame updates (the session counted redraws)
        from .rftool import RFTool
        self._draw_count += 1
        tool._new_frame()
        sig = self._mesh_sig()
        if sig != self._known:
            self._known = sig                       # Blender's own operators (or a script) changed the mesh
            self.undo_clear()                       # (the tool's snapshots are of the mesh before that change)
            self.dirty()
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
        if self._ch_state:
            if _state_fn(RetopoFlow_CurveHandles.ch_drag_main)(self) == 'main':
                _state_fn(RetopoFlow_CurveHandles.ch_drag_exit)(self)
                self._ch_state = False
            return self._handled()
        if self.tool_idle():
            ch = self.ch_handle_input()
            if ch == 'curve handle':
                _state_fn(RetopoFlow_CurveHandles.ch_drag_enter)(self)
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
        tag_redraw_all('RetopoQuick native')
        return ret

    def write(self):
        '''Writes the target to the edit mesh when it changed (and remembers it as known).'''
        self.rftarget.clean()
        self._known = self._mesh_sig()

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
        tag_redraw_all('RetopoQuick native')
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
        from ..addon_common.common.timerhandler import TimerHandler
        return TimerHandler.live_count() > 0

    def tool_idle(self):
        tool = self.rftool
        if tool is None: return True
        if self._ch_state: return False
        w = tool.rfwidget
        return tool._fsm.state in HOVER_STATES.get(tool.name, {'main'}) and (w is None or w._fsm.state == 'main')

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
    def replace_rfmesh(self, *a, **kw): pass
    def dirty(self, *a, **kw): pass
    def split_visualization(self, *a, **kw): pass
    def replace_opts(self, *a, **kw): pass


# ----------------------------------------------------------------------------- pie menu

class NativePie:
    entries, values, callback = [], [], None


class RETOPOQUICK_MT_native_pie(bpy.types.Menu):
    bl_idname = 'RETOPOQUICK_MT_native_pie'
    bl_label = 'RetopoQuick'

    def draw(self, context):
        pie = self.layout.menu_pie()
        for i, label in enumerate(NativePie.entries):
            pie.operator(RETOPOQUICK_OT_native_pie_choose.bl_idname, text=label).index = i


class RETOPOQUICK_OT_native_pie_choose(bpy.types.Operator):
    bl_idname = 'retopoquick.native_pie_choose'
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


def _session_running():
    from .retopoflow import RetopoFlow
    return RetopoFlow.instance is not None


def _native_tool_name(context):
    from .native_ui import active_tool_idname, IDNAME_TO_TOOL
    name = IDNAME_TO_TOOL.get(active_tool_idname(context))
    return name if name in NATIVE_TOOLS else None


class RETOPOQUICK_OT_native_hover(bpy.types.Operator):
    '''Updates the RetopoQuick tool under the mouse (nearest geometry, previews)'''
    bl_idname = 'retopoquick.native_hover'
    bl_label = 'RetopoQuick Hover'
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        name = _native_tool_name(context)
        if name is None: return {'PASS_THROUGH'}
        if RQNative.instance is not None and RQNative.instance._operating: return {'PASS_THROUGH'}
        rq = RQNative.get(context, name)
        if rq is None: return {'PASS_THROUGH'}
        try:
            if rq.tool_idle(): rq.feed(context, event)
        except Exception as e:
            print(f'RetopoQuick native hover: {type(e).__name__}: {e}')
            traceback.print_exc(limit=4)
        return {'PASS_THROUGH'}


class RETOPOQUICK_OT_native_gesture(bpy.types.Operator):
    '''Uses the RetopoQuick tool (one click / drag; one undo step)'''
    bl_idname = 'retopoquick.native_gesture'
    bl_label = 'RetopoQuick'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        name = _native_tool_name(context)
        trace('gesture invoke', event.type, event.value, name)
        if name is None or _session_running(): return {'PASS_THROUGH'}
        rq = RQNative.get(context, name)
        if rq is None:
            self.report({'WARNING'}, 'RetopoQuick needs a visible mesh to snap to')
            return {'CANCELLED'}
        self.rq = rq
        self.key = event.type
        self.v0 = rq.rftarget.get_version()
        self.content0 = rq.content_sig() if event.type not in {'LEFTMOUSE', 'RIGHTMOUSE'} else None
        rq._operating = True
        rq.consumed = rq.consumed_by_state = False
        self.depth0 = len(rq._undostack._undo)   # (cancel goes back to here, not into earlier gestures)
        ret = self._step(context, event)
        if ret is not None: return ret
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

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
        changed = rq.rftarget.get_version() != self.v0
        # the tool's own snapshots stay for the next gestures (Trace's = / - re-make the strip just made from
        # the snapshot before it), a few only; Blender's undo is the undo history
        st = rq._undostack
        del st._undo[:-NATIVE_UNDO_KEEP]
        st._redo.clear()
        try: rq.write()
        except Exception: pass
        tag_redraw_all('RetopoQuick gesture end')
        return {'FINISHED'} if (changed and not cancel) else {'CANCELLED'}


ACTIONS = [
    ('PIN',         'Pin',              'Pin the selected vertices: Sculpt, Relax and the other tools leave them where they are', 'PINNED'),
    ('UNPIN',       'Unpin',            'Unpin the selected vertices', 'UNPINNED'),
    ('UNPIN_ALL',   'Unpin All',        'Unpin every vertex', 'UNPINNED'),
    ('SMOOTH_FLOW', 'Smooth Edge Flow', 'Even out the selected edge loops / strips along the surface', 'MOD_SMOOTH'),
]


class RETOPOQUICK_OT_native_action(bpy.types.Operator):
    """A RetopoQuick mesh action on the selection (one undo step)"""
    bl_idname = 'retopoquick.native_action'
    bl_label = 'RetopoQuick Action'
    bl_options = {'REGISTER', 'UNDO'}
    action: bpy.props.EnumProperty(items=[(a, l, d) for a, l, d, _ in ACTIONS])

    @classmethod
    def description(cls, context, props):
        return next((d for a, l, d, _ in ACTIONS if a == props.action), cls.__doc__)

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and _native_tool_name(context) is not None and not _session_running()

    def execute(self, context):
        rq = RQNative.get(context, _native_tool_name(context))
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

MODIFIER_KEYS = ('LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_SHIFT', 'RIGHT_SHIFT', 'LEFT_ALT', 'RIGHT_ALT', 'OSKEY')


def tool_keymap(name):
    '''The WorkSpaceTool keymap of a native tool: its gestures and hover. Other keys (G R S, X,
    Tab, Ctrl Z, menus, navigation) are Blender's own.'''
    hover = 'retopoquick.native_hover'
    gesture = 'retopoquick.native_gesture'
    if name in LMB_ANY:
        km = [(gesture, {'type': 'LEFTMOUSE', 'value': 'PRESS', 'any': True}, None)]
    else:
        # only the modifier combinations the tool uses: Alt LMB (and Ctrl Alt, Shift Alt) stay Blender's
        # (edge loop / ring select)
        km = [(gesture, {'type': 'LEFTMOUSE', 'value': 'PRESS', **m}, None) for m in LMB_MODS]
    km.append((hover, {'type': 'MOUSEMOVE', 'value': 'ANY', 'any': True}, None))
    for k in MODIFIER_KEYS:
        km.append((hover, {'type': k, 'value': 'ANY', 'any': True}, None))
    seen = set()
    for key, mods in tool_keys(name):
        k = (key, tuple(sorted(mods)))
        if k in seen: continue
        seen.add(k)
        km.append((gesture, {'type': key, 'value': 'PRESS', **mods}, None))
    for rq_action, action in ACTION_KEYS:
        for key, mods in keys_of(rq_action):
            km.append(('retopoquick.native_action', {'type': key, 'value': 'PRESS', **mods}, {'properties': [('action', action)]}))
    return tuple(km)


# the mesh actions of every tool: (RetopoQuick keymap action, native action)
ACTION_KEYS = [('pin', 'PIN'), ('unpin', 'UNPIN'), ('unpin all', 'UNPIN_ALL'), ('smooth edge flow', 'SMOOTH_FLOW')]
# LMB: Draw uses every modifier (Alt: Cut); the others leave Alt LMB to Blender
LMB_ANY = {'PolyPen'}
LMB_MODS = [{}, {'shift': True}, {'ctrl': True}, {'ctrl': True, 'shift': True}]
# the tools' own keys beside LMB, as RetopoQuick keymap actions (Properties > RetopoQuick > Keymap
# changes them; their keys come from the RetopoQuick keymap and the user's keymap file). A key the
# tool does not use at that moment (e.g. X off a curve point) is passed on to Blender.
COUNT = ['increase count', 'decrease count']
BRUSH = ['brush radius', 'brush radius increase', 'brush radius decrease']
CURVE = ['curve handles toggle', 'curve handle type', 'curve handle insert', 'curve handle remove']
TOOL_ACTIONS = {
    'PolyPen':    ['pie menu alt0'],                                                     # insert mode
    'PolyStrips': COUNT + BRUSH + ['increase width', 'decrease width'],
    'Strokes':    COUNT + BRUSH + ['pie menu alt0'],                                     # span mode
    'Contours':   COUNT + ['rotate plane', 'rotate screen', 'fill'],
    'Patches':    COUNT + ['fill', 'strategy next', 'strategy prev', 'patch smooth more', 'patch smooth less',
                           'patch flow next', 'patch flow prev', 'increase width', 'decrease width', 'cancel'],
    'Tweak':      BRUSH + ['brush falloff', 'brush strength', 'pie menu alt0'],          # presets pie
    'Relax':      BRUSH + ['brush falloff', 'brush strength', 'pie menu alt0'],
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


def _draw(phase):
    rq = RQNative.instance
    if rq is None or _session_running(): return
    ctx = bpy.context
    if ctx.mode != 'EDIT_MESH' or _native_tool_name(ctx) is None: return
    rq.draw(phase)


@bpy.app.handlers.persistent
def _on_undo_redo(*args):
    # Blender's undo / redo replaced the edit BMesh: the context is rebuilt on the next event
    RQNative.free_instance()


@bpy.app.handlers.persistent
def _on_load(*args):
    RQNative.free_instance()


CLASSES = [RETOPOQUICK_MT_native_pie, RETOPOQUICK_OT_native_pie_choose, RETOPOQUICK_OT_native_hover, RETOPOQUICK_OT_native_gesture,
           RETOPOQUICK_OT_native_action]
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
    RQNative.free_instance()
    while _draw_handles:
        try: bpy.types.SpaceView3D.draw_handler_remove(_draw_handles.pop(), 'WINDOW')
        except Exception: pass
    for lst, fn in HANDLERS:
        if fn in lst: lst.remove(fn)
    for cls in reversed(CLASSES):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
