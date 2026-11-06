# Milestone 02: Test infrastructure and baseline

**Branch:** `m02/test-infrastructure`, based on `7e4e86b` (the unmodified RF 3.4.11 import).
**Machine-readable baseline:** [`tests/baseline/m02_baseline.json`](../../tests/baseline/m02_baseline.json)
**How to run and compare:** [`tests/README.md`](../../tests/README.md)

**Add-on code changed in this milestone: none.** `git diff 7e4e86b -- retopoflow/` is empty. All new files are under `tests/` and `docs/`, plus `.gitignore`.

## 1. Environment

| Item | Value |
|---|---|
| Blender | 5.2.3 LTS, `D:\SteamLibrary\steamapps\common\Blender\blender.exe` |
| Blender Python | 3.13.13 |
| GPU backend (background) | OpenGL, after `gpu.init()` |
| Host Python (U suite) | 3.13.14 |
| OS | Windows 11 (10.0.26200) |
| Other Blender versions | **None available.** 4.2 LTS through 5.1 are untested. |

## 2. What was built

| Component | Path | Purpose |
|---|---|---|
| Mesh integrity checker | `tests/meshcheck/integrity.py` | Pure Python with no bpy or numpy. Works inside and outside Blender. Reports counts, defects, islands, poles and signed volume, plus plain-language `problems()`. |
| Fixture generator | `tests/fixtures/generate.py` | 13 procedural, deterministic fixtures, each with documented expected properties. A CLI writes `tests/_out/fixtures.blend`. |
| Unit and static suite (U) | `tests/unit/` | 29 tests: the checker itself, compile checks, AST checks of RF3 defects, and the bpy-free RF modules (`UndoStack`, tool switching). |
| Blender background suite (B) | `tests/blender/` | 19 tests: fixtures, RF3 import and registration, RFSource and RFTarget on real bpy/bmesh. Also performance numbers. |
| Headless shim | `tests/blender/rf_headless.py` | Test-only: `gpu.init()` plus a Drawing stub that answers only `get_dpi_mult()`. Needed because of RF3-018. |
| Known-issue catalog | `tests/common/known_issues.py` | IDs RF3-001 to RF3-019. `@known_issue` gives XFAIL now and XPASS once the defect is fixed. |
| Orchestrator | `tests/run_all.py` | Runs U and B, writes one JSON file, and labels the B suite "not run" when Blender is missing. |
| Comparator | `tests/compare_results.py` | Shows status changes, fixture integrity changes and performance changes. Exits 1 on regression. |
| Manual checklist | `tests/manual/CHECKLIST.md` | 14 interactive (I) and 5 visual (V) checks. **Not run.** |

## 3. Test results (baseline run)

| Category | Tests | pass | xfail (known defect reproduced) | fail | error | xpass |
|---|---|---|---|---|---|---|
| U (unit/static, system Python) | 29 | 19 | 10 | 0 | 0 | 0 |
| B (Blender 5.2.3 background) | 19 | 13 | 6 | 0 | 0 | 0 |
| I (interactive viewport) | – | **not run** | | | | |
| V (manual visual) | – | **not run** | | | | |

The whole run, including performance measurement, took 262 s. Without performance measurement it takes about 25 s.

**Repeatability check:** a second, independent run compared against the baseline gave "no regressions": no status change and no fixture change. I also mutated a results file on purpose (one pass changed to fail, one xfail changed to xpass, one fixture count changed). The comparator flagged all three and exited 1.

### 3.1 Existing failures (known RF3 defects reproduced as XFAIL)

| ID | Category | Test | Observed failure |
|---|---|---|---|
| RF3-001 | B | `test_commit_preserves_shared_mesh_users` | **Committing a target whose mesh is shared deletes the other object.** The test reports "object 'shared_b' sharing mesh 'shared_a' was deleted by the commit". This is worse than the M00 audit said: the audit only expected the other object to lose its mesh. |
| RF3-003 | U, B | `test_no_classmethod_property_chaining`, `test_tool_icon_id_is_int` | `RFTool.icon_id` returns a bound method on Python 3.13. Two sites are affected (`rftool.py:238`, `options.py:1103`). |
| RF3-005 | B | `test_target_setup_does_not_add_modifiers` | `RFTarget.new` adds `Mirror (MIRROR)` and `Displace (DISPLACE)` modifiers to the user's object. |
| RF3-006 | B | `test_source_loading_does_not_validate_user_mesh` | `RFSource.new` changes the **source** mesh from 2 polygons to 1, because `Mesh.validate()` runs on user data. |
| RF3-009 | U | `test_blenderregister_fallback_import_resolves` | `blenderregister.py:1186` imports `.addon_common.common.utils`, which does not exist. |
| RF3-010 | U | `test_no_shadowed_methods_in_fsm` | `draw_rotate_post2d` is defined twice. |
| RF3-011 | U | `test_quick_restore_clears_return_tool` | `_rftool_return` is never cleared after a quick-switch restore. |
| RF3-012 | U | `test_sources_snap_helpers_reference_defined_names` | The undefined name `RFContext_Sources` is used at `rf_sources.py:93` and `:97`. |
| RF3-013 | U | `test_break_repeatable` | `AttributeError: can't set attribute`, from mutating a namedtuple. |
| RF3-014 | U | `test_tweak_move_uses_symmetry_mask` | `opt_mask_boundary` is assigned the symmetry option and is then overwritten. |
| RF3-015 | U | `test_strokes_extrude_t_implemented` | `extrude_t` only calls `alert_user`. |
| RF3-016 | U | `test_relax_2d_implemented` | `relax_2d()` is `pass`. |
| RF3-017 | B | `test_top_level_register_in_background` | The top-level `register()` does nothing in background mode. |
| RF3-018 | B | `test_options_import_without_shim` | A clean background import fails: `'NoneType' object has no attribute 'get_dpi_mult'`. Once that is worked around, a second failure appears: `SystemError: GPU functions … requires the gpu module to be initialized`. |
| RF3-019 | U | `test_all_relative_imports_resolve` | **New in M02:** `updater_ops.py:34` imports `.addon_updater`, which does not exist. The log prints "ERROR INITIALIZING UPDATER" on every import. The test also lists the RF3-009 import. |

Defects from M00/M01 that are **not covered by an automated test** yet, and why:

| ID | Defect | Why no automated test |
|---|---|---|
| RF3-002 | Source rescaling | Needs a 3D View context (`space_data`), which background mode does not have. It is manual check I-01. |
| RF3-004 | Emergency bail skips `end()` | Needs the modal operator running. It is manual check I-02. |
| RF3-007 | Thread-unsafe render gather | Needs the draw path. |
| RF3-008 | Undo memory | Measured as performance only (Section 5). Not pass/fail. |
| – | Push-and-snap creates a double undo step | Needs `RetopoFlow` context methods. |

### 3.2 Behaviors verified correct (pass)

- RFSource loading leaves all 12 valid fixtures untouched: geometry, transform, modifiers and ID properties are the same afterwards.
- RFSource raycasts on a translated, rotated and non-uniformly scaled sphere: all 26 rays hit, the normals face the ray origin, and every hit is within 1e-5 of the world-space surface.
- RFSource nearest-point on the curved cylinder: within 1e-5 of the surface.
- Contours core (`plane_intersection_crawl`) on the cylinder gives a closed ring of at least 32 points. Every point is at z = 0.3, and the radius is within the polygonal bounds.
- RFTarget setup keeps geometry. Commit writes edits to the object and the mesh stays clean (121 verts, 100 faces, no problems). The undo deep copy is independent of later edits.
- `blenderregister.register()` and `unregister()` (with the shim) register and remove all classes cleanly.
- Every add-on module imports with the shim.
- `UndoStack` undo and redo round-trip, max size and repeatable collapse all work.

## 4. Fixture integrity baseline

All 13 fixtures match their documented expectations: 0 mismatches. Generation is deterministic: the geometry fingerprint is identical between two builds.

| Fixture | V | E | F | tri/quad/ngon | Islands | Boundary edges | Poles (valence:count) | Signed volume | Problems reported |
|---|---|---|---|---|---|---|---|---|---|
| `quad_plane` | 121 | 220 | 100 | 0/100/0 | 1 (0 closed) | 40 | – | – | none |
| `dense_tri_surface` | 40401 | 120400 | 80000 | 80000/0/0 | 1 (0 closed) | 800 | – (regular valence 6) | – | none |
| `cylinder` | 546 | 1120 | 576 | 64/512/0 | 1 (1 closed) | 0 | 32:2 | 1.5607 (= area of a 32-gon × 2) | none |
| `curved_cylinder` | 794 | 1608 | 816 | 48/768/0 | 1 (1 closed) | 0 | 24:2 | 0.8778 | none |
| `sphere` | 482 | 992 | 512 | 64/448/0 | 1 (1 closed) | 0 | 32:2 | 4.1219 | none |
| `thin_curved_surface` | 1722 | 3440 | 1720 | 0/1720/0 | 1 (1 closed) | 0 | 3:8 | 0.0126 | none |
| `mesh_with_poles` | 229 | 447 | 221 | 0/221/0 | 2 (1 closed) | 10 | 3:8, 5:1 | 4.0512 | none |
| `open_boundary` | 288 | 544 | 256 | 0/256/0 | 1 (0 closed) | 64 | – | – | none |
| `non_manifold` | 30 | 44 | 17 | 0/17/0 | 3 (0 closed) | 19 | – | – | 1 non-manifold edge; 1 wire edge; 1 loose vertex |
| `disconnected_islands` | 24 | 36 | 18 | 0/18/0 | 3 (3 closed) | 0 | 3:24 | 24.0 | none |
| `hard_surface` (24 sharp edges) | 16 | 28 | 14 | 0/14/0 | 1 (1 closed) | 0 | 3:8 | 6.9714 | none |
| `flipped_normals_partial` | 482 | 992 | 512 | 64/448/0 | 1 (1 closed) | 0 | 32:2 | 2.29 | 32 edges with inconsistent winding |
| `flipped_normals_all` | 482 | 992 | 512 | 64/448/0 | 1 (1 closed) | 0 | 32:2 | −4.1219 | normals point inward |

Notes:

- The `non_manifold`, `flipped_normals_partial` and `flipped_normals_all` fixtures are **meant** to have problems. The checker reports exactly the planted defects and nothing else.
- In Blender 5.2.3, five fixtures (`sphere`, `thin_curved_surface`, `hard_surface`, `flipped_normals_*`) came out with the **same vertices but a different face order** in two builds within one session. I did not investigate which bmesh operator causes this. The fingerprint is therefore independent of face order, while vertex order and winding still count. Floats are compared with a 1e-7 relative tolerance, because summation order changes.

## 5. Performance baseline (this machine only; informational)

**Source loading:** RF3 `RFSource.new` compared with Blender's own `BVHTree.FromObject` as a reference. 1000 rays per raycast measurement.

| Mesh | Faces | `RFSource.new` | RF BVH rebuild | Blender BVH reference | 1000 raycasts | RSS after load |
|---|---|---|---|---|---|---|
| UV sphere | 8,192 | 0.047 s | 0.003 s | 0.021 s | 0.026 s | ~0 MB |
| UV sphere | 131,072 | 0.73 to 1.01 s | 0.07 s | 0.29 to 0.39 s | 0.03 s | +131 MB |
| UV sphere | 524,288 | 3.4 to 3.8 s | 0.34 s | 1.5 to 1.6 s | 0.04 s | +491 MB |

**Target (19,881-face quad grid):**

| Measurement | Value |
|---|---|
| `RFTarget.new` | 0.15 s |
| Undo snapshot (`deepcopy`) | 0.06 to 0.09 s |
| Memory per undo snapshot | **about 14 to 15 MB**. At the default depth of 100, that is about 1.4 GB for one 20k-face target. |
| Commit (`clean` → `_clean_mesh`) | 0.13 s per change |

**Checker cost:** `check_mesh` takes 2.3 s on the 80k-triangle fixture.

Observations:

- RF3 source loading takes about 2.3× as long as Blender's BVH build, and memory grows by about 0.94 KB per face.
- Raycast cost is flat, so loading is the bottleneck.
- Timing noise between runs reached about 35% on the 131k mesh. The comparator's default 25% performance tolerance can therefore flag noise; treat performance diffs as hints, not regressions.

## 6. Known tool failures (not automatable yet)

Tool-level behavior (PolyPen, PolyStrips, Strokes, Contours, Patches, Tweak, Relax, Knife, Loops) runs inside the modal RF context and needs a 3D View, so it is **not** covered by the B suite. The known tool defects found by code reading are tracked as XFAIL static tests: RF3-014, RF3-015 and RF3-016. They are also in the manual checklist, items I-03 to I-14. Automating tool behavior requires the headless core extraction planned for M04.

## 7. Limitations of this baseline

- Only Blender 5.2.3 was tested. A Blender 4.2 LTS binary is not installed.
- Interactive and visual checks (I and V) were **not performed** in this milestone.
- The B suite depends on the test shim for RF3-018. A test cannot tell whether drawing code paths work.
- The Vulkan backend was not tested. Background mode uses OpenGL.
- Performance numbers apply to this machine only and are noisy.

## Completion report

1. **Implemented:**
   - Git repository and baseline commit.
   - Mesh integrity checker.
   - 13 deterministic fixtures with expectations.
   - U suite (29 tests) and B suite (19 tests).
   - Known-issue framework (19 IDs).
   - Orchestrator, comparator and performance baseline.
   - Manual I/V checklist.
   - This report.
2. **Modified files:**
   - `.gitignore` (new, at the repository root).
   - New files under `tests/`.
   - `docs/milestones/BASELINE_M02.md`.
   - The M00 and M01 reports were moved into `docs/milestones/` in the baseline commit.
   - **No file under `retopoflow/` was changed.**
3. **Architectural decisions:**
   - The repository root contains the add-on folder `retopoflow/` (a valid package name), with tests kept outside the add-on.
   - A test-only headless shim, instead of changing the add-on.
   - Known defects are encoded as XFAIL tests, so a fix shows up as XPASS.
4. **Tests actually executed:**
   - U suite on host Python 3.13.14.
   - B suite in Blender 5.2.3 background mode, run three times in full plus a no-perf run.
   - The comparator on two independent runs, and on a deliberately mutated results file.
   - The fixture `.blend` export.
5. **Results:** U 19 pass / 10 xfail; B 13 pass / 6 xfail; 0 fail, 0 error, 0 xpass. Fixtures: 13/13 match expectations. Determinism holds. The comparison of two independent runs shows no regressions.
6. **Known limitations:** Section 7.
7. **Remaining bugs:** all RF3 defects listed in Section 3.1 remain unfixed, as this milestone intends. One defect is newly found: RF3-019. One defect is newly characterized: RF3-001 deletes other objects.
8. **Git commit:**
   - Baseline import `7e4e86b` on `main`.
   - The M02 work is on branch `m02/test-infrastructure` and is **not committed yet**.
9. **Status: COMPLETE.** All acceptance criteria are met:
   - Fixtures regenerate deterministically.
   - Validation output is readable.
   - Failures are documented.
   - The baseline is comparable.
   - U, B, I and V are kept apart, and I/V are explicitly marked as not run.
