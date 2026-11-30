"""CPU benchmark of the simulator: per-step wall and CPU time, steps per second, peak memory; one JSON per machine.

usage: python tools/benchmark.py [--workload default|tiny] [--repeats N] [--warmup N] [--label TEXT] [--out FILE]
       python tools/benchmark.py --compare A.json B.json [...]

Protocol (what a result means; keep it fixed so the files of different CPUs compare):

1. Workload. A named, fixed list of cases (WORKLOADS below). A case is one harness episode -- house_sim.eval.run.
   run_episode, the episode protocol of `python -m house_sim --run-agent` -- of one authored spec on dev seed 0, in
   realistic perception and the spec's own camera mode, with the harness's caps, and with a fixed episode nonce derived
   from the case (the harness draws a fresh random nonce per episode; a fixed one makes the handles and every noise
   draw the same on every run and every machine). Deterministic agents only, no LLM: "oracle" (the spec's reference
   plan, replayed; its shadow planning run is the agent's work and is not timed) and "random" (the seeded
   RandomValidAgent, seed 0). "default": 8 specs from 8 domains x both agents = 16 cases. "tiny": 1 spec x both
   agents, at most 5 steps each (tests and smoke checks only; never a result).
2. Isolation. One episode per process: every run is a fresh `python tools/benchmark.py _episode ...` subprocess, run
   one at a time (never threads, never two episodes at once, so they do not compete for the CPU). The child's
   environment: HOUSE_SIM_RUN_CACHE=0, HOUSE_SIM_HOUSE_CACHE=off (every run generates its house), PYTHONHASHSEED=0,
   HOME and USERPROFILE pointed at a fresh empty folder (the harness's test-seed guard looks in ~/.house_ai: the
   benchmark must neither read the owner's private files nor depend on them), HOUSE_AI_* variables removed. Other
   HOUSE_SIM_* switches pass through and are recorded.
3. Order. --warmup rounds over every case first (discarded: they absorb bytecode compilation and cold file caches),
   then --repeats rounds over every case (round-robin, so a drifting machine spreads over all cases alike), then one
   traced process per case for tracemalloc.
4. Timing. Each env.step of the harness's environment (the one built with trace=False, observe_on_step=True; a step
   nested inside another counts in its caller) is timed with time.perf_counter (wall) and time.process_time (CPU time
   of the process). Imports, house generation, the agent's act(), the oracle's shadow run and the final evaluate()
   are outside the per-step numbers; each run's whole-episode wall time is kept as information only.
5. Reported, per case and pooled over every measured step of every case and repeat ("summary"): step wall time and
   step CPU time in ms (mean, median, p90, p99, max); steps per second (steps / total step wall time); steps per CPU
   second; simulated seconds per wall second of stepping; peak process memory, the largest over the measured runs
   (Windows: GetProcessMemoryInfo PeakWorkingSetSize, bytes; Linux: getrusage ru_maxrss, KiB, stored x1024 as bytes;
   macOS: ru_maxrss, bytes) -- the whole process: interpreter, imports, the house, and for the oracle its shadow run;
   peak Python memory (tracemalloc peak, tracing started before the first import) from the separate traced process,
   because tracing slows Python several times: traced runs are never timed.
6. Clock caveat. On Windows process_time advances in scheduler ticks (typically 15.6 ms; the measured tick is
   recorded as machine.clocks.process_time_tick_s). Per-step CPU percentiles finer than that tick mean nothing there;
   the mean CPU time per step (total CPU / steps) is accurate on every platform.
7. Recorded with the numbers: the machine (OS, platform, CPU model where readable, logical CPUs, Python version and
   build, clock information; no host or user name), the git commit and whether the tree was dirty (git status
   --porcelain, untracked files included), house_sim.audit.fingerprint() (simulation code and data) and
   harness_fingerprint() (house_sim/eval), the HOUSE_SIM_* switches, and the workload with each spec's spec_hash and
   a digest of the whole. A case whose runs disagree on steps, end reason or success is marked inconsistent: the
   workload was not deterministic there, and its numbers are not comparable.
8. A headline measurement: a quiet machine (nothing else running, on mains power, not thermally throttled), the
   published commit, a clean tree, the default workload with the default --repeats 5 --warmup 1. Files compare
   (--compare: one column per file) only when their workload digests and code fingerprints are equal; the table
   prints both and lists every difference, dirty tree and failed case under it.

Output: one JSON file ("house-bench-cpu-v1"), by default results/bench/<cpu>_<os>_py<version>.json (results/ is
git-ignored). Exit status 1 when an episode process failed or a case was inconsistent (the file is still written,
with the errors), else 0. Standard library only, Python 3.9+.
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

FORMAT = "house-bench-cpu-v1"
SEED = 0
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
             "max_steps": w["max_steps"]} for cid in w["specs"] for agent in w["agents"]]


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
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return int(peak), "getrusage ru_maxrss (bytes on macOS)"
    return int(peak) * 1024, "getrusage ru_maxrss (KiB, x1024)"


def episode_main(case_path, out_path, traced):
    if traced:
        import tracemalloc
        tracemalloc.start()
    case = json.loads(Path(case_path).read_text(encoding="utf-8"))
    from house_sim.eval.agents import make_agent
    from house_sim.eval.run import run_episode
    from house_sim.kernel import engine
    from house_sim.kernel.realism import NONCE_KEY

    walls, cpus, depth = [], [], [0]
    original = engine.HouseEnv.step

    def timed_step(self, *args, **kwargs):
        # only the harness's environment: the oracle's shadow run traces, set-up helpers do not observe on step
        if depth[0] or self.trace or not self.observe_on_step:
            return original(self, *args, **kwargs)
        depth[0] += 1
        c0, t0 = time.process_time(), time.perf_counter()
        try:
            return original(self, *args, **kwargs)
        finally:
            walls.append(time.perf_counter() - t0)
            cpus.append(time.process_time() - c0)
            depth[0] -= 1

    engine.HouseEnv.step = timed_step
    nonce = hashlib.sha256("house-bench:{}:{}".format(case["catalog_id"], case["seed"]).encode("utf-8")).hexdigest()
    episode = {"catalog_id": case["catalog_id"], "split": "dev", "seed": case["seed"],
               "seed_tag": "dev:{}".format(case["seed"]), "phrasing": None, "perception": "realistic",
               NONCE_KEY: nonce[:32]}
    agent = make_agent(case["agent"], seed=case["seed"])
    start = time.perf_counter()
    record = run_episode(case["record"], episode, agent, caps={"max_steps": case["max_steps"]})
    out = {"steps": record["steps"], "timed_steps": len(walls), "success": record["success"],
           "end_reason": record["end_reason"], "sim_time_s": record["sim_time_s"], "spec_hash": record["spec_hash"],
           "episode_wall_s": round(time.perf_counter() - start, 4)}
    if traced:
        out["peak_traced_bytes"] = tracemalloc.get_traced_memory()[1]
    else:
        out["peak_rss_bytes"], out["peak_rss_source"] = peak_rss()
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
            for line in Path("/proc/cpuinfo").read_text(errors="replace").splitlines():
                if line.lower().startswith(("model name", "hardware", "cpu model")) and ":" in line:
                    return " ".join(line.split(":", 1)[1].split())
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return platform.processor() or None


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
    """The CPUs this process may run on (affinity, a container or VM limit), where the platform says."""
    if hasattr(os, "process_cpu_count"):
        return os.process_cpu_count()
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return None


def machine_info():
    clocks = {name: {k: getattr(time.get_clock_info(name), k) for k in ("implementation", "resolution")}
              for name in ("perf_counter", "process_time")}
    clocks["process_time_tick_s"] = min(clock_tick(time.process_time) for _ in range(3))
    return {"os": platform.system(), "os_release": platform.release(), "platform": platform.platform(),
            "machine": platform.machine(), "cpu_model": cpu_model(), "logical_cpus": os.cpu_count(),
            "usable_cpus": usable_cpus(),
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


def child_env(home):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HOUSE_AI_")}
    env.update(HOUSE_SIM_RUN_CACHE="0", HOUSE_SIM_HOUSE_CACHE="off", PYTHONHASHSEED="0", HOME=str(home),
               USERPROFILE=str(home), PYTHONIOENCODING="utf-8")
    return env


# ----------------------------------------------------------------------------------------------------------------
# statistics

def stats_ms(values):
    if not values:
        return None
    v = sorted(values)
    q = statistics.quantiles(v, n=100, method="inclusive") if len(v) > 1 else [v[0]] * 99
    return {k: round(1000.0 * x, 4) for k, x in (("mean", statistics.fmean(v)), ("median", statistics.median(v)),
                                                 ("p90", q[89]), ("p99", q[98]), ("max", v[-1]))}


def summarise(runs, traced=()):
    """The reported numbers of a list of timed runs (and the traced runs' peak Python memory)."""
    walls = [x for r in runs for x in r["step_wall_s"]]
    cpus = [x for r in runs for x in r["step_cpu_s"]]
    wall, cpu = sum(walls), sum(cpus)
    rss = [r["peak_rss_bytes"] for r in runs if r.get("peak_rss_bytes")]
    peaks = [r["peak_traced_bytes"] for r in traced if r.get("peak_traced_bytes")]
    return {"runs": len(runs), "steps": len(walls), "step_wall_ms": stats_ms(walls), "step_cpu_ms": stats_ms(cpus),
            "steps_per_s": round(len(walls) / wall, 3) if wall else None,
            "steps_per_cpu_s": round(len(cpus) / cpu, 3) if cpu else None,
            "sim_s_per_wall_s": round(sum(r["sim_time_s"] for r in runs) / wall, 3) if wall else None,
            "peak_rss_bytes": max(rss) if rss else None, "peak_traced_bytes": max(peaks) if peaks else None}


def outcome(run):
    return (run.get("steps"), run.get("timed_steps"), run.get("end_reason"), run.get("success"))


# ----------------------------------------------------------------------------------------------------------------
# the parent: the protocol

def run_child(case_file, out_file, traced, env):
    cmd = [sys.executable, str(Path(__file__).resolve()), "_episode", str(case_file), str(out_file)]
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


def run_benchmark(workload, repeats, warmup, label=None, emit=None):
    """Run the protocol; returns the result document."""
    emit = emit or (lambda line: print(line, file=sys.stderr, flush=True))
    from house_sim import audit
    from house_sim.eval.run import load_specs
    cases = workload_cases(workload)
    records = {r["catalog_id"]: r for r in load_specs()}
    missing = sorted({c["catalog_id"] for c in cases} - set(records))
    if missing:
        raise SystemExit("workload {!r} names specs not authored in this tree: {}".format(workload, ", ".join(missing)))
    started = datetime.now(timezone.utc).isoformat()
    # the code and machine as the runs see them (taken before, so an edit during the run cannot relabel them)
    machine = machine_info()
    code = dict(git_state(), code_fingerprint=audit.fingerprint(), harness_fingerprint=audit.harness_fingerprint())
    work = Path(tempfile.mkdtemp(prefix="house_bench_"))
    home = work / "home"
    home.mkdir()
    env = child_env(home)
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
            emit("[{}/{}] {} {}: {:.1f} s{}".format(i, len(plan), kind, case["name"], time.perf_counter() - t0,
                                                     "  ERROR " + error.splitlines()[-1] if error else ""))
            if error:
                per_case[case["name"]]["errors"].append({"kind": kind, "error": error})
            if data is not None:
                per_case[case["name"]][kind].append(data)
    finally:
        shutil.rmtree(str(work), ignore_errors=True)
    out_cases, timed_all, traced_all = [], [], []
    for case in cases:
        got = per_case[case["name"]]
        runs = got["timed"] + got["warmup"] + got["traced"]
        hashes = sorted({r["spec_hash"] for r in runs})
        timed_all += got["timed"]
        traced_all += got["traced"]
        out_cases.append(dict(case, spec_hash=hashes[0] if len(hashes) == 1 else hashes,
                              consistent=len({outcome(r) for r in runs}) <= 1,
                              outcome=dict(zip(("steps", "timed_steps", "end_reason", "success"), outcome(runs[0])))
                              if runs else None,
                              errors=got["errors"], summary=summarise(got["timed"], got["traced"]),
                              runs=got["timed"], warmup_runs=[{k: v for k, v in r.items() if not k.startswith("step_")}
                                                              for r in got["warmup"]],
                              traced_runs=got["traced"]))
    workload_doc = [{k: c[k] for k in ("name", "catalog_id", "seed", "agent", "max_steps", "spec_hash")}
                    for c in out_cases]
    switches = {k: v for k, v in sorted(env.items()) if k.startswith("HOUSE_SIM_")}
    return {"format": FORMAT, "label": label, "started": started, "finished": datetime.now(timezone.utc).isoformat(),
            "machine": machine, "code": code,
            "protocol": {"workload": workload, "repeats": repeats, "warmup": warmup, "perception": "realistic",
                         "seed": SEED, "one_episode_per_process": True, "switches": switches,
                         "pythonhashseed": env["PYTHONHASHSEED"],
                         "workload_digest": hashlib.sha256(json.dumps(workload_doc, sort_keys=True).encode("utf-8"))
                         .hexdigest(), "cases": workload_doc},
            "complete": all(not c["errors"] and c["consistent"] for c in out_cases),
            "summary": summarise(timed_all, traced_all), "cases": out_cases}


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
    rows = [("file", lambda n, d: n), ("label", lambda n, d: d.get("label") or "-"),
            ("cpu", lambda n, d: d["machine"].get("cpu_model") or "-"),
            ("logical / usable cpus", lambda n, d: "{} / {}".format(d["machine"].get("logical_cpus"),
                                                                     d["machine"].get("usable_cpus"))),
            ("os", lambda n, d: d["machine"].get("platform")),
            ("python", lambda n, d: "{} {}".format(d["machine"].get("python_implementation"), d["machine"]["python"])),
            ("commit", lambda n, d: (d["code"].get("commit") or "-")[:12]),
            ("dirty tree", lambda n, d: str(d["code"].get("dirty"))),
            ("code fingerprint", lambda n, d: (d["code"].get("code_fingerprint") or "-")[:12]),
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
    rows += [("cpu clock tick ms", lambda n, d: _num(1000 * d["machine"]["clocks"]["process_time_tick_s"])),
             ("peak process MiB", lambda n, d: _mib(s(d, "peak_rss_bytes"))),
             ("peak python MiB", lambda n, d: _mib(s(d, "peak_traced_bytes")))]
    table = [[name] + [str(fn(n, d)) for n, d in docs] for name, fn in rows]
    widths = [max(len(r[i]) for r in table) for i in range(len(table[0]))]
    for r in table:
        emit("  ".join(cell.ljust(w) for cell, w in zip(r, widths)).rstrip())
    notes = []
    for key, where in (("workload_digest", "protocol"), ("code_fingerprint", "code")):
        if len({d[where].get(key) for _, d in docs}) > 1:
            notes.append("the files differ in {}: their numbers do not measure the same work".format(key))
    for n, d in docs:
        if d["code"].get("dirty"):
            changed = len(d["code"].get("changes") or [])
            notes.append("{}: measured on a dirty tree ({} changed paths)".format(n, changed))
        for c in d["cases"]:
            if c["errors"] or not c["consistent"]:
                notes.append("{}: case {} {}".format(n, c["name"], "failed" if c["errors"] else "was inconsistent"))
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
    args = parser.parse_args(argv)
    if args.compare:
        compare(args.compare)
        return 0
    if args.repeats < 1 or args.warmup < 0:
        parser.error("--repeats must be >= 1 and --warmup >= 0")
    doc = run_benchmark(args.workload, args.repeats, args.warmup, args.label)
    out = Path(args.out) if args.out else default_out(doc)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(str(out), "w", encoding="utf-8", newline="\n") as f:      # Path.write_text(newline=) is 3.10+
        f.write(json.dumps(doc, indent=1))
    print("wrote {}".format(out))
    compare([str(out)])
    return 0 if doc["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
