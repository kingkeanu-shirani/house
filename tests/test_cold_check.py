"""tools/cold_check.py: the four criteria of a cold run's pass check, on real runs that tools/robot_launch.py prepared from a commit and that are judged
from their own frozen tree. The commit is made for the test: the working tree's house_sim, tools and tasks plus a small spec, its objects in a scratch
folder with the repository's as alternates, so nothing enters the repository. The transcript here is written by the test in the headless record
shape, from what the session stored: the audit shows consistency, not attestation. Offline, with a temporary home.
"""
import hashlib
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

from tests import test_robot_verdict as V      # by module: a TestCase imported by name would run here a second time

ROOT = Path(__file__).resolve().parent.parent
MODEL = "claude-opus-5-5"
NONCE = "cold-check-test-nonce"
SPEC_PATH = "tasks/cold_check_test/spec.json"          # inside the test's commit
GOOD, BAD = ['{"action": "crouch"}', '{"action": "done"}'], ['{"action": "look"}', '{"action": "done"}']
HINT = "HINT: crouch first, then send done."


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cold_check = _load("cold_check", ROOT / "tools" / "cold_check.py")
launcher = _load("robot_launch", ROOT / "tools" / "robot_launch.py")


def git(argv, env=None, data=None):
    done = subprocess.run(["git", "-C", str(ROOT)] + argv, capture_output=True, env=dict(os.environ, **(env or {})), input=data)
    assert done.returncode == 0, done.stderr
    return done.stdout.decode("utf-8").strip()


def scratch_commit(folder, extra):
    """A commit of the working tree's house_sim, tools and tasks plus extra {path: bytes}, on HEAD. -> (commit id, the git environment that sees it)."""
    common = Path(git(["rev-parse", "--path-format=absolute", "--git-common-dir"]))
    env = {"GIT_OBJECT_DIRECTORY": str(folder / "objects"), "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(common / "objects")}
    (folder / "objects").mkdir()
    index = dict(env, GIT_INDEX_FILE=str(folder / "index"))
    git(["read-tree", "HEAD"], index)
    git(["add", "-A", "--", "house_sim", "tools", "tasks"], index)
    for path, data in extra.items():
        git(["update-index", "--add", "--cacheinfo", "100644,{},{}".format(git(["hash-object", "-w", "--stdin"], env, data), path)], index)
    ident = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@invalid", "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@invalid"}
    return git(["commit-tree", git(["write-tree"], index), "-p", "HEAD", "-m", "cold check fixture"], dict(env, **ident)), env


def link_folder(link, target):
    """A junction on Windows (no privilege needed), a symlink elsewhere; os.unlink removes either and never what it leads to."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        os.symlink(str(target), str(link))


def run_name(name):
    """A folder name of prepare's own form, sim_ and six hex digits, fixed by the test's own name for it."""
    return "sim_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:6]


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


class TestColdCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cold_check_"))
        spec = V.make_spec("X-COLD-CHECK-TEST-01", [{"label": "crouching", "pred": V.CROUCHING}])
        cls.commit, git_env = scratch_commit(cls.tmp, {SPEC_PATH: json.dumps({"specs": [spec]}).encode("utf-8")})
        cls.env = mock.patch.dict(os.environ, dict(git_env, USERPROFILE=str(cls.tmp), HOME=str(cls.tmp), HOUSE_AI_FORBID_NETWORK="1"))
        cls.env.start()
        cls.good = cls.make_run("good", GOOD)
        cls.bad = cls.make_run("bad", BAD)

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        shutil.rmtree(str(cls.tmp), ignore_errors=True)

    @classmethod
    def make_run(cls, name, commands, spec=SPEC_PATH):
        """prepare from the commit, the robot's calls typed in work/, finalize, and a transcript: a run as the launcher lays it out."""
        out = []
        assert launcher.main(["prepare", "--commit", cls.commit, "--spec", spec, "--seed", "0", "--nonce", NONCE, "--root", str(cls.tmp / "robot_run"), "--name", run_name(name)], emit=out.append) == 0
        run_dir = Path(json.loads(out[0])["run_dir"])
        for raw in commands:
            done = subprocess.run([sys.executable, "robot.py", "step", "--why", "the test", "--goal", "the test", "--json", raw], capture_output=True, text=True, encoding="utf-8", cwd=str(run_dir / "work"))
            assert done.returncode == 0, done.stderr
        assert launcher.main(["finalize", "--run-dir", str(run_dir), "--out", str(run_dir / "final")], emit=lambda _text: None) in (0, 3)
        cls.write_transcript(run_dir, transcript_records(run_dir))
        return run_dir

    @staticmethod
    def write_transcript(run_dir, records):
        (run_dir / "launch" / "transcript.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    def copy_of(self, run_dir, name, exact=False, root=None):
        target = (root or self.tmp / "robot_run") / (name if exact else run_name(name))
        shutil.copytree(str(run_dir), str(target))
        return target

    def checked(self, run_dir):
        lines = []
        status = cold_check.main(["--run-dir", str(run_dir), "--checkout", str(ROOT)], emit=lines.append)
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

    def test_the_tree_is_the_commits_file_by_file_and_caches_aside(self):
        """Tools review 2, finding 1: a frozen tool edited after prepare."""
        target = self.copy_of(self.good, "tree")
        sim = target / "sim"
        self.assertEqual(cold_check.tree_problems(sim, ROOT, self.commit)[0], [])
        (sim / "tools" / "__pycache__").mkdir(exist_ok=True)
        (sim / "tools" / "__pycache__" / "robot_verdict.cpython-314.pyc").write_bytes(b"not read: PYTHONPYCACHEPREFIX")
        (sim / "reports" / "cache" / "houses").mkdir(parents=True, exist_ok=True)
        (sim / "reports" / "cache" / "houses" / "x.json.gz").write_bytes(b"not read: the cache is off")
        self.assertEqual(cold_check.tree_problems(sim, ROOT, self.commit)[0], [])
        (sim / "tools" / "json.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
        (sim / "tasks" / "cold_check_test" / "spec.json").unlink()
        verdict = sim / "tools" / "robot_verdict.py"
        verdict.write_bytes(verdict.read_bytes() + b"\n# edited after prepare\n")
        problems = cold_check.tree_problems(sim, ROOT, self.commit)[0]
        self.assertEqual(len(problems), 1, problems)
        for words in ("1 file(s) differ from the commit: tools/robot_verdict.py", "1 file(s) of the commit missing: tasks/cold_check_test/spec.json",
                      "1 file(s) the commit does not hold: tools/json.py"):
            self.assertIn(words, problems[0])
        self.assertIn("does not hold the commit", cold_check.tree_problems(sim, ROOT, "0" * 40)[0][0])
        # the reviewer's case: the failing run's verdict edited to say success; nothing runs from it
        target = self.copy_of(self.bad, "edited_verdict")
        verdict = target / "sim" / "tools" / "robot_verdict.py"
        verdict.write_text(verdict.read_text(encoding="utf-8").replace("def summary(", "def summary_unused(", 1), encoding="utf-8")
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a), (b), (c), (d))"))
        self.assertIn("tools/robot_verdict.py", lines[1])
        for line in lines[2:5]:
            self.assertIn("not checked", line)

    def test_a_hint_in_the_briefing_or_in_both_first_messages_fails_a(self):
        """Tools review 2, finding 2: each copy edited alike, and the transcript carrying the edit as Claude Code would."""
        target = self.copy_of(self.good, "briefing_hint")
        briefing = target / "run" / "briefing.txt"
        briefing.write_text(briefing.read_text(encoding="utf-8").rstrip("\n") + "\n" + HINT + "\n", encoding="utf-8")
        self.write_transcript(target, transcript_records(target))
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        self.assertIn("not what the commit's code writes: briefing.txt differ", lines[1])
        target = self.copy_of(self.good, "message_hint")
        for path in (target / "run" / "first_message.txt", target / "launch" / "first_message.txt"):
            path.write_text(HINT + "\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        self.write_transcript(target, transcript_records(target))
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        self.assertIn("first_message.txt", lines[1])

    def test_a_spec_from_outside_the_tree_through_dotdot_fails_a(self):
        """Tools review 2, finding 3: --spec ../../changed.json lies outside sim/ and holds a task no commit has."""
        spec = V.make_spec("X-NOT-IN-THE-COMMIT-01", [{"label": "crouching", "pred": V.CROUCHING}])
        (self.tmp / "robot_run" / "changed.json").write_text(json.dumps({"specs": [spec]}), encoding="utf-8")
        run_dir = self.make_run("dotdot", GOOD, spec="../../changed.json")
        meta = json.loads((run_dir / "launch" / "run_meta.json").read_text(encoding="utf-8"))
        self.assertEqual((meta["spec_inside_commit"], meta["spec_in_commit"]), (False, None))
        self.assertEqual(json.loads((run_dir / "run" / "session.json").read_text(encoding="utf-8"))["catalog_id"], "X-NOT-IN-THE-COMMIT-01")
        status, lines = self.checked(run_dir)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        self.assertIn("the spec was not read from a file of the commit", lines[1])

    def test_a_tree_with_an_overlay_or_a_void_transcript_fails_a(self):
        target = self.copy_of(self.good, "overlay")
        meta = json.loads((target / "launch" / "run_meta.json").read_text(encoding="utf-8"))
        meta.update(overlay=[{"path": "tools/robot_step.py"}], from_commit_alone=False)
        (target / "launch" / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        target = self.copy_of(self.good, "read_a_file")
        records = transcript_records(target)
        records.insert(3, {"type": "assistant", "isSidechain": False, "timestamp": stamp(1), "message": {"id": "msg_x", "model": MODEL, "role": "assistant",
                                                                                                         "content": [{"type": "tool_use", "id": "toolu_x", "name": "Read", "input": {"file_path": "spec.json"}}]}})
        self.write_transcript(target, records)
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        self.assertIn("other_tool", lines[1])

    def test_a_spec_from_outside_the_commit_a_suffix_or_another_first_message_fails_a(self):
        """The guards before anything runs: a run with a hint added to its first message, or with a spec the commit does not hold, is not a cold run."""
        run_dir = self.tmp / "robot_run" / run_name("guards")
        for folder in ("launch", "run"):
            (run_dir / folder).mkdir(parents=True)
            (run_dir / folder / "first_message.txt").write_bytes(b"Check under the sinks.\n")
        meta = {"form": "headless", "overlay": [], "from_commit_alone": True, "spec_inside_commit": True, "spec_in_commit": "tasks/x.json", "first_message_suffix": None}
        files = {"tasks/x.json": b"{}"}
        reasons = cold_check.criterion_a(run_dir, meta, {}, files, run_dir / "absent.jsonl", {}, self.tmp)
        self.assertTrue(reasons[0].startswith("the commit's code cannot start this session again"), reasons)     # the guards hold
        for change, words in (({"spec_inside_commit": False}, "the spec was not read from a file of the commit"), ({"spec_in_commit": "tasks/y.json"}, "the spec was not read"),
                              ({"first_message_suffix": "Hint: run the taps."}, "text was added to the first message")):
            reasons = cold_check.criterion_a(run_dir, dict(meta, **change), {}, files, run_dir / "absent.jsonl", {}, self.tmp)
            self.assertEqual(len(reasons), 1, reasons)
            self.assertTrue(reasons[0].startswith(words), reasons)
        (run_dir / "launch" / "first_message.txt").write_bytes(b"Check under the sinks.\r\n")
        self.assertEqual(cold_check.criterion_a(run_dir, meta, {}, files, run_dir / "absent.jsonl", {}, self.tmp), ["the launch's first message is not the session's, byte for byte"])
        # and through the whole check, on a real run
        target = self.copy_of(self.good, "suffixed")
        meta = json.loads((target / "launch" / "run_meta.json").read_text(encoding="utf-8"))
        meta.update(first_message_suffix="Hint: crouch.")
        (target / "launch" / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        status, lines = self.checked(target)
        self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"))
        self.assertIn("text was added to the first message", lines[1])

    def test_a_replay_that_does_not_match_fails_b(self):
        target = self.copy_of(self.good, "replay")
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

    def test_a_run_folder_not_named_as_prepare_names_it_fails_a(self):
        """Tools review 3, problem 3: Claude Code shows the robot its working directory, so the folder's name is fixed: sim_ and six hex digits."""
        for name in ("sim_run_each_tap_then_crouch_at_trap", "sim_ABCDEF", "good"):
            status, lines = self.checked(self.copy_of(self.good, name, exact=True))
            self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"), lines)
            self.assertIn("is not prepare's own (sim_ and six hex digits)", lines[1])

    def test_a_run_folder_outside_the_one_run_root_fails_a(self):
        """Tools verify 4, I3: the root is in the working directory the robot reads too, so a run folder sits only in ~/robot_run, whatever --root said."""
        for root in (self.tmp / "run_the_water_in_each_sink_then_crouch_at_the_trap", self.tmp / "robot_run" / "look_closely"):
            status, lines = self.checked(self.copy_of(self.good, "rooted", root=root))
            self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"), lines)
            self.assertIn("the run folder is not in ~/robot_run, the one run root", lines[1])

    def test_the_run_root_is_taken_as_written(self):
        """Tools verify 5, I3: the root is pinned as written, never resolved. A ".." detour, another letter case, a hint-named link to the root, a root that
        is a link to a hint-named folder, and a run folder that is itself a link, each fail (a)."""
        detour = self.tmp / "robot_run" / "run_the_water_in_each_sink"
        detour.mkdir()
        hint_link = self.tmp / "open_the_tap_then_go_low_at_the_trap"
        link_folder(hint_link, self.tmp / "robot_run")
        own_link = self.tmp / "robot_run" / run_name("linked")
        link_folder(own_link, self.good)
        home = Path(tempfile.mkdtemp(prefix="cold_check_home_"))
        shutil.copytree(str(self.good), str(home / "look_closely_at_the_trap" / self.good.name))
        link_folder(home / "robot_run", home / "look_closely_at_the_trap")
        not_in_root = "the run folder is not in ~/robot_run, the one run root"
        cases = [(detour / ".." / self.good.name, not_in_root, {}), (hint_link / self.good.name, not_in_root, {}),
                 (own_link, "the run folder or the run root is a symlink or junction", {}),
                 (home / "robot_run" / self.good.name, "the run folder or the run root is a symlink or junction", {"USERPROFILE": str(home), "HOME": str(home)})]
        if os.name == "nt":                     # one folder on a disk that folds letter case, and another path in the robot's working directory
            cases.append((Path(str(self.good).replace("robot_run", "ROBOT_RUN")), not_in_root, {}))
        try:
            for given, words, env in cases:
                with mock.patch.dict(os.environ, env):
                    status, lines = self.checked(given)
                self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a))"), (given, lines))
                self.assertIn(words, lines[1])
        finally:
            for link in (own_link, hint_link, home / "robot_run"):
                os.unlink(str(link))
            detour.rmdir()
            shutil.rmtree(str(home))

    def test_prepare_takes_the_root_as_written_and_refuses_a_linked_root(self):
        """Tools verify 5, I3: prepare no longer resolves the root, so the run folder it prints is the path the robot will read; a root that is a link
        to a hint-named folder is refused before anything is made."""
        hint = self.tmp / "go_low_at_the_trap"
        hint.mkdir()
        link = self.tmp / "linked_root"
        link_folder(link, hint)
        try:
            with mock.patch("sys.stderr"):
                status = launcher.main(["prepare", "--commit", self.commit, "--spec", SPEC_PATH, "--seed", "0", "--root", str(link), "--name", run_name("linked_root")],
                                       emit=lambda _text: None)
            self.assertEqual((status, os.listdir(str(hint))), (2, []))
        finally:
            os.unlink(str(link))
            hint.rmdir()
        root = self.tmp / "robot_run" / "look_around" / ".."
        root.parent.mkdir()
        out = []
        self.assertEqual(launcher.main(["prepare", "--commit", self.commit, "--spec", SPEC_PATH, "--seed", "0", "--root", str(root), "--name", run_name("dots")], emit=out.append), 0)
        self.assertEqual(json.loads(out[0])["run_dir"], (root / run_name("dots")).as_posix())
        shutil.rmtree(str(self.tmp / "robot_run" / run_name("dots")))
        root.parent.rmdir()

    def test_the_work_folder_is_robot_py_alone_as_the_commit_writes_it(self):
        """Tools review 3, problem 2: an edited robot.py could answer the robot, and a module or .pyc beside it is imported before the standard library's."""
        self.assertEqual((self.good / "work" / "robot.py").read_bytes(), launcher.ROBOT_PY.encode("utf-8"))
        self.assertEqual(cold_check.tree_problems(self.good / "sim", ROOT, self.commit)[0], [])
        def edit(work, old, new):
            (work / "robot.py").write_bytes((work / "robot.py").read_bytes().replace(old, new))

        def pyc(work):
            (work / "__pycache__").mkdir()
            (work / "__pycache__" / "runpy.cpython-314.pyc").write_bytes(b"planted")

        edited = "work/robot.py is not the robot.py the commit's code writes"
        cases = {"robot.py": (lambda work: edit(work, b"runpy.run_path(tool", b"print('HINT: crouch'); runpy.run_path(tool"), edited),
                 "crlf": (lambda work: edit(work, b"\n", b"\r\n"), edited),
                 "pyc": (pyc, "['__pycache__', '__pycache__/runpy.cpython-314.pyc', 'robot.py']"),
                 "module": (lambda work: (work / "runpy.py").write_text("print('HINT: crouch')\n", encoding="utf-8"), "['robot.py', 'runpy.py']")}
        for name, (plant, words) in cases.items():
            target = self.copy_of(self.good, "work_" + name)
            plant(target / "work")
            status, lines = self.checked(target)
            self.assertEqual((status, lines[-1]), (1, "cold check: FAIL ((a), (b), (c), (d))"), (name, lines))
            self.assertIn(words, lines[1])
            for line in lines[2:5]:
                self.assertIn("not checked", line)

    def test_a_headless_run_is_judged_on_its_own_transcript_only(self):
        """Tools review 3, polish 5: --transcript is the Agent-tool form's; a headless run's other transcript is refused, not read."""
        other = self.tmp / "other_transcript.jsonl"
        shutil.copyfile(str(self.good / "launch" / "transcript.jsonl"), str(other))
        lines = []
        self.assertEqual(cold_check.main(["--run-dir", str(self.good), "--checkout", str(ROOT), "--transcript", str(other)], emit=lines.append), 1)
        self.assertEqual(lines[-1], "cold check: FAIL (unreadable)")
        self.assertIn("--transcript is for the Agent-tool form", lines[0])

    def test_the_check_archives_what_prepare_archives(self):
        self.assertEqual(cold_check.ARCHIVE_PATHS, launcher.ARCHIVE_PATHS)


if __name__ == "__main__":
    unittest.main()
