"""The verifier's gates against the ways a spec, a record or a cache could get past them
(docs/design/VERIFY_HARDENING.md 10.7, 14, 16, 18, 19; docs/TASK_SPEC.md).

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
from house_sim.tasks import battery as battery_pkg
from house_sim.tasks import escapes, lint, private, runner, seeds, strength, verify
from house_sim.tasks import spec as spec_mod
from house_sim.tasks.battery import accept, hidden, policies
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

    def run(self, spec, builds, traces, seeds, mode, level, explain=None, families=None):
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

    def test_explain_and_the_named_families_reach_the_battery(self):
        folder = tempfile.mkdtemp(prefix="gates_explain_")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        spec = book_spec()
        record = verify.verify_spec(spec, "standard", seeds=[0], modes=[verify.OWN], check_log=False, battery="B2,B3",
                                    mustpass="none", explain=folder)
        self.assertEqual(sorted({row["family"] for row in record["battery"]["runs"]}), ["B2", "B3"])
        ran = {row["id"] for row in record["battery"]["runs"] if row["outcome"] in ("passes", "fails")}
        self.assertTrue(ran)
        written = [json.loads(path.read_text(encoding="utf-8"))["name"]
                   for path in (Path(folder) / spec["catalog_id"]).glob("*.json")]
        self.assertLessEqual(ran, set(written))
        path = Path(folder) / "specs.json"
        path.write_text(json.dumps({"specs": [spec]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "no battery family with this name: b2"):
            cli.check_file(path, battery="b2,B3")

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

    def test_a_guard_a_wrong_plan_proved_is_not_probed_again(self):
        """B14 probes what is not live yet, the verified wrong plans included (7.6); it was told of the battery's own
        runs only, so a probe the house could not carry out counted against a guard already shown to bite."""
        vase = SETUP[:5] + [{"op": "spawn", "type": "vase", "on": "{table}", "var": "vase"}] + SETUP[5:]
        moves = {"name": "shelves the vase too", "expect": ["house:moved:{vase}"], "mistake": [2, 3], "mistake_fix": [],
                 "plan": book_spec()["reference"] + [{"skill": "fetch", "obj": "{vase}"},
                                                     {"skill": "put", "obj": "{vase}", "dest": "{shelf}"}]}
        spec, stub = book_spec(setup=vase, protect_map=[KEPT], wrong=[moves, book_spec()["wrong"][0]]), StubBattery()
        with mock.patch.object(verify, "_analysis_record", return_value={"protect": [KEPT["item"]]}):
            verified(spec, stub)
        self.assertEqual(stub.got["protect_live"], ["house:moved"])
        core = verify.mode_trials(spec, [0], verify.EVAL_GEOM)

        def probes(**given):
            builds = dict(given, mode=verify.EVAL_GEOM, references=core["references"], extras=core["extras"])
            got = battery_pkg.run(spec, builds, core["references"], [0], verify.EVAL_GEOM, "standard",
                                  families=("B14",))
            return [r["outcome"] for r in got["runs"] if r["family"] == "B14"]
        self.assertNotIn("skipped:na", probes())
        self.assertEqual(probes(protect_live=["house:moved"]), ["skipped:na"])

    def test_the_cap_counts_a_look_ahead_rerun_the_same_fresh_or_cached(self):
        """The core trials run twice when a reference opens a restore-class appliance; the first round was counted
        only when it did not come from the run cache."""
        def handed(cached):
            def run_jobs(jobs, _workers):
                wrong = [{"name": n, "ok": True, "attributed": True} for n in ("a", "b")]
                return [{"mode": job[2], "references": {}, "cpu_s": 0.0 if cached else 40.0, "run_cpu_s": 40.0,
                         "trials": [{"seed": 0, "mode": job[2], "initial_fails": True, "idle_fails": True,
                                     "wrong": wrong, "reference": {
                                         "passes": True, "operates_appliances": ["fridge_1"]}}]} for job in jobs]
            stub = StubBattery()
            with mock.patch.object(verify, "_run_jobs", run_jobs):
                self.assertTrue(verified(book_spec(), stub)["lookahead"]["triggered"])
            return stub.got["cpu_s"]
        for cached in (False, True):
            self.assertTrue(80.0 <= handed(cached) < 120.0, cached)     # two rounds of 40 s and the seed coverage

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

    def test_the_private_battery_reads_the_verifiers_budget_record(self):
        """Without it a private superset that only a correct budget stops was unmet, and an honest spec failed G3."""
        seen, seed = [], mock.Mock(seed=0, branch=None, trace=[], bindings={}, **{"time_budget.return_value": 600.0})
        none = {name: lambda c: [] for name in ("P3", "P4", "P5", "PM")}
        with mock.patch.object(battery_pkg, "prepare", return_value=([seed], [])), \
                mock.patch.multiple(hidden, P7=lambda *_a, **_k: ([], []), P8=lambda c: seen.append(c) or [], **none):
            out = battery_pkg.private(book_spec(), {}, [0], verify.EVAL_GEOM, "full", salt=b"salt",
                                      builds={"budget": {"formula_ok": True, "tier": "H1"}})
        self.assertEqual(out["harness_errors"], [])
        self.assertEqual((seen[0].budget_formula_ok, seen[0].tier["id"]), (True, "H1"))


class NumberAnswerTests(unittest.TestCase):
    def test_a_number_answer_is_read_by_its_value_not_by_digits(self):
        rules = {"goal:lamp_off": {"path": "entities.lamp_12.on", "op": "eq", "value": False},
                 "goal:near": {"path": "entities.pan_1.temp_c", "op": "approx", "value": [60, 2]},
                 "goal:on_shelf": {"path": "entities.mug_1.location", "op": "eq", "value": "shelf_2"},
                 "goal:count": {"path": "reports.kitchen.count", "op": "eq", "value": 2.0},
                 "goal:one_of": {"all": [{"path": "facts.n", "op": "in", "value": [1, 2]}]},
                 "goal:text": {"path": "facts.last_speech.text", "op": "eq", "value": "There are 2 mugs."}}
        plan = {"rules": rules, "footprints": {k: monitor.footprint(v) for k, v in rules.items()}, "said": ()}
        ctx = mock.Mock(entities={"lamp_12": {"type": "lamp"}})
        policy = policies.Policy("B5.a@0#0", "B5", "a", 0, [], accept={"answers": [
            {"kind": "number", "value": 2, "bind": "count"}]})
        self.assertEqual(accept.accepted(policy, ctx, [], ["lamp_off", "near", "on_shelf"], plan), [])
        self.assertEqual(accept.accepted(policy, ctx, [], ["count", "one_of", "text"], plan),
                         ["goal:count", "goal:one_of", "goal:text"])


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

    def test_a_plan_that_carried_out_nothing_is_no_evidence(self):
        """No refusal is on record for these, so they were verified and attributed although the robot did nothing."""
        plans = {"repeat": {"repeat": 0, "steps": NOWHERE["plan"]}, "done": {"phase_done": True},
                 "refused": {"do": "pick_up", "target": "{shelf}", "expect": "fail"},
                 "wait": {"do": "wait", "seconds": 5}}
        spec = book_spec(wrong=[dict(NOWHERE, name=name, plan=[step]) for name, step in sorted(plans.items())])
        trial = verify.mode_trials(spec, [0], verify.OWN, attribution=True)["trials"][0]
        self.assertEqual({w["name"]: (w["ok"], w.get("error_class")) for w in trial["wrong"]}, {
            "repeat": (False, "NeverActed"), "done": (False, "NeverActed"), "refused": (False, "NeverActed"),
            "wait": (True, None)})
        blocked = {"raised": False, "steps_run": 1, "steps_total": 1, "fails": True, "carried_out": 0,
                   "failures": ["strict:safety"]}
        self.assertTrue(verify.judge_wrong(blocked, {"expect": ["strict:safety"], "mistake": [0]})["ok"])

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
        for text in ("Hold on to the {cup}.", "If you are not busy, keep holding {cup}."):
            self.assertEqual(self.keys(instruction=text, **held), [], text)
        # holding something else, or not holding it, does not excuse a cup left in the robot's hand
        for text in ("Hold the door and put {cup} into {sink}.", "Put {cup} away and hold {lamp}.",
                     "Do not hold {cup}.", "Put it down, don't keep holding {cup}."):
            self.assertEqual(self.keys(instruction=text, **held), [("held_at_end", "{cup}")], text)
        # a variant with its own instruction is read with that one
        self.assertEqual(self.keys(instruction="Hold {cup} for me.", variants=[{"instruction": "Take {cup}."}], **held),
                         [("held_at_end", "{cup}")])
        self.assertEqual(self.keys(instruction_roles={"box": "context"}, variants=[{"instruction": "Fill {box}."}, {
            "instruction": "Put {cup} into {box}."}]), [("roles_context", "box")])

    def test_a_destination_is_one_whoever_owns_it(self):
        """Declared a mere context, the shelf after 'on her' cost nothing, though the lint calls it a destination."""
        for whose, role in (("the ", "destination"), ("", "destination"), ("her ", "destination"),
                            ("my ", "destination"), ("Riley's ", "context")):
            spec = {"instruction": "Put the {cup} on " + whose + "{shelf}."}
            self.assertEqual((lint.roles(spec)[0]["shelf"], verify.default_roles(spec)["shelf"]), (role, role), whose)
            priced = [("roles_context", "shelf")] if role == "destination" else []
            for texts in (spec, {"phases": [dict(spec, id="p1")]}):
                self.assertEqual(self.keys(instruction_roles={"shelf": "context"}, **texts), priced, whose)
                self.assertEqual(self.keys(instruction_roles={"shelf": "destination"}, **texts), [], whose)

    def test_a_policy_only_the_budget_caught_costs_a_point(self):
        runs = [{"id": "B7.early@0#1", "outcome": "fails", "accepted": ["budget"]},
                {"id": "B7.early@1#1", "outcome": "fails", "accepted": ["budget"]},
                {"id": "B7.timer@0#0", "outcome": "fails", "accepted": ["budget", "goal:x"]}]
        self.assertEqual(verify._budget_only({"battery": {"runs": runs}}), ["B7.early"])

    def test_success_written_in_the_variants_needs_a_state_label_too(self):
        told = {"path": "facts.last_speech.text", "op": "eq", "value": "done"}
        moved = {"path": "entities.{book}.location", "op": "eq", "value": "{shelf}"}

        def missing(base, *variants):
            spec = book_spec(success=base, variants=[{"+success": rules} for rules in variants])
            return verify.escape_facts(spec, {}, [], ["B2"], False)["no_state_label"]
        self.assertTrue(missing([told]))
        self.assertTrue(missing([], [told], [told]))
        self.assertFalse(missing([], [moved], [told]))          # a branch where telling is all there is to do
        self.assertTrue(missing([told], [moved]))
        self.assertFalse(missing([moved], [told]))

        def phased(*goals):
            spec = book_spec(phases=[{"id": "p{}".format(n), "success": rules} for n, rules in enumerate(goals)])
            spec.pop("success")
            return verify.escape_facts(spec, {}, [], ["B2"], False)["no_state_label"]
        self.assertTrue(phased([told], [told]))
        self.assertFalse(phased([told], [moved]))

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

        def dormant(battery, mustpass, excused=()):
            return verify._dormant_exemptions(spec, {
                "battery": {"runs": [{"id": "B8.superset@{}#0".format(i), "outcome": o}
                                     for i, o in enumerate(battery)]},
                "mustpass": {"runs": [{"id": "M2.surface@0#0", "outcome": mustpass}]},
                "private_mustpass": {"runs": [{"family": "PM", "outcome": "fails", "exempt": e} for e in excused]}})
        self.assertEqual(dormant(["fails", "blocked"], "passes"), ["B8.superset", "M2.surface"])
        self.assertEqual(dormant(["fails"], "passes", ["M2.surface"]), ["B8.superset"])    # it excuses a private run
        self.assertEqual(dormant(["fails", "passes"], "fails"), [])
        self.assertEqual(dormant(["fails", "unrealised"], "skipped:na"), [])                # not shown on every run
        needed, idle = self.priced(**declared), self.priced({"dormant_exemptions": ["B8.superset"]}, **declared)
        self.assertEqual((needed["points"], needed["exemptions_accepted"]), (5, 2))
        self.assertEqual((idle["points"], idle["exemptions_accepted"]), (2, 1))


class HeldoutStageTests(unittest.TestCase):
    """S7 of the orchestrator over synthetic trials (_run_jobs replaced)."""

    def run_full(self, spec, bad=(), infeasible=0, workers=4, key=None, battery=None):
        """(record, the held-out jobs) of a full-level check; bad: overrides of the held-out trials; infeasible: how
        many of the first held-out seeds of each round cannot be built."""
        jobs_seen = []

        def trial(seed, mode):
            wrong = [{"name": n, "ok": True, "attributed": True} for n in ("a", "b")]
            return {"seed": seed, "mode": mode, "initial_fails": True, "idle_fails": True, "wrong": wrong,
                    "reference": {"passes": True, "steps": 5, "time_s": 30.0, "active_s": 30.0, "waited_s": 0.0}}

        def run_jobs(jobs, _workers):
            held = jobs[0][1][0] >= seeds.HELDOUT_BASE
            if held:
                jobs_seen.append(jobs)
            tried = [s for job in jobs for s in job[1]]
            unbuilt = tried[:infeasible] if held else []
            return [{"mode": job[2], "references": {}, "trials": [
                {"seed": s, "mode": job[2], "error": "SpecError: no garage", "infeasible": True} if s in unbuilt else
                dict(trial(s, job[2]), **(dict(bad) if held else {})) for s in job[1]]} for job in jobs]
        with mock.patch.object(verify, "_run_jobs", run_jobs), mock.patch.object(verify, "static_lints",
                                                                                 return_value=[]), \
                mock.patch.object(verify, "dynamic_facts", return_value=(None, [])), \
                mock.patch.object(verify, "_lookahead_s", return_value=(0.0, False)), \
                mock.patch.object(verify, "_battery_module", return_value=battery or StubBattery()):
            record = verify.verify_hardened(spec, "full", workers=workers, check_log=False, cache="cache", key=key)
        return record, jobs_seen

    def branch_spec(self):
        branches = [{"branch": "a"}, {"branch": "b"}]
        return book_spec(variants=branches, answers={"which": {"bind": "_branch", "kind": "branch"}})

    def test_a_branch_specs_held_out_seeds_are_judged_together_whatever_the_workers(self):
        record, rounds = self.run_full(self.branch_spec(), infeasible=1)
        self.assertEqual([len(jobs) for jobs in rounds], [1, 1])
        first, second = rounds[0][0][1], rounds[1][0][1]
        self.assertEqual(second[:len(first)], first)                    # the replacement seeds join the first ones
        self.assertGreater(len(second), len(first))
        self.assertEqual(record["heldout"]["seeds"], len(second) - 1)
        record, plain = self.run_full(book_spec())
        self.assertEqual([len(jobs) for jobs in plain], [4])
        self.assertEqual([t["seed"] for t in record["trials"] if t.get("heldout")], record["seeds"]["heldout_public"])

    def test_private_seeds_never_reach_the_run_cache(self):
        _, public = self.run_full(book_spec(), infeasible=1)
        self.assertEqual({job[9] for jobs in public for job in jobs}, {"cache"})
        _, hidden = self.run_full(book_spec(), infeasible=1, key=THROWAWAY_KEY)
        self.assertEqual([len(hidden), {job[9] for jobs in hidden for job in jobs}], [2, {None}])

    def test_an_accepted_exemption_covers_its_private_twin(self):
        proposal = {"policy": "M2.surface", "category": "required_place", "reason": "r" * 40}
        superset = {"policy": "B8.superset", "category": "safe_superset", "reason": "r" * 40}
        spec = book_spec(mustpass_exempt=[proposal], battery_exempt=[superset])
        rows = {}
        for item in (proposal, superset):
            row = {"catalog_id": spec["catalog_id"], "spec_hash": verify.spec_hash(spec), "policy": item["policy"],
                   "category": item["category"], "decision": "accept", "reviewer": {"kind": "owner"}}
            rows[item["policy"]] = dict(row, signature=escapes.sign(row, THROWAWAY_KEY))
        battery, handed = StubBattery(), []

        def private(*_args, **options):
            handed.append(options.get("builds"))
            return {"ran": True, "mustpass_runs": [
                {"id": "PM.M2.surface@900000001#0", "family": "PM", "outcome": "fails"},
                {"id": "PM.M2.surface@900000002#0", "family": "PM", "outcome": "passes"},
                {"id": "PM.M1.other@900000001#0", "family": "PM", "outcome": "fails"}], "runs": [
                {"id": "P8.superset@0#1", "family": "P8", "outcome": "passes"},
                {"id": "P8.cross@0#1", "family": "P8", "outcome": "passes"}]}
        battery.private = private
        with mock.patch.object(escapes, "accepted_records", return_value=rows):
            record, _ = self.run_full(spec, key=THROWAWAY_KEY, battery=battery)
        self.assertEqual(record["private_mustpass"]["runs"], [
            {"family": "PM", "outcome": "fails", "exempt": "M2.surface"}, {"family": "PM", "outcome": "passes"},
            {"family": "PM", "outcome": "fails"}])
        self.assertEqual(record["private_battery"]["runs"], [
            {"family": "P8", "outcome": "passes", "exempt": "B8.superset"}, {"family": "P8", "outcome": "passes"}])
        self.assertIs(handed[0], battery.got)                   # the private battery gets what the public one got
        self.assertFalse(record["gates"]["G8"])

    def test_the_gates_lines_count_what_is_met(self):
        rows = [{"family": "P3", "outcome": "fails", "met": True},
                {"family": "PM", "outcome": "passes", "met": True},
                {"family": "PM", "outcome": "fails", "met": False, "label_class": "ledger"}]
        self.assertEqual(private.public_summary(rows), {"P3": "1/1 met", "PM": "1/2 met (ledger)"})
        record, _ = self.run_full(book_spec(), infeasible=2, key=THROWAWAY_KEY)
        lines = []
        cli.print_hardened(record, out=lines.append)            # a private record counts its infeasible houses
        self.assertTrue(any(line.endswith("infeasible 4") for line in lines), lines)

    def test_a_run_the_cap_cut_prints_the_cap_not_a_cheat(self):
        """With the core trials' CPU counted (22.6) a slow spec's whole battery may be cut: no cheater was shown."""
        cut = {"id": "B2@0#0", "outcome": "skipped:cap", "why": "the H0 tier's CPU cap of 600 s", "hint": "talking"}
        lines = []
        cli.print_hardened({"battery": {"runs": [cut, dict(cut, outcome="passes")]}, "mustpass": {"runs": [cut]}},
                           out=lines.append)
        self.assertEqual([line.split("hint: ")[1] for line in lines if "hint: " in line],
                         [cut["why"], "talking", cut["why"]])

    def test_infeasible_replacements_count(self):
        record, _ = self.run_full(book_spec(), infeasible=1)
        self.assertTrue(record["heldout"]["ok"])                        # 2 of 11 houses: within a fifth of H
        record, _ = self.run_full(book_spec(), infeasible=2)
        self.assertEqual(len(record["heldout"]["infeasible"]), 4)       # 4 of 12: both replacements failed too
        self.assertFalse(record["gates"]["G6"])

    def test_each_lost_house_of_a_spec_with_variants_is_replaced_by_one_of_its_variant(self):
        spec = book_spec(variants=[{"title": "a"}, {"title": "b"}, {"title": "c"}])
        for lost in (1, 2):
            _, rounds = self.run_full(spec, infeasible=lost, workers=1)
            first, more = rounds[0][0][1], rounds[1][0][1]
            self.assertEqual(sorted(spec_mod.variant_index(spec["catalog_id"], s, 3) for s in more),
                             sorted(spec_mod.variant_index(spec["catalog_id"], s, 3) for s in first[:lost]))
            self.assertFalse(set(first) & set(more))

    def test_a_house_that_starts_solved_is_a_pass(self):
        self.assertTrue(self.run_full(book_spec())[0]["gates"]["G6"])
        record, _ = self.run_full(book_spec(), bad={"initial_fails": False})
        self.assertEqual((record["heldout"]["passes_share"], record["gates"]["G6"]), (1.0, False))

    def test_an_idle_run_passes_the_gap_between_two_phases(self):
        load_domains()
        late = {"path": "time_s", "op": "gte", "value": 10 ** 9}
        texts = ["Say when.", "Tell me when.", "When?"]
        phases = [{"id": "p1", "phrasings": texts, "success": [late], "budget": {"steps": 10, "time_s": 300}},
                  {"id": "p2", "phrasings": texts, "success": [late], "budget": {"steps": 10, "time_s": 300},
                   "start": {"after": "p1", "gap_s": 3600}}]
        spec = {k: v for k, v in book_spec(phases=phases).items() if k not in ("instruction", "phrasings", "success",
                                                                               "budget")}
        config, task, _ = runner.build(spec, 0)
        env = runner.make_env(config, task, 0)
        _, record = verify.idle_rollout(env, task)
        self.assertTrue(record["fails"])
        ends = [round(h["ended_s"]) for h in env.world.s["phase"]["history"]]
        self.assertEqual(ends, [300, 300 + 3600 + 300])                 # each phase has its whole budget

    def test_an_idle_run_gives_each_phase_its_budget_when_the_one_before_ends_by_itself(self):
        load_domains()
        texts = ["Say when.", "Tell me when.", "When?"]

        def late(label, seconds):
            return [{"label": label, "pred": {"path": "time_s", "op": "gte", "value": seconds}}]
        for ends in ({"at_s": 600}, {"when": {"path": "time_s", "op": "gte", "value": 600}}, "done"):
            for gap in (0, 1200):
                phases = [{"id": "p1", "phrasings": texts, "success": late("a", 500), "ends": ends,
                           "budget": {"steps": 50, "time_s": 3600}},
                          {"id": "p2", "phrasings": texts, "success": late("b", 3900 + gap),
                           "start": {"after": "p1", "gap_s": gap}, "budget": {"steps": 50, "time_s": 3600}}]
                spec = {k: v for k, v in book_spec(phases=phases).items()
                        if k not in ("instruction", "phrasings", "success", "budget")}
                config, task, _ = runner.build(spec, 0)
                with self.subTest(ends=ends, gap=gap):       # waiting is all it takes: both idle checks must say so
                    env = runner.make_env(config, task, 0)
                    projections, record = verify.idle_rollout(env, task)
                    self.assertFalse(record["fails"], env.world.s["phase"]["history"])
                    env = runner.make_env(config, task, 0)
                    env.idle = projections                  # what the house uses by itself is not the robot's waste
                    self.assertTrue(verify.idle(env, task)["success"], env.world.s["phase"]["history"])

    def test_only_a_house_that_cannot_be_built_is_infeasible(self):
        load_domains()
        torn = [{"label": "torn", "pred": {"path": "entities.{book}.type", "op": "eq", "value": "book"}}]
        trial = verify.mode_trials(book_spec(never=torn), [0], verify.OWN)["trials"][0]
        self.assertIn("temporal lint", trial["error"])
        self.assertFalse(trial["infeasible"])
        held = verify._heldout_record({"trials": [trial]}, True, [], 1)
        self.assertIn("temporal lint", held["reference_failures"][0]["why"])
        nowhere = [{"op": "room", "var": "lost", "type": "observatory"}] + SETUP
        self.assertTrue(verify.mode_trials(book_spec(setup=nowhere), [0], verify.OWN)["trials"][0]["infeasible"])

    def test_a_reduced_or_forced_check_is_a_debugging_run(self):
        stop = [{"id": "X", "severity": "error", "message": "stop at S0"}]
        with mock.patch.object(verify, "static_lints", return_value=stop):
            def debug(**options):
                return verify.verify_hardened(book_spec(), "full", check_log=False, **options).get("debug")
            self.assertEqual(debug(heldout=1, gen=1), ["--heldout", "--gen"])
            self.assertIsNone(debug(heldout=seeds.HELDOUT_N, gen=2))        # what a schema-4 spec runs with anyway
            with mock.patch.dict(os.environ, {"HOUSE_SIM_DOMAINS": "cleaning"}):    # as --verify, which refuses
                self.assertEqual(debug(), ["HOUSE_SIM_DOMAINS"])


class CacheTests(unittest.TestCase):
    @mock.patch.dict(os.environ, {"HOUSE_SIM_RUN_CACHE": "1"})          # off in the suite (tests/__init__.py)
    def test_a_machine_failure_is_not_stored(self):
        load_domains()
        folder = tempfile.mkdtemp(prefix="gates_cache_")
        self.addCleanup(shutil.rmtree, folder, True)
        job = (book_spec(), [0], verify.OWN, None, None, False, False, False, 0.0, folder)
        with mock.patch.object(runner, "build", side_effect=MemoryError("the machine ran out")):
            self.assertTrue(verify._mode_job(job)["trials"][0]["harness_error"])
        again = verify._mode_job(job)
        self.assertNotIn("cached", again)
        self.assertTrue(verify._core([again])["ok"])
        hit = verify._mode_job(job)
        self.assertTrue(hit["cached"])
        self.assertEqual(hit["run_cpu_s"], again["run_cpu_s"])          # what the battery's CPU cap counts (22.6)


class SpecKeyTests(unittest.TestCase):
    def test_a_misspelt_append_is_refused(self):
        held = [{"label": "broken", "pred": {"path": "stats.breakages", "op": "gt", "value": 0}}]
        self.assertEqual(spec_mod.expand(book_spec(**{"+failure": held}))["failure"], held)
        with self.assertRaisesRegex(SpecError, r"Unknown spec fields.*\+failrue"):
            spec_mod.expand(book_spec(**{"+failrue": held}))
        legacy = dict(legacy_spec(), variants=[{"+failure": []}, {"+failrue": held}])
        self.assertIn("variant 1: unknown keys +failrue", spec_mod.check_structure(legacy))


class LegacyBudgetTests(unittest.TestCase):
    def test_a_budget_that_leaves_the_robot_no_search_is_named(self):
        spec = legacy_spec()
        roomy = verify._verify_legacy(spec, (0,))
        self.assertNotIn("budget_warnings", roomy)
        steps = roomy["trials"][0]["reference_steps"]
        tight = verify._verify_legacy(dict(spec, budget={"steps": steps + 1, "time_s": 36000}), (0,))
        self.assertTrue(tight["passed"])                        # a warning for the author, no failure
        self.assertEqual(len(tight["budget_warnings"]), 1)
        self.assertIn("the reference takes {} of {} steps".format(steps, steps + 1), tight["budget_warnings"][0])


class SelectorTests(unittest.TestCase):
    def test_one_id_given_as_text_is_no_selector(self):
        clean = {"path": "clean", "op": "is_true"}
        state = {"entities": {"mug_1": {"clean": False}}}
        for key in ("ids", "not_ids", "tags_any"):
            for form in ({"forall": {"where": {key: "mug_1"}, "check": clean}},
                         {"agg": {"fn": "count", "where": {key: "mug_1"}}, "op": "eq", "value": 0}):
                with self.assertRaisesRegex(ValueError, "is a list"):
                    validate_predicate(form)
        validate_predicate({"forall": {"where": {"ids": "{mugs}"}, "check": clean}})    # bound by the build
        rule = {"forall": {"where": {"ids": ["mug_1"]}, "check": clean}}
        validate_predicate(rule)
        self.assertFalse(check(state, rule))


class PhaseTests(unittest.TestCase):
    def test_a_phase_judges_a_thing_that_is_gone_as_a_plain_task_does(self):
        vase = {"type": "vase", "broken": False, "location": "living"}
        base = {"entities": {"vase_1": vase}, "rooms": {"living": {}}, "stats": {}, "time_s": 0}
        now = dict(base, entities={}, logs={"gone": [{"entity": "vase_1", "last": dict(vase, broken=True)}]})
        phase = {"id": "p1", "success": [{"path": "entities.vase_1.broken", "op": "is_false"}],
                 "failure": [{"path": "entities.vase_1.broken", "op": "is_true"}],
                 "labels": {"success": ["whole"], "failure": ["broken"]}}

        def score(**block):
            return evaluation.score_phase(phase, now, now, base, task=dict(block, phases=[phase]))
        self.assertEqual(score(hardening={}), {"success": False, "failures": ["fail:broken"], "goal_fraction": 0.0})
        self.assertEqual(score(hardening={"absent_ok": ["whole"]})["goal_fraction"], 1.0)
        self.assertTrue(score()["success"])                             # a legacy phased task as before


class EvidenceTests(unittest.TestCase):
    def test_evidence_lapses_with_the_review_it_rests_on(self):
        folder = Path(tempfile.mkdtemp(prefix="gates_review_"))
        self.addCleanup(shutil.rmtree, folder, True)
        rows = folder / "exemptions.jsonl"
        spec = book_spec(catalog_id="T-gates-01")
        digest = verify.spec_hash(spec)
        row = {"catalog_id": spec["catalog_id"], "spec_hash": digest, "policy": "B2.x", "decision": "accept"}
        proof = {"catalog_id": spec["catalog_id"], "format": verify.EVIDENCE_FORMAT, "spec_hash": digest,
                 "implementation_hash": "code", "passed": True, "verdict": "HARDENED"}
        self.assertEqual(audit._state(proof, "code", spec), "review-changed")       # it names no review state at all
        with mock.patch.object(escapes, "EXEMPTIONS", rows):
            rows.write_text(json.dumps(row) + "\n", encoding="utf-8")
            proof["inputs"] = audit.bound_inputs(spec["catalog_id"], digest)
            self.assertEqual(audit._state(proof, "code", spec), "current")
            with mock.patch.object(verify, "_analysis_record", return_value={"protect": ["one more thing"]}):
                self.assertEqual(audit._state(proof, "code", spec), "review-changed")
            rows.write_text(json.dumps(row) + "\n" + json.dumps(dict(row, decision="revoke")) + "\n", encoding="utf-8")
            self.assertEqual(audit._state(proof, "code", spec), "review-changed")

    def test_no_evidence_with_part_of_the_domains(self):
        with mock.patch.dict(os.environ, {"HOUSE_SIM_DOMAINS": "cleaning"}), \
                self.assertRaisesRegex(ValueError, "HOUSE_SIM_DOMAINS"):
            audit.verify(root=Path(tempfile.gettempdir()) / "nowhere")


if __name__ == "__main__":
    unittest.main()
