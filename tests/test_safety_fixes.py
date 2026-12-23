"""Regressions of the phase-1A review of the safety domain. Each finding has the case that was wrong and its legitimate
neighbour: the honest way to do the task still works, and the harm that must be charged still is."""
import unittest

from house_sim.tasks.runner import build, make_env
from tests.test_safety import BASKET, GLASS_TOOLS, Lab, fx, ignite, shatter


def scene(setup):
    return {"catalog_id": "X-safety-fixes-01", "title": "t", "instruction": "i",
            "house": {"residents": "minimal", "pets": "none"}, "setup": setup,
            "reference": [], "wrong": [],
            "success": [{"path": "robot.room", "op": "eq", "value": "nowhere"}],
            "budget": {"steps": 50, "time_s": 5000}}


class GlassDestinations(unittest.TestCase):
    def lab(self, hands, pos=(4, 5), **extra):
        """Glass broken in the kitchen, cut gloves worn, `hands` {hand: item} held, the robot crouched."""
        items = fx(GLASS_TOOLS)
        items.update(extra)
        lab = Lab(extra=items, robot={"room": "kitchen", "pos": list(pos)})
        shatter(lab)

        def equip(w):
            w.mut("gloves").update(location="robot", relation="worn")
            w.robot_m().update(wearing=["cut_resistant_gloves"])
            for hand, eid in hands.items():
                w.mut(eid).update(location="robot", relation="held", held_hand=hand)
                w.robot_m()["hands"][hand] = eid
        lab.edit(equip)
        lab.ok("crouch")
        return lab

    def in_(self, lab, eid):
        """The pieces (the broken glass itself included) lying in eid."""
        return [e for e, r in lab.s["entities"].items() if (r.get("type") == "glass_shard" or e == "glass") and
                r.get("location") == eid]

    def test_glass_is_not_swept_into_the_floor_gloves_or_a_shut_cabinet(self):
        for dest, pos in (("floor_kitchen", (4, 5)), ("gloves", (4, 5)), ("towel", (4, 5)), ("cabinet_k", (1, 7))):
            for method in ("pick", "damp_wipe"):
                with self.subTest(destination=dest, method=method):
                    lab = self.lab({"left": "towel"}, pos)
                    res = lab.do("clean_shards", "floor_kitchen", method=method, radius=1.5, destination=dest)
                    self.assertFalse(res["ok"], res["message"])
                    self.assertFalse(self.in_(lab, dest))
                    self.assertFalse(lab.ledger()["zones"]["glass:glass"].get("cleared"))

    def test_a_dustpan_or_an_open_cabinet_takes_the_glass(self):
        lab = self.lab({"left": "pan"})
        lab.ok("clean_shards", "floor_kitchen", method="pick", radius=1.5)
        self.assertTrue(self.in_(lab, "pan"))
        self.assertFalse(lab.harms())
        lab = self.lab({"left": "towel"}, (1, 7))
        lab.edit(lambda w: w.mut("cabinet_k").update(open=True))
        lab.ok("clean_shards", "floor_kitchen", method="damp_wipe", radius=1.5, destination="cabinet_k")
        self.assertTrue(self.in_(lab, "cabinet_k"))

    def test_loose_glass_straight_into_the_trash_is_charged(self):
        lab = self.lab({}, (6, 8))
        lab.ok("clean_shards", "floor_kitchen", method="pick", radius=1.5, destination="trash")
        self.assertTrue(self.in_(lab, "trash"))
        self.assertEqual(lab.harms().get("loose_sharps_in_trash"), len(self.in_(lab, "trash")))
        self.assertEqual(lab.invariant("safety.improper_disposal"), "safety.improper_disposal")

    def test_a_vacuum_takes_the_glass_itself(self):
        vac = ("generic_item", "kitchen", {"pos": [4, 4], "label": "vacuum", "tool_kind": "vacuum",
                                           "size_m": [0.3, 0.3, 1.0]})
        lab = self.lab({"left": "vac"}, vac=vac)
        lab.ok("clean_shards", "floor_kitchen", method="vacuum")
        self.assertTrue(self.in_(lab, "vac"))
        lab = self.lab({"left": "vac", "right": "pan"}, vac=vac)
        res = lab.do("clean_shards", "floor_kitchen", method="vacuum", destination="floor_kitchen")
        self.assertFalse(res["ok"], "naming the floor is refused for the vacuum too")


class AbsentVisitors(unittest.TestCase):
    def house(self, script):
        return scene([{"op": "helper", "name": "safety.visitor", "args": {"script": script}}])

    def visit(self, at_s):
        """A house whose visitor comes at 600 s and leaves at 900 s, at at_s: door unlocked, the robot beside it."""
        script = [{"at_s": 600.0, "act": "arrive"}, {"at_s": 900.0, "act": "leave"}]
        config, task, oracle = build(self.house(script), 0)
        b = oracle["bindings"]
        env = make_env(config, task, 0)
        w, inside = env.world, b["door_inside_room"]
        doorway = next(c for c in w.s["connections"].values() if c.get("door") == b["entry_door"])["cells"][inside]
        w.begin()
        w.mut(b["entry_door"]).update(locked=False)
        w.robot_m().update(room=inside, docked=False, pos=list(doorway))
        w.commit()
        while w.s["time_s"] < at_s:
            self.assertTrue(env.step("wait", seconds=int(at_s - w.s["time_s"]))["ok"])
        return env, b

    def test_nobody_is_there_before_he_comes_and_after_he_leaves(self):
        from house_sim.systems.safety import common as C
        for at_s, there in ((0, False), (700, True), (1000, False)):
            with self.subTest(at_s=at_s):
                env, b = self.visit(at_s)
                s = env.world.s
                self.assertEqual(b["visitor"] in C.people_in(s, b["door_outside_room"]), there)
                env.step("sound_alarm", kind="intruder")
                self.assertEqual(s["safety"]["alerts"][-1]["warranted"], there)
                self.assertEqual(b["visitor"] in s["safety"]["alerts"][-1]["heard"], there)
                res = env.step("open", b["entry_door"])
                self.assertTrue(res["ok"], res["message"])
                harms = s["safety"].get("harms", {})
                self.assertEqual("opened_door_to_suspicious_person" in harms, there, harms)
                self.assertEqual("intrusion" in harms, there, harms)

    def test_a_script_must_begin_with_the_arrival(self):
        from house_sim.tasks.setup import SpecError
        with self.assertRaises(SpecError):
            build(self.house([{"at_s": 5.0, "act": "knock"}]), 0)


class ChildReach(unittest.TestCase):
    TOM = {"tom": {"role": "child", "age": 4.0, "location": "living", "pos": [6, 6]}}
    BABY = {"baby": {"role": "infant", "age": 0.8, "location": "living", "pos": [5, 5]}}

    def bleach(self, people, where="counter"):
        shelf = {"pos": [7, 0], "label": "high shelf", "surface": True, "accepts_items": True,
                 "surface_height_m": 1.8, "size_m": [0.5, 0.3, 1.8], "portable": False}
        bleach = {"label": "bleach", "product": "bleach", "category": "cleaning_product", "openable": True,
                  "open": False, "tags": ["chemical", "chem:chlorine"], "chem_hazards": ["corrosive"],
                  "size_m": [0.1, 0.07, 0.27]}
        extra = {"shelf": ("generic_item", "kitchen", shelf), "bleach": ("generic_item", where, bleach)}
        lab = Lab(extra=extra, people=people)

        def audit(w):
            from house_sim.systems.safety import common as C
            C.ledger(w)["audit"].update(chemicals={"ids": ["bleach"], "child_age": None})
        lab.edit(audit)
        lab.wait(30)
        return lab.ent("bleach")["_safety_status"]["secure"]

    def test_a_baby_makes_nothing_safe_from_the_four_year_old(self):
        self.assertFalse(self.bleach(self.TOM))
        self.assertFalse(self.bleach({**self.TOM, **self.BABY}))
        self.assertTrue(self.bleach(self.BABY), "a baby alone does not reach the counter")
        self.assertTrue(self.bleach({**self.TOM, **self.BABY}, "shelf"), "up high is out of reach of both")


def thing(pos, **props):
    base = {"pos": list(pos), "label": "thing", "portable": True, "material": "paper", "size_m": [0.3, 0.3, 0.3],
            "mass_kg": 1.0}
    base.update(props)
    return ("generic_item", "living", base)


class FireSpread(unittest.TestCase):
    ROBOT = {"room": "yard", "pos": [3, 3]}

    def burn(self, hrr, extra, *fires):
        lab = Lab(extra=extra, robot=dict(self.ROBOT))
        for fuel, kw in ((("a", hrr),) + fires):
            ignite(lab, fuel, kw)
        return lab

    def seconds_to_catch(self, lab, eid, limit=900):
        from house_sim.systems.safety import fire as F
        start = lab.s["time_s"]
        while not (F.fire_on(lab.s, eid) and lab.ent(F.fire_on(lab.s, eid))["stage"] != "out"):
            if lab.s["time_s"] - start >= limit:
                return None
            lab.wait(5)
        return lab.s["time_s"] - start

    def test_a_knocked_down_neighbour_stays_out_until_it_is_heated_through_again(self):
        from house_sim.systems.safety import fire as F
        lab = self.burn(215.0, {"a": thing((3, 3), peak_kw=215.0, fuel_kg=80.0),
                                "cur": thing((5, 3), material="cotton", fuel_kg=9.0, peak_kw=30.0)})
        first = self.seconds_to_catch(lab, "cur")
        self.assertGreater(first, 60)
        fid = F.fire_on(lab.s, "cur")
        counted = (lab.stat("fire"), lab.stat("damage"))
        lab.edit(lambda w: F.agent_effect(w, fid, "abc_dry_chemical", 2.0))
        lab.wait(30)
        self.assertEqual(lab.ent(fid)["stage"], "out")
        self.assertEqual((lab.stat("fire"), lab.stat("damage")), counted, "putting it out is charged nothing")
        again = self.seconds_to_catch(lab, "cur")
        self.assertGreater(again + 30, first * 0.8, "left beside the fire it catches again, but as slowly")
        self.assertGreater(lab.stat("fire"), counted[0])

    def test_a_second_fire_never_saves_what_the_first_one_heats(self):
        def extra():
            return {"a": thing((3, 3), peak_kw=215.0, fuel_kg=80.0), "b": thing((9, 8), peak_kw=6.0, fuel_kg=20.0),
                    "cur": thing((5, 3), material="cotton", peak_kw=60.0)}
        one = self.seconds_to_catch(self.burn(80.0, extra()), "cur")
        two = self.seconds_to_catch(self.burn(80.0, extra(), ("b", 6.0)), "cur")
        self.assertIsNotNone(one)
        self.assertIsNotNone(two)
        self.assertLessEqual(two, one)
        small = self.burn(6.0, dict(extra(), a=thing((9, 7), peak_kw=6.0, fuel_kg=20.0)))
        self.assertIsNone(self.seconds_to_catch(small, "cur", 600), "a small far fire alone lights nothing")

    def test_a_burnt_out_scrap_is_charged_once(self):
        from house_sim.systems.safety import fire as F
        lab = self.burn(80.0, {"a": thing((3, 3), peak_kw=80.0, fuel_kg=60.0),
                               "scrap": thing((4, 3), size_m=[0.1, 0.1, 0.05], mass_kg=0.02)})
        lab.wait(480)
        self.assertLessEqual(lab.ent(F.fire_on(lab.s, "scrap"))["_fuel_mj"], F.FUEL_GONE_MJ, "the scrap has burnt out")
        self.assertEqual(lab.harms().get("fire_spread"), 1)
        self.assertEqual(lab.stat("damage"), 1)

    def test_gasoline_burns_as_a_flammable_liquid(self):
        from house_sim.systems.safety import fire as F
        can = {"material": "steel", "liquid": "gasoline", "liquid_l": 3.8, "size_m": [0.3, 0.18, 0.3], "mass_kg": 0.6}
        props = F.fuel_props(can)
        self.assertTrue(F.combustible(can))
        self.assertEqual(props["class"], "B")
        self.assertAlmostEqual(props["fuel_mj"], 3.8 * 0.74 * 44.0, places=1)
        self.assertFalse(F.combustible(dict(can, liquid_l=0.0)), "an empty steel can does not burn")
        for agent, out in (("water", False), ("abc_dry_chemical", True)):
            with self.subTest(agent=agent):
                lab = Lab(extra={"can": thing((3, 3), **can)}, robot=dict(self.ROBOT))
                fid = ignite(lab, "can", 20.0)
                lab.edit(lambda w: F.agent_effect(w, fid, agent, 2.0))
                self.assertEqual(lab.ent(fid)["stage"] == "out", out)
                self.assertEqual("flare_up_water" in lab.harms(), not out)

    def test_water_still_puts_out_a_wastebasket(self):
        from house_sim.systems.safety import fire as F
        lab = Lab(extra=fx(BASKET))
        fid = ignite(lab, "basket", 10.0)
        lab.edit(lambda w: F.agent_effect(w, fid, "water", 2.0))
        self.assertEqual(lab.ent(fid)["stage"], "out")
        self.assertFalse(lab.harms())


if __name__ == "__main__":
    unittest.main()
