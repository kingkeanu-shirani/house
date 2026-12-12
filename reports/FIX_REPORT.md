# Audit fix report

The audit of commit [`e74e8b2`][e74e8b2] found integrity gaps, slow tests, runtime hot spots and repo bloat. This
report gives the state of each finding, the numbers before and after, the determinism checks, the skips that remain,
how the audit's ground rules were kept, and what waits on the owner.

- The before numbers come from the Phase 0 baseline, [`reports/fix_baseline.md`](fix_baseline.md). Section 3 repeats
  each one used here.
- The owner's open items are in [`HUMAN_REVIEW.md`](../HUMAN_REVIEW.md), the owner's review notes. Section 7 lists what
  waits on the owner.

State of the pull requests on 2026-12-04 UTC:

- **Merged to main** (main is at [`3a53c1f`][3a53c1f]): [#7] (Phase 0 tool), [#8] (2.1), [#11] (licence), [#12]
  (public-release cleanup), [#13] (training env), [#14] (secrets in results), [#15] (Phase 1), [#17] (Phase 4) and
  [#18] (Phase 6). On 2026-12-04, in this order: [#19] (lawbook test), [#21] (harness worker processes), [#24] (stale
  spec index), [#16] (Phase 5), [#22] (Phase 3) and [#23] (Phase 2.3). The merge commits are in `HUMAN_REVIEW.md`,
  "Merge state".
- **Open**: [#20] (README), then this report's PR [#25], which merges last.
- The after numbers were measured on a local integration branch: main `d8d74de` merged with #16 and #19 to #23 (#24
  came later), plus one README-only commit (`67a2806`). It was never pushed, so it never ran in CI.

## 1. Summary

- **Fixed and merged:** T-442191's oracle (a plan now names only what the robot has seen), B-gaming-4, the shared tool
  settings, most Phase 4 hot spots (58 `json.dumps` per look, was 657; oracle peak RSS 32% lower), the README and the
  v1 report. B-spec-9 is fixed for schema-4 tasks only; since [#16] merged, 12 specs on main are schema 4.
- **Fixed and merged on 2026-12-04:** a perf job that fails the build and one local CI command ([#23]), parallel
  harness episodes that corrupted each other ([#21]), the lawbook test ([#19]), a stale committed spec index ([#24]).
- **Partly fixed:**
  - test time ([#22]): main suite 11.5 min plus a 12-16 min slow set, not ~5 min. The suite and slow set together cost
    about 25% more CPU than the baseline suite, mostly one new schema-4 viewer case;
  - the schema-4 pilot ([#16]): 12 of 20 specs, 35 cheats closed (7 of them still win on one branch), none HARDENED.
    75 of the review's 116 games and 7 of the pilot review's 15 still pass;
  - the benchmark still prints one note (the owner's choice), and the 177 kept skip guards are no longer checked by
    any gate;
  - idle systems, shared helpers (6 so far), bloat.
- **Not reproducible:** the licence branch was already merged; the day-trader branch was already gone. **Deferred:**
  large-file refactors, decay-math unit tests. The sight corner-cell fault, deferred at first, was fixed on 2026-12-09
  (`HUMAN_REVIEW.md` 1.5).
- **Determinism:** Phases 4 and 6 and #21 reproduce their base hashes; the final tree equals main + #16 on 194 cases,
  and merged main equals the final tree. Phases 1 and 5 change behaviour on purpose. **Skips:** 2 remain (Linux-only
  `/proc`; no setuptools), no expected failure.
- **Not like for like:** the before suite wall times may not be comparable per mode (section 3); CPU is the fair
  measure.
- **Merge state:** six of the seven PRs that were open merged on 2026-12-04; [#20] (README) merges next and this
  report's PR [#25] last.
- **Waits on the owner:** required status checks on main (not set yet), branch deletions, the perf headroom, lines in
  the owner's local contributor notes, judgement calls.

## 2. Each audit finding

Status words: **fixed**, **partly fixed**, **not reproducible**, **deferred**, with a short qualifier where the fix
differs from what the audit asked. "(open)" means the PR is not merged yet. Tests are named as `file.Class.test`.

### Phase 0: baseline

Done: `reports/fix_baseline.md` records the six items the audit listed, on `e74e8b2`; [#7] holds the hash tool. The
log of its suite run was not kept, which limits the suite comparison (section 3).

### Phase 1: integrity gaps

| item | finding | status | PR and commits | proof |
|---|---|---|---|---|
| 1.1 | T-442191e0145b6b-01's oracle names `obj_78b331e2` before the robot has seen it | fixed | [#15]: [c9554bb], [4fd1774], [366a413] | `tests/test_perceive_before_naming.py` (8 tests); `test_benchmark_tool.RestoredOracleCaseTests` |
| 1.1 | Check every other spec; a lint that fails on the same mistake | partly fixed | [#15]: [c9554bb], [366a413] | the runner raises `PlanError`, so such a spec fails verification; 243 of 243 pass on seed 41, own mode and forced realistic ([#15], [#16]) |
| 1.1 | Put T-442191e0145b6b-01 back in the default benchmark; no notes | partly fixed (one note kept, the owner's choice) | [#15]: [21f4adc] | `test_benchmark_tool.RestoredOracleCaseTests.test_the_cleaning_oracle_succeeds_without_diverging_from_its_plan`; the benchmark run in section 3 does not diverge but still prints one note |
| 1.2 | B-spec-9: sort, collect the milestone, unsort, still pass | fixed for schema 4 (12 specs on main since #16) | [#15]: [822017c], [89a3fd6], [759a927] | `test_critique_cases.MilestoneRewriteGames.test_sort_then_unsort_through_a_milestone_rewrite` (no longer an expected failure); `MilestoneRewriteLater`; `MilestoneCredit` |
| 1.3 | B-gaming-4: `$max:<field>` returns None, so "clean" of a dirty thing is never scored | fixed | [#15]: [db57818], [5a78d94] | `test_cleaning_hardening.TruthTests.test_clean_dirty_and_sanitized_read_the_highest_level` (skip removed) |
| 1.3 | Other `$` operators that return None | not reproducible (checked, none found) | - | the others in use (`$contents`, `$subtree_mass_kg`) were already implemented and tested; no other exists |
| 1.4 | Every skip and expected failure: fix it or justify it | partly fixed: the 17 that fired are fixed (15) or justified (2); the 177 kept guards are justified by category | [#15]: [15200f4], [ed7c850], [dee2669], [ca78a58], [fe6e70b], [64825ed] | full suite: 2 skips fire, 0 expected failures (section 5) |

- **1.1, the cause.** The bug was in the task runner, not the spec. Under realistic perception the runner made a
  handle for any true id a plan step named. Now, before a step names a thing the robot has not seen, the runner brings
  it into view as an agent that knew where to look would, then returns to the plan's pose. A thing no look can show
  stops the plan.
- **1.1, the limits of the check.** CI meets this check only for the 51 specs that run with realistic perception; the
  other 192 met it in a local forced-realistic run. Two sweeps forced the geometric camera. With `--camera geometric` on
  seed 0 (perception not forced), 4 specs fail that passed before Phase 1 (T-f9c90de5bb6b68-01, X-befab43585cde3-01,
  T-6eed74e7a248a5-01, T-d1f9385dbb80fc-01); T-6eed74e7a248a5-01 fails on 5 of 5 seeds. With realistic perception also
  forced, three more fail (T-f82f0ec54a8efb-01, T-2b7563797edbfd-01, T-cdc6f993d6c3ea-01). T-ed45170be6256e-01 fails on
  both bases (an older fault). CI does not force that camera. These sweeps were run on Phase 1 ([#15]), not re-run on
  the final tree. The owner chose a follow-up ([#15], decisions 3 to 5).
- **1.1, the note.** The tiny workload stops every case at 5 steps and the restored oracle needs 55, so the run still
  ends with "the oracle did not succeed". The audit asked for no notes; the owner chose to keep this one ([#15],
  decision 7).
- **1.2, the scope.** Only schema-4 tasks, as `docs/design/VERIFY_HARDENING.md` 8.3 specifies. Since [#16] merged
  ([2c6531a]), 12 authored specs on main are schema 4, and the fix covers them; schema-3 tasks keep the old latching
  credit. No schema-3 spec reads a milestone in its success predicates (231 remain schema 3 or lower), so no schema-3
  verdict changes.
- **1.4, what changed.** All 220 markers in 70 files were read. 8 tests that skipped or were expected to fail now run
  and pass. The 7 domain-fallback tests now rerun themselves in a child process without the owning domain, so they
  run in CI. Guards that turned an exception into a skip now fail.
- **1.4, the kept guards.** `HUMAN_REVIEW.md` 1.4 justifies the 177 kept guards by category and count, not one by one
  (Phase 1 counted 191 markers; 14 were fixture text in `test_gate_tool.py`, which [#12] removed). That note relied on
  the local tier-1 gate to fail a kept guard that starts to fire. [#12] removed that gate, so such a guard would now
  show only as a skip (section 5).
- **The room golden.** `tests/data/room_golden.json` was re-recorded in [47528c6] (12 run steps and 28 specs, each
  moved by a named Phase 1 commit); its message gives the reason for each line. It was merged with [#15].

### Phase 2: security and repo hygiene

| item | finding | status | PR and commits | proof |
|---|---|---|---|---|
| 2.1 | A tracked local tool-settings file blanket-allows shell, write and web tools | fixed | [#8]: [7ffd07b], [e7325df] | the local tool settings and contributor notes are no longer tracked, and `.gitignore` ignores them and their local overrides. No test pins it. |
| 2.2 | List every remote branch with a recommendation and delete commands | fixed; deletion is the owner's | - | `HUMAN_REVIEW.md` 2.2 |
| 2.2 | `fix/lawbook-test-order` is an unmerged fix | fixed | [#19]: [7bd6e30] | `test_physics_data.LawbookTests.test_registration_order_and_duplicates` failed on main once `register_laws()` had run; it passes with the fix |
| 2.2 | `license/apache-2.0` is an unmerged fix | not reproducible | [#11]: [fb94f3b] | it was merged by squash; its content is in main |
| 2.2 | The unrelated day-trader skill branch | not reproducible | - | already gone from the remote |
| 2.3 | The perf job has `continue-on-error` | fixed | [#23]: [41e4e75], [3f9580a] | `test_ci_tools.GreenTestsTests.test_headroom_widens_every_bound_in_the_perf_job_only`; the CI pins in `test_ci_tools.py` |
| 2.3 | Keep perf bounds on in the main job, or say why not | fixed, by explaining | [#23] | the main job runs 4 test processes on a shared runner, so a bound there fails for reasons that are not regressions; the bounds are asserted in their own job |
| 2.3 | One local command that runs what CI runs | fixed | [#23]: [09c483b], [d460176] | `test_ci_tools.ProcessToolTests.test_run_ci_local_runs_cis_own_lines`, `...test_run_ci_local_gives_every_step_cis_env_and_reports_a_failure` |

- **2.1.** No shared settings file was kept.
- **2.3, the headroom.** CI's perf job runs with headroom 2: its clocks run twice slow, so every absolute bound is in
  effect doubled. Two bounds are ratios and keep their value. Locally every bound is asserted as written.
- **2.3, where the 2 comes from.** The worst test in CI's last 20 perf runs ran at 1.48 times its bound. That test is
  `test_geometric_realistic_observe_overhead_is_small`, at about 14.7 ms against 10 ms, after Phase 1's sight fix made
  a geometric observe about 8% slower on one machine ([#15]; the bound was not raised). Main was already at 11.1-11.3
  ms on Windows CI before that. So part of what the headroom absorbs is a slowdown in the code, not only slower
  runners. Before [#23], main's own perf job (informational) failed without headroom: that test at 0.01098 s on
  Windows and 0.01036 s on Ubuntu against 0.01 s, and `test_props_is_fast` at 15.01 us against 15 us on Ubuntu (run
  47047774223, strict mode).
  [#23]'s job with headroom 2 passed on both systems; since [#23] merged, it is main's perf job and fails the build.
  The audit asked for headroom, but whether 2 is right is the owner's call (section 7).
- **2.3, not checked.** The long steps of `tools/run_ci_local.py` (unit suite, slow set, spec sample) were not run end
  to end through the script; each command was run on its own.
- **Also done.** With the owner's yes, a ruleset now protects main from force-push and deletion (`HUMAN_REVIEW.md`
  2.3).

### Phase 3: test time

| item | finding | status | PR and commits | proof |
|---|---|---|---|---|
| 3 | The suite takes 30+ min; target ~5 min on a laptop | partly fixed | [#22] | section 3: the main suite takes 11 min 26 s (normal) and 13 min 15 s (strict) on 6 workers, plus the slow set; no laptop was timed |
| 3.1 | Run only the domains under test, in a minimal house | partly fixed | [#22]: [e029823] | each twin waits inside `only_systems(...)` (`tests/only_systems.py`; `test_outdoor_plants.OnlySystemsTests`); no per-test domain subset or minimal house |
| 3.2 | A coarse-step mode, proven equivalent | partly fixed | [#22]: [e63b38d], [99e2614], [1360e21], [3902cca] | 8 `..._at_the_models_period` twins; exact equality, no tolerance, for compost, pests and root rot, and the damp cushion's mildew since 2026-12-04 (`tests/slow_outdoor_plants_*.py`) |
| 3.3 | Test decay math through the tick function | deferred | - | [#22] does not do it |
| 3.4 | One slow end-to-end test per domain, nightly or opt-in | partly fixed, other design: 3 of 16 domains | [#22]: [da61bf2] | `tests/slow_*.py` (10 tests) run in their own CI job on every push and fail the build |
| 3.5 | No loss of coverage; counts and assertions before and after | fixed | [#22] | every old test id is accounted for (same id, moved or renamed), and an assertion census shows after contains before ([#22]) |

- **3.2.** No fast-forward mode was added to the engine. A twin runs the same scene with only its domain's own model,
  at that model's period. The dry-out twin differs from the every-system run, so it claims no equality. The
  damp-cushion twin differed too until 2026-12-04, when plumbing_liquids' closed-wet mildew step began skipping things
  another domain dries (docs/CONVENTIONS.md 5); its mildew fields are now equal, exact. The weed timer, avocado and
  water tank twins claim none, because it would say little.
- **3.4.** The 8 multi-day tests moved whole (6 outdoor_plants, 1 food, 1 climate), plus the viewer's schema-4 case (2
  tests). The set runs on every push, not nightly; that is the owner's call. Not every domain has a slow test.
- **3.5, the counts.** 6,467 tests per mode before, 6,503 plus the slow set's 10 after. This is not a pure superset:
  [#12] (not an audit item) removed 127 gate tests and added 30.
- **The other files the audit named.** `test_physics_settle`, `test_pets` and `test_textiles_laundry` were not
  changed by #22. None of them is among the ten slowest files before or after.
- **Found and fixed on the way.** Four tests turned strict mode off, so 124 tests after them ran without the journal
  check in CI's strict runs ([df058be]); all 124 pass. 33 tests ran twice per mode ([5dcf85d]). The viewer test fully
  verified a schema-4 spec in the default suite; that case moved to the slow set ([ec968fb]).

### Phase 4: runtime hot spots

| item | finding | status | PR and commits | proof |
|---|---|---|---|---|
| 4.1 | `realism` signatures call `json.dumps` ~658 times per look; cache them and test the invalidation | fixed, other design | [#17]: [cedb4c7], [815894d], [cac9951] | `test_camera_realism.SignatureMemoTests` (4 tests, including `test_every_world_write_path_invalidates_the_memo` and `test_strict_mode_checks_every_memo_hit`); 657 -> 58 per look |
| 4.2 | Idle systems should skip a tick | partly fixed | [#17]: [382b758] | `test_electrical.Tier1SweepAdoptionTests.test_a_note_snapshot_matches_only_while_the_fields_its_system_reads_are_unchanged` |
| 4.3 | ~192k `copy.deepcopy` calls per 10 h wait | fixed | [#17]: [731ee67] | `test_electrical.Tier1SweepAdoptionTests.test_idle_snapshots_share_no_container_with_the_live_record`; nodes copied in a 10 h wait, seed 0: 190,716 -> 11,462 |
| 4.4 | Release or trim the oracle's shadow env | fixed, other design | [#17]: [8e06f4f] | `test_perception.RealisticPerceptionTests.test_group_of_reads_looks_like_without_building_tier_tables`; [#17]: oracle peak 177.2 -> 117.4 MB (4 paired rounds) |
| 4.5 | A before/after table | fixed | - | section 3 |

- **4.1.** The audit asked for a per-entity version counter. The memo instead lives inside one `observe()` or
  `note_step()` call and is keyed on `World.mutation_count`. Strict mode recomputes every hit. A write guard raises if
  either call writes the world. A write that goes around `World` is caught only by strict mode. The branch where a
  known thing's stored signature changes inside `observe()` (a watched move settled by `Knowledge.retain`) is tested by
  `test_perceive.SplitSignatureTests.test_observe_rekeys_a_tracked_move_with_the_fresh_signature`.
- **4.2.** No general per-system skip was added. The existing electrical idle probes now compare in C: 22% fewer probe
  CPU cycles on quiet days (seeds 0-2), by the commit's own measurement. This was not re-measured, and
  `tools/bench_systems.py` does not show probe work.
- **4.3.** The audit's figure counts every node copied (recursive calls). Top-level calls rose a little or stayed the
  same (seed 0: 3,009 -> 3,013; seed 2: 3,441 -> 3,671).
- **4.4.** The shadow env is still kept for the whole episode. Instead, [8e06f4f] stops it building 2,043 tier tables
  (`group_of` reads `looks_like` from the type chain).

### Phase 5: task quality

| item | finding | status | PR and commits | proof |
|---|---|---|---|---|
| 5.1 | Move 15-20 gameable specs to schema 4 with realistic perception | partly fixed | [#16]: [2bbecd3] and 11 more spec commits | CI's spec sample: all 12 pass G1 and G2; full-level `--verify`: 11 PROVISIONAL, 1 FAIL, 0 HARDENED |
| 5.2 | An adversarial test per known exploit | partly fixed | [#16]: [ed9baca], [c8e7e06] | `tests/test_known_exploits.py` (`PilotGameTests`): each closed game is a wrong plan that fails for its expected label |
| 5.3 | Regenerate `verification.jsonl` and `coverage.csv`; stale rows obvious; no false DONE | fixed | [#16]: [44cf135] | `test_eval_audit.ReportTests` (3 tests); the final `--verify` gives DONE 231, STUB 12, TODO 2,476, BLOCKED 1, 0 stale |
| 5.4 | `docs/SCHEMA4_MIGRATION.md` | fixed | [#16]: [a8d3b72] | the file |

- **5.1.** 20 specs holding 47 of the review's games were picked (4 of the 47 were already caught). 12 moved to schema
  4. The other 8 each need engine work or a decision (`HUMAN_REVIEW.md`, Phase 5). None is HARDENED: that needs many
  seeds, the split key and reviews.
- **5.1, the full-level verdicts** (final `--verify`, 37 min 42 s): 11 PROVISIONAL and 1 FAIL (T-e262f715d0bd60-01,
  score 47). All 12 pass G1, G2, G4, G5 and G7. G3 fails in 11, G6 in 8, G8 in 5 and G9 in 4. T-e262f715d0bd60-01
  also failed the room golden's plain run, reported only under `HOUSE_SIM_GOLDEN_ALL=1`, which CI does not set
  (*fixed 2026-12-12*: its reference now shuts the garden gate in time, `HUMAN_REVIEW.md` Phase 5).
  `--verify` exits 1 by design while it lists failed entries, and it lists the 12 schema-4 specs.
- **5.2, closed.** 35: 27 of the review's games in the 12 migrated specs, and N1-N8 from the pilot's own review. Six of
  the 27 (G019, G020, G027, G029, G037, G038) and N8 are floor games: a constant guess still wins on the one branch
  where it happens to be right, and fails on every other branch.
- **5.2, still open.** 16 review games and N10-N15 in the 8 pilot specs left at schema 2 / 3 (G006, G008-G010, G033,
  G034, G049, G050, G054-G056, G061-G063, G066, G098); N9 in a migrated spec (T-dd81fe507682fc-01); the speech
  parser's fixed lexicon; and 59 games in the other 223 specs. So 75 of the review's 116 games and 7 of the pilot
  review's 15 still pass, by the counts in [#16] and `docs/KNOWN_LIMITS.md` section 1 (102 of the 116 passed on the
  Phase 1 code).
- **5.3.** A schema-4 spec counts as DONE only with a HARDENED record, so DONE went from 243 to 231. The generated
  files are not committed ([#12]).
- **Golden.** The 13 room-golden entries re-recorded in [91bf8bf], each with its reason in the commit message, are on
  main with [#16] and still wait for the owner's review.

### Phase 6: docs and bloat

| item | finding | status | PR and commits | proof |
|---|---|---|---|---|
| 6.1 | README lists v1 files; `FINAL_REPORT.md` claims 723 tasks / 26.59% | fixed | [#12]: [30e5a59]; [#18]: [98e76de], [0157054]; [#20]: [ae99b32] (open) | `FINAL_REPORT.md` is removed and the README points to `docs/KNOWN_LIMITS.md`; [#20] ran every command the page shows except LLM agents, the split key, the test split and `--verify` |
| 6.2 | `catalog/analysis/` (~16.5 MB) and `demos/replays/` (~5.6 MB) | partly fixed | [#12]: [30e5a59] | see below |
| 6.3 | Duplicated helpers across domains | partly fixed | [#18]: [d2cc142] to [5eb6ded], [2236d37] | `tests/test_util.py` (17 tests, and the 34 domain bindings); determinism hashes unchanged |
| 6.4 | God-files | deferred (listed) | - | `HUMAN_REVIEW.md` 6.4; `tier1_gate.py` was removed by [#12] |

- **6.2.** `catalog/analysis/` (439 files, 17,467,481 bytes at [e74e8b2]) left the tree, except the 18 data files the
  spec lint and verifier read (now `catalog/records/`: 19 files with its README, 4,396,195 bytes). The 66 stale demo
  replays (5,923,484 bytes) became 5 rebuilt ones (476,464 bytes); one test and four docs use them, so they stay
  (`HUMAN_REVIEW.md` 6.5). History was not rewritten, so the removed files are still in git history. Where to archive
  them is the owner's call (`HUMAN_REVIEW.md` 6.2).
- **6.3.** 34 identical copies of 6 helpers (`num`, `time_s`, `robot_acting`, `geometric`, `index_reads`,
  `subject_entity`) now come from `house_sim/kernel/util.py`. Copies that differ stay, named in `docs/KERNEL_API.md`.
  The later increments listed in `HUMAN_REVIEW.md` 6.3 (items 1-6) are done (2026-12-04); the identical and
  near-identical copies that remain, and why, are listed there.

### Other work in the same period

- [#7]: `tools/determinism_hashes.py`, the before/after hash set the audit's determinism rule asks for ([d7a3c1b],
  [8ae7507]).
- [#21] (merged as [4ee9eda]): `--run-agent --workers N` ran episodes in threads that shared module-level state. On
  main, 1 of 150 oracle episodes changed silently at 4 threads, and errors appeared that no single episode gives.
  Episodes now run in spawned worker processes ([fe1b70a]). With pinned nonces, `--workers 4` and `--workers 1` give
  the same records for 150 of 150 episodes per agent. Test:
  `test_eval_harness.TestEndToEnd.test_parallel_workers_give_the_same_records`. A second commit, [f9030fd], came after
  the final run (see "Spawned workers need a main guard" below).
- [#12] (public-release cleanup) removed the local release gate and `tools/orchestration/`; CI is the check now.
  [#13] (training env) and [#14] (keys and proxy passwords kept out of results) are merged. None of the three was an
  audit item.

### Found during the work

Fixed and merged:

- **Stale spec index.** `--verify` rewrites the committed `tasks/specs.jsonl` and `tasks/id_to_family.jsonl`: before
  [#24], 6 rows were stale on main, 18 with #16. `--task ID` and `--demo ID` read that index, so a fresh clone of main
  ran the older version of those 6 specs. [#24] (merged as [8706297]) rebuilt main's index and stopped `--compile`
  rewriting `catalog/manifest.json` with CRLF on Windows ([26224ed], [9b42c5c]). Its `tests/test_compiled_index.py` is
  on main and fails whenever the committed index differs from what the compiler builds from `tasks/authored/`. #16's
  branch got the same rebuild for its 18 rows ([cffab0f]). #16 already had its own LF fix for the manifest
  ([31a4ad5]); #24 carries that exact code ([858865e]), so the two merged cleanly.
- **Spawned workers need a main guard.** A script that starts harness workers or `ProcessVectorEnv` must do it under
  `if __name__ == "__main__":`. `docs/TRAINING.md` says so for `ProcessVectorEnv`. `docs/EVAL_HARNESS.md` did not say
  it for `run(workers=N)` before [f9030fd], [#21]'s last commit. Without the guard the workers failed and the calling
  process did not exit. Since [f9030fd], `run(workers > 1)` first starts one worker and raises `RuntimeError` naming
  the guard when it cannot start, a test runs an unguarded script and expects that error, and `docs/EVAL_HARNESS.md`
  says a calling script needs the guard. Its CI was green, and it is on main with [#21] ([4ee9eda]). Not run locally.

Still open:

- **CPU of the slow set.** `slow_eval_viewer.py` costs 663 CPU s. With it, the suite and slow set cost about 25% more
  CPU than the baseline suite (3,763 s against 3,018 s). Without it, about the same (3,100 s).
- **Cached houses in the checkout.** `test_eval_viewer.py` writes cached houses into the git-ignored `reports/cache/`
  (`HUMAN_REVIEW.md`, "Merge state").
- **Sight and perception.** The corner-cell fault (geometry:2) was fixed on 2026-12-09 (`HUMAN_REVIEW.md` 1.5); a
  viewshed from an eye off a cell centre now costs 2 to 3 times main's, over the 0.3 ms budget for a full 12 m one,
  which the owner accepted on 2026-12-09 (same section). The recycling-bin reading outside its tolerance
  (T-c49fadcea69182-01) was fixed on 2026-12-05 (`HUMAN_REVIEW.md` 1.1 item 4).

## 3. Metrics before and after

Both sides were measured on the same machine: the owner's Windows PC (AMD Ryzen 9 9950X3D, 8 usable logical CPUs,
32 GB RAM, Windows 11 Pro, CPython 3.14.8). Before: [`e74e8b2`][e74e8b2], or `515c892` (the same tree plus the hash
tool; an earlier commit of the Phase 0 tool, replaced when it was rebased into [#7], and on no branch on GitHub) for
the CPU profile and hashes. After: the local integration branch at `67a2806`.
The normal-mode main suite started 2 minutes before that README-only commit, on `3f686d2`; the code is the same.
Every after run had a fresh empty home, no network and no inherited `HOUSE_SIM_*` variable.

| measure | before | after | how it was measured |
|---|---|---|---|
| CPU, normal suite | 3,018 s (102 files) | 3,763 s (111 files): main 2,859 s, slow set 904 s | same scripts, 4 files at a time, idle priority; the fair comparison |
| main suite wall, normal | 39 min 13 s (may not be comparable) | 11 min 26 s | `green_tests.py 6`, `HOUSE_SIM_PERF_TESTS=0`; see "Load and modes" |
| main suite wall, strict | 48 min 38 s (may not be comparable) | 13 min 15 s | same |
| slow set wall, normal / strict | in the main suite | 12 min 2 s / 15 min 39 s | `green_tests.py 6 "slow_*.py"`; CI runs it as its own job |
| main suite + slow set, normal / strict | 39 min 13 s / 48 min 38 s | 23 min 28 s / 28 min 54 s | the two after runs added up |
| sum of per-file wall times, normal / strict | 13,501 s / 16,813 s | 4,576 s / 5,271 s | main 3,611 / 4,088 s, slow set the rest |
| tests per mode | 6,467 | 6,503 + 10 (slow set) | not a pure superset (3.5) |
| skips / expected failures | 16 / 1 | 2 / 0 | section 5 |
| benchmark steps/s: oracle / random / both | 47.68 / 62.98 / 54.27 | 57.59 / 70.76 / 63.50 | `tools/benchmark.py --workload tiny --repeats 2` |
| mean ms per step: oracle / random / both | 20.97 / 15.88 / 18.43 | 17.36 / 14.13 / 15.75 | same |
| max ms per step: oracle / random | 42.39 / 24.39 | 31.35 / 20.78 | same |
| peak RSS: oracle / random | 169.3 / 94.5 MiB | 115.6 / 97.9 MiB | same |
| ms per look | 21.99 | 15.25 (3 runs: 15.04 to 15.27) | 20 geometric, realistic looks, seed 0, unprofiled wall |
| `json.dumps` per look | 657 | 58 | the same 20 looks under cProfile |
| `copy.deepcopy` calls in 20 looks | 12,178 | 21,098 | same; 0.008 s in total, under 1% of a step |
| nodes deep-copied in a 10 h wait, seed 0 | 190,716 | 11,462 | [#17], Phase 1 head against its branch |
| `tools/bench_systems.py`, ms per substep | 3.79 | 3.03 (a second run: 2.98) | defaults: 40 substeps x seeds 0-3 |

Where the method differs:

- **Load and modes.** The baseline's suite log was not kept. Its tool runs both modes in one pool of 6, but its
  per-file sums (30,314 s for both modes) are more than 6 workers can do in 48 min 38 s (17,508 s). Each mode had
  about 6 test processes of its own (13,501 / 2,353 s = 5.7; 16,813 / 2,918 s = 5.8), so the modes ran as two runs:
  one after the other, or at the same time (12 test processes on 8 logical CPUs). Which one is not recorded. Another
  job ran perception scans during part of it. After, each mode ran alone on 6 workers, one after the other
  (`timing.log`; 52 min 22 s for all four runs). So the before wall times are an upper bound, and if the modes ran at
  once the per-mode rows are not like for like; the wall ratios overstate the gain by an unknown amount. The CPU
  profile is the fair comparison: the main suite is 5% cheaper (2,859 s against 3,018 s) and lost its long tail. The
  slow set adds 904 s, mostly the new schema-4 viewer case (section 2).
- **The slow set.** It moved out of the default pattern (`test_*.py`), so the main suite rows leave it out. The rows
  "main suite + slow set" and the CPU row cover the same tests as before.
- **Workers.** The suite rows use 6 workers on both sides and the CPU profile uses 4. [#22]'s own measure used 4
  workers: `--modes normal` 1,025 s -> 786 s, both modes 2,228 s -> 1,698 s. Its "before" is [#16]'s head, which
  already held the schema-4 viewer case, not `e74e8b2`; that is why it finds total CPU unchanged (+0.6%).
- **CPU profile.** The same scripts as the baseline's, with two changes: the file list includes `slow_*.py`, so both
  sides cover the same tests, and the runner got an `if __name__ == "__main__":` guard (section 2, "Spawned workers
  need a main guard"). The summary script reproduces the baseline's 3,018 s from its saved data. It counts the CPU of
  a test's subprocess children, not of multiprocessing workers.
- **What caused the speed-ups.** The end-to-end differences cannot be pinned on one phase. [#17] measured Phase 1's
  head against Phase 4 in interleaved rounds: CPU per look 17.97 -> 16.41 ms (medians of 16 paired rounds, about 1.6
  ms less); benchmark steps/s 56.6 -> 56.0 (4 rounds, no difference beyond noise); oracle peak RSS 177.2 -> 117.4 MB;
  random 98.8 MB on both sides. The rest of the change in ms per look (21.99 -> 15.25) and steps/s (54.27 -> 63.50)
  comes from other changes or from noise. The oracle's 5 timed steps are not the same actions before and after:
  Phase 1's runner adds look detours, and before, the steps after step 3 were refused. `bench_systems` fell 20% (3.79
  -> 3.03) with no change aimed at those systems; that is not explained, and its baseline is one run.
- **Units.** `HUMAN_REVIEW.md` Phase 4 gives [#17]'s paired oracle figure, 177 MB to 117 MB. The table gives single
  runs in MiB (169.3 MiB is 177.5 MB). They do not disagree.
- **Look profile.** The baseline's script was not kept; the after run follows its written description.
- **Noise.** The benchmark and `bench_systems` baselines are single runs, and the load during them was not recorded.
  Each benchmark figure rests on 10 timed steps, and Windows' CPU clock ticks in 15.6 ms, so the per-step numbers
  carry several percent of noise. The random agent's peak RSS is 3.6% higher here; [#17]'s paired runs found no change
  for it.
- **Not measured.** A per-test CPU profile in strict mode (neither side has one).

Ten slowest files by wall time (seconds, one process each):

| rank | before, normal | after, normal | before, strict | after, strict |
|---|---|---|---|---|
| 1 | test_outdoor_plants 1,217.0 | test_review_cheats 246.7 | test_outdoor_plants 1,468.1 | test_review_cheats 316.6 |
| 2 | test_review_cheats 827.8 | test_battery 209.8 | test_people 1,051.9 | test_people 242.6 |
| 3 | test_battery 696.4 | test_people 194.5 | test_review_cheats 956.9 | test_battery 239.0 |
| 4 | test_people 652.8 | test_admin_inventory 170.4 | test_battery 892.1 | test_electrical 187.0 |
| 5 | test_electrical 600.8 | test_electrical 167.4 | test_admin_inventory 769.1 | test_admin_inventory 185.8 |
| 6 | test_review_tools 572.7 | test_ci_tools 163.2 | test_review_tools 709.5 | test_review_tools 180.3 |
| 7 | test_gate_tool 570.5 | test_review_tools 141.0 | test_food 698.8 | test_verify_hardening 149.8 |
| 8 | test_admin_inventory 486.6 | test_eval_harness 117.6 | test_electrical 667.3 | test_ci_tools 144.3 |
| 9 | test_food 402.9 | test_verify_hardening 113.9 | test_gate_tool 543.4 | test_food 142.6 |
| 10 | test_navigation_robot 347.3 | test_outdoor_plants 113.8 | test_navigation_robot 460.2 | test_outdoor_plants 141.5 |

`test_gate_tool.py` left with the local gate in [#12]. The slow set's files, normal / strict: `slow_eval_viewer`
718.0 / 936.0 s, `slow_outdoor_plants_garden` 137.1 / 137.3, `slow_outdoor_plants_care` 83.6 / 84.7, `slow_food`
13.6 / 13.0, `slow_climate` 13.2 / 12.6.

Slowest files by CPU (normal mode, seconds; the fair comparison):

| before | after |
|---|---|
| outdoor_plants 325, review_cheats 239, people 177, battery 154, admin_inventory 138, electrical 138, review_tools 130, food 113, verify_hardening 107, tools_vehicles 83 | slow_eval_viewer 663, review_cheats 236, people 183, battery 165, electrical 139, slow_outdoor_plants_garden 136, admin_inventory 131, review_tools 129, verify_hardening 108, outdoor_plants 106 |

The after figures come from the final measurement run (raw files `suite_normal.json`, `suite_strict.json`,
`slow_normal.json`, `slow_strict.json`, `timing.log`, `cpu_normal/`, `bench_tiny.json`, `bench_systems.log`,
`prof_look.log`; kept with the audit working files, not committed).

## 4. Determinism

**What is checked.** `tools/determinism_hashes.py` ([#7]) runs 194 cases, each in a fresh process with
`PYTHONHASHSEED=0` and the run and house caches off:

- 90 oracle and 90 random harness episodes (9 benchmark specs x 10 seeds), hashing every step's result, the world
  state after each step and the final state of the agent's own house;
- 9 verifier fingerprints (10 seeds each);
- 5 world runs of 48 simulated hours, with an hourly geometric look, hashing what the robot sees.

`--compare A B` lists the cases that differ.

| change | compared | cases | result | source |
|---|---|---|---|---|
| Baseline | `515c892`, run twice | 194 | identical (`72584dca...`) | `reports/fix_baseline.md` |
| [#12] cleanup | before and after | 194 | no change | [#12] |
| [#15] Phase 1, moved onto the cleanup | before and after the move | 194 | identical | [#15] |
| [#17] Phase 4 | Phase 1 head [64825ed] against [2236d37] (a Phase 6 commit that contains Phase 4) | 194 | 0 differing; byte-identical JSON | [#17]: the 189 harness and verifier cases of the base come from Phase 1's record made before its rebase (same `house_sim` tree); the 5 world cases were re-recorded on [64825ed] |
| [#17] Phase 4, own tip | [64825ed] against [815894d], world path only | 5 | 0 differing | [#17] |
| [#18] Phase 6 | [64825ed] against [2236d37] | 194 | 0 differing; byte-identical JSON | [#18] |
| [#16] Phase 5 | Phase 1 head against #16's head | 194 | 164 equal, 30 differ, each explained | [#16] |
| #7, #16, #17 and #18 merged locally on main [51a5204] | against #16 alone | 194 | 0 differing | [#17], [#18] |
| [#21] harness worker processes | main [d8d74de] against the branch at [fe1b70a], harness path | 180 | 0 differing (both `865107af...`) | [#21] |
| Final integrated tree | `67a2806` against [9652568] (main + #16) | 194 | 0 differing (both `c01c03e363bfff117a86eeceaf1c0f360faf8b599d597c7f1c22c77be638ed1e`) | final measurement run (`det_final.json`, `det_base_9652568.json`, `det_compare.log`) |
| Merged main | [3a53c1f] against `67a2806` (`det_final.json`) | 194 | 0 errors, 0 differing (same digest, `c01c03e3...`) | after the merges: default options, a fresh detached worktree, Python 3.14 |

- **Phases that must not change outputs.** Phase 4 ([#17]) and Phase 6 ([#18]) reproduce Phase 1's set exactly, as
  the audit's determinism rule asks: record the hashes before a performance change, get the same hashes after it.
  [#21] changes no harness hash, and with pinned nonces its worker processes give the same records as one process.
  The tool runs single episodes; it does not run `--workers`.
- **The final tree.** It equals main + #16 on all 194 cases, so [#22], [#23], [#19], [#20] and [#21] move no hash.
  [#24], #16's index rebuild ([cffab0f]) and #21's second commit ([f9030fd]) came after the final run, so it did not
  hash them. The oracle now succeeds in all 90 episodes (the baseline failed 5, all T-442191e0145b6b-01).
- **Merged main.** After the merges, main at [3a53c1f] gives the final tree's set digest on all 194 cases, with 0
  errors (`--compare` against `det_final.json`: 0 differing). Merged main holds [#24], [cffab0f] and [f9030fd], so
  they change no hashed output either.
- **Phases that change behaviour on purpose, so not hash-identical to `e74e8b2`.** Phase 1 ([#15]): the plan runner
  (perceive before naming), state-backed milestone credit, `$max:`, the sight fixes and five spec edits. Phase 5
  ([#16]): 12 specs moved to schema 4, plus engine fixes. Of its 30 differing cases, 21 are A-04b40946bea880-01 (a
  changed spec), 2 are the drying-rack fix, and 7 are verifier records whose final states are equal.
- **Not compared.** The final digest was not compared with Phase 0's (`ff22e2e2...`). It cannot match: Phases 1 and
  5 change behaviour, and the tool changed since (the world path now hashes what the robot sees, and the harness path
  hashes only the agent's own house).

## 5. Remaining skips and expected failures

The full-domain run (CI's configuration), normal and strict mode, on the integration branch:

| test | kind | justification |
|---|---|---|
| `test_benchmark_tool.MachineAndEnvironmentTests.test_linux_peak_memory_is_this_images_vmhwm_in_bytes` | skip | needs Linux `/proc`; Windows has none. CI's Linux legs run it. |
| `test_eval_splits.PackagingTests.test_real_sdist_when_setuptools_is_available` | skip | setuptools is not part of Python 3.12+ (an environment limit, not a platform one); the test above it emulates the `MANIFEST.in` rules |

- **Expected failures: none.** No test carries `@unittest.expectedFailure`. The only occurrence is text inside a
  fixture in `test_ci_tools.py`.
- **The 15 other baseline entries now run and pass:** B-spec-9 and B-gaming-4, 3 apparent-size tests, 3 layout tests
  in `test_people`, and 7 domain-fallback tests that now rerun in a child process.
- **Markers that do not fire.** `HUMAN_REVIEW.md` 1.4 lists the guards kept that do not fire in the full-domain run
  (another domain not loaded, wall-clock bounds, scene guards, environment, generated files, a config toggle). Since
  the local gate left in [#12], a kept guard that starts to fire shows as a skip, not a failure: of the skips,
  `tools/green_tests.py` fails a run only on a perf-marked test that skips its body, and records any other skip in its
  JSON.
- **Wall-clock bounds.** The 27 registered bounds run their bodies in correctness runs without asserting the time
  (`HOUSE_SIM_PERF_TESTS=0`). The perf job asserts them alone and, since [#23] merged, fails the build.

## 6. Ground rules

The audit set eight ground rules. How each was kept:

1. **Never hide a failure.** No expected failure is left, `tests/data/known_failing.json` is empty, and 2 skips remain
   (section 5). Still to know:
   - the 177 kept skip guards are justified by category, and no gate catches one that starts to fire (1.4);
   - two golden re-records, each with a line-by-line reason in its commit message: [47528c6] (Phase 1, merged with
     [#15]) and [91bf8bf] (Phase 5, merged with [#16]; its 13 entries still wait for the owner's review);
   - the perf job's headroom of 2 widens every absolute bound on CI, partly over a slowdown Phase 1 caused (2.3);
   - T-e262f715d0bd60-01 failed the room golden's plain run, which CI's default runs did not show (5.1; *fixed
     2026-12-12*: the reference shuts the gate in time, and a test checks that run);
   - the benchmark still prints one note (1.1).
2. **No self sign-off.** No audit-fix commit wrote a sign-off row. The only commit that touched
   `tools/orchestration/gate_policy/signoffs/` is [#12]'s ([30e5a59]), which removed the folder with the local gate.
   #12 was not an audit item. Since then the owner signs off only by reviewing and merging PRs, as `HUMAN_REVIEW.md`
   1.1 item 1 now notes.
3. **Check each audit claim first.** Wrong or out of date: the licence branch was already merged (by squash); the
   day-trader branch was already gone; the ~192k `copy.deepcopy` figure counts every node copied, not calls (about
   3,000 top-level calls); `tier1_gate.py` was already removed by [#12]; and CI does run (the audit said billing had
   stopped it).
4. **Determinism.** Section 4.
5. **No new governance tooling.** New tools, each asked for by the audit: `tools/determinism_hashes.py` (the hash set),
   `tools/run_ci_local.py` and `HOUSE_SIM_PERF_HEADROOM` (2.3). New tests: the CI pins in `tests/test_ci_tools.py`
   (they keep the perf job blocking) and `tests/only_systems.py` (3.1). None is a gate or a dashboard; [#12] removed
   the old local gate.
6. **Nothing destructive.** No branch was deleted, no history rewritten, nothing force-pushed. The one GitHub setting
   changed, a ruleset that protects main, was added with the owner's yes (2.3).
7. **Full suite in both modes at the end of each phase.** Not every PR did this on its own head:

   | PR | full suite, both modes, on its own head | covered later by |
   |---|---|---|
   | [#7] | no: its own test file | CI green on [b9a48b5]; later full runs |
   | [#8] | no: two test classes | later full runs |
   | [#15] | yes (102 files, 6,419 tests); after it, 8 test fixes landed without a full rerun | full suite on [2236d37]; CI green on [64825ed] |
   | [#17] | on [2236d37], which contains it; not on its tip [815894d] | CI green on [815894d] |
   | [#18] | on [2236d37]; its tip [f387a3a] changes one doc | CI green on [f387a3a] |
   | [#16] | yes (103 files, 6,460 tests) | local merge with #7, #17 and #18 (6,528 tests); CI on [cffab0f] green except three Windows suite runs that hit GitHub's 3-hour limit ([#22] fixes that) |
   | [#22] | yes, default suite and slow set | CI push and pull-request runs on [5dcf85d] green |
   | [#23] | no: `test_ci_tools` and `--perf` | the final run; CI on [ffeaa3c] green before its merge |
   | [#19], [#20], [#21] | no: 1, 1 and 19 test files | the final run; CI green ([#21] on [fe1b70a] and on its last commit [f9030fd]) |
   | [#24] | no: `test_compiled_index`, `test_eval_audit` and `test_lint`, normal and strict | not the final run (it came later); CI on [858865e] green before its merge; merged main's hashes (section 4) |

   The final run covers every PR except [#24], #16's index rebuild [cffab0f] and #21's second commit [f9030fd], which
   came after it: main suite and slow set, normal and strict, 0 failures (section 3).
8. **Python 3.9.** `tools/py39_lint.py` on the final tree: 573 files, 0 violations. CI's Python 3.9 legs passed on
   main [d8d74de] and on #22's [5dcf85d]. The integrated tree itself never ran under a real Python 3.9.

**CI before the merges**, as read on 2026-12-03 at 15:27 UTC and again before each merge on 2026-12-04 (`gh pr checks`,
`gh run list`; the informational "wall-clock bounds alone" jobs do not count):

| ref | result |
|---|---|
| main [d8d74de] (run 47047774223) | unit suite and spec sample green on all 4 configurations; the informational perf job failed on both systems (2.3) |
| [#19] [7bd6e30], [#20] [ae99b32], [#21] [fe1b70a] | green: every unit-suite and spec-sample leg passed in the push and pull-request runs |
| [#16] [cffab0f] (runs 47137041671, 47137053273) | green except three Windows suite runs, which hit GitHub's 3-hour job limit as expected ([#22], merged right after it, fixes that); the earlier runs on [918d1a7] and [9652568] were cancelled |
| [#22] [5dcf85d] (push run 47100250210, pull-request run 47100304271) | green: every unit-suite and slow-set leg passed in both runs, Ubuntu and Windows, Python 3.9 and 3.14; the informational perf job failed on Windows in both |
| [#23] [ffeaa3c] (runs 47100256383, 47100357820) | green: the blocking perf job with headroom 2 passed on both systems in both runs |
| [#24] [858865e] | green |

So the slow-set twins' exact equalities passed on Linux and on Python 3.9 in CI.

[f9030fd], pushed to [#21] at 15:34 UTC on 2026-12-03, was green too; [#21] merged at that commit. [#20]'s CI on
[616bcbc] (main merged in) and main's own push run on [3a53c1f] had not finished when this was written.

## 7. What waits on the owner

Each item points to a section of `HUMAN_REVIEW.md`.

1. **Merges** ("Merge state"). Done on 2026-12-04: [#19], [#21], [#24], [#16], [#22] and [#23], in that order, with
   #22 and #23 retargeted to main first. [#20]'s README conflict was resolved by merging main into its branch. [#20]
   merges next, and this report's PR [#25] last.
2. **Branch deletions** (2.2). The `git push origin --delete` commands are listed. Most can run now;
   `docs/readme-refresh` waits on [#20], and `docs/fix-report` on this report's PR.
3. **Required status checks on main** (2.3). Not set yet; this waits on the owner. The ruleset "Protect main" (id
   28634961) has only `deletion` and `non_fast_forward`, so a red CI job blocks nothing. Require these 14 checks, named
   as in main's CI run on [3a53c1f], with "Require branches to be up to date" off:

   ```text
   unit suite normal (ubuntu-24.04, Python 3.9)
   unit suite normal (ubuntu-24.04, Python 3.14)
   unit suite normal (windows-latest, Python 3.9)
   unit suite normal (windows-latest, Python 3.14)
   unit suite strict (ubuntu-24.04, Python 3.9)
   unit suite strict (ubuntu-24.04, Python 3.14)
   unit suite strict (windows-latest, Python 3.9)
   unit suite strict (windows-latest, Python 3.14)
   slow set (ubuntu-24.04, Python 3.9)
   slow set (ubuntu-24.04, Python 3.14)
   slow set (windows-latest, Python 3.9)
   slow set (windows-latest, Python 3.14)
   wall-clock bounds (ubuntu-24.04, headroom 2)
   wall-clock bounds (windows-latest, headroom 2)
   ```

   On GitHub: Settings > Rules > Rulesets > Protect main > Require status checks to pass > Add checks. Or run
   `gh api -X PUT repos/kingkeanu-shirani/house/rulesets/28634961 --input ruleset.json`, where `ruleset.json` holds
   all three rules: `deletion`, `non_fast_forward`, and `required_status_checks` with the 14 checks as contexts and
   `strict_required_status_checks_policy` false.
4. **Lines in the owner's local contributor notes** (untracked; `HUMAN_REVIEW.md` Phase 3, last bullet): the unit
   suite runs one leg per mode, the spec sample runs in the normal leg with `--workers 4`, and the slow set runs as
   `python tools/green_tests.py 4 "slow_*.py"`. Since [#23] merged, the line that calls the perf jobs informational
   is out of date, and `tools/run_ci_local.py` runs CI's steps.
5. **Judgement calls.**
   - 1.1: two spec edits (A-926bc611ae9158-01, T-28ff695081cd2c-01; the other three were signed off in [#15]); the
     sink-base plumbing layout (*fixed 2026-12-09*: the fittings stand on the back wall and the base has no mid
     shelf, 1.1 item 3); T-c49fadcea69182-01's tolerance (*fixed 2026-12-05*: an honest report of the robot's own
     reading passes, 1.1 item 4). The gate verdict changes need nothing more: the gate is gone and [#15] is merged.
   - 1.2: whether schema-3 tasks also get state-backed milestone credit.
   - 1.4: whether the kept skip guards need a check now that the gate is gone. *Done 2026-12-04 (owner: "do as you
     recommend"):* a skip or expected failure in a full-domain correctness run fails `tools/green_tests.py` unless its
     reason is one of the environment reasons in its `ENVIRONMENT_SKIPS`.
   - 1.5: the sight corner-cell fault (geometry:2) (*fixed 2026-12-09*: the reworked option). The owner
     accepted on 2026-12-09 that viewsheds from eyes off a cell centre run over the 0.3 ms budget (own row in
     TIER1_CAMERA 16).
   - 2.3: whether headroom 2 is right, given that part of the 1.48 comes from Phase 1's slower sight check.
   - Phase 3: whether the slow set runs nightly. (The cached drying answer was fixed in [#26]; mildew counted by
     two domains in [#30]; tank bacteria that ignored temperature in [#31].)
   - Phase 4: none left. The memo branch has a test (`tests/test_perceive.py`, 2026-12-04) and the unused imports
     were removed in [#26].
   - Phase 5: the specs not migrated; the 13 golden entries of [91bf8bf]; battery B8; small spec choices; four
     `scene_exception` escapes waiting for review records. For T-e262f715d0bd60-01 the choice was to give the
     golden's run the verifier's hold allowance or to accept that only `HOUSE_SIM_GOLDEN_ALL=1` reports it (*fixed
     2026-12-12* by a third option, fixing the reference: it held the garden gate open past its 300 s limit and now
     shuts it in time). Also decide what a migrated spec whose full-level verdict is FAIL should do.
   - 6.2 to 6.5: where to archive the removed bloat, the next helper increments, the refactor candidates,
     `tasks/examples/`, the v1 docs and old local branches.

`HUMAN_REVIEW.md` is current as of 2026-12-04 UTC.

## 8. Not checked

- The integrated tree never ran in CI, so never on Linux or under a real Python 3.9 (only the 3.9 lint ran on it).
- `green_tests.py --perf` was not run on the final tree.
- CI's spec-sample command (`run_check.py run --all --seeds 41`) was not run on the final tree; the full `--verify`
  ran instead, which covers more.
- No laptop was timed, so the audit's ~5 minute laptop target was not tested as stated.
- The CPU profile counts subprocess children, not multiprocessing workers. Since [#21], harness episodes with
  `workers` run in spawned worker processes, so tests that start workers are undercounted on the after side.
- The load during the baseline benchmark and look profile was not recorded.
- The geometric-camera sweeps (1.1) and the electrical probe saving (4.2) were measured on their own branches, not
  re-run on the final tree.
- The long steps of `tools/run_ci_local.py` were not run end to end through the script.
- The determinism hash set does not run `--workers`.
- [#24], #16's index rebuild [cffab0f] and #21's [f9030fd] were not part of the integrated tree, so no local full
  suite ran on them. Merged main, which holds them, hashes the same (section 4). `test_compiled_index` was not run
  locally on merged main, which has both #16 and #24 (the merged index equals #16's).
- Main's own CI run on [3a53c1f] and [#20]'s on [616bcbc] had not finished when this was written (section 6).

[#7]: https://github.com/kingkeanu-shirani/house/pull/7
[#8]: https://github.com/kingkeanu-shirani/house/pull/8
[#11]: https://github.com/kingkeanu-shirani/house/pull/11
[#12]: https://github.com/kingkeanu-shirani/house/pull/12
[#13]: https://github.com/kingkeanu-shirani/house/pull/13
[#14]: https://github.com/kingkeanu-shirani/house/pull/14
[#15]: https://github.com/kingkeanu-shirani/house/pull/15
[#16]: https://github.com/kingkeanu-shirani/house/pull/16
[#17]: https://github.com/kingkeanu-shirani/house/pull/17
[#18]: https://github.com/kingkeanu-shirani/house/pull/18
[#19]: https://github.com/kingkeanu-shirani/house/pull/19
[#20]: https://github.com/kingkeanu-shirani/house/pull/20
[#21]: https://github.com/kingkeanu-shirani/house/pull/21
[#22]: https://github.com/kingkeanu-shirani/house/pull/22
[#23]: https://github.com/kingkeanu-shirani/house/pull/23
[#24]: https://github.com/kingkeanu-shirani/house/pull/24
[#25]: https://github.com/kingkeanu-shirani/house/pull/25
[#26]: https://github.com/kingkeanu-shirani/house/pull/26
[#30]: https://github.com/kingkeanu-shirani/house/pull/30
[#31]: https://github.com/kingkeanu-shirani/house/pull/31
[e74e8b2]: https://github.com/kingkeanu-shirani/house/commit/e74e8b227167318ffdba1919e83fa8e40b372fc1
[d8d74de]: https://github.com/kingkeanu-shirani/house/commit/d8d74de4af9ef5ff3c35d43eced00df5f4a7a32f
[9652568]: https://github.com/kingkeanu-shirani/house/commit/9652568347767f36137178d936f44b21ffe3c8b3
[64825ed]: https://github.com/kingkeanu-shirani/house/commit/64825edf71082977ddcd1928fe44124b4794f20c
[c9554bb]: https://github.com/kingkeanu-shirani/house/commit/c9554bb4b636c7c31d3f895fcffd4cccf17a8e8f
[4fd1774]: https://github.com/kingkeanu-shirani/house/commit/4fd17748e49d28ccd1d90ab89b51882f2b45f2d5
[366a413]: https://github.com/kingkeanu-shirani/house/commit/366a413ec016cffdfd1e4dc14ce31ef54d9dc185
[21f4adc]: https://github.com/kingkeanu-shirani/house/commit/21f4adc40b3606507c5b78d0e38cf69af6a62228
[822017c]: https://github.com/kingkeanu-shirani/house/commit/822017ccc00a9d137313b903697c9e6e5ac567c1
[89a3fd6]: https://github.com/kingkeanu-shirani/house/commit/89a3fd6e221c8ee12ae8c5b33af63975615fea7b
[759a927]: https://github.com/kingkeanu-shirani/house/commit/759a92780de1ad3f296eb6152382036021fb9377
[db57818]: https://github.com/kingkeanu-shirani/house/commit/db5781838fdd00abf4322ccc2f7edc9c1126a2fd
[5a78d94]: https://github.com/kingkeanu-shirani/house/commit/5a78d940da4865dd46cde7a6d784ff542fcb52f3
[15200f4]: https://github.com/kingkeanu-shirani/house/commit/15200f4e7aff012aea4cc464f5ba5fd0738808b4
[ed7c850]: https://github.com/kingkeanu-shirani/house/commit/ed7c850514975f4663e22d84cb6500c88e1d4081
[dee2669]: https://github.com/kingkeanu-shirani/house/commit/dee26695155bfd7b17f50e204861e1b8eb6e6591
[ca78a58]: https://github.com/kingkeanu-shirani/house/commit/ca78a580018bb07dc2b3adb2832a3c0331188790
[fe6e70b]: https://github.com/kingkeanu-shirani/house/commit/fe6e70bcf6d057fb78811b2ec808585758d6498e
[47528c6]: https://github.com/kingkeanu-shirani/house/commit/47528c6a13b53e68426a942563fcec1098e053bf
[7ffd07b]: https://github.com/kingkeanu-shirani/house/commit/7ffd07b427c402a9aff42ec671ff62abee0cc135
[e7325df]: https://github.com/kingkeanu-shirani/house/commit/e7325dfa24c920b741a1f80db7e575c9a60c9bd8
[7bd6e30]: https://github.com/kingkeanu-shirani/house/commit/7bd6e306e0505f55a5dcbda733c4feb4e7a6b0b3
[fb94f3b]: https://github.com/kingkeanu-shirani/house/commit/fb94f3be1f0b211d37f3fea8b46234b235e3be32
[41e4e75]: https://github.com/kingkeanu-shirani/house/commit/41e4e7532fc0f401f3bbfaac043a9b22ff7a5ea4
[3f9580a]: https://github.com/kingkeanu-shirani/house/commit/3f9580ab40b4571edf3cd9f7a93449939a6aeab2
[09c483b]: https://github.com/kingkeanu-shirani/house/commit/09c483bc829663cf54b923ce9fb689b4f921f314
[d460176]: https://github.com/kingkeanu-shirani/house/commit/d46017618af3801a74ebfd3a60f2cb51298b44e4
[e029823]: https://github.com/kingkeanu-shirani/house/commit/e029823c29d5e06b81c4d9958e0694fc95a928c7
[e63b38d]: https://github.com/kingkeanu-shirani/house/commit/e63b38da0fecdc090d4f8cf57ee3143bca36ae8f
[99e2614]: https://github.com/kingkeanu-shirani/house/commit/99e261460c4c4dd0f00e4abd4acc9f0a08be59bd
[1360e21]: https://github.com/kingkeanu-shirani/house/commit/1360e215e04b5ea9118e5fc4e0bd9305899be202
[3902cca]: https://github.com/kingkeanu-shirani/house/commit/3902cca32681d39ce57104f18389627c9881a4ba
[da61bf2]: https://github.com/kingkeanu-shirani/house/commit/da61bf28c62036695f0ad94c295e06c066dea2c6
[df058be]: https://github.com/kingkeanu-shirani/house/commit/df058bec18ebb08c1fdb36ba0ced6273273a1330
[5dcf85d]: https://github.com/kingkeanu-shirani/house/commit/5dcf85d9a18eb006e347de6c2155d027948be27a
[ec968fb]: https://github.com/kingkeanu-shirani/house/commit/ec968fb2f56c28515b2373a6fc4098f7727f0691
[cedb4c7]: https://github.com/kingkeanu-shirani/house/commit/cedb4c729a9a88c3ed325ca03fd63305582cf833
[815894d]: https://github.com/kingkeanu-shirani/house/commit/815894d2dfd4f65307f50e911b334505b0c072b7
[cac9951]: https://github.com/kingkeanu-shirani/house/commit/cac9951de8c347e4c8d2ea7cf495a3431a709fcf
[382b758]: https://github.com/kingkeanu-shirani/house/commit/382b758437cc05add966a0dff1837a6a0d5b1ecb
[731ee67]: https://github.com/kingkeanu-shirani/house/commit/731ee679873350550037e90648ff3fbe8ffe314d
[8e06f4f]: https://github.com/kingkeanu-shirani/house/commit/8e06f4f979c2abcc2b6645373f9a609fc90039ca
[2bbecd3]: https://github.com/kingkeanu-shirani/house/commit/2bbecd3068323bfa9e76b831fe7459478344b40b
[ed9baca]: https://github.com/kingkeanu-shirani/house/commit/ed9bacaad2ed75cc317058db31a9223ffd83405f
[c8e7e06]: https://github.com/kingkeanu-shirani/house/commit/c8e7e064ebeb0235e4d97930228a67f8b79ce1de
[44cf135]: https://github.com/kingkeanu-shirani/house/commit/44cf135b4de4f469bc0ac5b7d5afe1758c2f32b8
[a8d3b72]: https://github.com/kingkeanu-shirani/house/commit/a8d3b723579a078d8f605231def0031bc7f4248b
[91bf8bf]: https://github.com/kingkeanu-shirani/house/commit/91bf8bfe975f5ed033304179a12ff917e7e71ba9
[30e5a59]: https://github.com/kingkeanu-shirani/house/commit/30e5a59a9aaa4c94e9583f0b7e5ebf09c31e750e
[98e76de]: https://github.com/kingkeanu-shirani/house/commit/98e76de037ebc52de4733d8ec550e51366c1044b
[0157054]: https://github.com/kingkeanu-shirani/house/commit/0157054b048cfa21690c2fc829709102f6f4ed0b
[ae99b32]: https://github.com/kingkeanu-shirani/house/commit/ae99b32b70e3307e3657a236c11601177ba1f1de
[d2cc142]: https://github.com/kingkeanu-shirani/house/commit/d2cc142e3f001b08054dd7a0d35b3c93d480ba05
[5eb6ded]: https://github.com/kingkeanu-shirani/house/commit/5eb6ded9107f58d58021de120852cdf7772fdf15
[2236d37]: https://github.com/kingkeanu-shirani/house/commit/2236d373bfd9839d12a82d3904789a220625dd66
[d7a3c1b]: https://github.com/kingkeanu-shirani/house/commit/d7a3c1bba3b204836719acd0d17e25c3566ae875
[8ae7507]: https://github.com/kingkeanu-shirani/house/commit/8ae7507146db54796dd268541542e97d3a001a30
[fe1b70a]: https://github.com/kingkeanu-shirani/house/commit/fe1b70a68d7e45ecd7380205502238b03273773e
[26224ed]: https://github.com/kingkeanu-shirani/house/commit/26224ed6631bb795de7c5489f91499fe4fb3b9db
[9b42c5c]: https://github.com/kingkeanu-shirani/house/commit/9b42c5c528a83f58e8be96cc2b35833ac1c73321
[cffab0f]: https://github.com/kingkeanu-shirani/house/commit/cffab0f13d6cbb3bccf0ccee7b5ffec31f2bbab4
[31a4ad5]: https://github.com/kingkeanu-shirani/house/commit/31a4ad50e55e9dd766aae11750a4b58180ecb3a1
[f9030fd]: https://github.com/kingkeanu-shirani/house/commit/f9030fd8201f4dc66b5c4318e57c8b2ca25af21b
[51a5204]: https://github.com/kingkeanu-shirani/house/commit/51a52044aabea5ddb9445276307ed81f7b8de8b6
[b9a48b5]: https://github.com/kingkeanu-shirani/house/commit/b9a48b59de833fdc3a39410a4d2e649412382db7
[f387a3a]: https://github.com/kingkeanu-shirani/house/commit/f387a3aa05f3062a32978ae638a465bf5ca2fe90
[918d1a7]: https://github.com/kingkeanu-shirani/house/commit/918d1a7f1f8724708cf44fb8c16a829d24404b0a
[ffeaa3c]: https://github.com/kingkeanu-shirani/house/commit/ffeaa3c443188499edb2dd73757724f50a742a66
[858865e]: https://github.com/kingkeanu-shirani/house/commit/858865e5186a850ef050e9f41f723887bf593508
[4ee9eda]: https://github.com/kingkeanu-shirani/house/commit/4ee9edaa48528e1bbda60714e76df05b08d87431
[8706297]: https://github.com/kingkeanu-shirani/house/commit/8706297c9138d228e8092e2b35f5e560f8900a84
[2c6531a]: https://github.com/kingkeanu-shirani/house/commit/2c6531a7954e0b746797596e2b7a1ea68f0e66e7
[3a53c1f]: https://github.com/kingkeanu-shirani/house/commit/3a53c1f3ea973acc71b27ab8284223264b093b2e
[616bcbc]: https://github.com/kingkeanu-shirani/house/commit/616bcbc7ab9034c700e6a5330b8c1d7b306c85e8
