"""Run on this machine what CI runs (.github/workflows/ci.yml), step by step, and say which steps failed.

usage: python tools/run_ci_local.py [--only STEP] [--skip STEP] [--jobs N]

The steps, in CI's order, are ci.yml's own `run:` lines (tests/test_ci_tools.py pins each one, with its env, against
ci.yml): lint (the Python 3.9 lint), unit-normal and unit-strict (the unit suite, one per matrix mode), spec-sample (the
specs job: every shard of the spec sample in turn, so every spec once), slow (the slow set) and perf (the wall-clock
bounds alone, best of 3, headroom 2 as in CI: `python tools/green_tests.py --perf` without HOUSE_SIM_PERF_HEADROOM
asserts every bound as written). --only and --skip take a step name and repeat; --jobs N replaces the parallel process
count of green_tests.py and run_check.py (CI: 4).

As in CI: no network (HOUSE_AI_FORBID_NETWORK=1), utf-8 output, a throwaway HOME / USERPROFILE whose git config keeps
line endings as committed (yours and ~/.house_ai are never read), no inherited HOUSE_SIM_*, HOUSE_AI_* or PYTHON*
variable (ci.yml sets only PYTHONIOENCODING and PYTHONUTF8), the two empty folders git does not carry, and every step
runs even when one before it failed. It uses the interpreter that runs it (CI runs Python 3.9 and 3.14; its perf job
3.14 only). Each step's results (CI's $RUNNER_TEMP files) and the spec sample's check logs go to a temporary folder,
printed at the end, not into the tree. One PASS / FAIL line per step with its time; exit status 1 when any step failed.
The whole run takes hours (the unit suite in two modes, the slow set, every spec on one seed).
"""
import argparse
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDERS = ("tasks/templates", "house_sim/data/actions")              # every CI job: mkdir -p
ENV = {"HOUSE_AI_FORBID_NETWORK": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}    # every CI job's env
UNIT = 'python tools/green_tests.py 4 --modes ${{ matrix.mode }} --json "$RUNNER_TEMP/green_tests.json"'
SHARDS = re.compile(r"\$\{\{ matrix\.shard \}\}/(\d+)")      # the spec sample's --shard I/N: N runs, I = 1..N
# (step, the env ci.yml adds to ENV for it, its run: line as ci.yml has it, matrix.mode), in CI's order
STEPS = (
    ("lint", {}, "python tools/py39_lint.py", None),
    ("unit-normal", {"HOUSE_SIM_PERF_TESTS": "0"}, UNIT, "normal"),
    ("unit-strict", {"HOUSE_SIM_PERF_TESTS": "0"}, UNIT, "strict"),
    ("spec-sample", {}, 'python tools/run_check.py run --all --seeds 41 --shard ${{ matrix.shard }}/4 '
                        '--workers 4 --role ci --allowlist --batch '
                        '"${{ matrix.os }}-py${{ matrix.python }}-shard${{ matrix.shard }}" '
                        '--log "$RUNNER_TEMP/check_log.jsonl" --json "$RUNNER_TEMP/check_entry.json"', None),
    ("slow", {"HOUSE_SIM_PERF_TESTS": "0"}, 'python tools/green_tests.py 4 "slow_*.py" --json '
                                            '"$RUNNER_TEMP/slow_tests.json"', None),
    ("perf", {"HOUSE_SIM_PERF_HEADROOM": "2"}, 'python tools/green_tests.py --perf --attempts 3 --json '
                                               '"$RUNNER_TEMP/perf_tests.json"', None),
)


def argv(command, mode, temp, jobs=None, shard=None):
    """The process arguments of a ci.yml run: line here: this interpreter, the matrix values (`shard`: the spec
    sample's), `temp` for $RUNNER_TEMP and `jobs` (when given) for the parallel process count of green_tests.py and
    run_check.py."""
    matrix = {"mode": mode, "os": "local", "python": "{}.{}".format(*sys.version_info[:2]), "shard": shard}
    command = re.sub(r"\$\{\{ matrix\.(\w+) \}\}", lambda m: str(matrix[m.group(1)]), command)
    args = [a.replace("$RUNNER_TEMP", temp) for a in shlex.split(command)]
    if jobs and args[1] == "tools/green_tests.py" and args[2].isdigit():
        args[2] = str(jobs)
    if jobs and "--workers" in args:
        args[args.index("--workers") + 1] = str(jobs)
    return [sys.executable] + args[1:]


def main(arguments=None):
    names = [step[0] for step in STEPS]
    p = argparse.ArgumentParser(description="run CI's steps on this machine")
    p.add_argument("--only", action="append", choices=names, help="run only this step (repeatable)")
    p.add_argument("--skip", action="append", choices=names, default=[], help="leave this step out (repeatable)")
    p.add_argument("--jobs", type=int, help="green_tests.py's parallel processes and run_check.py's --workers (CI: 4)")
    args = p.parse_args(arguments)
    if not set(args.only or names) - set(args.skip):
        p.error("no step is left to run")
    out = tempfile.mkdtemp(prefix="house_ci_")
    home = os.path.join(out, "home")
    os.makedirs(home)
    # PYTHONHASHSEED, PYTHONOPTIMIZE & co. would change what a test sees; CI sets none of them
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HOUSE_SIM_", "HOUSE_AI_", "PYTHON"))}
    # CI's checkout starts with no check log and is thrown away: the spec sample's log goes to the results folder
    env.update(ENV, HOME=home, USERPROFILE=home, HOUSE_AI_CHECK_LOG_DIR=os.path.join(out, "check_log"))
    subprocess.run(["git", "config", "--file", os.path.join(home, ".gitconfig"), "core.autocrlf", "false"], check=True)
    for folder in FOLDERS:
        os.makedirs(os.path.join(ROOT, folder), exist_ok=True)
    print("interpreter:", sys.executable, sys.version.split()[0], flush=True)
    failed = []
    for name, step_env, command, mode in STEPS:
        if name in args.skip or (args.only and name not in args.only):
            continue
        count = SHARDS.search(command)
        for shard in range(1, int(count.group(1)) + 1) if count else (None,):
            label = name if shard is None else "{} {}/{}".format(name, shard, count.group(1))
            temp = os.path.join(out, name if shard is None else "{}-shard{}".format(name, shard))
            os.makedirs(temp)
            cmd = argv(command, mode, temp.replace(os.sep, "/"), args.jobs, shard)
            print("=== {}: {}".format(label, " ".join(cmd)), flush=True)
            start = time.time()
            rc = subprocess.run(cmd, cwd=ROOT, env=dict(env, **step_env)).returncode
            print("{} {} ({:.0f} s)".format("PASS" if rc == 0 else "FAIL", label, time.time() - start), flush=True)
            if "HOUSE_SIM_PERF_HEADROOM" in step_env:
                print("  headroom {} as in CI; `python tools/green_tests.py --perf` without HOUSE_SIM_PERF_HEADROOM "
                      "asserts every bound as written".format(step_env["HOUSE_SIM_PERF_HEADROOM"]), flush=True)
            if rc:
                failed.append(label)
    print("results:", out)
    print("FAILED: " + ", ".join(failed) if failed else "every step passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
