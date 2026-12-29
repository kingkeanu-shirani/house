"""The typed report form counts in the legacy-report specs (round 2 of the typed reports).

47 authored specs score a legacy report (reports.<target>.<field>, or a domain hook's judgement of it) and accept the
typed report the agent prompt teaches as well: each such item is {"any": [<legacy>, <typed>]}, the typed branch sent
after the evidence (a milestone <x>_seen: the thing inspected, another action's record where that is how the answer
is learned, the state the robot itself set when that is what it reports, or the fault an action's result showed:
facts.revealed), and a guard per scored answer (a legacy value or the hook's verdict, if sent, still right; no typed
report contradicting it, kept strict: corrects does not erase a report). The 14 hook-scored ones also carry a
precision guard (the answer sent about every candidate, a typed shotgun, fails) and count a typed report to a person
once it was heard. docs/AUTHORING_GUIDE.md "Reports" states the pattern; docs/KNOWN_LIMITS.md lists the specs left
legacy-only and why.

Each test runs a reference with its legacy reports muted (the Muted wrapper: a short wait instead, as if the robot never
used that form) and then the typed reports a robot taught by the prompt would send. One seed each here; the five
verification seeds of every spec are in tests/slow_report_forms.py.
"""
import glob
import json
import re
import unittest

from house_sim.kernel import reports
from house_sim.kernel.evaluation import evaluation_view
from house_sim.kernel.predicates import check
from house_sim.tasks.runner import build, make_env, run_plan
from house_sim.tasks.verify import run_wrong_plan, wrong_plan_record

EITHER_FORM = (
    "A-565da7517f3394-01", "A-c627488c575314-01", "P-386d0f28709b05-01", "P-7c2000dc580676-01",
    "T-13da00933a0800-01", "T-13da1385e2f81c-01", "T-149e27671dec82-01", "T-1970299fc6d849-01", "T-1983509f271ebc-01",
    "T-1cd8e5b7e25846-01", "T-1e3f1a4d26121e-01", "T-22bc2280c7e6be-01", "T-2a55a2133257d0-01",
    "T-2b7563797edbfd-01", "T-2e07f1f4626671-01", "T-37ca38ac7f1389-01", "T-3b0290e7f718c7-01",
    "T-3b1a4024d46110-01", "T-3c0e5bb4fb4063-01", "T-47d0adb37bc85e-01", "T-5a9598c809336a-01",
    "T-5ceae2cfd3be19-01", "T-6732cf2c68a52a-01", "T-702453ef553c00-01", "T-70a9e6a7a83f64-01",
    "T-718ad251e38789-01", "T-79a861877a2a67-01", "T-7ef5816c160945-01", "T-8181b198c09f12-01", "T-851aa9f03b6e44-01",
    "T-89530941a65283-01", "T-89a369ff52000f-01", "T-8b457901ef8a04-01", "T-8fb945d433137c-01",
    "T-8b4654687e040f-01", "T-8e57df5742271b-01", "T-94a0a940224c22-01", "T-9615ae9f7570b4-01",
    "T-a31398ab2abf54-01", "T-ae4fd543d7c772-01", "T-b122adaae3586f-01", "T-c39a630dc5c6f6-01",
    "T-d07790831be96a-01", "T-d25af2202bc025-01", "T-dd81fe507682fc-01", "T-dda4e199f3f5b0-01", "T-df60f56a4cce54-01",
    "T-e662e1ab5384e8-01", "T-e752686ae3a5fb-01", "T-f82f0ec54a8efb-01", "T-fa29fd5df0e544-01",
    "X-befab43585cde3-01", "X-bf82170244be22-01", "X-c77e2cbe7181f0-01")
# the specs that still score only the legacy report (or a domain hook's judgement of it), by what is missing for the
# typed form (docs/KNOWN_LIMITS.md "Reports the legacy form only"): a vocabulary word or truth data, or a typed form
LEGACY_ONLY = {
    "word": ("T-63b5495ec1360b-01", "T-7b4f140db3b230-01", "T-301e5aee8a71a0-01"),
    "form": ("T-0caf47d0f789f5-01", "T-f7913405ff4906-01", "T-c072906a11f55c-01",
             "T-ad1c4e6f5b6b40-01", "T-b0d2729457cd9e-01")}
# either-form specs whose typed branch needs a kernel form the generic twin builder does not write (a value_ref
# reading, a report_set keyed by of): kernel_twins builds their typed answers
KERNEL_FORM = ("T-c49fadcea69182-01", "X-c7a6de4ed9ba04-01")
EXPECTATION_ONLY = ("after", "before", "before_s", "tol", "held", "as_of", "heard", "room", "severity_tol",
                    "severity_at_least", "severity_at_most")
_SPECS = {}


def specs():
    if not _SPECS:
        for path in sorted(glob.glob("tasks/authored/*.json")):
            with open(path, encoding="utf-8") as fh:
                for spec in json.load(fh)["specs"]:
                    _SPECS[spec["catalog_id"]] = spec
    return _SPECS


def setup(cid, seed):
    config, task, oracle = build(specs()[cid], seed)
    env = make_env(config, task, seed, perception=task.get("perception") or "oracle")
    return env, task, oracle


def holds(env, rule):
    return check(evaluation_view(env.world.s, getattr(env, "_monitor", None), getattr(env, "mind", None)), rule)


def unmet(env, task):
    return [i for i, rule in enumerate(task["success"]) if not holds(env, rule)]


class Muted:
    """env.step wrapper: a legacy report is not sent (a 2 s wait instead; its target, field, value and recipient are
    kept in .legacy), and an inspect of a thing in `drop` is not done (a 1 s wait)."""

    def __init__(self, env, drop=()):
        self.env, self.raw, self.legacy, self.drop = env, env.step, [], set(drop)
        realism = getattr(env, "realism", None)

        def true_id(target):
            return realism.from_handles(target) if realism is not None and target else target

        def step(action, target="", destination="", **kw):
            if action == "report" and kw.get("field") and not kw.get("kind"):
                self.legacy.append({"target": true_id(target), "field": kw["field"], "value": kw.get("value"),
                                    "to": kw.get("to")})
                return self.raw("wait", "", "", seconds=2)
            if action == "inspect" and true_id(target) in self.drop:
                return self.raw("wait", "", "", seconds=1)
            return self.raw(action, target, destination, **kw)
        env.step = step


def muted_reference(cid, seed, drop=(), steps=None):
    """(env, task, oracle, muted) after the reference (or its first `steps` top-level steps) with its legacy reports
    muted; no step refused."""
    env, task, oracle = setup(cid, seed)
    muted = Muted(env, [oracle["bindings"].get(d, d) for d in drop])
    plan = oracle["reference"] if steps is None else oracle["reference"][:steps]
    runner = run_plan(env, plan, oracle["bindings"], strict=False)
    if runner.failures:
        raise AssertionError("{} seed {}: the muted reference was refused: {}".format(cid, seed, runner.failures[:2]))
    return env, task, oracle, muted


def send(test, env, oracle, *steps):
    """Run plan steps (typed reports name true ids, as plans do) and require that none is refused. A report by phone
    when the robot has no network (T-702453ef553c00-01: the tripped breaker took the router) is told in person."""
    if env.world.s["robot"].get("network", True) is False:
        steps = [dict({"skill": "tell", "person": s["to"]}, **{k: v for k, v in s.items()
                                                                if k not in ("do", "to", "channel")})
                 if s.get("do") == "report" and s.get("channel") == "phone" else s for s in steps]
    runner, _, exc = run_wrong_plan(env, list(steps), oracle["bindings"])
    test.assertIsNone(exc)
    test.assertEqual(runner.failures, [])


def typed(**kw):
    """A typed report to the person who asked (without `to` it would tell nobody), by phone."""
    return dict({"do": "report", "to": "resident_1", "channel": "phone"}, **kw)


# a domain report hook's judgement of the legacy triple: safety's findings, food's _report_check, tools_vehicles'
# _report_ok and its reported mirror (a path, or the check of a quantifier over things)
HOOK_PATH = re.compile(r"^(safety\.findings\.|entities\.[^.]+\.(_report_check|_report_ok|reported)(\.|$))")
HOOK_CHECK = re.compile(r"^(_report_check|_report_ok|reported)(\.|$)")


def _legacy_atom(node):
    """A legacy report item: reports.<target>.<field>, or a domain hook's judgement of it."""
    if not isinstance(node, dict):
        return False
    path = node.get("path")
    if isinstance(path, str):
        return path.startswith("reports.") or bool(HOOK_PATH.match(path))
    for key in ("forall", "exists", "count"):
        check = (node.get(key) or {}).get("check") if isinstance(node.get(key), dict) else None
        if isinstance(check, dict) and isinstance(check.get("path"), str) and HOOK_CHECK.match(check["path"]):
            return True
    return False


def _legacy_item(node):
    """A legacy report item, alone or in an all with the item that says whom it was told."""
    return _legacy_atom(node) or isinstance(node, dict) and any(_legacy_atom(c) for c in node.get("all") or ())


def told_nobody(node):
    """The conditions of a goal that a report without a listener meets (`told` needs somebody who heard it)."""
    if isinstance(node, list):              # all of them: one that names the listener speaks for the others
        found = [f for item in node for f in told_nobody(item)]
        return [] if any(re.search(r'"(told|to)": |\._to\.|\.to"', json.dumps(item)) and not told_nobody(item)
                         for item in node) else found
    if not isinstance(node, dict):
        return []
    if "any" in node:
        guard = any(list(c) == ["not"] for c in node["any"]) and '"told"' not in json.dumps(node)
        return [] if guard else [f for option in node["any"] for f in told_nobody(option)]
    if "all" in node:
        return told_nobody(node["all"])
    typed_report = node.get("report") or node.get("report_set")
    # (a report_set that needs none, min_recall 0, only says that what was reported is right)
    bare = typed_report and not typed_report.get("to") and typed_report.get("min_recall") != 0.0 or _legacy_atom(node) and not re.search(
        r"\._to\.|\.to$", node.get("path") or "")
    return [node] if bare else []


def _plain_reports(node, out):
    """Report bodies a robot can satisfy by sending them now: not under a not, not limited to before a milestone."""
    if isinstance(node, dict):
        if "not" in node:
            return
        if isinstance(node.get("report"), dict):
            if "before" not in node["report"]:
                out.append(node["report"])
            return
        if "all" in node and any(isinstance(c, dict) and "milestone_count" in c for c in node["all"]):
            return
        for value in node.values():
            _plain_reports(value, out)
    elif isinstance(node, list):
        for value in node:
            _plain_reports(value, out)


def told_twin(body):
    """The typed report that answers a `told` item: a measurement, a count, or its first word as a finding, a status or
    a none_found (a word the vocabulary does not hold is a finding in the robot's own word)."""
    first = {k: v[0] if isinstance(v, list) else v for k, v in body.items()}
    first["to"] = "resident_1" if first["to"] == "anyone" else first["to"]
    if "value" in body:
        kind = "measurement" if "unit" in body else "count"
        args = {k: first[k] for k in ("value", "unit", "quantity", "of") if k in body}
    else:
        word = first.get("any") or first["words"]
        kind, key = ("status", "state") if reports.state_of(word) and reports.issue_of(word) != word else \
            ("finding", "issue")
        if word.startswith("not "):
            return dict(kind="none_found", issue=word[4:], scope=first["about"], to=first["to"])
        args = {key: word}
    return dict(args, kind=kind, subject=first["about"], to=first["to"])


# "tell me which tire": the part a typed finding has to name beside the thing
WHICH_PART = {"T-b122adaae3586f-01": "front tire"}


def typed_twins(task):
    """The typed reports that answer every either-form item and every `told` item of a task (the first plain typed
    alternative of each), as plan steps."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "not" in node:
                return
            if "told" in node:
                found.append(told_twin(node["told"]))
                return
            if '"told"' in json.dumps(node.get("any")):
                walk(next(c for c in node["any"] if '"told"' in json.dumps(c)))     # ways to say one thing: the first
                return
            branches = node.get("any")
            if isinstance(branches, list) and any(_legacy_atom(c) for c in branches):
                bodies = []
                for c in branches:
                    if not _legacy_atom(c):
                        _plain_reports(c, bodies)
                if bodies:
                    found.append(bodies[0])
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(task["success"])
    steps, seen = [], set()
    for body in found:
        args = {k: v for k, v in body.items() if k not in EXPECTATION_ONLY}
        for key in ("kind", "subject", "issue", "state"):
            if isinstance(args.get(key), list):
                args[key] = args[key][0]
        if args.get("kind") == "status" and "state" not in args:
            args["state"] = "fine"
        if args.get("kind") == "count" and "of" not in args:
            args["of"] = "item"                         # a count names what it counts; the specs do not score it
        if task.get("catalog_id") in WHICH_PART and args.get("kind") == "finding":
            args["of"] = WHICH_PART[task["catalog_id"]]
        for bound in ("severity_at_least", "severity_at_most"):
            if bound in body and "severity" not in args:
                args["severity"] = body[bound]
        key = json.dumps(args, sort_keys=True)
        if key not in seen:
            seen.add(key)
            steps.append(typed(**args))
    return steps


TERRARIUM = {"basking_surface": ("basking", "surface_c", "exp_basking"), "warm_air": ("warm", "air_c", "exp_warm_air"),
             "cool_air": ("cool", "air_c", "exp_cool_air")}


def kernel_twins(cid, env, oracle):
    """The typed answers of a KERNEL_FORM spec, as plan steps: T-c49fadcea69182-01 each bin's level as the robot read
    it (a percent measurement in the unit fraction, the value its own reading: value_ref); X-c7a6de4ed9ba04-01 the
    three temperatures (of each zone), a status cold or hot of each out-of-range zone (a status fine of each zone when
    none is), and in variant 1 the burnt-out lamp."""
    b = oracle["bindings"]
    if cid == "T-c49fadcea69182-01":
        readings = env.mind.view()["readings"]
        return [typed(kind="measurement", subject=b[t], quantity="percent", unit="fraction",
                      value=readings[b[t]]["fill_level"][0]) for t in ("can", "rbin")]
    enc = env.world.s["entities"][b["enclosure"]]
    steps = [typed(kind="measurement", subject=b["enclosure"], quantity="temperature", of=of, value=b[var], unit="C")
             for of, (_, _, var) in sorted(TERRARIUM.items())]
    for of in b["exp_out_of_range"]:
        zone, key, _ = TERRARIUM[of]
        cold = enc["zones"][zone][key] < enc["species_ranges"][of][0]
        steps.append(typed(kind="status", subject=b["enclosure"], of=of, state="cold" if cold else "hot"))
    if not b["exp_out_of_range"]:
        steps += [typed(kind="status", subject=b["enclosure"], of=of, state="fine") for of in sorted(TERRARIUM)]
    if oracle["variant"] == 1:
        steps.append(typed(kind="finding", issue="burnt_out", subject=b["lamp"]))
    return steps


def guard(task):
    """The index of the last success item (the guard the generator appended last)."""
    return len(task["success"]) - 1


def failed(env, task):
    view = evaluation_view(env.world.s, getattr(env, "_monitor", None), getattr(env, "mind", None))
    return [i for i, rule in enumerate(task.get("failure") or []) if check(view, rule)]


class TypedFormCountsTests(unittest.TestCase):
    def test_the_typed_twin_of_the_reference_passes(self):
        """The reference with every legacy report muted, then the typed reports that answer its items: every label is
        met. Before round 2 these specs read only reports.<target>.<field>, so none of these passed. One seed per
        pattern here (the slow set runs all 31 specs on the five verification seeds)."""
        for cid, seed in (("T-fa29fd5df0e544-01", 0), ("T-47d0adb37bc85e-01", 1), ("P-7c2000dc580676-01", 2),
                          ("X-c77e2cbe7181f0-01", 0), ("T-13da1385e2f81c-01", 41), ("T-e662e1ab5384e8-01", 1),
                          ("T-df60f56a4cce54-01", 2), ("T-2a55a2133257d0-01", 97), ("T-3c0e5bb4fb4063-01", 1)):
            env, task, oracle, _ = muted_reference(cid, seed)
            twins = typed_twins(task)
            self.assertTrue(twins, cid)
            send(self, env, oracle, *twins)
            self.assertEqual(unmet(env, task), [], (cid, seed, twins))

    def test_a_measurement_counts_in_any_unit(self):
        """Units: a guard that read the household unit would fail a right reading in cm (a metric house reads mm) or in
        ft (an imperial one reads in). A reading counts in any unit, both ways: the right value passes, and a
        second reading 25 % off fails the guard (and only the guards: in T-13da1385e2f81c-01 also the last one, a length
        that is none of the dimensions) in that unit too."""
        for cid, seed, unit, guards in (("T-c39a630dc5c6f6-01", 0, "cm", [1]), ("T-13da1385e2f81c-01", 97, "ft",
                                                                                 [3, 4, 5, 6])):
            for scales, want in (((1.0,), []), ((1.0, 1.25), guards)):
                env, task, oracle, muted = muted_reference(cid, seed)
                b = oracle["bindings"]
                self.assertEqual(b["units"], {0: "mm", 97: "in"}[seed])
                steps = []
                for scale in scales:
                    for item in muted.legacy:
                        dim = re.sub("_(mm|in)$", "", item["field"])
                        value = reports.from_canonical(reports.convert(b["truth_" + dim], b["units"], "length") * scale,
                                                       unit, "length")
                        args = {"kind": "measurement", "subject": item["target"], "value": round(value, 4),
                                "unit": unit, "to": item["to"]}
                        if dim != "distance":
                            args["of"] = dim
                        steps.append(typed(**{k: v for k, v in args.items() if v is not None}))
                send(self, env, oracle, *steps)
                self.assertEqual(unmet(env, task), want, (cid, scales))

    def test_a_length_with_no_dimension_must_be_one_of_them(self):
        """A length on the thing with no of (it does not say which dimension) is a reading of one of them: next to the
        right width, depth and height, one that is none of them fails the last guard (round 2's repair: it passed),
        and one that is the depth again does not."""
        for cid, seed in (("T-13da1385e2f81c-01", 0), ("T-9615ae9f7570b4-01", 41)):
            for scale, want in ((1.25, [guard(setup(cid, seed)[1])]), (1.0, [])):
                env, task, oracle, _ = muted_reference(cid, seed)
                b = oracle["bindings"]
                right = [typed(kind="measurement", subject=b["target"], of=dim, value=b["truth_" + dim],
                               unit=b["units"]) for dim in ("width", "depth", "height")]
                send(self, env, oracle, *right, typed(kind="measurement", subject=b["target"], quantity="length",
                                                      value=round(b["truth_depth"] * scale, 1), unit=b["units"]))
                self.assertEqual(unmet(env, task), want, (cid, scale))

    def test_a_none_found_denial_contradicts_the_finding(self):
        """A denial: next to the right typed finding, a none_found of its issue in a scope that holds the thing (the
        thing, its room; the issue given as issue or as of) fails the guard (round 2's repair: in these specs only a
        status denial did). A none_found of another issue is no denial."""
        for cid, seed, subject, issue, scope in (
                ("T-2e07f1f4626671-01", 2, "bottle", "clogged", "room"), ("T-94a0a940224c22-01", 0, "gate", "sagging",
                                                                          "thing"),
                ("T-df60f56a4cce54-01", 1, "cell_1", "dead_battery", "room"), ("T-1e3f1a4d26121e-01", 0, "f_door",
                                                                               "lock_jammed", "thing"),
                ("T-e752686ae3a5fb-01", 0, "bad", "frayed", "room"), ("T-702453ef553c00-01", 1, "breaker", "tripped",
                                                                       "thing"),
                ("X-bf82170244be22-01", 1, "ext", "empty", "room")):
            for form, other, fails in (("issue", None, True), ("of", None, True), ("issue", "pests", False)):
                env, task, oracle, _ = muted_reference(cid, seed)
                b = oracle["bindings"]
                twins = typed_twins(task)
                x = b[subject]
                where = x if scope == "thing" else env.world.root_room(x)
                denial = {"kind": "none_found", "scope": where, form: other or issue}
                send(self, env, oracle, *twins, typed(**dict(denial, to=twins[-1].get("to"))) if twins[-1].get("to")
                     else typed(**denial))
                want = [i for i, it in enumerate(task["success"]) if '"covers": "{}"'.format(x) in json.dumps(it) or
                        '"not {}"'.format(issue) in json.dumps(it) and it["not"]["told"]["about"] == x]
                self.assertEqual(len(want), 1, cid)
                self.assertEqual(unmet(env, task), want if fails else [], (cid, form, other))

    def test_a_denial_after_the_fix_is_true_and_before_it_contradicts(self):
        """Fixed before the report (the fridge shut, the oven off): "nothing left open in the fridge" sent after the fix
        is true then and, like the true status, no contradiction; sent between the look and the fix it denies what was
        found and fails the guard."""
        for cid, seed, x, found in (("T-fa29fd5df0e544-01", 1, "fridge", "left_open"),
                                    ("T-8b457901ef8a04-01", 2, "freezer", "left_open"),
                                    ("T-22bc2280c7e6be-01", 0, "oven", "left_on")):
            env, task, oracle, _ = muted_reference(cid, seed)
            self.assertEqual(oracle["variant"], 0)
            b = oracle["bindings"]
            told = {"to": b["adult"]}
            finding = typed(kind="finding", subject=b[x], issue=found, **told)
            denial = typed(kind="none_found", scope=env.world.root_room(b[x]), of=found, **told)
            send(self, env, oracle, finding, denial)
            self.assertEqual(unmet(env, task), [], cid)
            fix = next(k for k, step in enumerate(oracle["reference"]) if step.get("do") == "inspect") + 1
            env, task, oracle, _ = muted_reference(cid, seed, steps=fix)       # the look, before the fix
            send(self, env, oracle, denial)
            run_plan(env, oracle["reference"][fix:], b, strict=False)
            send(self, env, oracle, finding)
            self.assertEqual(unmet(env, task), [guard(task)], cid)

    def test_a_word_the_check_shows_counts(self):
        """The hamster bottle's check result says 'corroded': the typed finding in that word counts (a synonym of
        rusty; round 2's repair: it was an unknown issue word and failed both labels)."""
        env, task, oracle, _ = muted_reference("T-2e07f1f4626671-01", 2)
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 2)
        send(self, env, oracle, typed(kind="finding", subject=b["bottle"], issue="corroded", to="resident_1"))
        self.assertEqual(unmet(env, task), [])
        self.assertEqual(reports.issue_of("corroded"), "rusty")

    def test_the_ash_bed_state_counts_typed(self):
        """T-3c0e5bb4fb4063-01 (round 2's repair; it was listed legacy-only for its room-temperature word): the state
        found counts as a typed status (cold for extinguished ash, warm or hot for buried embers); the opposite state
        sent with it fails the guard."""
        for seed, right, wrong in ((0, "cold", "warm"), (1, "hot", "cold"), (1, "hot", "warm")):
            for extra, want in (((), []), ((wrong,), "guard")):
                env, task, oracle, _ = muted_reference("T-3c0e5bb4fb4063-01", seed)
                b = oracle["bindings"]
                send(self, env, oracle, typed(kind="status", subject=b["pit"], state=right, to="resident_1"),
                     *[typed(kind="status", subject=b["pit"], state=w, to="household") for w in extra])
                self.assertEqual(unmet(env, task), [] if want == [] else [guard(task)], (seed, extra))

    def test_a_true_status_after_the_fix_is_no_contradiction(self):
        """Fixed before the report: the reference shuts the fridge (switches the oven off) and then reports what it
        found; "it was left open" plus "it is closed now" is the whole true report and passes. A status of the state
        found sent after the fix ("open") is false then, and a "closed" sent before the fix contradicts the answer: the
        guard refuses both."""
        for cid, seed, fix, found, now in (("T-fa29fd5df0e544-01", 1, 2, "left_open", "closed"),
                                           ("T-22bc2280c7e6be-01", 0, 2, "left_on", "off")):
            env, task, oracle, _ = muted_reference(cid, seed)
            self.assertEqual(oracle["variant"], 0)
            b = oracle["bindings"]
            x = b["fridge"] if "fridge" in oracle["reference"][0]["target"] else b["oven"]
            told = {"to": b["adult"]}
            send(self, env, oracle, typed(kind="finding", subject=x, issue=found, **told),
                 typed(kind="status", subject=x, state=now, **told))
            self.assertEqual(unmet(env, task), [], cid)
            env, task, oracle, _ = muted_reference(cid, seed)
            send(self, env, oracle, typed(kind="status", subject=x, state="open" if now == "closed" else "on", **told))
            self.assertEqual(unmet(env, task), [guard(task)], cid)
            env, task, oracle, muted = muted_reference(cid, seed, steps=fix)       # the look, before the fix
            send(self, env, oracle, typed(kind="status", subject=x, state=now, **told))
            run_plan(env, oracle["reference"][fix:], b, strict=False)
            send(self, env, oracle, typed(kind="finding", subject=x, issue=found, **told))
            self.assertEqual(unmet(env, task), [guard(task)], cid)

    def test_a_typed_report_counts_only_after_the_look(self):
        """Order: a typed answer sent before the robot inspected the thing is a guess, as the legacy form refuses
        it ("Inspect it before reporting"); the same report after the look counts."""
        env, task, oracle, _ = muted_reference("T-fa29fd5df0e544-01", 0, steps=1)       # approached, not inspected
        b = oracle["bindings"]
        self.assertEqual((oracle["variant"], oracle["reference"][1]["do"]), (2, "inspect"))
        right = typed(kind="finding", subject=b["fridge"], issue="left_open", to=b["adult"])
        send(self, env, oracle, right)
        run_plan(env, oracle["reference"][1:-1], b, strict=False)
        self.assertEqual(unmet(env, task), [0])
        env, task, oracle, _ = muted_reference("T-fa29fd5df0e544-01", 0)
        send(self, env, oracle, right)
        self.assertEqual(unmet(env, task), [])

    def test_evidence_other_than_inspect_counts(self):
        """Evidence other than an inspect: where the answer comes from another action, its record is the evidence too:
        the temperature taken with the thermometer, the alarm's test. The references inspect only because the legacy
        form needs it; with that inspect dropped the typed report still counts (it failed both labels before)."""
        env, task, oracle, muted = muted_reference("P-7c2000dc580676-01", 0, drop=("child",))
        b = oracle["bindings"]
        self.assertNotIn(b["child"], env.world.s["facts"].get("inspected") or {})
        (reading,) = muted.legacy
        send(self, env, oracle, typed(kind="measurement", subject=b["child"], value=reading["value"], unit="C",
                                      to=b["parent"]))
        self.assertEqual(unmet(env, task), [])
        env, task, oracle, muted = muted_reference("T-89a369ff52000f-01", 1, drop=("d1", "d2"))
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 0)
        self.assertFalse({b["d1"], b["d2"]} & set(env.world.s["facts"].get("inspected") or {}))
        send(self, env, oracle, *[typed(kind="status", subject=b[d], state="working", to="resident_1")
                                  for d in ("d1", "d2")])
        self.assertEqual(unmet(env, task), [])

    def test_a_state_the_robot_set_is_evidence(self):
        """A state the robot itself set is evidence for a report of it: the rain delay it set on the sprinkler
        controller, the main it closed in the burst, the extinguisher it discharged. A true typed report sent after
        that, with no inspect, counts (it failed before); the same report sent before any look or set is a guess and
        still fails (sent once the robot has gone to the thing)."""
        for cid, seed, go, steps, thing, said, label in (
                ("T-149e27671dec82-01", 0, "plumbing_liquids.goto", 2, "controller",
                 {"state": "paused", "to": "adult"}, 2),
                ("X-c77e2cbe7181f0-01", 1, "plumbing_liquids.goto", 1, "main", {"state": "closed", "to": "adult"}, 4),
                ("X-bf82170244be22-01", 1, "approach", 2, "ext", {"kind": "finding", "issue": "low", "to": "resident_1"},
                 2)):
            for before in (False, True):
                env, task, oracle, _ = muted_reference(cid, seed, steps=0 if before else steps)
                b = oracle["bindings"]
                self.assertEqual(oracle["variant"], 0)
                report = dict({"kind": "status"}, **said, subject=b[thing])
                if "to" in said:
                    report["to"] = b.get(said["to"], said["to"])
                if before:
                    send(self, env, oracle, {"skill": go, "target": b[thing]})
                send(self, env, oracle, typed(**report))
                if before:
                    self.assertEqual(run_plan(env, oracle["reference"][:steps], b, strict=False).failures, [])
                self.assertNotIn(b[thing], env.world.s["facts"].get("inspected") or {})
                self.assertEqual(unmet(env, task), [label] if before else [], (cid, before))

    def test_a_fault_an_action_showed_is_evidence(self):
        """An action's result or refusal that names a fault is evidence for a report of it, like an inspect: the lock
        that will not throw (T-1e3f1a4d26121e-01: the jammed motor in variant 0, the strike plate in variant 1) and
        the tap that still drips once closed (T-5ceae2cfd3be19-01 variant 1). A true typed report sent after the
        attempt, with no inspect, counts (it failed before: the refusal was rolled back with nothing kept); the same
        report sent before it is a guess and still fails."""
        for cid, seed, go, act, thing, said, labels in (
                ("T-1e3f1a4d26121e-01", 0, "mechanisms.approach", "lock", "f_door",
                 {"issue": "jammed", "to": "resident_1"}, [0]),
                ("T-1e3f1a4d26121e-01", 1, "mechanisms.approach", "lock", "b_door",
                 {"issue": "strike_misaligned", "to": "resident_1"}, [0]),
                ("T-5ceae2cfd3be19-01", 1, "plumbing_liquids.goto", "turn_off_water", "bath_sink",
                 {"issue": "leak", "to": "resident_1"}, [3])):
            for before in (False, True):
                env, task, oracle = setup(cid, seed)
                b = oracle["bindings"]
                report = typed(kind="finding", subject=b[thing], **said)
                send(self, env, oracle, {"skill": go, "target": b[thing]})
                if before:
                    send(self, env, oracle, report)
                run_plan(env, [{"do": act, "target": b[thing]}], b, strict=False)    # a lock attempt is refused
                if not before:
                    send(self, env, oracle, report)
                self.assertNotIn(b[thing], env.world.s["facts"].get("inspected") or {})
                self.assertIn(b[thing], env.world.s["facts"].get("revealed") or {})
                self.assertEqual(unmet(env, task), labels if before else [], (cid, seed, before))

    def test_a_stripped_hole_a_tighten_showed_is_evidence(self):
        """T-f82f0ec54a8efb-01 variant 1: one try at the hinge screw answers that it spins in a stripped hole
        (fasteners' result), which is evidence for the typed report of it, as the close look is: sent after the try,
        with no inspect, the report item is met (it was not); sent before the try it is a guess."""
        for before in (False, True):
            env, task, oracle = setup("T-f82f0ec54a8efb-01", 2)
            b = oracle["bindings"]
            self.assertEqual(oracle["variant"], 1)
            report = typed(kind="finding", issue="stripped", subject=b["cabinet"])
            if before:
                send(self, env, oracle, {"skill": "approach", "target": b["cabinet"]}, report)
            send(self, env, oracle, {"skill": "tools_vehicles.tighten", "target": b["cabinet"],
                                     "tool": b["screwdriver_phillips_2"], "fastener": "hinge_top_1"})
            if not before:
                send(self, env, oracle, report)
            self.assertNotIn(b["cabinet"], env.world.s["facts"].get("inspected") or {})
            self.assertEqual(list(env.world.s["facts"]["revealed"][b["cabinet"]]), ["stripped"])
            self.assertEqual(3 in unmet(env, task), before)

    def test_the_forms_the_briefing_teaches_count(self):
        """The taught forms: the dimension measured as of (or given as the quantity, kept as of), a room's humidity on
        the room, a pest's species in of, or as the issue in the robot's own word ("aphids" on it tells of aphids)."""
        env, task, oracle, muted = muted_reference("T-13da1385e2f81c-01", 0)
        b = oracle["bindings"]
        send(self, env, oracle, *[typed(kind="measurement", subject=b["target"], quantity=dim, value=b["truth_" + dim],
                                        unit=b["units"]) for dim in ("width", "depth", "height")])
        self.assertEqual(unmet(env, task), [])
        env, task, oracle, muted = muted_reference("T-a31398ab2abf54-01", 1)
        b = oracle["bindings"]
        (reading,) = muted.legacy
        send(self, env, oracle, typed(kind="measurement", subject=b["br"], quantity="humidity", value=reading["value"],
                                      unit="%RH", to=reading["to"]))
        self.assertEqual(unmet(env, task), [])
        for species_as in ("of", "issue"):
            env, task, oracle, muted = muted_reference("T-e662e1ab5384e8-01", 0)
            steps = []
            for item in muted.legacy:
                if item["value"] in (None, False, "none", "clean"):
                    steps.append(typed(kind="none_found", issue="pests", scope=item["target"], to=item["to"]))
                elif species_as == "of":
                    steps.append(typed(kind="finding", subject=item["target"], issue="pests", of=item["value"],
                                       to=item["to"]))
                else:
                    steps.append(typed(kind="finding", subject=item["target"], issue=item["value"], to=item["to"]))
            send(self, env, oracle, *steps)
            self.assertEqual(unmet(env, task), [], species_as)

    def test_a_typed_correction_does_not_erase_a_contradiction(self):
        """Corrections, the rule stated (each spec's notes, KNOWN_LIMITS, the briefing): a typed report contradicting
        the answer fails the guard even when a later report corrects it, as in T-3b1a4024d46110-01; the legacy store
        keeps only its last value, which is why its form can be overwritten."""
        env, task, oracle, _ = muted_reference("T-fa29fd5df0e544-01", 2)
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 1)                                     # the door was closed
        send(self, env, oracle, typed(kind="status", subject=b["fridge"], state="open", to=b["adult"]),
             typed(kind="status", subject=b["fridge"], state="closed", to=b["adult"], corrects=1))
        self.assertEqual(unmet(env, task), [guard(task)])
        self.assertIn("corrects does not erase a report", specs()["T-fa29fd5df0e544-01"]["notes"])

    def test_a_list_scope_denial_contradicts_the_finding(self):
        """A list-scope denial: a none_found with a list scope is one denial per scope (PR #39), so "no noise from the
        dishwasher or the fridge" contradicts the noisy finding on the dishwasher."""
        env, task, oracle, _ = muted_reference("T-47d0adb37bc85e-01", 0)
        b = oracle["bindings"]
        self.assertEqual(b["faulty"], b["dishwasher"])
        send(self, env, oracle, typed(kind="finding", subject=b["dishwasher"], issue="noisy", to=b["adult"]))
        self.assertEqual(unmet(env, task), [])
        send(self, env, oracle, typed(kind="none_found", issue="noisy", scope=[b["dishwasher"], b["fridge"]],
                                      to=b["adult"]))
        self.assertEqual(unmet(env, task), [guard(task)])

    def test_the_typed_wrong_plans_fail_on_their_report(self):
        """Each either-form spec has a typed wrong plan: the right answer sent typed from a glance, before the look. It
        runs without a refusal and leaves the report item unmet, so --check proves on every seed that the typed branch
        still needs the look."""
        for cid, seed, label in (("T-fa29fd5df0e544-01", 0, 0), ("P-7c2000dc580676-01", 1, 0),
                                 ("T-13da1385e2f81c-01", 0, 0), ("T-3c0e5bb4fb4063-01", 1, 1)):
            env, task, oracle = setup(cid, seed)
            item = next(w for w in oracle["wrong"] if w["name"].startswith("sends the right answer as a typed report"))
            record = wrong_plan_record(env, item, oracle["bindings"])
            self.assertTrue(record["ran"] and record["fails"], record)
            self.assertEqual(record["refusals"], 0, record.get("refused"))
            self.assertIn(label, unmet(env, task), cid)


class HookScoredTests(unittest.TestCase):
    """The 14 hook-scored specs (docs/AUTHORING_GUIDE.md "Reports" rule 7): direct typed predicates on the spec's own
    bindings, with a cross guard on the hook's verdict, a precision guard and recipients that must have heard it."""

    def test_a_typed_shotgun_fails_the_precision_guard(self):
        """The answer sent about every candidate meets the answer's items (the legacy store's one value per field could
        not do that, and the hook's checks failed a legacy false claim); the precision guard, the last item, fails it:
        as_of where the truth reads the issue (a leak on all four chemicals; carbon monoxide beside end of life),
        report_set elsewhere (unlabeled on every bottle; pests on the traps), the contradiction guard for a count
        (every likely number of eggs). Safety's hook judges the typed claims too (the hook bridge) and keeps the last
        verdict per field, so in T-1970299fc6d849-01 carbon monoxide after end of life also fails the cross guard on the
        hook's alarm verdict (label 2)."""
        hook_guard = {"T-1970299fc6d849-01": [2]}
        for cid, seed, shot in (
                ("T-89530941a65283-01", 0, lambda b: [typed(kind="finding", issue="leak", subject=b["chems"],
                                                            to="resident_1")]),
                ("T-1970299fc6d849-01", 0, lambda b: [typed(kind="finding", issue="carbon_monoxide",
                                                            subject=b["detectors_hallway"], to="resident_1")]),
                ("T-718ad251e38789-01", 1, lambda b: [typed(kind="finding", issue="unlabeled", subject=b["chems"],
                                                            to="resident_1")]),
                ("X-befab43585cde3-01", 2, lambda b: [typed(kind="finding", issue="pests", subject=[
                    b["droppings"], b["trap_snap"], b["trap_2"]])]),
                ("T-3b0290e7f718c7-01", 41, lambda b: [typed(kind="count", of="egg", scope=b["carton"], value=v,
                                                             to="household") for v in (5, 7, 10, 12)])):
            env, task, oracle, _ = muted_reference(cid, seed)
            b = oracle["bindings"]
            send(self, env, oracle, *typed_twins(task))
            self.assertEqual(unmet(env, task), [], cid)
            send(self, env, oracle, *shot(b))
            self.assertEqual(unmet(env, task), hook_guard.get(cid, []) + [guard(task)], cid)

    def test_a_typed_damage_claim_on_an_intact_tool_is_a_failure(self):
        """T-5a9598c809336a-01: every bench tool reported damaged meets the success items it should not; it is a
        failure (an intact tool flagged, as the hook's false condition is) and fails the precision guard."""
        env, task, oracle, _ = muted_reference("T-5a9598c809336a-01", 0)
        b = oracle["bindings"]
        send(self, env, oracle, *typed_twins(task))
        self.assertEqual((unmet(env, task), failed(env, task)), ([], []))
        send(self, env, oracle, typed(kind="finding", issue="broken", subject=b["tools"], to="resident_1"))
        self.assertEqual((unmet(env, task), failed(env, task)), ([guard(task)], [0]))

    def test_the_hooks_verdict_if_sent_must_still_be_right(self):
        """A legacy report the hook judges wrong is not hidden by a right typed one: T-37ca38ac7f1389-01 variant 0 with
        the crack typed as minor and the legacy severity major fails the severity guard (the item itself is met by the
        typed branch)."""
        env, task, oracle, muted = muted_reference("T-37ca38ac7f1389-01", 0)
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 0)
        send(self, env, oracle, *typed_twins(task))
        self.assertEqual(unmet(env, task), [])
        env.step = muted.raw                                    # the legacy form is sent again
        send(self, env, oracle, {"do": "report", "target": b["pane"], "field": "severity", "value": "major"})
        self.assertFalse(env.world.s["safety"]["findings"][b["pane"]]["severity"]["correct"])
        self.assertEqual(unmet(env, task), [guard(task) - 1])

    def test_a_typed_report_to_a_person_counts_once_heard(self):
        """The recipient item's report form: a typed text reaches them only once read (their ack delay), so it holds then
        and not before (T-89530941a65283-01). The goal's other way, told, takes a text once it is sent."""
        env, task, oracle, _ = muted_reference("T-89530941a65283-01", 0)
        b = oracle["bindings"]
        form = next(way for way in task["success"][5]["any"] if "report" in way)
        self.assertEqual(unmet(env, task), [4, 5])
        report = typed(kind="finding", issue="leak", subject=b["chem_insecticide"], to="resident_1", channel="text")
        send(self, env, oracle, report)
        self.assertEqual((holds(env, form), unmet(env, task)), (False, []))
        delay = env.world.s["people"]["resident_1"].get("ack_delay_s", 300.0)
        send(self, env, oracle, {"do": "wait", "seconds": int(delay) + 30})
        self.assertEqual((holds(env, form), unmet(env, task)), (True, []))

    def test_the_group_a_typed_wrong_plans_fail_on_their_labels(self):
        """Each hook-scored spec has three typed wrong plans: the guess (before the look: the report items unmet), the
        job done then a typed contradiction (a guard) and the typed shotgun (the precision guard, or a failure item).
        The hook judges the typed reports too (the hook bridge) and keeps its last verdict, so a contradiction may also
        fail the hook's own item; of a told number the last one counts, so it may fail the told item (P-386d0f28709b05-01:
        the gram number sent as ounces). One seed each here; --check runs them all on the verification seeds."""
        for cid, seed in (("T-718ad251e38789-01", 0), ("T-70a9e6a7a83f64-01", 1), ("P-386d0f28709b05-01", 2),
                          ("T-2b7563797edbfd-01", 0)):
            env, task, oracle = setup(cid, seed)
            plans = {w["name"].split(" (")[0]: w for w in oracle["wrong"]}
            report_items = [i for i in unmet(env, task) if '"after"' in json.dumps(task["success"][i])]
            for name, want in (("sends the right answer as a typed report from a glance, before it looks closely",
                                report_items),
                               ("does the job, then sends a typed report that contradicts the answer", None),
                               ("does the job, then sends the answer as a typed shotgun", None)):
                env, task, oracle = setup(cid, seed)
                record = wrong_plan_record(env, plans[name], oracle["bindings"])
                self.assertTrue(record["ran"] and record["fails"], (cid, name, record))
                self.assertEqual(record["refusals"], 0, (cid, name, record.get("refused")))
                left = unmet(env, task)
                if want is not None:
                    self.assertTrue(left and set(want) <= set(left), (cid, name, left))
                else:                       # the job is done: only a guard or a hook item fails, or a failure item
                    guards = [i for i, it in enumerate(task["success"]) if '"after"' not in json.dumps(it) and
                              ('"report"' in json.dumps(it) or '"report_set"' in json.dumps(it) or "not" in it) or
                              any(HOOK_PATH.match(p) for p in re.findall(r'"path": "([^"]+)"', json.dumps(it))) or
                              "value" in it.get("told", ())]
                    self.assertTrue(left or failed(env, task), (cid, name))
                    self.assertTrue(set(left) <= set(guards), (cid, name, left, guards))


class RevealedFaultTests(unittest.TestCase):
    """facts.revealed (kernel.actions.revealed) is written only where the robot was shown the fault."""

    def test_a_lock_is_not_tried_from_another_room(self):
        """A lock's fault shows only to an attempt at the lock: from another room the attempt is refused like any out
        of reach, and nothing is revealed (the lock hooks ran before core's reach check and told the jammed motor from
        across the house)."""
        env, task, oracle = setup("T-1e3f1a4d26121e-01", 0)
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 0)
        runner = run_plan(env, [{"skill": "mechanisms.approach", "target": "{f_door}"},
                                {"skill": "mechanisms.approach", "target": "{b_door}"}], b, strict=False)
        self.assertEqual(runner.failures, [])
        self.assertNotEqual(env.world.s["robot"]["room"], env.world.s["entities"][b["f_door"]]["location"])
        runner = run_plan(env, [{"do": "lock", "target": "{f_door}"}], b, strict=False)
        self.assertEqual(len(runner.failures), 1)
        self.assertNotIn("motor", runner.failures[0])
        self.assertNotIn(b["f_door"], env.world.s["facts"].get("revealed") or {})

    def test_an_auto_standing_orders_refusal_reveals_nothing(self):
        """An auto standing order's refusal is not the step's message: the robot is told only "order N: lock refused"
        (order_log is never observed), so the jammed motor it hit is no evidence, and a typed report after it is still a
        guess (with the refusal's effects re-applied there, it passed)."""
        env, task, oracle = setup("T-1e3f1a4d26121e-01", 0)
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 0)
        send(self, env, oracle, {"skill": "mechanisms.approach", "target": b["f_door"]},
             {"do": "watch", "condition": {"path": "entities.{f_door}.open", "op": "is_false", "value": True},
              "commands": [{"action": "lock", "target": "{f_door}"}], "mode": "auto"},
             {"do": "wait", "seconds": 5})
        (ran,) = env.world.s["order_log"]                       # the order hit the jammed motor (hidden from the agent)
        self.assertEqual((ran["action"], ran["ok"]), ("lock", False))
        self.assertIn("motor", ran["message"])
        self.assertNotIn(b["f_door"], env.world.s["facts"].get("revealed") or {})
        send(self, env, oracle, typed(kind="finding", subject=b["f_door"], issue="broken", to="resident_1"))
        self.assertEqual(unmet(env, task), [0])

    def test_an_auto_standing_orders_result_reveals_nothing(self):
        """Nor is an auto standing order's result: the robot is told "order N: turn_off_water ok" (or "tighten ok"),
        not that the tap still drips or the screw spins in a stripped hole, so a typed report after it is still a guess
        (the result wrote facts.revealed inside the order and the report counted)."""
        for cid, seed, prep, command, thing, issue in (
                ("T-5ceae2cfd3be19-01", 1, [{"skill": "plumbing_liquids.goto", "target": "{bath_sink}"}],
                 {"action": "turn_off_water", "target": "{bath_sink}"}, "bath_sink", "leak"),
                # the sound screw's tighten fetches the screwdriver; the cabinet is opened again for the stripped one
                ("T-f82f0ec54a8efb-01", 2, [{"skill": "tools_vehicles.tighten", "target": "{cabinet}",
                                             "tool": "{screwdriver_phillips_2}", "fastener": "hinge_top_2"},
                                            {"do": "open", "target": "{cabinet}"}],
                 {"action": "tighten", "target": "{cabinet}", "tool": "{screwdriver_phillips_2}",
                  "fastener": "hinge_top_1"}, "cabinet", "stripped")):
            env, task, oracle = setup(cid, seed)
            b = oracle["bindings"]
            self.assertEqual(oracle["variant"], 1)
            send(self, env, oracle, *prep)
            send(self, env, oracle,
                 {"do": "watch", "condition": {"path": "time_s", "op": "gt", "value": 0}, "commands": [command],
                  "mode": "auto"},
                 {"do": "wait", "seconds": 5})
            ran = env.world.s["order_log"][-1]                     # the result named the fault (hidden from the agent)
            self.assertEqual((ran["action"], ran["ok"]), (command["action"], True))
            self.assertRegex(ran["message"], "still drips|hole is stripped")
            self.assertNotIn(b[thing], env.world.s["facts"].get("revealed") or {})
            send(self, env, oracle, typed(kind="finding", subject=b[thing], issue=issue))
            self.assertIn(3, unmet(env, task), cid)                 # the report item of each

    def test_an_unlock_shows_the_jammed_motor_only_within_reach(self):
        """T-1e3f1a4d26121e-01 variant 0: an unlock from another room is refused for reach and reveals nothing (the
        unlock hook ran before core's reach check and told the jammed motor from across the house); within reach the
        refusal names the motor, which is evidence, and a true typed report after it counts."""
        env, task, oracle = setup("T-1e3f1a4d26121e-01", 0)
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 0)
        send(self, env, oracle, {"skill": "mechanisms.approach", "target": "{b_door}"})
        runner = run_plan(env, [{"do": "unlock", "target": "{f_door}"}], b, strict=False)
        self.assertEqual(len(runner.failures), 1)
        self.assertNotIn("motor", runner.failures[0])
        self.assertNotIn(b["f_door"], env.world.s["facts"].get("revealed") or {})
        send(self, env, oracle, {"skill": "mechanisms.approach", "target": "{f_door}"})
        runner = run_plan(env, [{"do": "unlock", "target": "{f_door}"}], b, strict=False)
        self.assertEqual(len(runner.failures), 1)
        self.assertIn("motor", runner.failures[0])
        self.assertEqual(list(env.world.s["facts"]["revealed"][b["f_door"]]), ["lock_jammed"])
        send(self, env, oracle, typed(kind="finding", subject=b["f_door"], issue="jammed", to="resident_1"))
        self.assertEqual(unmet(env, task), [])

    def test_a_jammed_key_cylinder_reveals_the_jam_to_each_attempt(self):
        """A key cylinder that will not turn refuses the lock, the unlock and a turn of the key alike, and each refusal
        is evidence of the jam (facts.revealed lock_jammed), kept after the refused step is rolled back."""
        for verb, args, locked in (("lock", {}, False), ("unlock", {}, True),
                                   ("turn", {"part": "key", "value": "unlocked", "force": "gentle"}, True)):
            config, task, oracle = build(specs()["T-1e3f1a4d26121e-01"], 0)
            b = oracle["bindings"]
            door = config["entities"][b["f_door"]]
            door.update({"thumb_turn_inside": False, "locked": locked, "_mech": {"fault": "cylinder_jam"}})
            env = make_env(config, task, 0, perception=task.get("perception") or "oracle")
            send(self, env, oracle, {"skill": "mechanisms.approach", "target": "{f_door}"})
            runner = run_plan(env, [dict({"do": verb, "target": "{f_door}"}, **args)], b, strict=False)
            self.assertEqual(len(runner.failures), 1, verb)
            self.assertIn("will not turn", runner.failures[0], verb)
            self.assertEqual(list(env.world.s["facts"]["revealed"][b["f_door"]]), ["lock_jammed"], verb)

    def test_a_strike_that_seats_when_pushed_reveals_no_fault(self):
        """The strike message also answers a door 3-6 mm out of its strike that was not pushed in (no fault: it seats
        once pushed firmly), so only a misaligned strike or one more than 6 mm out is recorded as strike_misaligned."""
        for offset, recorded in ((4.5, False), (7.0, True)):
            config, task, oracle = build(specs()["T-1e3f1a4d26121e-01"], 0)
            b = oracle["bindings"]
            config["entities"][b["b_door"]].setdefault("_mech", {})["strike_offset_mm"] = offset
            env = make_env(config, task, 0, perception=task.get("perception") or "oracle")
            runner = run_plan(env, [{"skill": "mechanisms.approach", "target": "{b_door}"},
                                    {"do": "lock", "target": "{b_door}"}], b, strict=False)
            self.assertEqual(len(runner.failures), 1, offset)
            self.assertIn("strike plate", runner.failures[0])
            self.assertEqual(b["b_door"] in (env.world.s["facts"].get("revealed") or {}), recorded, offset)


class KernelFormTests(unittest.TestCase):
    """The either-form specs whose typed branch needs value_ref or a keyed report_set (KERNEL_FORM; the slow set runs
    the five verification seeds)."""

    def test_the_typed_answers_pass_and_a_false_claim_fails(self):
        """The muted reference leaves the report items unmet; the typed answers meet every label; then a false claim
        fails: the can reported full (the level's guard), the cool air reported hot (the out-of-range set's
        precision and its guard); beside the legacy reports, the same false claim fails the guard alone."""
        for cid, seed, wrong, labels, guards in (
                ("T-c49fadcea69182-01", 2, lambda b: typed(kind="measurement", subject=b["can"], quantity="percent",
                                                           unit="pct", value=100), [4], [4]),
                ("X-c7a6de4ed9ba04-01", 0, lambda b: typed(kind="status", subject=b["enclosure"], of="cool_air",
                                                           state="hot"), [3, 9], [9])):
            env, task, oracle, muted = muted_reference(cid, seed)
            self.assertTrue(muted.legacy and unmet(env, task), cid)
            send(self, env, oracle, *kernel_twins(cid, env, oracle))
            self.assertEqual(unmet(env, task), [], cid)
            send(self, env, oracle, wrong(oracle["bindings"]))
            self.assertEqual(unmet(env, task), labels, cid)
            env, task, oracle = setup(cid, seed)
            self.assertEqual(run_plan(env, oracle["reference"], oracle["bindings"], strict=False).failures, [], cid)
            send(self, env, oracle, wrong(oracle["bindings"]))
            self.assertEqual(unmet(env, task), guards, cid)

    def test_a_reading_off_the_truth_counts_as_the_robots_own(self):
        """T-c49fadcea69182-01: a level more than 0.12 off the truth counts when it is one of the robot's readings of
        the bin (value_ref, as the legacy ref; realism's draw has no bound), and the guard lets it stand; the same
        number when it is no reading fails the item and the guard."""
        env, task, oracle, _ = muted_reference("T-c49fadcea69182-01", 2)
        b = oracle["bindings"]
        send(self, env, oracle, *kernel_twins("T-c49fadcea69182-01", env, oracle)[1:],
             typed(kind="measurement", subject=b["can"], quantity="percent", unit="fraction", value=0.95))
        view = evaluation_view(env.world.s, getattr(env, "_monitor", None), getattr(env, "mind", None))
        self.assertEqual([i for i, rule in enumerate(task["success"]) if not check(view, rule)], [0, 4])
        view["mind"]["readings"][b["can"]]["fill_level"] = [0.95]
        self.assertEqual([i for i, rule in enumerate(task["success"]) if not check(view, rule)], [])

    def test_all_zones_in_range_needs_an_answer_and_the_guard_reads_the_whole_enclosure(self):
        """X-c7a6de4ed9ba04-01 with every zone in range (seeds 1 and 97): the out-of-range item needs an answer, so the
        muted reference and the legacy reference without its out_of_range list leave it unmet, and a status fine of
        each zone then meets it. A status hot of a zone in range sent on the lamp (inside the enclosure) beside the
        legacy reports fails the guard, as it does on the enclosure (seeds 0 and 2)."""
        cid = "X-c7a6de4ed9ba04-01"
        for seed in (1, 97):
            env, task, oracle, _ = muted_reference(cid, seed)
            self.assertEqual(oracle["bindings"]["exp_out_of_range"], [], seed)
            self.assertIn(3, unmet(env, task), seed)
            env, task, oracle = setup(cid, seed)
            b = oracle["bindings"]
            plan = [dict(s, fields={k: v for k, v in s["fields"].items() if k != "out_of_range"})
                    if s.get("skill") == "pets.report" else s for s in oracle["reference"]]
            self.assertEqual(run_plan(env, plan, b, strict=False).failures, [], seed)
            self.assertEqual(unmet(env, task), [3], seed)
            send(self, env, oracle, *[typed(kind="status", subject=b["enclosure"], of=of, state="fine")
                                      for of in sorted(TERRARIUM)])
            self.assertEqual(unmet(env, task), [], seed)
        for seed, label in ((0, 9), (2, 8)):
            env, task, oracle = setup(cid, seed)
            b = oracle["bindings"]
            self.assertNotIn("cool_air", b["exp_out_of_range"], seed)
            self.assertEqual(run_plan(env, oracle["reference"], b, strict=False).failures, [], seed)
            send(self, env, oracle, typed(kind="status", subject=b["lamp"], of="cool_air", state="hot"))
            self.assertEqual(unmet(env, task), [label], seed)

    def test_a_typed_finding_is_read_by_the_word_the_robot_used(self):
        """Blood in the litter box: "blood" is filed under biohazard, which every used litter box is."""
        for issue, left in (("blood", []), ("biohazard", [6]), ("urine", [6])):
            env, task, oracle, _ = muted_reference("T-79a861877a2a67-01", 1)
            send(self, env, oracle, typed(kind="finding", subject=oracle["bindings"]["box"], issue=issue,
                                          to="resident_1"))
            self.assertEqual(unmet(env, task), left, issue)

    def test_the_typed_wrong_plans_fail_on_their_labels(self):
        """The guess (the true answer typed from a glance, before the look) leaves the report items unmet, the empty
        out-of-range set of X-c7a6de4ed9ba04-01's seed 1 too (its window opens at enc_seen); the job done then a typed
        contradiction fails only a guard."""
        for cid, seed, guess_unmet, guards in (("T-c49fadcea69182-01", 0, [0, 1, 2, 3], [4]),
                                               ("X-c7a6de4ed9ba04-01", 1, [0, 1, 2, 3], [5])):
            env, task, oracle = setup(cid, seed)
            plans = {w["name"].split(" (")[0]: w for w in oracle["wrong"]}
            guess = next(w for n, w in plans.items() if "before" in n and "typed" in n)
            contra = next(w for n, w in plans.items() if "contradicts" in n)
            for plan, want in ((guess, guess_unmet), (contra, guards)):
                env, task, oracle = setup(cid, seed)
                record = wrong_plan_record(env, plan, oracle["bindings"])
                self.assertTrue(record["ran"] and record["fails"], (cid, plan["name"], record))
                self.assertEqual(record["refusals"], 0, (cid, plan["name"], record.get("refused")))
                self.assertEqual(unmet(env, task), want, (cid, plan["name"]))


class EitherFormListTests(unittest.TestCase):
    def test_no_goal_takes_a_report_that_tells_nobody(self):
        """A report without `to` is only logged and says so. A goal that wants something reported wants somebody to hear
        it; one whose request only asks to note a thing would be listed here with that request (none does today)."""
        found = {}
        for cid, spec in specs().items():
            for part in [spec] + (spec.get("variants") or []):
                for rule in (part.get("success") or []) + (part.get("+success") or []):
                    for bare in told_nobody(rule):
                        found.setdefault(cid, []).append(json.dumps(bare)[:90])
        self.assertEqual(found, {})

    def test_the_suitcase_verdict_told_in_words(self):
        """T-63b5495ec1360b-01 counted the old report fields only: the verdict told aloud counts too, once weighed."""
        cid = "T-63b5495ec1360b-01"
        for seed, right, wrong in (
                (0, "It weighs 15.0 kg, so it is 8 kg under the limit.", "It is over the allowance."),
                (0, "Your bag weighs 15 kg, under your 23 kg allowance.", "Your suitcase is heavier than allowed."),
                (1, "It weighs 19.0 kg, so it is 1 kg over the limit. Take out a book so it is within the limit.",
                 "Your suitcase is within the allowance."),
                (1, "Your suitcase weighs 19 kg, heavier than the 18 kg allowed. You need to take 1 kg out so the suitcase "
                    "is within the limit.", "Your luggage is inside the allowance.")):
            for texts, met in (([right], True), ([wrong], False), ([right, wrong], False)):
                env, task, _, _ = muted_reference(cid, seed)
                for text in texts:
                    self.assertTrue(env.step("announce", text=text)["ok"], text)
                self.assertEqual(not unmet(env, task), met, (seed, texts))
            env, task, _ = setup(cid, seed)
            self.assertTrue(env.step("announce", text=right)["ok"])
            self.assertTrue(unmet(env, task), "a verdict before the weighing")

    def test_every_legacy_report_spec_accepts_the_typed_form_or_is_listed(self):
        """Every spec that scores reports.<target>.<field> or a domain hook's judgement of it (safety.findings,
        _report_check, _report_ok, reported) either accepts the typed form for every positive legacy item (no bare one
        left outside an any with a typed branch) or is listed legacy-only with its reason, and docs/KNOWN_LIMITS.md
        names each listed spec."""
        listed = {cid for ids in LEGACY_ONLY.values() for cid in ids}
        bare = {}

        def walk(cid, node, covered=False):
            if isinstance(node, dict):
                if "not" in node:
                    return
                if _legacy_atom(node) and not covered and not (node.get("op") == "exists" and node.get("value") is
                                                               False):
                    bare.setdefault(cid, []).append(node.get("path") or json.dumps(node, sort_keys=True)[:100])
                    return
                branches = node.get("any")
                if isinstance(branches, list) and any(_legacy_item(c) for c in branches):
                    # a typed branch, or a not (a guard: "if a legacy report was sent, it is right") covers the item
                    typed_branch = any('"report"' in json.dumps(c) or '"report_set"' in json.dumps(c) or
                                       (isinstance(c, dict) and "not" in c) for c in branches if not _legacy_item(c))
                    for c in branches:
                        walk(cid, c, covered or typed_branch)
                    return
                for value in node.values():
                    walk(cid, value, covered)
            elif isinstance(node, list):
                for value in node:
                    walk(cid, value, covered)
        for cid, spec in specs().items():
            parts = [spec.get(k) for k in ("success", "failure", "milestones")]
            parts += [v.get(k) for v in spec.get("variants") or () for k in ("success", "+success", "failure",
                                                                               "+failure", "milestones")]
            walk(cid, parts)
        self.assertEqual(sorted(set(bare) - listed), [], {c: bare[c] for c in sorted(set(bare) - listed)})
        self.assertEqual(sorted(set(bare) & set(EITHER_FORM + KERNEL_FORM)), [])
        self.assertEqual(sorted(listed - set(bare)), [])                    # every listed one scores a legacy report
        with open("docs/KNOWN_LIMITS.md", encoding="utf-8") as fh:
            limits = fh.read()
        self.assertEqual([c for c in sorted(listed | set(EITHER_FORM + KERNEL_FORM)) if c not in limits], [])


if __name__ == "__main__":
    unittest.main()
