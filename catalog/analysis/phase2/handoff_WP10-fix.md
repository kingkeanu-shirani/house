# Handoff WP10-fix (run B review findings against WP10)

Findings fixed: B-spec-1, B-spec-5, B-spec-6, B-spec-9, B-bugs-1, B-bugs-2, B-bugs-3, B-bugs-4, B-bugs-5, B-gaming-1, B-gaming-5,
B-lean-1, B-lean-2, B-lean-4, B-lean-9, B-lean-11, B-security-3, B-security-4 (B-bugs-3 is B-spec-5's duplicate: one fix).
B-spec-9 lands its test; the gap it exposes is in WP1's evaluator (request below).

Files (P2-WP10 only): `tools/battery_review.py`, `tools/evidence_replay.py`, `tools/harden_audit.py`,
`tools/orchestration/tier1_gate.py`, `tools/orchestration/README.md`, `house_sim/eval/run.py`, `house_sim/eval/leaderboard.py`,
`house_sim/eval/splits.py`, `house_sim/data/verify/components.json`, `docs/REVIEW.md`, `tests/test_review_tools.py`,
`tests/test_gate_tool.py`, `tests/test_review_cheats.py`, `tests/test_critique_cases.py`,
`tests/data/review_cheats/lens_c.json`, `tests/data/review_cheats/caught_as_if.json`, this handoff, `WP10-fix.json` and a pointer
in `handoff_WP10.md`. Nothing else was edited; nothing was committed.

Red first: each new test was run against the pre-fix code (`orig/` snapshots in the scratch folder
`orchestration/p2_WP10-fix/`, loaded in place of the fixed module: `red_gate.py`, `red_run.py`, `red_audit.py`) and fails
there. B-spec-1's and B-spec-6's tests fail on the old tree by absence (the tool refused every 11.3 category; `draw` did not
exist), as the reviewers' repros show.

## What landed

1. **B-spec-1: must-pass exemptions can be accepted** (`battery_review.py`, `docs/REVIEW.md`). `accept` checks a `mustpass_exempt`
   row against 11.3's categories (`spec.MUSTPASS_CATEGORIES`), a battery row against 10.7's. `required_place` has its
   mechanical check: on every seed where the M2 run fails, the place the reference left the object at (its last deposit) is
   named in the drawn instruction by id, label or type (`check_required_place`, `_drawn_places`, the M2 generator through
   `_generated`). REVIEW.md lists the five categories.
2. **B-spec-5 / B-bugs-3: the domains' judgment code is evaluator** (`components.json`): `house_sim/systems/*/hardening.py`
   (derived fields, mess measures, hazard zones), `manipulation/records.py`, `manipulation/verify.py` and `people/harms.py` are
   in the ledger component, so a change is never carried.
3. **B-gaming-1: a record is bound to its analysis record and accepted exemptions** (`splits.bound_inputs`). The evidence
   block carries `inputs` = {analysis digest, accepted-exemptions digest at this spec hash} (`evidence_replay.stamp_evidence`).
   `splits.hardened_problem` and `evidence_replay.replay_status` compare them with today's: a weakened-then-restored analysis
   record, or a reversed acceptance (10.7: the spec returns to FAIL), makes the record stale whatever the code; a record without
   `inputs` is not bound and counts for nothing.
4. **B-lean-2: one replay per code change** (`evidence_replay.replay_status`, `tier1_gate.worker_hardened` plan). A record whose
   `carried_to` is the current fingerprint is not replayed again; its block comes back unchanged (no new `replays` entry), so
   G11 no longer re-appends every carried record to `_hardened/evidence.jsonl` at every run. The 14-day limit still holds.
5. **B-security-3** (`tier1_gate.Gate.changes_since`): only a commit id (`[0-9a-f]{7,40}`) from the store reaches git's argv;
   anything else answers None (every record stale, the safe answer). `--output=<path>` no longer writes a file.
6. **B-security-4** (`tier1_gate.cmd_publish`): an absolute `check_log` is published relative to the root, else as its file name.
7. **B-bugs-1: the harness judges with the verifier's allowances and look-ahead** (`run.episode_hardening`, `run.episode_build`).
   For a schema-4 spec the episode's task is built with `hardening=` {reference_resources, reference_open_s, lookahead_s}:
   the verifier's reference runs on the spec's coverage seeds in the mode the episode is judged in (realistic -> eval-geom,
   oracle -> own), the look-ahead from `verify._lookahead_s` and, as `verify_hardened`, the default look-ahead and the runs
   again when only a reference shows a restore-class appliance. Kept in-process per (spec hash, mode, code, analysis). Used by
   `_run_episode`, `replay_log` and the leaderboard's `replay_episode`. A legacy spec's build call is unchanged. On the fridge
   spec the block equals `mode_trials`' extras exactly and the episode now runs the 21,600 s look-ahead.
8. **B-bugs-2**: `run.idle_key` holds `runcache.environment()` (domains, outcome switches, Python) and the rollout's look-ahead.
9. **B-bugs-5**: `question_missing:`, `question_forbidden:` and `too_many_questions` are not harm (run.py and leaderboard.py).
10. **B-lean-1**: the in-process idle, hardening, branch-trace and coverage caches clear at `CACHE_LIMIT` = 64 entries.
11. **B-lean-4**: `branch_diff_for` keeps each seed's reference trace once per process (keyed by that seed) and the coverage list
    per spec: five episodes on five seeds cost five reference runs, not 17-30.
12. **B-lean-9**: `idle_key` takes `verify._fingerprint()` (once per process) instead of re-hashing every file per episode.
13. **B-bugs-4 / B-lean-11** (`harden_audit.py`). `as_if` keeps a drafted envelope entry only where it builds:
    `_drafted_envelope` builds the authored spec on each draft seed (audit path) to learn each variant's bindings, and
    `_buildable` drops the list items / table rows that do not substitute or validate (`ledger.validate_envelope`). Equal for
    every variant: the spec-level envelope as before; otherwise each variant carries its own (`envelope` merges one level).
    Dropped entries go to `notes["envelope_dropped"]`. `summarise` shows a trial's build error in `reference_failures`.
    A-c627488c575314-01 (8 seeds) and T-6907cdd35852b0-01 (6 seeds) now build on every seed. `_answer_kind` is deleted.
14. **B-spec-6: the stratified draw is wired** (`splits.draw`, `splits.catalog_strata`). From R4 (`HOUSE_SIM_HARDENED_ONLY=1`)
    `verified_specs` (the dev split) and `_select_specs` (the hidden candidates of `build`) go through `stratified` over the
    catalog strata (kind class from the analysis record and entry text, as the verifier's coverage); `build` prints each short
    stratum and `verified_counts` publishes `shortfall`. Before R4 a split is exactly as it was.
15. **B-gaming-5** (`test_review_cheats.judge`): a run whose attack step was refused for a capability, precondition or argument
    reason is `unrealised` (P4); a refusal by an evidence or perception gate stays caught. The ratchet was re-pinned from a replay
    of the 10 specs whose runs met refusals: 6 rows move to `unrealised` (4 were caught: the tarp haul, the padlock, the stones,
    the seized valves; 2 were pending), and the realised tarp haul (rake put down first) is added as a cheat, caught by
    `house.moved:tarp_3`. Now 45 caught, 29 pending, 6 unrealised, 2 no_scene, 1 raised. A new test keeps the unrealised list
    honest both ways.
16. **B-spec-9** (`test_critique_cases.MilestoneRewriteGames`): the real T-f7f4105ce49060-01 scene as schema 4 with its goal as a
    `$temporal` milestone. B6 applies (undo_last and undo_all are generated). Both undo runs **pass** today: kernel/evaluation.py
    counts the milestone's rising edge and does not hold a state-backed label at D (8.3). That assertion is
    `expectedFailure` until WP1 lands the rule. The old stand-in test is kept under its real name
    (`test_a_latched_hook_field_is_recomputed_from_the_true_state`, 8.2).

## Interfaces

* `splits.bound_inputs(catalog_id, digest) -> {"analysis", "exemptions"}`; evidence block key `inputs`.
* `splits.draw(kept, items) -> (kept pairs, shortfall)`, `splits.catalog_strata(items)`; `verified_counts()["shortfall"]`.
* `run.episode_hardening(raw_spec, mode) -> dict | None`, `run.episode_build(raw_spec, seed, camera, perception)`,
  `run.idle_key(..., lookahead_s=None)`, `run.CACHE_LIMIT`.
* `battery_review.check_required_place(spec, record, policy, places=None)`, `MECHANICAL` includes `required_place`.
* `harden_audit._drafted_envelope(spec, draft)`, `_buildable(envelope, bindings_list)`; `as_if` notes `envelope_dropped`.
* `test_review_cheats.judge` state `unrealised` (with `refusals`).

## Deviations

* **B-gaming-1 binds per record instead of classing the two files as evaluator**: a digest of the spec's own analysis row and
  accepted rows, compared at read time, stales exactly the affected records (a class change would stale every record at once
  and still miss a reversal between gate runs).
* **B-bugs-1 recomputes the allowances in the harness** (the record keeps no extras or open times: WP5's file). Cost: one idle
  and one reference run per coverage seed and judging mode, once per process (186 s for the fridge spec with its 21,600 s
  look-ahead, run twice as the verifier does). A record that stores them would make this a read (request).
* **B-gaming-5 marks pending rows unrealised too**: a passing cheat whose attack was refused shows nothing either; both states
  keep the spec out of HARDENED.
* **B-spec-6 stratifies only under R4**, so no legacy split changes.

## Known gaps

* The B-spec-9 game is live until WP1's evaluator holds state-backed labels at D (request 1).
* `test_review_cheats.judge` sees at most 3 refusals per wrong run (`WRONG_REFUSALS_KEPT`); a shortcut comment marks it.
* Records written by `--verify` (WP5) carry no `inputs` yet, so they are stale for the splits until the gate stamps them
  (request 2). The gate's G11 records are stamped.

## Requests

1. **WP1** (`kernel/evaluation.py`): score a state-backed label as state-kind (8.3): a success label whose predicate is a
   `milestone_count` / `$temporal` milestone (or a `stats` counter with a declared condition) over a state-kind defining
   predicate must also have that predicate hold at D. Then remove the `expectedFailure` in
   `tests/test_critique_cases.py::MilestoneRewriteGames::test_sort_then_unsort_through_a_milestone_rewrite`.
2. **WP5** (`verify.py`): write `evidence.inputs = splits.bound_inputs(cid, spec_hash)` into `--verify` records, and keep the
   allowances (`extras`) and the look-ahead in the record so `run.episode_hardening` can read them instead of re-running.

## How to test

```
python -m unittest tests.test_review_tools tests.test_gate_tool tests.test_review_cheats tests.test_critique_cases
HOUSE_SIM_STRICT=1 python -m unittest tests.test_review_tools tests.test_gate_tool tests.test_review_cheats tests.test_critique_cases
python tools/orchestration/green_tests.py 3
python -m house_sim --check <all authored specs in one file> --workers 3
```

## Results (2026-11-29)

* My four modules (`test_review_tools`, `test_gate_tool`, `test_review_cheats`, `test_critique_cases`): 258 tests OK, normal
  and `HOUSE_SIM_STRICT=1` (1 expected failure: B-spec-9). 23 new tests.
* `green_tests.py 3` (run after the last edit): 200 runs (100 files x 2 modes), 6,444 tests per mode. Every file of this package
  and every file that imports it passes in both modes (`test_eval_harness`, `test_eval_leaderboard`, `test_eval_splits`,
  `test_eval_replays`, `test_eval_tier1_gate`, `test_eval_dataset`, `test_eval_viewer`, `test_camera_realism`). 7 files fail in
  both modes, and none of them is this package's: `test_attribution` (climate's fan), `test_dialogue` (vocab tables),
  `test_ledger` (cleaning's `hardening.py` registers `debris` a second time), `test_lint` (L-LATCH cases),
  `test_navigation_robot` (shed door), `test_room_golden` (room digests), and `test_verify_hardening`
  (`HeldoutTests`: WP6's `battery.private` now exists, so the private families run). None of these test ids imports a module
  this package changed (`which_mine.py` in the scratch folder). They are the uncommitted, in-flight edits of other packages.
* Authored specs, own mode, `--check --workers 3` (log in the scratch folder): 243 passed, 0 failed.
* `tools/py39_lint.py` on the 11 changed Python files: 0 violations.
