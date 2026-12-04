# Fix baseline (Phase 0)

> Paths and commands are as they were at the measured commit. The CI runners then lived in `tools/orchestration/`;
> they have since moved to `tools/` ([#12](https://github.com/kingkeanu-shirani/house/pull/12)). `515c892` and
> `0fb991b` were earlier commits of the Phase 0 tool, replaced when it was rebased and merged as
> [#7](https://github.com/kingkeanu-shirani/house/pull/7); no branch on GitHub holds them. The after numbers are in
> [FIX_REPORT.md](FIX_REPORT.md).

The state of the repository before any audit fix: commit
[`e74e8b2`](https://github.com/kingkeanu-shirani/house/commit/e74e8b227167318ffdba1919e83fa8e40b372fc1) (the audited
commit), measured on the owner's Windows machine (AMD Ryzen 9 9950X3D, 8 usable logical CPUs, Windows 11, CPython
3.14.8). No code was changed for this report. The determinism hash tool (`tools/determinism_hashes.py`, commit
`515c892`) is new tooling for the audit's determinism rule (hash a fixed set of runs before a performance change and
get the same hashes after it); it reads the simulator and changes nothing in it.

Caveat on wall times: another job was running perception scans on the same machine for part of the suite run, so
the suite wall times below are an upper bound. Test counts and skips are not affected by that. The load during the
benchmark and the look profile was not recorded.

## Test suite

`python tools/orchestration/green_tests.py 6` (one process per test file, 6 at a time), full domain set.

| mode | wall time | tests | failures / errors | skipped | expected failures | wall-clock bounds relaxed |
|---|---|---|---|---|---|---|
| normal | 39 min 13 s | 6,467 | 0 | 16 | 1 | 27 |
| strict (`HOUSE_SIM_STRICT=1`) | 48 min 38 s | 6,467 | 0 | 16 | 1 | 27 |

The relaxed bounds are the 27 wall-clock asserts that `HOUSE_SIM_PERF_TESTS=0` turns into no-ops (CI runs this way).

Ten slowest files (seconds, one process each):

| normal | s | strict | s |
|---|---|---|---|
| test_outdoor_plants.py | 1217.0 | test_outdoor_plants.py | 1468.1 |
| test_review_cheats.py | 827.8 | test_people.py | 1051.9 |
| test_battery.py | 696.4 | test_review_cheats.py | 956.9 |
| test_people.py | 652.8 | test_battery.py | 892.1 |
| test_electrical.py | 600.8 | test_admin_inventory.py | 769.1 |
| test_review_tools.py | 572.7 | test_review_tools.py | 709.5 |
| test_gate_tool.py | 570.5 | test_food.py | 698.8 |
| test_admin_inventory.py | 486.6 | test_electrical.py | 667.3 |
| test_food.py | 402.9 | test_gate_tool.py | 543.4 |
| test_navigation_robot.py | 347.3 | test_navigation_robot.py | 460.2 |

Sum of per-file times: 13,501 s normal, 16,813 s strict.

The run's log was not kept. The command above runs both modes in one pool of 6, but these sums (30,314 s for both
modes) are more than 6 workers can do in 48 min 38 s (17,508 s). Each mode had about 6 test processes of its own
(13,501 / 2,353 s = 5.7; 16,813 / 2,918 s = 5.8), so the modes ran as two runs, one after the other or at the same
time; which one is not recorded.

**CPU cost, measured later on a quieter machine.** The wall times above include waiting for the CPU. A per-test CPU
profile of the same tree gives **3,018 CPU seconds** for the whole normal suite (102 files, 6,467 tests, 0 failures).
Its per-file wall sum was 3,214 s, so that run was hardly contended. The profile ran on `515c892` in normal mode with
`HOUSE_SIM_PERF_TESTS=0`, 4 files at a time, and counts each test's `process_time` plus its direct child processes;
process-pool workers are not counted. The suite's real cost is about a quarter of the per-file wall sum above. Slowest
files by CPU: outdoor_plants 325 s, review_cheats 239, people 177, battery 154, admin_inventory 138, electrical 138,
review_tools 130, food 113, verify_hardening 107, tools_vehicles 83. `reports/FIX_REPORT.md` compares profiles made the
same way.

### Skipped tests and expected failures (identical in both modes)

| test | kind | reason given in the test |
|---|---|---|
| test_benchmark_tool.MachineAndEnvironmentTests.test_linux_peak_memory_is_this_images_vmhwm_in_bytes | skip | "Linux /proc only" (platform: Windows has no /proc) |
| test_cleaning_hardening.TruthTests.test_clean_dirty_and_sanitized_read_the_highest_level | skip | skipIf `speech.state_truth(...)` is None: `$max:` is not implemented (B-gaming-4, a real bug) |
| test_critique_cases.MilestoneRewriteGames.test_sort_then_unsort_through_a_milestone_rewrite | expected failure | B-spec-9, a real bug: milestone credit latches after the state is undone |
| test_electrical.DetectorTests (4 tests: chirp heard from the next room, CO dose curve, and two more) | skip | "alarm sensing and alarm sounds belong to the safety domain when it is loaded" (domain-subset test; never runs in the full-domain run CI uses) |
| test_eval_splits.PackagingTests.test_real_sdist_when_setuptools_is_available | skip | "setuptools not installed" (environment: not shipped with Python 3.12+) |
| test_leaks_review.ApparentSizeTests (3 tests) | skip | setUp: "the members no longer differ in size" (stale fixture) |
| test_mechanisms_hardening.WriterAndCauseTests.test_a_dog_slipping_out_by_itself_is_volition_and_a_bolt_through_the_robots_door_still_flags | skip | "the pets domain owns these draws (its own volition tags)" (domain subset) |
| test_navigation_robot.TestPassages.test_door_swing_into_people_is_controlled | skip | "mechanisms owns door leaves meeting people" (domain subset) |
| test_navigation_robot_hardening.WriterClassTests.test_a_self_closing_door_shuts_with_its_own_cause | skip | "the mechanisms / safety domains own door closers when loaded" (domain subset) |
| test_people.HearingTests.test_reduced_hearing_needs_proximity | skip | "person happens to stand next to the dock" (layout luck) |
| test_people.MetricsAndMemoryTests.test_explanation_faithfulness | skip | "no bookshelf" (layout luck) |
| test_people.SocialTests.test_video_call_frame_privacy | skip | "mail landed too near or far" (layout luck) |

These are the skips that fire in the full-domain run. The source has many more skip markers that do not fire in this
configuration (220 marker lines in 70 files); Phase 1 item 4 handles all of them.

## Benchmark: `python tools/benchmark.py --workload tiny --repeats 2`

Workload `tiny`: T-442191e0145b6b-01, oracle and random agents, 5 steps each, realistic perception.

| agent | steps/s | mean ms/step | max ms/step | peak RSS |
|---|---|---|---|---|
| oracle | 47.68 | 20.97 | 42.39 | 169.3 MiB |
| random | 62.98 | 15.88 | 24.39 | 94.5 MiB |
| both | 54.27 | 18.43 | 42.39 | - |

The oracle's figures include its shadow planning environment. The run ends with a note: the oracle case did not
succeed and diverged from its shadow run at 3 steps (T-442191's broken reference, Phase 1 item 1).

## `tools/bench_systems.py`

160 substeps, 117 systems: **3.79 ms per substep** in total. Top 10:

| system | ms/substep |
|---|---|
| climate.house | 0.778 |
| plumbing_liquids.water | 0.358 |
| thermal (period 120 s) | 0.353 |
| electrical.power | 0.272 |
| appliances_cooking.cold | 0.238 |
| appliances_cooking.tick | 0.183 |
| electrical.lights | 0.125 |
| food.safety (period 300 s) | 0.115 |
| food.thermal | 0.110 |
| pets.agents | 0.099 |

## cProfile of 20 `look` steps (geometric camera, realistic perception)

Seed 0 generated house, one warm-up look first, 20 looks timed without the profiler, then 20 under cProfile.

- **21.99 ms per look** (unprofiled).
- **13,140 `json.dumps` calls in 20 looks (657 per look)**, all from `realism.signature` (via `realism._h` and
  `realism._digest`: 657 calls each per look).
- 12,178 `copy.deepcopy` calls (609 per look).
- Cumulative time: `engine.step` 1.360 s, of which `observe` 0.584 s (realism `_observe` 0.570 s, `perceive_view`
  0.233 s over 360 calls) and end-of-step / substep work 0.370 s; `camera._info` 0.244 s over 1,720 calls.

## Determinism hash set

`python tools/determinism_hashes.py OUT.json` (cwd = the tree measured): the harness path (9 benchmark specs x 10 seeds
x oracle and random), the verifier path (`tools/evidence_replay.run_fingerprint`, 10 seeds per spec) and the world path
(5 generated houses, 48 simulated hours each, with an hourly geometric `look`).

Two runs at `515c892` (`e74e8b2` plus this tool), Python 3.14.8, 4 workers, every case in a fresh process:
**194 cases, 0 errors, digest `72584dca034c640bef68685221f791152e80e95a3d6b031ca468d9a7b9cad820` both times**, and
`--compare` reports 0 differing cases. Each run took about 11.5 minutes on the shared machine.

The tool was then fixed (`0fb991b`): its verifier digest included the record's `build_generator`, a hash of every
source file, so any code edit, even a comment, would have moved it. The digest now covers the verifier's behaviour
only (spec hash, idle projection, every seed's build, trace, steps, observations, refusals and final state). A third
run with the fixed tool at `0fb991b`: **194 cases, 0 errors, digest
`ff22e2e25300503341831e5087d7ae2f2e00d4c9eba8d22d3c6ddafcb01b2156`**. Its 185 harness and world cases equal those of
the first two runs; the 9 verifier cases differ only in that digest, and their per-seed final states are equal.
Later phases compare hash sets made with the fixed tool.

The cases: 90 oracle and 90 random harness episodes, 9 verifier fingerprints (10 seeds each) and 5 world runs. The
oracle fails 5 of its 90 episodes, all of them T-442191e0145b6b-01 (seeds 1, 2, 4, 5 and 9: the broken reference of
Phase 1 item 1); the random agent fails all 90, as expected.

Phases 1 and 5 change behaviour on purpose, so these hashes move with them. The audit's determinism rule binds the
performance and consolidation work (Phases 4 and 6): each records the hash set on its own starting commit and must
reproduce it exactly after its change.
