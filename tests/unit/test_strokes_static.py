"""U: Strokes wiring (static): count methods, options, panel, routing through stroke_ops (M13)."""

import ast
import re
import unittest

from tests.common import ADDON_DIR

SK = ADDON_DIR / 'retopoflow' / 'rftool_strokes'
OPTIONS = ADDON_DIR / 'config' / 'options.py'
STROKE_OPS = ADDON_DIR / 'retopoflow' / 'rfmesh' / 'stroke_ops.py'


def literal(path, name):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(getattr(t, 'id', None) == name for t in n.targets):
            return ast.literal_eval(n.value)
    raise KeyError(name)


class TestStrokesWiring(unittest.TestCase):
    def test_count_methods(self):
        methods = literal(STROKE_OPS, 'COUNT_METHODS')
        mapping = literal(SK / 'strokes_insert.py', 'SPAN_METHODS')
        self.assertEqual(set(mapping.values()), set(methods))
        html = (SK / 'strokes_options.html').read_text(encoding='utf-8')
        for ui_value in mapping:
            self.assertIn(f"value='{ui_value}'", html, ui_value)
        default = re.search(r"'strokes span insert mode':\s+'([^']+)'", OPTIONS.read_text(encoding='utf-8')).group(1)
        self.assertEqual(default, 'Brush Size')                       # RF3 default kept

    def test_options_in_panel_with_rf3_defaults(self):
        opts = OPTIONS.read_text(encoding='utf-8')
        html = (SK / 'strokes_options.html').read_text(encoding='utf-8')
        defaults = {'strokes stabilize': '0.0', 'strokes smoothing': '0.0', 'strokes spacing': '0.0',
                    'strokes circle': 'False', 'strokes extrapolation': "'FLAT'"}
        for key, val in defaults.items():
            self.assertRegex(opts, rf"'{key}':\s+{re.escape(val)}", key)
            self.assertIn(f"options['{key}']", html, key)
        for key in ('strokes span length', 'strokes split angle'):
            self.assertIn(f"options['{key}']", html, key)

    def test_shapes_go_through_stroke_ops(self):
        src = (SK / 'strokes_insert.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        fns = {n.name: ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        for fn, op in (('create_strip_ws', 'stroke_ops.edge_strip'), ('create_cycle_ws', 'stroke_ops.edge_strip'),
                       ('extrude_equals_ws', 'stroke_ops.extrude_equals'), ('extrude_t_ws', 'stroke_ops.extrude_t'),
                       ('extrude_cycle_ws', 'stroke_ops.extrude_loop')):
            self.assertIn(op, fns[fn], fn)
            self.assertIn(f'self.{fn}', fns['stroke'], fn)                 # routed from the stroke handler
        for old in ('create_strip', 'create_cycle', 'extrude_equals', 'extrude_t', 'extrude_cycle'):
            self.assertNotIn(old, fns, f'unused RF3 {old} still present')
        self.assertNotIn('are not handled, yet', src)                      # T strips exist now


if __name__ == '__main__':
    unittest.main()
