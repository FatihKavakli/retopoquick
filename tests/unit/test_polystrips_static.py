"""U: PolyStrips wiring (static): options, panel, keymaps, and the stroke path goes through strip_ops (M12)."""

import ast
import re
import unittest

from tests.common import ADDON_DIR

PS = ADDON_DIR / 'retopoflow' / 'rftool_polystrips'
OPTIONS = ADDON_DIR / 'config' / 'options.py'
KEYMAPS = ADDON_DIR / 'config' / 'keymaps.py'
STRIP_OPS = ADDON_DIR / 'retopoflow' / 'rfmesh' / 'strip_ops.py'


class TestPolyStripsWiring(unittest.TestCase):
    def test_options_and_panel(self):
        opts = OPTIONS.read_text(encoding='utf-8')
        html = (PS / 'polystrips_options.html').read_text(encoding='utf-8')
        methods = ast.literal_eval(re.search(r"SIZE_METHODS = (\(.*?\))", STRIP_OPS.read_text(encoding='utf-8')).group(1))
        default = re.search(r"'polystrips size method':\s+'(\w+)'", opts).group(1)
        self.assertIn(default, methods)
        self.assertEqual(default, 'SNAPPED')                          # RF4: width inherited from snapped faces
        for m in methods:
            self.assertIn(f'value="{m}"', html, m)
        for key in ('polystrips fixed width', 'polystrips split angle', 'polystrips alongside'):
            self.assertIn(key, opts, key)
            self.assertIn(f"options['{key}']", html, key)
        self.assertRegex(opts, r"'polystrips split angle':\s+60\.0")  # RF3's corner threshold

    def test_width_keys(self):
        km = KEYMAPS.read_text(encoding='utf-8')
        self.assertIn("'increase width'", km)
        self.assertIn("'decrease width'", km)
        tool = (PS / 'polystrips.py').read_text(encoding='utf-8')
        self.assertIn("pressed('increase width')", tool)
        self.assertIn("pressed('decrease width')", tool)

    def test_stroke_count_and_width_use_strip_ops(self):
        src = (PS / 'polystrips_ops.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        fns = {n.name: ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        self.assertIn('strip_ops.build', fns['new_brushstroke'])
        self.assertIn('strip_ops.alongside', fns['new_brushstroke'])
        self.assertIn('strip_ops.rebuild', fns['_ps_rebuild_selected'])
        self.assertIn('_ps_rebuild_selected', fns['change_count'])
        self.assertIn('_ps_rebuild_selected', fns['change_width'])
        # the old screen-space generator is gone (no pixel-radius quads)
        self.assertNotIn('create_face_in_l', src)
        self.assertNotIn('new_brushstroke_rf3', src)

    def test_strip_ops_works_in_world_space(self):
        src = STRIP_OPS.read_text(encoding='utf-8')
        for fn in ('build', 'alongside', 'rebuild', 'reshape', 'quality'):
            self.assertRegex(src, rf'def {fn}\([^)]*to_world', fn)


if __name__ == '__main__':
    unittest.main()
