"""The slow set (docs/CONVENTIONS.md "The slow set"): the avocado ripening test of tests/test_food.py, run with every
domain and every system over 48 h (about 11 CPU seconds). Its twin there (..._at_the_models_period) runs only food.safety
through the waits. The twin's ripeness equalled this run's when measured, but ripening is linear in time while the fruit
stays above 10 C, so that equality says little and is not asserted. CI's slow job runs this file; locally:
python tools/green_tests.py 4 "slow_*.py".
"""
import unittest

from tests import test_food as T
from tests.test_food import ent, food, scene


class DatesAndReports(T.DatesAndReports):
    def test_ripening_bananas_on_counter_and_ripeness_report(self):
        env, b, r = scene([{"op": "spawn", "var": "avo", "type": "avocado", "on": "{counter}", "props": {"food": {"ripeness": 0.3}}}])
        r.skill("approach", target=b["avo"])
        r.do("inspect", target=b["avo"], where="closely")
        r.do("report", target=b["avo"], field="ripe", value=False)
        self.assertTrue(ent(env, b["avo"])["_report_check"]["ripe"])
        r.do("wait", seconds=86400)
        r.do("wait", seconds=86400)
        self.assertGreater(food(env, b["avo"])["ripeness"], 0.6)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([DatesAndReports("test_ripening_bananas_on_counter_and_ripeness_report")])
