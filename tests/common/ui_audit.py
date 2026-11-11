"""Static audit of the RetopoFlow UI definitions (M21): HTML panels, options, keymaps, status bars.

Pure Python (ast + regular expressions): runs without Blender. Used by tests/unit/test_ui_static.py
and printable as a report:  python -B -m tests.common.ui_audit
"""

import ast
import re
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RF = REPO / 'retopoflow'
HTML_FILES = sorted(list((RF / 'retopoflow' / 'html').glob('*.html')) + list((RF / 'retopoflow').glob('rftool_*/*.html')))
TOOL_FILES = sorted((RF / 'retopoflow').glob('rftool_*/*.py'))


def _dict_literal(path, name, cls=None):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    scopes = [tree] if cls is None else [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls]
    for scope in scopes:
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                return {k.value: v for k, v in zip(node.value.keys, node.value.values) if isinstance(k, ast.Constant)}
    raise KeyError(name)


def option_keys():
    return set(_dict_literal(RF / 'config' / 'options.py', 'default_options', cls='Options'))


def keymaps():
    '''{action: [keys]} with the left-select bindings merged in (the default).'''
    km = {}
    for name in ('default_rf_keymaps', 'left_rf_keymaps'):
        for k, v in _dict_literal(RF / 'config' / 'keymaps.py', name).items():
            km[k] = ast.literal_eval(v) or []
    return km


def keymap_names():
    names = set(keymaps())
    names |= set(_dict_literal(RF / 'config' / 'keymaps.py', 'right_rf_keymaps'))
    return names


# ---------------------------------------------------------------------------------------- HTML

TAG = re.compile(r'<(input|button|select|textarea)\b([^>]*)>', re.S)
OPT = re.compile(r"options\[\s*'([^']+)'\s*\]")


def html_controls():
    '''[(file, tag, attrs, line)] of every interactive control.'''
    out = []
    for p in HTML_FILES:
        text = p.read_text(encoding='utf-8')
        no_comments = re.sub(r'<!--.*?-->', lambda m: ' ' * len(m.group(0)), text, flags=re.S)
        for m in TAG.finditer(no_comments):
            # the label around the control (radio / checkbox labels carry the title for their text too)
            lab = no_comments.rfind('<label', 0, m.start())
            in_label = lab >= 0 and '</label>' not in no_comments[lab:m.start()]
            label_titled = in_label and 'title=' in no_comments[lab:no_comments.index('>', lab)]
            out.append((p, m.group(1), m.group(2) + (' label-title' if label_titled else ''), no_comments.count('\n', 0, m.start()) + 1))
    return out


def missing_tooltips():
    '''Interactive controls without a title (hidden inputs and radios inside a titled label are fine).'''
    out = []
    for p, tag, attrs, line in html_controls():
        if 'title=' in attrs or 'label-title' in attrs: continue
        if 'type="hidden"' in attrs: continue
        out.append(f'{p.relative_to(REPO).as_posix()}:{line} <{tag}{attrs.strip()[:70]}>')
    return out


def option_bindings():
    '''{option key: [(file, line)]} for options bound to a control (BoundX(options[...])).'''
    out = defaultdict(list)
    for p, tag, attrs, line in html_controls():
        for k in OPT.findall(attrs):
            out[k].append((p.relative_to(REPO).as_posix(), line))
    return out


def unknown_option_refs():
    keys = option_keys()
    out = []
    for p in HTML_FILES:
        for i, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
            for k in OPT.findall(line):
                if k not in keys: out.append(f'{p.relative_to(REPO).as_posix()}:{i} options[{k!r}]')
    return out


# A second control for an option on purpose: the quit dialog's "don't ask again" checkbox.
INTENTIONAL_DUPLICATES = {'confirm tab quit'}


def duplicated_controls():
    '''Option keys with more than one control: on different panels, or several non-radio controls on one.'''
    out = {}
    radios = defaultdict(int)
    for p, tag, attrs, line in html_controls():
        if 'type="radio"' in attrs:
            for k in OPT.findall(attrs): radios[k] += 1
    for k, v in option_bindings().items():
        if k in INTENTIONAL_DUPLICATES: continue
        if len({f for f, _ in v}) > 1 or len(v) - radios[k] > 1: out[k] = v
    return out


# ------------------------------------------------------------------------------------ status bars

KM_REF = re.compile(r'\{\{([^}]+)\}\}')


def tool_statusbars():
    """{where: text} for every status bar text: RFTool.statusbar / statusbar_states and rf_statusbar.py."""
    out = {}
    for p in TOOL_FILES:
        for node in ast.walk(ast.parse(p.read_text(encoding='utf-8'))):
            if isinstance(node, ast.ClassDef):
                for st in node.body:
                    if isinstance(st, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ('statusbar', 'statusbar_states') for t in st.targets):
                        for i, c in enumerate(n for n in ast.walk(st.value) if isinstance(n, ast.Constant) and isinstance(n.value, str)):
                            out[f'{node.name}.{st.targets[0].id}[{i}]'] = c.value
    sb = RF / 'retopoflow' / 'rf' / 'rf_statusbar.py'
    tree = ast.parse(sb.read_text(encoding='utf-8'))
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    for i, c in enumerate(n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and '{{' in n.value and id(n) not in docs):
        out[f'rf_statusbar[{i}]'] = c.value
    return out


def statusbar_problems():
    names = keymap_names()
    out = []
    for where, text in tool_statusbars().items():
        for ref in KM_REF.findall(text):
            if ref not in names: out.append(f'{where}: unknown keymap {ref!r}')
        if re.search(r'\}\}\s*:', text): out.append(f'{where}: colon after a key (the status bar adds one)')
    return out


# ------------------------------------------------------------------------------------- keymaps

# Same key, different actions, on purpose: the actions are never active at the same time.
CONTEXTUAL = [
    {'grab', 'slide'},                                  # Loops replaces grab with slide
    {'rotate', 'rotate plane', 'rotate screen'},        # Contours
    {'rip', 'curve handle type'},                       # V: type when hovering a control point
    {'delete', 'curve handle remove'},                  # X / Del: remove when hovering a control point
    {'scale', 'smooth edge flow'},                      # different modifiers in fact (S / Shift S): never equal
    {'increase count', 'strategy next'},                # Patches: strategy when the patch has alternatives
    {'decrease count', 'strategy prev'},
    {'fill', 'confirm'},                                # Patches: Enter fills
    {'brush radius', 'fill'},                           # F: brush tools vs Patches
    {'tweak quick', 'grease clear'},                    # grease pencil is not a tool (not ported)
    {'cancel', 'done alt0'},                            # Esc: cancel inside an operation, else done
    {'action', 'confirm drag', 'brush', 'select paint', 'pie menu confirm'},   # left drag, per tool / state
    {'action alt0', 'brush alt', 'brush magnify'},                 # Tweak: Shift LMB magnifies
    {'quick insert', 'brush'},
    {'confirm', 'select single', 'pie menu confirm'},
    {'select single add', 'brush alt'},
    {'select smart', 'brush', 'regional fill', 'curve handle insert'},   # double-click: over a ghost fill (Regional Auto Retopo) / over a curve (curve handles, checked first)
    {'select smart add', 'brush alt', 'brush magnify'},
    {'select paint add', 'brush alt'},
    {'select box', 'action', 'confirm drag', 'brush', 'select paint', 'pie menu confirm'},   # Select tool: box
    {'select box add', 'brush alt', 'select paint add', 'brush magnify'},
    {'brush pinch', 'insert'},                                   # Tweak: Ctrl LMB pinches (no insert in Tweak)
    {'brush pinch', 'select box del'},
]


def keymap_conflicts():
    '''Keys bound to several actions that are not a documented contextual overlap.'''
    by_key = defaultdict(set)
    for action, keys in keymaps().items():
        for k in keys: by_key[k].add(action)
    out = {}
    for k, acts in by_key.items():
        if len(acts) < 2: continue
        if any(acts <= group for group in CONTEXTUAL): continue
        out[k] = sorted(acts)
    return out


# keymap actions with keys that the keymap editor does not need to list: a timer, a developer key, an unported tool
NOT_IN_EDITOR = {'autosave', 'reload css', 'grease clear'}


def keymap_editor_missing():
    '''Bound actions the user cannot see / change in the keymap editor (rf_keymapsystem.keymap_details).'''
    src = (RF / 'retopoflow' / 'rf' / 'rf_keymapsystem.py').read_text(encoding='utf-8')
    src = '\n'.join(l for l in src.splitlines() if not l.lstrip().startswith('#'))
    listed = set(re.findall(r"\(\s*'([^']+)'\s*,\s*'", src))
    missing = sorted(k for k, v in keymaps().items() if v and k not in listed and k not in NOT_IN_EDITOR)
    # (rf_keymapsystem.check_keymap_editor asserts at import that the editor lists only default_rf_keymaps keys)
    defaults = set(_dict_literal(RF / 'config' / 'keymaps.py', 'default_rf_keymaps'))
    return missing + sorted(f'{k} (not in default_rf_keymaps)' for k in listed if k not in defaults and k in keymap_names())


def icon_problems():
    '''Tool icons and BlenderIcon references point to existing images; tool icons share one size.'''
    import struct
    icons = RF / 'icons'
    out, sizes = [], {}
    for p in TOOL_FILES:
        for m in re.finditer(r"^\s*icon\s*=\s*'([^']+)'", p.read_text(encoding='utf-8'), re.M):
            f = icons / m.group(1)
            if not f.exists(): out.append(f'{p.name}: missing icon {m.group(1)}'); continue
            sizes[m.group(1)] = struct.unpack('>II', f.read_bytes()[16:24])
    for p in (RF / 'retopoflow').rglob('*.py'):
        for name in re.findall(r"BlenderIcon\.icon_id\('([^']+)'\)", p.read_text(encoding='utf-8')):
            if not (icons / name).exists(): out.append(f'{p.name}: missing icon {name}')
    if len(set(sizes.values())) > 1: out.append(f'tool icons differ in size: {sizes}')
    return out


def report():
    lines = []
    def section(title, items):
        lines.append(f'== {title} ({len(items)})')
        lines.extend(f'  {x}' for x in items)
    section('controls without a tooltip', missing_tooltips())
    section('unknown option references', unknown_option_refs())
    section('options with controls on several panels', [f'{k}: {v}' for k, v in duplicated_controls().items()])
    section('status bar problems', statusbar_problems())
    section('keymap conflicts', [f'{k}: {v}' for k, v in keymap_conflicts().items()])
    section('bound actions missing from the keymap editor', keymap_editor_missing())
    section('icon problems', icon_problems())
    return '\n'.join(lines)


if __name__ == '__main__':
    print(report())
