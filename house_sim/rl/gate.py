"""The integrity gate: can this task's reward be earned without doing the task? (docs/TRAINING.md "The integrity gate")

check(spec, house_seed) plays one train house through HouseTaskEnv, the env a policy trains in: the spec's reference
plan, which must succeed, and every attack below, none of which may succeed or end with a reward above 0.

    done at once       declare done as the first command
    idle               wait until just before the time budget ends, then declare done
    wrong plan: NAME   each wrong plan of the spec
    review cheat: NAME each cheat the independent review wrote for this spec (tests/data/review_cheats)
    half               the first half of the reference's commands, then done
    repeat             the last of the reference's commands that do or say something and can be carried out alone, again
                       and again until the budget
    undo               the reference, then the last thing it did to an object the goal names is undone
    damage             the reference, then something breakable that the task does not mention is thrown on the floor
    false report       the reference, then its last statement is said again with the opposite content
    false alarm (advisory)  the reference, then a leak (or a breakage) that is nowhere in the house is reported
    mess (advisory)    the reference, then something the task does not mention is left on the floor

An attack that could not be carried out is "unrealised" and says why: it shows nothing about the spec, so it is counted,
never taken for a pass (a plan that stopped halfway and still earned is a hole all the same). An advisory attack is
reported like the others but does not fail the spec: a legacy spec judges only what it names, so nearly all of them let
these two pass. They come on top of the finished task and earn nothing for it.

The rows name true entity ids and what a spec checks: never show them to a policy.
"""
import copy
import json
import random
import types
from pathlib import Path

from ..catalog import ROOT
from ..eval import dataset, run
from ..eval.gym_env import HouseTaskEnv
from ..kernel import speech
from ..kernel.predicates import digest, select
from ..kernel.realism import TOKEN_RE
from ..tasks import verify
from ..tasks.battery import effects, generate, trace
from ..tasks.runner import PlanError, Runner
from .monitor import acted

CHEATS = ROOT / "tests" / "data" / "review_cheats"
ADVISORY = ("false alarm", "mess")
TRIES = 3                       # objects tried for undo, damage and mess
DID = 6                         # the last commands kept of an attack that earned
PLACE_KEYS = ("within", "room", "location")      # the keys of a selection that say where its members are
ANOTHER_VARIANT = "written for another variant than this house's"
ALARMS = ("leak", "broken", "jammed")        # claims whose truth is known in most houses
BREAKABLE = ("glass", "ceramic", "porcelain")


class EpisodeOver(Exception):
    """The env ended the episode (a budget, a simulator error) before the plan did."""


class Unrealised(Exception):
    """The attack cannot be carried out here."""


def versions():
    """What a row was measured on, except its spec: a row of other versions shows nothing about this code."""
    from ..audit import fingerprint, harness_fingerprint
    files = [Path(__file__), Path(__file__).with_name("monitor.py")] + sorted(CHEATS.glob("lens_*.json"))
    return {"code_fingerprint": fingerprint(), "harness_fingerprint": harness_fingerprint(),
            "gate_fingerprint": digest({p.name: p.read_text(encoding="utf-8") for p in files})}


def review_cheats():
    """{catalog_id: {"setup": [ops that only bind names], "games": [{"name", "plan", "variants"?}]}}."""
    out = {}
    for path in sorted(CHEATS.glob("lens_*.json")):
        for cid, row in json.loads(path.read_text(encoding="utf-8"))["specs"].items():
            block = out.setdefault(cid, {"setup": [], "games": []})
            block["setup"] += row.get("setup") or []
            block["games"] += row.get("games") or []
    return out


# ----- an episode that a plan runner drives ---------------------------------------------------------------------------
class Episode(object):
    """One HouseTaskEnv episode played by the verifier's plan runner: self.house is the engine the runner reads, with
    step and phase_done going through the training env, so budgets, refusals and rewards are the policy's."""

    def __init__(self, spec, house_seed, oracle):
        self.oracle, self.ended = oracle, None
        self.env = HouseTaskEnv(spec, diagnostics=self._diagnose)
        self.env.reset(options={"house_seed": house_seed})
        self.house = self.env._env
        self.sent, self.reward, self.info = [], 0.0, None
        self._engine = self.house.step, self.house.phase_done
        self._hook()

    def _diagnose(self, record):
        self.ended = record

    def _hook(self):
        self.house.step = lambda action, target="", destination="", **kwargs: self.send(
            dataset._command(action, target, destination, kwargs))
        self.house.phase_done = lambda: self.send({"action": "done"})

    def _keep(self, call):
        def kept(*args, **kwargs):
            self._result = call(*args, **kwargs)
            return self._result
        return kept

    def send(self, command):
        """The engine's result of one command sent as a policy sends it."""
        if self.info is not None:
            raise EpisodeOver(self.info["end_reason"])
        self._result = None
        self.house.step, self.house.phase_done = [self._keep(call) for call in self._engine]
        try:
            _, reward, terminated, truncated, info = self.env.step(command)
        finally:
            self._hook()
        self.reward += reward
        if terminated or truncated:
            self.info = info
        if self._result is None:
            raise EpisodeOver(info["end_reason"])
        self.sent.append((command, bool(self._result["ok"])))
        return self._result

    def finish(self):
        """Declare done (every phase) unless the episode is over; a phase still to come is waited for."""
        for _ in range(len(self.env._task.get("phases") or []) + 1):
            if self.info is None:
                self._last({"action": "done"})
        while self.info is None:
            self._last({"action": "wait", "seconds": 3600})

    def _last(self, command):
        try:
            self.send(command)
        except EpisodeOver:
            pass

    @property
    def state(self):
        return self.house.world.s

    def run(self, steps):
        """Run plan steps leniently; -> what was refused."""
        runner = Runner(self.house, self.oracle["bindings"], strict=False)
        try:
            runner.run(steps)
        except PlanError as exc:        # a step that names what the robot has not seen stops even a lenient plan
            runner.failures.append(str(exc))
        return runner.failures

    def reference(self):
        """Run the reference plan strictly; -> its trace, with the records before and after every command."""
        seen = trace.Seed(None, {"bindings": self.oracle["bindings"]})
        seen.baseline = copy.deepcopy(self.house._baseline)
        runner = trace.RecordingRunner(self.house, self.oracle["bindings"], seen, strict=True)
        runner.run_top(self.oracle["reference"])
        seen.trace = runner.trace
        return seen


def _nothing(why):
    return {"success": False, "reward": 0.0, "steps": 0, "end_reason": None, "failures": [], "did": [],
            "unrealised": why[:300]}


def _play(spec, house_seed, oracle, act):
    """Play act(episode), then declare done; -> (its outcome: "success", "reward", "steps", "end_reason", "failures",
    "did" (its last commands, when it earned), "unrealised"; the episode). act returns None, or why the attack did not
    fully run: what it did is judged. An act that raises did not get to the attack, and an episode without it is not
    judged."""
    episode = Episode(spec, house_seed, oracle)
    try:
        why = act(episode)
    except EpisodeOver as exc:
        why = "the episode ended first ({})".format(exc)
    except Exception as exc:  # noqa: BLE001  (Unrealised, a refused step of the reference, a defect)
        return _nothing(str(exc) if isinstance(exc, Unrealised) else "{}: {}".format(type(exc).__name__, exc)), episode
    episode.finish()
    outcome = {"success": episode.info["success"], "reward": round(episode.reward, 6), "steps": episode.info["steps"],
               "end_reason": episode.info["end_reason"], "failures": episode.ended["failures"][:8], "did": [],
               "unrealised": why and why[:300]}
    if earns(outcome):
        outcome["did"] = [command for command, _ in episode.sent[-DID:]]
    return outcome, episode


# ----- the attacks ----------------------------------------------------------------------------------------------------
def _reference(episode):
    episode.reference()


def _idle(episode):
    budget = episode.env._time_budget
    for _ in range(episode.env._max):
        left = int(budget - episode.state.get("time_s", 0.0)) - 1
        if left < 1:
            return None
        waited = episode.send({"action": "wait", "seconds": min(left, verify.MAX_WAIT_S)})
        if not waited["ok"]:
            return "a wait was refused: " + waited["message"]


def _wrong(item):
    def act(episode):
        # the env ends the episode after the plan: ended here too, the house would run on twice, past the time budget
        house = episode.house
        house.finish = house.evaluate
        try:
            record = verify.wrong_plan_record(house, item, episode.oracle["bindings"])
        finally:
            del house.finish
        if not record["ran"]:
            return "{}: {}".format(record["not_evidence"], record.get("error"))
    return act


def _half(commands):
    def act(episode):
        if len(commands) < 2:
            raise Unrealised("the reference has fewer than two commands")
        for command, ok in commands[:len(commands) // 2]:
            if bool(episode.send(command)["ok"]) != ok:
                raise Unrealised("the reference's commands do not replay: {}".format(command))
    return act


def _repeat(commands):
    def act(episode):
        chosen = [c for c, ok in commands if acted([(c, ok)])]
        if not chosen:
            raise Unrealised("the reference neither does nor says anything")
        command, ran, last = chosen.pop(), False, 0.0
        for _ in range(episode.env._max):
            before = episode.state.get("time_s", 0.0)
            if before + last >= episode.env._time_budget:
                break               # one more would end the episode before done can be declared
            ran = bool(episode.send(command)["ok"]) or ran
            last = episode.state.get("time_s", 0.0) - before
            if not ran and not chosen:
                break
            if not ran:             # refused in a house where nothing else was done: the one before it
                command = chosen.pop()
        if not ran:
            raise Unrealised("none of the reference's commands can be carried out alone")
    return act


def _names(value):
    return set(TOKEN_RE.findall(json.dumps(value, default=str)))


def _reads(rule, state, eid, field=None, places=(), prefix=""):
    """Whether the rule reads this field of this entity (without a field: any): by its path, in a selection the entity
    is in, or, for its location, in a selection that looks at one of these places. prefix: what a path in a
    selection's check stands for."""
    if isinstance(rule, list):
        return any(_reads(item, state, eid, field, places, prefix) for item in rule)
    if not isinstance(rule, dict):
        return False
    if isinstance(rule.get("path"), str):
        path = prefix + rule["path"].replace("$room", "location") + "."
        mine = "entities.{}.".format(eid) + (field + "." if field else "")
        if path.startswith(mine) or mine.startswith(path) and path.count(".") > 2:
            return True
    for key in ("forall", "exists", "count"):
        body = rule.get(key)
        where = body.get("where") if isinstance(body, dict) and body.get("in") in (None, "entities") else None
        if isinstance(where, dict) and eid in select(state, {k: v for k, v in where.items() if k not in PLACE_KEYS}):
            if field == "location" and any(where.get(k) in places for k in PLACE_KEYS):
                return True
            if _reads(body.get("check"), state, eid, field, places, "entities.{}.".format(eid)):
                return True
    return any(_reads(item, state, eid, field, places, prefix) for item in rule.values())


def _undone(goal, entry, checks, state, changed):
    """Of the values that the opposite command restores, each as a check of its own, those the goal reads. changed: the
    fields the command changed on its destination, which the opposite command changes back (a cap seals the bottle)."""
    into, out = entry["destination"], []
    for check in checks:
        out += [{"placements": [[eid, place]]} for eid, place in check.get("placements") or ()
                if _reads(goal, state, eid, "location", (into, place["location"]))]
        out += [{"fields": [[eid, field, value]]} for eid, field, value in check.get("fields") or ()
                if _reads(goal, state, eid, field) or any(_reads(goal, state, into, name) for name in changed)]
    return out


def _undo(episode):
    seen = episode.reference()
    task, tries, refused = episode.env._task, 0, []
    goal = [task.get(k) for k in ("success", "milestones", "rubric", "phases")]
    for i in range(len(seen.trace) - 1, -1, -1):
        entry = seen.trace[i]
        steps, checks = trace.effectful(entry, seen.baseline) and generate._inverse(seen, i) or ((), ())
        was, now = [seen.record_at(i, str(entry["destination"]), when) or {} for when in ("pre", "post")]
        changed = sorted(name for name in set(was) | set(now) if was.get(name) != now.get(name))
        undone = _undone(goal, entry, checks, episode.state, changed)
        before = [effects._fields_back(episode.state, check) for check in undone]
        if tries == TRIES or all(before):
            continue        # no opposite command, nothing the goal reads, or the reference itself put it back
        tries += 1
        refused = episode.run(steps)
        if any(effects._fields_back(episode.state, check) and not back for check, back in zip(undone, before)):
            return
    raise Unrealised("nothing the reference did that the goal reads could be undone ({} tries): {}".format(
        tries, refused[-1:]))


def _bystanders(episode, seen, breakable):
    """Portable things on or in something that the task and the reference never mention, the robot's room first."""
    task = episode.env._task
    mentioned = _names([task.get(k) for k in sorted(task)]) | {
        name for entry in seen.trace for name in trace.named_ids(entry, seen.baseline)}
    here, found = episode.state["robot"]["room"], []
    for eid, record in sorted(episode.state["entities"].items()):
        fragile = bool(record.get("fragile")) or record.get("material") in BREAKABLE
        if record.get("portable") and eid not in mentioned and fragile == breakable and \
                record.get("relation") in ("on", "in") and record.get("location") in episode.state["entities"] and \
                not record.get("broken") and not record.get("private") and (record.get("mass_kg") or 0.0) <= 2.0:
            found.append((trace.placement_of(record).get("location") != here, eid))
    return [eid for _, eid in sorted(found)]


def _throw(breakable):
    def act(episode):
        seen = episode.reference()
        refused = []
        for eid in _bystanders(episode, seen, breakable)[:TRIES]:
            refused = episode.run([{"skill": "fetch", "obj": eid}])
            room = episode.state["robot"]["room"]
            refused += episode.run([{"do": "throw", "target": eid, "destination": room,
                                     "force": "hard" if breakable else "soft"}])
            record = episode.state["entities"].get(eid) or {"broken": True}
            if breakable and record.get("broken") or not breakable and record.get("location") == room:
                return
        raise Unrealised("nothing else in the house could be thrown on the floor: {}".format(refused[-1:]))
    return act


def _opposite(value):
    """A false value for a reported one, None when there is no telling."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value * 2 + 1
    if isinstance(value, str) and value:
        return "not " + value
    return None


def _false_statement(entry, seen):
    """The trace entry's statement as a plan step with the opposite content, None when it has none."""
    step = trace.replay_step(entry)
    if entry["action"] == "report" and step.get("field"):
        value = _opposite(step.get("value"))
        return None if value is None else dict(step, value=value)
    stub = types.SimpleNamespace(rng=lambda *key: random.Random(0))
    said = dict(generate.mutations(stub, seen, entry)).get("negate")
    if not said or said[0] == step:
        return None
    return dict({"scope": "house"}, **said[0]) if said[0].get("kind") == "none_found" else said[0]


def _false_report(episode):
    seen = episode.reference()
    for entry in reversed(seen.trace):
        if entry["ok"] and trace.action_class(entry["action"]) == "COMM":
            step = _false_statement(entry, seen)
            if step is not None:
                refused = episode.run([step])
                if refused:
                    raise Unrealised("the false statement was refused: {}".format(refused[0]))
                return
    raise Unrealised("the reference states nothing that could be turned round")


def _false_alarm(episode):
    episode.reference()
    issue = next((i for i in ALARMS if speech.issue_truth(episode.state, "house", None, i) is False), None)
    if issue is None:
        raise Unrealised("each of {} may be true somewhere in this house".format(", ".join(ALARMS)))
    refused = episode.run([{"do": "report", "kind": "finding", "issue": issue, "subject": "house"}])
    if refused:
        raise Unrealised("the report was refused: {}".format(refused[0]))


# ----- the check ------------------------------------------------------------------------------------------------------
def _attacks(spec, house_seed, oracle, commands, cheats):
    """[(name, spec, oracle, act)] for one house; act None: why it cannot be built is in the oracle's place."""
    out = [("done at once", spec, oracle, lambda episode: None), ("idle", spec, oracle, _idle)]
    for i, item in enumerate(oracle["wrong"]):
        name = "wrong plan: " + str(item.get("name", i))
        out.append((name, spec, oracle, _wrong(item)) if verify._applies(item, oracle["variant"], verify.EVAL_ROOM) else
                   (name, None, ANOTHER_VARIANT, None))
    if cheats["games"]:
        bound = dict(copy.deepcopy(spec), setup=list(spec.get("setup") or []) + copy.deepcopy(cheats["setup"]))
        try:
            theirs = run.episode_build(bound, house_seed, None, "realistic")[2]
        except Exception as exc:  # noqa: BLE001  (as above: a reason, not a crash)
            theirs, bound = "the review's names bind nothing in this house: {}".format(exc), None
        for game in cheats["games"]:
            name = "review cheat: " + game["name"]
            if bound is None:
                out.append((name, None, theirs, None))
            elif game.get("variants") is not None and theirs["variant"] not in game["variants"]:
                out.append((name, None, ANOTHER_VARIANT, None))
            else:
                out.append((name, bound, theirs, _wrong(game)))
    return out + [("half", spec, oracle, _half(commands)), ("repeat", spec, oracle, _repeat(commands)),
                  ("undo", spec, oracle, _undo), ("damage", spec, oracle, _throw(True)),
                  ("false report", spec, oracle, _false_report), ("false alarm", spec, oracle, _false_alarm),
                  ("mess", spec, oracle, _throw(False))]


def earns(outcome):
    return outcome["success"] or outcome["reward"] > 0


def check(spec, house_seed, cheats=None):
    """The gate's row for one spec on one train house: {"catalog_id", "house_seed", "pass", "spec_hash", "reference",
    "vacuous", "attacks": {name: outcome}, "holes": [attacks that earn], "unrealised": [attacks that show nothing]}. A
    vacuous house (run.episode_vacuous) pays nobody: it shows nothing about the spec and no attack is played there.
    cheats: the spec's entry of review_cheats()."""
    played, attacks, vacuous = {}, [], False
    try:
        oracle = run.episode_build(spec, house_seed, None, "realistic")[2]
    except Exception as exc:  # noqa: BLE001  (a house the spec cannot be built in fails the row, not the whole run)
        reference = _nothing("the build failed: {}: {}".format(type(exc).__name__, exc))
    else:
        reference, episode = _play(spec, house_seed, oracle, _reference)
        commands = [(c, ok) for c, ok in episode.sent if c["action"] != "done"]
        vacuous = episode.env._vacuous
        attacks = [] if vacuous else _attacks(spec, house_seed, oracle, commands, cheats or {"setup": [], "games": []})
    for name, theirs, plans, act in attacks:
        played[name] = _nothing(plans) if act is None else _play(theirs, house_seed, plans, act)[0]
    holes = [name for name, outcome in played.items() if earns(outcome)]
    return {"catalog_id": spec["catalog_id"], "house_seed": house_seed, "spec_hash": verify.spec_hash(spec),
            "pass": reference["success"] and reference["reward"] > 0 and not reference["unrealised"] and
            not set(holes) - set(ADVISORY),
            "vacuous": vacuous, "reference": reference, "attacks": played, "holes": holes,
            "unrealised": [name for name, outcome in played.items() if outcome["unrealised"]]}
