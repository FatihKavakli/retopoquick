# Milestone 04: Edit Mode session and state management

**Branch:** `m04/edit-mode-session`, based on `m03/core-architecture` (`a14281f`).
**Baseline:** `tests/baseline/m04_baseline.json`

## Inspection findings (existing system)

RF3 already had a capture/restore system: `StoreRestore` and `BlenderSettings` in `addon_common/common/blender.py`, wired in by CookieCutter. **It was extended, not replaced.** The inspection found these defects:

| # | Defect | Effect |
|---|---|---|
| 1 | `restore_all` stopped at the first failing key | One deleted object or closed area left every later setting unrestored |
| 2 | `discard` and `remove` called methods a dict does not have | Crashed when used |
| 3 | Viewport settings were read and written in *whatever* 3D View was current | Settings could be restored into a different area than the session's |
| 4 | Object visibility restore hid every object not in the stored name list | Objects created during the session were hidden on exit |
| 5 | Object selection restore called `select_set()` on objects outside the view layer | Raises, and aborted the restore in files with several scenes |
| 6 | Restoring the active object also selected it | Selection not exact |
| 7 | `viewaa_simplify()` wrote **Preferences > Viewport > Anti-Aliasing** | Violates "do not overwrite user preferences". It could be saved if Blender auto-saved prefs or crashed. |
| 8 | The rotate-object helper toggled the `use_enter_edit_mode` preference without `try/finally` | Preference left changed on error |
| 9 | Emergency bail skipped `end()` (RF3-004), and a failed start returned without any teardown | Target left hidden, objects scaled, settings changed, `CookieCutter.is_running` stuck `True` (RF menu buttons gone until restart) |
| 10 | `_cc_ui_end` aborted on its first error | Remaining draw handlers left registered |
| 11 | No `Operator.cancel()` | Nothing restored when Blender removed the modal handler (window closed, file loaded) |
| 12 | Normalization restore used averaged scale ratios and scaled children of scaled parents twice (RF3-002) | Non-uniform and parented objects not restored exactly |
| 13 | The "original" view location was stored as a live reference to the 3D View's vector | The view was not restored when the session ended before the first view update. **Found by the G test.** |
| 14 | The modal only progressed on window events | Start-up stalled until the mouse moved. **Found by the G test.** |
| 15 | Teardown of an instance that never set up its UI restored the *previous* session's stored state | Class-level storage reused. **Found by the G test.** |
| 16 | `quadview_toggle` passed a context dict as the operator's first argument | That form was removed in Blender 4.0 |
| 17 | `select_rftool` had a typo, so the quick-switch return tool was never cleared (RF3-011) | Stale "A → B" status text |
| 18 | Mark/unmark wrote ID properties to library-linked objects | Not allowed for linked data |

## Implemented features

1. **State captured at session start, restored on every exit.** The new states listed in the milestone are added as bindings:

   | Binding | Contents |
   |---|---|
   | `mesh select mode` | Mesh selection mode |
   | `snapping` | 16 tool-settings attributes, version-filtered with `hasattr` |
   | `automerge` | Auto-merge and threshold |
   | `retopology overlay` | Retopology overlay and offset |
   | `fade inactive` | Inactive geometry fading |
   | `mesh overlays` | 12 mesh-display overlay flags |
   | `edit object display` | Wire, all edges, in front, `hide_viewport`, `hide_render` |
   | `edit tool` | Active Edit Mode tool of the session's workspace |

   These come on top of RF3's existing bindings: objects, active object, scene scale, panels, shading, quadview, overlays, gizmo and clip distances.
2. **Session binding.** The 3D View is bound by area pointer; the window, workspace and edited object are bound at start. If they disappear, restoring the keys that depend on them is **skipped and reported**, never redirected elsewhere.
3. **Apply and restore only when necessary.** Values equal to the stored ones are not rewritten. `_same_state` compares JSON-round-tripped values with float tolerance.
4. **Failure isolation.**
   - `restore_all` returns `{restored, unchanged, failed}`.
   - `_cc_blenderui_end`, `_cc_ui_end`, `blender_ui_reset` and `RetopoFlow.end` run each step independently (`run_isolated`).
   - Edit Mode-only keys (the active tool) are restored after switching back to Edit Mode.
5. **All exit paths covered:**
   - commit
   - cancel
   - emergency bail (now runs `end()`)
   - exception during start-up (`cancel()` teardown)
   - Blender-initiated cancel (`Operator.cancel`)

   Teardown only undoes what that instance set up, and it stops the event timer.
6. **No user preference changes.** `viewaa_simplify` is now a no-op, and its binding is removed. The temporary `use_enter_edit_mode` toggle is wrapped in `try/finally`.
7. **Exact transforms.** Normalization stores the original world matrices (also in session data, for crash recovery) and restores them parent-first. Only top-level objects are scaled. The view location is stored as a copy.
8. **Tool switching:**
   - RF3-011 is fixed.
   - The session survives switching through all 10 tools and a quick switch and restore.
9. **Robustness:**
   - Linked objects are skipped when marking.
   - The quadview toggle uses `temp_override`.
   - The modal is kicked at `invoke`.
10. **Tests:**
    - `tests/blender/test_session_state.py` (11 B tests).
    - A new **G** category: `tests/gui/gui_session_cycles.py` and `run_gui_acceptance.py`, plus `run_all.py --gui`.

## Modified files

**Add-on (13 files, +538/−114):**

- `addon_common/common/blender.py`
- `addon_common/common/utils.py`
- `addon_common/cookiecutter/cookiecutter.py`
- `addon_common/cookiecutter/cookiecutter_blender.py`
- `addon_common/cookiecutter/cookiecutter_modal.py`
- `addon_common/cookiecutter/cookiecutter_ui.py`
- `config/options.py`
- `retopoflow/retopoflow.py`
- `retopoflow/rf/rf_blender_objects.py`
- `retopoflow/rf/rf_blender_save.py`
- `retopoflow/rf/rf_normalize.py`
- `retopoflow/rf/rf_tools.py`
- `retopoflow/rf/rf_ui.py`

**Tests and docs:**

- New: `tests/blender/test_session_state.py`, `tests/gui/*`, `tests/baseline/m04_baseline.json`, this report
- Changed: `tests/run_all.py`, `tests/common/known_issues.py`, `tests/unit/test_rf_static.py`, `tests/README.md`, `tests/manual/CHECKLIST.md`, `docs/architecture/ARCHITECTURE.md`

Operator identifiers, tools and the RF3 UI are unchanged.

## Architectural decisions

- **Extend StoreRestore** instead of adding a parallel "session manager". It already covered most RF3 state and has crash-recovery persistence.
- **Restore identity by binding, not by "current" context.** Area by pointer; workspace and object by name.
- **Navigation during the session is kept.** If the user orbits or zooms while in RF, the view stays there, unscaled, on exit. That is existing RF3 behavior and normal for Blender modal tools. If the session ends before any navigation, the original view is restored.
- **`RetopoFlow_log.txt`** (RF's error report text block) is still created when an exception occurs. It is intentional diagnostics, not a setting. The G test checks every other datablock.
- **Mesh component color and size are not changed.** They are theme settings, which are user preferences (requirement 8). RF3 draws its own target anyway.
- **Vertex creases for pinning: not applicable.** RF3 pins with an int layer; creases come with the native tools.

## Tests actually executed

| Suite | Result |
|---|---|
| U (Python 3.13.14) | 31 pass, 6 xfail |
| B (Blender 5.2.3, background) | 39 pass, 1 xfail. Includes 11 new session-state tests. |
| **G (Blender 5.2.3 with a window, real RF modal in a real 3D View)** | **6/6 cycles pass, in two consecutive runs** |
| Comparison with `m03_baseline.json` | No regressions. RF3-011 test: xfail → pass. |

**Performance:** the first run showed broad slowdowns, including in code M04 does not touch (Blender's own BVH, pure-Python checks). A second run and a direct benchmark of M03 vs M04 code on the same machine showed this was noise. `RFTarget.new`: 0.098 s → 0.089 s. Undo copy: 0.030 s → 0.027 s.

**G test (acceptance test of the milestone).** A real windowed Blender runs 6 cycles:

| Cycle | Exit path |
|---|---|
| 0 | commit |
| 1 | cancel |
| 2 | emergency bail |
| 3 | commit |
| 4 | exception injected during loading |
| 5 | cancel |

Each loaded cycle does the following:

- Enters RF.
- Changes about 30 Blender settings during the session: select mode, snapping, auto-merge, retopology and fade overlays, mesh overlays, shading, overlays, clip, target display, scene scale.
- Switches through all 10 tools.
- Quick-switches and restores.
- Cancels an operation: undo push, delete a vertex, undo cancel (121 → 121 verts).
- Exits.

After each cycle the complete state is compared with the snapshot taken before the first cycle. The comparison covers the settings above plus object matrices, visibility, objects, meshes, texts, target modifiers and ID properties, preferences, the active Edit Mode tool (`builtin.knife`), workspace, panel regions and the view.

**Every cycle: zero differences, 6 draw handlers added and 6 removed, the operator ended, `is_running=False`.** Before the fixes, the same test exposed defects 13, 14 and 15.

**Not executed:**

- Manual interactive use with real mouse and keyboard.
- Blender 4.2 to 5.1 (not installed).
- The Vulkan backend.
- Closing the session's window or loading a file during a session. `Operator.cancel()` handles this, but the path is untested.

## Known limitations

- Area-closed and object-deleted handling are tested in background mode by simulation. The real UI action of closing an area during a session is not automated.
- The G test drives RF by calling its methods (`select_rftool`, `undo_cancel`, `done`) from timers, not through simulated mouse and keyboard events.
- Requirement 2 ("apply only when necessary") applies to restoring. RF3 itself still applies its viewport preset (shading, panels, gizmo) on every start, as before.

## Remaining bugs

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

The acceptance test (enter, change settings, switch tools, cancel a tool, exit, repeated cycles, original settings restored) runs automatically against the real modal operator and passes. The limits are listed above.
