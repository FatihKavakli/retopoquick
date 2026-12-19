# Dense Sources and Retopology View

Reported by the user: with sources of millions of triangles, Blender froze and crashed with Draw and Build. The user also asked for a retopology display toggle: dark sources, and the new topology orange and always in front.

## Cause (measured)

- **How it was measured:** `tests/gui/gui_profile_native.py` (informational) and a background measurement of the source side.
- **Per mouse move:** the tools were cheap, about 1.2–1.8 ms per event at 200k–600k source faces. The lookup of the tool context took 0.35 ms.
- **The cost was the build of the tool context.**
  - At 600k faces one build took about 7 s:
    - `_setup_sources` took 2.8 s. It made a Python BMesh copy of every source (RetopoFlow's `RQSource`, deformed and triangulated) and its BVH.
    - `setup_sources_symmetry` took 4.1 s. It intersected that copy with the three symmetry planes in Python, even without a Mirror modifier.
  - At 1.2M faces the copy and the symmetry together took about 11.6 s.
  - The copies stayed in memory: Blender reported about 800 MB not freed after a few builds.
- **Why it mattered natively:** RetopoFlow built the context once per session. Natively it is built again:
  - after every Blender undo / redo (the edit BMesh is replaced)
  - on every return to a RetopoQuick tool
  - on every entry into Edit Mode
- **The source BVH cache** was also cleared on every undo / redo.

## Changes

- **No source mesh copy** (`core/parts/sources.py`):
  - `SourceRef` replaces `RQSource` in the tool context.
  - Ray casts and nearest-point queries already went through `SourceIndex` (Blender BVH).
  - The bounding box is read from the object's bound box.
  - Anything else that would still need the old copy builds it on first use, for that source only.
- **Shared source arrays:**
  - The evaluated triangles of a source, as numpy arrays, are read once per geometry or transform change (`source_arrays`).
  - Symmetry snapping, the mirror display (`core/parts/overlays.py`) and Contour (`tools/contour/ops.py`) use them.
  - The Contour surface is kept across contexts.
- **Symmetry accelerations on first use** (`LazySymmetryAccel`):
  - Only symmetry snapping with a Mirror modifier needs them.
  - They are computed with numpy (`mirror_viz.plane_segments`).
  - They are kept per source state and target transform.
- **Undo / redo keeps the source BVHs** (`geometry/source_query.py`):
  - `revalidate()` drops only entries whose object is gone or whose data block was replaced. Undo re-reads only the data blocks it changes.
  - Entries also remember their data pointer.
  - A geometry change counter per object (`generation`) keys the derived data.
  - Loading a file still clears everything.

| 1.2M source faces (background) | Before | After |
|---|---|---|
| Context build, source side | ~11.6 s (copy 4.8 s + symmetry 6.7 s) + BVH | BVH 0.47 s |
| Again after an undo / tool switch | the same | 0.1 ms (cached) |
| After a source edit (sculpt) | the same | 0.48 s (BVH rebuilt, correctly) |
| Symmetry snapping, first use | (in every build) | once 2.4 s, only with Mirror |

## Retopology View (`ui/retopology_view.py`)

- **Where:** a toggle in the 3D View header in Edit Mode, and at the top of Properties > Tool > RetopoQuick.
- **On:**
  - The 3D Views show Solid shading with object colors and Blender's Retopology overlay.
  - The sources are dark.
  - The retopology mesh (the edit object) is orange; not In Front, so the source still hides its far side.
- **Off:** puts back what it changed.
  - What it changed is stored in the scene, so it can also be put back after saving and reopening the file.
  - A value the user changed in the meantime is kept.
- **Not changed:** Blender's theme is a user preference and is not touched, so edit-mode edge and vertex colors stay the theme's.

## Tests

- B `test_retopology_view.py`: the objects are set and put back; a value changed meanwhile is kept; the operator toggles.
- B `test_source_query.py`: undo keeps an unchanged source and rebuilds a replaced one.
- G `gui_retopology_view.py`: shading, the overlay and the colors, then back; Wireframe comes back as Wireframe.
- G `gui_profile_native.py`: informational, not in the run.

## Full run (Blender 5.3.0, baseline `perf_retopo_view`)

| Suite | Result |
|---|---|
| U | 115 pass / 1 xfail |
| B | 418 pass / 1 xfail (+4: Retopology View, undo keeps the source cache) |
| G | 456 pass in the 24 existing suites; `gui_retopology_view` errored in that run because the test itself did not update the view layer after clearing the scene. Fixed and run again: 4 / 4 |

## Not measured

- The viewport draw time with dense sources. The automated window did not redraw between the simulated events.
- Blender's own drawing of a million-triangle source is unchanged by this work.

## Main color and Retopology View, revised

- **The color theme** (Green / Blue / Orange, RetopoFlow's "Selection Theme") now defaults to **Orange**: RetopoQuick's main color.
  - The curve handles' blue is its complement.
  - The choice is at the top of Properties > Tool > RetopoQuick, under the Retopology View button, as well as in Advanced.
  - A theme the user chose before is kept: the settings file stores only changed values.
- **Retopology View also:**
  - turns off the specular highlights, which made the sources reflect too much
  - hides the floor grid and the X / Y / Z axes, as in Sculpt Mode
  - gives the retopology mesh the theme's color (Orange: 1.0, 0.53, 0.21)

  Turning it off puts each one back as it was.
- **Tests:** `gui_retopology_view` 7 / 7, `gui_native_ui` 15 / 15, B `test_retopology_view` 3 / 3, U pass.

- **Retopology View also hides** the overlay Extras, the 3D cursor and the object origins. They are put back when it is turned off. Tests: `gui_retopology_view` 7 / 7, B 3 / 3.
