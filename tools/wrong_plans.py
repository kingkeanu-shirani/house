"""Show what the verifier checks for one spec on one seed: idle, the reference plan, and every wrong plan with the
labels it leaves unmet (why it fails). A quick look, offline and standard library only; a spec's verification is
`python -m house_sim --check` (five seeds, more gates).

usage: python tools/wrong_plans.py SPEC_ID [SEED] [--file tasks/authored/<file>.json]
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from house_sim.compiler import read_specs  # noqa: E402
from house_sim.tasks.verify import run_trial  # noqa: E402


def find_spec(catalog_id, path=None):
    """The authored spec with this catalog id, from `path` or from every file in tasks/authored."""
    files = [Path(path)] if path else sorted((ROOT / "tasks" / "authored").glob("*.json"))
    for f in files:
        for spec in read_specs(f):
            if spec.get("catalog_id") == catalog_id:
                return spec
    raise SystemExit("no authored spec with catalog id {}".format(catalog_id))


def report(spec, seed):
    """The trial's lines: idle, the reference, each wrong plan with its unmet labels, and the verdict."""
    tr = run_trial(spec, seed, capture={})
    if "error" in tr:
        raise SystemExit("the trial of {} on seed {} did not finish: {}".format(spec["catalog_id"], seed, tr["error"]))
    lines = [
        "spec: {} | {} | seed {} | fidelity {} | variant {}".format(
            spec["catalog_id"], spec.get("title"), seed, spec.get("fidelity"), tr.get("variant")),
        "idle (do nothing):        goal met = %s" % (not tr["idle_fails"]),
        "reference plan:           goal met = %s  (%s steps, %s s sim)" % (
            tr["reference_passes"], tr.get("reference_steps"), tr.get("reference_time_s")),
    ]
    for w in tr["wrong"]:
        lines.append("wrong plan %r:" % w["name"])
        lines.append("   ran fully=%s fails=%s  goal_fraction=%s  failure reasons=%s" % (
            w["ran"], w["fails"], w["goal_fraction"], w.get("reasons")))     # schema 4 names labels only
        lines.append("   labels: %s" % (w["labels"],))
        if w.get("refused"):
            lines.append("   refused: %s" % (w["refused"],))
    lines.append("verdict (initial fails, idle fails, reference passes, every wrong plan fails): %s" % tr["passed"])
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("spec_id", help="catalog id, e.g. T-902505feb41f4e-01")
    ap.add_argument("seed", nargs="?", type=int, default=0)
    ap.add_argument("--file", help="the authored file holding the spec (default: search tasks/authored)")
    args = ap.parse_args(argv)
    start = time.time()
    try:
        spec = find_spec(args.spec_id, args.file)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))
    print("\n".join(report(spec, args.seed)))
    print("[wall %.1fs]" % (time.time() - start))


if __name__ == "__main__":
    main()
