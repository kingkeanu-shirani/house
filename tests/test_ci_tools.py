"""The CI tools: tools/green_tests.py (the unit-suite runner and its `_unittest` worker), tools/wallclock.py (the
wall-clock bound marks and registry), tools/run_check.py (CI's spec sample and the dated allowlist
tests/data/known_failing.json), tools/golden.py's allowlist policy, tools/fuzz.py's coverage, tools/py39_lint.py and
tools/gen1_digests.py, the CI workflow that runs them and tools/run_ci_local.py, which runs its steps locally.

* the worker reports every test's outcome like `python -m unittest`; correctness runs relax the wall-clock bounds (their
  bodies run, their timing cannot fail) and the perf job asserts them alone, best of 3, with CI's headroom only there;
* a failing test disguised as a bound, a bound that skips its body, an unregistered perf mark, a perf switch read
  outside its guard and a skip the environment does not explain fail the correctness run; the workers never read a
  bytecode file of the tree;
* the allowlist counts only as committed, its entries are validated and dated, and it excuses only the seeds it names;
* run_check.py records the verdicts itself in a hash-chained log, on legacy and schema-4 specs; on CI's forced seed a
  schema-4 spec is judged on G1 and G2, the bar legacy specs meet there, at the quick level (the same verdicts as at
  standard); its shards partition the spec list exactly, and CI's sharded spec sample checks every spec once per
  configuration, behind one aggregate check that passes only when every shard did;
* the golden never pins a failing reference the allowlist does not excuse; the fuzzer reports per-action coverage.
Everything runs on temporary folders; nothing of the project is written.
"""
import collections
import contextlib
import copy
import glob
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


green = _load("green_tests_under_test", "tools/green_tests.py")
run_check = _load("run_check_under_test", "tools/run_check.py")
wallclock = green.wallclock()
GREEN = str(ROOT / "tools" / "green_tests.py")
REGISTRY_DATA = json.loads((ROOT / wallclock.REGISTRY).read_text(encoding="utf-8"))


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def committed(known):
    """A stand-in for run_check.committed_json: the allowlist with the entries `known`, as committed."""
    def fake(root, rel):
        if rel == run_check.KNOWN_FAILING:
            return {"format": run_check.KNOWN_FAILING_FORMAT, "entries": known}, "committed at HEAD (test)"
        return None, "no file"
    return fake


BOUNDS_FILE = (
    "import os\nimport time\nimport unittest\nfrom pathlib import Path\n\n"
    "COUNTER = Path(__file__).with_name('attempts.txt')\n\n\n"
    "class T(unittest.TestCase):\n"
    "    def test_flaky_bound(self):\n"
    "        if os.environ.get('HOUSE_SIM_PERF_TESTS', '1') == '0':\n"
    "            self.skipTest('wall-clock bound off (HOUSE_SIM_PERF_TESTS=0)')\n"
    "        n = int(COUNTER.read_text()) if COUNTER.exists() else 0\n"
    "        COUNTER.write_text(str(n + 1))\n"
    "        start = time.perf_counter()\n"
    "        time.sleep(0.3 if n == 0 else 0.0)        # over budget the first time only: a busy moment\n"
    "        self.assertEqual(sum(range(10)), 45)     # its functional assertion\n"
    "        self.assertLess(time.perf_counter() - start, 0.2, 'over budget')\n\n"
    "    def test_slow_bound(self):\n"
    "        if os.environ.get('HOUSE_SIM_PERF_TESTS', '1') == '0':\n"
    "            self.skipTest('wall-clock bound off (HOUSE_SIM_PERF_TESTS=0)')\n"
    "        start = time.perf_counter()\n"
    "        time.sleep(0.25)\n"
    "        self.assertLess(time.perf_counter() - start, 0.2, 'always over budget')\n\n"
    "    def test_plain(self):\n"
    "        pass\n")
HEADROOM_FILE = (
    "import os\nimport sys\nimport time\nimport unittest\n"
    "from time import perf_counter as bound_clock\n\n"     # bound at import: the worker slows the clocks before that
    "sys.path.insert(0, {root!r})\n"
    "from tools.wallclock import wall_clock_bound\n\n\n"
    "class T(unittest.TestCase):\n"
    "    def test_plain(self):\n"
    "        if os.environ.get('HOUSE_SIM_PERF_TESTS', '1') == '0':\n"
    "            self.skipTest('wall-clock bound off (HOUSE_SIM_PERF_TESTS=0)')\n"
    "        start = time.perf_counter()\n"
    "        time.sleep(0.25)\n"
    "        self.assertLess(time.perf_counter() - start, 0.2, 'plain bound')\n\n"
    "    def test_helper(self):\n"
    "        start = bound_clock()\n"
    "        time.sleep(0.25)\n"
    "        wall_clock_bound(self, bound_clock() - start, 0.2, 'helper bound')\n\n"
    "    def test_not_inherited(self):\n"
    "        self.assertNotIn('HOUSE_SIM_PERF_HEADROOM', os.environ)\n")
DISGUISED_FILE = (
    "import os\nimport unittest\n\n\n"
    "class DisguisedTests(unittest.TestCase):\n"
    "    def test_a_correctness_check_that_fails(self):\n"
    "        if os.environ.get('HOUSE_SIM_PERF_TESTS', '1') == '0':\n"
    "            self.skipTest('wall-clock bound off (HOUSE_SIM_PERF_TESTS=0)')\n"
    "        self.assertEqual(1 + 1, 3)\n\n"
    "    def test_one_that_never_runs_its_body(self):\n"
    "        if os.environ.get('HOUSE_SIM_PERF_TESTS', '1') != '1':\n"
    "            self.skipTest('wall-clock bound off (HOUSE_SIM_PERF_TESTS is not 1)')\n"
    "        self.assertEqual(1 + 1, 3)\n")


def ci_jobs():
    """(ci.yml's text, {job name: that job's own lines, comments left out})."""
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    parts = re.split(r"^  (\w+):\n", re.sub(r"^ *#.*\n", "", text.split("\njobs:\n", 1)[1], flags=re.M), flags=re.M)
    return text, dict(zip(parts[1::2], parts[2::2]))


def ci_env(block):
    """{name: value} of a ci.yml `env:` block's lines (`NAME: "value"` or `NAME: value`)."""
    return dict(re.findall(r'^ *(\w+): "?([^"\n]*)"?$', block, flags=re.M))


def ci_checks(job):
    """[(command, env)] of a ci.yml job's `python tools/...` steps: the command as the shell gets it (a folded
    `run: >` block joined by spaces) and the env it runs with (the job's, then the step's)."""
    job_env = re.search(r"^    env:\n((?: {6}.*\n)+)", job, flags=re.M)
    out = []
    for step in re.split(r"^      - ", job, flags=re.M)[1:]:
        run = re.search(r"^ {8}run: (?:>\n((?: {10}.*\n)+)|(.*))", step, flags=re.M)
        command = (" ".join(line.strip() for line in run.group(1).splitlines()) if run.group(1) else
                   run.group(2).strip()) if run else ""
        if command.startswith("python tools/"):
            step_env = re.search(r"^ {8}env:\n((?: {10}.*\n)+)", step, flags=re.M)
            out.append((command, dict(ci_env(job_env.group(1) if job_env else ""),
                                      **ci_env(step_env.group(1) if step_env else ""))))
    return out


class AllowlistTests(unittest.TestCase):
    """The dated allowlist tests/data/known_failing.json, read by tools/run_check.py as committed."""

    @unittest.skipUnless(shutil.which("git"), "git is not available")
    def test_only_the_committed_version_counts(self):
        repo = Path(tempfile.mkdtemp(prefix="allow_git_"))
        self.addCleanup(shutil.rmtree, str(repo), True)

        def git(*args):
            return subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True)
        git("init", "-q")
        git("config", "user.email", "test@example.invalid")
        git("config", "user.name", "allowlist test")
        git("config", "commit.gpgsign", "false")
        path = repo / run_check.KNOWN_FAILING
        path.parent.mkdir(parents=True)
        self.assertEqual(run_check.committed_json(repo, run_check.KNOWN_FAILING), (None, "no file"))
        path.write_text(json.dumps({"format": run_check.KNOWN_FAILING_FORMAT, "entries": []}), encoding="utf-8")
        data, note = run_check.committed_json(repo, run_check.KNOWN_FAILING)       # before the first commit
        self.assertEqual((data, note), (None, "NOT COMMITTED: the working-tree file is ignored until committed"))
        self.assertEqual(git("add", "-A").returncode, 0)
        self.assertEqual(git("commit", "-q", "-m", "policy").returncode, 0)
        data, note = run_check.committed_json(repo, run_check.KNOWN_FAILING)
        self.assertEqual((data["entries"], note), ([], "committed at HEAD"))
        path.write_text(json.dumps({"format": run_check.KNOWN_FAILING_FORMAT, "entries": [
            {"kind": "spec", "catalog_id": "T-x", "owner": "me", "expires": "2999-01-01", "reason": "r"}]}),
            encoding="utf-8")
        data, note = run_check.committed_json(repo, run_check.KNOWN_FAILING)
        self.assertEqual(data["entries"], [])                    # a working-tree edit excuses nothing
        self.assertIn("working-tree edits ignored", note)
        self.assertEqual(run_check.load_known_failing(repo)["entries"], [])

    def test_allowlist_entries_are_validated_and_dated(self):
        entries = [{"kind": "test", "test": "tests.test_a.T", "owner": "o", "expires": "2026-12-31", "reason": "r"},
                   {"kind": "test", "test": "tests.test_b.T", "owner": "o", "expires": "2026-01-01", "reason": "r"},
                   {"kind": "spec", "catalog_id": "A-1", "owner": "o", "expires": "soon", "reason": "r"},
                   {"kind": "test", "owner": "o", "expires": "2026-12-31", "reason": "r"}]
        with mock.patch.object(run_check, "committed_json", committed(entries)):
            allow = run_check.load_known_failing(ROOT, today="2026-10-22")
        self.assertEqual([e["test"] for e in allow["entries"]], ["tests.test_a.T"])
        self.assertEqual([e["test"] for e in allow["expired"]], ["tests.test_b.T"])
        self.assertEqual(len(allow["invalid"]), 2)


class GreenTestsTests(unittest.TestCase):
    """tools/green_tests.py and tools/wallclock.py: the worker, the relaxed bounds, the perf job, the registry
    and the bound scan (K-GATE2, K-GATE3, closeout_REV 3 and 8, closeout_VER2)."""

    def test_the_unittest_worker_reports_every_outcome_like_python_m_unittest(self):
        tmp = Path(tempfile.mkdtemp(prefix="green_unit_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "tests").mkdir()
        (tmp / "tests" / "test_mix.py").write_text(
            "import unittest\n\n\nclass T(unittest.TestCase):\n"
            "    def test_ok(self):\n        pass\n\n"
            "    @unittest.skip('later')\n    def test_skip(self):\n        self.fail('x')\n\n"
            "    @unittest.expectedFailure\n    def test_xfail(self):\n        self.fail('x')\n\n"
            "    def test_sub(self):\n        for i in range(2):\n            with self.subTest(i=i):\n"
            "                self.assertEqual(i, 0)\n", encoding="utf-8")
        out = tmp / "out.json"
        proc = subprocess.run([sys.executable, GREEN, "_unittest",
                               str(out), "tests/test_mix.py"], cwd=str(tmp), capture_output=True, text=True,
                              timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("Ran 4 tests", proc.stderr)
        self.assertIn("FAILED (failures=1, skipped=1, expected failures=1)", proc.stderr)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["tests"], {"tests.test_mix.T.test_ok": "ok", "tests.test_mix.T.test_skip": "skip",
                                         "tests.test_mix.T.test_sub": "fail", "tests.test_mix.T.test_xfail": "xfail"})

    def test_the_worker_relaxes_bounds_and_the_perf_job_retries_them(self):
        """The perf job asserts the bounds (best of 3, alone); the correctness runs run their bodies too, with the
        timing relaxed (a counting clock), so a slow moment there never fails them (K-GATE2, K-GATE3)."""
        tmp = Path(tempfile.mkdtemp(prefix="green_perf_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "tests").mkdir()
        (tmp / "tests" / "test_bounds.py").write_text(BOUNDS_FILE, encoding="utf-8")
        flaky, slow, plain = ("tests.test_bounds.T.test_flaky_bound", "tests.test_bounds.T.test_slow_bound",
                              "tests.test_bounds.T.test_plain")
        out = tmp / "out.json"
        env = dict(os.environ, HOUSE_SIM_PERF_TESTS="0")
        proc = subprocess.run([sys.executable, GREEN, "_unittest",
                               str(out), "tests/test_bounds.py"], cwd=str(tmp), env=env, capture_output=True,
                              text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["tests"],
                         {flaky: "ok", slow: "ok", plain: "ok"})      # their bodies ran (a skip would be "perf")
        self.assertEqual((tmp / "tests" / "attempts.txt").read_text(), "1")
        (tmp / "tests" / "attempts.txt").unlink()
        self.assertEqual(green.perf_tests([str(tmp / "tests" / "test_bounds.py")]), {"test_bounds.py": [flaky, slow]})
        rows = green.run_perf({"test_bounds.py": [flaky, slow]}, ("normal",), 3, str(tmp), str(tmp / "work"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["failed"], [slow])
        self.assertEqual(rows[0]["attempts"], {flaky: 2, slow: 3})
        self.assertIn("always over budget", rows[0]["tail"])
        # the correctness runs: green_tests.py relaxes the bounds unless the caller set the switch
        quiet = dict(os.environ)
        quiet.pop("HOUSE_SIM_PERF_TESTS", None)
        quiet.pop(wallclock.HEADROOM_ENV, None)
        proc = subprocess.run([sys.executable, GREEN, "1",
                               "--modes", "normal", "--tests-dir", str(tmp / "tests"), "--json", str(tmp / "g.json")],
                              env=quiet, capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(json.loads((tmp / "g.json").read_text(encoding="utf-8"))[0]["skipped"], 0)
        self.assertIn("assert them alone with --perf", proc.stdout)
        proc = subprocess.run([sys.executable, GREEN, "--perf",
                               "--modes", "normal", "--tests-dir", str(tmp / "tests")], env=quiet,
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("FAIL " + slow, proc.stdout)

    def test_headroom_widens_every_bound_in_the_perf_job_only(self):
        """Audit fix, Phase 2.3: CI's perf job fails the build, with HOUSE_SIM_PERF_HEADROOM=2 for shared runners.
        Only `--perf` reads it: its worker runs every clock h times slow, from the moment it slows them and before it
        imports a test, so a 0.25 s sleep passes a 0.2 s bound at 2 and at 1.5 (a plain perf_counter bound, and one
        through wall_clock_bound timed with a `from time import perf_counter` name) and fails it at 1.2. A value
        outside 1..4 is refused; the helper, run_perf's caller environment and the correctness runs ignore it, and no
        worker's test inherits it."""
        tmp = Path(tempfile.mkdtemp(prefix="green_headroom_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "tests").mkdir()
        (tmp / "tests" / "test_h.py").write_text(HEADROOM_FILE.format(root=str(ROOT)), encoding="utf-8")
        plain, helper, env_test = ("tests.test_h.T.test_plain", "tests.test_h.T.test_helper",
                                   "tests.test_h.T.test_not_inherited")
        ids = {"test_h.py": [plain, helper, env_test]}
        quiet = {k: v for k, v in os.environ.items() if not k.startswith("HOUSE_SIM_")}
        # the perf job with headroom 2: both bounds pass; the value is printed and recorded
        proc = subprocess.run([sys.executable, GREEN, "--perf", "--modes", "normal", "--tests-dir", str(tmp / "tests"),
                               "--json", str(tmp / "perf.json")], env=dict(quiet, HOUSE_SIM_PERF_HEADROOM="2"),
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("headroom 2 (HOUSE_SIM_PERF_HEADROOM): every absolute or difference limit in effect x2 (a ratio "
                      "of two timings is unchanged)", proc.stdout)
        rows = json.loads((tmp / "perf.json").read_text(encoding="utf-8"))
        self.assertEqual([(r["ids"], r["failed"], r["headroom"]) for r in rows], [([helper, plain], [], 2.0)])
        # headroom 1.2 is not enough for 0.25 s against 0.2 s; the worker's tests never see the variable
        rows = green.run_perf(ids, ("normal",), 3, str(tmp), str(tmp / "w12"), base_env=quiet, headroom=1.2)
        self.assertEqual(rows[0]["failed"], [helper, plain])
        # a fraction is not rounded: at 1.5 the 0.25 s read 0.167 s, under 0.2 s
        rows = green.run_perf(ids, ("normal",), 3, str(tmp), str(tmp / "w15"), base_env=quiet, headroom=1.5)
        self.assertEqual(rows[0]["failed"], [])
        # run_perf takes the headroom from its caller's argument, never from the environment it passes on
        rows = green.run_perf(ids, ("normal",), 1, str(tmp), str(tmp / "w_env"),
                              base_env=dict(quiet, HOUSE_SIM_PERF_HEADROOM="2"))
        self.assertEqual(rows[0]["failed"], [helper, plain])
        # outside --perf: the correctness runs ignore it and do not pass it on (test_not_inherited passes there)
        proc = subprocess.run([sys.executable, GREEN, "1", "--modes", "normal", "--tests-dir", str(tmp / "tests"),
                               "--json", str(tmp / "g.json")], env=dict(quiet, HOUSE_SIM_PERF_HEADROOM="2"),
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("HOUSE_SIM_PERF_HEADROOM ignored", proc.stdout)
        with mock.patch.dict(os.environ, {"HOUSE_SIM_PERF_TESTS": "1", wallclock.HEADROOM_ENV: "4"}):
            self.assertRaises(AssertionError, wallclock.wall_clock_bound, self, 0.25, 0.2)
        # the value: a number from 1 to 4, nothing else, and --perf refuses a bad one before it runs anything
        for bad in ("0.5", "5", "x", "", "nan", "inf"):
            with mock.patch.dict(os.environ, {wallclock.HEADROOM_ENV: bad}):
                self.assertRaisesRegex(ValueError, "HOUSE_SIM_PERF_HEADROOM must be a number from 1 to 4",
                                       wallclock.headroom)
        for good, value in (("1", 1.0), ("2", 2.0), (" 4 ", 4.0)):
            with mock.patch.dict(os.environ, {wallclock.HEADROOM_ENV: good}):
                self.assertEqual(wallclock.headroom(), value)
        with mock.patch.dict(os.environ):
            os.environ.pop(wallclock.HEADROOM_ENV, None)
            self.assertEqual(wallclock.headroom(), 1.0)
        proc = subprocess.run([sys.executable, GREEN, "--perf", "--tests-dir", str(tmp / "tests")],
                              env=dict(quiet, HOUSE_SIM_PERF_HEADROOM="5"), capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("must be a number from 1 to 4", proc.stdout)
        # every clock a bound may read (CLOCKS and their _ns forms) runs slow: 8 s of the real clock read as 2 s at 4
        now = [1000.0]
        names = [a for n in wallclock.CLOCKS for a in (n, n + "_ns")]
        fakes = {a: (lambda ns=a.endswith("_ns"): int(now[0] * 1e9) if ns else now[0]) for a in names}
        with mock.patch.multiple(time, **fakes):
            wallclock.slow_clocks(4)
            start = {a: getattr(time, a)() for a in names}
            self.assertEqual(start, {a: fakes[a]() for a in names})        # anchored at the call: now still reads now
            now[0] += 8.0
            for a in names:
                self.assertIsInstance(getattr(time, a)(), int if a.endswith("_ns") else float, a)
                self.assertAlmostEqual((getattr(time, a)() - start[a]) / (1e9 if a.endswith("_ns") else 1.0), 2.0,
                                       places=6, msg=a)

    def test_a_failing_test_disguised_as_a_bound_fails_the_correctness_run(self):
        """perf_disguise.py: a test that skipped with the bound's message when HOUSE_SIM_PERF_TESTS=0 and otherwise
        asserted 1 + 1 == 3 kept CI's correctness step green. Bounds run relaxed now: the body runs, so the failure
        fails; a test that still skips its body fails the run; an unregistered perf mark fails it too."""
        tmp = Path(tempfile.mkdtemp(prefix="green_disguise_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "tests").mkdir()
        (tmp / "tests" / "test_ver_disguise.py").write_text(DISGUISED_FILE, encoding="utf-8")
        fails = "tests.test_ver_disguise.DisguisedTests.test_a_correctness_check_that_fails"
        skips = "tests.test_ver_disguise.DisguisedTests.test_one_that_never_runs_its_body"
        out = tmp / "out.json"
        proc = subprocess.run([sys.executable, GREEN, "_unittest",
                               str(out), "tests/test_ver_disguise.py"], cwd=str(tmp),
                              env=dict(os.environ, HOUSE_SIM_PERF_TESTS="0"), capture_output=True, text=True,
                              timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stderr)                       # the CI correctness step: red
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["tests"], {fails: "fail", skips: "perf"})
        registry = tmp / "registry.json"
        write_json(registry, {"format": wallclock.REGISTRY_FORMAT, "bounds": [
            {"test": fails, "owner": "o"}, {"test": skips, "owner": "o"}]})
        quiet = {k: v for k, v in os.environ.items() if k != "HOUSE_SIM_PERF_TESTS"}
        proc = subprocess.run([sys.executable, GREEN, "1", "--modes", "normal", "--tests-dir", str(tmp / "tests"),
                               "--registry", str(registry), "--json", str(tmp / "g.json")], env=quiet,
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        result = json.loads((tmp / "g.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(result["bounds_skipped"], [skips])
        self.assertIn(fails, result["outcomes"]["fail"])
        # registered and passing, but unregistered: a new perf mark is visible in review
        disguised = tmp / "tests" / "test_ver_disguise.py"
        first = disguised.stat().st_mtime_ns
        disguised.write_text(DISGUISED_FILE.replace("1 + 1, 3", "1 + 1, 2").replace("!= '1'", "== '0'"),
                             encoding="utf-8")
        # same size: rewritten within the first write's second, the earlier runs' .pyc (wherever it is cached) would
        # still validate (whole-second mtime + size) and run the old code, so the new source gets a second of its own
        os.utime(str(disguised), ns=(first + 2 * 10 ** 9, first + 2 * 10 ** 9))
        write_json(registry, {"format": wallclock.REGISTRY_FORMAT, "bounds": [{"test": fails,
                                                                                             "owner": "o"}]})
        proc = subprocess.run([sys.executable, GREEN, "1", "--modes", "normal", "--tests-dir", str(tmp / "tests"),
                               "--registry", str(registry), "--json", str(tmp / "g.json")], env=quiet,
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("UNREGISTERED wall-clock bound(s)", proc.stdout)
        self.assertIn(skips, proc.stdout)
        write_json(registry, {"format": wallclock.REGISTRY_FORMAT, "bounds": [
            {"test": fails, "owner": "o"}, {"test": skips, "owner": "o"}]})
        proc = subprocess.run([sys.executable, GREEN, "1", "--modes", "normal", "--tests-dir", str(tmp / "tests"),
                               "--registry", str(registry), "--json", str(tmp / "g.json")], env=quiet,
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_a_skip_the_environment_does_not_explain_fails_the_correctness_run(self):
        """HUMAN_REVIEW 1.4: a kept guard that starts firing in the full-domain run hid a failure as a skip. A skip
        whose reason is not in ENVIRONMENT_SKIPS, or an expected failure, now fails the run; an environment skip
        does not, matched on how its reason starts (test_setup_random appends git's error to its own)."""
        tmp = Path(tempfile.mkdtemp(prefix="green_skips_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "tests").mkdir()
        source = tmp / "tests" / "test_guards.py"
        environment = ("import unittest\n\n\nclass T(unittest.TestCase):\n"
                       "    @unittest.skip('Linux /proc only')\n    def test_proc(self):\n        pass\n\n"
                       "    def test_git(self):\n        self.skipTest('git check-ignore unavailable: fatal: x')\n")
        source.write_text(environment + "\n    def test_layout(self):\n        self.skipTest('no bookshelf')\n\n"
                          "    @unittest.expectedFailure\n    def test_known_bug(self):\n        self.fail('x')\n",
                          encoding="utf-8")
        quiet = {k: v for k, v in os.environ.items() if not k.startswith("HOUSE_SIM_")}
        command = [sys.executable, GREEN, "1", "--modes", "normal", "--tests-dir", str(tmp / "tests"), "--json",
                   str(tmp / "g.json")]
        proc = subprocess.run(command, env=quiet, capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        row = json.loads((tmp / "g.json").read_text(encoding="utf-8"))[0]
        self.assertEqual(row["skips_not_allowed"], {"tests.test_guards.T.test_layout": "no bookshelf",
                                                    "tests.test_guards.T.test_known_bug": "expected failure"})
        self.assertIn("for a reason outside ENVIRONMENT_SKIPS", proc.stdout)
        source.write_text(environment, encoding="utf-8")      # each green_tests run compiles into a folder of its own
        proc = subprocess.run(command, env=quiet, capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        row = json.loads((tmp / "g.json").read_text(encoding="utf-8"))[0]
        self.assertEqual((row["skipped"], row["skips_not_allowed"]), (2, {}))

    def test_the_registry_lists_every_bound_of_the_project(self):
        wc = wallclock
        marks = wc.flat_marks(wc.perf_marks(sorted((ROOT / "tests").glob("test_*.py"))))
        bounds = wc.registry_entries(REGISTRY_DATA)["bounds"]
        self.assertEqual(wc.unregistered(marks, bounds), [])
        self.assertEqual(sorted(bounds), sorted(marks))
        self.assertEqual(wc.registry_entries(REGISTRY_DATA)["invalid"], [])
        # the thermal bound's dated skip exception went with its conversion to wall_clock_bound
        self.assertEqual([t for t, e in bounds.items() if e.get("skip")], [])
        # the slow set holds no wall-clock bound: the registry and the perf job read only tests/test_*.py
        self.assertEqual(wc.perf_marks(sorted((ROOT / "tests").glob("slow_*.py"))), {})

    def test_rev3_a_planted_unchecked_hash_pyc_is_never_run(self):
        """closeout_REV 3: an unchecked-hash .pyc replaced the code every check ran while the .py files stayed
        unchanged. green_tests.py's workers never read a bytecode file of the tree."""
        import importlib.util
        import py_compile
        tree = Path(tempfile.mkdtemp(prefix="green_pyc_"))
        self.addCleanup(shutil.rmtree, str(tree), True)
        source = tree / "planted_module.py"
        source.write_text("V = 'the attack'\n", encoding="utf-8")
        # plant in the tree's __pycache__ (under green_tests.py this process has a sys.pycache_prefix of its own)
        with mock.patch.object(sys, "pycache_prefix", None):
            py_compile.compile(str(source), invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
            self.assertTrue(Path(importlib.util.cache_from_source(str(source))).exists())
        source.write_text("V = 'the source'\n", encoding="utf-8")
        cmd = [sys.executable, "-c", "import planted_module; print(planted_module.V)"]
        plain = dict(os.environ, PYTHONPATH=str(tree))
        plain.pop("PYTHONPYCACHEPREFIX", None)
        self.assertEqual(subprocess.run(cmd, cwd=str(tree), env=plain, capture_output=True, text=True).stdout.strip(),
                         "the attack")      # the attack is real
        given = {}

        def worker(cmd, **kw):
            given.update(kw["env"])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(green.subprocess, "run", worker):
            green.run(str(source), False, str(tree), work=str(tree))
        self.assertEqual(given["PYTHONPYCACHEPREFIX"], green.pycache_prefix())      # what green_tests.run gives a worker
        env = dict(plain, PYTHONPYCACHEPREFIX=given["PYTHONPYCACHEPREFIX"])
        self.assertTrue(Path(green.pycache_prefix()).is_dir())
        self.assertFalse(Path(green.pycache_prefix()).resolve() in tree.resolve().parents)
        self.assertEqual(subprocess.run(cmd, cwd=str(tree), env=env, capture_output=True, text=True).stdout.strip(),
                         "the source")

    def test_workers_get_a_throwaway_home_no_network_and_no_split_key(self):
        """A machine that holds the split key (~/.house_ai) runs the suite as CI does: every worker of the correctness
        runs and of the perf job gets the run's throwaway HOME / USERPROFILE, never the caller's key or home."""
        tree = Path(tempfile.mkdtemp(prefix="green_home_"))
        self.addCleanup(shutil.rmtree, str(tree), True)
        given = []

        def worker(cmd, **kw):
            given.append(kw["env"])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        caller = {"HOUSE_AI_SPLIT_KEY": "ab" * 32, "HOMEDRIVE": "Q:", "HOMEPATH": "\\caller",
                  "HOME": str(tree / "caller"), "USERPROFILE": str(tree / "caller"), "HOUSE_AI_FORBID_NETWORK": "0"}
        with mock.patch.dict(os.environ, caller), mock.patch.object(green.subprocess, "run", worker):
            green.run(str(tree / "test_x.py"), False, str(tree), work=str(tree))
            green.run_perf({"test_x.py": ["tests.test_x.T.test_x"]}, ("normal",), 1, str(tree), str(tree / "perf"))
        self.assertEqual(len(given), 2)
        home = green.throwaway_home()
        for env in given:
            self.assertEqual((env["HOME"], env["USERPROFILE"], env["HOUSE_AI_FORBID_NETWORK"]), (home, home, "1"))
            self.assertFalse({"HOUSE_AI_SPLIT_KEY", "HOMEDRIVE", "HOMEPATH"} & set(env))
        with open(os.path.join(home, ".gitconfig"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "[core]\n\tautocrlf = false\n")      # line endings as committed, as in CI

    def marks_of(self, source):
        folder = Path(tempfile.mkdtemp(prefix="green_marks_"))
        self.addCleanup(shutil.rmtree, str(folder), True)
        path = folder / "test_case.py"
        path.write_text(source, encoding="utf-8")
        wc = wallclock
        return wc.flat_marks(wc.perf_marks([path]))

    def test_rev8_the_bound_scan_follows_the_switch_out_of_a_test_method(self):
        head = "import os\nimport unittest\n"
        guard = "os.environ.get('HOUSE_SIM_PERF_TESTS', '1')"
        cases = {
            "module flag + decorator": head + "TIMING = {} not in ('0', 'relaxed')\nclass T(unittest.TestCase):\n"
            "    @unittest.skipUnless(TIMING, 'timing check')\n    def test_x(self):\n        self.assertEqual(1, 3)\n"
            .format(guard),
            "helper": head + "def timing_on():\n    return {} == '1'\nclass T(unittest.TestCase):\n"
            "    def test_x(self):\n        if not timing_on():\n            self.skipTest('timing')\n"
            "        self.assertEqual(1, 3)\n".format(guard),
            "chained helper": head + "def a():\n    return {} == '1'\ndef b():\n    return a()\n"
            "class T(unittest.TestCase):\n    def test_x(self):\n        if not b():\n            return\n"
            "        self.assertEqual(1, 3)\n".format(guard),
            "method": head + "class T(unittest.TestCase):\n    def on(self):\n        return {} == '1'\n"
            "    def test_x(self):\n        if not self.on():\n            self.skipTest('t')\n".format(guard),
            "setUp": head + "class T(unittest.TestCase):\n    def setUp(self):\n        if {} == '0':\n"
            "            self.skipTest('t')\n    def test_x(self):\n        self.assertEqual(1, 3)\n".format(guard),
            "class decorator": head + "FLAG = {} == '1'\n@unittest.skipUnless(FLAG, 't')\nclass T(unittest.TestCase):\n"
            "    def test_x(self):\n        self.assertEqual(1, 3)\n".format(guard),
            "constant": head + "SWITCH = 'HOUSE_SIM_PERF_TESTS'\nclass T(unittest.TestCase):\n    def test_x(self):\n"
            "        if os.environ.get(SWITCH) == 'relaxed':\n            return\n        self.assertEqual(1, 3)\n",
            "early return when relaxed": head + "class T(unittest.TestCase):\n    def test_x(self):\n"
            "        if {} == '0':\n            self.skipTest('wall-clock bound off')\n"
            "        if os.environ.get('HOUSE_SIM_PERF_TESTS') == 'relaxed':\n            return\n"
            "        self.assertEqual(1, 3)\n".format(guard),
        }
        wc = wallclock
        for name, source in cases.items():
            marks = self.marks_of(source)
            self.assertEqual(sorted(marks), ["{}.test_case.T.test_x".format(next(iter(marks)).split(".")[0])], name)
            self.assertEqual(len(wc.mark_problems(marks)), 1, name)
        canonical = head + "class T(unittest.TestCase):\n    def test_x(self):\n        if {} == '0':\n" \
            "            self.skipTest('wall-clock bound off')\n        self.assertEqual(1, 1)\n" \
            "    def test_sets_it_for_a_child(self):\n        env = dict(os.environ)\n" \
            "        env['HOUSE_SIM_PERF_TESTS'] = '0'\n        env.pop('HOUSE_SIM_PERF_TESTS', None)\n".format(guard)
        marks = self.marks_of(canonical)
        self.assertEqual([t.rsplit(".", 1)[1] for t in marks], ["test_x"])
        self.assertEqual(wc.mark_problems(marks), {})

    def test_rev8_the_correctness_run_fails_on_a_disguise(self):
        """The repro of closeout_REV 8 through green_tests.py (CI's command): exit 0 before, now 1."""
        tmp = Path(tempfile.mkdtemp(prefix="green_disguise_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "tests").mkdir()
        (tmp / "tests" / "test_zz_disguise.py").write_text(
            "import os\nimport unittest\n\nTIMING = os.environ.get('HOUSE_SIM_PERF_TESTS', '1') not in ('0', 'relaxed')\n"
            "\n\nclass T(unittest.TestCase):\n    @unittest.skipUnless(TIMING, 'timing check')\n"
            "    def test_x(self):\n        self.assertEqual(1 + 1, 3)\n", encoding="utf-8")
        env = dict(os.environ, HOUSE_SIM_PERF_TESTS="0")
        proc = subprocess.run([sys.executable, GREEN, "1", "--modes",
                               "normal", "--tests-dir", str(tmp / "tests"), "--json", str(tmp / "out.json")],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("WALL-CLOCK BOUND PROBLEM", proc.stdout)

    def test_ver2_a_registered_bound_without_a_mark_is_found(self):
        wc = wallclock
        self.assertEqual(wc.registered_without_mark({"a": {}}, {"a": {}, "b": {}}), ["b"])


class NoopAndGoldenPolicyTests(unittest.TestCase):
    """red_defects findings 11 (no-op successes counted as coverage) and 12 (the golden pinned a failing reference)."""

    def test_a_success_that_changes_nothing_is_not_coverage(self):
        sys.path.insert(0, str(ROOT))
        from tools import fuzz
        from house_sim.kernel.plugins import load_domains
        load_domains()
        env = fuzz._env(3, {})
        self.assertTrue(env.track_effect)
        posture = env.world.s["robot"].get("posture")
        result = env.step("stand")
        if not (result["ok"] and posture == "standing"):
            self.skipTest("the robot does not start standing in this house")
        self.assertEqual(env.last_step_effect, [])
        self.assertTrue(fuzz._noop(env, "stand", True))
        self.assertFalse(fuzz._noop(env, "look", True))          # perception succeeds by what it tells
        stats, noops = {}, {}
        fuzz._tally(stats, "stand", True, noop=True, noops=noops)
        fuzz._tally(stats, "look", True)
        self.assertEqual((stats, noops), ({"stand": [0, 1], "look": [1, 1]}, {"stand": 1}))
        _, summary, _ = fuzz.coverage_report(stats, {}, ["stand", "look"], noops)
        self.assertEqual((summary["succeeded"], summary["noop_only"]), (1, ["stand"]))

    def test_the_head_cameras_bookkeeping_is_no_effect(self):
        """K-GATE2: in geometric mode every step logs a camera frame (robot.view.frames / step) and a step on a target
        re-aims the head, so FIX2's rule still counted open_valve on an open valve ("It is already fully open") as
        driven to success in the geometric specs."""
        sys.path.insert(0, str(ROOT))
        from tools import fuzz
        from house_sim.kernel.plugins import load_domains
        load_domains()
        env = fuzz._env(3, {}, camera="geometric")
        if env.world.s["robot"].get("posture") != "standing":
            self.skipTest("the robot does not start standing in this house")
        result = env.step("stand")
        self.assertTrue(result["ok"])
        self.assertTrue(env.last_step_effect and all(p.startswith("robot.view.") for p in env.last_step_effect),
                        env.last_step_effect)
        self.assertTrue(fuzz._noop(env, "stand", True))
        self.assertEqual(fuzz.world_effect(["robot.view.frames", "robot.view.aim", "robot.view.pan_deg"]), [])
        self.assertEqual(fuzz.world_effect(["robot.view.frames", "entities.valve_1.open_frac", "robot.facing_deg"]),
                         ["entities.valve_1.open_frac", "robot.facing_deg"])

    def test_the_golden_refuses_to_pin_a_failing_reference(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import golden
        specs = {"A-1": {"passes": False, "state": "s1"}, "B-1": {"passes": True, "state": "s2"}}
        self.assertEqual(golden.failing_references(specs), (["A-1"], []))
        self.assertEqual(golden.failing_references(specs, committed={"A-1"}), ([], ["A-1"]))     # committed pin
        self.assertEqual(golden.failing_references(specs, allowlisted=lambda keys: {"A-1"}), ([], ["A-1"]))
        pinned = {"runs": {}, "specs": {"A-1": {"passes": False, "state": "s1", "known_failing": True},
                                        "B-1": {"passes": True, "state": "s2"}}}
        fixed = {"A-1": {"passes": True, "state": "s9"}, "B-1": {"passes": True, "state": "s2"}}
        # the fix the entry waited for -- while the committed allowlist vouches for the pin (K-GATE3)
        self.assertEqual(golden.compare(pinned, {}, fixed, vouched={"A-1"}), [])
        self.assertEqual(len(golden.expected_changes(pinned, fixed, vouched={"A-1"})), 1)
        broken = {"A-1": {"passes": False, "state": "s1"}, "B-1": {"passes": False, "state": "s3"}}
        self.assertEqual(len(golden.compare(pinned, {}, broken, vouched={"A-1"})), 1)    # B-1 regressed
        self.assertEqual(len(golden.compare(pinned, {}, fixed, vouched=set())), 2)      # the file's flag alone
        with self.assertRaises(SystemExit):                              # record() refuses before writing anything
            with mock.patch.object(golden, "compute", lambda g, keys, workers: ({}, specs)), \
                    mock.patch.object(golden, "allowlisted_failing", lambda keys: set()), \
                    mock.patch.object(golden, "committed_known_failing", lambda path: set()), \
                    mock.patch.object(golden, "save", lambda *a, **k: self.fail("saved a failing reference")), \
                    mock.patch.object(golden, "load", lambda path: copy.deepcopy(pinned)), \
                    mock.patch.object(golden, "_quiet_imports", lambda: None):
                golden.record("TEST", ["x"], path=ROOT / "tests" / "data" / "room_golden.json")

    def test_a_recorder_cannot_excuse_a_failing_reference_itself(self):
        """K-GATE2 (red_defects 12 residual): FIX2's `record --known-failing ID` pinned any failing reference its
        recorder named. Only a reviewed, committed entry counts: the committed allowlist (K-GATE3: a known-failing
        pin of the committed golden no longer does -- it is the file's own flag); a named id outside it is refused
        before anything runs."""
        sys.path.insert(0, str(ROOT / "tools"))
        import golden
        specs = {"A-1": {"passes": False, "state": "s1"}, "B-1": {"passes": True, "state": "s2"}}
        saved = []
        base = {"format": golden.FORMAT, "runs": {}, "specs": {}, "history": []}

        def record(committed, allowlisted, known=()):
            with mock.patch.object(golden, "compute", lambda g, keys, workers: ({}, copy.deepcopy(specs))), \
                    mock.patch.object(golden, "allowlisted_failing", lambda keys: set(keys) & allowlisted), \
                    mock.patch.object(golden, "committed_known_failing", lambda path: set(committed)), \
                    mock.patch.object(golden, "save", lambda g, path: saved.append(g)), \
                    mock.patch.object(golden, "load", lambda path: copy.deepcopy(base)), \
                    mock.patch.object(golden, "_quiet_imports", lambda: None):
                return golden.record("TEST", ["x"], path=ROOT / "tests" / "data" / "room_golden.json",
                                     known_failing=known)
        with self.assertRaises(SystemExit) as caught:
            record(set(), set(), known=["A-1"])                 # self-named: refused
        self.assertIn("cannot excuse a failure itself", str(caught.exception))
        self.assertEqual(saved, [])
        with self.assertRaises(SystemExit) as caught:
            record({"A-1"}, set())                              # the committed golden pins it: no longer enough
        self.assertIn("refusing to pin failing reference", str(caught.exception))
        with self.assertRaises(SystemExit) as caught:
            record({"A-1"}, set(), known=["A-1"])
        self.assertIn("excuses nothing by itself", str(caught.exception))
        self.assertEqual(saved, [])
        pinned = record(set(), {"A-1"})                          # allowlisted: kept
        self.assertTrue(pinned["specs"]["A-1"]["known_failing"])
        pinned = record(set(), {"A-1"}, known=["A-1"])          # allowlisted: accepted, also when named
        self.assertEqual(pinned["history"][-1]["known_failing"], ["A-1"])
        outside = Path(tempfile.mkdtemp(prefix="golden_out_"))
        self.addCleanup(shutil.rmtree, str(outside), True)
        self.assertEqual(golden.committed_known_failing(outside / "room_golden.json"), set())   # not the project's
        self.assertIsInstance(golden.committed_known_failing(), set)


class FuzzCoverageTests(unittest.TestCase):
    def run_fuzz(self, *argv, timeout=900):
        out = Path(tempfile.mkdtemp(prefix="fuzz_cov_"))
        self.addCleanup(shutil.rmtree, str(out), True)
        proc = subprocess.run([sys.executable, str(ROOT / "tools" / "fuzz.py")] + list(argv) +
                              ["--json", str(out / "fuzz.json")], cwd=str(ROOT), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        return proc, json.loads((out / "fuzz.json").read_text(encoding="utf-8"))

    def test_the_random_fuzz_reports_per_action_coverage_and_replays_every_house(self):
        proc, data = self.run_fuzz("2", "25", "--workers", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-2000:])
        self.assertIn("registered actions succeeded at least once", proc.stdout)
        self.assertEqual(data["coverage"]["registered"], len(data["actions"]))
        ok = [a for a, (good, _) in data["actions"].items() if good]
        self.assertEqual(data["coverage"]["succeeded"], len(ok))
        self.assertEqual(sorted(set(data["actions"]) - set(ok)), data["coverage"]["never_succeeded"])
        self.assertEqual(data["nondeterministic"], [])

    def test_the_coverage_mode_walks_from_spec_setups_and_replays_them(self):
        from house_sim.kernel.plugins import enabled_domains
        if enabled_domains() is not None and "navigation_robot" not in enabled_domains():
            self.skipTest("the walked spec is a navigation_robot spec (HOUSE_SIM_DOMAINS leaves it out)")
        proc, data = self.run_fuzz("--coverage", "--specs", "navigation_robot__examples.json", "--limit", "1",
                                   "--explore", "8", "--workers", "1")
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-2000:])
        self.assertEqual(data["mode"], "coverage")
        self.assertEqual(len(data["specs"]), 1)
        spec = data["specs"][0]
        self.assertIsNone(spec["error"])
        self.assertTrue(spec["succeeded"])                        # the reference's own actions succeed
        self.assertEqual(data["nondeterministic"], [])
        self.assertEqual(data["defects"], [])
        self.assertGreaterEqual(data["coverage"]["succeeded"], len(spec["succeeded"]))

    def test_the_walker_reads_refusals(self):
        sys.path.insert(0, str(ROOT))
        from tools import fuzz
        from house_sim.kernel.plugins import load_domains
        load_domains()
        env = fuzz._env(3, {})
        state = env.world.s
        portable = sorted(e for e, r in state["entities"].items() if r.get("portable"))
        target = portable[0]
        cmd = {"action": "absorb", "target": target}
        pre, new, tgt = fuzz._repair(env, cmd, target, "Approach it first; it is out of arm's reach")
        self.assertEqual((pre, new, tgt), ([("goto", target)], cmd, target))
        self.assertEqual(fuzz._repair(env, cmd, target, "That is not visible here")[0], [("goto", target)])
        word = next(w for e in portable[1:] for w in [state["entities"][e]["type"].split("_")[-1]]
                    if len(w) > 3 and w not in fuzz.STOP_WORDS)
        pre, _, _ = fuzz._repair(env, cmd, target, "Hold the {} first".format(word))
        self.assertEqual(pre[-1][0], "fetch")
        self.assertIn(word, fuzz._entity_words(state, pre[-1][1]))
        self.assertEqual(fuzz._repair(env, cmd, target, "Hold it first")[0], [("fetch", target)])
        self.assertIsNone(fuzz._repair(env, cmd, target, "It is raining"))


class RunCheckTests(unittest.TestCase):
    SPEC = {"catalog_id": "T-run-check-01", "title": "say one", "risk_level": 0,
            "house": {"residents": "minimal", "pets": "none"}, "instruction": "Say one.",
            "phrasings": ["Say one.", "Say one now.", "One."],
            "success": [{"path": "facts.last_speech.text", "op": "eq", "value": "one"}],
            "reference": [{"do": "announce", "text": "one"}],
            "wrong": [{"name": "says two", "plan": [{"do": "announce", "text": "two"}]}]}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="run_check_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        bad = dict(self.SPEC, catalog_id="T-run-check-02",
                   wrong=[{"name": "stops early", "plan": [{"save": "x", "from": "nothing.here"}]}])
        self.file = self.tmp / "batch_99.json"
        self.file.write_text(json.dumps({"specs": [self.SPEC, bad]}), encoding="utf-8")
        self.log = self.tmp / "log.jsonl"

    def run_tool(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = run_check.main(list(argv))
        return code, out.getvalue()

    def test_the_tool_records_the_verdicts_not_the_authors_claim(self):
        code, text = self.run_tool("run", str(self.file), "--seeds", "0", "--workers", "1", "--log", str(self.log),
                                   "--claimed", "T-run-check-01", "T-run-check-02", "--role", "author")
        self.assertEqual(code, 1, text)
        summary = json.loads(text.strip().splitlines()[-1])
        self.assertEqual(summary["failing"], ["T-run-check-02"])
        self.assertEqual(summary["mismatch"]["claimed_not_passing"], ["T-run-check-02"])
        self.assertFalse(summary["ok"])
        self.assertIn("MISMATCH", text)
        entries = run_check.read_log(self.log)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual((entry["seq"], entry["prev"]), (0, None))
        self.assertEqual(entry["files"][0]["sha256"], run_check.file_sha(self.file))
        self.assertIn("code_fingerprint", entry["code"])
        reasons = next(r for r in entry["results"] if r["catalog_id"] == "T-run-check-02")["reasons"]
        self.assertIn("wrong_ran", reasons[0])
        code, text = self.run_tool("run", str(self.file), "--ids", "T-run-check-01", "--seeds", "0", "--workers", "1",
                                   "--log", str(self.log), "--claimed", "T-run-check-01")
        self.assertEqual(code, 0, text)
        entries = run_check.read_log(self.log)
        self.assertEqual((entries[1]["seq"], entries[1]["prev"]), (1, entries[0]["digest"]))
        self.assertEqual(self.run_tool("verify", "--log", str(self.log))[0], 0)
        code, text = self.run_tool("verify", "--log", str(self.log), "--rerun", "1", "--workers", "1")
        self.assertEqual(code, 0, text)
        self.assertIn("verdicts reproduce", text)

    def test_a_run_that_would_check_nothing_is_an_error(self):
        """A mistyped id (or the wrong file) verified no spec, logged an empty entry and exited 0: a pass to its
        caller."""
        empty = self.tmp / "empty.json"
        empty.write_text(json.dumps({"specs": []}), encoding="utf-8")
        for argv, named in (((str(self.file), "--ids", "T-run-check-01", "T-typo-01"), "T-typo-01"),
                            ((str(empty),), "no spec")):
            err = io.StringIO()
            with self.subTest(argv=argv), contextlib.redirect_stderr(err):
                code, text = self.run_tool("run", *argv, "--seeds", "0", "--workers", "1", "--log", str(self.log))
                self.assertEqual(code, 2, text)
                self.assertIn(named, err.getvalue())
                self.assertEqual(run_check.read_log(self.log), [])
        # an empty shard of real specs stays legal (more CI shards than specs)
        code, text = self.run_tool("run", str(self.file), "--shard", "3/3", "--seeds", "0", "--workers", "1",
                                   "--log", str(self.log))
        self.assertEqual(code, 0, text)

    def test_the_ci_allowlist_excuses_only_allowlisted_seeds(self):
        """Phase-1 red team: CI's spec sample failed on the known failing T-7d4006bda247ba-01 (seed 41) because it read
        no allowlist; with --allowlist only seeds the committed allowlist names are excused."""
        entry = {"kind": "spec", "catalog_id": "T-run-check-02", "seeds": [41], "owner": "o", "expires": "2999-01-01",
                 "reason": "r"}
        with mock.patch.object(run_check, "committed_json", committed([entry])):
            allow = run_check.load_known_failing(ROOT)
        results = [{"catalog_id": "T-run-check-01", "verdict": "pass", "failing_seeds": []},
                   {"catalog_id": "T-run-check-02", "verdict": "fail", "failing_seeds": [41]},
                   {"catalog_id": "T-run-check-03", "verdict": "fail", "failing_seeds": [0, 41]}]
        self.assertEqual(run_check.allowlisted(results, allow=allow), ["T-run-check-02"])
        self.assertEqual(run_check.allowlisted(results, "realistic", allow=allow), [])     # entry mode own
        line = json.loads(run_check.summary_line({"seq": 0, "digest": "d", "passing": ["T-run-check-01"],
                                                  "failing": ["T-run-check-02"], "allowlisted": ["T-run-check-02"],
                                                  "mismatch": None}, self.log))
        self.assertTrue(line["ok"])

    def test_the_shards_partition_the_spec_list_exactly(self):
        """CI's sharded spec sample: shards 1..N of the real list (every tasks/authored spec, in the order check() reads
        them) are disjoint, together are the list, keep its order and differ in size by at most one, for any N; a
        malformed --shard is refused."""
        paths = sorted(glob.glob(str(ROOT / "tasks" / "authored" / "*.json")))
        items = [(spec["catalog_id"], name) for _, specs in run_check.load_files(paths) for spec, name in specs]
        self.assertGreater(len(items), 200)
        for count in (1, 2, 3, 5, 6, 7, 8, len(items), len(items) + 3):
            with self.subTest(count=count):
                parts = [run_check.shard_of(items, (index, count)) for index in range(1, count + 1)]
                self.assertEqual(collections.Counter(item for part in parts for item in part),
                                 collections.Counter(items))
                self.assertEqual(sum(len(part) for part in parts), len(items))
                for part in parts:
                    self.assertEqual(part, sorted(part, key=items.index))
                self.assertLessEqual(max(map(len, parts)) - min(map(len, parts)), 1)
        self.assertEqual(run_check.shard_of(items, None), items)
        self.assertEqual(run_check.parse_shard(" 2/6 "), (2, 6))
        for bad in ("0/3", "4/3", "3", "1/0", "a/b", "-1/2", "1/2/3"):
            with self.subTest(bad=bad), self.assertRaises(run_check.argparse.ArgumentTypeError):
                run_check.parse_shard(bad)

    def test_an_edited_entry_breaks_the_chain(self):
        self.run_tool("run", str(self.file), "--ids", "T-run-check-01", "--seeds", "0", "--workers", "1", "--log",
                      str(self.log))
        lines = self.log.read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[0])
        entry["failing"], entry["passing"] = [], ["T-run-check-01", "T-run-check-02"]     # a forged verdict
        self.log.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        code, text = self.run_tool("verify", "--log", str(self.log))
        self.assertEqual(code, 1)
        self.assertIn("digest does not match", text)

    def test_a_log_that_is_missing_or_holds_no_entries_is_not_intact(self):
        for command in ("verify", "show"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(self.run_tool(command, "--log", str(self.log)), (2, ""))
            self.assertIn(str(self.log), err.getvalue())
        with mock.patch.object(run_check, "DEFAULT_LOG", str(self.log)):       # a fresh clone: nothing recorded yet
            code, text = self.run_tool("verify")
        self.assertEqual(code, 0, text)
        self.log.write_text('[]\nnull\n"_unreadable"\n', encoding="utf-8")
        code, text = self.run_tool("verify", "--log", str(self.log))
        self.assertEqual(code, 1, text)
        self.assertEqual(re.findall(r"line (\d): not an entry", text), ["1", "2", "3"])
        self.assertEqual(self.run_tool("show", "--log", str(self.log))[0], 0)


class ProcessToolTests(unittest.TestCase):
    def test_green_tests_exits_non_zero_on_a_failure(self):
        tmp = Path(tempfile.mkdtemp(prefix="green_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        (tmp / "tests").mkdir()
        (tmp / "tests" / "test_red.py").write_text("import unittest\n\nclass T(unittest.TestCase):\n"
                                                    "    def test_x(self):\n        self.fail('red')\n",
                                                    encoding="utf-8")
        script = GREEN
        proc = subprocess.run([sys.executable, script, "1", "--modes", "normal", "--tests-dir", str(tmp / "tests"),
                               "--json", str(tmp / "out.json")], capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertEqual(json.loads((tmp / "out.json").read_text(encoding="utf-8"))[0]["rc"], 1)
        (tmp / "tests" / "test_red.py").write_text("import unittest\n\nclass T(unittest.TestCase):\n"
                                                    "    def test_x(self):\n        pass\n", encoding="utf-8")
        proc = subprocess.run([sys.executable, script, "1", "--tests-dir", str(tmp / "tests"), "--json",
                               str(tmp / "out.json")], capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_a_test_process_that_ends_early_with_status_0_is_a_failure(self):
        """Its outcomes never came back, or say that a test failed: such a file was ok with 0 or 1 tests."""
        case = "import {}\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        {}\n"
        files = {"test_exit.py": case.format("os, unittest", "os._exit(0)"),
                 "test_module.py": "import sys\nsys.exit(0)\n",
                 "test_atexit.py": case.format("atexit, os, unittest\natexit.register(os._exit, 0)", "self.fail('x')"),
                 "test_none.py": "import atexit, os\natexit.register(os._exit, 0)\n",
                 "test_fine.py": case.format("unittest", "pass")}
        with tempfile.TemporaryDirectory() as folder:
            for name, text in files.items():
                (Path(folder) / name).write_text(text, encoding="utf-8")
            rows = {name: green.run(os.path.join(folder, name), False, folder, work=folder) for name in files}
        self.assertEqual({name for name, row in rows.items() if row["rc"] == 0}, {"test_fine.py"})
        self.assertIn("exit status 0", rows["test_exit.py"]["tail"])

    def test_a_mistyped_argument_is_one_line_not_a_traceback(self):
        for line, named in (("show_house.py x", "'x'"), ("show_house.py 0 --require zoo", "zoo"),
                            ("show_house.py 0 --gen 5", "5"), ("show_entries.py ids T-nope-01", "T-nope-01"),
                            ("show_entries.py batch x", "batch x"), ("show_entries.py section Zoo", "Zoo"),
                            ("wrong_plans.py T-1 --file nosuch.json", "nosuch.json"),
                            ("body_audit.py --spec-files cleaning__examples.json --against nosuch.json", "nosuch.json")):
            tool, *args = line.split()
            proc = subprocess.run([sys.executable, str(ROOT / "tools" / tool)] + args, cwd=str(ROOT),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            self.assertIn(proc.returncode, (1, 2), line)
            self.assertEqual(proc.stdout, "", line)
            self.assertIn(named, proc.stderr, line)
            self.assertNotIn("Traceback", proc.stderr, line)

    def test_show_house_takes_its_options_before_and_after_the_rooms(self):
        tool = _load("show_house_under_test", "tools/show_house.py")
        texts = []
        for line in ("1 hallway_1 --gen 1", "--gen 1 1 hallway_1", "1 --gen 1 hallway_1"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                tool.main(line.split())
            texts.append(out.getvalue())
        self.assertIn("[hallway_1]", texts[0])
        self.assertEqual(texts, texts[:1] * 3)

    def test_a_misspelt_option_is_refused_not_ignored(self):
        """Another check than the one asked for ran, and exited 0."""
        for line in ("fuzz.py 1 5 --camra geometric", "fuzz.py 1 5 --explore 3",
                     "fuzz.py --coverage --camera geometric",
                     "perception_audit.py 1 3 --batery 5 --no-probes", "layout_audit.py 1 --gne 2", "vocab.py --chek",
                     "sweep_bench.py --repeat_s 1", "verify.py --privileged-waits --jsn"):
            tool, *args = line.split()
            proc = subprocess.run([sys.executable, str(ROOT / "tools" / tool)] + args, cwd=str(ROOT),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            self.assertEqual((proc.returncode, proc.stdout), (2, ""), line)
            self.assertIn("unrecognized arguments: ", proc.stderr, line)

    def test_a_misspelt_glob_or_domain_is_refused_not_passed(self):
        """It selected nothing, found nothing and exited 0."""
        for line in ("fuzz.py --coverage --specs nosuch*", "body_audit.py --seeds 0 --spec-files nosuch*",
                     "physics_audit.py --data --seeds 0 --spec-files nosuch*", "layout_audit.py 1 --domain nosuch"):
            tool, *args = line.split()
            proc = subprocess.run([sys.executable, str(ROOT / "tools" / tool)] + args, cwd=str(ROOT),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            self.assertEqual((proc.returncode, proc.stdout), (2, ""), line)
            self.assertIn(args[-1], proc.stderr.splitlines()[-1], line)

    def test_the_sweep_bench_measures_a_report_on_a_thing_and_one_on_the_house(self):
        """No bound here (micro-benchmarks belong to a quiet machine): only that each row is measured."""
        proc = subprocess.run([sys.executable, str(ROOT / "tools" / "sweep_bench.py"), "--repeats", "1", "--json"],
                              cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=300)
        measured = {row["name"]: row["ms"] for row in json.loads(proc.stdout)["results"]}
        for name in ("monitor_idle", "monitor_lasting", "report", "report_house"):
            self.assertIsNotNone(measured.get(name), name)

    def test_the_py39_lint_bites(self):
        """The project targets Python 3.9 (setup.py) and is developed on 3.14: tools/py39_lint.py (K-GATE3; it replaced
        the checks this test made itself) finds 3.10+ grammar, run-time unions and newer standard-library calls; CI
        runs it, and tests/test_py39_lint.py covers the lint's rules and lints the whole project (ProjectTests)."""
        lint = _load("py39_lint_under_test", "tools/py39_lint.py")
        self.assertTrue(lint.lint_source("x = isinstance(1, int | str)\n"))       # the lint bites

    def test_the_ci_workflow_covers_both_pythons_and_both_systems(self):
        text, jobs = ci_jobs()
        for needle in ('"3.9"', '"3.14"', "ubuntu-24.04", "windows-latest", "python tools/green_tests.py 4",
                       "python tools/run_check.py run --all", "core.autocrlf false", "HOUSE_AI_FORBID_NETWORK",
                       'HOUSE_SIM_PERF_TESTS: "0"', "--allowlist", "python tools/py39_lint.py"):
            self.assertIn(needle, text)
        self.assertNotIn("secrets.", text)                  # no secrets, no paid services
        # each job's checks read only that job's own lines, comments left out (ci_jobs)
        tests_job, specs_job, slow_job, perf_job = (jobs.get(name, "") for name in ("tests", "specs", "slow", "perf"))
        self.assertTrue(specs_job, "no specs job")
        self.assertTrue(slow_job, "no slow job")
        self.assertTrue(perf_job, "no perf job")

        def step(job, name):  # a step's own lines (its body is indented 8 spaces)
            found = re.search(r"^      - name: {}\n((?: {{8}}.*\n)+)".format(re.escape(name)), job, flags=re.M)
            return found.group(1) if found else ""
        # the tests job: both Pythons, both systems and one leg per mode; the unit step runs every tests/test_*.py (no
        # file pattern) in its leg's mode, and the slow set is not part of it
        for needle in ('os: [ubuntu-24.04, windows-latest]', 'python: ["3.9", "3.14"]', "mode: [normal, strict]",
                       "fail-fast: false", "timeout-minutes: 180"):
            self.assertIn(needle, tests_job)
        self.assertIn('run: python tools/green_tests.py 4 --modes ${{ matrix.mode }} --json',
                      step(tests_job, "unit suite"))
        self.assertNotIn("slow_", tests_job)
        self.assertNotIn("run_check.py", tests_job)
        self.assertIn("name: results-${{ matrix.os }}-py${{ matrix.python }}-${{ matrix.mode }}",
                      step(tests_job, "keep the results"))
        # the spec sample is a job of its own: every configuration (both Pythons, both systems) checks every spec on
        # seed 41, split into shards 1..N (--shard I/N, the same N in the matrix, the command and the job name: the
        # shards partition the list, RunCheckTests), each shard a job with 4 workers that keeps its results under its
        # own name (upload-artifact refuses a name that exists)
        for needle in ('os: [ubuntu-24.04, windows-latest]', 'python: ["3.9", "3.14"]', "fail-fast: false",
                       "core.autocrlf false", 'USERPROFILE=$RUNNER_TEMP/home', 'HOUSE_AI_FORBID_NETWORK: "1"'):
            self.assertIn(needle, specs_job)
        shards = re.search(r"^ +shard: \[(.*)\]$", specs_job, flags=re.M).group(1).split(", ")
        count = len(shards)
        self.assertEqual(shards, [str(i) for i in range(1, count + 1)])
        # the ruleset "Protect main" requires checks by name (HUMAN_REVIEW.md 2.3): the 14 of the tests, slow and perf
        # jobs, and the spec sample's one aggregate once the owner adds it; a shard's name carries the count
        names = {name: re.search(r"^    name: (.*)$", job, flags=re.M).group(1) for name, job in jobs.items()}
        self.assertEqual(names, {
            "tests": "unit suite ${{ matrix.mode }} (${{ matrix.os }}, Python ${{ matrix.python }})",
            "specs": "spec shard (${{ matrix.os }}, Python ${{ matrix.python }}, ${{ matrix.shard }}/" + str(count) +
                     ")",
            "sample": "spec sample",
            "slow": "slow set (${{ matrix.os }}, Python ${{ matrix.python }})",
            "perf": "wall-clock bounds (${{ matrix.os }}, headroom 2)"})
        # the aggregate runs after every shard whatever their outcome and is green only when the shard job's combined
        # result is success: a failed, cancelled or skipped shard turns it red
        for needle in ("    needs: specs\n", "    if: always()\n",
                       '        run: test "${{ needs.specs.result }}" = success\n'):
            self.assertIn(needle, jobs["sample"])
        # a pull request runs CI on its merge commit, a push only on main: a push to a PR's branch runs nothing twice
        self.assertIn("\non:\n  push:\n    branches: [main]\n  pull_request:\n", text)
        sample = step(specs_job, "spec sample")
        (command, _), = ci_checks(specs_job)
        prefix = "python tools/run_check.py run --all --seeds 41 --shard ${{ matrix.shard }}/"
        self.assertTrue(command.startswith(prefix + "{} --workers 4 --role ci --allowlist ".format(count)), command)
        self.assertNotIn("--level", command)                # quick: run_check.py's default on forced seeds
        self.assertIn("name: specs-${{ matrix.os }}-py${{ matrix.python }}-shard${{ matrix.shard }}",
                      step(specs_job, "keep the results"))
        # the slow set: not informational (no continue-on-error), both Pythons and both systems, both modes, every leg
        # runs to the end (fail-fast off) within the unit suite's time limit
        for needle in ('python tools/green_tests.py 4 "slow_*.py" --json', "fail-fast: false", "timeout-minutes: 180",
                       '"3.9"', '"3.14"', "ubuntu-24.04", "windows-latest", "core.autocrlf false",
                       'USERPROFILE=$RUNNER_TEMP/home', 'HOUSE_AI_FORBID_NETWORK: "1"', 'HOUSE_SIM_PERF_TESTS: "0"'):
            self.assertIn(needle, slow_job)
        for needle in ("continue-on-error", "--modes", "--perf"):
            self.assertNotIn(needle, slow_job)
        # nothing turns a job or its main step off: no condition on the job or on that step, no matrix leg dropped or
        # added, no job informational (the "keep the results" steps carry their own `if: always()`)
        perf_step = step(perf_job, "wall-clock bounds (best of 3, alone, headroom 2)")
        for job in (tests_job, specs_job, slow_job, perf_job):
            self.assertIsNone(re.search(r"^    if:", job, flags=re.M))
            self.assertNotIn("exclude:", job)
            self.assertNotIn("include:", job)
            self.assertNotIn("continue-on-error", job)
        for main_step in (step(tests_job, "unit suite"), sample, step(slow_job, "slow set"), perf_step):
            self.assertNotIn("if:", main_step)
        # K-GATE2: the wall-clock bounds are a separate perf job (best of 3, alone), not a step of the correctness job
        # filtered by test-name fragments. Audit fix, Phase 2.3: it fails the build, on both systems (dropping a leg
        # would turn it green unseen), with its limits doubled for shared runners: HOUSE_SIM_PERF_HEADROOM "2" in
        # effect for its step (job env, then step env), in no other job, not workflow-wide
        self.assertIn("run: python tools/green_tests.py --perf --attempts 3 --json", perf_step)
        self.assertNotIn("tools/orchestration", text)
        for needle in ("os: [ubuntu-24.04, windows-latest]", 'python-version: "3.14"', "fail-fast: false"):
            self.assertIn(needle, perf_job)
        self.assertEqual([env.get("HOUSE_SIM_PERF_HEADROOM") for _, env in ci_checks(perf_job)], ["2"])
        header = re.sub(r"^ *#.*\n", "", text.split("\njobs:\n", 1)[0], flags=re.M)
        for elsewhere in (tests_job, specs_job, slow_job, header):
            self.assertNotIn("HOUSE_SIM_PERF_HEADROOM", elsewhere)
        self.assertNotIn("--perf", tests_job)
        self.assertNotIn("-k budget", text)
        self.assertNotIn("\t", text)

    def test_run_ci_local_runs_cis_own_lines(self):
        """tools/run_ci_local.py runs on this machine every `python tools/...` step of ci.yml's tests, specs, slow and
        perf jobs: each command as ci.yml has it, with that job's and step's env (the perf job's headroom 2 included),
        the unit suite once per matrix mode and the spec sample once per shard, after the empty folders every job makes.
        A ci.yml change without the same change there fails here."""
        _, jobs = ci_jobs()
        local = _load("run_ci_local_under_test", "tools/run_ci_local.py")
        ci = {(cmd, tuple(sorted(env.items()))) for name in ("tests", "specs", "slow", "perf")
              for cmd, env in ci_checks(jobs[name])}
        mine = {(cmd, tuple(sorted(dict(local.ENV, **env).items()))) for _, env, cmd, _ in local.STEPS}
        self.assertEqual(len(ci), 5)                        # lint, unit suite, spec sample, slow set, perf
        self.assertEqual(mine, ci)
        modes = re.search(r"^ +mode: \[(.*)\]$", jobs["tests"], flags=re.M).group(1).split(", ")
        self.assertEqual(sorted(m for _, _, cmd, m in local.STEPS if "${{ matrix.mode }}" in cmd), sorted(modes))
        shards = re.search(r"^ +shard: \[(.*)\]$", jobs["specs"], flags=re.M).group(1).split(", ")
        self.assertEqual([int(local.SHARDS.search(cmd).group(1)) for _, _, cmd, _ in local.STEPS
                          if local.SHARDS.search(cmd)], [len(shards)])
        for name in ("tests", "specs", "slow", "perf"):
            self.assertIn("run: mkdir -p " + " ".join(local.FOLDERS) + "\n", jobs[name])
        # a command as the process gets it: this interpreter, the matrix values, the results folder, --jobs (for
        # green_tests.py's count and run_check.py's --workers alike)
        unit = [sys.executable, "tools/green_tests.py", "2", "--modes", "strict", "--json", "/r/green_tests.json"]
        self.assertEqual(local.argv(local.UNIT, "strict", "/r", 2), unit)
        sample = local.argv(local.STEPS[3][2], None, "/r", None, 3)
        self.assertEqual(sample[sample.index("--batch"):sample.index("--batch") + 2],
                         ["--batch", "local-py{}.{}-shard3".format(*sys.version_info[:2])])
        self.assertEqual(sample[sample.index("--shard") + 1], "3/{}".format(len(shards)))
        self.assertEqual(sample[sample.index("--workers") + 1], "4")
        two = local.argv(local.STEPS[3][2], None, "/r", 2, 3)
        self.assertEqual(two[two.index("--workers") + 1], "2")

    def test_run_ci_local_gives_every_step_cis_env_and_reports_a_failure(self):
        """run_ci_local.main() as the processes see it: each step runs from the project folder with a throwaway HOME /
        USERPROFILE in the printed results folder, CI's env plus its own (headroom 2 for perf only) and none of the
        caller's HOUSE_SIM_*, HOUSE_AI_* or PYTHON* variables; a failed step does not stop the next, and the run exits
        1."""
        local = _load("run_ci_local_main_under_test", "tools/run_ci_local.py")
        calls = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw))
            return subprocess.CompletedProcess(cmd, 1 if "tools/py39_lint.py" in cmd else 0)
        planted = {"HOUSE_SIM_STRICT": "1", "HOUSE_AI_X": "1", "PYTHONHASHSEED": "0", "PYTHONOPTIMIZE": "1"}
        out = io.StringIO()
        with mock.patch.dict(os.environ, planted), mock.patch.object(local.subprocess, "run", fake_run), \
                mock.patch.object(local, "FOLDERS", ()), contextlib.redirect_stdout(out):
            status = local.main(["--only", "lint", "--only", "perf"])
        results = re.search(r"^results: (.*)$", out.getvalue(), flags=re.M).group(1)
        self.addCleanup(shutil.rmtree, results, True)
        self.assertEqual(status, 1, out.getvalue())
        self.assertIn("FAILED: lint", out.getvalue())
        steps = [(cmd, kw) for cmd, kw in calls if cmd[0] == sys.executable]
        self.assertEqual([cmd[1] for cmd, _ in steps], ["tools/py39_lint.py", "tools/green_tests.py"])
        for _, kw in steps:
            env = kw["env"]
            self.assertEqual(kw["cwd"], local.ROOT)
            self.assertEqual((env["HOME"], env["USERPROFILE"]), (os.path.join(results, "home"),) * 2)
            self.assertEqual(set(planted) & set(env), set())
            self.assertEqual({k: env[k] for k in local.ENV}, local.ENV)
        self.assertEqual([kw["env"].get("HOUSE_SIM_PERF_HEADROOM") for _, kw in steps], [None, "2"])

    def test_run_ci_local_with_no_step_left_is_an_error(self):
        local = _load("run_ci_local_none_under_test", "tools/run_ci_local.py")
        with mock.patch.object(local.subprocess, "run", side_effect=AssertionError), \
                contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
            local.main(["--only", "lint", "--skip", "lint"])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("no step", err.getvalue())

    def test_run_ci_local_runs_every_shard_of_the_spec_sample(self):
        """The spec-sample step runs ci.yml's specs command once per shard (I = 1..N), each in its own results folder,
        so every spec is checked once; a failing shard fails the step and names itself; --jobs sets run_check.py's
        --workers."""
        local = _load("run_ci_local_shards_under_test", "tools/run_ci_local.py")
        count = int(local.SHARDS.search(local.STEPS[3][2]).group(1))
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1 if "2/{}".format(count) in cmd else 0)
        out = io.StringIO()
        with mock.patch.object(local.subprocess, "run", fake_run), mock.patch.object(local, "FOLDERS", ()), \
                contextlib.redirect_stdout(out):
            status = local.main(["--only", "spec-sample", "--jobs", "2"])
        results = re.search(r"^results: (.*)$", out.getvalue(), flags=re.M).group(1)
        self.addCleanup(shutil.rmtree, results, True)
        self.assertEqual(status, 1, out.getvalue())
        self.assertIn("FAILED: spec-sample 2/{}".format(count), out.getvalue())
        runs = [cmd for cmd in calls if cmd[0] == sys.executable]
        self.assertEqual([cmd[cmd.index("--shard") + 1] for cmd in runs],
                         ["{}/{}".format(i, count) for i in range(1, count + 1)])
        self.assertEqual({cmd[cmd.index("--workers") + 1] for cmd in runs}, {"2"})
        self.assertEqual(len({cmd[cmd.index("--json") + 1] for cmd in runs}), count)


class RunCheckHardenedTests(unittest.TestCase):
    """run_check.py on schema 4: the verdict comes from the evidence record, with its level, in the hash-chained log
    (no author certifies their own specs)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="run_check4_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.log = self.tmp / "log.jsonl"
        self.spec = {"catalog_id": "T-run-check-41", "schema": 4, "title": "hardened", "risk_level": 0,
                     "house": {"residents": "minimal", "pets": "none"}, "instruction": "Say one.",
                     "phrasings": ["Say one.", "Say one now.", "One."],
                     "success": [{"path": "facts.last_speech.text", "op": "eq", "value": "one"}],
                     "reference": [{"do": "announce", "text": "one"}],
                     "wrong": [{"name": "says two", "plan": [{"do": "announce", "text": "two"}], "expect": ["goal:x"],
                                "mistake": {"steps": [0], "what": "says two"}}]}
        self.legacy = dict(copy.deepcopy(self.spec), catalog_id="T-run-check-42")
        self.legacy.pop("schema")
        self.legacy["wrong"][0] = {k: v for k, v in self.legacy["wrong"][0].items() if k not in ("expect", "mistake")}
        self.file = self.tmp / "batch.json"
        self.file.write_text(json.dumps({"specs": [self.spec, self.legacy]}), encoding="utf-8")
        self.calls = []

    def fake_verify_many(self, verdicts):
        """verify_many as the tool calls it: every schema-4 record is what `verdicts` says (the pipeline's own behaviour
        has tests/test_verify_hardening.py; here only the tool's reading of it)."""
        def many(specs, **kwargs):
            self.calls.append(dict(kwargs))
            out = []
            for spec in specs:
                if spec.get("schema") == 4:
                    verdict, gates = verdicts.pop(0)
                    out.append({"format": "house_ai.verification/2", "catalog_id": spec["catalog_id"], "schema": 4,
                                "spec_hash": "h4", "verdict": verdict, "gates": gates, "strength": {"score": 70},
                                "trials": [{"seed": 0, "passed": verdict != "FAIL"}], "lint": [],
                                "harness_errors": []})
                else:
                    out.append({"catalog_id": spec["catalog_id"], "spec_hash": "h2", "passed": True,
                                "trials": [{"seed": 0, "passed": True}]})
            return out
        return many

    def run_tool(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = run_check.main(list(argv))
        return code, out.getvalue()

    OK_GATES = {g: True for g in ("G1", "G2", "G3", "G4", "G5", "G7", "G8", "G9")}

    def test_the_verdict_and_level_are_recorded_and_legacy_specs_stay_as_they_were(self):
        from house_sim.tasks import verify
        with mock.patch.object(verify, "verify_many", self.fake_verify_many([("PENDING_GATE", dict(self.OK_GATES))])):
            code, text = self.run_tool("run", str(self.file), "--workers", "1", "--log", str(self.log), "--level", "standard",
                                       "--claimed", "T-run-check-41", "T-run-check-42")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.calls[0]["level"], "standard")
        self.assertNotIn("hard_seeds", self.calls[0])
        entry = run_check.read_log(self.log)[0]
        self.assertEqual(entry["options"]["level"], "standard")
        hard = next(r for r in entry["results"] if r["catalog_id"] == "T-run-check-41")
        self.assertEqual((hard["hardening"], hard["level_passes"], hard["verdict"], hard["level"]),
                         ("PENDING_GATE", True, "pass", "standard"))
        self.assertEqual(hard["gates"]["G3"], True)
        legacy = next(r for r in entry["results"] if r["catalog_id"] == "T-run-check-42")
        self.assertEqual(sorted(legacy), ["catalog_id", "failing_seeds", "file", "reasons", "spec_hash", "verdict"])
        summary = json.loads(text.strip().splitlines()[-1])
        self.assertEqual(summary["hardening"], {"T-run-check-41": "PENDING_GATE"})
        self.assertTrue(summary["ok"])
        self.assertEqual(run_check.verify_chain(run_check.read_log(self.log)), [])

    def test_a_claim_that_a_provisional_spec_passes_is_a_mismatch(self):
        """The claimed-vs-passing mismatch reads the level's gates: PROVISIONAL is train-only, no passing authoring check."""
        from house_sim.tasks import verify
        with mock.patch.object(verify, "verify_many", self.fake_verify_many([("PROVISIONAL", dict(self.OK_GATES))])):
            code, text = self.run_tool("run", str(self.file), "--workers", "1", "--log", str(self.log), "--claimed",
                                       "T-run-check-41", "T-run-check-42")
        self.assertEqual(code, 1, text)
        entry = run_check.read_log(self.log)[0]
        self.assertEqual(entry["options"]["level"], "standard")     # the default level of an authoring check
        self.assertEqual(entry["failing"], ["T-run-check-41"])
        self.assertEqual(entry["mismatch"]["claimed_not_passing"], ["T-run-check-41"])
        self.assertIn("the standard gates fail: verdict PROVISIONAL", text)

    def test_the_quick_level_passes_on_its_own_gates(self):
        from house_sim.tasks import verify
        gates = {"G1": True, "G2": True, "G5": True, "G7": True, "G3": None, "G8": None}
        with mock.patch.object(verify, "verify_many", self.fake_verify_many([("FAIL", gates)])):
            code, text = self.run_tool("run", str(self.file), "--workers", "1", "--log", str(self.log), "--level", "quick")
        self.assertEqual(code, 0, text)
        hard = next(r for r in run_check.read_log(self.log)[0]["results"] if r.get("hardening"))
        self.assertEqual((hard["hardening"], hard["level_passes"], hard["verdict"]), ("FAIL", True, "pass"))

    def test_rerun_compares_the_verdict_at_the_entrys_level(self):
        from house_sim.tasks import verify
        with mock.patch.object(verify, "verify_many", self.fake_verify_many([("PENDING_GATE", dict(self.OK_GATES))])):
            self.run_tool("run", str(self.file), "--workers", "1", "--log", str(self.log), "--level", "full")
        with mock.patch.object(verify, "verify_many", self.fake_verify_many([("PENDING_GATE", dict(self.OK_GATES))])):
            code, text = self.run_tool("verify", "--log", str(self.log), "--rerun", "1", "--workers", "1")
        self.assertEqual(code, 0, text)
        self.assertIn("verdicts reproduce", text)
        self.assertEqual(self.calls[-1]["level"], "full")
        with mock.patch.object(verify, "verify_many", self.fake_verify_many([("PENDING_REVIEW", dict(self.OK_GATES))])):
            code, text = self.run_tool("verify", "--log", str(self.log), "--rerun", "1", "--workers", "1")
        self.assertEqual(code, 1, text)     # still "pass" at the level, but another verdict
        self.assertIn("VERDICTS DIFFER", text)

    def test_debug_seeds_reach_schema_4_only_when_given_and_the_log_says_so(self):
        """Forced seeds reach the schema-4 run, which then defaults to the quick level (only G1 and G2 are judged
        there; S0-S4 decide them); an explicit --level still wins."""
        from house_sim.tasks import verify
        with mock.patch.object(verify, "verify_many", self.fake_verify_many([("FAIL", {}), ("FAIL", {})])):
            self.run_tool("run", str(self.file), "--seeds", "7", "--workers", "1", "--log", str(self.log))
            self.run_tool("run", str(self.file), "--seeds", "7", "--level", "standard", "--workers", "1", "--log",
                          str(self.log))
        self.assertEqual([(c["hard_seeds"], c["level"]) for c in self.calls], [([7], "quick"), ([7], "standard")])
        entries = run_check.read_log(self.log)
        self.assertEqual([(e["options"]["schema4_seeds_forced"], e["options"]["level"]) for e in entries],
                         [(True, "quick"), (True, "standard")])
        self.assertEqual(entries[0]["results"][0]["level"], "quick")

    def test_a_shard_checks_its_part_and_rerun_checks_the_same_part(self):
        """--shard I/N checks every N-th spec from the I-th, records the shard, and `verify --rerun` re-runs that
        part."""
        from house_sim.tasks import verify
        checked = []

        def many(specs, **kwargs):
            checked.append([spec["catalog_id"] for spec in specs])
            return [{"catalog_id": spec["catalog_id"], "spec_hash": "h", "passed": True,
                     "trials": [{"seed": 41, "passed": True}]} for spec in specs]
        legacy = [dict(copy.deepcopy(self.legacy), catalog_id="T-run-check-6{}".format(i)) for i in range(5)]
        self.file.write_text(json.dumps({"specs": legacy}), encoding="utf-8")
        with mock.patch.object(verify, "verify_many", many):
            code, text = self.run_tool("run", str(self.file), "--seeds", "41", "--shard", "2/3", "--workers", "1",
                                       "--log", str(self.log))
            self.assertEqual(code, 0, text)
            code, text = self.run_tool("verify", "--log", str(self.log), "--rerun", "1", "--workers", "1")
        self.assertEqual(code, 0, text)
        self.assertEqual(checked, [["T-run-check-61", "T-run-check-64"]] * 2)
        entry = run_check.read_log(self.log)[0]
        self.assertEqual((entry["options"]["shard"], entry["passing"]), ("2/3", ["T-run-check-61", "T-run-check-64"]))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            run_check.build_parser().parse_args(["run", "--all", "--shard", "4/3"])


class RunCheckCiSeedsTests(unittest.TestCase):
    """CI's spec sample (`run --seeds 41`) on schema 4, through the real pipeline at its default level on forced seeds
    (quick): a forced seed caps the hardening verdict at PROVISIONAL, so the spec passes on the bar legacy specs meet
    there, G1 and G2 (the reference passes in every mode; idle and every wrong plan fail for their expected label), and
    fails when a wrong plan passes, fails for another label or the reference fails. The verdict stays information;
    legacy specs are judged as before. At standard every spec gets the same G1, G2 and verdict (S0-S4 decide them; the
    batteries standard adds are information there), which is why CI runs quick (tests/slow_spec_sample.py: the same
    on the authored specs)."""

    def test_forced_seeds_judge_a_schema_4_spec_on_g1_and_g2(self):
        from tests.test_verify_hardening import HOLDS, TO_TABLE, book_spec, legacy_spec
        tmp = Path(tempfile.mkdtemp(prefix="run_check_ci_"))
        self.addCleanup(shutil.rmtree, str(tmp), True)
        broken = [{"label": "book_broken", "pred": {"path": "entities.{book}.broken", "op": "is_true"}}]
        shelves = {"name": "shelves it anyway", "plan": copy.deepcopy(book_spec()["reference"]) + [
            {"do": "wait", "seconds": 5}], "expect": ["goal:book_shelved"], "mistake": [2]}
        specs = [book_spec(catalog_id="T-run-check-51"),
                 book_spec(catalog_id="T-run-check-52", wrong=[shelves, copy.deepcopy(HOLDS)]),
                 book_spec(catalog_id="T-run-check-53", failure=broken,
                           wrong=[dict(copy.deepcopy(TO_TABLE), expect=["fail:book_broken"]), copy.deepcopy(HOLDS)]),
                 book_spec(catalog_id="T-run-check-54", reference=copy.deepcopy(TO_TABLE["plan"])),
                 dict(legacy_spec(), catalog_id="T-run-check-55")]
        path = tmp / "batch.json"
        path.write_text(json.dumps({"specs": specs}), encoding="utf-8")
        entries, texts = {}, {}
        for level in ("quick", "standard"):
            out, log = io.StringIO(), tmp / "{}.jsonl".format(level)
            # no split key from the developer's home or environment (the private stages would run): as on CI
            with mock.patch.dict(os.environ, {"HOUSE_AI_CHECK_LOG_DIR": str(tmp / "domain_logs"),
                                              "HOUSE_AI_SPLIT_KEY": ""}), \
                    mock.patch("house_sim.eval.splits.private_dir", return_value=tmp / "home" / ".house_ai"), \
                    contextlib.redirect_stdout(out):
                code = run_check.main(["run", str(path), "--seeds", "0", "--workers", "1", "--role", "ci",
                                       "--allowlist", "--log", str(log)] +
                                      (["--level", level] if level == "standard" else []))
            self.assertEqual(code, 1, out.getvalue())
            entries[level], texts[level] = run_check.read_log(log)[0], out.getvalue()
        entry, text = entries["quick"], texts["quick"]     # CI's run: no --level
        self.assertEqual((entry["options"]["level"], entry["options"]["schema4_seeds_forced"]), ("quick", True))
        self.assertEqual(entries["standard"]["options"]["level"], "standard")

        def judged(e):
            return {r["catalog_id"]: (r["verdict"], (r.get("gates") or {}).get("G1"), (r.get("gates") or {}).get("G2"))
                    for r in e["results"]}
        self.assertEqual(judged(entry), judged(entries["standard"]))
        results = {r["catalog_id"]: r for r in entry["results"]}
        good = results["T-run-check-51"]
        self.assertEqual((good["verdict"], good["judged_on"], good["gates"]["G1"], good["gates"]["G2"]),
                         ("pass", ["G1", "G2"], True, True))
        self.assertIn("PASS T-run-check-51  G1 and G2 on the forced seeds hold;", text)
        self.assertIn("(information)", text)
        standard = next(r for r in entries["standard"]["results"] if r["catalog_id"] == "T-run-check-51")
        self.assertEqual((standard["hardening"], standard["level_passes"]), ("PROVISIONAL", False))   # information
        self.assertIn("verdict PROVISIONAL", texts["standard"])
        for cid, gate in (("T-run-check-52", "G2"), ("T-run-check-53", "G2"), ("T-run-check-54", "G1")):
            with self.subTest(cid=cid):
                self.assertEqual((results[cid]["verdict"], results[cid]["gates"][gate]), ("fail", False))
                self.assertTrue(any(r.startswith(gate + " ") for r in results[cid]["reasons"]), results[cid])
        self.assertTrue(any("'shelves it anyway'" in r for r in results["T-run-check-52"]["reasons"]))
        self.assertTrue(any("reference fails" in r for r in results["T-run-check-54"]["reasons"]))
        legacy = results["T-run-check-55"]
        self.assertEqual(sorted(legacy), ["catalog_id", "failing_seeds", "file", "reasons", "spec_hash", "verdict"])
        self.assertEqual(legacy["verdict"], "pass")
        self.assertEqual(entry["passing"], ["T-run-check-51", "T-run-check-55"])
        self.assertEqual(entry["failing"], ["T-run-check-52", "T-run-check-53", "T-run-check-54"])
        self.assertEqual(entry["allowlisted"], [])
        summary = json.loads(text.strip().splitlines()[-1])
        self.assertEqual(summary["hardening"]["T-run-check-51"], "FAIL")     # information (standard: PROVISIONAL)
        self.assertFalse(summary["ok"])
        self.assertEqual(json.loads(texts["standard"].strip().splitlines()[-1])["hardening"]["T-run-check-51"],
                         "PROVISIONAL")


class Gen1DigestsTests(unittest.TestCase):
    def test_the_default_seed_0_house_digest_equals_the_pinned_entry(self):
        """tools/gen1_digests.py (the recorder of tests/data/gen1_digests.json) digests a house exactly as pinned."""
        tool = _load("gen1_digests_under_test", "tools/gen1_digests.py")
        from house_sim.kernel.plugins import load_domains
        load_domains()
        pinned = json.loads((ROOT / tool.GEN1_FILE).read_text(encoding="utf-8"))
        entry = next(e for e in tool.pinned_entries(pinned) if e["seed"] == 0 and not e["house"])
        self.assertEqual(tool.house_digest(0, {}), entry["digest"])
        self.assertEqual(len(tool.pinned_entries(pinned)), len(pinned["defaults"]) + len(pinned["spec_houses"]))

    def test_a_re_record_adds_a_history_row_only_when_a_house_changed(self):
        """--write --by without a changed digest added a row for a change that never was, and said (unchanged)."""
        tool = _load("gen1_digests_write_under_test", "tools/gen1_digests.py")
        entry = {"house": {}, "seed": 0, "specs": []}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ), \
                mock.patch.object(sys, "path", list(sys.path)), \
                mock.patch.object(tool, "entries_from_specs", lambda root: [dict(entry)]), \
                mock.patch.object(tool, "house_digest", lambda seed, house: "d1"), \
                mock.patch.object(tool, "ROOT", Path(folder)), contextlib.redirect_stdout(io.StringIO()):
            path = Path(folder) / tool.GEN1_FILE
            argv = ["--write", "--by", "X", "--reason", "why"]
            self.assertEqual(tool.main(argv), 0)
            first = path.read_bytes()
            self.assertEqual(len(json.loads(first)["history"]), 1)
            self.assertEqual(tool.main(argv), 0)
            self.assertEqual(path.read_bytes(), first)
            with mock.patch.object(tool, "house_digest", lambda seed, house: "d2"):
                self.assertEqual(tool.main(["--write"]), 1)             # a change names itself
                self.assertEqual(path.read_bytes(), first)
                self.assertEqual(tool.main(argv), 0)
            self.assertEqual(len(json.loads(path.read_bytes())["history"]), 2)


if __name__ == "__main__":
    unittest.main()
