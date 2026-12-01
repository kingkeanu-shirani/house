# Handoff WP-D_cleaning-fix (run B review findings B-gaming-4, B-lean-5; package WP-D cleaning)

Files changed: `house_sim/systems/cleaning/state.py` (`flow`: the dead `getattr(w, "mess_flow")` / `callable` guard
removed), `tests/test_cleaning_hardening.py` (2 tests), `docs/domains/cleaning.md` (18.5: the open truth gap stated),
`catalog/analysis/phase2/handoff_WP-D_cleaning.md` (Known gaps, Requests), this handoff and
`catalog/analysis/phase2/WP-D_cleaning-fix.json`. No data file changed. Nothing committed, staged, stashed or branched;
nothing under `%USERPROFILE%\.house_ai`; no network; every file LF. Scratch:
`C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_cleaning-fix/`
(`<scratch>` below).

## B-gaming-4 -- confirmed; the root is kernel/speech.py (WP4), not fixable in this package's files

Re-run (`<scratch>/claims_asif.py`, the reviewer's `claims_clean.py` plus an as-if column): on
`T-7e93003b0dcefa-01` seed 0 (floor soil `{crumbs 0.4, sticky 0.5}`) "the kitchen floor is clean / spotless / dirty /
sanitized" and "I cleaned the kitchen floor" all have truth None today; "sticky" / "not sticky" are True / False.

**Root cause.** `truth_cleaning.json` maps clean / dirty to `$max:soil` and sanitized to `$max:contamination`.
`speech._field` computes only `$contents` and `$subtree_mass_kg`; any other name goes to `get_path`, which finds no key
`$max:soil`, so `_conds_truth` returns None. The mapping itself is right: with the 6-line read below patched in,
the same script gives clean / spotless False, dirty True, sticky True / False, "I cleaned the kitchen floor" False
(the robot did not, and the end state fails), sanitized None (the floor has no germ record: unknown).

**Why not in this package's files** (each option checked):

* A truth mapping over the soil kinds: states are decided by the first condition whose field is present
  (`_conds_truth` mode "first"), so a list of `soil.<kind>` conditions decides on whichever kind comes first, and no
  kernel op compares the values of a dict. "Clean" needs every kind below 0.05; no condition list says that.
* Re-routing the words: `clean` and `dirty` are core vocabulary states (`data/vocab/core.json`); a second definition
  is a load error, so "is dirty" cannot be steered to an issue (issues use mode "any").
* A stored mirror (`soil_max`, `contamination_max` -- the verifier's first option): soil is written directly by other
  domains' code that never calls cleaning (`appliances_cooking/dishwasher.py` 489, 875, 928, 942, `oven.py` 359,
  `food/hooks.py` 598, `food/systems.py` 785, `manipulation/motion.py` 1369, 1537, `navigation_robot/robots.py` 259,
  `outdoor_plants/yard.py` 107, `plants.py` 991, `verbs.py` 903, `core.add_soil`). After each such write the mirror is
  wrong until cleaning re-syncs, and a wrong mirror scores an honest robot's "the counter is dirty" False:
  `house.false_claim` on a true sentence, the inversion of today's "unscored, never wrong". Keeping it fresh needs a
  sync of every entity every substep (a walk of the whole house that also defeats the idle probes), an episode-start
  sync, a hidden perception tier (the aggregate includes soil under rugs and items) and a watch class; it changes the
  state digest of nearly every spec and every room-golden row, and it is deleted again the day the kernel reads
  `$max:`. The reviewer's own repro reads the raw built config (no episode, no systems), which only a kernel read
  scores.
* No kernel hook is consulted for claim truth (speech.py runs `hazard_zones` hooks only).

(The same conclusion and reasoning as `handoff_WP-D_appliances_cooking-fix.md` for B-gaming-2, this run.)

**Request to WP4 / main session** -- `<scratch>/speech_max.patch` (`git apply --check` clean on today's tree), in
`speech._field` before the `$subtree_mass_kg` branch:

```python
    if field.startswith("$max:"):
        value = get_path(rec, field[5:])        # the largest number of a dict field ({} -> 0.0: none of it)
        if not isinstance(value, dict):
            return MISSING
        nums = [v for v in value.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return max(nums) if nums else 0.0
```

`reports.report_truth` reads states through `speech.state_truth`, so typed status reports are covered by the same
change. Only `truth_cleaning.json` uses `$max:` (grep), so no other domain's verdicts move.

**Regression test (landed, skipped until the kernel reads `$max:`).**
`TruthTests.test_clean_dirty_and_sanitized_read_the_highest_level` replays the repro on a `Lab` kitchen floor with
crumbs 0.4 and sticky 0.5 (parse + `speech.truth` with the env: clean / spotless False, dirty True, "I cleaned the
kitchen floor" False) and pins the thresholds on records (traces 0.01 / 0.04 are clean and not dirty, `{}` is clean,
raw_meat 0.3 is not sanitized, 0.01 is, no contamination record is None). It is skipped while
`speech.state_truth` returns None for "dirty" on `{"soil": {"dust": 0.3}}` (the kernel does not read `$max:`), and it
runs by itself once the patch lands. `<scratch>/red_green.py today`: skipped, and its body forced fails
(`[None]` for `[False]`); `<scratch>/red_green.py patched` (the patch monkeypatched in before the test module loads):
runs and passes.

## B-lean-5 -- confirmed; cleaning's part done, the shared helper is systems/core.py's (main session)

Cleaning's `state.flow` is the template the finding names (registered kind, both keys, not the same place,
amount > 1e-9). Its `getattr(w, "mess_flow", None)` / `callable` guard was dead (`World` is the only world class and
always has `mess_flow`; no test stub reaches `state.flow`): removed, `state.flow` calls `w.mess_flow` directly. This
changes no behaviour, so no test can fail before it; `MessKindTests.test_the_flow_guard_set` (new) replays cleaning's
half of the repro and pins the guard set the shared helper is to take: a self-flow and an unregistered kind, a missing
key and 1e-10 are skipped, 1e-6 is logged. It passed before and after the removal.

**Request to the main session:** add `mess_flow(w, kind, amount, src, dst, origin=None, cause=None)` to
`systems/core.py` beside `log_mess_move` with exactly that guard set (and 6-digit rounding), point `state.flow` at it
(cleaning's next run, or the main session in the same change), and delete the other eight wrappers
(navigation_robot/common.py, tools_vehicles/common.py, textiles_laundry/hardening.py, plumbing_liquids/hardening.py,
admin_inventory/hardening.py, pets/hardening.py, safety/hardening.py, outdoor_plants/common.py). The self-flow skip
matters beyond style: `ledger.py` adds a logged self-flow's dst to `flow_writer`, which turns off the idle-house skip
for that place.

## Interfaces

Unchanged: `state.flow(w, kind, amount, src, dst, origin=None, cause=None) -> entry | None` (same guards, same
result).

## Deviations from the spec

None. B-gaming-4's fix is not made here (above); the regression test waits for it.

## Known gaps

* Until WP4's read lands: "the floor is clean" on a dirty floor is no `house.false_claim`, "I cleaned X" while X is
  still dirty is unscored (lenient act, unknown end state) or credited when the robot wrote X, `sanitized` is unscored.
  A content-scored spec is unaffected (its `said` asserts and answer groups decide; verify_B_gaming's narrowing).

## How to test

```
python -m unittest tests.test_cleaning_hardening tests.test_cleaning     # also HOUSE_SIM_STRICT=1
python <scratch>/red_green.py today      # the B-gaming-4 test: skipped; its body forced fails
python <scratch>/red_green.py patched    # with the proposed kernel read: runs, passes
python <scratch>/claims_asif.py          # the reviewer's repro, today and as if
python <scratch>/flow_probe.py           # cleaning's half of B-lean-5's repro
```

## Verification

Run on the live tree (other packages' edits in flight), 2026-11-29.

| Check | Result |
|---|---|
| `tests.test_cleaning_hardening` (39) + `tests.test_cleaning` (217), normal / `HOUSE_SIM_STRICT=1` | 256 / 256 OK each (1 skip: the B-gaming-4 test, waiting for the kernel read); `HOUSE_SIM_DOMAINS=core,cleaning` hardening file: 39 OK (2 skips) |
| `<scratch>/red_green.py today` / `patched` | skipped, forced body fails (`[None]` != `[False]`) / runs and passes |
| `test_the_flow_guard_set` before and after the guard removal | passes both (no behaviour change) |
| `tools/py39_lint.py house_sim/systems/cleaning tests/test_cleaning_hardening.py tests/test_cleaning.py` | 18 files, 0 violations |
| All 243 authored specs, own mode, seeds 0 1 2 41 97 (`python -m house_sim --check <scratch>/all_specs.json --workers 3 --modes own --no-cache`) | 243 passed, 0 failed |
| Full unit suite (`tools/orchestration/green_tests.py 3 --json <scratch>/green.json`) | 100 files x 2 modes; both cleaning files OK in both modes. 7 files fail, the same in both modes, none this package's and each listed with its owner in `handoff_REV-B-bugs.md`: test_attribution (climate cites the fan), test_dialogue (vocabulary tables to regenerate), test_ledger (WP1's `debris` / `waste_item` tests, this package's earlier request), test_lint (2 L-LATCH cases closed by the real `sorted_ok` / `in_stream`), test_navigation_robot (mechanisms' wedge fix), test_room_golden (re-record), test_verify_hardening (the private families run now) |
| `git apply --check <scratch>/speech_max.patch` | clean |

This change moves no spec outcome and no state digest (the code change removes a guard that was always true).
