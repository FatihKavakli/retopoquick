# Milestone 21: UI and User Experience Modernization

Branch `milestone-21-ui-ux-modernization` (created from the M20 commit, which is not merged yet).

## 1. Audit

### How the UI is built

| Part | Implementation |
|---|---|
| In-session UI | The RF3 HTML/CSS engine (`addon_common/common/ui_core*`). Main window with the tool buttons, a tiny window, the Options window, dialogs, the pie menu (`retopoflow/html/*.html`). |
| Tool panels | One HTML file per tool (`rftool_*/<tool>_options.html`), added to the Options window. With "tools autohide", only the active tool's panel is shown. |
| Settings | `options[...]` (`config/options.py`), persisted to `RetopoFlow_options.json` with a write delay. These are the add-on's preferences. There is no Blender `AddonPreferences` class. |
| Keys | `config/keymaps.py`, edited in the in-session keymap editor (`rf/rf_keymapsystem.py`). |
| Status bar / header | Status bar: one static line per tool (`RFTool.statusbar`), written on tool switch. Header: `RetopoFlow`. |
| Blender side | Header popover (start / continue, help, advanced). Edit-mesh menu `RetopoFlow` (M18 helpers). Topology Health sidebar panel (M20). |

### Findings

The audit is automated (`tests/common/ui_audit.py`; run with `python -B -m tests.common.ui_audit`).

| Found | Where | Status |
|---|---|---|
| 10 controls without a tooltip | Options > Symmetry (2 sliders), quit dialog (2 buttons, 1 checkbox), Contours method / placement radios (5) | The Contours radios already had their title on the label; the audit now accepts that. The others got tooltips, or were removed as duplicates. |
| Duplicated controls (same option twice) | Symmetry: number field + range slider (×2); Target Mesh Drawing and Pinning / Seams: "show pinned", "show seam"; Select tool panel and Options > Selection: Block Occluded / Backface | Removed the second copy: the sliders; the drawing copies, so pinning stays next to its Show switch; the Select panel copy. The quit dialog's "Confirm quit on Tab" is kept on purpose (a "don't ask again" box). |
| Status bar: `Key:: Remove` (double colon) | Select tool | Fixed. |
| Status bar: static per tool | every tool | Now contextual (section 2). |
| Bound actions missing from the keymap editor | `toggle full area`, `merge` (commented out), Select tool box select (3) | Added to the editor. |
| Keymap conflicts | same key for several actions | All are contextual (never active at the same time). They are listed in the audit with a reason, and any new conflict fails the test. |
| Options panels appended twice at startup | `rf_ui.setup_options` | Harmless (append deduplicates) but redundant; removed. |
| Generic error messages | rip (6), delete / dissolve / collapse / merge, "Something unexpected happened" (Contours, Loops), the unhandled-exception alert | Rewritten (section 2). |
| Start-operator tooltips | header popover tool buttons (icon only): "A suite of retopology tools…" | Now: the tool, what it does, and its in-session keys from the current keymap. |
| M20 cleanup not in the RetopoFlow menu | edit-mesh menu | Added: Analyze Topology, Repair Topology submenu (opens the preview dialog). |
| Topology Health panel shown during a session | its buttons cannot run then | Now hidden while a session runs (panel poll). |
| Icons | 10 tool icons | All present, all 64×64, no wrong references. Unchanged. |
| Option references | all panels | No dead or misspelled `options[...]`. |

## 2. Implemented

| Area | Change |
|---|---|
| **Status bar** | New `rf/rf_statusbar.py` (`RetopoFlow_StatusBar` mixin), one resolver for the whole session: curve handle under the mouse > widget state (stroke, box select, cut line, brush sizing) > tool state (moving, sliding, rotating, brushing, insert preview) > the tool's idle text. The idle text adds "Alt C: Show / Hide curve handles" in the curve handle tools. Keys come from the current keymap. The text is written only when it changes; RF's own rotate / scale texts are left alone. Tools add their own states through `statusbar_states`: PolyPen insert preview (shows the insert mode), Tweak / Relax brushing, Contours plane / screen rotation. |
| **Header** | `RetopoFlow: <tool>`, or `RetopoFlow: A → B (quick switch)`. |
| **Tool panels** | Tweak: Masking (boundary, symmetry, occluded, selected) is a collapsible section. Brush type, transform and surface stay visible. The other panels were already grouped (collapsible Method / Placement, Algorithm, Brush presets) and were left as they are. |
| **Settings** | Duplicates removed (see the audit). Nothing renamed; no option keys changed, so saved settings stay compatible. |
| **Tooltips** | All controls have one (enforced by a test). The new and changed tooltips say what the control does and when it matters. |
| **Shortcuts** | No default changed. Discoverability: start-operator tooltips, keymap editor completeness, status bar per state. |
| **Menus** | Delete pie, tool pie and the PolyPen insert-mode pie are unchanged (they were already logical; the test checks the tool pie lists every tool once). The RetopoFlow edit-mesh menu gets the cleanup entries. |
| **Messages** | Rip, delete / dissolve / collapse / merge, and the Contours / Loops split failures now say what happened, that nothing changed (the action was undone) and what to try. The unexpected-error alert now explains that the action was rolled back, the tool reset and an emergency save made. The trace is under the collapsible *Technical details*, never in the message. |
| **Preferences / persistence** | Audited, no change needed. `options[...]` values are global (not per tool), so tool switches never reset them. Writes go to the options file and are read back at start. The run_all harness isolates them for tests. |
| **Context** | Topology Health panel poll. The other Blender panels and operators already poll on mode / session (M18 / M20). |

## 3. Architecture

- `rf/rf_statusbar.py` imports only `config.options`, enforced by `test_statusbar_dependencies`. It is called once per event at the top of `modal_main`; tool switches force it; the curve handle drag calls it on enter.
- `RFTool.statusbar_states` (optional dict: state → text or `fn(tool)`) sits next to the existing `RFTool.statusbar`.
- `tests/common/ui_audit.py` is a static audit with no Blender. It covers HTML controls, option references, duplicates, status bar texts, keymap conflicts, keymap editor completeness and icons.

## 4. Performance

- Status bar check per event: 34.7 µs average when nothing changed (G, real session; budget 50 µs). A forced rewrite takes 246 µs and only happens on a tool switch. No redraw is triggered.
- No geometry, analysis or GPU work was added to any UI path.

## 5. Tests

| Suite | Result | Covers |
|---|---|---|
| U `tests/unit/test_ui_static.py` | 8, all pass | tooltips, option references, duplicates, status bar texts, keymap conflicts, keymap editor, icons, non-vacuous audit |
| U `test_architecture.test_statusbar_dependencies` | pass | |
| G `tests/gui/gui_ui_ux.py` | 20, all pass (real sessions) | status text per tool / quick switch / tool, widget and curve handle states / no stale text / cost; header; settings across tool switches, file write + read, new session; Tweak masking section; panels built once; auto-hide; rip message; tool pie; start-operator tooltips; RetopoFlow menu; Topology Health poll |

**Full run** (`python -B tests/run_all.py --gui --save-baseline m21_baseline`, Blender 5.2.3):

| Category | M20 baseline | M21 baseline |
|---|---|---|
| U | 100 pass, 3 xfail | 109 pass, 3 xfail (+8 UI static, +1 architecture) |
| B | 392 pass, 1 xfail | 392 pass, 1 xfail |
| G | 345 pass, 3 fail | 364 pass, 4 fail (+20 UI / UX) |

- 3 G failures are the known M16A visibility-accel rebuild budget checks.
- The 4th: `[Edge] mirror Y on` took 470 ms against a 400 ms budget. Every redraw in that run was about 1.7× slower (56 ms against 32 ms in M20). Run on its own twice it takes 236 and 242 ms. This is machine load in the long run, not an M21 cost (M21 adds no work to a mirror change), but the baseline records it as a failure.
- First full-run attempt: the Patches G script's RetopoFlow session did not finish loading within 180 s (no error logged; log kept). Run on its own, then in the second full run, it passed every scenario (85/85). The cause of the one-off stall is not known.
- `compare_results m20 -> m21`: only the one timing failure above.

## 6. Known limitations

- **State texts are checked by setting the tool / widget FSM state directly** in a real session, not by recorded mouse input. The resolver, the keys and the writes are real.
- **Not every tool state has its own text.** States without one (Loops selection, Patches internal states, Knife) show the tool's idle text, which is correct but not specific.
- **No Blender AddonPreferences panel.** RF's preferences are the in-session Options window, persisted in `RetopoFlow_options.json`. Adding a second place would duplicate them. Its sections (General, Viewport Display, Selection, Target Visibility, Snapping, Sources, Target Cleaning, Pinning / Seams, Symmetry) were not regrouped.
- **Viewport feedback** (selection, preview, snapping, symmetry, handles, brush colors) was not changed. It was reviewed only for the status bar and header.
- **Tooltips:** every control has one, but only the missing and the duplicated ones were rewritten, not all of them.
- **The pie menus** were checked, not redesigned.
