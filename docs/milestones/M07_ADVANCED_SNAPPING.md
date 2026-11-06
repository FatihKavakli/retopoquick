# Milestone 07: Advanced snapping system

**Branch:** `m07/advanced-snapping`, based on `main` (`91da8ff`).
**Baseline:** `tests/baseline/m07_baseline.json`

## Inspection findings

- RF3 places and moves vertices by casting a ray from the cursor onto the source surface (`raycast_sources_Point2D`), or by moving a point to the nearest surface point (`nearest_sources_Point`). This happens through `set2D_vert`, `new2D_vert_point`, `snap_vert` and others, from 58 call sites.
- Snapping to retopology vertices happens inside the tools (automerge by pixel distance through `Accel2D`).
- **No source vertex, edge or feature snapping existed.** There was also no shared priority and no automatic projection choice.
- There is no snapping visualization besides the tools' own previews.

## Implemented features

1. **`retopoflow/rfmesh/snapping.py`.** Within the add-on it depends only on `source_query`; an architecture test enforces it.

   | Component | What it does |
   |---|---|
   | **Targets** | `SURFACE` (ray cast), `NEAREST` (world), `SOURCE_VERTEX`, `FEATURE_VERTEX` (corners), `FEATURE_EDGE` (closest point on the edge to the cursor ray), `FEATURE_MIDPOINT`, `TARGET_VERTEX`, `TARGET_EDGE`, `TARGET_MIDPOINT` (retopology geometry from the caller). |
   | **Screen-space snapping** (`snap_screen`) | Pixel tolerance, independent of zoom. Source elements are searched in world space around the surface point under the cursor, with the radius converted from pixels at that depth. Candidates must be visible from the eye (an occlusion ray cast). |
   | **World-space snapping** (`snap_world`) | Distance tolerance. |
   | **Priority** | Presets `VERTEX_FIRST` (corners and vertices before edges) and `EDGE_FIRST`. The first kind in the priority that has a candidate within tolerance wins. Ties are broken stably: distance, then kind order, then element. |
   | **Feature detection** (`detect_features`, numpy-vectorized) | Sharp dihedral angle (threshold), creases (`crease_edge`), UV seams, edges marked sharp, and optional boundary edges. Corners are feature-edge endpoints with a valence other than 2, or with a bend of more than 30°. |
   | **Feature cache** | Stored on the `SourceGeometry` from M06, so it has the **same invalidation**: mesh edits, modifiers, undo, load. Detection is lazy and runs only when feature snapping is used. |
   | **No self-snapping** | `TargetGeometry.exclude` removes moving vertices and every edge that touches them. |
   | **Hidden and excluded sources** | Never candidates, because sources come only from the `SourceIndex` (visibility and filter from M06). |
   | **Automatic projection** (`choose_projection`) | `PROJECT` along the view for a few vertices facing the viewer, `NEAREST` for many vertices or vertices facing away (RF4 behavior). |

2. **RetopoFlow 3 integration:**
   - **Vertex placement:** `set2D_vert` and `new2D_vert_point`, which PolyPen, Strokes, PolyStrips, moving and Tweak's raycast mode use, apply feature and source-vertex snapping when it is enabled. **When it is disabled (the default), the plain ray-cast path is unchanged.**
   - **Options → Snapping panel:**
     - Feature edges and corners (CAD) on/off.
     - Sharp angle.
     - Creases, UV seams and marked sharp.
     - Source vertices.
     - Distance in pixels.
     - Priority (Corners first / Edges first).
   - **Visual feedback:** after a feature or vertex snap, a colored marker is drawn at the snapped point for 0.75 s. Orange for corners and vertices, cyan for edges, yellow for midpoints.
3. **Test infrastructure:** `fast_uv_sphere`, a numpy builder with the same topology as `bmesh.ops.create_uvsphere`, which **takes about 3 minutes at 1024×512 in Blender 5.2**. The dense snapping test and the performance baseline now use it, and the B suite dropped from about 260 s to 34 s.

## Modified files

**Add-on:**

- New: `rfmesh/snapping.py`
- Changed:
  - `rf/rf_target.py` (`snap_settings`, `snap2D`, and their use in `set2D_vert` / `new2D_vert_point`)
  - `rf/rf_sources.py` (Snapper setup and teardown)
  - `rf/rf_drawing.py` (snap marker)
  - `config/options.py` (8 options)
  - `html/options_dialog.html` (Snapping panel)

**Tests and docs:**

- New: `tests/blender/test_snapping.py`, `tests/baseline/m07_baseline.json`, this file
- Changed: `tests/fixtures/generate.py` (`fast_uv_sphere`), `tests/blender/test_fixtures.py`, `tests/blender/perf_baseline.py`, `tests/gui/gui_session_cycles.py`, `tests/unit/test_architecture.py`, `docs/architecture/ARCHITECTURE.md`, `tests/README.md`

## Acceptance tests (actually executed)

| Scenario | Test | Result |
|---|---|---|
| **Organic sculpted surface** | Noisy sphere, 8k faces: 20 cursor positions | Snapping matches the plain ray cast within 1e-5 (float32 BVH). At 30° the noise produces **0 feature edges**, so CAD mode adds nothing spurious. |
| **Low-poly hard surface** | Box with a pocket | 24 sharp edges detected. A cursor 4 px off an edge lands exactly on it (y = −1, z = 1 to 1e-5). Near a corner: `VERTEX_FIRST` gives the corner (within 1e-5), `EDGE_FIRST` gives the edge. |
| **CAD-like** | Cylinder with a seam line, a creased ring and a marked-sharp ring | Seam 16, crease 32, marked sharp 32 and sharp angle 64 (the two cap rims), all counted exactly. With everything off: 0. |
| **Overlapping objects** | Two overlapping boxes | The front object is chosen. Elements of the back object hidden behind the front one are not offered (occlusion). |
| **Dense source** | 524k-face organic sphere | Surface snapping **0.03–0.04 ms per query**. Feature detection **1.7–1.9 s**, once per geometry. CAD-mode query **0.04–0.05 ms**. |
| **Thin surface** | 2 mm half-pipe shell | Every snapped point (feature mode, 25 px) is visible from the eye; nothing on the far side was chosen. |
| Transformed source | Rotation and non-uniform scale | Snapped points lie on the world-space feature segment within 1e-5. |
| Tolerance stability | At 3 zoom distances (6, 12, 30) | 7 px snaps and 9.5 px does not, at every distance (pixel tolerance independent of zoom). |
| Self-snapping | Moving vertex | Neither its own vertex nor its own edges are offered. The other vertex is. |
| Hidden and filtered sources | Hidden object, filter `OBJECT` | Never snapped to. Hiding the last source leaves no result. |
| World space | Near edge, corner, surface; far point | `FEATURE_EDGE`, `FEATURE_VERTEX` and `NEAREST` each where expected; `None` outside tolerance. |
| Projection strategy | Few facing / many / facing away | `PROJECT` / `NEAREST` / `NEAREST` |
| Feature cache invalidation | Bevel modifier added | The feature set changes after `refresh()`. |
| **G (live RF session)** | Vertex created 4 px inside the cylinder's sharp top rim | **Snapping off: 0.227 from the rim** (on the cap). **On: 1.5e-8** (`FEATURE_MIDPOINT`). The test resets the options afterwards. |

**Totals:**

| Suite | Result |
|---|---|
| U | 34 pass, 6 xfail |
| B | 84 pass (13 snapping + 1 fixture new), 1 xfail |
| G | 9/9 |
| Comparison with the M06 baseline | No regressions |

## Accuracy limitations

- **Screen-space source-element snapping needs a surface under the cursor.** Off the silhouette, only retopology targets can snap.
- **Occlusion** uses a ray cast to each candidate with a small tolerance. Candidates on silhouette edges seen exactly edge-on can be rejected or accepted inconsistently.
- **The search radius** is computed at the depth of the surface hit. Feature edges far in front of or behind that depth (deep grooves) can be missed within the pixel tolerance.
- **Feature detection** uses dihedral angles of the *evaluated* mesh. Subdivided or bevelled sources have softer angles, and an edge loop that bends gradually by up to 30° per segment produces no "corners" (by design).
- Results are float32-limited (BVH and evaluated mesh), about 1e-6 of the object size.
- **In RF3, only `set2D_vert` / `new2D_vert_point` use the new snapping.** Snaps done by `snap_vert` (nearest), Contours, PolyStrips curves and Relax are unchanged. Retopology-vertex snapping is still each tool's own automerge.

## Performance limitations

- **Feature detection:** about 1.8 s per 524k faces, at the first CAD snap after any geometry change (for example after editing a source). Cached after that.
- **Source-vertex snapping** builds a KD-tree of all evaluated vertices the first time, about as costly as detection. It is cached the same way.
- **With CAD snapping off**, the per-query cost is unchanged (one ray cast).
- **The occlusion check** costs one extra ray cast per candidate within the radius, typically only a few.

## Not verified

- The snap marker's appearance (V check). The drawing code runs without errors in G sessions, but nothing checks pixels.
- Real mouse use with each tool (I-03 to I-09).
- Blender versions other than 5.2.3.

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

All six acceptance scenarios pass, and the listed requirements are tested:

- configurable priority
- predictable feedback (marker colors by kind; appearance not verified automatically)
- stable, zoom-independent tolerance
- correct transforms
- no self-snapping
- no hidden or excluded sources
- optional CAD mode with no cost when off

The accuracy and performance limits are documented above.
