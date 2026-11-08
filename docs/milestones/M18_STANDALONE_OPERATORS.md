# Milestone 18: Standalone Modeling Operators

Branch `milestone-18-standalone-operators`.

References:
- RF4 Helper Ops: https://docs.retopoflow.com/v4/operators.html
- Blender operator conventions: `poll`, `execute`, `bl_options = {'REGISTER', 'UNDO'}`, redo panel through operator properties, `bmesh.from_edit_mesh` / `update_edit_mesh`.

## 1. Audit

Before M18, the only standalone operator was AutoFill (`cgcookie.retopoflow_autofill`, M15, in `blenderregister.py`). There was no standalone Relax, Even, Twist, Diamond, Curve or Rotate Topology. The Relax / Tweak brushes and the Contours twist existed only inside RetopoFlow.

Shared cores reused:

| Core | Used for |
|---|---|
| `relax_solver` (M17) | Relax, Even for faces |
| `patch_solver` (M15) | AutoFill, Rotate Topology |
| `contour_ops` (M14) | arc-length sampling (`_sample`, `polyline_length`); loop twist along its own curve (`twist`) |
| `mesh_ops` (M05) | split edge / face, dissolve, validate, transaction rollback |
| `topology_check` (HOTFIX 13A) | validation of new and moved faces |
| `tweak_brush` (M16) | boundary chains for sliding |
| `source_query` (M06) | snapping to source objects |

**Found while testing:** RetopoFlow registers `cgcookie.retopoflow_<tool>` for every tool ("start with this tool"). A helper with the id `cgcookie.retopoflow_relax` silently replaced the Relax start operator and broke unregistration. Helpers are therefore `cgcookie.retopoflow_helper_*`, and a U test guards against collisions.

## 2. Implemented operators

All of them are in Edit Mode under Vertex / Edge / Face menus › RetopoFlow and the right-click menu, in F3 and in Python. They are one undo step, have a redo panel, and do not need a RetopoFlow session.

### Relax: `cgcookie.retopoflow_helper_relax`
- **Purpose:** relax the selection with the Relax Brush's algorithm.
- **Selection:** selected vertices; unselected neighbours hold it in place.
- **Settings:**
  - Iterations (1–200; more is stronger);
  - Strength;
  - Boundary: Slide (along the boundary chain), Fixed or Free;
  - Snap: Original Mesh (BVH of the mesh before the operation), Sources or None.
- **Algorithm:** `relax_solver` tangential flow, one step per iteration. Topology neighbourhoods are cached for the whole operation.
- **Selection before / during / after:** unchanged.

### Even: `cgcookie.retopoflow_helper_even`
- **Edges:** selected edges are split into simple paths at branches and ends; closed loops are recognised. Each path is respaced by arc length between its fixed points:
  - open ends and branch junctions;
  - with *Preserve Sharp Angles*: turns sharper than *Sharp Angle*, vertices on sharp-marked edges, and changes of boundary status.
  
  *Smooth Loops* (on by default) respaces along a cubic through the vertices, so curved loops keep their curve. Off, it respaces along the edges themselves.
- **Faces:** a face selection equalizes the faces with the relax solver: *Equalize Faces* chooses edge lengths, or angles and areas. The region border and the mesh boundary stay fixed.
- **Other settings:** Face Iterations, Snap.
- **Selection after:** unchanged.

### Twist Loops: `cgcookie.retopoflow_helper_twist_loops`
- **Selection:** selected closed loops, ordered as one sequence of cross sections (consecutive loops are joined by edges). Anything else is refused.
- **Twist:** the first loop turns by 0 and the last by *Angle*, linearly interpolated in between; *Reverse* swaps the ends.
- **Axis:** each loop's own axis (centroid and Newell normal), never a world axis.
- **Retain Shape:** slides the vertices along the loop's own curve. Off, each loop turns rigidly.
- **Connections:** connections to unselected topology are kept, because only positions change.
- **Selection after:** unchanged.

### Diamond Bevel ("Diamond Junction"): `cgcookie.retopoflow_helper_diamond_bevel`
- **Result:** RF4 Diamond Bevel on one open edge chain in quad topology. Two edge rows are created parallel to the chain (a crease). Each end inside the mesh is capped with a diamond quad; the continuation edge is dissolved and the end vertex moves in, so the quad is a real rhombus. An end on the mesh boundary runs straight off.
- **Supported:** chain vertices of valence 4, ends of valence 3 or 4, quads on both sides.
- **Refused:** branched or closed selections, poles, triangles / n-gons around the chain. The mesh is left unchanged and a message is shown.
- **Setting:** Width, as a fraction of the side edges.
- **Selection after:** the new edge rows.

### Rotate Topology: `cgcookie.retopoflow_helper_rotate_topology`
- **Selection:** a face region with one outer boundary and four corners.
- **Steps:** the corners the region's grid hangs on move *Steps* boundary vertices.
- **Algorithm:** the inside is re-solved by the Patch Solver (REPLACE, the corners overridden) and projected back onto the region's original surface.
- **Kept:** the boundary vertices and the surroundings.
- **Selection after:** the new faces.

### AutoFill: `cgcookie.retopoflow_autofill` (M15, updated)
- **Algorithm:** the same Patch Solver as Patches, so M16A's INSET strategy and flow term apply automatically. Ambiguous boundaries are refused (M15).
- **Selection after:** the patch's outer edges, not its faces (as Patches since M16A).

### Edit as Curve / Apply Curve
- **Ids:** `cgcookie.retopoflow_helper_edit_as_curve` and `cgcookie.retopoflow_helper_apply_curve`.
- **Edit as Curve:**
  - Selected edge paths become one Bezier curve object with a spline per path (closed loops are cyclic), with automatic handles through the vertices, so the shape is preserved.
  - The paths' vertex indices and arc-length parameters are stored on the curve.
  - The curve is opened in Edit Mode.
- **Apply Curve** (right-click menu, Object / Curve Edit Mode):
  - moves the vertices onto the edited curve at their original arc-length parameters, so the spacing is kept;
  - removes the curve and returns to the mesh in Edit Mode;
  - refuses if splines were added or removed, or if the mesh changed in the meantime.

### Loop transformation helpers
Not added beyond the above: Relax, Even (redistribute), Twist and Rotate cover the useful loop operations.

## 3. Architecture

```
rfmesh/helper_ops.py      algorithms (BMesh + to_world / to_local; no bpy context, no RetopoFlow)
   uses relax_solver, patch_solver, contour_ops, mesh_ops, topology_check, tweak_brush
retopoflow/helper_operators.py   Blender operators + menus
   HelperOperator.execute: poll -> selection analysis -> operation (helper_ops) -> validation
   (topology_check on the touched faces; on failure the BMesh snapshot is restored) ->
   update_edit_mesh -> selection restored (by index) or the documented result selection
   edit_space(): world / local transforms (non-uniform scale), Mirror clip, source projection
   (shared with AutoFill, replacing its private copy)
```

- **Undo / redo:** `bl_options = {'REGISTER', 'UNDO'}`, so Blender pushes one undo step and the redo panel re-executes with new settings. Every operator computes from the current selection and settings, so redo is deterministic.
- **Inside RetopoFlow:** a running session holds its own copy of the target mesh, and editing the Blender mesh under it would desynchronise it. The operators' poll is therefore False while a session runs; this was tested.

## 4. Tests

### B: `tests/blender/test_helper_ops.py`, 17 tests, all pass

| Area | Covered |
|---|---|
| Paths | branch split, closed loop |
| Even, edges | straight uneven chain → exact 1-unit spacing; curved chain stays curved within the chord sag; sharp corner kept; two closed loops kept separate; object scaled (1, 2, 0.5) and rotated → world spacing |
| Even, faces | edge CV halved, border fixed, topology unchanged |
| Relax | 1 < 5 < 10 iterations progressively stronger; boundary Fixed / Slide |
| Twist | rotated tube: 0 / 30 / 60 / 90° interpolation, one end fixed, loops stay on their curve; rigid mode keeps every loop in its plane; rotated and scaled tube valid; a loop-less selection refused |
| Diamond | inner chain: all quads, `topology_check` clean; boundary end runs straight off; branched selection refused, mesh unchanged |
| Rotate Topology | 3×3 region: 9 quads, border kept, inside re-routed, on the surface |
| Curve | round trip keeps the spacing and follows the edited curve |

### G: `tests/gui/gui_helper_operators.py`, 16 scenarios, all pass (real Blender window, `bpy.ops` as F3)
- Registration of all 7 operators; unregister removes them; register again without duplicates.
- Poll: Edit Mode mesh yes; Object Mode no; a curve no.
- Each operator: FINISHED, correct result, valid mesh, one undo step (undo restores, redo reapplies). The step is pushed the way F3 does for UNDO-flag operators, and the flag is checked.
- Redo-panel setting changes the result: Relax Iterations 1 vs 10.
- Refusals leave the mesh unchanged: Even with nothing selected, Twist without loops, Diamond with a branch.
- Even on a (1, 2, 0.5) scaled object: world spacing exact.
- Edit as Curve → edit the curve → Apply Curve.
- Inside a RetopoFlow session the operators are not offered; afterwards they are.

### U
- `test_helper_ops_dependencies`
- `test_helper_operator_ids_do_not_collide_with_tool_start_operators`

## 5. Acceptance matrix

| Category | Result |
|---|---|
| Relax: single / multiple loops, irregular, boundary, surface (Original / Sources), iteration counts, undo / redo, outside RF | PASS with Original Mesh snapping. Snapping to source objects: NOT TESTED (same `SourceIndex` path as AutoFill) |
| Even: straight, curved, open, closed, multiple loops, partial chain, branch, faces, sharp corner, uneven spacing | PASS |
| Diamond: valid junction, quad topology, boundary, unsupported, no invalid topology | PASS. Poles are refused, not converted |
| Twist: straight, curved (ring tube), cross sections, start / end, interpolation, rotated, non-uniform scale, boundary (connections kept), undo / redo | PASS |
| AutoFill: simple, irregular, concave, multiple loops, unsupported, Patch Solver reuse, undo / redo | PASS (M15 matrix + G) |
| Edit as Curve: open path, closed loop, multiple paths, irregular spacing, shape | PASS for open path + spacing (G, B). Closed / multiple paths: implemented, NOT TESTED in G |
| Topology Rotate: regular grid, partial selection, shape, boundary | PASS. Curved surface: NOT TESTED |
| General: registration, unregistration, poll, F3 path (`bpy.ops` EXEC), Edit Mode, outside RF, undo, redo, selection preservation, mesh integrity, non-uniform scale | PASS |
| Inside RetopoFlow | PARTIAL: the operators are deliberately unavailable during a session (state stays valid) |
| Proportional editing | NOT SUPPORTED (no fake support): the operators ignore it |

## 6. Full run

`python -B tests/run_all.py --gui --save-baseline m18_baseline` (Blender 5.2.3):

| Category | M16A baseline | M18 baseline |
|---|---|---|
| U | 95 pass, 3 xfail | 97 pass, 3 xfail |
| B | 348 pass, 1 xfail | 365 pass, 1 xfail (+17 helper ops) |
| G | 297 pass, 3 fail | 313 pass, 3 fail (+16 helper operators) |

- **The 3 G failures:** the same visibility-accel rebuild budget checks as in M16A (0.95–1.4 s against 400 ms), an open M16A item.
- **`compare_results m16a -> m18`:** no status changes, no regressions.
- **Found and fixed in the test harness:** the first M18 run showed PolyPen session cycle 11 failing, intermittently and only in a full run. The cause was the add-on's persisted options file:
  - the M16A UI profile script had written an invalid `select geometry` value;
  - other scripts had left non-default radii and automerge values.
  
  `run_all` now starts every G script from the default options and puts the file from before the run back at the end. The UI profile script uses valid values and restores what it changes. With default options all 19 session cycles pass.

## 7. Known limitations

- **Inside a RetopoFlow session** the standalone operators are not available (poll False). Running them there would edit the Blender mesh under RetopoFlow's copy. Integrating them as RF actions is future work.
- **Proportional editing** is not supported.
- **Diamond Bevel:** RF4's Flatten options are not implemented; poles and non-quad surroundings are refused.
- **Rotate Topology:** needs a region with four corners (grid regions); other shapes are refused with the solver's reason.
- **Even:** the "Smooth Loops" cubic is through the existing vertices; it cannot recover a curve that sparse vertices do not describe.
- **Edit as Curve:** the curve is a separate object. Adding or removing curve points is allowed, but adding or removing splines makes Apply refuse.
- **Undo in the G test:** operators run from a script do not push an undo step themselves. The test pushes it as Blender's UI does for UNDO-flag operators, and checks the flag.
