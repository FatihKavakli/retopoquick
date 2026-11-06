# Milestone 05: Centralized mesh operation system

**Branch:** `m05/mesh-operations`, based on `m04/edit-mode-session` (`8d4e316`).
**Baseline:** `tests/baseline/m05_baseline.json`

## Inspection findings

Topology changes were spread over three layers, and tools called them from about 150 places:

- `RFTarget` methods in `rfmesh/rfmesh.py`
- the `RFVert/RFEdge/RFFace` wrappers in `rfmesh/rfmesh_wrapper.py`
- the RF context in `rf/rf_target.py`

Problems found:

| # | Problem | Effect |
|---|---|---|
| 1 | `new_edge` on an existing edge raised BMesh's `ValueError`. Tools do not catch exceptions; only Knife has a single `try`. | An action failing half way **kept the geometry created before the error** (partial geometry) |
| 2 | Return types were inconsistent: `new_face` returned a raw `BMFace` when a covering face already existed and a wrapper otherwise | Callers had to handle two kinds of result |
| 3 | `delete_*` and `dissolve_*` did not deduplicate their input | The same element given twice was removed twice, which raises |
| 4 | Multi-step operations (`collapse`, `holes_fill`, `merge_robust`'s pieces) had no atomicity | A failure in the middle left the mesh half changed |
| 5 | **Found by the new tests:** the pin custom-data layer was created lazily, inside `RFVert.co` | Adding a BMesh layer invalidates every existing element reference. Placing the first new vertex of a session could leave callers holding a removed vertex (`ReferenceError`). It stayed hidden in normal sessions because drawing creates the layer earlier. |
| 6 | `holes_fill` printed its result and returned nothing | Callers got no result |

## Implemented features

1. **`retopoflow/rfmesh/mesh_ops.py`**: the shared layer. It depends on bpy, bmesh and mathutils only, and an architecture test enforces that.

   | Area | Functions |
   |---|---|
   | Creation | `create_vert`, `create_edge` (returns an existing edge instead of raising), `create_face` (exact existing face returned; a covering face returned or refused; zero-area refused; missing edges created) |
   | Merging and splitting | `merge_verts`, `split_edge` (factor and reference vertex validated), `split_face` (vertices must be in the face and non-adjacent) |
   | Dissolving and deleting | `dissolve_edges`, `dissolve_verts`, `dissolve_faces`, `delete_faces`, `delete_edges`, `delete_verts` (stale and duplicate input skipped, hidden elements left alone, loose cleanup) |
   | Boundaries | `is_boundary_edge`, `boundary_edges`, `boundary_loops` (ordered chains with a closed flag) |
   | Normals | `orient_face`, `update_normals`, `recalc_face_normals` |
   | Synchronization | `refresh_tables` (lookup tables and indices), `alive()` (filters stale and duplicate references) |
   | Validation | `validate()`: stale references, repeated or too few vertices, faces without area, duplicate vertex sets, non-manifold edges |
   | Atomicity | `transaction()`: snapshot, then an in-place restore on failure (same BMesh object; custom layers and selection preserved). Re-raises as `MeshOpError`. |

2. **Contract:** inputs are validated before any change. A raised `MeshOpError` (a `ValueError`) means the mesh is unchanged. Results are always valid elements.
3. **Existing API routed through the layer.** Signatures and return conventions are kept, so the tools did not change:
   - `RFTarget`: `new_vert`, `new_edge`, `new_face`, `merge_vertices`, `holes_fill`, `delete_*`, `dissolve_*`, `update_face_normal`.
   - Wrappers: `RFEdge.split`, `RFEdge.collapse` (now atomic), `RFFace.split`.
4. **Rollback of failed tool actions** (`rf/rf_undo.py`, `rf/rf_fsm.py`). The start of every modal event is marked. If an exception is reported after an `undo_push()` in the same event, that step is cancelled, so the mesh returns exactly to its state before the action. This reuses RetopoFlow's existing undo stack. **No new undo system.**
5. **Pin layer** created up front in `RFTarget.__setup__` (problem 5).

## Modified files

**Add-on:**

- New: `retopoflow/retopoflow/rfmesh/mesh_ops.py`
- Changed: `rfmesh/rfmesh.py`, `rfmesh/rfmesh_wrapper.py`, `rf/rf_undo.py`, `rf/rf_fsm.py`

**Tests and docs:**

- New: `tests/blender/test_mesh_ops.py`, `tests/baseline/m05_baseline.json`, this file
- Changed: `tests/gui/gui_session_cycles.py`, `tests/blender/perf_baseline.py`, `tests/unit/test_architecture.py`, `tests/README.md`, `docs/architecture/ARCHITECTURE.md`

## Architectural decisions

- **Behavior changes on purpose (consistency):**
  - Creating an edge that already exists returns it.
  - `new_face` always returns a wrapper.
  - The rule "an existing face that covers all given vertices is returned" is kept, because it prevents overlapping faces (RF3 behavior).
- **Atomicity by snapshot only where needed.** Single BMesh primitives are validated first and are atomic in BMesh itself, so they skip the snapshot. Only multi-step operations pay for it: about 19 ms per transactional merge on a 20k-face target.
- **Rollback scope:** an action is rolled back when the error happens in the same modal event as its `undo_push()`. An action that pushes in one event and fails several events later (for example in a drag state) is not rolled back automatically. Its undo step is still available.
- **Blender undo is not touched.** RF records "RetopoFlow Entry/Exit" steps as before. The G test verifies Blender's undo and redo across a session.

## Tests actually executed

| Suite | Result |
|---|---|
| U (Python 3.13.14) | 32 pass, 6 xfail. Includes the new architecture rule for `mesh_ops`. |
| B (Blender 5.2.3, background) | 61 pass, 1 xfail. Includes 22 new `mesh_ops` / RFTarget tests. |
| **G (windowed Blender, real RF modal)** | **7/7 cycles pass** |
| Comparison with the M04 baseline | No regressions, no fixture changes, no status changes |

**What the B tests check:**

- Every operation succeeds and leaves a mesh that passes both `mesh_ops.validate` and the `tests.meshcheck` integrity check.
- Every invalid call raises `MeshOpError` **and leaves the mesh fingerprint identical**: NaN coordinates, same vertex twice, stale references, too few or collinear vertices, a covered face with `covering_face='error'`, merging one vertex, a split factor of 1.0, a foreign reference vertex, adjacent or foreign face-split vertices.
- A transaction failure restores the mesh in place: same object, identical fingerprint, custom layer and selection kept, earlier references reported stale by `alive()`.
- `boundary_loops` returns a closed loop of 12 vertices on a grid, and an open chain on wire edges.
- `validate()` reports non-manifold edges and zero-area faces.
- RFTarget semantics: `None` for fewer than 3 vertices, covering faces returned, existing edge returned, merge then delete with duplicate input.
- RF undo snapshots reproduce before and after topology exactly.

**What the G test checks in every loaded cycle**, in a real session:

- A face created through `mesh_ops` takes the mesh from 121/220/100 to 124/223/101 (verts/edges/faces). RF undo returns it to 121/220/100, and redo to 124/223/101.
- A tool action with an injected exception is automatically rolled back to 121/220/100.
- `validate()` reports no problems afterwards.

The new final cycle checks Blender's own undo across a committed session: 124 verts, undo to 121, redo to 124, undo to 121. The full Blender state comparison and the draw-handler balance (6/6) still pass in all 7 cycles.

## Known limitations

- **The tools' own interactive code paths were not exercised** (PolyPen insert, Strokes, Contours cut, Knife, and so on, driven by mouse strokes). They use the routed RFTarget and wrapper API, whose behavior is covered by tests. Their end-to-end behavior still needs the manual checks I-03 to I-09.
- `merge_robust` is not a single transaction. Its sub-steps are, and the RF-level rollback covers the action.
- Automatic rollback only covers failures in the same modal event as the `undo_push()`.
- Only Blender 5.2.3 was tested.

## Remaining bugs

Unchanged from M04:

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

All acceptance criteria are met and tested:

- Operations behave consistently.
- Invalid operations fail safely.
- Cancelled or failed actions leave no partial geometry.
- RF undo and redo work, and so do Blender undo and redo.
- No stale references are returned or used (`alive()`, pin-layer fix).
- Tools load and the baseline shows no regressions.

The one gap: the tools' interactive input paths were not driven end to end.
