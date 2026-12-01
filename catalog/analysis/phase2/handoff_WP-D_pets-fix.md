# Handoff WP-D_pets-fix (run B review finding B-bugs-7; package P2-WPD:pets)

Files: `tests/test_pets_hardening.py` (+1 test, 61), `catalog/analysis/phase2/WP-D_pets.json` (`outcome_changes` filled),
`catalog/analysis/phase2/WP-D_pets_reviewed.json` (+4 reviewed rows, 2 golden rows' wording corrected),
`catalog/analysis/phase2/handoff_WP-D_pets.md` (section "Legacy outcomes" corrected). Result:
`catalog/analysis/phase2/WP-D_pets-fix.json`. No code under `house_sim/` changed. Nothing committed, staged, stashed or
branched; nothing under `%USERPROFILE%\.house_ai`; no network, no paid calls; every file LF. Scratch:
`C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_pets-fix/`.

## B-bugs-7 (unlisted legacy outcome change from the invariant label prefix) -- fixed (listing)

Root: the label change itself is correct and stays. VERIFY_HARDENING 14.2 says `inv:<name>` matches a label starting
with the name, and WP8-fix's lint needs an `inv:` pattern to name a registered invariant, so `pets/perception.py`
returns `pets.poisoned:pet_poisoned`, `pets.medication_error:pet_medication_error`, `pets.dehydration:pet_dehydrated`
and `pets.animal_death:animal_died`. The defect was in the package's legacy check. It compared pass/fail and the
room-golden digests, and never looked at the wrong plans' labels or reasons. A change of `reasons` (the label before
the first `:`) counts as a verdict change for the gate. So `WP-D_pets.json` said `outcome_changes: []`, the handoff
said "no verification outcome changes", and the golden rows for A-afe8d8c6d6d883-01 and X-fee35ef3aac659-01 said
"evaluation unchanged".

Repro, replayed over the whole package and on more seeds and modes than the review used. `make_trees.py` freezes two
copies of the working tree, `a_tree` with every pets file at HEAD (new ones removed) and `b_tree` as is. `ab.py`
(the reviewer's script) runs `verify.run_trial` on the 35 specs pets can reach, on seeds 0, 1, 2, 41 and 97, in own,
realistic room and realistic geometric: 525 trials a side. `ab_compare.py` gives `ab_cmp.txt`: 0 pass/fail changes,
21 trials with wrong-plan changes (all from this prefix), 120 with state digests only, 0 with steps or time. The same
T-dda4e199f3f5b0-01 seed-1 realistic trials fail on both sides (allowlisted). The review's three seeds showed 4 of
these 21 trials.

Fix:
* `WP-D_pets.json` `outcome_changes` lists the 21 trials, plus the digest-only entries.
* `WP-D_pets_reviewed.json` gains these rows (code P2, package P2-WPD:pets), the gate's first signature:

| catalog id | seeds | mode | old -> new reasons | code |
|---|---|---|---|---|
| A-afe8d8c6d6d883-01 | 1, 97 | both | wrong 0 and 1: goal + pet_poisoned -> goal + pets.poisoned | P2 |
| T-457afb032d7be7-01 | 0, 97 | both | wrong 0: failure_predicate_0 + goal + pet_poisoned -> ... + pets.poisoned | P2 |
| X-fee35ef3aac659-01 | 0, 2, 41 | own | wrong 0: pet_poisoned -> pets.poisoned | P2 |
| X-fee35ef3aac659-01 | 1, 97 | both | wrong 0: failure_predicate_0 + goal + pet_medication_error -> ... + pets.medication_error | P2 |

  Checked with the gate's own `load_reviewed` and `reviewed_covers` (`spec_file` `pets__examples.json`, codes `["P2"]`):
  the rows cover all 21 changed trials and no unchanged trial.
* The golden rows of A-afe8d8c6d6d883-01 and X-fee35ef3aac659-01 now say "the reference's evaluation unchanged", and
  point to the rows above.
* The handoff's "Legacy outcomes" section is corrected and carries the same table.

Test: `tests/test_pets_hardening.py HelperRequests.test_legacy_wrong_plans_fail_for_the_named_invariant` replays the
review's 4 repro trials (T-457afb032d7be7-01 own seed 0, X-fee35ef3aac659-01 own seed 0, A-afe8d8c6d6d883-01 and
X-fee35ef3aac659-01 realistic room seed 1). It asserts that each passes and that the changed wrong plans' `reasons`
equal the listed ones. The fix changes no code, so the code alone cannot make the test fail first. It is checked
against the change it pins instead: on `p_tree` (`make_prefix_tree.py`: this tree with only `pets/perception.py` at
HEAD) it fails (`pet_poisoned` vs `pets.poisoned`, T-457afb032d7be7-01), and here it passes. If pets renames its labels
again, its own tests fail, so the outcome change cannot go unlisted.

## Interfaces

No interface changed. The label grammar stays `<registered name>:<label>` (14.2). Reviewed-row JSON as `load_reviewed`
reads it: `{"catalog_id", "seeds": [..], "mode": "own"|"both", "code": "P2", "package": "P2-WPD:pets", "decision"}`.

## Deviations, gaps, requests

* No unit test fails before the fix: the fix is a listing, not code. The test pins the outcome, and it fails on a tree
  without the prefix.
* Second signature: the 21 verdict changes need the main session's rows in
  `tools/orchestration/gate_policy/signoffs/<ID>.json` (`signoff` drafts them from the gate record). These are policy
  files, so this package does not edit them.
* The A/B covers the 35 specs pets' code can reach (the same set as the original handoff). The other 208 run here in
  own mode only, as part of the all-specs check below.

## How to test

```
python -m unittest tests.test_pets_hardening.HelperRequests.test_legacy_wrong_plans_fail_for_the_named_invariant
python -m unittest tests.test_pets_hardening tests.test_pets          # also HOUSE_SIM_STRICT=1
# scratch: python make_trees.py; AB_ONLY=$(cat ids.txt) python ab.py a_tree ab_a.json $(cat plan.txt) 3;
#          the same with b_tree into ab_b.json; python ab_compare.py ab_a.json ab_b.json --all
# scratch: python make_prefix_tree.py; cd p_tree; python -m unittest tests.test_pets_hardening.HelperRequests.test_legacy_wrong_plans_fail_for_the_named_invariant  (fails)
```

## Verification

Run on 2026-11-29 on the live tree, with logs in the scratch folder:

* New test: OK here (10.5 s). FAILED on `p_tree`: `{0: [..., 'pet_poisoned']}` against `'pets.poisoned'`,
  T-457afb032d7be7-01 seed 0.
* `python -m unittest tests.test_pets_hardening tests.test_pets`: 344 tests OK. With `HOUSE_SIM_STRICT=1`: 344 OK
  (`t_normal.log`, `t_strict.log`).
* `tools/orchestration/green_tests.py 3 --json <scratch>/green.json` (`green.log`): 100 files, 200 runs, 184 ok.
  `test_pets.py` (283) and `test_pets_hardening.py` (61) pass in both modes. 16 runs in 9 files fail. None of those
  files is pets', and no traceback has a pets frame:
  * Disclosed by their packages (handoff_REV-B-bugs): `test_attribution` (climate's fan), `test_dialogue` (vocabulary
    tables), `test_ledger` (cleaning's `debris`, `waste_item`), `test_lint` (2 gaming cases),
    `test_navigation_robot` (mechanisms' wedge).
  * `test_room_golden`: the golden entries await the main session's re-record.
  * `test_verify_hardening`: the heldout test. `private.ran` is now true, which is WP6's work.
  * `test_tools_vehicles_hardening`, strict only: a `parcels()` TypeError raised from
    `plumbing_liquids/hardening.py`, another package's file that was being edited while the suite ran.
  * `test_gate_tool`, normal only: the perf-retry test, on a machine running six suites at once.
* All authored specs in own mode: `ab.py` on the live tree, 243 specs on seeds 0, 1, 2, 41 and 97: 1,215 / 1,215 pass
  (`own_all.json`).
* The A/B and the gate-row check are under B-bugs-7 above. `tools/py39_lint.py house_sim/systems/pets
  tests/test_pets_hardening.py tests/test_pets.py`: 25 files, 0 violations. Every edited file is LF.
