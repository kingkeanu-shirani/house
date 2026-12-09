"""tools/cold_check.py: the four criteria of a cold run's pass check, on real sessions of tools/robot_step.py judged from a run's own frozen tree. The
transcript here is written by the test in the headless record shape, from what the session stored: the audit shows consistency, not attestation. Offline,
with a temporary home.
"""
import importlib.util
import json
import shutil
import sys
from pathlib import Path

from tests import test_robot_verdict as V      # by module: a TestCase imported by name would run here a second time

ROOT = Path(__file__).resolve().parent.parent
MODEL = "claude-opus-5-5"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cold_check = _load("cold_check", ROOT / "tools" / "cold_check.py")


def stamp(seconds):
    return "2026-12-08T10:{:02d}:{:02d}.000Z".format(seconds // 60, seconds % 60)


def transcript_records(run_dir):
    """The records a headless child that typed exactly the stored calls would have written."""
    folder = run_dir / "run"
    briefing = (folder / "briefing.txt").read_text(encoding="utf-8").rstrip("\n")
    message = (folder / "first_message.txt").read_text(encoding="utf-8").rstrip("\n")
    steps = [json.loads(line) for line in (folder / "steps.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    out = [{"type": "user", "isSidechain": False, "timestamp": stamp(1), "message": {"role": "user", "content": message}},
           {"type": "attachment", "isSidechain": False, "timestamp": stamp(1), "attachment": {"type": "prompt_snapshot", "systemPrompt": [briefing]}},
           {"type": "api-request-shape", "timestamp": stamp(1), "shape": {"system": [{"type": "text", "text": "You are a Claude agent, built on Anthropic's Claude Agent SDK."}, {"type": "text", "text": briefing}]}}]
    clock = 2
    for index, step in enumerate(steps):
        call_id = "toolu_{}".format(index)
        plan = ' --plan "{}"'.format(step["plan"]) if step.get("plan") else ""
        command = 'python robot.py step --why "{}" --goal "{}"{} --json \'{}\''.format(step["why"], step["goal"], plan, step["json"])
        out.append({"type": "assistant", "isSidechain": False, "timestamp": stamp(clock), "requestId": "r" + call_id,
                    "message": {"id": "msg_" + call_id, "model": MODEL, "role": "assistant", "content": [{"type": "tool_use", "id": call_id, "name": "Bash", "input": {"command": command}}]}})
        shown = (step.get("pages") or [step["output"]])[0]
        out.append({"type": "user", "isSidechain": False, "timestamp": stamp(clock + 1), "message": {"role": "user", "content": [{"tool_use_id": call_id, "type": "tool_result", "content": shown}]}})
        clock += 2
    return out


class TestColdCheck(V.Runs):
    @classmethod
    def setUpClass(cls):
        V.Runs.setUpClass.__func__(cls)
        spec = V.make_spec("X-COLD-CHECK-TEST-01", [{"label": "crouching", "pred": V.CROUCHING}])
        cls.good = cls.laid_out(cls.make_run("good", spec, ['{"action": "crouch"}', '{"action": "done"}']))
        cls.bad = cls.laid_out(cls.make_run("bad", spec, ['{"action": "look"}', '{"action": "done"}']))

    @classmethod
    def laid_out(cls, run_dir):
        """The rest of what tools/robot_launch.py lays out: the run's own tree, its launch files and a transcript."""
        shutil.copytree(str(cls.tree), str(run_dir / "sim"))
        (run_dir / "launch").mkdir()
        (run_dir / "launch" / "first_message.txt").write_bytes((run_dir / "run" / "first_message.txt").read_bytes())
        (run_dir / "launch" / "run_meta.json").write_text(json.dumps({"form": "headless", "commit": "0" * 40, "overlay": [], "from_commit_alone": True, "model": MODEL}), encoding="utf-8")
        cls.write_transcript(run_dir, transcript_records(run_dir))
        return run_dir

    @staticmethod
    def write_transcript(run_dir, records):
        (run_dir / "launch" / "transcript.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    def checked(self, run_dir):
        lines = []
        status = cold_check.main(["--run-dir", str(run_dir)], emit=lines.append)
        for line in lines:
            for words in ("true success", "human level"):
                self.assertNotIn(words, line.lower())
        return status, lines

    def test_a_run_that_meets_all_four_passes(self):
        status, lines = self.checked(self.good)
        self.assertEqual(status, 0, lines)
        self.assertEqual(lines[-1], "cold check: PASS")
        self.assertEqual([line.split(":")[1].strip() for line in lines[1:5]], ["yes"] * 4, lines)

    def test_a_run_without_the_goal_fails_on_the_verdict_alone(self):
        status, lines = self.checked(self.bad)
        self.assertEqual(status, 1)
        self.assertEqual(lines[-1], "cold check: FAIL ((c))")
        self.assertIn("success labels false at the settled end: ['crouching']", lines[3])

    def test_a_tree_with_an_overlay_or_a_void_transcript_fails_a(self):
        target = self.tmp / "overlay"
        shutil.copytree(str(self.good), str(target))
        meta = json.loads((target / "launch" / "run_meta.json").read_text(encoding="utf-8"))
        meta.update(overlay=[{"path": "tools/robot_step.py"}], from_commit_alone=False)
        (target / "launch" / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        target = self.tmp / "read_a_file"
        shutil.copytree(str(self.good), str(target))
        records = transcript_records(target)
        records.insert(3, {"type": "assistant", "isSidechain": False, "timestamp": stamp(1), "message": {"id": "msg_x", "model": MODEL, "role": "assistant",
                                                                                                         "content": [{"type": "tool_use", "id": "toolu_x", "name": "Read", "input": {"file_path": "spec.json"}}]}})
        self.write_transcript(target, records)
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        self.assertIn("other_tool", lines[1])

    def test_a_replay_that_does_not_match_fails_b(self):
        target = self.tmp / "replay"
        shutil.copytree(str(self.good), str(target))
        log = json.loads(next((target / "final" / "logs").glob("*.json")).read_text(encoding="utf-8"))
        replay = target / "final" / log["replay"]
        data = json.loads(replay.read_text(encoding="utf-8"))
        data["final_hash"] = "0" * 64
        replay.write_text(json.dumps(data), encoding="utf-8")
        status, lines = self.checked(target)
        self.assertEqual(status, 1)
        self.assertIn("(b)", lines[-1])
        self.assertIn("HouseEnv.replay", lines[2])

    def test_the_criteria_read_the_verdict_as_written(self):
        report = {"usable": True, "success": True, "settle_to_s": 300, "code": {"matches_the_run": True, "loaded_from_the_runs_tree": True}, "replay": {"final_state_hash_checked": True},
                  "labels": [{"label": "spilt", "kind": "failure", "met": False}],
                  "with_robot": {"simulator_finish_success": True, "done_declared": True, "settled": {"t": 300, "unmet": []},
                                 "failures": [{"label": "fail:spilt", "class": "objective", "harm": False}, {"label": "flood", "class": "norm", "harm": True}, {"label": "house.moved:x", "class": "house", "harm": False}]}}
        spec = {"budget": {"time_s": 300}}
        self.assertEqual(cold_check.criterion_c(spec, report, 0), [])
        self.assertEqual(cold_check.criterion_d(report), ["the failure label spilt fires", "fail:spilt (objective)", "flood (norm, harm)"])
        self.assertEqual(cold_check.criterion_c({"budget": {"time_s": 400}}, report, 0), ["the world was not run on to the spec's time limit (400 s): settled at 300"])
        report["with_robot"]["done_declared"] = False
        self.assertEqual(cold_check.criterion_c(spec, report, 10), ["the robot did not send done"])
        self.assertEqual(cold_check.criterion_d({"usable": False}), ["no usable verdict"])
