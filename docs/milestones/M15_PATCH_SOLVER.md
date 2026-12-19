# Milestone 15: Patch Solver and AutoFill

**Branch:** `m15/patch-solver`, based on `main` (`c9098ba`, after M14).
**Baseline:** `tests/baseline/m15_baseline.json`
**References read first:**
- https://docs.retopoflow.com/v4/patches.html
- https://docs.retopoflow.com/v4/general.html
- https://docs.retopoflow.com/v4/changelist.html (4.2.0 / 4.2.1)

## 1. What RF4 specifies

- **Purpose:** a context-aware fill.
  - The selected boundary edges are grouped into strips.
  - A **preview** of the new faces is shown.
  - F, Enter or Ctrl LMB creates them.
  - Settings appear in the tool properties and, after creation, in the **redo panel**.
- **Selections:**
  - a corner vertex (a quad, F2-like);
  - straight edges (face steps; Ctrl / Shift Scroll for steps and width; the step continues to a sharp corner at the end);
  - L shapes (rectangle);
  - bridges (two roughly parallel strips; Ctrl Scroll for cuts);
  - C / U shapes;
  - holes (a whole closed boundary; complex shapes may need to be filled in sections);
  - lofts (two or more closed loops facing each other; Ctrl Scroll for cuts, Shift Scroll for twist; several loops at once since 4.2.1);
  - any **n-gon** (replaced by a patch);
  - **notched shapes** (4.2.1).
- **Corners:**
  - yellow dots, set automatically by the **Split Angle**;
  - toggled with Ctrl LMB, draggable;
  - reset with Esc or Reset Corners;
  - 4.2.1 fixed showing a single corner.
- **Solution / Offset:**
  - when edge counts do not match (bridges, C shapes, holes), there are several ways to complete the patch;
  - **quads whenever possible, an inner n-gon or triangle offered when all quads are impossible**;
  - Ctrl Scroll cycles solutions, Shift Scroll cycles offsets (variants of a solution);
  - non-quads are highlighted;
  - a solution's **poles** (3 or 5 edges) have a draggable control point.
- **Smooth** relaxes the new interior vertices.
- **AutoFill** (4.2.0):
  - tapping F fills the selection with **the Patches algorithm**; holding F gives the interactive preview;
  - it is also an operator outside RetopoFlow (F, context menu, Edge / Face menus) with a redo panel;
  - solve type and corner angle are in that panel (4.2.1).
- **Lofting** uses smooth interpolation (4.2.1).

## 2. What RF3 had (inspection before the change)

- `rftool_patches/patches.py` was the only Patch code.
  - Strips by angle, then shapes O / eye / tri / rect / ngon / I / L / C.
  - A non-destructive 2D preview (`previz`).
- **It only filled:**
  - rect (equal opposite counts);
  - L;
  - C (equal legs);
  - I bridges (equal counts).
- **It had nothing for:**
  - holes (O / eye / tri / ngon were detected but got no fill);
  - unequal counts, lofts, n-gon replacement;
  - offset / solution / twist / smoothing;
  - validation or quality ranking;
  - AutoFill.
- `RFTarget.holes_fill` is Blender's n-gon hole fill and is unrelated.
- **Shared systems reused:**
  - `mesh_ops` (atomic topology);
  - `topology_check` (HOTFIX 13A);
  - RF's undo stack (inside a session, Blender undo exists only at session entry and exit);
  - the mirror clamp `symmetry_real`;
  - `source_query` (sources outside RF).
- **Architecture problems:**
  - The solving was inside the tool, so it could not be tested or used outside RF.
  - There was no strategy or scoring layer, no count matching and no validity information for the preview.

## 3. Architecture

`retopoflow/rfmesh/patch_solver.py` is new. It imports only `mesh_ops` and `topology_check` (architecture test). It is pure: BMesh plus callables `to_world`, `to_local` (target transform and mirror clamp) and `project` (source surface).

```
selection --extract--> PatchInput (ordered, oriented boundaries; corners; kind)    cached by the tool
          --generate--> candidate solutions (strategies, each knows its kind)        per parameter change
          --finish----> projection, smoothing, one winding matching the neighbours
          --quality---> aspect, angles, area CV, poles, tris, n-gons, vertex surface deviation -> score
          --validate--> the best N built in a COPY of the BMesh + topology_check + limits
          --preview / commit (the real BMesh changes only here, atomically)
AutoFill = extract + solve + best VALID solution + commit  (same functions)
```

**Boundaries** (`extract`):
- Selected boundary / wire edges are split into chains; branching is rejected.
- Each chain is ordered with the fill area on the **left** of the traversal (existing faces on the right) about the average normal of the neighbouring faces.
- It starts at the lowest-index vertex, so the order is stable and never reverses between solutions.
- Stored per boundary: world positions, normal, interior angle per vertex, corners.
- Wire edges take the side towards the cursor.
- **Classification:** holes, loft (closed loops facing each other along the line through their centres, similar sizes), bridge (two open), open (one open), corner vertex, replace (selected n-gons), or invalid with a message:
  - mixed closed and open;
  - three or more open boundaries;
  - branching;
  - n-gon faces without a single outer loop.
- **Classification text:** quad-like, concave / L-shaped, notched, without corners, with k corners, step, L, C, bridge, loft, replace.

**Corners** (`detect_corners`, configurable):
- the angle between the two boundary edges below the **Split Angle** (convex and concave);
- open ends;
- **existing topology:** a boundary vertex whose number of existing faces differs from the boundary's usual count, with a noticeable bend (hole corners in a quad mesh have 3 faces, sides 2);
- user overrides (Ctrl LMB toggles; Esc / Reset Corners clears them).

## 4. Strategies

| Strategy | Used for | What it does |
|---|---|---|
| GRID | 4-sided, opposite sides equal | Transfinite (Coons) grid from the four boundary curves, or linear rows. All quads. |
| ROWS | 4-sided, one opposite pair equal | Rows between the equal pair. Their counts change by 2 per **3-to-1 quad pattern** (2 new vertices, 2 poles); an odd difference adds **one controlled triangle**. **Offset** moves where the patterns or triangle sit. |
| Corner shift | 4 corners, both pairs unequal | A corner moved by ±1 / ±2 along the boundary so a pair matches (corner positioning), then GRID / ROWS. |
| Virtual corners | fewer than 4 corners (round / eye / triangular holes) | Corners added in the middle of the longest spans. With no corners at all, 4 corners balancing the sides (several sizes); **Offset** rotates where they start. |
| SPLIT | concave, L, C, notched holes | Chords from concave corners, along an incident edge's direction and inside the hole (2D tests on the boundary's plane). The hole is split and each part solved recursively. The chord's vertex count keeps both parts even, so all quads stay possible. |
| BRIDGE | two open boundaries | Rails between their ends with **Segments** rows (automatic from the distance), then ROWS. Unequal counts get patterns or one triangle. |
| LOFT | closed loops in sequence | Loops oriented about the axis; **Twist** = correspondence offset. **Segments** in-between loops with Catmull-Rom (smooth) interpolation through the neighbouring loops, cyclic ROWS for unequal counts. Two sides of an existing band are not bridged. |
| STEP / L / C | one open boundary with 0 / 1 / 2 inner corners | Face steps (**Steps**, width = average edge). The first step ends on the neighbouring boundary vertex when it continues in that direction (F2-like). L completes a parallelogram; C closes with a virtual side. |
| CORNER | one selected vertex between two boundary edges | One quad. |
| REPLACE | selected n-gons | Its boundary is solved as a hole; the n-gon is removed only by commit, after validation. |

**Vertex count matching:**
- The ROWS patterns spread the difference evenly over the rows and along each row (`_spread`, rotated by Offset).
- Corners are never moved silently: only the corner-shift candidates move them, and they are labelled.
- Nothing is connected by nearest neighbour.
- When all quads are impossible (odd total), the solution says so: it has 1 triangle, highlighted orange in the preview.

**Interpolation and smoothing:**
- Coons (default) or linear interior.
- New points are projected onto the source.
- **Smooth** = Laplacian relaxation of the **new** vertices only, re-projected each pass. Boundary, corners and existing vertices never move.

**Ranking:**
- The score combines:
  - aspect (mean and max);
  - triangles and n-gons;
  - poles;
  - area variation;
  - smallest angle;
  - vertex surface deviation.
- Identical topologies are merged.
- The best `validate_top` (6) are validated; the rest are marked "not validated" and are never committed.

## 5. Validation

`validate` builds the solution in **a copy of the BMesh** (with the replaced n-gon removed there) and runs the shared `topology_check`:
- duplicate vertices / faces;
- overlapping faces;
- edges over existing vertices (T junctions);
- degenerate faces, zero-length edges;
- non-manifold edges;
- winding against neighbours;
- mirror plane.

It also applies quality limits: max aspect 12, min angle 4°. A failing solution is shown **red** with its first reason and cannot be committed. Commit runs in `mesh_ops.transaction`, and the tool checks the real result again; on a problem the RF undo step is cancelled.

`topology_check` now limits itself to the neighbourhood of the new faces: their bounding box grown by the longest new edge. Before, it scanned the whole mesh, which was the profiled bottleneck. PolyStrips and Strokes gain from this too.

## 6. Tool, preview, AutoFill, undo

**Patches tool** (`rftool_patches/patches.py`):
- The solver replaces RF3's `_recompute`.
- The **analysis is cached** by selection, corners, split angle and BMesh. Solution parameters only re-solve.
- **Preview** (post-2D drawing, the BMesh is untouched):
  - new faces green, triangles / n-gons orange;
  - poles magenta, corners yellow;
  - an invalid solution red;
  - a status text: classification, solution i/n, description, problems.
- **Parameters** in the options panel:
  - Split Angle, Solution (with < > buttons), Offset, Segments, Twist, Steps, Smooth;
  - Interpolation (Coons / linear), Reset Corners, Fill, AutoFill.
- Ctrl Scroll / count keys change Segments (or Steps). Esc resets the corners. F / Enter / the Fill button commit.
- Deselecting clears the preview.
- Commit = **one RF undo step**. RF undo restores the exact previous mesh; RF redo reapplies it.
- Inside a RetopoFlow session there is no Blender redo panel: the session is modal, and Blender undo exists only at its start and end. The same parameters stay editable in the preview before committing.

**AutoFill:**
- *Patches → AutoFill* (inside RF).
- **`cgcookie.retopoflow_autofill`**, a normal Edit Mode operator (outside RF):
  - in the Edit Mode **Edge and Face menus**;
  - `bl_options = {'REGISTER', 'UNDO'}`, so it is **one Blender undo step** and its settings (Solution, Offset, Segments, Twist, Steps, Split Angle, Smooth) are in the **redo panel**;
  - it projects onto the other visible meshes (`source_query`) and respects a Mirror modifier with clipping.
- Both call `patch_solver.autofill` → extract → solve → best **valid** solution → commit. If nothing valid exists, they do nothing and report the classification and the reason.

## 7. Tests

### B: `tests/blender/test_patch_solver.py`, 26 tests, all pass

Each acceptance test checks: **mesh unchanged while solving (preview)**, best valid solution, topology / quality expectations, commit, `topology_check` + `mesh_ops.validate` of the result.

| # | Case | Result |
|---|---|---|
| 01 | simple 4-edge hole | 1 quad, no new vertex |
| 02 | long 6×2 hole | 12 quads, 0 poles, aspect ≤ 1.05 |
| 03 | equal bridge, Segments 4 and 2 | 24 / 12 quads, 0 poles |
| 04 | unequal bridges 6:4, 6:3, 6:2 | all quads / 1 triangle / all quads, 0 n-gons |
| 05 | L hole | SPLIT, 0 triangles |
| 06 | C hole | 0 triangles |
| 07 | concave hole | 0 n-gons |
| 08 | notched hole | 0 triangles |
| 09 | irregular (jittered) hole | 0 triangles |
| 10 | two parallel loops, Segments 3 | 48 quads, 0 poles; Twist 1 valid |
| 11 | loops 16 vs 12 | 0 triangles, 0 n-gons |
| 12 | three bands (4 loops) | only the two open ends remain |
| 13 | n-gon replacement | n-gon gone, only quads, surrounding untouched |
| 14 | strong corners + corner override | 4 corners, 0 poles; overridden corners still valid |
| 15 | round hole without corners | 0 triangles, alternatives exist, Offset valid |
| 16 | pole on the boundary | valid |
| 17 | surrounding quad flow | the 9 new vertices lie exactly on the grid lines |
| 18 | patch at the mirror plane | no vertex beyond x = 0, mirror check clean |
| 19 | curved surface (cylinder) | vertex surface deviation < 1e-6 |
| 20 | hard surface (cube top) | deviation < 1e-6 |

Safety and parameters: branching / mixed selections rejected; AutoFill = solver, refuses with an error on an empty selection (mesh unchanged); Offset / Smooth / Linear / Split Angle re-solve without touching the mesh; corner vertex quad; face steps; commit refuses an invalid solution.

### G: `tests/gui/gui_patches.py`, 49 scenarios, all pass

Real Patches tool in a live session. For each of: simple hole, long hole, L, C, notched, concave, irregular hole, unequal bridge, n-gon replacement, 2-loop loft, 3-band loft:
- preview: **mesh unchanged** (counts and coordinates), solution valid, a parameter change **re-solves without re-analysing**;
- Fill commits a valid patch;
- **RF undo restores exactly, RF redo reapplies**;
- **cancel (deselect) clears the preview**, mesh unchanged.

Standalone operator:
- fills a hole;
- **Blender undo restores, Blender redo reapplies**;
- runs again with redo-panel settings;
- **refuses an ambiguous selection** with the mesh unchanged.

**Preview timing** (analysis + solve / parameter change only):

| Case | Analysis + solve | Parameter change |
|---|---|---|
| simple hole | 6.5 ms | 4.1 ms |
| long hole | 9.1 ms | 7.0 ms |
| L | 13.1 ms | 10.6 ms |
| C | 25.0 ms | 18.8 ms |
| notched | 16.0 ms | 14.1 ms |
| concave | 15.3 ms | 13.0 ms |
| irregular | 9.1 ms | 6.1 ms |
| unequal bridge | 11.2 ms | 8.9 ms |
| n-gon | 7.2 ms | 4.9 ms |
| 2-loop loft | 13.8 ms | 11.5 ms |
| 3-band loft | 25.5 ms | 22.6 ms |

**Profile** (B, cProfile):
- A 600-face patch on a 3k-face mesh: 206 ms. On 19k faces: 410 ms before the local `topology_check`, 285 ms after.
- What remains is mostly the BMesh copy used for validation.

### Visual regression

- `tests/_out/patches_visual/*.png` and `*.svg` are structural drawings of the previewed solution over the existing faces: quads green, triangles orange, poles magenta.
- Cases: simple, long, L, C, notched, concave, irregular, unequal bridge, n-gon, 2-loop and 3-band loft.
- They are rasterized by the test itself, because window screenshots come out empty or block when Blender is driven from a timer.
- Checked by eye:
  - L, C, notched, concave and irregular fills are clean quad grids following the surrounding flow;
  - the unequal bridge has its 3-to-1 transition in one row (4 poles);
  - lofts are all quads.
- The task mentions supplied screenshots of bad results; **none were attached to this task**.

## 8. Full run

`python tests/run_all.py --gui --save-baseline m15_baseline`:
- **U** 88 pass, 5 xfail
- **B** 311 pass, 1 xfail
- **G** 128 pass, **1 fail**

The failure is session cycle 9 (selection): "SESSION ENDED UNEXPECTEDLY: StructRNA of type VIEW3D_OT_RetopoFlow_LastTool has been removed". It occurred after all of that cycle's checks had passed.
- **It did not reproduce:** the selection (+ viewport) cycles alone, twice, passed; all 19 session cycles in sequence afterwards passed (19 / 19).
- It is an **intermittent** end-of-session issue in the GUI harness, in code this milestone does not touch (the operator object was freed while the session ended). It is recorded as a fail in `m15_baseline.json` and is not hidden.

Against `m14_baseline.json`, no other status changes; 26 B and 49 G tests were added.

**Status: COMPLETE** for the Patch Solver and AutoFill. All 20 acceptance cases, safety, parameters, preview, undo / redo and cancel tests pass. The limitations are listed below, and the visual check in Blender by a person is pending.

## 9. Unsupported / limitations

- **Corners and poles are draggable.** A corner slides along the boundary; a pole drag picks the Offset whose 3-to-1 transition puts a pole nearest the cursor (`patch_solver.pole_variants`, one boundary period, at most 64 offsets). Poles of an inset ring are fixed at the corners.
- **No inner n-gon solution is offered.** When all quads are impossible, the solver offers one triangle.
- **No AutoFill on tapping F in other tools inside RF.** F in Patches fills. The AutoFill button and the Blender operator (Edge / Face menus, assignable to F by the user) exist; existing keymaps were not changed.
- **No Blender redo panel inside a RetopoFlow session** (modal session, RF undo). The standalone operator has one.
- **Very irregular holes** with many concave corners are split greedily: the best chord of up to three per level, depth ≤ 6. A hole that cannot be split cleanly is rejected (no solution), never filled badly.
- **Multiple independent holes** are filled together with each hole's best candidate. Per-hole solution selection is not offered.
- **The 3-to-1 transition rows can look skewed** next to the pattern (see the unequal bridge drawing). Smooth relaxes them.
