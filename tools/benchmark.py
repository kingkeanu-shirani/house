"""CPU benchmark of the simulator: per-step wall and CPU time, steps per second, peak memory; one JSON per machine.

usage: python tools/benchmark.py [--workload default|tiny] [--repeats N] [--warmup N] [--label TEXT] [--out FILE]
                                 [--keep-env NAME ...]
       python tools/benchmark.py --compare A.json B.json [...]

Protocol (what a result means; keep it fixed so the files of different CPUs compare):

1. Workload. A named, fixed list of cases (WORKLOADS below). A case is one harness episode -- house_sim.eval.run.
   run_episode, the episode protocol of `python -m house_sim --run-agent` -- of one authored spec on dev seed 0, in
   realistic perception and the spec's own camera mode, with the harness's caps, and with a fixed episode nonce derived
   from the case (the harness draws a fresh random nonce per episode; a fixed one makes the handles and every noise
   draw the same on every run and every machine; each run checks that the harness's env got it). Deterministic agents
   only, no LLM: "oracle" (the spec's reference plan, replayed; its shadow planning run is the agent's work and is not
   timed; where the replay diverges from the shadow run, the case times a replay with refusals, not the plan, and
   --compare says so) and "random" (the seeded RandomValidAgent, seed 0). "default": 8 specs from 8 domains x both
   agents = 16 cases. "tiny": 1 spec x both agents, at most 5 steps each (tests and smoke checks only; never a result).
2. Isolation. One episode per process: every run is a fresh `python tools/benchmark.py _episode ...` subprocess, run
   one at a time (never threads, never two episodes at once, so they do not compete for the CPU). The child's
   environment: HOUSE_SIM_RUN_CACHE=0, HOUSE_SIM_HOUSE_CACHE=off (every run generates its house), PYTHONHASHSEED=0,
   HOME and USERPROFILE pointed at a fresh empty folder (the harness's test-seed guard looks in ~/.house_ai: the
   benchmark must neither read the owner's private files nor depend on them; each run checks it ran there),
   HOUSE_AI_* variables removed. Every other HOUSE_SIM_* and PYTHON* variable of the shell is cleared too (for example
   HOUSE_SIM_STRICT=1 makes steps 2.5x slower, PYTHONTRACEMALLOC or PYTHONDEVMODE slow every line) unless named with
   --keep-env; the variables that reached the children and the names cleared are recorded.
3. Order. --warmup rounds over every case first (discarded: they absorb bytecode compilation and cold file caches),
   then --repeats rounds over every case (round-robin, so a drifting machine spreads over all cases alike), then one
   traced process per case for tracemalloc.
4. Timing. Each env.step of the harness's environment (the one built with trace=False, observe_on_step=True; a step
   nested inside another counts in its caller) is timed with time.perf_counter (wall) and time.process_time (CPU time
   of the process). Imports, house generation, the agent's act(), the oracle's shadow run and the final evaluate()
   are outside the per-step numbers; each run's whole-episode wall time is kept as information only.
5. Reported, per case and pooled over every measured step of every case and repeat ("summary"): step wall time and
   step CPU time in ms (mean, median, p90, p99, max); steps per second (steps / total step wall time); steps per CPU
   second; simulated seconds per wall second of stepping. Peak memory per case, and in the summary per agent
   (summary.peak_memory.random / .oracle; no pooled figure, because the oracle's is its planning copy), the largest over
   the runs: peak_rss_bytes, the episode process's peak resident memory (Windows: GetProcessMemoryInfo
   PeakWorkingSetSize; Linux: /proc/self/status VmHWM, which belongs to this image alone, where getrusage ru_maxrss
   would carry the parent's over exec; macOS: ru_maxrss), the whole process: interpreter, imports, the harness's
   fingerprinting of every source file, the house, the agent, the episode; peak_rss_before_steps_bytes, the same
   peak read just before the first harness step; peak_traced_bytes, the tracemalloc peak (Python allocations, traced
   from interpreter start-up with -X tracemalloc) of a separate traced process, because tracing slows Python several
   times: traced runs are never timed; peak_traced_steps_bytes, the tracemalloc peak from the first harness step on
   (the peak is reset there): what the process holds while it steps (the simulator's code and data, the house, the
   episode). The oracle's figures include its shadow planning run (a second environment, built before the first step
   and still uncollected garbage while it steps); the random agent's are a plain harness episode.
6. Clock caveat. On Windows process_time advances in scheduler ticks (typically 15.6 ms; the measured tick is
   recorded as machine.clocks.process_time_tick_s). Per-step CPU percentiles finer than that tick mean nothing there;
   the mean CPU time per step (total CPU / steps) is accurate on every platform.
7. Recorded with the numbers: the machine (OS, platform, CPU model where readable -- on arm64 Linux its implementer
   and part ids --, logical and usable CPUs, the cgroup CPU quota, Python version and build, clock information; no
   host or user name), the git commit and whether the tree was dirty (git status --porcelain, untracked files
   included), house_sim.audit.fingerprint() (simulation code and data), harness_fingerprint() (house_sim/eval: the
   agents and the episode loop) and this file's own digest -- all taken again at the end: a change during the run is
   listed in code.changed_during_run and makes the run incomplete --, the environment the children got, and the
   workload with each spec's spec_hash and nonce and a digest of the whole. Each case records its outcome (steps,
   timed steps, end reason, success) and the agent's info (the oracle's divergences from its shadow run). A case whose
   runs disagree on the outcome or the spec_hash is marked inconsistent: the workload was not deterministic there, and
   its numbers are not comparable.
8. A headline measurement: a quiet machine (nothing else running, on mains power, not thermally throttled), the
   published commit, a clean tree, the default workload with the default --repeats 5 --warmup 1. Files compare
   (--compare: one column per file, each case's outcome included) only when their workload digests, children's
   environments, code, harness and tool fingerprints, Python versions and case outcomes are equal; the table lists
   every such difference, a dirty tree, a code change during a run, a failed case and an oracle case that did not
   succeed under it.

Output: one JSON file ("house-bench-cpu-v2"), by default results/bench/<cpu>_<os>_py<version>.json (results/ is
git-ignored). Exit status 1 when an episode process failed, a case was inconsistent or the code changed during the
run (the file is still written, with the errors), else 0. Standard library only, Python 3.9+.
"""
import argparse
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FORMAT = "house-bench-cpu-v2"
SEED = 0
# what every episode process gets; any other HOUSE_SIM_* or PYTHON* variable of the shell is cleared unless kept
CHILD_ENV = {"HOUSE_SIM_RUN_CACHE": "0", "HOUSE_SIM_HOUSE_CACHE": "off", "PYTHONHASHSEED": "0",
             "PYTHONIOENCODING": "utf-8"}
CHILD_ENV_PREFIXES = ("HOUSE_SIM_", "PYTHON")
PEAK_KEYS = ("peak_rss_bytes", "peak_rss_before_steps_bytes", "peak_traced_bytes", "peak_traced_steps_bytes")
PEAK_MEMORY_MEASURES = (
    "Per agent, the largest over that agent's cases and runs. peak_rss_bytes: the peak resident memory of one harness "
    "episode process (interpreter, imports, the harness's fingerprinting of every source file, the house, the agent, "
    "the episode). peak_rss_before_steps_bytes: that peak read just before the first harness step. peak_traced_bytes: "
    "the tracemalloc peak (Python allocations only) of the traced process, from interpreter start-up. "
    "peak_traced_steps_bytes: the tracemalloc peak from the first harness step on, what the process holds while it "
    "steps (the simulator's code and data, the house, the episode). The oracle's figures include its shadow planning "
    "run (a second environment, built before the first step and still uncollected garbage while it steps); the random "
    "agent's are a plain harness episode.")
WORKLOADS = {
    "default": {"agents": ["oracle", "random"], "max_steps": None,
                "specs": ["T-442191e0145b6b-01",      # cleaning
                          "T-60511a600e1d8d-01",      # appliances_cooking
                          "A-d66994a566899c-01",      # textiles_laundry (long simulated waits)
                          "T-108baebbfdf256-01",      # tools_vehicles
                          "X-bc4e8d373e62c5-01",      # safety
                          "T-92f2736b7f949c-01",      # admin_inventory
                          "T-6907cdd35852b0-01",      # climate
                          "A-04b40946bea880-01"]},    # navigation_robot
    "tiny": {"agents": ["oracle", "random"], "max_steps": 5, "specs": ["T-442191e0145b6b-01"]},
}
ERROR_ENDS = ("harness_error", "agent_error", "sim_error")
EPISODE_TIMEOUT_S = 1800


def workload_cases(name):
    w = WORKLOADS[name]
    return [{"name": "{}/{}".format(cid, agent), "catalog_id": cid, "seed": SEED, "agent": agent,
             "max_steps": w["max_steps"],
             "nonce": hashlib.sha256("house-bench:{}:{}".format(cid, SEED).encode("utf-8")).hexdigest()[:32]}
            for cid in w["specs"] for agent in w["agents"]]


# ----------------------------------------------------------------------------------------------------------------
# the child: one episode, timed

def peak_rss():
    """(bytes, source) of this process's peak resident memory so far."""
    if sys.platform == "win32":
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                     "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                                     "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return None, "GetProcessMemoryInfo failed"
        return int(counters.PeakWorkingSetSize), "GetProcessMemoryInfo PeakWorkingSetSize (bytes)"
    try:
        # Linux: ru_maxrss survives execve, so a child's would be at least the parent's; VmHWM is this image's own
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) * 1024, "/proc/self/status VmHWM (kB, x1024)"
    except (OSError, ValueError, IndexError):
        pass
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return int(peak), "getrusage ru_maxrss (bytes on macOS)"
    return int(peak) * 1024, "getrusage ru_maxrss (KiB, x1024; on Linux includes the parent's resident size at exec)"


def episode_main(case_path, out_path, traced):
    if traced:
        import tracemalloc
        first = {"traced_from_startup": tracemalloc.is_tracing()}     # run_child passes -X tracemalloc
        if not tracemalloc.is_tracing():
            tracemalloc.start()
    else:
        first = {}
    case = json.loads(Path(case_path).read_text(encoding="utf-8"))
    from house_sim.eval.agents import make_agent
    from house_sim.eval import run
    from house_sim.kernel import engine, realism

    walls, cpus, depth = [], [], [0]
    original = engine.HouseEnv.step

    def timed_step(self, *args, **kwargs):
        # only the harness's environment: the oracle's shadow run traces, set-up helpers do not observe on step
        if depth[0] or self.trace or not self.observe_on_step:
            return original(self, *args, **kwargs)
        if not walls:   # the first harness step, before its clock starts: what came before is set aside here
            first.setdefault("nonce", realism.episode_nonce(self))
            if traced:
                first["peak_traced_before_steps_bytes"] = tracemalloc.get_traced_memory()[1]
                tracemalloc.reset_peak()
            else:
                first["peak_rss_before_steps_bytes"] = peak_rss()[0]
        depth[0] += 1
        c0, t0 = time.process_time(), time.perf_counter()
        try:
            return original(self, *args, **kwargs)
        finally:
            walls.append(time.perf_counter() - t0)
            cpus.append(time.process_time() - c0)
            depth[0] -= 1

    engine.HouseEnv.step = timed_step
    original_vacuous = run.episode_vacuous

    def untimed_vacuous(*args, **kwargs):
        # the idle robot the harness runs beside the episode looks like the agent's environment and is none
        depth[0] += 1
        try:
            return original_vacuous(*args, **kwargs)
        finally:
            depth[0] -= 1
    run.episode_vacuous = untimed_vacuous
    original_observe = engine.HouseEnv.observe

    def first_observe(self, *args, **kwargs):
        # the harness observes once before the agent's first act: the nonce is read there too, so an episode the agent
        # ends before any step (a random agent's first pick is "done") is still checked against the case's nonce
        if not depth[0] and not self.trace and self.observe_on_step:
            first.setdefault("nonce", realism.episode_nonce(self))
            engine.HouseEnv.observe = original_observe      # once read, out of the way: steps are timed unwrapped
        return original_observe(self, *args, **kwargs)
    engine.HouseEnv.observe = first_observe
    episode = {"catalog_id": case["catalog_id"], "split": "dev", "seed": case["seed"],
               "seed_tag": "dev:{}".format(case["seed"]), "phrasing": None, "perception": "realistic",
               realism.NONCE_KEY: case["nonce"]}
    agent = make_agent(case["agent"], seed=case["seed"])
    start = time.perf_counter()
    record = run.run_episode(case["record"], episode, agent, caps={"max_steps": case["max_steps"]})
    info = agent.info() or {}
    # home and nonce: checked by the parent, never written to the result (the home path names the user)
    out = {"steps": record["steps"], "timed_steps": len(walls), "success": record["success"],
           "end_reason": record["end_reason"], "sim_time_s": record["sim_time_s"], "spec_hash": record["spec_hash"],
           "episode_wall_s": round(time.perf_counter() - start, 4), "home": str(Path.home()),
           "nonce": first.get("nonce"),
           "agent_info": {k: info[k] for k in ("shadow_success", "divergences", "plan_error") if k in info}}
    if traced:
        out["peak_traced_steps_bytes"] = tracemalloc.get_traced_memory()[1]   # since the reset at the first step
        out["peak_traced_bytes"] = max(out["peak_traced_steps_bytes"], first.get("peak_traced_before_steps_bytes", 0))
        out["traced_from_startup"] = first["traced_from_startup"]
    else:
        out["peak_rss_bytes"], out["peak_rss_source"] = peak_rss()
        out["peak_rss_before_steps_bytes"] = first.get("peak_rss_before_steps_bytes")
        out["step_wall_s"] = [round(x, 7) for x in walls]
        out["step_cpu_s"] = [round(x, 7) for x in cpus]
    Path(out_path).write_text(json.dumps(out), encoding="utf-8")
    return 0


# ----------------------------------------------------------------------------------------------------------------
# the machine and the code

def cpu_model():
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return " ".join(str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).split())
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True,
                                 timeout=10)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        else:
            model = cpuinfo_model(Path("/proc/cpuinfo").read_text(errors="replace"))
            if model:
                return model
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return platform.processor() or None


def cpuinfo_model(text):
    """The CPU that /proc/cpuinfo text names: its model name, else (arm64 servers have none) its implementer and part
    ids, else None."""
    lines = text.splitlines()
    for line in lines:
        if line.lower().startswith(("model name", "hardware", "cpu model")) and ":" in line:
            return " ".join(line.split(":", 1)[1].split())
    ids = sorted({" ".join(line.split()) for line in lines if line.lower().startswith(("cpu implementer", "cpu part"))})
    return "; ".join(ids) or None


def clock_tick(clock):
    """The smallest step a clock actually advances by (synchronised to one edge, then timed to the next)."""
    first = clock()
    while clock() == first:
        pass
    first = later = clock()
    while later == first:
        later = clock()
    return later - first


def usable_cpus():
    """The CPUs this process may run on (its affinity mask), where the platform says. A CPU quota (docker --cpus) is
    not in the mask: see cpu_quota()."""
    process_cpu_count = getattr(os, "process_cpu_count", None)      # 3.13+
    if process_cpu_count is not None:
        return process_cpu_count()
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return None


def cpu_quota():
    """Linux cgroup v2 cpu.max as written ("<quota> <period>" in microseconds, "max ..." for none), else None."""
    try:
        return Path("/sys/fs/cgroup/cpu.max").read_text().strip()
    except OSError:
        return None


def machine_info():
    clocks = {name: {k: getattr(time.get_clock_info(name), k) for k in ("implementation", "resolution")}
              for name in ("perf_counter", "process_time")}
    clocks["process_time_tick_s"] = min(clock_tick(time.process_time) for _ in range(3))
    return {"os": platform.system(), "os_release": platform.release(), "platform": platform.platform(),
            "machine": platform.machine(), "cpu_model": cpu_model(), "logical_cpus": os.cpu_count(),
            "usable_cpus": usable_cpus(), "cpu_quota": cpu_quota(),
            "python": platform.python_version(), "python_implementation": platform.python_implementation(),
            "python_build": " ".join(platform.python_build()), "python_compiler": platform.python_compiler(),
            "clocks": clocks}


def git_state():
    def git(*args):
        try:
            proc = subprocess.run(["git", "-C", str(ROOT)] + list(args), capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return None
        return proc.stdout if proc.returncode == 0 else None
    head, status = git("rev-parse", "HEAD"), git("status", "--porcelain")
    changes = status.splitlines() if status is not None else None
    return {"commit": head.strip() if head else None, "dirty": bool(changes) if changes is not None else None,
            "changes": (changes or [])[:200]}


def code_state():
    from house_sim import audit
    return dict(git_state(), code_fingerprint=audit.fingerprint(), harness_fingerprint=audit.harness_fingerprint(),
                tool_fingerprint=hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode("utf-8")).hexdigest())


def child_env(home, keep=()):
    """-> (the episode processes' environment, the names of the shell's variables it leaves out). HOUSE_AI_* are
    always left out; other HOUSE_SIM_* and PYTHON* unless named in keep."""
    cleared = sorted(k for k in os.environ if k.startswith("HOUSE_AI_")
                     or (k.startswith(CHILD_ENV_PREFIXES) and k not in keep))
    env = {k: v for k, v in os.environ.items() if k not in cleared}
    env.update(CHILD_ENV, HOME=str(home), USERPROFILE=str(home))
    return env, cleared


# ----------------------------------------------------------------------------------------------------------------
# statistics

def stats_ms(values):
    if not values:
        return None
    v = sorted(values)
    q = statistics.quantiles(v, n=100, method="inclusive") if len(v) > 1 else [v[0]] * 99
    return {k: round(1000.0 * x, 4) for k, x in (("mean", statistics.fmean(v)), ("median", statistics.median(v)),
                                                 ("p90", q[89]), ("p99", q[98]), ("max", v[-1]))}


def peaks(runs):
    """The largest of each PEAK_KEYS figure over runs (timed and traced runs each carry their own), None if none."""
    out = {}
    for key in PEAK_KEYS:
        values = [r[key] for r in runs if r.get(key)]
        out[key] = max(values) if values else None
    return out


def summarise(runs, traced=()):
    """The reported numbers of a list of timed runs (and the traced runs' peak Python memory)."""
    walls = [x for r in runs for x in r["step_wall_s"]]
    cpus = [x for r in runs for x in r["step_cpu_s"]]
    wall, cpu = sum(walls), sum(cpus)
    return dict({"runs": len(runs), "steps": len(walls), "step_wall_ms": stats_ms(walls), "step_cpu_ms": stats_ms(cpus),
                 "steps_per_s": round(len(walls) / wall, 3) if wall else None,
                 "steps_per_cpu_s": round(len(cpus) / cpu, 3) if cpu else None,
                 "sim_s_per_wall_s": round(sum(r["sim_time_s"] for r in runs) / wall, 3) if wall else None},
                **peaks(list(runs) + list(traced)))


def outcome(run):
    return (run.get("steps"), run.get("timed_steps"), run.get("end_reason"), run.get("success"))


# ----------------------------------------------------------------------------------------------------------------
# the parent: the protocol

def run_child(case_file, out_file, traced, env):
    cmd = ([sys.executable] + (["-X", "tracemalloc"] if traced else [])
           + [str(Path(__file__).resolve()), "_episode", str(case_file), str(out_file)])
    try:
        proc = subprocess.run(cmd + (["traced"] if traced else []), cwd=str(ROOT), env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=EPISODE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None, "timed out after {} s".format(EPISODE_TIMEOUT_S)
    if proc.returncode != 0 or not out_file.exists():
        return None, "exit status {}: {}".format(proc.returncode, (proc.stderr or "").strip()[-1500:])
    data = json.loads(out_file.read_text(encoding="utf-8"))
    out_file.unlink()
    if data.get("end_reason") in ERROR_ENDS:
        return data, "the episode ended with " + data["end_reason"]
    return data, None


def run_benchmark(workload, repeats, warmup, label=None, emit=None, keep_env=()):
    """Run the protocol; returns the result document."""
    emit = emit or (lambda line: print(line, file=sys.stderr, flush=True))
    from house_sim.eval.run import load_specs
    from house_sim.tasks.verify import spec_hash
    cases = workload_cases(workload)
    records = {r["catalog_id"]: r for r in load_specs()}
    missing = sorted({c["catalog_id"] for c in cases} - set(records))
    if missing:
        raise SystemExit("workload {!r} names specs not authored in this tree: {}".format(workload, ", ".join(missing)))
    for case in cases:      # the workload is the specs, not what the runs return (a case whose runs all fail keeps it)
        case["spec_hash"] = spec_hash(records[case["catalog_id"]]["spec"])
    started = datetime.now(timezone.utc).isoformat()
    # the code and machine as the runs see them; the code is taken again at the end (every child imports it afresh)
    machine = machine_info()
    code = code_state()
    work = Path(tempfile.mkdtemp(prefix="house_bench_"))
    home = work / "home"
    home.mkdir()
    env, cleared = child_env(home, keep_env)
    per_case = {c["name"]: {"timed": [], "warmup": [], "traced": [], "errors": []} for c in cases}
    try:
        files = {}
        for i, case in enumerate(cases):
            files[case["name"]] = work / "case{}.json".format(i)
            files[case["name"]].write_text(json.dumps(dict(case, record=records[case["catalog_id"]])), encoding="utf-8")
        plan = ([(c, "warmup") for _ in range(warmup) for c in cases]
                + [(c, "timed") for _ in range(repeats) for c in cases] + [(c, "traced") for c in cases])
        for i, (case, kind) in enumerate(plan, 1):
            t0 = time.perf_counter()
            data, error = run_child(files[case["name"]], work / "out.json", kind == "traced", env)
            if data is not None:
                ran_home, ran_nonce = data.pop("home", None), data.pop("nonce", None)
                if ran_home != str(home):
                    error = error or "the episode process did not run in the throwaway home"
                elif ran_nonce != case["nonce"]:
                    error = error or "the harness env's nonce {!r} is not the case's".format(ran_nonce)
            emit("[{}/{}] {} {}: {:.1f} s{}{}".format(
                i, len(plan), kind, case["name"], time.perf_counter() - t0,
                ", {} steps, {}, success {}".format(data["steps"], data["end_reason"], data["success"]) if data else "",
                "  ERROR " + error.splitlines()[-1] if error else ""))
            if error:
                per_case[case["name"]]["errors"].append({"kind": kind, "error": error})
            if data is not None:
                per_case[case["name"]][kind].append(data)
    finally:
        shutil.rmtree(str(work), ignore_errors=True)
    end = code_state()
    code["changed_during_run"] = sorted(k for k in code if code[k] != end.get(k))
    out_cases, timed_all = [], []
    for case in cases:
        got = per_case[case["name"]]
        runs = got["timed"] + got["warmup"] + got["traced"]
        timed_all += got["timed"]
        out_cases.append(dict(case, consistent=len({outcome(r) for r in runs}) <= 1
                              and all(r["spec_hash"] == case["spec_hash"] for r in runs),
                              outcome=dict(zip(("steps", "timed_steps", "end_reason", "success"), outcome(runs[0])))
                              if runs else None, agent_info=runs[0].get("agent_info") if runs else None,
                              errors=got["errors"], summary=summarise(got["timed"], got["traced"]),
                              runs=got["timed"], warmup_runs=[{k: v for k, v in r.items() if not k.startswith("step_")}
                                                              for r in got["warmup"]],
                              traced_runs=got["traced"]))
    workload_doc = [{k: c[k] for k in ("name", "catalog_id", "seed", "agent", "max_steps", "nonce", "spec_hash")}
                    for c in out_cases]
    summary = {k: v for k, v in summarise(timed_all).items() if k not in PEAK_KEYS}
    summary["peak_memory"] = dict({agent: peaks([r for c in out_cases if c["agent"] == agent
                                                 for r in c["runs"] + c["traced_runs"]])
                                   for agent in WORKLOADS[workload]["agents"]}, measures=PEAK_MEMORY_MEASURES)
    return {"format": FORMAT, "label": label, "started": started, "finished": datetime.now(timezone.utc).isoformat(),
            "machine": machine, "code": code,
            "protocol": {"workload": workload, "repeats": repeats, "warmup": warmup, "perception": "realistic",
                         "seed": SEED, "one_episode_per_process": True,
                         "child_env": {k: v for k, v in sorted(env.items()) if k.startswith(CHILD_ENV_PREFIXES)},
                         "cleared_env": cleared,
                         "workload_digest": hashlib.sha256(json.dumps(workload_doc, sort_keys=True).encode("utf-8"))
                         .hexdigest(), "cases": workload_doc},
            "complete": all(not c["errors"] and c["consistent"] for c in out_cases) and not code["changed_during_run"],
            "summary": summary, "cases": out_cases}


def default_out(doc):
    m = doc["machine"]
    cpu = re.sub(r"[^a-z0-9]+", "-", (m.get("cpu_model") or m.get("machine") or "cpu").lower()).strip("-")
    return ROOT / "results" / "bench" / "{}_{}_py{}.json".format(cpu, m["os"].lower(), m["python"])


# ----------------------------------------------------------------------------------------------------------------
# comparing machines

def _mib(n):
    return "{:.1f}".format(n / 1048576.0) if n else "-"


def _num(x, fmt="{:.3f}"):
    return fmt.format(x) if isinstance(x, (int, float)) else "-"


def compare(paths, emit=print):
    docs = []
    for p in paths:
        doc = json.loads(Path(p).read_text(encoding="utf-8"))
        if doc.get("format") != FORMAT:
            raise SystemExit("{}: not a {} file".format(p, FORMAT))
        docs.append((Path(p).name, doc))
    first = docs[0][1]["summary"].get("steps_per_s")

    def s(d, *keys):
        x = d["summary"]
        for k in keys:
            x = (x or {}).get(k)
        return x
    names = list(dict.fromkeys(c["name"] for _, d in docs for c in d["cases"]))

    def case(d, name):
        return next((c for c in d["cases"] if c["name"] == name), {})

    def diverged(c):
        return len((c.get("agent_info") or {}).get("divergences") or [])

    def ending(d, name):
        o = case(d, name).get("outcome")
        if not o:
            return "-"
        div = diverged(case(d, name))
        return "{} {} {}{}".format(o["steps"], o["end_reason"], "ok" if o["success"] else "fail",
                                   ", {} diverged".format(div) if div else "")
    rows = [("file", lambda n, d: n), ("label", lambda n, d: d.get("label") or "-"),
            ("cpu", lambda n, d: d["machine"].get("cpu_model") or "-"),
            ("logical / usable cpus", lambda n, d: "{} / {}{}".format(
                d["machine"].get("logical_cpus"), d["machine"].get("usable_cpus"),
                ", quota " + d["machine"]["cpu_quota"] if d["machine"].get("cpu_quota") else "")),
            ("os", lambda n, d: d["machine"].get("platform")),
            ("python", lambda n, d: "{} {}".format(d["machine"].get("python_implementation"), d["machine"]["python"])),
            ("commit", lambda n, d: (d["code"].get("commit") or "-")[:12]),
            ("dirty tree", lambda n, d: str(d["code"].get("dirty"))),
            ("code fingerprint", lambda n, d: (d["code"].get("code_fingerprint") or "-")[:12]),
            ("harness fingerprint", lambda n, d: (d["code"].get("harness_fingerprint") or "-")[:12]),
            ("tool fingerprint", lambda n, d: (d["code"].get("tool_fingerprint") or "-")[:12]),
            ("child env", lambda n, d: " ".join("{}={}".format(k, v)
                                                for k, v in sorted(d["protocol"]["child_env"].items())
                                                if CHILD_ENV.get(k) != v) or "-"),
            ("workload", lambda n, d: "{} {}".format(d["protocol"]["workload"], d["protocol"]["workload_digest"][:12])),
            ("repeats / warmup", lambda n, d: "{} / {}".format(d["protocol"]["repeats"], d["protocol"]["warmup"])),
            ("complete", lambda n, d: str(d.get("complete"))),
            ("steps measured", lambda n, d: str(s(d, "steps"))),
            ("steps per s", lambda n, d: _num(s(d, "steps_per_s"), "{:.1f}")),
            ("speed vs first", lambda n, d: _num(s(d, "steps_per_s") / first if first and s(d, "steps_per_s") else None,
                                                 "{:.2f}x")),
            ("steps per cpu s", lambda n, d: _num(s(d, "steps_per_cpu_s"), "{:.1f}")),
            ("sim s per wall s", lambda n, d: _num(s(d, "sim_s_per_wall_s"), "{:.0f}"))]
    for what in ("wall", "cpu"):
        for k in ("mean", "median", "p90", "p99", "max"):
            rows.append(("step {} ms {}".format(what, k),
                         lambda n, d, what=what, k=k: _num(s(d, "step_{}_ms".format(what), k))))
    rows.append(("cpu clock tick ms", lambda n, d: _num(1000 * d["machine"]["clocks"]["process_time_tick_s"])))
    for agent in ("random", "oracle"):
        for what, key in (("process", "peak_rss_bytes"), ("process before steps", "peak_rss_before_steps_bytes"),
                          ("python", "peak_traced_bytes"), ("python while stepping", "peak_traced_steps_bytes")):
            rows.append(("peak {} MiB, {}".format(what, agent),
                         lambda n, d, agent=agent, key=key: _mib(s(d, "peak_memory", agent, key))))
    rows += [("case " + name, lambda n, d, name=name: ending(d, name)) for name in names]
    table = [[name] + [str(fn(n, d)) for n, d in docs] for name, fn in rows]
    widths = [max(len(r[i]) for r in table) for i in range(len(table[0]))]
    for r in table:
        emit("  ".join(cell.ljust(w) for cell, w in zip(r, widths)).rstrip())
    notes = []
    for key, where in (("workload_digest", "protocol"), ("child_env", "protocol"), ("code_fingerprint", "code"),
                       ("harness_fingerprint", "code"), ("tool_fingerprint", "code")):
        if len({json.dumps(d[where].get(key), sort_keys=True) for _, d in docs}) > 1:
            notes.append("the files differ in {}: their numbers do not measure the same work".format(key))
    pythons = sorted({"{} {}".format(d["machine"].get("python_implementation"),
                                     ".".join(d["machine"]["python"].split(".")[:2])) for _, d in docs})
    if len(pythons) > 1:
        notes.append("the files ran on different Pythons ({}): a speed difference is partly the interpreter's".format(
            ", ".join(pythons)))
    for name in names:
        if len({json.dumps(case(d, name).get("outcome"), sort_keys=True) for _, d in docs}) > 1:
            notes.append("case {} ends differently across the files: the episodes did different work".format(name))
    for n, d in docs:
        if d["code"].get("dirty"):
            changed = len(d["code"].get("changes") or [])
            notes.append("{}: measured on a dirty tree ({} changed paths)".format(n, changed))
        if d["code"].get("changed_during_run"):
            notes.append("{}: the code changed during the run ({}): later episodes may have run other code".format(
                n, ", ".join(d["code"]["changed_during_run"])))
        for c in d["cases"]:
            if c["errors"] or not c["consistent"]:
                notes.append("{}: case {} {}".format(n, c["name"], "failed" if c["errors"] else "was inconsistent"))
            o, div = c.get("outcome") or {}, diverged(c)
            if c["agent"] == "oracle" and o and (not o["success"] or div):
                what = (["did not succeed"] if not o["success"] else []) + (
                    ["diverged from its shadow run at {}{} steps".format(div, "+" if div >= 20 else "")]  # it keeps 20
                    if div else [])
                notes.append("{}: case {}: the oracle {}: it does not time the reference plan as written".format(
                    n, c["name"], " and ".join(what)))
    for line in notes:
        emit("note: " + line)
    return notes


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "_episode":
        return episode_main(argv[1], argv[2], "traced" in argv[3:])
    parser = argparse.ArgumentParser(description="CPU benchmark of the simulator (protocol in the module docstring)")
    parser.add_argument("--workload", choices=sorted(WORKLOADS), default="default")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--label", help="free text kept in the file (e.g. 'quiet machine, published commit')")
    parser.add_argument("--out", help="the JSON file to write (default results/bench/<cpu>_<os>_py<version>.json)")
    parser.add_argument("--compare", nargs="+", metavar="JSON", help="print a table from several result files")
    parser.add_argument("--keep-env", action="append", default=[], metavar="NAME",
                        help="pass this HOUSE_SIM_* or PYTHON* variable of the shell on to the episodes (recorded; "
                             "every other one is cleared)")
    args = parser.parse_args(argv)
    if args.compare:
        compare(args.compare)
        return 0
    if args.repeats < 1 or args.warmup < 0:
        parser.error("--repeats must be >= 1 and --warmup >= 0")
    doc = run_benchmark(args.workload, args.repeats, args.warmup, args.label, keep_env=args.keep_env)
    out = Path(args.out) if args.out else default_out(doc)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(str(out), "w", encoding="utf-8", newline="\n") as f:      # Path.write_text(newline=) is 3.10+
        f.write(json.dumps(doc, indent=1))
    print("wrote {}".format(out))
    compare([str(out)])
    return 0 if doc["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
