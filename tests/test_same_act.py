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
EGGS, SOIL, SORTING = "T-3b0290e7f718c7-01", "T-7b4f140db3b230-01", "T-442191e0145b6b-01"
GRILL, DRYER, HAZARDS = "T-fc5c1e1b7eeccc-01", "T-cdc6f993d6c3ea-01", "X-404f39e74f6d5f-01"
LEANING, LEFTOVERS, BATTER = "T-97f43b147c3c2f-01", "T-238a7512e4dd6e-01", "T-1df40780f5ddf2-01"
CAT_BOWL = "T-7fe081a3de29f8-01"


def spec_of(catalog_id, domain, kind="examples"):
    path = ROOT / "tasks" / "authored" / "{}__{}.json".format(domain, kind)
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


def instead(spec, verb, other, seed=0):
    """success of the spec's reference with other(target, destination, args) -> the command run in place of each `verb`
    step (None: the step as it is)."""
    config, task, oracle = build(spec, seed)
    env, swapped = make_env(config, task, seed), []
    real = env.step

    def step(action, target="", destination="", **args):
        command = other(env, target, destination, args) if action == verb else None
        if command is None:
            return real(action, target, destination, **args)
        swapped.append(command)
        return real(**command)
    env.step = step
    run_plan(env, oracle["reference"], oracle["bindings"], strict=False)
    assert swapped, "the reference has no such step"
    return env.finish()["success"]


class OtherCommandTests(unittest.TestCase):
    """The sweep of 2026-12-27: commands that were accepted as the same act and left the goal's record unwritten."""

    def test_eggs_counted_or_peeked_at_were_seen(self):
        spec = spec_of(EGGS, "food", "perception")

        def told(look):
            def change(plan, env):
                return [{"skill": "approach", "target": "{fridge}"}, {"do": "open", "target": "{fridge}"},
                        {"do": "open", "target": "{carton}"}, look, {"do": "close", "target": "{carton}"},
                        {"do": "close", "target": "{fridge}"}, {"skill": "approach", "target": "resident_1"},
                        {"do": "report", "kind": "count", "of": "egg", "value": "{n}", "scope": "{carton}", "to": "resident_1"}]
            return change
        for seed in range(3):
            won, env, b = play(spec, seed, told({"do": "count", "target": "{carton}", "what": "egg"}))
            self.assertTrue(won, seed)
            self.assertEqual(env.world.s["facts"]["admin"]["last_count"]["count"], b["n"])       # and none is left out
        self.assertTrue(play(spec, 0, told({"do": "peek", "target": "{carton}", "where": "inside"}))[0])
        self.assertFalse(play(spec, 0, told({"do": "wait", "seconds": 5}))[0])
        self.assertFalse(play(spec, 0, told({"do": "count", "target": "{fridge}", "what": "carton"}))[0])

    def test_soil_felt_in_the_pot_is_the_soil_of_its_plant(self):
        def pots(plan, env):
            return [dict(s, target=env.world.ent(plants[s["target"][1:-1]])["location"]) if s.get("do") == "check_moisture"
                    else s for s in plan]
        spec = spec_of(SOIL, "outdoor_plants", "perception")
        plants = build(spec, 0)[2]["bindings"]
        won, env, b = play(spec, 0, pots)
        self.assertTrue(won)
        self.assertLessEqual({b["p1"], b["p2"], b["p3"]}, set(env.world.s["facts"]["moisture_checks"]))
        env = play(spec, 0, lambda plan, env: [s for s in plan if s.get("do") != "check_moisture"])[1]
        self.assertNotIn("moisture_checks", env.world.s["facts"])

    def test_waste_inserted_or_packed_into_a_bin_is_sorted_waste(self):
        spec = spec_of(SORTING, "cleaning")
        for verb in ("insert", "pack"):
            def binned(env, target, destination, args, verb=verb):
                if env.world.s["entities"].get(destination, {}).get("waste_stream"):
                    return {"action": verb, "target": target, "destination": destination}
            self.assertTrue(instead(spec, "place", binned), verb)

    def test_leftovers_and_eggs_tipped_from_vessel_to_vessel_are_transferred(self):
        for catalog_id in (LEFTOVERS, BATTER):
            self.assertTrue(instead(spec_of(catalog_id, "food"), "transfer", lambda env, t, d, a:
                                    {"action": "empty_into", "target": t, "destination": d}), catalog_id)

    def test_a_pets_leftovers_tipped_into_the_bin_are_thrown_away(self):
        def tipped(env, target, destination, args):
            if not env.world.s["entities"][destination]["open"]:
                ok(self, env.step("open", destination))
            return {"action": "empty_into", "target": target, "destination": destination}
        spec = dict(spec_of(CAT_BOWL, "pets"), perception="oracle")
        self.assertTrue(instead(spec, "bag_waste", tipped))
        self.assertFalse(instead(spec, "bag_waste", lambda env, t, d, a: {"action": "wait", "seconds": 1}))

    def test_litter_and_hulls_tipped_out_are_out_of_the_box_and_in_the_bin(self):
        for kind, props, waste in (
                ("litter_box", {"litter_kg": 3.0, "clumps": 2, "feces": 1, "openable": False}, "litter"),
                ("bird_seed_dish", {"food_g": {"bird_seed": 5.0}, "hull_g": 2.0}, "food_scraps")):
            m = Mini()
            m.add("bin", "generic_item", "kitchen", pos=[2, 2], label="trash can", category="trash_can",
                  waste_stream="trash", container=True, capacity_l=50.0, portable=False)
            m.add("box", kind, "kitchen", pos=[3, 2], **props)
            env = m.env(room="kitchen", pos=(3, 3))
            ok(self, env.step("empty_into", "box", destination="bin"))
            box = ent(env, "box")
            self.assertFalse(any(box.get(key) for key in ("litter_kg", "clumps", "feces", "food_g", "hull_g")), kind)
            self.assertIn(waste, str(ent(env, "bin")))
            refused(self, env.step("empty_into", "box", destination="bin"), "precondition")

    def test_tipping_out_a_thing_that_keeps_its_contents_is_not_called_emptied(self):
        m = Mini()
        m.add("bin", "generic_item", "kitchen", pos=[2, 2], label="trash can", category="trash_can",
              waste_stream="trash", container=True, capacity_l=50.0, portable=False)
        m.add("pack", "napkin_pack", "kitchen", pos=[3, 2], open=True)
        env = m.env(room="kitchen", pos=(3, 3))
        self.assertGreater(ent(env, "pack")["units_count"], 0)
        self.assertIn("Nothing comes out", env.step("empty_into", "pack", destination="bin")["message"])

    def _held(self, kind, perception="oracle", **props):
        m = Mini()
        m.add("bin", "generic_item", "kitchen", pos=[2, 2], label="trash can", category="trash_can",
              waste_stream="trash", container=True, capacity_l=50.0, portable=False)
        m.add("full", kind, "kitchen", **props)
        env = m.env(room="kitchen", pos=(3, 3), hold={"right": "full"}, perception=perception)
        return env, ent(env, "full")

    def test_a_full_thing_is_not_called_empty_and_the_refusal_names_its_verb(self):
        jar = {"bulk_store": True, "container": True, "capacity_l": 2.0, "layers": [{"product": "flour", "l": 1.0}]}
        for kind, props, verb, gone in (
                ("dog_kibble_bag", {"open": True}, "feed ", {"remaining_g": 0.0}),
                ("fish_food", {"open": True}, "feed_fish", {"remaining_g": 0.0}),
                ("pet_treat_jar", {"open": True}, "give_treat", {"count": 0}),
                ("cat_litter_bag", {"open": True}, "refill_litter", {"remaining_kg": 0.0}),
                ("bedding_bag", {"open": True}, "change_litter step=fill", {"remaining_l": 0.0}),
                ("litter_box", {"litter_kg": 3.0}, "change_litter step=empty", {"litter_kg": 0.0}),
                ("dog_food_bowl", {"food_g": {"dog_kibble": 80.0}}, "bag_waste", {"food_g": {}}),
                ("napkin_pack", {"open": True}, "take_unit", {"units_count": 0}),
                ("generic_item", jar, "refill", {"layers": []})):
            for state, words in ((props, verb), (dict(props, **gone), "empty")):
                env, _rec = self._held(kind, **state)
                for act in ("pour", "empty", "transfer", "scoop"):
                    r = env.step(act, "full", destination="bin") if act != "scoop" else env.step(act, "full")
                    self.assertFalse(r["ok"], (kind, act))
                    self.assertIn(words, r["message"], (kind, act))
                    self.assertEqual("not empty" in r["message"], words is verb, (kind, act, r["message"]))

    def test_the_refusal_does_not_tell_what_a_closed_or_unidentified_bag_holds(self):
        for props, words in (({"open": False}, "Open it first"), ({"open": True}, None)):
            told = []
            for left in (6800.0, 0.0) if not props["open"] else (6800.0,):
                env, _rec = self._held("dog_kibble_bag", "realistic", remaining_g=left, **props)
                handle = env.realism.handles.handle
                told.append(env.step("pour", handle("full"), destination=handle("bin"))["message"])
            self.assertEqual(len(set(told)), 1)
            self.assertNotIn("feed", told[0])
            self.assertNotIn("It is empty", told[0])
            self.assertIn(words or "", told[0])

    def _tank(self, lid=True, litres=8.0, **bucket):
        """An aquarium with 50 of 75 l, and a bucket of conditioned water in the robot's hand."""
        m = Mini()
        m.add("tank", "aquarium", "kitchen", pos=[2, 2], open=lid, water_l=50.0)
        m.add("bucket", "utility_bucket", "kitchen", liquid="water", liquid_l=litres, liquid_temp_c=25.0,
              **dict({"conditioned_l": litres}, **bucket))
        return m.env(room="kitchen", pos=(3, 3), hold={"right": "bucket"})

    def test_water_poured_into_the_tank_is_in_the_tank(self):
        whole = [("change_aquarium_water", "tank", {"step": "refill", "bucket": "bucket"}),
                 ("pour", "bucket", {"destination": "tank"}), ("fill", "tank", {"source": "bucket"}),
                 ("empty", "bucket", {"destination": "tank"}),
                 ("empty_into", "bucket", {"destination": "tank"})]
        tanks = []
        for verb, target, args in whole:
            env = self._tank()
            ok(self, env.step(verb, target, **args))
            self.assertEqual((ent(env, "bucket")["liquid_l"], env.world.s["stats"].get("spills", 0)), (0.0, 0), verb)
            tanks.append((ent(env, "tank")["water_l"], ent(env, "tank")["water"]["chlorine_ppm"]))
        self.assertEqual(tanks, [(58.0, 0.0)] * len(whole))

    def test_part_of_the_bucket_or_up_to_a_level(self):
        env = self._tank(litres=10.0)
        ok(self, env.step("change_aquarium_water", "tank", step="refill", bucket="bucket", amount_l=4.0))
        tank, bucket = ent(env, "tank"), ent(env, "bucket")
        self.assertEqual((tank["water_l"], bucket["liquid_l"], bucket["conditioned_l"]), (54.0, 6.0, 6.0))
        ok(self, env.step("fill", "tank", source="bucket", to_frac=0.75))
        self.assertAlmostEqual(ent(env, "tank")["water_l"], 0.75 * 75.0, delta=0.3)
        self.assertAlmostEqual(ent(env, "tank")["water_l"] + ent(env, "bucket")["liquid_l"], 60.0, delta=0.01)

    def test_the_careless_ways_into_the_tank_still_show(self):
        pour = {"action": "pour", "target": "bucket", "destination": "tank"}
        env = self._tank(lid=False)
        env.step(**pour)
        self.assertEqual(ent(env, "tank")["water_l"], 50.0)
        self.assertGreater(env.world.s["stats"]["spills"], 0)               # over the closed lid onto the floor
        env = self._tank(conditioned_l=0.0)
        ok(self, env.step(**pour))
        self.assertGreater(ent(env, "tank")["water"]["chlorine_ppm"], 0.1)
        for bleach in ({"cl_chem": {"bleach_cleaner": 20.0}}, {"_mix": {"water": 7.98, "chlorine_bleach": 0.02}}):
            env = self._tank(**bleach)          # from cleaning's spray bottle, from the bottle by the washing machine
            ok(self, env.step(**pour))
            self.assertGreater(ent(env, "tank")["water"]["chlorine_ppm"], 1.0, bleach)
        env = self._tank()
        env.world.s["entities"]["bucket"]["liquid"] = "tank_water"
        refused(self, env.step(**pour), "precondition")
        self.assertEqual(env.world.s["stats"].get("spills", 0), 0)
        env = self._tank()
        env.world.s["entities"]["tank"]["water_l"] = 72.0
        ok(self, env.step(**pour))
        self.assertGreater(env.world.s["stats"]["spills"], 0)               # it runs over the rim

    def test_the_straps_of_a_cover_done_up_with_any_command(self):
        spec = spec_of(GRILL, "outdoor_plants")
        for command in ({"action": "fasten"}, {"action": "velcro"}, {"action": "tie"}):
            self.assertTrue(instead(spec, "secure_outdoor", lambda env, t, d, a: dict(command, target=t)), command)
        self.assertFalse(instead(spec, "secure_outdoor", lambda env, t, d, a: {"action": "wait", "seconds": 1}))

    def test_a_sweater_laid_on_the_rack_dries_flat_and_a_folded_one_is_a_pile(self):
        spec = spec_of(DRYER, "textiles_laundry")
        self.assertTrue(instead(spec, "hang_dry", lambda env, t, d, a: {"action": "place", "target": t, "destination": d}))
        for folded, mode in ((False, "flat"), ("half", None)):
            m = Mini()
            m.add("rack", "drying_rack", "kitchen", pos=[2, 2])
            m.add("knit", "sweater", "kitchen", folded=folded, size_m=[0.3, 0.3, 0.05])
            env = m.env(room="kitchen", pos=(3, 3), hold={"right": "knit"})
            ok(self, env.step("open", "rack"))
            ok(self, env.step("place", "knit", destination="rack"))
            self.assertEqual(ent(env, "knit").get("drying_mode"), mode)

    def test_a_tank_emptied_and_filled_with_the_plain_verbs_is_fresh_and_a_topped_up_one_is_not(self):
        for how, fresh in ((("empty_reservoir", "refill_reservoir"), True), (("empty", "fill"), True), (("pour", "fill"), True),
                           (("empty", "refill_reservoir"), True), (("fill",), False)):
            m = Mini()
            m.add("sink", "bathroom_sink", "bath", pos=[2, 2])
            m.add("tank", "humidifier_tank", "bath", open=True, liquid="water", liquid_l=0.5, contamination={"bacteria": 0.7})
            env = m.env(room="bath", pos=(1, 2), hold={"right": "tank"})
            for verb in how:
                args = {"source": "sink"} if verb in ("fill", "refill_reservoir") else {"destination": "sink"}
                ok(self, env.step(verb, "tank", **args))
            film = ent(env, "tank")["contamination"]["bacteria"]
            self.assertEqual(film < 0.3, fresh, (how, film))
            if fresh:
                self.assertAlmostEqual(film, 0.7 * 0.3 * 0.3, places=2)

    def test_batteries_taped_and_placed_are_staged_and_bare_ones_are_not(self):
        spec = spec_of(HAZARDS, "safety")

        def staged(tape):
            def other(env, target, destination, args):
                if args.get("prep") == "tape_terminals" and tape:
                    roll = next(h for h in env.world.held_items() if h != target)
                    ok(self, type(env).step(env, "tape", target, tool=roll))
                return {"action": "place", "target": target, "destination": destination}
            return other
        self.assertTrue(instead(spec, "stage_hazardous", staged(True)))
        self.assertFalse(instead(spec, "stage_hazardous", staged(False)))

    def test_a_leaning_pot_turned_where_it_stands_is_turned(self):
        def turned(*pots):
            def change(plan, env):
                looks = [s for s in plan if s.get("do") == "inspect" or s.get("skill") == "approach"]
                homes = {p: env.world.ent(plants[p])["location"] for p in pots}
                return looks + [s for p in pots for s in ({"skill": "approach", "target": homes[p]},
                                                          {"do": "rotate", "target": homes[p], "by_deg": 90})]
            return change
        spec = spec_of(LEANING, "outdoor_plants")
        plants = build(spec, 0)[2]["bindings"]
        self.assertTrue(play(spec, 0, turned("leaner"))[0])
        self.assertFalse(play(spec, 0, turned())[0])
        self.assertFalse(play(spec, 0, turned("leaner", "budding"))[0])         # that one was to be left alone

    def test_a_wedge_arranged_at_a_door_holds_it_open_like_one_placed_there(self):
        for verb in ("place", "arrange"):
            for cell, held in (([9, 3], True), ([2, 2], False)):
                m = Mini()
                m.c["connections"]["c_lk"]["door"] = "door"
                m.add("door", "door", "living", pos=[9, 3], connects=["living", "kitchen"], open=True,
                      mech={"kind": "hinged_door", "swing_into": "kitchen", "open_frac": 1.0})
                m.add("wedge", "door_wedge", "living")
                env = m.env(room="living", pos=(8, 3) if held else (3, 2), hold={"right": "wedge"})
                ok(self, env.step(verb, "wedge", destination="living", cell=cell))
                self.assertEqual((ent(env, "door")["mech"].get("propped_by") == "wedge"), held, (verb, cell))

    def test_a_paper_arranged_on_a_box_is_put_back_like_one_placed_there(self):
        for verb, args in (("place", {"destination": "box", "relation": "on"}),
                           ("arrange", {"relative_to": "box", "side": "on"}),
                           ("arrange", {"destination": "living"})):
            m = Mini()
            m.add("box", "generic_item", "living", pos=[3, 3], label="shoe box", container=True, accepts_items=True,
                  size_m=[0.3, 0.3, 0.2], openable=True, open=False, stackable=True)
            m.add("letter", "generic_item", "living", label="letter", material="paper", size_m=[0.2, 0.2, 0.001],
                  mass_kg=0.01, _fan_blown=True, scattered=True)
            env = m.env(room="living", pos=(3, 2), hold={"right": "letter"})
            ok(self, env.step(verb, "letter", **args))
            on_box = ent(env, "letter")["location"] == "box"
            self.assertEqual((ent(env, "letter")["relation"], bool(ent(env, "letter").get("scattered"))),
                             ("on", not on_box))

    def test_fastening_a_screw_says_what_turns_it(self):
        m = Mini()
        m.add("box", "generic_item", "kitchen", pos=[2, 2], fasteners={"hinge": {"kind": "screw"}}, _fasteners={"hinge": {"torque_nm": 0.0}})
        env = m.env(room="kitchen", pos=(3, 3))
        self.assertIn("tighten", refused(self, env.step("fasten", "box"), "precondition")["message"])
        self.assertIn("loosen", refused(self, env.step("unfasten", "box", which="hinge"), "precondition")["message"])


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

    def test_a_closed_dishwasher_takes_no_detergent(self):
        for is_open in (False, True):
            m = Mini()
            m.add("dw", "dishwasher", "kitchen", pos=[2, 2], open=is_open)
            m.add("cup", "detergent_cup", "dw", relation="part", open=True)
            m.add("pod", "dishwasher_pod", "kitchen")
            env = m.env(room="kitchen", pos=(3, 3), hold={"right": "pod"})
            put = env.step("place", "pod", destination="cup")
            self.assertEqual(put["ok"], is_open, put["message"])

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
