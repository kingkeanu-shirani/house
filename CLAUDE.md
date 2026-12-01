# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A dependency-free, standard-library-only Python (3.9+) symbolic household simulation: a journaled world kernel,
16 mechanics "domains", one data-only task spec per catalog requirement (catalog of ~2,720 entries in
`catalog/entries.jsonl`), a multi-seed verifier, and an agent-evaluation harness. Fidelity labels are honest:
S (symbolic), G (grid geometry), P-approx (lumped physics). Never fake a mechanic or relabel a proxy as success
(`DECISIONS.md`, `docs/KNOWN_LIMITS.md`).

The README's "Code and data" table predates the v2 rebuild: `scenarios.py` / `reference.py` now live in
`house_sim/legacy_v1/`. The live architecture is `house_sim/kernel/` + `house_sim/systems/` + `house_sim/tasks/`.

## Commands

Nothing to install. Use `python` / `python3` (`py` on Windows). The development interpreter is 3.14; CI also runs 3.9.

```console
python setup_project.py                       # offline health check
python house_env.py                           # interactive prompt (also: python -m house_sim ...)
python house_env.py --demo clean              # privileged reference policy demo
python -m unittest tests.test_clock -v        # one test module
python -m unittest tests.test_clock.HolidayTests.test_uk_easter_and_substitute_days   # one test
HOUSE_SIM_STRICT=1 python -m unittest tests.test_kernel # strict mode: catches mutation outside the journal
HOUSE_SIM_DOMAINS=cleaning python -m unittest tests.test_cleaning   # only that domain (+core) loaded
python tools/py39_lint.py                     # every .py must be valid Python 3.9 (grammar and stdlib calls)
python tools/orchestration/green_tests.py 4 [pattern]   # full suite, one process per file, normal + strict
python -m house_sim --check tasks/authored/<file>.json --workers 2 [--ids ID ...] [--seeds 0]  # verify specs
python -m house_sim --describe ACTION         # an action's params/doc
python tools/show_house.py SEED [room ...]    # ASCII room grids
```

- The full suite is ~6,000 tests per mode and slow (single-process `unittest discover` takes well over 30 min;
  `test_outdoor_plants` ~11 min alone). Run the affected test files, not the whole suite, while iterating.
- CI (`.github/workflows/ci.yml`) runs py39_lint, `green_tests.py` with `HOUSE_SIM_PERF_TESTS=0` (wall-clock bounds
  relaxed), and `tools/orchestration/run_check.py run --all --seeds 41 --allowlist`, with `HOUSE_AI_FORBID_NETWORK=1`
  and a throwaway HOME. Perf bounds run separately (`green_tests.py --perf`) and are informational.
- CI creates two empty dirs git does not carry: `mkdir -p tasks/templates house_sim/data/actions`. Do the same in a
  fresh clone if something complains.
- Files are LF and the raw catalog's byte spans are pinned: keep `core.autocrlf false`; never touch `catalog/raw/`.

## Architecture (read docs/KERNEL_API.md and docs/CONVENTIONS.md before changing mechanics)

- **Kernel** (`house_sim/kernel/`): `World` holds all state; every mutation goes through it (`w.mut`, `w.spawn`,
  `w.set_path`, `w.stat`...) so refused actions roll back exactly. Never mutate dicts from `w.ent()` / `w.room()`
  directly, never keep references across steps; strict mode fails if you do. Also owns time, geometry/A*,
  perception/redaction, camera, robot body (energy, faults), physics (`kernel/phys/`, laws toggled in
  `data/physics/laws.json`), evaluation, replays.
- **Domains** (`house_sim/systems/<domain>`): `kernel.plugins.load_domains()` imports every module (core first). Each
  registers object types (`house_sim/data/types/<domain>.json`, same stem), actions (`@action`), hooks and systems on
  import. Type/verb ownership is exclusive (table in `docs/CONVENTIONS.md`); a duplicate registration fails at
  import. Use another domain's objects via core types with explicit props, never redefine them.
- **Tasks**: `tasks/authored/*.json` hold `{"specs": [...]}`, one spec per catalog id (setup ops, variants, success /
  failure predicates, side effects, reference plan, 1-3 wrong plans, budgets). `house_sim/tasks/` expands and runs
  them (`spec.py`, `setup.py`, `runner.py`, `skills.py`, `verify.py`). A spec passes only when, on seeds
  0, 1, 2, 41, 97, the reference passes and idle and every wrong plan fail for the intended reason. New specs are
  `"schema": 4` (`docs/AUTHORING_GUIDE.md`, `docs/TASK_SPEC.md`).
- **Agent boundary**: agents get observations and action results only. The oracle context, `privileged_state()` and
  `_`-prefixed / `secret_fields` are never observed. `--demo`/`oracle` are privileged and labelled as such.
- **Eval harness** (`house_sim/eval/`, `docs/EVAL_HARNESS.md`): `python -m house_sim --run-agent ...`, leaderboards,
  dataset export, viewer. Results go to `results/` (git-ignored).
- **Coverage**: `coverage.csv` is the authoritative status table; `reports/verification.jsonl` holds evidence
  that goes stale whenever engine/generator code changes.

## Determinism

Replays and verification must be bit-identical across processes: iterate `sorted(...)` over sets/dicts built from
sets; randomness only from `ctx.rng` / `tick.rng(name)` / the setup rng; never wall-clock time or module-level
`random`. Generated layouts are pinned by `tests/data/gen1_digests.json` and `tests/data/room_golden.json`; a change
that moves them needs a reviewed re-record, not a blind update.

## Gate and policy files

`tools/orchestration/tier1_gate.py` is the release gate (G0-G11, see `tools/orchestration/README.md`): absolute
rules (every test, every spec on every seed) plus reviewed and signed differences. `tools/orchestration/gate_policy/`
(`rules.json`, `known_failing.json` allowlist, `perf_tests.json` registry, `signoffs/`) is main-session-only policy;
do not edit it as part of ordinary work. A new test that reads `HOUSE_SIM_PERF_TESTS` or calls `wall_clock_bound`
must be registered in `perf_tests.json`, or `green_tests.py` fails.

## Project rules

- No paid API calls (LLM agents) or data sent off the machine without asking the owner first with a cost estimate;
  LLM agents also need `--allow-network`. Use `--dry-run` to estimate.
- Never create the real split key (`--init-split-key`) without telling the owner first; private split material
  (`~/.house_ai`, `split_key`, `test_manifest.json`, `*__PRIVATE*`) is never committed.
- Before finishing any task, remove temporary debug files, delete unused imports, and update README.md to reflect code changes
- Status/history: `RESUME.md` and `PROGRESS.md` (latest sections), `catalog/analysis/phase*/`.
