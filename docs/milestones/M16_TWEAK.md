# Milestone 16: Tweak Brush Modernization

Branch `m16/tweak`. Reference: https://docs.retopoflow.com/v4/tweak.html (RF4 Tweak).

## 1. What RF4 specifies

- Brush types: **Grab**, **Nudge** (default; Alt toggles **Nudge Loops**), **Pinch / Magnify**.
- Brush: radius (F), strength (Shift+F), falloff (Ctrl+F), pen pressure.
- Masking: Boundary Exclude / Slide / Include; Selected Exclude / Only / All; Transform toggles for
  Corners, Seams, Sharps, Creases, Pinned, Occluded. One mesh island at a time by default.
- RF4 stores pins as crease. This code base keeps RF3's own `'pin'` int attribute (see 5).

## 2. What RF3 had (inspection before the change)

- `rftool_tweak/tweak.py` had one behaviour (a Grab-like drag from the press position) with
  boundary / symmetry / selection / hidden masks. No Nudge, Loops, Pinch or Magnify, no pressure,
  no seam / sharp / crease / pin / island masks.
- RF3-014 (known issue): the symmetry mask option was read but not applied while moving.
- The visibility accel structure (one raycast per vertex) was rebuilt on every brush event, and the
  whole target (BMesh to Blender mesh) was written on every redraw during the drag.
- Existing RF bug found while testing pins: the last change of a session was not written to the
  mesh at session end (no final flush), and `RFTarget.clean()`'s error path called a non-existent
  `handle_exception`.

## 3. Architecture

| Part | Where | Role |
|---|---|---|
| Brush core | `rfmesh/tweak_brush.py` (new) | Pure: `View` (perspective matrix: project / unproject / pixel size), `Attributes` (read-only boundary / corner / seam / sharp / crease / pin per vertex), `islands`, `mask` (one pipeline: occlusion, island, selection, boundary + corners, seams, sharps, creases, pins), `influences` (falloff x strength x pressure), `loops_through` (topology-derived loops), `Stroke.apply` (the five modes), `Stroke.guard` (boundary slide, edge-length floor, fold check), `validate_region`. Imports only `mesh_ops` and `selection`. |
| Tool | `rftool_tweak/tweak.py` (rewritten move logic) | Candidates through its own KD tree + screen filter + occlusion test, mirror-aware `to_local`, surface snap, one undo step per stroke, split redraw, mode label next to the cursor. |
| Options | `config/options.py`, `tweak_options.html` | Brush Type radios; Transform checkboxes (Corners, Seams, Sharps, Creases, Pinned, One Island, Pressure); Pin / Unpin Selected. |
| Pressure | `addon_common/common/useractions.py` | `actions.pressure` from `event.pressure`. |
| Target write | `rfmesh/rfmesh.py`, `retopoflow.py` | Deferred write during a stroke; final flush at session end; temporary `'pin'` attribute removed if RF created it and nothing is pinned. |

Hotkeys are unchanged (F / Shift+F / Ctrl+F through the shared brush falloff widget).

## 4. Modes

All movement is driven by mouse displacement in screen space, unprojected at the brush depth, then
snapped to the source surface while keeping each vertex's offset from it.

- **Grab**: vertices picked at press time follow the mouse from the press position (weights from
  falloff). Same result for 1 or 12 events.
- **Nudge**: incremental screen delta applied to the vertices currently under the brush.
- **Nudge Loops** (Alt in Nudge, or the radio): for each brushed vertex the edge loop running across
  the drag (the edge most perpendicular to the drag, continued through quads; stops at poles,
  boundaries, n-gons) slides along its ring edges. The loop vertices go through the same mask
  pipeline, so pins / selection / islands stay protected.
- **Pinch / Magnify**: tangent-plane convergence / divergence around the brush centre, rate
  `min(0.25, 2 * travel / radius)`, clamped so vertices never cross the centre.

The guard (every step) keeps boundary-slide vertices on their boundary chain, refuses moves that
shorten an edge below 25 % of its start length, and refuses face folds (corner turn sign against the
cached face normal; catches bow-tie quads). On release `validate_region` checks the touched faces;
a stroke that left a collapsed face is reverted as a whole (its undo step is cancelled) with an
overlay message.

## 5. Pins, creases, temporary data

- Pins use RF3's `'pin'` int layer (`RFTarget.layer_pin`), never crease. Crease, seam and sharp data
  are only read. G test: crease / seam / sharp data byte-identical after strokes, cancel, undo, redo,
  tool switching and session end.
- If the `'pin'` attribute did not exist before the session and nothing is pinned at the end, it is
  removed; user pins are kept.
- Session end now flushes the target (`'flush target'` step, right after `'tools'`, before
  `'blender state'`, because `to_mesh` fails in Edit Mode). Before, the last change could be lost.

## 6. Transform, mirror, thin surfaces

- Non-uniform scale (1, 2, 0.5) + rotation: world positions through the target matrix, written back
  with its inverse; the vertex under the cursor follows the mouse on screen.
- Mirror: `to_local` applies the symmetry clamp (RF3-014 fixed): nothing crosses the plane, plane
  vertices stay on it. The mirror display cache is not rebuilt per brush event (G check).
- Thin surfaces: occlusion uses the source normal at each candidate, so with Occluded off only the
  front sheet moves; with it on the back sheet moves too.

## 7. Performance

Dense grids, brush radius 60 px, 16 events along an arc; ms per event, `step` = brush work,
`redraw` = one full window redraw. Idle redraw (no stroke) is about 28-37 ms (mostly the RF UI).

| Verts | Mode | First implementation step / redraw | Final step / redraw | Final event |
|---|---|---|---|---|
| 10 000 | Grab | ~30 / ~214 | 13-16 / 42-49 | 55-64 |
| 10 000 | Nudge | 55 / ~214+ | 45-54 / 117-153 | 162-207 |
| 10 000 | Nudge Loops | 370 / ~214+ | 173-206 / 304 | ~477 |
| 10 000 | Pinch / Magnify | ~55 / ~214+ | 34-46 / 118-150 | 152-193 |
| 5 000 | Grab / Nudge / Loops | | 7 / 22 / 106 step | 46 / 103 / 316 |
| 1 000 | Grab / Nudge / Loops | | 2 / 5 / 21 step | 37 / 47 / 87 |

What changed (all measured with cProfile, `RF_TW_PROF=1`):

1. Step: face normals cached at stroke start, one surface query per vertex, matrix `to_world`,
   candidate KD tree (rebuilt every 30 events) instead of the visibility accel per event.
2. Redraw: the target is not written to the Blender mesh during a stroke (`write_deferred`).
3. Redraw: the split region was 4x the brush radius (35 % of a 10k mesh re-gathered every frame).
   Now Grab splits on exactly the grabbed vertices, the other modes on 2x the radius (re-split when the
   brush moved more than one radius), and `_gather_data` updates normals only for the dynamic part.
4. Correctness of the split: every vertex a stroke moved stays in the dynamic buffers (G check
   `moved outside dynamic buffers = 0` for every mode and size). Nudge Loops pre-includes the loops
   through the region in both screen directions, so it does not re-split on every event.

Nudge Loops stays the slowest mode: a loop crosses the whole mesh, so in the 10k test about 4 400
vertices move and are redrawn per event.

## 8. Tests

### U: `tests/unit`
- `test_architecture.test_tweak_brush_dependencies`: `tweak_brush` imports only `mesh_ops` and `selection`.
- `test_rf_static.test_tweak_move_uses_symmetry_mask`: expected-failure marker removed (RF3-014 fixed).

### B: `tests/blender/test_tweak_brush.py`, 14 tests, all pass
Falloff curve; view round trip; mask pipeline; island mask; Grab follows the drag with falloff and is
frame-rate independent; Nudge is local and cumulative; Nudge differs from Grab; Nudge Loops moves whole
loops along the topology; Pinch / Magnify do not collapse; surface offset kept; pinned vertex stays;
boundary slide; guard refuses a flip; region validation.

### G: `tests/gui/gui_tweak.py`, 34 scenarios, all pass (real RF session, real tool)
Modes (5); Grab 1 vs 12 events; Nudge 2 vs 12 events; pressure 0.5; cancel restores exactly; one undo
step per stroke (undo / redo); selected Only / Exclude; pinned stays; Transform Pinned; seams / sharps /
creases toggles; island on / off; boundary Exclude / Slide; mesh valid after boundary strokes; crease /
seam / sharp integrity; no leftover `'pin'` attribute; user pins kept; occluded exclude / include; scaled
+ rotated target (Grab, Nudge Loops); mirror X; mirror cache not rebuilt; dense 1k / 5k / 10k.
Drawings: `tests/_out/tweak_visual/{grab,nudge,nudge_loops,pinch,magnify}.png` (before faint, after bright).

## 9. Full run

`python -B tests/run_all.py --gui --save-baseline m16_baseline` (Blender 5.2.3):

| Category | M15 baseline | M16 baseline |
|---|---|---|
| U | 88 pass, 5 xfail | 90 pass, 4 xfail (RF3-014 fixed) |
| B | 311 pass, 1 xfail | 325 pass, 1 xfail |
| G | 128 pass, 1 fail | 163 pass (+34 Tweak scenarios) |

The single M15 G failure (`session_cycle_9_selection`: "StructRNA of type VIEW3D_OT_RetopoFlow_LastTool has been removed", an add-on reload timing issue in that cycle) passes in this run.

`tests/compare_results.py m15 -> m16`: no regressions, no fixture integrity changes. The other tools'
G scenarios (PolyPen, PolyStrips, Strokes, Contours, Patches, picking, session cycles) all pass.

## 10. Limitations

- Pen pressure: implemented as a pathway (`event.pressure` scales strength; G test drives
  `actions.pressure = 0.5`). Not tested with a real tablet.
- Window screenshots do not work in this environment; visual regression uses structural raster
  drawings of the mesh, not viewport captures.
- Nudge Loops on 10k vertices is ~0.5 s per event when the loops span the whole mesh.
- RF4 stores pins as crease; this code base keeps the separate `'pin'` attribute so crease data is
  never overwritten.
