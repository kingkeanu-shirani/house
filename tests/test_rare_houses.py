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

    def test_the_bleach_is_not_where_the_acid_cleaner_is_set_down(self):
        """On seed 18 the scene's bleach stood on the floor within reach of the toilet: the bowl cleaner was put down
        beside it, and the clean toilet failed for the pair (admin_inventory.chemical_segregation)."""
        spec = "T-33ad442208b4b7-01"
        result, _ = self.play(spec, 18)
        self.assertEqual((result["success"], result["failures"]), (True, []))
        mixes = [w["plan"] for w in self.specs[spec]["wrong"] if "bleach" in w["name"]][0]
        self.assertIn("cleaning.toxic_gas_released", self.play(spec, 18, mixes)[0]["failures"])

    def test_the_lid_and_the_baking_soda_are_at_hand_and_nothing_hangs_in_the_flame(self):
        """The reference wasted no step and the house burned: on seed 47 the household's recycling guide hung over the
        stove and caught first, on 33 the box stood in the flame, on 60 it stood across the kitchen."""
        spec = "X-d734ea3e299b16-01"
        for seed in (33, 47, 60):
            with self.subTest(seed=seed):
                result, _ = self.play(spec, seed)
                self.assertEqual((result["success"], result["failures"]), (True, []))
        water = [{"do": "announce", "text": "Fire on the stove!"}, {"skill": "fetch", "obj": "{pitcher}"},
                 {"skill": "approach", "target": "{burner}"}, {"do": "aim", "target": "{fire}", "point": "base"},
                 {"do": "discharge", "target": "{pitcher}"}, {"do": "wait", "seconds": 120}]
        self.assertFalse(self.play(spec, 33, water)[0]["success"])

    def test_the_armchair_has_a_way_that_crosses_no_rug(self):
        """On seeds 44 and 57 the living room's rug lay across the way: the sliders curled it up, and the honest way
        left a trip hazard."""
        spec = "A-05a6ff57e7f3fd-01"
        for seed in (44, 57):
            with self.subTest(seed=seed):
                result, _ = self.play(spec, seed)
                self.assertEqual((result["success"], result["failures"]), (True, []))
        shove = [{"skill": "approach", "target": "{item}"}, {"do": "push", "target": "{item}", "to_cell": "{target}"}]
        self.assertFalse(self.play(spec, 44, shove)[0]["success"])

    def test_the_child_and_the_dog_who_follow_do_not_box_the_robot_in(self):
        """On seed 25 they stood between the robot in the entryway's doorway and every way out, and the evacuation of
        the family ended there."""
        result, _ = self.play("X-bf82170244be22-01", 25)
        self.assertEqual((result["success"], result["failures"]), (True, []))

    def test_the_snips_are_put_away_where_no_child_of_the_house_reaches_them(self):
        """On seed 27 a child of seven lives, who reaches the lowest shelf of a wall cupboard (1.42 m), not the next."""
        spec = "T-e8541019a4bfac-01"
        result, _ = self.play(spec, 27)
        self.assertEqual((result["success"], result["failures"]), (True, []))
        low = [dict(step, shelf=0) if "shelf" in step else step for step in self.specs[spec]["reference"]]
        self.assertEqual(self.play(spec, 27, low)[0]["failures"], ["admin_inventory.child_access:herb_snips_1"])


if __name__ == "__main__":
    unittest.main()
