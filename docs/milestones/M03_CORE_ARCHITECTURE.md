# Milestone 03: Core architecture modernization

**Branch:** `m03/core-architecture`, based on `m02/test-infrastructure` (`2af2e84`).
**Architecture reference:** [docs/architecture/ARCHITECTURE.md](../architecture/ARCHITECTURE.md). It covers ownership, rules, decisions D1 to D9, and remaining debt.

## Scope decision

The audit showed that the existing layering already mostly holds. So this milestone does **not** reorganize packages, rewrite tools, or add a manager class. Changes were made only where M00 and M02 found real defects in core responsibilities:

| Need | Evidence | Change |
|---|---|---|
| Mesh I/O ownership | RF3-001 (commit deletes objects sharing the mesh), RF3-006 (`validate()` on user meshes) | New `rfmesh/mesh_io.py`. `RFMesh.__setup__` and `RFTarget._clean_mesh` now delegate to it. |
| Modifier lifecycle | RF3-005 (Mirror and hidden Displace modifiers added to every target) | Mirror is created on demand inside `ModifierWrapper_Mirror`. Displace is no longer created. |
| Registration reliability | RF3-003 (Python 3.13 icon ids), RF3-009 (broken fallback panel import), RF3-012 (undefined name) | `classproperty` descriptor, a corrected import path, and a corrected class name. |
| Headless importability (needed for tests and future native tools) | RF3-018 | GPU info is queried only outside background mode. `UI_Document` tolerates a missing `Drawing`. |
| Explicit, enforced dependency rules | Import graph analysis: 139 modules, 932 edges, 1 cycle | `tests/common/import_graph.py` and `tests/unit/test_architecture.py` (8 rules). |

## Implemented features

1. `retopoflow/retopoflow/rfmesh/mesh_io.py`
   - `bmesh_from_object(obj, deform, repair)`: never mutates the object. Invalid data is repaired on a temporary copy, and the copy is always removed.
   - `write_bmesh_to_object(bme, obj)`: writes in place. Datablock identity, name and users are preserved.
2. `RFMesh.__setup__` no longer runs `Mesh.validate()` on user data. When a BMesh is provided (the undo deep copy), no I/O happens at all.
3. `RFTarget._clean_mesh` commits in place.
4. `ModifierWrapper_Mirror.get_or_defer()`:
   - Creates no modifier until an axis is enabled, or until clip is turned on.
   - Re-binds to an existing Mirror modifier. This is what lets undo snapshots taken before symmetry existed turn the axis off again.
5. `RFTarget.setup_displace` creates no modifier. `_clean_displace` is guarded.
6. `classproperty` in `addon_common/common/decorators.py`, used by `RFTool.icon_id` and `SessionOptions.data`.
7. Fixes:
   - `blenderregister.py` fallback import (`..addon_common`).
   - `rf_sources.py` `RFContext_Sources` renamed to `RetopoFlow_Sources`.
   - `config/options.py` uses `_query_gpu_info()`.
   - `ui_document.py` initializes the UI scale safely.
8. Tests:
   - 8 architecture rules (U).
   - 9 mesh I/O and deferred-mirror tests (B).
   - A double register/unregister round trip (B).
   - Integer icons on all 10 tool start operators (B).
   - A headless import of all modules with no shim (B).
9. Documentation: `ARCHITECTURE.md`, this report, an updated `tests/README.md`, and the `tests/baseline/m03_baseline.json` baseline.

## Modified files

**Add-on** (8 changed, 1 new; diff of about 110 lines):

- `retopoflow/addon_common/common/blender.py`
- `retopoflow/addon_common/common/decorators.py`
- `retopoflow/addon_common/common/ui_document.py`
- `retopoflow/config/options.py`
- `retopoflow/retopoflow/blenderregister.py`
- `retopoflow/retopoflow/rf/rf_sources.py`
- `retopoflow/retopoflow/rfmesh/rfmesh.py`
- `retopoflow/retopoflow/rftool.py`
- **New:** `retopoflow/retopoflow/rfmesh/mesh_io.py`

**Tests and docs:**

- Changed: `tests/blender/rf_headless.py` (shim removed), `tests/blender/test_rf_load.py`, `tests/blender/test_rf_mesh_layer.py`, `tests/common/known_issues.py`, `tests/unit/test_rf_static.py`, `tests/README.md`
- New: `tests/blender/test_mesh_io.py`, `tests/common/import_graph.py`, `tests/unit/test_architecture.py`, `tests/baseline/m03_baseline.json`, `docs/architecture/ARCHITECTURE.md`, this file

**Preserved:**

- All operator identifiers (`cgcookie.retopoflow*`)
- All class names
- Tool order and options
- The RF3 modal UI

## Tests actually executed

- **U suite** (host Python 3.13.14): 37 tests.
- **B suite** (Blender 5.2.3 LTS, background mode): 29 tests. The full run included performance measurement.
- **Comparison** against `m02_baseline.json`, using `tests/compare_results.py`.
- **Mutation check of the architecture tests:** I injected 4 fake dependency violations, and all 5 affected rules failed as expected.
- **Headless import** of all 138 add-on modules with no shim: all imported.
- **Line-ending check:** the add-on diff contains only real changes.

## Test results

| Category | pass | xfail | fail | error | xpass |
|---|---|---|---|---|---|
| U | 30 | 7 | 0 | 0 | 0 |
| B | 28 | 1 | 0 | 0 | 0 |

Comparison with the M02 baseline gives **no regressions**:

- **Status changes:** 8 tests moved from xfail to pass. These are the 7 defects fixed here; RF3-003 has two tests.
- **Fixture integrity:** unchanged.
- **Tests added and removed:** 19 tests added. 1 test was renamed, from `..._with_shim` to `..._headless`.

**Performance** (same machine; informational):

| Measurement | M02 | M03 | Change |
|---|---|---|---|
| `RFSource.new`, 131k faces | 1.01 s | 0.54 s | −46% |
| `RFSource.new`, 524k faces | 3.57 s | 2.44 s | −31% |
| `RFTarget.new`, 20k faces | 0.147 s | 0.103 s | −30% |
| Undo snapshot (`deepcopy`), 20k faces | 0.086 s | 0.026 s | −70% |
| Commit, 20k faces | 0.130 s | 0.116 s | about the same |
| Memory per undo snapshot | ~14 MB | ~17 MB | within noise; unchanged by design (debt RF3-008) |

The speed-ups come from no longer validating or copying the user's mesh on every load and every undo snapshot.

### Pre-existing failures still present (accounted for)

| ID | Defect | Status |
|---|---|---|
| RF3-010 | Rotate visualization shadowed by a duplicate method | xfail |
| RF3-011 | Quick-switch return tool never cleared | xfail |
| RF3-013 | `break_repeatable` mutates a namedtuple | xfail |
| RF3-014 | Tweak symmetry mask overwritten | xfail |
| RF3-015 | Strokes T-extrude stub | xfail |
| RF3-016 | Relax 2D stub | xfail |
| RF3-017 | Background registration skipped | xfail, kept by design (D8) |
| RF3-019 | Dead updater module with a broken import | xfail |
| RF3-002, 004, 007, 008 | Not automatable headless, or not addressed in this milestone | See ARCHITECTURE.md §5 |

These defects are tool behavior or debt outside core responsibilities, so they were left for the tool milestones.

## Behavior changes visible to users (intentional)

- Starting RetopoFlow no longer adds a Mirror modifier unless symmetry is turned on. It never adds a Displace modifier.
- Targets that already have these modifiers keep them unchanged.
- A target whose mesh is shared with other objects no longer deletes those objects on edit. They show the edited geometry, as with any shared mesh in Blender.
- Invalid source meshes are no longer silently "repaired" in the user's file. RF works on a repaired copy.
- An invalid *target* still ends up repaired once RF commits an edit, because RF writes its working copy.

## Known limitations

- **No interactive test.** I did not start a live modal RetopoFlow session with these changes. The installed extension in the user's Blender is a separate, unmodified copy. In-place commit, deferred Mirror and undo re-binding are verified only through the RF mesh layer in background mode.
- Only Blender 5.2.3 was tested. 4.2 LTS is not available on this machine.
- `config/options.py` still imports UI modules. They are import-safe now, but the dependency direction is not inverted (debt).

## Remaining bugs

See the table above. No new bugs were found in this milestone.

## Git

- Commits for this milestone: not created yet. They are pending user approval.
- Base: `2af2e84` (M02).

## Status: **COMPLETE**

Every acceptance criterion is met:

- **Ownership:** module ownership is documented, and the dependency rules are enforced by tests.
- **Import cycles:** no new cycles. The single existing cycle is confined to the UI engine and frozen by a test.
- **Registration:** register and unregister work twice in a row headless, and tool icons are valid ints.
- **Loading:** all tools and all 138 modules load.
- **Tests:** the baseline passes. Every remaining failure is a documented, pre-existing xfail.
- **Documentation:** each decision is recorded with its rationale (D1 to D9).

The one gap: the RF modal tools were not exercised interactively.
