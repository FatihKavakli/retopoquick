"""B: lifecycle building blocks that need Blender: FSM transitions/listeners, window-manager timers (M10)."""

import unittest

import bpy

from tests.blender import rf_headless


def fsm_mod():
    return rf_headless.module('addon_common.common.fsm')


def timers_mod():
    return rf_headless.module('addon_common.common.timerhandler')


def make_machine():
    FSM = fsm_mod().FSM

    class Machine:
        def __init__(self):
            self.log = []
            self.ret = None
            self.fsm = FSM(self, start='main')

        @FSM.on_state('main')
        def main(self):
            r, self.ret = self.ret, None
            return r

        @FSM.on_state('move', 'enter')
        def move_enter(self): self.log.append('enter move')

        @FSM.on_state('move')
        def move(self):
            r, self.ret = self.ret, None
            return r

        @FSM.on_state('move', 'exit')
        def move_exit(self): self.log.append('exit move')

    return Machine()


class TestFSMTransitions(unittest.TestCase):
    def test_listener_sees_every_change(self):
        m = make_machine()
        seen = []
        m.fsm.add_transition_listener(lambda a, b: seen.append((a, b)))
        m.fsm.update()                       # None -> main
        m.ret = 'move'; m.fsm.update(); m.fsm.update()
        m.ret = 'main'; m.fsm.update(); m.fsm.update()
        m.fsm.force_set_state('move')
        m.fsm.force_set_state('main', call_exit=True)
        self.assertEqual(seen, [(None, 'main'), ('main', 'move'), ('move', 'main'), ('main', 'move'), ('move', 'main')])
        self.assertEqual(m.log, ['enter move', 'exit move', 'enter move', 'exit move'])

    def test_failing_listener_does_not_break_the_machine(self):
        m = make_machine()
        m.fsm.add_transition_listener(lambda a, b: 1 / 0)
        m.fsm.update()
        m.ret = 'move'; m.fsm.update(); m.fsm.update()
        self.assertEqual(m.fsm.state, 'move')

    def test_tuple_return_with_state(self):
        """RF3: next() on a set and tuple - set raised TypeError for ('state', 'other')."""
        m = make_machine()
        m.fsm.update()
        m.ret = ('move', 'extra')
        ret = m.fsm.update()
        self.assertEqual(ret, ('extra',))
        m.fsm.update()
        self.assertEqual(m.fsm.state, 'move')


class TestTimerHandler(unittest.TestCase):
    def test_live_count_and_stop_all(self):
        TH = timers_mod().TimerHandler
        base = TH.live_count()
        ctx = bpy.context
        a = TH(10, context=ctx)
        b = TH(10, context=ctx, enabled=False)
        self.assertEqual(TH.live_count(), base + 1)
        b.start()
        self.assertTrue(a.running and b.running)
        a.done(); a.done()                   # idempotent
        self.assertEqual(TH.live_count(), base + 1)
        self.assertGreaterEqual(TH.stop_all(), 1)
        self.assertFalse(b.running)
        self.assertEqual(TH.live_count(), 0)



class TestBoundAreaInOtherWorkspace(unittest.TestCase):
    def test_area_found_when_window_shows_another_workspace(self):
        """A session's 3D View is restored even after the window switched workspace (M10 guard)."""
        BS = rf_headless.module('addon_common.common.blender').BlenderSettings
        win = bpy.context.window_manager.windows[0]
        other = next((ws for ws in bpy.data.workspaces if ws != win.workspace and ws.screens), None)
        if other is None:
            self.skipTest('no second workspace in this startup file')
        area = next((a for a in other.screens[0].areas if a.type == 'VIEW_3D'), None)
        if area is None:
            self.skipTest('second workspace has no 3D View')
        saved = (BS._bound_area_ptr, BS._bound_window_ptr)
        try:
            BS._bound_area_ptr = area.as_pointer()
            BS._bound_window_ptr = win.as_pointer()
            w, a = BS._bound_window_area()
            self.assertEqual(a.as_pointer(), area.as_pointer())
            self.assertEqual(w.as_pointer(), win.as_pointer())
        finally:
            BS._bound_area_ptr, BS._bound_window_ptr = saved

if __name__ == '__main__':
    unittest.main()
