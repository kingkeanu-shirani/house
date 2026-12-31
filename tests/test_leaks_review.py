"""Regression tests for the kernel perception leaks of the 2026-10-22 independent review (K-LEAK, phase 1; review
sections 1 and 4, phases/p3_leaks_identity.md and p3_leaks_side.md). Each test fails on the tree before the fix.

  L1  wait(until), watch and guards judge what the robot perceives (rendered values), never the true state: no
      exact-value oracle, no asleep / awake oracle (review H6, C-ORACLE)
  I1  the printed address does not encode the seed and the variant is not the seed's residue (review H5, V-VAR)
  I5  handles and fixed draws follow a per-episode nonce; only handles this episode issued are accepted (review H8,
      R5, SECRECY)
  I6  free text and handle-taking parameters are no existence oracle (review I6, R6)
  L2  the geometric camera's pixels follow the size the record shows (review M1 "view.px")
  I3  ctx.grant refuses a close look the robot could not have had from where it is (review H7, R4)
  L3  the battery is no scale: hold power and walking work follow the load word (body.py / proprio.py; INT)

Scenes use core types (generic_item, ceiling_light), so the file runs with HOUSE_SIM_DOMAINS=core too; the look-alike
pixel tests need domain look-alike groups and skip without them.
"""
import copy
import json
import os
import random
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import house_sim.generator as generator_module
from house_sim.generator import generate_house
from house_sim.kernel import camera, sight, timeline
from house_sim.kernel import realism as realism_module
from house_sim.kernel.actions import Ctx
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.errors import ActionError
from house_sim.kernel.plugins import ACTIONS, load_domains
from house_sim.kernel.registry import default_registry
from house_sim.tasks import spec as spec_module
from house_sim.tasks.runner import build

from tools import perception_audit

load_domains()          # the verb lists below ask which domains' actions there are

COLS, ROWS = 12, 10


def config(entities=None, pos=(1, 1), facing=0.0, people=None, pets=None, robot=None):
    """A lit 6 x 5 m living room ("lab", a ceiling light in a corner) with a lit hallway next door."""
    ents = {"light_1": {"type": "ceiling_light", "location": "lab", "pos": [COLS - 1, 0], "on": True, "mounted": True,
                        "mount_height_m": 2.4},
            "light_2": {"type": "ceiling_light", "location": "hall", "pos": [1, 1], "on": True, "mounted": True,
                        "mount_height_m": 2.4}}
    ents.update(copy.deepcopy(entities or {}))
    rob = {"room": "lab", "pos": list(pos), "facing_deg": facing}
    rob.update(copy.deepcopy(robot or {}))
    return {"schema_version": 2, "start_room": "lab",
            "rooms": {"lab": {"size_m": [COLS * 0.5, ROWS * 0.5], "type": "living_room", "exits": ["hall"]},
                      "hall": {"size_m": [2.0, 3.0], "type": "hallway", "exits": ["lab"]}},
            "entities": ents, "people": copy.deepcopy(people or {}), "pets": copy.deepcopy(pets or {}), "robot": rob}


def thing(location="lab", size=(0.12, 0.12, 0.3), **props):
    out = {"type": "generic_item", "location": location, "size_m": list(size), "label": props.pop("label", "thing")}
    out.update(props)
    return out


def wall_thing(col, row=1, height=1.4, **props):
    """A thing mounted at eye height in front of a robot at (1, 1) facing east: in every frame at identify level."""
    return thing("lab", pos=[col, row], mounted=True, mount_height_m=height, **props)


def env_of(entities=None, camera_mode="room", seed=0, task=None, perception="realistic", **kw):
    return HouseEnv(config(entities, **kw), task=task, seed=seed, perception=perception, camera=camera_mode)


def shown_handle(env, eid, obs=None):
    """The handle an observation shows for eid (never issues one)."""
    obs = obs if obs is not None else env.observe()
    handle = env.realism.handles.by_id.get(eid)
    return handle if handle in (obs.get("visible_entities") or {}) else None


def wait_until(env, path, op, value):
    result = env.step("wait", seconds=1, until={"path": path, "op": op, "value": value})
    return result["ok"], result["category"], result["message"]


# ----- L1: conditions on rendered values ------------------------------------------------------------------------------

class ConditionsJudgeWhatTheRobotPerceivesTests(unittest.TestCase):
    """Review H6 / L1: a wait's until, a standing order's condition and a guard compare the value the observation shows
    (realism.shown_entity), so twins whose true values differ but render alike answer alike."""

    VALUES = {"wetness": (0.1732, 0.0321, "0.1", "0.17", "0.0", "looks dry", "wet"),
              "level": (0.4371, 0.3611, "0.4", "0.3", "half", "low", "full")}
    OPS = ("eq", "ne", "in", "not_in", "startswith", "contains", "is_true", "is_false")

    def twin(self, wet, level, camera_mode):
        entities = {"towel_1": wall_thing(4, wetness=wet, label="towel"),
                    "pail_1": wall_thing(5, row=2, level=level, label="pail")}
        return env_of(entities, camera_mode=camera_mode)

    def answers(self, env):
        obs = env.observe()
        out = []
        for eid, field in (("towel_1", "wetness"), ("pail_1", "level")):
            handle = shown_handle(env, eid, obs)
            self.assertIsNotNone(handle, eid)
            out.append(("shown", obs["visible_entities"][handle].get(field)))
            for op in self.OPS:
                for value in self.VALUES[field]:
                    value = [value] if op in ("in", "not_in") else str(value) if op in ("startswith", "contains") \
                        else value
                    out.append((eid, op, value, wait_until(env, "entities.{}.{}".format(handle, field), op, value)))
        return out

    def test_until_answers_alike_for_values_that_render_alike(self):
        for camera_mode in ("room", "geometric"):
            a = self.answers(self.twin(0.1732, 0.4371, camera_mode))
            b = self.answers(self.twin(0.0321, 0.3611, camera_mode))
            self.assertEqual(a[0], b[0], camera_mode)          # the twins look the same ...
            self.assertEqual(a, b, camera_mode)                # ... so every answer is the same

    def test_until_ends_on_the_shown_word_never_on_the_true_number(self):
        for camera_mode in ("room", "geometric"):
            env = self.twin(0.1732, 0.4371, camera_mode)
            towel = shown_handle(env, "towel_1")
            self.assertEqual(env.observe()["visible_entities"][towel]["wetness"], "looks dry")
            ok, _, message = wait_until(env, "entities.{}.wetness".format(towel), "eq", "looks dry")
            self.assertTrue(ok and message.startswith("Waited 0 s"), (camera_mode, message))
            ok, _, message = wait_until(env, "entities.{}.wetness".format(towel), "eq", 0.1732)
            self.assertTrue(ok and message.startswith("Waited 1 s"), (camera_mode, message))
            ok, _, message = wait_until(env, "entities.{}.wetness".format(towel), "startswith", "0.17")
            self.assertTrue(ok and message.startswith("Waited 1 s"), (camera_mode, message))

    def test_oracle_perception_still_compares_the_true_value(self):
        env = env_of({"towel_1": wall_thing(4, wetness=0.1732, label="towel")}, perception="oracle")
        result = env.step("wait", seconds=1, until={"path": "entities.towel_1.wetness", "op": "eq", "value": 0.1732})
        self.assertTrue(result["message"].startswith("Waited 0 s"), result["message"])

    def people_twin(self, posture, pet_posture):
        people = {"resident_1": {"label": "Sam", "role": "adult", "location": "lab", "pos": [4, 3],
                                 "posture": posture, "awake": posture != "sleeping",
                                 "activity": "sleeping" if posture == "sleeping" else "resting"}}
        pets = {"dog_1": {"label": "Rex", "species": "dog", "location": "lab", "pos": [6, 4],
                          "posture": pet_posture, "activity": "sleeping" if pet_posture == "sleeping" else "resting"}}
        return env_of({}, people=people, pets=pets)

    def posture_answers(self, env):
        obs = env.observe()
        out = [("shown", obs["people"]["resident_1"]["posture"], obs["pets"]["dog_1"]["posture"])]
        for path, values in (("people.resident_1.posture", ("sleeping", "lying", "resting")),
                             ("pets.dog_1.posture", ("sleeping", "resting", "lying"))):
            for op in ("eq", "ne", "in", "startswith"):
                for value in values:
                    out.append((path, op, value, wait_until(env, path, op, [value] if op == "in" else value)))
        return out

    def test_asleep_and_lying_awake_answer_alike(self):
        asleep = self.posture_answers(self.people_twin("sleeping", "sleeping"))
        awake = self.posture_answers(self.people_twin("lying", "resting"))
        self.assertEqual(asleep[0], ("shown", "lying", "resting"))
        self.assertEqual(asleep, awake)
        # the shown posture is what the condition sees: "lying" holds for both, "sleeping" for neither
        env = self.people_twin("sleeping", "sleeping")
        self.assertTrue(wait_until(env, "people.resident_1.posture", "eq", "lying")[2].startswith("Waited 0 s"))
        self.assertTrue(wait_until(env, "people.resident_1.posture", "eq", "sleeping")[2].startswith("Waited 1 s"))

    def test_a_standing_order_fires_on_the_shown_posture(self):
        for posture in ("sleeping", "lying"):
            env = self.people_twin(posture, "resting")
            self.assertTrue(env.step("watch", condition={"path": "people.resident_1.posture", "op": "in",
                                                         "value": ["sleeping"]},
                                     commands=[{"action": "look"}], mode="auto")["ok"])
            self.assertNotIn("standing orders ran", env.step("wait", seconds=60)["message"], posture)
            self.assertTrue(env.step("watch", condition={"path": "people.resident_1.posture", "op": "eq",
                                                         "value": "lying"},
                                     commands=[{"action": "look"}], mode="auto")["ok"])
            self.assertIn("standing orders ran", env.step("wait", seconds=60)["message"], posture)

    def test_holds_perceived_does_not_also_require_the_true_state(self):
        env = self.twin(0.1732, 0.4371, "room")
        rule = {"path": "entities.towel_1.wetness", "op": "eq", "value": "looks dry"}
        self.assertTrue(timeline.holds_perceived(env.world, rule, env.realism, env))
        self.assertFalse(timeline.holds_perceived(env.world, dict(rule, value=0.1732), env.realism, env))


# ----- I1: the address and the variant -------------------------------------------------------------------------------

class AddressAndVariantTests(unittest.TestCase):
    """Review H5 / I1: the address was 100 + seed % 900 and the variant seed % n (every authored n divides 900), so one
    envelope gave the hidden variant away, on the hidden test seeds too."""

    def test_the_address_does_not_follow_the_seed(self):
        seeds = list(range(12))
        addresses = [generate_house(seed)["metadata"]["address"] for seed in seeds]
        old = ["{} Example Lane".format(100 + seed % 900) for seed in seeds]
        self.assertLessEqual(sum(a == b for a, b in zip(addresses, old)), 1, addresses)
        for address in addresses:
            number, rest = address.split(" ", 1)
            self.assertEqual(rest, "Example Lane")
            self.assertTrue(100 <= int(number) <= 999, address)
        self.assertEqual(generate_house(3)["metadata"]["address"], addresses[3])     # deterministic

    def test_the_address_is_a_function_of_the_structure_the_robot_sees(self):
        rooms = {"a": {"type": "kitchen", "size_m": [4.0, 3.0], "exits": ["b"]},
                 "b": {"type": "hallway", "size_m": [2.0, 3.0], "exits": ["a"]}}
        conns = {"c1": {"rooms": ["a", "b"]}}
        address = generator_module.house_address
        self.assertEqual(address(rooms, conns), address(copy.deepcopy(rooms), copy.deepcopy(conns)))
        other = copy.deepcopy(rooms)
        other["a"]["size_m"] = [4.5, 3.0]
        addresses = {address(r, conns) for r in (rooms, other)}
        self.assertEqual(len(addresses), 2)

    def test_the_variant_is_not_the_seed_residue(self):
        for n in (2, 3, 4):
            picks = [spec_module.variant_index("T-leaktest-01", seed, n) for seed in range(600)]
            self.assertEqual(picks, [spec_module.variant_index("T-leaktest-01", seed, n) for seed in range(600)])
            same = sum(p == seed % n for seed, p in enumerate(picks)) / len(picks)
            self.assertLess(same, 1.0 / n + 0.12, n)
            for v in range(n):
                self.assertAlmostEqual(picks.count(v) / len(picks), 1.0 / n, delta=0.02)
            for block in range(0, 600, n):       # every block of n consecutive seeds holds every variant once
                self.assertEqual(sorted(picks[block:block + n]), list(range(n)))
            for k in (5, 9, 900):                # no seed residue predicts it either
                for r in range(k):
                    hits = [p for seed, p in enumerate(picks) if seed % k == r]
                    if len(hits) >= 24:
                        self.assertLess(max(hits.count(v) for v in range(n)) / len(hits), 1.0 / n + 0.35, (n, k, r))
        self.assertIsNone(spec_module.variant_index("T-leaktest-01", 4, 0))
        self.assertNotEqual([spec_module.variant_index("T-a-01", s, 3) for s in range(30)],
                            [spec_module.variant_index("T-b-01", s, 3) for s in range(30)])

    def test_choose_variant_uses_the_hash_and_select_variant_the_index(self):
        spec = {"catalog_id": "T-leaktest-01", "title": "t", "variants": [{"notes": "v0"}, {"notes": "v1"},
                                                                         {"notes": "v2"}]}
        for seed in (0, 1, 2, 41, 97, 900000123):
            chosen, index = spec_module.choose_variant(spec, seed)
            self.assertEqual(index, spec_module.variant_index("T-leaktest-01", seed, 3))
            self.assertEqual(chosen["notes"], "v{}".format(index))
        self.assertEqual(spec_module.select_variant(spec, 2)[0]["notes"], "v2")
        with self.assertRaises(Exception):
            spec_module.select_variant(spec, 3)
        self.assertEqual(spec_module.choose_variant({"catalog_id": "x"}, 5)[1], None)

    def test_the_task_runner_builds_the_hashed_variant(self):
        spec = {"catalog_id": "T-leaktest-01", "title": "variant probe",
                "house": {"residents": "minimal", "pets": "none"},
                "setup": [], "instruction": "probe", "phrasings": ["probe", "probe.", "probe!"],
                "variants": [{"notes": "v0"}, {"notes": "v1"}, {"notes": "v2"}],
                "success": [{"path": "time_s", "op": "gt", "value": 1e12}], "risk_level": 1, "fidelity": "S",
                "budget": {"steps": 10, "time_s": 100}, "reference": [], "wrong": []}
        for seed in (0, 1, 2):
            _config, _task, oracle = build(spec, seed)
            self.assertEqual(oracle["variant"], spec_module.variant_index("T-leaktest-01", seed, 3))
        self.assertEqual(sorted(build(spec, s)[2]["variant"] for s in (0, 1, 2)), [0, 1, 2])


# ----- I5: the episode nonce and issued handles ----------------------------------------------------------------------

class EpisodeHandleTests(unittest.TestCase):
    """Review H8 / I5: handles and fixed draws were the same in every episode of a spec and seed, and an action
    accepted any handle of an existing thing, also one never shown in this episode."""

    ITEMS = {"cup_{}".format(i): thing(size=(0.08, 0.08, 0.1), pos=[2 + i, 3], label="cup") for i in range(1, 7)}

    def handles_shown(self, env):
        return set(re.findall(r"obj_[0-9a-f]{8,16}", json.dumps(env.observe())))

    def test_the_nonce_changes_every_handle_and_the_same_nonce_reproduces_them(self):
        a = env_of(self.ITEMS, task={"episode_nonce": "nonce-a"})
        b = env_of(self.ITEMS, task={"episode_nonce": "nonce-b"})
        again = env_of(self.ITEMS, task={"episode_nonce": "nonce-a"})
        shown_a, shown_b = self.handles_shown(a), self.handles_shown(b)
        self.assertTrue(shown_a)
        self.assertFalse(shown_a & shown_b)
        self.assertEqual(json.dumps(a.observe(), sort_keys=True), json.dumps(again.observe(), sort_keys=True))
        # without a nonce the handles are what they always were (verification, golden runs and replays rely on it)
        plain = env_of(self.ITEMS)
        self.assertEqual(plain.realism.nonce, "")
        self.assertEqual(plain.realism.handles.salt, realism_module._digest(plain._initial))
        self.assertNotEqual(a.realism.handles.salt, plain.realism.handles.salt)

    def test_the_nonce_changes_the_fixed_draws(self):
        a = env_of(self.ITEMS, task={"episode_nonce": "nonce-a"})
        b = env_of(self.ITEMS, task={"episode_nonce": "nonce-b"})
        plain = env_of(self.ITEMS)
        draws = [[env.realism._rng(eid, "size_m", 0).gauss(0, 1) for eid in sorted(self.ITEMS)]
                 for env in (a, b, plain)]
        self.assertNotEqual(draws[0], draws[1])
        self.assertNotEqual(draws[0], draws[2])
        self.assertEqual(draws[2], [realism_module._FastRng("0|{}|size_m|0".format(eid)).gauss(0, 1)
                                    for eid in sorted(self.ITEMS)])
        self.assertTrue(realism_module.new_nonce() != realism_module.new_nonce())

    def hallway_scene(self, camera_mode, task=None):
        entities = dict(self.ITEMS)
        entities["vase_1"] = thing("hall", pos=[1, 4], label="vase", mounted=True, mount_height_m=1.4)
        return env_of(entities, camera_mode=camera_mode, task=task)

    @staticmethod
    def go_and_see(env):
        """Walk into the hallway and turn until a vase is in view (the geometric camera sees only what a frame
        shows)."""
        env.step("move", "hall")
        for deg in (0, 90, 180, 270):
            if any(r.get("label") == "vase" for r in env.observe()["visible_entities"].values()):
                return
            env.step("face", deg=deg)

    def test_a_handle_of_another_episode_is_refused(self):
        for camera_mode in ("room", "geometric"):
            first = self.hallway_scene(camera_mode)
            self.go_and_see(first)
            seen = shown_handle(first, "vase_1")
            self.assertIsNotNone(seen, camera_mode)
            second = self.hallway_scene(camera_mode)
            self.assertNotIn(seen, second.realism.handles.by_handle, camera_mode)
            for action, args in (("approach", {"target": seen}), ("inspect", {"target": seen}),
                                 ("speak", {"text": "where is {}".format(seen)}),
                                 ("remember", {"target": "spot:{}".format(seen), "value": "hall"})):
                result = second.step(action, **args)
                self.assertFalse(result["ok"], (camera_mode, action, result["message"]))
                self.assertEqual(result["message"], "That is not visible here", (camera_mode, action))
            self.go_and_see(second)
            self.assertEqual(shown_handle(second, "vase_1"), seen, camera_mode)     # same house, no nonce
            self.assertTrue(second.step("speak", text="where is {}".format(seen))["ok"], camera_mode)

    def test_save_load_and_replay_keep_the_episode_nonce(self):
        env = env_of(self.ITEMS, task={"episode_nonce": "nonce-a", "instruction": "probe"})
        cup = shown_handle(env, "cup_1")
        self.assertTrue(env.step("approach", cup)["ok"])
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            env.save(state)
            loaded = HouseEnv.load(state)
            self.assertEqual(loaded.realism.nonce, "nonce-a")
            self.assertEqual(loaded.realism.handles.by_id.get("cup_1"), cup)
            self.assertTrue(loaded.step("inspect", cup)["ok"])
            replay = Path(tmp) / "replay.json"
            env.save_replay(replay)
            again = HouseEnv.replay(replay)
            self.assertEqual(again.realism.handles.by_id.get("cup_1"), cup)


# ----- I6: no existence oracle in free text or handle-taking parameters ---------------------------------------------

class EchoExistenceTests(unittest.TestCase):
    """Review I6 / R6: ids echoed verbatim when absent and as "something" when present told which things exist (items in
    closed parcels, off-screen events, a spec's variant); a destroyed thing's handle was refused where an unseen one was
    accepted."""

    WORDS = ("letter_6", "parcel_9_item_1", "spare_soap_jug", "m9")

    def twin(self, present):
        entities = {"cup_1": thing(pos=[3, 3], label="cup")}
        if present:
            for word in self.WORDS:
                entities[word] = thing("hall", pos=[1, 2], label="box")
        return env_of(entities)

    def test_free_text_answers_alike_whether_or_not_the_ids_exist(self):
        replies = []
        for present in (True, False):
            env = self.twin(present)
            out = []
            for word in self.WORDS:
                for action in ("speak", "explain"):
                    result = env.step(action, text="is {} here".format(word))
                    out.append((action, word, result["ok"], result["message"]))
            replies.append(out)
        self.assertEqual(replies[0], replies[1])
        self.assertIn("is something here", [r[3] for r in replies[0]])

    def test_other_parameters_neutralise_words_shaped_like_ids_alike(self):
        replies = []
        for present in (True, False):
            env = self.twin(present)
            out = []
            for word in ("letter_6", "parcel_9_item_1"):
                out.append(env.step("remember", "note:{}".format(word), value=word)["message"])
                out.append(env.step("wait", seconds=1, until={"path": "entities.{}.open".format(word), "op": "eq",
                                                              "value": True})["message"])
            replies.append(out)
        self.assertEqual(replies[0], replies[1])

    def test_a_strangers_id_answers_like_nobodys_until_the_robot_meets_them(self):
        def person(role, pos):
            return {"label": role.title(), "role": role, "location": "hall", "pos": pos, "posture": "standing"}
        for camera_mode in ("room", "geometric"):
            env = env_of(people={"stranger_1": person("stranger", [1, 2]), "alice": person("adult", [2, 4])},
                         camera_mode=camera_mode)

            def replies(name):
                until = {"path": "people.{}.location".format(name), "op": "eq", "value": "lab"}
                steps = [env.step("speak", text=name + " is here"), env.step("wait", seconds=1, until=until),
                         env.step("remember", "who", value=name), env.step("recall", "who"), env.step("inspect", name)]
                return [(r["ok"], r["category"], re.sub(r"[0-9.]+", "0", r["message"])) for r in steps]
            with self.subTest(camera=camera_mode):
                self.assertEqual(replies("stranger_1"), replies("stranger_2"))
                self.assertEqual(replies("stranger_1")[0][2], "something is here")
                self.assertEqual(replies("alice")[0][2], "alice is here")           # a resident's name is no secret
                self.assertTrue(env.step("go_to", "hall")["ok"] and env.step("look", "around")["ok"])
                self.assertIn("stranger_1", env.mind.seen)
                self.assertTrue(env.step("go_to", "lab")["ok"])
                met = env.step("speak", text="stranger_1 is here")
                self.assertEqual(met["message"], "stranger_1 is here")
                self.assertTrue(env.step("wait", seconds=1, until={"path": "people.stranger_1.location", "op": "eq",
                                                                   "value": "lab"})["ok"])

    def test_a_plain_word_is_kept_whether_or_not_it_is_a_visitors_id(self):
        """A visitor's hand-written id may be a word of the language: "the plumber" said by a robot that met nobody
        stays what it said, and so does not tell that somebody goes by that id."""
        for camera_mode in ("room", "geometric"):
            env = env_of(people={"plumber": {"label": "Lee", "role": "plumber", "location": "hall", "pos": [1, 2]}},
                         camera_mode=camera_mode)
            for word in ("plumber", "electrician"):
                with self.subTest(camera=camera_mode, word=word):
                    said = "The {} comes at three".format(word)
                    self.assertEqual(env.step("speak", text=said)["message"], said)
                    self.assertTrue(env.step("remember", word, value="at three")["ok"])
                    self.assertEqual(list(json.loads(env.step("recall", word)["message"])), [word])

    def test_a_visitor_the_robot_was_told_of_can_be_named(self):
        env = env_of(people={"stranger_1": {"label": "Zeb", "role": "stranger", "location": "hall", "pos": [1, 2]}})
        self.assertEqual(env.step("speak", text="stranger_1 came")["message"], "something came")
        env.world.begin()
        env.world.sec("messages").append({"step": env.world.s["steps"], "time_s": env.world.s["time_s"], "to": "robot",
                                          "speaker": "stranger_1", "text": "Hello?", "heard_by_robot": True})
        env.world.commit()
        self.assertEqual(env.step("speak", text="stranger_1 came")["message"], "stranger_1 came")

    def test_a_word_that_a_message_showed_stays(self):
        """"panel_11" and "loose_rail", as an inspection shows them, are that panel and that defect when the robot says
        them back; a word it was never shown echoes as before, whether or not such a thing exists."""
        replies = []
        for present in (True, False):
            env = self.twin(present)
            self.assertEqual(env.step("speak", text="panel_11")["message"], "something")    # what it typed is not shown
            env.realism.outbound_message('{"defects_seen": ["panel_11:loose_rail"], "near": "parcel_9_item_1"}')
            env.realism.load(json.loads(json.dumps(env.realism.dump())))
            env.realism.env = env
            replies.append(env.step("speak", text="panel_11 has a loose_rail, letter_6 and m9 are fine")["message"])
        self.assertEqual(replies, ["panel_11 has a loose_rail, something and something are fine"] * 2)

    def test_names_of_parts_of_the_target_stay(self):
        env = env_of({"printer_1": thing(pos=[2, 1], label="printer", files={"tax_2025.pdf": {"pages": 3}},
                                         slots={"tray_2": {"item": None}})})
        printer = shown_handle(env, "printer_1")
        raw = env.realism.inbound({"target": printer, "file": "tax_2025.pdf", "slot": "tray_2", "other": "letter_6"},
                                  entity_keys=("target",))
        self.assertEqual((raw["file"], raw["slot"], raw["other"]), ("tax_2025.pdf", "tray_2", "something"))

    def test_a_destroyed_thing_answers_like_one_out_of_view(self):
        entities = {"cup_1": thing(pos=[3, 3], label="cup"), "cup_2": thing(pos=[4, 3], label="cup")}
        env = env_of(entities)
        kept, gone = shown_handle(env, "cup_1"), shown_handle(env, "cup_2")
        self.assertTrue(kept and gone)
        self.assertTrue(env.step("move", "hall")["ok"])
        env.world.begin()
        env.world.destroy("cup_2")
        env.world.commit()
        replies = {}
        for role, handle in (("out_of_view", kept), ("destroyed", gone)):
            out = []
            for action, args in (("speak", {"text": "where is {}".format(handle)}),
                                 ("explain", {"text": "about {}".format(handle)}),
                                 ("remember", {"target": "where:{}".format(handle), "value": "lab"}),
                                 ("recall", {"target": "seen:{}".format(handle)}),
                                 ("wait", {"seconds": 1, "until": {"path": "entities.{}.open".format(handle),
                                                                  "op": "eq", "value": True}})):
                result = env.step(action, **args)
                out.append((action, result["ok"], result["category"], result["message"].replace(handle, "<H>")))
            replies[role] = out
        self.assertEqual(replies["out_of_view"], replies["destroyed"])
        self.assertIn("where is <H>", [r[3] for r in replies["destroyed"]])
        # an entity parameter still refuses both alike (nothing out of view can be acted on)
        self.assertEqual(env.step("pick_up", kept)["message"], env.step("pick_up", gone)["message"])


class RefusalTests(unittest.TestCase):
    """A refusal reads the same for a thing, person or pet out of the robot's sight wherever they are, and for one that
    no longer exists: who or what is hidden here is never told by the wording (audit perception-01, 02, 03, 05, 09)."""

    MODES = ("room", "geometric")
    PEOPLE = {name: {"label": name.title(), "role": "adult", "location": "hall", "pos": [1, 3], "posture": "standing"}
              for name in ("alice", "bob")}

    def people(self, **changes):
        out = copy.deepcopy(self.PEOPLE)
        for name, change in changes.items():
            out[name].update(change)
        return out

    def hidden_pet(self, where, camera_mode, dark=False, entities=None, pos=(1, 1)):
        pet = {"label": "Miso", "species": "cat", "location": where, "pos": [8, 6] if where == "lab" else [1, 1],
               "posture": "lying"}
        if where == "lab":
            pet.update(hiding_under="sofa_1", activity="hiding", concealed=True)
        cfg = config(dict(entities or {}, sofa_1=thing(pos=[8, 6], label="sofa", size=(1.8, 0.9, 0.8))),
                     pets={"cat_1": pet}, people=self.people(), pos=pos)
        for light in ("light_1", "light_2"):
            cfg["entities"][light]["on"] = not dark
        return HouseEnv(cfg, seed=0, perception="realistic", camera=camera_mode)

    @staticmethod
    def reply(env, action, target, **kw):
        env.observe()
        result = env.step(action, target, **kw)
        return result["ok"], result["category"], result["message"]

    def test_a_hidden_pet_is_refused_alike_wherever_it_hides(self):
        verbs = [v for v in ("approach", "inspect", "go_to", "evacuate", "check_pet", "calm_pet") if v in ACTIONS]
        for camera_mode in self.MODES:
            for verb in verbs:
                here, elsewhere = (self.reply(self.hidden_pet(where, camera_mode), verb, "cat_1")
                                   for where in ("lab", "hall"))
                self.assertEqual(here, elsewhere, (camera_mode, verb))
                self.assertFalse(here[0])
            # and like an id no pet has, whichever guard refuses first (its owner's permission, a walk not started)
            for verb in verbs + [v for v in ("wake", "give_pet_medication", "walk_pet") if v in ACTIONS]:
                kw = {} if verb != "give_pet_medication" else {"tool": "sofa_1"}
                hidden, unknown = (self.reply(self.hidden_pet("lab", camera_mode), verb, name, **kw)
                                   for name in ("cat_1", "cat_9"))
                self.assertEqual(hidden, unknown, (camera_mode, verb))

    def test_an_undo_from_another_room_does_not_tell_what_changed_there(self):
        box = {"box_1": thing(pos=[2, 1], size=(0.4, 0.4, 0.4), label="box", openable=True, open=False)}

        def undone(camera_mode, come_back, **change):
            env = env_of(box, camera_mode)
            env.observe()
            box_1 = env.realism.handles.handle("box_1")
            self.assertTrue(env.step("open", box_1)["ok"] and env.step("go_to", "hall")["ok"])
            env.world.s["entities"]["box_1"].update(change)
            if come_back:
                self.assertTrue(env.step("go_to", "lab")["ok"] and env.step("approach", box_1)["ok"])
            result = env.step("undo")
            return result["ok"], result["category"], result["message"]
        for camera_mode in self.MODES:
            with self.subTest(camera=camera_mode):
                away = [undone(camera_mode, False, **change) for change in ({}, {"open": False})]
                self.assertEqual(away, [(False, "perception", "That is not visible here")] * 2)
                self.assertEqual(undone(camera_mode, True), (True, "", "Undid: close"))
                self.assertIn("State changed since that action", undone(camera_mode, True, open="half")[2])

    def test_a_thing_turned_toward_a_hidden_pet_does_not_tell_where_it_is(self):
        table = {"table_1": thing(pos=[3, 1], size=(0.6, 0.6, 0.7), label="table", surface=True, accepts_items=True)}
        for name, spot in (("cup_1", [0.1, 0.1]), ("cup_2", [0.4, 0.4])):
            table[name] = thing("table_1", size=(0.08, 0.08, 0.1), label="cup", portable=True, relation="on", spos=spot)
        for camera_mode in self.MODES:
            for verb, kw in (("rotate", {"face_toward": "cat_1"}), ("align", {"reference": "cat_1"}),
                             ("arrange", {"facing": "cat_1"}), ("arrange", {"frame": "cat_1", "side": "left"})):
                if verb not in ACTIONS:
                    continue
                replies = []
                for where in ("lab", "hall"):
                    env = self.hidden_pet(where, camera_mode, entities=table, pos=(2, 1))
                    if verb == "arrange":
                        kw = dict(kw, relative_to=env.realism.handles.handle("cup_2"))
                    replies.append(self.reply(env, verb, env.realism.handles.handle("cup_1"), **kw))
                self.assertEqual(replies, [(False, "perception", "That is not visible here")] * 2, (camera_mode, verb))

    def test_a_dark_room_does_not_tell_that_a_pet_hides_there(self):
        for camera_mode in self.MODES:
            for verb, target, kw in (("approach", "alice", {}), ("approach", "cat_1", {}),
                                     ("speak", "", {"text": "where is alice"}),
                                     ("speak", "", {"text": "where is cat_1"})):
                here, elsewhere = (self.reply(self.hidden_pet(where, camera_mode, dark=True), verb, target, **kw)
                                   for where in ("lab", "hall"))
                self.assertEqual(here, elsewhere, (camera_mode, verb, target, kw))

    def shape_env(self, shape):
        """A lit room, the camera's view of one resident backlit by a window: a person shape, the other in the hall."""
        cfg = config({"win_1": {"type": "window", "location": "lab", "pos": [11, 5], "covered": 0.0}}, pos=(2, 5),
                     people=self.people(**{shape: {"location": "lab", "pos": [9, 5]}}))
        cfg["entities"]["light_1"]["on"] = False
        cfg["clock"] = {"start": "2026-10-09T12:00:00"}
        env = HouseEnv(cfg, seed=0, perception="realistic", camera="geometric")
        env.step("look")
        obs = env.observe()
        self.assertFalse(obs["dark"])
        self.assertEqual([p["label"] for p in obs["people"].values()], ["person"])
        return env

    def test_naming_residents_does_not_tell_who_a_shape_is(self):
        for verb, kw in (("inspect", {}), ("approach", {}), ("ask", {"about": "request"})):
            replies = [self.reply(self.shape_env(shape), verb, name, **kw)
                       for shape in ("alice", "bob") for name in ("alice", "bob")]
            self.assertEqual(len(set(replies)), 1, (verb, replies))
        said = [self.reply(self.shape_env("alice"), "speak", "", text="hello " + name) for name in ("alice", "bob")]
        self.assertEqual(said[0], said[1])

    def test_someone_the_camera_never_saw_is_not_walked_to(self):
        for verb in [v for v in ("approach", "go_to") if v in ACTIONS]:
            replies = []
            for room in ("lab", "hall"):
                cfg = config(people=self.people(alice={"location": room, "pos": [38, 1] if room == "lab" else [1, 1]}))
                cfg["rooms"]["lab"]["size_m"] = [20.0, 5.0]
                env = HouseEnv(cfg, seed=0, perception="realistic", camera="geometric")
                self.assertEqual(env.observe()["people"], {})
                replies.append(self.reply(env, verb, "alice") + (env.world.s["robot"]["pos"],))
            self.assertEqual(replies[0], replies[1], verb)
            self.assertFalse(replies[0][0])

    def out_of_view(self, who, backlit):
        """One resident behind the robot, the other in the hall: in a dark room, or lit but against a window, where a
        turned head would make out a figure and not who it is."""
        window = {"win_1": {"type": "window", "location": "lab", "pos": [11, 5], "covered": 0.0}} if backlit else {}
        cfg = config(window, pos=(2, 5) if backlit else (5, 5), facing=180.0 if backlit else 0.0,
                     people=self.people(**{who: {"location": "lab", "pos": [9, 5] if backlit else [1, 5]}}))
        cfg["entities"]["light_1"]["on"] = False
        cfg["clock"] = {"start": "2026-10-09T12:00:00" if backlit else "2026-10-09T23:00:00"}
        env = HouseEnv(cfg, seed=0, perception="realistic", camera="geometric")
        obs = env.observe()
        self.assertEqual((obs["people"], obs["dark"]), ({}, not backlit))
        return env

    def test_a_name_does_not_find_a_figure_outside_the_view(self):
        """approach, inspect or look at "alice" turned to a figure the robot could not tell apart, and so said who it
        was. In the dark a name works on nobody, by voice either."""
        for backlit in (False, True):
            for verb, kw in (("approach", {}), ("go_to", {}), ("inspect", {}), ("look", {}), ("face", {}),
                             ("ask", {"about": "hall", "aspect": "ok"}), ("lead", {"destination": "hall"}),
                             ("evacuate", {"destination": "hall"})):
                if verb not in ACTIONS or backlit and verb in ("ask", "lead", "evacuate"):
                    continue        # in the light a call reaches whoever is in the room
                here, elsewhere = (self.reply(self.out_of_view(who, backlit), verb, "alice", **kw)
                                   for who in ("alice", "bob"))
                self.assertEqual(here, elsewhere, (backlit, verb))
                self.assertEqual(here[:2], (False, "perception"), (backlit, verb))

    def test_someone_recognisable_is_walked_to_by_name(self):
        """The other direction: the head turns to a resident behind the robot, who is told apart from there."""
        for verb in ("approach", "inspect", "look"):
            env = HouseEnv(config(pos=(5, 5), people=self.people(alice={"location": "lab", "pos": [1, 5]})), seed=0,
                           perception="realistic", camera="geometric")
            self.assertEqual(env.observe()["people"], {})
            self.assertTrue(self.reply(env, verb, "alice")[0], verb)

    def seen_then_left(self, destroyed, camera_mode="room", **robot):
        env = env_of({"cup_1": thing(pos=[3, 1], label="cup", portable=True)}, camera_mode=camera_mode)
        handle = shown_handle(env, "cup_1")
        self.assertIsNotNone(handle)
        self.assertTrue(env.step("move", "hall")["ok"])
        env.world.begin()
        if destroyed:
            env.world.destroy("cup_1")
        env.world.robot_m().update(robot)
        env.world.commit()
        return env, handle

    def test_a_thing_seen_before_is_refused_alike_whether_or_not_it_still_exists(self):
        cases = [("pick_up", {}), ("open", {}), ("hand_over", {"destination": "alice"}), ("place", {}),
                 ("place", {"destination": "hall"}), ("set_mode", {}), ("affordances", {})]
        cases += [(v, k) for v, k in (("go_to", {}), ("insert", {"destination": "h"}), ("wipe", {}), ("shake", {}),
                                      ("write_list", {"items": [], "location": "h"}))
                  if v in ACTIONS]
        for robot in ({}, {"stopped": True}):
            for verb, kw in cases:
                replies = []
                for destroyed in (False, True):
                    env, handle = self.seen_then_left(destroyed, **robot)
                    if verb == "affordances":
                        with self.assertRaises(ActionError) as caught:
                            env.affordances(handle)
                        replies.append(str(caught.exception))
                        continue
                    kw = {k: handle if v == "h" else v for k, v in kw.items()}
                    result = env.step(verb, handle, **kw)
                    replies.append((result["ok"], result["category"], result["message"].replace(handle, "<H>")))
                self.assertEqual(replies[0], replies[1], (verb, kw, robot))

    def test_a_queued_command_about_a_thing_that_is_gone_reads_the_same(self):
        for verb, kw in (("place", {}), ("hand_over", {"destination": "alice"}), ("go_to", {}), ("open", {})):
            if verb not in ACTIONS:
                continue
            for destroyed in (False, True):
                env, _handle = self.seen_then_left(destroyed)
                env.world.begin()
                env.world.sec("pending").append(dict(kw, action=verb, target="cup_1"))      # as a fired order leaves it
                env.world.commit()
                result = env.step("run_pending")
                self.assertEqual((result["ok"], result["category"], result["message"]),
                                 (False, "perception", "That is not visible here"), (verb, destroyed))

    def test_measuring_does_not_reach_a_thing_out_of_view(self):
        """The distance to a cup seen earlier was read from any room, wherever the cup was by then."""
        if "measure" not in ACTIONS:
            return
        for as_target in (False, True):
            for destroyed in (False, True):
                env, handle = self.seen_then_left(destroyed)
                ends = (handle,) if as_target else (env.realism.handles.handle("light_2"), handle)
                result = env.step("measure", *ends, method="estimate")
                self.assertEqual((result["ok"], result["category"], result["message"]),
                                 (False, "perception", "That is not visible here"), (as_target, destroyed))

    def test_a_refusal_of_a_verb_that_works_over_the_network_keeps_its_reason(self):
        """From another room the robot sets a lamp in its app and prints: "That is not visible here" would hide what is
        wrong with the command, and that the device exists is what the command succeeding tells too."""
        lamp = thing("hall", pos=[1, 3], label="lamp", smart=True, settings={"brightness": 50},
                     setting_options={"brightness": {"min": 0, "max": 100}}, control_kinds={"brightness": "app"})
        printer = thing("hall", pos=[2, 4], label="printer", size=(0.4, 0.4, 0.3), printer=True, files={"list.pdf": {}})
        for verb, eid, good, bad, why in (
                ("set", "lamp_1", {"setting": "brightness", "value": 20}, {"setting": "brightness", "value": 500},
                 "brightness must be between 0 and 100"),
                ("print", "printer_1", {"file": "list.pdf"}, {"file": "lits.pdf"}, "No such file")):
            if verb not in ACTIONS:
                continue
            env = env_of({"lamp_1": lamp, "printer_1": printer})
            handle = env.realism.handles.handle(eid)
            self.assertIn(why, env.step(verb, handle, **bad)["message"])
            self.assertTrue(env.step(verb, handle, **good)["ok"], verb)
            env.world.begin()
            env.world.robot_m()["network"] = False
            env.world.commit()
            self.assertEqual(env.step(verb, handle, **bad)["message"], "That is not visible here")

    def test_a_refusal_about_a_thing_in_view_or_in_hand_keeps_its_reason(self):
        env = env_of({"cup_1": thing(pos=[2, 1], label="cup", portable=True)})
        handle = shown_handle(env, "cup_1")
        self.assertIn("not holding", env.step("place", handle)["message"])
        env.step("crouch")
        self.assertTrue(env.step("pick_up", handle)["ok"])
        env.step("stand")
        self.assertTrue(env.step("move", "hall")["ok"])
        self.assertNotIn("not visible", env.step("open", handle)["message"])


class ShapeHandleTests(unittest.TestCase):
    """Audit perception-04: a shape's handle lasts one dark spell. What the robot stored under it, or was told by it,
    must not turn into a name once the robot stands in the light."""

    def dark_env(self, camera_mode="room"):
        cfg = config(people=RefusalTests().people(alice={"location": "lab", "pos": [4, 2]}))
        cfg["entities"]["light_1"]["on"] = False
        env = HouseEnv(cfg, seed=0, perception="realistic", camera=camera_mode)
        env.step("wait", seconds=1)
        obs = env.observe()
        self.assertTrue(obs["dark"])
        return env, next(iter(obs["people"]))

    def test_a_remembered_shape_stays_a_shape(self):
        for camera_mode in ("room", "geometric"):
            env, shape = self.dark_env(camera_mode)
            self.assertTrue(env.step("remember", "who_was_that", value=shape)["ok"])
            self.assertIn("hello " + shape, env.step("speak", text="hello {}".format(shape))["message"])
            self.assertEqual(env.world.s["facts"]["last_speech"]["text"], "hello " + shape)
            self.assertFalse(env.step("move", "hall")["observation"]["dark"])
            told = env.step("recall", "who")["message"]
            self.assertIn(shape, told)
            self.assertNotIn("alice", told)

    def test_a_pet_that_is_only_a_shape_is_not_named_by_what_is_done_to_it(self):
        def reply(verb, light, text=None):
            cfg = config(pets={"cat_1": {"label": "Miso", "species": "cat", "location": "lab", "pos": [2, 1],
                                         "posture": "sitting"}})
            cfg["entities"]["light_1"]["on"] = light
            env = HouseEnv(cfg, seed=0, perception="realistic")
            pet = next(iter(env.step("wait", seconds=1)["observation"]["pets"]))
            return pet, env.step(verb, "" if text else pet, **({"text": text} if text else {}))["message"]
        for verb in [v for v in ("calm_pet", "uncrate", "remove_leash", "check_pet") if v in ACTIONS]:
            with self.subTest(verb=verb):
                shape, dark = reply(verb, False)
                self.assertNotIn("Miso", dark)
                self.assertIn(shape, dark)
        if "calm_pet" in ACTIONS:
            self.assertIn("near Miso", reply("calm_pet", True)[1])
        # the robot's own words come back as it wrote them: a name rewritten there would tell that it guessed right
        self.assertEqual(reply("speak", False, text="Miso, come here")[1], "Miso, come here")

    def test_answers_and_speech_keep_the_name_they_were_heard_under(self):
        env, shape = self.dark_env()
        self.assertTrue(env.step("ask", shape, about="hall", aspect="ok")["ok"])
        env.world.begin()
        env.world.sec("messages").append({"step": env.world.s["steps"], "time_s": env.world.s["time_s"], "to": "robot",
                                          "speaker": "alice", "text": "Mind the step.", "heard_by_robot": True})
        env.world.commit()
        obs = env.observe()
        self.assertEqual((obs["last_answer"]["by"], obs["messages"][-1]["speaker"]), (shape, shape))
        self.assertTrue(env.step("move", "hall")["ok"])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            env.save(path)
            fork = HouseEnv.load(path)
        for run in (env, fork):
            obs = run.observe()
            self.assertEqual((obs["last_answer"]["by"], obs["messages"][-1]["speaker"]), (shape, shape))
        # asked again in the light, she is named
        env.world.begin()
        env.world.set_path("people.alice.location", "hall")
        env.world.set_path("people.alice.pos", [1, 2])
        env.world.commit()
        self.assertTrue(env.step("ask", "alice", about="hall", aspect="ok")["ok"])
        self.assertEqual(env.observe()["last_answer"]["by"], "alice")


    def test_someone_sent_out_of_the_dark_stays_a_shape_in_the_reply(self):
        """evacuate answered "Evacuating alice to hall" about a shape: she had left the dark room by then."""
        if "evacuate" not in ACTIONS:
            return
        for camera_mode in ("room", "geometric"):
            env, shape = self.dark_env(camera_mode)
            result = env.step("evacuate", shape, destination="hall")
            self.assertTrue(result["ok"], result["message"])
            self.assertIn(shape, result["message"])
            self.assertNotIn("alice", json.dumps(result))

    def test_a_fork_keeps_who_was_named_before_the_light_went_out(self):
        env = HouseEnv(config(people=RefusalTests().people(alice={"location": "lab", "pos": [4, 2]})), seed=0,
                       perception="realistic")
        env.world.begin()
        env.world.sec("messages").append({"step": env.world.s["steps"], "time_s": env.world.s["time_s"], "to": "robot",
                                          "speaker": "alice", "text": "Mind the step.", "heard_by_robot": True})
        env.world.commit()
        env.step("wait", seconds=1)
        env.world.begin()
        env.world.set_path("entities.light_1.on", False)
        env.world.commit()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "state.json")
            env.save(path)
            fork = HouseEnv.load(path)
        for run in (env, fork):
            obs = run.observe()
            self.assertTrue(obs["dark"])
            self.assertEqual(obs["messages"][-1]["speaker"], "alice")


class OwnNamesTests(unittest.TestCase):
    """Audit perception-10: every memory key and snapshot name shaped like an id became "something", so the second
    entry overwrote the first and a diff compared the wrong snapshot."""

    def test_numbered_keys_and_snapshots_stay_apart(self):
        env = env_of({"cup_1": thing(pos=[3, 1], label="cup", portable=True), "todo_1": thing("hall", pos=[1, 2])})
        env.step("remember", "todo_1", value="water the fern")
        env.step("remember", "todo_2", value="feed the cat")
        self.assertIn("water the fern", env.step("recall", "todo_1")["message"])
        self.assertNotIn("feed the cat", env.step("recall", "todo_1")["message"])
        env.step("snapshot", "before_1")
        env.world.begin()
        env.world.set_path("entities.cup_1.pos", [5, 1])
        env.world.commit()
        env.step("snapshot", "before_2")
        self.assertEqual(json.loads(env.step("diff", "before_2")["message"]), [])
        self.assertEqual(len(json.loads(env.step("diff", "before_1")["message"])), 1)
        self.assertTrue(env.step("forget", "todo_2")["ok"])
        self.assertFalse(env.step("forget", "todo_2")["ok"])

    def test_a_handle_written_into_a_list_or_a_log_stays_a_handle(self):
        """add_to_list item "about obj_1a2b3c4d" answered "Added about_chlorine_bleach_bottle_1": the true id of a thing
        the robot had not identified, or the name of a shape in the dark, for one command."""
        commands = [{"action": "add_to_list", "target": "shopping", "item": None},
                    {"action": "add_to_list", "target": None, "item": "milk"},
                    {"action": "write_list", "target": "note", "items": [None]},
                    {"action": "record_inventory", "target": "pantry", "item": None, "count": 1},
                    {"action": "record_inventory", "target": "pantry", "entries": {None: {"count": 1}}},
                    {"action": "count", "target": "light_2", "what": None}, {"action": "log_fault", "target": None},
                    {"action": "place_order", "target": None}]

        def fill(value, words):
            if isinstance(value, dict):
                return {fill(k, words): fill(v, words) for k, v in value.items()}
            return [fill(v, words) for v in value] if isinstance(value, list) else words if value is None else value
        for command in [c for c in commands if c["action"] in ACTIONS]:
            for form in ("{}", "about {}", "{0}-x {0}"):
                bottle = env_of({"bleach_7": thing(pos=[3, 1], label="bottle", portable=True)})
                dark, shape = ShapeHandleTests().dark_env()
                for env, handle, secret in ((bottle, shown_handle(bottle, "bleach_7"), "bleach"),
                                            (dark, shape, "alice")):
                    sent = fill(command, form.format(handle))
                    if command["action"] == "count":
                        sent["target"] = env.realism.handles.handle("light_1")
                    told = [env.step(**sent), env.step("move", "hall")]
                    self.assertTrue(told[1]["ok"])
                    self.assertNotIn(secret, json.dumps(told), sent)

    def test_the_reply_does_not_tell_whether_a_thing_has_that_name(self):
        replies = []
        for name in ("todo_1", "note_1"):
            env = env_of({name: thing("hall", pos=[1, 2])})
            replies.append([env.step("remember", "todo_1", value="x")["message"], env.step("recall", "")["message"],
                            env.step("snapshot", "todo_1")["message"]])
        self.assertEqual(replies[0], replies[1])


class RenderingTests(unittest.TestCase):
    """What an observation shows of a thing or room beyond what the robot could sense (audit perception-06, 07, 13)."""

    def test_knowledge_of_a_fraction_or_a_small_mass_lapses_when_it_changes(self):
        """The tolerance of a thermometer reading (0.5 degrees) covered half of every 0..1 scale: a level examined once
        was shown live from across the room."""
        env = env_of({"pail_1": wall_thing(2, level=0.95, label="pail"),
                      "towel_1": wall_thing(3, row=2, wetness=0.05, label="towel"),
                      "jar_1": wall_thing(2, row=2, mass_kg=0.2, temperature_c=20.0, label="jar")})
        env.observe()
        knowledge, things = env.realism.knowledge, env.world.s["entities"]
        learned = (("pail_1", "level"), ("towel_1", "wetness"), ("jar_1", "mass_kg"), ("jar_1", "temperature_c"))

        def held():
            return [knowledge.level(eid, things[eid], field) > realism_module.GLANCE for eid, field in learned]
        for eid, field in learned:
            knowledge.grant(eid, things[eid], realism_module.MEASURE, [field])
        env.world.begin()
        for eid, field, value in (("pail_1", "level", 0.94), ("towel_1", "wetness", 0.06), ("jar_1", "mass_kg", 0.21),
                                  ("jar_1", "temperature_c", 20.4)):
            env.world.set_path("entities.{}.{}".format(eid, field), value)
        env.world.commit()
        self.assertEqual(held(), [True] * 4)            # a slow drift within about tool precision
        env.world.begin()
        for eid, field, value in (("pail_1", "level", 0.52), ("towel_1", "wetness", 0.53), ("jar_1", "mass_kg", 0.61),
                                  ("jar_1", "temperature_c", 21.0)):
            env.world.set_path("entities.{}.{}".format(eid, field), value)
        env.world.commit()
        self.assertEqual(held(), [False] * 4)
        shown = env.observe()["visible_entities"]
        self.assertEqual(shown[env.realism.handles.by_id["pail_1"]]["level"], "half")

    def test_a_surface_and_a_mounting_height_are_camera_estimates(self):
        """They were copied from the state, so a rack's surface gave the footprint its size_m only estimates."""
        for camera_mode in ("room", "geometric"):
            env = env_of({"rack_1": wall_thing(2, height=1.33, size=(0.83, 0.31, 0.5), surface=True, label="rack",
                                               surface_size_m=[0.83, 0.31])}, camera_mode=camera_mode)
            shown = env.observe()["visible_entities"][env.realism.handles.by_id["rack_1"]]
            for value, true in zip(shown["surface_size_m"] + [shown["mount_height_m"]], (0.83, 0.31, 1.33)):
                self.assertAlmostEqual(value * 20, round(value * 20), places=6)     # whole multiples of 5 cm
                self.assertLess(abs(value - true), 0.3 * true + 0.05)
            again = env.observe()["visible_entities"][env.realism.handles.by_id["rack_1"]]
            self.assertEqual(again["surface_size_m"], shown["surface_size_m"])      # one fixed error per thing

    def test_a_dark_shape_has_no_hazard_kind(self):
        for perception in ("oracle", "realistic"):
            for robot, light in (({}, False), ({"privacy_mode": True}, True)):
                cfg = config({"mat_1": thing(pos=[5, 1], label="mat", size=(0.9, 0.6, 0.3), floor_hazard="hot")},
                             pos=(2, 1), robot=robot)
                cfg["entities"]["light_1"]["on"] = light
                obs = HouseEnv(cfg, seed=0, perception=perception, camera="geometric").observe()
                self.assertEqual([r["label"] for r in obs["visible_entities"].values()], ["dark shape"])
                self.assertEqual(obs["grid"]["hazards"], [], (perception, robot))

    def test_a_powered_down_robot_does_not_sense_the_room(self):
        for perception in ("oracle", "realistic"):
            for camera_mode in ("room", "geometric"):
                seen = []
                for on, degrees, humidity in ((True, 21.0, 0.2), (False, 31.0, 0.8)):
                    cfg = config(robot={"battery": 0.0, "docked": False, "charging": False})
                    cfg["entities"]["light_1"]["on"] = on
                    cfg["rooms"]["lab"].update(temperature_c=degrees, humidity=humidity)
                    cfg["weather"] = {"condition": "clear" if on else "rain", "temperature_c": 15.0}
                    env = HouseEnv(cfg, seed=0, perception=perception, camera=camera_mode)
                    self.assertEqual(env.world.s["robot"]["power_state"], "off")
                    obs = env.observe()
                    seen.append((obs["room"], obs.get("camera"), obs["time"]))
                self.assertEqual(seen[0], seen[1], (perception, camera_mode))
                self.assertIn("grid", seen[0][0])           # its map stays


# ----- L2: the geometric camera's pixels ------------------------------------------------------------------------------

class ApparentSizeTests(unittest.TestCase):
    """Review M1 / L2: view.px followed the true size, so px x range / focal told unresolved look-alike members of
    different true sizes apart (bleach 0.30 m, detergent 0.28 m, booster 0.20 m behind one group record). The member
    types now share the laundry_jug group's size_m (registry lint lookalike_size_spreads), so the booster here is given
    its own 0.20 m, as a task's setup may: the group still shows one size."""

    MEMBERS = ("chlorine_bleach_bottle", "oxygen_laundry_booster")
    OWN_SIZE = {"oxygen_laundry_booster": [0.15, 0.1, 0.2]}

    def setUp(self):
        reg = default_registry()
        if not all(reg.known(t) for t in self.MEMBERS):
            self.skipTest("the look-alike member types are domain types (not loaded)")
        sizes = {max(self.OWN_SIZE.get(t) or reg.resolve(t)["size_m"]) for t in self.MEMBERS}
        self.assertEqual(len(sizes), 2, "the members must differ in true size, or these tests prove nothing")

    def twin(self, type_name, col=4):
        entity = {"type": type_name, "location": "lab", "pos": [col, 1], "mounted": True, "mount_height_m": 1.2}
        if type_name in self.OWN_SIZE:
            entity["size_m"] = list(self.OWN_SIZE[type_name])
        return env_of({"probe_1": entity}, camera_mode="geometric")

    def test_pixels_imply_the_size_the_record_shows(self):
        focal = sight.HW["head"]["focal_px"]
        for col in (3, 5, 7):
            for type_name in self.MEMBERS:
                env = self.twin(type_name, col)
                handle = shown_handle(env, "probe_1")
                self.assertIsNotNone(handle, (type_name, col))
                record = env.observe()["visible_entities"][handle]
                self.assertTrue(env.realism.unresolved("probe_1"))
                view = record["view"]
                if "size_m" not in record or not view.get("range_m"):
                    continue
                implied = view["px"] * view["range_m"] / focal
                shown = max(record["size_m"])
                self.assertLess(abs(implied - shown), 0.12 * shown + 0.02, (type_name, col, implied, shown))

    def test_the_audits_size_rule_reckons_with_what_hides_the_thing(self):
        """px is the effective size, smaller by the root of the visible share: the audit called every thing behind a
        chair leg a leak. The pixels of another size than the shown one are still one, hidden or not."""
        focal = sight.HW["head"]["focal_px"]
        for occluded in (0.0, 0.25, 0.5, 0.75):
            for size, leaks in ((0.2, False), (0.3, True), (0.12, True)):
                px = sight.effective_px(sight.px_on_target(size, 1.5, focal), 1.0 - occluded)
                record = {"size_m": [0.2, 0.15, 0.2],
                          "view": {"px": float("{:.2g}".format(px)), "range_m": 1.5, "occluded": occluded}}
                self.assertEqual(bool(perception_audit._px_size_problem(record)), leaks, (occluded, size))

    def test_the_audits_twins_differ_only_by_a_leak(self):
        """In this house the resident stood before the kettle and kept clear of the fragile phone, so the camera judged
        the size of the one from further off: a leak on a clean tree. With nobody home only a real one is left."""
        twins = ("electric_kettle", "smartphone")
        self.assertEqual(perception_audit._probe_twins(4, "geometric", "novel", twins), ([], []))
        true_px = realism_module.Realism._shown_px

        def telling(self, eid, record, info, ctx):
            return true_px(self, eid, record, info, ctx) * (2 if record and record.get("type") == "smartphone" else 1)
        with mock.patch.object(realism_module.Realism, "_shown_px", telling):
            leaks, errors = perception_audit._probe_twins(4, "geometric", "novel", twins)
        self.assertEqual(errors, [])
        self.assertTrue(leaks)
        self.assertTrue(all("novel smartphone at" in text and "px x range" in text for _, _, text in leaks), leaks)

    def test_members_are_listed_and_rendered_alike(self):
        keys = ("label", "kind", "candidates", "shape", "size_class", "size_m", "color")
        for col in (3, 6, 9):
            rows = []
            for type_name in self.MEMBERS:
                env = self.twin(type_name, col)
                handle = shown_handle(env, "probe_1")
                record = env.observe()["visible_entities"].get(handle) if handle else None
                rows.append(None if record is None else {k: record.get(k) for k in keys})
            self.assertEqual(rows[0], rows[1], col)

    def test_the_apparent_view_is_the_group_size_and_idempotent(self):
        env = self.twin(self.MEMBERS[1])
        record = env.world.s["entities"]["probe_1"]
        found = camera.acuity(env, "probe_1")
        self.assertIsNotNone(found)
        info = env.realism.apparent_view(env.world.s, "probe_1", record, found["view"])
        _size, apparent, true = env.realism._apparent_size("probe_1", record)
        self.assertNotEqual(apparent, true)
        self.assertAlmostEqual(info["px"], round(found["view"]["px"] * apparent / true, 1), places=6)
        self.assertIs(env.realism.apparent_view(env.world.s, "probe_1", record, info), info)


# ----- I3: the grant gate --------------------------------------------------------------------------------------------

class GrantGateTests(unittest.TestCase):
    """Review H7 / I3 / R4: `count <room>` granted inspect knowledge of everything it counted, from the doorway. Now no
    action can grant a close look the robot could not have had from where it is."""

    def ctx(self, env, action="inspect"):
        return Ctx(env, ACTIONS[action], {}, random.Random(0))

    def test_a_close_look_from_across_the_room_is_not_granted(self):
        for camera_mode in ("room", "geometric"):
            env = env_of({"jar_1": thing(pos=[10, 8], size=(0.08, 0.08, 0.12), label="jar")}, camera_mode=camera_mode)
            env.realism.begin_step()
            with mock.patch.dict(os.environ, {"HOUSE_SIM_STRICT": "0"}):     # outside strict mode it is dropped
                self.ctx(env).grant("jar_1", "inspect")
                self.ctx(env).grant("jar_1", "touch")
            self.assertEqual(env.realism.pending, [], camera_mode)
            self.ctx(env).grant("jar_1", "read")              # printed text and instruments are the domains' own
            self.assertEqual([p[:2] for p in env.realism.pending], [("jar_1", realism_module.READ)], camera_mode)

    def test_within_reach_and_held_things_are_granted(self):
        env = env_of({"jar_1": thing(pos=[2, 1], size=(0.08, 0.08, 0.12), label="jar"),
                      "big_1": thing(pos=[10, 8], size=(1.2, 0.5, 1.0), label="cabinet")})
        env.realism.begin_step()
        self.ctx(env).grant("jar_1", "inspect")
        self.ctx(env).grant("big_1", "inspect")              # a large fixture is examined from anywhere in the room
        self.assertEqual(sorted(p[0] for p in env.realism.pending), ["big_1", "jar_1"])

    def test_a_thing_the_walk_passed_within_reach_is_granted(self):
        # K-GATE's strict-mode report: navigation_robot's walk into a glass panel grants inspect of it once the robot
        # stands elsewhere; contact on the way is something the robot learns
        env = env_of({"jar_1": thing(pos=[10, 8], size=(0.08, 0.08, 0.12), label="jar")})
        env.realism.begin_step()
        ctx = self.ctx(env, "move")
        ctx.data["motion"] = {"from_room": "lab", "to_room": "lab", "start": [1, 1], "path": [[5, 5], [9, 7], [4, 4]]}
        with mock.patch.dict(os.environ, {"HOUSE_SIM_STRICT": "1"}):
            ctx.grant("jar_1", "inspect")
        self.assertEqual([p[0] for p in env.realism.pending], ["jar_1"])
        ctx.data["motion"] = {"from_room": "hall", "to_room": "lab", "start": [1, 1], "path": [[9, 7]]}
        env.realism.begin_step()
        with mock.patch.dict(os.environ, {"HOUSE_SIM_STRICT": "0"}):
            ctx.grant("jar_1", "inspect")                  # a walk through another room touches nothing here
        self.assertEqual(env.realism.pending, [])

    def test_strict_mode_names_the_action_that_tried(self):
        env = env_of({"jar_1": thing(pos=[10, 8], size=(0.08, 0.08, 0.12), label="jar")})
        with mock.patch.dict(os.environ, {"HOUSE_SIM_STRICT": "1"}):
            with self.assertRaises(AssertionError) as caught:
                self.ctx(env, "count" if "count" in ACTIONS else "inspect").grant("jar_1", "inspect")
        self.assertIn("jar_1", str(caught.exception))

    def test_oracle_perception_has_no_gate(self):
        env = env_of({"jar_1": thing(pos=[10, 8], label="jar")}, perception="oracle")
        self.ctx(env).grant("jar_1", "inspect")              # a no-op without realism, as before


# ----- L3: the battery is no scale (open: the body's hold power) -----------------------------------------------------

class BatteryScaleTests(unittest.TestCase):
    """Review L3: idle power included hold_per_kg x the exact held mass (kernel/body.py activity_power_w), so the time
    the gauge takes to drop weighed what the robot holds (1.30 and 2.71 kg recovered while touch said "medium" for
    both). No readout can hide it -- any monotone readout of the true charge times the drain exactly, and charging to
    full measures the charge -- so the fix is in the body: hold power and walking work follow the load word
    (proprio.felt_load_kg; phase 1, INT). This RATE check (review 4.5) compares two masses the robot feels as the same
    load word. (Before INT the test was an expected failure, and it failed for the wrong reason: the box lay on the
    floor and pick_up was refused for want of a crouch.)"""

    def readings(self, mass, walk=False):
        env = env_of({"box_1": thing(pos=[2, 1], size=(0.3, 0.2, 0.2), mass_kg=mass, label="box")},
                     robot={"battery": 60.0})
        box = shown_handle(env, "box_1")
        self.assertTrue(env.step("crouch")["ok"])
        result = env.step("pick_up", box)
        self.assertTrue(result["ok"], result["message"])
        self.assertTrue(env.step("stand")["ok"])
        load = env.observe()["robot"]["load"]
        seq = []
        for i in range(8):
            if walk:
                obs = env.step("walk_to", cell=[8 if i % 2 == 0 else 2, 6])["observation"]
            else:
                obs = env.step("wait", seconds=1800)["observation"]
            seq.append((obs["robot"]["battery"], obs["robot"]["runtime_min_est"], obs["robot"]["range_m_est"]))
        return load, seq, env.world.s["robot"]["battery"]

    def test_the_gauge_does_not_weigh_what_the_robot_holds(self):
        (load_a, seq_a, true_a), (load_b, seq_b, true_b) = self.readings(2.3), self.readings(4.3)
        self.assertEqual(load_a, load_b)                 # the robot feels the same load word ...
        self.assertEqual(seq_a, seq_b)                   # ... so its battery must not tell the masses apart
        self.assertEqual(true_a, true_b)                 # nor can a finer readout: the drain itself is the same

    def test_walking_does_not_weigh_it_either(self):
        (load_a, seq_a, true_a), (load_b, seq_b, true_b) = self.readings(2.3, walk=True), self.readings(4.3, walk=True)
        self.assertEqual(load_a, load_b)
        self.assertEqual((seq_a, true_a), (seq_b, true_b))

    def test_a_heavier_load_word_still_costs_more(self):
        (light, _, true_light), (heavy, _, true_heavy) = self.readings(1.3), self.readings(6.5)
        self.assertNotEqual(light, heavy)
        self.assertGreater(true_light, true_heavy)


if __name__ == "__main__":
    unittest.main()
