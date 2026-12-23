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

![RetopoQuick overview](retopoquick/help/media/00-overview.png)

## Features

- **Native Edit Mode tools.** No separate session or workspace; switch to any Blender tool and back.
- **Built for dense meshes.** The surface is prepared once (BVH), so drawing, symmetry and undo stay
  smooth on multi-million polygon sculpts and scans.
- **Ready topology, and your own.** The Anatomy tool places elbow and knee topology with one click, and
  keeps the shapes you model yourself as presets.
- **Retopology View.** One click darkens the model, colors the new mesh and hides floor, axes, cursor
  and origins. Click again and your view is back.
- **Topology Diagnostics.** N-gons in red, triangles in yellow, live while you work.
- **Symmetry** on X, Y or Z that works with the Mirror modifier.
- **Settings at hand.** The settings of the tool sit in a bar at the bottom of the 3D view. Hold R for a
  ring with all the tools around the mouse.
- **Your keys, your way.** Every shortcut can be changed in the panel.

## Tools

| Tool | What it does | Demo |
| --- | --- | --- |
| Draw | Ctrl+click to add vertices, edges and quads one by one, with edge loops and cuts | [video](retopoquick/help/media/10-draw.mp4) |
| Build | Ctrl+drag a strip of quads along a stroke; Shift+wheel sets the segments | [video](retopoquick/help/media/12-build.mp4) |
| Trace | Draw rows of edges along the form; faces fill in between | [video](retopoquick/help/media/14-trace.mp4) |
| Contour | Ctrl+drag across an arm, leg or neck to wrap a full loop around it, or guide many rings along a 3D curve | [video](retopoquick/help/media/15-contour.mp4) |
| Patch | Select a border, preview layouts, move the corners, press F | [video](retopoquick/help/media/16-patch.mp4) |
| Sculpt | Grab, pinch and spread the retopology while it stays on the surface | [video](retopoquick/help/media/17-sculpt.mp4) |
| Relax | Brush to even out quads, still on the surface | [video](retopoquick/help/media/18-relax.mp4) |
| Anatomy | Click an elbow or knee: ready joint topology wraps the limb and joins your open loops | [video](retopoquick/help/media/26-anatomy.mp4) |
| Anatomy: your own presets | Model a shape once, choose the points to drag and the loops to count, then place it with one click | [video](retopoquick/help/media/27-anatomy-preset.mp4) |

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

To update, install the new zip the same way. Your Anatomy presets stay (they are in the
`RetopoQuick_anatomy` folder of Blender's user data). The settings are in `RetopoQuick_options.json` inside
the add-on's folder, which Blender replaces: they start from the defaults again.

**How to Use** in the RetopoQuick panel opens the full guide (English and Turkish) in your browser.

## Repository layout

| Folder | Contents |
| --- | --- |
| `retopoquick/` | the add-on itself (this folder is what goes into the zip) |
| `retopoquick/core/` | the tool context and its parts, tool and widget base classes |
| `retopoquick/tools/` | one folder per tool |
| `retopoquick/geometry/` | mesh data and shared mesh operations (no UI) |
| `retopoquick/ui/`, `widgets/` | toolbar tools, panels, Retopology View, viewport widgets |
| `retopoquick/config/`, `lib/` | options, keymaps, theme; math, drawing and Blender helpers |
| `retopoquick/help/` | the How to Use guide in English and Turkish, with its pictures and videos ([index.html](retopoquick/help/index.html): clone the repository and open it in a browser) |
| `docs/` | architecture notes, milestones, brand assets |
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
