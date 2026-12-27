"""How fast HOUSE starts, how many whole episodes a minute it plays, and how that grows with worker processes.

usage: python tools/throughput.py [--workers 1 2 4 8 16] [--label TEXT] [--out FILE] [--tiny]

tools/benchmark.py times single steps, one episode at a time. This tool measures what a training or evaluation run sees:

start    a new process, from its launch to the first observation of one episode. "first": no compiled Python files and
         no generated house on disk; "again": both there (the median of three).
episodes the random agent (seed 0) plays the eight specs of benchmark.py's default workload, each worker as many
         episodes as there are specs, every episode in a house nobody generated before (train seeds, disk caches off).
         An episode is all of it: house, steps and verdict. Each worker first plays one episode that is not counted, and
         all workers begin together. The clock runs from the first start to the last end, so the last episodes, when
         some workers have nothing left to do, count against the rate.
memory   the largest peak resident memory of any worker process.

A number to publish needs a quiet machine; say so with --label. One JSON file (default results/bench/) and the table.
"""
import argparse
import json
import multiprocessing
import os
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchmark  # noqa: E402  (puts the project root on sys.path)

FORMAT = "house-throughput-v1"
WAIT_S = 1800


def episodes(workers, tiny):
    """The episodes of one row: every spec once per worker, each in its own new house."""
    from house_sim.eval import run
    records = [r for r in run.load_specs() if r["catalog_id"] in benchmark.WORKLOADS["default"]["specs"]]
    found = run.make_episodes("train", records, seeds_per_entry=workers)[0]
    return found[:1] if tiny else found


def play(case):
    """One whole episode in this process."""
    from house_sim.eval import run
    from house_sim.eval.agents import make_agent
    episode, max_steps = case
    spec = next(r["spec"] for r in run.load_specs() if r["catalog_id"] == episode["catalog_id"])
    start = time.time()
    record = run.run_episode(spec, episode, make_agent("random", seed=0), caps={"max_steps": max_steps})
    return {"pid": os.getpid(), "start": start, "end": time.time(), "steps": record["steps"],
            "end_reason": record["end_reason"], "peak": benchmark.peak_rss()[0]}


def _hold(barrier):
    global BARRIER
    BARRIER = barrier


def warm(case):
    play(case)
    BARRIER.wait(WAIT_S)            # every worker holds one of these, so all of them exist and are warm


def measure(workers, cases):
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(workers, mp_context=context, initializer=_hold,
                             initargs=(context.Barrier(workers),)) as pool:
        first = dict(cases[0][0], seed=0, seed_tag="dev:0", split="dev")
        list(pool.map(warm, [(first, 3)] * workers))
        return list(pool.map(play, cases))


def row(workers, played):
    wall = max(p["end"] for p in played) - min(p["start"] for p in played)
    return {"workers": workers, "processes": len({p["pid"] for p in played}), "episodes": len(played),
            "wall_s": round(wall, 2), "episodes_per_min": round(60 * len(played) / wall, 1),
            "steps_per_s": round(sum(p["steps"] for p in played) / wall, 1),
            "peak_mib_per_process": round(max(p["peak"] for p in played) / 2 ** 20),
            "errors": sum(p["end_reason"] in benchmark.ERROR_ENDS for p in played)}


def first_observation():
    """The child of start_times: everything up to the first observation of one episode."""
    from house_sim.eval.run import load_specs
    from house_sim.kernel.engine import HouseEnv
    from house_sim.tasks.runner import build
    wanted = benchmark.WORKLOADS["default"]["specs"][0]
    spec = next(r["spec"] for r in load_specs() if r["catalog_id"] == wanted)
    config, task, _ = build(spec, 0, perception="realistic")
    HouseEnv(config, task, 0, perception="realistic").observe()


def start_times(env, folder):
    env = dict(env, HOUSE_SIM_HOUSE_CACHE=str(folder / "houses"), PYTHONPYCACHEPREFIX=str(folder / "compiled"))
    walls = []
    for _ in range(4):
        begin = time.perf_counter()
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "_start"], env=env, check=True, timeout=WAIT_S)
        walls.append(time.perf_counter() - begin)
    return {"first_s": round(walls[0], 2), "again_s": round(statistics.median(walls[1:]), 2)}


def table(doc):
    base = doc["rows"][0]["episodes_per_min"]
    lines = ["{} | {}".format(doc["machine"]["cpu_model"], doc["label"] or "no label"),
             "start to first observation: {first_s} s the first time, {again_s} s from the disk cache".format(
                 **doc["start"]),
             "", "| workers | episodes/min | speed-up | steps/s | peak MiB per process |", "|---:|---:|---:|---:|---:|"]
    return "\n".join(lines + ["| {} | {} | {:.1f}x | {} | {} |".format(
        r["workers"], r["episodes_per_min"], r["episodes_per_min"] / base, r["steps_per_s"], r["peak_mib_per_process"])
        for r in doc["rows"]])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workers", nargs="+", type=int, default=[1, 2, 4, 8, 16])
    ap.add_argument("--label", default="", help="free text kept with the numbers, e.g. 'quiet machine'")
    ap.add_argument("--out", help="the JSON file (default results/bench/throughput_<time>.json)")
    ap.add_argument("--tiny", action="store_true", help="one episode of three steps: a check of the tool, no result")
    args = ap.parse_args(argv)
    if min(args.workers) < 1:
        ap.error("--workers must be at least 1")
    before, code = dict(os.environ), benchmark.code_state()
    with tempfile.TemporaryDirectory() as tmp:
        env, _ = benchmark.child_env(Path(tmp) / "home")
        (Path(tmp) / "home").mkdir()
        start = start_times(env, Path(tmp))
        os.environ.clear()
        os.environ.update(env)              # the workers inherit it
        try:
            rows = [row(n, measure(n, [(e, 3 if args.tiny else None) for e in episodes(n, args.tiny)]))
                    for n in args.workers]
        finally:
            os.environ.clear()
            os.environ.update(before)
    doc = {"format": FORMAT, "label": args.label or ("tiny: not a result" if args.tiny else ""), "start": start,
           "rows": rows, "machine": benchmark.machine_info(), "code": code}
    name = time.strftime("throughput_%Y%m%dT%H%M%S.json")
    out = Path(args.out) if args.out else benchmark.ROOT / "results" / "bench" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print("{}\n\nwritten: {}".format(table(doc), out))
    return 1 if any(r["errors"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(first_observation() if sys.argv[1:] == ["_start"] else main())
