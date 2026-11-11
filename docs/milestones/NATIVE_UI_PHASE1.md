# Native UI, Phase 1: Edit Mode Toolbar and Properties Panels

Branch `native-ui-phase1`. Module: `retopoflow/retopoflow/native_ui.py`.

## What changed

- **Edit Mode toolbar:** seven real Blender tools (`WorkSpaceTool`), in order: Draw, Build, Trace, Contour, Patch, Sculpt, Relax.
  - Nothing else is a toolbar tool. Cut is Alt and Loop is Shift in Draw; Curve is in Build and Trace.
  - Choosing one starts the session with that tool. Blender has no "tool activated" callback, so a 0.25 s timer watches the active tool.
  - When the session ends, the toolbar goes back to Select Box, so the session does not restart by itself.
  - If it cannot start (no visible mesh to snap to), it says so in the status bar, once.
- **Properties → Tool tab → RetopoQuick:** the same panels also appear in the 3D View sidebar Tool tab; Blender shows the View3D "Tool" category in both places. They are one panel, not a copy. Sections:
  - **Active Tool:** the active tool and only its settings.
    - The controls are generated from that tool's existing options panel: the same option keys, labels, tooltips, ranges and choices.
    - Plus the brush size, strength and falloff for Build, Trace, Sculpt and Relax, which are real options.
    - Draw also shows its Alt Cut settings.
  - **Symmetry:** the target's Mirror modifier itself (X / Y / Z, clipping, merge), or "Add Symmetry" when it has none. Also the symmetry display options.
  - **Smart Fill:** its on / off option, and how to use it.
  - **Repair and Topology Health:** the existing M20 analyze / repair operators. The old separate sidebar panel is removed, so it lives in one place.
  - **Advanced:** action / select distance, source filter.
- **One source of truth:** settings are the add-on's options, exposed as window-manager properties whose get / set read and write those options.
- **Add > Mesh > RetopoQuick:** also selects Draw in the toolbar.

## Not in phase 1 (phase 2 / 3)

- **Old interface still there:** while a session runs, the old in-viewport interface is still used (tool buttons, option windows, darkened and locked Blender areas).
  - During a session the target is out of Edit Mode (the session edits its own copy). Blender then shows Object Mode tools and the toolbar cannot switch the session's tool; the session's own switching applies.
  - The panels follow the session's tool, but other Blender areas are locked during the session.
- **Patch shows only its split angle.** Density, flow, smoothing and strategy are per-session values (wheel keys), not saved options.
- **Header menu remains:** the old "RetopoQuick" header menu with its start buttons is still there.

## Tests (Blender 5.3.0)

| Suite | Result |
|---|---|
| G `gui_native_ui.py` (new) | 13 / 13 |
| U | all pass |
| B | 412 pass |
| G `gui_ui_ux`, `gui_cleanup`, `gui_regional`, `gui_tool_fixes`, `gui_helper_operators`, `gui_add_mesh`, `gui_draw_loopcut`, `gui_input_events` | all pass, except the known status bar µs budget |

What `gui_native_ui.py` checks:
- **Toolbar:** exactly the seven tools, in order.
- **Starting:** choosing Patch starts the session with Patch.
- **Active Tool panel:** follows the session's tool and shows exactly its generated settings, for all seven.
- **Settings:** changing Sculpt's Radius and Brush Type in the panel changes the options the tool uses.
- **Panels:** all draw, in and out of a session.
- **Session end:** the toolbar goes back to Select Box and the session does not restart.
- **Symmetry:** "Add Symmetry" makes the Mirror modifier, and undo removes it.
- **Repair:** the analyze / repair operators are there outside a session.
- **Smart Fill:** the toggle is the Smart Fill option.
- **Edit → Object → Edit:** nothing stale is left; choosing Draw starts the session again.
- **No source:** the session is refused, with no retry loop.
- **Add Mesh:** the session starts with Draw and the toolbar shows Draw.

The toolbar was driven with `wm.tool_set_by_id`, the operator Blender's toolbar buttons call. The panels were drawn into a recording layout using their real draw functions and real properties. Nothing was clicked by hand.
