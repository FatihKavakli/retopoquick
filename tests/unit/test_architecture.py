"""U: architecture rules from docs/architecture/ARCHITECTURE.md, checked on module-level imports.

These guard module ownership and dependency direction. Imports inside functions are
deferred and do not count (they cannot create import-time cycles).

Module names are relative to the add-on root (retopoquick/):
  lib       generic library (math, drawing, GPU state, Blender helpers); knows nothing of the add-on
  config    options, keymaps, names, overlay theme
  geometry  mesh data and the shared mesh cores (no tool context, no UI, no GPU)
  core      the tool context and its parts, tool / widget base classes
  tools     one package per tool
  widgets   the tools' viewport widgets
  ui        toolbar tools and panels
  registration, operators
"""

import unittest

from tests.common.import_graph import build_graph, strongly_connected_components

# No import cycle is accepted (the last one, the former HTML UI engine's, went with it).
ACCEPTED_CYCLES = []

UI_GPU = ('lib.blender_context', 'lib.drawing', 'lib.gpustate', 'lib.fontmanager')
ADDON = ('config', 'core', 'geometry', 'tools', 'widgets', 'ui', 'registration', 'operators')


def under(m, *prefixes):
    return any(m == p or m.startswith(p + '.') for p in prefixes)


class TestArchitecture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = build_graph()

    def violations(self, src, dst):
        return sorted(f'{s} -> {d}' for s in self.g if src(s) for d in self.g[s] if dst(d))

    def test_no_new_import_cycles(self):
        self.assertEqual(strongly_connected_components(self.g), ACCEPTED_CYCLES)

    def test_lib_is_a_generic_library(self):
        """lib never imports the add-on's configuration or code."""
        self.assertEqual(self.violations(lambda s: under(s, 'lib'), lambda d: under(d, *ADDON)), [])

    def test_config_does_not_import_the_addon_code(self):
        self.assertEqual(self.violations(lambda s: under(s, 'config'), lambda d: under(d, *ADDON[1:])), [])

    def test_geometry_is_independent_of_tools_ui_and_drawing(self):
        """geometry modules (not mesh_render, the drawing owner) import no tool context, tools, UI or GPU."""
        data = lambda s: under(s, 'geometry') and s != 'geometry.mesh_render'
        higher = lambda d: under(d, 'core', 'tools', 'widgets', 'ui', 'registration', 'operators',
                                 'geometry.mesh_render', *UI_GPU)
        self.assertEqual(self.violations(data, higher), [])

    def test_mesh_io_has_no_addon_dependencies(self):
        """geometry/mesh_io.py depends on bpy/bmesh only."""
        self.assertEqual(sorted(self.g['geometry.mesh_io']), [])

    def test_source_query_has_no_addon_dependencies(self):
        """geometry/source_query.py (source geometry query engine) depends on bpy/mathutils only."""
        self.assertEqual(sorted(self.g['geometry.source_query']), [])

    def test_snapping_depends_only_on_source_query(self):
        self.assertEqual(sorted(self.g['geometry.snapping']), ['geometry.source_query'])

    def test_selection_has_no_addon_dependencies(self):
        """geometry/selection.py (selection semantics) depends on bmesh/mathutils only."""
        self.assertEqual(sorted(self.g['geometry.selection']), [])

    def test_trace_ops_dependencies(self):
        """geometry/trace_ops.py (Trace) builds on mesh_ops and build_ops only."""
        self.assertEqual(sorted(self.g['geometry.trace_ops']), ['geometry.build_ops', 'geometry.mesh_ops'])

    def test_build_ops_dependencies(self):
        """geometry/build_ops.py (Build) builds on mesh_ops only."""
        self.assertEqual(sorted(self.g['geometry.build_ops']), ['geometry.mesh_ops'])

    def test_topology_check_dependencies(self):
        """geometry/topology_check.py (shared validation) builds on mesh_ops only."""
        self.assertEqual(sorted(self.g['geometry.topology_check']), ['geometry.mesh_ops'])

    def test_sculpt_brush_dependencies(self):
        """geometry/sculpt_brush.py (Sculpt brush core) builds on mesh_ops and selection only."""
        deps = sorted(self.g['geometry.sculpt_brush'])
        self.assertTrue(set(deps) <= {'geometry.mesh_ops', 'geometry.selection'}, deps)

    def test_relax_solver_dependencies(self):
        """geometry/relax_solver.py builds on the shared brush core (sculpt_brush) only."""
        deps = sorted(self.g['geometry.relax_solver'])
        self.assertTrue(set(deps) <= {'geometry.sculpt_brush'}, deps)

    def test_curve_handles_dependencies(self):
        """geometry/curve_handles.py (shared curve handle core) builds on helper_ops only."""
        deps = set(self.g['geometry.curve_handles'])
        self.assertTrue(deps <= {'geometry.helper_ops'}, sorted(deps))

    def test_regional_dependencies(self):
        """geometry/regional.py (Smart Fill core) consumes the shared cores only: no own solver / validation."""
        deps = set(self.g['geometry.regional'])
        self.assertTrue(deps <= {'geometry.helper_ops', 'geometry.patch_solver', 'geometry.cleanup'}, sorted(deps))

    def test_statusbar_dependencies(self):
        """core/parts/statusbar.py (contextual status bar) reads options only; it never touches the mesh."""
        deps = set(self.g['core.parts.statusbar'])
        self.assertTrue(deps <= {'config.options'}, sorted(deps))

    def test_cleanup_dependencies(self):
        """geometry/cleanup.py (cleanup / repair core) builds on the shared mesh, relax and patch cores only."""
        deps = set(self.g['geometry.cleanup'])
        self.assertTrue(deps <= {'geometry.mesh_ops', 'geometry.relax_solver', 'geometry.patch_solver'}, sorted(deps))

    def test_helper_ops_dependencies(self):
        """geometry/helper_ops.py (standalone operators) builds on the shared cores only."""
        deps = set(self.g['geometry.helper_ops'])
        allowed = {'geometry.' + m for m in ('mesh_ops', 'contour_ops', 'relax_solver', 'patch_solver',
                                             'topology_check', 'sculpt_brush')}
        self.assertTrue(deps <= allowed, sorted(deps - allowed))

    def test_patch_solver_dependencies(self):
        """geometry/patch_solver.py builds on mesh_ops and topology_check only."""
        self.assertEqual(sorted(self.g['geometry.patch_solver']), ['geometry.mesh_ops', 'geometry.topology_check'])

    def test_contour_ops_has_no_addon_dependencies(self):
        """geometry/contour_ops.py (Contour section methods) imports no add-on module."""
        self.assertEqual(sorted(self.g['geometry.contour_ops']), [])

    def test_guide_curve_dependencies(self):
        """geometry/guide_curve.py (Contour guide curve) builds on lib/bezier only."""
        self.assertEqual(sorted(self.g['geometry.guide_curve']), ['lib.bezier'])

    def test_guide_strip_dependencies(self):
        """geometry/guide_strip.py (rings and quads along a guide) builds on the curve and the sections."""
        self.assertEqual(sorted(self.g['geometry.guide_strip']), ['geometry.contour_ops', 'geometry.guide_curve'])

    def test_anatomy_dependencies(self):
        """geometry/anatomy*.py (limb frame, elbow sleeve) build on the sections, rings and patterns: no tool, UI or GPU."""
        self.assertEqual(sorted(self.g['geometry.anatomy']), ['geometry.contour_ops', 'geometry.guide_curve'])
        self.assertEqual(sorted(self.g['geometry.anatomy_elbow']),
                         ['geometry.anatomy', 'geometry.anatomy_join', 'geometry.contour_ops', 'geometry.guide_curve', 'geometry.guide_strip', 'geometry.patch_solver'])
        self.assertEqual(sorted(self.g['geometry.anatomy_join']), ['geometry.guide_strip', 'geometry.mesh_ops', 'geometry.patch_solver'])

    def test_mirror_viz_has_no_addon_dependencies(self):
        """geometry/mirror_viz.py (mirror display geometry) is pure numpy."""
        self.assertEqual(sorted(self.g['geometry.mirror_viz']), [])

    def test_draw_ops_dependencies(self):
        """geometry/draw_ops.py builds on mesh_ops and selection only."""
        self.assertEqual(sorted(self.g['geometry.draw_ops']), ['geometry.mesh_ops', 'geometry.selection'])

    def test_lifecycle_has_no_addon_dependencies(self):
        """core/lifecycle.py (tool lifecycle pattern) is pure Python."""
        self.assertEqual(sorted(self.g['core.lifecycle']), [])

    def test_overlay_modules_dependencies(self):
        """Overlay roles (config) and overlay logic are pure; the draw registry imports nothing."""
        self.assertEqual(sorted(self.g['config.overlay_theme']), [])
        self.assertEqual(sorted(self.g['core.overlay']), ['config.overlay_theme'])
        self.assertEqual(sorted(self.g['lib.draw_registry']), [])

    def test_mesh_ops_has_no_addon_dependencies(self):
        """geometry/mesh_ops.py (shared topology operations) depends on bpy/bmesh/mathutils only."""
        self.assertEqual(sorted(self.g['geometry.mesh_ops']), [])

    def test_tools_do_not_depend_on_ui_or_registration(self):
        self.assertEqual(self.violations(lambda s: under(s, 'tools'),
                                         lambda d: under(d, 'registration', 'operators', 'ui')), [])

    def test_only_the_tool_registry_knows_concrete_tools(self):
        """Within the context parts, only core/parts/tools.py (the tool registry owner) imports concrete tools."""
        self.assertEqual(self.violations(lambda s: under(s, 'core.parts') and s != 'core.parts.tools',
                                         lambda d: under(d, 'tools')), [])

    def test_tools_do_not_import_each_other(self):
        tool = lambda m: m.split('.')[1] if m.startswith('tools.') else None
        bad = [v for v in self.violations(lambda s: tool(s) is not None, lambda d: tool(d) is not None)
               if tool(v.split(' -> ')[0]) != tool(v.split(' -> ')[1])]
        self.assertEqual(bad, [])


if __name__ == '__main__':
    unittest.main()
