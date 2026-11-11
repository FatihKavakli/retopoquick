# Hotfix: Curve Point Insertion + Patch Input Mapping

Branch `hotfix-curve-insert-patch-input` (from `main` after the Patch revision). Tool names unchanged.

## 1. Curve point insertion (double-click)

**Where:** the shared curve handle layer `rf/rf_curvehandles.py` (every non-brush tool). The data
model is unchanged: `rfmesh/curve_handles.CurveHandleSet.insert` (de Casteljau split, M19) does the
insertion. There is no new point system.

**Interaction:**

| Input on the curve (between control points) | Result |
|---|---|
| hover | a small yellow dot shows where a point would go; the status bar says how to insert |
| single click | nothing (the curve layer takes it, so the selection under the curve does not change); it starts the double-click |
| double-click, button held | the point is inserted at the clicked spot and becomes the active (green) point; moving the mouse drags it at once; release confirms |
| plain double-click (no move) | the point is inserted and stays; no mesh change |
| Esc during that drag | the insertion and the move are both undone (exact mesh and curve); the button's release is then ignored (no smart select) |
| `I` | inserts at the hovered spot, no drag (as before) |
| double-click away from the curve | unchanged (smart select, Regional fill) |

**Hit testing:**
- Screen-space distance to the projected curve: a polyline of 16 samples per segment, point-to-segment distance.
- Then t is refined on the Bézier itself (golden-section search on the screen distance).
- This gives the clicked spot, not a sample, the segment middle or a vertex.
- Works the same for straight and curved segments, open and closed paths (including the segment from the last point back to the first), and several curves (the nearest one wins).
- Radius: `max(action dist, 16 px)` times the UI scale. Points and handle tips are tested first and win.
- The projection is cached per set edit and per view (`get_view_version`). Moving the mouse does no mesh work.

**Insertion:**
- `hs.insert(s, t)` splits the segment. The curve keeps its exact shape, so the mesh does not move.
- The new point is VECTOR with aligned handles: a smooth curve stays smooth.
- Its neighbours keep their handles. AUTO neighbours become VECTOR with the same handle positions, so there is no tangent break.
- Corner and vector semantics of the existing points are untouched.
- An insertion within 0.1 % of a control point is refused: that is the point.

**Topology-backed curves:**
- Insertion adds a control point only. The mesh topology never changes (tested: vertex, edge and face counts).
- The vertices following the path move only when the new point is dragged. This is the same displacement field as any curve handle drag.

**Dirty states:**
- Only that handle set changes (version bump), so its screen projection is recomputed.
- A drag writes the vertex positions and marks the target dirty, as a handle drag always did.
- Nothing else is rebuilt. The handle sets are not rebuilt by hovering (tested on a 10k-vertex target).

**Undo / redo:**
- Insert + drag is one undo step (`insert curve point`).
- Before this hotfix, RF undo only restored the mesh: a redo brought the moved mesh back without the inserted control point, and an undo dropped every earlier curve edit.
- Now every RF undo step also stores the edited handle sets, keyed by vertex index (control points, parameters, creation positions, surface offsets). Undo and redo put them back when the sets are rebuilt.
- This also covers the existing type, insert and remove edits and handle drags.

## 2. Patch input mapping

**Finding:** in the current code, Shift + Wheel already cycles the Patch strategies (`strategy next` / `strategy prev` = `SHIFT+WHEELUPMOUSE` / `SHIFT+WHEELDOWNMOUSE`, `config/keymaps.py`, handled first in `rftool_patches/patches.py` `main`). Alt + Wheel (`increase width` / `decrease width`) moves the transition offset; it does not cycle strategies.

This was checked with **real window events** for the first time. The earlier tests injected keymap actions; this check went through Blender's window manager, RetopoFlow's navigation pass-through, its UI and its action mapping:

| Input | Result |
|---|---|
| Shift Wheel Up / Down | next / previous strategy, the preview updates; repeated, it wraps around |
| Alt Wheel | transition offset only; the strategy stays |
| Ctrl Wheel / Ctrl Alt Wheel | smoothing / flow (they reach the tool) |
| status bar | `Shift+WheelUp: Strategy`, `Alt+=/Alt+WheelUp: Transition` |

So the input mapping was **not changed**: the requested state (Shift + Wheel cycles, Alt + Wheel does not) is already the code's behaviour.

**Possible reasons it looked different in use** (not reproduced here):
- A boundary with only one valid candidate. Shift + Wheel then has nothing to switch to; the status bar shows `(1/1)`. This includes a 4-edge hole, and any density with rings > 0, which returns only that candidate.
- Alt + Wheel visibly changes the fill (the transition), so it can look like a strategy change.
- A user keymap where Shift + Wheel is a Blender navigation key. RetopoFlow passes navigation keys through to Blender before the tool sees them. Factory Blender 5.3 binds no Shift + Wheel in the 3D View.

**Correction to the Patch revision report:** "Wheel: density" was wrong in real use. A plain Wheel is Blender's zoom and never reaches the tool. Density is `=` / `-` (or Shift Up / Down arrow). `PATCH_REVISION.md` is corrected.

## 3. Files changed

| File | Change |
|---|---|
| `retopoflow/retopoflow/rf/rf_curvehandles.py` | curve hit test (`ch_curve_hit`); double-click insertion (`ch_double_keys`, `ch_second_press`, `ch_insert_drag`); single click on the curve taken; release after Esc / Enter ignored (`ch_eat_release`); undo layout (`ch_layout_state`, `ch_restore_layout`, `ch_layout_apply`); insertion-spot dot |
| `retopoflow/retopoflow/rf/rf_undo.py` | the undo state carries the curve layout; restore hands it back |
| `retopoflow/config/keymaps.py` | `curve handle insert`: `I`, `LEFTMOUSE+DOUBLE` |
| `retopoflow/retopoflow/rf/rf_statusbar.py`, `rf_keymapsystem.py` | texts |
| `tests/gui/gui_input_events.py` (new) | real-event G test |
| `tests/blender/test_curve_handles.py` | wrap-segment insertion test |
| `tests/common/ui_audit.py` | the shared double-click is documented |
| `tests/run_all.py` | runs the new script with `--enable-event-simulate` |
| `docs/milestones/PATCH_REVISION.md` | density key correction |

## 4. Tests (Blender 5.3.0)

| Suite | Result |
|---|---|
| U | 110 pass, 3 xfail (keymap conflict list updated) |
| B `test_curve_handles.py` | 14, all pass (new: insertion on the closed wrap segment keeps the curve, the seam, the smoothness and the topology; moving it is local) |
| G `gui_input_events.py` (new) | 33, all pass; see below |

**What `gui_input_events.py` covers:** every input is a window event (`Window.event_simulate`): mouse moves, LMB press / release, modifier keys, wheel, Esc, Enter, Ctrl Z, Ctrl Shift Z.
- **Curve shapes:** straight open path (normal, zoomed in ×0.4, zoomed out ×2.5), curved open path, closed circle, oval, irregular closed loop, the wrap-around segment (circle, oval), a PolyStrips face strip, Mirror X, and a 10k-vertex target.
- **Checked each time:**
  - single click changes nothing;
  - the second press inserts;
  - the new point is within 0.07–0.55 px of the click;
  - the mesh is unchanged by the insertion;
  - the point follows the mouse while held (≤ 0.55 px);
  - the topology is the same;
  - exactly one undo step;
  - Ctrl Z restores the mesh and the control count;
  - Ctrl Shift Z restores both, with the moved point.
- **Also checked:**
  - Esc during the drag restores everything, with no extra undo step and no smart select on release;
  - a double-click away from the curve inserts nothing;
  - Mirror keeps vertices on the real side.
- **Patch:**
  - Shift Wheel Up / Down;
  - repeated cycling wraps around;
  - Alt Wheel leaves the strategy alone;
  - Ctrl Wheel and Ctrl Alt Wheel reach the tool;
  - the status bar text;
  - the mesh is unchanged while cycling;
  - Enter commits the cycled strategy (valid);
  - Ctrl Z undoes it exactly.

**Full run** (`python -B tests/run_all.py --gui --save-baseline hotfix_curve_insert_baseline`): see section 6. Every other G script (curve handles, tool fixes, PolyStrips, Strokes, Tweak, Relax, Patches, patch controls, Regional, UI / UX, cleanup, ...) passes as before.

## 5. Performance (measured)

| | small path | 10k-vertex target |
|---|---|---|
| curve hover per mouse move (cached projection) | 0.8 ms | 0.47 ms |
| handle set rebuilds while hovering | — | 0 |
| insertion (undo step + split) | 0.7 ms | 15.7 ms |

Nearly all of the dense insertion time is RetopoFlow's undo step (a copy of the target, as every RF edit makes). The split itself is local to one segment.

## 6. Full run

| Category | Patch revision baseline | This hotfix |
|---|---|---|
| U | 110 pass, 3 xfail | 110 pass, 3 xfail |
| B | 411 pass, 1 xfail | 412 pass, 1 xfail (+1) |
| G | 362 pass, 4 fail, 3 script errors | 443 pass, 9 fail, no script errors |

The **9 G failures:**
- **3 known accel budget checks** (M16A).
- **The status-bar per-event budget:** 65 µs against 50 µs (machine dependent, as before).
- **`[Face] mirror Y on`:** 448 ms against 400 ms. This is the only regression `compare_results` reports.
  - Run on its own: 511 ms on this branch.
  - `main`, in a worktree, on the same machine at the same time: 496 ms, also a fail.
  - So it is the machine / Blender 5.3, not this hotfix. The whole run was slower: source loading timings +31 % to +114 %.
- **4 in the new `gui_input_events.py` first session:** a test artifact.
  - The full run starts every G script from default options. In the first session the welcome (help) window then covers the viewport; the `welcome` option only applies from the next session.
  - The test closed the alerts but not that window. It now closes it.
  - With a fresh options file, as in the full run, it gives 33 / 33. Rerun on its own: not a second full run.

The 3 script errors of the previous run ("RF did not load") did not happen this time.
- The "RF did not load" stall was hit once more, by my own diagnostic wrapper around `alert_user`. That wrapper was removed; it is not in the commit.
- The intermittent stall in long runs is still not diagnosed.

## 7. Known limitations

- **Double-click-and-hold is detected by RetopoFlow,** not by Blender's DOUBLE_CLICK event: the second press within Blender's double-click time, within 8 px of the first click, on the curve. A plain double-click (release) on the curve still inserts, through the keymap's `LEFTMOUSE+DOUBLE`, without a drag.
- **A single click on the curve no longer selects under it.** This applies within the curve hit area (about 16 px), wherever curve handles are shown (PolyStrips by default, other tools after Alt C). A click elsewhere is unchanged.
- **Curve handles show only in PolyStrips by default.** In Strokes, PolyPen and the others, Alt C shows them first.
- **Reverts:** if dragging the inserted point folds a face, release reverts the whole action, insertion included.
- **Undo matching:** the stored curve layout is matched to the rebuilt sets by the vertex indices of the path. If the selection or path differs after an undo (another tool's edit in between), that set comes back in its default layout.
- **The irregular loop's wrap-around segment was not tested:** its end points are corners, whose handle tips cover the segment, as a user would also see. Circle and oval cover the wrap-around segment.
- **Patch:** no mapping change was needed, so none was made. Whether the user's own keymap binds Shift + Wheel to navigation could not be checked from here.
- **Input testing:** Blender's own event simulation (real window events), not a physical mouse. Manual testing in the Blender UI was not done.
