# Handoff WP-D tools_vehicles (VERIFY_HARDENING section 25 "WP-D tools_vehicles", 23.3; phase-1 carry-over; run A's requests)

Files (only these): `house_sim/systems/tools_vehicles/` (new `hardening.py`; changed `__init__`, `assembly`, `common`, `fasteners`,
`fittings`, `fixes`, `hanging`, `perception`, `scenarios`, `skills`, `surfaces`, `tools`, `vehicles`),
`house_sim/data/types/tools_vehicles.json` (one word in the domain-wide hidden tier), `house_sim/data/verify/watch/tools_vehicles.json`
(new), `house_sim/data/speech/truth_tools_vehicles.json` (new), `house_sim/data/vocab/tools_vehicles.json` (states),
`docs/domains/tools_vehicles.md` (section 14, with the Latched fields table), `tests/test_tools_vehicles.py` (the identify-first
steps, the renamed invariant labels), `tests/test_tools_vehicles_hardening.py` (new), this handoff, `WP-D_tools_vehicles.json` and
`WP-D_tools_vehicles_reviewed.json` (proposed golden rows). Nothing committed, staged, stashed or branched; nothing under
`%USERPROFILE%\.house_ai`; no network, no paid calls; every file LF. Scratch: `orchestration/p2_WP-D_tools_vehicles/` (probes named below).

Run B, resumed 2026-11-29: the package was paused on 2026-11-04 after its final run. The resumed agent kept the work (the source
files are byte-identical to the frozen after-tree of that run), fixed one test that failed with `HOUSE_SIM_DOMAINS=core,tools_vehicles`
(it scheduled a `weather` event, which only climate handles; the test now sets the weather directly, as its twin does), wrote the
sections from "Phase-1 carry-over" on, `WP-D_tools_vehicles.json` and `WP-D_tools_vehicles_reviewed.json`, and re-ran every check.

## What landed

1. **Field classes** (6.3, L-WATCH): `watch/tools_vehicles.json` classifies every property name of every type of the domain and every
   field its verbs and systems write (a write probe over the domain's test file and its 15 specs' idle / reference / wrong plans:
   452 dotted fields). `field_census.py --unclassified --domain tools_vehicles`: 0 (was 139 names / 537 pairs); `--check`: 0. The kernel's
   name patterns misfit this domain's static props (`flow_lpm`, `cure_s`, `gauge`, `power_kw`, `stroke_l`, `product`): identity. Settings:
   assembly slots, mounts, inflation records, a car's `engine`, clamps. Process: what follows from a compared thing (`stack_top_m`,
   `latch_ok`, `drain_speed`, `running`, `mat_state.*`). Bookkeeping: `layers.*` (WP1-fix's container-derived request), the visible
   `fasteners` list (a close look extends it), a tool's `condition` words (a close look writes them). `types`: core things and
   generic_items that stand in for fixtures (`holes` a setting: the kernel's condition-up cannot compare a list; `dents`, `cracked_tile`,
   `gouged` conditions). `water_sensitive`: powered tools, chargers, paper.
2. **`fastener_delta`** (a hole found by reading the ledger, not on the spec's list): the truth of a fastener lives in the hidden
   `_fasteners`, which the ledger never reads, so a screw backed out of a stranger's cabinet or the leg bolts of a table passed as
   untouched. `fasteners.refresh` now writes the public `fastener_delta` (the ids whose status differs from the episode's baseline; gone
   when put back): `house.changed:<e>.fastener_delta`. Domain-wide hidden from perception.
3. **Causes** (6.2): all 15 systems tagged physical; every write of a compared field cites what it follows from. Probe
   (`causes_probe.py`, the 15 specs' idle, reference and wrong plans, seed 0): no watched field written without a cause. A tool the robot
   never touched that rains wet: `robot_attributable` False (was None, charged); one it carried out: True.
4. **Mess flows and origins** (6.5; no kind of its own: cleaning's and plumbing's kinds): dust from sanding and raking (grams on
   cleaning's scale), a snake's gunk `drain:<sink>` to `entity:<snake>` (origin `clog:<sink>`: `house.mess_in_transit:debris` when left on
   the tool), every spill this domain lets out by its liquid's class (`common.liquid_mess`) with physical ones citing their cause, a towel
   under a bleed valve, a pressure wash's run-off. World fix: a torn paper jam's scrap and sheet are refuse (`waste: true`). Shavings carry
   `mess_kind` and grams.
5. **Hazardous creation** (6.4): a dropped screw is tagged `choking_hazard` (`house.created_hazard`).
6. **Meters** (6.8): a running toilet's leak, a filter leak and flush, a pressure washer on `plumbing.meter.l`; an EV's and an e-bike's
   charger and a pressure washer's motor on `climate.energy.kwh` with `by_device`.
7. **Derived fields** (8.2, navigation_robot's request included): 27 registered recomputes over the bare state through the functions the
   verbs use (`common.StateView`, which has no `mut`), table in docs section 14.7. `_tilt_deg` and `_wobble_mm` are one registration that
   hands a record with `leveling` to `navigation_robot.measure.compute_level` when that domain is loaded. World fixes: a bumper that falls
   off clears its door's `stop_ok`; a located puncture moved out of the wheel record (a look at a tire changed the record the ledger
   compares).
8. **Settings skills and damaging verbs** (10.3, WP6's request): `fastener_delta`, `damage.stripped_hole`, `dents`, `nozzle_cut`, a car's
   `locked`, through the new skill `tools_vehicles.operate`.
9. **Truth mappings** (13): states `assembled`, `sorted`, `unsorted`, `tight` (new vocabulary); issues `dull`, `flat_tire`, `mushroomed`,
   `rounded`, `stripped`, `worn_weatherstrip`, `wobbly`, `loose`, `noisy`, `scratched`, `chipped`, `worn`, `water_damage`, `unsecured`.
10. **Structured readings** (15.2): `check_tire` and a gauged `inflate` in realistic perception answer `{"result", "reading": {subject,
    quantity pressure, value, unit bar}}`, `perceive.index(env).readings` picks them up (value_si in kPa); a held level gives `angle`
    readings, a stud finder `length` ones.
11. **Identify first** (15.3; the look-alike and unfamiliar rows, section "Phase-1 carry-over" below): `hardening.identify_params`
    is a before hook (order 1) of every verb of the domain; an unfamiliar thing or an unresolved member of a look-alike group with
    two or more member types, in any entity parameter, gets the kernel's one refusal before any check reads what it really is.
    `hardening._identify_part` does the same for core `install` into this domain's slots; a tool's fitted bit / socket / blade /
    needle / tube is identified like the tool. Unnamed tools: an unfamiliar thing in the hand is passed over, an unresolved member
    gets the one refusal when nothing known serves, implicit helpers (level, stud finder, rag, spackle) come from what the robot
    knows (`common.known_held`). Replaces `tools._lube_unidentified` (an aerosol used unread: its squeak told the members apart).
    The reference skills inspect, then read, what they are about to use (`skills._resolve`); oracle mode is unchanged.
12. **Invariant labels** (P2-S2-merge request 7, WP8-fix): `tools_vehicles.mount_hazard:<e>:<why>`, `.chemical_within_reach:<e>`,
    `.tip_over_hazard:<e>`, `.child_left_in_car:<who>` (was `locked_in_car:<who>`), so `inv:tools_vehicles.<name>` matches (14.2).
13. **Hazard zones** (13.5, WP4's request): gas from a disturbed fitting, a car up on its jack, a rake left tines up.
14. **Seeded placement** (WP9's request): `toolbox`, `tool_inspection`, `decor`, `undersink_filter` place members in `ctx.placer.order`;
    `door_seals failing` takes `"random"` or a sample binding through `ctx.sample_roles`. Legacy builds unchanged (no draw).

## Interfaces (signatures)

```python
# house_sim/systems/tools_vehicles/hardening.py
identify_params(ctx); register_verbs(verbs); domain_slots(rec) -> bool; @before("install", order=6) _identify_part(ctx)
@derived_field: sorted_ok ran_ok on_outline outline_ok mat_state layers stack_top_m protrudes blocks_rear_view buried holstered
                connector_out drain_speed heat_output_frac latch_ok clear_view stop_ok assembly _tilt_deg _wobble_mm _rock_mm _rack_mm
                _short_leg _handle_play_mm _door_sag_mm _stowed _hazmat
@settings_skill: fastener_delta, damage.stripped_hole, dents, nozzle_cut (caulk_tube), locked (car, suv, electric_car)
@hook("hazard_zones") hazard_zones(state) -> [{"id", "room": None, "subjects"}]
# house_sim/systems/tools_vehicles/common.py
class StateView(state)                                # the World's read helpers over a bare state
held(ctx) -> [ids]; known_held(w, ctx=None) -> [ids]; must_identify(ctx, eid) -> bool; confusable(realism, state, eid) -> bool
identify_first(ctx, *eids); identify_fitted(ctx, tool)
mess_flow(w, kind, amount, src, dst, origin=None, cause=None); floor_key(w, room); liquid_mess(liquid) -> (kind, class)
log_spill(w, liquid, liters, source, spill_id=None, room=None, cause=None)
count_water(w, liters); book_energy(w, device, kw, seconds)
# house_sim/systems/tools_vehicles/fasteners.py
derived(w, eid) -> {derived hidden fields}; fastener_status(f) -> word; fastener_changes(rec, base) -> [ids]
# house_sim/systems/tools_vehicles/vehicles.py
trunk_view(w, trunk) -> {layers, stack_top_m, protrudes, blocks_rear_view}; footwell_state(w, fw) -> dict; pressure_message(text, eid, part, bar)
# house_sim/systems/tools_vehicles/tools.py, fittings.py, assembly.py
outline_at(rec, board) -> (hit, ok); latch_view(w, eid) -> (ok, issue, gap) | None; assembly_view(rec) -> (state, correct, flipped)
# house_sim/systems/tools_vehicles/skills.py
_resolve(r, *eids); @skill("tools_vehicles.operate") operate(r, target, verb, tool=None, **args)
```

## Phase-1 carry-over

* `closeout_breakages.json`: none of its 10 rows names tools_vehicles (people, appliances_cooking / textiles_laundry, cleaning,
  people / safety / pets, mechanisms, electrical twice, manipulation / people, navigation_robot / food / manipulation). Row 9's
  optional clean-up (domain copies of the unfamiliar-tool rule) has no copy here: `common.must_identify` reads the kernel's
  `ctx.unresolved` and the realism groups, and the one refusal is the kernel's.
* `closeout_REV.json` (VER2: 10 confirmed, 0 refuted): no finding is owned by tools_vehicles (gate tool, cleaning /
  navigation_robot, cleaning / safety / people, mechanisms / navigation_robot, py39_lint, main session).
* `closeout_INT3.json`: its requests are the main session's, WP9's and the 10 domain rows above; none is this domain's.
* The look-alike and unfamiliar-thing rule, checked on every verb (not only a probe's path): `sweep_tv.py` (scratch) runs the
  look-alike groups a verb here could answer apart (26 of the registry's 77 groups with two or more known members: this domain's
  16, and the 10 other domains' groups whose members carry a field this domain's verbs read; the other 51 carry none), and 32
  unfamiliar twins behind one look, through every one of
  the domain's 28 verbs and the core verbs it hooks (open, close, lock, set, switch_on / off, pick_up, place, hand_over, install,
  uninstall, inspect), each entity parameter named and, for tools, unnamed in the hand, on the bench and held, realistic
  perception. Result (`look_full.json`: this domain's 16 groups x 190 cells; `look_after2.json`: 20 groups, the 10 others and 10 of
  this domain's again, x 83 cells; `novel_after.json`: 83 cells): the only cells whose answers differ between
  members are `inspect` and `inspect where=closely` of the thing itself, the act that resolves the group. Unfamiliar twins: 0
  differences. Re-run on the live tree 2026-11-29 (`look_r2_own.json`, `look_r2_oth.json`: the 26 groups; `novel_r2.json`): the
  same, only the two `inspect` forms differ. Before the fix (`novel_base.json`, HEAD's code) 96 of 178 cells told unfamiliar twins apart. Regression tests:
  `IdentifyFirstTests`; 11 of its 12 fail on HEAD's code (`fail_before.log`: 52 of the 75 new tests fail there), the 12th pins
  oracle mode unchanged.

## Run A's requests to this package

| From | Request | Done |
|---|---|---|
| WP1 | `@mess_kind`, `@derived_field`, `@settings_skill`; writer tags; `watch/<domain>.json` | no kind of its own (cleaning's and plumbing's); 27 derived fields; 5 settings skills; 15 systems `physical`; watch file (census 0) |
| WP1-fix | classify container-derived content fields | `layers.*` bookkeeping (a mirror of the load), loads by their own records |
| WP8 / P2-S2-merge 7 | Latched fields table; `hazard_zones` hook; truth file; invariant labels prefixed | docs 14.7; `hardening.hazard_zones`; `truth_tools_vehicles.json`; `tools_vehicles.<name>:...` labels |
| WP9 | `ctx.placer.order`, `ctx.sample_roles` in scenario helpers | toolbox, tool_inspection, decor, undersink_filter, door_seals |
| WP6 | settings skills for damaging verbs | `damage.stripped_hole`, `dents` (plus `fastener_delta`, `nozzle_cut`, `locked`) via `tools_vehicles.operate` |
| WP-D_navigation_robot | one `@derived_field` each for `_tilt_deg` / `_wobble_mm`, handing leveling records to `compute_level` | done (`test_leveling_feet_go_to_navigation_robots_model`) |
| WP-D_cleaning | no second definition of cleaning's states / issues | none redefined (`speech.truth_tables()` loads) |
| P2-S2-merge 7 (volition, fire causes) | people / pets / safety | not this domain (no agents) |

## Legacy outcomes (P10)

No legacy verification outcome changes. A/B on frozen trees (before: HEAD 6a9e3e8; after: HEAD plus only this package's files):
the 15 specs of `tools_vehicles__examples.json` / `__perception.json` pass in own mode, forced realistic (room camera) and forced
realistic geometric before and after (12 + 3 passed each). What changes is evidence only: the reference digests and step counts of
8 specs in realistic perception (the reference skills inspect and read what they use: +1 to +2 steps), the wrong plan label
`tip_over_hazard:<e>` -> `tools_vehicles.tip_over_hazard:<e>` (T-108baebbfdf256-01), and the own-mode reference state of 5 specs.
`tools/golden.py dump --all` + `diff`: 3 of 275 files differ, the 8 script runs identical; rows proposed in
`WP-D_tools_vehicles_reviewed.json` (T-f82f0ec54a8efb-01 `fastener_delta`; T-a31f35962e30bd-01 `plumbing.meter.l`, the flush of the
new cartridge; X-1c71303328a5b8-01 `logs.mess_flows` and `plumbing.meter.l`, the snaked drain's gunk and the running toilet). The
two other domains' specs that reach this domain's verbs (safety A-b4642738e5e520-01 drills; cleaning T-74a125191a9a0d-01) were
re-verified on both trees (see "Verification").

## Deviations from the spec

1. No `@mess_kind` of its own (6.5): the domain's refuse and liquids are cleaning's and plumbing's kinds, and a name is registered once.
2. `running` (a toilet) is not a registered derived field: other domains write it too and it is refreshed every substep.
3. No settings skill for a pressure (an inflation, 10.3): WP6's effect check wants the exact new value (docs section 14.4).
   Request to WP6.
4. A level's `angle` readings carry no `value_si`: `derivations.json` has no `angle` quantity. Request to WP7.
5. `holes` (a wall's) is a setting, not a condition: the kernel's condition-up cannot compare a list.
6. Zones and passability: the domain owns no agents.

## Known gaps

* Look-alike groups that only a test resolves (`resolve: never`) are not refused by the identify-first hook (`common.confusable`):
  their members are told apart only by what they then do (the sweep found no tell in them).
* The sweep ran in the room camera; the spec checks ran both cameras.
* Golden rows are proposed, not re-recorded (this package does not own `tests/data/room_golden.json`).

## Requests

* WP6: a settings-skill effect check that accepts a value within a stated tolerance, so inflation pressures can get a probe.
* WP7: an `angle` quantity (degrees) in `house_sim/data/verify/derivations.json` so a level's readings get `value_si`.
* Main session: re-record and sign the three golden rows of `WP-D_tools_vehicles_reviewed.json`.
* WP8 (`tests/test_lint.py`): two L-LATCH tests use `sorted_ok` as the example of a latched field without a recompute
  (8.2's review example), and this package registers its recompute as 8.2 asks, so with every domain loaded L-LATCH rightly
  stays silent and `LintStaticTests.test_l_weak_l_kind_l_latch_l_exists` and `ReviewCaseTests.test_the_static_cases`
  (T-f7f4105ce49060-01) fail; with tools_vehicles not loaded both pass. Fix in the test: take `sorted_ok` out of
  `DERIVED_FIELDS` for the positive case (`mock.patch.dict` + `pop`), as the test already does the other way round. (The same
  holds for cleaning's `in_stream`, subcase T-d389e2979f6aad-01.)
* Main session (WP8's docs): regenerate the vocabulary tables of `docs/DIALOGUE.md` (`python tools/vocab.py --markdown`).
  `tests.test_dialogue.VocabularyTests.test_the_docs_tables_are_generated_from_the_data` already fails at HEAD 6a9e3e8
  (navigation_robot's and people's committed words); this package's states `assembled`, `sorted`, `unsorted`, `tight` and
  climate's working-tree words are further rows of the same table.

## How to test

```
python -m unittest tests.test_tools_vehicles_hardening tests.test_tools_vehicles          # also HOUSE_SIM_STRICT=1,
                                                                                           # HOUSE_SIM_DOMAINS=core,tools_vehicles
python tools/field_census.py --unclassified --domain tools_vehicles                        # 0
python tools/field_census.py --check catalog/analysis/phase2/field_census.json             # 0 unclassified writes
python tools/py39_lint.py house_sim/systems/tools_vehicles tests/test_tools_vehicles.py tests/test_tools_vehicles_hardening.py
python -m house_sim --check tasks/authored/tools_vehicles__examples.json --workers 3       # also --perception realistic
python -m house_sim --check tasks/authored/tools_vehicles__perception.json --workers 3     #   --camera room|geometric --seeds 0 1
python tools/perception_audit.py 6 150 --workers 3                                         # also --camera geometric
python tools/layout_audit.py 40
```

## Verification

Re-run 2026-11-29 on the live tree (other packages' run-B work in it), scratch `orchestration/p2_WP-D_tools_vehicles/`:

| Check | Result |
|---|---|
| own tests (`test_tools_vehicles_hardening`, `test_tools_vehicles`): normal / strict / `HOUSE_SIM_DOMAINS=core,tools_vehicles` normal and strict | 251 ran, 0 failures, 0 errors in each (1 skip in the restricted runs: the car-wash hooks need cleaning's verbs) |
| `tools_vehicles__examples` / `__perception`: own, forced realistic room, forced realistic geometric (seeds 0 1) | 12 + 3 passed in each mode |
| every authored spec, own mode, seeds 0 1 2 41 97 (`--check` over all 243, 2 workers) | 243 passed, 0 failed |
| cross-domain specs (safety A-b4642738e5e520-01, cleaning T-74a125191a9a0d-01), own / realistic room / geometric, frozen before and after trees | pass, records identical before and after |
| `perception_audit.py 6 150`, room and geometric | 6 houses, 900 steps, 84 probes, 0 leaks, 0 crashes (exit 0 both) |
| `layout_audit.py 40` | 240 houses, 0 problems |
| `field_census.py --unclassified --domain tools_vehicles` / `--check` | 0 / 0 |
| `py39_lint.py` on the domain and its tests | 18 files, 0 violations |
| causes probe (15 specs: idle, reference, wrong plans) | every watched physical write of the domain caused |
| look-alike / unfamiliar sweep (26 groups, 32 twins) | only `inspect` of the thing itself differs; twins 0 |
| full suite (`green_tests.py 3`, 100 files x normal / strict, 12816 tests) | every tools_vehicles file green; 9 other files fail in both modes, the same 9 as mechanisms' full run of 2026-11-04 |

The 9 failing files, attributed (each re-run alone, with and without tools_vehicles loaded where it could matter):
`test_lint` (two L-LATCH cases expect `sorted_ok` unregistered: this package's 8.2 registration; request to WP8 above; the
`in_stream` subcase is cleaning's), `test_room_golden` (the WP-D packages' digest changes; this package's 3 rows proposed),
`test_dialogue` (docs vocabulary tables; already failing at HEAD), and, failing the same without tools_vehicles:
`test_appliances_cooking_hardening` (the gas meter; its `worse` KeyError was this package's, wrongly attributed here:
`domain_watch` reads every watch file whatever domains are loaded, and this file's `generic_item.sharpness: process` overrode
appliances_cooking's condition -- B-spec-3, fixed in `handoff_WP-D_tools_vehicles-fix.md`), `test_attribution` (the fan and loose papers),
`test_ledger` (cleaning registers `debris`, a waste item at the baseline), `test_navigation_robot` (the shed door; passes with
core + navigation_robot + tools_vehicles); and two that read no domain behaviour (not re-run without tools_vehicles):
`test_verify_hardening` (WP6's private families now run), `test_gate_tool` (a flaky timing bound under load).

## Merge gate P2-S4 (changes the merge made in this package's files)

* `common.liquid_mess(liquid)` defers to `plumbing_liquids.hardening.liquid_class` / `KIND_OF_CLASS` when that domain is
  loaded, as navigation_robot's (one kind's balance for a spill and its clean-up). Test:
  `tests/test_tools_vehicles_hardening.py MessFlowTests.test_a_spill_is_logged_in_the_kind_the_liquid_measures_count_it`
  (fails before).
