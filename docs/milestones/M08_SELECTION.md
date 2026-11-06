# Milestone 08: Selection system modernization

**Branch:** `m08/selection`, based on `main` (`e1a2686`).
**Baseline:** `tests/baseline/m08_baseline.json`

## Inspection findings

- RF3 handles selection input session-wide in `rf_fsm.py` (select all toggle `A`, deselect `Alt+A`, invert `Ctrl+I`, linked `Ctrl+L` / `L` / `Shift+L`, path `Ctrl+click`), before the active tool sees the event. Click, box and paint selection are per tool.
- **Selection is stored on the BMesh**, so switching tools never touched it. Two RF3 helpers broke it, though:
  - **`RFMesh.select_all`** selected hidden geometry.
  - **`RFMesh.select_invert`** selected hidden geometry and used an O(n²) list test.
- **Blender's BMesh flushes selection on assignment:**
  - Setting an edge or face to `select = False` also deselects its vertices, including vertices shared with selected neighbours.
  - Selection changes of hidden elements are ignored.

  RF3's `hide_selected` deselected and hid elements in one loop, in set order. Depending on that order, a vertex was hidden before its edge was deselected and **stayed selected while hidden**. `hide_visible` and `hide_nonvisible` did not deselect at all.
- **`bmesh.utils.edge_split`** leaves the new vertex unselected between two selected halves. A selected edge that was split was therefore inconsistent.
- **Path selection** was a breadth-first search counting hops, not Blender's edge-length weighting.
- **There was no loop or ring selection under the mouse.** Only the Loops, Contours, Patches and Strokes tools used RF3's own crawl internally.
- **Hotkeys:** `ZERO` switched both to the Select tool and to the unported Grease Pencil tool; `CTRL+NINE` was bound to the unported Stretch tool. A static analysis of all global actions against all tool actions found no other shadowing. The one exception is `ESC` (*done alt0* against the tools' *cancel*), which is intentional: it only applies with the opt-in option "escape to quit", and the tools' cancel runs in their modal states, where global actions are not checked.

## Implemented features

1. **`retopoflow/rfmesh/selection.py`.** It imports no add-on module; an architecture test enforces this.

   | Function | Semantics |
   |---|---|
   | `select_all`, `deselect_all`, `invert`, `hide`, `flush_from`, `set_vertex_selection`, `flush_vertex_mode`, `selected` | Hidden geometry is never selected. Invert works on vertices and stays involutive. `hide` deselects everything first (vertex → its edges and faces, edge → its faces, as Blender does), then restores the selection of visible neighbours. `deselect_all` also clears geometry that was hidden while selected. |
   | `edge_loop` | Blender rules: continues only through vertices with 4 edges and 4 faces, picking the edge that shares no face. Stops at poles, at the boundary and at non-manifold or wire edges. A boundary edge follows the boundary, including around corners. Returns ordered edges and whether the loop is closed. |
   | `edge_ring`, `boundary_loop` | The ring crosses quads to the opposite edge and stops at triangles and n-gons. `boundary_loop` returns nothing for interior edges. |
   | `linked_verts`, `select_linked`, `islands` | Walk through visible edges only, with an optional seam delimiter. Deselecting linked geometry keeps neighbours across a seam selected. |
   | `shortest_path`, `shortest_path_to_selected` | Dijkstra by edge length (Blender's default) for vertices, edges and faces, optionally restricted to an allowed set. Returns `[]` across islands, through hidden geometry, or for mixed element kinds. |
   | `region_select` | Box, lasso and circle (paint = repeated circle `ADD`), each in VERT, EDGE or FACE domain. Modes `SET`, `ADD`, `SUB`, `XOR` and `AND`. Takes a caller's projection and an optional occlusion test; off-screen and hidden elements are ignored. |
   | `validate` | Reports hidden selected elements, and selected edges or faces that have an unselected vertex. |

2. **RetopoFlow 3 integration:**
   - `RFMesh.select_all`, `deselect_all`, `select_invert` and `select_linked` delegate to the module, so hidden geometry is respected.
   - **Loop and ring under the mouse:** new session-wide actions *select loop* (`Alt+click`), *select loop add* (`Shift+Alt+click`), *select ring* (`Ctrl+Alt+click`) and *select ring add* (`Shift+Ctrl+Alt+click`). Right-select keymaps get the same bindings on `RIGHTMOUSE`, and all four can be edited in the keymap editor. They go through `select_loop_under_mouse`, with undo.
   - **Path selection (`Ctrl+click`)** is now the edge-length shortest path through visible, filter-accepted geometry to the nearest selected element.
   - **Hiding:** `hide_selected`, `hide_visible` and `hide_nonvisible` use `selection.hide`.
   - **Splitting:** `mesh_ops.split_edge` selects the new vertex when the edge was selected, and `split_face` keeps a selected face's halves and dividing edge selected.
   - **Hotkey conflicts resolved:** the unported Grease Pencil and Stretch tools have no default keys.
3. **Tool switching:** the session selection is the BMesh selection and no tool switch rewrites it. This is now verified in a live session across all 10 tools plus quick switch. The per-tool "preferred mode" is RF3's per-tool selection filter, which acts on what a click selects and not on the stored selection; it is unchanged.
4. **Tests:**
   - `tests/common/keymap_analysis.py` and `tests/unit/test_keymaps.py` (static, 7 tests).
   - `tests/blender/test_selection.py` (39 tests).
   - G cycle `selection`.

## Modified files

**Add-on:**

- New: `rfmesh/selection.py`
- Changed:
  - `rfmesh/rfmesh.py` (select_all, deselect_all, select_invert, select_linked)
  - `rfmesh/mesh_ops.py` (selection kept by split_edge and split_face)
  - `rf/rf_fsm.py` (loop and ring actions, weighted path)
  - `rf/rf_target.py` (hide_*)
  - `rf/rf_keymapsystem.py` (4 entries)
  - `config/keymaps.py` (loop and ring keys; unported tool keys removed)

**Tests and docs:**

- New: `tests/common/keymap_analysis.py`, `tests/unit/test_keymaps.py`, `tests/blender/test_selection.py`, `tests/baseline/m08_baseline.json`, this file
- Changed: `tests/gui/gui_session_cycles.py` (selection cycle; `finish()` no longer crashes on an unfinished cycle), `tests/unit/test_architecture.py`, `docs/architecture/ARCHITECTURE.md`, `tests/README.md`

## Acceptance tests (actually executed)

| Criterion | Evidence | Result |
|---|---|---|
| **Predictable across tool switching** | G: 20 selected faces. The test switches through all 10 tools, quick-switches and restores, then compares the selected vertex, edge and face sets by identity. | Identical |
| **Valid after mesh changes** | B: split edge (selected and unselected), split face, merge, dissolve edges and verts, delete verts, faces and edges, create vert and face; `validate()` is empty after each. RF-level merge, dissolve and delete selection. G: delete selection and merge in a live session. | Valid. **Before the fix, split_edge left 2 edges and 2 faces with an unselected vertex.** |
| **Reliable boundary and loop detection** | B: grid inner loop (4, open); cylinder ring loop (32, closed); quad-sphere equator (24, closed, z = 0); all 24 loops from the 8 valence-3 poles end at the pole; a valence-5 pole stops; 2 boundary rims of an open tube (32 each); plane boundary around its corners (40); fin and wire edges stop; a hidden edge ends a loop. Rings: grid (5), cylinder (32, closed), stop at a triangle. G: Alt-click loop under the mouse gives 10 edges; adding a ring gives 11. | Pass |
| **Multiple islands** | B: 3 islands, 2 after hiding one; select and deselect linked touch only their island; no path between islands. RFTarget `select_linked` on one cube selects 8 verts and 6 faces. | Pass |
| Hidden elements | B and G: select all, invert twice, hide in any order, deselect geometry hidden while selected. | No hidden element is ever selected |
| Box, lasso, paint | B: SET, ADD, SUB, XOR and AND counts on the 11×11 plane; lasso triangle (10); circle (5); paint strokes; FACE and EDGE domains; occlusion test; off-screen points ignored. | Pass |
| Weighted path | B: a 3-hop, 10-unit route beats a 2-hop, 22-unit route; the allowed set is respected; hidden geometry is avoided. G: `Ctrl+click` path under the mouse is a shortest path (21 vertices). | Pass |
| Hotkey conflicts | U: no global/global or global/tool shadowing in either keymap except the documented `ESC` case; unique tool keys; Blender conventions for loop and ring. | Pass |

**Totals:**

| Suite | Result |
|---|---|
| U | 42 pass (8 new), 6 xfail |
| B | 123 pass (39 new), 1 xfail |
| G | 10/10 (new: selection) |
| Comparison with the M07 baseline | No regressions, no fixture changes. Only timing noise beyond 25% on millisecond-scale measurements. |

## Limitations

- **Region selection in RF3 is unchanged.** `region_select` (box, lasso, circle, all modes) is implemented and tested, but the RF3 tools still use their own box and paint handling with their own semantics: box only in the Select tool, and smart paint. Wiring lasso and the new box modes into each tool belongs to the tool-port milestones (the per-tool selection debt in ARCHITECTURE.md).
- **The Loops, Contours, Patches and Strokes tools** keep RF3's own loop crawl (`get_edge_loop`) for their internal behavior, which is tool-specific. Only the session-wide `Alt` / `Ctrl+Alt` click uses the Blender-rule loop.
- **`Alt+click` collides with Blender's "Emulate 3 Button Mouse"**, as it does in Blender's own Edit Mode. Bindings can be changed in the keymap editor.
- **"Select all" (`A`) stays a toggle** as in RF3; `Alt+A` deselects.
- **Edge and face paths** weight by distance between edge midpoints or face centers, which is close to Blender's default but not identical.

## Not verified

- Real mouse use of the new actions; the G test drives them through RF's own handlers with a synthetic mouse position.
- Visual feedback.
- Blender versions other than 5.2.3.

## Remaining bugs

Unchanged: RF3-010, RF3-013, RF3-014, RF3-015, RF3-016, RF3-019, and RF3-017 (by design).

## Git

Committed on `m08/selection` and merged into `main` (fast-forward).

## Status: **COMPLETE**

The four acceptance criteria are met and tested at the U, B and G levels. The new region selection is not wired into the RF3 tools yet; that belongs to the tool milestones (see Limitations).
