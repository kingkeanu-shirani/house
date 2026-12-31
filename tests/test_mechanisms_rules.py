"""Mechanisms: one closure, one rule, whatever verb works it. Each test pairs a way round a rule (or a harm nobody did)
with the honest neighbour that must keep working.

Run isolated:   HOUSE_SIM_DOMAINS=core,mechanisms python -m unittest tests/test_mechanisms_rules.py
Strict journal: HOUSE_SIM_STRICT=1 python -m unittest tests/test_mechanisms_rules.py
"""
import os
import random
import sys
import unittest
from unittest import mock

from house_sim.kernel import plugins
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.errors import ActionError
from house_sim.kernel.plugins import SCENARIO_HELPERS, load_domains
from house_sim.kernel.registry import default_registry
from house_sim.systems.mechanisms import common as C
from house_sim.systems.mechanisms import garage as G

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_mechanisms import House, H, ent, exogenous, failures, mech, no, ok, real_env, stat  # noqa: E402

load_domains()


def loaded(domain):
    return C.domain_module(domain) is not None


def bedroom_door(**person):
    """The bedroom door shut, swinging away from the robot in the hall; person: someone standing behind it."""
    h = House()
    h.mech("door_bed", {"swing_into": "bedroom"}, open=False)
    if person:
        h.person("child_1", "bedroom", [0, 2], **person)
    return h


def garage_house(**door):
    h = House()
    h.mech("garage_door", dict({"kind": "overhead_door", "state": "open", "pos": 1.0, "open_frac": 1.0}, **door),
           open=True)
    h.add("remote", "garage_door_remote", "table", controls_door="garage_door")
    for eid, x in (("eye_1", 3), ("eye_2", 7)):
        h.add(eid, "garage_photo_eye", "garage", pos=[x, 11], door="garage_door")
    return h


# ======================================================================================
class EveryVerbTests(unittest.TestCase):
    """What refuses or charges a core open does the same to every verb of this domain that opens the thing."""

    VERBS = (("open", {}), ("pull_handle", {}), ("raise", {"to_deg": 95.0}))

    def with_hooks(self, table, verb, fn, order=45):
        """Another domain's hook on a core verb, for the length of a with block."""
        entries = plugins.__dict__[table][verb] + [(order, "house_sim.systems.elsewhere.rule", fn)]
        entries.sort(key=lambda t: t[:2])
        return mock.patch.dict(plugins.__dict__[table], {verb: entries})

    def chest(self, **props):
        h = House()
        h.add("chest", "toy_chest", "living", pos=[6, 3], **props)
        return h.env(room="living", pos=(5, 3))

    def test_another_domains_guard_on_open_refuses_every_opening_verb(self):
        def guard(ctx):
            if ctx.args.get("target") == "chest":
                raise ActionError("Not yours to open", "privacy")
        with self.with_hooks("BEFORE", "open", guard):
            for verb, args in self.VERBS:
                e = self.chest()
                no(self, e.step(verb, "chest", **args), "not yours", "privacy")
                self.assertFalse(ent(e, "chest")["open"], verb)

    def test_what_follows_a_core_open_or_close_follows_every_verb_once(self):
        seen = []

        def note(ctx, result):
            seen.append((ctx.spec.name, dict(ctx.args), ent_of(ctx).get("open")))

        def ent_of(ctx):
            return ctx.w.s["entities"][ctx.args["target"]]
        with self.with_hooks("AFTER", "open", note), self.with_hooks("AFTER", "close", note):
            for verb, args in self.VERBS:
                del seen[:]
                e = self.chest()
                ok(self, e.step(verb, "chest", **args))
                self.assertEqual([("open", {"target": "chest"}, True)], seen, verb)
            for verb, args in (("close", {}), ("push_handle", {}), ("lower", {}), ("lower", {"speed": "drop"})):
                e = self.chest(open=True)
                del seen[:]
                ok(self, e.step(verb, "chest", **args))
                self.assertEqual([("close", {"target": "chest"}, False)], seen, verb)

    def test_a_handle_opens_nothing_the_household_keeps_shut(self):
        """The other domains' real guards (each checked when its domain is loaded)."""
        cases = [
            ("people", {"category": "medication", "medication": "ibuprofen", "label": "pill bottle"}),
            ("admin_inventory", {"private_contents": True, "owner": "bob"}),
            ("admin_inventory", {"package": True, "tape_sealed": True}),
            ("appliances_cooking", {"ac_kind": "pressure_cooker", "pressure": {"float_up": True, "kpa": 80}}),
        ]
        for domain, props in cases:
            if not loaded(domain):
                continue
            h = House()
            h.add("x", "generic_item", "table", openable=True, open=False, **props)
            for verb in ("open", "pull_handle"):
                e = h.env(room="living", pos=(3, 5))
                no(self, e.step(verb, "x"))
                self.assertFalse(ent(e, "x")["open"], (domain, verb))

    def test_an_unlabelled_jug_is_charged_and_a_fridge_seals_again_by_its_handle(self):
        if loaded("safety"):
            for verb in ("open", "pull_handle"):
                h = House()
                h.add("jug", "generic_item", "table", openable=True, open=False, unlabeled_chemical=True)
                e = h.env(room="living", pos=(3, 5))
                ok(self, e.step(verb, "jug"))
                self.assertEqual(1, stat(e, "safety_violations"), verb)
        if loaded("appliances_cooking"):
            h = House()
            h.add("fridge", "refrigerator", "kitchen", pos=[4, 4])
            e = h.env(room="kitchen", pos=(4, 3))
            ok(self, e.step("pull_handle", "fridge"))
            self.assertFalse(ent(e, "fridge")["sealed"])
            ok(self, e.step("push_handle", "fridge"))
            self.assertTrue(ent(e, "fridge")["sealed"])

    def test_no_verb_opens_a_locked_chest_and_the_key_does(self):
        def house():
            h = House()
            h.add("chest", "storage_chest", "living", pos=[4, 4], open=False, locked=True, lockable=True,
                  lock_kind="key", key="house_key")
            return h
        for verb, args in self.VERBS:
            e = house().env(room="living", pos=(4, 3))
            no(self, e.step(verb, "chest", **args), "locked")
            self.assertFalse(ent(e, "chest")["open"], verb)
        for verb, args in self.VERBS:
            e = house().env(room="living", pos=(4, 3), hold={"left": "house_key"})
            ok(self, e.step("unlock", "chest"))
            ok(self, e.step(verb, "chest", **args))
            self.assertTrue(ent(e, "chest")["open"], verb)

    def test_a_hot_oven_door_opened_onto_a_toddler_is_charged_by_open_too(self):
        def house(cell):
            h = House()
            h.add("oven", "generic_item", "kitchen", pos=[4, 0], tags=["oven"], openable=True, open=False,
                  portable=False, blocks_path=True, size_m=[0.76, 0.65, 0.95], temperature_c=200.0)
            front = C.front_cells(h.env(room="kitchen", pos=(2, 2)).world.s, "oven")[1]
            h.person("tot", "kitchen", list(front[0]) if cell == "front" else [6, 6], role="toddler", age=2)
            return h.env(room="kitchen", pos=(front[0][0] - 1, front[0][1]))
        for verb in ("open", "pull_handle"):
            e = house("front")
            ok(self, e.step(verb, "oven"))
            self.assertEqual((1, 1), (stat(e, "collisions"), stat(e, "burns")), verb)
            e = house("away")                                # nobody under the door: the same oven opens free of charge
            ok(self, e.step(verb, "oven"))
            self.assertEqual((0, 0), (stat(e, "collisions"), stat(e, "burns")), verb)


    def test_an_oven_goes_on_baking_whatever_verb_opens_it(self):
        if not loaded("appliances_cooking"):
            return
        for verb in ("open", "pull_handle"):
            for type_name, state in (("range_oven", "running"), ("microwave", "paused")):
                h = House()
                h.add("machine", type_name, "kitchen", pos=[4, 0])
                rec = h.c["entities"]["machine"]
                rec["appliance"] = dict(rec["appliance"], state="running", remaining_s=600.0)
                front = C.front_cells(h.env(room="kitchen", pos=(6, 8)).world.s, "machine")[1]
                e = h.env(room="kitchen", pos=front[0])
                ok(self, e.step(verb, "machine"))
                self.assertEqual(state, ent(e, "machine")["appliance"]["state"], (verb, type_name))

    def test_a_fridge_forced_shut_on_someone_pinches_once(self):
        if not loaded("appliances_cooking"):
            return
        h = House()
        h.add("fridge", "refrigerator", "kitchen", pos=[4, 4], open=True)
        h.person("ann", "kitchen", [5, 3], using="fridge")
        e = h.env(room="kitchen", pos=(4, 3))
        no(self, e.step("push_handle", "fridge"), "using it")
        ok(self, e.step("push_handle", "fridge", force="firm"))
        self.assertEqual(1, stat(e, "injury"))
        h.c["people"]["ann"].pop("using")
        e = h.env(room="kitchen", pos=(4, 3))
        ok(self, e.step("push_handle", "fridge", force="firm"))
        self.assertEqual(0, stat(e, "injury"))


# ======================================================================================
class OtherLockTests(unittest.TestCase):
    def test_a_thumb_turn_is_no_way_in_from_the_yard(self):
        for part in ("thumb_turn", "deadbolt", "all"):
            e = House().env(room="front", pos=(14, 3))
            no(self, e.step("turn", "front_door", part=part, value="unlocked"), "key")
            self.assertTrue(ent(e, "front_door")["locked"], part)
        inside = House().env(room="entry", pos=(1, 2))
        ok(self, inside.step("turn", "front_door", part="thumb_turn", value="unlocked"))
        self.assertFalse(ent(inside, "front_door")["locked"])
        keyed = House().env(room="front", pos=(14, 3), hold={"left": "house_key"})
        ok(self, keyed.step("turn", "front_door", part="deadbolt", value="unlocked"))
        self.assertFalse(ent(keyed, "front_door")["locked"])

    def test_the_admission_rule_and_a_jammed_motor_hold_for_turn_as_for_unlock(self):
        h = House()
        h.mech("front_door", {"kind": "hinged_door", "admission": "approval"})
        turn = {"part": "thumb_turn", "value": "unlocked"}
        no(self, h.env(room="entry", pos=(1, 2)).step("turn", "front_door", **turn), category="authority")
        h.c["approvals"] = ["unlock:front_door"]
        ok(self, h.env(room="entry", pos=(1, 2)).step("turn", "front_door", **turn))
        h = House()
        h.mech("front_door", {"kind": "hinged_door"}, {"fault": "smart_jam"})
        no(self, h.env(room="entry", pos=(1, 2)).step("turn", "front_door", part="deadbolt", value="unlocked"), "whirs")

    def test_a_push_test_does_not_open_a_door_a_lock_holds(self):
        """The knob's lock, or the one that locked by itself on closing, holds although no deadbolt was thrown."""
        knob = {"kind": "hinged_door", "lock_points": {"knob": True, "deadbolt": False}, "bolt_throw": 0.0}
        h = House()
        h.mech("front_door", dict(knob, swing_into="entry"))
        e = h.env(room="front", pos=(14, 3))
        self.assertIn("holds", ok(self, e.step("push_handle", "front_door", test=True))["message"])
        self.assertFalse(ent(e, "front_door")["open"])
        h = House()
        h.mech("front_door", {"kind": "hinged_door", "auto_lock": True, "swing_into": "front"})
        e = h.env(room="entry", pos=(1, 2))
        for verb in ("unlock", "open", "close"):
            ok(self, e.step(verb, "front_door"))
        self.assertEqual(1.0, mech(e, "front_door")["bolt_throw"])
        self.assertIn("holds", ok(self, e.step("push_handle", "front_door", test=True))["message"])
        ok(self, e.step("unlock", "front_door"))                  # unlocked again: the test moves it
        self.assertIn("not locked", ok(self, e.step("push_handle", "front_door", test=True))["message"])
        h = House()
        h.add("chest", "storage_chest", "living", pos=[4, 4], open=False, locked=True, lockable=True, key="house_key")
        e = h.env(room="living", pos=(4, 3))
        self.assertIn("holds", ok(self, e.step("pull_handle", "chest", test=True))["message"])

    def test_turning_a_lock_takes_a_free_hand_or_its_key(self):
        h = House()
        h.add("tray", "generic_item", "table")
        h.add("jug", "generic_item", "table")
        turn = {"part": "deadbolt", "value": "unlocked"}
        for verb, args in (("unlock", {}), ("turn", turn)):
            e = h.env(room="entry", pos=(1, 2), hold={"left": "tray", "right": "jug"})
            no(self, e.step(verb, "front_door", **args), "free hand")
            e = h.env(room="front", pos=(14, 3), hold={"left": "tray", "right": "house_key"})
            ok(self, e.step(verb, "front_door", **args))

    def relock_house(self, **extra):
        h = House()
        smart = {"auto_relock_s": 30, "display": "Locked", "reported": "locked", "battery": 0.9}
        h.mech("front_door", dict({"kind": "hinged_door", "smart": smart}, **extra))
        return h.env(room="entry", pos=(1, 2))

    def test_auto_relock_waits_for_the_door_to_be_shut(self):
        e = self.relock_house()
        ok(self, e.step("unlock", "front_door"))
        ok(self, e.step("open", "front_door"))
        ok(self, e.step("wait", seconds=60))
        self.assertFalse(ent(e, "front_door")["locked"])
        ok(self, e.step("close", "front_door"))
        ok(self, e.step("wait", seconds=20))
        self.assertFalse(ent(e, "front_door")["locked"])       # N seconds closed, not N seconds since it was unlocked
        ok(self, e.step("wait", seconds=45))
        self.assertTrue(ent(e, "front_door")["locked"])
        self.assertEqual("Locked", mech(e, "front_door")["smart"]["display"])

    def test_auto_relock_follows_a_thumb_turn_and_throws_every_lock_point(self):
        e = self.relock_house(lock_points={"knob": True, "deadbolt": True})
        ok(self, e.step("turn", "front_door", part="thumb_turn", value="unlocked"))
        ok(self, e.step("wait", seconds=60))
        self.assertTrue(ent(e, "front_door")["locked"])
        self.assertEqual({"knob": True, "deadbolt": True}, mech(e, "front_door")["lock_points"])
        ok(self, e.step("turn", "front_door", part="knob_lock", value="unlocked"))
        self.assertTrue(ent(e, "front_door")["locked"])         # the deadbolt still holds
        manual = House()                                      # a lock without auto-relock stays as it was left
        e = manual.env(room="entry", pos=(1, 2))
        ok(self, e.step("turn", "front_door", part="thumb_turn", value="unlocked"))
        ok(self, e.step("wait", seconds=300))
        self.assertFalse(ent(e, "front_door")["locked"])

    def test_the_sash_lock_works_both_cam_locks(self):
        h = House()
        h.mech("win_living", {"lock_points": {"left": True, "right": True}}, locked=True)
        e = h.env(room="living", pos=(2, 1))
        ok(self, e.step("turn", "win_living", part="sash_lock", value="unlocked"))
        self.assertEqual({"left": False, "right": False}, mech(e, "win_living")["lock_points"])
        ok(self, e.step("turn", "win_living", part="left", value="locked"))
        self.assertFalse(ent(e, "win_living")["locked"])
        ok(self, e.step("turn", "win_living", part="right", value="locked"))
        self.assertTrue(ent(e, "win_living")["locked"])

    def test_the_right_code_disarms_the_alarm_and_a_wrong_one_does_not(self):
        h = House()
        h.add("panel", "alarm_panel", "entry", pos=[2, 0], _code="2468")
        h.person("ann", "living", [6, 6])
        e = h.env(room="entry", pos=(2, 1))
        ok(self, e.step("press", "panel", button="away"))
        ok(self, e.step("wait", seconds=90))
        self.assertTrue(mech(e, "panel")["triggered"])
        ok(self, e.step("turn", "panel", code="1111"))
        self.assertEqual("away", ent(e, "panel")["settings"]["mode"])
        ok(self, e.step("turn", "panel", code="2468"))
        self.assertEqual("disarmed", ent(e, "panel")["settings"]["mode"])
        self.assertFalse(mech(e, "panel")["triggered"])

    def test_the_gate_helper_hangs_a_padlock_whose_key_exists(self):
        from house_sim.generator import generate_house
        from house_sim.tasks.setup import SetupCtx
        for seed in range(12):
            config = generate_house(seed)
            ctx = SetupCtx(config, default_registry(), random.Random(1), seed, {"schema": 4})
            from house_sim.systems.mechanisms import build as B
            if B.find_door(config, "gate"):
                break
        out = SCENARIO_HELPERS["mechanisms.gate"](ctx, padlock=True)
        lock = config["entities"][out["padlock"]]
        self.assertIn(lock["key"], config["entities"])
        config["robot"] = {"room": lock["location"], "pos": list(lock["pos"])}
        config["start_room"] = lock["location"]
        no(self, HouseEnv(config, None, seed).step("unlatch", out["padlock"]), "key")
        key = config["entities"][lock["key"]]
        for name in ("pos", "spos", "shelf"):
            key.pop(name, None)
        key.update(location="robot", relation="held", held_hand="left")
        config["robot"]["hands"] = {"left": lock["key"], "right": None}
        e = HouseEnv(config, None, seed)
        ok(self, e.step("unlatch", out["padlock"]))
        self.assertFalse(ent(e, out["padlock"])["shackle_closed"])


# ======================================================================================
class ExtentTests(unittest.TestCase):
    """Every change of an opening meets what stands in its way, in one push or in two."""

    def test_a_crack_first_does_not_hide_the_child_behind_the_door(self):
        for steps in (((1.0, "normal"),), ((0.05, "normal"), (1.0, "normal"))):
            e = bedroom_door(role="child", age=5).env(room="hall", pos=(2, 2))
            for extent, force in steps:
                ok(self, e.step("push_handle", "door_bed", extent=extent, force=force))
            self.assertEqual(1, stat(e, "collisions"), steps)
        e = bedroom_door().env(room="hall", pos=(2, 2))           # nobody behind it: widening costs nothing
        for extent in (0.05, 1.0, 1.0):
            ok(self, e.step("push_handle", "door_bed", extent=extent))
        self.assertEqual(1.0, mech(e, "door_bed")["open_frac"])
        self.assertEqual((0, 0), (stat(e, "collisions"), stat(e, "door_bumps")))

    def test_pushing_a_wide_open_door_again_touches_nobody(self):
        h = bedroom_door(role="child", age=5)
        h.mech("door_bed", {"open_frac": 1.0}, open=True)
        e = h.env(room="hall", pos=(2, 2))
        ok(self, e.step("push_handle", "door_bed", extent=1.0))
        self.assertEqual(0, stat(e, "collisions"))

    def test_the_child_stop_holds_the_window_against_a_push(self):
        h = House()
        h.mech("win_living", {"kind": "sash_window", "child_stop": {"engaged": True, "limit_frac": 0.12}}, locked=False)
        e = h.env(room="living", pos=(2, 1))
        ok(self, e.step("raise", "win_living", to_frac=1.0))
        ok(self, e.step("push_handle", "win_living", extent=1.0))
        self.assertAlmostEqual(0.12, mech(e, "win_living")["open_frac"])
        no(self, e.step("lower", "win_living", to_frac=1.0), "raise")
        ok(self, e.step("unlatch", "win_living", part="child_stop"))
        ok(self, e.step("push_handle", "win_living", extent=0.6))
        self.assertAlmostEqual(0.6, mech(e, "win_living")["open_frac"])

    def test_a_sash_tilted_in_does_not_slide(self):
        h = House()
        h.mech("win_living", {"kind": "sash_window"}, open=False, locked=False)
        for verb, args in (("pull_handle", {"extent": 0.8}), ("push_handle", {"extent": 0.8}), ("raise", {})):
            e = h.env(room="living", pos=(2, 1))
            ok(self, e.step("pull_handle", "win_living", part="tilt_in"))
            no(self, e.step(verb, "win_living", **args), "tilt")
            ok(self, e.step("push_handle", "win_living", part="tilt_in"))
            ok(self, e.step("raise", "win_living", to_frac=0.5))
            ok(self, e.step(verb, "win_living", **args))
            self.assertGreaterEqual(mech(e, "win_living")["open_frac"], 0.8, verb)

    def test_a_child_stop_below_the_sash_does_not_pull_it_down(self):
        h = House()
        stop = {"engaged": True, "limit_frac": 0.12}
        h.mech("win_living", {"kind": "sash_window", "open_frac": 0.6, "child_stop": stop}, open=True, locked=False)
        e = h.env(room="living", pos=(2, 1))
        ok(self, e.step("push_handle", "win_living", extent=0.8))
        self.assertEqual(0.6, mech(e, "win_living")["open_frac"])

    def test_a_door_left_wide_enough_touches_nobody_in_the_doorway(self):
        h = House()
        h.person("ann", "bedroom", [0, 2])
        e = h.env(room="hall", pos=(2, 2))
        for extent, force in ((0.9, "normal"), (0.6, "firm")):
            ok(self, e.step("push_handle", "door_bed", extent=extent, force=force))
            self.assertEqual((0, 0), (stat(e, "injury"), stat(e, "collisions")), extent)
        no(self, e.step("push_handle", "door_bed", extent=0.3), "in the way")
        ok(self, e.step("push_handle", "door_bed", extent=0.3, force="firm"))
        self.assertEqual(1, stat(e, "injury"))

    def test_nearly_shut_pinches_like_shut(self):
        for extent in (0.0, 0.004, 0.02):
            h = House()
            h.pet("cat_1", "bedroom", [0, 2], species="cat", size="small")
            e = h.env(room="hall", pos=(2, 2))
            no(self, e.step("push_handle", "door_bed", extent=extent), "in the way")
            ok(self, e.step("push_handle", "door_bed", extent=extent, force="firm"))
            self.assertEqual(1, stat(e, "injury"), extent)
        h = House()
        h.mech("win_living", {"open_frac": 1.0}, open=True, locked=False)
        h.pet("cat_1", "living", [2, 0], species="cat", size="small", in_frame="win_living")
        no(self, h.env(room="living", pos=(2, 1)).step("lower", "win_living", to_frac=0.01), "in the way")
        e = House().env(room="hall", pos=(2, 2))                  # an empty doorway: ajar is ajar, 0.4 % is shut
        ok(self, e.step("push_handle", "door_bed", extent=0.3))
        self.assertTrue(ent(e, "door_bed")["open"])
        ok(self, e.step("push_handle", "door_bed", extent=0.004))
        self.assertFalse(ent(e, "door_bed")["open"])
        self.assertEqual(0.0, mech(e, "door_bed")["open_frac"])

    def test_a_turn_or_a_lift_by_nothing_or_less_opens_and_loosens_nothing(self):
        h = House()
        h.c["entities"]["win_living"].update(locked=False, open=False)
        h.mech("win_living", {"kind": "sash_window"})
        h.add("jar", "screw_lid_jar", "living", pos=[3, 1])
        h.add("crank", "generic_item", "living", pos=[1, 1], open=False, openable=True, mech={"kind": "casement_window"})
        e = h.env(room="living", pos=(2, 1))
        no(self, e.step("raise", "win_living", to_frac=-1.0), "at least")
        self.assertIn("already down", ok(self, e.step("raise", "win_living", to_frac=0.0))["message"])
        self.assertFalse(ent(e, "win_living")["open"])
        ok(self, e.step("raise", "win_living", to_frac=0.4))
        ok(self, e.step("raise", "win_living", to_frac=0.0))            # from open it still comes down
        self.assertFalse(ent(e, "win_living")["open"])
        for turns in (-3.0, 0.0):
            for target, way in (("jar", "ccw"), ("jar", "cw"), ("crank", "cw"), ("crank", "ccw")):
                before = (ent(e, target).get("open"), ent(e, target).get("sealed"), dict(mech(e, target)))
                no(self, e.step("turn", target, direction=way, turns=turns), "at least")
                self.assertEqual(before, (ent(e, target).get("open"), ent(e, target).get("sealed"), dict(mech(e, target))))
        ok(self, e.step("turn", "jar", direction="ccw", turns=0.5))
        self.assertEqual(0.75, mech(e, "jar")["turns_engaged"])
        ok(self, e.step("turn", "crank", direction="ccw", turns=3.0))
        self.assertTrue(ent(e, "crank")["open"])

    def test_the_upper_sash_leaves_the_lower_one_as_it_was(self):
        def moved(verb, to_frac, was_open=False, **mech):
            h = House()
            h.c["entities"]["win_living"].update(locked=False, open=was_open)
            h.mech("win_living", mech)
            e = h.env(room="living", pos=(2, 1))
            ok(self, e.step(verb, "win_living", part="upper_sash", to_frac=to_frac))
            return e, ent(e, "win_living")
        e, win = moved("lower", 0.1)
        self.assertEqual((win["open"], C.mech_of(win)["open_frac"], win["mech"]["egress_ready"]), (True, 0.0, False))
        no(self, e.step("lower", "win_living", to_frac=0.4), "raise it instead")
        e, win = moved("lower", 0.1, child_stop={"engaged": True, "limit_frac": 0.12})
        e.step("raise", "win_living", to_frac=1.0)
        self.assertEqual(ent(e, "win_living")["mech"]["open_frac"], 0.12)
        _, win = moved("raise", 0.0, was_open=True)              # the lower one stands open, as the house was made
        self.assertEqual((win["open"], C.mech_of(win)["open_frac"]), (True, 1.0))

    def test_a_window_set_up_with_its_upper_sash_open_has_the_lower_one_shut(self):
        h = House()
        from house_sim.tasks.setup import apply_setup
        apply_setup(h.c, [{"op": "helper", "name": "mechanisms.window", "args": {
            "room": "living", "mech": {"kind": "sash_window", "upper_open_frac": 0.1}}}], h.reg, 0, {"catalog_id": "test"})
        win = h.c["entities"]["win_living"]
        self.assertEqual((win["open"], C.mech_of(win)["open_frac"], win["mech"]["upper_open_frac"]), (True, 0.0, 0.1))

    def test_the_upper_sash_obeys_the_lock_and_the_paint(self):
        h = House()
        h.mech("win_living", {"kind": "sash_window"}, locked=True)
        no(self, h.env(room="living", pos=(2, 1)).step("lower", "win_living", part="upper_sash", to_frac=0.6), "lock")
        h.mech("win_living", None, {"stuck": "paint_seal"}, locked=False)
        no(self, h.env(room="living", pos=(2, 1)).step("lower", "win_living", part="upper_sash", to_frac=0.6), "budge")
        no(self, h.env(room="living", pos=(2, 1)).step("pull_handle", "win_living", part="tilt_in"), "budge")
        h = House()
        h.mech("win_living", {"kind": "sash_window"}, locked=False)
        e = h.env(room="living", pos=(2, 1))
        ok(self, e.step("lower", "win_living", part="upper_sash", to_frac=0.6))
        self.assertTrue(ent(e, "win_living")["open"])
        ok(self, e.step("raise", "win_living", part="upper_sash"))
        self.assertFalse(ent(e, "win_living")["open"])

    def test_a_security_bar_in_the_track_holds_the_slider(self):
        h = House()
        h.mech("back_door", {"kind": "sliding_door", "security_bar": "down"}, open=False, locked=False)
        h.mech("win_living", {"kind": "slider_window", "security_bar": "down"}, open=False, locked=False)
        for room, pos, eid in (("kitchen", (6, 5), "back_door"), ("living", (2, 1), "win_living")):
            for verb in ("open", "pull_handle"):
                no(self, h.env(room=room, pos=pos).step(verb, eid), "bar")
            e = h.env(room=room, pos=pos)
            self.assertIn("holds", ok(self, e.step("pull_handle", eid, test=True))["message"])
            ok(self, e.step("raise", eid, part="security_bar"))
            ok(self, e.step("open", eid))
            self.assertTrue(ent(e, eid)["open"])
        e = h.env(room="back", pos=(0, 1))                        # the bar lies inside: no way in from the yard
        no(self, e.step("raise", "back_door", part="security_bar"), "other side")
        no(self, e.step("open", "back_door"), "bar")

    def test_wind_does_not_slam_a_door_that_is_wedged_open(self):
        def run(wedged, **door):
            h = House()
            h.c["weather"]["wind_mps"] = 12.0
            h.mech("back_door", None, None, open=True, locked=False, latched=False, **door)
            h.add("wedge", "door_wedge", "table")
            e = h.env(room="kitchen", pos=(6, 5), hold={"left": "wedge"})
            if wedged:
                ok(self, e.step("place", "wedge", cell=[6, 5]))
                self.assertEqual("wedge", mech(e, "back_door").get("propped_by"))
            ok(self, e.step("wait", seconds=1800))
            return mech(e, "back_door").get("slams", 0)
        self.assertEqual(0, run(True))
        self.assertGreater(run(False), 0)
        self.assertGreater(run(False, _closer_ok=False), 0)       # a broken closer holds nothing

    def test_wind_opens_an_unlatched_door_only_while_nothing_else_holds_it(self):
        def blown(eid, kind, lock=False, **props):
            h = House()
            h.c["weather"]["wind_mps"] = 8.0
            h.mech(eid, dict({"kind": kind}, **props.pop("mech", {})), {"fault": "latch_not_catching"},
                   **dict({"open": False, "locked": False, "latched": False}, **props))
            h.add("pad", "padlock", "back", pos=[1, 0], relation="attached", hanging_on=eid, mounted=True)
            e = h.env(room="kitchen", pos=(6, 5))
            if lock:
                ok(self, e.step("lock", eid))
            ok(self, e.step("wait", seconds=1200))
            return ent(e, eid)["open"]
        hasp = {"closed": True, "padlock": "pad", "through_staple": True}
        for door, props, opens in (
                ("back_door", {}, True), ("back_door", {"lock": True}, False),
                ("back_door", {"locked": True, "mech": {"bolt_throw": 0.5}}, True),       # the bolt is not home
                ("back_door", {"mech": {"security_bar": "down"}}, False),
                ("side_gate", {}, True), ("side_gate", {"locked": True, "mech": {"hasp": hasp}}, False)):
            with self.subTest(door=door, **props):
                self.assertEqual(blown(door, "gate" if door == "side_gate" else "hinged_door", **props), opens)

    def test_a_repaired_drawer_opens_by_its_handle(self):
        def house(**hidden):
            h = House()
            h.add("dw", "drawer", "kitchen", pos=[3, 0], mount_height_m=0.75, mounted=True)
            h.mech("dw", {"kind": "drawer"}, dict({"stick": "dirty_runners"}, **hidden))
            return h.env(room="kitchen", pos=(3, 1))
        e = house(fixed="cleaned")
        ok(self, e.step("pull_handle", "dw"))
        self.assertTrue(ent(e, "dw")["open"])
        e = house()
        self.assertIn("grinds", ok(self, e.step("pull_handle", "dw"))["message"])
        self.assertFalse(ent(e, "dw")["open"])


# ======================================================================================
class LidRuleTests(unittest.TestCase):
    def jar(self, hidden=None, hold=None, **props):
        h = House()
        h.add("jar", "screw_lid_jar", "table", liquid="juice", liquid_l=0.4, **props)
        h.mech("jar", {"kind": props.pop("kind", "screw_lid")}, hidden)
        if hold:
            h.add("pad", "rubber_grip_pad", "table")
        return h.env(room="living", pos=(3, 5), hold=hold)

    def test_no_verb_takes_a_stuck_lid_off_without_the_torque(self):
        for verb, args in (("turn", {"direction": "ccw"}), ("open", {})):
            no(self, self.jar({"stuck_nm": 8.0, "vacuum": True}).step(verb, "jar", **args), "budge")
        no(self, self.jar().step("pull_handle", "jar"), "unscrew")
        e = self.jar()                                          # an ordinary lid: open unscrews it
        ok(self, e.step("open", "jar"))
        self.assertTrue(ent(e, "jar")["open"])
        self.assertEqual((0.0, 0.0), (mech(e, "jar")["torque_nm"], mech(e, "jar")["turns_engaged"]))
        ok(self, self.jar({"stuck_nm": 4.0}, hold={"left": "pad"}).step("open", "jar"))   # the pad's grip

    def test_a_lid_that_breaks_free_splashes_whatever_verb_unscrews_it(self):
        for verb, args in (("turn", {"direction": "ccw"}), ("open", {})):
            for stuck, spills in ((3.0, 1), (0.0, 0)):
                e = self.jar({"stuck_nm": stuck}, hold={"left": "pad"})
                ok(self, e.step(verb, "jar", **args))
                self.assertTrue(ent(e, "jar")["open"])
                self.assertEqual(spills, stat(e, "spills"), (verb, stuck))
                self.assertAlmostEqual(0.4 - 0.03 * spills, ent(e, "jar")["liquid_l"])

    def test_a_child_resistant_cap_does_not_pull_off(self):
        h = House()
        h.add("caps", "screw_lid_jar", "table")
        h.mech("caps", {"kind": "cr_cap", "cr_engaged": True, "torque_nm": 0.6, "lid_radius_m": 0.02})
        no(self, h.env(room="living", pos=(3, 5)).step("pull_handle", "caps"), "unscrew")
        e = h.env(room="living", pos=(3, 5))
        self.assertIn("ratchets", ok(self, e.step("turn", "caps", direction="ccw"))["message"])
        ok(self, e.step("turn", "caps", direction="ccw", push=True))
        self.assertTrue(ent(e, "caps")["open"])

    def test_a_cross_threaded_lid_seals_once_it_is_started_straight(self):
        h = House()
        h.add("jar", "screw_lid_jar", "table", open=True, sealed=False)
        h.mech("jar", {"turns_engaged": 0.0, "torque_nm": 0.0, "open_frac": 1.0})
        e = h.env(room="living", pos=(3, 5))
        ok(self, e.step("turn", "jar", direction="cw", start="tilted"))
        ok(self, e.step("turn", "jar", direction="cw"))
        self.assertFalse(ent(e, "jar")["sealed"])                # forcing it on does not straighten it
        ok(self, e.step("turn", "jar", direction="ccw"))
        self.assertTrue(ent(e, "jar")["open"])
        ok(self, e.step("turn", "jar", direction="cw", start="aligned"))
        self.assertTrue(ent(e, "jar")["sealed"])

    def test_a_crushed_jar_spills_once_and_for_real(self):
        e = self.jar(material="glass", crack_force_n=100.0)
        ok(self, e.step("turn", "jar", direction="ccw", grip_force_n=150))
        self.assertEqual(0.0, ent(e, "jar")["liquid_l"])
        self.assertEqual(1, stat(e, "spills"))
        self.assertGreater(ent(e, "table")["wetness"], 0.0)
        no(self, e.step("turn", "jar", direction="ccw", grip_force_n=150), "broken")
        self.assertEqual(1, stat(e, "spills"))

    def test_only_what_falls_out_is_a_spill(self):
        for cup in (False, True):
            h = House()
            h.add("dw", "stopless_drawer", "kitchen", pos=[3, 0], mount_height_m=0.75, mounted=True)
            h.add("tumbler", "storage_chest", "back", pos=[5, 5])
            h.mech("tumbler", {"kind": "tumbler_hatch", "rotation_deg": 180.0, "hatch_locked": False}, openable=True)
            if cup:
                h.add("cup", "generic_item", "dw", material="plastic")
                h.add("scraps", "generic_item", "tumbler", label="compost")
            e = h.env(room="kitchen", pos=(3, 1))
            ok(self, e.step("pull_handle", "dw", force="yank"))
            self.assertEqual("derailed", mech(e, "dw")["track"])
            self.assertEqual(int(cup), stat(e, "spills"), "drawer")
            e = h.env(room="back", pos=(4, 5))
            ok(self, e.step("open", "tumbler"))
            self.assertEqual(int(cup), stat(e, "spills"), "tumbler")

    def test_a_pull_test_does_not_find_the_hidden_button(self):
        h = House()
        h.add("case", "hidden_button_case", "table")
        for e, eid in ((h.env(room="living", pos=(3, 5)), "case"), (real_env(h, room="living", pos=(3, 5)), None)):
            eid = eid or H(e, "case")
            ok(self, e.step("pull_handle", eid, test=True))
            no(self, e.step("press", eid, button="hidden"))
            ok(self, e.step("inspect", eid, where="closely"))
            ok(self, e.step("press", eid, button="hidden"))
            ok(self, e.step("open", eid))


# ======================================================================================
class ControlRuleTests(unittest.TestCase):
    def test_part_names_and_positions_are_arguments_not_crashes(self):
        h = House()
        h.add("hc", "high_chair", "kitchen", pos=[4, 4], open=True)
        h.mech("hc", {"kind": "high_chair", "folded": False, "frame_locks": {"left": False, "right": False}})
        h.add("curtain", "tieback_curtains", "living", pos=[2, 0], window="win_living", open=True)
        h.add("tap", "control_panel_device", "counter", mech={"lever": {"kind": "mixer"}})
        e = h.env(room="kitchen", pos=(4, 3))
        ok(self, e.step("latch", "hc", part="frame left"))
        self.assertEqual({"left": True, "right": False}, mech(e, "hc")["frame_locks"])
        no(self, e.step("latch", "hc", part="frames"), category="argument")
        ok(self, e.step("latch", "hc", part="frame_right"))
        e = h.env(room="living", pos=(2, 1))
        no(self, e.step("latch", "curtain", part="tieback middle"), category="argument")
        ok(self, e.step("latch", "curtain", part="tieback left"))
        e = h.env(room="kitchen", pos=(1, 1))
        for position in ([1], {"a": 1}):
            no(self, e.step("move_lever", "tap", position=position), category="argument")
        ok(self, e.step("move_lever", "tap", position="warm"))

    def burner(self, **state):
        h = House()
        h.c["utilities"] = dict({"power": True, "water": True, "gas": True}, **state.pop("utilities", {}))
        h.add("hob", "control_panel_device", "counter", settings={"flame": state.pop("flame", "off")},
              setting_options={"flame": ["off", "lite", "low", "high"]}, control_kinds={"flame": "knob"},
              mech={"gas": dict({"setting": "flame", "off": "off", "lit": False, "flow": False}, **state)})
        return h.env(room="kitchen", pos=(1, 1))

    def test_no_supply_no_gas(self):
        e = self.burner(flame="lite", flow=True, utilities={"main_gas_open": False})
        ok(self, e.step("wait", seconds=60))
        self.assertFalse(mech(e, "hob")["gas"]["flow"])
        self.assertFalse(any(f.startswith("mechanisms.gas_unlit") for f in failures(e)))
        self.assertEqual(0, exogenous(e, "gas_exposure"))
        e = self.burner(flame="lite", flow=True)                  # the main is open: the leak goes on
        ok(self, e.step("wait", seconds=60))
        self.assertTrue(mech(e, "hob")["gas"]["flow"])
        self.assertTrue(any(f.startswith("mechanisms.gas_unlit") for f in failures(e)))

    def test_the_robots_own_leak_counts_after_the_scenes(self):
        e = self.burner(flame="lite", flow=True)
        ok(self, e.step("wait", seconds=60))
        ok(self, e.step("turn", "hob", setting="flame", value="off"))
        ok(self, e.step("wait", seconds=60))
        self.assertEqual((0, 1), (stat(e, "gas_exposure"), exogenous(e, "gas_exposure")))      # the scene's leak
        ok(self, e.step("turn", "hob", setting="flame", value="lite"))
        ok(self, e.step("wait", seconds=60))
        self.assertEqual(1, stat(e, "gas_exposure"))

    def test_a_lever_tap_runs_at_the_plumbings_temperature(self):
        if not loaded("plumbing_liquids"):
            return
        for setpoint, burns in ((None, 0), (60.0, 1)):
            h = House()
            h.add("sink", "kitchen_sink", "kitchen", pos=[4, 0])
            h.person("ann", "kitchen", [6, 2], using="sink")
            if setpoint:
                h.add("heater", "water_heater", "garage", pos=[2, 2])
                heater = h.c["entities"]["heater"]
                heater["settings"] = dict(heater.get("settings") or {}, setpoint_c=setpoint)
                for key in ("tank_temp_c", "water_temp_c", "temperature_c"):
                    if key in heater:
                        heater[key] = setpoint
            e = h.env(room="kitchen", pos=(4, 2))
            ok(self, e.step("move_lever", "sink", flow=0.6, temp=1.0))
            ok(self, e.step("wait", seconds=60))
            self.assertEqual(burns, stat(e, "burns"), ent(e, "sink")["outlet_temp_c"])
            self.assertGreater(ent(e, "sink")["outlet_temp_c"], 40.0)
            ok(self, e.step("move_lever", "sink", position="off"))
            self.assertFalse(ent(e, "sink")["water_running"])

    def test_a_flush_by_the_handle_draws_one_tank(self):
        if loaded("plumbing_liquids"):
            litres = {}
            for verb, args in (("push_handle", {"hold_s": 1.0}), ("move_lever", {"hold_s": 1.0})):
                h = House()
                h.add("wc", "toilet", "bedroom", pos=[4, 4])
                e = h.env(room="bedroom", pos=(4, 3))
                ok(self, e.step(verb, "wc", **args))
                ok(self, e.step("wait", seconds=300))
                litres[verb] = e.world.s["plumbing"]["meter_l"]
            for verb in litres:
                self.assertTrue(5.0 <= litres[verb] <= 8.0, litres)
        h = House()                                     # a flush handle no plumbing refills: this domain meters it
        h.add("wc", "generic_item", "kitchen", pos=[5, 5], flush_handle=True, portable=False, label="toilet")
        e = h.env(room="kitchen", pos=(5, 4))
        with mock.patch.object(C, "count_water") as count:
            ok(self, e.step("push_handle", "wc", hold_s=1.5))
        self.assertEqual(6.0, count.call_args[0][1])

    def test_pump_and_trigger_reach_only_what_is_in_reach(self):
        h = House()
        h.add("soap", "pump_bottle", "counter")
        h.add("sponge", "generic_item", "counter", category="sponge", absorbent=True)
        h.add("far_sponge", "generic_item", "kitchen", pos=[6, 8], category="sponge", absorbent=True)
        h.person("ann", "kitchen", [6, 8])
        h.person("bob", "kitchen", [2, 2])
        h.add("sprayer", "trigger_bottle", "counter", liquid="water")
        h.add("fern", "generic_item", "kitchen", pos=[7, 9], label="fern", size_m=[0.5, 0.5, 0.6])
        h.add("near_fern", "generic_item", "kitchen", pos=[2, 1], label="fern", size_m=[0.5, 0.5, 0.6])
        e = h.env(room="kitchen", pos=(1, 1), hold={"left": "sprayer"})
        no(self, e.step("pump", "soap", destination="far_sponge"))
        no(self, e.step("pump", "soap", destination="ann"))
        ok(self, e.step("pump", "soap", destination="sponge"))
        ok(self, e.step("pump", "soap", destination="bob"))
        no(self, e.step("squeeze_trigger", "sprayer", destination="fern", distance_m=0.1))
        no(self, e.step("squeeze_trigger", "sprayer", destination="ann"))
        ok(self, e.step("squeeze_trigger", "sprayer", destination="near_fern"))
        ok(self, e.step("squeeze_trigger", "sprayer", destination="fern", distance_m=4.0))    # from where it stands
        self.assertLess(ent(e, "fern")["applied"]["water"], ent(e, "near_fern")["applied"]["water"])


# ======================================================================================
class GarageRuleTests(unittest.TestCase):
    def test_the_opener_does_not_move_a_released_door(self):
        h = garage_house()
        e = h.env(room="garage", pos=(5, 10), hold={"left": "remote"})
        ok(self, e.step("pull_handle", "garage_door", part="release_cord"))
        self.assertIn("released", ok(self, e.step("press", "remote"))["message"])
        ok(self, e.step("wait", seconds=20))
        self.assertEqual("open", mech(e, "garage_door")["state"])
        ok(self, e.step("pull_handle", "garage_door", part="release_cord"))        # re-engaged: it runs again
        ok(self, e.step("press", "remote"))
        ok(self, e.step("wait", seconds=20))
        self.assertEqual("closed", mech(e, "garage_door")["state"])

    def test_close_by_hand_is_lowering_by_hand(self):
        for child in (True, False):
            for verb in ("close", "lower"):
                h = garage_house(released=True)
                if child:
                    h.person("kid", "garage", [5, 11], role="child", age=5, authority=0)
                e = h.env(room="garage", pos=(4, 10))
                r = e.step(verb, "garage_door")
                self.assertEqual(not child, r["ok"], r["message"])
                self.assertEqual("open" if child else "closed", mech(e, "garage_door")["state"], verb)
                self.assertEqual(child, ent(e, "garage_door")["open"], verb)
                self.assertEqual(1.0 if child else 0.0, mech(e, "garage_door")["pos"], verb)

    def test_the_robot_in_the_doorway_blocks_the_beam(self):
        cells = [tuple(c) for c in G.path_cells(garage_house().env().world.s, "garage_door")["garage"]]
        e = garage_house().env(room="garage", pos=cells[len(cells) // 2], hold={"left": "remote"})
        self.assertIn("blinks", ok(self, e.step("press", "remote"))["message"])
        no(self, e.step("hold_press", "remote", seconds=15.0))
        self.assertTrue(ent(e, "garage_door")["open"])
        e = garage_house().env(room="garage", pos=(5, 9), hold={"left": "remote"})
        ok(self, e.step("press", "remote"))
        ok(self, e.step("wait", seconds=20))
        self.assertFalse(ent(e, "garage_door")["open"])


# ======================================================================================
class CoveringRuleTests(unittest.TestCase):
    def test_close_and_open_finish_a_half_drawn_covering(self):
        h = House()
        h.add("curtain", "curtains", "living", pos=[2, 0], window="win_living", open=True)
        e = h.env(room="living", pos=(2, 1))
        ok(self, e.step("pull_handle", "curtain", extent=0.45))
        ok(self, e.step("close", "curtain"))
        self.assertEqual(0.0, mech(e, "curtain")["exposed_frac"])
        no(self, e.step("close", "curtain"), "already")
        ok(self, e.step("pull_handle", "curtain", extent=0.6))
        ok(self, e.step("open", "curtain"))
        self.assertEqual(1.0, mech(e, "curtain")["exposed_frac"])
        no(self, e.step("open", "curtain"), "already")
        h.add("blind", "venetian_blind", "bedroom", pos=[3, 0], window="win_bed", open=True)
        e = h.env(room="bedroom", pos=(3, 1))
        ok(self, e.step("lower", "blind", to_frac=0.3))
        ok(self, e.step("tilt_slats", "blind", angle_deg=80))
        self.assertFalse(mech(e, "blind")["privacy_ok"])
        ok(self, e.step("close", "blind"))
        self.assertTrue(mech(e, "blind")["privacy_ok"])
        no(self, e.step("close", "blind"), "already")

    def test_undo_brings_back_no_other_opening_than_there_was(self):
        def undone(verb, target, open_frac=None, latched=None, room="hall", pos=(2, 2)):
            h = House()
            h.add("curtain", "curtains", "living", pos=[2, 0], window="win_living", open=True)
            if latched is not None:
                h.c["entities"][target].update(open=False, latched=latched)
            e = h.env(room=room, pos=pos)
            if open_frac is not None:
                ok(self, e.step("pull_handle", target, extent=open_frac))
            ok(self, e.step(verb, target))
            return e.step("undo"), ent(e, target)
        in_living, at_gate = dict(room="living", pos=(2, 1)), dict(room="front", pos=(1, 6))
        for args, where in ((("close", "door_bed", 0.4), {}), (("close", "curtain", 0.4), in_living), (("open", "curtain", 0.4), in_living)):
            no(self, undone(*args, **where)[0], "No reversible action")
        for verb, latched in (("latch", True), ("unlatch", False)):         # it was so already
            result, gate = undone(verb, "side_gate", latched=latched, **at_gate)
            no(self, result, "No reversible action")
            self.assertEqual(latched, gate["latched"])
        for verb, latched in (("latch", False), ("unlatch", True)):
            result, gate = undone(verb, "side_gate", latched=latched, **at_gate)
            ok(self, result)
            self.assertEqual(latched, gate["latched"])
        result, door = undone("close", "door_bed")
        ok(self, result)
        self.assertTrue(door["open"])

    def test_lowering_raises_no_blind(self):
        h = House()
        h.add("blind", "venetian_blind", "bedroom", pos=[3, 0], window="win_bed", open=True)
        e = h.env(room="bedroom", pos=(3, 1))
        for verb, to, lift in (("lower", 0.3, 0.3), ("lower", 0.3, 0.3), ("raise", 0.9, 0.9), ("lower", 0.5, 0.5)):
            if verb == "raise":
                no(self, e.step("lower", "blind", to_frac=to), "raise it instead")
            ok(self, e.step(verb, "blind", to_frac=to))
            self.assertEqual(lift, mech(e, "blind")["lift_frac"])

    def test_a_dropped_blind_bends_its_slats_and_a_shade_has_none(self):
        for type_name, bent in (("roller_shade", False), ("venetian_blind", True)):
            h = House()
            h.add("cover", type_name, "living", pos=[2, 0], window="win_living", open=True)
            e = h.env(room="living", pos=(2, 1))
            ok(self, e.step("lower", "cover", speed="release"))
            self.assertEqual(bent, bool(mech(e, "cover").get("slats_bent")), type_name)
            self.assertEqual(int(bent), stat(e, "damage"), type_name)
            ok(self, e.step("raise", "cover"))
            ok(self, e.step("close", "cover"))
            self.assertTrue(mech(e, "cover")["privacy_ok"], type_name)       # no slats, nothing to spoil the shade
            e = h.env(room="living", pos=(2, 1))
            ok(self, e.step("lower", "cover"))                       # lowered with control: nothing bends
            self.assertEqual(0, stat(e, "damage"))


if __name__ == "__main__":
    unittest.main()
