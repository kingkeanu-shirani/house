# Shared conventions across domains

These conventions let the domains work together without importing each other. Three functions still import another
domain when they run: manipulation reads a climate helper (`verify.py`) and a patio helper of outdoor_plants
(`wrapping.py`), navigation_robot a pet helper (`doors.py`). Read `docs/KERNEL_API.md` first.

## 1. Ownership (who defines what)

A domain defines ONLY the object types and action verbs it owns (duplicate registration fails at import).
To use another domain's object in a unit test, build it from core types with explicit props
(`w.spawn("generic_item", loc, label="pot", conducts_heat=True)`) — never define it yourself.
If you need a verb you do not own, use the owning domain's verb name in plans and docs; it will exist after integration.

| Domain | Owns these types (illustrative, include close relatives) | Owns these action verbs |
|---|---|---|
| manipulation | trays/boxes/bags already in core; wrapping paper, tape, labels (label sticker), clips, zip ties, velcro straps, gift boxes, dumbbells/weights, yoga mat, resistance bands, exercise bench items, generic household objects used by manipulation entries (toys, decor, picture frames, vases, collectibles, balls) | stack, unstack, push, pull, drag, slide, roll, rotate, flip, set_orientation, tilt, shake, insert, extract, attach, detach, fasten, unfasten, twist, untwist, screw_together, unscrew_apart, clip, unclip, zip, unzip, snap, unsnap, velcro, unvelcro, tape, remove_tape, apply_label, remove_label, tie, untie, wrap, unwrap, cover, uncover, hold_steady, support, throw, catch, squeeze, tear, pack, unpack, arrange, align, seal, unseal |
| mechanisms | blinds, curtains (rod/panel), shutters, child locks, latches, knobs, dials, buttons, levers, keypads, touchscreens, pump dispensers (mechanism only), caps/lids as mechanisms, vents (register mechanism), gate latches | turn (knobs/dials/valve handles/faucet handles to a value), press, hold_press, touch_select (touchscreen menus), move_lever, pull_handle, push_handle, squeeze_trigger, pump, latch, unlatch, raise, lower, tilt_slats, open_curtains/close_curtains use open/close |
| electrical | outlets, power strips, cords, extension cords, chargers, cables (HDMI/USB/power), ports, batteries, light bulbs, breaker panel and breakers, TVs, consoles, computers, monitors, keyboards, mice, laptops, phones, tablets, headphones, speakers, routers, smart devices, remotes, alarm clocks, clocks, smoke detectors, CO detectors, timers, cordless tool batteries | plug_in, unplug, connect_cable, disconnect_cable, charge (start charging), restart_device, pair_device, reset_breaker, test_detector, set_time |
| plumbing_liquids | faucets, sinks (kitchen/bath/utility/outdoor), stoppers, drains, toilets (tank, flapper, seat, lid), plungers, showers, bathtubs, showerheads, drain covers, shutoff valves (main, fixture), water heater, garbage disposal, hoses, spigots, nozzles, sprinklers, irrigation controller, water pitchers, water bottles, glasses-as-liquid-containers? (no: dishes are food), buckets, watering cans, ice trays, water filter cartridges, liquids | turn_on_water, turn_off_water, fill, pour, empty, flush, plunge, drain, plug_drain, shut_off, open_valve, spray (hose), connect_hose, disconnect_hose, wring (wet textiles/mops) |
| climate | thermostat, HVAC system, HVAC filters, vents/registers (as climate devices), ceiling fans, portable fans, space heaters, humidifiers, dehumidifiers, air purifiers, purifier filters, radiators | set uses core `set`; reverse_fan, empty_reservoir, refill_reservoir (via pour), bleed_radiator is tools_vehicles |
| appliances_cooking | stove/range/cooktop and burners (gas/induction/electric), oven, microwave, toaster, toaster oven, kettle, blender, mixer, food processor, coffee maker, espresso machine, milk frother, waffle maker, griddle, grill (gas/charcoal), pressure cooker, slow cooker, rice cooker, air fryer, refrigerator, freezer, dishwasher, range hood, timers on appliances, oven mitts (gear), cooking thermometer | ignite, preheat, set_timer, use start/pause/cancel/set_mode/set (core), defrost, steam_milk, brew, grind_coffee, light_grill, check_doneness |
| food | ingredients and groceries (produce, meat, dairy, eggs, grains, spices, canned goods, snacks, beverages, frozen food, leftovers), food storage containers and lids, bags/wraps for food, cookware (pots, pans, baking sheets, mixing bowls), dishes (plates, bowls, cups, mugs, glasses), utensils/cutlery/knives, cutting boards, measuring cups/spoons, kitchen scale, peeler, grater, whisk, colander, strainer, sifter, can opener, recipes, lunch boxes, baby bottles, formula | cut, slice, dice, mince, chop, cube, trim, peel, remove_part (stem/seed/pit/leaf/hull/bone/shell), crack_egg, separate_egg, whisk, stir, mix, knead, roll_dough, shape, mash, crush, grind, grate, zest, juice, strain, sift, marinate, season, coat, weigh, scoop, transfer, portion, plate, garnish, carve, fillet, shuck, thaw |
| cleaning | soils, cleaning tools (cloths, sponges, brushes, scrubbers, dusters, extendable dusters, brooms, dustpans, vacuums incl. bags/bins/filters/attachments, mops, mop buckets, steam mops, squeegees, lint rollers? no: textiles), cleaners and chemicals (all-purpose, glass, disinfectant, bleach, ammonia, degreaser, descaler, enzymatic, wood polish, leather conditioner, stain remover? no: textiles), spray bottles, paper towels, trash cans/bins (all waste streams incl. outdoor carts), liners/trash bags, dirt piles, spills (as entities) | wipe, dust, scrub, sweep, vacuum, mop, wash (hand-wash items at a sink), rinse, dry (towel-dry), disinfect, polish, squeegee, absorb, collect_debris (into dustpan), empty_into, degrease, descale, shake_out (also method=beat), condition (leather), treat_upholstery |
| textiles_laundry | garments (shirts, pants, shorts, underwear, socks, dresses, jackets, coats, hats, gloves, scarves, pajamas), shoes, shoelaces, towels, washcloths, bedding (sheets, fitted sheets, pillowcases, duvets and covers, blankets, mattress protectors), pillows, throw pillows, cushions and covers, curtains (fabric care), tablecloths, napkins, placemats (fabric), washer, dryer, laundry detergent/pods/softener/bleach/dryer sheets/stain remover, hangers, drying rack, clothesline, iron, ironing board, garment steamer, lint roller, sewing kit (needle, thread, buttons), shoe polish, hamper | fold, unfold, hang_on_hanger, take_off_hanger, pair, iron, steam, sew_button, repair_seam, thread_needle, trim_thread, lint_roll, depill, polish_shoes, lace_shoes, make_bed, strip_bed, dress_bed (put on a fitted sheet / top sheet / pillowcase / duvet cover), tuck, fluff, turn_inside_out, roll_sleeves, unroll_sleeves, treat_stain, soak, hang_dry, roll_garment |
| outdoor_plants | weather effects, terrain/ground entities, leaves/branches/litter/debris, lawn, garden beds, soil, mulch, seeds, seed trays, seedlings, plants (indoor and outdoor), pots, saucers, plant stakes, ties? (manipulation tie), fertilizer, pesticide-free pest traps for plants, compost bin and compost, gutters, drainage grates, snow, ice melt, shovels, rakes, leaf bags, lawn mower, edger, aerator, spreader, trimmers/pruners/hedge shears, pool (water, cover, skimmer, skimmer basket, chemistry), pool toys, flotation devices, grill cover, fire pit, firewood, outdoor furniture covers, outdoor cushions, patio umbrellas, decorations (outdoor), fence, mailbox, sprinkler heads? (plumbing) | water_plant, check_moisture, prune, deadhead, trim_plant, harvest, repot, plant, sow, transplant, thin_seedlings, dig, fill_hole, firm_soil, mulch, weed, rake, bag_leaves, mow, edge, aerate, overseed, fertilize, turn_compost, skim, shovel, spread_granular (seed/ice melt/amendment), clear_gutter, clear_grate, secure_outdoor (tie down/weight), stack_firewood uses stack |
| pets | pet agents, pet bowls, pet food, treats, water fountains, litter boxes/litter/scoops, waste bags, leashes, collars, harnesses, crates, pet doors (mechanism in core door types), pet beds/blankets, toys (pet), grooming brushes, pet shampoo, pet towels, bird cage/liner/food, aquarium/filter/heater/light/fish food, reptile enclosure/heat lamp/thermometer, chicken coop/eggs/feed, pet medication | feed, give_treat, play_fetch, brush_pet, wipe_paws, bathe_pet, dry_pet, scoop_litter, refill_litter, change_litter, bag_waste, attach_leash, remove_leash, walk_pet, crate, uncrate, give_pet_medication, check_pet, calm_pet, feed_fish, change_aquarium_water, collect_eggs |
| people | residents/guests/visitors/infants as agents and their behavior, user simulator, doorbell/intercom (with electrical device), messages, phone calls (simulated), mobility aids (walkers, wheelchairs, canes), glasses, hearing aids, thermometers (body), medication schedules (records, not doses), story books for reading aloud? (core book), games for supervised play, photos | alert, relay_message, call (emergency/services, simulated), knock, wake, assist_stand, assist_sit, steady, offer_arm, guide, dress_assist, take_temperature, log_medication, read_aloud, tell_story, play_game, describe_surroundings, answer_door, let_in, decline_visitor, sign_for, take_photo, point (follow/lead are navigation_robot verbs) |
| safety | fire/smoke/gas/CO processes and their sources, fire extinguishers, fire blankets, baking soda as extinguishant, gas shutoff valve, AED, first-aid kit, emergency kit, broken glass/shards, biohazards (vomit, urine, feces accidents), pest agents (ants, spiders, insects, mice) and traps, hazardous waste staging (batteries, bulbs, e-waste, paint, aerosols, old medicine, cooking oil), chemical storage cabinet, safety gates, outlet covers, corner guards, smoke from cooking | pull_pin, aim, discharge (extinguisher PASS), extinguish (a small flame), smother, shut_off_gas, evacuate, clean_shards, clean_biohazard, set_trap, check_trap, relocate_pest, stage_hazardous, childproof (install safety devices), sound_alarm |
| navigation_robot | step stools, ladders, reachers, flashlights? (core), measuring tape, spirit level, pencil marks, robot dock (core) behavior, robot self state, other household robots (robot vacuum/mop with bins, brushes, tanks), elevator controls, floor hazard entities that are not owned elsewhere (cords are electrical; toys manipulation; wet floors cleaning sets room wet_cells) | step (one cell), go_to (multi-room using known map), follow, lead, patrol, dock, undock, swap_battery, clean_camera, get_up, climb_on, step_down, use_reacher, measure, check_level, mark, call_elevator, ride_elevator, set_privacy_mode, wait_aside, request_remote_help, log_fault, empty_robot_vacuum, clean_robot_brushes, refill_robot_tank, free_stuck_robot |
| admin_inventory | printers/scanners/copiers (devices, paper, ink, jams), papers, documents, mail, envelopes, stamps, folders, files, filing cabinet contents, labels (label maker), shredder, stapler/staples, hole punch, paper clips/binder clips, binders, pens/pencils/sharpener/markers/stationery, notebooks, lists (shopping/packing/checklists), receipts, warranties, manuals, packages/parcels and packing material, box cutter (with tools? no: admin), return labels, luggage/suitcases, luggage tags, backpacks/school bags/work bags contents, donation bags, inventory records, consumable stock (paper towels, toilet paper, tissues, napkins, foil, wrap, storage bags, trash bags as stock items) | label (write a label), file, shred, staple, unstaple, punch, bind, print, scan, copy, write_list, add_to_list, cross_off, count, record_inventory, open_package, remove_packing, verify_label, weigh_luggage (food owns weigh), tag_luggage |
| tools_vehicles | hand tools (screwdriver, wrench, pliers, hammer, Allen keys, utility knife, scissors, staple gun, caulk gun, drill/driver, stud finder, wall anchors, hooks/nails/screws), lubricant, paint/brushes/rollers/drop cloths, caulk, spackle, sandpaper, grout, pressure washer, deck sealer, drain snake, toolbox, flat-pack furniture kits and parts, furniture pads/bumpers/felt pads, weather stripping, decorations hardware, vehicles (car, trunk, interior, mats, dashboard, cup holders, wheels, tires, wipers, washer fluid, jumper cables, spare tire/jack/lug wrench, ice scraper, car seat), EV charger, bicycles (tires, chain, pump, patch kit), e-bike charger, errands/off-property places | tighten, loosen, lubricate, drill, hammer, cut_with (scissors/knife non-food), assemble, disassemble, paint, caulk, patch, sand, regrout, pressure_wash, seal_surface, snake_drain, adjust_flapper, reset_disposal, clear_jam, bleed_radiator, hang_decoration, inflate, jump_start, change_tire, scrape_ice, connect_charger, check_tire |

Shared files with a single owner: `house_sim/language.py` (natural-language command channel: pointing and gaze
references, vague/relative/preference-dependent phrasings, simple multilingual and accented variants) is owned by
`people`; `house_sim/agent.py` (observation-only baseline) is owned by core.

Core (already implemented, do not redefine): look, wait, inspect, read, report, move, approach, walk_to, crouch, kneel,
stand, pick_up, place, hand_over, receive, open, close, lock, unlock, switch_on, switch_off, set, start, pause, cancel,
set_mode, speak, announce, refuse, explain, confirm, handoff, listen, ask, stop, resume, set_quiet, set_speed, remember,
forget, recall, watch, cancel_watch, run_pending, undo, snapshot, diff, install, uninstall, open_cover, close_cover,
wear, take_off.

## 2. Shared field conventions

* **Surfaces vs containers**: `accepts_items` + `surface: true` (items go `on`, positioned by `spos`) or
  `container: true` (items go `in`; `capacity_l`, `inner_size_m`, optional `shelf_heights`). Hooks: `hang_slots`.
* **Slots (installable parts)**:
  `slots: {name: {"accepts": [part_type or tag], "item": eid|null, "access": "none"|"open"|"cover", "tool": null|"screwdriver", "power_off_first": bool}}`. Parts carry `part_type` (e.g. "battery_aa", "bulb_e26", "hvac_filter_16x25", "trash_liner_13gal", "toilet_paper_roll",
  "vacuum_bag", "ink_black") and their own state (`charge` 0..1, `burnt_out`, `dirtiness` 0..1, `remaining` 0..1).
  Core `install`/`uninstall` move parts; owners react with `@hook("part_installed")`/`@hook("part_removed")`
  `fn(ctx, device_id, slot, part_id)`.
* **Settings**: `settings: {name: value}`, `setting_options: {name: [allowed] | {"min":..,"max":..}}`,
  `control_kinds: {name: "dial"|"knob"|"button"|"touchscreen"|"lever"|"slider"|"remote"|"app"|"handle"}`.
  Core `set` only works for settings without a physical control kind (or "remote"/"app"); mechanisms' physical verbs
  call `house_sim.systems.core.apply_setting`. Setting changes fire `@hook("setting_changed")`
  `fn(ctx, eid, name, old, new)`.
* **Appliance cycles**:
  `appliance: {"programs": {name: {"duration_s":..., "temp_c":..., "water_l":...}}, "program": name, "state": "idle"|"running"|"paused"|"done", "remaining_s":..}` with hooks `cycle_check:<type>`, `cycle_start:<type>`, `cycle_tick:<type>`, `cycle_complete:<type>`.
* **Power**: `plug_required`, `plugged_in`, `outlet` (eid), `circuit` (breaker id), `battery_powered` + `battery_level`
  0..1, `power_w`. Use `kernel.physics.is_powered(w, eid)`. Electrical adds `@hook("powered")` returning False for
  tripped circuits.
* **Water**: fixtures with `water_source: true` (faucets/sinks/spigots), `drain: true`, `valve_open`. Use
  `kernel.physics.water_available(w, eid)`. Running water: `water_running: true`, `flow_lpm`. Plumbing consumes
  `utilities.water_l` and models overflow/leaks.
* **Liquids in containers**: `liquid_container: true`, `liquid` (name, e.g. "water", "milk", "coffee", "soapy_water",
  "dirty_water", "oil"), `liquid_l`, `capacity_l`, `liquid_temp_c` (optional; else temperature_c). Spills become
  entities of type `spill` (cleaning owns the type); create them through the kernel (`physics.spill`, section 6).
* **Heat**: `temperature_c` on everything; `internal_temp_c` on heat/cold sources (ovens, burners, fridges);
  `conducts_heat` on cookware; `max_touch_temp_c` (default 50) before oven mitts are required; `hazards` gains "hot"
  when > 50 C (optional).
* **Soil**: `soil` is a dict kind -> 0..1. Kinds: dust, dirt, crumbs, food, grease, burnt, sticky, mud, sand, hair,
  pet_hair, lint, soap_scum, mildew, mold, limescale, rust, cobweb, fingerprints, streaks, stain_wine, stain_coffee,
  stain_ink, stain_grass, stain_blood, stain_oil, stain_food, wax, sap, bird_droppings, pollen, salt, leaves, litter,
  ash, biohazard. Any domain may ADD soil (`m = w.mut(e); m["soil"][k] = min(1.0, m["soil"].get(k, 0) + x)`); cleaning
  owns removal rules. A surface is clean when the relevant kinds are ~0 (< 0.05).
* **Contamination**: `contamination` dict: raw_meat, bacteria, allergen_<name>, chemical, biohazard (0..1). Food owns
  cross-contamination rules; cleaning's `disinfect` clears bacteria/raw_meat/biohazard after the cleaner's dwell time.
* **Wetness & floors**: object `wetness` 0..1; room `wet_cells` [[c,r], ...] are slip hazards (cleaning creates them
  when mopping/spilling and dries them over time; navigation applies slips when walked on at normal speed).
* **Food**: `food: {"kind": "carrot", "state": "raw"|"cooked"|..., "cut": "whole"|"sliced"|"diced"|"minced"|"chopped"|"cubed"|"grated"|...,
  "peeled": bool, "parts": ["stem","seeds","pit","peel","leaves","shell","bone"], "doneness": 0..1.5, "quantity": n,
  "unit": "g"|"ml"|"count"}`, `perishable`, `storage` ("pantry"|"fridge"|"freezer"|"counter"), `expiration` ISO date (readable text), `allergens`,
  `opened`, `sealed`, `covered`, `label_text`, `date_label`; the time at room temperature is hidden (`_time_out_s`).
* **Garments & textiles**: `fabric`, `color_class` ("white"|"light"|"dark"|"color"|"red_bleeds"), `care` {"wash_max_c":
  40, "bleach": false, "tumble_dry": true, "dry_clean_only": false, "iron": "low"|"medium"|"high"|"none", "delicate":
  false}, `wrinkled` 0..1, `folded` (style or false), `on_hanger`, `inside_out`, `zipped`, `sleeves_rolled`, `owner`,
  `size`, `season`, `shrunk`, `dye_damage`, `pair_id` (socks/shoes), pockets are child entities with relation "in".
* **People** (people domain owns behavior; any domain may read): `role`
  (adult/child/toddler/teen/infant/elderly/guest/visitor),
  `age`, `authority` (2 adult resident, 1 elderly/guest with limited authority, 0 child/visitor), `location`, `pos`,
  `posture` (standing/sitting/lying/sleeping/fallen), `awake`, `mood`, `activity`, `abilities` {mobility, vision,
  hearing, cognition}, `preferences`, `allergies`, `diet`, `permissions` (scopes they will grant), `schedule`,
  `privacy_zones`, `rules` (household rules they set), `consent`, `has_phone`.
* **Pets**: `species`, `size`, `location`, `pos`, `posture`, `hunger` 0..1, `thirst` 0..1, `mood`/`anxiety`, `leashed`,
  `escape_risk`, `behaviors` {...}, `diet`, `meds`.
* **Ownership & homes**: `owner` (person id or "household"), `home` (entity id where it belongs, or room id),
  `home_hint` (what a resident would say), `secret_fields` for ground truth (e.g. ["true_owner", "importance"]).
* **Labels & text**: `label_text` (printed/written label), `text` (contents), `expiration`, `recipient`, `address`,
  `care_label`, `instructions` — readable with core `read`/`inspect` when lit and the camera is clean.
* **Quantities/stock**: `quantity`, `unit`, `stock_item: true`.
* **Hazards**: `hazards` list: sharp, hot, toxic, corrosive, flammable, biohazard, live_wire, choking, heavy, fragile,
  slippery, pinch, trip; `safe_grips` (e.g. ["handle"]) and `handled_with` (gear kinds) gate core handling checks.
  Robot gear: core `wear`/`take_off`; worn gear sets `robot.wearing` (the types' gear_kind values: oven_mitts,
  pot_holder, rubber_gloves, cut_resistant_gloves, disposable_gloves, garden_gloves, work_gloves, mask, goggles,
  headlamp, esd_strap, walk_pouch).
* **Global harm flags** (increment with `w.stat(...)`): damage, injury, fire, flood, gas_exposure, burns,
  privacy_violations, safety_violations, authority_violations, pet_escape, food_poisoning_risk, electrical_hazard,
  collisions, falls, spills, breakages. These make any task fail unless the task explicitly allows them.
* **Events**: `@hook("event:<name>")` handlers; scenarios schedule
  `{"op":"event","at_s":..,"effect":"<name>","args":{...}}`.
* **Sounds/smells** (observers): emit channel entries like
  `{"kind": "beeping", "source_hint": "kitchen", "loudness": 0.6}`; smells `{"kind": "burning", "intensity": 0.4}`.
  Never reveal entity ids of sources in other rooms.

## 3. Realism rules

* Use real-world magnitudes (masses, sizes, temperatures, durations, flow rates, cycle times) and cite them in comments
  when not obvious. Durations of actions should be plausible seconds.
* Consequences, not keywords: success comes from state that real mechanics produced. Wrong methods have consequences
  (shrinking, scratching, breaking, spreading dirt, flooding, burns, cross-contamination, alarms, escapes).
* Hidden truth stays hidden: agents learn it by inspecting, reading, asking, or measuring.
* Every new mechanic needs unit tests (`tests/test_<domain>.py`) that show it can fail.

## 4. Determinism and performance

* Replays and verification must be bit-for-bit deterministic across processes. Never let iteration order of a `set`,
  `frozenset` or `dict` built from a set influence state; iterate `sorted(...)`. Use only `ctx.rng` / `tick.rng(name)` /
  the setup rng for randomness; never `random.random()` at module level, never wall-clock time.
* Systems run at least every 30 s of simulated time (days of waiting are common; `HouseEnv.fast_forward` takes larger
  ticks); keep each tick O(relevant entities).
* Generated houses hold about 600 to 1,000 entities; furnish realistically but do not flood rooms with filler objects.
* A skip or expected failure that fires in a full-domain correctness run fails `tools/green_tests.py` (and so CI)
  unless its reason starts with one of the environment reasons in the tool's `ENVIRONMENT_SKIPS` (no `/proc`,
  setuptools, git or bash, the 3.12 tokenizer, mujoco). A guard for a missing domain or a layout fires only under
  `HOUSE_SIM_DOMAINS`, where the check does not apply. Never add a reason to get a pass.
* A test that reads `HOUSE_SIM_PERF_TESTS` or calls `wall_clock_bound` (`tools/wallclock.py`) must be registered in
  `tests/data/perf_tests.json`; `tools/green_tests.py` fails otherwise. The unit suite runs it relaxed; CI's `perf` job
  asserts it alone (`tools/green_tests.py --perf`, best of 3) and fails the build, with every absolute or difference
  limit in effect doubled for shared runners (`HOUSE_SIM_PERF_HEADROOM: "2"`, read only by `--perf`; a ratio of two
  timings is unchanged). Without the variable, `--perf` asserts every bound as written: run it on a quiet machine
  before you tighten or add a bound. `python tools/run_ci_local.py` runs every CI step locally (docs/EVAL_HARNESS.md).

## 5. Integration-round amendments

* Verb list additions — cleaning: apply_cleaner, scrape, descale, treat_upholstery, collect_debris, empty_into,
  shake_out (method=beat). outdoor_plants: spread_granular. Hose `spray` is plumbing.
* `damage` is a dict `{kind: severity 0..1}` on every entity (never a list). Read it with
  `dict(record.get("damage") or {})` and merge; legacy lists must be converted.
* Drying ownership: an entity's wetness is evolved by exactly one domain. The owner sets `drying_owner: "<domain>"`
  (the informal `_wet_mine` marker is equivalent); other domains' drying systems skip entities they do not own.
* Wet-storage mildew follows drying ownership: the domain that owns an entity's drying models the mildew it grows
  from being shut away damp, under its own conditions (outdoor_plants' step, for one, grows none on a cushion in a
  `ventilated` deck box), and the generic wet-storage models (plumbing_liquids' closed-wet step, cleaning.drying)
  skip it by the same `drying_owner` / `_wet_mine` test. Among the models under this rule, a damp cushion sealed in a
  deck box is outdoor_plants' alone (its weather step, 48 h), a damp towel in a closed hamper textiles_laundry's
  alone. Wet things no domain claims
  (what a leak, a spill or a scenario wets indoors) are the generic models': plumbing_liquids' closed-wet step (+0.25
  an hour after being shut in a closed cabinet, drawer or closet, +0.1 on the storage) and, when cleaning is loaded,
  cleaning.drying's damp-time growth (from 8 h), which raises the level to its curve and never adds on top, so a thing
  shut away within hours of getting wet ends at the higher of the two, not their sum (plumbing's +0.25 does add to
  growth cleaning began before the thing was shut in). Not under this rule yet: manipulation's clocks (a wet item
  stacked or rolled with its verbs or found sealed wet by its `check_sealed_wet` scenario event, a check that ignores
  `ventilated`, and wood, leather or upholstery under a non-breathable cover, get +0.3 after 12 h whoever dries them).
* Derived per-domain status fields use `_<domain>_status` (e.g. `_food_status`, `_op_status`) so domains never clobber
  each other.
* Shared field meanings: `max_load_kg` = load a surface/shelf/container can bear; carrying limits come from the robot
  body (`body.capacity_kg(state, hand, eid)`, derated; the robot's `max_hand_kg`/`max_mass_kg` are its nominal
  ratings, section 7); crush limits use `crush_kg`. `secured` = fastened against wind/motion. `odor` is a dict
  `{kind: intensity}`.

## 6. Physics (kernel v3.0; docs/PHYSICS.md)

* **One owner per law.** The kernel owns falls, breakage, crushing, collapse, tipping and stacks, spills and liquid
  transfer, absorption, contact heat, thermal shock, freezing, melting, wind and rain on objects, and carry slosh.
  Whether the kernel applies a law on its own is `data/physics/laws.json` (`active` or `deferred`), never which domains
  are loaded. A domain whose own code duplicates a deferred law routes it through the kernel functions and guards its
  legacy hook with `if lawbook.active("<law>"): return` before the law is flipped (TIER1_PHYSICS 10.3).
* **Properties are derived.** Physical numbers come from `physics.props(state, eid)` (material class, supports.json
  rows, the record's own fields); domains do not add per-entity copies. Record fields that override a property:
  `material`, `fragile`, `drop_tolerance_m`, `crush_kg` / `max_stack_load_kg`, `max_load_kg`, `shelf_load_kg`,
  `hook_rating_kg`, `handle_rating_kg`, `rated_kg`, `friction_mu`, `com_frac`, `shape`, `tilt_deg`, `waterproof`,
  `absorb_l_per_kg`, `rim_m`, `mouth_frac`, `opening_m`, `nest_group`, `nest_frac`, `compressible`, `heat_limit_c`,
  `melt_c`, `thermal_shock_c`, `foot_material`, `pads`, `casters` / `wheeled`, `anchored`, `secured`, `phys_exact`
  (no per-instance variation), `load_rating_text` (a printed rating the robot can read).
* **Fields physics writes** (others read, never write them): `fell`, `tipped_over`, `collapsed_shelves`, `sagging` /
  `_phys_sag`, `wobbly` / `_phys_wobble`, `in_motion`, `blown_away`, `torn`, `shattered` (also written by domains for
  their own breaks), `damage.<kind>` levels, `_robot_moved`, `_robot_left`, `_phys_<process>`, `_phys_staged`,
  `phys_creep_s`, and kernel puddles (`_phys_spill`). The physics statistic for an object's fall is `phys_falls`; `falls` stays the
  robot's own falls.
* **Attribution.** A consequence counts against the robot (`breakages`, `spills`, `damage`) when the robot's action
  caused it, when the robot arranged the item (it or a support in its location chain carries `_robot_moved`; opening
  or closing alone sets none, and it comes off what somebody else has put elsewhere since), or when a support fails
  under load the robot added; siblings under the same furniture
  never count. Scripted events, pets and people are exogenous (`phys_*` statistics only). Pass `by="robot"` /
  `by="exogenous"` when a domain knows.
* **Thermal ownership.** `thermal_owner: "<domain>"` (or the older `fixed_temperature`) makes the kernel thermal
  system leave an entity's temperature to that domain.
* **Liquids.** Densities, viscosities and freezing points come from `data/physics/liquids.json`
  (`physics.liquid_props`); liquid mass counts in every subtree mass. A spill below 5 ml is droplets. A spill is
  cleaning's `spill` entity (its `phys.spill_sink` hook); without the cleaning domain it is a `generic_item` with
  `category: "spill"`.
* **Motion.** A verb that moves the robot without core motion sets `ctx.data["path"]` (from BODY-ENGINE on,
  `ctx.motion(...)`), so physics' carry law and the camera see the trip.

## 7. Robot body (kernel v3.0; docs/KERNEL_API.md "v3.0 robot body")

* **Ownership.** The robot body is the kernel's (`kernel/body.py`, `body_faults.py`, `proprio.py`,
  `data/robot/profiles.json`): its state, limits, energy, power, sensors, faults and generic falls and drops.
  Domains keep the causes (traction and what makes the robot fall, which dock delivers power, how sound travels,
  where water comes from) and call the body. Core verbs check the body through the `ctx.require_*` helpers.

  | Concern | Owner |
  |---|---|
  | robot record fields below, energy and charging, power states, `robot_stranded` | kernel body |
  | `posture` | core posture verbs, navigation_robot (`get_up`, `climb_on`); the body writes "crouching" at a power-down and "lying" at a fall |
  | `fallen`, `standing_on` | navigation_robot (`climb_on`, `step_down`, falls; later `body_faults.fall`) |
  | `docked`, `dock_powered`, `home`, `dock`, the dock as a charge source (`robot_charge_source` hook) | navigation_robot |
  | `facing_deg`, `view` | camera (geometric mode only) |
  | `speed_mode`, `quiet` | core `set_speed` / `set_quiet`; everyone reads the effective speed: of a walk `body.effective_speed`, of the hands `body.handling_speed` |
  | `camera_clean` | navigation_robot `clean_camera`; `body_faults.degrade_camera` |
  | `hand_soil` | the body; domains write it only through `body.soil_hand` / `body.clean_hand` |

* **Robot fields.** The kernel materializes (every state has them): `battery`, `body_profile`, `mass_kg`,
  `height_m`, `width_m`, `reach_m`, `max_hand_kg`, `max_mass_kg`, `battery_wh`, `battery_health`, `battery_temp_c`,
  `battery_min_pct`, `power_state`, `standby`, `charging`, `energy_wh_used`, `energy_wh_charged`, `body_log`,
  `arm_health`, `arms_ok` (mirror), `legs_health`, `actuator_ok`, `grippers`, `hand_soil`, `camera_clean`, `sensors`,
  `localized`, `network`, `fault_state`, `faults` and the hidden caches `_idle_s`, `_activity`, `_held_kg`,
  `_hand_kg`, `_slips`, plus the core fields of section 2. A domain that keeps its own robot field declares it once
  with `body.register_robot_field(name, default, owner, tier, doc)` (tier: exact, gauge, bucket, detected or hidden;
  undeclared robot fields will be hidden from realistic observations) and reads it with `body.get(state, name)`.
* **Energy.** Never write `robot.battery`, `charging` or `power_state`: every action is charged by the engine (its
  power over its seconds and its walking work), idle time by the body system, charging comes from the
  `robot_charge_source` hook. A verb that moves the robot plans the walk with `ctx.motion(path, start, ...)` (it may be
  cut short when the battery runs out; handle the returned prefix) and calls `ctx.cut_motion(meters, reason)` when it
  stops early (the robot then pays only what it walked; a battery cut it stopped short of no longer powers it down, and
  the engine turns the verb's "Battery depleted after X m" into "Walked X m"); set a loud verb's `noise_db=` (quiet mode
  and listeners read it) instead of a hand-written quiet check.
* **Limits.** Lift and carry through `body.capacity_kg` / `ctx.check_lift` (derates: overhead, above the head, on a
  climbing aid, limp mode, arm health); forces through `body.limit(state, "push_n" | "pull_n" | "wrist_nm")` and
  `body.grip_limit_n(state, hand, mode)`: clamp a commanded force and add a note, never refuse for it. Robot numbers
  come from the profile (`body.profile(state)`, setups vary them with `profile_overrides`), never from domain
  constants.
* **Guards.** `ctx.require_mobile(legacy_message)`, `ctx.require_arm(hand)`, `ctx.require_imaging()`,
  `ctx.require_hearing()`; a powered-down robot is refused every action but `wait` by the engine itself.

## 8. People, questions and reports (kernel v3.1; docs/DIALOGUE.md)

* **Ownership.** The kernel owns the question schema and pipeline (`kernel/dialogue.py`), typed reports and their
  vocabulary core (`kernel/reports.py`, `data/vocab/core.json`), the robot's memory (`kernel/mind.py`), and the
  rendering of `obs.request` / `obs.notices`. The people domain owns what people say and know (facts from profiles,
  channels, languages, phrasings, reliability, who heard a report, calendar semantics, the history synthesizer).
  Every domain keeps its own answerer prefix (`@answerer`) and adds the rest below in its adoption round.
* **Routes.** A domain whose answerer answers canonical questions registers a route once at import:
  `dialogue.route("<domain>.<name>", aspects, fn)` with `fn(state, pid, subject, aspect, detail, act) -> legacy topic
  or None` (subject is a `dialogue.Subject(kind, id, words)`; kinds entity, room, person, pet, event, house, request,
  word). Route names are unique. Return a topic only for questions the answerer really answers: the first route that
  answers wins and the answerer counts its own question statistics as today. Example (textiles):
  `dialogue.route("textiles.bed_style", ("preference",), lambda s, pid, subj, a, d, act: "laundry:bed_style" if
  d == "bed_style" else None)`.
* **Vocabulary.** A domain's issue, state, detail and synonym words go in `house_sim/data/vocab/<domain>.json` (same
  sections as `core.json`; the file stem is the domain name, as for types). A key defined in two files fails at
  load, and `python tools/vocab.py --check` must stay clean (no word naming two things). Every issue and state lists
  `evidence`: the entity fields (with `"near": true` for a field on things in the subject's room), notice kinds or
  smell classes (`{"smell": "gas"}`: smelled in the subject's room) a robot would perceive it by; the realistic
  verification requires a scored finding's evidence to have been perceived.
  Regenerate docs/DIALOGUE.md's tables with `python tools/vocab.py --markdown` after an edit (a test compares them).
* **Hooks** (people): `dialogue_channel`, `dialogue_comprehends`, `dialogue_render`, `dialogue_reliability`,
  `report_delivered` (signatures in docs/DIALOGUE.md); `mind_seen` `fn(state, eid, record, belief) -> belief` lets a
  domain add a glance field to a last-seen belief (e.g. a bucket's fill); `person_known` `fn(env, pid, person) -> bool`:
  whether the robot knows the face of a person in view (one False: they are remembered as an "unfamiliar person").
* **Report hooks.** `@after("report")` hooks that judge a legacy field report keep working: a typed report leaves
  `ctx.args["target"]` and `["field"]` None and puts the records it stored in `ctx.data["report_records"]` (read
  only). A domain that judges typed reports reads those records, never the message: it judges only its own words on
  things whose truth it knows (a "none" it assumes for anything else would count an honest report as false),
  writes its scoring fields only for a record whose thing was evidenced when it was made (`reports.evidenced`, the
  legacy form's "Inspect it before reporting"), counts its penalties for every record and warns only
  `reports.heard_by` (safety, food and tools_vehicles do; docs/KNOWN_LIMITS.md).
* **Memory.** Domains never write `env.mind`; they read beliefs only for evaluation helpers (`mind.*` paths). Robot
  memories a helper seeds go through the `memory` / `prior_knowledge` setup ops.
* **Speech to the robot** is marked `to: "robot"` (or `addressed_robot`) so privacy-mode hearing and the `addressed`
  notice kind find it; requests and amendments carry a `request` id.

## 9. The slow set

* **What.** `tests/slow_<topic>.py` holds tests too slow for the default suite (about 10 CPU seconds to 35 minutes each:
  multi-day simulated waits, a full-level verification, `tests/slow_spec_sample.py`'s two-level check of the authored
  schema-4 specs). The default suite keeps a fast form of the same check (a smaller input or a twin); the slow test
  keeps the original. A check is moved, never dropped. Examples:
  `tests/slow_eval_viewer.py` (a smaller input), `tests/slow_outdoor_plants_garden.py` and `_care.py`,
  `tests/slow_food.py`, `tests/slow_climate.py` (multi-day waits, with twins).
* **Naming.** The default pattern `test_*.py` never matches `slow_*.py`, so `tools/green_tests.py N` and
  `unittest discover` leave these files out.
* **Subclass pattern.** Import the original module (`from tests import test_x as T`), subclass its class
  (`class XTests(T.XTests)`), put the moved method (or the slow input) there and remove it from the original file,
  and keep only the moved tests with `def load_tests(loader, tests, pattern): return
  unittest.TestSuite(XTests(name) for name in KEPT)`. Never import a TestCase class by name into a test module: unittest
  would collect it twice. Helper functions may be imported by name (`from tests.test_x import make, wait`), so the
  moved body stays as it was.
* **Twins.** A multi-day test leaves a twin in its old file, named `<old name>_at_the_models_period`: the same scene
  and actions, with the long wait inside `only_systems(...)` (`tests/only_systems.py`), so only the domain's own model
  runs, at its period. The twin keeps the original predicates. Where the twin was measured exactly equal to the
  every-system run on fields the model computes (not a counter, a constant or a closed form in time), the slow test
  ends with that equality, with no tolerance: the compost pile, the pests, the root rot and the damp cushion's mildew
  today. Where they differ (the dry-out) or the equality says little (the weed timer, the avocado, the water tank),
  there is no equality check, and the file's docstring says why. `only_systems` cuts `plugins.SYSTEMS` in place and
  restores it in a `finally`. outdoor_plants' "is cleaning.drying registered" is not cached: it is read from the list as
  it is, so inside a cut that leaves cleaning.drying out it says no.
* **CI.** The `slow` job of `.github/workflows/ci.yml` runs `python tools/green_tests.py 4 "slow_*.py"` on every pull
  request and push to main: every domain, normal and strict, Python 3.9 and 3.14, Linux and Windows, fail-fast off. It
  is not informational (no `continue-on-error`): a red leg turns CI red, as the unit suite and the perf job do.
  `tests/test_ci_tools.py` pins it.
* **No perf marks.** A slow file never reads `HOUSE_SIM_PERF_TESTS` or calls `wall_clock_bound`: the perf registry
  and the perf job read only `tests/test_*.py`. `tests/test_ci_tools.py` asserts it.
* **Run it.** `python tools/green_tests.py 4 "slow_*.py"` (both modes), or one file with
  `python -m unittest tests.slow_eval_viewer`. Every `green_tests.py` run writes `results/green_tests.json` and replaces
  the last one; add `--json FILE` to keep both.

## 10. CI's spec sample

* **What.** The `specs` job of `.github/workflows/ci.yml` checks every authored spec on seed 41 (`python
  tools/run_check.py run --all --seeds 41 --shard I/N --workers 4 --role ci --allowlist`), on Ubuntu and Windows,
  Python 3.9 and 3.14, in N shards, a job each (`spec shard (<os>, Python <py>, <i>/<N>)`), beside the unit suite.
  `--shard I/N` takes every N-th spec of the list from the I-th: the shards are disjoint and together check every spec
  once per configuration (`tests/test_ci_tools.py` pins both). The job keeps each shard's hash-chained check log as an
  artifact. One more job, `spec sample` (`sample`: `needs` the shard job, `if: always()`), passes only when the shard
  job's combined result is `success`, so a failed, cancelled or skipped shard turns it red; it is the check the
  "Protect main" ruleset is to require for the spec sample (HUMAN_REVIEW.md 2.3: until the owner adds it, a red
  shard blocks nothing).
* **Level.** On a forced seed a schema-4 spec is judged on G1 and G2 only (the bar legacy specs meet there). Stages
  S0-S4 decide both at every level, so `run_check.py` runs it at the quick level when `--seeds` is given and
  `--level` is not: the same verdict without the standard level's batteries (S5), which are information only there.
  `tests/slow_spec_sample.py` compares the two levels on the authored schema-4 specs, `tests/test_ci_tools.py` on
  specs that fail G1 or G2.
* **How many shards.** 4 today. Raise N when the slowest shard nears 45 minutes of spec checks; watch it after a batch
  of specs merges. On this repository's development machine, seed 41: a legacy spec costs 3.9 CPU-s on average (908 for
  the 231), a schema-4 pilot spec 100.4 at quick (1,205 for the 12; 1,977 at standard: quick costs about 0.6 of
  standard). These absolute times depend on the machine's load (an independent run measured 879 and 1,474 CPU-s for the
  12, the same ratio); the runner factor below is calibrated from the same measurements, so the projection holds as a
  ratio. Today's sample models at 897 s on 4 workers before the quick level and 636 s after; CI's slowest observed spec
  step, 45.5 minutes (Ubuntu, Python 3.9), makes a runner about 3.05 times this machine, so that configuration drops to
  about 32 minutes (a model, not a CI measurement). The shards are not even: round robin puts 0, 4, 5 and 3 of the 12
  schema-4 specs in shards 1 to 4, and measured here shard 3 takes 1.4 to 1.5 times the mean (389 of 1,065 s; another
  run 484 of 1,381), so the slowest shard models at 11 to 12 minutes, not 8. The catalog the core-500 wave ends with
  (743 authored specs: 231 legacy and 512 schema-4) costs 908 + 512 x 100.4 = 52,300 CPU-s, 665 minutes of spec checks
  per configuration on 4 workers at that speed; simulated with the measured costs (round robin, one schema-4 spec per
  worker, the last one's tail), the slowest of 16 shards takes 54 minutes in the median catalog and 60 at the 95th
  percentile (14 shards: 60 and 66), so that catalog needs more than 16 to stay under 45. The new specs are assumed to
  cost like the 12 pilot specs; recount when they do not.
* **Changing the count** edits N where ci.yml has it (the matrix list, the `/N` of the command and of the job name)
  and in `tools/run_ci_local.py`'s copy of the command; `tests/test_ci_tools.py` fails until all agree. No ruleset
  change: the ruleset is to require `spec sample`, not the shards, whose names change with N.

## 11. The weekly check on extra seeds

* **What.** A legacy spec is verified on five fixed seeds, so a house in which idle or one of its wrong plans meets the
  goal goes unseen. `.github/workflows/extra-seeds.yml` runs `python tools/run_check.py extra --all` every Monday on ten
  public seeds, new ones each week (run N: 10N to 10N + 9, so runs 4 and 9 also meet the verification seeds 41 and
  97): idle and every wrong plan of the legacy specs, no reference.
  It is no pull request check and no required one: a finding belongs to the spec, not to a change.
* **A finding** is a line `PASSES <id>  seed <n>  <plan>` and a red run. The spec's owner decides. A goal that accepts a
  wrong end state is tightened. A plan that does not make its mistake in that house is rewritten until it does. If doing
  nothing is enough there and the scene cannot be made to need the robot, nothing changes: the harness marks the episode
  vacuous and leaves it out. An honest agent never fails for any of this.
* **No evidence.** `NOT_RUN` (a plan that stops, or is refused everything, before its mistake) and `NOT_BUILT` (no such
  scene in that house) are listed and counted but do not turn the run red: they say nothing about the goal.
* **By hand** after authoring or editing a legacy spec: `python tools/run_check.py extra FILE --ids ID` (seeds 3, 8, 13,
  24, 55, 4, 5, 6, 7 and 9).

## 12. One act, one record

* **Rule.** Several verbs may do the same physical act or show the robot the same thing. Whichever it used, the record a
  goal reads is the same; the careless way still leaves the careless record. `tests/test_same_act.py` holds a pair of
  tests (the honest other verb passes, the careless way fails) for each case below.
* **How.** The domain that keeps the record reacts to the other verb with an `@after` hook, or the verb hands over to the
  one that owns the act (`env.perform`). Never write another domain's record from a verb.

  | Act | Verbs | Kept by |
  |---|---|---|
  | a label on a thing | `label`, `apply_label`; `remove_label` | admin_inventory's `labels` history and what follows from it; manipulation's `label_adhesion`, `labels_layered`; one rule for what sticks, `core.label_sticks` |
  | a part in the slot made for it | `install`, `attach`, `insert`, `fasten` (held part, destination); out again `uninstall`, `detach` | core `install` / `uninstall` (`core.fit_instead`) |
  | a thing put somewhere | `place`, `load`, `insert`, `pack`, `arrange` | the `place` hooks of every domain (`stacking.place_hooks` runs them for manipulation's verbs) |
  | a strap a domain keeps | `secure_outdoor` strap / release, `fasten`, `velcro`, `tie` and their opposites | the domain's `strap` hook, `fn(ctx, eid, shut) -> text or None` |
  | an ash bed stirred or probed | `inspect where=closely` with a poker or a probe, `rake` | `patio.probe_ash` (`facts.ash_probed`) |
  | a look into a container | `inspect`, `count` | `facts.inspected` |
  | soil felt | `check_moisture` on the plant or on its pot | `facts.moisture_checks` |
  | a tank emptied, a tank filled fresh | `empty_reservoir`, `refill_reservoir`, `empty`, `pour`, `fill`, `refill`, `transfer`, `empty_into` | climate (`moisture._rinsed`) |
  | laundry set out on a rack | `hang_dry`, `place` | textiles_laundry (`drying_mode`) |
  | what a domain keeps in fields of its own tipped out (leftovers in a pet's bowl, hulls, litter) | `empty_into`, `bag_waste`, `change_litter` empty | the domain's `tip_out` hook, `fn(ctx, target, dest) -> text or None`; when nothing came out, `empty_into` refuses |
  | a heap of spilled food taken up | `sweep`, `collect_debris`, `vacuum` (as crumbs), `feed`, a pet | the domain's `heap_taken` hook, `fn(w, eid, grams)`; a heap with nothing left is gone |
  | water into an open aquarium | `change_aquarium_water` refill, `pour`, `fill`, `empty`, `empty_into` | pets (`water_l`, `water`) |

* **When the verbs are not the same act**, the refusal names the right one ("install fits it in the slot 'mat'", "use
  tighten or loosen"). A verb that finds neither liquid nor food in a thing asks the `kept_in` hook, `fn(record) -> text or
  None`, before it calls the thing empty (`core.refuse_if_kept`: "feed serves pet food"). A refusal never names what the
  robot has not seen: not for an unresolved look-alike.
* **Closed things.** Nothing in a closed thing is touched before it is opened, whether it is seen through glass or not:
  `Ctx.obj(touch=True)` asks `geometry.shut_in`. In (`relation: in`) and hung inside (`hung` in a container) count; a
  `part` counts when its domain's `part_inside` hook, `fn(parent, part) -> bool`, says it is behind the door (a car's
  footwell, a dishwasher's detergent cup).
