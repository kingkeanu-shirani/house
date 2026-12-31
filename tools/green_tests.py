"""Run every tests/test_*.py normally and with HOUSE_SIM_STRICT=1 (parallel), summarise results.

usage: python tools/green_tests.py [jobs] [pattern] [--modes normal,strict] [--tests-dir DIR] [--json OUT]
                                   [--registry FILE|committed|none]
       python tools/green_tests.py --perf [pattern] [--attempts N] [--modes normal,strict] [--tests-dir DIR]
                                   [--json OUT]
       python tools/green_tests.py _unittest OUT TARGET ...      (the worker: one run, outcomes written to OUT)

One process per file and mode (HOUSE_SIM_DOMAINS unset), through this script's `_unittest` worker (the report and exit
status of `python -m unittest`, plus every test's outcome). The summary goes to stdout and the per-file results to
results/green_tests.json (git-ignored; or --json OUT). Exit status: 0 when every run passes, 1 when any fails (CI reads
it), 2 when no test file matches.

Wall-clock bounds are not part of the correctness verdict (phase-1 red team, K-GATE2), but their bodies are part of the
correctness suite (phase-1 close-out, K-GATE3; tools/wallclock.py): the parallel runs set
HOUSE_SIM_PERF_TESTS=0 (an explicit value in the caller's environment is kept) and the worker runs every perf-marked
test relaxed -- its body runs, its timing cannot fail (a counting clock, or the wall_clock_bound helper recording
instead of asserting). A run fails when a perf-marked test still skips its body ("wall-clock bound off") without the
registry's dated exception, and the whole run fails when a test file of the project carries a perf mark the committed
registry (tests/data/perf_tests.json; --registry) does not list, a perf mark that reads the switch
outside its own guard (wallclock.mark_problems), or the committed registry lists a bound without a mark in the tree.
Every correctness run is a full-domain run, and with HOUSE_SIM_PERF_TESTS=0 it also fails on any other skip or expected
failure whose reason does not start with one of ENVIRONMENT_SKIPS (HUMAN_REVIEW 1.4): a guard that starts firing there
hides a failure. Workers never read a bytecode file of the tree (PYTHONPYCACHEPREFIX, a fresh folder per run:
closeout_REV 3, a planted unchecked-hash .pyc replaced the code every check ran). Every worker gets, as in CI
(tools/run_ci_local.py), a throwaway HOME / USERPROFILE of the run (throwaway_home, removed at exit) and
HOUSE_AI_FORBID_NETWORK=1, without the caller's HOUSE_AI_SPLIT_KEY, HOMEDRIVE or HOMEPATH: the split key in
~/.house_ai is never read. `--perf` is the perf job: the bounds
alone, one process at a time, HOUSE_SIM_PERF_TESTS=1, each bound passing when one of --attempts runs (default 3)
meets it -- the tolerance for a machine that is busy for a moment. On a slower machine HOUSE_SIM_PERF_HEADROOM=h (1 to
4; CI's perf job: 2) puts every absolute or difference limit in effect at h times its value (wallclock.slow_clocks; a
ratio of two timings is unchanged); only --perf reads it, prints it and records it in its --json rows, and no other run
passes it on to a worker.
"""
import argparse
import atexit
import concurrent.futures as cf
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
PERF_ENV = "HOUSE_SIM_PERF_TESTS"
ATTEMPTS = 3
_WALLCLOCK = []
# The only skips a full-domain correctness run passes with: the machine lacks what the test needs. Matched on the
# start of the skip reason (test_setup_random appends git's error to its own); a new entry needs a review of why the
# environment, not the code, decides it.
ENVIRONMENT_SKIPS = (
    "Linux /proc only",                          # test_benchmark_tool, off Linux
    "setuptools not installed",                  # test_eval_splits: not shipped with Python 3.12+
    "git is not available",                      # test_ci_tools, test_ledger
    "not a git work tree",                       # test_ledger, test_setup_random: a copy of the tree without git
    "git check-ignore unavailable",              # test_setup_random
    "no bash (",                                 # test_eval_leaderboard: no Git Bash or Unix shell
    "PEP 701 f-strings only tokenize on 3.12+",  # test_py39_lint, on Python 3.9 to 3.11
    "needs mujoco (",                            # test_physics_addon: the optional add-on's engine (CI installs none)
    "mujoco is installed",                       # test_physics_addon: its no-engine test, where the engine is installed
)


def wallclock():
    """tools/wallclock.py (perf marks, the registry, the relax plan), loaded once from beside this script."""
    if not _WALLCLOCK:
        spec = importlib.util.spec_from_file_location("wallclock_for_green_tests", os.path.join(HERE, "wallclock.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _WALLCLOCK.append(module)
    return _WALLCLOCK[0]


def _outcomes(path, key="tests"):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data.get(key) if isinstance(data, dict) and isinstance(data.get(key), dict) else None
    except (OSError, ValueError):
        return None


_PYCACHE = []


def pycache_prefix():
    """A folder of this run for the workers' bytecode (PYTHONPYCACHEPREFIX; removed at exit): a .pyc planted in the
    tree's __pycache__ folders is never read (closeout_REV 3)."""
    if not _PYCACHE:
        folder = tempfile.mkdtemp(prefix="house_ai_pyc_")
        atexit.register(shutil.rmtree, folder, True)
        _PYCACHE.append(folder)
    return _PYCACHE[0]


_HOME = []


def throwaway_home():
    """A throwaway home folder of this run (removed at exit), as tools/run_ci_local.py gives CI's steps: its git
    config keeps line endings as committed; the caller's ~/.house_ai (the split key) and git config are never read."""
    if not _HOME:
        folder = tempfile.mkdtemp(prefix="house_ai_home_")
        with open(os.path.join(folder, ".gitconfig"), "w", encoding="utf-8", newline="\n") as f:
            f.write("[core]\n\tautocrlf = false\n")
        atexit.register(shutil.rmtree, folder, True)
        _HOME.append(folder)
    return _HOME[0]


def hermetic(env):
    """`env` made a test process's: the run's throwaway HOME / USERPROFILE, no network, no split key of the caller."""
    for name in ("HOUSE_AI_SPLIT_KEY", "HOMEDRIVE", "HOMEPATH"):
        env.pop(name, None)
    env.update(HOME=throwaway_home(), USERPROFILE=throwaway_home(), HOUSE_AI_FORBID_NETWORK="1")
    return env


def run(path, strict, cwd, plan_path=None, work=None, excused=()):
    """One correctness run of a test file through the _unittest worker. The row: file, strict, rc, ran,
    skipped, secs, outcomes (the ids of every outcome that is not "ok"), bounds_skipped (perf-marked tests that
    skipped their body without a registry exception: the run fails), skips_not_allowed ({test id: reason} of the other
    skips and expected failures outside ENVIRONMENT_SKIPS, with HOUSE_SIM_PERF_TESTS=0: the run fails) and tail."""
    env = hermetic(dict(os.environ))
    env.pop("HOUSE_SIM_DOMAINS", None)
    env.pop(wallclock().HEADROOM_ENV, None)    # only the perf job (run_perf) passes it to its workers
    env["PYTHONPYCACHEPREFIX"] = pycache_prefix()
    env.setdefault(PERF_ENV, "0")          # the correctness suite: wall-clock bounds run relaxed, asserted in --perf
    if plan_path:
        env[wallclock().PLAN_ENV] = plan_path
    if strict:
        env["HOUSE_SIM_STRICT"] = "1"
    else:
        env.pop("HOUSE_SIM_STRICT", None)
    work = work or tempfile.gettempdir()
    out_json = os.path.join(work, "{}_{}.json".format(os.path.basename(path)[:-3], "strict" if strict else "normal"))
    try:
        os.remove(out_json)
    except OSError:
        pass
    t = time.time()
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "_unittest", out_json,
                        os.path.relpath(path, cwd)], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    out = p.stderr + p.stdout
    # the counts of this run's own report: the last "Ran N tests" and verdict line of stderr (a test's own output may
    # quote another run's report before them)
    ran = re.findall(r"^Ran (\d+) tests?", p.stderr, re.M)
    verdict = re.findall(r"^(?:OK|FAILED)\b.*$", p.stderr, re.M)
    s = re.search(r"skipped=(\d+)", verdict[-1]) if verdict else None
    outcomes = _outcomes(out_json) or {}
    quiet = {}
    for tid, outcome in sorted(outcomes.items()):
        if outcome != "ok":
            quiet.setdefault(outcome, []).append(tid)
    skipped_bounds = [tid for tid in quiet.get("perf", []) if tid not in excused]
    rc = p.returncode
    if not rc and (_outcomes(out_json) is None or {"fail", "error", "xpass"} & set(quiet)):
        rc = 3                             # os._exit(0) in a test, sys.exit(0) in the module, os._exit at exit
        out += "\nthe process ended with exit status 0, but not as a passed run: {}\n".format(
            "it left no outcomes" if not outcomes else "a test failed")
    if skipped_bounds and not rc:
        rc = 3                             # a perf-marked test that never ran its body is no pass (K-GATE3)
        out += "\nperf-marked test(s) skipped their body in a correctness run (no registry exception): {}\n".format(
            ", ".join(skipped_bounds))
    reasons = _outcomes(out_json, "skips") or {}
    not_allowed = {}
    if env[PERF_ENV] == "0":
        not_allowed = {tid: reasons.get(tid, "expected failure")
                       for tid in quiet.get("skip", []) + quiet.get("xfail", [])
                       if not reasons.get(tid, "").startswith(ENVIRONMENT_SKIPS)}
    if not_allowed:
        rc = rc or 3
        out += "\ntest(s) skipped or expected to fail in a full-domain run, for a reason outside ENVIRONMENT_SKIPS " \
               "(tools/green_tests.py): {}\n".format("; ".join("{} ({})".format(tid, why)
                                                              for tid, why in sorted(not_allowed.items())))
    return {"file": os.path.basename(path), "strict": strict, "rc": rc, "ran": int(ran[-1]) if ran else 0,
            "skipped": int(s.group(1)) if s else 0, "secs": round(time.time() - t, 1), "outcomes": quiet,
            "bounds_skipped": skipped_bounds, "skips_not_allowed": not_allowed, "tail": "" if rc == 0 else out[-3000:]}


def worker_unittest(out_path, *targets):
    """Run test targets exactly as `python -m unittest <target> ...` does (the same report on stderr, exit status 0 /
    1, and 5 when no test ran) and write every test's outcome to out_path: {"tests": {test id: "ok" | "skip" | "perf"
    | "xfail" | "xpass" | "fail" | "error"}, "skips": {test id: skip reason}, "ran"} (FIX2: exit codes alone let a
    failing test skipped with @unittest.skip, or a deleted test file, pass). "perf" is a test skipped with the
    wall-clock bound's message (wallclock.SKIP_REASON): it never ran its body. Returns the exit status.

    In a correctness run (HOUSE_SIM_PERF_TESTS=0) every perf-marked test runs relaxed (wallclock.relax: its body runs,
    its timing cannot fail), following the plan the caller wrote to HOUSE_SIM_PERF_PLAN ({test id: "count" | "helper" |
    "skip"}); without one, every perf mark of the target files is relaxed (none keeps its skip). In the perf job
    (HOUSE_SIM_PERF_TESTS=1, run_perf) with HOUSE_SIM_PERF_HEADROOM above 1 the clocks run that many times slow."""
    import unittest
    sys.path[:] = [p for p in sys.path if p and os.path.realpath(p) != os.path.realpath(HERE)]
    sys.path.insert(0, os.getcwd())          # like `python -m unittest`: the project (cwd) first, not this folder
    outcomes, reasons = {}, {}
    plan, undo = {}, {}
    if os.environ.get(PERF_ENV) == "0":
        # every perf mark of the target files is relaxed; the caller's plan decides their modes (its "skip" entries:
        # the registry's exceptions), so a mark the plan does not list (a test folder it did not scan) is relaxed too
        wc = wallclock()
        plan = wc.perf_plan(wc.flat_marks(wc.perf_marks(wc.target_files(targets, os.getcwd()))), {})
        if os.environ.get(wc.PLAN_ENV):
            plan.update(wc.load_plan(os.environ[wc.PLAN_ENV]))
    elif os.environ.get(PERF_ENV) == "1":
        factor = wallclock().headroom()
        os.environ.pop(wallclock().HEADROOM_ENV, None)     # a test's own child processes never inherit it
        if factor > 1.0:
            wallclock().slow_clocks(factor)

    def note(test, outcome):
        tid = test.id() if hasattr(test, "id") else str(test)
        if outcomes.get(tid) not in ("fail", "error"):
            outcomes[tid] = outcome
        return tid

    class Result(unittest.TextTestResult):
        def startTest(self, test):
            mode = plan.get(test.id()) if hasattr(test, "id") else None
            if mode:
                undo[test.id()] = wallclock().relax(test, mode)
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)
            restore = undo.pop(test.id(), None) if hasattr(test, "id") else None
            if restore:
                restore()

        def addSuccess(self, test):
            super().addSuccess(test)
            note(test, "ok")

        def addFailure(self, test, err):
            super().addFailure(test, err)
            note(test, "fail")

        def addError(self, test, err):
            super().addError(test, err)
            note(test, "error")

        def addSkip(self, test, reason):
            super().addSkip(test, reason)
            reasons[note(test, "perf" if str(reason).startswith(wallclock().SKIP_REASON) else "skip")] = str(reason)

        def addExpectedFailure(self, test, err):
            super().addExpectedFailure(test, err)
            note(test, "xfail")

        def addUnexpectedSuccess(self, test):
            super().addUnexpectedSuccess(test)
            note(test, "xpass")

        def addSubTest(self, test, subtest, err):
            super().addSubTest(test, subtest, err)
            if err is not None:
                note(test, "fail" if issubclass(err[0], test.failureException) else "error")

    class Runner(unittest.TextTestRunner):
        resultclass = Result

    program = unittest.main(module=None, argv=["python -m unittest"] + list(targets), testRunner=Runner, exit=False)
    result = program.result
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"tests": dict(sorted(outcomes.items())), "skips": reasons, "ran": result.testsRun}, f, indent=1,
                  sort_keys=True)
        f.write("\n")
    if result.testsRun == 0 and not result.skipped:
        return 5
    return 0 if result.wasSuccessful() else 1


def perf_tests(files):
    """{file name: [test ids]} of the wall-clock bounds of test files: test methods of a TestCase class whose body
    reads HOUSE_SIM_PERF_TESTS (the legacy guard) or calls wallclock.wall_clock_bound. Ids are "<tests folder>.
    <module>.<Class>.<method>"."""
    return {name: sorted(marks) for name, marks in wallclock().perf_marks(files).items()}


def run_perf(ids_by_file, modes, attempts, cwd, work, base_env=None, timeout=1800, headroom=1.0):
    """The perf job: every bound of `ids_by_file` ({file name: [test ids]}) alone, one process per file and mode at
    a time (HOUSE_SIM_PERF_TESTS=1; strict mode with HOUSE_SIM_STRICT=1), through the _unittest worker
    (per-test outcomes); the bounds that did not pass are run again, up to `attempts` runs in all. A bound passes when
    one run meets it (ok, or skipped for a reason of its own). `headroom` above 1 puts every absolute or difference
    limit in effect at that many times its value (the worker's slow clocks; a ratio of two timings is unchanged; the
    caller's HOUSE_SIM_PERF_HEADROOM is never passed on). Returns one row per file and mode: {"file", "mode", "ids",
    "failed" (every attempt failed), "attempts" {id: runs}, "secs", "tail" (the last failing run's report)}."""
    os.makedirs(work, exist_ok=True)
    rows = []
    script = os.path.abspath(__file__)
    for name in sorted(ids_by_file):
        ids = sorted(set(ids_by_file[name]))
        for mode in modes:
            env = hermetic(dict(base_env if base_env is not None else os.environ))
            env.pop("HOUSE_SIM_DOMAINS", None)
            env.pop(wallclock().PLAN_ENV, None)
            env.pop(wallclock().HEADROOM_ENV, None)
            if headroom > 1.0:
                env[wallclock().HEADROOM_ENV] = repr(headroom)
            env["PYTHONPYCACHEPREFIX"] = pycache_prefix()
            env[PERF_ENV] = "1"
            if mode == "strict":
                env["HOUSE_SIM_STRICT"] = "1"
            else:
                env.pop("HOUSE_SIM_STRICT", None)
            remaining, used, tail_text = list(ids), {}, ""
            start = time.time()
            for attempt in range(1, max(1, attempts) + 1):
                if not remaining:
                    break
                out = os.path.join(work, "perf_{}_{}_{}.json".format(name[:-3], mode, attempt))
                try:
                    os.remove(out)
                except OSError:
                    pass
                try:
                    proc = subprocess.run([sys.executable, script, "_unittest", out] + remaining, cwd=cwd, env=env,
                                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                                          timeout=timeout)
                    report = proc.stderr + proc.stdout
                except subprocess.TimeoutExpired:
                    report = "TIMEOUT after {} s".format(timeout)
                outcomes = _outcomes(out) or {}
                for tid in remaining:
                    used[tid] = attempt
                done = {t for t in remaining if outcomes.get(t) in ("ok", "skip", "xfail")}
                if len(done) < len(remaining):
                    tail_text = report[-2000:]
                remaining = [t for t in remaining if t not in done]
            rows.append({"file": name, "mode": mode, "ids": ids, "failed": sorted(remaining), "attempts": used,
                         "secs": round(time.time() - start, 1), "tail": tail_text if remaining else ""})
    return rows


def main_perf(args, files, modes, cwd):
    try:
        factor = wallclock().headroom()
    except ValueError as exc:
        print(exc)
        return 2
    headroom_note = "headroom 1: every limit as written"
    if factor > 1.0:
        headroom_note = "headroom {0:g} ({1}): every absolute or difference limit in effect x{0:g} (a ratio of two " \
                        "timings is unchanged); a time in a failure below is the measured time / {0:g}".format(
                            factor, wallclock().HEADROOM_ENV)
    print(headroom_note)
    bounds = perf_tests(files)
    if not bounds:
        print("no wall-clock bounds in the matching test files")
        return 0
    work = tempfile.mkdtemp(prefix="green_tests_perf_")
    try:
        rows = run_perf(bounds, modes, args.attempts, cwd, work, headroom=factor)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    failed = [(r["file"], r["mode"], t) for r in rows for t in r["failed"]]
    for r in rows:
        retried = sum(1 for n in r["attempts"].values() if n > 1)
        print("{:4} {:32} {:6} bounds={:3} retried={:2} failed={:2} {:6}s".format(
            "FAIL" if r["failed"] else "ok", r["file"], r["mode"], len(r["ids"]), retried, len(r["failed"]), r["secs"]))
    print("TOTAL wall-clock bounds: {} x {} mode(s), best of {} attempt(s) alone, {}: {} failing".format(
        sum(len(v) for v in bounds.values()), len(modes), args.attempts, headroom_note, len(failed)))
    for file, mode, tid in failed:
        print("  FAIL {} ({})".format(tid, mode))
    for r in rows:
        if r["failed"]:
            print("=" * 30, r["file"], r["mode"])
            print(r["tail"][-1500:])
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump([dict(r, headroom=factor) for r in rows], f, indent=1)
    return 1 if failed else 0


def bound_problems(files, registry, tests_dir):
    """{test id: why} a correctness run fails on beyond the unregistered marks: perf marks that read the switch outside
    their own guard, and bounds the registry lists without a mark in the tree (only for the project's own tests folder
    or an explicit registry)."""
    wc = wallclock()
    marks = wc.flat_marks(wc.perf_marks(files))
    out = wc.mark_problems(marks)
    if registry is None:
        registry = "committed" if os.path.abspath(tests_dir) == os.path.join(ROOT, "tests") else "none"
    if registry != "none":
        if registry == "committed":
            data = wc.committed_registry(ROOT)[0]
        else:
            try:
                with open(registry, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = None
        for tid in wc.registered_without_mark(marks, wc.registry_entries(data)["bounds"]):
            out[tid] = "registered, but no perf mark in the tree (its guard and timing assertions were removed)"
    return out


def bound_policy(files, registry, tests_dir):
    """(plan, excused ids, unregistered ids, note) of the correctness runs: the perf marks of `files`, the registry
    (--registry: "committed" -- the project's committed registry, the default for the project's own tests folder --,
    "none", or a registry file) and the relax plan the worker follows (wallclock.perf_plan)."""
    wc = wallclock()
    marks = wc.flat_marks(wc.perf_marks(files))
    if registry is None:
        registry = "committed" if os.path.abspath(tests_dir) == os.path.join(ROOT, "tests") else "none"
    if registry == "none":
        return wc.perf_plan(marks, {}), set(), [], "no registry (--registry none)"
    if registry == "committed":
        data, note = wc.committed_registry(ROOT)
    else:
        try:
            with open(registry, encoding="utf-8") as f:
                data, note = json.load(f), "registry file " + registry
        except (OSError, ValueError) as exc:
            data, note = None, "unreadable registry {} ({})".format(registry, exc)
    bounds = wc.registry_entries(data)["bounds"]
    plan = wc.perf_plan(marks, bounds)
    return plan, {t for t, m in plan.items() if m == "skip"}, wc.unregistered(marks, bounds), note


def main(argv):
    if argv[:1] == ["_unittest"]:
        return worker_unittest(argv[1], *argv[2:])
    p = argparse.ArgumentParser(description="every test file, normal and strict, in parallel")
    p.add_argument("positional", nargs="*", metavar="[jobs] [pattern]",
                   help="parallel processes (default 6; the perf job runs one at a time) and a file pattern "
                        "(default test_*.py)")
    p.add_argument("--modes", default="normal,strict", help="comma list of normal,strict")
    p.add_argument("--tests-dir", help="folder of the test files (default: <root>/tests); run from its parent")
    p.add_argument("--json", help="results file (default: results/green_tests.json; --perf: none)")
    p.add_argument("--perf", action="store_true", help="the perf job: only the wall-clock bounds, alone, with retries")
    p.add_argument("--attempts", type=int, default=ATTEMPTS, help="--perf: runs per bound before it fails (default 3)")
    p.add_argument("--registry", help="the wall-clock bound registry: 'committed' (default for the project's tests "
                                      "folder), 'none' (default elsewhere) or a registry file")
    args = p.parse_args(argv)
    args.jobs, args.pattern = 6, "test_*.py"
    rest = list(args.positional)
    if rest and rest[0].isdigit():
        args.jobs = int(rest.pop(0))
    if rest:
        args.pattern = rest.pop(0)
    if rest:
        p.error("unexpected arguments: " + " ".join(rest))
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    if not modes or any(m not in ("normal", "strict") for m in modes):
        print("--modes takes normal and/or strict")
        return 2
    tests_dir = os.path.abspath(args.tests_dir) if args.tests_dir else os.path.join(ROOT, "tests")
    cwd = os.path.dirname(tests_dir)
    files = sorted(glob.glob(os.path.join(tests_dir, args.pattern)))
    if not files:
        print("no test files match {} in {}".format(args.pattern, tests_dir))
        return 2
    if args.perf:
        return main_perf(args, files, modes, cwd)
    if wallclock().HEADROOM_ENV in os.environ:
        print("{} ignored: only --perf reads it, and these runs do not pass it on".format(wallclock().HEADROOM_ENV))
    # the registry and the plan cover every test file of the folder (an unregistered mark fails the run whatever
    # pattern selected the files)
    every_file = sorted(glob.glob(os.path.join(tests_dir, "test_*.py")))
    plan, excused, unregistered, note = bound_policy(every_file, args.registry, tests_dir)
    problems = bound_problems(every_file, args.registry, tests_dir)
    work = tempfile.mkdtemp(prefix="green_tests_")
    try:
        plan_path = os.path.join(work, "perf_plan.json")
        with open(plan_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(plan, f, indent=1, sort_keys=True)
        runs = [(f, m == "strict") for f in files for m in modes]
        with cf.ThreadPoolExecutor(max(1, args.jobs)) as ex:
            results = list(ex.map(lambda a: run(a[0], a[1], cwd, plan_path, work, excused), runs))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    bad = [r for r in results if r["rc"]]
    for r in results:
        print("{:4} {:32} strict={!s:5} ran={:4} {:6}s".format("FAIL" if r["rc"] else "ok", r["file"], r["strict"],
                                                              r["ran"], r["secs"]))
    normal = [r for r in results if not r["strict"]] or results
    print("TOTAL tests ({} run):".format("normal" if any(not r["strict"] for r in results) else "strict"),
          sum(r["ran"] for r in normal), "failures:", len(bad))
    if os.environ.get(PERF_ENV, "0") == "0":
        print("wall-clock bounds relaxed in these runs ({}=0: bodies run, timing not asserted): {} bound(s), {} with a "
              "registry skip exception; assert them alone with --perf (registry: {})".format(
                  PERF_ENV, len(plan), len(excused), note))
    if unregistered:
        print("UNREGISTERED wall-clock bound(s) (a perf mark the registry {} does not list; register it there, "
              "reviewed): {}".format(wallclock().REGISTRY, ", ".join(unregistered)))
    for tid, why in sorted(problems.items()):
        print("WALL-CLOCK BOUND PROBLEM {}: {}".format(tid, why))
    out = args.json or os.path.join(ROOT, "results", "green_tests.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(results, f, indent=1)
    for r in bad:
        print("=" * 30, r["file"], "strict" if r["strict"] else "normal")
        print(r["tail"][-1500:])
    return 1 if bad or unregistered or problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
