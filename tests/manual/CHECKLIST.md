# Manual and interactive checks (categories I and V)

These checks need a live Blender with a 3D View, mouse and keyboard. **None of them are covered by `tests/run_all.py`.** Record each run in the table at the bottom. Never copy a B-suite result into this file.

**Setup:**

1. Open `tests/_out/fixtures.blend`. Generate it with `blender -b --factory-startup --python tests/fixtures/generate.py -- --save tests/_out/fixtures.blend`.
2. Hide every fixture except the one named in the check.
3. Add a new target with RetopoFlow → "New target at cursor".

## I: interactive (RF3 baseline behavior)

| ID | Check | Fixture | Expected (RF3.4.11) |
|---|---|---|---|
| I-01 | *(automated since M04 as G, `tests/gui/gui_session_cycles.py`; manual run still useful with real mouse input)* Start RetopoFlow, then quit with Esc and confirm | sphere | Blender UI restored. Sources unscaled (compare N-panel scale before and after). Target visible. Undo history has "RetopoFlow Entry" and "Exit". |
| I-02 | *(start-up error path automated since M04 as G cycle `load_error`)* Start, then force an error (no source visible), then exit | – | A warning is shown. Nothing is left hidden or scaled. |
| I-03 | PolyPen, Tri/Quad mode: Ctrl-click 4 points | quad_plane | One quad. Verts on the surface. |
| I-04 | PolyStrips: draw one stroke, then change the count | cylinder | Quad strip on the surface. Count changes. |
| I-05 | Strokes: draw a strip, then extrude with a second stroke | quad_plane | Patch with no overlapping verts |
| I-06 | Contours, Mode set to Line Cut: two strokes across, then fill | cylinder, curved_cylinder | Closed loops, then a bridged patch |
| I-07 | Patches: select an L-shaped boundary, then fill | quad_plane (after creating geometry) | Previz shown. Fill creates quads. |
| I-08 | Tweak and Relax brushes over existing geometry | sphere | Verts stay on the surface. Masks respected. |
| I-09 | Knife and Loops tools: one cut and one slide | quad_plane | Topology is valid. |
| I-10 | Undo and redo 10 steps inside RF, then exit | any | Geometry matches. No crash. |
| I-11 | Rotate (R) and scale (S) of a selection | any | Works. **Rotate shows no visualization (RF3-010).** |
| I-12 | Symmetry X on, then draw across the plane | sphere | Verts clamp to the plane. |
| I-13 | Target with a mesh shared by another object, start, then edit | quad_plane linked duplicate | **Expected to delete the other object (RF3-001). Run only on a scratch file.** |
| I-14 | Header popover in Edit Mode on a valid target | any | **Tool button row expected to error on Blender 5.x (RF3-003).** Check the console. |
| I-15 | Contours, Mode Guide Curve: Ctrl + click 5 points from shoulder to wrist, drag the elbow point, Enter, rotate one ring with R, Ctrl + Z back to the curve edit, save, open, edit the curve again | a high-poly arm (not in the fixtures) | The preview stays visible while dragging. Only quads on the surface. Undo restores the curve step by step. The curve is there after opening the file. |

## V: visual

| ID | Check | Expected |
|---|---|---|
| V-01 | Target drawing above and below the source (alpha settings) | Clear, no z-fighting at the default offset |
| V-02 | Thin shell: draw on the thin_curved_surface fixture | Geometry stays on the outer side. Note any inner-surface snapping. |
| V-03 | Flipped-normals fixtures as source | Note backface or occlusion artifacts |
| V-04 | Mirror visualization modes (Edge, Plane, None) | Each mode draws as named |
| V-05 | OpenGL vs. Vulkan backend (Preferences → System) | Same appearance. Note any shader errors. |

## Run log

| Date | Blender | Backend | Tester | Checks run | Result and notes |
|---|---|---|---|---|---|
| 2026-11-06 | 5.2.3 | OpenGL | – | **none** | M02: interactive and visual testing **not performed** |
