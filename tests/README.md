# RetopoFlow test infrastructure

The add-on lives in `retopoflow/`. Tests live outside it in `tests/`, so they are never packaged.

## Test categories

| Code | What | Runs where | Automated |
|---|---|---|---|
| **U** | Unit and static tests: `tests/meshcheck`, AST checks of the add-on source, bpy-free RF modules | System Python 3.11+ | yes |
| **B** | Blender background tests: fixtures, RF3 import/registration, RFSource/RFTarget on real bpy/bmesh, plus performance numbers | `blender -b --factory-startup` | yes |
| **G** | GUI acceptance: the real RetopoFlow modal operator in a windowed Blender, scripted (enter, change settings, switch tools, cancel an operation, exit; repeated cycles) | `blender --factory-startup` with a window | yes, opt-in: `--gui` (a Blender window opens for about a minute) |
| **I** | Interactive viewport tests: modal tools, mouse and keyboard, drawing | Live Blender with a 3D View | **no**. See `manual/CHECKLIST.md` |
| **V** | Manual visual checks | A human looking at the viewport | **no**. See `manual/CHECKLIST.md` |

A B-test result is never reported as an I or V result. The B suite cannot open a 3D View.

## Running

```bash
python tests/run_all.py
```

```bash
python tests/run_all.py --blender "D:/SteamLibrary/steamapps/common/Blender/blender.exe"
```

```bash
python tests/run_all.py --no-perf
```

```bash
python tests/run_all.py --save-baseline m03_baseline
```

```bash
python tests/run_all.py --gui
```

```bash
python tests/gui/run_gui_acceptance.py
```

```bash
python tests/compare_results.py tests/baseline/m02_baseline.json tests/_out/results_latest.json
```

Run commands from the repository root.

HOTFIX 13A G scripts (also run by `run_all.py --gui`, one G test per setup / scenario):

```bash
blender --factory-startup --python tests/gui/gui_probe_picking.py -- --out tests/_out/picking_probe.json
```

```bash
blender --factory-startup --python tests/gui/gui_polystrips_hotfix.py -- --out tests/_out/gui_polystrips_hotfix.json
```

```bash
blender --factory-startup --python tests/gui/gui_strokes_hotfix.py -- --out tests/_out/gui_strokes_hotfix.json
```

Contours (M14), real tool, every method:

```bash
blender --factory-startup --python tests/gui/gui_contours.py -- --out tests/_out/gui_contours.json
```

Patches / Patch Solver / AutoFill (M15), real tool + standalone operator, with structural drawings:

```bash
blender --factory-startup --python tests/gui/gui_patches.py -- --out tests/_out/gui_patches.json
```

Tweak brush (M16), real tool: modes, masks, pins, occlusion, scaled / rotated target, mirror and dense-mesh timing (1k / 5k / 10k, per component). Drawings in `_out/tweak_visual/`. `RF_TW_PHASES=modes,masks,...` runs selected phases; `RF_TW_PROF=1` also prints a cProfile of the 10k Grab stroke:

```bash
blender --factory-startup --python tests/gui/gui_tweak.py -- --out tests/_out/gui_tweak.json
```

Relax engine (M17), real tool: distribution under the brush, Steps / RK4, frame rate, pressure, cancel / undo, masks, crease integrity, curved (sphere) source, occlusion, transform, mirror, dense-mesh timing. Drawings in `_out/relax_visual/`; `RF_RX_PHASES=basic,masks,...` runs selected phases. The B acceptance matrix (`test_relax_solver.py`) writes its before / after metrics to `_out/relax_metrics.json`:

```bash
blender --factory-startup --python tests/gui/gui_relax.py -- --out tests/_out/gui_relax.json
```

Mirror display profiling (informational, not pass/fail; prints ms per redraw for every mode):

```bash
blender --factory-startup --python tests/gui/gui_profile_mirror.py -- --out tests/_out/mirror_profile.json
```

- `--no-perf` skips the performance measurements, which take about 4 minutes. The tests themselves take about 25 s.
- Blender is located through `--blender`, the `RF_BLENDER` environment variable, or a list of common install paths. If none is found, the B suite is reported as **not run**, never as passed.
- Results go to `tests/_out/results_latest.json` and a timestamped copy. The Blender log is written to `tests/_out/blender_run.log`.
- Exit code 1 means a test failed, errored, or unexpectedly passed (XPASS).

To get every fixture in one `.blend` file for looking at in the viewport:

```bash
blender -b --factory-startup --python tests/fixtures/generate.py -- --save tests/_out/fixtures.blend
```

## Statuses

| Status | Meaning |
|---|---|
| `pass` | Correct behavior verified |
| `fail` / `error` | A regression or a broken test. Must be fixed. |
| `xfail` | Reproduces a **known RF3 defect** (`@known_issue('RF3-xxx')`). The test asserts the *correct* behavior. |
| `xpass` | A known defect no longer reproduces. Remove the decorator in the same change that fixes it. |
| `skip` | Not applicable in this environment |

Known defect IDs and descriptions are listed in `tests/common/known_issues.py`.

## Layout

```
tests/
  run_all.py              U + B orchestration -> one JSON results file
  compare_results.py      diff two results files (status changes, fixture integrity, perf)
  meshcheck/              pure-Python mesh integrity checker (MeshData -> MeshReport)
  fixtures/generate.py    13 deterministic procedural fixtures + documented expectations
  unit/                   U tests
  blender/                B tests, the background runner, bpy adapters, perf baseline,
                          rf_headless.py (test-only shim to import RF3 headless)
  common/                 known-issue catalog, result recording, paths
  manual/CHECKLIST.md     I/V checks (not automated)
  baseline/               committed baseline results for comparison
  _out/                   generated output (git-ignored)
```

## Mesh integrity report

`check_mesh()` reports the following counts and properties:

- **Counts:** verts, edges, faces, and tris, quads and n-gons.
- **Topology defects:** loose verts, wire edges, boundary edges, non-manifold edges (edges with more than 2 faces), inconsistent winding edges, duplicate verts (tolerance is 1e-6 × the bounding-box diagonal), degenerate faces, duplicate faces, out-of-range indices, and NaN or inf coordinates.
- **Structure:** islands, closed islands, poles (interior vertices with a valence other than 4), and the signed volume of closed islands (positive means the normals point outward).

`report.problems()` turns the defects into plain-language sentences. `report.summary_lines()` prints a short readable summary.

## Headless loading

Since M03, RF3-018 is fixed and the add-on imports in background mode as shipped. `tests/blender/rf_headless.py` only puts the repository root on `sys.path` and imports the add-on folder as the package `retopoflow`. In M02 a test-only shim, `gpu.init()` plus a Drawing stub, was still needed; that shim has been removed.

## Baselines

| File | Recorded on |
|---|---|
| `baseline/m02_baseline.json` | Unmodified RF 3.4.11 (commit `7e4e86b`) |
| `baseline/m03_baseline.json` | After the M03 architecture changes |
| `baseline/m04_baseline.json` | After M04 (Edit Mode session state); includes the 6 G cycles |
| `baseline/m05_baseline.json` | After M05 (shared mesh operations); 7 G cycles, including Blender undo/redo |
| `baseline/m06_baseline.json` | After M06 (source query engine); 8 G cycles, including the source filter |
| `baseline/m07_baseline.json` | After M07 (snapping); 9 G cycles, including CAD snapping. The dense perf spheres are now built with `fast_uv_sphere` (same topology), and the B suite takes about 35 s instead of 260 s. |
| `baseline/m08_baseline.json` | After M08 (selection); 10 G cycles, including selection across tool switches and loop / ring / path picking under the mouse. |
| `baseline/m09_baseline.json` | After M09 (viewport); 11 G cycles, including a session in a split 3D view with a second window, UI scale x2, shading modes and overlay expiry. |
| `baseline/m11_baseline.json` | After M10 (tool lifecycle) and M11 (PolyPen), recorded together; 17 G cycles, including every tool's operation exits, session guards, add-on disable and PolyPen's insert path. `RF_GUI_ONLY=a,b` runs selected G cycles during development. |
| `baseline/m12_baseline.json` | After M12 (PolyStrips); 18 G cycles, including PolyStrips strokes, sizing, count/width edits and boundary attachment in a live session. |
| `baseline/m13_baseline.json` | After M13 (Strokes); 19 G cycles, including Strokes edge/Equals/T strips, closed circles and spacing at other drawing distances and view orientations. |
| `baseline/hotfix13a_baseline.json` | After HOTFIX 13A; the 19 G cycles plus the G scripts below (picking probe, PolyStrips and Strokes scenarios), one G test per setup / scenario. |
| `baseline/m14_baseline.json` | After M14 (Contours); adds the Contours G scenarios (`gui_contours.py`) and the B method comparison (`test_contour_ops.py`, metrics in `_out/contours_methods.json`). |
| `baseline/m15_baseline.json` | After M15 (Patch Solver); adds `test_patch_solver.py` (acceptance matrix 01-20) and the Patches G scenarios (`gui_patches.py`, also drawings in `_out/patches_visual/`). |
| `baseline/regional_baseline.json` | After Regional Auto Retopo; adds `test_regional.py` and `gui_regional.py`. (`fixes_baseline.json`: after the critical tool fixes, adds `gui_tool_fixes.py`.) |
| `baseline/m21_baseline.json` | After M21 (UI / UX); adds `test_ui_static.py` (static audit of panels, options, keymaps, status bars, icons: `python -B -m tests.common.ui_audit`) and `gui_ui_ux.py`. |
| `baseline/m20_baseline.json` | After M20 (mesh cleanup / topology repair); adds `test_cleanup.py` and `gui_cleanup.py` (analyze, select, repairs through `bpy.ops`, undo / redo, scope, scale, preview, Topology Health panel). |
| `baseline/m19_baseline.json` | After M19 (shared curve handles); adds `test_curve_handles.py` and `gui_curve_handles.py`. |
| `baseline/m18_baseline.json` | After M18 (standalone operators); adds `test_helper_ops.py` and `gui_helper_operators.py` (operators through `bpy.ops`, undo / redo, poll, registration, inside RetopoFlow). |
| `baseline/m17_baseline.json` | After M17 (Relax); adds `test_relax_solver.py` (acceptance matrix with distribution / deviation metrics) and the Relax G scenarios (`gui_relax.py`). |
| `baseline/m16_baseline.json` | After M16 (Tweak); adds `test_tweak_brush.py` (brush core) and the Tweak G scenarios (`gui_tweak.py`, drawings in `_out/tweak_visual/`, dense-mesh timing in the `profile` section of `_out/gui_tweak.json`). |

Compare new work against the latest baseline.

## Architecture rules

`unit/test_architecture.py` enforces the dependency rules from `docs/architecture/ARCHITECTURE.md`. The import graph is built by `common/import_graph.py`.
