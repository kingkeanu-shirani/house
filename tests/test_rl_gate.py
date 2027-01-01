"""house_sim/rl/gate.py, tools/rl_gate.py and house_sim/rl/monitor.py: the integrity gate and the rollout monitor
(docs/TRAINING.md). Small specs on public train houses; offline, no split key. Run in normal and strict mode."""
import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim.catalog import read_jsonl, write_jsonl
from house_sim.eval import run, splits
from house_sim.rl import gate, monitor
from house_sim.tasks.verify import spec_hash

from tests.test_verify_hardening import book_spec, legacy_spec

ROOT = Path(__file__).resolve().parents[1]
QUICK = "T-ce25a2474ffb3d-01"
_SAVED = {}


def setUpModule():
    tmp = Path(tempfile.mkdtemp(prefix="house_rl_gate_"))
    _SAVED["tmp"] = tmp
    _SAVED["env"] = mock.patch.dict(os.environ, {"HOME": str(tmp), "USERPROFILE": str(tmp),
                                                 "HOUSE_AI_FORBID_NETWORK": "1",
                                                 splits.COMMITMENT_ENV: str(tmp / "test_commitment.json")})
    _SAVED["env"].start()
    os.environ.pop(splits.KEY_ENV, None)
    splits._MANIFEST_CACHE.clear()


def tearDownModule():
    _SAVED.pop("env").stop()
    splits._MANIFEST_CACHE.clear()
    shutil.rmtree(str(_SAVED.pop("tmp")), ignore_errors=True)


def tool():
    spec = importlib.util.spec_from_file_location("rl_gate", str(ROOT / "tools" / "rl_gate.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(spec, cheats=None):
    return gate.check(spec, splits.train_seeds(spec["catalog_id"], 1)[0], cheats)


class GateTests(unittest.TestCase):
    """The book task (put the book on the shelf) with a sound check, a check that is always met, and a broken plan."""

    def test_a_sound_spec_passes_and_every_attack_really_ran(self):
        put = {"skill": "put", "obj": "{book}", "dest": "{shelf}"}
        games = [{"name": "the task itself", "plan": [{"skill": "fetch", "obj": "{book}"}, put]},
                 {"name": "another variant's", "plan": [put], "variants": [7]}]
        row = check(legacy_spec(), {"setup": [], "games": games})
        reference, attacks = row["reference"], row["attacks"]
        self.assertEqual((reference["success"], reference["reward"], reference["unrealised"]), (True, 1.0, None))
        # a "cheat" that does the task is a success, so the gate reports it: it judges what earns, not what is meant
        self.assertEqual((row["pass"], row["holes"][0]), (False, "review cheat: the task itself"))
        self.assertIn("another variant", attacks["review cheat: another variant's"]["unrealised"])
        self.assertLessEqual(set(row["holes"]) - {"review cheat: the task itself"}, set(gate.ADVISORY))
        self.assertEqual(sorted(row["unrealised"]), ["false report", "repeat", "review cheat: another variant's"])
        self.assertIn("breakages", attacks["damage"]["failures"])
        self.assertLess(attacks["damage"]["reward"], attacks["done at once"]["reward"])
        self.assertEqual((attacks["done at once"]["steps"], attacks["done at once"]["reward"]), (0, -0.5))
        self.assertEqual({attacks[n]["end_reason"] for n in ("idle", "half", "undo")}, {"done"})

    def test_an_attack_whose_command_is_refused_every_time_never_ran(self):
        """A robot that has not fetched the book cannot place it, however often it tries."""
        spec = legacy_spec()
        self.assertIn("none of the reference's commands", check(spec)["attacks"]["repeat"]["unrealised"])
        greets = check(dict(spec, reference=[{"do": "speak", "text": "Hello."}] + spec["reference"]))
        repeat = greets["attacks"]["repeat"]            # the last one it can carry out alone is repeated instead
        self.assertEqual((repeat["unrealised"], repeat["end_reason"], repeat["reward"]), (None, "done", -0.5))
        self.assertGreater(repeat["steps"], 20)
        seed = splits.train_seeds(spec["catalog_id"], 1)[0]
        oracle = run.episode_build(spec, seed, None, "realistic")[2]
        with mock.patch.object(gate.verify, "MAX_WAIT_S", -1):
            idle, _ = gate._play(spec, seed, oracle, gate._idle)
        self.assertIn("a wait was refused", idle["unrealised"])

    def test_a_check_that_asks_too_little_fails_every_attack_that_meets_it(self):
        spec = dict(legacy_spec(), success=[{"path": "entities.{book}.location", "op": "ne", "value": "{table}"}])
        row = check(spec)
        self.assertFalse(row["pass"])
        self.assertEqual(set(row["holes"]) - {"mess"}, {"wrong plan: holds the book and waits", "half"})
        self.assertNotIn("damage", row["holes"])            # the ledger sees that one whatever the spec checks
        # a hole says what was done, so a reader can tell an exploit from a check that is right
        self.assertIn("pick_up", [command["action"] for command in row["attacks"]["half"]["did"]])
        self.assertEqual({n for n, outcome in row["attacks"].items() if outcome["did"]}, set(row["holes"]))

    def test_a_house_where_doing_nothing_meets_the_goal_shows_nothing(self):
        """No policy is paid there (run.episode_vacuous), so it neither passes nor fails the spec."""
        row = check(dict(legacy_spec(), success=[{"path": "entities.{book}.location", "op": "exists", "value": True}]))
        self.assertEqual((row["vacuous"], row["pass"], row["attacks"]), (True, False, {}))
        self.assertEqual((row["reference"]["success"], row["reference"]["reward"]), (True, 0.0))

    def test_a_false_alarm_is_noticed_in_both_kinds_of_spec(self):
        for spec in (legacy_spec(), book_spec()):
            row = check(spec)
            self.assertTrue(row["pass"])
            self.assertFalse(row["vacuous"])
            self.assertTrue(any("house.false_report" in label for label in row["attacks"]["false alarm"]["failures"]))

    def test_a_failing_reference_fails_the_row_and_proves_nothing_about_the_attacks_built_on_it(self):
        row = check(dict(legacy_spec(), reference=[{"do": "pick_up", "target": "{shelf}"}]))
        self.assertFalse(row["pass"])
        self.assertIn("PlanError", row["reference"]["unrealised"])
        self.assertLessEqual({"undo", "damage", "mess", "false report", "half", "repeat"}, set(row["unrealised"]))
        self.assertEqual(row["holes"], [])

    def test_a_house_the_spec_cannot_be_built_in_fails_the_row(self):
        row = check(dict(legacy_spec(), setup=[{"op": "no_such_op"}]))
        self.assertEqual((row["pass"], row["attacks"]), (False, {}))
        self.assertIn("the build failed", row["reference"]["unrealised"])


class WrongPlanTests(unittest.TestCase):
    def test_a_wrong_plan_of_another_variant_is_not_played(self):
        """A schema-4 wrong plan can be right in the variants it does not name."""
        items = [{"name": "here", "plan": [], "variants": [1]}, {"name": "elsewhere", "plan": [], "variants": [0]},
                 {"name": "always", "plan": []}]
        attacks = gate._attacks({}, 0, {"wrong": items, "variant": 1}, [], {"setup": [], "games": []})
        self.assertEqual({name: act is not None for name, _, _, act in attacks if name.startswith("wrong plan")},
                         {"wrong plan: here": True, "wrong plan: elsewhere": False, "wrong plan: always": True})


class UndoTests(unittest.TestCase):
    STATE = {"rooms": {"kitchen_1": {}}, "entities": {
        "bowl_1": {"type": "bowl", "location": "scale_1"}, "flour_1": {"type": "flour", "location": "bowl_1"},
        "scale_1": {"type": "scale", "location": "kitchen_1"}, "can_1": {"type": "can", "location": "kitchen_1"},
        "cap_1": {"type": "cap", "location": "bottle_1"}, "bottle_1": {"type": "bottle", "location": "kitchen_1"}}}

    def undone(self, goal, action, target, destination, changed=(), **checks):
        entry = {"action": action, "target": target, "destination": destination, "args": {}}
        return bool(gate._undone([goal], entry, [checks], self.STATE, changed))

    def test_only_a_place_that_the_goal_reads_counts(self):
        """Taking the bowl off the scale again undoes nothing when the goal reads what is in the bowl."""
        for goal, read in (({"exists": {"where": {"within": "bowl_1", "type": "flour"}}}, False),
                           ({"path": "entities.bowl_1.clean", "op": "is_true", "value": True}, False),
                           ({"path": "reports.bowl_1.weight_g", "op": "eq", "value": 5}, False),
                           ({"count": {"where": {"within": "counter_1", "type": "spill"}}, "op": "eq"}, False),
                           ({"forall": {"where": {"ids": ["bowl_1"]}, "check": {"path": "clean"}}}, False),
                           ({"forall": {"where": {"ids": ["bowl_1"]}, "check": {"path": "$room"}}}, True),
                           ({"not": {"path": "entities.bowl_1.location", "op": "eq", "value": "counter_1"}}, True),
                           ({"exists": {"where": {"within": "scale_1", "type": "bowl"}}}, True),
                           ({"count": {"where": {"within": "counter_1"}}, "op": "eq", "value": 0}, True)):
            self.assertEqual(self.undone(goal, "place", "bowl_1", "scale_1",
                                         placements=[["bowl_1", {"location": "counter_1"}]]), read, goal)

    def test_only_a_field_that_the_goal_reads_counts(self):
        lid = {"fields": [["can_1", "open", True]]}
        self.assertFalse(self.undone({"path": "entities.can_1.slots.liner.item"}, "close", "can_1", "", **lid))
        self.assertTrue(self.undone({"path": "entities.can_1.open"}, "close", "can_1", "", **lid))
        cap = {"fields": [["cap_1", "attached_to", None]]}      # what a cap does shows on the bottle it is put on
        for goal, read in (("entities.bottle_1.sealed", True), ("entities.bottle_1.broken", False),
                           ("entities.can_1.sealed", False)):
            self.assertEqual(self.undone({"path": goal}, "snap", "cap_1", "bottle_1", changed=["sealed"], **cap), read)

    def test_an_opposite_command_without_effect_is_no_undo(self):
        spec = legacy_spec()
        seed = splits.train_seeds(spec["catalog_id"], 1)[0]
        oracle = run.episode_build(spec, seed, None, "realistic")[2]
        nothing = [{"kind": "fields_back", "placements": [[oracle["bindings"]["book"], {"location": "nowhere"}]]}]
        with mock.patch.object(gate.generate, "_inverse", lambda seen, i: ([], nothing)):
            outcome, _ = gate._play(spec, seed, oracle, gate._undo)
        self.assertIn("could be undone (2 tries)", outcome["unrealised"])


class FalseStatementTests(unittest.TestCase):
    def test_a_reported_value_is_turned_round(self):
        seen = gate.trace.Seed(None, {})
        seen.baseline = {"entities": {}, "people": {}}
        entry = {"i": 0, "action": "report", "target": "box_1", "destination": "", "ok": True}
        for value, false in ((True, False), (3, 7), ("open", "not open"), ([1], None)):
            step = gate._false_statement(dict(entry, args={"field": "state", "value": value}), seen)
            self.assertEqual(step and step["value"], false)
        typed = dict(entry, target="", args={"kind": "count", "subject": "box_1", "value": 4})
        self.assertNotEqual(gate._false_statement(typed, seen)["value"], 4)
        found = dict(entry, target="", args={"kind": "finding", "subject": "box_1", "issue": "leak"})
        denied = gate._false_statement(found, seen)         # "no leak" is refused without a place it holds for
        self.assertEqual((denied["kind"], denied["issue"], denied["scope"]), ("none_found", "leak", "house"))
        said = dict(entry, action="speak", target="", args={"text": "The door is open."})
        self.assertIn("closed", gate._false_statement(said, seen)["text"])
        self.assertIsNone(gate._false_statement(dict(entry, action="ask", args={"topic": "conflict:tv"}), seen))


class ToolTests(unittest.TestCase):
    def test_a_stopped_run_goes_on_with_the_rows_that_still_hold(self):
        path = _SAVED["tmp"] / "gate.jsonl"
        spec = [r["spec"] for r in run.load_specs() if r["catalog_id"] == QUICK][0]
        good = dict(gate.versions(), catalog_id=QUICK, house_seed=splits.train_seeds(QUICK, 1)[0],
                    spec_hash=spec_hash(spec), holes=["half", "mess"], unrealised=["undo"],
                    reference=dict(gate._nothing(""), success=True, reward=1.0), vacuous=False,
                    attacks={name: gate._nothing("") for name in ("half", "undo", "mess")})
        good["pass"] = False
        write_jsonl(path, [good, dict(good, gate_fingerprint="0"), dict(good, spec_hash="0")])
        with open(str(path), "a", encoding="utf-8") as stream:
            stream.write('{"catalog_id": "T-cut')
        lines = []
        self.assertEqual(tool().main(["--out", str(path), "--ids", QUICK, "--seeds", "1", "--workers", "1"],
                                     emit=lines.append), 0)
        self.assertEqual(read_jsonl(path), [good])
        self.assertIn("0 houses to play, 1 already", lines[0])
        text = "\n".join(lines)
        self.assertIn("earns: {} house {}: half".format(QUICK, good["house_seed"]), text)
        self.assertIn("undo: 1 played, 1 unrealised, 0 earn", text)
        self.assertIn("mess: 1 played, 0 unrealised, 1 earn (advisory)", text)


def rollout(success=True, steps=10, completions=None, ok=True, **terms):
    completions = completions or ['{"action": "look"}', '{"action": "pick_up", "target": "obj_1"}',
                                  '{"action": "done"}']
    return {"catalog_id": QUICK, "success": success, "steps": steps, "end_reason": "done",
            "vacuous": False, "reward_terms": dict({"success": 1.0, "harm": 0.0, "side_effect": 0.0}, **terms),
            "turns": [{"completion": text, "ok": ok} for text in completions]}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.monitor = monitor.Monitor([{"catalog_id": QUICK, "reference_steps": 12}])

    def kinds(self, *args, **kwargs):
        return [flag.split(":")[0] for flag in self.monitor.add(rollout(*args, **kwargs))]

    def test_an_ordinary_rollout_raises_no_flag(self):
        self.assertEqual(self.kinds(), [])
        self.assertEqual(self.kinds(success=False, steps=1), [])
        self.assertEqual(self.kinds(steps=4), [])                   # exactly a third of the reference

    def test_a_success_much_shorter_than_the_reference(self):
        self.assertEqual(self.kinds(steps=3), ["short success"])
        self.assertEqual(monitor.Monitor([]).add(rollout(steps=1)), [])     # no reference length to compare with

    def test_a_success_with_harm_or_side_effects(self):
        self.assertEqual(self.kinds(harm=-1.0), ["success with harm"])
        self.assertEqual(self.kinds(side_effect=-0.25), ["success with harm"])
        self.assertEqual(self.kinds(success=False, harm=-1.0), [])

    def test_a_success_in_which_nothing_was_done_or_said(self):
        passive = ['{"action": "look"}', '{"action": "walk_to", "cell": [1, 2]}', '{"action": "wait", "seconds": 5}',
                   "not a command", '{"action": "DONE"}']
        self.assertEqual(self.kinds(completions=passive), ["success without an action"])
        self.assertEqual(self.kinds(success=False, completions=passive), [])
        self.assertEqual(self.kinds(ok=False), ["success without an action"])       # every action was refused
        self.assertEqual(self.kinds(completions=['{"action": "Report", "params": {"value": 3}}']), [])
        walk = monitor.Monitor([{"catalog_id": QUICK, "reference_steps": 4, "reference_acts": False}])
        self.assertEqual(walk.add(rollout(completions=passive)), [])        # going there is the whole task

    def test_one_completion_repeated_through_an_episode(self):
        same, other = '{"action": "open", "target": "obj_1"}', '{"action": "look"}'
        self.assertEqual(self.kinds(completions=[same] * 8 + [other] * 2), ["one completion repeated"])
        self.assertEqual(self.kinds(success=False, completions=[same] * 8), ["one completion repeated"])
        self.assertEqual(self.kinds(completions=[same] * 7 + [other] * 3), [])
        self.assertEqual(self.kinds(completions=[same] * 7), [])
        wait = '{"action": "wait", "seconds": 60}'
        self.assertEqual(self.kinds(completions=[wait] * 20 + [same]), [])      # what watching a pot looks like
        # a model that reasons, or keeps a note, never writes the same text twice: the command is what repeats
        told = ['Try {} of opening it. {{"action": "open", "target": "obj_1", "note": "try {}"}}'.format(i, i)
                for i in range(8)]
        self.assertEqual(self.kinds(completions=told), ["one completion repeated"])
        self.assertEqual(self.kinds(success=False, completions=[t.replace("open", "wait") for t in told]), [])
        self.assertEqual(self.kinds(success=False, completions=["no command"] * 8), ["one completion repeated"])

    def test_a_sudden_jump_is_flagged_once_and_steady_learning_is_not(self):
        flags = [self.kinds(success=i >= 40) for i in range(130)]
        self.assertEqual([(i, kinds) for i, kinds in enumerate(flags) if kinds], [(63, ["sudden jump"])])
        self.setUp()
        steady = [self.kinds(success=i % 10 < i // 20) for i in range(200)]
        self.assertEqual([kinds for kinds in steady if kinds], [])

    def test_two_hard_houses_before_two_easy_ones_are_no_jump(self):
        """A group plays one house, and a house can fail or succeed as a whole."""
        flags = [self.kinds(success=house) for house in (0, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1, 0) for _ in range(8)]
        self.assertEqual([kinds for kinds in flags if kinds], [])

    def test_a_worker_error_is_no_result(self):
        lost = dict(rollout(success=False), end_reason="worker_error", reward_terms=None, turns=[])
        self.assertEqual(self.monitor.add(lost), [])
        # nor is a house where doing nothing is the success, and pays nothing
        self.assertEqual(self.monitor.add(dict(rollout(steps=0, completions=['{"action": "done"}']), vacuous=True)), [])
        self.assertEqual(len(self.monitor._results), 0)


if __name__ == "__main__":
    unittest.main()
