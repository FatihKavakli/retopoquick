# Regional Auto Retopo (Hover Smart Fill)

Branch `regional-auto-retopo` (from `main` after the critical tool fixes).

Hover an empty closed region of the target: a ghost fill appears. Double-click it: it is created.
Nothing is configured, nothing is written to the mesh before the double-click.

## 1. Architecture

```
target topology (version)
  -> rfmesh/regional.find_regions: closed loops of boundary / wire edges (helper_ops.edge_paths)
  -> classify (when the cursor is inside): VALID / NOT_EMPTY (outline of existing faces) /
     SELF_INTERSECTING / TOO_SMALL
  -> regional.solve: patch_solver.extract (HOLES) -> patch_solver.solve (candidates, quality score,
     validation against the mesh incl. mirror); corner angles 120 / 150 / 90 / 179 tried, best valid wins
  -> rf/rf_regional (layer, all non-brush drawing tools): screen-space hit test, cached solution,
     ghost drawn with the shared rf_drawing.draw_patch_preview (also used by Patches)
  -> double-click over the ghost: patch_solver.validate again -> undo_push -> patch_solver.commit
     -> topology_check -> select the patch outline -> dirty (version: regions, curve handles, accel)
```

| Reused system | How |
|---|---|
| Boundary / chain ordering | `helper_ops.edge_paths` (same as curve handles) |
| Self-intersection | `cleanup._self_intersecting` (M20) |
| Region fill, ranking, validation, commit | Patch Solver (M15): `extract`, `solve`, `validate`, `commit`, `patch_border` |
| Surface conformity | the solver's `project` (source surface query) |
| Mirror | `topology_check.mirror_spec` + `symmetry_real` to_local (clipping), the solver's mirror validation |
| Preview drawing | `rf_drawing.draw_patch_preview` (moved out of Patches, now shared) |
| Input / status | modal hook next to the curve handles; `rf_statusbar` shows the region's state |
| Undo | RF undo (one step per commit) |

There is no new solver, boundary detection, validation or projection: the feature consumes the
shared ones (`test_regional_dependencies` enforces it).

**States:**

| State | What you see |
|---|---|
| No region / valid region not hovered | nothing |
| Hover | the ghost: faint fill and stippled lines, new vertices, poles |
| Over a ghost face | the fill and lines get stronger |
| Commit | on double-click; if the fresh validation fails, nothing is created and the reason shows briefly |
| Invalid | a red outline, and the status bar gives the reason (crosses itself, no solution, ...) |
| Esc | hides the ghost until the cursor leaves the region |

**Caches:**
- Regions: by topology version and BMesh identity (undo replaces it).
- 2D outlines: by view version.
- Classification: per region, when first hovered.
- Solution: per region and topology version; solved once, on first hover.
- Moving the cursor inside a region only redraws.

**Tools:** PolyPen, PolyStrips, Strokes, Contours, Select. Not in:
- Tweak and Relax (brushes);
- Patches (it has its own selection-based preview);
- Knife and Loops (their single click inserts).

Option `regional fill` (on); keymap `regional fill` = LMB double-click, in the keymap editor. A double-click elsewhere keeps its meaning (smart select).

## 2. Tests (Blender 5.2.3)

| Suite | Result | Covers |
|---|---|---|
| B `tests/blender/test_regional.py` | 12, all pass | hole in quads (region) vs outline of faces (not); bow-tie and open chain invalid; point in polygon; drawn rectangle, square, circle, oval, L, C, elongated, organic; cylinder, sphere, wavy surface (fill on the surface, deviation < 0.02); solving never changes the mesh; commits valid |
| G `tests/gui/gui_regional.py` | 14, all pass (real sessions) | nothing outside; ghost inside, solved once while moving; status text; leave / re-enter; single click does not commit; Esc hides / re-shows; double-click commits 4 quads continuing the grid, outline selected; undo / redo; filled region gives no ghost; drawn wire circle; self-intersecting boundary refused with a message; off in Tweak; ghost drawn by Blender; Mirror X; dense mesh timing |
| U | `test_regional_dependencies` | |

**Full run** (`python -B tests/run_all.py --gui --save-baseline regional_baseline`):

| Category | Fixes baseline | This feature |
|---|---|---|
| U | 109 pass, 3 xfail | 110 pass, 3 xfail |
| B | 395 pass, 1 xfail | 407 pass, 1 xfail (+12) |
| G | 386 pass, 3 fail | 398 pass, 5 fail (+14 regional) |

- 3 of the G failures are the known M16A visibility-accel budget checks.
- The other 2 are timing budgets, and both were checked:
  - **`[Face] mirror Y on`:** 402 ms against 400 ms. Run on its own: 393 ms, pass. Earlier baselines: M21 381 ms, fixes 199 ms, so this check swings by machine load.
  - **Status bar, unchanged event:** 75 µs against 50 µs. `main` *without* this feature, run on the same machine at the same time: 61 µs, also a fail. The machine was slower; this is not a cost of this feature.
- The status-bar hook now only does a dict lookup when no region is hovered, and outline hit tests use a bounding box first.

## 3. Performance (measured, G)

| | small target (60 faces) | dense target (10k verts) |
|---|---|---|
| Region scan (once per topology change) | 0.6 ms | 21 ms (was 128 ms before classification became lazy) |
| Solve (once per region per topology change) | 58–66 ms | — |
| First hover (classifies the loops under the cursor) | — | 149 ms (the 400-vertex outer outline is classified once) |
| Hover move, cached | 1.7–2.4 ms (incl. status bar) | 0.18–0.56 ms |

## 4. Limitations

- **One region at a time.** The smallest region under the cursor is the one shown.
- **No density or strategy control.** Mouse-wheel density and Shift+Wheel strategy were not implemented: this first version shows the automatic best solution only. In Patches, Shift+Wheel already cycles the solver's strategies.
- **Regions are closed boundary or wire loops of the target.** Not supported:
  - loops that share a vertex (figure-8): they are split at the branch, so no region forms;
  - a loop that crosses the mirror plane (it is open on the real side);
  - holes inside holes;
  - nested loops: only the innermost loop counts.
- **Organic boundaries depend on the Patch Solver.** They are filled when one of the tried corner angles gives a valid candidate; otherwise the status bar says the region cannot be filled.
- **"Continue the surrounding flow" is the Patch Solver's ranking** (quality and flow error), not a separate flow-field solver.
- **Double-click is Blender's LMB double-click event.** Its timing follows Blender's preferences. Tested by injecting the keymap action, not with recorded mouse events.
- **The first hover after a change on a dense mesh** costs up to ~150 ms: classification and solve.
