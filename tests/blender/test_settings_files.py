"""B: the settings files under RetopoQuick's own names; settings saved under the legacy names are adopted.

The options and keymap files were RetopoFlow_options.json / RetopoFlow_keymaps.json. They are now
RetopoQuick_*.json; a legacy file is copied once to the new name and left as it was.
"""

import os
import tempfile
import unittest

from tests.blender import rf_headless


def options_module():
    return rf_headless.module('config.options')


class TestSettingsFiles(unittest.TestCase):
    def test_files_use_the_product_name(self):
        o = options_module()
        self.assertEqual(o.addon_files['options filename'], 'RetopoQuick_options.json')
        self.assertEqual(o.addon_files['keymaps filename'], 'RetopoQuick_keymaps.json')
        self.assertFalse([v for v in o.addon_files.values() if 'RetopoFlow' in v])

    def test_legacy_file_is_copied_once_and_kept(self):
        o = options_module()
        with tempfile.TemporaryDirectory() as d:
            new, old = os.path.join(d, 'RetopoQuick_options.json'), os.path.join(d, 'RetopoFlow_options.json')
            with open(old, 'w', encoding='utf-8') as f: f.write('{"snap dist": 7}')
            self.assertTrue(o.adopt_legacy_file(new, 'RetopoFlow_options.json'))
            with open(new, encoding='utf-8') as f: self.assertEqual(f.read(), '{"snap dist": 7}')
            with open(old, encoding='utf-8') as f: self.assertEqual(f.read(), '{"snap dist": 7}')   # (kept as it was)
            # the new file exists now: it is never overwritten from the legacy one
            with open(old, 'w', encoding='utf-8') as f: f.write('{"snap dist": 9}')
            self.assertFalse(o.adopt_legacy_file(new, 'RetopoFlow_options.json'))
            with open(new, encoding='utf-8') as f: self.assertEqual(f.read(), '{"snap dist": 7}')

    def test_no_legacy_file_nothing_happens(self):
        o = options_module()
        with tempfile.TemporaryDirectory() as d:
            new = os.path.join(d, 'RetopoQuick_keymaps.json')
            self.assertFalse(o.adopt_legacy_file(new, 'RetopoFlow_keymaps.json'))
            self.assertFalse(os.path.exists(new))


if __name__ == '__main__':
    unittest.main()
