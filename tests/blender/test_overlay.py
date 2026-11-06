"""B: viewport overlay logic (retopoflow/overlay.py), the draw handler registry, and theme options (M09)."""

import unittest

import bpy

from tests.blender import rf_headless


def overlay():
    return rf_headless.module('retopoflow.overlay')


def registry():
    return rf_headless.module('addon_common.common.draw_registry')


class FakeClock:
    def __init__(self): self.t = 100.0
    def __call__(self): return self.t


class TestScreenScale(unittest.TestCase):
    def test_scaling(self):
        S = overlay().ScreenScale
        s = S(ui_scale=2.0, pixel_size=2.0)
        self.assertEqual(s.size(6), 12)
        self.assertEqual(s.width(1.5), 3.0)
        self.assertEqual(s.unscale(12), 6)
        self.assertEqual(S(ui_scale=1.0, pixel_size=1.0).width(0.2), 1.0)       # never below one pixel
        self.assertEqual(S(ui_scale=0.0).size(10), 2.5)                         # background mode: clamped
        self.assertEqual(S(ui_scale=1.5, custom=2.0).size(10), 30)

    def test_from_preferences(self):
        s = overlay().ScreenScale.from_preferences(bpy.context.preferences)
        self.assertGreaterEqual(s.ui_scale, 0.25)
        self.assertGreaterEqual(s.pixel_size, 1.0)


class TestTransientOverlays(unittest.TestCase):
    def test_expiry_and_next_redraw(self):
        clock = FakeClock()
        o = overlay().TransientOverlays(clock=clock)
        self.assertIsNone(o.next_expiry())
        o.push('snap', 'A', 0.75)
        o.push('error', 'B', 3.0)
        self.assertEqual(o.get('snap'), 'A')
        self.assertAlmostEqual(o.next_expiry(), 0.75)
        clock.t += 0.8
        self.assertIsNone(o.get('snap'))                 # expired: gone, not stale
        self.assertEqual(o.active(), {'error': 'B'})
        self.assertAlmostEqual(o.next_expiry(), 2.2)
        o.push('snap', 'C', 0.5)                         # replaces, restarts its time
        self.assertAlmostEqual(o.next_expiry(), 0.5)
        clock.t += 10
        self.assertEqual(o.active(), {})
        self.assertIsNone(o.next_expiry())
        o.push('x', 1, 1); o.clear()
        self.assertEqual(len(o), 0)


class TestDrawMemo(unittest.TestCase):
    def test_hits_misses_validity(self):
        m = overlay().DrawMemo(max_entries=3)
        calls = []
        f = lambda v: (lambda: calls.append(v) or v)
        self.assertEqual(m.get(('k', 1), f(1)), 1)
        self.assertEqual(m.get(('k', 1), f(99)), 1)
        self.assertEqual((m.hits, m.misses), (1, 1))
        self.assertEqual(m.get(('k', 1), f(2), is_valid=lambda v: False), 2)    # rejected -> recomputed
        for i in range(5):
            m.get(('n', i), f(i))
        self.assertLessEqual(len(m), 3)                  # bounded


class TestDrawRegistry(unittest.TestCase):
    def setUp(self):
        self.R = registry()
        self.before = self.R.live()

    def tearDown(self):
        self.assertEqual(self.R.live(), self.before)

    def test_draw_handlers_removed_per_owner(self):
        R = self.R
        a, b = object(), object()
        space = bpy.types.SpaceView3D
        noop = lambda: None
        ta = [R.add_draw_handler(a, space, noop, (), 'WINDOW', t) for t in ('PRE_VIEW', 'POST_VIEW', 'POST_PIXEL')]
        tb = R.add_draw_handler(b, space, noop, (), 'WINDOW', 'POST_PIXEL')
        self.assertEqual((R.live(a), R.live(b)), (3, 1))
        self.assertEqual(R.remove_owner(a), {})
        self.assertEqual((R.live(a), R.live(b)), (0, 1))
        self.assertIsNone(R.remove(ta[0]))              # removing twice is harmless
        self.assertIsNone(R.remove(tb))
        self.assertEqual(R.live(b), 0)

    def test_failed_removal_does_not_block_others(self):
        R = self.R
        owner = object()
        class BadSpace:
            def draw_handler_remove(self, *a): raise RuntimeError('cannot remove')
        R._LIVE[-1] = dict(kind='draw', owner=owner, space=BadSpace(), handle=None, region_type='WINDOW', draw_type='POST_PIXEL')
        good = R.add_draw_handler(owner, bpy.types.SpaceView3D, lambda: None, (), 'WINDOW', 'POST_VIEW')
        failures = R.remove_owner(owner)
        self.assertEqual(list(failures), [-1])
        self.assertEqual(R.live(owner), 0)               # the failing one is dropped, the good one removed
        self.assertNotIn(good, R._LIVE)

    def test_timers(self):
        R = self.R
        owner = object()
        fn = lambda: 10.0
        R.add_timer(owner, fn, 5.0)
        self.assertTrue(bpy.app.timers.is_registered(fn))
        self.assertEqual(R.live(owner, kind='timer'), 1)
        R.remove_owner(owner)
        self.assertFalse(bpy.app.timers.is_registered(fn))

    def test_remove_all(self):
        R = self.R
        saved = dict(R._LIVE)
        R._LIVE.clear()
        try:
            o = object()
            R.add_draw_handler(o, bpy.types.SpaceView3D, lambda: None, (), 'WINDOW', 'POST_PIXEL')
            fn = lambda: 1.0
            R.add_timer(o, fn, 5.0)
            self.assertEqual(R.remove_all(), {})
            self.assertEqual(R.live(), 0)
            self.assertFalse(bpy.app.timers.is_registered(fn))
        finally:
            R._LIVE.update(saved)

    def test_gpu_guard_without_gpu_context(self):
        with self.R.GPUStateGuard():
            pass                                         # background: nothing to save, no error


class TestThemeOptions(unittest.TestCase):
    def setUp(self):
        rf_headless.load()
        self.opts_mod = rf_headless.module('config.options')
        self.options = self.opts_mod.options
        self.saved = dict(self.options['overlay color overrides'] or {})

    def tearDown(self):
        self.options['overlay color overrides'] = self.saved
        self.options.clean(force=True)

    def test_overrides_reach_rf_themes(self):
        themes = self.opts_mod.themes
        before = tuple(themes['select'])
        self.options['overlay color overrides'] = {'select': '#ff0000', 'snap edge': (0, 0, 255)}
        self.assertEqual(tuple(themes['select']), (1.0, 0.0, 0.0, 1.0))
        self.assertEqual(tuple(themes['snap edge']), (0.0, 0.0, 1.0, 1.0))      # new role via Themes
        self.options['overlay color overrides'] = {'select': 'garbage'}
        self.assertEqual(tuple(themes['select']), before)                       # invalid -> theme color
        self.options['overlay color overrides'] = {}
        self.assertEqual(tuple(themes['select']), before)

    def test_overlay_theme_from_rf_theme(self):
        themes = self.opts_mod.themes
        T = overlay().OverlayTheme
        t = T(themes.overlay_theme_values(), {'error': '#00ff00'})
        self.assertEqual(t['select'][:3], tuple(themes['select'])[:3])
        self.assertEqual(t['error'], (0.0, 1.0, 0.0, 1.0))
        self.assertEqual(t.problems, [])

    def test_visualization_settings_are_cached(self):
        """RF3's cache check never hit (getattr on a dict): settings were rebuilt on every call."""
        vis = self.opts_mod.visualization
        a = vis.get_target_settings()
        b = vis.get_target_settings()
        self.assertIs(a, b)
        self.options['overlay color overrides'] = {'select': '#0000ff'}
        c = vis.get_target_settings()
        self.assertIsNot(a, c)
        self.assertEqual(tuple(c['point color selected'][:3]), (0.0, 0.0, 1.0))


if __name__ == '__main__':
    unittest.main()
