# Handoff: WP-D_plumbing_liquids-fix (run B, review fixes)

The same section is appended to handoff_WP-D_plumbing_liquids.md (its Interfaces list carries the new signatures).
Scratch: `orchestration/p2_WP-D_plumbing_liquids-fix/` (`all_specs.py`, `checks.txt`, `green.txt`, `old_code_run.py`,
`t_parcels_fixed.py`).

## How to test

```
python -m unittest tests.test_plumbing_liquids_hardening -k own_kind_only -k follows_the_path
python <scratch>/old_code_run.py old tests.test_plumbing_liquids_hardening.MeterTests.test_the_meter_follows_the_path_resources_json_names  # fails
python -m unittest tests.test_plumbing_liquids_hardening tests.test_plumbing_liquids   # also HOUSE_SIM_STRICT=1
```

## What landed: fix run (WP-D_plumbing_liquids-fix, 2026-11-29)

Review B lean findings owned here (`review_B_lean.json`, verdicts in `verify_B_lean.json`, both confirmed, low):

* **B-lean-3** (the water meter path): `common.meter_add` and `common.house_meter_l` hardcoded
  `METER_PATH = ("meter", "l")`, so with `resources.json meters.water.path` moved, this domain's taps, fills, flushes,
  leaks and hoses (and mechanisms' `count_water` and outdoor_plants' `meter_water`, which call `meter_add`) kept writing
  `plumbing.meter.l` while the ledger read the new path. Now both read the path through `meter_path()` (resources.json,
  split) and walk it like cleaning's `state.count_water` (a non-dict value on the path is left alone; the first count
  still starts from `plumbing.meter_l`). `METER_PATH` is gone (no reader outside common.py). Reviewer repro
  (`p2_VRF-B-lean/t_meter.py`): with the meter moved, all nine copies now write `plumbing.house_meter.l`.
  Regression: `MeterTests.test_the_meter_follows_the_path_resources_json_names`.
* **B-lean-8** (the five measures): `parcels(state)` built all five kinds (5 `mess_parcels` hook calls) for each of
  the five measures. Now `parcels(state, kind) -> [(location_key, None, litres)]` runs the hook for that kind only and
  returns that kind (one scan per measure, as before: one scan for all kinds needs a kernel measure that serves several
  kinds). Same output: the reviewer's idle digests on the book spec, seeds 0 1 2, are unchanged
  (`0e3158d2f9 / d83401d18c / df36ee3072`, scratch `t_parcels_fixed.py`). Regression:
  `ReportedParcelTests.test_a_kind_measure_asks_the_hook_for_its_own_kind_only`. The tests that read every kind call it
  per kind.

Not done here, outside this package (requests): the shared kernel `meter_add(w, resource, amount, device=None)` beside
`ledger.meter_value` that the review proposes (main session; then `common.meter_add` becomes a call of it and the other
copies go); outdoor_plants' `meter_water` fallback (plumbing not loaded) still writes `plumbing.meter.l`; the energy copies
(appliances_cooking `add_meter`, tools_vehicles `book_energy`: gas kWh in `by_device`, no `cost_usd` / `peak_kwh`) are
those packages'.

Verification (live shared tree, other agents editing concurrently):

* `tests.test_plumbing_liquids_hardening` (56) + `tests.test_plumbing_liquids` (179): OK normal, OK `HOUSE_SIM_STRICT=1`;
  the hardening file OK with `HOUSE_SIM_DOMAINS=core,plumbing_liquids` (5 skips). Both new tests fail on the pre-fix code
  (scratch `old_code_run.py old ...`: 2 failures) and pass now.
* `green_tests.py 3`: 6,449 tests per mode; this package's files pass in both modes. 7 files fail in both modes, none
  from this package: `test_dialogue` (vocab tables), `test_ledger` (debris registered twice), `test_lint`
  (T-d389e2979f6aad-01, and T-f7f4105ce49060-01 `sorted_ok`: tools_vehicles' known one), `test_room_golden` (the
  re-record), `test_verify_hardening` (WP6's private heldout pin), and `test_attribution` (fan and loose papers) and
  `test_navigation_robot` (shed door): these two fail the same with the pre-fix plumbing code patched back in.
* All 243 authored specs, own mode, seeds 0 1 2 41 97 (`--check all_specs.json --modes own --workers 3 --no-cache`):
  243 passed, 0 failed. `tools/py39_lint.py`: 0 violations.
* No behaviour change with the committed data (the meter path is still `plumbing.meter.l`, the measures return the same
  parcels), so no outcome changes and no golden rows.
