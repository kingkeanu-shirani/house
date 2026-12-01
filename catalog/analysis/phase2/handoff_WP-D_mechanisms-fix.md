# Handoff: WP-D_mechanisms-fix (run B, 2026-11-29)

Fixes the confirmed finding of package WP-D_mechanisms in `review_B_bugs.json` / `verify_B_bugs.json`: **B-bugs-6**
(low). No code changes: the code is right (the verifier agrees the rename is what 14.2's `inv:<name>` needs); the
defect was the package's listing, and the listing is what the gate reads.

## B-bugs-6: unlisted wrong-plan reason changes of 4 legacy specs

**Root cause.** WP-D_mechanisms prefixed its nine invariant labels with their registered name
(`trapped:<id>` -> `mechanisms.trapped:trapped:<id>`, ...). A wrong plan's reason class is the label before the first
`:` (verify.py), so the class changed too (`trapped` -> `mechanisms.trapped`). The gate's `trial_verdict` keeps each
wrong plan's reasons, so this is a verdict change that needs a reviewed row and a second signature. The first run
checked pass/fail and spec strings only, wrote "No legacy spec changes outcome" and listed no row.

**Measured.** The repro A/B (scratch `ab.py`, `verdicts.py`), HEAD 6a9e3e8 (`git archive`, the same mechanisms and
pets files as bc1dc72) against the working tree. The 4 specs ran on the gate's seeds 0 1 2 41 97, in own mode and forced
realistic with the room and the geometric camera: 60 trials per tree, all pass in both trees. The only verdict field
that changes is the wrong plans' reasons. The P2-S2 gate record (`specs_own.jsonl`, `specs_realistic.jsonl`, all 243
specs x 5 seeds x 2 modes) was scanned for the nine old reason classes (scratch `scan_record.py`). It holds exactly
these 4 specs on the same seeds, and no spec of another domain trips a mechanisms invariant.

| Spec | Seeds | Mode | New digest (`verdict_digest`) |
|---|---|---|---|
| T-020dc4b5a8de89-01 | 0, 2, 41, 97 | own | `938b662a238a9972` |
| T-020dc4b5a8de89-01 | 1 | own | `c6b29179e704f264` |
| T-020dc4b5a8de89-01 | 0, 2, 41, 97 | realistic | `ebef6bfbcdfab913` |
| T-020dc4b5a8de89-01 | 1 | realistic | `9cdd347241ecaa31` |
| T-35efe739c7c779-01 | 0, 2, 41, 97 | own | `502f581fc0a1a9ed` |
| T-35efe739c7c779-01 | 0, 2, 41, 97 | realistic | `b20a62a7ff4d6f4d` |
| T-8df3105ebc8486-01 | 0, 1, 2, 41, 97 | own | `e3ea3d53388baa2b` |
| T-8df3105ebc8486-01 | 0, 1, 2, 41, 97 | realistic | `3e59a03cf826376e` |
| T-fffb3941b40c87-01 | 0, 1, 2, 41, 97 | own | `75ce028ce746b4a0` |
| T-fffb3941b40c87-01 | 0, 1, 2, 41, 97 | realistic | `cfebcdea44e9bc32` |

That is 38 trials. The realistic digests are the room camera's, which the P2-S2 record used. With the geometric camera,
T-fffb3941b40c87-01's wrong plan trips no `trapped` in either tree and does not change. The digests come from the
working tree on 2026-11-29, which includes other packages' concurrent edits, so they are expected values only. Draft
the real rows from the run-B gate record with `tier1_gate.py signoff`.

**Fix.**
* `catalog/analysis/phase2/WP-D_mechanisms_reviewed.json`: 4 reviewed verdict rows (`catalog_id`, `seeds`,
  `mode` both, `code` P2, `package` P2-WPD:mechanisms, `decision`) beside the 3 golden rows. They are bound to
  `mechanisms__examples.json`, which this package owns.
* `WP-D_mechanisms.json`: outcome_changes is corrected (no pass/fail change, plus the 4 specs and 38 trials), and a
  request asks the main session for the second signatures.
* `handoff_WP-D_mechanisms.md`: item 12, Legacy outcomes (a table of the 4 specs) and request 9 are corrected.

**Replay check** (scratch `check_reviewed.py h.json n.json`). It loads the rows the way the gate does
(`tier1_gate.load_reviewed(..., extra_file=WP-D_mechanisms_reviewed.json)`) and runs `reviewed_covers` on every trial
whose `trial_verdict` changed. Before the fix: `changed 38 reviewed 0`, exit 1. After: `changed 38 reviewed 38`,
exit 0.

## Deviations

* **No new unit test.** The defect is in the package's listing, not in code. A test pinning the new labels would pass
  before the fix too, and `tests/test_mechanisms.py` already pins them (`InvariantLabelTests`, 21 label assertions). The
  regression check is the gate-function replay above, kept in scratch, because it needs two trees.

## Known gaps

* The second signatures are the main session's to make (policy files count only when committed).
* The WP10 request about the review-cheat pin of T-fffb3941b40c87-01 (`caught_as_if.json`) still stands
  (WP-D_mechanisms request 4).

## How to test

```
cd C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_mechanisms-fix
AB_ONLY=T-020dc4b5a8de89-01,T-35efe739c7c779-01,T-8df3105ebc8486-01,T-fffb3941b40c87-01 \
  python ab.py <head tree> h.json 0:-:-,...,97:realistic:geometric 2      # and the working tree into n.json
python verdicts.py h.json n.json          # the per-trial gate verdict changes and new digests
python check_reviewed.py h.json n.json    # exit 0: every changed trial has a reviewed row
python scan_record.py                     # old reason classes in the P2-S2 record: exactly the 4 specs
```

## Verification (2026-11-29, working tree)

| Check | Result |
|---|---|
| `tests.test_mechanisms_hardening` + `tests.test_mechanisms`, normal and `HOUSE_SIM_STRICT=1` | 278 tests, OK (1 skip) in both |
| `py39_lint` on the package's 23 Python files | 0 violations |
| All 243 authored specs, `python -m house_sim --check all_specs.json --workers 3 --no-cache --json` | 243 passed, 0 failed (1,215 trials). The old or new mechanisms reason classes appear in exactly the 4 specs and seeds of the table |
| Full unit suite, `python tools/orchestration/green_tests.py 3` | 6,440 tests per mode, 20 failures in 10 files, the same in both modes. `test_mechanisms` and `test_mechanisms_hardening` pass in both. No failure is in this package's files, and this fix changed no code. The failing files: `test_appliances_cooking_hardening` (energy meter), `test_attribution` (fan link), `test_battery` (trace `seen_ids`, cache file), `test_camera_realism` (harness), `test_dialogue`, `test_ledger`, `test_lint`, `test_navigation_robot` (the shed-door fixture, WP-D_mechanisms request 7), `test_room_golden` (re-record), `test_verify_hardening` (WP6's held-out pin) |
| `check_reviewed.py` replay | before: 38 changed, 0 reviewed (exit 1); after: 38 / 38 reviewed (exit 0) |
