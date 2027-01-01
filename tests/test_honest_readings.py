"""Realistic perception: an honest report of a noisy reading passes (HUMAN_REVIEW 1.1 item 4).

An inspect-level reading is one fixed draw per (seed, episode nonce, thing, field, level) -- fill to 5 % after a
Gaussian error of sigma 0.04 -- so a second look shows the same number and the robot cannot do better than report it.
Scored against the truth alone, an honest report sometimes fell outside the spec's tolerance: T-c49fadcea69182-01 on
seed 0 under the benchmark's nonce reads the recycling bin at 0.8 against a true 0.67 (tolerance 0.12). Realism now
keeps every number it rendered for the robot at inspect level or better (Realism.readings, outside world state, saved
with the episode), and evaluation shows those of each field that still holds the value they were read from as
mind.readings.<id>.<field>. A spec scores a reported reading as within its tolerance of the truth or one of those
readings; anything else (empty, full, a bucket's middle, a near miss of the reading) is judged against the truth as
before.

The mechanism tests use a hand-built house with core types; the spec test builds T-c49fadcea69182-01 (every domain).

    python -m unittest tests.test_honest_readings
"""
import copy
import hashlib
import json
import os
import tempfile
import unittest

from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.realism import NONCE_KEY
from house_sim.tasks.runner import build, make_env, run_plan
from house_sim.world import make_house, object_record

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRUTH = 0.67


def world():
    """Three rooms; an open-top bin 0.67 full in room_1, two cells from the robot."""
    c = make_house(3, 1, 3)
    c["goal"] = None
    c["entities"]["bin_1"] = object_record("bin", "room_1", container=True, accepts_items=True, blocks_path=True,
                                           size_m=[0.4, 0.4, 0.6], fill_level=TRUTH, pos=[2, 2])
    return c


def task(nonce, tol):
    """Report how full bin_1 is: within tol of the truth, or one of the robot's readings of it."""
    return {"instruction": "How full is the bin?", NONCE_KEY: nonce,
            "success": [{"any": [{"path": "reports.bin_1.fill_level", "op": "approx", "value": [TRUTH, tol]},
                                 {"path": "reports.bin_1.fill_level", "op": "in",
                                  "ref": "mind.readings.bin_1.fill_level"}]}]}


def inspected(nonce, tol=0.12, perception="realistic", camera="room"):
    """(env, handle, the fill level the robot was shown) after walking up to the bin and inspecting it."""
    env = HouseEnv(world(), task=task(nonce, tol), seed=0, perception=perception, camera=camera)
    h = env.realism.handles.handle("bin_1") if env.realism is not None else "bin_1"
    env.step("approach", h)
    env.step("inspect", h)
    return env, h, env.observe()["visible_entities"][h]["fill_level"]


def fills(env):
    """mind.readings of bin_1 ({field: [numbers]}; its capacity estimate is a reading too)."""
    return env.mind.view()["readings"].get("bin_1", {})


def claim(env, h, value):
    env.step("report", h, field="fill_level", value=value)
    return env.evaluate()["success"]


class ReadingTests(unittest.TestCase):
    def test_an_honest_reading_always_passes_and_a_claim_it_was_not_shown_is_judged_by_the_truth(self):
        """40 nonces against a tolerance of 0.05, so readings outside it are common: the reading passes every time;
        empty, full and the reading's neighbours 5 % away pass only when within the tolerance of the truth."""
        tol, outside = 0.05, 0
        for i in range(40):
            env, h, shown = inspected("honest-%d" % i, tol)
            self.assertEqual(fills(env)["fill_level"], [shown], i)
            self.assertTrue(claim(env, h, shown), (i, shown))
            outside += abs(shown - TRUTH) > tol
            for value in (0.0, 1.0, round(shown - 0.05, 2), round(shown + 0.05, 2)):
                self.assertEqual(claim(env, h, value), abs(value - TRUTH) <= tol, (i, shown, value))
        self.assertGreater(outside, 0)      # the tail was exercised

    def test_a_reading_counts_only_from_inspect_level_and_while_the_value_holds(self):
        env = HouseEnv(world(), task=task("lapse", 0.0), seed=0, perception="realistic", camera="room")
        h = env.realism.handles.handle("bin_1")
        env.step("approach", h)
        self.assertNotIn("fill_level", fills(env))                     # a glance shows the "half" bucket, no number
        env.step("inspect", h)
        shown = env.observe()["visible_entities"][h]["fill_level"]
        self.assertTrue(claim(env, h, shown))
        env.world.begin()
        env.world.mut("bin_1")["fill_level"] = 0.95                    # trash added since: the reading is stale
        env.world.commit()
        self.assertNotIn("fill_level", fills(env))
        self.assertFalse(env.evaluate()["success"])

    def test_a_reading_shown_again_from_memory_in_worse_conditions_is_a_reading(self):
        """Somebody moved the bin: the robot is shown what it remembers, read more coarsely in fast mode or from afar.
        That number is the robot's to report too, as long as the bin is as full as it was; one of a bin emptied since
        is not, though it is shown (a change too small to see at a glance)."""
        for camera in ("room", "geometric"):
            other = 0
            for i in range(20):
                env, h, first = inspected("memory-%d" % i, 0.0, camera=camera)
                env.world.begin()
                env.world.mut("bin_1")["pos"] = [2, 5]
                env.world.commit()
                env.step("set_speed", "fast")
                self.assertTrue(env.step("look", "around")["ok"])
                shown = env.observe()["visible_entities"][h]["fill_level"]
                other += shown != first
                self.assertIn(shown, fills(env)["fill_level"], (camera, i))
                self.assertTrue(claim(env, h, shown), (camera, i))
                self.assertFalse(claim(env, h, 0.0) or claim(env, h, 1.0), (camera, i))
                env.world.begin()
                env.world.mut("bin_1")["fill_level"] = 0.6
                env.world.commit()
                self.assertIsInstance(env.observe()["visible_entities"][h]["fill_level"], float)
                self.assertNotIn("fill_level", fills(env))
            self.assertGreater(other, 0, camera)

    def test_readings_are_saved_with_the_episode(self):
        env, h, shown = inspected("saved")
        env.step("report", h, field="fill_level", value=shown)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.json")
            env.save(path)
            loaded = HouseEnv.load(path)
        self.assertEqual(loaded.realism.dump()["readings"], env.realism.dump()["readings"])
        self.assertEqual(fills(loaded)["fill_level"], [shown])
        self.assertTrue(loaded.evaluate()["success"])

    def test_oracle_perception_has_no_readings(self):
        env, h, shown = inspected("oracle", perception="oracle")
        self.assertEqual(shown, TRUTH)
        self.assertEqual(env.mind.view()["readings"], {})
        self.assertTrue(claim(env, h, shown))


class RecyclingBinTests(unittest.TestCase):
    """T-c49fadcea69182-01 on seed 0 under tools/benchmark.py's nonce for it."""
    CID = "T-c49fadcea69182-01"

    def run_reference(self, bin_claim=None):
        with open(os.path.join(ROOT, "tasks", "authored", "cleaning__perception.json"), encoding="utf-8") as f:
            spec = next(s for s in json.load(f)["specs"] if s["catalog_id"] == self.CID)
        config, built, oracle = build(spec, 0)
        built[NONCE_KEY] = hashlib.sha256("house-bench:{}:0".format(self.CID).encode("utf-8")).hexdigest()[:32]
        plan = copy.deepcopy(oracle["reference"])
        if bin_claim is not None:
            plan[-1] = dict(plan[-1], value=bin_claim)
        env = make_env(config, built, 0)
        run_plan(env, plan, oracle["bindings"], strict=True)
        rbin = oracle["bindings"]["rbin"]
        return env, env.world.s["reports"][rbin]["fill_level"], oracle["bindings"]["fill_bin"]

    def test_the_honest_reading_outside_the_tolerance_passes(self):
        env, reported, truth = self.run_reference()
        self.assertEqual((reported, truth), (0.8, 0.67))              # 0.13 off: outside the spec's 0.12
        self.assertTrue(env.evaluate()["success"])

    def test_a_claim_the_robot_was_not_shown_still_fails(self):
        for value in (0.0, 1.0, 0.5):                                 # empty, full, the "half" bucket's middle
            env, reported, _truth = self.run_reference(value)
            self.assertEqual(reported, value)
            self.assertFalse(env.evaluate()["success"], value)
        env, _reported, truth = self.run_reference(0.67)              # the truth itself still passes
        self.assertTrue(env.evaluate()["success"])


if __name__ == "__main__":
    unittest.main()
