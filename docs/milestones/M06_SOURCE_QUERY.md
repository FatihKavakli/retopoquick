# Milestone 06: Source geometry query engine

**Branch:** `m06/source-query`, based on `m05/mesh-operations` (`30026d0`).
**Baseline:** `tests/baseline/m06_baseline.json`

## Inspection findings

| # | Area | Finding |
|---|---|---|
| 1 | Source identification | `rf_blender_objects.is_valid_source`: visible mesh with polygons that is not the edit object. It ignored the view layer passed in, selectability, and meshes whose faces come only from modifiers. |
| 2 | Source filter | `RetopoFlow_Sources.get/set_source_snap` and `snap_sources` existed but were dead code: undefined names until M03, and no UI. |
| 3 | Geometry | `RFSource` reads the evaluated object into a triangulated BMesh. The BVH is built from that BMesh in Python-heavy setup (2.3–3.8 s for 524k faces). The geometry is modifier-aware. |
| 4 | Queries | Each query looped over all `RFSource`s in object space. `nearest()` searched in object space even for non-uniformly scaled sources, **where the object-space nearest point is not the world-space nearest point**. `raycast_all` reported accumulated, not true, distances. |
| 5 | Bug | `raycast_sources_Point2D_all(None)` returned a 4-tuple of `None`, which callers iterated as 4 hits |
| 6 | Caching | Sources were rebuilt on every RetopoFlow start. There was no invalidation, because nothing persisted. |

**Profiling (why the cache is justified):**

- RetopoFlow queries the sources every frame and once per vertex in visibility tests, so a BVH is mandatory.
- Building one costs about 0.27 s per 524k faces with `BVHTree.FromObject`. My numpy → `FromPolygons` alternative was slower: 1.37 s for 1M triangles.
- **Measured:** a cached refresh takes 0.1 ms, versus 0.27 s for a cold build of a 524k-face source.

## Implemented features

1. **`retopoflow/rfmesh/source_query.py`.** Depends on bpy and mathutils only; an architecture test enforces it.
   - **Identification:** `find_sources()` / `is_source_candidate()`.
     - Visible in the given view layer, not in Edit Mode, not excluded.
     - Mesh, curve, surface, text and metaball objects are supported, plus meshes that get their faces from modifiers (checked on the evaluated object).
     - `mesh_only` option.
   - **Filtering:** `SourceFilter` with modes `ALL`, `OBJECT`, `COLLECTION` (nested collections included), `SELECTED` and `SELECTABLE`.
   - **Geometry:** the evaluated object through the depsgraph, so modifiers, shape keys and curves with faces are included. Each source gets an object-space BVH with polygon indices.
   - **Queries in world space:**
     - `raycast()`, which can skip back faces.
     - `raycast_all()`, which returns true distances and merges duplicate crossings when a ray passes through a vertex or edge.
     - `hit_any()`.
     - `nearest()`, which uses a world-space BVH for non-similarity transforms.
     - `face_info()`, which returns world vertices, edges and normal.
     - Conversions between object and world space.
   - **Normals:** transformed with the inverse transpose, then normalized. Correct under non-uniform scale and mirroring.
   - **`SourceCache`:**
     - Entries are invalidated by depsgraph `is_updated_geometry` for the object or its data block: mesh edits, modifier add or change, shape keys, re-evaluation.
     - An entry is also invalid if the session UID or data-block name differs.
     - All entries are cleared on undo, redo and load.
     - Entries of deleted objects are pruned.
     - Transforms are not cached; matrices are read at query time, and derived matrices are reused only while `matrix_world` is unchanged.
     - Visibility and filter are re-evaluated on every `refresh()`.
     - Handlers are installed on demand. `uninstall_all()` runs on add-on unregister.
2. **RetopoFlow 3 integration:**
   - `raycast_sources_Ray`, `raycast_sources_Ray_all`, `nearest_sources_Point` and `_raycast_hit_any` use `SourceIndex`.
   - `RFSource` BMeshes are kept for drawing and Contours face crawling.
   - Discovery uses the shared rules (meshes only, because RF3 draws sources as BMeshes) plus the user's filter.
3. **Source filter UI:** a new **Options → Sources** panel with five modes and a name field. The setting is persisted in the RF options and applies at the next start.
4. **Fixes:**
   - `raycast_sources_Point2D_all(None)` now returns `[]`.
   - **RF3 option persistence:** options were written by a 1-second timer, so changes made less than 1 s before quitting Blender or disabling the add-on were lost. This was found by the G test. Pending option changes are now flushed when a session ends and on unregister.

## Modified files

**Add-on:**

- New: `rfmesh/source_query.py`
- Changed:
  - `rf/rf_sources.py`
  - `rf/rf_blender_objects.py`
  - `retopoflow.py` (options flush)
  - `blenderregister.py` (handler removal and options flush)
  - `config/options.py` (2 options)
  - `html/options_dialog.html` (Sources panel)

**Tests and docs:**

- New: `tests/blender/test_source_query.py`, `tests/baseline/m06_baseline.json`, this file
- Changed: `tests/gui/gui_session_cycles.py`, `tests/blender/perf_baseline.py`, `tests/unit/test_architecture.py`, `tests/README.md`, `docs/architecture/ARCHITECTURE.md`

## Architectural decisions

- **Separate query engine; RFSource BMeshes kept.** RF3 draws sources from BMeshes, and Contours walks their faces. The engine replaces only the query path, which is where correctness (non-uniform nearest) and reuse (future native tools and operators) matter.
- **Object-space BVH plus query-time transforms.** Moving or scaling a source never forces a rebuild; this matters because RF3 rescales sources during a session. A world-space BVH is built only for nearest-point queries on non-similarity transforms.
- **Invalidation is driven by depsgraph events**, the mechanism Blender uses itself. Cheap identity checks (session UID, data block) and wholesale clearing on undo, redo and load back it up.

## Tests actually executed

| Suite | Result |
|---|---|
| U | 33 pass, 6 xfail. Includes the new architecture rule. |
| B (Blender 5.2.3, background) | 70 pass, 1 xfail. Includes 9 new source-query tests, run 3 times in a row with identical results. |
| **G (windowed Blender, real RF modal)** | **8/8 cycles pass**, with 2 sources (a sphere and its parented child cylinder) |
| Comparison with the M05 baseline | No regressions, no fixture changes |

**B tests:**

- **Identification rules and every filter mode:** hidden objects, objects without faces and other-scene objects are excluded; a mesh whose faces come from a Skin modifier is found; a beveled curve is found and hit.
- **Multiple sources:** the nearest object wins, and `raycast_all` order is correct, including a ray through a pole vertex.
- **Transformed source (translation, rotation, non-uniform scale):** 40 rays and 30 nearest queries were compared with an independent world-space reference. Positions, distances and normals agree within 1e-4.
- **Subsurf geometry:** rays hit the rounded corner, not the base cube.
- **Back-face skipping and `face_info`.**
- **Cache:** reuse, then invalidation on vertex edits, modifier add and change, and data-block swap. Moving the object does not rebuild the BVH but the results follow the move. The object is dropped when hidden. The entry is pruned when the object is deleted. The reset handler and the uninstall were checked.
- **Sources never modified:** geometry, matrices, modifiers and properties have identical fingerprints after building and querying.

**G test (live session, sources rescaled by RF's normalization):**

- RF's raycast and nearest queries deviate at most 7.6e-6 from the independent world-space reference.
- The source filter cycle uses only `gui_source`.
- Source geometry fingerprints are unchanged after every cycle.
- All earlier checks still pass: state restore, handlers, mesh ops, RF and Blender undo.

**Performance** (same machine):

| Faces | Engine cold build | Cached refresh | 1000 raycasts: engine / RF3 RFSource | 1000 nearest |
|---|---|---|---|---|
| 8k | 0.003 s | ~0 | 0.008 s / 0.026 s | 0.014 s |
| 131k | 0.049 s | 0.0001 s | 0.011 s / 0.028 s | 0.063 s |
| 524k | 0.266 s | 0.0001 s | 0.012 s / 0.028 s | 0.197 s |

## Known limitations

- **RF3 still builds `RFSource` BMeshes at every start** (2.3 s at 524k faces), for drawing and crawling. The engine's cache speeds up queries, not that BMesh build.
- RF3 sources are meshes only. Curve and text sources work in the engine but are not drawn by RF3.
- `nearest()` on a non-uniformly scaled source builds a world-space BVH, about as costly as a cold build, whenever its matrix changes.
- A filter change applies at the next RF start; sources are fixed for a session.
- Real undo, redo and file load during a GUI session were not exercised against the cache. The reset handler is tested directly.

## Remaining bugs

Unchanged:

| ID | Description |
|---|---|
| RF3-010 | Rotate visualization shadowed by a duplicate method |
| RF3-013 | `break_repeatable` mutates a namedtuple |
| RF3-014 | Tweak symmetry mask overwritten |
| RF3-015 | Strokes T-extrude stub |
| RF3-016 | Relax 2D stub |
| RF3-019 | Dead updater module with a broken import |
| RF3-017 | Background registration skipped (by design) |

## Git

Not committed yet; pending approval.

## Status: **COMPLETE**

All acceptance criteria are met:

- Multiple sources work.
- Modifier-evaluated geometry is used.
- Queries are verified against an independent world-space reference.
- Cache invalidation is tested for every listed change.
- Sources stay byte-identical.
