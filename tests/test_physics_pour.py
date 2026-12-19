"""house_physics round 4, task C's liquid rule (house_physics/pour.py, standard library): Torricelli outflow, the head of
a tilted box's liquid above its opening, and a ballistic jet crossing the jug's mouth disc."""
import math
import unittest

from house_physics import pour

L, H, D = 0.09, 0.22, 0.06          # HOUSE's inner_size_m of the broth carton (x across the tilt, z up, y deep)


class PourRuleTests(unittest.TestCase):
    def test_volume_below_a_level(self):
        self.assertAlmostEqual(pour.volume_below(H / 2.0, 0.0, L, H, D), L * H * D, places=9)
        self.assertAlmostEqual(pour.volume_below(0.0, 0.0, L, H, D), L * H * D / 2.0, places=9)
        self.assertAlmostEqual(pour.volume_below(0.0, math.radians(30), L, H, D), L * H * D / 2.0, places=8)

    def test_the_head_of_an_upright_and_a_tilted_carton(self):
        v = 0.95 * L * H * D
        self.assertAlmostEqual(pour.head_m(v, 0.0, L, H, D), -0.05 * H, places=5)   # upright: 5 % below the top
        heads = [pour.head_m(0.5 * L * H * D, t, L, H, D) for t in (0.0, 30.0, 60.0, 80.0)]
        self.assertEqual(heads, sorted(heads))                                     # tipping raises it at the spout
        self.assertLess(heads[0], 0.0)
        self.assertGreater(heads[-1], 0.0)

    def test_torricelli(self):
        q = pour.outflow_lps(0.05, 30, 10.0)
        self.assertAlmostEqual(q, 1000 * 0.6 * math.pi * 0.015 ** 2 * math.sqrt(2 * 9.81 * 0.05), places=9)
        self.assertEqual(pour.outflow_lps(0.05, 30, 0.06), 0.06)                   # HOUSE's slow rate caps it
        self.assertEqual(pour.outflow_lps(-0.01, 30, 0.25), 0.0)

    def test_a_ballistic_jet(self):
        x, y = pour.jet_landing((0.0, 0.0, 1.0), (1.0, 0.0, 0.0), 0.0)
        self.assertAlmostEqual(x, math.sqrt(2.0 / 9.81))
        self.assertEqual(y, 0.0)
        self.assertIsNone(pour.jet_landing((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 0.5))
        self.assertTrue(pour.delivered((0.03, 0.0), (0.0, 0.0), 0.05))
        self.assertFalse(pour.delivered((0.06, 0.0), (0.0, 0.0), 0.05))
        self.assertFalse(pour.delivered(None, (0.0, 0.0), 0.05))
