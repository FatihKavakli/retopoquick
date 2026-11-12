# Native UI, Phase 3b: Native Tools Without a Session

Branch `claude/changes` (from `main` after phase 3a).

Phase 3b removes the modal session one tool at a time. **Step 1 (this commit): the native framework and Draw.** The other six tools still start the session until they are moved.

## The framework (`retopoflow/retopoflow/native_core.py`)

- **No modal operator.** A native tool is a WorkSpaceTool whose keymap calls short operators:
  - `retopoquick.native_hover` (mouse move, modifier keys; always passes the event on): updates what is under the mouse and the previews.
  - `retopoquick.native_gesture` (LMB): one gesture, from the press until the tool is idle again. It is a normal Blender operator with `UNDO`.
  - Every other key and every menu (G R S, X, Tab, Ctrl Z, navigation, menus) is Blender's own.
- **Undo is Blender's.** Each gesture is one step in Blender's undo history: Ctrl Z / Shift Ctrl Z, Edit > Undo History. Inside a gesture the tool's own snapshots are still used for Esc / cancel and for a failed action.
- **`RQNative`, the tool context.** It is kept while a native tool is active in Edit Mode and holds:
  - the source surfaces (BVH queries);
  - the target, which is Blender's edit BMesh, wrapped.

  Nothing is scaled, hidden, marked or drawn in its place. Blender draws the edit mesh; the context draws only the tool's previews (a draw handler). The context is rebuilt after Blender's undo / redo, after a file load, and when the edit object, its transform or the sources change. Changes made by Blender's own operators are picked up (depsgraph).
- **Tool code is reused.** The tools' interaction code (state machines, mesh operations, previews) is the code the session ran. What is not used: the session framework around it (the modal operator, its event loop, the HTML interface, its undo between gestures, the unit-box scaling).
- **Never beside a session.** While a session runs (another tool, or the session operator), the native layer does nothing and its context is freed. Both use the same tools' shared state.
- **User data stays untouched.** Native tools do not add the `pin` attribute to the mesh. It is created only when something is pinned.

## Draw

Draw now runs natively.
- **Choosing it:** Draw in the toolbar starts no session. Add > Mesh > RetopoQuick ends with Draw as the active tool. Choosing Draw during a session (another tool) ends the session (its work kept) and Draw stays the tool.
- **What works, checked with real events in real Blender:**
  - Ctrl LMB: vertex / edge / face on the surface.
  - Click: select.
  - Drag selected geometry: move on the surface; Esc cancels the move.
  - Shift: edge loop cut.
  - Alt: Cut; releasing Alt is Draw again.
  - Smart Fill: hover shows a ghost and a hint in the status bar; double-click creates the fill.
  - Blender's undo / redo, and Blender's own operators, work while Draw is active.

## Fixes found on the way

- **Crash:** edit-mesh writes now also update its triangles (`loop_triangles=True`). Blender draws the edit mesh from them, and stale triangles crashed its draw code (`EXCEPTION_ACCESS_VIOLATION` in `extract_tris`). In 3a the target was hidden, so this did not show.
- **Native events:** one event can carry a tool through several states (main → previs insert → insert). A click's release is settled at once; the session used to see it one event later.

## Not native yet

- **Build, Trace, Contour, Patch, Sculpt, Relax:** still the session; next steps.
- **For Draw:**
  - Curve handles: off by default for Draw (Alt C); they come with Build, where they are on.
  - The insert-mode pie menu shortcut: Blender's own key there now.
  - Selection painting (drag on empty space).
  - Pin / unpin and seam keys.
  - The session's per-state status bar texts (Smart Fill's hint is shown).
- **G with Draw** is Blender's own grab now: no surface snapping unless Blender's snapping is on. RetopoQuick's drag on selected geometry still snaps.

## Tests (Blender 5.3.0)

| Suite | Result |
|---|---|
| G `gui_native_draw.py` (new) | 16 / 16 |
| G `gui_native_ui.py` | 28 / 28 (Draw scenarios changed to native; session scenarios use Build; +1 session → Draw) |
| G `gui_add_mesh.py` | 14 / 14 (Draw scenarios changed to native) |
| G `gui_session_cycles` | 19 / 19 (rerun after the fix below) |
| U | 116 pass, 3 xfail |
| B | 412 pass, 1 xfail |
| G other suites in the full run | all pass, except the known machine-dependent budgets: the `gui_ui_ux` status bar µs (55 µs vs < 50) and the `gui_profile_ui` 3 visibility accel rebuilds (1.1–1.9 s vs 400 ms), the same as the earlier baselines |

**Full run:** G 515 pass, 5 fail.
- 4 of the 5 are the known budgets.
- The fifth was a real bug, `session_cycle_11_polypen` (a timer left running). In a session with Draw, events the session passed on reached the native hover operator, which built a native context beside the session. Fixed: nothing native runs during a session, and a session frees the native context when it starts.
- After the fix, `gui_session_cycles` (19 / 19), `gui_native_draw` and `gui_native_ui` were rerun. A second full run was not made.

A test note: the window's first simulated click after Blender starts is taken by the window activation (measured: 0 of 1 before any click, 4 of 4 after one). The tests click once before they start.
