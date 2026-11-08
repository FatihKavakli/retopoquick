# Milestone 16A: Critical Tool, Topology and Performance Pass

Branch `milestone-16a-critical-tool-pass` (from `main` after M17).

## 1. Performance audit (profiled before changing anything)

New profiling script: `tests/gui/gui_profile_ui.py`.
- **Scene:** UV-sphere source with ~130k faces, and a 10k-vertex target with a Mirror modifier.
- **Measured per UI action:** the action itself plus the two redraws after it.
- **Actions:** every mirror axis on/off in every display mode, every display mode, every tool switch, and option changes.
- **Options:** `RF_UI_PROF=1` prints a cProfile; `RF_UI_ONLY` / `RF_UI_PROF_ONLY` select actions.
- **Regression role:** it is part of the run as a pass/fail check, with a budget of 400 ms per action plus two redraws.

Findings (shared causes, not one per tool):

| # | Problem | Root cause | Fix | Before | After |
|---|---|---|---|---|---|
| 1 | Tool switch / hover queries slow (Patches 418 ms, Loops 173 ms in the switch alone) | `_generate_accel_data_struct` ran `filter_is_valid` over every vertex, edge and face set on **every call** even when nothing had to be rebuilt (237k validity checks in one tool switch) | filter once per target version (`rf_target.py`) | tool switch + 2 redraws (no profiler): PolyPen 435, Strokes 359, Contours 301, Tweak 251, Relax 290, Select 312, Loops 597 ms | 281, 211, 216, 190, 186, 188, 179 ms |
| 2 | Mirror axis toggles / display mode switches freeze with Edge / Face display | each change of mode or axes re-read every source (`to_mesh` of 130k faces + arrays) | source triangle arrays cached per source set and transforms; each (mode, axis) result cached (`rf_drawing.py`) | axis on 240–270 ms, mode switch 250–260 ms | 65–120 ms (first use of a (mode, axis) pair computes it once) |
| 3 | Every interactive drag writes the whole mesh each redraw | `RFTarget.clean()` wrote BMesh → Blender mesh on every redraw while dragging (M16 fixed it only for Tweak) | `set_accel_defer(True)`, which every drag already calls, now also defers the write. The mesh is written once when the drag ends; the session-end flush ignores a deferral left on by an interrupted drag; an undo restore takes the current state (`rf_target.py`, `retopoflow.py`, `rf_undo.py`) | n/a | applies to all tools' drags (Contours grab / rotate, PolyStrips, Patches move, Select, G / R / S, ...) |
| 4 | **The big freeze**: a tool switch took 17.7 s (and 11.5 s in the first full run); the same freeze follows a mirror axis toggle | after a target / mirror / view change the visibility acceleration structure is rebuilt by the **first** query, whatever triggers it. `Accel2D` projected every vertex again for each of its ~9 uses (own entry, ~4 edges, ~4 faces) and for every mirror image, each projection doing several bpy attribute lookups (2.7 M of them: 20.7 s of 22 s). The visibility raycasts were also redone when only the mirror changed | (a) `point2D_symmetries_fast`: the view and reflections read once per build, each position projected once (`rf_target.py`); (b) per-vertex images computed once per `Accel2D` build, bbox in one min / max pass (`maths_accel.py`); (c) visibility sets reused when only the mirror changed (`rf_target.py`) | forced rebuild 22 030 ms; tool switch 11–18 s when it landed on it | forced rebuild 1 740 ms; after a mirror toggle 1 068–1 625 ms |
| 5 | Mirror Y on ~240 ms | the "Bad Target Symmetry" alert dialog: the test target crosses the Y plane, so the warning is legitimate | kept (UI dialog cost, not geometry) | 330 ms | ~230 ms |

- **Ordinary option changes** (brush radius, brush mode, relax method, alpha, ...): already ~100 ms, the same as an idle redraw. `replace_opts` returns early when nothing changed, so they rebuild nothing.
- **Tool switching:** the remaining ~100 ms is CookieCutter laying out the new options panel once, in the first redraw.

## 2. Tool changes

### Mirror
- **Problem:** freezes on axis toggles and display-mode switches.
- **Implementation:** source arrays and per-(mode, axis) geometry are cached; all display modes are kept.
- **Files:** `rf/rf_drawing.py`.
- **Tests:** `gui_profile_ui.py`; `gui_tweak` / `gui_relax` mirror phases; earlier mirror tests.

### PolyStrips
- **Problem:** overlap was simply rejected, and face-less edge topology was ignored.
- **Implementation (`polystrips_ops.py`):**
  - The requested strip is tried first, then the nearest valid alternatives, each validated: end detached, start detached, both detached, width ×0.75 / ×0.5, placed beside the faces it would overlap (alongside their boundary, on the far side), stopped before the collision.
  - A stroke crossing faces in its middle builds its longest free part instead of being refused.
  - Element references are re-resolved by world position between attempts, because an undo replaces the BMesh.
  - Nothing invalid is created. If no alternative is valid, the error is shown as before.
- **Edge-only topology (`polystrips_ops.py`, `strip_ops.py`):** wire (face-less) edges are attachment edges and alongside chains, like boundary edges.
- **Tests:** `gui_polystrips_hotfix.py`, now 27 scenarios including:
  - an overlapping parallel stroke builds the strip beside it;
  - edge-only cases A (wire chain continued), C (wire chain beside faces, both sides) and D (strip started on a single wire edge);
  - all HOTFIX 13A scenarios (start positions, duplicates, mirror crossing).

### Strokes
- **Closed shapes (`stroke_ops.closes`):** a stroke is closed when its ends are close **relative to its own size**: `gap ≤ max(brush radius, 0.15 × length)`, and it goes away from its start. The loop follows the drawn shape: circle, oval, rounded rectangle, irregular. A C shape stays open.
- **Shift = precise circle:** Shift held when the stroke ends makes a mathematically clean circle (`circularize` amount 1), for a new loop or a loop extrusion. The brush widget no longer ends the stroke when Shift is added mid-drag.
- **Local continuation (`stroke_ops.rail_span`):** the stroke is projected onto the chosen selected strip. Only the edges it runs along are extruded, so a short stroke beside a long selection continues a short piece.
- **Bug found:** the strip choice transformed the RF-wrapped vertices (already in world space) to world space a second time (since M13). Fixed.
- **Files:** `rfmesh/stroke_ops.py`, `rftool_strokes/strokes_insert.py`, `rfwidgets/rfwidget_brushstroke.py`.
- **Tests:**
  - B `TestShapeRecognition`: circle, oval, rounded rectangle and irregular loops with 0–8 % gaps close; C shape, line and scribble stay open; rail span.
  - G `gui_strokes_hotfix.py`: 12 scenarios, the 5 HOTFIX ones plus 7 new.
- Direction stays screen and topology based (HOTFIX 13A); no world axes are used.

### Patch
- **No solution text:** the viewport shows the topology (edges, faces, new vertices, poles) and only a short strategy label `name (i/n)`. The full description stays in the options panel.
- **Ghost preview:** the analysis cache was keyed on `id()` of transient Python proxies; ids are reused, so stale previews appeared. It is now keyed on `hash()` (the element's C pointer) plus the target version.
  - After a commit, no preview is shown for the selection it left, until the selection changes.
- **Strategies:** a new **INSET** strategy (a ring of quads along the boundary, then the inner loop filled) is offered next to GRID for even closed loops.
  - **Shift + Wheel** cycles the strategies; the preview updates at once.
  - Keymap: `strategy next / prev`, registered in the keymap editor. Shift + Wheel was previously the segment count, which stays on +/- and Shift + Up / Down.
- **Movable transitions:** **Alt + Wheel** moves the transitions (the triangle / step positions; `offset`).
- **Direction:** a new quality term, `flow`, measures whether the new interior edges continue the surrounding edges straight across the border. It is part of the score, so the solution that follows the existing flow wins; world axes are not used.
- **Commit selection:** only the outer edges of the new patch (`patch_solver.patch_border`) are selected, not its faces. A closed set of faces has none, so nothing is selected.
- **Files:** `rftool_patches/patches.py`, `rfmesh/patch_solver.py`, `config/keymaps.py`, `rf/rf_keymapsystem.py`.
- **Tests:**
  - B (+2): border selection including the closed case; GRID + INSET both offered with flow error 0.
  - G `gui_patches.py`, 85 scenarios: strategy cycling, outer edges selected / faces not, no ghost preview after the commit, re-patching shows no stale patch.

### Contours
- **Profile (`contour_ops.section`, dense 131k-face cylinder):** WALK 37 ms, SDF 77 ms, FAST 2 ms; the source surface is built once (~270 ms) and cached.
- **Freeze:** the cost during drags was the whole-mesh write per redraw. Fixed by the shared deferral (1.3); quality is unchanged.
- **Not done:** incremental per-region contour updates.

### Relax
- M17's engine: local region, cached topology, per-stroke visibility.
- The write deferral is now shared rather than Relax-only.
- Numbers: see 3.

### Selection
- RF's move (G / drag) works on the selection's vertex set, so vertex, edge and face selections move correctly in every tool. `rf_target.get_selected_geom` is the central query the tools use; no new abstraction was added.
- **Test:** `gui_selection_move.py`: a vertex, an edge and a 2×2 face region each move exactly their own vertices by the same delta, with topology unchanged.

### Geometry (concave quads)
- **Two causes:**
  1. The Tweak guard refused any corner turning reflex, so a quad could not become concave.
  2. The drawing always split quads along v0–v2, which lies outside a concave quad whose reflex corner is v1 or v3.
- **Fixes:**
  - The guard allows one reflex corner for quads (n − 3 for n-gons) and still refuses flips and bow-ties.
  - The drawing splits through the reflex corner.
- **Files:** `rfmesh/tweak_brush.py`, `addon_common/common/bmesh_render.py`.
- **Tests:** B `test_concave_quad_is_allowed_bow_tie_is_not`, `test_concave_quad_triangulation`; G concave quad kept (one reflex corner).

### Brush visualization
- **Cause:** the dashed stroke line is exponentially smoothed (`tightness`) and lagged the cursor.
- **Fix:** the stored stroke stays smoothed, because the topology quality depends on it, but the drawn line always ends at the real cursor.
- **Files:** `rfwidgets/rfwidget_brushstroke.py`.
- **Test:** U `test_stroke_line_ends_at_the_cursor`.

## 3. Full run and regression

`python -B tests/run_all.py --gui --save-baseline m16a_baseline` (Blender 5.2.3):

| Category | M17 baseline | M16A baseline |
|---|---|---|
| U | 92 pass, 3 xfail | 95 pass, 3 xfail |
| B | 341 pass, 1 xfail | 348 pass, 1 xfail |
| G | 188 pass | 297 pass, **3 fail** |

- **New G checks:**
  - UI profile: 61 actions within budget.
  - Selection move: 5 scenarios.
  - Patches: 85 scenarios (previously 49).
  - PolyStrips: 27; Strokes: 12.
- **The 3 failures are honest budget failures:** the three "visibility accel rebuild" checks need 1.1–1.8 s against the 400 ms budget. The earlier cost was 11–22 s; see 4.
- **The other 58 UI actions are within 400 ms:**
  - mirror on / off in every display mode;
  - mode switches;
  - every tool switch: the Patches switch is now 236 ms; it was 11.5 s in the first M16A full run;
  - options.
- **`compare_results m17 -> m16a`:** no status changes, no regressions, no fixture integrity changes.
- **Previously fixed behaviour is all still tested and passing:**
  - PolyStrips start position, duplicates and mirror crossing (HOTFIX 13A);
  - Strokes neighbour continuation;
  - Patches;
  - AutoFill operator;
  - Tweak (34) and Relax (25);
  - picking, session cycles, Contours (23).
- **Relax at 10k vertices:** frame + redraw 134 ms (Steps) / 177 ms (RK4). M17 measured 183 / 269 ms; the redraw dropped from 127 to 95 ms with the shared write deferral.

## 4. Known limitations

- **Contours:** no incremental per-region contour update; the section is recomputed per drag step, which is fast enough with the cached surface.
- **Tool switch:** ~100 ms remains in the CookieCutter options-panel layout (first redraw after a switch); the UI framework was not rewritten.
- **Rebuild after a target / mirror / view change:** a 10k-vertex target with a 130k-face source still needs 1.1–1.7 s for the visibility structure. It is pure-Python binning and per-vertex occlusion raycasts; a numpy `Accel2D` was not written.
- **Patch strategies:** GRID / SPLIT / BRIDGE / LOFT / STEP / L / C / CORNER / REPLACE (M15) plus INSET. There is no RADIAL fill. Concave and split holes offer one solution, so Shift + Wheel has nothing to cycle there.
- **PolyStrips:** case B (partial quad structure) is covered by the existing attach-to-boundary scenarios, not by a dedicated test. The alternatives are tried in a fixed order of closeness and each costs one RF undo snapshot (only when the requested strip is invalid).
- **Test scene (item 44):** there is no single combined .blend. The G scripts build the listed situations: dense, sparse, islands, boundaries, curved, thin, mirror, edge-only, existing patch, loops, sharps / seams / creases, concave quad.
- **Interactive timings** are measured with scripted events; real tablet / mouse sessions were not timed.
