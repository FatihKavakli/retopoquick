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
Lifecycle of an interactive tool (pure Python, no bpy; headless-testable).

    inactive --activate--> idle --(state machine leaves an idle state)--> operating
        ^                   ^                                                 |
        |                   +------ confirm / cancel / error / switch --------+
        +--- deactivate (tool switch, quick switch, session end, add-on disabled) ---+

- An *operation* is everything between leaving an idle state (e.g. 'main') and returning to
  one: a move, a stroke, a brush drag. It starts with the undo depth at that moment, so a
  cancel (Escape, right click, tool switch, session end, error) can restore the mesh exactly.
- Resources are acquired with a release function into a *scope*: 'operation' resources are
  released when the operation ends however it ends; 'activation' resources when the tool is
  deactivated. Release runs in reverse order, every release isolated (one failure does not
  keep the rest alive), and is idempotent.
- `end_hooks` run after every operation (e.g. restoring session-wide state an operation may
  have changed: deferred acceleration structures, fast update timer, split visualization).
- `log` records what happened, for diagnostics and tests.
'''

PHASES = ('inactive', 'idle', 'operating')
SCOPES = ('operation', 'activation')


class LifecycleError(RuntimeError):
    pass


class ToolLifecycle:
    def __init__(self, name, *, idle_states=('main',), log_size=200):
        self.name = name
        self.idle_states = set(idle_states)
        self.phase = 'inactive'
        self.operation = None               # dict(state=..., undo_depth=...)
        self.end_hooks = []                 # fn(reason) run after every operation
        self._resources = {scope: [] for scope in SCOPES}
        self._log = []
        self._log_size = log_size
        self.failures = []                  # (scope, name, message) of releases that raised

    # ------------------------------------------------------------------ log

    def _record(self, event, detail=''):
        self._log.append((event, detail))
        if len(self._log) > self._log_size:
            del self._log[:len(self._log) - self._log_size]

    @property
    def log(self):
        return list(self._log)

    # ------------------------------------------------------------------ phases

    @property
    def is_active(self):
        return self.phase != 'inactive'

    @property
    def is_operating(self):
        return self.phase == 'operating'

    def activate(self, reason=''):
        if self.phase == 'inactive':
            self.phase = 'idle'
        self._record('activate', reason)

    def deactivate(self, reason=''):
        '''End any operation (the caller cancels/confirms it first) and release everything.'''
        if self.is_operating:
            self.end_operation(f'deactivate: {reason}', outcome='abandoned')
        self.release('activation')
        self.phase = 'inactive'
        self._record('deactivate', reason)

    # ------------------------------------------------------------------ operations

    def on_transition(self, old_state, new_state, *, undo_depth=None):
        '''Feed every state change of the tool's state machine.'''
        if old_state == new_state:
            return
        old_idle, new_idle = old_state in self.idle_states, new_state in self.idle_states
        if old_idle and not new_idle and not self.is_operating:
            self.begin_operation(new_state, undo_depth=undo_depth)
        elif not new_idle and self.is_operating:
            self.operation['states'].append(new_state)
        elif new_idle and self.is_operating:
            self.end_operation(f'{old_state} -> {new_state}', outcome='finished')

    def begin_operation(self, state, *, undo_depth=None):
        if self.is_operating:
            raise LifecycleError(f'{self.name}: operation already running ({self.operation["state"]})')
        self.phase = 'operating'
        self.operation = {'state': state, 'states': [state], 'undo_depth': undo_depth}
        self._record('begin', state)

    def end_operation(self, reason='', *, outcome='finished'):
        if not self.is_operating:
            return None
        op = self.operation
        self.release('operation')
        for hook in list(self.end_hooks):
            try:
                hook(reason)
            except Exception as e:
                self.failures.append(('end hook', getattr(hook, '__name__', '?'), f'{type(e).__name__}: {e}'))
        self.operation = None
        self.phase = 'idle'
        self._record('end', f'{outcome}: {reason}')
        return op

    # ------------------------------------------------------------------ resources

    def acquire(self, name, release, *, scope='operation'):
        '''Register `release()` to run when `scope` ends. Returns a handle with .release().'''
        if scope not in SCOPES:
            raise ValueError(f'unknown scope {scope!r}')
        if scope == 'operation' and not self.is_operating:
            scope = 'activation'                # nothing to tie it to: keep it until deactivate
        res = _Resource(self, scope, name, release)
        self._resources[scope].append(res)
        return res

    def release(self, scope):
        failures = []
        items = self._resources[scope]
        while items:
            res = items.pop()                   # reverse order of acquisition
            err = res._run()
            if err:
                failures.append((scope, res.name, err))
        self.failures += failures
        return failures

    def live(self, scope=None):
        scopes = SCOPES if scope is None else (scope,)
        return sum(len(self._resources[s]) for s in scopes)

    def live_names(self, scope=None):
        scopes = SCOPES if scope is None else (scope,)
        return [r.name for s in scopes for r in self._resources[s]]


class _Resource:
    __slots__ = ('lifecycle', 'scope', 'name', '_release', 'released')

    def __init__(self, lifecycle, scope, name, release):
        self.lifecycle, self.scope, self.name = lifecycle, scope, name
        self._release = release
        self.released = False

    def _run(self):
        if self.released:
            return None
        self.released = True
        try:
            self._release()
        except Exception as e:
            return f'{type(e).__name__}: {e}'
        return None

    def release(self):
        '''Release early (e.g. the state's own exit callback); later releases do nothing.'''
        items = self.lifecycle._resources[self.scope]
        if self in items:
            items.remove(self)
        err = self._run()
        if err:
            self.lifecycle.failures.append((self.scope, self.name, err))
        return err
