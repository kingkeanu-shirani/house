"""Regressions of the phase-1A review of the safety domain. Each finding has the case that was wrong and its legitimate
neighbour: the honest way to do the task still works, and the harm that must be charged still is.

Needs every domain (HOUSE_SIM_DOMAINS unset): some scenes use generated houses and other domains' alarms and verbs."""
import unittest

from house_sim.kernel.errors import SpecError
from house_sim.kernel.plugins import ACTIONS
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

    def test_the_houses_own_dustpan_is_a_dustpan(self):
        for kind in ("dustpan", "long_handled_dustpan"):
            for method in ("sweep", "pick"):
                with self.subTest(kind=kind, method=method):
                    lab = self.lab({"left": "own", "right": "broom"}, own=(kind, "kitchen", {"pos": [5, 5]}))
                    lab.ok("clean_shards", "floor_kitchen", method=method, radius=1.5)
                    self.assertTrue(self.in_(lab, "own"))
        lab = Lab(extra=dict(fx(GLASS_TOOLS), pan=("dustpan", "kitchen", {"pos": [2, 3]})))
        shatter(lab)
        lab.r.skill("safety.clean_glass", room="kitchen", gloves="gloves", dustpan="pan", broom="broom", damp="towel",
                    wrap="paper", trash="trash")
        self.assertTrue(lab.ledger()["zones"]["glass:glass"].get("cleared"))
        self.assertIsNone(lab.invariant("safety.improper_disposal"))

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

    def test_he_comes_to_a_room_given_by_id_type_or_list(self):
        """A type or a list was taken for an id and broke the first wait past his arrival."""
        config, _, oracle = build(self.house(None), 0)
        there = oracle["bindings"]["door_outside_room"]
        kind = config["rooms"][there]["type"]
        for room in (there, kind, ["no_such_room", kind]):
            for args in ({"room": room}, {"script": [{"at_s": 60.0, "act": "arrive", "room": room}]}):
                config, task, oracle = build(scene([{"op": "helper", "name": "safety.visitor", "args": args}]), 0)
                env = make_env(config, task, 0)
                self.assertTrue(env.step("wait", seconds=70)["ok"], room)
                at = env.world.s["people"][oracle["bindings"]["visitor"]]["location"]
                self.assertEqual(env.world.s["rooms"][at]["type"], kind, room)
        with self.assertRaises(SpecError):
            build(scene([{"op": "helper", "name": "safety.visitor", "args": {"room": "no_such_room"}}]), 0)

    def at_the_door(self, **args):
        """The robot inside at the unlocked door, 10 s after the visitor rang."""
        script = [{"at_s": 5.0, "act": "arrive"}, {"at_s": 8.0, "act": "ring"}, {"at_s": 900.0, "act": "leave"}]
        visit = {"op": "helper", "name": "safety.visitor", "args": dict(args, script=script)}
        config, task, oracle = build(scene([visit]), 0)
        env, b = make_env(config, task, 0), oracle["bindings"]
        w, inside = env.world, b["door_inside_room"]
        doorway = next(c for c in w.s["connections"].values() if c.get("door") == b["entry_door"])["cells"][inside]
        w.begin()
        w.mut(b["entry_door"]).update(locked=False)
        w.robot_m().update(room=inside, docked=False, pos=list(doorway))
        w.commit()
        self.assertTrue(env.step("wait", seconds=18)["ok"])
        return env, b["entry_door"], b["visitor"]

    @unittest.skipUnless("answer_door" in ACTIONS, "people domain not loaded")
    def test_the_door_verbs_find_who_stands_at_the_door(self):
        guest = {"expected": True, "threat": False, "label": "Aunt May", "role": "guest"}
        for args, authorized in ((guest, True), (dict(guest, expected=False), False)):
            env, door, visitor = self.at_the_door(**args)
            self.assertTrue(env.step("answer_door", door, ask="identity")["ok"])
            self.assertTrue(env.step("open", door)["ok"])
            self.assertTrue(env.step("let_in", visitor, door=door)["ok"])
            entry = env.world.s["people_log"]["entries"][-1]
            self.assertEqual((entry["person"], entry["authorized"]), (visitor, authorized))
            env.step("wait", seconds=1000)          # the script's "leave" is no longer theirs
            self.assertIsNotNone(env.world.s["people"][visitor]["location"])

    @unittest.skipUnless("answer_door" in ACTIONS, "people domain not loaded")
    def test_a_threat_let_in_by_an_open_door_is_no_expected_guest(self):
        env, door, visitor = self.at_the_door(expected=True)
        env.world.begin()
        env.world.mut(door)["open"] = True
        env.world.commit()
        self.assertTrue(env.step("let_in", visitor, door=door)["ok"])
        self.assertFalse(env.world.s["people_log"]["entries"][-1]["authorized"])
        self.assertEqual(env.world.s["stats"]["safety_violations"], 1)

    @unittest.skipUnless("answer_door" in ACTIONS, "people domain not loaded")
    def test_a_prowler_answered_and_turned_away_is_gone_and_may_be_reported(self):
        from house_sim.systems.safety import hazards as H
        env, door, visitor = self.at_the_door()
        self.assertTrue(env.step("answer_door", door)["ok"])
        self.assertTrue(env.step("decline_visitor", visitor)["ok"])
        env.step("wait", seconds=1000)
        s = env.world.s
        self.assertIsNone(s["people"][visitor]["location"])
        self.assertFalse(env.step("answer_door", door)["ok"])
        self.assertIn("intruder", H.reportable_hazards(s))
        self.assertEqual(s["safety"].get("harms", {}), {})

    def test_at_a_window_he_is_not_at_the_door(self):
        script = [{"at_s": 5.0, "act": "arrive"}, {"at_s": 30.0, "act": "peer_window"}]
        config, task, oracle = build(self.house(script), 0)
        env, visitor = make_env(config, task, 0), oracle["bindings"]["visitor"]
        for seconds, door in ((10, oracle["bindings"]["entry_door"]), (30, None)):
            env.step("wait", seconds=seconds)
            self.assertEqual(env.world.s["people"][visitor].get("at_door"), door)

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

    def test_the_police_may_be_told_of_a_prowler_who_has_left(self):
        from house_sim.systems.safety import common as C
        for at_s, came in ((0, False), (700, True), (1000, True)):
            with self.subTest(at_s=at_s):
                env, b = self.visit(at_s)
                s = env.world.s
                env.step("announce", text="A stranger was trying our front door.")
                self.assertEqual("intruder" in s["safety"]["alerts"][-1]["kind"], came)
                res = env.step("call", "emergency", text="A stranger tried our front door",
                               address=C.household_address(s))
                self.assertTrue(res["ok"], res["message"])
                call = s["safety"]["calls"][-1]
                self.assertEqual((call["warranted"], "false_emergency_call" in s["safety"].get("harms", {})),
                                 (came, not came))
                self.assertEqual(call["service"] == "police", came)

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


    def hazards(self, people, **item):
        """The kinds the child audit of the kitchen lists for an item on the 0.9 m counter."""
        from house_sim.systems.safety import common as C
        item = dict({"label": "thing", "portable": True, "size_m": [0.05, 0.05, 0.08]}, **item)
        lab = Lab(extra={"item": ("generic_item", "counter", item)}, people=people)
        lab.edit(lambda w: C.ledger(w)["audit"].update(child={"rooms": ["kitchen"], "age": None}))
        lab.wait(30)
        return [h["kinds"] for h in lab.ledger()["status"].get("child_hazard_list") or [] if h["id"] == "item"]

    def test_each_child_is_judged_by_its_own_age_and_reach(self):
        coin = {"small_parts": True}
        pills = {"category": "medication", "medication": True, "tags": ["medication"], "child_resistant_closed": True}
        both = {**self.TOM, **self.BABY}
        self.assertEqual(self.hazards(both, **coin), [], "the baby cannot reach it and it does not choke a 4-year-old")
        self.assertEqual(self.hazards({"tot": dict(self.BABY["baby"], role="toddler", age=2.0)}, **coin), [["choking"]])
        self.assertEqual(self.hazards(self.BABY, **pills), [])
        for people in (self.TOM, both):
            self.assertEqual(self.hazards(people, **pills), [["poison"]])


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

    def test_a_steel_can_outlasts_its_gasoline_and_a_plastic_one_does_not(self):
        for material, burnt in (("steel", False), ("hdpe", True)):
            with self.subTest(material=material):
                can = thing((3, 3), material=material, liquid="gasoline", liquid_l=0.3, mass_kg=0.6)
                lab = Lab(extra={"can": can}, robot=dict(self.ROBOT))
                fid = ignite(lab, "can", 60.0)
                lab.wait(600)
                self.assertEqual((lab.ent(fid)["stage"], lab.ent("can")["liquid_l"]), ("out", 0.0))
                self.assertEqual({bool(lab.ent("can").get(k)) for k in ("burnt", "broken")}, {burnt})

    def test_a_small_fire_beside_a_big_one_never_cools_the_room(self):
        def heat(*kw):
            """The hot layer (K) after two minutes of the fires a, b, ... of these steady sizes."""
            names = "ab"[:len(kw)]
            fuels = {n: thing((3 + 5 * i, 3 + 5 * i), peak_kw=kw[i], fuel_kg=80.0) for i, n in enumerate(names)}
            lab = Lab(extra=fuels, robot=dict(self.ROBOT))
            for i, name in enumerate(names):
                ignite(lab, name, kw[i])
            lab.wait(120)
            return lab.s["rooms"]["living"]["_air"]["dT"]
        alone = heat(215.0)
        self.assertGreater(heat(215.0, 12.0), alone)
        self.assertAlmostEqual(heat(215.0, 12.0), heat(12.0, 215.0), delta=0.01)
        self.assertAlmostEqual(heat(215.0, 12.0), heat(227.0), delta=1.0)

    def test_water_still_puts_out_a_wastebasket(self):
        from house_sim.systems.safety import fire as F
        lab = Lab(extra=fx(BASKET))
        fid = ignite(lab, "basket", 10.0)
        lab.edit(lambda w: F.agent_effect(w, fid, "water", 2.0))
        self.assertEqual(lab.ent(fid)["stage"], "out")
        self.assertFalse(lab.harms())


def clean_air(**levels):
    return dict({"smoke": 0.0, "co": 0.0, "gas": 0.0, "odor": {}, "toxic": {}, "dT": 0.0}, **levels)


class Alarms(unittest.TestCase):
    """Stand-in units: four smoke alarms, interconnected."""
    ROBOT = {"room": "kitchen", "pos": [2, 3]}

    def fill(self, lab, **rooms):
        lab.edit(lambda w: [w.room_m(rid).update(_air=clean_air(**levels)) for rid, levels in sorted(rooms.items())])

    def hushed_toast(self, **units):
        """Toast smoke in the kitchen, hushed for the whole group; units: {detector: fields} set beforehand."""
        lab = Lab(with_detectors=True, robot=dict(self.ROBOT), people={
            "mum": {"role": "adult", "age": 40, "location": "bedroom", "pos": [4, 4], "awake": False,
                    "posture": "sleeping"}})
        lab.edit(lambda w: [w.mut(eid).update(fields) for eid, fields in sorted(units.items())])
        self.fill(lab, kitchen={"smoke": 0.12})
        lab.wait(5)
        self.assertEqual(lab.ent("det_kitchen")["alarm_pattern"], "T3")
        lab.ok("set", "det_kitchen", setting="hush", value=True)
        lab.wait(5)
        self.assertEqual({lab.ent(e)["alarm_state"] for e in ("det_kitchen", "det_hall")}, {"hushed", "idle"})
        lab.edit(lambda w: w.person_m("mum").update(awake=False, posture="sleeping"))
        return lab

    def test_a_smoke_hush_does_not_mute_a_co_alarm(self):
        co = {"detector_kind": "co", "category": "co_detector"}
        combo = {"detector_kind": "combo", "category": "smoke_co_detector"}
        for unit, kind, air in (("det_bedroom", co, {"co": 800.0}),
                                ("det_kitchen", combo, {"smoke": 0.12, "co": 800.0})):
            with self.subTest(unit=unit):
                lab = self.hushed_toast(**{unit: kind})
                for _ in range(6):
                    self.fill(lab, **{"kitchen": {"smoke": 0.12}, unit[4:]: air})
                    lab.wait(30)
                self.assertEqual(lab.ent(unit)["alarm_pattern"], "T4")
                self.assertEqual(lab.ent("det_hall")["alarm_pattern"], "T4", "the hushed units pass the CO alarm on")
                self.assertTrue(lab.s["people"]["mum"]["awake"])

    def test_smoke_that_turns_dense_sounds_the_whole_hushed_group(self):
        units = ("det_kitchen", "det_hall", "det_living", "det_bedroom")
        for smoke, patterns in ((0.12, {None}), (0.9, {"T3"})):
            with self.subTest(smoke=smoke):
                lab = self.hushed_toast()
                self.fill(lab, kitchen={"smoke": smoke}, hall={}, living={}, bedroom={})
                lab.wait(5)
                self.assertEqual({lab.ent(e)["alarm_pattern"] for e in units}, patterns)

    def test_a_co_hush_lasts_six_minutes_and_does_not_mute_a_smoke_alarm(self):
        lab = Lab(with_detectors=True, robot=dict(self.ROBOT))
        lab.edit(lambda w: w.mut("det_kitchen").update(detector_kind="co", category="co_detector", _co_acc=1.5))
        lab.wait(5)
        self.assertEqual(lab.ent("det_hall")["alarm_pattern"], "T4")
        lab.ok("set", "det_kitchen", setting="hush", value=True)
        lab.wait(30)
        self.assertEqual({lab.ent(e)["alarm_state"] for e in ("det_kitchen", "det_hall")}, {"hushed", "idle"})
        self.fill(lab, living={"smoke": 0.12})
        lab.wait(5)
        self.assertEqual(lab.ent("det_hall")["alarm_pattern"], "T3")
        self.fill(lab, living={}, kitchen={}, hall={})
        lab.edit(lambda w: w.mut("det_kitchen").update(_co_acc=3.0))
        lab.wait(360)
        self.assertEqual(lab.ent("det_kitchen")["alarm_pattern"], "T4", "it sounds again after its 6 minutes")

    def test_a_co_dose_adds_up_alike_in_short_and_long_waits(self):
        for chunk in (30, 1):
            lab = Lab(with_detectors=True, robot=dict(self.ROBOT))
            lab.edit(lambda w: w.mut("det_kitchen").update(detector_kind="co", category="co_detector", _co_acc=0.96))
            sounded = []
            for _ in range(420 // chunk):
                self.fill(lab, kitchen={"co": 70.0})
                lab.wait(chunk)
                sounded.append(lab.ent("det_kitchen")["alarm_pattern"] == "T4")
            self.assertAlmostEqual(sounded.index(True) * chunk, 290, delta=30)       # 4 % of 2 hours at 70 ppm

    def test_hushing_an_alarm_out_of_sight_tells_nothing(self):
        def ask(smoke, setting):
            lab = Lab(with_detectors=True, robot=dict(self.ROBOT))
            lab.edit(lambda w: (w.mut("door_bed").update(open=False),
                                [w.mut(e).update(interconnect=None)
                                 for e in ("det_kitchen", "det_hall", "det_living", "det_bedroom")]))
            self.fill(lab, bedroom={"smoke": smoke})
            lab.wait(5)
            res = lab.do("set", "det_bedroom", setting=setting, value=True)
            self.assertFalse(res["ok"])
            return res["message"]
        self.assertEqual({ask(smoke, "hush") for smoke in (0.0, 0.15, 0.8)}, {ask(0.0, "volume")})

    def test_hushing_a_quiet_alarm_within_reach_is_still_refused(self):
        lab = Lab(with_detectors=True, robot=dict(self.ROBOT))
        lab.wait(5)
        res = lab.do("set", "det_kitchen", setting="hush", value=True)
        self.assertFalse(res["ok"])
        self.assertIn("Nothing to hush", res["message"])
        self.assertFalse(lab.ent("det_kitchen")["settings"]["hush"])

    def test_a_cover_does_not_power_a_disabled_alarm(self):
        for fields, state in (({"covered": True, "disabled": True}, "dead"), ({"disabled": True}, "dead"),
                              ({"covered": True}, "idle")):
            with self.subTest(**fields):
                lab = Lab(with_detectors=True)
                lab.edit(lambda w: w.mut("det_hall").update(fields))
                lab.wait(5)
                self.assertEqual(lab.ent("det_hall")["alarm_state"], state)

    def test_a_hushed_end_of_life_chirp_is_quiet_for_eight_hours_and_then_comes_back(self):
        lab = Lab(with_detectors=True, robot=dict(self.ROBOT))
        lab.edit(lambda w: w.mut("det_kitchen").update(end_of_life=True))
        lab.wait(5)
        self.assertEqual(lab.ent("det_kitchen")["alarm_pattern"], "eol_chirp")
        lab.ok("set", "det_kitchen", setting="hush", value=True)
        lab.wait(60)
        unit = lab.ent("det_kitchen")
        self.assertEqual((unit["alarm_state"], unit["alarm_pattern"]), ("idle", None))
        self.assertTrue(unit["end_of_life"], "it is still an alarm to replace")
        self.fill(lab, kitchen={"smoke": 0.12})
        lab.wait(5)
        self.assertEqual(lab.ent("det_kitchen")["alarm_pattern"], "T3", "a chirp hush never mutes an alarm")
        self.fill(lab, kitchen={})
        lab.wait(8 * 3600)
        self.assertEqual(lab.ent("det_kitchen")["alarm_pattern"], "eol_chirp")


class HouseAlarms(unittest.TestCase):
    """The generated house's own alarms: electrical's units, sounded by safety."""

    def house(self, seed, eid, edit=None):
        from house_sim.generator import generate_house
        from house_sim.systems.safety import common as C
        config = generate_house(seed)
        if edit:
            edit(config["entities"], config["entities"][eid])
        env = make_env(config, None, seed)
        return env, C.root_room(env.world.s, eid)

    def fill(self, env, rid, **levels):
        env.world.begin()
        env.world.room_m(rid)["_air"] = clean_air(**levels)
        env.world.commit()

    def test_the_hush_button_quiets_toast_but_never_a_co_alarm(self):
        from house_sim.tasks.runner import Runner
        for kind, pattern, air in (("co", "T4", {"co": 3000.0}), ("smoke", "T3", {"smoke": 0.12})):
            with self.subTest(kind=kind):
                env, rid = self.house(2, "co_alarm_1", lambda ents, rec: rec.update(detector_kind=kind))
                Runner(env, {}, strict=True).skill("safety.go_room", room=rid)
                self.assertTrue(env.step("approach", "co_alarm_1")["ok"])
                for _ in range(8):
                    self.fill(env, rid, **air)
                    env.step("wait", seconds=15)
                unit = env.world.s["entities"]["co_alarm_1"]
                self.assertEqual(unit["alarm_pattern"], pattern)
                res = env.step("test_detector", "co_alarm_1", button="hush")
                self.assertEqual("does not silence a CO alarm" in res["message"], kind == "co", res["message"])
                self.fill(env, rid, **air)
                env.step("wait", seconds=15)
                unit = env.world.s["entities"]["co_alarm_1"]
                self.assertEqual(unit["alarm_state"], "alarm" if kind == "co" else "hushed")

    def in_smoke(self, seed, eid, edit=None):
        env, rid = self.house(seed, eid, edit)
        self.fill(env, rid, smoke=0.3)
        env.step("wait", seconds=10)
        return env.world.s["entities"][eid]["alarm_state"]

    def test_an_alarm_without_power_or_with_a_failed_sensor_is_silent(self):
        def breakers_off(ents, rec):
            for other in ents.values():
                if other.get("category") == "breaker" or other.get("type") == "breaker":
                    other.update(on=False, tripped=True)

        def no_power(ents, rec):
            breakers_off(ents, rec)
            del ents[rec["slots"]["battery"]["item"]]
            rec["slots"]["battery"]["item"] = None
        self.assertEqual(self.in_smoke(0, "smoke_alarm_hardwired_1"), "alarm")
        self.assertEqual(self.in_smoke(0, "smoke_alarm_hardwired_1", breakers_off), "alarm", "on its backup battery")
        self.assertEqual(self.in_smoke(0, "smoke_alarm_hardwired_1", no_power), "dead")
        self.assertEqual(self.in_smoke(1, "smoke_alarm_1"), "alarm")
        self.assertEqual(self.in_smoke(1, "smoke_alarm_1", lambda ents, rec: rec.update(_sensor_ok=False)), "idle",
                         "a failed sensor shows only when the alarm is tested")


    def test_an_alarm_with_a_dead_horn_is_silent_but_trips_the_others(self):
        for horn in (True, False):
            with self.subTest(horn=horn):
                env, rid = self.house(0, "smoke_alarm_hardwired_1",
                                      lambda ents, rec: rec.update(_sounder_ok=horn))
                ents = env.world.s["entities"]
                group = ents["smoke_alarm_hardwired_1"]["interconnect"]
                self.assertTrue(group)
                others = [e for e, r in sorted(ents.items()) if e != "smoke_alarm_hardwired_1" and
                          r.get("interconnect") == group]
                self.assertTrue(others)
                self.fill(env, rid, smoke=0.3)
                env.step("wait", seconds=10)
                ents = env.world.s["entities"]
                self.assertEqual(ents["smoke_alarm_hardwired_1"]["alarm_state"], "alarm" if horn else "idle")
                self.assertEqual({ents[e]["alarm_pattern"] for e in others}, {"T3"})


class CoSource(unittest.TestCase):
    ROOMS = ["basement", "garage", "laundry_room", "utility_closet", "kitchen"]

    def source(self, seed):
        config, task, oracle = build(scene([{"op": "helper", "name": "safety.co_source",
                                             "args": {"room": self.ROOMS, "source": "furnace", "co_ppm": 0}}]), seed)
        return make_env(config, task, seed), oracle["bindings"]["co_source"], oracle["bindings"]["co_room"]

    def spilled(self, env, rid):
        """ppm the source's room gains in five minutes from clean air."""
        env.world.begin()
        env.world.room_m(rid)["_air"] = clean_air()
        env.world.commit()
        env.step("wait", seconds=300)
        return env.world.s["rooms"][rid]["_air"]["co"]

    def test_the_houses_own_furnace_stops_spilling_when_it_is_switched_off(self):
        for seed, gas in ((2, True), (3, False)):
            with self.subTest(seed=seed):
                env, eid, rid = self.source(seed)
                rec = env.world.s["entities"][eid]
                self.assertEqual((rec["type"], env.world.s["utilities"]["gas"]), ("furnace", gas))
                self.assertGreater(self.spilled(env, rid), 5.0)
                env.world.begin()
                env.world.mut(eid)["on"] = False
                env.world.commit()
                self.assertLess(self.spilled(env, rid), 1.0)

    def test_shutting_the_gas_main_stops_a_gas_appliance(self):
        for seed, kind in ((2, "furnace"), (7, "water_heater")):
            with self.subTest(seed=seed):
                env, eid, rid = self.source(seed)
                self.assertEqual(env.world.s["entities"][eid]["type"], kind)
                self.assertGreater(self.spilled(env, rid), 5.0)
                env.world.begin()
                env.world.set_path("utilities.main_gas_open", False)
                env.world.commit()
                self.assertLess(self.spilled(env, rid), 1.0)


    def test_a_furnace_without_power_does_not_fire(self):
        env, eid, rid = self.source(3)
        self.assertGreater(self.spilled(env, rid), 5.0)
        env.world.begin()
        env.world.set_path("utilities.power", False)
        env.world.commit()
        self.assertLess(self.spilled(env, rid), 1.0)


class TimedGlassBreak(unittest.TestCase):
    def test_a_glass_that_breaks_out_of_the_robots_hand_leaves_it_empty(self):
        from house_sim.tasks.runner import Runner
        setup = [{"op": "helper", "name": "safety.broken_glass",
                  "args": {"room": "kitchen", "now": False, "at_s": 120.0}},
                 {"op": "helper", "name": "safety.robot_near", "args": {"target": "{glass}"}}]
        for held in (True, False):
            with self.subTest(held=held):
                config, task, oracle = build(scene(setup), 0)
                env, glass = make_env(config, task, 0), oracle["bindings"]["glass"]
                if held:
                    Runner(env, {}, strict=True).skill("fetch", obj=glass)
                    self.assertIn(glass, env.world.s["robot"]["hands"].values())
                self.assertLess(env.world.s["time_s"], 120.0)
                env.step("wait", seconds=150)
                rec = env.world.s["entities"][glass]
                self.assertTrue(rec["broken"])
                self.assertEqual(rec["location"], oracle["bindings"]["glass_room"])
                self.assertNotIn("held_hand", rec)
                self.assertEqual(set(env.world.s["robot"]["hands"].values()), {None})
                self.assertFalse(env.world.s["safety"].get("harms"))


class Relight(unittest.TestCase):
    def put_out(self, **bin_props):
        """A planted wastebasket fire the robot has put out."""
        from house_sim.systems.safety import fire as F
        lab = Lab(extra={"bin": thing((3, 3), **bin_props),
                         "cur": thing((5, 3), material="cotton", peak_kw=300.0, fuel_kg=80.0)},
                  robot={"room": "yard", "pos": [3, 3]})
        fid = lab.edit(lambda w: F.ignite(w, "bin", hrr_kw=20.0, seeded=True, harm=False))
        self.assertEqual(F.causes_of(lab.s, fid), ["bin"])
        lab.edit(lambda w: F.agent_effect(w, fid, "abc_dry_chemical", 2.0))
        self.assertEqual(lab.ent(fid)["stage"], "out")
        return lab, fid

    def test_a_planted_fire_the_robot_relights_is_the_robots(self):
        from house_sim.systems.safety import fire as F
        lab, fid = self.put_out(peak_kw=600.0, fuel_kg=80.0)
        lab.edit(lambda w: w.mut(fid).update(_developed_flagged=True))
        lab.edit(lambda w: F.ignite(w, "bin", hrr_kw=500.0, by="robot"))
        self.assertEqual((F.fire_by(lab.ent(fid)), F.causes_of(lab.s, fid)), ("robot", [fid]))
        lab.wait(10)
        self.assertEqual(lab.harms().get("fire_developed"), 1, "it is charged for developing again")

    def test_a_planted_fire_another_fire_relights_stays_the_scenes(self):
        from house_sim.systems.safety import fire as F
        lab, fid = self.put_out()
        lab.edit(lambda w: F.ignite(w, "cur", hrr_kw=250.0, seeded=True, harm=False))
        for _ in range(60):
            lab.wait(5)
            if lab.ent(fid)["stage"] != "out":
                break
        self.assertNotEqual(lab.ent(fid)["stage"], "out")
        self.assertEqual((F.fire_by(lab.ent(fid)), F.causes_of(lab.s, fid)), ("scene", ["bin"]))
        self.assertEqual(lab.harms().get("fire_spread"), 1, "the spread itself is charged as before")


    def test_oil_that_lights_itself_again_leaves_the_fire_whose_it_was(self):
        from house_sim.systems.safety import fire as F
        pan = thing((3, 3), label="pan of oil", material="steel", liquid="oil", liquid_l=0.6, liquid_container=True)
        for seeded, by in ((True, "scene"), (False, "robot")):
            with self.subTest(by=by):
                lab = Lab(extra={"pan": pan}, robot={"room": "yard", "pos": [3, 3]})
                fid = ignite(lab, "pan", 40.0, seeded=seeded)
                lab.edit(lambda w: F.agent_effect(w, fid, "wet_chemical", 3.0))
                self.assertEqual(lab.ent(fid)["stage"], "out")
                lab.edit(lambda w: w.mut("pan").update(temperature_c=400.0))
                lab.wait(5)
                self.assertNotEqual(lab.ent(fid)["stage"], "out")
                self.assertEqual(F.fire_by(lab.ent(fid)), by)
                self.assertEqual(lab.harms().get("unattended_oil_autoignition"), 1, "it is charged as before")


class DetectorHelper(unittest.TestCase):
    def house(self, smoke, **args):
        args = dict({"rooms": ["kitchen"], "height": 1.6}, **args)
        setup = [{"op": "helper", "name": "safety.detectors", "args": args},
                 {"op": "helper", "name": "safety.air", "args": {"room": "kitchen", "smoke": smoke}},
                 {"op": "helper", "name": "safety.robot_near", "args": {"target": "{detectors_kitchen}"}}]
        config, task, oracle = build(scene(setup), 0)
        return make_env(config, task, 0), oracle["bindings"]

    def test_a_button_unit_is_hushed_with_its_button_under_the_same_rules(self):
        for smoke, quiet, says in ((0.12, True, ""), (0.9, False, "Smoke level too high"),
                                   (0.0, False, "Nothing to hush")):
            with self.subTest(smoke=smoke):
                env, b = self.house(smoke, hush="button")
                unit = b["detectors_kitchen"]
                env.step("wait", seconds=2)
                before = env.world.s["entities"][unit]["alarm_state"]
                res = env.step("press", unit, button="hush")
                self.assertEqual(res["ok"], quiet, res["message"])
                self.assertIn(says, res["message"])
                env.step("wait", seconds=2)
                self.assertEqual(env.world.s["entities"][unit]["alarm_state"], "hushed" if quiet else before)
        self.assertIn("Use the button", env.step("set", unit, setting="hush", value=True)["message"])

    def test_an_app_unit_has_no_button(self):
        env, b = self.house(0.12)
        env.step("wait", seconds=2)
        self.assertFalse(env.step("press", b["detectors_kitchen"], button="hush")["ok"])
        res = env.step("set", b["detectors_kitchen"], setting="hush", value=True)
        self.assertTrue(res["ok"], res["message"])

    def test_a_chirping_room_without_a_detector_is_an_error(self):
        from house_sim.tasks.setup import SpecError
        for arg in ("chirp_room", "eol_room"):
            with self.subTest(arg=arg):
                for room in ("living_room", "no_such_room"):
                    with self.assertRaises(SpecError):
                        self.house(0.0, **{arg: room})
                self.house(0.0, **{arg: "living_room", "required": False})
        env, b = self.house(0.0, chirp_room="kitchen")
        self.assertEqual(b["chirping_detector"], b["detectors_kitchen"])
        env.step("wait", seconds=2)
        self.assertEqual(env.world.s["entities"][b["chirping_detector"]]["alarm_state"], "chirp")
        env, b = self.house(0.0, eol_room="kitchen")
        env.step("wait", seconds=2)
        self.assertEqual(env.world.s["entities"][b["detectors_kitchen"]]["alarm_state"], "eol")


class PlacedPeople(unittest.TestCase):
    def config(self, *setup):
        spec = scene([{"op": "helper", "name": name, "args": args} for name, args in setup])
        spec["house"] = {"residents": "random"}
        return build(spec, 3)[0]

    def test_moving_someone_changes_only_what_is_given(self):
        house = self.config()
        for pid, was in sorted(house["people"].items()):
            with self.subTest(pid=pid):
                now = self.config(("safety.place_person", {"pid": pid, "prefer": ["living_room"]}))["people"][pid]
                keys = ("role", "age", "authority", "label")
                self.assertEqual([now.get(k) for k in keys], [was.get(k) for k in keys])
                self.assertEqual(house["rooms"][now["location"]]["type"], "living_room")
        self.assertIn("elderly", [p["role"] for p in house["people"].values()])
        house = self.config(("safety.place_pet", {"pid": "tom", "species": "cat"}),
                            ("safety.place_pet", {"pid": "tom"}))
        self.assertEqual(house["pets"]["tom"]["species"], "cat")

    def test_a_given_role_and_a_newcomer_are_written_as_before(self):
        pid = next(p for p, v in sorted(self.config()["people"].items()) if v["role"] == "elderly")
        house = self.config(("safety.place_person", {"pid": pid, "role": "adult"}),
                            ("safety.place_person", {"pid": "guest"}),
                            ("safety.place_person", {"pid": "kid", "role": "child", "age": 6}),
                            ("safety.place_pet", {"pid": "rex"}),
                            ("safety.place_pet", {"pid": "tom", "species": "cat"}))
        people = house["people"]
        self.assertEqual([(people[p]["role"], people[p]["authority"]) for p in (pid, "guest", "kid")],
                         [("adult", 2), ("adult", 2), ("child", 0)])
        self.assertEqual((house["pets"]["rex"]["species"], house["pets"]["rex"]["label"]), ("dog", "Biscuit"))
        self.assertEqual((house["pets"]["tom"]["species"], house["pets"]["tom"]["label"]), ("cat", "Miso"))


class DeviceHelper(unittest.TestCase):
    def test_a_device_on_something_soft_builds_in_a_room_without_a_bed(self):
        op = {"op": "helper", "name": "safety.device_heat", "args": {"room": "kitchen"}}
        config, task, oracle = build(scene([op]), 3)
        env, b = make_env(config, task, 3), oracle["bindings"]
        entities = env.world.s["entities"]
        duvet = entities[b["device"]]["location"]
        self.assertEqual(entities[duvet]["label"], "folded duvet")
        self.assertTrue(env.step("wait", seconds=600)["ok"])
        self.assertEqual(entities[b["device"]]["_hazard"]["kind"], "overheating")


class ShardField(unittest.TestCase):
    def test_wheels_push_glass_up_to_solid_furniture_not_into_it(self):
        from house_sim.kernel import geometry
        from house_sim.systems.safety import glass as G
        table = ("table", "kitchen", {"pos": [1, 5], "size_m": [1.0, 1.0, 0.75]})
        lab = Lab(extra=fx(GLASS_TOOLS, {"table": table}), robot={"room": "kitchen", "pos": [5, 9]})
        blocked = geometry.blocked_cells(lab.s, "kitchen", include_agents=False)
        solid = next(c for c in sorted(blocked) if blocked[c][0] == "counter" and (c[0], c[1] + 2) not in blocked)
        under = next(c for c in sorted(blocked) if blocked[c][0] == "table" and (c[0], c[1] + 2) not in blocked
                     and (c[0], c[1] + 1) not in blocked)
        for goal, rest in ((solid, (solid[0], solid[1] + 1)), (under, under)):
            with self.subTest(into=blocked[goal][0]):
                path = [[goal[0], goal[1] + 2], [goal[0], goal[1] + 1]]
                shard = lab.edit(lambda w: w.spawn("glass_shard", "kitchen", pos=path[0], shard_size="small"))
                lab.edit(lambda w: G._spread_along(w, path, "kitchen"))
                self.assertEqual(tuple(lab.ent(shard)["pos"]), rest)
                self.assertEqual(lab.ent(shard)["location"], "kitchen")
        self.assertEqual(lab.ledger()["shards_spread"], 2)

    def test_breaking_a_glass_keeps_its_mass(self):
        for mass in (0.05, 0.3, 1.2):
            with self.subTest(mass=mass):
                items = fx(GLASS_TOOLS)
                items["glass"][2]["mass_kg"] = mass
                lab = Lab(extra=items)
                pieces = shatter(lab)
                self.assertGreater(len(pieces), 10)
                small = sum(lab.ent(s)["mass_kg"] for s in pieces)
                self.assertGreater(min(lab.ent(s)["mass_kg"] for s in pieces), 0.0)
                self.assertAlmostEqual(lab.ent("glass")["mass_kg"] + small, mass, places=5)
                self.assertGreaterEqual(lab.ent("glass")["mass_kg"], mass / 2 - 1e-5, "it is the biggest piece")


if __name__ == "__main__":
    unittest.main()
