# Milestone 19: Shared Curve Handle System

Branch `milestone-19-curve-handle-system`. Reference: https://docs.retopoflow.com/v4/curve_handles.html

## 1. Audit

| Existing code | What it was |
|---|---|
| `rftool_polystrips` (RF3) | Its own per-strip cubic Bezier (4 points per strip: `strip.curve`), its own hover, and the states *move handle*, *rotate* and *scale*. Specific to PolyStrips and not shared. |
| `addon_common/common/bezier.py` | `CubicBezier` / `CubicBezierSpline`, used by the RF3 strips. |
| Edit as Curve (M18) | Created a Blender curve through the vertices and resampled the path by arc length on Apply. A separate implementation. |
| Strokes, PolyPen | No handles. |
| Path / topology helpers | `helper_ops.edge_paths` / `corners` (M18) for paths, branches and corners. |
| Invalidation | RF target version (`get_version`) and element hashes (M16A). |
| Drag infrastructure | split redraw, deferred target write and visibility accel (M16 / M16A). |
| Undo | RF undo stack in sessions; Blender's operator undo outside. |

RF4 behaviour taken over:
- **Where handles show:**
  - edge path: along the edges;
  - face strip: at the face centres, and scaling a control point scales the width;
  - face patch: around the perimeter, with the inside interpolated.
- **Handle types:** endpoints have one handle, corners have vector handles, smooth points have automatic handles, and an aligned type is available.
- **Keys:** V switches the type; Alt C toggles visibility (on by default in PolyStrips and Strokes).

## 2. Architecture

```
selection (RF target BMesh, or the Edit Mode BMesh)
   -> rfmesh/curve_handles.paths_from_selection          adapters: EDGES / FACE_STRIP / PATCH
   -> CurvePath   (ordered world points, closed, followers = which vertices follow which point(s),
                   side offsets for strip width, corners, the elements it was built from)
   -> CurveHandleSet (Control: pos, kind AUTO / VECTOR / CORNER, handle offsets, scale)
        piecewise cubic Bezier; edits: move_point, move_handle, set_kind, insert, remove, scale_point
   -> curve_handles.apply: vertex = start + (curve now - curve at creation) at its parameter
        (+ scaled side offset) -> back onto the surface with its offset -> caller writes to_local
```

| Consumer | How it uses the core |
|---|---|
| Inside RetopoFlow: `rf/rf_curvehandles.py` (`RetopoFlow_CurveHandles` mixin) | One layer for all non-brush tools, driven by the selection. The main FSM gives it the event before the tool (`ch_handle_input`), and only when it is hovering a handle. Hover is screen space with a UI-scaled radius, and a point wins a tie against a handle tip. Drag state: enter (undo push, split redraw, accel defer) → drag (point: raycast on the source; handle tip: view plane at its depth) → release (`validate_region`; a collapse reverts the drag) / Esc (`undo_cancel` + the set's snapshot). |
| Outside RetopoFlow: Edit as Curve / Apply Curve (`helper_operators.py`) | The same `paths_from_selection` + `CurveHandleSet` build the Blender curve. Handles are written explicitly (Auto / Vector → aligned, Corner → free), so an unedited Apply moves nothing. Apply rebuilds the same sets deterministically and runs `curve_handles.apply`. |

What a CurvePath / CurveHandleSet holds, against the M19 list:
- ordered vertices (edge paths) or faces (strips), open / closed, corners (`helper_ops.corners`: turning angle, sharp edges, boundary changes);
- world points, cumulative arc length per segment (point parameters), handle state and a version counter;
- the elements it was built from (`stale()`: invalid elements or changed hashes; no indices are kept inside a session).

Topology relationship: handles change positions only. No vertex, edge or face is created or removed by a handle edit.

**Deformation model:** each vertex is displaced by the change of the curve at its parameter.
- No edit means no movement, so there are no fake handles.
- Detail between control points is kept.
- An AUTO point's move affects at most two segments on each side.

**Invalidation:** a set is rebuilt when any of these changes:
- the target version (topology or selection);
- the tool, the spacing or the corner angle;
- the set is stale: undo / redo replace the BMesh, or a tool changed the mesh.

The set is kept, not rebuilt, after its own edits (the key is refreshed), so types and inserted points survive. During a drag the cached set is used.

## 3. Implemented features

| Feature | Notes |
|---|---|
| Edge paths | open and closed, split at branches, corners from angle / sharp edges / boundary change; PolyPen and Strokes selections, any edge selection |
| Face strips | PolyStrips; handles at face centres; width scaled across the strip only |
| Face patches | perimeter handles; inside vertices interpolated (inverse distance) |
| Handle types | AUTO (default), VECTOR (aligned), CORNER (split, straight at creation); endpoints keep one handle |
| Type switching | AUTO → VECTOR / CORNER and VECTOR → CORNER keep the curve; CORNER → VECTOR aligns; → AUTO recomputes; only that point changes |
| Insert | de Casteljau split: the curve and the mesh do not move; inserting at a segment's ends is refused |
| Remove | interior points; parameters by arc length; ends of open paths refused |
| Drag | point (on the surface, offset kept) and handle tips (view plane); collapse → reverted |
| Cancel | exact (RF undo cancel + handle snapshot) |
| Undo / redo | one RF undo step per drag / type / insert / remove |
| Visibility | per tool option, Alt C; brushes never; hiding does not rebuild anything |
| Mirror | writes through `symmetry_real` (clip): nothing crosses the plane |
| Non-uniform scale | world-space curve, local writes |
| Keys | Alt C toggle, V type, I insert (hovering the curve), X / Del remove (hovering a point); V / X / Del keep their usual meaning elsewhere |

## 4. Tests

| Suite | Result | Covers |
|---|---|---|
| B `tests/blender/test_curve_handles.py` | 13, all pass | no edit → no movement (open / closed); point move exact and local; closed loop seam continuity; insert keeps curve and mesh; remove (ends refused, deterministic); type switching keeps the curve; handle drag converts AUTO → aligned; sharp corner → CORNER; stale after a delete; adapters (single vertex → none, T split, strip width, patch inside follows); non-uniform scale and surface offset |
| G `tests/gui/gui_curve_handles.py` | 16, all pass (real RF session) | see list below |
| G `gui_helper_operators.py` | 16 | Edit as Curve via the shared core: unedited round trip moves nothing; edited (curve moved) follows with spacing kept |
| U | | `test_curve_handles_dependencies`; `test_curve_handles_are_one_shared_layer` (FSM hook, Edit as Curve uses the core, no per-tool copies) |

The 16 G scenarios in `gui_curve_handles.py`:
- the edge path set in Strokes, created without movement;
- hover in screen space;
- dragging a point (local, topology the same, offset kept);
- one undo step (undo / redo);
- a collapse reverted;
- exact cancel;
- type + insert keep the set without moving the mesh;
- remove, and an end refused;
- Alt C, PolyPen / Tweak none, PolyStrips shown;
- stale after undo;
- PolyStrips face strip width;
- patch;
- Mirror X clipping;
- scaled target;
- dense 10k: build 20 ms, drag step 2.2 ms.

## 5. Full run

`python -B tests/run_all.py --gui --save-baseline m19_baseline` (Blender 5.2.3):

| Category | M18 baseline | M19 baseline |
|---|---|---|
| U | 97 pass, 3 xfail | 99 pass, 3 xfail |
| B | 365 pass, 1 xfail | 376 pass, 1 xfail (+13 curve handles; −2 old Edit as Curve helpers, replaced) |
| G | 313 pass, 3 fail | 329 pass, 3 fail (+16 curve handles) |

- The 3 G failures are the known M16A visibility-accel rebuild budget checks (1.1–1.8 s against 400 ms).
- `compare_results m18 -> m19`: no status changes, no regressions.
- All earlier tool scenarios pass: PolyPen, PolyStrips (HOTFIX 13A + M16A edge-only), Strokes, Contours, Patches, AutoFill, Tweak, Relax, selection move, standalone operators, session cycles.

## 6. Known limitations

- **Handle state is part of RF's undo** (since HOTFIX_CURVE_INSERT): every undo step stores the edited sets by vertex index, so handle types and inserted points come back on undo / redo (`gui_curve_handles`: "the handle type survives undo / redo"). A layout whose vertex indices no longer match is dropped and the set is rebuilt with default types.
- **RF3 PolyStrips' own strip handles** remain in the code. They are switched off (hover and drawing) while the shared handles are shown in PolyStrips; with the shared handles hidden (Alt C), PolyStrips shows its RF3 handles as before. Removing them is a follow-up.
- **Generated (not yet committed) stroke / strip previews have no handles.** Handles act on the topology a tool created: Strokes and PolyStrips select their result, and that selection gets handles.
- **Edit as Curve:** points or splines added / removed in Blender's curve editor are refused on Apply (insert / remove with the RF handles instead). Blender's own handle types after editing are mapped FREE / VECTOR → CORNER, others → VECTOR.
- **No axis locking** (X / Y / Z keys) during a handle drag; no proportional editing.
- **No Alt-drag scale / rotate gestures** (RF4). Strip width is the `scale_point` edit; it is used by the API and tests, but no hotkey is bound yet.
- **Combined regression scene:** there is no single .blend with all 25 cases. The B and G scripts build the cases they test. Cases not covered: seams / creases / multiple islands with handles, Y / Z mirror, interactive mouse timing.
