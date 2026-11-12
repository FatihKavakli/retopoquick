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
Session side of the tool lifecycle (see retopoflow/tool_lifecycle.py and RFTool):

- RetopoQuick's own transform operations (G/R/S, smart selection painting) are tracked with the
  same ToolLifecycle, so an unfinished one is cancelled when the session ends.
- shutdown_tools(): every tool and widget leaves its operation (cancelled, or confirmed on a
  commit) and releases its timers before the target is committed and the session torn down.
- Session guard: things RetopoQuick cannot keep working through when they change under it
  (target object deleted or replaced, another object mode entered, workspace switched,
  the 3D View closed). Checked on every modal event; the session then ends predictably
  instead of operating on stale data. A different active object or selection is harmless
  (RetopoQuick edits its own copy of the target) and is restored when the session ends.
'''

import bpy

from ..tool_lifecycle import ToolLifecycle
from ...addon_common.common.timerhandler import TimerHandler

# RetopoFlow FSM states that are operations (everything else is idle/navigation/UI)
RF_OPERATION_STATES = {'move', 'rotate selected', 'scale selected', 'smart selection painting', 'action handler'}

# what the session does when the guard trips: 'commit' keeps the work (like Tab), 'cancel'
# when there is nothing valid to write to
GUARD_OUTCOMES = {
    'target removed':        'cancel',
    'mode changed':          'commit',
    'workspace changed':     'commit',
    'viewport closed':       'commit',
}


class RetopoFlow_Lifecycle:

    def setup_lifecycle(self):
        '''Called at the end of start(): remember what the session is bound to.'''
        states = set(self.fsm._fsm_states_handled) if hasattr(self.fsm, '_fsm_states_handled') else set()
        self.lifecycle = ToolLifecycle('RetopoQuick', idle_states=(states - RF_OPERATION_STATES) | {'main', 'loading', None})
        self._rf_idle_undo_depth = None
        self.fsm.add_transition_listener(self._rf_on_transition)
        self.lifecycle.end_hooks.append(lambda reason: self._rf_restore_after_operation())
        self.lifecycle.activate('session start')
        ctx = self.context
        target = ctx.active_object
        self._guard = {
            'target':      target,
            'target name': target.name if target else None,
            'mode':        ctx.mode,
            'window':      ctx.window,
            'workspace':   ctx.window.workspace.name if ctx.window else None,
            'area ptr':    self.actions.area.as_pointer() if getattr(self.actions, 'area', None) else None,
        }
        self.guard_tripped = None

    # ------------------------------------------------------------------ RF's own operations

    def _undo_depth(self):
        st = getattr(self, '_undostack', None)
        return len(st._undo) if st is not None else None

    def lifecycle_mark_event(self):
        '''Start of a modal event: the undo depth an operation starting now would go back to.'''
        if hasattr(self, 'lifecycle') and not self.lifecycle.is_operating:
            self._rf_idle_undo_depth = self._undo_depth()

    def _rf_on_transition(self, old, new):
        if not hasattr(self, 'lifecycle'): return
        self.lifecycle.on_transition(old, new, undo_depth=self._rf_idle_undo_depth)

    def _rf_restore_after_operation(self):
        if hasattr(self, 'fast_update_timer'): self.fast_update_timer.stop()
        if hasattr(self, 'set_accel_defer'): self.set_accel_defer(False)

    def _cancel_rf_operation(self, reason):
        if not getattr(self, 'lifecycle', None) or not self.lifecycle.is_operating: return False
        depth = self.lifecycle.operation['undo_depth']
        self._undo_back_to(depth)
        self.lifecycle.end_operation(reason, outcome='cancelled')
        self.fsm.force_set_state('main', call_exit=True)
        return True

    def _undo_back_to(self, depth):
        st = getattr(self, '_undostack', None)
        if st is None or depth is None: return
        while len(st._undo) > depth:
            self.undo_cancel()

    # ------------------------------------------------------------------ tools

    def shutdown_tools(self, *, commit=False):
        '''Every tool and widget leaves its operation and releases its resources (isolated).'''
        reason = 'session end'
        failures = {}
        try:
            self._cancel_rf_operation(reason)
        except Exception as e:
            failures['RetopoQuick operation'] = f'{type(e).__name__}: {e}'
        for tool in getattr(self, 'rftools', []):
            try:
                tool.deactivate(reason, commit=commit)
            except Exception as e:
                failures[tool.name] = f'{type(e).__name__}: {e}'
        try:
            if hasattr(self, 'fast_update_timer'): self.fast_update_timer.done()
        except Exception as e:
            failures['fast update timer'] = f'{type(e).__name__}: {e}'
        if hasattr(self, 'lifecycle'): self.lifecycle.deactivate(reason)
        for k, v in failures.items():
            print(f'RetopoQuick: shutting down {k} failed: {v}')
        return failures

    def lifecycle_report(self):
        '''Live resources after shutdown (empty when everything was released).'''
        live = {t.name: t.lifecycle.live_names() for t in getattr(self, 'rftools', []) if t.lifecycle.live()}
        if hasattr(self, 'lifecycle') and self.lifecycle.live():
            live['RetopoQuick'] = self.lifecycle.live_names()
        return {'live resources': live, 'timers running': TimerHandler.live_count()}

    # ------------------------------------------------------------------ session guard

    def check_session_context(self):
        '''Reason the session cannot continue, or None. Cheap: runs on every modal event.'''
        g = getattr(self, '_guard', None)
        if not g or not getattr(self, 'loading_done', False): return None
        try:
            target = g['target']
            if target is None or bpy.data.objects.get(g['target name']) is not target:
                return 'target removed'
            _ = target.name
        except ReferenceError:
            return 'target removed'
        ctx = bpy.context
        win = g['window']
        try:
            if win is not None and g['workspace'] and win.workspace.name != g['workspace']:
                return 'workspace changed'
            if g['area ptr'] and win is not None and not any(a.as_pointer() == g['area ptr'] for a in win.screen.areas):
                return 'viewport closed'
        except ReferenceError:
            return 'viewport closed'
        if g['mode'] == 'EDIT_MESH':
            # phase 3a: the target stays in Edit Mode and the session edits its edit mesh; leaving
            # Edit Mode, or another object joining Edit Mode, ends it
            try:
                if target.mode != 'EDIT' or any(o is not target for o in ctx.objects_in_mode):
                    return 'mode changed'
                bme = getattr(getattr(self, 'rftarget', None), 'bme', None)
                if bme is not None and not bme.is_valid: return 'mode changed'
            except (ReferenceError, AttributeError):
                return 'mode changed'
        if ctx.mode != g['mode']:
            # RetopoFlow works in Object Mode on its own copy of the target; another mode
            # (e.g. Edit Mode on a source from a second window) would edit data under it
            return 'mode changed'
        return None

    def apply_session_guard(self):
        pending = getattr(self, '_guard_workspace_return', None)
        if pending is not None:
            # back in the session's workspace (one event later): end the session here, where
            # its 3D View, regions and view settings are, then go to the user's workspace
            win = self._guard['window']
            if win is None or win.workspace.name == self._guard['workspace']:
                self.done()
            return True
        if getattr(self, 'guard_tripped', None): return True
        reason = self.check_session_context()
        if not reason: return False
        self.guard_tripped = reason
        outcome = GUARD_OUTCOMES.get(reason, 'commit')
        print(f'RetopoQuick: {reason}; ending the session ({outcome})')
        if reason == 'workspace changed':
            win = self._guard['window']
            ws = bpy.data.workspaces.get(self._guard['workspace'])
            if win is not None and ws is not None:
                self._guard_workspace_return = win.workspace.name
                win.workspace = ws                  # applied by Blender before the next event
                return True
        self.done(cancel=(outcome == 'cancel'))
        return True

    def return_to_user_workspace(self):
        '''After the session ended: show the workspace the user switched to during it.'''
        name = getattr(self, '_guard_workspace_return', None)
        win = (getattr(self, '_guard', None) or {}).get('window')
        if not name or win is None: return
        from ...addon_common.common import draw_registry
        token = None
        def switch():
            draw_registry.forget_timer(token)
            ws = bpy.data.workspaces.get(name)
            try:
                if ws is not None: win.workspace = ws
            except ReferenceError:
                pass
            return None
        token = draw_registry.add_timer(None, switch, 0.0)
