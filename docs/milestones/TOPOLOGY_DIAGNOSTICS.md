# Topology Diagnostics

Asked by the user: in the topology, n-gons red and triangles yellow, shown live, with no extra text.

- **Module:** `ui/topology_diagnostics.py`.
- **What it shows:** in Edit Mode, the edit mesh's n-gons are tinted red and its triangles yellow. Colors only.
- **When it updates:** live, while the mesh is edited by RetopoQuick's tools or by Blender's own (G / R / S, triangulate, ...).
- **How it is drawn:**
  - GPU triangles in a `POST_VIEW` draw handler.
  - The tint is lifted a little along the face normals, so it does not z-fight.
  - Depth tested: faces behind the surface are not tinted through it.
- **Cost:** the tinted faces are rebuilt only when the edit mesh changed (a depsgraph geometry update of the edit object, undo / redo, a file load), not on every redraw.
- **Toggle:** "Topology Diagnostics" in Properties > Tool > RetopoQuick. It is a per-scene property, on by default.

## Tests

- **G `gui_topology_diagnostics`, 4 / 4:**
  - A grid with one n-gon and two triangles gives (1, 2).
  - After Blender's G the tint is rebuilt.
  - After triangulating everything, every face is counted as a triangle.
  - The toggle turns it off.
  - A screenshot confirmed the colors.
- **Also run:** `gui_native_ui` 15 / 15, B `test_rf_load` 5 / 1 xfail, U pass.

## Revised: drawn on top

- **Reported:** the tint showed only in patches. It was depth-tested, and the source, just under the retopology mesh (which Blender draws in front), hid most of it.
- **Fix:** the tint is drawn without a depth test, with back-face culling, so the faces turned away from the view are not tinted. A mirrored object (negative scale) has its triangles reversed to keep their front.
- **Test:** `gui_topology_diagnostics` 4 / 4, with a source 0.002 under the mesh. The screenshot shows the full tint.
