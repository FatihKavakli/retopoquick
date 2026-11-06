# Milestone 10: Modal tool lifecycle modernization

**Branch:** `m10/tool-lifecycle`, based on `main` (`c204fa0`).
**Baseline:** `tests/baseline/m11_baseline.json` (M10 and M11 were recorded in one run).

## Inspection findings

- **Tools are state machines (`FSM`) with an idle state `main`** and operation states such as `move`, `grab`, `relax`, `slide` or `rotate plane`. Enter callbacks change session-wide state:
  - a 120 Hz window-manager timer (`actions.start_timer`)
  - `fast_update_timer`
  - deferred acceleration structures
  - split target visualization
  - a hidden cursor widget

  Only the state's exit callback undoes them.
- **No tool was ever deactivated.** Switching tools (and quick switch) reset only the *new* tool; the previous one kept its state. Session end did not touch tools either.
- **After an exception in a state callback, `FSM.on_state` calls `force_reset()` without the exit callback.** The timer kept running, acceleration structures stayed deferred, the visualization stayed split, and the partial geometry and its undo step remained.
- **RF's rollback of a failed action (M05) undid exactly one undo step.** Tools that push a step in their enter callback (Patches "move grabbed") left the operation's earlier step behind. RF's alert handler also reset the tool before the rollback ran.
- **The loading timer** (`setup_next_stage_enter`) was stopped only by the `loading` exit callback. A failed load left it running. Measured: one extra running timer in every later session.
- **`RFTool.rfcontext` (a class attribute)** kept the finished session, and everything it references, alive.
- **Disabling the add-on during a session:** Blender drops the modal handler without calling it again. RF's `end()` never ran:
  - object scales stayed normalized
  - Blender settings were not restored
  - timers and handlers were left behind
- **`FSM.update()` with a tuple return containing a state raised `TypeError`** (`next()` on a set, `tuple - set`).
- **Restores went to the wrong 3D View** when the context showed another one:
  - region (header/toolbar) visibility
  - view distance and location (normalization)
  - the session's area was looked up only in the current screen
- **Blender shortcut conflicts** were already analysed statically in M08 (none apart from the documented opt-in ESC).

## Implemented features

1. **Reusable lifecycle pattern: `retopoflow/tool_lifecycle.py`** (pure Python, imports nothing):
   - **Phases:** `inactive`, `idle`, `operating`. An *operation* is everything between leaving an idle state and returning to one. It records the undo depth at its start.
   - **Resources** are acquired with a release function into the scope `operation` or `activation`. They are released in reverse order, each release isolated, and idempotent, however the operation ends.
   - **`end_hooks`** run after every operation. **`log`** records what happened.
2. **FSM:** `add_transition_listener()` reports every state change, including forced ones (listener failures are isolated). The tuple-return bug is fixed.
3. **`TimerHandler`:** live timers are tracked (weakly), with `live_count()`, `stop_all()` and `running`.
4. **Migration: all 10 tools and their widgets.** Every `RFTool` has a `ToolLifecycle` fed by its FSM, plus:
   - `activate()` / `deactivate(commit=)`
   - `cancel_operation()`: undo back to the operation's start, then the exit callback
   - `confirm_operation()`
   - `start_timer(hz, scope=)`

   **All 12 tool and widget timers** now go through `start_timer`. A static test forbids `actions.start_timer` in tools and widgets.

   After every operation, the tool restores the session state:
   - acceleration structures are no longer deferred
   - the fast update timer is stopped
   - split visualization is cleared
5. **Exits:**

   | Event | Behavior |
   |---|---|
   | Confirm / Escape / right click | The tools' own paths, unchanged. Statically checked: every operation state handles `cancel`. Hover/preview modes held by a modifier key are documented exceptions. |
   | Tool switch, quick switch | The previous tool is deactivated: its operation is cancelled, its widgets go idle, its timers stop. |
   | Exception in a state | RF's rollback undoes the whole operation (all of its undo steps), runs before the tool reset, and shows the M09 viewport message. |
   | Reset (undo/redo, re-selecting the tool) | The operation is abandoned and its exit callback runs. |
   | Session end | First step of `end()`: RF's own transform operation is cancelled; every tool is deactivated (cancelled, or confirmed on commit); the fast update timer stops. The `RFTool` class references are dropped at the end. `RetopoFlow.last_end` keeps a summary. |
   | Selection change | No lifecycle effect (selection lives on the BMesh, M08). |
   | Active object changed | Harmless: RF edits its own copy and restores the active object on exit (tested since M04). |
   | Object mode changed (e.g. Edit Mode on a source) | **Session guard:** the session ends and is committed. |
   | Workspace switched | **Session guard:** RF switches back to its workspace for one event, ends the session there (3D View, regions, view and settings restored where they belong), then shows the workspace the user picked. |
   | 3D View closed | **Session guard:** the session ends and is committed. Object scales are restored; view and clip are not applied to another 3D View. |
   | Target removed | **Session guard:** the session ends and is cancelled. |
   | Add-on disabled | `unregister()` ends a running session synchronously (`cancel()`, the same teardown as a Blender cancel), stops all timers and removes all handlers. |
6. **Loading timer** belongs to the session lifecycle, so it is stopped even when loading fails.
7. **BlenderSettings:**
   - the session area is also found in the screens of other workspaces
   - `panels_set` toggles regions in the session's 3D View
   - `end_normalize` restores the view only in the session's 3D View

## Tests (actually executed)

- **U:**
  - `test_tool_lifecycle.py`: 12 tests. Phases, scopes, isolation and idempotency, plus static rules (no direct timers, every operation state handles cancel, enter/exit timer pairing, session-end order, tool switch deactivates, unregister ends the session).
  - 1 architecture rule.
- **B:** `test_lifecycle_core.py`, 5 tests:
  - FSM transition listener (forced changes, failing listener)
  - the tuple-return fix
  - `TimerHandler` live count and `stop_all`
  - session area found in another workspace
- **G:** new cycles `tool_lifecycle`, `guard_mode`, `guard_workspace`, `guard_viewport`, `addon_disable`. After **every** G cycle, 0 timers and an empty draw registry are checked, together with the existing state diff and handler balance.

| Scenario (G, live session) | Result |
|---|---|
| Each of the 10 tools: an operation started (undo step, mesh change, the real enter callback) and ended by cancel, confirm, tool switch, quick switch, exception in the state callback, or reset | Every route: the tool is idle, the mesh is restored or kept as the route promises, timers are back to the session's base count, acceleration structures are not deferred, no split visualization, the fast update timer is stopped |
| Operation left running at session end | Cancelled; no live resources |
| Source put into Edit Mode during the session | The guard ends the session; the user state equals the oracle |
| Workspace switched during the session | The guard ends the session in RF's workspace, then shows Modeling. On switching back, Blender applies the workspace's stored object mode (Blender behavior, recorded by the test). |
| RF's 3D View closed during the session | The guard ends the session; no view change in the remaining 3D View |
| Add-on unregistered during a running operation | The session ends inside `unregister()`; 0 timers; re-registered |
| Removed target | Detection tested (the guard returns `target removed`); not done for real, because it would change the scene for later cycles |

Final full run (M10 and M11 tree, baseline m11): U 74 pass / 6 xfail, B 159 pass / 1 xfail, G 17/17; no regressions against M09.

## Limitations

- Escape/right click are handled by each tool's own state code (statically verified). They are not centralized in the lifecycle, because their effect is tool-specific.
- **Hover/preview modes** (`insert`, `previs insert`) and one-frame decision states have no cancel. They end when the modifier key is released, and the lifecycle ends them on switch, end or error.
- **The session guard runs on modal events.** A change made while no event reaches RF is acted on at the next event.
- **Blender's workspace object-mode sync** can leave the user in Object Mode when they return to RF's workspace. This is Blender's behavior.

## Status: **COMPLETE**

There is a reusable lifecycle pattern, all tools are migrated, and the G tests show no active modal state, timer or draw handler after exit, for every exit route and external change listed above.
