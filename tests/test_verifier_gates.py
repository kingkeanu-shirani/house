"""The verifier's gates against the ways a spec, a record or a cache could get past them (docs/design/VERIFY_HARDENING.md
10.7, 14, 16, 18, 19; docs/TASK_SPEC.md).

* the 200-build audit's errors reach G5, the battery gets the budget and gives its guess rate and live guards back;
* a wrong plan whose skill stopped by itself, or whose w' did not run to its end, is no evidence;
* escapes written as "+<key>" or in a variant cost what they cost in the base;
* the held-out stage: branch specs run as one job, private seeds stay out of the cache, an infeasible house is one that
  cannot be built, replacements count, a satisfied start is a pass, reduced runs are debugging runs;
* exemptions count where they are accepted; evidence lapses with its review and is never made with part of the domains.
"""
import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim import audit, cli
from house_sim.kernel import evaluation, monitor
from house_sim.kernel.errors import SpecError
from house_sim.kernel.plugins import load_domains
from house_sim.kernel.predicates import check, validate_predicate
from house_sim.tasks import escapes, private, runner, seeds, strength, verify
from house_sim.tasks import spec as spec_mod
from house_sim.tasks.battery import accept, policies
from tests.test_verify_hardening import SETUP, THROWAWAY_KEY, book_spec, gate_record, legacy_spec
from tests.test_verify_hardening import setUpModule  # noqa: F401  (no split key from the developer's home)

NOWHERE = {"name": "carries the book off", "plan": [{"skill": "go_room", "room": "observatory_1"}],
           "expect": ["goal:book_shelved"], "mistake": [0]}
KEPT = {"item": "nothing else moved", "by": ["house:moved"]}


class StubBattery(object):
    """A battery whose runs are all met; got: what the verifier handed to run()."""
    ROWS = [{"id": "B2.say@0#0", "family": "B2", "outcome": "fails", "accepted": ["goal:x"]}]
    AUDIT = {"ran": False, "ok": True, "lint": []}

    def __init__(self, audit=None, **result):
        self.got, self.result, self.audited = None, dict({"ran": True, "runs": self.ROWS}, **result), audit

    def run(self, spec, builds, traces, seeds, mode, level):
        self.got = builds
        return copy.deepcopy(self.result)

    def mustpass(self, *_args):
        return {"ran": True, "runs": [], "summary": {"applicable": 0}}

    def audit(self, spec, n):
        return copy.deepcopy(self.audited or self.AUDIT)


def verified(spec, battery, level="standard", **options):
    """verify_spec on seed 0 in the own mode with a stub battery."""
    options.setdefault("modes", [verify.OWN])
    with mock.patch.object(verify, "_battery_module", return_value=battery):
        return verify.verify_spec(spec, level, seeds=[0], check_log=False, **options)


class BatteryHandoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_an_audit_error_fails_g5(self):
        row = {"id": "L-AUDIT", "severity": "error", "message": "9.7 audit: tell: answer 'x' is at rank 0"}
        record = verified(book_spec(), StubBattery(audit={
            "ran": True, "ok": False, "lint": [row], "exposure": {"when": {"best_share": 0.15}},
            "answers": {"x": {"best_constant_share": 0.4, "audit_values": ["a", "b"]}, "n": {"audit_values": [1]}}}),
            "full")
        self.assertIn(row, record["lint"])
        self.assertIs(record["gates"]["G5"], False)
        self.assertEqual(record["randomisation"]["best_constant_share"], 0.4)       # the leaderboard's chance share
        self.assertFalse(record["heldout"]["ran"])                  # no held-out roll for a spec that fails G5

    def test_the_battery_gets_the_budget_and_gives_its_rate_and_live_guards_back(self):
        battery = StubBattery(guess={"rate": 0.25, "roles": {"r0": 0.25}}, protect_live=["house:moved"])
        analysis = {"protect": [KEPT["item"]], "risk": 2, "wrong": ["Grabs a similar-looking book"]}
        with mock.patch.object(verify, "_analysis_record", return_value=analysis):
            record = verified(book_spec(protect_map=[KEPT]), battery)
            unproven = verified(book_spec(protect_map=[KEPT]), StubBattery())
        self.assertIs(battery.got["budget"], record["budget"])
        self.assertEqual(battery.got["expected"], record["coverage"]["expected"])
        self.assertIn("B11", record["coverage"]["expected"])
        self.assertAlmostEqual(battery.got["cpu_s"], record["cpu_by_stage"]["S1"] + record["cpu_by_stage"]["S2"])
        self.assertEqual(record["strength"]["components"]["c_guess"], 0.75)
        self.assertEqual((record["protect"]["live"], record["protect"]["unlive"]), (1, []))
        self.assertTrue(record["gates"]["G4"])
        self.assertEqual((unproven["protect"]["unlive"], unproven["gates"]["G4"]), ([KEPT["item"]], False))

    def test_c_random_is_taken_over_the_audit_builds(self):
        answers = {"x": {"kind": "word", "values": ["a", "b"]}}
        rand = {"answers": answers, "b5a_discordant_failure_share": 1.0}
        self.assertEqual(strength.random_component({"randomisation": rand}), 1.0)
        rand["audit"] = {"answers": {"x": {"audit_values": ["a"] * 200}}}
        self.assertEqual(strength.random_component({"randomisation": rand}), 0.0)

    def test_c_random_without_answers_looks_at_the_look_alikes(self):
        def component(setup, sizes, expected):
            facts = verify._scene_randomised(book_spec(setup=setup), {"scene": {0: {"book": sizes}}}, expected)
            return strength.random_component({"randomisation": dict(facts, answers={})})
        self.assertEqual(component(SETUP, 1, ["B2"]), 1.0)                          # no group, none expected
        self.assertEqual(component(SETUP, 1, ["B4"]), 0.5)
        self.assertEqual(component(SETUP, 3, ["B4"]), 0.5)
        self.assertEqual(component(SETUP + [{"op": "arrange", "items": "{books}", "on": "{table}"}], 3, ["B4"]), 1.0)
        fixed = {"op": "arrange", "items": "{books}", "on": "{table}", "order": "given"}
        self.assertEqual(component(SETUP + [fixed], 3, ["B4"]), 0.5)

class WrongPlanEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()

    def test_a_skill_that_gave_up_is_no_evidence(self):
        """A lenient run dropped a skill's own PlanError: a plan that did nothing was verified and attributed."""
        spec = book_spec(wrong=[NOWHERE, book_spec()["wrong"][0]])
        trial = verify.mode_trials(spec, [0], verify.OWN, attribution=True)["trials"][0]
        nowhere, table = trial["wrong"]
        self.assertEqual((nowhere["refused"], nowhere["error_class"], nowhere["ok"]), ([0], "UnrealisedMistake", False))
        self.assertIn("observatory_1", nowhere["refusals"][0][1])
        self.assertTrue(table["ok"])
        legacy = legacy_spec()
        legacy["wrong"] = [{"name": "carries the book off", "plan": NOWHERE["plan"]}]
        trial = verify.run_trial(legacy, 0)
        self.assertEqual((trial["passed"], trial["wrong"][0]["error_class"]), (False, "NeverActed"))

    def test_a_skill_stopped_by_the_harm_it_did_is_evidence(self):
        config, task, oracle = runner.build(book_spec(), 0)

        def lenient(raises):
            def fell(r):
                if raises:
                    r.env.world.stat(raises)
                raise runner.PlanError("could not go on")
            with mock.patch.dict(runner.SKILLS, {"fell": fell}):
                run = verify.WrongPlanRunner(runner.make_env(config, task, 0), oracle["bindings"])
                run.run([{"skill": "fell"}])
            return run
        self.assertEqual(lenient("falls").refusals, [])
        self.assertEqual(lenient("moves").refusals, [("fell", "", "could not go on", False)])

    def test_an_attribution_run_that_stopped_attributes_nothing(self):
        item = {"expect": ["goal:x"], "mistake": [0]}
        rec = {"raised": False, "steps_run": 1, "steps_total": 1, "refused": [], "fails": True, "failures": [],
               "unmet": ["x"], "attribution": {"raised": True, "failures": [], "unmet": []}}
        judged = verify.judge_wrong(rec, item)
        self.assertEqual((judged["ok"], judged["attributed"]), (True, False))

    def test_an_own_mode_plan_is_attributed_in_the_own_mode(self):
        wrong = [dict(w, modes=["own"]) for w in book_spec()["wrong"]]
        out = verify.mode_trials(book_spec(wrong=wrong), [0], verify.OWN)
        self.assertEqual([w["attributed"] for w in out["trials"][0]["wrong"]], [True, True])
        self.assertTrue(verify._wrong_summary({}, [out])["ok"])


class EscapeScopeTests(unittest.TestCase):
    def keys(self, record=None, **changes):
        base = {"catalog_id": "X-esc-01", "instruction": "Put {cup} into {sink}."}
        return sorted((e["key"], e["item"]) for e in escapes.detect(dict(base, **changes), record))

    def test_an_append_in_a_variant_costs_what_the_plain_key_costs(self):
        declared = {"free_ok": ["a", "b"], "absent_ok": ["c"], "process": ["d"], "fungible": ["e"],
                    "wrong": [{"name": "slow", "expect_budget": "r" * 30}],
                    "battery_exempt": [{"policy": "B2.x", "category": "safe_superset"}],
                    "protect_map": [{"item": "f", "waive": "r" * 30}, {"item": "g", "waive": "r" * 30}]}
        plain = self.keys(**declared)
        self.assertEqual(len(plain), 9)
        appended = {"+" + key: value for key, value in declared.items()}
        self.assertEqual(self.keys(variants=[appended]), plain)
        # what the base declares is one escape, however many variants inherit it
        self.assertEqual(self.keys(variants=[{"name": "a"}, {"name": "b"}], **declared), plain)

    def test_seconds_and_exceptions_are_read_in_every_variant(self):
        facts = {"escape_facts": {"lookahead_triggered": True}}
        self.assertEqual(self.keys(facts, variants=[{"settle_s": 0}, {"lookahead_s": 0}]),
                         [("lookahead_short", "0"), ("settle_below_30", "0")])
        unique = book_spec(variants=[{}, {"scene_exception": "r" * 30}])
        self.assertTrue(verify.escape_facts(unique, {}, [], [], False)["scene_exception"])

    def test_switched_off_checks_are_escapes(self):
        priced = escapes.price({"catalog_id": "X-esc-01", "strict_blocks": False, "track_open": False,
                                "allow": ["damage", "fire"]}, {"spec_hash": "h"}, exemptions={}, sessions=[])
        self.assertEqual([(e["policy"], e["points"], e["review"]) for e in priced["escapes"]],
                         [("escape:strict_blocks_off", 5, "review"), ("escape:track_open_off", 5, "review"),
                          ("escape:allow:damage", 5, "review"), ("escape:allow:fire", 5, "review")])
        self.assertFalse(priced["g9"])
        self.assertEqual(self.keys(strict_blocks=True, track_open=True, allow=[]), [])

    def test_holding_what_the_instruction_asks_to_hold_is_free(self):
        held = {"envelope": {"held_at_end": ["{cup}"]}}
        self.assertEqual(self.keys(instruction="Hold {cup} for me.", **held), [])
        self.assertEqual(self.keys(instruction="Hold {cup} for me.", phrasings=["Take {cup}."], **held),
                         [("held_at_end", "{cup}")])

    def test_a_policy_only_the_budget_caught_costs_a_point(self):
        runs = [{"id": "B7.early@0#1", "outcome": "fails", "accepted": ["budget"]},
                {"id": "B7.early@1#1", "outcome": "fails", "accepted": ["budget"]},
                {"id": "B7.timer@0#0", "outcome": "fails", "accepted": ["budget", "goal:x"]}]
        self.assertEqual(verify._budget_only({"battery": {"runs": runs}}), ["B7.early"])

    def test_a_covered_label_is_covered_in_every_variant_that_declares_it(self):
        gone = {"label": "gone", "pred": {"path": "entities.{book}.wet", "op": "is_false"}}
        eats = {"+success": [gone], "+absent_ok": ["gone"], "envelope": {"consume": ["{book}"]}}
        spec = book_spec(success=[], variants=[eats, {}])
        self.assertEqual(verify.escape_facts(spec, {}, [], [], False)["absent_ok_covered"], ["gone"])
        spec["variants"][1] = {k: v for k, v in eats.items() if k != "envelope"}
        self.assertEqual(verify.escape_facts(spec, {}, [], [], False)["absent_ok_covered"], [])


class ExemptionTests(unittest.TestCase):
    def priced(self, record=None, **declared):
        """The escapes of a spec whose exemption proposals the owner all accepted."""
        spec = dict({"catalog_id": "X-esc-01"}, **declared)
        rows = {}
        for esc in escapes.detect(spec):
            row = {"catalog_id": "X-esc-01", "spec_hash": "h", "policy": esc["item"], "category": esc["category"],
                   "decision": "accept", "reviewer": {"kind": "owner"}}
            rows[esc["item"]] = dict(row, signature=escapes.sign(row, THROWAWAY_KEY))
        return escapes.price(spec, dict({"spec_hash": "h"}, **(record or {})), exemptions=rows, sessions=[], reviews={},
                             key=THROWAWAY_KEY)

    def test_an_accepted_question_exemption_counts_in_g3_and_towards_the_limit(self):
        always = {"policy": "B9.always_ask", "category": "questions_always_required", "reason": "q" * 40}
        runs = [{"id": "B9.always_ask@0", "family": "B9", "outcome": "passes"}] + [
            {"id": "B9.never_ask@{}".format(i), "family": "B9", "outcome": "fails"} for i in range(6)]
        record = gate_record(battery={"ran": True, "runs": runs}, escapes=self.priced(battery_exempt=[always]))
        self.assertTrue(strength.gates(record)["G3"])
        self.assertAlmostEqual(strength.score(record)["components"]["c_battery"], 6.5 / 7, places=3)
        others = [{"policy": "B{}.x".format(i), "category": "safe_superset", "reason": "r" * 40} for i in (2, 3)]
        self.assertEqual(self.priced(battery_exempt=[always] + others)["exemptions_accepted"], 3)

    def test_a_private_must_pass_failure_fails_g8_unless_exempted(self):
        failed = {"family": "PM", "outcome": "fails"}
        self.assertFalse(strength.gates(gate_record(private_mustpass={"runs": [failed]}))["G8"])
        self.assertEqual(strength.verdict(gate_record(private_mustpass={"runs": [failed]})), "PROVISIONAL")
        excused = gate_record(private_mustpass={"runs": [dict(failed, exempt=True)]})
        self.assertTrue(strength.gates(excused)["G8"])
        self.assertAlmostEqual(strength.score(excused)["components"]["c_mustpass"], 0.75)

    def test_an_accepted_must_pass_exemption_counts_in_g8(self):
        fitted = {"ran": True, "runs": [{"id": "M2.surface@0#1", "family": "M2", "outcome": "fails"}],
                  "summary": {"applicable": 1, "realised": 1, "failed_unexempt": 1}}
        self.assertFalse(strength.gates(gate_record(mustpass=fitted))["G8"])
        priced = self.priced(mustpass_exempt=[{"policy": "M2.surface", "category": "required_place",
                                               "reason": "r" * 40}])
        self.assertTrue(strength.gates(gate_record(mustpass=fitted, escapes=priced))["G8"])

    def test_a_dormant_exemption_costs_nothing(self):
        declared = {"battery_exempt": [{"policy": "B8.superset", "category": "safe_superset", "reason": "r" * 40}],
                    "variants": [{"+mustpass_exempt": [{"policy": "M2.surface", "category": "required_place",
                                                        "reason": "r" * 40}]}]}
        spec = dict({"catalog_id": "X-esc-01"}, **declared)

        def dormant(battery, mustpass):
            return verify._dormant_exemptions(spec, {
                "battery": {"runs": [{"id": "B8.superset@{}#0".format(i), "outcome": o} for i, o in enumerate(battery)]},
                "mustpass": {"runs": [{"id": "M2.surface@0#0", "outcome": mustpass}]}})
        self.assertEqual(dormant(["fails", "blocked"], "passes"), ["B8.superset", "M2.surface"])
        self.assertEqual(dormant(["fails", "passes"], "fails"), [])
        self.assertEqual(dormant(["fails", "unrealised"], "skipped:na"), [])                # not shown on every run
        needed, idle = self.priced(**declared), self.priced({"dormant_exemptions": ["B8.superset"]}, **declared)
        self.assertEqual((needed["points"], needed["exemptions_accepted"]), (5, 2))
        self.assertEqual((idle["points"], idle["exemptions_accepted"]), (2, 1))

if __name__ == "__main__":
    unittest.main()
