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

## Build (step 2)

Build now runs natively.
- **What works, checked with real events in real Blender:**
  - Ctrl drag: a strip on the surface.
  - `=` / `-` (also Shift wheel, Shift ↑ / ↓): the selected strip's cut count. Properties > Active Tool > Cut Count changes it too, as one Blender undo step.
  - Alt wheel: the strip width.
  - F: brush size (click to confirm).
  - Curve handles (on for Build): drag a control point to bend the strip; V / I / X / Del / Alt C on the curve.
  - Smart Fill; Blender's undo / redo.
- **The framework gained:**
  - **Tool keys:** each native tool's own keys are in its tool keymap. A key the tool does not use at that moment (V, X, I off a curve point, ...) is passed on to Blender, so Blender's rip / delete / inset still work there.
  - **Curve handles** (`rf_curvehandles`, the shared layer) run before the tool. The context itself runs their drag state, since there is no session state machine.
- **Choosing a session tool:** with Draw and Build native, the session scenarios in `gui_native_ui` start with Trace.

## Trace (step 3)

Trace now runs natively.
- **What works, checked with real events in real Blender:**
  - Ctrl drag: an edge strip on the surface; beside a selected edge row, quads between them.
  - `=` / `-`: re-make the strip just made with one more or one less cross / loop. Properties > Active Tool > Cross / Loop Count changes it too; each is one Blender undo step.
  - Shift Q: the span mode pie, a Blender pie menu.
  - Drag a selected edge: it moves on the surface.
  - Blender's undo.
- **The framework gained:**
  - **Snapshots between gestures:** the tool's own snapshots are kept between gestures (the last 3). Trace's `=` / `-` re-make the strip from the snapshot before it. Cancel goes back only to the start of its own gesture. The snapshots are dropped when the mesh changed outside the tool, and on Blender's undo / redo (the context is rebuilt).
  - **Outside changes:** the tool context tells a change from outside (Blender's own operators, a script) by the mesh's element counts and Blender's last operator that was not ours. It does not use depsgraph updates: they also report the tool's own writes, more than once per write, and that reset the tool, losing Trace's "strip just made". The gesture's unconditional refresh at its start went for the same reason.
- **Session tool in the tests:** with Draw, Build and Trace native, the session scenarios in `gui_native_ui` start with Contour.

## Contour (step 4)

Contour now runs natively.
- **What works, checked with real events in real Blender:**
  - Ctrl drag across a cylinder: a closed loop around it. A second cut next to the selected loop is connected to it (a ring of quads).
  - `=` / `-`: vertices around a free selected loop. A loop already joined by quads keeps its count, as in the session.
  - Properties > Active Tool > Twist Left / Right: the tool's actions now work natively too, each one Blender undo step.
  - R: rotate the loop in its plane (Shift R: in screen space), a click confirms.
  - Drag the selected loop: it slides along the surface.
  - F / Enter: fill between loops.
  - Blender's undo / redo.
- **Keys:** R, F and Enter go to Blender when Contour does not use them there.
- **Session tool in the tests:** with four tools native, the session scenarios in `gui_native_ui` start with Sculpt.
- **Three bugs found by the session cycles** (in `gui_session_cycles` beside native tools; all fixed):
  - **Toolbar after a session:** the session's end did not give back the user's tool when the toolbar showed a native tool (it followed the session's Draw). Now only a native tool the user chose during the session stays.
  - **Workspace switch:** after switching the workspace during a session, the tool watcher saw that workspace's toolbar (a native tool left there) as a choice for this session and ended it, before the session guard. The watcher now only follows the session's own workspace.
  - **Shared input state:** a native context handed its user-action state (one shared Actions object) on to the next session. That made Knife's pixel-distance checks fail in about half of the full cycle runs, never in phase 3a (measured: 3a 2 of 2 runs clean; before the fix 3 of 5 failed; after it 2 of 2 clean). The context now ends that state when it is freed, so a session begins with its own.

## Patch, Sculpt, Relax (step 5): every tool is native

- **Patch:**
  - Alt click on a boundary edge is Blender's own loop select: native tools other than Draw leave Alt LMB to Blender. Patch's fill preview follows the selection.
  - Shift wheel: strategy. `=` / `-`: density. Ctrl wheel: smoothing. Ctrl Alt wheel: flow. Alt wheel: transition. Esc: reset corners.
  - F / Enter, or Properties > Create Patch: create the patch, one Blender undo step. With nothing to fill, F goes to Blender.
- **Sculpt and Relax** (brushes):
  - A drag moves / relaxes the vertices under the brush on the surface; the whole stroke is one Blender undo step.
  - Holding the brush still keeps working: the tools' timer ticks are fed to them during the gesture.
  - F / Ctrl F / Shift F: brush size / falloff / strength. Shift Q: the preset pie.
- **The toolbar starts no session any more.** The session is still there behind its operator (the RetopoQuick menu, shortcuts).
  - Choosing a toolbar tool during a session ends the session (its work kept); the tool then runs natively.
  - A session started from the menu gives the toolbar back the tool it had before (a native tool too).
- **The framework gained:**
  - **Pending transitions:** a gesture steps the tool and its widget until no state change is pending. Their state machines change state on the next update. F with Sculpt switches to the brush widget, which then starts the brush sizing.
  - **"Did the key do anything?"** For a key gesture this is decided by the mesh content (elements, positions, selection) and the tool's own simple values (Patch's strategy, rings, ...), not by the target's version. Some tool actions mark the target changed even when they did nothing (Patch's Create Patch with nothing to fill).
- **Tests:** `gui_native_ui` starts its sessions with the session operator. Its toolbar → session switch scenario was removed: choosing a tool now ends the session, which is checked instead.

## Fixes found on the way

- **Crash:** edit-mesh writes now also update its triangles (`loop_triangles=True`). Blender draws the edit mesh from them, and stale triangles crashed its draw code (`EXCEPTION_ACCESS_VIOLATION` in `extract_tris`). In 3a the target was hidden, so this did not show.
- **Native events:** one event can carry a tool through several states (main → previs insert → insert). A click's release is settled at once; the session used to see it one event later.

## Not native yet

- **All seven tools are native.** The session (modal operator, HTML interface, its own undo) is still in the add-on behind its operator; phase 3c removes what is left of it (pie menus and reports natively, the HTML engine).
- **For Draw:**
  - (Curve handles: they work natively since step 2; off by default for Draw, Alt C shows them.)
  - The insert-mode pie menu shortcut: Blender's own key there now.
  - Selection painting (drag on empty space).
  - Pin / unpin and seam keys.
  - The session's per-state status bar texts (Smart Fill's hint is shown).
- **For Build:** G (move the selected strip) is Blender's own grab now; the strips' own RF3 handles (Shift drag: rotate, Ctrl Shift drag: scale) are off while the curve handles show, as in the session.
- **G with Draw** is Blender's own grab now: no surface snapping unless Blender's snapping is on. RetopoQuick's drag on selected geometry still snaps.

## Tests (Blender 5.3.0)

| Suite | Result |
|---|---|
| G `gui_native_draw.py` (new) | 16 / 16 |
| G `gui_native_build.py` (new, step 2) | 10 / 10 |
| G `gui_native_trace.py` (new, step 3) | 9 / 9 |
| G `gui_native_contour.py` (new, step 4) | 8 / 8 |
| G `gui_native_patch.py` (new, step 5) | 7 / 7 |
| G `gui_native_brush.py` (new, step 5: Sculpt, Relax) | 8 / 8 |
| G `gui_native_ui.py` | 28 / 28 (Draw scenarios changed to native; session scenarios use Sculpt; +1 session → Draw) |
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

**Step 2 (Build) full run:** U 115 pass / 1 fail / 3 xfail, B 412 pass / 1 xfail, G 525 pass / 5 fail.
- 3 of the 5 G fails and the U fail are the known budgets or were fixed:
  - U `test_terminology`: a two-string tuple of internal tool names was read as an (id, label) pair; now a list. Rerun: all pass.
  - G `gui_tool_fixes` connection preview: flaky (1 of 2 reruns failed). The test set the stroke widget, then waited for a redraw; any event in between (a timer, the real mouse: this suite runs without event simulation) let the tool pick its widget again. The test now sets it at draw time. Reruns: 3 of 3 pass.
- The other 4 G fails are the known budgets (status bar µs, 3 visibility accel rebuilds).
- A second full run was not made.

**Step 3 (Trace) full run:** U 116 pass / 3 xfail, B 412 pass / 1 xfail, G 535 pass / 4 fail. The 4 are the known machine-dependent budgets (status bar µs, 3 visibility accel rebuilds); nothing else failed.

**Step 4 (Contour) full run** (after the fixes above): U 116 pass / 3 xfail, B 412 pass / 1 xfail, G 543 pass / 4 fail. The 4 are the known machine-dependent budgets. A first full run (before the fixes) also had `session_cycle_14` "session ended unexpectedly", the intermittent issue documented since M09; it showed in phase 3a too (1 of 2 measured runs).

**Step 5 (Patch, Sculpt, Relax) full run:** U 116 pass / 3 xfail, B 412 pass / 1 xfail, G 558 pass / 4 fail. The 4 are the known machine-dependent budgets; nothing else failed. `gui_session_cycles` 19 / 19.
