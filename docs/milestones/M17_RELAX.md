# Milestone 17: Relax Engine Modernization

Branch `m17/relax`. Reference: https://docs.retopoflow.com/v4/relax.html (RF4 Relax Brush).

## 1. What RF4 specifies

- Not averaging: "more like a simulation that moves vertices towards an optimal arrangement".
- Method: **Steps** (default, averages iterations) or **RK4** (Runge-Kutta, more stable).
- Iterations, Strength; brush Radius (F), Strength (Shift+F), Falloff (Ctrl+F).
- Influences: Average Edge Lengths, Average Face Radius, Average Face Angles, Average Face Lengths
  (experimental, can flip faces), Straighten Edges, Correct Flipped Faces.
- Masking as Tweak: Boundary Exclude / Slide / Include, Selected Exclude / Only / All, Transform
  Corners / Seams / Sharps / Creases / Pinned / Occluded.

## 2. What RF3 had (inspection before the change)

- `relax_3d` summed raw forces on `bmv.co` (no tangent projection), then snapped each vertex to the
  nearest source point. `relax_2d` was an empty stub (RF3-016); the `relax algorithm` option could
  select it.
- "Straighten edges" was a plain Laplacian (move towards the neighbour average).
- "Correct flipped faces" was marked work in progress (off).
- No fold guard: a step could flip faces; the only limit was a global cap of radius / 8.
- Boundary slide scanned every boundary edge of the mesh for every vertex.
- No pins, seams, sharps, creases or island masks; no pressure; candidates and visibility
  re-evaluated for the whole mesh at stroke start.

## 3. Numerical method

Each enabled influence proposes, per vertex, the displacement that satisfies its own goal. The
proposals are averaged per vertex, projected onto the surface tangent plane, and integrated as the
gradient-flow ODE `dx/dt = F(x)`.

| Influence | Goal (per frame, region-wide targets) |
|---|---|
| edge_length | each edge towards the mean edge length of the region (spring, Jacobi split between both ends) |
| face_radius | each corner's distance to its face centre towards the mean radius of same-sided faces |
| face_angles | the corners spread evenly around the face centre: 2D shape matching against a regular polygon with a best-fit rotation (faces do not spin) |
| face_lengths | each face's edges towards that face's mean edge length; **experimental, off** |
| straighten | regular vertices (valence 4, four quads) move only across their two edge loops towards the loop lines. No sliding along the loop, poles untouched (it is not a Laplacian) |
| flipped | vertices of faces folded or flipped against the surface move only towards the tangential centre of their neighbours (untangling has priority over the other goals) |

- **Integration:** `STEPS` is explicit Euler per iteration. `RK4` is classical Runge-Kutta per iteration: four force evaluations, with intermediate states left unsnapped.
- **Step factor:** `alpha = min(0.5, multiplier x brush weight x rate x dt)`. The influences are projections towards targets, so the flow is stable for alpha ≤ 1; 0.5 leaves margin.
- **dt:** the real frame time (capped at 1/15 s), so the effect is per second, not per redraw.

**Stability guards (per vertex, per iteration):**
- A displacement never exceeds 0.2 × the shortest incident edge, so a vertex cannot tunnel through a neighbour.
- Each move goes through boundary slide, then the caller's constraint (symmetry plane), then back onto the source keeping the vertex's offset from it.
- A source hit whose normal opposes the vertex's start normal is rejected, so a vertex cannot jump to the other sheet of a thin surface.
- Fold guard: a move may not reduce the number of correctly turning corners of the vertex's faces. If it would, the move is halved once, then dropped. Moves that unfold are allowed.

Faces that are already folded are found once per frame. The guard never creates new folds within a frame, so the list stays valid.

**Topology:** only positions change. Every test checks the topology signature: counts, edge and face vertex indices.

## 4. Architecture

| Part | Where |
|---|---|
| Solver | `rfmesh/relax_solver.py` (new). Pure, world space. Returns new positions and never writes the BMesh. Imports only `tweak_brush`. |
| Shared brush core | `rfmesh/tweak_brush.py` (M16): `Masking`, `Attributes`, `mask`, `influences`, `View`, `islands`, `boundary_chains`, `validate_region` |
| Tool | `rftool_relax/relax.py` (rewritten relax states). KD candidates with screen filter; visibility decided once per vertex per stroke, using the source normal; mirror-aware write; the symmetry-plane constraint (`maintain`); one undo step per stroke; release validation; split redraw that includes every moved vertex; method label at the cursor |
| Options / UI | `relax method` (STEPS / RK4), Transform toggles, `relax pressure`, Pin / Unpin Selected. *Average face edge length* moved to Experimental. *Correct flipped faces* is now on by default (verified, see 6). The `relax algorithm` option is no longer used. |

## 5. Tests

### U
- `test_relax_solver_dependencies`: the solver imports only `tweak_brush`.
- `test_relax_2d_implemented` (RF3-016, now fixed): no empty function in `relax.py`; the tool uses `RelaxStroke`; STEPS and RK4 are implemented.

### B: `tests/blender/test_relax_solver.py`, 16 tests, all pass

Metrics are written to `tests/_out/relax_metrics.json`. Edge CV is the coefficient of variation of edge lengths; angle dev is the mean |corner − 90°| of quads; dev is the distance to the source.

| Case | Edge CV before → after | Angle dev ° | Dev max | Other |
|---|---|---|---|---|
| 01 regular grid | 0 → 0 | 0 → 0 | 0 | max drift 0 (an even mesh stays put) |
| 02 irregular quads, plane | 0.249 → 0.0025 | 18.6 → 0.14 | 0 | area identical |
| 03 sphere, irregular quads, valence-3 poles | 0.408 → 0.145 | 31.2 → 3.3 | 0 | folded 19 → 0, area −0.2 % |
| 04 volume, no snapping at all | | | | mean radius 2.0 → 2.009 (tangential relax) vs 1.052 (plain averaging) |
| 05 UV sphere, triangle-fan poles | 0.329 → 0.359 * | 18.7 → 7.4 | 0 | folded 4 → 0, valences unchanged, min/max edge 0.06 → 0.16 |
| 06 cylinder patch, boundary EXCLUDE | 0.216 → 0.004 | 15.7 → 0.27 | 0 | boundary unchanged |
| 06 boundary SLIDE | 0.216 → 0.006 | 15.7 → 0.15 | 0 | boundary length −0.13 %, max 0.0008 off the boundary line |
| 06 boundary INCLUDE | 0.216 → 0.005 | 15.7 → 0.15 | 0 | area +0.2 % (no shrinkage) |
| 07 thin surface (sheets 0.01 apart) | 0.208 → 0.005 | 15.8 → 0.17 | 0 | no vertex on the back sheet |
| 08 10k grid, brush ~300 verts | 0.235 → 0.123 | 17.1 → 5.3 | | 0 folds; STEPS ~48–62 ms, RK4 ~130–144 ms per frame (solver only) |
| 09 Steps / RK4 at 15 and 60 fps | 0.244 → 0.018 (all four) | | | frame-rate independent |
| 10 folded vertex | | | | folded → 0 |
| 12 non-uniform scale (1, 2, 0.5) | 0.208 → 0.002 | 15.8 → 0.07 | 0 | world-space evenness |

\* A UV sphere cannot have even edges: its rings shrink towards the poles. The test measures shape quality instead (angle deviation, shortest/longest edge ratio).

Test 13 checks that experimental influences are off by default and that bad settings are refused.

Test 14 runs each influence alone and checks that it creates no new folds and stays on the surface:
- `face_radius` and `face_angles` alone also remove the existing folds.
- `straighten` alone straightens loops but does not even out spacing (edge CV 0.39 → 0.78 on the jittered sphere). It is meant to be combined with the others, as in the defaults.
- `face_lengths` created no new folds in this run, but it stays experimental and off (RF4 marks it unstable).

### G: `tests/gui/gui_relax.py`, 25 scenarios, all pass (real RF session, real tool)
- Steps and RK4: distribution improves under the brush only (edge CV 0.235 → 0.094, angle 16.7° → 3.5°); offset to the source unchanged; mesh valid.
- Same result for the same time at 30 and 120 fps; pressure 0.3 relaxes less than 1.0.
- Cancel restores exactly; one undo step per stroke (undo and redo).
- Dragging the brush keeps the mesh valid with the topology unchanged.
- Masks: selected Only / Exclude; pinned stays; Transform Pinned on; boundary Exclude and Slide; island on and off.
- Crease, seam and sharp data identical after strokes, undo, tool switching and session end; no leftover `'pin'` attribute.
- Curved source (sphere): edge CV 0.203 → 0.021, source distance changed by at most 3e-6.
- Occluded Exclude (only the front sheet) and Include (both sheets), with no vertex changing side.
- Scaled and rotated target; Mirror X (plane vertices stay on the plane, none crosses it).
- Dense 1k / 5k / 10k.
- Drawings: `tests/_out/relax_visual/`.

## 6. Performance

Brush radius 60 px, moved along an arc, 16 frames. Times are ms per frame.

| Verts | Method | Relax frame | of which solve | masks | redraw | frame + redraw |
|---|---|---|---|---|---|---|
| 1 000 | Steps | 7.7 | 6.0 | 0.8 | 55 | 63 |
| 1 000 | RK4 | 14.2 | 12.7 | 0.7 | 51 | 65 |
| 5 000 | Steps | 27.7 | 22.8 | 2.6 | 86 | 114 |
| 5 000 | RK4 | 59.7 | 55.1 | 2.4 | 87 | 146 |
| 10 000 | Steps | 55.4 | 46.9 | 4.6 | 127 | 183 |
| 10 000 | RK4 | 128.0 | 118.1 | 5.6 | 141 | 269 |

At 10k vertices this brush covers about 470 vertices. Idle redraw is 37–39 ms.

Profiling changes:
- Folded faces are detected once per frame instead of in every force evaluation.
- The fold guard checks only the 3 corners next to the moved vertex.
- Per-vertex topology (neighbours, faces, loop pairs) is cached for the whole stroke.
- Visibility is decided once per vertex per stroke.

Results:
- Solver at 314 brush vertices: 67 → 48 ms per frame (B test 08).
- Masks at 10k vertices: 27 → 4.6 ms.

## 7. Full run

`python -B tests/run_all.py --gui --save-baseline m17_baseline` (Blender 5.2.3):

| Category | M16 baseline | M17 baseline |
|---|---|---|
| U | 90 pass, 4 xfail | 92 pass, 3 xfail (RF3-016 fixed) |
| B | 325 pass, 1 xfail | 341 pass, 1 xfail (+16 relax solver) |
| G | 163 pass | 188 pass (+25 Relax scenarios) |

`tests/compare_results.py m16 -> m17`: no regressions, no fixture integrity changes. The other tools' G scenarios all pass.

## 8. Limitations

- RK4 costs about 2–2.5× Steps per frame; it gives the same final quality on these fixtures (B 08/09). Steps stays the default.
- At 10k vertices with a large brush (~470 vertices), a frame plus redraw is ~180 ms with Steps. The redraw dominates; it re-gathers the region around the brush and the vertices the stroke moved.
- Pen pressure: implemented as a pathway (G test drives `actions.pressure`). Not tested with a real tablet.
- Visual regression uses structural raster drawings; window screenshots do not work in this environment.
- `face_lengths` stays experimental: RF4 documents it as able to flip faces, and the fold guard is what keeps it safe here.
