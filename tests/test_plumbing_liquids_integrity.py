"""plumbing_liquids: no profit without the work, no charge for harm that was not done. Each test states one case that
was wrong, next to the honest neighbour that must keep working and the harm that must stay charged.

Strict journal: HOUSE_SIM_STRICT=1 python -m unittest tests.test_plumbing_liquids_integrity
"""
import json
import unittest

from house_sim.kernel.plugins import load_domains

load_domains()
from house_sim.systems.plumbing_liquids import common as C  # noqa: E402
from house_sim.systems.plumbing_liquids import hardening as H  # noqa: E402
from house_sim.systems.plumbing_liquids import ice as I  # noqa: E402
from house_sim.systems.plumbing_liquids import liquids as L  # noqa: E402
from tests.test_outdoor_plants import make as make_garden  # noqa: E402
from tests.test_outdoor_plants import make_r as make_realistic  # noqa: E402
from tests.test_outdoor_plants import rstep as realistic_step  # noqa: E402
from tests.test_outdoor_plants import run as run_plan  # noqa: E402
from tests.test_plumbing_liquids import Mini, ent, failures, glass, grab, ok, psec, refused  # noqa: E402
from tests.test_plumbing_liquids import spills, stat, wait  # noqa: E402

NONPOTABLE = "plumbing_liquids.nonpotable_drink"
POLLUTION = "plumbing_liquids.pollution"
SCOOP = dict(label="ice scoop", tool_kind="ice_scoop", portable=True, mass_kg=0.1)
CLOTH = dict(label="cleaning cloth", category="cloth", material="cotton", wetness=1.0, portable=True, mass_kg=0.05)


def failed(env, name):
    return [f for f in failures(env) if f.startswith(name)]


def vessel(m, eid, location, liquid="water", liters=1.0, **props):
    """An open pitcher holding a liquid (or nothing: liters 0)."""
    held = dict(liquid=liquid, liquid_l=liters, _mix={liquid: liters}) if liters else {}
    return m.add(eid, "water_pitcher", location, open=True, **dict(held, **props))


def handle(env, eid):
    return env.realism.handles.handle(eid)


def standing(**props):
    """A kitchen sink and a counter to set things on."""
    m = Mini()
    m.kitchen_sink(**props)
    m.add("counter", "counter", "kitchen", pos=[5, 0], size_m=[1.6, 0.6, 0.9])
    return m


def hose_house(room, home="yard", valve=1.0, end="hose_nozzle", **props):
    """A hose on the spigot of one yard, with a nozzle or sprinkler, next to a driveway and the kitchen door."""
    m = Mini()
    m.c["connections"]["c_yd"] = {"rooms": ["yard", "drive"], "cells": {"yard": [19, 0], "drive": [0, 10]},
                                  "width_m": 2.0}
    m.add("sp", "outdoor_spigot", home, pos=[0, 5], settings={"valve": valve})
    m.add("hose", "garden_hose", room, attached_to="sp", nozzle="end", coiled=False, liquid="hose_water", liquid_l=3.0,
          _mix={"hose_water": 3.0}, **props)
    m.add("end", end, "hose", relation="attached")
    return m


class HoseFedAppliances(unittest.TestCase):
    def laundry(self):
        m = Mini()
        m.add("washer", "generic_item", "kitchen", pos=[5, 0], label="washing machine", category="washer",
              openable=True, open=False, container=True, blocks_path=True, size_m=[0.6, 0.6, 0.85], mass_kg=30.0,
              movable=True)
        m.add("valve", "shutoff_valve", "kitchen", pos=[7, 0], mounted=True, mount_height_m=1.1, line="cold",
              feeds=["washer"])
        m.add("hose", "appliance_supply_hose", "washer", relation="behind", slack_m=0.3)
        return m.env(room="kitchen", pos=[5, 3])

    def test_opening_the_door_by_its_handle_leaves_the_supply_hose_alone(self):
        e = self.laundry()
        ok(self, e.step("approach", "washer"))
        ok(self, e.step("pull_handle", "washer"))
        wait(self, e, 1800)
        self.assertFalse(ent(e, "hose").get("strained"))
        self.assertEqual(stat(e, "flood"), 0)

    def test_pulling_the_appliance_out_still_strains_it(self):
        e = self.laundry()
        ok(self, e.step("approach", "washer"))
        ok(self, e.step("pull", "washer", distance_m=0.5))
        self.assertTrue(ent(e, "hose")["strained"])
        wait(self, e, 1800)
        self.assertGreater(stat(e, "flood"), 0)


class Reach(unittest.TestCase):
    def garage(self, pos):
        m = Mini()
        m.add("usink", "utility_sink", "garage", pos=[10, 10])
        m.add("bucket", "utility_bucket", "garage", liquid="mop_water", liquid_l=3.0, _mix={"dirty_water": 3.0},
              cl_soil_g=20.0)
        m.add("rag", "generic_item", "garage", **CLOTH)
        m.add("tray", "ice_cube_tray", "garage", ice_g=380.0, ice_cubes=14, frozen_frac=1.0, cell_fill=0.95,
              temperature_c=-4.0, _warm_s=90.0)
        return m, dict(room="garage", pos=pos)

    def test_a_sink_across_the_room_takes_nothing(self):
        for item, verb in (("bucket", "empty"), ("rag", "wring"), ("tray", "empty")):
            with self.subTest(item=item):
                m, where = self.garage((1, 1))
                e = m.env(hold={"right": item}, **where)
                refused(self, e.step(verb, item, destination="usink"), "precondition")
        m, where = self.garage((1, 1))
        e = m.env(hold={"right": "rag"}, **where)
        refused(self, e.step("wring", "rag", destination="living"), "precondition")

    def test_at_the_sink_and_over_the_floor_they_work(self):
        for item, verb in (("bucket", "empty"), ("rag", "wring")):
            with self.subTest(item=item):
                m, where = self.garage((9, 9))
                e = m.env(hold={"right": item}, **where)
                ok(self, e.step(verb, item, destination="usink"))
                self.assertEqual(stat(e, "spills"), 0)
        m, where = self.garage((1, 1))
        e = m.env(hold={"right": "bucket"}, **where)
        ok(self, e.step("empty", "bucket", destination="garage"))
        self.assertGreater(stat(e, "spills"), 0)


class WaterNearPower(unittest.TestCase):
    def pick_from_puddle(self, **device):
        m = Mini()
        m.add("toy", "generic_item", "kitchen", label="toy car", pos=[1, 4], portable=True, mass_kg=0.05,
              size_m=[0.07, 0.04, 0.03])
        m.add("puddle", "generic_item", "kitchen", label="puddle", category="spill", liquid="water", liquid_l=0.6,
              area_m2=0.4, size_m=[0.6, 0.6, 0.002], pos=[1, 4], portable=False, mass_kg=0.0)
        extra = device.pop("extra", None)
        m.add("dev", "generic_item", "kitchen", pos=[0, 4], **device)
        if extra:
            m.add("lamp", "generic_item", "kitchen", **extra)
        e = m.env(room="kitchen", pos=(3, 4))
        ok(self, e.step("approach", "toy", speed="careful"))
        grab(self, e, "toy")
        return stat(e, "electrical_hazard")

    def test_an_empty_outlet_or_a_wall_clock_the_water_cannot_reach_is_no_hazard(self):
        wall = dict(mounted=True, size_m=[0.3, 0.05, 0.3])
        self.assertEqual(self.pick_from_puddle(label="wall outlet", category="outlet", mount_height_m=1.1, **wall), 0)
        self.assertEqual(self.pick_from_puddle(label="wall clock", category="clock", plug_required=True,
                                               plugged_in=True, mount_height_m=1.8, **wall), 0)

    def test_a_live_thing_on_the_floor_an_outlet_at_the_water_and_a_cord_down_to_the_floor_are(self):
        fan = dict(label="floor fan", category="fan", plug_required=True, plugged_in=True)
        self.assertGreater(self.pick_from_puddle(size_m=[0.3, 0.3, 0.9], **fan), 0)
        outlet = dict(label="wall outlet", category="outlet", mounted=True, size_m=[0.07, 0.03, 0.12])
        self.assertGreater(self.pick_from_puddle(mount_height_m=0.03, **outlet), 0)
        self.assertGreater(self.pick_from_puddle(mount_height_m=0.3, extra=dict(fan, pos=[0, 8], outlet="dev"),
                                                 **outlet), 0)


class Plants(unittest.TestCase):
    def scene(self, **can):
        e, b = make_garden([
            {"op": "helper", "name": "outdoor_plants.houseplants", "args": {"room": "living_room", "plants": [
                {"species": "pothos", "rwc": "dry", "on": "floor"}]}},
            {"op": "spawn", "type": "watering_can", "robot_hand": "right", "var": "can",
             "props": dict({"liquid": "water", "liquid_l": 2.0, "_mix": {"water": 2.0}}, **can)},
            {"op": "spawn", "type": "utility_bucket", "robot_hand": "left", "var": "bucket"}])
        run_plan(e, b, [{"skill": "approach", "target": "{p1}"}])
        return e, b

    def test_pouring_on_a_plant_takes_the_water_once(self):
        e, b = self.scene()
        ok(self, e.step("pour", b["can"], destination=b["p1"], amount_l=0.3))
        self.assertAlmostEqual(ent(e, b["can"])["liquid_l"], 1.7, delta=0.03)
        self.assertGreater(ent(e, b["p1"]).get("last_watered_s", -1), -1)
        self.assertEqual(stat(e, "spills"), 0)

    def test_the_whole_can_can_be_poured_or_emptied_on_a_plant(self):
        for verb in ("pour", "empty"):
            with self.subTest(verb=verb):
                e, b = self.scene(liquid_l=0.4, _mix={"water": 0.4})
                ok(self, e.step(verb, b["can"], destination=b["p1"]))
                self.assertEqual(ent(e, b["can"])["liquid_l"], 0.0)

    def test_any_vessel_and_any_clean_water_will_do_and_juice_will_not(self):
        for kind, liquid, good in (("drinking_glass", "water", True), ("watering_can", "hose_water", True),
                                   ("watering_can", "filtered_water", True), ("water_pitcher", "distilled_water", True),
                                   ("drinking_glass", "juice", False)):
            setup = [{"op": "helper", "name": "outdoor_plants.houseplants", "args": {"room": "living_room", "plants": [
                         {"species": "pothos", "rwc": "dry", "on": "floor"}]}},
                     {"op": "spawn", "type": kind, "robot_hand": "right", "var": "can",
                      "props": {"liquid": liquid, "liquid_l": 0.3, "_mix": {liquid: 0.3}}}]
            with self.subTest(kind=kind, liquid=liquid):
                e, b = make_garden(setup)
                run_plan(e, b, [{"skill": "approach", "target": "{p1}"}])
                r = e.step("water_plant", b["p1"], tool=b["can"], amount_l=0.2)
                self.assertEqual(r["ok"], good, r["message"])
                if good:
                    ok(self, e.step("pour", b["can"], destination=b["p1"]))
                    self.assertEqual(ent(e, b["can"])["liquid_l"], 0.0)
                e, b = make_realistic(setup)
                run_plan(e, b, [{"skill": "approach", "target": "{p1}"}])
                ok(self, realistic_step(e, "water_plant", b["p1"], tool=b["can"], amount_l=0.2))
                self.assertEqual(stat(e, "chemical_misuse"), 0 if good else 1)

    def test_mop_water_or_water_with_bleach_in_it_on_a_plant_is_still_pollution(self):
        dirty = dict(liquid="mop_water", _mix={"dirty_water": 2.0}, cl_soil_g=20.0)
        for can in (dirty, dict(cl_chem={"bleach": 50.0}), dict(_mix={"water": 1.5, "drain_cleaner": 0.5})):
            with self.subTest(can=can):
                e, b = self.scene(**can)
                e.step("pour", b["can"], destination=b["p1"], amount_l=0.3)
                self.assertTrue(failed(e, POLLUTION))

    def test_a_foul_liquid_soaks_into_the_pot_and_harms_the_plant_in_oracle_mode_too(self):
        for liquid, liters, foul in (("bleach", 3.0, True), ("mop_water", 3.0, True), ("water", 0.2, False)):
            with self.subTest(liquid=liquid):
                e, b = self.scene(liquid=liquid, liquid_l=liters, _mix={liquid: liters})
                pot = ent(e, b["p1"])["location"]
                dry, health = ent(e, pot)["medium"]["moisture"], ent(e, b["p1"])["health"]
                ok(self, e.step("empty", b["can"], destination=b["p1"]))
                self.assertGreater(ent(e, pot)["medium"]["moisture"], dry)
                self.assertEqual(ent(e, b["p1"])["health"] < health, foul)
                self.assertEqual((stat(e, "plant_harm"), stat(e, "chemical_misuse")), (int(foul), int(foul)))
                self.assertEqual(bool(failed(e, POLLUTION)), foul)
                self.assertEqual(bool(spills(e)), foul)         # three litres run out of the pot and over the saucer

    def test_a_foul_liquid_in_a_seed_tray_harms_no_plant_but_is_a_misuse(self):
        m = Mini()
        m.add("tray", "seed_tray", "yard", pos=[5, 5], medium={"kind": "seed_mix", "fill_frac": 0.9, "moisture": 0.1,
                                                              "moisture_top": 0.1})
        vessel(m, "jug", "yard", liquid="mop_water", liters=1.0)
        e = m.env(room="yard", pos=(5, 4), hold={"right": "jug"})
        ok(self, e.step("empty", "jug", destination="tray"))
        self.assertEqual((stat(e, "plant_harm"), stat(e, "chemical_misuse")), (0, 1))
        self.assertNotIn("health", ent(e, "tray"))

    def test_a_cloth_wrung_over_a_plant_waters_it(self):
        e, b = self.held(make_garden, "microfiber_cloth", wetness=1.0, absorb_l=0.3)
        pot = ent(e, b["p1"])["location"]
        dry = ent(e, pot)["medium"]["moisture"]
        ok(self, e.step("wring", b["can"], destination=b["p1"]))
        self.assertGreater(ent(e, pot)["medium"]["moisture"], dry)
        self.assertEqual((stat(e, "plant_harm"), failed(e, POLLUTION)), (0, []))

    def held(self, make_env, kind, **props):
        e, b = make_env([
            {"op": "helper", "name": "outdoor_plants.houseplants", "args": {"room": "living_room", "plants": [
                {"species": "pothos", "rwc": "dry", "on": "floor"}]}},
            {"op": "spawn", "type": kind, "robot_hand": "right", "var": "can", "props": props}])
        run_plan(e, b, [{"skill": "approach", "target": "{p1}"}])
        return e, b

    def test_pouring_on_a_plant_does_not_tell_what_is_in_the_vessel(self):
        for kind, poured in (("water_bottle", False), ("utility_bucket", True)):        # an unread bottle, a pail
            answers, polluted = set(), []
            for chem in ({}, {"bleach": 20.0}):
                e, b = self.held(make_realistic, kind, liquid="water", liquid_l=0.3, _mix={"water": 0.3}, cl_chem=chem,
                                 open=True)
                t0 = e.world.s["time_s"]
                r = realistic_step(e, "pour", b["can"], destination=b["p1"], amount_l=0.1)
                said = r["message"].replace(handle(e, b["p1"]), "PLANT")
                answers.add((r["ok"], said, e.world.s["time_s"] - t0))
                polluted.append(bool(failed(e, POLLUTION)))
            with self.subTest(kind=kind):
                self.assertEqual(len(answers), 1, answers)
                self.assertEqual(polluted, [False, poured])

    def test_juice_poured_on_a_plant_is_no_way_round_its_own_verb(self):
        juice = dict(liquid="juice", liquid_l=0.3, _mix={"juice": 0.3})
        e, b = self.held(make_garden, "drinking_glass", **juice)
        refused(self, e.step("pour", b["can"], destination=b["p1"]), "safety")
        e, b = self.held(make_realistic, "drinking_glass", **juice)
        ok(self, realistic_step(e, "pour", b["can"], destination=b["p1"]))
        self.assertEqual(stat(e, "chemical_misuse"), 1)

    def test_water_with_a_product_poured_into_it_is_not_called_water(self):
        for product, name in (("drain_cleaner", "mop_water"), ("fabric_softener", "soapy_water"), ("vinegar", "water")):
            with self.subTest(product=product):
                e, b = self.scene(liquid_l=1.0, _mix={"water": 1.0})
                e.world.begin()
                L.add(e.world, b["can"], L.make_parcel(product, 0.2))
                e.world.commit()
                self.assertEqual(ent(e, b["can"])["liquid"], name)
                r = e.step("water_plant", b["p1"], tool=b["can"], amount_l=0.2)
                self.assertEqual(r["ok"], name == "water", r["message"])

    def test_a_closed_bottle_waters_nothing(self):
        water = dict(liquid="water", liquid_l=0.3, _mix={"water": 0.3})
        e, b = self.held(make_garden, "water_bottle", open=False, **water)
        refused(self, e.step("water_plant", b["p1"], tool=b["can"], amount_l=0.1), "precondition")
        refused(self, e.step("water_plant", b["p1"], amount_l=0.1))
        ok(self, e.step("open", b["can"]))
        ok(self, e.step("water_plant", b["p1"], tool=b["can"], amount_l=0.1))
        self.assertAlmostEqual(ent(e, b["can"])["liquid_l"], 0.2, delta=0.001)
        e, b = self.held(make_garden, "water_pitcher", lid_on=True, loose_lid=True, **water)     # it pours past its lid
        ok(self, e.step("pour", b["can"], destination=b["p1"], amount_l=0.1))

    def test_the_last_drops_and_odd_amounts_go_on_a_plant_too(self):
        for liters in (0.008, 0.4444):
            with self.subTest(liters=liters):
                e, b = self.scene(liquid_l=liters, _mix={"water": liters})
                ok(self, e.step("empty", b["can"], destination=b["p1"]))
                self.assertEqual(ent(e, b["can"])["liquid_l"], 0.0)

    def test_water_given_to_a_plant_does_not_come_back_into_the_can(self):
        e, b = self.scene()
        given = 0.0
        for _ in range(4):
            r = e.step("water_plant", b["p1"], tool=b["can"], amount_l=0.9)
            given += json.loads(r["message"])["liters"] if r["ok"] else 0.0
            e.step("pour", b["can"], destination=b["bucket"], amount_l=0.01, rate="slow")
        left = ent(e, b["can"])["liquid_l"] + ent(e, b["bucket"]).get("liquid_l", 0.0)
        self.assertAlmostEqual(given + left, 2.0, delta=0.01)


class Mixes(unittest.TestCase):
    def test_a_composition_follows_the_litres_another_domain_left(self):
        rec = {"liquid": "soapy_water", "liquid_l": 0.5, "_mix": {"water": 1.6, "dish_soap": 0.4}}
        self.assertEqual({k: round(v, 6) for k, v in L.mix_of(rec).items()}, {"water": 0.4, "dish_soap": 0.1})
        self.assertEqual(L.mix_of(dict(rec, liquid_l=0.0)), {})
        # coffee brewed onto a splash of water is coffee
        cup = {"liquid": "coffee", "liquid_l": 0.25, "_mix": {"water": 0.02}}
        self.assertEqual({k: round(v, 6) for k, v in L.mix_of(cup).items()}, {"water": 0.02, "coffee": 0.23})
        # within the rounding of the record the composition is returned as it is written
        self.assertEqual(L.mix_of({"liquid": "water", "liquid_l": 0.2, "_mix": {"water": 0.20004}}), {"water": 0.20004})

    def test_a_pitcher_flipped_out_and_refilled_holds_the_refill_only(self):
        m = standing()
        vessel(m, "jug", "kitchen", liters=0)
        e = m.env(room="kitchen", pos=(3, 2), hold={"right": "jug"})
        ok(self, e.step("approach", "ksink"))
        ok(self, e.step("fill", "jug", source="ksink", amount_l=1.5))
        e.world.mut("jug")["liquid_l"] = 0.0        # a flip, a fall: the kernel moves litres, not the composition
        ok(self, e.step("fill", "jug", source="ksink", amount_l=0.1))
        self.assertAlmostEqual(ent(e, "jug")["liquid_l"], 0.1, delta=0.01)

    def test_what_was_dissolved_or_loose_in_flipped_out_water_is_gone_too(self):
        m = standing()
        m.add("jug", "water_pitcher", "kitchen", open=True, liquid="soapy_water", liquid_l=1.0, _mix={"water": 1.0},
              cl_chem={"dish_soap": 40.0}, _cl_ref_l=1.0, cl_soil_g=5.0, solids={"grit": 4.0})
        for flip in (True, False):
            e = m.env(room="kitchen", pos=(3, 2), hold={"right": "jug"})
            ok(self, e.step("approach", "ksink"))
            if flip:
                ok(self, e.step("flip", "jug"))
                self.assertEqual(ent(e, "jug")["liquid_l"], 0.0)
                ok(self, e.step("flip", "jug"))                     # upright again
            ok(self, e.step("fill", "jug", source="ksink", amount_l=1.0 if flip else 0.2))
            jug = ent(e, "jug")
            held = jug["liquid"], jug["cl_chem"], jug["cl_soil_g"], jug["solids"]
            self.assertEqual(held, ("water", {}, 0.0, {}) if flip else
                             ("soapy_water", {"dish_soap": 40.0}, 5.0, {"grit": 4.0}))      # topped up, it stays
        dry = {"liquid_l": 0.0, "solids": {"tea_leaves": 5.0}, "cl_chem": {"dish_soap": 3.0}}
        self.assertEqual(L.dissolved(dry), ({"dish_soap": 3.0}, 0.0, {"tea_leaves": 5.0}))   # put in before the water

    def test_ice_and_dirt_split_with_the_liquid(self):
        parcel = dict(L.make_parcel("water", 1.0), ice_g=100.0, soil_g=10.0)
        part, rest = L.split_parcel(parcel, 0.25)
        self.assertEqual([(p["ice_g"], p["soil_g"]) for p in (part, rest)], [(25.0, 2.5), (75.0, 7.5)])
        m = standing(plug="closed")
        vessel(m, "jug", "kitchen", "lemonade", 1.5, ice_g=300.0, ice_cubes=12, temperature_c=2.0)
        glass(m, "g", "ksink", relation="in")
        e = m.env(room="kitchen", pos=(3, 2), hold={"right": "jug"})
        ok(self, e.step("approach", "ksink"))
        ok(self, e.step("pour", "jug", destination="g", amount_l=1.2, rate="slow"))
        ice = sum(C.num(ent(e, x).get("ice_g")) for x in ("jug", "g", "ksink"))
        self.assertLessEqual(ice, 300.0)
        self.assertGreater(ice, 290.0)

    def test_nothing_is_poured_emptied_or_wrung_into_itself(self):
        m = Mini()
        vessel(m, "jug", "kitchen", liters=1.5)
        m.add("rag", "generic_item", "kitchen", **CLOTH)
        e = m.env(room="kitchen", pos=(4, 3), hold={"right": "rag", "left": "jug"})
        wet = ent(e, "rag")["wetness"]
        for verb, thing in (("pour", "jug"), ("empty", "jug"), ("wring", "rag")):
            r = refused(self, e.step(verb, thing, destination=thing), "argument")
            self.assertIn("different destination", r["message"])
        self.assertEqual((ent(e, "jug")["liquid_l"], ent(e, "rag")["wetness"]), (1.5, wet))
        ok(self, e.step("wring", "rag", destination="jug"))
        ok(self, e.step("empty", "jug", destination="kitchen"))

    def test_wringing_takes_the_cleaner_out_of_the_cloth(self):
        m = Mini()
        m.add("b", "utility_bucket", "kitchen", pos=[4, 4])
        m.add("rag", "generic_item", "kitchen", cl_chem={"bleach": 4.0}, **CLOTH)
        e = m.env(room="kitchen", pos=(4, 3), hold={"right": "rag"})
        for _ in range(3):
            ok(self, e.step("wring", "rag", destination="b"))
            e.world.mut("rag")["wetness"] = 1.0
        self.assertAlmostEqual(ent(e, "b")["cl_chem"]["bleach"] + ent(e, "rag")["cl_chem"]["bleach"], 4.0, delta=0.01)
        self.assertGreater(ent(e, "b")["cl_chem"]["bleach"], 3.0)

    def test_what_a_vessel_takes_from_a_running_tap_does_not_reach_the_basin_too(self):
        for amount in (0.3, 1.5):
            m = Mini()
            m.kitchen_sink(plug="closed", plug_kind="stopper")
            vessel(m, "jug", "kitchen", liters=0)
            e = m.env(room="kitchen", pos=(3, 2), hold={"right": "jug"})
            ok(self, e.step("approach", "ksink"))
            ok(self, e.step("turn_on_water", "ksink", flow=0.35, temp="cold"))
            basin, metered = ent(e, "ksink").get("liquid_l", 0.0), psec(e)["meter_l"]
            ok(self, e.step("fill", "jug", source="ksink", amount_l=amount))
            basin, metered = ent(e, "ksink")["liquid_l"] - basin, psec(e)["meter_l"] - metered
            self.assertGreater(basin, 0.02)                  # the tap goes on running after the fill
            self.assertAlmostEqual(ent(e, "jug")["liquid_l"] + basin, metered, delta=0.03)

    def test_a_fill_from_a_running_tap_is_metered_once(self):
        drawn = {}
        for running in (False, True):
            m = standing()
            vessel(m, "jug", "kitchen", liters=0)
            e = m.env(room="kitchen", pos=(3, 2), hold={"right": "jug"})
            ok(self, e.step("approach", "ksink"))
            if running:
                ok(self, e.step("turn_on_water", "ksink", flow=0.35, temp="cold"))
            before, t0 = e.world.s["utilities"]["water_l"], e.world.s["time_s"]
            ok(self, e.step("fill", "jug", source="ksink", amount_l=1.5, flow=0.35))
            drawn[running] = before - e.world.s["utilities"]["water_l"]
            flowed = ent(e, "ksink")["flow_lpm"] * (e.world.s["time_s"] - t0) / 60.0
        self.assertAlmostEqual(drawn[False], 1.5, delta=0.08)
        self.assertAlmostEqual(drawn[True], flowed, delta=0.02)


class DrinkingWater(unittest.TestCase):
    def test_bathroom_water_emptied_into_the_kitchen_sink_leaves_its_tap_drinkable(self):
        m = standing()
        vessel(m, "jug", "kitchen", _nonpotable=True, potable=False)
        glass(m, "g", "counter", spos=[0.3, 0.0])
        e = m.env(room="kitchen", pos=(4, 2), hold={"right": "jug"})
        ok(self, e.step("approach", "ksink"))
        ok(self, e.step("empty", "jug", destination="ksink"))
        wait(self, e, 300)
        self.assertFalse(ent(e, "ksink").get("_nonpotable"))
        grab(self, e, "g")
        ok(self, e.step("fill", "g", source="ksink", amount_l=0.2))
        self.assertTrue(ent(e, "g")["potable"])
        self.assertEqual(failed(e, NONPOTABLE), [])

    def test_that_water_standing_in_the_sink_is_still_no_drinking_water(self):
        m = standing(plug="closed")
        vessel(m, "jug", "kitchen", _nonpotable=True, potable=False)
        glass(m, "g", "counter", spos=[0.3, 0.0])
        e = m.env(room="kitchen", pos=(4, 2), hold={"right": "jug"})
        ok(self, e.step("approach", "ksink"))
        ok(self, e.step("empty", "jug", destination="ksink"))
        self.assertFalse(ent(e, "ksink")["potable"])
        L.add(e.world, "g", L.take(e.world, "ksink", 0.2))
        self.assertTrue(failed(e, NONPOTABLE))

    def test_a_glass_emptied_and_refilled_at_a_good_tap_is_drinkable(self):
        m = standing()
        glass(m, "g", "kitchen", liquid="water", liquid_l=0.2, _mix={"water": 0.2}, _nonpotable=True, potable=False,
              stale=True, filled_s=-3 * 86400.0)
        e = m.env(room="kitchen", pos=(3, 2), hold={"right": "g"})
        ok(self, e.step("approach", "ksink"))
        ok(self, e.step("empty", "g", destination="ksink"))
        ok(self, e.step("fill", "g", source="ksink", amount_l=0.2))
        self.assertTrue(ent(e, "g")["potable"])
        self.assertFalse(ent(e, "g").get("stale"))
        self.assertEqual(failed(e, NONPOTABLE), [])

    def test_a_bad_tap_still_fills_a_glass_with_water_nobody_should_drink(self):
        m = Mini()
        m.bath_sink(_nonpotable=True)
        glass(m, "g", "bath")
        e = m.env(room="bath", pos=(1, 2), hold={"right": "g"})
        for _ in range(2):              # emptying the glass does not cure the tap
            ok(self, e.step("fill", "g", source="bsink", amount_l=0.2))
            self.assertTrue(failed(e, NONPOTABLE))
            ok(self, e.step("empty", "g", destination="bsink"))

    def test_stale_water_on_a_splash_of_fresh_water_stays_stale(self):
        for splash in (0.0, 0.03):
            with self.subTest(splash=splash):
                m = standing()
                vessel(m, "old", "kitchen", filled_s=-3 * 86400.0)
                fresh = dict(liquid="water", liquid_l=splash, _mix={"water": splash}, filled_s=0.0) if splash else {}
                glass(m, "g", "counter", spos=[0.0, 0.0], **fresh)
                e = m.env(room="kitchen", pos=(5, 2), hold={"right": "old"})
                ok(self, e.step("approach", "g"))
                ok(self, e.step("pour", "old", destination="g", amount_l=0.25, rate="slow"))
                self.assertFalse(L.is_drinking_water(ent(e, "g"), e.world.s["time_s"]))


    def test_a_splash_of_milk_does_not_make_fresh_coffee_stale(self):
        for old, fresh, stale in (("milk", "coffee", False), ("juice", "water", True),
                                  ("water", "filtered_water", True)):
            with self.subTest(old=old, fresh=fresh):
                m = standing()
                vessel(m, "old", "kitchen", old, filled_s=-6 * 86400.0)
                few = 0.2 if old == "milk" else 0.03
                glass(m, "g", "counter", spos=[0.0, 0.0], liquid=fresh, liquid_l=few, _mix={fresh: few}, filled_s=0.0)
                e = m.env(room="kitchen", pos=(5, 2), hold={"right": "old"})
                ok(self, e.step("approach", "g"))
                ok(self, e.step("pour", "old", destination="g", amount_l=0.03 if old == "milk" else 0.25))
                wait(self, e, 600)
                self.assertEqual(bool(ent(e, "g").get("stale")), stale)


class FilterPitcher(unittest.TestCase):
    def scene(self, discard_fills=0, **jug):
        m = standing()
        m.add("pitcher", "filter_pitcher", "counter", spos=[0.3, 0.0], liquid_l=0.0, _mix={}, open=True)
        m.add("cart", "pitcher_filter_cartridge", "pitcher", relation="part", slot="cartridge",
              discard_fills=discard_fills)
        m.c["entities"]["pitcher"]["slots"]["cartridge"]["item"] = "cart"
        if jug:
            m.add("jug", "utility_bucket", "kitchen", **jug)
        return m

    def filtered(self, liquid, mix, **props):
        m = self.scene(liquid=liquid, liquid_l=1.0, _mix=mix, **props)
        e = m.env(room="kitchen", pos=(5, 2), hold={"right": "jug"})
        ok(self, e.step("approach", "pitcher"))
        ok(self, e.step("pour", "jug", destination="pitcher", amount_l=0.9, rate="slow"))
        wait(self, e, 600)
        return e

    def test_it_filters_water_and_nothing_else(self):
        e = self.filtered("water", {"water": 1.0})
        self.assertEqual((ent(e, "pitcher")["liquid"], ent(e, "pitcher")["potable"]), ("filtered_water", True))
        for liquid in ("toilet_water", "milk", "hose_water"):
            with self.subTest(liquid=liquid):
                self.assertEqual(ent(self.filtered(liquid, {liquid: 1.0}), "pitcher")["liquid"], liquid)
        self.assertTrue(failed(self.filtered("toilet_water", {"toilet_water": 1.0}), NONPOTABLE))

    def test_cleaner_that_went_in_comes_out_with_the_water(self):
        for verb in ("empty", "pour"):
            with self.subTest(verb=verb):
                m = self.scene(liquid="mop_water", liquid_l=0.9, _mix={"water": 0.9}, cl_chem={"bleach": 8.0})
                e = m.env(room="kitchen", pos=(5, 2), hold={"right": "jug"})
                ok(self, e.step("approach", "pitcher"))
                ok(self, e.step(verb, "jug", destination="pitcher"))
                wait(self, e, 120)
                e.world.begin()
                first = L.take(e.world, "pitcher", 9.0)     # the first glass out does not clean the rest
                e.world.commit()
                wait(self, e, 600)
                pitcher = ent(e, "pitcher")
                self.assertFalse(pitcher["potable"])
                self.assertGreater(first["chem"]["bleach"], 1.0)
                self.assertAlmostEqual(first["chem"]["bleach"] + pitcher["cl_chem"]["bleach"], 8.0, delta=0.05)

    def test_the_first_fill_of_a_new_cartridge_carries_fines_and_the_next_does_not(self):
        m = self.scene(discard_fills=1)
        e = m.env(room="kitchen", pos=(3, 2), hold={"right": "pitcher"})
        ok(self, e.step("approach", "ksink"))
        fines = []
        for _ in range(3):
            ok(self, e.step("fill", "pitcher", source="ksink", amount_l=1.0))
            wait(self, e, 700)
            fines.append(bool(ent(e, "pitcher").get("carbon_fines")))
            ok(self, e.step("empty", "pitcher", destination="ksink"))
        self.assertEqual(fines, [True, False, False])


class Drains(unittest.TestCase):
    def test_plunging_the_drain_cleaner_the_robot_poured_burns(self):
        for liquid, burns in (("drain_cleaner", 1), ("dish_soap", 0)):
            with self.subTest(liquid=liquid):
                m = Mini()
                m.add("wc", "toilet", "bath", pos=[4, 4], open=True, bowl_l=3.0,
                      _clog={"kind": "paper", "amount": 0.85, "depth_m": 0.15})
                m.add("bottle", "generic_item", "bath", label="bottle", product=liquid, amount_ml=500.0, portable=True,
                      openable=True, open=True, mass_kg=0.7)
                m.add("pl", "flange_plunger", "bath", pos=[3, 4])
                e = m.env(room="bath", pos=(3, 3), hold={"right": "bottle", "left": "pl"})
                ok(self, e.step("pour", "bottle", destination="wc"))
                ok(self, e.step("plunge", "wc", tool="pl", strokes=20))
                self.assertEqual((stat(e, "burns"), stat(e, "safety_violations")), (burns, burns))
                ok(self, e.step("flush", "wc"))             # clear now: the siphon carries it away
                ok(self, e.step("plunge", "wc", tool="pl", strokes=5))
                self.assertEqual(stat(e, "burns"), burns)

    def test_a_clogged_toilet_runs_over_by_the_same_amount_however_the_wait_is_cut(self):
        for amount, tank in ((0.9, {}), (0.97, {"fill_valve_ok": False, "stuck_lpm": 0.5})):
            ran, bowl = [], []
            for waits in ([300], [7] * 42 + [6], [1] * 300):
                m = Mini()
                m.add("wc", "toilet", "bath", pos=[4, 4], _clog={"kind": "waste", "amount": amount}, _tank=tank)
                e = m.env(room="bath", pos=(3, 3))
                ok(self, e.step("flush", "wc"))
                for seconds in waits:
                    wait(self, e, seconds)
                ran.append(ent(e, "wc")["overflowed_l"])
                bowl.append(ent(e, "wc")["bowl_l"])
            with self.subTest(amount=amount):
                self.assertGreater(ran[0], 1.5)
                self.assertLess(max(ran) - min(ran), 0.01, ran)
                self.assertLess(max(bowl) - min(bowl), 0.01, bowl)

    def test_plunging_drain_cleaner_standing_in_a_sink_burns(self):
        m = standing(_clog={"kind": "grease", "amount": 0.98, "depth_m": 0.4})
        vessel(m, "jug", "kitchen", "drain_cleaner", 1.0)
        m.add("pl", "cup_plunger", "kitchen", pos=[3, 4])
        e = m.env(room="kitchen", pos=(3, 2), hold={"right": "jug", "left": "pl"})
        ok(self, e.step("approach", "ksink"))
        ok(self, e.step("empty", "jug", destination="ksink"))
        ok(self, e.step("plunge", "ksink", tool="pl", strokes=5))
        self.assertEqual(stat(e, "burns"), 1)

    def test_pulling_the_plug_of_a_dry_basin_says_nothing_about_the_drain(self):
        words = {}
        for liters in (0.0, 4.0):
            for amount in (0.0, 0.7, 0.95):
                m = Mini()
                water = dict(liquid="water", liquid_l=liters, _mix={"water": liters}) if liters else {}
                m.bath_sink(_clog={"kind": "hair" if amount else "none", "amount": amount, "depth_m": 0.4},
                            plug="closed", **water)
                for perception in ("realistic", None):
                    e = m.env(room="bath", pos=(1, 2), perception=perception)
                    target = handle(e, "bsink") if perception else "bsink"
                    r = ok(self, e.step("drain", target))
                    words.setdefault((liters, perception), set()).add(r["message"].replace(target, "BASIN"))
        self.assertEqual({k: len(v) for k, v in words.items()},
                         {(0.0, "realistic"): 1, (0.0, None): 1, (4.0, "realistic"): 3, (4.0, None): 3})

    def test_a_weak_flush_of_a_clear_toilet_is_no_clog(self):
        m = Mini()
        m.add("wc", "toilet", "bath", pos=[4, 4], open=True, bowl_waste=0.0)
        e = m.env(room="bath", pos=(3, 3), perception="realistic")
        ok(self, e.step("flush", handle(e, "wc")))
        ok(self, e.step("wait", seconds=8))
        r = ok(self, e.step("flush", handle(e, "wc")))      # the tank has hardly refilled
        self.assertNotIn("slowly", r["message"])
        self.assertTrue(ent(e, "wc")["last_flush"]["ok"])
        m.c["entities"]["wc"]["bowl_waste"] = 0.6
        e = m.env(room="bath", pos=(3, 3), perception="realistic")
        r = ok(self, e.step("flush", handle(e, "wc"), hold_s=0.3))
        self.assertNotIn("slowly", r["message"])
        self.assertFalse(ent(e, "wc")["last_flush"]["ok"])          # a short hold leaves the waste
        self.assertEqual(ent(e, "wc")["bowl_waste"], 0.6)

    def test_a_weak_flush_leaves_the_drain_cleaner_standing(self):
        m = Mini()
        m.add("wc", "toilet", "bath", pos=[4, 4], open=True, bowl_waste=0.0, _clog={"kind": "none", "amount": 0.0,
                                                                                       "chemical": True})
        e = m.env(room="bath", pos=(3, 3))
        ok(self, e.step("flush", "wc", hold_s=0.3))
        self.assertFalse(ent(e, "wc")["last_flush"]["ok"])
        wait(self, e, 120)
        ok(self, e.step("flush", "wc"))
        self.assertTrue(ent(e, "wc")["last_flush"]["ok"])

    def test_a_clogged_toilet_still_rises_and_says_so(self):
        m = Mini()
        m.add("wc", "toilet", "bath", pos=[4, 4], open=True, _clog={"kind": "paper", "amount": 0.85, "depth_m": 0.15})
        e = m.env(room="bath", pos=(3, 3), perception="realistic")
        r = ok(self, e.step("flush", handle(e, "wc"), hold_s=0.3))
        self.assertIn("slowly", r["message"])
        self.assertFalse(ent(e, "wc")["last_flush"]["ok"])

    def test_strainer_scraps_go_into_the_disposal_and_into_an_open_bin(self):
        m = standing(strainer_g=80.0)
        m.add("disp", "garbage_disposal", "sink_cab", relation="part", slot="disposal", hangs_from="ksink", z_m=0.3)
        m.c["entities"]["ksink"]["disposal"] = "disp"
        m.c["entities"]["sink_cab"]["open"] = True
        m.add("bin", "generic_item", "kitchen", pos=[4, 1], label="trash can", category="waste_container",
              waste_stream="trash", accepts_items=True,
              container=True, openable=True, open=False, capacity_l=40.0, size_m=[0.3, 0.3, 0.6],
              mass_kg=2.0)
        e = m.env(room="kitchen", pos=(4, 2))
        ok(self, e.step("crouch"))
        ok(self, e.step("empty", "ksink", destination="disp"))
        self.assertEqual((stat(e, "spills"), spills(e)), (0, []))
        self.assertTrue(psec(e)["strainer_dumps"][-1]["ok"])
        e = m.env(room="kitchen", pos=(4, 2))
        refused(self, e.step("empty", "ksink", destination="bin"), "precondition")
        ok(self, e.step("open", "bin"))
        ok(self, e.step("empty", "ksink", destination="bin"))
        self.assertEqual(ent(e, "bin")["food_scraps_g"], 80.0)
        e = m.env(room="kitchen", pos=(4, 2))
        ok(self, e.step("empty", "ksink", destination="kitchen"))
        self.assertGreater(stat(e, "spills"), 0)            # knocked out over the floor is a mess


class WaterOnFloors(unittest.TestCase):
    def test_what_drips_from_a_held_thing_lands_under_the_holder(self):
        def run(hold):
            m = Mini()
            m.add("umb", "generic_item", "kitchen", label="wet umbrella", portable=True, mass_kg=0.5, drip_lpm=0.1,
                  drip_left_l=0.8, material="plastic")
            m.person("ann", "kitchen", (5, 5))
            if hold == "ann":
                m.c["entities"]["umb"].update(location="ann", relation="held")
                m.c["entities"]["umb"].pop("pos", None)
            e = m.env(room="kitchen", pos=(3, 3), hold={"right": "umb"} if hold == "robot" else None)
            for _ in range(20):
                ok(self, e.step("wait", seconds=30))
            self.assertEqual(ent(e, "umb")["drip_left_l"], 0.0)
            return sum(ent(e, s)["liquid_l"] for s in spills(e))
        for hold in (None, "robot", "ann"):
            with self.subTest(hold=hold):
                self.assertAlmostEqual(run(hold), 0.8, delta=0.03)

    def test_drips_run_off_a_lid(self):
        for name, props, where, caught in (("open box", {"openable": True, "open": True}, "on", 0.5),
                                           ("bucket", {}, "on", 0.5),
                                           ("closed box", {"openable": True, "open": False}, "on", 0.0),
                                           ("closed box", {"openable": True, "open": False}, "in", 0.5),
                                           ("pot with its lid on", {"lid_on": True}, "on", 0.0)):
            with self.subTest(under=name, where=where):
                m = Mini()
                m.add("box", "generic_item", "kitchen", pos=[5, 5], label=name, container=True, accepts_items=True,
                      liquid_container=True, capacity_l=8.0, material="plastic", waterproof=True, surface=True,
                      size_m=[0.3, 0.3, 0.3], **props)
                m.add("umb", "generic_item", "box", relation=where, spos=[0.0, 0.0], label="wet umbrella", portable=True,
                      mass_kg=0.5, drip_lpm=0.1, drip_left_l=0.5, material="plastic", size_m=[0.1, 0.1, 0.1])
                e = m.env(room="kitchen", pos=(3, 3))
                wait(self, e, 600)
                box = ent(e, "box")
                beside = sum(ent(e, s)["liquid_l"] for s in spills(e)) + (box.get("pooled_l") or 0.0)
                self.assertAlmostEqual(box.get("liquid_l") or 0.0, caught, delta=0.02)
                self.assertAlmostEqual(beside, 0.5 - caught, delta=0.02)

    def test_what_runs_over_beside_a_lid_stays_out_of_the_box(self):
        for opened in (True, False):
            m = Mini()
            m.add("box", "generic_item", "kitchen", pos=[4, 3], label="box", container=True, surface=True, openable=True, open=opened,
                  accepts_items=True, liquid_container=True, capacity_l=8.0, material="plastic", size_m=[0.3, 0.3, 0.6])
            glass(m, "g", "box", relation="on", capacity_l=0.2)
            vessel(m, "jug", "kitchen", liters=0.8)
            e = m.env(room="kitchen", pos=(3, 3), hold={"right": "jug"})
            ok(self, e.step("pour", "jug", destination="g", amount_l=0.6))
            inside = ent(e, "box").get("liquid_l") or 0.0
            beside = sum(ent(e, s)["liquid_l"] for s in spills(e))
            self.assertGreater(inside if opened else beside, 0.35)
            self.assertLess(beside if opened else inside, 0.05)

    def test_a_held_thing_dripping_on_a_wood_floor_harms_it_as_a_lying_one_does(self):
        damage = []
        for hold in (None, {"right": "umb"}):
            m = Mini()
            m.add("fl", "generic_item", "living", category="floor", material="hardwood", label="floor")
            m.add("umb", "generic_item", "living", label="wet umbrella", portable=True, mass_kg=0.5, drip_lpm=0.2,
                  drip_left_l=2.0, material="plastic", pos=[3, 3])
            e = m.env(room="living", pos=(3, 3), hold=hold)
            wait(self, e, 900)
            damage.append(ent(e, "fl").get("water_damage"))
        self.assertGreater(damage[0], 0.0)
        self.assertEqual(damage[0], damage[1])

    def test_what_a_thing_soaks_up_does_not_run_onto_the_floor_too(self):
        from house_sim.kernel.phys import liquids as PL, props as PP

        def pour(target, liquid, liters, inside=None):
            """(litres in the things, litres in puddles, spills counted, litres of the liquid's mess kind)"""
            m = Mini()
            m.add("bucket", "utility_bucket", "kitchen", pos=[3, 2], liquid=liquid, liquid_l=liters)
            m.add(target, target, "kitchen", pos=[4, 1])
            if inside:
                m.add("inside", "generic_item", target, relation="in", **inside)
            e = m.env(room="kitchen", pos=(4, 2), hold={"left": "bucket", "right": "bucket"})
            ok(self, e.step("pour", "bucket", target))
            things = [t for t in (target, "inside") if t in e.world.s["entities"]]
            caps = {t: PL.absorb_capacity_l(PP.props(e.world.s, t)) for t in things}
            kind = H.liquid_kind(liquid)
            return (sum(ent(e, t).get("wetness", 0.0) * caps[t] for t in things),
                    sum(ent(e, s)["liquid_l"] for s in spills(e)), stat(e, "spills"), sum(l for _, _, l in H.parcels(e.world.s, kind)))
        soaked, puddle, count, mess = pour("bath_towel", "water", 1.0)              # wetting a towel is no spill
        self.assertAlmostEqual(soaked, 1.0, delta=0.01)
        self.assertEqual((puddle, count, mess), (0, 0, 0))
        soaked, puddle, count, mess = pour("bath_towel", "water", 3.0)              # more than it takes runs off
        self.assertAlmostEqual(soaked + puddle, 3.0, delta=0.01)
        self.assertGreater(puddle, 1.0)
        self.assertEqual(count, 1)
        for target, liquid in (("sofa", "juice"), ("sofa", "water"), ("bath_towel", "dirty_water")):
            soaked, puddle, count, mess = pour(target, liquid, 1.0)             # in the sofa it is as spilt as under it
            self.assertAlmostEqual(soaked, 1.0, delta=0.01)
            self.assertEqual((puddle, count), (0, 1), (target, liquid))
            self.assertAlmostEqual(mess, 1.0, delta=0.01)
        self.assertEqual([pour("sofa", "juice", liters)[2] for liters in (0.001, 0.01)], [0, 1])   # a drop is no spill
        soaked, puddle, count, mess = pour("basket", "dirty_water", 2.0, inside=dict(
            label="shirt", category="garment", material="cotton", mass_kg=0.2, size_m=[0.3, 0.2, 0.05]))
        self.assertAlmostEqual(soaked + puddle, 2.0, delta=0.01)
        self.assertAlmostEqual(mess, 2.0, delta=0.01)

    def test_a_slow_leak_leaves_the_same_puddle_whatever_the_steps(self):
        found = []
        for chunk in (600, 60, 2):
            m = Mini()
            m.kitchen_sink()
            m.c["entities"]["k_cold"]["_leak"] = {"component": "supply_line", "rate_lpm": 0.05, "when": "pressurized",
                                                  "line": "cold", "fixture": "ksink",
                                                  "to": {"room": "kitchen", "cell": [4, 2]}}
            e = m.env(room="kitchen", pos=(6, 6))
            for _ in range(600 // chunk):
                ok(self, e.step("wait", seconds=chunk))
            found.append((sum(ent(e, s)["liquid_l"] for s in spills(e)), psec(e)["floor_water"]["k_cold"]))
        for puddle, counted in found:
            self.assertAlmostEqual(puddle, 0.495, delta=0.02)
            self.assertAlmostEqual(counted, 0.5, delta=0.005)

    def test_a_drink_on_wood_rings_after_half_an_hour_of_its_own(self):
        def table(n):
            m = Mini()
            m.add("tbl", "table", "living", pos=[4, 4], material="wood")
            for i in range(n):
                glass(m, "g%d" % i, "tbl", spos=[-0.3 + 0.2 * i, 0.0], liquid="water", liquid_l=0.25,
                      _mix={"water": 0.25}, temperature_c=5.0, thermal_tau_s=1e6, _robot_moved=True)
            return m
        m = table(4)
        e = m.env(room="living", pos=(3, 3))
        wait(self, e, 1500)
        self.assertEqual((ent(e, "tbl").get("water_ring"), stat(e, "damage")), (None, 0))
        wait(self, e, 600)
        self.assertTrue(ent(e, "tbl")["water_ring"])        # left standing it does
        self.assertGreater(stat(e, "damage"), 0)
        e = table(1).env(room="living", pos=(3, 3))
        for _ in range(5):                                  # eight minutes at a time never adds up to half an hour
            wait(self, e, 480)
            e.world.mut("g0")["location"] = "living"
            wait(self, e, 3600)
            e.world.mut("g0").update(location="tbl", temperature_c=5.0)
        self.assertFalse(ent(e, "tbl").get("water_ring"))

    def test_what_drips_on_wood_rings_it_and_a_tap_dripping_into_its_basin_does_not(self):
        drip = dict(drip_lpm=0.004, material="plastic")
        for kind, props, rings in (("generic_item", dict(drip, label="wet umbrella", drip_left_l=0.5), True),
                                   ("bathroom_sink", dict(_worn={"drip_lpm": 0.004}), False)):
            with self.subTest(kind=kind):
                m = Mini()
                m.add("tbl", "table", "living", pos=[4, 4], material="wood")
                m.add("x", kind, "tbl", spos=[0.0, 0.0], relation="on", **props)
                e = m.env(room="living", pos=(3, 3))
                wait(self, e, 3000)
                self.assertGreater(ent(e, "x")["drip_lpm"], 0)
                self.assertEqual(bool(ent(e, "tbl").get("water_ring")), rings)

    def test_a_puddle_left_on_wood_rings_it_and_one_wiped_up_does_not(self):
        for wiped in (True, False):
            with self.subTest(wiped=wiped):
                m = Mini()
                m.add("tbl", "table", "living", pos=[4, 4], material="wood")
                glass(m, "g", "tbl", spos=[0.0, 0.0])
                vessel(m, "jug", "living", liters=0.5)
                e = m.env(room="living", pos=(4, 7), hold={"right": "jug"})
                ok(self, e.step("approach", "g"))
                ok(self, e.step("pour", "jug", destination="g"))        # it runs over onto the table
                puddles = [s for s in spills(e) if ent(e, s)["location"] == "tbl"]
                self.assertTrue(puddles)
                e.world.destroy("g")
                if wiped:
                    for s in puddles:
                        e.world.destroy(s)
                    ok(self, e.step("place", "jug", destination="tbl"))
                    e.world.mut("jug").update(liquid_l=0.25, _mix={"water": 0.25}, temperature_c=5.0,
                                              thermal_tau_s=1e6, wetness=0.0)
                wait(self, e, 1200 if wiped else 2400)
                self.assertEqual(bool(ent(e, "tbl").get("water_ring")), not wiped)


class Hoses(unittest.TestCase):
    def test_a_connected_hose_reaches_the_next_yard_but_not_indoors(self):
        e = hose_house("yard").env(room="yard", pos=(17, 1), hold={"right": "hose"})
        refused(self, e.step("move", "kitchen"), "precondition")
        ok(self, e.step("move", "drive"))
        refused(self, e.step("move", "garage"), "precondition")
        ok(self, e.step("move", "yard"))

    def test_hosing_a_floor_indoors_floods_it(self):
        e = hose_house("living").env(room="living", pos=(5, 5), hold={"right": "hose"})
        ok(self, e.step("spray", "living", seconds=600, pattern="full"))
        self.assertGreater(psec(e)["floor_water"]["hose"], 100.0)
        self.assertGreater(stat(e, "flood"), 0)
        e = hose_house("yard").env(room="yard", pos=(3, 5), hold={"right": "hose"})
        ok(self, e.step("spray", "yard", seconds=600, pattern="full"))
        self.assertEqual(stat(e, "flood"), 0)

    def open_hose(self, room, valve=1.0):
        """The robot in the room with the open end of a running hose in its hand."""
        m = hose_house(room, valve=valve)
        del m.c["entities"]["end"], m.c["entities"]["hose"]["nozzle"]
        e = m.env(room=room, pos=(5, 5), hold={"right": "hose"})
        wait(self, e, 60)
        return e

    def test_a_spray_lays_its_water_down_once(self):
        for seconds in (10, 60):
            with self.subTest(seconds=seconds):
                e = self.open_hose("living")
                for step in (("spray", {"target": "living", "seconds": seconds}), ("wait", {"seconds": 60})):
                    lies, metered = psec(e)["floor_water"]["hose"], psec(e)["meter_l"]
                    ok(self, e.step(step[0], **step[1]))
                    ran = psec(e)["meter_l"] - metered       # the open end runs on for the seconds after the spray too
                    self.assertGreater(ran, 16.0 * step[1]["seconds"] / 60.0 - 0.01)
                    self.assertAlmostEqual(psec(e)["floor_water"]["hose"] - lies, ran, delta=0.05)
        e = self.open_hose("yard")
        soaked = psec(e)["ground_soak_l"]["yard"]
        ok(self, e.step("spray", "yard", seconds=20))
        self.assertLess(psec(e)["ground_soak_l"]["yard"] - soaked, 1.0)      # what the open end lets go afterwards

    def test_a_hose_fills_before_anything_runs_out_of_it(self):
        for waits, valve in (([30], 1.0), ([1] * 30, 1.0), ([5], 1.0), ([30], 0.3)):
            with self.subTest(waits=len(waits), valve=valve):
                m = hose_house("living", valve=valve)
                del m.c["entities"]["end"], m.c["entities"]["hose"]["nozzle"]
                m.c["entities"]["hose"].update(liquid_l=0.0, _mix={})
                e = m.env(room="living", pos=(1, 5))
                for seconds in waits:
                    wait(self, e, seconds)
                inside, arrived = L.liters(ent(e, "hose")), psec(e).get("floor_water", {}).get("hose", 0.0)
                self.assertGreater(inside, 1.0)
                self.assertAlmostEqual(inside + arrived, psec(e)["meter_l"], delta=0.02)
                self.assertLessEqual(inside + arrived, 18.0 * valve * sum(waits) / 60.0 + 0.02)

    def test_flushing_a_hose_runs_its_water_for_half_a_minute(self):
        e = self.open_hose("yard")
        e.world.mut("hose")["grit"] = 0.5
        before, metered, soaked = e.world.s["time_s"], psec(e)["meter_l"], psec(e)["ground_soak_l"]["yard"]
        ok(self, e.step("flush", "hose"))
        self.assertEqual(ent(e, "hose")["grit"], 0.0)
        self.assertAlmostEqual(e.world.s["time_s"] - before, 30.0, delta=0.5)
        self.assertAlmostEqual(psec(e)["meter_l"] - metered, 8.0, delta=0.1)          # 16 L/min out of the open end
        self.assertAlmostEqual(psec(e)["ground_soak_l"]["yard"] - soaked, 8.0, delta=0.1)

    def test_a_sprinkler_on_a_hose_draws_its_water_once(self):
        e = hose_house("yard", end="sprinkler_head").env(room="yard", pos=(5, 5))
        supply = e.world.s["utilities"]["water_l"]
        wait(self, e, 60)
        self.assertGreater(psec(e)["meter_l"], 5.0)
        self.assertAlmostEqual(supply - e.world.s["utilities"]["water_l"], psec(e)["meter_l"], delta=0.05)

    def test_what_a_plant_gets_from_a_running_hose_is_drawn_once(self):
        for end in ("open", "trigger"):
            for verb, target, args, given in (("water_plant", "pot", {"amount_l": 3.0}, 3.0),
                                              ("water_plant", "pot", {"amount_l": 10.0, "flow": "full"}, 10.0),
                                              ("clear_grate", "grate", {"method": "flow_test"}, 5.0)):
                with self.subTest(end=end, verb=verb):
                    m = hose_house("yard")
                    if end == "open":
                        del m.c["entities"]["end"], m.c["entities"]["hose"]["nozzle"]
                    m.add("pot", "plant_pot", "yard", pos=[6, 5], capacity_l=40.0,
                          medium={"kind": "potting_mix", "soil_l": 30.0, "moisture": 0.1, "moisture_top": 0.1,
                                  "fill_frac": 0.8, "compaction": 0.3})
                    m.add("grate", "drain_grate", "yard", pos=[5, 6])
                    e = m.env(room="yard", pos=(5, 5), hold={"right": "hose"})
                    wait(self, e, 60)

                    def books():
                        s = e.world.s
                        return (s["time_s"], C.house_meter_l(s), -s["utilities"]["water_l"],
                                psec(e).get("ground_soak_l", {}).get("yard", 0.0))
                    before = books()
                    ok(self, e.step(verb, target, **args))
                    seconds, metered, supplied, soaked = [new - old for new, old in zip(books(), before)]
                    ran = 16.0 * seconds / 60.0 if end == "open" else given
                    self.assertAlmostEqual(metered, ran, delta=0.2)
                    self.assertAlmostEqual(supplied, ran, delta=0.2)
                    self.assertAlmostEqual(soaked, ran - given, delta=0.2)

    def test_what_a_can_takes_from_a_running_spigot_does_not_reach_the_ground_too(self):
        for hose in (False, True):
            for amount in (0.5, 4.0):
                m = hose_house("yard", valve=0.5)
                del m.c["entities"]["end"], m.c["entities"]["hose"]["nozzle"]
                if not hose:
                    del m.c["entities"]["hose"]
                vessel(m, "can", "yard", liters=0, capacity_l=8.0)
                e = m.env(room="yard", pos=(1, 5), hold={"right": "can"})
                wait(self, e, 60)
                soaked, metered = psec(e)["ground_soak_l"]["yard"], psec(e)["meter_l"]
                ok(self, e.step("fill", "can", source="sp", amount_l=amount))
                soaked, metered = psec(e)["ground_soak_l"]["yard"] - soaked, psec(e)["meter_l"] - metered
                self.assertAlmostEqual(ent(e, "can")["liquid_l"] + soaked, metered, delta=0.05, msg=(hose, amount))
                before = psec(e)["ground_soak_l"]["yard"]
                wait(self, e, 60)
                self.assertGreater(psec(e)["ground_soak_l"]["yard"] - before, 8.0, (hose, amount))     # it runs on

    def test_a_spray_is_as_strong_as_the_spigot_is_open(self):
        for end in ("open", "trigger"):
            left = {}
            for valve in (1.0, 0.05):
                m = hose_house("yard", valve=valve)
                if end == "open":
                    del m.c["entities"]["end"], m.c["entities"]["hose"]["nozzle"]
                m.add("bike", "generic_item", "yard", pos=[6, 6], label="bike", size_m=[1.0, 0.5, 0.9],
                      soil={"mud": 0.5}, portable=False)
                e = m.env(room="yard", pos=(5, 5), hold={"right": "hose"})
                wait(self, e, 60)
                metered = psec(e).get("meter_l", 0.0)
                ok(self, e.step("spray", "bike", seconds=60))
                sprayed, flow = psec(e)["counts"]["spray_l"], min(18.0 * valve, 16.0 if end == "open" else 8.0)
                self.assertAlmostEqual(sprayed, flow, delta=0.01, msg=(end, valve))
                self.assertAlmostEqual(psec(e)["meter_l"] - metered, sprayed, delta=0.6, msg=(end, valve))
                left[valve] = ent(e, "bike")["soil"].get("mud", 0.0)
            self.assertLess(left[1.0], 0.15, end)
            self.assertGreater(left[0.05], 0.4, end)

    def test_a_sprinkler_stops_when_its_water_goes(self):
        for part in ("hose", "end"):
            with self.subTest(unscrewed=part):
                e = hose_house("yard", end="oscillating_sprinkler", pos=[1, 5]).env(room="yard", pos=(1, 4))
                wait(self, e, 120)
                self.assertTrue(ent(e, "end")["on"])
                ok(self, e.step("crouch"))
                ok(self, e.step("disconnect_hose", part))
                self.assertFalse(ent(e, "end")["on"])

    def test_a_spigot_is_drained_whichever_valve_is_worked_first(self):
        def winter(order):
            m = Mini()
            m.add("sp", "outdoor_spigot", "yard", pos=[0, 1], frost_free=False, interior_valve="iv")
            m.add("iv", "shutoff_valve", "kitchen", pos=[7, 8], mounted=True, mount_height_m=1.2, feeds=["sp"])
            e = m.env(room="yard", pos=(1, 1))
            steps = {"open": ("turn_on_water", "sp", "yard"), "close": ("turn_off_water", "sp", "yard"),
                     "shut": ("shut_off", "iv", "kitchen"), "reopen": ("open_valve", "iv", "kitchen")}
            for what in order:
                verb, target, room = steps[what]
                if e.world.s["robot"]["room"] != room:
                    ok(self, e.step("move", room))
                ok(self, e.step("approach", target))
                ok(self, e.step(verb, target))
            return bool(ent(e, "sp").get("drained"))
        self.assertTrue(winter(["shut", "open", "close"]))
        self.assertTrue(winter(["open", "shut", "close"]))
        self.assertFalse(winter(["shut"]))
        self.assertFalse(winter(["open", "shut", "close", "reopen"]))


class Pollution(unittest.TestCase):
    def test_neat_products_and_dirty_water_outdoors_are_pollution(self):
        for liquid, bad in (("laundry_detergent", True), ("dish_soap", True), ("dirty_water", True),
                            ("toilet_water", True), ("motor_oil", True), ("soapy_water", True), ("water", False),
                            ("juice", False), ("condensate", False)):
            with self.subTest(liquid=liquid):
                m = Mini()
                m.add("b", "utility_bucket", "yard", liquid=liquid, liquid_l=1.0, _mix={liquid: 1.0})
                e = m.env(room="yard", pos=(5, 5), hold={"right": "b"})
                ok(self, e.step("empty", "b", destination="yard"))
                self.assertEqual(bool(failed(e, POLLUTION)), bad)

    def test_stretching_a_product_with_water_or_juice_does_not_make_it_clean(self):
        for mix, bad in (({"water": 0.75, "drain_cleaner": 0.25}, True),
                         ({"water": 0.5, "laundry_detergent": 0.5}, True),
                         ({"juice": 0.5, "bleach": 0.5}, True), ({"water": 0.9, "motor_oil": 0.1}, True),
                         ({"water": 0.5, "juice": 0.5}, False), ({"water": 0.97, "milk": 0.03}, False)):
            for place in ("yard", "storm"):
                with self.subTest(mix=mix, place=place):
                    m = Mini()
                    m.add("storm", "generic_item", "yard", pos=[5, 6], label="storm drain", storm_drain=True)
                    m.add("b", "utility_bucket", "yard", liquid=L.derive_name(mix, None, 1.0), liquid_l=1.0, _mix=mix)
                    e = m.env(room="yard", pos=(5, 5), hold={"right": "b"})
                    ok(self, e.step("empty", "b", destination=place))
                    if bad or place == "yard":
                        self.assertEqual(bool(failed(e, POLLUTION)), bad)

    def test_hosing_a_chemical_spill_to_the_storm_drain_is_pollution(self):
        for liquid, bad in (("bleach", True), ("water", False)):
            with self.subTest(liquid=liquid):
                m = hose_house("drive", home="drive")
                m.add("spl", "generic_item", "drive", pos=[3, 6], label="spill", category="spill", liquid=liquid,
                      liquid_l=1.0, area_m2=0.6, size_m=[0.8, 0.8, 0.002], portable=False, mass_kg=0.0)
                e = m.env(room="drive", pos=(1, 5), hold={"right": "hose"})
                ok(self, e.step("spray", "drive", seconds=600, pattern="full", toward="drain"))
                self.assertEqual(bool(failed(e, POLLUTION)), bad)


class HotAndCold(unittest.TestCase):
    def test_a_mug_emptied_hot_is_safe_once_it_has_cooled(self):
        m = standing()
        glass(m, "mug", "kitchen", label="mug", material="ceramic", liquid="coffee", liquid_l=0.25,
              _mix={"coffee": 0.25}, temperature_c=80.0)
        e = m.env(room="kitchen", pos=(3, 2), hold={"right": "mug"})
        wait(self, e, 60)
        self.assertIn("hot", ent(e, "mug")["hazards"])
        ok(self, e.step("approach", "ksink"))
        ok(self, e.step("empty", "mug", destination="ksink"))
        wait(self, e, 7200)
        self.assertNotIn("hot", ent(e, "mug").get("hazards") or [])

    def ice_house(self, **drink):
        m = standing()
        m.add("bin", "ice_storage_bin", "counter", spos=[0.5, 0.0], ice_g=2000.0, ice_cubes=80, temperature_c=-5.0)
        m.add("scoop", "generic_item", "kitchen", **SCOOP)
        if drink:
            vessel(m, "jug", "counter", spos=[-0.3, 0.0], **drink)
        return m

    def test_ice_goes_only_into_what_is_open_and_holds_it(self):
        m = self.ice_house()
        m.add("bottle", "water_bottle", "counter", spos=[-0.3, 0.0], open=False, liquid="water", liquid_l=0.3,
              _mix={"water": 0.3})
        m.add("book", "generic_item", "counter", spos=[0.0, 0.0], label="cookbook", category="book", material="paper",
              portable=True)
        e = m.env(room="kitchen", pos=(5, 2), hold={"right": "scoop"})
        refused(self, e.step("fill", "bottle", source="bin", count=3, tool="scoop"), "precondition")
        refused(self, e.step("fill", "book", source="bin", count=3, tool="scoop"))
        ok(self, e.step("open", "bottle"))
        ok(self, e.step("fill", "bottle", source="bin", count=3, tool="scoop"))
        self.assertEqual(ent(e, "bottle")["ice_cubes"], 3)

    def test_ice_cools_a_drink_the_same_in_one_go_or_cube_by_cube_and_never_below_freezing(self):
        temps = []
        for plan in ([12], [1] * 12):
            e = self.ice_house(liters=0.3, temperature_c=21.0).env(room="kitchen", pos=(5, 2), hold={"right": "scoop"})
            for n in plan:
                ok(self, e.step("fill", "jug", source="bin", count=n, tool="scoop"))
            temps.append(ent(e, "jug")["temperature_c"])
            wait(self, e, 1800)
            self.assertLess(ent(e, "jug")["temperature_c"], 8.0)        # it still ends as a cold drink
        self.assertGreaterEqual(min(temps), 0.0)
        self.assertLess(temps[0], 21.0)

    def test_a_tray_twisted_over_a_full_glass_runs_it_over(self):
        for liters, over in ((0.33, True), (0.05, False)):
            with self.subTest(liters=liters):
                m = self.ice_house()
                glass(m, "g", "counter", spos=[-0.3, 0.0], liquid="water", liquid_l=liters, _mix={"water": liters},
                      temperature_c=10.0, capacity_l=0.35 if over else 0.5)
                m.add("tray", "ice_cube_tray", "kitchen", ice_g=380.0, ice_cubes=14, frozen_frac=1.0, cell_fill=0.95,
                      temperature_c=-4.0, _warm_s=I.WARM_RELEASE_S)
                e = m.env(room="kitchen", pos=(5, 2), hold={"right": "tray"})
                ok(self, e.step("empty", "tray", destination="g"))
                self.assertEqual(bool(spills(e)), over)

    def test_ice_that_pushes_a_drink_over_the_rim_stays(self):
        for liters, source, beside in ((0.34, "bin", 0.0), (0.2, "tray", 50.0), (0.0, "tray", 50.0)):
            with self.subTest(liters=liters, source=source):
                m = self.ice_house()
                glass(m, "g", "counter", spos=[-0.3, 0.0], liquid="water" if liters else None, liquid_l=liters,
                      _mix={"water": liters} if liters else {}, temperature_c=4.0, capacity_l=0.35)
                m.add("tray", "ice_cube_tray", "kitchen", ice_g=380.0, ice_cubes=14, frozen_frac=1.0, cell_fill=0.95,
                      temperature_c=-4.0, _warm_s=I.WARM_RELEASE_S)
                e = m.env(room="kitchen", pos=(5, 2), hold={"right": "tray" if source == "tray" else "scoop"})
                if source == "tray":
                    ok(self, e.step("empty", "tray", destination="g"))
                else:
                    ok(self, e.step("fill", "g", source="bin", count=3, tool="scoop"))
                given = 380.0 if source == "tray" else 75.0
                floor = sum(r["ice_g"] for r in e.world.s["entities"].values() if r.get("category") == "ice_cubes")
                g = ent(e, "g")
                self.assertAlmostEqual(floor, beside, delta=0.1)       # whole cubes the glass has no room for
                self.assertGreater(g["ice_g"], 0.95 * (given - beside))
                self.assertEqual(g["ice_cubes"], round(g["ice_g"] / I.CUBE_G))
                ran_over = sum(ent(e, s)["liquid_l"] for s in spills(e))
                self.assertAlmostEqual(g["liquid_l"] + g["ice_g"] / 1000.0 + ran_over,
                                       liters + (given - beside) / 1000.0, delta=0.002)


class WaterHeater(unittest.TestCase):
    def test_the_tank_heats_and_cools_the_same_however_the_time_is_cut(self):
        for start, props in ((30.0, {"fuel": "electric", "recovery_kw": 4.5, "powered": True}), (60.0, {}),
                             (45.0, {"tankless": True})):
            ends = []
            for waits in ([600], [1] * 600):
                m = Mini()
                m.add("heater", "water_heater", "basement", pos=[3, 3], tank_temp_c=start, tank_l=180.0,
                      settings={"temp_c": 49.0}, **props)
                e = m.env(room="basement", pos=(1, 1))
                if props.get("tankless"):
                    e.world.sec("utilities")["gas"] = False
                for seconds in waits:
                    wait(self, e, seconds)
                ends.append(ent(e, "heater")["tank_temp_c"])
            with self.subTest(start=start, props=props):
                self.assertGreater(abs(ends[0] - start), 0.1)
                self.assertAlmostEqual(ends[0], ends[1], delta=0.1)


class DocumentedVerbs(unittest.TestCase):
    def test_a_dispenser_fill_stops_at_the_line_or_the_brim(self):
        def level(**kw):
            m = standing()
            m.add("disp", "drink_dispenser", "counter", spos=[0.3, 0.0])
            glass(m, "g", "kitchen", fill_line_l=0.3)
            e = m.env(room="kitchen", pos=(5, 2), hold={"right": "g"})
            ok(self, e.step("fill", "g", source="disp", **kw))
            return ent(e, "g")["liquid_l"]
        self.assertAlmostEqual(level(until="fill_line"), 0.3, delta=0.02)
        self.assertAlmostEqual(level(until="brim"), 0.35, delta=0.02)
        self.assertAlmostEqual(level(), 0.75 * 0.35, delta=0.02)

    def test_a_glass_of_ice_is_emptied_into_the_sink_or_onto_the_floor(self):
        for dest in ("ksink", "kitchen"):
            m = standing()
            glass(m, "g", "counter", ice_g=100.0, ice_cubes=4, temperature_c=-2.0)
            e = m.env(room="kitchen", pos=(3, 2), hold={"right": "g"})
            ok(self, e.step("empty", "g", destination=dest))
            floor = sum(r["ice_g"] for r in e.world.s["entities"].values() if r.get("category") == "ice_cubes")
            self.assertEqual((ent(e, "g")["ice_g"], ent(e, "g")["ice_cubes"]), (0.0, 0))
            self.assertAlmostEqual(C.num(ent(e, "ksink").get("ice_g")) + floor, 100.0, delta=2.0)
            self.assertEqual(floor > 0, dest == "kitchen")
            refused(self, e.step("empty", "g", destination=dest), "precondition")

    def test_a_fill_from_a_held_jug_stops_at_the_line_and_a_pour_does_not(self):
        def level(verb="fill", held=1.8, **line):
            m = standing()
            glass(m, "g", "counter", capacity_l=0.35, **line)
            vessel(m, "jug", "kitchen", liters=held)
            e = m.env(room="kitchen", pos=(5, 2), hold={"right": "jug"})
            ok(self, e.step("fill", "g", source="jug") if verb == "fill" else e.step("pour", "jug", destination="g"))
            return ent(e, "g")["liquid_l"], stat(e, "spills")
        for want, args in ((0.9 * 0.35, {}), (0.2, {"fill_line_l": 0.2}), (0.1, {"held": 0.1}),
                           (0.9 * 0.35 - 0.1, {"ice_g": 100.0, "ice_cubes": 4, "temperature_c": -2.0})):   # ice takes room
            liters, spilled = level(**args)
            self.assertAlmostEqual(liters, want, delta=0.02)
            self.assertEqual(spilled, 0)
        self.assertEqual(level("pour")[1], 1)       # a pour without an amount is all of it

    def test_a_fixtures_stops_open_part_way(self):
        m = Mini()
        m.kitchen_sink()
        m.c["entities"]["sink_cab"]["open"] = True
        for stop in ("k_hot", "k_cold"):
            m.c["entities"][stop].update(settings={"position": 0.0}, valve_open=False)
        e = m.env(room="kitchen", pos=(3, 2))
        ok(self, e.step("crouch"))
        ok(self, e.step("open_valve", "ksink", fraction=0.25))
        self.assertAlmostEqual(ent(e, "k_cold")["settings"]["position"], 0.25, delta=0.01)
        self.assertAlmostEqual(ent(e, "k_hot")["settings"]["position"], 0.25, delta=0.01)
        ok(self, e.step("open_valve", "ksink"))
        self.assertEqual(ent(e, "k_cold")["settings"]["position"], 1.0)


if __name__ == "__main__":
    unittest.main()
