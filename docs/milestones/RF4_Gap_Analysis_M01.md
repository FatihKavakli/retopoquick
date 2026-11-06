# Milestone 01: RetopoFlow 3.4.11 vs 4.2.1 Feature Gap Analysis

**Baseline:** RF 3.4.11 source from `retopoflow-master.zip`, audited in [RF3_Audit_M00.md](RF3_Audit_M00.md).

**Target:** RF 4.2.1 as documented on docs.retopoflow.com/v4 (pages changelist, general, polypen, polystrips, strokes, contours, patches, tweak, relax, operators, curve_handles, faq and quick_start). `mesh_cleanup.html`, `index.html` and `table_of_contents.html` return **404**. Mesh Cleanup behavior therefore comes only from `operators.html` and the changelist.

**Scope:** analysis only. Nothing was implemented and no project file changed.

**Method:** each RF3 status comes from reading the code path that runs, not from class or operator names. File and line references point at the RF3 source. RF4 behavior is taken from the docs only. **The RF4 source code was not inspected and its license is unknown**, because no docs page states it. So the docs are used as a behavioral spec, and no RF4 code may be reused until a license is verified.

## Legend

**Status** (one per feature):

| Code | Meaning |
|---|---|
| **OK** | Already implemented correctly (matches documented 4.2.1 behavior) |
| **INC** | Implemented but incomplete |
| **UNR** | Implemented but unreliable (bug or unsafe behavior verified in code or at runtime) |
| **MISS** | Completely missing |
| **ARCH** | Requires architectural changes (cannot reach 4.2.1 behavior inside the RF3 modal design) |
| **RES** | Needs research (spec unclear, or the Blender API path is unproven) |

**Difficulty:** S (under 1 day), M (a few days), L (1–2 weeks), XL (multi-week or subsystem rewrite).

**Priority:**

| Level | Meaning |
|---|---|
| P0 | Safety, compatibility, or a blocker for everything else |
| P1 | Core 4.2.1 architecture or core tool behavior |
| P2 | Important parity |
| P3 | Polish or experimental |

**Test types:** U = pure-Python unit test, B = Blender background test (`blender -b`) with mesh-integrity checks, I = interactive or viewport test (needs a live Blender), V = manual visual check.

**Mesh-integrity checks**, written **MI** below: vertex, edge and face counts; boundary edges; non-manifold edges; duplicate vertices; degenerate faces; face orientation consistency; disconnected islands.

## Key verified facts that drive the matrix

1. **RF3 is a separate modal mode.** One `CookieCutter` operator owns the session (`addon_common/cookiecutter/*`, `retopoflow/retopoflow.py`), with its own HTML UI, keymaps, undo and drawing. RF 4.x documents its tools as **Edit Mode toolbar tools**: settings are swapped when you enter a tool and restored when you leave, and the tools use Blender's overlay, redo panel, status bar and selection. Every RF4-style behavior that depends on that integration is classed **ARCH**.
2. **Undo** is a private stack of full `RFTarget` deep copies (`rf/rf_undo.py`) and is discarded on exit. It is not Blender undo.
3. **The target is committed** by replacing the Mesh datablock on every change (`rfmesh/rfmesh.py`, `RFTarget._clean_mesh`). If the mesh data is shared, other users lose it (**UNR**, P0).
4. **Sources and target are rescaled** to a unit box (`rf/rf_normalize.py`) by writing `matrix_world`. All RF3 geometry code assumes that scaled space.
5. **Headless:** in Blender 5.2.3 background mode only the pure-math modules import (`maths`, `maths_accel`, `bezier`, `undostack`). Everything that depends on `config.options` fails at import. No tool algorithm can be tested headless today.
6. **Python 3.13 / Blender 5.x:** `RFTool.icon_id` evaluates to a bound method, observed at runtime in Blender 5.2.3.

---

## A. Platform, lifecycle and integration

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| A1 | Edit Mode toolbar integration | **ARCH** | `retopoflow.py`, `blenderregister.py` (operators `cgcookie.retopoflow_<tool>`), `cookiecutter/*` | Tools appear in the Edit Mode toolbar and work on the live edit mesh. No separate mode, no header menu. New targets come from Add > Mesh > "Retopology at Cursor/Active". | WorkSpaceTool definitions, tool keymaps, `bmesh.from_edit_mesh` workflow, Add-menu entries | XL | B1, B2, A3 | B (register/unregister in a factory session), I (tool appears in toolbar and activates) | P1 |
| A2 | Settings swap and restore per tool | **ARCH** | `addon_common/common/blender.py` `StoreRestore`/`BlenderSettings`, `cookiecutter_blender.py`; restore runs only on normal exit | On tool enter: set selection mode, selection hotkey defaults, snapping, auto-merge, retopology overlay, fade inactive, component color and size, vertex creases, object wireframes. On leaving: restore all of them. Each item can be disabled in prefs. | Per-tool enter and exit hooks for a WorkSpaceTool. Persistence that survives crashes. Per-item prefs. **The RF3 emergency bail skips `end()`** (UNR). | L | A1, B3 | B (snapshot settings, run enter and exit, assert equal), I (switch between tools, quit Edit Mode, crash recovery) | P1 |
| A3 | Blender undo and redo integration | **ARCH** | `rf/rf_undo.py`, `addon_common/common/undostack.py` (deepcopy, depth 100) | Native undo. The redo / Adjust Last Operation panel is used by PolyStrips, Strokes, Patches and the operators. | Operators with `{'REGISTER','UNDO'}` and redo properties. Removal of the deepcopy stack in native tools. | L | A1 | B (operator, then `ed.undo`, then MI equals the original; `ed.redo` gives the same counts), I (redo panel edits) | P1 |
| A4 | Settings UI in tool header, N-panel, Properties | **ARCH** | Custom HTML: `retopoflow/html/*.html`, `rftool_*/*_options.html`, `addon_common/common/ui_*` | Tool settings in the 3D View tool header, the sidebar Tool tab and the Properties Tool tab. A General Options dropdown. | `PropertyGroup` tool settings and `draw_settings`. Port of option sets. | L | A1, B3 | B (properties registered with defaults), V | P1 |
| A5 | Status-bar hotkey hints | **INC** | `rf/rf_tools.py:_update_rftool_ui` (static text via `status_text_set`) | Full hints that follow customized hotkeys (4.1.0, 4.1.2). Operation results such as Merge by Distance shown in the status bar (4.2.0). | Keymap-driven hints. Result reporting. | M | A1, A6 | I | P2 |
| A6 | Keymaps | **ARCH** | `config/keymaps.py`, `addon_common/common/useractions.py`, `rf/rf_keymapsystem.py` (custom JSON editor) | Blender keymaps. Assign Shortcut through right-click on a tool. Customizable pie, docs and report-issue hotkeys. Option to restrict hotkeys to RF mode. | Registration in `wm.keyconfigs.addon`. A conflict policy for Ctrl+LMB, Shift+LMB and Ctrl+Shift+LMB. | M | A1 | B (keymap items exist after register and are removed on unregister), I | P1 |
| A7 | Add-on preferences | **MISS** | None. Options live in JSON in the add-on folder (`config/options.py`, `save_options_to_user=False`). | Preferences for Tool Switching (each automatic setting), Selection Adjustments, naming of new retopo objects, pie-menu scope, no-source warning, Edit Mode auto-save toggle, overlay theme presets. | `AddonPreferences`, plus migration from the RF3 JSON | M | B3 | B | P1 |
| A8 | Pie menu (W) | **INC** | `rf/rf_piemenu.py`, `html/pie_menu.html` | `W` pie inside RF tools. Optionally from any tool (4.0.0, 4.1.0). More entries in 4.2.0. | A native `Menu` pie. Scope preference. | S | A1, A6 | I | P2 |
| A9 | Help, report-issue hotkeys | **INC** | `rf/rf_helpsystem.py` (in-app markdown) | F1 opens docs, F2 or Alt+F1 reports an issue (changelist) | Map to URL operators. The RF3 help renderer is not needed. | S | A6 | B | P3 |
| A10 | Edit Mode auto-save | **INC** | `rf/rf_blender_save.py` (RF3's own auto-save, backup and recovery for the modal mode) | Auto-save while in Edit Mode, using Blender's interval and location and recoverable via File > Recover (4.1.5). Can be disabled. | Timer-based save of the edit mesh. Respect user prefs. | M | A1, A7 | B (timer writes a file with the expected mesh), I | P2 |
| A11 | Retopology object creation | **INC** | `rf/rf_blender_objects.py:create_new_target`; operators `retopoflow_newtarget_cursor/active` | Add > Mesh "Retopology at Cursor" (world-oriented) and "Retopology at Active" (oriented to the active object). Naming prefs. | Add-menu entries. Naming pref. | S | A7 | B (object created at the correct matrix, in Edit Mode) | P2 |

## B. Foundations (prerequisites, not in the RF4 docs)

| ID | Feature | Status | RF3 implementation files | Target behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| B1 | Headless-testable geometry core | **ARCH** | Algorithms call `self.rfcontext.*`. Class globals in `BMElemWrapper` and `RFTool`. `config.options` imports the UI/GPU chain. | Algorithms run on a plain BMesh with explicit inputs, usable from tools, operators and tests | Context-free services (sources, snapping, projection). Options access without UI imports. | XL | B2 | U, B (import every core module headless) | P0 |
| B2 | Test harness and mesh-integrity checker | **MISS** | None. Only `addon_common/scripts/speedtest.py`. | – | `tests/unit`, a `tests/blender` runner (`blender -b --factory-startup`), an MI checker, mesh fixtures | M | – | Self-test of the checker on known-good and known-bad meshes | P0 |
| B3 | Per-user storage and manifest compliance | **UNR** | `config/options.py`, `config/keymaps.py`, `addon_common/terminal/deepdebug.py` write into the add-on folder. Network without manifest permission. | Store data in `bpy.utils.extension_path_user`. Declare `permissions`. Check `bpy.app.online_access`. | All of the above | S | – | B (no files written into the add-on dir) | P0 |
| B4 | Python 3.13 / Blender 5.x compatibility | **UNR** | `retopoflow/rftool.py:238`, `config/options.py:1103` (`@classmethod @property`), used at `blenderregister.py:466/682/995` | Runs on Blender 4.2 through 5.2 | Replace the chained properties. Audit other changes from 3.11 to 3.13. | S | – | B (import plus attribute types on 4.2 LTS and 5.2) | P0 |
| B5 | Safe target commit | **UNR** | `rfmesh/rfmesh.py` `_clean_mesh` (`meshes.remove(prev_mesh)`); `validate()` in `__setup__` | Never destroy or rewrite user data implicitly | Write in place or use the edit mesh. No implicit `validate()`. | M | – | B (linked-duplicate fixture: after a session the other user still has its mesh; MI unchanged) | P0 |
| B6 | No modification of source objects | **UNR** | `rf/rf_normalize.py` (`matrix_world` scaling; average-ratio restore; double-scales parented sources) | Sources untouched (rule 14). Scale-independent behavior is achieved in computation. | Remove normalization from new code paths. In RF3, make restore exact. | L (RF3) / part of B1 | B1 | B (matrices bit-identical after a session and after an emergency bail) | P0 |
| B7 | Thread-safe rendering data | **UNR** | `rfmesh/rfmesh_render.py` (`ThreadPoolExecutor` reads BMesh; executor never shut down) | – | Main-thread gather, or a copy before threading | S | – | B (no executor leak), I | P0 |

## C. Source geometry, snapping and filtering

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| C1 | Source discovery | **INC** | `rf/rf_blender_objects.py:is_valid_source` (visible mesh with polygons, not the active object, outside local view) | Any visible mesh that is not the active retopo object. **Curves and NURBS with evaluated faces** (beta 7). Hidden or other-scene objects excluded. | Non-mesh sources. A live update when visibility changes. | M | B1 | B (scene fixtures: hidden, other scene, curve with faces, GN without output (crash fix in 4.1.0)) | P1 |
| C2 | Source BVH cache | **INC** | `rfmesh/rfmesh.py:RFSource` (evaluated BMesh, triangulated, per-session; cache disabled with `if False:`) | A persistent "source object cache" (4.2.0) that can be managed manually for Contours Walk. Works at very high polycounts (FAQ: PolyPen smooth around 50M polys). | Cache keyed by depsgraph updates. Avoid Python per-vertex loops (`foreach_get`, `BVHTree.FromObject`). | L | B1 | B (cache invalidated after a modifier change; timing benchmark at 1M/5M tris) | P1 |
| C3 | Raycast and nearest snapping to sources | **INC** | `rf/rf_sources.py` (`raycast_sources_Ray`, `nearest_sources_Point`, backface push), `rfmesh.raycast/nearest` | RF snapping: pixel-distance merge (scale-independent), recalculate normals when needed, auto switch between screen and world space, Face Project and Face Nearest auto method during transforms (4.1.6) | Screen/world switching. Auto projection method. Object-space math without normalization. | L | B1, B6 | U (projection math), B (snap points lie on the source within tolerance), I | P1 |
| C4 | Source filtering | **UNR** | `rf/rf_sources.py:get_rfsource_snap` reads `snap_sources`. The setters reference the undefined `RFContext_Sources` (NameError). No UI anywhere. | Limit snapping to a specific object, a collection, selected objects, or outliner-selectable objects (4.0.2, 4.1.6) | The whole feature (the RF3 hook is dead code) | M | C2, A4 | B (snap ignores filtered objects) | P2 |
| C5 | Blender native snapping mode | **ARCH** | None (RF3 bypasses Blender transform) | "Source vertex snapping" or native transform: snaps to source verts and edges, edge slide, constraints. Disables source filtering. | Native transform integration | M | A1 | I | P2 |
| C6 | CAD / source feature snapping | **MISS** | None | Experimental "Source Feature Detection": snap to sharp angles, creases, seams, marked-sharp edges while grabbing, brushing or creating (4.2.0). Can be slow. | Feature-edge extraction, an edge BVH, a snapping priority rule | L | C2, C3 | U (feature extraction on a cube or bevel fixture), B | P3 |
| C7 | Alt+B clip region respect | **MISS** | No use of `region_3d.use_clip_3d` or clip planes | All RF tools respect Alt+B clipping (4.2.0) | Clip test in hit-testing and creation | S | C3 | B (points outside clip are rejected), I | P2 |
| C8 | Occlusion and visibility for selection | **INC** | `rf/rf_sources.py:gen_is_visible` (a raycast per vertex on every accel rebuild) | Fast selection under high polycounts. Edges between visible and hidden faces count as boundaries (4.0.0). | GPU or depth-buffer visibility, or a cached approach | L | A1 (native selection may replace it) | B (benchmark), I | P2 |
| C9 | Symmetry, mirror panel | **INC** | `rfmesh/rfmesh.py` (mirror wrapper, `symmetry_real`, `check_symmetry`), `rf/rf_target.py` (apply, flip bad), options `symmetry view/effect/mirror input`; **Mirror and Displace modifiers are auto-added and never removed** (UNR) | Mirroring panel with quick actions (beta 3). Mirror merge distance (4.1.0). PolyStrips and Strokes mirror options (4.0.0). Drawing across the symmetry line in PolyPen, Contours and PolyStrips (beta 5). Symmetry-side selection. | Panel. Per-tool mirror options. Drawing across the line. Do not inject modifiers silently. | L | A4, tools | B (verts on the plane stay on it; no wrong-side verts after operations), I | P1 |
| C10 | Hidden geometry | **INC** | `fn_is_valid_revealed` filters, `rf_target.hide_*`/`reveal_hidden` | Hidden geometry excluded everywhere. Performance improved with hidden parts (3.4.5). Hidden-face boundaries respected by brushes (4.0.0). | Native hide integrates naturally once A1 lands | S | A1 | B | P2 |

## D. Selection behavior

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| D1 | Blender selection paradigm | **ARCH** | Own selection: `rf/rf_fsm.py` (all, invert, linked, path, smart paint), `rftool_select/select.py`, per-tool select states | LMB click or drag selects (empty click clears). Box (B), lasso (Ctrl RMB), Shift LMB toggle in brush tools. Alt+LMB or double-click loop select. Shift+Ctrl+LMB shortest path with Fill Region off. Preferred selection mode per tool. | Use native select operators. Keymap overrides. | L | A1, A6 | I (a script for each mapping), B (operator-level path and loop results) | P1 |
| D2 | LMB-drag fallback to active selection tool | **MISS** | – | Drag away from geometry runs the active toolbar select tool (box, lasso or paint). Changed with Alt W. Can be disabled. (4.2.0) | Whole feature | M | D1 | I | P2 |
| D3 | Loop select delimiters (5.1+) | **MISS** | – | Loop selection stops at inner corners by default on 5.1+ (4.1.0). Pref under Selection Adjustments. | Whole feature | M | D1, A7 | B (loop result on a fixture with an inner corner) | P3 |
| D4 | Symmetry-side selection | **INC** | Mirrored side not selectable (`faq.md`) | Not specified in the v4 docs | – | – | – | – | **RES** |

## E. Tools

### E1. PolyPen

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| E1.1 | Insert modes | **INC** | `rftool_polypen/polypen.py:141-147`, `polypen_insert.py:175-249` (Tri/Quad, Quad-Only, Tri-Only, Edge-Only) | Tri/Quad, Quad, Triangle, Edge, **Vertex** | Vertex-only mode. Native operator plus redo. | M (on the native shell) | A1, A3, C3, B1 | B (each mode from scripted clicks: expected v/e/f counts, no degenerate faces, consistent normals, MI), I | P1 |
| E1.2 | Fill quad between two edges and `F` | **INC** | `polypen_insert.py` (quad from selected edge plus a new or nearest vertex) | Select an edge, Ctrl+LMB a second edge to fill a quad. Blender `F` also works. | Edge-to-edge fill. `F` passthrough. | S | E1.1 | B | P2 |
| E1.3 | Knife in PolyPen | **INC** (separate tool) | RF3 PolyPen only splits a *selected hovered edge* (`polypen_insert.py:175-176, 471-478`). Full knife is the separate **Knife** tool (`rftool_knife/knife_insert.py`, `_get_crosses`, automerge, snap). | Ctrl+LMB, then keep Ctrl+LMB on the same island: multi-face cuts, **Knife Loops Cuts**, **Knife Junctions** (auto quads), **Knife Constrain**, start from an interior vertex (4.2.1 fix), extrude-vs-knife decision (4.2.0) | Merge the knife into PolyPen. Loop-cut, junction and constrain logic. | L | E1.1 | B (cuts on grid fixtures: counts, no n-gons when Junctions is on, MI), I | P1 |
| E1.4 | Tweak (LMB drag) and Tweak Loops | **INC** | `polypen.py` move states (grab and move after select) | LMB drag tweak like Blender's Tweak tool. Optional Tweak Loops (loop select and slide, 4.1.6). Shift for small increments (4.0.0). | Tweak Loops, precision modifier | M | A1, D1 | I | P2 |
| E1.5 | Curve handles in PolyPen | **MISS** | – | Available via Alt C (Curve handles page) | See H1 | – | H1 | – | P3 |

### E2. PolyStrips

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| E2.1 | Draw strip, attach to faces and edges, closed strips | **INC** | `rftool_polystrips/polystrips_ops.py:new_brushstroke` (snaps the stroke to visible edges and faces, cyclic detection at 151-270) | Ctrl+LMB drag. Attaches to faces at start and end. **Sides attach to adjacent boundary edges** (4.2.0). Closed strips. | Side attachment along boundaries | M | A1, C3 | B (strip from a fixture: quad-only, count equals segments, attached verts merged, MI), I | P1 |
| E2.2 | Width / size method | **INC** | Width = brush radius (`'polystrips radius'`) | Size Method: follow snapped faces (**Snapped**, default), brush size, or fixed world distance. Width preview while Ctrl is held. | Snapped and Fixed methods, preview | M | E2.1 | B | P2 |
| E2.3 | Segments and width after drawing (Ctrl/Shift scroll, redo) | **INC** | `polystrips_ops.py:setup_change_count/change_count` (increase or decrease count keys, repeatable undo) | Ctrl+Scroll segments, Shift+Scroll width, any time on unconnected strips. Adjust Last Operation panel with Split Angle. Standalone operator outside RF. | Width adjust, redo panel, Split Angle, standalone op | M | A3, E2.1 | B (resample counts), I | P1 |
| E2.4 | Curve handles | **INC** | Bézier control via `polystrips.py` states move handle, rotate, scale and move all (`CubicBezierSpline`) | Handles on by default. V toggles vector (inserts a corner). Alt drag adjusts width. Shared curve-handle system. | V toggle, corner insertion, width-by-Alt, unification with H1 | M | H1 | I, B (handle edit then resample) | P2 |
| E2.5 | Proportional editing | **MISS** | – | Supported (beta 1) | – | M | A1 | I | P3 |
| E2.6 | Mirroring | **INC** | Generic symmetry clamp only | PolyStrips mirror options. Drawing across and along the symmetry line. | Per-tool options | M | C9 | B | P2 |

### E3. Strokes

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| E3.1 | Edge Strip, Loop | **OK (behavior)** / **ARCH (shell)** | `rftool_strokes/strokes_insert.py:create_strip`, `create_cycle` | Edge Strip and Loop. Loop has a "Circle" redo option. | Circle option, redo panel | S | A3 | B (counts, closedness, MI) | P1 |
| E3.2 | Equals Strip / Equals Loop | **INC** | `extrude_equals`, `extrude_cycle` | Equals Strip, plus the matching-vertex variant. Equals Loop inside or outside a selected loop. | Matching-vertex variant. Verify the inner and outer loop case. | M | E3.1 | B | P1 |
| E3.3 | L and C (U) strips | **INC** | `extrude_l`, `extrude_u` (selected via the `stroke()` dispatcher at lines 202-219) | L Strip and C Strip (two sharpest angles become corners) | Corner choice by sharpest angle (needs verification against `extrude_u`) | M | E3.1 | B | P1 |
| E3.4 | T Strip, T Loop | **MISS** | `extrude_t` (line 542) **only alerts** "T-shaped extrusions are not handled, yet" | T Strip with Extrapolation Flat or Adapt. T Loop bridges inward or outward. | Whole feature | L | E3.1 | B | P2 |
| E3.5 | I Strip (bridge) | **MISS** | – | Bridge from a selected-edge vertex to another vertex. Alt+Scroll shifts the bridge. | Whole feature | L | E3.1 | B | P2 |
| E3.6 | Count methods | **INC** | Options `strokes span insert mode` Brush Size and Fixed, `strokes span count` | Fixed (0 allowed), Brush, **Average** (default since beta 1), **Length** (world spacing) | Average and Length; Fixed=0 | M | E3.1 | U (count functions), B | P1 |
| E3.7 | Smoothing, Spacing, Stabilize | **MISS** | – | Smoothing (Equals and I), Spacing near ends, Stabilize (beta 2) | All | M | E3.2, E3.5 | U, B | P2 |
| E3.8 | Auto-merge sides into nearby geometry | **INC** | Options `strokes automerge`, `strokes merge dist` (pixels); `mergeSnapped` internal (todo says to remove it) | Span sides snap to nearby connected verts without overlapping (4.2.0). Brush merge-distance control. | Reliability rework | M | E3.1 | B (no duplicate verts after a fill; MI) | P1 |
| E3.9 | World-space projection | **ARCH** | Projections are done in screen space through the 2D accel | Strokes project in world space (4.2.0 fix for spacing and redo) | Requires native redo and object-space math | M | B1, A3 | B (same counts after redo at different view zooms) | P1 |
| E3.10 | Curve handles | **MISS** | – | On by default, V toggles, Alt C | See H1 | – | H1 | – | P2 |
| E3.11 | Mirroring and symmetry line | **INC** | Generic symmetry clamp | Strokes respects the symmetry line, with options for behavior and mirrored side (beta 4) | Options | M | C9 | B | P2 |

### E4. Contours

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| E4.1 | Walk method (plane cut by face crawl) | **INC** | `rftool_contours/contours_ops.py:new_cut`, `rfmesh.plane_intersection_crawl`, non-manifold warning (lines 328-332) | Walk: accurate, exact corners on hard surface, slow on dense meshes, needs manifold | Insert modes: new loop, loop-cut-style insert across existing geometry, connect to the selected loop. Exposed source cache. | L | C2, A1 | B (cylinder and torus fixtures: loop count equals spans, closed loop, verts on surface within tolerance, MI) | P1 |
| E4.2 | Fast method | **MISS** | – | Raycast to find the volume center, then raycast outward. Sample Width, Ray Depth, Refinement. | Whole method | L | C2 | B | P2 |
| E4.3 | SDF method | **RES** | – | Distance-field walk: Grid Size, Subdivisions. Handles flipped normals, split edges, overhangs. | Whole method, plus research into an SDF approach that is fast enough in Python and Blender | XL | C2 | U, B (benchmark) | P3 |
| E4.4 | Spans, cuts, count adjust | **INC** | `change_count` for loops and strings; `fill()` bridges **only 2 loops with equal counts and no in-between cuts** (`contours_ops.py:354-375`) | Spans for unconnected loops. Cuts interpolated during extrusion. Ctrl+Scroll after extruding (4.2.0). Max span count increased. | Cuts, interpolation | M | E4.1 | B | P1 |
| E4.5 | Twist | **INC** | `rotate screen` and `rotate plane` states | Shift+Scroll or Alt T twist (4.2.0) | Hotkey and redo integration | S | E4.1 | B (vertex order shift) | P2 |
| E4.6 | Curvature, Space Evenly, Refinement | **MISS** | `contours uniform` option only | Curvature and Space Evenly control point placement. Refinement for SDF and Fast. | All | M | E4.1 | U, B | P2 |
| E4.7 | Tweak Loops (slide) default on | **INC** | `grab` state slides contours | Loops mode on by default (LMB drag slides loops) | Native slide | M | A1 | I | P2 |

### E5. Patches and AutoFill

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| E5.1 | Patch preview and accept | **INC** | `rftool_patches/patches.py` (`_recompute`, previz, `fill_patch`; accept via `fill`) | Preview on selection. Accept with F, Enter or Ctrl+LMB. F with no preview falls back to Blender Make Edge/Face. Smooth option. Redo panel. | Fallback, Smooth, redo, Ctrl+LMB accept | M | A1, A3 | B, I | P1 |
| E5.2 | Corners | **INC** | Angle-based corners (`'patches angle'` = 120); manual corner toggle via action | Draggable yellow corner dots. Ctrl+LMB toggles. Esc or Reset Corners. Split Angle. Single-corner display (4.2.1 fix). | Dragging corners, reset | M | E5.1 | I | P2 |
| E5.3 | L, Bridge (parallel), C shapes | **INC** | Only these plus rectangle are supported, and they **require equal opposite counts** (`help/patches.md`, `patches.py:align_strips`) | Same shapes plus **mismatched counts via Solution and Offset**. Quads preferred, then n-gon or triangle fallback (highlighted). Ctrl or Shift scroll to cycle. Notched shapes and smooth interpolation (4.2.1). | Mismatched-count solver, fallbacks, cycling | XL | B1 | U (solver on boundary fixtures: all faces quads when solvable, else highlighted), B (MI, no overlaps) | P1 |
| E5.4 | Corner verts to quad, Straight-edge step | **MISS** | – | Corner Vertices make a quad. Straight Edges step outward (Ctrl or Shift scroll for steps and width). F2-like behavior. | Whole features | M | E5.1 | B | P2 |
| E5.5 | Holes, Lofts | **MISS** | – | Fill closed boundary loops. Loft between two facing closed loops with cuts and twist. Multi-loop lofting (4.2.1). | Whole features | L | E5.3 | B | P2 |
| E5.6 | Pole control points | **MISS** | – | Draggable control point at poles | Whole feature | M | E5.3 | I | P3 |
| E5.7 | AutoFill operator (F, outside RF) | **MISS** | – | Tap F to auto-fill. Hold F for interactive preview. Works outside RF via the context menu and the Edge and Face menus. Redo has solve type and corner angle (4.2.1). | Operator wrapping the solver | M | E5.3, A3 | B (operator on fixtures, then undo), I | P1 |

### E6. Tweak and Relax brushes, pinning and masking

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| E6.1 | Tweak Grab | **OK (behavior)** / **ARCH (shell)** | `rftool_tweak/tweak.py` (modes `snap` and `raycast`, radius, falloff, strength, 4 presets) | Grab, like G with falloff | Native brush tool, F, Shift F and Ctrl F, `[` `]` | M | A1 | B (scripted stroke: displaced verts stay on the source; untouched verts unchanged) | P1 |
| E6.2 | Nudge, Nudge Loops (Alt), Pinch/Magnify | **MISS** | – | Nudge is the default (4.2.0). Loops mode with Alt. Pinch and Magnify. | All | M | E6.1 | U (displacement fields), B | P2 |
| E6.3 | Relax core | **INC** | `rftool_relax/relax.py:relax_3d` (forces: edge length, face radius, face sides, face angles, straight edges, flipped-face correction; steps; force multiplier). **`relax_2d()` is an empty stub** (not exposed in UI). | Method **Steps** or **RK4**. Iterations. Strength. Average Edge Lengths, Face Radius, Face Angles, Face Lengths. Straighten Edges. Correct Flipped Faces. **Equalize Faces**. **Laplacian smoothing (default on)**. **Auto substeps**. Movement limit as % of radius. Much faster (4.1.x, 4.2.0). | RK4, Equalize, Laplacian, Auto, limit, performance (vectorized) | L | B1 | U (relax on planar grids converges and does not flip faces), B (benchmark), MI | P1 |
| E6.4 | Masking | **INC** | Options `{tweak,relax} mask boundary/symmetry/occluded/selected` (include, exclude, slide, maintain, only, all); `tweak.py:142-166`, `relax.py:211-240`. **Bug:** `tweak.py:203-204` overwrites `opt_mask_boundary` with the symmetry option and then with the boundary option, so the symmetry mask is unused in `move_doit`. | Boundary: Exclude, Slide, Include. Selected: Exclude, Only, All. Transform checkboxes Corners, Seams, Sharps, Creases, Pinned, Occluded. **Shared between Tweak and Relax.** One island at a time by default. Concave corner masking. Slide along seams, creases and sharps (4.1.6). | Corner, sharp and crease masks; sliding along features; island limit; sharing | M | E6.1, E6.3 | B (masked verts unchanged; slid verts stay on their feature edge) | P1 |
| E6.5 | Pinning | **INC** | Int layer `'pin'` (`rfmesh.py:RFTarget.layer_pin`), `pin_selected` and unpin ops, `pin seam` option, `RFVert.co` setter ignores pinned verts | **Vertex crease attribute** as pins. Shift P and Alt P. Pins affect brushes only (transforms still move pinned verts). Interpolated pins can be unpinned (4.1.2). Pinned skipped by Cleanup. Can be disabled in prefs. | Crease-based storage and migration of the RF3 `pin` layer. Transforms must ignore pins. | M | A1 | B (pin, then brush, then pinned unchanged; then transform moves it) | P1 |
| E6.6 | Pen pressure | **MISS** | `eventhandler.py` documents pressure; brushes do not use it | Pressure-sensitive Tweak and Relax (4.1.0) | Map `event.pressure` to strength or radius | S | E6.1 | I | P3 |
| E6.7 | Quick brushes (Shift drag Relax, Ctrl+Shift drag Tweak) | **INC** | `quick_shortcut` on Relax and Tweak (`relax quick`, `tweak quick`) and the `quick switch` FSM state. **Bug:** `rf_tools.select_rftool` typo `rftool_return`. | From any RF tool: Shift+LMB drag Relax, Ctrl+Shift+LMB drag Tweak (beta 4) | Native implementation, typo fix | S (fix) / M (native) | A1 | I | P2 |

### E7. Knife and Loops (RF3-only tools)

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| E7.1 | Knife tool | **INC** → fold into E1.3 | `rftool_knife/knife*.py` | No standalone Knife tool. Knife is part of PolyPen. Blender K plus Mesh Cleanup snap is suggested. | Merge into PolyPen. Keep RF3 Knife until then (do not remove silently). | – | E1.3 | – | P2 |
| E7.2 | Loops tool (insert, slide) | **INC** → becomes "Tweak Loops" | `rftool_loops/loops*.py` | No Loops tool. Loop slide becomes Tweak Loops in PolyPen, Strokes and Contours. G during transform slides verts and edges (4.1.6). | Tweak Loops. Keep RF3 Loops until then. | M | A1 | I | P2 |

## F. Curve handles, mesh cleanup, standalone operators

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| H1 | Shared curve-handle system | **INC** (PolyStrips only) | `addon_common/common/bezier.py` (`CubicBezierSpline`), PolyStrips states | Shared across non-brush tools. Alt C toggles. Edge paths, face paths and face patches. Endpoints, corners (vector), smooth (auto), aligned. V swaps the type. Alt drag scales, Alt+Shift drag rotates. Corner angle and point count in Tweaking. Proportional editing. | A generalized subsystem | XL | B1, A1 | U (spline fit and resample), B, I | P2 |
| F1 | Mesh Cleanup | **INC** | `rf/rf_target.py`: push-then-snap (selected or all), remove doubles (selected or all), flip and recalculate normals; options dialog "Target Cleaning". Each push-snap creates **2 undo steps** (it calls `recalculate_face_normals`, which pushes again). | Clean Up in tool settings and the W pie, for all or selected verts: snap to nearest source, merge by distance, recalculate or flip normals, fill holes, delete loose, interior faces or n-gons, triangulate concave, non-planar or n-gons. **Presets.** Pinned skipped by default. Faceless-edge deletion off by default. (The `mesh_cleanup.html` page is 404; spec from `operators.html` and the changelist.) | Fill holes, delete ops, triangulate ops, presets, pin skip, one undo step | M | B1, A3 | B (fixtures per step; MI before and after; pinned verts unchanged) | P1 |
| F2 | Relax operator (Shift R) | **MISS** | – (only the brush) | Works on a selection outside RF. Masking. Snapping: Original Mesh or objects, including edge attributes. Shaping: Preserve Volume, Interpolate Loop Curvature, Slide Edges. Proportional editing. | Whole operator | M | E6.3, C3 | B (operator plus undo; MI; verts on the source) | P1 |
| F3 | Even (Shift Alt R) | **MISS** | `smooth_edge_flow` (`rf_target.py:1021`) is related but different | Even spacing for loops (curve fit, Smooth Loops linear or cubic), faces (Equalize), edges. Keep sharp angles. Snapping options. | Whole operator | M | B1, C3 | U, B | P2 |
| F4 | Twist Loops (Alt T) | **MISS** | Contours rotate states only | Detects cross-section loops and twists each one. Retain Shape. Works through poles. Proportional editing. | Whole operator | M | B1 | B | P2 |
| F5 | Edit as Curve (Alt C) | **MISS** | – | Bézier handles on any selection outside RF. Axis and plane locks. | Operator on H1 | M | H1 | I | P3 |
| F6 | Rotate Topology (Alt R) | **MISS** | – | Rotates the topology of selected faces (4.1.0) | Operator. Check whether Blender's built-in `mesh.edge_rotate` covers part of it (**RES**). | S | A3 | B (counts unchanged; edge set rotated) | P2 |
| F7 | Diamond Bevel (Ctrl Alt B) | **MISS** | – | Creases a junction as a 2-segment bevel with triangles dissolved. Flatten options (names not documented). | Operator. Option spec is incomplete (**RES**). | M | A3 | B | P3 |
| F8 | Adjust Loop Count | **MISS** | PolyStrips and Contours count change are tool-internal | Resample vert or edge count on free strips (operator) | Operator | M | E2.3 | B | P2 |
| F9 | Smooth edge flow | **INC** (RF3-only) | `rf_target.py:smooth_edge_flow` | Superseded by Even and Relax. Keep until replaced. | – | – | F3 | B | P3 |
| F10 | Rip edge | **INC** (RF3-only) | `rf_fsm.py:rip` (one edge only; no verts) | Not documented in v4 | – | – | – | – | **RES** |

## G. Viewport overlays and drawing

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| G1 | Retopology overlay | **ARCH** | Custom GLSL target rendering (`rfmesh/rfmesh_render.py`, `addon_common/common/shaders/*`), alpha above and below, split visualization | Blender's native retopology overlay with offset in the tool header. Theme presets (default "Blue", or "Blender"). Vert size 4 px and edge size 2 px settings. Fade inactive. Theme restored on exit (4.1.9). | Use `overlay.show_retopology` and `retopology_offset`. Theme swap and restore. | M | A2 | B (overlay and theme values set and restored), V | P1 |
| G2 | Tool previews (strokes, previz, brushes, handles) | **INC** | Per-tool `draw_post2d/post3d`, `rfwidgets/*`, `addon_common/common/drawing.py`. **Rotate viz is shadowed** by the duplicate `draw_rotate_post2d` (`rf_fsm.py:487/577`). | Previews for each tool (PolyStrips width preview, Patches preview, curve handles, brush circle with `[` `]`) | Re-host the draw handlers per WorkSpaceTool. Fix the shadowed viz. | M | A1 | V, I | P1 |
| G3 | GPU backend coverage | **RES** | `GPUShaderCreateInfo` with custom GLSL; legacy `bgl` branches | Wire and solid mirror display fixed in 5.0 and 5.2 (changelist). Overlay memory-leak fix (4.1.0). | Verify on Vulkan and Metal. Drop `bgl`. | M | G2 | I (OpenGL and Vulkan) | P2 |
| G4 | Region takeover (hide panels, darken spaces) | **UNR** (vs. 4.x) | `cookiecutter_ui.region_darken`, `BlenderSettings.panels_hide` | Not part of RF4 (native UI) | Remove in native tools. Keep RF3 behavior unchanged until retirement. | – | A1 | – | P3 |

## H. Performance

| ID | Feature | Status | RF3 implementation files | Target 4.2.1 behavior | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| P1 | Source scale | **UNR** | Warns above 1M source polys and 20K target (`config/options.py:191-192`). Per-vertex Python loops in `RFMesh.__setup__`. | FAQ: PolyPen smooth around 50M polys. Contours a few seconds at that size. | Vectorized loading (`foreach_get`, `BVHTree.FromObject` on the evaluated object), a persistent cache | L | C2 | B (timed load at 1M, 5M and 20M tris, with recorded thresholds) | P1 |
| P2 | Undo cost | **UNR** | Full deepcopy per step | Native undo | Covered by A3 | – | A3 | B (memory measurement) | P1 |
| P3 | Commit cost | **UNR** | Mesh datablock replaced per change | Live edit mesh, `update_edit_mesh` | Covered by A1 and B5 | – | A1 | B | P1 |
| P4 | Relax and Tweak speed | **INC** | Python force loops | "Significantly faster", 5x initialization (4.1.x, 4.2.0) | Vectorize (numpy is bundled with Blender) | M | E6.3 | B (benchmark) | P2 |
| P5 | Accel rebuild after navigation | **INC** | `rf_target._generate_accel_data_struct` (deferred after navigation; per-vertex occlusion raycasts) | Smooth at high counts | Cheaper visibility (C8) | L | C8 | B (benchmark), I | P2 |

## I. Blender compatibility

| ID | Feature | Status | RF3 implementation files | Target | Missing functionality | Diff. | Depends on | Required tests | Pri. |
|---|---|---|---|---|---|---|---|---|---|
| K1 | Supported versions | **RES** | Manifest min 4.2.0. `bl_info` says 3.6. README says 3.6+. | RF4 docs give no minimum. They reference fixes for 4.2, 4.5, 5.0, 5.1 and 5.2. | Decide a support window (proposal: 4.2 LTS through 5.2 LTS). Install a 4.2 LTS binary for CI. | S | – | B on each version in the window | P0 |
| K2 | Python 3.13 | **UNR** | See B4 | – | – | S | – | B | P0 |
| K3 | Vertex crease attribute API | **RES** | – | Pins use vertex creases | Confirm the attribute name and access path for 4.2 through 5.2 (`crease_vert` attribute vs. BMesh layers) before E6.5 | S | – | B on each version | P1 |
| K4 | Retopology overlay API | **RES** | – | Native overlay | Confirm `show_retopology` and `retopology_offset` on 4.2 through 5.2 | S | – | B | P1 |
| K5 | WorkSpaceTool plus custom modal drawing | **RES** | – | Native tools with previews, Ctrl-drag creation and scroll adjustments | Prove the pattern: a tool keymap calls a modal operator, which adds draw handlers, works with the redo panel, and cleans up. **Pilot before porting any tool.** | M | – | I, B (handler count returns to baseline after the tool exits) | P0 |
| K6 | Extension packaging rules | **UNR** | See B3; folder-name warning; license mismatch (GPL-3 headers vs. GPL-2.0-or-later manifest) | Valid extension | Fix manifest and license fields | S | – | B (`blender --command extension validate`) | P0 |

---

## Classification summary

| Status | Count | IDs |
|---|---|---|
| OK (behavior only; shell is ARCH) | 2 | E3.1, E6.1 |
| INC | 44 | A5, A8–A11, C1–C3, C8–C10, E1.1–E1.4, E2.1–E2.4, E2.6, E3.2, E3.3, E3.6, E3.8, E3.11, E4.1, E4.4, E4.5, E4.7, E5.1–E5.3, E6.3–E6.5, E6.7, E7.1, E7.2, H1, F1, F9, G2, P4, P5 |
| UNR | 12 | B3–B7, C4, G4, P1–P3, K2, K6 (and the A2 bail path, the C9 modifier injection, and the E6.4 mask bug) |
| MISS | 27 | A7, B2, C6, C7, D2, D3, E1.5, E2.5, E3.4, E3.5, E3.7, E3.10, E4.2, E4.6, E5.4–E5.7, E6.2, E6.6, F2–F8 |
| ARCH | 10 | A1–A4, A6, B1, C5, D1, E3.9, G1 (plus the shells of all native tools) |
| RES | 10 | D4, E4.3, F6 (part), F7 (spec), F10, G3, K1, K3, K4, K5 |

Some rows carry two labels (behavior vs. shell). Counts are approximate for that reason.

**Bottom line:** RF3 already implements roughly a third of the documented 4.2.1 *tool behaviors*, in incomplete form. **None** of the 4.2.1 *integration model* exists: Edit Mode tools, native undo and redo, native selection, native overlay, preferences. RF4's own changelist calls 4.0 beta 1 a "complete rewrite". A realistic plan is therefore a **new native layer built beside RF3**, reusing RF3 algorithms only after they are extracted into a testable core. Converting the RF3 modal in place is not realistic.

---

## Modernization roadmap

Each milestone ends with tests that actually run (U, B), an interactive check list (I) run against the live Blender 5.2.3 where possible, and an MI report. RF3 mode stays shipped and working until M18.

| M# | Milestone | Contents (matrix IDs) | Depends on | Exit criteria | Main risks |
|---|---|---|---|---|---|
| **M02** | Repository and test infrastructure | Git repo; folder `retopoflow`; B2 (unit and Blender runners, MI checker, fixtures); K1 (support-window decision; obtain 4.2 LTS) | – | `pytest` and `blender -b` suites run green on an empty test set; the MI checker self-tests pass | No 4.2 LTS binary locally yet |
| **M03** | RF3 safety and compatibility fixes (no feature change) | B3, B4/K2, B5, B6 (exact restore and bail path), B7, K6, C9 modifier policy, A2 bail path; bugs: fallback import, duplicate `draw_rotate_post2d`, `select_rftool` typo, E6.4 mask overwrite, F1 double undo, C4 NameError | M02 | B tests: linked-duplicate fixture survives; source matrices unchanged after a session and after a forced bail; no files written to the add-on dir; RF3 still starts on 5.2.3 (I) | Fixing normalization may expose hidden assumptions in tools (keep the RF3 scaled space, fix only the restore) |
| **M04** | Headless core extraction | B1: options access without UI imports; context-free `SourceIndex` (C2 cache), `Snapper` (C3, object space), projection utilities; move algorithms (relax forces, patches solver, strokes bridging, contours crawl) behind pure functions with RF3 adapters | M03 | Each core module imports in `blender -b`; RF3 behavior unchanged (B regression fixtures recorded **before** refactoring) | Large refactor of tightly coupled code; regressions in RF3 → mitigate with golden-mesh tests first |
| **M05** | Native shell pilot (**K5 gate**) | A1 skeleton (one WorkSpaceTool), A2 swap and restore, A3 operator undo and redo, A4 settings, A6 keymaps, A7 preferences skeleton, G1 overlay, K3 and K4 verification; pilot = PolyPen Tri/Quad insert (E1.1 subset) | M04 | I: tool in the Edit Mode toolbar; Ctrl+LMB creates the expected geometry; undo and redo exact; settings restored on tool switch and mode exit; draw handler count back to baseline. B: MI on scripted inserts. | **Highest risk:** WorkSpaceTool limits on modal previews and redo; Ctrl+LMB conflicts with Blender defaults. **If the pilot fails, re-plan before porting more.** |
| **M06** | Snapping and source handling | C1 (curves and NURBS), C3 screen/world, C4 filtering, C7 Alt+B, C10, P1 performance loading | M05 | B: filter, clip and curve-source fixtures; timed loads recorded | Python performance ceiling at very high polycounts |
| **M07** | Mesh Cleanup plus first operators | F1 (presets, pin skip), F6, E6.5 pin migration to creases | M05, M06 | B: per-step fixtures, MI, undo | Crease attribute differences across versions (K3) |
| **M08** | Tweak and Relax brushes plus shared masking | E6.1, E6.2, E6.3 (RK4, Equalize, Laplacian, Auto), E6.4, E6.6, E6.7, P4; F2 Relax operator | M07 | B: convergence, mask invariants, benchmarks; I: brushes, quick-brush keys, pressure | Matching the "feel" of documented algorithms without the RF4 source |
| **M09** | PolyPen complete | E1.1–E1.4, knife merge (E1.3), Tweak Loops | M05, M06 | B: knife fixtures (junctions, constrain, loop cuts); I | Knife edge cases (n-gons, islands) |
| **M10** | PolyStrips | E2.1–E2.3, E2.6, F8 | M06 | B: strip fixtures, MI; I: scroll and redo | Snapped-size heuristics |
| **M11** | Curve-handle subsystem | H1, E2.4, E3.10, E1.5, F5 | M10 | U: spline fit and resample; I | XL subsystem; interaction design only described in docs |
| **M12** | Strokes | E3.1–E3.9, E3.11 | M06, M11 (handles optional) | B: one fixture per stroke type, MI, no duplicate verts | Many stroke types; T and I strips are new algorithms |
| **M13** | Patches and AutoFill | E5.1–E5.7 | M04 solver, M05 | U: solver; B: shape fixtures (L, bridge, C, hole, loft, mismatched counts) | Solver complexity (XL); spec gaps for "Solutions" ordering |
| **M14** | Contours | E4.1, E4.4–E4.7, then E4.2 Fast; E4.3 SDF as a research spike | M06 | B: cylinder, torus and hard-surface fixtures; timings | SDF feasibility in Python |
| **M15** | Selection parity | D1, D2, D3 | M05 | I scripts per mapping; B for loop and path results | Keymap conflicts with user keymaps |
| **M16** | Remaining operators | F3 Even, F4 Twist Loops, F7 Diamond Bevel (after a spec spike) | M04, M08 | B per operator | F7 underspecified |
| **M17** | Integration polish | A5 status bar, A8 pie, A9, A10 Edit Mode auto-save, A11 add-menu, C5 native snapping mode, C6 CAD snapping (experimental), G3 backend checks | M05–M16 | I and V check lists across OpenGL and Vulkan | Vulkan behavior of custom shaders |
| **M18** | RF3 mode retirement decision | Parity review against this matrix; RF3 settings migration; remove only after explicit approval | All | Every P1 row passes its tests | Users relying on RF3-only tools (Knife, Loops, rip, smooth edge flow) |

### Critical path

```
M02 → M03 → M04 → M05 (K5 gate) → M06 → { M07 → M08, M09, M10 → M11 → M12, M13, M14, M15 } → M16 → M17 → M18
```

### Cross-cutting risks

1. **Scale of the change.** RF4 itself was a complete rewrite. Expect M04 and M05 to take the longest and to change estimates for everything after them.
2. **No reference implementation.** Behavior comes only from the docs. `mesh_cleanup.html` is missing. Several options (Diamond Bevel Flatten, Patches solution ordering, SDF parameters) are underspecified, so results will match the docs, not necessarily RF4 exactly.
3. **License.** The RF4 code license has not been verified, so no RF4 code may be reused. RF3 non-code assets (icons, help images) are proprietary to CG Cookie, which restricts redistribution of a modified build.
4. **Interactive testing.** Viewport behavior cannot be verified headless. A live-Blender test protocol (through the MCP connection) is needed from M05 on. Those results must be labeled I, not B.
5. **Python performance.** The documented 50M-poly behavior may not be reachable in pure Python. Vectorization with numpy is planned. If targets are missed, they will be reported as limitations, not hidden.
6. **Blender API drift** across 4.2 to 5.2 (creases, overlay, Python 3.13, GPU backends). The K-row checks gate the dependent milestones.

---

## Completion report

1. **Implemented features:** none (analysis milestone).
2. **Modified files:** none in the project. New deliverable: `RF4_Gap_Analysis_M01.md`.
3. **Architectural decisions:** none taken. The roadmap *recommends* a native layer beside RF3 with a pilot gate (M05/K5) before tool ports.
4. **Tests executed:** read-only source verification (grep and code reading of the paths cited per row); fetch of 7 RF4 doc pages plus 2 extra pages (3 returned 404). No code was run in this milestone. The runtime facts come from M00.
5. **Test results:** N/A. Code-level findings new in this milestone:
   - `tweak.py:203-204`: the symmetry mask variable is overwritten.
   - Push-and-snap creates 2 undo steps.
   - The source-filter hook has no UI and its setters are broken.
   - `contours.fill` only bridges equal-count loops with no cuts.
   - `polypen_insert` knife only splits a selected hovered edge.
6. **Known limitations:**
   - RF4 behavior comes from the docs only.
   - `mesh_cleanup.html` is missing.
   - RF3 statuses come from code reading. The tools were not run interactively, so "INC" rows may hide further unreliability.
7. **Remaining bugs:** listed in M00 Section 20, plus the new findings above. None fixed.
8. **Git commit:** none (no repository yet; planned in M02).
9. **Status:** **COMPLETE**. All requested areas are covered with classification, files, target, missing functionality, difficulty, dependencies, tests and priority, plus a prioritized roadmap with dependencies and risks.
