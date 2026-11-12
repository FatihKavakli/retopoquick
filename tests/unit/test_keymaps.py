"""U: default hotkey conflicts (static, no bpy).

Phase 3c: the session (its global actions in `modal_main`) is removed. A native tool's keymap
holds its own keys (TOOL_ACTIONS, the curve keys) and the mesh actions of every tool
(ACTION_KEYS: pin, unpin, smooth edge flow); a key may not mean both.
"""

import unittest

from tests.common.keymap_analysis import (
    conflicts, global_first_actions, keys_to_actions, load_keymaps,
)

# Intentional overlaps: 'done alt0' (ESC) is only honoured with the opt-in option
# 'escape to quit' (default False); tools' 'cancel' on ESC is used in their modal states,
# where global actions are not checked at all.
ALLOWED = [('ESC', 'cancel', 'done alt0')]

SELECTION_ACTIONS = [
    'select all', 'deselect all', 'select invert', 'select linked', 'select linked mouse',
    'deselect linked mouse', 'select path add', 'select loop', 'select loop add',
    'select ring', 'select ring add', 'select single', 'select single add',
    'select box', 'select box add', 'select box del',
]


class TestKeymapConflicts(unittest.TestCase):
    def setUp(self):
        self.left, self.right = load_keymaps()

    def native_lists(self):
        import ast
        from tests.common import ADDON_DIR
        src = (ADDON_DIR / 'retopoflow' / 'native_core.py').read_text(encoding='utf-8')
        ns = {}
        for node in ast.parse(src).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in
                    {'COUNT', 'BRUSH', 'CURVE', 'TOOL_ACTIONS', 'ACTION_KEYS'} for t in node.targets):
                exec(compile(ast.Module([node], []), 'native_core', 'exec'), ns)
        return ns

    def test_native_tool_keys_do_not_shadow_mesh_actions(self):
        ns = self.native_lists()
        mesh = [a for a, _ in ns['ACTION_KEYS']]
        for name, km in (('left', self.left), ('right', self.right)):
            mesh_keys = {k for a in mesh for k in km.get(a, [])}
            for tool, acts in ns['TOOL_ACTIONS'].items():
                own = {k: a for a in acts + ns['CURVE'] for k in km.get(a, [])}
                clash = {k: own[k] for k in own if k in mesh_keys}
                self.assertEqual(clash, {}, f'{name}-select keymap, {tool}')

    def test_native_tool_actions_exist(self):
        ns = self.native_lists()
        acts = {a for v in ns['TOOL_ACTIONS'].values() for a in v} | set(ns['CURVE']) | {a for a, _ in ns['ACTION_KEYS']}
        self.assertEqual(sorted(a for a in acts if a not in self.left), [])

    def test_tool_switch_keys_unique(self):
        for name, km in (('left', self.left), ('right', self.right)):
            seen = {}
            for a, keys in km.items():
                if not (a.endswith(' tool') or a.endswith(' quick')):
                    continue
                for k in keys:
                    self.assertNotIn(k, seen, f'{name}: {k} used by {a!r} and {seen.get(k)!r}')
                    seen[k] = a

    def test_unported_tools_have_no_keys(self):
        """ZERO used to switch both to Select and to the unported Grease Pencil tool."""
        for km in (self.left, self.right):
            self.assertEqual(km['grease pencil tool'], [])
            self.assertEqual(km['stretch tool'], [])

    def test_selection_actions_defined_and_distinct(self):
        for name, km in (('left', self.left), ('right', self.right)):
            used = {}
            for a in SELECTION_ACTIONS:
                if a not in km:
                    continue
                for k in km[a]:
                    self.assertNotIn(k, used, f'{name}: {k} on {a!r} and {used.get(k)!r}')
                    used[k] = a
            for a in ('select loop', 'select loop add', 'select ring', 'select ring add'):
                self.assertTrue(km.get(a), f'{name}: {a!r} has no key')

    # (loop / ring select: natively Blender's own Alt / Ctrl Alt click; the tools leave Alt LMB to Blender)

    def test_blender_conventions(self):
        """Loop = Alt+click, ring = Ctrl+Alt+click, add with Shift (Blender's Edit Mode)."""
        L, R = self.left, self.right
        self.assertIn('ALT+LEFTMOUSE+CLICK', L['select loop'])
        self.assertIn('CTRL+ALT+LEFTMOUSE+CLICK', L['select ring'])
        self.assertIn('SHIFT+ALT+LEFTMOUSE+CLICK', L['select loop add'])
        self.assertIn('ALT+RIGHTMOUSE+CLICK', R['select loop'])
        self.assertIn('CTRL+ALT+RIGHTMOUSE+CLICK', R['select ring'])


if __name__ == '__main__':
    unittest.main()
