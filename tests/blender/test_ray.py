"""B: Ray length when the view starts close to (or past) the ray's end, as happens zoomed in on a source."""

import unittest

from tests.blender import rf_headless


class RayLengthTest(unittest.TestCase):
    """A ray's usable length is its end minus its start, never negative."""

    def setUp(self):
        self.Ray = rf_headless.module('lib.maths').Ray

    def test_normal_ray(self):
        r = self.Ray((0, 0, 0), (0, 0, 1), min_dist=0.01, max_dist=2.0)
        self.assertAlmostEqual(r.max, 1.99, places=6)

    def test_end_before_start_is_empty(self):
        r = self.Ray((0, 0, 0), (0, 0, 1), min_dist=0.01, max_dist=-0.05)
        self.assertEqual(r.max, 0.0)


if __name__ == '__main__':
    unittest.main()
