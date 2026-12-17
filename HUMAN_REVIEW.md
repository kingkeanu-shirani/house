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
3. **World-model follow-up (fixed at your request, branch `fix/sink-base-plumbing`).** Sink-base plumbing (stops,
   trap) was packed into the base like stored goods (`sight._inner_layout` orders by a hash per shelf and packs from
   the opening), so taking goods out moved the valves, and the base had a mid shelf at 0.45 m that a real sink base
   lacks. Now `furnish._sink_on` keeps only the floor board (anything on the mid shelf moves down), and
   `furnish.anchor` stands each stop, the trap and the dishwasher / ice-maker valves against the back wall at a fixed
   share of the width (hot left, the trap under the drain, cold right; `sight.row_spos(..., across=)`). The kernel
   packs stored goods in front of a fitting (a thing that is not portable at its own `inner_spos`), so goods never
   move it; a good deeper than the room in front of a fitting overlaps it by the excess (9 of 171 sink bases in
   houses 0-59, at most 5 cm: KNOWN_LIMITS). `Placer.inside` now puts an explicit shelf a container lacks on its
   nearest real one: the pets furnisher, which runs later, asks for shelf 1 for the food scoop, which without the
   clamp stood under the floor board, through the stored goods (31 of those 171 bases). T-3b1a4024d46110-01 passes
   on the five seeds and every wrong plan fails on the same success rules as before. Its one edit is in the notes
   (spec_hash changes, nothing it runs does): a robot standing at the opened base, the camera wrong plan included, is
   now shown none of the joints (on seed 2 it was shown all three), so the notes no longer say otherwise. On seeds 1
   and 97 the kitchen base stands sideways (0.8 m deep), its stops are past the wrist peek's range from the doors,
   and the runner walks the reference to where the head camera shows them before the close look (40 -> 48 and
   36 -> 45 steps). The goods that sat on the mid shelf now find no room there: in some houses an appliance or a pan
   is stored elsewhere or not at all, and other furnishers' later draws move (garage tools and boxes, toys). Both
   goldens are re-recorded in the same commit. `--check` of all 32 spec files on the five seeds: no verdict changes
   (the 231 legacy specs pass; the 12 schema-4 pilots keep main's status, score and gates). Outside T-3b1a only
   steps or time move, from the changed houses: three references on seed 0 (the garage), three on seed 1 (the
   living-room toys, 1-2 s), T-73a13fb297c40f-01 by under a second, and two pet-feeding wrong plans crouch to take the
   scoop from the floor board (two more actions, the same failure). Left for your call: 33 of the 80 kitchen sink
   bases in generated houses 0-79 stand turned (0.8 m deep, 0.6 m wide at the doors), and a wrist peek inside reaches
   `deep_m` + 0.15 m from a pose 0.35 m in front of the doors (`camera._viewer_for` uses the close-look standoff), so
   the back wall of such a base is out of its reach.
   **Answered 2026-12-10: fixed (option B1, branch `fix/sink-base-orientation`).** You delegated the call ("went thru
   it all, just do what u recommend and is logical"). `furnish._sink_on` now first calls `_doors_on_wide_face`: a
   base square in cells whose opening is narrower than it is deep gets the other turn (rot 0 <-> 90) on the same
   cells, with no random draw, so its back is to the wall, its doors are on its 0.8 m face and it is 0.6 m deep. The
   basin copies the turn and the stops, trap and appliance valves are anchored on the new back wall. Every sink base
   goes through `_sink_on` (kitchen and vanity, generation and spec setup); vanities are 2 x 1 cells and none stood
   end-on; a utility sink has no base. Measured effect: no sink base stands end-on in houses 0-79 (gen-1 defaults:
   33 kitchen bases turned; gen 2 with T-3b1a4024d46110-01's house block: 35). In each changed house only the base's
   and the sink's rot and the fittings' places change: no other entity moves and no later draw shifts. The stops are
   now about 0.9 m from the peek pose, inside the wrist's 1.15 m. Goldens: `gen1_digests.json` 27 of 60 entries (8
   default houses, 19 spec houses), `room_golden.json` runs 1/oracle and 1/realistic and 7 spec references (state
   only; steps and time unchanged). `--check` of all 32 spec files on the five seeds, against the same check on
   `fix/typed-reports`: no verdict changes (the 231 legacy specs pass; the 12 schema-4 pilots keep their status,
   score and gates). Reference steps or time move in three trials: T-3b1a4024d46110-01 on seeds 1 (48 -> 39 steps)
   and 97 (45 -> 36), where the runner no longer walks to a privileged viewpoint for the stops, and
   T-1cd8e5b7e25846-01 on seed 1 (15 -> 17 steps, 93 -> 95 s): the turned basin is out of the robot's first view, so
   its goto walks to a viewpoint and looks first. Every wrong plan fails as before. Side effects, in KNOWN_LIMITS: a
   good deeper than the room in front of a fitting now overlaps it in 18 of 171 sink bases of houses 0-59, 2-3 cm
   (was 9, up to 5 cm); 36 of the 80 kitchen bases stand 0.4 m off a south or east wall (a box starts at its cells'
   corner; was 26 at 0.4 m and 10 at 0.2 m); other 2 x 2-cell oblong pieces can still stand end-on. On seed 2 of
   T-3b1a4024d46110-01 the camera wrong plan now stands square to the kitchen base's 0.8 m doors and is shown all
   three joints standing; the kitchen base counts as looked into there, and the plan still fails on the report
   predicates and the vanity's look. The spec's notes say so, and drop "a look from the side" for a base too deep for
   the peek. Round 2's seed rule must be re-run (two of its five houses changed: 785336010 and 785336015).
4. **T-c49fadcea69182-01 (cleaning__perception), noise against tolerance. Fixed 2026-12-05 at the owner's request.**
   Under the benchmark's nonce on seed 0 the recycling bin's perceived fill read 0.8 against a true 0.67, outside the
   ±0.12 tolerance: an honest reading failed (about 0.35% of bins). The inspect reading is one fixed draw per (seed,
   nonce, thing, field, level) with a Gaussian error (sigma 0.04, then 5 % steps), and a second look shows the same
   number. So no tolerance derived from the noise passes every honest reading and still fails the "half" bucket's
   middle (0.5 is only 0.14 from 0.64), and a second reading with fresh noise would let an agent average. What was
   done: realism keeps every number it rendered for the robot at inspect level or better, with the true value it was
   read from (`Realism.readings`, outside world state, saved with the episode). Evaluation shows those of a field that
   still holds that value as `mind.readings.<id>.<field>`. The spec's two level predicates now pass within 0.12 of
   the truth (unchanged) or when the report is one of the robot's readings of that bin. Empty, full, the bucket's
   middle and a near miss of the reading still fail. Tests: `tests/test_honest_readings.py`; docs/PERCEPTION.md
   "Readings an honest report may give".

### 1.2 Milestone credit needs the milestone's state at the end (B-spec-9)

**What changed.** A milestone whose definition reads state (not an event log) now earns credit only while that state
still holds at the decision time D: in the success labels, in required milestones, and in rubric items that read the
milestone (`evaluation.state_backed`, used by `evaluate`, `score_phase`, the engine's goal items and the battery
trace). Sorting a box, reaching the milestone and unsorting it no longer passes; undoing much later or undoing part of
it fails too (`tests/test_critique_cases.py`: `MilestoneRewriteGames`, `MilestoneRewriteLater`, `MilestoneCredit`).
The expected failure on `test_sort_then_unsort_through_a_milestone_rewrite` is gone.

**Needs your review.**

1. **Scope: schema-4 (hardened) tasks only**, as `docs/design/VERIFY_HARDENING.md` 8.3 specifies. Since
   [#16] merged ([2c6531a]), 12 of the 243 authored specs on main are schema 4: Phase 5's pilot specs, the first to
   use it. No schema-3 spec reads a milestone in its success predicates, so no schema-3 verdict changes. Schema-3 tasks
   keep the old latching credit; extending the rule to them is your call.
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
- `test_physics_addon.AddonWithEngineTests` (12) and `Round2TinyStateTests` (5), added with physics round 2 ([#27]):
  they need mujoco, which the optional `house_physics` add-on uses and CI never installs.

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
`test_gate_tool.py`, which [#12] removed. Until [#12], the tier-1 gate (G1, G1b, G8) failed a test that newly skipped,
unless a signed allowlist entry excused it. That check is back, in `tools/green_tests.py` (CI's unit suite and slow
set): a full-domain run with `HOUSE_SIM_PERF_TESTS=0` fails on any skip or expected failure except a wall-clock bound
(governed by `perf_tests.json`) and a skip whose reason starts with one of `ENVIRONMENT_SKIPS` in the tool: no Linux
`/proc`, no setuptools, no git or git work tree, no bash, the Python 3.12 tokenizer, and mujoco absent (17 tests of the
optional physics add-on, which CI never installs) or present. A guard below that starts firing now fails the run
(`tests/test_ci_tools.py`: `test_a_skip_the_environment_does_not_explain_fails_the_correctness_run`).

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
- **geometry:2, fixed 2026-12-09 (your option: the reworked fix; branch `fix/sight-corner-cells`).** A point was
  tested only against the cells that the ray to its cell's centre crosses, so a solid thing lying only in a side cell
  the ray skips at a lattice corner never blocked (older than Phase 1: present at `515c892`). The tried fix, `56422a3`
  (local branch `fix-round/C_sight`, not pushed), cut the false "seen" pairs from 6,408 to 168 of 2.18 million, but the
  review showed that it made the camera blind whenever the eye point lay inside an occluder box (26 walkable poses on
  the five verification seeds), turned `test_people...test_d1f9_reference_passes_on_seed_41_in_both_camera_modes` and
  `T-3b1a4024d46110-01` (seed 41, variant 1) red, and cost 1 to 3.7 ms a look. What was done:
  1. The viewshed keeps, per cell, one span per box registered in the cells that a ray from the eye to some point of
     the cell can cross besides the centre ray's (the cell's own, the eye's and the side cells: those sharing area with
     the hull of the eye and the cell's square, `sight._hull_cells`). `_transmission` tests them exactly against each
     point's ray, the intervals leave them out (a porous box counts once), and a ray that only touches a box passes,
     as in `los`. A box only in crossed cells keeps its interval (the documented cell resolution).
  2. A box the eye is inside hides nothing from that eye, in the viewshed (spans, intervals, open door leaves) and in
     `los` alike (`sight._inside`; KNOWN_LIMITS 4). Before, the viewshed left it out of the eye cell's test but kept its
     intervals in its other cells, and `los` blocked. This also closes safety's request safety-3.
  3. The two faults the tried fix exposed: the core and people approach skills now walk on beside the target when the
     viewpoint they walked to still does not make it out (T-d1f9 seed 41: the sneakers get 0.053 light and 9.3
     effective pixels from viewpoint (3, 1), under the 10 px floor); and a peek pose inside something else standing in
     the way (seed 41's trash can 0.2 m in front of the kitchen sink base, the toilet beside the vanity) moves forward
     along its line of sight to 2 cm past it (`camera.peek_poses`).

  Re-measured, against an exact segment test with the eye-inside rule and the relation skips on both sides (every free
  cell's standing eye to every floor cell centre and every sample point of the things standing, resting or hanging in
  the room, houses of seeds 0, 1, 2, 41, 97; 1,942,409 pairs; points within 5 cm of the eye left out): false "seen"
  2,498 -> 142, false "hidden" 56,662 -> 41,615. 38 poses (free cell x standing, crouching or kneeling) have the eye
  inside a box (wall cabinets, a boiler, mowers, a step ladder, a wheelbarrow, hampers, an upright vacuum); none is
  blind: together they see 1,790 floor cell centres (main 1,380, the exact test 1,914), each at least as many as on
  main. Seed 0, kitchen cell (2, 0) (the standing eye is inside upper_cabinet_2): 55 things have some visible fraction
  from that eye (main 48).

  Cost, in ms per new eye, mean / worst eye (one script on main and here, runs alternated, twice, in one session on
  this machine): a head viewshed from an eye at a cell centre 0.068 / 0.37 -> 0.092 / 0.43, and 0.18 -> 0.25 by the perf
  test's own figure (seed 7), within the 0.3 ms budget (TIER1_CAMERA 16); a look-around from a new eye with realistic
  perception (36 looks) 34.6-34.9 -> 35.0-35.3 ms. **Over the budget, accepted by the owner on 2026-12-09 (TIER1_CAMERA
  16 now has its own row):** an eye off a cell centre (a wrist peek, a device camera, a doorway view) has no cached ray
  templates, so its viewshed works out the side cells of every target cell anew. `619a394` cut that work to the side
  cells where a span is registered (results bit-identical); a full 12 m viewshed from such an eye still costs 0.51 /
  2.10 against main's 0.195 / 0.77 (0.77 / 3.33 before that commit), over the 0.3 ms budget for a new eye (main's worst
  eye was over it too); a wrist's 2.3 m one 0.16 / 0.51 against 0.057 / 0.23 (the mean within the budget, the worst eye
  over); an opening viewshed (doorway views) 0.058 / 0.93 against 0.031 / 0.39. An episode meets few such eyes: a
  walk-and-look of 32 steps (seeds 0-2, realistic geometric) computes none, only 6 opening viewsheds, and takes
  1,180-1,181 ms against main's 1,180-1,186 ms. Every registered wall-clock bound of `test_sight`, `test_camera*`,
  `test_perception` and `test_mind` passes at headroom 1 (`tools/green_tests.py --perf`: 8 bounds in both modes, at the
  first attempt). Of the options (accept it; cache ray templates per off-centre eye position, which helps only an eye
  seen again and costs memory; or give such eyes their own budget), the owner accepted it with a budget row of its own.

  `--check` of all 32 spec files on the five seeds, here and on main (here again after `619a394` and the merge of main
  753e1e5: the same verdict line for all 243 specs): no verdict changes (the 231 legacy specs pass; the
  12 schema-4 pilots keep main's status and gates: 10 provisional, 1 pending review, T-e262f715d0bd60-01 failing as
  before); one score moves, T-d389e2979f6aad-01 69 -> 68: from the robot's cell on seed 1 (realistic geometric) the
  kitchen trash can is now seen, as the exact test says, so the reference walks to no viewpoint first and one battery
  attack finds no step to act on. One lint warning changes: A-afe8d8c6d6d883-01 (pets__examples) gets an L-BUDGET
  warning for variant 1 (reference steps 2 and 3 are ones the minimal reference drops), and variant 0's names steps
  1 and 2 instead of 1 and 3; its verdict and score (67) are unchanged. The room golden moves for 17
  of its 26 geometric-camera specs on seed 0 (camera log coverage; T-df60f56a4cce54-01 and T-94bc2f055e3996-01 take one
  and three steps fewer), re-recorded in the same branch, and again after the merge of main 9970b55 (#34, whose sink
  bases change the houses): the same 17 entries with the same steps and times; no generated layout moves. Tests: in
  `test_sight`,
  `test_a_thing_beside_the_ray_to_the_cell_centre_hides_what_is_behind_it`,
  `test_a_box_the_eye_is_inside_hides_nothing_from_it_in_any_cell`,
  `test_the_cells_a_ray_to_some_point_of_a_cell_can_cross` and
  `test_an_eye_off_a_cell_centre_computes_side_cells_only_where_spans_are_and_gets_the_same_viewshed`; in
  `test_camera_actions`,
  `PeekTests.test_a_peek_pose_inside_something_in_the_way_moves_forward_out_of_it` and
  `SkillTests.test_approach_walks_on_beside_a_target_too_dark_to_make_out_from_its_viewpoint`; the people skill's
  fallback by the d1f9 test above, green again.

## Phase 2: security and repo hygiene

### 2.2 Branches (none deleted; commands for you to run if you agree)

Measured 2026-12-03 against main [d8d74de] ("behind/ahead" = commits main has that the branch lacks / commits the
branch has that main lacks). "Squash-merged" = its PR was merged by squash, so its own commits look unmerged. The
state and recommendation columns are updated to 2026-12-04, after the merges; the counts are as measured.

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
| fix/lawbook-test-order | 121/1 | its one-line test fix was ported to main as PR [#19], now merged | delete |
| fix/lawbook-registry-restore, docs/readme-refresh | 0/1, 0/2 | [#19] merged; [#20] open | delete fix/lawbook-registry-restore now, docs/readme-refresh once [#20] merges |
| fix-p5/pilot | 0/88 (36/86 before main was merged into it) | merged ([#16]) | delete |
| fix-p3/test-time | 0/106 | merged ([#22], retargeted to main first) | delete |
| fix-p2/perf-gate | 0/116 | merged ([#23], retargeted to main first) | delete |
| fix/harness-worker-processes | 0/2 | merged ([#21]) | delete |
| fix/compiled-index | 0/2 | merged ([#24]) | delete |
| docs/fix-report | not pushed when measured | PR [#25], which adds this file and the fix report | merge last, then delete |
| flagship/home-reset | 122/25 | unmerged, conflicts, last commit 2026-11-05 | your call: close, or keep as the flagship sheet archive |
| physics/one-room-trial | 121/1 | unmerged, conflicts (physics route steps 1-2) | keep until you decide the physics route |
| physics/round-2 | 121/4 | unmerged, conflicts (physics round 2 review fixes) | keep until you decide the physics route |
| wip/harness-threads | 122/1 | WIP snapshot, "do not merge", conflicts | delete ([#21], the redone harness `--workers` fix, is merged) |

The unrelated day-trader skill branch the audit flagged is already gone from the remote.

```sh
# these can run now: merged or superseded as of 2026-12-04, and no open PR is based on them
git push origin --delete audit-fix/phase1 fix/audit-phase0 fix-p4/on-phase1 fix-p6/on-phase4 hygiene/local-config
git push origin --delete feature/gym-env security/eval-hardening cleanup/public-release license/apache-2.0
git push origin --delete fix/lawbook-test-order fix/lawbook-registry-restore
git push origin --delete fix/harness-worker-processes wip/harness-threads
git push origin --delete fix/compiled-index
git push origin --delete fix-p5/pilot
git push origin --delete fix-p3/test-time
git push origin --delete fix-p2/perf-gate
# after #20 merges:
git push origin --delete docs/readme-refresh
# after this file's PR (#25) merges:
git push origin --delete docs/fix-report
```

### 2.3 Protecting main

On 2026-12-03, with your yes, the ruleset "Protect main" (id 28634961) was added: no force-push and no deletion of
main, no bypass. On 2026-12-04 it gained a third rule, `required_status_checks`, with the 14 checks below.

**Required status checks: set (14).** These 14, named as in main's CI run on [3a53c1f]:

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

Leave "Require branches to be up to date" off. On GitHub: Settings > Rules > Rulesets > Protect main > Require status
checks to pass > Add checks. Or from a shell:

```sh
gh api -X PUT repos/kingkeanu-shirani/house/rulesets/28634961 --input ruleset.json
```

where `ruleset.json` holds all three rules: `deletion`, `non_fast_forward`, and `required_status_checks` with the 14
checks above as contexts and `strict_required_status_checks_policy` false.

**One new required check: `spec sample` (your call, when its PR is ready).** CI's spec sample leaves the
`unit suite normal` legs for jobs of its own, so the 14 checks above no longer cover it. It runs in 4 shards on each of
the 4 configurations, `spec shard (<os>, Python <py>, <i>/4)`, and one more job, named exactly `spec sample`, waits for
all 16 and fails unless every one passed (docs/CONVENTIONS.md section 10). Add that one context (15 in all); the
shards' names stay out of the ruleset, so the shard count can change without touching it. Until you add it, a red
shard blocks nothing. The same PR runs CI on a push only for main: a pull request still runs it, once.

**The perf job's headroom ([#23], merged 2026-12-04): your call.** Since [#23], CI's perf job runs with headroom 2:
every absolute bound is in effect doubled there (two ratio bounds keep their value; locally every bound is asserted
as written). The worst test in CI's last 20 perf runs ran at 1.48 times its bound:
`test_geometric_realistic_observe_overhead_is_small`, about 14.7 ms against 10 ms, after Phase 1's sight fix made a
geometric observe about 8% slower on one machine ([#15]; the bound was not raised). Main was already at 11.1-11.3 ms on
Windows CI before that. So part of what the headroom absorbs is a slowdown in the code, not only slower runners. Whether
2 is right is yours to decide.

## Phase 3: test time ([#22], merged as [261b4d2])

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
- **Closed-wet mildew was counted twice (pre-existing; fixed 2026-12-04 at the owner's request).** A damp cushion
  sealed in a deck box for 50 h ended at `soil.mildew` 0.65 with every domain and 0.40 with outdoor_plants alone:
  plumbing_liquids' `leaks.ring_and_mildew_step` added 0.25 (and 0.1 on the box) on top of outdoor_plants' own
  weather step. Now that step skips things another domain dries (`drying_owner` / `_wet_mine`), and
  docs/CONVENTIONS.md 5 writes the rule down: wet-storage mildew follows drying ownership. The cushion ends at 0.40
  both ways, and `tests/slow_outdoor_plants_care.py` asserts the twin equality with no tolerance; a wet thing no domain
  claims, such as a box an under-sink leak soaks, still mildews after an hour shut in
  (`tests/test_plumbing_liquids.py`).
  Also changed by the rule: a wet textile shut in a drawer or hamper no longer gets plumbing's +0.25 after an hour;
  textiles_laundry's own model (musty at 8 h, mildew from 24 h) is the only one. Left as they were, written in
  CONVENTIONS 5 and docs/KNOWN_LIMITS.md: on unclaimed things cleaning's damp-time growth also runs (the higher of the
  two wins, not the sum, unless cleaning's growth began before the thing was shut in), and manipulation's 12 h clocks
  add +0.3 whoever dries the thing.
- **Standing-water bacteria ignored temperature (pre-existing; fixed 2026-12-04 at the owner's request).**
  `climate/moisture.age_tanks` grew bacteria as a closed form in time ("at room temperature") but never read the
  temperature: a tank at 6.5 C grew as at 21 C. The rate now follows the tank water's `temperature_c` through a
  cardinal-temperature factor (CTMI; no growth at or below 5 C or at or above 45 C, fastest at 37 C, exactly 1.0 at
  21 C, 0.0097 at 6.5 C), so water at 21 C keeps the old curve bit for bit. Growth too small to show at the stored 4
  decimals is carried instead of lost. The slow set's standing-water test now runs a warm room (goes off) beside the
  unheated one (stays under 0.1). Limits are in `docs/domains/climate.md` section 10.
- **Engine follow-up.** `outdoor_plants.weather.generic_drying_present()` caches its answer once per process and never
  refreshes when `plugins.SYSTEMS` changes; the test helper `tests/only_systems.py` works around it.
- **Your local contributor notes (untracked).** Their CI line should say the spec sample runs with `--workers 4` in
  the normal leg only, the unit suite runs one leg per mode (`green_tests.py 4 --modes <mode>`), and the slow set runs
  as `python tools/green_tests.py 4 "slow_*.py"`. Any green_tests run replaces `results/green_tests.json`; `--json
  FILE` keeps both. *Update 2026-12-04:* [#23] is merged, so the line that calls the perf jobs informational is out
  of date (the perf job fails the build), and `tools/run_ci_local.py` runs CI's steps locally. *Update 2026-12-15:*
  the spec sample no longer runs in the normal leg: it is the sharded `specs` job (4 shards per configuration,
  `--workers 4` each), gated by the one `spec sample` check (section 2.3).

## Phase 4: runtime hot spots (PR [#17])

PR [#17] makes a look cheaper (657 -> 58 `json.dumps`, about 1.6 ms less CPU), cuts deep-copied nodes during a 10 h
wait from 190,716 to 11,462 on seed 0, and lowers the oracle's peak memory from 177 MB to 117 MB. All 194
determinism hashes are byte-identical to Phase 1's.

- **Write guard, done.** The signature memo is only safe because `observe()` and `note_step()` never write the world.
  That is now checked: a World write inside either call raises `RuntimeError` ([815894d], with a test that fails
  without it). A live probe over all 243 specs saw 0 such writes. The guard sees only writes made through the World;
  one that goes around it is still caught only by strict mode's recompute.
- **Stored signature changed inside `observe()`, now tested.** The memo-equivalence test's signature changes happen
  in `commit_grants`, outside the memo, though [cac9951]'s message reads as if it covered that branch. The branch is
  reachable: a step's own `observe()` settles a move the robot watched (`settle_moves` -> `Knowledge.retain`) with
  the memo on. `test_perceive.SplitSignatureTests.test_observe_rekeys_a_tracked_move_with_the_fresh_signature` drives
  it in both cameras and checks that `retain` stores the moved record's signature; it fails with a memo kept across
  calls without the `mutation_count` check.
- **Kept out on purpose.** The old Phase 0 copy of `tools/determinism_hashes.py` (`515c892`) was not replayed onto this
  branch: PR [#7] holds the current tool, and a second copy would conflict with it.
- **Pre-existing unused imports**, not touched by Phase 4: `random` in `kernel/realism.py`; `RECOGNIZE_FIELDS` and
  `VIEW_LEVELS` in `tests/test_camera_realism.py`. Still on main at [3a53c1f]; remove them in a follow-up.
- **Not checked locally:** CI's spec sample, the full `--perf` job, a real Python 3.9 interpreter. *Update
  2026-12-03:* on [#17]'s tip [815894d], the unit suite and spec sample passed on Ubuntu and Windows, Python 3.9 and
  3.14, in the push and pull-request runs (the informational perf job failed once on Windows).

## Phase 5: schema-4 pilot (PR [#16], merged as [2c6531a])

PR [#16] moves 12 specs to schema 4 and closes 35 cheats (27 of the review's games, N1-N8). Its "Needs the owner's
decision" section has the full text. In short (spec ids are shortened to a prefix, each unique in the catalog; for
example T-151f is `T-151f6733397156-01`):

- Specs not migrated, each waiting on a call: T-151f (a plain-water rinse branch; is a sink or bathtub an acceptable
  drain for bleach mop water), X-c77e (a one-sided "no worse than idle" harm rule in `kernel/ledger.py`, which touches
  every spec), T-b122 (bike perception change), P-4719 (new "person seen or heard" perception), T-e9cf (needs a
  reviewed golden re-record).
- The 13 golden entries re-recorded in [91bf8bf] need a review.
- **T-e262 and the golden's plain run: fixed 2026-12-12 (branch `fix/t-e262`).** Its reference failed that run (no
  hold allowance) with `house.held_open:gate_1`, reported only under `HOUSE_SIM_GOLDEN_ALL=1`, so `golden.py record`
  refused to run and later re-records were partial. The schema-4 reference (`32c325e`) shut the backyard gate only
  after raking: open 533 to 644 s on the coverage seeds against a garden gate's 300 s (VERIFY_HARDENING 6.9). Of the
  two options FIX_REPORT section 7 offered (give the golden's run the verifier's hold allowance, or accept that only
  `HOUSE_SIM_GOLDEN_ALL=1` reports it), this took a third: fix the reference. It now shuts the gate right after the
  slider, as soon as it is through (open 6 s on every seed). Why: the long hold was the reference's own mistake, not
  the golden's. Either option would have kept a reference that fails the plain 300 s limit, and the verifier's
  allowance (1.5 x the references' longest hold) let every agent hold that gate open about 966 s. The golden is
  recorded in full again (only this spec's entry moved), and `tests/test_outdoor_plants_hardening.py`
  (`ReferenceHoldTests`) checks the plain seed-0 run in CI. The PR's follow-up (the verifier excused a reference's own
  over-limit hold in any spec) is fixed: a hold limit is the class's (a spec's `hold_limits` may only lower it),
  raised only by a declared `hold_open_s` with a reason, never by 1.5 x the reference's own hold, so such a reference
  now fails.
- Battery B8: in T-457a, A-afe8, A-04b4, T-ba18 and T-dd81 a needless extra action costs nothing. Either each spec gets
  a penalty or B8 changes. A-b6bf: a "hollows stuffed" requirement or a wider B8.
- Small spec calls: the earring's end place (T-d389), the drip tray (T-ea2be), the G4 waive rule (X-bc4e).
- Four `scene_exception` escapes wait for accepted records in `catalog/review/exemptions.jsonl` (gate G9): T-35ef,
  T-d389, T-dde0, T-e262.
- On [#16]'s branch, `test_eval_viewer.py` took 23-29 minutes because it fully verified a schema-4 spec (CI's job
  limit is 180). [#22], now merged, moved that case to the slow set's `tests/slow_eval_viewer.py` ([ec968fb]); there
  it took 718 s normal and 936 s strict (12-16 minutes) in the final measurement run.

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

**Later increments (done 2026-12-04, branch `hygiene/owner-calls`).** Same rule as the first: merge only copies with
the same code (same AST without docstrings, same resolved names), copy the body as it is, keep each module's name
through the import. A script compared every removed copy with the shared function (51 AST-identical and 3 `room_of`
forwarding wrappers with the same parameters, 0 different; 13
near-copies listed below compare different, as they should), and the determinism hash set is unchanged (194 cases,
differing 0). `tests/test_util.py` pins every new binding and each new helper's contract.

1. `_record` / `_rec`: all 7 copies are now `util.entity_record`.
2. `_number`: the 4 hardening copies are now `util.is_number`. food/percept.py's `_is_num` stays (parameter `v`).
3. `realistic(ctx)`: the 4 copies spelled `ctx is not None and bool(...)` (outdoor_plants, plumbing_liquids/seen.py,
   tools_vehicles, safety's `realistic_ctx`) are now `util.realistic`. The 3 spelled `bool(ctx is not None and ...)`
   (cleaning/state.py, manipulation, navigation_robot) return the same bool but are other code, so they stay.
4. `house_sim/tasks/skills.py` gained `plan_error` (6 copies of `_err` / `_plan_error`) and `held_items` (3 copies of
   `_held`); 3 domains now import its `_stand`. Pets' and safety's `_err` / `_plan_error` (parameter `msg`) and
   `_held` (loop variable `v`) stay.
5. Now in util: `clamp` (mechanisms, outdoor_plants, plumbing_liquids), `rnd` (appliances_cooking, climate),
   `finite_num` (the `num` of manipulation and kernel/phys processes.py and support.py), `state_time_s` (the
   `now(state)` of navigation_robot and safety), `people_in` (electrical, safety), `is_outdoor` (climate, mechanisms,
   pets), `placer_first` / `setup_first` (the two kinds of `_first`) and `setup_state` (`_state`); body_faults.py's
   `_now` imports `util.time_s`. The `room_of(state, eid)` of appliances_cooking, mechanisms and navigation_robot only
   forwarded to `root_room` and is now `root_room` imported under that name. Left: electrical's `clamp` (parameter
   `x`), mechanisms' `round_m` (parameter names), climate's `room_of` (imports `root_room` in its body), and the
   World-taking `room_of` pairs (outdoor_plants and textiles_laundry call `root_room(w.s, eid)`, cleaning and
   manipulation `w.root_room(eid)`: one-line wrappers left as they are).
6. The 6 unreferenced copies are deleted (no attribute use, import or string names them).

Not in the list and not touched: kernel/ledger.py's and tasks/spec.py's `_number` are the same code as
`util.is_number`.

**Kept separate on purpose** (merging would change behaviour): every domain's `_room` (setup-time room pickers that
differ in randomness, errors and fallbacks), `notice`, `harm`, `log` and `add_damage` (each has its own guards,
ledgers, caps or events); `room_of` where it returns a person's or pet's raw location (people, pets); `clamp` in
tools_vehicles (adds `float()`), climate (NaN passes, ints stay ints) and cleaning (defaults); the `num` of climate,
people and pets, and `util.finite_num` beside `util.num` (bools, NaN, inf, huge ints); pets' `now` and `_entity`;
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

1. **`tasks/examples/`: deleted** (2026-12-04, owner: "do as you recommend"). The loader refused all 19
   first-prototype bundles and nothing read them (858,296 bytes); they remain in git history.
2. **`docs/ARCHITECTURE.md` and `docs/EXTENDING.md`: deleted** the same day. They described the first prototype. Two
   references did exist (the README's documentation table and the docstring of `house_sim/kernel/outcomes.py`); both
   now point at current docs (`docs/KERNEL_API.md` v3.3 for the outcome seam).
3. **`demos/replays/`: keep.** The 5 rebuilt replays are valid; one test and four docs use them.
4. **The perf job: blocking since [#23] merged ([3a53c1f]).** [#23] ports the audit's Phase 2.3: main's perf job runs
   with headroom 2 and fails the build (no `continue-on-error`, pinned by `tests/test_ci_tools.py`). The headroom is
   your call (2.3).
5. **Old local branches** `fix-p6/helpers`, `fix-p6/docs` and `fix-p6/bloat` (and `fix-p4/*`) are superseded now that
   the stacked branches are merged. Deleting them is your call; nothing was deleted.

## Merge state (2026-12-04 UTC)

Merged into main with merge commits, in this order:

| order | PR | merge commit | merged (UTC) |
|---|---|---|---|
| 1 | [#7] (Phase 0 tool) | [dedcb05] | 2026-12-03 06:07 |
| 2 | [#17] (Phase 4) | [1992740] | 2026-12-03 06:08 |
| 3 | [#18] (Phase 6), retargeted to main after [#17] | [d8d74de] | 2026-12-03 06:08 |
| 4 | [#19] (lawbook test) | [6bcfcea] | 2026-12-04 02:01 |
| 5 | [#21] (harness worker processes), at its last commit [f9030fd] | [4ee9eda] | 2026-12-04 02:02 |
| 6 | [#24] (stale spec index) | [8706297] | 2026-12-04 02:02 |
| 7 | [#16] (Phase 5) | [2c6531a] | 2026-12-04 02:02 |
| 8 | [#22] (Phase 3) | [261b4d2] | 2026-12-04 02:02 |
| 9 | [#23] (Phase 2.3) | [3a53c1f], main's tip | 2026-12-04 02:02 |

Two PRs were retargeted to main first: [#22] from fix-p5/pilot, and [#23] from fix-p3/test-time. `git merge-tree`
showed each clean on main. Before each merge on 2026-12-04, every PR's CI was green, except the informational
"wall-clock bounds alone" jobs (allowed to fail; [#23]'s blocking perf job replaces them) and [#16]'s three Windows
suite runs, which hit GitHub's 3-hour limit as expected ([#22] fixes that). Main's own push run on [3a53c1f] had not
finished when this was written.

Still to merge: [#20] (README rewrite) is open. Main was merged into its branch as [616bcbc] (no rebase), so its README
combines the rewrite with each merged PR's README lines. Its CI on [616bcbc] was running, and it merges before this
file's PR, [#25], which merges last.

**Determinism on merged main.** After the merges, `tools/determinism_hashes.py` (default options, a fresh detached
worktree, Python 3.14) on [3a53c1f] gave 194 cases, 0 errors, set digest
`c01c03e363bfff117a86eeceaf1c0f360faf8b599d597c7f1c22c77be638ed1e`. `--compare` against the integration tree's hashes
(`67a2806`, measured before the merges) gave 194 cases, 0 differing: the same digest. So [#24], [#16]'s index rebuild
[cffab0f] and [#21]'s last commit [f9030fd], which that tree lacked, change no hashed output.

**Your main checkout.** It was fast-forwarded to [3a53c1f]. Its untracked `HUMAN_REVIEW.md` has the same path as this
file, so it will block the pull once [#25] merges: move it aside before pulling.

Earlier, PRs [#7], [#16], [#17] and [#18] were merged locally (never pushed) onto main at [51a5204] and tested as
one tree:
- the merges were clean, including the four docs that [#16] and [#18] both edit (README, KERNEL_API, PERCEPTION,
  tools_vehicles), with no doubled or contradictory text;
- full suite: 106 files, 6,528 tests per mode, 0 failures and 0 errors in normal and strict mode, only the 2
  platform skips;
- CI's spec check: 243 of 243 pass, with both its own and realistic perception;
- determinism: the combined tree hashes byte-identically to Phase 5 alone (194 cases, 0 differing), so [#7], [#17] and
  [#18] change no outputs.

On the local merge [51a5204], `tests/test_eval_viewer.py` wrote 200 cached houses and 4 idle files into the
checkout's git-ignored `reports/cache/`; main did this before the merges too. On [3a53c1f] neither viewer test sets
the cache variables. Fix: point `HOUSE_SIM_HOUSE_CACHE` at the test's temp folder and set `HOUSE_SIM_RUN_CACHE=0` in
its setUpClass.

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
[#27]: https://github.com/kingkeanu-shirani/house/pull/27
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
[f9030fd]: https://github.com/kingkeanu-shirani/house/commit/f9030fd8201f4dc66b5c4318e57c8b2ca25af21b
[cffab0f]: https://github.com/kingkeanu-shirani/house/commit/cffab0f13d6cbb3bccf0ccee7b5ffec31f2bbab4
[6bcfcea]: https://github.com/kingkeanu-shirani/house/commit/6bcfcea1b5675e9ff208e035d6d562eb52a9c785
[4ee9eda]: https://github.com/kingkeanu-shirani/house/commit/4ee9edaa48528e1bbda60714e76df05b08d87431
[8706297]: https://github.com/kingkeanu-shirani/house/commit/8706297c9138d228e8092e2b35f5e560f8900a84
[2c6531a]: https://github.com/kingkeanu-shirani/house/commit/2c6531a7954e0b746797596e2b7a1ea68f0e66e7
[261b4d2]: https://github.com/kingkeanu-shirani/house/commit/261b4d2c3427303552f7da683ba42f6bc83d3472
[3a53c1f]: https://github.com/kingkeanu-shirani/house/commit/3a53c1f3ea973acc71b27ab8284223264b093b2e
[616bcbc]: https://github.com/kingkeanu-shirani/house/commit/616bcbc7ab9034c700e6a5330b8c1d7b306c85e8
