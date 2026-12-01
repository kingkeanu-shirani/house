# Handoff WP-D_outdoor_plants-fix (run B review finding B-lean-6; package WP-D outdoor_plants)

The structured result is `catalog/analysis/phase2/WP-D_outdoor_plants-fix.json`. Files changed: `tests/test_outdoor_plants_hardening.py` (one
test and one import), `catalog/analysis/phase2/handoff_WP-D_outdoor_plants.md` (item 11 and request 7), this handoff and the JSON. No code of
the package changed. Nothing committed, nothing under `%USERPROFILE%\.house_ai`, no network, every file LF. Scratch:
`C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_WP-D_outdoor_plants-fix/`.

## B-lean-6: eight identify-first hooks with four parameter filters. Not fixable in this package's files

**The finding.** Eight domains each have a before hook that loops over a verb's parameters and calls `ctx.refuse_unfamiliar`. They check
different parameters. The reviewer's `t_identify.py` (re-run 2026-11-29, same output):

| parameter type | admin | cleaning | climate | outdoor_plants | plumbing | textiles | tools_vehicles |
|---|---|---|---|---|---|---|---|
| entity | REFUSE | pass (its own copy) | REFUSE | REFUSE | REFUSE | REFUSE | REFUSE |
| list | pass | pass | pass | REFUSE | pass | pass | pass |
| any | pass | pass | REFUSE | REFUSE | pass | pass | pass |
| str | pass | pass | REFUSE | pass | pass | pass | pass |

The proposed fix is one kernel check, `HouseEnv._refuse_novel_operate` (`kernel/engine.py:797`), extended to every parameter that names an
entity. That is this domain's rule. The eight hooks would then be deleted. The reviewer and the verifier both name `kernel/engine.py` (the
main session's file) as the place of the fix. They name this package only as the owner of the reference rule.

**What is in this package.** `hardening.unfamiliar_first` is the reference rule and behaves correctly:

* it checks the types `entity`, `target`, `any` and `list`, and walks the values of a list;
* it runs at order 1 on all 30 verbs (`verbs.py:2523`), in a step and in a nested leaf;
* it is a no-op in oracle mode.

I checked every parameter of the 30 verbs. None that names an entity has a type the rule skips. The 32 `str` parameters are choice lists, except
`prune branch`, which is an id in the plant's own `branches` list and not an entity. The 3 `cell` parameters and the 1 `text` parameter hold
no entity ids either.

Deleting the hook now would reopen what it closed. With the hook removed and the kernel unchanged, 3 `UnfamiliarTests` fail (below).

**What landed.** A regression test for the list case, which no test covered:
`UnfamiliarTests.test_a_thing_named_in_a_list_parameter_is_refused_until_identified`. An unfamiliar thing in a bed is named in `weed`'s
`select` list. A houseplant, a garden hoe and a leaf bag must each get the kernel's identify-first refusal. Without the rule, `weed` pulls the
hoe as a weed: `(True, '', '{"removed": ["<thing>"]}')`. This test is the acceptance check for the kernel move. Before it, a kernel rule
that dropped lists would have passed every outdoor_plants test.

**Migration check** (scratch `t_kernel_rule.py MODE [test ids]`, all 223 tests of `tests/test_outdoor_plants*.py` in one process):

| mode | what it does | result |
|---|---|---|
| `baseline` | the tree as it is | 223 / 223 pass |
| `nohook` | the 30 hook registrations removed, kernel unchanged | 3 fail: `test_a_named_unfamiliar_receptacle_or_source`, `test_a_destination_named_in_a_free_parameter_is_refused_alike`, the new list test |
| `kernel` | hook removed, the 30 verbs set `operates=True`, `_refuse_novel_operate` checks every entity, target, any and list parameter | 223 / 223 pass (the earlier 222-test run also passed) |

The rule that passed, as the body of `_refuse_novel_operate`:

```python
if self.realism is None or not spec.operates:
    return
entities = self.world.s["entities"]
for pname, param in sorted(spec.params.items()):
    if param.get("type") not in ("entity", "target", "any", "list"):
        continue
    value = args.get(pname)
    for eid in value if isinstance(value, (list, tuple)) else (value,):
        record = entities.get(eid) if isinstance(eid, str) else None
        if record is not None and self.realism.novel_unidentified(eid, record):
            raise ActionError(NOVEL_OPERATE_MESSAGE, "precondition")
```

**Before the main session lands it** (I checked this; I did not run it):

* **The generalized check reaches other verbs too.** 109 verbs are `operates=True` (core's open, close, lock, switch and set, plus the
  domains' verbs). 68 of them have another parameter that names an entity, so all 68 would change: `tool`, `destination`, `item`,
  `grip_aid`, `value` (type `any`) and `take_photo`'s `subjects` (a list). A photo of an unfamiliar thing would then be refused. That may be
  wrong.
* **Two ways to scope it.** The main session can give the check its own opt-in flag on `ActionSpec` instead of `operates`. Or it can accept
  the 68 changes and A/B them. Either way, the docstring of `operates` ("works its target as a device or mechanism") no longer describes what
  the flag does.
* **The other domains.** Climate's hook also checks `str` parameters. The kernel rule above does not, so climate has to confirm that none of
  its `str` parameters names an entity. Cleaning calls its own `state.refuse_unfamiliar`, which gives the same message.
* **This domain's part after the kernel lands:** add `operates=True` (or the new flag) to the 30 verbs' `@action` declarations in `verbs.py`.
  Then delete `hardening.unfamiliar_first`, `hardening.guard_verbs` and the `H.guard_verbs(DOMAIN_VERBS)` line. That is about 18 lines. The
  docstring's "No-op in oracle mode" is already true of the kernel check. The order is the same: the kernel check runs before every before
  hook, and this hook runs at order 1.

## Interfaces

Unchanged. `hardening.unfamiliar_first(ctx)` and `hardening.guard_verbs(names)` stay until the kernel move.

## Deviations from the spec

None.

## Known gaps

* The latent leak is still open in the other seven domains' hooks until the kernel change lands: a `list` or `any` parameter that names an
  entity passes there. No current verb outside outdoor_plants has one (the reviewer's and the verifier's finding).

## How to test

```
python -m unittest tests.test_outdoor_plants_hardening tests.test_outdoor_plants            # also HOUSE_SIM_STRICT=1
python -m unittest tests.test_outdoor_plants_hardening.UnfamiliarTests
python <scratch>/t_kernel_rule.py baseline|nohook|kernel [test ids]                      # the migration check above
python <scratch>/t_list_param.py [nohook]                                                # weed select=[an unfamiliar thing], with and without the hook
python C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_REV-B-lean/t_identify.py
```

## Verification

Run 2026-11-29 with the final files (logs in the scratch folder):

* `tests.test_outdoor_plants_hardening tests.test_outdoor_plants`: 223 tests (76 + 147). Normal run: OK (`t_norm.log`). `HOUSE_SIM_STRICT=1`:
  OK (`t_strict.log`). `UnfamiliarTests` with `HOUSE_SIM_DOMAINS=core,outdoor_plants`: 6 OK.
* The new test fails without the rule and passes with it: `t_kernel_rule.py` modes `nohook` and `kernel` (table above). In `kernel` mode all
  223 tests pass (`out_kernel223.txt`).
* `py39_lint.py tests/test_outdoor_plants_hardening.py house_sim/systems/outdoor_plants`: 19 files, 0 violations. The test file is LF.
* Every authored spec in its own mode (`all_specs.py`, `--check FILE --modes own --workers 3`): 32 files, 243 passed, 0 failed.
* Full suite, `green_tests.py 3` (`green.log`, `green.json`): 6,449 tests in the normal run. 15 runs fail, in 8 files: `test_attribution` (1),
  `test_dialogue` (1), `test_gate_tool` (1, normal run only), `test_ledger` (1 failure, 8 errors), `test_lint` (3 static review cases),
  `test_navigation_robot` (1), `test_room_golden` (2) and `test_verify_hardening` (1). None of them reads this package's tests. This run
  changed no code of the package.
  * `test_dialogue`, `test_gate_tool`, `test_ledger`, `test_lint`, `test_room_golden` and `test_verify_hardening` already failed in run B's
    record of the before tree (handoff_WP-D_outdoor_plants.md, Verification).
  * `test_attribution`'s `test_the_fan_the_robot_aims_at_loose_papers_is_charged_with_them` and `test_navigation_robot`'s
    `test_shed_door_shuts_robot_in_unless_held` are new. Both still fail when every domain except outdoor_plants is loaded
    (`HOUSE_SIM_DOMAINS`), so the cause is another package's concurrent edits, not this one.
  * Both `tests/test_outdoor_plants*.py` files pass in both modes in this run.
