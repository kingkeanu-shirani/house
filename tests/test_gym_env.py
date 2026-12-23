"""house_sim/eval/gym_env.py: the online training environment (docs/TRAINING.md).

Offline, with a temporary HOME/USERPROFILE and no split key (the user's ~/.house_ai is never touched). Checks that the
env hands a policy exactly what the harness hands an agent, rewards exactly what the harness and the verifier score,
leaks nothing the perception audit flags, is deterministic across processes, and refuses the test split and private
seeds. Run in normal and HOUSE_SIM_STRICT=1 mode.
"""
import contextlib
import copy
import importlib.util
import itertools
import json
import os
import shutil
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from house_sim.eval import agents, dataset, llm, run, splits
from house_sim.eval.common import load_authored
from house_sim.eval.gym_env import REWARD_WEIGHTS, HouseTaskEnv, ProcessVectorEnv
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.realism import NONCE_KEY
from house_sim.tasks import verify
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
        self.assertEqual(set(info), {"steps", "end_reason", "success", "goal_fraction", "reward_terms"})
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
                                                  "camera"}, {"steps", "end_reason", "success", "goal_fraction",
                                                              "reward_terms"})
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


def training_helpers():
    """training/house_training.py (the example trainers' standard-library half; training/ is not a package)."""
    spec = importlib.util.spec_from_file_location("house_training", str(ROOT / "training" / "house_training.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestTrainingHelpers(unittest.TestCase):
    def test_training_prompts_are_the_evaluated_llm_agents_prompts(self):
        ht = training_helpers()
        replies = ['{"action": "look"}', 'not a command', '{"action": "look"}', '{"action": "done"}']
        agent = ht.policy_agent(lambda messages: replies[min(len(agent.calls), len(replies) - 1)], doc_chars=0)
        env = HouseTaskEnv(sample_ids()[0])
        total, info = ht.play(env, agent, seed=0)
        self.assertEqual((info["end_reason"], len(agent.calls)), ("done", 4))   # the unusable reply is retried once
        self.assertAlmostEqual(total, sum(info["reward_terms"].values()))
        # replay the episode and render each prompt from scratch: the same messages the agent sent
        obs, start = env.reset(seed=0)
        first = ht.render(ht.policy_agent(None, doc_chars=0), start["instruction"], start["action_catalog"], [],
                          obs["observation"])
        self.assertEqual(first, agent.calls[0]["messages"])
        obs = env.step({"action": "look"})[0]
        second = ht.render(ht.policy_agent(None, doc_chars=0), start["instruction"], start["action_catalog"],
                           [({"action": "look"}, obs["last_result"])], obs["observation"])
        self.assertEqual(second, agent.calls[1]["messages"])
        self.assertEqual(ht.group_advantages([1.0, 0.0, 0.0, 1.0]), [1.0, -1.0, -1.0, 1.0])
        self.assertEqual(ht.group_advantages([0.5, 0.5]), [0.0, 0.0])
        self.assertEqual(ht.parse_opts(["doc_chars=0", "model=x"]), {"doc_chars": 0, "model": "x"})

    def test_a_completion_parses_back_to_its_command_even_with_a_note_parameter(self):
        ht = training_helpers()
        for command in ({"action": "add_to_list", "target": "shopping", "item": "dish soap", "note": "for the pump"},
                        {"action": "wait", "seconds": 5}):
            self.assertEqual(llm.to_command(ht._reply(command)[0]["content"]), (command, None))

    def test_sft_and_dpo_examples_from_the_sample_export(self):
        ht = training_helpers()
        folder = ROOT / "datasets" / "sample"
        records = [json.loads(line) for line in (folder / "sft.jsonl").read_text(encoding="utf-8").splitlines() if line]
        turns = [turn for record in records for turn in record["turns"]]
        examples = ht.sft_examples(folder / "sft.jsonl")
        self.assertEqual(len(examples), len(turns))
        for example, turn in zip(examples, turns):
            self.assertEqual([m["role"] for m in example["prompt"]], ["system", "user"])
            self.assertTrue(example["prompt"][1]["content"].startswith("INSTRUCTION: "))
            self.assertEqual(llm.to_command(example["completion"][0]["content"])[0], turn["action"])
        pairs = [json.loads(line) for line in (folder / "pairs_step.jsonl").read_text(encoding="utf-8").splitlines() if line]
        examples = ht.dpo_examples(folder / "pairs_step.jsonl")
        self.assertEqual(len(examples), len(pairs))
        for example, pair in zip(examples, pairs):
            self.assertEqual(llm.to_command(example["chosen"][0]["content"])[0], pair["chosen"])
            self.assertEqual(llm.to_command(example["rejected"][0]["content"])[0], pair["rejected"])


if __name__ == "__main__":
    unittest.main()
