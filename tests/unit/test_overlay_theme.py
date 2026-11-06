"""U: overlay color roles (config/overlay_theme.py, pure Python) and static draw-code checks."""

import ast
import importlib.util
import re
import unittest

from tests.common import ADDON_DIR


def load():
    spec = importlib.util.spec_from_file_location('overlay_theme', ADDON_DIR / 'config' / 'overlay_theme.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestNormalizeColor(unittest.TestCase):
    def setUp(self):
        self.m = load()

    def test_forms(self):
        n = self.m.normalize_color
        self.assertEqual(n((1, 0.5, 0)), (1.0, 0.5, 0.0, 1.0))
        self.assertEqual(n((255, 128, 0, 255)), (1.0, 128 / 255, 0.0, 1.0))
        self.assertEqual(n('#ff8000'), (1.0, 128 / 255, 0.0, 1.0))
        self.assertEqual(n('#FF800080'), (1.0, 128 / 255, 0.0, 128 / 255))
        self.assertEqual(n((-1, 0.2, 0.3, 0.4)), (0.0, 0.2, 0.3, 0.4))      # clamped

    def test_invalid(self):
        n = self.m.normalize_color
        for bad in ('red', '#12345', (1, 2), (1, 2, 3, 4, 5), ('a', 1, 1), (float('nan'), 0, 0), None, 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                n(bad)


class TestOverlayTheme(unittest.TestCase):
    def setUp(self):
        self.m = load()

    def test_every_role_has_a_valid_default(self):
        for role, c in self.m.ROLE_DEFAULTS.items():
            self.assertEqual(len(c), 4, role)
            self.assertTrue(all(0.0 <= x <= 1.0 for x in c), role)

    def test_required_roles_exist(self):
        """Milestone 09: selection, hover, snapping, projection, previews, handles, brush, boundary, errors."""
        for role in ('select', 'mesh', 'highlight', 'snap vertex', 'snap edge', 'snap midpoint', 'projection',
                     'stroke', 'curve handle', 'tweak', 'relax', 'boundary', 'error', 'error text',
                     'set select', 'add select', 'del select', 'symmetry x', 'symmetry y', 'symmetry z'):
            self.assertIn(role, self.m.ROLES)

    def test_precedence_and_problems(self):
        T = self.m.OverlayTheme
        t = T({'select': (55, 160, 255)}, {'select': '#ff0000', 'error': (0, 0, 1), 'bogus': (1, 1, 1),
                                          'stroke': 'not a color'})
        self.assertEqual(t['select'], (1.0, 0.0, 0.0, 1.0))                 # override beats theme
        self.assertEqual(t['error'], (0.0, 0.0, 1.0, 1.0))
        self.assertEqual(t['stroke'], self.m.ROLE_DEFAULTS['stroke'])       # invalid override ignored
        self.assertEqual(len(t.problems), 2)
        self.assertEqual(t['no such role'], self.m.MISSING_ROLE)
        self.assertEqual(T({'select': (55, 160, 255)})['select'][:3], (55 / 255, 160 / 255, 1.0))

    def test_alpha_and_snap_colors(self):
        t = self.m.OverlayTheme()
        self.assertEqual(t.color('symmetry x', 0.3), (*self.m.ROLE_DEFAULTS['symmetry x'][:3], 0.3))
        self.assertEqual(t.color('symmetry x', 7)[3], 1.0)
        self.assertEqual(t.snap_color('FEATURE_EDGE'), t['snap edge'])
        self.assertEqual(t.snap_color('FEATURE_MIDPOINT'), t['snap midpoint'])
        self.assertEqual(t.snap_color('UNKNOWN'), t['snap vertex'])

    def test_defaults_match_rf3_themes(self):
        """The defaults reproduce RF3's colors (config/options.py Themes, Green theme)."""
        src = (ADDON_DIR / 'config' / 'options.py').read_text(encoding='utf-8')
        ints = dict(re.findall(r"'([a-z ]+)':\s+Color\.from_ints\(\s*(\d+,\s*\d+,\s*\d+(?:,\s*\d+)?)\)", src))
        for role in ('mesh', 'highlight', 'stroke', 'polystrips', 'strokes', 'tweak', 'relax', 'pin', 'warning',
                     'set select', 'add select', 'del select'):
            vals = [int(x) / 255 for x in ints[role].split(',')]
            vals += [1.0] * (4 - len(vals))
            for a, b in zip(vals, self.m.ROLE_DEFAULTS[role]):
                self.assertAlmostEqual(a, b, places=2, msg=role)


class TestDrawCodeStatic(unittest.TestCase):
    def test_no_area_size_for_screen_size(self):
        """2D overlay shaders get the region size (the area includes headers)."""
        for rel in ('addon_common/common/drawing.py', 'addon_common/common/bmesh_render.py'):
            src = (ADDON_DIR / rel).read_text(encoding='utf-8')
            for line in src.splitlines():
                code = line.split('#')[0]
                if 'screensize' in code or 'screen_size' in code:
                    self.assertNotIn('area.width', code, f'{rel}: {line.strip()}')

    def test_cookiecutter_handlers_go_through_registry(self):
        src = (ADDON_DIR / 'addon_common' / 'cookiecutter' / 'cookiecutter_ui.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        direct = [n.lineno for n in ast.walk(tree)
                  if isinstance(n, ast.Call) and getattr(n.func, 'attr', None) in ('draw_handler_add', 'draw_handler_remove')]
        self.assertEqual(direct, [], 'draw handlers must be added/removed through draw_registry')

    def test_emergency_save_never_runs_inside_drawing(self):
        """Saving from a draw callback crashed Blender (front buffer read for the thumbnail)."""
        src = (ADDON_DIR / 'retopoflow' / 'rf' / 'rf_blender_save.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'save_emergency')
        first = fn.body[0]
        self.assertIsInstance(first, ast.If)
        self.assertIn('_cc_drawing', ast.unparse(first.test))
        self.assertIn('add_timer', ast.unparse(first))
        self.assertNotIn('save_as_mainfile', ast.unparse(fn))

    def test_no_hardcoded_snap_colors(self):
        src = (ADDON_DIR / 'retopoflow' / 'rf' / 'rf_drawing.py').read_text(encoding='utf-8')
        self.assertNotIn('SNAP_MARKER_COLORS', src)
        self.assertNotIn('(1.0, 0.2, 0.2, a)', src)


if __name__ == '__main__':
    unittest.main()
