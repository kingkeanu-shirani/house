# Handoff: review of run B, lean-and-load lens (review_B_lean)

The structured result is `catalog/analysis/phase2/review_B_lean.json`. It has 12 findings: 2 high, 2 medium and 8 low.
Each one names the package whose files must change and gives a repro I ran. No project file was edited.

The repro scripts are in `C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_REV-B-lean/`
(`<scratch>` below). Run each one with `python <scratch>/<script>` from the project root.

I assumed this load: 243 specs x 5 seeds x 2 perception modes, run by one `--workers 1` harness process, and G11 over the
2,720-spec catalogue. No authored spec is schema 4 yet, so B-lean-1, 2, 4 and 9 do nothing today. They take effect as the
specs migrate.

| Id | Owner | Sev. | What | Repro |
|---|---|---|---|---|
| B-lean-1 | WP10 | high | `run._IDLE_CACHE` has no bound: 1.25 MB per (spec, seed, mode), so about 3 GB per harness pass and about 34 GB at the wave. Fix: clear it at 64 entries (the kernel's `_DERIVED_CACHE` pattern) | `t_idle_mem.py` |
| B-lean-2 | WP10 | high | G11 replays every carried record again at every gate run, about 5.9 CPU-h per run at the wave. Each run also re-appends the record to `evidence.jsonl` (about 138 MB per run), because the plan ignores `carried_to` and `replays` grows on every call. Fix: skip the replay when `carried_to == current` | `t_replay.py`, `t_record.py` |
| B-lean-3 | WP-D_plumbing_liquids | medium | Nine copies of the resources.json meter add. plumbing's `meter_add` hardcodes the water path, and mechanisms and outdoor_plants go through it. The energy copies put gas into `by_device` and skip `cost_usd`. Fix: one `meter_add` next to `ledger.meter_value`, about -170 lines | `t_meter.py`, `t_energy.py` |
| B-lean-4 | WP10 | medium | `branch_diff_for` caches by episode seed, so 5 episodes cost 25-30 reference runs where 5-10 are needed. Fix: cache the trace of each seed | `t_branch.py` |
| B-lean-5 | WP-D_cleaning | low | Nine `mess_flow` wrappers give different answers for a self-flow and for 1e-6 l. Fix: one `core.mess_flow` next to `core.log_mess_move`, about -60 lines | `t_flow.py` |
| B-lean-6 | WP-D_outdoor_plants | low | Eight identify-first hooks with four different parameter filters. Fix: extend `Engine._refuse_novel_operate` to every entity parameter, about -80 lines | `t_identify.py` |
| B-lean-7 | WP-D_food | low | Four refuse predicates. food and pets ignore every keep mark, and cleaning ignores `keep`. Fix: share admin's `kept()` | `t_refuse.py` |
| B-lean-8 | WP-D_plumbing_liquids | low | The five liquid measures each compute all five kinds, which is 17-24 % of every `project()` sample. Fix: `parcels(state, kind)` | `t_parcels_big.py`, `t_parcels.py` |
| B-lean-9 | WP10 | low | `idle_key` re-hashes all the code (0.09 s) at every schema-4 episode, and its `code=` argument is passed only by tests. Fix: hash once per process | `t_fp.py` |
| B-lean-10 | WP6 | low | `battery.audit` ignores its `builds=` argument, and four battery helpers are unreferenced | `t_dead.py` |
| B-lean-11 | WP10 | low | `harden_audit._answer_kind` is unreferenced | `t_dead.py` |
| B-lean-12 | WP-D_admin_inventory | low | Four copies of the reading-dict builder; pets disagrees with the others for `field=''` | `t_reading.py` |

The shared helpers in B-lean-3, 5, 6, 7 and 12 belong in files no run-B package owns: `kernel/ledger.py`,
`kernel/engine.py`, `systems/core.py` and `tasks/perceive.py`. The main session adds the helper, and the named owner and
the other listed packages then delete their copies. About -380 lines are possible in total.

I checked these and found them fine: the hazard_zones hooks, `derived_view` and the domains' derived fields, the
mark_refuse loops, the battery budget and audit caches, and the fork snapshots. `battery.heldout_rates` is unreferenced
but is not counted, because it is an S7 integration WP6 has already requested from WP5.

I did not measure:
* the real cost of `seeds.coverage()` inside `branch_diff_for`;
* the size of a full-level record (I measured the standard level only: 50,850 bytes);
* the idle-cache size for specs with large houses.
