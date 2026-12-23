"""house_physics/run4.py scores what its runs tested (standard library only, synthetic rows: no engine runs here)."""
import contextlib
import io
import random
import re
import unittest

from house_physics import run4, tasks, trial

STRICT = {"strictA": True, "strictB": True, "strictC": True, "D1": True}
PASSED = {"house_success": True, "checks": STRICT, "status": "success", "class": "placed"}
FAILED = {"house_success": False, "checks": dict.fromkeys(STRICT, False), "status": "open", "class": "closed"}


def verdicts(scored):
    return {i: ok for i, ok, _ in scored}


def control(h, **checks):
    return {"h_open": h, "class": "placed", "checks": dict({"D1": False, "strictA": False}, **checks)}


def b_rows(status):
    """Task B's sweep, one run per plan and p; status(plan, p) or None for a run that gave nothing to score."""
    return [{"plan": plan, "p": p, "status": status(plan, p), "checks": {}} for plan in ("reference", tasks.B_WRONG[1])
            for p in run4.B_P if status(plan, p)]


def c_row(plan, r, spilled_l, overshoot_ml=1.0, cls="placed"):
    return {"plan": plan, "r": r, "class": cls, "mu": 0.5, "z_err": 0.0, "house_success": False, "failures": [],
            "unmet": [], "overshoot_ml": overshoot_ml, "liquid": {"spilled_l": spilled_l, "landing_max_m": 0.0},
            "house_spills": 0, "checks": {"strictC": False, "D1": True, "S4": True, "S4_items": []},
            "identity_mps": 0.0, "wall_s": 1.0, "v_peak_mps": 1.0}


class PredictionsNeedRuns(unittest.TestCase):
    def test_task_a_controls(self):
        good = [control(0.01, D1=True), control(0.03), control(0.05)]
        self.assertIs(verdicts(run4.score({}, PASSED, good))["P2"], True)
        self.assertIs(verdicts(run4.score({}, PASSED, []))["P2"], None)
        self.assertIs(verdicts(run4.score({}, PASSED, good[:2]))["P2"], None)              # nothing at 0.05
        self.assertIs(verdicts(run4.score({}, PASSED, [control(0.01)]))["P2"], False)       # one broken run is a miss
        lost = [dict(c, **{"class": "diverged"}) for c in good]
        scored = run4.score({}, PASSED, lost)
        self.assertIs(verdicts(scored)["P2"], None)                                        # the numerics blew up
        self.assertIn("D1 pass at 0.01: 0/0", scored[1][2])

    def test_task_a_grasp_height(self):
        def p4(low, high, runs):
            ref = {"H1_fail_by_z": {"z=0.0": low, "z=0.02": high}, "runs_by_z": {"z=0.0": 9, "z=0.02": runs}}
            return next((ok, m) for i, ok, m in run4.score({"reference": ref}, PASSED, []) if i == "P4")
        self.assertIs(p4(0, 0, 0)[0], None)
        self.assertNotIn("trivially", p4(0, 0, 0)[1])
        self.assertIn("trivially", p4(0, 0, 9)[1])
        self.assertEqual([p4(0, 0, 9)[0], p4(1, 2, 9)[0], p4(2, 1, 9)[0]], [True, True, False])

    def test_a_diverged_nominal_tests_nothing(self):
        lost = dict(FAILED, **{"class": "diverged"})
        never = {"class": "not_simulated", "house_success": False}
        for score in (lambda n: run4.score({}, n, []), lambda n: run4.score_b([], n, never)):
            self.assertEqual([verdicts(score(n))["P1"] for n in (PASSED, FAILED, lost)], [True, False, None])
        self.assertEqual([run4.nominal_claim(n, "strictC") for n in (PASSED, FAILED, lost)], [True, False, None])

    def test_task_b(self):
        never = {"class": "not_simulated", "house_success": False}

        def shut(plan, p):
            return "success" if plan == "reference" or p < 0.015 else "open" if p > 0.03 else "ajar"
        as_expected = verdicts(run4.score_b(b_rows(shut), PASSED, never))
        self.assertEqual(as_expected, {"P1": True, "P2": False, "P3": True, "P4": True, "P5": True})
        nothing = run4.score_b([], PASSED, never)
        self.assertEqual(verdicts(nothing), {"P1": True, "P2": None, "P3": None, "P4": True, "P5": None})
        self.assertNotIn("not informative", " ".join(m for _, _, m in nothing))              # no reference run says so
        partly = verdicts(run4.score_b(b_rows(lambda plan, p: shut(plan, p) if p != 0.04 else None), PASSED, never))
        self.assertEqual((partly["P2"], partly["P3"], partly["P5"]), (False, None, None))

    def test_task_c(self):
        fast = tasks.C_WRONG[0]
        lost = [c_row("reference", 0.0, 0.0), c_row("reference", 0.03, 0.5, None, "diverged"),
                c_row(fast, 0.0, 0.0, None, "diverged")]
        summary = run4.summarize_c(lost)
        self.assertEqual(summary["reference"]["rule_spilled_ml_mean_by_r"]["r=0.0"], 0.0)
        self.assertIsNone(summary["reference"]["rule_spilled_ml_mean_by_r"]["r=0.03"])       # no run, no mean
        first = dict(c_row("reference", 0.0, 0.0), run="n", jug_l=0.2, amount_l=0.2, sim_s=1.0, state_sha256="0" * 64)
        first["checks"] = dict(first["checks"], D1_by_surface_m={})
        self.assertEqual(verdicts(run4.score_c(summary, first)), {"P1": False, "P2": None, "P3": None})
        rows = [c_row("reference", 0.0, 0.001), c_row("reference", 0.03, 0.002), c_row(fast, 0.0, 0.0, 9.0)]
        self.assertEqual(verdicts(run4.score_c(run4.summarize_c(rows), first)), {"P1": False, "P2": True, "P3": True})
        rows[0] = c_row("reference", 0.0, 0.003)
        self.assertIs(verdicts(run4.score_c(run4.summarize_c(rows), first))["P3"], False)


class SensitivityArm(unittest.TestCase):
    def test_the_sample_is_the_registered_one(self):
        """prereg_A_r2.json leaves the arm unchanged, so round 2 draws round 1's sample."""
        sample = tasks.prereg("A")["sensitivity_arm"]["sample"]
        seed_text = re.search(r"random\.Random\('([^']+)' \+ plan\)", sample).group(1)
        for plan in tasks.TASKS["A"]["plans"]:
            registered = random.Random(seed_text + plan).sample(sorted(trial.run_ids()), 100)
            self.assertEqual(run4.sensitivity_sample(plan), registered)

    def test_only_the_task_that_registered_the_arm_has_it(self):
        self.assertEqual([t for t in "ABC" if "sensitivity_arm" in tasks.prereg(t)], ["A"])
        for task in "BC":
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as err:
                run4.main(["sensitivity", task, "--out", "unused"])
            self.assertIn("invalid choice", err.getvalue())


if __name__ == "__main__":
    unittest.main()
