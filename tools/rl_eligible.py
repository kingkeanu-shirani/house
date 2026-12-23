"""Which authored specs RL may train on, and why the others not (house_sim/rl/tasks.py; docs/TRAINING.md).

usage: python tools/rl_eligible.py --out FILE [--gate FILE] [--workers N]

Runs every spec's reference plan on two train houses in realistic perception, joins the verification evidence
(reports/verification.jsonl), the independent review's open cheats, the held-out list and, with --gate, the integrity
gate's rows, and writes one JSON line per spec. The file is generated: never commit it, and make it again after any
change of the simulator or of a spec. Offline.
"""
import argparse
import collections
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from house_sim.catalog import read_jsonl, write_jsonl  # noqa: E402
from house_sim.eval import run  # noqa: E402
from house_sim.rl import tasks  # noqa: E402


def references(specs, workers):
    """{catalog_id: tasks.reference_run(spec)}."""
    if workers == 1:
        return {s["catalog_id"]: tasks.reference_run(s) for s in specs}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return dict(zip([s["catalog_id"] for s in specs], pool.map(tasks.reference_run, specs)))


def summary(rows):
    """The counts per reason; "only" is the specs that nothing else keeps out."""
    kinds = [sorted({w.split(":")[0] for w in row["why"]}) for row in rows]
    total = collections.Counter(kind for why in kinds for kind in why)
    only = collections.Counter(why[0] for why in kinds if len(why) == 1)
    lines = ["{} of {} specs eligible".format(sum(r["eligible"] for r in rows), len(rows))]
    for kind in sorted(total, key=lambda k: (-total[k], k)):
        lines.append("{:4d}  {} (only reason: {})".format(total[kind], kind, only[kind]))
    return lines


def main(argv=None, emit=print):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="the JSON lines file to write")
    ap.add_argument("--gate", help="the integrity gate's rows: a spec without a current pass is not eligible")
    ap.add_argument("--workers", type=int, default=2)
    args = ap.parse_args(argv)
    records = run.load_specs()
    gate = read_jsonl(args.gate) if args.gate else None         # before the slow part: a wrong path fails at once
    emit("running {} reference plans ({} workers; 11 minutes with 3)".format(len(records), args.workers))
    rows = tasks.eligibility(records, run.verification_evidence(records),
                             references([r["spec"] for r in records], args.workers), tasks.open_cheats(), gate)
    write_jsonl(args.out, rows)
    for line in summary(rows):
        emit(line)
    if gate is None:
        emit("no gate report: some of these pay for a cheat; run tools/rl_gate.py and pass its file as --gate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
