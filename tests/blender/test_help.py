"""B: How to Use: the guide ships inside the add-on and every toolbar tool opens it at its own section."""

import re
import unittest

from tests.common import ADDON_DIR
from tests.blender import rf_headless


class TestHowToUse(unittest.TestCase):
    def setUp(self):
        self.help = rf_headless.module('ui.help')
        self.ui = rf_headless.module('ui.interface')
        self.identity = rf_headless.module('config.identity')
        self.index = (ADDON_DIR / 'help' / 'index.html').read_text(encoding='utf-8')

    def test_whole_guide(self):
        p = self.help.help_page('')
        self.assertEqual(p.name, 'index.html')
        self.assertTrue(p.is_file())
        self.assertTrue(p.is_relative_to(ADDON_DIR))          # (inside the add-on: shipped in the zip)

    def test_every_toolbar_tool_opens_its_section(self):
        for _, name, _ in self.ui.TOOLS:
            label = self.identity.tool_label(name)
            p = self.help.help_page(label)
            self.assertEqual(p.name, f'{label.lower()}.html', label)
            target = re.search(r'url=index\.html#([\w-]+)', p.read_text(encoding='utf-8'))
            self.assertIsNotNone(target, label)
            self.assertIn(f'id="{target.group(1)}"', self.index, label)

    def test_unknown_page_falls_back_to_the_guide(self):
        self.assertEqual(self.help.help_page('Nope').name, 'index.html')

    def test_guide_files_are_there(self):
        """Every local file the guide shows (icons, logos) is in the add-on; media/ pictures are
        optional (the page shows a slot naming the missing file)."""
        refs = re.findall(r'(?:src|href)="([^"#:]+)"', self.index)
        self.assertTrue(refs)
        for r in refs:
            self.assertTrue((ADDON_DIR / 'help' / r).is_file(), r)

    def test_operator_is_registered_with_the_panels(self):
        op = self.help.RETOPOQUICK_OT_how_to_use
        self.assertEqual(op.bl_idname, 'retopoquick.how_to_use')
        self.assertIn(op, self.ui.OPERATORS)


if __name__ == '__main__':
    unittest.main()
