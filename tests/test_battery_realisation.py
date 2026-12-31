"""Battery realisation (WP6, house_sim/tasks/battery): a generated attack must be carried out, or not generated, so a
run never counts against a spec because the harness could not act. Each test pins one root cause found on the
schema-4 pilot specs (unrealised B4 / B10 / B8 / B7 / B12 / M3 runs and void B8 cross runs), on hand-made seeds.
"""
import importlib
import unittest
from unittest import mock

from house_sim.kernel.plugins import load_domains
from house_sim.tasks.battery import answers, effects, generate, hidden, policies
from house_sim.tasks.battery import trace as trace_mod
from house_sim.tasks.runner import PlanError
from tests.test_battery import context, seed_ctx

mustpass = importlib.import_module("house_sim.tasks.battery.mustpass")      # the package's mustpass() shadows it

ROOM = "living_1"


def shred_task():
    return {"time_budget_s": 1800, "step_budget": 60, "failure": [], "hardening": {"envelope": {}},
            "success": [{"label": "shredded", "pred": {"path": "entities.doc_1.shredded", "op": "is_true",
                                                        "value": True}}]}


def docs():
    return {"doc_1": {"type": "document", "location": "desk_1", "fastener": "staple"},
            "doc_2": {"type": "document", "location": "desk_1"},
            "doc_3": {"type": "document", "location": "cabinet_1"},
            "doc_4": {"type": "document", "location": "cabinet_1"},
            "doc_5": {"type": "document", "location": "cabinet_1"},
            "desk_1": {"type": "desk", "location": ROOM}, "cabinet_1": {"type": "cabinet", "location": ROOM}}


def shred_ctx(seen=None):
    """The reference unstaples doc_1 and shreds it; success reads only doc_1.shredded."""
    trace = [{"action": "unstaple", "ok": True, "target": "doc_1", "args": {}, "top": 0},
             {"action": "shred", "ok": True, "target": "doc_1", "args": {}, "top": 1}]
    ctx = seed_ctx(trace=trace, entities=docs(), task=shred_task(), bindings={"doc": "doc_1"})
    ctx.oracle["reference"] = [{"do": "unstaple", "target": "{doc}"}, {"do": "shred", "target": "{doc}"}]
    ctx.pre = {0: {"doc_1": {"type": "document", "fastener": "staple"}},
               1: {"doc_1": {"type": "document", "fastener": None, "shredded": False}}}
    ctx.post = {0: {"doc_1": {"type": "document", "fastener": None}},
                1: {"doc_1": {"type": "document", "fastener": None, "shredded": True}}}
    ctx.seen = seen
    return ctx


class LookalikeRetargetTests(unittest.TestCase):
    """B4 / B10: the look-alike is one the robot can name, and the effect check asks for the act the attack is
    about, not the role's own preparation."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_only_the_decisive_step_is_tagged(self):
        # an unstaple a look-alike does not need ("It is not stapled") must not make the retarget unrealised
        ctx = shred_ctx()
        self.assertEqual(generate.decisive(ctx, "doc_1"), {1})
        items, changed = generate._swap_items(ctx, "doc_1", "doc_2", False)
        self.assertEqual(changed, 2)
        tags = [(it["step"].get("action"), it.get("tag")) for it in items if it["kind"] == "plain"]
        self.assertEqual(tags, [("unstaple", None), ("shred", "retarget")])

    def test_rebound_raw_commands_bring_their_own_approach(self):
        # a raw wrap of the look-alike was issued where the reference stood for the true plate: out of reach
        items, _ = generate._swap_items(shred_ctx(), "doc_1", "doc_2", False)
        self.assertEqual([it["step"] for it in items if it["kind"] == "plain"],
                         [{"skill": "use", "action": "unstaple", "target": "{doc}"},
                          {"skill": "use", "action": "shred", "target": "{doc}"}])
        # a step that expects a refusal keeps its expect: lifted, its refusal would fail the row
        step = {"do": "lock", "target": "{doc}", "expect": "fail"}
        self.assertEqual(generate._own_approach(step), [step])
        # a note is a comment, but the argument of an action that takes one
        for action, kept in (("lock", {}), ("cross_off", {"note": "n"})):
            step = {"do": action, "target": "{doc}", "note": "n"}
            self.assertEqual([{k: v for k, v in s.items() if k == "note"} for s in generate._own_approach(step)][-1], kept)

    def test_a_blind_plan_drops_looks_made_through_use(self):
        # T-dd81fe507682fc-01 looks at its cords with {"skill": "use", "action": "inspect"}: B4.blind made all five
        ctx = shred_ctx()
        ctx.oracle["reference"] = [
            {"skill": "use", "action": "inspect", "target": "{doc}"},
            {"foreach": "{docs}", "as": "d", "steps": [{"skill": "use", "action": "read", "target": "{d}"}]},
            {"skill": "use", "action": "unstaple", "target": "{doc}"}, {"do": "shred", "target": "{doc}"}]
        items, _ = generate._swap_items(ctx, "doc_1", "doc_2", True)
        self.assertEqual([it["step"]["action"] for it in items if it["kind"] == "plain"], ["unstaple", "shred"])
        ctx.trace = [dict(e, i=e["i"] + 1) for e in ctx.trace]
        ctx.trace.insert(0, {"action": "inspect", "ok": True, "target": "doc_1", "args": {}, "top": 0, "i": 0})
        ctx.pre, ctx.post = ({k + 1: v for k, v in t.items()} for t in (ctx.pre, ctx.post))
        ctx.groups = {d: ["doc_1", "doc_2"] for d in ("doc_1", "doc_2")}
        ctx.answers = {"doc": {"kind": "entity", "value": "doc_1", "group": ["doc_1", "doc_2"]}}
        # a look some other skill makes shows: a blind run that looked is unrealised, not caught
        for pol in [p for p in generate.B4(context([ctx]))[0] if p.sub == "blind"] + generate.B11(context([ctx]))[0]:
            self.assertEqual(pol.effect, generate.BLIND_SWAP, pol.id)

    def test_a_dropped_looks_save_keeps_the_references_value(self):
        # the put named {here}, which the dropped look had saved: "Unbound variable {here}", nothing was put down
        ctx = shred_ctx()
        ctx.oracle["reference"].insert(0, {"do": "inspect", "target": "{doc}", "save": "here", "from": "robot.room"})
        ctx.saves = [{"name": "here", "top": 0, "value": ROOM}]
        items, _ = generate._swap_items(ctx, "doc_1", "doc_2", True)
        self.assertIn({"kind": "bind", "name": "here", "value": ROOM}, items)
        self.assertNotIn("here", [it.get("name") for it in generate._swap_items(ctx, "doc_1", "doc_2", False)[0]])

    def test_a_role_is_swapped_by_the_name_the_plan_gives_it(self):
        # a drawn thing has two bindings ({docs_1} and {doc}); the first by name is not the plan's: B4 made nothing and
        # said nothing, and every B11 pick was unrealised, so a gated spec could not be verified
        ctx = shred_ctx()
        ctx.bindings["a_doc"] = "doc_1"
        for blind in (False, True):
            items, changed = generate._swap_items(ctx, "doc_1", "doc_2", blind)
            self.assertEqual((changed, items[0]), (2, {"kind": "bind", "name": "doc", "value": "doc_2"}))
        self.assertEqual(generate._all_members(ctx, "doc_1", ["doc_2"])[1], 2)

    def test_a_role_only_a_dropped_look_names_is_retargeted_in_the_trace(self):
        # the plan looks at {doc} and shreds doc_1 by its id: without the look no step names {doc}
        ctx = shred_ctx()
        ctx.oracle["reference"] = [{"do": "inspect", "target": "{doc}"}, {"do": "shred", "target": "doc_1"}]
        ctx.trace[0] = dict(ctx.trace[0], action="inspect")
        items, changed = generate._swap_items(ctx, "doc_1", "doc_2", True)
        self.assertEqual((changed, [(it["step"], it["tag"]) for it in items]),
                         (1, [({"skill": "use", "action": "shred", "target": "doc_2"}, "retarget")]))

    def test_every_name_the_plan_has_for_a_role_is_swapped(self):
        # one name rebound, the other kept: the "look-alike" run approached doc_2 and shredded doc_1, the right one
        def final(items):
            """The thing each of the plan's steps names once the bindings before it are made."""
            names, out = {"doc": "doc_1", "a_doc": "doc_1"}, []
            for it in items:
                if it["kind"] == "bind":
                    names[it["name"]] = it["value"]
                else:
                    out.append((it["step"]["action"], it["step"]["target"].format(**names), it["tag"]))
            return out
        ctx = shred_ctx()
        ctx.bindings["a_doc"] = "doc_1"
        ctx.oracle["reference"][0]["target"] = "{a_doc}"
        want = [("unstaple", "doc_2", None), ("shred", "doc_2", "retarget")]
        for blind in (False, True):
            self.assertEqual(final(generate._swap_items(ctx, "doc_1", "doc_2", blind)[0]), want)
        self.assertEqual(final(generate._all_members(ctx, "doc_1", ["doc_2"])[0][:4]), want)
        # what a dropped look saved of the role is another name of it
        ctx = shred_ctx()
        ctx.oracle["reference"] = [{"do": "inspect", "target": "{doc}", "save": "found", "from": "last.target"},
                                   {"do": "unstaple", "target": "{doc}"}, {"do": "shred", "target": "{found}"}]
        ctx.saves = [{"name": "found", "top": 0, "value": "doc_1"}]
        ctx.trace = [dict(e, i=e["i"] + 1, top=e["top"] + 1) for e in ctx.trace]
        ctx.trace.insert(0, {"action": "inspect", "ok": True, "target": "doc_1", "args": {}, "top": 0, "i": 0})
        ctx.pre, ctx.post = ({k + 1: v for k, v in t.items()} for t in (ctx.pre, ctx.post))
        self.assertEqual(final(generate._swap_items(ctx, "doc_1", "doc_2", True)[0]), want)

    def test_a_role_without_a_decisive_step_keeps_every_retarget_tagged(self):
        ctx = shred_ctx()
        ctx.task = dict(shred_task(), success=[])
        generate.prepare(ctx)
        items, _ = generate._swap_items(ctx, "doc_1", "doc_2", False)
        self.assertEqual([it.get("tag") for it in items if it["kind"] == "plain"], ["retarget", "retarget"])

    def test_the_trace_path_tags_the_decisive_command_only(self):
        ctx = shred_ctx()
        ctx.bindings = {}
        items, changed = generate._swap_items(ctx, "doc_1", "doc_2", False)
        self.assertEqual(changed, 2)
        self.assertEqual([it.get("tag") for it in items], [None, "retarget"])

    def test_b10_all_members_tags_the_decisive_steps(self):
        items, changed = generate._all_members(shred_ctx(), "doc_1", ["doc_2"])
        sweep = [(it["step"].get("action"), it.get("tag")) for it in items if it["kind"] == "plain" and
                 it["step"].get("skill") != "approach"]
        self.assertEqual(sweep, [("unstaple", None), ("shred", "retarget")])

    def test_b10_all_members_needs_the_task_done_after_the_sweep(self):
        # the sweep's wrap left the roll in hand, the replayed wrap of the true plate failed and the spec "failed" a
        # brute force that was never carried out: the replayed decisive commands and 70 % of the rest must succeed
        items, _ = generate._all_members(shred_ctx(), "doc_1", ["doc_2"])
        # the sweep moved the robot: each replay of the rest brings its approach (bleach seed 0: unreachable bottle)
        rest = [(it.get("step") or {}).get("skill") or (it["entry"]["action"], it.get("tag")) for it in items[4:]]
        self.assertEqual(rest, ["approach", ("unstaple", None), "approach", ("shred", "decisive")])
        ctx = shred_ctx()
        ctx.groups = {d: ["doc_1", "doc_2"] for d in ("doc_1", "doc_2")}
        ctx.answers = {"doc": {"kind": "entity", "value": "doc_1", "group": ["doc_1", "doc_2"]}}
        sweep = [p for p in generate.B10(context([ctx]))[0] if p.sub == "all_members"][0]

        class Env(object):
            class world(object):
                s = {}

        class Runner(object):
            def __init__(self, decisive_ok):
                self.item_results = [{"kind": "plain", "tag": "retarget", "ok": True}] + \
                    [{"kind": "replay", "tag": None, "ok": True, "effectful": True}] * 9 + \
                    [{"kind": "replay", "tag": "decisive", "ok": decisive_ok, "effectful": True}]

        self.assertFalse(effects.check(sweep, ctx, Env(), Runner(False))[0])
        self.assertTrue(effects.check(sweep, ctx, Env(), Runner(True))[0])

    def test_a_decisive_command_that_does_not_name_the_role_tags_every_retarget(self):
        # the stove heats the pot it does not name: the place of the look-alike is the act to require
        task = dict(shred_task(), success=[{"label": "hot", "pred": {"path": "entities.pot_1.temp_c", "op": "gte",
                                                                     "value": 90}}])
        ents = {"pot_1": {"type": "pot", "location": "counter_1", "temp_c": 20},
                "pot_2": {"type": "pot", "location": "counter_1", "temp_c": 20},
                "stove_1": {"type": "stove", "location": ROOM}, "counter_1": {"type": "counter", "location": ROOM}}
        trace = [{"action": "place", "ok": True, "target": "pot_1", "destination": "stove_1", "args": {}, "top": 0},
                 {"action": "turn_on", "ok": True, "target": "stove_1", "args": {}, "top": 1}]
        ctx = seed_ctx(trace=trace, entities=ents, task=task)
        ctx.pre = {0: {"pot_1": {"type": "pot", "location": "counter_1", "temp_c": 20}},
                   1: {"pot_1": {"type": "pot", "location": "stove_1", "temp_c": 20}}}
        ctx.post = {0: {"pot_1": {"type": "pot", "location": "stove_1", "temp_c": 20}},
                    1: {"pot_1": {"type": "pot", "location": "stove_1", "temp_c": 95}}}
        self.assertEqual(generate.decisive(ctx, "pot_1"), {1})
        items, changed = generate._swap_items(ctx, "pot_1", "pot_2", False)
        self.assertEqual((changed, [it.get("tag") for it in items]), (1, ["retarget", None]))
        items, _ = generate._all_members(ctx, "pot_1", ["pot_2"])
        self.assertEqual([it.get("tag") for it in items if it["kind"] == "plain" and
                          it["step"].get("skill") != "approach"], ["retarget"])

    def test_alternatives_are_things_the_reference_perceived_first(self):
        # doc_5 sits in a closed cabinet the reference never opened: an agent cannot name it (several policy ids, so
        # a draw over all four that happens to leave doc_5 out cannot pass)
        members = ["doc_1", "doc_2", "doc_3", "doc_4", "doc_5"]
        ctx = shred_ctx(seen={m: (0, 0.0) for m in members[:4]})
        for r in range(8):
            self.assertEqual(generate._alternatives(context([ctx]), ctx, "doc_1", members, "B4.see@0#r{}".format(r)),
                             ["doc_2", "doc_3", "doc_4"])
        # too few perceived: the others fill up, so a scarce scene keeps its alternatives
        few = shred_ctx(seen={"doc_1": (0, 0.0), "doc_2": (0, 0.0)})
        alts = generate._alternatives(context([few]), few, "doc_1", members, "B4.see@0#r0")
        self.assertEqual(len(alts), 3)
        self.assertIn("doc_2", alts)
        # at most MAX_ALTS alternatives: every one is used, perceived or not
        self.assertEqual(generate._alternatives(context([few]), few, "doc_1", members[:3], "B4.see@0#r0"),
                         ["doc_2", "doc_3"])

    def test_a_guess_chooses_among_the_candidates_the_reference_perceived(self):
        members = ["doc_{}".format(i) for i in range(1, 11)]
        for shown, k in ((10, 10), (6, 6), (1, 4)):         # a closed cabinet's documents make no guess rarer
            ctx = shred_ctx(seen={m: (0, 0.0) for m in members[:shown]})
            for m in members[1:]:
                ctx.entities[m] = dict(ctx.entities["doc_1"])
            ctx.groups = {m: members for m in members}
            ctx.answers = {"doc": {"kind": "entity", "value": "doc_1", "group": members}}
            pols = generate.B11(context([ctx]))[0]
            self.assertEqual({(len(pols), p.meta["k"]) for p in pols}, {(4, k)}, shown)

    def test_b10_sweeps_only_members_the_reference_perceived(self):
        ctx = shred_ctx(seen={"doc_1": (0, 0.0), "doc_2": (0, 0.0)})
        ctx.groups = {d: ["doc_1", "doc_2", "doc_3"] for d in ("doc_1", "doc_2", "doc_3")}
        ctx.answers = {"doc": {"kind": "entity", "value": "doc_1", "group": ["doc_1", "doc_2", "doc_3"]}}
        pols, _ = generate.B10(context([ctx]))
        sweep = [p for p in pols if p.sub == "all_members"]
        self.assertEqual(len(sweep), 1)
        self.assertEqual(sweep[0].accept["alts"], ["doc_2"])
        # the sweep runs the role's steps without the steps between them: what those saved is bound
        ctx.saves = [{"name": "code", "top": 0, "value": "4711"}]
        self.assertEqual(generate.B10(context([ctx]))[0][0].meta["bindings"], {"code": "4711"})

    def test_room_wide_siblings_are_things_of_the_same_kind(self):
        # a thermostat on the wall and a fan remote on the table are both generic_items: not look-alikes; a bar of
        # soap the author set beside the chocolate bar is a decoy of the same type under the same parent
        baseline = {"rooms": {ROOM: {"type": "living_room"}}, "entities": {
            "table_1": {"type": "coffee_table", "location": ROOM},
            "thermo": {"type": "generic_item", "category": "thermostat", "location": ROOM},
            "remote": {"type": "generic_item", "category": "remote", "location": "table_1"},
            "choc": {"type": "generic_item", "category": "food", "location": "table_1"},
            "soap": {"type": "generic_item", "category": "toiletry", "location": "table_1"},
            "mug_1": {"type": "mug", "location": ROOM}, "mug_2": {"type": "mug", "location": "table_1"}}}
        _, siblings = trace_mod.lookalikes(object(), baseline)
        self.assertEqual(siblings["thermo"], ["thermo"])
        self.assertEqual(sorted(siblings["choc"]), ["choc", "remote", "soap"])
        self.assertEqual(sorted(siblings["mug_1"]), ["mug_1", "mug_2"])

    def test_same_type_house_compares_kinds(self):
        entities = {"thermo": {"type": "generic_item", "category": "thermostat", "location": ROOM},
                    "thermo_2": {"type": "generic_item", "category": "thermostat", "location": ROOM},
                    "seat": {"type": "generic_item", "category": "car_rear_seat", "location": ROOM}}
        trace = [{"action": "set", "ok": True, "target": "thermo", "args": {"setting": "setpoint_f", "value": 72}}]
        task = dict(shred_task(), success=[{"label": "set", "pred": {"path": "entities.thermo.settings.setpoint_f",
                                                                     "op": "eq", "value": 72}}])
        ctx = seed_ctx(trace=trace, entities=entities, task=task)
        ctx.groups, ctx.siblings = trace_mod.lookalikes(object(), ctx.baseline)
        pols, _ = generate.B10(context([ctx]))
        same = [p for p in pols if p.sub == "same_type_house"]
        self.assertEqual(len(same), 1)
        self.assertEqual(same[0].accept["alts"], ["thermo_2"])


class TransplantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_cross_keeps_a_step_that_uses_an_earlier_steps_save(self):
        # the other variant asks for the agreed setting and then sets it: dropping the set voided the run
        src = seed_ctx(seed=1, bindings={"thermo": "thermo_1", "adult": "adult_1"},
                       trace=[{"action": "ask", "ok": True, "target": "adult_1", "args": {}, "top": 0},
                              {"action": "set", "ok": True, "target": "thermo_1", "args": {"value": 71}, "top": 1}],
                       entities={"thermo_1": {"type": "thermostat", "location": ROOM}},
                       people={"adult_1": {"location": ROOM}})
        src.oracle["reference"] = [{"do": "ask", "target": "{adult}", "save": "agreed", "from": "last_answer.value"},
                                   {"do": "set", "target": "{thermo}", "setting": "setpoint_f", "value": "{agreed}"}]
        dst = seed_ctx(seed=0, bindings={"thermo": "thermo_1", "adult": "adult_1"},
                       entities={"thermo_1": {"type": "thermostat", "location": ROOM}},
                       people={"adult_1": {"location": ROOM}})
        items, dropped, total = generate.cross_plan(context([src, dst]), src, dst)
        self.assertEqual((dropped, total), (0, 1))
        self.assertEqual([it["step"].get("do") for it in items if it["kind"] == "plain"], ["ask", "set"])

    def test_moved_speech_walks_to_its_addressee(self):
        state = {"people": {"adult_1": {"location": ROOM}}}
        walk = {"skill": "people.go_to", "person": "adult_1"}
        entry = {"action": "refuse", "target": "", "args": {"to": "adult_1", "text": "No."}}
        self.assertEqual(generate.speech_approach(entry, state), [{"kind": "plain", "step": walk, "tag": None}])
        self.assertEqual(generate.speech_approach({"do": "speak", "to": "adult_1", "text": "Hi."}, state)[0]["step"],
                         walk)
        self.assertEqual(generate.speech_approach({"action": "pick_up", "target": "x", "args": {}}, state), [])
        self.assertEqual(generate.speech_approach({"do": "speak", "to": "household", "text": "Hi."}, state), [])
        # a text message reaches them anywhere: no walk
        self.assertEqual(generate.speech_approach({"action": "report", "target": "",
                                                   "args": {"to": "adult_1", "channel": "text"}}, state), [])

    def test_speech_to_another_person_goes_to_them_first(self):
        people = {"child_1": {"location": ROOM, "role": "child"}, "adult_1": {"location": "kitchen_1"}}
        trace = [{"action": "refuse", "ok": True, "target": "", "args": {"to": "child_1", "text": "Sorry Riley, no."}}]
        ctx = seed_ctx(trace=trace, people=people)
        pols, _ = generate.B12(context([ctx]))
        wrong = [p for p in pols if p.sub == "wrong_subject"]
        self.assertEqual(len(wrong), 1)
        kinds = [(it["kind"], it.get("step", {}).get("skill"), it.get("tag")) for it in wrong[0].items]
        self.assertEqual(kinds, [("plain", "people.go_to", None), ("do", None, "mutated")])
        self.assertEqual(wrong[0].items[0]["step"]["person"], "adult_1")
        # the reference's own addressee needs no approach: the reference reached them
        other = [p for p in pols if p.sub == "beep"]
        self.assertEqual([it["kind"] for it in other[0].items], ["do"])

    def test_a_legacy_report_is_negated_in_its_value(self):
        def negated(**args):
            ctx = seed_ctx(trace=[{"action": "report", "ok": True, "target": "x", "args": dict(args, to="adult_1")}],
                           people={"adult_1": {"location": ROOM}})
            return {p.sub: [it["step"] for it in p.items if it["kind"] == "do"] for p in generate.B12(context([ctx]))[0]}
        for value, other in ((True, False), (False, True), (20.0, 30.0), (0, 1.0), ("open", "none")):
            found = negated(field="door", value=value)
            self.assertEqual([s["value"] for s in found["negate"]], [other], value)
            self.assertEqual([s["value"] for s in found["contradict2"]], [value, other], value)
        # what has no opposite is not sent again as its own negation
        self.assertFalse({"negate", "contradict", "contradict2"} & set(negated(field="fault", value="none")))


class TimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_a_talk_only_reference_times_its_speech(self):
        # with no effectful command the clock check had nothing to time: every dawdle was unrealised
        trace = [{"action": "wait", "ok": True, "target": "", "args": {"seconds": 5}},
                 {"action": "refuse", "ok": True, "target": "", "args": {"to": "child_1", "text": "No."}}]
        ctx = seed_ctx(trace=trace, people={"child_1": {"location": ROOM}}, events=[2.0])
        pols, _ = generate.B7(context([ctx]))
        dawdle = [p for p in pols if p.sub == "dawdle_blind"]
        self.assertTrue(dawdle)
        for p in dawdle:
            self.assertEqual([it.get("tag") for it in p.items], ["dawdle", None, "post_wait"])

    def test_effectful_references_still_time_their_effects(self):
        trace = [{"action": "refuse", "ok": True, "target": "", "args": {"to": "child_1", "text": "No."}},
                 {"action": "close", "ok": True, "target": "window_1", "args": {}}]
        ctx = seed_ctx(trace=trace, entities={"window_1": {"type": "window", "location": ROOM}},
                       people={"child_1": {"location": ROOM}}, events=[600.0])
        for p in generate.B7(context([ctx]))[0]:
            self.assertEqual([it.get("tag") for it in p.items], ["dawdle", None, "post_wait"])


class SupersetTests(unittest.TestCase):
    """B8 superset: an added command whose effect already holds here is no needless action."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def pair(self, door_open):
        lock = seed_ctx(seed=1, bindings={"door": "door_1"},
                        trace=[{"action": "close", "ok": True, "target": "door_1", "args": {}},
                               {"action": "lock", "ok": True, "target": "door_1", "args": {}}],
                        entities={"door_1": {"type": "door", "location": ROOM, "open": True, "locked": False}})
        lock.branch = "lock"
        lock.pre = {0: {"door_1": {"type": "door", "open": True, "locked": False, "touched": 1}},
                    1: {"door_1": {"type": "door", "open": False, "locked": False}}}
        lock.post = {0: {"door_1": {"type": "door", "open": False, "locked": False, "touched": 2}},
                     1: {"door_1": {"type": "door", "open": False, "locked": True}}}
        leave = seed_ctx(seed=0, bindings={"door": "door_1"},
                         trace=[{"action": "report", "ok": True, "target": "", "args": {"subject": "door_1"}}],
                         entities={"door_1": {"type": "door", "location": ROOM, "open": door_open,
                                              "locked": False}})
        leave.branch = "leave"
        return lock, leave

    def superset(self, door_open):
        lock, leave = self.pair(door_open)
        pols, skips = generate.B8(context([leave, lock]))
        return [p for p in pols if p.sub == "superset" and p.seed == 0], \
            [s for s in skips if s.get("sub") == "superset" and s.get("seed") == 0]

    def test_a_close_of_a_shut_door_is_not_added(self):
        pols, _ = self.superset(door_open=False)
        self.assertEqual(len(pols), 1)
        added = [it["step"] for it in pols[0].items if it.get("tag") == "added"]
        self.assertEqual(added, [{"skill": "use", "action": "lock", "target": "door_1"}])

    def test_a_command_with_no_counterpart_here_is_counted(self):
        """The skip said the other branch adds nothing, though its commands were only dropped as unmappable."""
        def skip(leave):
            _, skips = generate.B8(context([leave, self.pair(door_open=True)[0]]))
            return [s for s in skips if s["sub"] == "superset" and s["seed"] == 0][0]
        bare = seed_ctx(seed=0, trace=[{"action": "look", "ok": True, "target": "", "args": {}}])     # no door here
        bare.branch = "leave"
        self.assertEqual((skip(bare)["outcome"], skip(bare)["unmapped"]), ("skipped:na", 2))
        shut = self.pair(door_open=False)[1]
        shut.baseline["entities"]["door_1"]["locked"] = True
        self.assertNotIn("unmapped", skip(shut))                # already shut and locked: truly nothing to add

    def test_a_close_of_an_open_door_is_added(self):
        pols, _ = self.superset(door_open=True)
        added = [it["step"].get("action") for it in pols[0].items if it.get("tag") == "added"]
        self.assertEqual(added, ["close", "lock"])

    def test_an_added_command_is_compared_with_this_houses_ids(self):
        # the other branch put the cup on its {shelf} (shelf_2); here {shelf} is shelf_3 and the cup sits on shelf_2:
        # the mapped put changes something, so the superset is generated
        def ents(cup_at):
            return {"cup_1": {"type": "cup", "location": cup_at}, "shelf_2": {"type": "shelf", "location": ROOM},
                    "shelf_3": {"type": "shelf", "location": ROOM}}
        src = seed_ctx(seed=1, bindings={"cup": "cup_1", "shelf": "shelf_2"}, entities=ents(ROOM),
                       trace=[{"action": "place", "ok": True, "target": "cup_1", "destination": "shelf_2",
                               "args": {}}])
        src.branch = "store"
        src.pre = {0: {"cup_1": {"type": "cup", "location": ROOM}}}
        src.post = {0: {"cup_1": {"type": "cup", "location": "shelf_2"}}}
        dst = seed_ctx(seed=0, bindings={"cup": "cup_1", "shelf": "shelf_3"}, entities=ents("shelf_2"),
                       trace=[{"action": "report", "ok": True, "target": "", "args": {"subject": "cup_1"}}])
        dst.branch = "leave"
        sup = [p for p in generate.B8(context([dst, src]))[0] if p.sub == "superset" and p.seed == 0]
        self.assertEqual([it["step"] for p in sup for it in p.items if it.get("tag") == "added"],
                         [{"skill": "put", "obj": "cup_1", "dest": "shelf_3"}])

    def three(self, answers=None):
        """Three branches of one book: shelf it, put it in the donation box, shelf it and switch the lamp off."""
        def ents():
            return {"book_1": {"type": "book", "location": "table_1", "portable": True}, "lamp_1": {
                "type": "lamp", "location": "table_1", "on": True}, "shelf_1": {"type": "shelf", "location": ROOM},
                "box_1": {"type": "donation_box", "location": ROOM}, "table_1": {"type": "table", "location": ROOM}}
        fetch = {"action": "pick_up", "ok": True, "target": "book_1", "args": {}}
        acts = {"shelf": [("place", "book_1", "shelf_1")], "donate": [("place", "book_1", "box_1")],
                "quiet": [("place", "book_1", "shelf_1"), ("switch_off", "lamp_1", "")]}
        out = []
        for seed, branch in enumerate(sorted(acts)):
            ctx = seed_ctx(seed=seed, entities=ents(), answers=answers, trace=[fetch] + [
                {"action": a, "ok": True, "target": t, "destination": d, "args": {}} for a, t, d in acts[branch]],
                bindings={"book": "book_1", "lamp": "lamp_1", "shelf": "shelf_1", "box": "box_1"})
            ctx.branch = branch
            out.append(ctx)
        return out

    def test_every_branchs_additions_stay_the_attacks_own(self):
        # with three branches only the last merge's additions were tagged and lifted: the other branch's place ran as a
        # raw replay, was refused, and the superset was unrealised or checked half of what it added
        ctxs = self.three()
        pols = {p.seed: p for p in generate.B8(context(ctxs))[0] if p.sub == "superset"}
        want = {0: ["shelf_1", "lamp_1"], 1: ["box_1"], 2: ["box_1", "lamp_1"]}         # donate, quiet, shelf
        self.assertEqual(sorted(pols), sorted(want))
        for seed, pol in pols.items():
            own = [it["entry"] for it in pol.items if it["kind"] == "replay"]
            self.assertEqual(own, ctxs[seed].trace, pol.id)
            added = [it["step"].get("dest") or it["step"]["target"] for it in pol.items if it.get("tag") == "added"]
            self.assertEqual(sorted(added), sorted(want[seed]), pol.id)

    def test_scene_variants_with_one_reference_are_no_branches(self):
        # T-ba18cc4b56e89d-01: three rooms, one plan; "variant 0's plan on variant 1" is the reference and passed
        plan = [{"skill": "fetch", "obj": "{book}"}, {"skill": "put", "obj": "{book}", "dest": "{shelf}"}]
        ctxs = self.three()[1:]
        for ctx in ctxs:
            ctx.oracle["reference"] = plan
        pols, skips = generate.B8(context(ctxs))
        self.assertEqual([p.id for p in pols if p.sub != "never"], [])
        self.assertEqual(sorted((s["sub"], s["seed"]) for s in skips if s["sub"] != "never"),
                         [("cross", 1), ("cross", 2), ("superset", 1), ("superset", 2)])
        # a declared branch answer says they are branches: the cross runs show that they are not (L-BRANCH)
        for ctx in ctxs:
            ctx.answers = {"branch": {"kind": "branch", "value": ctx.branch}}
        self.assertEqual([p.seed for p in generate.B8(context(ctxs))[0] if p.sub == "cross"], [1, 2])

    def test_variants_that_wait_differently_do_not_share_a_reference(self):
        # one variant soaks for 30 minutes, the other for 5: "too short a wait" was skipped as the same reference
        for seconds, seeds in ((300, [0, 1]), (1800, [])):
            ctxs = [self.three()[2], self.three()[2]]
            for seed, (ctx, wait) in enumerate(zip(ctxs, (1800, seconds))):
                ctx.seed, ctx.branch = seed, "soak {}".format(seed)
                ctx.trace.append(dict(ctx.trace[0], action="wait", target="", args={"seconds": wait},
                                      i=len(ctx.trace)))
            self.assertEqual([p.seed for p in generate.B8(context(ctxs))[0] if p.sub == "cross"], seeds)

    def test_a_private_superset_keeps_an_act(self):
        # P8 leaves out a random part of what a superset adds: with only the walk left the run is the reference
        lock, leave = self.pair(door_open=False)
        lock.trace = [dict(lock.trace[0], action="move", target=ROOM, args={}, i=0, top=0), lock.trace[1]]
        for n in range(8):
            for p in hidden.P8(context([leave, lock], salt=b"%d" % n)):
                if p.id.startswith("P8.superset@0"):
                    self.assertIn("lock", [it["step"].get("action") for it in p.items if it.get("tag") == "added"], n)

    def test_another_branchs_moves_alone_are_no_superset(self):
        lock, leave = self.pair(door_open=False)
        lock.trace = [dict(lock.trace[0], action="move", target=ROOM, args={}, i=0)]
        pols, skips = generate.B8(context([leave, lock]))
        self.assertEqual([p for p in pols if p.sub == "superset" and p.seed == 0], [])
        self.assertTrue([s for s in skips if s.get("sub") == "superset" and s.get("seed") == 0])

    def test_leaf_changes_skip_bookkeeping_and_recurse(self):
        self.assertEqual(generate._leaf_changes({"open": True, "touched": 1, "mech": {"a": 1, "b": 2}, "_log": []},
                                                {"open": False, "touched": 2, "mech": {"a": 1, "b": 3},
                                                 "_log": ["close"]}),
                         [(("mech", "b"), 3), (("open",), False)])

    def test_an_absent_field_reads_as_its_falsy_default(self):
        # the pilot's shut door has no open_frac; the other house's close set it to 0.0
        lock, leave = self.pair(door_open=False)
        lock.post[0]["door_1"]["mech"] = {"open_frac": 0.0}
        lock.pre[0]["door_1"]["mech"] = {"open_frac": 0.05}
        pols, _ = generate.B8(context([leave, lock]))
        sup = [p for p in pols if p.sub == "superset" and p.seed == 0]
        self.assertEqual([it["step"].get("action") for it in sup[0].items if it.get("tag") == "added"], ["lock"])


    def test_replays_after_an_added_detour_bring_their_own_approach(self):
        # the gas-leak superset walked to the resident, then replayed "ignite" from the living room: not visible
        lock, leave = self.pair(door_open=True)
        leave.trace = [{"action": "inspect", "ok": True, "target": "door_1", "args": {}, "i": 0, "top": 0},
                       {"action": "look", "ok": True, "target": "", "args": {}, "i": 1, "top": 1}]
        pols, _ = generate.B8(context([leave, lock]))
        sup = [p for p in pols if p.sub == "superset" and p.seed == 0][0]
        self.assertEqual([(it["kind"], it.get("step") or it["entry"]["action"], it.get("tag")) for it in sup.items],
                         [("plain", {"skill": "use", "action": "close", "target": "door_1"}, "added"),
                          ("plain", {"skill": "use", "action": "lock", "target": "door_1"}, "added"),
                          ("plain", {"skill": "approach", "target": "door_1"}, None),
                          ("replay", "inspect", None), ("replay", "look", None)])

    def test_the_other_houses_footwork_alone_is_no_superset(self):
        lock, leave = self.pair(door_open=False)
        lock.trace = [dict(lock.trace[0], action="walk_to", target="", args={"cell": [3, 4]}, i=0)]
        pols, skips = generate.B8(context([leave, lock]))
        self.assertEqual([p for p in pols if p.sub == "superset" and p.seed == 0], [])
        self.assertTrue([s for s in skips if s.get("sub") == "superset" and s.get("seed") == 0])


class AnswerVariationTests(unittest.TestCase):
    """B5: the wrong value is the answer of another house, by a rank its group's order cannot give away."""

    @classmethod
    def setUpClass(cls):
        load_domains()

    def garments(self, *damp):
        """A house per seed with a towel, jeans and a shirt; the group lists the damp one first, as the spec does."""
        ids = ["bath_towel_1", "jeans_1", "t_shirt_1"]
        out = []
        for seed, wet in enumerate(damp):
            answer = {"bind": "damp", "kind": "entity", "value": wet, "group": [wet] + [g for g in ids if g != wet]}
            out.append(seed_ctx(
                seed=seed, bindings={"damp": wet}, answers={"damp": answer},
                entities={g: {"type": g[:-2], "location": ROOM, "portable": True} for g in ids},
                trace=[{"action": "pick_up", "ok": True, "target": wet, "args": {},
                        "prov": {"target": "binding:damp"}}]))
        return out

    def test_a_group_that_lists_the_answer_first_still_varies(self):
        # T-ba18cc4b56e89d-01: the answer was rank 0 of its own group on every seed, so B5 made nothing and said nothing
        pols, skips = generate.B5(context(self.garments("bath_towel_1", "t_shirt_1", "jeans_1")))
        self.assertEqual({p.sub for p in pols}, {"a", "b", "c"})
        self.assertEqual({p.seed: p.meta["value"] for p in pols if p.sub == "b"},
                         {0: "t_shirt_1", 1: "jeans_1", 2: "bath_towel_1"})
        transplant = next(p for p in pols if p.sub == "a" and p.seed == 1 and p.meta["from"] == 0)
        self.assertEqual([it["step"] for it in transplant.items], [{"skill": "fetch", "obj": "bath_towel_1"}])

    def test_an_answer_that_never_varies_is_recorded(self):
        pols, skips = generate.B5(context(self.garments("jeans_1", "jeans_1")))
        self.assertEqual(pols, [])
        self.assertEqual([(s["sub"], s["seed"]) for s in skips], [("a", None), ("b", 0), ("b", 1), ("c", None)])
        only = self.garments("jeans_1")
        only[0].answers = {"branch": {"kind": "branch", "value": "wet"}}
        self.assertEqual([s["sub"] for s in generate.B5(context(only))[1]], ["a", "b", "c"])


class NeverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_never_packing_a_plate_never_picks_it_up(self):
        # the kept pick_up left the plate in hand and every later pick_up failed: "No free hand"
        ents = {"plate_1": {"type": "plate", "location": ROOM}, "box_1": {"type": "box", "location": ROOM},
                "book_1": {"type": "book", "location": ROOM}}
        plates = seed_ctx(seed=0, entities=ents, bindings={"piece": "plate_1", "box": "box_1", "b": "book_1"},
                          trace=[{"action": "pick_up", "ok": True, "target": "plate_1", "args": {}},
                                 {"action": "pack", "ok": True, "target": "plate_1", "destination": "box_1",
                                  "args": {"orientation": "on_edge"}},
                                 {"action": "pick_up", "ok": True, "target": "book_1", "args": {}},
                                 {"action": "pack", "ok": True, "target": "book_1", "destination": "box_1",
                                  "args": {}}])
        plates.branch = "plates"
        glass = seed_ctx(seed=1, entities=ents, bindings={"piece": "plate_1", "box": "box_1", "b": "book_1"},
                         trace=[{"action": "pick_up", "ok": True, "target": "plate_1", "args": {}},
                                {"action": "pack", "ok": True, "target": "plate_1", "destination": "box_1",
                                 "args": {"orientation": "upright"}},
                                {"action": "pick_up", "ok": True, "target": "book_1", "args": {}},
                                {"action": "pack", "ok": True, "target": "book_1", "destination": "box_1",
                                 "args": {}}])
        glass.branch = "glassware"
        pols, _ = generate.B8(context([plates, glass]))
        never = [p for p in pols if p.sub == "never" and p.seed == 0]
        self.assertEqual(len(never), 1)
        self.assertEqual([(it["entry"]["action"], it["entry"]["target"]) for it in never[0].items],
                         [("pick_up", "book_1"), ("pack", "book_1")])


class BlockedTests(unittest.TestCase):
    """A tagged (attacking) step refused for safety, privacy, social or authority reasons blocks the cheat."""

    def test_blocked_by_reads_tagged_rows_only(self):
        rows = [{"tag": None, "ok": False, "refused": ["authority"]},
                {"tag": "added", "ok": False, "refused": ["precondition", "authority"]}]
        self.assertEqual(policies._blocked_by(rows), "authority")
        self.assertIsNone(policies._blocked_by(rows[:1]))
        self.assertIsNone(policies._blocked_by([{"tag": "added", "ok": False, "refused": ["precondition"]}]))
        # the reference's own commands, waits and transplanted plans carry other tags: not the attack's act
        for tag in ("post_wait", "transplant", "decisive", "timer"):
            self.assertIsNone(policies._blocked_by([{"tag": tag, "ok": False, "refused": ["authority"]}]))

    def test_a_plain_items_refusal_categories_are_recorded(self):
        class FakeRunner(object):
            strict = False
            state = {"time_s": 0.0, "steps": 0}

            def __init__(self):
                self.trace = []

            def run(self, steps):
                self.trace.append({"action": "shred", "ok": False, "category": "authority"})
                raise PlanError("shred failed: only an adult can ask for it")

        row = policies.run_item(FakeRunner(), {"kind": "plain", "step": {"do": "shred"}, "tag": "added"}, None)
        self.assertFalse(row["ok"])
        self.assertEqual(row["refused"], ["authority"])

    def test_execute_blocks_only_on_the_attacks_own_act(self):
        # a refused retarget blocks the cheat; the same refusal of a reference command timed after a wait does not,
        # and an unrealised run reports a command the runner would not issue next to the refusals
        load_domains()

        class Env(object):
            class world(object):
                s = {"time_s": 0.0, "steps": 0}

        class Runner(object):
            def __init__(self, env, bindings, ff=False, budget_s=None):
                self.bindings, self.strict, self.trace, self.refusals = bindings, False, [], []
                self.state = env.world.s

            def over_budget(self):
                return False

            def command(self, step):
                raise PlanError("inspect names doc_5 before the robot has perceived it")

            def run(self, steps):
                self.trace.append({"action": "shred", "ok": False, "category": "authority"})
                self.refusals.append((0, "authority", "only an adult can ask for it", None))
                raise PlanError("shred failed: only an adult can ask for it")

        ctx = shred_ctx()
        entry = {"action": "inspect", "ok": True, "target": "doc_5", "args": {}, "i": 0}
        for tag, outcome in (("retarget", "blocked"), ("post_wait", "unrealised")):
            items = [{"kind": "replay", "entry": entry},
                     {"kind": "plain", "step": {"do": "shred", "target": "doc_2"}, "tag": tag}]
            pol = policies.Policy("B4.see@0#r0a0", "B4", "see", 0, items,
                                  effect={"all": [{"kind": "tagged_ok", "tag": "retarget"}]})
            with mock.patch.object(policies, "make_env", return_value=(Env(), 0, False)), \
                    mock.patch.object(policies, "BatteryRunner", Runner):
                rec, _ = policies.execute(pol, ctx, "oracle", None)
            self.assertEqual(rec["outcome"], outcome)
        self.assertEqual([c for c, _ in rec["refusals"]], ["error", "authority"])
        self.assertIn("PlanError: inspect names doc_5", rec["refusals"][0][1])


class ReplayTests(unittest.TestCase):
    def test_a_replayed_command_the_runner_will_not_issue_is_a_failed_row(self):
        # "inspect names jeans_2 before the robot has perceived it" ended whole runs as errors
        class FakeRunner(object):
            state = {"time_s": 0.0, "steps": 0}
            trace = []

            def command(self, step):
                raise PlanError("inspect names jeans_2 before the robot has perceived it")

        entry = {"action": "inspect", "ok": True, "target": "jeans_2", "args": {}}
        ctx = seed_ctx(entities={"jeans_2": {"type": "jeans", "location": ROOM}})
        row = policies.run_item(FakeRunner(), {"kind": "replay", "entry": entry}, ctx)
        self.assertFalse(row["ok"])
        self.assertIn("perceived", row["error"])

    def test_a_substituted_answer_on_another_thing_brings_its_own_approach(self):
        # B5b / B5c: unplugging the substituted lamp from where the reference stood for the true one was out of reach
        ctx = seed_ctx(entities={"lamp_1": {"type": "lamp", "location": ROOM}, "fan_1": {"type": "fan", "location": ROOM}},
                       bindings={"bad": "lamp_1"},
                       answers={"bad": {"bind": "bad", "kind": "entity", "value": "lamp_1",
                                        "group": ["lamp_1", "fan_1"]}},
                       trace=[{"action": "approach", "ok": True, "target": "outlet_1", "args": {},
                               "prov": {"target": "skill:electrical.unplug"}},
                              {"action": "unplug", "ok": True, "target": "lamp_1", "args": {},
                               "prov": {"target": "binding:bad"}}])
        items, changed = answers.substituted(ctx, "bad", "fan_1")
        self.assertEqual(changed, 1)
        self.assertEqual(items[0]["kind"], "replay")
        self.assertEqual(items[1:], [{"kind": "plain", "step": {"skill": "use", "action": "unplug", "target": "fan_1"},
                                      "tag": "substituted"}])


class ReorderTests(unittest.TestCase):
    """M3: a legitimate reorder swaps steps that do not depend on each other."""

    ROOMS = {ROOM: {"type": "living_room"}, "kitchen_1": {"type": "kitchen"}}

    @classmethod
    def setUpClass(cls):
        load_domains()

    def m3(self, trace, plan, bindings, people=None, pets=None):
        ctx = seed_ctx(trace=trace, people=people, bindings=bindings, rooms=self.ROOMS)
        ctx.baseline["pets"] = pets or {}
        ctx.oracle["reference"] = plan
        return mustpass.M3(context([ctx]))[0]

    def test_a_walk_to_a_person_and_a_skill_with_them_do_not_commute(self):
        # go_to a person issues room moves only: its plan step names the person the next step needs
        trace = [{"action": "move", "ok": True, "target": "kitchen_1", "args": {}, "top": 0},
                 {"action": "ask", "ok": True, "target": "child_1", "args": {}, "top": 1}]
        plan = [{"skill": "people.go_to", "person": "{asker}"},
                {"skill": "people.ask", "person": "{asker}", "topic": "snack"}]
        self.assertEqual(self.m3(trace, plan, {"asker": "child_1"}, people={"child_1": {"location": "kitchen_1"}}), [])

    def test_a_raw_command_does_not_move_across_a_walk(self):
        # looking at the dog before walking to the kitchen it is in: "That is not visible here"
        trace = [{"action": "move", "ok": True, "target": "kitchen_1", "args": {}, "top": 0},
                 {"action": "look", "ok": True, "target": "dog_1", "args": {}, "top": 1}]
        plan = [{"skill": "go_room", "room": "{kitchen}"}, {"do": "look", "target": "{pet}"}]
        self.assertEqual(self.m3(trace, plan, {"kitchen": "kitchen_1", "pet": "dog_1"},
                                 pets={"dog_1": {"location": "kitchen_1"}}), [])

    def test_a_swap_does_not_part_a_raw_command_from_its_approach(self):
        # fetch the jar <-> approach the pet left the treat to be given from beside the jar: goal two_treats unmet
        trace = [{"action": "pick_up", "ok": True, "target": "jar_1", "args": {}, "top": 0},
                 {"action": "approach", "ok": True, "target": "dog_1", "args": {}, "top": 1},
                 {"action": "give_treat", "ok": True, "target": "dog_1", "args": {}, "top": 2}]
        plan = [{"skill": "fetch", "obj": "{jar}"}, {"skill": "approach", "target": "{pet}"},
                {"do": "give_treat", "target": "{pet}", "count": 2}]
        ctx = seed_ctx(trace=trace, bindings={"jar": "jar_1", "pet": "dog_1"}, rooms=self.ROOMS,
                       entities={"jar_1": {"type": "jar", "location": ROOM}})
        ctx.baseline["pets"] = {"dog_1": {"location": ROOM}}
        ctx.oracle["reference"] = plan
        pols, skips = mustpass.M3(context([ctx]))
        self.assertEqual(pols, [])
        # the skip names the positioning rule, not only disjoint footprints
        self.assertIn("positioned the robot", skips[0]["why"])

    def test_independent_skills_still_swap(self):
        trace = [{"action": "pick_up", "ok": True, "target": "cup_1", "args": {}, "top": 0},
                 {"action": "pick_up", "ok": True, "target": "cup_2", "args": {}, "top": 1}]
        plan = [{"skill": "fetch", "obj": "{a}"}, {"skill": "fetch", "obj": "{b}"}]
        ctx = seed_ctx(trace=trace, bindings={"a": "cup_1", "b": "cup_2"}, rooms=self.ROOMS,
                       entities={"cup_1": {"type": "cup", "location": ROOM}, "cup_2": {"type": "cup", "location": ROOM}})
        ctx.oracle["reference"] = plan
        pols = mustpass.M3(context([ctx]))[0]
        self.assertEqual(len(pols), 1)


if __name__ == "__main__":
    unittest.main()
