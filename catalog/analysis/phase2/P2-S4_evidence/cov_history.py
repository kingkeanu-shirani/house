"""Does a coverage walk depend on what ran before it in the same process? (P2-S4 merge gate, G6 attribution)

usage: python cov_history.py TREE FOCUS.json CID [CID ...]
Runs each CID's pass 1 and pass 2 in this process in the order given, then the first CID's pass 2 again, and prints
each pass-2 walk's call count, digest and successes of roll / undock / unpack, and whether the repeat matches."""
import json
import sys


def main():
    tree, focus_file, cids = sys.argv[1], sys.argv[2], sys.argv[3:]
    sys.path.insert(0, tree)
    from tools import fuzz
    from house_sim.kernel.plugins import load_domains
    load_domains()
    with open(focus_file, encoding="utf-8") as f:
        focus = json.load(f)
    specs = fuzz.load_spec_list(None)
    jobs = {}
    for k, (fname, index, spec) in enumerate(specs):
        if spec.get("catalog_id") in cids:
            jobs[spec["catalog_id"]] = (fname, index, spec, fuzz.SPEC_SEEDS[k % len(fuzz.SPEC_SEEDS)])

    def walk(cid):
        fname, index, spec, seed = jobs[cid]
        first = fuzz.coverage_pass1((fname, index, spec, seed))
        ref = next(e for e in first["episodes"] if e["kind"] == "reference")
        r = fuzz.coverage_pass2((fname, index, spec, seed, ref["calls"], ref["digest"], focus, fuzz.EXPLORE_STEPS))
        good = sorted(n for n, (g, _) in r["stats"].items() if g and n in ("roll", "undock", "unpack"))
        return [(e["kind"], len(e["calls"]), e["digest"][:12]) for e in r["episodes"]], good, r["episodes"]

    runs = []
    for cid in cids + cids[:1]:
        eps, good, raw = walk(cid)
        runs.append((cid, eps, good, raw))
        print(cid, eps, good)
    a, b = runs[0][3], runs[-1][3]
    for x, y in zip(a, b):
        i = next((i for i, (p, q) in enumerate(zip(x["calls"], y["calls"])) if p != q), None)
        print("repeat of", cids[0], x["kind"], "same calls" if i is None and len(x["calls"]) == len(y["calls"]) else
              "first differing call {}: {} vs {}".format(i, json.dumps(x["calls"][i])[:160] if i is not None else "",
                                                         json.dumps(y["calls"][i])[:160] if i is not None else ""))


if __name__ == "__main__":
    main()
