"""What an LLM agent is shown (house_sim/eval/compact.py): bounded, valid JSON, whole ids, and byte-identical to the
renderer the recorded runs used whenever nothing that matters had to go."""
import json
import os
import random
import re
import subprocess
import sys
import unittest
from pathlib import Path

from house_sim.eval import compact as C
from house_sim.eval import dataset
from house_sim.eval import llm as L
from house_sim.eval import viewer
from house_sim.kernel.engine import HouseEnv
from house_sim.tasks.verify import build

ROOT = Path(__file__).resolve().parents[1]
SPEC_IDS = ("T-ce25a2474ffb3d-01", "A-04b40946bea880-01", "T-fc5c1e1b7eeccc-01", "T-df60f56a4cce54-01")
MARKER = re.compile(r"\.\.\.\(\+\d+ (?:more|chars)\)|^\+\d+ more$|^\d+(?= (?:farther|other) entities)")


# ----- the renderer of the recorded runs, frozen ----------------------------------------------------------------------
def old_prune(value, max_list):
    if isinstance(value, dict):
        out = {k: old_prune(v, max_list) for k, v in value.items()}
        return {k: v for k, v in out.items() if not (v is None or v == "" or v == [] or v == {})}
    if isinstance(value, list):
        items = [old_prune(v, max_list) for v in value]
        return items if len(items) <= max_list else items[:max_list] + ["...(+{} more)".format(len(items) - max_list)]
    return round(value, 3) if isinstance(value, float) else value


def old_observation(obs, max_list=25, max_entities=80, max_chars=12000):
    boring = {"soil": {"overall": "clean"}, "wetness": "looks dry", "temperature_c": "room temperature"}
    obs = {k: v for k, v in obs.items() if k not in ("instruction", "perception")}
    if obs.get("weather_now") == obs.get("weather"):
        obs.pop("weather_now", None)
    cleaned = {h: {k: v for k, v in r.items() if boring.get(k, boring) != v}
               for h, r in (obs.get("visible_entities") or {}).items()}
    robot = (obs.get("robot") or {}).get("pos") or [0, 0]

    def distance(item):
        pos, parent = item[1].get("pos"), item[1].get("location")
        if parent == "robot":
            return (-1, item[0])
        pos = pos or (cleaned[parent].get("pos") if parent in cleaned else None)
        cells = abs(float(pos[0]) - float(robot[0])) + abs(float(pos[1]) - float(robot[1])) if pos else 10 ** 6
        return (cells, item[0])

    ranked, limit = sorted(cleaned.items(), key=distance), max(1, int(max_entities))
    while True:
        keep = dict(ranked[:limit])
        trimmed = dict(obs, visible_entities={h: keep[h] for h in cleaned if h in keep})
        if len(cleaned) > len(keep):
            trimmed["visible_entities_omitted"] = (
                "{} farther entities not listed; move closer or look to see them".format(len(cleaned) - len(keep)))
        text = json.dumps(old_prune(trimmed, max_list), ensure_ascii=False, separators=(",", ":"))
        if len(text) <= max_chars or limit <= 5:
            return text if len(text) <= max_chars else text[:max_chars] + "...(observation truncated)"
        limit = max(5, int(limit * 0.7))


# ----- helpers --------------------------------------------------------------------------------------------------------
def strict(text):
    """json.loads that refuses NaN and Infinity, as any other JSON reader does."""
    def refuse(word):
        raise ValueError(word)
    return json.loads(text, parse_constant=refuse)


def tokens(text):
    return set(re.findall(r"[\w-]+", text))


def half_tokens(string, source):
    """The words, ids and numbers of a shown string that the source does not hold whole (markers aside)."""
    return tokens(MARKER.sub(" ", string)) - source


def untrue_count(shown, source):
    """The first place where what is shown and the count of what is missing do not add up to the source, or None."""
    if isinstance(shown, dict):
        kept = {k: v for k, v in shown.items() if k not in ("...", "shortened")}
        missing = len(source) - len(kept)
        if shown.get("...", "+0 more") != "+{} more".format(missing):
            return "{} of {} fields, {!r}".format(len(kept), len(source), shown.get("..."))
        return next(filter(None, (untrue_count(v, source[k]) for k, v in kept.items())), None)
    if isinstance(shown, list):
        more = re.fullmatch(r"\.\.\.\(\+(\d+) more\)", str(shown[-1])) if shown else None
        kept = shown[:-1] if more else shown
        if len(kept) + (int(more.group(1)) if more else 0) != len(source):
            return "{} of {} items, {!r}".format(len(kept), len(source), shown[-1:])
        return next(filter(None, map(untrue_count, kept, source)), None)
    if shown == source:
        return None
    more = re.search(r"\.\.\.\(\+(\d+) chars\)$", str(shown))
    if more and source.startswith(shown[:more.start()]) and len(source) == more.start() + int(more.group(1)):
        return None
    return "{!r} for {!r}".format(shown, source)


def strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


OWN_WORDS = tokens(C.SHORTENED + C.OMITTED + " farther other shortened visible_entities_omitted")


def real_observation(cid, seed=0, camera="room", commands=()):
    spec = SPECS[cid]
    config, task, _ = build(spec, seed, camera=camera, perception="realistic")
    env = HouseEnv(config, task, seed, perception="realistic", camera=camera, trace=False)
    for command in commands:
        env.step(**command)
    return env.observe()


SPECS = {}


def setUpModule():
    with open(ROOT / "tasks" / "specs.jsonl", encoding="utf-8") as lines:
        for line in lines:
            if any(cid in line for cid in SPEC_IDS):
                record = json.loads(line)
                SPECS[record["catalog_id"]] = record["spec"]


def random_text(rng):
    words = ("cup", "caf\u00e9", "\u53a8\u623f", "\U0001f468\u200d\U0001f373", "na\u00efve", "a\"b", "x\\y", "l1\nl2",
             "tab\t", "obj_%08x" % rng.getrandbits(32), "z" * rng.randint(1, 60), "\u0000", "12.5", "(ok)")
    return " ".join(rng.choice(words) for _ in range(rng.choice((0, 1, 3, 12, 80))))


def random_value(rng, depth=0):
    kind = rng.randrange(8 if depth < 5 else 5)
    if kind == 0:
        return rng.choice((None, True, False, 0, -7, 10 ** 15, "", 3.14159265, -0.0004, 1e300, float("nan"),
                           float("inf"), float("-inf")))
    if kind <= 2:
        return random_text(rng)
    if kind <= 4:
        return "obj_%08x" % rng.getrandbits(32)
    size = rng.choice((0, 1, 4, 30))
    if kind == 5:
        return [random_value(rng, depth + 1) for _ in range(size)]
    keys = [rng.choice(("label", "kind", "obj_%08x" % rng.getrandbits(32), "field_%d" % rng.randrange(99)))
            for _ in range(size)]
    return {key: random_value(rng, depth + 1) for key in keys}


def random_observation(rng):
    entities = {}
    for _ in range(rng.choice((0, 3, 40, 200))):
        record = {"label": random_text(rng) if rng.random() < 0.1 else rng.choice(("mug", "smoke alarm", "red towels")),
                  "kind": "thing", "location": rng.choice(["robot", "kitchen_1"] + sorted(entities)[:3])}
        if rng.random() < 0.8:
            record["pos"] = [rng.randrange(20), rng.randrange(20)]
        if rng.random() < 0.2:
            record["extra"] = random_value(rng, 2)
        entities["obj_%08x" % rng.getrandbits(32)] = record
    obs = {"instruction": "Fold the towels", "room_id": "kitchen_1", "robot": {"pos": [rng.randrange(20), 3]},
           "visible_entities": entities, "holding": [h for h, r in entities.items() if r["location"] == "robot"]}
    for key in ("people", "notices", "sounds", "forecast", "grid", "connections", "camera", "nav", "field_1"):
        if rng.random() < 0.6:
            obs[key] = random_value(rng)
    return obs


class RealObservationTests(unittest.TestCase):
    """Observations of authored specs as built: what the recorded prompts held."""

    def test_an_observation_that_fits_is_byte_identical(self):
        checked = 0
        for cid in SPEC_IDS:
            for camera in ("room", "geometric"):
                obs = real_observation(cid, camera=camera, commands=({"action": "look"},))
                roomy = dict(max_entities=1000, max_chars=10 ** 6)
                self.assertEqual(C.compact_observation(obs, **roomy), old_observation(obs, **roomy))
                old = old_observation(obs)
                if "visible_entities_omitted" not in old:
                    again = C.compact_observation(obs, instruction=obs["instruction"], recent="obj_12345678")
                    self.assertEqual(again, old)
                    checked += 1
        self.assertGreater(checked, 0)

    def test_everything_the_robot_sees_is_at_least_named(self):
        """The recorded runs' text left out 61 % of what the robot saw (a kitchen's oven, sink and counter too) and told the
        agent to look or come closer, which listed no more."""
        left_out = 0
        for cid in SPEC_IDS:
            for go in ((), ({"action": "go_to", "target": "kitchen_1"},)):
                obs = real_observation(cid, commands=go)
                text = L.MockLLMAgent(responses=[]).render_turn(obs).split("OBSERVATION (JSON):\n")[1]
                data = json.JSONDecoder().raw_decode(text)[0]
                shown, named = data["visible_entities"], data.get("also_visible", {})
                self.assertEqual(set(shown) | set(named), set(obs["visible_entities"]), (cid, go))
                self.assertFalse(set(shown) & set(named))
                for handle, name in named.items():
                    record = obs["visible_entities"][handle]
                    self.assertEqual(name, record.get("label") or record.get("kind"))
                left_out += len(named)
        self.assertGreater(left_out, 20, "else this tests nothing")

    def test_small_limits_gave_broken_json_and_no_longer_do(self):
        for cid in SPEC_IDS[:2]:
            obs = real_observation(cid)
            source = tokens(json.dumps(obs, ensure_ascii=False)) | OWN_WORDS
            broken = 0
            for limit in (200, 500, 1000, 2000, 3000, 4000, 6000):
                try:
                    json.loads(old_observation(obs, max_chars=limit))
                except ValueError:
                    broken += 1
                text = C.compact_observation(obs, max_chars=limit)
                self.assertLessEqual(len(text), limit)
                data = strict(text)
                for string in strings(data):
                    self.assertEqual(half_tokens(string, source), set())
            self.assertGreater(broken, 2, "the case this replaces")
            self.assertIn("shortened", strict(C.compact_observation(obs, max_chars=2000)))

    def test_a_small_limit_still_tells_who_is_there_and_what_is_held(self):
        obs = real_observation(SPEC_IDS[0])
        obs["people"] = {"child_1": {"label": "Riley (child)", "role": "child", "pos": [1, 1]}}
        held = sorted(obs["visible_entities"])[-1]
        obs["holding"] = [held]
        obs["visible_entities"][held]["location"] = "robot"
        data = strict(C.compact_observation(obs, max_chars=1500))
        self.assertEqual(data["people"], obs["people"])
        self.assertEqual(data["holding"], [held])
        self.assertIn(held, data["visible_entities"])
        shown = [h for h in data["visible_entities"] if h != "..."]
        self.assertEqual(data["visible_entities"]["..."], "+{} more".format(len(obs["visible_entities"]) - len(shown)))


class SelectionTests(unittest.TestCase):
    """Which entities stay when some must go."""

    def setUp(self):
        entities = {"obj_%08d" % i: {"label": "box", "kind": "box", "pos": [5 + i, 0], "location": "hall_1"}
                    for i in range(30)}
        entities["obj_held0000"] = {"label": "tray", "location": "robot"}
        self.obs = {"room_id": "hall_1", "robot": {"pos": [0, 0]}, "holding": ["obj_held0000"],
                    "grid": {"hazards": []}, "visible_entities": entities}

    def kept(self, extra=None, **more):
        self.obs["visible_entities"].update(extra or {})
        return set(strict(C.compact_observation(self.obs, max_entities=6, **more))["visible_entities"])

    def test_nearest_first_as_before_when_nothing_else_matters(self):
        self.assertEqual(strict(C.compact_observation(self.obs, max_entities=6, instruction="Water the ferns"))
                         ["visible_entities"], strict(old_observation(self.obs, max_entities=6))["visible_entities"])

    def test_a_thing_in_a_thing_on_a_thing_is_as_near_as_they_are(self):
        # a kettle on its base on the counter counted as far away at any distance: walking up never listed it
        self.obs["visible_entities"].update({
            "obj_counter0": {"label": "counter", "pos": [1, 0], "location": "hall_1"},
            "obj_base0000": {"label": "kettle base", "location": "obj_counter0"},
            "obj_kettle00": {"label": "kettle", "location": "obj_base0000"},
            "obj_loop0001": {"label": "ring", "location": "obj_loop0002"},
            "obj_loop0002": {"label": "ring", "location": "obj_loop0001"}})
        kept = self.kept()
        self.assertIn("obj_kettle00", kept)
        self.assertNotIn("obj_loop0001", kept)

    def test_the_names_of_the_rest_take_a_quarter_at_most(self):
        self.obs["visible_entities"].update({"obj_%08d" % i: {"label": "a box with quite a long name", "pos": [40 + i, 0]}
                                             for i in range(100, 400)})
        data = strict(C.compact_observation(self.obs, max_entities=6, max_chars=4000))
        self.assertLessEqual(len(json.dumps(data["also_visible"], separators=(",", ":"))), 1000)
        shown = len(data["visible_entities"]) + len(data["also_visible"]) - 1
        self.assertEqual(data["also_visible"]["..."], "+{} more".format(len(self.obs["visible_entities"]) - shown))

    def test_a_far_danger_stays(self):
        far = {"location": "hall_1", "pos": [90, 9], "label": "thing"}
        self.assertIn("obj_fire", self.kept({"obj_fire": dict(far, on_fire=True)}))
        # a fire is a thing of its own, on what burns; its handle is what an extinguisher is aimed at
        flames = {"kind": "fire", "label": "fire (armchair)", "location": "obj_chair"}
        self.assertIn("obj_flames", self.kept({"obj_chair": dict(far, label="armchair"), "obj_flames": flames}))
        self.obs["sounds"] = [{"kind": "siren", "source": "obj_loud"}]
        self.assertIn("obj_loud", self.kept({"obj_loud": dict(far)}))
        self.obs["grid"]["hazards"] = [{"cell": [90, 9], "kind": "slip", "source": "obj_puddle"},
                                       {"cell": [90, 8], "kind": "floor_item", "source": "obj_shoe"}]
        kept = self.kept({"obj_puddle": dict(far), "obj_shoe": dict(far)})
        self.assertIn("obj_puddle", kept)
        self.assertNotIn("obj_shoe", kept)
        self.assertIn("obj_held0000", kept)

    def test_a_thing_named_after_a_line_break_in_a_message_stays(self):
        self.obs["messages"] = [{"text": "Watch out\nobj_loud is hot"}]
        self.assertIn("obj_loud", self.kept({"obj_loud": {"location": "hall_1", "pos": [90, 9], "label": "thing"}}))

    def test_the_ones_left_out_are_called_farther_only_when_they_are(self):
        far = {"obj_fire": {"location": "hall_1", "pos": [90, 9], "label": "thing", "on_fire": True}}
        key = "visible_entities_omitted"
        self.assertTrue(strict(C.compact_observation(self.obs, max_entities=6))[key].startswith("25 farther entities"))
        self.obs["visible_entities"].update(far)
        self.assertTrue(strict(C.compact_observation(self.obs, max_entities=6))[key].startswith("26 other entities"))

    def test_a_thing_without_a_usable_place_counts_as_far(self):
        for pos in ({"x": 1, "y": 1}, [10 ** 400, 1], ["a", 1], [1], [float("nan"), 1]):
            self.assertNotIn("obj_odd", self.kept({"obj_odd": {"label": "thing", "pos": pos}}), str(pos)[:20])

    def test_a_number_in_the_note_is_not_a_thing(self):
        far = {"location": "hall_1", "pos": [90, 9], "label": "lamp"}
        extra = {"cat_12": dict(far), "obj_0000beef": dict(far)}
        kept = self.kept(extra, recent="12 steps left, go back to 0000beef")
        self.assertIn("obj_0000beef", kept)
        self.assertNotIn("cat_12", kept)

    def test_what_was_just_used_and_what_the_instruction_names_stay(self):
        far = {"location": "hall_1", "pos": [90, 9], "kind": "thing"}
        extra = {"obj_aaaaaaaa": dict(far, label="lamp"), "obj_bbbbbbbb": dict(far, label="blue mug"),
                 "obj_cccccccc": dict(far, label="spoon")}
        kept = self.kept(extra, instruction="Please wash all the mugs", recent='{"target": "obj_aaaaaaaa"}')
        self.assertIn("obj_aaaaaaaa", kept)
        self.assertIn("obj_bbbbbbbb", kept)
        self.assertNotIn("obj_cccccccc", kept)

    def test_the_thing_asked_about_outranks_a_crowd_within_reach(self):
        crowd = {"obj_near%04d" % i: {"label": "jar", "pos": [i % 3, 1], "location": "hall_1"} for i in range(20)}
        named = {"obj_tv000000": {"label": "TV", "kind": "tv", "pos": [70, 0], "location": "hall_1"},
                 "obj_stand000": {"label": "TV stand", "kind": "table", "pos": [70, 0], "location": "hall_1"}}
        kept = self.kept(dict(crowd, **named), instruction="Is the TV on?")
        self.assertIn("obj_tv000000", kept)
        self.assertNotIn("obj_stand000", kept, "a thing that only shares a word waits behind what is within reach")

    def test_many_named_things_leave_room_for_what_is_within_reach(self):
        mugs = {"obj_mug%05d" % i: {"label": "mug", "pos": [40 + i, 0], "location": "hall_1"} for i in range(10)}
        near = {"label": "vase", "pos": [1, 0], "location": "hall_1"}
        self.assertIn("obj_near", self.kept(dict(mugs, obj_near=near), instruction="wash the mugs"))

    def test_a_note_full_of_handles_leaves_room_for_what_is_within_reach(self):
        far = {"obj_far%05d" % i: {"label": "sock", "pos": [40 + i, 0], "location": "hall_1"} for i in range(60)}
        near = {"obj_near%04d" % i: {"label": "jar", "pos": [1, i], "location": "hall_1"} for i in range(4)}
        self.obs["visible_entities"].update(far, **near)
        note = "socks seen: " + " ".join(sorted(far)) + '\n{"action": "inspect", "target": "obj_00000029"}'
        shown = set(strict(C.compact_observation(self.obs, max_entities=20, recent=note))["visible_entities"])
        self.assertLessEqual(set(near), shown)
        self.assertIn("obj_00000029", shown, "the last command still counts first")
        self.assertLessEqual(set(sorted(far)[-7:]), shown, "so do the things the note mentions last")

    def test_the_words_of_the_room_name_nothing_in_it(self):
        extra = {"obj_aaaaaaaa": {"label": "hall window", "pos": [90, 9], "location": "hall_1"}}
        self.assertNotIn("obj_aaaaaaaa", self.kept(extra, instruction="Find the keys in the hall"))

    def test_the_agent_ranks_by_its_own_note_and_commands(self):
        far = {"location": "hall_1", "pos": [90, 9], "kind": "thing", "label": "lamp"}
        self.obs["visible_entities"].update(obj_aaaaaaaa=dict(far), obj_bbbbbbbb=dict(far), obj_cccccccc=dict(far))
        agent = L.MockLLMAgent(responses=[], max_entities=6)
        agent.reset("Tidy up", self.obs, [])
        agent.memory = "come back to obj_aaaaaaaa"
        agent.history = [{"step": 1, "command": {"action": "inspect", "target": "obj_bbbbbbbb"},
                          "result": {"ok": True, "message": "fine"}}]
        shown = json.JSONDecoder().raw_decode(agent.render_turn(self.obs).split("OBSERVATION (JSON):\n")[1])[0]
        shown = shown["visible_entities"]
        self.assertIn("obj_aaaaaaaa", shown)
        self.assertIn("obj_bbbbbbbb", shown)
        self.assertNotIn("obj_cccccccc", shown)


class PropertyTests(unittest.TestCase):
    """Seeded random observations under random limits."""

    def check(self, obs, **limits):
        text = C.compact_observation(obs, instruction="Fold the towels", **limits)
        self.assertEqual(text, C.compact_observation(obs, instruction="Fold the towels", **limits))
        self.assertLessEqual(len(text), max(limits.get("max_chars", 12000), 30))
        data = strict(text)
        source = tokens("\n".join(strings(C._prune(obs)))) | OWN_WORDS
        for string in strings(data):
            self.assertEqual(half_tokens(string, source), set(), string[:200])
        if "shortened" in data:
            whole = C._prune({k: v for k, v in obs.items() if k not in C.OBS_DROP})
            self.assertIsNone(untrue_count(data, whole))
        return data

    def test_random_observations(self):
        rng = random.Random("compact-observation")
        short = 0
        for case in range(150):
            obs = random_observation(rng)
            limit = rng.choice((1, 20, 150, 199, 200, 230, 300, 600, 1500, 4000, 12000))
            data = self.check(obs, max_chars=limit, max_list=rng.choice((0, 1, 5, 25)),
                              max_entities=rng.choice((1, 5, 80)))
            short += "shortened" in data
            if limit < C.MIN_OBS_CHARS and "room_id" not in data:
                self.assertEqual(list(data), ["..."], case)
        self.assertGreater(short, 40, "most cases must reach the structural path")

    def test_max_entities_holds_when_the_channels_are_shortened(self):
        crowd = {"obj_%08x" % i: {"label": "mug", "pos": [i, 0]} for i in range(60)}
        people = {"adult_%d" % i: {"label": "person " * 9} for i in range(300)}
        for most in (1, 3, 40):
            data = strict(C.compact_observation({"people": people, "visible_entities": crowd}, max_entities=most,
                                                max_chars=9000))
            self.assertIn("shortened", data)
            shown = [h for h in data["visible_entities"] if h != "..."]
            self.assertLessEqual(len(shown), most)
            self.assertEqual(shown, sorted(crowd)[:len(shown)])
            self.assertEqual(data["visible_entities"]["..."], "+{} more".format(60 - len(shown)))

    def test_random_messages(self):
        rng = random.Random("compact-message")
        for case in range(300):
            value = {"field_%d" % i: random_value(rng, 1) for i in range(rng.choice((1, 6, 40)))}
            message = json.dumps(value, sort_keys=True) if rng.random() < 0.7 else random_text(rng)
            limit = rng.choice((0, 10, 60, 200, 600))
            text = C.compact_message(message, limit)
            self.assertLessEqual(len(text), limit)
            whole = re.sub(r"\s+", " ", message).strip()
            if len(whole) <= limit:
                self.assertEqual(text, whole, case)
            elif text.endswith(C.NARROW):
                self.assertIsNone(untrue_count(strict(text[:-len(C.NARROW)]), C._prune(value, drop=False)))

    def test_an_observation_the_old_renderer_showed_whole_is_byte_identical(self):
        rng = random.Random("compact-identity")
        for _ in range(60):
            obs = C._prune(random_observation(rng), drop=False)     # finite numbers: the old text was no JSON otherwise
            obs["visible_entities"] = dict(sorted(obs["visible_entities"].items())[:60])
            old = old_observation(obs, max_chars=10 ** 6)
            self.assertEqual(C.compact_observation(obs, max_chars=10 ** 6, instruction="Fold the towels"), old)

    def test_pathological_input(self):
        nested = "obj_deadbeef"
        for _ in range(5000):
            nested = {"in": [nested]}
        crowd = {"obj_%08x" % i: {"label": "mug", "pos": [i % 50, i // 50]} for i in range(5000)}
        odd = {"obj_1": {"label": "mug", "pos": [1, float("inf")]}, "obj_2": {"label": "pan", "pos": [2, 2]}}
        cases = {"huge text": {"notices": ["word " * 200000]},
                 "one endless word": {"notices": ["x" * 10 ** 6], "room_id": "kitchen_1"},
                 "deep nesting": {"field_1": nested},
                 "crowd": {"visible_entities": crowd},
                 "long key": {"k" * 50000: 1, "room_id": "kitchen_1"},
                 "many keys": {"field_%d" % i: i for i in range(5000)},
                 "not finite": {"nav": {"a": float("nan"), "b": [float("inf"), float("-inf")]},
                                "robot": {"pos": [float("nan"), 0]}, "visible_entities": odd},
                 "nothing": {}, "none": None}
        for name, obs in cases.items():
            for limit in (1, 199, 200, 1000, 12000):
                with self.subTest(name, limit=limit):
                    self.check(obs, max_chars=limit)
        self.assertEqual(strict(C.compact_observation(cases["not finite"]))["nav"], {"a": "nan", "b": ["inf", "-inf"]})
        self.assertIn("4920 farther", C.compact_observation(cases["crowd"]))
        data = strict(C.compact_observation(cases["one endless word"], max_chars=1000))
        self.assertEqual((data["room_id"], data["notices"]), ("kitchen_1", ["...(+1000000 chars)"]))

    def test_below_the_minimum_only_the_count_is_given(self):
        obs = {"field_%d" % i: "words and words " * 9 for i in range(12)}
        for limit in (-5, 0, C.MIN_OBS_CHARS - 1):
            self.assertEqual(C.compact_observation(obs, max_chars=limit), '{"...":"+12 more"}')
        self.assertLessEqual(len(C.compact_observation(obs, max_chars=C.MIN_OBS_CHARS)), C.MIN_OBS_CHARS)

    def test_the_text_does_not_depend_on_the_process(self):
        code = ("import random, sys; sys.path[:0] = ['.', 'tests']; import test_eval_compact as T\n"
                "rng = random.Random(7)\n"
                "for limit in (300, 900, 5000) * 5: print(ascii(T.C.compact_observation(T.random_observation(rng), "
                "max_chars=limit, max_entities=9, instruction='red towels')))")
        seen = {subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=dict(os.environ, PYTHONHASHSEED=str(n)),
                               stdout=subprocess.PIPE, check=True).stdout for n in (1, 2)}
        self.assertEqual(len(seen), 1)


class MessageAndNoteTests(unittest.TestCase):
    PROGRAMS = {"program_%d" % i: {"duration_s": 60 * i, "kind": "normal", "water_l": 50} for i in range(12)}
    WASHER = {"appliance": {"programs": PROGRAMS, "state": "idle"}, "broken": False,
              "contents": ["obj_28afcb7b", "obj_789fede7"], "kind": "appliance", "label": "washing machine",
              "object": "obj_63aa3834", "occupant": "cat_1", "on": False, "open": True,
              "settings": {"soil": "normal", "spin": "high", "temp": 40}, "wetness": "dry"}

    def test_a_long_answer_keeps_its_small_fields(self):
        message = json.dumps(self.WASHER, sort_keys=True)
        self.assertGreater(len(message), 600)
        self.assertNotIn("cat_1", message[:600], "the raw cut hid the cat in the machine")
        text = C.compact_message(message, 600)
        self.assertLessEqual(len(text), 600)
        self.assertTrue(text.endswith(C.NARROW))
        data = strict(text[:-len(C.NARROW)])
        data.pop("appliance")
        self.assertEqual(data, {k: v for k, v in self.WASHER.items() if k != "appliance"})

    def test_a_long_memory_answer_shows_whole_records_and_a_count(self):
        beliefs = {"obj_%08x" % i: {"label": "mug", "on": "obj_%08x" % (900 + i), "room": "kitchen_1",
                                    "seen": "today 18:32", "seen_s": 12.0} for i in range(40)}
        data = strict(C.compact_message(json.dumps(beliefs), 600)[:-len(C.NARROW)])
        shown = [k for k in data if k != "..."]
        self.assertEqual(data["..."], "+{} more".format(40 - len(shown)))
        self.assertGreater(len(shown), 2)
        self.assertTrue(all(data[k]["label"] == "mug" and data[k]["room"] == "kitchen_1" for k in shown))

    def test_a_list_under_the_name_of_the_entities_is_a_list(self):
        message = json.dumps({"visible_entities": ["obj_%08x" % i for i in range(100)], "room": "kitchen_1"})
        data = strict(C.compact_message(message, 600)[:-len(C.NARROW)])
        self.assertEqual((data["room"], data["visible_entities"][0]), ("kitchen_1", "obj_00000000"))
        self.assertEqual(data["visible_entities"][-1], "...(+{} more)".format(101 - len(data["visible_entities"])))

    def test_numbers_in_an_answer_keep_their_digits(self):
        answer = {"co_fraction": 0.0004, "ph": 7.12345, "seen": ["obj_%08x" % i for i in range(100)]}
        data = strict(C.compact_message(json.dumps(answer), 300)[:-len(C.NARROW)])
        self.assertEqual((data["co_fraction"], data["ph"]), (0.0004, 7.12345))

    def test_an_answer_that_only_loses_its_spaces_carries_no_remark(self):
        answer = {"field_%d" % i: i for i in range(40)}
        self.assertGreater(len(json.dumps(answer)), 600)
        self.assertEqual(C.compact_message(json.dumps(answer), 600), C.dumps(answer))

    def test_a_note_without_spaces_keeps_its_beginning(self):
        handles = ["obj_%08x" % i for i in range(200)]
        text = C.cut_text(",".join(handles), 1500)
        self.assertGreater(len(text), 1400)
        self.assertLessEqual(tokens(MARKER.sub("", text)), set(handles))
        # "check the cups in the kitchen," in Chinese, which has no spaces
        text = C.cut_text("\u68c0\u67e5\u53a8\u623f\u91cc\u7684\u676f\u5b50\uff0c" * 300, 1500)
        self.assertGreater(len(text), 1400)
        self.assertEqual(C.cut_text("paid 1,234,567 euros", 19), "paid...(+16 chars)")
        self.assertEqual(C.cut_text("answer q:which:drawer now", 24), "answer...(+19 chars)")

    def test_plain_text_is_cut_between_words(self):
        self.assertEqual(C.compact_message("Walked  to\n[5, 7]", 600), "Walked to [5, 7]")
        text = C.compact_message("next to obj_1a2b3c4d and obj_5e6f7a8b on the shelf", 45)
        self.assertEqual(text, "next to obj_1a2b3c4d and...(+26 chars)")
        self.assertEqual(C.compact_message(None, 600), "")

    def test_the_viewer_and_the_exporter_cut_between_words_too(self):
        handles = ["obj_%08x" % i for i in range(40)]
        for limit in range(10, 80):
            shown = viewer._short({"contents": handles}, limit)
            self.assertLessEqual(len(shown), limit)
            self.assertLessEqual(tokens(shown), set(handles) | {"contents"})
            reason = dataset._short("refused: " + ", ".join(handles), limit)
            self.assertLessEqual(tokens(MARKER.sub("", reason)), set(handles) | {"refused"})

    def test_a_long_note_is_cut_between_words(self):
        note = "check obj_1a2b3c4d " * 100
        agent = L.MockLLMAgent(responses=[{"action": "look", "note": note}], max_note_chars=200)
        agent.reset("x", {}, [])
        agent.act({}, None)
        self.assertLessEqual(len(agent.memory), 200)
        self.assertEqual(tokens(MARKER.sub("", agent.memory)), {"check", "obj_1a2b3c4d"})


if __name__ == "__main__":
    unittest.main()
