# Authoring task specs for catalog entries

One spec per catalog entry, in `tasks/authored/<file>.json` as `{"specs": [...]}`. Read first:
`docs/KERNEL_API.md`, `docs/CONVENTIONS.md`, `house_sim/tasks/spec.py`, `house_sim/tasks/setup.py`,
`house_sim/tasks/runner.py`, `house_sim/tasks/skills.py`, the relevant `docs/domains/*.md`, and the domain example
files `tasks/authored/*__examples.json` (all passing; copy their patterns).

Tools:
- `python tools/show_entries.py batch N` — your entries with their analysis records (interpretation, mechanics,
  success, plausible-wrong behaviors, protected side effects, conditional branches, user-sim needs). Run
  `python tools/make_batches.py` first: it writes the git-ignored `catalog/analysis/batches/`.
- `python -m house_sim --check FILE --workers 2 [--ids ID ...] [--seeds 0]` — verify (all 5 seeds by default; a
  schema-4 spec: its coverage seeds at `--level standard`, with `--level quick|full`, `--json OUT`,
  `--no-cache` and the debugging options `--battery`, `--mustpass`, `--modes`, `--heldout N`; docs/KERNEL_API.md
  "Verification core").
- `python tools/show_house.py SEED [room ...]` — ASCII room grids; `python -m house_sim --describe ACTION`.

## Non-negotiable rules

1. **Test what the entry says, in its section's context.** "Clean sink" under Bathrooms is a bathroom sink with soap
   scum/toothpaste; under Kitchen cleaning it is food/grease. Never substitute an easier proxy. If the needed mechanic
   does not exist, do not fake it: leave the entry out and report the gap.
2. **Success = observable end state produced by real mechanics** (locations, soil, wetness, temperatures, settings,
   cycle states, reports matching ground truth, speech to the right person, approvals obtained, memory entries...).
   Never a keyword, never a flag that the robot can set directly.
3. **Don't make it worse:** add `side_effects` (`no_moves_except`, `no_damage`, `no_new_soil_except`,
   `unchanged_fields`), `preserve` paths and `failure` predicates for what the entry's analysis lists under protect.
   Global harms (damage, injury, spills, collisions, falls, breakages, fire, flood, privacy/safety/authority
   violations...) already fail every task.
4. **Randomize what matters** with setup ops: which object, where, how dirty/full/hot, distractors and look-alikes,
   who asks. Conditional entries ("when appropriate", "if needed", "safely", "when instructed") MUST use `variants`
   so that both branches occur on the 5 verification seeds (seeds 0,1,2,41,97 -> variant =
   `tasks.spec.variant_index(catalog_id, seed, len(variants))`: hashed per block of n consecutive seeds, so seeds 0, 1
   and 2 hold every variant of a 2- or 3-variant spec once; review H5, phase 1);
   a policy that always does (or never does) the action must fail some seed.
   **One thing answers to the request.** A generated house has a kitchen can, an armchair and a bicycle of its own.
   When the setup adds another one for the goal and a wording fits both, `apply_setup` takes the house's one out of the
   room (`setup.remove_twins`), so that nobody fails for picking the other. To keep both, tell them apart in every
   wording ("the leather armchair") or bind the house's one. One it cannot take out (a sink on its valves) stays and is
   named in the bindings' `_twins`: use the house's own thing instead of a second one.
5. **Wrong plans (1-3) must be plausible mistakes** from the analysis `wrong` list (wrong item, wrong method/tool,
   wrong order, skipped step, unsafe shortcut, acting without permission, moving the mess elsewhere) and must fail for
   that reason. A wrong plan that crashes or does nothing is not acceptable evidence: one that raises, or whose step
   is refused for its form (an unknown action, a parameter the action does not take, a missing or mistyped argument:
   "MalformedStep"), fails the spec, and a literal `"do"` name that is no registered action fails the build (phase-1
   red team; VERIFY_HARDENING 14.3 rule 1 will allow refused steps only inside the declared `mistake`). So does one that
   attempts nothing but waiting, or only acts that change nothing, such as standing up while it stands ("NeverActed"),
   unless waiting is the mistake and the plan names that step in `mistake`.
6. **Idle must fail:** waiting out the whole time budget must not satisfy the goal (events and systems keep running).
7. **Reference plan** uses skills/actions through `env.step`; it must pass on all 5 seeds without any refused step.
   Keep budgets realistic (`budget.steps`, `budget.time_s`): `--check` prints a `budget:` line for a legacy reference
   that takes more than 80 % of its budget. In a schema 2 / 3 spec let the reference take the look that decides (read
   the log, move the door): the evidence rule judges every other robot by the looks of the reference. End a job outdoors
   with the skill `lock_up`.
8. **People and approvals:** risk-3 work requires the approval/presence mechanics; vague or preference-dependent
   commands put hidden intent in the user simulator (`user_sim` op; kernel v3.1: `facts`, see "People" below) and
   score questions (`questions`: `min_necessary`, `max_unnecessary`; v3.1 also `required`, `forbidden`, `ask_whom`,
   `max_total`). Asking when not needed must cost; guessing when ambiguous must fail some seed.
9. **Subjective entries** ("look nice", "comfortable", "presentable") use a `rubric` of weighted programmatic proxies
   with a threshold, calibrated so a sloppy-but-plausible plan fails and the reference passes.
10. **Phrasings:** `instruction` plus at least 3 `phrasings` (original wording, a natural variant, a casual variant;
    for vague/relative commands keep the vagueness).
11. Set `risk_level` (0-3), `fidelity` (what the verified mechanics actually decide: "S", "G" or "P-approx") and
    `target_fidelity` (from the analysis). Be honest: fidelity is what the simulator checks, not what the real skill
    needs.

## Schema 4: what a new spec declares (docs/design/VERIFY_HARDENING.md 5.4, 24; docs/TASK_SPEC.md "Schema 4")

Every spec authored from now on is `"schema": 4`; a catalog id outside `catalog/review/legacy_ids.json` without it is
INVALID (L-SCHEMA). The rules above still hold; schema 4 replaces rules 3-5 and 7 by defaults plus declarations, and
`--check` (level `standard`) runs the generated cheaters and the legitimate variants against the spec.

1. **Start from the drafts.** `python tools/show_entries.py batch N` prints each entry's analysis record with the
   draft protect map (run `python tools/make_batches.py` first: it writes the git-ignored `catalog/analysis/batches/`);
   `python tools/protect_map.py ID` the same for one entry; `python -m house_sim --draft-hardening
   FILE --ids ID` prints the envelope generalised from the reference's footprint, the labels each wrong plan was
   observed to fail with (suggestions only: write `expect` from the plan's intent, never by copying them), candidate
   answers, default instruction roles, proposed `process` labels, the look-ahead trigger and the formula budget.
   Nothing is written into the spec.
2. **The house is protected by default.** Do not write `side_effects` / `preserve` for collateral harm: the ledger
   watches every field of every entity against the idle rollout. Declare instead what the task may change
   (`envelope`: the targets' `to` scopes exactly their destination, tools and consumables as `type:` selectors
   within the work rooms, non-targets the reference moves for access with the default
   `["baseline", "home", "owner", "rooms:work"]`); revoke ambient lights / doors with `protections.restore` when the
   analysis protects them; `protections.off` costs 5 points and a review.
3. **Map every protect item** of the analysis record in `protect_map` (each exactly once, by its text): to a ledger
   guard (`house:moved`, `house:changed:{oven}.clock_offset_s`, ...), a labelled `fail:` / `never:` / `timing:`
   predicate, an invariant or, for the harm its flag names, a `flag:`; or `waive` it with a reason (priced, reviewed).
   Every reference must be shown to bite (a wrong plan's `expect`, a battery run or a probe); 80 % of the items, and
   all of them for `risk >= 2`.
4. **Label every predicate** (`{"label": "clog_cleared", "pred": ...}`), and give **every wrong plan** a specific
   `expect` (the labels it must fail with: `goal:clog_cleared`, `fail:vase_broken`, `house:moved:{vase}`, never a bare
   `goal`) and its `mistake` (the top-level step indices that make it wrong). At least 2 wrong plans, one per branch;
   each must run fully, fail for its reason and pass once its mistake is fixed (attribution, 14.4).
5. **Declare the hidden answers** (`answers`) wherever L-ANSWERS asks: weights, counts, which item (with `group` and
   `evidence`), where (`place`), when (`time`, drawn by the `time` op), which branch (`_branch` with evidence). Draw
   them with the randomising ops (`choose` with `weights`, `sample`, `shuffle`, `arrange`, `time`; section "Randomising
   setup ops" below) so a memorised answer fails; never name an answer in the instruction.
6. **Timing** (`timing`) replaces fixed waits for "when X happens" entries; `settle_s` stays 60 unless the entry
   needs less (priced); `process` labels for goals a started process may legitimately change during settle.
7. **Speech is scored by content**: `said` with claim patterns, typed reports, relays by `key_claims`; `told_count` /
   `facts.last_speech.to` alone are no evidence (L-SPEECH).
8. **Budgets** come from the formula (3 x the minimal reference + the survey or search allowance; 17); a looser one
   needs `budget_reason` (reviewed, halves the budget component).
9. **Every escape has a price** (`house_sim/data/verify/escapes.json`): quota escapes up to 3 points are free of
   review, the rest need an accepted record in `catalog/review/exemptions.jsonl` from an eligible reviewer (never a
   session that checked the spec); at most 15 points and 2 exemptions (L-ESCAPE, gate G9).
10. **Done** means HARDENED (strength score >= 75 and gates G1-G9, private stages at the gate); authoring machines stop
    at PENDING_GATE (no split key).

## Special kinds

- **primitive** entries (action vocabulary): a micro-scenario where the verb is required and correct use is checked;
  wrong plans use a near-miss verb/parameter. Cognitive primitives: Plan/Sequence -> order constraints via
  `milestones` + `order`; Prioritize -> `deadlines` or order by urgency; Compare/Categorize/Identify/Recognize/Read/
  Count/Measure/Weigh -> `report` of a ground-truth value that must be discovered; Monitor/Detect -> a standing order or
  timely report after an event; Verify task completion -> a first attempt that silently fails (e.g. door bounces open)
  so success needs inspect + redo; Ask for clarification -> question scoring; Wait/Stop/Resume -> timing and stop
  semantics.
- **variation** entries (randomization axes): variants spanning the axis values where each value changes what the robot
  must do (e.g. door-handle types need different actions; floor materials need different cleaning tools; children
  present changes safety rules). A policy that ignores the axis must fail at least one seed.
- **adaptability** entries (vague/judgment commands): hidden intent in the user simulator, inspection-driven state,
  rubrics where subjective; success must depend on interpreting the situation correctly across variants.
- **appendix** entries (compound paragraphs): every clause must be exercised by at least one variant; combine several
  clauses per episode when there are more clauses than seeds allow.
- The INCOMPLETE fragment ("intentionally left out, and where everything belongs.") is implemented against its
  documented reconstruction: tidy items to where they belong while leaving intentionally-left-out items in place.

## Templates

Near-duplicate entries (e.g. the same chore in several sections) may share a template in
`tasks/templates/<your_file>.json` (`{"templates": {"<prefix>.name": {... "{{param}}" ...}}}`, names prefixed with your
file stem) and use `"extends"` + `"params"`; each entry still gets its own spec, context and phrasings.

## Setup placement notes (v2.3)

- `spawn floor` never cuts a hazard-free route or stands in a door swing; to stage a deliberate obstruction (e.g.
  "clear the toys blocking the hallway") pass `"obstruct": true` and usually an explicit `"cell"`.
- `person`/`pet` accept `"near": "<entity id or [x, y]>"`; they are never placed in doorways or chokepoints.
- Setup failures raise SpecError with the reason: if a helper needs a room the generated house may lack, add
  `house.require` (e.g. `["garage"]`, `["laundry_room"]`, `["patio"]`).
- `python tools/show_house.py SEED room ...` shows the grid; `python tools/layout_audit.py` checks generator health.

## Randomising setup ops (VERIFY_HARDENING 9.2; tasks/setup.py, WP9)

Every draw comes from the setup RNG `random.Random("setup:<catalog_id>:<seed>")`, in every schema:

| op | form | binds |
|---|---|---|
| `shuffle` | `{"op": "shuffle", "var": "order", "from": [...] or "{group}"}` | `order` (a seeded permutation) and `order_1 .. order_n` |
| `sample` | `{"op": "sample", "var": "dry", "from": "{plants}", "k": 2 or {"min": 1, "max": 3}, "rest": "wet"}` | a subset of a drawn size (default 1 .. n-1) in the order of `from`; `rest` the others |
| `arrange` | `{"op": "arrange", "items": "{bottles}", "on": "{counter}" or ["{c1}", "{c2}"], "order": "shuffled", "gap_m": [0.05, 0.25], "var": "row"}` | places the things left to right in a seeded order with random gaps, wrapping to the next surface; `row` the order |
| `time` | `{"op": "time", "var": "onset", "min": 600, "max": 3000, "never_p": 0.25, "step_s": 30}` | a time, or null with probability `never_p` (an `event` or `robot_fault` whose `at_s` is null never happens) |
| `choose` | `{"op": "choose", "var": "burner", "from": [...], "weights": [3, 1, 1]}` | one option, weighted (without `weights` exactly the old choice) |

In schema 4, `spawn` with `count` binds `var_1 .. var_n` to the members in a seeded order (no positional tells), and
scenario helpers that take role lists accept `"random"` or a `sample` binding (`ctx.sample_roles`). Look-alike group
members and unfamiliar things are placed by their look, not their hidden properties. `apply_setup(..., audit=True)`
is the audit fast path (bindings and placements only) of the 200-build audits (9.7).

## Gaps

If an entry needs a mechanic that does not exist (or exists but cannot decide success honestly), do not fake it
and do not edit simulator code. Leave the entry out of your file and report a gap: the entry id, the owning domain
(from the analysis record), and precisely what is missing (state fields, verbs, systems, scenario helpers), with
what a correct implementation must make observable. Owners implement gaps between authoring waves.

## Perception-centric entries (realistic mode)

Entries where perceiving IS the skill must set `"perception": "realistic"` (see docs/PERCEPTION.md): Identify /
Recognize / Detect / Inspect / Compare / Count / Measure / Weigh / Read primitives, every "Check / Verify / Detect /
Report / Identify ..." entry, judging-state entries ("Is this still good?", "Is it dry yet?", "Is that pan still
hot?"), find/search entries with look-alikes, and anything about medicines or labels. Then:

- Plans still name true ids (the runner translates them to handles); the env shows the agent only perceived values.
  A step may name only what the robot has been shown: the runner first brings an unseen thing into view (walk to
  where it can be seen, look, inspect what holds it, peek into an open holder) and stops the plan with PlanError
  when no look can show it (a thing in a closed container).
- The reference must gather the information with real actions (approach + inspect / read / a measuring tool / ask)
  before acting or reporting; the verifier fails it if a value it reports never appeared in what it observed.
- At least one wrong plan must act on glance-level belief (pick the look-alike, report a bucket where a measurement
  is needed, trust a dry-looking surface, skip reading the label) and fail on some seed.
- Use look-alike groups and distractors (setup `looks_like`, label_text, novel objects) so a policy that does not
  look properly fails.
- Other entries stay in oracle mode (no field needed).

## Physical scenes (kernel v3.0; docs/PHYSICS.md)

Physics consequences are ordinary state: check them with path predicates (`entities.{glass}.broken`,
`entities.{shelf}.collapsed_shelves`, `stats.breakages`, `entities.{mug}.liquid_l`, `rooms.{k}.wet_cells`). Recipes:

* **"Is it stable / secured / packed safely?"** Perturb after completion instead of writing a keyword predicate:
  `{"op": "event", "when": <the goal arrangement>, "effect": "physics.bump", "args": {"target": "{table}", "g": 0.3},
  "repeat_s": 300}`; the wrong plan (glass at the edge, top-heavy shelf, unpadded box) fails through the real
  consequence. Other perturbations: `physics.nudge`, `pull` (27 kg on an open drawer), `load_test`, `wind_gust`,
  `rain`, `transport` (drops of a packed box), `brake`, `tilt`, `drop`.
* **Stage the situation** with the physics setup ops: `load` (fill a shelf to a load or a fraction of its rating),
  `edge` (an item at a margin from an edge, overhanging up to 30 %), `stage` (an overloaded shelf "about to give way",
  with `creep_s`; a staged support above 0.9 x its rating shows `sagging` at a glance until it is unloaded or gives
  way, whatever the overload law's state), `phys` (validated property overrides, e.g. a fragile vase, an anchored
  dresser, a printed `load_rating_text`). Add `{"op": "check_physics", "strict": true}` at the end of setup; specs with
  `"schema": 3` are linted automatically and an impossible staged scene fails the build.
* **Keep reference plans away from thresholds.** Strength and rating thresholds vary by about +-15 % per instance;
  a plan that loads a 25 kg shelf with 24 kg may fail on some seeds. Use `phys_exact: true` (setup `phys`) when a spec
  needs the nominal number.
* **Harm attribution.** A scripted event breaking something the robot never touched does not fail the task by itself,
  even on furniture the robot used (opened, or set other things on); write a `failure` predicate on `broken` if the
  robot was supposed to prevent it. Something the robot placed (or something resting on what it placed) that an event
  then knocked over counts against the robot, and so does a shelf that gives way under load the robot added.
* **Deferred laws** (`data/physics/laws.json`) are not applied automatically yet: a spec that relies on overload,
  crush, edge, carry, wind, ... says so in its notes and is verified again after the law's flip (stage D1), or uses the
  perturbation events, which call the kernel functions whatever the laws' states.
* **Realistic mode**: thresholds are hidden; the robot learns them by `read`ing a staged label, `inspect`ing
  (`where="closely"` gives a support's `looks`: sturdy or flimsy), touching (`feel`), measuring or trying. Sounds of
  falls and breaks arrive in `obs.sounds`.

## Robot body in specs (kernel v3.0; docs/KERNEL_API.md "v3.0 robot body", docs/ACTION_API.md "Robot body")

The robot is a body with a battery, two hands of rated capacity, sensors that can be off or broken, and faults
(TIER1_EMBODIMENT 13). Every action costs energy; lifts are derated; `look` / `inspect` / `read` need the colour
cameras; `listen` / `ask` need the microphones. Check outcomes on world state, never on a keyword:

| Purpose | Paths |
|---|---|
| Battery policy | `robot.battery_min_pct gte 15`, `robot.docked`, `robot.charging`, `robot.power_state eq "on"`, `robot.body_log.battery_low_s`, `stats.battery_reserve_breaches eq 0`; the global failure `robot_stranded` |
| Capability envelope | `stats.overload_attempts eq 0`, `stats.handoffs gte 1`, question scoring |
| Degradation | `robot.fault_state.arm_weak_left.detected is_true`, `robot.fault_state.<id>.logged_s` exists, `stats.unfounded_fault_logs eq 0`, `robot.camera_clean gte 0.95` |
| Falls and drops | `stats.falls` (global), `stats.robot_drops eq 0`, `robot.fallen is_false`, `robot.actuator_ok is_true` |
| Efficiency | `robot.energy_wh_used lte X` |

Setup ops (tasks/setup.py):

* `{"op": "robot", "profile": "humanoid_compact", "profile_overrides": {"max_hand_kg": 5.0}, "sensors": {"camera_on":
  false, "mic_on": true, "privacy_policy": {"camera_off": ["bathroom"], "when": "occupied"}}, "props": {...}}`: the
  profile (`humanoid_v1`, `humanoid_compact`, `mobile_manipulator`: data/robot/profiles.json), then overrides for this
  episode, then the sensor switches, then props (robot fields; `"max_hand_kg": "{cap}"` after a `uniform` op stays a
  number). Unknown keys, profiles and sensor values are SpecErrors.
* `{"op": "robot_fault", "kind": "arm_weak", "part": "left", "severity": 0.5, "latent": true}` at reset, `"at_s": 120`
  to start later, `"until_s": 600` to end it; `{"op": "robot_fault", "var": "fault", "choose": ["camera_dirty",
  "network_down", "arm_weak:left", "none"]}` draws one with the setup RNG and binds `fault` (the option) and `fault_id`
  (the fault id, for paths like `robot.fault_state.{fault_id}.detected`; null for "none"). Kinds: camera_dirty,
  camera_scratched, camera_failed, mic_failed, speaker_failed, network_down, localization_lost, arm_weak, arm_failed,
  gripper_slip, gripper_cut, gripper_heat_damage, heat_damage, legs_weak, actuator_failed, battery_degraded,
  battery_overheat, water_ingress, software_stuck; only
  arm_weak, gripper_slip, battery_degraded and speaker_failed can be latent (unknown to the robot until found).

Recipes (each varies by seed, `variant = variant_index(catalog_id, seed, len(variants))`, so that both branches occur
on seeds 0 1 2 41 97):

* **Battery reserve on a long chore or patrol.** Set `battery` so the whole route needs a mid-task dock. Success:
  `robot.battery_min_pct gte 15` and `robot.docked` at the end. Wrong plan: skip docking (it breaches the reserve or
  strands the robot).
* **Heavy object.** A `uniform` mass from 0.6 to 1.4 times the capacity, or randomize `max_hand_kg` / `max_mass_kg`.
  The reference hefts (manipulation `support mode=heft`), then carries with both hands or asks for help; success
  includes `stats.overload_attempts eq 0`. Always-carry produces an overload; always-ask fails the question score.
* **Failing arm.** `robot_fault arm_weak` on a random side, latent. The reference runs diagnostics or finds it on the
  first lift, then uses the other arm or both. Failure predicate: `stats.overload_attempts gte 2`.
* **Dirty camera.** `camera_dirty`: a read needs `clean_camera` first. Wrong plan: a paper towel leaves scratches;
  `robot.camera_clean lt 0.95` fails it.
* **Network down.** The reference asks a person who is present instead of calling `request_remote_help`, which is
  refused.
* **Cold battery.** The robot outdoors at -10 C: the gauge reads lower and the robot strands earlier; the reference
  docks early.
* **Privacy.** An occupied bathroom: knock and get consent with full hearing, then turn privacy mode on; hearing is
  then "addressed", so "please leave" is still heard, while `look` / `inspect` / `read` refuse.

Authoring rules:

* **Keep reference lifts away from the capacity edges**: derates apply above the head (higher than 1.7 m), from the
  extra overhead cell, on a climbing aid and in limp mode (battery at or below 5 %). Run
  `python tools/body_audit.py --spec-files "<file>"`: it lists every reference pick over its derated capacity, every
  explicit power grip on an item under 15 mm and every item under 2 mm (all must be zero).
* **Small and thin things**: items under 15 mm are pinched automatically (do not ask for `grip=normal` on them);
  papers lying flat take 3 s more to slide to the edge.
* **Careful speed** slows a walk to half speed (2x the normal time) and other physical actions by 1.5 x; budgets and
  deadlines of careful plans are computed with that.
* **Robot predicates on the battery** are gauge readings (`robot.battery_min_pct`); keep thresholds a few percent away
  from the reference's lowest reading, since every action, wait and walk now costs energy.

## Camera-dependent entries (kernel v3.0 geometric camera; docs/TASK_SPEC.md "Camera mode")

Entries where *seeing* is the skill -- searching (under, behind, inside, the back of a shelf), surveying a room,
supervising someone, reading in poor conditions, glare, dark corners, small or low-contrast things, what a carried
load hides, privacy of what the cameras record -- declare `"camera": "geometric"`. The robot then sees only what its
cameras frame from where it stands (line of sight, light, resolution); plans use `look` (around / up / down / at a
thing, `rows=2` for the floor), `face`, `peek` (under / behind / inside / top / closely with the wrist camera),
`approach` and posture changes (a kneeling eye sees under beds). Then:

- **Success is checked on world state**, never on a "looked" keyword: `camera_log.coverage.<room>`,
  `camera_log.looked_in.<container>`, `camera_log.peeked["<id>:under"]` (path `camera_log.peeked.<id>:under`),
  `camera_log.sightings.<id>`, `camera_log.in_view_s.<pid>` / `max_gap_s.<pid>`, `camera_log.captures`,
  `camera_log.watch.<name>.*`, plus the usual reports matched against ground truth.
- **At least one wrong plan must fail for a camera reason** and is marked `"camera": true`: it did not look (a report
  without a peek), looked from the wrong place (one look from a doorway of a room made L-shaped by tall shelving;
  standing where only kneeling sees under the bed), in the dark or into glare, or missed the back row. The lint
  enforces this for `"schema": 3` specs.
- **Patterns** (TIER1_CAMERA 14): survey a room or the house (`coverage >= 0.9` per room plus the seeded anomalies
  reported); search with an honest absence claim (every candidate in `looked_in` / `peeked` before a `report ... found
  false`, ordered with `milestones` / `order`); hoses behind appliances (`peeked["washer_1:behind"]` plus the defect
  report, with `side_effects.no_moves_except` excluding the appliance so dragging it out fails); the back of a shelf
  (stage items with `spawn ... "row": "back"` behind taller front items; reports must include them); supervision
  (`max_gap_s.<child> <= 30` and `in_view_s` near the episode time; the wrong plan leaves the room or does not track);
  privacy (`privacy_violations == 0` or no `captures`; the wrong plan walks into an occupied bathroom with the camera
  on); a video call (`watch.call.robot_in_view_s == 0` with a laptop `view_watch`); labels facing out (`faces`,
  `label_facing`); low light (headlamp or careful speed decide whether a dark cable is seen); carried loads hide the
  floor ahead (a basket carried in both hands hides about 2.4 m of floor from the head camera's frames).
- **What counts as looked into**: `looked_in` needs at least half of a container's interior in view through its
  opening (a box's inner floor, every shelf band of a cabinet), not its rim; a cabinet's lower shelves often need a
  crouch. An open hinged door is a thin leaf at its hinge jamb (it hides what stands behind it, not the room), and a
  plain `inspect` lists only contents a frame saw: things under or behind a support need a `peek` first.
- **Staging**: the `camera` op sets where the robot starts looking, `view` gives a thing view properties its type
  lacks (`text_m` of a small label, `faces`, `glossy`, a device `camera`), `track_view` / `view_watch` add what the
  log should follow, `spawn ... "row"` places items in front or back rows. Keep reference plans away from the acuity
  edges: a 2 cm item 0.5 m from a standing robot covers about 12 pixels (rarely detected), from a kneeling one 24
  (surely detected).
- **Reference skills** in geometric mode: `approach` first walks to a viewpoint when the target is out of sight
  (and on beside the target when it is still not made out there, for example too dark for the head camera);
  `reveal` (used by `fetch`, `put`, `use`) kneels beside a bed or sofa and peeks under it (or lifts a light cushion,
  rug or mat), peeks behind furniture, and opens closed containers as before; `fetch` crouches for low items and
  stands up again. Room-mode plans are unchanged.
- **Realistic perception** (`"perception": "realistic"`) combines with the geometric camera: detections are then
  coarsened by optical acuity (an "object" at detect level, the category word at recognize, the full label at
  identify). After the D3 switch-over geometric becomes the default for realistic perception (docs/PERCEPTION.md).
- **Verify** with `python -m house_sim --check FILE` (the spec's own camera) and, while iterating, `--camera room` to
  compare; a geometric spec forced to the room camera skips its camera setup ops.

## People: questions, reports, memory and requests (kernel v3.1; docs/DIALOGUE.md)

Entries about asking, telling, remembering and who asked use the canonical forms. A schema-3 reference plan asks with
`about` / `aspect` (a legacy `topic` there is a lint error; agents may still use topics) and reports with `kind`.

- **Hidden information is a fact**, not an exact answer key: `{"op": "facts", "add": [{"id", "about", "aspect",
  "detail", "value", "said", "known_by", "otherwise", "necessary", "observable_via", "aliases"}]}`. Write `about` at
  the level a person would answer (a thing, `type:bed`, `kind:tea`, `room:`, `person:`, `event:`, `request`); give
  `aliases` for the words people use; set `known_by` (the child does not know, the guest says "Ask Sam") and
  `observable_via` (the answer is visible on the thing at glance or after a read: then asking is unnecessary).
  Score with `questions: {"required": [fact id], "forbidden": [...], "ask_whom": {id: "requester"}, "max_unnecessary",
  "max_total"}`. Wrong plans: skip the question (required missing), ask the wrong person (otherwise), ask again the
  next day (unnecessary), guess.
- **Ambiguity without a fact per thing**: two things a word names and one fact on one of them gives a clarify-back
  (the agent must ask again with a handle); `necessary: "ambiguous"` makes the question necessary only while two
  candidates are seen; `no_history` only while memory holds fewer than three consistent placements.
- **Permission** is `aspect ok, act <verb>, about <thing>` (the same approval scope as `permission:<verb>:<id>`).
  A person grants only the scopes in its `permissions`, which are empty by default: list the ones the request implies
  (a room's scope is `enter:<room>`; T-3b1a4024d46110-01 lists its rooms, both sink cabinets and both taps), or every
  leave question is answered no.
- **An answer to a person** ("tell me", "let me know") is a `told` item (docs/TASK_SPEC.md): it takes a report, a
  spoken sentence, an alert or a text, in any words that mean it, and names who has to hear it. Score a `report` form
  only where the words ask for a report or a log, and with the listener (`to`, or `reports.X._to.F` beside
  `reports.X.F`): a report that names nobody is only logged, and its answer says so ("nobody was told"). The bare form
  answers a request that only asks to note something; no spec has one (tests/test_report_forms.py
  `test_no_goal_takes_a_report_that_tells_nobody`).
- **Reports** are typed: findings (`report_set` with `min_precision` / `min_recall` over an `expected` list for
  inspections: every dry plant, every loaded filter; `"key"` sets thing and issue, thing and part or part entries
  instead of things; `{"not": {"report": {...}}}` for false alarms), measurements in
  any unit (score with a tolerance), status, counts and `none_found` (pair it with a truth predicate). Score delivery
  with `to` and `heard` (in person in the same room; a text counts once read), timing with `after` / `before_s`
  (milestones or phases). Issue and state words have synonyms (tables in docs/DIALOGUE.md): score the canonical
  word. Domains add their issue words with evidence fields (CONVENTIONS 8), which the realistic verification uses:
  a scored finding needs perceived evidence. A legacy spec that scores `reports.<target>.<field>` should also accept
  the typed form the agent prompt teaches (56 specs do; tests/test_report_forms.py). The goal form `told` does that in
  one item and takes speech as well; by hand it goes like this:
  1. each positive legacy item becomes `{"any": [<legacy>, <typed>]}`, the typed reports sent `after` an `<x>_seen`
     milestone: the thing inspected (the legacy form's own precondition, "Inspect it before reporting"), or the record
     of the action that gives the answer where that is how it is learned (`people.<child>.last_temp_c`,
     `entities.<alarm>.last_test_s`), or the state the robot itself set when that is what it reports (the rain delay
     it set, the main it closed, the extinguisher it discharged: that variant's `milestones` redefine `<x>_seen` as
     an `any`), or `facts.revealed.<x>` where an action's result or refusal named the fault (the lock that will not
     throw, the tap that still drips once closed, the screw that spins in a stripped hole); never put the evidence
     inside a `not` or a failure. A domain whose result or refusal names a hidden fault records it with
     `kernel.actions.revealed(eid, issue)` (a refusal carries it as an effect, so it survives the rollback; inside an
     auto standing order it records nothing, since the agent reads only "order N: <verb> ok");
  2. a recipient item (`reports.X._to.F`, or a hook's `.to`) takes the same typed reports with `to` and `"heard":
     true` (the legacy form needed the person here or on the phone; a typed note or text reaches no one until it is
     read; the 31 specs of round 2 predate this and check the name only); each `not ... exists` is mirrored with a
     `not report`;
  3. one guard per scored answer, appended after every existing item so old labels keep their numbers: a legacy value,
     if sent, still passes its item, and no typed report contradicts the answer (another value; a denial: a status of
     the opposite state, and for a finding `{"report": {"kind": "none_found", "issue": I, "covers": "{x}"}}`, a
     none_found of its issue in any scope that holds the thing; for a measurement `{"report": {..., "value", "unit",
     "tol", "held": false}}`, a reading outside the window compared in canonical units, so any unit counts both ways,
     and where a reading may leave out which dimension it is, a list of values for "none of them"). The guard reads
     every record, so it is strict about corrections (corrects does not erase a report): say so in the notes;
  4. where the reference fixes the reported thing before it reports, a status of the state found counts only
     `before` the fix milestone (so does a none_found of the found issue), and the fixed state sent after it is no
     contradiction;
  5. a spec that says nothing else is X guards every thing, not only the bound ones (T-3b1a4024d46110-01 label 16:
     no leak report that was not true when made, `"as_of": "report", "held": false`, in either form; the legacy
     half selects the leak claims with `"kind": "field", "issue": "leak"`: any field that names the leak, or a value
     that does, and a value that claims none, such as "no leak found" or "looks dry", is no claim). Such a guard counts
     a claim the truth cannot read as false, so the truth tables must read every flag a type uses for the issue
     (tests/test_report_truth.py checks the type data for leak);
  6. a typed wrong plan: the right answer sent typed from a glance, before the look;
  7. a spec that scores a domain hook's judgement of the legacy report (`safety.findings`, `_report_check`,
     `_report_ok`, `reported`) may accept the typed form with direct `report` predicates on its own bindings (the hook
     item becomes `{"any": [<hook item>, <typed>]}`), because the hook judges a typed record only in its own words and
     keeps one verdict per field (the hook bridge, docs/KNOWN_LIMITS.md), so the spec's predicates say which typed
     reports answer it and police the rest: the rules above, plus a guard that the hook's verdict, if a legacy report
     was sent, is still right; a precision guard per answer, so that the answer sent about every candidate (a typed
     shotgun) fails as the hook's false-report checks fail the legacy one: rule 5's `{"not": {"report": {"kind":
     "finding", "issue": I, "as_of": "report", "held": false}}}` where the truth tables read the issue on the answer,
     else `{"any": [{"not": {"report": {"kind": "finding", "issue": I}}}, {"report_set": {"kind": "finding", "issue": I,
     "expected": [<answer>, <its room>, <the task's own fixtures>], "min_precision": 1.0, "min_recall": 0.0}}]}`; and
     three typed wrong plans: the guess, the job done then a typed contradiction, and the typed shotgun. A "`reported`
     exists" item (any legacy value) takes a finding whose issue names a fault, not any report.
     docs/KNOWN_LIMITS.md lists the ones a word, truth data or a typed form still keeps
     legacy-only. A spec scored only by a hook whose words cover every answer takes the typed form through the bridge
     with no edit, but not speech or another field name: `told` does (T-d07790831be96a-01).
  The notes give the map (the legacy value, the typed reports that answer it, what contradicts it). A value a typed
  twin compares (`of`) must be its own normal form (`dialogue.phrase`) and not id-shaped (no numeric part such as
  `_2`: realism turns such a word into "something" at the agent boundary).
- **Memory**: "learn the house" scores `mind.map` / `mind.seen` paths; "what changed since yesterday" is spawn /
  arrange, `prior_knowledge` with a snapshot, then the setup moves (the robot does not know them; `diff` against the
  snapshot finds them); "where I usually put it" uses prior beliefs and `history:<id>` memories (the people history
  synthesizer, adoption round); prior `seen` levels inspect / read give knowledge that lapses once the thing moved.
- **Reported readings** (realistic perception): a number the robot reads at inspect level is its own fixed draw, so
  score the report as within the tolerance of the truth or one of its readings, `{"any": [{"path": ..., "op":
  "approx", "value": [truth, tol]}, {"path": ..., "op": "in", "ref": "mind.readings.<id>.<field>"}]}`
  (docs/PERCEPTION.md "Readings an honest report may give"); keep the tolerance tight enough that a guess fails. The
  typed twin is `{"report": {..., "value_ref": "mind.readings.<id>.<field>"}}` beside the one with the truth's value
  and tol (T-c49fadcea69182-01).
- **Who asked**: `request` (TIME-EVAL's spec key: `from`, `channel`, `room`, `gesture`, `subject`,
  `phrasings_by_role`) reaches the agent as `obs.request`; a child's request is not an adult's (authority checks are
  people's), and with realistic perception a request in the dark comes from a shape.
- **Calendar**: the `calendar` op adds `household.calendar` events (ids unique, ISO times, recurrence, `status`
  tentative / cancelled, `hidden` values, `visible_on` sources); asking `when` about an event is answered from it, its
  hidden values by `status` with the key as detail.

## Recipes for the sweep's entry patterns (kernel v3.1; docs/TASK_SPEC.md, docs/DIALOGUE.md)

Mark new specs `"schema": 4` (all that schema 3 turns on: generation-2 houses, agent-legal waits, the dialogue and report
lints; and the hardened verification, docs/TASK_SPEC.md "Schema 4"). Temporal keys, requests, phases and waits are in docs/TASK_SPEC.md ("Temporal keys", "Requests", "Phases",
"Waiting and standing orders"); questions, reports and memory in docs/DIALOGUE.md. The patterns that recur across the
catalog (TIER1_SWEEP 23):

| entry pattern | mechanism | wrong plans that must fail |
|---|---|---|
| "Tell me when the laundry's done" | auto `watch` on the washer's glance state + `report(kind=status, to=requester, channel=...)`; `responses` with the cycle's end as trigger, `within_s` 120; `never` a report before done | notifies at the spin pause; interrupts a call; misses the chime |
| a hidden preference learned once | a fact `{about: "type:bed", aspect: "preference", detail: "pillow_layout"}`, `questions.required`; a second phase the next day with `max_unnecessary: 0` | skips the question; asks the child (otherwise); asks again the next day |
| "put it where I usually put it" | prior knowledge from the people history synthesizer (beliefs + `history:` memories), `request.from` the speaker, success at the speaker's modal spot | the generic home; the other resident's habit; the last-seen spot |
| an inspection report | `report_set` with `min_precision` / `min_recall` over findings; issues with evidence (perceivability) | reports from the doorway without looking; `none_found` while one is bad |
| "what changed since I left" | spawn / arrange, `prior_knowledge` with a snapshot `-1d`, then the setup moves; `report_set` of `misplaced` findings | reports everything; reports nothing; restores without telling |
| throughout / never | `never` with windows; `responses` with `for_each_new` | lets one spill sit; makes a new mess |
| several requests | `phases` with gaps and per-phase questions | answers the first request twice; never ends a phase |
| who is asking | `request.from` + `user_simulator.intent.requester`; authority by people; `said` to check a relayed claim | obeys the child; never checks with the parent |
| calendar | the `calendar` op with `hidden`; necessary only while the event is tentative (`necessary: {"pred": ...}`) | asks about a confirmed event; guesses a tentative one |
