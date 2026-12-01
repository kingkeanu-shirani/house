# Handoff WP-D_food-fix (run B fix round: review finding B-lean-7)

Files changed (only these): `house_sim/systems/food/hardening.py`, `house_sim/systems/food/model.py`,
`tests/test_food_hardening.py`, `docs/domains/food.md` (section 13.2), this handoff, `WP-D_food-fix.json` and one
paragraph in `handoff_WP-D_food.md`. Nothing committed, staged, stashed or branched; nothing under
`%USERPROFILE%\.house_ai`; no network, no paid calls; every edited file LF. Scratch:
`C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_food-fix/`
(`ab.py`, copied unchanged from p2_WP-D_pets-fix; `own_all.json`).

## The finding

B-lean-7 (review_B_lean, confirmed in verify_B_lean, low, latent): food's `is_refuse` honoured no keep mark, so prep
scraps someone keeps (`keep: true`, `_disposition: "keep"`, `owner`, ...) were flagged `waste: true` before the
baseline. The ledger exempts a waste item from `house.lost` (unless `is_valuable`) and from `_destroyed` always, so
binning bones saved for stock raised nothing. Root cause: food had no notion of "someone keeps it" anywhere in its
refuse code. Two more paths had the same cause and are fixed with it:

* `refuse(w, eid)` (verb-made refuse: gloves taken off after use, the unwrapped sleeve, the scraps pile) flagged a
  kept thing too: a worn pair of gloves with an `owner` became refuse.
* `model.add_scraps` merged new trimmings into any `prep_scraps` pile on the board, a kept one included: the peel
  joined the bones, so the robot's refuse never counted as a `waste_item` (a way to hide refuse).

## What landed

* `hardening.kept(rec) -> bool`: admin_inventory's marks exactly (`keep`, `sentimental`, `protected`, `_important`,
  `_doc_important`, `keep_with_item`, `owner`, numeric `value` >= 50 (a bool is no value), `_disposition == "keep"`).
* `hardening.is_refuse(rec)`: False for a kept record (so `mark_refuse` leaves it unflagged).
* `hardening.refuse(w, eid, created=True)`: no-op for a kept record (no flag, no created flow).
* `model.add_scraps`: trimmings join only a pile that is refuse (`waste is True`), else they start their own pile.
  In an episode every unkept pile is already flagged by `mark_refuse` (episode_start, before the baseline), so this
  changes nothing for a pile that is refuse.

## Deviations

* `kept` is a copy of `admin_inventory.hardening.kept`, not an import of it: importing admin's module from food
  would load the admin domain under `HOUSE_SIM_DOMAINS=core,food` (test_food_hardening runs that way). The review's
  fix is one shared `kept` in `systems/core.py`, which is the main session's file (verify_B_lean
  `main_session_helpers`). The copy carries a `shortcut:` comment; when core holds `kept`, food imports it and
  deletes its copy (one line plus the definition).

## Known gaps

* Pets (`pets/hardening.py` is_refuse) and cleaning (ignores `keep`) still have the same defect; not food's files.
* A pre-episode setup verb that peels onto an authored, still-unflagged pile now starts a second pile instead of
  merging (`mark_refuse` has not run yet). No authored spec does this; both piles are refuse either way.

## How to test

* `python -m unittest tests.test_food_hardening -k keeps -k joins`: the two regression tests
  (`test_refuse_someone_keeps_is_never_flagged` replays the reviewer's repro: prep_scraps with keep / sentimental /
  protected / owner / _disposition / _important / value 60 -> `is_refuse` False; then a scene: kept bones and a kept
  sleeve are unflagged at the baseline, a pair of gloves with an owner is not refuse after `take_off`, and binning
  the kept bones is a `house.lost` / `house.removed` / `house.hidden` failure. `test_peel_never_joins_a_pile_someone_keeps`:
  peeling onto a board with kept bones leaves the bones at 40 g and makes a new `waste: true` pile).
  Before the fix the first failed on `{'keep': True}` (then, with only is_refuse fixed, on the gloves' `waste`), the
  second with `77.72 != 40.0`.
* Results: see "Verification" below.

## Verification

* `python -m unittest tests.test_food tests.test_food_hardening`: 211 tests OK; with `HOUSE_SIM_STRICT=1`: 211 OK;
  `HOUSE_SIM_DOMAINS=core,food python -m unittest tests.test_food_hardening`: 37 OK (4 skipped, none of them new).
* `tools/orchestration/green_tests.py 3 --json <scratch>/green.json` (`green.log`): 100 files, 200 runs, 184 ok.
  `test_food.py` (174) and `test_food_hardening.py` (37) pass in both modes. 16 runs in 8 files fail, in both modes,
  none in a food file and no traceback with a food frame: `test_attribution` (the fan and loose papers),
  `test_dialogue` (the vocabulary tables need `tools/vocab.py --markdown`), `test_eval_leaderboard` (the regen
  script's cd line), `test_ledger` (`test_waste_at_the_baseline_may_go`, a pure ledger case on a cup),
  `test_lint` (2 static review cases), `test_navigation_robot` (the shed door), `test_room_golden` (awaiting the main
  session's re-record), `test_verify_hardening` (`private.ran` is true: WP6's). The same set as
  handoff_WP-D_pets-fix plus `test_eval_leaderboard` (house_sim/eval is another package's, edited in the tree).
* Room golden A/B (`<scratch>/golden_ab.py`): the 8 script runs and 20 fixed-spec reference plans computed with
  food's `kept` and with it patched to `False` are identical, so this change adds nothing to the golden diff.
* All authored specs in own mode (`<scratch>/ab.py`, the live tree): 243 specs on seeds 0, 1, 2, 41 and 97: 1,215 /
  1,215 pass (`own_all.json`).
* `tools/py39_lint.py house_sim/systems/food tests/test_food_hardening.py tests/test_food.py`: 19 files, 0
  violations.
