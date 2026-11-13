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

## Second report: drags not live, the curve not following the mesh

The user reported, after trying the fix above:

- **Moves:** while moving a selected edge / vertex / face, the blue curve did not follow the mesh.
- **Curve edits:** curve handle drags did not show on the mesh in real time.
- **Contour:** Walk / SDF were slow, and the grab / slide was not live.
- **Sculpt / Relax:** not live.

### Causes

- **Drags were hidden until the release** (`geometry/mesh.py` `RQTarget.clean`).
  - Every drag sets `write_deferred` (`set_accel_defer(True)`): Sculpt, Relax, Build, Trace, Contour grab / rotate, Draw's move, Patch, curve handles.
  - The session deferred the write to the Blender object because it drew the target itself, and a full `to_mesh` per frame was costly.
  - Natively, Blender draws the edit mesh. The deferred write meant Blender showed nothing of the drag until the release.
  - The first G test missed it because it read the BMesh, not what Blender shows.
  - Measured on the shown (evaluated) mesh, over 10 moves:

    | | Before | After |
    |---|---|---|
    | Sculpt | 0 / 10 | 10 / 10 |
    | Relax | 0 / 10 | 10 / 10 |

  - **Fix:** the deferral only applies to an object-backed target. The edit mesh is updated as the tool changes it; the target is small, and the update happens only when its version changed.
- **The curve did not follow Blender's own moves or selection** (`core/parts/curve_handles.py`).
  - The handle sets were rebuilt when the target's version changed.
  - Blender's G / R / S and selection change the edit mesh without changing that version. The session's moves were its own, so they did.
  - Measured:

    | | Before | After |
    |---|---|---|
    | Curve after G of the strip by 0.5 | moved 0.0 | moved 0.5 |

  - **Fix:** the cache also checks where the set's vertices are, and the selection. The tool's own edits update that signature, so edited layouts (inserted points, handle types) are kept.
- **Contour cost** (background, 180k source faces):

  | Step | Time |
  |---|---|
  | WALK section | 42 ms |
  | SDF section | 431 ms |
  | FAST section | 1 ms |
  | Surface build | 250 ms, once, cached |

  - The grab recomputes the section when the mouse stops (`mousemove_stop`), once per loop, as in RetopoFlow.
  - The "not live" part was the deferred write above.
  - SDF stays the expensive method: a distance field sampled on the plane. On a million-triangle source each recompute takes a visible fraction of a second. This is not changed here.

### Test windows

- The windowed test Blenders are moved onto the main display (`tests/common/test_window.py`, used by `run_all.py`; `RQ_TEST_WINDOW="x y w h"` sets another place).
- Blender opens where it last was and clamps `--window-geometry` to that monitor, so the window is moved with the Windows API (`SetWindowPos`, not activated) as soon as it appears.

### Tests (Blender 5.3.0, baseline `live_writes`)

**Full run:**

| Suite | Result |
|---|---|
| U | 115 pass / 1 xfail |
| B | 418 pass / 1 xfail |
| G | 488 pass / 1 fail |

- **The one failure:** `input_events`, "dense target: hover per move stays cheap".
  - Cause: the first version of the curve selection signature hashed every edge on each call. That took 3.39 ms per hover on a 10k-vertex target, over the 3 ms budget.
  - Fix: it now reads Blender's selection counts (`total_*_sel`, O(1)).
  - Run again after the fix:
    - `gui_input_events` 33 / 33 (hover 0.46 ms)
    - `gui_native_preview` 29 / 29
    - `gui_curve_handles` 19 / 19

## Selection painting (Build: Shift drag over quads)

- **Reported:** in RetopoFlow, Shift + LMB drag in Build selected the quads the mouse crossed (a quick strip selection).
- **Cause:**
  - The session's `setup_smart_selection_painting` was a stub natively, so drags were left to Blender's box select.
  - It is used by Build, Draw, Contour, Patch, Trace and Knife.
- **Restored in `core/context.py` from the session's code** (`rf_fsm.py` at `c34d98c`):
  - A drag that starts on an element selects the connected path from it to the element under the mouse.
  - Shift adds to the selection; a plain drag starts from an empty selection.
  - Escape cancels.
  - It runs in the context, as the curve handles do: the gesture stays open until the release.
  - A drag that starts on nothing stays Blender's own box select. The session switched to its Select tool there, which the native tools do not have.
- **Tests:**
  - `gui_native_preview`: Shift drag over 4 quads of a row selects those 4.
  - Rerun: `gui_native_preview` 30 / 30, `native_build` 10 / 10, `native_draw` 16 / 16, `native_trace` 9 / 9, `native_contour` 8 / 8, `native_patch` 7 / 7, `input_events` 33 / 33.
  - No full run.

## Build: Shift + wheel on a closed ring

- **Reported:** Shift + wheel did nothing on a closed circle drawn with Build.
- **Cause:**
  - The strips are found between junction quads (their ends), so a closed ring has none.
  - `rebuild` handled open strips only.
- **Fix:**
  - `geometry/build_ops.py`: `ring_faces` finds a closed ring; `rebuild_ring` draws the ring's centre line again as a closed strip, the same code a closed stroke uses, with the new count or width.
  - `tools/build/ops.py`: rings among the selected quads are changed too.
- **Same rule as open strips:** only a ring that is not connected to other geometry changes.
- **Tests:**
  - `gui_native_preview` 32 / 32: Shift + wheel changes a free ring of 8 quads to 9 and back to 8. Shift + wheel on a strip just drawn was already working.
  - `native_build` 10 / 10.
  - B strip tests pass.
