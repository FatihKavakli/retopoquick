"""Static analysis of RetopoFlow 3 hotkeys: which actions can shadow which (no bpy needed).

RF3 dispatch order (rf/rf_fsm.py `modal_main`): global actions checked before the tool's
state machine run first; whatever they consume never reaches the tool. Actions checked in
`modal_main_rest` after the tool, and every tool's own actions, only see what is left.
"""

import ast
from pathlib import Path

from tests.common import ADDON_DIR


def _pressed_names(node):
    out = []
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and getattr(call.func, 'attr', None) in ('pressed', 'released', 'using'):
            if call.args:
                a = call.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    out.append(a.value)
                elif isinstance(a, (ast.Set, ast.List, ast.Tuple)):
                    out += [e.value for e in a.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return out


def load_keymaps():
    """Default keymaps as (left-select, right-select) dicts, evaluated from config/keymaps.py."""
    tree = ast.parse((ADDON_DIR / 'config' / 'keymaps.py').read_text(encoding='utf-8'))
    found = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id in (
                'default_rf_keymaps', 'left_rf_keymaps', 'right_rf_keymaps'):
            found[n.targets[0].id] = ast.literal_eval(n.value)
    left = dict(found['default_rf_keymaps']); left.update(found['left_rf_keymaps'])
    right = dict(found['default_rf_keymaps']); right.update(found['right_rf_keymaps'])
    return left, right


def keys_to_actions(keymap, actions):
    out = {}
    for a in actions:
        for k in keymap.get(a, []):
            out.setdefault(k, set()).add(a)
    return out


