# Milestone 12: PolyStrips modernization

**Branch:** `m12/polystrips`, based on `main` (`b625181`).
**Reference:** https://docs.retopoflow.com/v4/polystrips.html (and general.html for shared settings)
**Baseline:** `tests/baseline/m12_baseline.json`

## Inspection findings

RF3 PolyStrips (`rftool_polystrips/`) builds strips **in screen space**:
- The stroke is filtered in pixels and split at 2D edge crossings, self-intersections and bends sharper than a hard-coded 60°.
- Quads are laid out with "marks" every brush radius *in pixels*.
- Each side vertex is placed `radius` pixels away from the 2D centerline and raycast onto the source.

Consequences:
- **The world width depends on zoom and depth**, and changes along a strip that recedes from the viewer (foreshortening).
- **Non-uniform object scales distort the strip.** A pixel offset is not a world distance.
- **Width cannot be changed after creation.**
- **Segment count changes:** a curve was fitted per strip and only the boundary portion was rebuilt.
- **No Split Angle option, no sizing methods, no attachment alongside boundary edges.** Strokes attached only where they *crossed* visible edges in 2D.
- `create_face` had `# TODO: what if bmf is None??`; failures could leave partial strips.

RF4 documents:
- Ctrl+drag to draw a strip; the brush shows the default size.
- Attach by drawing to or from a face, or alongside boundary edges.
- **Size Method**: inherited from snapped faces (default), brush size, or a fixed world-space distance.
- Ctrl+Scroll for segment count (only when the strip's sides are not attached), Shift+Scroll for width.
- **Split Angle** for corners.
- Curve handles (V for corners, Alt-drag for width).
- Tweak by dragging.

It does not describe the stroke processing, interpolation, or the segment count computation.

## Implemented features

1. **`retopoflow/rfmesh/strip_ops.py`** (bmesh/mathutils and `mesh_ops` only; architecture test). **Everything is computed in world space**; vertices are written through `to_local`. The source is reached through `project(p)` and `normal(p)`.

   | Area | Implementation |
   |---|---|
   | Stroke capture | `resample` (arc-length spacing, width/8); stroke points come from the surface hits of the 2D stroke |
   | Corners / split angle | `corner_indices`: the turning angle over a window of 0.75 × width; the sharpest point of each bend above the split angle |
   | Curve interpolation | `fit_cubic` (least squares, fixed ends) and `fit_curve` (recursive split until within 5 % of the width); `Path` evaluates by arc length |
   | Segment count | Auto: `round(length / width)` per corner-free span (square quads); or a fixed total distributed by span length |
   | Cross sections | Center, side direction (surface normal × tangent) and half width at even arc lengths. **Twist control:** the side never flips between neighbours. **Corners are mitred:** on the bisector, 1/cos(half angle) longer (capped at 2×), so the strip keeps its width through the bend. |
   | Surface projection | Rail points are projected onto the source with `project` |
   | Attachment | `build(start_edge=, end_edge=)`: the strip starts or ends at an existing boundary edge and reuses its two verts. `face_exit_edge`: a stroke starting inside a face attaches to the boundary edge it leaves through. `alongside`: one rail is an existing boundary chain, the other is placed `width` away on the stroke's side. |
   | Sizing | `BRUSH` (the caller passes the brush width in world units), `SNAPPED` (the length of the attached edge or edges; brush otherwise), `FIXED` (world distance) |
   | Editing | `rebuild(count=)`: refused (StripError, mesh unchanged) when the strip's sides are attached, as in RF4; the end edges stay. `rebuild(width=)`: every cross section is reset to exactly `width`, so uneven quads become even; attached verts keep their place. |
   | Curve handles | `center_curve` gives the strip's Bézier pieces; `reshape` moves the strip along edited pieces, keeping count and width |
   | Quality | `quality()`: width, spacing (coefficient of variation), aspect, minimum corner angle, maximum twist, faces flipped into the source |

   Every creation and rebuild runs in `mesh_ops.transaction`: on failure the mesh is unchanged.

2. **PolyStrips tool:**
   - **Stroke:** each stroke goes through `strip_ops`. The 2D stroke becomes surface points. Brush width = 2 × brush radius × DPI × world size of a pixel at the stroke start.
   - **Attachment:** at the start and end, a boundary edge under the brush, or the exit edge of a face under the stroke. With **Attach Alongside Boundaries**, a stroke that runs along boundary edges for at least 60 % of its length becomes a strip alongside that chain.
   - **Size Method** (Snapped default, Brush, Fixed). Fixed width is in the user's units: RF scales the scene while it runs, and the tool converts.
   - **Split Angle** (default 60°, RF3's value).
   - **Segment count** keys (RF3's `increase/decrease count`) and the Cut Count field rebuild the selected strips through `strip_ops.rebuild`. Strips with attached sides are skipped, with a viewport message.
   - **New width keys:** `Alt+Wheel` and `Alt+= / Alt+-` (±10 %). RF4's Shift+Scroll is already RF3's segment-count key, so it is left alone. The keymap editor lists the new actions, and the M08 conflict test passes.
   - **Options panel:** Size Method, Fixed Width, Split Angle, Attach Alongside Boundaries.
   - **The old screen-space generator and count code are removed.**
   - **Curve handles:** RF3's handles (move, rotate, scale) are kept. They move strip edges along the fitted curve, which is meaningful control. `strip_ops.reshape` provides the same for world-space strips and is tested at B level.
3. **RF3 UI engine:** `_draw_real` and `_cache_hierarchical` skip an element whose layout is non-finite (NaN/None) for one frame instead of raising. This was the "draw window UI" error that ended sessions (M09, M10/M11 reports).

## Acceptance tests (actually executed)

**B** (`test_strip_ops.py`, 20 tests; analytic sources, and real source meshes through a BVH):

| Scenario | Measured |
|---|---|
| **Straight strip** (plane, width 0.2, length 2) | 10 quads; width CV < 1e-6; spacing CV < 1e-3; aspect 1.00; minimum angle > 89.9°; twist < 0.01°; 0 flipped; mesh valid |
| **Curved strip** (half circle, r 1) | 16 quads; width CV < 1 %; spacing CV < 5 %; minimum angle > 75°; twist < 15° per section |
| **Tight corner** (90° L, split angle 60) | Corner detected; corner section mitred to 0.2·√2; all other widths 0.2 ± 1e-3; minimum angle > 44°. With split angle 180 the bend is rounded (no section > 1.05 × width). |
| **Uneven source quads** (jittered wavy mesh) | Width CV < 3 %; spacing CV < 5 %; all rail vertices on the surface (< 1e-5) |
| **Variable source density** (4× denser half) | Mean width on the dense and coarse halves within 0.01 |
| **Non-uniform object scale** (target scaled 3, 0.5, 1) | Strips along x and y: world width 0.2 and spacing 0.2 (1e-3); 10 quads each; angles > 89.5° |
| **Twist** (helix on a cylinder) | 0 flipped; twist < 15°; width CV < 2 %; vertices on the cylinder |
| **Boundary attachment** | Edge found within the snap distance; its verts reused; snapped width 0.2; the edge becomes interior; both ends attached in a second test |
| **Face attachment** | The exit edge in the stroke direction is chosen and attached |
| **Alongside boundary** | 2 quads on a 3-vertex boundary chain; new verts exactly the width away on the stroke's side |
| **Failure** | A stroke whose source projection fails part way: mesh unchanged |
| **Segment count** after creation | 16 → 4 quads on a curved strip; end edges kept; spacing CV < 5 %. Refused with an attached side (mesh unchanged). |
| **Width** after creation | Randomly uneven rails (CV > 10 %) reset to exactly 0.3 (CV < 1e-5). Attached verts unchanged; the rest exactly the new width. |
| **Curve handles** | Dragging the Bézier handles moves the strip's middle to the curve; count and width kept |
| Stroke processing | Resampling, corner detection (one at the L, none above the split angle, none on a smooth arc), curve fit on a quarter circle within 0.01 |

**U:** `test_polystrips_static.py`, 4 tests:
- the options, panel and Size Method default (Snapped, as in RF4)
- the width keys
- the stroke, count and width paths use `strip_ops`; the old generator is gone
- `strip_ops` functions take `to_world`

Plus the architecture rule.

**G** (cycle `polystrips`, the real stroke handler in a live session, synthetic strokes on the source):

| Scenario | Measured |
|---|---|
| Straight strip, Brush size | 9 quads; width 0.821 (CV 0.4 %, matching the brush width at that depth within 15 %); spacing CV 0.4 %; aspect 0.95–0.97; minimum angle 86.5°; 0 flipped |
| Segment count +2 | 9 → 11 quads; spacing CV < 10 % |
| Width ×1.5 | 0.818 → 1.206 (CV < 5 %) |
| Fixed width 0.1 (user units) | 0.0998 |
| Corner stroke | 8 quads; mitred corner (1.127 ≈ 0.82·√2); minimum angle 46°; 0 flipped |
| Boundary attachment on the target | The edge becomes interior; snapped width 0.449 for a 0.444 edge |
| Undo | Mesh back to the start |

**Totals (full run, baseline m12):**

| Suite | Result |
|---|---|
| U | 79 pass (5 new), 6 xfail |
| B | 179 pass (20 new), 1 xfail |
| G | 18/18 |

Compared with M11: no regressions, no fixture changes; one informational timing change. The GUI log has no UI-engine layout errors in this run (M11's runs had up to 6).

## Limitations

- **Snapping alongside** needs ≥ 60 % of the stroke within 1.5 × brush radius of boundary edges forming one simple chain. Branching boundaries are not used.
- **Attachment** uses the boundary edge under the brush at the stroke ends. Strokes ending in the middle of a non-boundary area of existing faces are not attached (as in RF3).
- **RF4's V (vector corner on a handle) and Alt-drag width on a handle are not implemented.** Corners come from the split angle; width comes from the width keys.
- **Width and count** are changed with the RF3-compatible keys, not RF4's Ctrl/Shift+Scroll, which are already used by RF3 or Blender.
- **Projection uses the nearest source point.** On very thin or strongly curved sources a rail point can land on the wrong side. The quality check counts flipped faces; none occurred in the tests.
- **Tweak** (dragging selected faces or handles) is RF3's existing behavior.

## Remaining bugs

Unchanged: RF3-010, 013, 014, 015, 016, 019, 017 (by design). The RF3 UI-engine layout failure is now handled for drawing (non-finite layout is skipped); a layout error inside the alert dialog itself can still be logged.

## Git

Committed on `m12/polystrips` and merged into `main` (fast-forward).

## Status: **COMPLETE**

Every requested scenario is tested with quality metrics (quad quality, spacing, twist, mesh integrity), at the B level and in a live session. Not implemented: RF4's V and Alt-drag handle gestures (see Limitations).
