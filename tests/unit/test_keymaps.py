"""U: default hotkey conflicts (static, no bpy).

Global actions in `modal_main` run only while the tool is in its main state and before the
tool sees the event, so a global action on the same key silently disables a tool action.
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

    def test_no_two_global_actions_share_a_key(self):
        for name, km in (('left', self.left), ('right', self.right)):
            gg, _ = conflicts(km, allowed=ALLOWED)
            self.assertEqual(gg, {}, f'{name}-select keymap')

    def test_no_tool_action_shadowed_by_global_action(self):
        for name, km in (('left', self.left), ('right', self.right)):
            _, shadowed = conflicts(km, allowed=ALLOWED)
            self.assertEqual(shadowed, {}, f'{name}-select keymap')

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

    def test_loop_ring_handled_globally(self):
        g = global_first_actions()
        for a in ('select loop', 'select loop add', 'select ring', 'select ring add'):
            self.assertIn(a, g)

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
