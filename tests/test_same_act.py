"""One real act, one record: whichever command does it, a goal sees the same thing, and the careless way still fails.

The 20-task run of 2026-12-27 lost honest runs because two commands do the same act and only one of them wrote the field
the goal reads. Spec tests swap the command in a spec's own reference; the others use a small hand-built house.

    python -m unittest tests.test_same_act
"""
import copy
import json
import unittest
from pathlib import Path

from house_sim.kernel.plugins import load_domains
from house_sim.tasks.runner import build, make_env, run_plan
from tests.test_tools_vehicles import Mini, ent, ok, refused

load_domains()
ROOT = Path(__file__).resolve().parent.parent
BINS, ASH, MATS = "T-0ccc3cf843ba50-01", "T-3c0e5bb4fb4063-01", "T-0b4f248ae32c87-01"


def spec_of(catalog_id, domain):
    path = ROOT / "tasks" / "authored" / "{}__examples.json".format(domain)
    return next(s for s in json.loads(path.read_text(encoding="utf-8"))["specs"] if s["catalog_id"] == catalog_id)


def play(spec, seed, change=lambda plan, env: plan):
    """(success, env, bindings) after the spec's reference as `change` rewrites it."""
    config, task, oracle = build(spec, seed)
    env = make_env(config, task, seed)
    run_plan(env, change(copy.deepcopy(oracle["reference"]), env), oracle["bindings"], strict=False)
    return env.finish()["success"], env, oracle["bindings"]


class LabelGoalTests(unittest.TestCase):
    """T-0ccc3cf843ba50-01: `apply_label` and `label` both stick a label on a bin."""

    @staticmethod
    def by_hand(first=(), **bin_b):
        """The reference with apply_label; `first`: how the grey bin's old label comes off."""
        def change(plan, env):
            out = []
            for s in plan:
                if s.get("do") == "label":
                    if s["target"] == "{bin_a}" and first:
                        out += list(first)
                    s = {"do": "apply_label", "target": s["target"], "text": s["text"], "face": "front"}
                    if s["target"] == "{bin_b}":
                        s.update(bin_b)
                out.append(s)
                if s.get("do") == "apply_label" and s["target"] == "{bin_a}" and first:
                    out.append({"do": "place", "target": "{old}"})
            if first:
                state = env.world.s
                can = next(e for e, r in sorted(state["entities"].items()) if r.get("waste_stream") == "trash" and
                           r.get("accepts_items") and r.get("location") in state["rooms"])
                out += [{"skill": "put", "obj": "{maker}", "dest": "{cshelf}"}, {"skill": "put", "obj": "{old}", "dest": can}]
            return out
        return change

    OFF = ({"do": "remove_label", "target": "{bin_a}", "method": "soak"}, {"from": "holding.0", "save": "old"})

    def test_labels_stuck_on_by_hand_count_and_wrong_ones_do_not(self):
        spec = spec_of(BINS, "admin_inventory")
        self.assertTrue(play(spec, 0, self.by_hand(self.OFF))[0])
        self.assertFalse(play(spec, 0, self.by_hand(self.OFF, text="Christmas ornaments"))[0])
        self.assertFalse(play(spec, 0, self.by_hand(self.OFF, face="lid"))[0])
        self.assertFalse(play(spec, 0, self.by_hand())[0])          # over the old label that is wrong

    def test_a_label_on_the_glue_of_the_old_one_does_not_count(self):
        peel = ({"do": "remove_label", "target": "{bin_a}", "method": "peel"}, self.OFF[1])
        self.assertFalse(play(spec_of(BINS, "admin_inventory"), 0, self.by_hand(peel))[0])


class LabelRecordTests(unittest.TestCase):
    RECORD = ("labels", "label_faces", "label_text", "label_key", "label_face", "label_conflict", "label_fits",
              "label_adhesion", "label_removed", "labels_layered", "old_label_text")

    def house(self, **bin_):
        m = Mini()
        m.add("bin", "storage_bin", "kitchen", pos=[2, 2], open=True, **bin_)
        m.add("cells", "generic_item", "bin", label="AA battery pack", category="battery", size_m=[0.08, 0.05, 0.02], volume_l=0.1)
        m.add("maker", "label_maker", "kitchen", pos=[2, 3])
        return m.env(room="kitchen", pos=(3, 3), hold={"right": "maker"})

    def record(self, env):
        rec = copy.deepcopy({k: ent(env, "bin").get(k) for k in self.RECORD})
        for entry in rec["labels"]:
            for key in ("how", "time_s"):           # printed or written by hand, and when: the acts differ there
                entry.pop(key, None)
        return rec

    def test_both_commands_write_the_same_record(self):
        old = {"label_text": "Holiday lights", "label_face": "front"}
        for start in ({}, old, dict(old, wetness=0.5), {"soil": {"sticky": 0.25}}, {"temperature_c": -10.0}):
            for text, face in (("Batteries", "front"), ("Christmas ornaments", "front"), ("Batteries", "lid")):
                with self.subTest(start=start, text=text, face=face):
                    printed, stuck = self.house(**start), self.house(**start)
                    ok(self, printed.step("label", "bin", text=text, face=face))
                    ok(self, stuck.step("apply_label", "bin", text=text, face=face))
                    self.assertEqual(self.record(stuck), self.record(printed))

    def test_an_old_label_counts_until_it_is_taken_off(self):
        env = self.house(label_text="Holiday lights", label_face="front")
        said = ok(self, env.step("apply_label", "bin", text="Batteries"))["message"]
        self.assertIn("still shows", said)
        self.assertFalse(ent(env, "bin")["label_fits"])
        ok(self, env.step("remove_label", "bin", method="soak"))
        self.assertEqual(ent(env, "bin")["label_faces"], [])
        ok(self, env.step("apply_label", "bin", text="Batteries"))
        self.assertTrue(ent(env, "bin")["label_fits"])
        self.assertEqual(ent(env, "bin")["label_faces"], ["front"])

    def test_taking_one_label_off_leaves_the_one_on_the_lid(self):
        env = self.house()
        ok(self, env.step("label", "bin", text="Christmas ornaments", face="lid"))
        ok(self, env.step("label", "bin", text="Batteries", face="front"))
        ok(self, env.step("remove_label", "bin", method="soak"))
        rec = ent(env, "bin")
        self.assertEqual((rec["label_faces"], rec["label_text"], rec["label_fits"]), (["lid"], "Christmas ornaments", False))

    def test_a_label_that_would_not_stick_falls_off_the_record_too(self):
        env = self.house(soil={"sticky": 0.25})
        ok(self, env.step("apply_label", "bin", text="Batteries"))
        self.assertEqual(ent(env, "bin")["label_faces"], ["front"])
        ok(self, env.step("wait", seconds=1800))
        rec = ent(env, "bin")
        self.assertEqual((rec["label_faces"], rec["label_text"], rec["label_fits"]), ([], None, False))

    def test_a_look_says_that_there_is_a_label_to_read_and_not_what_it_says(self):
        m = Mini()
        for eid, props in (("old", {"label_text": "Holiday lights", "label_face": "front"}), ("bare", {})):
            m.add(eid, "storage_bin", "kitchen", pos=[2, 2 if eid == "old" else 3], label=eid + " bin", **props)
        env = m.env(room="kitchen", pos=(3, 3), perception="realistic", camera="room")
        look = {eid: json.loads(ok(self, env.step("inspect", env.realism.handles.handle(eid)))["message"]) for eid in ("old", "bare")}
        self.assertIn("label", look["old"].get("note", ""))
        self.assertNotIn("Holiday", json.dumps(look["old"]))
        self.assertNotIn("note", look["bare"])


class AshTests(unittest.TestCase):
    """T-3c0e5bb4fb4063-01: stirring the ash with the poker shows the embers as probing it does."""

    @staticmethod
    def probes(step):
        return step.get("do") == "inspect" and step.get("where") == "closely"

    def stirred(self, plan, env):
        return [{"do": "rake", "target": s["target"], "tool": "{poker}", "material": "ash"} if self.probes(s) else s for s in plan]

    def test_stirring_counts_as_probing_and_emptying_blind_does_not(self):
        spec, cores = spec_of(ASH, "outdoor_plants"), set()
        for seed in range(4):               # cold beds and glowing ones
            won, env, b = play(spec, seed, self.stirred)
            self.assertTrue(won, seed)
            cores.add(env.world.s["facts"]["ash_probed"][b["pit"]] > 120)
            self.assertFalse(play(spec, seed, lambda plan, env: [s for s in plan if not self.probes(s)])[0], seed)
        self.assertEqual(cores, {True, False})


class SlotTests(unittest.TestCase):
    """T-0b4f248ae32c87-01: a part that a slot is made for."""

    @staticmethod
    def with_verb(verb, unlock=True, **args):
        def change(plan, env):
            out = []
            for s in plan:
                if s.get("skill") == "tools_vehicles.install_mat":
                    out += [{"skill": "fetch", "obj": s["mat"]}, {"skill": "approach", "target": s["footwell"]},
                            dict(args, do=verb, target=s["mat"], destination=s["footwell"])]
                elif unlock or not s.get("skill", "").endswith("_car"):
                    out.append(s)
            return out
        return change

    def test_attach_and_insert_hook_the_mats_in_and_laying_them_in_does_not(self):
        spec = spec_of(MATS, "tools_vehicles")
        self.assertTrue(play(spec, 0, self.with_verb("attach"))[0])
        self.assertTrue(play(spec, 0, self.with_verb("insert", slot="mat"))[0])
        self.assertFalse(play(spec, 0, self.with_verb("place"))[0])

    def test_nothing_goes_into_a_closed_car(self):
        spec = spec_of(MATS, "tools_vehicles")
        for verb in ("place", "attach", "install"):
            won, env, b = play(spec, 0, self.with_verb(verb, unlock=False))
            self.assertFalse(won, verb)
            self.assertNotIn(ent(env, b["mat_driver"])["location"], (b["footwell_driver"], b["car"]), verb)

    def test_a_part_goes_in_and_comes_out_with_any_of_the_commands(self):
        for put, take in (("install", "uninstall"), ("attach", "detach"), ("insert", "detach")):
            m = Mini()
            m.add("torch", "generic_item", "kitchen", pos=[2, 2], label="torch", portable=True,
                  slots={"cell": {"accepts": ["battery_d"], "item": None, "access": "cover"}}, cover_open=False)
            m.add("cell", "generic_item", "kitchen", label="D cell", part_type="battery_d", size_m=[0.03, 0.03, 0.06])
            env = m.env(room="kitchen", pos=(3, 3), hold={"right": "cell"})
            self.assertIn("cover", refused(self, env.step(put, "cell", destination="torch"), "precondition")["message"])
            ok(self, env.step("crouch"))
            ok(self, env.step("open_cover", "torch"))
            ok(self, env.step(put, "cell", destination="torch"))
            self.assertEqual(ent(env, "torch")["slots"]["cell"]["item"], "cell")
            self.assertIn("uninstall", refused(self, env.step("pick_up", "cell"))["message"])
            ok(self, env.step(take, "torch" if take == "uninstall" else "cell"))
            self.assertEqual((ent(env, "torch")["slots"]["cell"]["item"], ent(env, "cell")["location"]), (None, "robot"))

    def test_a_thing_with_no_slot_for_it_is_refused_as_before(self):
        m = Mini()
        m.add("torch", "generic_item", "kitchen", pos=[2, 2], slots={"cell": {"accepts": ["battery_d"], "item": None, "access": "none"}})
        m.add("pen", "generic_item", "kitchen", label="pen")
        env = m.env(room="kitchen", pos=(3, 3), hold={"right": "pen"})
        for verb in ("attach", "insert"):
            refused(self, env.step(verb, "pen", destination="torch"), "precondition")
        self.assertIsNone(ent(env, "torch")["slots"]["cell"]["item"])


class ShutInTests(unittest.TestCase):
    """A closed thing is opened before anything in it is touched, seen through its glass or not."""

    def test_no_command_reaches_through_a_closed_door(self):
        for box, item, relation in (("glass_front_cabinet", "generic_item", "in"), ("wardrobe", "dress_shirt", "hung")):
            for is_open in (False, True):
                m = Mini()
                m.add("box", box, "kitchen", pos=[2, 2], open=is_open)
                m.add("toy", item, "box", relation=relation)
                m.add("other", item, "kitchen", on_hanger=True)
                env = m.env(room="kitchen", pos=(3, 3), hold={"right": "other"})
                with self.subTest(box=box, open=is_open):
                    self.assertEqual(env.step("place", "other", destination="box", relation=relation)["ok"], is_open)
                    took = env.step("pick_up", "toy")
                    self.assertEqual(took["ok"], is_open, took["message"])
                    if not is_open:
                        self.assertIn("Open box first", took["message"])

    def test_the_outside_of_a_closed_car_is_in_reach(self):
        m = Mini()
        m.add("car", "car", "garage", pos=[2, 2], open=False, locked=False)
        m.add("boot", "car_trunk", "car", relation="part")
        m.add("well", "car_footwell", "car", relation="part")
        m.add("bag", "generic_item", "garage")
        env = m.env(room="garage", pos=(1, 1), hold={"right": "bag"})
        self.assertIn("Open car first", refused(self, env.step("place", "bag", destination="well"), "precondition")["message"])
        ok(self, env.step("open", "boot"))
        ok(self, env.step("place", "bag", destination="boot"))


if __name__ == "__main__":
    unittest.main()
