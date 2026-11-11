"""U: architecture rules from docs/architecture/ARCHITECTURE.md, checked on module-level imports.

These guard module ownership and dependency direction. Imports inside functions are
deferred and do not count (they cannot create import-time cycles).
"""

import unittest

from tests.common.import_graph import build_graph, strongly_connected_components

# The only accepted import cycle: the addon_common HTML/CSS UI engine, which imports itself
# through addon_common/common/__init__.py. It is self-contained and will be retired with the
# RF3 modal UI; it must not grow and nothing outside it may join it.
ACCEPTED_CYCLES = [sorted([
    'addon_common.common', 'addon_common.common.drawing', 'addon_common.common.fontmanager',
    'addon_common.common.ui_core', 'addon_common.common.ui_core_content', 'addon_common.common.ui_core_dirtiness',
    'addon_common.common.ui_core_draw', 'addon_common.common.ui_core_elements', 'addon_common.common.ui_core_fonts',
    'addon_common.common.ui_core_layout', 'addon_common.common.ui_core_markdown', 'addon_common.common.ui_core_properties',
    'addon_common.common.ui_core_style', 'addon_common.common.ui_core_utilities', 'addon_common.common.ui_draw',
    'addon_common.common.ui_linefitter', 'addon_common.common.ui_styling',
])]

UI_GPU = ('addon_common.cookiecutter', 'addon_common.common.drawing', 'addon_common.common.gpustate',
          'addon_common.common.fontmanager', 'addon_common.common.ui_')


def under(m, *prefixes):
    return any(m == p or m.startswith(p + '.') or (p.endswith('_') and m.startswith(p)) for p in prefixes)


class TestArchitecture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = build_graph()

    def violations(self, src, dst):
        return sorted(f'{s} -> {d}' for s in self.g if src(s) for d in self.g[s] if dst(d))

    def test_no_new_import_cycles(self):
        self.assertEqual(strongly_connected_components(self.g), ACCEPTED_CYCLES)

    def test_addon_common_is_a_generic_library(self):
        """addon_common never imports RetopoFlow configuration or code."""
        self.assertEqual(self.violations(lambda s: under(s, 'addon_common'),
                                         lambda d: under(d, 'config', 'retopoflow')), [])

    def test_config_does_not_import_retopoflow(self):
        self.assertEqual(self.violations(lambda s: under(s, 'config'), lambda d: under(d, 'retopoflow')), [])

    def test_mesh_data_layer_is_independent_of_tools_ui_and_drawing(self):
        """rfmesh data modules (not rfmesh_render, the drawing owner) import no RF context, tools, UI or GPU."""
        data = lambda s: under(s, 'retopoflow.rfmesh') and s != 'retopoflow.rfmesh.rfmesh_render'
        higher = lambda d: (under(d, 'retopoflow.rf', 'retopoflow.rftool', 'retopoflow.rfwidget', 'retopoflow.rfwidgets',
                                  'retopoflow.retopoflow', 'retopoflow.blenderregister', 'retopoflow.rfmesh.rfmesh_render')
                            or d.startswith('retopoflow.rftool_') or under(d, *UI_GPU))
        self.assertEqual(self.violations(data, higher), [])

    def test_mesh_io_has_no_addon_dependencies(self):
        """rfmesh/mesh_io.py depends on bpy/bmesh only, so it stays reusable by future native tools."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.mesh_io']), [])

    def test_source_query_has_no_addon_dependencies(self):
        """rfmesh/source_query.py (source geometry query engine) depends on bpy/mathutils only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.source_query']), [])

    def test_snapping_depends_only_on_source_query(self):
        """rfmesh/snapping.py builds on the source query engine and nothing else in the add-on."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.snapping']), ['retopoflow.rfmesh.source_query'])

    def test_selection_has_no_addon_dependencies(self):
        """rfmesh/selection.py (selection semantics) depends on bmesh/mathutils only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.selection']), [])

    def test_stroke_ops_dependencies(self):
        """rfmesh/stroke_ops.py (Strokes) builds on mesh_ops and strip_ops only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.stroke_ops']),
                         ['retopoflow.rfmesh.mesh_ops', 'retopoflow.rfmesh.strip_ops'])

    def test_strip_ops_dependencies(self):
        """rfmesh/strip_ops.py (PolyStrips) builds on mesh_ops only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.strip_ops']), ['retopoflow.rfmesh.mesh_ops'])

    def test_topology_check_dependencies(self):
        """rfmesh/topology_check.py (HOTFIX 13A shared validation) builds on mesh_ops only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.topology_check']), ['retopoflow.rfmesh.mesh_ops'])

    def test_tweak_brush_dependencies(self):
        """rfmesh/tweak_brush.py (M16 Tweak brush core) builds on mesh_ops and selection only."""
        deps = sorted(self.g['retopoflow.rfmesh.tweak_brush'])
        self.assertTrue(set(deps) <= {'retopoflow.rfmesh.mesh_ops', 'retopoflow.rfmesh.selection'}, deps)

    def test_relax_solver_dependencies(self):
        """rfmesh/relax_solver.py (M17 Relax engine) builds on the shared brush core (tweak_brush) only."""
        deps = sorted(self.g['retopoflow.rfmesh.relax_solver'])
        self.assertTrue(set(deps) <= {'retopoflow.rfmesh.tweak_brush'}, deps)

    def test_curve_handles_dependencies(self):
        """rfmesh/curve_handles.py (M19 shared curve handle core) builds on helper_ops only."""
        deps = set(self.g['retopoflow.rfmesh.curve_handles'])
        self.assertTrue(deps <= {'retopoflow.rfmesh.helper_ops'}, sorted(deps))

    def test_regional_dependencies(self):
        """rfmesh/regional.py (Regional Auto Retopo core) consumes the shared cores only: no own solver / validation."""
        deps = set(self.g['retopoflow.rfmesh.regional'])
        self.assertTrue(deps <= {'retopoflow.rfmesh.helper_ops', 'retopoflow.rfmesh.patch_solver', 'retopoflow.rfmesh.cleanup'}, sorted(deps))

    def test_statusbar_dependencies(self):
        """rf/rf_statusbar.py (M21 contextual status bar) reads options only; it never touches the mesh."""
        deps = set(self.g['retopoflow.rf.rf_statusbar'])
        self.assertTrue(deps <= {'config.options'}, sorted(deps))

    def test_cleanup_dependencies(self):
        """rfmesh/cleanup.py (M20 cleanup / repair core) builds on the shared mesh, relax and patch cores only."""
        deps = set(self.g['retopoflow.rfmesh.cleanup'])
        self.assertTrue(deps <= {'retopoflow.rfmesh.mesh_ops', 'retopoflow.rfmesh.relax_solver', 'retopoflow.rfmesh.patch_solver'}, sorted(deps))

    def test_helper_ops_dependencies(self):
        """rfmesh/helper_ops.py (M18 standalone operators) builds on the shared cores only."""
        deps = set(self.g['retopoflow.rfmesh.helper_ops'])
        allowed = {'retopoflow.rfmesh.' + m for m in ('mesh_ops', 'contour_ops', 'relax_solver', 'patch_solver',
                                                       'topology_check', 'tweak_brush')}
        self.assertTrue(deps <= allowed, sorted(deps - allowed))

    def test_patch_solver_dependencies(self):
        """rfmesh/patch_solver.py (M15 Patch Solver) builds on mesh_ops and topology_check only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.patch_solver']),
                         ['retopoflow.rfmesh.mesh_ops', 'retopoflow.rfmesh.topology_check'])

    def test_contour_ops_has_no_addon_dependencies(self):
        """rfmesh/contour_ops.py (M14 Contours section methods) imports no add-on module."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.contour_ops']), [])

    def test_mirror_viz_has_no_addon_dependencies(self):
        """rfmesh/mirror_viz.py (HOTFIX 13A mirror display geometry) is pure numpy."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.mirror_viz']), [])

    def test_polypen_ops_dependencies(self):
        """rfmesh/polypen_ops.py builds on mesh_ops and selection only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.polypen_ops']),
                         ['retopoflow.rfmesh.mesh_ops', 'retopoflow.rfmesh.selection'])

    def test_tool_lifecycle_has_no_addon_dependencies(self):
        """retopoflow/tool_lifecycle.py (tool lifecycle pattern) is pure Python."""
        self.assertEqual(sorted(self.g['retopoflow.tool_lifecycle']), [])

    def test_overlay_modules_dependencies(self):
        """Overlay roles (config) and overlay logic are pure; the draw registry imports nothing."""
        self.assertEqual(sorted(self.g['config.overlay_theme']), [])
        self.assertEqual(sorted(self.g['retopoflow.overlay']), ['config.overlay_theme'])
        self.assertEqual(sorted(self.g['addon_common.common.draw_registry']), [])

    def test_mesh_ops_has_no_addon_dependencies(self):
        """rfmesh/mesh_ops.py (shared topology operations) depends on bpy/bmesh/mathutils only."""
        self.assertEqual(sorted(self.g['retopoflow.rfmesh.mesh_ops']), [])

    def test_tools_do_not_depend_on_operator_or_registration(self):
        self.assertEqual(self.violations(lambda s: s.startswith('retopoflow.rftool'),
                                         lambda d: under(d, 'retopoflow.blenderregister', 'retopoflow.retopoflow')), [])

    def test_only_rf_tools_knows_concrete_tools(self):
        """Within the RF context, only rf/rf_tools.py (the tool registry owner) imports concrete tools."""
        self.assertEqual(self.violations(lambda s: s.startswith('retopoflow.rf.') and s != 'retopoflow.rf.rf_tools',
                                         lambda d: d.startswith('retopoflow.rftool_')), [])

    def test_tools_do_not_import_each_other(self):
        tool = lambda m: m.split('.')[1] if m.startswith('retopoflow.rftool_') else None
        bad = [v for v in self.violations(lambda s: tool(s) is not None, lambda d: tool(d) is not None)
               if tool(v.split(' -> ')[0]) != tool(v.split(' -> ')[1])]
        self.assertEqual(bad, [])


if __name__ == '__main__':
    unittest.main()
