"""The slow set (docs/CONVENTIONS.md "The slow set"): two multi-day tests of tests/test_outdoor_plants.py, run with every
domain and every system: weeds regrow over 11 days, a hot compost pile over 10 (about 70 and 60 CPU seconds). Their twins
there (..._at_the_models_period) run only the domain's own model through the wait. The compost test also asserts that
its twin's model fields equal this run's: measured exact, no tolerance. The weed test claims no equality: what its
twin would share with this run is weeds_regrown, a counter (1 == 1 when measured), which says little. CI's slow job runs
this file; locally: python tools/green_tests.py 4 "slow_*.py".
"""
import unittest

from tests import test_outdoor_plants as T
from tests.test_outdoor_plants import ent, make, run, stat, status, wait


class GardenTests(T.GardenTests):
    def test_weed_roots_need_tool_in_moist_soil_and_desired_plants_count(self):
        setup = [{"op": "helper", "name": "outdoor_plants.garden_bed", "args": {"room": "backyard", "size": [3.0, 1.0], "rwc": 0.6, "plants": [
            {"species": "dandelion", "role": "weed", "spos": [0.3, 0.3]}, {"species": "dandelion", "role": "weed", "spos": [1.3, 0.3]},
            {"species": "dill", "role": "volunteer", "owner_wants": "keep", "spos": [2.3, 0.3]}]}},
            {"op": "spawn", "type": "hand_weeder", "robot_hand": "right", "var": "weeder"}]
        env, b = make(setup)
        w1, w2, dill = b["plants"]
        run(env, b, [{"skill": "approach", "target": "{bed}"}, {"do": "weed", "target": "{bed}", "select": [w1], "method": "tool"},
                     {"do": "weed", "target": "{bed}", "select": [w2], "method": "pull"}], strict=True)
        self.assertEqual(len(ent(env, b["bed"]).get("_fragments", [])), 1)
        wait(env, 3600 * 24 * 11)
        self.assertGreaterEqual(stat(env, "weeds_regrown"), 1)
        env, b = make(setup)
        run(env, b, [{"skill": "approach", "target": "{bed}"}, {"do": "weed", "target": "{bed}", "select": [b["plants"][2]], "method": "tool"}], strict=True)
        self.assertEqual(stat(env, "desired_removed"), 1)


class CompostPoolTests(T.CompostPoolTests):
    def test_hot_pile_heats_then_goes_anaerobic_without_turning(self):
        env, b = make([{"op": "helper", "name": "outdoor_plants.compost", "args": {"room": "backyard", "state": {"greens_kg": 60, "browns_kg": 90, "o2": 1.0, "moisture": 0.5, "temp_c": 20}}}],
                      house={"dwelling": "house"})
        wait(env, 3600 * 24 * 2)
        self.assertGreater(ent(env, b["bin"])["compost"]["temp_c"], 35)
        fine_48h = T.compost_model(env, b)                              # capture: for twin == fine below
        wait(env, 3600 * 24 * 8)
        self.assertTrue(status(env, b["bin"])["anaerobic"])
        # twin == fine: the compost model alone, at its 600 s period, gives exactly these fields at 48 h and 240 h
        self.assertEqual(self.hot_pile_at_the_models_period(), (fine_48h, T.compost_model(env, b)))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([GardenTests("test_weed_roots_need_tool_in_moist_soil_and_desired_plants_count"),
                               CompostPoolTests("test_hot_pile_heats_then_goes_anaerobic_without_turning")])
