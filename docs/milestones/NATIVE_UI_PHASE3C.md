# Native UI, Phase 3c: Removing the Session

Branch `claude/changes` (from `main` after phase 3b).

Decided with the user:
- The session goes completely: its modal operator, its own undo stack, and the CookieCutter / HTML interface engine.
- The help system and the welcome message are not kept.
- What only the session had is moved to the native tools or left to Blender:

| Session feature | Phase 3c |
|---|---|
| Pin / Unpin / Unpin All (P, Alt P, Shift Alt P) | native (step 1) |
| Smooth Edge Flow (Shift S) | native (step 1) |
| Symmetry display on the sources (Plane / Edge / Face) | native (step 1) |
| Contextual status bar texts | native (step 1) |
| Auto Save / unsaved file check | native, a status bar warning (step 1) |
| Keymap editor window | Properties > RetopoQuick > Keymap (step 1) |
| Mark / clear seam | Blender's own (Ctrl E > Mark Seam: the same edge seam data) |
| Delete, merge, hide / reveal | Blender's own (X, M, H) |
| Drag on empty space to select, rotate / scale selected, rip, quick tool switch | Blender's own (box select, R / S, V, the toolbar) |
| Help system, welcome message | dropped |

## Step 1: what only the session had, natively

- **Pin / Unpin / Unpin All, Smooth Edge Flow:** `retopoquick.native_action`, one Blender undo step each.
  - Keys: P / Alt P / Shift Alt P / Shift S with a RetopoQuick tool active, the session's keys. P and Shift S cover Blender's Separate and Snap pie while a RetopoQuick tool is active, as the session did.
  - Buttons: Properties > RetopoQuick > Active Tool > Selection.
  - Pinning makes the `pin` attribute only then: the layer is added before the vertices are set, since adding it invalidates element references.
- **Symmetry display:** the session's mirror display on the sources (Plane / Edge / Face; Properties > Symmetry > Display) is drawn by the native tools' draw handler. The context is rebuilt when a Mirror modifier is added or its axes change.
- **Status bar:** the session's contextual status bar (tool, widget, curve handle and Smart Fill texts, with the user's keys) is written by the native tools. A warning shown there (an error, the save warning) is kept until it times out; then the hint is written again.
- **Save warning:** the first time a native tool is used in a file, the status bar says so if Blender's Auto Save is off or the file was never saved. It follows the existing options "check auto save" and "check unsaved". Blender's own auto save runs as usual: there is no modal session blocking it any more.
- **Keymap:**
  - The tools' keymaps are made from the RetopoQuick keymap: the actions each tool uses (e.g. "increase count", "brush radius") with the user's keys from the keymap file. Keys Blender's keymaps do not know (e.g. PLUS) are skipped.
  - Properties > RetopoQuick > Keymap lists those actions as text fields with a reset button each, and Reset All. A change is saved to the keymap file, and the toolbar tools are re-registered with the new keymap at once.
- **Fix found by the tests:** an edit-mode target freed its BMesh on deletion. Blender gives one Python object per edit mesh (`bmesh.from_edit_mesh` returns the same one), so a rebuilt tool context received an invalidated BMesh ("BMesh data has been removed"). Edit-mode targets no longer free it.

### Tests (Blender 5.3.0)

| Suite | Result |
|---|---|
| G `gui_native_extras.py` (new) | 8 / 8: save warning, P / Alt P (pin, Sculpt leaves it), symmetry display, status bar hint, Keymap panel (a key added reaches the Build tool keymap; reset; unknown key refused) |
| G native tool suites (draw, build, trace, contour, patch, brush) and `gui_native_ui` | all pass |
| Smooth Edge Flow | wired (key, button); no test of its own |

**Step 1 full run:** U 116 pass / 3 xfail, B 412 pass / 1 xfail, G 566 pass / 4 fail. The 4 are the known machine-dependent budgets (status bar µs, 3 visibility accel rebuilds); nothing else failed.

## Step 2: the session and the HTML interface engine removed

- **Removed:**
  - The modal session: `retopoflow.py` and its mixins (`rf_ui`, `rf_ui_alert`, `rf_fsm`, `rf_drawing`, `rf_lifecycle`, `rf_normalize`, `rf_blender_save`, `rf_keymapsystem`, `rf_helpsystem`, `rf_piemenu`, `rf_updatersystem`, `rf_grease`, `rf_instrument`).
  - The help / keymap / updater systems that ran inside it.
  - The CookieCutter modal framework (`cookiecutter.py` and its action, debug, FSM, modal and UI parts).
  - The HTML / CSS UI engine (`ui_*.py`, `markdown.py`, `html_to_unicode.py`, `image_preloader.py`).
  - The session's HTML dialogs.
  - The in-add-on updater.
- **Kept:**
  - `cookiecutter_blender.py` and `cookiecutter_exceptions.py`, which the native context uses.
  - `options_dialog.html`, the source the Advanced panel is generated from.
- **Moved:**
  - `select_path` went from `rf_fsm` to `rf/rf_selection.py`.
  - The mirror display, symmetry drawing, overlay theme, patch preview and view version went from `rf_drawing` to `rf/rf_overlays.py`.
  - `substitute_keymaps` went from `rf_keymapsystem` to `rf_statusbar`.
- **Registration (`blenderregister.py`):**
  - It registers the native tools, AutoFill, Add > Mesh > RetopoQuick, the helper operators and the target / source properties.
  - Unregister stops the tool watcher and the draw handlers and frees the native tool context.
  - `CGCOOKIE_OT_retopoflow` no longer exists.
- **Panels:** they follow the toolbar tool only, with no session branches. The tool watcher frees the native context when a tool that is not RetopoQuick is chosen.
- **Fix found by the tests:** with real units (no session normalization), the fold check of the Sculpt / Relax region used absolute tolerances. It now uses relative tolerances (1e-5 of the average edge length).
- **Known Blender behavior:** in Edit Mode, Blender's undo covers the mesh only. Undo after Add Symmetry keeps the Mirror modifier, exactly as Blender's own Add Modifier does in Edit Mode (checked in the same Blender).

### Tests

- **The session-based G suites now drive the native tool context** through the harness `tests/gui/native_session.py`: `start` holds a context, `start_live` follows the context rebuilt after Blender undo.
  - Migrated: patches, tweak, relax, patch controls, regional, curve handles, tool fixes, PolyStrips / strokes hotfix, contours, picking probe, UI / UX, helper operators, input events, add mesh, native UI.
  - Session-only checks were taken out: session header, quick switch, rip, tool pie, normalize / restore, in-viewport windows.
- **Retired with the session** (they only tested it): `gui_session_cycles`, `gui_selection_move`, `gui_draw_loopcut`, `gui_profile_ui`, `gui_profile_mirror`, `run_gui_acceptance`.
- **Unit tests:**
  - Static checks now read the native modules.
  - Known issues RF3-010 and RF3-019 are fixed (they lived in the session).

**Step 2 full run (Blender 5.3.0, baseline `native_phase3c2`):** U 116 pass / 1 xfail, B 411 pass / 1 xfail, G 456 pass / 0 fail (24 suites).

- The G total is lower than in step 1 (566) because the retired session suites are gone.
- The 4 machine-dependent budget checks that failed in step 1 were in those suites.
