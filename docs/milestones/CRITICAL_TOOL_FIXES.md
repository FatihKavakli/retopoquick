# Critical Tool Behavior & UX Fix Pass

Branch `critical-tool-behavior-fixes` (from `main` after M21).

## 1. Fixed

| # | Problem | Root cause | Fix |
|---|---|---|---|
| 1 | Curve handles clutter Strokes | `curve handles strokes` defaulted to on (M19, RF4 default). | Off by default. PolyStrips keeps them; Alt C still shows them in any non-brush tool. |
| 2 | Handle dots too small, hard to grab | The 2D point shader treats `radius` as the dot's diameter, so radius 5 drew a dot about 3 px across. Handle tips were drawn without a border. | Control points 16 px (20 when hovered or dragged), tips 11 px with a border, handle lines 2 px. Colours: hover yellow, dragged green. The hit area is at least 16 px (`max(action dist, 16)`) and larger than the dot. It is screen space and UI scaled, so the same at any zoom. Handles take input before the tool (unchanged M19 FSM hook). |
| 3 | Face selection turned into a misleading curve; vertices not editable | Every connected face selection that was not a strip became a PATCH. Its handles sit exactly on the perimeter vertices and catch the clicks meant for them. Strips were also accepted through L-turns. | 1 or 2 faces: no curve. 3+ quads: a curve only if they form an ordered strip. The order comes from connectivity, not selection order, and each quad must be crossed through opposite edges. The PATCH adapter is removed. When faces are selected but form no strip, the status bar says "Curve handles need 3+ quads in a row". |
| 4 | Vertex merge by proximity inconsistent across tools | The snap-while-moving code was copied into 5 tools. The snap used the pixel distance once UI-scaled, the commit scaled it twice (they disagreed at UI scale ≠ 1). Strokes checked the PolyPen switch. No preview. No world-space check, so vertices of another layer that overlap on screen could merge. | One shared path in `rf_target`. `automerge_snap` snaps a moved vertex onto a visible vertex within the merge distance and remembers the pair. On release, `merge_verts_by_dist` merges pairs that pass `merge_ok`: close in the world relative to their own edges, not the same vertex. Same distance in snap and commit. G move, PolyPen, Select, Knife and Strokes use it with their own existing on/off and distance options. While snapped, a ring shows the vertex it will merge into; after cancel or undo the ring is gone. `merge_robust` (duplicate faces / edges cleanup) is unchanged. |
| 5 | PolyStrips could not make closed shapes | `strip_ops.build` only built open strips. | `build(closed=True)`: the stroke is planned back to its start; the last cross section is the first one; it refuses a ring that is too small or would twist. The tool detects a closing stroke with the shared `stroke_ops.closes` (relative closure: circle, ellipse, rounded, irregular, without exact contact) and smooths the seam with the shared `stroke_ops.close_seam`. |
| 6 | PolyStrips at junctions | A free end attached only if the single nearest edge was a boundary edge. At a junction that is often an inner edge, so the end stayed loose. The end was also appended as a tiny, sharp last segment to the edge midpoint, which twisted the last quad: validation failed and the "end not attached" fallback was used. | Every boundary or wire edge within the brush is a candidate, ranked by screen distance and by how squarely it sits across the stroke direction. Stroke points closer to the attach edge than ¾ of its length are dropped, so the strip runs into the edge midpoint smoothly. |
| 7 | No connection preview | — | While a stroke is drawn, PolyStrips highlights the boundary edges the strip will attach to (green), or shows a ring marker when the stroke will close. Nothing is built before release. It recomputes only when the stroke changed, with one local edge query per end. |
| 8, 9 | Strokes circle seam unstable | `distribute` closed a stroke by appending its start point. A gap became a straight chord; an overshoot folded back. The seam was a hard break in the curve fit. | Shared `stroke_ops.close_seam`, local to the seam. An overshoot is cut at the point nearest the start. If the seam is rough (gap longer than twice the stroke spacing, or a kink), the last and first 8 % are replaced by a cubic bridge tangent to both sides. A seam that is already smooth is left as it is. The rest of the circle is not touched. |
| 10, 11 | Tweak input | LMB used the panel's mode (default Nudge); Shift LMB was "selected only". | LMB uses the panel's mode, now Grab by default. Ctrl LMB pinches and Shift LMB magnifies, through new keymap actions `brush pinch` / `brush magnify` (editable in the keymap editor). All three use the same M16 brush core; only the deformation changes. Existing safety is kept: per-step fold / collapse guard, magnify stays inside the brush, pinch never passes the centre, validation on release, Esc cancels. |
| 12 | Displace modifier | Already fixed in M03 (RF3-005): RF3 added a hidden Displace modifier to every target; the modernized code creates none. | Verified in a real session with brush strokes: the target has no modifiers afterwards. A hidden "Displace" left in an old `.blend` by RF3 is not deleted automatically (user data); remove it in the Modifier panel. |
| 13, 14 | Brush disappears | The brush is drawn on the source under the cursor. Off the source (empty viewport, between islands) nothing was drawn. With Ctrl held, Tweak switched to the default widget. | Off the source both brush widgets draw the brush in screen space (radius, falloff ring, cursor). Tweak keeps the brush widget with the pinch / magnify modifiers held. The brush update when off the source costs 0.16 ms. |

## 2. Shared systems

| System | Reused / extended |
|---|---|
| Curve handles (M19) | Same layer and adapters; size, hit area, strip rules, status note. |
| Proximity merge | `rf_target.automerge_snap` / `merge_ok` / `merge_verts_by_dist` (one path, 5 tools); preview drawn in `rf_drawing`. |
| Stroke shape | `stroke_ops.closes`, `stroke_ops.close_seam` (Strokes and PolyStrips). |
| Strip builder | `strip_ops.build(closed=...)`, smooth edge attachment. |
| Brush | M16 `tweak_brush` modes; brush widgets' off-surface drawing. |
| Validation | `topology_check` (PolyStrips / Strokes), `tweak_brush.validate_region`, `mesh_ops.validate`. |
| Undo | RF undo stack (merge, strokes, brush strokes). |

## 3. Tests (all run in Blender 5.2.3)

| Suite | Result |
|---|---|
| G `tests/gui/gui_tool_fixes.py` | 18, all pass. Covered:<br>• merge: snap + preview + merge, undo, cancel, beyond the distance, zoomed out, other layer, non-uniform scale, Mirror X<br>• PolyStrips: circle / ellipse / irregular closed rings, straight strip, junction attachment, connection preview (drawn by Blender)<br>• off-surface brush drawn<br>• Strokes: circle with gap / overshoot<br>• Tweak: gesture mapping, pinch / magnify real strokes, cancel / undo<br>• no Displace |
| G `tests/gui/gui_curve_handles.py` | 19, all pass. Adds: Strokes off by default, 12 px hit zoomed in / out, patch and single face give no handles plus the status note, dot / hit sizes |
| B `test_curve_handles.py` | 13, all pass (face rules: 1 / 2 faces, 3 in a row, long strip, L-turn, 2×2 patch) |
| B `test_strip_ops.py` | rings close (circle, ellipse, irregular) and a too-small ring is refused |
| B `test_stroke_ops.py` | the seam is smooth with a gap, an overshoot and a wobbly end (spacing, turn, radius) |
| U | keymap audit: the new Ctrl / Shift LMB bindings are documented as Tweak-only |

**Full run** (`python -B tests/run_all.py --gui --save-baseline fixes_baseline`):

| Category | M21 baseline | This pass |
|---|---|---|
| U | 109 pass, 3 xfail | 109 pass, 3 xfail |
| B | 392 pass, 1 xfail | 395 pass, 1 xfail |
| G | 364 pass, 4 fail | 386 pass, 3 fail |

- The 3 G failures are the known M16A visibility-accel budget checks.
- `compare_results m21 -> fixes`: no regressions. The M21 machine-load timing failure (`[Edge] mirror Y on`) passes again.

## 4. Remaining issues

- **Vertex-to-edge merge is not implemented.** Proximity merge is vertex to vertex only.
- **Merge does not cover every move.** PolyStrips, Patches and Contours moves and curve handle drags do not merge. They never did; their moves are not free vertex moves.
- **No full strip preview.** The PolyStrips connection preview shows the attach edges and the ring marker, not the strip itself.
- **Junction ranking only works at free stroke ends.** Strokes that cross existing faces are still handled as in HOTFIX 13A (built beside them, or refused).
- **Strokes extruding a circle from selected edges** (extrude cycle) was not changed.
- **Curve handle priority over vertex clicks** was tested through the hover / hit code with screen positions, not with recorded mouse events.
- **Tweak Shift LMB no longer means "selected only".** Use Masking > Selected: Only. Users who saved Nudge as the Tweak mode keep Nudge on LMB.
- **No screenshots or recordings** were captured; all checks are numeric.
