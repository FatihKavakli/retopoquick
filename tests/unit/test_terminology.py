"""U: RetopoQuick terminology. User-facing text uses the product name RetopoQuick and the new tool names.

Checked (user-facing): HTML panels / dialogs (visible text and tooltips), Python UI literals (bl_label,
bl_description, operator docstrings, UI `text=`, overlay / report / alert messages, header and status
bar texts, keymap editor labels, tool panel labels), the in-app help documents.

Allowed (not user-facing, or deliberately kept): identifiers, option keys, keymap action ids, file
and object names, URLs, comments and developer docstrings, and text that names the upstream
project on purpose (marked by UPSTREAM below: its site, issue tracker, updater, history, credits).
"""

import ast
import html.parser
import pathlib
import re
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]
ADDON = REPO / 'retopoflow'

import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location('rq_identity', ADDON / 'config' / 'identity.py')
identity = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(identity)

OBSOLETE = re.compile(r'(?<![\w./_-])(' + '|'.join(re.escape(t) for t in identity.OBSOLETE_TERMS) + r')(?![\w_-])')
# text that names the upstream project on purpose
UPSTREAM = re.compile(r'based on|upstream|RetopoFlow (site|documentation|project|change|Change|Updater|GitHub|team)|RetopoFlow&nbsp;|RetopoFlow v?\d|'
                      r'Issue Tracker|Isssues Tracker|issue tracker|Blender Market|blendermarket|github|twitter|cgcookie|CG Cookie|'
                      r'Orange Turbine|An updated RetopoFlow|RetopoFlow update|RetopoFlow addon|RetopoFlow version|RetopoFlow Backup|'
                      r"RetopoFlow Installation|RetopoFlow's|Blender's Knife|RetopoFlow \(|RetopoFlow\)", re.I)
UPSTREAM_FILES = {'updater_dialog.html', 'changelist.md', 'issue_template.md', 'issue_template_simple.md', 'addon_updater.md',
                  'index.md'}       # index.md: the upstream landing page (download / purchase), with a RetopoQuick intro on top


def bad(text):
    return [m.group(0) for m in OBSOLETE.finditer(text)] if text and not UPSTREAM.search(text) else []


class _HTMLText(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(); self.out = []
    def handle_data(self, d):
        if d.strip(): self.out.append(d.strip())
    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k == 'title' and v: self.out.append(v)


def html_texts(path):
    src = path.read_text(encoding='utf-8')
    src = re.sub(r'<script>.*?</script>', ' ', src, flags=re.S)
    p = _HTMLText(); p.feed(src)
    return p.out


UI_CALLS = {'show_overlay', 'report', 'alert_user', 'label', 'operator', 'menu', 'popover', 'header_text_set', 'operator_menu_enum'}
UI_ATTRS = {'bl_label', 'bl_description', 'statusbar', 'title', 'innerText', 'label', 'description'}


def _const_text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str): return node.value
    if isinstance(node, ast.JoinedStr): return ''.join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
    if isinstance(node, ast.BinOp): return (_const_text(node.left) or '') + (_const_text(node.right) or '')
    return None


def python_ui_texts(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            names = {getattr(t, 'attr', None) or getattr(t, 'id', None) for t in node.targets}
            if names & UI_ATTRS:
                t = _const_text(node.value)
                if t: out.append((node.lineno, t))
        elif isinstance(node, ast.Call):
            fn = getattr(node.func, 'attr', None) or getattr(node.func, 'id', None)
            if fn in UI_CALLS:
                for a in list(node.args[1:2] if fn in ('show_overlay', 'report') else node.args[:1]) + [k.value for k in node.keywords if k.arg in ('text', 'message', 'title')]:
                    t = _const_text(a)
                    if t: out.append((node.lineno, t))
        elif isinstance(node, ast.ClassDef) and any(isinstance(b, ast.Assign) and any(getattr(t, 'id', '') == 'bl_idname' for t in b.targets) for b in node.body):
            doc = ast.get_docstring(node)              # an operator's docstring is its tooltip
            if doc: out.append((node.lineno, doc))
        elif isinstance(node, ast.Tuple) and len(node.elts) == 2 and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
            out.append((node.lineno, node.elts[1].value))  # (action id, label) pairs: keymap editor, menus
    return out


class TestTerminology(unittest.TestCase):
    def test_identity(self):
        self.assertEqual(identity.PRODUCT_NAME, 'RetopoQuick')
        labels = [v[0] for v in identity.TOOLS.values()]
        self.assertEqual(len(labels), len(set(labels)), 'duplicate tool display names')
        self.assertEqual({identity.tool_label(n) for n in ('PolyPen', 'PolyStrips', 'Strokes', 'Contours', 'Patches', 'Tweak', 'Relax', 'Knife')},
                         {'Draw', 'Build', 'Trace', 'Contour', 'Patch', 'Sculpt', 'Relax', 'Cut'})
        for label in labels + list(identity.FEATURES.values()):
            self.assertEqual(bad(label), [], label)

    def test_addon_name(self):
        init = (ADDON / '__init__.py').read_text(encoding='utf-8')
        self.assertIn('"name":         "RetopoQuick",', init)
        self.assertIn('name = "RetopoQuick"', (ADDON / 'blender_manifest.toml').read_text(encoding='utf-8'))
        self.assertIn('id = "retopoflow"', (ADDON / 'blender_manifest.toml').read_text(encoding='utf-8'))   # compatibility id kept

    def test_tools_have_display_names(self):
        for f in sorted((ADDON / 'retopoflow').glob('rftool_*/*.py')):
            src = f.read_text(encoding='utf-8')
            if re.search(r"^    name        = '", src, re.M):
                self.assertIn('label       = identity.tool_label(name)', src, f.name)

    def test_html_text(self):
        problems = []
        for f in sorted((ADDON / 'retopoflow').rglob('*.html')):
            if f.name in UPSTREAM_FILES: continue
            for t in html_texts(f):
                for w in bad(t): problems.append(f'{f.relative_to(ADDON)}: {w!r} in {t[:80]!r}')
        self.assertEqual(problems, [])

    def test_python_ui_text(self):
        problems = []
        for f in sorted((ADDON / 'retopoflow').rglob('*.py')):
            if '__pycache__' in f.parts or f.name in ('updater.py', 'updatersystem.py', 'rf_updatersystem.py'): continue
            for line, t in python_ui_texts(f):
                for w in bad(t): problems.append(f'{f.relative_to(ADDON)}:{line}: {w!r} in {t[:80]!r}')
        self.assertEqual(problems, [])

    def test_help_documents(self):
        protect = re.compile(r'(\{\{[^}]*\}\}|\]\([^)]*\)|!\[[^\]]*\]|`[^`]*`|images/\S+|\w+\.md|\w+\.png|<[^>]*>)')
        problems = []
        for f in sorted((ADDON / 'help').glob('*.md')):
            if f.name in UPSTREAM_FILES: continue
            for n, line in enumerate(f.read_text(encoding='utf-8').split('\n'), 1):
                for w in bad(protect.sub(' ', line)): problems.append(f'help/{f.name}:{n}: {w!r} in {line[:80]!r}')
        self.assertEqual(problems, [])


if __name__ == '__main__':
    unittest.main()
