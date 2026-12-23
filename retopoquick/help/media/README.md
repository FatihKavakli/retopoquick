# Guide pictures

Put the files for `../index.html` here, with exactly these names. A missing file shows a placeholder
with its name on the page.

| File | What it shows |
|---|---|
| `00-overview.png` | A finished retopology: orange low-poly mesh over a dark high-poly model (top of the page) |
| `01-install.png` | Edit › Preferences › Get Extensions › Install from Disk |
| `02-start.mp4` | Select the model, Add › Mesh › RetopoQuick, Edit Mode starts with Draw |
| `03-toolbar.png` | The eight RetopoQuick tools in the toolbar |
| `04-sidebar.png` | N › Tool tab › RetopoQuick panel |
| `10-draw.mp4` | Draw: Ctrl + clicks make a vertex, an edge, a triangle, then a quad |
| `11-draw-loop-cut.mp4` | Draw: Ctrl R over quads adds an edge loop; K cuts |
| `12-build.mp4` | Build: Ctrl + drag makes a strip of quads |
| `13-build-segments.mp4` | Build: Shift + wheel changes the segment count |
| `14-trace.mp4` | Trace: Ctrl + drag edge strips, the second one bridges |
| `15-contour.mp4` | Contour: Ctrl + drag across an arm makes a loop around it |
| `16-patch.mp4` | Patch: Alt + click the hole edge, preview, wheel, F |
| `17-sculpt.mp4` | Sculpt: dragging the brush moves vertices |
| `18-relax.mp4` | Relax: brushing evens out the quads |
| `20-retopology-view.mp4` | Retopology View off and on |
| `21-symmetry.mp4` | Symmetry: mirrored side and the middle line |
| `22-diagnostics.png` | N-gons red, triangles yellow |
| `23-smart-fill.mp4` | Smart Fill: ghost fill on hover, double-click to create |
| `24-curve.mp4` | Curve: Alt + C handles, dragging bends the strip |
| `25-repair.mp4` | Repair and Topology Health panel |
| `26-anatomy.mp4` | Anatomy: click the elbow, drag the ends, one ring more, Enter |
| `27-anatomy-preset.mp4` | Anatomy: a preset of your own on an eye, its points and its loop count |

Any size works; the page scales them to its width. About 1200 px wide (16 : 10) looks best.

Animations are MP4 videos (they play like GIFs: silent, looping). Record or export a GIF, then turn it
into a small MP4 with `blender -b --factory-startup --python dev/gif_to_mp4.py -- retopoquick/help/media --crf HIGH IN.gif`
(a 25 MB GIF becomes about 0.7 MB at the same size and timing).
