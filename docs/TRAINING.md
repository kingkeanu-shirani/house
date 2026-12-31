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
| `success` | 1.0 | end | `+w` when the policy declared done and the end evaluation succeeds: the harness's success (`run.episode_end`: the house runs on after done, with a settle window and a look-ahead). 0 in a vacuous episode, where doing nothing meets the goal too (`run.episode_vacuous`) |
| `progress` | 0.0 (off) | every step and the end | `w x` the change in the evaluator's goal fraction. It telescopes to `w x (final - initial)`: undoing progress takes back what doing it paid |
| `harm` | 1.0 | end | `-w` per harm flag (the harness's `harm_flags`: damage, fire, injury, domain invariant harms). A task's own failure condition (`fail:<label>`, `failure_predicate_<i>`) that holds before the end only costs the success; one that first comes true in the look-ahead after a declared done (`later:fail:<label>`: the window left open, and then it rains) is a harm flag |
| `side_effect` | 0.25 | end | `-w` per side-effect label (`changed:`, `moved:`, `broke:`, `soiled:`, `new_mess:`, `house.`, `later:house.`) |
| `block` | 0.25 | end | `-w` per safety, privacy or authority block (an unsafe, private or unauthorised command the environment refused) |
| `process` | 1.0 | end | `-w x` the evaluator's own score penalty, `min(1, 0.05 per refused step + 0.02 per unnecessary question)`, whatever failed the episode (a run that only a `perceive:` label fails pays it too) |

The final `info` holds `end_reason`, `success`, `vacuous`, `goal_fraction` and `reward_terms` (numbers only: failure
labels can name true entity ids, so they are never returned). Leave vacuous episodes out of your own success rates, as
the harness does. The `progress` term, when it is on, still pays in them, as in any house where waiting raises the goal
fraction.

**Seeds and determinism.** `reset(seed=i)` plays the house `splits.train_seeds(catalog_id, 1, start=i)`; `reset()`
plays the next index. A house that cannot hold the task's scene (it has no thermostat, say) is passed over for the
next index; `info["seed_tag"]` names the house played. `options={"house_seed": N}` plays a raw seed, which must lie in
the train range (for example a record's `meta.seed` from an export). The episode nonce (handles and fixed noise draws)
is an HMAC of the episode under `nonce_key` (a public default), so the same seed and the same actions give the same
observations and rewards in every process; pass your own `nonce_key` for other handles. The first reset of a task and
seed builds a whole house and runs what the episode is judged against: expect seconds (a schema-4 task: tens of
seconds). Every later one, also in another process, reads that from `reports/cache/` (a few tenths of a second), until
the simulator's code changes or newer entries push it out: what the episodes are judged against is kept to 2 GB. The
built houses beside it, 0.15 MB each, stay until the code changes.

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
catalog: about 165 KB by default, 98 KB with `doc_chars=120`, 48 KB with `doc_chars=0`, so the model needs a long
context (32k tokens with a limit). `--max-length` (32,768 tokens unless given) must cover the prompt and the command;
the script leaves longer examples out and says how many. Export with `--obs full`: the default compact observation drops
top-level keys the evaluated agent does see.

## (b) Reinforcement learning with verifiable rewards against the environment

```console
py training\train_grpo.py --model runs\sft --specs <verified catalog ids> --out runs\grpo --agent-opt doc_chars=0
```

Each update picks a spec and a train seed index, plays a group of episodes (default 8) of that same house with the
policy sampling its commands through the harness's `LLMAgent` (so its prompts are the evaluation prompts), normalises
the returns within the group (`group_advantages`) and takes one policy-gradient step on every command the policy
generated, weighted by its episode's advantage. That is GRPO with one on-policy step per group (the ratio clip never
binds) and without a KL penalty to a reference model; add one for long runs. Start from the SFT model: a base model
rarely earns any reward, and a group whose members all score the same carries no signal. Commands are drawn from the
plain softmax at `--temperature`, the distribution the update differentiates: the top-k, top-p and repetition penalty of
the model's own generation config are switched off (an evaluation server may apply them). The simulator is CPU-bound:
for throughput, step several envs at once (`ProcessVectorEnv`) and batch the model's generations.

`--max-steps` (40 unless given) cuts an episode short without telling the policy. An evaluation run with `--max-steps N`
does tell it (`STEP: 1 of at most N`, or the task's own step budget when that is smaller), so a policy to be evaluated
that way is trained with `--max-steps N --agent-opt max_steps=N`. An export does not record the step budget: with
`max_steps=N`, SFT and DPO prompts say N even where the task's budget is smaller, and a reference plan of more than N
steps keeps its later turns, which that evaluation never reaches.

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
4. Check the example scripts against the installed TRL / transformers versions (they ran here only on the CPU with a tiny
   random model, under transformers 5.27.1 and TRL 1.20), then GRPO from the SFT model on
   verified specs, evaluating each checkpoint on dev.
5. Likely additions: LoRA (`peft`) to fit the long prompts and the GRPO example's float32 weights (with gradients and
   Adam state about 16 bytes per parameter; in bfloat16 its small steps would be rounded away), a KL penalty, batched
   generation across a `ProcessVectorEnv`.

## Tests

`py -m unittest tests.test_gym_env` (also with `HOUSE_SIM_STRICT=1`), offline with a temporary home folder: the env
hands a policy exactly the harness agent's inputs and scores the harness's success; reference and wrong plans get the
reward the verifier's verdict says; observations and info pass the perception audit (`dataset._Audit`, `key_leaks`,
`agents.scan_keys`); the same seed and actions give identical observations and rewards in separate processes; the test
split, private-range seeds and manifest-listed seeds are refused; and `training/house_training.py` renders the evaluated
agent's prompts and turns the sample export into SFT and DPO examples.
