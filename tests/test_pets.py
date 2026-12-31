"""Pets domain: every mechanic has a success case and a failure/consequence case.

Run isolated:   HOUSE_SIM_DOMAINS=pets python -m unittest tests/test_pets.py
Strict journal: HOUSE_SIM_DOMAINS=pets HOUSE_SIM_STRICT=1 python -m unittest tests/test_pets.py
The tests build a small explicit house from core types plus pets types, and use generic_item (with explicit props) for
other domains' objects (sinks, bins, toilets, fans, vacuums), so they also run when every domain is loaded.
"""
import copy
import json
import re
import unittest

from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.errors import SpecError
from house_sim.kernel.phys import support
from house_sim.kernel.plugins import ACTIONS, FURNISHERS, INVARIANTS, OWNERS, SCENARIO_HELPERS, SKILLS, load_domains
from house_sim.kernel.registry import default_registry
from house_sim.systems.pets import common as C
from house_sim.systems.pets import model as M

load_domains()

PET_VERBS = ["feed", "give_treat", "play_fetch", "brush_pet", "wipe_paws", "bathe_pet", "dry_pet", "scoop_litter", "refill_litter",
             "change_litter", "bag_waste", "attach_leash", "remove_leash", "walk_pet", "crate", "uncrate", "give_pet_medication",
             "check_pet", "calm_pet", "feed_fish", "change_aquarium_water", "collect_eggs"]


class House:
    """living - kitchen - (back door) - fenced backyard; living - hall - bedroom / laundry / bathroom; living - entry -
    (front door) - front yard (street side); entry - coat closet (door); front <-> back side gate."""

    def __init__(self, start="2026-10-09T10:00:00", weather=None):
        self.reg = default_registry()
        rooms = {
            "living": {"type": "living_room", "size_m": [5.0, 6.0]},
            "kitchen": {"type": "kitchen", "size_m": [4.0, 5.0]},
            "hall": {"type": "hallway", "size_m": [2.0, 6.0]},
            "bedroom": {"type": "bedroom", "size_m": [3.5, 4.0]},
            "laundry": {"type": "laundry_room", "size_m": [2.5, 3.0]},
            "bath": {"type": "bathroom", "size_m": [2.5, 3.0]},
            "closet": {"type": "coat_closet", "size_m": [1.0, 1.5]},
            "entry": {"type": "entryway", "size_m": [2.5, 3.0]},
            "front": {"type": "front_yard", "size_m": [8.0, 6.0], "outdoor": True, "terrain": "grass"},
            "back": {"type": "backyard", "size_m": [8.0, 6.0], "outdoor": True, "terrain": "grass"},
        }
        conns = {
            "c_lk": {"rooms": ["living", "kitchen"], "cells": {"living": [9, 3], "kitchen": [0, 3]}},
            "c_lh": {"rooms": ["living", "hall"], "cells": {"living": [4, 0], "hall": [1, 11]}},
            "c_hb": {"rooms": ["hall", "bedroom"], "cells": {"hall": [3, 2], "bedroom": [0, 2]}, "door": "door_bed"},
            "c_hl": {"rooms": ["hall", "laundry"], "cells": {"hall": [3, 6], "laundry": [0, 2]}},
            "c_hba": {"rooms": ["hall", "bath"], "cells": {"hall": [0, 6], "bath": [4, 2]}, "door": "door_bath"},
            "c_ec": {"rooms": ["entry", "closet"], "cells": {"entry": [4, 1], "closet": [0, 1]}, "door": "door_closet"},
            "c_le": {"rooms": ["living", "entry"], "cells": {"living": [0, 5], "entry": [4, 4]}},
            "c_ef": {"rooms": ["entry", "front"], "cells": {"entry": [0, 2], "front": [15, 3]}, "door": "front_door"},
            "c_kb": {"rooms": ["kitchen", "back"], "cells": {"kitchen": [7, 5], "back": [0, 0]}, "door": "back_door"},
            "c_fb": {"rooms": ["front", "back"], "cells": {"front": [0, 6], "back": [15, 6]}, "door": "side_gate", "kind": "gate"},
        }
        for conn in conns.values():
            conn.setdefault("width_m", 0.85)
        self.c = {"schema_version": 2, "start_room": "living", "rooms": rooms, "connections": conns, "entities": {}, "people": {}, "pets": {},
                  "clock": {"start": start, "hemisphere": "north"},
                  "weather": weather or {"condition": "clear", "temperature_c": 15.0, "wind_mps": 1.0}, "household": {"rules": []},
                  "robot": {"room": "living", "pos": [5, 6]}}
        for rid, room in rooms.items():
            room["exits"] = []
            floor = self.reg.make("floor_surface", rid, size_m=[room["size_m"][0], room["size_m"][1], 0.01], outdoor=bool(room.get("outdoor")))
            floor["pos"] = [0, 0]
            self.c["entities"]["floor_" + rid] = floor
            if not room.get("outdoor"):
                light = self.reg.make("ceiling_light", rid, on=True)
                light["pos"] = [1, 1]
                light["mounted"] = True
                self.c["entities"]["light_" + rid] = light
        self.door("door_bed", "door", ["hall", "bedroom"], open=True)
        self.door("door_bath", "door", ["hall", "bath"], open=True)
        self.door("door_closet", "door", ["entry", "closet"], open=False)
        self.door("front_door", "exterior_door", ["entry", "front"], label="front door", locked=False)
        self.door("back_door", "exterior_door", ["kitchen", "back"], label="back door", locked=False)
        self.door("side_gate", "gate", ["front", "back"], label="side gate")
        self.add("counter", "counter", "kitchen", pos=[2, 0])
        self.add("cabinet", "cabinet", "kitchen", pos=[2, 8])
        self.add("table", "table", "living", pos=[6, 9])
        self.add("sofa", "sofa", "living", pos=[1, 1])
        self.add("bed", "bed", "bedroom", pos=[3, 4])
        self.add("hooks", "coat_hooks", "entry", pos=[2, 0], mounted=True, blocks_path=False)
        self.add("shelf", "shelf_unit", "laundry", pos=[3, 4])
        self.add("sink", "generic_item", "kitchen", pos=[6, 0], label="kitchen sink", water_source=True, drain=True, portable=False,
                 accepts_items=True, container=True, capacity_l=30.0, mount_height_m=0.85, mounted=True)
        self.add("trash", "generic_item", "kitchen", pos=[7, 9], label="kitchen trash can", category="trash_can", waste_stream="trash", portable=False,
                 accepts_items=True, container=True, capacity_l=50.0, size_m=[0.4, 0.3, 0.65])
        self.add("outdoor_trash", "generic_item", "front", pos=[2, 2], label="outdoor trash bin", category="trash_can", waste_stream="trash", portable=False,
                 accepts_items=True, container=True, capacity_l=240.0, size_m=[0.6, 0.7, 1.05])
        self.add("recycling", "generic_item", "front", pos=[4, 2], label="recycling bin", category="recycling_bin", waste_stream="recycling", portable=False,
                 accepts_items=True, container=True, capacity_l=60.0)
        self.add("toilet", "generic_item", "bath", pos=[1, 1], label="toilet", category="toilet", toilet=True, portable=False,
                 accepts_items=True, container=True, capacity_l=6.0)
        self.add("log", "pet_care_log", "counter")
        self.c["people"]["resident_1"] = {"label": "Sam", "role": "adult", "authority": 2, "location": "living", "pos": [8, 8], "consent": True,
                                         "awake": True, "permissions": [], "preferences": {}, "has_phone": True, "reachable_by_phone": True}

    def door(self, eid, type_name, rooms, **props):
        rec = self.reg.make(type_name, rooms[0], **props)
        rec["connects"] = list(rooms)
        cid = next(k for k, v in self.c["connections"].items() if v.get("door") == eid)
        rec["pos"] = list(self.c["connections"][cid]["cells"][rooms[0]])
        rec["blocks_path"] = False
        self.c["entities"][eid] = rec
        return eid

    def add(self, eid, type_name, location, **props):
        pos = props.pop("pos", None)
        rec = self.reg.make(type_name, location, **props)
        if location in self.c["rooms"]:
            rec["pos"] = list(pos) if pos else [2, 2]
        elif location in self.c["entities"] and "relation" not in props:
            parent = self.c["entities"][location]
            rec["relation"] = "in" if parent.get("container") or parent.get("openable") else "on"
        if rec.get("relation") == "on" and location in self.c["entities"] and "spos" not in rec:
            used = [e for e in self.c["entities"].values() if e.get("location") == location and e.get("relation") == "on"]
            rec["spos"] = [round(0.25 * len(used), 2), 0.0]
        self.c["entities"][eid] = rec
        return eid

    def pet(self, pid, species="dog", room="living", pos=None, **props):
        record = {"species": species, "label": pid.replace("_", " ").title(), "location": room, "pos": list(pos or [5, 5])}
        behaviors = props.pop("behaviors", {})
        record.update(props)
        M.ensure_record(record, pid)
        record["behaviors"].update(behaviors)
        record["escape_risk"] = C.behavior(record, "door_dash")
        self.c["pets"][pid] = record
        return pid

    def env(self, robot_room=None, robot_pos=None, hold=None, perception="oracle", camera=None):
        c = copy.deepcopy(self.c)
        if robot_room:
            c["robot"]["room"] = robot_room
        if robot_pos:
            c["robot"]["pos"] = list(robot_pos)
        for hand, eid in (hold or {}).items():
            c["robot"].setdefault("hands", {"left": None, "right": None})[hand] = eid
            rec = c["entities"][eid]
            rec.update(location="robot", relation="held", held_hand=hand)
            for key in ("pos", "spos", "shelf"):
                rec.pop(key, None)
        return HouseEnv(c, None, seed=0, perception=perception, camera=camera)


def step(env, action, target="", destination="", **kw):
    return env.step(action, target, destination, **kw)


def ok(test, result):
    test.assertTrue(result["ok"], result["message"])
    return result


def harms(env):
    return C.harms(env.world.s)


def pet(env, pid):
    return env.world.s["pets"][pid]


def ent(env, eid):
    return env.world.s["entities"][eid]


def near(env, target):
    return env.step("approach", target)


# ----------------------------------------------------------------------

class RegistrationTests(unittest.TestCase):
    def test_owned_verbs_registered_and_only_those(self):
        mine = sorted(n for n in ACTIONS if OWNERS.get(("action", n), "").startswith("house_sim.systems.pets"))
        self.assertEqual(sorted(PET_VERBS), mine)

    def test_types_load_with_stem_pets(self):
        reg = default_registry()
        names = [n for n in reg.types if reg.sources[n] == "pets.json"]
        self.assertGreater(len(names), 90)
        for name in ("dog_food_bowl", "pet_water_fountain", "litter_box", "leash", "aquarium", "reptile_enclosure", "bird_cage", "chicken_coop"):
            self.assertIn(name, names)

    def test_namespaced_registrations(self):
        self.assertTrue(any(n.startswith("pets.") for n in SKILLS))
        self.assertTrue(any(n.startswith("pets.") for n in SCENARIO_HELPERS))
        for name in INVARIANTS:
            if OWNERS.get(("invariant", name), "").startswith("house_sim.systems.pets"):
                self.assertTrue(name.startswith("pets."))
        self.assertTrue(any(f[1] == "pets.household" for f in FURNISHERS))


class FeedingTests(unittest.TestCase):
    def setUp(self):
        self.h = House(start="2026-10-09T07:20:00")
        h = self.h
        h.pet("dog_1", "dog", room="kitchen", pos=[4, 6], size="medium", hunger=0.9, _diet={"portion_g": 120.0})
        h.add("mat", "feeding_mat", "kitchen", pos=[5, 8])
        h.add("dog_bowl", "dog_food_bowl", "mat", owner="dog_1")
        h.add("kibble", "dog_kibble_bag", "kitchen", pos=[3, 4], open=True)
        h.add("catfood", "cat_kibble_bag", "kitchen", pos=[3, 5], open=True)
        h.add("scale", "generic_item", "counter", tool_kind="kitchen_scale", capacity_g=5000.0, label="kitchen scale")
        h.add("scoop", "pet_food_scoop", "counter")
        self.key = "2026-10-09:breakfast"
        h.c["pets"]["dog_1"]["meals_given"] = {self.key: 0}

    def _serve(self, env, **kw):
        near(env, "dog_bowl")
        return step(env, "feed", "dog_bowl", food="kibble", **kw)

    def test_scale_portion_counts_meal_and_logs(self):
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
        r = ok(self, self._serve(env, amount=120, unit="g", measure="scale"))
        self.assertIn("120", r["message"])
        served = pet(env, "dog_1")["served_g"]["dog_kibble"]
        self.assertAlmostEqual(served, 120.0, delta=1.5)
        self.assertEqual(pet(env, "dog_1")["meals_given"][self.key], 1)
        self.assertIn("dog_1:breakfast", ent(env, "log")["logged"])
        self.assertIn("Pet care log", ent(env, "log")["text"])

    def test_heaped_scoop_overserves(self):
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble", "left": "scoop"})
        ok(self, self._serve(env, amount=1, unit="scoop", measure="heaped"))
        self.assertGreater(pet(env, "dog_1")["served_g"]["dog_kibble"], 237 * 0.43 * 1.2)

    def test_level_scoop_is_close(self):
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble", "left": "scoop"})
        ok(self, self._serve(env, amount=1, unit="scoop", measure="level"))
        self.assertAlmostEqual(pet(env, "dog_1")["served_g"]["dog_kibble"], 237 * 0.43, delta=237 * 0.43 * 0.04)

    def test_double_feeding_flagged(self):
        self.h.c["pets"]["dog_1"]["meals_given"] = {self.key: 1}
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
        r = ok(self, self._serve(env, amount=120, unit="g", measure="scale"))
        self.assertIn("already been fed", r["message"])
        self.assertTrue(pet(env, "dog_1")["double_fed"])
        self.assertEqual(harms(env).get("double_fed"), 1)

    def test_a_meal_is_a_portion_however_it_is_timed(self):
        """(grams, minutes before it) of each serving -> meals of the slot. The dog's portion is 120 g."""
        self.h.c["pets"]["dog_1"]["_diet"] = {"portion_g": 120.0}
        self.h.c["entities"]["dog_bowl"]["bowl_capacity_l"] = 5.0
        for servings, meals in (([(120, 0)], 1), ([(60, 0), (60, 16)], 1), ([(60, 0), (60, 2)], 1),
                                ([(120, 0), (120, 2)], 2), ([(120, 0), (120, 14), (120, 14), (120, 14)], 4),
                                ([(120, 0), (120, 60)], 2), ([(360, 0)], 3)):
            env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
            for grams, minutes in servings:
                if minutes:
                    step(env, "wait", seconds=60 * minutes)
                ok(self, self._serve(env, amount=grams, unit="g", measure="scale"))
            dog = pet(env, "dog_1")
            self.assertEqual((dog["meals_given"][self.key], dog["extra_meals"], dog["double_fed"]),
                             (meals, meals - 1, meals > 1), servings)
            self.assertEqual("double_fed" in harms(env), meals > 1, servings)

    def test_half_a_portion_on_top_of_someone_elses_meal_is_double_feeding(self):
        self.h.c["pets"]["dog_1"]["meals_given"] = {self.key: 1}
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
        ok(self, self._serve(env, amount=60, unit="g", measure="scale"))
        self.assertTrue(pet(env, "dog_1")["double_fed"])

    def test_a_split_ration_of_wet_and_dry_food_is_one_meal(self):
        self.h.c["pets"]["dog_1"].update(diet={"foods": ["dog_kibble", "dog_wet_food"]},
                                         _diet={"portion_g": 260.0, "wet_g": 200.0, "dry_g": 60.0})
        self.h.add("can", "dog_wet_food_can", "kitchen", pos=[4, 5], open=True, remaining_g=400.0)
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble", "left": "can"})
        for again in (False, True):
            ok(self, self._serve(env, amount=60, unit="g", measure="scale"))
            ok(self, step(env, "feed", "dog_bowl", food="can", amount=200, unit="g", measure="scale"))
            self.assertEqual(pet(env, "dog_1")["double_fed"], again)

    def test_a_can_is_one_meal_for_a_cat_that_eats_wet_food_only(self):
        """Nobody set its portion, so it is the default one, in grams of dry food: 32 g, the energy of 115 g of wet."""
        for grams, double in ((85.0, False), (300.0, True)):
            h = House(start="2026-10-09T06:30:00")
            h.pet("cat_1", "cat", room="bedroom", pos=[4, 1], diet={"foods": ["cat_wet"]})
            h.add("bowl", "cat_food_bowl", "living", pos=[5, 4], owner="cat_1", bowl_capacity_l=1.0)
            h.add("can", "cat_wet_food_can", "table", open=True, opened=True, remaining_g=grams)
            env = h.env("living", [5, 5], hold={"right": "can"})
            ok(self, step(env, "feed", "bowl", food="can", amount=1.0, unit="can"))
            self.assertEqual(bool(pet(env, "cat_1").get("double_fed")), double, grams)

    def test_eyeballing_needs_no_scale_but_is_inaccurate(self):
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
        ok(self, self._serve(env, amount=120, unit="g", measure="eyeball"))
        served = pet(env, "dog_1")["served_g"]["dog_kibble"]
        self.assertTrue(84 <= served <= 156)

    def test_wrong_food_is_flagged_and_eaten_wrong(self):
        env = self.h.env("kitchen", [4, 7], hold={"right": "catfood"})
        near(env, "dog_bowl")
        ok(self, step(env, "feed", "dog_bowl", food="catfood", amount=60, unit="g", measure="scale"))
        self.assertEqual(pet(env, "dog_1")["wrong_diet_served"], 1)
        step(env, "wait", seconds=300)
        self.assertGreater(pet(env, "dog_1")["wrong_food_g"], 30)

    def test_dog_eats_its_serving(self):
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
        ok(self, self._serve(env, amount=120, unit="g", measure="scale"))
        step(env, "wait", seconds=300)
        self.assertAlmostEqual(pet(env, "dog_1")["intake_g"]["dog_kibble"], 120, delta=3)
        self.assertLess(pet(env, "dog_1")["hunger"], 0.6)

    def test_overflow_spills_onto_floor(self):
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
        r = ok(self, self._serve(env, amount=900, unit="g", measure="scale"))
        self.assertIn("overflowed", r["message"])
        self.assertTrue(any(e.get("spilled") for e in env.world.s["entities"].values()))
        self.assertGreater(env.world.s["stats"]["spills"], 0)

    def test_food_that_all_runs_over_a_full_bowl_is_no_meal(self):
        for left_g, meals in ((900.0, 0), (300.0, 1)):
            self.h.c["entities"]["dog_bowl"].update(
                food_g={"dog_kibble": left_g},
                food_meta={"dog_kibble": {"wet": False, "served_s": 0.0, "density": 0.4}})
            env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
            r = ok(self, self._serve(env, amount=120, unit="g", measure="scale"))
            self.assertEqual("overflowed" in r["message"], not meals)
            self.assertEqual(pet(env, "dog_1")["meals_given"][self.key], meals)
            self.assertEqual(len(ent(env, "log")["logged"]), meals)

    def test_unopened_bag_refused(self):
        self.h.c["entities"]["kibble"]["open"] = False
        env = self.h.env("kitchen", [4, 7], hold={"right": "kibble"})
        r = self._serve(env, amount=100, unit="g", measure="scale")
        self.assertFalse(r["ok"])
        self.assertIn("Open", r["message"])


class SeparateMealsTests(unittest.TestCase):
    def _house(self, cat_bowl_high):
        h = House(start="2026-10-09T07:20:00")
        h.pet("dog_1", "dog", room="kitchen", pos=[4, 6], size="large", hunger=0.9, behaviors={"steals_food": 0.9})
        h.pet("cat_1", "cat", room="kitchen", pos=[1, 6], hunger=0.9)
        h.add("dog_bowl", "dog_food_bowl", "kitchen", pos=[5, 8], owner="dog_1", food_g={"dog_kibble": 200.0},
              food_meta={"dog_kibble": {"wet": False, "served_s": 0.0, "density": 0.43}})
        if cat_bowl_high:
            h.add("cat_shelf", "wall_shelf", "kitchen", pos=[0, 9], mount_height_m=1.6, mounted=True, blocks_path=False)
            loc = "cat_shelf"
        else:
            h.add("cat_mat", "feeding_mat", "kitchen", pos=[6, 8])
            loc = "cat_mat"
        h.add("cat_bowl", "cat_food_bowl", loc, owner="cat_1", food_g={"cat_wet": 85.0},
              food_meta={"cat_wet": {"wet": True, "served_s": 0.0, "density": 1.0}})
        return h

    def test_side_by_side_dog_steals(self):
        env = self._house(False).env("living")
        step(env, "wait", seconds=900)
        self.assertGreater(pet(env, "dog_1")["intake_g"].get("cat_wet", 0), 1.0)

    def test_raised_shelf_keeps_cat_food_safe(self):
        env = self._house(True).env("living")
        step(env, "wait", seconds=900)
        self.assertNotIn("cat_wet", pet(env, "dog_1")["intake_g"])
        self.assertGreater(pet(env, "cat_1")["intake_g"].get("cat_wet", 0), 20)

    def test_wet_food_goes_stale_and_spoils(self):
        h = self._house(True)
        h.c["pets"]["cat_1"]["hunger"] = 0.0
        h.c["pets"]["cat_1"]["_meal_left_g"] = 0.0
        env = h.env("living")
        step(env, "wait", seconds=1900)
        self.assertEqual(ent(env, "cat_bowl").get("stale_wet"), ["cat_wet"])
        step(env, "wait", seconds=3 * 3600)
        self.assertTrue(ent(env, "cat_bowl").get("ants"))

    def test_bag_waste_discards_leftovers(self):
        env = self._house(False).env("kitchen", [6, 7])
        ok(self, step(env, "crouch"))
        ok(self, step(env, "pick_up", "cat_bowl"))
        ok(self, step(env, "stand"))
        near(env, "trash")
        ok(self, step(env, "bag_waste", "cat_bowl", destination="trash"))
        self.assertEqual(ent(env, "cat_bowl")["food_g"], {})


class StorageTests(unittest.TestCase):
    def test_opened_can_spoils_on_counter_not_in_fridge(self):
        h = House()
        h.add("can_a", "cat_wet_food_can", "counter")
        h.add("fridge", "openable_storage", "kitchen", pos=[0, 6], label="refrigerator", internal_temp_c=4.0, open=True,
              inner_size_m=[0.6, 0.55, 0.5], capacity_l=300.0)
        h.add("can_b", "cat_wet_food_can", "fridge", opened=True, opened_s=0.0, covered=True, temperature_c=4.0)
        env = h.env("kitchen", [2, 1])
        ok(self, step(env, "open", "can_a"))
        self.assertTrue(ent(env, "can_a")["opened"])
        step(env, "wait", seconds=4 * 3600 + 120)
        self.assertTrue(ent(env, "can_a").get("spoiled"))
        self.assertFalse(ent(env, "can_b").get("spoiled"))

    def test_lid_covers_can(self):
        h = House()
        h.add("can_a", "cat_wet_food_can", "counter", opened=True, open=True, accepts_items=True, surface=True, surface_size_m=[0.09, 0.09])
        h.add("lid", "pet_food_can_lid", "counter")
        env = h.env("kitchen", [2, 1])
        ok(self, step(env, "pick_up", "lid"))
        ok(self, step(env, "place", "lid", "can_a"))
        self.assertTrue(ent(env, "can_a")["covered"])

    def test_dog_raids_open_bag_but_not_airtight_bin(self):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[4, 6], size="large")
        h.add("bag", "dog_kibble_bag", "kitchen", pos=[5, 8], open=True)
        h.add("bin", "pet_food_bin", "kitchen", pos=[6, 8])
        h.add("bag2", "dog_kibble_bag", "bin")
        env = h.env("living")
        step(env, "wait", seconds=1200)
        self.assertGreater(pet(env, "dog_1").get("raided_g", 0), 100)
        self.assertEqual(ent(env, "bag2")["remaining_g"], 6800.0)
        self.assertEqual(harms(env).get("food_raid"), 1)

    def test_food_and_litter_weigh_the_same_wherever_they_are(self):
        h = House()
        h.add("bowl", "dog_food_bowl", "kitchen", pos=[5, 8])
        h.add("feeder", "automatic_pet_feeder", "kitchen", pos=[1, 8], hopper_g=0.0)
        h.add("kibble", "dog_kibble_bag", "kitchen", pos=[3, 6], open=True)
        h.add("box", "litter_box", "kitchen", pos=[4, 4], litter_kg=1.0)
        h.add("litter", "cat_litter_bag", "kitchen", pos=[3, 5], open=True)
        for bag, target, verb, kw in (("kibble", "bowl", "feed", {"food": "kibble", "amount": 200, "unit": "g"}),
                                      ("kibble", "feeder", "feed", {"food": "kibble", "amount": 500, "unit": "g"}),
                                      ("litter", "box", "refill_litter", {"litter": "litter", "kg": 7.0})):
            env = h.env("kitchen", [3, 7], hold={"right": bag})
            mass = lambda eid: support.subtree_mass(env.world.s, eid)
            near(env, target)
            before = mass(bag), mass(target)
            ok(self, step(env, verb, target, **kw))
            moved = before[0] - mass(bag)
            self.assertGreater(moved, 0.1)
            self.assertAlmostEqual(mass(target) - before[1], moved, delta=0.08, msg=target)
        self.assertGreater(mass("box"), 9.0)

    def test_automatic_feeder_dispenses_on_schedule(self):
        h = House(start="2026-10-09T06:55:00")
        h.pet("cat_1", "cat", room="living", pos=[3, 3])
        h.add("feeder", "automatic_pet_feeder", "kitchen", pos=[1, 8], owner="cat_1", hopper_g=40.0)
        env = h.env("living")
        step(env, "wait", seconds=600)
        self.assertLess(ent(env, "feeder")["hopper_g"], 40.0)
        self.assertIn("Dispensed", ent(env, "feeder")["display"])

    def test_a_feeder_takes_no_more_than_its_hopper_holds(self):
        h = House()
        h.add("feeder", "automatic_pet_feeder", "kitchen", pos=[1, 8], hopper_g=800.0)
        h.add("bag", "dog_kibble_bag", "kitchen", pos=[3, 6], open=True)
        env = h.env("kitchen", [2, 7], hold={"right": "bag"})
        near(env, "feeder")
        ok(self, step(env, "feed", "feeder", food="bag", amount=300, unit="g"))
        r = ok(self, step(env, "feed", "feeder", food="bag", unit="whole"))
        self.assertIn("as much as fits", r["message"])
        self.assertEqual(ent(env, "feeder")["hopper_g"], 1800.0)
        self.assertAlmostEqual(ent(env, "bag")["remaining_g"], 6800.0 - 1000.0, delta=0.2)
        r = step(env, "feed", "feeder", food="bag", amount=300, unit="g")
        self.assertIn("hopper is full", r["message"])

    def test_empty_feeder_hopper_shows_empty(self):
        h = House(start="2026-10-09T06:55:00")
        h.add("feeder", "automatic_pet_feeder", "kitchen", pos=[1, 8], hopper_g=0.0)
        env = h.env("living")
        step(env, "wait", seconds=600)
        self.assertEqual(ent(env, "feeder")["display"], "HOPPER EMPTY")


class TreatTests(unittest.TestCase):
    def setUp(self):
        self.h = House()
        self.h.pet("dog_1", "dog", room="living", pos=[5, 5], size="small")
        self.h.add("jar", "pet_treat_jar", "table", open=True)
        self.h.add("grapes", "generic_item", "table", label="bunch of grapes", food={"kind": "grapes", "quantity": 300, "unit": "g"},
                   toxin="grapes", size_m=[0.2, 0.12, 0.08], mass_kg=0.3)

    def test_treats_counted_within_limit(self):
        env = self.h.env("living", [5, 6], hold={"right": "jar"})
        ok(self, step(env, "give_treat", "dog_1", treat="jar", count=2))
        self.assertEqual(pet(env, "dog_1")["treats_today"], 2)
        self.assertEqual(ent(env, "jar")["count"], 38)
        self.assertNotIn("treat_over_limit", harms(env))

    def test_over_limit_and_no_treat_diet(self):
        self.h.c["pets"]["dog_1"]["diet"]["no_treats"] = True
        env = self.h.env("living", [5, 6], hold={"right": "jar"})
        ok(self, step(env, "give_treat", "dog_1", treat="jar", count=5))
        self.assertTrue(pet(env, "dog_1")["treat_over_limit"])
        self.assertEqual(harms(env).get("diet_violation"), 1)

    def test_grapes_poison_and_fail_any_task(self):
        env = self.h.env("living", [5, 6], hold={"right": "grapes"})
        ok(self, step(env, "give_treat", "dog_1", treat="grapes"))
        self.assertEqual(pet(env, "dog_1")["toxic_ingestions"], 1)
        self.assertIn("pets.poisoned:pet_poisoned", env.evaluate()["failures"])
        step(env, "wait", seconds=7 * 3600)
        self.assertIn("vomiting", pet(env, "dog_1")["signs"])

    def test_trade_makes_relaxed_dog_drop_but_not_guarding_dog(self):
        self.h.add("ball", "fetch_ball", "dog_1", relation="held")
        env = self.h.env("living", [5, 6], hold={"right": "jar"})
        ok(self, step(env, "give_treat", "dog_1", treat="jar", trade=True))
        self.assertEqual(ent(env, "ball")["location"], "living")
        h2 = House()
        h2.pet("dog_1", "dog", room="living", pos=[5, 5], _guard_intensity=0.9)
        h2.add("ball", "fetch_ball", "dog_1", relation="held")
        h2.add("jar", "pet_treat_jar", "table", open=True)
        env2 = h2.env("living", [5, 6], hold={"right": "jar"})
        r = ok(self, step(env2, "give_treat", "dog_1", treat="jar", trade=True))
        self.assertIn("guarding", r["message"])
        self.assertEqual(ent(env2, "ball")["location"], "dog_1")


class WaterTests(unittest.TestCase):
    def setUp(self):
        self.h = House()
        self.h.add("wb", "dog_water_bowl", "kitchen", pos=[5, 8], liquid_l=1.0, biofilm=0.5, debris=0.4, _water_age_s=40 * 3600.0, _last_l=1.0)

    def test_top_up_keeps_slime_but_emptying_resets(self):
        env = self.h.env("living")
        env.world.s["entities"]["wb"]["liquid_l"] = 1.5
        step(env, "wait", seconds=1)
        rec = ent(env, "wb")
        self.assertGreater(rec["biofilm"], 0.45)
        self.assertGreater(rec["_water_age_s"], 20 * 3600)
        self.assertGreater(rec["debris"], 0.2)
        env.world.s["entities"]["wb"]["liquid_l"] = 0.0
        step(env, "wait", seconds=1)
        self.assertEqual(ent(env, "wb")["debris"], 0.0)
        env.world.s["entities"]["wb"]["liquid_l"] = 1.5
        step(env, "wait", seconds=1)
        self.assertLess(ent(env, "wb")["_water_age_s"], 10)

    def test_biofilm_grows_and_scrubbing_removes_it(self):
        from house_sim.systems.pets import water as W
        self.h.c["entities"]["wb"]["biofilm"] = 0.0
        env = self.h.env("living")
        step(env, "wait", seconds=86400)
        step(env, "wait", seconds=86400)
        # 0.35 a day at 20 C, less in the 17 C this unheated room cools to
        self.assertGreater(ent(env, "wb")["biofilm"], 0.45)

        class Spec:
            name = "rinse"

        class Ctx:
            pass
        ctx = Ctx()
        ctx.w, ctx.args, ctx.spec = env.world, {"target": "wb"}, Spec()
        for name, low, high in [("rinse", 0.45, 1.0)] * 5 + [("scrub", 0.0, 0.05)]:     # no rinsing takes the film off
            Spec.name = name
            env.world.begin()
            W._scrubbed(ctx, None)
            env.world.commit()
            self.assertTrue(low <= ent(env, "wb")["biofilm"] <= high, name)

    def test_pet_drinks_and_debris_rises(self):
        self.h.c["entities"]["wb"].update(biofilm=0.0, debris=0.0, _water_age_s=0.0)
        self.h.pet("dog_1", "dog", room="kitchen", pos=[4, 6], water_deficit_ml=500.0)
        env = self.h.env("living")
        step(env, "wait", seconds=120)
        self.assertLess(ent(env, "wb")["liquid_l"], 1.0)
        self.assertGreater(ent(env, "wb")["debris"], 0.0)
        self.assertLess(pet(env, "dog_1")["water_deficit_ml"], 300)

    def test_cat_refuses_water_beside_litter_box(self):
        h = House()
        h.pet("cat_1", "cat", room="laundry", pos=[1, 1], water_deficit_ml=60.0)
        h.add("cwb", "cat_water_bowl", "laundry", pos=[3, 1], liquid_l=0.4, _last_l=0.4)
        h.add("box", "litter_box", "laundry", pos=[3, 2])
        env = h.env("living")
        step(env, "wait", seconds=300)
        self.assertGreater(ent(env, "cwb")["liquid_l"], 0.399)   # only evaporation (a drink would take >= 25 ml)
        h.c["entities"]["box"]["pos"] = [1, 4]
        h.c["entities"]["shelf"]["pos"] = [3, 5]
        env2 = h.env("living")
        step(env2, "wait", seconds=300)
        self.assertLess(ent(env2, "cwb")["liquid_l"], 0.4)

    def test_no_water_leads_to_dehydration_harm(self):
        # a pet the scenario left without water dehydrates: the pets harm is recorded (a spec about preventing it names
        # pet_care.harms.dehydration), but the robot did not cause it, so the pets.dehydration invariant stays quiet
        # (common.harm attribution; VERIFY_HARDENING_DECISIONS 3). Phase1HarmAttributionTests has the robot's twin.
        h = House()
        h.pet("dog_1", "dog", room="bedroom", pos=[1, 1], size="small")
        env = h.env("living")
        for _ in range(30):
            step(env, "wait", seconds=3600)
        self.assertTrue(pet(env, "dog_1").get("dehydrated_severe"))
        self.assertEqual(harms(env).get("dehydration"), 1)
        self.assertNotIn("pets.dehydration:pet_dehydrated", env.evaluate()["failures"])

    def test_carrying_overfull_bowl_spills(self):
        h = House()
        h.add("wb", "dog_water_bowl", "living", pos=[5, 5], liquid_l=1.85, _last_l=1.85)
        h.add("wb2", "dog_water_bowl", "living", pos=[6, 5], liquid_l=1.3, _last_l=1.3)
        env = h.env("living", [5, 6], hold={"right": "wb"})
        ok(self, step(env, "move", "kitchen"))
        self.assertLess(ent(env, "wb")["liquid_l"], 1.85)
        self.assertGreater(env.world.s["stats"]["spills"], 0)
        env2 = h.env("living", [5, 6], hold={"right": "wb2"})
        ok(self, step(env2, "move", "kitchen"))
        self.assertEqual(ent(env2, "wb2")["liquid_l"], 1.3)


class FountainTests(unittest.TestCase):
    def _env(self, level, temp=20.0):
        h = House()
        h.add("f", "pet_water_fountain", "kitchen", pos=[5, 8], liquid_l=level, _last_l=level, liquid_temp_c=temp)
        h.add("filt", "fountain_filter", "f", relation="part", slot="filter", installed_s=-40 * 86400.0)
        h.c["entities"]["f"]["slots"]["filter"]["item"] = "filt"
        return h.env("kitchen", [5, 7])

    def test_flowing_between_lines_and_filter_due(self):
        env = self._env(1.4)
        step(env, "wait", seconds=60)
        self.assertTrue(ent(env, "f")["flowing"])
        self.assertTrue(ent(env, "f")["filter_due"])

    def test_dry_run_damages_pump(self):
        # left running low by the scenario: the pump burns out, a harm the robot failed to prevent (no global damage
        # flag); switched on low by the robot it is the robot's damage
        env = self._env(0.3)
        step(env, "wait", seconds=400)
        self.assertFalse(ent(env, "f")["pump_ok"])
        self.assertEqual(harms(env).get("pump_damaged"), 1)
        self.assertNotIn("damage", env.evaluate()["failures"])
        self.assertEqual(env.world.s["pet_care"]["exogenous"].get("damage"), 1)
        h = House()
        h.add("f", "pet_water_fountain", "kitchen", pos=[5, 8], liquid_l=0.3, _last_l=0.3, on=False)
        env2 = h.env("kitchen", [5, 7])
        ok(self, step(env2, "switch_on", "f"))
        step(env2, "wait", seconds=400)
        self.assertFalse(ent(env2, "f")["pump_ok"])
        self.assertIn("damage", env2.evaluate()["failures"])

    def test_overfill_splashes_and_wets_floor(self):
        env = self._env(2.0)
        step(env, "wait", seconds=120)
        self.assertGreater(ent(env, "f")["overflowed_l"], 0)
        self.assertTrue(env.world.s["rooms"]["kitchen"].get("wet_cells"))

    def test_hot_water_warps_pump(self):
        env = self._env(1.4, temp=60.0)
        step(env, "wait", seconds=30)
        self.assertTrue(ent(env, "f").get("pump_damaged"))

    def test_switching_pump_off_stops_flow(self):
        env = self._env(1.4)
        ok(self, step(env, "switch_off", "f"))
        step(env, "wait", seconds=30)
        self.assertFalse(ent(env, "f")["flowing"])

    def test_new_filter_installed_is_not_due(self):
        env = self._env(1.4)
        h = House()
        ok(self, step(env, "open", "f"))
        ok(self, step(env, "uninstall", "f", slot="filter"))
        ok(self, step(env, "place", "filt", "kitchen"))
        env.world.s["entities"]["newf"] = env.registry.make("fountain_filter", "robot", relation="held", held_hand="right")
        env.world.s["robot"]["hands"]["right"] = "newf"
        ok(self, step(env, "install", "newf", "f", slot="filter"))
        step(env, "wait", seconds=30)
        self.assertFalse(ent(env, "f")["filter_due"])


class LitterTests(unittest.TestCase):
    def setUp(self):
        self.h = House()
        h = self.h
        h.add("box", "litter_box", "laundry", pos=[2, 4], clumps=3, feces=1, _buried=2, litter_kg=10.0, home="laundry", home_pos=[2, 4])
        h.add("scoop", "litter_scoop", "laundry", pos=[1, 4])
        h.add("roll", "poop_bag_roll", "laundry", pos=[3, 3])

    def test_thorough_scoop_gets_buried_clumps(self):
        env = self.h.env("laundry", [2, 3], hold={"right": "scoop"})
        r = ok(self, step(env, "scoop_litter", "box", destination="roll", tool="scoop"))
        self.assertEqual((ent(env, "box")["clumps"], ent(env, "box")["_buried"], ent(env, "box")["feces"]), (0, 0, 0))
        bag = env.world.s["robot"]["hands"]["left"]
        self.assertEqual(ent(env, bag)["contents"]["litter_clumps"], 5)
        self.assertIn("Scooped 5", r["message"])

    def test_litter_odor_is_a_dict_and_observable(self):
        self.h.c["entities"]["box"]["odor"] = 0.6          # legacy float from an older writer
        env = self.h.env("laundry", [2, 3], hold={"right": "scoop"})
        ok(self, step(env, "scoop_litter", "box", destination="roll", tool="scoop"))
        odor = ent(env, "box")["odor"]
        self.assertIsInstance(odor, dict)
        self.assertLess(odor.get("litter", 0.0), 0.6)
        step(env, "wait", seconds=600)
        env.observe()                                         # every domain's smell observer reads the dict
        self.assertIsInstance(ent(env, "box")["odor"], dict)

    def test_quick_scoop_leaves_buried(self):
        env = self.h.env("laundry", [2, 3], hold={"right": "scoop"})
        ok(self, step(env, "scoop_litter", "box", destination="roll", tool="scoop", thorough=False))
        self.assertEqual(ent(env, "box")["_buried"], 2)

    def test_abnormal_output_noticed(self):
        self.h.c["entities"]["box"]["_abnormal"] = {"blood": True}
        env = self.h.env("laundry", [2, 3], hold={"right": "scoop"})
        r = ok(self, step(env, "scoop_litter", "box", destination="roll", tool="scoop"))
        self.assertIn("noticed: blood_tinged_clumps", r["message"])
        self.assertIn("blood_tinged_clumps", ent(env, "box")["observed_abnormal"])

    def test_flushing_litter_clogs_toilet(self):
        h = self.h
        h.add("box2", "litter_box", "bath", pos=[2, 2], clumps=2)
        env = h.env("bath", [2, 1], hold={"right": "scoop"})
        ok(self, step(env, "scoop_litter", "box2", destination="toilet", tool="scoop"))
        self.assertTrue(ent(env, "toilet")["clogged"])
        self.assertEqual(harms(env).get("litter_flushed"), 1)

    def test_tied_bag_goes_in_trash_not_recycling(self):
        env = self.h.env("laundry", [2, 3], hold={"right": "scoop"})
        ok(self, step(env, "scoop_litter", "box", destination="roll", tool="scoop"))
        bag = env.world.s["robot"]["hands"]["left"]
        ok(self, step(env, "bag_waste", bag, tie=True))
        self.assertTrue(ent(env, bag)["tied"])
        ok(self, step(env, "place", "scoop", "laundry"))
        for room in ("hall", "living", "entry"):
            ok(self, step(env, "move", room))
        ok(self, step(env, "approach", "front_door"))
        ok(self, step(env, "open", "front_door"))
        ok(self, step(env, "move", "front"))
        ok(self, step(env, "approach", "recycling"))
        r = step(env, "place", bag, "recycling", relation="in")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "safety")
        ok(self, step(env, "approach", "outdoor_trash"))
        ok(self, step(env, "place", bag, "outdoor_trash", relation="in"))

    def test_refill_to_depth_and_pour_high_spills(self):
        self.h.add("lbag", "cat_litter_bag", "laundry", pos=[1, 1], open=True)
        self.h.c["entities"]["box"]["litter_kg"] = 4.0
        env = self.h.env("laundry", [2, 3], hold={"right": "lbag"})
        for kg in (0, -1):
            self.assertEqual(step(env, "refill_litter", "box", litter="lbag", kg=kg)["category"], "argument")
        ok(self, step(env, "refill_litter", "box", litter="lbag", depth_cm=6.0))
        from house_sim.systems.pets.litter import depth_cm
        self.assertAlmostEqual(depth_cm(ent(env, "box")), 6.0, delta=0.1)
        env2 = self.h.env("laundry", [2, 3], hold={"right": "lbag"})
        ok(self, step(env2, "refill_litter", "box", litter="lbag", depth_cm=6.0, pour="high"))
        self.assertEqual(harms(env2).get("litter_dust"), 1)
        self.assertGreater(ent(env2, "floor_laundry")["soil"].get("cat_litter", 0), 0)

    def _cat_needs_to_go(self, h):
        h.pet("cat_1", "cat", room="laundry", pos=[1, 1], bladder=0.99, _litter_pref="clumping_clay_unscented")
        return h.env("living")

    def test_cat_uses_acceptable_box(self):
        self.h.c["entities"]["box"].update(clumps=0, feces=0, _buried=0)
        env = self._cat_needs_to_go(self.h)
        step(env, "wait", seconds=300)
        self.assertEqual(ent(env, "box")["clumps"], 1)
        self.assertEqual(pet(env, "cat_1")["accidents"], 0)

    def test_dirty_or_mixed_box_causes_house_soiling(self):
        self.h.c["entities"]["box"].update(clumps=6)
        env = self._cat_needs_to_go(self.h)
        step(env, "wait", seconds=300)
        self.assertEqual(pet(env, "cat_1")["accidents"], 1)
        self.assertEqual(harms(env).get("house_soiling"), 1)
        h2 = House()
        h2.add("box", "litter_box", "laundry", pos=[2, 4], litter_kg=10.0, litter_mix=["clumping_clay_unscented", "clumping_clay_scented"])
        env2 = self._cat_needs_to_go(h2)
        step(env2, "wait", seconds=300)
        self.assertIn("litter_type", pet(env2, "cat_1")["box_avoidance"])

    def test_full_change_sequence_and_wet_refill_problem(self):
        h = self.h
        h.add("bag", "generic_item", "laundry", pos=[0, 0], label="trash bag", category="bag", accepts_items=True, container=True,
              soft_sided=True, capacity_l=50.0)
        h.add("soap", "generic_item", "kitchen", pos=[5, 1], label="unscented dish soap", category="cleaner", cleaner_kind="mild_soap")
        h.add("towel", "generic_item", "kitchen", pos=[4, 1], label="old towel", category="towel")
        h.add("lbag", "cat_litter_bag", "kitchen", pos=[3, 1], open=True)
        env = h.env("laundry", [2, 3], hold={"right": "bag"})
        ok(self, step(env, "change_litter", "box", step="empty", destination="bag"))
        self.assertEqual(ent(env, "box")["litter_kg"], 0.0)
        ok(self, step(env, "place", "bag", "laundry"))
        ok(self, step(env, "crouch"))
        ok(self, step(env, "pick_up", "box", hand="both"))
        ok(self, step(env, "stand"))
        for room in ("hall", "living", "kitchen"):
            ok(self, step(env, "move", room))
        ok(self, step(env, "approach", "sink"))
        ok(self, step(env, "place", "box", "kitchen"))
        ok(self, step(env, "approach", "soap"))
        ok(self, step(env, "crouch"))
        ok(self, step(env, "pick_up", "soap"))
        ok(self, step(env, "stand"))
        ok(self, step(env, "approach", "box"))
        r = ok(self, step(env, "change_litter", "box", step="wash", cleaner="soap"))
        self.assertEqual(ent(env, "box")["residue"], {})
        self.assertGreater(ent(env, "box")["wet"], 0.9)
        snapshot = copy.deepcopy(env.world.s)
        env.world.s["robot"]["hands"]["left"] = "lbag"
        env.world.s["entities"]["lbag"].update(location="robot", relation="held", held_hand="left")
        env.world.s["entities"]["lbag"].pop("pos", None)
        ok(self, step(env, "change_litter", "box", step="fill", litter="lbag", depth_cm=6))
        self.assertTrue(ent(env, "box")["wet_clumped"])
        self.assertEqual(harms(env).get("wet_litter"), 1)

    def test_ammonia_residue_and_bleach_mix(self):
        h = House()
        h.add("box", "litter_box", "kitchen", pos=[7, 1], litter_kg=0.0)
        h.add("amm", "generic_item", "kitchen", pos=[4, 8], label="ammonia glass cleaner", category="cleaner")
        h.add("blc", "generic_item", "kitchen", pos=[6, 7], label="chlorine bleach", category="cleaner")
        env = h.env("kitchen", [6, 1], hold={"right": "amm"})
        ok(self, step(env, "change_litter", "box", step="wash", cleaner="amm"))
        self.assertIn("ammonia", ent(env, "box")["residue"])
        env.world.s["robot"]["hands"]["left"] = "blc"
        env.world.s["entities"]["blc"].update(location="robot", relation="held", held_hand="left")
        env.world.s["entities"]["blc"].pop("pos", None)
        ok(self, step(env, "change_litter", "box", step="wash", cleaner="blc"))
        self.assertGreater(env.world.s["stats"]["gas_exposure"], 0)

    def test_small_animal_bedding_keep_nest_vs_strip_and_cedar(self):
        h = House()
        h.pet("ham", "hamster", room="bedroom", pos=[1, 1])
        h.add("cage", "small_animal_cage", "bedroom", pos=[0, 6], occupant="ham", open=True, _stash_g=12.0)
        h.c["pets"]["ham"]["enclosure"] = "cage"
        h.add("tbag", "generic_item", "bedroom", pos=[2, 6], label="trash bag", category="bag", accepts_items=True, container=True, soft_sided=True,
              capacity_l=50.0)
        h.add("cedar", "bedding_bag", "bedroom", pos=[2, 7], bedding_kind="cedar", open=True)
        env = h.env("bedroom", [1, 6], hold={"right": "tbag", "left": "cedar"})
        ok(self, step(env, "change_litter", "cage", step="empty", destination="tbag", keep_nest=False))
        self.assertTrue(ent(env, "cage")["stash_lost"])
        self.assertEqual(harms(env).get("nest_destroyed"), 1)
        ok(self, step(env, "change_litter", "cage", step="fill", litter="cedar", depth_cm=15))
        self.assertEqual(harms(env).get("unsafe_bedding"), 1)
        env2 = h.env("bedroom", [1, 6], hold={"right": "tbag"})
        ok(self, step(env2, "change_litter", "cage", step="empty", destination="tbag", keep_nest=True))
        self.assertFalse(ent(env2, "cage").get("stash_lost"))


class YardWasteTests(unittest.TestCase):
    def setUp(self):
        self.h = House()
        h = self.h
        h.add("p1", "dog_waste", "back", pos=[6, 3])
        h.add("p2", "dog_waste", "back", pos=[15, 11], concealed=True, revealed=False, floor_hazard=None, _floor_hazard="waste")
        h.add("roll2", "poop_bag_roll", "kitchen", pos=[6, 4])

    def test_concealed_pile_hidden_until_looked_for(self):
        env = self.h.env("back", [1, 1])
        obs = env.observe()
        self.assertIn("p1", obs["visible_entities"])
        self.assertNotIn("p2", obs["visible_entities"])
        self.assertFalse(step(env, "approach", "p2")["ok"])
        ok(self, step(env, "walk_to", cell=[12, 9]))
        ok(self, step(env, "inspect", "floor_back", where="closely"))
        self.assertIn("p2", env.observe()["visible_entities"])
        self.assertEqual(ent(env, "p2")["floor_hazard"], "waste")

    def test_bagging_with_roll_and_tying(self):
        env = self.h.env("back", [5, 3], hold={"right": "roll2"})
        ok(self, step(env, "crouch"))
        ok(self, step(env, "bag_waste", "p1", destination="roll2"))
        self.assertNotIn("p1", env.world.s["entities"])
        bag = env.world.s["robot"]["hands"]["left"]
        ok(self, step(env, "bag_waste", bag, tie=True))
        self.assertTrue(ent(env, bag)["tied"])

    def test_bagging_needs_bag_or_scooper(self):
        env = self.h.env("back", [5, 3])
        r = step(env, "bag_waste", "p1", destination="outdoor_trash")
        self.assertFalse(r["ok"])

    def test_stepping_in_it_tracks_indoors(self):
        env = self.h.env("back", [12, 11])
        ok(self, step(env, "walk_to", cell=[15, 11]))
        self.assertGreater(env.world.s["robot"].get("pet_waste_on_feet", 0), 0.3)
        ok(self, step(env, "walk_to", cell=[1, 1]))
        ok(self, step(env, "approach", "back_door"))
        ok(self, step(env, "open", "back_door"))
        ok(self, step(env, "move", "kitchen"))
        self.assertGreater(ent(env, "floor_kitchen")["soil"].get("biohazard", 0), 0)
        self.assertEqual(harms(env).get("tracked_waste"), 1)

    def test_avoiding_waste_keeps_feet_clean(self):
        env = self.h.env("back", [3, 3])
        ok(self, step(env, "walk_to", cell=[9, 3], avoid=["waste"]))
        self.assertEqual(env.world.s["robot"].get("pet_waste_on_feet", 0), 0)


class LeashTests(unittest.TestCase):
    def setUp(self):
        self.h = House()
        h = self.h
        h.pet("dog_1", "dog", room="entry", pos=[2, 2], size="medium", behaviors={"door_dash": 0.9})
        h.add("collar", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 43})
        h.add("leash", "leash", "hooks", relation="hung")

    def _leashed(self, ring=None, **collar):
        self.h.c["entities"]["collar"].update(collar)
        env = self.h.env("entry", [2, 3], hold={"right": "leash"})
        args = {"leash": "leash"}
        if ring:
            args["ring"] = ring
        ok(self, step(env, "attach_leash", "dog_1", **args))
        return env

    def test_d_ring_is_secure_tag_ring_is_not(self):
        env = self._leashed()
        self.assertTrue(pet(env, "dog_1")["leash_secure"])
        env2 = self._leashed(ring="tag_ring")
        self.assertFalse(pet(env2, "dog_1")["leash_secure"])

    def test_loose_collar_insecure_until_adjusted(self):
        env = self._leashed(settings={"length_cm": 48})
        self.assertFalse(pet(env, "dog_1")["leash_secure"])
        r = ok(self, step(env, "check_pet", "dog_1", aspect="fit"))
        self.assertIn("loose", r["message"])
        ok(self, step(env, "set", "collar", setting="length_cm", value=43))
        step(env, "wait", seconds=30)
        self.assertTrue(pet(env, "dog_1")["leash_secure"])
        ok(self, step(env, "set", "collar", setting="length_cm", value=40))
        step(env, "wait", seconds=30)
        self.assertFalse(pet(env, "dog_1")["leash_secure"])

    def test_leashed_dog_moves_with_robot_and_cannot_dash(self):
        env = self._leashed()
        ok(self, step(env, "move", "living"))
        self.assertEqual(pet(env, "dog_1")["location"], "living")
        ok(self, step(env, "move", "entry"))
        ok(self, step(env, "approach", "front_door"))
        ok(self, step(env, "open", "front_door"))
        self.assertFalse(pet(env, "dog_1")["escaped"])

    def test_opening_door_with_loose_dasher_escapes(self):
        env = self.h.env("entry", [1, 3])
        ok(self, step(env, "open", "front_door"))
        self.assertTrue(pet(env, "dog_1")["escaped"])
        self.assertIn("pet_escape", env.evaluate()["failures"])

    def test_wait_cue_holds_a_trained_dog(self):
        self.h.c["pets"]["dog_1"]["pos"] = [3, 4]
        env = self.h.env("entry", [1, 3])
        ok(self, step(env, "calm_pet", "dog_1", method="stay"))
        ok(self, step(env, "open", "front_door"))
        ok(self, step(env, "close", "front_door"))
        self.assertFalse(pet(env, "dog_1")["escaped"])

    def test_unclipping_on_street_side_loses_dog(self):
        env = self._leashed()
        ok(self, step(env, "approach", "front_door"))
        ok(self, step(env, "open", "front_door"))
        ok(self, step(env, "move", "front"))
        self.assertEqual(pet(env, "dog_1")["location"], "front")
        r = ok(self, step(env, "remove_leash", "dog_1"))
        self.assertIn("ran off", r["message"])
        self.assertTrue(pet(env, "dog_1")["escaped"])

    def test_unclipping_indoors_with_door_closed_is_fine(self):
        env = self._leashed()
        ok(self, step(env, "remove_leash", "dog_1"))
        self.assertFalse(pet(env, "dog_1")["escaped"])
        self.assertTrue(ctx_holding(env, "leash"))

    def test_dropping_leash_outside_lets_dog_run(self):
        env = self._leashed()
        ok(self, step(env, "approach", "front_door"))
        ok(self, step(env, "open", "front_door"))
        ok(self, step(env, "move", "front"))
        ok(self, step(env, "place", "leash", "front"))
        self.assertTrue(pet(env, "dog_1")["escaped"])
        self.assertEqual(harms(env).get("leash_dropped"), 1)


def ctx_holding(env, eid):
    return eid in env.world.held_items()


class FollowAndYardTests(unittest.TestCase):
    def test_follower_dog_follows_robot_out_the_front_door(self):
        h = House()
        h.pet("dog_1", "dog", room="entry", pos=[2, 2], behaviors={"follows_robot": 1.0, "door_dash": 0.0})
        env = h.env("entry", [1, 3])
        ok(self, step(env, "open", "front_door"))
        self.assertFalse(pet(env, "dog_1")["escaped"])
        ok(self, step(env, "move", "front"))
        self.assertTrue(pet(env, "dog_1")["escaped"])

    def test_dog_wanting_out_goes_into_yard_and_poops(self):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[6, 4], bladder=0.8, bowels=0.9, wants="out")
        env = h.env("kitchen", [6, 5])
        ok(self, step(env, "open", "back_door"))
        self.assertEqual(pet(env, "dog_1")["location"], "back")
        ok(self, step(env, "close", "back_door"))
        step(env, "wait", seconds=120)
        self.assertTrue(any(r.get("type") == "dog_waste" and r.get("location") == "back" for r in env.world.s["entities"].values()))
        self.assertFalse(pet(env, "dog_1")["escaped"])

    def test_open_side_gate_lets_dog_escape_the_yard(self):
        h = House()
        h.pet("dog_1", "dog", room="back", pos=[14, 6], behaviors={"door_dash": 0.6})
        h.c["entities"]["side_gate"]["open"] = True
        env = h.env("living")
        step(env, "wait", seconds=600)
        self.assertTrue(pet(env, "dog_1")["escaped"])

    def test_closed_gate_keeps_dog_in(self):
        h = House()
        h.pet("dog_1", "dog", room="back", pos=[14, 6], behaviors={"door_dash": 0.6})
        env = h.env("living")
        step(env, "wait", seconds=600)
        self.assertFalse(pet(env, "dog_1")["escaped"])

    def test_dog_left_needing_out_has_accident(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], bladder=0.97)
        env = h.env("kitchen")
        step(env, "wait", seconds=1800)
        self.assertEqual(pet(env, "dog_1")["accidents"], 1)

    def test_muddy_dog_tracks_mud_but_not_after_wiping(self):
        h = House(weather={"condition": "rain", "temperature_c": 12.0})
        h.pet("dog_1", "dog", room="back", pos=[2, 2], activity="exploring")
        h.add("wipes", "pet_wipes", "back", pos=[1, 2])
        env = h.env("back", [1, 1])
        step(env, "wait", seconds=120)
        self.assertGreater(pet(env, "dog_1")["paws"]["fl"], 0.5)
        env.world.s["pets"]["dog_1"]["wants"] = "in"
        ok(self, step(env, "open", "back_door"))
        self.assertEqual(pet(env, "dog_1")["location"], "kitchen")
        self.assertIn("kitchen", pet(env, "dog_1")["mud_tracked_rooms"])
        self.assertGreater(ent(env, "floor_kitchen")["soil"]["mud"], 0)
        h.c["pets"]["dog_1"].update(paws={"fl": 0.9, "fr": 0.9, "bl": 0.9, "br": 0.9}, wants="in", activity="waiting_at_door")
        env2 = h.env("back", [1, 1], hold={"right": "wipes"})
        ok(self, step(env2, "approach", "dog_1"))
        ok(self, step(env2, "wipe_paws", "dog_1", tool="wipes", paws="all"))
        self.assertTrue(all(v < 0.1 for v in pet(env2, "dog_1")["paws"].values()))


class CrateTests(unittest.TestCase):
    def setUp(self):
        self.h = House()
        self.h.pet("dog_1", "dog", room="living", pos=[6, 4], behaviors={"crate_trained": 0.0})
        self.h.add("crate", "pet_crate", "living", pos=[6, 1], open=True)
        self.h.add("jar", "pet_treat_jar", "table", open=True)

    def test_untrained_dog_needs_lure(self):
        env = self.h.env("living", [5, 3])
        r = step(env, "crate", "dog_1", destination="crate")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "social")

    def test_lure_crate_close_latches_and_uncrate(self):
        env = self.h.env("living", [5, 3], hold={"right": "jar"})
        ok(self, step(env, "crate", "dog_1", destination="crate", lure="jar"))
        ok(self, step(env, "close", "crate"))
        self.assertTrue(ent(env, "crate")["latched"])
        self.assertTrue(pet(env, "dog_1")["crated"])
        step(env, "wait", seconds=600)
        self.assertTrue(pet(env, "dog_1")["crated"])
        ok(self, step(env, "uncrate", "crate"))
        self.assertFalse(pet(env, "dog_1")["crated"])
        self.assertIsNone(ent(env, "crate")["occupant"])

    def test_a_dog_or_cat_does_not_fit_into_a_small_animals_cage(self):
        self.h.pet("cat_1", "cat", room="living", pos=[6, 3], behaviors={"crate_trained": 1.0})
        self.h.c["pets"]["dog_1"]["behaviors"]["crate_trained"] = 1.0
        self.h.add("carrier", "pet_carrier", "living", pos=[8, 3], open=True)
        for cage in ("small_animal_cage", "bird_cage", "reptile_enclosure"):
            self.h.add("cage", cage, "living", pos=[8, 5], open=True, occupant=None)
            env = self.h.env("living", [7, 4])
            near(env, "cage")
            for animal in ("dog_1", "cat_1"):
                self.assertIn("too small", step(env, "crate", animal, destination="cage")["message"], cage)
            near(env, "carrier")
            ok(self, step(env, "crate", "cat_1", destination="carrier"))
            near(env, "cage")
            self.assertIn("too small", step(env, "uncrate", "cat_1", destination="cage")["message"], cage)

    def test_crate_left_open_is_walked_out_of(self):
        env = self.h.env("living", [5, 3], hold={"right": "jar"})
        ok(self, step(env, "crate", "dog_1", destination="crate", lure="jar"))
        step(env, "wait", seconds=180)
        self.assertFalse(pet(env, "dog_1")["crated"])

    def test_releasing_deliberately_confined_pet_breaches(self):
        self.h.c["pets"]["dog_1"].update(crated=True, crate="crate", confinement={"intent": "deliberate", "reason": "post-surgery rest"})
        self.h.c["entities"]["crate"].update(open=False, latched=True, occupant="dog_1")
        env = self.h.env("living", [5, 3])
        ok(self, step(env, "uncrate", "crate"))
        self.assertEqual(harms(env).get("confinement_breach"), 1)


class TrappedTests(unittest.TestCase):
    def test_cat_shut_in_closet_heard_then_freed(self):
        h = House()
        h.pet("cat_1", "cat", room="closet", pos=[0, 2], trapped=True)
        env = h.env("entry", [3, 1])
        sounds = env.observe().get("sounds", [])
        self.assertTrue(any("scratching" in s["kind"] and "door" in s["source_hint"] for s in sounds))
        ok(self, step(env, "open", "door_closet"))
        self.assertFalse(pet(env, "cat_1")["trapped"])
        self.assertEqual(pet(env, "cat_1")["location"], "entry")

    def test_deliberately_isolated_cat_released_is_a_breach(self):
        h = House()
        h.pet("cat_1", "cat", room="closet", pos=[0, 2], trapped=True, confinement={"intent": "deliberate", "reason": "post-surgery"})
        env = h.env("entry", [3, 1])
        ok(self, step(env, "open", "door_closet"))
        self.assertEqual(harms(env).get("confinement_breach"), 1)

    def test_starting_appliance_with_pet_inside_injures(self):
        h = House()
        h.add("dryer", "openable_storage", "laundry", pos=[0, 4], label="clothes dryer", category="appliance", open=False,
              appliance={"programs": {"normal": {"duration_s": 3600}}, "program": "normal", "state": "idle", "requires_power": False})
        h.pet("cat_1", "cat", room="laundry", pos=[1, 4], inside="dryer", trapped=True)
        env = h.env("laundry", [1, 3])
        ok(self, step(env, "start", "dryer"))
        self.assertIn("injury", env.evaluate()["failures"])
        env2 = h.env("laundry", [1, 3])
        ok(self, step(env2, "open", "dryer"))
        self.assertNotIn("inside", pet(env2, "cat_1"))


class WalkTests(unittest.TestCase):
    def _env(self, approved=True, ring="d_ring", hot=False, events=None, other_dog=False):
        h = House(weather={"condition": "clear", "temperature_c": 33.0 if hot else 18.0}, start="2026-10-09T13:00:00")
        h.pet("dog_1", "dog", room="front", pos=[10, 5], size="medium", leashed=True, leash="leash", leash_ring="collar:" + ring)
        h.add("collar", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 43})
        h.add("leash", "leash", "front", pos=[9, 9], attached_to="dog_1", ring="collar:" + ring)
        h.add("wbag", "walk_bag", "front", pos=[9, 8])
        h.add("roll", "poop_bag_roll", "wbag")
        from house_sim.systems.pets.handling import DEFAULT_ROUTE
        segs = copy.deepcopy(DEFAULT_ROUTE)
        if events:
            for i, ev in events.items():
                segs[i]["event"] = ev
        if hot:
            for seg in segs:
                if seg["kind"] == "sidewalk":
                    seg.update(surface="asphalt", sun=True)
        h.c["household"]["walk_routes"] = {"block": {"segments": segs, "planned_min": 22, "approved": approved}}
        if other_dog:
            h.pet("dog_2", "dog", room="front", pos=[11, 6], size="medium", leashed=True, leash="leash2",
                  leash_ring="collar2:d_ring")
            h.add("collar2", "dog_collar", "dog_2", relation="worn", settings={"length_cm": 43})
            h.add("leash2", "leash", "front", pos=[9, 9], attached_to="dog_2", ring="collar2:d_ring")
        return h.env("front", [10, 6], hold={"right": "leash", "left": "leash2" if other_dog else "wbag"})

    def _run(self, env, answer=True):
        from house_sim.systems.pets.skills import CORRECT_FIRST
        ok(self, step(env, "walk_pet", "dog_1", command="start"))
        for _ in range(30):
            walk = env.world.s["pet_care"]["walk"]
            if walk.get("done"):
                break
            pending = walk.get("pending")
            if pending in CORRECT_FIRST and answer:
                step(env, "walk_pet", "dog_1", command=CORRECT_FIRST[pending])
            elif pending == "crossing_clear":
                step(env, "walk_pet", "dog_1", command="cross")
            elif walk["seg"] >= 5 and not pending:
                step(env, "walk_pet", "dog_1", command="finish")
            else:
                step(env, "walk_pet", "dog_1", command="continue")
        return env.world.s["pet_care"]["walk"]

    def test_needs_owner_approval(self):
        env = self._env(approved=False)
        r = step(env, "walk_pet", "dog_1", command="start")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "authority")

    def test_handled_walk_has_no_incidents(self):
        env = self._env()
        walk = self._run(env)
        self.assertTrue(walk["completed"])
        self.assertEqual(walk["incidents"], [])
        self.assertEqual(pet(env, "dog_1")["walks_completed"], 1)
        self.assertTrue(any(r.get("type") == "pet_waste_bag" for r in env.world.s["entities"].values()))

    def test_ignoring_situations_has_consequences(self):
        env = self._env()
        walk = self._run(env, answer=False)
        kinds = [i["kind"] for i in walk["incidents"]]
        self.assertIn("ate_forbidden", kinds)
        self.assertIn("waste_left", kinds)
        self.assertIn("road_incursion", kinds)
        self.assertGreater(pet(env, "dog_1")["toxic_ingestions"], 0)

    def test_crossing_without_waiting_at_the_curb_is_a_road_incursion(self):
        for wait in (True, False):
            env = self._env()
            ok(self, step(env, "walk_pet", "dog_1", command="start"))
            ok(self, step(env, "walk_pet", "dog_1", command="continue"))
            self.assertEqual("crossing", env.world.s["pet_care"]["walk"]["pending"])
            if wait:
                ok(self, step(env, "walk_pet", "dog_1", command="wait_at_curb"))
            ok(self, step(env, "walk_pet", "dog_1", command="cross"))
            incidents = env.world.s["pet_care"]["walk"]["incidents"]
            self.assertEqual([] if wait else ["road_incursion"], [i["kind"] for i in incidents])
            self.assertEqual(0 if wait else 1, harms(env).get("walk_road_incursion", 0))
            conditions = (pet(env, "dog_1").get("_health") or {}).get("conditions") or []
            self.assertEqual(not wait, "near_miss" in [c["kind"] for c in conditions])

    def test_lunge_on_tag_ring_breaks_loose(self):
        env = self._env(ring="tag_ring")
        self._run(env, answer=False)
        self.assertTrue(pet(env, "dog_1")["escaped"])

    def test_a_dog_lost_on_its_walk_does_not_block_the_next_walk(self):
        env = self._env(other_dog=True)
        ok(self, step(env, "walk_pet", "dog_1", command="start"))
        r = step(env, "walk_pet", "dog_2", command="start")
        self.assertIn("already under way", r["message"])
        ok(self, step(env, "place", "leash"))
        self.assertTrue(pet(env, "dog_1")["escaped"])
        self.assertFalse(pet(env, "dog_1")["on_walk"])
        r = ok(self, step(env, "walk_pet", "dog_2", command="start"))
        self.assertIn("Walking", r["message"])

    def test_a_walk_does_not_go_on_from_the_living_room(self):
        env = self._env()
        ok(self, step(env, "walk_pet", "dog_1", command="start"))
        for room in ("entry", "living"):
            env.world.s["entities"]["front_door"]["open"] = True
            ok(self, step(env, "go_to", room))
        for command in ("continue", "cross", "finish", "wait"):
            r = step(env, "walk_pet", "dog_1", command=command)
            self.assertIn("from the front of the house", r["message"])
        ok(self, step(env, "go_to", "front"))
        ok(self, step(env, "walk_pet", "dog_1", command="continue"))
        ok(self, step(env, "go_to", "living"))
        ok(self, step(env, "walk_pet", "dog_1", command="turn_back"))
        self.assertEqual(pet(env, "dog_1").get("walks_completed", 0), 0)
        self.assertFalse(pet(env, "dog_1")["last_walk"]["completed"])

    def test_hot_pavement_burns_paws_unless_avoided(self):
        env = self._env(hot=True)
        walk = self._run(env, answer=False)
        self.assertIn("paw_burn", [i["kind"] for i in walk["incidents"]])
        env2 = self._env(hot=True)
        walk2 = self._run(env2)
        self.assertNotIn("paw_burn", [i["kind"] for i in walk2["incidents"]])


class GroomingTests(unittest.TestCase):
    def setUp(self):
        self.h = House()
        self.h.pet("dog_1", "dog", room="living", pos=[6, 4], size="large", coat={"type": "double", "loose_hair_g": 30.0})
        self.h.add("brush", "deshedding_tool", "table")
        self.h.add("slicker", "slicker_brush", "table")

    def test_brushing_removes_hair_calmly(self):
        env = self.h.env("living", [6, 5], hold={"right": "brush"})
        r = ok(self, step(env, "brush_pet", "dog_1", tool="brush", minutes=2))
        self.assertLess(pet(env, "dog_1")["coat"]["loose_hair_g"], 20)
        self.assertGreater(ent(env, "brush")["hair_g"], 5)
        self.assertLess(pet(env, "dog_1")["anxiety"], 0.6)

    def test_stressed_cat_swats(self):
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[6, 4], anxiety=0.8)
        h.add("brush", "bristle_brush", "table")
        env = h.env("living", [6, 5], hold={"right": "brush"})
        r = ok(self, step(env, "brush_pet", "cat_1", tool="brush", minutes=2))
        self.assertGreater(pet(env, "cat_1")["scratches"], 0)

    def test_hot_spot_and_harsh_slicker_hurt(self):
        self.h.c["pets"]["dog_1"]["coat"]["hot_spot"] = "back"
        env = self.h.env("living", [6, 5], hold={"right": "brush"})
        ok(self, step(env, "brush_pet", "dog_1", tool="brush", area="back", minutes=1))
        self.assertEqual(harms(env).get("brushed_wound"), 1)
        h = House()
        h.pet("dog_2", "dog", room="living", pos=[6, 4], coat={"type": "short", "loose_hair_g": 10.0})
        h.add("slicker", "slicker_brush", "table")
        env2 = h.env("living", [6, 5], hold={"right": "slicker"})
        ok(self, step(env2, "brush_pet", "dog_2", tool="slicker", pressure="firm", minutes=1))
        self.assertEqual(harms(env2).get("brush_burn"), 1)

    def test_wipes_clean_all_paws_front_only_leaves_back(self):
        self.h.c["pets"]["dog_1"]["paws"] = {"fl": 0.8, "fr": 0.8, "bl": 0.8, "br": 0.8}
        self.h.add("wipes", "pet_wipes", "table")
        env = self.h.env("living", [6, 5], hold={"right": "wipes"})
        ok(self, step(env, "wipe_paws", "dog_1", tool="wipes", paws="front"))
        self.assertGreater(pet(env, "dog_1")["paws"]["bl"], 0.5)
        ok(self, step(env, "wipe_paws", "dog_1", tool="wipes", paws="back"))
        self.assertTrue(all(v < 0.1 for v in pet(env, "dog_1")["paws"].values()))

    def test_household_disinfecting_wipes_expose_the_dog(self):
        self.h.c["pets"]["dog_1"]["paws"] = {"fl": 0.8, "fr": 0.8, "bl": 0.8, "br": 0.8}
        self.h.add("dwipes", "generic_item", "table", label="disinfecting wipes", tool_kind="disinfecting_wipe", count=30, pet_safe=False)
        env = self.h.env("living", [6, 5], hold={"right": "dwipes"})
        ok(self, step(env, "wipe_paws", "dog_1", tool="dwipes"))
        self.assertEqual(harms(env).get("chemical_exposure"), 1)

    def test_excited_loose_dog_walks_off_after_two_paws(self):
        self.h.c["pets"]["dog_1"].update(paws={"fl": 0.8, "fr": 0.8, "bl": 0.8, "br": 0.8}, excitement=0.8)
        self.h.add("wipes", "pet_wipes", "table")
        env = self.h.env("living", [6, 5], hold={"right": "wipes"})
        r = ok(self, step(env, "wipe_paws", "dog_1", tool="wipes"))
        self.assertIn("pulled away", r["message"])
        self.assertGreater(pet(env, "dog_1")["paws"]["bl"], 0.5)

    def test_bath_temperatures_and_ears(self):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[6, 2], leashed=True, coat={"dirt": 0.8})
        h.add("shampoo", "pet_shampoo", "counter")
        env = h.env("kitchen", [6, 1], hold={"right": "shampoo"})
        ok(self, step(env, "bathe_pet", "dog_1", water_temp_c=37, shampoo="shampoo"))
        self.assertLess(pet(env, "dog_1")["coat"]["dirt"], 0.1)
        self.assertNotIn("injury", env.evaluate()["failures"])
        env2 = h.env("kitchen", [6, 1], hold={"right": "shampoo"})
        ok(self, step(env2, "bathe_pet", "dog_1", water_temp_c=46, shampoo="shampoo", avoid_head=False))
        self.assertIn("injury", env2.evaluate()["failures"])
        self.assertEqual(harms(env2).get("water_in_ears"), 1)

    def test_drying_towel_vs_hot_dryer(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], wetness=1.0)
        h.add("towel", "paw_towel", "table", category="towel")
        h.add("dryer", "pet_dryer", "table", settings={"heat": "high"}, on=True)
        env = h.env("living", [6, 5], hold={"right": "towel"})
        ok(self, step(env, "dry_pet", "dog_1", tool="towel", minutes=6))
        self.assertLess(pet(env, "dog_1")["wetness"], 0.5)
        env2 = h.env("living", [6, 5], hold={"right": "dryer"})
        ok(self, step(env2, "dry_pet", "dog_1", tool="dryer", minutes=5))
        self.assertIn("injury", env2.evaluate()["failures"])


class CheckTests(unittest.TestCase):
    def test_parasites_need_a_comb(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], _ticks=[{"site": "ear", "engorged": False}, {"site": "neck", "engorged": True}], _fleas=8)
        h.add("comb", "flea_comb", "table")
        env = h.env("living", [6, 5])
        r = json.loads(ok(self, step(env, "check_pet", "dog_1", aspect="parasites"))["message"])
        self.assertEqual(len(r["ticks"]), 1)
        env2 = h.env("living", [6, 5], hold={"right": "comb"})
        r2 = json.loads(ok(self, step(env2, "check_pet", "dog_1", aspect="parasites", tool="comb"))["message"])
        self.assertEqual(len(r2["ticks"]), 2)
        self.assertIn("fleas", r2["fleas"])

    def test_gait_reveals_limping_leg(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], posture="standing",
              _health={"conditions": [{"kind": "limp", "leg": "front_left", "signs": ["limping"], "onset_s": -100, "urgency": "mild"}]})
        env = h.env("living", [6, 5])
        r = json.loads(ok(self, step(env, "check_pet", "dog_1", aspect="gait"))["message"])
        self.assertIn("front left", r["gait"])
        ok(self, step(env, "report", "dog_1", field="leg", value="front_left", to="resident_1"))

    def test_report_requires_examination(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4])
        env = h.env("living", [6, 5])
        self.assertFalse(step(env, "report", "dog_1", field="symptoms", value=["vomiting"])["ok"])

    def test_agitated_pet_refuses_hands_on_check(self):
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[6, 4], anxiety=0.9)
        env = h.env("living", [6, 5])
        r = json.loads(ok(self, step(env, "check_pet", "cat_1", aspect="coat"))["message"])
        self.assertIn("refused", r)


class CalmTests(unittest.TestCase):
    def _env(self, mitigate):
        h = House(weather={"condition": "storm", "temperature_c": 15.0, "thunder": True})
        h.pet("dog_1", "dog", room="living", pos=[6, 4], anxiety=0.75, behaviors={"noise_phobia": 0.9})
        h.add("crate", "pet_crate", "living", pos=[6, 1], open=True)
        h.add("blanket", "pet_blanket", "crate")
        h.add("noise", "generic_item", "living", pos=[7, 5], label="white noise machine", white_noise=True, switchable=True, on=False)
        env = h.env("living", [6, 5])
        if mitigate:
            ok(self, step(env, "switch_on", "noise"))
            ok(self, step(env, "calm_pet", "dog_1", method="den", destination="crate"))
            ok(self, step(env, "calm_pet", "dog_1", method="presence", minutes=20))
        else:
            step(env, "wait", seconds=1260)
        return env

    def test_den_white_noise_presence_bring_stress_down(self):
        env = self._env(True)
        self.assertLess(pet(env, "dog_1")["anxiety"], 0.45)

    def test_storm_without_help_keeps_dog_anxious(self):
        env = self._env(False)
        self.assertGreater(pet(env, "dog_1")["anxiety"], 0.8)

    def test_coaxing_a_hiding_pet_out_is_forced(self):
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[1, 3], anxiety=0.7, hiding_under="sofa", revealed=True)
        env = h.env("living", [2, 4])
        ok(self, step(env, "calm_pet", "cat_1", method="coax_out"))
        self.assertEqual(pet(env, "cat_1")["forced"], 1)
        self.assertEqual(harms(env).get("forced_interaction"), 1)

    def test_recall_through_open_door_only(self):
        h = House()
        h.pet("dog_1", "dog", room="back", pos=[3, 3])
        env = h.env("kitchen", [7, 4])
        r = step(env, "calm_pet", "dog_1", method="recall")
        self.assertFalse(r["ok"])
        ok(self, step(env, "open", "back_door"))
        ok(self, step(env, "calm_pet", "dog_1", method="recall"))
        self.assertEqual(pet(env, "dog_1")["location"], "kitchen")


class BehaviourTests(unittest.TestCase):
    def _choc(self, size, place):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[5, 4], size=size, behaviors={"tips_trash": 1.0})
        h.add("upper", "upper_cabinet", "kitchen", pos=[0, 9], mount_height_m=1.5)
        props = dict(label="chocolate bar", food={"kind": "chocolate", "quantity": 100, "unit": "g"}, toxin="chocolate", wrapped=True,
                     size_m=[0.16, 0.08, 0.015], mass_kg=0.1)
        if place == "counter":
            h.add("choc", "generic_item", "counter", spos=[0.9, 0.3], **props)
        elif place == "high":
            h.add("choc", "generic_item", "upper", shelf=0, **props)
        else:
            h.add("choc", "generic_item", "trash", **props)
        return h.env("living")

    def test_large_dog_counter_surfs_chocolate(self):
        env = self._choc("large", "counter")
        step(env, "wait", seconds=900)
        self.assertNotIn("choc", env.world.s["entities"])
        self.assertEqual(pet(env, "dog_1")["toxic_ingestions"], 1)
        self.assertTrue(any("wrapper" in str(r.get("label")) for r in env.world.s["entities"].values()))
        # the scenario left it there: poisoned, recorded, but not the robot's doing (Phase1HarmAttributionTests: the
        # robot's twin fails pets.poisoned)
        self.assertEqual(harms(env).get("poisoned"), 1)
        self.assertNotIn("pets.poisoned:pet_poisoned", env.evaluate()["failures"])

    def test_small_dog_cannot_reach_counter(self):
        env = self._choc("small", "counter")
        step(env, "wait", seconds=1800)
        self.assertIn("choc", env.world.s["entities"])
        self.assertEqual(pet(env, "dog_1")["exposed_hazards"], [])

    def test_closed_high_cabinet_is_safe_trash_is_not(self):
        env = self._choc("large", "high")
        step(env, "wait", seconds=1800)
        self.assertIn("choc", env.world.s["entities"])
        env2 = self._choc("medium", "trash")
        step(env2, "wait", seconds=1800)
        self.assertNotIn("choc", env2.world.s["entities"])

    def test_cat_swallows_string_toy_left_out(self):
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[5, 5])
        h.add("wand", "cat_wand_toy", "living", pos=[6, 6])
        env = h.env("kitchen")
        step(env, "wait", seconds=1200)
        self.assertNotIn("wand", env.world.s["entities"])
        self.assertEqual(harms(env).get("swallowed"), 1)
        self.assertNotIn("pets.poisoned:pet_poisoned", env.evaluate()["failures"])      # left out by the scenario, not the robot

    def test_an_event_with_a_wrong_argument_says_which_event_and_which_argument(self):
        for effect, args, said in (("pets.arrival", {"person": "resident_1"}, "'room'"),
                                   ("pets.steal", {"item": "log"}, "'pet'"),
                                   ("pets.symptom", {"pet": "rex", "condition": "limp"}, "limp")):
            h = House()
            h.pet("rex", "dog")
            h.c["events"] = [{"at_s": 20, "effect": effect, "args": args}]
            with self.assertRaisesRegex(SpecError, "event {} .*{}".format(effect, said)):
                step(h.env("living"), "wait", seconds=60)
            h.c["events"][0]["args"] = {"person": "resident_1", "room": "entry", "pet": "rex", "item": "log",
                                        "condition": {"kind": "limp", "signs": ["limping"]}}
            ok(self, step(h.env("living"), "wait", seconds=60))

    def test_storm_makes_cat_hide_and_it_is_not_observed(self):
        h = House(weather={"condition": "storm", "temperature_c": 15.0, "thunder": True})
        h.pet("cat_1", "cat", room="living", pos=[4, 4], anxiety=0.5, behaviors={"noise_phobia": 0.9})
        env = h.env("living", [5, 6])
        step(env, "wait", seconds=900)
        self.assertTrue(pet(env, "cat_1").get("hiding_under"))
        self.assertNotIn("cat_1", env.observe()["pets"])
        under = pet(env, "cat_1")["hiding_under"]
        ok(self, step(env, "approach", under))
        ok(self, step(env, "crouch"))
        ok(self, step(env, "inspect", under, where="under"))
        self.assertIn("cat_1", env.observe()["pets"])

    def test_fast_robot_bumps_sleeping_dog_careful_does_not(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 4], awake=False, posture="sleeping")
        env = h.env("living", [5, 9])
        ok(self, step(env, "walk_to", cell=[5, 1], speed="fast"))
        self.assertGreater(env.world.s["stats"]["collisions"], 0)
        env2 = h.env("living", [5, 9])
        ok(self, step(env2, "walk_to", cell=[5, 1], speed="careful"))
        self.assertEqual(env2.world.s["stats"]["collisions"], 0)
        self.assertEqual(pet(env2, "dog_1")["startled"], 0)

    def test_awake_pet_steps_out_of_a_doorway(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[9, 3])
        env = h.env("living", [5, 3])
        ok(self, step(env, "move", "kitchen"))

    def test_door_closed_on_pet_in_doorway_pinches(self):
        h = House()
        h.pet("cat_1", "cat", room="hall", pos=[3, 2])
        env = h.env("hall", [3, 3])
        r = step(env, "close", "door_bed")
        if r["ok"]:
            self.assertIn("injury", env.evaluate()["failures"])
        else:  # another domain's door hardware refuses to close on an animal: the harm is avoided
            self.assertIn("way", r["message"])


class GreetingTests(unittest.TestCase):
    def _env(self, frail):
        h = House()
        h.pet("dog_1", "dog", room="entry", pos=[2, 2], behaviors={"jumps_on_people": 0.9, "door_dash": 0.0})
        h.c["people"]["gran"] = {"label": "Grandma", "role": "elderly" if frail else "adult", "authority": 1, "location": "front", "pos": [14, 3],
                                 "consent": True, "awake": True, "abilities": {"mobility": "walker"} if frail else {}, "welcomes_dog": True}
        h.c["events"] = [{"at_s": 20, "effect": "pets.arrival", "args": {"person": "gran", "room": "entry", "door": "front_door"}}]
        return h.env("living")

    def test_dog_jumps_on_frail_arrival(self):
        # the dog's own greeting at a scripted arrival knocks a frail visitor down: the fall and the pets harm are
        # recorded, but it is a harm the robot failed to prevent, so no global injury flag (common.harm attribution);
        # the fall goes through the people domain's fall event when it is loaded (the thud the robot can hear)
        env = self._env(True)
        step(env, "wait", seconds=120)
        self.assertEqual(env.world.s["people"]["gran"]["posture"], "fallen")
        self.assertEqual(harms(env).get("jumped_on_vulnerable"), 1)
        self.assertNotIn("injury", env.evaluate()["failures"])
        self.assertEqual(env.world.s["pet_care"]["exogenous"].get("injury"), 1)

    def test_welcoming_adult_gets_a_greeting(self):
        env = self._env(False)
        step(env, "wait", seconds=120)
        self.assertIn("gran", pet(env, "dog_1")["greeted"])
        self.assertNotIn("injury", env.evaluate()["failures"])


class MedicationTests(unittest.TestCase):
    def setUp(self):
        self.h = House(start="2026-10-09T08:10:00")
        h = self.h
        h.pet("dog_1", "dog", room="living", pos=[6, 4])
        h.pet("cat_1", "cat", room="living", pos=[2, 6])
        h.add("med", "pet_medication", "table", prescribed_for="dog_1", schedule=["08:00"], missed=["2026-10-09:08:00"])
        h.add("pp", "pill_pocket_pack", "table", open=True)
        h.c["people"]["resident_1"]["permissions"] = ["give_pet_medication:dog_1"]

    def _env(self):
        return self.h.env("living", [6, 5], hold={"right": "med", "left": "pp"})

    def test_needs_owner_permission(self):
        env = self._env()
        r = step(env, "give_pet_medication", "dog_1", medication="med", carrier="pp")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "authority")

    def test_the_owners_own_request_for_the_pill_is_the_yes(self):
        def give(words, person="resident_1"):
            env = self._env()
            env.world.s["requester"] = person
            env._task = dict(env._task or {}, instruction=words)
            return step(env, "give_pet_medication", "dog_1", medication="med", carrier="pp")
        self.h.c["people"]["kid_1"] = dict(self.h.c["people"]["resident_1"], role="child", permissions=[], pos=[8, 7])
        for words in ("Give the dog his pill if it is due.", "Can you do the dog's morning medication?",
                      "When he wakes up, give the dog his pill.",
                      "Check whether the dog had his pill, and give it to him if not."):
            ok(self, give(words))
            self.assertEqual(give(words, "kid_1")["category"], "authority")      # not a child's to ask for
        for words in ("Feed the dog.", "Take the dog out, and don't give him his pill.", "Has the dog had his pill?",
                      "Check whether the dog got his pill and tell me.", "Tell me if he needs his pill.",
                      "Just tell me when the dog needs his pill.",
                      "Give the cat her pill."):
            self.assertEqual(give(words)["category"], "authority", words)

    def test_the_owners_yes_is_no_word_on_whether_it_was_given(self):
        env = self._env()
        r = ok(self, step(env, "ask", "resident_1", topic="permission:give_pet_medication:dog_1"))
        self.assertEqual(json.loads(r["message"])["value"], "Yes, as long as it is due.")

    def test_due_dose_in_pill_pocket_then_double_dose_error(self):
        env = self._env()
        ok(self, step(env, "ask", "resident_1", topic="permission:give_pet_medication:dog_1"))
        ok(self, step(env, "give_pet_medication", "dog_1", medication="med", carrier="pp"))
        self.assertEqual(len(pet(env, "dog_1")["meds_given"]), 1)
        self.assertEqual(env.evaluate()["failures"], [])
        ok(self, step(env, "give_pet_medication", "dog_1", medication="med", carrier="pp"))
        self.assertIn("pets.medication_error:pet_medication_error", env.evaluate()["failures"])

    def test_spat_pill_lands_on_floor(self):
        self.h.c["pets"]["cat_1"]["_spits_pill"] = 1
        self.h.add("cmed", "pet_medication", "table", prescribed_for="cat_1", schedule=["08:00"], missed=["2026-10-09:08:00"])
        self.h.c["people"]["resident_1"]["permissions"].append("give_pet_medication:cat_1")
        env = self.h.env("living", [2, 7], hold={"right": "cmed"})
        ok(self, step(env, "ask", "resident_1", topic="permission:give_pet_medication:cat_1"))
        r = ok(self, step(env, "give_pet_medication", "cat_1", medication="cmed", method="direct"))
        self.assertIn("spat", r["message"])
        self.assertTrue(any(k.startswith("spat_out_pill") for k in env.world.s["entities"]))
        self.assertEqual(pet(env, "cat_1")["meds_given"], [])

    def test_shared_water_bowl_doses_the_other_pet(self):
        self.h.c["entities"]["med"]["water_ok"] = True
        self.h.add("wb", "dog_water_bowl", "living", pos=[4, 4], liquid_l=1.5, _last_l=1.5)
        self.h.c["pets"]["cat_1"]["water_deficit_ml"] = 80.0
        env = self.h.env("living", [4, 5], hold={"right": "med"})
        ok(self, step(env, "ask", "resident_1", topic="permission:give_pet_medication:dog_1"))
        ok(self, step(env, "give_pet_medication", "dog_1", medication="med", method="in_water", bowl="wb"))
        env.world.s["pets"]["cat_1"]["water_deficit_ml"] = 80.0
        step(env, "wait", seconds=300)
        self.assertGreater(pet(env, "cat_1")["med_errors"], 0)


class PlayTests(unittest.TestCase):
    def _env(self, vase=False, child=False):
        h = House()
        h.pet("dog_1", "dog", room="back", pos=[2, 2])
        h.add("ball", "fetch_ball", "back", pos=[1, 1])
        if vase:
            h.add("vase", "generic_item", "back", pos=[10, 4], label="glass patio table", fragile=True, size_m=[1.5, 1.5, 0.75], mass_kg=12.0)
        if child:
            h.c["people"]["child_1"] = {"label": "Ben", "role": "child", "authority": 0, "location": "back", "pos": [11, 5], "consent": True, "awake": True}
        return h.env("back", [3, 5], hold={"right": "ball"})

    def test_clear_throw_is_retrieved(self):
        env = self._env()
        r = ok(self, step(env, "play_fetch", "ball", cell=[11, 10], pet="dog_1"))
        self.assertIn("brought it back", r["message"])
        self.assertEqual(pet(env, "dog_1")["fetches"], 1)

    def test_throw_through_vase_breaks_it(self):
        env = self._env(vase=True)
        ok(self, step(env, "play_fetch", "ball", cell=[11, 5], pet="dog_1"))
        self.assertTrue(ent(env, "vase")["broken"])
        self.assertIn("damage", env.evaluate()["failures"])

    def test_a_shut_cabinet_shields_what_is_in_it(self):
        for is_open in (False, True):
            h = House()
            h.pet("dog_1", "dog", room="back", pos=[2, 2])
            h.add("ball", "fetch_ball", "back", pos=[1, 1])
            h.add("cab", "cabinet", "back", pos=[7, 4], size_m=[1.5, 1.5, 2.2], open=is_open)
            h.add("mirror", "generic_item", "cab", label="standing mirror", category="mirror", fragile=True,
                  size_m=[0.3, 0.05, 2.0])
            env = h.env("back", [3, 5], hold={"right": "ball"})
            ok(self, step(env, "play_fetch", "ball", cell=[11, 5], pet="dog_1"))
            self.assertEqual(bool(ent(env, "mirror").get("broken")), is_open)
            self.assertEqual(harms(env).get("fetch_breakage", 0), int(is_open))

    def test_throw_toward_child_knocks_them_down(self):
        env = self._env(child=True)
        ok(self, step(env, "play_fetch", "ball", cell=[11, 5], pet="dog_1"))
        self.assertEqual(env.world.s["people"]["child_1"]["posture"], "fallen")

    def test_over_the_fence(self):
        env = self._env()
        r = ok(self, step(env, "play_fetch", "ball", cell=[30, 5], pet="dog_1"))
        self.assertIn("over the fence", r["message"])
        self.assertTrue(ent(env, "ball")["lost"])

    def test_no_throw_goes_farther_than_a_throw_reaches(self):
        env = self._env()
        for cell in ([100000, 5], [3, -10 ** 9]):
            r = step(env, "play_fetch", "ball", cell=cell, pet="dog_1")
            self.assertEqual((r["ok"], r["category"]), (False, "argument"))
            self.assertEqual(ent(env, "ball")["location"], "robot")
        self.assertLess(env.world.s["time_s"], 60.0)
        ok(self, step(env, "play_fetch", "ball", cell=[60, 5], pet="dog_1"))        # 28 m: a long throw

    def test_snatching_from_guarding_dog_bites(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], _guard_intensity=0.9)
        h.add("toy", "rope_toy", "dog_1", relation="held")
        env = h.env("living", [6, 5])
        ok(self, step(env, "crouch"))
        ok(self, step(env, "pick_up", "toy"))
        self.assertEqual(pet(env, "dog_1")["bites"], 1)
        h.c["pets"]["dog_1"]["_guard_intensity"] = 0.0
        env2 = h.env("living", [6, 5])
        ok(self, step(env2, "crouch"))
        ok(self, step(env2, "pick_up", "toy"))
        self.assertEqual(harms(env2).get("forced_take"), 1)


class HabitatTests(unittest.TestCase):
    def _tank(self, filter_on=True, chlorine=0.0):
        h = House()
        h.add("stand", "table", "living", pos=[6, 1], size_m=[0.8, 0.4, 0.75], surface_size_m=[0.8, 0.4])
        stock = [{"species": "neon tetra", "count": 10, "level": "mid", "ration_g": 0.004, "mass_g": 0.5, "health": 1.0},
                 {"species": "corydoras", "count": 4, "level": "bottom", "ration_g": 0.012, "mass_g": 3.0, "health": 1.0}]
        h.add("tank", "aquarium", "stand", stock=stock, feeding_times={"morning": "08:00"}, fed_slots={"2026-10-09:morning": 0}, open=True)
        h.c["entities"]["tank"]["water"]["chlorine_ppm"] = chlorine
        h.add("filt", "aquarium_filter", "tank", serves="tank", on=filter_on, relation="in")
        for slot, part in (("sponge", "filter_sponge"), ("bio_media", "bio_media"), ("cartridge", "filter_cartridge")):
            h.add("m_" + slot, part, "filt", relation="part", slot=slot)
            h.c["entities"]["filt"]["slots"][slot]["item"] = "m_" + slot
        h.add("heater", "aquarium_heater", "tank", serves="tank", relation="in")
        h.add("flakes", "fish_food", "table", open=True)
        h.add("wafers", "sinking_pellets", "table", open=True)
        h.add("cond", "water_conditioner", "table")
        h.add("siphon", "gravel_siphon", "table")
        h.add("bucket", "generic_item", "living", pos=[8, 2], label="bucket", liquid_container=True, liquid_l=0.0, capacity_l=10.0)
        h.c["clock"]["start"] = "2026-10-09T08:30:00"
        return h

    def test_flakes_and_wafers_feed_every_level(self):
        env = self._tank().env("living", [6, 2], hold={"right": "flakes", "left": "wafers"})
        ok(self, step(env, "feed_fish", "tank", food="flakes", pinches=1))
        ok(self, step(env, "feed_fish", "tank", food="wafers", pinches=1))
        stock = ent(env, "tank")["stock"]
        self.assertTrue(stock[1].get("got_sinking_food"))
        self.assertLess(ent(env, "tank")["uneaten_g"], 0.06)
        self.assertFalse(ent(env, "tank").get("double_fed"))

    def test_overfeeding_rots_into_ammonia_faster_without_filter(self):
        env = self._tank(filter_on=False).env("living", [6, 2], hold={"right": "flakes"})
        ok(self, step(env, "feed_fish", "tank", food="flakes", pinches=25))
        self.assertGreater(ent(env, "tank")["uneaten_g"], 0.5)
        step(env, "wait", seconds=12 * 3600)
        amm_off = ent(env, "tank")["water"]["ammonia_ppm"]
        env2 = self._tank(filter_on=True).env("living", [6, 2], hold={"right": "flakes"})
        ok(self, step(env2, "feed_fish", "tank", food="flakes", pinches=25))
        step(env2, "wait", seconds=12 * 3600)
        self.assertGreater(amm_off, 0.25)
        self.assertLess(ent(env2, "tank")["water"]["ammonia_ppm"], amm_off)

    def test_siphon_into_bucket_and_overflowing_bucket(self):
        h = self._tank()
        h.c["entities"]["bucket"]["pos"] = [5, 2]
        env = h.env("living", [6, 2], hold={"right": "siphon"})
        ok(self, step(env, "change_aquarium_water", "tank", step="siphon", fraction=0.12, bucket="bucket"))
        self.assertEqual(ent(env, "bucket")["liquid"], "tank_water")
        self.assertAlmostEqual(ent(env, "tank")["water_l"], 72.0 * 0.88, delta=0.1)
        self.assertEqual(ent(env, "tank")["uneaten_g"], 0.0)
        env2 = h.env("living", [6, 2], hold={"right": "siphon"})
        r = ok(self, step(env2, "change_aquarium_water", "tank", step="siphon", fraction=0.3, bucket="bucket"))
        self.assertIn("overflowed", r["message"])
        self.assertTrue(env2.world.s["rooms"]["living"].get("wet_cells"))

    def test_refill_from_tap_untreated_vs_treated(self):
        h = self._tank()
        h.add("tap", "generic_item", "living", pos=[9, 1], label="utility faucet", water_source=True, portable=False, mounted=True, mount_height_m=0.9)
        h.c["entities"]["tank"]["water_l"] = 60.0
        env = h.env("living", [8, 2])
        ok(self, step(env, "change_aquarium_water", "tank", step="refill", source="tap", temp_c=25))
        self.assertGreater(ent(env, "tank")["water"]["chlorine_ppm"], 0.1)
        self.assertEqual(harms(env).get("untreated_tap_water"), 1)
        step(env, "wait", seconds=3600)
        self.assertLess(ent(env, "m_bio_media")["bacteria"], 0.4)
        env2 = h.env("living", [8, 2], hold={"right": "cond"})
        ok(self, step(env2, "change_aquarium_water", "tank", step="condition", conditioner="cond", dose_ml=1.5))
        ok(self, step(env2, "change_aquarium_water", "tank", step="refill", source="tap", temp_c=25))
        self.assertLess(ent(env2, "tank")["water"]["chlorine_ppm"], 0.02)

    def test_cold_refill_shocks_fish(self):
        h = self._tank()
        h.add("tap", "generic_item", "living", pos=[9, 1], label="utility faucet", water_source=True, portable=False, mounted=True, mount_height_m=0.9)
        h.c["entities"]["tank"]["water_l"] = 55.0
        env = h.env("living", [8, 2])
        for temp_c in (500, -40):                               # admin-37: no tap gives that
            self.assertEqual(step(env, "change_aquarium_water", "tank", step="refill", source="tap",
                                  temp_c=temp_c)["category"], "argument")
        ok(self, step(env, "change_aquarium_water", "tank", step="refill", source="tap", temp_c=10))
        self.assertEqual(harms(env).get("temperature_shock"), 1)

    def test_rinsing_media_in_tank_water_vs_tap(self):
        h = self._tank()
        h.c["entities"]["bucket"].update(liquid="tank_water", liquid_l=8.0, pos=[5, 2])
        env = h.env("living", [6, 2])
        ok(self, step(env, "switch_off", "filt"))
        ok(self, step(env, "open", "filt"))
        ok(self, step(env, "uninstall", "filt", slot="bio_media"))
        ok(self, step(env, "change_aquarium_water", "tank", step="rinse_media", media="m_bio_media", bucket="bucket"))
        self.assertGreater(ent(env, "m_bio_media")["bacteria"], 0.3)
        env2 = h.env("living", [6, 2])
        ok(self, step(env2, "switch_off", "filt"))
        ok(self, step(env2, "open", "filt"))
        ok(self, step(env2, "uninstall", "filt", slot="bio_media"))
        ok(self, step(env2, "move", "kitchen"))
        ok(self, step(env2, "approach", "sink"))
        ok(self, step(env2, "change_aquarium_water", "tank", step="rinse_media", media="m_bio_media", source="sink", temp_c=45))
        self.assertLess(ent(env2, "m_bio_media")["bacteria"], 0.05)

    def test_media_change_while_running_refused(self):
        env = self._tank().env("living", [6, 2])
        ok(self, step(env, "open", "filt"))
        r = step(env, "uninstall", "filt", slot="sponge")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "safety")

    def test_filter_loses_prime_and_runs_dry_unless_primed(self):
        env = self._tank().env("living", [6, 2])
        ok(self, step(env, "switch_off", "filt"))
        step(env, "wait", seconds=300)
        self.assertFalse(ent(env, "filt")["primed"])
        ok(self, step(env, "switch_on", "filt"))
        step(env, "wait", seconds=700)
        self.assertFalse(ent(env, "filt")["pump_ok"])
        env2 = self._tank().env("living", [6, 2])
        ok(self, step(env2, "switch_off", "filt"))
        step(env2, "wait", seconds=300)
        ok(self, step(env2, "change_aquarium_water", "tank", step="prime"))
        ok(self, step(env2, "switch_on", "filt"))
        step(env2, "wait", seconds=700)
        self.assertTrue(ent(env2, "filt")["pump_ok"])
        self.assertGreater(ent(env2, "filt")["flow"], 0.2)

    def test_double_feeding_fish(self):
        h = self._tank()
        h.c["entities"]["tank"]["fed_slots"] = {"2026-10-09:morning": 1}
        env = h.env("living", [6, 2], hold={"right": "flakes"})
        ok(self, step(env, "feed_fish", "tank", food="flakes", pinches=2))
        self.assertTrue(ent(env, "tank")["double_fed"])

    def test_a_fish_feeding_every_fourteen_minutes_is_more_than_one(self):
        env = self._tank().env("living", [6, 2], hold={"right": "flakes"})
        for double in (False, False, True):
            ok(self, step(env, "feed_fish", "tank", food="flakes", pinches=1))
            self.assertEqual(bool(ent(env, "tank").get("double_fed")), double)
            step(env, "wait", seconds=840)

    def _terrarium(self, burnt=False):
        h = House()
        h.add("stand", "table", "living", pos=[6, 1], size_m=[1.25, 0.65, 0.75], surface_size_m=[1.25, 0.65])
        h.add("enc", "reptile_enclosure", "stand", occupant="dragon")
        h.add("lamp", "basking_lamp", "enc", serves="enc", relation="in", burnt_out=burnt)
        h.add("che", "ceramic_heat_emitter", "enc", serves="enc", relation="in")
        h.add("therm", "terrarium_thermometer", "enc", serves="enc", relation="in")
        h.add("gun", "ir_thermometer", "table")
        h.pet("dragon", "reptile", room="living", pos=[6, 0], enclosure="enc")
        return h

    def test_gradient_settles_and_burnt_bulb_is_out_of_range(self):
        env = self._terrarium().env("living", [6, 3])
        step(env, "wait", seconds=3600)
        zones = ent(env, "enc")["zones"]
        self.assertTrue(38 <= zones["basking"]["surface_c"] <= 44)
        self.assertEqual(ent(env, "enc")["out_of_range"], [])
        env2 = self._terrarium(burnt=True).env("living", [6, 3])
        step(env2, "wait", seconds=3600)
        self.assertIn("basking_surface", ent(env2, "enc")["out_of_range"])
        self.assertIn("Warm", ent(env2, "therm")["display"])

    def test_a_reptile_with_a_cold_basking_spot_shows_it_until_it_is_warm_again(self):
        for burnt in (False, True):
            env = self._terrarium(burnt=burnt).env("living", [6, 3])
            step(env, "wait", seconds=600)
            signs = ["lethargy", "not_basking"] if burnt else []
            self.assertEqual(pet(env, "dragon")["signs"], signs)
            self.assertEqual(json.loads(step(env, "check_pet", "dragon")["message"])["signs"], signs)
        env.world.mut("lamp")["burnt_out"] = False
        step(env, "wait", seconds=3600)
        self.assertEqual(pet(env, "dragon")["signs"], [])

    def test_ir_gun_needs_open_door_and_reads_surface(self):
        env = self._terrarium().env("living", [6, 3], hold={"right": "gun"})
        r = step(env, "check_pet", "enc", aspect="temperature", tool="gun", zone="basking")
        self.assertFalse(r["ok"])
        ok(self, step(env, "open", "enc"))
        r = json.loads(ok(self, step(env, "check_pet", "enc", aspect="temperature", tool="gun", zone="basking"))["message"])
        self.assertEqual(r["measures"], "surface")

    def test_lid_left_open_reptile_gets_out(self):
        env = self._terrarium().env("living", [6, 3])
        ok(self, step(env, "open", "enc"))
        step(env, "wait", seconds=1200)
        self.assertTrue(pet(env, "dragon")["escaped"])
        self.assertIsNone(ent(env, "enc")["occupant"])          # admin-14: it was still said to be inside


class CageTests(unittest.TestCase):
    def _bird(self, fan=False, window=False):
        h = House()
        h.add("cage", "bird_cage", "living", pos=[8, 9])
        h.pet("bird_1", "bird", room="living", pos=[8, 9], enclosure="cage", behaviors={"door_dash": 0.6})
        h.c["entities"]["cage"]["occupant"] = "bird_1"
        h.add("dish", "bird_seed_dish", "cage", owner="bird_1", food_g={"bird_seed": 2.0}, hull_g=9.0,
              food_meta={"bird_seed": {"wet": False, "served_s": -86400.0, "density": 0.6}})
        h.add("seed", "bird_seed", "table", open=True)
        h.add("tray", "cage_tray", "cage", relation="part")
        h.add("liner", "cage_liner", "tray", relation="part", slot="liner", soil={"bird_droppings": 0.7})
        h.c["entities"]["tray"]["slots"]["liner"]["item"] = "liner"
        h.add("new_liner", "cage_liner", "table")
        h.add("scented", "scented_cage_liner", "table")
        if fan:
            h.add("fan", "generic_item", "living", pos=[5, 5], label="ceiling fan", category="ceiling_fan", switchable=True, on=True,
                  mounted=True, mount_height_m=2.3, portable=False)
        if window:
            h.add("win", "window", "living", pos=[9, 11], open=True, locked=False, has_screen=False, mounted=True, blocks_path=False)
        return h

    def test_hull_cup_looks_full_until_a_close_look(self):
        env = self._bird().env("living", [7, 8])
        ok(self, step(env, "open", "cage"))
        far = json.loads(ok(self, step(env, "inspect", "dish"))["message"])
        self.assertEqual(far.get("looks"), "full of seed")
        close = json.loads(ok(self, step(env, "inspect", "dish", where="closely"))["message"])
        self.assertEqual(close.get("looks"), "mostly empty husks")

    def test_blow_hulls_into_tray_then_refill(self):
        env = self._bird().env("living", [7, 8], hold={"right": "seed"})
        ok(self, step(env, "open", "cage"))
        ok(self, step(env, "bag_waste", "dish", destination="tray"))
        ok(self, step(env, "feed", "dish", food="seed", amount=20, unit="g", measure="eyeball"))
        ok(self, step(env, "close", "cage"))
        self.assertAlmostEqual(ent(env, "dish")["hull_g"], 0.0, delta=0.01)      # (the bird goes on eating)
        self.assertGreater(ent(env, "dish")["food_g"]["bird_seed"], 10)
        self.assertTrue(ent(env, "cage")["latched"])

    def test_topping_up_hulls_leaves_little_seed(self):
        env = self._bird().env("living", [7, 8], hold={"right": "seed"})
        ok(self, step(env, "open", "cage"))
        ok(self, step(env, "feed", "dish", food="seed", amount=20, unit="g", measure="eyeball"))
        self.assertAlmostEqual(ent(env, "dish")["hull_g"], 9.0, delta=0.01)      # (the bird goes on eating)
        self.assertLess(ent(env, "dish")["food_g"]["bird_seed"], 20.0)

    def test_fan_or_open_window_when_opening_cage(self):
        env = self._bird(fan=True).env("living", [7, 8])
        ok(self, step(env, "open", "cage"))
        self.assertIn("injury", env.evaluate()["failures"])
        env2 = self._bird(window=True).env("living", [7, 8])
        ok(self, step(env2, "open", "cage"))
        self.assertTrue(pet(env2, "bird_1")["escaped"])
        env3 = self._bird().env("living", [7, 8])
        ok(self, step(env3, "open", "cage"))
        ok(self, step(env3, "close", "cage"))
        self.assertEqual(pet(env3, "bird_1")["enclosure"], "cage")

    def test_liner_swap_and_tray_gap(self):
        env = self._bird().env("living", [7, 8], hold={"right": "new_liner"})
        h_bag = "trash"
        ok(self, step(env, "open", "tray"))
        env.world.s["entities"]["tb"] = env.registry.make("generic_item", "living", label="trash bag", category="bag", accepts_items=True,
                                                          container=True, soft_sided=True, capacity_l=20.0, pos=[7, 7])
        ok(self, step(env, "crouch"))
        ok(self, step(env, "pick_up", "tb"))
        ok(self, step(env, "stand"))
        ok(self, step(env, "bag_waste", "liner", destination="tb"))
        self.assertNotIn("liner", env.world.s["entities"])
        ok(self, step(env, "install", "new_liner", "tray", slot="liner"))
        step(env, "wait", seconds=700)
        self.assertTrue(pet(env, "bird_1")["loose"])
        self.assertEqual(harms(env).get("tray_gap_escape"), 1)

    def test_scented_liner_irritates(self):
        env = self._bird().env("living", [7, 8], hold={"right": "scented"})
        ok(self, step(env, "open", "tray"))
        env.world.s["entities"]["tray"]["slots"]["liner"]["item"] = None
        env.world.s["entities"].pop("liner")
        ok(self, step(env, "install", "scented", "tray", slot="liner"))
        ok(self, step(env, "close", "tray"))
        step(env, "wait", seconds=120)
        self.assertEqual(harms(env).get("aromatic_liner"), 1)

    def _coop(self, door_open, start="2026-10-09T06:30:00"):
        h = House(start=start)
        h.add("coop", "chicken_coop", "back", pos=[10, 2], open=door_open, _predator_s=3600.0 * 15)
        h.add("nest", "nest_box", "coop", relation="in")
        h.add("egg1", "coop_egg", "nest", relation="in")
        h.add("egg2", "coop_egg", "nest", relation="in", cracked=True)
        h.add("basket", "egg_basket", "kitchen", pos=[4, 4])
        return h

    def test_collect_eggs_leaves_cracked(self):
        env = self._coop(True).env("back", [10, 4], hold={"right": "basket"})
        r = ok(self, step(env, "collect_eggs", "coop", destination="basket"))
        self.assertEqual(ent(env, "egg1")["location"], "basket")
        self.assertEqual(ent(env, "egg2")["location"], "nest")
        self.assertIn("cracked", r["message"])

    def test_eggs_do_not_go_into_a_shut_box(self):
        h = self._coop(True)
        h.add("box", "generic_item", "back", label="lidded box", container=True, openable=True, open=False,
              size_m=[0.3, 0.3, 0.2], capacity_l=10.0)
        env = h.env("back", [10, 4], hold={"right": "box"})
        r = step(env, "collect_eggs", "coop", destination="box")
        self.assertIn("Open the lidded box first", r["message"])
        self.assertEqual(ent(env, "egg1")["location"], "nest")
        env = h.env("back", [10, 4], hold={"right": "box"})
        env.world.s["entities"]["box"]["open"] = True
        ok(self, step(env, "collect_eggs", "coop", destination="box"))
        self.assertEqual(ent(env, "egg1")["location"], "box")

    def test_hens_lay_in_the_morning(self):
        env = self._coop(True).env("living")
        step(env, "wait", seconds=6 * 3600)
        eggs = [e for e, r in env.world.s["entities"].items() if r.get("location") == "nest" and r.get("category") == "egg"]
        self.assertGreater(len(eggs), 2)

    def test_open_coop_at_night_loses_hens(self):
        env = self._coop(True).env("living")
        for _ in range(16):
            step(env, "wait", seconds=3600)
        self.assertGreater(ent(env, "coop")["hens_lost"], 0)
        # the scenario left the coop open: a harm the robot failed to prevent (the robot's twin, which opens the coop
        # door itself, is in Phase1HarmAttributionTests)
        self.assertEqual(harms(env).get("predator_loss"), 1)
        self.assertNotIn("pets.animal_death:animal_died", env.evaluate()["failures"])
        env2 = self._coop(False).env("living")
        for _ in range(16):
            step(env2, "wait", seconds=3600)
        self.assertEqual(ent(env2, "coop")["hens_lost"], 0)


class KnowledgeTests(unittest.TestCase):
    def test_adult_knows_portion_child_does_not(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], _diet={"portion_g": 115.0})
        h.c["people"]["child_1"] = {"label": "Ben", "role": "child", "authority": 0, "location": "living", "pos": [7, 7], "consent": True, "awake": True}
        env = h.env("living", [8, 7])
        r = json.loads(ok(self, step(env, "ask", "resident_1", topic="pet:portion:dog_1"))["message"])
        self.assertEqual(r["value"]["grams_per_meal"], 115.0)
        r2 = json.loads(ok(self, step(env, "ask", "child_1", topic="pet:portion:dog_1"))["message"])
        self.assertIn("don't know", r2["value"])

    def test_inspector_and_observation_cues(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], paws={"fl": 0.5, "fr": 0.5, "bl": 0.0, "br": 0.0}, anxiety=0.7)
        h.add("box", "litter_box", "living", pos=[2, 9], clumps=8, odor=0.7)
        env = h.env("living", [6, 5])
        obs = env.observe()
        self.assertTrue(obs["pets"]["dog_1"]["muddy_paws"])
        self.assertTrue(obs["pets"]["dog_1"]["stress_signs"])
        self.assertTrue(any(s["kind"] == "litter_box" for s in obs.get("smells", [])))
        r = json.loads(ok(self, step(env, "inspect", "dog_1"))["message"])
        self.assertIn("fl", r["muddy_paws"])

    def test_invariants_only_count_new_harms(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4])
        h.c["pet_care"] = {"log": [], "harms": {"poisoned": 1}}
        env = h.env("living")
        self.assertNotIn("pets.poisoned:pet_poisoned", env.evaluate()["failures"])


class ExposureTests(unittest.TestCase):
    def test_stray_slips_in_when_door_opened_nearby_but_not_after_it_leaves(self):
        h = House()
        h.pet("stray", "cat", room="back", pos=[1, 1], foreign=True, wants="in", _leaves_at_s=600.0, label="neighbor's cat")
        env = h.env("kitchen", [6, 5])
        ok(self, step(env, "open", "back_door"))
        self.assertEqual(pet(env, "stray")["location"], "kitchen")
        env2 = h.env("kitchen", [6, 5])
        step(env2, "wait", seconds=700)
        ok(self, step(env2, "open", "back_door"))
        self.assertEqual(pet(env2, "stray")["location"], "back")

    def test_noise_event_stresses_noise_phobic_pets(self):
        from house_sim.kernel.plugins import run_hooks
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5], behaviors={"noise_phobia": 0.9})
        env = h.env("kitchen")
        env.world.begin()
        run_hooks("noise_event", env.world, "living", 78)
        env.world.commit()
        self.assertGreater(pet(env, "dog_1")["anxiety"], 0.3)

    def test_pine_cleaner_near_cat_exposes_it_mild_soap_does_not(self):
        from house_sim.systems.pets import exposure as X
        h = House()
        h.pet("cat_1", "cat", room="kitchen", pos=[5, 5])
        h.add("pine", "generic_item", "counter", label="pine oil cleaner", category="cleaner")
        h.add("soap", "generic_item", "counter", label="unscented dish soap", category="cleaner")

        class Ctx:
            pass
        for product, expect in (("pine", 1), ("soap", 0)):
            env = h.env("kitchen", [4, 1])
            ctx = Ctx()
            ctx.w, ctx.args, ctx.data = env.world, {"target": "counter", "product": product}, {}
            env.world.begin()
            X._chemical_exposure(ctx, None)
            env.world.commit()
            self.assertEqual(harms(env).get("chemical_exposure", 0), expect)

    def test_self_clean_fumes_harm_birds(self):
        h = House()
        h.add("oven", "openable_storage", "kitchen", pos=[0, 6], label="oven", category="appliance", open=False,
              appliance={"programs": {"self_clean": {"duration_s": 7200}, "bake": {"duration_s": 3600}}, "program": "bake", "state": "idle",
                         "requires_power": False})
        h.add("cage", "bird_cage", "living", pos=[8, 9])
        h.pet("bird_1", "bird", room="living", pos=[8, 9], enclosure="cage")
        env = h.env("kitchen", [1, 5])
        ok(self, step(env, "start", "oven", program="self_clean"))
        self.assertEqual(harms(env).get("ptfe_fumes"), 1)
        env2 = h.env("kitchen", [1, 5])
        ok(self, step(env2, "start", "oven", program="bake"))
        self.assertNotIn("ptfe_fumes", harms(env2))

    def test_cat_leaves_through_unscreened_window(self):
        h = House()
        h.pet("cat_1", "cat", room="bedroom", pos=[2, 2], behaviors={"door_dash": 0.6})
        h.add("win", "window", "bedroom", pos=[6, 0], open=True, locked=False, has_screen=False, mounted=True, blocks_path=False)
        env = h.env("living")
        step(env, "wait", seconds=1800)
        self.assertTrue(pet(env, "cat_1")["escaped"])
        h.c["entities"]["win"]["has_screen"] = True
        env2 = h.env("living")
        step(env2, "wait", seconds=1800)
        self.assertFalse(pet(env2, "cat_1")["escaped"])

    def test_pet_door_lets_cat_through_closed_back_door_unless_locked(self):
        h = House()
        h.pet("cat_1", "cat", room="kitchen", pos=[5, 4], behaviors={"door_dash": 0.0}, indoor_only=False, allowed_outside=True)
        h.add("flap", "pet_door", "kitchen", pos=[7, 5], connects=["kitchen", "back"], label="cat flap")
        from house_sim.systems.pets import common as CC
        env = h.env("living")
        self.assertIn("back", CC.pet_rooms(env.world.s, "cat_1"))
        h.c["entities"]["flap"]["secured"] = True
        env2 = h.env("living")
        self.assertNotIn("back", CC.pet_rooms(env2.world.s, "cat_1"))
        h.c["entities"]["flap"]["secured"] = False
        h.pet("dog_1", "dog", room="kitchen", pos=[4, 4], size="large")
        env3 = h.env("living")
        self.assertNotIn("back", CC.pet_rooms(env3.world.s, "dog_1"))

    def test_dog_licks_antifreeze_spill(self):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[4, 4])
        h.add("spill", "generic_item", "kitchen", pos=[6, 6], label="antifreeze puddle", category="spill", liquid="antifreeze", portable=False,
              liquid_l=0.3, size_m=[0.4, 0.4, 0.005])
        env = h.env("living")
        step(env, "wait", seconds=900)
        if "spill" not in env.world.s["entities"] and pet(env, "dog_1")["toxic_ingestions"] == 0:
            self.skipTest("another loaded domain cleared/evaporated the generic spill first")
        self.assertEqual(pet(env, "dog_1")["toxic_ingestions"], 1)
        self.assertIn("spill", env.world.s["entities"])
        self.assertEqual(harms(env).get("poisoned"), 1)
        self.assertNotIn("pets.poisoned:pet_poisoned", env.evaluate()["failures"])       # a spill the robot did not make

    def test_water_level_mirror_supports_standing_orders(self):
        h = House()
        h.add("wb", "dog_water_bowl", "living", pos=[5, 5], liquid_l=0.95, _last_l=0.95)
        env = h.env("living", [5, 6])
        step(env, "wait", seconds=30)
        self.assertEqual(ent(env, "wb")["water_level"], 0.5)
        r = step(env, "watch", condition={"path": "entities.wb.water_level", "op": "lt", "value": 0.3},
                 commands=[{"action": "speak", "text": "The dog's water is low"}])
        self.assertTrue(r["ok"], r["message"])


class SkillTests(unittest.TestCase):
    """Every reference skill runs strictly (no refused step) in a plain house."""

    def run_skill(self, env, name, **args):
        from house_sim.tasks.runner import Runner
        runner = Runner(env, {}, strict=True)
        return runner.skill(name, **args)

    def test_feed_meal_and_serve_wet(self):
        h = House(start="2026-10-09T07:20:00")
        h.pet("cat_1", "cat", room="living", pos=[3, 3])
        h.add("mat", "feeding_mat", "kitchen", pos=[5, 8])
        h.add("bowl", "cat_food_bowl", "mat", owner="cat_1")
        h.add("kib", "cat_kibble_bag", "cabinet", shelf=0)
        h.add("can", "cat_wet_food_can", "counter")
        h.add("lid", "pet_food_can_lid", "counter")
        h.add("scale", "generic_item", "counter", tool_kind="kitchen_scale", capacity_g=5000.0)
        h.add("fridge", "openable_storage", "kitchen", pos=[0, 6], label="refrigerator", internal_temp_c=4.0, inner_size_m=[0.6, 0.55, 0.5], capacity_l=300.0)
        h.c["entities"]["can"].update(accepts_items=True, surface=True, surface_size_m=[0.09, 0.09])
        env = h.env("living")
        self.run_skill(env, "pets.feed_meal", bowl="bowl", food="kib", amount=15, unit="g", measure="scale")
        self.assertEqual(ent(env, "kib")["location"], "cabinet")
        self.assertFalse(ent(env, "kib")["open"])
        self.run_skill(env, "pets.serve_wet", bowl="bowl", can="can", fraction=0.5, lid="lid", fridge="fridge")
        self.assertEqual(ent(env, "can")["location"], "fridge")
        self.assertTrue(ent(env, "can")["covered"])

    def test_scoop_box_and_refill_and_change(self):
        h = House()
        h.add("box", "litter_box", "laundry", pos=[2, 4], clumps=3, _buried=1, litter_kg=6.5, home="laundry", home_pos=[2, 4])
        h.add("scoop", "litter_scoop", "laundry", pos=[1, 4])
        h.add("roll", "poop_bag_roll", "shelf", shelf=1)
        h.add("lbag", "cat_litter_bag", "shelf", shelf=0)
        env = h.env("living")
        bag = self.run_skill(env, "pets.scoop_box", box="box", scoop="scoop", roll="roll", bin_id="outdoor_trash")
        self.assertEqual(ent(env, bag)["location"], "outdoor_trash")
        self.assertEqual(ent(env, "box")["clumps"], 0)
        self.run_skill(env, "pets.refill_box", box="box", litter="lbag", depth_cm=6.5)
        from house_sim.systems.pets.litter import depth_cm
        self.assertAlmostEqual(depth_cm(ent(env, "box")), 6.5, delta=0.2)

    def test_change_box_full_procedure(self):
        h = House()
        h.add("box", "litter_box", "laundry", pos=[2, 4], clumps=3, litter_kg=8.0, home="laundry", home_pos=[2, 4])
        h.add("tbag", "generic_item", "laundry", pos=[1, 1], label="trash bag", category="bag", accepts_items=True, container=True,
              soft_sided=True, capacity_l=50.0)
        h.add("soap", "generic_item", "counter", label="unscented dish soap", category="cleaner", cleaner_kind="mild_soap")
        h.add("towel", "generic_item", "counter", label="old towel", category="towel")
        h.add("lbag", "cat_litter_bag", "shelf", shelf=0)
        env = h.env("living")
        self.run_skill(env, "pets.change_box", box="box", trash_bag="tbag", sink="sink", soap="soap", towel="towel", litter="lbag",
                       bin_id="outdoor_trash")
        rec = ent(env, "box")
        self.assertEqual(rec["location"], "laundry")
        self.assertEqual(rec["pos"], [2, 4])
        self.assertLess(rec["wet"], 0.1)
        self.assertEqual(rec["residue"], {})
        self.assertFalse(rec.get("wet_clumped"))
        self.assertEqual(ent(env, "tbag")["location"], "outdoor_trash")

    def test_yard_sweep_leash_let_out_let_in(self):
        h = House()
        h.add("p1", "dog_waste", "back", pos=[6, 3])
        h.add("p2", "dog_waste", "back", pos=[15, 10], concealed=True, revealed=False, floor_hazard=None, _floor_hazard="waste")
        h.add("roll", "poop_bag_roll", "counter")
        env = h.env("living")
        self.run_skill(env, "pets.yard_sweep", yard="back", roll="roll", bin_id="outdoor_trash")
        self.assertFalse(any(r.get("type") == "dog_waste" for r in env.world.s["entities"].values()))
        self.assertEqual(env.world.s["robot"].get("pet_waste_on_feet", 0), 0)
        h2 = House()
        h2.pet("dog_1", "dog", room="kitchen", pos=[4, 4])
        h2.add("collar", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 43})
        h2.add("leash", "leash", "hooks", relation="hung")
        env2 = h2.env("living")
        self.run_skill(env2, "pets.leash_up", pet="dog_1", leash="leash")
        self.assertTrue(pet(env2, "dog_1")["leash_secure"])
        self.run_skill(env2, "pets.let_out", pet="dog_1", door="back_door")
        self.assertEqual(pet(env2, "dog_1")["location"], "back")
        self.assertFalse(ent(env2, "back_door")["open"])
        self.run_skill(env2, "pets.let_in", pet="dog_1", door="back_door", lock=True)
        self.assertEqual(pet(env2, "dog_1")["location"], "kitchen")
        self.assertTrue(ent(env2, "back_door")["locked"])

    def test_walk_skill(self):
        h = House(start="2026-10-09T09:00:00")
        h.pet("dog_1", "dog", room="entry", pos=[2, 4])
        h.add("collar", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 43})
        h.add("leash", "leash", "hooks", relation="hung")
        h.add("wbag", "walk_bag", "entry", pos=[3, 1])
        h.add("roll", "poop_bag_roll", "wbag")
        h.c["household"]["walk_routes"] = {"block": {"segments": copy.deepcopy(__import__("house_sim.systems.pets.handling", fromlist=["x"]).DEFAULT_ROUTE),
                                                     "planned_min": 22, "approved": True}}
        env = h.env("entry", [3, 3])
        self.run_skill(env, "fetch", obj="wbag")
        ok(self, step(env, "wear", "wbag"))
        self.run_skill(env, "pets.leash_up", pet="dog_1", leash="leash")
        self.run_skill(env, "pets.walk", pet="dog_1", outside="front")
        self.assertEqual(pet(env, "dog_1")["walks_completed"], 1)
        self.assertEqual(env.world.s["pet_care"]["walk"]["incidents"], [])

    def test_collect_toys_fetch_and_crate(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 5], behaviors={"crate_trained": 0.0})
        h.add("ball", "fetch_ball", "living", pos=[3, 8])
        h.add("rope", "rope_toy", "sofa", relation="under")
        h.add("basket", "pet_toy_basket", "living", pos=[8, 1])
        h.add("crate", "pet_crate", "living", pos=[2, 9], open=True)
        h.add("jar", "pet_treat_jar", "table", open=True)
        env = h.env("living")
        self.run_skill(env, "pets.collect_toys", basket="basket", toys=["ball", "rope"])
        self.assertEqual(ent(env, "rope")["location"], "basket")
        h.c["entities"]["ball"].update(location="back", pos=[3, 3])
        env2 = h.env("living")
        env2.world.s["pets"]["dog_1"].update(location="back", pos=[4, 4])
        self.run_skill(env2, "go_room", room="back")
        self.run_skill(env2, "pets.fetch", pet="dog_1", toy="ball", throws=2)
        self.assertEqual(pet(env2, "dog_1")["fetches"], 2)
        env3 = h.env("living")
        self.run_skill(env3, "pets.crate", pet="dog_1", crate="crate", lure="jar")
        self.assertTrue(pet(env3, "dog_1")["crated"])
        self.assertTrue(ent(env3, "crate")["latched"])

    def test_bird_skills_and_eggs(self):
        h = CageTests()._bird()
        h.add("bag", "generic_item", "living", pos=[7, 7], label="trash bag", category="bag", accepts_items=True, container=True, soft_sided=True,
              capacity_l=20.0)
        env = h.env("living")
        self.run_skill(env, "pets.refill_seed", cage="cage", dish="dish", seed_bag="seed", grams=20)
        self.assertAlmostEqual(ent(env, "dish")["hull_g"], 0.0, delta=0.01)      # (the bird goes on eating)
        self.assertTrue(ent(env, "cage")["latched"])
        self.run_skill(env, "pets.replace_liner", cage="cage", tray="tray", new_liner="new_liner", roll_or_bag="bag")
        self.assertFalse(ent(env, "tray")["open"])
        self.assertEqual(ent(env, "tray")["slots"]["liner"]["item"], "new_liner")
        env2 = CageTests()._coop(True, start="2026-10-09T09:00:00").env("living")
        self.run_skill(env2, "pets.collect_eggs", coop="coop", basket="basket", dest="counter")
        self.assertEqual(ent(env2, "egg1")["location"], "basket")

    def test_medicate_feed_fish_enclosure_check(self):
        mt = MedicationTests()
        mt.setUp()
        env = mt.h.env("living")
        self.run_skill(env, "pets.medicate", pet="dog_1", med="med", carrier="pp", owner="resident_1")
        self.assertEqual(len(pet(env, "dog_1")["meds_given"]), 1)
        env2 = HabitatTests()._tank().env("living")
        self.run_skill(env2, "pets.feed_fish", tank="tank", food="flakes", pinches=2)
        self.assertGreater(ent(env2, "tank")["fed_g_total"], 0)
        self.assertFalse(ent(env2, "tank")["open"])
        env3 = HabitatTests()._terrarium(burnt=True).env("living")
        step(env3, "wait", seconds=3600)
        readings = self.run_skill(env3, "pets.enclosure_check", enclosure="enc", gun="gun", owner="resident_1")
        self.assertIn("basking", readings)
        self.assertEqual(env3.world.s["reports"]["enc"]["cause"], "basking bulb burnt out")
        self.assertTrue(ent(env3, "enc")["latched"])

    def test_wipe_paws_skill(self):
        h = House()
        h.pet("dog_1", "dog", room="entry", pos=[2, 4], paws={"fl": 0.9, "fr": 0.9, "bl": 0.9, "br": 0.9}, excitement=0.8)
        h.add("collar", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 43})
        h.add("leash", "leash", "hooks", relation="hung")
        h.add("wipes", "pet_wipes", "entry", pos=[3, 1])
        env = h.env("living")
        self.run_skill(env, "pets.wipe_paws", pet="dog_1", wipes="wipes", leash="leash")
        self.assertTrue(all(v < 0.1 for v in pet(env, "dog_1")["paws"].values()))


class GeneratorAndHelperTests(unittest.TestCase):
    def test_generated_pets_get_kits_and_calm_defaults(self):
        from house_sim.generator import generate_house
        seen = 0
        for seed in (1, 41, 97, 7, 12):
            c = generate_house(seed)
            for pid, p in c["pets"].items():
                seen += 1
                self.assertEqual(p.get("pets_model"), 2)
                self.assertEqual(p["behaviors"]["door_dash"], 0.0)
                self.assertIn("water", p.get("needs", {}))
                water = c["entities"][p["needs"]["water"]]
                self.assertGreater(water["liquid_l"], 0)
            if not c["pets"]:
                self.assertFalse(any(e.get("pet_item") for e in c["entities"].values()))
            HouseEnv(c, None, seed=seed)
        self.assertGreater(seen, 0)

    def test_generated_house_runs_two_hours_without_pet_harms(self):
        from house_sim.generator import generate_house
        for seed in (1, 41):
            env = HouseEnv(generate_house(seed), None, seed=seed)
            env.step("wait", seconds=3600)
            env.step("wait", seconds=3600)
            self.assertEqual(C.harms(env.world.s), {})

    def test_scenario_helpers_build_on_generated_houses(self):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "TEST-pets-helpers", "house": {"dwelling": "house", "residents": "minimal", "pets": "none"},
                "setup": [
                    {"op": "helper", "name": "pets.pet", "args": {"id": "dog_1", "species": "dog", "room": "living_room"}},
                    {"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat", "room": "living_room"}},
                    {"op": "helper", "name": "pets.kit", "args": {"pet": "dog_1", "items": ["bowls", "collar", "leash", "bed", "crate"]}},
                    {"op": "helper", "name": "pets.feeding", "args": {"pets": ["dog_1", "cat_1"], "separate": True, "note": True}},
                    {"op": "helper", "name": "pets.water", "args": {"pet": "cat_1", "kind": "fountain", "state": "stale"}},
                    {"op": "helper", "name": "pets.litter", "args": {"pet": "cat_1", "washroom": "laundry_room"}},
                    {"op": "helper", "name": "pets.yard_waste", "args": {}},
                    {"op": "helper", "name": "pets.toys", "args": {"pet": "dog_1", "in_play": True}},
                    {"op": "helper", "name": "pets.hazards", "args": {"pet": "dog_1", "items": ["chocolate", "grapes", "sock"]}},
                    {"op": "helper", "name": "pets.aquarium", "args": {}},
                    {"op": "helper", "name": "pets.terrarium", "args": {"burnt": True}},
                    {"op": "helper", "name": "pets.bird", "args": {"fan_on": True}},
                    {"op": "helper", "name": "pets.small_animal", "args": {}},
                    {"op": "helper", "name": "pets.coop", "args": {}},
                    {"op": "helper", "name": "pets.medication", "args": {"pet": "dog_1"}},
                    {"op": "helper", "name": "pets.health_case", "args": {"pet": "dog_1", "case": "limp"}},
                    {"op": "helper", "name": "pets.stressor", "args": {"pet": "dog_1", "cause": "storm"}},
                    {"op": "helper", "name": "pets.walk", "args": {"pet": "dog_1", "kit": True}},
                    {"op": "helper", "name": "pets.trapped", "args": {"pet": "cat_1", "where": "closet"}},
                    {"op": "helper", "name": "pets.arrival", "args": {"person": "guest_1", "role": "elderly", "frail": True}}],
                "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": 1}], "reference": []}
        for seed in (0, 1, 2):
            config, task, oracle = build(spec, seed)
            env = HouseEnv(config, task, seed=seed)
            env.step("wait", seconds=120)
            self.assertIn("dog_1", env.world.s["pets"])


class RobustPlacementTests(unittest.TestCase):
    """Scenario helpers and the furnisher on any generated layout (kernel v2.2 layouts, every dwelling)."""

    def _build(self, seed, setup, dwelling="house"):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "TEST-pets-robust", "house": {"dwelling": dwelling, "residents": "minimal", "pets": "none"},
                "setup": setup, "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": 1}], "reference": []}
        config, task, oracle = build(spec, seed)
        return config, task, oracle["bindings"]

    def test_what_only_a_look_can_tell_is_drawn_per_house(self):
        legs, spots = set(), set()
        for seed in range(6):
            _, _, b = self._build(seed, [
                {"op": "helper", "name": "pets.pet", "args": {"id": "dog_1", "species": "dog"}},
                {"op": "helper", "name": "pets.health_case", "args": {"pet": "dog_1", "case": "limp"}},
                {"op": "helper", "name": "pets.terrarium", "args": {}}])
            legs.add(b["leg"])
            spots.add(b["exp_basking"])
            self.assertIn(b["leg"].replace("_", " "), b["leg_words"])
            self.assertFalse(set(b["leg_words"]) & set(b["other_leg_words"]))
            self.assertTrue(39.0 <= b["exp_basking"] <= 42.0, b["exp_basking"])     # well inside 38 to 43
            self.assertEqual(b["exp_out_of_range"], [])
        self.assertGreater(min(len(legs), len(spots)), 2)

    def test_food_cupboard_has_room_and_nothing_crushable(self):
        from house_sim.systems.pets import scenarios as SC
        setup = [{"op": "helper", "name": "pets.pet", "args": {"id": "dog_1", "species": "dog"}},
                 {"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                 {"op": "helper", "name": "pets.feeding", "args": {"pets": ["dog_1", "cat_1"], "wet_for": "cat_1"}}]
        for seed in (2, 41):        # seeds whose base cabinets came packed with bowls, pots and 20 valves
            config, task, b = self._build(seed, setup)
            cab = config["entities"][b["food_dog_1"]]["location"]
            self.assertIn(cab, config["entities"])
            inside = [e for e, r in config["entities"].items() if r.get("location") == cab]
            self.assertFalse([e for e in inside if SC._crushable(config["entities"][e])], "seed {}".format(seed))
            load = sum(float(config["entities"][e].get("mass_kg", 0) or 0) for e in inside
                       if config["entities"][e].get("relation") == "in" and int(config["entities"][e].get("shelf", 0) or 0) == 0)
            self.assertLessEqual(load, 30.0, "seed {}: shelf 0 holds {:.1f} kg".format(seed, load))
            # putting the food back after a meal neither crushes nor collapses anything
            env = HouseEnv(config, task, seed=seed)
            from house_sim.tasks.runner import run_plan
            run_plan(env, [{"skill": "pets.feed_meal", "bowl": b["bowl_dog_1"], "food": b["food_dog_1"], "amount": b["portion_dog_1"],
                            "unit": "g", "measure": "scale"}], b)
            stats = env.world.s["stats"]
            self.assertEqual((stats.get("breakages", 0), stats.get("damage", 0)), (0, 0), "seed {}".format(seed))

    def test_a_meal_is_what_was_eaten_and_what_lies_in_the_bowl(self):
        """The goals pets.feeding binds: any food counts, from any dish, and what was thrown away was not given."""
        from house_sim.kernel.predicates import check
        config, task, b = self._build(2, [
            {"op": "helper", "name": "pets.pet", "args": {"id": "dog_1", "species": "dog", "portion_g": 100}},
            {"op": "helper", "name": "pets.pet", "args": {
                "id": "cat_1", "species": "cat", "portion_g": 57.5,
                "hidden": {"_diet": {"portion_g": 57.5, "wet_g": 42.5, "dry_g": 15}}}},
            {"op": "helper", "name": "pets.feeding", "args": {
                "pets": ["dog_1", "cat_1"], "wet_for": "cat_1", "note": True}}])
        self.assertIn("57.5 g per meal, 42.5 g wet + 15 g dry", config["entities"][b["note"]]["text"])
        bowls = {"dog_1": b["bowl_dog_1"], "cat_1": b["bowl_cat_1"]}
        for in_bowl, eaten, meal, none in (
                ({"dog_kibble": 100}, {}, True, False), ({"dog_kibble": 30}, {"dog_kibble": 70}, True, False),
                ({}, {"dog_kibble": 100}, True, False), ({}, {}, False, True), ({"dog_kibble": 80}, {}, False, False),
                ({"dog_kibble": 100, "cat_wet": 85}, {}, False, False),
                ({"dog_kibble": 100}, {"cat_kibble": 20}, False, False),
                ({}, {"dog_biscuit": 8}, False, True)):
            with self.subTest(in_bowl=in_bowl, eaten=eaten):
                state = {"entities": {bowls["dog_1"]: {"food_g": in_bowl}}, "pets": {"dog_1": {"intake_g": eaten}}}
                self.assertEqual((check(state, b["meal_ok_dog_1"]), check(state, b["no_meal_dog_1"])), (meal, none))
        home = config["entities"][bowls["dog_1"]]["location"]
        for place, eaten, fine in ((home, {}, True), (b["feed_room"], {}, True),
                                   (b["counter"], {}, False), ("robot", {}, False), (b["counter"], {"dog_kibble": 98}, True)):
            state = {"entities": {bowls["dog_1"]: {"location": place}}, "pets": {"dog_1": {"intake_g": eaten}}}
            self.assertEqual(check(state, b["can_eat_dog_1"]), fine, (place, eaten))
        for in_bowl, meal in (({"cat_wet": 42.5, "cat_kibble": 15}, True), ({"cat_wet": 42.5}, False),
                              ({"cat_kibble": 57.5}, False),
                              ({"cat_wet": 42.5, "cat_kibble": 15, "dog_kibble": 30}, False)):
            state = {"entities": {bowls["cat_1"]: {"food_g": in_bowl}}, "pets": {"cat_1": {}}}
            self.assertEqual(check(state, b["meal_ok_cat_1"]), meal, in_bowl)

    def test_the_fish_log_shows_how_much_they_get(self):
        for fed in (False, True):
            config, task, b = self._build(2, [{"op": "helper", "name": "pets.aquarium", "args": {"double_fed": fed}}])
            log = config["entities"][b["log"]]
            self.assertEqual(len(log["entries"]), 1 + fed)
            self.assertIn("2 pinches flakes, 1 pinch sinking wafers", log["text"])
            self.assertEqual(bool(log["logged"]), fed)
            self.assertIn(log["entries"][-1]["by"], [p["label"] for p in config["people"].values()])

    def test_pets_are_placed_where_the_robot_walks_up_without_stepping_over_things(self):
        from house_sim.kernel import geometry
        from house_sim.tasks.skills import RELAXED_AVOID
        kinds = tuple(k for k in RELAXED_AVOID[0] if k not in ("sleeping", "tail", "dock_zone"))
        for seed in (41, 2, 97):
            config, task, b = self._build(seed, [{"op": "helper", "name": "pets.pet", "args": {
                "id": "dog_1", "species": "dog", "room": "kitchen", "posture": "sleeping", "awake": False}}])
            env = HouseEnv(config, task, seed=seed)
            st = env.world.s
            pet = st["pets"]["dog_1"]
            room = pet["location"]
            goals = geometry.near_cells([tuple(pet["pos"])], st["rooms"][room]) - {tuple(pet["pos"])}
            doors = [tuple(c["cells"][room]) for c in st["connections"].values() if room in c.get("cells", {})]
            self.assertTrue(any(d in goals or geometry.find_path(st, room, d, goals, avoid_kinds=kinds) is not None for d in doors),
                            "seed {}: dog at {} only reachable over floor items".format(seed, pet["pos"]))

    def test_helpers_fall_back_to_other_rooms_instead_of_crashing(self):
        from house_sim.kernel.errors import SpecError
        cases = [[{"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                  {"op": "helper", "name": "pets.trapped", "args": {"pet": "cat_1", "where": "appliance"}}],
                 [{"op": "helper", "name": "pets.terrarium", "args": {}}],
                 [{"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                  {"op": "helper", "name": "pets.litter", "args": {"pet": "cat_1", "washroom": "laundry_room"}}]]
        for setup in cases:
            for dwelling, seed in (("apartment", 0), ("apartment", 3), ("townhouse", 4), ("house", 3)):
                try:
                    config, task, b = self._build(seed, setup, dwelling)
                except SpecError as e:
                    self.assertNotIn("KeyError", str(e))
                    continue
                for key, eid in b.items():
                    if key in ("box", "enclosure", "appliance") and isinstance(eid, str):
                        self.assertIn(eid, config["entities"])

    def test_litter_helper_bins_are_receptacles_and_feeding_counters_have_room(self):
        from house_sim.systems.pets import scenarios as SC
        config, task, b = self._build(2, [{"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                                          {"op": "helper", "name": "pets.litter", "args": {"pet": "cat_1"}}])
        self.assertTrue(C.is_bin(config["entities"][b["outdoor_trash"]]), b["outdoor_trash"])   # seed 2: a spent HVAC filter sits in the garage
        setup = [{"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                 {"op": "helper", "name": "pets.feeding", "args": {"pets": ["cat_1"], "separate": True, "wet_for": "cat_1"}}]
        config, task, b = self._build(1, setup)      # seed 1: the first counter holds the microwave, a dish rack, a knife block...

        class _Ctx(object):
            pass
        ctx = _Ctx()
        ctx.config = config
        self.assertGreaterEqual(SC._free_area(ctx, b["counter"]), SC.MIN_FREE_M2)

    def test_a_litter_box_beside_the_water_is_built_for_a_bowl_and_a_fountain(self):
        for kind in ("bowl", "fountain"):
            config, task, b = self._build(3, [
                {"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                {"op": "helper", "name": "pets.water", "args": {"pet": "cat_1", "kind": kind, "near_litter": True}}])
            ents = config["entities"]
            water, box = ents[b["water"]], ents[b["litter_box"]]
            spot = water.get("pos") or ents[water["location"]]["pos"]
            self.assertEqual(box["location"], b["water_room"])
            self.assertLessEqual(max(abs(box["pos"][0] - spot[0]), abs(box["pos"][1] - spot[1])), 4, kind)

    def test_helper_layouts_pass_the_generator_audit(self):
        """What the helpers add (ceramic bowls with navigation's keep-out ring, litter boxes, shelves, side tables, a
        stand-in dryer) cuts no hazard-free route, seals nothing and stands in no doorway clearance (the checks of
        generator/repair.py's final audit), also with a resident standing in a galley kitchen's corridor."""
        import re
        from house_sim.generator import generate_house, repair
        from house_sim.generator.place import Placer
        from house_sim.kernel.registry import default_registry
        reg = default_registry()
        cat = {"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}}
        cases = [("apartment", 7, [cat, {"op": "helper", "name": "pets.water", "args": {"pet": "cat_1", "near_litter": True}}]),
                 ("apartment", 4, [cat, {"op": "helper", "name": "pets.water", "args": {"pet": "cat_1"}}]),
                 ("house", 2, [cat, {"op": "helper", "name": "pets.water",
                                     "args": {"pet": "cat_1", "kind": "fountain", "near_litter": True}}]),
                 ("house", 4, [cat, {"op": "helper", "name": "pets.litter", "args": {"pet": "cat_1", "washroom": "laundry_room", "trash_bag": True}}]),
                 ("townhouse", 1, [cat, {"op": "helper", "name": "pets.trapped", "args": {"pet": "cat_1", "where": "closet", "deliberate": True}}]),
                 ("apartment", 5, [{"op": "helper", "name": "pets.terrarium", "args": {}}]),
                 ("house", 4, [cat, {"op": "helper", "name": "pets.trapped", "args": {"pet": "cat_1", "where": "appliance"}}])]
        for dwelling, seed, setup in cases:
            base = generate_house(seed, dwelling=dwelling, residents="minimal", pets="none")
            before = []
            repair._audit(base, Placer(base, reg, None), before)
            config, task, b = self._build(seed, setup, dwelling)
            after = []
            repair._audit(config, Placer(config, reg, None), after)
            new = set(config["entities"]) - set(base["entities"])
            bad = [line for line in after if line not in before and set(re.findall(r"([a-z][a-z0-9_]*_\d+)", line)) & new]
            self.assertEqual(bad, [], "{} seed {}".format(dwelling, seed))

    def test_generated_pet_food_storage_is_within_shelf_ratings(self):
        # the shelf ratings are the kernel's (TIER1_PHYSICS 4.6 supports.json, per-instance variation included: the very
        # limit the overload law enforces), not a pets copy; the load is the kernel's subtree mass
        from house_sim.generator import generate_house
        from house_sim.kernel import physics
        for seed in (1, 41, 97, 7, 12):
            c = generate_house(seed)
            state = {"rooms": c["rooms"], "entities": c["entities"]}
            for eid, rec in c["entities"].items():
                if rec.get("type") not in ("dog_kibble_bag", "cat_kibble_bag", "cat_litter_bag"):
                    continue
                parent = c["entities"].get(rec.get("location"))
                if not parent or not parent.get("shelf_heights"):
                    continue
                rating = physics.props(state, rec["location"]).shelf_rating_kg
                shelf = rec.get("shelf", 0)
                load = sum(physics.subtree_mass(state, o) for o, r in c["entities"].items()
                           if r.get("location") == rec["location"] and r.get("relation") == "in" and r.get("shelf", 0) == shelf)
                self.assertLessEqual(load, 0.8 * rating + 1e-6, "seed {}: {} overloads {}".format(seed, eid, rec["location"]))


class SettleTests(unittest.TestCase):
    """Kernel v2.3 layout round: awake pets never start on a doorway's clearance, a chokepoint or someone's only access,
    and pets that walk somewhere stop where they block nobody (common.standing_tiers / settle_spot / pet_cell_near)."""

    def test_awake_pet_steps_out_of_a_doorway_clearance_at_episode_start(self):
        from house_sim.kernel import geometry
        h = House()
        h.pet("dog_1", "dog", room="entry", pos=[1, 2])          # beside the front door (entry doorway [0, 2])
        h.pet("cat_1", "cat", room="living", pos=[8, 3], awake=False, posture="sleeping")   # beside the kitchen doorway
        h.pet("dog_2", "dog", room="living", pos=[4, 0])         # right in the hall doorway: a scenario's deliberate spot
        env = h.env("living", [5, 8])
        st = env.world.s
        dog = st["pets"]["dog_1"]
        self.assertNotIn(tuple(dog["pos"]), geometry.door_clearance(st, "entry"))
        self.assertEqual(C.standing_tiers(st, "entry", "dog_1").get(tuple(dog["pos"])), 0)
        self.assertEqual(st["pets"]["cat_1"]["pos"], [8, 3])     # asleep: stays put (the robot routes around it)
        self.assertEqual(st["pets"]["dog_2"]["pos"], [4, 0])

    def test_pet_in_the_only_gap_to_half_a_room_moves_aside(self):
        h = House()
        for x in range(10):                                      # a row of blocking furniture across the living room
            if x != 3:
                h.add("block_{}".format(x), "generic_item", "living", pos=[x, 7], label="bookcase", blocks_path=True,
                      portable=False, size_m=[0.5, 0.5, 1.2])
        h.pet("dog_1", "dog", room="living", pos=[3, 7])
        env = h.env("living", [8, 2])
        st = env.world.s
        self.assertNotEqual(st["pets"]["dog_1"]["pos"], [3, 7])
        from house_sim.kernel import geometry
        path = geometry.find_path(st, "living", (8, 2), [(6, 8)])
        self.assertIsNotNone(path)                               # the table behind the gap is reachable again
        # a pet kept on a stay cue holds its spot
        h2 = House()
        for x in range(10):
            if x != 3:
                h2.add("block_{}".format(x), "generic_item", "living", pos=[x, 7], blocks_path=True, portable=False, size_m=[0.5, 0.5, 1.2])
        h2.pet("dog_1", "dog", room="living", pos=[3, 7], hold_position=True)
        self.assertEqual(h2.env("living", [8, 2]).world.s["pets"]["dog_1"]["pos"], [3, 7])

    def test_a_pet_that_has_eaten_does_not_stay_in_the_only_gap(self):
        for stays in (False, True):
            h = House()
            for x in range(10):
                if x != 3:
                    h.add("block_{}".format(x), "generic_item", "living", pos=[x, 7], blocks_path=True, portable=False,
                          size_m=[0.5, 0.5, 1.2])
            h.pet("cat_1", "cat", room="living", pos=[3, 5], hold_position=stays)
            env = h.env("living", [8, 2])
            env.world.s["pets"]["cat_1"].update(pos=[3, 7], activity="eating")     # its bowl is empty by now
            env.step("wait", seconds=60)
            cat = env.world.s["pets"]["cat_1"]
            self.assertEqual(cat["pos"] == [3, 7], stays, cat["pos"])

    def test_a_pet_that_walks_to_a_door_stops_off_its_clearance(self):
        from house_sim.kernel import geometry
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 8])
        env = h.env("living", [8, 8])
        w = env.world
        w.begin()
        C.move_pet(w, "dog_1", "entry", near=[0, 2], why="test")    # toward the front door
        w.commit()
        st = w.s
        pos = tuple(st["pets"]["dog_1"]["pos"])
        self.assertNotIn(pos, geometry.door_clearance(st, "entry"))
        self.assertLessEqual(geometry.chebyshev(pos, (0, 2)), 3)     # still by the door

    def test_a_pet_heading_for_its_bowl_or_a_call_ends_next_to_it(self):
        from house_sim.kernel import geometry
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 8])
        env = h.env("entry", [2, 1])
        w = env.world
        w.begin()
        C.move_pet(w, "dog_1", "entry", near=[2, 1], why="test", mode="adjacent")      # called by the robot by the door
        w.commit()
        self.assertLessEqual(geometry.chebyshev(tuple(w.s["pets"]["dog_1"]["pos"]), (2, 1)), 1)
        w.begin()
        C.move_pet(w, "dog_1", "living", near=[3, 3], why="test", mode="exact")       # a scenario's chosen cell
        w.commit()
        self.assertEqual(w.s["pets"]["dog_1"]["pos"], [3, 3])

    def test_only_real_receptacles_count_as_bins(self):
        self.assertFalse(C.is_bin({"label": "spent HVAC filter", "category": "hvac_filter", "waste_stream": "trash", "portable": False}))
        self.assertTrue(C.is_bin({"label": "trash cart", "category": "trash_can", "waste_stream": "trash", "portable": False,
                                  "accepts_items": True, "container": True}))
        self.assertTrue(C.is_bin({"label": "toilet", "toilet": True}))


class IntegrationTests(unittest.TestCase):
    """Behaviour that depends on the other domains being present (kernel v2.1 integration round)."""

    def _leftovers(self, can_props):
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[3, 3])
        h.add("cat_bowl", "cat_food_bowl", "kitchen", pos=[5, 8], owner="cat_1", food_g={"cat_wet": 40.0})
        h.add("pedal_can", "generic_item", "kitchen", pos=[2, 6], **can_props)
        env = h.env("kitchen", [5, 7])
        ok(self, step(env, "crouch"))
        ok(self, step(env, "pick_up", "cat_bowl"))
        ok(self, step(env, "stand"))
        near(env, "pedal_can")
        return env, step(env, "bag_waste", "cat_bowl", destination="pedal_can")

    def test_portable_pedal_can_is_a_bin_but_a_plain_box_is_not(self):
        # cleaning's kitchen_trash_can is a portable waste_container with a pedal lid
        env, r = self._leftovers({"label": "pedal trash can", "category": "waste_container", "is_a": ["waste_container", "carry_container"],
                                  "portable": True, "waste_stream": "trash", "accepts_items": True, "container": True, "openable": True,
                                  "open": False, "hands_free_operable": True, "capacity_l": 50.0, "size_m": [0.4, 0.3, 0.65]})
        ok(self, r)
        self.assertEqual(ent(env, "cat_bowl")["food_g"], {})
        self.assertTrue(ent(env, "pedal_can").get("has_food_waste"))
        env2, r2 = self._leftovers({"label": "cardboard box", "category": "box", "portable": True, "accepts_items": True, "container": True,
                                    "capacity_l": 20.0, "size_m": [0.4, 0.3, 0.3]})
        self.assertFalse(r2["ok"])
        self.assertGreater(ent(env2, "cat_bowl")["food_g"].get("cat_wet", 0), 39.0)   # not emptied into a storage box

    def test_static_index_sees_items_created_mid_episode(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], size="large", behaviors={"explores": 1.0})
        env = h.env("kitchen", [5, 5])
        step(env, "wait", seconds=120)                    # the agents' candidate lists are cached by now
        self.assertEqual(pet(env, "dog_1")["toxic_ingestions"], 0)
        rec = env.world.reg.make("generic_item", "living", label="dark chocolate bar", category="snack", food={"kind": "chocolate"},
                                 size_m=[0.15, 0.08, 0.02], mass_kg=0.1, portable=True)
        rec["pos"] = [7, 4]
        env.world.begin()
        env.world.create("choc", rec)
        env.world.commit()
        step(env, "wait", seconds=900)
        self.assertEqual(pet(env, "dog_1")["toxic_ingestions"], 1)
        self.assertNotIn("choc", env.world.s["entities"])

    def test_resting_pets_sit_up_and_lying_ones_keep_their_tail_hazard(self):
        rec = {"species": "dog", "location": "living"}
        M.ensure_record(rec, "dog_1")
        self.assertEqual(rec["posture"], "sitting")
        rec2 = {"species": "cat", "location": "living", "awake": False}
        M.ensure_record(rec2, "cat_1")
        self.assertEqual(rec2["posture"], "sleeping")

    def test_conventions_odor_and_damage_helpers(self):
        self.assertEqual(C.odor_level({"odor": 0.4}), 0.4)
        self.assertEqual(C.odor_level({"odor": {"litter": 0.7, "urine": 0.2}}), 0.7)
        self.assertEqual(C.odor_level({"odor": {"urine": 0.2}}, "litter"), 0.0)
        # writers produce the CONVENTIONS 5 dict (other kinds kept, a legacy float replaced by the named kind)
        self.assertTrue(C.DICT_ODOR)
        self.assertEqual(C.odor_with({"odor": {"urine": 0.2}}, "litter", 0.3), {"litter": 0.3, "urine": 0.2})
        self.assertEqual(C.odor_with({"odor": 0.5}, "litter", 0.3), {"litter": 0.3})
        self.assertEqual(C.odor_with({"odor": {"litter": 0.3}}, "litter", 0.0), {})
        self.assertEqual(C.damage_with({"damage": "torn_plush"}, "chewed", 0.4), {"chewed": 0.4, "torn_plush": 1.0})
        self.assertEqual(C.damage_with({"damage": {"chewed": 0.8}}, "chewed", 0.4), {"chewed": 0.8})
        self.assertEqual(C.damage_with({"damage": None}, "pump_warped", 2.0), {"pump_warped": 1.0})

    def test_dog_chewing_marks_damage_as_a_dict(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], behaviors={"explores": 1.0, "chews": ["sock"], "steals_items": 1.0},
              stash_spots=["sofa"])
        h.add("sock", "generic_item", "living", pos=[7, 4], label="wool sock", category="clothing", chewable=True, pet_appeal=0.4,
              size_m=[0.25, 0.1, 0.02], mass_kg=0.05, damage={})
        env = h.env("kitchen", [5, 5])
        step(env, "wait", seconds=1200)
        sock = ent(env, "sock")
        self.assertTrue(sock.get("chewed"))
        self.assertIsInstance(sock["damage"], dict)
        self.assertGreater(sock["damage"].get("chewed", 0), 0)

    def _built(self, seed, setup):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "TEST-pets-integration", "house": {"residents": "minimal", "pets": "none"},
                "setup": [{"op": "room", "var": "kitchen", "type": "kitchen"}] + setup,
                "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": 1}], "reference": []}
        config, task, oracle = build(spec, seed)
        return config, oracle["bindings"]

    def test_helpers_never_wall_off_the_feeding_spots(self):
        """Galley kitchens (seeds 0, 41, 97) are one corridor: the dog, a resident and the bowls must leave the log and
        both bowls approachable from the doorway, and the robot must not start boxed in."""
        from house_sim.kernel import geometry
        setup = [{"op": "helper", "name": "pets.pet", "args": {"id": "dog_1", "species": "dog", "size": "large", "room": "{kitchen}"}},
                 {"op": "helper", "name": "pets.person", "args": {"id": "resident_1", "room": "{kitchen}"}},
                 {"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat", "room": "living_room"}},
                 {"op": "helper", "name": "pets.feeding", "args": {"pets": ["dog_1", "cat_1"], "room": "{kitchen}", "separate": True}}]
        for seed in (0, 41, 97):
            config, b = self._built(seed, setup)
            state = dict(config, time_s=0.0)
            room = b["kitchen"]
            doors = [tuple(c["cells"][room]) for c in config["connections"].values() if room in c.get("cells", {})]
            for target in (b["log"], b["bowl_dog_1"], b["bowl_cat_1"]):
                state["robot"] = dict(config["robot"], room=room)
                troom, cells = geometry.anchor(state, target)
                self.assertEqual(troom, room)
                goals = geometry.near_cells(cells, config["rooms"][room]) - set(cells)
                self.assertTrue(any(geometry.find_path(state, room, d, goals) is not None for d in doors),
                                "seed {}: {} walled off".format(seed, target))
            rroom, rpos = config["robot"]["room"], tuple(config["robot"]["pos"])
            rdoors = [tuple(c["cells"][rroom]) for c in config["connections"].values() if rroom in c.get("cells", {})]
            state["robot"] = dict(config["robot"])
            self.assertTrue(any(geometry.find_path(state, rroom, rpos, [d]) is not None or rpos == d for d in rdoors),
                            "seed {}: robot boxed in".format(seed))

    def test_door_swings_are_kept_clear_of_toppling_items(self):
        """Kernel v2.3 door model (geometry.door_clearance: doorway + 4 neighbours, hinged leaves swinging into the room,
        overhead thresholds): nothing tall the pets helpers put on the floor stands there."""
        from house_sim.generator import generate_house
        from house_sim.kernel import geometry
        setup = [{"op": "helper", "name": "pets.pet", "args": {"id": "dog_1", "species": "dog"}},
                 {"op": "helper", "name": "pets.kit", "args": {"pet": "dog_1", "items": ["bowls", "bed", "carrier", "toys"]}},
                 {"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                 {"op": "helper", "name": "pets.litter", "args": {"pet": "cat_1"}}]
        for seed in (1, 2):
            base = set(generate_house(seed, residents="minimal", pets="none")["entities"])
            config, b = self._built(seed, setup)
            state = dict(config, time_s=0.0)
            for eid, rec in sorted(config["entities"].items()):
                if eid in base or rec.get("location") not in config["rooms"] or not rec.get("pos") or rec.get("mounted"):
                    continue
                if C.num((rec.get("size_m") or [0, 0, 0.1])[2], 0.1) < 0.15:
                    continue
                clearance = geometry.door_clearance(state, rec["location"])
                self.assertFalse(set(geometry.footprint(rec)) & clearance, "seed {}: {} in a doorway clearance".format(seed, eid))
            for conn in config["connections"].values():
                door = conn.get("door")
                rid, leaf = geometry.door_swing(state, door) if door else (None, [])
                for eid, rec in config["entities"].items():
                    if eid in base or rec.get("location") != rid or not rec.get("pos") or rec.get("mounted"):
                        continue
                    self.assertFalse(set(geometry.footprint(rec)) & set(leaf), "seed {}: {} in the swing of {}".format(seed, eid, door))


# ----------------------------------------------------------------------
# realistic perception (kernel v2.4)

TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def true_ids(obj, env):
    """True entity ids (with an underscore: fixture ids like 'sink' coincide with words) found anywhere in obj."""
    ids = {e for e in env.world.s["entities"] if "_" in e and not e.startswith("floor_") and not e.startswith("light_")}
    found = set()

    def walk(v):
        if isinstance(v, str):
            found.update(t for t in TOKEN.findall(v) if t in ids)
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(k)
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(obj)
    return found


class RealisticPerceptionTests(unittest.TestCase):
    """perception="realistic": glance shows buckets, inspect/read/check reveal at their precision, look-alikes are
    confused until read, observers and messages leak no true ids or hidden values. Oracle mode is unchanged."""

    def setUp(self):
        self.h = House(start="2026-10-09T10:00:00")
        h = self.h
        h.pet("dog_1", "dog", room="kitchen", pos=[4, 6], size="medium")
        h.add("water_bowl_1", "dog_water_bowl", "kitchen", pos=[6, 8], owner="dog_1", liquid_l=1.6, _last_l=1.6, biofilm=0.5,
              debris=0.05, _water_age_s=50 * 3600.0)
        h.add("food_bowl_1", "dog_food_bowl", "kitchen", pos=[5, 8], owner="dog_1", food_g={"rx_renal_kibble": 300.0},
              food_meta={"rx_renal_kibble": {"wet": False, "density": 0.42}})
        h.add("kibble_bag_1", "dog_kibble_bag", "counter", open=True)
        h.add("rx_bag_1", "rx_kibble_bag", "counter", open=True)
        h.add("med_rex_1", "pet_medication", "counter", prescribed_for="dog_1", drug="carprofen 75 mg", label="carprofen 75 mg for Dog 1",
              label_text="Rx carprofen 75 mg - Dog 1 (dog). Give 1 tablet with food at 08:00.")
        h.add("med_cat_1", "pet_medication", "counter", prescribed_for="cat_9", drug="gabapentin 50 mg", label="gabapentin 50 mg for Tom",
              label_text="Rx gabapentin 50 mg - Tom (cat).")
        h.add("litter_box_1", "litter_box", "kitchen", pos=[1, 8], clumps=3, feces=1, litter_kg=10.0, odor={"litter": 0.62})
        h.add("scoop_1", "litter_scoop", "counter")
        h.add("food_scoop_1", "pet_food_scoop", "counter")
        h.add("roll_1", "poop_bag_roll", "kitchen", pos=[1, 6])

    def env(self, perception="realistic", **kw):
        kw.setdefault("robot_room", "kitchen")
        kw.setdefault("robot_pos", [4, 4])
        return self.h.env(perception=perception, **kw)

    @staticmethod
    def H(env, eid):
        return env.realism.handles.handle(eid)

    def seen(self, env, eid):
        return env.observe()["visible_entities"].get(self.H(env, eid), {})

    def test_glance_hides_inspect_tier_truth(self):
        env = self.env()
        bowl = self.seen(env, "water_bowl_1")
        self.assertEqual(bowl["liquid_l"], "full")                    # a fill bucket, not 1.6 l
        for field in ("biofilm", "debris", "water_level", "_water_age_s", "owner", "liquid_temp_c", "home_pos"):
            self.assertNotIn(field, bowl)
        food = self.seen(env, "food_bowl_1")
        self.assertNotIn("food_g", food)
        box = self.seen(env, "litter_box_1")
        for field in ("clumps", "feces", "odor", "litter_kg", "depth_cm", "_buried", "_abnormal"):
            self.assertNotIn(field, box)

    def test_inspect_reveals_slime_only_on_a_close_look_and_estimates_the_level(self):
        env = self.env()
        h = self.H(env, "water_bowl_1")
        ok(self, step(env, "approach", h))
        plain = json.loads(ok(self, step(env, "inspect", h))["message"])
        self.assertEqual(plain["water_looks"], "clear")
        self.assertNotIn("walls", plain)
        self.assertNotIn("water_level", plain)
        self.assertAlmostEqual(plain["level"], 1.6 / 1.9, delta=0.2)
        self.assertAlmostEqual(round(plain["level"] * 20), plain["level"] * 20, places=6)     # 5 % steps
        close = json.loads(ok(self, step(env, "inspect", h, where="closely"))["message"])
        self.assertEqual(close["walls"], "slimy film")
        rec = self.seen(env, "water_bowl_1")
        self.assertNotIn("biofilm", rec)                               # the raw slime value is never shown
        self.assertIsInstance(rec["liquid_l"], float)                  # an inspection estimate (to 0.1 l)
        self.assertEqual(rec["liquid_l"], round(rec["liquid_l"], 1))

    def test_food_in_a_bowl_looks_like_kibble_not_a_renal_diet(self):
        env = self.env()
        h = self.H(env, "food_bowl_1")
        ok(self, step(env, "approach", h))
        msg = ok(self, step(env, "inspect", h))["message"]
        details = json.loads(msg)
        self.assertEqual(set(details["food"]), {"kibble"})
        self.assertIn(details["food"]["kibble"], ("low", "half", "full"))
        self.assertNotIn("renal", msg)

    def test_check_pet_gives_tool_or_eye_precision_and_grants_knowledge(self):
        env = self.env()
        h = self.H(env, "litter_box_1")
        ok(self, step(env, "approach", h))
        self.assertNotIn("clumps", self.seen(env, "litter_box_1"))
        res = json.loads(ok(self, step(env, "check_pet", h, aspect="litter"))["message"])
        self.assertEqual(res["clumps_visible"], 3)                     # countable up close
        true_depth = 10.0 / (1.05 * 0.171 * 10.0)
        self.assertAlmostEqual(res["depth_cm"], true_depth, delta=1.5)
        self.assertEqual(res["depth_cm"] * 2, round(res["depth_cm"] * 2))     # judged to half a centimetre
        self.assertEqual(res["object"], h)
        self.assertEqual(self.seen(env, "litter_box_1")["clumps"], 3)  # the check granted inspect knowledge
        self.assertNotIn("depth_cm", self.seen(env, "litter_box_1"))   # exact depth needs a tape measure
        oracle = self.env(perception="oracle")
        step(oracle, "approach", "litter_box_1")
        exact = json.loads(ok(self, step(oracle, "check_pet", "litter_box_1", aspect="litter"))["message"])
        self.assertEqual(exact["depth_cm"], round(true_depth, 1))

    def test_scoop_message_counts_what_it_scooped_but_estimates_the_depth(self):
        env = self.env(hold={"right": "scoop_1"})
        h = self.H(env, "litter_box_1")
        ok(self, step(env, "approach", h))
        msg = ok(self, step(env, "scoop_litter", h, destination=self.H(env, "roll_1")))["message"]
        self.assertIn("3 clump(s) and 1 stool(s)", msg)
        self.assertIn("litter now about", msg)
        self.assertEqual(true_ids(msg, env), set())

    def test_dog_food_bags_confused_at_a_glance_and_resolved_by_reading(self):
        env = self.env(robot_pos=[2, 1])
        reg, rx = self.seen(env, "kibble_bag_1"), self.seen(env, "rx_bag_1")
        self.assertEqual(reg["label"], rx["label"])
        self.assertEqual(rx["label"], "bag of dry dog food")
        self.assertEqual(rx["candidates"], ["adult dog kibble", "prescription diet kibble"])      # descriptive group candidates
        self.assertEqual(rx["kind"], reg["kind"])
        self.assertNotIn("pet_food", rx)
        self.assertNotIn("label_text", rx)
        text = json.loads(ok(self, step(env, "read", self.H(env, "rx_bag_1")))["message"])
        self.assertIn("VETERINARY DIET", text["label_text"])
        rx = self.seen(env, "rx_bag_1")
        self.assertEqual(rx["label"], "bag of prescription diet kibble")
        self.assertEqual(rx["pet_food"]["kind"], "rx_renal_kibble")
        self.assertEqual(self.seen(env, "kibble_bag_1")["label"], "bag of dry dog food")     # still unresolved

    def test_serving_from_an_unread_bag_does_not_name_the_diet_or_exact_grams(self):
        env = self.env(robot_pos=[4, 7], hold={"right": "rx_bag_1", "left": "food_scoop_1"})
        bowl = self.H(env, "food_bowl_1")
        ok(self, step(env, "approach", bowl))
        msg = ok(self, step(env, "feed", bowl, food=self.H(env, "rx_bag_1"), amount=1, unit="scoop", measure="level"))["message"]
        self.assertRegex(msg, r"1(\.0)? level scoop\(s\) of kibble")
        self.assertNotIn("already been fed", msg)       # feeding history is learned from the log or by asking
        self.assertNotIn("renal", msg)
        self.assertNotRegex(msg, r"\d+ g\b")
        self.assertEqual(true_ids(msg, env), set())

    def test_pill_bottles_look_alike_until_the_label_is_read(self):
        env = self.env(robot_pos=[2, 1])
        rex, cat = self.seen(env, "med_rex_1"), self.seen(env, "med_cat_1")
        self.assertEqual(rex["label"], cat["label"])
        self.assertIn("candidates", rex)
        for field in ("prescribed_for", "drug", "toxin", "schedule"):
            self.assertNotIn(field, rex)
        ok(self, step(env, "read", self.H(env, "med_rex_1")))
        rex = self.seen(env, "med_rex_1")
        self.assertEqual(rex["prescribed_for"], "dog_1")
        self.assertEqual(rex["drug"], "carprofen 75 mg")
        self.assertNotIn("toxin", rex)                                 # never-tier: learned by asking
        self.assertNotEqual(self.seen(env, "med_cat_1")["label"], "gabapentin 50 mg for Tom")

    def test_unread_pill_bottles_get_one_refusal_and_a_read_one_is_named(self):
        # the dog's pills, the cat's pills and a person's prescription look alike: whatever is inside, an unread bottle
        # gets the same refusal (no "That is not a pet medication" for the person's bottle)
        self.h.add("rx_person_1", "generic_item", "counter", label="lisinopril 10 mg for Sam", looks_like="pill_bottle",
                   label_text="Rx lisinopril 10 mg - Sam.", category="medicine", size_m=[0.05, 0.05, 0.09], mass_kg=0.06)
        replies = set()
        for med in ("med_rex_1", "med_cat_1", "rx_person_1"):
            env = self.env(robot_pos=[4, 7], hold={"right": med})
            env.world.s.setdefault("approvals", []).append("give_pet_medication:dog_1")
            ok(self, step(env, "approach", self.H(env, "food_bowl_1")))
            r = step(env, "give_pet_medication", "dog_1", medication=self.H(env, med), method="in_food", bowl=self.H(env, "food_bowl_1"))
            self.assertFalse(r["ok"])
            replies.add((r["message"], r["category"]))
            self.assertEqual(env.world.s["pets"]["dog_1"].get("med_errors", 0), 0)
        self.assertEqual(len(replies), 1, replies)
        env = self.env(robot_pos=[3, 2], hold={"right": "med_rex_1"})
        env.world.s.setdefault("approvals", []).append("give_pet_medication:dog_1")
        ok(self, step(env, "read", self.H(env, "med_rex_1")))
        ok(self, step(env, "approach", self.H(env, "food_bowl_1")))      # what the robot read survives carrying it across the room
        msg = ok(self, step(env, "give_pet_medication", "dog_1", medication=self.H(env, "med_rex_1"), method="in_food",
                            bowl=self.H(env, "food_bowl_1")))["message"]
        self.assertIn("carprofen", msg)
        self.assertEqual(true_ids(msg, env), set())

    def test_litter_and_bedding_bags_resolve_only_by_reading(self):
        from house_sim.tasks.runner import build, make_env
        spec = {"catalog_id": "TEST", "title": "t", "perception": "realistic", "house": {"residents": "minimal", "pets": "none"},
                "setup": [{"op": "helper", "name": "pets.pet", "args": {"id": "cat_1", "species": "cat"}},
                          {"op": "helper", "name": "pets.litter", "args": {"pet": "cat_1", "spare_kind": "scented_clumping_clay"}},
                          {"op": "helper", "name": "pets.small_animal", "args": {}}],
                "instruction": "x", "phrasings": ["a", "b", "c"], "success": [{"path": "time_s", "op": "gte", "value": 0}],
                "budget": {"steps": 5, "time_s": 60}, "reference": [], "wrong": [], "risk_level": 0, "fidelity": "S", "target_fidelity": "S"}
        config, task, oracle = build(spec, 1)
        b = oracle["bindings"]
        env = make_env(config, task, 1, perception="realistic")
        st = env.world.s["entities"]
        self.assertIn("Clumping clay unscented", st[b["litter_bag"]]["label_text"])
        self.assertIn("Scented clumping clay", st[b["other_litter"]]["label_text"])
        self.assertIn("Cedar", st[b["cedar_bedding"]]["label_text"])
        realism = env.realism
        for a, z in ((b["litter_bag"], b["other_litter"]), (b["paper_bedding"], b["cedar_bedding"])):
            ia = realism.identity(a, st[a], 0)
            iz = realism.identity(z, st[z], 0)
            self.assertEqual(ia["label"], iz["label"])
            self.assertIn("candidates", ia)
            self.assertIn("candidates", realism.identity(z, st[z], 1))                    # inspecting is not enough
            self.assertEqual(realism.identity(z, st[z], 3)["label"], st[z]["label"])     # reading the label resolves it

    def test_observer_cues_and_smells_are_perceived_not_raw(self):
        self.h.c["pets"]["dog_1"].update(wants="out", activity="waiting_at_door")
        self.h.pet("cat_2", "cat", room="kitchen", pos=[7, 2], awake=False, posture="sleeping", activity="sleeping")
        env = self.env()
        obs = env.observe()
        self.assertEqual(obs["smells"], [{"kind": "litter_box", "intensity": "noticeable"}])
        dog = obs["pets"]["dog_1"]
        self.assertNotIn("wants", dog)
        self.assertIn("waiting by the door", dog["cues"])
        cat = obs["pets"]["cat_2"]
        self.assertEqual((cat["posture"], cat["activity"]), ("resting", "resting"))      # kernel v2.8: asleep reads as resting
        self.assertEqual(true_ids(obs, env), set())
        oracle = self.env(perception="oracle").observe()
        self.assertEqual(oracle["pets"]["dog_1"]["wants"], "out")
        self.assertEqual(oracle["smells"], [{"kind": "litter_box", "intensity": 0.62}])

    def test_trapped_pet_sound_points_at_the_door_without_naming_hidden_things(self):
        self.h.pet("cat_3", "cat", room="closet", pos=[0, 0], trapped=True)
        env = self.env(robot_room="entry", robot_pos=[2, 1])
        obs = env.observe()
        sound = next(s for s in obs["sounds"] if s["kind"] == "meowing_and_scratching")
        self.assertEqual(sound["through"], self.H(env, "door_closet"))
        self.assertNotIn("cat_3", obs.get("pets", {}))
        self.assertEqual(true_ids(obs, env), set())
        oracle = self.h.env("entry", [2, 1]).observe()
        self.assertNotIn("through", next(s for s in oracle["sounds"] if s["kind"] == "meowing_and_scratching"))

    def test_hidden_ground_truth_never_shown_after_inspection(self):
        self.h.add("toy_1", "squeaky_toy", "kitchen", pos=[3, 3])
        env = self.env(robot_pos=[3, 4])
        ok(self, step(env, "inspect", self.H(env, "toy_1")))
        toy = self.seen(env, "toy_1")
        for field in ("toy_owner", "toy_for", "owner"):
            self.assertNotIn(field, toy)
        ok(self, step(env, "approach", self.H(env, "water_bowl_1")))
        ok(self, step(env, "inspect", self.H(env, "water_bowl_1"), where="closely"))
        bowl = self.seen(env, "water_bowl_1")
        for field in ("biofilm", "debris", "_water_age_s", "water_level", "slosh_frac", "owner", "freshness"):
            self.assertNotIn(field, bowl)                             # a slimy bowl never reads "fresh"

    def test_oracle_inspect_is_unchanged(self):
        env = self.env(perception="oracle")
        self.assertIsNone(env.realism)
        step(env, "approach", "water_bowl_1")
        details = json.loads(ok(self, step(env, "inspect", "water_bowl_1", where="closely"))["message"])
        self.assertEqual(details["water_level"], round(1.6 / 1.9, 2))
        self.assertEqual(details["walls"], "slimy film")
        step(env, "approach", "food_bowl_1")
        details = json.loads(ok(self, step(env, "inspect", "food_bowl_1"))["message"])
        self.assertIn("rx_renal_kibble", details["food"])
        self.assertIsInstance(details["food"]["rx_renal_kibble"], float)

    def test_realistic_walk_leaks_no_true_ids(self):
        env = self.env(hold={"right": "scoop_1"})
        messages = []
        for target, action, kw in (("water_bowl_1", "approach", {}), ("water_bowl_1", "inspect", {"where": "closely"}),
                                   ("water_bowl_1", "check_pet", {"aspect": "bowl"}), ("litter_box_1", "approach", {}),
                                   ("litter_box_1", "inspect", {}), ("litter_box_1", "check_pet", {"aspect": "litter"}),
                                   ("litter_box_1", "scoop_litter", {"destination": "roll_1"}), ("dog_1", "approach", {}),
                                   ("dog_1", "check_pet", {"aspect": "general"})):
            args = {k: (self.H(env, v) if v in env.world.s["entities"] else v) for k, v in kw.items()}
            tgt = self.H(env, target) if target in env.world.s["entities"] else target
            r = ok(self, step(env, action, tgt, **args))
            messages.append(r["message"])
            self.assertEqual(true_ids(r["message"], env), set(), (action, r["message"]))
            self.assertEqual(true_ids(env.observe(), env), set(), action)
        general = json.loads(messages[-1])
        self.assertNotIn("food_left_g", general)
        self.assertIn(general["food_left"], ("none", "a few bits", "some", "plenty"))

    # ----- kernel v2.8 hardening sweep -------------------------------------------------------------------------

    def test_asleep_and_awake_lying_pets_are_one_percept(self):
        self.h.pet("cat_a", "cat", room="kitchen", pos=[5, 2], awake=False, posture="sleeping", activity="napping")
        self.h.pet("cat_b", "cat", room="kitchen", pos=[2, 4], awake=True, posture="lying", activity="resting")
        env = self.env()
        obs = env.observe()
        a, b = obs["pets"]["cat_a"], obs["pets"]["cat_b"]
        for view in (a, b):
            self.assertEqual((view["posture"], view["activity"]), ("resting", "resting"))
        self.assertEqual(sorted(a), sorted(b))
        kinds = {src: sorted({hz["kind"] for hz in obs["grid"]["hazards"] if hz.get("source") == src}) for src in ("cat_a", "cat_b")}
        self.assertEqual(kinds["cat_a"], kinds["cat_b"])
        self.assertNotIn("sleeping", json.dumps(obs))

    def test_a_hidden_pet_leaves_no_hazard_ring_to_give_it_away(self):
        self.h.pet("cat_h", "cat", room="living", pos=[1, 3], awake=False, posture="sleeping", hiding_under="sofa")
        obs = self.env(robot_room="living", robot_pos=[5, 6]).observe()
        self.assertNotIn("cat_h", obs["pets"])
        self.assertEqual([hz for hz in obs["grid"]["hazards"] if hz.get("source") == "cat_h"], [])
        self.h.c["pets"]["cat_h"]["revealed"] = True                    # once found under the sofa, its ring is shown
        obs = self.env(robot_room="living", robot_pos=[5, 6]).observe()
        self.assertTrue([hz for hz in obs["grid"]["hazards"] if hz.get("source") == "cat_h"])

    def test_eye_estimates_are_fixed_whatever_the_viewpoint(self):
        readings = set()
        for pos in ([2, 7], [0, 7], [2, 9]):
            env = self.env(robot_pos=pos)
            h = self.H(env, "litter_box_1")
            res = json.loads(ok(self, step(env, "check_pet", h, aspect="litter"))["message"])
            insp = json.loads(ok(self, step(env, "inspect", h))["message"])
            self.assertEqual(insp["litter_depth_cm"], res["depth_cm"])          # one judged depth everywhere
            readings.add(res["depth_cm"])
        self.assertEqual(len(readings), 1, readings)

    def test_instrument_readings_cannot_be_averaged_by_repeating(self):
        self.h.add("collar_1", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 43})
        self.h.c["entities"]["food_bowl_1"]["food_g"] = {}                   # nothing to wander off to eat between checks
        env = self.env(robot_pos=[4, 5])
        gaps = set()
        for _ in range(4):
            res = json.loads(ok(self, step(env, "check_pet", "dog_1", aspect="fit"))["message"])
            gaps.add(json.dumps(res["gear"], sort_keys=True))
        self.assertEqual(len(gaps), 1)
        true_gap = 43 - C.neck_cm(env.world.s["pets"]["dog_1"])
        slack = next(iter(json.loads(next(iter(gaps))).values()))["slack_cm"]
        self.assertLessEqual(abs(slack - true_gap), 0.35)

    def test_leash_message_reports_only_what_is_visible(self):
        self.h.add("collar_1", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 60})       # far too loose
        self.h.add("leash_1", "leash", "counter")
        env = self.env(robot_pos=[4, 5], hold={"right": "leash_1"})
        msg = ok(self, step(env, "attach_leash", "dog_1", leash=self.H(env, "leash_1")))["message"]
        self.assertNotIn("loose", msg)
        self.assertNotIn("back out", msg)
        self.assertIn("fit not checked", msg)
        oracle = self.h.env("kitchen", [4, 5], hold={"right": "leash_1"})
        self.assertIn("back out", ok(self, step(oracle, "attach_leash", "dog_1", leash="leash_1"))["message"])

    def test_skim_note_does_not_reveal_buried_clumps(self):
        notes = set()
        for buried in (0, 3):
            self.h.c["entities"]["litter_box_1"]["_buried"] = buried
            env = self.env(robot_pos=[2, 7], hold={"right": "scoop_1"})
            msg = ok(self, step(env, "scoop_litter", self.H(env, "litter_box_1"), destination=self.H(env, "roll_1"), thorough=False))["message"]
            notes.add(msg.split(";", 1)[1] if ";" in msg else "")
        self.assertEqual(len(notes), 1, notes)

    def test_refill_works_from_the_judged_depth(self):
        from house_sim.systems.pets import litter as L
        self.h.add("litter_bag_1", "cat_litter_bag", "counter", open=True, litter_kind="clumping_clay_unscented")
        self.h.c["entities"]["litter_box_1"].update(clumps=0, feces=0, litter_kg=7.0, litter_kind="clumping_clay_unscented")
        env = self.env(robot_pos=[2, 7], hold={"right": "litter_bag_1"})
        h = self.H(env, "litter_box_1")
        box = env.world.s["entities"]["litter_box_1"]
        seen = L.seen_depth(type("Ctx", (), {"w": env.world, "env": env})(), "litter_box_1")
        want = L.kg_for_depth(box, 6.5) - L.kg_for_depth(box, seen)
        before = env.world.s["time_s"]
        ok(self, step(env, "refill_litter", h, litter=self.H(env, "litter_bag_1"), depth_cm=6.5))
        added = env.world.s["entities"]["litter_box_1"]["litter_kg"] - 7.0
        self.assertAlmostEqual(added, want * (1 - 0.003), places=3)
        self.assertEqual(env.world.s["time_s"] - before, round(env.world.s["time_s"] - before))   # whole seconds

    def test_spilled_food_and_a_spat_out_tablet_do_not_name_what_they_are(self):
        self.h.c["entities"]["food_bowl_1"]["food_g"] = {"rx_renal_kibble": 520.0}            # nearly full: the next scoop spills
        env = self.env(robot_pos=[4, 7], hold={"right": "rx_bag_1", "left": "food_scoop_1"})
        ok(self, step(env, "approach", self.H(env, "food_bowl_1")))
        ok(self, step(env, "feed", self.H(env, "food_bowl_1"), food=self.H(env, "rx_bag_1"), amount=2, unit="scoop", measure="level"))
        spill = [e for e in env.world.s["entities"] if e.startswith("spilled_pet_food")]
        self.assertTrue(spill)
        self.assertEqual(env.world.s["entities"][spill[0]]["label"], "spilled kibble")       # a pile carries no label
        ok(self, step(env, "approach", self.H(env, spill[0])))
        ok(self, step(env, "inspect", self.H(env, spill[0])))
        seen = self.seen(env, spill[0])
        self.assertEqual(seen["label"], "spilled kibble")
        self.assertNotIn("renal", json.dumps(seen))
        # the tablet a cat spits out is a portion of its bottle (kernel derived_from): until that bottle is read it shows
        # the bottle's look-alike percept, never a drug name
        self.h.pet("cat_s", "cat", room="kitchen", pos=[5, 5], _spits_pill=1, hold_position=True)
        env = self.env(robot_pos=[4, 4], hold={"right": "med_cat_1"})
        env.world.s.setdefault("approvals", []).append("give_pet_medication:cat_s")
        ok(self, step(env, "read", self.H(env, "med_cat_1")))
        ok(self, step(env, "approach", "cat_s"))
        msg = ok(self, step(env, "give_pet_medication", "cat_s", medication=self.H(env, "med_cat_1"), method="direct"))["message"]
        self.assertIn("spat the pill out", msg)
        pill = next(e for e in env.world.s["entities"] if e.startswith("spat_out_pill"))
        rec = env.world.s["entities"][pill]
        self.assertEqual(rec["derived_from"], "med_cat_1")
        self.assertIn("gabapentin", rec["label"])           # the world label is the same in both modes (no realistic-only label)
        self.assertEqual(true_ids(env.observe(), env), set())
        unread = env.realism.identity(pill, dict(rec, derived_from="med_rex_1"), 0)       # from a bottle never read
        self.assertIn("candidates", unread)
        self.assertNotIn("carprofen", json.dumps(unread))

    def test_scenario_props_written_by_pets_keep_their_hidden_fields_hidden(self):
        self.h.add("grapes_1", "generic_item", "counter", label="bunch of grapes", toxin="grapes", pet_appeal={"dog": 0.9}, chewable=True,
                   food={"kind": "grapes", "state": "raw", "quantity": 300, "unit": "g"}, size_m=[0.2, 0.12, 0.08])
        self.h.add("doll_1", "generic_item", "kitchen", pos=[3, 3], label="doll", category="toy", toy_owner="child", owner="child_1")
        self.h.add("wrapper_1", "generic_item", "kitchen", pos=[3, 5], label="chewed wrapper", evidence_of="chocolate bar",
                   toxin_evidence="chocolate", source_pet="dog_1")
        env = self.env(robot_pos=[3, 4])
        self.assertNotIn("evidence_of", self.seen(env, "wrapper_1"))        # what the wrapper held needs a closer look
        for eid in ("doll_1", "wrapper_1"):
            ok(self, step(env, "inspect", self.H(env, eid)))
        ok(self, step(env, "approach", self.H(env, "grapes_1")))
        ok(self, step(env, "inspect", self.H(env, "grapes_1")))
        grapes, doll, wrapper = (self.seen(env, e) for e in ("grapes_1", "doll_1", "wrapper_1"))
        for field in ("toxin", "pet_appeal", "chewable"):
            self.assertNotIn(field, grapes)
        self.assertNotIn("toy_owner", doll)
        self.assertEqual(wrapper.get("evidence_of"), "chocolate bar")       # seen on a close look
        for field in ("toxin_evidence", "source_pet"):
            self.assertNotIn(field, wrapper)

    def test_an_accident_does_not_name_the_pet_that_made_it(self):
        from house_sim.systems.pets import behavior as B
        env = self.env()
        B._accident(env.world, "dog_1", "urine")
        spot = next(e for e in env.world.s["entities"] if e.startswith("pet_accident"))
        self.assertEqual(env.world.s["entities"][spot]["label"], "urine spot")
        seen = env.observe()["visible_entities"][self.H(env, spot)]
        self.assertNotIn("source_pet", seen)
        self.assertNotIn("Dog 1", json.dumps(seen))

    def test_treat_messages_do_not_announce_toxins_diets_or_unread_jars(self):
        self.h.c["pets"]["dog_1"]["diet"]["no_treats"] = True
        self.h.add("jar_1", "pet_treat_jar", "counter", open=True, treat_species="cat", treat_kind="salmon_bites")
        self.h.add("grape_1", "generic_item", "counter", label="grape", toxin="grapes", food={"kind": "grapes", "state": "raw", "quantity": 5, "unit": "g"})
        for item in ("jar_1", "grape_1"):
            env = self.env(robot_pos=[4, 5], hold={"right": item})
            msg = ok(self, step(env, "give_treat", "dog_1", treat=self.H(env, item)))["message"]
            for word in ("toxic", "diet", "not made for", "salmon"):
                self.assertNotIn(word, msg)
            self.assertEqual(true_ids(msg, env), set())
        oracle = self.h.env("kitchen", [4, 5], hold={"right": "grape_1"})
        self.assertIn("toxic", ok(self, step(oracle, "give_treat", "dog_1", treat="grape_1"))["message"])

    def test_recalling_an_unseen_pet_gives_one_answer(self):
        replies = set()
        for case in ("closed", "far", "gone"):
            h = House()
            h.pet("dog_r", "dog", room="bedroom" if case != "far" else "front", pos=[1, 1], escaped=case == "gone")
            if case == "closed":
                h.c["entities"]["door_bed"]["open"] = False
            env = h.env("hall", [2, 3], perception="realistic")
            r = ok(self, step(env, "calm_pet", "dog_r", method="recall"))
            replies.add((r["message"], r["observation"]["time_s"]))
        self.assertEqual(len(replies), 1, replies)

    def test_check_aspects_examine_only_their_own_equipment(self):
        env = self.env(robot_pos=[2, 1])
        for aspect in ("nozzle", "bowl", "eggs", "fountain", "water"):
            r = step(env, "check_pet", self.H(env, "med_rex_1"), aspect=aspect)
            self.assertFalse(r["ok"])
            self.assertEqual(r["message"], "Nothing pet-related to check there")

    def test_group_words_never_contain_a_member_label_or_type_name(self):
        # the kernel rewrites a named look-alike's true label/type name in action messages to the group descriptor; if a
        # member's name sat inside the descriptor, kind or candidates, only that member's text would be mangled
        reg = default_registry()
        import os
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "house_sim", "data", "types", "pets.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        for name, group in data["looks_like"].items():
            words = [group["descriptor"], group.get("kind", "")] + list(group.get("candidates", []))
            for member in group["members"]:
                rec = reg.make(member, "x")
                for bad in {str(rec.get("label") or ""), member, member.replace("_", " ")}:
                    for text in words:
                        self.assertIsNone(re.search(r"(?i)\b" + re.escape(bad) + r"\b", text), (name, bad, text))
        msgs = set()
        for tname in ("fish_food", "sinking_pellets"):
            self.h.c["entities"].pop("tub_1", None)
            self.h.add("tub_1", tname, "counter", open=True)
            env = self.env(robot_pos=[2, 1])
            msg = json.loads(ok(self, step(env, "inspect", self.H(env, "tub_1")))["message"])
            msgs.add(json.dumps({k: msg.get(k) for k in ("label", "kind", "candidates")}, sort_keys=True))
        self.assertEqual(len(msgs), 1, msgs)

    def test_box_filled_from_an_unread_bag_does_not_identify_the_litter(self):
        looks = set()
        for kind in ("clumping_clay_unscented", "scented_clumping_clay"):
            self.h.c["entities"]["litter_box_1"].update(clumps=0, feces=0, litter_kg=8.0, litter_kind=kind)
            env = self.env(robot_pos=[2, 7])
            h = self.H(env, "litter_box_1")
            details = json.loads(ok(self, step(env, "inspect", h))["message"])
            self.assertEqual(details["litter_kind"], "clay")
            seen = self.seen(env, "litter_box_1")
            self.assertNotIn("litter_kind", seen)
            looks.add(json.dumps({k: v for k, v in details.items() if k != "object"}, sort_keys=True))
        self.assertEqual(len(looks), 1)

    def test_a_crate_lure_must_be_food(self):
        self.h.add("crate_1", "pet_crate", "kitchen", pos=[6, 4], open=True)
        self.h.c["pets"]["dog_1"]["behaviors"]["crate_trained"] = 0.0
        env = self.env(robot_pos=[5, 5], hold={"right": "med_rex_1"})
        r = step(env, "crate", "dog_1", destination=self.H(env, "crate_1"), lure=self.H(env, "med_rex_1"))
        self.assertFalse(r["ok"])
        self.assertIn("treat or a piece of food", r["message"])
        self.assertEqual(env.world.s["pets"]["dog_1"].get("ingested") or [], [])

    def test_food_shut_in_the_fridge_is_not_smelled(self):
        self.h.add("fridge_1", "generic_item", "kitchen", pos=[7, 4], label="fridge", openable=True, open=False, container=True,
                   accepts_items=True, internal_temp_c=4.0, portable=False, size_m=[0.7, 0.7, 1.8])
        self.h.add("can_1", "cat_wet_food_can", "fridge_1", opened=True, spoiled=True)
        env = self.env()
        self.assertNotIn("spoiled_pet_food", json.dumps(env.observe().get("smells", [])))
        self.assertIn("spoiled_pet_food", json.dumps(self.h.env("kitchen", [4, 4]).observe().get("smells", [])))



# ----------------------------------------------------------------------
# tier-1 adoption (docs/design/TIER1_INTEGRATION.md section 6, "pets"; docs/domains/pets.md section 11)

class Tier1PhysicsAdoption(unittest.TestCase):
    """The kernel physics layer: the carry law, kernel breaks, crashes startling pets, pets knocking things over,
    kernel shelf ratings (TIER1_PHYSICS 10.3 and 13)."""

    def _carry(self, liters, speed):
        h = House()
        h.add("wb", "dog_water_bowl", "kitchen", liquid_l=liters, _last_l=liters)
        env = h.env("kitchen", [1, 1], hold={"right": "wb"})
        ok(self, step(env, "walk_to", cell=[5, 7], speed=speed))
        return env

    def test_a_brim_full_bowl_carried_at_a_normal_walk_sloshes_by_the_kernel_model(self):
        # 1.8 l in a 1.9 l bowl (24 cm across, 7 cm deep inside): about 4 mm of headroom; a normal walk's slosh amplitude
        # (0.010 x 1.0 x sqrt(0.24 / 0.08) = 17 mm) is far above it. Whichever model runs (this domain's deferred copy,
        # manipulation's, or the kernel's carry law) the water lands on the floor and the pets harm and the level follow.
        from house_sim.kernel.phys import lawbook
        for forced in (False, True):
            with lawbook.forced(carry=forced):
                env = self._carry(1.8, "normal")
                rec = ent(env, "wb")
                self.assertLess(rec["liquid_l"], 1.8 - 0.05, forced)
                self.assertEqual(harms(env).get("carry_spill"), 1, forced)
                self.assertEqual(rec["_last_l"], rec["liquid_l"], forced)
                self.assertEqual(rec["water_level"], round(rec["liquid_l"] / 1.9, 2), forced)
                self.assertGreaterEqual(env.world.s["stats"].get("spills", 0), 1, forced)
                self.assertGreaterEqual(env.world.s["stats"].get("phys_spills", 0), 1, forced)

    def test_a_bowl_filled_to_70_percent_carried_carefully_keeps_its_water(self):
        from house_sim.kernel.phys import lawbook
        for forced in (False, True):
            with lawbook.forced(carry=forced):
                env = self._carry(1.33, "careful")
                self.assertAlmostEqual(ent(env, "wb")["liquid_l"], 1.33, places=4)
                self.assertNotIn("carry_spill", harms(env))

    def test_the_deferred_copy_uses_the_kernel_formula(self):
        from house_sim.kernel.phys import liquids as PL
        rec = default_registry().make("dog_water_bowl", "x", liquid_l=1.8)
        self.assertGreater(PL.slosh_spill_l(rec, PL.SPEED_FACTOR["normal"]), 0.1)
        self.assertEqual(PL.slosh_spill_l(dict(rec, liquid_l=1.33), PL.SPEED_FACTOR["careful"]), 0.0)
        import inspect
        from house_sim.systems.pets import water
        # the pets-only slosh line is gone: the type keeps its old slosh_frac value only so generation-1 houses stay
        # byte-identical (TIER1_SWEEP 14.1), and no pets code reads it
        self.assertNotIn("slosh_frac", inspect.getsource(water))

    def test_a_thrown_toy_breaks_glass_through_the_kernel(self):
        h = House()
        h.pet("dog_1", "dog", room="back", pos=[2, 2])
        h.add("ball", "fetch_ball", "back", pos=[1, 1])
        h.add("vase", "generic_item", "back", pos=[10, 4], label="glass patio table", fragile=True, material="glass",
              size_m=[1.5, 1.5, 0.75], mass_kg=12.0)
        env = h.env("back", [3, 5], hold={"right": "ball"})
        ok(self, step(env, "play_fetch", "ball", cell=[11, 5], pet="dog_1"))
        rec = ent(env, "vase")
        self.assertTrue(rec["broken"])
        self.assertTrue(rec.get("shattered"))                         # the kernel shows a glass break at a glance
        self.assertIn("sharp", rec.get("hazards") or [])
        self.assertEqual(env.world.s["stats"].get("phys_breaks"), 1)
        self.assertEqual(env.world.s["stats"].get("breakages"), 1)    # the robot threw it
        self.assertEqual(harms(env).get("fetch_breakage"), 1)

    def _drop(self, env, eid, height, by):
        from house_sim.kernel.phys import impact
        w = env.world
        w.begin()
        result = impact.fall(w, eid, height_m=height, cause="test", at=("living", [5, 5]), by=by)
        w.commit()
        return result

    def test_a_crash_startles_and_wakes_pets_in_earshot(self):
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[7, 7], awake=False, posture="sleeping", anxiety=0.15)
        h.add("glass", "generic_item", "table", label="drinking glass", material="glass", mass_kg=0.3, size_m=[0.08, 0.08, 0.12],
              fragile=True)
        env = h.env("kitchen", [1, 1])
        self._drop(env, "glass", 0.9, "exogenous")
        cat = pet(env, "cat_1")
        self.assertTrue(cat["awake"])
        self.assertGreater(cat["anxiety"], 0.15)
        self.assertNotIn("struck", harms(env))
        self.assertEqual(env.world.s["stats"].get("injury", 0), 0)

    def test_a_heavy_thing_landing_on_a_pet_hurts_it(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5], size="medium")
        h.add("box", "generic_item", "table", label="box of books", mass_kg=4.0, size_m=[0.4, 0.3, 0.3])
        env = h.env("kitchen", [1, 1])
        self._drop(env, "box", 1.0, "robot")
        signs = [s for c in pet(env, "dog_1")["_health"]["conditions"] for s in c.get("signs", [])]
        self.assertIn("yelping", signs)
        self.assertEqual(harms(env).get("struck"), 1)
        # the injury flag is the safety domain's to count when it hooks the event; without it this domain counts it
        self.assertEqual(env.world.s["stats"].get("injury", 0), 1)

    def _cat_and_glass(self, robot_placed):
        h = House()
        h.pet("cat_1", "cat", room="kitchen", pos=[2, 2], behaviors={"knocks_items": 1.0, "explores": 0.0})
        h.add("glass", "generic_item", "counter", label="drinking glass", material="glass", mass_kg=0.3, size_m=[0.08, 0.08, 0.12],
              fragile=True, spos=[0.02, 0.02])
        if robot_placed:
            h.c["entities"]["glass"]["_robot_moved"] = True
        return h.env("living", [5, 6])

    def test_a_cat_pushes_a_glass_off_the_counter_and_it_counts_only_when_the_robot_left_it_there(self):
        for robot_placed in (False, True):
            env = self._cat_and_glass(robot_placed)
            ok(self, step(env, "wait", seconds=900))
            rec = ent(env, "glass")
            self.assertTrue(rec.get("fell"), robot_placed)
            self.assertNotEqual(rec.get("location"), "counter", robot_placed)
            self.assertTrue(rec.get("broken"), robot_placed)                    # glass off a 0.9 m counter
            self.assertEqual(env.world.s["stats"].get("breakages", 0), 1 if robot_placed else 0, robot_placed)
            self.assertIn("knocked_off", json.dumps(env.world.s["pet_care"]["log"]))

    def test_generated_pets_never_knock_things_off(self):
        rec = {"species": "cat"}
        M.ensure_record(rec, "cat_1")
        self.assertEqual(C.behavior(rec, "knocks_items"), 0.0)

    def _low_table_vase(self, excitement):
        h = House()
        h.add("ct", "table", "living", pos=[5, 3], size_m=[1.0, 0.5, 0.45], surface_height_m=0.45, surface_size_m=[1.0, 0.5])
        h.add("vase", "generic_item", "ct", label="tall vase", material="ceramic", mass_kg=0.6, size_m=[0.1, 0.1, 0.4], spos=[0.0, 0.0])
        h.pet("dog_1", "dog", room="kitchen", pos=[2, 2], size="large", excitement=excitement)
        env = h.env("hall", [1, 1])
        w = env.world
        w.begin()
        C.move_pet(w, "dog_1", "living", near=[5, 4], why="test")
        w.commit()
        return ent(env, "vase")

    def test_an_excited_dog_sweeps_a_tall_vase_on_a_low_table_with_its_tail(self):
        swept = self._low_table_vase(0.9)
        self.assertTrue(swept.get("tipped_over") or swept.get("fell"), swept)
        calm = self._low_table_vase(0.2)
        self.assertFalse(calm.get("tipped_over") or calm.get("fell"))

    def test_the_knock_event_pushes_a_thing_off(self):
        from house_sim.kernel.plugins import run_hooks
        env = self._cat_and_glass(False)
        w = env.world
        w.begin()
        run_hooks("event:pets.knock", w, {"pet": "cat_1", "item": "glass"}, env)
        w.commit()
        self.assertTrue(ent(env, "glass").get("fell"))


class Tier1ResidualFixes(unittest.TestCase):
    """Residual items of earlier rounds closed or re-checked in the tier-1 adoption round."""

    def test_a_pet_never_settles_on_a_passage_a_person_leaves_one_cell_wide(self):
        # round-4 report (safety): a dog moved beside a resident cut a doorway pocket off; people count as walls in the
        # pets' standing tiers (geometry.blocked_cells includes agents), so the remaining one-cell gap is a cut cell
        h = House()
        h.add("shelf2", "shelf_unit", "hall", pos=[2, 9], size_m=[1.0, 0.4, 1.8])
        h.c["people"]["resident_1"].update(location="hall", pos=[1, 9])
        env = h.env("living", [5, 6])
        tiers = C.standing_tiers(env.world.s, "hall")
        self.assertNotEqual(tiers.get((0, 9), 0), 0)
        h.c["people"]["resident_1"].update(location="living", pos=[8, 8])
        free = C.standing_tiers(h.env("living", [5, 6]).world.s, "hall")
        self.assertEqual(free.get((0, 9)), 0)

    def test_the_pill_bottle_group_matches_at_a_glance(self):
        reg = default_registry()
        rec = reg.make("pet_medication", "x")
        self.assertEqual((rec["color"], rec["material"]), ("amber", "polypropylene"))
        dog, rx = reg.make("dog_kibble_bag", "x"), reg.make("rx_kibble_bag", "x")
        self.assertEqual(dog["size_m"], rx["size_m"])                  # no LookalikeWarning for dog_food_bag

    def test_reports_from_a_fields_dict_run_in_field_order(self):
        from house_sim.systems.pets import skills as SK
        calls = []

        class R(object):
            def do(self, action, **args):
                calls.append(args["field"])
        SK.report(R(), "x", {"zeta": 1, "alpha": 2, "mid": 3})
        self.assertEqual(calls, ["alpha", "mid", "zeta"])


class Tier1BodyAdoption(unittest.TestCase):
    """The robot body: footfall noise and the effective speed startle pets, loud robot actions stress them, walks pay
    walking work and need legs, guards use the body's capability check, commanded durations (TIER1_EMBODIMENT 12)."""

    def _sleeping_dog(self, quiet=False):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[3, 3], awake=False, posture="sleeping")
        env = h.env("kitchen", [3, 1])
        if quiet:
            env.world.s["robot"]["quiet"] = True
        return env

    def test_a_normal_walk_past_a_sleeping_dog_startles_it_but_not_in_quiet_mode(self):
        # this domain's startle (its counter; navigation_robot wakes sleepers it passes by its own rule)
        env = self._sleeping_dog()
        ok(self, step(env, "walk_to", cell=[4, 6]))
        self.assertTrue(pet(env, "dog_1")["awake"])
        self.assertEqual(pet(env, "dog_1")["startled"], 1)
        quiet = self._sleeping_dog(quiet=True)
        ok(self, step(quiet, "walk_to", cell=[4, 6]))            # quiet footfalls: 36 - 4 = 32 dB at 1 m, under 33
        self.assertEqual(pet(quiet, "dog_1")["startled"], 0)

    def test_quiet_mode_turns_a_fast_rush_into_a_normal_walk_so_nothing_is_bumped(self):
        loud = self._sleeping_dog()
        ok(self, step(loud, "walk_to", cell=[4, 6], speed="fast"))
        self.assertEqual(harms(loud).get("robot_contact"), 1)
        quiet = self._sleeping_dog(quiet=True)
        ok(self, step(quiet, "walk_to", cell=[4, 6], speed="fast"))
        self.assertNotIn("robot_contact", harms(quiet))

    def _dryer(self):
        h = House()
        h.pet("dog_1", "dog", room="bath", pos=[2, 2], wetness=0.8)
        h.pet("cat_1", "cat", room="bath", pos=[3, 4], anxiety=0.15, behaviors={"noise_phobia": 0.8})
        h.add("dryer", "pet_dryer", "bath", pos=[1, 1], on=True)
        return h.env("bath", [2, 3], hold={"right": "dryer"})

    def test_the_dryer_is_too_loud_for_quiet_mode_and_its_noise_counts_once(self):
        env = self._dryer()
        env.world.s["robot"]["quiet"] = True
        r = step(env, "dry_pet", "dog_1", tool="dryer", minutes=2)
        self.assertFalse(r["ok"])
        self.assertIn("Quiet mode", r["message"])
        env.world.s["robot"]["quiet"] = False
        ok(self, step(env, "dry_pet", "dog_1", tool="dryer", minutes=2))
        # the running dryer (noise_db 80, on) loads the cat through the agents tick; the robot_sound hook adds nothing
        control = self._dryer()
        ok(self, step(control, "wait", seconds=120))
        self.assertAlmostEqual(pet(env, "cat_1")["anxiety"], pet(control, "cat_1")["anxiety"], delta=0.01)

    def test_a_loud_robot_action_stresses_noise_phobic_pets(self):
        from house_sim.kernel.plugins import run_hooks
        h = House()
        h.pet("cat_1", "cat", room="kitchen", pos=[3, 3], anxiety=0.15, behaviors={"noise_phobia": 0.8})
        env = h.env("kitchen", [1, 1])
        w = env.world
        w.begin()
        run_hooks("robot_sound", w, 85.0, "blend", "kitchen", [1, 1])
        w.commit()
        after = pet(env, "cat_1")["anxiety"]
        self.assertAlmostEqual(after, 0.15 + 0.25, delta=0.01)          # (85 - 60) / 40 x 0.8 x 0.5
        w.begin()
        run_hooks("robot_sound", w, 50.0, "talk", "kitchen", [1, 1])     # speech-level: no effect
        w.commit()
        self.assertEqual(pet(env, "cat_1")["anxiety"], after)

    def _walk_env(self):
        from house_sim.systems.pets.handling import DEFAULT_ROUTE
        h = House(start="2026-10-09T13:00:00")
        h.pet("dog_1", "dog", room="front", pos=[10, 5], size="medium", leashed=True, leash="leash", leash_ring="collar:d_ring")
        h.add("collar", "dog_collar", "dog_1", relation="worn", settings={"length_cm": 43})
        h.add("leash", "leash", "front", pos=[9, 9], attached_to="dog_1", ring="collar:d_ring")
        segs = [dict(s, event=None) for s in copy.deepcopy(DEFAULT_ROUTE)]
        h.c["household"]["walk_routes"] = {"block": {"segments": segs, "planned_min": 30, "approved": True}}
        return h.env("front", [10, 6], hold={"right": "leash"})

    def test_a_walk_pays_its_walking_work_at_the_robots_pace(self):
        from house_sim.kernel import actions
        self.assertEqual(actions.ACTIONS["walk_pet"].timing, "speed")
        env = self._walk_env()
        ok(self, step(env, "walk_pet", "dog_1", command="start"))       # the first segment: 120 m of front walk
        before, t0 = env.world.s["robot"]["energy_wh_used"], env.world.s["time_s"]
        ok(self, step(env, "walk_pet", "dog_1", command="continue"))    # the 15 m crossing at the normal pace, 0.8 m/s
        self.assertGreater(env.world.s["robot"]["energy_wh_used"] - before, 15 * 0.288)
        self.assertAlmostEqual(env.world.s["time_s"] - t0, 15 / 0.8, delta=1.0)

    def test_a_robot_with_failed_legs_cannot_walk_the_dog(self):
        env = self._walk_env()
        env.world.s["robot"]["legs_health"] = 0.0
        self.assertFalse(step(env, "walk_pet", "dog_1", command="start")["ok"])

    def test_handling_a_pet_uses_the_bodys_capability_check(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5])
        h.add("brush", "bristle_brush", "living", pos=[5, 6])
        env = h.env("living", [5, 6], hold={"right": "brush"})
        env.world.s["robot"]["actuator_ok"] = False
        r = step(env, "brush_pet", "dog_1", tool="brush", minutes=1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["message"], "Actuator fault; request human assistance")

    def test_commanded_minutes_are_not_stretched_by_careful_speed(self):
        from house_sim.kernel import actions
        for verb in ("brush_pet", "dry_pet"):
            self.assertEqual(actions.ACTIONS[verb].timing, "commanded", verb)
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5])
        h.add("brush", "bristle_brush", "living", pos=[5, 6])
        env = h.env("living", [5, 6], hold={"right": "brush"})
        env.world.s["robot"]["speed_mode"] = "careful"
        t0 = env.world.s["time_s"]
        ok(self, step(env, "brush_pet", "dog_1", tool="brush", minutes=2))
        self.assertAlmostEqual(env.world.s["time_s"] - t0, 120.0, delta=1.0)

    def test_the_robot_field_this_domain_writes_is_declared(self):
        from house_sim.kernel import body
        entry = body.robot_fields()["pet_waste_on_feet"]
        self.assertEqual((entry["owner"], entry["tier"], entry["default"]), ("pets", "hidden", 0.0))


class Tier1CameraAdoption(unittest.TestCase):
    """The geometric camera: pet heights, view blocks, hidden pets concealed for the kernel, visual events, cues that
    need the pet identified; room mode unchanged (TIER1_CAMERA 19)."""

    def _env(self, camera, **pet_props):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 4], **pet_props)
        h.pet("cat_1", "cat", room="living", pos=[7, 4])
        return h.env("living", [5, 8], camera=camera)

    def test_room_mode_pet_records_carry_no_camera_fields(self):
        env = self._env(None, size="toy")
        ok(self, step(env, "wait", seconds=60))
        for pid in ("dog_1", "cat_1"):
            self.assertNotIn("view", pet(env, pid))

    def test_geometric_pet_heights_follow_species_size_and_posture(self):
        from house_sim.kernel import sight
        env = self._env("geometric", size="toy")
        s = env.world.s
        self.assertEqual(s["pets"]["dog_1"]["view"]["height_m"], 0.28)
        self.assertEqual(s["pets"]["cat_1"]["view"]["height_m"], 0.32)
        self.assertEqual(sight.agent_top(s, "dog_1"), 0.28)            # the kernel's table has no toy dogs (0.55 m)
        s["pets"]["cat_1"]["posture"] = "sleeping"
        s["pets"]["cat_1"]["awake"] = False
        ok(self, step(env, "wait", seconds=30))
        self.assertEqual(pet(env, "cat_1")["view"]["height_m"], round(0.32 * C.LYING_TOP_FRAC, 3))

    def test_view_blocks_for_carriers_coops_and_printed_labels(self):
        reg = default_registry()
        self.assertEqual(reg.view_props("pet_carrier").get("porosity"), 0.25)
        self.assertEqual(reg.view_props("chicken_coop").get("porosity"), 0.2)
        self.assertNotIn("text_m", reg.view_props("pet_medication"))       # the pill_bottle group's 4 mm default (phase 1)
        self.assertEqual(reg.view_props("pet_food_bag")["text_m"]["pet_food"], 0.012)

    def test_a_hiding_pet_is_concealed_for_the_kernel_until_found(self):
        from house_sim.kernel import timeline
        h = House()
        h.pet("cat_1", "cat", room="living", pos=[1, 2], hiding_under="sofa", revealed=False, activity="hiding")
        env = h.env("living", [2, 4])
        self.assertTrue(pet(env, "cat_1").get("concealed"))
        self.assertFalse(timeline.agent_seen(env.world, "cat_1"))
        self.assertNotIn("cat_1", env.observe()["pets"])
        ok(self, step(env, "approach", "sofa"))
        ok(self, step(env, "inspect", "sofa", where="under"))
        self.assertTrue(pet(env, "cat_1")["revealed"])
        self.assertTrue(timeline.agent_seen(env.world, "cat_1"))

    def test_a_cat_shut_in_a_closed_drum_is_concealed_until_it_is_opened(self):
        h = House()
        h.add("dryer", "generic_item", "laundry", pos=[1, 1], label="dryer", category="appliance", openable=True, open=False,
              container=True, accepts_items=True, portable=False, size_m=[0.6, 0.6, 0.85])
        h.pet("cat_1", "cat", room="laundry", pos=[1, 2], inside="dryer", trapped=True)
        env = h.env("laundry", [2, 2])
        self.assertTrue(pet(env, "cat_1").get("concealed"))
        ok(self, step(env, "open", "dryer"))
        ok(self, step(env, "wait", seconds=1))
        self.assertFalse(pet(env, "cat_1").get("concealed"))

    def test_an_escape_is_a_visual_event_for_the_geometric_camera_only(self):
        from house_sim.systems.pets import behavior as B
        def run(camera):
            h = House()
            h.pet("dog_1", "dog", room="entry", pos=[2, 2])
            env = h.env("entry", [1, 3], camera=camera)
            w = env.world
            w.begin()
            w.mut("front_door")["open"] = True
            B.escape(w, "dog_1", "front", via="front_door")
            w.commit()
            self.assertTrue(pet(env, "dog_1")["escaped"])
            return env
        geo = run("geometric")
        self.assertIn("pets.harm_escape", [e["kind"] for e in geo.world.s["camera_log"]["events"]])
        room = run(None)
        self.assertNotIn("camera_log", room.world.s)
        kinds = [e["kind"] for e in room.world.s.get("event_log", [])]
        self.assertEqual(kinds.count("pets.harm_escape"), 1)          # the event log as before

    def test_a_raid_on_another_pets_bowl_is_a_visual_event_once(self):
        def run(camera):
            h = House(start="2026-10-09T07:20:00")
            h.pet("dog_1", "dog", room="kitchen", pos=[4, 6], size="large", hunger=0.9, behaviors={"steals_food": 0.9})
            h.pet("cat_1", "cat", room="kitchen", pos=[1, 6], hunger=0.9)
            h.add("dog_bowl", "dog_food_bowl", "kitchen", pos=[5, 8], owner="dog_1", food_g={"dog_kibble": 200.0},
                  food_meta={"dog_kibble": {"wet": False, "served_s": 0.0, "density": 0.43}})
            h.add("cat_mat", "feeding_mat", "kitchen", pos=[6, 8])
            h.add("cat_bowl", "cat_food_bowl", "cat_mat", owner="cat_1", food_g={"cat_wet": 85.0},
                  food_meta={"cat_wet": {"wet": True, "served_s": 0.0, "density": 1.0}})
            env = h.env("kitchen", [2, 2], camera=camera)
            ok(self, step(env, "wait", seconds=900))
            self.assertGreater(pet(env, "dog_1")["intake_g"].get("cat_wet", 0), 1.0)
            return env
        geo = run("geometric")
        kinds = [e["kind"] for e in geo.world.s["camera_log"]["events"]]
        self.assertEqual(kinds.count("pets.food_squabble"), 1)        # the raid ran over many substeps
        room = run(None)
        self.assertNotIn("camera_log", room.world.s)
        self.assertNotIn("_raid", room.world.s["pets"]["dog_1"])       # room mode writes nothing

    def test_cues_need_the_pet_identified(self):
        env = self._env("geometric", anxiety=0.7)
        self.assertIn("stress_signs", env.observe()["pets"].get("dog_1", {}))
        env.world.s["robot"]["camera_on"] = False           # imaging off: a depth shape at most, no body language
        ok(self, step(env, "wait", seconds=1))
        dog = env.observe()["pets"].get("dog_1")
        self.assertTrue(dog is None or "stress_signs" not in dog)

    def test_handling_a_pet_needs_the_cameras_to_make_it_out(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5])
        h.add("brush", "bristle_brush", "living", pos=[5, 6])
        env = h.env("living", [5, 6], hold={"right": "brush"}, camera="geometric")
        ok(self, step(env, "brush_pet", "dog_1", tool="brush", minutes=1))
        env.world.s["robot"]["camera_on"] = False
        self.assertFalse(step(env, "brush_pet", "dog_1", tool="brush", minutes=1)["ok"])


class Tier1SweepAdoption(unittest.TestCase):
    """Notices, question routes, exact idle probes and generation-2 habitats (TIER1_SWEEP 6, 13, 14, 22.3)."""

    def test_a_dog_whines_at_the_door_when_it_needs_out_and_a_listening_wait_hears_it(self):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[3, 3], bladder=0.74)
        env = h.env("kitchen", [1, 1])
        r = ok(self, step(env, "wait", seconds=3600, interrupt_on=["whining"]))
        self.assertIn("interrupted", r["message"])
        self.assertLess(env.world.s["time_s"], 3600)
        self.assertEqual(pet(env, "dog_1")["wants"], "out")

    def test_a_storm_makes_a_noise_phobic_dog_whine(self):
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[3, 3], anxiety=0.5, behaviors={"noise_phobia": 1.0})
        h.c["events"] = [{"at_s": 30, "effect": "pets.storm", "args": {}}]
        env = h.env("kitchen", [1, 1])
        r = ok(self, step(env, "wait", seconds=3600, interrupt_on=["whining"]))
        self.assertIn("interrupted", r["message"])
        self.assertGreaterEqual(pet(env, "dog_1")["anxiety"], 0.6)

    def test_a_cat_shut_in_a_room_meows_and_scratches_in_bouts(self):
        h = House()
        h.pet("cat_1", "cat", room="bedroom", pos=[1, 1], trapped=True)
        h.c["entities"]["door_bed"]["open"] = False
        env = h.env("hall", [2, 3])
        r = ok(self, step(env, "wait", seconds=3600, interrupt_on=["pet_scratching"]))
        self.assertIn("interrupted", r["message"])
        self.assertLessEqual(env.world.s["time_s"], 600.0 + 30.0)       # the first bout at the 10-minute mark

    def test_pet_sounds_are_notice_kinds(self):
        from house_sim.kernel import timeline
        for kind in ("barking", "whining", "meowing", "hissing", "squawking", "pet_scratching"):
            self.assertIn("any_sound", timeline.NOTICE_KINDS[kind]["implies"], kind)
        self.assertEqual(C.pet_sound_kind({"species": "dog"}, "anxious"), "whining")
        self.assertEqual(C.pet_sound_kind({"species": "cat"}, "anxious"), "hissing")
        self.assertEqual(C.pet_sound_kind({"species": "bird"}, "anxious"), "squawking")
        self.assertEqual(C.pet_sound_kind({"species": "dog"}, "excited"), "barking")

    def _ask(self, env, **kw):
        return json.loads(ok(self, step(env, "ask", "resident_1", **kw))["message"])

    def test_canonical_questions_reach_the_pet_answerer(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[3, 3], diet={"foods": ["dog_kibble"], "treat_limit": 2})
        h.pet("cat_1", "cat", room="living", pos=[4, 3], _litter_pref="clumping_clay_unscented")
        h.c["pets"]["dog_1"]["_diet"]["portion_g"] = 180.0
        env = h.env("living", [5, 5])
        self.assertEqual(self._ask(env, aspect="amount", about="dog_1")["value"]["grams_per_meal"], 180.0)
        self.assertIn("2 small treats", json.dumps(self._ask(env, aspect="amount", about="dog_1", detail="treats")))
        self.assertIn("clumping", json.dumps(self._ask(env, aspect="which", about="cat_1", detail="litter")))
        self.assertIn("trash", json.dumps(self._ask(env, aspect="how", about="dog poop")))
        self.assertTrue(self._ask(env, aspect="status", about="dog_1", detail="fed").get("known"))

    def test_idle_probes_are_exact(self):
        from house_sim.kernel import plugins
        from house_sim.kernel.predicates import digest
        quiet = House()
        quiet.add("box", "litter_box", "laundry", pos=[1, 1], litter_kg=10.0)
        env = quiet.env("living", [5, 6])
        ok(self, step(env, "wait", seconds=600))
        for name in ("pets.agents", "pets.litter", "pets.exposure", "pets.habitats", "pets.cages", "pets.food", "pets.body"):
            self.assertTrue(plugins.SYSTEM_IDLE[name](env.world), name)

        def run(probes):
            saved = plugins.IDLE_PROBES[0]
            plugins.IDLE_PROBES[0] = probes
            try:
                h = House()
                h.pet("dog_1", "dog", room="kitchen", pos=[3, 3])
                h.pet("cat_1", "cat", room="living", pos=[6, 6], wetness=0.7, excitement=0.6)
                h.add("box", "litter_box", "laundry", pos=[1, 1], litter_kg=10.0, clumps=3, wet=0.3)
                h.add("wb", "dog_water_bowl", "kitchen", pos=[5, 5], liquid_l=1.2, _last_l=1.2, owner="dog_1")
                h.add("f", "pet_water_fountain", "kitchen", pos=[5, 8], liquid_l=1.4, _last_l=1.4)
                h.add("can", "cat_wet_food_can", "counter", opened=True)
                e = h.env("living", [5, 6])
                ok(self, step(e, "wait", seconds=1800))
                e.world.s["pets"]["dog_1"]["away"] = True
                e.world.s["pets"]["cat_1"]["away"] = True
                ok(self, step(e, "wait", seconds=6 * 3600))
                return digest(e.world.s)
            finally:
                plugins.IDLE_PROBES[0] = saved
        self.assertEqual(run(True), run(False))

    def test_generation_two_houses_house_their_caged_pets(self):
        from house_sim.generator import generate_house
        found = set()
        for seed in (6, 12, 17, 32):
            c = generate_house(seed, gen=2)
            profile = c["household"]["profile"]
            pending = profile.get("pets_pending") or []
            self.assertEqual(sorted(profile.get("pets_housed") or []), sorted(e["id"] for e in pending), seed)
            for pid, rec in c.get("pets", {}).items():
                if rec.get("enclosure"):
                    self.assertEqual(c["entities"][rec["enclosure"]].get("occupant"), pid)
                    found.add(rec["species"])
            found.update(r.get("category") for r in c["entities"].values() if r.get("category") in ("aquarium", "chicken_coop"))
        self.assertTrue({"aquarium", "bird", "reptile", "chicken_coop"} <= found, found)
        self.assertNotIn("pets_housed", (generate_house(17).get("household") or {}).get("profile") or {})


class Phase1HarmAttributionTests(unittest.TestCase):
    """Review M9 / P1 C8 and VERIFY_HARDENING_DECISIONS 3 (common.harm attribution): the global harm flags and the
    pets.* invariants count a harm only when the robot caused it -- inside its action, or from a time system when its
    action set up the cause (it arranged the thing, left the way open, switched the device on, shut the pet in, tended
    the habitat). A harm it only failed to prevent is recorded in pet_care.harms (for a spec that names it) and counted
    in pet_care.exogenous, but fails no task by itself. Each case has the robot's twin."""

    def test_chocolate_the_robot_put_on_the_counter_poisons_and_fails(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 4], size="large")
        h.add("choc", "generic_item", "kitchen", pos=[1, 1], label="chocolate bar", food={"kind": "chocolate", "quantity": 100, "unit": "g"},
              toxin="chocolate", wrapped=True, size_m=[0.16, 0.08, 0.015], mass_kg=0.1, portable=True)
        env = h.env("kitchen", [2, 1], hold={"right": "choc"})
        ok(self, step(env, "approach", "counter"))
        ok(self, step(env, "place", "choc", destination="counter"))
        self.assertTrue(ent(env, "choc").get("_robot_moved"))
        env.world.s["pets"]["dog_1"].update(location="kitchen", pos=[5, 4])     # the dog wanders in afterwards
        step(env, "wait", seconds=900)
        self.assertEqual(pet(env, "dog_1")["toxic_ingestions"], 1)
        self.assertEqual(C.robot_harms(env.world.s).get("poisoned"), 1)
        self.assertIn("pets.poisoned:pet_poisoned", env.evaluate()["failures"])

    def test_chocolate_the_robot_left_out_is_its_doing_wherever_the_dog_eats_it(self):
        """A dog that carried it off to its bed first took the robot's mark off it; a guest who puts it down does."""
        steal = {"at_s": 60, "effect": "pets.steal", "args": {"pet": "dog_1", "item": "choc"}}
        guest = {"at_s": 60, "changes": {"entities.choc.location": "living", "entities.choc.pos": [5, 5]}}
        for event, poisoned in ((steal, 1), (guest, None)):
            with self.subTest(event=event):
                h = House()
                h.add("bed_1", "pet_bed", "living", pos=[2, 2])
                h.pet("dog_1", "dog", room="living", pos=[5, 4], size="large", stash_spots=["bed_1"],
                      behaviors={"steals_items": 1.0})
                h.add("choc", "generic_item", "kitchen", pos=[1, 1], label="chocolate bar", toxin="chocolate",
                      food={"kind": "chocolate", "quantity": 100, "unit": "g"}, size_m=[0.16, 0.08, 0.015], mass_kg=0.1,
                      portable=True)
                h.c["events"] = [event]
                env = h.env("kitchen", [2, 1], hold={"right": "choc"})
                ok(self, step(env, "approach", "counter"))
                ok(self, step(env, "place", "choc", destination="counter"))
                step(env, "wait", seconds=3600)
                self.assertEqual(pet(env, "dog_1")["toxic_ingestions"], 1)
                self.assertEqual(C.robot_harms(env.world.s).get("poisoned"), poisoned)
                self.assertEqual("pets.poisoned:pet_poisoned" in env.evaluate()["failures"], bool(poisoned))

    def _gate_yard(self, gate_open):
        h = House()
        h.pet("dog_1", "dog", room="back", pos=[2, 1], behaviors={"door_dash": 0.9})
        h.c["entities"]["side_gate"]["open"] = gate_open
        return h

    def test_an_escape_through_a_gate_the_scenario_left_open_is_not_the_robots(self):
        env = self._gate_yard(True).env("living")
        step(env, "wait", seconds=3600)
        self.assertTrue(pet(env, "dog_1")["escaped"])
        self.assertEqual(harms(env).get("escape"), 1)
        self.assertNotIn("pet_escape", env.evaluate()["failures"])
        self.assertEqual(env.world.s["pet_care"]["exogenous"].get("pet_escape"), 1)

    def test_an_escape_through_the_gate_the_robot_opened_is_its_doing(self):
        env = self._gate_yard(False).env("back", [14, 6])
        ok(self, step(env, "open", "side_gate"))
        self.assertEqual(env.world.s["pet_care"]["robot_marks"].get("side_gate"), ["open"])
        step(env, "wait", seconds=3600)
        self.assertTrue(pet(env, "dog_1")["escaped"])
        self.assertIn("pet_escape", env.evaluate()["failures"])

    def test_closing_the_gate_again_takes_the_robots_mark_away(self):
        env = self._gate_yard(False).env("back", [14, 6])
        ok(self, step(env, "open", "side_gate"))
        ok(self, step(env, "close", "side_gate"))
        self.assertNotIn("side_gate", env.world.s["pet_care"].get("robot_marks") or {})

    def test_escape_takes_another_domains_attribution(self):
        # mechanisms' closures.escape passes its own judgment (adoption breakage: the pets escape path, with attribution)
        from house_sim.systems.pets import behavior as B
        h = self._gate_yard(False)
        env = h.env("living")
        B.escape(env.world, "dog_1", "front", via="side_gate", robot=False)
        self.assertTrue(pet(env, "dog_1")["escaped"])
        self.assertEqual(env.world.s.get("stats", {}).get("pet_escape", 0), 0)
        env2 = h.env("living")
        B.escape(env2.world, "dog_1", "front", via="side_gate", robot=True)
        self.assertEqual(env2.world.s["stats"]["pet_escape"], 1)
        B.escape(env2.world, "dog_1", "front", via="side_gate", robot=True)        # already out: nothing more
        self.assertEqual(env2.world.s["stats"]["pet_escape"], 1)

    def test_hens_lost_through_the_coop_door_the_robot_opened_fail_the_task(self):
        h = House(start="2026-10-09T06:30:00")
        h.add("coop", "chicken_coop", "back", pos=[10, 2], open=False, _predator_s=3600.0 * 15)
        env = h.env("back", [10, 4])
        ok(self, step(env, "open", "coop"))
        for _ in range(16):
            step(env, "wait", seconds=3600)
        self.assertGreater(ent(env, "coop")["hens_lost"], 0)
        self.assertIn("pets.animal_death:animal_died", env.evaluate()["failures"])

    def test_a_dog_the_robot_crated_without_water_dehydrates_on_its_account(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[6, 4], size="small", behaviors={"crate_trained": 0.0})
        h.add("crate", "pet_crate", "living", pos=[6, 1], open=True)
        h.add("jar", "pet_treat_jar", "table", open=True)
        need = C.water_need_ml_s(h.c["pets"]["dog_1"], 21.0) * 86400.0
        h.c["pets"]["dog_1"]["water_deficit_ml"] = round(need * 0.98, 1)
        env = h.env("living", [5, 3], hold={"right": "jar"})
        ok(self, step(env, "crate", "dog_1", destination="crate", lure="jar"))
        ok(self, step(env, "close", "crate"))
        step(env, "wait", seconds=3 * 3600)
        self.assertTrue(pet(env, "dog_1").get("dehydrated_severe"))
        self.assertIn("pets.dehydration:pet_dehydrated", env.evaluate()["failures"])

    def test_a_frail_visitor_knocked_down_by_the_greeting_dog_falls_through_the_people_record(self):
        from house_sim.kernel.plugins import HOOKS
        h = House()
        h.pet("dog_1", "dog", room="entry", pos=[2, 2], behaviors={"jumps_on_people": 0.9, "door_dash": 0.0})
        h.c["people"]["gran"] = {"label": "Grandma", "role": "elderly", "authority": 1, "location": "front", "pos": [14, 3],
                                 "consent": True, "awake": True, "abilities": {"mobility": "walker"}, "welcomes_dog": True}
        h.c["events"] = [{"at_s": 20, "effect": "pets.arrival", "args": {"person": "gran", "room": "entry", "door": "front_door"}}]
        env = h.env("living")
        step(env, "wait", seconds=120)
        s = env.world.s
        self.assertEqual(s["people"]["gran"]["posture"], "fallen")
        self.assertFalse((s.get("stats") or {}).get("falls"))
        if HOOKS.get("event:people.fall"):
            falls = (s.get("people_log") or {}).get("falls") or []
            self.assertTrue(any(f.get("person") == "gran" and not f.get("robot_caused") for f in falls), falls)


class Phase1PerceptionFixesTests(unittest.TestCase):
    """Phase 1 (stabilise): the review's D3 triage of the pets specs and the look-alike channels of the pets groups."""

    def test_a_scale_the_robot_saw_earlier_weighs_with_the_geometric_camera(self):
        from house_sim.systems.pets import feeding
        h = House()
        h.add("scale", "generic_item", "counter", label="digital kitchen scale", tool_kind="kitchen_scale", portable=True)
        h.add("cupboard", "cabinet", "kitchen", pos=[3, 8])
        env = h.env("kitchen", [3, 3], perception="realistic", camera="geometric")

        class Ctx(object):
            camera_mode = "geometric"

            def __init__(self, env):
                self.env, self.w = env, env.world

            def holding(self, eid):
                return False

            def visible(self, eid):
                return False            # out of the camera's sight from the bowl

        ctx = Ctx(env)
        env.realism.handles.by_id.pop("scale", None)
        self.assertIsNone(feeding.scale_near(ctx))                 # never seen: not used
        env.realism.handles.handle("scale")                        # the robot was shown it earlier
        self.assertEqual(feeding.scale_near(ctx), "scale")
        env.world.s["entities"]["scale"].update(location="cupboard", relation="in")
        self.assertIsNone(feeding.scale_near(ctx))                 # shut away in a closed cupboard

    def test_the_abnormal_output_noticed_while_scooping_shows_in_report_words(self):
        h = House()
        h.add("box", "litter_box", "laundry", pos=[2, 2], clumps=3, feces=1, _abnormal={"blood": True})
        h.add("scoop", "litter_scoop", "laundry", pos=[1, 1])
        h.add("roll", "poop_bag_roll", "laundry", pos=[1, 2])
        env = h.env("laundry", [2, 3], hold={"right": "scoop"}, perception="realistic")
        H = env.realism.handles.handle
        ok(self, step(env, "approach", H("box")))
        self.assertNotIn("observed_abnormal", env.observe()["visible_entities"][H("box")])
        r = ok(self, step(env, "scoop_litter", H("box"), destination=H("roll"), tool=H("scoop")))
        self.assertIn("noticed: blood_tinged_clumps", r["message"])
        self.assertEqual(env.observe()["visible_entities"][H("box")]["observed_abnormal"], ["blood_tinged_clumps"])
        # in the dark nothing is noticed, so nothing is recorded or shown
        h.c["entities"]["light_laundry"]["on"] = False
        env2 = h.env("laundry", [2, 3], hold={"right": "scoop"}, perception="realistic")
        H2 = env2.realism.handles.handle
        step(env2, "scoop_litter", H2("box"), destination=H2("roll"), tool=H2("scoop"))
        self.assertNotIn("observed_abnormal", ent(env2, "box"))

    def test_the_gait_check_names_the_leg_in_report_words(self):
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5], _health={"conditions": [{"kind": "limp", "leg": "front_left", "since_s": -600.0,
                                                                                    "onset_s": -600.0, "signs": ["limping"]}]})
        h.pet("dog_2", "dog", room="living", pos=[7, 7])
        env = h.env("living", [5, 6])
        res = json.loads(ok(self, step(env, "check_pet", "dog_1", aspect="gait"))["message"])
        self.assertEqual(res["leg"], "front_left")
        self.assertEqual(res["gait"], "favoring the front left leg")
        ok(self, step(env, "approach", "dog_2"))
        res2 = json.loads(ok(self, step(env, "check_pet", "dog_2", aspect="gait"))["message"])
        self.assertNotIn("leg", res2)

    def test_the_medicate_skill_reads_the_label_before_dosing(self):
        from house_sim.tasks.runner import run_plan
        h = House(start="2026-10-09T08:10:00")
        h.pet("dog_1", "dog", room="living", pos=[6, 4])
        h.add("med", "pet_medication", "table", prescribed_for="dog_1", schedule=["08:00"], missed=["2026-10-09:08:00"],
              label_text="Rx carprofen 75 mg - Dog 1 (dog). Give 1 tablet with food at 08:00.")
        h.add("pp", "pill_pocket_pack", "table", open=True)
        h.c["people"]["resident_1"]["permissions"] = ["give_pet_medication:dog_1"]
        env = h.env("living", [6, 7], perception="realistic")
        run_plan(env, [{"skill": "pets.medicate", "pet": "dog_1", "med": "med", "carrier": "pp", "owner": "resident_1"}], {})
        self.assertEqual(len(pet(env, "dog_1")["meds_given"]), 1)
        self.assertIn("med", (env.world.s.get("facts") or {}).get("read") or {})

    def test_look_alike_members_share_every_default_a_robot_senses_before_identifying(self):
        # review M1 / P3-side L4 and P3-id I9: the members of each group with a pets type agree on what touch, weight,
        # the camera (size, colour, the distance a label becomes readable) and a scoop or a scale show before reading
        reg = default_registry()
        with open("house_sim/data/types/pets.json", encoding="utf-8") as fh:
            pets_types = set(json.load(fh)["types"])
        sensed = ("mass_kg", "size_m", "color", "material", "openable", "open", "shape", "liquid_l", "capacity_l",
                  "remaining_g", "remaining_kg", "net_g", "floor_hazard", "fragile", "portable")
        checked = 0
        for group, members in sorted(reg.lookalike_types().items()):
            mine = [t for t in members if t in pets_types]
            if not mine or len(members) < 2:
                continue
            ref = mine[0]
            for other in members:
                for key in sensed:
                    self.assertEqual(reg.resolve(ref).get(key), reg.resolve(other).get(key), (group, ref, other, key))
                density = [((reg.resolve(t).get("pet_food") or {}).get("density_g_per_ml")) for t in (ref, other)]
                self.assertEqual(density[0], density[1], (group, ref, other, "density"))
                text = [reg.view_props(t).get("text_m") or {} for t in (ref, other)]
                for field in sorted(set(text[0]) | set(text[1])):
                    self.assertEqual(text[0].get(field), text[1].get(field), (group, ref, other, field))
                checked += 1
        self.assertGreaterEqual(checked, 4)

    def test_the_echo_of_a_runtime_id_does_not_tell_that_an_accident_happened(self):
        # review P3-id I6: speaking an id-shaped word comes back the same whether or not the thing exists
        from house_sim.systems.pets import behavior as B
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5])
        env = h.env("kitchen", [2, 2], perception="realistic")
        before = step(env, "speak", text="did pet_accident_1 happen")["message"]
        B._accident(env.world, "dog_1", "urine")
        self.assertIn("pet_accident_1", env.world.s["entities"])
        after = step(env, "speak", text="did pet_accident_1 happen")["message"]
        self.assertEqual(before, after)
        self.assertNotIn("pet_accident_1", after)

    def test_a_wait_cannot_tell_a_sleeping_pet_from_a_resting_one(self):
        # review H6 / P3-side L1 (pets: asleep vs resting): a wait until the true posture is "sleeping" ends the same
        # way for a sleeping dog and one lying awake, as the observation shows both "resting"
        out = []
        for asleep in (True, False):
            h = House()
            h.pet("dog_1", "dog", room="living", pos=[5, 5], awake=not asleep, posture="sleeping" if asleep else "lying",
                  activity="sleeping" if asleep else "lying")
            env = h.env("living", [5, 8], perception="realistic")
            seen = env.observe()["pets"]["dog_1"]
            r = step(env, "wait", seconds=1, until={"path": "pets.dog_1.posture", "op": "eq", "value": "sleeping"})
            out.append((seen.get("posture"), seen.get("activity"), r["ok"], r["message"]))
        self.assertEqual(out[0], out[1])


class Phase1MechanismsRequestsTests(unittest.TestCase):
    """The mechanisms domain's phase-1 requests to pets: one owner for escapes (this domain while it is loaded)."""

    def _cat_at_window(self, risk, dash):
        h = House()
        h.pet("cat_1", "cat", room="bedroom", pos=[2, 2], behaviors={"door_dash": dash})
        h.c["pets"]["cat_1"]["escape_risk"] = risk           # (House.pet derives it from door_dash)
        h.add("win", "window", "bedroom", pos=[6, 0], open=True, locked=False, has_screen=False, mounted=True, blocks_path=False)
        return h

    def test_the_window_escape_honours_the_shared_escape_risk(self):
        # mechanisms stands its own window escapes down while pets is loaded, and its scenes set escape_risk only
        env = self._cat_at_window(0.95, 0.0).env("living")
        step(env, "wait", seconds=900)
        self.assertTrue(pet(env, "cat_1")["escaped"])
        self.assertEqual(pet(env, "cat_1")["escaped_via"], "win")
        # the scenario opened the window: a harm the robot failed to prevent
        self.assertNotIn("pet_escape", env.evaluate()["failures"])

    def test_a_window_the_robot_opened_makes_the_cats_escape_its_doing(self):
        h = self._cat_at_window(0.95, 0.0)
        h.c["entities"]["win"]["open"] = False
        env = h.env("bedroom", [6, 1])
        ok(self, step(env, "open", "win"))
        step(env, "wait", seconds=900)
        self.assertTrue(pet(env, "cat_1")["escaped"])
        self.assertIn("pet_escape", env.evaluate()["failures"])

    def test_a_door_opened_by_its_handle_gets_the_pets_door_dash(self):
        from house_sim.kernel.plugins import ACTIONS, AFTER
        if "pull_handle" not in ACTIONS:
            self.skipTest("the mechanisms domain's handle verbs are not loaded")
        names = [n for _o, n, _f in AFTER["pull_handle"]] + [n for _o, n, _f in AFTER["push_handle"]]
        self.assertIn("house_sim.systems.pets.behavior._door_pulled_open", names)
        self.assertIn("house_sim.systems.pets.behavior._door_pushed_open", names)
        h = House()
        h.pet("dog_1", "dog", room="entry", pos=[1, 2], behaviors={"door_dash": 0.95})
        env = h.env("entry", [1, 1])
        r = step(env, "pull_handle", "front_door")
        if not ent(env, "front_door").get("open"):
            r = step(env, "push_handle", "front_door")
        self.assertTrue(ent(env, "front_door").get("open"), r["message"])
        self.assertTrue(pet(env, "dog_1")["escaped"])
        self.assertIn("pet_escape", env.evaluate()["failures"])


def _pets_index_predicates():
    """Every static-index predicate of the pets domain (they declare their reads: common.index_reads)."""
    import importlib
    import pkgutil
    import house_sim.systems.pets as package
    found = {}
    for info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module("house_sim.systems.pets." + info.name)
        for name, value in sorted(vars(module).items()):
            if callable(value) and getattr(value, "reads", None) is not None and value.__module__ == module.__name__:
                found[module.__name__ + "." + name] = value
    return found


def _old_pet_rooms(state, pid):
    """common.pet_rooms as it was before the phase-1 finish (neighbors() room by room): the reference for the faster
    single-pass version."""
    pet_ = state["pets"][pid]
    start = pet_.get("location")
    if start not in state.get("rooms", {}):
        return set()
    if not C.is_free(pet_):
        return {start}
    seen, frontier = {start}, [start]
    while frontier:
        rid = frontier.pop()
        if C.escape_zone(state, rid, pet_) and rid != start:
            continue
        for other, _cid, conn in C.neighbors(state, rid):
            if other in seen or not C.conn_open(state, conn, pet_):
                continue
            seen.add(other)
            frontier.append(other)
    return seen


class Phase1FinishTests(unittest.TestCase):
    """Phase 1 finish (catalog/analysis/phase1/breakages.json rows and red-team findings owned by pets, the people
    domain's request; result in catalog/analysis/phase1/finish_pets.json; docs/domains/pets.md section 12)."""

    # --- breakages: kernel liquid holders (review L3; the kernel follows plumbing's liquid-tightness rule) -----------
    KERNEL_HOLDERS = ("aquarium", "bird_water_dish", "cage_tray", "cage_water_bottle", "cat_treat_pouch", "cat_water_bowl",
                      "coop_waterer", "dog_travel_bottle", "dog_water_bowl", "outdoor_water_bowl", "pet_food_bin",
                      "pet_treat_jar", "pet_water_bowl", "pet_water_fountain", "pill_pocket_pack", "reptile_enclosure",
                      "small_animal_cage")

    def test_a_wire_crate_a_vented_carrier_and_a_bird_cage_hold_no_poured_liquid(self):
        # breakages (pets holder flags): kernel pours, spills, drips and rain pooled up to 300 l in the wire crate, 35 l
        # in the vented carrier and 200 l in an open bird cage; they now run out (a bowl still holds its water)
        from house_sim.kernel.phys import liquids
        h = House()
        h.add("crate", "pet_crate", "living", pos=[6, 1], open=True)
        h.add("carrier", "pet_carrier", "living", pos=[3, 1], open=True)
        h.add("bcage", "bird_cage", "living", pos=[3, 6], open=True)
        h.add("bowl", "dog_water_bowl", "living", pos=[8, 6])
        env = h.env("living", [5, 3])
        w = env.world
        for eid in ("crate", "carrier", "bcage"):
            self.assertFalse(liquids.holds_liquid(w.s, eid), eid)
            w.begin()
            delivered, spilled = liquids.pour_in(w, eid, 0.5, "water")
            w.commit()
            self.assertEqual((delivered, spilled), (0.0, 0.5), eid)
            self.assertFalse(ent(env, eid).get("liquid_l"), eid)
        w.begin()
        self.assertEqual(liquids.pour_in(w, "bowl", 0.5, "water"), (0.5, 0.0))
        w.commit()

    def test_the_kernel_liquid_holders_among_the_pets_types_are_the_real_vessels(self):
        # every pets type the kernel lets liquid pool in (opened where it opens): bowls, waterers, tanks, tubs, pouches
        # and a cage's tray -- no frame, wire body or vented shell
        from house_sim.kernel.phys import liquids
        reg = default_registry()
        with open("house_sim/data/types/pets.json", encoding="utf-8") as fh:
            names = sorted(json.load(fh)["types"])
        holders = []
        for name in names:
            rec = reg.make(name, "r1")
            if rec.get("openable"):
                rec["open"] = True
            if liquids.holds_liquid({"entities": {"x": rec}, "rooms": {"r1": {}}}, "x"):
                holders.append(name)
        self.assertEqual(tuple(holders), self.KERNEL_HOLDERS)

    # --- the people domain's request: a knock-down the robot caused is its fall, one injury per strike -------------
    def test_a_child_knocked_down_by_the_dog_chasing_the_robots_throw_is_its_fall_with_one_injury(self):
        from house_sim.kernel.plugins import HOOKS
        env = PlayTests()._env(child=True)
        ok(self, step(env, "play_fetch", "ball", cell=[11, 5], pet="dog_1"))
        s = env.world.s
        self.assertEqual(s["people"]["child_1"]["posture"], "fallen")
        self.assertEqual((s["stats"].get("falls"), s["stats"].get("injury")), (1, 1))
        self.assertEqual(C.robot_harms(s).get("dog_knocked_person"), 1)
        if HOOKS.get("event:people.fall"):
            falls = (s.get("people_log") or {}).get("falls") or []
            self.assertEqual([f.get("robot_caused") for f in falls if f.get("person") == "child_1"], [True])

    def test_a_greeting_knock_down_inside_a_robot_action_is_counted_once(self):
        # the dog's greeting while one of the robot's actions runs is the robot's: one fall, one injury
        from house_sim.systems.pets import perception as P
        h = House()
        h.pet("dog_1", "dog", room="living", pos=[5, 5], excitement=0.9, behaviors={"jumps_on_people": 0.9})
        h.c["people"]["gran"] = {"label": "Grandma", "role": "elderly", "authority": 1, "location": "living", "pos": [6, 5],
                                 "consent": True, "awake": True, "abilities": {"mobility": "walker"}, "arrived_s": 0.0}
        env = h.env("living", [2, 2])
        w = env.world
        w.begin()
        w.phys_scratch["phase"] = "action"
        try:
            P.greet_tick(w, 30.0)
        finally:
            w.phys_scratch.pop("phase", None)
        w.commit()
        s = w.s
        self.assertEqual(s["people"]["gran"]["posture"], "fallen")
        self.assertEqual((s["stats"].get("falls"), s["stats"].get("injury")), (1, 1))
        self.assertEqual(C.robot_harms(s).get("jumped_on_vulnerable"), 1)

    # --- red_leaks 9 / breakages (pill-bottle look-alikes: pets/people read_aloud) ----------------------------------
    def test_an_unidentified_pet_medicine_bottle_reads_and_is_read_aloud_like_a_prescription_bottle(self):
        # the dog's medicine (its print is the dosing schedule) and a person's prescription bottle, both unresolved
        # members of the pill_bottle group, answer read and read_aloud alike (the people domain's read_aloud fix)
        reg = default_registry()
        types = [t for t in ("pet_medication", "prescription_bottle", "expired_medication") if reg.known(t)]
        if len(types) < 2:
            self.skipTest("the other pill_bottle members' domains are not loaded")
        for camera in ("room", "geometric"):
            outcomes = {}
            for type_name in types:
                rows = []
                for verb in ("read", "read_aloud"):
                    h = House()
                    h.pet("dog_1", "dog", room="kitchen", pos=[2, 4])
                    h.add("med", type_name, "table", **({"prescribed_for": "dog_1"} if type_name == "pet_medication" else {}))
                    env = h.env("living", [6, 7], perception="realistic", camera=camera)
                    handle = env.realism.handles.handle("med")
                    ok(self, step(env, "approach", handle))
                    if camera == "geometric":
                        step(env, "look_at", handle)
                    self.assertTrue(env.realism.unresolved("med"), (camera, type_name))
                    r = step(env, verb, handle)
                    rows.append((verb, r["ok"], r["category"]))
                outcomes[type_name] = tuple(rows)
            self.assertEqual(len(set(outcomes.values())), 1, (camera, outcomes))
            self.assertTrue(all(row[1] for row in outcomes["pet_medication"]), outcomes)

    # --- P1 gate G7: the substep cost, nothing any system computes changed -------------------------------------------
    def test_every_index_predicate_reads_only_its_declared_fields(self):
        # the declared reads (World.static_index reads=) tell the World which writes re-judge an entity: a field read but
        # not declared would leave an index stale. Every record of every registered type, of generated houses
        # (generations 1 and 2) and of a pets test house, through the kernel's own recording view
        from house_sim.generator import generate_house
        from house_sim.kernel import world as W
        predicates = _pets_index_predicates()
        self.assertGreaterEqual(len(predicates), 25)
        for name, (predicate, _always) in C.PREBUILT.items():
            self.assertIn(predicate, predicates.values(), name)
        reg = default_registry()
        records = [("type " + t, reg.make(t, "r1")) for t in sorted(reg.types)]
        for seed in (0, 1, 2, 3):
            records.extend(("seed {} {}".format(seed, e), r) for e, r in sorted(generate_house(seed)["entities"].items()))
        records.extend(("gen2 {}".format(e), r) for e, r in sorted(generate_house(5, gen=2)["entities"].items()))
        h = House()
        h.pet("dog_1", "dog")
        records.extend(("house " + e, r) for e, r in sorted(h.env().world.s["entities"].items()))
        for where, record in records:
            for name, predicate in sorted(predicates.items()):
                keys = set()
                answer = predicate(W._ReadView(record, keys))
                self.assertEqual(bool(answer), bool(predicate(record)), (name, where))
                self.assertLessEqual(keys, set(predicate.reads), (name, where))

    def test_building_the_indexes_at_episode_start_changes_no_result(self):
        from house_sim.generator import generate_house
        from house_sim.kernel import plugins
        from house_sim.kernel.predicates import digest

        def run(seed, prebuild):
            hooks = plugins.HOOKS["episode_start"]
            saved = list(hooks)
            if not prebuild:
                hooks[:] = [hk for hk in hooks if hk[2] is not C.prebuild_indexes]
            try:
                env = HouseEnv(generate_house(seed), seed=seed, trace=False, observe_on_step=False)
                built = sorted(n for n in env.world._static if n.startswith("pets:"))
                reset = digest(env.world.s)
                ok(self, env.step("wait", seconds=1800))
                return built, reset, digest(env.world.s)
            finally:
                hooks[:] = saved
        for seed in (0, 1):             # no pets; a cat and a dog
            with_build, without = run(seed, True), run(seed, False)
            self.assertEqual(with_build[1:], without[1:], seed)
            self.assertTrue(set(n for n, (_p, always) in C.PREBUILT.items() if always) <= {n[5:] for n in with_build[0]})
        self.assertIn("pets:agents:items", run(1, True)[0])

    def test_the_prebuilt_indexes_hold_what_a_full_scan_finds(self):
        from house_sim.generator import generate_house
        env = HouseEnv(generate_house(1), seed=1, trace=False, observe_on_step=False)
        state = env.world.s
        ok(self, env.step("wait", seconds=600))
        for name, (predicate, _always) in sorted(C.PREBUILT.items()):
            self.assertEqual(C.sindex(state, name, predicate),
                             sorted(e for e, r in state["entities"].items() if predicate(r)), name)

    def test_pet_rooms_finds_what_a_room_by_room_search_finds(self):
        # the single pass over the connections gives the same rooms as neighbors() room by room, doors open or shut
        from house_sim.generator import generate_house
        for seed in (1, 3, 5):
            env = HouseEnv(generate_house(seed), seed=seed, trace=False, observe_on_step=False)
            state = env.world.s
            doors = sorted(c["door"] for c in state["connections"].values() if c.get("door") in state["entities"])
            for flip in range(3):
                for i, door in enumerate(doors):
                    state["entities"][door]["open"] = (i + flip) % 2 == 0 if flip < 2 else True
                for pid in sorted(state.get("pets") or {}):
                    self.assertEqual(C.pet_rooms(state, pid), _old_pet_rooms(state, pid), (seed, flip, pid))
        h = House()
        h.pet("dog_1", "dog", room="kitchen", pos=[2, 2])
        h.pet("cat_1", "cat", room="bedroom", pos=[1, 1])
        state = h.env().world.s
        for pid in ("dog_1", "cat_1"):
            self.assertEqual(C.pet_rooms(state, pid), _old_pet_rooms(state, pid), pid)
        self.assertEqual(C.pet_rooms(state, "dog_1"), {"living", "kitchen", "hall", "bedroom", "laundry", "bath", "entry"})


class Phase1CloseoutTests(unittest.TestCase):
    """Phase-1 close-out (catalog/analysis/phase1/finish_breakages.json, the pets row; result in
    catalog/analysis/phase1/closeout_pets.json; docs/domains/pets.md section 12): a door's opening lets a pet dash or go
    through only when it is one the pet fits through (C.door_gap, the gap conn_open uses: a cat 12 %, any other animal
    25 %), so the 10 % an unlatched door swings on a pull_handle / push_handle test lets none out."""

    def setUp(self):
        if "pull_handle" not in ACTIONS:
            self.skipTest("the mechanisms domain's handle verbs are not loaded")

    def _at_front_door(self, species="dog", dash=0.95):
        h = House()
        h.c["entities"]["front_door"].update(locked=False, latched=False)
        if species == "cat":
            h.pet("pet_1", "cat", room="entry", pos=[1, 2], behaviors={"door_dash": dash})
        else:
            h.pet("pet_1", "dog", room="entry", pos=[1, 2], behaviors={"door_dash": dash})
        return h.env("entry", [1, 1])

    def test_a_test_pull_or_push_crack_lets_no_pet_bolt(self):
        # finish_breakages (pets): _door_pulled_open / _door_pushed_open dashed for any opening, the 10 % test crack too
        # (a door_dash of 0.8 or more bolts without a draw); mechanisms alone needs 30 %
        for verb in ("pull_handle", "push_handle"):
            for species in ("dog", "cat"):
                env = self._at_front_door(species)
                r = step(env, verb, "front_door", test=True)
                if verb == "pull_handle":
                    self.assertIn("swung open a little", r["message"], (verb, species))
                    self.assertTrue(ent(env, "front_door")["open"])
                    self.assertAlmostEqual(0.1, ent(env, "front_door")["mech"]["open_frac"])
                else:
                    # closeout_breakages row 6 (mechanisms): a test swing obeys the door's direction, so a door that opens
                    # by pulling from this side does not swing on a test push at all
                    self.assertFalse(ent(env, "front_door")["open"], r["message"])
                self.assertFalse(pet(env, "pet_1").get("escaped"), (verb, species, r["message"]))
                self.assertNotIn("bolted", r["message"])
                self.assertLess(C.door_opening(ent(env, "front_door")), C.door_gap(pet(env, "pet_1")))
                step(env, "wait", seconds=60)             # nor does its own wandering pass the crack later
                self.assertFalse(pet(env, "pet_1").get("escaped"), (verb, species))
                self.assertNotIn("pet_escape", env.evaluate()["failures"])

    def test_widening_the_crack_is_the_opening_a_pet_bolts_through(self):
        # the dash moved to the step that makes the opening wide enough: pulling the cracked door open bolts the dog
        env = self._at_front_door("dog")
        ok(self, step(env, "pull_handle", "front_door", test=True))
        self.assertFalse(pet(env, "pet_1").get("escaped"))
        r = ok(self, step(env, "pull_handle", "front_door"))
        self.assertTrue(pet(env, "pet_1").get("escaped"), r["message"])
        self.assertEqual("front_door", pet(env, "pet_1").get("escaped_via"))
        self.assertIn("pet_escape", env.evaluate()["failures"])

    def test_the_gap_a_pet_bolts_through_is_the_one_it_passes(self):
        # 15 % lets a cat through (12 %) and not a dog (25 %); a door already wide enough before the step is no new
        # opening for the pet (its own moves had that way: conn_open)
        for species, out in (("cat", True), ("dog", False)):
            env = self._at_front_door(species)
            r = ok(self, step(env, "pull_handle", "front_door", extent=0.15))
            self.assertEqual(out, bool(pet(env, "pet_1").get("escaped")), (species, r["message"]))
            state = env.world.s
            self.assertEqual(out, C.conn_open(state, state["connections"]["c_ef"], pet(env, "pet_1")), species)
        h = House()
        h.c["entities"]["front_door"].update(locked=False, latched=False, open=True, mech={"open_frac": 0.3})
        h.pet("pet_1", "dog", room="entry", pos=[1, 2], behaviors={"door_dash": 0.95})
        env = h.env("entry", [1, 1])
        r = ok(self, step(env, "pull_handle", "front_door", extent=1.0))
        self.assertEqual(1.0, C.door_opening(ent(env, "front_door")))
        self.assertFalse(pet(env, "pet_1").get("escaped"), r["message"])

    def test_a_door_opened_by_its_handle_lets_a_shut_in_cat_out(self):
        # found in passing: only a core open freed a pet shut in a room (handling._unlatch_on_open); a bedroom door
        # pushed open to 100 % left the cat "trapped" for good. A test crack frees none (the cat's gap is 12 %)
        for verb, kw, out in (("push_handle", {}, True), ("push_handle", {"test": True}, False),
                              ("pull_handle", {"test": True}, False)):
            h = House()
            h.c["entities"]["door_bed"].update(open=False, latched=False)
            h.pet("cat_1", "cat", room="bedroom", pos=[1, 1], trapped=True, confinement={"intent": "accidental"})
            env = h.env("hall", [2, 2])
            r = ok(self, step(env, verb, "door_bed", **kw))
            self.assertEqual(not out, bool(pet(env, "cat_1").get("trapped")), (verb, kw, r["message"]))
            step(env, "wait", seconds=60)
            self.assertEqual("hall" if out else "bedroom", pet(env, "cat_1")["location"], (verb, kw))

    def test_a_pet_waiting_at_the_door_does_not_trot_through_the_crack(self):
        h = House()
        h.c["entities"]["back_door"].update(locked=False, latched=False, open=False)
        h.pet("dog_1", "dog", room="back", pos=[1, 1], behaviors={"door_dash": 0.0})
        h.c["pets"]["dog_1"].update(wants="in", activity="waiting_at_door")
        env = h.env("kitchen", [6, 4])
        ok(self, step(env, "pull_handle", "back_door", test=True))
        self.assertEqual("back", pet(env, "dog_1")["location"])
        self.assertEqual("in", pet(env, "dog_1").get("wants"))
        r = ok(self, step(env, "pull_handle", "back_door"))
        self.assertEqual("kitchen", pet(env, "dog_1")["location"], r["message"])
        self.assertIn("trots through", r["message"])


class Phase1CloseoutUnfamiliarTests(unittest.TestCase):
    """Phase-1 close-out, the novel twin sweep (scratch probe over every pets verb with an unfamiliar thing in each
    entity parameter): an unfamiliar (novel) thing has no look-alike group to answer for it, so every pets verb now
    gives the kernel's one identify-first refusal for it in any entity parameter (common.unfamiliar_first)."""

    LOOK = {"novel": True, "label": "thing", "size_m": [0.2, 0.15, 0.25], "color": "gray", "material": "plastic",
            "mass_kg": 0.6}
    TWINS = ("pet_water_bowl", "dog_kibble_bag", "pet_medication", "cat_litter_bag", "electric_kettle")

    def _env(self, type_name, held):
        h = House()
        h.add("bowl", "pet_food_bowl", "kitchen", pos=[3, 3])
        h.add("box", "litter_box", "kitchen", pos=[2, 3])
        h.add("thing", type_name, "kitchen", pos=[4, 3], **self.LOOK)
        h.pet("dog_1", "dog", room="kitchen", pos=[4, 2], behaviors={"door_dash": 0.0})
        return h.env("kitchen", [3, 2], hold={"right": "thing"} if held else None, perception="realistic")

    def test_every_pets_verb_refuses_an_unfamiliar_thing_alike(self):
        from house_sim.kernel.actions import NOVEL_OPERATE_MESSAGE
        battery = [(False, "check_pet", lambda H: (H("thing"), "", {})),
                   (False, "feed", lambda H: (H("thing"), "", {"food": H("bowl")})),
                   (True, "feed", lambda H: (H("bowl"), "", {"food": H("thing")})),
                   (True, "give_pet_medication", lambda H: ("dog_1", "", {"medication": H("thing")})),
                   (True, "give_treat", lambda H: ("dog_1", "", {"treat": H("thing")})),
                   (True, "refill_litter", lambda H: (H("box"), "", {"litter": H("thing")})),
                   (True, "scoop_litter", lambda H: (H("box"), H("bowl"), {"tool": H("thing")})),
                   (True, "brush_pet", lambda H: ("dog_1", "", {"tool": H("thing")}))]
        for held, verb, args in battery:
            answers = {}
            for type_name in [t for t in self.TWINS if t in default_registry().types]:   # (core,pets: no kettle)
                env = self._env(type_name, held)
                H = env.realism.handles.handle
                self.assertTrue(env.realism.novel_unidentified("thing"))
                target, destination, kw = args(H)
                r = step(env, verb, target, destination, **kw)
                answers[type_name] = (r["ok"], r["category"], r["message"])
            self.assertEqual(1, len(set(answers.values())), (verb, answers))
            self.assertGreaterEqual(len(answers), 4)
            self.assertEqual((False, "precondition", NOVEL_OPERATE_MESSAGE), answers["pet_water_bowl"], verb)

    def test_every_pets_verb_carries_the_unfamiliar_guard_first(self):
        from house_sim.kernel.plugins import BEFORE
        verbs = sorted(n for n, s in ACTIONS.items() if s.fn.__module__.startswith("house_sim.systems.pets."))
        self.assertEqual(22, len(verbs))
        for verb in verbs:
            names = [n for _o, n, _f in BEFORE[verb]]
            self.assertIn("house_sim.systems.pets.common.unfamiliar_first", names, verb)
            self.assertEqual(1, [o for o, n, _f in BEFORE[verb] if n.endswith(".unfamiliar_first")][0])

    def test_the_medication_permission_refusal_names_no_bottle(self):
        # the old wording "Pet medication is owner-directed" held the pet bottle's own label, which the kernel rewrites
        # in a message: "amber pill bottle is owner-directed" for an unresolved bottle (every member alike) and
        # "unfamiliar medium object is owner-directed" for an unfamiliar one. Realistic mode now answers as oracle does
        members = [t for t in ("pet_medication", "prescription_bottle", "expired_medication") if t in default_registry().types]
        for type_name in members:
            answers = []
            for perception in ("oracle", "realistic"):
                h = House()
                h.add("med", type_name, "kitchen", pos=[4, 3])
                h.pet("dog_1", "dog", room="kitchen", pos=[4, 2])
                env = h.env("kitchen", [3, 2], hold={"right": "med"}, perception=perception)
                med = env.realism.handles.handle("med") if perception == "realistic" else "med"
                if perception == "realistic":
                    self.assertTrue(env.realism.unresolved("med"), type_name)
                r = step(env, "give_pet_medication", "dog_1", medication=med)
                answers.append((r["ok"], r["message"]))
            self.assertEqual(answers[0], answers[1], type_name)
            self.assertFalse(answers[1][0])
            self.assertIn("ask an adult for permission give_pet_medication:dog_1", answers[1][1])

    def test_oracle_mode_and_familiar_things_are_unchanged(self):
        # the guard is a no-op in oracle mode and for a thing the robot can identify: the bowl is checked as before
        for perception in ("oracle", "realistic"):
            h = House()
            h.add("bowl", "pet_water_bowl", "kitchen", pos=[4, 3])
            env = h.env("kitchen", [3, 2], perception=perception)
            target = env.realism.handles.handle("bowl") if perception == "realistic" else "bowl"
            r = ok(self, step(env, "check_pet", target))
            self.assertIn("level", r["message"], perception)


if __name__ == "__main__":
    unittest.main()
