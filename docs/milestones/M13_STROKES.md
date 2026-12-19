# Milestone 13: Strokes modernization

**Branch:** `m13/strokes`, based on `main` (`edde183`).
**Reference:** https://docs.retopoflow.com/v4/strokes.html, curve_handles.html, general.html
**Baseline:** `tests/baseline/m13_baseline.json`

## Inspection findings

RF3 Strokes (`rftool_strokes/`) classifies a stroke by what is selected and where it starts and ends: strip, cycle, Equals, T, L/C, U. It builds the geometry **in screen space**:
- `restroke` splits the 2D stroke at even 2D percentages.
- Vertices come from raycasting those 2D points.
- Brush-size spans are counted from the *pixel* length.

Consequences:
- **World spacing depends on the drawing distance and the view angle.** A stroke drawn on a receding surface, or from further away, gives uneven or different spacing.
- **T Strip was a stub:** "T-shaped extrusions are not handled, yet" (RF3-015).
- **Cycle extrusion always made 1 loop** (`# TODO: calculate!`).
- **No Average or Length count method, no corner preservation** (corners were cut), **no stabilization, no circularization.**
- **Endpoint snapping** merged a new vertex into the snapped one. A stroke that crossed existing vertices, for example over a hole, created overlapping vertices.

RF4 documents:
- **Count Method**: Fixed, Brush, Average (the selected edges' average width, brush as fallback), Length (world distance)
- Edge / Equals / T / I / L / C strips and loops
- Extrapolation Flat/Adapt for T strips
- Smoothing and Spacing for interpolated loops
- merging extrusion sides to nearby geometry (hole filling)
- Ctrl+Wheel for counts after creation
- **Circle** for closed loops
- curve handles

No defaults are given.

## Implemented features

1. **`retopoflow/rfmesh/stroke_ops.py`.** Imports `mesh_ops` and `strip_ops` (M12's curves and corners) only; architecture test. **World space throughout.**

   | Area | Implementation |
   |---|---|
   | Stroke stabilization | `stabilize`: moving average over a world window, endpoints kept |
   | Closed strokes | `is_closed`: ends together and the stroke goes somewhere in between |
   | Count methods | `span_count`: FIXED, BRUSH (brush width at the stroke's depth), AVERAGE (average selected edge length, brush fallback), LENGTH (world distance) |
   | Adaptive interpolation and point distribution | `distribute`: the stroke is resampled. Corners sharper than the split angle are **always vertices**. Each corner-free piece is a fitted curve and gets spans in proportion to its length, evenly spaced along its arc. |
   | Circularization | `circularize(points, amount)`: best-fit plane (Newell) and mean radius, even angles; amount 0–1 blends |
   | Edge strip / closed loop | `edge_strip`: ends can be existing vertices (snapping). **Every point over an existing vertex reuses it** (KD-tree, tolerance ¼ span), so a stroke across a hole never overlaps vertices. A vertex is never used twice. |
   | Equals strip | `extrude_equals`: the selected edge strip is extruded to the stroke. The stroke is split at the rail's relative edge lengths so quads line up, and is reversed when drawn backwards. `loops` rows; **Spacing** (smoothstep, denser near both ends) and **Smoothing** (Laplacian along interior rows). New rows reuse existing verts (hole fill). |
   | T strip | `extrude_t`: **Flat** moves the whole strip along the stroke. **Adapt** moves each vertex along its own perpendicular (ends continue the curvature), so the fan keeps the rail's curvature. |
   | Loop extrusion (Equals loop) | `extrude_loop`: closed stroke inside or outside a selected loop; same winding; starts at the stroke point nearest `loop[0]` (no twist); `loops` rows, Spacing, optional circle |
   | Safe side merging | `merge_sides`: a side vertex merges into a nearby boundary vertex only if they share no face and no edge, and each target takes at most one vertex |

   All operations are atomic through `mesh_ops.transaction`.

2. **Strokes tool:**
   - **The stroke handler routes** strip, cycle, Equals, T and cycle extrusion to `stroke_ops`:
     - points are the world surface hits, optionally stabilized
     - connection vertices are kept for the replay
     - snap tolerance is ¼ span
   - **U, L and C shapes:** originally kept RF3's code. Later ported: L / C route to `extrude_t` (the sweep from a strip end), U and I to `extrude_bridge` (a stroke between two selected strips; I bridges only the columns both have). `restroke` and RF3's `extrude_u` / `extrude_l` are removed.
   - **Counts after creation:** the existing Spans and Loops fields and count keys replay the operation with the new count (RF3's `undo_repush` pattern). Loop count is now computed from the stroke's distance (RF3: always 1).
   - **Equals strips** merge their sides into nearby boundary vertices when Automerge is on.
   - **The removed RF3 functions** (screen-space strip, cycle, cycle extrusion, Equals, and the T stub) are gone (RF3-015 fixed).
   - **Options:**
     - Span Insert Mode adds **Average** and **Length** (with Span length).
     - New: **Split angle** (60), **Stabilize** (0), **Smoothing** (0), **Spacing** (0), **T: Flat / Adapt** (Flat), **Circle** (off).
     - Defaults that change behavior keep RF3's result, except Split angle, which now keeps sharp corners. RF3 cut them.

## Acceptance tests (actually executed)

**B** (`test_stroke_ops.py`, 22 tests, including U and I bridges and the bridge shift):

| Scenario | Measured |
|---|---|
| **Straight** | 10 spans at exactly 0.2; spacing CV < 1e-4 |
| **Curved** (half circle) | Spacing CV < 1 %; vertices on the circle (< 0.01) |
| **Tight corner** (90° L) | A vertex exactly at the corner (< 1e-3) with split angle 60; corner cut (> 0.02 away) with 180 |
| **Closed loops** | 16 verts and 16 edges, all valence 2, spacing CV < 1 %. A wobbly closed stroke with Circle: radius spread < 1e-5. Circularize keeps the plane and gives even angles. |
| **Uneven source density** (4× denser half, jittered) | Spacing CV < 3 %; all verts on the source |
| **Different drawing distances** | The same world stroke sampled densely, or with perspective-like bunching (31 samples squeezed to one end), gives the same vertices (< 1e-4) |
| **Viewport orientation** | Stroke on a plane with normal (1,1,1): spacing CV < 1e-4; vertices on that plane |
| **Hole filling** | Equals strip across a 2×2 hole: the far row reuses the hole's verts and the middle row reuses the hole's side verts **and the loose vertex inside the hole**. No new vertices, no overlapping vertices, all inner edges manifold. |
| **Snapping** | Ends snap to given verts; an existing vertex under the stroke is reused, not doubled |
| Equals strip | 4 loops at exactly 0.25 apart, columns line up with the rail; Spacing 1 → denser near ends; a backwards stroke matched to the rail; Smoothing reduces interior row bending |
| T strip | Flat: every row the rail moved by the same offset. Adapt: an arc rail fans to radius 1.6 with spread < 1e-4. |
| Loop extrusion | 8-vertex loop to a closed stroke: rows at radius 1.25 / 1.5 (< 0.01); no twist |
| Safe merging | Merges across faces; never merges two verts of one face |
| Failure | A vertex used twice → mesh unchanged |
| Count methods, stabilization, closed detection | All four methods incl. fallback; jitter halved; endpoints kept |

All B checks include "no overlapping vertices", valid topology and manifold edges.

**U:** `test_strokes_static.py`, 3 tests:
- count methods match the UI and mapping; RF3 default kept
- the new options are in the panel with RF3-preserving defaults
- each shape is routed through `stroke_ops`; the RF3 T stub and the replaced functions are gone

Plus the architecture rule.

**G** (cycle `strokes`, real stroke handler in a live session):

| Scenario | Measured |
|---|---|
| Edge strip, Brush Size | 10 verts; spacing CV 0.17 %; on the source surface |
| Span count after creation | 10 → 12 verts (CV < 5 %) |
| Equals strip from the strip | 33 faces = 11 spans × 3 loops; loop count +1 → 44 |
| T strip from the middle vertex | 27 faces = 9 spans × 3 rows |
| Closed stroke with Circle | Closed loop, radius spread 0.016 |
| Length 0.05: as drawn / view 0.7× closer / 1.3× farther / view rotated 20° | 0.0503 / 0.0496 / 0.0505 / 0.0496 (CV ≤ 0.2 %) |
| Undo | Back to the start mesh |

**Totals (full run, baseline m13):**

| Suite | Result |
|---|---|
| U | 84 pass (4 new, 1 former xfail), 5 xfail |
| B | 198 pass (19 new), 1 xfail |
| G | 19/19 |

Compared with M12: no regressions, no fixture or timing changes. The only status change is RF3-015 (`test_strokes_extrude_t_implemented`), xfail → pass. The GUI log has no UI-engine errors.

## Limitations

- **Bridge shift direction** (Alt+Scroll after a U / I bridge, `extrude_bridge(shift=)`) follows the first strip's vertex order, so on some strips Alt+Wheel up slides the other way.
- **Curve handles for Strokes are RF3's.** No Strokes-specific handle editing was added.
- **Stabilize** is a moving average (window in spans); there is no time-based lazy mouse.
- **Snapping to existing vertices** uses ¼ of the span as world tolerance. Very dense existing geometry under a stroke can be reused more often than intended.
- **Safe side merging** runs for Equals strips with Automerge on, with a tolerance of ¼ span.

## Remaining bugs

RF3-015 (Strokes T-extrude stub) is fixed. Unchanged: RF3-010, 013, 014, 016, 019, 017 (by design).

## Git

Committed on `m13/strokes` and merged into `main` (fast-forward).

## Status: **COMPLETE**

Every requested acceptance scenario is tested, including even distribution and snapping, at the B level and in a live session. Not implemented: Strokes-specific handle editing (see Limitations).
