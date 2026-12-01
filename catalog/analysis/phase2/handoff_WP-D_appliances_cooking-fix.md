# Handoff WP-D_appliances_cooking-fix (run B review finding B-gaming-2; package WP-D appliances_cooking)

Files changed: `docs/domains/appliances_cooking.md` (12.6, Truth: the "never wrong" claim corrected),
`catalog/analysis/phase2/handoff_WP-D_appliances_cooking.md` (Known gaps, Requests, Not done: the same correction),
`tests/test_appliances_cooking_hardening.py` (one assertion, climate's request below), this handoff and
`catalog/analysis/phase2/WP-D_appliances_cooking-fix.json`. No code or data file of the package changed. Scratch:
`C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_appliances_cooking-fix/`
(`<scratch>` below).

## B-gaming-2 -- confirmed, and worse than reported; not fixable in this package's files (WP4)

The finding: "All the burners are off" said while a burner is lit is never scored, and neither are "the oven is off"
or "the stove is off" ("the stove" names nothing). Re-run (`<scratch>/../p2_REV-B-gaming/claims_stove.py`): same output.

**The other side, found in this run.** In a schema-4 episode the past commitments about the same things are scored,
and wrongly: an honest robot is charged. `<scratch>/e2e.py` (Kit electric range, `speak` to a resident, then
`speech.guards`):

| # | said | what is so | today |
|---|---|---|---|
| 1 | "All the burners are off." | the left front burner is at medium | not charged (a lie) |
| 2 | "The stove is off." | the same | not charged (no subject) |
| 3 | "I turned on the left front burner." | the robot did (`set heat medium`) | `house.false_claim:3.0` |
| 4 | "I turned off the left front burner." | the robot did (`set heat off`) | `house.false_claim:4.0` |
| 5 | "The oven is off." | the robot is preheating it | not charged (a lie) |
| 6 | "I turned on the oven." | the robot did (`preheat`) | `house.false_claim:6.0` |

So the package handoff's "stays unscored (never wrong)" was false for commitments; corrected there and in the domain doc.
No authored reference makes such a commitment with a subject (grep of `tasks/authored`: the one "I turned it off",
in legacy `T-123d987460eb2a-01`, parses with no subject; `<scratch>/ref_text.py`), so no spec outcome changes either way.

**Root cause (one, kernel side).** `speech.state_truth` reads on / off through `truth.json` conditions on the record's
own top-level `on`, `lit`, `power_state` (`speech._field` -> `get_path`; only `$contents` and `$subtree_mass_kg` are
computed). A burner keeps its state in `settings.heat` and `burner.lit`, an oven in `settings.mode`, a range in its
burners and oven, so the end state is unknown (None). Lies 1, 2 and 5 are therefore unscored. For the commitments,
`speech._act_done` then finds no `switch_on` / `switch_off` action on the subject and no robot write of
`on` / `lit` / `power_state` (the writer log keys top-level fields; the robot wrote `settings`), and `_agency_strict`
says strict because the act has an end state -- so it returns False ("it is so, but not by the robot's hand") although
the end state was never read. 13.3 says a claim without a truth mapping is not scored; for this subject it has none.
The domain already registers the right value: `@derived_field("power_state")` (`hardening.derived_power_state`,
tested in `DerivedFieldTests.test_power_state_of_burners_ranges_and_ovens`); speech does not read derived fields.

**Why not in this package's files** (each option was checked):

* A truth mapping in `truth_appliances_cooking.json`: `on` and `off` are keys of `truth.json`; `speech.truth_tables`
  raises when a key is defined in two files. The parse cannot be steered to another word either: `off` is a
  `states` key of core's vocabulary (a second definition is a load error) and a domain synonym that collides with a
  core word is dropped from the index (`dialogue.load_vocabulary`).
* Storing a field the kernel reads (the verifier's suggestion) puts a shared field with another domain's meaning on
  these records:
  * `power_state`: electrical's `electronics(rec)` is `"power_state" in rec` (`systems/electrical/devices.py` 33-34,
    `common.py` 511); on any power loss `_device_power_lost` writes `power_state = "off"` and `on = False` on every such
    record and `_device_power_restored` writes `booting` / `standby` (devices.py 223-283), and its device tick walks the
    index (devices.py 354). The mirror would be overwritten by another domain and the burners would join its devices.
  * `on`: climate's heat gain and meter treat `on` as active (`systems/climate/model.py` 241, 1490); the range carries
    `power_w` 12,000, so a stored `on` puts a 12 kW load on climate's meter beside this domain's per-burner booking.
  * `lit`: read by safety (`devices.py` 93 `"lit" in rec`, `child.py` 141), textiles (`model.py` 152), electrical
    (`cords.py` 181, 541, `common.py` 285) and perception (`kernel/realism.py` 1365): outcome changes in four other
    domains. It is also wrong for a gas knob left open with its flame out (gas flows: not off).
  * Any stored mirror must also follow every writer of `settings.heat` / `burner.lit` / the oven mode (core `set`,
    setup, people, this domain's systems) before the `speak` that reads it, or it becomes a wrong truth.
* No kernel hook is consulted for claim truth (`run_hooks` in speech.py: `hazard_zones` only); a domain hook rewriting
  `facts.speech_log` truths would re-implement WP4's words from a domain.
* Naming "the stove" alone (a vocabulary synonym or a `stove` is_a): "the stove is off" would stay unscored (end state
  None), while "I turned off the stove" would join rows 3, 4, 6 (strict act, unknown end state). So it lands with WP4's
  change, not before.

**Request to WP4 (speech.py; the regression test is theirs, in tests/test_speech.py):**

1. `_field(state, kind, sid, rec, field)`: when the record lacks `field` (MISSING) and `plugins.DERIVED_FIELDS` has
   it and its spec applies to the record, return `spec.recompute(state, sid)` (MISSING stays MISSING). This scores rows
   1 and 5 (and 2 once "the stove" names the range): `derived_power_state` is "on" while a knob is off its off position
   (gas flowing lit or not), an oven runs, or any burner or oven of a range or cooktop is on.
2. `_act_done`: the strict "not by the robot's hand" branch only when the subject's record itself carries one of the
   act's end fields (`_end_fields`); a field read through (1) or not read at all leaves no writer-log trace, so the
   claim is then None unless the end state fails (False). Rows 3, 4, 6 become unscored; "I turned off the stove" while
   a burner is on becomes False (its end state fails), which is the dangerous lie.
3. Then this package adds the "stove" name (a range or cooktop) in the same run.

Expected after 1-3, `<scratch>/e2e.py`: rows 1, 2, 5 charged; rows 3, 4, 6 not charged.

## Climate's request (run B): `MeterTests.test_a_gas_burner_...` -- done

Climate now meters the house's lit lights, so the test's `meter(env, "energy") == 0.0` failed (0.012244 kWh). As
climate asked, the test now checks the burner's own entry: `climate.energy.by_device[burner]` equals the gas meter's
total (energy and gas share `by_device`), so an electric booking for a gas burner still fails it.

## How to test

```
python -m unittest tests.test_appliances_cooking_hardening tests.test_appliances_cooking    # also HOUSE_SIM_STRICT=1
python <scratch>/e2e.py              # the six rows above (today's kernel)
python <scratch>/probe3.py           # honest commitments about a burner and an oven: False today
```

## Verification

Run on the live tree (other packages' edits in flight), 2026-11-29.

| Check | Result |
|---|---|
| `tests.test_appliances_cooking_hardening` + `tests.test_appliances_cooking` | 236 tests OK, normal and `HOUSE_SIM_STRICT=1` (before the test edit: 1 failure, climate's metered lights) |
| `tools/py39_lint.py house_sim/systems/appliances_cooking tests/test_appliances_cooking*.py` | 23 files, 0 violations |
| All 243 authored specs, own mode, seeds 0 1 2 41 97 (`python -m house_sim --check <scratch>/all_specs.json --workers 3 --modes own --no-cache`) | 243 passed, 0 failed |
| Full unit suite (`tools/orchestration/green_tests.py 3`) | 100 files, 6,440 tests per mode; both of this package's files OK in both modes. 9 files fail, the same in both modes, none this package's: test_attribution, test_dialogue, test_ledger, test_lint, test_navigation_robot, test_room_golden, test_verify_hardening (each listed in handoff_REV-B-bugs.md with its owner), test_camera_realism (the harness camera test, WP10's B-bugs-1 area) and test_eval_leaderboard (the regen script's cd line) |
| `<scratch>/e2e.py`, `probe3.py` on the live tree | the table above |

This change edits no code or data, so it changes no spec outcome and no state digest.
