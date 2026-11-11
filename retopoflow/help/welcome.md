# Welcome to RetopoQuick!

RetopoQuick is a suite of Blender tools that generate geometry which snaps to your source objects as you draw on the surface.

The tools work in a dedicated retopology mode, which gets more information about the objects you're drawing on than Blender can give in Edit Mode. It also displays the polygons in a cleaner, more helpful style.

<label class="not-online"><input type="checkbox" checked="BoundBool('''options['welcome']''')">Show this Welcome note when RetopoQuick starts</label>

![feature](images/retopoflow_3_feature.png)

## Getting Started

Check out the [quick start guide](quick_start.md) to learn the basics of using RetopoQuick.

RetopoQuick also has a full documentation and help system within the app.

You can find it in the Help section of the toolbar or, at any time, press {{general help}} to open the [general help document](general.md), {{all help}} to open the [table of contents](table_of_contents.md), or {{tool help}} to open the help documents for the currently selected tool.

## Tools

- **Create:** Draw, Build, Trace, Contour, Patch, Smart Fill
- **Edit:** Sculpt, Relax, Cut, Curve, Loops, Select
- **Topology (Edit Mode menu):** Even, Diamond, Twist, Curve Edit, Flow Rotate, Auto Fill
- **Analysis:** Repair, Topology Health
- **System:** Symmetry


## Known Issues / Future Work

- RetopoQuick causes Blender to crash on a small number of machines.
- UI can take about a split second to register hovering or clicking.
- UI wrapping is not quite correct.
- Starting RetopoQuick with large source or target meshes can be slow.
- RetopoQuick actions are not tied into Blender keymaps.
- RetopoQuick does not allow execution of other add-ons, pie menus, Blender operators, etc.
- RetopoQuick does not work correctly with more than one 3D View.
- Some non-mesh objects and some modifiers do not work well with RetopoQuick.
    - Non-mesh objects appear to scale too big or too small
    - Modifiers cause output to appear incorrect


## Credits

RetopoQuick is based on [RetopoFlow](https://blendermarket.com/products/retopoflow) by CG Cookie / Orange Turbine (Jonathan Denning, Jonathan Lampel, Jonathan Williamson, Patrick Moore, Patrick Crawford, Christopher Gearhart, JF Matheu), distributed under the GNU General Public License.
The "Report Issue" button and the links in the Help menu lead to the RetopoFlow project's pages and issue tracker.


<label class="not-online"><input type="checkbox" checked="BoundBool('''options['welcome']''')">Show this Welcome note when RetopoQuick starts</label>
