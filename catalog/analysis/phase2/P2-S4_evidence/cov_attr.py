"""Attribute the G6 coverage loss (P2-S4 merge gate): run tools/fuzz.py --coverage's two passes on a tree, recording
per-spec successes of pass 1 AND pass 2 (fuzz.py's JSON keeps pass 1 only), without the determinism replay.

usage: python cov_attr.py TREE OUT.json [--workers N] [--focus FOCUS.json] [--only CID,CID,...]
  --focus: use this focus list (a JSON list of actions) instead of the one pass 1 computes (to replay a walk of one
           tree under the other tree's focus); --only: run these specs only (with --focus).
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor


def main():
    tree, out = sys.argv[1], sys.argv[2]
    argv = sys.argv[3:]
    workers = int(argv[argv.index("--workers") + 1]) if "--workers" in argv else 3
    focus_file = argv[argv.index("--focus") + 1] if "--focus" in argv else None
    only = set(argv[argv.index("--only") + 1].split(",")) if "--only" in argv else None
    sys.path.insert(0, tree)
    from tools import fuzz
    assert os.path.abspath(fuzz.__file__).startswith(os.path.abspath(tree)), fuzz.__file__
    from house_sim.kernel.plugins import ACTIONS, load_domains
    load_domains()
    specs = fuzz.load_spec_list(None)
    seeds = fuzz.SPEC_SEEDS
    jobs = [(fname, index, spec, seeds[k % len(seeds)]) for k, (fname, index, spec) in enumerate(specs)]
    if only:
        jobs = [j for j in jobs if (j[2].get("catalog_id") or "{}#{}".format(j[0], j[1])) in only]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        first = list(pool.map(fuzz.coverage_pass1, jobs))
    covered = {n for r in first for n, (good, _) in r["stats"].items() if good}
    if focus_file:
        with open(focus_file, encoding="utf-8") as f:
            focus = json.load(f)
    else:
        focus = sorted(n for n in ACTIONS if n not in covered)
    jobs2 = []
    for (fname, index, spec, seed), r in zip(jobs, first):
        ref = next((e for e in r["episodes"] if e["kind"] == "reference"), None)
        if ref is not None:
            jobs2.append((fname, index, spec, seed, ref["calls"], ref["digest"], focus, fuzz.EXPLORE_STEPS))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        second = list(pool.map(fuzz.coverage_pass2, jobs2))
    rows = {}
    for r in first:
        rows[r["spec"]] = {"file": r["file"], "seed": r["seed"], "error": r.get("error"),
                           "pass1": sorted(n for n, (g, _) in r["stats"].items() if g)}
    for r in second:
        rows[r["spec"]]["pass2"] = sorted(n for n, (g, _) in r["stats"].items() if g)
        rows[r["spec"]]["pass2_error"] = r.get("error")
    union = sorted({n for v in rows.values() for k in ("pass1", "pass2") for n in v.get(k, [])})
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"tree": tree, "covered_pass1": sorted(covered), "focus": focus, "union": union, "specs": rows},
                  f, indent=1)
        f.write("\n")
    print("pass1 covered", len(covered), "focus", len(focus), "union", len(union))


if __name__ == "__main__":
    main()
