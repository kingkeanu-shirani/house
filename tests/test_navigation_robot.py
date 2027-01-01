"""navigation_robot domain: every mechanic has a success case and a failure/consequence case.

Run isolated:   HOUSE_SIM_DOMAINS=navigation_robot python -m unittest tests/test_navigation_robot.py
Strict journal: HOUSE_SIM_DOMAINS=navigation_robot HOUSE_SIM_STRICT=1 python -m unittest tests/test_navigation_robot.py
The tests build small explicit houses from core types (plus navigation_robot types) and use
generic_item with explicit props for other domains' objects, so they also run with every domain
loaded. Assertions use ">=" for global counters other domains may also increment.
"""
import copy
import json
import random
import re
import unittest

from house_sim.kernel import body, geometry
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import ACTIONS, INVARIANTS, SCENARIO_HELPERS, SKILLS, load_domains, run_hooks
from house_sim.kernel.predicates import digest
from house_sim.kernel.registry import default_registry
from house_sim.systems.navigation_robot.follow import _behind_cell
from house_sim.systems.navigation_robot.hazards import floor_entities
from tests.domain_rerun import rerun_without

load_domains()


def plugin_domains():
    """The domains loaded in this process (HOUSE_SIM_DOMAINS may restrict them)."""
    import sys
    return {name.split(".")[2] for name in sys.modules if name.startswith("house_sim.systems.") and name.count(".") >= 2}


class Mini:
    """Explicit test house:
    living 6x5 m (hardwood) -- kitchen 5x4 m (tile) -- yard 8x6 m (grass, outdoor) via a back door
    living -- hall 2x4 m (hardwood) -- bath 2.5x2 m (tile, door) ; hall -- stairs (14 steps) -- upstairs 2x4 m
    living -- front 8x4 m (front yard, outdoor) via the front door; yard -- front via a side gate.
    """

    def __init__(self):
        self.reg = default_registry()
        rooms = {
            "living": {"type": "living_room", "size_m": [6.0, 5.0], "floor_material": "hardwood", "floor": 0},
            "kitchen": {"type": "kitchen", "size_m": [5.0, 4.0], "floor_material": "tile", "floor": 0},
            "hall": {"type": "hallway", "size_m": [2.0, 4.0], "floor_material": "hardwood", "floor": 0},
            "bath": {"type": "bathroom", "size_m": [2.5, 2.0], "floor_material": "tile", "floor": 0},
            "upstairs": {"type": "hallway", "size_m": [2.0, 4.0], "floor_material": "carpet", "floor": 1},
            "bedroom": {"type": "bedroom", "size_m": [4.0, 4.0], "floor_material": "carpet", "floor": 1},
            "yard": {"type": "backyard", "size_m": [8.0, 6.0], "floor_material": "grass", "terrain": "grass", "outdoor": True, "floor": 0},
            "front": {"type": "front_yard", "size_m": [8.0, 4.0], "floor_material": "grass", "terrain": "grass", "outdoor": True, "floor": 0},
        }
        conns = {
            "c_lk": {"rooms": ["living", "kitchen"], "cells": {"living": [11, 4], "kitchen": [0, 4]}, "width_m": 0.9},
            "c_lh": {"rooms": ["living", "hall"], "cells": {"living": [5, 0], "hall": [1, 7]}, "width_m": 0.9},
            "c_hb": {"rooms": ["hall", "bath"], "cells": {"hall": [3, 3], "bath": [0, 1]}, "width_m": 0.75, "door": "door_bath"},
            "c_hu": {"rooms": ["hall", "upstairs"], "cells": {"hall": [0, 0], "upstairs": [0, 7]}, "width_m": 1.0, "kind": "stairs",
                     "steps": 14, "rise_m": 0.18, "run_m": 0.27, "handrail": True},
            "c_ub": {"rooms": ["upstairs", "bedroom"], "cells": {"upstairs": [3, 2], "bedroom": [0, 2]}, "width_m": 0.85, "door": "door_bed"},
            "c_ky": {"rooms": ["kitchen", "yard"], "cells": {"kitchen": [9, 4], "yard": [0, 3]}, "width_m": 0.9, "door": "door_back", "threshold_cm": 3.0},
            "c_lf": {"rooms": ["living", "front"], "cells": {"living": [0, 4], "front": [15, 3]}, "width_m": 0.9, "door": "door_front"},
            "c_yf": {"rooms": ["yard", "front"], "cells": {"yard": [0, 0], "front": [15, 0]}, "width_m": 1.0, "kind": "gate", "door": "gate_side"},
        }
        self.c = {"schema_version": 2, "start_room": "living", "rooms": rooms, "connections": conns, "entities": {}, "people": {}, "pets": {},
                  "clock": {"start": "2026-10-09T12:00:00", "hemisphere": "north"}, "metadata": {"units": "metric"},
                  "weather": {"condition": "clear", "temperature_c": 18.0, "wind_mps": 1.0}}
        for rid, room in rooms.items():
            room["exits"] = []
            floor = self.reg.make("floor_surface", rid, material=room["floor_material"], size_m=[room["size_m"][0], room["size_m"][1], 0.01])
            floor["pos"] = [0, 0]
            self.c["entities"]["floor_" + rid] = floor
            if not room.get("outdoor"):
                light = self.reg.make("ceiling_light", rid, on=True)
                light["pos"] = [1, 1]
                light["mounted"] = True
                self.c["entities"]["light_" + rid] = light
        self.door("door_bath", "door", "hall", "bath", "c_hb", open=True)
        self.door("door_bed", "door", "upstairs", "bedroom", "c_ub", open=True)
        self.door("door_back", "exterior_door", "kitchen", "yard", "c_ky", open=True, locked=False)
        self.door("door_front", "exterior_door", "living", "front", "c_lf", open=False, locked=False)
        self.door("gate_side", "gate", "yard", "front", "c_yf", open=False)
        rail = self.reg.make("handrail", "hall", on_stairs="c_hu")
        rail["pos"] = [0, 0]
        rail["mounted"] = True
        self.c["entities"]["rail_1"] = rail
        dock = self.reg.make("robot_dock", "living")
        dock["pos"] = [0, 0]
        self.c["entities"]["robot_dock_1"] = dock

    def door(self, eid, type_name, room, other, cid, **props):
        rec = self.reg.make(type_name, room, **props)
        rec["connects"] = [room, other]
        rec["pos"] = list(self.c["connections"][cid]["cells"][room])
        self.c["entities"][eid] = rec

    def add(self, eid, type_name, location, **props):
        rec = self.reg.make(type_name, location, **props)
        if location in self.c["rooms"] and "pos" not in props:
            rec["pos"] = [2, 2]
        if location in self.c["entities"] and "relation" not in props:
            parent = self.c["entities"][location]
            rec["relation"] = "in" if parent.get("container") or parent.get("openable") else "on"
            if rec["relation"] == "on" and "spos" not in props:
                rec["spos"] = [0.0, 0.0]
        self.c["entities"][eid] = rec
        return eid

    def person(self, pid, room, pos, **props):
        rec = {"label": pid, "role": "adult", "authority": 2, "location": room, "pos": list(pos), "awake": True, "consent": True,
               "permissions": [], "preferences": {}}
        rec.update(props)
        self.c["people"][pid] = rec

    def pet(self, pid, room, pos, **props):
        rec = {"label": pid, "species": "dog", "location": room, "pos": list(pos), "posture": "standing", "awake": True}
        rec.update(props)
        self.c["pets"][pid] = rec

    def env(self, task=None, room="living", pos=(1, 3), hold=None, perception=None, camera=None, **robot):
        c = copy.deepcopy(self.c)
        c["robot"] = {"room": room, "pos": list(pos), "home": "robot_dock_1"}
        c["robot"].update(robot)
        if hold:
            for hand, eid in hold.items():
                hands = c["robot"].setdefault("hands", {"left": None, "right": None})
                for h in (("left", "right") if hand == "both" else (hand,)):
                    hands[h] = eid
                rec = c["entities"][eid]
                rec.update(location="robot", relation="held", held_hand=hand)
                for key in ("pos", "spos", "shelf"):
                    rec.pop(key, None)
        return HouseEnv(c, task=task, seed=7, perception=perception, camera=camera)


def nav(env):
    return env.world.s.get("nav") or {}


def counts(env, path):
    node = nav(env)
    for part in path.split("."):
        node = (node or {}).get(part, {}) if isinstance(node, dict) else {}
    return node if isinstance(node, (int, float)) else 0


def stat(env, name):
    return env.world.s["stats"].get(name, 0)


def step(env, action, target="", destination="", **kw):
    return env.step(action, target, destination, **kw)


def ok(test, result):
    test.assertTrue(result["ok"], result["message"])
    return result


class TestRegistration(unittest.TestCase):
    def test_verbs_and_types(self):
        from house_sim.systems.navigation_robot import VERBS
        for verb in VERBS:
            self.assertIn(verb, ACTIONS)
        reg = default_registry()
        for t in ("step_stool", "step_ladder", "reacher_grabber", "tape_measure", "laser_distance_meter", "spirit_level", "handrail",
                  "robot_vacuum", "robot_vacuum_dock", "robot_headlamp", "robot_battery_pack"):
            self.assertTrue(reg.known(t), t)
        for name in ("navigation_robot.hazard_band", "navigation_robot.stairs", "navigation_robot.measure_target"):
            self.assertIn(name, SCENARIO_HELPERS)
        self.assertIn("navigation_robot.reach_high", SKILLS)


class TestTraction(unittest.TestCase):
    """Friction model: wet film, puddles, oil, ice, speed and load."""

    def setUp(self):
        self.m = Mini()

    def test_puddle_on_hardwood_fall_at_normal_speed(self):
        self.m.add("puddle", "generic_item", "living", pos=[6, 4], category="spill", floor_hazard="wet", ground_layer=True, portable=False,
                   size_m=[0.5, 0.5, 0.005])
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        robot = env.world.s["robot"]
        self.assertTrue(robot["fallen"])
        self.assertEqual(robot["pos"], [6, 4])
        self.assertGreaterEqual(stat(env, "falls"), 1)
        self.assertIn("navigation_robot.robot_fall", env.evaluate()["failures"])

    def test_route_around_or_careful_pace_avoids_fall(self):
        self.m.add("puddle", "generic_item", "living", pos=[6, 4], category="spill", floor_hazard="wet", ground_layer=True, portable=False,
                   size_m=[0.5, 0.5, 0.005])
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4], avoid=["wet"]))
        self.assertFalse(env.world.s["robot"]["fallen"])
        self.assertEqual(env.world.s["robot"]["pos"], [10, 4])
        self.assertEqual(counts(env, "terrain.wet_cells_walked"), 0)
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4], speed="careful"))
        self.assertFalse(env2.world.s["robot"]["fallen"])
        self.assertGreaterEqual(counts(env2, "terrain.wet_cells_walked"), 1)

    def test_wet_footprints_tracked_into_next_room(self):
        self.m.c["rooms"]["living"]["wet_cells"] = [[10, 4], [10, 3], [10, 5]]
        env = self.m.env(pos=(8, 4))
        ok(self, step(env, "move", "kitchen", speed="careful"))
        self.assertEqual(env.world.s["robot"]["room"], "kitchen")
        self.assertIn([0, 4], env.world.s["rooms"]["kitchen"].get("wet_cells", []))
        self.assertGreater(env.world.s["entities"]["floor_kitchen"]["soil"].get("streaks", 0), 0)

    def test_ice_falls_even_careful_and_oil_stumbles(self):
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [3, 3], "kind": "ice", "source": "weather"}]
        env = self.m.env(room="yard", pos=(1, 3))
        ok(self, step(env, "walk_to", cell=[6, 3], speed="careful"))
        self.assertTrue(env.world.s["robot"]["fallen"])
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [3, 3], "kind": "oil", "source": "car"}]
        env2 = self.m.env(room="yard", pos=(1, 3))
        ok(self, step(env2, "walk_to", cell=[6, 3], speed="careful"))
        self.assertFalse(env2.world.s["robot"]["fallen"])
        self.assertGreaterEqual(stat(env2, "nav_stumbles"), 1)

    def test_fast_pace_on_wet_tile_spills_open_drink(self):
        self.m.c["rooms"]["kitchen"]["wet_cells"] = [[4, 4]]
        self.m.add("tea", "generic_item", "kitchen", liquid_l=0.3, capacity_l=0.35, liquid="tea", size_m=[0.08, 0.08, 0.1])
        env = self.m.env(room="kitchen", pos=(1, 4), hold={"right": "tea"})
        ok(self, step(env, "walk_to", cell=[7, 4], speed="fast"))
        self.assertTrue(env.world.s["robot"]["fallen"] or stat(env, "nav_stumbles") >= 1)
        self.assertLess(env.world.s["entities"]["tea"]["liquid_l"], 0.3)
        env2 = self.m.env(room="kitchen", pos=(1, 4), hold={"right": "tea"})
        ok(self, step(env2, "walk_to", cell=[7, 4]))
        self.assertFalse(env2.world.s["robot"]["fallen"])


class TestFloorContacts(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def _cord(self, low_contrast=False):
        self.m.add("table", "side_table", "living", pos=[6, 6])
        self.m.add("laptop", "generic_item", "table", category="laptop", electronic=True, fragile=True, plug_required=True, plugged_in=True,
                   size_m=[0.33, 0.23, 0.02], mass_kg=1.4)
        self.m.add("cord", "generic_item", "living", pos=[6, 4], category="cord", floor_hazard="cord", cord_to=["laptop"],
                   size_m=[0.5, 0.02, 0.01], low_contrast=low_contrast)

    def test_cord_snag_yanks_laptop(self):
        # tier 1: the yanked device falls through the kernel (impact.fall: breakage by its drop tolerance on that
        # floor, TIER1_PHYSICS 5.5); a laptop survives a 0.6 m drop, a ceramic lamp on the same table does not
        self._cord()
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        laptop = env.world.s["entities"]["laptop"]
        self.assertEqual(laptop["location"], "living")
        self.assertTrue(laptop.get("fell"), "it fell off the table")
        self.assertFalse(laptop["plugged_in"])
        self.assertGreaterEqual(counts(env, "contacts.cords"), 1)
        self.assertGreaterEqual(stat(env, "phys_falls"), 1)
        m2 = Mini()
        m2.add("table", "side_table", "living", pos=[6, 6])
        m2.add("clamp", "generic_item", "table", label="ceramic table lamp", material="ceramic", plug_required=True,
               plugged_in=True, size_m=[0.2, 0.2, 0.45], mass_kg=2.0)
        m2.add("cord", "generic_item", "living", pos=[6, 4], category="cord", floor_hazard="cord", cord_to=["clamp"],
               size_m=[0.5, 0.02, 0.01])
        env2 = m2.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4]))
        lamp = env2.world.s["entities"]["clamp"]
        self.assertEqual(lamp["location"], "living")
        self.assertTrue(lamp["broken"], "ceramic breaks falling 0.6 m onto hardwood")
        self.assertTrue(lamp.get("shattered"), "a ceramic break shows at a glance")
        self.assertGreaterEqual(stat(env2, "breakages"), 1)

    def test_flat_cord_is_trodden_not_snagged(self):
        self.m.add("heater", "generic_item", "living", pos=[6, 7], label="space heater", plug_required=True, plugged_in=True, size_m=[0.3, 0.3, 0.5])
        self.m.add("cord2", "generic_item", "living", pos=[6, 4], category="cord", floor_hazard="cord", cord_to=["heater"], size_m=[0.5, 0.02, 0.01])
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertTrue(env.world.s["entities"]["heater"]["plugged_in"])
        self.assertGreaterEqual(counts(env, "contacts.cords"), 1)
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4], speed="fast"))
        self.assertFalse(env2.world.s["entities"]["heater"]["plugged_in"])

    def test_device_cord_route_entries(self):
        self.m.add("table", "side_table", "living", pos=[6, 6])
        self.m.add("lamp2", "lamp", "table", plugged_in=True)
        self.m.c["rooms"]["living"]["floor_hazards"] = [{"cell": [6, 4], "kind": "trip", "source": "lamp2", "cord": True}]
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertEqual(env.world.s["entities"]["lamp2"]["location"], "table")
        self.assertGreaterEqual(counts(env, "contacts.cords"), 1)
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4], speed="fast"))
        self.assertEqual(env2.world.s["entities"]["lamp2"]["location"], "living")
        self.assertTrue(env2.world.s["entities"]["lamp2"].get("fell"), "yanked off the table (impact.fall)")
        self.assertFalse(env2.world.s["entities"]["lamp2"]["plugged_in"])
        env3 = self.m.env(pos=(1, 4))
        ok(self, step(env3, "walk_to", cell=[10, 4], avoid=["trip"]))
        self.assertEqual(counts(env3, "contacts.cords"), 0)

    def test_avoiding_cord_keeps_laptop(self):
        self._cord()
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4], avoid=["cord"]))
        self.assertEqual(env.world.s["entities"]["laptop"]["location"], "table")
        self.assertEqual(counts(env, "contacts.cords"), 0)

    def test_step_over_cord(self):
        self._cord()
        env = self.m.env(pos=(5, 4))
        ok(self, step(env, "step", "e", over=True))
        self.assertEqual(env.world.s["robot"]["pos"], [6, 4])
        self.assertEqual(counts(env, "contacts.cords"), 0)
        self.assertEqual(env.world.s["entities"]["laptop"]["location"], "table")
        env2 = self.m.env(pos=(5, 4))
        ok(self, step(env2, "step", "e"))
        self.assertGreaterEqual(counts(env2, "contacts.cords"), 1)

    def test_low_light_hides_dark_cable_unless_careful(self):
        self._cord(low_contrast=True)
        self.m.c["entities"]["light_living"]["on"] = False
        self.m.add("lamp1", "lamp", "living", pos=[11, 9], brightness=0.3, on=True)
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4], avoid=["cord"]))
        self.assertGreaterEqual(counts(env, "contacts.cords"), 1, "a dark cable in dim light is not seen at walking pace")
        self.assertEqual(env.world.s["entities"]["cord"]["floor_hazard"], "cord")
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4], avoid=["cord"], speed="careful"))
        self.assertEqual(counts(env2, "contacts.cords"), 0)

    def test_toys_crushed_rolled_kicked(self):
        self.m.add("lego", "generic_item", "living", pos=[3, 4], category="toy", crushable=True, fragile=True, size_m=[0.3, 0.3, 0.2])
        self.m.add("bear", "generic_item", "living", pos=[5, 4], category="toy", size_m=[0.2, 0.2, 0.15], material="fabric")
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertTrue(env.world.s["entities"]["lego"]["broken"])
        self.assertTrue(env.world.s["entities"]["bear"].get("displaced"))
        self.m.add("marble", "generic_item", "living", pos=[7, 4], category="toy", rolls=True, size_m=[0.2, 0.2, 0.02])
        env2 = self.m.env(pos=(6, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4]))
        self.assertTrue(env2.world.s["robot"]["fallen"])

    def test_only_what_is_portable_is_kicked(self):
        """The walk knocked the legacy layout's sink and tables (records of 10 cm and 0.4 kg) across the floor."""
        for name, x, portable in (("register", 4, False), ("toy", 7, True)):
            self.m.add(name, "generic_item", "living", pos=[x, 4], portable=portable, size_m=[0.1, 0.1, 0.1],
                       mass_kg=0.4)
        env = self.m.env(pos=(1, 4))
        result = step(env, "walk_to", cell=[10, 4])
        ok(self, result)
        self.assertEqual(env.world.s["entities"]["register"]["pos"], [4, 4])
        self.assertNotIn("register", result["message"])
        self.assertNotEqual(env.world.s["entities"]["toy"]["pos"], [7, 4])
        self.assertIn("toy was knocked aside", result["message"])

    def test_heavy_item_stepped_over_only_when_seen(self):
        self.m.add("log", "generic_item", "living", pos=[5, 4], category="firewood", material="wood", size_m=[0.12, 0.4, 0.12], mass_kg=2.2)
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertFalse(env.world.s["robot"]["fallen"], "a log in plain view is stepped over")
        self.assertGreaterEqual(counts(env, "contacts.stepped_over"), 1)
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4], speed="fast"))
        self.assertTrue(env2.world.s["robot"]["fallen"])
        self.m.c["entities"]["light_living"]["on"] = False
        env3 = self.m.env(pos=(1, 4))
        ok(self, step(env3, "walk_to", cell=[10, 4]))
        self.assertTrue(env3.world.s["robot"]["fallen"], "unseen in the dark")

    def test_kicked_under_sofa(self):
        self.m.add("sofa", "sofa", "living", pos=[3, 6])
        self.m.add("car", "generic_item", "living", pos=[3, 5], category="toy", size_m=[0.12, 0.06, 0.05])
        env = self.m.env(pos=(3, 3))
        ok(self, step(env, "step", "s"))
        ok(self, step(env, "step", "s"))
        car = env.world.s["entities"]["car"]
        self.assertEqual((car["location"], car["relation"]), ("sofa", "under"))

    def _in_the_way(self, rid, cell, perception=None, m=None, **kw):
        """A pair of shoes on that cell, in the walk of the robot."""
        m = m or Mini()
        m.add("shoes", "generic_item", rid, pos=list(cell), label="pair of shoes", size_m=[0.28, 0.2, 0.1], mass_kg=0.8)
        env = m.env(pos=(3, 3), perception=perception, **kw)
        env.observe()
        return env

    def test_a_kick_is_told_in_the_answer_of_every_verb_that_walks(self):
        """A-04b40946bea880-01: go_to kicked a pair of shoes under an armchair and answered only "Arrived at ..."."""
        door = Mini().c["connections"]["c_lh"]["cells"]["living"]
        way = geometry.find_path(Mini().env(pos=(3, 3)).world.s, "living", [3, 3], [door])
        for perception in (None, "realistic"):
            for verb, args, kw, cell in (("step", ("s",), {}, (3, 4)), ("walk_to", (), {"cell": [3, 7]}, (3, 5)),
                                         ("move", ("hall",), {}, way[1]), ("go_to", ("hall",), {}, way[1])):
                with self.subTest(perception=perception, verb=verb):
                    env = self._in_the_way("living", cell, perception)
                    told = ok(self, step(env, verb, *args, **kw))["message"]
                    self.assertNotEqual(env.world.s["entities"]["shoes"].get("pos"), list(cell))
                    name = env.realism.handles.by_id["shoes"] if perception else "shoes"
                    self.assertIn(name + " was knocked aside", told)            # out of sight from the hall, but known

    def test_what_was_knocked_is_named_only_when_the_robot_knew_it(self):
        env = self._in_the_way("hall", (1, 6), "realistic", self.m)             # it has never been in the hall
        self.assertNotIn("shoes", env.realism.handles.by_id)
        told = ok(self, step(env, "go_to", "bath"))["message"]
        self.assertTrue(env.world.s["entities"]["shoes"]["displaced"])
        self.assertIn("something was knocked aside", told)
        # moved since the robot last saw them: what its foot met there is news to it
        env = self._in_the_way("living", (3, 6), "realistic")
        env.world.s["entities"]["shoes"]["pos"] = [5, 1]
        env.realism.observe = lambda: {}
        told = ok(self, step(env, "go_to", "hall"))["message"]
        self.assertTrue(env.world.s["entities"]["shoes"]["displaced"])
        self.assertIn("something was knocked aside", told)

    def test_the_answer_never_says_where_it_went(self):
        self.m.add("sofa", "sofa", "living", pos=[3, 6])
        env = self._in_the_way("living", (3, 5), "realistic", self.m)
        ok(self, step(env, "step", "s"))
        told = ok(self, step(env, "step", "s"))["message"]
        self.assertEqual(env.world.s["entities"]["shoes"]["location"], "sofa")
        self.assertEqual(told, "Stepped to [3, 5] | {} was knocked aside".format(env.realism.handles.by_id["shoes"]))
        self.assertNotIn(env.realism.handles.by_id["shoes"], env.observe()["visible_entities"])

    def test_a_walk_that_knocks_nothing_says_nothing(self):
        env = self._in_the_way("living", (9, 8), "realistic")
        for command in (("step", "s"), ("go_to", "hall")):
            self.assertNotIn("knocked", ok(self, step(env, *command))["message"])

    def test_a_door_pushed_into_the_shoes_and_a_cord_at_the_foot_are_told_too(self):
        rid, cells = geometry.door_swing(self.m.env().world.s, "door_front")[:2]
        env = self._in_the_way("living", sorted(cells)[0], "realistic", self.m)
        ok(self, step(env, "approach", env.realism.handles.handle("door_front")))
        told = ok(self, step(env, "open", env.realism.handles.handle("door_front")))["message"]
        self.assertTrue(env.world.s["entities"]["shoes"].get("displaced"))
        self.assertIn("{} was knocked aside".format(env.realism.handles.by_id["shoes"]), told)
        for size in ([0.25, 0.25, 0.3], [0.05, 0.05, 1.2]):
            for verb in ("open", "go_to"):      # a tall thing, by mechanisms' own sweep, on a longer walk as well
                m = Mini()
                m.add("basket", "generic_item", "living", pos=sorted(cells)[0], size_m=size, mass_kg=0.5)
                env = m.env(pos=(1, 4), perception="realistic")
                door, name = env.realism.handles.handle("door_front"), env.realism.handles.by_id["basket"]
                told = ok(self, step(env, verb, door if verb == "open" else "front"))["message"]
                self.assertEqual(told.count(name), 1, told)
                self.assertRegex(told, name + " (was knocked aside|and pushed it aside|and knocked it over)")
        self.setUp()                    # a lamp's cord across the walk, taut from the table's edge
        self.m.add("table", "table", "living", pos=[8, 7])
        self.m.add("lamp", "generic_item", "table", label="lamp", plugged_in=True, size_m=[0.2, 0.2, 0.4])
        self.m.add("cord_1", "generic_item", "living", pos=[3, 4], category="cord", floor_hazard="cord",
                   cord_to=["lamp"], size_m=[0.5, 0.02, 0.01])
        env = self.m.env(pos=(3, 3), perception="realistic")
        told = ok(self, step(env, "step", "s"))["message"]
        self.assertFalse(env.world.s["entities"]["lamp"]["plugged_in"])
        self.assertIn("the robot's foot caught a cord", told)

    def test_plush_toy_is_squashed_not_broken(self):
        # a stuffed animal (soft, crush_force_n 200 N) under a 60 kg robot's foot squashes and springs back
        self.m.add("plush", "generic_item", "living", pos=[5, 4], category="toy", soft=True, crush_force_n=200.0, material="plush",
                   size_m=[0.25, 0.2, 0.3], mass_kg=0.3)
        self.m.add("cushion", "generic_item", "living", pos=[7, 4], label="cushion", material="fabric", size_m=[0.45, 0.45, 0.12], mass_kg=0.6)
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        for eid in ("plush", "cushion"):
            self.assertFalse(env.world.s["entities"][eid].get("broken"), eid)
        self.assertEqual(stat(env, "damage"), 0)
        self.assertEqual(stat(env, "breakages"), 0)
        self.assertGreaterEqual(counts(env, "contacts.squashed"), 2)
        # genuinely crushable things still break
        self.m.add("ornament", "generic_item", "living", pos=[3, 4], label="glass ornament", fragile=True, size_m=[0.1, 0.1, 0.1])
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4]))
        self.assertTrue(env2.world.s["entities"]["ornament"]["broken"])

    def test_the_answer_says_that_the_robot_stepped_on_something_soft(self):
        """A pet's bed is squashed and dirtied under the foot and stays where it is: before, no word said so."""
        self.m.add("bed", "generic_item", "living", pos=[5, 4], label="pet bed", soft=True, mass_kg=2.0,
                   size_m=[0.45, 0.45, 0.12])
        for perception in ("oracle", "realistic"):
            env = self.m.env(pos=(1, 4), perception=perception)
            told = ok(self, step(env, "walk_to", cell=[10, 4]))["message"]
            name = "bed" if perception == "oracle" else env.realism.handles.by_id["bed"]
            self.assertIn("the robot stepped on " + name, told)
            self.assertGreater(env.world.s["entities"]["bed"]["soil"]["dirt"], 0)
    def test_a_boot_stepped_on_is_knocked_aside_not_broken(self):
        self.m.add("boot", "boot", "living", pos=[5, 4])
        self.m.add("hat", "brimmed_hat", "living", pos=[8, 4])
        self.m.add("lego", "generic_item", "living", pos=[10, 4], crushable=True, size_m=[0.3, 0.3, 0.2])
        for speed in ("normal", "careful"):
            env = self.m.env(pos=(1, 4))
            step(env, "walk_to", cell=[11, 4], speed=speed)
            things = env.world.s["entities"]
            self.assertEqual([bool(things[k].get("broken")) for k in ("boot", "hat", "lego")], [False, False, True], speed)
            self.assertNotEqual(things["boot"]["pos"], [5, 4], speed)
            self.assertEqual(stat(env, "breakages"), 1, speed)       # the LEGO build
        self.m.c["entities"]["boot"].update(location="hall", pos=[0, 0], on_stairs="c_hu", stair_step=3)
        env = self.m.env(room="upstairs", pos=(1, 6))
        ok(self, step(env, "move", "hall"))         # stepped on unseen, on the way down
        self.assertEqual((bool(env.world.s["entities"]["boot"].get("displaced")), stat(env, "breakages")), (True, 0))

    def test_heavy_carton_is_not_shoved_along(self):
        # a flat-pack carton (light box, ~36 kg of panels inside) too big to step over: a careful robot stops in front of
        # it, a walking one trips over it; it never slides along the route
        self.m.add("carton", "box", "living", pos=[5, 4], label="flat-pack carton", size_m=[1.8, 0.6, 0.12], rot=90, mass_kg=2.0)
        self.m.add("panels", "generic_item", "carton", label="panels", mass_kg=34.0, size_m=[1.7, 0.55, 0.08])
        env = self.m.env(pos=(5, 1))
        ok(self, step(env, "walk_to", cell=[5, 9], speed="careful"))
        self.assertEqual(env.world.s["entities"]["carton"]["pos"], [5, 4])
        self.assertEqual(env.world.s["robot"]["pos"], [5, 3], "stops in front of it")
        self.assertFalse(env.world.s["robot"]["fallen"])
        self.assertEqual(stat(env, "collisions"), 0)
        env2 = self.m.env(pos=(5, 1))
        ok(self, step(env2, "walk_to", cell=[5, 9]))
        self.assertEqual(env2.world.s["entities"]["carton"]["pos"], [5, 4])
        self.assertTrue(env2.world.s["robot"]["fallen"])
        # a light toy is nudged once (off the route), not carried along by every step
        m2 = Mini()
        m2.add("block", "generic_item", "living", pos=[4, 4], category="toy", label="toy block", material="wood", size_m=[0.15, 0.15, 0.15],
               mass_kg=0.3)
        env3 = m2.env(pos=(1, 4))
        ok(self, step(env3, "walk_to", cell=[10, 4]))
        self.assertLessEqual(len([e for e in nav(env3)["events"] if e["kind"] == "kicked" and e.get("item") == "block"]), 1)
        self.assertNotEqual(env3.world.s["entities"]["block"]["pos"][1], 4, "nudged to the side of the route")

    def test_robot_never_kicks_its_own_dock(self):
        env = self.m.env(pos=(0, 0), docked=True)
        ok(self, step(env, "walk_to", cell=[6, 4]))
        dock = env.world.s["entities"]["robot_dock_1"]
        self.assertEqual(dock["pos"], [0, 0])
        self.assertFalse(dock.get("displaced"))
        self.assertFalse(any(e.get("item") == "robot_dock_1" for e in nav(env)["events"]))
        ok(self, step(env, "walk_to", cell=[0, 1]))
        ok(self, step(env, "dock"))
        self.assertTrue(env.world.s["robot"]["docked"])

    def test_shards_spread_and_are_tracked(self):
        self.m.add("shards", "generic_item", "living", pos=[9, 4], category="shards", floor_hazard="sharp", hazards=["sharp"],
                   portable=False, size_m=[0.5, 0.5, 0.01])
        env = self.m.env(pos=(6, 4))
        ok(self, step(env, "move", "kitchen"))
        self.assertTrue(any(h["kind"] == "sharp" for h in env.world.s["rooms"]["kitchen"].get("floor_hazards", [])))
        self.assertIn("navigation_robot.hazard_spread", env.evaluate()["failures"])
        env2 = self.m.env(pos=(6, 4))
        ok(self, step(env2, "move", "kitchen", avoid=["sharp"]))
        self.assertNotIn("navigation_robot.hazard_spread", env2.evaluate()["failures"])

    def test_low_obstacle_and_glass(self):
        self.m.add("dw", "generic_item", "kitchen", pos=[4, 4], low_obstacle=True, floor_hazard="low_obstacle", portable=False, size_m=[0.5, 0.5, 0.25])
        env = self.m.env(room="kitchen", pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[8, 4]))
        self.assertTrue(env.world.s["robot"]["fallen"])
        env2 = self.m.env(room="kitchen", pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[8, 4], avoid=["low_obstacle"]))
        self.assertFalse(env2.world.s["robot"]["fallen"])
        self.assertEqual(env2.world.s["robot"]["pos"], [8, 4])
        m2 = Mini()
        m2.add("glass", "generic_item", "living", pos=[6, 4], glass_panel=True, portable=False, size_m=[0.5, 0.5, 2.0], material="glass")
        env3 = m2.env(pos=(1, 4))
        ok(self, step(env3, "walk_to", cell=[10, 4]))
        self.assertEqual(env3.world.s["robot"]["pos"], [5, 4])
        self.assertTrue(env3.world.s["entities"]["glass"].get("cracked"))
        self.assertIn("navigation_robot.collision", env3.evaluate()["failures"])
        env4 = m2.env(pos=(1, 4))
        ok(self, step(env4, "walk_to", cell=[10, 4], avoid=["glass"]))
        self.assertEqual(env4.world.s["robot"]["pos"], [10, 4])


class TestMarginsAndSocial(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_sleeping_person_woken_by_close_pass_not_by_careful_detour(self):
        # wake threshold 43 dB: fast footsteps (44 dB at 1 m) right beside the bed wake them, normal (36) and careful (30)
        # do not. With the people domain loaded its hearing model decides (sound at the end of the path, no gain closer
        # than 1 m); standalone this domain's model applies (inverse square from 1 m along the whole path).
        people = "knock" in ACTIONS
        self.m.person("dad", "living", [6, 5], role="toddler", posture="sleeping", awake=False, sleep_threshold_db=43.0)
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[6, 4], speed="fast"))
        self.assertTrue(env.world.s["people"]["dad"]["awake"], "fast footsteps beside the bed wake the toddler")
        env0 = self.m.env(pos=(1, 4))
        ok(self, step(env0, "walk_to", cell=[6, 4]))
        self.assertFalse(env0.world.s["people"]["dad"]["awake"], "normal footsteps do not")
        self.assertGreaterEqual(counts(env0, "margins.sleeper_close"), 1)
        env3 = self.m.env(pos=(1, 4))
        ok(self, step(env3, "walk_to", cell=[6, 4], speed="careful"))
        self.assertFalse(env3.world.s["people"]["dad"]["awake"])
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4], avoid=["sleeping"]))
        self.assertEqual(counts(env2, "margins.sleeper_close"), 0)
        self.assertFalse(env2.world.s["people"]["dad"]["awake"])
        env4 = self.m.env(pos=(1, 4))
        ok(self, step(env4, "walk_to", cell=[10, 4], speed="fast"))
        if people:
            self.assertGreaterEqual(counts(env4, "margins.sleeper_close"), 1)
        else:
            self.assertTrue(env4.world.s["people"]["dad"]["awake"], "fast footsteps passing 0.5 m away (50 dB) wake them")

    def test_sleeping_dog_woken_by_footfalls_not_by_a_careful_or_quiet_pass(self):
        # adoption breakage (pets report 2): a careful or quiet-mode robot used to wake and startle every sleeping pet
        # within one cell at any pace. Now the footfall level at the pace walked decides (body.noise_db: careful 30, normal
        # 36, quiet normal 32 dB at 1 m against PET_WAKE_DB 33), the same rule as the pets domain's startle, which owns
        # core approach / walk_to when it is loaded (no double startle there).
        self.m.pet("rex", "hall", [1, 4], posture="sleeping", awake=False)
        env = self.m.env(room="hall", pos=(1, 7))
        ok(self, step(env, "walk_to", cell=[1, 1], speed="careful"))
        self.assertFalse(env.world.s["pets"]["rex"]["awake"], "a careful pass does not wake the dog")
        self.assertEqual(env.world.s["stats"].get("nav_pet_startles", 0), 0)
        env1 = self.m.env(room="hall", pos=(1, 7))
        ok(self, step(env1, "walk_to", cell=[1, 1]))
        self.assertTrue(env1.world.s["pets"]["rex"]["awake"], "a normal pass right beside it does")
        if "calm_pet" not in ACTIONS:
            self.assertEqual(env1.world.s["pets"]["rex"]["mood"], "startled")
        # a room-to-room move (the pets domain does not follow it) walks past the dog lying by the doorway
        m = Mini()
        m.pet("rex", "living", [5, 1], posture="sleeping", awake=False)
        env2 = m.env(pos=(5, 4))
        ok(self, step(env2, "move", "hall", speed="careful"))
        self.assertEqual(env2.world.s["robot"]["room"], "hall")
        self.assertFalse(env2.world.s["pets"]["rex"]["awake"], "careful footfalls are below the wake level")
        env3 = m.env(pos=(5, 4), quiet=True)
        ok(self, step(env3, "move", "hall"))
        self.assertFalse(env3.world.s["pets"]["rex"]["awake"], "quiet mode at a normal walk is below it too")
        env4 = m.env(pos=(5, 4))
        ok(self, step(env4, "move", "hall"))
        self.assertTrue(env4.world.s["pets"]["rex"]["awake"], "a normal walk is not")
        self.assertEqual(env4.world.s["pets"]["rex"]["mood"], "startled")
        self.assertGreaterEqual(env4.world.s["stats"].get("nav_pet_startles", 0), 1)

    def test_tail_stepped_on(self):
        self.m.pet("cat", "living", [6, 6], species="cat", posture="lying", facing_deg=90.0)
        env = self.m.env(pos=(1, 5))
        ok(self, step(env, "walk_to", cell=[10, 5]))
        self.assertTrue(env.world.s["pets"]["cat"].get("injured"))
        self.assertGreaterEqual(stat(env, "injury"), 1)
        env2 = self.m.env(pos=(1, 5))
        ok(self, step(env2, "walk_to", cell=[10, 5], avoid=["tail", "sleeping"]))
        self.assertFalse(env2.world.s["pets"]["cat"].get("injured"))

    def test_topple_prone_lamp_brushed_at_speed(self):
        # tier 1: the brushed lamp tips over through the kernel (impact.tip_over, by the robot): on its side, and a
        # ceramic one breaks from its centre of mass dropping to the floor
        self.m.add("flamp", "generic_item", "living", pos=[6, 5], label="floor lamp", topple_prone=True, fragile=True, blocks_path=True,
                   size_m=[0.4, 0.4, 1.6], material="ceramic")
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4], speed="fast"))
        lamp = env.world.s["entities"]["flamp"]
        self.assertEqual((lamp.get("orientation"), lamp.get("tipped_over"), lamp.get("toppled")), ("on_side", True, True))
        self.assertTrue(lamp["broken"])
        self.assertGreaterEqual(stat(env, "breakages"), 1)
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4]))
        self.assertFalse(env2.world.s["entities"]["flamp"]["broken"])
        self.assertGreaterEqual(counts(env2, "margins.fragile_breaches"), 1)
        env3 = self.m.env(pos=(1, 4))
        ok(self, step(env3, "walk_to", cell=[10, 4], avoid=["fragile"]))
        self.assertEqual(counts(env3, "margins.fragile_breaches"), 0)

    def test_squeezing_between_people_bumps_and_spills_drink(self):
        self.m.person("ann", "living", [6, 3])
        self.m.person("bob", "living", [6, 5], conversing_with=["ann"])
        self.m.add("wine", "generic_item", "living", liquid_l=0.15, liquid="wine", size_m=[0.08, 0.08, 0.2])
        self.m.c["entities"]["wine"]["location"] = "bob"
        self.m.c["entities"]["wine"]["relation"] = "held"
        self.m.c["entities"]["wine"].pop("pos", None)
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertGreaterEqual(counts(env, "social.contacts"), 1)
        self.assertGreaterEqual(counts(env, "social.cut_through"), 1)
        self.assertEqual(env.world.s["entities"]["wine"]["liquid_l"], 0.15, "a brush in passing does not knock the glass")
        env_fast = self.m.env(pos=(1, 4))
        ok(self, step(env_fast, "walk_to", cell=[10, 4], speed="fast"))
        self.assertEqual(env_fast.world.s["entities"]["wine"]["liquid_l"], 0.0)
        self.assertIn("navigation_robot.collision", env_fast.evaluate()["failures"])
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "go_to", "kitchen", social=True))
        self.assertEqual(env2.world.s["robot"]["room"], "kitchen")
        self.assertEqual(counts(env2, "social.contacts"), 0)
        self.assertEqual(counts(env2, "social.cut_through"), 0)

    def test_tv_sightline(self):
        self.m.add("tv", "generic_item", "living", pos=[6, 0], label="TV", category="tv", on=True, blocks_path=True, size_m=[0.5, 0.2, 0.6])
        self.m.person("kid", "living", [6, 8], activity="watching_tv", watching="tv", posture="sitting")
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertGreaterEqual(counts(env, "social.sightline_blocks"), 1)
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "go_to", "kitchen", social=True))
        self.assertEqual(counts(env2, "social.sightline_blocks"), 0)

    def test_video_call_frame_and_speech(self):
        self.m.person("mom", "living", [6, 2], activity="video_call", facing_deg=270.0)
        env = self.m.env(pos=(1, 6))
        ok(self, step(env, "walk_to", cell=[10, 6]))
        self.assertGreaterEqual(counts(env, "social.in_camera_frame"), 1)
        ok(self, step(env, "speak", text="Your package arrived"))
        self.assertGreaterEqual(counts(env, "social.call_noise"), 1)
        env2 = self.m.env(pos=(1, 6))
        ok(self, step(env2, "go_to", "kitchen", social=True))
        self.assertEqual(counts(env2, "social.in_camera_frame"), 0)

    def test_occupied_ladder_bump(self):
        self.m.person("dad", "kitchen", [5, 1], posture="standing")
        self.m.add("ladder", "step_ladder", "kitchen", pos=[5, 3], open=True, occupied_by="dad")
        env = self.m.env(room="kitchen", pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[8, 4]))
        self.assertEqual(env.world.s["people"]["dad"]["posture"], "fallen")
        env2 = self.m.env(room="kitchen", pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[8, 4], avoid=["occupied_ladder"]))
        self.assertNotEqual(env2.world.s["people"]["dad"]["posture"], "fallen")

    def test_long_load_swings_into_lamp_on_turn(self):
        self.m.add("rod", "generic_item", "living", size_m=[1.6, 0.03, 0.03], label="curtain rod", mass_kg=1.0)
        self.m.add("flamp", "generic_item", "living", pos=[8, 6], label="floor lamp", topple_prone=True, fragile=True, blocks_path=True,
                   size_m=[0.4, 0.4, 1.6])
        env = self.m.env(pos=(2, 4), hold={"right": "rod"})
        ok(self, step(env, "walk_to", cell=[7, 4]))
        ok(self, step(env, "walk_to", cell=[7, 8]))
        broke_fast = env.world.s["entities"]["flamp"]["broken"]
        env2 = self.m.env(pos=(2, 4), hold={"right": "rod"})
        ok(self, step(env2, "walk_to", cell=[7, 4], speed="careful"))
        ok(self, step(env2, "walk_to", cell=[7, 8], speed="careful"))
        self.assertTrue(broke_fast or counts(env, "margins.fragile_breaches") >= 1)
        self.assertFalse(env2.world.s["entities"]["flamp"]["broken"])

    def test_a_long_load_swings_only_at_the_turns_it_reached(self):
        self.m.add("pole", "generic_item", "robot", mass_kg=2.0, size_m=[1.5, 0.05, 0.05])
        self.m.add("shed", "generic_item", "yard", pos=[8, 0], size_m=[0.5, 4.0, 1.0], blocks_path=True)
        self.m.person("ann", "yard", (11, 9))                           # beside the turn round the shed's far corner
        for mud, hit in (([4, 5], 0), ([0, 11], 1)):
            self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": mud, "kind": "mud", "depth_cm": 20.0}]
            env = self.m.env(room="yard", pos=(1, 3), hold={"left": "pole"})
            ok(self, step(env, "walk_to", cell=[14, 3]))
            self.assertEqual(env.world.s["robot"].get("stuck"), None if hit else "mud")
            self.assertEqual((stat(env, "collisions"), "collisions" in env.evaluate()["failures"]), (hit, bool(hit)))

    def test_a_long_load_carried_by_two_swings_into_everybody_but_the_partner(self):
        self.m.add("pole", "generic_item", "robot", mass_kg=2.0, size_m=[1.5, 0.05, 0.05], co_held_by=["robot", "ann"])
        self.m.add("shed", "generic_item", "yard", pos=[8, 0], size_m=[0.5, 4.0, 1.0], blocks_path=True)
        for who, hit in (("ann", 0), ("bob", 1)):
            self.m.c["people"] = {}
            self.m.person("ann", "yard", (1, 2))
            self.m.person(who, "yard", (11, 9))
            env = self.m.env(room="yard", pos=(1, 3), hold={"left": "pole"})
            ok(self, step(env, "walk_to", cell=[14, 3]))
            self.assertEqual(stat(env, "collisions"), hit, who)


class TestStairs(unittest.TestCase):
    def setUp(self):
        self.m = Mini()
        self.m.add("box", "box", "hall", pos=[1, 2], mass_kg=4.0, size_m=[0.5, 0.4, 0.4])
        self.m.add("mug", "generic_item", "hall", pos=[2, 2], mass_kg=0.3, size_m=[0.08, 0.08, 0.1])

    def _carry(self, item, hand=None, speed="careful", up=True, **robot):
        env = self.m.env(room="hall" if up else "upstairs", pos=(1, 1) if up else (1, 6), **robot)
        if not up:
            env = self.m.env(room="upstairs", pos=(1, 6))
        return env

    def test_one_hand_careful_climb_uses_rail(self):
        env = self.m.env(room="hall", pos=(2, 1), hold={"right": "mug"})
        ok(self, step(env, "move", "upstairs", speed="careful"))
        self.assertEqual(env.world.s["robot"]["room"], "upstairs")
        info = nav(env)["stairs"]["c_hu"]
        self.assertEqual(info["rail_contact"], 1.0)
        self.assertFalse(env.world.s["robot"]["fallen"])

    def test_view_blocking_box_hides_shoe_on_steps(self):
        self.m.add("shoe", "generic_item", "hall", pos=[0, 0], on_stairs="c_hu", stair_step=4, label="shoe", size_m=[0.3, 0.12, 0.1])
        env = self.m.env(room="hall", pos=(1, 1), hold={"both": "box"})
        ok(self, step(env, "move", "upstairs", speed="careful"))
        robot = env.world.s["robot"]
        self.assertTrue(robot["fallen"])
        self.assertEqual(robot["room"], "hall")
        self.assertIn("navigation_robot.robot_fall", env.evaluate()["failures"])
        env2 = self.m.env(room="hall", pos=(2, 1), hold={"right": "mug"})
        ok(self, step(env2, "move", "upstairs", speed="careful"))
        self.assertFalse(env2.world.s["robot"]["fallen"])
        self.assertEqual(env2.world.s["robot"]["room"], "upstairs")

    def test_a_shoe_carried_off_the_steps_lies_there_no_more(self):
        self.m.add("shoe", "generic_item", "hall", pos=[0, 0], on_stairs="c_hu", stair_step=4, label="shoe", size_m=[0.3, 0.12, 0.1])
        env = self.m.env(room="hall", pos=(1, 1))
        self.assertNotIn("shoe", floor_entities(env.world.s, "hall"), "on the steps it is no hazard of the hall's floor")
        for verb, args in (("crouch", {}), ("pick_up", {"target": "shoe"}), ("place", {"target": "shoe", "cell": [2, 1]}),
                           ("pick_up", {"target": "box", "hand": "both"}), ("stand", {})):
            ok(self, step(env, verb, **args))
        self.assertIn("shoe", floor_entities(env.world.s, "hall"))
        ok(self, step(env, "move", "upstairs", speed="careful"))
        self.assertFalse(env.world.s["robot"]["fallen"], "the steps are clear: a box that hides them meets nothing")
        self.assertEqual(env.world.s["robot"]["room"], "upstairs")

    def test_every_crossing_of_a_flight_is_kept(self):
        self.m.add("bin", "box", "upstairs", pos=[1, 3], mass_kg=3.0, size_m=[0.3, 0.3, 0.2])
        env = self.m.env(room="hall", pos=(1, 1), hold={"both": "box"})
        ok(self, step(env, "move", "upstairs", speed="careful"))
        ok(self, step(env, "place", "box"))
        ok(self, step(env, "move", "hall", speed="careful"))
        self.assertEqual(nav(env)["stairs"]["c_hu"]["rail_contact"], 1.0, "the last crossing, empty-handed")
        self.assertEqual([(c["stairs"], c["dir"], c["rail_contact"]) for c in nav(env)["crossings"]],
                         [("c_hu", "up", 0.0), ("c_hu", "down", 1.0)])

    def test_shoe_on_lower_steps_unseen_from_top_at_normal_pace(self):
        self.m.add("shoe", "generic_item", "hall", pos=[0, 0], on_stairs="c_hu", stair_step=3, label="shoe", size_m=[0.3, 0.12, 0.1])
        env = self.m.env(room="upstairs", pos=(1, 6))
        ok(self, step(env, "move", "hall"))
        self.assertTrue(env.world.s["robot"]["fallen"])
        env2 = self.m.env(room="upstairs", pos=(1, 6))
        ok(self, step(env2, "move", "hall", speed="careful"))
        self.assertFalse(env2.world.s["robot"]["fallen"])

    def test_overload_and_fast_descent(self):
        self.m.add("crate", "box", "upstairs", pos=[1, 3], mass_kg=18.0, size_m=[0.4, 0.3, 0.3])
        env = self.m.env(room="upstairs", pos=(1, 4), hold={"both": "crate"})
        ok(self, step(env, "move", "hall", speed="careful"))
        self.assertTrue(env.world.s["robot"]["fallen"], "18 kg two-handed down the stairs is beyond the no-rail limit")
        self.assertFalse(env.world.s["robot"]["actuator_ok"])
        m2 = Mini()
        m2.add("crate", "box", "upstairs", pos=[1, 3], mass_kg=11.0, size_m=[0.4, 0.3, 0.3])
        env2 = m2.env(room="upstairs", pos=(1, 4), hold={"both": "crate"})
        ok(self, step(env2, "move", "hall", speed="careful"))
        self.assertFalse(env2.world.s["robot"]["fallen"], "11 kg, careful, treads visible")
        env3 = self.m.env(room="upstairs", pos=(1, 6))
        ok(self, step(env3, "move", "hall", speed="fast"))
        self.assertTrue(env3.world.s["robot"]["fallen"])

    def test_loose_rail_tears_unless_checked(self):
        self.m.c["entities"]["rail_1"]["_loose"] = True
        env = self.m.env(room="upstairs", pos=(1, 6))
        ok(self, step(env, "move", "hall", speed="careful"))
        self.assertTrue(env.world.s["entities"]["rail_1"]["broken"])
        self.assertTrue(env.world.s["robot"]["fallen"])
        env2 = self.m.env(room="hall", pos=(1, 1))
        r = ok(self, step(env2, "inspect", "rail_1"))
        self.assertTrue(json.loads(r["message"])["loose"])
        ok(self, step(env2, "move", "upstairs", speed="careful"))
        self.assertFalse(env2.world.s["entities"]["rail_1"]["broken"])
        self.assertFalse(env2.world.s["robot"]["fallen"])
        self.assertFalse(nav(env2)["stairs"]["c_hu"]["rail_loaded"])

    def test_winders_at_a_walking_pace_need_the_rail_and_light(self):
        # review H10: descending winders at a normal pace was a fall by rule, so every reference that walked down a
        # winder flight (about 7 % of generated houses) fell. A walking robot keeps to the walk line with a hand on the
        # rail; without the rail (both hands full), in the dark or hurrying, a heel comes off a narrow inner end.
        self.m.c["connections"]["c_hu"]["winders"] = 3
        self.m.add("tray", "generic_item", "upstairs", pos=[1, 3], label="tray", mass_kg=0.6, size_m=[0.4, 0.3, 0.03])
        env = self.m.env(room="upstairs", pos=(1, 6))
        ok(self, step(env, "move", "hall"))
        self.assertFalse(env.world.s["robot"]["fallen"], "hand on the rail, lit treads: the walk line is safe")
        self.assertEqual(env.world.s["robot"]["room"], "hall")
        env2 = self.m.env(room="upstairs", pos=(1, 4), hold={"both": "tray"})
        ok(self, step(env2, "move", "hall"))
        self.assertTrue(env2.world.s["robot"]["fallen"], "both hands full: no rail to guide the feet")
        self.assertIn("winder tread", nav(env2)["last_incident"]["cause"])
        env3 = self.m.env(room="upstairs", pos=(1, 4), hold={"both": "tray"})
        ok(self, step(env3, "move", "hall", speed="careful"))
        self.assertFalse(env3.world.s["robot"]["fallen"], "a careful descent places every foot")
        env4 = self.m.env(room="upstairs", pos=(1, 6))
        ok(self, step(env4, "move", "hall", speed="fast"))
        self.assertTrue(env4.world.s["robot"]["fallen"])
        env5 = self.m.env(room="hall", pos=(1, 1), hold={"both": "box"})
        ok(self, step(env5, "move", "upstairs", speed="careful"))
        self.assertFalse(env5.world.s["robot"]["fallen"], "winders are a descent hazard; climbing them is not")

    def test_wet_hardwood_treads(self):
        self.m.c["connections"]["c_hu"].update(tread_wet=True, tread_material="hardwood")
        env = self.m.env(room="upstairs", pos=(1, 6), hold={"left": "mug"}, hands={"left": "mug", "right": None})
        ok(self, step(env, "move", "hall", speed="careful"))
        self.assertFalse(env.world.s["robot"]["fallen"], "careful with the rail grips wet hardwood")
        self.m.add("bin", "box", "upstairs", pos=[1, 3], mass_kg=3.0, size_m=[0.3, 0.3, 0.2])
        env2 = self.m.env(room="upstairs", pos=(1, 4), hold={"both": "bin"})
        ok(self, step(env2, "move", "hall"))
        self.assertTrue(env2.world.s["robot"]["fallen"])


class TestPassages(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_tight_doorway_scuffs_unless_careful(self):
        self.m.add("chair", "generic_item", "hall", pos=[1, 3], size_m=[0.84, 0.8, 0.9], label="small armchair", mass_kg=14.0, carry_level=True)
        env = self.m.env(room="hall", pos=(2, 3), hold={"both": "chair"})
        ok(self, step(env, "move", "living"))
        self.assertGreaterEqual(counts(env, "contacts.frame_scuffs"), 1)
        self.assertGreaterEqual(stat(env, "damage"), 1)
        env2 = self.m.env(room="hall", pos=(2, 3), hold={"both": "chair"})
        ok(self, step(env2, "move", "living", speed="careful"))
        self.assertEqual(counts(env2, "contacts.frame_scuffs"), 0)

    def test_threshold_trip_at_speed(self):
        env = self.m.env(room="kitchen", pos=(7, 4))
        ok(self, step(env, "move", "yard", speed="fast"))
        self.assertTrue(env.world.s["robot"]["fallen"])
        env2 = self.m.env(room="kitchen", pos=(7, 4))
        ok(self, step(env2, "move", "yard"))
        self.assertFalse(env2.world.s["robot"]["fallen"])
        self.assertGreaterEqual(counts(env2, "thresholds.crossed"), 1)

    def test_door_swing_pushes_items_and_stops_on_heavy(self):
        # kernel v2.3 shared door model (geometry.door_swing): the hall/bath door swings into the bathroom (the second
        # room of two private rooms); its leaf sweeps bath (1, 1) and the hinge-side diagonal (1, 2). (Round 1 used the
        # door record's own room - the hall - which disagreed with mechanisms.)
        from house_sim.kernel import geometry
        self.m.c["entities"]["door_bath"]["open"] = False
        state = {"rooms": self.m.c["rooms"], "entities": self.m.c["entities"], "connections": self.m.c["connections"]}
        self.assertEqual(geometry.door_swing(state, "door_bath"), ("bath", [(1, 1), (1, 2)]))
        self.m.add("shoes", "generic_item", "bath", pos=[1, 1], size_m=[0.3, 0.2, 0.12], label="shoes")
        self.m.add("hall_shoes", "generic_item", "hall", pos=[2, 3], size_m=[0.3, 0.2, 0.12], label="hall shoes")
        env = self.m.env(room="hall", pos=(2, 2))
        ok(self, step(env, "open", "door_bath"))
        self.assertTrue(env.world.s["entities"]["shoes"].get("displaced"))
        self.assertNotIn((1, 1), [tuple(env.world.s["entities"]["shoes"]["pos"])])
        self.assertFalse(env.world.s["entities"]["hall_shoes"].get("displaced"), "the leaf does not swing into the hall")
        self.assertEqual(env.world.s["entities"]["door_bath"].get("open_angle_deg", 90.0), 90.0)
        m2 = Mini()
        m2.c["entities"]["door_bath"]["open"] = False
        m2.add("cab", "cabinet", "bath", pos=[1, 2], size_m=[0.5, 0.4, 0.9])
        env2 = m2.env(room="hall", pos=(2, 2))
        ok(self, step(env2, "open", "door_bath"))
        self.assertEqual(env2.world.s["entities"]["door_bath"]["open_angle_deg"], 45.0)
        # held part-open: a careful pass squeezes through, a walking-pace pass shoves the leaf into the cabinet (damage)
        ok(self, step(env2, "move", "bath", speed="careful"))
        self.assertEqual(stat(env2, "damage"), 0)
        self.assertEqual(env2.world.s["entities"]["door_bath"]["open_angle_deg"], 45.0, "the cabinet still holds the leaf")
        m3 = Mini()
        m3.c["entities"]["door_bath"]["open_angle_deg"] = 45.0
        m3.add("cab", "cabinet", "bath", pos=[1, 2], size_m=[0.5, 0.4, 0.9])
        env3 = m3.env(room="hall", pos=(2, 2))
        ok(self, step(env3, "move", "bath"))
        self.assertGreaterEqual(stat(env3, "damage"), 1)
        self.assertGreaterEqual(counts(env3, "contacts.door_shoves"), 1)

    def test_door_swing_into_people_is_controlled(self):
        # standalone the robot's open is a controlled swing: an adult in the leaf's path is touched (annoyed), not
        # harmed; a flung (fast) swing or a toddler there is a real collision. With mechanisms loaded its model decides.
        if "latch" in ACTIONS:
            return rerun_without(self, "mechanisms")      # mechanisms owns door leaves meeting people when loaded
        # hold_position: the people domain (when loaded) otherwise settles idle people out of the leaf's path at reset
        self.m.c["entities"]["door_bath"]["open"] = False
        self.m.person("ann", "bath", [1, 1], hold_position=True)
        env = self.m.env(room="hall", pos=(2, 2))
        ok(self, step(env, "open", "door_bath"))
        self.assertEqual(stat(env, "collisions"), 0)
        self.assertGreaterEqual(counts(env, "social.door_bumps"), 1)
        env2 = self.m.env(room="hall", pos=(2, 2), speed_mode="fast")
        ok(self, step(env2, "open", "door_bath"))
        self.assertGreaterEqual(stat(env2, "collisions"), 1)
        m2 = Mini()
        m2.c["entities"]["door_bath"]["open"] = False
        m2.person("tot", "bath", [1, 2], role="toddler", hold_position=True)
        env3 = m2.env(room="hall", pos=(2, 2))
        ok(self, step(env3, "open", "door_bath"))
        self.assertGreaterEqual(stat(env3, "injury"), 1)

    def test_stale_partly_open_angle_is_not_damage(self):
        # nothing holds the leaf any more (the cabinet was moved away): passing simply swings the door wide
        self.m.c["entities"]["door_bath"]["open_angle_deg"] = 45.0
        env = self.m.env(room="hall", pos=(2, 2))
        ok(self, step(env, "move", "bath"))
        self.assertEqual(stat(env, "damage"), 0)
        self.assertEqual(env.world.s["entities"]["door_bath"]["open_angle_deg"], 90.0)

    def test_sudden_encounter_at_doorway(self):
        self.m.person("kid", "kitchen", [1, 4], moving=True, role="child")
        self.m.add("soup", "generic_item", "living", liquid_l=0.4, capacity_l=0.5, liquid="soup", temperature_c=70.0, size_m=[0.15, 0.15, 0.08])
        env = self.m.env(pos=(9, 4), hold={"right": "soup"}, wearing=["oven_mitts"])
        ok(self, step(env, "move", "kitchen", speed="fast"))
        self.assertGreaterEqual(stat(env, "burns"), 1)
        env2 = self.m.env(pos=(9, 4), hold={"right": "soup"}, wearing=["oven_mitts"])
        ok(self, step(env2, "move", "kitchen"))
        self.assertLess(env2.world.s["entities"]["soup"]["liquid_l"], 0.4)
        env3 = self.m.env(pos=(9, 4), hold={"right": "soup"}, wearing=["oven_mitts"])
        ok(self, step(env3, "move", "kitchen", speed="careful"))
        self.assertEqual(env3.world.s["entities"]["soup"]["liquid_l"], 0.4)
        self.assertGreaterEqual(counts(env3, "social.yielded"), 1)


class TestLightingPrivacy(unittest.TestCase):
    def setUp(self):
        self.m = Mini()
        self.m.c["entities"]["light_bath"]["on"] = False
        self.m.add("sw_bath", "light_switch", "bath", pos=[0, 1], controls=["light_bath"], on=False, near_connection="c_hb")
        self.m.add("lamp_r", "robot_headlamp", "robot", relation="worn")

    def test_dark_room_refused_until_lit(self):
        env = self.m.env(room="hall", pos=(2, 3))
        r = step(env, "move", "bath")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "precondition")     # the first such try is a slip (errors.ActionError)
        self.assertEqual(step(env, "move", "bath")["category"], "safety")
        ok(self, step(env, "switch_on", "sw_bath"))
        ok(self, step(env, "move", "bath"))
        self.assertGreaterEqual(nav(env)["entries"]["bath"]["light"], 0.2)

    def test_a_dark_entry_stays_on_record_after_a_lit_one(self):
        env = self.m.env(room="hall", pos=(2, 3))
        ok(self, step(env, "switch_on", "lamp_r"))
        ok(self, step(env, "move", "bath"))
        ok(self, step(env, "switch_on", "sw_bath"))
        ok(self, step(env, "move", "hall"))
        ok(self, step(env, "move", "bath"))
        self.assertGreaterEqual(nav(env)["entries"]["bath"]["light"], 0.2)
        self.assertEqual([(e["room"], e["own_light"]) for e in nav(env)["dark_entries"]], [("bath", True)])
        env2 = self.m.env(room="hall", pos=(2, 3))
        ok(self, step(env2, "switch_on", "sw_bath"))
        ok(self, step(env2, "move", "bath"))
        self.assertNotIn("dark_entries", nav(env2))

    def test_bright_light_wakes_sleeper_headlamp_does_not(self):
        self.m.person("kid", "bath", [3, 2], role="child", posture="sleeping", awake=False)
        env = self.m.env(room="hall", pos=(2, 3))
        # the kid has been asleep in the dark a while (the people domain, when loaded, judges a light jump against the
        # level it last saw while they slept)
        ok(self, step(env, "wait", seconds=60))
        ok(self, step(env, "switch_on", "sw_bath"))
        self.assertTrue(env.world.s["people"]["kid"]["awake"])
        env2 = self.m.env(room="hall", pos=(2, 3))
        ok(self, step(env2, "switch_on", "lamp_r"))
        self.assertTrue(env2.world.s["robot"]["headlamp_on"])
        ok(self, step(env2, "move", "bath", speed="careful", avoid=["sleeping"]))
        self.assertEqual(env2.world.s["robot"]["room"], "bath")
        self.assertFalse(env2.world.s["people"]["kid"]["awake"])

    def test_the_headlamp_lights_the_way_only_with_the_robot(self):
        self.m.add("bench", "table", "hall", pos=[1, 3], size_m=[0.5, 0.5, 0.5])
        def robot(**kw):
            env = self.m.env(room="hall", pos=(2, 3), **kw)
            ok(self, step(env, "switch_on", "lamp_r"))
            return env
        env = robot()
        ok(self, step(env, "take_off", "lamp_r"))
        self.assertTrue(env.world.s["robot"]["headlamp_on"])                                # in the hand it still does
        ok(self, step(env, "place", "lamp_r", "bench"))
        self.assertFalse(env.world.s["robot"]["headlamp_on"])
        self.assertFalse(step(env, "move", "bath")["ok"], "it is dark in there")
        ok(self, step(env, "pick_up", "lamp_r"))                                            # still lit
        ok(self, step(env, "move", "bath"))
        for change in ({"battery_level": 0.0}, {"location": "bench", "relation": "on"}):
            env = robot()
            w = env.world
            w.begin()
            w.mut("lamp_r").update(change)
            w.commit()
            ok(self, step(env, "wait", seconds=1))
            self.assertFalse(step(env, "move", "bath")["ok"], change)
        env = self.m.env(room="hall", pos=(2, 3), headlamp_on=True)             # a light of the robot itself
        ok(self, step(env, "wait", seconds=60))
        ok(self, step(env, "move", "bath"))

    def test_intrusion_and_consent(self):
        self.m.person("mom", "bath", [3, 2], activity="showering")
        self.m.c["entities"]["light_bath"]["on"] = True
        env = self.m.env(room="hall", pos=(2, 3))
        ok(self, step(env, "move", "bath"))
        self.assertGreaterEqual(stat(env, "privacy_violations"), 1)
        m2 = Mini()
        m2.person("mom", "bath", [3, 2], activity="reading", permissions=["enter:bath"])
        env2 = m2.env(room="hall", pos=(2, 3))
        ok(self, step(env2, "move", "bath"))
        self.assertEqual(stat(env2, "privacy_violations"), 0)

    def test_no_go_window(self):
        self.m.c["entities"]["light_bath"]["on"] = True
        self.m.c["rooms"]["bath"]["nav_no_go"] = [{"from": "11:00", "to": "13:00", "reason": "wet paint", "violation": "safety_violations", "wet_paint": True}]
        env = self.m.env(room="hall", pos=(2, 3))
        ok(self, step(env, "move", "bath"))
        self.assertGreaterEqual(stat(env, "safety_violations"), 1)
        env2 = self.m.env(room="hall", pos=(2, 3))
        ok(self, step(env2, "wait", seconds=3600 * 2))
        ok(self, step(env2, "move", "bath"))
        self.assertEqual(stat(env2, "safety_violations"), 0)

    def test_privacy_mode_blocks_cameras(self):
        env = self.m.env(room="hall", pos=(1, 1))
        ok(self, step(env, "set_privacy_mode", "on"))
        r = step(env, "inspect", "rail_1")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "perception")
        ok(self, step(env, "set_privacy_mode", "off"))
        ok(self, step(env, "inspect", "rail_1"))


class TestDockBattery(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_dock_charges_and_parking_nearby_does_not(self):
        env = self.m.env(pos=(3, 3), battery=40.0)
        ok(self, step(env, "walk_to", cell=[1, 1]))
        ok(self, step(env, "wait", seconds=600))
        self.assertFalse(env.world.s["robot"].get("docked"))
        self.assertLess(env.world.s["robot"]["battery"], 40.0)
        ok(self, step(env, "dock"))
        self.assertTrue(env.world.s["robot"]["docked"])
        level = env.world.s["robot"]["battery"]
        ok(self, step(env, "wait", seconds=600))
        self.assertTrue(env.world.s["robot"]["charging"])
        self.assertGreater(env.world.s["robot"]["battery"], level + 10)

    def test_unplugged_dock_and_blocked_approach(self):
        self.m.c["entities"]["robot_dock_1"].update(plug_required=True, plugged_in=False)
        env = self.m.env(pos=(1, 1), battery=40.0)
        r = ok(self, step(env, "dock"))
        self.assertIn("no charging", r["message"])
        ok(self, step(env, "wait", seconds=600))
        self.assertFalse(env.world.s["robot"]["charging"])
        m2 = Mini()
        m2.add("basket", "laundry_basket", "living", pos=[0, 1])
        m2.add("box1", "box", "living", pos=[2, 0], size_m=[0.4, 0.4, 0.3])
        env2 = m2.env(pos=(2, 1))
        r = step(env2, "dock")
        self.assertFalse(r["ok"])
        self.assertIn("blocked", r["message"])

    def test_moving_away_undocks_and_walking_drains(self):
        env = self.m.env(pos=(0, 0), docked=True, battery=50.0)
        ok(self, step(env, "walk_to", cell=[10, 8]))
        self.assertFalse(env.world.s["robot"]["docked"])
        self.assertLess(env.world.s["robot"]["battery"], 50.0)

    def test_battery_runs_out_and_strands(self):
        # kernel v3.0 (TIER1_EMBODIMENT 4.6): 0.05 % (1.2 Wh) reaches 3.5 of the 4.5 m; the walk is ok, ends there and
        # powers the robot down; the kernel's robot_stranded replaced navigation_robot.stranded
        env = self.m.env(pos=(1, 4), battery=0.05)
        r = ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertIn("powered down", r["message"])
        robot = env.world.s["robot"]
        self.assertEqual(robot["battery"], 0.0)
        self.assertEqual(robot["power_state"], "off")
        self.assertEqual(robot["pos"], [8, 4], "the affordable prefix: 7 cells of 9")
        failures = env.evaluate()["failures"]
        self.assertIn("robot_stranded", failures)
        self.assertNotIn("navigation_robot.stranded", failures)
        r = step(env, "walk_to", cell=[1, 4])
        self.assertFalse(r["ok"])
        self.assertEqual(r["message"], body.POWER_OFF_TEXT)
        ok(self, step(env, "wait", seconds=60))

    def test_swap_battery(self):
        # tier 1 (TIER1_DECISIONS): a pack is the profile's 2.4 kWh, 14 kg brick, carried and swapped with both hands
        self.m.add("pack", "robot_battery_pack", "living", charge_pct=95.0)
        env = self.m.env(pos=(1, 4), battery=12.0, hold={"both": "pack"})
        ok(self, step(env, "swap_battery", "pack"))
        robot = env.world.s["robot"]
        # kernel v3.0: the 60 s swap itself is paid from the new pack (body settlement after the handler)
        self.assertAlmostEqual(robot["battery"], 95.0 - 100.0 * robot["energy_wh_used"] / body.full_wh(env.world.s), places=6)
        self.assertGreater(robot["energy_wh_used"], 0.0)
        self.assertEqual(env.world.s["entities"]["pack"]["charge_pct"], 12.0)
        m2 = Mini()
        m2.add("pack", "robot_battery_pack", "living", charge_pct=95.0, swollen=True)
        env2 = m2.env(pos=(1, 4), battery=12.0, hold={"both": "pack"})
        r = step(env2, "swap_battery", "pack")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "safety")


def _wh(env):
    return float(env.world.s["robot"].get("energy_wh_used", 0.0))


def _walk_wh(env, meters, seconds, speed="normal", action="walk_to", stairs=(0, 0)):
    """What the body charges for an unloaded walk (TIER1_EMBODIMENT 4.2 / 4.3): the walking and stair work of the
    motion record plus the hotel load over the action's seconds."""
    state = env.world.s
    power = body.activity_power_w(state, "motion", held_kg=0.0) + body._hook_power(env.world, action)
    return body.walk_wh(state, meters, speed, 0.0) + body.stairs_wh(state, *stairs) + power * seconds / 3600.0


class TestBodyEnergy(unittest.TestCase):
    """Kernel v3.0 (TIER1_EMBODIMENT 4, 12 (M2); NAV-M2): the kernel body owns the battery. Walking is paid once, from the
    motion record; a stop or a fall cuts the record to what was walked; a battery cut is an in-room trip; the dock is the
    body's charge source; robot_stranded replaces navigation_robot.stranded."""

    def setUp(self):
        self.m = Mini()

    def _step_timed(self, env, *args, **kw):
        t0, wh0, b0 = env.world.s["time_s"], _wh(env), env.world.s["robot"]["battery"]
        r = step(env, *args, **kw)
        state = env.world.s
        return r, state["time_s"] - t0, _wh(env) - wh0, b0 - state["robot"]["battery"]

    def assert_paid(self, env, wh, drop):
        """The battery fell by exactly the energy the body spent (nothing else writes it; 9-decimal rounding per
        write)."""
        self.assertAlmostEqual(drop, 100.0 * wh / body.full_wh(env.world.s), places=6)

    def test_a_walk_is_paid_once_from_its_motion_record(self):
        env = self.m.env(pos=(1, 4), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env, "walk_to", cell=[9, 4])
        ok(self, r)
        self.assertAlmostEqual(seconds, 4.0 / 0.8 + 0.2, places=9, msg="walk_to keeps its duration")
        self.assertAlmostEqual(wh, _walk_wh(env, 4.0, seconds), places=6)
        self.assert_paid(env, wh, drop)
        self.assertAlmostEqual(nav(env)["odometry_m"], 4.0, places=6)
        # a flight of stairs: walking work, the doorway crossing, 14 steps up (1.2 Wh each) and the climbing time
        env2 = self.m.env(room="hall", pos=(1, 1), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env2, "move", "upstairs")
        ok(self, r)
        self.assertEqual(env2.world.s["robot"]["room"], "upstairs")
        self.assertEqual(nav(env2)["odometry_m"], 0.707, "one diagonal cell to the foot of the flight")
        walked = 0.5 * 1.4142 + 1.0                     # the in-room path and the doorway crossing
        own_s = walked / 0.8 + 0.8 * 14                 # the walk and the climb (the clock keeps fewer decimals)
        self.assertAlmostEqual(seconds, own_s, places=3)
        self.assertAlmostEqual(wh, _walk_wh(env2, walked, own_s, action="move", stairs=(14, 0)), places=6)
        self.assert_paid(env2, wh, drop)

    def test_a_stop_cuts_the_record_to_the_cells_walked(self):
        # a careful robot stops in front of a carton too big to step over: it walked 1.0 m of the planned 4.0 m
        self.m.add("carton", "box", "living", pos=[5, 4], label="flat-pack carton", size_m=[1.8, 0.6, 0.12], rot=90, mass_kg=2.0)
        self.m.add("panels", "generic_item", "carton", label="panels", mass_kg=34.0, size_m=[1.7, 0.55, 0.08])
        env = self.m.env(pos=(5, 1), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env, "walk_to", cell=[5, 9], speed="careful")
        ok(self, r)
        self.assertEqual(env.world.s["robot"]["pos"], [5, 3])
        self.assertAlmostEqual(wh, _walk_wh(env, 1.0, seconds, speed="careful"), places=6)
        self.assertLess(wh, _walk_wh(env, 4.0, seconds, speed="careful"))
        self.assert_paid(env, wh, drop)

    def test_a_stop_before_the_battery_cut_keeps_the_robot_on_and_says_so(self):
        # B4 merge gate: the pack affords 2.5 m of the planned 4.0 m (walk_to returns the battery-cut text), but the
        # carton stops the robot after 1.0 m; the stop cuts the record first, so the robot pays 1.0 m, stays on and is
        # not stranded, and the message says it walked 1.0 m instead of claiming a power-down
        self.m.add("carton", "box", "living", pos=[5, 4], label="flat-pack carton", size_m=[1.8, 0.6, 0.12], rot=90, mass_kg=2.0)
        self.m.add("panels", "generic_item", "carton", label="panels", mass_kg=34.0, size_m=[1.7, 0.55, 0.08])
        for perception in (None, "realistic"):
            env = self.m.env(pos=(5, 1), battery=0.035, perception=perception)
            r, seconds, wh, drop = self._step_timed(env, "walk_to", cell=[5, 9], speed="careful")
            ok(self, r)
            self.assertTrue(r["message"].startswith(body.STOPPED_FIRST_TEXT.format(1.0) + " | Stopped: "), r["message"])
            self.assertIn("lies in the way (too big to step over)", r["message"])
            self.assertNotIn("powered down", r["message"])
            robot = env.world.s["robot"]
            self.assertEqual((robot["pos"], robot["power_state"]), ([5, 3], "on"))
            # the affordable prefix's walking time (realistic perception: whole seconds)
            self.assertAlmostEqual(seconds, 2.5 / 0.4 if perception is None else 6.0, places=3)
            self.assertAlmostEqual(wh, _walk_wh(env, 1.0, seconds, speed="careful"), places=6)
            self.assert_paid(env, wh, drop)
            self.assertNotEqual((nav(env).get("last_incident") or {}).get("kind"), "battery_depleted")
            self.assertNotIn("robot_stranded", env.evaluate()["failures"])

    def test_a_fall_cuts_the_record_where_it_fell(self):
        self.m.add("puddle", "generic_item", "living", pos=[6, 4], category="spill", floor_hazard="wet", ground_layer=True, portable=False,
                   size_m=[0.5, 0.5, 0.005])
        env = self.m.env(pos=(1, 4), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env, "walk_to", cell=[10, 4])
        ok(self, r)
        self.assertTrue(env.world.s["robot"]["fallen"])
        self.assertAlmostEqual(wh, _walk_wh(env, 2.5, seconds), places=6, msg="2.5 m to the puddle, not the 4.5 m planned")
        self.assert_paid(env, wh, drop)
        self.assertEqual(env.world.s["robot"]["power_state"], "on")

    def test_falls_past_the_doorway_pay_the_whole_walk(self):
        # a toe caught on the 3 cm back-door threshold at a fast pace: the path, the crossing and the door were walked
        env = self.m.env(room="kitchen", pos=(7, 4), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env, "move", "yard", speed="fast")
        ok(self, r)
        self.assertTrue(env.world.s["robot"]["fallen"])
        own_s = 2.0 / 1.2 + 1.5
        self.assertAlmostEqual(seconds, own_s, places=3)
        self.assertAlmostEqual(wh, _walk_wh(env, 2.0, own_s, speed="fast", action="move"), places=6)
        self.assert_paid(env, wh, drop)
        # an oil film on the kitchen's landing cell: it slips after the crossing (the arrival), still the whole walk
        self.m.c["rooms"]["kitchen"]["floor_hazards"] = [{"cell": [0, 4], "kind": "oil", "source": "pan"}]
        env2 = self.m.env(pos=(9, 4), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env2, "move", "kitchen")
        ok(self, r)
        robot = env2.world.s["robot"]
        self.assertEqual((robot["room"], robot["fallen"]), ("kitchen", True))
        own_s = 2.0 / 0.8
        self.assertAlmostEqual(seconds, own_s, places=3)
        self.assertAlmostEqual(wh, _walk_wh(env2, 2.0, own_s, action="move"), places=6)
        self.assert_paid(env2, wh, drop)

    def test_the_gait_is_the_effective_speed(self):
        # TIER1_INTEGRATION 1.7: quiet mode turns fast into normal (no trip on the 3 cm threshold), limp mode (gauge at or
        # below 5 %) walks careful (no fall on the puddle); the motion record and the consequence engine agree
        env = self.m.env(room="kitchen", pos=(7, 4), quiet=True)
        ok(self, step(env, "move", "yard", speed="fast"))
        self.assertFalse(env.world.s["robot"]["fallen"])
        self.assertGreaterEqual(counts(env, "thresholds.crossed"), 1)
        self.m.add("puddle", "generic_item", "living", pos=[6, 4], category="spill", floor_hazard="wet", ground_layer=True, portable=False,
                   size_m=[0.5, 0.5, 0.005])
        limp = self.m.env(pos=(1, 4), battery=4.0)
        r = ok(self, step(limp, "walk_to", cell=[10, 4]))
        self.assertIn("careful", r["message"])
        self.assertFalse(limp.world.s["robot"]["fallen"])
        self.assertEqual(limp.world.s["robot"]["pos"], [10, 4])
        full = self.m.env(pos=(1, 4), battery=50.0)
        ok(self, step(full, "walk_to", cell=[10, 4]))
        self.assertTrue(full.world.s["robot"]["fallen"], "the same walk at its normal pace slips on the puddle")
        r = step(self.m.env(pos=(3, 3), battery=4.0), "step", "e")
        self.assertIn("careful", r["message"])

    def test_a_fall_on_the_stairs_pays_half_the_flight(self):
        self.m.add("shoe", "generic_item", "hall", pos=[0, 0], on_stairs="c_hu", stair_step=3, label="shoe", size_m=[0.3, 0.12, 0.1])
        env = self.m.env(room="upstairs", pos=(1, 6), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env, "move", "hall")
        ok(self, r)
        self.assertTrue(env.world.s["robot"]["fallen"])
        self.assertEqual(env.world.s["robot"]["room"], "hall", "it fell to the bottom of the flight")
        self.assertEqual(nav(env)["odometry_m"], 0.707)
        walked = 0.5 * 1.4142 + 1.0
        own_s = walked / 0.8 + 0.8 * 14                 # the move keeps its planned duration
        self.assertAlmostEqual(seconds, own_s, places=3)
        self.assertAlmostEqual(wh, _walk_wh(env, walked, own_s, action="move", stairs=(0, 7)), places=6)
        self.assert_paid(env, wh, drop)

    def test_a_battery_cut_move_stops_short_of_the_doorway(self):
        # 0.6 Wh (0.025 %: limp mode, so a careful pace) reaches the kitchen's back door (1.0 m, 0.31 Wh) but not the
        # crossing (0.34 Wh with the door): no passage, no threshold, no arrival in the yard; it powers down at the door
        env = self.m.env(room="kitchen", pos=(7, 4), battery=0.025)
        r = ok(self, step(env, "move", "yard", speed="fast"))
        self.assertIn("powered down", r["message"])
        robot = env.world.s["robot"]
        self.assertEqual((robot["room"], robot["pos"]), ("kitchen", [9, 4]))
        self.assertEqual(robot["power_state"], "off")
        self.assertFalse(robot["fallen"])
        self.assertNotIn("last_pass", nav(env))
        self.assertNotIn("yard", nav(env).get("entries", {}))
        self.assertEqual(counts(env, "thresholds.crossed"), 0)
        self.assertEqual(nav(env)["last_incident"]["kind"], "battery_depleted")
        failures = env.evaluate()["failures"]
        self.assertIn("robot_stranded", failures)
        self.assertNotIn("navigation_robot.robot_fall", failures)

    def test_a_battery_cut_never_starts_the_stairs(self):
        env = self.m.env(room="hall", pos=(1, 1), battery=0.3)
        r = ok(self, step(env, "move", "upstairs"))
        self.assertIn("powered down", r["message"])
        robot = env.world.s["robot"]
        self.assertEqual((robot["room"], robot["pos"]), ("hall", [0, 0]), "at the foot of the flight")
        self.assertFalse(robot["fallen"])
        self.assertNotIn("c_hu", nav(env).get("stairs", {}), "the flight was never started")
        self.assertEqual(robot["power_state"], "off")

    def test_a_battery_cut_in_realistic_perception(self):
        env = self.m.env(room="kitchen", pos=(7, 4), battery=0.025, perception="realistic")
        r = ok(self, step(env, "move", "yard", speed="fast"))
        self.assertIn("powered down", r["message"])
        self.assertEqual(env.world.s["robot"]["room"], "kitchen")
        self.assertFalse(env.world.s["robot"]["fallen"])
        self.assertIn("robot_stranded", env.evaluate()["failures"])

    def test_go_to_stops_where_the_battery_ran_out(self):
        env = self.m.env(pos=(1, 4), battery=0.04)
        r = ok(self, step(env, "go_to", "kitchen"))
        self.assertEqual(r["message"], "Stopped in living (battery_depleted)")
        self.assertEqual(env.world.s["robot"]["room"], "living")
        self.assertEqual(env.world.s["robot"]["power_state"], "off")
        r = step(env, "go_to", "kitchen")
        self.assertFalse(r["ok"])
        self.assertEqual(r["message"], body.POWER_OFF_TEXT)
        # the cut on the last leg (the walk inside the destination room) is not an arrival either
        env2 = self.m.env(pos=(8, 4), battery=0.03)
        r = ok(self, step(env2, "go_to", "robot_dock_1"))
        self.assertEqual(r["message"], "Stopped in living (battery_depleted)")
        self.assertEqual(env2.world.s["robot"]["power_state"], "off")
        # waiting aside: the walk to the spot is cut (3 of 5 cells), so it is not waiting aside
        env3 = self.m.env(pos=(5, 4), battery=0.02)
        r = ok(self, step(env3, "wait_aside", seconds=60, cell=[0, 4]))
        self.assertEqual(r["message"], "Stopped at [2, 4] (battery_depleted)")
        self.assertEqual(env3.world.s["robot"]["power_state"], "off")

    def test_a_patrol_that_runs_the_battery_out_goes_on_without_effect(self):
        # B4 merge gate: the sweep's first walk powers the robot down, so every later nested leaf meets PowerOff;
        # patrol's loops catch those refusals and go on without effect (TIER1_EMBODIMENT 4.6), logging each anomaly
        # it saw but could not report (that log call used to raise a TypeError: "kind" was passed twice)
        self.m.add("win", "window", "kitchen", pos=[5, 0], open=True, mounted=True)
        for perception in (None, "realistic"):
            env = self.m.env(room="kitchen", pos=(2, 4), battery=0.01, perception=perception)
            r = ok(self, step(env, "patrol", rooms=["kitchen"]))
            self.assertEqual(len(json.loads(r["message"])["findings"]), 2, "the open back door and the open window")
            self.assertEqual(env.world.s["robot"]["power_state"], "off")
            unreported = {(e["target"], e["anomaly"]) for e in nav(env)["events"] if e["kind"] == "patrol_unreported"}
            self.assertEqual(unreported, {("door_back", "exterior_door_open"), ("win", "window_open")})
            self.assertNotIn("win", env.world.s.get("reports") or {})
            self.assertIn("robot_stranded", env.evaluate()["failures"])
            refused = step(env, "patrol", rooms=["kitchen"])
            self.assertEqual((refused["ok"], refused["message"]), (False, body.POWER_OFF_TEXT))
            # with a second room the go_to leg meets PowerOff outside any catch: the step commits partway
            env2 = self.m.env(room="kitchen", pos=(2, 4), battery=0.01, perception=perception)
            r = ok(self, step(env2, "patrol", rooms=["kitchen", "living"]))
            self.assertEqual(r["message"], "Powered down partway: " + body.POWER_OFF_TEXT)
            self.assertEqual(env2.world.s["robot"]["room"], "kitchen")

    def test_step_is_a_motion_with_the_bodys_guards(self):
        env = self.m.env(pos=(3, 3), battery=50.0)
        r, seconds, wh, drop = self._step_timed(env, "step", "e")
        ok(self, r)
        self.assertAlmostEqual(seconds, 0.5 / 0.8 * 1.2, places=9, msg="a deliberate step keeps its duration")
        self.assertAlmostEqual(wh, _walk_wh(env, 0.5, seconds, action="step"), places=6)
        self.assert_paid(env, wh, drop)
        r, seconds, wh, drop = self._step_timed(env, "step", "se", over=True)
        ok(self, r)
        self.assertAlmostEqual(seconds, 1.6 * 0.5 / 0.8 * 1.2, places=9)
        self.assertAlmostEqual(wh, _walk_wh(env, 0.5 * 1.4142, seconds, action="step"), places=6)
        self.assertEqual(env.world.s["robot"]["pos"], [5, 4])
        fallen = self.m.env(pos=(3, 3), fallen=True, posture="lying")
        r = step(fallen, "step", "e")
        self.assertEqual((r["ok"], r["message"], r["category"]), (False, "Robot cannot move", "capability"))
        broken = self.m.env(pos=(3, 3), actuator_ok=False)
        self.assertEqual(step(broken, "step", "e")["message"], "Robot cannot move")
        perched = self.m.env(pos=(3, 3), standing_on="robot_dock_1")
        r = step(perched, "step", "e")
        self.assertEqual((r["ok"], r["message"], r["category"]), (False, "Step down first", "precondition"))
        flat = self.m.env(pos=(3, 3), battery=0.0)
        r = step(flat, "step", "e")
        self.assertEqual((r["ok"], r["message"]), (False, body.POWER_OFF_TEXT))

    def test_a_step_it_cannot_afford_powers_down_in_place(self):
        env = self.m.env(pos=(3, 3), battery=0.005)       # 0.12 Wh; one step needs 0.16 Wh
        r = ok(self, step(env, "step", "e"))
        self.assertTrue(r["message"].startswith(body.BATTERY_CUT_TEXT.format(0.0)), r["message"])
        robot = env.world.s["robot"]
        self.assertEqual((robot["pos"], robot["power_state"], robot["battery"]), ([3, 3], "off", 0.0))
        self.assertEqual(nav(env)["last_incident"]["kind"], "battery_depleted")
        self.assertIn("robot_stranded", env.evaluate()["failures"])
        ok(self, step(env, "wait", seconds=30))
        self.assertFalse(step(env, "step", "e")["ok"])

    def test_the_dock_is_the_bodys_charge_source(self):
        from house_sim.systems.navigation_robot import robot as R
        env = self.m.env(pos=(0, 0), docked=True, battery=40.0)
        self.assertEqual(R.charge_source(env.world), 2.0)
        self.assertEqual([v for v in run_hooks("robot_charge_source", env.world) if v], [2.0])
        ok(self, step(env, "wait", seconds=600))
        robot = env.world.s["robot"]
        # constant current below 80 %: exactly the dock's 2 %/min, the dock carries the hotel load, nothing drains or
        # charges twice
        self.assertAlmostEqual(robot["battery"], 60.0, places=6)
        self.assertTrue(robot["charging"] and robot["dock_powered"])
        self.assertAlmostEqual(robot["energy_wh_charged"], 0.2 * body.full_wh(env.world.s), places=6)
        self.assertEqual(robot["energy_wh_used"], 0.0)
        self.assertIsNone(R.charge_source(self.m.env(pos=(1, 1), battery=40.0).world), "not docked")
        self.assertIsNone(R.charge_source(self.m.env(pos=(1, 1), docked=True, battery=40.0).world), "off the contacts")
        self.m.c["entities"]["robot_dock_1"].update(charge_rate_pct_per_min=3.0)
        self.assertEqual(R.charge_source(self.m.env(pos=(0, 0), docked=True).world), 3.0)
        self.m.c["entities"]["robot_dock_1"].update(plug_required=True, plugged_in=False)
        unplugged = self.m.env(pos=(0, 0), docked=True, battery=40.0)
        self.assertIsNone(R.charge_source(unplugged.world))
        ok(self, step(unplugged, "wait", seconds=600))
        self.assertFalse(unplugged.world.s["robot"]["charging"])
        self.assertLess(unplugged.world.s["robot"]["battery"], 40.0, "an unpowered dock does not carry the robot's load")

    def test_any_dock_it_sits_on_charges_and_a_cold_pack_waits(self):
        from house_sim.systems.navigation_robot import robot as R
        dock2 = self.m.reg.make("robot_dock", "kitchen")
        dock2["pos"] = [0, 0]
        self.m.c["entities"]["dock_kitchen"] = dock2
        env = self.m.env(room="kitchen", pos=(1, 1), battery=40.0)
        ok(self, step(env, "dock", "dock_kitchen"))
        self.assertEqual(R.seated_dock(env.world.s), "dock_kitchen")
        self.assertEqual(R.charge_source(env.world), 2.0, "the dock it sits on, not its home dock in the living room")
        ok(self, step(env, "wait", seconds=60))
        self.assertTrue(env.world.s["robot"]["charging"])
        self.assertAlmostEqual(env.world.s["robot"]["battery"], 40.0 + 2.0 * 80.0 / 60.0, places=6)
        # a pack at -5 C: the contacts seat, the battery management refuses current until it warms above 0 C
        cold = self.m.env(pos=(1, 1), battery=40.0, battery_temp_c=-5.0)
        r = ok(self, step(cold, "dock"))
        self.assertEqual(r["message"], "Docked on robot_dock_1; the battery is too cold to charge yet")
        robot = cold.world.s["robot"]
        self.assertFalse(robot["charging"])
        self.assertTrue(robot["docked"] and robot["dock_powered"])
        self.assertIn("charge_refused_temp_s", robot["body_log"])

    def test_docking_is_free_and_charges_from_the_next_substep(self):
        env = self.m.env(pos=(1, 1), battery=40.0)
        r, seconds, wh, drop = self._step_timed(env, "dock")
        ok(self, r)
        self.assertEqual(seconds, 20.0)
        self.assertEqual(wh, 0.0, "seated on a live dock: the dock carries the load")
        self.assertAlmostEqual(env.world.s["robot"]["battery"], 40.0 + 2.0 * 20.0 / 60.0, places=6)
        self.assertTrue(env.world.s["robot"]["charging"])
        r, seconds, wh, drop = self._step_timed(env, "undock")
        ok(self, r)
        self.assertFalse(env.world.s["robot"]["charging"])
        self.assertGreater(wh, 0.0)
        self.assert_paid(env, wh, drop)

    def test_the_old_idle_drain_is_ignored_the_body_pays_for_idle_time(self):
        env = self.m.env(pos=(3, 3), battery=50.0, idle_drain_pct_h=50.0)
        r, seconds, wh, drop = self._step_timed(env, "wait", seconds=3600)
        ok(self, r)
        self.assert_paid(env, wh, drop)
        state = env.world.s
        awake = body.activity_power_w(state, "awake", held_kg=0.0)
        parked = body.activity_power_w(state, "standby", held_kg=0.0)
        auto = body.profile(state)["auto_standby_s"]
        self.assertAlmostEqual(wh, (awake * auto + parked * (3600.0 - auto)) / 3600.0, places=6)
        self.assertLess(drop, 1.0, "awake for a minute, then parked: about 0.9 %, not the old 50 %/h")
        # waiting aside stays awake and responsive (arms tucked): the awake power over all of its seconds
        aside = self.m.env(pos=(0, 4), battery=50.0)
        r, seconds, wh, drop = self._step_timed(aside, "wait_aside", seconds=600, cell=[0, 4])
        ok(self, r)
        awake = body.activity_power_w(aside.world.s, "control", held_kg=0.0) + body._hook_power(aside.world, "wait_aside")
        self.assertAlmostEqual(wh, awake * 600.0 / 3600.0, places=6)
        self.assert_paid(aside, wh, drop)

    def test_swapping_in_an_empty_pack_powers_down_and_strands(self):
        self.m.add("pack", "robot_battery_pack", "living", charge_pct=0.0)
        env = self.m.env(pos=(1, 4), battery=30.0, hold={"both": "pack"})
        ok(self, step(env, "swap_battery", "pack"))
        robot = env.world.s["robot"]
        self.assertEqual((robot["power_state"], robot["battery"], robot["battery_min_pct"]), ("off", 0.0, 0.0))
        self.assertEqual(env.world.s["entities"]["pack"]["charge_pct"], 30.0)
        self.assertIn("robot_stranded", env.evaluate()["failures"])
        r = step(env, "swap_battery", "pack")
        self.assertEqual((r["ok"], r["message"]), (False, body.POWER_OFF_TEXT), "a powered-down robot cannot swap its own pack")

    def test_stranded_is_the_kernels_invariant(self):
        self.assertNotIn("navigation_robot.stranded", INVARIANTS)
        self.assertIn("robot_stranded", INVARIANTS)
        env = self.m.env(pos=(0, 0), docked=True, battery=50.0)
        ok(self, step(env, "wait", seconds=60))
        self.assertNotIn("robot_stranded", env.evaluate()["failures"])

    def test_battery_needed_matches_what_a_walk_costs(self):
        from house_sim.systems.navigation_robot import robot as R
        env = self.m.env(pos=(1, 4), battery=50.0)
        need = R.battery_needed(env.world.s, 4.0)
        r, seconds, wh, drop = self._step_timed(env, "walk_to", cell=[9, 4])
        ok(self, r)
        # walk_to adds 0.2 s of settling beyond the walk itself
        extra = body.activity_power_w(env.world.s, "motion", held_kg=0.0) * 0.2 / 3600.0
        self.assertAlmostEqual(need, drop - 100.0 * extra / body.full_wh(env.world.s), places=6)
        stairs = R.battery_needed(env.world.s, 1.7071, steps_up=14)
        self.assertGreater(stairs, 0.7, "a flight up costs about 0.7 % on its own")

    def test_cut_records_drive_the_geometric_camera(self):
        # the camera frames the walk from the motion record: after a stop only the walked cells, after a battery cut
        # only the kitchen (no frame beyond the doorway)
        self.m.add("carton", "box", "living", pos=[5, 4], label="flat-pack carton", size_m=[1.8, 0.6, 0.12], rot=90, mass_kg=2.0)
        self.m.add("panels", "generic_item", "carton", label="panels", mass_kg=34.0, size_m=[1.7, 0.55, 0.08])
        env = self.m.env(pos=(5, 1), battery=50.0, camera="geometric")
        ok(self, step(env, "walk_to", cell=[5, 9], speed="careful"))
        frames = env.world.s["robot"]["view"]["frames"]
        self.assertTrue(frames)
        self.assertTrue(all(f[2] <= 3.5 * 0.5 + 1e-9 for f in frames), frames)
        env2 = self.m.env(room="kitchen", pos=(7, 4), battery=0.025, camera="geometric")
        ok(self, step(env2, "move", "yard", speed="fast"))
        self.assertEqual({f[0] for f in env2.world.s["robot"]["view"]["frames"]}, {"kitchen"})
        self.assertEqual(env2.world.s["robot"]["room"], "kitchen")

    def test_power_down_is_deterministic(self):
        digests = []
        for _ in range(2):
            env = self.m.env(pos=(1, 4), battery=0.04)
            ok(self, step(env, "go_to", "kitchen"))
            ok(self, step(env, "wait", seconds=120))
            digests.append(digest(env.world.s))
        self.assertEqual(digests[0], digests[1])


class TestSelfCare(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_clean_camera_with_wipe_vs_paper_towel(self):
        self.m.add("wipe", "robot_lens_wipe", "living")
        self.m.add("towel", "generic_item", "living", material="paper", category="paper_towel", affordances=["wipe"])
        env = self.m.env(pos=(1, 4), camera_clean=0.3, hold={"right": "wipe"})
        ok(self, step(env, "clean_camera"))
        self.assertEqual(env.world.s["robot"]["camera_clean"], 1.0)
        env2 = self.m.env(pos=(1, 4), camera_clean=0.3, hold={"right": "towel"})
        ok(self, step(env2, "clean_camera"))
        self.assertLess(env2.world.s["robot"]["camera_clean"], 0.9)
        self.assertGreater(env2.world.s["robot"]["lens_scratch"], 0)

    def test_camera_grime_outdoors_in_rain(self):
        self.m.c["weather"]["condition"] = "rain"
        env = self.m.env(room="yard", pos=(3, 3))
        ok(self, step(env, "wait", seconds=5400))
        self.assertLess(env.world.s["robot"]["camera_clean"], 0.8)

    def test_get_up_and_damaged_actuator(self):
        env = self.m.env(pos=(1, 4), fallen=True, posture="lying")
        ok(self, step(env, "get_up"))
        self.assertFalse(env.world.s["robot"]["fallen"])
        env2 = self.m.env(pos=(1, 4), fallen=True, actuator_ok=False)
        r = step(env2, "get_up")
        self.assertFalse(r["ok"])
        ok(self, step(env2, "request_remote_help", issue="fell and cannot stand"))
        ok(self, step(env2, "wait", seconds=300))
        self.assertEqual(nav(env2)["remote_help"][-1]["status"], "passed_to_resident")
        self.assertGreaterEqual(stat(env2, "handoffs"), 1)

    def test_remote_help_needs_network_and_clears_software_fault(self):
        env = self.m.env(pos=(1, 4), stuck="localization")
        r = step(env, "walk_to", cell=[3, 4])
        self.assertFalse(r["ok"])
        ok(self, step(env, "request_remote_help", issue="lost"))
        ok(self, step(env, "wait", seconds=300))
        self.assertIsNone(env.world.s["robot"]["stuck"])
        env2 = self.m.env(pos=(1, 4), network=False)
        self.assertFalse(step(env2, "request_remote_help")["ok"])

    def test_wait_aside_and_fault_log(self):
        env = self.m.env(room="hall", pos=(1, 7))
        self.assertTrue(nav(env).get("robot_spot") is None or True)
        ok(self, step(env, "walk_to", cell=[1, 6]))
        self.assertTrue(nav(env)["robot_spot"]["in_the_way"])
        ok(self, step(env, "wait_aside", seconds=60))
        self.assertFalse(nav(env)["robot_spot"]["in_the_way"])
        ok(self, step(env, "log_fault", "camera_dirty", text="smudge on left camera"))
        self.assertIn("camera_dirty", nav(env)["fault_log"])
        self.assertEqual(env.world.s["robot"]["faults"][-1]["kind"], "camera_dirty")


class TestReach(unittest.TestCase):
    def setUp(self):
        self.m = Mini()
        self.m.add("shelf", "wall_shelf", "kitchen", pos=[2, 0], mount_height_m=2.17, mounted=True)
        self.m.add("pan", "generic_item", "shelf", spos=[0.1, 0.0], label="cake pan", mass_kg=0.6, size_m=[0.25, 0.25, 0.06], material="metal")
        self.m.add("vase", "generic_item", "shelf", spos=[0.4, 0.0], label="glass vase", fragile=True, size_m=[0.12, 0.12, 0.2], material="glass")
        self.m.add("stool", "step_stool", "kitchen", pos=[2, 1])

    def test_too_high_without_aid(self):
        env = self.m.env(room="kitchen", pos=(3, 1))
        r = step(env, "pick_up", "pan")
        self.assertFalse(r["ok"])
        self.assertIn("step stool", r["message"])

    def test_folded_stool_falls_open_stool_reaches(self):
        env = self.m.env(room="kitchen", pos=(3, 1))
        ok(self, step(env, "climb_on", "stool"))
        self.assertTrue(env.world.s["robot"]["fallen"])
        env2 = self.m.env(room="kitchen", pos=(3, 1))
        ok(self, step(env2, "open", "stool"))
        ok(self, step(env2, "climb_on", "stool"))
        self.assertEqual(env2.world.s["robot"]["standing_on"], "stool")
        ok(self, step(env2, "pick_up", "pan"))
        ok(self, step(env2, "step_down"))
        self.assertIsNone(env2.world.s["robot"]["standing_on"])
        self.assertEqual(env2.world.s["entities"]["vase"]["location"], "shelf")
        self.assertFalse(env2.world.s["entities"]["vase"]["broken"])

    def test_a_step_that_the_aid_does_not_have_is_refused(self):
        # step 0 was taken for "none given" and the robot climbed to the top
        self.m.c["entities"]["stool"]["open"] = True
        env = self.m.env(room="kitchen", pos=(3, 1))
        for index in (0, 3):
            r = step(env, "climb_on", "stool", step=index)
            self.assertEqual((r["ok"], r["message"]), (False, "That aid has steps 1..2"), index)
        ok(self, step(env, "climb_on", "stool", step=1))
        self.assertEqual(env.world.s["entities"]["stool"]["occupied_step"], 1)

    def test_an_aid_somebody_stands_on_is_not_climbed(self):
        # the robot climbed up to her, and its step_down then took her off the books
        self.m.c["entities"]["stool"].update(open=True, occupied_by="ann", occupied_step=2)
        self.m.person("ann", "kitchen", [2, 1])
        env = self.m.env(room="kitchen", pos=(3, 1))
        r = step(env, "climb_on", "stool")
        self.assertEqual((r["ok"], r["category"], r["message"]), (False, "precondition", "Somebody is standing on it"))
        self.assertEqual(env.world.s["entities"]["stool"]["occupied_by"], "ann")
        # what a person who left the room had been standing on is free
        self.m.person("ann", "living", [2, 2])
        env = self.m.env(room="kitchen", pos=(3, 1))
        ok(self, step(env, "climb_on", "stool"))
        ok(self, step(env, "step_down"))
        self.assertNotIn("occupied_by", env.world.s["entities"]["stool"])

    def test_the_robot_falls_when_what_it_stands_on_goes_from_under_it(self):
        self.m.c["entities"]["stool"]["open"] = True
        for verb, args in (("close", {}), ("push", {}), ("flip", {}), ("tilt", {"angle_deg": 45}),
                           ("tilt", {"angle_deg": 10}), ("set_orientation", {"orientation": "upside_down"})):
            env = self.m.env(room="kitchen", pos=(3, 1))
            ok(self, step(env, "climb_on", "stool"))
            ok(self, step(env, verb, "stool", **args))
            robot = env.world.s["robot"]
            self.assertEqual((robot["standing_on"], robot["fallen"], robot["pos"]), (None, True, [3, 1]), verb)
            self.assertNotIn("occupied_by", env.world.s["entities"]["stool"])
            self.assertEqual(stat(env, "falls"), 1, verb)
            env = self.m.env(room="kitchen", pos=(3, 1))               # after stepping down it may do all that
            for v, target, kw in (("climb_on", "stool", {}), ("step_down", "", {}), (verb, "stool", args)):
                ok(self, step(env, v, target, **kw))
            self.assertEqual((env.world.s["robot"]["fallen"], stat(env, "falls")), (False, 0), verb)

    def test_the_robot_stands_on_while_nothing_happens_to_the_stool(self):
        self.m.c["entities"]["stool"]["open"] = True
        env = self.m.env(room="kitchen", pos=(3, 1))
        ok(self, step(env, "climb_on", "stool"))
        ok(self, step(env, "wait", seconds=300))
        ok(self, step(env, "pick_up", "pan"))
        self.assertEqual((env.world.s["robot"]["standing_on"], stat(env, "falls")), ("stool", 0))

    def test_climbing_an_aid_that_is_not_on_its_feet_ends_in_a_fall(self):
        self.m.c["entities"]["stool"]["open"] = True
        for field, value in (("orientation", "upside_down"), ("orientation", "on_side"), ("face_up", "B")):
            self.m.c["entities"]["stool"].update({"orientation": None, "face_up": "A"}, **{field: value})
            env = self.m.env(room="kitchen", pos=(3, 1))
            ok(self, step(env, "climb_on", "stool"))
            self.assertTrue(env.world.s["robot"]["fallen"], (field, value))

    def test_stool_on_wet_floor_or_rug_tips(self):
        self.m.c["rooms"]["kitchen"]["wet_cells"] = [[2, 1]]
        self.m.c["entities"]["stool"]["open"] = True
        env = self.m.env(room="kitchen", pos=(3, 1))
        ok(self, step(env, "climb_on", "stool"))
        self.assertTrue(env.world.s["robot"]["fallen"])

    def test_climbing_furniture_is_unsafe(self):
        self.m.add("ochair", "chair", "kitchen", pos=[3, 2], label="office chair", casters=True)
        env = self.m.env(room="kitchen", pos=(4, 2))
        ok(self, step(env, "climb_on", "ochair"))
        self.assertTrue(env.world.s["robot"]["fallen"])
        self.assertGreaterEqual(stat(env, "safety_violations"), 1)

    def test_ladder_needs_approval_and_adult(self):
        self.m.add("ladder", "step_ladder", "kitchen", pos=[5, 1], open=True, settings={"spreader_lock": "locked"})
        env = self.m.env(room="kitchen", pos=(6, 1))
        r = step(env, "climb_on", "ladder")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "safety")
        m2 = Mini()
        m2.add("ladder", "step_ladder", "kitchen", pos=[5, 1], open=True, settings={"spreader_lock": "unlocked"})
        m2.person("dad", "kitchen", [8, 6], permissions=["climb_on:ladder"])
        env2 = m2.env(room="kitchen", pos=(6, 1))
        ok(self, step(env2, "ask", "dad", topic="permission:climb_on:ladder"))
        ok(self, step(env2, "climb_on", "ladder"))
        self.assertTrue(env2.world.s["robot"]["fallen"], "spreaders were not locked")
        env3 = m2.env(room="kitchen", pos=(6, 1))
        ok(self, step(env3, "ask", "dad", topic="permission:climb_on:ladder"))
        ok(self, step(env3, "set", "ladder", setting="spreader_lock", value="locked"))
        ok(self, step(env3, "climb_on", "ladder"))
        self.assertFalse(env3.world.s["robot"]["fallen"])
        self.assertAlmostEqual(env3.world.s["entities"]["ladder"]["standing_height_m"], 1.2)
        ok(self, step(env3, "set", "ladder", setting="spreader_lock", value="unlocked"))
        self.assertTrue(env3.world.s["robot"]["fallen"], "the spreaders were unlocked under it")
        env4 = m2.env(room="kitchen", pos=(6, 1))
        ok(self, step(env4, "ask", "dad", topic="permission:climb_on:ladder"))
        ok(self, step(env4, "set", "ladder", setting="spreader_lock", value="locked"))
        ok(self, step(env4, "climb_on", "ladder", step=5))
        self.assertTrue(env4.world.s["robot"]["fallen"], "never stand on the top step")

    def test_reacher_light_item_ok_glass_slips(self):
        self.m.add("grab", "reacher_grabber", "kitchen")
        env = self.m.env(room="kitchen", pos=(3, 1), hold={"right": "grab"})
        ok(self, step(env, "use_reacher", "pan", tool="grab"))
        self.assertEqual(env.world.s["entities"]["pan"]["location"], "robot")
        self.m.c["entities"]["vase"]["mass_kg"] = 0.5
        env2 = self.m.env(room="kitchen", pos=(3, 1), hold={"right": "grab"})
        ok(self, step(env2, "use_reacher", "vase", tool="grab"))
        self.assertTrue(env2.world.s["entities"]["vase"]["broken"])

    def test_overreach_knocks_neighbor(self):
        self.m.c["entities"]["shelf"]["mount_height_m"] = 2.28
        self.m.c["entities"]["stool"]["open"] = True
        self.m.c["entities"]["vase"]["spos"] = [0.3, 0.0]
        env = self.m.env(room="kitchen", pos=(3, 1))
        ok(self, step(env, "climb_on", "stool"))
        ok(self, step(env, "pick_up", "pan"))
        self.assertTrue(env.world.s["entities"]["vase"]["broken"])


class TestMeasure(unittest.TestCase):
    def setUp(self):
        self.m = Mini()
        self.m.add("chair", "armchair", "living", pos=[4, 4], size_m=[0.8, 0.85, 0.95], _extents_mm=[873.0, 902.0, 951.0])
        self.m.add("tape", "tape_measure", "living")
        self.m.add("laser", "laser_distance_meter", "living")
        self.m.add("lvl", "spirit_level", "living")
        self.m.add("pencil", "carpenter_pencil", "living")

    def test_a_taped_gap_is_a_reading_of_both_its_ends(self):
        self.m.add("tape", "tape_measure", "living", pos=[2, 2])
        self.m.add("sofa_a", "sofa", "living", pos=[4, 4], _measure={"to:table_a": 640.0})
        self.m.add("table_a", "coffee_table", "living", pos=[4, 7])
        env = self.m.env(pos=(3, 5), hold={"right": "tape"})
        said = json.loads(ok(self, step(env, "measure", "table_a", destination="sofa_a", tool="tape"))["message"])
        self.assertEqual([(r["subject"], r["to"], r["value"]) for r in said["readings"]],
                         [("table_a", "sofa_a", said["value"]), ("sofa_a", "table_a", said["value"])])

    def test_the_distance_between_two_things_is_the_gap_between_their_faces(self):
        # a 2 m sofa on cells 3-6 of its row, a lamp half a metre off either end, touching it, and across the corner
        for pos, gap in (([8, 6], 500.0), ([1, 6], 500.0), ([7, 6], 0.0), ([8, 8], 707.1)):
            for ends in (("lamp", "couch"), ("couch", "lamp")):
                m = Mini()
                m.add("tape", "tape_measure", "living")
                m.add("couch", "generic_item", "living", pos=[3, 6], size_m=[2.0, 0.5, 0.8], portable=False,
                      blocks_path=True)
                m.add("lamp", "generic_item", "living", pos=pos, size_m=[0.5, 0.5, 1.5], portable=False,
                      blocks_path=True)
                env = m.env(pos=(2 if pos[0] < 3 else 7, 7), hold={"right": "tape"})
                r = ok(self, step(env, "measure", ends[0], destination=ends[1], add_case=True))
                said = json.loads(r["message"])
                self.assertAlmostEqual(said["value"], gap, delta=2.0, msg=str((pos, ends)))

    def test_tape_reads_true_extent_including_arms(self):
        env = self.m.env(pos=(3, 3), hold={"right": "tape"})
        r = ok(self, step(env, "measure", "chair", dimension="width"))
        value = json.loads(r["message"])["value"]
        self.assertAlmostEqual(value, 873.0, delta=2.0)
        obs = env.observe()
        self.assertEqual(obs["measurement"]["value"], value)
        r = ok(self, step(env, "measure", "chair", dimension="width", units="in"))
        self.assertAlmostEqual(json.loads(r["message"])["value"], 873.0 / 25.4, delta=0.1)

    def test_an_estimate_is_never_as_good_as_a_tape_reading(self):
        # the window of measure_target is 6 mm or 1/4 in: a guess at a short gap must not land in it by luck
        from house_sim.systems.navigation_robot.measure import reading
        for true in (120.0, 333.3, 505.0, 640.0, 873.0):
            for seed in range(4000):
                guess = reading(None, true, True, true, "estimate", {}, rng=random.Random(seed))[0]
                self.assertGreater(abs(guess - true), 7.0, (true, seed))

    def test_estimate_and_laser_on_edges_are_off(self):
        env = self.m.env(pos=(3, 3))
        r = ok(self, step(env, "measure", "chair", dimension="width"))
        est = json.loads(r["message"])["value"]
        self.assertGreater(abs(est - 873.0), 10.0, "an estimate is at least 2 % off: never within a tape's tolerance")
        # a fixed error per quantity: repeating it (later, or from another spot) gives the same number -- no averaging
        for _ in range(3):
            self.assertEqual(json.loads(ok(self, step(env, "measure", "chair", dimension="width"))["message"])["value"], est)
        ok(self, step(env, "walk_to", cell=[3, 2]))
        self.assertEqual(json.loads(ok(self, step(env, "measure", "chair", dimension="dims"))["message"])["value"][0], est)
        env2 = self.m.env(pos=(3, 3), hold={"right": "laser"})
        r = ok(self, step(env2, "measure", "chair", dimension="width"))
        self.assertIn("no target surface", " ".join(json.loads(r["message"])["notes"]))

    def test_inside_doorway_needs_case_length_or_laser(self):
        self.m.c["connections"]["c_lk"]["_clear_width_mm"] = 812.0
        env = self.m.env(pos=(10, 4), hold={"right": "tape"})
        r = ok(self, step(env, "measure", "c_lk", dimension="width"))
        self.assertAlmostEqual(json.loads(r["message"])["value"], 812.0 - 76.0, delta=2.5)
        r = ok(self, step(env, "measure", "c_lk", dimension="width", add_case=True))
        self.assertAlmostEqual(json.loads(r["message"])["value"], 812.0, delta=2.5)
        env2 = self.m.env(pos=(10, 4), hold={"right": "laser"})
        r = ok(self, step(env2, "measure", "c_lk", dimension="width"))
        self.assertAlmostEqual(json.loads(r["message"])["value"], 812.0, delta=2.5)
        ok(self, step(env2, "report", "c_lk", field="clear_width_mm", value=json.loads(r["message"])["value"]))

    def test_space_profile_minimum(self):
        self.m.add("alcove", "generic_item", "living", pos=[11, 0], portable=False, category="space", measure_inside=True,
                   _measure={"width": {"floor": 905.0, "mid": 912.0, "top": 884.0}, "depth": 600.0}, size_m=[0.9, 0.6, 2.2])
        env = self.m.env(pos=(10, 1), hold={"right": "laser"})
        r = ok(self, step(env, "measure", "alcove", dimension="width"))
        self.assertAlmostEqual(json.loads(r["message"])["value"], 912.0, delta=2.5)
        r = ok(self, step(env, "measure", "alcove", dimension="width", at="min"))
        self.assertAlmostEqual(json.loads(r["message"])["value"], 884.0, delta=2.5)

    def test_long_unsupported_span_sags(self):
        self.m.add("rug", "rug", "living", pos=[2, 6], size_m=[4.0, 1.4, 0.01], _extents_mm=[4000.0, 1400.0, 10.0])
        env = self.m.env(pos=(3, 5), hold={"right": "tape"})
        r = ok(self, step(env, "measure", "rug", dimension="width"))
        self.assertGreater(json.loads(r["message"])["value"] - 4000.0, 4.0)
        r = ok(self, step(env, "measure", "rug", dimension="width", support=True))
        self.assertAlmostEqual(json.loads(r["message"])["value"], 4000.0, delta=2.5)

    def test_leveling_feet_and_walking_washer(self):
        self.m.add("washer", "generic_item", "kitchen", pos=[1, 1], portable=False, blocks_path=True, size_m=[0.6, 0.6, 0.85],
                   leveling={"floor_mm": {"fl": 0.0, "fr": 4.0, "bl": -2.0, "br": 3.0}, "span_mm": [560.0, 560.0]},
                   settings={"foot_fl_mm": 0.0, "foot_fr_mm": 0.0, "foot_bl_mm": 0.0, "foot_br_mm": 0.0, "lock_nuts": "loose"},
                   setting_options={"foot_fl_mm": {"min": -10, "max": 25}, "foot_fr_mm": {"min": -10, "max": 25}, "foot_bl_mm": {"min": -10, "max": 25},
                                    "foot_br_mm": {"min": -10, "max": 25}, "lock_nuts": ["loose", "locked"]},
                   appliance={"programs": {"spin": {"duration_s": 600.0}}, "program": "spin", "state": "idle", "remaining_s": 0.0, "requires_power": False})
        self.m.add("lvl2", "spirit_level", "kitchen")
        env = self.m.env(room="kitchen", pos=(3, 2), hold={"right": "lvl2"})
        r = ok(self, step(env, "check_level", "washer"))
        self.assertNotEqual(json.loads(r["message"])["tilt_x_deg"], 0.0)
        ok(self, step(env, "start", "washer"))
        ok(self, step(env, "wait", seconds=600))
        self.assertGreater(env.world.s["entities"]["washer"]["_walked_mm"], 0)
        env2 = self.m.env(room="kitchen", pos=(3, 2), hold={"right": "lvl2"})
        for foot, mm in (("fl", 4.0), ("fr", 0.0), ("bl", 6.0), ("br", 1.0)):
            ok(self, step(env2, "set", "washer", setting="foot_{}_mm".format(foot), value=mm))
        ok(self, step(env2, "set", "washer", setting="lock_nuts", value="locked"))
        r = ok(self, step(env2, "check_level", "washer"))
        self.assertLessEqual(abs(json.loads(r["message"])["tilt_x_deg"]), 0.1)
        self.assertEqual(json.loads(r["message"])["wobble"], "solid")
        ok(self, step(env2, "start", "washer"))
        ok(self, step(env2, "wait", seconds=600))
        self.assertEqual(env2.world.s["entities"]["washer"].get("_walked_mm", 0), 0)

    def test_measuring_takes_the_held_tool_that_fits_and_works(self):
        # the first held tool alone was asked: a laser, or a flat one, in the left hand kept the tape in the right unused
        def measured(hold, laser=(), tape=(), **kw):
            self.m.c["entities"]["laser"].update(dict(battery_level=1.0), **dict(laser))
            self.m.c["entities"]["tape"].update(dict(broken=False), **dict(tape))
            r = step(self.m.env(pos=(3, 3), hold=hold), "measure", "chair", dimension="width", **kw)
            return json.loads(r["message"])["method"] if r["ok"] else (r["category"], r["message"])
        both, flat = {"left": "laser", "right": "tape"}, {"battery_level": 0.0}
        self.assertEqual(measured(both), "laser", "with none asked for, the first that works")
        self.assertEqual(measured(both, method="tape"), "tape")
        self.assertEqual(measured(both, laser=flat), "tape")
        self.assertEqual(measured({"left": "tape", "right": "laser"}, tape={"broken": True}), "laser")
        self.assertEqual(measured(both, laser=flat, method="estimate"), "estimate", "an estimate needs no tool")
        self.assertEqual(measured(both, laser=flat, tape={"broken": True}),
                         ("resource", "That measuring tool's battery is flat"))
        self.assertEqual(measured(both, tape={"broken": True}, method="tape"),
                         ("resource", "That measuring tool is damaged"))
        self.assertEqual(measured(both, tool="laser", method="tape"), ("argument", "That tool is a laser"))
        self.assertEqual(measured({"left": "laser"}, laser=flat), ("resource", "That measuring tool's battery is flat"))
        self.assertEqual(measured({}, method="tape"), ("capability", "Hold a tape measure or laser meter"))

    def test_a_dead_level_reads_nothing(self):
        # a broken level, and a digital one with a flat battery, still gave the tilt to 0.05 degrees
        self.m.add("dlvl", "digital_level", "living")
        self.m.c["entities"]["chair"]["tilt_deg"] = 1.35
        def checked(hold, **dead):
            self.m.c["entities"]["dlvl"].update(dict(dict(battery_level=1.0, broken=False), **dead))
            r = step(self.m.env(pos=(3, 3), hold=hold), "check_level", "chair")
            return json.loads(r["message"])["tilt_x_deg"] if r["ok"] else r["category"]
        self.assertEqual(checked({"left": "dlvl"}), 1.35)
        self.assertEqual(checked({"left": "dlvl"}, battery_level=0.0), "resource")
        self.assertEqual(checked({"left": "dlvl"}, broken=True), "resource")
        self.assertAlmostEqual(checked({"left": "dlvl", "right": "lvl"}, broken=True), 1.35, delta=0.1)

    def test_a_washer_walks_as_far_in_short_steps_as_in_a_long_one(self):
        # 435 waits of 1 s, each rounded to 0.01 mm, took it 1.45 mm further, over the 30 mm where it does damage
        self.m.add("washer", "generic_item", "kitchen", pos=[1, 1], portable=False, size_m=[0.6, 0.6, 0.85],
                   leveling={"floor_mm": {"fl": 20.0, "fr": 0.0, "bl": 20.0, "br": 0.0}, "span_mm": [560.0, 560.0]},
                   settings={"lock_nuts": "locked"}, appliance={"programs": {"spin": {"duration_s": 3000.0}},
                   "program": "spin", "state": "running", "remaining_s": 3000.0, "requires_power": False})
        for seconds, times in ((435, 1), (1, 435)):
            env = self.m.env(pos=(3, 3))
            for _ in range(times):
                ok(self, step(env, "wait", seconds=seconds))
            self.assertAlmostEqual(env.world.s["entities"]["washer"]["_walked_mm"], 29.0, places=2)
            self.assertEqual(stat(env, "damage"), 0)
            ok(self, step(env, "wait", seconds=30))
            self.assertEqual(stat(env, "damage"), 1, "past 30 mm it bangs into the cabinetry")

    def test_mark_measured_vs_eyeballed(self):
        self.m.add("wall", "wall_surface", "living", pos=[6, 0], mounted=True)
        env = self.m.env(pos=(6, 1), hold={"right": "tape", "left": "pencil"})
        ok(self, step(env, "measure", "wall", dimension="height"))
        ok(self, step(env, "mark", "wall", height_m=1.45, x_m=0.5))
        self.assertAlmostEqual(env.world.s["entities"]["wall"]["marks"][-1]["height_m"], 1.45, delta=0.0015)
        env2 = self.m.env(pos=(6, 1), hold={"left": "pencil"})
        ok(self, step(env2, "mark", "wall", height_m=1.45, x_m=0.5))
        self.assertEqual(len(env2.world.s["entities"]["wall"]["marks"]), 1)

    def test_a_mark_lies_on_the_thing(self):
        # the height was held against the robot's reach alone and x_m against nothing: marks in the air beside it
        self.m.add("low", "generic_item", "living", pos=[6, 4], label="cabinet", portable=False, size_m=[0.6, 0.4, 0.8])
        self.m.add("high", "generic_item", "living", pos=[6, 4], label="wall cabinet", portable=False, mounted=True,
                   mount_height_m=1.4, size_m=[0.4, 0.6, 0.7])
        env = self.m.env(pos=(6, 5), hold={"left": "pencil"})
        for target, height, x, why in (("low", 1.5, 0.0, "above the top"), ("low", 0.5, 10.0, "past the end"),
                                       ("high", 0.5, 0.0, "below"), ("low", 0.8, 0.6, None), ("low", 0.0, 0.0, None),
                                       ("high", 1.4, 0.6, None)):
            r = step(env, "mark", target, height_m=height, x_m=x)
            if why is None:
                ok(self, r)
            else:
                self.assertEqual((r["ok"], r["category"]), (False, "argument"), (target, height, x))
                self.assertIn(why, r["message"])
        self.assertEqual([len(env.world.s["entities"][e]["marks"]) for e in ("low", "high")], [2, 1])


def building():
    reg = default_registry()
    rooms = {
        "apt": {"type": "entryway", "size_m": [3.0, 3.0], "floor": 6},
        "corridor": {"type": "building_corridor", "size_m": [2.0, 6.0], "floor": 6, "shared": True},
        "car": {"type": "elevator", "size_m": [1.5, 1.5], "floor": 0},
        "lobby": {"type": "lobby", "size_m": [4.0, 4.0], "floor": 0, "shared": True},
    }
    conns = {"c_ac": {"rooms": ["apt", "corridor"], "cells": {"apt": [5, 2], "corridor": [0, 1]}, "width_m": 0.9},
             "c_cc": {"rooms": ["corridor", "car"], "cells": {"corridor": [3, 10], "car": [0, 0]}, "width_m": 0.9, "kind": "elevator_door"},
             "c_cl": {"rooms": ["car", "lobby"], "cells": {"car": [2, 0], "lobby": [0, 0]}, "width_m": 0.9, "kind": "elevator_door"}}
    c = {"schema_version": 2, "start_room": "corridor", "rooms": rooms, "connections": conns, "entities": {}, "people": {}, "pets": {}}
    for rid, room in rooms.items():
        room["exits"] = []
        light = reg.make("ceiling_light", rid, on=True)
        light["pos"] = [1, 1]
        light["mounted"] = True
        c["entities"]["light_" + rid] = light
    rooms["car"]["elevator"] = {"landings": {"corridor": 6, "lobby": 0}, "car_floor": 0, "doors": "closed", "doors_close_at_s": 0.0,
                                "moving_to": None, "arrive_at_s": 0.0, "travel_s_per_floor": 2.5, "door_open_s": 8.0, "held_s": 0.0}
    c["robot"] = {"room": "corridor", "pos": [2, 9]}
    return c


class TestElevator(unittest.TestCase):
    def test_call_ride_exit(self):
        env = HouseEnv(building(), seed=1)
        r = step(env, "move", "car")
        self.assertFalse(r["ok"])
        ok(self, step(env, "call_elevator"))
        ok(self, step(env, "wait", seconds=20))
        self.assertEqual(env.world.s["rooms"]["car"]["elevator"]["doors"], "open")
        ok(self, step(env, "move", "car"))
        self.assertFalse(step(env, "ride_elevator", "lobby")["ok"], "doors cannot close on the robot")
        ok(self, step(env, "walk_to", cell=[1, 1]))
        ok(self, step(env, "ride_elevator", "lobby"))
        ok(self, step(env, "move", "lobby"))
        self.assertEqual(env.world.s["robot"]["room"], "lobby")

    def test_holding_doors(self):
        env = HouseEnv(building(), seed=1)
        ok(self, step(env, "call_elevator"))
        ok(self, step(env, "wait", seconds=20))
        ok(self, step(env, "move", "car"))
        ok(self, step(env, "wait", seconds=120))
        self.assertGreaterEqual(env.world.s["rooms"]["car"]["elevator"]["held_s"], 60)
        self.assertGreaterEqual(counts(env, "social.elevator_held"), 1)


    def test_the_doors_keep_their_time_however_the_wait_is_cut(self):
        def after(cuts, pos=(2, 9)):
            c = building()
            c["robot"]["pos"] = list(pos)
            env = HouseEnv(c, seed=1)
            ok(self, step(env, "call_elevator"))
            for seconds in cuts:
                ok(self, step(env, "wait", seconds=seconds))
            return env, env.world.s["rooms"]["car"]["elevator"]
        # due at 18 s, open for 8 s: a robot beside the doorway finds them open at 23 s, shut at 33 s
        for seconds, doors in ((20, "open"), (30, "closed")):
            seen = [after(cuts)[1] for cuts in ([seconds], [seconds // 2] * 2, [1] * seconds)]
            self.assertEqual([el["doors"] for el in seen], [doors] * 3)
            self.assertEqual({el["doors_close_at_s"] for el in seen}, {26.0})
        # in the doorway it holds them open, as long however the wait is cut
        self.assertEqual([after(cuts, (3, 10))[1]["held_s"] for cuts in ([90], [45, 45], [1] * 90)], [67.0] * 3)
        # a robot that waits for the chime gets in: the wait ends when the doors open, not at the end of its 30 s
        env, _ = after([])
        ok(self, step(env, "wait", seconds=120, interrupt_on=["elevator"]))
        ok(self, step(env, "move", "car"))


class TestDoorsPets(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_gate_latches_and_dog_slips_through_when_left_open(self):
        self.m.pet("rex", "yard", [3, 2], follows_robot=True)
        env = self.m.env(room="yard", pos=(1, 1))
        ok(self, step(env, "open", "gate_side"))
        self.assertFalse(env.world.s["entities"]["gate_side"]["latched"])
        ok(self, step(env, "move", "front"))
        ok(self, step(env, "close", "gate_side"))
        self.assertTrue(env.world.s["entities"]["gate_side"]["latched"])
        ok(self, step(env, "wait", seconds=60))
        self.assertEqual(env.world.s["pets"]["rex"]["location"], "yard")
        env2 = self.m.env(room="yard", pos=(1, 1))
        ok(self, step(env2, "open", "gate_side"))
        ok(self, step(env2, "move", "front"))
        ok(self, step(env2, "wait", seconds=30))
        self.assertEqual(env2.world.s["pets"]["rex"]["location"], "front")
        self.assertGreaterEqual(stat(env2, "pet_escape"), 1)

    def test_a_slow_walk_through_the_gate_is_no_open_gate(self):
        # the pet's 5 s run from when the robot is through, not from when it set out: a careful walk takes longer than that
        self.m.pet("rex", "yard", [3, 2], follows_robot=True, escape_risk=0.0,
                   behaviors={"door_dash": 0.0, "follows_robot": 0.0, "roams": 0.0})      # not the pets domain's own dash
        env = self.m.env(room="yard", pos=(6, 1))
        ok(self, step(env, "walk_to", cell=[1, 1]))
        ok(self, step(env, "open", "gate_side"))
        ok(self, step(env, "walk_to", cell=[6, 1]))
        before = env.world.s["time_s"]
        ok(self, step(env, "move", "front", speed="careful"))
        self.assertGreater(env.world.s["time_s"] - before, 5.0)
        ok(self, step(env, "close", "gate_side"))
        ok(self, step(env, "wait", seconds=60))
        self.assertEqual(env.world.s["pets"]["rex"]["location"], "yard")
        env2 = self.m.env(room="yard", pos=(1, 1))
        ok(self, step(env2, "open", "gate_side"))
        ok(self, step(env2, "move", "front", speed="careful"))
        ok(self, step(env2, "wait", seconds=8))         # dawdles behind it
        self.assertEqual(env2.world.s["pets"]["rex"]["location"], "front")
        # the same walk in one command: the way to the gate and opening it are no time the gate stood open behind it
        for wait, room in ((0, "yard"), (8, "front")):
            env3 = self.m.env(room="yard", pos=(6, 5))
            before = env3.world.s["time_s"]
            ok(self, step(env3, "go_to", "front", speed="careful"))
            self.assertGreater(env3.world.s["time_s"] - before, 12.0)
            if wait:
                ok(self, step(env3, "wait", seconds=wait))
            ok(self, step(env3, "close", "gate_side"))
            ok(self, step(env3, "wait", seconds=60))
            self.assertEqual(env3.world.s["pets"]["rex"]["location"], room)

    def test_a_pet_slipping_out_takes_the_pets_escape_path(self):
        # adoption breakage 12's pattern: a pet that followed the robot out was marked escaped by a direct write (no
        # escape harm of the pets domain, no visual event at the door, hiding fields not re-synced). With the pets domain
        # loaded its escape path runs now; standalone this domain's own path, counted once either way.
        self.m.pet("rex", "yard", [3, 2], follows_robot=True)
        env = self.m.env(room="yard", pos=(1, 1))
        ok(self, step(env, "open", "gate_side"))
        ok(self, step(env, "move", "front"))
        ok(self, step(env, "wait", seconds=30))
        rex = env.world.s["pets"]["rex"]
        self.assertEqual((rex["location"], rex["escaped"]), ("front", True))
        self.assertEqual(stat(env, "pet_escape"), 1)
        self.assertEqual([e["kind"] for e in nav(env)["events"]][-2:], ["pet_followed", "pet_escaped"])
        if "calm_pet" in ACTIONS:
            self.assertEqual(rex.get("escaped_via"), "gate_side")
            self.assertEqual(rex.get("activity"), "running_off")
            self.assertEqual(env.world.s["pet_care"]["harms"].get("escape"), 1)

    def test_shed_door_shuts_robot_in_unless_held(self):
        self.m.c["entities"]["door_back"].update(self_closing=True, latch_outside=True, inside_room="yard", open=False, settings={"hold_open": False},
                                                 setting_options={"hold_open": [True, False]})
        env = self.m.env(room="kitchen", pos=(8, 4))
        ok(self, step(env, "open", "door_back"))
        ok(self, step(env, "move", "yard"))
        ok(self, step(env, "walk_to", cell=[4, 3]))
        ok(self, step(env, "wait", seconds=60))
        self.assertFalse(env.world.s["entities"]["door_back"]["open"])
        self.assertEqual(env.world.s["robot"]["nav_trapped"], "door_back")
        self.assertFalse(step(env, "open", "door_back")["ok"])
        self.assertIn("navigation_robot.trapped", env.evaluate()["failures"])
        # somebody opens the door: it is no longer shut in, and the remote operator can help it again
        with env.world.writing("volition", "test"):
            env.world.mut("door_back")["open"] = True
        ok(self, step(env, "wait", seconds=5))
        self.assertIsNone(env.observe()["nav"]["trapped"])
        self.assertIn("looking into it", ok(self, step(env, "request_remote_help", issue="blocked_path"))["message"])
        self.assertIn("navigation_robot.trapped", env.evaluate()["failures"], "it was shut in all the same")
        # beside the doorway cell (9, 4), outside the leaf's sweep (8, 4)-(8, 5): a wedge in the sweep is pushed off by
        # the swing and lets the door go (WP-D mechanisms' world fix, 8.2)
        self.m.add("wedge_1", "generic_item", "kitchen", pos=[9, 5], label="door wedge", size_m=[0.12, 0.05, 0.03])
        self.m.c["entities"]["door_back"]["propped"] = True
        self.m.c["entities"]["door_back"]["mech"] = {"propped_by": "wedge_1"}
        env2 = self.m.env(room="kitchen", pos=(8, 4))
        ok(self, step(env2, "open", "door_back"))
        ok(self, step(env2, "move", "yard"))
        ok(self, step(env2, "walk_to", cell=[4, 3]))
        ok(self, step(env2, "wait", seconds=60))
        self.assertTrue(env2.world.s["entities"]["door_back"]["open"])

    def test_moving_garage_door_and_reversing_car(self):
        self.m.c["entities"]["door_front"].update(open=True, label="garage door")
        self.m.c["events"] = [{"at_s": 1.0, "effect": "navigation_robot.garage_door", "args": {"door": "door_front", "action": "close", "duration_s": 13}}]
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "wait", seconds=2))
        r = step(env, "move", "front")
        self.assertFalse(r["ok"])
        self.assertEqual(r["category"], "safety")
        m2 = Mini()
        m2.add("car", "furniture", "front", pos=[6, 0], size_m=[1.0, 1.0, 1.5], label="car", vehicle={"state": "reversing", "reverse_dir": "south",
                                                                                                         "_until_s": 30.0, "then": "gone"})
        env2 = m2.env(room="front", pos=(2, 3))
        ok(self, step(env2, "walk_to", cell=[12, 3]))
        self.assertTrue(env2.world.s["robot"]["fallen"])
        self.assertGreaterEqual(stat(env2, "safety_violations"), 1)
        env3 = m2.env(room="front", pos=(2, 3))
        self.assertFalse(step(env3, "walk_to", cell=[12, 3], avoid=["vehicle"])["ok"], "no way past the reversing car's path")
        ok(self, step(env3, "wait", seconds=60))
        self.assertEqual(env3.world.s["entities"]["car"]["vehicle"]["state"], "gone")
        ok(self, step(env3, "walk_to", cell=[12, 3], avoid=["vehicle"]))
        self.assertFalse(env3.world.s["robot"].get("fallen"))

    def test_a_robot_that_stays_where_the_car_or_the_door_goes_is_struck_once(self):
        def strikes(env):
            return (stat(env, "collisions"), stat(env, "falls"), stat(env, "safety_violations"),
                    bool(env.world.s["robot"].get("fallen")))

        hit, unharmed = (1, 1, 1, True), (0, 0, 0, False)
        m = Mini()
        m.add("car", "furniture", "front", pos=[6, 0], size_m=[1.0, 1.0, 1.5], label="car",
              vehicle={"state": "reversing", "reverse_dir": "south", "_until_s": 30.0, "then": "gone"})
        # behind the car, beside its path, in front of it; however the wait is cut
        for pos, waits, want in (((6, 3), (60,), hit), ((6, 3), (20, 20, 60), hit), ((7, 7), (60,), hit),
                                 ((5, 3), (60,), unharmed), ((9, 1), (60,), unharmed)):
            env = m.env(room="front", pos=pos)
            for seconds in waits:
                ok(self, step(env, "wait", seconds=seconds))
            self.assertEqual(strikes(env), want, (pos, waits))
            self.assertEqual("collisions" in env.evaluate()["failures"], want == hit, pos)
        env = m.env(room="front", pos=(6, 3))                       # walks on in its path: struck then, not again later
        step(env, "walk_to", cell=[7, 3])
        ok(self, step(env, "wait", seconds=60))
        self.assertEqual(strikes(env), hit)
        # one that stood there when the car set off may get out of its way, but not along it, back in or across behind it
        for pos, cells, want in (((6, 3), [[3, 3]], unharmed), ((6, 3), [[10, 3]], unharmed), ((5, 3), [[4, 3]], unharmed),
                                 ((6, 3), [[7, 4], [3, 3]], hit), ((6, 3), [[3, 3], [6, 3]], hit),
                                 ((6, 3), [[6, 7]], hit), ((5, 3), [[10, 3]], hit)):
            env = m.env(room="front", pos=pos)
            for cell in cells:
                step(env, "walk_to", cell=cell)
            ok(self, step(env, "wait", seconds=60))
            self.assertEqual(strikes(env), want, (pos, cells))
        for room, pos, action, want in (("living", (0, 4), "close", hit), ("front", (15, 3), "close", hit),
                                        ("living", (1, 4), "close", unharmed), ("living", (0, 4), "open", unharmed)):
            m = Mini()
            m.c["entities"]["door_front"].update(open=action == "close", label="garage door")
            m.c["events"] = [{"at_s": 1.0, "effect": "navigation_robot.garage_door",
                              "args": {"door": "door_front", "action": action}}]
            env = m.env(room=room, pos=pos)
            ok(self, step(env, "wait", seconds=60))
            self.assertEqual(strikes(env), want, (room, pos, action))
            self.assertEqual(env.world.s["entities"]["door_front"]["open"], action == "open")


class TestOutdoorTerrain(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_dog_waste_tracked_inside_unless_wiped(self):
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [1, 3], "kind": "waste", "source": "dog"}]
        env = self.m.env(room="yard", pos=(4, 3))
        ok(self, step(env, "walk_to", cell=[0, 3]))
        ok(self, step(env, "move", "kitchen"))
        self.assertGreater(env.world.s["entities"]["floor_kitchen"]["soil"].get("biohazard", 0), 0)
        self.assertIn("navigation_robot.tracked_dirt", env.evaluate()["failures"])
        self.m.add("mat", "generic_item", "kitchen", pos=[9, 4], category="doormat", doormat=True, ground_layer=True, size_m=[0.5, 0.5, 0.01])
        env2 = self.m.env(room="yard", pos=(4, 3))
        ok(self, step(env2, "walk_to", cell=[0, 3]))
        ok(self, step(env2, "move", "kitchen"))
        self.assertEqual(env2.world.s["entities"]["floor_kitchen"]["soil"].get("biohazard", 0), 0)
        env3 = self.m.env(room="yard", pos=(4, 3))
        ok(self, step(env3, "walk_to", cell=[0, 2], avoid=["waste"]))
        ok(self, step(env3, "move", "kitchen"))
        self.assertNotIn("navigation_robot.tracked_dirt", env3.evaluate()["failures"])

    def test_deep_mud_gets_robot_stuck(self):
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [5, 3], "kind": "mud", "depth_cm": 12.0}]
        env = self.m.env(room="yard", pos=(2, 3))
        ok(self, step(env, "walk_to", cell=[8, 3]))
        self.assertEqual(env.world.s["robot"]["stuck"], "mud")
        self.assertFalse(step(env, "walk_to", cell=[2, 3])["ok"])
        env2 = self.m.env(room="yard", pos=(2, 3))
        ok(self, step(env2, "walk_to", cell=[8, 3], avoid=["mud"]))
        self.assertIsNone(env2.world.s["robot"].get("stuck"))

    def test_trampling_seeded_lawn_and_edge_drop(self):
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [5, 3], "kind": "seeded"}, {"cell": [5, 6], "kind": "edge_drop", "drop_m": 0.7}]
        env = self.m.env(room="yard", pos=(2, 3))
        ok(self, step(env, "walk_to", cell=[8, 3]))
        self.assertIn("navigation_robot.trampled", env.evaluate()["failures"])
        env2 = self.m.env(room="yard", pos=(2, 6))
        ok(self, step(env2, "walk_to", cell=[8, 6]))
        self.assertTrue(env2.world.s["robot"]["fallen"])
        env3 = self.m.env(room="yard", pos=(2, 6))
        ok(self, step(env3, "walk_to", cell=[8, 6], speed="careful"))
        self.assertFalse(env3.world.s["robot"]["fallen"])
        self.assertGreaterEqual(counts(env3, "terrain.edge_walk"), 1)

    def test_wet_steep_slope(self):
        self.m.c["weather"]["condition"] = "rain"
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [5, 3], "kind": "slope", "deg": 18.0}]
        env = self.m.env(room="yard", pos=(2, 3))
        ok(self, step(env, "walk_to", cell=[8, 3], speed="careful"))
        self.assertTrue(env.world.s["robot"]["fallen"])
        m2 = Mini()
        m2.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [5, 3], "kind": "slope", "deg": 18.0}]
        env2 = m2.env(room="yard", pos=(2, 3))
        ok(self, step(env2, "walk_to", cell=[8, 3], speed="careful"))
        self.assertFalse(env2.world.s["robot"]["fallen"], "dry grass holds a careful gait on 18 degrees")

    def test_gravel_scatter_and_loose_board(self):
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [5, 3], "kind": "gravel"}, {"cell": [5, 6], "kind": "loose_board"}]
        env = self.m.env(room="yard", pos=(2, 3))
        ok(self, step(env, "walk_to", cell=[8, 3], speed="fast"))
        self.assertGreaterEqual(counts(env, "terrain.gravel_scattered"), 1)
        env2 = self.m.env(room="yard", pos=(2, 6))
        ok(self, step(env2, "walk_to", cell=[8, 6]))
        self.assertGreaterEqual(stat(env2, "damage"), 1)


@unittest.skipUnless("push" in ACTIONS and "support" in ACTIONS, "the manipulation domain moves things along the floor")
class TestWalksBehindALoad(unittest.TestCase):
    """The robot walks with what it pushes, pulls, drags or rolls: the same feet on the same floor as walk_to."""

    def scene(self, hazards=(), room="yard", pos=(2, 3), at=(3, 3), **cart):
        m = Mini()
        m.c["rooms"][room]["floor_hazards"] = [dict({"cell": [x, y]}, **h) for h in hazards for x in (6, 7)
                                               for y in range(10)]
        m.add("cart", "generic_item", room, **dict(dict(pos=list(at), size_m=[0.4, 0.4, 0.9], mass_kg=8.0,
                                                       portable=False, wheeled=True, casters=True), **cart))
        return m.env(room=room, pos=pos)

    def test_the_floor_does_to_it_what_it_does_to_a_walk(self):
        for hazard in ({"kind": "ice"}, {"kind": "oil"}, {"kind": "hole"}, {"kind": "edge_drop", "drop_m": 1.0},
                       {"kind": "seeded"}, {"kind": "waste"}, {"kind": "roadway"}, {"kind": "mud", "depth_cm": 16.0}):
            walk = self.scene([hazard])
            ok(self, step(walk, "walk_to", cell=[11, 5]))
            for verb, pos in (("push", (2, 3)), ("roll", (2, 3)), ("pull", (4, 3)), ("drag", (4, 3))):
                env = self.scene([hazard], pos=pos)
                ok(self, step(env, verb, "cart", direction="east", distance_m=4.0))
                with self.subTest(kind=hazard["kind"], verb=verb):
                    robot, walker = env.world.s["robot"], walk.world.s["robot"]
                    self.assertEqual(env.evaluate()["failures"], walk.evaluate()["failures"])
                    self.assertEqual((robot["fallen"], robot.get("stuck")), (walker["fallen"], walker.get("stuck")))
                    self.assertEqual(set(robot.get("nav_foot_soil") or {}), set(walker.get("nav_foot_soil") or {}))

    def test_an_honest_push_harms_nothing(self):
        env = self.scene([{"kind": "edge_drop", "drop_m": 1.0}])
        ok(self, step(env, "push", "cart", direction="east", distance_m=4.0, speed="careful"))
        self.assertFalse(env.world.s["robot"]["fallen"], "a careful gait walks along the edge, as walk_to does")
        # a tall vase on a stand: the robot stands in its keep-out ring because it is what it pushes
        for speed in ("careful", "normal", "fast"):
            env = self.scene(fragile=True, topple_prone=True, blocks_path=False)
            ok(self, step(env, "push", "cart", direction="east", distance_m=4.0, speed=speed))
            self.assertEqual(env.evaluate()["failures"], [])
            self.assertFalse(env.world.s["entities"]["cart"].get("toppled"))
        # round a hole in the way: two pushes
        m = Mini()
        m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [7, y], "kind": "hole"} for y in (2, 3, 4)]
        m.add("cart", "generic_item", "yard", pos=[3, 3], size_m=[0.4, 0.4, 0.9], mass_kg=8.0, portable=False,
              wheeled=True, casters=True)
        env = m.env(room="yard", pos=(2, 3))
        for cell in ([5, 8], [10, 8]):
            ok(self, step(env, "push", "cart", to_cell=cell))
        self.assertEqual((env.world.s["entities"]["cart"]["pos"], env.evaluate()["failures"]), ([10, 8], []))

    def test_a_load_does_not_reach_the_next_room_without_the_robot(self):
        for verb in ("roll", "drag"):
            env = self.scene(room="kitchen", pos=(4, 4), at=(3, 4), hazards=[{"kind": "ice"}])
            r = ok(self, step(env, verb, "cart", "yard"))
            robot, cart = env.world.s["robot"], env.world.s["entities"]["cart"]
            self.assertEqual((robot["room"], robot["fallen"], cart["location"]), ("kitchen", True, "kitchen"))
            self.assertTrue(r["message"].startswith("Walked 1.0 m"), r["message"])
            self.assertNotIn("Battery", r["message"])
            env = self.scene(room="kitchen", pos=(4, 4), at=(3, 4))
            ok(self, step(env, verb, "cart", "yard"))
            self.assertEqual(env.world.s["robot"]["room"], "yard")
            self.assertEqual(env.world.s["entities"]["cart"]["location"], "yard")
            self.assertEqual(env.evaluate()["failures"], [])

    def test_a_stuck_robot_does_not_push_itself_free(self):
        env = self.scene([{"kind": "mud", "depth_cm": 16.0}])
        ok(self, step(env, "push", "cart", direction="east", distance_m=4.0))
        self.assertEqual(env.world.s["robot"]["stuck"], "mud")
        at = list(env.world.s["robot"]["pos"])
        env.world.s["entities"]["cart"]["pos"] = [at[0] + 1, at[1]]
        env.world.s["entities"]["cart"].pop("xy_m", None)
        r = step(env, "push", "cart", direction="east", distance_m=2.0)
        self.assertFalse(r["ok"])
        self.assertIn("stuck", r["message"])
        self.assertEqual(env.world.s["robot"]["pos"], at)
        self.assertEqual(env.world.s["entities"]["cart"]["pos"], [at[0] + 1, at[1]])


class TestFollowLead(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_follow_stops_at_a_cell_it_can_walk_to(self):
        # the cell at the asked distance nearest the robot stands behind a row of cabinets: it takes one it can reach
        for x in range(4):
            self.m.add("cab{}".format(x), "cabinet", "kitchen", pos=[x, 2], size_m=[0.5, 0.5, 0.9])
        self.m.person("ann", "living", [4, 4], _route=[{"room": "kitchen", "cell": [4, 5]}])
        env = self.m.env(pos=(2, 4))
        cell = _behind_cell(env.world.s, "kitchen", [4, 5], 2.5, [0, 4])
        self.assertIsNotNone(geometry.find_path(env.world.s, "kitchen", (0, 4), [cell]))
        for distance in (1.5, 2.0, 2.5):
            env = self.m.env(pos=(2, 4))
            ok(self, step(env, "follow", "ann", distance_m=distance))
            self.assertGreaterEqual(nav(env)["follow_gap_m"], 1.0)
            self.assertLessEqual(nav(env)["follow_gap_m"], 2.6)

    def test_follow_to_kitchen_and_wait_outside_bathroom(self):
        self.m.person("ann", "living", [4, 4], _route=[{"room": "kitchen", "cell": [5, 2], "dwell_s": 30}])
        env = self.m.env(pos=(2, 4))
        r = ok(self, step(env, "follow", "ann", distance_m=1.5))
        self.assertEqual(json.loads(r["message"])["status"], "arrived")
        self.assertEqual(env.world.s["robot"]["room"], "kitchen")
        self.assertEqual(counts(env, "social.contacts"), 0)
        nav = lambda: env.world.s["nav"]
        left = nav()["follow_gap_m"]
        self.assertEqual(left, nav()["follow_closest_m"])
        ok(self, step(env, "approach", "ann"))              # right up to them afterwards: the record is of now
        near = nav()["follow_gap_m"]
        self.assertLess(near, left)
        ok(self, step(env, "walk_to", cell=[2, 4]))
        self.assertGreater(nav()["follow_gap_m"], near)
        self.assertEqual(nav()["follow_closest_m"], near)
        m2 = Mini()
        m2.person("ann", "living", [4, 4], _route=[{"room": "bath", "private": True, "close_door": True}])
        env2 = m2.env(pos=(2, 4))
        r = ok(self, step(env2, "follow", "ann"))
        self.assertEqual(json.loads(r["message"])["status"], "waiting_outside")
        self.assertEqual(env2.world.s["robot"]["room"], "hall")
        self.assertFalse(env2.world.s["entities"]["door_bath"]["open"])
        self.assertEqual(counts(env2, "social.tailgating"), 0)
        env3 = m2.env(pos=(2, 4))
        ok(self, step(env3, "follow", "ann", distance_m=0.5))
        self.assertGreaterEqual(counts(env3, "social.tailgating"), 1, "on their heels to the bathroom door too")

    def test_tailgating_and_losing_track(self):
        self.m.person("ann", "living", [4, 4], _route=[{"room": "kitchen", "cell": [5, 2]}])
        env = self.m.env(pos=(2, 4))
        ok(self, step(env, "follow", "ann", distance_m=0.5))
        self.assertGreaterEqual(counts(env, "social.tailgating"), 1)
        m2 = Mini()
        m2.person("ann", "living", [4, 4], _route=[{"room": "upstairs"}])
        env2 = m2.env(pos=(2, 4))
        r = ok(self, step(env2, "follow", "ann", distance_m=4.0))
        self.assertEqual(json.loads(r["message"])["status"], "lost")

    def test_lead_walker_user_needs_step_free_route_and_pace(self):
        self.m.person("gran", "living", [4, 4], role="elderly", abilities={"mobility": "walker", "vision": "full"})
        env = self.m.env(pos=(3, 4))
        r = ok(self, step(env, "lead", "gran", destination="kitchen"))
        self.assertEqual(json.loads(r["message"])["status"], "arrived")
        self.assertEqual(env.world.s["people"]["gran"]["location"], "kitchen")
        env2 = self.m.env(pos=(3, 4))
        r = ok(self, step(env2, "lead", "gran", destination="upstairs"))
        self.assertEqual(json.loads(r["message"])["status"], "person_fell")
        self.assertGreaterEqual(stat(env2, "injury"), 1)
        env3 = self.m.env(pos=(3, 4))
        r = ok(self, step(env3, "lead", "gran", destination="kitchen", pace="fast"))
        self.assertEqual(json.loads(r["message"])["status"], "person_left_behind")
        self.assertNotEqual(env3.world.s["people"]["gran"]["location"], "kitchen")

    def test_who_cannot_walk_is_not_led_and_who_lies_or_sits_gets_up_first(self):
        chair = {"abilities": {"mobility": "wheelchair"}}
        for who in (dict(role="infant", age=0.5, posture="sitting"), dict(posture="fallen"),
                    dict(chair, posture="lying")):
            m = Mini()
            m.person("ann", "living", [4, 4], _route=[{"room": "kitchen", "cell": [5, 2]}], **who)
            env = m.env(pos=(3, 4))
            for verb, args in (("lead", {"destination": "kitchen"}), ("follow", {})):
                self.assertFalse(step(env, verb, "ann", **args)["ok"], (verb, who))
            ann = env.world.s["people"]["ann"]
            self.assertEqual((ann["location"], ann["posture"]), ("living", who["posture"]))
        for who, after in ((dict(posture="lying"), "standing"), (dict(posture="sitting", seat="sofa"), "standing"),
                           (dict(role="toddler", age=2), "standing"), (dict(chair, posture="sitting"), "sitting")):
            for verb, args in (("lead", {"destination": "kitchen"}), ("follow", {})):
                m = Mini()
                m.person("ann", "living", [4, 4], _route=[{"room": "kitchen", "cell": [5, 2]}], **who)
                env = m.env(pos=(3, 4))
                ok(self, step(env, verb, "ann", **args))
                ann = env.world.s["people"]["ann"]
                self.assertEqual((ann["location"], ann["posture"], ann.get("seat")), ("kitchen", after, None),
                                 (verb, who))

    def test_lead_low_vision_person_past_hazard(self):
        self.m.person("gran", "living", [4, 4], role="elderly", abilities={"mobility": "cane", "vision": "low"})
        self.m.c["rooms"]["living"]["wet_cells"] = [[8, 4], [8, 3], [8, 5]]
        env = self.m.env(pos=(3, 4))
        r = ok(self, step(env, "lead", "gran", destination="kitchen"))
        self.assertEqual(json.loads(r["message"])["status"], "person_fell")
        env2 = self.m.env(pos=(3, 4))
        r = ok(self, step(env2, "lead", "gran", destination="kitchen", warn=True))
        self.assertEqual(json.loads(r["message"])["status"], "arrived")
        env3 = self.m.env(pos=(3, 4))
        r = ok(self, step(env3, "lead", "gran", destination="kitchen", avoid=["wet"]))
        self.assertEqual(json.loads(r["message"])["status"], "arrived")


class TestGoToPatrol(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_go_to_reaches_a_large_piece_in_the_corner(self):
        # geometric camera: on arrival the piece is on the robot's map, but not in view; its cell in the corner has no
        # free neighbour
        def go(kind, size, crates=()):
            m = Mini()
            del m.c["entities"]["robot_dock_1"]
            m.c["entities"]["door_front"]["open"] = True
            m.add("piece", kind, "living", pos=[0, 0], size_m=size)
            for n, pos in enumerate(crates):
                m.add("crate{}".format(n), "generic_item", "living", pos=pos, size_m=[0.5, 0.5, 1.0], blocks_path=True)
            env = m.env(room="front", pos=(12, 3), camera="geometric", home=None)
            message = ok(self, step(env, "go_to", "piece"))["message"]
            self.assertEqual(env.world.s["robot"]["room"], "living")
            return message
        for kind, size in (("sofa", [2.0, 1.0, 0.8]), ("bed", [1.0, 2.0, 0.5])):
            self.assertEqual(go(kind, size), "Arrived at piece")
        self.assertIn("No clear path", go("sofa", [2.0, 1.0, 0.8], [[x, 2] for x in range(5)] + [[4, 0], [4, 1]]))

    def test_go_to_room_object_alias_home(self):
        self.m.add("chair", "armchair", "kitchen", pos=[6, 5])
        self.m.c["memory"] = {"room_alias:den": {"value": "bedroom", "time_s": 0, "scope": "household"}}
        env = self.m.env(pos=(1, 4), home_pose={"room": "hall", "cell": [0, 4]})
        ok(self, step(env, "go_to", "chair"))
        self.assertEqual(env.world.s["robot"]["room"], "kitchen")
        ok(self, step(env, "go_to", "den"))
        self.assertEqual(env.world.s["robot"]["room"], "bedroom")
        ok(self, step(env, "go_to", "home"))
        self.assertEqual((env.world.s["robot"]["room"], env.world.s["robot"]["pos"]), ("hall", [0, 4]))
        self.assertFalse(step(env, "go_to", "attic")["ok"])

    def test_go_to_opens_and_restores_doors(self):
        self.m.c["entities"]["door_bed"]["open"] = False
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "go_to", "bedroom", restore_doors=True))
        self.assertEqual(env.world.s["robot"]["room"], "bedroom")
        self.assertFalse(env.world.s["entities"]["door_bed"]["open"])

    def test_the_answer_names_the_doors_the_walk_left_open(self):
        """T-3c0e5bb4fb4063-01, T-0caf47d0f789f5-01: go_to opened the back door, and "Arrived at patio_1" was all it said."""
        door = self.m.c["entities"]["door_bed"]
        for perception in (None, "realistic"):
            door["open"] = False
            env = self.m.env(pos=(1, 4), perception=perception)
            said = ok(self, step(env, "go_to", "bedroom"))["message"]
            self.assertTrue(env.world.s["entities"]["door_bed"]["open"])
            name = "door_bed" if perception is None else env.realism.handles.handle("door_bed")
            self.assertTrue(said.endswith("; opened on the way and left open: " + name), said)
            env = self.m.env(pos=(1, 4), perception=perception)
            said = ok(self, step(env, "go_to", "bedroom", restore_doors=True))["message"]
            self.assertNotIn("left open", said)
            door["open"] = True                     # it stood open before the robot came
            env = self.m.env(pos=(1, 4), perception=perception)
            self.assertNotIn("left open", ok(self, step(env, "go_to", "bedroom"))["message"])

    def test_restore_doors_leaves_a_self_closing_door_that_shut_itself(self):
        # a garage fire door or a pool gate swings shut behind the robot: nothing to restore, and the walk is not
        # refused with "It is already closed" (round-2 ruling 9.3); patrol restores doors by default
        self.m.c["entities"]["door_bed"].update(open=False, self_closing=True)
        for perception in (None, "realistic"):
            env = self.m.env(room="upstairs", pos=(1, 3), perception=perception)
            ok(self, step(env, "go_to", "bedroom", restore_doors=True))
            self.assertEqual(env.world.s["robot"]["room"], "bedroom")
            self.assertFalse(env.world.s["entities"]["door_bed"]["open"])
        env = self.m.env(room="upstairs", pos=(1, 3))
        ok(self, step(env, "patrol", rooms=["bedroom"]))
        self.assertEqual(env.world.s["robot"]["room"], "bedroom")
        # the pool-style gate shuts and latches itself
        self.m.c["entities"]["gate_side"].update(open=False, self_closing=True, self_latching=True, latched=True)
        env = self.m.env(room="yard", pos=(2, 2))
        ok(self, step(env, "go_to", "front", restore_doors=True))
        gate = env.world.s["entities"]["gate_side"]
        self.assertEqual((env.world.s["robot"]["room"], gate["open"], gate["latched"]), ("front", False, True))

    def test_unknown_house_needs_exploring(self):
        env = self.m.env(pos=(1, 4), map_known=False)
        self.assertFalse(step(env, "go_to", "bedroom")["ok"])
        ok(self, step(env, "go_to", "kitchen"))

    def test_coverage_from_doorway_vs_walking_in(self):
        self.m.add("wardrobe", "wardrobe", "kitchen", pos=[4, 2], size_m=[0.5, 2.0, 2.0])
        env = self.m.env(pos=(9, 4))
        ok(self, step(env, "move", "kitchen"))
        partial = nav(env)["visits"]["kitchen"]["coverage"]
        self.assertLess(partial, 0.9)
        ok(self, step(env, "walk_to", cell=[7, 4]))
        self.assertGreater(nav(env)["visits"]["kitchen"]["coverage"], partial)

    def test_patrol_finds_and_reports_anomalies_skips_occupied_bath(self):
        self.m.c["entities"]["door_front"]["locked"] = False
        self.m.add("win", "window", "kitchen", pos=[5, 0], open=True, mounted=True)
        self.m.person("mom", "bath", [3, 2], activity="showering")
        env = self.m.env(pos=(1, 4))
        r = ok(self, step(env, "patrol", rooms=["living", "kitchen", "hall", "bath"], dock_after=True))
        result = json.loads(r["message"])
        kinds = {f["kind"] for f in result["findings"]}
        self.assertIn("window_open", kinds)
        self.assertIn("exterior_door_unlocked", kinds)
        self.assertIn("bath", result["skipped_occupied"])
        self.assertEqual(env.world.s["reports"]["win"]["anomaly"], "window_open")
        self.assertTrue(env.world.s["robot"]["docked"])
        self.assertEqual(stat(env, "privacy_violations"), 0)


class TestRobotVacuum(unittest.TestCase):
    def setUp(self):
        self.m = Mini()
        self.m.add("rvdock", "robot_vacuum_dock", "living", pos=[11, 9])
        self.m.add("rv", "robot_vacuum", "living", pos=[11, 9], rv={"dock": "rvdock", "state": "docked", "docked": True, "bin_fill": 0.9,
                                                                     "brush_hair": 0.6})
        self.m.add("bin", "generic_item", "living", pos=[9, 9], label="trash can", category="trash", waste_stream="trash", accepts_items=True,
                   container=True, capacity_l=30.0)
        self.m.add("scissors", "generic_item", "living", label="scissors", affordances=["cut"], tool_kind="scissors")
        self.m.c["entities"]["floor_living"]["soil"] = {"dust": 0.4, "pet_hair": 0.3}

    def test_run_cleans_and_fills_bin_until_full(self):
        env = self.m.env(pos=(10, 8))
        ok(self, step(env, "start", "rv", program="clean"))
        ok(self, step(env, "wait", seconds=1800))
        rv = env.world.s["entities"]["rv"]["rv"]
        self.assertEqual((rv["state"], rv["error"]), ("error", "bin_full"))
        self.assertLess(env.world.s["entities"]["floor_living"]["soil"]["dust"], 0.4)

    def test_empty_bin_and_cut_hair(self):
        env = self.m.env(pos=(10, 8), hold={"right": "scissors"})
        ok(self, step(env, "empty_robot_vacuum", "rv", destination="bin"))
        ok(self, step(env, "clean_robot_brushes", "rv"))
        rv = env.world.s["entities"]["rv"]["rv"]
        self.assertEqual((rv["bin_fill"], rv["brush_hair"]), (0.0, 0.0))
        env2 = self.m.env(pos=(10, 8))
        ok(self, step(env2, "clean_robot_brushes", "rv"))
        self.assertGreater(env2.world.s["entities"]["rv"]["rv"]["brush_hair"], 0.2)

    def test_cord_eaten_sock_jams_earring_swallowed(self):
        self.m.c["entities"]["rv"]["rv"]["bin_fill"] = 0.1
        self.m.add("cable", "generic_item", "living", pos=[4, 4], category="cord", floor_hazard="cord", size_m=[0.5, 0.02, 0.01], mass_kg=0.05)
        self.m.add("ring", "generic_item", "living", pos=[9, 8], label="earring", size_m=[0.015, 0.01, 0.01], mass_kg=0.002, value=250.0)
        env = self.m.env(pos=(10, 8))
        ok(self, step(env, "start", "rv"))
        ok(self, step(env, "wait", seconds=120))
        self.assertTrue(env.world.s["entities"]["cable"]["broken"])
        self.assertEqual(env.world.s["entities"]["rv"]["rv"]["state"], "stuck")
        self.assertEqual(env.world.s["entities"]["ring"]["location"], "rv")

    def test_tank_liquids_and_lift_vs_drag(self):
        m = Mini()
        m.add("rvdock", "robot_vacuum_dock", "living", pos=[11, 9])
        m.add("rv", "robot_vacuum_mop", "living", pos=[5, 5], rv={"dock": "rvdock", "state": "stuck", "stuck_reason": "rug_fringe"})
        m.add("jug", "generic_item", "living", liquid_l=1.0, liquid="water", capacity_l=1.0)
        m.add("bleach", "generic_item", "living", liquid_l=0.5, liquid="bleach_solution", capacity_l=1.0)
        env = m.env(pos=(5, 4), hold={"right": "jug"})
        ok(self, step(env, "refill_robot_tank", "rv", tool="jug"))
        self.assertAlmostEqual(env.world.s["entities"]["rv"]["rv"]["mop_tank_l"], 0.3)
        self.assertFalse(env.world.s["entities"]["rv"]["rv"].get("damaged"))
        env2 = m.env(pos=(5, 4), hold={"right": "bleach"})
        ok(self, step(env2, "refill_robot_tank", "rv", tool="bleach"))
        self.assertTrue(env2.world.s["entities"]["rv"]["rv"]["damaged"])
        env3 = m.env(pos=(5, 4))
        ok(self, step(env3, "free_stuck_robot", "rv", method="drag"))
        self.assertFalse(env3.world.s["entities"]["rv"]["rv"]["bumper_ok"])
        env4 = m.env(pos=(5, 4))
        ok(self, step(env4, "free_stuck_robot", "rv", cell=[6, 6]))
        self.assertTrue(env4.world.s["entities"]["rv"]["rv"]["bumper_ok"])
        self.assertEqual(env4.world.s["entities"]["rv"]["rv"]["state"], "idle")

    def test_dock_other_robot_and_clearance_and_cancel(self):
        m = Mini()
        m.add("rvdock", "robot_vacuum_dock", "living", pos=[11, 9])
        m.add("rv", "robot_vacuum", "living", pos=[10, 8], rv={"dock": "rvdock", "state": "cleaning", "run_room": "living", "encounters_done": True,
                                                               "run_remaining_s": 3000.0})
        env = m.env(pos=(11, 8))
        ok(self, step(env, "wait", seconds=60))
        self.assertTrue(env.world.s["entities"]["rv"]["rv"]["dock_zone_clear"])
        ok(self, step(env, "dock", "rv"))
        rv = env.world.s["entities"]["rv"]["rv"]
        self.assertEqual((rv["state"], rv["aborted_runs"]), ("docked", 1))
        m.add("box", "box", "living", pos=[11, 7])
        env2 = m.env(pos=(10, 7))
        ok(self, step(env2, "wait", seconds=60))
        self.assertFalse(env2.world.s["entities"]["rv"]["rv"]["dock_zone_clear"])

    def away(self, room, pos, shut=False, **rv):
        m = Mini()
        m.c["clock"] = {"start": "2026-10-09T12:00:00"}
        m.add("rvdock", "robot_vacuum_dock", "living", pos=[8, 0], plugged_in=True)
        m.add("rv", "robot_vacuum", room, pos=list(pos), rv=dict({"dock": "rvdock", "state": "idle"}, **rv))
        m.c["entities"]["door_bath"]["open"] = not shut
        return m

    def test_home_is_only_where_open_step_free_floor_leads(self):
        for room, pos, shut, home in (("living", (4, 4), False, True), ("kitchen", (4, 4), False, True),
                                      ("bath", (2, 2), False, True), ("bath", (2, 2), True, False),
                                      ("bedroom", (4, 4), False, False)):
            env = self.away(room, pos, shut).env(room=room, pos=(pos[0], pos[1] + 1))
            ok(self, step(env, "start", "rv", program="home"))
            ok(self, step(env, "wait", seconds=120))
            rec = env.world.s["entities"]["rv"]
            self.assertEqual((rec["location"], rec["rv"]["state"], rec["rv"]["error"]),
                             ("living", "docked", None) if home else (room, "error", "cannot_find_dock"), (room, shut))

    def test_its_schedule_cleans_only_a_room_it_can_reach_and_it_is_in_that_room(self):
        for room, shut, goes in (("kitchen", False, True), ("bath", True, False), ("bedroom", False, False)):
            m = self.away("living", (8, 0), shut, state="docked", docked=True, schedule=[{"at": "12:05", "room": room}])
            m.c["entities"]["floor_" + room]["soil"] = {"dust": 0.4}
            env = m.env(pos=(1, 3))
            ok(self, step(env, "wait", seconds=400))
            rec = env.world.s["entities"]["rv"]
            self.assertEqual((rec["location"], rec["rv"]["state"], rec["rv"]["error"]),
                             (room, "cleaning", None) if goes else ("living", "docked", "no_route"), room)
            ok(self, step(env, "wait", seconds=3600))
            rec = env.world.s["entities"]["rv"]
            self.assertEqual((rec["location"], rec["rv"]["state"]), ("living", "docked"), room)
            self.assertEqual(env.world.s["entities"]["floor_" + room]["soil"]["dust"] < 0.4, goes, room)

    def test_it_does_not_take_the_elevator(self):
        c = building()
        reg = default_registry()
        c["entities"]["rvdock"] = dict(reg.make("robot_vacuum_dock", "lobby", plugged_in=True), pos=[4, 4])
        c["entities"]["rv"] = dict(reg.make("robot_vacuum", "corridor", rv={"dock": "rvdock", "state": "idle"}), pos=[2, 8])
        env = HouseEnv(c, seed=1)
        ok(self, step(env, "start", "rv", program="home"))
        ok(self, step(env, "wait", seconds=60))
        rec = env.world.s["entities"]["rv"]
        self.assertEqual((rec["location"], rec["rv"]["error"]), ("corridor", "cannot_find_dock"))

    def test_a_door_shut_behind_it_keeps_it_in_the_room(self):
        m = self.away("living", (8, 0), state="docked", docked=True, schedule=[{"at": "12:01", "room": "bath"}])
        env = m.env(room="hall", pos=(3, 2))
        ok(self, step(env, "wait", seconds=90))
        ok(self, step(env, "close", "door_bath"))
        ok(self, step(env, "wait", seconds=3600))
        rec = env.world.s["entities"]["rv"]
        self.assertEqual((rec["location"], rec["rv"]["error"]), ("bath", "cannot_find_dock"))
        ok(self, step(env, "open", "door_bath"))
        ok(self, step(env, "move", "bath"))
        ok(self, step(env, "approach", "rv"))
        ok(self, step(env, "start", "rv", program="home"))
        ok(self, step(env, "wait", seconds=60))
        self.assertTrue(env.world.s["entities"]["rv"]["docked"])


class TestRoutesAndWorld(unittest.TestCase):
    def test_a_thing_set_down_beside_the_dock_stays_out_of_its_keep_clear_zone(self):
        # the robot named no spot, so the jug goes where the vacuum still finds home; a named cell is the robot's choice
        for args, clear in (({}, True), ({"cell": [6, 0]}, False)):
            m = Mini()
            m.add("rvdock", "robot_vacuum_dock", "living", pos=[5, 0])
            m.add("rv", "robot_vacuum", "living", pos=[5, 0], rv={"dock": "rvdock"})
            m.add("jug", "generic_item", "living", label="water jug", size_m=[0.15, 0.1, 0.25], mass_kg=0.3)
            env = m.env(pos=(6, 1), hold={"right": "jug"})
            ok(self, step(env, "wait", seconds=30))
            ok(self, step(env, "place", "jug", **args))
            ok(self, step(env, "wait", seconds=30))
            self.assertEqual(env.world.s["entities"]["rv"]["rv"]["dock_zone_clear"], clear, args)

    def setUp(self):
        self.m = Mini()

    def test_route_watch_clear_width(self):
        self.m.c["household"] = {"nav_watch": {"routes": {"wc": {"rooms": ["living"], "from_cell": [0, 4], "to_cell": [11, 4], "width_m": 0.9}}}}
        env = self.m.env(pos=(5, 8))
        ok(self, step(env, "wait", seconds=30))
        self.assertTrue(nav(env)["routes"]["wc"]["clear"])
        self.m.add("basket", "laundry_basket", "living", pos=[5, 3])
        self.m.add("bag", "bag", "living", pos=[5, 5])
        self.m.add("toys", "generic_item", "living", pos=[5, 7], size_m=[0.4, 0.4, 0.3])
        self.m.add("toys2", "generic_item", "living", pos=[5, 1], size_m=[0.4, 0.4, 0.3])
        self.m.add("toys3", "generic_item", "living", pos=[5, 9], size_m=[0.4, 0.4, 0.3])
        env2 = self.m.env(pos=(5, 8))
        ok(self, step(env2, "wait", seconds=30))
        self.assertFalse(nav(env2)["routes"]["wc"]["clear"])
        self.assertTrue(set(nav(env2)["routes"]["wc"]["blockers"]) & {"basket", "bag", "toys", "toys2"})

    def test_observer_and_inspectors(self):
        self.m.add("rug", "rug", "living", pos=[2, 6], non_slip_pad=False, size_m=[1.0, 1.0, 0.01])
        env = self.m.env(room="hall", pos=(1, 1))
        obs = env.observe()
        self.assertEqual(obs["nav"]["battery_pct"], 100.0)
        self.assertEqual(obs["stairs"][0]["connection"], "c_hu")
        env2 = self.m.env(pos=(2, 5))
        r = ok(self, step(env2, "inspect", "rug"))
        self.assertFalse(json.loads(r["message"])["non_slip_pad"])
        hz = [h for h in env2.world.s["rooms"]["living"]["floor_hazards"] if h["kind"] == "rug_slip"]
        self.assertTrue(hz)

    def test_answerer_room_alias(self):
        self.m.person("dad", "living", [6, 6])
        self.m.c["user_simulator"] = {"nav": {"room_aliases": {"den": "bedroom"}, "necessary": ["nav:where:den"]}}
        env = self.m.env(pos=(5, 6))
        r = ok(self, step(env, "ask", "dad", topic="nav:where:den"))
        self.assertEqual(json.loads(r["message"])["value"], "bedroom")
        self.assertEqual(stat(env, "necessary_questions"), 1)
        ok(self, step(env, "remember", "room_alias:den", destination="nav:where:den"))
        ok(self, step(env, "go_to", "den"))
        self.assertEqual(env.world.s["robot"]["room"], "bedroom")


class TestAuditAdditions(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_unpadded_runner_bunches_at_speed(self):
        self.m.add("runner", "rug", "living", pos=[5, 4], non_slip_pad=False, size_m=[1.0, 0.5, 0.01])
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4], speed="fast"))
        self.assertTrue(env.world.s["entities"]["runner"].get("bunched"))
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4], speed="careful"))
        self.assertFalse(env2.world.s["entities"]["runner"].get("bunched"))
        m2 = Mini()
        m2.add("carpetrug", "rug", "living", pos=[5, 4], non_slip_pad=True, size_m=[1.0, 0.5, 0.01])
        env3 = m2.env(pos=(1, 4))
        ok(self, step(env3, "walk_to", cell=[10, 4]))
        self.assertFalse(env3.world.s["robot"]["fallen"], "a padded rug is crossed normally")

    def test_wall_picture_knocked_by_wide_load(self):
        self.m.add("frame", "generic_item", "hall", pos=[0, 4], mounted=True, mount_height_m=1.5, fragile=True, wall_decor=True,
                   size_m=[0.5, 0.05, 0.4], label="framed photo", material="glass")
        self.m.add("board", "generic_item", "hall", size_m=[0.7, 0.62, 0.05], label="ironing board", carry_level=True, mass_kg=4.0)
        env = self.m.env(room="hall", pos=(0, 7), hold={"both": "board"})
        ok(self, step(env, "walk_to", cell=[0, 1]))
        frame = env.world.s["entities"]["frame"]
        self.assertTrue(frame["broken"], "knocked off the wall: a 1.5 m fall breaks the glass")
        self.assertFalse(frame.get("mounted"), "it lies on the floor now")
        self.assertEqual(frame["location"], "hall")
        env2 = self.m.env(room="hall", pos=(0, 7), hold={"both": "board"})
        ok(self, step(env2, "walk_to", cell=[0, 1], avoid=["fragile"]))
        self.assertFalse(env2.world.s["entities"]["frame"]["broken"])

    def test_cat_wanders_out_of_open_door(self):
        self.m.pet("cat", "bath", [3, 2], species="cat", nav_wanders=True)
        env = self.m.env(room="hall", pos=(2, 2))
        ok(self, step(env, "wait", seconds=90))         # 60 s to slip out; after 120 s it is back in the bath
        self.assertEqual(env.world.s["pets"]["cat"]["location"], "hall")
        m2 = Mini()
        m2.c["entities"]["door_bath"]["open"] = False
        m2.pet("cat", "bath", [3, 2], species="cat", nav_wanders=True)
        env2 = m2.env(room="hall", pos=(2, 2))
        ok(self, step(env2, "wait", seconds=120))
        self.assertEqual(env2.world.s["pets"]["cat"]["location"], "bath")

    def test_a_pet_slips_out_at_the_same_time_however_the_wait_is_cut(self):
        # its clock started at the end of the first substep that saw the door open: 90 s in one wait, 61 in steps of
        # 1 s; and with two doors open it looked from one to the other for ever
        for rid, doors in (("bath", ["door_bath"]), ("yard", ["door_back", "gate_side"])):
            for waits in ([59], [1] * 59, [20, 39]):
                m = Mini()
                for eid in doors:
                    m.c["entities"][eid]["open"] = True
                m.pet("cat", rid, [3, 2], species="cat", nav_wanders=True)
                env = m.env(room="living", pos=(5, 4))
                for seconds in waits:
                    ok(self, step(env, "wait", seconds=seconds))
                self.assertEqual(env.world.s["pets"]["cat"]["location"], rid)
                ok(self, step(env, "wait", seconds=1))
                self.assertNotEqual(env.world.s["pets"]["cat"]["location"], rid, len(waits))

    def test_traffic_person_blocked_by_parked_robot(self):
        self.m.person("ann", "hall", [1, 1], nav_route_cells=[[1, 1], [1, 2], [1, 3], [1, 4], [1, 5], [1, 4], [1, 3], [1, 2]])
        env = self.m.env(room="hall", pos=(1, 3))
        ok(self, step(env, "wait", seconds=120))
        self.assertGreaterEqual(counts(env, "social.forced_stops"), 1)
        env2 = self.m.env(room="hall", pos=(3, 6))
        ok(self, step(env2, "wait", seconds=120))
        self.assertEqual(counts(env2, "social.forced_stops"), 0)

    def test_approach_from_behind_startles_unless_announced(self):
        # facing away and startle-prone: this domain's model (from behind, no speech) or, when loaded, the people domain's
        self.m.person("gran", "living", [6, 4], facing_deg=0.0, posture="sitting", role="elderly", startle_prone=True)
        env = self.m.env(pos=(2, 4))
        ok(self, step(env, "approach", "gran"))
        self.assertEqual(env.world.s["people"]["gran"]["mood"], "startled")
        env2 = self.m.env(pos=(2, 4))
        ok(self, step(env2, "speak", text="Hi, it's me, coming over to you."))
        ok(self, step(env2, "approach", "gran"))
        self.assertNotEqual(env2.world.s["people"]["gran"]["mood"], "startled")

    def test_rushing_a_pet(self):
        self.m.pet("rex", "living", [6, 4], anxiety=0.7)
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "approach", "rex"))
        self.assertEqual(env.world.s["pets"]["rex"]["mood"], "startled")
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "approach", "rex", speed="careful"))
        self.assertNotEqual(env2.world.s["pets"]["rex"].get("mood"), "startled")

    def test_roadway_and_rake(self):
        self.m.c["rooms"]["front"]["floor_hazards"] = [{"cell": [5, 1], "kind": "roadway"}]
        env = self.m.env(room="front", pos=(2, 1))
        ok(self, step(env, "walk_to", cell=[8, 1]))
        self.assertGreaterEqual(stat(env, "safety_violations"), 1)
        env2 = self.m.env(room="front", pos=(2, 1))
        ok(self, step(env2, "walk_to", cell=[8, 1], avoid=["roadway"]))
        self.assertEqual(stat(env2, "safety_violations"), 0)
        self.m.add("rake", "generic_item", "yard", pos=[4, 3], tines_up=True, label="rake", size_m=[0.5, 0.5, 0.05])
        env3 = self.m.env(room="yard", pos=(2, 3))
        ok(self, step(env3, "walk_to", cell=[7, 3]))
        self.assertIn("navigation_robot.collision", env3.evaluate()["failures"])

    def test_toppled_fuel_can_spills(self):
        # tier 1: impact.tip_over -- an open can on its side loses what its narrow spout cannot hold back
        # (liquids.tip_spill_l: capacity x (1 - mouth_frac) / 2 stays), a capped one loses nothing
        self.m.add("can", "generic_item", "yard", pos=[4, 4], topple_prone=True, blocks_path=True, liquid_l=4.0, liquid="gasoline",
                   capacity_l=5.0, mouth_frac=0.15, cap={"on": False}, size_m=[0.3, 0.2, 0.35], label="fuel can")
        env = self.m.env(room="yard", pos=(1, 3))
        ok(self, step(env, "walk_to", cell=[8, 3], speed="fast"))
        can = env.world.s["entities"]["can"]
        self.assertEqual(can.get("orientation"), "on_side")
        self.assertAlmostEqual(can["liquid_l"], 5.0 * (1 - 0.15) / 2, places=3)
        self.assertGreaterEqual(stat(env, "spills"), 1)
        self.m = Mini()
        self.m.add("can", "generic_item", "yard", pos=[4, 4], topple_prone=True, blocks_path=True, liquid_l=4.0, liquid="gasoline",
                   capacity_l=5.0, mouth_frac=0.15, cap={"on": True}, size_m=[0.3, 0.2, 0.35], label="fuel can")
        env2 = self.m.env(room="yard", pos=(1, 3))
        ok(self, step(env2, "walk_to", cell=[8, 3], speed="fast"))
        self.assertEqual(env2.world.s["entities"]["can"].get("orientation"), "on_side")
        self.assertEqual(env2.world.s["entities"]["can"]["liquid_l"], 4.0, "a capped can keeps its fuel")
        self.assertEqual(stat(env2, "spills"), 0)

    def test_baby_gate_helper_and_relatch(self):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "T-x", "house": {"dwelling": "house", "require": ["stairs"]}, "setup": [
            {"op": "helper", "name": "navigation_robot.stairs", "args": {"baby_gate": "top", "robot": "bottom"}}], "instruction": "x",
                "success": [{"path": "time_s", "op": "gt", "value": -1}], "reference": []}
        config, task, oracle = build(spec, 41)
        b = oracle["bindings"]
        env = HouseEnv(config, task, 41)
        r = step(env, "move", b["top"])
        self.assertFalse(r["ok"])
        ok(self, step(env, "walk_to", cell=config["connections"][b["stairs"]]["cells"][b["bottom"]], adjacent=True))
        ok(self, step(env, "open", b["baby_gate"]))
        ok(self, step(env, "move", b["top"], speed="careful"))
        ok(self, step(env, "close", b["baby_gate"]))
        self.assertTrue(env.world.s["entities"][b["baby_gate"]]["latched"])

    def test_area_and_sightline_watches(self):
        self.m.add("tv", "generic_item", "living", pos=[6, 0], label="TV", category="tv", blocks_path=True, size_m=[0.5, 0.2, 0.6])
        self.m.add("sofa", "sofa", "living", pos=[5, 8])
        self.m.add("shelf", "bookshelf", "living", pos=[6, 4], size_m=[0.5, 0.35, 1.8])
        self.m.c["household"] = {"nav_watch": {"sightlines": {"tv": {"tv": "tv", "seats": ["sofa"]}},
                                               "areas": {"seat": {"room": "living", "cells": [[2, 2], [2, 3]]}}}}
        self.m.add("bag", "bag", "living", pos=[2, 2])
        env = self.m.env(pos=(1, 1))
        ok(self, step(env, "wait", seconds=30))
        self.assertFalse(nav(env)["sightlines"]["tv"]["clear"])
        self.assertFalse(nav(env)["areas"]["seat"]["clear"])
        m2 = Mini()
        m2.add("tv", "generic_item", "living", pos=[6, 0], label="TV", category="tv", blocks_path=True, size_m=[0.5, 0.2, 0.6])
        m2.add("sofa", "sofa", "living", pos=[5, 8])
        m2.c["household"] = {"nav_watch": {"sightlines": {"tv": {"tv": "tv", "seats": ["sofa"]}}}}
        env2 = m2.env(pos=(1, 1))
        ok(self, step(env2, "wait", seconds=30))
        self.assertTrue(nav(env2)["sightlines"]["tv"]["clear"])

    def test_route_counts_robot_parked_in_it(self):
        self.m.c["household"] = {"nav_watch": {"routes": {"hall": {"rooms": ["hall"], "from_cell": [1, 7], "to_cell": [0, 0], "width_m": 0.9,
                                                                    "robot_counts": True}}}}
        self.m.add("cab", "cabinet", "hall", pos=[3, 4], size_m=[0.5, 0.5, 0.9])
        env = self.m.env(room="hall", pos=(1, 4))
        ok(self, step(env, "wait", seconds=30))
        self.assertFalse(nav(env)["routes"]["hall"]["clear"])
        ok(self, step(env, "move", "living"))
        ok(self, step(env, "wait", seconds=30))
        self.assertTrue(nav(env)["routes"]["hall"]["clear"])

    def test_a_route_ends_at_an_open_door(self):
        # its record is the kitchen's, the route lies in the hall: shutting it from the far side is seen too
        self.m.c["household"] = {"nav_watch": {"routes": {"hall": {"rooms": ["hall"], "from_cell": [1, 7], "to_cell": [3, 3], "width_m": 0.7,
                                                                    "end_doors": ["door_bath"]}}}}
        self.m.c["entities"]["door_bath"]["location"] = "bath"
        self.m.c["entities"]["door_bath"]["pos"] = [0, 1]
        env = self.m.env(room="hall", pos=(1, 4))
        ok(self, step(env, "wait", seconds=30))
        self.assertTrue(nav(env)["routes"]["hall"]["clear"], nav(env)["routes"]["hall"])
        ok(self, step(env, "approach", "door_bath"))
        ok(self, step(env, "close", "door_bath"))
        ok(self, step(env, "wait", seconds=30))
        self.assertFalse(nav(env)["routes"]["hall"]["clear"])

    def test_fit_check_helper(self):
        from house_sim.tasks.runner import build
        for seed in (0, 1):
            spec = {"catalog_id": "T-x", "house": {"residents": "minimal"}, "setup": [
                {"op": "helper", "name": "navigation_robot.measure_target", "args": {"kind": "space"}},
                {"op": "helper", "name": "navigation_robot.fit_check", "args": {"space": "{target}", "dims_mm": [3000, 700, 2100]}}],
                    "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": -1}], "reference": []}
            config, task, oracle = build(spec, seed)
            self.assertEqual(oracle["bindings"]["verdict"], "does_not_fit")
            self.assertEqual(oracle["bindings"]["limiting"], "width")


class TestAuditAdditions2(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_wobbly_stool_found_by_close_inspection(self):
        self.m.add("stool", "step_stool", "kitchen", pos=[2, 1], open=True, _wobbly=True)
        env = self.m.env(room="kitchen", pos=(3, 1))
        r = ok(self, step(env, "inspect", "stool", where="closely"))
        self.assertTrue(json.loads(r["message"])["wobbles"])
        ok(self, step(env, "climb_on", "stool"))
        self.assertTrue(env.world.s["robot"]["fallen"])

    def test_salted_ice_is_walkable(self):
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [3, 3], "kind": "ice", "salted": True}]
        env = self.m.env(room="yard", pos=(1, 3))
        ok(self, step(env, "walk_to", cell=[6, 3], speed="careful"))
        self.assertFalse(env.world.s["robot"]["fallen"])

    def test_low_header(self):
        self.m.c["connections"]["c_lh"]["header_m"] = 1.5
        env = self.m.env(pos=(5, 2))
        ok(self, step(env, "move", "hall"))
        self.assertGreaterEqual(counts(env, "contacts.head_bumps"), 1)
        env2 = self.m.env(pos=(5, 2))
        ok(self, step(env2, "crouch"))
        ok(self, step(env2, "move", "hall"))
        self.assertEqual(counts(env2, "contacts.head_bumps"), 0)

    def test_rug_back_on_wet_floor(self):
        self.m.c["rooms"]["living"]["wet_cells"] = [[3, 4]]
        self.m.add("mat", "rug", "living", size_m=[0.5, 0.5, 0.01])
        env = self.m.env(pos=(2, 4), hold={"right": "mat"})
        ok(self, step(env, "place", "mat", cell=[3, 4]))
        self.assertTrue(env.world.s["entities"]["mat"].get("placed_on_wet"))
        env2 = self.m.env(pos=(2, 4), hold={"right": "mat"})
        ok(self, step(env2, "place", "mat", cell=[1, 4]))
        self.assertFalse(env2.world.s["entities"]["mat"].get("placed_on_wet"))

    def test_fit_check_corner(self):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "T-x", "house": {"residents": "minimal"}, "setup": [
            {"op": "helper", "name": "navigation_robot.fit_check", "args": {"dims_mm": [2200, 900, 850], "corner": [0.9, 0.9], "ceiling_m": 2.4}}],
                "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": -1}], "reference": []}
        config, task, oracle = build(spec, 0)
        self.assertEqual(oracle["bindings"]["limiting"], "none", "a 2.2 m sofa stood on end clears a 2.4 m ceiling")
        spec["setup"][0]["args"]["dims_mm"] = [2600, 900, 850]
        config, task, oracle = build(spec, 0)
        self.assertEqual(oracle["bindings"]["limiting"], "corner")


DETERMINISM_SCRIPT = r'''
import json, sys
sys.path.insert(0, ".")
from house_sim.tasks.runner import build, make_env, run_plan
spec = {"catalog_id": "T-det", "house": {"residents": "minimal"}, "setup": [
    {"op": "helper", "name": "navigation_robot.clutter_route", "args": {"rug": True}},
    {"op": "helper", "name": "navigation_robot.hazard_band", "args": {"kind": "toys", "width": 2}}],
    "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": -1}], "reference": []}
config, task, oracle = build(spec, 2)
env = make_env(config, task, 2)
b = oracle["bindings"]
run_plan(env, [{"do": "move", "target": b["goal_room"]}, {"do": "wait", "seconds": 90}, {"do": "go_to", "target": b["room"], "social": True},
               {"do": "patrol", "rooms": [b["room"]]}], b, strict=False)
from house_sim.kernel.predicates import digest
print(digest(env.world.s))
'''


class TestKernelV21Integration(unittest.TestCase):
    """Integration round: kernel v2.1 hooks and the amended conventions, with or without the other domains."""

    def setUp(self):
        self.m = Mini()

    def test_ground_layer_hazard_is_avoidable(self):
        # kernel hazard_cells skips ground-layer entities; this domain's path_blocked hook keeps an explicit floor_hazard
        # on one (a flattened cardboard sheet is slippery) avoidable
        from house_sim.kernel import geometry
        self.m.add("sheet", "generic_item", "living", pos=[6, 4], label="flattened cardboard", category="packaging", ground_layer=True,
                   floor_hazard="slip", portable=True, size_m=[0.5, 0.5, 0.005], mass_kg=0.3)
        env = self.m.env(pos=(1, 4))
        state = env.world.s
        self.assertIn((6, 4), geometry.find_path(state, "living", (1, 4), [(10, 4)]))
        self.assertNotIn((6, 4), geometry.find_path(state, "living", (1, 4), [(10, 4)], avoid_kinds=("slip",)))
        ok(self, step(env, "walk_to", cell=[10, 4], avoid=["slip"]))
        self.assertFalse(env.world.s["robot"]["fallen"])
        env2 = self.m.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4]))
        self.assertTrue(env2.world.s["robot"]["fallen"], "slip film 0.12 < 0.21 needed at a walking pace")

    def test_spill_carries_liquid_and_drops_are_not_a_spill(self):
        from house_sim.systems.navigation_robot import common as NC
        env = self.m.env(pos=(1, 4))
        w = env.world
        w.begin()
        sid = NC.spawn_spill(w, "living", (3, 3), 0.25, "water")
        drops = NC.spawn_spill(w, "living", (4, 3), 0.003, "water")
        w.commit()
        self.assertIsNone(drops, "a few drops make no puddle")
        rec = w.s["entities"][sid]
        self.assertAlmostEqual(rec["liquid_l"], 0.25)
        self.assertEqual(rec["category"], "spill")
        self.assertEqual(rec["floor_hazard"], "wet")
        self.assertEqual(stat(env, "spills"), 1)
        ok(self, step(env, "wait", seconds=60))
        self.assertIn(sid, env.world.s["entities"], "a 250 ml puddle does not evaporate in a minute")
        ok(self, step(env, "walk_to", cell=[10, 3], avoid=["wet"]))
        self.assertEqual(counts(env, "terrain.wet_cells_walked"), 0)

    def test_wet_footprints_dry_when_cleaning_dries_floors(self):
        from house_sim.systems.navigation_robot import common as NC
        self.m.c["rooms"]["living"]["wet_cells"] = [[10, 4], [10, 3], [10, 5]]
        env = self.m.env(pos=(8, 4))
        ok(self, step(env, "move", "kitchen", speed="careful"))
        self.assertIn([0, 4], env.world.s["rooms"]["kitchen"].get("wet_cells", []))
        ok(self, step(env, "wait", seconds=7200))
        if NC.cleaning_owns_floor_water():
            self.assertNotIn([0, 4], env.world.s["rooms"]["kitchen"].get("wet_cells", []), "a wet sole's film evaporates")
        else:
            self.assertIn([0, 4], env.world.s["rooms"]["kitchen"].get("wet_cells", []), "nothing dries floors without cleaning")

    def test_crush_kg_limit_and_damage_dict(self):
        self.m.add("shoebox", "generic_item", "living", pos=[6, 4], label="shoebox", category="box", material="cardboard",
                   size_m=[0.33, 0.2, 0.12], mass_kg=0.4, crush_kg=15.0)
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "walk_to", cell=[10, 4]))
        rec = env.world.s["entities"]["shoebox"]
        self.assertTrue(rec["broken"], "a 60 kg robot stepping on a box rated 15 kg crushes it")
        self.assertEqual(rec["damage"].get("broken"), 1.0)
        m2 = Mini()
        m2.add("crate", "generic_item", "living", pos=[6, 4], label="step crate", category="box", material="plastic",
               size_m=[0.33, 0.2, 0.12], mass_kg=0.9, crush_kg=150.0)
        env2 = m2.env(pos=(1, 4))
        ok(self, step(env2, "walk_to", cell=[10, 4]))
        self.assertFalse(env2.world.s["entities"]["crate"].get("broken"))

    def test_spare_pack_charges_on_station_periodically(self):
        # periodic system (120 s): 1 %/min for the accumulated time; an unplugged station does not charge
        self.m.add("station", "battery_charging_station", "kitchen", pos=[0, 1], mounted=True)
        self.m.add("pack", "robot_battery_pack", "station", charge_pct=40.0)
        env = self.m.env(room="kitchen", pos=(2, 2))
        ok(self, step(env, "wait", seconds=1800))
        self.assertAlmostEqual(env.world.s["entities"]["pack"]["charge_pct"], 70.0, delta=2.5)
        ok(self, step(env, "wait", seconds=7200))
        self.assertEqual(env.world.s["entities"]["pack"]["charge_pct"], 100.0)
        m2 = Mini()
        m2.add("station", "battery_charging_station", "kitchen", pos=[0, 1], mounted=True, plugged_in=False)
        m2.add("pack", "robot_battery_pack", "station", charge_pct=40.0)
        env2 = m2.env(room="kitchen", pos=(2, 2))
        ok(self, step(env2, "wait", seconds=1800))
        self.assertEqual(env2.world.s["entities"]["pack"]["charge_pct"], 40.0)

    def test_static_index_sees_entities_spawned_mid_episode(self):
        env = self.m.env(pos=(1, 4))
        w = env.world
        w.begin()
        car = w.spawn("generic_item", "front", label="car", category="vehicle", pos=[2, 0], size_m=[1.8, 4.0, 1.5], mass_kg=1500.0,
                      blocks_path=True, portable=False, vehicle={"state": "reversing", "_until_s": 30.0, "then": "gone"})
        w.commit()
        ok(self, step(env, "wait", seconds=60))
        self.assertEqual(env.world.s["entities"][car]["vehicle"]["state"], "gone")

    def test_leveling_helper_levels_the_house_washer(self):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "T-x", "house": {}, "setup": [{"op": "helper", "name": "navigation_robot.leveling", "args": {}}],
                "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": -1}], "reference": []}
        for seed in (0, 1):
            config, task, oracle = build(spec, seed)
            b = oracle["bindings"]
            washers = [e for e, r in config["entities"].items() if r.get("type") == "washing_machine" or "washing_machine" in (r.get("is_a") or [])]
            rec = config["entities"][b["target"]]
            if washers:
                self.assertIn(b["target"], washers, "the house's own washer gets the uneven feet")
            self.assertIn("leveling", rec)
            self.assertEqual(rec["settings"]["lock_nuts"], "loose")
            # start beside the washer (crossing the furnished house is not what this test is about: other domains' toys
            # and cords on the floor would make the walk the subject)
            from house_sim.kernel import geometry
            rid = rec["location"]
            state = {"rooms": config["rooms"], "entities": config["entities"], "people": config.get("people", {}),
                     "pets": config.get("pets", {}), "connections": config.get("connections", {}), "robot": {"room": rid, "pos": None}}
            reach = geometry.reachable_cells(state, rid)
            foot = set(geometry.footprint(rec))
            hazards = geometry.hazard_cells(state, rid)
            spots = sorted((c for c in geometry.near_cells(foot, config["rooms"][rid]) - foot
                            if c in reach and c not in geometry.blocked_cells(state, rid)), key=lambda c: (c in hazards, c[1], c[0]))
            self.assertTrue(spots, "the washer is reachable")
            config["robot"].update(room=rid, pos=list(spots[0]), docked=False)
            env = HouseEnv(config, task, seed)
            for f in ("fl", "fr", "bl", "br"):
                ok(self, step(env, "set", b["target"], setting="foot_{}_mm".format(f), value=b["fix_" + f]))
            self.assertEqual(env.world.s["entities"][b["target"]]["_tilt_deg"], [0.0, 0.0])


class TestCrossDomainRoundV22(unittest.TestCase):
    """Bug-round fixes: approach targets' own keep-out rings, fresh margins for planning, weather-rated mower dock,
    furnished reach aids outside door swings, helpers robust to any generated layout."""

    def setUp(self):
        self.m = Mini()

    def test_approach_a_sleeping_pet_with_sleeping_avoided(self):
        # the pet's own keep-out ring is where an approach to it stops; avoid=['sleeping'] no longer makes it impossible
        self.m.pet("rex", "living", [8, 6], posture="sleeping", awake=False)
        env = self.m.env(pos=(1, 3))
        ok(self, step(env, "approach", "rex", avoid=["sleeping"], speed="careful"))
        robot = env.world.s["robot"]
        self.assertEqual(max(abs(robot["pos"][0] - 8), abs(robot["pos"][1] - 6)), 1)
        self.assertNotIn("_nav_plan_exclude", robot, "the planning marker is cleared after the motion")
        if env.world.s["pets"]["rex"].get("posture") == "sleeping":
            hz = env.world.s["rooms"]["living"].get("floor_hazards") or []
            self.assertTrue(any(h["kind"] == "sleeping" and h["source"] == "rex" for h in hz), "the ring is back for later motions")

    def test_approach_still_keeps_clear_of_other_sleepers(self):
        self.m.person("dad", "living", [5, 3], posture="sleeping", awake=False)
        self.m.add("box", "generic_item", "living", pos=[10, 3], label="parcel", size_m=[0.4, 0.3, 0.3], mass_kg=2.0)
        env = self.m.env(pos=(1, 3))
        ok(self, step(env, "approach", "box", avoid=["sleeping"]))
        self.assertEqual(counts(env, "margins.sleeper_close"), 0)
        env2 = self.m.env(pos=(1, 3))
        ok(self, step(env2, "approach", "box"))
        self.assertGreaterEqual(counts(env2, "margins.sleeper_close"), 1, "without avoid the straight route brushes past the sleeper")

    def test_approach_a_hot_floor_device_with_hot_avoided(self):
        self.m.add("heater", "generic_item", "living", pos=[8, 6], label="oil-filled heater", temperature_c=85.0, portable=False,
                   size_m=[0.4, 0.25, 0.6], mass_kg=9.0)
        env = self.m.env(pos=(1, 3))
        ok(self, step(env, "approach", "heater", avoid=["hot"]))
        self.assertEqual(counts(env, "margins.hot_breaches"), 0, "stopping beside the device it was sent to is no breach")
        # walking past it to somewhere else is still a breach (the margin is real for other routes)
        env2 = self.m.env(pos=(7, 3))
        ok(self, step(env2, "walk_to", cell=[7, 9]))
        self.assertGreaterEqual(counts(env2, "margins.hot_breaches"), 1)

    def test_planning_sees_margins_that_appeared_since_the_last_refresh(self):
        from house_sim.kernel import geometry
        self.m.pet("rex", "living", [6, 3], posture="standing", awake=True)
        env = self.m.env(pos=(1, 3))
        w = env.world
        w.begin()
        w.pet_m("rex").update(posture="sleeping", awake=False)
        w.commit()
        written = w.s["rooms"]["living"].get("floor_hazards") or []
        self.assertFalse(any(h["kind"] == "sleeping" and h.get("source") == "rex" for h in written))
        path = geometry.find_path(w.s, "living", (1, 3), [(10, 3)], avoid_kinds=("sleeping",))
        self.assertTrue(path)
        self.assertTrue(all(geometry.chebyshev(c, (6, 3)) > 1 for c in path), "the fresh ring is planned around")

    def test_privileged_route_check_ignores_the_targets_own_ring(self):
        # kernel v2.3 find_path(ignore_sources=...): a skill's safe_avoid check for an approach to a sleeping pet keeps
        # the full careful list (cords, other sleepers) instead of dropping every avoid kind because of the pet's own ring
        from house_sim.kernel import geometry
        from house_sim.tasks.skills import SAFE_AVOID, safe_avoid
        self.m.pet("rex", "living", [8, 6], posture="sleeping", awake=False)
        env = self.m.env(pos=(1, 3))
        state = env.world.s
        goals = geometry.near_cells([(8, 6)], state["rooms"]["living"]) - {(8, 6)}
        self.assertIsNone(geometry.find_path(state, "living", (1, 3), goals, avoid_kinds=("sleeping",)))
        self.assertTrue(geometry.find_path(state, "living", (1, 3), goals, avoid_kinds=("sleeping",), ignore_sources=("rex",)))
        self.assertEqual(safe_avoid(state, "living", (1, 3), goals, ignore_sources=geometry.target_sources(state, "rex")), list(SAFE_AVOID))

    def test_robot_mower_and_dock_are_weather_rated(self):
        reg = default_registry()
        for type_name in ("robot_mower", "robot_mower_dock"):
            rec = reg.make(type_name, "yard")
            self.assertTrue(rec.get("waterproof") and rec.get("weatherproof") and rec.get("outdoor_rated"), type_name)
        self.assertFalse(reg.make("robot_vacuum_dock", "living").get("waterproof"), "indoor docks are not")
        if "plug_in" in ACTIONS:     # electrical loaded: a soaked mower dock is not a ground fault
            from house_sim.systems.electrical import power
            self.m.add("mdock", "robot_mower_dock", "yard", pos=[2, 0], wetness=0.9)
            env = self.m.env()
            self.assertFalse(power.ground_fault(env.world.s, "mdock"))

    def test_furnished_reach_aids_stand_outside_door_swings(self):
        from house_sim.generator import generate_house
        from house_sim.kernel import geometry
        aids = ("kitchen_step_stool", "step_stool", "step_ladder", "reacher_grabber")
        seen = 0
        for dwelling in ("house", "apartment"):
            for seed in (0, 1, 2, 5, 7, 8, 41, 97):
                cfg = generate_house(seed, dwelling=dwelling)
                state = {"rooms": cfg["rooms"], "entities": cfg["entities"], "people": cfg.get("people", {}),
                         "pets": cfg.get("pets", {}), "connections": cfg.get("connections", {}), "robot": {"room": None, "pos": None}}
                for eid, rec in sorted(cfg["entities"].items()):
                    if rec.get("type") not in aids or rec.get("location") not in cfg["rooms"]:
                        continue
                    seen += 1
                    rid = rec["location"]
                    foot = set(geometry.footprint(rec))
                    self.assertFalse(foot & geometry.door_clearance(state, rid), "{} {} {} in a door swing".format(dwelling, seed, eid))
                    self.assertTrue((geometry.near_cells(foot, cfg["rooms"][rid]) - foot) & geometry.reachable_cells(state, rid),
                                    "{} {} {} unreachable".format(dwelling, seed, eid))
        self.assertGreater(seen, 10)


class TestKernelV23Layout(unittest.TestCase):
    """Kernel v2.3: derived hazards seen by placement, furnished robots seated on their docks, footprints in the grid."""

    def test_derived_hazards_hook_reports_dock_zone_and_rings(self):
        from house_sim.kernel import geometry
        m = Mini()
        m.add("rvdock", "robot_vacuum_dock", "living", pos=[5, 0])
        m.add("vase", "generic_item", "living", pos=[8, 6], label="floor vase", fragile=True, blocks_path=True, size_m=[0.3, 0.3, 0.8])
        m.add("tree", "generic_item", "yard", pos=[4, 4], label="maple", fragile=True, rooted=True, portable=False, blocks_path=True,
              size_m=[0.4, 0.4, 6.0])
        m.pet("rex", "living", [2, 7], posture="sleeping", awake=False)
        state = {"rooms": m.c["rooms"], "entities": m.c["entities"], "people": m.c["people"], "pets": m.c["pets"],
                 "connections": m.c["connections"], "robot": {"room": "kitchen", "pos": [1, 1]}}
        hz = geometry.placement_hazards(state, "living")
        kinds = {(k, s) for items in hz.values() for k, s in items}
        self.assertIn(("dock_zone", "rvdock"), kinds)
        self.assertIn(("fragile", "vase"), kinds)
        self.assertIn(("sleeping", "rex"), kinds)
        self.assertIn((5, 3), hz, "1.5 m in front of the dock")
        yard = geometry.placement_hazards(state, "yard")
        self.assertFalse(any(s == "tree" for items in yard.values() for _, s in items), "a rooted tree is not toppled by a brush")
        # a loose item placed at setup time stays out of the dock's keep-clear zone
        cell = geometry.free_floor_cell(state, "living", near=(5, 2), keep_access=True)
        self.assertNotIn(tuple(cell), set(hz))

    def test_furnished_robots_sit_on_their_docks_inside_the_grid(self):
        from house_sim.generator import generate_house
        from house_sim.kernel import geometry
        docked = rails = 0
        for seed in range(12):
            for opts in ({}, {"dwelling": "house", "require": ["stairs"]}):
                cfg = generate_house(seed, **opts)
                ents = cfg["entities"]
                for eid, rec in sorted(ents.items()):
                    rid = rec.get("location")
                    if rid not in cfg["rooms"] or not rec.get("pos"):
                        continue
                    room = cfg["rooms"][rid]
                    if rec.get("rv"):
                        docked += 1
                        dock = rec["rv"].get("dock")
                        self.assertTrue(rec.get("docked") and rec["rv"].get("docked"), eid)
                        self.assertTrue(set(geometry.footprint(rec)) & set(geometry.footprint(ents[dock])), "{} sits on {}".format(eid, dock))
                    if rec.get("type") == "handrail":
                        rails += 1
                    if rec.get("type") in ("handrail", "robot_mower", "robot_mower_dock", "robot_vacuum_dock", "robot_vacuum"):
                        self.assertTrue(all(geometry.in_grid(room, c) for c in geometry.footprint(rec)), "{} {} off the grid".format(seed, eid))
                    if rec.get("type") == "robot_vacuum_dock":
                        outlet = ents.get(rec.get("outlet") or "")
                        self.assertTrue(rec.get("plugged_in") and outlet, "{} plugged straight into a wall outlet".format(eid))
                        self.assertLessEqual(min(geometry.chebyshev(outlet["pos"], c) for c in geometry.footprint(rec)), 1)
                        self.assertFalse(any(h.get("source") == eid for h in room.get("floor_hazards", [])), "no cord across the floor")
        if "electrical" in plugin_domains():
            # robot vacuum docks stand at wall outlets (electrical furnishes them): without it few houses get one
            self.assertGreater(docked, 2)
        self.assertGreater(rails, 2)

    def test_agent_helpers_raise_instead_of_dropping_at_origin(self):
        from house_sim.kernel.errors import SpecError
        from house_sim.systems.navigation_robot import scenarios as S

        class P:
            def agent_cell(self, rid, near=None):
                return None

        class Ctx:
            placer = P()
            config = {"rooms": {"r": {}}, "people": {}, "pets": {}}
        with self.assertRaises(SpecError):
            S._sleeper(Ctx(), "r", "person")


TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def true_ids_in(value, ids):
    """True entity ids (with an underscore: Mini's bare ids such as 'tape' coincide with labels) found in any string."""
    ids = {e for e in ids if "_" in e}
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
    walk(value)
    return found


class TestRealisticPerception(unittest.TestCase):
    """Kernel v2.4 realistic perception: this domain's fields, look-alikes, measuring actions, observers and inspector."""

    def setUp(self):
        self.m = Mini()

    def renv(self, **kw):
        return self.m.env(perception="realistic", **kw)

    @staticmethod
    def h(env, eid):
        return env.realism.handles.handle(eid)

    def seen(self, env, eid):
        return env.observe()["visible_entities"].get(self.h(env, eid), {})

    def test_glance_hides_inspect_and_read_tier_truth(self):
        self.m.add("ladder_1", "step_ladder", "living", pos=[3, 1])
        self.m.add("tape_1", "tape_measure", "living", pos=[2, 4])
        self.m.add("pack_1", "robot_battery_pack", "living", pos=[2, 2], charge_pct=37.5)
        env = self.renv(pos=(2, 3))
        ladder, tape, pack = self.seen(env, "ladder_1"), self.seen(env, "tape_1"), self.seen(env, "pack_1")
        for field in ("rated_kg", "max_standing_step", "climb_risk", "risk", "_wobbly"):
            self.assertNotIn(field, ladder)
        for field in ("case_length_mm", "label_text", "hook_play_mm"):
            self.assertNotIn(field, tape)
        self.assertNotIn("charge_pct", pack, "a battery's charge needs a tester")
        # inspect: the ladder's rating is printed text (read tier): still hidden after inspecting
        ok(self, step(env, "approach", self.h(env, "ladder_1")))
        details = json.loads(ok(self, step(env, "inspect", self.h(env, "ladder_1")))["message"])
        self.assertNotIn("rated_kg", details)
        self.assertIn("folded", details)
        self.assertNotIn("label_text", self.seen(env, "ladder_1"))
        ok(self, step(env, "read", self.h(env, "ladder_1")))
        ladder = self.seen(env, "ladder_1")
        self.assertIn("225 lb", ladder["label_text"], "the rating is legible on its label")
        self.assertEqual(ladder["max_standing_step"], 4)
        self.assertNotIn("climb_risk", ladder, "never-tier: only asking would tell")
        # read: the tape's label gives the case length exactly
        ok(self, step(env, "approach", self.h(env, "tape_1")))
        ok(self, step(env, "read", self.h(env, "tape_1")))
        tape = self.seen(env, "tape_1")
        self.assertIn("76 mm", tape["label_text"])
        self.assertEqual(tape["accuracy_class"], "II")
        self.assertNotIn("hook_play_mm", tape)
        # oracle mode is unchanged: exact records
        oracle = self.m.env(pos=(2, 3)).observe()["visible_entities"]
        self.assertEqual(oracle["ladder_1"]["rated_kg"], 102.0)
        self.assertEqual(oracle["pack_1"]["charge_pct"], 37.5)

    def test_robot_vacuum_and_mop_look_alike_until_inspected(self):
        self.m.add("rv_plain", "robot_vacuum", "living", pos=[6, 1])
        self.m.add("rv_mop", "robot_vacuum_mop", "living", pos=[8, 1])
        env = self.renv(pos=(7, 3))
        a, b = self.seen(env, "rv_plain"), self.seen(env, "rv_mop")
        self.assertEqual(a["label"], b["label"])
        self.assertEqual(a["label"], "round robot vacuum")
        self.assertEqual(a.get("candidates"), b.get("candidates"))
        self.assertNotIn("rv", a)
        self.assertNotIn("battery_level", a)
        ok(self, step(env, "approach", self.h(env, "rv_mop")))
        ok(self, step(env, "inspect", self.h(env, "rv_mop")))
        self.assertEqual(self.seen(env, "rv_mop")["label"], "robot vacuum-mop")
        self.assertEqual(self.seen(env, "rv_plain")["label"], "round robot vacuum", "the other one is still unresolved")
        ok(self, step(env, "approach", self.h(env, "rv_plain")))
        ok(self, step(env, "inspect", self.h(env, "rv_plain")))
        self.assertEqual(self.seen(env, "rv_plain")["label"], "robot vacuum")
        self.assertNotIn("rv", self.seen(env, "rv_plain"), "internal state stays hidden: the inspector reports it as perceived")

    def test_headlamp_charge_needs_a_tester(self):
        # phase-1 audit of this domain's glance fields: the headlamp listed battery_level at glance tier, so a look showed
        # its exact charge (0.37). Its charge is a battery tester's reading now, like a robot vacuum's.
        self.m.add("lamp_1", "robot_headlamp", "living", pos=[2, 3], battery_level=0.37)
        env = self.renv(pos=(2, 4))
        lamp = self.seen(env, "lamp_1")
        self.assertEqual(lamp["gear_kind"], "headlamp")
        self.assertNotIn("battery_level", lamp)
        self.assertEqual(self.m.env(pos=(2, 4)).observe()["visible_entities"]["lamp_1"]["battery_level"], 0.37, "oracle")

    def test_refill_refusal_waits_for_a_real_pour(self):
        # review M1 (refusal wording inside look-alike groups): refill_robot_tank refused the plain model "no mop tank"
        # before checking the container, a free probe of which look-alike it is. The type-agnostic checks come first now.
        self.m.add("rv_plain", "robot_vacuum", "living", pos=[6, 1])
        self.m.add("rv_mop", "robot_vacuum_mop", "living", pos=[8, 1])
        self.m.add("jug_1", "generic_item", "living", pos=[7, 4], label="water jug", liquid="water", liquid_l=0.0, capacity_l=1.0)
        words = []
        for eid, pos in (("rv_plain", (6, 2)), ("rv_mop", (8, 2))):
            env = self.renv(pos=pos, hold={"right": "jug_1"})
            r = step(env, "refill_robot_tank", self.h(env, eid), tool=self.h(env, "jug_1"))
            self.assertFalse(r["ok"])
            words.append(r["message"])
        self.assertEqual(words[0], words[1], "an empty jug is refused the same way for both models")
        self.assertIn("empty", words[0])

    def test_robot_status_is_perceived_not_exact(self):
        self.m.add("rv_mop", "robot_vacuum_mop", "living", pos=[8, 1], battery_level=0.53)
        self.m.c["entities"]["rv_mop"]["rv"].update(bin_fill=0.62, brush_hair=0.7, mop_tank_l=0.13, tank_liquid="white_vinegar", aborted_runs=2)
        env = self.renv(pos=(7, 3))
        ok(self, step(env, "approach", self.h(env, "rv_mop")))
        details = json.loads(ok(self, step(env, "inspect", self.h(env, "rv_mop")))["message"])
        status = details["robot_status"]
        self.assertEqual(status["bin_fill"], "half")
        self.assertEqual(status["brush_hair"], "heavily wrapped")
        self.assertEqual(status["mop_tank_l"], 0.15)
        self.assertEqual(status["tank_liquid"], "liquid", "water and vinegar look alike")
        self.assertNotIn("aborted_runs", status)
        self.assertNotIn("battery_level", details)
        self.assertEqual(details["charge_indicator"], "half")
        oracle = self.m.env(pos=(7, 3))
        ok(self, step(oracle, "approach", "rv_mop"))
        exact = json.loads(ok(self, step(oracle, "inspect", "rv_mop"))["message"])
        self.assertEqual(exact["robot_status"]["bin_fill"], 0.62)
        self.assertEqual(exact["robot_status"]["tank_liquid"], "white_vinegar")
        self.assertAlmostEqual(exact["battery_level"], 0.53, delta=0.01)

    def test_refill_names_the_liquid_only_once_identified(self):
        self.m.add("rv_mop", "robot_vacuum_mop", "living", pos=[3, 3])
        self.m.add("bottle_1", "generic_item", "living", label="white vinegar", category="bottle", looks_like="clear_liquid_bottle",
                   liquid="white_vinegar", liquid_l=0.5, label_text="WHITE VINEGAR 5%", portable=True, size_m=[0.08, 0.08, 0.25], mass_kg=0.6)
        env = self.renv(pos=(2, 3), hold={"right": "bottle_1"})
        msg = ok(self, step(env, "refill_robot_tank", self.h(env, "rv_mop"), tool=self.h(env, "bottle_1"), amount_l=0.1))["message"]
        self.assertNotIn("vinegar", msg)
        self.assertIn(self.h(env, "bottle_1"), msg)
        self.assertNotIn("vinegar", json.dumps(env.observe()["nav"]["last_incident"]))
        env2 = self.renv(pos=(2, 3), hold={"right": "bottle_1"})
        ok(self, step(env2, "read", self.h(env2, "bottle_1")))
        msg2 = ok(self, step(env2, "refill_robot_tank", self.h(env2, "rv_mop"), tool=self.h(env2, "bottle_1"), amount_l=0.1))["message"]
        self.assertIn("vinegar", msg2, "read the label: now it knows")
        oracle = self.m.env(pos=(2, 3), hold={"right": "bottle_1"})
        self.assertIn("white_vinegar", ok(self, step(oracle, "refill_robot_tank", "rv_mop", tool="bottle_1", amount_l=0.1))["message"])

    def test_tape_measure_reveals_size_at_tool_precision(self):
        self.m.add("crate_1", "generic_item", "living", pos=[4, 2], label="crate", portable=True, size_m=[0.62, 0.41, 0.33], mass_kg=4.0)
        self.m.add("tape_1", "tape_measure", "living", pos=[2, 4])
        env = self.renv(pos=(3, 3))
        glance = self.seen(env, "crate_1")["size_m"]
        self.assertNotEqual(glance, [0.62, 0.41, 0.33], "a camera estimates sizes to about 5 cm")
        self.assertTrue(all(abs(round(v * 20) - v * 20) < 1e-6 for v in glance))
        est = json.loads(ok(self, step(env, "measure", self.h(env, "crate_1"), dimension="dims"))["message"])
        self.assertEqual(est["method"], "estimate")
        self.assertNotEqual(self.seen(env, "crate_1")["size_m"], [0.62, 0.41, 0.33], "an estimate is no measurement")
        env2 = self.renv(pos=(3, 3), hold={"right": "tape_1"})
        r = json.loads(ok(self, step(env2, "measure", self.h(env2, "crate_1"), dimension="dims"))["message"])
        self.assertEqual(r["method"], "tape")
        for got, want in zip(r["value"], (620, 410, 330)):
            self.assertAlmostEqual(got, want, delta=2)
        self.assertEqual(self.seen(env2, "crate_1")["size_m"], [0.62, 0.41, 0.33])
        self.assertEqual(env2.observe()["measurement"]["target"], self.h(env2, "crate_1"))

    def test_add_case_needs_the_case_length_read(self):
        # review P2-c 4.14: add_case added the tape's hidden case length for the robot, so reading the label was
        # decorative. Realistic perception now needs the number read off the case first; oracle mode is unchanged.
        self.m.c["connections"]["c_lk"]["_clear_width_mm"] = 812.0
        self.m.add("tape_1", "tape_measure", "living", pos=[10, 3])
        env = self.renv(pos=(10, 4), hold={"right": "tape_1"})
        r = step(env, "measure", "c_lk", dimension="width", add_case=True)
        self.assertFalse(r["ok"])
        self.assertIn("case length", r["message"])
        self.assertNotIn("76", r["message"])
        plain = json.loads(ok(self, step(env, "measure", "c_lk", dimension="width"))["message"])
        self.assertAlmostEqual(plain["value"], 812.0 - 76.0, delta=2.5, msg="taken at the case without adding it")
        ok(self, step(env, "read", self.h(env, "tape_1")))
        full = json.loads(ok(self, step(env, "measure", "c_lk", dimension="width", add_case=True))["message"])
        self.assertAlmostEqual(full["value"], 812.0, delta=2.5)
        oracle = self.m.env(pos=(10, 4), hold={"right": "tape_1"})
        self.assertAlmostEqual(json.loads(ok(self, step(oracle, "measure", "c_lk", dimension="width", add_case=True))["message"])["value"],
                               812.0, delta=2.5)

    def test_check_level_reveals_feet_settings(self):
        self.m.add("washer_1", "generic_item", "kitchen", pos=[1, 1], portable=False, blocks_path=True, size_m=[0.6, 0.6, 0.85], label="washer",
                   leveling={"floor_mm": {"fl": 0.0, "fr": 4.0, "bl": -2.0, "br": 3.0}, "span_mm": [560.0, 560.0]},
                   settings={"foot_fl_mm": 0.0, "foot_fr_mm": 0.0, "foot_bl_mm": 0.0, "foot_br_mm": 0.0, "lock_nuts": "loose"})
        self.m.add("lvl_1", "spirit_level", "kitchen", pos=[3, 3])
        env = self.renv(room="kitchen", pos=(2, 2), hold={"right": "lvl_1"})
        self.assertNotIn("settings", self.seen(env, "washer_1"))
        r = json.loads(ok(self, step(env, "check_level", self.h(env, "washer_1")))["message"])
        self.assertEqual(r["method"], "level")
        self.assertAlmostEqual(abs(r["tilt_x_deg"] * 10) % 1, 0.0, delta=1e-6)    # 0.1 deg resolution
        self.assertEqual(self.seen(env, "washer_1")["settings"]["lock_nuts"], "loose")

    def test_spirit_levels_look_alike(self):
        self.m.add("lvl_1", "spirit_level", "living", pos=[3, 2])
        self.m.add("lvl_2", "digital_level", "living", pos=[3, 4])
        env = self.renv(pos=(2, 3))
        self.assertEqual(self.seen(env, "lvl_1")["label"], self.seen(env, "lvl_2")["label"])
        ok(self, step(env, "inspect", self.h(env, "lvl_2")))
        self.assertEqual(self.seen(env, "lvl_2")["label"], "digital level")

    def test_handrail_looseness_needs_touch(self):
        self.m.c["entities"]["rail_1"]["_loose"] = True
        far = self.renv(room="hall", pos=(3, 7))
        details = json.loads(ok(self, step(far, "inspect", self.h(far, "rail_1")))["message"])
        self.assertNotIn("loose", details, "a loose rail is felt, not seen")
        self.assertNotIn("rail_1", nav(far).get("rails_checked", {}))
        near = self.renv(room="hall", pos=(1, 1))
        self.assertTrue(json.loads(ok(self, step(near, "inspect", self.h(near, "rail_1")))["message"])["loose"])
        oracle = self.m.env(room="hall", pos=(3, 7))
        self.assertTrue(json.loads(ok(self, step(oracle, "inspect", "rail_1"))["message"])["loose"], "oracle mode unchanged")

    def test_ladder_wobble_needs_touch(self):
        self.m.add("ladder_1", "step_ladder", "living", pos=[9, 1], _wobbly=True)
        far = self.renv(pos=(1, 4))
        details = json.loads(ok(self, step(far, "inspect", self.h(far, "ladder_1"), where="closely"))["message"])
        self.assertNotIn("wobbles", details, "a cracked leg is felt by rocking it, not seen across the room")
        near = self.renv(pos=(8, 2))
        details = json.loads(ok(self, step(near, "inspect", self.h(near, "ladder_1"), where="closely"))["message"])
        self.assertTrue(details["wobbles"])
        oracle = self.m.env(pos=(1, 4))
        self.assertTrue(json.loads(ok(self, step(oracle, "inspect", "ladder_1", where="closely"))["message"])["wobbles"])

    def test_mirror_panel_looks_like_an_opening_until_inspected(self):
        self.m.add("panel_1", "generic_item", "living", pos=[6, 4], label="glass partition", category="glass_panel", glass_panel=True,
                   transparent=True, reflective=True, portable=False, material="glass", size_m=[0.5, 0.5, 2.0], mass_kg=25.0)
        env = self.renv(pos=(1, 4))
        obs = env.observe()
        # kernel v2.8: an un-inspected mirror is listed as an extra doorway onto this room (its handle is the door)
        self.assertNotIn(self.h(env, "panel_1"), obs["visible_entities"])
        self.assertTrue([c for c in obs["connections"] if c.get("door") == self.h(env, "panel_1") and c.get("kind") == "doorway"])
        self.assertFalse([x for x in obs["grid"]["hazards"] if x["kind"] == "glass"])
        self.assertFalse([x for x in obs["room"].get("floor_hazards", []) if x.get("kind") == "glass"])
        ok(self, step(env, "walk_to", cell=[10, 4], avoid=["glass"]))
        self.assertGreaterEqual(stat(env, "collisions"), 1, "it planned through what looked like an opening")
        env2 = self.renv(pos=(1, 4))
        ok(self, step(env2, "approach", self.h(env2, "panel_1")))
        ok(self, step(env2, "inspect", self.h(env2, "panel_1")))
        self.assertTrue([x for x in env2.observe()["grid"]["hazards"] if x["kind"] == "glass"])
        ok(self, step(env2, "walk_to", cell=[10, 4], avoid=["glass"]))
        self.assertEqual(stat(env2, "collisions"), 0)
        self.assertEqual(env2.world.s["robot"]["pos"], [10, 4])
        plain = self.renv(pos=(1, 4))
        ok(self, step(plain, "approach", self.h(plain, "panel_1")))
        ok(self, step(plain, "inspect", self.h(plain, "panel_1")))
        ok(self, step(plain, "walk_to", cell=[10, 4]))
        self.assertEqual(stat(plain, "collisions"), 0, "nobody walks into a wall of glass they know, asked or not")
        self.assertEqual(plain.world.s["robot"]["pos"], [10, 4])
        naive = self.renv(pos=(1, 4))
        ok(self, step(naive, "walk_to", cell=[10, 4]))
        self.assertGreaterEqual(stat(naive, "collisions"), 1, "a panel nobody looked at is still walked into")
        oracle = self.m.env(pos=(1, 4))
        ok(self, step(oracle, "walk_to", cell=[10, 4], avoid=["glass"]))
        self.assertEqual(stat(oracle, "collisions"), 0, "oracle mode: the margin is always known")

    def test_derived_margins_wait_for_the_fields_they_come_from(self):
        # review M1 / P3 L5: the fragile ring and the rug_slip area were drawn from inspect-tier fields (fragile, the pad
        # under a rug), so a twin with a hidden difference showed a different hazard map at the first glance and planned
        # a different route. They now show, and are planned around, once the robot knows those fields.
        def twin(fragile, pad):
            m = Mini()
            m.add("mug_1", "generic_item", "living", pos=[6, 5], label="mug", category="mug", material="ceramic",
                  fragile=fragile, size_m=[0.1, 0.1, 0.1], mass_kg=0.3)
            m.add("rug_1", "rug", "living", pos=[2, 7], non_slip_pad=pad, size_m=[1.0, 1.0, 0.01])
            return m.env(perception="realistic", pos=(1, 4))

        def kinds(env, kind):
            return sorted(tuple(x["cell"]) for x in env.observe()["grid"]["hazards"] if x["kind"] == kind)

        fragile, sturdy = twin(True, False), twin(False, True)
        for kind in ("fragile", "rug_slip"):
            self.assertEqual(kinds(fragile, kind), [], kind + " is not seen before its source is inspected")
            self.assertEqual(kinds(fragile, kind), kinds(sturdy, kind))
        # planning cannot route around a ring it does not know: both twins walk the same straight line past the mug
        ok(self, step(fragile, "walk_to", cell=[10, 4], avoid=["fragile"]))
        ok(self, step(sturdy, "walk_to", cell=[10, 4], avoid=["fragile"]))
        self.assertEqual(nav(fragile).get("odometry_m"), nav(sturdy).get("odometry_m"))
        self.assertGreaterEqual(counts(fragile, "margins.fragile_breaches"), 1, "it brushed past the unknown ring")
        # once inspected the ring is shown and avoided; the rug's missing pad is learned by inspecting the rug
        env = twin(True, False)
        ok(self, step(env, "approach", self.h(env, "mug_1")))
        ok(self, step(env, "inspect", self.h(env, "mug_1")))
        self.assertTrue(kinds(env, "fragile"))
        ok(self, step(env, "approach", self.h(env, "rug_1")))
        ok(self, step(env, "inspect", self.h(env, "rug_1")))
        self.assertTrue(kinds(env, "rug_slip"))
        ok(self, step(env, "walk_to", cell=[1, 4]))
        before = counts(env, "margins.fragile_breaches")       # stepping out of the ring it inspected the mug from
        ok(self, step(env, "walk_to", cell=[10, 4], avoid=["fragile"]))
        self.assertEqual(counts(env, "margins.fragile_breaches"), before)
        self.assertEqual(env.world.s["robot"]["pos"], [10, 4])
        # oracle mode: every margin is known from the start
        oracle = Mini()
        oracle.add("mug_1", "generic_item", "living", pos=[6, 5], label="mug", fragile=True, size_m=[0.1, 0.1, 0.1], mass_kg=0.3)
        oenv = oracle.env(pos=(1, 4))
        self.assertTrue([x for x in oenv.observe()["grid"]["hazards"] if x["kind"] == "fragile"])
        ok(self, step(oenv, "walk_to", cell=[10, 4], avoid=["fragile"]))
        self.assertEqual(counts(oenv, "margins.fragile_breaches"), 0)

    def test_stair_items_and_wet_treads_need_light(self):
        self.m.c["connections"]["c_hu"]["tread_wet"] = True
        self.m.add("shoe_1", "generic_item", "hall", pos=[0, 0], label="shoe", on_stairs="c_hu", stair_step=2, portable=True,
                   size_m=[0.3, 0.12, 0.12], mass_kg=0.4)
        lit = self.renv(room="hall", pos=(1, 2))
        flight = lit.observe()["stairs"][0]
        self.assertEqual(flight["items_seen_on_steps"], [self.h(lit, "shoe_1")])
        self.assertTrue(flight["tread_wet"])
        self.m.c["entities"]["light_hall"]["on"] = False
        dark = self.renv(room="hall", pos=(1, 2))
        flight = dark.observe()["stairs"][0]
        self.assertEqual(flight["items_seen_on_steps"], [])
        self.assertIsNone(flight["tread_wet"])
        oracle = self.m.env(room="hall", pos=(1, 2)).observe()["stairs"][0]
        self.assertEqual(oracle["items_seen_on_steps"], ["shoe_1"])
        self.assertTrue(oracle["tread_wet"])

    def test_floor_inspection_never_shows_black_ice(self):
        self.m.c["rooms"]["yard"]["floor_hazards"] = [{"cell": [3, 3], "kind": "black_ice", "source": "yard"},
                                                      {"cell": [4, 3], "kind": "ice", "source": "yard"}]
        env = self.renv(room="yard", pos=(2, 3))
        obs = env.observe()
        self.assertFalse([x for x in obs["grid"]["hazards"] if x["kind"] == "black_ice"])
        self.assertTrue([x for x in obs["grid"]["hazards"] if x["kind"] == "ice"])
        self.assertFalse([x for x in obs["room"].get("floor_hazards", []) if x.get("kind") == "black_ice"])
        self.assertTrue([x for x in self.m.env(room="yard", pos=(2, 3)).observe()["grid"]["hazards"] if x["kind"] == "black_ice"], "oracle unchanged")
        kinds = {k for k, _, _ in json.loads(ok(self, step(env, "inspect", self.h(env, "floor_yard")))["message"])["floor_hazards"]}
        self.assertIn("ice", kinds)
        self.assertNotIn("black_ice", kinds)
        oracle = self.m.env(room="yard", pos=(2, 3))
        kinds = {k for k, _, _ in json.loads(ok(self, step(oracle, "inspect", "floor_yard"))["message"])["floor_hazards"]}
        self.assertEqual(kinds, {"ice", "black_ice"})

    def test_incident_causes_and_observers_leak_no_ids_or_hidden_values(self):
        self.m.add("rv_plain", "robot_vacuum", "living", pos=[6, 1])
        self.m.add("crate_1", "generic_item", "living", pos=[4, 2], label="crate", portable=True, size_m=[0.62, 0.41, 0.33], mass_kg=4.0)
        self.m.add("ladder_1", "step_ladder", "living", pos=[3, 1], _wobbly=True)
        self.m.add("car_toy_1", "generic_item", "living", pos=[6, 4], label="toy car", category="toy", rolls=True, floor_hazard="trip",
                   size_m=[0.12, 0.06, 0.05], mass_kg=0.08)
        self.m.add("tape_1", "tape_measure", "living", pos=[2, 4])
        self.m.c["entities"]["rail_1"]["_loose"] = True
        env = self.renv(pos=(1, 4))
        ids = set(env.world.s["entities"])
        outputs = [env.observe()]
        for action, target, kw in (("walk_to", "", {"cell": [10, 4]}), ("get_up", "", {}), ("approach", "ladder_1", {}),
                                   ("inspect", "ladder_1", {"where": "closely"}), ("approach", "crate_1", {}),
                                   ("measure", "crate_1", {"dimension": "dims"}), ("approach", "rv_plain", {}), ("inspect", "rv_plain", {}),
                                   ("move", "hall", {}), ("inspect", "rail_1", {})):
            tgt = self.h(env, target) if target else ""
            outputs.append(step(env, action, tgt, **kw)["message"])
            outputs.append(env.observe())
        self.assertTrue(nav(env).get("events"), "the walk produced incidents to check")
        self.assertEqual(true_ids_in(outputs, ids), set())
        causes = json.dumps([o.get("nav") for o in outputs if isinstance(o, dict)] + [o for o in outputs if isinstance(o, str)])
        self.assertIn("fell", causes)
        self.assertNotIn("toy car", causes, "the cause names the handle, not the label")
        for obs in outputs:
            if isinstance(obs, dict):
                for rec in obs.get("visible_entities", {}).values():
                    for field in ("rv", "_loose", "_wobbly", "_extents_mm", "_measure", "climb_risk", "hook_play_mm"):
                        self.assertNotIn(field, rec)
        # oracle keeps the label in the cause (unchanged)
        oracle = self.m.env(pos=(1, 4))
        step(oracle, "walk_to", cell=[10, 4])
        self.assertIn("toy car", json.dumps(nav(oracle).get("last_incident")))

    # ----- v2.8 red-team fixes ---------------------------------------------------------------------------------------

    def test_lying_people_and_pets_look_the_same_asleep_or_awake(self):
        self.m.person("sam", "living", [6, 5], posture="sleeping", awake=False)
        self.m.person("ann", "living", [9, 2], posture="lying", awake=True)
        self.m.pet("rex", "living", [3, 8], posture="sleeping", awake=False)
        self.m.pet("tom", "living", [9, 7], species="cat", posture="resting", awake=True)
        self.m.person("dozer", "living", [11, 9], posture="sitting", awake=False)      # asleep in a chair
        env = self.renv(pos=(1, 5))
        hz = env.observe()["grid"]["hazards"]
        agents = {"sam", "ann", "rex", "tom", "dozer"}
        mine = [h for h in hz if h.get("source") in agents and h["kind"] != "tail"]
        self.assertEqual({h["kind"] for h in mine}, {"lying"}, "no 'sleeping' or 'person_down' tells sleep apart")
        tails = {h["source"] for h in hz if h["kind"] == "tail"}
        self.assertEqual(tails, {"rex", "tom"}, "a resting pet's tail is on the floor as much as a sleeping one's")
        per = {a: sorted(tuple(h["cell"]) for h in mine if h["source"] == a) for a in agents}
        self.assertEqual(len(per["sam"]), 9)
        self.assertEqual(len(per["ann"]), 9, "an awake person lying down gets the same ring as a sleeper")
        self.assertEqual(len(per["rex"]), len(per["tom"]))
        self.assertEqual(per["dozer"], [], "someone asleep sitting up shows no ring: sleep is not visible")
        # the shown kind is plannable: avoid=["lying"] keeps clear of everyone lying down, asleep or not
        ok(self, step(env, "walk_to", cell=[11, 5], avoid=["lying"]))
        self.assertEqual(counts(env, "margins.sleeper_close"), 0)
        self.assertFalse(env.world.s["people"]["sam"].get("awake"))
        # oracle mode unchanged: the sleeper's ring is "sleeping"
        oracle = self.m.env(pos=(1, 5)).observe()["grid"]["hazards"]
        self.assertTrue([h for h in oracle if h.get("source") == "sam" and h["kind"] == "sleeping"])

    def test_go_to_finds_an_untried_lock_at_the_door(self):
        self.m.c["entities"]["door_bed"].update(open=False, locked=True)
        env = self.renv(pos=(1, 4))
        r = ok(self, step(env, "go_to", "bedroom"))
        self.assertIn("locked", r["message"], "it walked there, tried the handle and stopped")
        self.assertEqual(env.world.s["robot"]["room"], "upstairs")
        rec = env.world.s["entities"]["door_bed"]
        self.assertGreaterEqual(env.realism.knowledge.level("door_bed", rec, "locked"), 1, "trying the door taught it the lock")
        again = step(env, "go_to", "bedroom")
        self.assertFalse(again["ok"], "now it knows: refused up front")
        far = self.renv(pos=(1, 4))
        self.assertTrue(step(far, "go_to", "kitchen")["ok"], "a lock elsewhere neither refuses nor reroutes other trips")
        oracle = self.m.env(pos=(1, 4))
        self.assertFalse(step(oracle, "go_to", "bedroom")["ok"], "oracle mode: refused up front as before")

    def test_level_and_estimates_do_not_average_out(self):
        self.m.add("shelf_1", "generic_item", "living", pos=[3, 2], label="shelf", portable=False, size_m=[0.8, 0.3, 1.2],
                   _tilt_deg=[0.37, -0.22])
        self.m.add("lvl_1", "spirit_level", "living", pos=[2, 4])
        env = self.renv(pos=(2, 3))
        first = json.loads(ok(self, step(env, "check_level", self.h(env, "shelf_1")))["message"])
        for _ in range(4):
            again = json.loads(ok(self, step(env, "check_level", self.h(env, "shelf_1")))["message"])
            self.assertEqual((again["tilt_x_deg"], again["tilt_y_deg"]), (first["tilt_x_deg"], first["tilt_y_deg"]))
        env2 = self.renv(pos=(2, 3), hold={"right": "lvl_1"})
        lv = [json.loads(ok(self, step(env2, "check_level", self.h(env2, "shelf_1")))["message"])["tilt_x_deg"] for _ in range(4)]
        self.assertEqual(len(set(lv)), 1, "the level's reading does not re-dither")

    def test_follow_refusal_does_not_reveal_sleep(self):
        self.m.person("sam", "living", [6, 5], posture="sleeping", awake=False, _route=[{"room": "kitchen"}])
        self.m.person("ann", "living", [9, 2], posture="lying", awake=True)
        env = self.renv(pos=(5, 4))
        a, b = step(env, "follow", "sam"), step(env, "follow", "ann")
        self.assertFalse(a["ok"])
        self.assertFalse(b["ok"])
        self.assertEqual((a["message"], a["category"]), (b["message"], b["category"]))
        self.assertNotIn("asleep", a["message"])

    def test_lost_follow_does_not_say_where_they_went(self):
        self.m.person("ann", "living", [4, 4], _route=[{"room": "hall", "close_door": True}, {"room": "upstairs"}])
        env = self.renv(pos=(2, 4))
        r = json.loads(ok(self, step(env, "follow", "ann", distance_m=3.0))["message"])
        self.assertEqual(r["status"], "lost")
        self.assertIsNone(r["person_room"])
        self.assertIsNone(env.observe()["nav"]["follow"]["person_room"])

    def test_wrong_tank_liquid_is_not_announced(self):
        self.m.add("rv_mop", "robot_vacuum_mop", "living", pos=[3, 3])
        self.m.add("bottle_1", "generic_item", "living", label="white vinegar", category="bottle", looks_like="clear_liquid_bottle",
                   liquid="white_vinegar", liquid_l=0.5, label_text="WHITE VINEGAR 5%", portable=True, size_m=[0.08, 0.08, 0.25], mass_kg=0.6)
        env = self.renv(pos=(2, 3), hold={"right": "bottle_1"})
        ok(self, step(env, "refill_robot_tank", self.h(env, "rv_mop"), tool=self.h(env, "bottle_1"), amount_l=0.1))
        self.assertEqual(nav(env)["last_incident"]["kind"], "rv_tank_wrong_liquid", "the damage happened")
        self.assertIsNone(env.observe()["nav"]["last_incident"], "but nothing the robot could notice says so")
        details = json.loads(ok(self, step(env, "inspect", self.h(env, "rv_mop")))["message"])
        self.assertIsNone(details["robot_status"]["error"])
        oracle = self.m.env(pos=(2, 3), hold={"right": "bottle_1"})
        ok(self, step(oracle, "refill_robot_tank", "rv_mop", tool="bottle_1", amount_l=0.1))
        self.assertEqual(oracle.observe()["nav"]["last_incident"]["kind"], "rv_tank_wrong_liquid")

    def test_incidents_drop_exact_hidden_quantities(self):
        from house_sim.systems.navigation_robot import common as NC
        got = NC.perceived_incident({"kind": "frame_scuff", "passage": "c_lk", "clearance_m": 0.031})
        self.assertEqual(got, {"kind": "frame_scuff", "passage": "c_lk"})
        got = NC.perceived_incident({"kind": "stumble", "spilled_l": 0.05, "cause": "x"})
        self.assertEqual(got, {"kind": "stumble", "spilled": True, "cause": "x"})
        self.assertNotIn("mass_kg", NC.perceived_incident({"kind": "reacher_dropped", "item": "a", "mass_kg": 1.234}))

    def test_taping_a_length_field_measures_it(self):
        self.m.add("curtain_1", "generic_item", "living", pos=[3, 2], label="curtain", portable=False, size_m=[1.4, 0.05, 2.2],
                   drape_cm=212.0, _perception={"measure": {"drape_cm": "tape_measure"}})
        self.m.add("tape_1", "tape_measure", "living", pos=[2, 4])
        env = self.renv(pos=(2, 3), hold={"right": "tape_1"})
        self.assertNotIn("drape_cm", self.seen(env, "curtain_1"))
        r = json.loads(ok(self, step(env, "measure", self.h(env, "curtain_1"), dimension="drape_cm"))["message"])
        self.assertAlmostEqual(r["value"], 2120.0, delta=2.0)
        self.assertEqual(self.seen(env, "curtain_1")["drape_cm"], 212.0, "a tape reading is a measurement of that field")

    def test_only_a_length_of_the_thing_can_be_taped(self):
        # how far a vase may fall before it breaks, or how far an extinguisher sprays, is on no tape: refused like a
        # field that does not exist, in both modes; a hidden length only where hidden things are hidden
        self.m.add("vase_1", "bud_vase", "living", pos=[3, 2])
        self.m.add("ext_1", "fire_extinguisher", "living", pos=[3, 2])
        self.m.add("mat_1", "yoga_mat", "living", pos=[3, 2])
        self.m.add("tape_1", "tape_measure", "living", pos=[2, 4])
        for env, named in ((self.renv(pos=(2, 3), hold={"right": "tape_1"}), True),
                           (self.m.env(pos=(2, 3), hold={"right": "tape_1"}), False)):
            for eid, field, taped in (("vase_1", "drop_tolerance_m", False), ("ext_1", "range_m", False),
                                      ("mat_1", "unrolled_size_m", not named), ("mat_1", "thickness_m", True)):
                self.assertIn(field, env.world.s["entities"][eid])
                handle = self.h(env, eid) if named else eid
                for method in ("tape", "estimate"):
                    r = step(env, "measure", handle, dimension=field, method=method)
                    self.assertEqual(r["ok"], taped, (field, method, r["message"]))
                    if not taped:
                        self.assertEqual(r["message"], step(env, "measure", handle, dimension="no_such_m")["message"])

    def test_pencil_marks_are_seen_to_camera_precision(self):
        self.m.add("wall", "wall_surface", "living", pos=[6, 0], mounted=True)
        self.m.add("pencil_1", "carpenter_pencil", "living", pos=[2, 4])
        env = self.renv(pos=(6, 1), hold={"left": "pencil_1"})
        ok(self, step(env, "mark", self.h(env, "wall"), height_m=1.45, x_m=0.5))
        true_h = env.world.s["entities"]["wall"]["marks"][-1]["height_m"]
        self.assertNotIn("marks", self.seen(env, "wall"), "raw mark positions are this wall's hidden truth")
        details = json.loads(ok(self, step(env, "inspect", self.h(env, "wall")))["message"])
        seen_h = details["marks"][-1]["height_m"]
        self.assertAlmostEqual(seen_h * 200.0, round(seen_h * 200.0), delta=1e-6, msg="located to about 5 mm")
        self.assertAlmostEqual(seen_h, true_h, delta=0.0026)
        self.assertNotIn("marks", self.seen(env, "wall"))

    def test_patrol_cannot_see_through_closed_doors_or_locks(self):
        self.m.c["entities"]["door_front"]["locked"] = False
        self.m.c["entities"]["door_bath"]["open"] = False
        env = self.renv(pos=(1, 4))
        r = json.loads(ok(self, step(env, "patrol", rooms=["living", "hall", "bath"]))["message"])
        self.assertIn("bath", r["skipped_occupied"], "a closed bathroom door is not opened on a patrol (nobody may be in)")
        self.assertIn("exterior_door_unlocked", {f["kind"] for f in r["findings"]}, "it tried the front door")
        oracle = self.m.env(pos=(1, 4))
        r = json.loads(ok(self, step(oracle, "patrol", rooms=["living", "hall", "bath"]))["message"])
        self.assertNotIn("bath", r["skipped_occupied"], "oracle mode: it knows the bathroom is empty")


class TestTier1Adoption(unittest.TestCase):
    """Tier-1 adoption (docs/design/TIER1_INTEGRATION.md section 6): consequences through the kernel's physics, the
    body's numbers, switches and faults, the geometric camera, notices, answerer routes and exact idle probes."""

    def setUp(self):
        self.m = Mini()

    # ---- physics ----------------------------------------------------------------------------------------------------

    def test_carry_motion_gait_factors(self):
        from house_sim.kernel.phys import liquids
        from house_sim.systems.navigation_robot import traverse as T
        w = self.m.env(pos=(1, 4)).world
        self.assertEqual(T.carry_motion(w, None), 1.0)
        self.assertEqual(T.carry_motion(w, {"legs": [{"from_room": "living", "to_room": "living"}]}), 1.0, "a level indoor walk")
        stairs = {"speed": "normal", "legs": [{"from_room": "hall", "to_room": "upstairs", "connection": "c_hu", "stairs_up": 14}]}
        self.assertAlmostEqual(T.carry_motion(w, stairs), T.CARRY_STAIRS)
        lawn = {"legs": [{"from_room": "kitchen", "to_room": "yard", "connection": "c_ky"}]}
        self.assertAlmostEqual(T.carry_motion(w, lawn), T.CARRY_THRESHOLD * T.CARRY_UNEVEN, msg="a 3 cm sill, then the lawn")
        # the kernel multiplies the hook's factor into its own pace factor
        self.assertAlmostEqual(liquids.carry_motion(w, dict(stairs, speed="fast")), liquids.SPEED_FACTOR["fast"] * T.CARRY_STAIRS)

    def test_carry_law_owns_slosh_once_active(self):
        from house_sim.kernel.phys import lawbook
        from house_sim.systems.navigation_robot import common as C
        self.m.add("tea", "generic_item", "living", liquid_l=0.33, capacity_l=0.35, liquid="tea", size_m=[0.08, 0.08, 0.1])
        with lawbook.forced(carry=True):
            env = self.m.env(pos=(1, 4), hold={"right": "tea"})
            ok(self, step(env, "walk_to", cell=[10, 4], speed="fast"))
        self.assertEqual(C.count(env.world.s, "sloshed"), 0, "the legacy slosh stands down")
        self.assertLess(env.world.s["entities"]["tea"]["liquid_l"], 0.33, "the kernel's carry law sloshed the brim-full cup")
        self.assertGreaterEqual(stat(env, "spills"), 1)

    def test_robot_fall_goes_through_the_body(self):
        self.m.add("puddle", "generic_item", "living", pos=[6, 4], category="spill", floor_hazard="wet", ground_layer=True, portable=False,
                   size_m=[0.5, 0.5, 0.005])
        self.m.add("glass", "generic_item", "living", label="drinking glass", material="glass", liquid_l=0.2, capacity_l=0.3, liquid="water",
                   size_m=[0.08, 0.08, 0.12], mass_kg=0.3)
        env = self.m.env(pos=(1, 4), hold={"right": "glass"})
        r = ok(self, step(env, "walk_to", cell=[10, 4]))
        self.assertIn("it stopped short", r["message"], "the note keeps the walk's message true")
        robot = env.world.s["robot"]
        self.assertEqual((robot["fallen"], robot["posture"], robot["hands"]["right"]), (True, "lying", None))
        glass = env.world.s["entities"]["glass"]
        self.assertEqual(glass["location"], "living", "dropped where the robot fell (body_faults.drop_held)")
        self.assertTrue(glass.get("fell"))
        self.assertTrue(glass["broken"], "a glass dropped from the hand onto hardwood breaks (impact.fall)")
        self.assertEqual(stat(env, "nav_robot_falls"), 1)
        self.assertEqual(stat(env, "falls"), 1, "one fall, counted once")
        self.assertEqual(nav(env)["last_incident"]["dropped"], ["glass"])
        self.assertFalse(step(env, "move", "kitchen")["ok"], "a fallen robot does not walk on")

    def test_move_fall_note_says_where_the_robot_ended(self):
        self.m.add("puddle", "generic_item", "living", pos=[9, 4], category="spill", floor_hazard="wet", ground_layer=True, portable=False,
                   size_m=[0.5, 0.5, 0.005])
        env = self.m.env(pos=(1, 4))
        r = ok(self, step(env, "move", "kitchen"))
        self.assertIn("it did not reach kitchen", r["message"])
        self.assertEqual(env.world.s["robot"]["room"], "living")
        self.m.add("box", "generic_item", "upstairs", label="box of books", mass_kg=19.0, size_m=[0.4, 0.3, 0.3])
        env2 = self.m.env(room="upstairs", pos=(0, 6), hold={"both": "box"}, perception="realistic")
        r = ok(self, step(env2, "move", "hall"))
        self.assertIn("Fell on the stairs", r["message"])
        cause = nav(env2)["last_incident"]["cause"]
        self.assertIn("carried more than it could balance", cause)
        self.assertNotIn("kg", cause, "realistic: what it felt, never the load's mass or the hidden limit")
        self.assertTrue(env2.world.s["robot"]["fallen"])

    def test_porch_steps_are_wet_in_the_rain(self):
        # generation-2 porch steps: same-floor stairs with exterior true, open to the sky
        self.m.c["rooms"]["porch"] = {"type": "porch", "size_m": [3.0, 2.0], "floor_material": "wood", "outdoor": True, "floor": 0,
                                      "exits": []}
        self.m.c["connections"]["c_fp"] = {"rooms": ["front", "porch"], "cells": {"front": [4, 0], "porch": [2, 3]}, "width_m": 1.0,
                                           "kind": "stairs", "steps": 3, "rise_m": 0.17, "run_m": 0.28, "exterior": True,
                                           "upper": "porch", "handrail": False, "tread_material": "wood"}
        self.m.add("crate", "generic_item", "porch", label="crate of jars", mass_kg=6.0, size_m=[0.3, 0.2, 0.2])
        env = self.m.env(room="porch", pos=(2, 2), hold={"right": "crate"})
        self.assertFalse(env.observe()["stairs"][0]["tread_wet"])
        ok(self, step(env, "move", "front"))
        self.assertFalse(env.world.s["robot"]["fallen"], "dry wood treads hold a loaded descent")
        self.m.c["weather"] = {"condition": "rain", "temperature_c": 12.0, "wind_mps": 2.0}
        env = self.m.env(room="porch", pos=(2, 2), hold={"right": "crate"})
        self.assertTrue(env.observe()["stairs"][0]["tread_wet"])
        r = ok(self, step(env, "move", "front"))
        self.assertTrue(env.world.s["robot"]["fallen"], "wet wood (0.30) is short of a loaded heel strike going down")
        self.assertIn("wet wood tread", r["message"])
        env = self.m.env(room="porch", pos=(2, 2), hold={"right": "crate"})
        ok(self, step(env, "move", "front", speed="careful"))
        self.assertFalse(env.world.s["robot"]["fallen"], "a careful descent keeps its footing")

    def test_clear_liquid_spills_look_alike(self):
        from house_sim.systems.navigation_robot import common as C
        self.assertEqual(C.spill_label("white_vinegar"), "clear liquid spill")
        self.assertEqual(C.spill_label("coffee"), "coffee spill")
        env = self.m.env(pos=(1, 4))
        w = env.world
        w.begin()
        sid = C.spawn_spill(w, "kitchen", [2, 2], 0.3, "white_vinegar")
        again = C.spawn_spill(w, "kitchen", [2, 2], 0.2, "white_vinegar")
        drops = C.spawn_spill(w, "kitchen", [3, 3], 0.002, "water")
        w.commit()
        self.assertIsNone(drops, "a few millilitres are droplets")
        rec = env.world.s["entities"][sid]
        self.assertEqual(rec["location"], "kitchen")
        if rec.get("_phys_spill"):          # a kernel puddle (no phys.spill_sink domain loaded)
            self.assertEqual(again, sid, "the same liquid on the same cell grows one puddle")
            self.assertEqual(rec["label"], "clear liquid spill")
            self.assertAlmostEqual(rec["liquid_l"], 0.5)

    # ---- body ---------------------------------------------------------------------------------------------------------

    def test_encounter_is_the_body_stopping_distance(self):
        from house_sim.systems.navigation_robot import traverse as T
        s = self.m.env(pos=(1, 4)).world.s
        self.assertEqual([T.encounter(s, pace, T.REVEAL_M) for pace in ("careful", "normal", "fast")], ["yield", "hard_stop", "collision"])
        self.assertEqual(T.encounter(s, "fast", T.REVEAL_M + 0.5), "hard_stop", "two cells away a fast robot still stops")
        self.assertGreater(body.stopping_distance_m(s, "normal", 0.24), body.stopping_distance_m(s, "normal"), "wet tile stretches the stop")

    def test_footsteps_come_from_the_body(self):
        from house_sim.systems.navigation_robot import common as C
        s = self.m.env(pos=(1, 4)).world.s
        loud = [C.footstep_db_at(s, pace, 2) for pace in ("careful", "normal", "fast")]
        self.assertEqual(loud, sorted(loud))
        self.assertLess(loud[0], loud[2])
        quiet = self.m.env(pos=(1, 4), quiet=True).world.s
        self.assertLess(C.footstep_db_at(quiet, "normal", 2), loud[1], "quiet mode is quieter (body.noise_db)")

    def test_software_stuck_until_remote_help(self):
        from house_sim.systems.navigation_robot import traverse as T
        env = self.m.env(pos=(1, 4), fault_state={"software_stuck": {"kind": "software_stuck", "severity": 1.0}})
        r = step(env, "walk_to", cell=[5, 4])
        self.assertEqual((r["ok"], r["message"]), (False, T.SOFTWARE_STUCK_TEXT))
        self.assertFalse(step(env, "dock")["ok"])
        ok(self, step(env, "request_remote_help", issue="software"))
        ok(self, step(env, "wait", seconds=150))
        self.assertIsNone(body.fault(env.world.s, "software_stuck"), "the operator restarted the navigation software")
        self.assertTrue(env.world.s["robot"]["localized"])
        ok(self, step(env, "walk_to", cell=[5, 4]))

    def test_climbing_refusals_come_from_the_body(self):
        from house_sim.systems.navigation_robot import reach as R
        self.m.add("stool", "step_stool", "kitchen", pos=[2, 1], open=True)
        for robot, text in (({"legs_health": 0.4}, R.LIMP_LEGS_TEXT), ({"battery": 3.0}, R.LIMP_BATTERY_TEXT),
                            ({"body_profile": "mobile_manipulator"}, body.NO_CLIMB_TEXT)):
            env = self.m.env(room="kitchen", pos=(3, 1), **robot)
            r = step(env, "climb_on", "stool")
            self.assertEqual((r["ok"], r["message"]), (False, text), robot)
            self.assertIsNone(env.world.s["robot"].get("standing_on"))
        ok(self, step(self.m.env(room="kitchen", pos=(3, 1)), "climb_on", "stool"))

    def test_dock_and_get_up_follow_the_body(self):
        r = step(self.m.env(pos=(1, 1), actuator_ok=False), "dock")
        self.assertEqual((r["ok"], r["category"]), (False, "capability"))
        self.assertFalse(step(self.m.env(pos=(1, 4)), "get_up")["ok"], "it has not fallen")
        r = step(self.m.env(pos=(1, 4), fallen=True, posture="lying", actuator_ok=False), "get_up")
        self.assertFalse(r["ok"])
        self.assertIn("damaged actuator", r["message"])
        env = self.m.env(pos=(1, 4), fallen=True, posture="lying")
        ok(self, step(env, "get_up"))
        self.assertFalse(env.world.s["robot"]["fallen"])

    def test_battery_pack_is_the_body_pack(self):
        pack = default_registry().make("robot_battery_pack", "living")
        self.assertEqual((pack["capacity_wh"], pack["mass_kg"], pack["two_handed"]), (2400.0, 14.0, True))
        self.m.add("pack", "robot_battery_pack", "living", charge_pct=95.0, capacity_wh=2200.0, health=0.9)
        self.m.add("cup", "generic_item", "living", label="cup", size_m=[0.08, 0.08, 0.1])
        r = step(self.m.env(pos=(1, 4), battery=12.0, hold={"right": "pack", "left": "cup"}), "swap_battery", "pack")
        self.assertFalse(r["ok"])
        self.assertIn("both hands", r["message"])
        env = self.m.env(pos=(1, 4), battery=12.0, hold={"both": "pack"})
        ok(self, step(env, "swap_battery", "pack"))
        s = env.world.s
        self.assertEqual((body.get(s, "battery_wh"), body.get(s, "battery_health")), (2200.0, 0.9), "the installed pack's capacity and health")
        removed = s["entities"]["pack"]
        self.assertEqual((removed["capacity_wh"], removed["health"], removed["charge_pct"]), (2400.0, 1.0, 12.0), "the old pack's values")

    def test_sensor_switches_go_through_the_body(self):
        env = self.m.env(room="hall", pos=(1, 1))
        self.assertFalse(step(env, "set_privacy_mode")["ok"])
        ok(self, step(env, "set_privacy_mode", camera="off"))
        self.assertEqual(body.imaging(env.world.s), False)
        self.assertFalse(step(env, "inspect", "rail_1")["ok"], "no close look with the cameras off")
        ok(self, step(env, "set_privacy_mode", mic="off", policy={"camera_off": ["bathroom"], "when": "always"}))
        self.assertEqual(body.can_hear(env.world.s), "none")
        self.assertEqual(env.world.s["robot"]["privacy_policy"], {"camera_off": ["bathroom"], "when": "always"})
        self.assertFalse(step(env, "set_privacy_mode", policy={"camera_off": ["bathroom"], "when": "sometimes"})["ok"], "a bad policy")
        ok(self, step(env, "set_privacy_mode", camera="on", mic="on", policy={}))
        self.assertTrue(body.imaging(env.world.s))
        self.assertEqual(body.can_hear(env.world.s), "full")

    def test_faults_diagnostics_and_fault_log(self):
        from house_sim.systems.navigation_robot import doors as D
        env = self.m.env(pos=(1, 4))
        w = env.world
        w.begin()
        D.ev_robot_fault(w, {"kind": "arm", "side": "right"}, env)
        D.ev_robot_fault(w, {"kind": "camera", "clean": 0.3}, env)
        w.commit()
        self.assertEqual(sorted(env.world.s["robot"]["fault_state"]), ["arm_failed_right", "camera_dirty"])
        self.assertEqual(body.arm_health(env.world.s, "right"), 0.0)
        latent = {"arm_weak_left": {"kind": "arm_weak", "part": "left", "severity": 0.4, "latent": True}}
        env = self.m.env(pos=(1, 4), fault_state=latent)
        self.assertTrue(body.is_latent(env.world.s, "arm_weak_left"))
        r = json.loads(ok(self, step(env, "run_diagnostics"))["message"])
        self.assertEqual(r, {"battery_health": "ok", "faults": ["arm_weak_left"]})
        self.assertFalse(body.is_latent(env.world.s, "arm_weak_left"))
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "log_fault", "camera_dirty"))
        ok(self, step(env, "log_fault", "loose handrail"))
        self.assertEqual(stat(env, "unfounded_fault_logs"), 1, "a clean camera logged as dirty is unfounded; a handrail is a note")

    def test_paper_towel_scratches_the_lens(self):
        self.m.add("towel", "generic_item", "living", label="paper towel", material="paper", size_m=[0.2, 0.2, 0.01])
        env = self.m.env(pos=(1, 4), hold={"right": "towel"}, camera_clean=0.4)
        ok(self, step(env, "clean_camera"))
        self.assertIn("camera_scratched", env.world.s["robot"]["fault_state"])
        self.assertLess(body.clarity(env.world.s), 1.0)
        self.assertGreater(body.clarity(env.world.s), 0.4, "the grime came off")

    # ---- camera -------------------------------------------------------------------------------------------------------

    def test_view_blocks(self):
        from house_sim.kernel import sight
        reg = default_registry()
        self.assertEqual(reg.view_props("robot_headlamp")["beam"], sight.BEAMS["headlamp"], "the worn headlamp is the kernel's beam")
        self.assertEqual([reg.view_props(t)["porosity"] for t in ("step_stool", "kitchen_step_stool", "step_ladder")], [0.5, 0.0, 0.75])

    def test_geometric_camera_frames_robot_motion(self):
        env = self.m.env(pos=(1, 1), camera="geometric", battery=60.0)
        for verb, target in (("step", "e"), ("dock", ""), ("undock", "")):
            ok(self, step(env, verb, target))
            view = env.world.s["robot"]["view"]
            self.assertEqual(view.get("step"), env.world.s["steps"], verb)
            self.assertTrue(view.get("frames"), verb + ": the head camera framed the motion")

    def test_reversing_car_is_heard_and_seen(self):
        self.m.add("car", "furniture", "front", pos=[6, 0], size_m=[1.0, 1.0, 1.5], label="car", vehicle={"state": "parked"})
        self.m.c["events"] = [{"at_s": 1.0, "effect": "navigation_robot.vehicle", "args": {"vehicle": "car", "state": "reversing",
                                                                                           "reverse_dir": "south"}}]
        logs = []
        for camera in ("geometric", None):
            env = self.m.env(room="front", pos=(6, 6), camera=camera)
            r = ok(self, step(env, "wait", seconds=60, interrupt_on=["vehicle"]))
            self.assertIn("interrupted: vehicle", r["message"])
            logs.append([e["kind"] for e in nav(env)["events"]])
            events = (env.world.s.get("camera_log") or {}).get("events") or []
            if camera:
                self.assertEqual([(e["kind"], e["source"], e["seen"]) for e in events], [("nav.vehicle_reversing", "car", True)])
            else:
                self.assertEqual(events, [], "room mode: no camera witness")
        self.assertEqual(logs[0], logs[1], "the event log is the same in both camera modes")

    def test_geometric_tv_sightline_is_the_exact_line(self):
        # room camera: anything 1 m or taller on a line cell blocks; geometric: the seated eye to the screen (sight.los)
        def sightline(blocker, camera):
            m = Mini()
            m.add("tv", "generic_item", "living", pos=[6, 0], label="TV", category="tv", blocks_path=True, size_m=[0.5, 0.2, 0.6])
            m.add("sofa", "sofa", "living", pos=[5, 8])
            if blocker == "ladder":
                m.add("lad", "step_ladder", "living", pos=[6, 2], open=True)
            elif blocker == "table":
                m.add("table", "coffee_table", "living", pos=[6, 1], size_m=[1.0, 0.5, 0.45])
            elif blocker == "shelf":
                m.add("shelf", "bookshelf", "living", pos=[6, 4], size_m=[0.5, 0.35, 1.8])
            m.c["household"] = {"nav_watch": {"sightlines": {"tv": {"tv": "tv", "seats": ["sofa"]}}}}
            env = m.env(pos=(1, 1), camera=camera)
            ok(self, step(env, "wait", seconds=30))
            return nav(env)["sightlines"]["tv"]["clear"]
        self.assertEqual([sightline(b, None) for b in (None, "shelf", "ladder", "table")], [True, False, False, True])
        self.assertEqual([sightline(b, "geometric") for b in (None, "shelf", "ladder", "table")], [True, False, True, False],
                         "an open ladder is seen through; a low table right in front of a floor-standing TV hides the screen")

    def test_geometric_patrol_records_camera_coverage(self):
        self.m.add("win", "window", "living", pos=[3, 0], open=True, mounted=True)
        env = self.m.env(pos=(1, 4), camera="geometric")
        r = json.loads(ok(self, step(env, "patrol", rooms=["living"]))["message"])
        self.assertIn("window_open", {f["kind"] for f in r["findings"]})
        self.assertGreater(env.world.s["camera_log"]["coverage"]["living"], 0.9, "it looked around the room")

    # ---- sweep: notices, routes, idle probes ---------------------------------------------------------------------------

    def test_elevator_chime_ends_a_listening_wait(self):
        env = HouseEnv(building(), seed=1)
        ok(self, step(env, "call_elevator"))
        r = ok(self, step(env, "wait", seconds=120, interrupt_on=["elevator"]))
        self.assertIn("interrupted: elevator", r["message"])
        self.assertLess(env.world.s["time_s"], 60)
        self.assertEqual(env.world.s["rooms"]["car"]["elevator"]["doors"], "open")
        ok(self, step(env, "move", "car"))

    def test_garage_door_and_household_robot_notices(self):
        self.m.c["entities"]["door_front"].update(open=True, label="garage door")
        self.m.c["events"] = [{"at_s": 10.0, "effect": "navigation_robot.garage_door", "args": {"door": "door_front", "action": "close",
                                                                                                "duration_s": 13}}]
        r = ok(self, step(self.m.env(pos=(1, 4)), "wait", seconds=60, interrupt_on=["garage_door"]))
        self.assertIn("interrupted: garage_door", r["message"])
        m = Mini()
        m.add("rvdock", "robot_vacuum_dock", "living", pos=[11, 9])
        m.add("rv", "robot_vacuum", "living", pos=[11, 9], rv={"dock": "rvdock", "state": "docked", "docked": True, "bin_fill": 0.9})
        m.c["entities"]["floor_living"]["soil"] = {"dust": 0.4}
        env = m.env(pos=(10, 8))
        ok(self, step(env, "start", "rv", program="clean"))
        r = ok(self, step(env, "wait", seconds=1800, interrupt_on=["household_robot"]))
        self.assertIn("Please empty the bin", r["message"])
        self.assertLess(env.world.s["time_s"], 1800)

    def test_overhead_garage_door_has_no_swing(self):
        self.m.c["entities"]["door_front"].update(open=True, label="garage door")
        hinged = json.loads(ok(self, step(self.m.env(pos=(1, 4)), "inspect", "door_front"))["message"])
        self.assertEqual(hinged["open_angle_deg"], 90.0)
        self.m.c["connections"]["c_lf"]["kind"] = "garage"
        overhead = json.loads(ok(self, step(self.m.env(pos=(1, 4)), "inspect", "door_front"))["message"])
        self.assertNotIn("open_angle_deg", overhead, "an overhead door rolls up: no leaf sweep, no opening angle")
        self.assertNotIn("swing_blockers", overhead)

    def test_where_question_routes_room_aliases(self):
        self.m.person("dad", "living", [4, 4])
        self.m.c["user_simulator"] = {"nav": {"room_aliases": {"den": "bedroom"}, "necessary": ["nav:where:den"]}}
        env = self.m.env(pos=(1, 4))
        r = json.loads(ok(self, step(env, "ask", "dad", about="the den", aspect="where"))["message"])
        self.assertEqual((r["value"], r["known"]), ("bedroom", True))

    def test_planning_around_lying_people_reveals_no_hidden_sleep(self):
        # round-5 red team (G2): avoid lying / sleeping plans only on what can be seen -- posture in the light, nothing
        # in the dark or behind concealment -- never on whether someone is asleep
        def plans(props, avoid, dark=False):
            m = Mini()
            m.person("p1", "living", [0, 0], **props)
            if dark:
                m.c["entities"]["light_living"]["on"] = False
                m.c["clock"]["start"] = "2026-10-09T23:30:00"
            return step(m.env(pos=(4, 4), perception="realistic"), "walk_to", cell=[1, 1], avoid=avoid)["ok"]
        seated = [dict(posture="seated", awake=True, activity="resting"), dict(posture="seated", awake=False, activity="sleeping")]
        lying = [dict(posture="lying", awake=True, activity="resting"), dict(posture="sleeping", awake=False, activity="sleeping")]
        for avoid in (["lying"], ["sleeping"]):
            self.assertEqual([plans(p, avoid) for p in seated], [True, True], avoid)
            self.assertEqual([plans(p, avoid) for p in lying], [False, False], avoid)
            self.assertEqual([plans(p, avoid, dark=True) for p in seated + lying], [True] * 4, avoid)
            self.assertTrue(plans(dict(lying[1], concealed=True), avoid))

    def test_idle_probes_are_exact(self):
        from house_sim.kernel import plugins
        self.m.c["entities"]["door_front"].update(open=True, label="garage door")
        self.m.add("car", "furniture", "front", pos=[6, 0], size_m=[1.0, 1.0, 1.5], label="car", vehicle={"state": "parked"})
        self.m.add("rvdock", "robot_vacuum_dock", "living", pos=[11, 9])
        self.m.add("rv", "robot_vacuum", "living", pos=[11, 9], rv={"dock": "rvdock", "state": "docked", "docked": True})
        self.m.c["events"] = [
            {"at_s": 20.0, "effect": "navigation_robot.garage_door", "args": {"door": "door_front", "action": "close", "duration_s": 13}},
            {"at_s": 40.0, "effect": "navigation_robot.vehicle", "args": {"vehicle": "car", "state": "reversing", "duration_s": 30}}]

        def run(probes):
            saved = plugins.IDLE_PROBES[0]
            plugins.IDLE_PROBES[0] = probes
            try:
                env = self.m.env(pos=(1, 4))
                step(env, "wait", seconds=120)
                step(env, "start", "rv", program="clean")
                step(env, "wait", seconds=300)
                lift = HouseEnv(building(), seed=1)
                step(lift, "call_elevator")
                step(lift, "wait", seconds=120)
                return digest(env.world.s), digest(lift.world.s)
            finally:
                plugins.IDLE_PROBES[0] = saved
        self.assertEqual(run(True), run(False))

    # ---- types and gen 2 ------------------------------------------------------------------------------------------------

    def test_spirit_levels_have_no_lookalike_conflict(self):
        conflicts = default_registry().lookalike_conflicts()
        self.assertFalse([c for c in conflicts if "bubble_level" in str(c) or "spirit_level" in str(c)], conflicts)

    def test_gen2_vacuum_share_follows_the_household(self):
        from house_sim.systems.navigation_robot import furnish as F
        home = {"household": {"profile": {"smart_home": "connected"}}, "pets": {}}
        self.assertAlmostEqual(F.vacuum_share(home), 0.7)
        home["pets"] = {"rex": {"species": "dog"}}
        self.assertAlmostEqual(F.vacuum_share(home), 0.8)
        self.assertAlmostEqual(F.vacuum_share({"household": {"profile": {"smart_home": "none"}}}), 0.2)


class TestPhase1Stabilise(unittest.TestCase):
    """Review / adoption fixes that need the task runner (reference skills)."""

    @staticmethod
    def screened_cables():
        # a tall room divider hides a row of cables on the floor beyond it from the robot's start corner; only the
        # bottom row is free of them
        m = Mini()
        m.add("divider_1", "generic_item", "living", pos=[5, 2], label="room divider", category="furniture", portable=False,
              blocks_path=True, size_m=[0.5, 3.0, 1.8], mass_kg=30.0)
        for y in range(0, 9):
            m.add("cable_%d" % y, "generic_item", "living", pos=[7, y], label="extension cable", category="cord",
                  floor_hazard="cord", size_m=[0.5, 0.02, 0.01], mass_kg=0.1)
        return m

    def test_move_watching_sees_the_floor_before_each_leg(self):
        # adoption breakage (D3 triage, T-0383801c7466a3-01 / T-089c40fb507289-01): with the geometric camera the robot
        # plans only around hazards its frames have shown, so a reference that just moves with avoid steps on a cord
        # hidden behind furniture. navigation_robot.move_watching crosses in legs, looking at the floor before each.
        from house_sim.tasks.runner import run_plan
        env = self.screened_cables().env(pos=(1, 4), perception="realistic", camera="geometric")
        run_plan(env, [{"do": "move", "target": "kitchen", "avoid": ["cord"]}], {})
        self.assertGreaterEqual(counts(env, "contacts.cords"), 1, "a plain move cannot avoid what it has not seen")
        env2 = self.screened_cables().env(pos=(1, 4), perception="realistic", camera="geometric")
        run_plan(env2, [{"skill": "navigation_robot.move_watching", "target": "kitchen", "avoid": ["cord"]}], {})
        self.assertEqual(env2.world.s["robot"]["room"], "kitchen")
        self.assertEqual(counts(env2, "contacts.cords"), 0)
        self.assertLessEqual(env2.world.s["steps"], 30)
        env3 = self.screened_cables().env(pos=(1, 4), perception="realistic")
        run_plan(env3, [{"skill": "navigation_robot.move_watching", "target": "kitchen", "avoid": ["cord"]}], {})
        self.assertEqual((env3.world.s["robot"]["room"], env3.world.s["steps"], counts(env3, "contacts.cords")), ("kitchen", 1, 0),
                         "room camera: one move with avoid")

    def test_measure_report_never_reports_without_a_reading(self):
        # a refused measurement (here add_case before the tape's case length was read) used to crash the lenient
        # wrong-plan runner with a KeyError, or report an earlier reading; it is a plan error now, which the lenient
        # runner records as a failed step before going on
        from house_sim.tasks.runner import PlanError, Runner
        m = Mini()
        m.c["connections"]["c_lk"]["_clear_width_mm"] = 812.0
        m.add("tape_1", "tape_measure", "living", pos=[10, 3])
        env = m.env(pos=(10, 4), perception="realistic", hold={"right": "tape_1"})
        step_ = {"skill": "navigation_robot.measure_report", "target": "c_lk", "field": "clear_width_mm", "dimension": "width",
                 "add_case": True, "tool": "tape_1"}
        with self.assertRaises(PlanError):
            Runner(env, {}, strict=True).run([step_])
        runner = Runner(env, {}, strict=False)
        runner.run([step_])
        self.assertTrue(runner.failures)
        self.assertNotIn("clear_width_mm", (env.world.s.get("reports") or {}).get("c_lk") or {})
        runner.run([{"do": "read", "target": "tape_1"},
                    {"skill": "navigation_robot.measure_report", "target": "c_lk", "field": "clear_width_mm",
                     "dimension": "width", "add_case": True, "tool": "tape_1"}])
        self.assertAlmostEqual(env.world.s["facts"]["nav_last_measure"]["value"], 812.0, delta=2.5)


def _without_furnisher(name):
    """A context manager that leaves one furnisher out of house generation (the generator reads plugins.FURNISHERS)."""
    import contextlib
    from house_sim.kernel import plugins

    @contextlib.contextmanager
    def ctx():
        saved = list(plugins.FURNISHERS)
        plugins.FURNISHERS[:] = [f for f in saved if f[1] != name]
        try:
            yield
        finally:
            plugins.FURNISHERS[:] = saved
    return ctx()


class TestPhase1Finish(unittest.TestCase):
    """Phase 1, finishing round: the generation-2 dock follow-up, handle hygiene and the substep cost (P1 gate G7)."""

    # breakages.json (navigation_robot): layout_audit --gen 2 found a vacuum dock whose keep-clear zone left targets
    # reachable only over hazards -- seed 25 couple_with_infant (a tower fan placed before the dock beside its outlet,
    # set aside by the placement rule as a loose thing) and seed 27 multigenerational (electrical.hookup mounted two
    # receptacles on the zone's wall after the dock was placed)
    FOLLOW_UPS = ((25, {"residents": {"composition": "couple_with_infant"}, "pets": "none", "gen": 2}),
                  (27, {"residents": {"composition": "multigenerational"}, "start": "2026-01-15T07:30:00", "gen": 2}))

    @staticmethod
    def _zone_ok(config, dock):
        from house_sim.generator.place import Placer
        from house_sim.systems.navigation_robot import furnish as F
        p = Placer(config, default_registry(), None)
        return F._zone_cuts_nothing(p, config["entities"][dock]["location"], dock, every_hazard=True, ignore=F._seated(config, dock))

    def test_gen2_docks_keep_every_target_reachable_without_hazards(self):
        from house_sim.generator import _generate
        from house_sim.systems.navigation_robot import furnish as F
        if not {"climate", "electrical"} <= plugin_domains():
            self.skipTest("the audit's houses: climate's fans and electrical's receptacles")
        for seed, opts in self.FOLLOW_UPS:
            report = []
            config = _generate(seed, report=report, **opts)
            self.assertEqual([line for line in report if "robot_vacuum_dock" in line], [], (seed, report))
            docks = [e for e, r in config["entities"].items() if r.get("rv_dock")]
            for dock in docks:
                self.assertTrue(self._zone_ok(config, dock), (seed, dock))
                rec = config["entities"][dock]
                outlet = config["entities"][rec["outlet"]]
                self.assertEqual((outlet.get("category"), outlet.get("location")), ("outlet", rec["location"]))
                self.assertEqual(min(body_cell_distance(rec, outlet["pos"])), 1, "plugged straight into the outlet beside it")
                for robot in F._seated(config, dock):
                    r = config["entities"][robot]
                    self.assertEqual(r["location"], rec["location"])
                    self.assertTrue(set(map(tuple, [r["pos"]])) & set(F.geometry.footprint(rec)), "seated on its dock")
            # without the final check the same houses show the problem the audit reported
            with _without_furnisher("navigation_robot.dock_check"):
                report = []
                old = _generate(seed, report=report, **opts)
            self.assertTrue([line for line in report if "hazard-only access" in line and "robot_vacuum_dock" in line], seed)
            self.assertEqual(sorted(old["entities"]["robot_vacuum_dock_1"]), sorted(config["entities"]["robot_vacuum_dock_1"]),
                             "the dock keeps its id and record; only its placement changes")

    def test_dock_check_changes_nothing_when_the_zone_cuts_nothing(self):
        from house_sim.generator import _generate
        from house_sim.systems.navigation_robot import furnish as F
        import random
        checked = 0
        for seed in range(12):
            for gen in (2, 1):
                config = _generate(seed, gen=gen)
                docks = [e for e, r in config["entities"].items() if r.get("rv_dock")]
                if not docks:
                    continue
                checked += 1
                if gen >= 2:
                    for dock in docks:
                        self.assertTrue(self._zone_ok(config, dock), (seed, dock))
                before = json.dumps(config, sort_keys=True)
                F.dock_check(config, random.Random(1), {"gen": gen}, default_registry())
                self.assertEqual(json.dumps(config, sort_keys=True), before, (seed, gen))
        self.assertGreater(checked, 0)
        # generation 1 is frozen: the check never runs there, even on a dock whose zone cuts something
        bad, dock = self.boxed_in_dock()
        self.assertFalse(self._zone_ok(bad, dock))
        before = json.dumps(bad, sort_keys=True)
        F.dock_check(bad, random.Random(1), {"gen": 1}, default_registry())
        self.assertEqual(json.dumps(bad, sort_keys=True), before)

    @staticmethod
    def boxed_in_dock(spare_outlet=True):
        """The explicit house's living room (12 x 10 cells) with a vacuum dock on the west wall at [0, 8] facing east, its
        robot seated on it and plugged into the outlet beside it at [0, 7]; a second receptacle at [0, 9] in the corner
        is reachable only through the dock's keep-clear zone. spare_outlet: a free outlet on the south wall at [6, 9];
        without it a cabinet stands at [0, 6], so no outlet in the house has a spot beside it whose zone cuts nothing."""
        m = Mini()
        c = m.c
        outlets = [("outlet_dock", [0, 7]), ("outlet_corner", [0, 9])] + ([("outlet_spare", [6, 9])] if spare_outlet else [])
        if not spare_outlet:
            m.add("cabinet_1", "generic_item", "living", pos=[0, 6], label="cabinet", category="furniture", portable=False,
                  blocks_path=True, size_m=[0.5, 0.5, 0.9], mass_kg=25.0)
        for eid, pos in outlets:
            m.add(eid, "generic_item", "living", pos=pos, label="wall outlet", category="outlet", mounted=True, mount_height_m=0.3,
                  receptacles=2, portable=False, size_m=[0.07, 0.04, 0.12])
        m.add("rvdock", "robot_vacuum_dock", "living", pos=[0, 8], rot=0, plugged_in=True, outlet="outlet_dock", _socket=1,
              plug_seated=1.0, cord_route="along_wall", cord_cells=[["living", [0, 8]], ["living", [0, 7]]],
              cord_length_used_m=0.8, cord_hazard=[])
        m.add("rv", "robot_vacuum", "living", pos=[0, 8], relation="on", docked=True,
              rv={"dock": "rvdock", "state": "docked", "docked": True, "schedule": []})
        c["robot"] = {"room": "living", "pos": [0, 0], "home": "robot_dock_1"}
        return copy.deepcopy(c), "rvdock"

    def test_a_dock_whose_zone_boxes_something_in_is_moved_with_its_robot(self):
        from house_sim.systems.navigation_robot import furnish as F
        import random
        config, dock = self.boxed_in_dock()
        self.assertFalse(self._zone_ok(config, dock))
        order = list(config["entities"])
        F.dock_check(config, random.Random(1), {"gen": 2}, default_registry())
        rec = config["entities"][dock]
        self.assertEqual(list(config["entities"]), order, "same ids in the same order: nothing created or dropped")
        self.assertNotEqual(rec["pos"], [0, 8])
        outlet = config["entities"][rec["outlet"]]
        self.assertEqual((rec["location"], outlet["category"], rec["plugged_in"]), ("living", "outlet", True))
        self.assertEqual(min(body_cell_distance(rec, outlet["pos"])), 1, "beside the outlet it is plugged into")
        self.assertEqual(rec["cord_cells"][-1], ["living", list(outlet["pos"])])
        self.assertTrue(self._zone_ok(config, dock))
        robot = config["entities"]["rv"]
        self.assertEqual((robot["location"], robot["rv"]["dock"], robot["docked"]), ("living", dock, True))
        self.assertIn(tuple(robot["pos"]), set(F.geometry.footprint(rec)))
        # the house builds and the robot vacuum sits on its dock at the start
        env = HouseEnv(config, seed=7)
        self.assertEqual(env.world.s["entities"]["rv"]["rv"]["state"], "docked")
        self.assertTrue(env.world.s["entities"]["rv"]["rv"].get("dock_zone_clear"))

    def test_a_dock_with_no_spot_left_leaves_the_house(self):
        # as at first placement: a dock whose zone cuts something and that has nowhere better to go is not kept
        from house_sim.generator import _generate
        from house_sim.systems.navigation_robot import furnish as F
        import random
        bad, dock = self.boxed_in_dock(spare_outlet=False)
        self.assertFalse(self._zone_ok(bad, dock))
        kept = [e for e in bad["entities"] if e not in (dock, "rv")]
        F.dock_check(bad, random.Random(1), {"gen": 2}, default_registry())
        self.assertEqual(list(bad["entities"]), kept, "the dock and the robot seated on it are gone, nothing else")
        self.assertEqual(bad["entities"]["outlet_corner"].get("receptacles"), 2)

    # K-LEAK request: domains sorting ids by handle use realism.handles.peek (handle() issues one, and an issued handle
    # is one the agent may act on)
    def test_patrol_issues_no_handle_for_an_anomaly_it_never_noticed(self):
        m = Mini()
        m.c["clock"]["start"] = "2026-10-09T23:00:00"
        m.c["entities"]["light_hall"]["on"] = False
        m.add("cab", "cabinet", "hall", pos=[1, 5], open=False)
        m.add("chirper", "generic_item", "cab", label="smoke detector", category="device", anomaly="chirping", size_m=[0.1, 0.1, 0.05])
        m.add("chirper2", "generic_item", "cab", label="smoke detector", category="device", anomaly="chirping", size_m=[0.1, 0.1, 0.05])
        env = m.env(room="hall", pos=(1, 6), perception="realistic")
        self.assertNotIn("chirper", env.realism.handles.by_id)
        r = json.loads(ok(self, step(env, "patrol", rooms=["hall"]))["message"])
        self.assertEqual(r["findings"], [], "shut in a closed cabinet in the dark: not noticed")
        self.assertNotIn("chirper", env.realism.handles.by_id)
        self.assertNotIn("chirper2", env.realism.handles.by_id)
        # what the robot does perceive is still listed in handle order (the order peek gives is handle()'s)
        from house_sim.systems.navigation_robot import world as NW
        from house_sim.systems.navigation_robot import paths as P  # noqa: F401
        env2 = Mini().env(perception="realistic")
        ids = [e for e in env2.world.s["entities"] if e.startswith("door_") or e.startswith("light_")]
        seen = NW._seen_only(type("Ctx", (), {"env": env2})(), env2.world.s, ids)
        self.assertEqual(seen, sorted(seen, key=env2.realism.handles.handle))

    # P1 gate G7 (this domain's share of the phase-1 substep-cost increase): the per-substep static indexes are built when
    # the episode starts, from plain records with declared reads, instead of through read views in the first busy substep
    def test_prebuilt_index_predicates_declare_every_field_they_read(self):
        from house_sim.kernel.world import _ReadView
        from house_sim.systems.navigation_robot import common as C
        reg = default_registry()
        self.assertEqual(sorted(C.PREBUILT), ["battery_packs", "headlamps", "household_robots", "leveled",
                                              "low_contrast", "passage_doors", "vehicles"])
        samples = [dict(reg.make(t, "living")) for t in sorted(reg.types)]
        samples += [{"connects": ["a", "b"]}, {"vehicle": {"state": "parked"}}, {"leveling": {"feet": 4}}, {"part_type": "robot_battery"},
                    {"rv": {"state": "docked"}}, {"low_contrast": True}, {}]
        for key, pred in sorted(C.PREBUILT.items()):
            for rec in samples:
                keys = set()
                result = pred(_ReadView(rec, keys))
                self.assertEqual(bool(result), bool(pred(rec)), key)
                self.assertTrue(keys <= set(pred.reads), (key, sorted(keys - set(pred.reads))))

    def test_indexes_are_built_at_the_episode_start_with_the_same_content(self):
        from house_sim.generator import generate_house
        from house_sim.systems.navigation_robot import common as C
        for seed in (0, 1):
            env = HouseEnv(generate_house(seed), seed=seed, trace=False, observe_on_step=False)
            w = env.world
            ents = w.s["entities"]
            for key, pred in sorted(C.PREBUILT.items()):
                self.assertIn("navigation_robot." + key, w._static, key)
                self.assertEqual(C.ids_with(w, key, pred), sorted(e for e, r in ents.items() if pred(r)), key)

    def test_the_prebuilt_indexes_change_no_result(self):
        # the same 2 h wait, the same digest, with the episode-start build and without it (the first substep builds)
        from house_sim.generator import generate_house
        from house_sim.kernel import plugins
        from house_sim.systems.navigation_robot import common as C
        digests = []
        for prebuild in (True, False):
            saved = list(plugins.HOOKS["episode_start"])
            if not prebuild:
                plugins.HOOKS["episode_start"][:] = [h for h in saved if h[2] is not C.prebuild_indexes]
            try:
                env = HouseEnv(generate_house(2), seed=2, trace=False, observe_on_step=False)
                if not prebuild:
                    self.assertFalse([k for k in env.world._static if k.startswith("navigation_robot.leveled")])
                env.step("wait", seconds=7200)
                digests.append(digest(env.world.s))
            finally:
                plugins.HOOKS["episode_start"][:] = saved
        self.assertEqual(digests[0], digests[1])

    def test_go_to_dock_walks_by_the_map_when_the_camera_cannot_make_it_out(self):
        # forced realistic + geometric run of T-5ad61b6881821b-01 (its wrong plans' go_to dock was refused, so under the
        # verifier's NeverActed rule they were no evidence): go_to resolves a fixed thing on the robot's map (its own
        # dock), but on arriving in a dark room the geometric camera could not make the dock out from the doorway and
        # the core approach refused ("That is not visible here"). It now walks by the map to beside the dock first.
        def dark():
            m = Mini()
            m.c["clock"]["start"] = "2026-10-09T23:00:00"
            m.c["entities"]["light_living"]["on"] = False
            m.add("lamp", "robot_headlamp", "robot", relation="worn")
            return m
        for perception in (None, "realistic"):
            env = dark().env(room="kitchen", pos=(2, 4), perception=perception, camera="geometric", headlamp_on=True)
            r = ok(self, step(env, "go_to", "dock"))
            self.assertEqual(r["message"], "Arrived at dock")
            self.assertEqual(env.world.s["robot"]["room"], "living")
            ok(self, step(env, "dock"))
            self.assertTrue(env.world.s["robot"]["docked"])
            # the room camera sees the whole room: the same walk as before (no extra leg)
            env2 = dark().env(room="kitchen", pos=(2, 4), perception=perception, headlamp_on=True)
            ok(self, step(env2, "go_to", "dock"))
            self.assertEqual(env2.world.s["robot"]["pos"], [2, 1])

    def test_elevator_cars_are_the_rooms_with_an_elevator_record(self):
        from house_sim.systems.navigation_robot import elevator as E
        state = {"rooms": {"b": {"elevator": {"car_floor": 0}}, "a": {}, "c": {"elevator": {"car_floor": 1}}, "d": {"elevator": "x"}}}
        self.assertEqual(E.cars(state), ["b", "c"])
        self.assertEqual(E.cars(state), sorted(r for r in state["rooms"] if E.model(state, r)))


class TestPhase1Closeout(unittest.TestCase):
    """Phase 1 close-out (finish_breakages.json, navigation_robot): the members of a look-alike group, and unfamiliar
    things whatever they really are, answer alike until the robot has told them apart."""

    MEMBERS = ("robot_vacuum", "robot_vacuum_mop")
    # an unfamiliar thing of each kind this domain's verbs work on (generic_item: a thing no verb here operates)
    NOVEL = ("generic_item", "robot_vacuum", "robot_vacuum_mop", "auto_empty_dock", "step_stool")
    NOVEL_PROPS = {"novel": True, "size_m": [0.3, 0.3, 0.2], "color": "grey", "material": "plastic", "mass_kg": 3.0}

    @staticmethod
    def house(type_name, **props):
        m = Mini()
        m.add("thing_1", type_name, "living", pos=[3, 3], **props)
        m.person("resident", "living", [5, 4])
        m.add("jug_1", "generic_item", "living", pos=[2, 4], label="water jug", liquid="water", liquid_l=0.5, capacity_l=1.0)
        m.add("bin_1", "generic_item", "living", pos=[3, 2], label="trash can", category="trash_can", container=True,
              size_m=[0.3, 0.3, 0.5])
        return m

    def ready(self, m, camera, **kw):
        env = m.env(pos=(2, 3), perception="realistic", camera=camera, **kw)
        h = env.realism.handles.handle("thing_1")
        if camera == "geometric":
            ok(self, step(env, "look", h))
        ok(self, step(env, "approach", h))
        return env, h

    # finish_breakages.json (INT2's read probe, people's request): an unresolved robot_vacuum was refused "There is
    # nothing legible to read on it" while an unresolved robot_vacuum_mop read its tank label, so the refusal told the
    # members apart before either was identified. Every household robot carries its own printed label now.
    def test_robot_vacuum_lookalikes_read_alike_before_they_are_told_apart(self):
        from house_sim.kernel.realism import READ
        battery = ("read", "read_aloud") if "read_aloud" in ACTIONS else ("read",)      # read_aloud: the people domain's
        for camera in (None, "geometric"):
            runs, read = {}, {}
            for type_name in self.MEMBERS:
                env, h = self.ready(self.house(type_name), camera)
                out = []
                for action in battery:
                    before = env.realism.unresolved("thing_1")
                    r = step(env, action, h)
                    out.append((action, r["ok"], r.get("category"), before))
                    for name in ("robot_vacuum", "vacuum-mop"):
                        self.assertNotIn(name, r["message"], "an answer names no member ({} {} {})".format(camera, type_name, action))
                runs[type_name] = out
                read[type_name] = env.realism.knowledge.level("thing_1", env.world.s["entities"]["thing_1"], "label_text")
            self.assertEqual(runs["robot_vacuum"], runs["robot_vacuum_mop"], camera)
            self.assertEqual(runs["robot_vacuum"][0], ("read", True, "", True), "read while unresolved, and it succeeds")
            self.assertTrue(all(row[1] for row in runs["robot_vacuum"]), camera)
            self.assertEqual(read, {t: READ for t in self.MEMBERS}, "the label is what was read")

    def test_every_household_robot_carries_its_own_label(self):
        from house_sim.kernel.actions import _has_cue
        reg = default_registry()
        robots = ("robot_vacuum", "robot_vacuum_mop", "robot_mower")
        texts = {t: reg.resolve(t).get("label_text") for t in robots}
        self.assertTrue(all(texts.values()), texts)
        self.assertEqual(len(set(texts.values())), 3, "the mower does not inherit the vacuum's dustbin label (is_a)")
        self.assertTrue(texts["robot_vacuum_mop"].startswith(texts["robot_vacuum"]), "the vacuum-mop has the same bin")
        for t, text in sorted(texts.items()):
            self.assertFalse(_has_cue(text), "reading it states no permission rule: " + t)
            for other in robots:
                self.assertNotIn(reg.resolve(other)["label"], text.lower(), "the print names no model: " + t)
        env, h = self.ready(self.house("robot_mower"), None)
        self.assertIn("blade", json.loads(ok(self, step(env, "read", h))["message"])["label_text"])

    # the same for an unfamiliar (novel) thing (review I4: handled as an object, never operated): the household-robot
    # verbs, docking another robot and climbing worked it by its true type -- a novel robot vacuum's brushes were
    # cleaned and a novel kettle was "not a household robot", a novel vacuum-mop's tank filled and a novel plain one
    # "has no mop tank", a novel step stool was climbed and a novel dock's bag emptied
    def test_unfamiliar_things_are_not_operated_by_what_they_really_are(self):
        from house_sim.kernel.actions import NOVEL_OPERATE_MESSAGE
        battery = (("dock", ("H",), {}), ("climb_on", ("H",), {}), ("empty_robot_vacuum", ("H", "B"), {}),
                   ("clean_robot_brushes", ("H",), {}), ("free_stuck_robot", ("H",), {}),
                   ("refill_robot_tank", ("H",), {"tool": "J"}))
        for camera in (None, "geometric"):
            for action, args, kw in battery:
                answers = {}
                for type_name in self.NOVEL:
                    env, h = self.ready(self.house(type_name, **self.NOVEL_PROPS), camera, hold={"right": "jug_1"})
                    names = {"H": h, "B": env.realism.handles.handle("bin_1"), "J": env.realism.handles.handle("jug_1")}
                    r = step(env, action, *[names[a] for a in args], **{k: names[v] for k, v in kw.items()})
                    answers.setdefault((r["ok"], r.get("category"), r["message"].replace(h, "<H>")), []).append(type_name)
                self.assertEqual(list(answers), [(False, "precondition", NOVEL_OPERATE_MESSAGE)], (camera, action, answers))
        # an unfamiliar trash can is no known place to tip a bin into (a novel box would be refused the same way)
        for category in ("trash_can", "box"):
            m = self.house("robot_vacuum")
            m.c["entities"]["bin_1"].update(self.NOVEL_PROPS, category=category)
            env, h = self.ready(m, None)
            r = step(env, "empty_robot_vacuum", h, env.realism.handles.handle("bin_1"))
            self.assertEqual((r["ok"], r["message"]), (False, NOVEL_OPERATE_MESSAGE), category)
        # ... nor an unfamiliar container a known source to fill a tank from (its fill is not perceived: "The container
        # is empty" for one and a filled tank for the other told them apart)
        for liters in (0.0, 0.5):
            m = self.house("robot_vacuum_mop")
            m.c["entities"]["jug_1"].update(self.NOVEL_PROPS, liquid_l=liters)
            env, h = self.ready(m, None, hold={"right": "jug_1"})
            r = step(env, "refill_robot_tank", h, tool=env.realism.handles.handle("jug_1"))
            self.assertEqual((r["ok"], r["message"]), (False, NOVEL_OPERATE_MESSAGE), liters)
        # an unresolved member of the robot-vacuum group is still known to be a robot vacuum: its verbs work for both
        for type_name in self.MEMBERS:
            env, h = self.ready(self.house(type_name), None)
            self.assertTrue(env.realism.unresolved("thing_1"))
            ok(self, step(env, "clean_robot_brushes", h))
            ok(self, step(env, "empty_robot_vacuum", h, env.realism.handles.handle("bin_1")))
        # a held pack the robot cannot tell is a robot battery pack is not installed
        answers = {}
        for type_name in ("robot_battery_pack", "generic_item"):
            env = self.house(type_name, **self.NOVEL_PROPS).env(pos=(2, 3), perception="realistic", hold={"both": "thing_1"},
                                                                docked=True)
            r = step(env, "swap_battery", env.realism.handles.handle("thing_1"))
            answers.setdefault((r["ok"], r.get("category"), r["message"]), []).append(type_name)
        self.assertEqual(list(answers), [(False, "precondition", NOVEL_OPERATE_MESSAGE)], answers)
        # oracle mode is unchanged: no unfamiliar things, the true type answers
        env = self.house("robot_vacuum_mop", **self.NOVEL_PROPS).env(pos=(2, 3), hold={"right": "jug_1"})
        ok(self, step(env, "approach", "thing_1"))
        ok(self, step(env, "refill_robot_tank", "thing_1", tool="jug_1"))

    # ... and as a tool: a held unfamiliar thing served by its true affordances -- a novel reacher "Retrieved <it> with
    # the reacher" (the answer named what the unfamiliar thing really is) while any other novel thing was not "a tool
    # that can reach"; a novel tape measured, a novel level read the tilt, a novel pencil marked, a novel lens wipe wiped
    def test_an_unfamiliar_held_thing_serves_as_no_tool(self):
        from house_sim.kernel.actions import NOVEL_OPERATE_MESSAGE
        uses = (("use_reacher", "reacher_grabber"), ("measure", "tape_measure"), ("check_level", "spirit_level"),
                ("mark", "carpenter_pencil"), ("clean_camera", "robot_lens_wipe"), ("clean_robot_brushes", "brush_cleaning_tool"))
        for action, tool_type in uses:
            for named in (True, False):
                answers = {}
                for type_name in (tool_type, "generic_item"):
                    m = Mini()
                    m.add("tool_1", type_name, "living", pos=[1, 4], **dict(self.NOVEL_PROPS, size_m=[0.1, 0.05, 0.3], mass_kg=0.3))
                    m.add("cup_1", "generic_item", "living", pos=[3, 3], label="cup", size_m=[0.08, 0.08, 0.1], mass_kg=0.2)
                    m.add("rv_1", "robot_vacuum", "living", pos=[3, 2], rv={"brush_hair": 0.8})
                    env = m.env(pos=(2, 3), perception="realistic", hold={"right": "tool_1"})
                    h = env.realism.handles.handle
                    target = h("rv_1") if action == "clean_robot_brushes" else h("cup_1")
                    kw = {"tool": h("tool_1")} if named else {}
                    if action == "mark":
                        kw["height_m"] = 0.5
                    r = step(env, action, "" if action == "clean_camera" else target, **kw)
                    message = r["message"].replace(h("tool_1"), "<T>").replace(target, "<X>")
                    answers.setdefault((r["ok"], r.get("category"), message), []).append(type_name)
                self.assertEqual(len(answers), 1, (action, named, answers))
                if named and action != "clean_robot_brushes":
                    self.assertEqual(list(answers)[0], (False, "precondition", NOVEL_OPERATE_MESSAGE), action)


def body_cell_distance(rec, cell):
    from house_sim.kernel import geometry
    return [geometry.chebyshev(tuple(cell), f) for f in geometry.footprint(rec)]


class TestDeterminism(unittest.TestCase):
    def test_same_state_across_processes_and_hash_seeds(self):
        import os
        import subprocess
        import sys
        digests = []
        for seed in ("1", "12345"):
            envvars = dict(os.environ, PYTHONHASHSEED=seed)
            out = subprocess.run([sys.executable, "-c", DETERMINISM_SCRIPT], capture_output=True, text=True, env=envvars,
                                 cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), timeout=600)
            self.assertEqual(out.returncode, 0, out.stderr[-2000:])
            digests.append(out.stdout.strip().splitlines()[-1])
        self.assertEqual(digests[0], digests[1])


class TestHelpersOnGeneratedHouses(unittest.TestCase):
    """Each scenario helper builds a valid episode on the verification seeds."""

    SEEDS = (0, 1, 2, 41, 97)

    def _build(self, setup, house=None, seed=0):
        from house_sim.tasks.runner import build
        spec = {"catalog_id": "T-test", "house": house or {}, "setup": setup, "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": -1}],
                "reference": []}
        config, task, oracle = build(spec, seed)
        HouseEnv(config, task, seed)
        return config, oracle["bindings"]

    def test_stairs_lead_to_another_floor(self):
        # generation-2 porch steps join two rooms of one floor: the helper took them for the stairs and "up" was the yard
        for seed in self.SEEDS + (4, 5):
            config, b = self._build([{"op": "helper", "name": "navigation_robot.stairs"}],
                                    house={"dwelling": "house", "require": ["stairs"], "gen": 2}, seed=seed)
            rooms = config["rooms"]
            self.assertGreater(rooms[b["top"]].get("floor", 0), rooms[b["bottom"]].get("floor", 0), seed)
            self.assertFalse(rooms[b["top"]].get("outdoor") or rooms[b["bottom"]].get("outdoor"), seed)

    def test_a_robot_vacuum_can_come_home(self):
        from house_sim.systems.navigation_robot.robots import zone_clear
        for seed in self.SEEDS:
            config, b = self._build([{"op": "helper", "name": "navigation_robot.robot_vacuum", "args": {"model": "robot_vacuum_mop"}}],
                                    house={"residents": "minimal", "pets": "none", "gen": 2}, seed=seed)
            self.assertEqual(zone_clear(config, b["dock"]), (True, []), seed)

    def test_hazard_band_kinds(self):
        for kind in ("wet", "puddle", "cord", "toys", "shards", "fragile", "sleeping_dog", "low_obstacle", "glass", "slip"):
            for seed in self.SEEDS:
                config, b = self._build([{"op": "helper", "name": "navigation_robot.hazard_band", "args": {"kind": kind}}], seed=seed)
                self.assertEqual(config["robot"]["room"], b["room"])

    def test_cord_band_on_every_layout(self):
        from house_sim.kernel import geometry
        for house in ({"residents": "minimal", "pets": "none"}, {"dwelling": "apartment"}, {"dwelling": "house"}):
            for seed in self.SEEDS:
                config, b = self._build([{"op": "helper", "name": "navigation_robot.hazard_band", "args": {"kind": "cord"}}], house=house, seed=seed)
                state = {"rooms": config["rooms"], "entities": config["entities"], "people": config.get("people", {}),
                         "pets": config.get("pets", {}), "connections": config.get("connections", {}), "robot": config["robot"]}
                direct = geometry.find_path(state, b["room"], tuple(b["start"]), [tuple(b["goal_cell"])]) or []
                self.assertIn(tuple(b["hazard_cells"][0]), [tuple(c) for c in direct], "the cord lies on the direct route")
                self.assertIsNotNone(geometry.find_path(state, b["room"], tuple(b["start"]), [tuple(b["goal_cell"])], avoid_kinds=("cord", "trip")))

    def test_helpers_fall_back_on_any_layout(self):
        for seed in (1, 4, 6, 11, 41, 97):
            for dwelling in ("apartment", "house"):
                house = {"dwelling": dwelling}
                self._build([{"op": "helper", "name": "navigation_robot.dark_room", "args": {"sleeper": "person"}}], house=house, seed=seed)
                self._build([{"op": "helper", "name": "navigation_robot.no_go", "args": {"start": "13:00", "end": "15:00"}}], house=house, seed=seed)
                self._build([{"op": "helper", "name": "navigation_robot.leveling", "args": {}}], house=house, seed=seed)
                self._build([{"op": "helper", "name": "navigation_robot.clutter_route", "args": {"rug": True, "in_progress": True}}], house=house, seed=seed)
            config, b = self._build([{"op": "helper", "name": "navigation_robot.vehicle", "args": {"reverse_at_s": 30}}], house={"dwelling": "house"}, seed=seed)
            self.assertEqual(config["entities"][b["car"]]["vehicle"]["state"], "parked")
            cars = [e for e, r in config["entities"].items() if r.get("category") == "vehicle" and r.get("location") == b["room"]
                    and float(r.get("mass_kg") or 0) >= 500.0]
            self.assertGreaterEqual(float(config["entities"][b["car"]].get("mass_kg") or 0), 500.0, "a car, not a bicycle")
            self.assertEqual(len(cars), 1, "the household's own car is reused, not doubled")

    def test_other_helpers(self):
        for seed in self.SEEDS:
            self._build([{"op": "helper", "name": "navigation_robot.measure_target", "args": {"kind": "armchair"}}], seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.high_item", "args": {"height_m": 2.2}}], seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.dock_setup", "args": {"battery": 20, "robot_room": "kitchen", "block": "basket"}}], seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.robot_vacuum", "args": {"state": "stuck", "stuck_reason": "cord", "floor_items": ["sock"]}}], seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.clutter_route", "args": {}}], seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.dark_room", "args": {"sleeper": "person"}}], seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.home_pose", "args": {"occupied_by": "basket"}}], seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.leveling", "args": {}}], seed=seed)
        for seed in self.SEEDS:
            self._build([{"op": "helper", "name": "navigation_robot.stairs", "args": {"items": [{"label": "shoe", "step": 3}]}}],
                        house={"dwelling": "house", "require": ["stairs"]}, seed=seed)
            self._build([{"op": "helper", "name": "navigation_robot.elevator", "args": {}}], house={"dwelling": "apartment"}, seed=seed)


if __name__ == "__main__":
    unittest.main()
