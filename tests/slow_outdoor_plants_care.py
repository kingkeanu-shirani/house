"""The slow set (docs/CONVENTIONS.md "The slow set"): four multi-day tests of tests/test_outdoor_plants.py, run with every
domain and every system: houseplants dry out over 4 days, a pot without drainage rots over 3, pests spread over 3, a damp
cushion sealed in a box mildews over 50 h (about 26, 20, 20 and 14 CPU seconds). Their twins there
(..._at_the_models_period) run only outdoor_plants' systems through the wait. The drainage, pests and cushion tests also
assert that their twin's root rot, pest and mildew fields equal this run's: measured exact, no tolerance. The dry-out
twin is not equal to its run (other domains warm the room), so no equality is claimed for it. CI's slow job runs this
file; locally: python tools/green_tests.py 4 "slow_*.py".
"""
import json
import unittest

from house_sim.systems.outdoor_plants import plants as P
from tests import test_outdoor_plants as T
from tests.test_outdoor_plants import CAN, ent, make, run, stat, status, wait


class WateringTests(T.WateringTests):
    def test_pot_without_drainage_waterlogs_and_overflowing_saucer_damages_wood(self):
        env, b = self.env, self.b
        run(env, b, [{"skill": "approach", "target": "{p4}"}, {"do": "water_plant", "target": "{p4}", "until": "drainage"}], strict=True)
        pot = ent(env, b["pot4"])
        self.assertGreater(pot["medium"].get("standing_l", 0.0) + pot["medium"]["moisture"], 0.6)
        wait(env, 3600 * 24 * 3)
        self.assertGreater(ent(env, b["p4"]).get("root_rot", 0.0), 0.1)
        env2, b2 = make([{"op": "helper", "name": "outdoor_plants.houseplants", "args": {"plants": [{"species": "pothos", "rwc": "dry", "on": "table", "size": "small", "pot_d": 12}]}},
                         {"op": "spawn", "type": "generic_item", "robot_hand": "right", "var": "can", "props": CAN}])
        table = ent(env2, b2["saucer1"])["location"]
        env2.world.s["entities"][table]["material"] = "wood"
        run(env2, b2, [{"skill": "approach", "target": "{p1}"}, {"do": "water_plant", "target": "{p1}", "amount_l": 2.5}], strict=True)
        self.assertGreaterEqual(stat(env2, "spills"), 1)
        self.assertGreaterEqual(stat(env2, "damage"), 1)
        # twin == fine: outdoor_plants' systems alone (a fresh scene, the same drench) give exactly this run's root rot
        self.assertEqual(self.drench_at_the_models_period(*self.houseplants()), ent(env, b["p4"]).get("root_rot", 0.0))

    def test_plants_dry_out_over_days_and_wilt_without_water(self):
        env, b = self.env, self.b
        before = P.plant_rwc(env.world, b["p1"])
        wait(env, 3600 * 24 * 4)
        self.assertLess(P.plant_rwc(env.world, b["p1"]), before)
        self.assertLess(ent(env, b["p1"])["health"], 1.0)


class PlantCareTests(T.PlantCareTests):
    def test_pests_hidden_until_undersides_checked_and_spread_to_neighbors(self):
        env, b = make([{"op": "helper", "name": "outdoor_plants.houseplants", "args": {"plants": [
            {"species": "pothos", "on": "table", "pests": {"kind": "aphids", "severity": 0.6, "where": "leaf_underside"}}, {"species": "monstera", "on": "table"}]}}])
        run(env, b, [{"skill": "approach", "target": "{p1}"}])
        self.assertNotIn("pests", json.loads(env.step("inspect", b["p1"])["message"]))
        self.assertIn("pests", json.loads(env.step("inspect", b["p1"], where="under")["message"]))
        wait(env, 3600 * 24 * 3)
        self.assertTrue(ent(env, b["p2"]).get("pests"))
        # twin == fine: outdoor_plants' systems alone give exactly this run's pest fields
        self.assertEqual(self.pests_at_the_models_period(), T.pest_fields(env, b))


class WeatherPatioTests(T.WeatherPatioTests):
    def test_sealing_damp_cushion_flags_mildew_risk(self):
        env, b = make([{"op": "helper", "name": "outdoor_plants.patio_set", "args": {"chairs": 1, "cushions": "out", "damp_cushions": 1, "deck_box": {}}}])
        c1 = b["cushions"][0]
        run(env, b, [{"skill": "outdoor_plants.put_all", "items": [c1], "dest": "{deck_box}"}, {"skill": "close", "target": "{deck_box}"}, {"do": "wait", "seconds": 1200}], strict=True)
        self.assertTrue(status(env, c1).get("mildew_risk"))
        wait(env, 3600 * 50)
        self.assertGreater((ent(env, c1).get("soil") or {}).get("mildew", 0.0), 0.0)
        # twin == fine: the mildew's owner alone (outdoor_plants.weather_slow) gives exactly this run's mildew fields
        # (docs/CONVENTIONS.md 5 wet-storage mildew; plumbing_liquids' closed-wet step used to add 0.25 on top)
        self.assertEqual(self.cushion_at_the_models_period(), T.mildew_fields(env, b))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([WateringTests("test_pot_without_drainage_waterlogs_and_overflowing_saucer_damages_wood"),
                               WateringTests("test_plants_dry_out_over_days_and_wilt_without_water"),
                               PlantCareTests("test_pests_hidden_until_undersides_checked_and_spread_to_neighbors"),
                               WeatherPatioTests("test_sealing_damp_cushion_flags_mildew_risk")])
