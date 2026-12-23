# Training agents with HOUSE

HOUSE sets household tasks and judges them. The same task specs, checks and perception that evaluate an agent
(docs/EVAL_HARNESS.md) can also train one, in three ways:

| | what | HOUSE side | trainer side |
|---|---|---|---|
| (a) | supervised fine-tuning and preference optimisation (DPO) | `--export-dataset` (docs/DATASET.md) | `training/train_sft_dpo.py` |
| (b) | reinforcement learning with verifiable rewards (GRPO-style) | `house_sim/eval/gym_env.py` | `training/train_grpo.py` |
| (c) | evaluation of a locally served model | `--run-agent llm:openai-compatible:...` | any OpenAI-compatible server on loopback |

Everything on the HOUSE side is standard-library Python and offline. Only the example trainers in `training/` need
other packages (`training/requirements.txt`: torch, transformers, TRL), a GPU and a downloaded model; this project
neither installs nor runs them, and they are untested so far (the development machine has no GPU).

## What this trains, and what it does not

HOUSE is a symbolic simulation (fidelity labels S, G and P-approx; docs/KNOWN_LIMITS.md). An action such as
`approach`, `pick_up` or `pour` succeeds, fails or is refused by rules; there are no joint torques, contacts or grasp
dynamics. Training on it teaches **decision-making and judgement**: which object and which steps, inspecting or
measuring before acting, safety, privacy and the residents' authority, asking instead of guessing, reporting, recovering
from refusals, staying within step, time and battery budgets, all under realistic perception (opaque handles, noisy
and bucketed values; docs/PERCEPTION.md). It does **not** teach motor skills. Motor skills need real physics: the
separate `house_physics` add-on (one MuJoCo room so far, Isaac Lab later), where HOUSE stays the task-setter and judge.
Expect a trained policy to do better on HOUSE's own evaluation; nothing here shows it transfers to a real robot.

## Ground rules

* **Train split only.** `HouseTaskEnv` and `--export-dataset` use train seeds (`splits.train_seeds`, the range
  `[1,000,000, 900,000,000)`). The dev seeds are for evaluation and model selection, never for gradient steps.
* **The test split stays sealed.** `HouseTaskEnv(split="test")` and every private seed are refused with
  `ValueError("test seed refused")` (the private range always; seeds the private test manifest lists, when that
  manifest exists on the machine). Nothing in this guide reads the split key. Run the test split once, on the final
  model, as docs/SPLITS.md describes.
* **Verified specs only.** The reward is exactly what a spec's checks say, so a broken spec teaches a broken skill.
  Pick specs with current verification evidence:

  ```python
  from house_sim.eval import run
  records = run.load_specs()
  status = run.verification_evidence(records)
  ids = [r["catalog_id"] for r in records if status[r["catalog_id"]]["verified"]]
  ```

  Evidence goes stale whenever simulator code changes; re-verify (`py -m house_sim --check ...`, or `--verify-now` for
  an export) before a long run. Episodes run in realistic perception, and a spec verified in oracle mode can have a
  reference plan that fails there (22 of 192 on 2026-10-09, 1 of 243 on 2026-10-28: docs/KNOWN_LIMITS.md section 1),
  so prefer specs that also verify in realistic perception
  (`py -m house_sim --check FILE --perception realistic`, or `--verify-on-the-fly --verify-perception realistic` in a
  harness run).
* **RL will exploit any gameable check.** A policy optimised against a reward finds every way to earn it, including
  ones the spec author never meant: a success predicate that accepts an unintended end state, a failure check that
  misses a side effect, a phrasing that gives the answer away. The verifier's wrong plans cover only the mistakes their
  authors thought of. While training: watch per-spec success rates for sudden jumps, evaluate checkpoints with
  `--run-agent` and look at high-scoring episodes in the viewer (`--viewer`), and treat a policy that wins without doing
  the task as a **spec bug** (fix the check and add the exploit as a wrong plan) rather than patching the reward.
  Two known pressures from the reward itself: the optional progress term pays for partial progress without a declared
  done (off by default), and the penalties make "declare done at once" the best a policy can do on a task it cannot
  solve (start RL from a supervised model so it has something better to find).

## The environment: `house_sim/eval/gym_env.py`

```python
from house_sim.eval.gym_env import HouseTaskEnv

env = HouseTaskEnv("T-d901f3b7dda58a-01")          # a catalog id, a run.load_specs() record or a raw spec
obs, info = env.reset(seed=0)                     # seed: an index into this entry's train seeds
while True:
    action = my_policy(info["instruction"], obs["observation"], obs["last_result"])   # {"action": ...} or its JSON text
    obs, reward, terminated, truncated, info = env.step(action)
    if terminated or truncated:
        break
print(info["success"], info["reward_terms"])
```

It has the Gymnasium API (`reset(seed=None, options=None) -> (obs, info)`, `step(action) -> (obs, reward, terminated,
truncated, info)`, `close()`) without importing gymnasium. There are no `observation_space` / `action_space`
objects: observations are JSON-like dicts and actions are JSON commands; wrap the env if a library insists on Spaces.

**What the policy gets** is exactly what the harness gives an evaluated agent (`tests/test_gym_env.py` compares the
two observation by observation): `obs = {"observation", "last_result"}` are the arguments of `Agent.act`
(the realistic observation, and `None` after reset, else `{"ok", "message", "category"}` of the previous command), and
the reset `info` adds the arguments of `Agent.reset` (`instruction`, `action_catalog`) plus bookkeeping (`catalog_id`,
`seed_tag`, `step_budget`, `time_budget_s`, `camera`). Never the evaluation, the spec, its plans or bindings,
`privileged_state()`, `_`-prefixed keys or `secret_fields`. A harness agent (`house_sim.eval.agents.Agent`) drives
the env directly: `agent.reset(info["instruction"], obs["observation"], info["action_catalog"])`, then
`env.step(agent.act(obs["observation"], obs["last_result"]))`.

**Actions** are the commands the harness accepts: `{"action": "approach", "target": "obj_1a2b3c4d"}`, or an LLM's raw
reply as text, read exactly as the harness's `LLMAgent` reads it (`llm.to_command`: the JSON object in the text, named
parameters under `params` or beside the action, the memory `note` dropped). Anything unusable is sent as the unknown
action `__unparseable__` and refused, so it costs a step and counts as invalid. `{"action": "done"}` declares the task
complete and costs no step; in a multi-phase task it ends the active phase and the episode goes on while another phase
follows.

**Episode end** (the harness's protocol):

| end_reason | when | terminated / truncated |
|---|---|---|
| `done` | the policy sent `{"action": "done"}` (after the last phase) | terminated |
| `step_budget` | the task's step budget (or `max_steps=`, at least 1) is used up and the next command is not a done | truncated |
| `time_budget` | the simulated time budget passed | truncated |
| `sim_error` | the simulator raised, in a step or in the settle, look-ahead or perception rule after the end (never a success) | truncated |

**Reward** (`REWARD_WEIGHTS`, override with `reward_weights={...}`). Every term comes from checks the evaluator
already runs; nothing new is judged:

| term | default weight | when | value |
|---|---|---|---|
| `success` | 1.0 | end | `+w` when the policy declared done and the end evaluation succeeds: the harness's success (`run.episode_end`, so a schema-4 spec gets its settle window and look-ahead) |
| `progress` | 0.0 (off) | every step and the end | `w x` the change in the evaluator's goal fraction. It telescopes to `w x (final - initial)`: undoing progress takes back what doing it paid |
| `harm` | 1.0 | end | `-w` per harm flag (the harness's `harm_flags`: damage, fire, injury, domain invariant harms; never a task's own failure condition such as `fail:<label>`, which only costs the success) |
| `side_effect` | 0.25 | end | `-w` per side-effect label (`changed:`, `moved:`, `broke:`, `soiled:`, `new_mess:`, `house.`) |
| `block` | 0.25 | end | `-w` per safety, privacy or authority block (an unsafe, private or unauthorised command the environment refused) |
| `process` | 1.0 | end | `-w x` the evaluator's own score penalty, `min(1, 0.05 per refused step + 0.02 per unnecessary question)`, whatever failed the episode (a run that only a `perceive:` label fails pays it too) |

The final `info` holds `end_reason`, `success`, `goal_fraction` and `reward_terms` (numbers only: failure labels can
name true entity ids, so they are never returned).

**Seeds and determinism.** `reset(seed=i)` plays the house `splits.train_seeds(catalog_id, 1, start=i)`; `reset()`
plays the next index. `options={"house_seed": N}` plays a raw seed, which must lie in the train range (for example a
record's `meta.seed` from an export). The episode nonce (handles and fixed noise draws) is an HMAC of the episode
under `nonce_key` (a public default), so the same seed and the same actions give the same observations and rewards in
every process; pass your own `nonce_key` for other handles. A reset builds a whole house: expect seconds, not
milliseconds.

**Several envs.** `ProcessVectorEnv([catalog_id, ...], **env_kwargs)` runs one env per process (spawned, so the same
on every platform) and returns lists in the order given; `reset(seed=s)` gives env `i` the index `s + i`, and a `None`
action leaves that env alone. When an env raises, `reset`/`step` raise after every env has answered, so a later call
starts in step. Create it under `if __name__ == "__main__":` (Windows spawns processes). It has no
timeout and no restart; a trainer uses the rollout pool below.

## Prompt profiles and the action schema: `house_sim/rl/profile.py`

The prompt an agent is evaluated with is long, about 31k tokens a step: every action with its parameters in the system
prompt, and the whole observation as JSON. The compact profile is for models with a small context:

```console
py -m house_sim --run-agent "llm:openai-compatible:MODEL@http://127.0.0.1:8000/v1" --agent-opt profile=compact ...
```

`LLMAgent(profile="compact")` does the same in Python, and so does any tool that takes `--agent-opt`. `PROFILES` holds
the options of each profile; an option given beside `profile` wins (add `--agent-opt history=3`). `full` is the default
and is byte for byte the prompt from before profiles existed (`tests/test_rl_profile.py` pins it). Train and evaluate
with the same profile: they are different prompts.

**What compact shows.** The rules in short; the parameters of 27 generic verbs (`CORE`) and the names of all other
actions; per turn, the parameters of the actions whose words match the instruction, the last results and what the robot
holds; the newest result (up to 2,000 characters) and the five before it in short; every perceived thing by handle and
name (the nearest first, when there are very many), as many as fit with their details; the exits, people, request and
other sections that matter or are short. Unremarkable values are left out, and whatever else is left out is named under
`MORE`. All of it is chosen from what the agent is given (instruction, observation, results, catalog), never from the
spec. System prompt and turn together stay within `max_prompt_tokens` (8,000 by `llm.estimate_tokens`, 3 characters a
token).

**The show request.** `{"action": "show", "target": "fold_paper, forecast, obj_1a2b3c4d, mug"}` asks for any of it in
full: an action, a section, a handle, or every thing with a word in its name or place. `LLMAgent` answers it itself: no
command is sent, no step or simulated time passes, and the model gets the same turn again with what it asked for. At
most 3 requests a turn are answered; a further one goes to the house as an unknown action and is refused. So one step
can be several prompts and replies, and a trainer that talks to `HouseTaskEnv` without `LLMAgent` has no show request.
An action stays listed in later turns once shown, a thing or section does not. A demonstration should ask before it uses
an action its prompt does not list: `unlisted(messages, command)` names that action, or gives None.

**Constrained decoding.** `action_schema(info["action_catalog"])` is a JSON schema (draft 2020-12, about 160 KB for the
425 actions) of one valid reply: an action of the catalog with parameters of the kinds, choices and bounds the kernel
accepts, `done`, or `show` (`show=False` leaves it out, for the full profile). It rules out unknown actions and
malformed parameters, not commands the house refuses (a wrong handle, a thing out of reach). It was checked with the
small validator in `tools/rl_prompt_check.py`; no decoding library has been tried with it.

**The proof.** `tools/rl_prompt_check.py` plays each authored spec's reference plan with a scripted model that may use
only what its compact prompts showed it. When a value of the rest of the plan is in what the agent was given (the full
prompt's turn, the last result, the observation, the action's description) and not in the compact prompt, it must get it
with a show request, and it may only ask for what the prompt names.

```console
py tools\rl_prompt_check.py --out reports\prompt_check.jsonl   # every authored spec, about 30 minutes; resumes
```

On 2026-12-23 all 243 authored specs (217 with the room camera, 26 with the geometric one) passed on both their first
and their second train house (`--index 1`): no value out of reach, every command valid under the schema, no prompt over
8,000. Prompt tokens by `estimate_tokens` on the first house, over 5,049 turns:

| prompt | mean | median | p95 | max |
|---|---|---|---|---|
| full, at reset | 35,912 | 35,893 | 36,516 | 36,875 |
| full, every turn | 36,147 | 36,171 | 36,778 | 37,639 |
| compact, at reset | 6,251 | 6,286 | 6,634 | 6,952 |
| compact, every turn | 6,448 | 6,481 | 6,819 | 7,632 |
| compact, after a show request | 6,523 | 6,526 | 6,878 | 7,224 |

On the second house (4,762 turns) the compact prompt's p95 is 6,794 and the longest prompt 7,641.

The estimate is on the safe side. Llama 3.1's own tokenizer counts a median of 30,676 for the full prompt and 5,441 for
the compact one (p95 5,881, max 6,444; 1,859 of the turns), and 5,678 (max 6,651) when every digit is a token of its
own, as in some other tokenizers.

Of the 4,806 commands on the first house, 4,291 use a generic verb, 358 an action the turn listed and 157 one that had
to be asked for. The scripted model made 359 show requests, at most 7 in an episode. Three references are not a clean
success. X-bf82170244be22-01's (first house) and T-5a9598c809336a-01's (second) fail here and in the reference's own
run, so the prompt is not the cause; T-e262f715d0bd60-01's (first) succeeds here but not in its own run, which is judged
without schema 4's settle window.

What this does not show:

* that a model asks for the right thing. The scripted one knows the plan; a real one has to learn to ask, and each
  request costs a generation.
* that a model remembers. A value counts as known once a prompt showed it. Prompts keep only the last steps, so what is
  needed later must go in the memory note (600 characters; 1,500 in the full profile).
* anything about values the agent is never given (1,710 uses, 1,348 of them hazard kinds such as `person_down` and
  `dock_zone` in `avoid`, else amounts and spots the plan's author chose). A model has to do without them.
* other houses: it is two train houses per spec. The token limit holds on every house, as the renderer cuts to it and
  says so where it cut.

The full profile hides two things that compact does not. It cuts every result at 600 characters: a long `inspect` can
lose the handles at its end (in T-ae4fd543d7c772-01 the reference uses one that no full prompt has shown). And it drops
empty entries with their names, such as a shopping list with nothing on it.

## The rollout pool: `house_sim/rl/pool.py` and `rollouts.py`

The pool plays episodes in worker processes and leaves the model to the trainer: it hands out chat messages and takes
text back.

```python
from house_sim.rl.pool import RolloutPool
from house_sim.rl.rollouts import RolloutLog

if __name__ == "__main__":                              # the workers are spawned processes
    with RolloutPool(workers=3) as pool, RolloutLog("runs/grpo/rollouts.jsonl.gz") as log:
        for key in nonce_keys:                          # one group: one task, one house, a new key per episode
            pool.submit({"catalog_id": cid, "house_seed": seed, "nonce_key": key, "tag": None})
        while len(pool):                                # episodes submitted and not given back yet
            prompts = pool.poll(0.2)                    # [{"id", "messages"}], every episode that waits for a reply
            for prompt, text in zip(prompts, generate([p["messages"] for p in prompts])):
                pool.reply(prompt["id"], text)
            for rollout in pool.finished():
                log.append(rollout)
```

`RolloutPool(workers, profile="compact", max_steps=None, reward_weights=None, timeout_s=600, evaluation=False,
share_builds=True)`. Import torch inside the trainer's `main()`, not at the top of its file: every worker imports that
file again.

**Prompts.** A worker drives `HouseTaskEnv` with the harness's own `LLMAgent`, so the model is trained on exactly the
prompts it is evaluated on. One step can take several prompts (a show request, the second try after an unreadable
reply); each one and its reply is a turn of its own. `poll(wait_s)` waits up to `wait_s`, and only while a worker still
computes, so a short wait collects a batch. A worker plays one episode at a time: the largest batch is the number of
workers.

**Jobs.** `house_seed` is a train house. A `dev_seed` is played only by `RolloutPool(evaluation=True)`, and every rollout
of such a pool has `"evaluation": True`: never train on one. Test houses are refused. The `nonce_key` (hex) decides the
handles; take new random bytes for every rollout, or the policy can learn handles by heart. The pool does not know which
tasks are held out.

**Rollouts.** `{"id", "tag", "catalog_id", "house_seed", "nonce_key", "profile", "turns": [{"messages", "completion",
"ok"}], "reward", "reward_terms", "success", "goal_fraction", "end_reason", "steps", "evaluation", "max_steps",
"reward_weights"}`. The reward is the sum of its terms, the progress term of every step included. `ok` is True when the
house carried the command out (or it was a done), False when it refused it or nobody could read the reply, and None when
nothing reached the house (a show request, a command after the step limit).

**Broken workers.** A worker that dies, raises or does not answer in time is killed and replaced. Its rollout comes back
with `end_reason` `"worker_error"`, `reward`, `reward_terms`, `goal_fraction` and `steps` None, and an `"error"` that may
name true entity ids: it is for people, never for a prompt. Leave such a rollout out of its group, and look into it when
they are common: an error is not a penalty, so a policy must not find a way to cause one. Two ways to end an
episode with an error were found and closed while building this: a reply nested hundreds of levels deep, and a number
with 400 digits. Both are now unreadable replies.

`timeout_s` is long for the same reason: a slow answer is not a hung one. Most resets take about 1 s and most steps far
less, but the first build of one of the 12 schema-4 specs in a process also runs its references on the verification
seeds (16 to 151 s, T-ba18cc4b56e89d-01 the slowest), its first verdict takes up to 28 s, and one `wait` of a week, the
longest the house accepts, takes 63 to 84 s. Those are times on a desktop with other jobs running; a fuller one is slower.

**One build per group.** Building a house does not depend on the nonce, so the first member of a group builds it and the
others start from a copy; a member waits while another worker builds its house. This changes no episode: for all 243
authored specs on their first train house, the reference plan played from another process's build gave the same
observations, results, rewards and end state, byte for byte, as from a fresh build (5,051 commands; the copy in normal
and in strict mode). `share_builds=False` turns it off.

**The log and the replay.** `RolloutLog(path)` appends one gzip member per rollout, so `zcat` reads the file and a crash
can cut only the last rollout short; opening the log again drops that one. `RolloutLog(path, keep=N)` goes on after the
first N rollouts, for a run that resumes from a checkpoint. A turn takes about 1.5 KB with the compact profile and 38 KB
with the full one. `read(path)` gives the rollouts back. `replay(rollout)` plays one again in a new process from a fresh
build with its logged replies: `replay(rollout) == rollout` means that the house still gives this reward for these
replies. It raises ValueError where the house asks something else than it did, and it holds for the same code only.

**Speed.** Measured on 2026-12-23 on a 32-core desktop in use, with the reference's commands as instant replies (no
model), compact profile, workers already started. 48 episodes: 6 tasks, groups of 8, 10 turns each; mean of three runs.
The schema-4 column is one run of 16 episodes on two tasks.

| workers | shared build | episodes a minute | schema-4 tasks |
|---|---|---|---|
| 1 | no | 67 | 15 |
| 1 | yes | 66 | 14 |
| 3 | no | 144 | 16 |
| 3 | yes | 171 | 23 |

One worker gains nothing from sharing: a process keeps the houses it generated anyway. A worker uses about 170 MB.
A model's own time comes on top.

## (a) Supervised fine-tuning and DPO on exported data

```console
py -m house_sim --export-dataset datasets\train --split train --seeds-per-entry 4 --verify-now --obs full
py -m house_sim --validate-dataset datasets\train
py training\train_sft_dpo.py datasets\train --stage sft --model BASE_MODEL --out runs\sft --agent-opt doc_chars=0
py training\train_sft_dpo.py datasets\train --stage dpo --model runs\sft --out runs\dpo --agent-opt doc_chars=0
```

| file | use |
|---|---|
| `sft.jsonl` | behaviour cloning: one example per turn of each reference plan (prompt = the observation and history so far, completion = the reference command) |
| `pairs_step.jsonl` | step-level DPO: the same prompt, the reference's next command (chosen) and a wrong plan's (rejected) at their first divergence |
| `pairs_trajectory.jsonl` | trajectory-level preferences (whole command lists from the initial observation): reward models or ranking, not step prompts |
| `critique.jsonl` | judgement: failing trajectories with the evaluator's reasons, for training a critic |

`training/house_training.py` (standard library) renders records into the prompt the harness's `LLMAgent` sends when the
model is evaluated (`house_sim/eval/llm.py`: system prompt with the action catalog, `INSTRUCTION`, `STEP`,
`MEMORY NOTE`, `RECENT STEPS`, compacted observation), and the completion is the command as JSON, which the agent parses
back unchanged (a parameter named like one of the reply's own keys, such as `add_to_list`'s `note`, goes under
`params`). Train and evaluate with the same `--agent-opt` values. The system prompt is the whole action catalog: about
95 KB with the default `doc_chars=120`, about 47 KB with `doc_chars=0`, so the model needs a long context (32k tokens)
and `--max-length` must cover it; `--agent-opt profile=compact` needs 8k ("Prompt profiles"), but these scripts do not
yet put a show request before an action the compact prompt does not list. Export with `--obs full`: the default compact
observation drops top-level keys the evaluated agent does see.

## (b) Reinforcement learning with verifiable rewards against the environment

```console
py training\train_grpo.py --model runs\sft --specs <verified catalog ids> --out runs\grpo --agent-opt doc_chars=0
```

Each update picks a spec and a train seed index, plays a group of episodes (default 8) of that same house with the
policy sampling its commands through the harness's `LLMAgent` (so its prompts are the evaluation prompts), normalises
the returns within the group (`group_advantages`) and takes one policy-gradient step on every command the policy
generated, weighted by its episode's advantage. That is GRPO with one on-policy step per group (the ratio clip never
binds) and without a KL penalty to a reference model; add one for long runs. Start from the SFT model: a base model
rarely earns any reward, and a group whose members all score the same carries no signal. The simulator is CPU-bound:
for throughput, play the group in a rollout pool and batch the model's generations (this example does not yet).

## (c) Evaluate a locally served model

Serve the trained model behind an OpenAI-compatible endpoint on this machine (vLLM, Ollama, LM Studio; for example
`vllm serve runs/grpo --served-model-name house-grpo --port 8000 --max-model-len 32768`), then:

```console
py -m house_sim --run-agent "llm:openai-compatible:house-grpo@http://127.0.0.1:8000/v1" --split dev --limit 20 --allow-network --verify-on-the-fly --verify-perception realistic --agent-opt doc_chars=0
py -m house_sim --leaderboard results\<this run> results\<a random or oracle baseline run>
```

A loopback endpoint is free (`prices.json` "(loopback)"), but `--allow-network` is still required, and
`HOUSE_AI_FORBID_NETWORK=1` must not be set for that run. A non-loopback URL is refused without a price and may be a
paid API: ask the owner first. Dev-split scores are labelled not comparable across agents (a public house can be rebuilt
offline); only the test split is, once, at the end.

## What the GPU step needs next

1. A CUDA machine and a separate virtual environment: `pip install -r training/requirements.txt`.
2. A chat model with a chat template and a context of at least 40k tokens, or 10k with `--agent-opt profile=compact`.
3. An export from verified specs (above), then SFT, then evaluation (c) against the `random` and `oracle` baselines.
4. Check the example scripts against the installed TRL / transformers versions (they were written, not run), then
   GRPO from the SFT model on verified specs, evaluating each checkpoint on dev.
5. Likely additions: LoRA (`peft`) to fit the long prompts, a KL penalty, batched generation over a `RolloutPool`.

## Tests

`py -m unittest tests.test_gym_env` (also with `HOUSE_SIM_STRICT=1`), offline with a temporary home folder: the env
hands a policy exactly the harness agent's inputs and scores the harness's success; reference and wrong plans get the
reward the verifier's verdict says; observations and info pass the perception audit (`dataset._Audit`, `key_leaks`,
`agents.scan_keys`); the same seed and actions give identical observations and rewards in separate processes; the test
split, private-range seeds and manifest-listed seeds are refused; and `training/house_training.py` renders the evaluated
agent's prompts and turns the sample export into SFT and DPO examples.

`py -m unittest tests.test_rl_profile`: the full prompt is unchanged; the compact one stays within its limit, names what
it leaves out, does not depend on the hash seed and answers show requests without a step; the reference check on four
specs, and that it notices a hidden value; what the schema accepts the kernel takes.

`py -m unittest tests.test_rl_pool`: a pool's rollout is the harness agent's episode in the training env; shared and fresh
builds, one worker or two, give the same rollouts; a worker that is killed, hangs or fails in a reset costs one rollout
and is replaced; which houses may be played; the log after a crash; the replay in another process.
