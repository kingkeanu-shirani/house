"""Generation-1 house digests: check or re-record tests/data/gen1_digests.json (docs/design/TIER1_SWEEP.md 14.1).

usage:
  python tools/gen1_digests.py                    recompute every pinned entry; exit 1 when one differs
  python tools/gen1_digests.py --write [--by NAME --reason TEXT] [--out FILE]
                                                  re-record the file from tasks/authored

The file pins digest(generate_house(seed, **house)) for seeds 0-19 with default options and for every distinct
generation-1 `house` block of the authored specs on the verification seeds (a block with "gen" 2 or more is a
generation-2 house: not pinned). tests/test_generator_compat.py keeps every entry equal. A change of a generation-1
house is re-recorded only in a reviewed commit that names the reason: `--write` refuses a change without --by and
--reason (a new history row); a re-record that changes nothing writes the file back unchanged. One process, every
domain loaded (HOUSE_SIM_DOMAINS unset).
"""
import argparse
import glob
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN1_FILE = "tests/data/gen1_digests.json"
FORMAT = "house-gen1-digests-v1"
DEFAULT_SEEDS = tuple(range(20))
ABOUT = ("Generation-1 house digests pinned before any tier-1 generator work (docs/design/TIER1_SWEEP.md 14.1). "
         "tests/test_generator_compat.py (GEN) must keep every entry equal; only a reviewed commit naming the round "
         "and the reason re-records this file (python tools/gen1_digests.py --write --by ID --reason TEXT).")
METHOD = ("digest = house_sim.kernel.predicates.digest(house_sim.generator.generate_house(seed, **house)) with every "
          "domain loaded (HOUSE_SIM_DOMAINS unset) and the default registry; defaults: seeds 0-19 with house {}; "
          "spec_houses: every distinct `house` block of tasks/authored/*.json after spec.expand and "
          "spec.choose_variant(spec, seed), on seeds 0, 1, 2, 41 and 97")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=1, sort_keys=True, default=str)
        f.write("\n")


def collect_specs(root):
    """[(key, spec)] for every tasks/authored/*.json spec, in file order (a repeated catalog id gets "#2", "#3")."""
    out, seen = [], Counter()
    for path in sorted(glob.glob(str(Path(root) / "tasks" / "authored" / "*.json"))):
        data = read_json(path, {})
        specs = data.get("specs", []) if isinstance(data, dict) else data
        for i, spec in enumerate(specs):
            key = spec.get("catalog_id") or "{}#{}".format(Path(path).name, i)
            seen[key] += 1
            if seen[key] > 1:
                key = "{}#{}".format(key, seen[key])
            out.append((key, spec))
    return out


def entries_from_specs(root):
    """The entries a re-record pins: [{"house", "seed", "specs"}], the defaults first, then sorted by house JSON and
    seed."""
    from house_sim.tasks.spec import choose_variant, expand
    from house_sim.tasks.verify import SEEDS
    groups = defaultdict(list)
    for key, spec in collect_specs(root):
        try:
            full = expand(spec)
        except Exception:                                   # noqa: BLE001  (a broken spec is --check's business)
            continue
        for seed in SEEDS:
            chosen, _ = choose_variant(full, seed)
            house = chosen.get("house", {}) or {}
            try:
                if int(house.get("gen") or 1) >= 2:
                    continue
            except (TypeError, ValueError):
                pass
            groups[(json.dumps(house, sort_keys=True), seed)].append(key.split("#")[0])
    entries = [{"house": {}, "seed": s, "specs": []} for s in DEFAULT_SEEDS]
    for (house, seed), keys in sorted(groups.items()):
        entries.append({"house": json.loads(house), "seed": seed, "specs": sorted(set(keys))})
    return entries


def pinned_entries(data):
    """The entries of the file's data, each with its pinned "digest"."""
    return [{"house": e.get("house", {}), "seed": e["seed"], "specs": e.get("specs", []), "digest": e["digest"]}
            for e in (data or {}).get("defaults", []) + (data or {}).get("spec_houses", [])]


def house_digest(seed, house):
    """digest(generate_house(seed, **house)), or "error:<class>: <message>" when generation raises."""
    from house_sim.generator import generate_house
    from house_sim.kernel.predicates import digest
    try:
        return digest(generate_house(seed, **house))
    except Exception as exc:                                  # noqa: BLE001
        return "error:{}: {}".format(type(exc).__name__, str(exc)[:200])


def label(entry):
    return "seed {} house {}".format(entry["seed"], json.dumps(entry["house"], sort_keys=True))[:200]


def main(argv=None):
    p = argparse.ArgumentParser(description="check (default) or --write " + GEN1_FILE)
    p.add_argument("--write", action="store_true", help="re-record the file from tasks/authored")
    p.add_argument("--by", help="--write: who records the change (history)")
    p.add_argument("--reason", help="--write: why the generation-1 houses changed (history)")
    p.add_argument("--out", help="--write: write this file instead of " + GEN1_FILE)
    args = p.parse_args(argv)
    if bool(args.by) != bool(args.reason):
        p.error("--by and --reason go together")
    os.environ.pop("HOUSE_SIM_DOMAINS", None)               # the method: every domain loaded
    sys.path.insert(0, str(ROOT))
    from house_sim.kernel.plugins import load_domains
    from house_sim.tasks.verify import SEEDS
    load_domains()
    old = read_json(ROOT / GEN1_FILE, {}) or {}
    if not args.write:
        entries = pinned_entries(old)
        changed = [e for e in entries if house_digest(e["seed"], e["house"]) != e["digest"]]
        print("generation-1 digests: {}/{} equal to {}".format(len(entries) - len(changed), len(entries), GEN1_FILE))
        for entry in changed[:20]:
            print("  changed: " + label(entry))
        return 1 if changed or not entries else 0
    entries = entries_from_specs(ROOT)
    for entry in entries:
        entry["digest"] = house_digest(entry["seed"], entry["house"])
    errors = [e for e in entries if e["digest"].startswith("error:")]
    if errors:
        for entry in errors[:20]:
            print("generation error: {}: {}".format(label(entry), entry["digest"]))
        return 1
    fresh = {"format": FORMAT, "seeds": list(SEEDS),
             "defaults": [{"seed": e["seed"], "digest": e["digest"]} for e in entries
                          if not e["house"] and not e["specs"]],
             "spec_houses": [dict(e) for e in entries if e["house"] or e["specs"]]}
    changed = sorted(k for k in fresh if old.get(k) != fresh[k])
    if changed and not args.by:
        print("{}: {} changed; a re-record names itself with --by NAME --reason TEXT".format(GEN1_FILE,
                                                                                             ", ".join(changed)))
        return 1
    data = dict(fresh, about=old.get("about", ABOUT), method=old.get("method", METHOD),
                history=list(old.get("history", [])))
    if args.by:
        data.update(about=ABOUT, method=METHOD)
    if changed:                                               # and so --by is given
        data["history"].append({"by": args.by, "date": datetime.now(timezone.utc).date().isoformat(),
                                "reason": args.reason})
    out = Path(args.out) if args.out else ROOT / GEN1_FILE
    write_json(out, data)
    print("wrote {}: {} default and {} spec-house digests{}".format(
        out, len(fresh["defaults"]), len(fresh["spec_houses"]), "" if changed else " (unchanged)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
