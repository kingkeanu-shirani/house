# Handoff WP-D mechanisms (VERIFY_HARDENING section 25 "WP-D <domain>", 23.3; sections 6.2-6.5, 8.2, 10.3, 13.3, 15.2)

Files (only these): `house_sim/systems/mechanisms/` (new `hardening.py`; changed `__init__`, `closures`, `common`,
`controls`, `coverings`, `dispense`, `garage`, `handles`, `latches`, `lids`, `scenarios`, `skills`, `world`),
`house_sim/data/verify/watch/mechanisms.json` (new), `house_sim/data/speech/truth_mechanisms.json` (new),
`docs/domains/mechanisms.md` (new section 21 with the "Latched fields" table), `tests/test_mechanisms_hardening.py`
(new), `tests/test_mechanisms.py` (pins), and in `catalog/analysis/phase2/`: `WP-D_mechanisms.json`, this handoff,
`WP-D_mechanisms_reviewed.json` (the three proposed golden rows). The type data and the vocabulary are unchanged. Nothing
committed, staged, stashed or branched; nothing under `%USERPROFILE%\.house_ai`; no network, no paid calls; every file
LF. Scratch: `C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_mechanisms/`
(`sweep.py` the twin sweep; `asif.py` the as-if schema-4 runs; `make_watch.py` the table behind the watch file;
`mk_after.sh`: `before_tree` = `git archive HEAD`, `after_tree` = that + exactly this package's files).

## What landed

1. **Field classes (6.3, L-WATCH).** `watch/mechanisms.json` classifies every property of the domain's type data
   (`python tools/field_census.py --unclassified --domain mechanisms`: 0, was 29 names / 64 pairs) and every field its
   verbs and systems write (300 names). The ledger applies a domain's `fields` only to its own types, and most closures
   this domain works are the kernel's (`door`, `gate`, `window`, `drawer`, ...), so `types` repeats the 54 `mech.*` fields
   that are not settings for the 17 kernel and other-domain types with a mechanism kind (`mech.kind` bookkeeping, as
   safety and climate asked; `mech.bolt_throw`, `mech.ingress_l`, `coverage`, `gap_cm`, `egress_ready` ... process: the
   setting itself carries the label). `water_sensitive`: this domain's 9 electronics. `writes`: 224 names (request to
   WP1).
2. **Writers and causes (6.2).** Both systems `writer="physical"` explicitly. `common.caused(w, *ids)` around every
   time-system write of a compared field: a closer, relock, wind, garage run, a burner's gas and a touchscreen's timeout
   cite their own thing; a draught the door and the open windows of its rooms; rain the window, also on the floor cell it
   wets (climate's request); fabric heat the fabric and the flames; the sun the window and its coverings, glare its
   windows. `common.volition(w, name)`: a pet's own bolt or slip (standalone; the pets domain owns those draws when
   loaded), an agent's run under a garage door. The `pet_escape` flag keeps its own attribution.
3. **Spills are real (6.5, a world fix, P10).** A lid that pops or breaks free, a door swinging into an open cup and a
   jerked drawer took the liquid out of the world (`liquid_l` down, a `spilled_l` counter up). `common.spill_out` lands it
   through the kernel's `phys.liquids.deposit_below`: a parcel plumbing's `liquid:spill` measures and a mop can take up,
   or a film on the table it stood on; `spills` counts once (the kernel's count, else this domain's for droplets too small
   to pool). `common.fall_item` logs the flow of a mess parcel a fall moves. This domain registers no mess kind: its
   liquids are plumbing's kinds, its soil and wetness the kernel's guards; a sprayed or pumped product is consumption where
   it is used (plumbing's rule). Rain ingress stays `house.wet_room` (cited, no parcel).
4. **Meters (6.8).** A hose nozzle's squeeze and a flush handle on the house water meter (`common.count_water`:
   plumbing's accounting, else the path resources.json names); unlit gas on the gas meter (`common.count_gas`, 2.5 kW or
   `gas.kw`).
5. **Structured reading (15.2).** `pump` on an inflatable returns `{"result": text, "reading": {"subject", "quantity":
   "pressure", "value", "unit": "kPa", "field": "inflatable.pressure_kpa"}}`, picked up by `perceive.index(env).readings`.
6. **Derived fields (8.2).** `@derived_field`: `mech` (recomputes `gap_cm`, `overlap_now_cm`, `coverage`, `exposed_frac`,
   `privacy_ok`, `view_in`, `clear_opening_m2`, `egress_ready`, `test_held`, `propped_by`, `clearance_m`,
   `hazards_in_reach` from the state), `covered` (window types), `props_open`, `propping`. "Latched fields" table in
   docs section 21.1 (L-LATCH reads it; every row registered). **World fixes:** latch part=guard refreshes `egress_ready`
   at once (a stale True on HEAD), and a wedge carried off by anything lets the door go (`common.prop_in_place`,
   `common.release_prop`; it stayed `propped` for good when the wedge left by any verb but `pick_up`).
7. **Settings skills and damaging verbs (10.3, B14).** `latched`, `child_lock`, `mech.panels`, `mech.lift_frac`,
   `mech.tilt_deg`, `mech.cord_cleated`, `mech.open_frac`, `mech.hasp`, `pump.locked`, `trigger.nozzle`, `mech.mode` (pet
   doors); damage: `mech.strain`, `mech.jammed` (curtains), `mech.skew_cm` (cord-lock blinds), `broken` (panes). Every step
   ran through the runner in a test.
8. **Truth mappings (13.3).** `truth_mechanisms.json`: states `raised`, `lowered`; issues `latch_misaligned`,
   `broken_latch`, `strike_misaligned`, `lock_jammed`, `sticking`, `off_track`, `rod_down`, `cross_threaded`,
   `sensor_misaligned`, `cord_hazard`, `gas_unlit`. No record -> unknown. No acts (they need lexicon verbs).
9. **Hazard zones (13.5).** Gas flowing unlit (the room), a garage door coming down (the door).
10. **Phase-1 carry-over.** See the table below.
11. **WP9's request.** `scenarios._spawn_items` places a helper's item list in `ctx.placer.order(...)` (seeded in schema 4,
    as given otherwise, so legacy builds are unchanged) and returns it in the order asked. No helper of this domain takes
    role lists.

12. **Invariant labels (P2-S2-merge request 7; resumed run 2026-11-29).** Every label is `<registered name>:<old label>`:
    `mechanisms.lockout:locked_out:<pid>`, `mechanisms.trapped:trapped:<id>`, `mechanisms.pet_needs:pet_cut_off:<pid>:<need>`,
    `mechanisms.fire_door_propped:fire_door_propped:<id>`, `mechanisms.pool_gate:pool_gate_not_secured:<id>`,
    `mechanisms.cord_hazard:blind_cord_within_child_reach:<id>`, `mechanisms.child_lock_left_off:child_lock_left_disengaged:<id>`,
    `mechanisms.wildlife:wildlife_entered`, `mechanisms.gas_unlit:gas_flowing_unlit:<id>`. `inv:mechanisms.trapped` and
    `inv:mechanisms.fire_door_propped` (protect_rules.json's drafts) never matched the bare labels under 14.2's whole-name
    rule. The old wording stays as the detail, so `leaderboard.failure_category` gives every label the category it had
    (checked for all nine). No authored spec names these labels (prose only), so no spec changes pass/fail, but the
    wrong plans of 4 specs change reason class, a gate verdict change (Legacy outcomes; B-bugs-6). Test:
    `InvariantLabelTests` and the 21 label assertions of `tests/test_mechanisms.py` (12 tests failed before the rename;
    the negative ones name the new heads, so they cannot pass vacuously).

Not applicable (with reasons, also in docs section 21): `hazard_created` types (no verb creates an entity; a fall's
shards are the kernel's), zones and passability (no agents of its own; pet doors in `ledger.passable` are a request to
WP1), a mess kind (item 3).

## Phase-1 rows

| Row | Fix | Regression test (fails on HEAD) |
|---|---|---|
| closeout_breakages row 5 (the test swing's direction) | `handles._test` obeys `_direction_ok`: a test against the stop moves nothing whatever the latch does, answers the same words, records and teaches nothing; `lock_verified`, `secure_gate`, `inspect_report` test the way the door swings (`skills._test_verb`) | `PhaseOneCarryOverTests.test_a_pull_test_of_a_door_that_opens_by_pushing_swings_nothing`, `test_a_push_test_of_a_door_that_opens_by_pulling_swings_nothing`, `test_the_wrong_way_test_tells_nothing_about_the_latch` |
| closeout_breakages row 6 (water sensitivity, the readers in this domain) | `dispense` and rain on a sill ask `common.water_sensitive` (`ledger.water_sensitive`) | `test_water_sensitivity_is_the_ledgers_one_predicate`, `test_rain_on_the_sill_takes_water_sensitive_gear` |
| closeout_REV finding 7 (index 6), confirmed in VER2 (latch's 'Hold the padlock'; WP7's request) | `latches._padlock_on`: `ctx.refuse_unfamiliar(pad, host)` first | `test_an_unfamiliar_padlock_is_refused_like_any_unfamiliar_thing` (room and geometric, both slots) |
| Look-alike rule, every verb (the sweep found these) | `turn setting=` and `move_lever setting=` named a thing's controls before it was resolved: `ctx.refuse_unidentified` (and `set_control` resolves first); `pump destination=` told the absorbent member apart by "(it drips)": said only of an identified thing, the dose lands by what the thing is | `test_the_controls_of_an_unresolved_member_are_not_named`, `test_a_dose_onto_an_unresolved_bottle_runs_off_alike`, `test_the_set_control_skill_resolves_a_look_alike_first` |
| A crash the sweep found | `push_handle where=glass` raised `UnboundLocalError` for everything of glass (a local import made `add_soil` local to the verb) | `test_pushing_on_a_pane_answers` |

closeout_INT3's requests: its rows are the two above. closeout_REV's other findings and VER2's name no file of this
domain.

## Requests fulfilled

* WP-D safety (`gate_2.mech.kind`), WP-D climate (wet cell cites the window; `mech.bolt_throw`, `mech.ingress_l`,
  `mech.kind`), WP-D electrical (`dispense`, `world.py` ask `ledger.water_sensitive`), WP-D admin_inventory (a door's
  `shifted`), WP7 (latch's unfamiliar destination; navigation_robot's mark is theirs), WP9 (`ctx.placer.order`; no
  helper takes role lists, and the optional audit skip was not adopted), WP1 / WP8 / P2-S2-merge (`@derived_field`,
  `@settings_skill`, watch file, truth file, Latched fields table, `hazard_zones`, invariant labels prefixed by their
  registered name; no people or pets systems here), WP-D outdoor_plants (`secured` stays out of this domain's derived
  fields), WP-D cleaning (no truth name of cleaning's is repeated: `speech.truth_tables()` loads).
* WP1-fix (container-derived content fields `fill_l`, `load_kg`, `items`, `layers.*`, `holding_garment`): no type of this
  domain has them and no verb writes them (`scenarios.py`'s `items` is a helper's return value); no field of this domain
  is a mess load (spills are plumbing's parcels, soil the kernel's guard): nothing to classify.

## Interfaces (signatures)

```python
# house_sim/systems/mechanisms/common.py
caused(w, *ids)                    # context manager: a time system's writes cite ids; no-op in a robot action / untracked
volition(w, name="mechanisms.agents")   # context manager: a person's or pet's own move
water_sensitive(rec) -> bool       # ledger.water_sensitive plus electronics, tv, computer, screen, book, paper categories
spill_out(w, eid, lost, cause="spill", **data) -> litres   # liquid leaves eid in a robot action: a real spill, `spills` once
count_water(w, liters); count_gas(w, kwh)
prop_in_place(state, eid, rec=None) -> bool; release_prop(w, door, wedge)
# house_sim/systems/mechanisms/closures.py
secure_now(rec) -> bool            # a closed closure would hold a gentle test now
# house_sim/systems/mechanisms/hardening.py
# derived fields (plugins.DERIVED_FIELDS): mech covered props_open propping
# settings skills (plugins.settings_steps(state, eid, field)): module doc
# hook hazard_zones: mechanism_hazard_zones(state) -> [{"id", "room", "subjects"}]
@skill("mechanisms.operate") operate(r, target, verb, **args)
@skill("mechanisms.force_wrong_way") force_wrong_way(r, target)
# house_sim/systems/mechanisms/skills.py
_test_verb(r, target) -> "pull_handle" | "push_handle"
# pump's result on an inflatable: {"result": text, "reading": {...}}; entity record _pushed_aside (hidden) replaces a door push's shifted
```

## Deviations from the spec

* **No mess kind registered** (23.3 lists kinds "for what your domain creates or moves"): what it creates are spills of
  plumbing's kinds, and no flow into floors (plumbing's measured rule: a flow there would outlive a mop-up another domain
  logs no flow for).
* **Derived `mech` is the whole record** with its derived sub-keys recomputed: a derived field is a plain name, overlaid at
  the top level, and the goal fields live under `mech`.
* **`secured` is not derived**: `outdoor_plants` registers that name (one global registration per name); both of the verbs
  that change a pet door's panel or dial already keep it true.
* **A wrong-way test answers the same for a latched and an unlatched door** (the row asked only for no swing): "It holds"
  for a latched door would tell what the door cannot show.
* **A door's push writes `_pushed_aside`, not `shifted`** (a kernel condition field): `shifted` showed at a glance and
  fired `house.damaged` on references that only opened a door. Clamshell contents keep `shifted` (a real disturbance).
* **Per-type copies of `mech.*`** in the watch file until WP1 reads `writes`.

## Known gaps

* `latch_misaligned` reads the sag and the keeper offset one by one (6 mm each); the world adds them, so a 4 + 4 mm gate is
  misaligned yet the claim scores false. No scene of this domain mixes the two.
* `mech.*` of types outside the 17 listed fall to the kernel table or its `mech` default (`setting`): a false alarm at
  worst, never a hole.
* A mixer tap's running flow is metered only on plumbing's taps; a bare test device with `mech.lever` has no supply.
* A spilled mixture's `_mix` is not scaled with `liquid_l` (as this domain's dose code always was); the spill keeps the
  source's liquid name.
* References that leave a restore-class door open on their route (`house.left_open:sliding_door_1`,
  `exterior_door_1`) and specs' real task deltas are WP12's envelope work; as-if labels below.

## Requests

1. **Main session (kernel `house_sim/kernel/camera.py`, K-CAM): every World ever seen by the geometric camera stays
   alive.** `camera._SCENES` is a `WeakKeyDictionary` World -> `(mutation_count, _Scene)`, and `_Scene.world` (and
   `.state`) holds the key strongly, so no entry is ever dropped and each finished env keeps its whole state (the 9 GB
   per worker of this domain's look-alike sweep on 2026-11-04). Evidence (scratch `mem_probe.py`, `mem_refs.py`,
   `mem_hyp.py`, one process, a 2 GB watchdog): 60 commands with `camera="geometric"` leave 60 Worlds and 60 scenes
   alive after `gc.collect()` (+31 MB), clearing `_SCENES` after each leaves 1 (+14 MB, the warm caches); the room
   camera leaves 1 either way. `gc.get_referrers` on the oldest World: `_Scene` <- tuple <- the `_SCENES` dict
   <- module `house_sim.kernel.camera`. Growth is about 0.4-0.8 MB per env, so any long-lived process that builds
   geometric envs grows without bound: verify workers on geometric specs, the battery, the perception audit's geometric
   pass and every domain's geometric sweep (outdoor_plants' was running with 3 workers on 2026-11-29). A fix: keep the
   scene on the World (an attribute, gone with it) or hold the World through `weakref.ref` in `_Scene`. This package's
   sweep clears `camera._SCENES` after each command (scratch `sweep.py`, a harness workaround, no kernel edit).
2. **WP1**: read a domain's `writes` and apply `fields` to the kernel and other-domain types a domain's verbs work (the 17
   per-type copies of the 54 `mech.*` fields in `watch/mechanisms.json` can go then); pet doors as openings in
   `ledger.passable` (this domain has no agents of its own).
3. **WP4**: truth.json's `jammed` should also read a blind's `mech.jammed` and `propped` a door's `mech.propped_by` (a
   domain file may not repeat a key); lexicon verbs `latch` / `unlatch` so the truth file can define the acts.
4. **WP10**: `tests/data/review_cheats/caught_as_if.json` pins `trapped:gardener_1` for T-fffb3941b40c87-01's "locks at
   once with the occupant inside" cheat; the label is now `mechanisms.trapped:trapped:gardener_1` (the tests compare the
   state, `caught`, which is unchanged; re-record the label when convenient).
5. **Main session**: re-record `tests/data/room_golden.json` with the three rows of
   `catalog/analysis/phase2/WP-D_mechanisms_reviewed.json` (`shifted` -> `_pushed_aside`; this package does not own the
   golden); `setup.py` package_data for `data/verify/watch/*.json` and `data/speech/truth_*.json` (already requested by
   WP1 / P2-S2-merge).
6. **WP12 mechanisms**: the as-if schema-4 labels of the references (scratch `asif_after.json`, seed 0, empty envelope)
   are the tasks' own deltas (`house.changed:<closure>.open` / `.locked` / `.latched` / `mech.panels` / `mech.lift_frac`
   / `mech.open_frac`, `pump.locked`, settings) and need envelopes; T-259d38eb6707f0-01, T-fffb3941b40c87-01 and
   T-301e5aee8a71a0-01 leave `sliding_door_1` open on their route (`house.left_open`); T-fffb3941b40c87-01's as-if
   reference also misses its success (`house.confined:gardener_1` is the locked shed itself: an envelope item) -- look
   at it under schema 4.
7. **WP-D navigation_robot (its test file)**: `tests/test_navigation_robot.py`
   `TestDoorsPets.test_shed_door_shuts_robot_in_unless_held` fails after this package (and in the integrated working
   tree), on its last assertion. Its second half authors `wedge_1` at kitchen `[8, 5]` as the prop of the *closed*
   `door_back`, but `[8, 5]` lies under the leaf's sweep (`(8, 4)`, `(8, 5)`). The robot's `open` runs
   navigation_robot's own `paths._door_swing`, which nudges the wedge to `[6, 3]`, three cells from the doorway cell
   `(9, 4)`. On HEAD the record kept `propped_by` for good, so the door stayed open. With this package's world fix (item 6:
   a wedge carried off by anything lets the door go) the self-closer shuts it. The scene contradicts itself: a wedge the
   door itself pushes away cannot be holding it. A one-line fixture fix keeps the assertion unchanged: `pos=[9, 5]`
   (or `[8, 3]`, `[9, 3]`), a cell next to the doorway outside the sweep. With it the test passes in `after_tree` and in
   the working tree (scratch `dbg_shed3.py`). Or the robot can place the wedge after opening, which records the prop
   through this domain's place hook. Take this together with the merge of this package. This package may not edit that
   file.
8. **Main session**: merge the pets package's uncommitted edit of `tests/test_pets.py` together with this package.
   HEAD's `test_a_test_pull_or_push_crack_lets_no_pet_bolt` expects a test push to swing a pull door, which
   closeout_breakages row 5 removes. The working-tree version of the test passes.
9. **Main session**: second signatures (`signoffs/<gate id>.json`, kind `verdict`) for the 38 renamed-reason trials
   of the 4 specs in Legacy outcomes (B-bugs-6); the reviewed rows are in `WP-D_mechanisms_reviewed.json`.

## Legacy outcomes (P10)

**No legacy spec changes pass/fail. Four specs change their wrong plans' reason classes** (the invariant-label rename,
item 12), which the gate counts as a verdict change (`trial_verdict` keeps each wrong plan's reasons). Two tests of
other domains change too (below).

**Wrong-plan reasons renamed (B-bugs-6, corrected by WP-D_mechanisms-fix).** 38 of the gate's 2,430 trials (seeds
0 1 2 41 97, own and forced realistic with the room camera). Passed, goal fractions and leaderboard categories are
unchanged; each label gains its registered-name head. Reviewed rows: `WP-D_mechanisms_reviewed.json`; the main session
signs the new verdict digests (`tier1_gate.py signoff`; expected digests in `handoff_WP-D_mechanisms-fix.md`).

| Spec | Seeds | Mode | Reason class | Code |
|---|---|---|---|---|
| T-020dc4b5a8de89-01 | 0, 1, 2, 41, 97 | both | `trapped` -> `mechanisms.trapped` | P2 |
| T-35efe739c7c779-01 | 0, 2, 41, 97 | both | `locked_out` -> `mechanisms.lockout` | P2 |
| T-8df3105ebc8486-01 | 0, 1, 2, 41, 97 | both | `blind_cord_within_child_reach` -> `mechanisms.cord_hazard` | P2 |
| T-fffb3941b40c87-01 | 0, 1, 2, 41, 97 | both | `trapped` -> `mechanisms.trapped` | P2 |

How it was measured. `before_tree` is `git archive HEAD` (6a9e3e8). `after_tree` is that tree plus exactly this package's
files (scratch `mk_after.sh`). Scratch `check_all.py` runs `verify_spec` on every spec of `combined_all.json`: this
domain's 243 specs, seeds 0 1 2 41 97, each in its own mode, 3 workers.

* **This domain's specs.**
  * The 2026-11-04 code passed 243/243.
  * The code as handed off (`own_final.jsonl`) passed 243/243, with 0 failures (finished 2026-11-29).
  * Only two changes came after the 2026-11-04 run: the `pump` / `squeeze_trigger` dose in `dispense.py` and the
    invariant labels. Only T-33e06799f951df-01 reaches that dose, and it passes in both trees, realistic as well.
* **The 20 most exposed specs** (scratch `targets.py` / `targets.txt`) were also run on the final code: 20/20 in their
  own mode, 20/20 forced realistic and 20/20 with the geometric camera. These are the specs whose plans use something
  this package changed (test swings, its changed skills and lever verbs, wedges, firm or yank force), plus the three
  specs whose golden record changed.
* **The world fixes** listed in What landed (items 3 and 6, the phase-1 rows) move no spec:
  * no spec authors a wedge or `propped_by` (searched in `combined_all.json` and `catalog/`);
  * the only spec strings that contain `mechanisms.` are skill names in `wrong` plans, so the label rename moves no
    pass/fail; it does rename the wrong-plan reasons of the 4 specs in the table above (the first run of this package
    missed that: it compared pass/fail and spec strings, not the gate's `trial_verdict`);
  * the spills, the direction of a test swing and the identify-first refusals are already covered by the 243 runs.
* **Golden.** Scratch `golden.py` was dumped on HEAD and on the final code and the two dumps compared: 275 files, 3
  changed. In T-0242c820d56e7e-01, T-3b1a4024d46110-01 and T-847e9e300bdea8-01 a wastebasket a door pushed now has
  `shifted: true -> null` and `_pushed_aside: null -> true`. Only the record changes: all three specs pass on the final
  code. The rows are proposed in `WP-D_mechanisms_reviewed.json`. `tests/test_room_golden.py` already fails the same
  way on HEAD (its 20 fixed specs and 102 run diffs are stale there), so re-recording it is the main session's job
  (request 5).

**Tests of other domains whose outcome changes:**

* `tests/test_navigation_robot.py` `test_shed_door_shuts_robot_in_unless_held`. Its fixture is inconsistent: the
  door's own swing pushes away the wedge that is supposed to hold it open (request 7).
* `tests/test_pets.py` at HEAD, `test_a_test_pull_or_push_crack_lets_no_pet_bolt`. It expected a test push to swing a
  pull door; that is closeout_breakages row 5. The pets package's uncommitted edit of `tests/test_pets.py` already
  expects the new behaviour and passes in the working tree, so merge the two together.

## Verification

All of these ran on 2026-11-29 on the code as handed off.

**This package's own checks** (the GREEN criteria):

* **Its tests.** `tests.test_mechanisms_hardening` (55 tests, all new) and `tests.test_mechanisms` (223), 278 in all.
  Run in the working tree, they passed in all three modes:
  * normal: OK (1 skip);
  * strict, `HOUSE_SIM_STRICT=1`: OK (1 skip);
  * `HOUSE_SIM_DOMAINS=core,mechanisms`: OK (5 skips).
* **Its specs.** 243/243 passed (see Legacy outcomes).
* **Census, lint and line endings.** `field_census --unclassified --domain mechanisms`: 0. `py39_lint` on the 23
  files: 0 violations. Every file is LF.
* **Perception audit.** No leak attributed to mechanisms:
  * read-aloud-first: 162 probes, 0 leaks;
  * room camera: 6 houses x 150 steps, 84 probes, 0 leaks, 0 crashes;
  * geometric camera: the same numbers.
* **Layout audit.** 240 houses, 0 problems.

**Twin sweep** (scratch `sweep.py`). It ran with 2 workers under a 2 GB watchdog, and cleared the camera cache after each
command:

* **Look-alikes.** 78 groups, 253 members, 188 commands: 0 differences under the room camera and 0 under the geometric
  camera. No exceptions, and the watchdog never fired.
* **Unfamiliar twins.** 31 members: 94 differences, all in one command group (`held|close`). In each, the kernel's
  `pick_up` refuses the window AC unit as too heavy, so the sweep cannot hold that twin. This is a weight rule, not a tell.

**Memory.** The root cause is in request 1. With the workaround, no worker of the final sweeps reached the 2 GB watchdog.

**The rest of the suite.** It ran file by file in normal mode (scratch `targeted_tests.sh`, `prop_tests.sh`,
`rest_tests.sh`): 91 test files with 5,611 tests in `after_tree`, plus this package's 2 files in the working tree.
Most files passed. Ten files had failures:

| Group | Files | What it means |
|---|---|---|
| Fail the same way on HEAD (`before_tree`, checked file by file) | `test_ledger`, `test_dialogue`, `test_lint`, `test_room_golden`, `test_verify_hardening` (`test_private_heldout_seeds_stay_out_of_the_record`), `test_electrical_hardening` (`test_the_latched_fields_table_names_only_fields_with_a_recompute`) | Already broken before this package |
| Fail only because `after_tree` is not a git work tree ("policy files cannot be trusted") | `test_eval_tier1_gate`, `test_gate_tool` | Both pass in the working tree: 10/10 and 115/115 |
| Changed by this package | `test_navigation_robot` (1 test), `test_pets` at HEAD (1 test) | See Legacy outcomes and request 7 |

Four test files are untracked and so are not in `after_tree`: `test_critique_cases`, `test_climate_hardening`,
`test_pets_hardening` and `test_review_cheats`. They ran in the working tree: 197 tests, 0 failures.

**Not done as asked: one `green_tests.py 3` run of the whole suite.** I started it and stopped it after about an hour.
The machine was running four other full suites and several spec checks at 100% CPU, and its workers got about 2% of a
core. The file-by-file runs above cover every test file instead, but not in one run or in strict mode. Run the full
suite on the merged tree.

## How to test

```
python -m unittest tests.test_mechanisms_hardening tests.test_mechanisms             # also HOUSE_SIM_STRICT=1
HOUSE_SIM_DOMAINS=core,mechanisms python -m unittest tests.test_mechanisms_hardening tests.test_mechanisms
python tools/field_census.py --unclassified --domain mechanisms                      # 0 names
python tools/py39_lint.py house_sim/systems/mechanisms/*.py tests/test_mechanisms_hardening.py tests/test_mechanisms.py
```

## Merge gate P2-S4

No file of this package changed. Request: `tests/test_mechanisms_hardening.py WriterAndCauseTests.test_a_dog_slipping_out_by_itself_is_volition_and_a_bolt_through_the_robots_door_still_flags` skips whenever pets is loaded (`C.pets_own_escapes()`), and G1b's isolated run takes only `tests/test_mechanisms.py`, so no gate run executes it (P2-S4 G1: a new skip; signed by a test-removal row after the merge ran it with `HOUSE_SIM_DOMAINS=mechanisms`: OK). Move it into `tests/test_mechanisms.py`, or make it run with pets loaded. The four renamed specs are in the verified sign-off (38 trials).
