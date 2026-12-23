<h1>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/brand/logo-light-text.png">
  <img alt="RetopoQuick" src="../docs/brand/logo-dark-text.png" width="420">
</picture>
</h1>

RetopoQuick is a suite of sketch-based retopology tools for Blender that generate geometry which snaps to your high poly objects as you draw on the surface.

RetopoQuick is based on [RetopoFlow](https://github.com/CGCookie/retopoflow) 3.4 by CG Cookie / Orange Turbine.


## Tools

| Group | Tools |
| --- | --- |
| Create | Draw, Build, Trace, Contour, Patch, Smart Fill, Anatomy (Elbow, Knee and presets of your own) |
| Edit | Sculpt, Relax, Cut, Curve, Loops, Select |
| Topology (Edit Mode menu) | Even, Diamond, Twist, Curve Edit, Flow Rotate, Auto Fill |
| Analysis | Repair, Topology Health |
| System | Symmetry |

Former RetopoFlow names: Draw = PolyPen, Build = PolyStrips, Trace = Strokes, Contour = Contours, Patch = Patches, Smart Fill = Regional Auto Retopo, Sculpt = Tweak, Cut = Knife, Curve = Curve Handles, Symmetry = Mirror, Repair = Mesh Cleanup, Auto Fill = AutoFill, Even = Even Selection, Diamond = Diamond Bevel, Twist = Twist Loops, Curve Edit = Edit as Curve, Flow Rotate = Rotate Topology.


## Requirements

Blender 4.2 or later (tested with Blender 5.3).


## Installing

1. Open Blender, go to Edit > Preferences > Get Extensions > the arrow menu at the top right > Install from Disk.
2. Select the RetopoQuick zip file (do not unzip it). RetopoQuick turns on by itself.

To update, install the new zip the same way. Blender replaces the add-on's folder, so the settings start from the defaults again;
your Anatomy presets (`RetopoQuick_anatomy` in Blender's user data) stay.
Settings are saved in `RetopoQuick_options.json` and custom keymaps in `RetopoQuick_keymaps.json`. Settings saved under the earlier names (`RetopoFlow_options.json`, `RetopoFlow_keymaps.json`) are copied to the new names the first time; the old files are left as they are.

Blender shortcuts that you assigned yourself to the earlier operator ids (`cgcookie.retopoflow_*`) need to be assigned again: the operators are now `retopoquick.*`.


## Layout

| Folder | Contents |
| --- | --- |
| `core/` | the tool context (`context.py`) and its parts, the tool and widget base classes |
| `tools/` | one folder per tool: `draw`, `build`, `trace`, `contour`, `patch`, `sculpt`, `relax`, `anatomy`, `knife`, `select` |
| `geometry/` | mesh data and the shared mesh cores (no UI, no drawing) |
| `widgets/` | the tools' viewport widgets |
| `ui/` | toolbar tools and Properties panels |
| `config/` | options, keymaps, names, overlay theme |
| `lib/` | generic library (math, drawing, GPU state, Blender helpers) |
| `assets/` | icons, shaders |
| `licenses/` | the licenses of the code RetopoQuick is based on |


## Tests

See `tests/` in the repository root: `python -B tests/run_all.py [--gui]` (unit, Blender background and Blender GUI tests).


## License

RetopoQuick is free software under the [GNU General Public License 3.0](https://www.gnu.org/licenses/gpl-3.0.en.html)
or later: see `LICENSE` (the full text). `licenses/RetopoFlow.LICENSE` and `licenses/CookieCutter.LICENSE`
are the license files of the projects RetopoQuick is based on, kept as they were.

The icons, logos, pictures and videos in RetopoQuick are its own (drawn and recorded for RetopoQuick).
None of RetopoFlow's non-code assets (its icons, images, fonts, matcaps) are included: RetopoFlow's
license states that those are not covered by the GPL.


## Attribution

RetopoQuick is derived from RetopoFlow (CG Cookie / Orange Turbine, GPL 3.0), version 3.4.11.
RetopoFlow was created by Jonathan Denning, Jonathan Lampel, Jonathan Williamson, Patrick Moore,
Patrick Crawford, Christopher Gearhart and JF Matheu. Its source: [github.com/CGCookie/retopoflow](https://github.com/CGCookie/retopoflow).
The files that come from RetopoFlow keep its copyright notice; files changed for RetopoQuick say so in
their header.

RetopoQuick is not made, endorsed or supported by CG Cookie or Orange Turbine. Please report
RetopoQuick problems to RetopoQuick, not to the RetopoFlow team.

### What RetopoQuick changes

- **Native Blender tools.** The tools are Blender toolbar tools in Edit Mode, with Blender's own undo,
  selection and keymaps; RetopoFlow's separate full-screen session, its HTML interface and its own
  undo stack are gone.
- **Tools reworked and renamed:** Draw (PolyPen), Build (PolyStrips), Trace (Strokes), Contour
  (Contours), Patch (Patches, with a new patch solver), Sculpt (Tweak), Relax; plus new ones: Smart
  Fill, Curve handles, Loops, Auto Fill, Even, Diamond, Twist, Curve Edit, Flow Rotate, and Anatomy
  (ready elbow and knee topology, and presets you model yourself).
- **Mesh and topology:** a central mesh operation layer, Repair (mesh cleanup), Topology Health
  (n-gon / triangle / pole display), symmetry that works with the Mirror modifier.
- **Snapping and source queries** rewritten for dense source meshes (BVH based), with the
  Retopology overlay.
- **Its own look:** new tool icons, logo and an in-add-on How to Use guide (help/).
- **Removed:** the update checker, the help and keymap windows, auto save recovery, and every
  RetopoFlow non-code asset.
- **Tests:** unit, Blender background and Blender GUI tests (in the repository's `tests/`).
