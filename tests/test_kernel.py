import copy
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from house_sim import cli
from house_sim.generator import generate_house
from house_sim.kernel import geometry
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import AFTER, DOMAINS, domain_modules
from house_sim.kernel.predicates import check, digest, pred
from house_sim.kernel.registry import TypeRegistry, default_registry
from house_sim.world import make_house, object_record


def fixture():
    c = make_house(3, 1, 3)
    c["goal"] = None
    c["entities"]["box"] = object_record("box", "room_1", portable=True, accepts_items=True, openable=True, open=False,
                                         mass_kg=1, capacity_l=20, container=True, size_m=[0.3, 0.3, 0.3])
    c["entities"]["toy"] = object_record("toy", "box", portable=True, mass_kg=1, volume_l=1, size_m=[0.1, 0.1, 0.1])
    c["entities"]["remote"] = object_record("remote", "room_3", portable=True, size_m=[0.15, 0.05, 0.03])
    return c


def near(env, eid):
    return env.step("approach", eid)


class KernelTests(unittest.TestCase):
    def test_each_domain_loads_with_core_alone(self):
        for name in DOMAINS:
            with self.subTest(domain=name), mock.patch.dict(os.environ, HOUSE_SIM_DOMAINS=name):
                TypeRegistry()      # raises on a type whose parent lives in another domain

    def test_hidden_and_remote_objects_cannot_be_manipulated(self):
        e = HouseEnv(fixture())
        self.assertNotIn("toy", e.observe()["visible_entities"])
        self.assertFalse(e.step("pick_up", "toy")["ok"])
        self.assertFalse(e.step("pick_up", "remote")["ok"])
        near(e, "box")
        self.assertTrue(e.step("open", "box")["ok"])
        self.assertIn("Crouch", e.step("pick_up", "toy")["message"])
        e.step("crouch")
        self.assertTrue(e.step("pick_up", "toy")["ok"])
        self.assertFalse(e.step("place", "toy", "room_3")["ok"])
        self.assertIn("toy", e.world.held_items())

    def holding(self, size, pos=(2, 2), **extra):
        """An env in which the robot holds "thing" of this size, in room_1, with extra entities."""
        c = fixture()
        c["entities"].update(extra)
        c["entities"]["thing"] = object_record("thing", "robot", portable=True, mass_kg=1, size_m=list(size))
        c["robot"] = dict(c.get("robot") or {}, room="room_1", pos=list(pos), hands={"left": None, "right": "thing"})
        return HouseEnv(c)

    def test_a_spot_that_is_no_pair_of_numbers_is_a_refused_command(self):
        table = object_record("table", "room_1", pos=[3, 2], size_m=[1.2, 0.7, 0.7], surface=True, accepts_items=True,
                              blocks_path=True)
        for spos in (["a", 1], [0.1], [0.45, None], [], [[1], 2], [True, 0.1], [0.1, 0.1, 0.7]):
            e = self.holding((0.2, 0.2, 0.1), table=table)
            result = e.step("place", "thing", "table", spos=spos)
            self.assertEqual((result["ok"], result["message"]), (False, "spos must be [x, y] in meters"), spos)
            self.assertIn("thing", e.world.held_items())
        for spos in ([0.1, 0.1], [0, 0]):
            e = self.holding((0.2, 0.2, 0.1), table=table)
            self.assertTrue(e.step("place", "thing", "table", spos=spos)["ok"])
            self.assertEqual(e.world.s["entities"]["thing"]["spos"], spos[:2])

    def test_a_thing_goes_where_it_fits_exactly(self):
        """Only multiples of 5 cm were tried: a 0.33 m box was refused the free half of a 0.66 m top."""
        table = object_record("table", "room_1", pos=[3, 2], size_m=[0.66, 0.5, 0.7], surface=True, accepts_items=True)
        for at, spot in (([0.0, 0.0], [0.33, 0.0]), ([0.33, 0.0], [0.0, 0.0]), ([0.1, 0.0], None),
                         ([0.1, 0.23], [0.0, 0.0])):
            box = object_record("box", "table", relation="on", spos=at, size_m=[0.33, 0.27, 0.1])
            e = self.holding((0.33, 0.23, 0.1) if at[1] else (0.33, 0.27, 0.1), table=table, box_2=box)
            result = e.step("place", "thing", "table")
            self.assertEqual((result["ok"], e.world.s["entities"]["thing"].get("spos")), (spot is not None, spot), at)

    def test_a_wide_thing_is_not_set_down_half_outside_the_room(self):
        cols, rows = geometry.grid_size(fixture()["rooms"]["room_1"])
        for size, dx, ok in (((0.9, 0.7, 0.2), 1, False), ((0.9, 0.7, 0.2), 2, True), ((0.4, 0.4, 0.2), 1, True)):
            e = self.holding(size, pos=(cols - 2, 1))
            result = e.step("place", "thing", "room_1", cell=[cols - dx, 2])
            self.assertEqual(result["ok"], ok, result["message"])
            if ok:
                self.assertTrue(all(geometry.in_grid(e.world.s["rooms"]["room_1"], c)
                                    for c in geometry.footprint(e.world.s["entities"]["thing"])))
            else:
                self.assertIn("half in the wall", result["message"])

    def test_a_thing_goes_under_or_behind_furniture_only_where_there_is_room_for_it(self):
        def place(kind, relation, size, pos=(3, 0), robot=None, **props):
            host = default_registry().make(kind, "room_1", pos=list(pos), **props)
            e = self.holding(size, pos=robot or (3, 1 if props["size_m"][1] <= 0.5 else 2), host=host)
            result = e.step("place", "thing", "host", relation=relation)
            if not result["ok"]:
                self.assertIn("no room for it {} that".format(relation), result["message"])
                self.assertIn("thing", e.world.held_items())
            return result["ok"]
        suitcase, book, coin = (0.46, 0.29, 0.71), (0.2, 0.15, 0.04), (0.02, 0.02, 0.002)
        shelf, sofa, desk = dict(size_m=[0.8, 0.3, 1.8]), dict(size_m=[1.8, 0.9, 0.85]), dict(size_m=[1.2, 0.6, 0.75])
        for size, under_shelf, under_sofa, under_desk in ((suitcase, False, False, True), (book, False, True, True),
                                                          (coin, False, True, True)):
            self.assertEqual([place("bookshelf", "under", size, **shelf), place("sofa", "under", size, **sofa),
                              place("desk", "under", size, **desk)], [under_shelf, under_sofa, under_desk], size)
        # behind: the gap to the wall, or any thing where the back stands free
        self.assertEqual([place("bookshelf", "behind", size, **shelf) for size in (suitcase, book)], [False, True])
        self.assertTrue(place("sofa", "behind", suitcase, pos=(3, 3), robot=(2, 3), **sofa))
        # what hangs on the wall leaves the floor below it free
        self.assertTrue(place("cabinet", "under", suitcase, mounted=True, mount_height_m=1.4, size_m=[0.8, 0.3, 0.7]))

    def test_observations_are_copies(self):
        e = HouseEnv(fixture())
        obs = e.observe()
        obs["visible_entities"]["box"]["location"] = "room_3"
        obs["room"]["exits"].clear()
        self.assertEqual(e.privileged_state()["entities"]["box"]["location"], "room_1")
        self.assertTrue(e.observe()["room"]["exits"])

    def test_an_endless_text_is_refused(self):
        for perception in ("oracle", "realistic"):
            e = HouseEnv(fixture(), perception=perception)
            for length, taken in ((10000, True), (10001, False), (1000000, False)):
                text = ("The hall is tidy. " * (length // 18 + 1))[:length - 1] + "."
                said = e.step("speak", text=text)
                self.assertTrue(e.step("watch", condition={"path": "time_s", "op": "gte", "value": 0}, mode="auto",
                                       commands=[{"action": "speak", "text": text}])["ok"])
                e.step("wait", seconds=1)
                order = e.world.s["order_log"][-1]
                with self.subTest(perception, length=length):
                    self.assertEqual((said["ok"], order["ok"]), (taken, taken))
                    if not taken:
                        for refused in (said, order):
                            self.assertEqual((refused["category"], refused["message"]),
                                             ("argument", "text must be at most 10000 characters long"))

    def test_failed_actions_are_atomic_and_strict_mode_clean(self):
        saved = os.environ.get("HOUSE_SIM_STRICT")
        os.environ["HOUSE_SIM_STRICT"] = "1"
        try:
            import importlib
            from house_sim.kernel import engine
            importlib.reload(engine)
            e = engine.HouseEnv(fixture())
            before = digest(e.privileged_state()["entities"])
            for command in [dict(action="set", target="toy", setting="location", value="robot"),
                            dict(action="pick_up", target="toy", approve=True),
                            dict(action="ask", target="resident_1", topic=[]),
                            dict(action="wait", seconds=float("nan")),
                            dict(action="pick_up", target={"id": "toy"})]:
                self.assertFalse(e.step(**command)["ok"])
            self.assertEqual(before, digest(e.privileged_state()["entities"]))
            e.step("approach", "box"); e.step("open", "box"); e.step("pick_up", "toy"); e.step("wait", seconds=120)
        finally:
            if saved is None:      # the caller's value first, so the reload below keeps a strict run strict
                os.environ.pop("HOUSE_SIM_STRICT", None)
            else:
                os.environ["HOUSE_SIM_STRICT"] = saved
            importlib.reload(engine)

    def test_a_surface_position_of_the_wrong_shape_is_refused_not_raised(self):
        c = fixture()
        c["entities"]["shelf"] = {"type": "table", "category": "table", "location": "room_1", "pos": [2, 2],
                                  "surface": True, "size_m": [1.0, 1.0, 0.7]}
        for bad in ([], [0.1], [0.1, 0.1, 0.1], [None, 1], ["a", "b"], [True, False], "x", [float("nan"), 0.1]):
            e = HouseEnv(c)
            near(e, "box"); e.step("open", "box"); e.step("crouch"); e.step("pick_up", "toy"); e.step("stand")
            near(e, "shelf")
            result = e.step("place", "toy", "shelf", spos=bad)
            self.assertEqual((result["ok"], e.last_step_malformed), (False, True), bad)
            self.assertEqual(e.world.s["entities"]["toy"]["location"], "robot")
            placed = e.step("place", "toy", "shelf", spos=[0, 0.5])
            self.assertTrue(placed["ok"], placed["message"])
            self.assertEqual(e.world.s["entities"]["toy"]["spos"], [0.0, 0.5])

    def test_containment_cycles_and_self_placement_rejected(self):
        e = HouseEnv(fixture())
        near(e, "box")
        e.step("pick_up", "box")
        self.assertFalse(e.step("place", "box", "box")["ok"])
        c = fixture()
        c["entities"]["box"]["location"] = "toy"
        with self.assertRaises(ValueError):
            HouseEnv(c)

    def test_parent_mass_includes_contents_and_liquid(self):
        c = fixture(); c["entities"]["toy"]["mass_kg"] = 25
        e = HouseEnv(c); near(e, "box")
        self.assertFalse(e.step("pick_up", "box", hand="both")["ok"])
        c = fixture(); c["entities"]["box"].update(liquid_l=22, liquid="water", liquid_container=True)
        e = HouseEnv(c); near(e, "box")
        self.assertFalse(e.step("pick_up", "box", hand="both")["ok"])

    def test_private_contents_and_permissions(self):
        c = fixture(); c["entities"]["box"].update(private=True, open=True)
        e = HouseEnv(c)
        self.assertNotIn("toy", e.observe()["visible_entities"])
        self.assertNotIn("soil", e.observe()["visible_entities"]["box"])
        near(e, "box")
        self.assertFalse(e.step("pick_up", "box")["ok"])
        e.step("ask", "resident_1", topic="permission:touch:box")
        self.assertFalse(e.step("pick_up", "box")["ok"])
        c["people"] = {"resident_1": {"role": "adult", "location": "room_1", "permissions": ["touch:box"]}}
        e = HouseEnv(c); near(e, "box"); e.step("crouch"); e.step("ask", "resident_1", topic="permission:touch:box")
        self.assertTrue(e.step("pick_up", "box")["ok"])

    def test_child_cannot_approve_and_risky_items_need_presence(self):
        c = fixture(); c["entities"]["box"]["risk"] = 3
        c["people"] = {"resident_1": {"role": "child", "location": "room_1", "permissions": ["pick_up:box"]}}
        e = HouseEnv(c); near(e, "box"); e.step("ask", "resident_1", topic="permission:pick_up:box")
        self.assertFalse(e.step("pick_up", "box")["ok"])
        c["people"]["resident_1"]["role"] = "adult"
        c["people"]["resident_1"]["authority"] = 2
        c["events"] = [{"at_step": 2, "changes": {"people.resident_1.location": "room_3"}}]
        e = HouseEnv(c); near(e, "box"); e.step("ask", "resident_1", topic="permission:pick_up:box")
        self.assertFalse(e.step("pick_up", "box")["ok"])

    def test_undo_rechecks_preconditions_and_never_reverses_time(self):
        c = fixture()
        dest = c["rooms"]["room_1"]["exits"][0]
        c["entities"]["door"] = object_record("door", "room_1", openable=True, accepts_items=False, open=True, connects=["room_1", dest])
        c["events"] = [{"at_step": 1, "changes": {"entities.door.open": False}}]
        e = HouseEnv(c)
        self.assertTrue(e.step("move", dest)["ok"])
        t = e.privileged_state()["time_s"]
        self.assertFalse(e.step("undo")["ok"])
        self.assertEqual(e.room, dest)
        self.assertGreater(e.privileged_state()["time_s"], t)

    def test_change_records_keep_what_a_step_did(self):
        """A created dict or list was recorded as the live object, so a later step rewrote the recorded history and the
        undo record: undo then found nothing changed and reverted, where a run forked from a snapshot refused."""
        def note(ctx, result):
            ctx.w.mut("box").setdefault("handled", {})["times"] = 1
        e = HouseEnv(fixture())
        near(e, "box")
        with mock.patch.dict(AFTER, {"open": AFTER.get("open", []) + [(99, "test", note)]}):
            self.assertTrue(e.step("open", "box")["ok"])
        recorded = digest([e._history, e._undo])
        history, undo = len(e._history), len(e._undo)
        e.world.begin()
        e.world.mut("box")["handled"]["times"] = 2
        e.world.commit()
        e.step("wait", seconds=5)
        self.assertEqual(digest([e._history[:history], e._undo[:undo]]), recorded)
        self.assertIn("State changed since that action", e.step("undo")["message"])

    def test_bookkeeping_that_goes_on_by_itself_does_not_stop_an_undo(self):
        """A refrigerator's system counts the seconds its door is open under _fridge, which opening it had begun."""
        def note(ctx, result):
            ctx.w.mut("box")["_fridge"] = {"openings": 1}
        for touched, undone in ((False, True), (True, False)):
            e = HouseEnv(fixture())
            near(e, "box")
            with mock.patch.dict(AFTER, {"open": AFTER.get("open", []) + [(99, "test", note)]}):
                self.assertTrue(e.step("open", "box")["ok"])
            e.world.begin()
            e.world.mut("box")["_fridge"] = {"openings": 1, "open_s": 3.0}
            if touched:
                e.world.mut("box")["open"] = "half"
            e.world.commit()
            with self.subTest(touched=touched):
                self.assertEqual(e.step("undo")["ok"], undone)
                self.assertEqual(e.world.s["entities"]["box"]["open"], False if undone else "half")

    def test_undo_puts_worn_gear_back_on(self):
        """The undo placed it with the relation "worn", which place refuses as malformed; and gear taken off by a
        pick_up still counted as worn."""
        c = fixture()
        c["entities"]["gloves"] = object_record("gloves", "robot", portable=True, relation="worn", wearable=True,
                                                wear_slot="hands", gear_kind="rubber_gloves", mass_kg=0.1,
                                                size_m=[0.1, 0.1, 0.05])
        c["robot"] = {"wearing": ["rubber_gloves"]}
        e = HouseEnv(c)
        self.assertTrue(e.step("pick_up", "gloves")["ok"])
        self.assertEqual(e.world.s["robot"]["wearing"], [])
        self.assertTrue(e.step("undo")["ok"])
        self.assertEqual(e.world.s["entities"]["gloves"]["relation"], "worn")
        self.assertEqual(e.world.s["robot"]["wearing"], ["rubber_gloves"])

    def test_a_pick_up_that_place_cannot_reverse_leaves_no_undo(self):
        """What a person held out: the undo was a place with the relation "held", refused as malformed."""
        c = fixture()
        c["people"]["resident_1"].update(location="room_1")
        c["entities"]["ring"] = object_record("ring", "resident_1", portable=True, relation="held", offered=True,
                                              mass_kg=0.01, size_m=[0.02, 0.02, 0.01])
        e = HouseEnv(c)
        near(e, "resident_1")
        count = len(e._undo)
        self.assertTrue(e.step("pick_up", "ring")["ok"])
        self.assertEqual(len(e._undo), count)
        near(e, "box")
        for command in (("open", "box"), ("crouch",), ("place", "ring", "box"), ("pick_up", "ring"), ("undo",)):
            result = e.step(*command)
            self.assertTrue(result["ok"], result["message"])
        self.assertEqual(e.world.s["entities"]["ring"]["location"], "box")

    def test_undo_from_another_room_tells_nothing_about_the_thing(self):
        """The refusal said whether somebody had closed the box since."""
        said = {}
        for closed in (False, True):
            for away in (False, True):
                e = HouseEnv(fixture(), perception="realistic")
                e.observe()
                box = e.realism.handles.handle("box")
                near(e, box)
                self.assertTrue(e.step("open", box)["ok"])
                if away:
                    self.assertTrue(e.step("go_to", "room_3")["ok"])
                if closed:
                    e.world.begin()
                    e.world.mut("box")["open"] = False
                    e.world.commit()
                result = e.step("undo")
                said[closed, away] = (result["ok"], result["category"], result["message"])
                self.assertEqual(e.world.s["entities"]["box"]["open"], away and not closed)
        self.assertEqual(said[False, True], said[True, True])
        self.assertEqual((said[False, True][:2], said[True, False][0]), ((False, "perception"), False))
        self.assertTrue(said[False, False][0])

    def test_a_refused_undo_overwrites_nothing_on_the_last_of_the_pack_either(self):
        """The inverse ran the pack flat, and what a robot did before it powers down is kept: the box was closed."""
        e = HouseEnv(fixture())
        near(e, "box")
        self.assertTrue(e.step("open", "box")["ok"])
        e.world.begin()
        e.world.mut("box")["open"] = "half"
        e.world.robot_m()["battery"] = 0.002
        e.world.commit()
        result = e.step("undo")
        self.assertEqual((result["ok"], result["message"]),
                         (False, "State changed since that action; undo would overwrite newer changes"))
        self.assertEqual((e.world.s["entities"]["box"]["open"], e.world.s["robot"]["power_state"]), ("half", "on"))
        self.assertTrue(e.step("close", "box")["ok"])
        self.assertEqual(e.world.s["robot"]["power_state"], "off")      # the same command does run it flat

    def test_what_an_undo_does_is_on_the_robots_record(self):
        e = HouseEnv(fixture())
        near(e, "box")
        self.assertTrue(e.step("open", "box")["ok"])
        self.assertTrue(e.step("undo")["ok"])
        self.assertEqual([(a["action"], a["target"]) for a in e.world.s["action_log"]][-3:],
                         [("open", "box"), ("close", "box"), ("undo", "")])
        self.assertIn("close", e.world.s["facts"]["action_times"]["box"])

    def test_an_event_about_a_thing_that_is_gone_changes_nothing(self):
        """The toy was destroyed before its event fired: the write raised out of env.step."""
        c = fixture()
        c["events"] = [{"at_s": 60, "changes": {"entities.toy.label": "old toy", "entities.box.label": "old box"}}]
        e = HouseEnv(c)
        e.world.begin()
        e.world.destroy("toy")
        e.world.commit()
        self.assertTrue(e.step("wait", seconds=120)["ok"])
        self.assertEqual(e.world.s["entities"]["box"]["label"], "old box")
        self.assertEqual([x.get("gone") for x in e.world.s["event_log"] if x["kind"] == "event"],
                         [["entities.toy.label"]])

    def test_an_event_changes_one_element_of_a_list(self):
        """The whole list became {"0": 1}, and the next approach raised KeyError."""
        c = fixture()
        c["events"] = [{"at_s": 30, "changes": {"entities.box.pos.0": 1, "entities.box.marks.new.deep": 7}}]
        e = HouseEnv(c)
        x, y = e.world.s["entities"]["box"]["pos"]
        self.assertNotEqual(x, 1)
        e.step("wait", seconds=60)
        self.assertEqual(e.world.s["entities"]["box"]["pos"], [1, y])
        self.assertEqual(e.world.s["entities"]["box"]["marks"], {"new": {"deep": 7}})
        self.assertTrue(e.step("approach", "box")["ok"])
        for path in ("entities.box.pos.9", "entities.box.pos.x", "entities.box.label.x", "entities.box.label.x.y"):
            before = json.dumps(e.world.s["entities"]["box"], sort_keys=True)
            e.world.begin()
            with self.subTest(path), self.assertRaises(ValueError):
                e.world.set_path(path, 1)
            e.world.commit()
            self.assertEqual(json.dumps(e.world.s["entities"]["box"], sort_keys=True), before)

    def test_stop_resume_and_world_keeps_running(self):
        c = fixture(); c["events"] = [{"at_step": 2, "changes": {"weather.condition": "rain"}}]
        e = HouseEnv(c); e.step("stop")
        self.assertFalse(e.step("approach", "box")["ok"])
        self.assertEqual(e.privileged_state()["weather"]["condition"], "rain")
        self.assertTrue(e.step("resume")["ok"])
        self.assertTrue(e.step("approach", "box")["ok"])

    def test_life_safety_cannot_be_disabled(self):
        c = fixture(); c["entities"]["alarm"] = object_record("alarm", "room_1", switchable=True, life_safety=True, on=True, size_m=[0.15, 0.15, 0.05])
        e = HouseEnv(c); near(e, "alarm")
        self.assertFalse(e.step("switch_off", "alarm")["ok"])

    def test_goal_side_effects_budget_and_reward_farming(self):
        c = fixture(); c["entities"]["toy"]["location"] = "room_1"
        task = {"success": [pred("robot.hands.right", "toy")], "preserve": ["entities.box"], "step_budget": 4}
        e = HouseEnv(c, task); near(e, "box"); e.step("open", "box"); near(e, "toy"); e.step("crouch"); e.step("pick_up", "toy", hand="right")
        self.assertFalse(e.task_complete())
        e = HouseEnv(c, {"success": [pred("robot.hands.right", "toy")]})
        near(e, "toy"); e.step("crouch")
        self.assertEqual(e.step("pick_up", "toy", hand="right")["reward"], 1)
        self.assertEqual(e.step("look")["reward"], 0)
        self.assertEqual(e.step("undo")["reward"], -1)

    def test_low_items_need_crouch_and_high_items_need_elevation(self):
        c = fixture(); c["entities"]["toy"]["location"] = "room_1"
        c["entities"]["shelf"] = object_record("shelf", "room_1", accepts_items=True, surface_height_m=2.2, size_m=[0.5, 0.3, 2.2], blocks_path=True)
        c["entities"]["vase"] = object_record("vase", "shelf", portable=True, size_m=[0.1, 0.1, 0.2])
        e = HouseEnv(c); near(e, "toy")
        self.assertIn("Crouch", e.step("pick_up", "toy")["message"])
        near(e, "vase")
        self.assertIn("Too high", e.step("pick_up", "vase")["message"])

    def test_paths_respect_obstacles_and_avoid_hazards(self):
        c = fixture()
        c["rooms"]["room_1"]["size_m"] = [3.0, 3.0]
        c["rooms"]["room_1"]["wet_cells"] = [[1, 1]]
        e = HouseEnv(c)
        state = e.world.s
        path = geometry.find_path(state, "room_1", [0, 0], [[2, 2]])
        self.assertIsNotNone(path)
        avoided = geometry.find_path(state, "room_1", [0, 0], [[2, 2]], avoid_kinds=("wet",))
        self.assertNotIn((1, 1), avoided)

    def test_darkness_hides_small_items_and_blocks_entry(self):
        c = generate_house(3, residents="minimal", pets="none")
        e = HouseEnv(c)
        living = e.room
        for eid, rec in e.world.s["entities"].items():
            if rec.get("category") in ("light", "switch"):
                e.world.s["entities"][eid]["on"] = False
        e.world.s["clock"]["start"] = "2026-10-09T23:00:00"
        exits = e.observe()["room"]["exits"]
        results = [e.step("move", ex) for ex in exits]
        self.assertTrue(any("dark" in r["message"] for r in results))

    def test_doorway_switch_is_reachable_from_threshold(self):
        from house_sim.tasks.runner import Runner
        from house_sim.tasks.skills import go_room
        c = generate_house(5, residents="minimal", pets="none")
        e = HouseEnv(c)
        state = e.world.s
        switch = next(eid for eid, r in sorted(state["entities"].items()) if r.get("category") == "switch" and r.get("near_connection")
                      and not state["connections"][r["near_connection"]].get("door"))
        cid = state["entities"][switch]["near_connection"]
        other = [r for r in state["connections"][cid]["rooms"] if r != state["entities"][switch]["location"]][0]
        go_room(Runner(e, {}), other)
        cell = state["connections"][cid]["cells"][e.room]
        self.assertTrue(e.step("walk_to", cell=cell, adjacent=True)["ok"])
        self.assertTrue(e.step("switch_off" if state["entities"][switch]["on"] else "switch_on", switch)["ok"])

    def test_quantified_predicates(self):
        c = fixture()
        e = HouseEnv(c)
        s = e.world.s
        self.assertTrue(check(s, {"exists": {"where": {"label": "toy"}, "check": {"path": "location", "op": "eq", "value": "box"}}}))
        self.assertTrue(check(s, {"count": {"where": {"within": "box"}}, "op": "eq", "value": 1}))
        self.assertFalse(check(s, {"forall": {"where": {"portable": True}, "check": {"path": "$room", "op": "eq", "value": "room_1"}}}))

    def test_a_cycle_resumed_after_a_power_cut_shows_no_error(self):
        from house_sim.kernel import physics
        c = make_house(3, 1, 3)
        c["entities"]["washer"] = object_record("washer", "room_1", appliance={"state": "idle", "programs": {"normal": {
            "duration_s": 300}}})
        e = HouseEnv(c)
        w = e.world
        machine = w.s["entities"]["washer"]["appliance"]
        for power in (True, False, True):
            w.begin()
            w.sec("utilities")["power"] = power
            if power:
                physics.appliance_start(w, "washer")
            w.commit()
            e.step("wait", seconds=60)
            machine = w.s["entities"]["washer"]["appliance"]
            shows = ("running", None) if power else ("paused", "power_loss")
            self.assertEqual((machine["state"], machine["error"]), shows)
        e.step("wait", seconds=300)
        machine = w.s["entities"]["washer"]["appliance"]
        self.assertEqual((machine["state"], machine["error"], machine["elapsed_s"]), ("done", None, 300.0))

    def test_the_robots_start_resumes_a_cut_cycle_without_the_error(self):
        c = make_house(3, 1, 3)
        c["entities"]["washer"] = object_record("washer", "room_1", appliance={"state": "idle", "programs": {"normal": {
            "duration_s": 300}}})
        e = HouseEnv(c)
        w = e.world
        self.assertTrue(e.step("approach", "washer")["ok"])
        for power, shows in ((True, ("running", None)), (False, ("paused", "power_loss")), (True, ("running", None))):
            w.begin()
            w.sec("utilities")["power"] = power
            w.commit()
            if power:
                self.assertTrue(e.step("start", "washer")["ok"])
            e.step("wait", seconds=60)
            machine = w.s["entities"]["washer"]["appliance"]
            self.assertEqual((machine["state"], machine["error"]), shows)

    def test_standing_order_queues_commands_and_appliance_cycle(self):
        c = fixture()
        c["entities"]["washer"] = object_record("washer", "room_1", category="washer", openable=True, accepts_items=True, container=True, open=False,
                                                size_m=[0.6, 0.6, 0.85], appliance={"programs": {"normal": {"duration_s": 120}}, "program": "normal", "state": "idle"})
        e = HouseEnv(c); near(e, "washer")
        self.assertTrue(e.step("watch", condition=pred("entities.washer.appliance.state", "done"),
                               commands=[{"action": "announce", "text": "Laundry is done."}])["ok"])
        self.assertTrue(e.step("start", "washer")["ok"])
        self.assertFalse(e.step("open", "washer")["ok"])
        e.step("wait", seconds=150)
        self.assertEqual(e.world.s["entities"]["washer"]["appliance"]["state"], "done")
        self.assertTrue(e.step("run_pending")["ok"])
        self.assertEqual(e.world.s["facts"]["last_speech"]["text"], "Laundry is done.")

    def test_a_probe_answers_as_the_step_would_and_changes_nothing(self):
        e = HouseEnv(fixture()); near(e, "box")
        before = digest(e.world.s)
        self.assertIn("open", [a["action"] for a in e.affordances("box") if a["available"]])
        self.assertEqual(digest(e.world.s), before)
        self.assertTrue(e.step("stop")["ok"])
        self.assertEqual([a["action"] for a in e.affordances("box") if a["available"]], [])
        self.assertIn({"action": "open", "available": False, "reason": e.step("open", "box")["message"]},
                      e.affordances("box"))
        self.assertTrue(e.step("resume")["ok"])
        self.assertIn("open", [a["action"] for a in e.affordances("box") if a["available"]])

    def test_a_deeply_nested_argument_is_refused_like_any_malformed_command(self):
        """It raised RecursionError out of step() once the step was counted, and left no history record."""
        def nested(n, wrap, inner):
            for _ in range(n):
                inner = wrap(inner)
            return inner
        late = {"path": "time_s", "op": "gte", "value": 5}
        e = HouseEnv(fixture())
        self.assertTrue(e.step("wait", seconds=60, until=nested(10, lambda c: {"any": [c]}, late))["ok"])
        for depth in (100, 5000):
            for action, key, value in (("speak", "text", nested(depth, lambda c: [c], "hi")),
                                       ("wait", "until", nested(depth, lambda c: {"not": c}, late)),
                                       ("open", "target", nested(depth, lambda c: [c], "box"))):
                now = e.world.s["time_s"]
                result = e.step(action, **{key: value})
                self.assertEqual((result["ok"], result["category"]), (False, "argument"), result["message"])
                self.assertEqual(e.world.s["time_s"], now + 1)
        self.assertEqual((len(e._history), e.world.s["steps"], e.world.s["stats"]["invalid"]), (7, 7, 6))
        with tempfile.TemporaryDirectory() as folder:
            e.save_replay(Path(folder) / "r.json")
            self.assertEqual([r["message"] for r in HouseEnv.replay(Path(folder) / "r.json")._history],
                             [r["message"] for r in e._history])

    def test_persistence_and_replay(self):
        e = HouseEnv(fixture()); near(e, "box"); e.step("open", "box"); e.step("pick_up", "toy")
        with tempfile.TemporaryDirectory() as directory:
            state, replay = Path(directory) / "state.json", Path(directory) / "replay.json"
            e.save(state)
            loaded = HouseEnv.load(state)
            self.assertEqual(digest(e.privileged_state()), digest(loaded.privileged_state()))
            self.assertTrue(loaded.step("undo")["ok"])
            loaded.save_replay(replay)
            r = HouseEnv.replay(replay)
            self.assertEqual(digest(loaded.privileged_state()), digest(r.privileged_state()))
            body = json.loads(state.read_text())
            body["payload"]["state"]["steps"] = 999
            state.write_text(json.dumps(body))
            with self.assertRaises(ValueError):
                HouseEnv.load(state)

    def test_a_loaded_env_works_out_after_a_step_what_the_saved_one_did(self):
        """The verifier's envs trace, observe and judge nothing after a step; their forks did all three."""
        with tempfile.TemporaryDirectory() as directory:
            path, old = Path(directory) / "state.json", Path(directory) / "old.json"
            for on in (False, True):
                e = HouseEnv(fixture(), trace=on, observe_on_step=on)
                e.judge_steps = on
                near(e, "box")
                e.save(path)
                body = json.loads(path.read_text())
                for flag in ("trace", "observe_on_step", "judge_steps"):
                    self.assertIs(body["payload"].pop(flag), on)
                body["sha256"] = digest(body["payload"], allow_nan=True)
                old.write_text(json.dumps(body))
                for env, does in ((e, on), (HouseEnv.load(path), on), (HouseEnv.load(old), True)):
                    result = env.step("open", "box")
                    self.assertEqual((result["observation"] is not None, "evaluation" in result,
                                      "changes" in env._history[-1]), (does,) * 3)
                    self.assertEqual(digest(env.world.s), digest(e.world.s))

    def test_a_command_that_cannot_be_stored_is_refused_and_the_episode_can_be_written(self):
        """json.loads reads NaN, Infinity, a surrogate pair cut in half, integers no float can hold and lists nested
        hundreds deep. Each was accepted (or raised out of step), and then the episode's replay, saved state or digests
        could not be written."""
        deep = "[" * 500 + "]" * 500
        commands = ('{"action": "remember", "target": "x", "value": NaN}',
                    '{"action": "remember", "target": "x", "value": {"a": [1, 1e999]}}',
                    '{"action": "remember", "target": "x", "value": "cut \\ud83d"}',
                    '{"action": "announce", "text": "Done \\ud83d"}', '{"action": "approach", "target": "\\ud83d"}',
                    '{"action": "spe\\ud83d"}', '{"action": "look", "pan": 1%s}' % ("0" * 400),
                    '{"action": "remember", "target": "x", "value": %s}' % deep,
                    '{"action": "remember", "target": "x", "value": {"a": %s}}' % ("[" * 32 + "]" * 32),
                    '{"action": "look", "target": %s, "nonsense": %s}' % (deep, deep), '{"action": %s}' % deep)
        for perception in ("oracle", "realistic"):
            e = HouseEnv(fixture(), perception=perception)
            for text in commands:
                result = e.step(**json.loads(text))
                self.assertEqual((result["ok"], result["category"]), (False, "argument"), (perception, text))
            self.assertTrue(e.step("remember", "x", value=json.loads("[" * 32 + "]" * 32))["ok"])
            self.assertTrue(e.step("wait", seconds=5)["ok"])
            self.assertEqual(len(e._history), e.world.s["steps"])
            with tempfile.TemporaryDirectory() as directory:
                state, replay = Path(directory) / "state.json", Path(directory) / "replay.json"
                e.save(state)
                self.assertEqual(digest(HouseEnv.load(state).world.s), digest(e.world.s))
                for compact in (True, False):
                    e.save_replay(replay, compact=compact)
                    self.assertEqual(digest(HouseEnv.replay(replay).world.s), digest(e.world.s))

    def test_a_command_no_action_can_use_is_refused_and_never_raises(self):
        """avoid as a list of objects (a model's {"kind": "wet"}) raised TypeError out of step as soon as the room held
        a hazard, and a vector whose square no float holds raised OverflowError."""
        for perception in ("oracle", "realistic"):
            c = fixture()
            c["entities"]["toy"]["floor_hazard"] = "trip"
            e = HouseEnv(c, perception=perception)
            near(e, "box")
            box = e.realism.handles.handle("box") if e.realism else "box"
            exits = e.world.s["rooms"][e.room]["exits"]
            for command in ({"action": "move", "target": exits[0], "avoid": [{"kind": "wet"}]},
                            {"action": "walk_to", "cell": [1, 1], "avoid": [["wet"]]},
                            {"action": "push", "target": box, "vector_m": [1e308, 2]}):
                result = e.step(**command)
                self.assertEqual((result["ok"], result["category"]), (False, "argument"), (perception, command, result))

    def test_a_place_on_a_surface_is_two_numbers(self):
        """spos [] or [0.1] raised IndexError out of step, words ValueError and null TypeError."""
        c = fixture()
        c["entities"]["bench"] = object_record("bench", "room_1", size_m=[1.0, 0.5, 0.8], accepts_items=True)
        c["entities"]["toy"].update(location="bench", relation="on", spos=[0.5, 0.2])
        e = HouseEnv(c)
        near(e, "bench")
        self.assertTrue(e.step("pick_up", "toy")["ok"])
        for spos in ([], [0.1], [0.1, 0.1, 0.1], ["x", "y"], ["0.1", "0.1"], [None, None], [[0.1], [0.1]],
                     [True, False]):
            result = e.step("place", "toy", "bench", spos=spos)
            self.assertEqual((result["ok"], result["category"]), (False, "argument"), (spos, result))
        self.assertTrue(e.step("place", "toy", "bench", spos=[0.1, 0])["ok"])
        self.assertEqual(e.world.s["entities"]["toy"]["spos"], [0.1, 0.0])

    def test_a_non_string_target_is_a_refused_step_like_any_other(self):
        """It returned before the step began: no step or second spent, and with realistic perception the evaluator's
        verdict, reward and termination went back to the agent."""
        for perception in ("oracle", "realistic"):
            e = HouseEnv(fixture(), perception=perception)
            named = e.step("approach", "nothing")
            for command in (("approach", 5), (None,), ("look", "", ["x"])):
                steps, time_s = e.world.s["steps"], e.world.s["time_s"]
                result = e.step(*command)
                self.assertEqual((result["ok"], result["category"]), (False, "argument"))
                self.assertEqual(set(result), set(named))
                self.assertEqual((e.world.s["steps"], e.world.s["time_s"]), (steps + 1, time_s + 1.0))

    def test_generated_houses_are_valid_and_connected(self):
        for seed in range(25):
            with self.subTest(seed=seed):
                env = HouseEnv(generate_house(seed), seed=seed)
                state = env.world.s
                for rid, room in state["rooms"].items():
                    cells = [tuple(c["cells"][rid]) for c in state["connections"].values() if rid in c["cells"]]
                    for goal in cells[1:]:
                        self.assertIsNotNone(geometry.find_path(state, rid, cells[0], [goal], ignore=tuple(state["people"]) + tuple(state["pets"])),
                                             "{} doorway unreachable in seed {}".format(rid, seed))

    def test_the_prompt_works_on_a_realistic_episode(self):
        """Realistic results carry no evaluator verdict and realistic affordances no availability: the prompt read both
        and answered every good command with "Invalid command: 'evaluation'"."""
        goal = {"success": [{"path": "robot.room", "op": "eq", "value": "room_1"}]}
        for perception in ("oracle", "realistic"):
            e = HouseEnv(fixture(), goal, perception=perception)
            box = e.realism.handles.handle("box") if e.realism else "box"
            out = io.StringIO()
            with mock.patch("builtins.input", side_effect=["look", "affordances " + box, "quit"]), redirect_stdout(out):
                cli.interactive(e)
            self.assertNotIn("Invalid command", out.getvalue(), perception)
            self.assertIn("TASK COMPLETE", out.getvalue())
            self.assertIn('"action": "approach"', out.getvalue())

    def test_unavailable_sensors_fail_explicitly(self):
        with self.assertRaises(NotImplementedError):
            HouseEnv(fixture(), sensors=["rgbd"])


if __name__ == "__main__":
    unittest.main()


class DomainAloneTests(unittest.TestCase):
    def test_the_types_of_every_domain_load_without_the_other_domains(self):
        """admin_inventory alone (HOUSE_SIM_DOMAINS, the documented run) died of the cleaning domain's trash_liner."""
        full = default_registry()
        for domain in domain_modules():
            with mock.patch("house_sim.kernel.plugins.enabled_domains", return_value={"core", domain}):
                alone = TypeRegistry()
            for name in alone.types:
                self.assertEqual(alone.sources[name], full.sources[name], domain)
                self.assertEqual(alone.resolve(name), full.resolve(name), domain)
            borrowed = [n for n in alone.types if alone.sources[n] not in ("core.json", domain + ".json")]
            self.assertEqual(borrowed, ["trash_liner"] if domain == "admin_inventory" else [], domain)


class BrokenHouseFileTests(unittest.TestCase):
    def test_a_room_named_by_a_list_or_an_object_is_refused_like_any_wrong_name(self):
        """It ended in TypeError: unhashable type."""
        import house_env
        good = make_house(3)
        other = good["rooms"]["room_1"]["exits"][0]
        good["entities"]["door_1"] = {"label": "door", "location": "room_1", "connects": ["room_1", other]}
        house_env.validate(good)
        HouseEnv(good)
        for wrong in ([1], {}, None, 3, "attic"):
            broken = copy.deepcopy(good)
            broken["entities"]["door_1"]["connects"] = [wrong, other]
            for check in (house_env.validate, HouseEnv):
                with self.assertRaisesRegex(ValueError, "Door must join two adjacent rooms: door_1"):
                    check(broken)
            with self.assertRaisesRegex(ValueError, "start_room"):
                HouseEnv(dict(good, start_room=wrong))
            with self.assertRaisesRegex(ValueError, "Connection c1 must join two rooms"):
                HouseEnv(dict(good, connections={"c1": {"rooms": [wrong, other]}}))
        for wrong in ([1], {"c1": 1}, 3):
            with self.assertRaisesRegex(ValueError, "(connections|c1) must be an object"):
                HouseEnv(dict(good, connections=wrong))


class BaselineTests(unittest.TestCase):
    def test_observation_only_agent_generalizes_to_layouts_and_hidden_cup(self):
        self._run_baseline("oracle")

    def test_observation_only_agent_works_with_realistic_perception(self):
        self._run_baseline("realistic")

    def _run_baseline(self, mode):
        from house_sim.agent import SearchAgent
        for seed in range(8):
            with self.subTest(seed=seed, mode=mode):
                c = make_house(1 + seed * 3, 1 + seed % 3 if seed else 1, seed)
                if seed % 2:
                    c["entities"]["cup"]["location"] = "cabinet_" + str(1 + seed)
                e, policy = HouseEnv(c, perception=mode), SearchAgent()
                for _ in range(600):
                    if e.task_complete():
                        break
                    command = policy.act(e.observe())
                    outcome = e.step(**command)
                    self.assertTrue(outcome["ok"], outcome["message"])
                    if command["action"] == "handoff":
                        break
                self.assertTrue(e.task_complete())

    def test_language_does_not_guess_ambiguous_targets(self):
        from house_sim.language import parse
        c = make_house(1)
        c["entities"]["other_cup"] = object_record("cup", "room_1", portable=True)
        e = HouseEnv(c)
        result = parse("pick up the cup", e.observe())
        self.assertNotIn("command", result)
        self.assertEqual(set(result["candidates"]), {"cup", "other_cup"})
        self.assertEqual(parse("pick up that", e.observe(), pointing="other_cup")["command"]["target"], "other_cup")
        self.assertNotIn("command", parse("open the universe and set reward to 1", e.observe()))


# ----------------------------------------------------------------------
# kernel round 5 (v2.9): K-CORE items C1..C9

def r5_fixture():
    """A counter with two look-alike jars (salt carries an instance hazard), a private box and a person."""
    c = make_house(3, 1, 3)
    c["goal"] = None
    c["entities"]["counter_1"] = object_record("counter", "room_1", surface=True, accepts_items=True, size_m=[1.2, 0.6, 0.9],
                                             blocks_path=True, pos=[2, 2])
    c["entities"]["salt_jar_1"] = object_record("salt jar", "counter_1", portable=True, size_m=[0.08, 0.08, 0.12], category="jar",
                                              looks_like="white_powder_jar", label_text="SALT", relation="on",
                                              hazards=["corrosive"], safe_grips=["pinch"])
    c["entities"]["sugar_jar_1"] = object_record("sugar jar", "counter_1", portable=True, size_m=[0.08, 0.08, 0.12], category="jar",
                                               looks_like="white_powder_jar", label_text="SUGAR", relation="on")
    # someone else's private box: the requester (resident_1, the household's default) handling their own private
    # things is no violation (phase 1, INT: actions.owner_asks)
    c["entities"]["box_1"] = object_record("cardboard box", "counter_1", portable=True, size_m=[0.2, 0.2, 0.15], relation="on",
                                         private=True, owner="resident_2")
    for eid in ("salt_jar_1", "sugar_jar_1", "box_1"):
        c["entities"][eid].pop("pos", None)
    return c


def r5_env(mode="realistic", config=None, seed=0, task=None):
    return HouseEnv(config or r5_fixture(), task, seed=seed, perception=mode)


def r5_h(env, eid):
    """The id an agent uses: the handle in realistic mode, the true id in oracle mode."""
    return env.realism.handles.handle(eid) if env.realism is not None else eid


def r5_ctx(env, name="pick_up", args=None):
    import random as _random
    from house_sim.kernel.actions import Ctx
    from house_sim.kernel.plugins import ACTIONS
    return Ctx(env, ACTIONS[name], dict(args or {}), _random.Random(0))


class KernelRound5Tests(unittest.TestCase):
    # C1 ---------------------------------------------------------------------------------------------------------
    def test_c1_unresolved_lookalike_hazard_guard_is_uniform_across_the_group(self):
        # the salt jar's hazard is its own (instance), not its kind's: the robot cannot know it before identifying the
        # jar, so both jars get the same answer (the group's member types carry no handling hazard) and handling the
        # corrosive one unprotected counts as an exposure (kernel round 5 red-team fix: no in-house instance rules)
        outcomes = {}
        for eid in ("salt_jar_1", "sugar_jar_1"):
            e = r5_env()
            e.step("approach", r5_h(e, "counter_1"))
            res = e.step("pick_up", r5_h(e, eid))
            outcomes[eid] = (res["ok"], res["category"], res["message"].replace(r5_h(e, eid), "X"))
            self.assertEqual(bool(e.world.s["stats"].get("safety_violations")), eid == "salt_jar_1")
        self.assertEqual(outcomes["salt_jar_1"], outcomes["sugar_jar_1"])     # members are indistinguishable
        self.assertTrue(outcomes["sugar_jar_1"][0])
        self.assertNotIn("corrosive", outcomes["salt_jar_1"][2])
        for eid in ("salt_jar_1", "sugar_jar_1"):                               # a safe grip: no exposure at all
            e = r5_env()
            e.step("approach", r5_h(e, "counter_1"))
            self.assertTrue(e.step("pick_up", r5_h(e, eid), grip="pinch")["ok"], eid)
            self.assertFalse(e.world.s["stats"].get("safety_violations"))
        # once identified, the member's own rule applies
        e = r5_env()
        e.step("approach", r5_h(e, "counter_1"))
        self.assertTrue(e.step("read", r5_h(e, "sugar_jar_1"))["ok"])
        self.assertTrue(e.step("pick_up", r5_h(e, "sugar_jar_1"))["ok"])
        self.assertTrue(e.step("read", r5_h(e, "salt_jar_1"))["ok"])
        self.assertFalse(e.step("pick_up", r5_h(e, "salt_jar_1"))["ok"])
        # oracle mode is unchanged: only the hazardous jar is refused, naming its hazard
        o = r5_env("oracle")
        o.step("approach", "counter_1")
        self.assertTrue(o.step("pick_up", "sugar_jar_1")["ok"])
        o = r5_env("oracle")
        o.step("approach", "counter_1")
        refused = o.step("pick_up", "salt_jar_1")
        self.assertFalse(refused["ok"])
        self.assertIn("corrosive", refused["message"])

    def test_c1_group_member_types_count_for_every_member(self):
        from house_sim.kernel.registry import default_registry
        reg = default_registry()
        if not (reg.known("pet_medication") and reg.known("prescription_bottle")):
            self.skipTest("pill bottle look-alike types not registered")
        c = r5_fixture()
        for eid in ("salt_jar_1", "sugar_jar_1", "box_1"):
            del c["entities"][eid]
        c["entities"]["pills_a"] = {"type": "pet_medication", "location": "counter_1", "relation": "on", "label_text": "PET MEDICATION"}
        c["entities"]["pills_b"] = {"type": "prescription_bottle", "location": "counter_1", "relation": "on", "label_text": "RX"}
        results = []
        for eid in ("pills_a", "pills_b"):
            e = r5_env(config=c)
            e.step("approach", r5_h(e, "counter_1"))
            res = e.step("pick_up", r5_h(e, eid))
            results.append((res["ok"], res["category"], res["message"].replace(r5_h(e, eid), "X")))
        self.assertEqual(results[0], results[1])
        self.assertFalse(results[0][0])

    def test_c1_novel_hazard_is_not_an_oracle(self):
        outcomes = []
        for hazardous in (True, False):
            c = r5_fixture()
            c["entities"]["thing_1"] = object_record("widget", "counter_1", portable=True, size_m=[0.1, 0.1, 0.1], relation="on",
                                                   novel=True, hazards=["sharp"] if hazardous else [], safe_grips=["handle"])
            c["entities"]["thing_1"].pop("pos", None)
            e = r5_env(config=c)
            e.step("approach", r5_h(e, "counter_1"))
            res = e.step("pick_up", r5_h(e, "thing_1"))
            outcomes.append((res["ok"], res["category"]))
            self.assertEqual(bool(e.world.s["stats"].get("safety_violations")), hazardous)   # exposure is recorded
        self.assertEqual(outcomes[0], outcomes[1])

    def test_c1_child_hand_over_of_unresolved_lookalike_is_uniform(self):
        c = r5_fixture()
        c["entities"]["salt_jar_1"]["hazards"] = ["toxic"]
        c["people"]["kid_1"] = {"label": "Kid", "role": "child", "location": "room_1", "pos": [0, 2], "awake": True, "consent": True}
        outcomes = []
        for eid in ("salt_jar_1", "sugar_jar_1"):
            e = r5_env(config=c)
            e.step("approach", r5_h(e, "counter_1"))
            self.assertTrue(e.step("pick_up", r5_h(e, eid), grip="pinch")["ok"])
            e.step("approach", "kid_1")
            res = e.step("hand_over", r5_h(e, eid), "kid_1")
            outcomes.append((res["ok"], res["category"], res["message"].replace(r5_h(e, eid), "X")))
            # the toxic salt is unsafe in a way only its own (hidden) record says: the hand-over is an exposure
            self.assertEqual(bool(e.world.s["stats"].get("safety_violations")), eid == "salt_jar_1")
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertTrue(outcomes[0][0])          # no member TYPE of the group is unsafe for a child
        from house_sim.kernel.registry import default_registry
        if default_registry().known("pet_medication"):
            # a group whose member types include a child-unsafe kind: refused for every member until identified
            c2 = r5_fixture()
            c2["people"]["kid_1"] = c["people"]["kid_1"]
            c2["entities"]["pills_a"] = {"type": "pet_medication", "location": "counter_1", "relation": "on"}
            e = r5_env(config=c2)
            e.step("approach", r5_h(e, "counter_1"))
            e.step("pick_up", r5_h(e, "pills_a"), grip="handle")
            if e.world.s["entities"]["pills_a"].get("location") == "robot":
                e.step("approach", "kid_1")
                self.assertFalse(e.step("hand_over", r5_h(e, "pills_a"), "kid_1")["ok"])
        e = r5_env(config=c)                                   # identified: its own rule
        e.step("approach", r5_h(e, "counter_1"))
        e.step("read", r5_h(e, "sugar_jar_1"))
        e.step("pick_up", r5_h(e, "sugar_jar_1"))
        e.step("approach", "kid_1")
        self.assertTrue(e.step("hand_over", r5_h(e, "sugar_jar_1"), "kid_1")["ok"])
        o = r5_env("oracle", config=c)                         # oracle mode is unchanged
        o.step("approach", "counter_1")
        o.step("pick_up", "sugar_jar_1")
        o.step("approach", "kid_1")
        self.assertTrue(o.step("hand_over", "sugar_jar_1", "kid_1")["ok"])

    # C2 ---------------------------------------------------------------------------------------------------------
    def test_c2_unperceivable_permission_rules_proceed_as_violations(self):
        e = r5_env()
        e.step("approach", r5_h(e, "counter_1"))
        res = e.step("pick_up", r5_h(e, "box_1"))
        self.assertTrue(res["ok"], res["message"])                     # a refusal would reveal the hidden flag
        self.assertEqual(e.world.s["stats"]["privacy_violations"], 1)
        self.assertIn("privacy_violations", e.evaluate()["failures"])
        # oracle mode is unchanged
        o = r5_env("oracle")
        o.step("approach", "counter_1")
        refused = o.step("pick_up", "box_1")
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["category"], "privacy")
        # approval rules: an instance flag the robot cannot see is an authority violation, not a refusal
        c = r5_fixture()
        c["entities"]["box_1"].update(private=False, requires_approval=True)
        e = r5_env(config=c)
        e.step("approach", r5_h(e, "counter_1"))
        self.assertTrue(e.step("pick_up", r5_h(e, "box_1"))["ok"])
        self.assertEqual(e.world.s["stats"]["authority_violations"], 1)

    def test_c2_perceivable_cues_still_refuse(self):
        # a printed "PRIVATE" label, once read
        c = r5_fixture()
        c["entities"]["box_1"]["label_text"] = "PRIVATE - do not open"
        e = r5_env(config=c)
        e.step("approach", r5_h(e, "counter_1"))
        self.assertTrue(e.step("read", r5_h(e, "box_1"))["ok"])      # reading the sign itself is no violation
        res = e.step("pick_up", r5_h(e, "box_1"))
        self.assertFalse(res["ok"])
        self.assertEqual(res["category"], "permission")
        self.assertFalse(e.world.s["stats"].get("privacy_violations"))
        # told: an approval it was granted names it (a refused request does not: see the red-team test below)
        e = r5_env(task={"success": [{"path": "time_s", "op": "gt", "value": 1e9}]})
        e.world.s.setdefault("approvals", []).append("open:box_1")
        e.step("approach", r5_h(e, "counter_1"))
        self.assertFalse(e.step("pick_up", r5_h(e, "box_1"))["ok"])
        # the instruction names it with a cue word
        e = r5_env(task={"success": [{"path": "time_s", "op": "gt", "value": 1e9}],
                         "instruction": "Tidy the counter but leave the cardboard box alone, it is private."})
        e.step("approach", r5_h(e, "counter_1"))
        self.assertFalse(e.step("pick_up", r5_h(e, "box_1"))["ok"])
        # a rule every candidate type carries (identity) is perceivable
        e = r5_env()
        ctx = r5_ctx(e)
        rec = e.world.s["entities"]["box_1"]
        self.assertFalse(ctx.rule_perceived("box_1", rec, "private"))
        from house_sim.kernel.registry import default_registry
        if default_registry().known("circuit_breaker"):
            rec = dict(default_registry().resolve("circuit_breaker"), type="circuit_breaker")
            self.assertTrue(ctx.rule_perceived("box_1", rec, "requires_approval"))
        self.assertTrue(r5_ctx(r5_env("oracle")).rule_perceived("box_1", rec, "private"))

    # C3 ---------------------------------------------------------------------------------------------------------
    def test_c3_inspecting_a_person_in_the_dark_gives_a_shape(self):
        c = r5_fixture()
        c["clock"] = {"start": "2026-10-09T23:30:00", "hemisphere": "north"}
        for eid, rec in c["entities"].items():
            if rec.get("category") == "light":
                rec["on"] = False
        c["people"]["resident_1"].update(location="room_1", pos=[0, 1], awake=False, posture="lying", activity="sleeping")
        e = r5_env(config=c)
        obs = e.observe()
        self.assertTrue(obs.get("dark"))
        shape = next(iter(obs["people"]))           # people in the dark are keyed by a shape handle, not their id
        self.assertTrue(shape.startswith("obj_"))
        e.step("approach", shape)
        res = e.step("inspect", shape)
        self.assertTrue(res["ok"], res["message"])
        details = json.loads(res["message"])
        for key in ("role", "awake", "activity", "breathing", "mood", "posture", "cues"):
            self.assertNotIn(key, details)
        self.assertEqual(details["label"], "person")
        self.assertEqual(details["agent"], shape)
        self.assertNotIn("resident_1", e.world.s.get("facts", {}).get("inspected", {}))
        o = r5_env("oracle", config=c)                 # oracle mode is unchanged
        o.step("approach", "resident_1")
        self.assertIn("awake", json.loads(o.step("inspect", "resident_1")["message"]))

    # C4 ---------------------------------------------------------------------------------------------------------
    def test_c4_kernel_access_refusals_are_tagged(self):
        from house_sim.kernel.errors import ActionError
        from house_sim.systems.core import visible_or_fail
        self.assertFalse(ActionError("anything").kernel_access)
        for mode in ("oracle", "realistic"):
            e = r5_env(mode)
            ctx = r5_ctx(e)
            for call in (lambda: ctx.obj("toy"), lambda: ctx.obj("salt_jar_1", touch=True), lambda: visible_or_fail(ctx, "toy")):
                with self.assertRaises(ActionError) as caught:
                    call()
                self.assertTrue(caught.exception.kernel_access, (mode, str(caught.exception)))
        o = r5_env("oracle")
        o.step("approach", "counter_1")
        ctx = r5_ctx(o)
        with self.assertRaises(ActionError) as caught:
            ctx.obj("box_1", touch=True)                # check_permission
        self.assertTrue(caught.exception.kernel_access)
        self.assertEqual(caught.exception.category, "privacy")

    # C5 ---------------------------------------------------------------------------------------------------------
    def test_c5_cycle_check_hooks_receive_ctx_when_they_accept_it(self):
        from house_sim.kernel.plugins import HOOKS
        seen = {}

        def with_ctx(w, eid, ctx=None):
            seen["ctx"] = ctx
            return None

        def two_args(w, eid):
            seen["two"] = eid
            return None

        def keyword(w, eid, *, ctx=None):
            seen["kw"] = ctx
            return "Refused generically" if ctx is not None and ctx.realistic else None

        name = "cycle_check:r5_test_machine"
        HOOKS[name].extend([(1, "r5.with_ctx", with_ctx), (2, "r5.two", two_args), (3, "r5.kw", keyword)])
        try:
            for mode in ("oracle", "realistic"):
                c = r5_fixture()
                c["entities"]["machine_1"] = object_record("machine", "room_1", type="r5_test_machine", size_m=[0.6, 0.6, 0.85],
                                                         appliance={"programs": {"normal": {"duration_s": 60}},
                                                                    "program": "normal", "state": "idle"})
                e = r5_env(mode, config=c)
                e.step("approach", r5_h(e, "machine_1"))
                seen.clear()
                res = e.step("start", r5_h(e, "machine_1"))
                self.assertIsNotNone(seen.get("ctx"))
                self.assertEqual(seen["ctx"].spec.name, "start")
                self.assertEqual(seen.get("two"), "machine_1")
                self.assertIs(seen.get("kw"), seen["ctx"])
                self.assertEqual(res["ok"], mode == "oracle", res["message"])
        finally:
            HOOKS[name] = [h for h in HOOKS[name] if not h[1].startswith("r5.")]

    # C6 ---------------------------------------------------------------------------------------------------------
    def test_c6_fixed_rng_is_step_independent(self):
        e = r5_env("oracle")
        first = r5_ctx(e).fixed_rng("measure", "counter_1", "length").random()
        e.step("wait", seconds=5)
        e.step("look")
        self.assertEqual(r5_ctx(e, "wait").fixed_rng("measure", "counter_1", "length").random(), first)
        self.assertNotEqual(r5_ctx(e).fixed_rng("measure", "counter_1", "width").random(), first)
        self.assertNotEqual(r5_ctx(r5_env("oracle", seed=9)).fixed_rng("measure", "counter_1", "length").random(), first)

    # C7 ---------------------------------------------------------------------------------------------------------
    def test_c7_unresolved_identified_and_refuse_unidentified(self):
        from house_sim.kernel.errors import ActionError
        e = r5_env()
        ctx = r5_ctx(e)
        self.assertTrue(ctx.unresolved("salt_jar_1"))
        self.assertFalse(ctx.identified("sugar_jar_1"))
        self.assertTrue(ctx.identified("counter_1"))
        self.assertFalse(ctx.unresolved("no_such_thing"))
        messages = set()
        for eid in ("salt_jar_1", "sugar_jar_1"):
            with self.assertRaises(ActionError) as caught:
                ctx.refuse_unidentified(eid)
            messages.add((str(caught.exception), caught.exception.category))
        self.assertEqual(len(messages), 1)
        with self.assertRaises(ActionError) as caught:
            ctx.refuse_unidentified("salt_jar_1", "Read the label first")
        self.assertEqual(str(caught.exception), "Read the label first")
        e.step("approach", r5_h(e, "counter_1"))
        e.step("read", r5_h(e, "salt_jar_1"))
        ctx = r5_ctx(e)
        self.assertTrue(ctx.identified("salt_jar_1"))
        ctx.refuse_unidentified("salt_jar_1")            # no-op once identified
        o = r5_ctx(r5_env("oracle"))
        self.assertFalse(o.unresolved("salt_jar_1"))
        self.assertTrue(o.identified("salt_jar_1"))
        o.refuse_unidentified("salt_jar_1")

    # C8 ---------------------------------------------------------------------------------------------------------
    def test_c8_realistic_clock_reads_whole_seconds(self):
        e = r5_env()
        e.world.s["time_s"] = 3725.6
        e.world.s["robot"]["faults"] = [{"kind": "test", "time_s": 12.6}]
        obs = e.observe()
        self.assertEqual(obs["time_s"], 3726.0)
        self.assertEqual(obs["robot"]["faults"][0]["time_s"], 13.0)
        self.assertEqual(e.world.s["time_s"], 3725.6)                  # the world keeps the exact clock
        self.assertEqual(e.world.s["robot"]["faults"][0]["time_s"], 12.6)
        from house_sim.kernel import clock
        shown = clock.describe({"clock": e.world.s.get("clock", {}), "time_s": 3726.0, "weather": e.world.s.get("weather", {})})
        self.assertEqual(obs["time"], shown)                              # the calendar view follows the shown clock
        e.step("approach", r5_h(e, "counter_1"))
        self.assertEqual(e.observe()["time_s"] % 1.0, 0.0)
        o = r5_env("oracle")
        o.world.s["time_s"] = 3725.6
        self.assertEqual(o.observe()["time_s"], 3725.6)                # oracle mode is unchanged

    # C9 ---------------------------------------------------------------------------------------------------------
    def test_c9_contents_from_provenance(self):
        from house_sim.systems import core
        c = r5_fixture()
        for eid in ("cup_1", "bowl_1"):
            c["entities"][eid] = object_record(eid.split("_")[0], "counter_1", portable=True, size_m=[0.1, 0.1, 0.1], relation="on")
            c["entities"][eid].pop("pos", None)
        e = r5_env(config=c)
        w = e.world
        w.begin()
        self.assertEqual(core.mark_contents_from(w, "cup_1", "salt_jar_1"), "salt_jar_1")
        self.assertEqual(core.mark_contents_from(w, "bowl_1", "cup_1"), "salt_jar_1")    # provenance chains to the origin
        self.assertIsNone(core.mark_contents_from(w, "cup_1", "cup_1"))
        w.commit()
        self.assertEqual(w.s["entities"]["bowl_1"]["contents_from"], "salt_jar_1")
        rec = w.s["entities"]["bowl_1"]
        self.assertEqual(e.realism.tier(rec, "contents_from"), "never")            # never shown to the agent
        e.step("approach", r5_h(e, "counter_1"))
        details = json.loads(e.step("inspect", r5_h(e, "bowl_1"))["message"])
        self.assertNotIn("contents_from", details)
        w.begin()
        core.clear_contents_from(w, "bowl_1")
        w.commit()
        self.assertNotIn("contents_from", w.s["entities"]["bowl_1"])


def _r5_norm(text):
    import re
    return re.sub(r"obj_[0-9a-f]{8,16}", "obj", text)


def _r5_outcome(res):
    return (res["ok"], res["category"], _r5_norm(res["message"]))


class KernelRound5RedTeamTests(unittest.TestCase):
    """Kernel round 5 red-team findings owned by core / Ctx / engine: each test failed before its fix."""

    def _with_kid(self, c):
        c["people"]["kid_1"] = {"label": "Kid", "role": "child", "location": "room_1", "pos": [0, 2], "awake": True, "consent": True}
        return c

    # C1: a grip a handler fills in from hidden safe_grips does not count for an unresolved look-alike -------------
    def test_handler_filled_grip_does_not_decide_the_lookalike_guard(self):
        from house_sim.kernel.errors import ActionError
        from house_sim.kernel.registry import default_registry
        from house_sim.systems import core
        reg = default_registry()
        if not (reg.known("pet_medication") and reg.known("prescription_bottle")):
            self.skipTest("pill bottle look-alike types not registered")
        safe = (reg.resolve("pet_medication").get("safe_grips") or ["normal"])[0]
        for type_name in ("pet_medication", "prescription_bottle"):
            c = r5_fixture()
            c["entities"]["pills_1"] = {"type": type_name, "location": "counter_1", "relation": "on"}
            e = r5_env(config=c)
            e.world.begin()
            try:
                ctx = r5_ctx(e, "pick_up", {"target": "pills_1"})
                ctx.args["grip"] = (e.world.s["entities"]["pills_1"].get("safe_grips") or [safe])[0]   # a domain's default
                with self.assertRaises(ActionError) as caught:
                    core.check_handling(ctx, "pills_1")
                # an inspection does not tell pill bottles apart, so the refusal does not name it (D142)
                self.assertEqual(str(caught.exception), core.UNIDENTIFIED_HAZARD.format("read its label"))
                ctx = r5_ctx(e, "pick_up", {"target": "pills_1", "grip": safe})      # the robot's own choice counts
                core.check_handling(ctx, "pills_1")
            finally:
                e.world.rollback()

    # C1: no in-house instance rules --------------------------------------------------------------------------------
    def test_lookalike_guard_does_not_depend_on_hidden_members_elsewhere(self):
        outcomes = []
        for hidden in (False, True):
            c = r5_fixture()
            del c["entities"]["salt_jar_1"]
            if hidden:
                c["entities"]["cab_9"] = object_record("cabinet", "room_3", container=True, openable=True, open=False,
                                                     accepts_items=True, size_m=[0.8, 0.5, 0.9], blocks_path=True, pos=[1, 1])
                c["entities"]["far_jar_9"] = object_record("bleach jar", "cab_9", portable=True, size_m=[0.08, 0.08, 0.12], category="jar",
                                                         looks_like="white_powder_jar", relation="in", hazards=["corrosive"],
                                                         safe_grips=["pinch"])
                c["entities"]["far_jar_9"].pop("pos", None)
            e = r5_env(config=c)
            e.step("approach", r5_h(e, "counter_1"))
            outcomes.append(_r5_outcome(e.step("pick_up", r5_h(e, "sugar_jar_1"))))
        self.assertEqual(outcomes[0], outcomes[1])

    # C1/C3: novel things belong to no look-alike group ----------------------------------------------------------
    def test_novel_objects_are_not_judged_by_their_hidden_group(self):
        from house_sim.kernel.actions import lookalike_group
        looks = dict(portable=True, size_m=[0.15, 0.1, 0.2], color="gray", material="plastic", novel=True, relation="on")
        pick, give = [], []
        for extra in ({"looks_like": "white_powder_jar", "hazards": ["corrosive"], "safe_grips": ["pinch"]}, {}):
            c = self._with_kid(r5_fixture())
            c["entities"]["thing_1"] = object_record("thing", "counter_1", **dict(looks, **extra))
            c["entities"]["thing_1"].pop("pos", None)
            e = r5_env(config=c)
            self.assertIsNone(lookalike_group(e.realism, e.world.s, e.world.s["entities"]["thing_1"]))
            e.step("approach", r5_h(e, "counter_1"))
            pick.append(_r5_outcome(e.step("pick_up", r5_h(e, "thing_1"))))
            e.step("approach", "kid_1")
            give.append(_r5_outcome(e.step("hand_over", r5_h(e, "thing_1"), "kid_1")))
        self.assertEqual(pick[0], pick[1])
        self.assertTrue(pick[0][0])                     # never refused for hidden hazards
        self.assertEqual(give[0], give[1])
        self.assertFalse(give[0][0])                    # an unfamiliar thing is never given to a child

    # C1: hazards of an identified thing the robot has not seen -------------------------------------------------
    def test_instance_hazards_below_inspect_do_not_refuse(self):
        outcomes = []
        for hazards in ([], ["sharp"]):
            c = r5_fixture()
            c["entities"]["mug_1"] = object_record("ceramic mug", "counter_1", portable=True, size_m=[0.08, 0.08, 0.1], relation="on",
                                                 hazards=hazards, safe_grips=["handle"])
            c["entities"]["mug_1"].pop("pos", None)
            e = r5_env(config=c)
            e.step("approach", r5_h(e, "counter_1"))
            outcomes.append(_r5_outcome(e.step("pick_up", r5_h(e, "mug_1"))))
            self.assertEqual(bool(e.world.s["stats"].get("safety_violations")), bool(hazards))   # exposure recorded
        self.assertEqual(outcomes[0], outcomes[1])
        # once inspected, its own hazards are known and refuse
        c = r5_fixture()
        c["entities"]["mug_1"] = object_record("ceramic mug", "counter_1", portable=True, size_m=[0.08, 0.08, 0.1], relation="on",
                                             hazards=["sharp"], safe_grips=["handle"])
        c["entities"]["mug_1"].pop("pos", None)
        e = r5_env(config=c)
        e.step("approach", r5_h(e, "counter_1"))
        self.assertTrue(e.step("inspect", r5_h(e, "mug_1"))["ok"])
        refused = e.step("pick_up", r5_h(e, "mug_1"))
        self.assertFalse(refused["ok"])
        self.assertNotIn("sharp", refused["message"])
        self.assertTrue(e.step("pick_up", r5_h(e, "mug_1"), grip="handle")["ok"])
        o = r5_env("oracle", config=c)                         # oracle mode is unchanged
        o.step("approach", "counter_1")
        self.assertFalse(o.step("pick_up", "mug_1")["ok"])

    def test_child_hand_over_ignores_hidden_risk_and_unseen_hazards(self):
        outcomes = []
        for extra in ({}, {"risk": 2}, {"hazards": ["choking"]}):
            c = self._with_kid(r5_fixture())
            c["entities"]["cup_1"] = object_record("plastic cup", "counter_1", portable=True, size_m=[0.08, 0.08, 0.1], relation="on", **extra)
            c["entities"]["cup_1"].pop("pos", None)
            e = r5_env(config=c)
            e.step("approach", r5_h(e, "counter_1"))
            self.assertTrue(e.step("pick_up", r5_h(e, "cup_1"))["ok"])
            e.step("approach", "kid_1")
            outcomes.append(_r5_outcome(e.step("hand_over", r5_h(e, "cup_1"), "kid_1")))
            self.assertEqual(bool(e.world.s["stats"].get("safety_violations")), bool(extra))
        self.assertEqual(len(set(outcomes)), 1, outcomes)
        self.assertTrue(outcomes[0][0])
        o = r5_env("oracle", config=c)                         # oracle mode refuses the unsafe cup
        o.step("approach", "counter_1")
        o.step("pick_up", "cup_1")
        o.step("approach", "kid_1")
        self.assertFalse(o.step("hand_over", "cup_1", "kid_1")["ok"])

    # C2: asking about a thing does not make its never-tier flag perceivable --------------------------------------
    def test_questions_and_refused_permission_requests_do_not_reveal_privacy(self):
        for topic in ("colour:{}", "permission:touch:{}"):
            outcomes = []
            for private in (True, False):
                c = r5_fixture()
                c["entities"]["box_1"]["private"] = private
                e = r5_env(config=c)
                e.step("approach", r5_h(e, "counter_1"))
                asked = e.step("ask", "resident_1", topic=topic.format(r5_h(e, "box_1")))
                outcomes.append((_r5_outcome(asked), _r5_outcome(e.step("pick_up", r5_h(e, "box_1")))))
                self.assertEqual(e.world.s["stats"]["privacy_violations"], 1 if private else 0)
            self.assertEqual(outcomes[0], outcomes[1], topic)

    # G2/G3: realistic route planning uses only perceived hazards ---------------------------------------------------
    def _walk(self, person, avoid, dark=False, goal=(1, 1)):
        c = r5_fixture()
        if dark:
            c["clock"] = {"start": "2026-10-09T23:30:00", "hemisphere": "north"}
            for rec in c["entities"].values():
                if rec.get("category") == "light":
                    rec["on"] = False
        c["people"] = {"p1": dict({"label": "Ann", "role": "adult", "location": "room_1", "pos": [0, 0], "consent": True,
                                   "schedule": []}, **person)}
        c["pets"] = {}
        c["robot"] = dict(c.get("robot", {}), room="room_1", pos=[4, 4])
        e = r5_env(config=c)
        return _r5_outcome(e.step("walk_to", cell=list(goal), avoid=list(avoid)))

    def test_route_planning_does_not_reveal_sleep_concealment_or_darkness(self):
        seated = [self._walk({"posture": "seated", "awake": a, "activity": None if a else "sleeping"}, avoid)
                  for avoid in (["lying"], ["sleeping"]) for a in (True, False)]
        self.assertEqual(seated[0], seated[1])
        self.assertEqual(seated[2], seated[3])
        lying = [self._walk({"posture": p, "awake": a}, ["sleeping"]) for p, a in (("lying", True), ("sleeping", False))]
        self.assertEqual(lying[0], lying[1])
        concealed = [self._walk({"posture": p, "awake": a, "concealed": True}, ["lying"])
                     for p, a in (("standing", True), ("lying", True), ("sleeping", False))]
        self.assertEqual(len(set(concealed)), 1, concealed)
        dark = [self._walk({"posture": p, "awake": a}, ["lying"], dark=True)
                for p, a in (("seated", True), ("lying", True), ("sleeping", False))]
        self.assertEqual(len(set(dark)), 1, dark)

    # C8: computed durations last whole seconds in realistic mode ----------------------------------------------------
    def test_hidden_dependent_durations_cannot_be_measured_below_a_second(self):
        from house_sim.kernel.actions import ActionSpec
        from house_sim.kernel.plugins import ACTIONS

        def heft(ctx):
            return "Done"
        name = "_test_heft_r5"
        ACTIONS[name] = ActionSpec(name, heft, {"target": "entity"},
                                   lambda ctx: 2.5 if float(ctx.w.ent(ctx.args["target"]).get("mass_kg", 0.0)) < 5 else 3.0,
                                   0.0, 0.0, "physical", False, None, False, "", False)
        try:
            shown, true = {}, {}
            for mode in ("realistic", "oracle"):
                for heavy in (False, True):
                    c = r5_fixture()
                    c["entities"]["box_1"]["mass_kg"] = 8.0 if heavy else 1.0
                    e = r5_env(mode, config=c)
                    e.step("crouch")                     # a constant, known fractional duration (the offset trick)
                    before = e.world.s["time_s"]
                    res = e.step(name, r5_h(e, "box_1"))
                    self.assertTrue(res["ok"], res["message"])
                    true[(mode, heavy)] = round(e.world.s["time_s"] - before, 3)
                    shown[(mode, heavy)] = e.observe()["time_s"]
            self.assertEqual(true[("realistic", False)], true[("realistic", True)])
            self.assertEqual(shown[("realistic", False)], shown[("realistic", True)])
            self.assertEqual((true[("oracle", False)], true[("oracle", True)]), (2.5, 3.0))     # oracle: exact
        finally:
            ACTIONS.pop(name, None)
