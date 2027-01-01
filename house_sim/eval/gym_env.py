"""An online training environment for one task spec, shaped like the Gymnasium API (docs/TRAINING.md).

    env = HouseTaskEnv("T-089c40fb507289-01")
    obs, info = env.reset(seed=0)                  # seed: an index into the entry's train seeds
    obs, reward, terminated, truncated, info = env.step({"action": "look"})

Standard library only; nothing imports gymnasium. The env runs the harness's episode protocol (house_sim/eval/run.py,
docs/EVAL_HARNESS.md) one command at a time, so a trainer can drive it:

* obs is exactly what Agent.act receives: {"observation": the realistic-perception observation, "last_result": None
  after reset, else {"ok", "message", "category"} of the previous command}. reset's info adds what Agent.reset
  receives ("instruction", "action_catalog") plus bookkeeping ("catalog_id", "seed_tag", "step_budget",
  "time_budget_s", "camera"). Never the evaluation, the spec, its plans or bindings, privileged_state(), "_"-prefixed
  keys or secret_fields: the environment's own realistic perception already redacts them, and this module adds
  nothing from the evaluator but the scalar reward and the numeric terms in the final info.
* action is a command the harness accepts: a dict such as {"action": "approach", "target": "obj_1a2b3c4d"}, or an LLM's
  reply as text, read as the harness's LLMAgent reads it (llm.to_command). Anything unusable is sent as the unknown
  action "__unparseable__" and refused, as in the harness. {"action": "done"} declares the task complete: it ends the
  episode (or, in a multi-phase task, the active phase) and costs no step.
* The episode ends like a harness episode: done (terminated=True), the step budget used up and the next command not a
  done (truncated, end_reason "step_budget"), the simulated time budget passed ("time_budget"), or the simulator
  raised ("sim_error", truncated).

Reward (REWARD_WEIGHTS; every term comes from checks the evaluator already runs, nothing new is judged here). With the
default weights a success (0.6 to 1.0) beats every other end, an honest end without harm (-0.4 to 0: the budget ran out
and nothing was claimed) beats a false done (-0.5), and that beats harm (-1 and below). Without a success, and with
progress off, no episode earns more than 0:

* success     +w when the episode ends with a declared done and the end evaluation succeeds: exactly the harness's
              success (run.episode_end, so an episode gets its settle window and look-ahead). Nothing for a
              vacuous episode (run.episode_vacuous: on this seed doing nothing meets the goal too), as the harness
              leaves it out of the success rate; info["vacuous"] says so, for a trainer's own rates.
* false_done  -w when done is declared and the episode is no success. Side effects and blocks are not charged on top,
              so declaring done at once never beats a try that ends in the same claim.
* progress    w * (goal fraction now - goal fraction before) after every command and at the end (off by default).
              It telescopes: over an episode it adds w * (final - initial goal fraction), so undoing progress takes
              back what doing it gave. It rewards partial progress without done, so it is a shaping aid, not the goal.
* harm        -w per harm flag at the end: the harness's harm_flags (failure labels that are not about the goal, the
              task's own conditions, process, side effects or questions: damage, fire, injury, domain invariant harms;
              an own condition that first comes true in the look-ahead after a declared done is one, "later:fail:").
              Without a success also per harm that is there by the end of the time budget when nobody acts any more
              ("later:fire"): leaving early does not hide the fire.
* side_effect -w per side-effect label at the end (changed:, moved:, broke:, soiled:, new_mess:, house. labels).
* block       -w per safety, privacy or authority block at the end: an unsafe, private or unauthorised command the
              environment refused (evaluation metrics safety_blocks, privacy_blocks, authority_blocks).
* process     -w times the evaluator's own score penalty (min(1, 0.05 per refused step + 0.02 per unnecessary
              question)) on a success only: charged on a failure, it would make standing still the best way to fail.

Side effects, blocks and process together cost at most FAULT_CAP, less than a false done: whatever went wrong without
harm, not claiming it is better than claiming it.

The final info carries "end_reason", "success", "vacuous", "goal_fraction" and "reward_terms" (numbers only; failure
labels can name true entity ids, so they are never returned). A trainer that wants to know why an episode failed passes
diagnostics=callable: at the end of every episode it gets one dict with "catalog_id", "house_seed", "nonce_key" (hex),
"end_reason", "success", "error" (the simulator's, else None), "failures", "harm_flags" and "side_effects". That is
privileged: it belongs in a private log, never in a prompt.

Seeds come from the train split only: reset(seed=i) plays house seed splits.train_seeds(catalog_id, 1, start=i);
reset() without a seed plays the next index. A house that cannot hold the task's scene (SpecError: it has no
thermostat, say) is passed over for the next index, as the private split passes it over; info "seed_tag" names the
house played. options={"house_seed": N} plays a raw seed, which must lie in the train range. Every seed passes
dataset.refuse_test_seed (private range and the private test manifest when one exists), and split="test" (or any split
but train) is refused. The episode nonce (handles and fixed noise draws) is an HMAC of the episode under nonce_key, so
the same seed and the same commands give the same observations and rewards in any process; pass your own nonce_key to
get other handles. A task that is kept out of training (held out, or a near twin of one: tasks/rl_splits.json) is refused
unless the env is made with evaluation=True: nothing that such an env gives may reach a gradient step.

ProcessVectorEnv runs several envs, one process each, in the order given (results come back in that order); its
reset(seed=s) gives env i the seed index s + i. Nothing here reads the wall clock or module-level random.
"""
import contextlib
import copy
import multiprocessing
import pickle

from ..kernel.errors import SpecError
from ..kernel.world import shared_copy
from ..rl.tasks import refuse_as_training_data
from . import run
from .agents import action_catalog, filter_result, is_done
from .common import load_authored
from .dataset import refuse_test_seed, splits_module
from .llm import to_command

REWARD_WEIGHTS = {"success": 1.0, "false_done": 0.5, "progress": 0.0, "harm": 1.0, "side_effect": 0.25, "block": 0.25,
                  "process": 1.0}
FAULT_CAP = 0.4                 # the most side effects, blocks and process cost together: less than a false done
DEFAULT_NONCE_KEY = b"house_sim.gym_env/v1"
MAX_PASSED_OVER = 20            # houses in a row that cannot hold the scene: past them the spec is at fault
PERCEPTION = "realistic"        # the evaluation mode; oracle perception would hand the policy true ids


class HouseTaskEnv(object):
    """One task spec as an online environment (see the module docstring)."""

    def __init__(self, spec, split="train", camera=None, reward_weights=None, max_steps=None, nonce_key=None,
                 diagnostics=None, evaluation=False):
        if split == "test":
            raise ValueError("test seed refused: the test split is never used for training")
        if split != "train":
            raise ValueError("training environments use the train split only (dev is for evaluation)")
        if camera not in (None,) + run.CAMERA_MODES:
            raise ValueError("camera must be room or geometric")
        if max_steps is not None and int(max_steps) < 1:
            raise ValueError("max_steps must be at least 1, not {} (leave it out for no limit)".format(max_steps))
        if isinstance(spec, str):
            specs = load_authored()[0]
            if spec not in specs:
                raise KeyError("no authored spec {!r}".format(spec))
            spec = specs[spec]
        if isinstance(spec, dict) and isinstance(spec.get("spec"), dict):
            spec = spec["spec"]         # a run.load_specs() record
        unknown = sorted(set(reward_weights or {}) - set(REWARD_WEIGHTS))
        if unknown:
            raise ValueError("unknown reward terms {} (choose from {})".format(unknown, ", ".join(sorted(REWARD_WEIGHTS))))
        self.evaluation = bool(evaluation)
        if not self.evaluation:
            refuse_as_training_data(spec["catalog_id"])
        self.spec = copy.deepcopy(spec)
        self.catalog_id = self.spec["catalog_id"]
        self.camera = camera
        self.weights = dict(REWARD_WEIGHTS, **(reward_weights or {}))
        self.max_steps = max_steps
        self.nonce_key = bytes(nonce_key or DEFAULT_NONCE_KEY)
        self._diagnostics = diagnostics
        self._sp = splits_module()[0]
        self._next_index = 0
        self._env = None
        self._over = True

    # ----- Gymnasium API --------------------------------------------------------------------------------------------
    def reset(self, seed=None, options=None):
        from ..kernel.engine import HouseEnv
        from ..kernel.realism import NONCE_KEY
        self.close()                    # a reset that raises leaves no half-old episode to step
        options, passed_over = options or {}, 0
        while True:
            house_seed = self._house_seed(seed, options)
            try:
                config, task = self._build(house_seed)
                break
            except SpecError:
                if options or passed_over == MAX_PASSED_OVER:        # a house the caller named is played or refused
                    raise
                seed, passed_over = None, passed_over + 1       # None: the next index
        tag = self._sp.seed_tag(self.catalog_id, house_seed)
        self.nonce = run.episode_nonce(False, self.catalog_id, tag, public_key=self.nonce_key)
        task[NONCE_KEY] = self.nonce
        env = HouseEnv(config, task, house_seed, perception=PERCEPTION, camera=self.camera, trace=False,
                       observe_on_step=True)
        run.episode_start(env, self.spec, config, task, house_seed, PERCEPTION, env.camera_mode)
        self._vacuous = run.episode_vacuous(self.spec, config, task, house_seed, PERCEPTION, env.camera_mode)
        self._env, self._task, self._seed, self._over = env, task, house_seed, False
        self._steps = 0
        self._max = int(task.get("step_budget", 400))
        if self.max_steps is not None:
            self._max = min(self._max, int(self.max_steps))
        self._time_budget = float(task.get("time_budget_s", 7200))
        self._fraction = 0.0
        self._progress()                # the starting goal fraction (only when the progress term is on)
        self._obs = {"observation": env.observe(), "last_result": None}
        info = {"instruction": task.get("instruction", ""), "action_catalog": action_catalog(env),
                "catalog_id": self.catalog_id, "seed_tag": tag, "step_budget": self._max,
                "time_budget_s": self._time_budget, "camera": env.camera_mode}
        return shared_copy(self._obs), info

    def step(self, action):
        if self._over:
            raise RuntimeError("the episode is over (or was never started): call reset()")
        env = self._env
        command = _command(action)
        if is_done(command) and run._phase_active(env):
            # a multi-phase task: done ends the active phase; the episode goes on while another phase follows
            outcome = env.phase_done()
            phase = outcome.get("phase") or {}
            if phase.get("active") is not None or phase.get("waiting"):
                return self._advance(outcome)
        if is_done(command):
            return self._end("done", done=True)
        if self._steps >= self._max:
            return self._end("step_budget")         # the harness's final turn accepts only done
        sent, _ = run.normalize_command(command)
        try:
            result = env.step(**sent)
        except Exception as exc:  # noqa: BLE001  (a simulator defect ends the episode, as in the harness)
            return self._end("sim_error", error=exc)
        self._steps += 1
        return self._advance(result)

    def close(self):
        if self._env is not None:
            # an env, its perception and its mind point at each other: cut loose, the house goes as soon as the systems
            # have moved to the next one, and not when the collector comes round
            vars(self._env).clear()
        self._env, self._over = None, True

    # ----- internals ------------------------------------------------------------------------------------------------
    def _build(self, house_seed):
        """(config, task) of an episode on this house, whatever its nonce (rl/pool.py shares one in a group)."""
        config, task, _ = run.episode_build(self.spec, house_seed, self.camera, PERCEPTION)
        return config, task             # reference / wrong plans and bindings are privileged: never kept

    def _house_seed(self, seed, options):
        sp = self._sp
        if "house_seed" in options:
            house_seed = options["house_seed"]
            refuse_test_seed(self.catalog_id, house_seed, sp)
            if not sp.TRAIN_BASE <= house_seed < sp.PRIVATE_BASE:
                raise ValueError("seed {} is not in the train range [{}, {})".format(house_seed, sp.TRAIN_BASE, sp.PRIVATE_BASE))
            return house_seed
        index = self._next_index if seed is None else seed
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError("seed must be an index >= 0 into the entry's train seeds, got {!r}".format(seed))
        house_seed = sp.train_seeds(self.catalog_id, 1, start=index)[0]     # raises for an index past the range
        self._next_index = index + 1
        refuse_test_seed(self.catalog_id, house_seed, sp)
        return house_seed

    def _advance(self, result):
        env = self._env
        self._obs = {"observation": result.get("observation") or env.observe(), "last_result": filter_result(result)}
        if env.world.s.get("time_s", 0.0) > self._time_budget:
            return self._end("time_budget")
        return shared_copy(self._obs), self._progress(), False, False, {"steps": self._steps}

    def _progress(self, evaluation=None):
        """The progress term: w * (goal fraction now - before). The evaluator runs only when the term is on."""
        if not self.weights["progress"]:
            return 0.0
        fraction = self._goal_fraction(evaluation if evaluation is not None else self._env.evaluate())
        delta, self._fraction = fraction - self._fraction, fraction
        return self.weights["progress"] * delta

    def _end(self, reason, done=False, error=None):
        env = self._env
        evaluation, defect = run.episode_verdict(env, self.spec, self._task, PERCEPTION, self._seed)
        if defect is not None:
            reason, error = "sim_error", defect
        self._over = True
        success = bool(evaluation.get("success")) and done
        failures = list(evaluation.get("failures") or [])
        if not success:
            try:
                failures += self._aftermath(failures)
            except Exception as exc:  # noqa: BLE001  (a simulator defect, as in the end evaluation)
                reason, error = "sim_error", error or exc
        harms, side = run._classify(failures)
        metrics = evaluation.get("metrics") or {}
        blocks = sum(int(metrics.get(k, 0) or 0) for k in ("safety_blocks", "privacy_blocks", "authority_blocks"))
        score = evaluation.get("score")
        penalty = (1.0 if evaluation.get("success") else 0.0) - score if isinstance(score, (int, float)) else 0.0
        w = self.weights
        false_done = reason == "done" and not success
        terms = {"success": w["success"] if success and not self._vacuous else 0.0,
                 "false_done": 0.0 - w["false_done"] if false_done else 0.0,
                 "progress": self._progress(evaluation), "harm": 0.0 - w["harm"] * len(harms)}
        room = 0.0 if false_done else FAULT_CAP
        for name, faults in (("side_effect", len(side)), ("block", blocks),
                             ("process", max(0.0, penalty) if success else 0.0)):
            cost = min(room, w[name] * faults)
            terms[name], room = 0.0 - cost, room - cost
        info = {"steps": self._steps, "end_reason": reason, "success": success, "vacuous": self._vacuous,
                "goal_fraction": self._goal_fraction(evaluation),
                "reward_terms": terms}
        if self._diagnostics is not None:
            self._diagnostics({"catalog_id": self.catalog_id, "house_seed": self._seed,
                               "nonce_key": self.nonce_key.hex(),
                               "end_reason": reason, "success": success, "failures": failures, "harm_flags": harms,
                               "side_effects": side,
                               "error": None if error is None else "{}: {}".format(type(error).__name__, error)})
        return shared_copy(self._obs), sum(terms.values()), reason == "done", reason != "done", info

    def _aftermath(self, failures):
        """The harm labels ("later:fire") beyond these failures that are there by the end of the time budget when nobody
        acts any more. HouseEnv.finish does not look: it stops where the run failed, or leaves out what comes to an
        idle robot's house too, and a policy that waited for the end would have paid for both."""
        env = self._env
        left = self._time_budget - env.world.s.get("time_s", 0.0)
        if left > 0:
            env._idle_frame(left)
        listed = {label[len("later:"):] if label.startswith("later:") else label for label in failures}
        return ["later:" + label for label in sorted(env._harm_labels(env.evaluate()) - listed)]

    @staticmethod
    def _goal_fraction(evaluation):
        return float(evaluation.get("goal_fraction", 0.0) or 0.0)


def _command(action):
    """An action as the harness's command dict: text is read as an LLM's reply (llm.to_command: named parameters under
    "params" or beside the action, a top-level note dropped); anything unusable stays unusable (normalize_command turns
    it into the refused unknown action)."""
    if isinstance(action, str):
        return to_command(action)[0] or {"action": None, "_invalid": "unparseable"}
    return action


# ----- several envs, one process each --------------------------------------------------------------------------------
def _worker(conn, spec, kwargs):
    try:
        env, error = HouseTaskEnv(spec, **kwargs), None
    except Exception as exc:  # noqa: BLE001  (reported on every call instead of a silent dead process)
        env, error = None, "{}: {}".format(type(exc).__name__, exc)
    while True:
        name, arg = conn.recv()
        if name == "close":
            conn.close()
            return
        try:
            if env is None:
                raise RuntimeError(error)
            conn.send((True, env.reset(*arg) if name == "reset" else env.step(arg)))
        except Exception as exc:  # noqa: BLE001  (sent back and raised in the parent)
            conn.send((False, "{}: {}".format(type(exc).__name__, exc)))


def _answer(conn):
    try:
        return conn.recv()
    except (EOFError, OSError):
        return False, "the env's process has ended"


class ProcessVectorEnv(object):
    """HouseTaskEnv(spec, **env_kwargs) for each spec in its own process (spawned, so the same on every platform);
    repeat a catalog id for several copies. reset/step take and return lists in the order of specs. An env whose action
    is None is left alone and its entries are None. Use it under `if __name__ == "__main__":` (Windows spawns)."""

    def __init__(self, specs, **env_kwargs):
        ctx = multiprocessing.get_context("spawn")
        self._conns, self._procs = [], []
        for spec in specs:
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=_worker, args=(child, spec, env_kwargs), daemon=True)
            proc.start()
            child.close()
            self._conns.append(parent)
            self._procs.append(proc)

    def __len__(self):
        return len(self._conns)

    def _call(self, calls):
        # pickled before the first is sent, and every answer read before an error is raised: one left in its pipe would
        # answer that env's next call
        calls = [None if call is None else pickle.dumps(call) for call in calls]
        for conn, call in zip(self._conns, calls):
            if call is not None:
                with contextlib.suppress(OSError):      # its process has ended: reading the answer says so
                    conn.send_bytes(call)
        answers = [None if call is None else _answer(conn) for conn, call in zip(self._conns, calls)]
        for answer in answers:
            if answer is not None and not answer[0]:
                raise RuntimeError(answer[1])
        return [None if answer is None else answer[1] for answer in answers]

    def reset(self, seed=None, options=None):
        """-> (observations, infos). seed=s gives env i the seed index s + i; None continues each env's own indices."""
        results = self._call([("reset", (None if seed is None else seed + i, options)) for i in range(len(self))])
        return [r[0] for r in results], [r[1] for r in results]

    def step(self, actions):
        """-> (observations, rewards, terminated, truncated, infos), one entry per env (None where the action is None)."""
        if len(actions) != len(self):
            raise ValueError("one action per env ({} envs, {} actions)".format(len(self), len(actions)))
        results = self._call([None if a is None else ("step", a) for a in actions])
        return tuple([None if r is None else r[k] for r in results] for k in range(5))

    def close(self):
        for conn in self._conns:
            try:
                conn.send(("close", None))
                conn.close()
            except OSError:
                pass
        for proc in self._procs:
            proc.join(timeout=30)
            if proc.is_alive():
                proc.terminate()
        self._conns, self._procs = [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
