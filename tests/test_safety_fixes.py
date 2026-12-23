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


if __name__ == "__main__":
    unittest.main()
