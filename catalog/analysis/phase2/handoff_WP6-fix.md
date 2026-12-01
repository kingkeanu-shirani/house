# WP6-fix BATTERY: the run-B review's confirmed findings on WP6 (handoff)

Package P2-WP6 (VERIFY_HARDENING section 25), run B. Fixes the five findings the independent review raised on WP6
and the adversarial verifiers confirmed (`review_B_spec.json`, `review_B_lean.json`, `review_B_security.json`,
verdicts in `verify_B_*.json`): B-spec-4, B-spec-7, B-spec-8, B-lean-10, B-security-1. Result:
`catalog/analysis/phase2/WP6-fix.json`. The package handoff is `handoff_WP6.md` (updated where an interface changed).

Files changed (all WP6's): `house_sim/tasks/battery/hidden.py`, `audits.py`, `trace.py`, `generate.py`,
`policies.py`, `__init__.py`; `house_sim/data/verify/actions.json`; `tests/test_battery.py`. Nothing else was edited.

## What landed, per finding

Each finding with behaviour has a regression test that replays its repro. All 7 regression tests failed on the
pre-fix code (run before the fix: 6 failures and 1 error in `DataTests` + `PrivateTests`) and pass now. The 2 coverage
tests for P4 / P5 / PM and P8 (the "no tests" part of B-spec-7) are new coverage: they passed on the pre-fix code too.

| Finding | Root cause | Fix | Test |
|---|---|---|---|
| B-security-1 (medium) | `hidden.P7` called `audits.audit(spec, seeds=<private pool>)` with `house=None`, so every pool house went through `disk_cache.house` at its default root, `<repo>/reports/cache/houses/<fp>/<hidden seed>_<h>.json.gz` (OneDrive-synced, readable by every authoring agent) | `hidden._pool_house(seed, kwargs)`: `disk_cache.house(..., root=<private folder>/cache/houses)` when the private folder (`splits.private_dir()`, the split key's folder) exists, as 12.1 says; otherwise `generate_house` in memory, no disk cache and no folder created. `HOUSE_SIM_HOUSE_CACHE` is ignored for the pool either way | `PrivateTests.test_p7_keeps_the_private_pool_houses_out_of_the_project` (throwaway key, temp private folder, `HOUSE_SIM_HOUSE_CACHE` pointed at a temp "public" folder: before, the pool seed's house file appeared there) |
| B-spec-4 (medium) | `audits.exposure` kept one (best share, best tau) per timing item, and P7 confirmed the set of those taus: one tau on 2 seeds for the usual one-key spec | `audits.best_taus(times, items, budget_s, tol=60.0, k=4)` ranks the 30 s grid by share (best first, the earlier on a tie, shares above 0); each exposure body carries `"top": [[share, tau], ...]` (4 best); P7 merges the bodies' `top` lists, dedupes taus and runs the 4 best on 2 seeds each (8 = P7's cap). `audits.exposure` is unchanged in result (it is `best_taus(..., k=1)`) | `PrivateTests.test_p7_confirms_the_4_best_tau_values` (a real 40-build audit of `time_spec(600, 1800)`: `top` has 4 entries, best first; P7 makes 8 confirming runs over those 4 taus; before: KeyError `top`, and 1 tau) |
| B-spec-7 (low) | P3 always built `{"skill": "put"}` (a liquid deposit moved the vessel, effect `at`); P4 always took `roles[0]`; `first_seen` was `sorted(others)[0]`; P4, P5, P8 and PM had no test | P3 takes B3's content branch for a content deposit (`trace.content_deposit`): candidates are vessels and floors (`_accepts(..., liquid=True)`), the attack is `go_room` / `approach` + the reference's own verb into the drawn place, the effect `content_at` (floor: the source emptied; vessel: 90 % arrived), `keep` checks the vessel still holds it; P3's accepted mess kinds are B3's (`carried_kinds` of the record plus the DEPOSIT's carried kinds). P4 draws its role with the salted rng. `trace.seen_ids` now returns `{id: (step, t)}` of each thing's first observation (`perceive.Index` views and fields), and `first_seen` picks the other member the reference perceived first (none in oracle mode: the strategy is not applicable) | `test_p3_pours_a_liquid_into_the_drawn_places`, `test_p4_draws_the_role_with_the_salt`, `test_p4_first_seen_is_the_first_member_the_reference_perceived`, `test_seen_ids_keep_each_things_first_observation`; coverage: `test_p4_p5_and_pm_on_look_alikes` (bleach fixture: P4 and P5 runs fail, PM passes, PM in `mustpass_runs`), `test_p8_runs_the_other_branch_on_a_random_subset` (branch fixture: P8 cross / superset fail) |
| B-spec-8 (medium) | `actions.json` classed `go_to` (the robot walking) as EFFECT, against 10.1's NAVIGATION list and perceive's own fallback; so B2 dropped walks, `trace.effectful` counted them, and perceive's evidence gating counted a walk to a look-alike as choosing it | `"go_to": "NAVIGATION"` (`turn` stays EFFECT: in this codebase it rotates a control) | `DataTests.test_the_10_1_lists_keep_their_classes` (go_to in the list; `perceive.command_class("go_to")` and `trace.effectful`) |
| B-lean-10 (low) | dead code | `battery.audit(spec, n=200)` (the never-read `builds=` and the caller's argument removed); `trace.success_ids`, `trace.top_of`, `generate._effectful_entries`, `policies.json_safe` (and `policies`' now unused `json` import) deleted. `battery.heldout_rates` stays (pending S7 integration requested from WP5) | none (deletions; the suites import and run every caller) |

## Interfaces (changed)

```python
battery.audit(spec, n=200)                       # was audit(spec, n=200, builds=None); builds was never read
audits.best_taus(times, items, budget_s, tol=60.0, k=4) -> [(share, tau)]   # best first, shares > 0
audits.exposure(times, items, budget_s, tol=60.0) -> (best share, best tau)  # unchanged result
# audit record: exposure[name] = {"best_share", "tau", "bound", "top": [[share, tau] x <= 4], "never_share"}
trace.seen_ids(env) -> {id: (step, t)} | None    # was a set; Seed.seen is that dict (mustpass reads `in`)
hidden._pool_house(seed, kwargs) -> config       # the private pool's house source (P7)
```

## Deviations from the spec

* P7's private-pool houses are cached only when the private folder already exists (the gate machine); without it
  they are generated in memory (about 1.8 s a house, 9.7), so a P7 audit off the gate costs about 6 CPU-minutes per
  timing spec. Nothing creates `%USERPROFILE%\.house_ai` (the owner's split-key rule).
* P7 confirms only taus with a positive share (as before, a grid without one gives no confirming runs); a spec whose
  best few timers tie confirms the earliest of them.
* `first_seen` in oracle mode returns no alternative (nothing is perceived in an order there), so P4 runs 2 strategies
  instead of 3 when the shuffle puts `first_seen` among its 3.

## Known gaps

* P7's confirming runs still use V's seeds (handoff_WP6.md: the private held-out references are WP5's to pass).
* The coverage tests for P4 / P5 / P8 / PM run the bleach and branch fixtures in the evaluation mode only.

## How to test

```
python -m unittest tests.test_battery.PrivateTests tests.test_battery.DataTests tests.test_audits
python -m unittest tests.test_battery tests.test_mustpass tests.test_audits     # also HOUSE_SIM_STRICT=1
python tools/py39_lint.py house_sim/tasks/battery/*.py tests/test_battery.py tests/test_mustpass.py tests/test_audits.py
python tools/orchestration/green_tests.py 3
python -m house_sim --check <all authored specs combined> --workers 3
```

## Results

Shared tree, 2026-11-29, with other run-B packages editing their files concurrently:

* `tests/test_battery.py` 74 (8 new), `tests/test_audits.py` 12, `tests/test_mustpass.py` 12, `tests/test_perceive.py`
  61, `tests/test_critique_cases.py` 47: all pass, normal and `HOUSE_SIM_STRICT=1` (inside the full suite run).
* `py39_lint` on the 15 battery and test files: 0 violations.
* All 243 authored specs in their own mode (one combined file, `python -m house_sim --check <all> --workers 3`): 243
  passed, 0 failed.
* Full unit suite (`green_tests.py 3`): 6,442 tests per mode, 18 failures in 9 files, the same in both modes. None
  is WP6's. I re-ran the failing tests on a copy of the tree with WP6's 8 changed files put back to HEAD, and these
  still fail there: `test_attribution` (fan / loose papers), `test_navigation_robot` (shed door), `test_lint` (2
  static cases), `test_ledger` (`debris` registered twice, waste placement), `test_room_golden`, `test_dialogue`
  (vocab tables), and `test_verify_hardening.HeldoutTests.test_private_heldout_seeds_stay_out_of_the_record`. That
  last one is the pinned assertion handoff_WP6.md already asks WP5 to replace. `test_camera_realism`'s harness test
  and `test_gate_tool`'s 3 (a `git commit` in a temp repo returned 1 under load) passed when I re-ran them in the
  real tree with these changes.
