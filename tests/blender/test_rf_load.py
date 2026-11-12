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
                'import retopoquick.config.options')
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
        br = rf_headless.module('registration')
        self.assertTrue(br.import_succeeded)
        classes = list(br.RF_classes)
        self.assertGreater(len(classes), 0)
        for _ in range(2):                               # re-enabling the add-on must work too
            br.register()
            try:
                missing = [c.__name__ for c in classes if not c.is_registered]
                self.assertEqual(missing, [])
                self.assertIn('add_mesh', dir(bpy.ops.retopoquick))
                self.assertEqual([n for n in dir(bpy.types) if n.startswith('CGCOOKIE_')], [])   # (no RetopoFlow ids left)
                self.assertIn('gesture', dir(bpy.ops.retopoquick))              # (the tools' gestures)
            finally:
                br.unregister()
            left = [c.__name__ for c in classes if c.is_registered]
            self.assertEqual(left, [])

    def test_toolbar_tools_are_native(self):
        """(phase 3c) Every toolbar tool is a native tool: its keymap calls the gesture operator; no start operators."""
        br = rf_headless.module('registration')
        nu = rf_headless.module('ui.interface')
        self.assertFalse(hasattr(br, 'RF_tool_classes'))
        self.assertEqual(len(nu.TOOL_CLASSES), 7)
        for cls in nu.TOOL_CLASSES:
            ops = {item[0] for item in cls.bl_keymap}
            self.assertIn('retopoquick.gesture', ops, cls.bl_idname)

    def test_tool_icon_id_is_int(self):
        """RQTool.icon_id evaluates to an int usable as icon_value."""
        rftool = rf_headless.module('core.tool')
        rf_headless.module('core.parts.tools')           # populates the registry
        self.assertTrue(rftool.RQTool.registry)
        self.assertIsInstance(rftool.RQTool.registry[0].icon_id, int)


if __name__ == '__main__':
    unittest.main()
