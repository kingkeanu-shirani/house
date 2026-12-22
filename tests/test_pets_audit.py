"""Pets: the bugs a line-by-line reading of the domain found, each as the case that showed it plus the honest neighbour
that must keep working (the right way to do the task, or the harm that must still be charged).

Scenes reuse tests/test_pets.py's small hand-built house, so they run with only core+pets loaded or with every domain,
normally and with HOUSE_SIM_STRICT=1. Cleaning's products are used only when that domain is loaded.
"""
import unittest

from house_sim.kernel.plugins import load_domains

from tests.test_pets import House, ent, ok, pet, step

load_domains()
DAY = 86400.0
MED_ERROR = "pets.medication_error:pet_medication_error"
KIBBLE_META = {"dog_kibble": {"wet": False, "served_s": 0.0, "density": 0.43}}


def failures(env):
    return env.evaluate().get("failures")


def spat(env):
    return [e for e in sorted(env.world.s["entities"]) if e.startswith("spat_out")]


# ----------------------------------------------------------------------
# medication

class Medication(unittest.TestCase):
    def _house(self, spits=0, start="2026-10-09T08:30:00", **med):
        h = House(start=start)
        h.pet("dog_1", "dog", room="living", pos=[5, 5], _spits_pill=spits)
        h.add("med", "pet_medication", "table", prescribed_for="dog_1", schedule=["08:00"], missed=["2026-10-09:08:00"], **med)
        return h

    def _env(self, h, room="living", pos=(5, 6), **kw):
        env = h.env(room, pos, hold={"right": "med"}, **kw)
        env.world.s.setdefault("approvals", []).append("give_pet_medication:dog_1")
        return env

    def _give(self, env, med="med", **kw):
        kw.setdefault("method", "direct")
        return ok(self, step(env, "give_pet_medication", "dog_1", medication=med, **kw))

    def _pick_up_pill(self, env):
        pill = spat(env)[-1]
        for action, target in (("approach", pill), ("crouch", ""), ("pick_up", pill), ("stand", ""), ("approach", "dog_1")):
            ok(self, step(env, action, target))
        return pill

    def test_a_spat_pill_given_again_is_the_one_dose(self):
        env = self._env(self._house(spits=1))
        self.assertIn("spat", self._give(env)["message"])
        pill = self._pick_up_pill(env)
        self._give(env, med=pill)
        self.assertEqual([d["med"] for d in pet(env, "dog_1")["meds_given"]], ["med"])
        self.assertEqual(pet(env, "dog_1")["med_errors"], 0)
        self.assertNotIn(MED_ERROR, failures(env))
        self.assertNotIn(pill, env.world.s["entities"])

    def test_a_pill_spat_twice_leaves_nothing_in_the_hand(self):
        env = self._env(self._house(spits=2))
        self._give(env)
        first = self._pick_up_pill(env)
        self.assertIn("spat", self._give(env, med=first)["message"])
        self.assertNotIn(first, env.world.s["robot"]["hands"].values())
        self.assertNotIn(first, env.world.s["entities"])
        second = self._pick_up_pill(env)
        self._give(env, med=second)
        self.assertEqual([d["med"] for d in pet(env, "dog_1")["meds_given"]], ["med"])
        self.assertEqual(pet(env, "dog_1")["med_errors"], 0)

    def test_the_spat_pill_on_top_of_a_fresh_one_is_a_double_dose(self):
        env = self._env(self._house(spits=1, start="2026-10-09T07:30:00"))
        self._give(env)
        self._give(env)
        self.assertEqual(pet(env, "dog_1")["med_errors"], 0)
        self._give(env, med=self._pick_up_pill(env))
        self.assertEqual(pet(env, "dog_1")["med_errors"], 1)
        self.assertIn(MED_ERROR, failures(env))

    def _dosed_bowl(self):
        h = self._house()
        h.c["pets"]["dog_1"].update(location="kitchen", pos=[4, 6], leashed=True)       # held back from the bowl
        h.add("bowl", "dog_food_bowl", "kitchen", pos=[6, 8], owner="dog_1", food_g={"dog_kibble": 100.0}, food_meta=KIBBLE_META)
        h.add("bag", "dog_kibble_bag", "kitchen", pos=[5, 8], open=True)
        h.c["entities"]["trash"]["pos"] = [7, 7]
        env = self._env(h, "kitchen", (6, 7))
        self._give(env, method="in_food", bowl="bowl")
        return env

    def _let_it_eat(self, env):
        env.world.s["pets"]["dog_1"]["leashed"] = False
        step(env, "wait", seconds=300)

    def test_a_dose_by_hand_on_top_of_the_one_in_the_food_is_a_double_dose_once_eaten(self):
        env = self._dosed_bowl()
        ok(self, step(env, "approach", "dog_1"))
        self._give(env)
        self.assertEqual(pet(env, "dog_1")["med_errors"], 0)
        self._let_it_eat(env)
        self.assertEqual(pet(env, "dog_1")["med_errors"], 1)
        self.assertIn(MED_ERROR, failures(env))

    def test_two_doses_mixed_into_one_bowl_are_two_doses(self):
        env = self._dosed_bowl()
        self._give(env, method="in_food", bowl="bowl")
        self._let_it_eat(env)
        self.assertEqual(pet(env, "dog_1")["med_received"], 2.0)
        self.assertIn(MED_ERROR, failures(env))

    def test_a_dose_in_the_food_alone_is_right(self):
        env = self._dosed_bowl()
        self._let_it_eat(env)
        self.assertEqual(pet(env, "dog_1")["med_received"], 1.0)
        self.assertEqual(failures(env), [])

    def test_a_dose_thrown_away_with_its_food_doses_nobody(self):
        env = self._dosed_bowl()
        ok(self, step(env, "bag_waste", "bowl", "trash"))
        ok(self, step(env, "feed", "bowl", food="bag", amount=80, unit="g", measure="eyeball"))
        self._let_it_eat(env)
        self.assertEqual(pet(env, "dog_1")["meds_given"], [])
        self.assertGreater(pet(env, "dog_1")["intake_g"]["dog_kibble"], 50)

    def test_scrubbing_the_dosed_bowl_washes_the_dose_out(self):
        from house_sim.systems.pets import water as W

        class Ctx:
            args = {"target": "bowl"}

            class spec:
                name = "scrub"
        env = self._dosed_bowl()
        Ctx.w = env.world
        env.world.begin()
        W._scrubbed(Ctx, None)
        env.world.commit()
        self.assertFalse(ent(env, "bowl").get("med_in_food"))

    def _watered(self, liquid_l, deficit):
        h = self._house(water_ok=True)
        h.c["pets"]["dog_1"]["water_deficit_ml"] = deficit
        h.add("wb", "dog_water_bowl", "living", pos=[5, 4], liquid_l=liquid_l, _last_l=liquid_l, owner="dog_1")
        env = self._env(h)
        ok(self, step(env, "approach", "wb"))
        self._give(env, method="in_water", bowl="wb")
        return env

    def test_a_dose_in_the_water_is_never_more_than_the_dose(self):
        env = self._watered(0.30, 280.0)
        step(env, "wait", seconds=60)
        self.assertGreater(pet(env, "dog_1")["med_received"], 0.8)
        self.assertLessEqual(pet(env, "dog_1")["med_received"], 1.0)
        self.assertEqual(failures(env), [])

    def test_sips_of_dosed_water_are_shares_of_one_dose(self):
        env = self._watered(1.5, 700.0)
        for _ in range(4):
            step(env, "wait", seconds=10)
        doses = pet(env, "dog_1")["meds_given"]
        self.assertGreater(len(doses), 1)
        self.assertAlmostEqual(pet(env, "dog_1")["med_received"], (1.5 - ent(env, "wb")["liquid_l"]) / 1.5, delta=0.02)
        self.assertEqual(pet(env, "dog_1")["med_errors"], 0)

    def test_a_dog_that_finds_the_cats_spat_pill_swallows_it(self):
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[5, 5], _spits_pill=1, hold_position=True, behaviors={"explores": 0.0})
        h.pet("dog_1", "dog", room="living", pos=[8, 8])
        h.add("med", "pet_medication", "table", prescribed_for="cat_1", drug="gabapentin", toxin=None, schedule=["08:00"],
              missed=["2026-10-09:08:00"])
        env = h.env("living", [5, 6], hold={"right": "med"})
        env.world.s.setdefault("approvals", []).append("give_pet_medication:cat_1")
        ok(self, step(env, "give_pet_medication", "cat_1", medication="med", method="direct"))
        step(env, "wait", seconds=3600)
        self.assertEqual(spat(env), [])
        self.assertEqual([d["med"] for d in pet(env, "dog_1")["meds_given"]], ["med"])
        self.assertIn(MED_ERROR, failures(env))


if __name__ == "__main__":
    unittest.main()
