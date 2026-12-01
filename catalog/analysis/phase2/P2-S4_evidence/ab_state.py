"""A/B the final states (reference, idle, every wrong plan) of trials on the previous record's tree and the merged
tree, and print the state paths that differ, grouped by their top-level section (the P2-S4 merge gate's attribution
of the state-digest changes; dump_trial.py is P2-S2_evidence's).

usage: python ab_state.py OLD_TREE NEW_TREE SCRATCH OUT.json CID:SEED:MODE ...
"""
import json
import os
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
DUMP = os.path.join(HERE, "..", "P2-S2_evidence", "dump_trial.py")


def diff(x, y, p="", out=None):
    out = [] if out is None else out
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y)):
            diff(x.get(k, "<absent>"), y.get(k, "<absent>"), p + "." + str(k), out)
    elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        for i, (u, v) in enumerate(zip(x, y)):
            diff(u, v, p + "[%d]" % i, out)
    elif x != y:
        out.append(p)
    return out


def shape(path):
    """A path with entity ids and list indexes folded: .entities.<e>.waste, .logs.mess_flows[]."""
    parts = path.split(".")
    if len(parts) > 2 and parts[1] in ("entities", "people", "pets"):
        parts[2] = "<id>"
    return ".".join(parts).split("[")[0]


def main():
    old, new, scratch, out_path = sys.argv[1:5]
    rows, total = [], Counter()
    for item in sys.argv[5:]:
        cid, seed, mode = item.split(":")
        dumps = {}
        for name, tree in (("old", old), ("new", new)):
            path = os.path.join(scratch, "ab_{}_{}_{}_{}.json".format(cid, seed, mode, name))
            subprocess.run([sys.executable, DUMP, tree, cid, seed, mode, path], check=True, capture_output=True)
            with open(path, encoding="utf-8") as f:
                dumps[name] = json.load(f)
        a, b = dumps["old"], dumps["new"]
        paths = {"reference": diff(a["reference"], b["reference"]), "idle": diff(a["idle"], b["idle"])}
        for i, (x, y) in enumerate(zip(a["wrong"], b["wrong"])):
            paths["wrong[%d]" % i] = diff(x, y)
        shapes = Counter(shape(p) for ps in paths.values() for p in ps)
        total.update(shapes.keys())
        rows.append({"trial": item, "passed": [a["passed"], b["passed"]], "shapes": dict(shapes),
                     "paths": {k: v[:40] for k, v in paths.items()}})
        print(item, [a["passed"], b["passed"]], dict(shapes.most_common(12)))
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"rows": rows, "shapes_in_trials": dict(total)}, f, indent=1)
        f.write("\n")


if __name__ == "__main__":
    main()
