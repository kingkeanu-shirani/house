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

    def test_what_is_in_their_bag_is_theirs_too(self):
        self.m.person("ann", "living", [6, 5])
        self.give("bag", label="tote", container=True, accepts_items=True, capacity_l=10.0, size_m=[0.4, 0.3, 0.3])
        self.m.add("wallet", "generic_item", "bag", label="wallet", mass_kg=0.1, size_m=[0.1, 0.08, 0.02])
        self.assertEqual(step(self.m.env(pos=(5, 5)), "pick_up", "wallet")["category"], "social")
        self.m.c["people"]["ann"]["offering"] = "bag"
        ok(self, step(self.m.env(pos=(5, 5)), "pick_up", "wallet"))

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


if __name__ == "__main__":
    unittest.main()
