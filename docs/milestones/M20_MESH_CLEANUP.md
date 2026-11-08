# Milestone 20: Mesh Cleanup & Topology Repair System

Branch `milestone-20-mesh-cleanup`.

## 1. Architecture

```
Edit Mode BMesh
  -> rfmesh/cleanup.analyze(bme, to_world, scope ALL / SELECTED, Settings, surface)     read only
       -> Report {category: [Issue(type, severity, verts, edges, faces, suggested, destructive, confidence, info)]}
  -> Topology Health panel (cached counts)  /  select category (select + frame)
  -> repair operator: invoke = preview dialog (candidates, expected result, options) -> confirm
       -> HelperOperator pipeline (M18): snapshot -> cleanup.<repair>(bme, report, ...) -> topology_check on the
          touched faces -> rollback on failure, else one undo step -> re-analysis (before / after counts) -> selection
```

- One shared core (`rfmesh/cleanup.py`). It builds on `mesh_ops` (transactions, validation, deletes), `relax_solver.good_corners` (concavity) and `patch_solver.autofill` (hole fill, M15). Nothing is copied per tool.
- Analysis never changes the mesh. Every repair works on a Report and only touches the elements it lists.
- All distances are in world space (`to_world`), so non-uniform object scale is handled. Writes go back through `to_local`.
- Mirror: duplicates are never merged across a mirror plane. Vertices on opposite sides of an enabled plane (beyond the mirror threshold) never merge. Hole fill gets the mirror axes and threshold.

| Category | Severity | Detection | Repair |
|---|---|---|---|
| Duplicate vertices | ERROR | KDTree + union find in world space (merge distance) | MERGE: `pointmerge`; duplicate faces removed; options preserve boundaries / seams / sharp |
| Degenerate edges / faces | ERROR | zero length; unsigned fan area ≈ 0 or repeated vertices | DEGENERATE: `dissolve_degenerate`, flat faces deleted, their debris (edges / verts only they used) deleted |
| Loose vertices / edges, small islands | ERROR / INFO / INFO | no edges; no faces; ≤ N faces | LOOSE: vertices; edges and islands only when ticked |
| Non-manifold edges / vertices | CRITICAL / ERROR | > 2 faces; > 1 face fan (bow-tie vertex) | none (reported, select to fix by hand) |
| Flipped faces | ERROR / WARNING | winding against its neighbours (minority: ERROR), or a whole component facing away from the source (WARNING) | NORMALS: per component `recalc_face_normals` |
| Interior faces | WARNING | every edge used by > 2 faces | INTERIOR: delete |
| Holes / open boundaries | WARNING / INFO | closed boundary loops except the outer one; open chains are boundaries (not errors) | HOLES: Patch Solver AutoFill; ambiguous holes stay open with the reason |
| N-gons, triangles | n-gon INFO when planar, WARNING when concave / non-planar; triangles INFO | kind: planar / concave / non-planar | TRIANGULATE (n-gons) |
| Concave faces | INFO, ERROR when self-intersecting | `good_corners`; edge crossings on the best-fit plane | TRIANGULATE (self-intersecting) |
| Non-planar faces | INFO / WARNING | angle between fan triangle normals and the face normal | TRIANGULATE (strong) |
| Surface deviation | WARNING | distance to the source surface > max deviation; max / mean reported | SNAP: refuses moves beyond Max Move or that fold a face |

## 2. Operators and panel

| Operator | Undo | Notes |
|---|---|---|
| `cgcookie.retopoflow_helper_cleanup_analyze` | no (read only) | Scope, merge distance, planar tolerance, island size, max deviation (redo panel). Stores the counts for the panel. |
| `cgcookie.retopoflow_helper_cleanup_select` | yes (selection) | Selects one category's elements and frames them. |
| `cgcookie.retopoflow_helper_cleanup_repair` | one step | Operation enum. From the UI it opens a preview dialog first. Afterwards: before / after counts in the report, the cache refreshed, the result selected. |

- **Topology Health panel:** View3D sidebar → RetopoFlow tab, Edit Mode.
  - Analyze (entire mesh / selected).
  - One row per category found: count, severity icon, click = select + frame, wrench = repair with the same scope and settings.
  - "Out of date" is shown when the vertex / edge / face counts changed since the analysis.
- **Poll:** Edit Mode mesh, not while a RetopoFlow session runs (same as the M18 operators).
- **Inside RF:** curve handles (M19) go stale through element hashes when the mesh changes, so a cleanup done before a session cannot leave stale handles.

## 3. Tests

| Suite | Result | Covers |
|---|---|---|
| B `tests/blender/test_cleanup.py` | 16, all pass | one regression scene with every case; detection counts and severities; merge (all / selected / mirror / scale); degenerate (no debris); loose choices; normals; interior; holes via the Patch Solver; triangulate; snap; full pipeline then validation |
| G `tests/gui/gui_cleanup.py` | 16, all pass | registration, poll, analyze changes nothing, select + frame, panel buttons and out-of-date label, four repairs through `bpy.ops` with undo / redo, scope selected, non-uniform scale, refusal leaves the mesh unchanged, preview dialog changes nothing |
| U | `test_cleanup_dependencies` | `cleanup.py` imports only `mesh_ops`, `relax_solver`, `patch_solver` |

**Regression scene, before → after the pipeline** (merge, degenerate, normals, loose vertices, interior, holes, triangulate self-intersecting), measured in Blender:

| | Before | After |
|---|---|---|
| verts / edges / faces | 146 / 187 / 64 | 136 / 181 / 64 |
| Duplicate vertex groups | 5 | 0 |
| Degenerate edges / faces | 1 / 1 | 0 / 0 |
| Flipped faces | 1 | 0 |
| Loose vertices | 1 | 0 |
| Loose edges | 1 | 1 (kept: edge-only topology is not deleted unless asked) |
| Interior faces | 1 | 0 |
| Holes | 1 | 0 |
| Concave faces (self-intersecting = ERROR) | 4 | 2 (concave, valid) |
| Non-manifold edges / vertices | 5 / 7 | 1 / 3 (no automatic repair) |

Afterwards `mesh_ops.validate` reports only the deliberate 3-face edge.

## 4. Full run

`python -B tests/run_all.py --gui --save-baseline m20_baseline` (Blender 5.2.3):

| Category | M19 baseline | M20 baseline |
|---|---|---|
| U | 99 pass, 3 xfail | 100 pass, 3 xfail (+1 architecture) |
| B | 376 pass, 1 xfail | 392 pass, 1 xfail (+16 cleanup) |
| G | 329 pass, 3 fail | 345 pass, 3 fail (+16 cleanup) |

- The 3 G failures are the known M16A visibility-accel rebuild budget checks (1.1–1.8 s against 400 ms).
- `compare_results m19 -> m20`: no status changes, no regressions. Timing changes of 25–60 % show up in code M20 does not touch (fixture mesh checks, source loading). They are run-to-run machine variance, not a cleanup cost.

## 5. Known limitations

- **No automatic non-manifold repair.** Non-manifold edges and vertices are detected and selectable, but fixing them needs a decision only the user can make.
- **The panel's out-of-date check uses element counts.** Moving vertices without changing the topology does not mark the cached analysis as out of date. Run Analyze again.
- **Max deviation from the panel:** the Analyze buttons use the default (0 = not checked). Set it in the redo (F9) panel of Analyze; the panel's select / repair buttons then reuse it.
- **Interior faces** are only those whose every edge has > 2 faces. Internal faces with free edges show as non-manifold instead.
- **Holes** are filled only up to 64 edges, and only when AutoFill finds a valid patch. Others stay open with the reason.
- **No hotkeys** were added. The operators are in F3 search and in the panel.
- **No separate RF-tool integration.** The cleanup runs in Edit Mode. Inside an RF session it is unavailable (poll), as for the M18 operators.
- A symmetric bow-tie face has a Newell area of 0. It is now classified as self-intersecting, not degenerate, so it is triangulated, not deleted. `mesh_ops.validate` still calls it "no area" until it is triangulated.
