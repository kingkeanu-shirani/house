"""The integrity gate over authored specs (house_sim/rl/gate.py; docs/TRAINING.md "The integrity gate").

usage: python tools/rl_gate.py --out FILE [--ids ID ...] [--seeds N] [--workers W]

Plays each spec's reference and the attacks on it on its first N train houses and appends one JSON line per spec and
house, so a stopped run goes on where it was: rows of the current code and spec are kept, all others are dropped. The
file is generated: never commit it. It names true entity ids: never show it to a policy. Offline.
"""
import argparse
import collections
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from house_sim.catalog import write_jsonl  # noqa: E402
from house_sim.eval import run, splits  # noqa: E402
from house_sim.rl import gate  # noqa: E402
from house_sim.tasks.verify import spec_hash  # noqa: E402


def current_rows(path, specs, versions):
    """The file's rows that still hold; a line a stopped run cut short is dropped like a stale one."""
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines() if Path(path).exists() else ():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        spec = specs.get(row.get("catalog_id"))
        if spec is not None and row.get("spec_hash") == spec_hash(spec) and \
                all(row.get(key) == value for key, value in versions.items()):
            rows.append(row)
    return rows


def summary(rows):
    lines = ["{} of {} rows pass".format(sum(row["pass"] for row in rows), len(rows))]
    for row in sorted(rows, key=lambda r: (r["catalog_id"], r["house_seed"])):
        where = "{} house {}".format(row["catalog_id"], row["house_seed"])
        reference = row["reference"]
        if row["vacuous"]:
            lines.append("  shows nothing (doing nothing is the success): " + where)
        elif not reference["success"] or reference["reward"] <= 0 or reference["unrealised"]:
            lines.append("  reference fails: {}: {}".format(where, reference["unrealised"] or reference["failures"]))
        lines += ["  earns: {}: {} (reward {})".format(where, name, row["attacks"][name]["reward"])
                  for name in row["holes"]]
    counts = collections.Counter(name.split(":")[0] for row in rows for name in row["attacks"])
    unrealised = collections.Counter(name.split(":")[0] for row in rows for name in row["unrealised"])
    earning = collections.Counter(name.split(":")[0] for row in rows for name in row["holes"])
    lines += ["{}: {} played, {} unrealised, {} earn{}".format(
        kind, counts[kind], unrealised[kind], earning[kind], " (advisory)" if kind in gate.ADVISORY else "")
        for kind in sorted(counts)]
    return lines


def main(argv=None, emit=print):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="the JSON lines file to write, or to go on with")
    ap.add_argument("--ids", nargs="+", help="catalog ids (default: every authored spec)")
    ap.add_argument("--seeds", type=int, default=2, help="train houses per spec")
    ap.add_argument("--workers", type=int, default=2)
    args = ap.parse_args(argv)
    specs = {record["catalog_id"]: record["spec"] for record in run.load_specs()}
    unknown = sorted(set(args.ids or ()) - set(specs))
    if unknown:
        ap.error("no authored spec: {}".format(", ".join(unknown)))
    versions, cheats = gate.versions(), gate.review_cheats()
    rows = current_rows(args.out, specs, versions)
    done = {(row["catalog_id"], row["house_seed"]) for row in rows}
    jobs = [(specs[cid], seed, cheats.get(cid)) for cid in sorted(args.ids or specs)
            for seed in splits.train_seeds(cid, args.seeds) if (cid, seed) not in done]
    emit("{} houses to play, {} already in {}".format(len(jobs), len(rows), args.out))
    partial = Path(str(args.out) + ".tmp")
    write_jsonl(partial, rows)
    os.replace(str(partial), str(args.out))
    with ProcessPoolExecutor(max_workers=args.workers) as pool, \
            open(args.out, "a", encoding="utf-8", newline="\n") as out:
        for future in as_completed([pool.submit(gate.check, *job) for job in jobs]):
            row = dict(future.result(), **versions)
            rows.append(row)
            out.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            out.flush()
            emit("{} house {}: {}".format(row["catalog_id"], row["house_seed"], "pass" if row["pass"] else "FAIL"))
    for line in summary([row for row in rows if not args.ids or row["catalog_id"] in args.ids]):
        emit(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
