# P2-S4 room golden review (G8, `tests/data/room_golden.json`)

Re-recorded by the main session's close-out of run B (`--by P2-S4-close`) on 2026-11-30, on the working tree of
P2-S3 + P2-S4 (HEAD 6a9e3e8 plus the uncommitted run B tree). Owners of the golden: P2-WP2 / WP4 / WP11 (none in the
P2-S3+P2-S4 union, so the merge did not record it). Scratch: `%USERPROFILE%\house_ai_closeout_scratch` (not committed).

## Verdict

**Every changed path is explained by a run B package's stated change or by the writer of the field in a run B file;
nothing unexplained.** 271 path patterns, 251 golden entries re-recorded (8 script runs, 243 reference plans), all
"edited". Steps, time, passes and refusals unchanged in every entry except the three safety references whose traces
safety's handoff names (below). Fixed specs and scripts unchanged; no known-failing pin.

## Base: why bc1dc72 and not HEAD

The golden was last recorded at fc9eba1 (WP2, history entry `logs.gone`), and `house_sim/` and `tasks/` are identical
between fc9eba1 and bc1dc72. HEAD 6a9e3e8 ("hi") already commits 231 run B files (admin_inventory, plumbing_liquids,
cleaning, food, ... hardening), so a HEAD -> tree diff (asked for; done: 255 of 275 files, 36 patterns, all a subset of
the table below) misses most of what the re-record changes. The attribution is therefore against bc1dc72, the code the
golden was recorded with (`golden.py check --all` on a bc1dc72 worktree: **equal**), which is also the base every
WP-D package's own A/B used ("HEAD 6a9e3e8 with this package's files at bc1dc72").

## Commands

```sh
git worktree add <scratch>/golden_head HEAD          # removed at the end
git worktree add <scratch>/golden_base bc1dc72       # removed at the end
(golden_head)  python tools/golden.py dump --all --workers 3 --out <scratch>/before
(golden_base)  python tools/golden.py dump --all --workers 4 --out <scratch>/base
(golden_base)  python tools/golden.py check --all --workers 4          # golden: equal
(this tree)    python tools/golden.py dump --all --workers 3 --out <scratch>/after
python tools/golden.py diff <scratch>/before <scratch>/after            # 275 compared, 255 changed, 36 patterns
python tools/golden.py diff <scratch>/base <scratch>/after --limit 1000 # 275 compared, 261 changed, 271 patterns
python tools/golden.py record --by P2-S4-close --classes "<the classes in the history entry>" --workers 4
python -m unittest tests.test_room_golden                               # OK (9 tests)
HOUSE_SIM_STRICT=1 python -m unittest tests.test_room_golden            # OK
HOUSE_SIM_GOLDEN_ALL=1 python -m unittest tests.test_room_golden        # OK (also with HOUSE_SIM_RUN_CACHE=0, house cache off)
```

House caches (`HOUSE_SIM_HOUSE_CACHE`) and the check log (`HOUSE_AI_CHECK_LOG_DIR`) pointed at scratch, one cache per
tree. Per-entry attribution: scratch `pattern_table.py` (tools/golden.py's own `pattern()` / `leaf_diffs()`, one row
per pattern listing the entries it touches) and `attribute.py` (rules below; exits 1 on any unmatched pattern: 0).

## Entries re-recorded

* `runs/0..3/oracle`, `runs/0..3/realistic` (8): reset and step state digests on every run (climate readings, the
  house water meter, admin_inventory's baseline refuse flag and standby power, outdoor_plants' turf_wear on seeds 1 and
  2); step observation digests change only in `runs/0/oracle` and `runs/2/oracle` from step 3 (a visible spent paper
  roll's `waste`, oracle only; realistic hides it, as admin_inventory's row says). Each step's action, ok flag and
  seconds unchanged.
* `specs/*` (243): the final state digest of every reference. Every entry has climate's `entities.*.readings`
  (thermostat / hygrometer), most also the water meter and admin_inventory's flags. steps / time_s change only in:

| Entry | steps | time_s | Package |
|---|---|---|---|
| specs/X-bc4e8d373e62c5-01 | 89 -> 92 | 474.935 -> 480.404 | safety (changed reference trace, same verdict) |
| specs/X-befab43585cde3-01 | 37 -> 44 | 2653.336 -> 2664.002 | safety (changed reference trace) + food (worn gloves refuse) |
| specs/X-bf82170244be22-01 | 18 -> 10 | 126.212 -> 75.64 | safety (its A/B reproduces the digest: handoff_WP-D_safety.md) |

  All 243 references still pass on seed 0 (the golden refuses to pin a failing reference; no known-failing entry).
* **T-dda4e199f3f5b0-01** (spec edited: pets' typed finding in variant 0's success, milestone and plans): the golden's
  seed 0 runs variant 2 (approach + check_pet, 2 steps), which the edit does not touch; its entry changes only by
  climate's `entities.thermostat_1.readings` (HEAD -> tree diff of its dump: 4 leaves). steps 2, time 22.8 s, passes
  unchanged.

## Pattern table (bc1dc72 -> this tree)

Leaf changes = `golden.py diff` counts; Entries = dump files (runs files count reset/final state/obs separately).
"safety traces" = the three entries above: every time-dependent field there (`_sched.*`, room air, appliance
thermals, pets' needs, sun angles, nav times, ...) follows the changed trace.

| Pattern | Leaf changes | Entries | Package |
|---|---|---|---|
| `entities.*.readings` | 252 | 251 | climate (thermostat / hygrometer structured readings) |
| `plumbing.meter` | 249 | 249 | plumbing_liquids (house water meter); value of T-28ff695081cd2c-01 textiles_laundry, T-a31f35962e30bd-01 / X-1c71303328a5b8-01 tools_vehicles |
| `entities.*.waste` | 276 | 236 | admin_inventory (baseline refuse) + cleaning / food / pets refuse flags |
| `entities.*.power_state` | 190 | 189 | admin_inventory (printer / shredder standby) |
| `entities.*.standby_w` | 190 | 189 | admin_inventory (printer / shredder standby) |
| `climate.energy.kwh` | 94 | 94 | climate (lights and chargers metered) + admin_inventory (standby) + appliances_cooking (burners) |
| `climate.energy.by_device.*` | 832 | 92 | climate (lights and chargers metered) + admin_inventory (standby) + appliances_cooking (burners) |
| `climate.energy.cost_usd` | 92 | 92 | climate (lights and chargers metered) + admin_inventory (standby) + appliances_cooking (burners) |
| `entities.*.summary.turf_wear` | 134 | 67 | outdoor_plants (lawn wear) |
| `logs.mess_flows` | 28 | 28 | per entry: food, cleaning, pets, outdoor_plants, plumbing_liquids, tools_vehicles, textiles_laundry, navigation_robot, safety, admin_inventory, manipulation (list below) |
| `electrical.house_load_w` | 4 | 4 | admin_inventory (T-dde0) + pets (X-c7a6) + safety traces (X-bc4e, X-bf82) |
| `entities.*.waste_bin` | 5 | 4 | food (T-1df4, T-a03b, T-a853) + admin_inventory (T-73a13) |
| `entities.*.wetness` | 4 | 4 | cleaning (A-c627, T-5c96, T-7e93) + navigation_robot (T-8953 wet footprints) |
| `logs.gone.*.by` | 4 | 4 | pets (a pet eating is volition) |
| `robot.battery` | 4 | 4 | outdoor_plants (T-fa25) + safety traces |
| `robot.battery_min_pct` | 4 | 4 | outdoor_plants (T-fa25) + safety traces |
| `robot.energy_wh_used` | 4 | 4 | outdoor_plants (T-fa25) + safety traces |
| `stats.energy` | 4 | 4 | outdoor_plants (T-fa25) + safety traces |
| `_food_sys.thermal_full_t` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `action_log` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `climate.sun.altitude_deg` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `climate.sun.azimuth_deg` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `climate.sun.dni_w_m2` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._amb` | 48 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._draining_until_s` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._fridge.run_s` | 5 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._peak_c` | 26 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._pushed_aside` | 3 | 3 | mechanisms (shifted -> _pushed_aside) |
| `entities.*._tt` | 93 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._waste_origins` | 3 | 3 | pets |
| `entities.*.discarded_t` | 9 | 3 | food (eggshells) + safety trace (X-bc4e) |
| `entities.*.drained_l` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.filled_s` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.internal_temp_c` | 6 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.pack_seq` | 4 | 3 | manipulation (T-50c7, T-954f) + safety trace (X-befab) |
| `entities.*.pack_z_m` | 4 | 3 | manipulation (T-50c7, T-954f) + safety trace (X-befab) |
| `entities.*.shifted` | 3 | 3 | mechanisms (shifted -> _pushed_aside) |
| `entities.*.temperature_c` | 448 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `event_log` | 3 | 3 | outdoor_plants (T-fa25) + safety traces |
| `facts.last_action.step` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `logs.gone.*.last.waste` | 7 | 3 | pets (T-0adf708ce0749a-01), cleaning (T-5c9694a5a29d0e-01), admin_inventory (T-73a13fb297c40f-01) |
| `nav.odometry_m` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.robot_spot.since_s` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.visits.*.last_s` | 8 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `people.*.climate.comfortable_s` | 5 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `people_log._manip_seen_s` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `plumbing.meter_l` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `robot.battery_temp_c` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*.co2_ppm` | 25 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*.dew_point_c` | 11 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*.humidity` | 18 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*.temperature_c` | 28 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `steps` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `time_s` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `utilities.water_l` | 3 | 3 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_cleaning_watch` | 2 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `_sched.admin_inventory.exposure` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.appliances_cooking.drying` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.cleaning.drying` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.cleaning.waste` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.climate.meter` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.climate.slow` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.food.safety` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.manipulation.timers` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.mechanisms.slow` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.navigation_robot.spare_packs` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.compost` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.garden` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.lawn_growth` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.patio` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.plants` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.pool` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.weather_slow` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.outdoor_plants.yard` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.people.*` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.pets.*` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.plumbing_liquids.census` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.plumbing_liquids.slow` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.safety.batteries` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.safety.pests` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.textiles_laundry.fabric_idle` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.thermal` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.tools_vehicles.filter_load` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.tools_vehicles.hinges` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.tools_vehicles.pads` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `_sched.tools_vehicles.seals` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `cleaning` | 2 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `climate.energy.by_device.range_electric_1_oven` | 2 | 2 | appliances_cooking (add_meter / book_energy) |
| `climate.energy.peak_kwh` | 2 | 2 | climate (lights and chargers metered) + admin_inventory (standby) + appliances_cooking (burners) |
| `entities.*._cl_judged_in` | 8 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `entities.*._coiled_at` | 2 | 2 | plumbing_liquids (_coiled_at) |
| `entities.*._core_c` | 19 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._cycle_s` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._load_w` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._peak_core_c` | 13 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.battery_level` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.charge_rate_w` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.contaminated` | 2 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `entities.*.display_time` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.heat_load_w` | 4 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.in_stream` | 8 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `entities.*.lid_blocked` | 2 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `entities.*.load_a` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.location` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.mess_amount` | 3 | 2 | outdoor_plants (plant debris) |
| `entities.*.mess_kind` | 3 | 2 | outdoor_plants (plant debris) |
| `entities.*.pos` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.relation` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.stream_errors` | 2 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `entities.*.stream_ok` | 8 | 2 | food (stand-in compost caddy judged by cleaning's stream rules) |
| `entities.*.xy_m` | 4 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.approach` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.move` | 7 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.pick_up` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.place` | 5 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.take_off` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.robot.crouch` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.robot.stand` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.visited.*` | 7 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `logs.moves` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.entries.*.time_s` | 7 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.last_pass.time_s` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `obs.visible_entities.*.waste` | 2 | 2 | admin_inventory (visible spent roll, oracle seeds 0 and 2) |
| `people_log.placements.*` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `people_log.placements.*.time_s` | 3 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*._exposure.*` | 9 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*.bladder` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*.hunger` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*.thirst` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*.water_deficit_ml` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `robot.static_v` | 2 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `safety.log.*.time_s` | 5 | 2 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `climate.energy.by_device.range_electric_1_lf` | 1 | 1 | appliances_cooking (add_meter / book_energy) |
| `climate.energy.by_device.range_electric_1_lr` | 1 | 1 | appliances_cooking (add_meter / book_energy) |
| `climate.energy.by_device.range_electric_1_rf` | 1 | 1 | appliances_cooking (add_meter / book_energy) |
| `climate.energy.by_device.range_gas_1_rr` | 1 | 1 | appliances_cooking (add_meter / book_energy) |
| `climate.energy.gas_kwh` | 1 | 1 | appliances_cooking (add_meter / book_energy) |
| `entities.*._developed_flagged` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._dw.metered_l` | 1 | 1 | appliances_cooking (dishwasher metered water) |
| `entities.*._fridge.peak_c` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._fridge.warm_s` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._fuel_mj` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._harm` | 2 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `entities.*._op_status.alive` | 2 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `entities.*._op_status.healthy` | 2 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `entities.*._op_status.isolated` | 2 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `entities.*._op_status.nearest_plant_m` | 2 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `entities.*._perception` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._plumbing_liquids_status` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._preheat` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._robot_moved` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._spill` | 3 | 1 | textiles_laundry (_spill / evaporation flows of wet rags) + cleaning (liner refuse) |
| `entities.*._spoil` | 40 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._stowed.child_accessible` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._stowed.height_m` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._stowed.on_floor` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*._tfast` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.age_s` | 3 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.alive` | 2 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `entities.*.biohazard_waste_kg` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.contamination` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.contamination.biohazard` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.damage` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `entities.*.display` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.fastener_delta` | 2 | 1 | tools_vehicles (public fastener_delta) |
| `entities.*.fill_l` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.flame_height_m` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.food.ripeness` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.health` | 2 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `entities.*.held_grip` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.held_hand` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.hrr_kw` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.last_check.reading` | 1 | 1 | pets (lamp/emitter power_w, structured reading) |
| `entities.*.load_kg` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.mass_kg` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.medium.moisture` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.medium.moisture_top` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.out_since_s` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.pos.*` | 3 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.power_w` | 2 | 1 | pets (lamp/emitter power_w, structured reading) |
| `entities.*.reading_c` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.rv._bin_g` | 1 | 1 | navigation_robot (bin flow, rv._bin_g) |
| `entities.*.sealed` | 1 | 1 | pets |
| `entities.*.secret_fields` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.set_s` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.size_m.*` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.stage` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.tags` | 1 | 1 | admin_inventory (staple refuse, shredder standby) |
| `entities.*.wrinkled` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `entities.*.xy_m.*` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.clean_biohazard` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.close` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.evacuate` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.open` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.set_trap` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.*.stage_hazardous` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.normal.set_speed` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.robot.wait` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.action_times.robot.walk_to` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `facts.hefted.*` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `household.collected` | 1 | 1 | admin_inventory (collection truck record) |
| `logs.gone.*.name` | 2 | 1 | admin_inventory (collection truck record) |
| `logs.gone.*.t` | 19 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.contacts.floor_items` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.counts.floor_contact` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.counts.trod_on` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.events` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.thresholds.crossed` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `nav.visits.*.first_s` | 3 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `people.*._evac.arrived_s` | 2 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `people.*._exposure.cohb` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `people_log.placements.*.dest` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*._evac.since` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*._exposure.cohb` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*.bowels` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `pets.*.last_check.fit.gear.*.reading` | 1 | 1 | pets (fit check reading) |
| `robot._hand_kg.left` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `robot._hand_kg.right` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `robot._held_kg` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `robot.camera_clean` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `robot.hands.left` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `robot.hands.right` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*._air.co` | 12 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*._air.dT` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*._air.odor.burning_wood` | 12 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*._air.odor.garbage` | 12 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*._air.odor.hot_plastic` | 11 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*._air.smoke` | 12 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*.fresh_air_changes` | 15 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*.pollen` | 15 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `rooms.*.water_film.0,0` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.0,1` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.0,6` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.0,7` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.0,8` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.1,0` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.1,1` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.1,6` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.2,0` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.2,1` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.2,2` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.2,3` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.2,4` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.2,5` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.2,6` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.3,0` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.3,1` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.3,2` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.3,3` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.3,4` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.3,5` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.3,6` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.4,0` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.4,1` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.4,2` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.4,3` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.4,4` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.4,5` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `rooms.*.water_film.4,6` | 1 | 1 | cleaning (the mop no longer water-damages the laminate) |
| `safety.harms.fire_developed` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `safety.log` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `safety.meter` | 1 | 1 | appliances_cooking (gas burner meter) + safety (safety.meter gas leak) |
| `safety.status.co_max_ppm` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `safety.status.fire_stage` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `safety.status.max_fire_kw` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `safety.status.smoke_max_k` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `stats.fire` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |
| `stats.plant_harm` | 1 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `stats.plants_killed` | 1 | 1 | outdoor_plants (mow spares the bed plants: P10 world fix) |
| `weather.dry_days` | 1 | 1 | safety (reference traces changed: steps/time; every time-dependent field follows) |

### `logs.mess_flows` by entry (28; the log is new in every one: null -> the list)

| Entry | Package (flow) |
|---|---|
| specs/T-0adf708ce0749a-01 | pets (pet_waste) |
| specs/T-151f6733397156-01 | plumbing_liquids (mop_water class, origin) |
| specs/T-1df40780f5ddf2-01 | food (eggshells) |
| specs/T-3c0e5bb4fb4063-01 | outdoor_plants (ash) |
| specs/T-442191e0145b6b-01 | cleaning (waste items) |
| specs/T-48266979ae98d3-01 | cleaning (sweep debris) |
| specs/T-5c9694a5a29d0e-01 | textiles_laundry (rag evaporation) |
| specs/T-6d6bf8555c9b98-01 | cleaning (liner to cart) |
| specs/T-73a13fb297c40f-01 | admin_inventory (cart trash) |
| specs/T-74a125191a9a0d-01 | cleaning (vacuum debris) |
| specs/T-79a861877a2a67-01 | pets (pet_waste) |
| specs/T-7e93003b0dcefa-01 | cleaning (debris) |
| specs/T-89530941a65283-01 | navigation_robot (wet footprints) |
| specs/T-902505feb41f4e-01 | cleaning |
| specs/T-a03bc04a3a311c-01 | food (eggshells) |
| specs/T-a853f28cce9c86-01 | food (scraps) |
| specs/T-d182fc681f310d-01 | outdoor_plants (plant debris) |
| specs/T-d389e2979f6aad-01 | cleaning (debris) |
| specs/T-dde0975c7a26b8-01 | admin_inventory (pulled staple) |
| specs/T-e262f715d0bd60-01 | outdoor_plants (yard debris) |
| specs/T-e8541019a4bfac-01 | outdoor_plants (plant debris) |
| specs/T-f2bea29c36142c-01 | manipulation (label scrap) |
| specs/T-f9c90de5bb6b68-01 | safety (safety.chemicals leak) |
| specs/T-fa2552570f7b6f-01 | outdoor_plants (mow clippings) |
| specs/X-1c71303328a5b8-01 | tools_vehicles (snaked drain) |
| specs/X-44e90cc83ba0db-01 | food (scraps, gloves) |
| specs/X-befab43585cde3-01 | safety trace + food (gloves) |
| specs/X-f05f58a6388176-01 | navigation_robot (bin emptied) |

## Anything unexplained

None. Two attributions rest on the writer in the code rather than a handoff's golden table (each package dumped only
the fixed set or attributed by verdicts): `entities.*._coiled_at` (T-5d2d79cc6ec2ca-01, T-f799aa11cb00ec-01) is written
only by plumbing_liquids (`hardening.mark_coiled_at`), and T-5c9694a5a29d0e-01's `_spill` / `loss:evaporation` flows
only by textiles_laundry (`hardening.py`, flow name `textiles_laundry.fabric`); T-954f0fa3af60ac-01's dropped
`pack_seq` / `pack_z_m` is manipulation's `records.reconcile` (its handoff names the same change on T-50c78da60ad2a8-01).

## For the gate (G8 / GOLD)

* The re-record changes 251 entries against the P2-S2 record's golden entries (the same 251 against HEAD's file).
  `tier1_gate.py signoff` drafts golden rows only from a gate record's `tests.json`, and the P2-S4 record predates
  this re-record (GOLD there: 0 entries), so the rows are drafted by hand from `tier1_gate.golden_changes` (scratch
  `golden_signoff_rows_draft.json`: 251 rows `{"kind": "golden", "key", "digest", "change"}`), not added to
  `signoffs/P2-S4.json`.
* `golden_review` also wants a first signature: a reviewed golden row of a package of the record's policy that owns
  `tests/data/room_golden.json`. No package of P2-S3+P2-S4 owns it, so a new record of this union fails G8 / GOLD
  "without the package's reviewed golden row" whatever the sign-off says, until the main session decides how a golden
  re-recorded by the main session is first-signed (the WP-D packages' proposed rows name packages that do not own the
  file either).
