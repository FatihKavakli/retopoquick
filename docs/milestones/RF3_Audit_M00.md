# Milestone 00: RetopoFlow 3.4.11 Codebase Audit

**Source audited:** `retopoflow-master.zip` (439 files, 151 Python files, 52,170 lines of Python).
**Project modified:** No. All work was read-only, done on an extracted copy outside the project.
**Reference environment found:** Blender **5.2.3 LTS** at `D:\SteamLibrary\steamapps\common\Blender\blender.exe`, Python 3.13.13, OpenGL backend. RetopoFlow 3.4.11 is already installed there as the extension `bl_ext.user_default.retopoflow`. All 151 `.py` files in that install are byte-identical to the zip.

Each finding is tagged with how it was established:

- **[RUNTIME]** observed in the real Blender 5.2.3 instance or in a headless Blender run
- **[STATIC]** found by the AST checker run under Python 3.13
- **[CODE]** found by reading source code

---

## 1. Project structure and module responsibilities

| Area | Path | Lines | Responsibility |
|---|---|---|---|
| Entry | `__init__.py` | 73 | Starts DeepDebug and sets `bl_info`. Does nothing in background mode. Otherwise delegates to `retopoflow/blenderregister.py`. |
| Extension manifest | `blender_manifest.toml` | – | id `retopoflow`, version 3.4.11, `blender_version_min = 4.2.0`, license `GPL-2.0-or-later`, no `permissions`. |
| Registration and menus | `retopoflow/blenderregister.py` | 1253 | All Blender classes: start operators (one per tool, built by a factory), new/continue target, recovery, help and URL operators, debug operators, the header popover `VIEW3D_PT_RetopoFlow`, and a warnings panel. |
| Main modal operator | `retopoflow/retopoflow.py` | 272 | `class RetopoFlow` mixes in 17 `RetopoFlow_*` classes plus `CookieCutter`. Handles `start()`, `end()`, and a staged "loading" FSM state. |
| RF context mixins | `retopoflow/rf/*.py` | ~5,000 | `rf_fsm` (main state machine, selection, transforms, rip), `rf_target` (target accel, snapping, symmetry, cleanup ops), `rf_sources` (raycast and visibility), `rf_undo`, `rf_normalize` (unit-box rescaling), `rf_spaces` (2D/3D projection), `rf_drawing`, `rf_ui*` (custom UI), `rf_blender_save` (auto-save and recovery), `rf_blender_objects` (source/target discovery), `rf_tools` (tool switching), `rf_keymapsystem`, `rf_helpsystem`, `rf_piemenu`, `rf_grease`, `rf_instrument`, `rf_updatersystem`. |
| Mesh layer | `retopoflow/rfmesh/` | 3,398 | `RFMesh`, `RFSource`, `RFTarget` (BMesh ownership, BVH, KD-tree, plane crawling, selection, loops, symmetry). `rfmesh_wrapper.py` holds `RFVert`, `RFEdge`, `RFFace` (world-space wrappers) and `RFEdgeSequence`. `rfmesh_render.py` builds GPU batches. |
| Tool base and widgets | `retopoflow/rftool.py`, `rfwidget.py`, `rfwidgets/` | ~1,300 | `RFTool` (auto-registry, per-tool FSM, event decorators). Widgets: brush falloff, brush stroke, line cut, select box, default, hidden. |
| Tools | `retopoflow/rftool_*/` | ~10,300 | Ten tools (Section 15). Each has an `*_options.html` UI file except Loops. |
| Config | `config/options.py`, `config/keymaps.py` | 1,450 | `Options` (JSON file in the add-on root), `SessionOptions` (JSON in a `bpy.data.texts` datablock inside the .blend), `Themes`, `Visualization_Settings`, default keymaps plus a custom-keymap JSON. |
| Framework | `addon_common/` (git submodule `CGCookie/addon_common`) | ~24,000 | **CookieCutter** modal framework; a retained-mode HTML/CSS UI engine (`ui_core_*`, `ui_document`, `ui_styling`, markdown); `gpustate` and `drawing` (GPU abstraction with legacy `bgl` paths); `maths`, `maths_accel` (`Accel2D`), and `bezier`; `fsm`, `useractions` (custom input mapping), `undostack`, `profiler`, `debug`, `updater_*` (CGCookie updater), and the vendored `ext/png.py`, `ext/apng.py`, `ext/termcolor.py`. |
| Dev scripts | `scripts/`, `addon_common/scripts/`, `Makefile`, `hive.json` | – | Packaging, doc conversion, legacy Blender 2.80–2.82 download scripts (these use `wget`). |
| Docs | `help/*.md`, `docs/`, `docs_config/` | – | In-app help (markdown with keymap templates) and the website build. |

## 2. Entry points and registration

- `__init__.py` defines `register()` and `unregister()` as no-ops when `bpy.app.background` is true. **[RUNTIME]** In a headless run the top-level import succeeded and `register` was a no-op, so **the add-on cannot be registered in background tests as shipped**.
- `blenderregister.py` wraps all imports in `try/except`. On failure it registers a fallback "RetopoFlow (broken)" panel instead.
  - **[CODE] Bug:** that fallback runs `from .addon_common.common.utils import normalize_triplequote`, which resolves to `retopoflow.addon_common`. No such package exists; the correct path is `..addon_common`. So the error path itself raises, and the add-on fails to register with an unhelpful traceback.
- Registration list `RF_classes` is filled through the `@add_to_registry` decorator.
  - One start operator is created per tool: `cgcookie.retopoflow_<tool>`, with `bl_options = {'REGISTER','UNDO','BLOCKING'}`.
  - The UI is a popover appended to `VIEW3D_MT_editor_menus`.
- No `AddonPreferences`, keymap registration (`wm.keyconfigs.addon`), `WorkSpaceTool`, property groups, or `bpy.app.handlers` are used, apart from one `load_post` handler for auto-save recovery.

## 3. Blender version compatibility

| Item | Finding |
|---|---|
| Declared minimum | The manifest says **4.2.0**. The zip's `bl_info` says (3,6,0); Blender regenerates it from the manifest when installed. README says "3.6 or later". These are inconsistent. |
| Version gates | 20 checks on `bpy.app.version`, plus `blender_version_wrapper` dispatch in `addon_common/common/{blender,drawing,gpustate,decorators}.py`. Many remaining branches target 2.7x and 2.8x (dead code). |
| GPU | `gpustate.py` picks `bgl` for versions below 3.4 and the `gpu` module from 3.4 on. Shaders are custom GLSL files in `addon_common/common/shaders/*.glsl`, preprocessed and compiled through `GPUShaderCreateInfo`, which is the modern path. The `bgl` code paths remain but are not used on 4.2 and later. |
| **Python 3.13 (Blender 5.x)** | **[RUNTIME][STATIC]** `@classmethod @property` chaining no longer works in Python 3.13. Two places use it: `RFTool.icon_id` (`retopoflow/rftool.py:238`) and `SessionOptions.data` (`config/options.py:1103`). In Blender 5.2.3, `RFTool.icon_id` and every start operator's `icon_id` evaluate to a **bound method instead of an int**. `blenderregister.py:682` passes it as `icon_value=` in the reachable `draw_start_edit` path, which shows the tool buttons when a valid target is in Edit Mode. A UILayout integer argument cannot accept a method, so the tool-button row is expected to raise `TypeError` there. That draw call itself was not executed, because it requires a live UI. `SessionOptions.data` has no callers. |
| Extension policy | Network code exists (`urllib.request` in the updater) but the manifest declares no `permissions = ["network"]`. The code never checks `bpy.app.online_access`. Option, keymap, debug, log, profiler and instrument files are written **into the add-on folder**: `Options.save_options_to_user = False`, `DeepDebug` writes to `Path(__file__).parent.parent.parent`. The extension folder may be replaced on update, so these files are lost and user settings do not survive reinstalls. |
| Folder name | `is_addon_folder_valid()` warns when the package path contains non-alphanumeric characters, unless installed as `bl_ext.*`. The `retopoflow-master` folder from the GitHub zip triggers this warning. |

## 4. Tool architecture and modal operator architecture

```
Blender operator (cgcookie.retopoflow_*)  ──►  CookieCutter (Operator + 7 mixins)
   invoke(): adds modal handler and returns RUNNING_MODAL
   modal(): stage machine  prestart → start-when-ready → init internals → start() → init UI → main loop
   main loop: UI document events → navigation pass-through → update() → FSM update → redraw
RetopoFlow (17 mixins) : one giant "context" object (self.rfcontext for tools)
   FSM states: loading, main, quick switch, action handler, rotate selected, scale selected,
               smart selection painting, move
RFTool subclasses (singleton per tool, own FSM, own DrawCallbacks, rfwidgets)
   event hooks: init, reset, timer, target change, view change, mouse move/stop, new frame,
                quickselect/quickswitch start; filters once_per_frame, not_while_navigating
```

- **One modal operator takes over the whole session.** It hides Blender panels and headers, darkens other regions, sets the status-bar text, and stores and restores about 40 Blender settings through `StoreRestore` (`addon_common/common/blender.py:57`).
- Tools are not Blender tools. They are Python classes switched inside the modal (`rf/rf_tools.py`). Tool order is hard-coded by import order.
- **[CODE]** `CookieCutter.modal_mainloop` returns `{'FINISHED'}` only when `_done == 'finish'`. `done()` never sets `'finish'`; it sets `'commit'`, `'cancel'` or `'bail'`. So the operator **always ends CANCELLED**. Blender's operator undo (`bl_options UNDO`) is therefore never used. RF compensates with explicit `bpy.ops.ed.undo_push("RetopoFlow Entry"/"Exit")`.
- **[CODE]** In an emergency bail (an exception during loading), `modal_maindone` returns before `end()`. UI settings are restored by `_cc_ui_end`, but `blender_ui_reset()` is skipped. That skips `teardown_target` (unhiding the target), `end_normalize` (undoing the object rescale) and `unmark_sources_target`. Recovery then depends on the `SessionOptions` text block and the manual "Recover: Finish Auto Save Recovery" operator.

## 5. BMesh and mesh data management

- **Sources** (`RFSource.__setup__`): built with `bmesh.from_object(obj, depsgraph)` (evaluated, so modifiers are applied), then triangulated, then a BVH is built lazily. Everything is Python-side, and normals are updated vertex by vertex in Python. Source caching is disabled (`if False:`) because of old crashes in Blender 2.83 and 2.90.
- **Target** (`RFTarget`): built from `bmesh.from_mesh(obj.data)`. Selection is copied in a Python `zip` loop. Before that, `obj.data.validate()` is run on the real mesh, which **modifies user data silently**.
- **Commit path [CODE]:** every time the target version changes, `RFMeshRender.clean()` calls `RFTarget.clean()`, which runs `_clean_mesh()`:
  - `new_mesh = obj.data.copy()`, then `bme.to_mesh(new_mesh)`, then `obj.data = new_mesh`, then `bpy.data.meshes.remove(prev_mesh)`.
  - This creates and deletes a whole Mesh datablock on each edit.
  - **If the target mesh data is shared** (linked duplicates), `meshes.remove` deletes it for every user.
  - Selection is then written back with Python loops.
- **Modifiers [CODE]:** `RFTarget.setup_mirror()` and `setup_displace()` permanently add a **Mirror** modifier and a hidden **Displace** modifier to the target whenever none exists. Nothing in the code base removes them; `modifiers.remove` appears nowhere.
- **Wrappers:** `BMElemWrapper` keeps the target, its transform and the mirror state as **class-level globals** (`BMElemWrapper.wrap(rftarget)`). `RFVert.co` converts world↔local, applies pin, seam and symmetry rules, and silently ignores NaN values. A new wrapper object is created per element access, and `__getattr__` forwards to the BMesh element.
- **Object marking [CODE]:** `mark_sources_target()` writes the ID property `obj['RetopoFlow']` onto **every object in `bpy.data.objects`** (all scenes). Writing ID properties to library-linked objects is not allowed.

## 6. Viewport drawing and GPU code

- Three `SpaceView3D` draw handlers (PRE_VIEW, POST_VIEW, POST_PIXEL) are added in `CookieCutter_UI._cc_ui_start` and removed in `_cc_ui_end`. While the session is active, extra POST_PIXEL "darken" handlers are added to every space type.
- `RFMeshRender` builds batches with custom shaders (`bmesh_render_*.glsl`). Pinned, seam, warning, selected and mirrored states are encoded per element. The "split visualization" splits static and dynamic geometry during drags.
- **[CODE]** With `options['async mesh loading'] = True` (the default), the first gather runs in a `ThreadPoolExecutor` that **reads BMesh from worker threads**. BMesh is not thread-safe. A new executor is created per gather and never shut down.
- Hit testing uses a 2D accel (`Accel2D`, a grid bucket of screen-projected elements). An offscreen selection buffer (`draw_selection_buffer`, `GPUOffScreen`) also exists; `devnotes/todo.md` says it is unused for picking.
- **[STATIC][CODE]** `rf_fsm.py` defines `draw_rotate_post2d` twice: once at line 487 for the `rotate selected` state and again at line 577 for `scale selected`. The second definition replaces the first, so **rotate has no on-screen visualization**. `todo.md` lists "general rotate and scale should have viz" as missing.

## 7. Snapping and raycasting

- `rf_sources.raycast_sources_Ray` loops over all sources and calls each `RFSource.raycast` (BVH), with optional back-face pushing (up to 20 retries), NaN and inf guards, and mirror correction.
- Nearest-surface snapping uses `nearest_sources_Point` (BVH `find_nearest`).
- `Tweak` has two modes, `snap` (project at depth, then nearest) and `raycast`.
- Symmetry snapping uses per-plane `Accel2D` structures built from source/plane intersections (`setup_sources_symmetry`).
- **Visibility for selection** (`gen_is_visible`): for every candidate vertex it projects to screen, runs a back-face test, then **raycasts against all sources for occlusion**. This runs whenever the accel is rebuilt, which happens after any view change (after a short navigation delay). On dense targets this is the main source of lag after orbiting.
- **[STATIC][CODE] Bug:** `get_source_snap` and `set_source_snap` refer to the undefined name `RFContext_Sources`, so calling them raises `NameError`. No callers were found, so this is latent dead code.
- Missing compared with RF4: no Blender-native snapping, no feature or edge (CAD) snapping, no screen-space versus world-space choice, no per-object or collection source filter beyond the internal `snap_sources` dictionary, no Alt+B clip-region support.

## 8. Selection systems

- These are implemented inside RF and are not Blender's. They live in `rf_fsm.py` (select all, invert, linked, path, smart paint selection, box select through the `rfwidget_selectbox`) and `rfmesh.py` (`select`, `deselect`, `select_linked`, loop and strip walking).
- Each tool reimplements part of the selection logic: `select single`, `select paint`, `select smart`.
- Symmetry: geometry on the mirrored side cannot be selected (`faq.md`).
- No loop delimiters, no Blender selection-mode sync during the session, no lasso.

## 9. Undo and redo

- `rf/rf_undo.py` with `addon_common/common/undostack.py`. Each push stores `copy.deepcopy(self.rftarget)`, which re-runs `RFTarget.__setup__` with `bme.copy()`, plus grease marks and the active tool. The default depth is 100.
- **[CODE] Cost:** every undo step is a full copy of the target BMesh. `__setup__` also re-runs the NaN scan and `obj.data.validate()` on the real mesh each time.
- `undo_repush` (used by Strokes) works as pop+push: a restore followed by a fresh deepcopy, which is 2 copies.
- **[CODE] Bug:** `UndoStack.break_repeatable` assigns to a `namedtuple` field. Namedtuples are immutable, so this raises `AttributeError`. It has no callers, so it is latent.
- The internal history is **discarded when RF exits** (`undo_clear` in `end()`). Blender's history only gets the "Entry" and "Exit" steps.

## 10. Tool switching and state management

- `rf_tools.py`: `select_rftool`, `quick_select_rftool`, `quick_restore_rftool`.
- **[CODE] Bug:** `select_rftool` sets `self.rftool_return = None`, a typo for `_rftool_return`, and returns `None`. `quick_restore_rftool` checks `if self.select_rftool(...)`, which is never true. As a result, after a quick-switch return, `_rftool_return` is never cleared and the status bar keeps showing "A → B". Severity is low.
- State lives on one object (`RetopoFlow`, 17 mixins) plus class-level globals: `RFTool.rfcontext`, `BMElemWrapper.*`, `Globals.drawing/ui_document`, and `RetopoFlow.instance`. Only one session can exist at a time.

## 11. Source object handling

- A source is any visible mesh that is not the active object, with polygons, outside local view (`rf_blender_objects.is_valid_source`). Curves and NURBS are not supported.
- **[CODE] Source objects are modified during the session:**
  - `rf_normalize._normalize_set` rescales `matrix_world` of **all sources and the target** into a "unit box" of 10 units.
  - It also rescales the view distance and clip distances and sets the scene unit scale to 1.0.
  - Restoring uses the **average** of the per-axis ratios. A non-uniform result is therefore not restored exactly.
  - Children whose parent is also a source get the transform applied twice.
  - After a crash the objects stay scaled until recovery runs.
  - This directly conflicts with the rule "never silently modify source objects".
- `done_sources` calls `obj.to_mesh_clear()`, but source data came from `bmesh.from_object`, so the call does nothing. It is harmless.

## 12. Preferences and UI architecture

- There is no Blender `AddonPreferences`. All settings live in `config/options.py` (`Options.default_options`, about 300 keys) and are stored in `RetopoFlow_options.json` in the add-on folder.
- Per-.blend state is a hidden text datablock (`SessionOptions`).
- The UI is a custom HTML/CSS engine: `retopoflow/html/*.html`, `rftool_*/<tool>_options.html`, `addon_common/common/config/ui_defaultstyles.css`, with fonts bundled in `addon_common/common/fonts`. It draws in POST_PIXEL inside the modal. None of it is Blender UI (no Panels, no tool header, no N-panel, no redo panel).
- Keymaps are a custom system (`config/keymaps.py` plus `useractions.ActionHandler`) with their own editor dialog, separate from Blender's keymap.
- There is a pie menu (`rf_piemenu.py` with `html/pie_menu.html`) and a help system that renders the `help/*.md` files.

## 13. Existing automated tests

- **None.** There is no test directory, no CI workflows (`.github` only holds issue templates), and no fixtures.
- `addon_common/scripts/speedtest.py` (24 lines) is a manual micro-benchmark.
- **[RUNTIME] Headless testability (Blender 5.2.3 `-b --factory-startup`):**
  - These modules import successfully: `addon_common.common.maths`, `maths_accel`, `bezier`, `undostack`.
  - These fail with `AttributeError: 'NoneType' object has no attribute 'get_dpi_mult'`: `config.options` and everything that depends on it (`rfmesh`, `rftool`, `retopoflow`). The failure is an import-time dependency on the GPU `Drawing` singleton through the UI module chain.
  - So **no geometry or tool code can currently be exercised headless.** Only pure-math modules can be tested.

## 14. External dependencies and licenses

| Item | License or status |
|---|---|
| RetopoFlow code | **GPL-3.0-or-later** (`RetopoFlow.LICENSE` and file headers). The manifest says `GPL-2.0-or-later`, which is **inconsistent**. |
| Non-code assets (icons, help and doc images; whether the HTML/CSS UI files count as "code" is not stated) | "Property of CG Cookie Inc … may not be distributed … unless granted permission" (`RetopoFlow.LICENSE`). This **restricts redistribution** of a modified build that keeps those assets. Matcaps and fonts carry their own licenses (below). |
| `addon_common` (CookieCutter) | GPL-3 (`addon_common/CookieCutter.LICENSE`). |
| `ext/png.py` (PyPNG), `ext/apng.py`, `ext/termcolor.py` | MIT. |
| Fonts | DejaVu Sans Mono, Droid Sans and Serif, Open Sans. Licenses bundled. |
| Matcaps | CC0 or public domain (`matcaps/license.txt`). |
| Runtime third-party Python packages | None. Only stdlib plus `bpy`, `bmesh`, `mathutils`, `gpu`, `blf`. `wget` is imported only by the legacy `scripts/download_b28*.py` dev scripts. |
| RetopoFlow 4 source | **Not in this zip.** Reusing any RF4 code would need its own license check. The RF4 docs pages are used only as a behavioral reference. |

---

## 15. Feature inventory (RF 3.4.11, from code) compared with RF 4.2.1 (from official docs)

| Tool | Real implementation files | RF3 capabilities (verified in code) | Main RF 4.2.1 behaviors absent in RF3 |
|---|---|---|---|
| **Select** | `rftool_select/select.py` | Single, box, linked and invert selection; move; options for geometry type and automerge | Blender-native selection paradigm, lasso, loop delimiters, fallback to active selection tool |
| **PolyPen** | `rftool_polypen/polypen.py`, `polypen_insert.py` | Insert modes Tri/Quad, Quad-Only, Tri-Only, Edge-Only (no Vertex-only mode); previs; automerge; move; knife-like insert into edges | Vertex-only mode, multi-face knife with quad junctions and constraints, curve handles, Tweak Loops, extrude vs. knife heuristics, native transform |
| **PolyStrips** | `rftool_polystrips/polystrips*.py` | Stroke to quad strip, Bézier handle editing, rotate and scale strips, segment count (`increase/decrease count`), max strips limit | Size methods (Snapped, Brush, Fixed), Split Angle, attaching to boundaries, closed strips (RF3 added these in 3.4.5), redo-panel parameters, proportional editing |
| **Strokes** | `rftool_strokes/strokes*.py` | Create strip and cycle; extrude cycle, U (C-shape), L, equals; span modes Brush Size and Fixed; automerge and snap | **T-strip is a stub** (`extrude_t` only shows "not handled, yet"); no I-strip, Equals Loop or T Loop; count methods Average and Length missing; Extrapolation, Smoothing, Spacing, Circle missing; curve handles missing |
| **Contours** | `rftool_contours/contours*.py` | Plane cut by walking source faces (`plane_intersection_crawl`), fill between loops, change count, rotate plane and rotate screen, grab | Fast and SDF methods, Refinement, Curvature and Space Evenly, cuts setting, twist hotkey, Tweak Loops |
| **Patches** | `rftool_patches/patches.py` | Fills only L, parallel (equal counts), C (equal counts) and rectangle (equal opposite counts); angle-based corners; previz | Corner verts to quad, Straight-edge stepping, Holes, Lofts, mismatched-count Solutions and Offsets, n-gon or triangle fallback, pole control points, Auto Fill operator |
| **Tweak** | `rftool_tweak/tweak.py` | Grab-type brush (radius, falloff, strength), 4 presets, masks for boundary, symmetry, occluded and selected; snap or raycast mode | Nudge, Nudge Loops, Pinch/Magnify, Corners, Seams, Sharps and Creases masks, island limiting, pen pressure, crease-based pins |
| **Relax** | `rftool_relax/relax.py` | Force-based 3D relax with options for edge length, face radius, face sides, face angles, straight edges and flipped-face correction; presets; masks. **The '2D' algorithm is an empty stub** (`relax_2d(): pass`), but it is not exposed in the HTML UI. | RK4, Auto substeps, Laplacian smoothing, Equalize Faces, pen pressure, standalone Relax operator |
| **Knife** | `rftool_knife/knife*.py` | Separate tool: click-to-cut across edges, automerge, snap distance | RF4 merges knife into PolyPen (loop cuts, junctions, constraints) |
| **Loops** | `rftool_loops/loops*.py` | Insert edge loop, slide loop or strip, select loops; no options UI | RF4 has no Loops tool; loop sliding becomes "Tweak Loops" inside other tools |
| **Global ops** | `rf/rf_target.py`, `rf/rf_fsm.py` | Push-and-snap, remove doubles, flip and recalculate normals, smooth edge flow, pin and unpin, mark and clear seam, hide and reveal, rotate and scale selected, rip (single edge only) | RF4 operators Auto Fill, Relax, Even, Twist Loops, Edit as Curve, Mesh Cleanup (presets), Rotate Topology, Diamond Bevel, Adjust Loop Count; all usable outside RF mode |

**Architecture gap.** RF 4.x documents its tools as integrated into the **Edit Mode toolbar**, with Blender settings swapped and restored per tool, Blender's retopology overlay, native redo panels, status-bar hints, and Blender selection and transform. RF3 is a **separate, self-contained modal mode** with its own UI, undo, keymaps and drawing. This is the main obstacle to modernization (Section 16).

## 16. Architectural problems blocking modernization toward RF 4.2.1

1. **Monolithic modal session (CookieCutter plus a 17-mixin `RetopoFlow`).** Tools cannot run as `WorkSpaceTool`s in Edit Mode, cannot use Blender's tool header, N-panel or redo panel, and cannot coexist with native Edit Mode operators.
2. **Private undo built on full-mesh deep copies.** This does not integrate with Blender undo, costs O(mesh) per step, and loses history on exit. RF4-style operators need Blender's undo through `bl_options={'REGISTER','UNDO'}` with `bmesh.from_edit_mesh` and `bmesh.update_edit_mesh`.
3. **Target round-trip through Object Mode plus Mesh datablock replacement** on each change (`_clean_mesh`). This is incompatible with editing the live Edit Mode BMesh and dangerous with shared mesh data.
4. **Global mutable state:** `BMElemWrapper` class attributes, `RFTool.rfcontext`, `Globals`, `RetopoFlow.instance`. Algorithms cannot be called from standalone operators or tests.
5. **Algorithm code coupled to the UI context.** Tool algorithms call `self.rfcontext.*` (raycast, 2D projection, undo, alerts, options) directly, and `config.options` imports the GPU UI chain at import time. No pure geometry layer exists, so nothing is headless-testable.
6. **Unit-box normalization rewrites object transforms.** Every geometric computation assumes this scaled space. RF4-style operators working in real object space would need this assumption removed.
7. **Custom HTML/CSS UI, custom keymaps and a JSON options store** instead of `AddonPreferences`, `PropertyGroup`, tool keymaps and redo properties.
8. **Snapping and visibility rely on per-vertex Python raycasts** and a Python 2D grid. This does not scale to RF4-style "source object cache", CAD snapping or SDF.

## 17. Dependency map

```mermaid
graph TD
  INIT[__init__.py] --> REG[retopoflow/blenderregister.py]
  REG --> RF[retopoflow/retopoflow.py<br/>class RetopoFlow]
  REG --> CFG[config/options.py + keymaps.py]
  REG --> UPD[updater / updatersystem]
  RF --> CC[addon_common/cookiecutter<br/>CookieCutter modal]
  RF --> MIX[rf/* mixins]
  MIX --> FSM[rf_fsm: states, selection, transforms]
  MIX --> TGT[rf_target: accel, snap, symmetry, cleanup]
  MIX --> SRC[rf_sources: raycast, visibility]
  MIX --> NRM[rf_normalize: object rescale]
  MIX --> UND[rf_undo]
  MIX --> TLS[rf_tools: tool switching]
  MIX --> RUI[rf_ui / alert / pie / help / keymaps]
  MIX --> DRW[rf_drawing]
  MIX --> SAV[rf_blender_save + SessionOptions]
  TLS --> TOOLS[rftool_* x10]
  TOOLS --> RFTOOL[rftool.py RFTool base]
  TOOLS --> WID[rfwidgets/*]
  TOOLS -->|self.rfcontext.*| MIX
  TGT --> RFM[rfmesh/rfmesh.py RFTarget]
  SRC --> RFS[rfmesh/rfmesh.py RFSource]
  RFM --> WRAP[rfmesh_wrapper: RFVert/Edge/Face<br/>class-level globals]
  DRW --> REND[rfmesh_render: GPU batches, threads]
  UND --> USTK[addon_common undostack + deepcopy RFTarget]
  CC --> UICORE[addon_common ui_core*/ui_document HTML-CSS]
  CC --> GPUST[addon_common gpustate/drawing]
  CFG --> UICORE
  RUI --> UICORE
  REND --> GPUST
  TGT --> ACC[addon_common maths_accel Accel2D]
  RFM --> MATHS[addon_common maths / bezier]
  TOOLS --> MATHS
  NRM -->|writes matrix_world| BLOBJ[(Blender source + target objects)]
  RFM -->|to_mesh + meshes.remove| BLOBJ
```

The key coupling is that **every tool depends on the whole `RetopoFlow` context** through `self.rfcontext`, and **`config.options` depends on the UI/GPU chain**. Those two edges are what make the code impossible to test headless and impossible to reuse in standalone operators.

## 18. Known technical debt

- 45 bare `except:` clauses (AST count) and 106 `except` or `except Exception` blocks in total. Errors are often swallowed, for example in `RFMeshRender.clean`.
- 43 TODO, FIXME, HACK or XXX markers in `retopoflow/`. `devnotes/todo.md` lists release blockers: "remove sprint and debug calls", "general rotate and scale need updated".
- Dead branches: `if False:` blocks (source cache, `draw_start_edit`), 2.7x and 2.8x version wrappers, the `bgl` code path, and the CG Cookie updater (about 4,700 lines; removed from the menu, and the changelog says it "does not work with recent Blender versions").
- Duplicated logic: per-tool copies of `filter_edge_selection` in Contours, Patches and Loops; per-tool selection handling; duplicate panel classes in `blenderregister.py`; Tweak and Relax preset blocks.
- The `RFMeshRender` thread pool is not shut down and reads BMesh off the main thread.
- Version metadata drift: `bl_info` (3,6,0) versus the manifest (4.2.0), changelog ends at 3.4.9 while the version is 3.4.11, and the license mismatch.

## 19. Blender API compatibility risks

| Risk | Where | Status |
|---|---|---|
| `@classmethod @property` broken in Python 3.13 (Blender 5.x) | `rftool.py:238`, `options.py:1103`, used at `blenderregister.py:466/682/995` | **[RUNTIME] confirmed:** evaluates to a method in Blender 5.2.3 |
| Custom GLSL through `GPUShaderCreateInfo` | `addon_common/common/shaders`, `gpustate.gpu_shader` | Works on OpenGL (the current backend). Not verified on the Vulkan backend. |
| `bgl` import paths | `gpustate.py` | Unused at version 3.4 and later, but kept. `bgl` was removed from recent Blender. |
| Writes to the extension folder | `options.py`, `keymaps.py`, `deepdebug.py`, `rf_instrument`, profiler | Conflicts with extension guidelines; settings lost on update |
| Network use without manifest permission or `online_access` check | `updater_core.py`, `updater_ops.py`, `updater.py` | Extension policy issue |
| ID property writes on all objects, including linked | `rf_blender_objects.mark_sources_target` | Possible exception with linked libraries |
| Region and header manipulation and darkening all spaces | `cookiecutter_ui.region_darken`, `BlenderSettings.panels_hide` | Fragile across UI changes (changelog shows repeated lock-up fixes) |
| `bpy.ops.object.mode_set` and `modifier_add` inside the modal | `retopoflow.py`, `rfmesh.setup_displace` | Context-sensitive operators. They break when the context is not as expected. |

## 20. Critical bugs and stability risks (ranked)

1. **[CODE] Shared mesh deletion:** `RFTarget._clean_mesh` calls `bpy.data.meshes.remove(prev_mesh)` on every edit. If the target's mesh has other users, it is removed from them too. `rfmesh.py`, `_clean_mesh`.
2. **[CODE] Source objects are rescaled** (`rf_normalize`). Restoring uses the averaged ratio, parented sources get the transform twice, and after a crash or emergency bail the objects stay scaled until manual recovery.
3. **[RUNTIME] Python 3.13 `icon_id`:** the start-tool buttons in the header popover receive a method as `icon_value` on Blender 5.x.
4. **[CODE] Emergency bail skips `end()`:** the target stays hidden, sources stay scaled, and objects stay marked.
5. **[CODE] Permanent modifier injection:** Mirror and Displace are added to the target and never removed.
6. **[CODE] `obj.data.validate()` on the user's target** at setup and on every undo push. This silently changes the user's mesh.
7. **[CODE] Thread-unsafe BMesh reads** during async render gathering.
8. **[CODE] Undo memory:** up to 100 full BMesh copies.
9. **[CODE] The broken fallback panel import** in `blenderregister.py` hides the real install error.
10. **[STATIC] Rotate visualization shadowed** by the duplicate `draw_rotate_post2d`.
11. **[CODE] `select_rftool` typo** (`rftool_return`), so the quick-switch status is not cleared.
12. **[STATIC] Latent:** undefined `RFContext_Sources` and immutable `namedtuple` mutation in `break_repeatable`.

## 21. Testing environment report

| Check | Result |
|---|---|
| Local Python | 3.13.14 (Windows Store build). No `pyflakes` or `ruff` installed. |
| Static checks run | AST-based checker (`compile` under 3.13 plus custom rules) over 151 files: 0 syntax errors, 0 SyntaxWarnings, 1 duplicate method, 2 classmethod-property uses, 45 bare excepts, 2 undefined-name references. |
| Blender binary | `D:\SteamLibrary\steamapps\common\Blender\blender.exe`, version 5.2.3 LTS, Python 3.13.13 |
| Blender background run | Executed (`-b --factory-startup --python`) on a throwaway copy of the source. Only pure-math modules import. Everything that depends on `config.options` fails (Section 13). The add-on's `register()` is a no-op in background mode. |
| Live Blender (MCP connection) | Read-only inspection only: version, extension path, module attributes. **RetopoFlow was not started and no scene data was changed.** |
| Interactive viewport tests | Not run. |
| Manual visual verification | Not done. |

Consequence: Milestone 1 should first make the core testable headless. Before that is done, no topology test of an RF3 tool can run automatically.

## 22. Recommended modernization order

This order is grounded in the gaps above. Each step leaves RF3 working.

1. **Project baseline:** a real repository with git, the folder renamed to `retopoflow`, and a test harness (pure-Python unit tests plus a `blender -b` runner with mesh-integrity checks: counts, boundary and non-manifold edges, duplicate verts, degenerate faces, normals).
2. **Safety and compatibility fixes (no behavior change):**
   - Fix the Python 3.13 `icon_id` and `data` properties, the shared-mesh removal, the fallback import, the duplicate rotate draw, and the `select_rftool` typo.
   - Restore state on emergency bail.
   - Stop the per-undo `validate()`.
   - Make the async gather main-thread-safe or turn it off.
   - Move user files to `extension_path_user` and fix manifest permissions and license.
3. **Decouple a headless geometry core:** remove the import-time GPU dependency from `config.options`, and give the core explicit context objects instead of `BMElemWrapper` and `RFTool` globals, so algorithms (relax, patches solving, strokes bridging, contours cutting) can run on a plain BMesh and be unit-tested.
4. **Native Edit Mode shell (pilot):** one RF4-style `WorkSpaceTool` (PolyPen) working directly on `bmesh.from_edit_mesh` with Blender undo and snapping, built **alongside** the RF3 mode rather than replacing it. Settings swap and restore per tool.
5. **Standalone operators** that reuse the core and work outside any mode: Relax, Mesh Cleanup, Auto Fill/Patches solver, Even, Twist Loops, Rotate Topology.
6. **Port the remaining tools** to the native shell, one milestone each: PolyStrips, Strokes, Contours (Walk first, then Fast and SDF), Patches, Tweak and Relax brushes. Fold Knife into PolyPen and Loops into Tweak Loops.
7. **Snapping upgrades:** source object cache, a source filter by object or collection, screen versus world space, CAD and feature snapping, Alt+B clip respect.
8. **Retire the RF3 mode** only after feature parity is tested. Remove the normalization, the private undo and the custom HTML UI at that point.

## 23. Files likely to require changes in later milestones

- **Packaging and compat:** `__init__.py`, `blender_manifest.toml`, `retopoflow/blenderregister.py`, `retopoflow/rftool.py`, `config/options.py`, `config/keymaps.py`, `addon_common/terminal/deepdebug.py`, `retopoflow/rf/rf_instrument.py`, `addon_common/common/profiler.py`.
- **Core safety:** `retopoflow/rfmesh/rfmesh.py` (`RFTarget._clean_mesh`, `__setup__`, `__deepcopy__`, `setup_mirror`, `setup_displace`), `retopoflow/rfmesh/rfmesh_render.py`, `retopoflow/rf/rf_normalize.py`, `retopoflow/rf/rf_blender_objects.py`, `retopoflow/retopoflow.py`, `addon_common/cookiecutter/cookiecutter_modal.py`, `retopoflow/rf/rf_undo.py`, `addon_common/common/undostack.py`, `retopoflow/rf/rf_tools.py`, `retopoflow/rf/rf_fsm.py`, `retopoflow/rf/rf_sources.py`.
- **Decoupling:** `retopoflow/rfmesh/rfmesh_wrapper.py`, `retopoflow/rf/rf_target.py`, `retopoflow/rf/rf_spaces.py`, `addon_common/common/maths_accel.py`, the `ui_core*` import chain reached from `config/options.py`.
- **Tools:** every `retopoflow/rftool_*/*.py`. Especially `rftool_strokes/strokes_insert.py` (T-strip stub and missing stroke types), `rftool_patches/patches.py` (solver), `rftool_relax/relax.py` (stub 2D, missing methods), `rftool_contours/contours_ops.py` and `contours_utils.py` (methods), `rftool_polypen/polypen_insert.py` (knife merge).
- **New modules (later):** a native tool package (WorkSpaceTool definitions, keymaps, tool settings `PropertyGroup`s), standalone operators, tests (`tests/unit`, `tests/blender`).

---

## Completion report

1. **Implemented features:** none (audit only, by design).
2. **Modified files:** none in the project. Created this report, plus helper scripts outside the project: `scratchpad/tools/static_check.py` and `scratchpad/tools/bg_probe.py`.
3. **Architectural decisions:** none made. Section 22 is a recommendation only.
4. **Tests actually executed:**
   - AST static checker under Python 3.13.14.
   - Headless Blender 5.2.3 import and smoke probe on a throwaway copy.
   - Read-only attribute inspection of the installed RF 3.4.11 in the user's running Blender 5.2.3.
   - Byte-compare of the installed extension against the zip.
5. **Test results:** as listed in Sections 13, 19 and 21. The RF3 tools themselves were not executed.
6. **Known limitations of this audit:**
   - No interactive RF session was run.
   - Tool behavior was established by reading code and docs, not by use.
   - The `TypeError` from `icon_value` is inferred from the confirmed attribute type and was not observed in a drawn panel.
   - RF4 behavior comes from the docs only. The RF4 source was not inspected.
7. **Remaining bugs:** Section 20. None fixed.
8. **Git commit:** none. The source is not yet in a repository.
9. **Status:** **COMPLETE**. All 14 inspection areas and all deliverables are covered. The project was not modified.
