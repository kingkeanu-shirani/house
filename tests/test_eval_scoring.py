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
from house_sim.eval import leaderboard as lb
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


def play(env, commands, refused=0):
    """The final step's (observation, reward, terminated, truncated, info) of `refused` refused steps, the commands, done."""
    env.reset(seed=0)
    for command in [{"action": "no_such_action"}] * refused + list(commands) + [{"action": "done"}]:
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


if __name__ == "__main__":
    unittest.main()
