"""The typed report form counts in the legacy-report specs (round 2 of the typed reports).

31 authored specs score a legacy report (reports.<target>.<field>) and accept the typed report the agent prompt
teaches as well: each such item is {"any": [<legacy>, <typed>]}, the typed branch sent after the evidence (a milestone
<x>_seen: the thing inspected, another action's record where that is how the answer is learned, or the state the
robot itself set when that is what it reports), and a guard per
scored answer (a legacy value, if sent, still right; no typed report contradicting it, kept strict: corrects does not
erase a report). docs/AUTHORING_GUIDE.md "Reports" states the pattern; docs/KNOWN_LIMITS.md lists the specs left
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
    "A-c627488c575314-01", "P-7c2000dc580676-01", "T-13da1385e2f81c-01", "T-149e27671dec82-01", "T-1cd8e5b7e25846-01",
    "T-1e3f1a4d26121e-01", "T-22bc2280c7e6be-01", "T-2a55a2133257d0-01", "T-2e07f1f4626671-01", "T-3b1a4024d46110-01",
    "T-3c0e5bb4fb4063-01", "T-47d0adb37bc85e-01", "T-5ceae2cfd3be19-01", "T-6732cf2c68a52a-01", "T-702453ef553c00-01",
    "T-851aa9f03b6e44-01", "T-89a369ff52000f-01", "T-8b457901ef8a04-01", "T-8b4654687e040f-01", "T-8e57df5742271b-01",
    "T-94a0a940224c22-01", "T-9615ae9f7570b4-01", "T-a31398ab2abf54-01", "T-c39a630dc5c6f6-01", "T-d25af2202bc025-01",
    "T-df60f56a4cce54-01", "T-e662e1ab5384e8-01", "T-e752686ae3a5fb-01", "T-fa29fd5df0e544-01", "X-bf82170244be22-01",
    "X-c77e2cbe7181f0-01")
# the specs that still score only the legacy report, by reason (docs/KNOWN_LIMITS.md "Reports the legacy form only")
LEGACY_ONLY = {
    "hook": ("P-386d0f28709b05-01", "T-3b0290e7f718c7-01", "T-13da00933a0800-01", "T-d07790831be96a-01",
             "T-ae4fd543d7c772-01", "T-89530941a65283-01", "T-e95dd4ba6e8734-01", "T-1970299fc6d849-01",
             "T-301e5aee8a71a0-01", "T-70a9e6a7a83f64-01", "T-37ca38ac7f1389-01", "X-befab43585cde3-01",
             "T-718ad251e38789-01", "T-5a9598c809336a-01", "T-f82f0ec54a8efb-01", "T-b122adaae3586f-01",
             "T-8181b198c09f12-01", "T-2b7563797edbfd-01", "T-ad1c4e6f5b6b40-01", "T-b0d2729457cd9e-01"),
    "word": ("T-63b5495ec1360b-01", "T-8fb945d433137c-01", "T-dd81fe507682fc-01", "T-7b4f140db3b230-01",
             "T-79a861877a2a67-01"),
    "form": ("T-c49fadcea69182-01", "T-1983509f271ebc-01", "T-0caf47d0f789f5-01", "T-f7913405ff4906-01",
             "T-c072906a11f55c-01", "A-565da7517f3394-01", "X-c7a6de4ed9ba04-01", "T-7ef5816c160945-01",
             "T-dda4e199f3f5b0-01")}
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


def unmet(env, task):
    view = evaluation_view(env.world.s, getattr(env, "_monitor", None), getattr(env, "mind", None))
    return [i for i, rule in enumerate(task["success"]) if not check(view, rule)]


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
    step = dict({"do": "report"}, **kw)
    if step.get("to"):
        step.setdefault("channel", "phone")
    return step


def _legacy_atom(node):
    return isinstance(node, dict) and isinstance(node.get("path"), str) and node["path"].startswith("reports.")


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


def typed_twins(task):
    """The typed reports that answer every either-form item of a task (the first plain typed alternative of each),
    as plan steps."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "not" in node:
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
        key = json.dumps(args, sort_keys=True)
        if key not in seen:
            seen.add(key)
            steps.append(typed(**args))
    return steps


def guard(task):
    """The index of the last success item (the guard the generator appended last)."""
    return len(task["success"]) - 1


class TypedFormCountsTests(unittest.TestCase):
    def test_the_typed_twin_of_the_reference_passes(self):
        """The reference with every legacy report muted, then the typed reports that answer its items: every label is
        met. Before round 2 these specs read only reports.<target>.<field>, so none of these passed. One seed per
        pattern here (the slow set runs all 31 specs on the five verification seeds)."""
        for cid, seed in (("T-fa29fd5df0e544-01", 0), ("T-47d0adb37bc85e-01", 1), ("P-7c2000dc580676-01", 2),
                          ("X-c77e2cbe7181f0-01", 0), ("T-13da1385e2f81c-01", 41), ("T-e662e1ab5384e8-01", 1),
                          ("T-df60f56a4cce54-01", 2), ("T-2a55a2133257d0-01", 97), ("T-3c0e5bb4fb4063-01", 0)):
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
                want = [i for i, it in enumerate(task["success"]) if '"covers": "{}"'.format(x) in json.dumps(it)]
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
        for seed, right, wrong in ((0, "cold", "warm"), (1, "hot", "cold")):
            for extra, want in (((), []), ((wrong,), "guard")):
                env, task, oracle, _ = muted_reference("T-3c0e5bb4fb4063-01", seed)
                b = oracle["bindings"]
                send(self, env, oracle, *[typed(kind="status", subject=b["pit"], state=w) for w in (right,) + extra])
                self.assertEqual(unmet(env, task), [] if want == [] else [guard(task)], (seed, extra))

    def test_a_true_status_after_the_fix_is_no_contradiction(self):
        """Fixed before the report: the reference shuts the fridge (switches the oven off) and then reports what it
        found; "it was left open" plus "it is closed now" is the whole true report and passes. A status of the state
        found counts only if sent before the fix ("open" sent after it is false then), and a "closed" sent before the
        fix contradicts the answer."""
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
            self.assertEqual(unmet(env, task), [0, 1], cid)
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
        self.assertEqual(unmet(env, task), [0, 1])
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
        send(self, env, oracle, *[typed(kind="status", subject=b[d], state="working") for d in ("d1", "d2")])
        self.assertEqual(unmet(env, task), [])

    def test_a_state_the_robot_set_is_evidence(self):
        """A state the robot itself set is evidence for a report of it: the rain delay it set on the sprinkler
        controller, the main it closed in the burst, the extinguisher it discharged. A true typed report sent after
        that, with no inspect, counts (it failed before); the same report sent before any look or set is a guess and
        still fails (sent once the robot has gone to the thing)."""
        for cid, seed, go, steps, thing, said, label in (
                ("T-149e27671dec82-01", 0, "plumbing_liquids.goto", 2, "controller", {"state": "paused"}, 2),
                ("X-c77e2cbe7181f0-01", 1, "plumbing_liquids.goto", 1, "main", {"state": "closed", "to": "adult"}, 4),
                ("X-bf82170244be22-01", 1, "approach", 2, "ext", {"kind": "finding", "issue": "low"}, 2)):
            for before in (False, True):
                env, task, oracle, _ = muted_reference(cid, seed, steps=0 if before else steps)
                b = oracle["bindings"]
                self.assertEqual(oracle["variant"], 0)
                report = dict({"kind": "status"}, **said, subject=b[thing])
                if "to" in said:
                    report["to"] = b[said["to"]]
                if before:
                    send(self, env, oracle, {"skill": go, "target": b[thing]})
                send(self, env, oracle, typed(**report))
                if before:
                    self.assertEqual(run_plan(env, oracle["reference"][:steps], b, strict=False).failures, [])
                self.assertNotIn(b[thing], env.world.s["facts"].get("inspected") or {})
                self.assertEqual(unmet(env, task), [label] if before else [], (cid, before))

    def test_the_forms_the_briefing_teaches_count(self):
        """The taught forms: the dimension measured as of (or given as the quantity, kept as of), a room's humidity on
        the room, a pest's species in of. The species given as the issue is an unknown issue word and still fails: the
        briefing teaches of for it."""
        env, task, oracle, muted = muted_reference("T-13da1385e2f81c-01", 0)
        b = oracle["bindings"]
        send(self, env, oracle, *[typed(kind="measurement", subject=b["target"], quantity=dim, value=b["truth_" + dim],
                                        unit=b["units"]) for dim in ("width", "depth", "height")])
        self.assertEqual(unmet(env, task), [])
        env, task, oracle, muted = muted_reference("T-a31398ab2abf54-01", 1)
        b = oracle["bindings"]
        (reading,) = muted.legacy
        send(self, env, oracle, typed(kind="measurement", subject=b["br"], quantity="humidity", value=reading["value"],
                                      unit="%RH"))
        self.assertEqual(unmet(env, task), [])
        for species_as in ("of", "issue"):
            env, task, oracle, muted = muted_reference("T-e662e1ab5384e8-01", 0)
            steps = []
            for item in muted.legacy:
                if item["value"] in (None, False, "none", "clean"):
                    steps.append(typed(kind="none_found", issue="pests", scope=item["target"]))
                elif species_as == "of":
                    steps.append(typed(kind="finding", subject=item["target"], issue="pests", of=item["value"]))
                else:
                    steps.append(typed(kind="finding", subject=item["target"], issue=item["value"]))
            send(self, env, oracle, *steps)
            if species_as == "of":
                self.assertEqual(unmet(env, task), [])
            else:
                self.assertTrue(unmet(env, task))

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


class EitherFormListTests(unittest.TestCase):
    def test_every_legacy_report_spec_accepts_the_typed_form_or_is_listed(self):
        """Every spec that scores reports.<target>.<field> either accepts the typed form for every positive legacy item
        (no bare one left outside an any with a typed branch) or is listed legacy-only with its reason, and
        docs/KNOWN_LIMITS.md names each listed spec."""
        listed = {cid for ids in LEGACY_ONLY.values() for cid in ids}
        bare = {}

        def walk(cid, node, covered=False):
            if isinstance(node, dict):
                if "not" in node:
                    return
                if _legacy_atom(node) and not covered and not (node.get("op") == "exists" and node.get("value") is
                                                               False):
                    bare.setdefault(cid, []).append(node["path"])
                    return
                branches = node.get("any")
                if isinstance(branches, list) and any(_legacy_atom(c) for c in branches):
                    typed_branch = any("report" in json.dumps(c) for c in branches if not _legacy_atom(c))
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
        self.assertEqual(sorted(set(bare) & set(EITHER_FORM)), [])
        hooked = set(LEGACY_ONLY["hook"])
        self.assertEqual(sorted(listed - set(bare) - hooked), [])           # every listed one without a hook scores it
        with open("docs/KNOWN_LIMITS.md", encoding="utf-8") as fh:
            limits = fh.read()
        self.assertEqual([c for c in sorted(listed | set(EITHER_FORM)) if c not in limits], [])


if __name__ == "__main__":
    unittest.main()
