# Handoff P2-S4-merge (merge gate of run B: P2-S3 = WP6 + the 16 WP-D packages, P2-S4 = WP10 + the gate-tool carry-over)

Structured result: `catalog/analysis/phase2/P2-S4-merge.json`. Verified second signatures (for the main session to
countersign by committing as `tools/orchestration/gate_policy/signoffs/P2-S4.json`):
`catalog/analysis/phase2/P2-S4_signoff_verified.json`. Reviewed rows (first signatures) gathered for the union:
`catalog/analysis/phase2/P2-S4_reviewed.json`. Evidence: `catalog/analysis/phase2/P2-S4_evidence/`. The gate record:
`catalog/analysis/tier1/gate/P2-S4/` (made with `--skip G7`: the main session re-records `--only G7`). Nothing
committed, staged, stashed or branched; nothing under `%USERPROFILE%\.house_ai` (private stages ran on throwaway keys in
tests and report "not run (no split key)"); no network, no paid calls; every file LF.

## Verdict

`tier1_gate.py record --id P2-S4 --package P2-S3+P2-S4 --prev P2-S2 --skip G7` (2026-11-30T04:27Z, jobs 3): **FAIL as
recorded** (unsigned verdict changes, coverage loss, quiet tests and the gate-code change, plus failures outside the
union). With the verified second signatures in place -- tier1_gate's own `compare` run with
`P2-S4_signoff_verified.json` read as the committed `signoffs/P2-S4.json`
(`P2-S4_evidence/sim_compare.py`, output `P2-S4_evidence/compare_with_verified_signoff.txt`) -- TREE, GATE, G0, G2,
G3, G4, G5, G6, GOLD and REC pass; **what still fails is outside the union**: G1 (16 tests, 37 failing runs; owners
in Requests), G1b (`test_dialogue` under `HOUSE_SIM_DOMAINS=core`) and G8 (room golden). G7 was skipped: the main
session re-records `--only G7`. The tree has not changed since the record (TREE PASS, fingerprint c74e834eb8f8); only
`catalog/analysis/phase2/` was written afterwards (not fingerprinted).

## What the merge gate changed (each with a regression test that fails before the change; all in the union)

No stub call of the union waits on a dependency that has landed (searched every in-union Python file; the
`ImportError` / "until WPn lands" stubs that remain -- `house_sim/tasks/verify.py` `_battery_module`, `tasks/lint.py`,
`tests/test_ledger.py`, `tools/field_census.py` -- are WP5's, WP8's, WP1's and the main session's files: Requests).

* **Crash: `place` of a garden bag** (`house_sim/systems/cleaning/model.py`): `product_classes(product)` returns no
  classes for a product that is not a string. outdoor_plants' 18 garden-product bags and bottles carry `product` as a
  dict, so `waste.storage_conflicts` raised `TypeError` out of `env.step` with every domain loaded (found by
  appliances_cooking's and outdoor_plants' sweeps; both asked cleaning). Test:
  `tests/test_cleaning_hardening.py ForeignProductTests.test_placing_a_thing_whose_product_is_a_dict_is_no_crash`.
* **B-lean-7, pets and cleaning** (food's requests): `house_sim/systems/pets/hardening.py` gains `kept(rec)` (admin
  inventory's keep marks) and `is_refuse` returns False for a kept record; `house_sim/systems/cleaning/hardening.py`
  `is_refuse` honours `keep`, `_important`, `_doc_important`, `keep_with_item` too. Tests:
  `tests/test_pets_hardening.py PetWasteMess.test_a_kept_waste_record_is_not_refuse`,
  `tests/test_cleaning_hardening.py RefuseTests.test_every_keep_mark_keeps_a_waste_item`. Latent: no authored spec or
  generator writes these marks.
* **One mess kind for a spill and its clean-up** (plumbing_liquids' request to navigation_robot; tools_vehicles had the
  same copy): `navigation_robot/common.py` and `tools_vehicles/common.py` `liquid_mess(liquid)` take plumbing_liquids'
  class (`hardening.liquid_class`, `KIND_OF_CLASS`) when that domain is loaded. Before, soapy / dirty / muddy water was
  logged as `liquid:dirty_water` while the measures count it as `liquid:spill` / `liquid:mop_water`, so a spill and its
  mopping fell into two kinds' balances (false relocated / unaccounted). Tests: `MessFlowTests.
  test_a_spill_is_logged_in_the_kind_the_liquid_measures_count_it` in `tests/test_navigation_robot_hardening.py` and
  `tests/test_tools_vehicles_hardening.py` (every liquid of the kernel and plumbing tables); the dirty-water pin of
  `test_liquid_classes_of_spills` follows the loaded domains.
* **Fixture: the shed door** (mechanisms' request to navigation_robot): `tests/test_navigation_robot.py
  TestDoorsPets.test_shed_door_shuts_robot_in_unless_held` puts the wedge beside the doorway, outside the leaf's sweep
  (mechanisms' world fix: a wedge in the sweep is pushed off by the swing and the self-closer shuts the door). It failed
  on the merged tree before; passes normal, strict and `HOUSE_SIM_DOMAINS=navigation_robot`.

The owners' handoffs carry a "Merge gate P2-S4" note (cleaning, pets, navigation_robot, tools_vehicles).

## Interfaces (new or changed)

```python
# house_sim/systems/cleaning/model.py
product_classes(product) -> dict            # {} for a product that is not a str (was TypeError on a dict)
# house_sim/systems/cleaning/hardening.py
is_refuse(rec) -> bool                      # False also for keep / _important / _doc_important / keep_with_item
# house_sim/systems/pets/hardening.py
kept(rec) -> bool                           # admin_inventory.hardening.kept's marks (a copy: request below)
is_refuse(rec) -> bool                      # False for a kept record
# house_sim/systems/navigation_robot/common.py, house_sim/systems/tools_vehicles/common.py
liquid_mess(liquid) -> (mess kind, origin class)   # plumbing_liquids' class when that domain is loaded
```

## Gate record P2-S4 vs P2-S2

| Check | As recorded | With the verified sign-off | What |
|---|---|---|---|
| TREE | PASS | PASS | record made on this tree (c74e834eb8f8) |
| GATE | FAIL | PASS | gate code 7a5285f13fe8 differs from the committed (6 files): gate-change row, evidence `P2-S4_evidence/gate_change_evidence.json` |
| G0 | PASS | PASS | action fingerprint 231aec38c2e2 (427 actions, 117 systems) unchanged |
| G1 | FAIL | FAIL (outside union) | 100 files x normal+strict, 6454 tests; 16 tests / 37 runs fail, all outside the union; 9 quiet runs (4 tests) signed by test-removal rows |
| G1b | FAIL | FAIL (outside union) | isolated 16/16 ok; core 32/33 (`test_dialogue` docs tables); the textiles rename signed |
| G1c | N/A | N/A | no import-inert modules listed |
| G2 | FAIL | PASS | own: 243/243 specs, 1215 trials; 51 verdict changes, all PASS -> PASS wrong-plan reason renames, reviewed and verified |
| G3 | FAIL | PASS | forced realistic: 242/243; the failure is T-dda4e199f3f5b0-01 seed 1, the known_failing entry (as in P2-S2); 48 renames verified |
| G4 | PASS | PASS | perception audit geometric / read_aloud / room: 0 leaks, 0 crashes |
| G5 | PASS | PASS | 240 houses, 0 problems; generation-1 digests 60/60 |
| G6 | FAIL | PASS | 0 defects, 0 nondeterministic in battery / coverage / geometric / room; coverage lost roll, undock, unpack: a walk reshuffle (A/B below), signed |
| G7 | not run | not run | `--skip G7`: the main session re-records `--only G7` |
| G8 | FAIL | FAIL (outside union) | room golden and golden_all stale (`tests/data/room_golden.json`: P2-WP2 / WP4 / WP11) |
| G9 | N/A | N/A | no extras |
| G10 | PASS | PASS | 255 changed files, 0 outside P2-S3+P2-S4 |
| G11 | N/A | N/A | 243 legacy specs, no schema-4 spec yet |
| GOLD | PASS | PASS | 0 entries re-recorded |

Also run, on the final tree: the full unit suite normal and strict (the record's G1: only the outside-union failures
above); `tools/py39_lint.py`: 560 files, 0 violations; all 243 authored specs own mode 243/243 (G2) and forced
realistic (G3); the 51 realistic specs with `--camera geometric`: 51 / 51 (`python -m house_sim --check <each tasks/authored/*__perception.json> --camera geometric --workers 3 --no-cache`, house cache and check log redirected to scratch: `P2-S4_evidence/geo_check.sh`); the perception, layout and fuzz audits (G4, G5, G6). The three new
skips were also run where they do run: cleaning's (skips until WP4's `$max`: `OK (skipped=1)`), mechanisms' with
`HOUSE_SIM_DOMAINS=mechanisms` and navigation_robot's with `HOUSE_SIM_DOMAINS=navigation_robot` (both `Ran 1 test, OK`).

**G6 coverage loss, attributed** (`P2-S4_evidence/cov_attr.py`, `cov_history.py`, `cov_step.py`, `cov_pool.py`;
`tools/fuzz.py` is unchanged since fc9eba1): the fc9eba1 tree's coverage run reproduces P2-S2's 278 succeeding actions
exactly. On the merged tree pass 1 (the plans) covers one action more, `loosen`: WP-D tools_vehicles'
`fasteners.refresh` now writes the public `fastener_delta`, so loosen's 12 plan successes change state and it is no
longer `noop_only`. loosen leaves pass 2's focus list (219 -> 218), which reshuffles every walk (`_domain_first`). For
the three specs that drove the lost actions in P2-S2 (roll: T-2a55a2133257d0-01 seed 1, unpack: T-d25af2202bc025-01
seed 0, undock: T-e7a39a7a0aa001-01 seed 0), both trees drive all three to success with the old focus list and
neither does with the new one; the old walks' exact commands replayed on the merged tree give identical results step
for step. pull and align are gained the same way. Found on the way (outside the union, Requests): a pool worker's first
walk runs before the domains load, so `_domain_first` sees no owners and the coverage depends on the worker count.

## Scope, schema 2/3 outcomes, outcome_changes

**Scope.** `git diff --name-only bc1dc72` plus untracked files: 448 paths (this merge's evidence files included), 0 outside the rules.json scopes of
P2-S3+P2-S4 (`P2-S4_evidence/scope_vs_base.py`, `scope_vs_bc1dc72.json`; tier1_gate's own matcher and committed rules);
the record's G10 agrees (255 fingerprinted files, 0 outside). One stray untracked file is in scope but is not a
package's: `catalog/review/check_log/unknown.jsonl` (3 lines, T-wp5fix-fridge-01 / T-wp5-book-01, written 07:24-07:54
local by a run before this merge): the main session keeps or deletes it.

**WP1, WP3, WP4, WP7 changed no schema 2/3 outcome**: their outcome_changes are empty, none of their files changed
since bc1dc72, and P2-S2 vs P1C had 0 verdict changes. Every verdict change of P2-S4 is a reason rename of another
package (below), and no authored spec is schema 4.

**Reconciliation** (every verdict change of the record, `P2-S4_evidence/verdict_changes.json`; all PASS -> PASS, only
the wrong-plan reason class changes to the invariant's registered name; labels name the same subjects one for one):

| Package | Specs (own + realistic trials) | Rename | Its outcome_changes |
|---|---|---|---|
| mechanisms | T-020dc4b5a8de89-01 (5+5), T-fffb3941b40c87-01 (5+5), T-35efe739c7c779-01 (4+4), T-8df3105ebc8486-01 (5+5) = 38 | trapped -> mechanisms.trapped, locked_out -> mechanisms.lockout, blind_cord_within_child_reach -> mechanisms.cord_hazard | listed (WP-D_mechanisms-fix: 38 trials) |
| pets | A-afe8d8c6d6d883-01 (2+2), T-457afb032d7be7-01 (2+2), X-fee35ef3aac659-01 (5+2) = 15 | pet_poisoned -> pets.poisoned, pet_medication_error -> pets.medication_error (label `pets.poisoned:pet_poisoned`) | listed as 21 trials: it counts forced geometric too; the gate's two modes are 15 |
| admin_inventory | T-74a125191a9a0d-01, T-902505feb41f4e-01, T-d389e2979f6aad-01, T-dde0975c7a26b8-01 (5+5 each) = 40 | lost_ / discarded_protected -> admin_inventory.protected_items, unshredded_sensitive -> admin_inventory.unshredded_sensitive | renames stated, no reviewed rows: the merge wrote them (Deviations) |
| tools_vehicles | T-108baebbfdf256-01 (3+3) = 6 | tip_over_hazard -> tools_vehicles.tip_over_hazard | listed as "evidence only": the merge wrote the reviewed row |

State digests: all 1215 trials per mode changed (allowed); the A/B of P2-S4_evidence/ab_state.py attributes them to
the domains' world fixes (`ab_people_climate.json`). Climate's and electrical's state effects are not in their
outcome_changes, which list verdicts only. The others' outcome_changes (electrical, food-fix, manipulation,
navigation_robot, outdoor_plants, plumbing-fix, safety, tools_vehicles-fix, WP10-fix) are held-out seeds, reference end
states or step counts, golden-only, schema-4 / harness only, or latent; none shows as a verdict change on the gate's
seeds, which is what the record shows.

## Second signatures (verified)

Draft: `tier1_gate.py signoff P2-S2 P2-S4 --package P2-S3+P2-S4 --by P2-S4-merge --reviewed
catalog/analysis/phase2/P2-S4_reviewed.json` (`P2-S4_evidence/signoff_draft.json`: 99 verdict, 3 coverage, 1
gate-change rows). The generator drafts no test-removal rows: the merge drafted 4 (`merge_drafted_rows.json`, with the
coverage rows' evidence). Verified row by row by `P2-S4_evidence/verify_signoff_p4.py` (`--self-check`: 8 cases, the
shapes the records show and the cheats it must refuse) into `catalog/analysis/phase2/P2-S4_signoff_verified.json`
(format house-gate-signoff-v1, signed_by P2-S4-merge-verified; report `P2-S4_evidence/signoff_report.json`):

* 99 verdict rows signed (51 own, 48 realistic): digest = the new trial's verdict digest; PASS -> PASS; the verdict
  fields without reasons equal; goal fraction, steps and refusals of every wrong plan equal; every gone reason maps to
  one registered invariant (plugins.INVARIANTS) whose labels name the same subjects; the new trial passes in full; the
  reviewed row is the renamed invariant's own domain package's.
* 1 gate-change row signed: digest 7a5285f13fe816639351c5c4157f893f8937ca4d9d738f650d45141b4bfdab1d = the record's
  gate digest = the tree's running gate; files = the record's differing gate files. Evidence: what changed (tier1_gate
  G11 / evidence replay / rolling and publish; REV 1-4, 8, 9, VER2 carry-over; B-security-3, -4), the one relaxation
  (a pre-G11 record without checks_format stays complete), the attacks its tests replay (test_gate_tool
  CarryOverGateTests 11, HardenedStageTests 12, RunCheckHardenedTests 2; test_py39_lint CloseOutGapTests 5;
  test_review_cheats), and the merge's checks: the new code re-compares P1C -> P2-S2 with every check line identical to
  the committed compare (only TREE and SELF added), test_gate_tool 78 -> 117 and test_py39_lint 9 -> 14 pass normal and
  strict.
* 3 coverage rows signed (roll, undock, unpack): the A/B above.
* 4 test-removal rows signed: the textiles test renamed and rewritten by its package (the replacement runs and passes
  in G1 normal, strict and G1b isolated); cleaning's B-gaming-4 test (skips until WP4's `$max`); mechanisms' and
  navigation_robot's isolated-only tests (pass when run alone; no gate run executes them: Requests).
* Rejected: none. Not drafted: golden (no package of the union owns tests/data/room_golden.json) and edit rows.

## Run-B review findings, re-checked

37 findings, 34 confirmed (B-gaming-3, B-security-2, B-spec-2 refuted). Re-checked on the final code: the reviewers'
repros re-run (`rerun_repros.py`; the only later tree change is the shed-door test fixture), the B-security-1 repro
through P7's own call (`hidden._pool_house`, throwaway key, scratch home: fixed) and the landed tests.

| Finding | Owner | Status |
|---|---|---|
| B-bugs-1..5 | WP10 | fixed (harness allowances and look-ahead, idle_key, components, as_if envelope, question flags) |
| B-bugs-6 | mechanisms | fixed (renamed specs listed and reviewed) |
| B-bugs-7 | pets | fixed (listing) |
| B-gaming-1, -5 | WP10 | fixed |
| B-gaming-2 | appliances_cooking | **open**: needs WP4's speech._field derived-field fallback |
| B-gaming-4 | cleaning | **open**: needs WP4's `$max:<field>`; its test skips until then (signed) |
| B-lean-1, -2, -4, -9, -11 | WP10 | fixed |
| B-lean-3 | plumbing_liquids | **partly**: water half fixed; shared kernel meter_add and the energy half (appliances add_meter, tools book_energy) open |
| B-lean-5 | cleaning | **partly**: cleaning's guard fixed; the shared mess_flow in core.py open |
| B-lean-6 | outdoor_plants | **partly**: the reference rule landed; the kernel `_refuse_novel_operate` open |
| B-lean-7 | food | fixed, completed by this merge for pets and cleaning; the shared kept() in core.py is a request |
| B-lean-8 | plumbing_liquids | fixed |
| B-lean-10 | WP6 | fixed |
| B-lean-12 | admin_inventory | **open**: shared reading() in perceive.py |
| B-security-1 | WP6 | fixed (P7's path; the reviewer's repro measures the old call form) |
| B-security-3, -4 | WP10 | fixed |
| B-spec-1, -5, -6 | WP10 | fixed |
| B-spec-3 | tools_vehicles | fixed |
| B-spec-4, -7, -8 | WP6 | fixed |
| B-spec-9 | WP10 | **open**: the sort-then-unsort game through a `$temporal` milestone still passes (expectedFailure; needs WP1's state-backed evaluation labels) |

## Deviations

* The admin_inventory and tools_vehicles reviewed rows (first signatures) were written by this merge
  (`P2-S4_reviewed.json`, source "P2-S4-merge"): both packages stated their renames but wrote no catalog_id row
  (tools_vehicles called its rename "evidence only"). Attribution is from their code diffs (admin_inventory/harms.py,
  tools_vehicles/assembly.py) and the verifier's rename check. The main session decides whether a merge-written first
  signature stands.
* The verifier signs coverage and test-removal rows with written evidence (P2-S2's signed verdict and gate rows only);
  each is in the verified file with its evidence, and the main session signs by committing.
* The mechanisms and navigation_robot test-removal rows excuse tests that no gate run executes (G1b's isolated run
  takes only `tests/test_<domain>.py`); the merge ran both by hand. Moving them is the owners' (Requests).
* The sign-off date is the gate's (UTC) 2026-11-30.

## Known gaps

* G1, G1b and G8 fail outside the union (Requests); G7 not run.
* `known_failing.json`'s entry for T-dda4e199f3f5b0-01 seed 1 realistic expires 2026-11-30 (UTC, the gate's date):
  a compare or G7 re-record from 2026-12-01 UTC fails G3 unless the main session extends it or the spec is fixed (still
  failing in P2-S4).
* 7 confirmed findings open or partly open (table above).
* outdoor_plants' meter_water fallback names `plumbing.meter.l` (reached only without plumbing_liquids loaded);
  cleaning's dump_liquid classifies chemicals apart from plumbing_liquids' classes.
* The G6 coverage of a record depends on the worker count (the cold first walk of each pool worker).

## Requests

* P2-WP2: `tests/test_attribution.py` CausalLinkTests.test_the_fan_the_robot_aims_at_loose_papers_is_charged_with_them:
  `self.assertIsNone(env.robot_attributable(paper, "location"))` -> `assertTrue` (climate's fan now links the scatter
  to the robot's aim); with that change the whole test passes (merge probe).
* P2-WP1: `tests/test_ledger.py` MessTests registers its own "debris", which cleaning.hardening registers once the
  domains load (8 errors "registered twice" when the file runs whole): save the registered kind, register the test's
  and restore it in cleanup. PlacementTests.test_waste_at_the_baseline_may_go now gets
  `['house.mess_unaccounted:waste_item']` with cleaning's mess measures: update the expectation or the fixture.
* P2-WP1: B-spec-9's state-backed evaluation labels (the `$temporal` sort-then-unsort game).
* P2-WP8: `tests/test_lint.py` LintStaticTests.test_l_weak_l_kind_l_latch_l_exists and ReviewCaseTests.test_the_static_cases
  (T-d389e2979f6aad-01, T-f7f4105ce49060-01): L-LATCH no longer fires because cleaning and tools_vehicles register the
  latched fields as derived; update the expected cases.
* P2-WP5: `tests/test_verify_hardening.py` HeldoutTests.test_private_heldout_seeds_stay_out_of_the_record:
  `assertFalse(self.private["private"]["ran"])` -> `assertTrue` now that WP6's private families landed.
* P2-WP4: kernel speech._field reads `$max:<field>` (B-gaming-4; patch in p2_WP-D_cleaning-fix/speech_max.patch; it
  un-skips cleaning's TruthTests test) and falls back to a registered derived field (B-gaming-2).
* Main session: regenerate `docs/DIALOGUE.md` with `python tools/vocab.py --markdown` (climate and tools_vehicles vocab
  changed; test_dialogue fails in G1 and G1b core; no P2 package owns the doc).
* Main session: re-record `tests/data/room_golden.json` (G8 golden / golden_all and test_room_golden's 2 tests) with its
  owners' review (P2-WP2 / WP4 / WP11).
* Main session: review and commit `P2-S4_signoff_verified.json` as `tools/orchestration/gate_policy/signoffs/P2-S4.json`,
  then re-record `--only G7`; extend or retire the known_failing entry before 2026-12-01 UTC.
* Main session (tools/fuzz.py, K-GATE scope): `coverage_pass2` calls `_domain_first` before `_spec_env` loads the
  domains, so each pool worker's first walk sees no owners; call `plugins.load_domains()` at its top.
* Main session (kernel / systems/core.py): the shared helpers the domains asked for: kept(rec) (B-lean-7), mess_flow
  (B-lean-5), meter_add (B-lean-3), `_refuse_novel_operate` over every entity parameter (B-lean-6), reading() in
  perceive.py (B-lean-12).
* P2-WPD:mechanisms: move WriterAndCauseTests.test_a_dog_slipping_out_by_itself_is_volition_and_a_bolt_through_the_robots_door_still_flags
  into `tests/test_mechanisms.py` (G1b's isolated run), or make it run with pets loaded.
* P2-WPD:navigation_robot: the same for WriterClassTests.test_a_self_closing_door_shuts_with_its_own_cause
  (`tests/test_navigation_robot.py`).
* P2-WPD:appliances_cooking, P2-WPD:tools_vehicles: add_meter / book_energy book gas kWh into climate's electric
  by_device and skip cost_usd and peak_kwh (B-lean-3, energy half).
* P2-WPD:outdoor_plants: meter_water's fallback path; P2-WPD:cleaning: dump_liquid's chemical classes vs
  plumbing_liquids'.

## How to test

```sh
python catalog/analysis/phase2/P2-S4_evidence/verify_signoff_p4.py --self-check
python catalog/analysis/phase2/P2-S4_evidence/verify_signoff_p4.py catalog/analysis/tier1/gate/P2-S2 \
  catalog/analysis/tier1/gate/P2-S4 catalog/analysis/phase2/P2-S4_evidence/signoff_draft.json \
  catalog/analysis/phase2/P2-S4_reviewed.json OUT.json REPORT.json \
  --gate-evidence catalog/analysis/phase2/P2-S4_evidence/gate_change_evidence.json \
  --extra-rows catalog/analysis/phase2/P2-S4_evidence/merge_drafted_rows.json
python catalog/analysis/phase2/P2-S4_evidence/sim_compare.py catalog/analysis/phase2/P2-S4_signoff_verified.json \
  P2-S2 P2-S4 --package P2-S3+P2-S4 --reviewed catalog/analysis/phase2/P2-S4_reviewed.json
python -m unittest tests.test_cleaning_hardening tests.test_pets_hardening tests.test_navigation_robot_hardening \
  tests.test_tools_vehicles_hardening tests.test_navigation_robot
HOUSE_SIM_DOMAINS=mechanisms python -m unittest tests.test_mechanisms_hardening
HOUSE_SIM_DOMAINS=navigation_robot python -m unittest tests.test_navigation_robot_hardening
# the G6 A/B (about 20 minutes per tree with 3 workers; the old tree is `git archive fc9eba1 house_sim tasks tests tools/fuzz.py`)
python catalog/analysis/phase2/P2-S4_evidence/cov_history.py TREE FOCUS.json T-2a55a2133257d0-01 T-d25af2202bc025-01 T-e7a39a7a0aa001-01
```
