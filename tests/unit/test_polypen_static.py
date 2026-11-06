"""U: PolyPen wiring (static): modes, options, UI and the decision -> state mapping agree (M11)."""

import ast
import re
import unittest

from tests.common import ADDON_DIR

RF = ADDON_DIR / 'retopoflow'
OPS = RF / 'rfmesh' / 'polypen_ops.py'
INSERT = RF / 'rftool_polypen' / 'polypen_insert.py'
TOOL = RF / 'rftool_polypen' / 'polypen.py'
HTML = RF / 'rftool_polypen' / 'polypen_options.html'
OPTIONS = ADDON_DIR / 'config' / 'options.py'


def literal(path, name):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and any(getattr(t, 'id', None) == name for t in n.targets):
            return ast.literal_eval(n.value)
    raise KeyError(name)


def decide_returns():
    tree = ast.parse(OPS.read_text(encoding='utf-8'))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'decide')
    def values(v):
        if isinstance(v, ast.Constant) and isinstance(v.value, str): return {v.value}
        if isinstance(v, ast.IfExp): return values(v.body) | values(v.orelse)
        return set()
    out = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Return) and n.value is not None:
            out |= values(n.value)
    return out


class TestPolyPenWiring(unittest.TestCase):
    def test_every_decision_has_a_state(self):
        mapping = literal(INSERT, 'ACTION_STATES')
        self.assertEqual(decide_returns() - set(mapping), set())

    def test_every_mapped_state_is_inserted(self):
        src = INSERT.read_text(encoding='utf-8')
        insert = src[src.index('def _insert(self):'):]
        for state in set(literal(INSERT, 'ACTION_STATES').values()) | {'new vertex only'}:
            self.assertIn(f"'{state}'", insert + src[src.index('def set_next_state'):], state)

    def test_modes_in_options_ui_and_pie(self):
        modes = literal(OPS, 'MODES')
        self.assertEqual(len(modes), 5)
        html = HTML.read_text(encoding='utf-8')
        tool = TOOL.read_text(encoding='utf-8')
        for m in modes:
            self.assertIn(f'value="{m}"', html, m)
            self.assertIn(f"'{m}'", tool, m)
        default = re.search(r"'polypen insert mode':\s+'([^']+)'", OPTIONS.read_text(encoding='utf-8')).group(1)
        self.assertIn(default, modes)

    def test_new_options_exist_and_are_in_the_panel(self):
        opts = OPTIONS.read_text(encoding='utf-8')
        html = HTML.read_text(encoding='utf-8')
        for key in ('polypen knife loop cuts', 'polypen knife junctions', 'polypen knife constrain', 'polypen tweak loops'):
            self.assertRegex(opts, rf"'{key}':\s+(True|False)", key)
            self.assertIn(f"options['{key}']", html, key)

    def test_rf3_defaults_unchanged(self):
        """New behaviours are opt-in: RF3 users get RF3's PolyPen until they enable them."""
        opts = OPTIONS.read_text(encoding='utf-8')
        for key in ('polypen knife loop cuts', 'polypen knife junctions', 'polypen knife constrain', 'polypen tweak loops'):
            self.assertRegex(opts, rf"'{key}':\s+False", key)
        self.assertRegex(opts, r"'polypen insert mode':\s+'Tri/Quad'")

    def test_loop_slide_state_cancellable_and_timer_tracked(self):
        tool = TOOL.read_text(encoding='utf-8')
        body = tool[tool.index("@FSM.on_state('loop slide')"):tool.index("@FSM.on_state('loop slide', 'exit')")]
        self.assertIn("'cancel'", body)
        self.assertIn('undo_cancel', body)
        self.assertNotIn('actions.start_timer', tool)


if __name__ == '__main__':
    unittest.main()
