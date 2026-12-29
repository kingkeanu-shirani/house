"""Seeds the verifier never looked at: an episode in which doing nothing already meets the goal is vacuous (left out of
every success rate, and counted), and idle and a legacy spec's wrong plans are run on extra public seeds, where each one
that passes is listed (tasks/verify.py idle_meets_goal and unearned, eval/run.py episode_vacuous, tools/run_check.py
extra, .github/workflows/extra-seeds.yml)."""
import copy
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from house_sim.eval import agents as A, gym_env, leaderboard as lb, run as R                 # noqa: E402
from house_sim.eval.common import load_authored                                             # noqa: E402
from house_sim.kernel.plugins import load_domains                                           # noqa: E402
from house_sim.tasks import seeds as seeds_mod, verify                                      # noqa: E402
from house_sim.tasks.runner import build, make_env, run_plan                                # noqa: E402

ALARM = "A-d9e7a4d5d112d2-01"       # its nuisance alarm clears by itself in some kitchens (alarm_spec)
CLEARS, SOUNDS = 4, 0               # a seed whose alarm does, one whose alarm does not (both burnt toast)
BINS, PANEL, GATE = "T-c49fadcea69182-01", "A-926bc611ae9158-01", "T-94a0a940224c22-01"
HUSH_AND_AIR = [{"skill": "approach", "target": "{detectors_kitchen}"},
                {"do": "set", "target": "{detectors_kitchen}", "setting": "hush", "value": True},
                {"skill": "approach", "target": "{fan}"}, {"do": "switch_on", "target": "{fan}"},
                {"do": "wait", "seconds": 600}]
AIR_THEN_HUSH = HUSH_AND_AIR[2:4] + HUSH_AND_AIR[:2] + [{"do": "wait", "seconds": 900}]       # not the author's plan


def alarm_spec():
    """The alarm spec without its milestone (the robot has been in the smoky room), which idling never meets, and the
    wrong plan only that catches: a goal that an idle robot meets wherever the alarm clears by itself."""
    spec = copy.deepcopy(load_authored()[0][ALARM])
    toast = spec["variants"][0]
    del toast["required_milestones"], toast["milestones"]["smoky_room_seen"]
    toast["wrong"] = [w for w in toast["wrong"] if "never looking where the smoke comes from" not in w["name"]]
    return spec


def tool():
    spec = importlib.util.spec_from_file_location("run_check_extra", str(ROOT / "tools" / "run_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Waits(A.Agent):
    """Does nothing for ten minutes, then declares done."""
    name = "waits"

    def reset(self, instruction, observation, action_catalog):
        self.waited = False

    def act(self, observation, last_result):
        if self.waited:
            return {"action": "done"}
        self.waited = True
        return {"action": "wait", "seconds": 600}


class _Specs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.spec = alarm_spec()

    def play(self, seed, agent, plan=None):
        """The harness's record of one episode; plan: what the scripted (oracle) agent does instead of the reference."""
        spec = copy.deepcopy(self.spec)
        if plan is not None:
            spec["variants"][0]["reference"] = copy.deepcopy(plan)
        return R.run_episode(spec, {"catalog_id": ALARM, "split": "dev", "seed": seed}, agent)


class VacuousEpisodeTests(_Specs):
    def test_an_idle_agent_earns_nothing_where_the_alarm_clears_by_itself(self):
        record = self.play(CLEARS, Waits())
        self.assertTrue(record["success"], record["failures"])          # the state does meet the goal ...
        self.assertTrue(record["vacuous"])                              # ... and the episode counts for nobody

    def test_an_honest_run_there_is_left_out_not_failed(self):
        for plan in (HUSH_AND_AIR, AIR_THEN_HUSH):
            record = self.play(CLEARS, A.ScriptedOracle(), plan)
            self.assertTrue(record["success"], record["failures"])
            self.assertTrue(record["vacuous"])

    def test_where_the_alarm_keeps_sounding_honest_plans_count_and_idle_fails(self):
        for plan in (HUSH_AND_AIR, AIR_THEN_HUSH):
            record = self.play(SOUNDS, A.ScriptedOracle(), plan)
            self.assertTrue(record["success"], record["failures"])
            self.assertFalse(record["vacuous"])
        record = self.play(SOUNDS, Waits())
        self.assertFalse(record["success"])
        self.assertFalse(record["vacuous"])

    def test_a_goal_met_only_for_a_while_is_vacuous_too(self):
        """A legacy episode is judged at the moment of done: what matters is whether waiting ever meets the goal."""
        for facts, met in (({"passes_at": [60.0], "unconfirmed": []}, True),
                           ({"passes_at": [], "unconfirmed": [60.0]}, True),
                           ({"passes_at": [], "unconfirmed": []}, False)):
            with mock.patch.object(verify, "idle_rollout", return_value=(None, facts)):
                self.assertIs(verify.idle_meets_goal(None, {}), met)
        spec = copy.deepcopy(self.spec)         # done declared at once: the goal is gone before the first wait ends
        for until, met in ((50, True), (0, False)):
            spec["variants"][0]["success"] = [{"path": "time_s", "op": "lt", "value": until}]
            config, task, _ = build(spec, SOUNDS)
            self.assertIs(verify.idle_meets_goal(make_env(config, task, SOUNDS), task), met)

    def test_a_small_step_budget_does_not_blind_the_mark(self):
        """The idle run's samples are the harness's waits, not the robot's: a robot waits ten minutes in one step."""
        spec = copy.deepcopy(self.spec)
        spec["budget"]["steps"] = 2             # the alarm clears after three samples
        record = R.run_episode(spec, {"catalog_id": ALARM, "split": "dev", "seed": CLEARS}, Waits())
        self.assertTrue(record["success"], record["failures"])
        self.assertTrue(record["vacuous"])

    def test_a_schema_4_episode_is_vacuous_by_a_confirmed_idle_sample(self):
        spec = dict(self.spec, schema=4)
        for passes, vacuous in (([], False), ([120.0], True)):
            with mock.patch.object(R, "idle_counterfactual", return_value=mock.Mock(meta={"passes_at": passes})):
                self.assertIs(R.episode_vacuous(spec, {}, {}, 0, "realistic", "room"), vacuous)

    def test_a_run_leaves_vacuous_episodes_out_of_its_success_rate_and_says_how_many(self):
        flags = iter((False, True))     # the dev seeds hold no vacuous episode of this spec: the second is called one
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(R, "episode_vacuous", lambda *a, **k: next(flags)):
            said = []
            summary = R.run("oracle", "dev", [r for r in R.load_specs() if r["catalog_id"] == ALARM], Path(tmp) / "run",
                            verify="none", seeds=[0, 1], emit=lambda *a: said.append(" ".join(map(str, a))),
                            save_replays=False)
            records = [json.loads(line) for line in
                       (Path(tmp) / "run" / "episodes.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["vacuous"] for r in records], [False, True])
        self.assertEqual((summary["episodes"], summary["vacuous"]), (2, 1))
        self.assertEqual(summary["successes"], int(records[0]["success"]))
        self.assertEqual(summary["success_rate"], float(records[0]["success"]))
        self.assertIn("vacuous", [line for line in said if line.startswith("[2/2]")][0])


class VacuousScoringTests(unittest.TestCase):
    @staticmethod
    def record(cid, seed, success, vacuous=None, cost=0.0):
        out = {"catalog_id": cid, "seed_tag": "dev:{}".format(seed), "success": success, "cost_usd": cost,
               "goal_fraction": 1.0 if success else 0.5}
        return out if vacuous is None else dict(out, vacuous=vacuous)

    def rates(self, records):
        names = ["success_rate", "mean_goal_fraction", "cost_per_success"]
        return lb.bootstrap_units([[r] for r in records], names, 0)

    def test_success_metrics_leave_vacuous_episodes_out(self):
        counted = [self.record("T-a", 0, True, False, 1.0), self.record("T-a", 1, False, False, 1.0)]
        free = [self.record("T-a", 2, True, True, 5.0), self.record("T-b", 0, False, True, 5.0)]
        self.assertEqual(self.rates(counted + free), self.rates(counted))
        self.assertEqual(self.rates(counted)["success_rate"]["value"], 0.5)
        self.assertIsNone(self.rates(free)["success_rate"]["value"])

    def test_a_run_from_before_the_mark_scores_as_it_did(self):
        old = [self.record("T-a", 0, True), self.record("T-a", 1, False)]
        self.assertEqual(self.rates(old)["success_rate"], {"value": 0.5, "ci": None, "n": 2})

    def test_a_record_cannot_choose_its_own_mark(self):
        """A failed episode called vacuous, or a vacuous success not called so, would raise the rate."""
        scores = dict(lb.episode_scores({"success": True, "goal_fraction": 1.0, "steps": 1, "time_s": 1.0}, done=True))
        for mark in (True, False):
            replayed = dict(scores, vacuous=mark)
            self.assertEqual(lb.compare_scores(dict(replayed), replayed), [])
            lie = lb.compare_scores(dict(replayed, vacuous=not mark), replayed)
            self.assertEqual([m["field"] for m in lie], ["vacuous"])
        silent = lb.compare_scores(scores, dict(scores, vacuous=True))
        self.assertEqual([m["field"] for m in silent], ["vacuous"])
        self.assertEqual(lb.compare_scores(scores, dict(scores, vacuous=False)), [])

    def test_the_replay_of_a_log_finds_the_mark_itself(self):
        load_domains()
        spec = alarm_spec()
        log = {"steps": [{"sent": {"action": "wait", "seconds": 600}, "result": {"ok": True}},
                         {"command": {"action": "done"}, "done": True}], "done_declared": True}
        for seed, vacuous in ((CLEARS, True), (SOUNDS, False)):
            scores, issues, _ = lb.replay_episode(spec, seed, log)
            self.assertEqual(issues, [])
            self.assertIs(scores["vacuous"], vacuous)
            self.assertIs(R.replay_log(dict(log, seed=seed), spec)["vacuous"], vacuous)


class VacuousTrainingTests(_Specs):
    def test_the_training_env_pays_no_success_reward_for_a_vacuous_episode(self):
        for vacuous, reward in ((False, 1.0), (True, 0.0)):
            env = gym_env.HouseTaskEnv(self.spec)
            with mock.patch.object(R, "episode_vacuous", return_value=vacuous), \
                    mock.patch.object(R, "episode_verdict", return_value=(
                        {"success": True, "goal_fraction": 1.0, "failures": [], "metrics": {}, "score": 1.0}, None)):
                env.reset(seed=0)
                _, got, terminated, _, info = env.step({"action": "done"})
            self.assertTrue(terminated)
            self.assertEqual(got, reward)
            self.assertIs(info["vacuous"], vacuous)


    def test_a_reset_that_fails_in_the_idle_run_leaves_no_episode_to_step(self):
        env = gym_env.HouseTaskEnv(self.spec)
        with mock.patch.object(R, "episode_vacuous", side_effect=RuntimeError("the idle run failed")):
            with self.assertRaisesRegex(RuntimeError, "idle run failed"):
                env.reset(seed=0)
        with self.assertRaisesRegex(RuntimeError, "call reset"):
            env.step({"action": "done"})


class ExtraSeedTests(_Specs):
    def test_the_alarm_spec_itself_is_no_longer_met_by_idling(self):
        self.assertEqual(verify.unearned(load_authored()[0][ALARM], (CLEARS,))["passes"], [])

    def test_idle_is_listed_on_the_seed_where_the_alarm_clears(self):
        with mock.patch.object(verify, "run_plan", side_effect=AssertionError("a reference ran")):
            report = verify.unearned(self.spec, (SOUNDS, CLEARS))
        self.assertEqual(report["catalog_id"], ALARM)
        self.assertEqual(report["passes"], [{"seed": CLEARS, "plan": "idle"}])
        self.assertEqual(report["not_built"], [])

    def test_a_wrong_plan_that_passes_is_listed_by_name(self):
        """An honest plan filed as a wrong one stands for any wrong plan the goal does not catch."""
        spec = copy.deepcopy(self.spec)
        spec["variants"][0]["wrong"].append({"name": "hushes it and airs the kitchen", "plan": HUSH_AND_AIR})
        self.assertEqual(verify.unearned(spec, (SOUNDS,))["passes"],
                         [{"seed": SOUNDS, "plan": "hushes it and airs the kitchen"}])

    def test_the_wrong_plans_the_review_found_passing_make_their_mistake_there(self):
        """A crouching robot that stood up beside the open bins looked into them on seed 500, a blind walk that first
        went up to the glass missed it on seed 6, and a gate reached from the front yard on seed 9 does not open by the
        pull that was to leave it open: none of these plans did what its name says there."""
        for cid, seed in ((BINS, 500), (PANEL, 6), (GATE, 9)):
            self.assertEqual(verify.unearned(load_authored()[0][cid], (seed,))["passes"], [], cid)

    def test_a_robot_that_sees_into_both_bins_from_where_it_stands_still_passes(self):
        """Not the author's plan (the wrist look inside), but on seed 500 the head camera does see into both bins."""
        def level(who, var):
            return [{"do": "inspect", "target": who}, {"save": var, "from": "visible_entities." + who + ".fill_level"},
                    {"do": "report", "target": who, "field": "fill_level", "value": "{" + var + "}",
                     "to": "resident_1"}]
        plan = ([{"skill": "approach", "target": "{can}"}, {"skill": "open", "target": "{can}"}] + level("{can}", "a")
                + [{"skill": "close", "target": "{can}"}, {"skill": "approach", "target": "{rbin}"}]
                + level("{rbin}", "b"))
        config, task, oracle = build(load_authored()[0][BINS], 500)
        env = make_env(config, task, 500, perception="realistic")
        run_plan(env, plan, oracle["bindings"], strict=True)
        self.assertTrue(env.evaluate()["success"], env.evaluate())

    def test_a_robot_that_shuts_the_gate_again_after_its_test_still_passes(self):
        """The gate goal judges how the gate is left (not the author's plan: the reference tests nothing)."""
        config, task, oracle = build(load_authored()[0][GATE], 9)
        plan = next(item["plan"] for item in oracle["wrong"] if "swinging open" in item["name"])
        home = [{"skill": "lock_up"}]                       # the only way out of this house is the garage door
        for after, passes in ((home, False), ([{"skill": "mechanisms.shut", "target": "{gate}"}] + home, True)):
            env = make_env(config, task, 9, perception="realistic")
            run_plan(env, plan + after, oracle["bindings"], strict=True)
            self.assertIs(env.evaluate()["success"], passes, env.evaluate()["failures"])

    def test_a_scene_that_cannot_be_built_is_reported_and_is_no_pass(self):
        spec = copy.deepcopy(self.spec)
        spec["setup"] = [{"op": "room", "var": "x", "type": "no_such_room", "pick": "first"}]
        report = verify.unearned(spec, (SOUNDS,))
        self.assertEqual(report["passes"], [])
        self.assertEqual([row["seed"] for row in report["not_built"]], [SOUNDS])

    def test_the_default_seeds_are_public_and_none_is_a_verification_seed(self):
        chosen = seeds_mod.extra_seeds()
        self.assertEqual(chosen, [3, 8, 13, 24, 55, 4, 5, 6, 7, 9])
        self.assertFalse(set(chosen) & set(verify.SEEDS))

    def test_the_tool_lists_each_pass_and_fails_only_then(self):
        run_check = tool()
        with tempfile.TemporaryDirectory() as tmp:
            path, out = Path(tmp) / "specs.json", Path(tmp) / "out.json"
            path.write_text(json.dumps({"specs": [self.spec, {"catalog_id": "T-x", "schema": 4}]}), encoding="utf-8")
            for seed, code in ((CLEARS, 1), (SOUNDS, 0)):
                with redirect_stdout(io.StringIO()) as said:
                    self.assertEqual(run_check.main(["extra", str(path), "--seeds", str(seed), "--workers", "1",
                                                     "--json", str(out)]), code)
                report = json.loads(out.read_text(encoding="utf-8"))
                self.assertEqual(report["seeds"], [seed])
                self.assertEqual([r["catalog_id"] for r in report["specs"]], [ALARM])      # legacy specs only
                self.assertEqual("PASSES {}  seed {}  idle".format(ALARM, seed) in said.getvalue(), bool(code))

    def test_the_tool_does_not_pass_when_it_checked_nothing(self):
        """A mistyped id, or one of a schema-4 spec, must not look like a clean spec."""
        run_check = tool()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "specs.json"
            path.write_text(json.dumps({"specs": [self.spec, {"catalog_id": "T-x", "schema": 4}]}), encoding="utf-8")
            for wanted in (["A-mistyped"], ["T-x"], [ALARM, "A-mistyped"]):
                with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()) as said:
                    self.assertEqual(run_check.main(["extra", str(path), "--ids"] + wanted
                                                    + ["--seeds", str(SOUNDS), "--workers", "1"]), 2)
                self.assertIn(wanted[-1], said.getvalue())

    def test_a_wrong_plan_that_could_not_run_is_reported_and_is_no_pass(self):
        spec = copy.deepcopy(self.spec)
        spec["variants"][0]["wrong"] = [{"name": "reads nothing", "plan": [{"save": "x", "from": "nothing.here"}]}]
        report = verify.unearned(spec, (SOUNDS,))
        self.assertEqual(report["passes"], [])
        self.assertEqual([(row["seed"], row["plan"]) for row in report["not_run"]], [(SOUNDS, "reads nothing")])

    def test_the_tool_refuses_a_hidden_seed(self):
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(tool().main(["extra", "--all", "--seeds", "900000001"]), 2)

    def test_the_weekly_workflow_checks_every_spec_on_seeds_that_change(self):
        text = (ROOT / ".github" / "workflows" / "extra-seeds.yml").read_text(encoding="utf-8")
        self.assertRegex(text, r"schedule:\n\s+- cron: ")
        shards = [int(n) for n in re.search(r"shard: \[([\d, ]+)\]", text).group(1).split(",")]
        command = re.search(r"python (tools/run_check\.py extra [^\n]*(?:\n {10,}[^\n]*)*)", text).group(1)
        self.assertIn("GITHUB_RUN_NUMBER", command)
        words = re.sub(r"\$\(seq [^\n]*?\)\)\)", "10 11", command)
        words = words.replace("${{ matrix.shard }}", "1").replace('"', "").split()[1:]
        args = tool().build_parser().parse_args(words)
        self.assertEqual((args.cmd, args.all, args.seeds), ("extra", True, [10, 11]))
        self.assertEqual((args.shard, shards), ((1, len(shards)), list(range(1, len(shards) + 1))))


if __name__ == "__main__":
    unittest.main()
