"""U: static UI rules (M21), checked on the HTML panels, options, keymaps and status bar texts.

See tests/common/ui_audit.py (also printable: python -B -m tests.common.ui_audit).
"""

import unittest

from tests.common import ui_audit as A


class TestUIStatic(unittest.TestCase):
    def test_every_control_has_a_tooltip(self):
        """Every input / button / select in the RF panels has a title (on itself or its label)."""
        self.assertEqual(A.missing_tooltips(), [])

    def test_option_references_exist(self):
        """Every options['...'] used by a panel is a real option (no dead or misspelled controls)."""
        self.assertEqual(A.unknown_option_refs(), [])

    def test_no_duplicated_controls(self):
        """One control per option (radios count as one); the quit dialog's 'ask again' box is the exception."""
        self.assertEqual(A.duplicated_controls(), {})

    def test_status_bar_texts(self):
        """Status bar texts only reference real keymap actions, and add no second colon after a key."""
        self.assertEqual(A.statusbar_problems(), [])
        self.assertGreater(len(A.tool_statusbars()), 20)

    def test_keymap_conflicts_are_contextual(self):
        """A key bound to several actions is only allowed for documented, never-simultaneous actions."""
        self.assertEqual(A.keymap_conflicts(), {})

    def test_keymap_panel_lists_the_native_tool_actions(self):
        """(phase 3c: the keymap editor window is removed) Properties > RetopoQuick > Keymap lists every action
        the native tools' keymaps are made from (native_actions)."""
        src = (A.RF / 'retopoflow' / 'native_ui.py').read_text(encoding='utf-8')
        self.assertIn('for action in native_actions():', src[src.index('class VIEW3D_PT_retopoquick_keymap'):])
        self.assertIn('ann[keymap_prop_name(action)] = _make_keymap_prop(action)', src)

    def test_icons(self):
        """Every tool icon / BlenderIcon reference exists; the tool icons share one size."""
        self.assertEqual(A.icon_problems(), [])

    def test_audit_detects_problems(self):
        """The audit is not vacuous: it finds the controls and the bindings it checks."""
        self.assertGreater(len(A.html_controls()), 150)
        self.assertIn('polypen insert mode', A.option_bindings())
        self.assertIn('select box', A.keymaps())


if __name__ == '__main__':
    unittest.main()
