"""The slow set (docs/CONVENTIONS.md "The slow set"): the standing-water test of tests/test_climate.py, run with every
domain and every system over two 4-day waits (about 11 CPU seconds). Its twin there (..._at_the_models_period) runs only
climate.slow through the waits. The twin's tank age and bacteria equalled this run's when measured, but both are closed
forms in time (moisture.age_tanks), so that equality says little and is not asserted. CI's slow job runs this file;
locally: python tools/green_tests.py 4 "slow_*.py".
"""
import unittest

from tests import test_climate as T
from tests.test_climate import CC, ent, wait


class HumidityTests(T.HumidityTests):
    def test_standing_water_ages_and_grows_bacteria_over_days(self):
        # periodic system climate.slow (300 s): a tank left standing for 4 days goes off; an empty one does not
        env = self.house(tank_l=2.0, on=False).env()
        wait(env, 4 * 86400)
        t = ent(env, "tank")
        self.assertAlmostEqual(t["water_age_h"], 96.0, delta=0.2)
        self.assertGreater(t["contamination"]["bacteria"], 0.3)
        env2 = self.house(tank_l=0.0, on=False).env()
        wait(env2, 4 * 86400)
        self.assertLess(CC.num((ent(env2, "tank").get("contamination") or {}).get("bacteria")), 0.01)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([HumidityTests("test_standing_water_ages_and_grows_bacteria_over_days")])
