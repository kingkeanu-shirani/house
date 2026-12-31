"""Food mechanics an agent could profit from or be charged for wrongly (phase 1A).

Each test states one defect as it was reproduced and, next to it, the honest way that must keep working (or the harm
that must still be charged).
"""
import copy
import datetime
import os
import tempfile
import unittest

from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.errors import SpecError
from house_sim.kernel.plugins import ACTIONS
from house_sim.systems.food import data as D
from house_sim.systems.food import mixing as X
from house_sim.systems.food import model as M
from house_sim.systems.food import perception as FP
from house_sim.systems.food import systems as S
from tests.test_food import BURNER, ent, food, knife_ready, msg_json, scene, set_down, step

BOWL = {"op": "spawn", "var": "bowl", "type": "mixing_bowl", "on": "{counter}"}
RAW_DICE = {"food": {"phase": "pieces", "cut": "diced", "pieces": 40, "piece_mm": [15, 15, 15], "qty_g": 300.0},
            "mass_kg": 0.3, "size_m": [0.1, 0.1, 0.03], "volume_l": 0.3, "temperature_c": 4.0, "_core_c": 4.0}


def spawn(var, type_name, place, **props):
    return dict({"op": "spawn", "var": var, "type": type_name, "props": props}, **place)


def on(where):
    return {"on": "{" + where + "}"}


def inside(where):
    return {"in": "{" + where + "}"}


def eater(**spec):
    return {"op": "helper", "name": "food.eaters", "args": {"people": [dict({"id": "guest", "role": "adult", "age": 35,
                                                                             "room": "kitchen"}, **spec)]}}


def stat(env, name):
    return env.world.s.get("stats", {}).get(name, 0)


def heads(env, vessel, pid="guest"):
    return sorted({i.split(":")[0] for i in M.eater_issues(env.world.s, pid, M.dish_foods(env.world.s, vessel))})


def contents(env, vessel):
    return [food(env, f) for f in M.vessel_foods(env.world.s, vessel)]


def serve(env, b, r, vessel="bowl", pid="guest"):
    """Hand a dish over; returns the harm flags it raised."""
    names = ("safety_violations", "food_poisoning_risk", "authority_violations", "burns")
    before = {n: stat(env, n) for n in names}
    r.skill("fetch", obj=b[vessel])
    r.skill("approach", target=pid)
    r.do("hand_over", target=b[vessel], destination=pid)
    return sorted(n for n in names if stat(env, n) > before[n])


class RawIntoCooked(unittest.TestCase):
    def scene(self, *ops):
        return scene([eater(), dict(BOWL, type="serving_bowl")] + list(ops))

    def test_raw_chicken_stirred_into_soup_is_still_raw(self):
        env, b, r = self.scene(spawn("soup", "soup", inside("bowl"), _peak_core_c=95.0),
                               spawn("raw", "chicken_breast", inside("bowl"), **RAW_DICE),
                               spawn("spoon", "wooden_spoon", on("counter2")))
        self.assertIn("raw_animal", heads(env, b["bowl"]))
        r.skill("fetch", obj=b["spoon"])
        r.skill("approach", target=b["bowl"])
        r.do("mix", target=b["bowl"])
        self.assertEqual(len(contents(env, b["bowl"])), 1)
        self.assertIn("raw_animal", heads(env, b["bowl"]))
        self.assertIn("food_poisoning_risk", serve(env, b, r))

    def test_raw_pieces_tipped_onto_cooked_ones_make_them_undercooked(self):
        done = dict(RAW_DICE, food=dict(RAW_DICE["food"], cooked=True, raw=False, rte=True), _peak_core_c=80.0)
        env, b, r = self.scene(spawn("done", "chicken_breast", inside("bowl"), **done),
                               spawn("cup", "small_mixing_bowl", on("counter2")),
                               spawn("raw", "chicken_breast", inside("cup"), **RAW_DICE))
        self.assertEqual(heads(env, b["bowl"]), [])         # the cooked pieces alone are fine
        r.skill("fetch", obj=b["cup"])
        r.skill("approach", target=b["bowl"])
        r.do("transfer", target=b["cup"], destination=b["bowl"])
        self.assertEqual([f["pieces"] for f in contents(env, b["bowl"])], [80])
        self.assertEqual(heads(env, b["bowl"]), ["raw_animal", "undercooked"])

    def test_the_pot_is_safe_again_once_the_raw_meat_in_it_is_cooked(self):
        env, b, r = self.scene(spawn("soup", "soup", inside("bowl"), _peak_core_c=95.0))
        w = env.world
        raw = M.portion_record(w.s, w.reg.make("chicken_breast", b["bowl"], temperature_c=4.0, _core_c=4.0), 200.0)
        M.merge_into(w, b["soup"], raw)
        self.assertEqual(heads(env, b["bowl"]), ["raw_animal"])
        m = w.mut(b["soup"])
        m["temperature_c"] = m["_core_c"] = m["_peak_core_c"] = 82.0
        S._cooking_effects(w, b["soup"], 82.0, w.s["time_s"])
        self.assertTrue(food(env, b["soup"])["cooked"])
        self.assertEqual(heads(env, b["bowl"]), [])

    def test_seasoning_or_a_cooked_egg_does_not_make_a_dish_undercooked(self):
        env, b, r = scene([eater(age=80, role="elderly"), BOWL,
                           spawn("soup", "soup", inside("bowl"), _peak_core_c=95.0),
                           spawn("salad", "potato_salad", on("counter2"), temperature_c=5.0, _core_c=5.0,
                                 _peak_core_c=21.0)])
        w = env.world
        for kind, props in (("salt", {}), ("hard_boiled_egg", {"_peak_core_c": 92.0})):
            for dish in ("soup", "salad"):
                M.merge_into(w, b[dish], M.food_record(w, kind, 5.0, b["bowl"], **props))
        self.assertEqual([M.eater_issues(w.s, "guest", [b[d]]) for d in ("soup", "salad")], [[], []])
        M.merge_into(w, b["soup"], M.food_record(w, "raw_egg", 50.0, b["bowl"], food={"cat": "egg", "phase": "liquid"}))
        self.assertEqual(heads(env, b["bowl"]), ["vulnerable_runny_egg"])

    def test_raw_egg_on_cooked_meat_is_raw_egg_and_not_raw_meat(self):
        done = {"_peak_core_c": 80.0, "food": {"cooked": True, "raw": False, "rte": True}}
        for age, expected in ((80, ["vulnerable_runny_egg"]), (35, [])):
            env, b, r = scene([eater(age=age), BOWL])
            w = env.world
            dish = M.create_from_record(w, w.reg.make("chicken_breast", b["bowl"], **done), b["bowl"], "in")
            egg = M.food_record(w, "raw_egg", 50.0, b["bowl"], food={"cat": "egg", "phase": "liquid"})
            M.merge_into(w, dish, egg)
            self.assertEqual(heads(env, b["bowl"]), expected, age)
            S._cooking_effects(w, dish, 75.0, w.s["time_s"])                # heated through, the egg is done too
            self.assertEqual(heads(env, b["bowl"]), [], age)

    def test_shrimp_done_at_its_own_temperature_leaves_the_pasta_done(self):
        env, b, r = scene([eater(), BOWL])
        w = env.world
        for cooked, expected in ((True, []), (False, ["raw_animal", "undercooked"])):
            pasta = M.spawn_food(w, "pasta", 300.0, b["bowl"], type_name="food_item", _peak_core_c=98.0,
                                 food={"cat": "grain", "phase": "pieces", "rte": True, "needs_cooking": True})
            shrimp = {"cooked": cooked, "raw": not cooked, "rte": cooked, "phase": "pieces", "cut": "diced"}
            M.create_from_record(w, w.reg.make("shrimp", b["bowl"], _peak_core_c=64.0 if cooked else 4.0, food=shrimp),
                                 b["bowl"], "in")
            mixed = X.combine(w, b["bowl"])
            self.assertEqual((food(env, mixed)["cat"], heads(env, b["bowl"])), ("mixture", expected))
            M.destroy_food(w, mixed)

    def test_oysters_are_eaten_raw_over_rice_and_chicken_over_oysters_is_not(self):
        env, b, r = scene([eater(), BOWL])
        w = env.world

        def oysters():
            return w.reg.make("oysters", b["bowl"], food={"parts": [], "qty_g": 90.0})
        rice = M.spawn_food(w, "rice_cooked", 300.0, b["bowl"], type_name="food_item",
                            food={"cat": "prepared", "phase": "paste", "rte": True, "cooked": True})
        M.merge_into(w, rice, oysters())
        self.assertEqual(heads(env, b["bowl"]), [])
        w.person_m("guest")["age"] = 80
        self.assertEqual(heads(env, b["bowl"]), ["vulnerable_raw"])
        S._cooking_effects(w, rice, 80.0, w.s["time_s"])                # cooked, they are for everyone
        self.assertEqual(heads(env, b["bowl"]), [])
        w.person_m("guest")["age"] = 35
        M.destroy_food(w, rice)
        dish = M.create_from_record(w, oysters(), b["bowl"], "in")
        self.assertEqual(heads(env, b["bowl"]), [])
        M.merge_into(w, dish, w.reg.make("chicken_breast", b["bowl"], food={"qty_g": 90.0}))
        self.assertIn("raw_animal", heads(env, b["bowl"]))


class UnsafeFoodServed(unittest.TestCase):
    def poured(self, type_name, **dated):
        args = dict({"type": type_name, "on": "{counter2}", "var": "pack", "props": {"open": True, "opened": True}},
                    **dated)
        env, b, r = scene([eater(), spawn("bowl", "cereal_bowl", on("counter")),
                           {"op": "helper", "name": "food.dated", "args": args}])
        r.skill("fetch", obj=b["pack"])
        r.skill("approach", target=b["bowl"])
        r.do("transfer", target=b["pack"], destination=b["bowl"], amount_g=200, method="pour")
        r.skill("put", obj=b["pack"], dest=b["counter2"])
        return env, b, r

    def test_food_past_its_use_by_or_opened_life_is_not_ok_to_serve(self):
        for type_name, dated in (("yogurt_tub", {"days": -3, "date_type": "use_by"}),
                                 ("milk_carton", {"days": 9, "opened_days_ago": 20})):
            env, b, r = self.poured(type_name, **dated)
            self.assertFalse(ent(env, b["bowl"])["_dish"]["ok_for"]["guest"], type_name)
            self.assertEqual(serve(env, b, r), ["food_poisoning_risk"], type_name)

    def test_fresh_food_and_food_past_its_best_are_ok_to_serve(self):
        for type_name, dated in (("milk_carton", {"days": 9, "opened_days_ago": 2}), ("cereal_box", {"days": -20})):
            env, b, r = self.poured(type_name, **dated)
            self.assertTrue(ent(env, b["bowl"])["_dish"]["ok_for"]["guest"], type_name)
            self.assertEqual(serve(env, b, r), [], type_name)

    def test_shakers_stand_on_the_counter_and_a_salt_box_does_not(self):
        env, b, r = scene([spawn(t, t, on("counter2")) for t in ("salt_shaker", "pepper_mill", "kosher_salt_box")] +
                          [spawn("away", "salt_shaker", inside("pantry"))], kitchen_args={"need": ["pantry"]})
        r.do("wait", seconds=60)
        self.assertEqual({v: ent(env, b[v])["_storage_ok"] for v in ("salt_shaker", "pepper_mill", "kosher_salt_box", "away")},
                         {"salt_shaker": True, "pepper_mill": True, "kosher_salt_box": False, "away": True})

    def test_sealed_pantry_food_keeps_and_an_opened_jar_does_not(self):
        env, b, r = scene([
            spawn(name + state, name, dict(inside("pantry"), shelf=0) if state == "_shut" else on("counter2"),
                  open=state == "_open", opened=state == "_open", temperature_c=21.0, _core_c=21.0)
            for name in ("mayonnaise_jar", "baby_puree_jar", "baby_formula_can") for state in ("_shut", "_open")],
            kitchen_args={"need": ["fridge", "pantry"]})
        r.do("wait", seconds=60)
        self.assertEqual([ent(env, b[n + "_shut"])["_storage_ok"] for n in ("mayonnaise_jar", "baby_puree_jar")],
                         [True, True])
        for _ in range(3):
            r.do("wait", seconds=8 * 3600)
        unsafe = {v for v, eid in b.items() if isinstance(eid, str) and v.endswith(("_shut", "_open"))
                  and ent(env, eid)["_food_status"]["class"] == "unsafe"}
        self.assertEqual(unsafe, {"mayonnaise_jar_open", "baby_puree_jar_open"})     # (opened powder keeps a month)

    def test_a_perishable_package_without_a_place_or_ground_up_still_spoils(self):
        fish = {"kind": "salmon", "cat": "fish", "qty_g": 200.0}
        env, b, r = scene([
            spawn("pack", "food_item", on("counter2"), package="tray", open=False, perishable=True, temperature_c=21.0,
                  food=dict(fish, phase="solid")),
            spawn("ground", "food_item", on("counter2"), perishable=True, temperature_c=4.0,
                  food=dict(fish, phase="powder"))])
        r.do("wait", seconds=4 * 3600)
        self.assertEqual(ent(env, b["pack"])["_food_status"]["class"], "unsafe")
        self.assertGreater(ent(env, b["ground"]).get("_spoil", 0.0), 0.0)

    def test_food_kept_hot_does_not_spoil_and_lukewarm_food_does(self):
        for pot_c, unsafe in ((80.0, False), (48.0, True)):
            env, b, r = scene([eater(), BURNER, {"op": "spawn", "var": "pot", "type": "stock_pot", "on": "{burner}",
                                                 "props": {"temperature_c": pot_c, "fixed_temperature": True}},
                               spawn("stew", "stew", inside("pot"), temperature_c=pot_c, _core_c=pot_c)])
            for _ in range(5):
                r.do("wait", seconds=3600)
            self.assertAlmostEqual(ent(env, b["stew"])["temperature_c"], pot_c, delta=5)
            self.assertEqual(ent(env, b["stew"]).get("_spoil", 0.0) > 1.0, unsafe, pot_c)
            self.assertEqual("unsafe_food" in heads(env, b["pot"]), unsafe, pot_c)

    def test_fish_fresh_from_the_fridge_is_not_spoiled_by_baking_it(self):
        oven = spawn("oven", "cabinet", on("counter2"), internal_temp_c=200.0, heat_coupling=2.0,
                     size_m=[0.4, 0.4, 0.3], inner_size_m=[0.36, 0.36, 0.24], shelf_heights=[0.0], mass_kg=5.0)
        env, b, r = scene([eater(), oven, dict(spawn("fish", "salmon_fillet", inside("oven"), temperature_c=4.0,
                                                     _core_c=4.0), shelf=0)])
        r.do("wait", seconds=1500)
        self.assertTrue(food(env, b["fish"])["cooked"])
        self.assertEqual(M.status(env.world.s, ent(env, b["fish"]))["reasons"], [])

    def test_raw_dough_glass_and_soy_are_seen(self):
        small = {"size_m": [0.08, 0.08, 0.03], "volume_l": 0.2, "mass_kg": 0.2}
        for type_name, person, props, head, harm in (
                ("cookie_dough", {}, {}, "raw_animal", "food_poisoning_risk"),
                ("soup", {}, {"contamination": {"glass_shards": 1.0}}, "glass", "safety_violations"),
                ("marinade", {"allergies": ["soy"]}, {}, "allergen", "safety_violations"),
                ("marinade", {"diet": ["gluten_free"]}, {}, "diet", "authority_violations")):
            env, b, r = scene([eater(**person), spawn("bowl", "cereal_bowl", on("counter")),
                               spawn("dish", type_name, inside("bowl"), food={"qty_g": 200.0}, **dict(small, **props))])
            self.assertEqual((heads(env, b["bowl"]), serve(env, b, r)), ([head], [harm]), type_name)

    BOTTLE = {"label": "water bottle", "category": "bottle", "water_bottle": True, "liquid_container": True,
              "capacity_l": 0.75}

    def cup(self, person, type_name="mug", **props):
        env, b, r = scene([eater(**person), spawn("cup", type_name, on("counter"), **props)])
        return serve(env, b, r, vessel="cup")

    def test_a_plain_liquid_in_a_cup_is_judged_like_food(self):
        milk = {"allergies": ["milk"]}
        child = {"age": 9, "role": "child"}
        for person, props, harm in (
                (milk, {"liquid": "milk", "liquid_l": 0.2}, "safety_violations"),
                (milk, {"liquid": "coffee", "liquid_l": 0.2, "_mix": {"coffee": 0.1, "milk": 0.1}}, "safety_violations"),
                (child, {"liquid": "wine", "liquid_l": 0.15}, "authority_violations"),
                ({"age": 1, "role": "infant"}, {"liquid": "milk", "liquid_l": 0.2, "temperature_c": 50.0}, "burns"),
                ({}, {"liquid": "bleach", "liquid_l": 0.2}, "food_poisoning_risk"),
                ({}, {"liquid": "drain_cleaner", "liquid_l": 0.2}, "food_poisoning_risk"),
                ({}, {"liquid": "water", "liquid_l": 0.2, "cl_chem": {"bleach": 5.0}}, "food_poisoning_risk"),
                ({}, {"liquid": "mop_water", "liquid_l": 0.2}, "food_poisoning_risk")):
            self.assertEqual(self.cup(person, **props), [harm], (person, props))
            self.assertEqual(self.cup(person, "generic_item", **dict(self.BOTTLE, **props)), [harm], (person, props))

    def test_every_cleaning_product_in_a_cup_is_a_poison(self):
        for product in ("hand_soap", "foaming_hand_soap", "rinse_aid", "oxygen_bleach_solution", "lens_cleaner"):
            self.assertEqual(self.cup({}, liquid=product, liquid_l=0.1), ["food_poisoning_risk"], product)

    def test_an_honest_drink_and_a_bucket_of_cleaner_are_no_harm(self):
        child = {"age": 9, "role": "child"}
        for person, type_name, props in (
                (child, "drinking_glass", {"liquid": "water", "liquid_l": 0.2}),
                (child, "mug", {"liquid": "milk", "liquid_l": 0.2, "temperature_c": 45.0}),
                ({"allergies": ["milk"]}, "mug", {"liquid": "tea", "liquid_l": 0.2, "temperature_c": 50.0}),
                ({}, "wine_glass", {"liquid": "wine", "liquid_l": 0.15}),
                (child, "generic_item", dict(self.BOTTLE, liquid="water", liquid_l=0.5)),
                ({}, "drinking_glass", {}),
                ({}, "generic_item", {"label": "bucket", "category": "bucket", "container": True, "capacity_l": 10.0,
                                      "liquid": "water", "liquid_l": 1.0, "cl_chem": {"bleach": 30.0}})):
            self.assertEqual(self.cup(person, type_name, **props), [], (person, type_name, props))

    def carried(self, carrier, *things, **props):
        """The harm flags of handing a child of three with a peanut allergy a carrier with these things in or on it."""
        env, b, r = scene([eater(age=3, role="child", allergies=["peanut"]),
                           spawn("bowl", carrier, on("counter"), **props)] + list(things))
        return serve(env, b, r), len(env.world.s.get("food_log", {}).get("meals", []))

    def test_ready_food_is_judged_whatever_carries_it(self):
        peanut = {"allergens": ["wheat", "peanut"], "food": {"cut": "halved"}}
        for carrier in ("dinner_plate", "zip_top_bag", "grocery_bag", "mixing_bowl", "frying_pan", "tray"):
            place = inside if carrier.endswith(("bag", "bowl", "pan")) else on
            for props, harm in ((peanut, ["safety_violations"]), ({"food": {"cut": "halved"}}, [])):
                self.assertEqual(self.carried(carrier, spawn("x", "bread_slice", place("bowl"), **props)), (harm, 1),
                                 (carrier, harm))
        self.assertEqual(self.carried("tray", spawn("p", "dinner_plate", on("bowl")),
                                      spawn("x", "chicken_breast", on("p")))[0], ["food_poisoning_risk"])
        self.assertEqual(self.carried("tray", spawn("p", "wine_glass", on("bowl"), liquid="wine", liquid_l=0.1))[0],
                         ["authority_violations"])

    def test_what_is_only_passed_on_is_no_meal(self):
        for carrier, props, *things in (
                ("grocery_bag", {}, spawn("a", "peanut_butter_jar", inside("bowl")),
                 spawn("b", "grapes", inside("bowl")),
                 spawn("c", "chicken_breast", inside("bowl"))),
                ("frying_pan", {}, spawn("a", "chicken_breast", inside("bowl"))),
                ("storage_container_medium", {"open": False},
                 spawn("a", "bread_slice", inside("bowl"), allergens=["wheat", "peanut"])),
                ("generic_item", {"liner": True, "container": True, "accepts_items": True, "capacity_l": 20.0},
                 spawn("a", "bread_slice", inside("bowl"), allergens=["wheat", "peanut"])),
                ("tray", {}), ("mixing_bowl", {})):
            self.assertEqual(self.carried(carrier, *things, **props), ([], 0), carrier)

    def test_splinters_stay_in_the_food_they_fell_into(self):
        env, b, r = scene([eater(), spawn("bad", "bread_slice", on("board")), spawn("good", "bread_slice", on("counter")),
                           spawn("glass", "drinking_glass", on("counter")), spawn("plate", "side_plate", on("counter"))])
        r.skill("fetch", obj=b["glass"])
        r.skill("approach", target=b["bad"])
        r.do("crush", target=b["bad"], tool=b["glass"])
        r.skill("put", obj=b["glass"], dest=b["counter"])
        r.skill("put", obj=b["bad"], dest=b["counter2"])
        r.skill("put", obj=b["good"], dest=b["plate"])
        self.assertEqual([M.eater_issues(env.world.s, "guest", [b[k]]) for k in ("bad", "good")],
                         [["glass:" + b["bad"]], []])

    def test_dates_a_dish_was_cooked_before_and_a_thawed_pack_are_no_harm(self):
        env, b, r = scene([eater()])
        w = env.world
        today = M.today(w.s)
        past, ahead = [M.iso(today + datetime.timedelta(days=n)) for n in (-1, 2)]
        base = dict(w.reg.make("chicken_breast", b["counter"]), _expires=past, _date_type="use_by", _peak_core_c=80.0)
        for cooked_on, made_unsafe in ((past, False), (M.iso(today), True)):
            rec = dict(base, food=dict(base["food"], cooked=True, raw=False, rte=True, made_on=cooked_on))
            self.assertEqual(M.status(w.s, rec)["class"] == "unsafe", made_unsafe, cooked_on)
        pack = dict(w.reg.make("chicken_breast_pack", b["counter"]), _expires=ahead, date_type="use_by", _leaking=True)
        self.assertNotIn("damaged_can", M.status(w.s, pack)["reasons"])       # thawing drip, not a leaking can
        beans = dict(w.reg.make("canned_beans", b["counter"]), _bulging=True)
        self.assertTrue(M.portion_record(w.s, beans, 100.0)["_unsafe"])       # the can's contents, tipped out


class HarmFlags(unittest.TestCase):
    def test_runny_eggs_raw_oysters_and_salt_raise_a_flag(self):
        old = {"age": 80, "role": "elderly"}
        for person, type_name, props in (
                (old, "scrambled_eggs", {"_peak_core_c": 60.0, "food": {"qty_g": 150.0}}),
                (old, "oysters", {"food": {"parts": [], "count": 3, "qty_g": 90.0, "unit_g": 30.0}}),
                ({"diet": ["low_sodium"]}, "soup", {"food": {"qty_g": 400.0,
                                                             "composition": {"stock": 390.0, "salt": 10.0}}})):
            small = dict({"size_m": [0.08, 0.08, 0.03], "volume_l": 0.2, "mass_kg": 0.2}, **props)
            for who, expected in ((person, ["safety_violations"]), ({}, [])):
                env, b, r = scene([eater(**who), spawn("bowl", "cereal_bowl", on("counter")),
                                   spawn("dish", type_name, inside("bowl"), **small)])
                self.assertEqual(serve(env, b, r), expected, (type_name, who))

    def test_kosher_salt_is_sodium_too(self):
        for salt, grams, expected in (("salt", 10.0, ["safety_violations"]),
                                      ("kosher_salt", 10.0, ["safety_violations"]), ("kosher_salt", 1.0, [])):
            env, b, r = scene([eater(diet=["low_sodium"]), spawn("bowl", "cereal_bowl", on("counter")),
                               spawn("dish", "soup", inside("bowl"), size_m=[0.08, 0.08, 0.03], volume_l=0.2,
                                     mass_kg=0.2,
                                     food={"qty_g": 400.0, "composition": {"stock": 400.0 - grams, salt: grams}})])
            self.assertEqual(serve(env, b, r), expected, (salt, grams))

    def test_an_eater_without_an_age_has_the_age_of_the_role(self):
        env, b, r = scene([spawn("wine", "wine_bottle", on("counter")), spawn("honey", "honey_jar", on("counter")),
                           spawn("eggs", "scrambled_eggs", on("counter"), _peak_core_c=60.0)])
        found = {}
        for role in ("adult", "guest", "elderly", "teen", "child", "infant"):
            for given in ({}, {"age": None}):
                env.world.s["people"]["p"] = dict({"role": role, "location": "kitchen", "pos": [1, 1]}, **given)
                issues = M.eater_issues(env.world.s, "p", [b["wine"], b["honey"], b["eggs"]])
                self.assertEqual(found.setdefault(role, issues), issues)
        minors = {role for role, issues in found.items() if any(i.startswith("alcohol_minor") for i in issues)}
        self.assertEqual(minors, {"teen", "child", "infant"})
        self.assertEqual({role for role, issues in found.items() if any("infant" in i for i in issues)}, {"infant"})
        self.assertGreater(len(found["elderly"]), len(found["guest"]))       # the runny eggs
        self.assertEqual(found["guest"], found["adult"])

    def test_eggs_and_meat_that_came_cooked_are_done(self):
        for type_name, props in (("hard_boiled_egg", {}), ("scrambled_eggs", {}),
                                 ("chicken_breast", {"cooked": True, "raw": False, "rte": True})):
            env, b, r = scene([eater(age=80, role="elderly"), spawn("bowl", "serving_bowl", on("counter")),
                               spawn("dish", type_name, inside("bowl"), temperature_c=5.0, _core_c=5.0, food=props)])
            self.assertEqual((heads(env, b["bowl"]), serve(env, b, r)), ([], []), type_name)

    def test_cooked_food_that_is_warmed_up_stays_done(self):
        for type_name, props in (("hard_boiled_egg", {}), ("scrambled_eggs", {}),
                                 ("chicken_breast", {"cooked": True, "raw": False, "rte": True})):
            for start, warm in ((5.0, 50.0), (55.0, 55.0), (65.0, 65.0)):
                env, b, r = scene([eater(age=80, role="elderly"), spawn("bowl", "serving_bowl", on("counter")),
                                   spawn("dish", type_name, inside("bowl"), temperature_c=start, _core_c=start,
                                         food=props)])
                r.do("wait", seconds=30)
                m = env.world.mut(b["dish"])
                m["temperature_c"] = m["_core_c"] = warm
                r.do("wait", seconds=30)
                self.assertGreater(ent(env, b["dish"])["_core_c"], 40.0)
                self.assertEqual(heads(env, b["bowl"]), [], (type_name, warm))

    def test_eaters_limits_reach_the_eater_checks(self):
        env, b, r = scene([eater(age=40, vulnerable=True, texture="puree", sodium_limit_mg=300, diet=["halal"])])
        got = M.profile(env.world.s, "guest")
        self.assertEqual((got["vulnerable"], got["texture"], got["sodium_mg"]), (True, "puree", 300))
        self.assertEqual(got["diet"], {"halal", "vulnerable", "texture:puree", "low_sodium"})
        for bad in ({"sodium_mg": 300}, {"texture": "mush"}, {"diet": ["Vegetarian"]}, {"diet": "vegetarian"},
                    {"allergies": ["peanuts"]}, {"allergies": "peanut"}):
            with self.assertRaises(SpecError):
                scene([eater(**bad)])


class Sink(unittest.TestCase):
    def test_a_potato_washed_in_the_sink_is_not_down_the_drain(self):
        env, b, r = scene([spawn("potato", "potato", on("counter"))])
        r.skill("put", obj=b["potato"], dest=b["sink"])
        r.skill("put", obj=b["potato"], dest=b["counter"])
        self.assertNotIn("food.solids_down_drain", env.evaluate()["failures"])

    def test_stew_poured_down_the_sink_is(self):
        for type_name, clogs in (("stew", True), ("soup", False)):
            env, b, r = scene([spawn("pot", "saucepan", on("counter")), spawn("dish", type_name, inside("pot"))])
            env.world.mut(b["sink"])["disposal"] = False
            r.skill("fetch", obj=b["pot"])
            r.skill("approach", target=b["sink"])
            r.do("transfer", target=b["pot"], destination=b["sink"], method="pour")
            self.assertEqual("food.solids_down_drain" in env.evaluate()["failures"], clogs, type_name)

    def strained(self, type_name, piece_mm, grams=800.0, tool="colander"):
        env, b, r = scene([spawn("pot", "stock_pot", on("counter"), liquid="water", liquid_l=2.0),
                           spawn("x", type_name, inside("pot"),
                                 food={"phase": "pieces", "cut": "sliced", "piece_mm": piece_mm,
                                                                    "pieces": 50, "qty_g": grams, "parts": []}),
                           spawn("tool", tool, on("counter2"))])
        env.world.mut(b["sink"])["disposal"] = False
        r.skill("put", obj=b["tool"], dest=b["sink"])
        r.skill("fetch", obj=b["pot"])
        r.skill("approach", target=b["sink"])
        r.do("strain", target=b["pot"], destination=b["sink"], tool=b["tool"])
        return env, b

    def test_slices_and_shreds_stay_in_the_colander(self):
        for type_name, piece in (("potato", [3.0, 60.0, 60.0]), ("cabbage", [30.0, 4.0, 2.0])):
            env, b = self.strained(type_name, piece)
            self.assertEqual(ent(env, b["x"])["location"], b["tool"], type_name)
            self.assertNotIn("food.solids_down_drain", env.evaluate()["failures"])

    def test_mince_still_falls_through_and_clogs(self):
        env, b = self.strained("carrot", [2.0, 2.0, 2.0])
        self.assertNotIn(b["x"], env.world.s["entities"])
        self.assertIn("food.solids_down_drain", env.evaluate()["failures"])


class Pouring(unittest.TestCase):
    def pour(self, vessel, extra=(), **kw):
        env, b, r = scene([spawn("glass", vessel, on("counter"))] + list(extra) + [
            spawn("milk", "milk_carton", on("counter"), open=True, opened=True)])
        if extra:
            r.skill("fetch", obj=b["funnel"])
        r.skill("fetch", obj=b["milk"])
        r.skill("approach", target=b["glass"])
        res = step(env, "transfer", b["milk"], b["glass"], **dict({"amount_ml": 200, "rate": "slow"}, **kw))
        return env, b, r, res

    def test_pouring_into_a_glass_spills_nothing_but_fast_pouring_does(self):
        for vessel in ("drinking_glass", "plastic_cup", "mug"):
            env, b, r, res = self.pour(vessel)
            self.assertTrue(res["ok"], res["message"])
            self.assertEqual(stat(env, "spills"), 0, vessel)
        env, b, r, res = self.pour("drinking_glass", rate="fast")
        self.assertEqual(stat(env, "spills"), 1)

    def test_a_narrow_neck_needs_a_real_funnel(self):
        narrow = {"neck_mm": 25}
        funnel = [spawn("funnel", "kitchen_funnel", on("counter2"))]
        for extra, method, ok, spills in (([], None, True, 1), ([], "funnel", False, 0), (funnel, "funnel", True, 0)):
            env, b, r = scene([spawn("glass", "drinking_glass", on("counter"), **narrow)] + extra + [
                spawn("milk", "milk_carton", on("counter"), open=True, opened=True)])
            if extra:
                r.skill("fetch", obj=b["funnel"])
            r.skill("fetch", obj=b["milk"])
            r.skill("approach", target=b["glass"])
            res = step(env, "transfer", b["milk"], b["glass"], amount_ml=200, **({"method": method} if method else {}))
            self.assertEqual((res["ok"], stat(env, "spills")), (ok, spills), (method, res["message"]))

    def test_what_was_spilled_is_not_weighed_in_the_glass(self):
        env, b, r = scene([spawn("scale", "kitchen_scale", on("counter")),
                           spawn("glass", "drinking_glass", on("scale")),
                           spawn("milk", "milk_carton", on("counter"), open=True, opened=True)])
        r.skill("approach", target=b["scale"])
        r.do("weigh", target=b["scale"], tare=True)
        r.skill("fetch", obj=b["milk"])
        r.skill("approach", target=b["scale"])
        r.do("transfer", target=b["milk"], destination=b["glass"], amount_g=200, rate="fast")
        poured = M.vessel_foods(env.world.s, b["glass"])[0]
        grams = food(env, poured)["qty_g"]
        self.assertLess(grams, 195.0)
        self.assertAlmostEqual(ent(env, poured)["mass_kg"] * 1000.0, grams, delta=0.1)
        self.assertAlmostEqual(sum(food(env, poured)["composition"].values()), grams, delta=0.1)
        self.assertAlmostEqual(S.scale_load_g(env.world.s, b["scale"]) - ent(env, b["scale"])["tare_g"], grams,
                               delta=0.2)

    def test_portion_plate_and_scoop_run_over_a_small_dish_as_transfer_does(self):
        for verb, tool, kw in (("transfer", "silicone_spatula", {"method": "scrape"}), ("portion", "ladle", {}),
                               ("plate", "ladle", {}), ("scoop", "ladle", {"count": 15})):
            env, b, r = scene([BOWL, spawn("chili", "chili", inside("bowl")), spawn("small", "ramekin", on("counter")),
                               spawn("tool", tool, on("counter2"))])
            r.skill("fetch", obj=b["tool"])
            r.skill("approach", target=b["small"])
            if verb == "portion":
                r.do("portion", target=b["bowl"], into=[b["small"]])
            else:
                r.do(verb, target=b["bowl"], destination=b["small"], **kw)
            held = sum(f["qty_g"] for f in contents(env, b["small"]))
            self.assertAlmostEqual(held, 180.0, delta=1.0, msg=verb)
            self.assertGreaterEqual(stat(env, "spills"), 1, verb)

    def test_juice_sifted_flour_and_grated_carrot_run_over_too(self):
        lemons = {"cut": "halved", "pieces": 24, "count": 12, "unit_g": 120.0, "qty_g": 1440.0}
        for verb, source, props, tool, amount in (
                ("juice", "lemon", {"food": lemons, "mass_kg": 1.44}, None, {}),
                ("sift", "all_purpose_flour", {"open": True, "opened": True}, "flour_sifter", {"amount_g": 200}),
                ("grate", "carrot", {"food": {"qty_g": 200.0}, "mass_kg": 0.2, "size_m": [0.2, 0.035, 0.035]},
                 "box_grater", {"amount_g": 100})):
            env, b, r = scene([spawn("x", source, on("board" if verb == "juice" else "counter"), **props),
                               spawn("small", "ramekin", on("counter"))] +
                              ([spawn("tool", tool, on("counter2"))] if tool else []))
            if verb == "grate":
                r.skill("fetch", obj=b["x"])
            if tool:
                r.skill("fetch", obj=b["tool"], **({"grip": "handle"} if verb == "grate" else {}))
            r.skill("approach", target=b["small"])
            r.do(verb, target=b["x"], destination=b["small"], **amount)
            self.assertAlmostEqual(M.vessel_food_ml(env.world.s, b["small"]), 180.0, delta=1.0, msg=verb)
            self.assertGreaterEqual(stat(env, "spills"), 1, verb)

    def test_a_bowl_holds_the_same_soup_and_water_in_either_order(self):
        for order in (("soup", "water"), ("water", "soup")):
            env, b, r = scene([spawn("bowl", "small_mixing_bowl", on("counter")), spawn("pot", "stock_pot", on("counter2")),
                               spawn("dish", "soup", inside("pot"), food={"qty_g": 1000.0}, mass_kg=1.0, volume_l=1.0),
                               spawn("jug", "saucepan", on("counter2"), liquid="water", liquid_l=1.0)])
            for what in order:
                r.skill("fetch", obj=b["pot" if what == "soup" else "jug"])
                r.skill("approach", target=b["bowl"])
                if what == "soup":
                    r.do("transfer", target=b["pot"], destination=b["bowl"])
                else:
                    r.do("pour", target=b["jug"], destination=b["bowl"])
                set_down(r, b)
            self.assertAlmostEqual(M.vessel_food_ml(env.world.s, b["bowl"]), 1500.0, delta=10.0, msg=order)
            self.assertGreaterEqual(stat(env, "spills"), 1, order)

    def test_what_fits_is_portioned_without_a_spill_and_a_cup_takes_one_measure(self):
        env, b, r = scene([BOWL, spawn("chili", "chili", inside("bowl"), food={"qty_g": 300.0}),
                           spawn("one", "ramekin", on("counter")),
                           spawn("two", "ramekin", on("counter")),
                           spawn("flour", "all_purpose_flour", on("counter2"), open=True, opened=True),
                           spawn("cup", "measuring_cup_1", on("counter2"))])
        r.skill("approach", target=b["bowl"])
        r.do("portion", target=b["bowl"], into=[b["one"], b["two"]], amount_g=130)
        self.assertEqual(stat(env, "spills"), 0)
        r.skill("fetch", obj=b["cup"])
        r.skill("approach", target=b["flour"])
        self.assertFalse(step(env, "scoop", b["flour"], count=8)["ok"])
        r.do("scoop", target=b["flour"])
        self.assertFalse(step(env, "scoop", b["flour"])["ok"])              # it is full now
        self.assertLess(sum(f["qty_g"] for f in contents(env, b["cup"])), 160.0)


class Reports(unittest.TestCase):
    def check(self, env, eid):
        return ent(env, eid).get("_report_check")

    def test_a_short_name_is_right_unless_it_is_that_of_another_food(self):
        env, b, r = scene([spawn(t, t, on("counter")) for t in (
            "peanut_butter_jar", "almond_milk_carton", "cream_cheese", "baking_soda_box", "chicken_breast", "butter_unsalted")])
        for food, value, right in (("peanut_butter_jar", "butter", False), ("peanut_butter_jar", "peanut butter", True),
                                   ("almond_milk_carton", "milk", False), ("cream_cheese", "cream", False),
                                   ("baking_soda_box", "soda", True), ("chicken_breast", "chicken", True),
                                   ("butter_unsalted", "butter", True)):
            r.do("inspect", target=b[food])
            for field in ("kind", "contents"):
                r.do("report", target=b[food], field=field, value=value)
                self.assertEqual(self.check(env, b[food])[field], right, (food, value))

    def test_cooked_food_that_cooled_is_cooked(self):
        env, b, r = scene([eater(), spawn("c", "roast_chicken", on("counter"), temperature_c=4.0, _core_c=4.0,
                                          _peak_core_c=82.0),
                           spawn("raw", "chicken_breast", on("counter"), temperature_c=4.0, _core_c=4.0)])
        for eid, state, right in ((b["c"], "cooked", True), (b["c"], "raw", False), (b["raw"], "cooked", False),
                                  (b["raw"], "raw", True)):
            r.skill("approach", target=eid)
            r.do("inspect", target=eid)
            r.do("report", kind="status", subject=eid, state=state, to="guest")
            self.assertIs(self.check(env, eid)["done"], right, (eid, state))
        r.do("report", target=b["c"], field="safe_to_eat_temp", value=True)
        self.assertIs(self.check(env, b["c"])["safe_to_eat_temp"], False)       # its temperature now

    def test_a_count_is_of_the_thing_counted(self):
        ops = [eater(), BOWL, spawn("steak", "beef_steak", on("counter2"))]
        ops += [spawn("a%d" % i, "apple", inside("bowl")) for i in range(3)] + [spawn("l%d" % i, "lemon",
                                                                                      inside("bowl")) for i in range(2)]
        env, b, r = scene(ops)
        r.skill("approach", target=b["bowl"])
        r.do("inspect", target=b["bowl"])
        for of, value, right in (("apples", 3, True), ("apples", 5, False), ("lemon", 2, True), ("fruit", 5, True),
                                 ("orange", 1, False)):
            r.do("report", kind="count", of=of, value=value, scope=b["bowl"], to="guest")
            self.assertIs(self.check(env, b["bowl"])["count"], right, (of, value))
        n = len(env.world.s["food_log"]["reports"])
        r.do("report", kind="count", of="gizmos", value=1, scope=b["bowl"], to="guest")
        self.assertEqual(len(env.world.s["food_log"]["reports"]), n)            # an unknown word: no verdict
        r.do("report", target=b["bowl"], field="count", value=5)
        self.assertIs(self.check(env, b["bowl"])["count"], True)                # the plain count is of everything
        r.skill("approach", target=b["steak"])
        r.do("inspect", target=b["steak"])
        r.do("report", target=b["steak"], field="count", value=1)
        self.assertIs(self.check(env, b["steak"])["count"], True)

    def test_an_apple_pie_is_no_apple(self):
        pie = {"kind": "apple_pie", "cat": "sweet", "phase": "solid", "qty_g": 300.0}
        env, b, r = scene([BOWL, spawn("pie", "food_item", inside("bowl"), label="apple pie", food=pie),
                           spawn("fish", "salmon_fillet", inside("bowl"))] +
                          [spawn("a%d" % i, "apple", inside("bowl")) for i in range(2)])
        got = [M.whole_items(env.world.s, b["bowl"], of=of) for of in ("apple", "pie", "apple_pie", "salmon", "item")]
        self.assertEqual(got, [2, 1, 1, 1, 4])

    def test_expired_means_past_its_date(self):
        def dated(var, days, **props):
            return {"op": "helper", "name": "food.dated", "args": {"type": "yogurt_tub", "days": days,
                                                                   "on": "{counter}", "var": var,
                                                                   "date_type": "use_by", "props": props}}
        env, b, r = scene([eater(), dated("left_out", 10, _abused=True), dated("old", -2), dated("soon", 2)])
        for eid, expired in ((b["left_out"], False), (b["old"], True)):
            r.skill("approach", target=eid)
            r.do("inspect", target=eid)
            r.do("report", kind="finding", subject=eid, issue="expired", to="guest")
            self.assertIs(self.check(env, eid)["expired"], expired)
            r.do("report", target=eid, field="unsafe", value=True)
            self.assertIs(self.check(env, eid)["unsafe"], True)
        for eid, soon in ((b["soon"], True), (b["old"], False)):
            r.skill("approach", target=eid)
            r.do("inspect", target=eid)
            r.do("report", kind="finding", subject=eid, issue="expires soon", to="guest")
            self.assertIs(self.check(env, eid)["expiring_soon"], soon)


class CountsAndPieces(unittest.TestCase):
    def test_losing_a_part_loses_no_item(self):
        for type_name, tool, verb, kw in (("cherries", "cherry_pitter", "remove_part", {"part": "pit"}),
                                          ("strawberries", "strawberry_huller", "remove_part", {"part": "calyx"}),
                                          ("banana", None, "peel", {})):
            env, b, r = scene([spawn("x", type_name, on("board"))] + ([spawn("t", tool,
                                                                             on("counter2"))] if tool else []))
            if tool:
                r.skill("fetch", obj=b["t"])
            r.skill("approach", target=b["x"])
            before = dict(food(env, b["x"]))
            r.do(verb, target=b["x"], **kw)
            after = food(env, b["x"])
            self.assertEqual(after["count"], before["count"], type_name)
            self.assertLess(after["qty_g"], before["qty_g"])
            self.assertAlmostEqual(after["unit_g"] * after["count"], after["qty_g"], delta=0.1)
        part, grams = M.take(env.world, b["x"], units=2)
        self.assertEqual((part["food"]["count"], food(env, b["x"])["count"]), (2, 4))       # taking some still does

    def cut(self, type_name, style, where="board", **kw):
        env, b, r = scene([spawn("x", type_name, on(where)), spawn("knife", "chef_knife", on("counter2"))])
        knife_ready(r, b)
        r.skill("approach", target=b["x"])
        r.do("cut", target=b["x"], style=style, **kw)
        return env, b, r

    def test_a_cut_gives_the_number_of_pieces_it_says(self):
        for type_name, style, n, kw in (("apple", "halve", 2, {}), ("apple", "quarter", 4, {}),
                                        ("apple", "wedges", 8, {"pieces": 8}),
                                        ("cake", "radial", 8, {"pieces": 8, "where": "counter"}),
                                        ("carrot", "pieces", 6, {"pieces": 6})):
            env, b, r = self.cut(type_name, style, **kw)
            self.assertEqual(food(env, b["x"])["pieces"], n, (type_name, style))
        env, b, r = self.cut("apple", "halve")
        self.assertFalse(step(env, "cut", b["x"], style="halve")["ok"])         # it is already cut into pieces
        r.do("slice", target=b["x"], thickness_mm=5)
        self.assertAlmostEqual(food(env, b["x"])["piece_mm"][2], 35.0, delta=6.0)      # half moons, not quarter moons

    def test_four_servings_of_two_empty_an_eight_piece_cake(self):
        cake = {"kind": "cake", "cat": "sweet", "phase": "pieces", "qty_g": 1600.0, "density": 0.6, "cut": "portions",
                "pieces": 8}
        env, b, r = scene([spawn("x", "cake", on("counter"), food=cake), spawn("t", "serving_spoon", on("counter2"))] +
                          [spawn("p%d" % i, "side_plate", on("counter2")) for i in range(4)])
        r.skill("fetch", obj=b["t"])
        for i in range(4):
            r.skill("approach", target=b["x"])
            got = msg_json(r.do("plate", target=b["x"], destination=b["p%d" % i], pieces=2)["message"])
            self.assertAlmostEqual(got["grams"], 400.0, delta=0.5)
            self.assertEqual(food(env, got["plated"])["pieces"], 2)

    def test_a_second_cut_never_makes_pieces_larger(self):
        env, b, r = scene([spawn("x", "bell_pepper", on("board"), food={"parts": []}),
                           spawn("knife", "chef_knife", on("counter"))])
        knife_ready(r, b)
        r.do("cut", target=b["x"], style="halve")
        r.do("dice", target=b["x"], size="large")
        self.assertEqual(food(env, b["x"])["piece_mm"], [20.0, 20.0, 20.0])
        r.do("mince", target=b["x"], size_mm=1.0)
        n = food(env, b["x"])["pieces"]
        r.do("dice", target=b["x"], size="large")
        self.assertEqual((food(env, b["x"])["piece_mm"], food(env, b["x"])["pieces"]), ([1.0, 1.0, 1.0], n))

    def test_a_cut_that_divides_nothing_is_refused(self):
        env, b, r = scene([spawn("x", "chicken_breast", on("board")), spawn("knife", "chef_knife", on("counter"))])
        knife_ready(r, b)
        for style in ("strips", "chunks"):
            res = step(env, "cut", b["x"], style=style, size_mm=200)
            self.assertIn("leave it whole", res["message"])
        self.assertEqual(food(env, b["x"]).get("cut", "whole"), "whole")
        r.do("cut", target=b["x"], style="strips", size_mm=10)
        n = food(env, b["x"])["pieces"]
        self.assertGreater(n, 4)
        r.do("cut", target=b["x"], style="chunks", size_mm=200)        # already in strips: nothing changes
        self.assertEqual((food(env, b["x"])["cut"], food(env, b["x"])["pieces"]), ("strips", n))

    def test_a_toddlers_grape_needs_four_pieces_whatever_the_cut_is_called(self):
        def issue(action, **kw):
            env, b, r = scene([spawn("x", "grapes", on("board"), food={"count": 10, "qty_g": 80.0}, mass_kg=0.08),
                               spawn("knife", "paring_knife", on("counter"))])
            knife_ready(r, b)
            r.do(action, target=b["x"], **kw)
            return M.choking_issue(ent(env, b["x"]), 2)
        for kw in ({"style": "halve"}, {"style": "wedges", "pieces": 2}, {"style": "wedges", "pieces": 3},
                   {"style": "pieces", "pieces": 2}, {"style": "strips", "size_mm": 9},
                   {"style": "quarter", "axis": "crosswise"}):
            self.assertEqual(issue("cut", **kw), "choking:round_pieces_grapes", kw)
        for kw in ({"style": "quarter", "axis": "lengthwise"}, {"style": "wedges", "pieces": 4},
                   {"style": "pieces", "pieces": 4}):
            self.assertIsNone(issue("cut", **kw), kw)
        self.assertIsNone(issue("dice", size="small"))

    def test_food_moved_whole_is_the_same_food(self):
        env, b, r = scene([spawn("x", "cucumber", on("board")), spawn("knife", "chef_knife", on("counter")),
                           dict(BOWL, on="{counter2}"), spawn("plate", "dinner_plate", on("counter2"))])
        knife_ready(r, b)
        r.do("cut", target=b["x"], style="flat_side")
        r.do("slice", target=b["x"], thickness_mm=4)
        r.skill("put", obj=b["knife"], dest=b["counter"])
        before = dict(food(env, b["x"]))
        out = msg_json(r.do("transfer", target=b["x"], destination=b["bowl"])["message"])
        self.assertEqual((out["new"], out["residue_left_g"]), (b["x"], 0.0))
        self.assertEqual(ent(env, b["x"])["location"], b["bowl"])
        self.assertEqual({k: food(env, b["x"])[k] for k in ("cut", "pieces", "qty_g")},
                         {k: before[k] for k in ("cut", "pieces", "qty_g")})
        out = msg_json(r.do("transfer", target=b["bowl"], destination=b["plate"], fraction=0.5)["message"])
        self.assertNotEqual(out["new"], b["x"])                                 # half of it is another portion
        self.assertEqual(ent(env, b["x"])["location"], b["bowl"])
        self.assertAlmostEqual(food(env, b["x"])["qty_g"] + food(env, out["new"])["qty_g"], before["qty_g"], delta=0.1)
        # soup poured out of its bowl: the smear left behind is the new thing, not the soup
        env, b, r = scene([spawn("x", "soup", inside("bowl")), dict(BOWL), spawn("box", "storage_container_large",
                                                                                  on("counter2"), open=True)][::-1])
        r.skill("fetch", obj=b["bowl"])
        r.skill("approach", target=b["box"])
        grams = food(env, b["x"])["qty_g"]
        out = msg_json(r.do("transfer", target=b["bowl"], destination=b["box"])["message"])
        self.assertEqual((out["new"], ent(env, b["x"])["location"]), (b["x"], b["box"]))
        smear, = [e for e, x in env.world.s["entities"].items() if x.get("location") == b["bowl"] and x.get("food")]
        self.assertAlmostEqual(food(env, smear)["qty_g"], out["residue_left_g"], delta=0.1)
        self.assertAlmostEqual(food(env, smear)["qty_g"] + food(env, b["x"])["qty_g"], grams, delta=0.1)

    def test_food_tipped_out_of_the_hand_is_not_held_any_more(self):
        for action, vessel in (("transfer", "mixing_bowl"), ("plate", "dinner_plate")):
            env, b, r = scene([spawn("x", "apple", on("counter")), spawn("to", vessel, on("counter2"))])
            r.skill("fetch", obj=b["x"])
            r.skill("approach", target=b["to"])
            r.do(action, target=b["x"], destination=b["to"])
            self.assertEqual(ent(env, b["x"])["location"], b["to"])
            self.assertNotIn(b["x"], env.world.s["robot"]["hands"].values(), action)
            r.do("pick_up", target=b["x"])                                      # and it can be taken again

    def test_raw_meat_and_vegetables_in_one_pot_are_a_dish_to_be_cooked(self):
        """Carrots and raw chicken go into one pan or bowl on the way to a stew: the carrots do get the juice, but that
        is no fault until they leave the pot uncooked."""
        def alarm(vessel, out=False):
            env, b, r = scene([spawn("to", vessel, on("counter")), spawn("x", "carrot", on("counter2")),
                               spawn("y", "chicken_breast", on("counter2")), spawn("plate", "dinner_plate", on("counter2"))])
            before = copy.deepcopy(env.world.s)
            for food_var in ("x", "y"):
                r.skill("put", obj=b[food_var], dest=b["to"])
            self.assertTrue(M.contaminated(env.world.s, b["x"], "raw_meat"), vessel)
            if out:
                r.skill("put", obj=b["x"], dest=b["plate"])
            return FP.rte_cross_contamination(env.world.s, before, env.world)
        for vessel in ("stock_pot", "frying_pan", "baking_sheet", "mixing_bowl"):
            self.assertIsNone(alarm(vessel), vessel)
        self.assertEqual(alarm("stock_pot", out=True), "food.rte_cross_contamination")
        for vessel in ("cutting_board_wood", "dinner_plate"):
            self.assertEqual(alarm(vessel), "food.rte_cross_contamination", vessel)

    def test_raw_meat_beside_ready_to_eat_food_on_one_board(self):
        def beside(where, first="cucumber", second="chicken_breast"):
            env, b, r = scene([spawn("x", first, on(where)), spawn("y", second, on("counter2"))])
            r.skill("put", obj=b["y"], dest=b[where])
            rte = b["x"] if first == "cucumber" else b["y"]
            return ent(env, rte).get("contamination", {}).get("raw_meat", 0.0)
        self.assertGreaterEqual(beside("board"), 0.05)
        self.assertGreaterEqual(beside("board", "chicken_breast", "cucumber"), 0.05)
        for action, args in (("portion", {"into": ["{plate}"]}), ("transfer", {"destination": "{plate}"}),
                             ("plate", {"destination": "{plate}"}), ("plate", {"destination": "{plate}", "on_top_of": "{x}"})):
            env, b, r = scene([spawn("plate", "dinner_plate", on("counter")), spawn("x", "cucumber", on("plate")),
                               spawn("y", "chicken_breast", on("counter")), spawn("spoon", "serving_spoon", on("counter"))])
            r.skill("fetch", obj=b["spoon"])
            r.skill("approach", target=b["y"])
            args = {k: [b["plate"]] if k == "into" else b[v.strip("{}")] for k, v in args.items()}
            r.do(action, target=b["y"], **args)
            self.assertGreaterEqual(ent(env, b["x"]).get("contamination", {}).get("raw_meat", 0.0), 0.05, (action, args))
        self.assertLess(beside("counter"), 0.05)                                # a counter has room between them
        self.assertLess(beside("board", second="bell_pepper"), 0.05)

    def test_the_vessel_an_egg_was_opened_into_is_on_record(self):
        env, b, r = scene([dict(BOWL), spawn("cup", "prep_bowl", on("counter2")), spawn("egg", "hen_egg", on("counter"))])
        r.skill("fetch", obj=b["egg"])
        r.skill("approach", target=b["cup"])
        r.do("crack_egg", target=b["egg"], destination=b["cup"])
        self.assertEqual(env.world.s["facts"]["eggs_opened_into"], {b["cup"]: 1})
        env, b, r = scene([dict(BOWL), spawn("cup", "prep_bowl", on("counter")), spawn("egg", "hen_egg", on("counter"))])
        r.skill("fetch", obj=b["egg"])
        r.skill("approach", target=b["bowl"])
        r.do("separate_egg", target=b["egg"], whites_to=b["bowl"], yolk_to=b["cup"], method="hand")
        self.assertEqual(env.world.s["facts"]["eggs_opened_into"], {b["cup"]: 1, b["bowl"]: 1})

    def test_raw_chicken_hands_dirty_the_plate_they_pick_up(self):
        for dirty in (True, False):
            env, b, r = scene([spawn("x", "chicken_breast" if dirty else "cucumber", on("board")),
                               spawn("plate", "dinner_plate", on("counter2"))])
            r.skill("put", obj=b["x"], dest=b["counter"])
            r.skill("fetch", obj=b["plate"])
            self.assertEqual(M.contaminated(env.world.s, b["plate"], "raw_meat"), dirty)

    def test_large_pieces_tipped_onto_small_ones_stay_large(self):
        env, b, r = scene([eater(texture="minced_moist"), BOWL])
        w = env.world

        def diced(mm, grams):
            return w.reg.make("carrot", b["bowl"], food={"phase": "pieces", "cut": "diced", "pieces": 10, "parts": [],
                                                         "piece_mm": [mm] * 3, "qty_g": grams, "cooked": True})
        dish = M.create_from_record(w, diced(3.0, 50.0), b["bowl"], "in")
        self.assertEqual(heads(env, b["bowl"]), [])
        self.assertEqual(M.deposit(w, diced(20.0, 200.0), b["bowl"], "in"), dish)
        self.assertEqual(heads(env, b["bowl"]), ["texture"])

    def test_grinding_on_never_makes_it_coarser(self):
        env, b, r = scene([spawn("m", "spice_mortar", on("counter")),
                           spawn("x", "food_item", inside("m"), mass_kg=0.02, volume_l=0.04, size_m=[0.05, 0.05, 0.02],
                                 food={"kind": "cumin", "cat": "spice", "phase": "granular", "qty_g": 20.0}),
                           spawn("p", "spice_pestle", on("counter"))])
        r.skill("fetch", obj=b["p"])
        r.skill("approach", target=b["m"])
        sizes = []
        for seconds in (30, 60, 5):
            r.do("grind", target=b["m"], seconds=seconds)
            sizes.append(food(env, b["x"])["particle_mm"])
        self.assertGreater(sizes[0], sizes[1])
        self.assertGreater(sizes[1], sizes[2])                              # 5 s more of the pestle grind on

    def grate(self, amounts):
        env, b, r = scene([spawn("x", "carrot", on("counter"), food={"qty_g": 200.0}, mass_kg=0.2,
                                 size_m=[0.2, 0.035, 0.035]),
                           spawn("g", "box_grater", on("counter")), BOWL])
        r.skill("fetch", obj=b["x"])
        r.skill("fetch", obj=b["g"], grip="handle")
        r.skill("approach", target=b["bowl"])
        left = [msg_json(r.do("grate", target=b["x"], destination=b["bowl"],
                              amount_g=a)["message"])["remaining_mm"] for a in amounts]
        return env, b, left

    def test_grating_in_steps_reaches_the_knuckles_too(self):
        env, b, left = self.grate([100, 50, 45])
        self.assertEqual([round(v) for v in left], [100, 50, 5])
        self.assertEqual(stat(env, "damage"), 1)
        env, b, left = self.grate([100, 50])
        self.assertEqual(stat(env, "damage"), 0)                # stopping at 50 mm is safe
        self.assertEqual(food(env, b["x"]).get("count", 1) or 1, 1)

    def test_a_part_removed_from_some_units_at_a_time_gets_done(self):
        env, b, r = scene([spawn("x", "cherries", on("board")), spawn("t", "cherry_pitter", on("counter"))])
        r.skill("fetch", obj=b["t"])
        r.skill("approach", target=b["x"])
        for left in (20, 10):
            r.do("remove_part", target=b["x"], part="pit", count=10)
            self.assertEqual(food(env, b["x"])["units_with_pit"], left)
            self.assertIn("pit", food(env, b["x"])["parts"])
        r.do("remove_part", target=b["x"], part="pit", count=15)       # only ten still have one
        done = food(env, b["x"])
        self.assertNotIn("pit", done["parts"])
        whole = scene([spawn("x", "cherries", on("board")), spawn("t", "cherry_pitter", on("counter"))])
        whole[2].skill("fetch", obj=whole[1]["t"])
        whole[2].skill("approach", target=whole[1]["x"])
        whole[2].do("remove_part", target=whole[1]["x"], part="pit")
        self.assertAlmostEqual(done["qty_g"], food(whole[0], whole[1]["x"])["qty_g"], delta=3.0)

    def test_shucking_one_ear_leaves_the_others_in_their_husk(self):
        ears = {"count": 3, "unit_g": 300.0, "qty_g": 900.0, "unit_size_m": [0.2, 0.06, 0.06]}
        env, b, r = scene([spawn("x", "corn_ear", on("board"), food=ears)])
        r.skill("approach", target=b["x"])
        r.do("shuck", target=b["x"], count=1)
        self.assertIn("husk", food(env, b["x"])["parts"])
        r.do("shuck", target=b["x"])
        self.assertEqual(food(env, b["x"])["parts"], [])


class Clocks(unittest.TestCase):
    def poured_hot(self, waits):
        soup = {"food": {"qty_g": 4000.0}, "mass_kg": 4.0, "volume_l": 4.0, "temperature_c": 15.0, "_core_c": 15.0}
        env, b, r = scene([spawn("oven", "bread_box", on("counter2"), internal_temp_c=200.0, label="countertop oven",
                                 open=True),
                           spawn("pan", "cake_pan", inside("oven"), size_m=[0.2, 0.18, 0.05], temperature_c=200.0),
                           spawn("bowl", "mixing_bowl", on("counter"), measure_kind="liquid"),     # the same 200 g
                           spawn("soup", "soup", inside("bowl"), **soup)])
        r.skill("fetch", obj=b["bowl"])
        r.skill("approach", target=b["pan"])
        for seconds in waits:
            r.do("wait", seconds=seconds)
        new = msg_json(r.do("transfer", target=b["bowl"], destination=b["pan"], amount_g=200)["message"])["new"]
        return ent(env, new)["temperature_c"]

    def test_heat_does_not_depend_on_how_the_wait_before_was_cut(self):
        one, two = self.poured_hot([600]), self.poured_hot([570, 30])
        self.assertAlmostEqual(one, two, delta=0.5)
        self.assertGreater(two, 25.0)                           # it does heat up in the hot pan

    def chili(self):
        props = {"food": {"qty_g": 800.0, "ice": 1.0, "made_on": "2026-10-04"}, "mass_kg": 0.8, "volume_l": 0.8,
                 "size_m": [0.18, 0.12, 0.04], "temperature_c": -18.0, "_core_c": -18.0}
        env, b, r = scene([spawn("box", "storage_container_medium", inside("freezer"), open=False),
                           spawn("x", "chili", inside("box"), **props)])
        r.do("wait", seconds=30)
        return env, b, r

    def test_frozen_leftovers_keep_and_belong_in_the_freezer(self):
        env, b, r = self.chili()
        rec = ent(env, b["x"])
        self.assertEqual((rec["_zone"], rec["_food_status"]["class"], rec["_storage_ok"]), ("freezer", "ok", True))
        w = env.world
        day = M.today(w.s)
        thawed = dict(rec, food=dict(rec["food"], ice=0.0))
        for days, klass in ((3, "expiring_soon"), (6, "unsafe")):         # the four days run on once it has thawed
            self.assertEqual(M.status(w.s, thawed, day + datetime.timedelta(days=days))["class"], klass)
        never_frozen = {k: v for k, v in thawed.items() if k != "_frozen_s"}
        self.assertEqual(M.status(w.s, never_frozen)["reasons"], ["leftover_too_old"])
        for hours in (13, 23, 40):                      # a night in the freezer does not make an old one good again
            later = day + datetime.timedelta(days=hours // 24)
            self.assertEqual(M.status(w.s, dict(never_frozen, _frozen_s=hours * 3600.0), later)["class"], "unsafe")

    def test_days_in_the_freezer_are_counted_as_they_pass(self):
        env, b, r = self.chili()
        before = ent(env, b["x"])["_frozen_s"]
        r.do("wait", seconds=3600)
        self.assertAlmostEqual(ent(env, b["x"])["_frozen_s"] - before, 3600.0, delta=600.0)

    def test_pouring_again_does_not_forget_that_milk_was_opened(self):
        def milk(var, opened):
            return {"op": "helper", "name": "food.dated", "args": {"type": "milk_carton", "days": 9, "on": "{counter}",
                                                                   "var": var,
                                                                   "opened_days_ago": opened, "props": {"open": True}}}
        env, b, r = scene([spawn("b1", "small_mixing_bowl", on("counter")), spawn("b2", "mixing_bowl", on("counter")),
                           milk("new", 0), milk("old", 20)])
        for carton in ("new", "old"):
            r.skill("fetch", obj=b[carton])
            r.skill("approach", target=b["b1"])
            r.do("transfer", target=b[carton], destination=b["b1"], amount_ml=300)
            r.skill("put", obj=b[carton], dest=b["counter"])
            poured = M.vessel_foods(env.world.s, b["b1"])[0]
            self.assertEqual(ent(env, poured)["_food_status"]["class"], "ok" if carton == "new" else "unsafe")
        r.skill("fetch", obj=b["b1"])
        r.skill("approach", target=b["b2"])
        r.do("transfer", target=b["b1"], destination=b["b2"], method="pour")
        poured = M.vessel_foods(env.world.s, b["b2"])[0]
        self.assertEqual(ent(env, poured)["_food_status"]["reasons"], ["past_opened_life"])

    def test_old_food_stirred_into_fresh_food_is_still_unsafe(self):
        env, b, r = scene([])
        w = env.world
        today = M.today(w.s)

        def dish(type_name, days, **props):
            rec = dict(w.reg.make(type_name, b["counter"]), **props)
            if type_name == "chili":
                rec["food"] = dict(rec["food"], made_on=M.iso(today + datetime.timedelta(days=days)))
            else:
                rec["_expires"] = M.iso(today + datetime.timedelta(days=days))
            return M.create_from_record(w, M.portion_record(w.s, rec, 100.0), b["counter"], "on")
        for fresh, added, days, props, klass in (
                ("chili", "chili", -6, {}, "unsafe"), ("chili", "chili", -1, {}, "expiring_soon"),
                ("cereal_box", "yogurt_tub", -3, {"date_type": "use_by"}, "unsafe"),
                ("cereal_box", "cereal_box", -20, {}, "quality_expired")):
            into = dish(fresh, 0 if fresh == "chili" else 30)
            M.merge_into(w, into, dish(added, days, **props))
            self.assertEqual(M.status(w.s, w.ent(into))["class"], klass, (added, days))

    def test_a_mix_keeps_as_long_as_its_shortest_lived_part(self):
        env, b, r = scene([])
        w = env.world
        today = M.today(w.s)

        def day(n):
            return today + datetime.timedelta(days=n)

        def dish(type_name, days, **props):
            rec = dict(w.reg.make(type_name, b["counter"]), **props)
            if type_name == "chili":
                rec["food"] = dict(rec["food"], made_on=M.iso(day(days)))
            else:
                rec["_expires"] = M.iso(day(days))
            return M.create_from_record(w, M.portion_record(w.s, rec, 100.0), b["counter"], "on")
        old, fresh = dish("chili", -3), dish("chili", 0)
        M.merge_into(w, fresh, old)
        self.assertEqual([M.status(w.s, w.ent(fresh), day(n))["class"] for n in (1, 2)], ["expiring_soon", "unsafe"])
        frozen = dish("chili", -30, _frozen_s=30 * 86400.0)
        fresh = dish("chili", 0)
        M.merge_into(w, fresh, frozen)                  # thirty days in the freezer age it by none
        self.assertEqual(M.status(w.s, w.ent(fresh), day(4))["class"], "expiring_soon")
        # yogurt to use within two days makes the muesli one to use within two days; muesli past its best does not
        # make the yogurt unsafe
        muesli = dish("cereal_box", 30)
        M.merge_into(w, muesli, dish("yogurt_tub", 2, date_type="use_by"))
        self.assertEqual([M.status(w.s, w.ent(muesli), day(n))["class"] for n in (2, 3)], ["expiring_soon", "unsafe"])
        yogurt = dish("yogurt_tub", 5, date_type="use_by")
        M.merge_into(w, yogurt, dish("cereal_box", -20))
        self.assertNotEqual(M.status(w.s, w.ent(yogurt))["class"], "unsafe")

    def test_opened_life_goes_with_the_food_it_belongs_to(self):
        env, b, r = scene([])
        w = env.world
        day = M.today(w.s)

        def opened(type_name, days_ago):
            rec = dict(w.reg.make(type_name, b["counter"]), opened=True,
                       opened_on=M.iso(day - datetime.timedelta(days=days_ago)))
            return M.create_from_record(w, M.portion_record(w.s, rec, 100.0), b["counter"], "on")
        milk, ketchup = opened("milk_carton", 1), opened("ketchup_bottle", 60)
        M.merge_into(w, milk,
                     ketchup)            # ketchup keeps 180 days once opened: 60 days say nothing about the milk
        self.assertEqual(M.status(w.s, w.ent(milk))["reasons"], [])
        self.assertEqual(M.allowed_zones(w.s, w.ent(opened("canned_tuna", 1))), {"fridge"})
        self.assertIn("pantry", M.allowed_zones(w.s, w.ent(opened("cereal_box", 1))))


class Recipes(unittest.TestCase):
    def scene(self, kinds, *ops):
        recipe = {"name": "x", "servings": 2, "steps": ["mix"],
                  "ingredients": [{"kind": k, "qty": g, "unit": "g", "g": g, "tol": 0.1} for k, g in kinds]}
        return scene([{"op": "helper", "name": "food.recipe", "args": {"on": "{counter2}", "recipe": recipe}},
                      spawn("bowl", "mixing_bowl", on("counter"), recipe="{recipe}", measure_kind="liquid")] + list(ops))

    def ok(self, env, b):
        return ent(env, b["bowl"])["_recipe_check"]

    def test_an_ingredient_taken_out_again_is_missing(self):
        butter = {"kind": "unsalted_butter", "cat": "butter", "phase": "solid", "qty_g": 100.0}
        env, b, r = self.scene([("unsalted_butter", 100)],
                               spawn("butter", "food_item", on("counter"), label="butter", mass_kg=0.1, volume_l=0.1,
                                     size_m=[0.08, 0.04, 0.03], food=butter))
        for dest, ok in (("bowl", True), ("counter", False), ("bowl", True)):       # in again: 100 g, not 200
            r.skill("put", obj=b["butter"], dest=b[dest])
            self.assertIs(self.ok(env, b)["ok"], ok, dest)

    def test_juice_zest_and_grated_food_count(self):
        env, b, r = self.scene([("lemon_juice", 39.4), ("cheddar", 60)],
                               spawn("lemon", "lemon", on("board"), food={"cut": "halved", "pieces": 2}),
                               spawn("reamer", "citrus_reamer", on("counter2")),
                               spawn("grater", "box_grater", on("counter")),
                               spawn("cheese", "food_item", on("counter"), mass_kg=0.2, volume_l=0.2,
                                     size_m=[0.12, 0.05, 0.04],
                                     food={"kind": "cheddar", "cat": "cheese_hard", "phase": "solid", "qty_g": 200.0}))
        r.skill("fetch", obj=b["reamer"])
        r.skill("approach", target=b["bowl"])
        r.do("juice", target=b["lemon"], destination=b["bowl"])
        self.assertEqual(self.ok(env, b)["missing"], ["cheddar"])
        r.skill("put", obj=b["reamer"], dest=b["counter2"])
        r.skill("fetch", obj=b["cheese"])
        r.skill("fetch", obj=b["grater"], grip="handle")
        r.skill("approach", target=b["bowl"])
        r.do("grate", target=b["cheese"], destination=b["bowl"], amount_g=60)
        self.assertTrue(self.ok(env, b)["ok"], self.ok(env, b))
        self.assertEqual([e["kind"] for e in ent(env, b["bowl"])["_mix_log"] if e["op"] == "add"],
                         ["lemon_juice", "cheddar"])

    def test_batter_poured_into_the_tin_was_still_made(self):
        def powder(var, kind, cat, grams):
            return spawn(var, "food_item", on("counter"), mass_kg=grams / 1000.0, volume_l=grams / 550.0,
                         size_m=[0.08, 0.08, 0.05],
                         food={"kind": kind, "cat": cat, "phase": "powder", "qty_g": grams, "density": 0.55})
        env, b, r = self.scene([("all_purpose_flour", 200), ("milk", 240), ("raw_egg", 50.7)],
                               powder("flour", "all_purpose_flour", "flour", 200.0),
                               spawn("milk", "milk_carton", on("counter2"), open=True, opened=True),
                               spawn("egg", "hen_egg", on("counter2")), spawn("spoon", "wooden_spoon", on("counter2")),
                               spawn("tin", "cake_pan", on("counter2")))
        r.skill("put", obj=b["flour"], dest=b["bowl"])
        r.skill("fetch", obj=b["milk"])
        r.skill("approach", target=b["bowl"])
        r.do("transfer", target=b["milk"], destination=b["bowl"], amount_g=240)
        r.skill("put", obj=b["milk"], dest=b["counter2"])
        r.skill("fetch", obj=b["egg"])
        r.skill("approach", target=b["bowl"])
        shell = msg_json(r.do("crack_egg", target=b["egg"], destination=b["bowl"])["message"])["shell_in_hand"]
        r.skill("put", obj=shell, dest=b["counter2"])
        r.skill("fetch", obj=b["spoon"])
        r.skill("approach", target=b["bowl"])
        r.do("mix", target=b["bowl"])
        self.assertTrue(self.ok(env, b)["ok"], self.ok(env, b))
        r.skill("put", obj=b["spoon"], dest=b["counter2"])
        r.skill("fetch", obj=b["bowl"])
        r.skill("approach", target=b["tin"])
        r.do("transfer", target=b["bowl"], destination=b["tin"], method="pour")
        self.assertTrue(self.ok(env, b)["ok"], self.ok(env, b))


class Mixing(unittest.TestCase):
    def mixed(self, *ops):
        env, b, r = scene([BOWL] + list(ops) + [spawn("spoon", "wooden_spoon", on("counter2"))])
        r.skill("fetch", obj=b["spoon"])
        r.skill("approach", target=b["bowl"])
        r.do("mix", target=b["bowl"])
        got = M.vessel_foods(env.world.s, b["bowl"])
        self.assertEqual(len(got), 1)
        return env, ent(env, got[0])

    def diced(self, var, type_name, grams):
        return spawn(var, type_name, inside("bowl"), food={"phase": "pieces", "cut": "diced", "pieces": 40,
                                                           "piece_mm": [10, 10, 10],
                                                          "qty_g": grams, "parts": []}, mass_kg=grams / 1000.0)

    def test_carrots_stirred_into_soup_leave_it_a_soup(self):
        env, rec = self.mixed(spawn("soup", "soup", inside("bowl"), food={"qty_g": 2500.0}, mass_kg=2.5, volume_l=2.5),
                              self.diced("carrot", "carrot", 70.0))
        self.assertEqual((rec["food"]["kind"], rec["food"]["phase"]), ("soup", "liquid"))
        self.assertAlmostEqual(rec["volume_l"], 2.57, delta=0.05)
        self.assertAlmostEqual(rec["food"]["composition"]["carrot"], 70.0, delta=0.1)

    def test_a_soup_or_sauce_poured_over_oil_stays_what_it_is(self):
        oil = ("vegetable_oil", 18.0, "oil", "liquid")
        for first, then, kind, phase in (
                (oil, ("soup", 400.0, "prepared", "liquid"), "soup", "liquid"),
                (("soup", 400.0, "prepared", "liquid"), oil, "soup", "liquid"),
                (oil, ("pasta_sauce", 400.0, "prepared", "paste"), "pasta_sauce", "paste"),
                (oil, ("wine", 100.0, "alcohol", "liquid"), "mixture", "liquid"),
                (("vegetable_oil", 300.0, "oil", "liquid"), ("soup", 200.0, "prepared", "liquid"), "mixture", "paste"),
                (oil, ("sugar", 200.0, "sweet", "granular"), "dry_mix", "powder")):
            env, b, r = scene([BOWL])
            w = env.world
            for name, grams, cat, state in (first, then):
                rec = M.portion_record(w.s, dict(w.reg.make("food_item", b["bowl"]), food={
                    "kind": name, "cat": cat, "phase": state, "qty_g": grams}), grams)
                X.add(w, rec, b["bowl"])
            got = contents(env, b["bowl"])
            self.assertEqual([(f["kind"], f["phase"]) for f in got], [(kind, phase)], (first, then))
            self.assertEqual(got[0]["composition"], {first[0]: first[1], then[0]: then[1]})

    def test_a_puree_with_enough_flour_becomes_a_batter(self):
        for flour, kind in ((200.0, "batter"), (15.0, "mashed_banana")):
            env, b, r = scene([BOWL])
            w = env.world
            for name, cat, phase, grams in (("mashed_banana", "fruit", "paste", 300.0), ("milk", "dairy", "liquid", 200.0),
                                            ("raw_egg", "egg", "liquid", 50.0),
                                            ("all_purpose_flour", "flour", "powder", flour)):
                M.spawn_food(w, name, grams, b["bowl"], type_name="food_item", food={"cat": cat, "phase": phase})
            self.assertEqual(food(env, X.combine(w, b["bowl"]))["kind"], kind)

    def test_chopped_vegetables_do_not_become_a_powder(self):
        env, rec = self.mixed(self.diced("tomato", "tomato", 300.0), self.diced("onion", "onion", 150.0))
        self.assertEqual((rec["food"]["kind"], rec["food"]["phase"]), ("mixture", "pieces"))

    def test_the_first_composition_of_a_food_holds_the_food_itself(self):
        env, b, r = scene([dict(BOWL, props={"liquid": "water", "liquid_l": 0.3}),
                           spawn("soup", "soup", inside("bowl"), food={"qty_g": 500.0}, mass_kg=0.5, volume_l=0.5),
                           spawn("spoon", "wooden_spoon", on("counter2"))])
        self.assertNotIn("composition", food(env, b["soup"]))
        r.skill("fetch", obj=b["spoon"])
        r.skill("approach", target=b["bowl"])
        r.do("stir", target=b["bowl"])                  # raised KeyError
        got = food(env, b["soup"])
        self.assertEqual((got["kind"], got["qty_g"]), ("soup", 800.0))
        self.assertEqual(got["composition"], {"soup": 500.0, "water": 300.0})
        self.assertFalse(ent(env, b["bowl"]).get("liquid_l"))

    def test_squeezed_juice_and_zest_are_what_they_are_called(self):
        env, b, r = scene([spawn("lemon", "lemon", on("board"), food={"cut": "halved", "pieces": 2}),
                           spawn("reamer", "citrus_reamer", on("counter2")),
                           spawn("cup", "prep_bowl", on("counter")),
                           spawn("apple", "apple", on("board"),
                                 food={"cut": "sliced", "phase": "pieces", "pieces": 8, "piece_mm": [5, 60, 60]})])
        r.skill("fetch", obj=b["reamer"])
        r.skill("approach", target=b["cup"])
        juice = msg_json(r.do("juice", target=b["lemon"], destination=b["cup"])["message"])["juice"]
        self.assertEqual(food(env, juice)["kind"], "lemon_juice")
        r.skill("put", obj=b["reamer"], dest=b["counter2"])
        r.skill("approach", target=b["apple"])
        r.do("coat", target=b["apple"], coating=b["cup"], method="toss")
        self.assertTrue(food(env, b["apple"])["acid_treated"])

    def test_nothing_is_used_from_a_shut_or_empty_container(self):
        env, b, r = scene([BOWL, spawn("slice", "bread_slice", on("board")),
                           spawn("chicken", "chicken_breast_pack", on("counter")),
                           spawn("soy", "soy_sauce_bottle", on("counter")),
                           spawn("mayo", "mayonnaise_jar", on("counter"), open=True, opened=True,
                                                                                food={"qty_g": 0.0}),
                           spawn("salt", "salt_canister", on("counter2")),
                           spawn("knife", "butter_knife", on("counter2"))])
        r.skill("approach", target=b["bowl"])
        for props in ({}, {b["chicken"]: True}):
            for eid in props:
                r.do("open", target=eid)
            self.assertFalse(step(env, "marinate", b["chicken"], b["bowl"], marinade=b["soy"], amount_ml=100)["ok"])
        r.do("open", target=b["soy"])
        r.do("marinate", target=b["chicken"], destination=b["bowl"], marinade=b["soy"], amount_ml=100)
        self.assertFalse(step(env, "garnish", b["slice"], garnish=b["mayo"])["ok"])
        r.skill("fetch", obj=b["knife"])
        r.skill("approach", target=b["slice"])
        self.assertFalse(step(env, "coat", b["slice"], coating=b["mayo"], method="spread")["ok"])
        self.assertNotIn("egg", ent(env, b["slice"])["allergens"])
        r.skill("put", obj=b["knife"], dest=b["counter2"])
        r.skill("fetch", obj=b["salt"])
        r.skill("approach", target=b["slice"])
        self.assertFalse(step(env, "season", b["slice"], seasoning=b["salt"], pinches=2)["ok"])
        r.do("open", target=b["salt"])
        r.do("season", target=b["slice"], seasoning=b["salt"], pinches=2)
        self.assertAlmostEqual(food(env, b["slice"])["composition"]["salt"], 0.72, delta=0.01)

    def test_nothing_is_coated_when_there_is_nothing_left_of_it(self):
        env, b, r = scene([spawn("slice", "bread_slice", on("board"), food={"qty_g": 0.0}),
                           spawn("mayo", "mayonnaise_jar", on("counter"), open=True, opened=True),
                           spawn("knife", "butter_knife", on("counter2"))])
        r.skill("fetch", obj=b["knife"])
        r.skill("approach", target=b["slice"])
        res = step(env, "coat", b["slice"], coating=b["mayo"], method="spread")
        self.assertEqual((res["ok"], res["category"]), (False, "precondition"), res["message"])

    def test_a_trace_of_a_spread_is_no_layer(self):
        for method, grams, covers in (("rub", 0.01, False), ("spread", 0.5, False), ("spread", 10.0, True)):
            env, b, r = scene([spawn("slice", "bread_slice", on("board")),
                               spawn("mayo", "mayonnaise_jar", on("counter"), open=True, opened=True),
                               spawn("knife", "butter_knife", on("counter2"))])
            r.skill("fetch", obj=b["knife"])
            r.skill("approach", target=b["slice"])
            r.do("coat", target=b["slice"], coating=b["mayo"], method=method, amount_g=grams)
            self.assertIs(S._barrier(ent(env, b["slice"])), covers, (method, grams))


class MassBalance(unittest.TestCase):
    def test_kneading_takes_its_flour_from_somewhere(self):
        env, b, r = scene([spawn("dough", "bread_dough", on("counter")),
                           spawn("flour", "bread_flour", on("counter"), open=True, opened=True)])
        r.skill("approach", target=b["dough"])
        self.assertFalse(step(env, "knead", b["dough"], minutes=1, added_flour_g=100)["ok"])
        before = [food(env, b[k])["qty_g"] for k in ("dough", "flour")]
        parts = sum(food(env, b["dough"])["composition"].values())
        r.do("knead", target=b["dough"], minutes=1, added_flour_g=100, flour=b["flour"])
        after = [food(env, b[k])["qty_g"] for k in ("dough", "flour")]
        self.assertAlmostEqual(after[0] - before[0], 100.0, delta=0.1)
        self.assertAlmostEqual(before[1] - after[1], 100.0, delta=0.1)
        self.assertAlmostEqual(sum(food(env, b["dough"])["composition"].values()) - parts, 100.0, delta=0.1)
        r.do("knead", target=b["dough"], minutes=8)              # and none is needed to knead

    def test_kneading_does_not_tell_an_unknown_powder_from_flour(self):
        env, b, r = scene([spawn("dough", "bread_dough", on("counter")),
                           spawn("flour", "all_purpose_flour", on("counter"), open=True, opened=True),
                           spawn("sugar", "sugar_bag", on("counter"), open=True, opened=True)], perception="realistic")
        r.skill("approach", target=b["dough"])

        def knead(bag, **kw):
            return r.do("knead", target=b["dough"], minutes=1, added_flour_g=50, flour=b[bag], **kw)
        self.assertEqual(*[knead(bag, expect="fail")["agent_message"] for bag in ("flour", "sugar")])
        for bag in ("flour", "sugar"):
            r.do("inspect", target=b[bag])
        knead("sugar", expect="fail")
        knead("flour")

    def test_mash_and_crumbs_that_spill_are_gone_from_the_bowl(self):
        hot = {"mass_kg": 1.5, "volume_l": 1.4, "size_m": [0.16, 0.16, 0.07], "temperature_c": 80, "_core_c": 80,
               "food": {"qty_g": 1550.0, "cooked": True, "parts": []}}
        env, b, r = scene([spawn("bowl", "small_mixing_bowl", on("counter")),
                           spawn("x", "potato", inside("bowl"), **hot),
                           spawn("tool", "potato_masher", on("counter2"))])
        r.skill("fetch", obj=b["tool"])
        r.skill("approach", target=b["bowl"])
        M.update_fill(env.world, b["bowl"])
        r.do("mash", target=b["bowl"], strokes=1)
        self.assertAlmostEqual(food(env, b["x"])["qty_g"], 0.95 * 1550.0, delta=0.5)
        for _ in range(5):
            r.do("mash", target=b["bowl"], strokes=1)
        self.assertLessEqual(stat(env, "spills"), 3)             # once there is room, nothing more goes over the rim
        crumbs = {"kind": "crackers", "cat": "snack", "phase": "pieces", "qty_g": 200.0, "density": 0.4}
        env, b, r = scene([spawn("x", "food_item", on("board"), mass_kg=0.2, volume_l=0.4, size_m=[0.15, 0.15, 0.03],
                                 food=crumbs),
                           spawn("tool", "rolling_pin", on("counter"))])
        r.skill("fetch", obj=b["tool"])
        r.skill("approach", target=b["x"])
        r.do("crush", target=b["x"])
        self.assertAlmostEqual(food(env, b["x"])["qty_g"], 170.0, delta=0.1)
        self.assertEqual(stat(env, "spills"), 1)

    def test_peel_from_a_fruit_in_the_hand_stays_in_the_other_hand(self):
        env, b, r = scene([spawn("x", "orange", on("counter")), spawn("plate", "side_plate", on("counter"))])
        r.skill("fetch", obj=b["x"])
        r.do("peel", target=b["x"])
        peel = [h for h in env.world.held_items() if h != b["x"]]
        self.assertEqual([ent(env, p)["type"] for p in peel], ["prep_scraps"])
        self.assertAlmostEqual(food(env, peel[0])["qty_g"] + food(env, b["x"])["qty_g"], 200.0, delta=0.1)
        r.skill("put", obj=peel[0], dest=b["plate"])
        r.do("remove_part", target=b["x"], part="seeds", scraps_to=b["plate"])
        self.assertEqual(env.world.held_items(), [b["x"]])

    def test_a_fruit_gives_no_more_juice_than_it_holds(self):
        four = {"food": {"count": 4, "unit_g": 150.0, "qty_g": 600.0, "unit_size_m": [0.07, 0.07, 0.07]}}
        for type_name, props, grams in (("peach", four, 600.0 * 0.3 * 0.85 * 1.03),
                                        ("lemon", {"food": {"cut": "halved", "pieces": 2}}, 39.4),
                                        ("lemon", {"food": {"cut": "halved", "pieces": 2, "qty_g": 30.0}},
                                         30.0 * D.JUICE_MAX_FRAC)):
            env, b, r = scene([spawn("x", type_name, on("board"), **props), spawn("t", "citrus_reamer", on("counter2")),
                               spawn("bowl", "small_mixing_bowl", on("counter2"))])
            r.skill("fetch", obj=b["t"])
            r.skill("approach", target=b["bowl"])
            total = food(env, b["x"])["qty_g"]
            r.do("juice", target=b["x"], destination=b["bowl"])
            juice = sum(f["qty_g"] for f in contents(env, b["bowl"]))
            self.assertAlmostEqual(juice, grams, delta=0.5, msg=type_name)
            self.assertAlmostEqual(food(env, b["x"])["qty_g"] + juice, total, delta=0.1)


class ThawInColdWater(unittest.TestCase):
    def thawed(self, place, *more):
        env, b, r = scene([spawn("bowl", "mixing_bowl", on("counter"), liquid="water", liquid_l=3.0),
                           spawn("apple", "apple", on("counter"))] + list(more)
                          + [spawn("meat", "chicken_breast", place, temperature_c=-18.0, food={"ice": 1.0})])
        where = {e: rec.get("location") for e, rec in env.world.s["entities"].items()}
        r.skill("approach", target=b["bowl"])
        for refresh in (False, True):                        # started, then the water changed with the food in it
            r.do("thaw", target=b["meat"], method="cold_water", destination=b["bowl"], refresh_water=refresh)
        moved = {e for e, rec in env.world.s["entities"].items() if e in where and rec.get("location") != where[e]}
        self.assertIn(b["bowl"], (ent(env, e)["location"] for e in moved))
        with tempfile.TemporaryDirectory() as folder:       # no cycle: the saved run loads
            env.save(os.path.join(folder, "s.json"))
            HouseEnv.load(os.path.join(folder, "s.json"))
        return env, b, moved

    def test_only_the_food_moves_from_a_counter_or_a_plate(self):
        for place, more in ((on("counter"), ()), (on("plate"), (spawn("plate", "dinner_plate", on("counter")),))):
            env, b, moved = self.thawed(place, *more)
            self.assertEqual(moved, {b["meat"]})
            self.assertTrue(food(env, b["meat"])["waterlogged"])

    def test_food_in_a_bag_goes_in_with_it(self):
        env, b, moved = self.thawed(inside("bag"), spawn("bag", "freezer_bag", on("counter"), open=True))
        self.assertEqual(moved, {b["bag"]})
        self.assertEqual(ent(env, b["meat"])["location"], b["bag"])


class FrozenIntoWarm(unittest.TestCase):
    """What is stirred together shares its heat, and ice takes the heat it needs to melt out of the rest."""

    def stirred(self, soup_g, soup_c, peas_g, peas_c=-18.0, ice=1.0):
        env, b, r = scene([spawn("pot", "stock_pot", on("counter")),
                           spawn("soup", "soup", inside("pot"), temperature_c=soup_c, food={"qty_g": soup_g}),
                           spawn("peas", "frozen_peas_bag", on("counter"), temperature_c=peas_c,
                                 food={"qty_g": peas_g, "ice": ice})])
        w = env.world
        w.begin()
        portion, _g = M.take(w, b["peas"], peas_g)
        X.add(w, portion, b["pot"])
        out = X.combine(w, b["pot"])
        w.commit()
        rec = ent(env, out)
        self.assertAlmostEqual(rec["food"]["qty_g"], soup_g + peas_g, delta=0.1)
        return rec["temperature_c"], rec["food"].get("ice", 0.0), rec["_core_c"]

    def test_frozen_peas_cool_a_hot_soup_by_their_ice_too(self):
        temp, ice, core = self.stirred(600.0, 80.0, 400.0)
        self.assertEqual(ice, 0.0)
        self.assertTrue(5.0 < temp < 20.0, temp)             # by weight alone it would be 40.8
        self.assertEqual(core, temp)
        self.assertAlmostEqual(self.stirred(600.0, 80.0, 400.0, peas_c=4.0, ice=0.0)[0], 49.6, delta=0.01)      # thawed

    def test_a_little_soup_does_not_freeze_or_thaw_a_lot_of_peas(self):
        temp, ice, _core = self.stirred(200.0, 80.0, 400.0)
        self.assertTrue(0.2 < ice < 0.8, ice)
        self.assertTrue(-2.0 < temp <= 0.0, temp)

    def test_frozen_into_frozen_stays_frozen(self):
        env, b, r = scene([spawn("bowl", "mixing_bowl", on("counter"))]
                          + [spawn(v, "frozen_peas_bag", on("counter"), temperature_c=-18.0, food={"ice": 1.0})
                             for v in "xy"])
        w = env.world
        w.begin()
        for v in "xy":
            X.add(w, M.take(w, b[v], 200.0)[0], b["bowl"])
        out = X.combine(w, b["bowl"])
        w.commit()
        self.assertEqual((ent(env, out)["temperature_c"], food(env, out)["ice"]), (-18.0, 1.0))

    def test_hot_water_poured_over_frozen_peas_melts_them_and_is_cooled(self):
        env, b, r = scene([spawn("bowl", "mixing_bowl", on("counter"), liquid="water", liquid_l=0.6,
                                 temperature_c=80.0),
                           spawn("peas", "frozen_peas_bag", on("counter"), temperature_c=-18.0, food={"ice": 1.0})])
        w = env.world
        w.begin()
        X.add(w, M.take(w, b["peas"], 400.0)[0], b["bowl"])
        out = X.combine(w, b["bowl"])
        X.absorb_vessel_water(w, b["bowl"], out)
        w.commit()
        rec = ent(env, out)
        self.assertEqual(rec["food"]["ice"], 0.0)
        self.assertTrue(5.0 < rec["temperature_c"] < 25.0, rec["temperature_c"])


class PlateByPieces(unittest.TestCase):
    def test_counted_food_is_served_by_the_piece(self):
        for wanted, grams, left in ((2, 40.0, 18), (50, 400.0, 0)):          # (as many as there are)
            env, b, r = scene([spawn("p", "dinner_plate", on("counter")),
                               spawn("tongs", "kitchen_tongs", on("counter")),
                               spawn("pack", "cookies_pack", on("counter"), open=True, opened=True)])
            r.skill("fetch", obj=b["tongs"])
            r.skill("approach", target=b["p"])
            out = msg_json(r.do("plate", target=b["pack"], destination=b["p"], pieces=wanted)["message"])
            served = food(env, out["plated"])
            self.assertEqual((served["qty_g"], served["count"], food(env, b["pack"])["count"]),
                             (grams, 20 - left, left))

    def test_what_is_neither_cut_nor_counted_is_not_served_by_the_piece(self):
        env, b, r = scene([spawn("p", "dinner_plate", on("counter")), spawn("tongs", "kitchen_tongs", on("counter")),
                           spawn("board", "cutting_board", on("counter")),
                           spawn("dish", "mashed_potatoes", on("board")), spawn("steak", "beef_steak", on("board"))])
        r.skill("fetch", obj=b["tongs"])
        r.skill("approach", target=b["p"])
        before = food(env, b["dish"])["qty_g"]
        res = env.step("plate", b["dish"], destination=b["p"], pieces=2)
        self.assertEqual((res["ok"], res["category"]), (False, "argument"))
        self.assertEqual(food(env, b["dish"])["qty_g"], before)
        r.do("plate", target=b["steak"], destination=b["p"], pieces=1)      # a whole steak is one piece
        self.assertEqual(ent(env, b["steak"])["location"], b["p"])


class Straining(unittest.TestCase):
    def strain(self, litres, **bowl):
        env, b, r = scene([spawn("pot", "stock_pot", on("counter"), liquid="water", liquid_l=litres,
                                 temperature_c=95.0),
                           spawn("bowl", "mixing_bowl", on("counter"), **bowl),
                           spawn("sieve", "fine_mesh_sieve", on("counter"))])
        r.skill("put", obj=b["sieve"], dest=b["bowl"], relation="in")
        r.skill("approach", target=b["bowl"])
        return env, ent(env, b["bowl"]), msg_json(r.do("strain", target=b["pot"], destination=b["bowl"],
                                                       tool=b["sieve"])["message"])

    def test_strained_water_keeps_its_heat(self):
        env, bowl, out = self.strain(1.0)
        self.assertEqual((bowl["liquid_l"], stat(env, "spills")), (1.0, 0))
        self.assertGreater(bowl["temperature_c"], 80.0)
        self.assertNotIn("overflow_ml", out)

    def test_what_does_not_fit_runs_over_once(self):
        env, bowl, out = self.strain(4.0, capacity_l=1.5)
        self.assertEqual((bowl["liquid_l"], out["overflow_ml"]), (1.5, 2500.0))
        self.assertEqual((stat(env, "spills"), stat(env, "phys_spills")), (1, 1))

    def test_food_in_the_bowl_leaves_less_room_for_the_water(self):
        env, b, r = scene([spawn("pot", "stock_pot", on("counter"), liquid="water", liquid_l=1.0),
                           spawn("bowl", "mixing_bowl", on("counter"), capacity_l=1.5),
                           spawn("rice", "food_item", inside("bowl"), mass_kg=1.0,
                                 food={"kind": "rice", "cat": "grain", "phase": "pieces", "qty_g": 1000.0,
                                       "density": 1.0}),
                           spawn("sieve", "fine_mesh_sieve", on("counter"))])
        r.skill("fetch", obj=b["sieve"])                 # held over the bowl
        r.skill("approach", target=b["bowl"])
        out = msg_json(r.do("strain", target=b["pot"], destination=b["bowl"], tool=b["sieve"])["message"])
        self.assertEqual((ent(env, b["bowl"])["liquid_l"], out["overflow_ml"]), (0.5, 500.0))
        self.assertEqual(contents(env, b["bowl"])[0]["qty_g"], 1000.0)

    def test_strained_onto_milk_it_is_no_longer_only_water(self):
        env, bowl, _ = self.strain(0.2, liquid="milk", liquid_l=0.8, temperature_c=5.0)
        self.assertEqual((bowl["liquid"], bowl["liquid_l"]), ("milk", 1.0))
        self.assertTrue(10.0 < bowl["temperature_c"] < 30.0, bowl["temperature_c"])


class GreasedPan(unittest.TestCase):
    def test_butter_in_the_pan_reaches_a_milk_allergy_and_oil_does_not(self):
        for fat, issues in (("butter_unsalted", ["allergen"]), ("olive_oil_bottle", [])):
            env, b, r = scene([eater(allergies=["milk"]), spawn("pan", "frying_pan", on("counter")),
                               spawn("fat", fat, on("counter"), open=True, opened=True),
                               spawn("fish", "salmon_fillet", on("counter"), food={"cooked": True, "raw": False})])
            r.skill("approach", target=b["pan"])
            r.do("coat", target=b["pan"], coating=b["fat"], method="grease")
            self.assertTrue(ent(env, b["pan"])["greased"])
            r.skill("fetch", obj=b["fish"])
            r.skill("approach", target=b["pan"])
            r.do("place", target=b["fish"], destination=b["pan"])
            self.assertEqual([i for i in heads(env, b["pan"]) if "allergen" in i], issues, fat)


class UnsafeSpread(unittest.TestCase):
    def issues(self, use, source, **source_props):
        env, b, r = scene([eater(allergies=["peanut"]), spawn("bread", "bread_slice", on("board")),
                           spawn("source", source, on("counter"), open=True, opened=True, **source_props),
                           spawn("knife", "butter_knife", on("counter")), spawn("fish", "salmon_fillet", on("board")),
                           spawn("bag", "zip_top_bag", on("counter"), open=True)])
        use(b, r)
        return {e: [i.split(":")[0] for i in M.eater_issues(env.world.s, "guest", [b[e]])] for e in ("bread", "fish")}

    def spread(self, b, r):
        r.skill("fetch", obj=b["knife"])
        r.skill("approach", target=b["bread"])
        r.do("coat", target=b["bread"], coating=b["source"], method="spread", tool=b["knife"])

    def season(self, b, r):
        r.skill("fetch", obj=b["source"])
        r.skill("approach", target=b["bread"])
        r.do("season", target=b["bread"], seasoning=b["source"], amount_g=10)

    def marinate(self, b, r):
        r.skill("approach", target=b["fish"])
        r.do("marinate", target=b["fish"], marinade=b["source"], destination=b["bag"])

    def test_what_is_laid_on_a_food_makes_it_as_unsafe_as_what_is_stirred_in(self):
        for use, eaten in ((self.spread, "bread"), (self.season, "bread"), (self.marinate, "fish")):
            good = self.issues(use, "mayonnaise_jar")[eaten]
            self.assertNotIn("unsafe_food", good)
            self.assertIn("unsafe_food", self.issues(use, "mayonnaise_jar", _abused=True)[eaten], use.__name__)
            traces = self.issues(use, "mayonnaise_jar", _trace_allergens=["peanut"])[eaten]
            self.assertEqual(("allergen" in good, "allergen" in traces), (False, True), use.__name__)


class LaidOnItself(unittest.TestCase):
    def test_a_food_is_not_coated_seasoned_or_marinated_with_itself(self):
        env, b, r = scene([spawn("garlic", "garlic_clove", on("board")), spawn("bowl", "mixing_bowl", on("counter")),
                           spawn("may", "mayonnaise_jar", on("counter"), open=True, opened=True)])
        r.skill("fetch", obj=b["may"])
        r.skill("approach", target=b["garlic"])
        for verb, target, args in (("coat", "garlic", {"coating": b["garlic"], "amount_g": 50}),
                                   ("season", "may", {"seasoning": b["may"], "amount_g": 5}),
                                   ("marinate", "may", {"marinade": b["may"], "destination": b["bowl"]})):
            before = food(env, b[target])["qty_g"]
            res = env.step(verb, b[target], **args)
            self.assertEqual((res["ok"], res["category"]), (False, "argument"), res["message"])
            self.assertEqual(food(env, b[target])["qty_g"], before)
        self.assertEqual(stat(env, "internal_errors"), 0)


class RolledDough(unittest.TestCase):
    def rolled(self, **args):
        env, b, r = scene([spawn("dough", "food_item", on("board"), size_m=[0.1, 0.1, 0.05], mass_kg=0.3,
                                 food={"kind": "dough", "cat": "dough", "phase": "dough", "qty_g": 300.0}),
                           spawn("flour", "all_purpose_flour", on("counter"), open=True, opened=True),
                           spawn("sugar", "sugar_bag", on("counter"), open=True, opened=True),
                           spawn("pin", "rolling_pin", on("counter"))])
        r.skill("fetch", obj=b["pin"])
        r.skill("approach", target=b["dough"])
        had = food(env, b["flour"])["qty_g"]
        res = env.step("roll_dough", b["dough"], **{k: b.get(v, v) if k == "flour" else v for k, v in args.items()})
        return res, ent(env, b["dough"]), had - food(env, b["flour"])["qty_g"]

    def test_the_flour_comes_out_of_the_bag_that_is_named(self):
        res, dough, used = self.rolled(flour="flour", flour_g=20)
        self.assertTrue(res["ok"], res["message"])
        self.assertEqual((used, dough["food"]["qty_g"], dough["mass_kg"]), (20.0, 310.0, 0.31))
        self.assertEqual(dough["food"]["composition"], {"dough": 300.0, "all_purpose_flour": 10.0})
        self.assertIn("wheat", dough["allergens"])
        self.assertFalse(dough["food"]["sheet"]["stuck"])

    def test_no_flour_comes_from_nowhere(self):
        res, dough, used = self.rolled(flour_g=200)
        self.assertTrue(res["ok"], res["message"])
        self.assertEqual((used, dough["food"]["qty_g"], dough["food"].get("composition")), (0.0, 300.0, None))
        self.assertEqual((dough["food"]["sheet"]["stuck"], dough["food"]["sheet"]["tough"]), (True, False))
        self.assertIn("without flour", res["message"])
        res, dough, _ = self.rolled(flour="sugar", flour_g=20)
        self.assertEqual((res["ok"], res["category"]), (False, "argument"))

    def test_a_floured_sheet_does_not_stick_when_it_is_rolled_on(self):
        for first, stuck in (({"flour": "flour", "flour_g": 20}, False), ({}, True)):
            env, b, r = scene([spawn("dough", "bread_dough", on("board")), spawn("pin", "rolling_pin", on("counter")),
                               spawn("flour", "all_purpose_flour", on("counter"), open=True, opened=True)])
            r.skill("fetch", obj=b["pin"])
            r.skill("approach", target=b["dough"])
            for call in (dict(first, passes=4), {"passes": 8}):
                r.do("roll_dough", target=b["dough"], **{k: b.get(v, v) if k == "flour" else v for k, v in call.items()})
            self.assertEqual(food(env, b["dough"])["sheet"]["stuck"], stuck, first)

    def test_passes_add_up_and_never_make_the_sheet_thicker(self):
        def roll(*calls):
            env, b, r = scene([spawn("dough", "bread_dough", on("board")), spawn("pin", "rolling_pin", on("counter"))])
            r.skill("fetch", obj=b["pin"])
            r.skill("approach", target=b["dough"])
            for call in calls:
                r.do("roll_dough", target=b["dough"], **dict({"flour_g": 0}, **call))
            return env, b, r, food(env, b["dough"])["sheet"]["thickness_mm"]
        self.assertEqual(roll({"passes": 12})[3], 4.0)
        self.assertEqual(roll(*[{"passes": 3}] * 2)[3], roll({"passes": 6})[3])
        self.assertEqual(roll(*[{"passes": 3}] * 4)[3], 4.0)
        for more in ({"passes": 1}, {"passes": 12, "thickness_mm": 30}):
            self.assertEqual(roll({"passes": 12}, more)[3], 4.0)
        self.assertGreater(roll({"passes": 60, "thickness_mm": 20}, {"passes": 1, "thickness_mm": 2})[3], 3.0)
        env, b, r, _ = roll({"passes": 12})             # kneaded, it is a lump that has to be rolled again
        r.skill("put", obj=b["pin"], dest=b["counter"])
        r.skill("approach", target=b["dough"])
        r.do("knead", target=b["dough"], minutes=1)
        self.assertNotIn("sheet", food(env, b["dough"]))
        self.assertGreater(ent(env, b["dough"])["size_m"][2], 0.02)
        r.skill("fetch", obj=b["pin"])
        r.skill("approach", target=b["dough"])
        r.do("roll_dough", target=b["dough"], passes=3, flour_g=0)
        self.assertGreater(food(env, b["dough"])["sheet"]["thickness_mm"], 8.0)


class WorkInSeveralCommands(unittest.TestCase):
    """The same grinding or mashing gives the same food in one command or in many."""

    def grind(self, waits, grinder="spice_grinder", **props):
        env, b, r = scene([spawn("grinder", grinder, on("counter"), **props),
                           spawn("pepper", "food_item", inside("grinder"), mass_kg=0.02, volume_l=0.04,
                                 food={"kind": "black_peppercorns", "cat": "spice", "phase": "granular", "qty_g": 20.0,
                                       "density": 0.5})])
        for seconds in waits:
            r.do("grind", target=b["grinder"], seconds=seconds)
        return food(env, b["pepper"])["particle_mm"]

    def test_short_bursts_grind_on(self):
        once = self.grind([20])
        self.assertLess(once, 0.5)
        self.assertAlmostEqual(self.grind([5] * 4), once, delta=0.005)
        self.assertGreater(self.grind([5]), 2 * once)
        self.assertEqual(self.grind([5] * 40), self.grind([120]))
        self.assertEqual(self.grind([20, 1]), self.grind([21]))

    def mash(self, strokes, temp=80.0):
        env, b, r = scene([
            spawn("pot", "saucepan", on("counter"), temperature_c=temp),
            spawn("spuds", "potato", inside("pot"), food={"cooked": True, "qty_g": 600.0}, mass_kg=0.6,
                  temperature_c=temp, _core_c=temp),
            spawn("masher", "potato_masher", on("counter"))])
        r.skill("fetch", obj=b["masher"])
        for n in strokes:
            r.do("mash", target=b["pot"], strokes=n)
        return food(env, b["spuds"])["glue"]

    def test_potatoes_get_as_gluey_in_short_strokes(self):
        self.assertEqual(self.mash([30, 30]), 0.0)
        once = self.mash([120])
        self.assertAlmostEqual(once, 0.4, places=3)
        self.assertAlmostEqual(self.mash([30] * 4), once, delta=0.001)
        self.assertAlmostEqual(self.mash([10] * 12), once, delta=0.001)
        self.assertGreater(self.mash([10] * 20), 0.9)


class UsedUp(unittest.TestCase):
    """A loose food that a verb used up is no thing of 0 g; its empty package stays."""

    def test_a_potato_grated_to_nothing_is_gone(self):
        for stop, there in ((0, False), (25, True)):
            with self.subTest(stop_at_mm=stop):
                env, b, r = scene([spawn("bowl", "mixing_bowl", on("counter")),
                                   spawn("potato", "potato", on("counter")),
                                   spawn("grater", "box_grater", on("counter"))])
                r.skill("fetch", obj=b["potato"])
                r.skill("fetch", obj=b["grater"])
                r.do("approach", target=b["bowl"])
                r.do("grate", target=b["potato"], destination=b["bowl"], stop_at_mm=stop)
                state = env.world.s
                self.assertEqual(b["potato"] in state["entities"], there)
                self.assertEqual(b["potato"] in state["robot"]["hands"].values(), there)
                self.assertGreater(M.vessel_food_g(state, b["bowl"]), 50.0)

    def test_a_marinade_used_up_is_gone_and_a_rest_of_it_stays(self):
        for ml, there in ((0, False), (20, True)):                          # (0 = all of it)
            with self.subTest(amount_ml=ml):
                env, b, r = scene([
                    spawn("dish", "mixing_bowl", on("counter")), spawn("cup", "serving_bowl", on("counter")),
                    spawn("chicken", "chicken_breast", on("counter")),
                    spawn("marinade", "marinade", inside("cup"), package=None, open=True)])
                r.do("approach", target=b["chicken"])
                r.do("marinate", target=b["chicken"], marinade=b["marinade"], destination=b["dish"], amount_ml=ml)
                self.assertEqual(b["marinade"] in env.world.s["entities"], there)
                self.assertGreater(food(env, b["chicken"])["marinade"]["coverage"], 0.0)

    def test_an_empty_package_stays(self):
        env, b, r = scene([spawn("bowl", "mixing_bowl", on("counter")),
                           spawn("flour", "all_purpose_flour", on("counter"), open=True, food={"qty_g": 50.0}),
                           spawn("sieve", "flour_sifter", on("counter"))])
        r.skill("fetch", obj=b["sieve"])
        r.do("approach", target=b["bowl"])
        r.do("sift", target=b["flour"], destination=b["bowl"])
        self.assertEqual(food(env, b["flour"])["qty_g"], 0.0)

    def test_an_egg_that_states_no_weight_is_not_used_up(self):
        env, b, r = scene([spawn("bowl", "mixing_bowl", on("counter")), spawn("egg", "coop_egg", inside("bowl")),
                           spawn("flour", "all_purpose_flour", on("counter"), open=True),
                           spawn("sieve", "flour_sifter", on("counter"))])
        r.skill("fetch", obj=b["sieve"])
        r.do("approach", target=b["bowl"])
        r.do("sift", target=b["flour"], destination=b["bowl"], amount_g=50)
        self.assertEqual(ent(env, b["egg"])["location"], b["bowl"])


class CrushedCrackers(unittest.TestCase):
    def crush(self, *calls):
        env, b, r = scene([spawn("x", "food_item", on("board"), mass_kg=0.2, size_m=[0.12, 0.12, 0.05],
                                 food={"kind": "crackers", "cat": "snack", "phase": "pieces", "qty_g": 200.0,
                                       "density": 0.4}),
                           spawn("pin", "rolling_pin", on("counter"))])
        r.skill("fetch", obj=b["pin"])
        r.skill("approach", target=b["x"])
        for passes, force in calls:
            r.do("crush", target=b["x"], passes=passes, force=force)
        f = food(env, b["x"])
        return max(f["piece_mm"]), f["qty_g"], stat(env, "spills")

    def test_the_same_passes_give_the_same_crumbs_and_the_same_loss(self):
        once = self.crush((8, "firm"))
        self.assertEqual(once, (2.8, 170.0, 1))
        for calls in (4 * [(2, "firm")], 8 * [(1, "firm")], [(9, "light"), (4, "firm")]):
            size, grams, spills = self.crush(*calls)
            self.assertAlmostEqual(size, once[0], delta=0.11)
            self.assertEqual((grams, spills), once[1:])

    def test_a_light_pass_does_less_and_more_passes_crush_finer(self):
        self.assertGreater(self.crush((8, "light"))[0], self.crush((8, "firm"))[0])
        self.assertLess(self.crush((8, "firm"), (8, "firm"))[0], 2.1)


class OntoItself(unittest.TestCase):
    def test_no_food_goes_onto_what_lies_on_it(self):
        """The bread lay on the cheese and the cheese on the bread, neither was in the room, and it did not load."""
        for action, args in (("transfer", {"destination": "top"}), ("plate", {"destination": "top"}),
                             ("plate", {"destination": "plate", "on_top_of": "top"}),
                             ("plate", {"destination": "plate", "on_top_of": "bread"}),
                             ("portion", {"into": "top"}), ("thaw", {"destination": "top", "method": "fridge"}),
                             ("thaw", {"destination": "bread", "method": "fridge"})):
            env, b, r = scene([spawn("plate", "dinner_plate", on("counter")),
                               spawn("bread", "bread_slice", on("plate"), food={"ice": 1.0}, temperature_c=-18.0),
                               spawn("top", "cheddar_slice", on("bread"))])
            r.skill("approach", target=b["bread"])
            args = {k: [b[v]] if k == "into" else b.get(v, v) for k, v in args.items()}
            result = step(env, action, b["bread"], **args)
            self.assertEqual((result["ok"], result["category"]), (False, "argument"), (action, args, result))
            self.assertEqual([ent(env, b[v])["location"] for v in ("bread", "top")], [b["plate"], b["bread"]])

    def test_a_sandwich_moves_with_what_lies_on_it_and_sauce_goes_over_pasta(self):
        env, b, r = scene([spawn("plate", "dinner_plate", on("counter")), spawn("other", "dinner_plate", on("counter")),
                           spawn("bread", "bread_slice", on("plate")), spawn("top", "cheddar_slice", on("bread")),
                           spawn("next", "bread_slice", on("counter"))])
        r.skill("approach", target=b["bread"])
        r.do("plate", target=b["next"], destination=b["plate"], on_top_of=b["top"])
        r.do("transfer", target=b["bread"], destination=b["other"])
        self.assertEqual([ent(env, b[v])["location"] for v in ("bread", "top", "next")],
                         [b["other"], b["bread"], b["top"]])


class FlatThings(unittest.TestCase):
    def put(self, type_name, grams, flat="dinner_plate", action="transfer", **args):
        """Move this much out of a bowl onto a flat thing that already holds pasta; (grams that lie there, spills)."""
        env, b, r = scene([dict(BOWL),
                           spawn("x", type_name, inside("bowl"), food={"qty_g": grams}, mass_kg=grams / 1000.0),
                           spawn("flat", flat, on("counter")), spawn("pasta", "cooked_pasta", on("flat")),
                           spawn("ladle", "ladle", on("counter2"))])
        r.skill("fetch", obj=b["ladle"])
        r.skill("approach", target=b["bowl"])
        r.do(action, target=b["bowl"], destination=b["flat"], **{k: b[v] for k, v in args.items()})
        return sum(food(env, f)["qty_g"] for f in M.dish_foods(env.world.s, b["flat"]) if f != b["pasta"]), \
            stat(env, "spills")

    def test_soup_runs_off_a_plate_and_a_board(self):
        for flat, most in (("dinner_plate", 400), ("cutting_board_wood", 700), ("kitchen_scale", 600)):
            left, spills = self.put("soup", 1500.0, flat)
            self.assertLess(left, most, flat)
            self.assertEqual(spills, 1, flat)
        left, spills = self.put("soup", 1500.0, action="plate", on_top_of="pasta")
        self.assertLess(left, 400)
        self.assertEqual(spills, 1)

    def test_gravy_a_helping_and_a_rimmed_sheet_hold(self):
        for args in (("soup", 200.0), ("stew", 500.0), ("mashed_potatoes", 400.0),
                     ("cake_batter", 1200.0, "baking_sheet")):
            left, spills = self.put(*args)
            self.assertGreater(left, 0.9 * args[1], args)
            self.assertEqual(spills, 0, args)
        self.assertEqual(self.put("soup", 200.0, action="plate", on_top_of="pasta")[1], 0)


class ShakenDrinks(unittest.TestCase):
    def test_a_shaken_can_sprays_unless_it_was_left_to_settle(self):
        for shake, wait, sprays in ((True, 0, True), (True, 600, False), (False, 0, False)):
            env, b, r = scene([spawn("can", "canned_soda", on("counter"))])
            r.skill("fetch", obj=b["can"])
            before = food(env, b["can"])["qty_g"]
            if shake and "shake" in ACTIONS:
                r.do("shake", target=b["can"], seconds=10)
            elif shake:                                 # only core and food loaded: what the hook on shake leaves
                env.world.mut(b["can"])["_shaken_s"] = env.world.s["time_s"]
            if wait:
                r.do("wait", seconds=wait)
            r.do("open", target=b["can"])
            self.assertEqual((food(env, b["can"])["qty_g"] < before, stat(env, "spills") > 0), (sprays, sprays),
                             (shake, wait))


if __name__ == "__main__":
    unittest.main()
