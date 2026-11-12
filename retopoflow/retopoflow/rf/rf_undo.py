'''
Copyright (C) 2023 CG Cookie
http://cgcookie.com
hello@cgcookie.com

Created by Jonathan Denning, Jonathan Williamson, and Patrick Moore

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

import copy
import bmesh
from collections import namedtuple

from ...config.options import options
from ...addon_common.common.blender import tag_redraw_all
from ...addon_common.common.undostack import UndoStack
from ...addon_common.cookiecutter.cookiecutter_exceptions import CookieCutter_Exceptions


class RetopoFlow_Undo:
    def init_undo(self):
        def create_state(action):
            nonlocal self
            self.instrument_write(action)
            return {
                'action':       action,
                'tool':         self.rftool,
                'rftarget':     copy.deepcopy(self.rftarget),
                'grease_marks': copy.deepcopy(self.grease_marks),
                # edited curve handle sets (inserted points, handle types), by vertex index
                'curve_handles': self.ch_layout_state() if hasattr(self, 'ch_layout_state') else None,
            }

        def restore_state(state, *, set_tool=True, reset_tool=True, instrument_action=None):
            nonlocal self

            snap, live = state['rftarget'], getattr(self, 'rftarget', None)
            if live is not None and getattr(live, 'edit_backed', False) and snap is not live:
                live.load_snapshot(snap)                     # (phase 3a: Blender's edit mesh stays the mesh)
                old, snap.bme = snap.bme, live.bme
                snap.edit_backed = True
                snap._edit_select_mode = getattr(live, '_edit_select_mode', None)
                try: old.free()
                except Exception: pass
                # the replaced target must not free Blender's edit BMesh when it is collected
                live.bme, live.edit_backed = bmesh.new(), False
            self.rftarget = snap
            # the stored copy may carry the write deferral of the drag it was taken in
            self.rftarget.write_deferred = bool(getattr(self, 'accel_defer_recomputing', False))
            self.rftarget.rewrap()
            self.rftarget.dirty()
            self.rftarget_draw.replace_rfmesh(self.rftarget)
            self.grease_marks = state['grease_marks']
            if hasattr(self, 'ch_restore_layout'): self.ch_restore_layout(state.get('curve_handles'))

            tool = state['tool']
            if tool is not None and getattr(tool, 'embedded', False):     # (Cut is part of Draw: undo goes back to Draw)
                tool = next((t for t in self.rftools if t.name == tool.host), tool)
                if getattr(state['tool'], 'from_draw', False): state['tool'].from_draw = False
            if   set_tool:   self.select_rftool(tool, reset=reset_tool)
            elif reset_tool: self.reset_rftool()

            if instrument_action: self.instrument_write(instrument_action)

            tag_redraw_all('restoring state')

        self._undostack = UndoStack(
            create_state,
            restore_state,
            max_size=options['undo depth'],
        )

    @property
    def change_count(self):
        return self._undostack.changes

    def undo_clear(self):
        self._undostack.clear()

    def get_last_action(self):
        return self._undostack.top_key()

    def undo_push(self, action, repeatable=False):
        self._undostack.push(action, repeatable=repeatable)

    def undo_repush(self, action):
        ### the restore method does not work?
        # self._undostack.restore(reset_tool=False)
        self._undostack.pop(reset_tool=False)
        self._undostack.push(action)

    def undo_pop(self):
        self._undostack.pop(reset_tool=True, instrument_action='undo')

    ##########################################################
    # rollback of a failed action
    #
    # Tools change the target in many small steps after an undo_push(). If one of those
    # steps raises, the target used to keep whatever had been done so far (partial geometry).
    # undo_mark_event() is called at the start of every modal event; if an exception is
    # reported and an undo step was pushed during this same event, that step is cancelled,
    # which restores the target exactly as it was before the action (RetopoFlow's own undo
    # stack; nothing new is stored).

    def undo_mark_event(self):
        if not hasattr(self, '_undostack'): return
        self._undo_event_depth = len(self._undostack._undo)

    @CookieCutter_Exceptions.Exception_Callback
    def undo_rollback_failed_action(self, e):
        tool = getattr(self, 'rftool', None)
        if tool is not None and getattr(tool, 'is_operating', False):
            # the failed action is the tool's operation (it may have pushed several undo steps
            # since it started): undo all of it, like a cancel
            op = tool.lifecycle.operation
            key = self._undostack.top_key() if hasattr(self, '_undostack') else op['state']
            print(f'RetopoQuick: {tool.name} {op["state"]} failed ({type(e).__name__}: {e}); undoing the operation')
            try:
                tool._undo_back_to(op['undo_depth'])
            finally:
                tool.lifecycle.end_operation(f'exception: {type(e).__name__}', outcome='failed')
            self._undo_event_depth = len(self._undostack._undo) if hasattr(self, '_undostack') else None
            self.last_rolled_back_action = key
            if hasattr(self, 'show_overlay'):
                self.show_overlay('error', f'{tool.label} {op["state"]} failed and was undone', self.ERROR_MESSAGE_DURATION)
            return
        depth = getattr(self, '_undo_event_depth', None)
        if depth is None or not hasattr(self, '_undostack'): return
        if len(self._undostack._undo) <= depth: return       # nothing pushed in this event
        key = self._undostack.top_key()
        print(f'RetopoQuick: action "{key}" failed ({type(e).__name__}: {e}); restoring the mesh as it was before it')
        self.undo_cancel()
        self._undo_event_depth = len(self._undostack._undo)
        self.last_rolled_back_action = key
        if hasattr(self, 'show_overlay'):
            self.show_overlay('error', f'"{key}" failed and was undone', self.ERROR_MESSAGE_DURATION)

    def undo_cancel(self):
        self._undostack.cancel(reset_tool=False, instrument_action='cancel (undo)')

    def redo_pop(self):
        self._undostack.pop(undo=False, reset_tool=True, instrument_action='redo')

    def undo_stack_actions(self):
        return self._undostack.keys() if hasattr(self, '_undostack') else []
