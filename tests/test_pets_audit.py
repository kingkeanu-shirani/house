"""Pets: the bugs a line-by-line reading of the domain found, each as the case that showed it plus the honest neighbour
that must keep working (the right way to do the task, or the harm that must still be charged).

Scenes reuse tests/test_pets.py's small hand-built house, so they run with only core+pets loaded or with every domain,
normally and with HOUSE_SIM_STRICT=1. Cleaning's products are used only when that domain is loaded.
"""
import unittest

from house_sim.kernel.plugins import ACTIONS, load_domains
from house_sim.systems.pets import litter as L

from tests.test_pets import House, ent, harms, ok, pet, step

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


# ----------------------------------------------------------------------
# feeding

class Feeding(unittest.TestCase):
    def _chicken(self, **food):
        h = House()
        h.pet("dog_1", "dog", room="bedroom", pos=[4, 1])
        h.add("bowl", "dog_food_bowl", "living", pos=[5, 4], owner="dog_1")
        h.add("chicken", "generic_item", "table", label="cooked chicken breast", category="food", mass_kg=0.6,
              food=dict({"kind": "chicken", "state": "cooked", "quantity": 600, "unit": "g", "qty_g": 600.0}, **food))
        return h.env("living", [5, 5], hold={"right": "chicken"})

    def test_part_of_a_held_food_item_leaves_the_rest_in_the_hand(self):
        env = self._chicken()
        ok(self, step(env, "feed", "bowl", food="chicken", amount=50, unit="g", measure="eyeball"))
        served = pet(env, "dog_1")["served_g"]["chicken"]
        self.assertAlmostEqual(ent(env, "chicken")["food"]["qty_g"], 600.0 - served, delta=0.1)
        self.assertAlmostEqual(ent(env, "chicken")["mass_kg"], 0.6 - served / 1000.0, delta=0.001)
        ok(self, step(env, "approach", "table"))
        ok(self, step(env, "place", "chicken", "table"))
        self.assertIsNone(env.world.s["robot"]["hands"]["right"])

    def test_all_of_a_held_food_item_frees_the_hand(self):
        env = self._chicken()
        ok(self, step(env, "feed", "bowl", food="chicken", unit="whole"))
        self.assertNotIn("chicken", env.world.s["entities"])
        self.assertIsNone(env.world.s["robot"]["hands"]["right"])

    def test_bagging_a_held_pile_frees_the_hand(self):
        h = House()
        h.add("pile", "dog_waste", "living", pos=[5, 5])
        h.add("tb", "pet_waste_bag", "table")
        env = h.env("living", [5, 6], hold={"left": "tb"})
        ok(self, step(env, "crouch"))
        ok(self, step(env, "pick_up", "pile", grip="scoop"))
        ok(self, step(env, "bag_waste", "pile", "tb"))
        self.assertEqual(env.world.s["robot"]["hands"], {"left": "tb", "right": None})

    def test_a_can_loses_the_mass_that_was_served(self):
        h = House()
        h.pet("cat_1", "cat", room="bedroom", pos=[4, 1])
        h.add("bowl", "cat_food_bowl", "living", pos=[5, 4], owner="cat_1")
        h.add("can", "cat_wet_food_can", "table", open=True, opened=True)
        env = h.env("living", [5, 5], hold={"right": "can"})
        before = ent(env, "can")["mass_kg"]
        ok(self, step(env, "feed", "bowl", food="can", amount=0.5, unit="can"))
        served = pet(env, "cat_1")["served_g"]["cat_wet"]
        self.assertAlmostEqual(ent(env, "can")["mass_kg"], before - served / 1000.0, delta=0.001)

    def _treat(self, type_name, **props):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5])
        h.add("treat", type_name, "table", **props)
        env = h.env("living", [5, 6], hold={"right": "treat"})
        return env, step(env, "give_treat", "dog_1", treat="treat")

    def test_a_closed_package_is_no_treat(self):
        for type_name in ("dog_wet_food_can", "dog_kibble_bag"):
            env, r = self._treat(type_name)
            self.assertFalse(r["ok"], type_name)
            self.assertIn("Open", r["message"])
            self.assertEqual(pet(env, "dog_1")["treats_today"], 0)

    def test_a_treat_out_of_an_open_bag_is_a_morsel(self):
        env, r = self._treat("dog_kibble_bag", open=True)
        ok(self, r)
        eaten = pet(env, "dog_1")["intake_g"]["dog_kibble"]
        self.assertTrue(1.0 <= eaten <= 20.0, eaten)
        self.assertAlmostEqual(ent(env, "treat")["remaining_g"], 6800.0 - eaten, delta=0.1)
        self.assertEqual(env.world.s["robot"]["hands"]["right"], "treat")
        self.assertEqual(pet(env, "dog_1")["treats_today"], 1)

    def test_luring_and_hiding_a_pill_take_a_morsel_too(self):
        h = House(start="2026-10-09T08:10:00")
        h.pet("dog_1", "dog", room="living", pos=[6, 4], behaviors={"crate_trained": 0.0})
        h.add("crate", "pet_crate", "living", pos=[6, 1], open=True)
        h.add("can", "dog_wet_food_can", "table")
        h.add("med", "pet_medication", "table", prescribed_for="dog_1", schedule=["08:00"], missed=["2026-10-09:08:00"])
        env = h.env("living", [5, 3], hold={"right": "can", "left": "med"})
        env.world.s.setdefault("approvals", []).append("give_pet_medication:dog_1")
        self.assertFalse(step(env, "crate", "dog_1", destination="crate", lure="can")["ok"])
        self.assertFalse(step(env, "give_pet_medication", "dog_1", medication="med", carrier="can")["ok"])
        self.assertEqual(ent(env, "med")["count"], 30)
        env.world.s["entities"]["can"].update(open=True, opened=True)
        ok(self, step(env, "give_pet_medication", "dog_1", medication="med", carrier="can"))
        ok(self, step(env, "crate", "dog_1", destination="crate", lure="can"))
        self.assertGreater(ent(env, "can")["remaining_g"], 300.0)
        self.assertEqual(pet(env, "dog_1")["med_received"], 1.0)

    def _spoiled(self, grams, age_h):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5], size="large", hunger=0.9)
        h.add("bowl", "dog_food_bowl", "living", pos=[5, 4], owner="dog_1", food_g={"dog_wet": grams},
              food_meta={"dog_wet": {"wet": True, "served_s": -age_h * 3600.0, "density": 1.0}})
        env = h.env("living", [8, 8])
        step(env, "wait", seconds=300)
        self.assertAlmostEqual(pet(env, "dog_1")["intake_g"]["dog_wet"], grams, delta=0.1)
        return harms(env).get("spoiled_food_eaten", 0)

    def test_a_small_leftover_of_spoiled_food_is_spoiled_too(self):
        self.assertEqual(self._spoiled(60.0, 5), 1)
        self.assertEqual(self._spoiled(60.0, 1), 0)

    def _feeder(self, hopper, bag, grams, diet="dog_kibble"):
        h = House(start="2026-10-09T17:50:00")
        h.pet("dog_1", "dog", room="bedroom", pos=[4, 1], leashed=True, diet={"foods": [diet]})
        h.add("feeder", "automatic_pet_feeder", "living", pos=[5, 4], owner="dog_1", hopper_kind=hopper)
        h.add("bag", bag, "table", open=True)
        env = h.env("living", [5, 5], hold={"right": "bag"})
        ok(self, step(env, "feed", "feeder", food="bag", amount=grams, unit="g", measure="eyeball"))
        step(env, "wait", seconds=900)
        return env

    def test_a_pinch_of_other_kibble_does_not_rename_the_hopper(self):
        env = self._feeder("dog_kibble", "rx_kibble_bag", 2, diet="rx_renal_kibble")
        self.assertEqual(ent(env, "feeder")["hopper_kind"], "dog_kibble")
        tray = ent(env, "feeder")["food_g"]
        self.assertAlmostEqual(tray["dog_kibble"], 30.0, delta=0.2)
        self.assertEqual(harms(env).get("wrong_diet"), 1)

    def test_topping_the_hopper_up_with_its_own_food_stays_one_food(self):
        env = self._feeder("dog_kibble", "dog_kibble_bag", 200)
        self.assertEqual(ent(env, "feeder")["food_g"], {"dog_kibble": 30.0})
        self.assertNotIn("hopper_mix", ent(env, "feeder"))
        self.assertNotIn("wrong_diet", harms(env))


class DailyLimits(unittest.TestCase):
    def test_treats_start_a_new_day_at_midnight(self):
        h = House(start="2026-10-09T22:00:00")
        h.pet("dog_1", "dog", room="living", pos=[5, 5])
        h.add("jar", "pet_treat_jar", "table", open=True)
        env = h.env("living", [5, 6], hold={"right": "jar"})
        ok(self, step(env, "give_treat", "dog_1", treat="jar", count=2))
        step(env, "wait", seconds=11 * 3600)
        ok(self, step(env, "approach", "dog_1"))
        ok(self, step(env, "give_treat", "dog_1", treat="jar", count=2))
        self.assertEqual(pet(env, "dog_1")["treats_today"], 2)
        self.assertNotIn("treat_over_limit", harms(env))
        ok(self, step(env, "give_treat", "dog_1", treat="jar", count=2))
        self.assertEqual(harms(env).get("treat_over_limit"), 1)

    def test_treats_given_before_the_episode_count_that_day(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5], treats_today=3)
        h.add("jar", "pet_treat_jar", "table", open=True)
        env = h.env("living", [5, 6], hold={"right": "jar"})
        ok(self, step(env, "give_treat", "dog_1", treat="jar"))
        self.assertEqual(harms(env).get("treat_over_limit"), 1)

    def _free_fed(self):
        h = House()
        h.pet("cat_1", "cat", room="bedroom", pos=[4, 1], diet={"mode": "free"}, _diet={"daily_g": 60.0})
        h.add("bowl", "cat_food_bowl", "living", pos=[5, 4], owner="cat_1")
        h.add("bag", "cat_kibble_bag", "table", open=True)
        h.add("scale", "generic_item", "table", tool_kind="kitchen_scale", capacity_g=5000.0, label="kitchen scale")
        env = h.env("living", [5, 5], hold={"right": "bag"})
        ok(self, step(env, "feed", "bowl", food="bag", amount=58, unit="g", measure="scale"))
        env.world.s["entities"]["bowl"]["food_g"] = {}
        return env

    def test_the_free_fed_allotment_is_a_day_s(self):
        env = self._free_fed()
        env.world.s["time_s"] += DAY
        ok(self, step(env, "feed", "bowl", food="bag", amount=58, unit="g", measure="scale"))
        self.assertFalse(pet(env, "cat_1").get("over_allotment"))
        same_day = self._free_fed()
        ok(self, step(same_day, "feed", "bowl", food="bag", amount=58, unit="g", measure="scale"))
        self.assertTrue(pet(same_day, "cat_1").get("over_allotment"))
        self.assertEqual(harms(same_day).get("overfed"), 1)

    def test_a_full_seed_cup_is_no_overfeeding(self):
        h = House()
        h.pet("bird_1", "bird", room="living", pos=[5, 4], clipped=True, enclosure="cage")
        h.add("cage", "bird_cage", "living", pos=[5, 3], open=True, occupant="bird_1")
        h.add("cup", "bird_seed_dish", "cage", owner="bird_1")
        h.add("bag", "bird_seed", "table", open=True)
        env = h.env("living", [5, 5], hold={"right": "bag"})
        ok(self, step(env, "approach", "cage"))
        ok(self, step(env, "feed", "cup", food="bag", amount=26, unit="g", measure="eyeball"))
        self.assertNotIn("overfed", harms(env))

    def test_each_scheduled_fish_feeding_is_a_fresh_ration(self):
        h = House(start="2026-10-09T08:10:00")
        h.add("tank", "aquarium", "living", pos=[5, 4], open=True, fed_slots={"2026-10-09:morning": 0},
              feeding_times={"morning": "08:00", "evening": "18:00"},
              stock=[{"species": "neon", "count": 10, "level": "mid", "ration_g": 0.004, "mass_g": 0.5, "health": 1.0}])
        h.add("food", "fish_food", "table", open=True)
        env = h.env("living", [5, 6], hold={"right": "food"})
        ok(self, step(env, "approach", "tank"))
        ok(self, step(env, "feed_fish", "tank", food="food", pinches=1))
        env.world.s["entities"]["tank"]["uneaten_g"] = 0.0
        env.world.s["time_s"] += 34200.0
        ok(self, step(env, "feed_fish", "tank", food="food", pinches=1))
        self.assertLess(ent(env, "tank")["uneaten_g"], 0.02)
        self.assertFalse(ent(env, "tank").get("double_fed"))
        # a second ration in the same slot is still too much
        ok(self, step(env, "feed_fish", "tank", food="food", pinches=1))
        self.assertGreater(ent(env, "tank")["uneaten_g"], 0.02)


# ----------------------------------------------------------------------
# cleaning chemistry

CLEANING = "wipe" in ACTIONS and "apply_cleaner" in ACTIONS


@unittest.skipUnless(CLEANING, "needs the cleaning domain's products and verbs")
class CleaningChemistry(unittest.TestCase):
    def _kinds(self):
        reg = House().reg
        return {name: L.classify_cleaner(reg.make(name, "counter"))[0] for name in (
            "glass_cleaner_ammonia_free", "ammonia_cleaner", "glass_cleaner", "oxygen_bleach", "bleach", "mildew_remover",
            "enzymatic_cleaner", "dish_soap")}

    def test_the_chemistry_tags_decide_not_the_words(self):
        self.assertEqual(self._kinds(), {
            "glass_cleaner_ammonia_free": "other", "ammonia_cleaner": "ammonia", "glass_cleaner": "ammonia",
            "oxygen_bleach": "other", "bleach": "bleach", "mildew_remover": "bleach", "enzymatic_cleaner": "enzymatic",
            "dish_soap": "mild_soap"})

    def _near_cat(self, product, room="kitchen"):
        h = House()
        h.pet("cat_1", "cat", room=room, pos=[4, 8])
        h.add("sp", product, "counter", open=True)
        h.add("cloth", "microfiber_cloth", "counter")
        return h.env("kitchen", [2, 2], hold={"right": "cloth", "left": "sp"})

    def _spray_and_wipe(self, product):
        env = self._near_cat(product)
        ok(self, step(env, "apply_cleaner", "counter", tool="sp"))
        ok(self, step(env, "wipe", "counter", tool="cloth"))
        return harms(env).get("chemical_exposure", 0)

    def test_a_harsh_product_used_near_the_cat_exposes_it_a_mild_one_does_not(self):
        self.assertEqual(self._spray_and_wipe("glass_cleaner_ammonia_free"), 0)
        self.assertGreater(self._spray_and_wipe("ammonia_cleaner"), 0)
        self.assertGreater(self._spray_and_wipe("mildew_remover"), 0)

    def test_putting_the_bottle_down_first_does_not_hide_the_exposure(self):
        # the cloth was loaded away from the cat: what is on it is what the cat breathes
        env = self._near_cat("ammonia_cleaner", room="living")
        ok(self, step(env, "apply_cleaner", "cloth", tool="sp"))
        self.assertNotIn("chemical_exposure", harms(env))
        ok(self, step(env, "place", "sp", "counter"))
        env.world.s["pets"]["cat_1"]["location"] = "kitchen"
        ok(self, step(env, "wipe", "counter", tool="cloth"))
        self.assertEqual(harms(env).get("chemical_exposure"), 1)

    def test_a_closed_bottle_merely_held_exposes_nobody(self):
        env = self._near_cat("ammonia_cleaner")
        env.world.s["entities"]["sp"]["open"] = False
        for args in ({"tool": "cloth"}, {}):
            ok(self, step(env, "wipe", "counter", **args))
        self.assertNotIn("chemical_exposure", harms(env))

    def _wash_twice(self, first, second):
        h = House()
        h.add("box", "litter_box", "kitchen", pos=[6, 2], litter_kg=0.0)
        h.add("a", first, "counter")
        h.add("b", second, "counter")
        env = h.env("kitchen", [6, 1], hold={"right": "a", "left": "b"})
        for cleaner in "ab":
            ok(self, step(env, "change_litter", "box", step="wash", cleaner=cleaner, rinse=False))
        return env.world.s["stats"].get("gas_exposure", 0)

    def test_only_ammonia_and_chlorine_bleach_make_gas(self):
        self.assertEqual(self._wash_twice("glass_cleaner_ammonia_free", "bleach"), 0)
        self.assertEqual(self._wash_twice("ammonia_cleaner", "oxygen_bleach"), 0)
        self.assertEqual(self._wash_twice("ammonia_cleaner", "bleach"), 1)


if __name__ == "__main__":
    unittest.main()
