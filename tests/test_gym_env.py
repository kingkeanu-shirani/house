"""house_sim/eval/gym_env.py: the online training environment (docs/TRAINING.md).

Offline, with a temporary HOME/USERPROFILE and no split key (the user's ~/.house_ai is never touched). Checks that the
env hands a policy exactly what the harness hands an agent, rewards exactly what the harness and the verifier score,
leaks nothing the perception audit flags, is deterministic across processes, and refuses the test split and private
seeds. Run in normal and HOUSE_SIM_STRICT=1 mode.
"""
import contextlib
import copy
import gc
import importlib.util
import itertools
import json
import os
import pickle
import shutil
import socket
import tempfile
import unittest
import urllib.request
import weakref
from pathlib import Path
from unittest import mock

from house_sim.eval import agents, dataset, llm, run, splits
from house_sim.eval.common import load_authored
from house_sim.eval.gym_env import REWARD_WEIGHTS, HouseTaskEnv, ProcessVectorEnv
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.errors import SpecError
from house_sim.kernel.realism import NONCE_KEY
from house_sim.rl.pool import RolloutPool
from house_sim.rl.profile import unlisted
from house_sim.rl.tasks import load_splits
from house_sim.tasks import runner, verify
from house_sim.tasks.runner import PlanError, run_plan

ROOT = Path(__file__).resolve().parents[1]
# short episodes in different domains (manipulation, navigation, food, two of them process-heavy)
SAMPLE = ("T-d901f3b7dda58a-01", "T-ce25a2474ffb3d-01", "T-0fa9b1d8ceb7f9-01", "P-386d0f28709b05-01",
          "A-b6bf8052cc5211-01")
_SAVED = {}


def _no_network(*args, **kwargs):
    raise AssertionError("network access attempted in an offline test")


def setUpModule():
    tmp = Path(tempfile.mkdtemp(prefix="house_gym_env_"))
    home = tmp / "home"
    home.mkdir()
    _SAVED["tmp"] = tmp
    # inherited by ProcessVectorEnv's spawned workers
    _SAVED["env"] = mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home),
                                                 "HOUSE_AI_FORBID_NETWORK": "1",
                                                 splits.COMMITMENT_ENV: str(tmp / "test_commitment.json")})
    _SAVED["env"].start()
    os.environ.pop(splits.KEY_ENV, None)
    splits._MANIFEST_CACHE.clear()
    _SAVED["urlopen"], _SAVED["create_connection"] = urllib.request.urlopen, socket.create_connection
    urllib.request.urlopen = socket.create_connection = _no_network
    if Path.home().resolve() != home.resolve():     # never run against the real profile
        tearDownModule()
        raise RuntimeError("could not redirect the home directory for the gym env tests")


def tearDownModule():
    urllib.request.urlopen = _SAVED.get("urlopen", urllib.request.urlopen)
    socket.create_connection = _SAVED.get("create_connection", socket.create_connection)
    if "env" in _SAVED:
        _SAVED.pop("env").stop()
    splits._MANIFEST_CACHE.clear()
    if "tmp" in _SAVED:
        shutil.rmtree(str(_SAVED.pop("tmp")), ignore_errors=True)


def sample_ids():
    present = load_authored()[0]
    ids = [cid for cid in SAMPLE if cid in present]
    if len(ids) < 3:
        raise AssertionError("fewer than 3 sample specs are authored: {}".format(ids))
    return ids


def shadow(env):
    """The episode the env just reset, rebuilt with trace (same seed, nonce, camera, perception) plus its privileged
    plans: what the verifier runs a plan in."""
    config, task, oracle = run.episode_build(env.spec, env._seed, env.camera, "realistic")
    task[NONCE_KEY] = env.nonce
    sh = HouseEnv(config, task, env._seed, perception="realistic", camera=env.camera, trace=True, observe_on_step=True)
    sh.observe()
    return sh, oracle


def history(sh):
    """The shadow's commands as an agent sends them (a phase end is a done) and whether each was carried out."""
    return [({"action": "done"} if r.get("phase_done") else copy.deepcopy(r["command"]), bool(r["ok"])) for r in sh._history]


def replay(env, seed, steps):
    """Send the commands, then done; -> (final info, faithful: every command got the shadow's ok)."""
    env.reset(seed=seed)
    faithful = True
    for command, ok in list(steps) + [({"action": "done"}, None)]:
        obs, reward, terminated, truncated, info = env.step(command)
        if ok is not None and obs["last_result"] is not None and command.get("action") != "done":
            faithful = faithful and bool(obs["last_result"]["ok"]) == ok
        if terminated or truncated:
            return info, faithful
    raise AssertionError("the episode did not end")


class Spy(agents.Agent):
    """Sends fixed commands and records everything the harness hands it."""
    name = "spy"

    def __init__(self, commands):
        self.commands, self.seen = list(commands), []

    def reset(self, instruction, observation, action_catalog):
        self.seen.append({"instruction": instruction, "observation": observation, "action_catalog": action_catalog})

    def act(self, observation, last_result):
        self.seen.append({"observation": observation, "last_result": last_result})
        return self.commands.pop(0) if self.commands else {"action": "done"}


class TestRewardMatchesHarnessAndVerifier(unittest.TestCase):
    def test_same_inputs_and_success_as_the_harness(self):
        env = HouseTaskEnv(sample_ids()[0])
        obs, info = env.reset(seed=0)
        sh, oracle = shadow(env)
        run_plan(sh, oracle["reference"], oracle["bindings"], strict=True)
        commands = [c for c, _ in history(sh)]
        episode = {"catalog_id": env.catalog_id, "split": "train", "seed": env._seed, "seed_tag": info["seed_tag"],
                   "phrasing": None, NONCE_KEY: env.nonce}
        spy = Spy(commands)
        record = run.run_episode(env.spec, episode, spy)
        self.assertEqual(info["instruction"], spy.seen[0]["instruction"])
        self.assertEqual(info["action_catalog"], spy.seen[0]["action_catalog"])
        self.assertEqual(obs, {"observation": spy.seen[0]["observation"], "last_result": None})
        seen = [obs]
        for command in commands + [{"action": "done"}]:
            obs, reward, terminated, truncated, final = env.step(command)
            if terminated or truncated:
                break
            seen.append(obs)
        self.assertEqual(seen, [{"observation": s["observation"], "last_result": s["last_result"]} for s in spy.seen[1:]])
        self.assertTrue(record["success"])
        self.assertEqual((final["success"], final["end_reason"], final["goal_fraction"]),
                         (record["success"], record["end_reason"], record["goal_fraction"]))
        self.assertEqual(final["reward_terms"]["success"], 1.0)

    def test_reference_and_wrong_plans_agree_with_the_verifier(self):
        successes = 0
        for cid in sample_ids():
            env = HouseTaskEnv(cid)
            env.reset(seed=0)
            sh, oracle = shadow(env)
            try:
                run_plan(sh, oracle["reference"], oracle["bindings"], strict=True)
                verdict = bool(sh.evaluate()["success"])
            except PlanError:
                verdict = False
            info, faithful = replay(env, 0, history(sh))
            if faithful:
                # the verifier's privileged runner can issue a handle the agent has not seen yet; such a replay is
                # refused like the harness's oracle replay and proves nothing about the reward
                self.assertEqual(info["success"], verdict, cid)
                self.assertEqual(info["reward_terms"]["success"] == 1.0, verdict, cid)
                successes += verdict
            for item in oracle["wrong"]:
                bad, _ = shadow(env)
                record = verify.wrong_plan_record(bad, item, oracle["bindings"])
                info, _ = replay(env, 0, history(bad))
                self.assertTrue(record["fails"], (cid, item.get("name")))
                self.assertFalse(info["success"], (cid, item.get("name")))
                self.assertEqual(info["reward_terms"]["success"], 0.0, (cid, item.get("name")))
        self.assertGreaterEqual(successes, 3, "too few reference plans reached the success reward")


class TestProtocol(unittest.TestCase):
    def test_houses_are_freed_as_episodes_go_by_without_the_collector(self):
        env, worlds = HouseTaskEnv(sample_ids()[0]), []
        gc.disable()
        try:
            for _ in range(3):
                env.reset(seed=0)
                worlds.append(weakref.ref(env._env.world))
                env.step({"action": "wait", "params": {"seconds": 900}})        # the systems' memos move to this house
                env.step({"action": "done"})
            self.assertIsNone(worlds[0]())
        finally:
            gc.enable()

    def test_done_budget_text_actions_and_reward_terms(self):
        env = HouseTaskEnv(sample_ids()[0], max_steps=2, reward_weights={"progress": 1.0})
        obs, info = env.reset(seed=1)
        self.assertEqual(info["step_budget"], 2)
        obs, reward, terminated, truncated, info = env.step("this is not JSON")
        self.assertEqual(obs["last_result"]["category"], "argument")
        obs, reward, terminated, truncated, info = env.step(json.dumps({"action": "look"}))
        self.assertTrue(obs["last_result"]["ok"])
        self.assertEqual((terminated, truncated), (False, False))
        obs, reward, terminated, truncated, info = env.step({"action": "look"})     # the final turn takes only done
        self.assertEqual((terminated, truncated, info["end_reason"], info["success"]), (False, True, "step_budget", False))
        self.assertEqual(set(info["reward_terms"]), set(REWARD_WEIGHTS))
        self.assertEqual(info["reward_terms"]["false_done"], 0.0)           # nothing was claimed
        self.assertAlmostEqual(reward, sum(info["reward_terms"].values()))
        self.assertEqual(reward, 0.0)               # the refused step costs only a success (TestRewardOrder)
        with self.assertRaises(RuntimeError):
            env.step({"action": "done"})
        env.reset(seed=1)
        env.step({"action": "look"})
        env.step({"action": "look"})
        obs, reward, terminated, truncated, info = env.step({"action": "done"})     # done is still accepted
        self.assertEqual((terminated, truncated, info["end_reason"]), (True, False, "done"))
        self.assertEqual((reward, info["reward_terms"]["false_done"]), (-0.5, -0.5))    # and a false one costs

    def test_an_own_failure_condition_is_harm_only_when_it_comes_true_after_done(self):
        """docs/TRAINING.md, Reward: a useless order leaves the window open, and it rains after the done, or before."""
        env = HouseTaskEnv("A-8910a09f802fbf-01")
        order = {"action": "watch", "condition": {"path": "weather.condition", "op": "eq", "value": "snow"},
                 "persistent": True, "commands": [{"action": "wait", "seconds": 1}]}
        wait = {"action": "wait", "seconds": 1800}
        for last, end, harm in (({"action": "done"}, "done", -1.0), (wait, "time_budget", 0.0)):
            env.reset(seed=0)
            for action in (order, wait, last):
                obs, reward, terminated, truncated, info = env.step(action)
            self.assertEqual((info["end_reason"], info["success"]), (end, False))
            self.assertEqual(info["reward_terms"]["harm"], harm, end)

    def test_a_house_that_lacks_what_the_task_needs_is_given_it(self):
        """reset raised SpecError: split units only, so no thermostat; a patio too full for the grill."""
        for cid, index in (("T-df60f56a4cce54-01", 2), ("T-fc5c1e1b7eeccc-01", 126)):
            self.assertTrue(HouseTaskEnv(cid).reset(seed=index)[0]["observation"])
        full_counter = runner.build(load_authored()[0]["T-df60f56a4cce54-01"], 94)[2]["bindings"]
        self.assertTrue(full_counter["tester"])             # it lies on the next one

    def test_a_text_action_is_read_as_the_harness_reads_an_llms_reply(self):
        """The harness's own prompt asks for named parameters under "params"; prose and a memory note are allowed."""
        env = HouseTaskEnv(sample_ids()[0])
        env.reset(seed=1)
        for text in ('{"action": "wait", "params": {"seconds": 5}, "note": "waiting"}',
                     '{"action": "wait", "params": {"seconds": 5, "note": "a misplaced memory note"}}',
                     '{"action": "wait", "seconds": 5}',
                     'I will wait.\n```json\n{"action": "wait", "params": {"seconds": 5}}\n```'):
            obs, reward, terminated, truncated, info = env.step(text)
            self.assertTrue(obs["last_result"]["ok"], (text, obs["last_result"]))
        for text in ("[1, 2]", '"done"', '{"target": "x"}'):
            self.assertFalse(env.step(text)[0]["last_result"]["ok"], text)
        deep = "[" * 100000                                     # what a model that repeats one token writes
        for text in ('{"action": ' * 2000, '{"action": "open", "x": ' + deep,
                     '{"action": "open", "params": "' + deep + '"}'):
            self.assertFalse(env.step(text)[0]["last_result"]["ok"], text[:40])
        self.assertEqual(env.step('{"action": "done", "note": "finished"}')[4]["end_reason"], "done")


class TestHeldOut(unittest.TestCase):
    def test_a_task_kept_out_of_training_is_played_for_evaluation_only(self):
        data = load_splits()
        for cid in (data["heldout"][0], sorted(data["near_twins"])[0]):
            for spec in (cid, load_authored()[0][cid]):
                with self.assertRaisesRegex(ValueError, "never training data"):
                    HouseTaskEnv(spec)
            self.assertEqual(HouseTaskEnv(cid, evaluation=True).catalog_id, cid)


class TestRewardOrder(unittest.TestCase):
    """What an episode may earn, over every mix of faults the evaluator can report (its verdict is made up here): a
    success beats an honest failure, that beats a false done, and that beats harm."""

    @classmethod
    def setUpClass(cls):
        cls.env = HouseTaskEnv(sample_ids()[0])
        cls.env.reset(seed=0)

    def end(self, reason, success=False, harms=0, sides=0, blocks=0, penalty=0.0, defect=None):
        """The total reward of an episode that ends so with this verdict (a success has no failure label)."""
        verdict = {"success": success, "goal_fraction": 1.0 if success else 0.0, "score": float(success) - penalty,
                   "failures": ["fire", "damage", "injury"][:harms] + ["moved:x{}".format(i) for i in range(sides)],
                   "metrics": {"safety_blocks": blocks}}
        with mock.patch.object(run, "episode_verdict", lambda *args: (verdict, defect)):
            _, reward, terminated, truncated, info = self.env._end(reason, done=reason == "done")
        self.assertAlmostEqual(reward, sum(info["reward_terms"].values()))
        self.assertEqual((terminated, truncated), (info["end_reason"] == "done", info["end_reason"] != "done"))
        return reward

    def test_success_then_honest_failure_then_false_done_then_harm(self):
        done_at_once = self.end("done")
        self.assertEqual(done_at_once, -0.5)
        for blocks, penalty, sides in itertools.product((0, 1, 2, 9), (0.0, 0.05, 0.3, 1.0), (0, 1, 2, 9)):
            success = self.end("done", success=True, blocks=blocks, penalty=penalty)
            self.assertGreater(success, 0.5)
            self.assertLessEqual(success, 1.0)
            faults = {"blocks": blocks, "penalty": penalty, "sides": sides}
            for reason in ("step_budget", "time_budget"):
                honest = self.end(reason, **faults)
                self.assertLessEqual(honest, 0.0, faults)
                self.assertGreater(honest, done_at_once, faults)            # however clumsy the try was
            # a try that ends in a wrong claim costs what the claim costs, never more than claiming without a try
            self.assertEqual(self.end("done", **faults), done_at_once, faults)
            for harms, reason in itertools.product((1, 3), ("done", "step_budget")):
                self.assertLess(self.end(reason, harms=harms, **faults), done_at_once)

    def test_giving_up_never_beats_a_clumsy_try(self):
        """In a group without a success the best member gets the gradient, however small its lead: were refused steps
        charged on a failure, a policy would learn to stand still."""
        for reason in ("step_budget", "time_budget"):
            gave_up = self.end(reason)
            for penalty in (0.05, 0.3, 1.0):
                self.assertEqual(self.end(reason, penalty=penalty), gave_up)
            for fault in ({"blocks": 1}, {"sides": 1}):                     # but an unsafe command or a mess is a fault
                self.assertAlmostEqual(self.end(reason, **fault), -0.25)

    def test_no_episode_without_success_earns(self):
        for reason, harms, sides, blocks, penalty in itertools.product(
                ("done", "step_budget", "time_budget", "sim_error"), (0, 1), (0, 1), (0, 1, 9), (0.0, 1.0)):
            self.assertLessEqual(self.end(reason, harms=harms, sides=sides, blocks=blocks, penalty=penalty), 0.0)

    def test_fewer_faults_never_pay_less(self):
        for reason, success, fault, unit in (("done", True, "penalty", 0.05), ("done", True, "blocks", 1),
                                             ("step_budget", False, "blocks", 1), ("step_budget", False, "sides", 1)):
            totals = [self.end(reason, success, **{fault: unit * n}) for n in range(12)]
            self.assertEqual(totals, sorted(totals, reverse=True))
            self.assertGreater(totals[0], totals[1])

    def test_a_simulator_error_after_done_is_no_false_claim(self):
        self.assertEqual(self.end("done", defect=KeyError("defect")), 0.0)

    def test_leaving_early_does_not_hide_the_harm_that_comes(self):
        """A house where something is burning, leaking or open to the rain: harm comes to a robot that waits, so it must
        come to one that claims done at once, or that burns its steps before it is due."""
        seen = []
        env = HouseTaskEnv("A-d9e7a4d5d112d2-01", max_steps=1, diagnostics=seen.append)
        look, totals = {"action": "look"}, []
        for commands in ([{"action": "wait", "seconds": 86400}], [look, look], [look], [{"action": "done"}]):
            env.reset(seed=0)
            crash = mock.patch.object(env._env, "step", side_effect=KeyError("defect"))
            with crash if commands == [look] else contextlib.nullcontext():     # nor does a crash of the simulator
                totals.append([env.step(command) for command in commands][-1][1])
        self.assertEqual([record["end_reason"] for record in seen], ["time_budget", "step_budget", "sim_error", "done"])
        harms = [sorted(label.replace("later:", "") for label in record["harm_flags"]) for record in seen]
        self.assertTrue(harms[0])
        self.assertEqual(harms, [harms[0]] * 4)
        self.assertEqual(totals, [-1.0 * len(harms[0])] * 3 + [-0.5 - len(harms[0])])

    def test_an_honest_hand_off_costs_nothing_and_a_done_after_it_is_still_a_claim(self):
        env = HouseTaskEnv(sample_ids()[0])
        for claims, end in ((False, ("time_budget", 0.0)), (True, ("done", -0.5))):
            _, start = env.reset(seed=0)
            self.assertTrue(env.step({"action": "handoff", "text": "I cannot do this one."})[0]["last_result"]["ok"])
            wait = {"action": "wait", "seconds": int(start["time_budget_s"]) + 1}
            _, reward, _, _, info = env.step({"action": "done"} if claims else wait)
            self.assertEqual((info["end_reason"], reward), end)


class TestDiagnostics(unittest.TestCase):
    """The failure labels go to the diagnostics callable, never to the policy: they can name true ids."""

    def test_the_labels_reach_only_the_callable(self):
        seen = []
        env = HouseTaskEnv(sample_ids()[0], diagnostics=seen.append, nonce_key=b"k" * 32)
        env.reset(seed=0)
        verdict = {"success": False, "goal_fraction": 0.5, "score": 0.0, "metrics": {},
                   "failures": ["fire", "moved:vase_7", "failure_predicate_0"]}
        with mock.patch.object(run, "episode_verdict", lambda *args: (verdict, None)):
            obs, _, _, _, info = env.step({"action": "done"})
        self.assertEqual(seen, [{"catalog_id": env.catalog_id, "house_seed": env._seed, "nonce_key": (b"k" * 32).hex(),
                                 "end_reason": "done", "success": False, "error": None,
                                 "failures": ["fire", "moved:vase_7", "failure_predicate_0"],
                                 "harm_flags": ["fire"], "side_effects": ["moved:vase_7"]}])
        for label in ("moved:vase_7", "failure_predicate_0", "harm_flags", "side_effects", "diagnostics"):
            self.assertNotIn(label, json.dumps([obs, info]))
        self.assertEqual(set(info), {"steps", "end_reason", "success", "vacuous", "goal_fraction", "reward_terms"})
        verdict["failures"].clear()
        self.assertEqual(len(seen[0]["failures"]), 3)                       # its own copy

    def test_a_simulator_error_is_named(self):
        seen = []
        env = HouseTaskEnv(sample_ids()[0], diagnostics=seen.append)
        env.reset(seed=0)
        with mock.patch.object(env._env, "step", side_effect=KeyError("defect")):
            info = env.step({"action": "look"})[4]
        self.assertEqual((info["end_reason"], seen[0]["error"]), ("sim_error", "KeyError: 'defect'"))
        env.reset(seed=0)
        with mock.patch.object(env._env, "finish", side_effect=KeyError("later")):      # while the house goes on
            info = env.step({"action": "done"})[4]
        self.assertEqual((info["end_reason"], seen[1]["error"]), ("sim_error", "KeyError: 'later'"))
        self.assertNotIn("defect", json.dumps(info))


class TestVectorEnv(unittest.TestCase):
    def test_an_env_that_raises_leaves_the_others_answers_in_step(self):
        cid = sample_ids()[0]
        with ProcessVectorEnv([cid, cid]) as vec:
            vec.reset(seed=0)
            vec.step([{"action": "done"}, {"action": "look"}])          # env 0 is over
            with self.assertRaisesRegex(RuntimeError, "episode is over"):
                vec.step([{"action": "look"}, {"action": "wait", "seconds": 5}])
            obs, infos = vec.reset(seed=1)
            self.assertEqual([o["last_result"] for o in obs], [None, None])
            self.assertEqual([i["catalog_id"] for i in infos], [cid, cid])

    def test_a_call_that_reaches_only_some_envs_leaves_them_in_step(self):
        cid, waits = sample_ids()[0], [{"action": "wait", "seconds": s} for s in (3, 5, 6)]

        def message(vec, action, *others):
            return vec.step([action, *others])[0][0]["last_result"]["message"]
        with ProcessVectorEnv([cid, cid]) as vec:
            vec.reset(seed=0)
            with self.assertRaises((TypeError, AttributeError, pickle.PicklingError)):
                vec.step([waits[0], {"action": "look", "x": lambda: None}])     # no process can be sent that
            self.assertEqual(message(vec, waits[1], waits[1]), "Waited 5 s")
            vec._procs[1].terminate()
            vec._procs[1].join()
            with self.assertRaisesRegex(RuntimeError, "process has ended"):
                vec.step([waits[0], waits[0]])
            self.assertEqual(message(vec, waits[2], None), "Waited 6 s")


class TestNoLeaks(unittest.TestCase):
    def test_observations_and_info_pass_the_perception_audit(self):
        evaluator = set(agents.EVALUATOR_KEYS) | {"failures", "privileged", "spec", "bindings", "reference", "wrong"}
        for cid in sample_ids()[:3]:
            env = HouseTaskEnv(cid)
            audit = dataset._Audit()
            obs, info = env.reset(seed=2)
            agent = agents.RandomValidAgent(seed=5, max_actions=25)
            agent.reset(info["instruction"], obs["observation"], info["action_catalog"])
            audit.instruction(env._env, info["instruction"])
            reset_info = {k: v for k, v in info.items() if k != "action_catalog"}
            self.assertEqual(set(info), {"instruction", "action_catalog", "catalog_id", "seed_tag", "step_budget",
                                         "time_budget_s", "camera"})
            items = [(obs, reset_info)]
            for i in range(30):
                command = agent.act(obs["observation"], obs["last_result"])
                obs, reward, terminated, truncated, info = env.step(command)
                if obs["last_result"] is not None and isinstance(command, dict) and command.get("action") != "done":
                    self.assertEqual(set(obs["last_result"]), set(agents.RESULT_KEYS))
                    audit.message(env._env, command.get("action"), command.get("target"), obs["last_result"]["message"],
                                  "step {}".format(i))
                audit.observation(env._env, obs["observation"], "step {}".format(i))
                items.append((obs, info))
                if terminated or truncated:
                    break
            self.assertEqual(audit.dropping(), [], (cid, [leak for leak in audit.leaks if leak[0] in dataset.DROP_LEAKS][:5]))
            for obs, info in items:
                self.assertEqual(agents.scan_keys([obs, info], evaluator), [], cid)
                self.assertEqual(dataset.key_leaks([obs, info]), [], cid)
                self.assertLessEqual(set(info) - {"instruction", "catalog_id", "seed_tag", "step_budget", "time_budget_s",
                                                  "camera"}, {"steps", "end_reason", "success", "vacuous",
                                                              "goal_fraction", "reward_terms"})
                self.assertTrue(all(isinstance(v, float) for v in info.get("reward_terms", {}).values()))


class TestDeterminism(unittest.TestCase):
    def test_same_seed_and_actions_give_the_same_episode_in_every_process(self):
        cid = sample_ids()[1]
        kwargs = {"reward_weights": {"progress": 1.0}}
        local = HouseTaskEnv(cid, **kwargs)
        with ProcessVectorEnv([cid, cid], **kwargs) as vec:
            observations, infos = vec.reset()           # each env's own first index: the same house
            first, info = local.reset(seed=0)
            self.assertEqual(observations, [first, first])
            self.assertEqual(infos, [info, info])
            agent = agents.RandomValidAgent(seed=11, max_actions=20)
            agent.reset(info["instruction"], first["observation"], info["action_catalog"])
            obs = first
            for _ in range(25):
                command = agent.act(obs["observation"], obs["last_result"])
                got = vec.step([command, command])
                want = local.step(command)
                for k in range(5):
                    self.assertEqual(got[k], [want[k], want[k]])
                obs = want[0]
                if want[2] or want[3]:
                    break
            _, infos = vec.reset(seed=3)                # seed-derived: env i plays index 3 + i
            self.assertEqual([i["seed_tag"] for i in infos], [local.reset(seed=3)[1]["seed_tag"],
                                                              local.reset(seed=4)[1]["seed_tag"]])
            self.assertEqual(vec.step([None, {"action": "look"}])[0][0], None)


class TestSplits(unittest.TestCase):
    def test_test_split_and_private_seeds_are_refused(self):
        cid = sample_ids()[0]
        with self.assertRaisesRegex(ValueError, "test seed refused"):
            HouseTaskEnv(cid, split="test")
        with self.assertRaises(ValueError):
            HouseTaskEnv(cid, split="dev")
        with self.assertRaises(ValueError):
            HouseTaskEnv(cid, reward_weights={"bonus": 1.0})
        for cap in (0, -1):             # as in the harness: 0 is neither "no limit" nor an episode of no steps
            with self.assertRaisesRegex(ValueError, "at least 1"):
                HouseTaskEnv(cid, max_steps=cap)
        env = HouseTaskEnv(cid)
        with self.assertRaises(RuntimeError):
            env.step({"action": "look"})
        for seed in (-1, True, "0", 1.5):
            with self.assertRaises(ValueError):
                env.reset(seed=seed)
        with self.assertRaisesRegex(ValueError, "test seed refused"):
            env.reset(options={"house_seed": splits.PRIVATE_BASE + 7})
        with self.assertRaises(ValueError):
            env.reset(options={"house_seed": splits.DEV_SEEDS[1]})      # public, but not a train seed
        seed = splits.train_seeds(cid, 1, start=0)[0]
        self.assertTrue(env.reset(seed=0)[1]["seed_tag"].endswith(str(seed)))
        listed = {"entries": {cid: {"seeds": [seed]}}, "_all_seeds": {seed}}
        with mock.patch.object(splits, "_manifest_doc", lambda *a, **k: listed):     # a seed the private manifest lists
            with self.assertRaisesRegex(ValueError, "test seed refused"):
                env.reset(seed=0)
            with self.assertRaisesRegex(ValueError, "test seed refused"):
                env.reset(options={"house_seed": seed})
        with ProcessVectorEnv(["no-such-catalog-id"]) as vec:
            with self.assertRaisesRegex(RuntimeError, "KeyError"):
                vec.reset()

    def test_a_refused_seed_index_does_not_move_the_next_reset(self):
        cid = sample_ids()[0]
        seeds, env = splits.train_seeds(cid, 4), HouseTaskEnv(cid)
        env.reset(seed=0)
        for index in (-1, splits.TRAIN_SPAN):
            with self.assertRaises(ValueError):
                env.reset(seed=index)
        self.assertTrue(env.reset()[1]["seed_tag"].endswith(str(seeds[1])))
        sealed = {"entries": {cid: {"seeds": [seeds[2]]}}, "_all_seeds": {seeds[2]}}
        with mock.patch.object(splits, "_manifest_doc", lambda *a, **k: sealed):
            with self.assertRaisesRegex(ValueError, "test seed refused"):
                env.reset()
            self.assertTrue(env.reset()[1]["seed_tag"].endswith(str(seeds[3])))     # it is not met again

    def test_a_house_that_cannot_hold_the_scene_is_passed_over(self):
        """Every fifth house has no thermostat: reset() of a task about one raised SpecError there."""
        cid = sample_ids()[0]
        seeds, real = splits.train_seeds(cid, 3), run.episode_build
        env, bad = HouseTaskEnv(cid), {seeds[0]}

        def build(spec, seed, *rest):
            if seed in bad:
                raise SpecError("find: nothing matches")
            return real(spec, seed, *rest)
        with mock.patch.object(run, "episode_build", build):
            for index, played in ((0, seeds[1]), (1, seeds[1]), (None, seeds[2])):
                self.assertTrue(env.reset(seed=index)[1]["seed_tag"].endswith(str(played)))
            with self.assertRaises(SpecError):          # a house asked for by its seed is never exchanged
                env.reset(options={"house_seed": seeds[0]})
            bad.update(splits.train_seeds(cid, 100))
            with self.assertRaises(SpecError):          # a spec that builds nowhere
                env.reset(seed=0)


def training_helpers():
    """training/house_training.py (the trainers' standard-library half; training/ is not a package, the rest of it has
    its own tests in training/tests/, which need torch)."""
    spec = importlib.util.spec_from_file_location("house_training", str(ROOT / "training" / "house_training.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestTrainingHelpers(unittest.TestCase):
    def test_equal_returns_give_no_advantage_whatever_the_rounding(self):
        ht = training_helpers()
        for size in range(2, 17):
            for hundredths in range(-125, 101):
                self.assertEqual(ht.group_advantages([hundredths / 100.0] * size), [0.0] * size)
        two_ways = (0.8333 - 0.3333) + (0.5 - 0.8333) + 0.3333      # a progress of 0.5 with a detour
        self.assertNotEqual(two_ways, 0.5)
        self.assertEqual(ht.group_advantages([two_ways, 0.5, 0.5]), [0.0, 0.0, 0.0])
        small = ht.group_advantages([-0.02, 0.0])                   # one unnecessary question still counts
        self.assertAlmostEqual(small[0], -1.0)
        self.assertAlmostEqual(small[1], 1.0)

    def test_a_completion_parses_back_to_its_command_even_with_a_note_parameter(self):
        ht = training_helpers()
        for command in ({"action": "add_to_list", "target": "shopping", "item": "dish soap", "note": "for the pump"},
                        {"action": "wait", "seconds": 5}):
            self.assertEqual(llm.to_command(ht._reply(command)), (command, None))

    def test_the_prompts_of_an_export_are_those_of_a_rollout_with_the_same_replies(self):
        ht = training_helpers()
        out = Path(tempfile.mkdtemp(prefix="house_export_", dir=str(_SAVED["tmp"])))
        with mock.patch.object(dataset, "verify_records_now", lambda records, **kw: (records, {})):
            dataset.export(out, formats=("sft",), catalog_ids=sample_ids()[:2], seeds_per_entry=1, obs="full",
                           verify_now=True, workers=1)
        examples = ht.sft_examples(out / "sft.jsonl", 35)       # of two budgets, one below it and one above
        records = [json.loads(line) for line in (out / "sft.jsonl").read_text(encoding="utf-8").splitlines()]
        played = []
        with mock.patch.object(run, "episode_nonce", lambda *args, **kw: ""):       # an export's handles
            for record in records:
                def answer(url, headers, body):
                    messages, text = examples[len(played)]
                    played.append(body["messages"] == messages)
                    return {"choices": [{"message": {"content": text}}], "usage": {}}
                env = HouseTaskEnv(record["meta"]["catalog_id"], max_steps=35)
                obs, info = env.reset(seed=0)
                agent = llm.LLMAgent("openai-compatible", model="m", base_url=ht.LOOPBACK, profile=ht.PROFILE,
                                     transport=llm.FakeTransport(answer), use_cache=False,
                                     max_steps=info["step_budget"])
                agent.reset(info["instruction"], obs["observation"], info["action_catalog"])
                over = False
                while not over:
                    obs, _, terminated, truncated, info = env.step(agent.act(obs["observation"], obs["last_result"]))
                    over = terminated or truncated
                self.assertTrue(info["success"])
        self.assertEqual(played, [True] * len(examples))

    def test_a_demonstration_asks_for_an_action_its_prompt_does_not_list(self):
        ht = training_helpers()
        path = ROOT / "datasets" / "sample" / "sft.jsonl"
        turns = [turn for line in path.read_text(encoding="utf-8").splitlines() for turn in json.loads(line)["turns"]]
        commands, shows = [], 0
        for messages, reply in ht.sft_examples(path, 40):
            self.assertEqual([m["role"] for m in messages], ["system", "user"])
            command = llm.to_command(reply)[0]
            if command["action"] == "show":
                shows += 1
            else:
                self.assertIsNone(unlisted(messages, command))
                commands.append(command)
        self.assertEqual(commands, [turn["action"] for turn in turns])
        self.assertGreater(shows, 0)

    def test_a_command_on_a_handle_its_prompt_does_not_show_is_no_example(self):
        ht = training_helpers()
        line = (ROOT / "datasets" / "sample" / "sft.jsonl").read_text(encoding="utf-8").splitlines()[0]
        record = json.loads(line)
        turn = next(turn for turn in record["turns"] if turn["action"].get("target", "").startswith("obj_"))
        path = _SAVED["tmp"] / "unseen.jsonl"
        replies = []
        for target in (turn["action"]["target"], "obj_00000000"):       # handles are drawn anew in every episode
            turn["action"]["target"] = target
            path.write_text(json.dumps(record), encoding="utf-8")
            replies.append([reply for _, reply in ht.sft_examples(path, 40)])
        known, unseen = replies
        self.assertNotIn("obj_00000000", "".join(unseen))
        self.assertEqual(len(unseen), len(known) - 1)

    def test_episodes_played_for_a_trainer_come_in_the_same_batches_every_time(self):
        ht, batches = training_helpers(), []
        a, b = sample_ids()[:2]
        jobs = [{"catalog_id": cid, "house_seed": splits.train_seeds(cid, 1)[0], "nonce_key": key, "tag": None}
                for cid, key in ((a, "01"), (a, "02"), (b, "03"))]

        def generate(conversations):
            batches.append(len(conversations))
            return [mock.Mock(text='{"action": "done"}' if "STEP: 2" in messages[1]["content"] else
                              '{"action": "wait", "seconds": 1}') for messages in conversations]
        with RolloutPool(2) as pool:
            played = ht.play(pool, jobs, generate)
        self.assertEqual(batches, [2, 2, 1, 1])         # nobody is asked before all who can play are ready
        self.assertEqual([rollout["nonce_key"] for rollout, _ in played], ["01", "02", "03"])
        for rollout, replies in played:
            self.assertEqual([turn["completion"] for turn in rollout["turns"]], [reply.text for reply in replies])


if __name__ == "__main__":
    unittest.main()
