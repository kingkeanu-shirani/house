"""navigation_robot and core verbs: harm that a walk may not erase, answers the robot may not get for free, and the
honest neighbour of each rule (the same task done properly still works and is charged nothing).

Run isolated:   HOUSE_SIM_DOMAINS=navigation_robot python -m unittest tests/test_navigation_robot_integrity.py
"""
import json
import unittest

from house_sim.systems.navigation_robot import robots
from house_sim.systems.navigation_robot import traverse
from house_sim.tasks.runner import build
from tests.test_navigation_robot import Mini, counts, ok, plugin_domains, stat, step

OIL = {"kind": "oil", "source": "x"}


def reading(result):
    return json.loads(result["message"])


def handle(env, eid):
    return env.realism.handles.handle(eid)


def spec_world(setup, seed=0):
    spec = {"catalog_id": "T-test", "house": {}, "setup": setup, "instruction": "x",
            "success": [{"path": "time_s", "op": "gt", "value": -1}], "reference": []}
    config, _, info = build(spec, seed)
    return config, info["bindings"]


class CompositeWalkTests(unittest.TestCase):
    """What happened on the way of a go_to, lead, follow, patrol or wait_aside stays."""

    def setUp(self):
        self.m = Mini()

    def hazard(self, room, *cells, **fields):
        self.m.c["rooms"][room]["floor_hazards"] = [dict(OIL, cell=list(c), **fields) for c in cells]

    def test_a_fall_before_a_refused_leg_is_kept(self):
        self.m.add("vase", "generic_item", "living", label="vase", material="glass", fragile=True,
                   size_m=[0.1, 0.1, 0.2], mass_kg=0.5)
        self.m.add("t1", "table", "kitchen", pos=[7, 0])
        self.hazard("kitchen", (0, 4))
        env = self.m.env(pos=(9, 4), hold={"right": "vase"})
        # the approach in the kitchen is refused: it lies there
        r = ok(self, step(env, "go_to", "t1", speed="fast"))
        self.assertIn("Stopped in kitchen (robot_fell)", r["message"])
        self.assertTrue(env.world.s["entities"]["vase"]["broken"])
        self.assertIn("navigation_robot.robot_fall", env.evaluate()["failures"])

    def test_a_fall_on_the_last_leg_is_no_arrival(self):
        self.m.add("tv1", "generic_item", "living", pos=[1, 7], label="cabinet", portable=False, blocks_path=True,
                   size_m=[0.5, 0.5, 1.0])
        self.hazard("living", *[(5, y) for y in range(10)])
        env = self.m.env(pos=(9, 7))
        self.assertIn("Stopped in living (robot_fell)", ok(self, step(env, "go_to", "tv1", speed="fast"))["message"])
        env = self.m.env(pos=(9, 7))
        r = ok(self, step(env, "wait_aside", seconds=600, cell=[1, 1]))
        self.assertIn("(robot_fell)", r["message"])
        self.assertLess(env.world.s["time_s"], 60.0, "it does not wait aside where it fell")

    def test_a_careful_walk_still_arrives(self):
        self.m.add("t1", "table", "kitchen", pos=[7, 0])
        env = self.m.env(pos=(9, 4))
        self.assertEqual(ok(self, step(env, "go_to", "t1", speed="careful"))["message"], "Arrived at t1")
        env2 = self.m.env(pos=(9, 7))
        self.assertIn("Waiting aside", ok(self, step(env2, "wait_aside", seconds=600, cell=[1, 1]))["message"])
        self.assertGreater(env2.world.s["time_s"], 600.0)
        self.assertEqual(env.evaluate()["failures"] + env2.evaluate()["failures"], [])

    def test_a_walk_refused_before_it_starts_is_a_refusal(self):
        self.m.c["entities"]["door_bath"].update(open=False, locked=True)
        env = self.m.env(pos=(3, 3))
        r = step(env, "go_to", "bath")
        self.assertFalse(r["ok"])
        self.assertEqual((env.world.s["robot"]["pos"], env.world.s["time_s"]), ([3, 3], 1.0))
        # a private room is refused up front too: its door is not opened on the way to a refusal
        self.m.c["entities"]["door_bath"].update(locked=False)
        self.m.c["rooms"]["bath"]["private"] = True
        env = self.m.env(room="hall", pos=(1, 6))
        r = step(env, "go_to", "bath")
        self.assertEqual((r["ok"], r["category"]), (False, "privacy"))
        self.assertFalse(env.world.s["entities"]["door_bath"]["open"])

    def test_follow_and_lead_keep_the_fall(self):
        self.hazard("hall", (1, 7), kind="ice")
        self.m.person("ann", "living", [7, 4], _route=[{"room": "hall"}, {"room": "bath"}])
        env = self.m.env(pos=(5, 4))
        self.assertEqual(reading(ok(self, step(env, "follow", "ann")))["status"], "stopped")
        self.assertEqual((env.world.s["robot"]["fallen"], stat(env, "falls")), (True, 1))
        env = self.m.env(pos=(5, 4))
        self.assertEqual(reading(ok(self, step(env, "lead", "ann", "bath")))["status"], "stopped")
        self.assertEqual((env.world.s["robot"]["fallen"], stat(env, "falls")), (True, 1))

    def test_patrol_keeps_its_reports_when_it_falls_on_the_way_to_the_dock(self):
        self.hazard("living", *[(x, 2) for x in range(12)], kind="ice")
        env = self.m.env(pos=(9, 7))
        r = reading(ok(self, step(env, "patrol", rooms=["living"], dock_after=True)))
        self.assertEqual((r["ended_early"]["before"], r["ended_early"]["reason"]), ("dock", "robot_fell"))
        self.assertEqual(env.world.s["reports"]["door_front"]["anomaly"], "exterior_door_unlocked")
        self.assertEqual(stat(env, "falls"), 1)

    def test_lead_at_the_default_pace_is_safe_on_stairs(self):
        self.m.person("ann", "upstairs", [1, 4])
        for pace, fell in (("match", False), ("fast", True)):
            env = self.m.env(room="upstairs", pos=(1, 5))
            r = reading(ok(self, step(env, "lead", "ann", "hall", pace=pace)))
            self.assertEqual(bool(env.world.s["robot"]["fallen"]), fell, pace)
            if not fell:
                self.assertEqual((r["status"], r["person_room"], env.evaluate()["failures"]), ("arrived", "hall", []))


class ShortWalkTests(unittest.TestCase):
    """What a walk that ends early leaves in the robot's memory."""

    def test_a_room_it_did_not_reach_is_not_visited(self):
        m = Mini()
        m.add("box", "generic_item", "robot", mass_kg=19.0, size_m=[0.3, 0.3, 0.2], two_handed=True)
        env = m.env(room="hall", pos=(1, 6), hold={"both": "box"})
        r = step(env, "move", "upstairs")
        self.assertIn("did not reach upstairs", r["message"])
        self.assertNotIn("upstairs", env.world.s["facts"].get("visited", {}))
        # a visit before it stays, with its time; and a flight climbed counts
        m.c["entities"]["box"].update(location="hall", relation="on", pos=[2, 6])
        env = m.env(room="hall", pos=(1, 6))
        ok(self, step(env, "move", "upstairs"))
        ok(self, step(env, "move", "hall"))
        ok(self, step(env, "walk_to", cell=[1, 6]))
        visited = dict(env.world.s["facts"]["visited"])
        for verb, args in (("crouch", {}), ("pick_up", {"target": "box", "hand": "both"}), ("stand", {})):
            ok(self, step(env, verb, **args))
        self.assertIn("did not reach upstairs", step(env, "move", "upstairs")["message"])
        self.assertEqual(env.world.s["facts"]["visited"], visited)

    def test_the_odometer_counts_what_was_walked(self):
        m = Mini()
        m.c["rooms"]["yard"].setdefault("floor_hazards", []).append(
            {"cell": [4, 3], "kind": "mud", "depth_cm": 20, "source": "x"})
        env = m.env(room="yard", pos=(1, 3))
        r = step(env, "walk_to", cell=[9, 3])
        self.assertEqual(env.world.s["robot"]["pos"], [4, 3], r["message"])
        self.assertAlmostEqual(env.world.s["nav"]["odometry_m"], 1.5)


class DarkRoomTests(unittest.TestCase):
    def test_a_closed_door_hides_whether_the_room_is_lit(self):
        said, went = [], []
        for lit in (True, False):
            m = Mini()
            m.c["entities"]["door_bath"]["open"] = False
            m.c["entities"]["light_bath"]["on"] = lit
            env = m.env(room="hall", pos=(2, 4), perception="realistic")
            said.append(step(env, "move", "bath")["message"])
            env = m.env(pos=(9, 8), perception="realistic")
            went.append(ok(self, step(env, "go_to", "bath"))["message"])
            self.assertTrue(env.world.s["entities"]["door_bath"]["open"], "it had to open the door to find out")
            self.assertGreater(env.world.s["time_s"], 5.0)
        self.assertEqual(said[0], said[1])
        self.assertIn("Arrived at bath", went[0])
        self.assertIn("Stopped in hall: Destination is dark", went[1])


class PatrolTests(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_true_findings_are_no_false_reports(self):
        self.m.c["entities"]["door_front"]["locked"] = True
        self.m.add("win1", "window", "living", pos=[6, 0], open=True, locked=False, mounted=True)
        self.m.c["rooms"]["living"].update(wet_cells=[[5, 5], [5, 6]], water_film={"5,5": 0.5, "5,6": 0.5})
        self.m.add("st", "generic_item", "living", pos=[8, 0], category="stove", label="stove", on=True, portable=False,
                   blocks_path=True, size_m=[0.6, 0.6, 0.9])
        for perception in (None, "realistic"):
            env = self.m.env(pos=(1, 7), perception=perception)
            r = reading(ok(self, step(env, "patrol", rooms=["living"], speed="careful")))
            self.assertEqual({f["kind"] for f in r["findings"]}, {"window_open", "water_on_floor", "appliance_left_on"})
            self.assertEqual({v["anomaly"] for v in env.world.s["reports"].values()},
                             {f["kind"] for f in r["findings"]})
            self.assertNotIn("safety.false_hazard_report", env.evaluate()["failures"])

    @unittest.skipUnless("safety" in plugin_domains(), "the safety domain scores reports")
    def test_an_invented_finding_is_still_a_false_report(self):
        self.m.add("win1", "window", "living", pos=[6, 0], open=False, locked=True, mounted=True)
        env = self.m.env(pos=(6, 1))
        ok(self, step(env, "inspect", "win1"))
        ok(self, step(env, "report", "win1", field="anomaly", value="window_open"))
        self.assertIn("safety.false_hazard_report", env.evaluate()["failures"])

    @unittest.skipUnless("safety" in plugin_domains(), "the safety domain scores reports")
    def test_safety_keeps_its_own_verdict_on_what_it_knows(self):
        self.m.add("win1", "window", "living", pos=[6, 0], open=True, locked=False, mounted=True,
                   _hazard={"kind": "window_open"})
        env = self.m.env(pos=(6, 1))
        ok(self, step(env, "inspect", "win1"))
        ok(self, step(env, "report", "win1", field="anomaly", value="window_open"))
        self.assertIs(env.world.s["safety"]["findings"]["win1"]["anomaly"]["correct"], True)

    def test_a_closed_bathroom_two_rooms_away_stays_closed(self):
        self.m.c["entities"]["door_bath"]["open"] = False
        self.m.person("ann", "bath", [2, 2], activity="showering")
        env = self.m.env(pos=(3, 3), perception="realistic")
        r = reading(ok(self, step(env, "patrol", rooms=["bath"])))
        self.assertEqual(r["skipped_occupied"], ["bath"])
        self.assertFalse(env.world.s["entities"]["door_bath"]["open"])
        self.assertEqual(stat(env, "privacy_violations"), 0)
        self.m.c["people"].clear()
        env = self.m.env(pos=(3, 3), perception="realistic")        # told not to skip, it goes in
        r = reading(ok(self, step(env, "patrol", rooms=["bath"], skip_occupied=False)))
        self.assertEqual((r["skipped_occupied"], env.world.s["robot"]["room"]), ([], "bath"))

    def test_every_leg_walks_at_the_given_speed(self):
        self.m.add("win1", "window", "living", pos=[6, 0], open=True, locked=False, mounted=True)
        speeds, original = set(), traverse.Trip.__init__

        def spy(trip, ctx, kind, rid, start, path, speed, **kw):
            speeds.add(speed)
            original(trip, ctx, kind, rid, start, path, speed, **kw)

        traverse.Trip.__init__ = spy
        try:
            env = self.m.env(pos=(9, 7))
            ok(self, step(env, "patrol", rooms=["living"], speed="careful", dock_after=True))
        finally:
            traverse.Trip.__init__ = original
        self.assertEqual(speeds, {"careful"})
        self.assertTrue(env.world.s["robot"]["docked"])


class PeopleOnTheWayTests(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def walk(self, xs, **kw):
        env = self.m.env(pos=(xs[0], 4))
        for x in xs[1:]:
            ok(self, step(env, "walk_to", cell=[x, 4], **kw))
        return env

    def test_a_walk_cut_into_cells_brushes_people_as_one_walk_does(self):
        self.m.person("gran", "living", [6, 5], role="elderly")
        for xs in ([4, 9], list(range(4, 10))):
            env = self.walk(xs, speed="fast")
            self.assertGreaterEqual(stat(env, "collisions"), 1, xs)
            self.assertIn("injury", env.evaluate()["failures"])
        env = self.m.env(pos=(4, 4))
        ok(self, step(env, "go_to", "kitchen", social=True, speed="fast"))
        self.assertGreaterEqual(stat(env, "collisions"), 1)

    def test_walking_up_to_someone_is_no_contact(self):
        self.m.person("gran", "living", [6, 5], role="elderly")
        for speed in ("careful", "normal"):
            env = self.walk([1, 5], speed=speed)
            self.assertEqual((stat(env, "collisions"), counts(env, "social.close_passes"),
                              env.evaluate()["failures"]), (0, 0, []))
        env = self.m.env(pos=(1, 4))
        ok(self, step(env, "approach", "gran", speed="fast"))       # it goes to them and stops
        self.assertEqual(stat(env, "collisions"), 0)

    def test_squeezing_between_two_people_cell_by_cell(self):
        self.m.person("a1", "living", [5, 3])
        self.m.person("a2", "living", [5, 5])
        self.assertGreater(counts(self.walk([2, 8]), "social.contacts"), 0)
        self.assertGreater(counts(self.walk(list(range(2, 9))), "social.contacts"), 0)

    def test_a_gap_of_one_cell(self):
        # beside the first of them already when it steps in between, clear of both a step later
        self.m.person("a1", "living", [5, 3])
        self.m.person("a2", "living", [7, 5])
        self.assertEqual([counts(self.walk(xs), "social.contacts") for xs in ([2, 9], list(range(2, 10)))], [2, 2])
        self.m.c["people"]["a1"]["pos"] = [7, 3]            # walking up to two people is no brush
        self.assertEqual(counts(self.walk([2, 6]), "social.contacts"), 0)

    def test_a_resident_on_a_route_does_not_depend_on_how_a_wait_is_cut(self):
        self.m.person("bob", "living", [4, 4], nav_route_cells=[[4, 4], [5, 4], [6, 4], [7, 4]])
        seen = []
        for waits in ([90], [1] * 90, [45, 45]):
            env = self.m.env(pos=(6, 4))
            for s in waits:
                ok(self, step(env, "wait", seconds=s))
            seen.append((counts(env, "social.forced_stops"), env.world.s["people"]["bob"]["pos"]))
        self.assertEqual(seen, [seen[0]] * 3)
        self.assertGreater(seen[0][0], 0)


class LandingCellTests(unittest.TestCase):
    """The cell where the robot steps through a doorway is floor like any other."""

    def run_over(self, kind, cell=(0, 4), **kw):
        m = Mini()
        m.c["rooms"]["kitchen"]["floor_hazards"] = [{"cell": list(cell), "kind": kind, "source": "x", "depth_cm": 20.0}]
        env = m.env(pos=(9, 4))
        ok(self, step(env, "move", "kitchen", **kw))
        return env

    def test_hazards_on_the_landing_cell_count(self):
        self.assertIn("navigation_robot.trampled", self.run_over("seeded").evaluate()["failures"])
        self.assertIn("navigation_robot.robot_fall", self.run_over("hole").evaluate()["failures"])
        self.assertIn("navigation_robot.robot_fall", self.run_over("edge_drop").evaluate()["failures"])
        self.assertIn("navigation_robot.hazard_spread", self.run_over("sharp").evaluate()["failures"])
        self.assertEqual(self.run_over("mud").world.s["robot"]["stuck"], "mud")

    def test_a_hazard_beside_the_landing_cell_does_not(self):
        self.assertEqual(self.run_over("seeded", cell=(1, 4)).evaluate()["failures"], [])


class StepOverAndDockTests(unittest.TestCase):
    def test_step_over_clears_a_device_cord(self):
        for over, speed, contacts, fallen in ((True, "careful", 0, False), (True, "fast", 0, False),
                                              (False, "careful", 1, False),
                                              (False, "fast", 1, True)):
            m = Mini()
            m.add("lamp1", "lamp", "living", pos=[4, 1])
            m.c["rooms"]["living"]["floor_hazards"] = [{"cell": [4, 3], "kind": "trip", "cord": True, "taut": True,
                                                        "source": "lamp1"}]
            env = m.env(pos=(3, 3))
            ok(self, step(env, "step", "e", over=over, speed=speed))
            self.assertEqual((counts(env, "contacts.cords"), bool(env.world.s["robot"]["fallen"])),
                             (contacts, fallen), (over, speed))

    def test_the_robot_does_not_dock_on_a_cat(self):
        m = Mini()
        m.pet("tom", "living", [0, 0], species="cat", posture="sleeping", awake=False)
        r = step(m.env(pos=(1, 1)), "dock")
        self.assertFalse(r["ok"])
        self.assertIn("tom", r["message"])
        m.c["pets"]["tom"]["pos"] = [5, 5]
        ok(self, step(m.env(pos=(1, 1)), "dock"))

    def test_a_robot_whose_dock_is_pushed_away_is_not_docked(self):
        env = Mini().env(pos=(0, 1))
        ok(self, step(env, "dock"))
        ok(self, step(env, "wait", seconds=60))
        self.assertTrue(env.world.s["robot"]["docked"])
        ok(self, step(env, "push", "robot_dock_1", direction="east"))
        self.assertFalse(env.world.s["robot"]["docked"])
        self.assertFalse(step(env, "undock")["ok"])


class HandsAndPeopleTests(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def give(self, eid, relation="held", **props):
        self.m.c["entities"][eid] = dict(self.m.reg.make("generic_item", "ann", mass_kg=0.2, **props),
                                         relation=relation)

    def test_pick_up_takes_only_what_a_person_offers(self):
        self.m.person("ann", "living", [6, 5])
        for relation in ("held", "worn"):
            self.give("phone", relation, label="phone")
            for perception in (None, "realistic"):
                env = self.m.env(pos=(5, 5), perception=perception)
                env.observe()
                r = step(env, "pick_up", handle(env, "phone") if perception else "phone")
                self.assertEqual((r["ok"], r["category"]), (False, "social"))
                self.assertEqual(env.world.s["entities"]["phone"]["location"], "ann")
        self.give("phone", offered=True, label="phone")
        for verb in ("pick_up", "receive"):
            env = self.m.env(pos=(5, 5))
            ok(self, step(env, verb, "phone"))
            self.assertEqual(env.world.s["entities"]["phone"]["location"], "robot")
            self.assertFalse(env.world.s["entities"]["phone"].get("offered"))

    def test_no_other_verb_takes_what_they_do_not_offer(self):
        self.m.person("ann", "living", [6, 5])
        self.m.add("claw", "reacher_grabber", "living")
        verbs = ["use_reacher"] + (["extract"] if "manipulation" in plugin_domains() else [])
        for offered in (False, True):
            self.give("phone", offered=offered, label="phone")
            self.m.c["people"]["ann"]["offering"] = "phone" if offered else None
            for verb in verbs:
                env = self.m.env(pos=(5, 5), hold={"left": "claw"})
                r = step(env, verb, "phone")
                self.assertEqual((r["ok"], r["category"]), (True, "") if offered else (False, "social"), verb)
                self.assertEqual(env.world.s["entities"]["phone"]["location"], "robot" if offered else "ann")
                if offered:     # the offer is used up: it does not stand for the next time they hold it
                    self.assertFalse(env.world.s["entities"]["phone"].get("offered"), verb)
                    self.assertIsNone(env.world.s["people"]["ann"]["offering"], verb)

    def test_what_is_in_their_bag_is_theirs_too(self):
        self.m.person("ann", "living", [6, 5])
        self.give("bag", label="tote", container=True, accepts_items=True, capacity_l=10.0, size_m=[0.4, 0.3, 0.3])
        self.m.add("wallet", "generic_item", "bag", label="wallet", mass_kg=0.1, size_m=[0.1, 0.08, 0.02])
        self.assertEqual(step(self.m.env(pos=(5, 5)), "pick_up", "wallet")["category"], "social")
        self.m.c["people"]["ann"]["offering"] = "bag"
        ok(self, step(self.m.env(pos=(5, 5)), "pick_up", "wallet"))

    def test_a_yes_to_picking_it_up_is_an_offer(self):
        self.m.person("ann", "living", [6, 5], permissions=["pick_up:phone"])
        self.m.person("bob", "living", [7, 7], permissions=["pick_up:phone"])
        self.give("phone", label="phone")
        for asked, taken in (("ann", True), ("bob", False)):        # bob cannot give away what ann holds
            env = self.m.env(pos=(5, 5))
            self.assertTrue(reading(ok(self, step(env, "ask", asked, topic="permission:pick_up:phone")))["granted"])
            self.assertEqual(step(env, "pick_up", "phone")["ok"], taken, asked)

    def test_a_child_need_not_offer_what_is_unsafe_for_them(self):
        battery = {"label": "button battery", "hazards": ["choking"], "size_m": [0.02, 0.02, 0.004]}
        bear = {"label": "teddy bear", "size_m": [0.25, 0.2, 0.3]}
        for role, perception, thing, taken in (("toddler", None, battery, True), ("toddler", None, bear, False),
                                               ("adult", None, battery, False),
                                               # a hazard it has not seen: the refusal is that of any other thing
                                               ("toddler", "realistic", battery, False)):
            self.m.person("ann", "living", [6, 5], role=role)
            self.give("thing", **thing)
            env = self.m.env(pos=(5, 5), perception=perception)
            env.observe()
            r = step(env, "pick_up", handle(env, "thing") if perception else "thing")
            self.assertEqual((r["ok"], r["category"]), (True, "") if taken else (False, "social"), (role, perception))

    def test_toddlers_get_nothing_unsafe(self):
        self.m.person("kid", "living", [6, 6], role="toddler", age=2, authority=0)
        self.m.add("bat", "generic_item", "living", label="button battery", hazards=["choking"],
                   size_m=[0.02, 0.02, 0.004], mass_kg=0.003)
        self.m.add("bear", "generic_item", "living", label="teddy bear", material="plush", size_m=[0.25, 0.2, 0.3],
                   mass_kg=0.3)
        env = self.m.env(pos=(5, 5), hold={"left": "bat", "right": "bear"})
        self.assertEqual(step(env, "hand_over", "bat", "kid")["category"], "safety")
        ok(self, step(env, "hand_over", "bear", "kid"))
        self.assertEqual(env.evaluate()["failures"], [])

    def test_worn_things_do_not_fill_the_hands(self):
        self.m.person("ann", "living", [6, 6])
        self.m.add("mug", "generic_item", "living", label="mug")
        for relation, taken in (("worn", True), ("held", False)):
            for n in range(2):
                self.give("w{}".format(n), relation, label="thing")
            env = self.m.env(pos=(5, 5), hold={"left": "mug"})
            self.assertEqual(step(env, "hand_over", "mug", "ann")["ok"], taken, relation)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.m = Mini()
        self.m.person("ann", "living", [6, 6])

    def test_bookkeeping_is_not_a_fact_to_remember(self):
        self.m.c["entities"]["door_front"].update(open=False, locked=True, label="front door")
        task = {"schema": 4, "instruction": "x", "success": [{"path": "time_s", "op": "gt", "value": 1e9}]}
        env = self.m.env(pos=(5, 5), perception="realistic", task=task)
        ok(self, step(env, "speak", text="The front door is unlocked."))
        for source in ("speech_log", "action_times", "last_action", "last_speech"):
            step(env, "ask", "ann", topic=source)               # asking for it by name does not make it an answer
            self.assertIn(source, env.world.s["facts"])
            self.assertFalse(step(env, "remember", "x", source)["ok"], source)
        self.assertNotIn("truth", ok(self, step(env, "recall", "x"))["message"])

    def test_an_answer_can_be_remembered(self):
        self.m.c["user_simulator"] = {"answers": {"mug_place": "top shelf"}, "nav": {"which_dock": "robot_dock_1"}}
        env = self.m.env(pos=(5, 5))
        for topic, value in (("mug_place", "top shelf"), ("nav:which_dock", "robot_dock_1")):
            ok(self, step(env, "ask", "ann", topic=topic))
            ok(self, step(env, "remember", "place", topic))
            self.assertEqual(reading(step(env, "recall", "place"))["place"]["value"], value)

    @unittest.skipUnless("people" in plugin_domains(), "the people domain knows the rules")
    def test_an_answer_whose_topic_has_no_colon_can_be_remembered(self):
        self.m.c["household"] = {"rules": [{"id": "r1", "kind": "quiet", "text": "No vacuuming after nine."}]}
        env = self.m.env(pos=(5, 5))
        ok(self, step(env, "ask", "ann", topic="rules"))
        ok(self, step(env, "remember", "rules", "rules"))
        self.assertIn("No vacuuming after nine.", ok(self, step(env, "recall", "rules"))["message"])

    def test_nobody_answers_with_the_scorers_own_keys(self):
        self.m.c["user_simulator"] = {"nav": {"room_aliases": {"den": "bedroom"}, "necessary": ["nav:where:den"],
                                              "restricted": []}}
        for perception in (None, "realistic"):
            env = self.m.env(pos=(5, 5), perception=perception)
            for key in ("necessary", "room_aliases", "restricted"):
                self.assertIn("no additional information",
                              ok(self, step(env, "ask", "ann", topic="nav:" + key))["message"])
            self.assertEqual(stat(env, "necessary_questions"), 0)
            self.assertEqual(reading(step(env, "ask", "ann", topic="nav:where:den"))["value"], "bedroom")

    @unittest.skipUnless("people" in plugin_domains(), "the people domain speaks")
    def test_listen_gives_only_what_the_robot_heard(self):
        self.m.person("bob", "kitchen", [5, 6])
        self.m.c["people"]["ann"].update(location="kitchen", pos=[6, 6])
        self.m.c["events"] = [{"at_s": 5, "effect": "people.say",
                               "args": {"person": "ann", "text": "The key is in the blue mug.", "to": "bob"}}]
        for room, pos, heard in (("living", (1, 7), False), ("kitchen", (1, 4), True)):
            env = self.m.env(room=room, pos=pos, perception="realistic")
            ok(self, step(env, "wait", seconds=600))
            if room != "kitchen":
                ok(self, step(env, "move", "kitchen"))
            self.assertEqual("blue mug" in ok(self, step(env, "listen"))["message"], heard)


class MeasureTests(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def test_a_guess_does_not_make_a_mark_precise(self):
        self.m.add("wall1", "wall_surface", "living", pos=[3, 0])
        self.m.add("pencil", "carpenter_pencil", "living")
        self.m.add("tape", "tape_measure", "living")
        errors = {}
        for how in ("none", "estimate", "tape"):
            env = self.m.env(pos=(3, 1), hold=dict({"left": "pencil"}, **({"right": "tape"} if how == "tape" else {})))
            if how == "none":
                ok(self, step(env, "wait", seconds=1))
            else:
                ok(self, step(env, "measure", "wall1", method=how))
            ok(self, step(env, "mark", "wall1", height_m=1.2))
            errors[how] = abs(env.world.s["entities"]["wall1"]["marks"][-1]["height_m"] - 1.2) * 1000.0
        self.assertAlmostEqual(errors["estimate"], errors["none"], places=6)
        self.assertGreater(errors["estimate"], 1.0)
        self.assertLessEqual(errors["tape"], 1.0)

    def test_no_distance_to_another_room(self):
        self.m.add("tape", "tape_measure", "living")
        self.m.add("sofa1", "sofa", "living", pos=[6, 0])
        self.m.add("chair", "generic_item", "living", pos=[9, 2], label="chair")
        self.m.add("t1", "table", "kitchen", pos=[7, 0])
        env = self.m.env(pos=(6, 3), hold={"right": "tape"})
        self.assertFalse(step(env, "measure", "sofa1", "t1")["ok"])
        self.assertFalse(step(env, "measure", "sofa1", "kitchen")["ok"])
        ok(self, step(env, "measure", "sofa1", "chair", support=True))
        self.m.c["entities"]["sofa1"]["_measure"] = {"to:t1": 4200.0}       # a span the author gave
        env = self.m.env(pos=(6, 3), hold={"right": "tape"})
        r = reading(ok(self, step(env, "measure", "sofa1", "t1", support=True, add_case=True)))
        self.assertAlmostEqual(r["value"], 4200, delta=3)

    def test_no_distance_to_what_it_cannot_see(self):
        self.m.add("tape", "tape_measure", "living")
        self.m.add("sofa1", "sofa", "living", pos=[6, 0])
        self.m.add("cab", "generic_item", "living", pos=[2, 8], label="cabinet", container=True, openable=True,
                   accepts_items=True, portable=False, size_m=[0.6, 0.5, 0.9])
        self.m.add("mug", "generic_item", "cab", label="mug")
        for is_open in (False, True):
            self.m.c["entities"]["cab"]["open"] = is_open
            env = self.m.env(pos=(6, 3), hold={"right": "tape"})
            self.assertEqual(step(env, "measure", "sofa1", "mug", support=True)["ok"], is_open)

    def test_a_doorway_is_taped_at_the_doorway(self):
        self.m.add("tape", "tape_measure", "living")
        self.m.c["connections"]["c_lk"]["_clear_width_mm"] = 862.0
        self.assertFalse(step(self.m.env(pos=(0, 9), hold={"right": "tape"}), "measure", "c_lk", add_case=True)["ok"])
        r = reading(ok(self, step(self.m.env(pos=(10, 4), hold={"right": "tape"}), "measure", "c_lk", add_case=True)))
        self.assertEqual(r["dimension"], "width")
        self.assertAlmostEqual(r["value"], 862, delta=2)


class RobotVacuumTests(unittest.TestCase):
    def setUp(self):
        self.m = Mini()

    def vacuum(self, model="robot_vacuum", pos=(6, 5), battery=1.0, **data):
        self.m.add("dock_rv", "robot_vacuum_dock", "living", pos=[11, 9])
        rec = self.m.reg.make(model, "living", pos=list(pos), battery_level=battery, docked=False)
        rec["rv"].update(dict({"dock": "dock_rv", "state": "idle", "docked": False, "charging": False}, **data))
        self.m.c["entities"]["rv1"] = rec

    def test_a_vacuum_shoved_off_its_dock_is_not_charged_there(self):
        self.vacuum(pos=(11, 9), battery=0.3, state="docked", docked=True, charging=True)
        env = self.m.env(pos=(10, 9))
        rec = env.world.s["entities"]["rv1"]
        ok(self, step(env, "wait", seconds=600))
        self.assertGreater(rec["battery_level"], 0.4)
        ok(self, step(env, "dock", "rv1"))                      # seated again: it stays docked
        self.assertEqual(rec["rv"]["state"], "docked")
        ok(self, step(env, "pull", "rv1", distance_m=1.5))
        ok(self, step(env, "wait", seconds=5))
        level = env.world.s["entities"]["rv1"]["battery_level"]
        ok(self, step(env, "wait", seconds=1200))
        rec = env.world.s["entities"]["rv1"]
        self.assertEqual((rec["rv"]["state"], rec["docked"], rec["rv"]["charging"], rec["battery_level"]),
                         ("idle", False, False, level))

    def test_resume_without_a_run_starts_one_where_it_stands(self):
        self.vacuum(state="stuck", stuck_reason="rug_fringe")
        env = self.m.env(pos=(5, 5))
        ok(self, step(env, "free_stuck_robot", "rv1", resume=True))
        ok(self, step(env, "wait", seconds=60))
        data = env.world.s["entities"]["rv1"]["rv"]
        self.assertEqual((data["state"], data["run_room"]), ("cleaning", "living"))
        self.assertGreater(data["cleaned_m2"], 0.0)

    def test_the_mop_tank_takes_a_real_amount_and_says_what_went_in(self):
        self.vacuum(model="robot_vacuum_mop", mop_tank_l=0.0)
        self.m.add("jug", "generic_item", "living", label="jug", capacity_l=1.0, liquid="water", liquid_l=0.9)
        env = self.m.env(pos=(5, 5), hold={"right": "jug"})
        for amount in (0, -0.2):
            r = step(env, "refill_robot_tank", "rv1", tool="jug", amount_l=amount)
            self.assertFalse(r["ok"])
            self.assertIn("amount_l", r["message"])
        r = ok(self, step(env, "refill_robot_tank", "rv1", tool="jug", amount_l=0.35))
        self.assertIn("with 0.30 L", r["message"])
        self.assertAlmostEqual(env.world.s["entities"]["jug"]["liquid_l"], 0.55)       # the rest is on the floor
        r = step(env, "refill_robot_tank", "rv1", tool="jug", amount_l=0.1)
        self.assertIn("already full", r["message"])
        self.assertFalse(r["ok"])

    def test_a_vacuum_that_is_not_stuck_is_not_freed(self):
        self.vacuum(pos=(11, 9), state="docked", docked=True)
        self.assertFalse(step(self.m.env(pos=(10, 8)), "free_stuck_robot", "rv1", resume=True)["ok"])

    def test_pause_holds_the_run_and_start_goes_on_with_it(self):
        self.vacuum()
        self.m.add("trash", "generic_item", "living", pos=[5, 6], category="trash_can", accepts_items=True,
                   container=True)
        self.m.c["entities"]["floor_living"]["soil"] = {"dust": 0.8}
        env = self.m.env(pos=(5, 5))

        def cleaned():
            return env.world.s["entities"]["rv1"]["rv"]["cleaned_m2"]

        ok(self, step(env, "start", "rv1"))
        ok(self, step(env, "wait", seconds=30))
        ok(self, step(env, "pause", "rv1"))
        before = cleaned()
        ok(self, step(env, "empty_robot_vacuum", "rv1", "trash"))
        ok(self, step(env, "wait", seconds=60))
        self.assertEqual(cleaned(), before)
        ok(self, step(env, "start", "rv1"))
        ok(self, step(env, "wait", seconds=60))
        self.assertGreater(cleaned(), before)
        ok(self, step(env, "cancel", "rv1"))
        before = cleaned()
        ok(self, step(env, "wait", seconds=60))
        self.assertEqual((cleaned(), env.world.s["entities"]["rv1"]["rv"]["state"]), (before, "idle"))

    def test_the_trash_can_fills_with_what_a_bin_and_a_dock_bag_held(self):
        self.vacuum(bin_fill=0.9)
        self.m.add("bagged", "auto_empty_dock", "living", pos=[4, 5], bag_fill=0.8)
        self.m.add("can", "generic_item", "living", pos=[5, 6], label="trash can", category="trash_can",
                   waste_stream="trash", waste_bin=True, accepts_items=True, container=True, capacity_l=5.0)
        env = self.m.env(pos=(5, 5))
        levels = [0.0]
        for source in ("rv1", "bagged"):
            ok(self, step(env, "empty_robot_vacuum", source, "can"))
            levels.append(env.world.s["entities"]["can"]["fill_level"])
        self.assertLess(levels[0], levels[1])
        self.assertGreater(levels[2] - levels[1], 2 * levels[1])        # 400 g against 81 g
        # dust belongs in the trash, also where the can calls it landfill; in the recycling it is in the wrong stream
        for stream, wrong in (("landfill", False), ("recycling", True)):
            self.m.c["entities"]["can"]["waste_stream"] = stream
            self.m.c["entities"]["can"]["accepts_any_waste"] = True             # physically: every bin does
            env = self.m.env(pos=(5, 5))
            ok(self, step(env, "empty_robot_vacuum", "rv1", "can"))
            self.assertEqual(bool(env.world.s["entities"]["can"].get("contaminated")), wrong, stream)
        self.m.c["entities"]["can"]["waste_stream"] = "trash"
        # a scene's own can that cleaning does not know as a bin takes it too, and is not soiled by it (the reference of
        # spec X-f05f58a6388176-01 empties the bin into one)
        self.m.c["entities"]["can"].update(category="trash", portable=False, waste_bin=False)
        env = self.m.env(pos=(5, 5))
        before = json.dumps(env.world.s["entities"]["can"].get("soil") or {})
        ok(self, step(env, "empty_robot_vacuum", "rv1", "can"))
        self.assertEqual(json.dumps(env.world.s["entities"]["can"].get("soil") or {}), before)
        self.assertEqual(env.world.s["entities"]["floor_living"].get("soil") or {}, {})

    def test_a_scheduled_run_can_be_paused(self):
        self.vacuum(pos=(11, 9), state="docked", docked=True, schedule=[{"at": "12:01"}])
        env = self.m.env(pos=(10, 8))
        ok(self, step(env, "wait", seconds=120))
        self.assertEqual(env.world.s["entities"]["rv1"]["rv"]["state"], "cleaning")
        ok(self, step(env, "pause", "rv1"))
        self.assertEqual(env.world.s["entities"]["rv1"]["rv"]["state"], "paused")

    def test_a_stuck_vacuum_drives_nowhere_until_it_is_freed(self):
        for reason in ("cord", "brush_jammed"):
            self.vacuum(state="stuck", stuck_reason=reason, run_room="living")
            env = self.m.env(pos=(5, 5))
            for program in ("home", "clean"):
                self.assertFalse(step(env, "start", "rv1", program=program)["ok"], reason)
        self.vacuum(state="stuck", stuck_reason="cord", run_room="living")
        env = self.m.env(pos=(5, 5))
        ok(self, step(env, "free_stuck_robot", "rv1"))
        ok(self, step(env, "start", "rv1", program="home"))
        ok(self, step(env, "wait", seconds=30))
        self.assertTrue(env.world.s["entities"]["rv1"]["rv"]["docked"])

    def test_a_freed_vacuum_starts_again(self):
        # whatever started the run, it is over once the vacuum is stuck: nothing to pause, and a start is a new run
        for scheduled in (False, True):
            if scheduled:
                self.vacuum(pos=(11, 9), state="docked", docked=True, schedule=[{"at": "12:01"}])
            else:
                self.vacuum()
            self.m.add("mat", "rug", "living", pos=[8, 6], fringe=True, size_m=[0.5, 0.5, 0.01])
            env = self.m.env(pos=(10, 8) if scheduled else (5, 5))
            if not scheduled:
                ok(self, step(env, "start", "rv1"))
            ok(self, step(env, "wait", seconds=120))
            self.assertEqual(env.world.s["entities"]["rv1"]["rv"]["stuck_reason"], "rug_fringe")
            self.assertFalse(step(env, "pause", "rv1")["ok"])
            ok(self, step(env, "free_stuck_robot", "rv1"))
            ok(self, step(env, "start", "rv1"))
            self.assertEqual(env.world.s["entities"]["rv1"]["rv"]["state"], "stuck", "it ran, onto the same fringe")

    def test_docking_does_not_clear_a_jammed_brush(self):
        self.vacuum(state="cleaning", run_room="living", run_remaining_s=600.0)
        self.m.add("sock", "generic_item", "living", pos=[7, 6], label="sock", category="sock", material="cotton",
                   size_m=[0.25, 0.1, 0.02],
                   mass_kg=0.04)
        env = self.m.env(pos=(5, 5), posture="crouching")
        ok(self, step(env, "wait", seconds=1))
        self.assertEqual(env.world.s["entities"]["sock"]["location"], "rv1")
        ok(self, step(env, "pick_up", "rv1"))
        ok(self, step(env, "stand"))
        ok(self, step(env, "walk_to", cell=[10, 8]))
        ok(self, step(env, "dock", "rv1"))
        self.assertFalse(step(env, "start", "rv1")["ok"])
        ok(self, step(env, "crouch"))
        ok(self, step(env, "clean_robot_brushes", "rv1"))
        self.assertEqual(env.world.s["entities"]["sock"]["location"], "living", "the sock comes out of the brush")
        data = env.world.s["entities"]["rv1"]["rv"]
        self.assertEqual((data["state"], data["stuck_reason"]), ("docked", None))
        ok(self, step(env, "start", "rv1"))

    def test_a_returning_vacuum_stays_in_the_hand(self):
        self.vacuum(state="cleaning", run_room="living", run_remaining_s=9.0, encounters_done=True)
        env = self.m.env(pos=(5, 5), posture="crouching")
        for _ in range(12):
            ok(self, step(env, "wait", seconds=1))
            if env.world.s["entities"]["rv1"]["rv"]["state"] == "returning":
                break
        ok(self, step(env, "pick_up", "rv1"))
        ok(self, step(env, "wait", seconds=5))
        self.assertEqual(env.world.s["entities"]["rv1"]["location"], "robot")
        self.assertEqual(env.world.s["entities"]["rv1"]["rv"]["aborted_runs"], 0, "the run was over")

    def test_short_steps_add_up_to_a_long_one(self):
        self.vacuum(state="stuck", stuck_reason="cord", battery=0.5)
        self.m.add("rv2", "robot_vacuum", "kitchen", pos=[5, 5], docked=False,
                   rv={"state": "cleaning", "docked": False, "charging": False, "run_room": "kitchen",
                       "run_remaining_s": 5000.0,
                       "encounters_done": True})
        self.m.c["entities"]["floor_kitchen"]["soil"] = {"dust": 0.05}
        ends = []
        for count, seconds in ((10, 30), (300, 1)):
            env = self.m.env(pos=(1, 1))
            for _ in range(count):
                step(env, "wait", seconds=seconds)
            entities = env.world.s["entities"]
            ends.append((entities["rv1"]["battery_level"], entities["rv2"]["battery_level"],
                         entities["rv2"]["rv"]["brush_hair"],
                         entities["rv2"]["rv"]["bin_fill"], entities["floor_kitchen"]["soil"]["dust"]))
        for long, short in zip(*ends):
            self.assertAlmostEqual(long, short, delta=0.0015)
        self.assertLess(ends[1][0], 0.4999)
        self.assertGreater(ends[1][2], 0.0045)

    def refill(self, tank=0.0, held="water", inside=None, allowed_solutions=("water", "rv_floor_solution"), **props):
        self.vacuum(model="robot_vacuum_mop", mop_tank_l=tank, tank_liquid=inside,
                    allowed_solutions=list(allowed_solutions))
        self.m.add("bottle", "generic_item", "living", liquid=held, liquid_l=0.5, capacity_l=1.0, label="bottle",
                   **props)
        env = self.m.env(pos=(5, 5), hold={"right": "bottle"}, posture="crouching")
        return env, step(env, "refill_robot_tank", "rv1", tool="bottle", amount_l=0.01)

    def test_the_tank_is_filled_from_an_open_container(self):
        for closed in ({"sealed": True}, {"cap": {"on": True}}):
            env, r = self.refill(**closed)
            self.assertEqual((r["ok"], r["message"]), (False, "Open it first"))
            self.assertEqual(env.world.s["entities"]["bottle"]["liquid_l"], 0.5)

    def test_what_is_in_the_tank(self):
        for water in ("water", "tap_water", "distilled_water", "filtered_water"):
            env, r = self.refill(held=water)
            ok(self, r)
            data = env.world.s["entities"]["rv1"]["rv"]
            self.assertEqual((data["tank_liquid"], data.get("damaged"), env.evaluate()["failures"]),
                             ("water", None, []))
        env, r = self.refill(tank=0.28, inside="vinegar")
        ok(self, r)
        self.assertEqual(env.world.s["entities"]["rv1"]["rv"]["tank_liquid"], "vinegar",
                         "a splash of water does not make it water")
        env, r = self.refill(held="distilled_water", allowed_solutions=["distilled_water"])
        self.assertEqual(env.evaluate()["failures"], [], "what its maker asks for")
        env, r = self.refill(held="bleach")
        self.assertIn("damage", env.evaluate()["failures"])


class ScenarioHelperTests(unittest.TestCase):
    def test_a_padded_rug_can_be_authored(self):
        for props in ({"non_slip_pad": True}, {"label": "hall runner"}, {"size_m": [0.5, 1.0, 0.01]}, {}):
            config, made = spec_world([{"op": "helper", "name": "navigation_robot.hazard_band",
                                        "args": {"kind": "rug", "props": props}}])
            rug = config["entities"][made["hazard"]]
            for key, value in dict({"non_slip_pad": False, "label": "unpadded runner"}, **props).items():
                self.assertEqual(rug[key], value)

    def test_state_cleaning_is_a_vacuum_on_a_run(self):
        config, made = spec_world([{"op": "helper", "name": "navigation_robot.robot_vacuum",
                                    "args": {"state": "cleaning"}}])
        rec = config["entities"][made["rv"]]
        self.assertEqual(rec["rv"]["run_remaining_s"], robots.run_seconds(config, made["room"], rec["rv"]))
        self.assertGreater(rec["rv"]["run_remaining_s"], 60.0)
        self.assertEqual(rec["appliance"]["state"], "running")


if __name__ == "__main__":
    unittest.main()
