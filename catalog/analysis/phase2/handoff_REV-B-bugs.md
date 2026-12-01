# Handoff: review of run B, correctness lens (REV-B-bugs)

The structured result is `catalog/analysis/phase2/review_B_bugs.json`: 7 findings (B-bugs-1 .. B-bugs-7), 1 high,
3 medium and 3 low. Each names the package whose files must change and gives a repro I ran. This was a read-only
review: no project file was edited except these two (but see "Stray file" below). Every repro script and its output
is in the scratch folder
`C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_REV-B-bugs/` (`<scratch>`
in the JSON). `head_tree/` there is `git archive bc1dc72 house_sim tools tasks tests`, the A side of the A/B runs.

## Findings by owner

| id | owner | severity | what |
|---|---|---|---|
| B-bugs-1 | WP10 | high | The harness builds a schema-4 episode's task without the verifier's allowances (`reference_resources`, `reference_open_s`) or its triggered look-ahead. Replayed as the agent, the preheat reference fails `house.waste:energy` (0.91 kWh against the 0.2 kWh floor) where the verifier passes it. The fridge spec's 21,600 s look-ahead is 0 s in the harness, so delayed harms are missed (`harness_allowances.py`, `harness_lookahead.py`) |
| B-bugs-2 | WP10 | medium | `run.idle_key` holds no domain set or outcome switches (no `runcache.environment()`). A `HOUSE_SIM_DOMAINS=core` idle rollout and a full one share the key, and the on-disk `reports/cache/idle/` copy is reused (`idle_key_domains.py`) |
| B-bugs-3 | WP10 | medium | `components.json` classes every `systems/<d>/hardening.py` (82 derived fields, the mess measures, hazard zones) as simulation, so a change of judgment there is carried by an unchanged replay digest. Same defect as B-spec-5, with an independent repro (`evidence_derived.py`) |
| B-bugs-4 | WP10 | medium | `harden_audit.as_if` copies the drafted envelope to the spec level, with placeholders that only one variant binds. The R0 as-if spec does not build for 17 specs ("Unbound variable") plus 1 (a malformed drafted `consume`). The audit reports them as FAIL (score 6 / 18) with empty `reference_failures` (`asif_unbound.py`, `harden_audit.py --ids ...`) |
| B-bugs-5 | WP10 | low | `question_missing:`, `question_forbidden:` and `too_many_questions` count as harm flags in run.py and leaderboard.py. This was already so at bc1dc72; run B rewrote the prefixes and left these out |
| B-bugs-6 | WP-D_mechanisms | low | Unlisted legacy outcome change: the `mechanisms.trapped:` / `mechanisms.lockout:` / `mechanisms.cord_hazard:` label prefix changes the wrong-plan labels and reasons of 4 legacy specs (10 trials). Verdicts and failure categories are unchanged |
| B-bugs-7 | WP-D_pets | low | Unlisted legacy outcome change: the `pets.<invariant>:` label prefix changes the wrong-plan labels and reasons of 3 legacy specs. Verdicts and failure categories are unchanged |

## What was checked and held

* `tools/py39_lint.py`: 560 files, 0 violations (re-run at the end). An undefined-name scan of the changed files found 0.
* Legacy A/B, bc1dc72 against the working tree, with `verify.run_trial` on all 243 authored specs: own (seed 0),
  realistic/room (seed 1) and realistic/geometric (seed 2). 729 trials per side, 0 verdict changes, 719 pass on both
  sides (the same 10 fail on both). 53 trials change a wrong-plan field. All are listed by their packages
  (admin_inventory and tools_vehicles label renames, tools_vehicles / electrical identify-first steps, safety's
  traces, textiles' refusal text in its notes) except B-bugs-6 and B-bugs-7. 675 differ in state digests only. Files:
  `ab_head.json`, `ab_new.json`, `ab_cmp.txt`.
* `HOUSE_SIM_STRICT=1` on the working tree (486 trials): own seed 0 is identical to the normal run, digests included.
  The 2 realistic/geometric seed-1 failures fail the same way at bc1dc72.
* Full unit suite (`green_tests.py 3`): 100 files, 6,408 tests per mode, normal and strict. 8 files fail, the same
  in both modes. Each one is disclosed by the package that causes it, as a request to the test owner:
  * test_appliances_cooking_hardening: the sharpness class (B-spec-3), and climate putting lights on the energy meter.
  * test_attribution: climate now cites the fan.
  * test_dialogue: the vocabulary tables need regenerating.
  * test_ledger: cleaning registers `debris`, and the `waste_item` balance.
  * test_lint: 2 gaming cases are now closed by the real `sorted_ok` / `in_stream`.
  * test_navigation_robot: mechanisms' wedge fix.
  * test_room_golden: needs a re-record.
  * test_verify_hardening: the private families now run (WP6 landed).

  The failing test_attribution, test_ledger and test_lint tests pass on the bc1dc72 tree, so they are run B's
  regressions (each already a request in a handoff).
* Each domain alone with core: 16/16 identical on both trees. WP6 battery: deterministic across PYTHONHASHSEED and
  under strict (only the CPU-timed fork decision differs). It runs under `HOUSE_SIM_DOMAINS=core`, and the H1
  fast-forward path runs with 0 harness errors.
* 82 derived-field recomputes on every entity of built houses: 3.6 M calls, 0 crashes. `tools/fuzz.py`, both
  8 x 250 geometric commands and the coverage mode (243 houses, 44,272 commands): 0 defects, 0 nondeterministic.
* Harness episodes of the schema-4 book and branch fixtures in realistic room and geometric give the same labels as
  the verifier, apart from B-bugs-1.
* Save / load forking of every authored reference (900 s after load), and of the schema-4 fixtures after `finish`:
  identical.
* As-if schema 4 (`harden_audit.as_if` + `verify.mode_trials`, own, seed 0, all 243): 195 references pass. 12 carry
  mess labels, which are 6.5 migration debt of the legacy references, not code defects. 7 hit the legacy physics
  warnings, identical at bc1dc72 (`physics_warn.py`). 18 are B-bugs-4. Files: `asif_all.json`, `asif_all.txt`.
* Cost: legacy `run_trial` CPU, bc1dc72 against the working tree, 32 specs x 2 rounds: 60.2 s vs 60.8 s (+0.9 %).

## Pre-existing or outside this review's packages (notes only)

* `HouseEnv.replay` diverges ("ok False vs True") on 23 authored specs in their own realistic mode, exactly as at
  bc1dc72 (run A's review found this too). On the schema-4 fixtures it diverges in eval-geom only. This is the
  kernel, not run B.
* `camera._SCENES` keeps the battery's Worlds alive: +18 per battery run of the bleach fixture, freed by clearing it.
  This is kernel camera.py, already requested by mechanisms.
* `budget.json` `lookahead.appliances` lacks range_oven, wall_oven, upright_freezer and freezer_drawer (WP5 data).
* `verify.draft_hardening` puts concrete room ids (e.g. `work_rooms: ["hallway_2", ...]`) next to placeholders
  (WP5). It feeds B-bugs-4.

## Stray file the main session should delete

`catalog/review/check_log/unknown.jsonl` (untracked).

* Its first line (`T-wp5fix-fridge-01`, level quick, 2026-11-29T15:24:07Z) is mine. An early version of my
  `harness_lookahead.py` called `verify_hardened` with the default `check_log=True`. Deleting it was refused to me,
  so it is left for the main session.
* Its other two lines (`T-wp5-book-01`, level standard, 15:43:12Z and 15:54:06Z) are not mine. I re-ran these test
  files with `HOUSE_AI_CHECK_LOG_DIR` pointed at scratch, and none of them writes there: test_review_tools,
  test_battery, test_mustpass, test_audits, test_critique_cases, test_lint, test_attribution and
  test_verify_hardening. Another session wrote them.

## How to re-run a repro

Run `python <scratch>/<script>.py ...` as given in each finding's `repro`. The scripts import the project from
`C:/Users/keanu/OneDrive/Desktop/house_ai` (ab.py, replay_all.py and physics_warn.py take the tree as their first
argument). They write only to the scratch folder or a temp folder. Set `HOUSE_SIM_RUN_CACHE=0` to keep the run cache
out of the project.
