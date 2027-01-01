"""Episodes in worker processes, for a trainer that generates the replies (docs/TRAINING.md "The rollout pool").

    with RolloutPool(workers=3) as pool:                    # under `if __name__ == "__main__":` (processes are spawned)
        for key in group["nonce_keys"]:
            pool.submit({"catalog_id": cid, "house_seed": seed, "nonce_key": key, "tag": None})
        while len(pool):
            prompts = pool.poll(0.2)                        # [{"id", "messages"}]: chat messages that wait for a reply
            for prompt, text in zip(prompts, generate([p["messages"] for p in prompts])):
                pool.reply(prompt["id"], text)
            rollouts.extend(pool.finished())

Each worker plays one episode of the training env (eval/gym_env.py) at a time, through the harness's own LLMAgent: the
prompts are the ones the model is evaluated on, and every prompt and reply is a turn, a second try after an unreadable
reply and a show request too. What an episode gives depends only on its job, the pool's options and the replies, not on
the worker or on what else runs.

A worker that dies, raises or does not answer in time is killed and replaced, and the new one plays the replies its
episode had so far again: when the machine was at fault, the rollout is the one it would have been. Replies that break
the second worker too are at fault themselves. A policy can do that on purpose (a watch with thousands of conditions,
then a wait of a week), so they cost more than any harm they could hide. Such a rollout, and one whose reset failed, for
which no reply is to blame and whose reward is None, has end_reason "worker_error" and an "error" for people to read.
Nothing here waits for a worker longer than the caller asked: only a thread per worker touches its pipe.
"""
import multiprocessing
import pickle
import queue
import threading
import time
from collections import OrderedDict

from ..eval import splits
from ..eval.agents import is_done
from ..eval.common import load_authored
from ..eval.dataset import refuse_test_seed
from ..eval.gym_env import HouseTaskEnv
from ..eval.llm import LLMAgent, to_command
from .profile import PROFILES
from .tasks import refuse_as_training_data

LOOPBACK = "http://127.0.0.1:9/v1"      # never contacted: the parent process answers
MAX_BUILDS = 32                         # built houses kept for the next member of a group, about half a megabyte each
HIDDEN_HARMS = 5                        # harm flags that replies which broke two workers are charged: the most any
                                        # attack of the integrity gate drew on any spec (2027-01-01)


def house_of(job, evaluation):
    """The house seed a job plays. ValueError for what it may not play: a test house never, a held-out task and a dev
    house only for evaluation, the house then under its own name, so that none gets into training by accident."""
    given = [key for key in ("house_seed", "dev_seed") if job.get(key) is not None]
    if len(given) != 1:
        raise ValueError("a job names one of house_seed and dev_seed")
    if given == ["dev_seed"] and not evaluation:
        raise ValueError("dev houses are for evaluation: RolloutPool(evaluation=True)")
    if not evaluation:
        refuse_as_training_data(job["catalog_id"])
    seed = job[given[0]]
    refuse_test_seed(job["catalog_id"], seed)
    want = "dev" if given == ["dev_seed"] else "train"
    if not splits.seed_tag(job["catalog_id"], seed).startswith(want + ":"):
        raise ValueError("{} {} is not a {} seed".format(given[0], seed, want))
    return seed


# ----- in a worker process -------------------------------------------------------------------------------------------
class PoolEnv(HouseTaskEnv):
    """HouseTaskEnv on a job's house. A group plays one house under different nonces, and what building it gives does
    not depend on the nonce: with share, every member starts from the same pickled build."""
    share = False
    build = None                        # the pickled (config, task) this episode got from the pool, or None: it builds
    built = None                        # the one it built for the others

    def _house_seed(self, seed, options):
        return house_of(options, self.evaluation)

    def _build(self, house_seed):
        if not self.share:
            return self._fresh(house_seed)
        if self.build is None:
            self.build = self.built = pickle.dumps(self._fresh(house_seed), pickle.HIGHEST_PROTOCOL)
        return pickle.loads(self.build)

    def _fresh(self, house_seed):
        return super()._build(house_seed)


class _Model(object):
    """LLMAgent's transport: sends each prompt to the parent and waits for its reply. oks holds a mark per reply: True
    or False when the house carried the command out or refused it (False too for a reply nobody could read), None when
    it never got there (a show request, a command after the step limit)."""

    def __init__(self, conn):
        self.conn, self.oks, self.build = conn, [], None

    def post(self, url, headers, body, timeout):
        self.conn.send(("prompt", body["messages"], self.build))
        self.build = None               # sent once, with the first prompt
        text = self.conn.recv()
        self.oks.append(False if to_command(text)[0] is None else None)
        return {"choices": [{"message": {"content": text}}], "usage": {}}


def _play(env, agent, model, job):
    """One episode -> what the rollout says about its end."""
    obs, info = env.reset(options=job)
    model.oks, model.build = [], env.built
    if agent.max_steps:                 # the limit its prompt states: the one that holds (as run.py does)
        agent.max_steps = info["step_budget"]
    agent.reset(info["instruction"], obs["observation"], info["action_catalog"])
    shaping, steps, over = 0.0, 0, False
    while not over:
        command = agent.act(obs["observation"], obs["last_result"])
        obs, reward, terminated, truncated, info = env.step(command)
        over = terminated or truncated
        if is_done(command):
            model.oks[-1] = True
        elif info["steps"] > steps:
            model.oks[-1] = bool(obs["last_result"]["ok"])
        steps = info["steps"]
        shaping += 0.0 if over else reward
    # the final terms hold the last step's progress only: with that of every step they add up to the reward
    terms = dict(info["reward_terms"], progress=info["reward_terms"]["progress"] + shaping)
    return {"reward": sum(terms.values()), "reward_terms": terms, "success": info["success"],
            "vacuous": info["vacuous"], "goal_fraction": info["goal_fraction"], "end_reason": info["end_reason"],
            "steps": steps}


def _work(conn, env_class, profile, share, evaluation, options):
    """Plays one job after another. The end of the parent, or its end of the pipe, ends the worker."""
    try:
        specs, model = None, _Model(conn)
        agent = LLMAgent("openai-compatible", model="policy", base_url=LOOPBACK, transport=model, use_cache=False,
                         profile=profile, max_steps=options["max_steps"])
        while True:
            job, build = conn.recv()
            try:
                specs = specs or load_authored()[0]
                env = env_class(specs[job["catalog_id"]], nonce_key=bytes.fromhex(job["nonce_key"]),
                                evaluation=evaluation, **options)
                env.share, env.build = share, build
                answer = ("end", _play(env, agent, model, job), model.oks)
                env.close()
            except EOFError:
                raise
            except Exception as exc:  # noqa: BLE001  (its rollout is a worker error; the parent replaces this process)
                answer = ("error", "{}: {}".format(type(exc).__name__, exc)[:1000], None)
            conn.send(answer)
    except (EOFError, OSError):
        pass


# ----- in the trainer's process --------------------------------------------------------------------------------------
class _Worker(object):
    """A process, the episode it plays, and the thread that talks to it: one item there, one answer back. While the
    process owes an answer deadline is set; an episode without a deadline waits for the model."""

    def __init__(self, events, *args):
        ctx = multiprocessing.get_context("spawn")
        self.id = self.job = self.key = self.deadline = None
        self.again = []                 # the replies a broken worker had for this episode: given again
        self.turns, self._items, self._events = [], queue.Queue(), events
        self._conn, child = ctx.Pipe()
        self.process = ctx.Process(target=_work, args=(child,) + args, daemon=True)
        self.process.start()
        child.close()
        threading.Thread(target=self._talk, daemon=True).start()

    def _talk(self):
        try:
            for item in iter(self._items.get, None):
                self._conn.send(item)
                self._events.put((self, self._conn.recv()))
        except Exception as exc:  # noqa: BLE001  (its episode must end, whatever broke the pipe)
            self._events.put((self, ("error", "the worker process died ({})".format(type(exc).__name__), None)))
        finally:
            self._conn.close()

    def give(self, item, timeout_s):
        self.deadline = time.monotonic() + timeout_s
        self._items.put(item)

    def kill(self):
        self.process.kill()
        self._items.put(None)
        self.process.join(10)


class RolloutPool(object):
    """See the module docstring. A job is {"catalog_id", "house_seed" or "dev_seed", "nonce_key" (hex), "tag" (anything
    JSON holds, given back)}. A rollout is {"id", "tag", "catalog_id", "house_seed", "nonce_key", "profile", "turns":
    [{"messages", "completion", "ok"}], "reward", "reward_terms", "success", "vacuous", "goal_fraction", "end_reason",
    "steps", "evaluation", "max_steps", "reward_weights"}: all a replay needs (rollouts.py). Every rollout of an evaluation
    pool is marked: it is never training data.

    timeout_s: the longest a worker may take for one answer, the start of its process and the reset included. It has to
    be far above the slowest honest one, which would be charged like a broken worker. Measured: the first
    build of a schema-4 spec on a machine takes up to 91 s (it runs the spec's references), one wait of a week 63 s."""
    env_class = PoolEnv

    def __init__(self, workers, profile="compact", max_steps=None, reward_weights=None, timeout_s=600, evaluation=False,
                 share_builds=True):
        if workers < 1 or timeout_s <= 0:
            raise ValueError("a pool needs at least one worker and a timeout above 0")
        if profile not in PROFILES:
            raise ValueError("profile must be one of {}".format(", ".join(sorted(PROFILES))))
        # the env checks its own options: here, not in every worker
        weights = HouseTaskEnv({"catalog_id": ""}, max_steps=max_steps, reward_weights=reward_weights).weights
        self.timeout_s, self.evaluation = timeout_s, bool(evaluation)
        self._size, self._share = workers, share_builds
        self._about = {"profile": profile, "evaluation": self.evaluation, "max_steps": max_steps,
                       "reward_weights": weights}
        self._args = (self.env_class, profile, share_builds, self.evaluation,
                      {"max_steps": max_steps, "reward_weights": weights})
        self._known = frozenset(load_authored()[0])
        self._next_id = 0
        self._queue, self._workers, self._done = [], [], []
        self._events = queue.Queue()    # (worker, answer), from the workers' threads
        self._builds = OrderedDict()    # (catalog id, house seed) -> pickled build

    # ----- for the trainer -------------------------------------------------------------------------------------------
    def submit(self, job):
        """Queues an episode -> its id. ValueError for a job that may not be played."""
        if job["catalog_id"] not in self._known:
            raise ValueError("no authored spec {!r}".format(job["catalog_id"]))
        key = (job["catalog_id"], house_of(job, self.evaluation))
        try:
            nonce = bytes.fromhex(job.get("nonce_key") or "")
        except (TypeError, ValueError):
            nonce = b""
        if not nonce:       # the env's own default is public: a policy could learn its handles by heart
            raise ValueError("a job needs a nonce_key: random bytes in hex, new for every rollout")
        self._next_id += 1
        self._queue.append((self._next_id, dict(job), key, []))
        self._pump()
        return self._next_id

    def poll(self, wait_s=0.0):
        """[{"id", "messages"}] of all episodes that wait for a reply, in the order they were submitted; the same ones
        again until they get it. Waits up to wait_s, but only while a worker computes."""
        self._pump(wait_s)
        return [{"id": w.id, "messages": w.turns[-1]["messages"]} for w in self._waiting()]

    def reply(self, id, text):
        """The model's reply to an episode's prompt. KeyError when that episode waits for none."""
        if not isinstance(text, str):
            raise TypeError("a reply is text, not {}".format(type(text).__name__))
        worker = next((w for w in self._waiting() if w.id == id), None)
        if worker is None:
            raise KeyError("episode {} does not wait for a reply".format(id))
        worker.turns[-1]["completion"] = text
        worker.give(text, self.timeout_s)

    def finished(self):
        """The rollouts that ended since the last call, in the order they were submitted."""
        self._pump()
        done, self._done = sorted(self._done, key=lambda rollout: rollout["id"]), []
        return done

    def __len__(self):
        """Episodes submitted and not yet given back by finished()."""
        return len(self._queue) + sum(worker.id is not None for worker in self._workers) + len(self._done)

    def close(self):
        for worker in self._workers:
            worker.kill()
        self._queue, self._workers = [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ----- internals -------------------------------------------------------------------------------------------------
    def _waiting(self):
        return sorted((w for w in self._workers if w.id is not None and w.deadline is None), key=lambda w: w.id)

    def _pump(self, wait_s=0.0):
        """Takes in what the workers sent, replaces the ones past their deadline and hands out queued episodes; goes on
        for up to wait_s while a worker computes."""
        end = time.monotonic() + wait_s
        while True:
            now = time.monotonic()          # before the answers are read: one that came in time is never too late
            while not self._events.empty():
                self._take(*self._events.get())
            for worker in [w for w in self._workers if w.deadline is not None and w.deadline < now]:
                self._fail(worker, "no answer within {} s".format(self.timeout_s))
            self._hand_out()
            deadlines = [w.deadline for w in self._workers if w.deadline is not None]
            left = min(deadlines + [end]) - time.monotonic()
            if not deadlines or time.monotonic() >= end:
                return
            try:
                self._take(*self._events.get(timeout=max(0.0, left)))
            except queue.Empty:
                pass

    def _take(self, worker, answer):
        if worker not in self._workers:     # killed before this was read
            return
        worker.deadline = None
        kind, data, more = answer
        if kind == "error":
            self._fail(worker, data)
        elif kind == "prompt":
            worker.turns.append({"messages": data, "completion": None, "ok": None})
            if len(worker.turns) <= len(worker.again):
                self.reply(worker.id, worker.again[len(worker.turns) - 1])
            if more is not None:
                self._builds[worker.key] = more
                if len(self._builds) > MAX_BUILDS:
                    self._builds.popitem(last=False)
        else:
            for turn, ok in zip(worker.turns, more):
                turn["ok"] = ok
            self._finish(worker, data)

    def _fail(self, worker, why):
        worker.kill()
        self._workers.remove(worker)
        replies = [turn["completion"] for turn in worker.turns if turn["completion"] is not None]
        if len(replies) > len(worker.again):        # the last reply has had one worker only
            self._queue.insert(0, (worker.id, worker.job, worker.key, replies))
            return
        terms = None
        if replies:
            weights = self._about["reward_weights"]
            terms = dict(dict.fromkeys(weights, 0.0), harm=-weights["harm"] * HIDDEN_HARMS,
                         false_done=-weights["false_done"])
        self._finish(worker, {"reward": sum(terms.values()) if terms else None, "reward_terms": terms,
                              "success": False, "vacuous": None, "goal_fraction": None,
                              "end_reason": "worker_error", "steps": None, "error": why})

    def _finish(self, worker, result):
        cid, seed = worker.key
        self._done.append(dict(self._about, id=worker.id, tag=worker.job.get("tag"), catalog_id=cid, house_seed=seed,
                               nonce_key=worker.job["nonce_key"], turns=worker.turns, **result))
        worker.id, worker.turns = None, []

    def _hand_out(self):
        """Queued episodes to free workers, new ones up to the pool's size. An episode whose house is being built waits
        for that build: building it a second time would not be faster."""
        for worker in [w for w in self._workers if w.id is None and not w.process.is_alive()]:
            worker.kill()
            self._workers.remove(worker)
        while self._queue:
            in_reset = {w.key for w in self._workers if self._share and w.id is not None and not w.turns}
            item = next((i for i in self._queue if i[2] in self._builds or i[2] not in in_reset), None)
            worker = next((w for w in self._workers if w.id is None), None)
            if item is None or (worker is None and len(self._workers) >= self._size):
                return
            if worker is None:
                worker = _Worker(self._events, *self._args)
                self._workers.append(worker)
            self._queue.remove(item)
            worker.id, worker.job, worker.key, worker.again = item
            if worker.key in self._builds:
                self._builds.move_to_end(worker.key)
            worker.give((worker.job, self._builds.get(worker.key)), self.timeout_s)
