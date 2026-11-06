# HOTFIX 13A: retopology tool bugs and mirror performance

**Branch:** `hotfix-13a`, based on `main` (`a66b0e5`, after M13).
**Baseline:** `tests/baseline/hotfix13a_baseline.json`
**Not started:** Milestone 14.

## Inputs

- **RF4 product page** (`RetopoFlow 4 - Superhive.htm`): read first, as asked. It is marketing text. For PolyStrips it says strips snap to nearby geometry and their width and segment count can change at any time. For PolyPen it says "it can even be used as a knife" for partial loops and quad junctions. It has no screenshots of problems.
- **Screenshots:** the brief mentions "attached screenshots" of PolyStrips topology problems. **None were attached.** The other downloaded files are page scripts. The PolyStrips problems were therefore reproduced from the written description, with the scenarios listed under Issue 3.
- **Mirror display mode names:** this code base is RF3. Its display modes are **None / Plane / Edge / Face**, not RF4's None / Applied / Wire / Solid. All four RF3 modes were profiled and kept.

## Test environment

- Blender 5.2.3 LTS, Windows 11.
- **U:** unit tests, system Python.
- **B:** `blender -b`.
- **G:** a real Blender window. The G scripts drive the real tool handlers with synthetic mouse positions and strokes in a live RetopoFlow session.
- **Not automated:** no human mouse and no visual judgement. The visual result of the mirror Edge/Face display and the feel of the tools need a check by eye in Blender (see the end of this file).

---

## Issue 1: Mirror display performance. Status: COMPLETE (visual check by eye pending)

**Reproduction.** `tests/gui/gui_profile_mirror.py` uses:
- a source of 262,088 faces;
- a target with a Mirror modifier (X, clip);
- an RF session in which each mode is measured for redraw time and for a simulated mouse move (tool update + redraw), with X and with XYZ symmetry.

**Root cause.**
- In Edge and Face mode, `rf_drawing.draw_target_and_sources` drew **every source mesh again, twice per frame** (above and below passes) with the full mesh shader, only to tint it near or beyond the mirror plane.
- The target frame was also computed every frame.
- No buffers were rebuilt; the cost was the full source redraw.
- None and Plane do not do this, which is why they felt fast.

**Fix.**
- **Computation separated from drawing.** `rfmesh/mirror_viz.py` (numpy, no add-on imports) computes:
  - Edge: the segments where the evaluated source surface crosses each enabled mirror plane, which is what Edge mode shows;
  - Face: the source triangles on the mirrored side.
- **Planes in the target frame.** The planes are taken in the target's local frame, so they follow a moved or rotated target.
- **Cache.** `MirrorVizCache` keeps the geometry keyed by mode, axes, target matrix, sources and their matrices, and the normal offset.
  - `RetopoFlow.mirror_viz_update()` runs from the modal update and when visualization options change, never in a draw callback.
  - It rebuilds only when the key changes.
  - The draw callback only draws the cached batches.
- **Cleanup.** Geometry and batches are released when the mode becomes None or Plane, and at session end (`free_mirror_viz`, isolated teardown step).
- **Edge case fixed during testing.** Vertices lying exactly on the plane (symmetric meshes have a vertex row at x = 0, with float32 noise of about 1e-7) are treated as on the plane, so the crossing line has no gaps and nothing is drawn twice. Before this fix the Edge line came out as zero-length segments; the B tests found it.

**Before / after** (ms per full window redraw, 30 frames; ms per simulated mouse move; 262k-face source):

| Axes | Mode | Redraw before | Redraw after | Mouse move before | Mouse move after | Cached elements after |
|---|---|---|---|---|---|---|
| X | None | 29.50 | 29.47 | 30.00 | 29.08 | none |
| X | Plane | 29.60 | 28.67 | 30.00 | 29.02 | none |
| X | Edge | **42.77** | **28.35** | **43.36** | **28.94** | 724 segments |
| X | Face | **43.93** | **29.88** | **42.82** | **28.97** | 261,364 triangles |
| XYZ | None | 29.75 | 28.95 | 30.52 | 29.49 | none |
| XYZ | Plane | 30.21 | 29.40 | 30.45 | 29.76 | none |
| XYZ | Edge | **42.69** | **29.12** | **43.07** | **29.58** | 724 + 724 + 0 segments |
| XYZ | Face | **42.86** | **28.74** | **43.46** | **31.09** | 261,364 + 261,364 + 522,728 triangles |

- Edge and Face cost about **13–14 ms per frame** more than None before the fix; after it they are within measurement noise of None.
- About 29 ms is Blender's own frame cost with this dense source, the same in every mode.
- Building the cache once takes well under a second for 262k faces (B test).

**Tests.**
- **B** `test_mirror_viz.py`, 9 tests: planes in all orientations, vertices exactly on the plane, offset, mirrored side for x/y/z, transformed plane, 262k-face speed, cache key.
- **G** viewport cycle, step 9:
  - Edge geometry is built once and drawn from the cache;
  - the segments lie on the plane;
  - an unchanged state does not rebuild, and moving a source does;
  - Face contains only mirrored-side triangles;
  - enabling an axis rebuilds;
  - Plane and None release the geometry;
  - the geometry is freed at exit.
- **G** profiler (informational).

**Visual difference to check.**
- **Face:** RF3 tinted the source per pixel. Now the mirrored-side source triangles are drawn semi-transparently with the symmetry color. The edge at the plane follows the triangles: triangles are kept whole, not clipped.
- **Edge:** a 3 px line along the crossing.
- Colors come from the existing symmetry color roles and the symmetry effect option.

---

## Issues 2 and 6: PolyPen knife activation distance; selection picks far away. Status: COMPLETE

Both had the same main root cause, in the picking code shared by every tool.

**Reproduction.** `tests/gui/gui_probe_picking.py`:
- Runs the Select tool's and PolyPen's nearest-element queries for a 36 × 24 grid of mouse positions in 9 setups. The setups vary target position and rotation, mirror X / XY, zoom in and out, mesh density, and include a thin two-sheet surface.
- Checks every result against an independent reference: the screen distance computed with `bpy_extras` and mirror images taken in the target's local frame.

Before the fix:

| Setup | Results farther than the select distance |
|---|---|
| target at origin, no mirror / mirror X | 0 |
| moved, mirror X | 23 of 46 verts, 56 of 112 edges, 56 of 112 faces (up to **325 px** away) |
| moved + rotated, mirror X | 22 / 51 / 52 (up to **585 px**) |
| moved + rotated, mirror XY | 65 / 150 / 155 |
| zoom in | 8 edges, 30 faces (up to **853 px**) |
| zoom out | 6 / 6 / 6 |
| dense | 56 / 56 / 56 |

After: **0 in every setup**, and 0 picks of the hidden back sheet of the thin surface.

**Root causes.**
1. **Mirror images in the wrong frame.** `rf_target._iter_symmetry_points` mirrored **world** coordinates around the **world origin**, but the Mirror modifier mirrors in the target's local frame. With the target moved or rotated, every element had a phantom image somewhere nothing is drawn. Clicking or hovering there picked the element, which is the "far spot". PolyPen used it as knife or edge candidate the same way.
2. **Images out of alignment.** `iter_point2D_symmetries` dropped images that were off-screen or facing away. Callers zip the image lists of an edge's or face's vertices, so vertex A's mirror image was paired with vertex B's real image, which makes phantom edges and faces. This happened especially when zoomed in.
3. **PolyPen preview and cut used different distances.**
   - PolyPen previewed the cut into an edge up to `polypen insert dist` (15 px) but cut only within `polypen merge dist` (10 px). Between 10 and 15 px it showed one thing and did another.
   - The cut point on the edge was the closest 3D point to the *source surface hit*, so it drifted along the edge when the target is above the surface or the view is oblique: 28 px from the cursor in the test.

**Fixes.**
- `_symmetry_world_reflections`: the reflections are `M @ S @ M⁻¹` for each enabled axis combination, with normals through the inverse transpose, cached per target matrix and axes.
- `iter_point2D_symmetries` returns one entry per image, `None` for an image that cannot be used, so images stay aligned.
  - Points up to one region size outside the region are kept, so an edge that reaches off-screen while zoomed in stays pickable.
  - `Accel2D` and the face and edge queries skip `None` pairs and partial face images.
- PolyPen cuts the edge it previews: nearest edge within the merge distance, otherwise within the insert distance.
- The cut point is the point of the edge closest to the mouse ray, so the cut ends under the cursor.
- **Unchanged:**
  - thresholds are screen pixels scaled by the UI scale, so they are stable across zoom and DPI;
  - vertices before edges, nearest first;
  - interior face cuts (loose cuts into a face) and knife cuts through several faces.

**Tests.**
- **G** picking probe, 9 setups (above), now part of `run_all.py --gui`.
- **G** PolyPen cycle, new knife checks with the selected vertex several faces away:

  | Cursor position | Result |
  |---|---|
  | 4 px from an edge | cuts to that edge, ending 4.0 px from the cursor |
  | 12 px (between merge and insert distance) | cuts the previewed edge (12.5 px) |
  | inside a face, 59 px from its sides | no edge cut |
  | two edges in reach (5 px and 12 px) | the closer one is cut |
  | zoom ×0.6 and ×1.8 | the edge is a candidate at 6 px, not at insert distance + 6 px |

  The existing multi-face knife and the other PolyPen modes are unchanged.
- **G** selection cycle unchanged and passing.

---

## Issues 3 and 4: PolyStrips topology and duplicate protection. Status: COMPLETE

**Reproduction.** `tests/gui/gui_polystrips_hotfix.py` drives the real stroke handler on a flat source, top view, in four phases: plain, non-uniform object transform, uneven quads, Mirror X with clipping.

**Root causes.**
- **A (start position).**
  - If the stroke started on a face, the strip attached to the face's boundary edge most aligned with the stroke, *and* the whole stroke was still built. From a strip's interior the new quads therefore ran back over the existing ones and attached in the middle.
  - Only strokes starting just outside a strip's end edge worked.
- **B (duplicates).** Nothing checked existing geometry under the stroke. Drawing the same stroke twice built a second strip on top of the first.
- **C (mirror).** Mirrored-side stroke points were dropped, but the rails, which are half a width to each side, could still cross the plane. Vertices were written without the symmetry clamp that RF applies when a vertex is moved.
- **D (width).**
  - Snapped sizing used the *average* of the attached edges as a constant width, so the first and last quads jumped from the edge's length to the average.
  - The segment length was always the width (square quads), not the length of the strip being extended.
  - Brush sizing jumped from the attached edge's length to the brush width in one quad.
- **E (connections).**
  - Faces were oriented one by one by the source normal. That can flip single faces on a twisting surface, and gives a flipped seam when the attached faces face the other way.
  - Nothing validated the result.

**Fixes (smallest systems).**
- `polystrips_ops._ps_classify`: for each stroke point it finds the visible target face under it, using the same containment picking as everywhere else.
  - **Whole stroke over faces** (or its outside part shorter than the brush radius): **duplicate**. Nothing is created; the existing faces are selected (reuse), with a message.
  - **Leading or trailing part over faces:** trimmed. The strip attaches to the **boundary edge the stroke actually crosses** when it leaves or enters the faces. This covers a start at a strip end, in a strip's interior, on any face, or in previously generated geometry, and also a stroke reversed into a strip.
  - **Faces in the middle**, or **leaving through an inner edge:** ambiguous. Rejected with a viewport message, nothing created.
  - Free ends near a boundary edge (within the brush) still attach as before.
- `strip_ops.width_profile`:
  - **Snapped** interpolates linearly between the two attached edges, or keeps the one edge's length.
  - **Brush / Fixed** ease from the attached edge's length to the method's width over two of the larger widths.
- `strip_ops.spacing_hint`: snapped strips that extend a strip use its quad length for the segment count.
- `strip_ops._orient_like_neighbours`: one orientation for the whole new strip. It matches the winding of attached faces across shared edges, or the majority facing away from the source when nothing is attached.
- **Mirror:** with a Mirror modifier, `_ps_space().to_local` applies RF's `symmetry_real`. Points on the mirrored side or within the symmetry threshold go onto the plane, on the source's cross-section.
- **Validation (shared, below):** after building, the new faces are checked. Any problem cancels the undo step and shows the first problem. Segment count and width changes are validated too.

**Tests.**
- **G** PolyStrips scenarios: 24 / 24 pass. Plain and non-uniform transform phases, 10 scenarios each:
  - first strip;
  - endpoint start (width 0.395 = strip width 0.395);
  - interior start (trimmed, attached at the end edge, nothing left of it);
  - reversed stroke ending inside the strip;
  - repeated identical stroke: nothing created, the existing 5 faces selected, message shown;
  - parallel stroke 0.7 widths beside the strip: rejected, "5 new face(s) overlap existing faces";
  - T junction from the strip interior: attached to its side;
  - alongside the boundary;
  - a strip connecting two previously generated strips;
  - folded start: a stroke leaving an end edge parallel to it would fold its first quad. It is rejected ("new edge runs over an existing vertex"). In the first full run this case was hidden inside the "connecting strips" scenario: the validation rejected the folded middle strip, which RF3 / M12 created silently.

  Uneven quads phase:
  - snapped width between edges of 0.3 and 0.8: 0.3 / 0.4 / 0.5 / 0.6 / 0.7 / 0.8;
  - brush stroke from inside one quad into the other: eased from 0.3 to 0.8, no jump.

  Mirror X with clip phase:
  - stroke crossing the plane: stops on it, minimum local x = 0, two vertices on the plane;
  - strip 0.3 widths from the plane: no vertex crosses.
- **B** `test_topology_check.py`, strip attachment tests: snapped interpolation, spacing of the extended strip, brush easing, winding against a flipped neighbour, mirror clamp.
- Existing B (`test_strip_ops` 20/20) and G PolyStrips cycle still pass.

---

## Issue 5: Strokes neighbour connection. Status: COMPLETE (one limitation, below)

**Root cause.**
- Equals strips reused existing vertices only at their own points (`snap_tol`), and merged sides afterwards only with Automerge.
- T strips never looked at neighbours.
- The number of rows came from distance ÷ edge length, so it could disagree with a neighbouring column. A rotated, non-uniformly scaled object gave 1 row where the hole's sides have 2. The quad's side then ran over the neighbour's middle vertex (a T junction).

**Fix** (`stroke_ops`, world space, relative to the selected edges, not world axes or screen axes):
- `equals_rows` / `t_rows`: row computation without creating anything, used both by the operation and by the preview.
- `side_connections`: for each side of the new strip (each end of the selected edge strip), the column points of rows 1… are matched in order to existing boundary vertices within 0.4 × the average selected edge length.
  - A side connects only if its first match is **edge-connected to the selected edges' end vertex** (it continues the topology already there), or the matches form a chain of boundary vertices along the **whole** column (another boundary running alongside).
  - Each step must follow a boundary edge, so the column never jumps.
  - A lone nearby vertex, or a boundary covering only part of the side, is **not** connected.
  - When several chains qualify, the choice is predictable: connected to the selected edges first, then the longer chain, then the smaller mean distance.
- `column_rows_hint` (vertex count matching): when the neighbour columns reach the stroke's row, the number of rows is their number of edges.
- **Up / down:** the stroke's row reuses existing vertices on that side (M13 behaviour). The other side is never touched (test).
- **Preview:** while the stroke is drawn, the connections are computed outside drawing, throttled to 80 ms, and drawn as dashed lines and dots to the vertices that will be used. Nothing is created until the stroke ends.
- **Option:** "Connect to neighbors" in the Strokes options (Automerge section), on by default.
- `_orient`: one orientation for the new faces, matching attached faces.
- **Mirror:** new vertices stay on the real side, as in PolyStrips.
- **Validation:** shared; a failing result is cancelled with a message.

**Tests.**
- **B** `test_strokes_neighbors.py`, 13 scenarios × 4 variants (horizontal, vertical, rotated + non-uniformly scaled object, rotated vertical), **52 / 52**:
  - neighbour on the stroke side;
  - neighbour on the other side;
  - neighbours on both sides (only the stroke side connects, the other is untouched);
  - side columns continuing existing faces;
  - T strip side to a column;
  - several candidates (the continuation wins over a closer partial boundary);
  - uneven column within tolerance;
  - column too far, not forced;
  - hole fill, all four sides;
  - row count follows the neighbour columns;
  - lone nearby vertex not connected;
  - island alongside the whole side connected;
  - island along part of the side not connected.
- **G** `gui_strokes_hotfix.py`, real tool, **5 / 5**:
  - Equals with neighbour columns;
  - hole fill;
  - rotated viewport (selected edges vertical on screen);
  - rotated and scaled object with rotated viewport and hole fill;
  - option off.

  In each, the preview shows the 4 connections while the mesh is still unchanged; the result has only the interior points as new vertices, and the whole mesh validates clean.
- Existing B (`test_stroke_ops` 19/19) and G Strokes cycle still pass.

**Limitation.** The preview shows the deterministic choice. There is no key to cycle through alternative solutions; the option turns connection off. This is reported rather than invented.

---

## Shared topology validation. Status: COMPLETE

`rfmesh/topology_check.check(bme, new_faces, …)` looks at the generated faces and what they touch, not only at counts. It checks for:
- repeated or too few vertices, faces without area;
- zero-length edges;
- duplicate faces (also against existing faces);
- duplicate vertices (KD-tree);
- **overlapping faces**: sample points inside each new face lying on an existing face that shares no vertex with it (BVH);
- **new edges running over an existing vertex** (T junctions, edges laid on existing edges);
- non-manifold edges;
- **winding** opposite to a neighbour across a shared edge;
- **mirror plane** violations.

It is used by PolyStrips (strokes, segment count, width), Strokes (Equals, T) and PolyPen (every insert). On a problem, the operation's undo step is cancelled and the first problem is shown in the viewport.

**Not checked:** "unexpected boundary changes" and "disconnected geometry" are not separate checks. New strips may legitimately start a new island, and boundary changes are what these tools do. Overlap and duplicates cover the harmful cases.

**Bug found by it.** PolyPen's Quad-mode edge extrusion created quads wound opposite to their neighbours (a flipped seam). Fixed in `polypen_ops.extrude_edges`, with a B regression test.

**Tests.**
- **B** `test_topology_check.py`, 14 tests: clean attachment, overlap, separate neighbour (no false positive), duplicate, zero length, non-manifold, flipped winding, edge over a vertex, mirror plane, and the strip attachment tests.

---

## Modified files

- **New**
  - `retopoflow/retopoflow/rfmesh/mirror_viz.py`
  - `retopoflow/retopoflow/rfmesh/topology_check.py`
- **Changed**
  - `retopoflow/retopoflow/rf/rf_drawing.py`: mirror cache, batches, draw
  - `rf/rf_fsm.py`: update hook
  - `retopoflow.py`: teardown step
  - `rf/rf_target.py`: symmetry reflections, aligned images
  - `addon_common/common/maths_accel.py`: `None` images
  - `rfmesh/rfmesh.py`: partial face images
  - `rftool_polypen/polypen_insert.py`: candidate edge = previewed edge, cut point under the cursor, validation
  - `rfmesh/polypen_ops.py`: extrusion winding
  - `rftool_polystrips/polystrips_ops.py`: classification, trimming, duplicate/ambiguous rejection, mirror clamp, validation
  - `rfmesh/strip_ops.py`: width profile, spacing hint, orientation
  - `rftool_strokes/strokes_insert.py`: connections, row count, preview, mirror clamp, validation
  - `rfmesh/stroke_ops.py`: row planners, side connections, row hint, orientation
  - `rftool_strokes/strokes_options.html`, `config/options.py`: "Connect to neighbors"
- **Tests**
  - B: `tests/blender/test_mirror_viz.py`, `test_topology_check.py`, `test_strokes_neighbors.py`; `test_polypen_ops.py` (winding)
  - G: `tests/gui/gui_profile_mirror.py`, `gui_probe_picking.py`, `gui_polystrips_hotfix.py`, `gui_strokes_hotfix.py`; `gui_session_cycles.py` (mirror checks in the viewport cycle, knife distance checks, insert through the real insert state)
  - U: `tests/unit/test_architecture.py` (new modules)
  - Runner: `tests/run_all.py` (G scripts)
- **Docs:** `docs/architecture/ARCHITECTURE.md`, `tests/README.md`, this file.

## Full run

`python tests/run_all.py --gui --save-baseline hotfix13a_baseline`:

| Category | Result |
|---|---|
| U | 86 pass, 5 xfail (known RF3 issues, unchanged) |
| B | 273 pass, 1 xfail (unchanged) |
| G | 57 pass: 19 session cycles + 9 picking setups + 24 PolyStrips + 5 Strokes scenarios |

- Against `m13_baseline.json`: no regressions, no fixture integrity changes.
- The performance lines flagged by `compare_results.py` (+25–70 % in source query micro-benchmarks) come from code this hotfix does not touch. The run-to-run spread on this machine is of that order.

**Verdict.** All four items are COMPLETE in automated Blender testing, in a real Blender window with real tool handlers. Still pending: the visual and feel checks below, which need a person at the screen.

## Needs a check by eye in Blender (not automatable here)

1. **Mirror Edge and Face display.** Is it acceptable: line width, transparency, the triangle edge at the plane in Face mode? And does it feel smooth with your own dense meshes?
2. **Picking with your scene** (a moved or rotated retopology object with a Mirror modifier). Clicks and PolyPen knife previews should stay under the cursor.
3. **PolyStrips:** the messages for duplicate or ambiguous strokes, and the feel of the width easing.
4. **Strokes:** the dashed connection preview while drawing.
