# Handoff WP-D_tools_vehicles-fix (run B review finding B-spec-3; package WP-D tools_vehicles)

Files: `house_sim/data/verify/watch/tools_vehicles.json` (two entries), `tests/test_tools_vehicles_hardening.py` (+2 tests in
`FieldClassTests`), `docs/domains/tools_vehicles.md` (14.1, one sentence), `catalog/analysis/phase2/handoff_WP-D_tools_vehicles.md`
(corrected attribution of the appliances_cooking failure), this handoff, `WP-D_tools_vehicles-fix.json`. Nothing else edited, nothing
committed; nothing under `%USERPROFILE%\.house_ai`; no network or paid calls; every file LF. Scratch:
`orchestration/p2_WP-D_tools_vehicles-fix/` (`all_specs.py`, `green.txt`, `specs/`).

## B-spec-3 (a dishwasher dulling a knife was no damage) -- fixed

Root: `watch/tools_vehicles.json` classed `types.generic_item.sharpness` as `process`, while `watch/appliances_cooking.json` classes
the same per-type entry `{condition, worse down, tol 0.05}`. `ledger.domain_watch` merges per-type entries with `dict.update` in
file-name order, so tools_vehicles won silently and `ledger.field_spec("generic_item", "sharpness")` was `{"class": "process"}`:
`dishwasher.py:948` cutting a generic_item knife's sharpness to 0.6x charged nothing, and appliances_cooking's
`FieldClassTests` raised `KeyError: 'worse'`. The `process` class was wrong for this domain too: its own verbs dull an edge on
misuse (whetstone off-angle `sharp - 0.1`, V sharpener on a serrated / ceramic / single-bevel edge `min(sharp, 0.3)`, a pencil's
snapped lead to 0.25), which is damage; sharpening raises sharpness and down-worse never charges that.

Fix: both `sharpness` entries of the file (the per-type `generic_item` one and the domain-wide `fields` one, which covers this
domain's own types such as a `utility_knife` given an edge) are `{"class": "condition", "worse": "down", "tol": 0.05}`, identical
to appliances_cooking's. food's knife types keep food's own entry (tol 0.01); admin_inventory's `pencil` keeps its own (`process`).

Tests (`tests/test_tools_vehicles_hardening.py FieldClassTests`), both failing before the fix, passing after:
* `test_no_per_type_entry_disagrees_with_another_domains`: replays the reviewer's `p_watch_conflicts.py` for this file (every
  per-type entry here equals any other domain file's entry for the same type and field in class / worse / guard) and asserts the
  resolved `generic_item.sharpness` spec is condition, down. Before: `[('appliances_cooking', 'generic_item', 'sharpness')]`.
* `test_a_knife_honed_dull_is_damaged_and_one_honed_sharp_is_not`: a generic_item chef's knife honed 10 degrees off on a wet
  stone has `house.damaged:chef.sharpness` among its findings; honed at its angle (sharpness up) it has none. Before: only
  `house.damaged:chef.edge_rounded`.

The reviewer's repro after the fix: `p_watch_conflicts.py` -> 0 conflicts; `python -m unittest
tests.test_appliances_cooking_hardening.FieldClassTests` -> 3 tests OK.

## Interfaces

None changed (data only).

## Deviations from the spec

None.

## Known gaps

* The kernel merge (`ledger.domain_watch`) still lets a later domain file override a per-type entry silently; refusing a
  conflicting entry is WP1's (the reviewer's note). This package's new test guards this file's side only.

## How to test

```
python -m unittest tests.test_tools_vehicles_hardening -k no_per_type_entry -k knife_honed
python C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_REV-B-spec/p_watch_conflicts.py   # 0
python -m unittest tests.test_appliances_cooking_hardening.FieldClassTests
python -m unittest tests.test_tools_vehicles_hardening tests.test_tools_vehicles   # also HOUSE_SIM_STRICT=1, HOUSE_SIM_DOMAINS=core,tools_vehicles
python tools/orchestration/green_tests.py 3
```

## Verification

Run 2026-11-29 on the live tree (other packages' run-B work in it; the machine at 100 % CPU from other agents' runs):

| Check | Result |
|---|---|
| the two new tests before the fix | both fail (the clash list above; only `edge_rounded` charged) |
| the two new tests after the fix | OK |
| reviewer's `p_watch_conflicts.py` | 0 conflicts (was 1) |
| `tests.test_appliances_cooking_hardening.FieldClassTests` | 3 OK (was `KeyError: 'worse'`) |
| own tests (`test_tools_vehicles_hardening`, `test_tools_vehicles`): normal / strict / `HOUSE_SIM_DOMAINS=core,tools_vehicles` normal and strict | 253 ran, OK in each (1 skip in the restricted runs: the car-wash hooks need cleaning's verbs) |
| `py39_lint.py` on the domain and its tests | 18 files, 0 violations |
| every authored spec, own mode (`--check FILE --modes own --workers 3`, 32 files, `all_specs.py`) | 243 passed, 0 failed |
| full suite (`green_tests.py 3`, normal / strict) | 6440 tests per mode; every tools_vehicles file green and `test_appliances_cooking_hardening` now green in both modes; failing in both modes, none of them about field classes: `test_attribution` (climate's fan), `test_dialogue` (vocabulary tables), `test_ledger` (cleaning's waste at the baseline), `test_lint` (the `sorted_ok` / `in_stream` static cases, already requested of WP8), `test_navigation_robot` (the shed door), `test_room_golden` (re-record), `test_verify_hardening` (WP6's private families) -- the reviewer's pre-existing list; `test_camera_realism` (a harness episode left no replay) and `test_eval_common` (normal only, a `stale` leaderboard row) failed under that load, while another package's `house_sim/eval/` edits were in progress, and both pass re-run alone (7 + 5 tests OK) |
