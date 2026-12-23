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
        return [e for e, r in lab.s["entities"].items() if r.get("type") == "glass_shard" and r.get("location") == eid]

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


if __name__ == "__main__":
    unittest.main()
