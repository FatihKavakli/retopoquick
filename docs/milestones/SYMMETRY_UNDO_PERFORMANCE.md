# Symmetry: Undo / Redo and the Mirrored Side

Reported by the user, with symmetry on:

- Undo / redo lost a lot of time, and the symmetry line went away and came back.
- Moving the mouse across the symmetry line froze.

## Measured

Tool: `tests/gui/gui_profile_symmetry.py`, informational. Scene:

- a dense symmetric source
- a retopology grid with a Mirror (X) modifier
- real events
- a Draw gesture before undo / redo

| 400k source faces | Before | After |
|---|---|---|
| After undo / redo: context build | 188 ms | ~55 ms |
| After undo / redo: symmetry display | 620 ms (rebuilt) | 0 (kept) |
| First mouse move after undo / redo | 624 ms | ~3.5 ms |
| Symmetry snapping, first use | 624 ms | 147 ms |
| Symmetry snapping after undo / redo | 613 ms (rebuilt) | 0.2 ms |
| Hover, real side / mirrored side | 1.0 / 2.1 ms | 1.0 / 1.9 ms |

At 1M source faces after the change:

- Symmetry snapping takes 282 ms the first time in a session, then 0.3 ms.
- Undo / redo rebuild the context in ~100 ms.
- The first move after undo / redo takes ~4 ms.

## Causes

- **Every object reported as updated after undo:** Blender reports every object's geometry as updated after an undo / redo. The source caches took that as a change of the sources, so they rebuilt everything derived from them:
  - the source arrays
  - the symmetry display
  - the symmetry snapping accelerations
- **Display stored per context:** the symmetry display was stored in the tool context. The context is built again after every undo / redo, so the display was computed again, and nothing drew it until the next mouse move.
- **Three planes for one axis:** the symmetry snapping computed all three planes (XY, XZ, YZ) on first use, even with one mirror axis.

## Changes

- **Real changes only** (`geometry/source_query.py`):
  - A source entry keeps a checksum of its evaluated geometry: counts and a hash of the vertex positions, about 10 ms for a million vertices.
  - A reported update with the same checksum keeps the BVH.
  - `content_version(name)` changes only when the geometry really changed, and derived data is keyed on it (`core/parts/sources.py`).
  - A real edit (sculpt) still changes the checksum and rebuilds.
- **Shared symmetry display** (`core/parts/overlays.py`):
  - The display (geometry, source triangles, per-axis parts, GPU batches) is module level and shared across contexts.
  - Its key now also includes the sources' geometry version. Before, it held only their names and transforms, so a sculpted source kept its old line.
- **Context built right after undo / redo** (`core/context.py`): a timer rebuilds the context right after an undo / redo, so the symmetry line does not go away.
- **Symmetry snapping** (`LazySymmetryAccel`):
  - Each plane is computed when its axis is first used.
  - The crossing test in `geometry/mirror_viz.plane_segments` counts the vertices' signs (int8) instead of a float min / max over every triangle. It is the same test.

## Tests

- B mirror 15 / 15; U pass.
- Full run (baseline `symmetry_undo`): U 115 pass + 1 xfail, B 418 pass + 1 xfail, G 500 pass.

## Second pass (reported again: undo still slow, the symmetry line still blinks)

Measured with `gui_profile_symmetry.py` at 1M source faces:

| After undo / redo | Before | After |
|---|---|---|
| Context build | 85 ms | 34–43 ms |
| Frames without the symmetry line | 1 | 0 |

Causes and changes:

- **Source check after every undo** (`geometry/source_query.py`): the checksum of a million-vertex source took ~46 ms. An undo / redo step that stays in Edit Mode on the same objects can only change the meshes in Edit Mode, so the updates Blender reports for the other objects are ignored for that step (`undo_pre` / `undo_post` compare the mode and the objects in Edit Mode). A step that enters or leaves Edit Mode, a source in Edit Mode, or any change after the step is checked as before.
- **Tool classes scanned on every build** (`lib/functools.find_fns`): the decorated methods of every tool, widget and state machine class were looked up again for each context (~38 ms). The result depends only on the class and is cached per class.
- **A frame without the line** (`core/context.py`, `core/parts/overlays.py`): the context is built again on the next timer, after Blender has drawn one frame without it. That frame now draws the last mirror display (shared, still valid), while the target keeps its Mirror modifier.

Tests: new B `test_edit_mode_undo_ignores_reported_source_updates`. Full run: U 115 + 1 xfail, B 419 + 1 xfail, G 502.
