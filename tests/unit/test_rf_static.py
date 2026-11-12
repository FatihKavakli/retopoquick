"""U: static and pure-Python checks of the RetopoFlow source (no bpy needed).

These read the add-on source with `ast`, or load bpy-free modules directly by path.
"""

import ast
import importlib.util
import unittest
import warnings
from pathlib import Path

from tests.common import ADDON_DIR
from tests.common.known_issues import known_issue

PY_FILES = sorted(p for p in ADDON_DIR.rglob('*.py') if '__pycache__' not in p.parts)


def parse(path):
    return ast.parse(path.read_text(encoding='utf-8'), filename=str(path))


def find_class(tree, name):
    return next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == name)


def find_method(cls, name):
    return [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name]


def load_by_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestSourceCompiles(unittest.TestCase):
    def test_all_files_compile_without_warnings(self):
        """Every add-on .py file compiles under this Python without SyntaxError/SyntaxWarning."""
        problems = []
        for p in PY_FILES:
            with warnings.catch_warnings(record=True) as w:
                warnings.simplefilter('always')
                try:
                    compile(p.read_text(encoding='utf-8'), str(p), 'exec', dont_inherit=True)
                except SyntaxError as e:
                    problems.append(f'{p.relative_to(ADDON_DIR)}:{e.lineno} {e.msg}')
                problems += [f'{p.relative_to(ADDON_DIR)}:{x.lineno} {x.message}' for x in w]
        self.assertEqual(problems, [])
        self.assertGreaterEqual(len(PY_FILES), 120)        # (phase 3c: the session and the HTML engine removed)


class TestKnownIssuesStatic(unittest.TestCase):
    def test_no_classmethod_property_chaining(self):
        """No @classmethod stacked on @property (broken on Python 3.13 / Blender 5.x)."""
        found = []
        for p in PY_FILES:
            for n in ast.walk(parse(p)):
                if isinstance(n, ast.FunctionDef):
                    decos = [ast.unparse(d) for d in n.decorator_list]
                    if 'classmethod' in decos and 'property' in decos:
                        found.append(f'{p.relative_to(ADDON_DIR)}:{n.lineno} {n.name}')
        self.assertEqual(found, [])

    def test_blenderregister_fallback_import_resolves(self):
        """Every relative import in blenderregister.py points at an existing module."""
        path = ADDON_DIR / 'retopoflow' / 'blenderregister.py'
        missing = []
        for n in ast.walk(parse(path)):
            if isinstance(n, ast.ImportFrom) and n.level:
                base = path.parent
                for _ in range(n.level - 1):
                    base = base.parent
                target = base.joinpath(*(n.module or '').split('.'))
                # a directory without __init__.py is still importable (namespace package)
                if not (target.with_suffix('.py').exists() or target.is_dir()):
                    missing.append(f'line {n.lineno}: {"." * n.level}{n.module}')
        self.assertEqual(missing, [])

    def test_all_relative_imports_resolve(self):
        """Every relative import in the add-on points at an existing module or package."""
        missing = []
        for path in PY_FILES:
            if 'scripts' in path.relative_to(ADDON_DIR).parts:
                continue
            for n in ast.walk(parse(path)):
                if isinstance(n, ast.ImportFrom) and n.level:
                    base = path.parent
                    for _ in range(n.level - 1):
                        base = base.parent
                    target = base.joinpath(*(n.module or '').split('.')) if n.module else base
                    if not (target.with_suffix('.py').exists() or target.is_dir()):
                        missing.append(f'{path.relative_to(ADDON_DIR)}:{n.lineno} {"." * n.level}{n.module}')
        self.assertEqual(missing, [])

    def test_no_shadowed_methods_in_native_context(self):
        """The native tool context (phase 3c: the session state machine is removed) has no method defined twice."""
        cls = find_class(parse(ADDON_DIR / 'retopoflow' / 'native_core.py'), 'RQNative')
        names = [n.name for n in cls.body if isinstance(n, ast.FunctionDef)
                 and not any(ast.unparse(d).endswith(('.setter', '.deleter')) for d in n.decorator_list)]
        dups = sorted({n for n in names if names.count(n) > 1})
        self.assertEqual(dups, [])

    def test_sources_snap_helpers_reference_defined_names(self):
        """rf_sources.py does not reference the undefined class RFContext_Sources."""
        src = (ADDON_DIR / 'retopoflow' / 'rf' / 'rf_sources.py').read_text(encoding='utf-8')
        lines = [i + 1 for i, line in enumerate(src.splitlines()) if 'RFContext_Sources' in line]
        self.assertEqual(lines, [], 'RFContext_Sources referenced on these lines')

    def test_tweak_move_uses_symmetry_mask(self):        # RF3-014, fixed in M16
        """Tweak.move_doit reads the symmetry mask into its own variable (not overwritten)."""
        cls = find_class(parse(ADDON_DIR / 'retopoflow' / 'rftool_tweak' / 'tweak.py'), 'Tweak')
        fn = find_method(cls, 'move_doit')[0]
        assigns = [ast.unparse(n) for n in ast.walk(fn) if isinstance(n, ast.Assign)]
        self.assertFalse(any(a.startswith('opt_mask_boundary = ') and 'symmetry' in a for a in assigns), assigns)

    def test_strokes_extrude_t_implemented(self):        # RF3-015, fixed in M13
        """The T-strip path of the stroke handler builds geometry (RF3 only alerted 'not handled, yet')."""
        tree = parse(ADDON_DIR / 'retopoflow' / 'rftool_strokes' / 'strokes_insert.py')
        fns = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        t_fn = fns.get('extrude_t_ws') or fns.get('extrude_t')
        calls = {ast.unparse(c.func) for c in ast.walk(t_fn) if isinstance(c, ast.Call)}
        self.assertIn('stroke_ops.extrude_t', calls)
        self.assertIn(f'self.{t_fn.name}', ast.unparse(fns['stroke']))

    def test_relax_2d_implemented(self):
        """RF3-016: Relax has no empty algorithm path. The stub relax_2d is gone; the methods the
        option offers (STEPS / RK4) are implemented by rfmesh/relax_solver.py and used by the tool."""
        tree = parse(ADDON_DIR / 'retopoflow' / 'rftool_relax' / 'relax.py')
        for n in ast.walk(tree):
            if isinstance(n, ast.FunctionDef):
                self.assertFalse(len(n.body) == 1 and isinstance(n.body[0], ast.Pass), n.name)
        self.assertIn('relax_solver.RelaxStroke', ast.unparse(tree))
        solver = (ADDON_DIR / 'retopoflow' / 'rfmesh' / 'relax_solver.py').read_text(encoding='utf-8')
        self.assertIn("METHODS = ('STEPS', 'RK4')", solver)
        self.assertIn("if st.method == 'RK4':", solver)


class TestM16AStatic(unittest.TestCase):
    """M16A wiring that background tests cannot reach (UI input / drawing paths)."""

    def test_patches_shift_wheel_cycles_strategies_first(self):
        src = (ADDON_DIR / 'retopoflow' / 'rftool_patches' / 'patches.py').read_text(encoding='utf-8')
        main = src[src.index('def main(self)'):src.index("@FSM.on_state('move', 'enter')")]
        self.assertLess(main.index("pressed('strategy next')"), main.index("pressed('increase count')"))
        self.assertIn("pressed('increase width')", main)                    # Alt + Wheel moves transitions
        keymaps = (ADDON_DIR / 'config' / 'keymaps.py').read_text(encoding='utf-8')
        self.assertIn("'strategy next':  ['SHIFT+WHEELUPMOUSE']", keymaps)

    def test_stroke_line_ends_at_the_cursor(self):
        src = (ADDON_DIR / 'retopoflow' / 'rfwidgets' / 'rfwidget_brushstroke.py').read_text(encoding='utf-8')
        draw = src[src.index('def draw_line(self)'):]
        self.assertIn('pts.append(self.actions.mouse)', draw[:600])

    def test_drags_defer_the_target_write(self):
        src = (ADDON_DIR / 'retopoflow' / 'rf' / 'rf_target.py').read_text(encoding='utf-8')
        fn = src[src.index('def set_accel_defer'):src.index('def get_accel_visible')]
        self.assertIn('self.rftarget.write_deferred = defer', fn)
        # (natively each gesture ends with a write of the edit mesh)
        native = (ADDON_DIR / 'retopoflow' / 'native_core.py').read_text(encoding='utf-8')
        self.assertIn('rq.write()', native)


class TestM18Static(unittest.TestCase):
    def test_helper_operator_ids_do_not_collide_with_tool_start_operators(self):
        """RetopoFlow registers cgcookie.retopoflow_<tool> per tool (start with that tool); a helper
        operator with such an id silently replaced it (found with Relax)."""
        import re
        src = (ADDON_DIR / 'retopoflow' / 'helper_operators.py').read_text(encoding='utf-8')
        ids = set(re.findall(r"bl_idname = 'cgcookie\.([a-z_]+)'", src))
        tools = {p.name[len('rftool_'):] for p in (ADDON_DIR / 'retopoflow').glob('rftool_*') if p.is_dir()}
        self.assertTrue(ids)
        self.assertFalse(ids & {f'retopoflow_{t}' for t in tools}, ids)


class TestM19Static(unittest.TestCase):
    def test_curve_handles_are_one_shared_layer(self):
        """The native tool context gives curve handles the event before the tool; Edit as Curve uses the same core."""
        native = (ADDON_DIR / 'retopoflow' / 'native_core.py').read_text(encoding='utf-8')
        self.assertIn('self.ch_handle_input()', native)
        ops = (ADDON_DIR / 'retopoflow' / 'helper_operators.py').read_text(encoding='utf-8')
        self.assertIn('curve_handles.CurveHandleSet', ops)
        self.assertIn('curve_handles.apply', ops)
        self.assertIn('RetopoFlow_CurveHandles', native)
        tools = list((ADDON_DIR / 'retopoflow').glob('rftool_*/*.py'))
        self.assertFalse([p.name for p in tools if 'CurveHandleSet' in p.read_text(encoding='utf-8')])   # no per-tool copies


class TestUndoStackPure(unittest.TestCase):
    """addon_common/common/undostack.py has no bpy dependency; exercise it directly."""

    def setUp(self):
        mod = load_by_path('rf_undostack', ADDON_DIR / 'addon_common' / 'common' / 'undostack.py')
        self.state = {'v': 0}
        self.stack = mod.UndoStack(lambda key: dict(self.state), lambda st, **kw: self.state.update(st), max_size=3)

    def test_undo_redo_roundtrip(self):
        self.stack.push('a'); self.state['v'] = 1
        self.stack.push('b'); self.state['v'] = 2
        self.stack.pop()                      # undo -> state before 'b'
        self.assertEqual(self.state['v'], 1)
        self.stack.pop(undo=False)            # redo
        self.assertEqual(self.state['v'], 2)

    def test_max_size(self):
        for i in range(5):
            self.stack.push(str(i))
        self.assertEqual(len(self.stack.keys()), 3)

    def test_repeatable_push_collapses(self):
        self.stack.push('count', repeatable=True)
        self.stack.push('count', repeatable=True)
        self.assertEqual(self.stack.keys(), ['count'])

    @known_issue('RF3-013')
    def test_break_repeatable(self):
        self.stack.push('count', repeatable=True)
        self.stack.break_repeatable()
        self.stack.push('count', repeatable=True)
        self.assertEqual(self.stack.keys(), ['count', 'count'])


class TestToolSwitchingPure(unittest.TestCase):
    """RetopoFlow_Tools.select_rftool / quick_restore_rftool on a minimal fake context.

    rf_tools.py imports tool modules (bpy), so the two methods are extracted with ast and
    compiled in isolation; their bodies are unchanged.
    """

    def test_quick_restore_clears_return_tool(self):
        tree = parse(ADDON_DIR / 'retopoflow' / 'rf' / 'rf_tools.py')
        cls = find_class(tree, 'RetopoFlow_Tools')
        body = [n for n in cls.body if isinstance(n, ast.FunctionDef)
                and n.name in {'select_rftool', 'quick_restore_rftool'}]
        ns = {'options': {}}
        module = ast.Module(body=[ast.ClassDef(name='T', bases=[], keywords=[], body=body,
                                               decorator_list=[], type_params=[])],
                            type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), 'rf_tools_extract', 'exec'), ns)

        class Tool:
            def __init__(self, name): self.name = name

        class Fake(ns['T']):
            def __init__(self):
                self.rftool = Tool('Tweak')
                self._rftool_return = Tool('PolyPen')
                self.ui_updates = 0
            def _select_rftool(self, rftool, *, reset=True, quick=False):
                changed = rftool is not self.rftool
                self.rftool = rftool
                return changed
            def _update_rftool_ui(self):
                self.ui_updates += 1

        f = Fake()
        f.quick_restore_rftool()
        self.assertEqual(f.rftool.name, 'PolyPen')
        self.assertIsNone(f._rftool_return)


if __name__ == '__main__':
    unittest.main()
