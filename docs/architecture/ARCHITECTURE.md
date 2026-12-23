# RetopoQuick architecture: module ownership and dependency rules

Status: after the layout change (the package is `retopoquick/`; RetopoFlow's session, HTML UI engine and
updater are removed). The rules in Section 3 are enforced by `tests/unit/test_architecture.py`.

## 1. Layers

Each layer may import from layers below it. No layer imports from a layer above it.

```
L6  Registration          __init__.py, registration.py, operators.py (Edit Mode helper operators)
L5  UI                    ui/interface.py (toolbar tools, Properties panels), ui/advanced_options.html
L4  Tools                 core/tool.py (base), tools/<name>/ (one package per tool), core/widget.py, widgets/*
L3  Tool context          core/context.py (RQToolContext, the operators that drive the tools),
                          core/parts/*.py (its parts, see Section 2), core/lifecycle.py, core/overlay.py
L2  Mesh data and cores   geometry/*.py (mesh_io, mesh_ops, snapping, solvers, ...)
    Mesh drawing          geometry/mesh_render.py (GPU; used by L3 drawing)
L1  Configuration         config/options.py, config/keymaps.py, config/identity.py, config/overlay_theme.py
L0  Library               lib/* (maths, bezier, maths_accel, fsm, decorators, blender, drawing, gpustate, ...)
```

`lib` is a generic library. It never imports `config` or any add-on code.

## 2. Ownership by responsibility

| Responsibility | Owner (single place to change) | Notes |
|---|---|---|
| Reading object data into a BMesh / writing a BMesh to an object | `geometry/mesh_io.py` | **New in M03.** Never modifies the user's data on read. Writes in place on commit. Depends on bpy/bmesh only. |
| Topology operations (create vert/edge/face, merge, split edge/face, dissolve, delete, boundaries, normals, validation) | `geometry/mesh_ops.py` | **New in M05.** Inputs are validated before anything changes. A raised `MeshOpError` (a `ValueError`) means the mesh is unchanged. Multi-step ops run in `transaction()`, which rolls back in place on failure. Returns only valid BMesh elements. Depends on bpy/bmesh/mathutils only. `RQTarget` and the `RQVert/RQEdge/RQFace` wrappers delegate to it. |
| Mesh data model, geometry queries (raycast, nearest, plane crawl, loops/strips, selection state on the BMesh) | `geometry/mesh.py` (`RQMesh`, `RQSource`, `RQTarget`) | `RFTarget.clean()` commits through `mesh_io`. |
| World-space element access (`RQVert/RQEdge/RQFace`) | `geometry/mesh_wrapper.py` | Class-level target binding (`BMElemWrapper.wrap`) is known debt (Section 5). |
| Symmetry storage (Mirror modifier) | `lib/blender.py`, `ModifierWrapper_Mirror` | **M03:** the modifier is created only when an axis is first enabled (`get_or_defer`). |
| Source geometry queries (identify/filter sources, evaluated geometry, raycast, nearest, face info, coordinate conversion, cache) | `geometry/source_query.py` | **New in M06.** World-space API. Object-space BVHs are cached per object and invalidated by depsgraph geometry updates, identity or data-block changes, and undo/redo/load. Transforms are read at query time. Depends on bpy/mathutils only. |
| Snapping (surface, nearest, source vertices, CAD feature edges/corners/midpoints, retopology targets; screen and world space; priority; projection strategy) | `geometry/snapping.py` | **New in M07.** Features are detected (vectorized) on the evaluated mesh and cached on the `SourceGeometry`, sharing its invalidation. Depends only on `source_query`. In RF3, `set2D_vert` and `new2D_vert_point` use it when Options → Snapping enables it; otherwise the plain ray-cast path is unchanged. |
| Source discovery, raycast against sources, visibility tests (RF3 session) | `core/parts/sources.py`, `core/parts/blender_objects.py` | **M06:** queries go through `SourceIndex`, and discovery uses the shared rules plus the user's source filter. `RQSource` BMeshes remain for drawing and Contours crawling. |
| Snapping and target geometry operations (snap, merge, bridge, cleanup ops, symmetry utils) | `core/parts/target.py` | |
| 2D/3D projections | `core/parts/spaces.py` | |
| Selection semantics (select all / deselect / invert / linked / hide, edge loops, rings, boundary loops, islands, weighted shortest paths, box / lasso / circle region selection, validation) | `geometry/selection.py` | **New in M08.** Hidden-aware and follows Blender's conventions. Selection states are rebuilt (clear, then set) because BMesh flushes on assignment and ignores hidden elements. Depends on bmesh/mathutils only. `RQMesh` select_all / deselect_all / invert / linked, the session's loop, ring and path picking, and `hide_*` use it. |
| Overlay color roles | `config/overlay_theme.py` | **New in M09.** One named role per overlay kind with RF3's colors as defaults; the color theme and the `overlay color overrides` option replace them (validated). `config.options.Themes` resolves every RF color through it. Pure Python. |
| Overlay logic (screen scale, transient overlays, draw memo) | `core/overlay.py` | **New in M09.** Pure Python; imports only `config.overlay_theme`. |
| Draw handler and redraw timer lifetime | `lib/draw_registry.py` | **New in M09.** Every viewport draw handler and overlay timer is registered under its session; removal is per session (isolated) and global on unregister. `GPUStateGuard` restores the GPU state after drawing. |
| Undo/redo | Blender's undo (each gesture is a step); `core/parts/undo.py` keeps a few snapshots to cancel a gesture | Phase 3b / 3c. |
| Tool registry and switching | `core/tool.py` (registry), `core/parts/tools.py` (switching) | Only `core/parts/tools.py` imports concrete tools. |
| Strokes (stroke processing, span counts, edge strips/loops, Equals / T / L / U / I strips, loop extrusion, safe merging) | `geometry/trace_ops.py` | **New in M13.** World space (spacing independent of drawing distance and view orientation); corners kept as vertices; existing vertices reused instead of overlapped; atomic. Builds on `mesh_ops` and `strip_ops` (curves, corners). The Strokes tool (`tools/trace/`) classifies the stroke and replays the operation when counts change. L / C sweeps reuse `extrude_t`; U / I strips are `extrude_bridge`. |
| PolyStrips strip generation (stroke, corners, curves, cross sections, attachment, rebuild, quality) | `geometry/build_ops.py` | **New in M12.** World space throughout: width and spacing do not depend on zoom, view angle or non-uniform object scale; vertices are written through `to_local`. The source is reached through `project`/`normal` callables. Builds on `mesh_ops` only. The PolyStrips tool (`tools/build/`) turns strokes into world points and handles sizing, attachment detection and editing; RF3's curve handles still reshape strips. |
| PolyPen decisions and operations (insert modes, knife, fill, extrude, loop cuts, junctions, Tweak Loops) | `geometry/draw_ops.py` | **New in M11.** What Ctrl+click does (`decide`) and every PolyPen topology operation, atomic through `mesh_ops.transaction`, in target space. Builds on `mesh_ops` and `selection` only. The PolyPen tool (`tools/draw/`) maps decisions to its preview/insert states and turns the mouse into positions and a view direction. |
| Contours sections (Walk / SDF / Fast, refinement), loop placement (uniform / curvature with corners), twist, in-between loops | `geometry/contour_ops.py` | **New in M14.** World space, numpy + BVH over all snappable sources (`Surface`, cached by the tool per source transforms). The three methods are different algorithms (exact edge walk / distance-field marching squares / raycasts from a volume centre) with documented trade-offs. Imports no add-on module. The Contours tool (`tools/contour/`) routes every section through `_ct_crawl` in RF3's crawl format, so its alignment, bridging and move states are unchanged. |
| Contours guide curve (data, centripetal Catmull-Rom, rotation minimizing frames, ring stations, JSON) | `geometry/guide_curve.py` | Object space data (`Guide`, `GuideSet`), validated on read. Stations are spread per span, so moving one point changes at most four spans and a ring always passes each point. |
| Contours guide rings (which section belongs to the curve, seam and twist, quads, warnings and errors) | `geometry/guide_strip.py` | World space. The caller supplies the sections. Every ring has the same number of vertices. A warning does not block the commit, an error does. |
| Limb frame of a picked place (bone directions, joint, outer side, thickness, sure or guessed) | `geometry/anatomy.py` | Follows the smallest sections both ways from the click. `sure` is False when the user should check the directions. Limits and measurements: `ANATOMICAL_TOPOLOGY_DESIGN.md`. Used by the Anatomy tool. |
| Elbow sleeve (settings as data, default sizes, quads with a cap or extra loops on one side) | `geometry/anatomy_elbow.py` | Rings come from `guide_strip`, the 3-to-1 transitions from `patch_solver.connect_rows`. The end rings have `segments` vertices unless they join a loop. Used by the Anatomy tool. |
| Joins between a sleeve's end rings and the open loops of the mesh | `geometry/anatomy_join.py` | Finds and matches the loops, then fills with rows from `patch_solver.connect_rows`. Existing vertices never move. Used by `anatomy_elbow`. |
| Widget storage and undo (Contours guides, Anatomy) | `core/guide_store.py` | A `Store` per tool (`GUIDES`, `ANATOMY`). The widget is JSON in a property of the target object. Edit Mode undo does not restore object properties, so each revision also puts one loop layer named `.rq_guide_<revision>` on the edit mesh; after an undo or redo that name selects the revision. |
| Contours guide editing, preview, section cache, commit | `tools/contour/guide.py` (`Contour_Guide`) | Fast sections while dragging, exact ones from a timer when the mouse rests. The commit always uses exact sections and runs in `mesh_ops.transaction`. |
| Anatomy tool (joint picking, handles, preview, commit) | `tools/anatomy/tool.py`, `tools/anatomy/gizmos.py` | One modal drag operator per handle gives one undo step per drag. The commit runs in `mesh_ops.transaction`. Faces in the way close the commit. |
| Sections surface shared by Contour and Anatomy | `core/parts/sources.py` (`shared_surface`) | Cached by source key, so a rebuilt tool context does not rebuild it. |
| Patch Solver (boundary extraction, corners, classification, strategies GRID / ROWS / SPLIT / BRIDGE / LOFT / STEP / L / C / CORNER / REPLACE, quality ranking, validation in a BMesh copy, commit, AutoFill) | `geometry/patch_solver.py` | **New in M15.** One core for the Patches tool and AutoFill (inside RF and the standalone Edit Mode operator `retopoquick.autofill`, Blender undo / redo panel). Never modifies the real BMesh before `commit`. Builds on `mesh_ops` and `topology_check` only. |
| Tweak brush core (screen-space radius, strength, falloff, pressure; mask pipeline: occlusion, island, selection, boundary exclude / slide / include, corners, seams, sharps, creases, pins; modes GRAB / NUDGE / NUDGE_LOOPS / PINCH / MAGNIFY; topology-derived loops; fold / edge-length guard; region validation) | `geometry/sculpt_brush.py` | **New in M16.** Pure: works on BMesh elements, a `View` (perspective matrix) and a `to_world` callable, so it runs in background tests. Reads crease / seam / sharp / pin data, never writes it. Movement is driven by mouse displacement (Grab from the press position), so results do not depend on the event rate. The Tweak tool (`tools/sculpt/tool.py`) supplies candidates (KD tree, screen filter, occlusion), the surface snap and the mirror-aware `to_local`, keeps one undo step per stroke and redraws only a split region around the brush (Grab: the grabbed vertices; Nudge Loops: plus the loops through the region). |
| Relax engine (influences edge length / face radius / face angles / face lengths (experimental) / straighten / flipped; tangential gradient flow integrated with STEPS (explicit Euler) or RK4; step limit, fold guard that allows unfolding, surface snap keeping the offset, thin-surface side check; distribution metrics and topology signature) | `geometry/relax_solver.py` | **New in M17.** Pure, world space, returns new positions (never writes the BMesh); reuses the M16 brush core (`tweak_brush`: masks, attributes, falloff, boundary chains, region validation). The Relax tool (`tools/relax/tool.py`) supplies candidates (KD tree + screen filter + per-stroke visibility), the mirror-aware write and symmetry-plane constraint, frame time `dt`, one undo step per stroke and split redraw. |
| Validation of generated geometry (duplicate / overlapping faces and vertices, edges over existing vertices, degenerate faces, zero-length edges, non-manifold edges, winding against neighbours, mirror plane) | `geometry/topology_check.py` | **New in HOTFIX 13A.** Shared by PolyStrips, Strokes and PolyPen. The tool runs its operation in its undo step, checks only the faces it created and what they touch, and cancels the step with the first problem as viewport feedback. Builds on `mesh_ops` only. |
| Mirror display geometry (Edge: where the sources cross the mirror planes; Face: source triangles on the mirrored side) | `geometry/mirror_viz.py` (numpy, no add-on imports), cache and batches in `core/parts/overlays.py` | **New in HOTFIX 13A.** Computed outside drawing (`mirror_viz_update`, from the modal update and option changes), only when mode, axes, source or target transforms or the normal offset change. Drawing reads cached batches. RF3 drew every source mesh twice per frame for this. Freed on mode change and session end. |
| Symmetry images in picking | `core/parts/target.py` (`_symmetry_world_reflections`, `iter_point2D_symmetries`) | **HOTFIX 13A:** mirror images are reflections in the target's local frame (`M @ S @ M^-1`, cached per transform), one entry per image so edge/face images stay aligned. RF3 negated world coordinates, which matched phantom images when the target was moved or rotated. |
| Tool lifecycle pattern (phases, operations, scoped resources) | `core/lifecycle.py` | **New in M10.** Pure Python. An operation is everything between leaving and re-entering an idle state; it records the undo depth at its start. Operation/activation-scoped resources are released in reverse order, isolated and idempotent, however the operation ends. |
| Tool implementations | `tools/<name>/` | Tools do not import each other, the operator, or registration. |
| Tool settings and preferences | `config/options.py` (`Options`, JSON), per-tool `tools/<name>/options.html` | No `AddonPreferences` yet (gap A7). |
| Mesh validation (tests and diagnostics) | `tests/meshcheck/` (pure Python) | Not shipped with the add-on. A runtime copy will move in when Mesh Cleanup needs it. |
| Driving the tools (hover, gesture, mesh actions, pie) | `core/context.py` (`RQToolContext`, `retopoquick.hover` / `gesture` / `mesh_action` / `pie_choose`) | Phase 3b / 3c: no modal session. Each gesture is one Blender undo step on the edit mesh. |
| Viewport drawing | `core/context.py` (draw handler), `core/parts/overlays.py` (mirror display, patch preview, theme), tool `draw_*` methods, `widgets/*` | Blender draws the edit mesh; the context draws only the tools' previews. |
| Toolbar tools and panels | `ui/interface.py` | Panels are generated from each tool's `options.html` and `ui/advanced_options.html`. |
| Registration | `registration.py` | Top-level `__init__.py` skips registration in background mode on purpose (RF3-017, kept). |

## 3. Enforced rules (`tests/unit/test_architecture.py`)

1. **No import cycles.**
2. `lib` imports no add-on module (`config`, `core`, `geometry`, `tools`, `widgets`, `ui`, `registration`, `operators`).
3. `config` imports only `lib`.
4. `geometry` (except `mesh_render.py`) imports no tool context, tools, widgets, UI, registration or GPU module.
5. Per-module limits:
   - `geometry/mesh_io.py`, `mesh_ops.py`, `source_query.py`, `selection.py`, `contour_ops.py`, `mirror_viz.py`, `config/overlay_theme.py`, `lib/draw_registry.py` and `core/lifecycle.py` import no add-on module.
   - `geometry/snapping.py` imports only `source_query`.
   - `geometry/draw_ops.py` imports only `mesh_ops` and `selection`.
   - `geometry/build_ops.py` imports only `mesh_ops`.
   - `geometry/trace_ops.py` imports only `mesh_ops` and `build_ops`.
   - `geometry/topology_check.py` imports only `mesh_ops`.
   - `geometry/patch_solver.py` imports only `mesh_ops` and `topology_check`.
   - `geometry/sculpt_brush.py` imports only `mesh_ops` and `selection`.
   - `geometry/relax_solver.py` imports only `sculpt_brush`.
   - `geometry/guide_curve.py` imports only `lib/bezier`.
   - `geometry/guide_strip.py` imports only `contour_ops` and `guide_curve`.
   - `geometry/anatomy.py` imports only `contour_ops` and `guide_curve`.
   - `geometry/anatomy_elbow.py` imports only `anatomy`, `anatomy_join`, `contour_ops`, `guide_curve`, `guide_strip` and `patch_solver`.
   - `geometry/anatomy_join.py` imports only `guide_strip`, `mesh_ops` and `patch_solver`.
   - `geometry/curve_handles.py` imports only `helper_ops`.
   - `geometry/cleanup.py` imports only `mesh_ops`, `relax_solver` and `patch_solver`.
   - `geometry/regional.py` imports only `helper_ops`, `patch_solver` and `cleanup`.
   - `geometry/helper_ops.py` imports only `mesh_ops`, `contour_ops`, `relax_solver`, `patch_solver`, `topology_check` and `sculpt_brush`.
   - `core/parts/statusbar.py` imports only `config.options`.
   - `core/overlay.py` imports only `config.overlay_theme`.
6. Tools do not import UI, registration or operators.
7. Within `core/parts/`, only `tools.py` imports concrete tools.
8. Tools do not import other tools.
9. Tools and widgets start timers only through the lifecycle (`RQTool.start_timer`), and every operation state handles cancel unless it is a hover/preview or one-frame state (checked statically).

These rules check imports at module level. Imports inside functions are deferred and cannot form import-time cycles.

Headless importability is checked at runtime by `tests/blender/test_rf_load.py`: every add-on module imports in `blender -b`.

Sections 4 and 5 record the decisions and debt of Milestone 03; the module names there are the names of that time (`rfmesh/` is now `geometry/`, `addon_common/common/` is `lib/`, `rf/` is `core/parts/`).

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
