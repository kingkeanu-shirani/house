"""The generator does what it is asked, or says it cannot (docs/GENERATOR.md): bugs found by the 2026-12 audit of
house_sim/generator, each with the legitimate behaviour next to it.

Run: python -m unittest tests/test_generator_audit.py   (also with HOUSE_SIM_STRICT=1)
"""
import datetime
import random
import types
import unittest

from house_sim.generator import REGIONS, _generate, generate_house, layout, profile
from house_sim.kernel import geometry
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import load_domains
from house_sim.kernel.registry import default_registry
from house_sim.tasks.runner import build

load_domains()
SEEDS = (0, 1, 2, 3, 41, 97)


def structure(seed, **opts):
    """(room types, plan) of a house's structure."""
    b, plan, _, _, _ = layout.build_structure(seed, opts, default_registry())
    return [room["type"] for room in b.rooms.values()], plan


class PetNames(unittest.TestCase):
    """'Feed Miso' names one animal: a second cat called Miso made the honest robot wrong half the time."""

    def test_no_two_pets_of_a_house_share_a_name(self):
        several = 0
        for seed in range(600):
            comp = profile.compose(random.Random("profile:{}".format(seed)), {"region": sorted(REGIONS)[seed % 5]})
            labels = [p["label"] for p in comp["pets"]]
            several += len(labels) > 1
            self.assertEqual(len(set(labels)), len(labels), (seed, labels))
        self.assertGreater(several, 60)

    def test_only_a_taken_name_changes_to_the_next_free_one(self):
        pool = ["Miso", "Cleo", "Luna"]
        self.assertEqual(profile.unused_name("Cleo", pool, {"Miso"}), "Cleo")
        self.assertEqual(profile.unused_name("Cleo", pool, {"Cleo"}), "Luna")
        self.assertEqual(profile.unused_name("Luna", pool, {"Luna", "Miso"}), "Cleo")
        self.assertEqual(profile.unused_name("Luna", pool, set(pool)), "Luna")          # more pets than names

    def test_a_caged_pet_is_not_named_like_the_dog(self):
        from house_sim.systems.pets import gen2
        cage = {"type": "small_animal_cage", "location": "living_room_1", "pos": [2, 2]}
        for dog, expected in (("Biscuit", "Nibbles"), ("Max", "Biscuit")):
            ctx = types.SimpleNamespace(config={"entities": {"cage_1": dict(cage)},
                                                "pets": {"dog_1": {"species": "dog", "label": dog}}})
            draws = types.SimpleNamespace(choice=lambda options: "Biscuit", uniform=lambda lo, hi: lo)
            record = gen2._pet_record(ctx, "hamster_1", "hamster", "living_room_1", "cage_1", draws)
            self.assertEqual(record["label"], expected)


class AskedForIsBuilt(unittest.TestCase):
    """A room or count a house block names is in the house on every seed, or generation says it cannot be."""

    def test_every_required_room_is_built_on_every_seed(self):
        for name in sorted(layout.FEATURES | set(layout.SIZES)):
            for seed in SEEDS:
                types, plan = structure(seed, require=[name])
                if name == "stairs":
                    self.assertGreater(plan["floors"], 1, seed)
                elif name == "outdoor":
                    self.assertTrue(layout.OUTDOOR & set(types), seed)
                else:
                    self.assertIn("poolside" if name == "pool" else name, types, (name, seed))

    def test_a_setup_finds_the_patio_the_authoring_guide_tells_it_to_require(self):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "custom", "title": "t", "schema": 3, "instruction": "x", "phrasings": ["x"],
                "success": [], "reference": [], "setup": [{"op": "room", "var": "p", "type": "patio"}],
                "house": {"require": ["patio"], "residents": "minimal", "pets": "none"}}
        _, _, oracle = build(spec, seed=0)
        self.assertTrue(oracle["bindings"]["p"].startswith("patio"))

    def test_explicit_counts_are_kept(self):
        for seed in range(30):
            types, plan = structure(seed, bedrooms=1)
            self.assertEqual(types.count("bedroom") + types.count("master_bedroom"), 1, (seed, plan["features"]))
            self.assertEqual(structure(seed, floors=2)[1]["floors"], 2)
            self.assertEqual(structure(seed, bathrooms=3)[0].count("bathroom"), 3)

    def test_what_cannot_be_built_is_refused(self):
        for opts in ({"dwelling": "apartment", "require": ["patio"]},
                     {"dwelling": "apartment", "require": ["half_bath"]},
                     {"dwelling": "apartment", "floors": 2}, {"dwelling": "house", "require": ["balcony"]},
                     {"dwelling": "house", "require": ["elevator"]}, {"floors": 1, "require": ["stairs"]},
                     {"bedrooms": 1, "require": ["bedroom"]}):
            for seed in SEEDS:
                with self.assertRaises(ValueError, msg=opts):
                    structure(seed, **opts)

    def test_a_house_that_already_had_the_room_is_the_same_house(self):
        """Only the draws that could not hold a patio change: the others keep their dwelling, floors and bedrooms."""
        kept = 0
        for seed in range(30):
            _, free = structure(seed)
            _, asked = structure(seed, require=["patio"])
            if free["dwelling"] != "apartment":
                kept += 1
                self.assertEqual([free[k] for k in ("dwelling", "floors", "bedrooms")],
                                 [asked[k] for k in ("dwelling", "floors", "bedrooms")], seed)
        self.assertGreater(kept, 10)


class OptionsAreChecked(unittest.TestCase):
    """A typo in a house block is an error, not another household."""

    def test_unknown_names_and_values_are_refused(self):
        for opts in ({"bedroom": 1}, {"residents": "minmal"}, {"residents": {"composition": "couple_with_infant"}},
                     {"pets": "cat"}, {"dwelling": "flat"}, {"region": "fr"}, {"gen": 2, "residents": "minmal"},
                     {"gen": 2, "pets": "cat"}, {"gen": 2, "region": "fr"}, {"gen": 2, "bedroom": 1},
                     {"floors": -1}, {"floors": "2"}, {"bedrooms": 0}, {"bathrooms": 1.5}, {"gen": 2, "bedrooms": -1}):
            with self.assertRaises(ValueError, msg=opts):
                generate_house(3, **dict({"furnish": False}, **opts))

    def test_a_value_of_the_wrong_kind_is_refused_and_not_guessed_at(self):
        """Some built another house without a word, some ended in a KeyError, TypeError or OverflowError."""
        ann, rex = {"id": "ann", "role": "adult", "age": 40}, {"id": "rex", "species": "dog"}
        for opts in ({"floors": True}, {"bedrooms": True}, {"furnish": "no"}, {"features": None},
                     {"require": [["garage"]]}, {"start": None}, {"start": 2026}, {"start": "soon"},
                     {"start": "0001-01-01T00:00:00"},
                     {"start": "2026-10-09T10:00:00+02:00"}, {"residents": ["ann"]}, {"residents": [{"role": "adult"}]},
                     {"residents": [ann, dict(ann, label="Bob")]}, {"residents": [dict(ann, age=-4)]},
                     {"residents": [dict(ann, age="old")]}, {"residents": [dict(ann, location="attic_9")]},
                     {"residents": [dict(ann, location=None)]}, {"residents": [dict(ann, preferences=None)]},
                     {"residents": [dict(ann, profile=None)]}, {"residents": [dict(ann, role=["adult"])]},
                     {"residents": [dict(ann, relation=["self"])]}, {"pets": [dict(rex, species=["dog"])]},
                     {"pets": [{"species": "dog"}]}, {"pets": [rex, rex]},
                     {"pets": [dict(rex, location="nowhere")]}, {"residents": {"composition": ["couple"]}},
                     {"residents": {"composition": "couple", "children": 2}}):
            for gen in (1, 2):
                with self.assertRaises(ValueError, msg=(gen, opts)):
                    _generate(3, gen=gen, **dict({"furnish": False}, **opts))
        for gen in (True, 2.0, "2", None):
            with self.assertRaises(ValueError, msg=gen):
                _generate(3, gen=gen, furnish=False)

    def test_every_documented_value_is_accepted(self):
        listed = [{"id": "resident_1", "role": "adult", "age": 40}]
        for gen in (1, 2):
            for opts in ({}, {"residents": "random", "pets": "random"}, {"residents": "minimal"}, {"residents": listed},
                         {"pets": [{"id": "cat_1", "species": "cat", "label": "Tom"}]}, {"region": "jp"},
                         {"residents": [dict(listed[0], location="kitchen_1", preferences={"diet": "vegan"})],
                          "pets": [{"id": "cat_1", "species": "cat", "location": "kitchen_1"}],
                          "start": "2027-01-15T06:30"},
                         {"dwelling": "townhouse", "floors": 2, "bedrooms": 2, "bathrooms": 1, "features": ["office"]}):
                self.assertTrue(generate_house(3, gen=gen, furnish=False, **opts)["rooms"], opts)


class ListedResidents(unittest.TestCase):
    """People an explicit list places stay where and how it says (docs/GENERATOR.md "kept exactly")."""

    PARENT = {"id": "resident_1", "role": "adult", "age": 40, "label": "Sam"}

    def house(self, *others):
        listed = [self.PARENT] + [dict(o) for o in others]
        return generate_house(0, gen=2, dwelling="house", residents=listed, pets="none",
                              start="2026-10-09T13:30:00")

    def test_a_nap_on_the_sofa_and_a_baby_on_the_mat_stay_as_given(self):
        living = generate_house(0, gen=2, dwelling="house", residents="minimal", pets="none")["start_room"]
        nap = {"id": "resident_2", "role": "adult", "age": 42, "label": "Jordan", "location": living, "awake": False,
               "posture": "sleeping", "activity": "napping"}
        baby = {"id": "baby", "role": "infant", "age": 0.5, "label": "Mia", "location": living, "awake": True,
                "posture": "sitting", "pos": [3, 3]}
        people = self.house(nap, baby)["people"]
        for given in (nap, baby):
            record = people[given["id"]]
            for key in sorted(set(given) - {"id"}):
                self.assertEqual(record.get(key), given[key], (given["id"], key))
            self.assertNotIn("in_bed", record)

    def test_a_listed_baby_without_a_place_still_lies_in_its_crib(self):
        config = self.house({"id": "baby", "role": "infant", "age": 0.5, "label": "Mia"})
        baby = config["people"]["baby"]
        self.assertEqual(config["entities"][baby["in_bed"]]["type"], "crib")
        self.assertEqual((baby["awake"], baby["posture"]), (False, "sleeping"))             # its nap time


class NobodySleepsThroughWork(unittest.TestCase):
    PEOPLE = (("adult", 40), ("elderly", 72), ("teen", 15), ("child", 8))

    def test_no_schedule_has_its_owner_asleep_at_work(self):
        """Every half hour of a week, for every role, sleep habit and weekly pattern."""
        prof = profile.profile_person(random.Random("p"), {"role": "adult", "age": 40}, "us")
        for role, age in self.PEOPLE:
            patterns = ("school",) if role in ("teen", "child") else ("office", "remote", "shift", "home", "retired",
                                                                        "school")
            for pattern in patterns:
                for chronotype in ("early", "intermediate", "late"):
                    for draw in range(6):
                        habits = dict(prof, weekly_pattern=pattern, chronotype=chronotype)
                        blocks = profile.schedule(random.Random(draw), {"role": role, "age": age}, habits, "bedroom_1",
                                                  "office_1")
                        self.check(blocks, (role, pattern, chronotype, draw))

    def check(self, blocks, who):
        busy = [dict(b, activity="sleeping") for b in blocks if b["activity"] in ("away", "working")]
        for half_hour in range(7 * 48):
            when = datetime.datetime(2026, 10, 5) + datetime.timedelta(minutes=30 * half_hour)
            self.assertFalse(profile.asleep_at(blocks, when) and profile.asleep_at(busy, when), (who, when, blocks))

    def test_only_a_night_that_overlaps_work_or_school_moves_and_it_stays_as_long(self):
        prof = profile.profile_person(random.Random("p"), {"role": "adult", "age": 40}, "us")

        def night(role, age, chronotype, draw=0, pattern="shift"):
            habits = dict(prof, weekly_pattern=pattern, chronotype=chronotype)
            blocks = profile.schedule(random.Random(draw), {"role": role, "age": age}, habits, "bedroom_1", None)
            return blocks[0]["from"], blocks[0]["to"]
        self.assertEqual(night("elderly", 72, "early"), ("00:00", "09:30"))          # 21:30-07:00 after the shift
        self.assertEqual({night("adult", 40, "early", d) for d in range(30)}, {("00:00", "08:00"), ("00:00", "08:30")})
        late = {tuple(w) for w in profile.households()["profile"]["sleep"]["late"]}
        self.assertEqual({night("adult", 40, "late", d) for d in range(30)}, late)
        self.assertEqual({night("adult", 19, "late", d, "school") for d in range(30)}, late - {("00:30", "08:30")})

    def test_a_shift_worker_is_up_until_the_shift_ends_and_then_in_bed(self):
        """Friday: the shift runs until 23:00 (house 1, resident_2)."""
        for start, awake in (("2026-10-09T22:30:00", True), ("2026-10-10T03:00:00", False)):
            person = generate_house(1, gen=2, pets="none", start=start)["people"]["resident_2"]
            self.assertEqual(person["profile"]["weekly_pattern"], "shift")
            self.assertEqual((person["awake"], "in_bed" in person), (awake, not awake), start)


class DownspoutsLeaveTheWayFree(unittest.TestCase):
    """A downspout stood on the last free cell of the way along the house wall to the driveway."""

    def test_the_front_yard_leads_to_the_driveway_and_every_gutter_has_its_pipe(self):
        for seed in (6014, 6377, 6416):
            for gen in (1, 2):
                report = []
                house = _generate(seed, gen=gen, dwelling="house", residents="none", pets="none", report=report)
                with self.subTest(seed=seed, gen=gen):
                    self.assertEqual([line for line in report if line.startswith("split front_yard")], [])
                    kinds = [r["type"] for r in house["entities"].values()]
                    self.assertEqual(kinds.count("downspout"), kinds.count("gutter"))
                    way = next(c for c in house["connections"].values() if sorted(c["rooms"]) == ["driveway_1", "front_yard_1"])
                    others = [c for c in house["connections"].values() if "front_yard_1" in c["rooms"] and c is not way]
                    env = HouseEnv(house, trace=False)
                    for other in others:
                        env.world.robot_m().update(room="front_yard_1", pos=list(other["cells"]["front_yard_1"]), docked=False)
                        result = env.step("move", "driveway_1")
                        self.assertTrue(result["ok"], (other["rooms"], result["message"]))


class MountsHangWhereTheyCanBeUsed(unittest.TestCase):
    def test_wall_cabinets_that_move_with_a_counter_hang_on_a_free_stretch_of_wall(self):
        """An appliance took a counter's end, and the cabinet there moved over another, a window or off the wall."""
        flat = {"floors": 2, "bathrooms": 1, "residents": "none", "region": "eu"}
        for seed, opts in ((690628, flat), (9, {}), (41, {})):
            house = _generate(seed, gen=2, **opts)
            hung = {e: r for e, r in house["entities"].items() if r["location"] == "kitchen_1" and r.get("mounted")
                    and r.get("pos") and r["type"] in ("upper_cabinet", "window", "range_hood")}
            cabinets = [e for e in hung if hung[e]["type"] == "upper_cabinet"]
            self.assertEqual(len(cabinets), 2, seed)
            cols, rows = geometry.grid_size(house["rooms"]["kitchen_1"])
            for cabinet in cabinets:
                cells = set(geometry.footprint(hung[cabinet]))
                self.assertTrue(any(x in (0, cols - 1) or y in (0, rows - 1) for x, y in cells), (seed, cabinet, cells))
                over = [e for e in hung if e != cabinet and cells & set(geometry.footprint(hung[e]))]
                self.assertEqual(over, [], seed)
            self.assertIn("refrigerator", [t for r in house["entities"].values() for t in [r["type"]] + r["is_a"]])

    def test_the_only_place_for_the_shower_does_not_seal_the_medicine_cabinet(self):
        report = []
        house = _generate(275152, gen=2, dwelling="house", floors=1, bathrooms=3, residents="none", pets="none",
                          report=report)
        self.assertEqual([line for line in report if line.startswith(("unreachable", "mount overlap", "hidden"))], [])
        there = {r["type"]: e for e, r in house["entities"].items() if r["location"] == "bathroom_1"}
        self.assertLessEqual({"shower_stall", "toilet", "towel_hook", "upper_cabinet"}, set(there))
        env = HouseEnv(house, trace=False)
        door = next(c for c in house["connections"].values() if "bathroom_1" in c["rooms"])
        env.world.robot_m().update(room="bathroom_1", pos=list(door["cells"]["bathroom_1"]), docked=False)
        for action, thing in (("approach", "towel_hook"), ("approach", "upper_cabinet"), ("open", "upper_cabinet")):
            result = env.step(action, there[thing])
            self.assertTrue(result["ok"], (action, thing, result["message"]))

    def test_a_night_light_hangs_in_reach_or_not_at_all(self):
        """In a full bedroom it hung behind the bed and the closet, where nobody could switch it."""
        child = [{"id": "resident_1", "role": "adult"}, {"id": "child_1", "role": "child", "age": 5}]
        for seed, residents, lights in ((9064, "random", 0), (9113, "random", 0), (1, child, 1), (2, child, 1)):
            report = []
            house = _generate(seed, residents=residents, report=report)
            self.assertEqual([line for line in report if "night_light" in line], [], seed)
            self.assertEqual([r["type"] for r in house["entities"].values()].count("night_light"), lights, seed)


class GasHeatingHasGas(unittest.TestCase):
    """A flat drawn without gas but with a gas furnace or boiler never heated: it froze from the first second."""

    def test_a_house_heated_with_gas_has_gas(self):
        flats = [generate_house(seed, gen=2, dwelling="apartment") for seed in range(12)]
        burns = [any(e["type"] in ("furnace", "boiler") for e in flat["entities"].values()) for flat in flats]
        gas = [flat["utilities"]["gas"] for flat in flats]
        self.assertGreater(sum(burns), 3)
        self.assertEqual([seed for seed in range(12) if burns[seed] and not gas[seed]], [])
        self.assertIn(False, gas)                               # an electric flat still does without

    def test_such_a_flat_keeps_warm_in_winter(self):
        env = HouseEnv(generate_house(3, gen=2, start="2026-01-15T07:00:00"), None, 3)
        for _ in range(6):
            env.step("wait", seconds=3600)
        self.assertGreater(env.world.s["rooms"]["living_room_1"]["temperature_c"], 18.0)

    def test_a_scene_that_puts_a_furnace_in_brings_the_gas(self):
        for system, gas in (("furnace_ac", True), ("heat_pump", False)):
            spec = {"catalog_id": "X-gas", "house": {"dwelling": "apartment", "residents": "minimal", "pets": "none"},
                    "setup": [{"op": "helper", "name": "climate.hvac", "args": {"system": system}}],
                    "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": 1e9}], "reference": []}
            seed = next(s for s in range(20) if not generate_house(s, **spec["house"])["utilities"]["gas"])
            self.assertEqual(build(spec, seed)[0]["utilities"]["gas"], gas, system)


if __name__ == "__main__":
    unittest.main()
