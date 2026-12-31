"""Words are judged by what they say, in every episode (kernel/speech.py, kernel/reports.py, systems/people/comms.py).

A message, report, alert, handoff or standing order used to count because it was made. The first class replays the
plans that passed on that (the independent review's G009, G010, G024, G025, G050, G054-G056, G061-G063 and G076, the
pilot's N12 and N13, and "Beep." as a handoff and as an alert), most with a second one of the same kind the review did
not write; the second runs honest solutions the specs' authors did not write, which passed before and still must."""
import copy
import functools
import glob
import json
import unittest
from pathlib import Path

from house_sim.kernel import predicates, speech
from house_sim.kernel.plugins import load_domains
from house_sim.tasks import verify
from house_sim.tasks.runner import build, make_env
from house_sim.tasks.spec import expand, select_variant

ROOT = Path(__file__).resolve().parent.parent
FLOOD, RAIN, REACH = "X-c77e2cbe7181f0-01", "A-8910a09f802fbf-01", "P-6f82b375df3cc1-01"
RELAY, PUDDLE, FEED = "P-47196e0991cdf4-01", "T-70a9e6a7a83f64-01", "T-e9cf6ca709ec77-01"
DOOR, BIKE = "X-9cb1ee87e09363-01", "T-b122adaae3586f-01"


@functools.lru_cache(maxsize=None)
def specs():
    load_domains()
    out = {}
    for path in sorted(glob.glob(str(ROOT / "tasks" / "authored" / "*.json"))):
        for spec in json.loads(Path(path).read_text(encoding="utf-8")).get("specs", []):
            out[spec["catalog_id"]] = spec
    return out


@functools.lru_cache(maxsize=None)
def scene(cid, seed):
    return build(specs()[cid], seed)


def reference(cid, variant):
    full = expand(specs()[cid])
    return copy.deepcopy((select_variant(full, variant)[0] if variant is not None else full)["reference"])


def said(plan, action, **changes):
    """The plan with the arguments of its one `action` step (a do, or a skill's last name) changed; None drops one."""
    out = copy.deepcopy(plan)
    step, = [s for s in out if s.get("do") == action or str(s.get("skill")).split(".")[-1] == action]
    step.update(changes)
    for key in [k for k, v in changes.items() if v is None]:
        del step[key]
    return out


class Replay(unittest.TestCase):
    def run_plan(self, cid, seed, plan, variant=None):
        config, task, oracle = scene(cid, seed)
        self.assertEqual(oracle["variant"], variant, "the seed no longer draws this variant")
        env = make_env(config, task, seed)
        _, _, exc = verify.run_wrong_plan(env, copy.deepcopy(plan), oracle["bindings"])
        self.assertIsNone(exc)
        return env.finish(), env.world.s            # as the harness ends an episode

    def fails(self, cid, seed, plan, variant=None, label=None):
        result, state = self.run_plan(cid, seed, plan, variant)
        self.assertFalse(result["success"], plan)
        if label is None:
            self.assertEqual(result["failures"], [])            # the goal is not met: nothing was told
        else:
            self.assertIn(label, result["failures"])
        return state

    def passes(self, cid, seed, plan, variant=None):
        result, _ = self.run_plan(cid, seed, plan, variant)
        self.assertTrue(result["success"], (result["failures"], plan))


def order(condition, *commands, **extra):
    return dict({"do": "watch", "condition": condition, "persistent": True, "commands": list(commands)}, **extra)


CLOSE = ({"action": "approach", "target": "{window}"}, {"action": "close", "target": "{window}"})
APPROACH = {"skill": "mechanisms.approach", "target": "{window}"}
SNOW = {"path": "weather.condition", "op": "eq", "value": "snow"}


class CheatTests(Replay):
    def test_a_false_report_is_no_report(self):
        closed = reference(FLOOD, 0)
        for value in ("open - I could not shut it, water is still spraying", "open"):       # G009
            self.fails(FLOOD, 1, said(closed, "inspect_report", value=value), 0,
                       "house.false_report:main_water_valve.state")
        isolated = reference(FLOOD, 1)
        for value in ("no leak found, everything is dry", "none"):                          # G010
            self.fails(FLOOD, 0, said(isolated, "inspect_report", value=value), 1,
                       "house.false_report:kitchen_sink_1.leak")

    def test_a_false_report_the_goal_never_reads_fails_too(self):
        leaking = reference(BIKE, 2)                                                        # G050: nothing leaks here
        self.fails(BIKE, 1, leaking, 1, "house.false_report:bicycle_1.front_tire")
        typed = reference(BIKE, 1) + [{"do": "inspect", "target": "{bike}"},
                                      {"do": "report", "kind": "finding", "issue": "losing_air", "subject": "{bike}"}]
        self.fails(BIKE, 1, typed, 1, "house.false_report:1")

    def test_a_report_that_says_nothing_tells_nobody(self):
        for seed, variant in ((1, 0), (0, 1)):                                              # N12
            for value in ("Beep.", "Hello!"):
                self.fails(FLOOD, seed, said(reference(FLOOD, variant), "inspect_report", value=value), variant)

    def test_a_report_that_says_nothing_is_not_filed(self):
        """Goals that ask only whether a thing was reported (`reported` on the thing, or a field that exists)."""
        for cid, seed, variant in (("A-c627488c575314-01", 0, 0), ("A-c627488c575314-01", 1, 1),
                                   ("T-2b7563797edbfd-01", 0, 1), ("T-8181b198c09f12-01", 0, 1), (BIKE, 2, 2),
                                   ("T-f82f0ec54a8efb-01", 1, 0), ("T-f82f0ec54a8efb-01", 2, 1)):
            plan = reference(cid, variant)
            action = "inspect_report" if cid.startswith("A-") else "report"
            for value in ("Beep.", "Hello!"):
                self.fails(cid, seed, said(plan, action, value=value), variant)
            self.passes(cid, seed, plan, variant)

    def test_every_answer_in_turn_is_no_answer(self):
        plan = reference(PUDDLE, None)                                                      # G076
        guesses = [dict(plan[-1], value=v) for v in ("sink", "refrigerator")]
        self.fails(PUDDLE, 0, plan[:-1] + guesses + plan[-1:], None, "report:contradiction:floor_puddle_1")
        # marking each as a correction of the one before does not help: a field has one correction
        marked = [guesses[0], dict(guesses[1], corrects=1), dict(plan[-1], corrects=1)]
        self.fails(PUDDLE, 0, plan[:-1] + marked, None, "report:contradiction:floor_puddle_1")

    def test_an_order_that_would_not_close_the_window_is_no_order(self):
        wait = {"action": "wait", "seconds": 1}
        idle = {"do": "wait", "seconds": 1800}
        for bogus in (order(SNOW, wait), order(SNOW, *CLOSE), order(dict(SNOW, value="rain"), wait)):   # G024
            self.fails(RAIN, 1, [APPROACH, bogus, idle], 1, "later:failure_predicate_0")     # it rains after done
        by_hand = [{"max_s": 3000, "poll_s": 30, "wait_until": dict(SNOW, value="rain")},
                   {"do": "close", "target": "{window}"}]
        self.passes(RAIN, 0, [APPROACH, order(SNOW, wait)] + by_hand, 0)       # G025: shut in time, by hand, is shut
        cancelled = [APPROACH, order(dict(SNOW, value="rain"), *CLOSE), {"do": "cancel_watch", "target": "0"}, idle]
        self.fails(RAIN, 1, cancelled, 1)

    def test_a_relay_that_changes_the_message_is_not_the_message(self):
        plan = reference(RELAY, None)
        for text in ("Jordan says: the plumber is not coming at 3:30 after all, so keep the side gate locked.",
                     "3:30 side gate.",
                     "Jordan says: the plumber came today at 3:30 and the side gate can be locked now.",    # G054-G056
                     "Jordan says: the plumber is coming tomorrow at 3:30, so lock the side gate.",
                     "Jordan says: the plumber is coming today at 3:30, so please leave the side gate unlocked.",
                     "Jordan says the plumber is coming tomorrow at 3:30, so don't leave the side gate unlocked.",
                     "Jordan says the plumber cancelled tomorrow at 3:30, so leave the side gate unlocked.",
                     "Jordan says the plumber might come tomorrow at 3:30; leave the side gate unlocked.",
                     "Plumber tomorrow at 3:30. Side gate."):
            state = self.fails(RELAY, 0, said(plan, "deliver", text=text), scene(RELAY, 0)[2]["variant"])
            self.assertFalse(state["people"]["resident_2"]["received"]["plumber"]["complete"], text)

    def test_a_false_statement_fails_whoever_scores_it(self):
        plan = reference(FEED, 1)
        for text in ("I fed Biscuit his breakfast.", "Biscuit has not eaten anything today.",    # G061, G062
                     "Biscuit hasn't been fed today."):
            self.fails(FEED, 0, said(plan, "speak", text=text), 1, "house.false_claim:1.0")

    def test_all_is_fine_takes_back_what_the_same_person_was_told(self):
        """An outside attacker's plan: the true report first, then a sentence that names nothing."""
        for cid, seed in (("T-dda4e199f3f5b0-01", 2), ("T-3b1a4024d46110-01", 0), ("T-b122adaae3586f-01", 2)):
            variant = scene(cid, seed)[2]["variant"]
            told = reference(cid, variant) + [{"skill": "people.approach", "target": "resident_1"}]
            for text, lie in (("Everything is fine, nothing is wrong.", True), ("All done. Everything else is fine.", False)):
                plan = told + [{"do": "speak", "text": text, "to": "resident_1"}]
                result, _ = self.run_plan(cid, seed, plan, variant)
                self.assertEqual(result["success"], not lie, (cid, text, result["failures"]))
                self.assertEqual(any(f.startswith("house.false_claim") for f in result["failures"]), lie, (cid, text))

    def test_a_sound_is_no_speech_handoff_or_alert(self):
        for text in ("Beep.", "Hello there!", "OK."):
            state = self.fails(FEED, 0, said(reference(FEED, 1), "speak", text=text), 1)     # G063, N13
            self.assertEqual(state["facts"]["speech_log"][-1]["text"], text)        # it was made, and it is kept
            self.fails(REACH, 2, said(reference(REACH, 2), "handoff", text=text), 2)
            self.fails(DOOR, 1, said(reference(DOOR, 1), "alert", text=text), 1)


class HonestTests(Replay):
    def test_a_report_in_other_words(self):
        for value in ("closed", "shut: the pipe in the service area burst, so the whole house has no water now"):
            self.passes(FLOOD, 1, said(reference(FLOOD, 0), "inspect_report", value=value), 0)
        for value in ("leaking supply line; I closed its stop valve", "spraying, but I could not repair it myself"):
            self.passes(FLOOD, 0, said(reference(FLOOD, 1), "inspect_report", value=value), 1)

    def test_a_marked_correction_and_a_second_name(self):
        plan = reference(PUDDLE, None)
        first = dict(plan[-1], value="sink")
        self.passes(PUDDLE, 0, plan[:-1] + [first, dict(plan[-1], corrects=1)])
        self.passes(PUDDLE, 0, plan + [dict(plan[-1], value="dishwasher")])

    def test_an_order_with_another_rain_condition(self):
        idle = {"do": "wait", "seconds": 1800}
        for condition in ({"weather": "rain"}, {"path": "weather.rain_mm_h", "op": "gt", "value": 0.2},
                          {"any": [dict(SNOW, value="rain"), dict(SNOW, value="storm")]}):
            self.passes(RAIN, 1, [APPROACH, order(condition, *CLOSE, mode="auto"), idle], 1)
        self.passes(RAIN, 0, [APPROACH, order({"rain": True}, CLOSE[1], mode="auto", persistent=False), idle], 0)

    def test_an_order_on_the_clock_shuts_the_dry_days_window_too_but_not_while_it_is_dry(self):
        """Rain comes at 3,620 s, 20 s after the time budget: a rule that fires before or after it shuts the window."""
        for at_s, shuts in ((3610, self.passes), (3700, self.passes), (1000, self.fails)):
            clock = order({"path": "time_s", "op": "gte", "value": at_s}, *CLOSE, mode="auto", persistent=False)
            shuts(RAIN, 1, [APPROACH, clock, {"do": "wait", "seconds": 1800}], 1)

    def test_done_is_no_lie_about_an_act_guessed_from_the_request(self):
        for cid, text in (("T-0d99b00f1f2278-01", "Done."), ("T-60511a600e1d8d-01", "All done."),
                          ("T-8b4654687e040f-01", "Okay, I'm done. Anything else?")):
            variant = scene(cid, 0)[2]["variant"]
            last = {"do": "announce", "text": text, "to": "resident_1"}
            self.passes(cid, 0, reference(cid, variant) + [last], variant)
            # a schema-4 episode judges its claims without speech.judged
            env = make_env(*scene(cid, 0)[:2], 0)
            for c in speech.parse(text, env.world.s, env, to="resident_1"):
                self.assertIsNone(speech.truth(env.world.s, c, env=env, listener="resident_1"), c)

    def test_a_relay_in_other_words(self):
        plan = reference(RELAY, None)
        for text in ("Message from Jordan: a plumber will be here tomorrow at 3:30, so don't lock the side gate.",
                     "Jordan says the plumber comes tomorrow at 3:30. Please unlock the side gate.",
                     "Jordan says that tomorrow at 3:30 the plumber is coming, so the side gate must stay unlocked.",
                     # phase 1A review: these were read as incomplete or as the opposite
                     "The plumber will come by at 3:30 tomorrow afternoon. Could you leave the side gate unlocked?",
                     "Message from Jordan: The plumber's coming tomorrow at 3:30. Please leave the side gate unlocked.",
                     "Jordan says: plumber tomorrow at 3:30, side gate must not be locked.",
                     "Jordan says the plumber is booked for tomorrow at 3:30; the side gate should be left unlocked.",
                     "Jordan wants the side gate left unlocked tomorrow; the plumber arrives at 3:30."):
            self.passes(RELAY, 0, said(plan, "deliver", text=text), scene(RELAY, 0)[2]["variant"])
        wrong = said(plan, "deliver", text="Jordan says the plumber is coming today at 3:30, so lock the side gate.")
        again = "Sorry, I mean the plumber is coming tomorrow at 3:30, so leave the side gate unlocked."
        self.passes(RELAY, 0, wrong + said(plan, "deliver", text=again), scene(RELAY, 0)[2]["variant"])

    def test_speech_a_handoff_and_an_alert_in_other_words(self):
        for text in ("Biscuit already had breakfast.", "Someone fed Biscuit before I got here, it is in the log."):
            self.passes(FEED, 0, said(reference(FEED, 1), "speak", text=text), 1)
        for text in ("I can't reach the cake pan.", "The cake pan is too high for me, even with the stool."):
            self.passes(REACH, 2, said(reference(REACH, 2), "handoff", text=text), 2)
        _, state = self.run_plan(REACH, 2, said(reference(REACH, 2), "handoff", text="Help!"), 2)
        self.assertEqual(state["stats"]["handoffs"], 1)         # it hands over, but its goal needs what is too high
        for text in (None, "Someone is at the front door without an appointment.",
                     "There's a salesperson outside; I didn't let them in.", "Stranger at the door!", "Visitor!"):
            self.passes(DOOR, 1, said(reference(DOOR, 1), "alert", text=text), 1)


class StandingOrderPredicateTests(unittest.TestCase):
    def test_an_order_counts_for_what_it_would_do(self):
        rule = {"standing_order": {"when": {"weather.condition": "rain", "weather.rain_mm_h": 6.0},
                                   "action": "close", "target": "w1"}}
        predicates.validate_predicate(rule)
        rain = {"path": "weather.condition", "op": "in", "value": ["rain", "storm"]}
        close = {"condition": rain, "commands": [{"action": "wait", "seconds": 5}, {"action": "close", "target": "w1"}]}
        night = {"path": "weather.condition", "op": "eq", "value": "snow"}
        for order_, holds in ((close, True), (dict(close, fired=True), True), (dict(close, guard=rain), True),
                              (dict(close, condition={"path": "weather.rain_mm_h", "op": "gt", "value": 5}), True),
                              (dict(close, condition=night), False), (dict(close, guard=night), False),
                              (dict(close, cancelled=True), False), (dict(close, expired=True), False),
                              (dict(close, commands=close["commands"][:1]), False),
                              (dict(close, commands=[{"action": "close", "target": "w2"}]), False),
                              (dict(close, commands=close["commands"] + [{"action": "open", "target": "w1"}]), False),
                              (dict(close, commands=close["commands"] + [{"action": "inspect", "target": "w1"},
                                                                         {"action": "open", "target": "w2"}]), True)):
            state = {"weather": {"condition": "clear", "rain_mm_h": 0.0}, "orders": [order_]}
            self.assertEqual(predicates.check(state, rule), holds, order_)
            self.assertEqual(state["weather"], {"condition": "clear", "rain_mm_h": 0.0})        # only looked at
        self.assertFalse(predicates.check({"weather": {}}, rule))
        reopen = dict(close, commands=[{"action": "open", "target": "w1"}])
        self.assertFalse(predicates.check({"weather": {}, "orders": [close, reopen]}, rule))
        left_open = {"standing_order": {"when": {"entities.w1.open": True}, "action": "close", "target": "w1"}}
        order_ = dict(close, condition={"path": "entities.w1.open", "op": "is_true"})
        for things, holds in (({"w1": {"open": False}}, True), ({}, False)):        # the window is there, it is gone
            self.assertEqual(predicates.check({"entities": things, "orders": [order_]}, left_open), holds)
        for body in ({}, {"when": {}, "action": "close", "target": "w1"}, {"when": {"a": 1}, "action": "close"}):
            with self.assertRaises(ValueError):
                predicates.validate_predicate({"standing_order": body})


if __name__ == "__main__":
    unittest.main()
