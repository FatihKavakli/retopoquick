# Patch Revision: Controlled Patch System

Branch `patch-revision` (from `main` after Regional Auto Retopo). Tool names unchanged.

## 1. Audit

| Part | Where | Before this revision |
|---|---|---|
| Entry point / modal states | `rftool_patches/patches.py` (`main`, `move`) | as listed |
| Boundary extraction / ordering / corners | `patch_solver.extract`, `_chains`, `detect_corners` (angle, topology corners, user overrides) | as listed |
| Generation / strategies | `patch_solver.generate` → `_loop_candidates` (grid on corners, corner shifting, virtual corners, concave splits, INSET), bridge, loft, open fills | as listed |
| Ranking / validation | `quality`, `flow_error`, `score`; `validate` (overlap, duplicates, mirror, winding) | as listed |
| Surface projection, local relax | `finish(project, smooth)`: generated points only | as listed |
| Preview / commit / undo | `Solution.preview()` drawn by the tool; `commit` atomic; RF undo | as listed |
| Selection after commit | `patch_border`: outer edges only | as listed |
| Mirror | `topology_check.mirror_spec` + `symmetry_real` to_local | as listed |
| Controls | Shift Wheel strategy; Alt Wheel transition (offset); Wheel segments; Ctrl Shift click toggles a corner; twist / steps / smooth in the panel | **gaps:** Wheel did nothing for holes (segments only affect bridge / loft); corners could not be moved, only toggled; no flow control; smoothing only in the panel; the solution was written as text in the viewport; a 4-edge concave hole was split into 2 triangles |
| Regional Auto Retopo | `rfmesh/regional.py` → the same `patch_solver` | already sharing the solver; preview drawing already shared (`rf_drawing.draw_patch_preview`) |

## 2. Implemented

**Shared solver** (`rfmesh/patch_solver.py`), used by Patch, Regional Auto Retopo and AutoFill:
- **`Settings.flow`:** the fill's corners move along the boundary by N vertices, so the grid's flow rotates on the surface. It is defined by the boundary, not by world axes. It applies to every fill level (the inside of an inset too).
- **`Settings.rings`:** N rings of quads along the boundary, then the inside is filled. This adds density inside a hole whose boundary (the surrounding density) is fixed. An explicit request returns only that candidate.
- A 4-edge hole is one quad even when it is concave. The validator still rejects folded or self-intersecting faces.
- Defaults are 0, so Regional Auto Retopo and AutoFill keep their automatic behaviour.

**Patch tool** (viewport first, no new panel):

| Control | Input | Effect |
|---|---|---|
| Density | `=` / `-` (also Shift Up / Down arrow) | holes: rings inside the hole; open boundaries: steps; bridge / loft: segments. **Correction (hotfix):** this row first said "Wheel"; a plain Wheel is Blender's zoom (RetopoFlow passes navigation through), so it never reaches the tool. Shift Wheel is Strategy. |
| Strategy | Shift Wheel | cycles the valid candidates (unchanged) |
| Flow | Ctrl Alt Wheel | rotates the flow; the fill's first side is highlighted (cyan) |
| Smoothing | Ctrl Wheel | local relax of the generated vertices only; the boundary never moves |
| Transition | Alt Wheel | moves the transition / triangle position (unchanged) |
| Corner placement | LMB drag a corner handle | moves the corner along the boundary to the vertex nearest the cursor; the preview re-solves only when that vertex changes; Esc during the drag restores |
| Corner toggle | Ctrl Shift click | unchanged |
| Confirm | Enter / F | validated commit, one undo step, outer edges selected |

- **Corner handles:** 14 px dots (18 px when hovered or dragged), with a hit area of at least 16 px, UI scaled. Hovered is brighter, dragged is green.
- **Status bar:** the Patch keys and the current solution (strategy, faces, poles, rings, flow, smoothing, and the reason if invalid). The solution text is no longer drawn in the viewport.

## 3. Tests (Blender 5.2.3)

| Suite | Result |
|---|---|
| B `test_patch_solver.py` | 33, all pass. New `TestPatchControls`: flow changes the fill (3 variants, valid, committed); rings add faces (1 → 2 rings, all quads, committed); a concave 4-edge hole is a single quad; Mirror Y and Z (RF's real sides: y ≤ 0, z ≥ 0) |
| B `test_regional.py` | 12, all pass (after the shared solver changes) |
| G `gui_patch_controls.py` | 16, all pass, real sessions. Controls driven through the tool's own key handling (keymap actions injected; real window events: see the hotfix's `gui_input_events.py`): preview with the mesh unchanged; density (`increase count`) 16 → 32 → 48 faces and back; Ctrl Alt Wheel flow; Ctrl Wheel smoothing (24 generated vertices moved, the boundary exactly fixed); Shift Wheel; Alt Wheel; status bar text; corner drag (10 px off still grabs it, corners and fill change) and Esc; confirm (32 faces, 16 outer edges selected, no faces selected, no ghost); undo exact, redo; cancel by deselect and tool switch (no ghost, mesh exact); curved surface (deviation 1e-7); Mirror X; drawing by Blender |
| G `gui_patches.py`, `gui_regional.py` | in the full run (M15 patch scenarios, Regional Auto Retopo) |

**Full run** (`python -B tests/run_all.py --gui --save-baseline patch_revision_baseline`):

| Category | Regional baseline | This revision |
|---|---|---|
| U | 110 pass, 3 xfail | 110 pass, 3 xfail |
| B | 407 pass, 1 xfail | 411 pass, 1 xfail (+4) |
| G | 398 pass, 5 fail | 362 pass, 4 fail, 3 script errors |

- **The 3 script errors:** `gui_polystrips_hotfix`, `gui_relax` and `gui_helper_operators` each hit "RF did not load". The session started, but its loading state never ran a single stage: no modal event reached the operator. Each script was then run on its own and passed completely: PolyStrips 27/27, Relax 25/25, helper operators 16/16.
- **The same stall happened once in the M21 full run** (Patches). It is intermittent in long runs and its cause is not known; it is not in code this revision touches.
- **The 4 failures:**
  - the 3 known accel budget checks;
  - the status-bar per-event budget: 57 µs against 50 µs. `main` measured 61 µs on this machine in the previous milestone, so this is machine dependent.
- `compare_results`: no regressions. `[Face] mirror Y on` passes again.

**Performance:** a density step (re-solve with rings) takes 12.9 ms on the 16-edge hole. Changing a parameter re-solves only: the selection analysis is cached (M15). A corner drag re-extracts and re-solves only when the target vertex changes.

## 4. Known limitations

- **Flow is a rotation of the fill's corners**, not drawn flow lines or a flow field. On a fully regular grid hole some rotations give the same topology.
- **Density inside a hole is rings.** The boundary (the surrounding density) is not split.
  - "Adaptive density" and "density bias" are not implemented.
  - Rings need an even boundary of 8+ edges without concave corners; otherwise the status bar says so.
- **No separate transition-zone or pole-placement controls.**
  - Transition: the existing offset (Alt Wheel) only.
  - Poles: placed by the solver's ranking.
- **Corner drag works within the corner's boundary only.** One corner moves at a time.
- **Scenes not tested here:** seams, sharp edges, creases and non-uniform object scale were not covered in the new Patch G test (earlier M15 / M16A tests cover parts of this). Mirror Y / Z were tested in B only.
- **Input was tested by injecting keymap actions** into the tool's handler, not with recorded mouse or wheel events.
- **Not done here:** manual, by-hand testing in the Blender UI. All checks are scripted runs in real Blender sessions.
