# Handoff WP-D_admin_inventory-fix (run B review finding B-lean-12; package P2-WPD:admin_inventory)

Files: `catalog/analysis/phase2/handoff_WP-D_admin_inventory.md` (one request added under Requests) and this handoff.
Result: `catalog/analysis/phase2/WP-D_admin_inventory-fix.json`. No code under `house_sim/` and no test changed.
Nothing committed, staged, stashed or branched; nothing under `%USERPROFILE%\.house_ai`; no network, no paid calls;
every file LF. Scratch: `C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_admin_inventory-fix/`.

## B-lean-12 (four copies of the structured-reading dict builder) -- not fixed here: the fix is in a main-session file

The finding is right. The reviewer's `t_reading.py`, re-run on 2026-11-29, still shows it. For `field=''`, pets keeps
`'field': ''`. The other three builders drop it. They agree on `'weight_g'` and on `None`. The copies are
`admin_inventory/hardening.py:169 reading`, `food/hardening.py:145 reading`, `pets/hardening.py:387 reading` and
`outdoor_plants/hardening.py:598 moisture_reading`.

The root fix is one shared builder next to the reader in `house_sim/tasks/perceive.py` (`_walk_readings`, :392;
the index, :513-518). That file belongs to the main session, and this package may edit only its own files. The verifier
says the same (verify_B_lean.json summary): the named owner deletes its copy after the main session places the helper.
`tasks/perceive.py` has no such helper yet (`git status` shows it unchanged; no `def reading` there).

The other options were rejected:
* Importing food's or pets' builder couples two domains and still leaves three copies.
* Inlining the dict at the one admin call site (`travel.py:63`) still keeps the schema in admin, and that site would
  change a second time when the helper lands.
* A test that waits for `perceive.reading` would be scaffolding for code that does not exist.

Admin's own semantics need no change. `if field:` drops `''`, and that is the right rule for the shared helper.
perceive.py:517 indexes `(subject, field)` for any `str` field, so pets' `''` would create an observation of a field
named `''`. No current caller passes `''` (the verifier checked every caller), so no verdict depends on it today.

What the main session does, then this package:
1. Main session: add to `house_sim/tasks/perceive.py`:
   ```python
   def reading(subject, quantity, value, unit, field=None):
       """A structured instrument reading for the reading index (15.2); field only when it names the measured field."""
       out = {"subject": subject, "quantity": quantity, "value": value, "unit": unit}
       if field:
           out["field"] = field
       return out
   ```
2. This package: delete `hardening.reading` (and its line in the handoff's Interfaces; the domain doc does not name
   it). In `travel.py` (its only caller, :17 and :63), `from ...tasks.perceive import reading as hardening_reading`.
   The existing tests `test_the_luggage_scale_gives_a_structured_reading_of_the_bag` and
   `test_the_evidence_index_takes_the_reading` cover the call site. food, pets and outdoor_plants do the same.

## Verification (this run, live shared tree)

* `python -m unittest tests.test_admin_inventory_hardening tests.test_admin_inventory`: 200 / 200 pass, normal and
  with `HOUSE_SIM_STRICT=1`.
* `tools/py39_lint.py` on `house_sim/systems/admin_inventory` and the two test files: 24 files, 0 violations.
* `python tools/orchestration/green_tests.py 3` (`<scratch>/green.log`): 100 files, 6,449 tests per mode. 186 of
  200 file runs pass. The 7 failing files fail in both modes, and all of them belong to other packages. handoff_REV-B-bugs
  and handoff_WP-D_pets-fix already list them: `test_attribution` (climate's fan), `test_dialogue` (the vocabulary
  tables), `test_ledger` (cleaning's `debris` / `waste_item`), `test_lint` (2 gaming cases), `test_navigation_robot`
  (mechanisms' wedge), `test_room_golden` (the main session's re-record) and `test_verify_hardening` (the WP6 heldout
  test). This run changed no code, so it cannot have changed any of them.
* All 243 authored specs in own mode on seeds 0, 1, 2, 41 and 97 pass: 1,215 / 1,215 (`<scratch>/own_all.json`).
  The runner is `<scratch>/ab.py . own_all.json 0:-:-,1:-:-,2:-:-,41:-:-,97:-:- 3`, a copy of pets-fix's runner over
  `verify.run_trial`.

## How to test

```
python C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_REV-B-lean/t_reading.py
python -m unittest tests.test_admin_inventory_hardening tests.test_admin_inventory     # also HOUSE_SIM_STRICT=1
```
