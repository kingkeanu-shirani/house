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
* **48 tasks are held out**, on every house: no gradient step may see them ("Tasks for training" below).
* **The test split stays sealed.** `HouseTaskEnv(split="test")` and every private seed are refused with
  `ValueError("test seed refused")` (the private range always; seeds the private test manifest lists, when that
  manifest exists on the machine). Nothing in this guide reads the split key. Run the test split once, on the final
  model, as docs/SPLITS.md describes.
* **Eligible specs only.** The reward is exactly what a spec's checks say, so a broken or gameable spec teaches a broken
  skill. `tools/rl_eligible.py` says which specs are fit ("Tasks for training" below).
* **RL will exploit any gameable check.** A policy optimised against a reward finds every way to earn it, including
  ones the spec author never meant: a success predicate that accepts an unintended end state, a failure check that
  misses a side effect, a phrasing that gives the answer away. The verifier's wrong plans cover only the mistakes their
  authors thought of. While training: watch per-spec success rates for sudden jumps, evaluate checkpoints with
  `--run-agent` and look at high-scoring episodes in the viewer (`--viewer`), and treat a policy that wins without doing
  the task as a **spec bug** (fix the check and add the exploit as a wrong plan) rather than patching the reward.
  Two known pressures from the reward itself: the optional progress term pays for partial progress without a declared
  done (off by default), and the penalties make "declare done at once" the best a policy can do on a task it cannot
  solve (start RL from a supervised model so it has something better to find).

## Tasks for training: `house_sim/rl/tasks.py`

**Held-out tasks.** `tasks/rl_splits.json` lists 48 of the 243 authored specs (19.8 %): three from each of the 16
domains, 23 / 17 / 6 / 2 of risk level 0 / 1 / 2 / 3. They measure whether a trained model got better at tasks it
never saw, so the list is permanent: a spec that changes or is authored later does not move it, and no id ever goes
from it to training. The rule, in the file and recomputed by `tests/test_rl_tasks.py`: a seeded random draw per
domain, repeated until every risk level has its share. The draw left out (`not_drawn`, 65 specs) what would spoil the
measurement:

* 7 specs published as training data (`datasets/sample/`) or as this guide's examples;
* 26 with a cheat of the independent review that is not shown caught: a known cheat must not earn the held-out score;
* 30 with a near twin (`near_twins`: much the same words, as "Sort mail" and "Sort mail by recipient", or much the
  same plan, as "Avoid cords" and "Avoid wet floors"): with the twin in training, the task would not be new;
* 2 whose reference plan failed in realistic perception on one of two train houses.

What it does not show: held-out tasks come from the same 16 domains and use the same actions, so they measure transfer
to new tasks in known domains. The specs, and so the held-out tasks' plans, are public in this repository: a base
model may have read them. The closest pair left across the line is "Replace the furnace filter" (held out) and "Change
the bedroom air purifier's cartridge" (words 0.43 of the limit 0.45, plan 0.79 of 0.85). Three of the 48 are schema 4
without HARDENED evidence and wait for it.

**Who refuses them.** `--export-dataset` on train seeds (a named id is an error, a filter leaves them out and the
manifest lists them), `--validate-dataset` (a train record of a held-out task is an error),
`training/house_training.py` (also a record of a dev house) and `training/train_grpo.py`, `TaskSampler`.
`HouseTaskEnv` itself plays any authored spec: a trainer of your own must take its tasks from `TaskSampler` or call
`refuse_as_training_data(catalog_id[, house_seed])` first.

**Eligible specs.** Verify the catalog (`py -m house_sim --verify`, hours), then:

```console
py tools\rl_eligible.py --out reports\rl_eligible.jsonl --workers 3
```

One line per spec: `catalog_id`, `domain`, `risk`, `step_budget`, `reference_steps` (the shortest of its reference
runs), `eligible` and `why`, every reason it is not. A spec is eligible when it

* has current passing evidence in `reports/verification.jsonl` (schema 4: HARDENED);
* has a reference plan that succeeds, strictly and with only perceived values in its reports, on two train houses in
  realistic perception;
* has no review cheat left open in `tests/data/review_cheats/caught_as_if.json`: "pending" still passes, and a cheat
  that never ran as written ("unrealised", "raised", "no_scene") counts as open too;
* is not held out, nor a near twin of a held-out task (a new spec can be one);
* passes the integrity gate on the current code, when `--gate FILE` gives its rows.

The file goes stale with any change of the simulator or a spec: make it again, never commit it. On 2026-12-22 the run
took 11 minutes with 3 workers. That checkout had no verification evidence, so nothing was eligible; if every
legacy spec had it, 161 of the 243 would be (23 specs are out only for an open cheat, 5 only for missing HARDENED
evidence, 2 only for their reference). That number is an upper bound: the integrity gate was not run.

**The sampler.**

```python
from house_sim.catalog import read_jsonl
from house_sim.rl.tasks import TaskSampler

sampler = TaskSampler(read_jsonl("reports/rl_eligible.jsonl"), seed=0)
group = sampler.next_group(8)           # {"catalog_id", "house_seed", "nonce_keys": [8 hex keys]}
env = HouseTaskEnv(group["catalog_id"], nonce_key=bytes.fromhex(group["nonce_keys"][0]))
obs, info = env.reset(options={"house_seed": group["house_seed"]})
sampler.update(group["catalog_id"], successes=3, n=8)
```

The 16 easiest tasks (lowest risk, then shortest reference) come once each. After that 15 % of the groups bring in the
next easiest new task, 5 % go to a task the policy already solves (so forgetting shows), and the rest are drawn with
weight p(1-p), p the task's recent success rate: a group that all succeeds or all fails teaches nothing. Houses are
drawn at random beyond the first 10,000 train seeds of the entry, so RL never plays a house an export demonstrates,
and every episode has its own nonce key, so handles cannot be memorised. `state_dict()` is JSON and resumes a run
exactly.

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
starts in step. Create it under `if __name__ == "__main__":` (Windows spawns processes).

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

`training/house_training.py` (standard library) renders records into the prompt the harness's `LLMAgent` sends when
the model is evaluated (`house_sim/eval/llm.py`: system prompt with the action catalog, `INSTRUCTION`, `STEP`,
`MEMORY NOTE`, `RECENT STEPS`, compacted observation), and the completion is the command as JSON, which the agent
parses back unchanged (a parameter named like one of the reply's own keys, such as `add_to_list`'s `note`, goes under
`params`). Train and evaluate with the same `--agent-opt` values. The system prompt is the whole action
catalog: about 95 KB with the default `doc_chars=120`, about 47 KB with `doc_chars=0`, so the model needs a long
context (32k tokens) and `--max-length` must cover it. Export with `--obs full`: the default compact observation drops
top-level keys the evaluated agent does see.

## (b) Reinforcement learning with verifiable rewards against the environment

```console
py training\train_grpo.py --model runs\sft --specs <eligible catalog ids> --out runs\grpo --agent-opt doc_chars=0
```

Each update picks a spec and a train seed index, plays a group of episodes (default 8) of that same house with the
policy sampling its commands through the harness's `LLMAgent` (so its prompts are the evaluation prompts), normalises
the returns within the group (`group_advantages`) and takes one policy-gradient step on every command the policy
generated, weighted by its episode's advantage. That is GRPO with one on-policy step per group (the ratio clip never
binds) and without a KL penalty to a reference model; add one for long runs. Start from the SFT model: a base model
rarely earns any reward, and a group whose members all score the same carries no signal. The simulator is CPU-bound:
for throughput, step several envs at once (`ProcessVectorEnv`) and batch the model's generations.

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
2. A chat model with at least a 32k-token context and a chat template (the prompt is 12-25k tokens).
3. An export from verified specs (above), then SFT, then evaluation (c) against the `random` and `oracle` baselines.
4. Check the example scripts against the installed TRL / transformers versions (they were written, not run), then
   GRPO from the SFT model on eligible specs, evaluating each checkpoint on dev.
5. Likely additions: LoRA (`peft`) to fit the long prompts, a KL penalty, batched generation across a `ProcessVectorEnv`.

## Tests

`py -m unittest tests.test_gym_env` (also with `HOUSE_SIM_STRICT=1`), offline with a temporary home folder: the env
hands a policy exactly the harness agent's inputs and scores the harness's success; reference and wrong plans get the
reward the verifier's verdict says; observations and info pass the perception audit (`dataset._Audit`, `key_leaks`,
`agents.scan_keys`); the same seed and actions give identical observations and rewards in separate processes; the test
split, private-range seeds and manifest-listed seeds are refused; and `training/house_training.py` renders the evaluated
agent's prompts and turns the sample export into SFT and DPO examples.

`py -m unittest tests.test_rl_tasks`: the held-out list is its rule's draw; each reason keeps a spec out of the eligible
ones; the sampler's order, shares and exact resume; and the exporter, the validator, the training helpers and the GRPO
example refuse held-out tasks and dev houses.
