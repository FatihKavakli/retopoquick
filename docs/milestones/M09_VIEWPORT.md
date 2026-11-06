# Milestone 09: Viewport and interactive preview system

**Branch:** `m09/viewport`, based on `main` (`cb6e6f2`).
**Baseline:** `tests/baseline/m09_baseline.json`

## Inspection findings

- **Three `SpaceView3D` draw handlers** (`PRE_VIEW`, `POST_VIEW`, `POST_PIXEL`) are added by CookieCutter for the session, plus `POST_PIXEL` "darken" covers on the other regions. Inside, RF calls `DrawCallbacks` functions of the session, the active tool and its widget; the target mesh is drawn from cached GPU buffers that are rebuilt only when the mesh version changes.
- **Handlers run in every 3D View**, not just the session's. With a second 3D View (another window, a split area), RF drew its 2D UI and overlays, computed for its own region, into the other view as well.
- **2D overlay shaders got the area size instead of the region size** (`drawing.py` 8×, `bmesh_render.py` 2×). The area includes the header and tool header, so points and lines were scaled differently along x and y; the smaller the viewport, the larger the distortion. This applied to the target mesh's vertex dots too.
- **GPU state was left changed after RF drew.** For example, `POST_PIXEL` set blending to `ALPHA` for everything after it.
- **Depth:** the target mesh, the brush and the symmetry planes draw "hidden" geometry with `GREATER` and visible geometry with `LESS_EQUAL`, without writing depth. This is correct and unchanged.
- **DPI:** `Drawing.update_dpi()` (`system.ui_scale` × RF's own scale) only ran on input events. After a change of the Blender UI scale, the next redraws still used the old scale.
- **Colors:** most come from `config.options.Themes` (theme and common colors). The snap marker and the symmetry planes had hard-coded colors, and nothing could be overridden per element.
- **Visualization settings cache:** `Visualization_Settings.update_settings` compared with `getattr(dict, key)`, so its cache never hit; all target colors were rebuilt on every call.
- **Expensive work inside draw callbacks:**
  - The symmetry planes computed the bounding box of every source each frame.
  - Tools query the nearest vertex/edge/face (`accel_nearest2D_*`) from their draw callbacks every frame, for example the Knife insert preview, even when nothing changed.
- **Stale overlay:** the M07 snap marker disappeared only at the next redraw after its 0.75 s, so it stayed until the mouse moved.
- **Emergency save during drawing crashed Blender.** An exception reported while drawing triggers RF's emergency save. Saving reads the window front buffer for the file thumbnail, which crashes from inside a draw callback (`GPU_frontbuffer_read_color` in `blend_file_thumb_from_screenshot`). Reproduced with the unchanged M08 code in 1 of 3 GUI runs.
- **Session area binding:** `get_view3d_space()` preferred `context.space_data` even when it belonged to a different 3D View than `get_view3d_area()` chose. Settings could then be changed in one view and restored in another.

## Implemented features

1. **`config/overlay_theme.py`:** color roles.
   - There is one role per overlay kind:
     - mesh, selection, new geometry, hover/highlight
     - warning, seam, pin
     - set/add/remove selection
     - stroke, PolyStrips, Strokes, Tweak, Relax
     - curve handle, boundary, surface projection
     - snap vertex/edge/midpoint and snap border
     - symmetry x/y/z
     - error, error text and error background
   - **Defaults reproduce RF3's colors** (a test compares them with `Themes`).
   - **Configurable:** the existing color theme (Green/Blue/Orange) sets the selection colors. The new option **`overlay color overrides`** (role → `#RRGGBB[AA]`, 0–1 floats or 0–255 ints) replaces any role. `Themes` resolves every RF color through it, so the target mesh, brushes, selection box and tool previews all follow it. Invalid values are ignored and reported.
2. **`retopoflow/overlay.py`:** pure logic.
   - `ScreenScale`: logical pixels to screen pixels, using the UI scale and the pixel size for line widths.
   - `TransientOverlays`: expiry, plus the delay until the next required redraw.
   - `DrawMemo`: a value cached per version key, with a validity check.
3. **`addon_common/common/draw_registry.py`:**
   - Every viewport draw handler and overlay timer is registered under its session. `remove_owner` removes them with each removal isolated, and `remove_all` runs on add-on unregister.
   - `GPUStateGuard` restores depth test, depth mask, blending and line width, and resets point size and face culling.
4. **RF integration:**
   - CookieCutter adds and removes all handlers through the registry (checked statically). Each draw phase:
     - skips 3D views other than the session's
     - is counted (`_cc_draw_stats`)
     - runs inside `GPUStateGuard`
     - flags `_cc_drawing`
   - The region darkening covers are removed one by one, isolated.
   - Session end removes everything the session registered, and `unregister()` removes everything left over.
   - **2D shaders and the target mesh shaders use the region size** (`Drawing.get_screensize()`).
   - **DPI is refreshed at the start of each redraw**, so UI scale changes apply immediately.
   - **Snap marker and error feedback are transient overlays** with themed colors. One timer schedules the redraw that removes them and unregisters itself, so nothing stays stale.
     - **New error feedback:** when a tool action fails and is rolled back (M05), the viewport shows the action name and that it was undone, for 3 s.
   - **Caching in draw callbacks:**
     - The symmetry-plane extent is cached; sources are static during a session.
     - Inside draw callbacks only, `accel_nearest2D_vert/edge/face` results are reused while mouse, view, mesh/selection version, symmetry and DPI are unchanged, and a cached element that was deleted is recomputed. Outside drawing, the queries are always recomputed as before.
   - `Visualization_Settings` caches correctly; overrides are part of its key.
   - **Emergency save** requested while drawing runs from a timer right after the redraw, which removes the crash.
   - **`get_view3d_space()`** always returns the space of the chosen area.
5. **Tests:**
   - U: `test_overlay_theme.py`, 11 tests including static checks, plus 1 architecture rule.
   - B: `test_overlay.py`, 12 tests.
   - G: the `viewport` cycle.

## Modified files

**Add-on:**

- New:
  - `config/overlay_theme.py`
  - `retopoflow/overlay.py`
  - `addon_common/common/draw_registry.py`
- Changed:
  - `addon_common/cookiecutter/cookiecutter_ui.py`
  - `addon_common/common/drawing.py`
  - `addon_common/common/bmesh_render.py`
  - `addon_common/common/blender.py`
  - `config/options.py`
  - `retopoflow/rf/rf_drawing.py`
  - `retopoflow/rf/rf_target.py`
  - `retopoflow/rf/rf_undo.py`
  - `retopoflow/rf/rf_blender_save.py`
  - `retopoflow/blenderregister.py`

**Tests and docs:**

- New: `tests/unit/test_overlay_theme.py`, `tests/blender/test_overlay.py`, `tests/baseline/m09_baseline.json`, this file
- Changed:
  - `tests/gui/gui_session_cycles.py` (viewport cycle; the user's mid-session changes now go to RF's own 3D View)
  - `tests/blender/test_session_state.py` (`scramble(space=…)`)
  - `tests/unit/test_architecture.py`, `docs/architecture/ARCHITECTURE.md`, `tests/README.md`

## Acceptance tests (actually executed)

The G `viewport` cycle runs a whole session in a split 3D View (549×888; the other view is 1022×888) and opens a second window (1824×908) during it.

| Criterion | Evidence | Result |
|---|---|---|
| **Different viewport sizes** | Session in the smaller split view: 2D overlays use the RF region size (549×888). `Point_to_Point2D` equals Blender's `location_3d_to_region_2d` within 1e-3 px and lies inside the region. The second window's view (1824×908) is never drawn by RF: 18 draws skipped. | Pass |
| **UI scales** | Preferences resolution scale ×2 during the session: RF's DPI multiplier goes from 1.00 to 2.00 at the next redraw, without an input event, and back to 1.00 when restored. No draw errors. | Pass |
| **Shading modes** | Wireframe, Solid and Material Preview, each with and without X-ray: RF draws every time with no draw errors. | Pass |
| **Tool switching** | All 10 tools selected, 3 redraws each: no draw errors. Knife insert preview over 4 redraws: 9 cached query hits, 3 misses (first frame only). | Pass |
| **Correct depth / GPU state** | A probe handler registered after RF records the GPU state in RF's region and in a region RF does not draw. Both views are identical (`NONE`, depth write on, blend `NONE`, width 1.0). | Pass |
| **No stale overlay** | Snap marker (0.6 s) and error message (0.9 s) are shown with one timer. Both are gone after 0.8 s, and the timer unregistered itself. After exit, nothing RF registered is left. | Pass |
| **No leaked handler after exit** | In every one of the 11 G cycles, `draw_handler_add` equals `draw_handler_remove` (6/6; 8/8 in the viewport cycle with the 2 probes). After the viewport cycle, the registry is empty. The B test removes everything on unregister (`remove_all`), including timers and a handler whose removal fails. | Pass |
| **Error feedback** | Injected failing action: rolled back, and the viewport message reads *"gui test: failing viewport action" failed and was undone*. | Pass |
| User state | Split view closed after the cycle; 3D View settings, objects, meshes and prefs equal the oracle. | Pass |

**Totals:**

| Suite | Result |
|---|---|
| U | 54 pass (12 new), 6 xfail |
| B | 135 pass (12 new), 1 xfail |
| G | 11/11 (new: viewport) |
| Comparison with the M08 baseline | No regressions, no fixture changes; timing differences are only on millisecond-scale measurements. |

**GUI stability (repeated runs):**

| Code | Runs | Result |
|---|---|---|
| M08 | 3 | **1 Blender crash** (emergency save inside drawing) |
| M09 before the save fix | 3 | 2 crashes |
| M09 after the fix | 7 | 6 pass, **0 crashes**. 1 run ended a session early because of the RF3 UI-engine error below. |

## Limitations and remaining issues

- **RF3 HTML UI engine (pre-existing, not fixed).** When an alert dialog is built while an exception is being handled, the layout sometimes runs on elements whose styling was deferred (`'UI_Element' object has no attribute '_style_cache'` or `_dynamic_full_size` is `None`). RF then ends the session. Before this milestone the same chain ended in the crash above; now the session ends cleanly. The UI engine is slated for replacement with the RF3 modal UI (see ARCHITECTURE debt), so it is not patched here.
- **Overlay color overrides have no editor in the Options dialog yet.** They are set through the option (the persisted options file or Python). The color theme selector works as before.
- **Not every tool computation was moved out of draw callbacks.** Nearest-element queries are cached, but other per-frame tool code (e.g. Strokes counters, Contours previews) is unchanged. Moving it belongs to the tool milestones.
- **Error feedback in the viewport** covers rolled-back actions. Other errors still use RF's alert dialog.
- **Removing handlers on unregister does not end a running modal session.** It stops all drawing and timers; the modal ends at its next event.
- **Pixel-level appearance is not verified** (marker and message look, antialiasing): manual check V.

## Not verified

- Real HiDPI displays: OS DPI was not changed. The Blender UI scale ×2 exercises the same `system.ui_scale` path.
- Rendered shading mode: not run, to keep the GUI test fast. EEVEE material preview was run.
- Blender versions other than 5.2.3.

## Remaining bugs

Unchanged: RF3-010, RF3-013, RF3-014, RF3-015, RF3-016, RF3-019, and RF3-017 (by design). New, documented above: the RF3 UI-engine layout failure during alerts.

## Git

Committed on `m09/viewport` and merged into `main` (fast-forward).

## Status: **COMPLETE**

All acceptance tests pass: viewport sizes, UI scales, shading modes, tool switching, and no stale overlay or leaked handler after exit. The remaining issue lies in RF3's HTML UI engine, is not caused by this milestone, and now ends the session instead of crashing Blender.
