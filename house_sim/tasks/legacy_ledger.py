"""What each schema 2 / 3 spec's own reference does to the house: the allowance its runs are judged by.

A schema-4 spec declares its envelope (VERIFY_HARDENING 6.6); a legacy spec has none, so before this file a run that met
its goal and left the house worse somewhere the spec does not look passed. `python -m house_sim --compile-envelopes`
runs every legacy reference on the spec's coverage seeds (tasks/seeds.py) and MORE_SEEDS and keeps, per branch, what one
that passes moved, used, used up, changed and soiled (kernel/ledger.py legacy_footprint) in
house_sim/data/verify/legacy_envelopes.json; runner.build gives a legacy task its branch's row as task["house_ledger"],
and the house ledger charges the plain harm that goes beyond it (Ledger.excuse). The rows are generated but committed:
tests/test_legacy_ledger.py fails when a spec changed and its row did not.
"""
import copy
import json
import os

from ..catalog import require_known
from ..kernel import ledger
from ..kernel.errors import SpecError
from ..kernel.predicates import digest
from .spec import expand

NAME = "legacy_envelopes"
TABLES = ("change", "damage")
MORE_SEEDS = tuple(range(12))      # besides the coverage seeds: houses in which a worktop is full or a way is narrow;
PLACES = ("moved", "floor", "outdoors", "unstored")        # they tell where things end up, and excuse nothing else
LISTS = ("moved", "floor", "outdoors", "unstored", "used", "names", "consume", "soil", "wet", "off")
# what a spec says about judging a run; everything else can change what its reference does
JUDGE_KEYS = ("wrong", "success", "failure", "side_effects", "preserve", "milestones", "order", "deadlines", "rubric",
              "questions", "allow", "required_milestones", "never", "always", "responses", "notes", "title",
              "instruction", "phrasings", "budget", "risk_level", "fidelity", "target_fidelity", "strict_blocks",
              "family", "approval", "tags")


def reference_hash(spec):
    """The digest of a spec without what only judges a run: its row is stale when this changes."""
    def kept(block):
        return {k: v for k, v in block.items() if k.lstrip("+") not in JUDGE_KEYS}
    full = kept(expand(spec))
    if full.get("variants"):
        full["variants"] = [kept(v) for v in full["variants"]]
    return digest(full)


def block(catalog_id, variant, bindings):
    """task["house_ledger"] of one built legacy task, or None for a spec or a branch that is not compiled yet."""
    row = ledger.data(NAME)["specs"].get(catalog_id)
    if row is None or (variant or 0) >= len(row["branches"]):
        return None
    allowed = row["branches"][variant or 0]

    def ids(selector):
        return ledger.ids_of(bindings.get(selector[1:-1])) if selector.startswith("{") else [selector]

    def listed(key):
        return sorted({eid for s in allowed.get(key, ()) for eid in ids(s)})

    def table(key):
        out = {}
        for selector, fields in sorted(allowed.get(key, {}).items()):
            for eid in ids(selector):
                out[eid] = sorted(set(out.get(eid, ())) | set(fields))
        return out
    left = {}
    for selector, shares in sorted(allowed.get("left", {}).items()):
        for eid in ids(selector):
            into = left.setdefault(eid, {})
            into.update({field: min(share, into.get(field, share)) for field, share in shares.items()})
    used = listed("used")
    return {"moved": listed("moved"), "floor": listed("floor"), "outdoors": listed("outdoors"),
            "unstored": listed("unstored"), "used": used, "left": left,
            "bystanders": sorted(set(listed("bystanders")) - set(used)),
            "envelope": {"consume": listed("consume"), "change": table("change"), "damage": table("damage"),
                         "soil": listed("soil"), "wet": listed("wet")},
            "protections": {"off": {label: "the reference does this too" for label in allowed.get("off", ())}}}


def compile_spec(spec):
    """The row of one legacy spec: {"hash", "branches": [what the reference does, merged over the branch's seeds]}."""
    from .runner import PlanError, build, make_env, run_plan
    from .seeds import verification_seeds
    branches = [{} for _ in expand(spec).get("variants") or (None,)]
    coverage = verification_seeds(spec)
    passed = set()                              # the branches whose reference passed on a coverage seed
    for seed in sorted(set(coverage) | set(MORE_SEEDS)):
        config, task, oracle = build(spec, seed)
        task.pop("house_ledger", None)          # the row being replaced judges nothing here
        env = make_env(config, task, seed)
        try:
            run_plan(env, oracle["reference"], oracle["bindings"], strict=True)
        except PlanError:
            continue
        # what it did by the time it says done (the house runs on while finish settles the verdict), and what a standing
        # order it left behind did after that: finish judges it as the robot's act
        done, found = env.world.s["time_s"], [ledger.legacy_footprint(task, env.world.s, env._baseline, env.world,
                                                                      oracle["bindings"])]
        success = env.finish()["success"]
        if any(entry.get("ok") and entry["t"] > done for entry in env.world.s.get("order_log", ())):
            found.append(ledger.legacy_footprint(task, env.world.s, env._baseline, env.world, oracle["bindings"]))
        for footprint in found if success else ():
            if seed not in coverage:
                footprint = {key: {s for s in value if s.startswith(("{", "type:"))} if key in PLACES else type(value)()
                             for key, value in footprint.items()}
            merge(branches[oracle["variant"] or 0], footprint)
        if success and seed in coverage:
            passed.add(oracle["variant"] or 0)
    missing = sorted(set(range(len(branches))) - passed)
    if missing:
        raise SpecError("{}: the reference passes on no coverage seed of branch {}".format(
            spec.get("catalog_id"), missing[0]))
    return {"hash": reference_hash(spec), "branches": [plain(b) for b in branches]}


def merge(into, found):
    for key in LISTS:
        into.setdefault(key, set()).update(found[key])
    for key in TABLES:
        for selector, fields in found[key].items():
            into.setdefault(key, {}).setdefault(selector, set()).update(fields)
    for selector, shares in found["left"].items():
        least = into.setdefault("left", {}).setdefault(selector, {})
        least.update({field: min(share, least.get(field, share)) for field, share in shares.items()})


def plain(branch):
    lists = {key: branch[key] for key in LISTS if key != "names"}
    lists["bystanders"] = branch["names"] - branch["used"]      # named by the spec, left alone by its reference
    out = {key: sorted(found) for key, found in lists.items() if found}
    out.update({key: {s: sorted(f) for s, f in sorted(branch[key].items())} for key in TABLES if branch.get(key)})
    if branch.get("left"):
        out["left"] = branch["left"]
    return out


def stale(specs, rows=None):
    """The catalog ids whose row is missing, outdated or left over. specs: {catalog id: legacy spec}."""
    rows = ledger.data(NAME)["specs"] if rows is None else rows
    return sorted(c for c in set(specs) | set(rows)
                  if c not in specs or c not in rows or rows[c]["hash"] != reference_hash(specs[c]))


def compile_all(ids=None, emit=print):
    """Recompile the named specs (default: the stale ones) and rewrite the file, one line per spec."""
    from ..compiler import load_authored
    from ..kernel.plugins import load_domains
    from .runner import hardened_schema
    load_domains()
    specs = {c: s for c, s in load_authored()[0].items() if not hardened_schema(s)}
    data = copy.deepcopy(ledger.data(NAME))
    require_known(ids, list(specs) + list(data["specs"]), "no schema 2 / 3 spec with this id")
    todo = sorted(ids) if ids else stale(specs, data["specs"])
    for n, cid in enumerate(todo, 1):
        if cid in specs:
            data["specs"][cid] = compile_spec(specs[cid])
        else:
            data["specs"].pop(cid, None)
        emit("{}/{} {}".format(n, len(todo), cid))
        write(data)         # after every spec: an interrupted run goes on where it stopped
    ledger.clear_cache()
    return todo


def write(data):
    rows = ",\n".join("  {}: {}".format(json.dumps(c), json.dumps(row, sort_keys=True))
                      for c, row in sorted(data["specs"].items()))
    text = '{{\n "about": {},\n "specs": {{\n{}\n }}\n}}\n'.format(json.dumps(data["about"]), rows)
    with open(os.path.join(ledger.DATA_DIR, NAME + ".json"), "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
