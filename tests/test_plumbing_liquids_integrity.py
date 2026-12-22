"""plumbing_liquids: no profit without the work, no charge for harm that was not done. Each test states one case that
was wrong, next to the honest neighbour that must keep working and the harm that must stay charged.

Strict journal: HOUSE_SIM_STRICT=1 python -m unittest tests.test_plumbing_liquids_integrity
"""
import json
import unittest

from house_sim.kernel.plugins import load_domains

load_domains()
from house_sim.systems.plumbing_liquids import common as C  # noqa: E402
from house_sim.systems.plumbing_liquids import ice as I  # noqa: E402
from house_sim.systems.plumbing_liquids import liquids as L  # noqa: E402
from tests.test_outdoor_plants import make as make_garden  # noqa: E402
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
              openable=True,
              open=False, container=True, blocks_path=True, size_m=[0.6, 0.6, 0.85], mass_kg=30.0, movable=True)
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
              temperature_c=-4.0,
              _warm_s=90.0)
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
        m.add("toy", "generic_item", "kitchen", label="toy car", pos=[1, 4], portable=True, mass_kg=0.05, size_m=[0.07,
                                                                                                                  0.04,
                                                                                                                  0.03])
        m.add("puddle", "generic_item", "kitchen", label="puddle", category="spill", liquid="water", liquid_l=0.6,
              area_m2=0.4,
              size_m=[0.6, 0.6, 0.002], pos=[1, 4], portable=False, mass_kg=0.0)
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
                                               plugged_in=True,
                                               mount_height_m=1.8, **wall), 0)

    def test_a_live_thing_on_the_floor_an_outlet_at_the_water_and_a_cord_down_to_the_floor_are(self):
        fan = dict(label="floor fan", category="fan", plug_required=True, plugged_in=True)
        self.assertGreater(self.pick_from_puddle(size_m=[0.3, 0.3, 0.9], **fan), 0)
        outlet = dict(label="wall outlet", category="outlet", mounted=True, size_m=[0.07, 0.03, 0.12])
        self.assertGreater(self.pick_from_puddle(mount_height_m=0.03, **outlet), 0)
        self.assertGreater(self.pick_from_puddle(mount_height_m=0.3, extra=dict(fan, pos=[0, 8], outlet="dev"),
                                                 **outlet), 0)


if __name__ == "__main__":
    unittest.main()
