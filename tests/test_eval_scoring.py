"""How the evaluation harness scores a schema-4 episode: the harm flags, the reward's process term, an episode whose end
rules raise, the failure taxonomy and the replay of a multi-phase episode (house_sim/eval/run.py, gym_env.py,
leaderboard.py; docs/EVAL_HARNESS.md). Small specs on public seeds; no disk cache, no network, no split key."""
import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from house_sim.eval import agents as A
from house_sim.eval import dataset, leaderboard as lb
from house_sim.eval import run as R
from house_sim.eval.gym_env import HouseTaskEnv
from house_sim.kernel.plugins import load_domains
from house_sim.tasks import perceive, verify
from house_sim.tasks.runner import run_plan

from tests.test_gym_env import history, shadow
from tests.test_phases import SPEC as PHASED
from tests.test_verify_hardening import book_spec

load_domains()
# labels about the goal, the process or the task's own conditions (kernel/evaluation.py, kernel/monitor.py)
TASK_LABELS = ("failure_predicate_0", "fail:damp_in_clean_basket", "never:stove_unattended", "always:door_shut",
               "response:notified", "response_open:notified", "phase_failed:p1", "phase_not_started:p2", "deadline:x",
               "order:a>b", "timing:rinse:late", "goal:shelved", "settle:shelved", "perceive:acted_unperceived",
               "strict:safety", "budget")


class Script(A.Agent):
    """Sends fixed commands, then done."""
    name = "script"

    def __init__(self, commands):
        self.commands = list(commands)

    def act(self, observation, last_result):
        return self.commands.pop(0) if self.commands else {"action": "done"}


class ScoringCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="eval_scoring_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        env = mock.patch.dict(os.environ, {"HOUSE_SIM_RUN_CACHE": "0"})
        env.start()
        self.addCleanup(env.stop)

    def run_episode(self, spec, agent, caps=None, perception="realistic"):
        """-> (record, log) of one public episode on seed 0."""
        episode = {"catalog_id": spec["catalog_id"], "split": "dev", "seed": 0}
        record = R.run_episode(copy.deepcopy(spec), episode, agent, caps=caps, perception=perception, out_dir=self.tmp,
                               save_replay=False)
        return record, json.loads((self.tmp / record["log"]).read_text(encoding="utf-8"))

    def verify_one(self, spec, record, log, caps=None):
        ctx = {"run_id": None, "agent": record["agent"], "privileged": record["privileged"], "require_done": True,
               "caps": dict(R.DEFAULT_CAPS, **(caps or {}))}
        return lb._verify_one({"run_dir": self.tmp, "record": record, "spec": copy.deepcopy(spec), "seed": 0,
                               "perception": record["perception"], "ctx": ctx})


def play(env, commands, refused=0, last="done"):
    """What the final step returns after `refused` refused steps, the commands and the last one."""
    env.reset(seed=0)
    for command in [{"action": "no_such_action"}] * refused + list(commands) + [{"action": last}]:
        out = env.step(command)
        if out[2] or out[3]:
            return out
    raise AssertionError("the episode did not end")


def plan_commands(env, plan=None):
    """The commands of the reference (or of plan) on the env's seed 0, as an agent sends them."""
    env.reset(seed=0)
    sh, oracle = shadow(env)
    run_plan(sh, plan or oracle["reference"], oracle["bindings"], strict=False)
    return [command for command, _ in history(sh)]


class HarmFlagTests(ScoringCase):
    def test_a_tasks_own_conditions_are_no_harm_in_the_harness_and_the_leaderboard(self):
        for label in TASK_LABELS:
            self.assertEqual(R._classify([label])[0], [], label)
            self.assertEqual(lb.harm_labels([label]), [], label)
        for label in ("fire", "later:fire", "cleaning.toxic_gas_released"):
            self.assertEqual(R._classify([label])[0], [label])
            self.assertEqual(lb.harm_labels([label]), [label])

    def test_a_labelled_failure_predicate_costs_no_harm_reward(self):
        spec = book_spec(failure=[{"label": "on_the_table", "pred": {
            "path": "entities.{book}.location", "op": "eq", "value": "{table}"}}])
        env = HouseTaskEnv(spec)
        ended = {}
        real = R.episode_end

        def spy(*args, **kwargs):
            ended.update(real(*args, **kwargs))
            return ended
        with mock.patch.object(R, "episode_end", spy):
            info = play(env, plan_commands(env, spec["wrong"][0]["plan"]))[4]
        self.assertIn("fail:on_the_table", ended["failures"])
        self.assertFalse(info["success"])
        self.assertEqual(info["reward_terms"]["harm"], 0.0)


class PerceptionLabelTests(ScoringCase):
    """A run that reaches the goal without the evidence for it: the agent rule's perceive: labels fail it (15.3)."""

    def setUp(self):
        super().setUp()
        self.env = HouseTaskEnv(book_spec())
        self.commands = plan_commands(self.env)     # (runs the verifier's own references before any rule is patched)

    def test_the_process_penalty_survives_a_failed_perception_rule(self):
        out_of_steps = HouseTaskEnv(book_spec(), max_steps=6 + len(self.commands))
        with mock.patch.object(perceive, "agent_labels", lambda *a, **k: ["perceive:acted_unperceived"]):
            _, reward, _, _, info = play(out_of_steps, self.commands, refused=6, last="look")
            claimed = play(self.env, self.commands, refused=6)
        self.assertEqual(info["end_reason"], "step_budget")
        self.assertEqual(info["goal_fraction"], 1.0)
        self.assertFalse(info["success"])
        self.assertAlmostEqual(info["reward_terms"]["process"], -0.3)
        self.assertAlmostEqual(reward, -0.3)
        # declared done, it is a false claim: as doing nothing with the same refusals and claiming it, never better
        self.assertAlmostEqual(claimed[1], -0.5)
        self.assertAlmostEqual(play(self.env, [], refused=6)[1], -0.5)

    def test_the_logged_score_of_a_failed_perception_rule_is_a_failures(self):
        done = {"success": True, "score": 0.7, "failures": []}
        env = mock.Mock(realism=object(), finish=lambda: dict(done))
        with mock.patch.object(perceive, "agent_labels", lambda *a, **k: ["perceive:x"]):
            self.assertEqual(verify._finish(env, {}, verify.EVAL_GEOM),
                             {"success": False, "score": -0.3, "failures": ["perceive:x"]})
            done.update(success=False, score=-0.3, failures=["fire"])       # already failed: the penalty counts once
            self.assertEqual(verify._finish(env, {}, verify.EVAL_GEOM),
                             {"success": False, "score": -0.3, "failures": ["fire", "perceive:x"]})


def raising(*args, **kwargs):
    raise KeyError("defect")


class EndRuleErrorTests(ScoringCase):
    """The settle window, the look-ahead or the perception rule raises after a declared done: a simulator defect, never
    a success."""

    def test_the_training_env_pays_no_success(self):
        env = HouseTaskEnv(book_spec())
        commands = plan_commands(env)
        with mock.patch.object(perceive, "agent_labels", raising):
            _, reward, terminated, truncated, info = play(env, commands, refused=1)
        self.assertEqual((terminated, truncated, info["end_reason"]), (False, True, "sim_error"))
        self.assertFalse(info["success"])
        self.assertAlmostEqual(reward, -0.05)

    def test_the_harness_records_a_failure_that_replays(self):
        spec = book_spec()
        self.assertTrue(self.run_episode(spec, A.make_agent("oracle"))[0]["success"])
        with mock.patch.object(perceive, "agent_labels", raising):
            record, log = self.run_episode(spec, A.make_agent("oracle"))
            self.assertEqual((record["end_reason"], record["done_declared"]), ("sim_error", True))
            self.assertFalse(record["success"])
            self.assertFalse(log["evaluation"]["success"])
            self.assertEqual(self.verify_one(spec, record, log).get("ok"), True)
            self.assertFalse(R.replay_log(log, spec)["success"])
            path = self.tmp / record["log"]         # nor may a record and its log hide the error
            path.write_text(json.dumps(dict(log, end_reason="done")), encoding="utf-8")
            hidden = self.verify_one(spec, dict(record, end_reason="done"), log)
            self.assertEqual(hidden["reason"], "protocol violation")
            path.write_text(json.dumps(log), encoding="utf-8")
        # a claimed simulator error the replay does not reproduce is refused
        self.assertEqual(self.verify_one(spec, record, log)["reason"], "protocol violation")


class DatasetExportTests(ScoringCase):
    def test_the_exporter_judges_a_schema_4_episode_as_the_harness_does(self):
        """An unfounded claim fails the episode only through the agent rule: a negative to export, never a success."""
        blind = book_spec()["reference"] + [{"do": "speak", "text": "The refrigerator is closed."}]
        spec = book_spec(wrong=[{"name": "claims what it never saw", "plan": blind,
                                 "expect": ["perceive:claim_unperceived"], "mistake": [2]}])
        record = {"catalog_id": spec["catalog_id"], "spec": spec, "section": "Test", "kind": "task", "domain": "core",
                  "risk_level": 0, "fidelity": "S"}
        job = {"record": record, "seed": 0, "split": "train", "seed_tag": "train:0", "obs": "compact",
               "formats": ["sft", "critique"], "spec_hash": "0" * 64, "fingerprint": "1" * 64,
               "harness_fingerprint": "2" * 64, "perception_fingerprint": "3" * 64}
        out = dataset._run_job(job)
        self.assertEqual(out["skipped"], [])
        self.assertTrue(out["exported"])
        self.assertEqual([c["reasons"]["failures"] for c in out["records"]["critique"]],
                         [["perceive:claim_unperceived:1"]])
        blind_reference = dict(record, spec=dict(spec, reference=blind))
        out = dataset._run_job(dict(job, record=blind_reference))
        self.assertFalse(out["exported"], out["records"]["sft"])


class PhaseReplayTests(ScoringCase):
    def test_a_done_that_ends_a_phase_at_the_step_cap_replays(self):
        """The harness gives one more turn at the cap, in which done is accepted: in a multi-phase task it ends the
        phase and costs no step."""
        commands = [{"action": "announce", "text": "one"}, {"action": "done"}, {"action": "announce", "text": "two"}]
        for cap in (2, 1):          # 1: the cap is used up before the second phase, whose announce is never sent
            record, log = self.run_episode(PHASED, Script(commands), caps={"max_steps": cap}, perception="oracle")
            self.assertEqual((record["success"], record["steps"]), (cap == 2, cap))
            self.assertEqual(record["end_reason"], "done" if cap == 2 else "step_budget")
            self.assertEqual(self.verify_one(PHASED, record, log, caps={"max_steps": cap}).get("ok"), True)


if __name__ == "__main__":
    unittest.main()
