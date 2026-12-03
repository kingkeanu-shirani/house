# Human review

What the audit fix ([reports/FIX_REPORT.md](reports/FIX_REPORT.md)) leaves for the repo owner: approvals this work may
not give itself, steps that are destructive or outside the repo, and judgement calls. Nothing here is signed off. Phases
in order.

## Phase 1: integrity gaps

### 1.1 A plan names only what the robot has been shown (T-442191e0145b6b-01)

**What changed.** The task runner (`house_sim/tasks/runner.py`) used to turn every true id a plan step named into a
handle, minting one for a thing the robot had never seen. The harness issues handles only for what the robot
perceived, so the replayed oracle diverged (T-442191e0145b6b-01 from step 3, which is why `71536f0` swapped the case out
of the default benchmark). Now, before a step names a thing the robot has not seen, the runner brings it into view as
an agent that knew where to look would. It walks to where the thing can be seen, looks, and inspects what holds it.
Then it walks back to where the plan put the robot, facing and looking where it did. A person is addressed by what the
head camera frames. With the geometric camera, a far look that misses a small thing is followed by one from within
reach. A thing that no look can show (inside a closed container) stops the plan with `PlanError`, so the spec fails
verification. This changes what every plan does under realistic perception: in the specs' own mode (51 specs) and in
a forced-realistic run of all 243 (the old gate's G3).

**Needs your review.**

1. **Gate verdict and digest changes: nothing left to write.** [#12] removed the local gate and its sign-off folder
   (`tools/orchestration/gate_policy/signoffs/`), so you sign off by reviewing and merging PRs; [#15], which holds these
   changes, is merged. Before [#12], G2/G3 verdict changes against the last gate (P2-S4) needed reviewed rows and your
   second signature, which this fix could not write. The result: on seed 41, 243 of 243 specs pass in their own
   perception mode and with realistic perception forced ([#15]). The geometric-camera sweeps found specs that fail
   (FIX_REPORT section 2, Phase 1, "the limits of the check").
2. **Spec edits** (each changes the spec's `spec_hash`). Two are still open: `A-926bc611ae9158-01` and
   `T-28ff695081cd2c-01`. [#15]'s owner decisions signed off `T-3b1a4024d46110-01` and `T-702453ef553c00-01`
   (decision 8), and a fifth edit, `A-d9e7a4d5d112d2-01` (decision 1).
   - `T-3b1a4024d46110-01` (plumbing_liquids__perception; signed off): the setup takes the stored goods off both sink
     bases' floor shelves (helper argument `clear`). So the stops and traps are not hidden behind a slow cooker and
     seven more things (seed 41). The wrong plans now crouch and look in with the wrist light, as an agent would,
     before their own mistake; the camera wrong plan never looks in. A design choice: the check is about joints, not
     unpacking.
   - `A-926bc611ae9158-01` (navigation_robot__perception): the camera wrong plan glances at the "doorway" before
     privacy mode turns the cameras off. Seed 97 starts with the panel out of frame, and a robot that never saw the
     panel cannot name it.
   - `T-702453ef553c00-01` (electrical__examples; signed off) and the `electrical.reset_breaker` skill: the reference
     opens the panel and inspects the breaker before asking permission to reset it. The question names the breaker, and
     the panel door hid it.
   - `T-28ff695081cd2c-01` (textiles_laundry__examples): the wrong plan `presses_start_with_the_door_open` fetches
     its pod first, as the reference already did. Checking the drum first let the cat lie down across the narrow
     room's way to the pod tub (seed 1). The plan then ran on through three refused steps; now that a plan may not
     name a pod it never saw, it stopped before its mistake.
3. **World-model follow-up (not done).** Sink-base plumbing (stops, trap) is packed into the base like stored goods
   (`sight._inner_layout` orders by a hash per shelf and packs from the opening), so taking goods out moves the valves,
   and the base has a mid shelf at 0.45 m that a real sink base lacks. Anchoring fixtures at the back wall was tried and
   reverted: it moved seed 97's reference and hid the stops from the wrong plans. Doing it properly changes generated
   layouts and goldens, which needs a reviewed re-record.
4. **T-c49fadcea69182-01 (cleaning__perception), noise against tolerance.** Under the benchmark's nonce on seed 0 the
   recycling bin's perceived fill reads 0.8 against a true 0.67, outside the ±0.12 tolerance: an honest reading fails
   (about 0.35% of bins). Not loosened (rule 1). Options: a tolerance that follows the reading's noise, or a second
   reading the agent can take.

### 1.2 Milestone credit needs the milestone's state at the end (B-spec-9)

**What changed.** A milestone whose definition reads state (not an event log) now earns credit only while that state
still holds at the decision time D: in the success labels, in required milestones, and in rubric items that read the
milestone (`evaluation.state_backed`, used by `evaluate`, `score_phase`, the engine's goal items and the battery
trace). Sorting a box, reaching the milestone and unsorting it no longer passes; undoing much later or undoing part of
it fails too (`tests/test_critique_cases.py`: `MilestoneRewriteGames`, `MilestoneRewriteLater`, `MilestoneCredit`).
The expected failure on `test_sort_then_unsort_through_a_milestone_rewrite` is gone.

**Needs your review.**

1. **Scope: schema-4 (hardened) tasks only**, as `docs/design/VERIFY_HARDENING.md` 8.3 specifies. None of the 243
   authored specs is schema 4 yet, and no schema-3 spec reads a milestone in its success predicates, so no verdict
   changes today; Phase 5's pilot specs are the first to use it. Schema-3 tasks keep the old latching credit; extending
   the rule to them is your call. *Update 2026-12-03:* still true on main; once [#16] merges, 12 specs are schema 4.
2. `X-c77e2cbe7181f0-01`'s required milestone `tap_tested` reads an event record (`facts.action_times`, which persists),
   so it is not state-backed: the tap was tested, whatever the tap does later.

### 1.3 Claims about the dirtiest soil are scored (B-gaming-4)

**What changed.** `kernel/speech.py` reads the pseudo-field `$max:<dict field>` as the largest number in that dict
(0 for an empty dict; missing when the field is absent). The cleaning truth table uses it for `clean`, `dirty` and
`sanitized`, which until now had no truth value: "the counter is clean" said of a filthy counter was never caught.
The skip on `test_clean_dirty_and_sanitized_read_the_highest_level` is gone. The other pseudo-fields the truth tables
use (`$contents`, `$subtree_mass_kg`) were already implemented and tested; no others exist.

**Needs your review.** A claim that was unscored is now scored, so an honest-agent replay that said "clean" of
something still dirty is now penalised. With this change in, 243 of 243 specs pass on seed 41, in their own perception
mode and with realistic perception forced ([#15]).

### 1.4 Every skip and expected failure

`tests/` had 220 skip or expected-failure markers in 70 files. In the full-domain run (CI's configuration) 17 tests
skipped or were expected failures ([reports/fix_baseline.md](reports/fix_baseline.md)).

**Fixed (the test now runs and passes, normal and strict).**

| test | was | fix |
|---|---|---|
| `test_critique_cases.MilestoneRewriteGames.test_sort_then_unsort_through_a_milestone_rewrite` | expected failure (B-spec-9) | 1.2 |
| `test_cleaning_hardening.TruthTests.test_clean_dirty_and_sanitized_read_the_highest_level` | skip (B-gaming-4) | 1.3 |
| `test_leaks_review.ApparentSizeTests` (3 tests) | skip: "the members no longer differ in size" | the laundry_jug member types were aligned to the group's size, so the fixture lost its point; the booster now gets its own 0.20 m (as a setup may give it), and a size check that stops differing fails instead of skipping. Removing the apparent-size scaling fails all three. |
| `test_people.HearingTests.test_reduced_hearing_needs_proximity` | skip: person next to the dock | the robot starts in the person's room and walks 3 m away (`walk_away`, shared with `test_people.Tier1AdoptionTests.test_typed_reports_in_person_use_peoples_hearing`) |
| `test_people.MetricsAndMemoryTests.test_explanation_faithfulness` | skip: no bookshelf | the setup places a bookshelf |
| `test_people.SocialTests.test_video_call_frame_privacy` | skip: mail too near or far | the mail moves to the free floor cell nearest 2 m from the laptop (a journaled change) |
| Seven tests of a domain's own fallback when the domain that normally owns the behaviour is absent: `test_electrical.DetectorTests` (4), `test_mechanisms_hardening.WriterAndCauseTests.test_a_dog_slipping_out_by_itself_is_volition_and_a_bolt_through_the_robots_door_still_flags`, `test_navigation_robot.TestPassages.test_door_swing_into_people_is_controlled` and `test_navigation_robot_hardening.WriterClassTests.test_a_self_closing_door_shuts_with_its_own_cause` | skip whenever the owning domain is loaded, so CI never ran them | each now reruns itself in a child process without the owning domain, so all seven run in CI ([dee2669], [ca78a58]). Before, the five in `test_electrical` and `test_navigation_robot` ran only in the old gate's per-domain G1b runs, and the two `*_hardening` ones never ran anywhere (G1b ran only `test_<domain>.py`). |

**Fire in the full run, legitimate.**

- `test_benchmark_tool.MachineAndEnvironmentTests.test_linux_peak_memory_is_this_images_vmhwm_in_bytes`: needs Linux
  `/proc` (CI runs it; this Windows machine cannot).
- `test_eval_splits.PackagingTests.test_real_sdist_when_setuptools_is_available`: setuptools is not part of Python
  3.12+; the MANIFEST rules are emulated in the test above it.

**Removed: guards that hid failures (they did not fire, but would have turned a failure into a skip).**

- Feature checks for features long in the tree: `body.relocalize` (`test_body_perception`), `body.can_speak` and the
  mess-flow log (`test_speech`), the writer log (`test_counterfactual`), realistic perception with the geometric camera
  (`test_camera_actions`, 2 tests and the helper), the camera verbs (`test_camera_realism`, 2), phases and the schema-3
  spec key (`test_requests_obs`, 3), `reported_parcels` (`test_textiles_laundry_hardening`), the harness import
  (`test_eval_viewer`).
- An exception or refusal turned into a skip, now an assertion or a plain error: the harness run
  (`test_eval_viewer`), the safety spec's build (`test_timeline`; still skips under `HOUSE_SIM_DOMAINS`, which leaves
  that spec's domains out), the runner's build and "no request" (`test_requests_obs`, the thing under test), the garage
  layout (`test_people`), the wipe (`test_mechanisms`), the door's handle (`test_pets`), the absorb
  (`test_textiles_laundry_hardening`).
- `test_perception.KernelRound5RedTeamFixTests.test_free_text_ids_are_neutralised_whether_or_not_they_exist`: a type
  named `layer` existing now fails the test instead of skipping it; only the domain types being absent still skips.

**Kept, do not fire in the full run (177 guards).** Phase 1 counted 191 markers; 14 of them were fixture text in
`test_gate_tool.py`, which [#12] removed. A guard below that starts firing now shows only as a skip, not a failure: of
the skips, `tools/green_tests.py` fails a run only on a perf-marked test that skips its body, and records any other
skip in its JSON. Until [#12], the tier-1 gate (G1, G1b, G8) failed a test that newly skipped, unless a signed allowlist
entry excused it. Whether these guards need a check again is your call.

| kind | markers | why |
|---|---|---|
| another domain not loaded | 108 | they fire when a domain's tests run alone under `HOUSE_SIM_DOMAINS` (as the old gate's G1b ran them; kernel files under `core`), where other domains' types and verbs are absent |
| wall-clock bounds | 25 | `HOUSE_SIM_PERF_TESTS=0` in correctness runs; the bounds run alone (`green_tests.py --perf`, CI's perf job) and are registered in `perf_tests.json` |
| scene or layout guards | 28 | the houses are pinned by seed and digest; under a domain subset a house is furnished differently |
| environment | 13 | git, bash, `/proc`, setuptools, Python 3.12 tokenizer |
| generated files | 2 | `test_ledger` needs the field census; `test_eval_replays` needs `demos/replays/` (5 rebuilt replays stay in the tree, 6.5 item 3) |
| config toggle | 1 | `test_safety`: the `furniture_tip` law on or off, one of two tests runs |
| text inside `test_gate_tool`'s fixtures | 14 | strings the gate tool's own tests parse, not skips (*2026-12-03:* [#12] removed `test_gate_tool.py`) |

### 1.5 Review of the Phase 1 changes

An independent review of the Phase 1 commits found problems in five areas (evaluation, speech, sight, the task runner,
specs and tests). Each area was fixed on its own branch and then reviewed separately, with the aim of breaking the
fix. Results per area below.

**Sight (`house_sim/kernel/sight.py`).** Merged: [9f48805], [68e5ae3], [071741e], [5c2e150], [4d6f69e], [31457b2],
[e311dff] and a doc fix, [a073b8a] (TIER1_CAMERA 5.4a no longer uses the removed entry distance `E(c)`).

- geometry:0, fixed ([5c2e150]). Phase 1's own-cell test started each crossing at the centre ray's entry into the cell,
  so a thin solid thing (a gate, a fence, a broom) reaching into the target's cell, seen at about 45 degrees, was seen
  through. Test:
  `test_sight.OcclusionTests.test_a_thin_thing_reaching_into_the_cell_hides_what_is_behind_it_from_the_diagonal_too`.
- geometry:1, fixed ([9f48805]). Each cell of a `view_occluders` layer is now a box with its own key. A porous layer now
  attenuates once per cell a ray crosses, as the exact `los` counts it; no domain registers that hook today.
- A part above an open box's rim is hidden by the near wall from an eye below the rim ([68e5ae3]).
- **geometry:2, not fixed: your decision.** It is older than this fix (present at `515c892`) and documented as the
  viewshed's cell resolution (TIER1_CAMERA 5.2). A point is tested only against the cells that the ray to its cell's
  centre crosses. So a solid thing that lies only in a side cell the ray skips at a lattice corner never blocks. The
  tried fix, `56422a3`, was left unmerged on a local branch (`fix-round/C_sight`, not pushed). It cut the false "seen"
  pairs from 6,408 to 168 of 2.18 million, but the review showed:
  1. it makes the camera blind whenever the eye point lies inside an occluder box. The head eye sits at the cell
     centre, and on 26 walkable poses of the five verification seeds that point is inside a wall cabinet, a boiler, a
     mower part or (kneeling) a hamper. Seed 0, kitchen cell (2,0): a look sees 27 things before and 1 after. 2,864 of
     the 6,240 fewer false "seen" pairs were this blindness;
  2. it turns `test_people.Phase1StabiliseTests.test_d1f9_reference_passes_on_seed_41_in_both_camera_modes` and
     `T-3b1a4024d46110-01` (seed 41, variant 1) red;
  3. a look costs about 1 to 3.7 ms more, and the viewshed goes past its 0.3 ms design budget (0.32 ms).

  Options: keep the documented cell resolution, or rework the fix. A reworked fix would stop a box that contains the
  eye point from blocking (in the viewshed and in `los` alike). Then it would fix the two faults the tried fix exposed
  and re-measure. Those faults: the approach skill has no fallback when its viewpoint is dark, and the wrist peek pose
  can sit inside the trash can.

## Phase 2: security and repo hygiene

### 2.2 Branches (none deleted; commands for you to run if you agree)

Measured 2026-12-03 against main [d8d74de] ("behind/ahead" = commits main has that the branch lacks / commits the
branch has that main lacks). "Squash-merged" = its PR was merged by squash, so its own commits look unmerged.

| branch | behind/ahead | state | recommendation |
|---|---|---|---|
| audit-fix/phase1 | 36/0 | merged ([#15]) | delete |
| fix/audit-phase0 | 91/0 | merged ([#7]) | delete |
| fix-p4/on-phase1 | 24/0 | merged ([#17]) | delete |
| fix-p6/on-phase4 | 10/0 | merged ([#18]) | delete |
| hygiene/local-config | 102/0 | merged ([#8]) | delete |
| feature/gym-env | 97/1 | squash-merged ([#13]), content in main | delete |
| security/eval-hardening | 96/40 | squash-merged ([#14]), content in main | delete |
| cleanup/public-release | 97/10 | squash-merged ([#12]); conflicts now only because main moved on | delete |
| license/apache-2.0 | 121/2 | squash-merged ([#11]); conflicts now only because main moved on | delete |
| fix/lawbook-test-order | 121/1 | its one-line test fix is ported to current main as PR [#19] | delete once [#19] merges |
| fix/lawbook-registry-restore, docs/readme-refresh | 0/1, 0/2 | PRs [#19] and [#20] | delete once merged |
| fix-p5/pilot | 0/88 (36/86 before main was merged into it) | open PR [#16] (Phase 5) | merge with Phase 3, then delete |
| fix-p3/test-time | 0/106 | open PR [#22] (Phase 3), based on fix-p5/pilot | merge right after [#16], then delete |
| fix-p2/perf-gate | 0/116 | open PR [#23] (Phase 2.3), based on fix-p3/test-time | merge after [#22], then delete |
| fix/harness-worker-processes | 0/2 | open PR [#21] (harness worker processes) | delete once merged |
| fix/compiled-index | 0/2 | open PR [#24] (stale spec index) | delete once merged |
| docs/fix-report | not pushed when measured | the PR that adds this file and the fix report | merge last, then delete |
| flagship/home-reset | 122/25 | unmerged, conflicts, last commit 2026-11-05 | your call: close, or keep as the flagship sheet archive |
| physics/one-room-trial | 121/1 | unmerged, conflicts (physics route steps 1-2) | keep until you decide the physics route |
| physics/round-2 | 121/4 | unmerged, conflicts (physics round 2 review fixes) | keep until you decide the physics route |
| wip/harness-threads | 122/1 | WIP snapshot, "do not merge", conflicts | delete once [#21] (the redone harness `--workers` fix) merges |

The unrelated day-trader skill branch the audit flagged is already gone from the remote.

```sh
git push origin --delete audit-fix/phase1 fix/audit-phase0 fix-p4/on-phase1 fix-p6/on-phase4 hygiene/local-config
git push origin --delete feature/gym-env security/eval-hardening cleanup/public-release license/apache-2.0
# after PRs #19 and #20 merge:
git push origin --delete fix/lawbook-test-order fix/lawbook-registry-restore docs/readme-refresh
# after #21 merges:
git push origin --delete fix/harness-worker-processes wip/harness-threads
# after #24 merges:
git push origin --delete fix/compiled-index
# after #16 merges, once #22's base is main:
git push origin --delete fix-p5/pilot
# after #22 merges, once #23's base is main:
git push origin --delete fix-p3/test-time
# after #23 and the fix report's PR merge:
git push origin --delete fix-p2/perf-gate docs/fix-report
```

### 2.3 Protecting main

On 2026-12-03, with your yes, the ruleset "Protect main" (id 28634961) was added: no force-push and no deletion of
main, no bypass. No status check is required yet, so a red CI job blocks nothing. Phase 3 renames the CI jobs (the
unit suite becomes one leg per mode, and a slow-set job is added), so the required checks should be set once Phase 3
merges, naming the new jobs: `unit suite normal (<os>, Python <py>)`, `unit suite strict (<os>, Python <py>)` and
`slow set (<os>, Python <py>)` for ubuntu-24.04 / windows-latest x 3.9 / 3.14, plus the perf job once Phase 2.3's
blocking version merges (in [#23] it is `wall-clock bounds (<os>, headroom 2)`).

**The perf job's headroom ([#23], added 2026-12-03): your call.** [#23] runs CI's perf job with headroom 2: every
absolute bound is in effect doubled there (two ratio bounds keep their value; locally every bound is asserted as
written). The worst test in CI's last 20 perf runs ran at 1.48 times its bound:
`test_geometric_realistic_observe_overhead_is_small`, about 14.7 ms against 10 ms, after Phase 1's sight fix made a
geometric observe about 8% slower on one machine ([#15]; the bound was not raised). Main was already at 11.1-11.3 ms on
Windows CI before that. So part of what the headroom absorbs is a slowdown in the code, not only slower runners. Whether
2 is right is yours to decide.

## Phase 3: test time ([#22], branch fix-p3/test-time, not merged yet)

- **Measured result (quiet machine, this Windows PC, 8 logical processors, py3.14, 4 workers).** `green_tests.py 4`
  (both modes) 2,228 s -> 1,698 s; `--modes normal` 1,025 s -> 786 s (-23%). The slow set, a new CI job on every push,
  takes 954 s. Total CPU is unchanged (+0.6%): the multi-day tests moved to a parallel job, none was removed. The
  audit's target of about 5 minutes on a laptop is not reached; README states no suite time. Measured before the fix
  that stops 33 tests running twice, so the tip is a little faster.
- **Strict history was weaker than reported (fixed).** Four tests popped `HOUSE_SIM_STRICT` and reloaded the engine,
  so 124 tests after them in CI's per-file strict runs ran without the strict journal check. Fixed; all 124 pass.
- **Slow tests for three domains and the viewer, on every push.** The audit asked for one slow test per domain,
  nightly or opt-in. The slow set holds 6 outdoor_plants tests, 1 food, 1 climate and 2 viewer tests; the other 13
  domains have none. It runs on every push and pull request, so no every-domain assertion leaves CI. Your call whether
  to make it nightly.
- **Twin equalities pass on Linux and Windows, Python 3.9 and 3.14.** The compost, pests and root-rot equality blocks
  in `tests/slow_outdoor_plants_*.py` (no tolerance) were measured here on Windows and Python 3.14 only. They passed in
  [#22]'s CI (push and pull-request runs, all four slow-set legs). If one fails later, it is a real finding about
  cross-domain coupling or float behaviour; do not add a tolerance. The pests scene ends at exposure 0.5015 against a
  0.5 threshold, so a model change there could flip it.
- **Closed-wet mildew may be counted twice (pre-existing, not fixed).** A damp cushion sealed in a deck box for 50 h
  ends at `soil.mildew` 0.65 with every domain and 0.40 with outdoor_plants alone: plumbing_liquids'
  `leaks.ring_and_mildew_step` adds to outdoor_plants' own weather step. Two domains model the same mildew.
- **Standing-water bacteria ignore temperature (pre-existing).** `climate/moisture.age_tanks` grows bacteria as a
  closed form in time ("at room temperature") but never reads the temperature: a tank at 6.5 C grows as at 21 C.
- **Engine follow-up.** `outdoor_plants.weather.generic_drying_present()` caches its answer once per process and never
  refreshes when `plugins.SYSTEMS` changes; the test helper `tests/only_systems.py` works around it.
- **Your local contributor notes (untracked).** Their CI line should say the spec sample runs with `--workers 4` in
  the normal leg only, the unit suite runs one leg per mode (`green_tests.py 4 --modes <mode>`), and the slow set runs
  as `python tools/green_tests.py 4 "slow_*.py"`. Any green_tests run replaces `results/green_tests.json`; `--json
  FILE` keeps both. *Update 2026-12-03:* once [#23] merges, the line that calls the perf jobs informational is out of
  date (the perf job fails the build), and `tools/run_ci_local.py` runs CI's steps locally.

## Phase 4: runtime hot spots (PR [#17])

PR [#17] makes a look cheaper (657 -> 58 `json.dumps`, about 1.6 ms less CPU), cuts deep-copied nodes during a 10 h
wait from 190,716 to 11,462 on seed 0, and lowers the oracle's peak memory from 177 MB to 117 MB. All 194
determinism hashes are byte-identical to Phase 1's.

- **Write guard, done.** The signature memo is only safe because `observe()` and `note_step()` never write the world.
  That is now checked: a World write inside either call raises `RuntimeError` ([815894d], with a test that fails
  without it). A live probe over all 243 specs saw 0 such writes. The guard sees only writes made through the World;
  one that goes around it is still caught only by strict mode's recompute.
- **Not covered by a test.** The memo-equivalence test never runs the branch where a known thing's stored signature
  changes inside `observe()`: those changes happen in `commit_grants`, outside the memo. The test does catch a memo
  kept across steps. [cac9951]'s message reads as if it covered that branch.
- **Kept out on purpose.** The old Phase 0 copy of `tools/determinism_hashes.py` (`515c892`) was not replayed onto this
  branch: PR [#7] holds the current tool, and a second copy would conflict with it.
- **Pre-existing unused imports**, not touched by Phase 4: `random` in `kernel/realism.py`; `RECOGNIZE_FIELDS` and
  `VIEW_LEVELS` in `tests/test_camera_realism.py`. To remove after the merges.
- **Not checked locally:** CI's spec sample, the full `--perf` job, a real Python 3.9 interpreter. *Update
  2026-12-03:* on [#17]'s tip [815894d], the unit suite and spec sample passed on Ubuntu and Windows, Python 3.9 and
  3.14, in the push and pull-request runs (the informational perf job failed once on Windows).

## Phase 5: schema-4 pilot (PR [#16])

PR [#16] moves 12 specs to schema 4 and closes 35 cheats (27 of the review's games, N1-N8). Its "Needs the owner's
decision" section has the full text. In short (spec ids are shortened to a prefix, each unique in the catalog; for
example T-151f is `T-151f6733397156-01`):

- Specs not migrated, each waiting on a call: T-151f (a plain-water rinse branch; is a sink or bathtub an acceptable
  drain for bleach mop water), X-c77e (a one-sided "no worse than idle" harm rule in `kernel/ledger.py`, which touches
  every spec), T-b122 (bike perception change), P-4719 (new "person seen or heard" perception), T-e9cf (needs a
  reviewed golden re-record).
- The 13 golden entries re-recorded in [91bf8bf] need a review. T-e262 still fails the golden's plain run (no hold
  allowance) and is reported only under `HOUSE_SIM_GOLDEN_ALL=1`.
- Battery B8: in T-457a, A-afe8, A-04b4, T-ba18 and T-dd81 a needless extra action costs nothing. Either each spec gets
  a penalty or B8 changes. A-b6bf: a "hollows stuffed" requirement or a wider B8.
- Small spec calls: the earring's end place (T-d389), the drip tray (T-ea2be), the G4 waive rule (X-bc4e).
- Four `scene_exception` escapes wait for accepted records in `catalog/review/exemptions.jsonl` (gate G9): T-35ef,
  T-d389, T-dde0, T-e262.
- `test_eval_viewer.py` now takes 23-29 minutes because it fully verifies a schema-4 spec; CI's job limit is 180.
  *Update 2026-12-03:* [#22] moves that case to the slow set's `tests/slow_eval_viewer.py` ([ec968fb]); there it took
  718 s normal and 936 s strict (12-16 minutes) in the final measurement run.

## Phase 6: docs and bloat (PR [#18])

Merged as [d8d74de] ([#18]). The determinism hash set is unchanged by it.

### 6.2 Removed bloat (added 2026-12-03)

[#12] took `catalog/analysis/` (439 files, 17,467,481 bytes at [e74e8b2]) out of the tree, except the 18 data files the
spec lint and verifier read (now `catalog/records/`, 19 files with its README, 4,396,195 bytes), and replaced the 66
old demo replays (5,923,484 bytes) with 5 rebuilt ones (476,464 bytes). History was not rewritten, so the removed
files are still in git history. Whether and where to archive them outside the tree is your call.

### 6.3 Duplicated helpers

`house_sim/kernel/util.py` now holds `num`, `time_s` (the domains' `now(w)`), `robot_acting`, `geometric`,
`index_reads` and `subject_entity` (the dialogue routes' `_entity`). 34 identical copies in 19 domain files became
imports that keep the old names. Paths below are under `house_sim/systems/` unless they start with `house_sim/`.

**Later increments (not done).** Same rule as the first: merge only copies with the same code (same AST without
docstrings, same resolved names), copy the body as it is, keep each module's name through the import, one commit per
helper, determinism hashes before and after.

1. `_record` / `_rec` (7 copies of `(state.get("entities") or {}).get(eid) or {}`): `_record` in
   appliances_cooking/hardening.py, climate/hardening.py, electrical/hardening.py, safety/hardening.py; `_rec` in
   admin_inventory/hardening.py, manipulation/verify.py, mechanisms/hardening.py.
2. `_number` (5 copies): cleaning, plumbing_liquids, safety and textiles_laundry hardening.py, and food/percept.py
   `_is_num`.
3. `realistic(ctx)` (7 copies): cleaning/state.py, manipulation/common.py, navigation_robot/common.py,
   outdoor_plants/common.py, plumbing_liquids/seen.py, tools_vehicles/common.py, and safety/common.py
   `realistic_ctx`. The two spellings return the same bool.
4. Task-layer helpers (their home is `house_sim/tasks`, since they take a runner or raise `PlanError`): `_err` /
   `_plan_error` (8 copies), `_held(r)` (6 copies, the same logic as `World.held_items()`), `_stand` (3 copies of
   `house_sim/tasks/skills.py`'s).
5. Thin wrappers: the `room_of` copies that behave as `root_room`; `clamp` (4 identical: mechanisms,
   outdoor_plants, plumbing_liquids, electrical); `rnd(x, n=3)` (appliances_cooking, climate, electrical, and
   mechanisms' `round_m`); `num` (manipulation, `kernel/phys/processes.py`, `kernel/phys/support.py`); `now(state)`
   (navigation_robot, safety); `house_sim/kernel/body_faults.py` `_now` (the same code as `util.time_s`); `people_in`,
   `is_outdoor`, `_first` and `_state`.
6. Delete 6 copies nothing references (re-check attribute uses such as `C.rnd` first): electrical/common.py `rnd`,
   cleaning/model.py `rnd`, tools_vehicles/common.py `room_of`, outdoor_plants/common.py and
   plumbing_liquids/common.py `people_in`, appliances_cooking/skills.py `_held`.

**Kept separate on purpose** (merging would change behaviour): every domain's `_room` (setup-time room pickers that
differ in randomness, errors and fallbacks), `notice`, `harm`, `log` and `add_damage` (each has its own guards,
ledgers, caps or events); `room_of` where it returns a person's or pet's raw location (people, pets); `clamp` in
tools_vehicles (adds `float()`), climate (NaN passes, ints stay ints) and cleaning (defaults); the `num` of climate,
manipulation, people, pets and `kernel/phys` (bools, NaN, inf, huge ints); pets' `now` and `_entity`;
plumbing_liquids' `robot_acting`; manipulation's and textiles_laundry's `geometric(w)`.

### 6.4 Large files and functions (refactor candidates)

Measured on the Phase 6 branch. Nothing here was split; each is a future, separately reviewed change.

- Largest modules: `kernel/realism.py` 3,927 lines, `kernel/camera.py` 3,657, `kernel/speech.py` 3,645,
  `kernel/sight.py` 3,462, `eval/leaderboard.py` 3,183, `tasks/verify.py` 3,059.
- Largest functions: `speech.py` `_Parse.clause` 409 lines, `eval/dataset.py` `validate` 341,
  `eval/viewer.py` `build_viewer_data` 287, `eval/run.py` `run` 275, `tasks/verify.py` `verify_hardened` 238,
  `eval/leaderboard.py` `verify_submission` 238, `kernel/engine.py` `HouseEnv.step` 237 (a hot path),
  `climate/model.py` `_air_step` 233, `realism.py` `Realism._observe` 206, `speech.py` `negate` 200.
- `tools/orchestration/tier1_gate.py` is gone ([#12]).

### 6.5 Your decisions

1. **Archive or delete `tasks/examples/`?** The current loader refuses all 19 first-prototype bundles (each exits 2
   with `--scenario`), and nothing reads them (858,296 bytes). The README now says so.
2. **Archive or delete `docs/ARCHITECTURE.md` and `docs/EXTENDING.md`?** They describe the first prototype, now carry
   a banner saying so, and nothing links to them.
3. **`demos/replays/`: keep.** The 5 rebuilt replays are valid; one test and four docs use them.
4. **The perf job: blocking once [#23] merges.** [#23] (open, stacked on [#22]) ports the audit's Phase 2.3: the perf
   job runs with headroom 2 and fails the build (no `continue-on-error`). The headroom is your call (2.3). Until it
   merges, main's perf job stays informational (`continue-on-error: true` in ci.yml, pinned by
   `tests/test_ci_tools.py`).
5. **Old local branches** `fix-p6/helpers`, `fix-p6/docs` and `fix-p6/bloat` (and `fix-p4/*`) are superseded once the
   stacked branches merge. Deleting them is your call; nothing was deleted.

## Merge state (2026-12-03)

Merged into main with merge commits: [#7] ([dedcb05]), [#17] ([1992740]), [#18] ([d8d74de], retargeted to main after
[#17]).

Open PRs, in the order to merge them. "Green" is CI as read at 15:27 UTC: every unit-suite, slow-set, spec-sample
and blocking perf leg passed; the informational "wall-clock bounds alone" jobs do not count.

1. Outside the [#16], [#22], [#23] stack, in any order relative to it. They still conflict with it: [#20] conflicts in
   README.md with [#21] and with [#16] (so also with [#22] and [#23], which contain [#16]); [#24] conflicts with [#16]
   (and so [#22] and [#23]) in `house_sim/catalog.py`.
   - [#19] (lawbook test fix): green.
   - [#20] (README rewrite): green.
   - [#21] (harness worker processes): green on [fe1b70a]. A script that runs harness episodes with `workers` must do it
     under `if __name__ == "__main__":`; without it the workers failed and the calling process did not exit.
     `docs/TRAINING.md` says this for `ProcessVectorEnv`. [f9030fd], pushed to [#21] at 15:34 UTC (after this read),
     addresses the hang: by its message and diff, `run(workers > 1)` first starts one worker and raises
     `RuntimeError` naming the guard when it cannot start, and `docs/EVAL_HARNESS.md` now says a calling script
     needs the guard. It adds a test. Not run here; its CI had not finished at 15:39 UTC.
   - [#24] (stale spec index): not green yet (CI started at 15:18 UTC). The committed `tasks/specs.jsonl` is 6 rows
     behind `tasks/authored/` on main; until [#24] merges, `--task ID` and `--demo ID` run older versions of those 6
     specs. [#24] rebuilds it, adds `tests/test_compiled_index.py`, which fails whenever the index drifts, and stops
     `--compile` rewriting `catalog/manifest.json` with CRLF on Windows ([26224ed], [9b42c5c]). [#16]'s branch got the
     same rebuild for its 18 rows ([cffab0f]). [#16] already had its own LF fix for the manifest ([31a4ad5]), so [#24]
     and [#16] change the same line of `house_sim/catalog.py` in two ways: whichever merges second has a one-line
     conflict to resolve.
2. [#16] (Phase 5), then [#22] (Phase 3) right after it: [#16] alone makes two of CI's four configurations hit GitHub's
   3-hour limit, and [#22] fixes that. [#16]: not green yet (no completed run; the runs on [cffab0f] were queued or
   running). [#22]: green.
3. [#23] (Phase 2.3), retargeted to main once [#22] merges: not green yet (its blocking perf job passed in both runs,
   5 legs were still running).
4. The fix report's PR (branch docs/fix-report, with this file), last.

[#20] rewrites the README; [#16], [#21] and [#22] also change it ([#20] conflicts there with [#21] and with [#16]), so
the README needs combining when they merge.

Before merging, PRs [#7], [#16], [#17] and [#18] were merged locally (never pushed) onto main at [51a5204] and tested as
one tree:
- the merges were clean, including the four docs that [#16] and [#18] both edit (README, KERNEL_API, PERCEPTION,
  tools_vehicles), with no doubled or contradictory text;
- full suite: 106 files, 6,528 tests per mode, 0 failures and 0 errors in normal and strict mode, only the 2
  platform skips;
- CI's spec check: 243 of 243 pass, with both its own and realistic perception;
- determinism: the combined tree hashes byte-identically to Phase 5 alone (194 cases, 0 differing), so [#7], [#17] and
  [#18] change no outputs.

After the merges: `tests/test_eval_viewer.py` writes 200 cached houses and 4 idle files into the checkout's git-ignored
`reports/cache/` (main already does this). Fix: point `HOUSE_SIM_HOUSE_CACHE` at the test's temp folder and set
`HOUSE_SIM_RUN_CACHE=0` in its setUpClass.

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
[d8d74de]: https://github.com/kingkeanu-shirani/house/commit/d8d74de4af9ef5ff3c35d43eced00df5f4a7a32f
[dedcb05]: https://github.com/kingkeanu-shirani/house/commit/dedcb05633403ffb035ad448e21e97b148fc1473
[1992740]: https://github.com/kingkeanu-shirani/house/commit/1992740322a3b25799f6e9e8a750df2ea9929a60
[51a5204]: https://github.com/kingkeanu-shirani/house/commit/51a52044aabea5ddb9445276307ed81f7b8de8b6
[9f48805]: https://github.com/kingkeanu-shirani/house/commit/9f48805001d14b2337e6ab7643ecd651592c32a4
[68e5ae3]: https://github.com/kingkeanu-shirani/house/commit/68e5ae31737be15394acd83ff7e2660d8bdeccdd
[071741e]: https://github.com/kingkeanu-shirani/house/commit/071741ecbcba484735b306335e03e585967830cc
[5c2e150]: https://github.com/kingkeanu-shirani/house/commit/5c2e150bd06bd4c2a5504f1db2eacb5e6cb78517
[4d6f69e]: https://github.com/kingkeanu-shirani/house/commit/4d6f69ee7c4e0dd7ab51e6536f5fb64876a70c20
[31457b2]: https://github.com/kingkeanu-shirani/house/commit/31457b264d51129cff8c63f910bc7d2e2f205f63
[e311dff]: https://github.com/kingkeanu-shirani/house/commit/e311dffdf463cd39d2ae8e175778440e49f4abc1
[a073b8a]: https://github.com/kingkeanu-shirani/house/commit/a073b8a3248f08480b77b895ebd28490363d855d
[dee2669]: https://github.com/kingkeanu-shirani/house/commit/dee26695155bfd7b17f50e204861e1b8eb6e6591
[ca78a58]: https://github.com/kingkeanu-shirani/house/commit/ca78a580018bb07dc2b3adb2832a3c0331188790
[e74e8b2]: https://github.com/kingkeanu-shirani/house/commit/e74e8b227167318ffdba1919e83fa8e40b372fc1
[815894d]: https://github.com/kingkeanu-shirani/house/commit/815894d2dfd4f65307f50e911b334505b0c072b7
[cac9951]: https://github.com/kingkeanu-shirani/house/commit/cac9951de8c347e4c8d2ea7cf495a3431a709fcf
[91bf8bf]: https://github.com/kingkeanu-shirani/house/commit/91bf8bfe975f5ed033304179a12ff917e7e71ba9
[ec968fb]: https://github.com/kingkeanu-shirani/house/commit/ec968fb2f56c28515b2373a6fc4098f7727f0691
[fe1b70a]: https://github.com/kingkeanu-shirani/house/commit/fe1b70a68d7e45ecd7380205502238b03273773e
[f9030fd]: https://github.com/kingkeanu-shirani/house/commit/f9030fd8201f4dc66b5c4318e57c8b2ca25af21b
[26224ed]: https://github.com/kingkeanu-shirani/house/commit/26224ed6631bb795de7c5489f91499fe4fb3b9db
[9b42c5c]: https://github.com/kingkeanu-shirani/house/commit/9b42c5c528a83f58e8be96cc2b35833ac1c73321
[cffab0f]: https://github.com/kingkeanu-shirani/house/commit/cffab0f13d6cbb3bccf0ccee7b5ffec31f2bbab4
[31a4ad5]: https://github.com/kingkeanu-shirani/house/commit/31a4ad50e55e9dd766aae11750a4b58180ecb3a1
