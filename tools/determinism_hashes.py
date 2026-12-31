"""Determinism hash set: run it before and after a change that must not change behaviour; every hash must be equal.

usage (cwd = the tree to measure):
  python tools/determinism_hashes.py OUT.json [--workers N] [--seeds N] [--specs ID,ID] [--paths harness,verifier,world]
  python tools/determinism_hashes.py --compare A.json B.json

Three paths, each case in its own process (PYTHONHASHSEED=0, PYTHONDONTWRITEBYTECODE=1, HOUSE_SIM_RUN_CACHE=0,
HOUSE_SIM_HOUSE_CACHE=off, a fresh empty HOME, no HOUSE_SIM_* or PYTHON* variable of the calling shell):
* harness: house_sim.eval.run.run_episode as tools/benchmark.py runs it (realistic perception, the spec's own camera,
  a fixed nonce per case) for spec x seed x agent (oracle; random capped at 60 steps). Per episode: steps, end reason,
  success, sim time, a sha256 over the returned result of every top-level step of the agent's env (the one
  run_episode passes to episode_start), one over that env's world-state digest after each of those steps, and that
  env's state digest once run_episode returns (after a schema-4 spec's settle and look-ahead; an episode with no step
  gives its start state). Only the agent's env is hashed: the houses the harness builds and steps beside it (a
  schema-4 spec's hardening references, idle counterfactual and branch-diff references, a privileged agent's
  shadow) are not.
* verifier: tools/evidence_replay.run_fingerprint(spec, seeds): the reference plan in the verifier's own mode. Hashed:
  the spec hash, the idle projection and every seed's build, task, trace, steps, observations, refusals and final
  state; not the record's build_generator, a hash of the source that any code edit changes.
* world: a generated house (seed) run for 48 simulated hours in 1 h waits, every system ticking, with realistic
  perception and the geometric camera. After each hour three things are hashed: the wait's result, the world-state
  digest and a `look`'s result. Each step's result carries the observation an agent gets (observe_on_step), so the
  hashes follow what the robot sees. This is the path idle-system skipping, copy reduction and signature caching
  touch most.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

SPECS = ["T-442191e0145b6b-01", "T-48266979ae98d3-01", "T-60511a600e1d8d-01", "A-d66994a566899c-01",
         "T-108baebbfdf256-01", "X-bc4e8d373e62c5-01", "T-92f2736b7f949c-01", "T-6907cdd35852b0-01",
         "A-04b40946bea880-01"]
PATHS = ["harness", "verifier", "world"]
RANDOM_CAP = 60
WORLD_SEEDS = 5
WORLD_HOURS = 48


def canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"),
                      default=lambda o: sorted(o, key=repr) if isinstance(o, (set, frozenset)) else repr(o))


def episode(cid, seed, agent_name):
    from house_sim.eval import run as harness
    from house_sim.eval.agents import make_agent
    from house_sim.eval.run import load_specs, run_episode
    from house_sim.kernel import engine, realism
    from house_sim.tasks.verify import digest
    results, states, agent_env = hashlib.sha256(), hashlib.sha256(), [None]
    original, original_start = engine.HouseEnv.step, harness.episode_start
    depth = [0]

    def start(env, *a, **k):        # the agent's env; a house built or stepped before it is never hashed
        agent_env[0] = env
        return original_start(env, *a, **k)

    def step(self, *a, **k):
        if depth[0] or self is not agent_env[0]:      # only the agent env's top-level steps
            return original(self, *a, **k)
        depth[0] += 1
        try:
            out = original(self, *a, **k)
        finally:
            depth[0] -= 1
        results.update(canon(out).encode())
        states.update(digest(self.world.s).encode())
        return out

    engine.HouseEnv.step, harness.episode_start = step, start
    try:
        record = next(r for r in load_specs() if r["catalog_id"] == cid)
        nonce = hashlib.sha256("determinism:{}:{}".format(cid, seed).encode()).hexdigest()[:32]
        ep = {"catalog_id": cid, "split": "dev", "seed": seed, "seed_tag": "dev:{}".format(seed), "phrasing": None,
              "perception": "realistic", realism.NONCE_KEY: nonce}
        caps = {"max_steps": RANDOM_CAP if agent_name == "random" else None}
        rec = run_episode(record, ep, make_agent(agent_name, seed=seed), caps=caps)
    finally:
        engine.HouseEnv.step, harness.episode_start = original, original_start
    if agent_env[0] is None:
        raise RuntimeError("run_episode never reached episode_start: {} seed {} ({})".format(
            cid, seed, rec.get("end_reason")))
    return {"steps": rec["steps"], "end": rec["end_reason"], "success": rec["success"], "sim_time_s": rec["sim_time_s"],
            "results": results.hexdigest(), "states": states.hexdigest(), "final": digest(agent_env[0].world.s)}


def verifier(cid, nseeds):
    sys.path.insert(0, os.path.join(os.getcwd(), "tools"))
    from house_sim.eval.run import load_specs
    import evidence_replay
    spec = next(r for r in load_specs() if r["catalog_id"] == cid)["spec"]
    fp = evidence_replay.run_fingerprint(spec, seeds=list(range(nseeds)))
    # not fp["digest"]: it also hashes build_generator, the source of every house_sim file, which any code edit moves
    behaviour = {k: fp.get(k) for k in ("spec_hash", "mode", "seeds", "idle")}
    return {"digest": hashlib.sha256(canon(behaviour).encode()).hexdigest(),
            "seeds": {s: row.get("final") or row.get("error") for s, row in fp["seeds"].items()}}


def world(seed, hours):
    from house_sim.generator import generate_house
    from house_sim.kernel.engine import HouseEnv
    from house_sim.tasks.verify import digest
    env = HouseEnv(generate_house(seed), seed=seed, trace=False, camera="geometric", perception="realistic")
    waits, states, looks = hashlib.sha256(), hashlib.sha256(), hashlib.sha256()
    for _ in range(hours):
        waits.update(canon(env.step("wait", seconds=3600)).encode())
        states.update(digest(env.world.s).encode())
        looks.update(canon(env.step("look")).encode())
    return {"waits": waits.hexdigest(), "states": states.hexdigest(), "looks": looks.hexdigest(),
            "final": digest(env.world.s)}


def one(argv):
    sys.path.insert(0, os.getcwd())
    kind, a, b = argv
    if kind == "verifier":
        return verifier(a, int(b))
    if kind == "world":
        return world(int(a), int(b))
    return episode(a, int(b), kind)


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):        # never taken as an output file name
        print(__doc__.strip())
        return 0 if argv else 2
    if argv[:1] == ["--one"]:
        print("@@" + json.dumps(one(argv[1:4])))
        return 0
    parser = argparse.ArgumentParser(usage="determinism_hashes.py OUT.json [options] | --compare A.json B.json")
    parser.add_argument("out", nargs="?")
    parser.add_argument("--compare", nargs=2)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--specs", default=",".join(SPECS))
    parser.add_argument("--paths", default=",".join(PATHS))
    args = parser.parse_args(argv)
    if (args.out is None) == (args.compare is None):
        parser.error("give OUT.json, or --compare and two files")
    if args.compare:
        try:
            a, b = (json.load(open(p, encoding="utf-8")) for p in args.compare)
        except (OSError, ValueError) as exc:
            parser.error("--compare: {}".format(exc))
        if not isinstance(a, dict) or not isinstance(b, dict) or not (a or b):
            parser.error("--compare: no cases in " + " or ".join(args.compare))
        diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        for k in diff[:40]:
            print("DIFF", k, "\n  A", a.get(k), "\n  B", b.get(k))
        failed = sorted(k for k in set(a) & set(b) if "error" in a[k] and a[k] == b[k])      # they hashed nothing
        print("cases", len(set(a) | set(b)), "differing", len(diff), "failed in both", len(failed))
        return 1 if diff or failed else 0
    nseeds, specs, paths = args.seeds, args.specs.split(","), args.paths.split(",")
    if min(nseeds, args.workers) < 1 or not set(paths) <= set(PATHS):
        parser.error("--seeds and --workers are at least 1, --paths one or more of " + ",".join(PATHS))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)      # before the work, not after it
    home = tempfile.mkdtemp(prefix="house_det_home_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HOUSE_AI_", "HOUSE_SIM_", "PYTHON"))}
    env.update(PYTHONHASHSEED="0", HOUSE_SIM_RUN_CACHE="0", HOUSE_SIM_HOUSE_CACHE="off", PYTHONIOENCODING="utf-8",
               PYTHONDONTWRITEBYTECODE="1", HOME=home, USERPROFILE=home)
    cases = []
    if "harness" in paths:
        cases += [(a, c, s) for c in specs for s in range(nseeds) for a in ("oracle", "random")]
    if "verifier" in paths:
        cases += [("verifier", c, nseeds) for c in specs]
    if "world" in paths:
        cases += [("world", s, WORLD_HOURS) for s in range(WORLD_SEEDS)]

    def run(case):
        p = subprocess.run([sys.executable, os.path.abspath(__file__), "--one"] + [str(x) for x in case], env=env,
                           cwd=os.getcwd(), capture_output=True, text=True, encoding="utf-8", errors="replace")
        line = [x for x in p.stdout.splitlines() if x.startswith("@@")]
        key = "{1}/{2}/{0}".format(*case)
        return key, json.loads(line[-1][2:]) if line else {"error": p.stderr[-800:]}

    try:
        with cf.ThreadPoolExecutor(args.workers) as ex:      # threads only wait on the child processes
            out = dict(ex.map(run, cases))
    finally:
        shutil.rmtree(home, ignore_errors=True)
    bad = {k: v for k, v in out.items() if "error" in v}
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    print("cases", len(out), "errors", len(bad), "digest", hashlib.sha256(canon(out).encode()).hexdigest())
    for k, v in list(bad.items())[:3]:
        print(k, v["error"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
