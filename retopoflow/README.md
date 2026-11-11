# RetopoQuick

RetopoQuick is a suite of sketch-based retopology tools for Blender that generate geometry which snaps to your high poly objects as you draw on the surface.

RetopoQuick is based on [RetopoFlow](https://github.com/CGCookie/retopoflow) 3.4 by CG Cookie / Orange Turbine.


## Tools

| Group | Tools |
| --- | --- |
| Create | Draw, Build, Trace, Contour, Patch, Smart Fill |
| Edit | Sculpt, Relax, Cut, Curve, Loops, Select |
| Topology (Edit Mode menu) | Even, Diamond, Twist, Curve Edit, Flow Rotate, Auto Fill |
| Analysis | Repair, Topology Health |
| System | Symmetry |

Former RetopoFlow names: Draw = PolyPen, Build = PolyStrips, Trace = Strokes, Contour = Contours, Patch = Patches, Smart Fill = Regional Auto Retopo, Sculpt = Tweak, Cut = Knife, Curve = Curve Handles, Symmetry = Mirror, Repair = Mesh Cleanup, Auto Fill = AutoFill, Even = Even Selection, Diamond = Diamond Bevel, Twist = Twist Loops, Curve Edit = Edit as Curve, Flow Rotate = Rotate Topology.


## Requirements

Blender 3.6 or later (tested with Blender 5.3).


## Installing

1. Open Blender, go to Edit > Preferences > Add-ons > Install.
2. Select the RetopoQuick zip file (do not unzip it) and press Install.
3. Enable the add-on: `3D View: RetopoQuick`.

To update, remove the old version, restart Blender, then install the new zip.
Settings (`RetopoFlow_options.json`) and custom keymaps (`RetopoFlow_keymaps.json`) keep their file names, so settings saved by RetopoFlow 3 carry over.

Note: the built-in updater downloads releases of RetopoFlow (the upstream project), which would replace RetopoQuick.


## Tests

See `tests/` in the repository root: `python -B tests/run_all.py [--gui]` (unit, Blender background and Blender GUI tests).


## License and Credits

The code is open source under the [GPL 3.0](https://www.gnu.org/licenses/gpl-3.0.en.html) license (see `RetopoFlow.LICENSE`).
The non-code assets in this repository (icons, images) come from RetopoFlow and are not covered by the GPL.

RetopoQuick is based on RetopoFlow by Orange Turbine / CG Cookie: Jonathan Denning, Jonathan Lampel, Jonathan Williamson, Patrick Moore, Patrick Crawford, Christopher Gearhart, JF Matheu.
The original project: [GitHub](https://github.com/CGCookie/retopoflow), [documentation](https://docs.retopoflow.com), [Superhive Market](https://superhivemarket.com/products/retopoflow/).
