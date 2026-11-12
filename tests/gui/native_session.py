"""The native tool context for GUI tests that drive the tools directly (phase 3c: no session).

The tool suites used to start the modal session and call its API (rf.rftarget, rf.select_rftool,
rf.undo_pop, tool methods). The native tool context (RQToolContext) is the same API without the
session. `start()` gives the context for the edit object; `end()` frees it.

While a test drives the context (native_core.HELD), the native tools' own operators (hover /
gesture) leave events alone and the tool watcher does not free the context.
"""

import sys

import bpy


def _view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    return win, area, next(r for r in area.regions if r.type == 'WINDOW')


def _nc():
    return sys.modules['retopoquick.core.context']


def start(tool='PolyPen'):
    """The native tool context for the edit object, with `tool` selected (None when it cannot run)."""
    nu = sys.modules['retopoquick.ui.interface']
    nu.set_active_tool('builtin.select_box')
    _nc().HELD = True
    win, area, region = _view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        _nc().RQToolContext.free_instance()
        rq = _nc().RQToolContext.get(bpy.context, tool)
    if rq is not None:
        t = next((t for t in rq.rftools if t.name == tool), None)
        if t is not None and rq.rftool is not t: rq.select_rftool(t)
        rq.dirty()
    return rq


def refresh(rq):
    """After the test changed the edit mesh itself: the context sees the change (as an outside change)."""
    win, area, region = _view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        rq._set_context(bpy.context)
    rq.dirty()
    rq.write()


def end(rq=None):
    rq = _nc().RQToolContext.instance if (rq is None or isinstance(rq, Live)) else rq
    if rq is not None:
        try: rq.write()
        except Exception: pass
    _nc().RQToolContext.free_instance()
    _nc().HELD = False


def start_live(tool='PolyPen'):
    """The native tool as a user has it: its toolbar button active, events going through Blender's
    keymaps to the tool's own operators (for tests with simulated events). The context is built
    at once (the first simulated events would otherwise build it)."""
    nu = sys.modules['retopoquick.ui.interface']
    _nc().HELD = False
    nu.set_active_tool(nu.TOOL_TO_IDNAME.get(tool, 'retopoquick.draw'))
    win, area, region = _view3d()
    with bpy.context.temp_override(window=win, area=area, region=region):
        _nc().RQToolContext.free_instance()
        rq = _nc().RQToolContext.get(bpy.context, tool)
    return Live(tool) if rq is not None else None


class Live:
    """The live native tool context, whatever its current object is: Blender's undo / redo (and an
    outside change of the target) rebuild it, so a test holding one would keep a freed one."""
    def __init__(self, tool): self.__dict__['_tool'] = tool

    def _rq(self):
        rq = _nc().RQToolContext.instance
        if rq is None:
            win, area, region = _view3d()
            with bpy.context.temp_override(window=win, area=area, region=region):
                rq = _nc().RQToolContext.get(bpy.context, self._tool)
        return rq

    def __getattr__(self, name): return getattr(self._rq(), name)
    def __setattr__(self, name, value): setattr(self._rq(), name, value)


def use_tool(rq, tool):
    """Switch the live native tool (the toolbar button, like a user; the context follows it)."""
    if isinstance(rq, Live): rq.__dict__['_tool'] = tool
    nu = sys.modules['retopoquick.ui.interface']
    idname = nu.TOOL_TO_IDNAME.get(tool)
    if idname: nu.set_active_tool(idname)
    t = next((t for t in rq.rftools if t.name == tool), None)
    if t is not None and rq.rftool is not t: rq.select_rftool(t)
