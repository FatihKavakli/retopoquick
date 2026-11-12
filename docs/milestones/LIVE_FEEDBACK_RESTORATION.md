# Live Feedback Restoration (Interaction and Preview Regression)

Reported: after the native Edit Mode integration, the tools worked but felt static. Previews did not follow the mouse, and continuous feedback was missing.

## Regression analysis

The reference was the session's modal loop as of commit `c34d98c`, the last one before the native UI (`addon_common/cookiecutter/cookiecutter_modal.py`).

| Behavior | Session (before) | Native (before this fix) | Cause |
|---|---|---|---|
| 3D View redraw after an event | `modal_mainloop` ended with `perform_redraw_all(only_area=...)` after every event | none | The native event path called `tag_redraw_all`. That only marks a redraw, and the code that performed it went with the session. |
| The tools' previews (Draw's Ctrl insert preview, the stroke while Build / Trace / Contour drag, Patch's hover preview, the Sculpt / Relax brush circle) | drawn on every mouse move | drawn only when Blender redrew for another reason, e.g. the mesh changed | the missing redraw |
| Continuous brushes (Sculpt, Relax) | Relax ran on its 120 Hz timer while held | the same: tool timers are window event timers (`event_timer_add`), and the gesture operator steps the tool on them | not a regression (verified) |
| Preview computation (positions, snapping, next state) | per mouse move | the same code, per mouse move (verified: the preview point is within 0.01 of the mouse's surface point) | not a regression |
| Geometry writes while hovering | none | none (verified: 0 writes in every tool) | not a regression |
| The last preview after another tool is chosen | the session's end redrew | freed without a redraw: the preview could stay on screen | the missing redraw |

### Measured

- At the start, in `tests/gui/gui_native_preview.py`: the tools' draw callbacks ran **0 times** over 10 mouse moves, in every tool.
- A control handler showed that the window draws whenever its 3D View is tagged (5 / 5), and never on plain mouse moves (0 / 5).

## Fix

All in `core/context.py`:

- `RQToolContext.redraw_view()` tags the 3D View the event came from after every hover / gesture event. It is the session's per-event redraw, for one area only.
- Used at the end of `feed`, in `_handled` (curve handles, Smart Fill), and at the end of a gesture.
- `free_instance()` redraws the 3D Views when it frees a context: another tool, Blender undo / redo, a file load. No stale preview is left.

No tool's interaction, preview computation or commit was changed. The tools' own preview and drawing code is the session's and is used as it is: the GPU drawing in `lib/drawing.py`, the tools' `draw_post2d` / `draw_post3d`, the widgets.

### Draw

The Draw tool's preview in RetopoFlow is shown while **Ctrl** is held (`previs insert`): a point and a dashed connection to the selection, and Ctrl click inserts. Without Ctrl, a click selects. This is kept as RetopoFlow had it: no hover preview without Ctrl was added.

## Per tool, after the fix (real events, `gui_native_preview.py`)

| Tool | Checked |
|---|---|
| Draw | Ctrl held: the preview is drawn at every move (10 / 10); the preview point follows the mouse on the surface (≤ 0.01); the click puts the vertex where the preview was; releasing Ctrl ends the preview; hovering without Ctrl writes nothing |
| Build | the stroke is drawn while dragged (10 / 10); Escape during the drag makes nothing and the tool is back to hover; hovering writes nothing |
| Trace, Contour | the stroke is drawn while dragged |
| Patch | hovering redraws its preview at every move; writes nothing |
| Sculpt | the brush is drawn while hovering; the mesh changes at every move of the drag; it stops at once on release |
| Relax | the brush is drawn while hovering; the mesh changes while dragged; held still it keeps relaxing (its timer); it stops at once on release |
| Tool switch | choosing another tool during a preview frees the context and redraws the view |

## Limitations (as in RetopoFlow, not changed)

- **Escape while dragging:** 'cancel' is plain Escape or right click. Escape pressed while Ctrl is still held during a Ctrl drag (Build / Trace / Contour) is Ctrl+Esc, which does not cancel. It did not in RetopoFlow either.
- **Redraws with a dense source:** the 3D View is redrawn at every mouse move while a RetopoQuick tool is active, as the session did. With a source of millions of triangles, each redraw costs what Blender takes to draw that source. This is not measured here: the test window is not a GPU benchmark.

## Full run (Blender 5.3.0, baseline `live_feedback`)

| Suite | Result |
|---|---|
| U | 115 pass / 1 xfail |
| B | 418 pass / 1 xfail |
| G | 485 pass / 0 fail (26 suites; new: `gui_native_preview` 25 / 25, `gui_retopology_view` 4 / 4) |
