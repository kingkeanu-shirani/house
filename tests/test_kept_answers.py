"""Answers kept between two questions are never stale: after every change that can move an answer, the kept one equals the
one worked out with nothing kept."""
import copy
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim import audit
from house_sim.eval import run
from house_sim.eval.agents import RandomValidAgent, action_catalog
from house_sim.generator import generate_house
from house_sim.generator.place import Placer
from house_sim.kernel import camera, dialogue, geometry, goal_forms, perception, speech
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.predicates import digest
from house_sim.kernel.registry import TypeRegistry, default_registry
from house_sim.systems.electrical import sightlines
from tests import test_finish as scene


class NameTests(unittest.TestCase):
    """dialogue.phrase, goal_forms._names and its index, speech._Names: kept under every field they read."""

    CACHES = (dialogue._phrase, goal_forms._names_from, goal_forms._index_from, speech._name_index)

    STATE = {
        "rooms": {"hall": {"label": "hallway", "type": "hallway"}, "attic": {"label": "attic", "type": "attic"}},
        "people": {"ann": {"label": "Ann Lee"}}, "pets": {"dog_1": {"label": "Biscuit", "species": "dog"}},
        "entities": {
            "lamp_1": {"type": "lamp", "label": "reading lamp", "category": "lighting", "is_a": ["portable_object"],
                       "color": "red", "material": "steel", "location": "hall"},
            "stairs_1": {"type": "stairs", "label": "stairs to loft", "category": "stairs"},
            "cell_1": {"type": "battery", "label": "battery", "slot": "left bay", "relation": "in"},
            "bike_1": {"type": "bike", "label": "bike"}}}

    def ask(self, state):
        names = speech._Names(state, None)
        return ({e: goal_forms._names(state, e) for table in goal_forms._TABLES for e in state[table]},
                goal_forms._name_index(state), names.exact, names.heads, names.kin, names.ids,
                [names.lookup(w.split()) for w in ("lamp", "red lamp", "blue lamp", "sofa", "loft", "dog", "cat")])

    def right(self, state):
        kept = copy.deepcopy(self.ask(state))
        for cache in self.CACHES:
            cache.cache_clear()
        self.assertEqual(kept, self.ask(state))
        return kept

    def test_every_change_of_a_name_is_seen(self):
        state = copy.deepcopy(self.STATE)
        things, before = state["entities"], self.right(state)
        for change in (
                lambda: things["lamp_1"].update(label="desk lamp"), lambda: things["lamp_1"].update(color="blue"),
                lambda: things["lamp_1"].update(material="oak"), lambda: things["lamp_1"].update(type="lantern"),
                lambda: things["lamp_1"].update(is_a=["light_fixture"]), lambda: things["lamp_1"]["is_a"].append("toy"),
                lambda: things["lamp_1"].update(category="aquarium"), lambda: things["bike_1"].update(wheels={"front": 1}),
                lambda: things["bike_1"].update(faucet={"open": False}), lambda: things["cell_1"].update(relation="part"),
                lambda: things["cell_1"].update(slot="right bay"), lambda: state["rooms"]["attic"].update(label="loft"),
                lambda: state["rooms"]["attic"].update(type="study"), lambda: state["people"]["ann"].update(label="Bo"),
                lambda: state["pets"]["dog_1"].update(species="cat"), lambda: things.update(sofa_1={"label": "couch"}),
                lambda: things.pop("bike_1"), lambda: state["pets"].clear()):
            change()
            after = self.right(state)
            self.assertNotEqual(before, after)
            before = after

    def test_two_houses_with_the_same_ids_keep_their_own_names(self):
        one, two = copy.deepcopy(self.STATE), copy.deepcopy(self.STATE)
        two["entities"]["lamp_1"]["label"] = "sofa"
        answers = [copy.deepcopy(self.ask(house)) for house in (one, two, one, two)]
        self.assertEqual(answers[:2], answers[2:])
        self.assertNotEqual(answers[0], answers[1])
        self.assertEqual(answers[1], self.right(two))

    def test_a_phrase_with_other_words_or_stops_is_another_phrase(self):
        self.assertEqual([dialogue.phrase(t, stop=s) for t in ("the couch", None, "") for s in (True, False)],
                         ["sofa", "the_sofa", "", "", "", ""])
        self.assertEqual([dialogue.phrase(x) for x in (1, True, 1.0)], ["1", "true", "1_0"])
        bare = dict(dialogue.vocabulary(), synonyms={})
        self.assertEqual(dialogue.phrase("the couch", vocab=bare), "couch")


class CodeVersionTests(unittest.TestCase):
    """run.versions: the files are read once a process and stand for the code it runs."""

    def test_they_are_the_fingerprints_and_the_second_episode_reads_no_file(self):
        now = {"code_fingerprint": audit.fingerprint(), "harness_fingerprint": audit.harness_fingerprint()}
        self.assertEqual(run.versions(), now)
        with mock.patch.object(audit, "fingerprint", side_effect=AssertionError("read again")):
            self.assertEqual(run.versions(), now)


class LookTests(unittest.TestCase):
    """Perception.looking: the light of the rooms and what holds what, worked out once in a look."""

    def setUp(self):
        self.env = HouseEnv(generate_house(3, dwelling="apartment"), perception="realistic")
        self.w, self.look = self.env.world, self.env.perception

    def asked(self, state):
        return ({rid: (self.look.light(state, rid), self.look.lit(state, rid)) for rid in state["rooms"]},
                {eid: self.look.held_by(state, eid) for eid in list(state["entities"]) + list(state["rooms"])})

    def true(self, state):
        return ({rid: (level, level >= perception.DARK) for rid in state["rooms"]
                 for level in (perception.light_level(state, rid),)},
                {at: sorted(e for e, r in state["entities"].items() if r.get("location") == at)
                 for at in list(state["entities"]) + list(state["rooms"])})

    def test_what_is_written_or_moved_during_a_look_is_seen(self):
        state, seen = self.w.s, []
        lamps = [e for e, r in state["entities"].items() if r.get("category") == "light"]
        thing = next(e for e, r in state["entities"].items() if r.get("portable"))
        self.w.begin()
        with self.look.looking():
            for change in (lambda: None, lambda: [self.w.mut(e).update(on=True, powered=True) for e in lamps],
                           lambda: [self.w.mut(e).update(burnt_out=True) for e in lamps],
                           lambda: self.w.mut(thing).update(location=lamps[0]), self.w.rollback):
                change()
                seen.append(self.asked(state))
                self.assertEqual(seen[-1], self.true(state))
        self.assertEqual(seen[0], seen[-1])
        self.assertNotEqual(seen[0][0], seen[1][0])
        self.assertNotEqual(seen[2][1], seen[3][1])

    def test_a_look_ends_with_what_it_knew_and_knows_only_its_own_house(self):
        state = self.w.s
        with self.look.looking():
            before = self.asked(state)
            dark = copy.deepcopy(state)
            for record in dark["entities"].values():
                record.update(on=False, covered=1.0)
            self.assertEqual({r: self.look.light(dark, r) for r in dark["rooms"]},
                             {r: perception.light_level(dark, r) for r in dark["rooms"]})
        for record in state["entities"].values():       # not even through the journal
            record.update(on=False, covered=1.0)
        self.assertEqual(self.asked(state), self.true(state))
        self.assertNotEqual(before, self.asked(state))


class StepViewTests(unittest.TestCase):
    """camera.acuity: what the step view holds, while it is the view of this very moment."""

    def test_acuity_is_as_worked_out_afresh_after_every_change(self):
        env = HouseEnv(generate_house(3, dwelling="apartment"), perception="realistic", camera="geometric")
        w, entities = env.world, env.world.s["entities"]

        def views():
            kept, view = {e: camera.acuity(env, e) for e in entities}, env._camera_view
            env._camera_view = None
            self.assertEqual(kept, {e: camera.acuity(env, e) for e in entities})
            env._camera_view = view
            self.assertEqual(sightlines.geometric_lux(w.s, w), sightlines.geometric_lux(w.s))
            return {e: v["level"] for e, v in kept.items() if v}
        env.step("look")
        seen = [views()]
        self.assertGreater(len(set(seen[0]) & set(env._camera_view.entities)), 5)
        thing = next(e for e in sorted(seen[0]) if not entities[e].get("mounted") and entities[e].get("location") in w.s["rooms"])
        for change in (lambda: w.mut(thing).update(location="nowhere"),
                       lambda: [w.mut(e).update(on=False) for e, r in entities.items() if r.get("category") == "light"] +
                               [w.mut(e).update(covered=1.0) for e, r in entities.items() if r.get("category") == "window"]):
            w.begin()
            change()
            seen.append(views())
            self.assertNotEqual(*seen[-2:])
            w.commit()
        env.step("look")
        views()


class TypeTableTests(unittest.TestCase):
    """TypeRegistry.realism_tables: kept per registry, forgotten when a file is loaded or a block is replaced."""

    def test_a_loaded_file_a_replaced_block_and_another_registry_have_their_own_tables(self):
        def tables(registry):
            env = HouseEnv(generate_house(3, dwelling="apartment"), perception="realistic", registry=registry)
            env.observe()
            record = {"type": "kept_thing", "is_a": ["portable_object"], "category": "kept"}
            return env.realism.tier(record, "wetness"), env.realism.group_of(record)[0]
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder) / "first.json", Path(folder) / "second.json"
            thing = {"is_a": "portable_object", "props": {"category": "kept"}}
            first.write_text(json.dumps({"types": {"kept_thing": thing}}), encoding="utf-8")
            second.write_text(json.dumps({"field_tiers": {"hidden": ["wetness"]}, "looks_like": {
                "kept_group": {"descriptor": "kept", "members": ["kept_thing"]}}}), encoding="utf-8")
            one, two = (TypeRegistry(extra_files=[first]) for _ in range(2))
            before = tables(one)
            self.assertEqual(before, tables(two))
            self.assertIs(one.realism_tables(), one.realism_tables())
            with mock.patch.dict(one.perception, {"kept_thing": {"read": ["wetness"]}}):
                self.assertEqual(tables(one), ("read", before[1]))
            self.assertEqual(tables(one), before)
            one.load_file(second)
            self.assertEqual(tables(one), ("never", "kept_group"))
            self.assertEqual(tables(two), before)


def plain_access_report(room, blocked, targets):
    """geometry.access_report cell by cell."""
    cols, rows = geometry.grid_size(room)
    comp = geometry.components({(x, y) for y in range(rows) for x in range(cols) if (x, y) not in blocked})
    doors = {k: comp.get(cells[0]) for k, (cells, _, _) in targets.items() if k[0:1] == ("door",)}
    main = {c for c in doors.values() if c is not None}
    if not main and comp:
        sizes = {c: list(comp.values()).count(c) for c in comp.values()}
        main = {max(sorted(sizes), key=lambda c: sizes[c])}
    groups = {}
    for key, c in doors.items():
        if c is not None:
            groups.setdefault(c, set()).add(key)
    ok = {key for key, (cells, radius, standable) in targets.items()
          if any(comp.get(c) in main for c in (cells if standable else geometry.near_cells(cells, room, radius) - set(cells)))}
    return {"groups": frozenset(frozenset(g) for g in groups.values()), "ok": ok}


class RoomTests(unittest.TestCase):
    """The rooms of a house being built: cells as bits, and every room's things listed once per question."""

    def test_the_bits_answer_as_the_cells_do(self):
        rng = random.Random(5)
        for _ in range(400):
            cols, rows = rng.randint(1, 9), rng.randint(1, 9)
            room = {"size_m": [cols * geometry.CELL, rows * geometry.CELL]}

            def some(n, edge=0):
                return [(rng.randrange(-edge, cols + edge), rng.randrange(-edge, rows + edge)) for _ in range(n)]
            blocked = set(some(rng.randint(0, cols * rows), edge=1))
            targets = {("door", i): (some(1, edge=rng.random() < 0.1), 0, True) for i in range(rng.randint(0, 3))}
            targets.update({"thing_{}".format(i): (some(rng.randint(1, 4), edge=rng.random() < 0.1), rng.randint(1, 2), rng.random() < 0.2)
                            for i in range(rng.randint(0, 6))})
            self.assertEqual(geometry.access_report({"rooms": {"r": room}}, "r", blocked, targets),
                             plain_access_report(room, blocked, targets), (cols, rows, blocked, targets))

    def test_a_thing_that_moved_is_seen_by_the_next_placement(self):
        config = {"rooms": {r: {"size_m": [2.0, 2.0]} for r in ("den", "hall")}, "entities": {}, "people": {}, "pets": {},
                  "connections": {"way": {"rooms": ["den", "hall"], "cells": {"den": [0, 0], "hall": [0, 0]}}}}
        p = Placer(config, default_registry(), random.Random(1))
        chair = p.floor_item("den", "chair", near=[3, 3], blocks_path=True, size_m=[0.5, 0.5, 0.9])
        self.assertEqual(config["entities"][chair]["pos"], [3, 3])
        second = p.floor_item("den", "chair", near=[3, 3], blocks_path=True, size_m=[0.5, 0.5, 0.9])
        self.assertNotEqual(config["entities"][second]["pos"], [3, 3])
        config["entities"][chair]["location"] = "hall"          # as furnishers and repairs do
        self.assertNotIn((3, 3), p._occupied("den") - geometry.door_clearance(p.state(), "den"))
        third = p.floor_item("den", "chair", near=[3, 3], blocks_path=True, size_m=[0.5, 0.5, 0.9])
        self.assertEqual(config["entities"][third]["pos"], [3, 3])
        self.assertEqual(geometry.room_entities(p.state(), "hall"), [chair])

    def test_a_new_thing_shares_nothing_with_its_type_or_its_twin(self):
        registry = default_registry()
        plain = copy.deepcopy(registry.resolve("chair"))
        given = {"soil": {"dust": 1.0}, "tags": ["mine"]}
        one = registry.make("chair", "den", **given)
        for record in (one, registry.make("chair", "den")):
            record["size_m"][0], record["affordances"], record["soil"]["mud"] = 9.0, record["affordances"] + ["fly"], 1.0
            record["tags"].append("changed")
        self.assertEqual(registry.resolve("chair"), plain)
        self.assertEqual(given, {"soil": {"dust": 1.0}, "tags": ["mine"]})
        self.assertEqual(registry.make("chair", "den")["size_m"], plain["size_m"])


class IdleHouseTests(unittest.TestCase):
    """run.idle_harms: what the house does to itself while an idle robot waits, kept for the next episode in it."""

    @staticmethod
    def storm(w, dt, tick):
        """A gust at half past the hour takes what the lit lamp stands beside."""
        if w.s["time_s"] - dt < 1800 <= w.s["time_s"] and w.ent("lamp_1")["on"]:
            w.stat("flood")

    def test_only_the_very_same_house_task_and_time_share_an_answer(self):
        runs = []

        def harms(change=lambda config, task: None, seconds=2400, seed=0, kept=True, **modes):
            config, task = scene.config(), scene.task(time_budget_s=7200)
            change(config, task)
            env = HouseEnv(config, task, seed=seed, **modes)
            if kept:
                run.episode_start(env, {}, config, task, seed, "oracle", "room")
            env.step("wait", seconds=seconds)
            return sorted(env._idle_harms())
        broken = [{"path": "entities.cup_1.location", "op": "eq", "value": "counter_1"}]
        cases = [({}, ["flood"]), (dict(seconds=1200), []), (dict(seed=1), ["flood"]),
                 (dict(change=lambda c, t: c["entities"]["lamp_1"].update(on=False)), []),
                 (dict(change=lambda c, t: t.update(failure=broken)), ["failure_predicate_0", "flood"]),
                 (dict(change=lambda c, t: t.update(episode_nonce="other")), ["flood"]),
                 (dict(perception="realistic"), ["flood"]), (dict(perception="realistic", camera="geometric"), ["flood"])]
        frame = HouseEnv._idle_frame
        with mock.patch.dict(run._IDLE_HARMS, clear=True), mock.patch.dict("os.environ", HOUSE_SIM_RUN_CACHE="0"), \
                scene.system("tests.storm", self.storm), \
                mock.patch.object(HouseEnv, "_idle_frame", lambda env, *a: runs.append(a) or frame(env, *a)):
            for n, (case, expected) in enumerate(cases * 2):
                self.assertEqual(harms(**case), expected, case)
                self.assertEqual(len(runs), min(n + 1, len(cases)), "each is worked out once")
            self.assertEqual([harms(kept=False, **case) for case, _ in cases], [expected for _, expected in cases])
            self.assertEqual(len(runs), 2 * len(cases))


class EpisodeTests(unittest.TestCase):
    """Whole episodes: what another house, an earlier episode or a saved world left behind changes no answer."""

    STEPS = 14

    @staticmethod
    def begin(house):
        env = HouseEnv(generate_house(**house), seed=house["seed"], perception="realistic", trace=False)
        agent = RandomValidAgent(seed=house["seed"], max_actions=99, p_done=0.0)
        observation = env.observe()
        agent.reset("Say what you see.", observation, action_catalog(env))
        return {"env": env, "agent": agent, "seen": observation, "last": None}

    @staticmethod
    def step(episode):
        """One command of the random agent, and every third one a sentence, which a judge of what was told reads."""
        env = episode["env"]
        command = episode["agent"].act(episode["seen"], episode["last"])
        if env.world.s["steps"] % 3 == 1:
            command = {"action": "say", "text": "The kitchen sink is leaking and the lamp is on."}
        episode["last"] = env.step(**command)
        episode["seen"] = episode["last"]["observation"]
        return digest([episode["seen"], env.world.s, episode["last"]["message"], goal_forms._name_index(env.world.s)])

    def test_together_one_after_the_other_and_from_a_file_they_go_the_same_way(self):
        houses = [dict(seed=3, dwelling="apartment"), dict(seed=4, gen=2)]
        alone = []
        for house in houses:
            episode = self.begin(house)
            alone.append([self.step(episode) for _ in range(self.STEPS)])
        self.assertNotEqual(*alone)
        both = [self.begin(house) for house in houses]
        together = [[], []]
        for n in range(self.STEPS):
            for k, episode in enumerate(both):
                together[k].append(self.step(episode))
                if n == self.STEPS // 2 and k == 0:
                    with tempfile.TemporaryDirectory() as folder:
                        episode["env"].save(str(Path(folder) / "world.json"))
                        episode["env"] = HouseEnv.load(str(Path(folder) / "world.json"))
        self.assertEqual(together, alone)


if __name__ == "__main__":
    unittest.main()
