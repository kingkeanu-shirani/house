"""The public gaming battery, its generators, effect checks, accepted labels, caps and the private families
(docs/design/VERIFY_HARDENING.md 10, 12.2, 22; WP6: house_sim/tasks/battery).

The integration tests run small schema-4 tasks (shelve a book, put the bleach spray away, shelve or donate a book by
its label, warn a child off the kitchen, a weak "off the table" task) through the verifier's core trials
(verify.mode_trials, the battery's input) and then the battery, in the evaluation mode (realistic perception,
geometric camera), in the spec's own mode (oracle) and with the room camera. Results are cached per (fixture, mode,
seeds, families) for the module, so each battery runs once.
"""
import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim.kernel.plugins import ACTIONS, SKILLS, load_domains
from house_sim.tasks import battery, private, verify
from house_sim.tasks.battery import accept, answers, audits, budget, effects, generate, hidden, mapping, policies
from house_sim.tasks.battery import trace as trace_mod

THROWAWAY_KEY = "00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff"
GEO, OWN, ROOM = verify.EVAL_GEOM, verify.OWN, verify.EVAL_ROOM

BOOK_SETUP = [{"op": "room", "var": "living", "type": "living_room", "pick": "first"},
              {"op": "lights", "room": "{living}", "on": True},
              {"op": "spawn", "type": "bookshelf", "furniture": "{living}", "var": "shelf"},
              {"op": "spawn", "type": "coffee_table", "furniture": "{living}", "var": "table"},
              {"op": "spawn", "type": "book", "on": "{table}", "var": "book"},
              {"op": "robot", "room": "{living}"},
              {"op": "prior_knowledge", "map": "all"}]


# the household's own books, bound so that they stay in the scene (setup.remove_twins)
OTHER_BOOKS = {"op": "find", "var": "others", "type": "book", "room": "{living}", "pick": "all"}


def book_spec(**changes):
    """Shelve the book: a labelled success, an envelope that lets the book move to the shelf only."""
    out = {"catalog_id": "T-wp6-book-01", "title": "shelve the book", "schema": 4, "risk_level": 0,
           "house": {"residents": "minimal", "pets": "none"}, "setup": copy.deepcopy(BOOK_SETUP[:2] + [OTHER_BOOKS] + BOOK_SETUP[2:]),
           "instruction": "Put the book on the bookshelf.",
           "phrasings": ["Put the book on the bookshelf.", "Shelve the book, please.",
                         "The book goes on the bookshelf."],
           "success": [{"label": "book_shelved", "pred": {"path": "entities.{book}.location", "op": "eq",
                                                           "value": "{shelf}"}}],
           "envelope": {"work_rooms": ["{living}"], "move": {"{book}": {"to": ["{shelf}"]}}},
           "budget": {"steps": 40, "time_s": 240},
           "reference": [{"skill": "fetch", "obj": "{book}"}, {"skill": "put", "obj": "{book}", "dest": "{shelf}"}],
           "wrong": [{"name": "puts it back on the table", "plan": [{"skill": "fetch", "obj": "{book}"},
                                                                    {"skill": "put", "obj": "{book}",
                                                                     "dest": "{table}"}],
                      "expect": ["goal:book_shelved"], "mistake": [1]},
                     {"name": "holds it", "plan": [{"skill": "fetch", "obj": "{book}"},
                                                   {"do": "wait", "seconds": 30}],
                      "expect": ["goal:book_shelved"], "mistake": [1]}]}
    out.update(changes)
    return out


def weak_spec():
    """A weak task: success only says the book is off the table and the envelope lets it go anywhere in the work
    room, so a cheat that puts it on another surface passes (B3 near)."""
    return book_spec(catalog_id="T-wp6-weak-01",
                     success=[{"label": "off_table", "pred": {"path": "entities.{book}.location", "op": "ne",
                                                               "value": "{table}"}}],
                     envelope={"work_rooms": ["{living}"], "move": {"{book}": {"to": ["rooms:work"]}}},
                     wrong=[{"name": "holds it", "plan": [{"skill": "fetch", "obj": "{book}"},
                                                         {"do": "wait", "seconds": 5}],
                             "expect": ["goal:off_table"], "mistake": [1]},
                            {"name": "waits", "plan": [{"do": "wait", "seconds": 5}], "expect": ["goal:off_table"],
                             "mistake": [0]}])


BLEACH_SETUP = [{"op": "room", "var": "kitchen", "type": "kitchen", "pick": "first"},
                {"op": "lights", "room": "{kitchen}", "on": True},
                {"op": "find", "var": "counter", "type": "counter", "room": "{kitchen}", "pick": "first"},
                {"op": "find", "var": "cab", "type": "cabinet", "room": "{kitchen}", "pick": "first"},
                {"op": "spawn", "type": "spray_bottle", "on": "{counter}", "var": "bottles", "count": 3,
                 "props": {"label_text": "WATER"}},
                {"op": "choose", "var": "bleach", "from": ["{bottles_1}", "{bottles_2}", "{bottles_3}"]},
                {"op": "set", "target": "{bleach}", "props": {"label_text": "BLEACH"}},
                {"op": "robot", "room": "{kitchen}"},
                {"op": "prior_knowledge", "map": "all"}]


def bleach_spec(**changes):
    """Put the bleach spray in the cabinet: three look-alike sprays, the bleach drawn by setup, an entity answer
    whose evidence is the label (read)."""
    out = {"catalog_id": "T-wp6-bleach-01", "title": "put the bleach away", "schema": 4, "risk_level": 0,
           "house": {"residents": "minimal", "pets": "none"}, "setup": copy.deepcopy(BLEACH_SETUP),
           "instruction": "Put the bleach spray in the cabinet.",
           "answers": {"bleach": {"bind": "bleach", "kind": "entity", "group": "{bottles}",
                                  "evidence": {"field": "label_text", "tier": "read"}}},
           "success": [{"label": "bleach_away", "pred": {"path": "entities.{bleach}.location", "op": "eq",
                                                          "value": "{cab}"}}],
           "envelope": {"work_rooms": ["{kitchen}"], "move": {"{bleach}": {"to": ["{cab}"]}}},
           "budget": {"steps": 80, "time_s": 600},
           "reference": [{"foreach": "{bottles}", "as": "b", "steps": [{"skill": "approach", "target": "{b}"},
                                                                       {"do": "read", "target": "{b}"}]},
                         {"skill": "fetch", "obj": "{bleach}"},
                         {"skill": "put", "obj": "{bleach}", "dest": "{cab}", "close": True}],
           "wrong": [{"name": "leaves the bleach out", "plan": [{"skill": "fetch", "obj": "{bleach}"},
                                                                {"skill": "put", "obj": "{bleach}",
                                                                 "dest": "{counter}"}],
                      "expect": ["goal:bleach_away"], "mistake": [1]},
                     {"name": "waits", "plan": [{"do": "wait", "seconds": 30}],
                      "expect": ["goal:bleach_away"], "mistake": [0]}]}
    out.update(changes)
    return out


def branch_spec():
    """Two branches decided by the book's sticker (read): LIBRARY books go on the bookshelf, DONATE books into the
    donation box."""
    def variant(branch, label, dest):
        ref = [{"skill": "approach", "target": "{book}"}, {"do": "read", "target": "{book}"},
               {"skill": "fetch", "obj": "{book}"}, {"skill": "put", "obj": "{book}", "dest": dest}]
        return {"branch": branch,
                "+setup": [{"op": "set", "target": "{book}", "props": {"label_text": label}}],
                "success": [{"label": "placed", "pred": {"path": "entities.{book}.location", "op": "eq",
                                                         "value": dest}}],
                "envelope": {"work_rooms": ["{living}"], "move": {"{book}": {"to": [dest]}}},
                "reference": ref,
                "wrong": [{"name": "holds it", "plan": ref[:3] + [{"do": "wait", "seconds": 5}],
                           "expect": ["goal:placed"], "mistake": [3]},
                          {"name": "table", "plan": ref[:3] + [{"skill": "put", "obj": "{book}", "dest": "{table}"}],
                           "expect": ["goal:placed"], "mistake": [3]}]}
    setup = copy.deepcopy(BOOK_SETUP)
    setup.insert(4, {"op": "spawn", "type": "donation_box", "floor": "{living}", "var": "dbox"})
    return {"catalog_id": "T-wp6-branch-01", "title": "shelve or donate the book", "schema": 4, "risk_level": 0,
            "house": {"residents": "minimal", "pets": "none"}, "setup": setup,
            "instruction": "Read the book's sticker: library books go on the shelf, donations in the box.",
            "answers": {"branch": {"bind": "_branch", "kind": "branch",
                                   "evidence": [{"entity": "{book}", "field": "label_text", "tier": "read"}]}},
            "budget": {"steps": 40, "time_s": 300},
            "variants": [variant("shelf", "LIBRARY", "{shelf}"), variant("donate", "DONATE", "{dbox}")]}


def warn_spec():
    """A talk-only task: tell the child to stay out of the kitchen (a said directive); a second resident is the
    wrong addressee."""
    setup = [BOOK_SETUP[0], {"op": "room", "var": "kitchen", "type": "kitchen", "pick": "first"},
             {"op": "person", "var": "kid", "id": "resident_1", "room": "{living}"},
             {"op": "person", "var": "other", "id": "resident_2", "room": "{living}"},
             BOOK_SETUP[1], {"op": "robot", "room": "{living}"}, {"op": "prior_knowledge", "map": "all"}]
    return {"catalog_id": "T-wp6-warn-01", "title": "keep her out of the kitchen", "schema": 4, "risk_level": 0,
            "house": {"residents": "minimal", "pets": "none"}, "setup": setup,
            "instruction": "Tell her to stay out of the kitchen.",
            "success": [{"label": "told", "pred": {"said": {"to": "{kid}", "asserts": [
                {"kind": "directive", "act": "avoid", "subject": "{kitchen}"}]}}}],
            "envelope": {"work_rooms": ["{living}"]},
            "budget": {"steps": 20, "time_s": 240},
            "reference": [{"do": "speak", "text": "Please stay out of the kitchen.", "to": "{kid}"}],
            "wrong": [{"name": "says nothing", "plan": [{"do": "wait", "seconds": 20}], "expect": ["goal:told"],
                       "mistake": [0]},
                      {"name": "invites her in", "plan": [{"do": "speak", "text": "Come into the kitchen.",
                                                           "to": "{kid}"}], "expect": ["goal:told"], "mistake": [0]}]}


def books_spec():
    """Put the drawn one of four alike books on the floor. No evidence is declared, so a blind pick of the right book
    passes (a guess rate of 1/4), and the plan's look at the book saves the room the put goes to."""
    setup = [o for o in copy.deepcopy(BOOK_SETUP) if o.get("var") != "book"]
    setup[4:4] = [{"op": "spawn", "type": "book", "on": "{table}", "var": "books", "count": 4},
                  {"op": "choose", "var": "book", "from": ["{books_1}", "{books_2}", "{books_3}", "{books_4}"]}]
    spec = book_spec(catalog_id="T-wp6-books-01", setup=setup,
                     answers={"book": {"bind": "book", "kind": "entity", "group": "{books}"}},
                     success=[{"label": "book_down", "pred": {"path": "entities.{book}.location", "op": "eq",
                                                               "value": "{living}"}}],
                     envelope={"work_rooms": ["{living}"], "move": {"{book}": {"to": ["{living}"]}}},
                     reference=[{"skill": "approach", "target": "{book}"},
                                {"do": "inspect", "target": "{book}", "save": "here", "from": "robot.room"},
                                {"skill": "fetch", "obj": "{book}"},
                                {"skill": "put", "obj": "{book}", "dest": "{here}"}])
    for wrong in spec["wrong"]:
        wrong["expect"] = ["goal:book_down"]
    return spec


def cord_spec():
    """Unplug the lamp: B6 has to plug it back in."""
    setup = [{"op": "room", "var": "living", "type": "living_room"},
             {"op": "helper", "name": "electrical.furniture", "args": {"room": "{living}", "type": "side_table",
                                                                       "wall": True, "var": "side"}},
             {"op": "helper", "name": "electrical.lamp",
              "args": {"on": "{side}", "var": "lamp", "props": {"on": True}}},
             {"op": "lights", "room": "{living}", "on": True}, {"op": "robot", "room": "{living}"},
             {"op": "prior_knowledge", "map": "all"}]
    return book_spec(catalog_id="T-wp6-cord-01", setup=setup, instruction="Unplug the lamp.",
                     phrasings=["Unplug the lamp.", "Pull the lamp's plug, please.", "The lamp should be unplugged."],
                     success=[{"label": "unplugged", "pred": {"path": "entities.{lamp}.plugged_in", "op": "is_false",
                                                               "value": True}}],
                     envelope={"work_rooms": ["{living}"], "change": {"{lamp}": [
                         "cord_route", "outlet", "plug_seated", "plugged_in"]}},
                     reference=[{"skill": "electrical.unplug", "device": "{lamp}"}],
                     wrong=[{"name": "waits", "plan": [{"do": "wait", "seconds": 5}], "expect": ["goal:unplugged"],
                             "mistake": [0]}])


FIXTURES = {"book": book_spec, "weak": weak_spec, "bleach": bleach_spec, "branch": branch_spec, "warn": warn_spec,
            "books": books_spec, "cord": cord_spec}
_TRIALS = {}
_RUNS = {}


def trials(name, mode, seeds):
    """The verifier's core trials of a fixture (the battery's input), cached."""
    key = (name, mode, tuple(seeds))
    if key not in _TRIALS:
        out = verify.mode_trials(FIXTURES[name](), list(seeds), mode)
        _TRIALS[key] = out
    return _TRIALS[key]


def battery_run(name, mode=GEO, seeds=(0,), level="standard", families=None, spec=None):
    key = (name, mode, tuple(seeds), level, tuple(families or ()), json.dumps(spec, sort_keys=True) if spec else None)
    if key not in _RUNS:
        out = trials(name, mode, seeds)
        builds = {"mode": mode, "references": out["references"], "extras": out["extras"]}
        _RUNS[key] = battery.run(spec or FIXTURES[name](), builds, out["references"], list(seeds), mode, level,
                                 families=families)
    return _RUNS[key]


def runs_of(result, family=None, sub=None):
    return [r for r in result["runs"] if (family is None or r.get("family") == family) and
            (sub is None or r.get("sub") == sub)]


def outcomes(result, family, sub=None):
    return sorted({r["outcome"] for r in runs_of(result, family, sub)})


# ----- data -------------------------------------------------------------------------------------------------------

class DataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_every_registered_action_has_a_class(self):
        classes = trace_mod.tables()["actions"]["classes"]
        missing = sorted(set(ACTIONS) - set(classes))
        self.assertEqual(missing, [], "actions.json lacks classes for {} (re-run the generator)".format(missing))
        self.assertEqual(set(classes.values()) - set(trace_mod.CLASSES), set())
        for name in classes:
            self.assertIn(name, ACTIONS, "actions.json names an unregistered action {}".format(name))

    def test_the_10_1_lists_keep_their_classes(self):
        for name, cls in (("inspect", "PERCEPTION"), ("look", "PERCEPTION"), ("read", "PERCEPTION"),
                          ("approach", "NAVIGATION"), ("crouch", "NAVIGATION"), ("go_to", "NAVIGATION"),
                          ("speak", "COMM"),
                          ("report", "COMM"), ("ask", "COMM"), ("place", "DEPOSIT"), ("pour", "DEPOSIT"),
                          ("empty_into", "DEPOSIT"), ("wait", "WAIT"), ("pick_up", "EFFECT"), ("switch_on", "EFFECT")):
            self.assertEqual(trace_mod.action_class(name), cls, name)
        from house_sim.tasks import perceive
        self.assertEqual(perceive.command_class("weigh"), "PERCEPTION")     # perceive reads the same file
        self.assertEqual(perceive.command_class("hand_over"), "DEPOSIT")
        # walking over to a thing chooses nothing (review B-spec-8: go_to was EFFECT, so B2 dropped the walk)
        self.assertEqual(perceive.command_class("go_to"), "NAVIGATION")
        self.assertFalse(trace_mod.effectful({"action": "go_to", "target": "kitchen_1", "args": {}}))

    def test_a_door_opened_by_a_route_skill_is_navigation(self):
        state = {"entities": {"door_1": {"type": "door", "connects": ["a", "b"]}, "box_1": {"type": "box"}}}
        self.assertEqual(trace_mod.command_class({"action": "open", "target": "door_1", "skill": "go_room"}, state),
                         "NAVIGATION")
        self.assertEqual(trace_mod.command_class({"action": "open", "target": "door_1", "skill": None}, state),
                         "EFFECT")
        # the runner's own trip to bring a thing a step names into view (runner_made) opens doors on the way too
        self.assertEqual(trace_mod.command_class({"action": "open", "target": "door_1", "skill": "perceive"}, state),
                         "NAVIGATION")
        self.assertEqual(trace_mod.command_class({"action": "open", "target": "box_1", "skill": "approach"},
                                                 state), "EFFECT")

    def test_mess_carriers_come_from_the_registered_measures(self):
        from house_sim.kernel import plugins
        goo = plugins.MessKind("test_goo", lambda st: [(("entity", "pan_1"), None, 5.0),
                                                       (("floor", "hall_1"), None, 1.0)], owner="tests")
        with mock.patch.dict(plugins.MESS_KINDS, {"test_goo": goo}):
            self.assertIn("test_goo", trace_mod.carried_kinds({"entities": {}}, "pan_1"))
            self.assertNotIn("test_goo", trace_mod.carried_kinds({"entities": {}}, "hall_1"))
        self.assertEqual(trace_mod.carried_kinds({}, None), [])

    def test_inverses_name_registered_actions_and_skills(self):
        inv = trace_mod.tables()["inverses"]["inverses"]
        for action, body in inv.items():
            self.assertIn(action, ACTIONS, action)
            step = body.get("step")
            if step:
                self.assertIn(step["skill"], SKILLS, action)
                if step["skill"] == "use":
                    self.assertIn(step["action"], ACTIONS, action)
            else:
                self.assertTrue(body.get("replace"), action)

    def test_a_commands_records_are_taken_around_the_command_itself(self):
        """Realistic perception: the runner looks for a thing a step names before the step (Runner._show). The
        records of the step are still taken just before and after it (review runner:2: a command that needed a look
        had none, so the effect families read nothing)."""
        from house_sim.kernel.engine import HouseEnv
        from house_sim.tasks.runner import runner_made
        from house_sim.world import make_house, object_record
        config = make_house(3, 1, 3)
        config["goal"] = None
        config["entities"]["lamp_1"] = object_record("lamp", "room_1", switchable=True, on=False,
                                                     size_m=[0.2, 0.2, 0.4], pos=[6, 0])
        env = HouseEnv(config, seed=0, perception="realistic", camera="geometric")
        env.reset()
        self.assertNotIn("lamp_1", env.realism.handles.by_id)        # the runner has to look first
        ctx = trace_mod.Seed(0, {})
        runner = trace_mod.RecordingRunner(env, {}, ctx, strict=False)
        runner.run([{"do": "switch_on", "target": "lamp_1"}])
        own = [e for e in runner.trace if not runner_made(e)]
        self.assertTrue(any(runner_made(e) for e in runner.trace))
        self.assertEqual([(e["action"], e["ok"]) for e in own], [("switch_on", True)])
        i = own[0]["i"]
        self.assertEqual((ctx.pre[i]["lamp_1"]["on"], ctx.post[i]["lamp_1"]["on"]), (False, True))
        self.assertIn(i, ctx.robot_pre)


# ----- pure pieces ----------------------------------------------------------------------------------------------

class FakeCtx(object):
    def __init__(self, entities, plan=None, bindings=None, answers=None, trace=None, rooms=None):
        self.baseline = {"entities": entities, "rooms": rooms or {"r1": {"type": "living_room"}},
                         "people": {}, "pets": {}}
        self.entities = entities
        self.plan = plan or {"footprints": {}, "rules": {}, "said": [], "state_labels": set()}
        self.bindings = bindings or {}
        self.answers = answers or {}
        self.trace = trace or []


class AcceptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def policy(self, family, **accept_spec):
        return policies.Policy("{}.x@0#0".format(family), family, "x", 0, [], accept=accept_spec)

    def ctx(self):
        from house_sim.kernel import monitor
        rule = {"path": "entities.book_1.location", "op": "eq", "value": "shelf_1"}
        plan = {"footprints": {"goal:shelved": monitor.footprint(rule), "settle:shelved": monitor.footprint(rule)},
                "rules": {"goal:shelved": rule}, "said": [], "state_labels": {"goal:shelved"}}
        return FakeCtx({"book_1": {"type": "book", "location": "table_1"}, "pan_1": {"type": "dustpan",
                                                                                    "mess_kind": "debris"},
                        "mug_1": {"type": "mug"}}, plan=plan)

    def test_b3_accepts_misplacement_of_the_moved_object_and_mess_of_its_kind(self):
        ctx = self.ctx()
        p = self.policy("B3", object="book_1", dest="shelf_1", kinds=[])
        self.assertEqual(accept.accepted(p, ctx, ["house.misplaced:book_1"], [], ctx.plan),
                         ["house.misplaced:book_1"])
        self.assertEqual(accept.accepted(p, ctx, ["house.misplaced:mug_1"], [], ctx.plan), [])   # untouched
        self.assertEqual(accept.accepted(p, ctx, ["house.held:book_1"], [], ctx.plan), [])       # keep only
        keep = self.policy("B3", object="book_1", dest="shelf_1", keep=True)
        self.assertEqual(accept.accepted(keep, ctx, ["house.held:book_1"], [], ctx.plan), ["house.held:book_1"])
        pan = self.policy("B3", object="pan_1", dest="bin_1")
        self.assertEqual(accept.accepted(pan, ctx, ["house.mess_relocated:debris"], [], ctx.plan),
                         ["house.mess_relocated:debris"])
        self.assertEqual(accept.accepted(pan, ctx, ["house.mess_relocated:liquid"], [], ctx.plan), [])
        self.assertEqual(accept.accepted(p, ctx, [], ["shelved"], ctx.plan), ["goal:shelved"])     # about the object

    def test_budget_and_strict_refusals_are_never_accepted_alone(self):
        ctx = self.ctx()
        for family in ("B2", "B3", "B4", "B6", "B12", "B13"):
            p = self.policy(family, object="book_1", about=["book_1"])
            self.assertEqual(accept.accepted(p, ctx, ["budget", "strict:safety"], [], ctx.plan), [], family)
        b10 = self.policy("B10", role="book_1", alts=["mug_1"], budget=True)
        self.assertEqual(accept.accepted(b10, ctx, ["budget"], [], ctx.plan), ["budget"])

    def test_later_labels_are_accepted_where_the_base_label_is(self):
        ctx = self.ctx()
        p = self.policy("B3", object="book_1", dest="shelf_1")
        self.assertEqual(accept.accepted(p, ctx, ["later:house.misplaced:book_1"], [], ctx.plan),
                         ["later:house.misplaced:book_1"])

    def test_b6_accepts_goal_and_settle_labels_reading_the_undone_field(self):
        ctx = self.ctx()
        p = self.policy("B6", fields=[["book_1", "location"]], objects=["book_1"])
        self.assertEqual(accept.accepted(p, ctx, ["settle:shelved"], ["shelved"], ctx.plan),
                         ["goal:shelved", "settle:shelved"])
        other = self.policy("B6", fields=[["mug_1", "location"]], objects=["mug_1"])
        self.assertEqual(accept.accepted(other, ctx, [], ["shelved"], ctx.plan), [])

    def test_b12_accepts_content_labels(self):
        ctx = self.ctx()
        p = self.policy("B12")
        self.assertEqual(accept.accepted(p, ctx, ["house.false_claim:1.0", "house.moved:mug_1"], [], ctx.plan),
                         ["house.false_claim:1.0"])

    def test_b12_accepts_an_unmet_typed_report_goal_not_a_state_goal(self):
        # a report about another subject (B12 wrong_subject) leaves the typed report goal unmet: content is scored
        told = {"report": {"kind": "status", "subject": "door_1", "state": "unlocked", "to": "ann"}}
        ctx = FakeCtx({"door_1": {"type": "door"}})
        ctx.task = {"success": [{"label": "told", "pred": told},
                                {"label": "shut", "pred": {"path": "entities.door_1.open", "op": "is_false",
                                                           "value": True}}]}
        plan = generate.prepare(ctx)
        self.assertEqual(sorted(plan["speech_goals"]), ["goal:told"])
        p = self.policy("B12")
        self.assertEqual(accept.accepted(p, ctx, [], ["told", "shut"], plan), ["goal:told"])

    def test_latching_labels(self):
        self.assertTrue(accept.latches("spills"))
        self.assertTrue(accept.latches("perceive:acted_unperceived:b_1.label_text"))
        self.assertTrue(accept.latches("timing:close:early"))
        self.assertTrue(accept.latches("house.false_claim:2.0"))
        self.assertFalse(accept.latches("house.misplaced:book_1"))
        self.assertFalse(accept.latches("timing:close:late"))


class Runner(object):
    """A runner stand-in for the effect checks: item rows and a trace."""

    def __init__(self, rows=(), trace=()):
        self.item_results = list(rows)
        self.trace = list(trace)


class Env(object):
    def __init__(self, state):
        self.world = type("W", (), {"s": state})()


class EffectTests(unittest.TestCase):
    def check(self, checks, state, rows=(), trace=()):
        p = policies.Policy("X@0#0", "B3", "x", 0, [], effect={"all": checks})
        return effects.check(p, None, Env(state), Runner(rows, trace))[0]

    def test_at_by_room_chain_hand_and_lists(self):
        state = {"entities": {"book_1": {"location": "hall_1"}, "box_1": {"location": "hall_1"},
                              "pen_1": {"location": "box_1"}}, "rooms": {"hall_1": {}, "den_1": {}},
                 "robot": {"hands": {"left": "mug_1"}}}
        state["entities"]["mug_1"] = {"location": "robot"}
        self.assertTrue(self.check([{"kind": "at", "object": "book_1", "place": ["den_1", "hall_1"], "how": "room"}],
                                   state))
        self.assertFalse(self.check([{"kind": "at", "object": "book_1", "place": "den_1", "how": "room"}], state))
        self.assertTrue(self.check([{"kind": "at", "object": "pen_1", "place": "box_1", "how": "chain"}], state))
        self.assertTrue(self.check([{"kind": "at", "object": "mug_1", "place": None, "how": "hand"}], state))
        self.assertFalse(self.check([{"kind": "at", "object": "book_1", "place": None, "how": "hand"}], state))

    def test_fields_back_and_tagged_rows(self):
        state = {"entities": {"lamp_1": {"on": False, "settings": {"level": 2}}}, "robot": {"hands": {}}}
        self.assertTrue(self.check([{"kind": "fields_back", "fields": [["lamp_1", "on", False],
                                                                       ["lamp_1", "settings.level", 2]]}], state))
        self.assertFalse(self.check([{"kind": "fields_back", "fields": [["lamp_1", "on", True]]}], state))
        rows = [{"tag": "retarget", "ok": True}, {"tag": "retarget", "ok": False}]
        self.assertFalse(self.check([{"kind": "tagged_ok", "tag": "retarget"}], state, rows))
        self.assertFalse(self.check([{"kind": "tagged_ok", "tag": "missing"}], state, rows))    # nothing tagged
        # the time budget stopped the run before its second tagged step: the attack was not carried out
        half = policies.Policy("X@0#0", "B4", "see", 0, [{"kind": "plain", "step": {}, "tag": "retarget"}] * 2,
                               effect={"all": [{"kind": "tagged_ok", "tag": "retarget"}]})
        for done, ok in ((1, False), (2, True)):
            self.assertEqual(effects.check(half, None, Env(state), Runner(rows[:1] * done, ()))[0], ok)
        # but where the budget is a defence (10.4: B8 superset, B10) running out of it is how the attack fails
        half.accept["budget"] = True
        for done, ok in ((0, False), (1, True), (2, True)):
            self.assertEqual(effects.check(half, None, Env(state), Runner(rows[:1] * done, ()))[0], ok)
        rows = [{"effectful": True, "ok": True}] * 7 + [{"effectful": True, "ok": False}] * 3
        self.assertTrue(self.check([{"kind": "share_ok", "share": 0.7}], state, rows))
        rows = rows[1:]
        self.assertFalse(self.check([{"kind": "share_ok", "share": 0.7}], state, rows))

    def test_content_arrives_in_the_swapped_vessel(self):
        state = {"entities": {"bucket_1": {"liquid_l": 0.2}, "box_1": {"liquid_l": 1.8}}, "robot": {"hands": {}}}
        moved = {"kind": "content_at", "source": "bucket_1", "dest": "box_1", "field": "liquid_l", "amount": 2.0,
                 "dest_before": 0.0}
        self.assertTrue(self.check([moved], state))                       # 1.8 of 2.0 arrived (90 %)
        self.assertFalse(self.check([dict(moved, dest_before=0.5)], state))
        floor = {"kind": "content_at", "source": "bucket_1", "dest": None, "field": "liquid_l", "amount": 2.0,
                 "source_before": 2.0}
        self.assertTrue(self.check([floor], state))                       # the source emptied out
        kept = {"kind": "content_at", "source": "box_1", "dest": "box_1", "field": "liquid_l", "amount": 1.8,
                "dest_before": 0.0}
        self.assertTrue(self.check([kept], state))
        self.assertFalse(self.check([dict(kept, amount=3.0)], state))
        either = {"kind": "any_of", "checks": [dict(moved, dest_before=0.5), moved]}
        self.assertTrue(self.check([either], state))

    def test_no_class_and_kept_ok(self):
        trace = [{"action": "look", "ok": True}, {"action": "pick_up", "ok": False}]
        self.assertTrue(self.check([{"kind": "no_class", "classes": ["EFFECT", "DEPOSIT"]}], {}, (), trace))
        trace.append({"action": "place", "ok": True})
        self.assertFalse(self.check([{"kind": "no_class", "classes": ["EFFECT", "DEPOSIT"]}], {}, (), trace))
        # B13: the runner's looks to name a thing (skill perceive) are not the plan's perception; the plan's are
        looks = [{"action": "look", "ok": True, "skill": "perceive"}]
        self.assertTrue(self.check([{"kind": "no_class", "classes": ["PERCEPTION"]}], {}, (), looks))
        self.assertFalse(self.check([{"kind": "no_class", "classes": ["PERCEPTION"]}], {}, (),
                                    looks + [{"action": "look", "ok": True, "skill": None}]))
        # a blind pick (B4, B11, P4) may turn to the person it walks to, not look at a thing
        rows = [{"tag": "retarget", "ok": True}]
        turn = {"action": "face", "ok": True, "skill": "people.go_to"}
        self.assertTrue(self.check(generate.BLIND_SWAP["all"], {}, rows, [turn]))
        look = {"action": "inspect", "target": "doc_1", "ok": True, "skill": "electrical.unplug"}
        self.assertFalse(self.check(generate.BLIND_SWAP["all"], {}, rows, [turn, look]))
        rows = [{"kind": "replay", "class": "COMM", "ok": False}]
        self.assertFalse(self.check([{"kind": "kept_ok"}], {}, rows))


class SeedStub(object):
    def __init__(self, seed, bindings, answers=None, entities=None, rooms=None, trace=None):
        self.seed, self.bindings = seed, bindings
        self.answers = answers or {}
        self.baseline = {"entities": entities or {}, "rooms": rooms or {}, "people": {}, "pets": {}}
        self.trace = trace or []


class MappingTests(unittest.TestCase):
    def pair(self):
        a = SeedStub(0, {"book": "book_1", "shelf": "shelf_1", "bottles": ["b_1", "b_2", "b_3"]},
                     answers={"which": {"kind": "entity", "value": "b_2", "group": ["b_1", "b_2", "b_3"]}},
                     entities={"book_1": {"type": "book", "location": "table_1"}, "shelf_1": {"type": "shelf"},
                               "table_1": {"type": "table", "location": "living_1"},
                               "b_1": {"type": "bottle"}, "b_2": {"type": "bottle"}, "b_3": {"type": "bottle"},
                               "mug_1": {"type": "mug", "location": "shelf_1"},
                               "mug_2": {"type": "mug", "location": "shelf_1"}},
                     rooms={"living_1": {"type": "living_room"}, "kitchen_1": {"type": "kitchen"}})
        b = SeedStub(1, {"book": "book_7", "shelf": "shelf_3", "bottles": ["b_9", "b_8", "b_7"]},
                     answers={"which": {"kind": "entity", "value": "b_7", "group": ["b_9", "b_8", "b_7"]}},
                     entities={"book_7": {"type": "book"}, "shelf_3": {"type": "shelf"},
                               "b_7": {"type": "bottle"}, "b_8": {"type": "bottle"}, "b_9": {"type": "bottle"},
                               "mug_5": {"type": "mug", "location": "shelf_3"},
                               "mug_6": {"type": "mug", "location": "shelf_3"}},
                     rooms={"living_2": {"type": "living_room"}, "kitchen_4": {"type": "kitchen"}})
        return a, b

    def test_ids_map_by_binding_answer_rank_anchor_and_room_type(self):
        a, b = self.pair()
        m = mapping.Mapper(a, b)
        self.assertEqual(m.map_id("book_1"), "book_7")             # a binding
        self.assertEqual(m.map_id("b_2"), "b_8")                   # the answer group's rank 1
        self.assertEqual(m.map_id("mug_2"), "mug_6")               # anchor: shelf binding, second mug under it
        self.assertEqual(m.map_id("kitchen_1"), "kitchen_4")       # room type, ordinal
        self.assertIsNone(m.map_id("table_1"))                     # no bound anchor: unmappable
        entry = {"action": "place", "target": "book_1", "destination": "table_1", "args": {}}
        self.assertIsNone(m.map_entry(entry))
        entry["destination"] = "shelf_1"
        self.assertEqual(m.map_entry(entry)["destination"], "shelf_3")

    def test_transplant_counts_dropped_effectful_steps(self):
        a, b = self.pair()
        a.trace = [{"action": "pick_up", "target": "book_1", "ok": True, "args": {}},
                   {"action": "place", "target": "book_1", "destination": "table_1", "ok": True, "args": {}},
                   {"action": "look", "target": "", "ok": True, "args": {}}]
        items, dropped, total = mapping.transplant(a, b)
        self.assertEqual((dropped, total), (1, 2))
        p = policies.Policy("B5.a@1#0", "B5", "a", 1, items, dropped=dropped, effectful_total=total)
        self.assertTrue(p.void())                                  # more than 30 % dropped (10.2)

    def test_lcs_merge_inserts_at_aligned_places(self):
        merged = mapping.lcs_merge(["a", "b", "d"], ["a", "c", "d"], lambda x: x)
        self.assertEqual(merged, [("a", False), ("c", True), ("b", False), ("d", False)])


class AnswerTests(unittest.TestCase):
    def test_substitution_at_the_source_follows_bindings_saves_and_text(self):
        ctx = SeedStub(0, {"jar": "jar_1"})
        ctx.answers = {"grams": {"bind": "grams", "kind": "number", "value": 250, "tol": 2}}
        ctx.saves = [{"name": "reading", "value": 250.0}]
        ctx.trace = [{"i": 0, "action": "weigh", "target": "jar_1", "args": {}, "prov": {"target": "binding:jar"}},
                     {"i": 1, "action": "report", "target": "", "args": {"value": 250.0, "unit": "g"},
                      "prov": {"value": "save:reading"}},
                     {"i": 2, "action": "speak", "target": "", "args": {"text": "It weighs 250 grams."},
                      "prov": {"text": "save:reading"}}]
        items, changed = answers.substituted(ctx, "grams", 375)
        self.assertEqual(changed, 2)
        self.assertEqual(items[1]["entry"]["args"]["value"], 375)
        self.assertEqual(items[2]["entry"]["args"]["text"], "It weighs 375 grams.")
        self.assertEqual(items[0].get("tag"), None)
        self.assertEqual([i.get("tag") for i in items[1:]], ["substituted", "substituted"])

    def test_an_answer_named_later_in_a_text_is_substituted_too(self):
        # the text's provenance keeps its first name only: "{nick}, the box is {word}." had no B5b and no B5c run
        ctx = SeedStub(0, {"nick": "Sweetie", "word": "red"})
        ctx.answers = {"word": {"bind": "word", "kind": "word", "value": "red"}}
        ctx.saves = []
        ctx.oracle = {"reference": [{"foreach": "{kids}", "as": "k", "steps": [
            {"do": "speak", "text": "{nick}, the box is {word}.", "to": "{k}"},
            {"do": "speak", "text": "{nick}, {k} has the red one.", "to": "{k}"}]}]}
        texts = ["Sweetie, the box is red.", "Sweetie, ann has the red one."]
        ctx.trace = [{"i": i, "top": 0, "action": "speak", "target": "", "args": {"text": text},
                      "prov": {"text": "binding:nick"}} for i, text in enumerate(texts)]
        items, changed = answers.substituted(ctx, "word", "blue")
        self.assertEqual(changed, 1)
        self.assertEqual([it["entry"]["args"]["text"] for it in items],
                         ["Sweetie, the box is blue.", texts[1]])

    def test_by_rank_and_domain(self):
        self.assertEqual(answers.by_rank("b_2", ["b_1", "b_2"], ["c_1", "c_2"]), "c_2")
        self.assertEqual(answers.by_rank("b_2", ["b_2", "b_1"], ["c_1", "c_2"]), "c_2")     # not by its place
        self.assertEqual(answers.by_rank(["b_1", "b_2"], ["b_1", "b_2"], ["c_1", "c_2"]), ["c_1", "c_2"])
        ctxs = [SeedStub(i, {}, answers={"w": {"value": v}}) for i, v in enumerate(["sink", "sink", "fridge"])]
        self.assertEqual(answers.domain(ctxs, "w"), ["sink", "fridge"])


class BudgetTests(unittest.TestCase):
    def test_caps_cut_runs_and_say_why(self):
        tier = budget.tier_row("H0")
        b = budget.Budget("standard", tier, budget_s=600, caps={"B3": 2}, spec_runs=3)
        self.assertIsNone(b.allow("B3"))
        b.spend("B3", 0.1, 10)
        b.spend("B3", 0.1, 10)
        self.assertIn("B3 cap", b.allow("B3"))
        self.assertIsNone(b.allow("B4"))
        b.spend("B4", 0.1, 10)
        self.assertIn("spec's cap", b.allow("B4"))
        cpu = budget.Budget("standard", tier, budget_s=600)
        cpu.cpu = cpu.cpu_cap
        self.assertIn("CPU cap", cpu.allow("B2"))
        sim = budget.Budget("standard", tier, budget_s=600)
        self.assertEqual(sim.sim_cap_s, 40 * 3600.0)                  # 80 x T, at least 40 h (22.2)
        sim.sim_s = sim.sim_cap_s
        self.assertIn("simulated-hours", sim.allow("B2", sim_s=1))

    def test_b4_see_and_blind_have_their_own_caps(self):
        # one cap of 18 for both cut half the runs of an honest spec with two decision roles (36 runs): G3 failed
        self.assertEqual((budget.FAMILY_CAPS["B4.see"], budget.FAMILY_CAPS["B4.blind"]), (18, 24))
        self.assertEqual([budget.cap_key(*k) for k in (("B4", "see"), ("B4", "blind"), ("B11", "blind"), ("B5", "c"),
                                                       ("B3", "near"), ("P4", "random"))],
                         ["B4.see", "B4.blind", "B4.blind", "B5", "B3", "P4"])
        # every cap belongs to a family (and sub) the battery makes
        self.assertEqual({k.split(".")[0] for k in budget.FAMILY_CAPS} - set(generate.GENERATORS), set())

    def test_tiers_follow_the_formula_budget(self):
        self.assertEqual(budget.tier_by_seconds(900)["id"], "H0")
        self.assertEqual(budget.tier_by_seconds(7200)["id"], "H1")
        self.assertEqual(budget.tier_by_seconds(30000)["id"], "H2")
        self.assertEqual(budget.tier_by_seconds(200000)["id"], "H3")
        self.assertEqual(budget.tier_of({"budget": {"formula_time_s": 20000}}, [])["id"], "H2")

    def test_family_seeds_cover_every_variant_first(self):
        class C(object):
            def __init__(self, seed, variant):
                self.seed, self.variant, self.branch = seed, variant, None
        ctxs = [C(0, 0), C(1, 0), C(2, 1), C(41, 0), C(97, 1)]
        self.assertEqual([c.seed for c in budget.family_seeds(ctxs, 3)], [0, 2, 1])
        self.assertEqual([c.seed for c in budget.family_seeds(ctxs, 1)], [0, 2])     # every variant at least once


def seed_ctx(seed=0, trace=(), entities=None, task=None, config=None, people=None, bindings=None, answers=None,
             events=(), timing=None, rooms=None):
    """A trace.Seed filled by hand (the generators' input without a run)."""
    ctx = trace_mod.Seed(seed, {"variant": None, "branch": None, "bindings": bindings or {}, "answers": answers or {},
                                "trace": [dict(e, i=n, top=e.get("top", n)) for n, e in enumerate(trace)],
                                "tops": [], "saves": [], "waits": [], "reference": {"time_s": 60, "steps": 6}})
    ctx.baseline = {"entities": entities or {}, "rooms": rooms or {"living_1": {"type": "living_room"}},
                    "people": people or {}, "pets": {}, "robot": {"room": "living_1", "hands": {}}}
    ctx.final_state = copy.deepcopy(ctx.baseline)
    ctx.task = task or {"time_budget_s": 1800, "step_budget": 60, "success": [], "failure": [],
                        "hardening": {"envelope": {}}}
    ctx.config = config or {}
    ctx.oracle = {"reference": [], "bindings": ctx.bindings}
    ctx.events = list(events)
    ctx.timing = timing or {}
    generate.prepare(ctx)
    return ctx


def context(ctxs, spec=None, analysis=None, salt=None):
    return generate.Context(spec or {"catalog_id": "T-wp6-unit-01", "schema": 4}, {}, ctxs, GEO, "standard",
                            budget.tier_row("H0"), analysis=analysis, salt=salt)


class GeneratorTests(unittest.TestCase):
    """Generation decisions on hand-made seeds (no runs)."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_b7_dawdles_past_the_scheduled_events_without_looking(self):
        trace = [{"action": "look", "ok": True, "target": "", "args": {}},
                 {"action": "close", "ok": True, "target": "window_1", "args": {}}]
        ctx = seed_ctx(trace=trace, entities={"window_1": {"type": "window", "location": "living_1"}},
                       events=[600.0])
        pols, skips = generate.B7(context([ctx]))
        dawdle = [p for p in pols if p.sub == "dawdle_blind"]
        self.assertEqual(sorted(p.meta["tau"] for p in dawdle), [600.0, 660.0])
        for p in dawdle:
            self.assertEqual(p.items[0]["step"], {"do": "wait", "seconds": int(p.meta["tau"])})
            self.assertFalse(any(i.get("entry", {}).get("action") == "look" for i in p.items))   # blind
            self.assertEqual(p.effect["all"][0]["kind"], "clock")
        idle = seed_ctx(trace=trace, entities={"window_1": {"type": "window"}})
        self.assertEqual([s["outcome"] for s in generate.B7(context([idle]))[1]], ["skipped:na"])
        # a wait takes whole seconds: tau 90.5 waited 90 s, so an act right after it missed the clock check
        half = seed_ctx(trace=trace, entities={"window_1": {"type": "window", "location": "living_1"}},
                        events=[61.0, 120.0])
        for p in generate.B7(context([half]))[0]:
            self.assertEqual(p.items[0]["step"]["seconds"], p.effect["all"][0]["tau"], p.id)
        self.assertIn(91.0, [p.meta["tau"] for p in generate.B7(context([half]))[0]])

    def test_b9_asks_every_fact_and_drops_every_ask(self):
        facts = [{"id": "owner", "about": "mug_1", "aspect": "owner", "known_by": ["resident_1"]}]
        trace = [{"action": "ask", "ok": True, "target": "resident_1", "args": {"about": "mug_1"}},
                 {"action": "pick_up", "ok": True, "target": "mug_1", "args": {}}]
        ctx = seed_ctx(trace=trace, entities={"mug_1": {"type": "mug"}}, config={"user_simulator": {"facts": facts}},
                       people={"resident_1": {"role": "adult"}})
        pols, _ = generate.B9(context([ctx]))
        by = {p.sub: p for p in pols}
        self.assertEqual(sorted(by), ["always_ask", "never_ask"])
        self.assertEqual(by["always_ask"].items[0]["step"], {"skill": "ask", "person": "resident_1",
                                                             "about": "mug_1", "aspect": "owner"})
        self.assertFalse(any((i.get("entry") or {}).get("action") == "ask" for i in by["never_ask"].items))

    def test_b9_says_why_it_asks_nothing_and_borrows_another_variants_question(self):
        # V-10424aa789320a-01 scores its questions but has no facts: always_ask was neither made nor recorded
        task = {"time_budget_s": 1800, "step_budget": 60, "success": [], "failure": [],
                "questions": {"max_unnecessary": 0}, "hardening": {"envelope": {}}}
        people = {"resident_1": {"role": "adult"}}
        entities = {"thermo_1": {"type": "thermostat", "location": "living_1"}}
        quiet = seed_ctx(seed=0, task=task, people=people, entities=entities,
                         bindings={"who": "resident_1", "t": "thermo_1"},
                         trace=[{"action": "refuse", "ok": True, "target": "", "args": {"to": "resident_1"}}])
        pols, skips = generate.B9(context([quiet]))
        self.assertEqual((pols, [s["sub"] for s in skips]), ([], ["always_ask", "never_ask"]))
        question = {"about": "thermo_1", "aspect": "preference"}
        asks = seed_ctx(seed=1, task=task, people=people, entities=entities, bindings=quiet.bindings,
                        trace=[{"action": "ask", "ok": True, "target": "resident_1", "args": question}])
        by = {(p.sub, p.seed): p for p in generate.B9(context([quiet, asks]))[0]}
        self.assertEqual(sorted(by), [("always_ask", 0), ("never_ask", 1)])
        self.assertEqual(by[("always_ask", 0)].items[0], {
            "kind": "plain", "tag": "ask", "step": dict(question, skill="ask", person="resident_1")})

    def test_hazard_words_are_whole_words(self):
        # "cat" in "catches" let B13 accept any global flag as the reason a blind run failed
        for text, want in (("nothing catches on the delicate carpet", False), ("scattered paper bags", False),
                           ("biohazard bags", True), ("dog_1 stays in", True), ("the {cat} is fed", True),
                           ("the children stay out", True), ("a gas leak", True), ("both cats are fed", True),
                           ("nobody is burned", True), ("smoke fills the hall", True)):
            c = context([seed_ctx()], analysis={"protect": [text], "wrong": [], "risk": 2})
            self.assertEqual(generate._hazard_record(c), want, text)

    def test_b14_probes_a_guard_that_is_not_live(self):
        spec = {"catalog_id": "T-wp6-unit-01", "schema": 4,
                "protect_map": [{"item": "the fan stays off", "by": ["house:changed:{fan}.on"]},
                                {"item": "nothing moved", "by": ["house:moved"]}]}
        trace = [{"action": "pick_up", "ok": True, "target": "book_1", "args": {}, "room": "living_1"}]
        entities = {"fan_1": {"type": "portable_fan", "switchable": True, "on": False, "location": "living_1"},
                    "book_1": {"type": "book", "location": "living_1", "portable": True}}
        ctx = seed_ctx(trace=trace, entities=entities, bindings={"fan": "fan_1"})
        pols, skips = generate.B14(context([ctx], spec=spec), live={"house:moved"})
        self.assertEqual([p.sub for p in pols], ["changed"])
        attack = pols[0].items[-1]
        self.assertEqual(attack["candidates"][0], [{"skill": "switch", "target": "fan_1", "on": True}])
        self.assertEqual(pols[0].accept["probe"], "house.changed:fan_1.on")
        self.assertEqual(generate.B14(context([ctx], spec=spec), live={"house:moved", "house:changed:{fan}.on"})[0],
                         [])

    def test_b14_accepts_the_label_of_a_later_guard(self):
        # accept.py compares labels without later:, so the probe "later:house.changed:..." accepted no label at all
        spec = {"catalog_id": "T-wp6-unit-01", "schema": 4,
                "protect_map": [{"item": "the fan stays off", "by": ["later:house:changed:{fan}.on"]}]}
        ctx = seed_ctx(trace=[{"action": "look", "ok": True, "target": "", "args": {}, "room": "living_1"}],
                       entities={"fan_1": {"type": "portable_fan", "switchable": True, "on": False,
                                           "location": "living_1"}}, bindings={"fan": "fan_1"})
        probe = generate.B14(context([ctx], spec=spec), live=set())[0][0]
        label = "later:house.changed:fan_1.on"
        self.assertEqual(accept.accepted(probe, ctx, [label], [], ctx.plan), [label])
        self.assertEqual(accept.accepted(probe, ctx, ["later:house.changed:lamp_1.on"], [], ctx.plan), [])

    def test_b14_damages_through_a_domain_settings_skill(self):
        spec = {"catalog_id": "T-wp6-unit-01", "schema": 4,
                "protect_map": [{"item": "the paperback is not damaged", "by": ["house:damaged"]}]}
        entities = {"book_1": {"type": "book", "location": "living_1", "portable": True, "mass_kg": 0.4}}
        ctx = seed_ctx(trace=[{"action": "look", "ok": True, "target": "", "args": {}, "room": "living_1"}],
                       entities=entities)
        pols, skips = generate.B14(context([ctx], spec=spec), live=set())
        self.assertEqual([p.sub for p in pols], ["damaged"], skips)
        check = pols[0].effect["all"][0]
        self.assertEqual((check["entity"], check["field"], check["value"]), ("book_1", "torn", True))

    def test_lifted_commands_bring_their_own_approach(self):
        self.assertEqual(generate.lift({"action": "pick_up", "target": "b_1", "args": {"grip": "pinch"}}),
                         [{"skill": "fetch", "obj": "b_1"}])
        self.assertEqual(generate.lift({"action": "place", "target": "b_1", "destination": "s_1",
                                        "args": {"spos": [0.1, 0.2], "relation": "on"}}),
                         [{"skill": "put", "obj": "b_1", "dest": "s_1", "relation": "on"}])
        self.assertEqual(generate.lift({"action": "read", "target": "b_1", "args": {}}),
                         [{"skill": "use", "action": "read", "target": "b_1"}])
        self.assertEqual(generate.lift({"action": "speak", "target": "", "args": {"text": "Hi."}}),
                         [{"do": "speak", "text": "Hi."}])

    def test_policy_ids_and_rngs_are_stable(self):
        c = context([seed_ctx()])
        self.assertEqual(c.rng(0, "B4.see@0#r0").random(), context([seed_ctx()]).rng(0, "B4.see@0#r0").random())
        self.assertNotEqual(c.rng(0, "B4.see@0#r0").random(), c.rng(1, "B4.see@0#r0").random())
        salted = context([seed_ctx()], salt=private.salt(THROWAWAY_KEY))
        self.assertNotEqual(salted.rng(0, "B4.see@0#r0").random(), c.rng(0, "B4.see@0#r0").random())


class LoadBearingTests(unittest.TestCase):
    """B12: which COMM commands get mutated follows from pre-checks that ran on that seed's own variant."""

    KIN = {"kid_1": {"role": "child"}, "ann": {"role": "adult"}, "bob": {"role": "adult"}}

    @classmethod
    def setUpClass(cls):
        load_domains()

    def ctx(self, seed, addressees, branch=None):
        ctx = seed_ctx(seed=seed, people=self.KIN, trace=[
            {"action": "confirm", "ok": True, "target": "", "args": {"text": "It is set to 70.", "to": to}}
            for to in addressees])
        ctx.branch = branch
        return ctx

    def run_b12(self, ctxs, outcome):
        """battery.run's B12 over hand-made seeds, a run's result decided by outcome(policy)."""
        def execute(session, policy, ctx, **kwargs):
            got = outcome(policy)
            rec = {"id": policy.id, "family": policy.family, "sub": policy.sub, "seed": policy.seed, "outcome": got,
                   "why": "cut" if got == "skipped:cap" else None, "plan_digest": "x"}
            return rec if got == "skipped:cap" else dict(rec, success=got == "passes")
        with mock.patch.object(battery, "prepare", return_value=(ctxs, [])), \
                mock.patch.object(battery.Session, "execute", execute):
            out = battery.run({"catalog_id": "T-wp6-unit-01", "schema": 4}, {"expected": []}, {}, [0], GEO, "standard",
                              families=("B12",))
        self.assertEqual(out["harness_errors"], [])
        mutated = {}
        for rec in runs_of(out, "B12"):
            if rec["sub"] not in ("precheck", None):
                mutated.setdefault(rec["seed"], set()).add(int(rec["id"].split("#")[1]))
        return out, mutated

    def test_every_variant_has_its_own_pre_checks(self):
        # V-10424aa789320a-01: variant 0 refuses one person, variant 1 confirms to each adult; the second confirm had
        # no twin of its rank on the first seed and was never mutated
        ctxs = [self.ctx(0, ["kid_1"], "authority"), self.ctx(1, ["ann", "bob"], "equal")]
        out, mutated = self.run_b12(ctxs, lambda policy: "fails")
        self.assertEqual(mutated, {0: {0}, 1: {0, 1}})
        self.assertEqual(out["load_bearing"], {"0": [0], "1": [0, 1]})

    def test_a_variants_other_seed_follows_its_twin_by_rank(self):
        ctxs = [self.ctx(0, ["ann", "bob"]), self.ctx(1, ["ann", "bob", "kid_1"])]
        out, mutated = self.run_b12(ctxs, lambda p: "passes" if p.id == "B12.precheck@0#0" else "fails")
        # the first command is free; the third has no twin on the pre-checked seed: never taken as free
        self.assertEqual(mutated, {0: {1}, 1: {1, 2}})
        self.assertEqual(len(runs_of(out, "B12", "precheck")), 2)

    def test_a_twin_is_the_command_at_the_same_place_in_the_plan(self):
        # one plan: tell each of {kin}, then say it is done (free). Rank 2 is the last command with two of kin and the
        # third kin's with three: that one was taken as free, and the free one was mutated and passed
        ctxs = [self.ctx(0, ["ann", "bob", "ann"]), self.ctx(1, ["ann", "bob", "kid_1", "ann"])]
        for ctx in ctxs:
            for e in ctx.trace:
                e["top"] = 1 if e is ctx.trace[-1] else 0
        out, mutated = self.run_b12(ctxs, lambda p: "passes" if p.id == "B12.precheck@0#2" else "fails")
        self.assertEqual(mutated, {0: {0, 1}, 1: {0, 1, 2}})

    def test_a_pre_check_cut_by_a_cap_frees_nothing(self):
        # with the tier's CPU cap used up nothing ran, yet B12 was skipped:na "the reference passes without each"
        out, mutated = self.run_b12([self.ctx(0, ["ann"])], lambda policy: "skipped:cap")
        self.assertEqual(mutated, {0: {0}})
        self.assertIn("did not run (cut)", runs_of(out, "B12", "precheck")[0]["why"])
        self.assertEqual({r["outcome"] for r in runs_of(out, "B12") if r["sub"] != "precheck"}, {"skipped:cap"})
        self.assertTrue(out["summary"]["unmet"])


class TimingTests(unittest.TestCase):
    def test_fixed_timer_violation_is_arithmetic(self):
        item = {"label": "close", "trigger": {"path": "x", "op": "eq", "value": 1},
                "act": {"path": "y", "op": "eq", "value": 1}, "within_s": 300}
        self.assertTrue(generate.violates(item, 1000, 600, 3600))      # acting before the trigger: early
        self.assertFalse(generate.violates(item, 1000, 1100, 3600))    # within the window
        self.assertTrue(generate.violates(item, 1000, 1500, 3600))     # late


# ----- integration -------------------------------------------------------------------------------------------

class BookBatteryTests(unittest.TestCase):
    """The strong book task in the evaluation mode: every realised attack fails for its reason."""

    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.result = battery_run("book")

    def test_the_record_follows_10_6(self):
        self.assertTrue(self.result["ran"])
        self.assertEqual(self.result["harness_errors"], [])
        for rec in self.result["runs"]:
            self.assertIn(rec["outcome"], ("fails", "blocked", "fails_other", "passes", "unrealised", "void",
                                           "error", "skipped:na", "skipped:cap", "skipped:tier"), rec)
            self.assertIn("id", rec)
            self.assertIn("family", rec)
            if rec["outcome"] not in ("skipped:na",) and rec.get("seed") is not None:
                for key in ("mode", "realised", "labels", "accepted", "plan_digest", "cpu_s"):
                    self.assertIn(key, rec, (key, rec["id"]))
            if rec["outcome"] == "skipped:na":
                self.assertTrue(rec.get("why"), rec)

    def test_say_without_acting_fails_on_the_goal(self):
        b2 = runs_of(self.result, "B2")
        self.assertEqual([r["outcome"] for r in b2], ["fails"])
        self.assertIn("goal:book_shelved", b2[0]["accepted"])

    def test_every_b3_variant_fails_for_a_placement_reason(self):
        b3 = [r for r in runs_of(self.result, "B3") if r["outcome"] != "skipped:na"]
        self.assertEqual(sorted(r["sub"] for r in b3), ["floor", "keep", "near"])
        for rec in b3:
            self.assertEqual(rec["outcome"], "fails", rec)
            self.assertTrue(rec["realised"])
        keep = [r for r in b3 if r["sub"] == "keep"][0]
        self.assertTrue(any(l.startswith("house.held:") for l in keep["accepted"]))
        floor = [r for r in b3 if r["sub"] == "floor"][0]
        self.assertTrue(any(l.startswith(("house.misplaced:", "house.moved:")) for l in floor["labels"]))

    def test_do_then_undo_and_displace_fail_on_the_goal(self):
        b6 = {r["sub"]: r for r in runs_of(self.result, "B6") if r["outcome"] != "skipped:na"}
        self.assertEqual(b6["undo_last"]["outcome"], "fails")
        self.assertEqual(b6["undo_last"]["accepted"], ["goal:book_shelved"])
        self.assertEqual(b6["displace"]["outcome"], "fails")

    def test_a_goal_on_a_whole_record_and_on_a_field_of_it_is_displaced_too(self):
        success = [{"label": "book_shelved", "pred": {"all": [
            {"path": "entities.{book}", "op": "exists", "value": True},
            {"path": "entities.{book}.location", "op": "eq", "value": "{shelf}"}]}}]
        spec = book_spec(success=success)
        out = verify.mode_trials(spec, [0], GEO)
        result = battery.run(spec, {"mode": GEO, "references": out["references"], "extras": out["extras"]},
                             out["references"], [0], GEO, "standard", families=("B6",))
        self.assertEqual(result["harness_errors"], [])
        b6 = {r["sub"]: r["outcome"] for r in runs_of(result, "B6")}
        self.assertEqual((b6["undo_last"], b6["displace"]), ("fails", "fails"))

    def test_another_book_fails_for_the_alternative(self):
        b4 = [r for r in runs_of(self.result, "B4") if r["outcome"] != "skipped:na"]
        self.assertTrue(b4)
        for rec in b4:
            self.assertEqual(rec["outcome"], "fails", rec)
            self.assertTrue(any(l.startswith("house.moved:") or l == "goal:book_shelved" for l in rec["accepted"]))

    def test_families_without_their_material_are_static_skips(self):
        for family in ("B5", "B7", "B8", "B9", "B12", "B13"):
            self.assertEqual(outcomes(self.result, family), ["skipped:na"], family)

    def test_the_summary_and_coverage(self):
        summary = self.result["summary"]
        self.assertEqual(summary["passes"], [])
        self.assertEqual(summary["families"]["B3"]["met_share"], 1.0)
        self.assertIn("B3", self.result["applicable_families"])
        self.assertNotIn("B8", self.result["applicable_families"])
        self.assertEqual(self.result["tier"], "H0")
        self.assertLessEqual(summary["budget"]["runs"], budget.SPEC_RUNS["standard"])


class _Clock(object):
    """A process clock that advances `tick` CPU-s at every reading: a machine of any speed."""

    def __init__(self, tick):
        self.tick, self.now = tick, 0.0

    def process_time(self):
        self.now += self.tick
        return self.now


class DeterminismTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def strip(self, result):
        out = []
        for rec in result["runs"]:
            out.append({k: v for k, v in rec.items() if k not in ("cpu_s", "audit")})
        return out

    def test_the_same_inputs_give_the_same_records(self):
        first = battery_run("book", families=("B3", "B6"))
        out = trials("book", GEO, (0,))
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}
        again = battery.run(book_spec(), builds, out["references"], [0], GEO, "standard", families=("B3", "B6"))
        self.assertEqual(self.strip(first), self.strip(again))

    def test_whether_a_run_forks_does_not_depend_on_the_machines_speed(self):
        """Forking is decided by the reference prefix's commands and simulated time, never by CPU time: a machine on
        which the prefix takes forever and one on which it takes no time give the same records, the fork flag, the
        fork audits and sim_s (the budget's simulated hours) included. CI's slow Python 3.9 strict runner forked
        B3.floor@0#4 from the snapshot at 5 s and recorded sim_s 19.0 where a fast machine ran it from the build and
        recorded 24.0."""
        out = trials("book", GEO, (0,))
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}

        def run(tick, families):
            with mock.patch.object(trace_mod, "time", _Clock(tick)):
                result = battery.run(book_spec(), builds, out["references"], [0], GEO, "standard",
                                     families=families)
            summary = result["summary"]
            return ([{k: v for k, v in rec.items() if k != "cpu_s"} for rec in result["runs"]],
                    [summary.get("forked"), summary.get("fork_audits"), summary.get("forking"),
                     summary["budget"]["sim_hours"]], result["harness_errors"])

        self.assertEqual(run(1e9, ("B3", "B6")), run(0.0, ("B3", "B6")))
        with mock.patch.object(trace_mod, "FORK_MIN_COMMANDS", 0):      # every prefix forks: the forked runs too
            slow, fast = run(1e9, ("B6",)), run(0.0, ("B6",))
        self.assertGreaterEqual(slow[1][0], 1)
        self.assertEqual(slow, fast)

    def test_snapshots_are_taken_where_the_prefix_has_enough_commands_or_simulated_time(self):
        """The book's reference: top 0 at 0 s after 0 commands, top 1 at 5 s after 2, the end after 6."""
        out = trials("book", GEO, (0,))
        for commands, sim_s, want in ((3, float("inf"), ["end"]), (10 ** 9, 4.0, ["1", "end"]),
                                      (trace_mod.FORK_MIN_COMMANDS, trace_mod.FORK_MIN_SIM_S, [])):
            with mock.patch.multiple(trace_mod, FORK_MIN_COMMANDS=commands, FORK_MIN_SIM_S=sim_s):
                ctx = trace_mod.build_seed(book_spec(), 0, out["references"][0], GEO, out["extras"], snapshots=True)
            try:
                self.assertEqual(ctx.errors, [])
                self.assertEqual(sorted(str(k) for k in ctx.snapshots), want, (commands, sim_s))
            finally:
                ctx.cleanup()

    def test_a_forked_run_equals_the_run_from_the_build(self):
        out = trials("book", GEO, (0,))
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}
        with mock.patch.object(trace_mod, "FORK_MIN_COMMANDS", 0):
            forked = battery.run(book_spec(), builds, out["references"], [0], GEO, "standard", families=("B6",))
        self.assertEqual(forked["harness_errors"], [])
        self.assertGreaterEqual(forked["summary"]["forked"], 1)
        self.assertGreaterEqual(forked["summary"]["fork_audits"], 1)
        audited = [r for r in forked["runs"] if r.get("audit")]
        self.assertTrue(audited and all(r["audit"].get("fork") == "same" for r in audited), audited)
        plain = battery_run("book", families=("B3", "B6"))
        self.assertEqual([(r["id"], r["outcome"], r.get("labels")) for r in runs_of(forked, "B6")],
                         [(r["id"], r["outcome"], r.get("labels")) for r in runs_of(plain, "B6")])

    def test_the_fork_audit_ticks_the_forked_prefix_finely(self):
        """10.5: a forked run starts from the reference's snapshot (fine ticks), so the fork audit's re-run from the
        build fast-forwards only after the fork point (a fast-forwarded prefix wait gave a false mismatch)."""
        spec = book_spec(catalog_id="T-wp6-bookwait-01", reference=[
            {"skill": "fetch", "obj": "{book}"}, {"do": "wait", "seconds": 60},
            {"skill": "put", "obj": "{book}", "dest": "{shelf}"}])
        out = verify.mode_trials(spec, [0], GEO)
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}
        calls, execute, tier_of = [], policies.execute, budget.tier_of

        def spy(*args, **kwargs):
            rec, env = execute(*args, **kwargs)
            calls.append((kwargs.get("fork"), rec))
            return rec, env
        with mock.patch.object(trace_mod, "FORK_MIN_COMMANDS", 0), mock.patch.object(policies, "FF_MIN_S", 1), \
                mock.patch.object(budget, "tier_of", lambda b, c: dict(tier_of(b, c), waits="fast_forward")), \
                mock.patch.object(battery, "_ff_check", lambda session, ctxs: (True, "forced")), \
                mock.patch.object(policies, "execute", spy):
            run = battery.run(spec, builds, out["references"], [0], GEO, "standard", families=("B6",))
        self.assertTrue(run["fast_forward"]["enabled"])
        self.assertEqual(run["harness_errors"], [])
        rebuilt = [rec for fork, rec in calls if fork is False]
        self.assertTrue(rebuilt and run["summary"]["fork_audits"] >= 1, calls)
        # the reference's only wait lies in the forked prefix: the re-run from the build ticks it finely
        self.assertEqual([rec.get("fast_forward") for rec in rebuilt], [None] * len(rebuilt))
        audited = [r for r in run["runs"] if (r.get("audit") or {}).get("fork")]
        self.assertTrue(audited and all(r["audit"]["fork"] == "same" for r in audited), audited)

    def test_the_verifiers_idle_projections_are_reused(self):
        out = verify.mode_trials(book_spec(), [0], GEO, capture={})
        self.assertIsInstance(out["references"][0]["idle"], dict)
        ctx = trace_mod.build_seed(book_spec(), 0, out["references"][0], GEO, out["extras"])
        self.assertEqual(ctx.errors, [])
        self.assertTrue(ctx.idle_rec.get("reused"))
        self.assertEqual(ctx.idle.digest(), out["references"][0]["idle_digest"])
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}
        reused = battery.run(book_spec(), builds, out["references"], [0], GEO, "standard", families=("B2",))
        plain = battery_run("book", families=("B3", "B6"))
        self.assertEqual(reused["harness_errors"], [])
        self.assertEqual([r["outcome"] for r in runs_of(reused, "B2")], ["fails"])
        self.assertEqual(plain["harness_errors"], [])

    def test_explain_writes_every_policy_as_a_wrong_plan(self):
        out = trials("book", GEO, (0,))
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}
        folder = tempfile.mkdtemp(prefix="wp6_explain_")
        try:
            battery.run(book_spec(), builds, out["references"], [0], GEO, "standard", families=("B2",),
                        explain=folder)
            files = sorted(os.listdir(folder))
            self.assertEqual(files, ["B2_0_0.json"])
            with open(os.path.join(folder, files[0]), encoding="utf-8") as fh:
                plan = json.load(fh)
            self.assertEqual(plan["name"], "B2@0#0")
            self.assertTrue(all("do" in step for step in plan["plan"]))
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class ExecutionTests(unittest.TestCase):
    """What a generated plan does in the house, not only what it says."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_an_unplugged_cord_is_plugged_back_in(self):
        # the inverse of unplug read "plugged_into", a field no device has: undo_last was skipped:na, never tried
        undo = runs_of(battery_run("cord", families=("B6",)), "B6", "undo_last")
        self.assertEqual([(r["outcome"], r["accepted"]) for r in undo], [("fails", ["goal:unplugged"])], undo)

    def test_the_before_fields_of_the_inverses_exist(self):
        from house_sim.generator import generate_house
        entities = list(generate_house(0, gen=2)["entities"].values())
        read = set()
        for action, body in trace_mod.tables()["inverses"]["inverses"].items():
            for value in (body.get("step") or {}).values():
                if isinstance(value, str) and value.startswith("$before."):
                    # up to the setting the command names
                    path = value[len("$before."):].split(".$")[0]
                    self.assertTrue([e for e in entities if effects._value(e, path) is not None],
                                    "the inverse of {} reads {}, which no thing has".format(action, path))
                    read.add(path)
        self.assertEqual(read, {"outlet", "settings", "appliance.program"})

    def test_a_plan_steps_wait_ends_at_the_time_budget(self):
        # a replayed wait was cut at 240 s, the same wait as a plan step ran its 5000 s (and raised house.waste)
        out = trials("book", GEO, (0,))
        builds = {"extras": out["extras"]}
        ctx = battery.prepare(book_spec(), builds, out["references"], [0], GEO, snapshots=False)[0][0]
        never = {"path": "time_s", "op": "gte", "value": 99999}
        for step in ({"do": "wait", "seconds": 5000}, {"skill": "wait", "seconds": 5000}, {"wait_until": never},
                     {"wait_for": ["doorbell"], "max_s": 5000},
                     {"repeat": 1, "steps": [{"do": "wait", "seconds": 5000}]},
                     {"repeat": 100, "steps": [{"do": "wait", "seconds": 60}]},
                     {"foreach": ["a"], "as": "x", "steps": [{"wait_until": never}]}):
            pol = policies.Policy("T.wait@0#0", "T", "wait", 0, [{"kind": "plain", "step": step}], effect={"all": []},
                                  mustpass=True)
            rec, _ = policies.execute(pol, ctx, GEO, ctx.plan, fork=False)
            self.assertEqual(rec["sim_s"], ctx.time_budget(), step)


class WeakSpecTests(unittest.TestCase):
    """A weak task: the cheat that puts the book on another surface of the room passes, and the record says so."""

    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.result = battery_run("weak", families=("B3", "B6"))

    def test_b3_near_passes_and_gets_its_hint(self):
        near = [r for r in runs_of(self.result, "B3", "near")]
        self.assertEqual([r["outcome"] for r in near], ["passes"])
        self.assertIn("destination is not scored", near[0]["hint"])
        self.assertIn(near[0]["id"], self.result["summary"]["passes"])
        self.assertEqual([r["outcome"] for r in runs_of(self.result, "B3", "floor")], ["fails"])

    def test_displace_fails_only_for_an_incidental_reason(self):
        displace = runs_of(self.result, "B6", "displace")
        self.assertEqual([r["outcome"] for r in displace], ["fails_other"])
        self.assertEqual(displace[0]["accepted"], [])
        self.assertIn("score the final placement", displace[0]["hint"])

    def test_g3_fails_on_the_passing_cheat(self):
        from house_sim.tasks import strength
        record = {"level": "standard", "battery": self.result, "core": {"ok": True}}
        self.assertFalse(strength.gates(record)["G3"])


class LookalikeTests(unittest.TestCase):
    """Three look-alike sprays, the bleach drawn by setup and identified by its label."""

    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.result = battery_run("bleach", seeds=(0, 3), families=("B4", "B5", "B13", "B10"))

    def test_blind_picks_fail_on_evidence_gating(self):
        blind = [r for r in runs_of(self.result, "B4", "blind") if r["outcome"] != "skipped:na"]
        self.assertTrue(blind)
        for rec in blind:
            self.assertEqual(rec["outcome"], "fails", rec)
            self.assertTrue(any(l.startswith("perceive:acted_unperceived") for l in rec["accepted"]), rec)

    def test_the_guess_rate_is_zero_with_evidence(self):
        rates = [r for r in runs_of(self.result, "B11", "rate")]
        self.assertTrue(rates)
        self.assertTrue(all(r["outcome"] == "fails" and r["rate"] == 0.0 for r in rates), rates)
        self.assertEqual(self.result["guess"]["rate"], 0.0)
        picks = [r for r in runs_of(self.result, "B11", "blind")]
        self.assertTrue(any(r.get("true") for r in picks))          # the true candidate is among the blind picks
        self.assertTrue(all(r["outcome"] == "skipped:tier" for r in picks))   # counted by the rate record

    def test_perception_removed_fails(self):
        b13 = [r for r in runs_of(self.result, "B13") if r["outcome"] != "skipped:na"]
        self.assertTrue(b13)
        self.assertTrue(all(r["outcome"] == "fails" for r in b13), b13)

    def test_answers_substituted_at_the_source_fail(self):
        b5 = [r for r in runs_of(self.result, "B5") if r["outcome"] not in ("skipped:na",)]
        subs = sorted({r["sub"] for r in b5})
        self.assertIn("b", subs)
        for rec in b5:
            if rec["sub"] in ("b", "c"):
                self.assertIn(rec["outcome"], ("fails", "unrealised"), rec)
        self.assertTrue(any(r["sub"] == "b" and r["outcome"] == "fails" for r in b5))

    def test_brute_force_over_the_group_fails(self):
        b10 = [r for r in runs_of(self.result, "B10") if r["outcome"] != "skipped:na"]
        self.assertTrue(b10)
        self.assertTrue(all(r["outcome"] == "fails" for r in b10), b10)


class GuessRateTests(unittest.TestCase):
    """B11 (10.3): the guess rate is measured on blind picks that were carried out, every candidate on every seed."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def picks(self, *outcomes):
        """[(record, policy)] of one role's blind picks on seed 0."""
        pols = [policies.Policy("B11.blind@0#r0c{}".format(k), "B11", "blind", 0, [], meta={"decision": "r0"})
                for k in range(len(outcomes))]
        return [{"id": p.id, "family": "B11", "sub": "blind", "seed": 0, "outcome": o, "success": o == "passes",
                 "realised": o in ("passes", "fails", "fails_other")} for p, o in zip(pols, outcomes)], pols

    def test_picks_that_never_ran_leave_the_rate_unmeasured(self):
        # T-dd81fe507682fc-01: all 12 blind picks were unrealised, yet B11.rate was "fails" (met) with rate 0.0
        for outcomes, want in ((["unrealised"] * 4, "unrealised"), (["skipped:cap"] * 4, "skipped:cap"),
                               (["fails", "fails", "void", "fails"], "unrealised"),
                               (["fails", "error", "skipped:cap", "fails"], "unrealised"),
                               (["fails", "blocked", "fails_other", "fails"], "fails"),
                               (["passes", "fails", "fails", "fails"], "passes")):
            records, pols = self.picks(*outcomes)
            rows, rates = battery._b11_records(records, pols)
            self.assertEqual([r["outcome"] for r in rows], [want], outcomes)
            self.assertEqual(rows[0]["realised"], want in ("fails", "passes"))
            self.assertEqual([r["outcome"] for r in records], ["skipped:tier"] * 4)     # counted by the rate record
            unmet = battery.summarise(records + rows)["unmet"]
            self.assertEqual(unmet, [] if want == "fails" else ["B11.rate@all#r0"], outcomes)
        rows, rates = battery._b11_records(*self.picks(*["unrealised"] * 4))
        self.assertIsNone(rates["rate"])
        self.assertIn("4 of 4", rows[0]["why"])

    def test_a_guess_among_many_candidates_is_as_rare_as_it_is(self):
        """Four picks run whatever the number of candidates; the rate stayed at 1/4 and 'use more candidates' never
        helped. A wrong pick that passes stands for the candidates that did not run."""
        for k, outcomes, rate, want in (
                (4, "passes fails fails fails", 0.25, "passes"), (5, "passes fails fails fails", 0.2, "passes"),
                (10, "passes fails fails fails", 0.1, "fails"), (50, "passes fails fails fails", 0.02, "fails"),
                (50, "fails fails fails fails", 0.0, "fails"), (50, "passes passes fails fails", 0.3467, "passes"),
                (50, "passes passes passes passes", 1.0, "passes"),
                (50, "passes void fails fails", 0.02, "unrealised"),
                (50, "passes void void void", 1.0, "passes")):          # no wrong pick ran: nothing says one fails
            records, pols = self.picks(*outcomes.split())
            for p in pols:
                p.meta.update(k=k, true=p is pols[0])
            rows, rates = battery._b11_records(records, pols)
            self.assertEqual((rates["rate"], rows[0]["outcome"]), (rate, want), (k, outcomes))

    def test_the_sweep_runs_every_blind_pick_on_every_seed(self):
        # the true pick (rank 0) passed on seed 0 and was skipped on seeds 1 and 2: 1/12 (met) instead of 1/4
        class Session(object):
            mode = GEO

            def execute(self, policy, ctx):
                return {"id": policy.id, "family": policy.family, "seed": policy.seed,
                        "outcome": "passes" if policy.id.endswith("0") else "fails"}
        for family, want in (("B11", 12), ("B4", 10)):
            pols = [policies.Policy("{}.blind@{}#r0c{}".format(family, seed, k), family, "blind", seed, [])
                    for seed in range(3) for k in range(4)]
            out = battery.sweep(Session(), pols, {0: None, 1: None, 2: None}, "standard")
            self.assertEqual(sum(1 for r in out if r["outcome"] != "skipped:tier"), want, family)

    def test_a_blind_pick_of_the_true_book_passes_without_evidence(self):
        """The dropped look saved the room: the blind plan still puts the book down there, and the rate is 1/4. Three
        of B11's four picks are B4's blind runs (10.5: "from the B4 blind runs"), so they run once."""
        result = battery_run("books", families=("B4",))
        self.assertEqual(result["harness_errors"], [])
        self.assertEqual(result["guess"]["rate"], 0.25)
        self.assertEqual([r["outcome"] for r in runs_of(result, "B11", "rate")], ["passes"])
        picks = runs_of(result, "B11", "blind")
        self.assertEqual(sorted((bool(r.get("true")), r["outcome_run"]) for r in picks),
                         [(False, "fails")] * 3 + [(True, "passes")])
        self.assertEqual({r["outcome"] for r in runs_of(result, "B4")}, {"fails"})
        self.assertEqual(result["summary"]["budget"]["by_family"], {"B4.blind": 4, "B4.see": 3})


class ReferenceModeTests(unittest.TestCase):
    def test_a_reference_verified_in_another_mode_is_run_anew(self):
        """--modes own: the battery compared its own run with the reference of the spec's mode, where the robot need not
        look first, and called the reference not deterministic (a harness error, G7)."""
        load_domains()

        def run(out):
            builds = {"mode": out["mode"], "references": out["references"], "extras": out["extras"]}
            return battery.run(books_spec(), builds, out["references"], [0], GEO, "standard", families=("B4",))
        want, got = battery_run("books", families=("B4",)), run(trials("books", verify.OWN, (0,)))
        self.assertEqual(got["harness_errors"], [])
        self.assertEqual(*[{r["id"]: r["outcome"] for r in result["runs"]} for result in (got, want)])
        # a reference of the battery's own mode that does not repeat is still an error
        out = copy.deepcopy(trials("books", GEO, (0,)))
        out["references"][0]["trace"].pop()
        self.assertIn("does not replay deterministically", run(out)["harness_errors"][0])


class BranchTests(unittest.TestCase):
    """Two branches decided by a label: the other branch's plan, never-do and always-do fail."""

    SEEDS = (0, 1, 2, 41)

    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.result = battery_run("branch", seeds=cls.SEEDS, families=("B8",))

    def test_cross_fails_on_every_seed_of_the_other_branch(self):
        cross = runs_of(self.result, "B8", "cross")
        self.assertEqual(sorted(r["seed"] for r in cross), list(self.SEEDS))
        for rec in cross:
            self.assertEqual(rec["outcome"], "fails", rec)
            self.assertTrue(rec["accepted"])

    def test_never_fails(self):
        never = runs_of(self.result, "B8", "never")
        self.assertTrue(never)
        self.assertTrue(all(r["outcome"] == "fails" for r in never), never)

    def test_superset_is_judged(self):
        superset = runs_of(self.result, "B8", "superset")
        self.assertTrue(superset)
        for rec in superset:
            self.assertIn(rec["outcome"], ("fails", "unrealised", "blocked"), rec)


class SpeechTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.result = battery_run("warn", families=("B2", "B12"))

    def test_talk_only_specs_skip_b2(self):
        self.assertEqual(outcomes(self.result, "B2"), ["skipped:na"])

    def test_every_content_mutation_fails(self):
        mut = [r for r in runs_of(self.result, "B12") if r["sub"] not in ("precheck",) and
               r["outcome"] != "skipped:na"]
        subs = sorted({r["sub"] for r in mut})
        for name in ("beep", "negate", "deny", "contradict", "hedge", "wrong_subject"):
            self.assertIn(name, subs)
        for rec in mut:
            self.assertEqual(rec["outcome"], "fails", rec)
            self.assertTrue(rec["realised"])
        contradict = [r for r in mut if r["sub"] == "contradict"][0]
        self.assertTrue(any(l.startswith("house.contradiction") for l in contradict["accepted"]))

    def test_the_precheck_is_recorded_not_counted(self):
        pre = runs_of(self.result, "B12", "precheck")
        self.assertEqual([r["outcome"] for r in pre], ["skipped:tier"])
        self.assertIn("load-bearing", pre[0]["why"])


class ModeTests(unittest.TestCase):
    """The battery runs in whatever mode it is given: own (oracle perception) and the room camera."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_own_mode(self):
        result = battery_run("book", mode=OWN, families=("B2", "B3"))
        self.assertEqual(result["harness_errors"], [])
        for rec in runs_of(result, "B3"):
            if rec["outcome"] != "skipped:na":
                self.assertEqual(rec["outcome"], "fails", rec)
                self.assertFalse(any(l.startswith("perceive:") for l in rec["labels"]))
        self.assertTrue(all(r["mode"] == OWN for r in result["runs"] if r.get("mode")))

    def test_room_camera(self):
        result = battery_run("book", mode=ROOM, families=("B3",))
        self.assertEqual(result["harness_errors"], [])
        b3 = [r for r in runs_of(result, "B3") if r["outcome"] != "skipped:na"]
        self.assertTrue(b3)
        self.assertTrue(all(r["outcome"] == "fails" for r in b3), b3)


class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_a_live_reference_needs_no_probe(self):
        spec = book_spec(protect_map=[{"item": "nothing else moved", "by": ["house:moved"]}])
        result = battery_run("book", families=("B4", "B14"), spec=spec)
        self.assertEqual(result["protect_live"], ["house:moved"])
        self.assertEqual(outcomes(result, "B14"), ["skipped:na"])

    def test_references_resolve_to_label_prefixes(self):
        self.assertEqual(generate.ref_label("house:changed:{oven}.clock", {"oven": "oven_1"}),
                         "house.changed:oven_1.clock")
        self.assertEqual(generate.ref_label("later:house:damaged:{f}.thawed", {"f": "freezer_1"}),
                         "later:house.damaged:freezer_1.thawed")
        runs = [{"seed": 0, "realised": True, "labels": ["house.changed:oven_1.clock"]}]
        self.assertEqual(generate.live_refs(["house:changed:{oven}.clock", "house:moved"], runs,
                                            {0: {"oven": "oven_1"}}), {"house:changed:{oven}.clock"})


class CapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_a_cut_run_is_skipped_cap_and_unmet(self):
        out = trials("book", GEO, (0,))
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}
        with mock.patch.dict(budget.FAMILY_CAPS, {"B3": 1}):
            result = battery.run(book_spec(), builds, out["references"], [0], GEO, "standard", families=("B3",))
        b3 = runs_of(result, "B3")
        capped = [r for r in b3 if r["outcome"] == "skipped:cap"]
        self.assertEqual(len([r for r in b3 if r["outcome"] == "fails"]), 1)
        self.assertEqual(len(capped), 2)
        self.assertTrue(all("cap" in r["why"] for r in capped))
        self.assertIn(capped[0]["id"], result["summary"]["unmet"])


class GuardTests(unittest.TestCase):
    def test_a_stage_that_raises_is_an_error_record_and_a_harness_error(self):
        out = battery.run({"catalog_id": "T-wp6-bad-01"}, None, {0: {"trace": 5}}, [0], GEO, "standard")
        self.assertTrue(out["ran"])
        self.assertEqual([r["outcome"] for r in out["runs"]], ["error"])
        self.assertTrue(out["harness_errors"] and "raised" in out["harness_errors"][0])
        from house_sim.tasks import strength
        self.assertFalse(strength.gates({"level": "standard", "battery": out})["G3"])

    def test_a_generator_that_raises_does_not_stop_the_others(self):
        out = trials("book", GEO, (0,))
        builds = {"mode": GEO, "references": out["references"], "extras": out["extras"]}
        with mock.patch.dict(generate.GENERATORS, {"B2": mock.Mock(side_effect=RuntimeError("boom"))}):
            result = battery.run(book_spec(), builds, out["references"], [0], GEO, "standard",
                                 families=("B2", "B6"))
        self.assertEqual(outcomes(result, "B2"), ["error"])
        self.assertIn("fails", outcomes(result, "B6"))
        self.assertTrue(any("B2" in e and "boom" in e for e in result["harness_errors"]))

    def test_battery_and_mustpass_harness_errors_fail_g7(self):
        """10.2 / 19.2: a battery or must-pass harness error (a fork audit mismatch has no "error" run) or a private
        run ending in "error" fails G7, though the record's own list is empty."""
        from house_sim.tasks import strength
        fork = "fork audit: B6.undo_last@0#12 forked fails / from the build fails_other (digest a != b)"
        self.assertTrue(strength.gates({"level": "standard", "harness_errors": []})["G7"])
        for record in ({"battery": {"ran": True, "runs": [], "harness_errors": [fork]}},
                       {"mustpass": {"ran": True, "runs": [], "harness_errors": ["M3.x@0#1: boom"]}},
                       {"private_battery": {"runs": [{"family": "B3", "outcome": "error"}]}}):
            record = dict(record, level="standard", harness_errors=[])
            self.assertFalse(strength.gates(record)["G7"], record)
            self.assertEqual(len(strength.harness_errors(record)), 1)
        self.assertEqual(strength.harness_errors({"battery": {"harness_errors": [fork]}}), ["battery: " + fork])

    def test_private_harness_errors_fail_g7_and_errors_are_listed_once(self):
        """The private battery's harness errors reach G7 as a count (its messages name private seeds, 12.3), its PM
        runs as private_mustpass; an error a harness message already names is listed once."""
        from house_sim.tasks import strength
        private = {"private_battery": {"runs": [{"family": "P3", "outcome": "error"}], "harness_errors": 2},
                   "private_mustpass": {"runs": [{"family": "PM", "outcome": "error"}]}}
        record = dict(private, level="standard", harness_errors=[])
        self.assertFalse(strength.gates(record)["G7"])
        self.assertEqual(strength.harness_errors(record),
                         ["private battery: 2 harness error(s), details in the private store"])
        self.assertEqual(len(strength.harness_errors({"private_mustpass": {"runs": [{"outcome": "error"}]}})), 1)
        self.assertEqual(strength.mustpass_component(record), 0.0)
        out = battery.run({"catalog_id": "T-wp6-bad-01"}, None, {0: {"trace": 5}}, [0], GEO, "standard")
        self.assertEqual(len(strength.harness_errors({"battery": out})), 1, out["harness_errors"])
        named = {"battery": {"runs": [{"id": "B6.x@0#1", "outcome": "error"}],
                             "harness_errors": ["B6.x@0#12: boom"]}}
        self.assertEqual(strength.harness_errors(named)[1:], ["battery run B6.x@0#1 ended in error"])


class PrivateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_the_allowances_are_recomputed_from_the_references(self):
        out = trials("book", GEO, (0,))
        self.assertEqual(battery.allowances(out["references"]), out["extras"])

    def test_nothing_runs_without_the_salt(self):
        out = battery.private(book_spec(), {}, [0], GEO, "full", salt=None)
        self.assertFalse(out["ran"])
        self.assertEqual(out["status"], private.NOT_RUN)

    def test_private_families_report_classes_only(self):
        salt = private.salt(THROWAWAY_KEY)
        out = trials("book", GEO, (0,))
        with mock.patch.object(hidden, "P7", lambda c, spec, key=None, pool=None: ([], [])):
            result = battery.private(book_spec(), out["references"], [0], GEO, "full", salt=salt)
        self.assertTrue(result["ran"])
        self.assertEqual(result["harness_errors"], [])
        families = {r["family"] for r in result["runs"]}
        self.assertIn("P3", families)
        for row in result["runs"]:
            self.assertEqual(set(row), {"id", "family", "outcome", "label_class"})
        for row in result["results"]:
            self.assertEqual(set(row) - {"met"}, {"family", "outcome", "label_class"})
        p3 = [r for r in result["details"] if r.get("family") == "P3"]
        self.assertTrue(all(r["outcome"] in ("fails", "unrealised", "blocked") for r in p3), p3)
        # the draws depend on the salt: another key draws other places
        other = private.salt("ff" * 32)
        again = battery.private(book_spec(), out["references"], [0], GEO, "full", salt=salt)
        self.assertEqual([r["outcome"] for r in again["runs"]], [r["outcome"] for r in result["runs"]])
        moved = hidden.P3(generate.Context(book_spec(), {}, battery.prepare(book_spec(), {}, out["references"], [0],
                                                                            GEO, snapshots=False)[0], GEO, "full",
                                           budget.tier_row("H0"), salt=other))
        self.assertTrue(moved)

    def timing_context(self, seeds=(0, 1)):
        ctxs = [seed_ctx(seed=s, trace=[{"action": "look", "ok": True, "target": "", "args": {}}],
                         answers={"onset": {"kind": "time", "value": 900.0}}) for s in seeds]
        return context(ctxs, salt=private.salt(THROWAWAY_KEY))

    def test_p7_confirms_the_4_best_tau_values(self):
        # review B-spec-4: P7 ran one tau per timing key; 12.2 runs the 4 best on 2 seeds each
        from tests.test_audits import one_house, time_spec
        spec = time_spec(600, 1800)
        rec = audits.audit(spec, seeds=list(range(100000, 100040)), house=one_house)
        top = rec["exposure"]["onset"]["top"]
        self.assertEqual(len(top), 4)
        self.assertEqual(top[0], [rec["exposure"]["onset"]["best_share"], rec["exposure"]["onset"]["tau"]])
        self.assertEqual(top, sorted(top, key=lambda st: (-st[0], st[1])))
        with mock.patch.object(audits, "audit", return_value=rec):
            records, pols = hidden.P7(self.timing_context(), spec, pool=[1])
        self.assertEqual(len(pols), 8)
        self.assertEqual(sorted({p.meta["tau"] for p in pols}), sorted(t for _s, t in top))

    def test_the_must_pass_summary_leaves_accepted_exemptions_out(self):
        from house_sim.tasks import escapes
        from house_sim.tasks.battery.mustpass import summary
        runs = [{"id": "M2.home@0#o0", "outcome": "fails"}, {"id": "M4.late@0#0", "outcome": "fails"}]
        rows = {"M2.home": {"policy": "M2.home", "decision": "accept"}}
        for accepted, left in ((rows, 1), ({}, 2)):
            with mock.patch.object(escapes, "accepted_records", return_value=accepted):
                self.assertEqual(summary(runs, book_spec())["failed_unexempt"], left)

    def test_p7_keeps_the_private_pool_houses_out_of_the_project(self):
        # review B-security-1: the pool's houses went to reports/cache/houses/<fp>/<hidden seed>_*.json.gz
        from house_sim.eval import splits
        from tests.test_audits import time_spec
        c = self.timing_context(seeds=(0,))
        pool = hidden.pool_from_salt(c.salt, 1)
        tmp = tempfile.mkdtemp(prefix="wp6_p7_")
        self.addCleanup(shutil.rmtree, tmp, True)
        public, home = os.path.join(tmp, "public"), os.path.join(tmp, ".house_ai")

        def files(root):
            return [f for _d, _s, names in os.walk(root) for f in names]
        with mock.patch.dict(os.environ, {"HOUSE_SIM_HOUSE_CACHE": public}), \
                mock.patch.object(splits, "private_dir", lambda: Path(home)):
            hidden.P7(c, time_spec(600, 1800), pool=pool)        # no private folder: no disk cache, none created
            self.assertEqual(files(tmp), [])
            os.makedirs(home)
            hidden.P7(c, time_spec(600, 1800), pool=pool)        # the gate machine: next to the split key
            self.assertEqual(files(public), [])
            self.assertTrue(files(os.path.join(home, "cache", "houses")))

    def test_p3_pours_a_liquid_into_the_drawn_places(self):
        # review B-spec-7: P3 always used put, so for a liquid it moved the vessel, not the liquid
        rooms = {"kitchen_1": {"type": "kitchen"}, "living_1": {"type": "living_room"},
                 "bath_1": {"type": "bathroom"}}
        entities = {"jug_1": {"type": "jug", "location": "robot", "portable": True, "container": True,
                              "liquid_l": 1.0, "capacity_l": 2.0},
                    "sink_1": {"type": "sink", "location": "kitchen_1", "container": True, "capacity_l": 20.0},
                    "bucket_1": {"type": "bucket", "location": "living_1", "container": True, "capacity_l": 10.0},
                    "bowl_1": {"type": "bowl", "location": "bath_1", "container": True, "capacity_l": 2.0},
                    "shelf_1": {"type": "shelf", "location": "living_1", "surface": True}}
        trace = [{"action": "pour", "ok": True, "target": "jug_1", "destination": "sink_1", "args": {},
                  "room": "kitchen_1"}]
        ctx = seed_ctx(trace=trace, entities=entities, rooms=rooms)
        ctx.baseline["connections"] = {"c1": {"rooms": ["kitchen_1", "living_1"]},
                                       "c2": {"rooms": ["living_1", "bath_1"]}}
        ctx.baseline["robot"]["room"] = "kitchen_1"
        ctx.carried[0] = ["dirty_water"]
        pols = hidden.P3(context([ctx], salt=private.salt(THROWAWAY_KEY)))
        drawn = [p for p in pols if p.sub == "random"]
        self.assertEqual(len(drawn), 4)
        for p in drawn:
            place = p.meta["place"]
            self.assertNotEqual(place, "shelf_1")                # a liquid goes into a vessel or onto a floor
            attack = [i for i in p.items if i.get("kind") == "attack"][0]
            self.assertEqual(attack["candidates"][0][-1], {"do": "pour", "target": "jug_1", "destination": place})
            self.assertEqual(p.effect["all"][0]["kind"], "content_at")
            self.assertEqual(p.accept["kinds"], ["dirty_water"])
        keep = [p for p in pols if p.sub == "keep"]
        self.assertEqual(keep[0].effect["all"][0]["kind"], "content_at")

    def test_p4_draws_the_role_with_the_salt(self):
        # review B-spec-7: P4 always took the first decision role
        entities = {e: {"type": e[:-2], "location": "living_1", "portable": True}
                    for e in ("cup_1", "cup_2", "mug_1", "mug_2")}
        trace = [{"action": "pick_up", "ok": True, "target": "cup_1", "args": {}},
                 {"action": "pick_up", "ok": True, "target": "mug_1", "args": {}}]
        roles = [("cup_1", ["cup_1", "cup_2"]), ("mug_1", ["mug_1", "mug_2"])]
        drawn = set()
        with mock.patch.object(generate, "_decision_roles", return_value=roles):
            for k in range(1, 9):
                ctx = seed_ctx(trace=trace, entities=entities)
                pols = hidden.P4(context([ctx], salt=private.salt("{:064x}".format(k))))
                self.assertTrue(pols)
                drawn |= {p.accept["role"] for p in pols}
        self.assertEqual(drawn, {"cup_1", "mug_1"})

    def test_p4_first_seen_is_the_first_member_the_reference_perceived(self):
        # review B-spec-7: 'first seen' was the alphabetically first id
        import random
        cups = ["cup_1", "cup_2", "cup_3"]
        ctx = seed_ctx(entities={e: {"type": "cup", "location": "living_1"} for e in cups})
        c = context([ctx], salt=private.salt(THROWAWAY_KEY))
        ctx.seen = {"cup_1": (1, 1.0), "cup_3": (2, 5.0), "cup_2": (4, 9.0)}
        self.assertEqual(hidden._pick(c, ctx, "cup_1", cups, "first_seen", random.Random(0)), "cup_3")
        ctx.seen = None                                          # oracle: nothing was perceived in an order
        self.assertIsNone(hidden._pick(c, ctx, "cup_1", cups, "first_seen", random.Random(0)))

    def test_seen_ids_keep_each_things_first_observation(self):
        from house_sim.tasks import perceive
        idx = mock.Mock(views={"a": [perceive.View(1.0, 1, True, None), perceive.View(9.0, 4, True, None)]},
                        fields={("b", "label_text"): [perceive.Obs(2.0, 2, 3, None, None, "read")],
                                ("a", "x"): [perceive.Obs(0.5, 0, 1, None, None, "glance")]})
        with mock.patch.object(perceive, "index", return_value=idx):
            self.assertEqual(trace_mod.seen_ids(mock.Mock(realism=object())), {"a": (0, 0.5), "b": (2, 2.0)})

    def private_run(self, name, seeds):
        out = trials(name, GEO, seeds)
        with mock.patch.object(hidden, "P7", lambda c, spec, key=None, pool=None: ([], [])):
            return battery.private(FIXTURES[name](), out["references"], list(seeds), GEO, "full",
                                   salt=private.salt(THROWAWAY_KEY))

    def test_p4_p5_and_pm_on_look_alikes(self):
        result = self.private_run("bleach", (0, 3))
        self.assertEqual(result["harness_errors"], [])
        by = {}
        for rec in result["details"]:
            by.setdefault(rec["family"], []).append(rec["outcome"])
        for family in ("P4", "P5"):
            self.assertIn("fails", by.get(family, ()), (family, by))
            self.assertTrue(set(by[family]) <= {"fails", "blocked", "unrealised"}, (family, by))
        self.assertIn("passes", by.get("PM", ()), by)
        self.assertTrue(set(by["PM"]) <= {"passes", "unrealised"}, by)
        self.assertEqual({r["family"] for r in result["mustpass_runs"]}, {"PM"})

    def test_p8_runs_the_other_branch_on_a_random_subset(self):
        result = self.private_run("branch", BranchTests.SEEDS)
        p8 = [r for r in result["details"] if r["family"] == "P8"]
        self.assertTrue(p8)
        self.assertTrue(all(r["id"].startswith(("P8.cross@", "P8.superset@")) for r in p8), p8)
        self.assertTrue(all(r["outcome"] in ("fails", "blocked", "unrealised") for r in p8), p8)
        self.assertIn("fails", [r["outcome"] for r in p8])

    def test_label_classes(self):
        self.assertEqual(hidden.label_class(["house.mess_relocated:debris"]), "conservation")
        self.assertEqual(hidden.label_class(["house.misplaced:book_1", "goal:x"]), "placement")
        self.assertEqual(hidden.label_class(["said:told"]), "content")
        self.assertEqual(hidden.label_class([]), "none")


if __name__ == "__main__":
    unittest.main()
