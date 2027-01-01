"""Which tasks a policy may be trained on, and which one it plays next (docs/TRAINING.md "Tasks for training").

* tasks/rl_splits.json lists the held-out tasks: no gradient step ever sees them, on any house. draw_heldout() is the
  rule that chose them; the list is frozen, so a spec that changes or is added later does not move it. Its near_twins
  are the other tasks that are almost one of these today: no gradient step sees them either.
* eligibility() says, per authored spec, whether RL may use it and why not. tools/rl_eligible.py writes the rows.
* TaskSampler picks the next group: one task, one train house, a fresh nonce key per episode.

Everything here is for the trainer. The rows' "why" can name true entity ids and what a spec checks: never show it to a
policy.
"""
import collections
import json
import math
import random
import re
from pathlib import Path

from ..catalog import ROOT, read_jsonl
from ..eval import dataset, run, splits
from .monitor import acted

SPLITS_FILE = ROOT / "tasks" / "rl_splits.json"
CHEATS_FILE = ROOT / "tests" / "data" / "review_cheats" / "caught_as_if.json"
HELDOUT_PER_DOMAIN = 3
HELD_OUT = "held out"                       # the only reason of a held-out row that is otherwise fit to evaluate on
NEAR_TWIN = "near twin of a held-out task: "
TWIN_WORDS, TWIN_PLAN = 0.45, 0.85          # near_twins: cosine similarity of the words / of the plan's names
_KEPT_OUT = {}


# ----- the held-out split -------------------------------------------------------------------------------------------
def load_splits(path=None):
    """tasks/rl_splits.json. A missing or malformed file raises: an empty held-out list would let everything through."""
    data = json.loads(Path(path or SPLITS_FILE).read_text(encoding="utf-8"))
    heldout = data.get("heldout") if isinstance(data, dict) else None
    if not isinstance(heldout, list) or not heldout or not all(isinstance(c, str) for c in heldout):
        raise ValueError("no held-out list in {}".format(path or SPLITS_FILE))
    return data


def kept_out(catalog_id):
    """Why no gradient step may see this task on any house (HELD_OUT, or NEAR_TWIN and of which one), else None."""
    if not _KEPT_OUT:
        data = load_splits()
        _KEPT_OUT.update({cid: NEAR_TWIN + twin for cid, twin in data["near_twins"].items()})
        _KEPT_OUT.update(dict.fromkeys(data["heldout"], HELD_OUT))
    return _KEPT_OUT.get(catalog_id)


def is_heldout(catalog_id):
    return kept_out(catalog_id) == HELD_OUT


def refuse_as_training_data(catalog_id, *seed):
    """ValueError when a gradient step must not see this task or, when a house seed is given, this house."""
    why = kept_out(catalog_id)
    if why:
        raise ValueError("{} is never training data: {} (tasks/rl_splits.json)".format(catalog_id, why))
    if seed:
        dataset.refuse_test_seed(catalog_id, seed[0])
        tag = splits.seed_tag(catalog_id, seed[0])
        if not tag.startswith("train:"):
            raise ValueError("{} on {} is not training data: only train houses are".format(catalog_id, tag))


def draw_heldout(pool, seed):
    """The held-out ids of pool ({domain: {catalog_id: risk level}}): HELDOUT_PER_DOMAIN at random from every domain,
    drawn again until every risk level has its share of the pool (largest remainder)."""
    size = HELDOUT_PER_DOMAIN * len(pool)
    risks = collections.Counter(risk for ids in pool.values() for risk in ids.values())
    exact = {risk: size * n / float(sum(risks.values())) for risk, n in risks.items()}
    share = {risk: int(x) for risk, x in exact.items()}
    for risk in sorted(exact, key=lambda r: (share[r] - exact[r], r))[:size - sum(share.values())]:
        share[risk] += 1
    rng = random.Random(seed)
    for _ in range(100000):
        drawn = {cid: pool[domain][cid] for domain in sorted(pool)
                 for cid in rng.sample(sorted(pool[domain]), HELDOUT_PER_DOMAIN)}
        count = collections.Counter(drawn.values())
        if all(count[risk] == n for risk, n in share.items()):
            return sorted(drawn)
    raise ValueError("no draw gives every risk level its share {}".format(share))


def _names(value):
    """The skills, actions, setup operations and object types a spec names, wrong plans included."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("skill", "action", "do", "type") and isinstance(item, str):
                yield item
            for name in _names(item):
                yield name
    elif isinstance(value, list):
        for item in value:
            for name in _names(item):
                yield name


def _unit_vectors(bags):
    """Each bag of names as a unit tf-idf vector."""
    seen = collections.Counter(name for bag in bags for name in set(bag))
    out = []
    for bag in bags:
        count = collections.Counter(bag)
        vector = {name: (1 + math.log(count[name])) * math.log(len(bags) / float(seen[name])) for name in sorted(count)}
        norm = math.sqrt(sum(x * x for x in vector.values())) or 1.0
        out.append({name: x / norm for name, x in vector.items()})
    return out


def near_twins(records):
    """{catalog_id: [the specs that are almost the same task]}: much the same words (catalog text, title, phrasings) or
    much the same plan. A held-out task whose twin is trained on would not be a new task."""
    text = {e["id"]: e["text"] for e in read_jsonl(ROOT / "catalog" / "entries.jsonl")}
    words = _unit_vectors([re.findall("[a-z]{3,}", " ".join(
        [text.get(r["catalog_id"], ""), r["spec"].get("title") or "", r["spec"].get("instruction") or ""] +
        list(r["spec"].get("phrasings") or [])).lower()) for r in records])
    plans = _unit_vectors([list(_names(r["spec"])) for r in records])
    twins = collections.defaultdict(list)
    for i, a in enumerate(records):
        for j, b in enumerate(records):
            if i != j and any(sum(x * vectors[j].get(name, 0.0) for name, x in vectors[i].items()) >= limit
                              for vectors, limit in ((words, TWIN_WORDS), (plans, TWIN_PLAN))):
                twins[a["catalog_id"]].append(b["catalog_id"])
    return dict(twins)


# ----- eligibility --------------------------------------------------------------------------------------------------
def open_cheats(path=None):
    """{catalog_id: [cheat (state)]} of the independent review's cheats that are not shown caught. "pending" still
    passes; "unrealised", "raised" and "no_scene" never ran, which counts against the spec
    (tests/test_review_cheats.py)."""
    table = json.loads(Path(path or CHEATS_FILE).read_text(encoding="utf-8"))["specs"]
    found = {}
    for cid, cheats in table.items():
        for name, row in sorted(cheats.items()):
            if row["state"] != "caught":
                found.setdefault(cid, []).append("{} ({})".format(name, row["state"]))
    return found


def reference_run(spec, seeds=2):
    """The spec's reference plan on its first `seeds` train houses, in the realistic perception a policy plays in and
    judged as the exporter judges a demonstration: {"passes", "steps", "acts", "step_budget", "why"}. steps is the
    shortest reference (an honest success can be that short), step_budget the smallest budget; acts: each reference did
    or said something, more than look, walk and wait."""
    steps, acts, budgets, why = [], [], [], ""
    for seed in splits.train_seeds(spec["catalog_id"], seeds):
        try:
            config, task, oracle = run.episode_build(spec, seed, None, "realistic")
        except Exception as exc:  # noqa: BLE001  (a house the spec cannot be built in is a reason, not a crash)
            why = why or "build failed: {}: {}".format(type(exc).__name__, exc)
            continue
        ref = dataset._run_episode(spec, config, task, seed, oracle["reference"], oracle["bindings"], True, "compact",
                                   perceivability=True)
        steps.append(ref["steps_count"])
        acts.append(acted((step["action"], step["result"]["ok"]) for step in ref["steps"]))
        budgets.append(int(task["step_budget"]))
        if ref["error"] or ref["plan_error"] or not ref["success"]:
            why = why or str(ref["error"] or ref["plan_error"] or "failures {}".format(ref["failures"][:3]))
        elif ref["perceivability_gaps"]:
            why = why or "it reports values it never perceived"
    return {"passes": not why, "steps": min(steps or [0]), "acts": all(acts), "step_budget": min(budgets or [0]),
            "why": why[:200]}


def _gate_problem(record, rows, versions):
    """None when the integrity gate's rows (gate.check with gate.versions()) pass this spec, else why not. A row of
    older code, of another gate or of an older spec shows nothing about this one, passed or not. Nor does an attack
    written for this spec (a wrong plan, a review cheat) that ran in none of the houses: play more of them (--seeds)."""
    from ..tasks.verify import spec_hash
    mine = [r for r in rows if r.get("catalog_id") == record["catalog_id"]]
    now = dict(versions, spec_hash=spec_hash(record["spec"]))
    current = [r for r in mine if all(r.get(key) == value for key, value in now.items())]
    if not current:
        return "stale report" if mine else "not in the report"
    current = [r for r in current if not r["vacuous"]]
    if not current:
        return "doing nothing is the success in every house played"
    if any(r.get("pass") is not True for r in current):
        return "failed"
    never = set.intersection(*(set(r.get("unrealised") or ()) for r in current))
    never = sorted(name for name in never if name.startswith(("wrong plan: ", "review cheat: ")))
    return "never ran: " + ", ".join(never) if never else None


def eligibility(records, evidence, references, cheats, gate=None):
    """One row per record of run.load_specs(): {"catalog_id", "domain", "risk", "step_budget", "reference_steps",
    "reference_acts", "eligible", "why"}. evidence: run.verification_evidence(records); references:
    {catalog_id: reference_run(spec)}; cheats: open_cheats(); gate: the integrity gate's rows, None when it was not run.
    Every reason is listed, as "kind" or "kind: detail"."""
    from . import gate as integrity
    twins = near_twins(records)
    versions = integrity.versions() if gate is not None else None
    rows = []
    for record in records:
        cid = record["catalog_id"]
        proof, ref = evidence.get(cid) or {}, references.get(cid) or {}
        out = kept_out(cid)
        why = [out] if out else [NEAR_TWIN + twin for twin in twins.get(cid, ()) if is_heldout(twin)]
        if proof.get("verified") is not True:
            why.append("not verified: " + (proof.get("detail") or "no evidence"))
        if ref.get("passes") is not True:
            why.append("reference fails in realistic perception: " + (ref.get("why") or "not run"))
        why += ["open cheat: " + name for name in cheats.get(cid, ())]
        problem = _gate_problem(record, gate, versions) if gate is not None else None
        if problem:
            why.append("gate: " + problem)
        rows.append({"catalog_id": cid, "domain": record["domain"], "risk": record["spec"].get("risk_level", 1),
                     "step_budget": ref.get("step_budget"), "reference_steps": ref.get("steps"),
                     "reference_acts": ref.get("acts"),
                     "eligible": not why, "why": why})
    return rows


# ----- the sampler --------------------------------------------------------------------------------------------------
START_TASKS = 16            # the easiest tasks, played once each before the success rates choose
UNSEEN_SHARE = 0.15         # of the groups after that: the easiest task not played yet
MASTERED_SHARE = 0.05       # a task the policy already solves, so forgetting it shows
MASTERED = 0.8
MEMORY = 0.9                # what an older group still counts at the next result of its task


class TaskSampler(object):
    """The next (task, house, nonces) for a group of episodes, from eligibility() rows.

    Tasks come in from easy to hard (risk level, then reference length). Among the tasks played so far, one with success
    rate p is drawn with weight p(1-p): a group that all succeeds or all fails carries no signal. Deterministic: the
    same rows, seed and results give the same groups, and state_dict() (JSON) resumes a run exactly."""

    def __init__(self, rows, seed):
        easiest = sorted((r["risk"], r["reference_steps"], r["catalog_id"]) for r in rows if r["eligible"])
        if not easiest:
            raise ValueError("no eligible task (tools/rl_eligible.py says why)")
        self._order = [cid for _, _, cid in easiest]
        for cid in self._order:
            refuse_as_training_data(cid)
        self._rng = random.Random(seed)
        self._stats = {}                    # {catalog_id: [successes, episodes]} of the tasks handed out so far

    def rate(self, catalog_id):
        """The smoothed success rate: 0.5 before any result."""
        successes, n = self._stats.get(catalog_id, (0.0, 0.0))
        return (successes + 1.0) / (n + 2.0)

    def _pick(self):
        seen = [c for c in self._order if c in self._stats]
        fresh = [c for c in self._order if c not in self._stats]
        if fresh and (len(seen) < START_TASKS or self._rng.random() < UNSEEN_SHARE):
            return fresh[0]
        mastered = [c for c in seen if self.rate(c) >= MASTERED]
        if mastered and self._rng.random() < MASTERED_SHARE:
            return self._rng.choice(mastered)
        return self._rng.choices(seen, [self.rate(c) * (1.0 - self.rate(c)) for c in seen])[0]

    def next_group(self, size):
        """{"catalog_id", "house_seed", "nonce_keys": size hex keys}: the house is a random train house beyond the ones
        an export demonstrates, the keys (bytes.fromhex) make the object handles different in every episode."""
        if size < 1:
            raise ValueError("a group has at least one episode, not {}".format(size))
        cid = self._pick()
        self._stats.setdefault(cid, [0.0, 0.0])
        index = self._rng.randrange(dataset.TRAIN_INDEX_BOUND, splits.TRAIN_SPAN)
        return {"catalog_id": cid, "house_seed": splits.train_seeds(cid, 1, start=index)[0],
                "nonce_keys": ["{:064x}".format(self._rng.getrandbits(256)) for _ in range(size)]}

    def update(self, catalog_id, successes, n):
        """The result of a group: `successes` of `n` episodes (leave out episodes a worker error ended)."""
        if catalog_id not in self._order or not 0 <= successes <= n:
            raise ValueError("no such result: {} of {} on {}".format(successes, n, catalog_id))
        old = self._stats.get(catalog_id, (0.0, 0.0))
        if n:
            self._stats[catalog_id] = [MEMORY * old[0] + successes, MEMORY * old[1] + n]

    def state_dict(self):
        version, state, gauss = self._rng.getstate()
        return {"tasks": list(self._order), "rng": [version, list(state), gauss],
                "stats": {cid: list(self._stats[cid]) for cid in sorted(self._stats)}}

    def load_state_dict(self, state):
        if state["tasks"] != self._order:
            raise ValueError("the saved sampler ran on another task list: use the rows it was saved with")
        version, words, gauss = state["rng"]
        self._rng.setstate((version, tuple(words), gauss))
        self._stats = {cid: list(pair) for cid, pair in state["stats"].items()}
