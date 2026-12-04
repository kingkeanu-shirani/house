# House AI — Python-only symbolic prototype

A runnable environment for practicing household decisions, with a catalog of
2,720 requirements, guarded actions, independent goal checks and replayable tests.
It runs entirely on Python's standard library. No GPU, Isaac Lab or API key is used
(the optional real LLM agents need a provider key).

**This is a partial implementation of the attached large build brief.**
Every catalog entry is recorded; only the entries with verified executable
scenarios are marked DONE by `python -m house_sim --verify` (in the generated
`coverage.csv`). Each implemented scenario carries a
fidelity label: S (symbolic), G (grid geometry) or P-approx (lumped physical
approximations). This is not a trained LLM, a physics simulator, or evidence
that a robot can perform these chores in a real home. See `docs/KNOWN_LIMITS.md`
for the measured coverage (section 1) and the missing capabilities.

## Start on Windows

1. Install Python 3.9 or newer, enabling **Add Python to PATH**.
2. Get the code: clone the repository, or download its ZIP and extract all of it.
   Open the folder that contains `house_env.py`; keep `house_sim`, `catalog`,
   `tasks` and the other folders beside that file.
3. Click File Explorer's address bar, type `cmd`, and press Enter.
4. Run:

```console
py setup_project.py
py house_env.py
```

Setup is an offline health check; there are no runtime packages to install.
If `py` is unavailable, use `python`. On macOS/Linux use `python3`.
VS Code is optional. This expanded version needs the whole extracted folder,
not just its small `house_env.py` launcher.

At the prompt, enter `look`, use an exit it lists (such as `move kitchen_1`), or type `help`.
IDs identify objects; labels such as “cup” can refer to more than one object.

## Try it working automatically

```console
py house_env.py --rooms 20 --floors 3 --seed 42 --agent
```

The **scripted search baseline** explores using observations, finds the cup,
and puts it in the sink. It does not receive the hidden map or object locations.
This demonstrates the environment/agent boundary, not learned reasoning.
`--rooms` and `--floors` use the legacy abstract layout; the evaluation harness
below (`python -m house_sim --run-agent ...`) is the current route.

```console
py house_env.py --demo T-ce25a2474ffb3d-01
py house_env.py --demo A-8910a09f802fbf-01
py house_env.py --demo X-d734ea3e299b16-01
py house_env.py --list-tasks
```

`--demo ID` runs a catalog entry's **privileged scripted reference plan** and prints
its evaluation. The three above carry a fragile cup to another table, keep a standing
order to close the windows once it starts raining, and smother a stovetop grease fire.
This is deliberately separate from the observation-only search agent. `--task ID`
opens the same scenario for you to solve manually; both also take an entry's exact
title. `--list-tasks` counts the entries per authoring status and section.

## Layouts, saves and replays

```console
py house_env.py --rooms 20 --floors 3 --seed 42
py house_env.py --rooms 8 --outdoors --export my_house.json
py house_env.py --house my_house.json
py house_env.py --demo T-ce25a2474ffb3d-01 --replay-out cup_replay.json
py house_env.py --replay cup_replay.json
```

`--export` refuses to overwrite a file. A layout export is an initial world;
`save state.json` inside the prompt saves the current household, memories, event
state and undo history. Reload with `py house_env.py --load-state state.json`.
`--save-state FILE` and `--replay-out FILE` also work with headless execution.

## Tests and coverage

```console
py tools/py39_lint.py
py tools/green_tests.py 4
py tools/green_tests.py 4 "slow_*.py"
py -m unittest tests.test_clock -v
py house_env.py --verify
py tools/report.py
py house_env.py --demo
```

`tools/green_tests.py N` runs every `tests/test_*.py` in its own process, normally
and with `HOUSE_SIM_STRICT=1`, N at a time. `--modes normal` (or
`--modes strict`) runs one mode, as each of CI's unit-suite legs does. The
`"slow_*.py"` line runs the slow set (`tests/slow_*.py`: tests too slow for that run,
such as a full-level verification or a multi-day wait), which CI runs in a job of
its own (`docs/CONVENTIONS.md` section 9).
Each run writes `results/green_tests.json` and replaces the last one; add
`--json FILE` to keep both. Run single files while you work, as in the `unittest`
line above.

The full audit (`--verify`) takes a quarter of an hour or more (17 minutes on a busy
machine) and checkpoints every 100 entries. It runs reference, idle and wrong-action
policies on seeds 0, 1, 2, 41 and 97 for every implemented catalog entry and writes
`reports/verification.jsonl`, `coverage.csv` (the status table) and the coverage
report; `tools/report.py` rebuilds `coverage.csv`, `reports/COVERAGE.md` and
`reports/coverage_summary.json` from the evidence already there. These are generated,
git-ignored files: a fresh clone has none (`reports/README.md`). Editing engine or
generator code makes the evidence stale; rerun `--verify`. Run `--demo` after
`--verify`: it replays one DONE entry per catalog section on the held-out seed 701
and rewrites `demos/` for every section. The five demos in `demos/replays/` are a
sample (`demos/manifest.json`). `tasks/specs.jsonl` keeps conservative registration
statuses from compilation; the coverage report upgrades a candidate only when
current evidence passes.
When `--verify` or `tools/report.py` writes `coverage.csv`, its `evidence` column
marks each row current, code-changed, spec-changed, missing or failing; a schema-4
spec is DONE only with a HARDENED verdict and PENDING while it waits for the split
key's private stages or an accepted review. CI's spec sample (`tools/run_check.py
run --all --seeds 41`) holds a schema-4 spec to the legacy bar on that seed (gates
G1 and G2: the reference passes, idle and every wrong plan fail for their expected
label); passing it does not make the spec DONE.

## Evaluate an agent

The evaluation tools (`house_sim/eval/`) run agents on catalog tasks in **realistic perception** (opaque handles,
inspect/read/measure; `docs/PERCEPTION.md`), score them, rank them and export data. Everything below is offline.

```console
py -m house_sim --run-agent oracle --split dev --ids T-089c40fb507289-01 T-6af2ea41755bbe-01 --verify-on-the-fly
py -m house_sim --run-agent random --split dev --ids T-089c40fb507289-01 T-6af2ea41755bbe-01 --verify-on-the-fly --agent-opt seed=7
py -m house_sim --leaderboard results\<oracle_run_id> results\<random_run_id>
py -m house_sim --verify-submission results\<random_run_id>
py -m house_sim --viewer results\<random_run_id>\episodes.jsonl#0
```

* **Agents**: `random`, `search` (toy fetch baseline), `oracle` (privileged: replays the spec's reference plan;
  labelled in every result), `mock` (canned LLM responses, for tests), `llm:anthropic:<model>` and
  `llm:openai-compatible:<model>@<base_url>`. Your own agent subclasses `house_sim.eval.agents.Agent`
  (`reset(instruction, observation, action_catalog)`, `act(observation, last_result)`; see `docs/EVAL_HARNESS.md`).
* **`--verify-on-the-fly`** checks the selected task specs on the dev seeds before running them. Without it only
  specs with current evidence in `reports/verification.jsonl` run, and that evidence goes stale whenever simulator
  code changes. A fresh clone has no evidence: pass `--verify-on-the-fly` or run `--verify` first.
  `--allow-unverified` runs specs unverified (labelled as such).
* **Results** go to `results/<run_id>/`: `run.json`, `episodes.jsonl`, `logs/` (enough to re-score by replay),
  `replays/` (1-3 MB per episode; add `--no-replays` for large runs). `--leaderboard` writes
  `reports/leaderboard.md/.csv/.json/.html` (local, git-ignored) with 95% bootstrap intervals and a failure taxonomy;
  `--verify-submission` replays every logged command and rejects any score that does not match.
* **Parallel runs**: `--workers N` runs N episodes at once, each in its own process (cap 61). Given the same episode
  nonces the records match a one-worker run except `wall_s` (`docs/EVAL_HARNESS.md`).
* **Splits**: `train` (unlimited public seeds), `dev` (seeds 0, 1, 2, 41, 97) and a hidden `test` split:
  `py -m house_sim --init-split-key`, then `py -m house_sim --build-test-manifest --verify` (verifies the hidden
  seeds; writes the private manifest under `%USERPROFILE%\.house_ai` and the public `reports/test_commitment.json`),
  `py -m house_sim --verify-commitment`, then `--run-agent ... --split test`. Test results never contain raw seeds.
* **Viewer**: `--viewer` writes one self-contained offline HTML page per episode (floor plan, room view, timeline,
  oracle and perceived views).
* **Dataset**: `py -m house_sim --export-dataset OUT_DIR --verify-now --seeds-per-entry 1` exports SFT
  trajectories, preference pairs and critiques from verified specs (train seeds only, test seeds refused);
  `py -m house_sim --validate-dataset datasets\sample` checks one (schema, leaks, duplicates).
* **Training**: `house_sim/eval/gym_env.py` is a Gymnasium-style environment (train seeds only, rewards from the
  specs' own checks) for reinforcement learning; `docs/TRAINING.md` covers fine-tuning on the export, RL against the
  environment and evaluating a locally served model, with example trainers in `training/`.
* **LLM agents** cost money and are never called unless you pass `--allow-network` with the provider's key in the
  environment (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`); keys go only in headers, only over https or plain http to
  a loopback gateway, and no LLM request follows a redirect. Base URLs and model names must be plain, or the run
  stops before it writes anything, with a message that names the input and the rule but never its value:
  * a base URL is `http(s)://host[:port]/path`, in lower case, with no `user:password@`, no `#fragment`, no `%`,
    no space or non-ASCII character, and no query but a single `?api-version=<version>`. A key in the URL
    (`https://user:key@host/v1`, `?api-key=...`) goes in the key variable instead. A plain path or model name is
    sent and recorded as given (the results folder is named after it), so never type a key there; one that holds
    the value of a key variable is refused;
  * a model name is 1 to 128 letters, digits and `. _ : / -` (so not `claude-3-5-sonnet@20240620`).

  The key variables and proxy user names and passwords are replaced by `REDACTED` wherever HOUSE writes or prints,
  as typed, JSON-escaped (as Python, Go and .NET write it), percent-encoded and (for a proxy) in base64. A value
  under 8 characters, or only part of a key, is not replaced. `extra_body` is sent as given and recorded by its
  keys only; its values are replaced in error text, not in model answers, so keep keys out of it. A command-line
  error never repeats the arguments it rejects. `run.json` records `--agent-opt` values HOUSE knows only when they
  are plain values, other options by name (see "Safety rails" in `docs/EVAL_HARNESS.md`). Estimate first; this
  makes no calls:
  `py -m house_sim --run-agent llm:anthropic:claude-opus-5-5 --split dev --dry-run --verify-on-the-fly`.
  The prices in `house_sim/eval/prices.json` must be checked against the provider's current price list.

Details: `docs/EVAL_HARNESS.md`, `docs/SPLITS.md`, `docs/DATASET.md`, `docs/VIEWER.md` and the interfaces in
`docs/EVAL_CONTRACTS.md`.

## Code and data

| Location | Purpose |
|---|---|
| `house_env.py` | Simple launcher and compatible public imports |
| `house_sim/kernel/` | The world kernel: journaled state, actions, time, geometry, perception, camera, robot body, physics, evaluation and replays; `util.py` holds the small pure helpers several domains share (`docs/KERNEL_API.md`) |
| `house_sim/systems/` | The 16 mechanics domains (cleaning, food, climate, ...): their object types, actions and systems (`docs/CONVENTIONS.md`, `docs/DOMAINS.md`) |
| `house_sim/tasks/` | Task specs: expansion, setup, the plan runner and the multi-seed verifier (`docs/TASK_SPEC.md`) |
| `house_sim/generator/` | Procedural houses and households (`docs/GENERATOR.md`) |
| `house_sim/eval/` | Agent evaluation: runs, scoring, leaderboards, splits, dataset export and the viewer (`docs/EVAL_HARNESS.md`) |
| `house_sim/data/` | Declarative data: object types, physics laws, generator tables, vocabulary, speech and verification settings |
| `house_sim/cli.py`, `audit.py`, `compiler.py`, `catalog.py` | Command line; the `--verify` audit, coverage report and section demos; merging the specs into `tasks/specs.jsonl`; parsing the catalog |
| `house_sim/engine.py`, `predicates.py` | Old import paths for the kernel's `HouseEnv` and predicate language |
| `house_sim/world.py`, `agent.py`, `language.py` | Abstract `--rooms` layouts, the observation-only search baseline and the small command grammar |
| `catalog/raw/` | Unchanged supplied inputs |
| `catalog/entries.jsonl` | Stable IDs, verbatim source text and byte spans |
| `catalog/records/` | Per-entry analysis records, seed features and field census read by the spec lint and verifier |
| `catalog/review/` | Review sessions, exemptions and the notes on the check logs |
| `tasks/` | Authored task specs (`tasks/authored/`), the compiled `specs.jsonl`, family mapping and first-prototype example bundles, kept as history (the current loader rejects them) |
| `reports/` | Generated coverage, verification and leaderboard output (git-ignored; `reports/README.md`) |
| `demos/` | Five sample section demos (replays) and their manifest |
| `datasets/sample/` | A small exported dataset (a test fixture; `docs/DATASET.md`) |
| `tests/` | The unit tests; `tests/data/` holds pinned digests and goldens, the perf registry and the allowlist |
| `docs/` | Kernel API and conventions (read before changing mechanics), task schema and authoring, perception, physics, safety, evaluation, known limits; `ARCHITECTURE.md` and `EXTENDING.md` describe the first prototype |
| `tools/` | Command-line tools, including the CI runners (`green_tests.py`, `run_check.py`) and the Python 3.9 lint |

Optional installation into an existing Python environment with pip/setuptools:

```console
python -m pip install . --no-deps --no-build-isolation
house-ai --demo T-ce25a2474ffb3d-01
```

Running directly from the extracted folder needs neither pip nor setuptools.

## License

Apache License 2.0: see [`LICENSE`](LICENSE).
