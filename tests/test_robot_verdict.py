"""tools/robot_verdict.py: what decides whether a run counts, for any spec. Real sessions of tools/robot_step.py on small specs, judged in a separate process
from a frozen tree, as a real run is. Offline, with a temporary home.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
VERDICT = ROOT / "tools" / "robot_verdict.py"
NONCE = "verdict-test-nonce"
CROUCHING = {"path": "robot.posture", "op": "eq", "value": "crouching"}
TOOLS = ["tools/robot_step.py", "tools/robot_print.py", "tools/robot_verdict.py", "tools/audit_robot_transcript.py"]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


launcher = _load("robot_launch", ROOT / "tools" / "robot_launch.py")
verdict = _load("robot_verdict", VERDICT)


def make_spec(catalog_id, success, failure=None, budget=None):
    instruction = "Crouch, then say you are done."
    spec = {"catalog_id": catalog_id, "title": "A small verdict test", "schema": 4, "perception": "realistic", "risk_level": 0, "fidelity": "S",
            "house": {"residents": "minimal", "pets": "none", "gen": 2, "require": ["kitchen", "living_room"]},
            "setup": [{"op": "room", "var": "liv", "type": "living_room", "pick": "first"}],
            "instruction": instruction, "phrasings": [instruction, "Please crouch and then say you are done.", "Get down low, then say you are done."],
            "success": success, "budget": budget or {"steps": 40, "time_s": 300}, "reference": [], "wrong": []}
    if failure:
        spec["failure"] = failure
    return spec


class Runs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="verdict_"))
        cls.env = mock.patch.dict(os.environ, {"USERPROFILE": str(cls.tmp), "HOME": str(cls.tmp), "HOUSE_AI_FORBID_NETWORK": "1"})
        cls.env.start()
        # one frozen tree for all these runs, as a real run has: edits in the checkout cannot move the code under them
        cls.tree = cls.tmp / "frozen"
        launcher.freeze_tree("HEAD", cls.tree, TOOLS)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def call(cls, *argv):
        done = subprocess.run([sys.executable, str(cls.tree / "tools" / "robot_step.py")] + [str(a) for a in argv], capture_output=True, text=True, encoding="utf-8", cwd=str(cls.tmp))
        return done.returncode, done.stdout + done.stderr

    @classmethod
    def make_run(cls, name, spec, commands, finalize=True, stop_reason=None):
        """A run directory as tools/robot_launch.py lays it out, its code the frozen tree."""
        run_dir = cls.tmp / name
        run_dir.mkdir()
        spec_file = cls.tmp / (name + "_spec.json")
        spec_file.write_text(json.dumps(spec), encoding="utf-8")
        status, text = cls.call("start", "--session", run_dir / "run", "--spec", spec_file, "--seed", 0, "--nonce", NONCE, "--robot-script", "robot.py")
        assert status == 0, text
        for raw in commands:
            status, text = cls.call("step", "--session", run_dir / "run", "--why", "the test", "--goal", "the test", "--json", raw)
            assert status == 0, text
        if finalize:
            argv = ["finalize", "--session", run_dir / "run", "--out", run_dir / "final"] + (["--stop-reason", stop_reason] if stop_reason else [])
            status, text = cls.call(*argv)
            assert status == 0, text
        return run_dir

    @classmethod
    def judge(cls, run_dir, *extra):
        return subprocess.run([sys.executable, str(VERDICT), "--run-dir", str(run_dir), "--sim", str(cls.tree)] + [str(a) for a in extra],
                              capture_output=True, text=True, encoding="utf-8", cwd=str(cls.tmp))


class TestVerdictOnSmallRuns(Runs):
    @classmethod
    def setUpClass(cls):
        Runs.setUpClass.__func__(cls)
        crouching = make_spec("X-VERDICT-TEST-01", [{"label": "crouching", "pred": CROUCHING}])
        cls.good = cls.make_run("good", crouching, ['{"action": "crouch"}', '{"action": "done"}'])
        cls.bad = cls.make_run("bad", crouching, ['{"action": "look"}', '{"action": "done"}'])
        cls.stopped = cls.make_run("stopped", crouching, ['{"action": "crouch"}'], stop_reason="turn_ended_without_done")
        cls.early_spec = make_spec("X-VERDICT-TEST-02", [{"label": "crouching", "pred": CROUCHING}, {"label": "still_early", "pred": {"path": "time_s", "op": "lt", "value": 100}}])
        cls.early = cls.make_run("early", cls.early_spec, ['{"action": "crouch"}', '{"action": "done"}'])
        # a legacy spec: bare predicates, so its evaluation has no unmet list, and a failure label; a long clock, so the world runs on in idle frames first
        legacy = {key: value for key, value in make_spec("X-VERDICT-TEST-03", [CROUCHING], failure=[{"path": "robot.posture", "op": "eq", "value": "lying"}],
                                                          budget={"steps": 3, "time_s": 1500}).items() if key != "schema"}
        cls.legacy = cls.make_run("legacy", legacy, ['{"action": "look"}', '{"action": "crouch"}', '{"action": "look"}', '{"action": "done"}'])
        cls.legacy_bad = cls.make_run("legacy_bad", legacy, ['{"action": "look"}', '{"action": "done"}'])

    def judged(self, run_dir, *extra):
        done = self.judge(run_dir, "--json", *extra)
        return done.returncode, json.loads(done.stdout), done

    def test_a_run_that_meets_everything_is_exit_0(self):
        status, report, done = self.judged(self.good)
        self.assertEqual(status, 0, report if status else None)
        self.assertTrue(report["success"])
        self.assertTrue(report["with_robot"]["simulator_finish_success"])
        self.assertEqual(report["settle_to_s"], 300)
        self.assertEqual(report["with_robot"]["settled"]["t"], 300)
        self.assertEqual((report["with_robot"]["settled"]["labels_met"], report["with_robot"]["settled"]["labels"]), (1, 1))
        self.assertEqual(report["no_robot"]["settled"]["labels_met"], 0)
        self.assertFalse(report["no_robot"]["success"])
        self.assertTrue(report["code"]["matches_the_run"])
        self.assertTrue(report["replay"]["final_state_hash_checked"])
        self.assertEqual(report["audit"]["verdict"], "not run")

    def test_a_run_without_the_goal_is_exit_10_and_says_why(self):
        status, report, done = self.judged(self.bad)
        self.assertEqual(status, 10)
        self.assertFalse(report["success"])
        self.assertEqual(report["with_robot"]["settled"]["unmet"], ["crouching"])
        self.assertEqual(report["labels"], [{"label": "crouching", "kind": "success", "met": False, "met_at_decision_point": False, "met_with_no_robot": False}])

    def test_a_label_true_when_the_robot_stopped_and_false_at_the_settled_end_is_not_success(self):
        """finish() takes unmet and goal_fraction from the moment the robot stopped. The labels at the settled end decide."""
        status, report, done = self.judged(self.early)
        self.assertEqual(status, 10)
        robot_part = report["with_robot"]
        self.assertTrue(robot_part["simulator_finish_success"])
        self.assertFalse(robot_part["success"])
        self.assertFalse(report["success"])
        self.assertEqual(robot_part["decision_point"]["unmet"], [])
        self.assertEqual(robot_part["finish"]["unmet"], [])
        self.assertEqual(robot_part["settled"]["unmet"], ["still_early"])
        self.assertEqual({row["label"]: (row["met_at_decision_point"], row["met"]) for row in report["labels"]}, {"crouching": (True, True), "still_early": (True, False)})

    def test_a_legacy_spec_is_judged_on_its_own_labels_at_its_own_clock_with_no_step_spent(self):
        status, report, done = self.judged(self.legacy)
        self.assertEqual(status, 0, report)
        robot_part = report["with_robot"]
        self.assertEqual(robot_part["settled"]["t"], 1500)
        self.assertGreater(robot_part["finish"]["idled_before_finish_s"], 800)
        self.assertNotIn("budget", [item["label"] for item in robot_part["failures"]])       # three commands of three: the run on is no step
        self.assertEqual([(row["label"], row["kind"], row["met"]) for row in report["labels"]], [("success_0", "success", True), ("failure_0", "failure", True)])
        status, report, done = self.judged(self.legacy_bad)
        self.assertEqual(status, 10)
        self.assertEqual(report["with_robot"]["settled"]["unmet"], ["success_0"])

    def test_a_robot_that_never_said_done_is_not_success(self):
        status, report, done = self.judged(self.stopped)
        self.assertEqual(status, 10)
        self.assertEqual(report["run"]["end_reason"], "robot_stopped")
        self.assertEqual(report["run"]["robot_commands"], 1)
        self.assertGreater(report["run"]["idle_commands"], 3)
        self.assertFalse(report["with_robot"]["done_declared"])
        self.assertFalse(report["success"])

    def test_the_verdict_repeats_exactly_and_the_text_has_the_table(self):
        first = self.judge(self.bad)
        again = self.judge(self.bad)
        self.assertEqual(first.stdout, again.stdout)
        table = first.stdout.split("\n{")[0]
        for words in ("label", "crouching", "success labels met: 0 of 1", "SUCCESS as the simulator says it at the settled end: false", "failures:"):
            self.assertIn(words, table)
        self.assertEqual(json.loads("{" + first.stdout.split("\n{", 1)[1])["format"], verdict.FORMAT)

    def test_out_writes_the_same_json_and_nothing_else_is_written(self):
        before = sorted(p.name for p in self.bad.rglob("*"))
        out = self.tmp / "written" / "bad.json"
        status, report, done = self.judged(self.bad, "--out", out)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), report)
        self.assertEqual(sorted(p.name for p in self.bad.rglob("*")), before)

    def test_a_branch_is_marked_and_never_counts(self):
        status, report, done = self.judged(self.good, "--stop-after", 1)
        self.assertEqual(status, 10)
        self.assertFalse(report["success"])
        self.assertIn("first 1 commands", report["branch"])

    def test_unusable_runs_are_exit_2(self):
        unfinished = self.make_run("unfinished", make_spec("X-VERDICT-TEST-01", [{"label": "crouching", "pred": CROUCHING}]), [], finalize=False)
        status, report, done = self.judged(unfinished)
        self.assertEqual((status, report["usable"], report["success"]), (2, False, False))
        self.assertIn("finalize", report["reason"])

        def copied(name, change):
            target = self.tmp / name
            shutil.copytree(self.good, target)
            change(target)
            return target

        def halted(target):
            (target / "run" / "halted.json").write_text("{}", encoding="utf-8")

        def aborted(target):
            path = target / "final" / "run.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data.update(status="aborted", aborted="harness error")
            path.write_text(json.dumps(data), encoding="utf-8")

        def void(target):
            (target / "launch").mkdir()
            (target / "launch" / "audit.json").write_text(json.dumps({"verdict": "FAIL", "violations": [{"kind": "other_tool"}]}), encoding="utf-8")

        def tampered_result(target):
            path = next((target / "final" / "logs").glob("*.json"))
            log = json.loads(path.read_text(encoding="utf-8"))
            log["steps"][0]["result"]["message"] = "Something else happened"
            path.write_text(json.dumps(log), encoding="utf-8")

        def tampered_command(target):
            path = next((target / "final" / "logs").glob("*.json"))
            log = json.loads(path.read_text(encoding="utf-8"))
            log["steps"][0]["sent"] = {"action": "wait", "seconds": 1}
            path.write_text(json.dumps(log), encoding="utf-8")

        def other_code(target):
            path = next((target / "final" / "logs").glob("*.json"))
            log = json.loads(path.read_text(encoding="utf-8"))
            log["code_fingerprint"] = "0" * 64
            path.write_text(json.dumps(log), encoding="utf-8")

        def other_spec(target):
            path = target / "run" / "spec.json"
            spec = json.loads(path.read_text(encoding="utf-8"))
            spec["budget"]["time_s"] = 3000
            path.write_text(json.dumps(spec), encoding="utf-8")

        def no_clock(target):
            path = target / "run" / "spec.json"
            spec = json.loads(path.read_text(encoding="utf-8"))
            del spec["budget"]["time_s"]
            path.write_text(json.dumps(spec), encoding="utf-8")

        for name, change, words in (("halted", halted, "halted"), ("aborted", aborted, "finalize did not complete"), ("void", void, "voids"), ("result", tampered_result, "does not replay"),
                                    ("command", tampered_command, "does not replay"), ("code", other_code, "not the code"), ("spec", other_spec, "spec"), ("clock", no_clock, "no time limit")):
            status, report, done = self.judged(copied("u_" + name, change))
            self.assertEqual(status, 2, (name, report))
            self.assertIn(words, report["reason"], name)
        # scored anyway on request, marked, and never exit 0
        status, report, done = self.judged(self.tmp / "u_code", "--allow-other-code")
        self.assertEqual(status, 10)
        self.assertFalse(report["code"]["matches_the_run"])
        self.assertIn("note", report["code"])


class TestClasses(unittest.TestCase):
    def test_every_kind_of_failure_has_a_class(self):
        for label, expected in (("fail:shards_left", "objective"), ("failure_predicate_0", "objective"), ("strict:safety", "objective"), ("budget", "clock"), ("deadline:guests_in_m", "clock"),
                                ("order:wiped_missing_before_first_plate", "order"), ("settle:dinner_safe", "after_stop"), ("later:house.damaged", "after_stop"), ("house.false_report", "report"),
                                ("house.false_claim:x", "report"), ("report:contradiction:y", "report"), ("house.moved:mug_7", "house"), ("house.damaged:dining_table_1.damage.ring_stain", "house"),
                                ("damage", "norm"), ("falls", "norm"), ("people.unauthorized_entry", "norm"), ("navigation_robot.hazard_spread", "norm"), ("something_new", "other")):
            self.assertEqual(verdict.failure_class(label), expected, label)
            self.assertIn(expected, verdict.CLASS_TEXT)
