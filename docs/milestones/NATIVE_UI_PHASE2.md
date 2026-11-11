# Native UI, Phase 2: No In-Session Windows, Blender Stays Usable

Branch `native-ui-phase2` (from `main` after phase 1).

## What changed

- **Old in-viewport windows removed:** the tool buttons (main and tiny), the options window and the geometry counts window are gone.
  - Their code was deleted (`rf_ui.py`), and so were their files (`main_full.html`, `main_tiny.html`, `geometry.html`).
  - Also gone: the `toggle ui` action (F9), which only toggled those windows.
  - What stays in the viewport is what belongs to the interaction there: pie menus, the delete / quit menus, alerts, help.
- **Settings sources:** each tool's options HTML and the former options window file are now only the source the Properties controls are generated from. They are no longer shown.
- **No darkening:** Blender's areas are not darkened any more, and the 3D View's toolbar, sidebar and header are no longer hidden at session start.
- **Events during a session:** mouse events over the Properties editor, or over the 3D View's own toolbar / sidebar / header, go to Blender (`RetopoFlow.should_pass_outside`).
  - Number-entry keys go too: digits, `.`, `-`, Backspace, Enter, Esc, arrows.
  - **Kept by the session:** other keys, and every event over the Outliner and other editors. With the cursor there, Ctrl Z, Tab, X or Delete would otherwise undo, switch modes or delete objects under the running session.
  - **Exception:** nothing is passed while something that started in the view is still going (an operation, a drag, a pie menu).
- **Properties → Tool → RetopoQuick during a session:**
  - **Tool row:** a row of the seven tools. During the session the target is out of Edit Mode, so Blender's toolbar shows Object Mode tools until phase 3.
  - **Counts:** vertex / edge / face counts (from the removed geometry window).
  - **Active Tool, session values** (the tool's own attributes, which were bound in its old panel):
    - Patch: Strategy, Density (rings), Flow, Smoothing, Transition, Segments, Steps, Twist.
    - Build and Contour: Cut Count.
    - Trace: Cross / Loop Count.
  - **Active Tool, actions** (buttons of the old panels):
    - Patch: Create Patch, Auto Fill, Toggle Interpolation, Reset Corners.
    - Contour: Twist.
    - Sculpt and Relax: Reset Brush, Use / Save Preset 1 to 4; Relax also Reset Algorithm and Disable All.
  - **Symmetry:** X / Y / Z go through the session's own mirror wrapper, which holds the axes and writes the modifier.
  - **Advanced:** the 67 settings of the former options window, by section.
    - Not taken: what only the removed interface used (hiding Blender's header / panels, its tooltips).
    - Not repeated: what Symmetry already shows.
    - Plus a Keymap Editor button.
- **Fix:** Sculpt's and Relax's operation exit no longer fails when an operation ends without its enter callback. Before, the generic "confirm" route rolled the operation back through the error rollback.

## Tests (Blender 5.3.0)

| Suite | Result |
|---|---|
| G `gui_native_ui.py` | 20 / 20 (13 phase 1 + 7 phase 2; now run with event simulation) |
| U | all pass |
| B | 412 pass, 1 xfail |
| G `gui_patches` 85, `gui_tweak` 34, `gui_relax` 25, `gui_regional` 14, `gui_tool_fixes` 18, `gui_curve_handles` 19, `gui_contours` 23, `gui_polystrips_hotfix` 27, `gui_strokes_hotfix` 12, `gui_cleanup` 16, `gui_helper_operators` 16, `gui_selection_move` 5, `gui_add_mesh` 14, `gui_draw_loopcut` 11, `gui_input_events` 33 | all pass |
| G `gui_ui_ux` | 19 / 20 (the known status-bar µs budget) |
| G `gui_session_cycles` | 2 of the last 3 runs pass completely; the third hit the known intermittent "session ended unexpectedly" (documented in the test since M09) |

What the 7 phase 2 scenarios check:
- **No old interface:** no in-viewport windows and no darkening during the session; Blender's toolbar region stays.
- **Events:** a real mouse move over the Properties editor goes to Blender (the session does not see it); over the view, the session does.
- **Tool row:** the Properties tool row switches the session's tool.
- **Patch:** Strategy and Density changed in Properties are the tool's values, and Create Patch makes the patch.
- **Symmetry:** the Symmetry X button toggles the session's symmetry.
- **Advanced:** 67 settings; changing one changes the option.

**Test fixes** (expected; they checked the removed windows):
- `gui_ui_ux`: settings panels are now checked in Properties.
- `gui_draw_loopcut`: 7 toolbar tools.
- `gui_session_cycles`: the real cursor is warped over the view before the Draw checks, which compare pixel distances. Its events would otherwise go to Blender when it rests over the Properties editor.

The full run was made before the last fixes. Its failures were these test expectations and the known budgets, and each affected suite was rerun after the fixes. A second full run was not made.

## Not in phase 2 (phase 3)

- **No native editing yet:** the session still edits its own copy of the mesh outside Edit Mode. Blender's toolbar therefore shows Object Mode tools during the session, and RetopoQuick's tool switching is in Properties.
- **Other editors locked:** the Outliner and other editors stay locked during the session. Keyboard input to Properties is limited to number entry.
- **Header menu:** the old header menu with its start buttons is still there.
