"""B: loading and registering RetopoFlow 3 in Blender background mode."""

import subprocess
import sys
import unittest

import bpy

from tests.common import ADDON_DIR, REPO_DIR
from tests.common.known_issues import known_issue
from tests.blender import rf_headless


def addon_module_names():
    names = []
    for p in sorted(ADDON_DIR.rglob('*.py')):
        rel = p.relative_to(ADDON_DIR)
        if rel.parts[0] in {'scripts', 'docs', 'docs_config'} or rel.parts[:2] == ('addon_common', 'scripts'):
            continue                                           # dev scripts, not add-on code
        if '__pycache__' in rel.parts:
            continue
        parts = list(rel.with_suffix('').parts)
        if parts[-1] == '__init__':
            parts = parts[:-1]
        if parts:
            names.append('.'.join(parts))
    return names


class TestHeadlessLoading(unittest.TestCase):
    def test_options_import_without_shim(self):
        """config.options imports in a clean background Blender without gpu.init() or a Drawing stub."""
        code = (f'import sys; sys.dont_write_bytecode = True; sys.path.insert(0, {str(REPO_DIR)!r}); '
                'import retopoflow.config.options')
        proc = subprocess.run(
            [bpy.app.binary_path, '-b', '--factory-startup', '--python-exit-code', '1', '--python-expr', code],
            capture_output=True, text=True, timeout=180)
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-3:]
        self.assertEqual(proc.returncode, 0, '\n'.join(tail))

    def test_all_addon_modules_import_headless(self):
        """Every add-on module imports in background mode with no shim (renamed from ..._with_shim in M03)."""
        rf_headless.load()
        failures = {}
        for name in addon_module_names():
            try:
                rf_headless.module(name)
            except Exception as e:                              # record every failure, do not stop
                failures[name] = f'{type(e).__name__}: {e}'
        self.assertEqual(failures, {})

    @known_issue('RF3-017')
    def test_top_level_register_in_background(self):
        """The add-on's top-level register() registers its classes in background mode."""
        pkg = rf_headless.load()
        pkg.register()
        try:
            self.assertTrue(hasattr(bpy.types, 'VIEW3D_PT_RetopoFlow'))
        finally:
            pkg.unregister()

    def test_blenderregister_register_unregister_roundtrip(self):
        """blenderregister.register()/unregister() add and remove every class cleanly, twice in a row."""
        br = rf_headless.module('retopoflow.blenderregister')
        self.assertTrue(br.import_succeeded)
        classes = list(br.RF_classes)
        self.assertGreater(len(classes), 0)
        for _ in range(2):                               # re-enabling the add-on must work too
            br.register()
            try:
                missing = [c.__name__ for c in classes if not c.is_registered]
                self.assertEqual(missing, [])
                self.assertIn('retopoflow', dir(bpy.ops.cgcookie))
            finally:
                br.unregister()
            left = [c.__name__ for c in classes if c.is_registered]
            self.assertEqual(left, [])

    def test_tool_start_operators_have_int_icons(self):
        """Every per-tool start operator carries an int icon id (used as icon_value in the header popover)."""
        br = rf_headless.module('retopoflow.blenderregister')
        bad = {c.__name__: type(c.icon_id).__name__ for c in br.RF_tool_classes if not isinstance(c.icon_id, int)}
        self.assertEqual(bad, {})
        self.assertEqual(len(br.RF_tool_classes), 8)          # (Loops: Shift in Draw; Cut: Alt in Draw)

    def test_tool_icon_id_is_int(self):
        """RFTool.icon_id evaluates to an int usable as icon_value."""
        rftool = rf_headless.module('retopoflow.rftool')
        rf_headless.module('retopoflow.rf.rf_tools')           # populates the registry
        self.assertTrue(rftool.RFTool.registry)
        self.assertIsInstance(rftool.RFTool.registry[0].icon_id, int)


if __name__ == '__main__':
    unittest.main()
