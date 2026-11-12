"""U: tool lifecycle (retopoflow/tool_lifecycle.py, pure Python) and static lifecycle rules for all tools."""

import ast
import importlib.util
import unittest

from tests.common import ADDON_DIR

RF_DIR = ADDON_DIR
# States that are not operations the user confirms or cancels: hover/preview modes held by a
# modifier key (they end when it is released) and one-frame decision states (click vs drag).
# The lifecycle still ends them on tool switch / session end.
NON_CANCELABLE_STATES = {
    'main', 'quick switch', 'insert', 'previs insert', 'move after select', 'select', 'selectadd/deselect',
}


def load():
    spec = importlib.util.spec_from_file_location('tool_lifecycle', RF_DIR / 'core' / 'lifecycle.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestToolLifecycle(unittest.TestCase):
    def setUp(self):
        self.L = load()
        self.lc = self.L.ToolLifecycle('Test')

    def test_phases(self):
        lc = self.lc
        self.assertEqual(lc.phase, 'inactive')
        lc.activate('start')
        self.assertEqual(lc.phase, 'idle')
        lc.on_transition('main', 'move', undo_depth=3)
        self.assertTrue(lc.is_operating)
        self.assertEqual(lc.operation['undo_depth'], 3)
        lc.on_transition('move', 'move more')
        self.assertEqual(lc.operation['states'], ['move', 'move more'])
        lc.on_transition('move more', 'main')
        self.assertEqual(lc.phase, 'idle')
        lc.deactivate('switch')
        self.assertEqual(lc.phase, 'inactive')
        events = [e for e, _ in lc.log]
        self.assertEqual(events, ['activate', 'begin', 'end', 'deactivate'])

    def test_operation_resources_released_however_it_ends(self):
        for end in ('finish', 'cancel', 'deactivate'):
            lc = self.L.ToolLifecycle('T')
            lc.activate()
            released = []
            lc.on_transition('main', 'move', undo_depth=0)
            lc.acquire('timer', lambda: released.append('timer'))
            lc.acquire('defer', lambda: released.append('defer'))
            if end == 'finish':
                lc.on_transition('move', 'main')
            elif end == 'cancel':
                lc.end_operation('esc', outcome='cancelled')
            else:
                lc.deactivate('session end')
            self.assertEqual(released, ['defer', 'timer'], end)        # reverse order
            self.assertEqual(lc.live(), 0, end)

    def test_release_isolated_and_idempotent(self):
        lc = self.lc
        lc.activate()
        lc.on_transition('main', 'move')
        calls = []
        def boom(): raise RuntimeError('broken')
        lc.acquire('a', lambda: calls.append('a'))
        lc.acquire('bad', boom)
        r = lc.acquire('c', lambda: calls.append('c'))
        r.release()                                 # early release (exit callback)
        r.release()
        lc.on_transition('move', 'main')
        self.assertEqual(calls, ['c', 'a'])         # 'bad' failed, 'a' still released
        self.assertEqual([f[1] for f in lc.failures], ['bad'])
        self.assertEqual(lc.live(), 0)

    def test_activation_scope_and_end_hooks(self):
        lc = self.lc
        lc.activate()
        out = []
        lc.acquire('widget timer', lambda: out.append('widget'), scope='activation')
        lc.acquire('no operation running', lambda: out.append('orphan'))   # -> activation scope
        lc.end_hooks.append(lambda reason: out.append(f'hook:{reason}'))
        lc.on_transition('main', 'grab')
        lc.on_transition('grab', 'main')
        self.assertEqual(out, ['hook:grab -> main'])
        lc.deactivate('switch')
        self.assertEqual(out, ['hook:grab -> main', 'orphan', 'widget'])

    def test_no_nested_operations(self):
        lc = self.lc
        lc.activate()
        lc.begin_operation('move')
        with self.assertRaises(self.L.LifecycleError):
            lc.begin_operation('rotate')
        self.assertIsNone(self.L.ToolLifecycle('x').end_operation())

    def test_custom_idle_states(self):
        lc = self.L.ToolLifecycle('RF', idle_states=('main', 'loading', None))
        lc.activate()
        lc.on_transition(None, 'loading')
        lc.on_transition('loading', 'main')
        self.assertFalse(lc.is_operating)
        lc.on_transition('main', 'rotate selected', undo_depth=7)
        self.assertTrue(lc.is_operating)


def _on_state_fns(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef): continue
        for d in fn.decorator_list:
            if isinstance(d, ast.Call) and getattr(d.func, 'attr', '') == 'on_state':
                args = [a.value for a in d.args if isinstance(a, ast.Constant)]
                yield fn, args[0], (args[1] if len(args) > 1 else 'main')


class TestToolLifecycleStatic(unittest.TestCase):
    def tool_files(self):
        return sorted(list(RF_DIR.glob('tools/*/*.py')) + list(RF_DIR.glob('widgets/*.py')))

    def test_tool_timers_go_through_the_lifecycle(self):
        """A timer started with actions.start_timer() outlived the session if its exit callback never ran."""
        offenders = []
        for p in self.tool_files():
            for i, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
                if 'actions.start_timer(' in line.split('#')[0]:
                    offenders.append(f'{p.relative_to(RF_DIR)}:{i}')
        self.assertEqual(offenders, [])

    def test_operation_states_handle_cancel(self):
        """Every operation state (not a hover/preview mode) handles cancel (Escape / right click)."""
        missing = []
        for p in self.tool_files():                     # (phase 3c: the session state machine is removed)
            for fn, state, sub in _on_state_fns(p):
                if sub != 'main' or state in NON_CANCELABLE_STATES: continue
                if 'cancel' not in ast.unparse(fn):
                    missing.append(f'{p.relative_to(RF_DIR)}:{fn.lineno} {state}')
        self.assertEqual(missing, [])

    def test_states_with_resources_release_them_in_exit(self):
        """An enter callback that starts a timer has an exit callback that stops it."""
        problems = []
        for p in self.tool_files():
            fns = list(_on_state_fns(p))
            exits = {s for _, s, sub in fns if sub == 'exit'}
            for fn, state, sub in fns:
                if sub == 'enter' and 'start_timer(' in ast.unparse(fn) and state not in exits:
                    problems.append(f'{p.relative_to(RF_DIR)} {state}')
        self.assertEqual(problems, [])

    def test_native_context_free_deactivates_tools_first(self):
        """(phase 3c: no session end) freeing the native tool context deactivates its tools before it lets go of the target."""
        src = (RF_DIR / 'core' / 'context.py').read_text(encoding='utf-8')
        fn = src[src.index('    def free(self):'):src.index('    def _sources_key')]
        self.assertLess(fn.index(".deactivate("), fn.index("'rftarget'"))

    def test_tool_switch_deactivates_previous_tool(self):
        src = (RF_DIR / 'core' / 'parts' / 'tools.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_select_rftool')
        body = ast.unparse(fn)
        self.assertIn('.deactivate(', body)
        self.assertLess(body.index('.deactivate('), body.index('.activate(', body.index('.deactivate(') + 5))

    def test_unregister_frees_native_context_and_timers(self):
        """(phase 3c: no session) unregister frees the native tool context and stops every timer before the classes go."""
        src = (RF_DIR / 'registration.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'unregister')
        body = ast.unparse(fn)
        self.assertIn('native_ui.unregister()', body)          # (-> native_core.unregister: RQToolContext.free_instance)
        self.assertIn('TimerHandler.stop_all()', body)
        self.assertLess(body.index('TimerHandler.stop_all()'), body.index('unregister_class'))
        nc = (RF_DIR / 'core' / 'context.py').read_text(encoding='utf-8')
        self.assertIn('RQToolContext.free_instance()', nc[nc.index('def unregister'):])


if __name__ == '__main__':
    unittest.main()
