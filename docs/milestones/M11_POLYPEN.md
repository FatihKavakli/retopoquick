# Milestone 11: PolyPen modernization

**Branch:** `m11/polypen`, based on `m10/tool-lifecycle`.
**Reference:** https://docs.retopoflow.com/v4/polypen.html and https://docs.retopoflow.com/v4/general.html
**Baseline:** `tests/baseline/m11_baseline.json`

## Inspection findings

- **RF3 PolyPen** (`rftool_polypen/`) puts every decision and mesh change inside its UI code (`set_next_state`, `_insert`). That code runs on mouse position, the hovered element under the cursor and the selection, so none of it was testable.
- **Modes:** Tri/Quad, Quad-Only, Tri-Only and Edge-Only. **Missing: Vertex.**
- **Connecting the selected vertex to a vertex that shares no face** created a new edge straight *through* the faces in between: invalid topology for retopology. Only a cut inside one shared face was handled.
- **Edge-Only**, hovering an edge: it split the edge *and the face*, so a face was created in a mode meant to create none.
- **Edge-to-edge fill** decided its orientation with a 2D segment-intersection test, which fails for some views.
- **Missing:**
  - knife cuts across several faces
  - interior face cuts
  - loop cuts and quad junctions
  - multi-edge extrusion
  - Tweak Loops
  - the knife-constrain option

**RF4's documentation** describes:
- the five Insert Methods
- edge-to-edge fill
- knife: start on an edge or vertex; interior cuts become loose until they reach another side
- the options Knife Loops Cuts, Knife Junctions and Knife Constrain
- Tweak Loops (off by default)
- general snapping

It **does not describe** curve handles or an extrusion workflow (only the phrase "extrude edges"), and it gives no option defaults.

## Implemented features

1. **`retopoflow/rfmesh/polypen_ops.py`** (bmesh, `mesh_ops`, `selection` only; architecture test). Every operation is atomic through `mesh_ops.transaction`.

   | Function | What it does |
   |---|---|
   | `decide(mode, bme, hover…, insert_edge)` | What Ctrl+click does: `vertex`, `split selected edge`, `connect`, `edge`, `edge triangle`, `triangle to quad`, `edge quad`, `fill edges`, `extrude edges` |
   | `insert_vertex` | Free vertex, or a vertex on the edge under the cursor |
   | `connect` | Selected vertex to a vertex / point on an edge / point in a face / free space. A shared face is split. Within one mesh island, a **knife cut through every face in between** (plane through both ends and the view direction; crossed edges split, faces split, cuts through existing vertices handled). A **cut ending inside a face** leaves a loose edge; when a later cut from its end reaches the face boundary, the face is **split along the whole path**. Different islands: an edge. |
   | `edge_triangle`, `triangle_to_quad` | Tri/Quad sequence |
   | `edge_quad`, `fill_edges` | Quad mode, and edge-to-edge fill (orientation by 3D side length, never crossed) |
   | `extrude_edges` | A chain of boundary edges extruded to given positions (the tool uses `extrude_frame` / `extrude_width` for a constant width that follows the mouse) |
   | `loop_cut` | **Knife Loop Cuts:** a partial edge loop across the quads between two edges of one face loop; the cut position blends from the start to the end point |
   | `quad_junction` | **Knife Junctions:** a cut from one side of a quad to an adjacent side makes three quads |
   | `loop_rails`, `slide_loop` | **Tweak Loops:** the side neighbours of each loop vertex (consistent along the loop) and sliding along them |

2. **The PolyPen tool:**
   - The preview and insert state now come from `decide()` (`ACTION_STATES` mapping; a static test checks it covers every decision).
   - **New Vertex mode** (`Vertex-Only`: never connects, never splits an edge), in the options panel and the pie menu.
   - **Edge mode** splits a hovered edge without creating faces.
   - **Connect** (selected vertex, Ctrl+click) uses `polypen_ops.connect`. With Knife Loop Cuts or Knife Junctions on, a cut that starts at a vertex inserted on an edge (two collinear edges) first checks the topology; the cut becomes a partial loop or a junction only when that applies, so nothing changes otherwise.
   - **Knife Constrain:** while dragging, a vertex inserted on an edge stays on that edge.
   - **Quad mode** with a chain of more than one selected boundary edge: **extrusion** towards the mouse, with a preview.
   - **Tweak Loops:** dragging an edge (not a vertex) selects its edge loop and slides it along the side edges. The new `loop slide` state handles cancel (with undo); its timer belongs to the M10 lifecycle.
   - **Snapping:** inserted positions use RF's snapped surface point (M07 feature/vertex snapping when enabled); automerge by pixel distance is unchanged.
   - **Options panel:** Vertex-Only, a Knife section (Loop Cuts, Junctions, Constrain to Edge), Tweak Loops.
3. **Defaults keep RF3's behavior.** The four new options are off and the mode stays Tri/Quad. RF4's docs give no defaults; a test enforces this.
4. **Curve handles:** not implemented. RF4's PolyPen has none ("where supported"); curves belong to PolyStrips/Strokes.

## Modified files

**Add-on:**

- New: `rfmesh/polypen_ops.py`
- Changed:
  - `rftool_polypen/polypen.py`
  - `rftool_polypen/polypen_insert.py`
  - `rftool_polypen/polypen_options.html`
  - `config/options.py` (4 options, Vertex-Only)

**Tests and docs:**

- New: `tests/blender/test_polypen_ops.py`, `tests/unit/test_polypen_static.py`, this file
- Changed: `tests/gui/gui_session_cycles.py` (cycle `polypen`; per-cycle isolation; `RF_GUI_ONLY`), `tests/gui/run_gui_acceptance.py`, `tests/unit/test_architecture.py`, `docs/architecture/ARCHITECTURE.md`, `tests/README.md`

## Tests (actually executed)

**B** (`test_polypen_ops.py`, 19 tests, BMesh grids):

| Area | Checked |
|---|---|
| Decisions | Every mode with each kind of selection and hover. Vertex mode never connects. Triangle mode never makes a quad. Fill only with a free boundary edge. Extrude only for a boundary chain. Hovering a selected edge splits it. Unknown mode raises. |
| Creation | Free and on-edge vertex (on the edge, counts); triangle, then quad; quad from an edge; fill never crossed (input given in crossing order); extrusion of a 3-edge chain (+4 verts, +7 edges, +3 quads, offset). Failures leave the mesh unchanged. |
| Knife | Split in a shared face. **A cut across several faces:** a connected path from start to end, every vertex on the straight line within 1e-5. Cut to a point on an edge. **Interior cut stays loose, then the face splits** with nothing loose left. A cut parallel to the view is rolled back. Different islands get an edge. |
| Loops and junctions | Partial loop across 3 quads (+4 verts, +3 faces, positions blend 1.3→1.7). A non-ring pair is refused. Junction: 3 quads, refused on non-adjacent sides. |
| Tweak Loops | Rails consistent along the loop (rows above and below); slide 0.5 lands halfway; slide 0 restores. |

All operations leave `mesh_ops.validate() == []`.

**U** (`test_polypen_static.py`, 6 tests):
- every decision has a state, and every state is handled in `_insert`
- the 5 modes appear in the options, panel and pie menu
- the new options exist and are in the panel
- RF3 defaults are kept
- the loop slide state is cancellable and its timer tracked

Plus the architecture rule.

**G** (cycle `polypen`, real PolyPen insert path in a live session; the mouse is put on free source points and on target vertices):

| Scenario | Result |
|---|---|
| Vertex mode | `new vertex only`; +1 vertex, no edge |
| Tri/Quad: 4 Ctrl+clicks | vertex → edge → triangle → quad; counts (+1,0,0), (+2,+1,0), (+3,+3,+1), (+4,+4,+1); last face is a quad; mesh and selection valid |
| Edge mode: 3 clicks | vertex, edge, edge; no face |
| Quad mode | One click makes a quad from the selected edge; a 2-edge boundary chain is extruded (+2 quads) |
| Knife | From a target vertex to the farthest visible one not sharing a face: one click cut through **9 faces** (path of 10 vertices), mesh valid |
| Undo | Back to the start mesh exactly |

**Totals (M10 + M11 tree):**

| Suite | Result |
|---|---|
| U | 74 pass, 6 xfail |
| B | 159 pass, 1 xfail |
| G | 17/17 (full run) |

Comparison with the M09 baseline: no regressions, no fixture changes (one informational timing change, faster).

GUI stability: the RF3 UI-engine layout error (M09) still appears in logs. Since this milestone, a session it ends marks only that cycle as failed instead of aborting the run.

## Limitations

- **Tweak Loops and Knife Constrain** are tested at the operation level (B) and statically. Their drag interaction is not driven in G: that needs a real mouse drag.
- **Loop cuts and junctions** in the tool start from a vertex inserted on an edge (RF4's workflow). They are covered by B tests of the operations and by static wiring, not driven in G.
- **The knife plane** uses the view direction at the cursor. Cuts through faces that fold back steeply across the view can stop early; the operation then rolls back and nothing changes.
- **Extrusion** keeps a constant width: each vertex moves along the mitered surface perpendicular of its edges (`extrude_frame`, miter capped at 2x), the width is set from the vertex nearest the cursor, and each vertex is then snapped onto the source. On strongly curved sources the snap can shorten the width a little.
- **Curve handles** are not part of PolyPen.

## Remaining bugs

Unchanged: RF3-010, 013, 014, 015, 016, 019, 017 (by design), and the RF3 UI-engine layout failure (M09).

## Git

Committed on `m11/polypen` (on top of M10, `m10/tool-lifecycle`) and merged into `main`.

## Status: **COMPLETE**

All requested features are implemented and tested, except curve handles, which PolyPen does not have in RF4. Interactive drag paths (Tweak Loops, Constrain) are verified at the operation level, not by G.
