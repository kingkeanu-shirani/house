"""Verdict changes of a gate record's trials against the previous record's, with each changed wrong plan's reasons and
labels side by side (the merge gate's attribution aid; tier1_gate.trial_verdict is the gate's own definition).

usage: python verdict_changes.py PREV_DIR (CUR_DIR | CHUNKS_DIR) [--json OUT]
CUR_DIR: a gate record folder (specs_own.jsonl, specs_realistic.jsonl); CHUNKS_DIR: a running record's
<work>/chunks folder (own_*.jsonl, real*_*.jsonl), for a look before the record ends."""
import glob
import json
import os
import sys
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools", "orchestration"))
import tier1_gate as G  # noqa: E402


def rows_of(paths):
    out = {}
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    out[(r["key"], r["seed"])] = r
    return out


def main():
    prev_dir, cur = sys.argv[1], sys.argv[2]
    changes, counts = [], Counter()
    for mode in ("own", "realistic"):
        prev = rows_of([os.path.join(prev_dir, "specs_{}.jsonl".format(mode))])
        if os.path.exists(os.path.join(cur, "specs_{}.jsonl".format(mode))):
            now = rows_of([os.path.join(cur, "specs_{}.jsonl".format(mode))])
        else:
            pat = "own_*.jsonl" if mode == "own" else "real*_*.jsonl"
            now = rows_of(sorted(glob.glob(os.path.join(cur, pat))))
        counts[mode + " trials"] = len(now)
        for k in sorted(now):
            a, b = prev.get(k), now[k]
            if a is None:
                counts[mode + " new"] += 1
                continue
            va, vb = G.trial_verdict(a), G.trial_verdict(b)
            if G.trial_state(a) != G.trial_state(b):
                counts[mode + " state changes"] += 1
            if va == vb:
                continue
            wrong = []
            for wa, wb in zip(a.get("wrong") or [], b.get("wrong") or []):
                if wa.get("reasons") != wb.get("reasons") or (wa.get("fails"), wa.get("ran")) != (wb.get("fails"),
                                                                                                  wb.get("ran")):
                    wrong.append({"name": wa.get("name"), "reasons": [wa.get("reasons"), wb.get("reasons")],
                                  "labels": [wa.get("labels"), wb.get("labels")]})
            changes.append({"mode": mode, "key": k[0], "seed": k[1], "file": b.get("file"),
                            "fields": [x for x in va if va[x] != vb[x]], "passed": [a.get("passed"), b.get("passed")],
                            "wrong": wrong})
            counts[mode + " verdict changes"] += 1
    by_spec = Counter((c["key"], c["mode"]) for c in changes)
    print(dict(counts))
    for (key, mode), n in sorted(by_spec.items()):
        c = next(x for x in changes if x["key"] == key and x["mode"] == mode)
        print(" ", key, mode, n, "trial(s)", c["file"], c["fields"], c["passed"])
        for w in c["wrong"][:3]:
            print("     ", w["name"][:60], "|", w["reasons"][0], "->", w["reasons"][1])
    if "--json" in sys.argv:
        with open(sys.argv[sys.argv.index("--json") + 1], "w", encoding="utf-8", newline="\n") as f:
            json.dump({"counts": dict(counts), "changes": changes}, f, indent=1)
            f.write("\n")


if __name__ == "__main__":
    main()
