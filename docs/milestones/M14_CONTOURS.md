# Milestone 14: Contours modernization

**Branch:** `m14/contours`, based on `main` (`b1fe04c`, after HOTFIX 13A).
**Reference:** https://docs.retopoflow.com/v4/contours.html
**Baseline:** `tests/baseline/m14_baseline.json`

## Inspection findings

RF3 Contours (`rftool_contours/`) works as follows:
- A Ctrl+drag line gives a cut plane (the stroke and the view direction).
- `RFSource.plane_intersection_crawl` walks the faces of the **one** source under the stroke's centre, in object space, using the RF3 BMesh copy.
- The loop is placed uniformly by arc length.
  - It aligns to selected or parallel loops (count, offset, spacing) and bridges to them.
  - A cut between two loops of existing faces is a loop cut.
- Count changes rebuild a free loop.
- R twists loops along their section ("rotate plane"); Shift+R rotates in screen space; G slides.

What is missing, compared with the RF4 documentation:
- **There is only one method.** RF4 documents three methods: Walk, SDF and Fast.
  - **SDF** has a grid size and subdivisions.
  - **Fast** has a sample width and a ray depth.
  - **Refinement** applies to SDF and Fast.
- **Cuts:** RF4 inserts in-between loops when extending a loop. RF3 bridges straight to the selected loop.
- **No curvature-aware placement:** sharp corners of hard-surface sections were cut by uniform spacing.
- **The crawl stops at split edges and holes.** It only warns about non-manifold sources.
- **It handles one source at a time,** in that object's local space.

RF4 gives no defaults or algorithm details beyond the descriptions.

## Implementation

### `retopoflow/rfmesh/contour_ops.py` (new)

- No add-on imports; architecture test added.
- World space, numpy + mathutils BVH.
- `Surface` holds the triangles of all snappable sources.
  - It is built from the evaluated meshes.
  - The tool caches it while the source transforms do not change.

The three methods are implemented as **different algorithms**, as RF4 describes:

| Method | Algorithm | Strengths | Limits |
|---|---|---|---|
| **Walk** | One vectorised pass marks the triangles that cross the plane. The crossing segments are chained through **exact keys**: the crossed edge, or the vertex lying on the plane. The walk starts at the segment nearest the stroke's hit and goes round the connected surface. | Exact section of the connected surface: points on mesh edges, so **sharp corners are exact**. Fastest on normal meshes. Normals do not matter. | Stops at boundaries, split edges and non-manifold edges; the result is then an open string, and the reason is reported (`stop`). Cost grows with vertex count (one numpy pass) plus crossed triangles. |
| **SDF** | Unsigned distance to the surface, sampled through the BVH on a grid in the cut plane. Cell = grid size / 2^subdivisions. Only the band within the grid size of the surface is sampled, flood-filled from the stroke. The iso-line at grid size / 2 is extracted with marching squares, the outer loop is kept, and each point is snapped onto the **exact plane section** by an in-plane raycast. | **Bridges gaps narrower than the grid size** (split edges, disconnected parts). Ignores normals. Time does **not** depend on polycount: 262k triangles, 197 ms, vs 130 ms at 3k. Works on concave sections (U prism: 0 % missed). | Slowest of the three at this grid (100–250 ms). Concave details narrower than the grid size are bridged or smoothed. An open sheet is traced on both sides. Too small a grid gives many samples (capped, with a message). |
| **Fast** | A volume centre from three view rays: the stroke centre and two sample dots ± *Sample Width* px along the stroke. Each uses the midpoint of its front and back hits, averaged in the plane. Then N in-plane rays from the centre; each keeps the outermost of its first *Ray Depth* crossings. | Constant, very low cost (about 3–5 ms, polycount independent). Jumps split edges and gaps. | **Only sections visible from the centre are complete:** U prism, 64 % of the section missed. Needs the three dots over the shape. |

**Refinement** (SDF, Fast, *Refinement* passes):
- Each pass halves the worst-fitting segments: the half with the largest midpoint-to-section error.
- The new points are snapped with the method's own snap.
- A bug found in testing was fixed: a midpoint already on the surface was "snapped" to the far side of the loop. A B regression test covers it.

**Loop placement** (`resample`):
- **UNIFORM:** equal arc lengths (RF3).
- **CURVATURE:**
  - spacing follows a weight (segment length + turning);
  - the sharpest corners (turning ≥ *Corner angle*) become vertices, as many as the count allows;
  - the points between them are spaced by the weights.
  - Used for new loops that are not connected to other loops. A connected loop keeps RF3's alignment with its neighbours.

**Other operations:**
- `twist(section, loop, steps)`: moves every loop vertex along the section by whole vertex steps.
- `interpolate_loops`: in-between loops (*Cuts*), linearly interpolated and projected onto the source.

### Tool (`rftool_contours/`)

- `_ct_crawl` replaces RF3's crawl everywhere: new cut, count change, R twist, Shift+R rotate, G slide. It returns RF3's crawl format, so clipping to symmetry, alignment, bridging, loop cuts and the move states are **unchanged**.
- The section start is the source hit under the stroke centre.
- The SDF outward direction is towards the viewer.
- Fast gets its three sample rays from the stroke.
- A failed section shows a viewport message naming the method and the reason.
- **Cuts:** when a new loop extends one selected loop, *Cuts* in-between loops are inserted and bridged in a chain. Default 0 = RF3 behaviour.
- **Twist ±1:** buttons in the options panel. R (rotate plane) still twists interactively.
- **Settings:** in options and in the Contours options panel (Method and Placement sections). All are exposed, none hard-coded:
  - method;
  - SDF grid size (scene units) and subdivisions;
  - Fast sample width (px), ray depth and ray count;
  - refinement passes;
  - cuts;
  - placement;
  - corner angle.

## Method comparison (identical fixtures)

From `tests/blender/test_contour_ops.py`, written to `tests/_out/contours_methods.json`.
- Grid size 0.4 % of the fixture size, subdivisions 2, Fast 256 rays, ray depth 1, refinement 2.
- **Placement error:** max over result points of the distance to the surface and to the plane.
- **Missed:** share of the exact reference section (Walk on the intact fixture) farther than 1 % of the size from the result.
- **Corners:** max distance from a true corner to the nearest result point, as raw / resampled to 16 UNIFORM / 16 CURVATURE.

| Fixture | Method | ms | Closed | Max placement error | Missed | Notes |
|---|---|---|---|---|---|---|
| cylinder | Walk | 2.9 | yes | 6e-8 | 0 % | |
| | SDF | 130 | yes | 1e-7 | 0 % | |
| | Fast | 3.8 | yes | 2e-7 | 0 % | |
| cube (sharp corners) | Walk | 0.9 | yes | 0 | 0 % | corners 0 / **0.13** / 0 |
| | SDF | 221 | yes | 4e-8 | 0 % | corners 0 / 0.003 / 0 |
| | Fast | 3.2 | yes | 7e-8 | 0 % | corners 0 / 0 / 0 |
| cube, tilted cut | Walk | 0.9 | yes | 4e-8 | 0 % | |
| | SDF | 254 | yes | 3e-4 | 0 % | |
| | Fast | 3.4 | yes | 3e-7 | 0 % | |
| U prism (concave / overhang section) | Walk | 0.6 | yes | 6e-8 | 0 % | |
| | SDF | 205 | yes | 3e-7 | 0 % | |
| | Fast | 3.2 | yes | 2e-7 | **64 %** | the slot is not visible from the centre |
| cylinder, split edges | Walk | 2.9 | **no** | 6e-8 | 0 % | stops at the split (`boundary`); the string covers the section |
| | SDF | 139 | yes | 1e-7 | 0 % | |
| | Fast | 3.8 | yes | 2e-7 | 0 % | |
| cylinder, two disconnected halves (gap 0.01) | Walk | 2.7 | **no** | 6e-8 | **49 %** | one half only |
| | SDF | 137 | yes | 1e-7 | 0 % | bridged |
| | Fast | 3.8 | yes | 2e-7 | 0 % | |
| cylinder, half the normals flipped | all three | | yes | ≤ 2.5e-7 | 0 % | normals do not matter to any method |
| dense cylinder (~262k triangles) | Walk | 33 | yes | 3e-8 | 0 % | ×11 vs coarse |
| | SDF | 197 | yes | 8e-8 | 0 % | ×1.5 (polycount independent) |
| | Fast | 4.8 | yes | 2e-7 | 0 % | ×1.3 |

**Trade-offs.**
- **Walk** is the default and the reference: exact, fastest on ordinary meshes, and the only one that follows the topology. Use **SDF** when the source has holes, split edges or separate parts. Use **Fast** for instant cuts on convex, tube-like shapes.
- **Corners:**
  - Every method finds the exact corner in its raw section (Walk and Fast by construction, SDF after the exact snap).
  - **Uniform spacing then cuts the corners** (0.13 on the cube with Walk).
  - **Curvature** placement keeps them (0).
- **Sharp corners with SDF:** the iso-line rounds convex corners and the snap brings the points back. Concave corners narrower than the grid are bridged.

## Tests

- **U:** architecture test (`contour_ops` has no add-on imports).
- **B** `tests/blender/test_contour_ops.py` (12 tests): the comparison above as assertions, plus refinement, the no-far-side snap, uniform spacing, twist, interpolation and errors.
  - Walk is exact and closed on the manifold fixtures, and finds exact corners.
  - Walk stops at split edges and gaps.
  - SDF closes over split edges, gaps, flipped normals, dense, tilted and concave fixtures.
  - Fast closes on convex fixtures and misses the concave one (documented limitation).
  - SDF and Fast time does not follow polycount.
- **G** `tests/gui/gui_contours.py` (23 scenarios, also run by `run_all.py --gui`). Real line-cut handler in a live session; cylinder, box, two disconnected halves, dense cylinder.
  - Every method: a closed 16-vertex loop on the source. On the halves, Walk stops, as documented.
  - Extension with 2 in-between cuts: 48 new vertices and 48 faces, Walk and SDF.
  - Twist +1: every vertex moves exactly one step, still on the source.
  - Count +4.
  - A cut over existing faces inserts a loop.
  - Curvature placement keeps the box's 4 corners (error 2e-7).

## Full run

`python tests/run_all.py --gui --save-baseline m14_baseline`:
- **U** 87 pass, 5 xfail
- **B** 285 pass, 1 xfail
- **G** 80 pass

Against `hotfix13a_baseline.json`: no status changes; only tests were added.

**Status: COMPLETE**, with the limitations below. Contours has not been checked by eye in Blender.

## Not done / limitations

- **No preview marks:** the Fast sample dots and the SDF grid ticks are not drawn on the cut preview (RF4 shows them). The values are in the options.
- **Ctrl+Scroll for the in-between cut count after creation is not added.** *Cuts* is set before the stroke in the options; existing keymaps are unchanged.
- **Twist is R (interactive, RF3) plus the Twist ±1 buttons.** Shift+Scroll / Alt+T were not bound, to avoid keymap conflicts.
- **SDF on an open sheet traces both sides.** Walk is the right method there.
- **The source surface cache is rebuilt** when a source transform changes. Edits to the source mesh during a session are not expected (RF3 assumption).
