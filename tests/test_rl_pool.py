"""house_sim/rl/pool.py and rollouts.py: episodes in worker processes, their log and their replay (docs/TRAINING.md).

Offline, with a temporary home folder. The workers here are real spawned processes; a Sabotaged env breaks some of them
on purpose (a worker that dies, one that hangs, a reset that raises).
"""
import gzip
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path

from house_sim.eval import llm, splits
from house_sim.eval.agents import ScriptedOracle
from house_sim.eval.gym_env import REWARD_WEIGHTS, HouseTaskEnv
from house_sim.kernel.errors import SpecError
from house_sim.kernel.realism import NONCE_KEY
from house_sim.rl import rollouts
from house_sim.rl.monitor import Monitor
from house_sim.rl.pool import HIDDEN_HARMS, PoolEnv, RolloutPool
from house_sim.rl.tasks import TaskSampler, load_splits
from tests.test_gym_env import setUpModule, tearDownModule  # noqa: F401  (offline, a temporary home folder)

FETCH, CHECK = "T-d901f3b7dda58a-01", "T-ce25a2474ffb3d-01"
NONCES = ["{:032x}".format(n) for n in range(1, 9)]
SABOTAGE = "HOUSE_TEST_SABOTAGE"        # a folder the test and its workers share


def house(cid, index=0):
    return splits.train_seeds(cid, 1, start=index)[0]


def job(cid=FETCH, index=0, nonce=0, **more):
    return dict({"catalog_id": cid, "house_seed": house(cid, index), "nonce_key": NONCES[nonce], "tag": nonce}, **more)


def drive(pool, jobs, replies):
    """Plays the jobs; replies: the texts every episode sends in turn, then done -> the rollouts in the jobs' order."""
    ids, sent, out = [pool.submit(j) for j in jobs], {}, {}
    while len(pool):
        for prompt in pool.poll(1.0):
            k = sent[prompt["id"]] = sent.get(prompt["id"], -1) + 1
            pool.reply(prompt["id"], replies[k] if k < len(replies) else '{"action": "done"}')
        out.update((r["id"], r) for r in pool.finished())
    return [out[i] for i in ids]


def plain(rollout):
    """A rollout without the number its pool gave it."""
    return {k: v for k, v in rollout.items() if k != "id"}


def reference(cid, nonce):
    """The reference's commands for this house and nonce, as replies."""
    env = HouseTaskEnv(cid, nonce_key=bytes.fromhex(nonce))
    env.reset(seed=0)
    oracle = ScriptedOracle()
    oracle.prepare(env.spec, {"seed": env._seed, NONCE_KEY: env.nonce}, camera=env.camera)
    return [json.dumps(command) for command in oracle.commands]


class Sabotaged(PoolEnv):
    """Leaves a file built_* per real build, and does what the files in the SABOTAGE folder say: raise, die and hang
    (the next build does, once), wait (every build waits until it is gone), hang_step (the next step of `wait` hangs,
    once), die_step (every step of `wait` ends the process)."""

    def _fresh(self, house_seed):
        folder = Path(os.environ[SABOTAGE])
        os.close(tempfile.mkstemp(prefix="built_", dir=str(folder))[0])     # two workers may build at once
        for name in ("raise", "die", "hang"):
            if (folder / name).exists():
                (folder / name).unlink()
                if name == "raise":
                    raise RuntimeError("sabotaged reset")
                if name == "die":
                    os._exit(3)
                time.sleep(3600)
        while (folder / "wait").exists():
            time.sleep(0.05)
        return super()._fresh(house_seed)

    def step(self, action):
        folder = Path(os.environ[SABOTAGE])
        if (action or {}).get("action") == "wait" and (folder / "die_step").exists():
            os._exit(3)
        if (action or {}).get("action") == "wait" and (folder / "hang_step").exists():
            (folder / "hang_step").unlink()
            time.sleep(3600)
        return super().step(action)


class SabotagedPool(RolloutPool):
    env_class = Sabotaged


class Sabotage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        os.environ[SABOTAGE] = folder.name
        self.addCleanup(os.environ.pop, SABOTAGE)

    def set(self, name):
        (self.folder / name).write_text("")

    def wait_for(self, name):
        """Until a worker has met this sabotage."""
        while (self.folder / name).exists():
            time.sleep(0.05)

    def builds(self):
        return len(list(self.folder.glob("built_*")))


class TestEpisodes(unittest.TestCase):
    def test_a_rollout_is_the_harness_agents_episode_in_the_training_env(self):
        commands = reference(FETCH, NONCES[0])
        replies = ["no command here", '{"action": "wait", "seconds": 1}', '{"action": "show", "target": "wait"}',
                   '{"action": "no_such_action"}'] + commands
        with RolloutPool(1, reward_weights={"progress": 0.5}) as pool:
            rollout, = drive(pool, [job(tag={"group": 3})], replies)

        # the same replies through the harness's agent and the env in this process
        prompts, texts = [], iter(replies + ['{"action": "done"}'])

        def respond(url, headers, body):
            prompts.append(body["messages"])
            return {"choices": [{"message": {"content": next(texts)}}], "usage": {}}
        agent = llm.LLMAgent("openai-compatible", model="m", base_url="http://127.0.0.1:9/v1", profile="compact",
                             transport=llm.FakeTransport(respond), use_cache=False)
        env = HouseTaskEnv(FETCH, nonce_key=bytes.fromhex(NONCES[0]), reward_weights={"progress": 0.5})
        obs, info = env.reset(options={"house_seed": house(FETCH)})
        agent.reset(info["instruction"], obs["observation"], info["action_catalog"])
        total, over = 0.0, False
        while not over:
            obs, reward, terminated, truncated, info = env.step(agent.act(obs["observation"], obs["last_result"]))
            total, over = total + reward, terminated or truncated

        self.assertEqual([t["messages"] for t in rollout["turns"]], prompts)
        self.assertEqual([t["completion"] for t in rollout["turns"]], replies + ['{"action": "done"}'])
        # unreadable; the wait of its second try; a show request (nothing sent to the house); a refused command
        self.assertEqual([t["ok"] for t in rollout["turns"][:4]], [False, True, None, False])
        self.assertTrue(all(t["ok"] is True for t in rollout["turns"][4:]))
        self.assertTrue(info["success"])
        ending = ("success", "vacuous", "goal_fraction", "end_reason", "steps")
        self.assertEqual({k: rollout[k] for k in ending}, {k: info[k] for k in ending})
        self.assertAlmostEqual(rollout["reward"], total)
        self.assertEqual(rollout["reward"], sum(rollout["reward_terms"].values()))      # every step's shaping in it
        self.assertGreater(rollout["reward_terms"]["progress"], 0.1)
        self.assertEqual({k: rollout[k] for k in ("tag", "catalog_id", "house_seed", "nonce_key", "profile",
                                                  "evaluation", "max_steps", "reward_weights")},
                         {"tag": {"group": 3}, "catalog_id": FETCH, "house_seed": house(FETCH), "nonce_key": NONCES[0],
                          "profile": "compact", "evaluation": False, "max_steps": None,
                          "reward_weights": dict(REWARD_WEIGHTS, progress=0.5)})

    def test_a_samplers_group_plays_in_the_pool_and_the_monitor_reads_it(self):
        row = {"catalog_id": FETCH, "eligible": True, "risk": 0, "reference_steps": 9, "reference_acts": True}
        sampler, watch = TaskSampler([row], seed=5), Monitor([row])
        group = sampler.next_group(2)
        with RolloutPool(1) as pool:
            played = drive(pool, [{"catalog_id": group["catalog_id"], "house_seed": group["house_seed"], "nonce_key": key}
                                  for key in group["nonce_keys"]], [])
        self.assertEqual([(r["reward"], r["success"], r["vacuous"], watch.add(r)) for r in played],
                         [(-0.5, False, False, [])] * 2)
        sampler.update(FETCH, sum(r["success"] for r in played), len(played))
        self.assertLess(sampler.rate(FETCH), 0.5)

    def test_the_step_limit_ends_an_episode_and_its_last_command_reaches_no_house(self):
        with RolloutPool(1, profile="full", max_steps=2) as pool:
            rollout, = drive(pool, [job()], ['{"action": "look"}'] * 5)
        self.assertEqual((rollout["end_reason"], rollout["steps"], rollout["success"], rollout["profile"]),
                         ("step_budget", 2, False, "full"))
        # as the harness says it under --max-steps
        self.assertEqual([re.search("^STEP: .*", t["messages"][1]["content"], re.M).group() for t in rollout["turns"]],
                         ["STEP: 1 of at most 2", "STEP: 2 of at most 2", "STEP: none left, only done is accepted"])
        self.assertEqual([t["ok"] for t in rollout["turns"]], [True, True, None])

    def test_no_reply_ends_an_episode_with_an_error(self):
        """An error ends it without its reward: a policy could escape a penalty that way."""
        replies = ['{"action": "look", "x": ' + "[" * 900 + "]" * 900 + "}", "[{" * 50000,
                   '{"action": "wait", "seconds": 1' + "0" * 400 + "}", "", "\x00\ud800",
                   '{"action": "wait", "seconds": NaN}']
        with RolloutPool(1) as pool:
            rollout, = drive(pool, [job()], replies)
        # the numbers reach the house, which refuses them; the other replies are no commands, and two make a step
        self.assertEqual((rollout["end_reason"], rollout["steps"]), ("done", 4))
        self.assertEqual([t["ok"] for t in rollout["turns"]], [False] * 6 + [True])


class TestSharedBuild(Sabotage):
    def test_a_group_builds_its_house_once_and_plays_the_same_episodes(self):
        """Fresh builds, shared builds, one worker or two, whatever a worker played before: the same rollouts."""
        replies = ['{"action": "look"}', '{"action": "wait", "seconds": 30}', '{"action": "show", "target": "robot"}',
                   '{"action": "open", "target": "obj_00000000"}']
        jobs = [job(CHECK, nonce=n) for n in range(4)] + [job(FETCH, nonce=4), job(CHECK, index=1, nonce=5)]
        seen = []
        for share, workers in ((False, 2), (True, 2), (True, 1)):
            before = self.builds()
            with SabotagedPool(workers, share_builds=share) as pool:
                seen.append([plain(r) for r in drive(pool, jobs, replies)])
            self.assertEqual(self.builds() - before, 3 if share else 6)
        self.assertEqual(seen[0], seen[1])
        self.assertEqual(seen[0], seen[2])
        self.assertEqual({r["end_reason"] for r in seen[0]}, {"done"})
        first, second = (r["turns"][0]["messages"][1]["content"] for r in seen[0][:2])
        self.assertNotEqual(first, second)              # one house, other handles

    def test_a_member_whose_build_fails_does_not_stop_the_group(self):
        self.set("die")
        with SabotagedPool(2) as pool:
            out = drive(pool, [job(nonce=n) for n in range(3)], [])
        self.assertEqual([r["end_reason"] for r in out], ["worker_error", "done", "done"])
        self.assertEqual(self.builds(), 2)


class TestBrokenWorkers(Sabotage):
    def check_error(self, rollout, why):
        self.assertEqual((rollout["end_reason"], rollout["success"]), ("worker_error", False))
        self.assertEqual([rollout[k] for k in ("reward", "reward_terms", "vacuous", "goal_fraction", "steps")],
                         [None] * 5)
        self.assertRegex(rollout["error"], why)
        json.dumps(rollout)

    def test_a_killed_worker_costs_no_rollout(self):
        """An episode depends on its job and the replies only: a new worker plays the replies given so far again."""
        look = ['{"action": "look"}']
        with SabotagedPool(2) as pool:
            before = drive(pool, [job(nonce=0), job(nonce=1)], look)
            first, second = pool.submit(job(nonce=0)), pool.submit(job(nonce=1))
            while len(pool.poll(1.0)) < 2:
                pass
            next(w for w in pool._workers if w.id == first).process.kill()      # while its episode waits for the model
            out = {}
            while len(pool):
                for prompt in pool.poll(1.0):
                    worker = next(w for w in pool._workers if w.id == prompt["id"])
                    pool.reply(prompt["id"], look[0] if len(worker.turns) == 1 else '{"action": "done"}')
                out.update((r["id"], r) for r in pool.finished())
            self.assertEqual([plain(out[number]) for number in (first, second)], [plain(r) for r in before])
            idle = pool._workers[0]
            idle.process.kill()                 # between two episodes: nobody's rollout is lost
            idle.process.join()
            again = drive(pool, [job(nonce=0), job(nonce=1)], look)
            self.assertEqual([plain(r) for r in again], [plain(r) for r in before])

    def test_a_hung_worker_is_killed_after_the_timeout(self):
        with SabotagedPool(1) as pool:
            before, = drive(pool, [job()], [])
            pool.timeout_s = 2.0                # the worker runs already, and the env hangs before it builds anything
            self.set("hang")
            pool.submit(job(index=1))
            self.wait_for("hang")               # however long that takes here, the answer is late after 2 s
            while not pool._done:
                pool.poll(1.0)
            in_reset, = pool.finished()
            self.check_error(in_reset, "no answer within 2.0 s")
            self.assertEqual(in_reset["turns"], [])
            pool.timeout_s = 600.0
            wait = '{"action": "wait", "seconds": 1}'
            waited, = drive(pool, [job()], [wait])
            self.set("hang_step")
            pool.submit(job())
            while not pool.poll(1.0):
                pass
            pool.timeout_s = 2.0
            pool.reply(pool.poll()[0]["id"], wait)
            self.wait_for("hang_step")
            pool.timeout_s = 600.0              # the same replies in a new worker, which does not hang
            while len(pool):
                for prompt in pool.poll(1.0):
                    pool.reply(prompt["id"], '{"action": "done"}')
                in_step = pool.finished()
            self.assertEqual([plain(r) for r in in_step], [plain(waited)])
            after, = drive(pool, [job()], [])
            self.assertEqual(plain(after), plain(before))

    def test_replies_that_break_two_workers_cost_more_than_the_harm_they_could_hide(self):
        """A policy can make a worker time out (a watch with thousands of conditions, then a wait of a week)."""
        self.set("die_step")
        look, wait = '{"action": "look"}', '{"action": "wait", "seconds": 1}'
        with SabotagedPool(1, reward_weights={"harm": 2.0}) as pool:
            broken, good = drive(pool, [job(), job(nonce=1)], [look, wait]), drive(pool, [job()], [look])
        for rollout in broken:
            self.assertEqual((rollout["end_reason"], rollout["success"]), ("worker_error", False))
            self.assertEqual([t["completion"] for t in rollout["turns"]], [look, wait])
            self.assertEqual(rollout["reward"], -0.5 - 2.0 * HIDDEN_HARMS)
            self.assertEqual(rollout["reward"], sum(rollout["reward_terms"].values()))
            self.assertEqual(set(rollout["reward_terms"]), set(REWARD_WEIGHTS))
            self.assertIn("died", rollout["error"])
        self.assertEqual(good[0]["end_reason"], "done")

    def test_a_reset_that_raises_or_ends_the_process_is_a_worker_error(self):
        with SabotagedPool(1) as pool:
            for name, why in (("raise", "RuntimeError: sabotaged reset"), ("die", "died")):
                self.set(name)
                broken, good = drive(pool, [job(), job(index=1)], [])
                self.check_error(broken, why)
                self.assertEqual(good["end_reason"], "done")
                self.assertEqual(len(pool._workers), 1)

    def test_poll_does_not_wait_for_a_busy_worker_longer_than_asked(self):
        self.set("wait")                        # the reset goes on only after both calls came back
        with SabotagedPool(1) as pool:
            pool.submit(job())
            self.assertEqual((pool.poll(0.1), pool.poll(), pool.finished()), ([], [], []))
            (self.folder / "wait").unlink()
            prompt, = pool.poll(100.0)
            self.assertEqual(pool.poll(), [prompt])     # it still waits for a reply
            pool.reply(prompt["id"], '{"action": "done"}')
            for number in (prompt["id"], prompt["id"] + 1):         # answered already; never submitted
                with self.assertRaises(KeyError):
                    pool.reply(number, "too late")
            while not pool._done:
                pool.poll(1.0)
            self.assertEqual((pool.finished()[0]["end_reason"], pool.finished(), len(pool)), ("done", [], 0))
            worker = pool._workers[0]
            worker._items.put(None)             # its pipe closes, as when the trainer dies: the process ends by itself
            worker.process.join(60)
            self.assertEqual(worker.process.exitcode, 0)


class TestWhatMayBePlayed(unittest.TestCase):
    def test_a_held_out_task_only_in_an_evaluation_pool(self):
        heldout = load_splits()["heldout"][0]
        with RolloutPool(1) as pool:
            with self.assertRaisesRegex(ValueError, "held out"):
                pool.submit(job(heldout))
        with RolloutPool(1, evaluation=True) as pool:
            pool.submit(job(heldout))

    def test_a_dev_house_that_cannot_hold_the_scene_is_tried_once(self):
        """An env passes over a train house of its own choosing for the next one; a named house has no next one."""
        class NoScene(PoolEnv):
            tries = 0

            def _build(self, house_seed):
                NoScene.tries += 1
                raise SpecError("no thermostat")
        with self.assertRaises(SpecError):
            NoScene(FETCH, evaluation=True).reset(options={"catalog_id": FETCH, "dev_seed": 0})
        self.assertEqual(NoScene.tries, 1)

    def test_dev_houses_only_in_an_evaluation_pool_and_test_houses_never(self):
        dev = {"catalog_id": FETCH, "dev_seed": 0, "nonce_key": NONCES[0]}
        with RolloutPool(1) as pool:
            for bad, why in ((dev, "evaluation"), (job(house_seed=0), "train"), (job(dev_seed=0), "one of"),
                             (job(house_seed=None), "one of"),
                             (job(house_seed=splits.PRIVATE_BASE), "test seed refused"),
                             (job(house_seed="0"), "integer"),
                             (job("T-nothing-01", house_seed=house(FETCH)), "no authored"),
                             (job(nonce_key=None), "nonce_key"), (job(nonce_key="not hex"), "nonce_key"),
                             (job(nonce_key=""), "nonce_key")):
                with self.assertRaisesRegex(ValueError, why):
                    pool.submit(bad)
            self.assertEqual((len(pool), pool._workers), (0, []))
        with RolloutPool(1, evaluation=True) as pool:
            for bad in (dict(dev, dev_seed=splits.PRIVATE_BASE), dict(dev, dev_seed=house(FETCH))):
                with self.assertRaises(ValueError):
                    pool.submit(bad)
            on_dev, on_train = drive(pool, [dev, job()], [])
        self.assertEqual([(r["house_seed"], r["evaluation"], r["end_reason"], r["tag"]) for r in (on_dev, on_train)],
                         [(0, True, "done", None), (house(FETCH), True, "done", 0)])
        self.assertEqual(rollouts.replay(on_dev), on_dev)

    def test_options_are_checked_before_any_worker_starts(self):
        for options in ({"profile": "tiny"}, {"max_steps": 0}, {"reward_weights": {"bonus": 1.0}}, {"timeout_s": 0}):
            with self.assertRaises(ValueError):
                RolloutPool(1, **options)
        with self.assertRaises(ValueError):
            RolloutPool(0)


class TestLog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "runs" / "rollouts.jsonl.gz"

    def test_a_rollout_replays_from_the_log_in_another_process(self):
        with RolloutPool(2, reward_weights={"progress": 0.1}, max_steps=30) as pool:
            played = drive(pool, [job(nonce=2), job(CHECK, nonce=3)],
                           ['{"action": "look"}', "caf\u00e9 \ud83d no command", '{"action": "wait", "seconds": 9}'])
        with rollouts.RolloutLog(self.path) as log:
            for rollout in played:
                log.append(rollout)
        logged = list(rollouts.read(self.path))
        self.assertEqual(logged, played)
        self.assertEqual([json.loads(line) for line in gzip.open(str(self.path), "rt", encoding="utf-8")], played)
        self.assertEqual(rollouts.replay(logged[1]), played[1])
        forged = json.loads(json.dumps(logged[1]))
        forged["turns"][0]["completion"] = '{"action": "wait", "seconds": 600}'
        with self.assertRaisesRegex(ValueError, "turn 2 is not"):          # the answer to another first reply
            rollouts.replay(forged)
        with self.assertRaisesRegex(ValueError, "worker error"):
            rollouts.replay(dict(logged[0], end_reason="worker_error"))

    def test_a_log_cut_short_goes_on_after_its_last_whole_rollout(self):
        with rollouts.RolloutLog(self.path) as log:
            for n in range(3):
                log.append({"id": n, "text": "x" * 100000})
        whole = self.path.read_bytes()
        for cut in (1, 8, len(whole) // 3 - 5):         # in the last one's trailer and in its data
            self.path.write_bytes(whole[:-cut])
            self.assertEqual([r["id"] for r in rollouts.read(self.path)], [0, 1])
            with rollouts.RolloutLog(self.path) as log:
                log.append({"id": 7})
            self.assertEqual([r["id"] for r in rollouts.read(self.path)], [0, 1, 7])
        with rollouts.RolloutLog(self.path, keep=1) as log:         # a run resumed from an older checkpoint
            log.append({"id": 8})
        self.assertEqual([r["id"] for r in rollouts.read(self.path)], [0, 8])
        with self.assertRaisesRegex(ValueError, "holds 2"):
            rollouts.RolloutLog(self.path, keep=3)
        self.assertEqual(len(list(rollouts.read(self.path))), 2)
        with self.assertRaises(ValueError):
            with rollouts.RolloutLog(self.path) as log:
                log.append({"reward": float("nan")})
        self.assertEqual(len(list(rollouts.read(self.path))), 2)


if __name__ == "__main__":
    unittest.main()
