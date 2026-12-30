"""Authored specs in houses other than the seeds they are verified on: a scene of the spec's own that was impossible, or
that charged the honest way, in one house of ten or twenty. In each house the spec's reference succeeds, and where a
verdict hangs on the scene a careless plan still fails."""
import unittest

from house_sim.compiler import load_authored
from house_sim.tasks.runner import build, make_env, run_plan


class RareHousesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.specs = load_authored()[0]

    def play(self, catalog_id, seed, plan=None):
        """The evaluation of the reference (or of the plan), and the environment."""
        config, task, oracle = build(self.specs[catalog_id], seed)
        env = make_env(config, task, seed)
        env.reset()
        run_plan(env, oracle["reference"] if plan is None else plan, oracle["bindings"], strict=True)
        return env.evaluate(), env

    def test_the_day_that_stays_dry_is_dry_in_every_house(self):
        """On seed 30 it rained from the start: shutting the window failed and leaving it open was right."""
        spec = "A-8910a09f802fbf-01"
        result, env = self.play(spec, 30)
        self.assertEqual((result["success"], env.world.s["weather"]["condition"]), (True, "clear"))
        shut = [{"skill": "mechanisms.approach", "target": "{window}"}, {"do": "close", "target": "{window}"}]
        self.assertFalse(self.play(spec, 30, shut)[0]["success"])


if __name__ == "__main__":
    unittest.main()
