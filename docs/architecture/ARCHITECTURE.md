# RetopoFlow architecture: module ownership and dependency rules

Status: as of Milestone 03 (branch `m03/core-architecture`). The rules in Section 3 are enforced by `tests/unit/test_architecture.py`.

## 1. Layers

Each layer may import from layers below it. No layer imports from a layer above it.

```
L6  Registration          retopoflow/blenderregister.py, __init__.py
L5  Modal session + UI    retopoflow/retopoflow.py, rf/rf_ui*.py, rf/rf_piemenu.py, rf/rf_helpsystem.py,
                          rf/rf_keymapsystem.py, addon_common/cookiecutter/*, addon_common/common/ui_*
L4  Tools                 retopoflow/rftool.py (base), rftool_*/ (one package per tool), rfwidget.py, rfwidgets/*
L3  RF context services   retopoflow/rf/*.py (mixins of the RetopoFlow operator, see Section 2)
L2  Mesh data             retopoflow/rfmesh/rfmesh.py, rfmesh_wrapper.py, mesh_io.py
    Mesh drawing          retopoflow/rfmesh/rfmesh_render.py (GPU; used by L3 drawing)
L1  Configuration         config/options.py, config/keymaps.py
L0  Library               addon_common/common/* (maths, bezier, maths_accel, fsm, decorators, blender, ...)
```

`addon_common` is a generic library. It never imports `config` or `retopoflow`.

## 2. Ownership by responsibility

| Responsibility | Owner (single place to change) | Notes |
|---|---|---|
| Reading object data into a BMesh / writing a BMesh to an object | `retopoflow/rfmesh/mesh_io.py` | **New in M03.** Never modifies the user's data on read. Writes in place on commit. Depends on bpy/bmesh only. |
| Topology operations (create vert/edge/face, merge, split edge/face, dissolve, delete, boundaries, normals, validation) | `retopoflow/rfmesh/mesh_ops.py` | **New in M05.** Inputs are validated before anything changes. A raised `MeshOpError` (a `ValueError`) means the mesh is unchanged. Multi-step ops run in `transaction()`, which rolls back in place on failure. Returns only valid BMesh elements. Depends on bpy/bmesh/mathutils only. `RFTarget` and the `RFVert/RFEdge/RFFace` wrappers delegate to it. |
| Rollback of a tool action that fails half way | `retopoflow/rf/rf_undo.py` (`undo_rollback_failed_action`) | **M05:** if an exception is reported in the same modal event as an `undo_push()`, that step is cancelled. This uses RF's existing undo stack; nothing new is stored. |
| Mesh data model, geometry queries (raycast, nearest, plane crawl, loops/strips, selection state on the BMesh) | `retopoflow/rfmesh/rfmesh.py` (`RFMesh`, `RFSource`, `RFTarget`) | `RFTarget.clean()` commits through `mesh_io`. |
| World-space element access (`RFVert/RFEdge/RFFace`) | `retopoflow/rfmesh/rfmesh_wrapper.py` | Class-level target binding (`BMElemWrapper.wrap`) is known debt (Section 5). |
| Symmetry storage (Mirror modifier) | `addon_common/common/blender.py`, `ModifierWrapper_Mirror` | **M03:** the modifier is created only when an axis is first enabled (`get_or_defer`). |
| Source geometry queries (identify/filter sources, evaluated geometry, raycast, nearest, face info, coordinate conversion, cache) | `retopoflow/rfmesh/source_query.py` | **New in M06.** World-space API. Object-space BVHs are cached per object and invalidated by depsgraph geometry updates, identity or data-block changes, and undo/redo/load. Transforms are read at query time. Depends on bpy/mathutils only. |
| Snapping (surface, nearest, source vertices, CAD feature edges/corners/midpoints, retopology targets; screen and world space; priority; projection strategy) | `retopoflow/rfmesh/snapping.py` | **New in M07.** Features are detected (vectorized) on the evaluated mesh and cached on the `SourceGeometry`, sharing its invalidation. Depends only on `source_query`. In RF3, `set2D_vert` and `new2D_vert_point` use it when Options → Snapping enables it; otherwise the plain ray-cast path is unchanged. |
| Source discovery, raycast against sources, visibility tests (RF3 session) | `retopoflow/rf/rf_sources.py`, `rf_blender_objects.py` | **M06:** queries go through `SourceIndex`, and discovery uses the shared rules plus the user's source filter. `RFSource` BMeshes remain for drawing and Contours crawling. |
| Snapping and target geometry operations (snap, merge, bridge, cleanup ops, symmetry utils) | `retopoflow/rf/rf_target.py` | |
| 2D/3D projections | `retopoflow/rf/rf_spaces.py` | |
| Selection semantics (select all / deselect / invert / linked / hide, edge loops, rings, boundary loops, islands, weighted shortest paths, box / lasso / circle region selection, validation) | `retopoflow/rfmesh/selection.py` | **New in M08.** Hidden-aware and follows Blender's conventions. Selection states are rebuilt (clear, then set) because BMesh flushes on assignment and ignores hidden elements. Depends on bmesh/mathutils only. `RFMesh` select_all / deselect_all / invert / linked, the session's loop, ring and path picking, and `hide_*` use it. |
| Selection input (click, path, loop / ring under the mouse, smart paint, box) | `retopoflow/rf/rf_fsm.py` (session-wide, handled before the tool), per-tool `rftool_*` | Per-tool click and box handling is still duplicated (known debt). Hotkey conflicts are checked statically (`tests/unit/test_keymaps.py`). |
| Transforms (move, rotate, scale, rip) | `retopoflow/rf/rf_fsm.py` | |
| Viewport drawing | `retopoflow/rf/rf_drawing.py` (session), `rfmesh/rfmesh_render.py` (meshes), tool `draw_*` methods, `rfwidgets/*` | **M09:** draws only in the session's own region, with the region size; GPU state is restored after every phase; DPI is refreshed each redraw; snap marker and error message are transient overlays with a timed redraw; the symmetry-plane extent and draw-time nearest-element queries are cached. |
| Overlay color roles | `config/overlay_theme.py` | **New in M09.** One named role per overlay kind with RF3's colors as defaults; the color theme and the `overlay color overrides` option replace them (validated). `config.options.Themes` resolves every RF color through it. Pure Python. |
| Overlay logic (screen scale, transient overlays, draw memo) | `retopoflow/overlay.py` | **New in M09.** Pure Python; imports only `config.overlay_theme`. |
| Draw handler and redraw timer lifetime | `addon_common/common/draw_registry.py` | **New in M09.** Every viewport draw handler and overlay timer is registered under its session; removal is per session (isolated) and global on unregister. `GPUStateGuard` restores the GPU state after drawing. |
| Undo/redo | `retopoflow/rf/rf_undo.py` + `addon_common/common/undostack.py` | Private stack of `RFTarget` snapshots. Blender undo only at session entry and exit. |
| Tool registry and switching | `retopoflow/rftool.py` (registry), `retopoflow/rf/rf_tools.py` (switching) | Only `rf_tools.py` imports concrete tools. |
| Strokes (stroke processing, span counts, edge strips/loops, Equals / T strips, loop extrusion, safe merging) | `retopoflow/rfmesh/stroke_ops.py` | **New in M13.** World space (spacing independent of drawing distance and view orientation); corners kept as vertices; existing vertices reused instead of overlapped; atomic. Builds on `mesh_ops` and `strip_ops` (curves, corners). The Strokes tool (`rftool_strokes/`) classifies the stroke and replays the operation when counts change; U/L shapes are RF3's. |
| PolyStrips strip generation (stroke, corners, curves, cross sections, attachment, rebuild, quality) | `retopoflow/rfmesh/strip_ops.py` | **New in M12.** World space throughout: width and spacing do not depend on zoom, view angle or non-uniform object scale; vertices are written through `to_local`. The source is reached through `project`/`normal` callables. Builds on `mesh_ops` only. The PolyStrips tool (`rftool_polystrips/`) turns strokes into world points and handles sizing, attachment detection and editing; RF3's curve handles still reshape strips. |
| PolyPen decisions and operations (insert modes, knife, fill, extrude, loop cuts, junctions, Tweak Loops) | `retopoflow/rfmesh/polypen_ops.py` | **New in M11.** What Ctrl+click does (`decide`) and every PolyPen topology operation, atomic through `mesh_ops.transaction`, in target space. Builds on `mesh_ops` and `selection` only. The PolyPen tool (`rftool_polypen/`) maps decisions to its preview/insert states and turns the mouse into positions and a view direction. |
| Contours sections (Walk / SDF / Fast, refinement), loop placement (uniform / curvature with corners), twist, in-between loops | `retopoflow/rfmesh/contour_ops.py` | **New in M14.** World space, numpy + BVH over all snappable sources (`Surface`, cached by the tool per source transforms). The three methods are different algorithms (exact edge walk / distance-field marching squares / raycasts from a volume centre) with documented trade-offs. Imports no add-on module. The Contours tool (`rftool_contours/`) routes every section through `_ct_crawl` in RF3's crawl format, so its alignment, bridging and move states are unchanged. |
| Patch Solver (boundary extraction, corners, classification, strategies GRID / ROWS / SPLIT / BRIDGE / LOFT / STEP / L / C / CORNER / REPLACE, quality ranking, validation in a BMesh copy, commit, AutoFill) | `retopoflow/rfmesh/patch_solver.py` | **New in M15.** One core for the Patches tool and AutoFill (inside RF and the standalone Edit Mode operator `cgcookie.retopoflow_autofill`, Blender undo / redo panel). Never modifies the real BMesh before `commit`. Builds on `mesh_ops` and `topology_check` only. |
| Tweak brush core (screen-space radius, strength, falloff, pressure; mask pipeline: occlusion, island, selection, boundary exclude / slide / include, corners, seams, sharps, creases, pins; modes GRAB / NUDGE / NUDGE_LOOPS / PINCH / MAGNIFY; topology-derived loops; fold / edge-length guard; region validation) | `retopoflow/rfmesh/tweak_brush.py` | **New in M16.** Pure: works on BMesh elements, a `View` (perspective matrix) and a `to_world` callable, so it runs in background tests. Reads crease / seam / sharp / pin data, never writes it. Movement is driven by mouse displacement (Grab from the press position), so results do not depend on the event rate. The Tweak tool (`rftool_tweak/tweak.py`) supplies candidates (KD tree, screen filter, occlusion), the surface snap and the mirror-aware `to_local`, keeps one undo step per stroke and redraws only a split region around the brush (Grab: the grabbed vertices; Nudge Loops: plus the loops through the region). |
| Relax engine (influences edge length / face radius / face angles / face lengths (experimental) / straighten / flipped; tangential gradient flow integrated with STEPS (explicit Euler) or RK4; step limit, fold guard that allows unfolding, surface snap keeping the offset, thin-surface side check; distribution metrics and topology signature) | `retopoflow/rfmesh/relax_solver.py` | **New in M17.** Pure, world space, returns new positions (never writes the BMesh); reuses the M16 brush core (`tweak_brush`: masks, attributes, falloff, boundary chains, region validation). The Relax tool (`rftool_relax/relax.py`) supplies candidates (KD tree + screen filter + per-stroke visibility), the mirror-aware write and symmetry-plane constraint, frame time `dt`, one undo step per stroke and split redraw. |
| Validation of generated geometry (duplicate / overlapping faces and vertices, edges over existing vertices, degenerate faces, zero-length edges, non-manifold edges, winding against neighbours, mirror plane) | `retopoflow/rfmesh/topology_check.py` | **New in HOTFIX 13A.** Shared by PolyStrips, Strokes and PolyPen. The tool runs its operation in its undo step, checks only the faces it created and what they touch, and cancels the step with the first problem as viewport feedback. Builds on `mesh_ops` only. |
| Mirror display geometry (Edge: where the sources cross the mirror planes; Face: source triangles on the mirrored side) | `retopoflow/rfmesh/mirror_viz.py` (numpy, no add-on imports), cache and batches in `rf/rf_drawing.py` | **New in HOTFIX 13A.** Computed outside drawing (`mirror_viz_update`, from the modal update and option changes), only when mode, axes, source or target transforms or the normal offset change. Drawing reads cached batches. RF3 drew every source mesh twice per frame for this. Freed on mode change and session end. |
| Symmetry images in picking | `retopoflow/rf/rf_target.py` (`_symmetry_world_reflections`, `iter_point2D_symmetries`) | **HOTFIX 13A:** mirror images are reflections in the target's local frame (`M @ S @ M^-1`, cached per transform), one entry per image so edge/face images stay aligned. RF3 negated world coordinates, which matched phantom images when the target was moved or rotated. |
| Tool lifecycle pattern (phases, operations, scoped resources) | `retopoflow/tool_lifecycle.py` | **New in M10.** Pure Python. An operation is everything between leaving and re-entering an idle state; it records the undo depth at its start. Operation/activation-scoped resources are released in reverse order, isolated and idempotent, however the operation ends. |
| Tool lifecycle in RF3 | `retopoflow/rftool.py` (`activate`, `deactivate`, `cancel_operation`, `confirm_operation`, `start_timer`), `retopoflow/rf/rf_lifecycle.py` (session) | **M10:** every tool has a `ToolLifecycle` fed by its FSM's transitions. Tool switch / quick switch deactivates the previous tool (operation cancelled). A failing state callback undoes its operation. Session end shuts tools down first (cancelled, confirmed on commit). All tool and widget timers belong to an operation or activation. RF's own transform operations use the same lifecycle. A session guard ends the session when the target is removed, another object mode is entered, the workspace changes or the 3D View is closed. `unregister()` ends a running session. |
| Tool implementations | `retopoflow/rftool_<name>/` | Tools do not import each other, the operator, or registration. |
| Tool settings and preferences | `config/options.py` (`Options`, JSON), per-tool `*_options.html` | No `AddonPreferences` yet (gap A7). |
| Per-file session state and crash recovery | `config/options.py` (`SessionOptions`), `rf/rf_blender_save.py` | |
| Modal interaction | `addon_common/cookiecutter/*` (operator loop), `retopoflow/retopoflow.py` (`RetopoFlow`) | **M04:** every exit path (commit, cancel, emergency bail, failed start, Blender-initiated `cancel()`) runs the same isolated teardown. |
| Blender session state (capture / apply / restore) | `addon_common/common/blender.py` (`StoreRestore`, `BlenderSettings`), wired in by `cookiecutter_blender.py` | **M04:** bound to the session's 3D View, workspace and edited object; per-key failure isolation; unchanged values are not rewritten; never writes user preferences. |
| Object transforms during the session (unit-box normalization) | `retopoflow/rf/rf_normalize.py` | **M04:** exact original matrices are stored, also in session data for crash recovery, and restored. Children of scaled objects are not scaled twice. |
| Mesh validation (tests and diagnostics) | `tests/meshcheck/` (pure Python) | Not shipped with the add-on. A runtime copy will move in when Mesh Cleanup needs it. |
| Registration | `retopoflow/blenderregister.py` | Top-level `__init__.py` skips registration in background mode on purpose (RF3-017, kept). |

## 3. Enforced rules (`tests/unit/test_architecture.py`)

1. **No new import cycles.** The only accepted cycle is the 17-module HTML/CSS UI engine inside `addon_common/common`. It is created by `addon_common/common/__init__.py` importing `drawing` and `ui_core` to populate globals. The cycle is self-contained, it may not grow, and no module outside it may join it.
2. `addon_common` imports nothing from `config` or `retopoflow`.
3. `config` imports nothing from `retopoflow`.
4. The mesh data layer (`rfmesh/*` except `rfmesh_render.py`) imports no RF context, tools, widgets, operator, registration, UI or GPU module.
5. `rfmesh/mesh_io.py`, `rfmesh/mesh_ops.py`, `rfmesh/source_query.py`, `rfmesh/selection.py`, `config/overlay_theme.py`, `addon_common/common/draw_registry.py` and `retopoflow/tool_lifecycle.py` import no add-on module at all; `rfmesh/snapping.py` imports only `source_query`; `rfmesh/polypen_ops.py` imports only `mesh_ops` and `selection`; `rfmesh/strip_ops.py` imports only `mesh_ops`; `rfmesh/stroke_ops.py` imports only `mesh_ops` and `strip_ops`; `rfmesh/topology_check.py` imports only `mesh_ops`; `rfmesh/patch_solver.py` imports only `mesh_ops` and `topology_check`; `rfmesh/tweak_brush.py` imports only `mesh_ops` and `selection`; `rfmesh/relax_solver.py` imports only `tweak_brush`; `rfmesh/curve_handles.py` (M19 shared curve handle core) imports only `helper_ops`; `rfmesh/cleanup.py` (M20 cleanup / topology repair core) imports only `mesh_ops`, `relax_solver`, `patch_solver`; `rfmesh/helper_ops.py` (M18 standalone operator algorithms) imports only `mesh_ops`, `contour_ops`, `relax_solver`, `patch_solver`, `topology_check`, `tweak_brush`; `rfmesh/mirror_viz.py` and `rfmesh/contour_ops.py` import no add-on module; `retopoflow/overlay.py` imports only `config.overlay_theme`.
6. Tools do not import the operator (`retopoflow.retopoflow`) or registration.
7. Within the RF context (`retopoflow/rf/`), only `rf_tools.py` imports concrete tools.
8. Tools do not import other tools.
9. CookieCutter adds and removes draw handlers only through `draw_registry` (checked statically).
10. Tools and widgets start timers only through the lifecycle (`RFTool.start_timer`), and every operation state handles cancel unless it is a hover/preview or one-frame state (checked statically).

These rules check imports at module level. Imports inside functions are deferred and cannot form import-time cycles.

Headless importability is checked at runtime by `tests/blender/test_rf_load.py`. All 138 add-on modules import in `blender -b` with no shim.

## 4. Decisions taken in M03 (with rationale)

| # | Decision | Reason (audit evidence) | Alternatives rejected |
|---|---|---|---|
| D1 | Introduce `rfmesh/mesh_io.py` as the single owner of object↔BMesh I/O | RF3-001: commit deleted other objects sharing the mesh. RF3-006: setup ran `Mesh.validate()` on user meshes. The logic was inlined in `RFMesh.__setup__` and `RFTarget._clean_mesh`. | A general "MeshService" or manager class: unnecessary. Two functions cover every caller. |
| D2 | Write the target in place (`BMesh.to_mesh(obj.data)`) | Keeps the datablock and its users alive. Same semantics as any other edit of shared mesh data in Blender. | Keep copy-and-swap but skip removal when `users > 1`: still leaks datablocks and changes identity. |
| D3 | Repair invalid meshes on a temporary copy | The user's data is never changed on read. A target that is later edited receives the repaired geometry on commit, which is the only time RF writes. | Keep validating in place (breaks rule 14). Skip validation (loses robustness against corrupt data). |
| D4 | Defer Mirror modifier creation inside `ModifierWrapper_Mirror` | RF3-005: every session added a Mirror modifier. The fix lives in the wrapper, so the 68 `mirror_mod` references in 7 files stay unchanged. Snapshots re-bind to a modifier created later, so undo still writes axes back. | Make `mirror_mod` optional at every call site: invasive and risky. |
| D5 | Stop creating the hidden Displace modifier | It was never enabled and never read. Only its strength was written back. | – |
| D6 | `classproperty` descriptor in `addon_common/common/decorators.py` | RF3-003: on Python 3.13 (Blender 5.x), `@classmethod @property` returned a bound method, so tool icons broke. | Metaclass property: more machinery for two call sites. |
| D7 | Make module import headless-safe: GPU info is queried only outside background mode, and `UI_Document` tolerates a missing `Drawing` | RF3-018: nothing could be imported or tested in `blender -b`. | Keep the test-only shim: it hides real import problems. |
| D8 | Keep the background registration skip | Deliberate in RF3. It avoids starting the add-on on render farms and in background jobs. Classes register fine headless via `blenderregister.register()`, which the tests cover. | Register in background: changes runtime behavior for every background job. |
| D9 | Add architecture tests instead of reorganizing packages | The existing layering already holds (Section 3). Encoding it prevents erosion during the tool ports. | Move modules into new packages: churn without benefit. Operator and module identifiers stay stable. |

## 5. Known architectural debt (not changed in M03, on purpose)

| Debt | Why not now | Planned |
|---|---|---|
| Source and target `matrix_world` are rescaled into a unit box (RF3-002) | All RF3 tool math assumes the scaled space. Removing it means changing every tool. | With the native tool shell (roadmap M05+). |
| Private undo with full `RFTarget` deep copies (RF3-008, about 15 MB per step at 20k faces) | Replacing it means moving to Blender undo, which requires the native Edit Mode tools. | Native tools (M05). |
| Class-level global state (`BMElemWrapper.*`, `RFTool.rfcontext`, `Globals`) | Single-session RF3 design. Tools rely on it. | Tool ports take explicit context. |
| Tool algorithms call `self.rfcontext.*` directly | Extraction is per tool, done when that tool is ported. | Per tool milestone. |
| `config/options.py` imports UI/GPU modules (`Drawing`, `UI_Document`) to push settings | It is now import-safe headless (D7). Inverting the dependency touches the whole UI engine. | When the HTML UI is replaced by native UI. |
| UI-engine import cycle (17 modules) | Self-contained, and slated for removal with the RF3 modal UI. | Retired with the RF3 mode. |
| `addon_common/common/updater_ops.py` imports a missing module (RF3-019) | Dead module that RF never imports. Fixing it would revive an updater that no longer works. | Remove together with the updater. |
| Duplicated selection handling per tool | Behavior-sensitive. Changes per tool port. | Tool milestones. |
