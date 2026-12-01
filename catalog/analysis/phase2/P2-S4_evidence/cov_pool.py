"""The same coverage pass-2 job in this process and in a pool worker: do the walks match? (P2-S4 merge gate)

usage: python cov_pool.py TREE FOCUS.json CID"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor


def main():
    tree, focus_file, cid = sys.argv[1:4]
    sys.path.insert(0, tree)
    from tools import fuzz
    from house_sim.kernel.plugins import load_domains
    load_domains()
    with open(focus_file, encoding="utf-8") as f:
        focus = json.load(f)
    specs = fuzz.load_spec_list(None)
    k, (fname, index, spec) = next((k, s) for k, s in enumerate(specs) if s[2].get("catalog_id") == cid)
    seed = fuzz.SPEC_SEEDS[k % len(fuzz.SPEC_SEEDS)]
    first = fuzz.coverage_pass1((fname, index, spec, seed))
    ref = next(e for e in first["episodes"] if e["kind"] == "reference")
    job = (fname, index, spec, seed, ref["calls"], ref["digest"], focus, fuzz.EXPLORE_STEPS)
    here = fuzz.coverage_pass2(job)
    with ProcessPoolExecutor(max_workers=1) as pool:
        there = pool.submit(fuzz.coverage_pass2, job).result()
    for name, r in (("here", here), ("pool", there)):
        print(name, [(e["kind"], len(e["calls"]), e["digest"][:12]) for e in r["episodes"]],
              sorted(n for n, (g, _) in r["stats"].items() if g and n in ("roll", "undock", "unpack")))
    for x, y in zip(here["episodes"], there["episodes"]):
        i = next((i for i, (p, q) in enumerate(zip(x["calls"], y["calls"])) if p != q), None)
        if i is not None:
            print(x["kind"], "first differing call", i)
            print("   here", json.dumps(x["calls"][i])[:220])
            print("   pool", json.dumps(y["calls"][i])[:220])
            print("   before", json.dumps(x["calls"][max(0, i - 2):i])[:400])


if __name__ == "__main__":
    main()
