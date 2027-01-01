"""house_sim/rl/profile.py: the compact prompt profile, its show requests and the action schema (docs/TRAINING.md).

Offline; train seeds only. tools/rl_prompt_check.py runs the reachability check below on every authored spec.
"""
import hashlib
import importlib.util
import json
import os
import random
import re
import subprocess
import sys
import unittest
from pathlib import Path

from house_sim.eval import llm
from house_sim.eval.agents import action_catalog, make_agent
from house_sim.eval.common import load_authored
from house_sim.eval.gym_env import HouseTaskEnv
from house_sim.kernel import plugins
from house_sim.rl import profile

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("rl_prompt_check", str(ROOT / "tools" / "rl_prompt_check.py"))
check_tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_tool)

# room and geometric camera, a fetch, an inspection with reports, a multi-step repair
SAMPLE = ("T-d901f3b7dda58a-01", "T-1983509f271ebc-01", "T-ad17030a2c3223-01", "A-601417cc8c5d4d-01")
CATALOG = [
    {"name": "approach", "category": "physical", "doc": "Walk to a thing.", "duration_s": 1.0,
     "params": {"target": {"type": "target", "optional": False},
                "speed": {"type": "str", "optional": True, "choices": ["slow", "fast"]}}},
    {"name": "add_to_list", "category": "cognitive",
     "doc": "Add an item to a list. " + "It has a long description. " * 12,
     "params": {"target": {"type": "str", "optional": False}, "item": {"type": "str", "optional": False},
                "qty": {"type": "number", "optional": True, "min": 0.5, "max": 9, "default": 1},
                "merge": {"type": "bool", "optional": True, "default": True},
                "note": {"type": "text", "optional": True}}},
    {"name": "drain", "category": "physical", "doc": "Drain a tub or a tank.", "duration_s": 4.0,
     "params": {"target": {"type": "entity", "optional": False}, "cell": {"type": "cell", "optional": True}}},
]


def observation(things=6):
    """A made-up observation in the shape the realistic perception gives."""
    seen = {"obj_{:08x}".format(i): {
        "label": "cup {}".format(i), "kind": "mug", "location": "obj_00000000" if i % 3 else "kitchen_1",
        "relation": "on", "pos": None if i % 3 else [i % 9, i % 7], "size_m": [0.1, 0.1, 0.12], "size_class": "small",
        "portable": True, "open": False, "openable": False, "soil": {"overall": "clean"}, "wetness": "looks dry",
        "temperature_c": "warm", "spos": [0.25, i / 100.0], "color": None} for i in range(things)}
    return {"room_id": "kitchen_1", "room": {"label": "Kitchen", "floor": 0, "exits": ["hall_1"], "private": False},
            "connections": [{"id": "conn_hall_1__kitchen_1", "to": "hall_1", "kind": "doorway", "width_m": 0.85,
                             "cell": [0, 3], "door": "obj_0000000d", "open": True}],
            "robot": {"pos": [2, 2], "hands": {"left": None, "right": "obj_00000001"}, "posture": "standing",
                      "reach_m": 1.85},
            "holding": ["obj_00000001"], "visible_entities": seen,
            "people": {"resident_1": {"label": "Sam", "awake": False}},
            "pets": {}, "messages": [{"speaker": "resident_1", "text": "Drain the tub."}], "time_s": 12.0,
            "forecast": [{"condition": "rain", "in_h": 6.0 * i, "low_c": 11} for i in range(12)],
            "weather": {"condition": "rain"},
            "weather_now": {"condition": "rain"}, "instruction": "Drain the tub.", "perception": "realistic"}


def agent(replies=(), **options):
    """An LLMAgent whose model sends these replies in turn (the last one again when they run out)."""
    calls = []

    def respond(url, headers, body):
        calls.append(body["messages"])
        text = replies[min(len(calls), len(replies)) - 1]
        return {"choices": [{"message": {"content": text if isinstance(text, str) else json.dumps(text)}}], "usage": {}}
    out = llm.LLMAgent("openai-compatible", model="m", base_url="http://127.0.0.1:9/v1", use_cache=False,
                       transport=llm.FakeTransport(respond), **options)
    out.calls = calls
    return out


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TestFullProfile(unittest.TestCase):
    # taken with the code without profiles (d19fcc16); a deliberate change of the full prompt re-records them
    SYSTEM = "dc82230c93263c968a3d68002654f9e0022d3cbaa37ae24ae6f96c5388a4189b"
    TURN = "3b14b727b527fd3fc60d8fef47e77baeaf1e6596e9dc8ee1136cabe45888e329"

    def test_the_default_prompt_is_the_one_before_profiles(self):
        self.assertEqual(llm.LLMAgent(transport=llm.FakeTransport(None)).max_prompt_tokens, None)
        for options in ({}, {"profile": "full"}):
            full = agent(**options)
            full.reset("Drain the tub.", None, CATALOG)
            self.assertEqual(digest(full.system_text), self.SYSTEM)
            full.step, full.memory = 11, "the tub is upstairs"
            full.history = [{"step": i, "command": {"action": "drain", "target": "obj_00000002"},
                             "result": {"ok": i % 2 == 0, "category": "reach", "message": "word " * 200}}
                            for i in range(1, 11)]
            self.assertEqual(digest(full.render_turn(observation(90))), self.TURN)

    def test_an_option_beside_the_profile_wins_and_an_unknown_profile_is_refused(self):
        compact = agent(profile="compact", history=2, max_note_chars=50)
        self.assertEqual((compact.history_n, compact.max_note_chars), (2, 50))
        self.assertEqual(compact.max_message_chars, profile.PROFILES["compact"]["max_message_chars"])
        self.assertEqual(make_agent("mock", profile="compact").max_prompt_tokens, 8000)     # --agent-opt
        self.assertIsNone(agent(doc_chars=None).doc_chars)          # None still means whole descriptions
        with self.assertRaisesRegex(ValueError, "profile must be one of compact, full"):
            agent(profile="tiny")
        small = agent(profile="compact", max_prompt_tokens=2000)
        with self.assertRaisesRegex(ValueError, "too little room"):
            small.reset("x", None, CATALOG)


class TestShow(unittest.TestCase):
    def play(self, replies, obs=None):
        """(command, agent) of one act() over these replies."""
        compact = agent(replies, profile="compact")
        compact.reset("Drain the tub.", None, CATALOG)
        return compact.act(obs or observation(), None), compact

    def test_a_show_request_is_answered_in_the_same_turn_and_costs_no_step(self):
        ask = {"action": "show", "target": "add_to_list, forecast, obj_00000004, no such thing", "note": "asked"}
        command, compact = self.play([ask, {"action": "look"}])
        self.assertEqual(command, {"action": "look"})
        self.assertEqual((compact.step, len(compact.calls), compact.memory), (1, 2, "asked"))
        before, after = compact.calls[0][1]["content"], compact.calls[1][1]["content"]
        self.assertNotIn("add_to_list(", before)
        self.assertIn("SHOWN add_to_list: add_to_list(target, item, qty?:number[0.5..9], merge?:bool, note?)", after)
        self.assertIn("It has a long description. It has", after)       # the whole description
        self.assertIn("Defaults: qty 1; merge.", after)
        self.assertNotIn("in_h: 66.0", before)
        self.assertIn("in_h: 66.0", after)                              # a section, whole
        self.assertNotIn("spos", before)
        self.assertIn("spos: [0.25, 0.04]", after)                      # a thing, every field
        self.assertIn("SHOWN no such thing: nothing in view has this name", after)

    def test_an_action_stays_listed_and_a_thing_does_not(self):
        ask = {"action": "show", "target": "Add to list, obj_00000004"}
        compact = agent([ask, {"action": "look"}], profile="compact")
        compact.reset("Say hello.", None, CATALOG)
        compact.act(observation(), None)
        compact.act(observation(), {"ok": True, "message": "", "category": ""})
        later = compact.calls[-1][1]["content"]
        self.assertIn("\nadd_to_list(", later)
        self.assertNotIn("SHOWN", later)
        compact.reset("Say hello.", None, CATALOG)      # a new episode knows nothing of the last one
        self.assertEqual((compact.known, compact.shown), ([], []))

    def test_a_model_that_only_asks_is_refused_in_the_end(self):
        command, compact = self.play([{"action": "show", "target": "drain"}])
        self.assertEqual((command["action"], len(compact.calls)), ("show", profile.MAX_SHOWS + 1))
        full = agent([{"action": "show", "target": "drain"}])           # the full profile knows no such request
        full.reset("Drain the tub.", None, CATALOG)
        self.assertEqual((full.act(observation(), None)["action"], len(full.calls)), ("show", 1))

    def test_a_reply_that_cannot_be_read_after_a_show_is_an_unusable_reply(self):
        command, compact = self.play([{"action": "show", "target": ["drain"]}, "no command"])
        self.assertEqual((command["action"], compact.usage()["invalid"]), (None, 1))


class TestCompactTurn(unittest.TestCase):
    def turn(self, obs, **state):
        compact = agent(profile="compact")
        compact.reset(state.pop("instruction", "Drain the tub."), None, CATALOG)
        compact.step = 1
        for key, value in state.items():
            setattr(compact, key, value)
        return compact.render_turn(obs), compact

    def test_everything_perceived_is_listed_or_named(self):
        obs = observation(40)
        text, compact = self.turn(obs)
        for handle, record in obs["visible_entities"].items():
            self.assertIn("{} {}".format(handle, record["label"]), text)
        self.assertIn("hall_1 (conn_hall_1__kitchen_1) at 0,3; width 0.85 m; door obj_0000000d open", text)
        self.assertIn("resident_1: label Sam; awake no", text)          # a false field is a fact, except the usual ones
        self.assertIn("room: id kitchen_1; name Kitchen", text)
        self.assertIn("MORE (show): robot, room, forecast", text)
        self.assertEqual(text.count("Drain the tub."), 1)               # the instruction is not quoted again
        self.assertIn("\ndrain(target, cell?:cell) - ", text)
        self.assertNotIn("add_to_list(", text)
        self.assertIn(" add_to_list drain", compact.system_text.replace("\n", " "))
        self.assertIn("\napproach(target, speed?:slow|fast) - Walk to a thing.", compact.system_text)

    def test_a_section_with_an_empty_entry_is_named_and_shown_whole(self):
        obs = observation()
        obs["admin"] = {"lists": {"shopping": {}}, "inventory": {}}     # there is a shopping list, with nothing on it
        obs["grid"] = {"blocked": [], "hazards": []}
        text = self.turn(obs)[0]
        self.assertIn("MORE (show): robot, room, admin, forecast\n", text)
        asked = self.turn(obs, shown=["admin"])[0]
        self.assertIn("SHOWN admin: admin: {lists: {shopping: {}}, inventory: {}}\n", asked)
        obs["admin"]["lists"]["groceries"] = {"milk": {"qty": 1}}
        text = self.turn(obs)[0]
        self.assertIn("\nadmin:\n  lists: groceries {milk: {qty: 1}}\n", text)
        self.assertIn("MORE (show): robot, room, admin, forecast\n", text)

    def test_the_turn_holds_nothing_the_agent_was_not_given(self):
        obs = observation(40)
        text = self.turn(obs)[0]
        self.assertLessEqual(set(re.findall(r"obj_\w+", text)), set(re.findall(r"obj_\w+", json.dumps(obs))))
        self.assertEqual(obs, observation(40))                          # and the observation is not changed

    def test_no_turn_is_over_the_limit(self):
        long = "word " * 5000
        history = [{"step": i, "command": {"action": "drain", "target": long}, "result": {"ok": True, "message": long}}
                   for i in range(9)]
        crowd = observation(700)
        crowd["people"] = {"person_{}".format(i): {"label": long} for i in range(5)}
        for obs, state in ((observation(700), {}), (crowd, {"history": history, "memory": long, "instruction": long}),
                           (crowd, {"shown": [long, "cup", "forecast", "people"] * 2, "known": ["add_to_list"]})):
            text, compact = self.turn(obs, **state)
            size = llm.estimate_tokens(compact.system_text) + llm.estimate_tokens(text) + profile.RESERVE_CHARS // 3
            self.assertLessEqual(size, compact.max_prompt_tokens + 1)
            self.assertIn("\nMORE (show): ", text)
            self.assertTrue(text.endswith("as one JSON object."))
        self.assertIn("things not listed (show one by name): 1 cup", self.turn(observation(700))[0])

    def test_an_open_state_that_is_not_known_is_not_said_to_be_closed(self):
        obs = observation(2)
        obs["connections"].append({"id": "conn_b", "to": "bath_1", "cell": [1, 1], "width_m": 0.8,
                                   "door": "obj_0000000e"})
        obs["visible_entities"]["obj_00000000"].update(openable=True, open=None)
        text = self.turn(obs)[0]
        self.assertIn("bath_1 (conn_b) at 1,1; width 0.8 m; door obj_0000000e\n", text)
        self.assertNotIn("closed", text)
        obs["visible_entities"]["obj_00000000"]["open"] = obs["connections"][1]["open"] = False
        self.assertEqual(self.turn(obs)[0].count("closed"), 2)

    def test_the_prompt_does_not_depend_on_the_hash_seed(self):
        code = ("from house_sim.eval.agents import action_catalog\nfrom house_sim.kernel.engine import HouseEnv\n"
                "from tests.test_rl_profile import agent, digest, observation\n"
                "a = agent(profile='compact')\n"
                "a.reset('Clean, dry and fold what is wet in the kitchen, then report the leaking tap and set the "
                "washing machine timer.', None, action_catalog(HouseEnv(seed=3)))\n"
                "print(digest(repr((a.system_text, a.render_turn(observation()), a.compact._weights,\n"
                "                   a.compact.matching_actions(a.instruction, [], 'wet cup')))))\n")
        outs = set()
        for seed in ("0", "1", "987"):
            proc = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True,
                                  env=dict(os.environ, PYTHONHASHSEED=seed), timeout=600)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            outs.add(proc.stdout)
        self.assertEqual(len(outs), 1)

    def test_the_newest_result_is_whole_and_the_older_ones_are_cut(self):
        def result(name):       # an inspection's: what was found comes last
            return {"ok": True, "category": "", "message": "word " * 380 + name}
        history = [{"step": i, "command": {"action": "drain"}, "result": result("obj_0000abc{}".format(i))}
                   for i in (1, 2)]
        text, compact = self.turn(observation(), history=history)
        self.assertIn("obj_0000abc2", text)
        self.assertNotIn("obj_0000abc1", text)
        said = "Drain the tub, " + "and then the sink, " * 40 + "and stop."
        obs = dict(observation(), instruction=said)
        text, compact = self.turn(obs, history=history, memory="a note " * 1600)
        self.assertIn(said, text)               # when the lines above are too long, only the longest are cut
        self.assertNotIn("a note " * 1600, text)
        size = llm.estimate_tokens(compact.system_text) + llm.estimate_tokens(text)
        self.assertLessEqual(size, compact.max_prompt_tokens)

    def test_broken_observations_do_not_break_the_prompt(self):
        obs = observation(3)
        obs["visible_entities"].update({
            "obj_a": {"label": "a", "location": "obj_b"}, "obj_b": {"label": "b", "location": "obj_a"}, "obj_c": None,
            "obj_d": {"label": "d", "location": "obj_d"}})
        text = self.turn(obs)[0]
        for part in ("obj_a a", "obj_b b", "obj_c thing", "obj_d d"):
            self.assertIn(part, text)
        self.assertIn("things in view:\n(none)", self.turn({})[0])
        self.assertIn("things in view:\n(none)", self.turn(None)[0])

    def test_refused_and_named_actions_come_first(self):
        history = [{"step": 1, "command": {"action": "approach", "target": "x"},
                    "result": {"ok": False, "category": "x", "message": "use add_to_list first"}}]
        text = self.turn(observation(), history=history, instruction="Say hello.")[0]
        self.assertIn("ACTIONS that may fit (more by name in the list above):\nadd_to_list(", text)


class TestReferencesStayReachable(unittest.TestCase):
    def test_a_model_that_uses_only_what_it_was_shown_replays_the_reference(self):
        specs = load_authored()[0]
        limit = profile.PROFILES["compact"]["max_prompt_tokens"]
        for cid in SAMPLE:
            row = check_tool.check(specs[cid])
            self.assertEqual((row["missing"], row["invalid"], row["changed"]), ([], [], []), cid)
            self.assertTrue(row["success"] and row["ok"], cid)
            self.assertLessEqual(max(row["tokens"]["compact"] + row["tokens"]["show"]), limit)
            self.assertGreater(min(row["tokens"]["full"]), 3 * limit)
            self.assertEqual(sum(row["listed"].values()), row["steps"], cid)

    def test_a_value_is_found_however_it_is_written(self):
        for value, there, not_there in ((20.0, "turns?:number[0.05..20.0]", "1.20"), (20, "x: 20,", "x: 20.5"),
                                        ([3, 4], "at 3,4;", "at 3,41"), ("obj_1", "[obj_1]", "obj_12"),
                                        ("open", "door open", "nav.open")):
            self.assertTrue(re.search(check_tool.pattern(value), there), value)
            self.assertFalse(re.search(check_tool.pattern(value), not_there), value)

    def test_the_check_notices_what_a_prompt_hides(self):
        row = {"tokens": {"full": [], "compact": [], "show": []}, "missing": [], "own": [],
               "listed": {"show": 0, "turn": 0}}
        self.assertEqual(check_tool.values({"a": "ask:obj_1", "b": ["obj_2", True, [3, 4]]}),
                         ["ask:obj_1", "obj_1", "obj_2", [3, 4]])
        plan = [{"action": "drain", "target": "obj_00000004", "cell": [3, 4], "part": "plug"},
                {"action": "drain", "target": "cellar"}]
        model = check_tool.Model(row, CATALOG, plan)
        model.look({"spot": [3, 4], "unnamed": "cellar", "visible_entities": {"obj_00000004": {"kind": "tank"}}})
        prompt = [{"content": "drain\nobj_00000004\nMORE (show): room, spot"}]
        self.assertEqual(json.loads(model.answer_compact(prompt)), {"action": "show", "target": "drain, spot"})
        self.assertEqual(json.loads(model.answer_compact(prompt)), {"action": "show", "target": "drain, spot"})
        self.assertEqual(json.loads(model.answer_compact(prompt)), {"action": "show", "target": "drain, spot"})
        self.assertEqual(json.loads(model.answer_compact(prompt)), plan[0])      # it gives up asking
        # the cellar is needed only later, but this is the moment the agent was given it; nothing gave the plug
        self.assertEqual([m["value"] for m in row["missing"]], ['"cellar"', "drain", "spot"])
        self.assertEqual((row["own"], row["listed"]["show"]), (["plug", [3, 4]], 1))
        row["missing"].clear()      # a value that only the raw result of the last step held
        model.look({}, {"ok": True, "message": "The plug is out."})
        model.answer_compact([{"content": "SHOWN drain: drain(target)\nMORE (show): room"}])
        self.assertEqual([m["value"] for m in row["missing"]], ['"plug"'])


class TestActionSchema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plugins.load_domains()
        env = HouseTaskEnv(SAMPLE[0])
        env.reset(seed=0)
        cls.catalog = action_catalog(env._env)
        cls.schema = profile.action_schema(cls.catalog)

    def sample(self, schema, rng):
        """A random value the schema accepts."""
        if "enum" in schema:
            return rng.choice(schema["enum"])
        if "const" in schema:
            return schema["const"]
        kind = schema.get("type")
        low, high = schema.get("minimum", -5), schema.get("maximum", schema.get("minimum", -5) + 10)
        if kind == "integer":
            return rng.randint(low, high)
        if kind == "object":
            required = schema.get("required", ())
            return {k: self.sample(v, rng) for k, v in schema.get("properties", {}).items()
                    if k in required or rng.random() < 0.7}
        return {"number": rng.uniform(low, high), "boolean": True, "string": "kitchen_1",
                "array": [self.sample(schema.get("items", {"type": "integer"}), rng) for _ in range(2)]}.get(
                    kind, {"weather": "rain"})

    def test_what_the_schema_accepts_the_kernel_takes(self):
        rng = random.Random(3)
        for item in self.schema["anyOf"]:
            for _ in range(3):
                reply = self.sample(item, rng)
                self.assertTrue(check_tool.valid(self.schema, reply), reply)
                command, note = llm.to_command(json.dumps(reply))
                self.assertEqual(note, reply.get("note"))
                if command["action"] in ("done", "show"):
                    continue
                spelled = {k: v for k, v in reply.items() if k != "note" and (k, v) != ("params", {})}
                self.assertEqual(check_tool.reply(command), spelled)
                command.pop("action")
                plugins.ACTIONS[reply["action"]].validate(command)      # raises on a parameter it does not take

    def test_what_is_not_a_command_is_not_accepted(self):
        good = {"action": "wait", "seconds": 5}
        self.assertTrue(check_tool.valid(self.schema, good))
        for change in ({"seconds": 0}, {"seconds": 2.5}, {"seconds": "5"}, {"secs": 5}, {"action": "teleport"},
                       {"action": None}):
            self.assertFalse(check_tool.valid(self.schema, dict(good, **change)), change)
        self.assertFalse(check_tool.valid(self.schema, {"action": "approach"}))             # a required parameter
        self.assertFalse(check_tool.valid(self.schema, {"action": "approach", "target": ""}))
        walk = {"action": "walk_to", "cell": [1, 2]}
        self.assertTrue(check_tool.valid(self.schema, dict(walk, avoid=["wet"])))
        self.assertFalse(check_tool.valid(self.schema, dict(walk, avoid=[1])))
        oven = {"action": "preheat", "target": "obj_1", "temp": 350}
        for unit, fits in (("f", True), ("F", True), ("K", False)):         # units are written in capitals too
            self.assertEqual(check_tool.valid(self.schema, dict(oven, unit=unit)), fits, unit)
        self.assertTrue(check_tool.valid(self.schema, {"action": "show", "target": "wait"}))
        without = profile.action_schema(self.catalog, show=False)
        self.assertFalse(check_tool.valid(without, {"action": "show", "target": "wait"}))
        self.assertNotIn(profile.SHOW, plugins.ACTIONS)     # a catalog action of this name would be shadowed
        self.assertLessEqual(set(profile.CORE), set(plugins.ACTIONS))


if __name__ == "__main__":
    unittest.main()
