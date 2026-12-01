"""Where a coverage walk's success of one action goes (P2-S4 merge gate, G6 attribution).

usage: python cov_step.py record TREE CID FOCUS.json OUT.json   -- the spec's pass-2 walks on TREE under FOCUS (calls)
       python cov_step.py replay TREE WALKS.json ACTION          -- replay those calls on TREE: every step's (ok,
                                                                    message) beside the recorded one; the first
                                                                    difference and ACTION's results
"""
import json
import sys


def results(env, calls):
    """Replay calls (fuzz.replay_calls' handle rules) and return each step's (action, ok, message)."""
    realism = env.realism
    if realism is not None:
        env.raw_results = True
    out = []
    for call in calls:
        if call[0] == "observe":
            env.observe()
        elif call[0] == "phase_done":
            env.phase_done()
        else:
            _, action, target, destination, kwargs = call
            if realism is not None:
                target, destination, kwargs = (realism.to_handles(target), realism.to_handles(destination),
                                               realism.to_handles(kwargs))
            try:
                r = env.step(action, target, destination, **kwargs)
                out.append([action, bool(r.get("ok")), str(r.get("message"))[:160], call[2]])
            except Exception as exc:  # noqa: BLE001
                env.world.rollback()
                out.append([action, False, "EXC {}".format(exc)[:160], call[2]])
    return out


def main():
    mode, tree = sys.argv[1], sys.argv[2]
    sys.path.insert(0, tree)
    from tools import fuzz
    from house_sim.kernel.plugins import load_domains
    load_domains()
    specs = fuzz.load_spec_list(None)
    seeds = fuzz.SPEC_SEEDS
    if mode == "record":
        cid, focus_file, out = sys.argv[3], sys.argv[4], sys.argv[5]
        k, (fname, index, spec) = next((k, s) for k, s in enumerate(specs) if s[2].get("catalog_id") == cid)
        seed = seeds[k % len(seeds)]
        with open(focus_file, encoding="utf-8") as f:
            focus = json.load(f)
        if "--fresh" in sys.argv:       # pass 1 in another process: pass 2 runs in a process that never ran pass 1
            from concurrent.futures import ProcessPoolExecutor
            with ProcessPoolExecutor(max_workers=1) as pool:
                first = pool.submit(fuzz.coverage_pass1, (fname, index, spec, seed)).result()
        else:
            first = fuzz.coverage_pass1((fname, index, spec, seed))
        ref = next(e for e in first["episodes"] if e["kind"] == "reference")
        second = fuzz.coverage_pass2((fname, index, spec, seed, ref["calls"], ref["digest"], focus, fuzz.EXPLORE_STEPS))
        walks = []
        for ep in second["episodes"]:
            env, _ = fuzz._spec_env(spec, seed)
            walks.append({"kind": ep["kind"], "calls": ep["calls"], "results": results(env, ep["calls"])})
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"cid": cid, "file": fname, "index": index, "seed": seed, "walks": walks}, f, indent=1)
            f.write("\n")
        for w in walks:
            print(w["kind"], [r[:3] for r in w["results"] if r[1] and r[0] in ("roll", "unpack", "undock")])
    else:
        walks_file, action = sys.argv[3], sys.argv[4]
        with open(walks_file, encoding="utf-8") as f:
            data = json.load(f)
        spec = specs[[s[2].get("catalog_id") for s in specs].index(data["cid"])][2]
        for w in data["walks"]:
            env, _ = fuzz._spec_env(spec, data["seed"])
            got = results(env, w["calls"])
            diff = next((i for i, (a, b) in enumerate(zip(w["results"], got)) if a[:3] != b[:3]), None)
            print(w["kind"], "steps", len(got), "first difference at step", diff)
            if diff is not None:
                print("   recorded", w["results"][diff], "\n   now     ", got[diff])
            for a, b in zip(w["results"], got):
                if a[0] == action and (a[1] or b[1]):
                    print("  ", action, "recorded", a[1:3], "now", b[1:3], "target", a[3])


if __name__ == "__main__":
    main()
