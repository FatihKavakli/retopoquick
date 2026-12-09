<h1>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/logo-light-text.png">
  <img alt="RetopoQuick" src="docs/brand/logo-dark-text.png" width="420">
</picture>
</h1>

**Draw clean topology right on your sculpt, without leaving Edit Mode.**

RetopoQuick is a retopology add-on for Blender. Pick a tool, draw on your high-poly model, and new
quads snap to its surface as you go. The tools live in Blender's own toolbar in Edit Mode, so your
shortcuts, other add-ons and Ctrl+Z keep working.

RetopoQuick is a modernized and extended version of [RetopoFlow](https://github.com/CGCookie/retopoflow)
3.4 by CG Cookie / Orange Turbine (GPL). It is an independent project, not made or supported by them.

![RetopoQuick overview](docs/how-to-use/media/00-overview.png)

## Features

- **Native Edit Mode tools.** No separate session or workspace; switch to any Blender tool and back.
- **Built for dense meshes.** The surface is prepared once (BVH), so drawing, symmetry and undo stay
  smooth on multi-million polygon sculpts and scans.
- **Retopology View.** One click darkens the model, colors the new mesh and hides floor, axes, cursor
  and origins. Click again and your view is back.
- **Topology Diagnostics.** N-gons in red, triangles in yellow, live while you work.
- **Symmetry** on X, Y or Z that works with the Mirror modifier.
- **Your keys, your way.** Every shortcut can be changed in the panel.

## Tools

| Tool | What it does | Demo |
| --- | --- | --- |
| Draw | Ctrl+click to add vertices, edges and quads one by one, with edge loops and cuts | [gif](docs/how-to-use/media/10-draw.gif) |
| Build | Ctrl+drag a strip of quads along a stroke; Shift+wheel sets the segments | [gif](docs/how-to-use/media/12-build.gif) |
| Trace | Draw rows of edges along the form; faces fill in between | [gif](docs/how-to-use/media/14-trace.gif) |
| Contour | Ctrl+drag across an arm, leg or neck to wrap a full loop around it | [gif](docs/how-to-use/media/15-contour.gif) |
| Patch | Select a border, preview layouts, move the corners, press F | [gif](docs/how-to-use/media/16-patch.gif) |
| Sculpt | Grab, pinch and spread the retopology while it stays on the surface | [gif](docs/how-to-use/media/17-sculpt.gif) |
| Relax | Brush to even out quads, still on the surface | [gif](docs/how-to-use/media/18-relax.gif) |

The Edit Mode menus also get a **RetopoQuick** submenu that works on any mesh: Relax, Even, Twist,
Diamond, Flow Rotate, Curve Edit (Alt+C), Auto Fill and Analyze & Repair. **Smart Fill**: hover over a closed empty
area and double-click the ghost fill to keep it.

## Requirements

Blender 4.2 or newer (developed and tested on Blender 5.3).

## Installing

1. Download the RetopoQuick zip (do not unzip it).
2. In Blender: Edit > Preferences > Get Extensions > the arrow menu at the top right > Install from Disk.
3. Pick the zip. RetopoQuick turns on by itself.
4. Open a mesh in Edit Mode and pick a tool from the toolbar.

To update, install the new zip the same way. Settings are kept in `RetopoQuick_options.json` next to
the add-on.

## Repository layout

| Folder | Contents |
| --- | --- |
| `retopoquick/` | the add-on itself (this folder is what goes into the zip) |
| `retopoquick/core/` | the tool context and its parts, tool and widget base classes |
| `retopoquick/tools/` | one folder per tool |
| `retopoquick/geometry/` | mesh data and shared mesh operations (no UI) |
| `retopoquick/ui/`, `widgets/` | toolbar tools, panels, Retopology View, viewport widgets |
| `retopoquick/config/`, `lib/` | options, keymaps, theme; math, drawing and Blender helpers |
| `docs/` | architecture notes, milestones, brand assets, the how-to-use guide and its media ([guide](docs/how-to-use/index.html)) |
| `tests/` | unit, Blender background and Blender GUI tests |
| `dev/` | small scripts for icons and media |

## Building and testing

Build the extension zip with Blender:

```sh
blender --command extension build --source-dir retopoquick --output-dir dist
```

Run the tests (unit and Blender background; add `--gui` for the GUI tests):

```sh
python -B tests/run_all.py --no-perf
```

## License

GPL 3.0 or later. `retopoquick/licenses/` keeps the original RetopoFlow and CookieCutter license files.
Files that come from RetopoFlow keep its copyright notice. RetopoQuick's icons, logo, pictures and
videos are its own; none of RetopoFlow's non-code assets are included.

Please report RetopoQuick problems here, not to the RetopoFlow team.
