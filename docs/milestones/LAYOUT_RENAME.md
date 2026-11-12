# Layout and Names: RetopoQuick's Own Structure

Branch `claude/changes` (from `main` after phase 3c).

RetopoQuick no longer runs RetopoFlow's session. Its files, classes and Blender ids still followed RetopoFlow's layout and names, so this change gives it its own.

Decided with the user:
- Rename files, classes and operator ids. RetopoFlow names stay only where saved user data depends on them.
- Delete what RetopoFlow left behind and nothing uses.

## Layout

| Before (`retopoflow/`) | After (`retopoquick/`) |
|---|---|
| `retopoflow/native_core.py` | `core/context.py` |
| `retopoflow/rftool.py`, `rfwidget.py`, `tool_lifecycle.py`, `overlay.py` | `core/tool.py`, `core/widget.py`, `core/lifecycle.py`, `core/overlay.py` |
| `retopoflow/rf/rf_<part>.py` | `core/parts/<part>.py` |
| `retopoflow/rfmesh/` | `geometry/`. Renamed files: `rfmesh.py` → `mesh.py`, `polypen_ops` → `draw_ops`, `strip_ops` → `build_ops`, `stroke_ops` → `trace_ops`, `tweak_brush` → `sculpt_brush` |
| `retopoflow/rftool_<tool>/<tool>.py` | `tools/<display name>/tool.py`: draw, build, trace, contour, patch, sculpt, relax, knife, select. The options panel is `options.html`. |
| `retopoflow/rfwidgets/rfwidget_<x>.py` | `widgets/<x>.py` |
| `retopoflow/native_ui.py`, `html/options_dialog.html` | `ui/interface.py`, `ui/advanced_options.html` |
| `retopoflow/blenderregister.py`, `helper_operators.py` | `registration.py`, `operators.py` |
| `addon_common/common/`, `cookiecutter/` (two files kept), `terminal/`, `ext/termcolor.py` | `lib/` |
| `icons/`, `matcaps/`, `addon_common/common/shaders/` | `assets/icons/` (named after the tools), `assets/matcaps/`, `assets/shaders/` |
| `RetopoFlow.LICENSE`, `CookieCutter.LICENSE` | `licenses/` |

`ui/interface.py` stays one module (toolbar tools, panels, keymap panel). The tests address it as one module; splitting it is a separate change.

## Deleted

| What | Why |
|---|---|
| `docs/`, `docs_config/` | RetopoFlow's website |
| `help/` | Help system texts; the help system was dropped in phase 3c |
| `devnotes/`, `scripts/`, `addon_common/scripts/`, `Makefile*`, `.github/`, `Documentation.txt` | RetopoFlow's build and release tooling |
| `hive.json`, `addon_common/hive/` | The version is now read from `blender_manifest.toml` |
| Fonts, UI images, CSS, `config/retopoflow.html`, `background.jpg` | Used only by the HTML UI engine |
| 19 modules nothing imports | `irc`, `parse`, `metaclasses`, `inspect`, `eventhandler`, `png`, `apng`, the old build scripts |
| `blendermarket.png`, `orange-turbine.png`, `loops-icon.png` | Not used |
| `ui_config` attributes on the tools | Not read since the HTML UI was removed |
| `rf_session_running()` in the helper operators | Always false without the session |

## Names

- **Classes:**
  - `RF*` → `RQ*` (`RQTool`, `RQWidget*`, `RQMesh`, `RQTarget`, `RQSource`, `RQVert` / `RQEdge` / `RQFace`).
  - `RQNative` → `RQToolContext`.
  - `RetopoFlow_<Part>` → `RQContext_<Part>`.
  - `CookieCutter_Blender` / `_Exceptions` → `BlenderContext` / `ContextExceptions`.
  - Tools: `PolyPen` → `DrawTool`, `PolyStrips` → `BuildTool`, `Strokes` → `TraceTool`, `Contours` → `ContourTool`, `Patches` → `PatchTool`, `Tweak` → `SculptTool`, `Relax` → `RelaxTool`, `Knife` → `KnifeTool`, `Select` → `SelectTool`. Their mixins follow the same pattern.
  - The renaming was done on Python name tokens only, so strings were not touched.
- **Operator ids:**
  - `cgcookie.retopoflow_helper_*` → `retopoquick.helper_*`.
  - `cgcookie.retopoflow_autofill` / `_add_mesh` → `retopoquick.autofill` / `add_mesh`.
  - `retopoquick.native_hover` / `native_gesture` / `native_action` / `native_pie_choose` / `session_action` → `retopoquick.hover` / `gesture` / `mesh_action` / `pie_choose` / `tool_action`.
  - Panel and menu ids `*_retopoflow_*` → `*_retopoquick_*`.
- **Module-level names:** `retopoflow_product` / `_files` / `_datablocks` / `_urls` / `_profiler` → `product_info` / `addon_files` / `datablock_names` / `product_urls` / `profiler_enabled`.
- **Files the add-on writes:** `RetopoQuick_options.json`, `RetopoQuick_keymaps.json`, `RetopoQuick_*.txt`.
- **Matcaps:** `light.exr` / `dark.exr`.

### What keeps its old name, and why

- **Internal identifiers stored in the user's settings:**
  - the tool `name` ('PolyStrips')
  - option keys ('polystrips radius')
  - keymap actions ('polystrips tool')

  Renaming them would make saved settings and keymaps unreadable.
- **Variable and attribute names** (`rfcontext`, `rftarget`, `rftool`, ...): outside the chosen scope (files, classes, operators), and they are used in about 1,400 places.
- **Copyright headers of the RetopoFlow / CookieCutter code:** required by the GPL.

## User data

- **Settings files:** settings saved under `RetopoFlow_options.json` / `RetopoFlow_keymaps.json` are copied once to the new names (`config/options.adopt_legacy_file`). The old files are not changed or deleted, and a new file is never overwritten from an old one.
- **Blender shortcuts:** Blender's own user shortcuts to the old operator ids (`cgcookie.retopoflow_*`) are not rewritten. They are Blender's user preferences, and changing them would modify user data. They have to be assigned again (README).

## Other changes

- **Package and version:**
  - The version comes from `blender_manifest.toml` (`tomllib`).
  - `bl_info` and the manifest no longer link to RetopoFlow's documentation and issue tracker.
- **Path helpers:**
  - `lib/blender.get_path_from_addon_root` is one level up from `lib/`.
  - `get_path_from_assets` replaces `get_path_from_addon_common`.
  - Icons are loaded from `assets/icons/`.
- **Architecture test:**
  - The import graph no longer counts `from . import submodule` as a dependency on the package's own `__init__`. The package is already imported by then, so this was never a real dependency.
  - No import cycle is left.
  - The rules use the new layers (`docs/architecture/ARCHITECTURE.md`).
- **Tests:**
  - Module names and file paths follow the layout.
  - Session-era analyses that read deleted files are removed: `global_first_actions` / `conflicts` and the keymap editor check, which no test called. The test for the session's per-tool start operators is removed too.
  - New: `tests/blender/test_settings_files.py`, which checks the file names and the adoption of legacy files.

## Tests (Blender 5.3.0, baseline `layout_rename`)

| Suite | Result |
|---|---|
| U | 115 pass / 1 xfail (one test removed: the session's start operators no longer exist) |
| B | 414 pass / 1 xfail (+3: `test_settings_files`) |
| G | 456 pass / 0 fail (24 suites, every GUI suite) |
