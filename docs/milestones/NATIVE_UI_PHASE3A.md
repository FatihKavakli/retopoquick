# Native UI, Phase 3a: The Session Runs on the Edit Mode Mesh

Branch `native-ui-phase3a` (from `main` after phase 2).

## What changed

- **The target stays in Edit Mode during the session.** The session edits Blender's own edit mesh (`bmesh.from_edit_mesh`) and writes with `bmesh.update_edit_mesh`. It no longer copies the mesh in Object Mode and writes it back with `to_mesh`.
  - Option: `edit mesh session` (default on). Turned off, the old Object Mode path is used.
  - Undo snapshots are still standalone copies.
  - Undo / redo load the snapshot into the live edit mesh (`RFTarget.load_snapshot`). The replaced target no longer frees Blender's edit BMesh when Python collects it; before this fix, the next event raised "BMesh data has been removed" forever and Blender hung.
  - At the end: the user's select mode comes back, the `pin` layer is dropped if the session added it and nothing is pinned, and the mesh is written one last time (`finish_edit_session`).
- **Edit Mode toolbar during the session.**
  - Choosing a RetopoQuick tool in the toolbar switches the session tool.
  - Switching the tool in the session moves the toolbar with it. Cut (embedded in Draw) keeps Draw shown.
  - A session started from the menu or a shortcut gives back the tool the user had before it. A session started from the toolbar ends on Select Box, as before.
- **Rotate helper:** the "RetopoFlow_Rotate" helper object is not created any more, because it became the active object and switched the context to Object Mode. With the selection in Blender's edit mesh, Blender's own Orbit Around Selection does the job.
- **Session guard in Edit Mode:** the session ends (commit) when the target leaves Edit Mode, when another object joins Edit Mode, or when the edit BMesh is no longer valid.
- **Fix found by the tests:** `rf_session_running()` looked for a class named `RetopoQuick`, which was never renamed (the class is still `RetopoFlow`), so it always said "no session". The Object Mode session used to hide this. Now the standalone Repair / Topology Health operators are correctly not offered during a session.

## Tests (Blender 5.3.0)

| Suite | Result |
|---|---|
| G `gui_native_ui.py` | 27 / 27 (20 earlier + 7 phase 3a) |
| G `gui_session_cycles` | 19 / 19 cycles (rerun after the fixes) |
| U | 116 pass, 3 xfail |
| B | 412 pass, 1 xfail |
| G other suites in the full run | all pass except the known budgets below |
| Known budgets (machine-dependent, same values as the phase 2 / patch revision / regional baselines) | `gui_ui_ux` status bar µs (55 µs vs < 50), `gui_profile_ui` 3 visibility accel rebuilds (1.0–2.0 s vs 400 ms) |

What the 7 phase 3a scenarios check:
- The target stays in Edit Mode and the session edits its edit mesh (no copy, no rotate helper).
- Toolbar → session: choosing Patch switches the tool.
- Session → toolbar: Contour moves the toolbar.
- Create Patch puts the faces into the edit mesh itself.
- Undo takes them out, and redo puts them back.
- After the session: still in Edit Mode, with the result, the user's select mode, and no `pin` layer added.

**Full run:** 493 pass, 9 fail, 1 error.
- The causes were the session guard in Edit Mode (cycles 15, 16 and the follow-up script error), the user's tool not being given back (cycles 17, 18), `rf_session_running` (2) and the known budgets (4).
- After the fixes, the affected suites (`gui_session_cycles`, `gui_helper_operators`, `gui_ui_ux`, `gui_native_ui`) were rerun and pass, except the known budget.
- A second full run was not made.
- A first full run hung in `gui_regional` and `gui_tool_fixes` because of the edit BMesh free described above. After the fix, `gui_regional` passes 14 / 14.

## Not in 3a

- 3b: per-gesture native operators (no modal session).
- 3c: native pie menus and reports; the HTML engine removed.
