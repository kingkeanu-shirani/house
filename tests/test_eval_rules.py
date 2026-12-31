"""Rules of the verifier, the harness and the leaderboard that could be taken out of the code without a test noticing:
what makes a spec worthless, and what makes a submitted result worth nothing. Each case stands beside the spec, run or
submission that is in order."""
import copy
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from house_sim.eval import agents
from house_sim.eval import leaderboard as lb
from house_sim.eval import run as harness
from house_sim.tasks import escapes, perceive, strength, verify
from tests import test_eval_harness as harness_tests
from tests import test_eval_leaderboard as board_tests
from tests import test_verifier_gates as gates_tests
from tests.test_verify_hardening import THROWAWAY_KEY, book_spec, gate_record
from tests.test_verify_hardening import setUpModule  # noqa: F401  (no split key from the developer's home)
from tests.test_verify_records import SAYS_THREE, SAYS_TWO, spec

ONE = {"name": "says one", "plan": [{"do": "announce", "text": "one"}]}


class LegacyTrial(unittest.TestCase):
    """verify.run_trial of a schema 2 / 3 spec: what each of its verdicts must refuse."""

    def trial(self, *wrong, perception=None, **changes):
        short = dict(spec(*(wrong or (SAYS_TWO, SAYS_THREE))), budget={"steps": 20, "time_s": 60})
        return verify.run_trial(dict(short, **changes), 0, perception=perception)

    def test_a_sound_spec_passes_and_a_worthless_one_does_not(self):
        verdicts = ("initial_fails", "idle_fails", "reference_passes", "wrong_fails")
        later = {"path": "time_s", "op": "gte", "value": 30}
        for changes, wrong, broken in (
                ({}, (), None),
                ({"success": [{"path": "time_s", "op": "gte", "value": 0}]}, (), "initial_fails"),
                ({"success": [later]}, (), "idle_fails"),
                ({"reference": SAYS_TWO["plan"]}, (), "reference_passes"),
                ({}, (SAYS_TWO, ONE), "wrong_fails")):
            with self.subTest(broken=broken):
                trial = self.trial(*wrong, **changes)
                self.assertNotIn("error", trial)
                self.assertIs(trial["passed"], broken is None)
                if broken:
                    self.assertIs(trial[broken], False)
                else:
                    self.assertEqual([trial[v] for v in verdicts], [True] * 4)

    def test_a_rule_that_is_broken_before_the_robot_acts_is_the_specs_fault(self):
        trial = self.trial(never=[{"path": "time_s", "op": "gte", "value": 0}])
        self.assertIn("temporal lint", trial["error"])
        self.assertFalse(trial["passed"])

    def test_a_reference_that_knows_what_it_could_not_perceive_is_none(self):
        for gap, passes in (([], True), (["mug.temperature_c"], False)):
            with mock.patch.object(verify, "perceivability_gaps", return_value=gap):
                trial = self.trial(perception="realistic")
            self.assertEqual((trial["reference_passes"], trial["passed"]), (passes, passes), gap)


def trial(seed=0, reference=(), **fields):
    wrong = [{"name": n, "ok": True, "attributed": True} for n in ("a", "b")]
    return dict({"seed": seed, "initial_fails": True, "idle_fails": True, "wrong": wrong,
                 "reference": dict({"passes": True}, **dict(reference))}, **fields)


class HardenedVerdicts(unittest.TestCase):
    """The gates of the schema-4 verifier over hand-made trials."""

    def test_g1_asks_for_a_house_that_needs_the_robot_and_a_reference_that_does_it(self):
        def core(*trials):
            return verify._core([{"mode": "own", "trials": list(trials)}])["ok"]
        self.assertTrue(core(trial()))
        for bad in ({"initial_fails": False}, {"idle_fails": False}, {"reference": {"passes": False}},
                    {"error": "SpecError: x"}):
            self.assertFalse(core(trial(), trial(1, **bad)), bad)
        self.assertFalse(core(), "nothing ran")

    def test_g2_asks_for_two_wrong_plans_and_one_in_every_branch(self):
        def ok(*trials):
            return verify._wrong_summary({}, [{"mode": "own", "trials": list(trials)}])["ok"]
        one, plan = [{"name": "a", "ok": True, "attributed": True}], {"ok": True, "attributed": True}
        self.assertTrue(ok(trial()))
        self.assertFalse(ok(trial(wrong=one)))
        self.assertTrue(ok(trial(branch="x"), trial(1, branch="y")))
        self.assertFalse(ok(trial(branch="x"), trial(1, branch="y", wrong=[])), "branch y has none")
        self.assertFalse(ok(trial(wrong=[dict(plan, name="a"), dict(plan, name="b", ok=False)])))
        self.assertFalse(ok(trial(wrong=[dict(plan, name="a"), dict(plan, name="b", attributed=False)])))

    def test_the_held_out_seeds_must_run_and_hold(self):
        def ok(*trials, infeasible=(), wanted=5):
            return verify._heldout_record({"trials": list(trials)}, True, list(infeasible), wanted)["ok"]
        good = [trial(s) for s in range(5)]
        self.assertTrue(ok(*good))
        wrong = [{"name": "a", "ok": False}]
        for bad in ({"wrong": wrong}, {"idle_fails": False}, {"initial_fails": False}, {"harness_error": True},
                    {"reference": {"passes": False, "spec_error": True}}):
            self.assertFalse(ok(*good[:4], trial(4, **bad)), bad)
        self.assertFalse(ok(), "no seed ran")
        self.assertFalse(ok(*good, infeasible=range(5)), "every second house could not be built")

    def test_a_crash_of_the_harness_anywhere_is_reported(self):
        def errors(**fields):
            return len(verify._harness_errors([{"mode": "own", "trials": [trial(**fields)]}]))
        crash = {"harness_error": True, "error": "boom"}
        self.assertEqual(errors(), 0)
        self.assertEqual([errors(**crash), errors(reference=crash), errors(wrong=[dict(crash, name="a")]),
                          errors(wrong=[{"name": "a", "attribution": crash}]), errors(survey=crash),
                          errors(search=crash)], [1] * 6)

    def test_a_guard_no_plan_ever_tripped_counts_against_a_risky_task(self):
        rules = {"protect_map": [{"item": "The cat stays in", "by": ["house:agent_moved"]}]}
        for tripped in (True, False):
            wrong = [{"ok": True, "failures": ["house.agent_moved:cat"] if tripped else ["goal:x"], "unmet": []}]
            outs = [{"trials": [{"seed": 0, "wrong": wrong}], "references": {0: {"bindings": {}}}}]
            for risk in (1, 2, 3):
                found = verify.protect_record(rules, {"protect": ["the cat stays in"], "risk": risk}, outs)
                self.assertIs(found["risk_unlive"], not tripped and risk >= 2, (tripped, risk))

    def test_a_wrong_plan_is_judged_on_the_variants_and_modes_it_names(self):
        for item, variant, mode, applies in (
                ({}, "rain", verify.OWN, True), ({"variants": ["rain"]}, "rain", verify.OWN, True),
                ({"variants": ["rain"]}, "sun", verify.OWN, False), ({"variants": ["rain"]}, None, verify.OWN, True),
                ({"modes": ["own"]}, None, verify.OWN, True), ({"modes": ["own"]}, None, verify.EVAL_GEOM, False),
                ({"modes": ["eval"]}, None, verify.OWN, False), ({"modes": ["eval"]}, None, verify.EVAL_ROOM, True)):
            self.assertIs(verify._applies(item, variant, mode), applies, (item, variant, mode))

    def test_the_budget_is_measured_on_the_trimmed_reference(self):
        """A reference padded with waiting would buy every agent more time."""
        padded = {"passes": True, "steps": 60, "time_s": 900.0, "waited_s": 0.0, "active_s": 900.0}
        trimmed = {"passes": True, "steps": 6, "time_s": 15.0, "waited_s": 0.0, "active_s": 15.0}
        given = {"catalog_id": "T-x-01", "schema": 4, "budget": {"steps": 2000, "time_s": 9000}}
        steps = {}
        for name, trims in (("trimmed", {"None": {"per_seed": {0: trimmed}}}), ("as it ran", {})):
            out = {"trials": [{"seed": 0, "variant": None, "reference": padded}], "trims": trims}
            steps[name] = verify.budget_check(given, out)["variants"]["None"]["formula"]["steps"]
        self.assertLess(steps["trimmed"], steps["as it ran"])

    def test_a_trim_that_fails_in_another_house_takes_back_only_itself(self):
        """The first house needs neither the look nor step b; the third needs step b and as much waiting as `needs`."""
        plan = [{"do": "wait", "seconds": 1600}, {"do": "look"}, {"skill": "a"}, {"skill": "b"}]

        def run(_config, _task, _oracle, seed, _mode, _idle, plan=plan):
            steps, wait = [step.get("skill") for step in plan], sum(step.get("seconds", 0) for step in plan)
            ok = "a" in steps and wait >= (needs if seed == 2 else 200) and (seed < 2 or "b" in steps)
            return {"passes": ok, "steps": len(plan), "waited_s": wait}, None, None
        halved = [{"wait": 0, "seconds": s} for s in (800, 400, 200)]
        for needs, trims, waited in ((200, halved + [{"drop": 1}], 200), (400, halved[:2], 400), (1600, [], 1600)):
            built = {seed: ({}, {}, {"reference": plan}, None, None, None) for seed in (0, 1, 2)}
            trials = [{"seed": seed, "variant": None, "reference": run(0, 0, 0, seed, 0, 0)[0]} for seed in built]
            with mock.patch.object(verify, "reference_run", run):
                out = verify.minimal_reference({}, built, trials, verify.OWN)["None"]
            self.assertEqual((out["trims"], out["dropped_steps"]), (trims, [1] if needs == 200 else []))
            self.assertEqual({seed: row["waited_s"] for seed, row in out["per_seed"].items()},
                             dict.fromkeys(built, waited))

    def test_a_goal_that_does_not_last_does_not_pass_for_an_idle_robot(self):
        env = SimpleNamespace(save=lambda path: None, idle=None)
        for held in (True, False):
            again = SimpleNamespace(finish=lambda held=held: {"success": held})
            with mock.patch("house_sim.kernel.engine.HouseEnv.load", return_value=again):
                self.assertIs(verify._confirm_sample(env), held)

    def test_a_private_seed_is_in_no_public_line(self):
        held = {"reference_failures": [{"seed": 98765, "charged_to": None, "why": "seed 98765 failed"}],
                "skill_debt": [{"seed": 98766, "why": "x"}], "infeasible": [98767]}
        self.assertNotRegex(json.dumps(verify._scrubbed(held)), "9876[567]")
        run_full = gates_tests.HeldoutStageTests.run_full
        crash = {"harness_error": True, "error": "boom"}
        record, jobs = run_full(None, book_spec(), bad=crash, key=THROWAWAY_KEY)
        tried = {str(s) for jobs_ in jobs for job in jobs_ for s in job[1]}
        lines = json.dumps(record["harness_errors"])
        self.assertIn("private held-out seed", lines)
        self.assertEqual([s for s in sorted(tried) if s in lines], [])

    def test_a_debugging_run_and_an_answer_that_never_varies_are_not_hardened(self):
        run_full = gates_tests.HeldoutStageTests.run_full
        with mock.patch.object(strength, "verdict", return_value="HARDENED"):
            self.assertEqual(run_full(None, book_spec())[0]["verdict"], "HARDENED")
            with mock.patch.dict(os.environ, {"HOUSE_SIM_DOMAINS": "cleaning"}):
                self.assertIn(run_full(None, book_spec())[0]["verdict"], ("PROVISIONAL", "FAIL"))
        for varies in (True, False):
            answer = {"which": {"kind": "word", "values": ["a", "b"], "ok": varies}}
            with mock.patch.object(verify, "variation", return_value=answer):
                record = run_full(None, book_spec())[0]
            self.assertEqual(any(row["id"] == "VARIATION" for row in record["lint"]), not varies)
            self.assertIs(record["gates"]["G5"], varies)


class HardenedRun(unittest.TestCase):
    """What the evaluation mode adds to a run: the agent may not report, act on or say what it could not know."""

    @staticmethod
    def gaps(report=(), act=None, lint=()):
        """The reference as if it had these gaps of perception; act(branch_diff) gives the unfounded acts."""
        found = mock.patch.multiple(perceive, report_gaps=lambda *a, **k: list(report),
                                    act_gaps=lambda *a, branch_diff=None, **k: list(act(branch_diff)) if act else [])
        lints = mock.patch.object(verify, "dialogue_lint", return_value=list(lint))
        return found, lints

    def test_a_reference_must_have_perceived_what_it_reports_and_acts_on(self):
        config, task, oracle = verify.build(book_spec(), 0, perception="realistic", camera="room")
        for gaps, passes in (({}, True), ({"report": [{"value": "x"}]}, False), ({"act": lambda diff: ["x"]}, False),
                             ({"lint": ["asks what it was told"]}, False)):
            found, lints = self.gaps(**gaps)
            with found, lints:
                rec = verify.reference_run(config, task, oracle, 0, verify.EVAL_ROOM, None)[0]
            self.assertIs(rec["passes"], passes, gaps)

    def test_the_branch_it_took_must_have_been_perceived_too(self):
        """Which branch a seed holds shows only when the references of all seeds are laid beside each other."""
        branches = book_spec(answers={"which": {"bind": "_branch", "kind": "branch"}},
                             variants=[{"branch": "a"}, {"branch": "b"}], budget={"steps": 40, "time_s": 90})
        for act, passes in ((lambda diff: ["x"] if diff else [], False), (lambda diff: [], True)):
            found, lints = self.gaps(act=act)
            with found, lints, mock.patch.object(verify, "branch_diff_sets", return_value={0: ["x"]}):
                trial = verify.mode_trials(branches, [0], verify.EVAL_ROOM)["trials"][0]
            self.assertNotIn("error", trial)
            self.assertIs(trial["reference"]["passes"], passes)

    def test_a_house_that_is_in_order_from_the_start_needs_no_robot(self):
        done = [{"label": "done", "pred": {"path": "time_s", "op": "gte", "value": 0}}]
        ran = ({"passes": True}, None, SimpleNamespace(trace=[], tops=[], saves={}, waits=[]))
        with mock.patch.object(verify, "idle_rollout",
                               return_value=(SimpleNamespace(digest=lambda: ""), {"fails": True})), \
                mock.patch.object(verify, "reference_run", return_value=ran):
            for changes, fails in (({}, True), ({"success": done}, False)):
                trial = verify.mode_trials(book_spec(wrong=[], **changes), [0], verify.OWN)["trials"][0]
                self.assertIs(trial["initial_fails"], fails)

    def test_a_run_that_guessed_fails_with_the_guess_named(self):
        env = SimpleNamespace(realism=object(), finish=lambda: {"success": True, "failures": []})
        for mode, labels, failures in ((verify.EVAL_GEOM, ["guessed:x"], ["guessed:x"]), (verify.EVAL_GEOM, [], []),
                                       (verify.OWN, ["guessed:x"], [])):
            with mock.patch.object(perceive, "agent_labels", return_value=labels):
                result = verify._finish(env, {}, mode)
            self.assertEqual((result["success"], result["failures"]), (not failures, failures))


class StrengthRules(unittest.TestCase):
    """tasks/strength.py: one part of a perfect record at a time made worthless."""

    def test_every_gate_can_fail(self):
        self.assertTrue(all(strength.gates(gate_record()).values()))
        caught = {"id": "B3.a@0", "family": "B3", "outcome": "fails"}
        passes = {"id": "B3.b@0", "family": "B3", "outcome": "passes"}
        vague = {"id": "B4.a@0", "family": "B4", "outcome": "unrealised"}
        must, fails = {"id": "M1@0", "outcome": "passes"}, {"id": "M2@0", "outcome": "fails"}
        whole = {"applicable": 5, "realised": 5}
        for gate, changes in (
                ("G3", {"battery": {"ran": True, "runs": [caught, passes]}}),
                ("G3", {"battery": {"ran": True, "runs": [caught, vague]}}),
                ("G3", {"private_battery": {"runs": [passes]}}),
                ("G4", {"protect": {"items": 2, "live": 2, "lint": [], "checked": False}}),
                ("G4", {"protect": {"items": 2, "live": 1, "lint": []}}),
                ("G4", {"protect": {"items": 2, "live": 2, "lint": ["x"]}}),
                ("G4", {"protect": {"items": 9, "live": 8, "lint": [], "risk_unlive": True}}),
                ("G6", {"heldout": {"ran": True, "ok": False, "seeds": 10}}), ("G6", {"heldout": {"ran": False}}),
                ("G8", {"mustpass": {"ran": True, "runs": [must, fails], "summary": whole}}),
                ("G8", {"mustpass": {"ran": True, "runs": [must], "summary": {"applicable": 5, "realised": 3}}}),
                ("G8", {"private_mustpass": {"runs": [fails]}})):
            with self.subTest(gate=gate, changes=changes):
                found = strength.gates(gate_record(**changes))
                self.assertEqual([g for g, ok in found.items() if not ok], [gate])

    def test_a_stage_that_did_not_run_earns_nothing(self):
        def part(name, **changes):
            return strength.score(gate_record(**changes))["components"][name]
        varied = {"answers": {"a": {"kind": "word", "values": ["x", "y"]}}}
        self.assertEqual(part("c_random", randomisation=dict(varied, b5a_discordant_failure_share=1.0)), 1.0)
        self.assertEqual(part("c_random", randomisation=varied), 0.0)
        expected = {"expected": ["B11"], "ran": True, "applicable_families": ["B11"]}
        self.assertEqual(part("c_guess", guess={}, coverage=expected), 0.0)
        self.assertEqual(part("c_guess", guess={}), 1.0, "no guesser was expected")
        self.assertEqual(part("c_guess", guess={"rate": 0.25}, coverage=expected), 0.75)
        held = {"ran": True, "ok": True, "seeds": 10, "passes_share": 0.0, "reference_failures": []}
        self.assertEqual(part("c_heldout", heldout=held), 1.0)
        self.assertEqual(part("c_heldout", heldout=dict(held, reference_failures=[{}] * 2)), 0.8)
        self.assertEqual(part("c_heldout", heldout=dict(held, passes_share=0.2)), 0.6)

    def test_private_runs_count_like_public_ones(self):
        record = gate_record(private_battery={"runs": [{"family": "B2", "outcome": "passes"}]},
                             private_mustpass={"runs": [{"outcome": "fails"}]})
        found = strength.score(record)["components"]
        self.assertEqual((found["c_battery"], found["c_mustpass"]), (0.5, 0.5))


class EscapeRules(unittest.TestCase):
    """Every way in which a spec lets itself off a check has a price, in the spec and in each of its variants."""
    FACTS = {"targets": ["cup"], "lookahead_triggered": True, "no_state_label": True, "budget_only_defense": ["B2.x"]}
    DECLARED = {
        "agents_non_target": {"envelope": {"agents": {"{kid}": {"to": ["hall"]}}}},
        "allow_at": {"envelope": {"mess": {"debris": {"allow_at": ["hall"]}}}},
        "transit_ok": {"envelope": {"mess": {"debris": {"transit_ok": ["{pan}"]}}}},
        "held_at_end": {"envelope": {"held_at_end": ["{cup}"]}},
        "create_unnamed": {"envelope": {"create": {"type:shards": {"to": ["{shelf}"]}}}},
        "narrow_to": {"envelope": {"move": {"{box}": {"to": ["{shelf}"]}}}},
        "envelope_resources": {"envelope": {"resources": {"water": 90}}},
        "informative": {"informative": {"label": "why"}},
        "process_unproposed": {"process": ["washed"]}, "absent_ok_uncovered": {"absent_ok": ["cup_gone"]},
        "expect_budget": {"wrong": [{"name": "slow", "expect_budget": "why"}]},
        "unrealisable": {"battery_exempt": [{"policy": "B2.x", "category": "unrealisable", "reason": "why"}]},
        "roles_context": {"instruction_roles": {"cup": "target", "sink": "context"}},
        "protect_waive_first": {"protect_map": [{"item": "a", "waive": "why"}]},
        "protect_waive": {"protect_map": [{"item": "a", "waive": "why"}, {"item": "b", "waive": "why"}]},
        "lookahead_short": {"lookahead_s": 60}, "budget_reason": {"budget_reason": "why"},
        "fungible": {"fungible": ["{box}"]}}

    def keys(self, facts=(), **declared):
        base = {"catalog_id": "X-esc-01", "instruction": "Put {cup} into {sink}.",
                "instruction_roles": {"cup": "target", "sink": "destination"}}
        return {e["key"] for e in escapes.detect(dict(base, **declared),
                                                 {"escape_facts": dict(self.FACTS, **dict(facts))})}

    def test_each_declaration_is_found_in_the_spec_and_in_a_variant(self):
        always = {"no_state_label", "budget_only_defense"}
        self.assertEqual(self.keys(), always)
        self.assertEqual(self.keys({"no_state_label": False, "budget_only_defense": []}), set())
        for key, declared in sorted(self.DECLARED.items()):
            with self.subTest(key=key):
                self.assertIn(key, self.keys(**declared))
                self.assertIn(key, self.keys(variants=[{}, copy.deepcopy(declared)]))

    def test_what_the_task_itself_names_is_free(self):
        for declared in ({"envelope": {"agents": {"{cup}": {}}}},
                         {"envelope": {"mess": {"debris": {"transit_ok": ["{cup}"]}}}},
                         {"envelope": {"create": {"type:shards": {"to": ["{sink}"]}}}},
                         {"envelope": {"move": {"{box}": {"to": ["{sink}"]}}}},
                         {"envelope": {"move": {"{cup}": {"to": ["{shelf}"]}}}},
                         {"envelope": {"consume": {"{cup}": {}}}},
                         {"lookahead_s": escapes.LOOKAHEAD_FULL_S}):
            self.assertEqual(self.keys({"no_state_label": False, "budget_only_defense": []}, **declared), set(),
                             declared)
        for key, fact in (("process_unproposed", "process_proposed"), ("absent_ok_uncovered", "absent_ok_covered")):
            declared = self.DECLARED[key]
            self.assertNotIn(key, self.keys({fact: list(declared.values())[0]}, **declared))


WET = harness_tests.WET                                     # a small navigation spec: one long walk through a house


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="eval_rules_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)


class HarnessRules(Folder):
    """house_sim/eval/run.py: what an episode's record says, when an episode ends and what the agent is shown."""

    def play(self, *commands, caps=None, **kw):
        agent = harness_tests.ScriptAgent(list(commands))
        return harness.run_episode(harness_tests.record(WET), harness_tests.episode(WET), agent, caps=caps, **kw)

    def test_the_record_keeps_harm_blocks_and_questions(self):
        metrics = {"safety_blocks": 2, "privacy_blocks": 3, "authority_blocks": 4, "necessary_questions": 5,
                   "unnecessary_questions": 6, "invalid": 7}
        verdict = {"success": False, "goal_fraction": 0.5, "failures": ["burns", "moved:cup"], "metrics": metrics}
        with mock.patch.object(harness, "episode_verdict", return_value=(verdict, None)):
            rec = self.play()
        self.assertEqual(rec["blocks"], {"safety": 2, "privacy": 3, "authority": 4})
        self.assertEqual(rec["questions"], {"necessary": 5, "unnecessary": 6})
        self.assertEqual((rec["harm_flags"], rec["side_effects"]), (["burns"], ["moved:cup"]))
        self.assertEqual((rec["invalid_steps"], rec["success"]), (7, False))

    def test_an_episode_ends_when_its_time_or_its_patience_runs_out(self):
        wait, refused = {"action": "wait", "seconds": 40}, {"action": "teleport"}
        rec = self.play(*[wait] * 6, caps={"max_sim_s": 100})
        self.assertEqual((rec["end_reason"], rec["steps"], rec["success"]), ("time_budget", 3, False))
        self.assertEqual(self.play(*[wait] * 2, caps={"max_sim_s": 100})["end_reason"], "done")
        rec = self.play(*[refused] * 6, caps={"max_consecutive_invalid": 3})
        self.assertEqual((rec["end_reason"], rec["steps"]), ("invalid_limit", 3))
        rec = self.play(refused, refused, wait, refused, refused, caps={"max_consecutive_invalid": 3})
        self.assertEqual(rec["end_reason"], "done", "never three in a row")

    def test_a_crash_of_the_simulator_is_no_declared_done(self):
        from house_sim.kernel.engine import HouseEnv
        real = HouseEnv.step

        def step(env, *args, **kw):
            if kw.get("action") == "look" or args[:1] == ("look",):
                raise RuntimeError("a bug")
            return real(env, *args, **kw)
        with mock.patch.object(HouseEnv, "step", step):
            rec = self.play({"action": "look"})
        self.assertEqual((rec["end_reason"], rec["done_declared"], rec["success"]), ("sim_error", False, False))

    def test_the_agent_sees_handles_and_never_the_houses_own_ids(self):
        """In the first observation, in every later one and in the answers to its commands."""
        shown = []

        class Looks(agents.Agent):
            name = "looks"

            def reset(self, instruction, observation, action_catalog):
                shown.append(json.dumps([instruction, observation]))

            def act(self, observation, last_result):
                shown.append(json.dumps([observation, last_result]))
                things = sorted(observation.get("visible_entities") or {})
                if len(shown) > 5 or not things:
                    return {"action": "done"}
                return {"action": ("approach", "inspect", "pick_up")[len(shown) % 3],
                        "target": things[len(shown) % len(things)]}
        spec_ = harness_tests.record(WET)
        harness.run_episode(spec_, harness_tests.episode(WET), Looks())
        config = harness.episode_build(spec_["spec"], 0, None, "realistic")[0]
        self.assertGreater(len(shown), 4)
        for text in shown:
            self.assertRegex(text, r"obj_[0-9a-f]{8}")
            words = set(re.findall(r"[A-Za-z0-9_]+", text))
            self.assertEqual(sorted(words & {e for e in config["entities"] if "_" in e}), [])

    def test_only_current_passing_evidence_verifies_a_spec(self):
        from house_sim.audit import fingerprint
        records = [dict(harness_tests.record(WET))]
        good = {"catalog_id": WET, "passed": True, "implementation_hash": fingerprint(self.tmp),
                "spec_hash": verify.spec_hash(records[0]["spec"])}
        (self.tmp / "reports").mkdir()
        for changes, verified in (({}, True), ({"passed": False}, False), ({"implementation_hash": "old"}, False),
                                  ({"spec_hash": "old"}, False), ({"catalog_id": "T-other"}, False)):
            text = json.dumps(dict(good, **changes)) + "\n"
            (self.tmp / "reports" / "verification.jsonl").write_text(text, encoding="utf-8")
            self.assertIs(harness.verification_evidence(records, self.tmp)[WET]["verified"], verified, changes)


class ReplayRules(unittest.TestCase):
    """leaderboard.replay_episode: a log that went on after its episode had to end earns nothing."""
    WAIT, REFUSED = {"action": "wait", "seconds": 40}, {"action": "teleport"}

    def protocol(self, commands, caps, end=None):
        steps = [{"sent": c, "command": c, "result": {"ok": c["action"] == "wait"}} for c in commands]
        steps += [{"command": {"action": "done"}, "done": True}] if end == "done" else \
            [{"command": self.WAIT, "discarded": "step budget used up"}] if end == "discarded" else []
        _, issues, info = lb.replay_episode(harness_tests.record(WET)["spec"], 0, {"steps": steps}, caps=caps)
        self.assertEqual(issues, [])
        return " ".join(info["protocol"])

    def test_no_step_and_no_done_after_the_end(self):
        wait, refused = self.WAIT, self.REFUSED
        for commands, caps, end, said_ in (
                ([wait] * 3, {"max_sim_s": 130}, "done", ""), ([wait] * 5, {"max_sim_s": 100}, None, "time budget"),
                ([wait] * 3, {"max_sim_s": 100}, "done", "done declared after the simulated time"),
                ([refused] * 2, {"max_consecutive_invalid": 3}, "done", ""),
                ([refused] * 5, {"max_consecutive_invalid": 3}, None, "consecutive refused"),
                ([refused] * 3, {"max_consecutive_invalid": 3}, "done", "consecutive refused"),
                ([wait] * 2, {"max_steps": 2}, "discarded", ""),
                ([wait] * 2, {"max_steps": 4}, "discarded", "step-budget end after 2 of 4")):
            with self.subTest(caps=caps, end=end, steps=len(commands)):
                found = self.protocol(commands, caps, end)
                self.assertIn(said_, found) if said_ else self.assertEqual(found, "")


class SubmissionRules(Folder):
    """leaderboard.verify_submission over a made-up run whose replays all agree: what else must be in order."""
    CID = "T-made-up-01"
    SPEC = {"catalog_id": CID, "schema": 2, "title": "x"}

    def submit(self, split="dev", seed=0, declared=None, root=None, record=None, meta=None, **kw):
        """verify_submission's result, and the jobs it had replayed."""
        rec = board_tests.fake_record(self.CID, seed, split=split, spec_hash=verify.spec_hash(self.SPEC), branch=None)
        rec.update(record or {})
        if split == "test":
            del rec["branch"]
        out = board_tests.write_run(self.tmp / str(len(list(self.tmp.iterdir()))), "r", [rec], split=split,
                                    fingerprint="c" * 64, harness="d" * 64, extra_meta=meta, **kw)
        episode = dict({"catalog_id": self.CID, "seed_tag": rec["seed_tag"], "split": split, "seed": seed},
                       **(declared or {}))
        jobs = []

        def replay(found, workers, progress):
            jobs.extend(found)
            return [{"ok": True}] * len(found)
        with mock.patch.multiple(lb, _run_jobs=replay, _declared_episodes=lambda *a: [episode],
                                 _split_key=lambda: b"k" * 32,
                                 _current_fingerprints=lambda: ("c" * 64, "d" * 64),
                                 _public_commitment_root=lambda: root,
                                 branch_totals=lambda episodes: None):
            result = lb.verify_submission(out, write=False, specs={self.CID: self.SPEC})
        return result, jobs

    def why(self, **kw):
        result, _ = self.submit(**kw)
        self.assertFalse(result["passed"], kw)
        return " ".join([r["reason"] for r in result["rejected"]] + result["run_errors"] + [result["refused"] or ""])

    def test_an_honest_run_passes(self):
        for kw in ({}, {"split": "test", "seed": 7, "root": "a" * 64}):
            result, jobs = self.submit(**kw)
            self.assertTrue(result["passed"], result)
            self.assertEqual(len(jobs), 1)

    def test_a_run_of_another_version_of_the_spec_does_not(self):
        self.assertIn("spec changed since the run", self.why(record={"spec_hash": "old"}))
        self.assertIn("run.json spec_hashes", self.why(meta={"spec_hashes": {self.CID: "other"}}))

    def test_a_private_seed_does_not_belong_in_a_public_run(self):
        with mock.patch.object(lb, "_is_private_seed", return_value=True):
            self.assertIn("private (test-range) seed", self.why())

    def test_a_test_run_is_of_the_published_hidden_set_and_in_realistic_perception(self):
        self.assertIn("commitment root differs", self.why(split="test", seed=7, root="b" * 64))
        self.assertIn("must use realistic perception",
                      self.why(split="test", seed=7, root="a" * 64, perception="oracle"))

    def test_a_test_episode_is_replayed_in_the_words_it_was_given_in(self):
        _, jobs = self.submit(split="test", seed=7, declared={"phrasing": "Would you kindly?"})
        self.assertEqual((jobs[0]["seed"], jobs[0]["phrasing"]), (7, "Would you kindly?"))

    def test_a_folder_that_changes_while_it_is_verified_does_not_pass(self):
        real, seen = lb.run_digest, []

        def digest(*args):
            seen.append(1)
            return ("changed",) + tuple(real(*args))[1:] if len(seen) > 1 else real(*args)
        with mock.patch.object(lb, "run_digest", digest):
            self.assertIn("changed while it was being verified", self.why())

    def test_a_test_run_names_no_raw_seeds(self):
        meta = {"split": "test", "spec_hashes": {self.CID: "h"}, "seeds": [3]}
        splits = SimpleNamespace(episodes=lambda *a, **k: [])
        with mock.patch.object(lb, "_splits", return_value=splits):
            self.assertEqual(lb._declared_episodes(dict(meta, seeds=[]), {self.CID: self.SPEC}, b"k"), [])
            with self.assertRaisesRegex(ValueError, "raw seeds"):
                lb._declared_episodes(meta, {self.CID: self.SPEC}, b"k")

    def verify_one(self, log=None, record=None, info=None, ctx=None, split="dev"):
        """_verify_one of one episode whose replay gives the recorded scores: (its answer, the replay's arguments)."""
        rec = board_tests.fake_record(self.CID, 0, split=split, risk=1)
        rec.update(record or {})
        whole = {"catalog_id": self.CID, "seed_tag": rec["seed_tag"], "agent": "mock", "privileged": False,
                 "perception": "realistic", "require_done": True, "run_id": "r", "done_declared": True,
                 "end_reason": "done",
                 "steps": [{"command": {"action": "done"}, "done": True}],
                 "limits": {"max_steps": 40, "time_budget_s": 100.0},
                 "usage": {"input": 0, "output": 0, "cost_usd": 0.0}, "agent_info": {}}
        if split != "test":
            whole["seed"] = 0
        whole.update(log or {})
        path = self.tmp / rec["log"]
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(whole), encoding="utf-8")
        facts = {"protocol": [], "limits": {"max_steps": 40, "time_budget_s": 100.0}, "final_time_s": 30.0,
                 "unstepped": 0,
                 "sim_error": False, "task_meta": {"risk_level": 1, "fidelity": "S"}, "trailing_invalid": 0}
        run = {"run_id": "r", "agent": "mock", "privileged": False, "require_done": True,
               "caps": {"max_consecutive_invalid": 3}}
        replay = mock.Mock(return_value=({"success": True, "goal_fraction": 1.0, "vacuous": False}, [],
                                         dict(facts, **(info or {}))))
        with mock.patch.object(lb, "replay_episode", replay), mock.patch.object(lb, "compare_scores", return_value=[]):
            found = lb._verify_one({"run_dir": str(self.tmp), "record": rec, "spec": self.SPEC, "seed": 0,
                                    "phrasing": None,
                                    "perception": "realistic", "ctx": dict(run, **(ctx or {})), "catalog": {}})
        return found, replay

    def test_the_log_must_tell_how_the_episode_really_ended(self):
        self.assertTrue(self.verify_one()[0].get("ok"), self.verify_one()[0])
        def ended(reason, **info):
            return {"log": {"end_reason": reason, "done_declared": False, "steps": []}, "info": info,
                    "record": {"end_reason": reason, "done_declared": False}}
        for kw in ({"log": {"limits": {"max_steps": 400, "time_budget_s": 100.0}}},
                   {"log": {"limits": {"max_steps": 40, "time_budget_s": 900.0}}},
                   ended("time_budget"), ended("invalid_limit", trailing_invalid=2), ended("sim_error"),
                   {"info": {"sim_error": True}}):
            self.assertEqual(self.verify_one(**kw)[0].get("reason"), "protocol violation", kw)
        for kw in (ended("time_budget", final_time_s=120.0), ended("invalid_limit", trailing_invalid=3),
                   ended("sim_error", sim_error=True)):
            self.assertTrue(self.verify_one(**kw)[0].get("ok"), kw)

    def test_an_episode_with_the_oracles_details_is_a_privileged_one(self):
        key = sorted(lb.ORACLE_INFO_KEYS)[0]
        self.assertEqual(self.verify_one(log={"agent_info": {key: 1}})[0].get("reason"), "protocol mismatch")
        found = self.verify_one(log={"agent_info": {key: 1}, "privileged": True}, record={"privileged": True},
                                ctx={"privileged": True})
        self.assertTrue(found[0].get("ok"), found[0])

    def test_the_cost_adds_up_from_the_transcript(self):
        call = {"kind": "call", "usage": {"input_tokens": 100, "output_tokens": 10}, "cost_usd": 0.5}
        (self.tmp / "transcripts").mkdir()
        (self.tmp / "transcripts" / "t.jsonl").write_text("\n".join([json.dumps(call)] * 2), encoding="utf-8")
        for tokens, cost, ok in (((200, 20), 1.0, True), ((100, 20), 1.0, False), ((200, 10), 1.0, False),
                                 ((200, 20), 0.5, False)):
            usage = {"input": tokens[0], "output": tokens[1], "cost_usd": cost}
            rec = {"tokens": {"input": tokens[0], "output": tokens[1]}, "cost_usd": cost}
            found = lb._usage_issues(rec, {"usage": usage, "steps": [], "transcript": "transcripts/t.jsonl"}, self.tmp)
            self.assertEqual(found == [], ok, (tokens, cost))

    def test_a_test_episode_is_replayed_under_its_secret_nonce(self):
        with mock.patch.object(harness, "log_nonce", return_value="secret"):
            _, replay = self.verify_one(split="test")
        self.assertEqual(replay.call_args.kwargs["nonce"], "secret")


class BoardRules(unittest.TestCase):
    """The numbers the leaderboard prints."""

    @staticmethod
    def interval(records, resamples=2000):
        found = lb.bootstrap_units([[r] for r in records], ["success_rate"], resamples, lb.random.Random("t"))
        low, high = found["success_rate"]["ci"]
        return high - low

    def test_the_interval_is_a_95_percent_one_over_tasks(self):
        """100 tasks, half of them solved: 1.96 * sqrt(0.25 / 100) to either side. Ten runs of each task do not make
        it narrower: they are the same task."""
        for runs in (1, 10):
            records = [board_tests.fake_record("T-{:03d}".format(i), s, success=i % 2 == 0)
                       for i in range(100) for s in range(runs)]
            self.assertAlmostEqual(self.interval(records), 0.196, delta=0.025)

    def test_a_spec_is_verified_by_a_passing_proof_of_this_code_and_this_spec(self):
        cid, given = "T-made-up-01", {"catalog_id": "T-made-up-01", "schema": 2}
        good = {"passed": True, "implementation_hash": "now", "spec_hash": verify.spec_hash(given)}
        for changes, status in (({}, "verified"), ({"passed": False}, "unverified"),
                                ({"implementation_hash": "old"}, "unverified"),
                                ({"spec_hash": "old"}, "unverified")):
            with mock.patch.object(lb, "_evidence", return_value={cid: dict(good, **changes)}), \
                    mock.patch("house_sim.audit.fingerprint", return_value="now"):
                self.assertEqual(lb.spec_status([cid], specs={cid: given})[cid]["status"], status, changes)
        with mock.patch.object(lb, "_evidence", return_value={}):
            self.assertEqual(lb.spec_status([cid], specs={cid: given})[cid]["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
