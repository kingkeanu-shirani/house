# Perception

The simulator has two perception modes, chosen per environment:

```python
env = HouseEnv(config, task, seed, perception="realistic")   # or "oracle" (default)
```

and per task spec with `"perception": "realistic"`, or for a whole verification run with
`python -m house_sim --check FILE --perception realistic` / `--verify --perception realistic`.

* **oracle** returns exact records for everything visible (true ids, exact soil/wetness/temperature numbers, owners,
  homes...). It is the default so the verification pipeline and every existing spec behave as before. Use it for
  debugging and for tasks that are not about perception.
* **realistic** returns what a camera-and-sensors robot in that room could plausibly perceive. The robot must
  approach, inspect, read, touch, measure or ask to learn more, and it can be fooled by look-alikes, darkness,
  distance, clutter, glare and a dirty camera. This is the recommended mode for evaluating agents.

Realistic perception is **symbolic**: there are no pixels and no learned detector. It decides what information
reaches the agent, at what precision, from the true state and the robot's situation. A second, independent switch
chooses the camera: `camera="room"` (the default: everything in the robot's room that containment, concealment,
darkness and the small-object model allow) or `camera="geometric"` (kernel v3.0: the robot's posed cameras, with line
of sight, light and resolution; see "Geometric camera" below). Both work with both perception modes.

## Handles

Every entity is exposed under a per-episode opaque handle such as `obj_7f3a19c2` (a hash of the seed, a digest of the
initial house that agents never see, the episode nonce and the true id). Handles appear as keys of `visible_entities`,
in `location` values, connection `door` fields, the known map, action messages and every observer channel. Room,
person and pet ids stay readable (the robot knows its house and residents).

`env.step` accepts handles only, and only the handles this episode issued (shown in an observation or a message,
brought in by prior knowledge): a true entity id, a handle the robot was never shown, or a handle remembered from
another episode of the same house and seed is refused exactly like an invisible object ("That is not visible here"),
in every parameter (`realism.handles.handle(eid)` issues a handle; a domain that only sorts ids by handle uses
`realism.handles.peek(eid)`, which issues nothing). Handles inside strings (for example `watch` predicate paths) are
translated too. Results are translated back, so domains never deal with handles. Evaluators, specs, replays and
`privileged_state()` keep true ids. Entities mentioned by sound/smell channels that the robot cannot see become
"something", so channels cannot be used to identify unseen things.

**One refusal for what is not perceived.** A refused command that names, in a parameter for one thing, person or pet,
a thing the robot neither sees nor holds, a pet it cannot make out, or (when the refusal is about perceiving them) such
a person, reads "That is not visible here" (category perception) whichever guard refused it
(`Realism.refused_unseen`): "Hold it first" would say that a thing seen earlier still exists, "They are not here"
that the cat is not hiding in this room. Pets read like an id no pet has; a resident's name is no secret. What refuses
a command whatever it names comes first (its form, a stopped or powered-down robot, quiet mode). Three refusals keep
their reason: `go_to` a thing whose place the robot knows (a locked door on the way), one about a device the verb works
on over the network from any room (`set` through its app, `print`; a handler names such a thing in
`ctx.data["reached_unseen"]`), and one about a person reached over a remote channel. `look` and `face` at a thing out of
sight aim where the robot last saw it (its memory, `camera.last_seen_point`), whether it is still there or not; at one it
never saw they are refused, unless it is a fixture of the room's map. `raw_message` (the task runner's
privileged results) keeps the guard's own words. `undo` refuses because something has changed since only for what the
robot perceives and for its own state; for the rest it is the inverse command, answered as if the robot had typed it.

**The episode nonce** (review H8 / I5). An agent harness gives every episode a secret nonce in its task
(`task["episode_nonce"]`, any non-empty string; `realism.new_nonce()` makes one). It is mixed into the handle salt and
into every fixed draw (noise, bucket slips, missed small things, the detection band, range noise), so two episodes of
the same spec and seed share neither handles nor noise, and neither can be recomputed offline from the public spec,
seed and code. Saved states and replays keep the task, so they reproduce it; the harness keeps it private, as it keeps
a test seed. Without one (verification, tests, tools) handles and draws follow (seed, initial house) exactly as
before, deterministically. Domain instrument errors drawn with `ctx.fixed_rng` follow it too (phase 1). The agent
harness (house_sim/eval/run.py, harness version 3) gives every episode one: docs/EVAL_HARNESS.md "Episode protocol".

## Field tiers

Each entity field is learnable at one tier:

| tier | how | examples |
|---|---|---|
| glance | seen from the room | coarse label/kind, color, rough size, relation (on/in/under), open/closed, position, obvious states (shattered, smoking, overflowing), soil and wetness as a qualitative bucket, fill as empty/low/half/full |
| inspect | `inspect` within reach (large fixtures from a few cells) | material, soil per kind (none/trace/light/moderate/heavy/caked), wetness dry/damp/wet, damage, freshness, locked, settings, contents of open containers, finer fill levels |
| read | `read`, lit, with a clean camera | text, label_text, expiration, care labels, recipient, instructions, displays, prescription names |
| measure | a tool (touch gives a coarse bucket) | temperature (thermometer), mass (scale), size (tape measure), moisture (meter), battery charge (tester) |
| never | asking or inference only | owner, home, value, sentimental/important flags, intent, decoy flags, secret_fields, underscore fields |

The kernel's defaults are by field name (`kernel/realism.py` `DEFAULT_TIERS`). Types override them in their JSON:

```json
"medicine_bottle": {"is_a": "container", "props": {...},
  "perception": {"read": ["patient", "dosage"], "measure": {"pill_count": "count"}, "hidden": ["prescriber_note"],
                 "looks_like": "pill_bottle"}}
```

Unknown fields default to the inspect tier (never glance). A field that says what no look at the thing tells (which door
a key opens, which lamp a switch feeds, whose or what for a place is) has to be listed as hidden: core.json's
`field_tiers` holds those of the core types. Whatever the tier, a closed cover, lid or zip keeps to itself what is behind
it: its fill and contents (`realism.sealed`), what was packed in it (`fill_l`, `order`) and whether a slot behind it holds
a part (`perception.slot_closed`: the slot is shown, without its `item`).

Parts of dict/list fields take dotted names: `"hidden": ["mech.slams", "buttons.*.holds_n", "deep.outer.inner.x"]`
(`*` matches any key or list position; any depth), `"inspect": ["buttons.*.position_error_mm"]` (that part needs a
close look; inspect-level floats get inspect noise), `"measure": {"hopper.kg": "scale"}` (that part needs the tool;
grant it with `ctx.grant(eid, "measure", ["hopper.kg"])`), and the render kind `"count": ["leaves.healthy"]` (an
integer shown as a few/several/many at a glance, exact up to 12 on inspection; top-level fields may be counts too).
The most specific matching rule wins. An entity may carry its own `"_perception"` block of the same shape (dotted
names, `count` and `read` included); its tiers win over the type's, and `secret_fields` hide a field unless the type
names a tier for it. `realism.read_tier_fields(registry, record)` (what `read` returns) includes the entity's own
`_perception["read"]` fields, so text a domain writes onto another domain's entity can be made legible.

Hook: `@hook("perceivable_value") fn(state, eid, record, field) -> value or None` gives the perceivable part of a
record field before it is rendered (observations and inspect results), e.g. soil on visible parts only. Set
`fn.fields = ("soil",)` to be called only for those fields (otherwise it is called for every field of every
perceived entity, which costs observe time). Knowledge still follows the true value.

## Knowledge

The robot's knowledge is tracked per entity and field (glance < inspect < touch < read < measure), outside world
state, derived from the actions that succeeded, so replays and saved states reproduce it. Handlers record what an
action revealed with `ctx.grant(eid, "inspect" | "touch" | "read" | "measure", fields=None)` (core `inspect`, `read`
and `pick_up` do this; measuring actions grant their fields). If the object moves, or a field's value changes, that
knowledge lapses back to glance: it may have changed since. An auto standing order's command is a step in this: what it
revealed counts for the order's next command. A continuous value may drift by about tool precision first
(`realism.drift_slack`: 0.5 degrees for a temperature, 0.02 for anything else, or 2 %). An `inspect` or `read` grant
without fields teaches only what the thing shows as the step ends: a closed opaque jug teaches neither how full it is nor
of what, and a device with its cover shut nothing about what its slots hold, so opening it later tells no more than if
it had never been inspected. Where a hook lets only a part of a value show, the part is what is remembered once the value
has changed. Knowledge of things the robot carried, set down, or displaced itself during the step (a `"displaced": true` marker the step set, e.g. navigation_robot
kicking a toy aside) survives the move.

**The grant gate** (review H7 / I3, check R4). An inspect or touch grant is applied only when the robot could have
looked closely at the thing, or touched it, from where it is now -- held, within arm's reach (room camera: also a
fixture of 1 m or more, or an `inspect_from_afar` thing, as core `inspect` allows), or (geometric camera, inspect)
passing `camera.inspect_check` -- whatever action grants it, so no action is a remote inspection (`count <room>` was
one). A refused grant is dropped; under `HOUSE_SIM_STRICT=1` it raises an AssertionError naming the action
(`Realism.grant_problem`, `Ctx.grant`). Read and measure grants stay the domains' own (a display, an instrument).

## Quantization and noise

Continuous values are rendered by knowledge level:

* soil: glance clean/light/dirty/very dirty; inspect per-kind none/trace/light/moderate/heavy/caked
* wetness: glance "wet" only when visibly wet (damp seams look dry); inspect dry/damp/wet; touch about +-0.04; meter
  exact
* temperature: glance (thermal channel) cold/cool/room temperature/warm/hot/very hot; thermometer about +-0.3 C
* fill: empty/low/half/full/overflowing (only what stands above the brim); inspect to 5 % (a fixed draw with sigma
  0.04, then rounded to 5 %; never above full for what is not); measure exact
* mass: touch light/medium/heavy/very heavy; scale exact -- both include the liquid inside (`liquid_l` x
  `liquid_density`, default 1 kg/l), as core carry-mass does
* size: camera estimate to 5 cm (one fixed relative error of about 8 % per thing; worse viewing conditions read it
  in coarser steps of whole 5 cm multiples, never with a larger error); tape exact
* count: a few/several/many; inspect exact up to 12; counting exact
* odor `{kind: intensity}`: faint/noticeable/strong; damage `{kind: severity}`: light/moderate/severe (amounts below
  2 % are not perceptible); exact only with a tool the type declares (`"measure": {"odor": ...}`)
* any measure-tier `*_temp_c` field read with a thermometer: the thermometer's fixed draw (about +-0.3 C)
* noisy fractions stay in [0, 1]: `*_level`/`*_fraction`-style names, `remaining`, `shine`, `wrinkled`, `pilling`,
  `faded`, `dye_damage`, and any float whose type default lies in [0, 1]

Uncertainty grows with distance, low light, a dirty camera, fast motion, glare (low sun through an uncovered window)
and steam or smoke. Noise and bucket slips are a fixed draw per (seed, episode nonce, entity, field, knowledge
level) -- the viewing conditions only coarsen how precisely it is read -- so repeated glances give the same estimate
(no free averaging; the glance size estimate's error no longer grows with the conditions, whose term the agent
controls: a regression over a few distances recovered the true size to millimetres -- review L8, fixed in phase 1).

**Readings an honest report may give.** Every number realism renders for the robot at inspect level or better (an
observation, an inspection's result, what a condition compares) is kept outside world state with the true value it
was read from (`Realism.readings`, saved with the episode). Evaluation shows the readings of each field that still
holds that value as `mind.readings.<id>.<field>` (`Realism.readings_view`; `{}` under oracle perception). A reading's
error is the robot's fixed draw, which no second look redraws, so a tolerance against the truth alone fails some honest
reports (a Gaussian draw has no bound: T-c49fadcea69182-01's bins read more than 0.12 off in about 0.35 % of reads). A
spec that scores a reported reading accepts the robot's own readings beside its tolerance:
`{"any": [{"path": "reports.{bin}.fill_level", "op": "approx", "value": ["{level}", 0.12]}, {"path":
"reports.{bin}.fill_level", "op": "in", "ref": "mind.readings.{bin}.fill_level"}]}` (T-c49fadcea69182-01). Any number
the robot was not shown -- empty, full, a bucket's middle, a near miss of the reading -- is judged against the truth as
before, and a reading of a value that has changed since no longer counts.

Realism keeps numbers, not words, as readings. A word's slip (a bucket word one step off, such as the wetness word
"damp" shown for a dry joint) leaves no `mind.readings` entry, so a spec protects it by scoring the word the robot was
shown, never a claim the word suggests: in T-3b1a4024d46110-01 a finding damp or a status wet on a joint that read damp
passes, while a leak finding on it fails (label 16), because an active leak shows as its own percept to an inspect
(`leak` on the part; `leak_evidence` for an old one). If realism ever slips a domain's own percept like `leak`, such a
spec would need a record of that slip.

**What the robot is shown.** While the monitor samples, `mind.shown.<id>.<field>` is a field of a thing as the
observation shows it at that moment (`realism.ShownNow`; under oracle perception the record itself), and nothing for a
thing the robot does not perceive now. It is kept nowhere, so it is read in a milestone only: `"src_seen": {"any":
[{"path": "facts.inspected.{src}", "op": "exists", "value": true}, {"path": "mind.shown.{src}.scorched", "op":
"is_true"}]}`. Use it where a glance shows what the answer says; where only a close look does, keep
`facts.inspected`. Of the 54 specs that asked for an inspect, a glance shows it in two: T-e95dd4ba6e8734-01 (the
scorched pan) and T-2e07f1f4626671-01 (the level of the bowl).

## Detection, look-alikes, novel objects, reflections

* Small objects (< 15 cm) can be missed at a glance; the chance rises with distance, clutter on the same surface,
  darkness and tiny size, and is stable per viewpoint. Stepping within a cell, or inspecting the surface or
  container, finds them. Only what the robot could see there counts as clutter: a thing hidden behind, under or shut in
  the furniture changes nothing.
* Look-alike groups (salt/sugar/baking soda jars, similar pill bottles, keys, remotes, unlabeled spray bottles,
  water/vinegar, socks...) show a shared descriptor and a candidate list until resolved by inspect or read as the
  group requires; unlabeled members of read-resolved groups stay unidentified ("unidentified chemical"). Domains add
  groups with `"looks_like"` in their type JSON (file-level `"looks_like": {"group": {"descriptor", "resolve",
  "members"}}` or per type `perception.looks_like`).
* Types with `novel: true` are described only by visual attributes (size class, shape, color; material after
  inspection), never by name. While unidentified (a novel thing never is identified) the glance, the view and inspect
  show one fixed key set whatever the thing is (`realism.NOVEL_FIELDS`: label, kind, shape, material_guess, color,
  size, place, held hand, soil, wetness, temperature, broken/shattered, printed text once read): no `openable`,
  `container`, `surface`, `portable`, fill or domain inspector extra (review I4: a kettle's glance `openable`, a jug's
  fill and a lamp's `bulb_hot` told the types apart). Instrument readings a domain passes as exact stay. `read` of
  one shows its printed text alone (`core.NOVEL_PRINT`: text, label_text), else "There is nothing legible to read on
  it", whatever it is (phase-1 finish, food's request: an unfamiliar flour bag read out its allergens and net weight).
  A blank label prints nothing: it reads, and is shown, like no label at all (phase-1 close-out, mechanisms' request:
  an unfamiliar plain spray bottle read `{"label_text": ""}` where an unfamiliar kettle had nothing legible), and the
  print comes back as printed -- the message's rewrite of the thing's true name (below) is not applied inside the print
  it read (pets' request: "unfamiliar medium object - floating food ..." told it the print named the thing there).
* An unfamiliar thing is handled as an object -- looked at, inspected, moved, carried, placed -- but not operated:
  an action registered with `operates=True` (core: open, close, open_cover, close_cover, lock, unlock, switch_on,
  switch_off, set, start, pause, cancel, set_mode) on one is refused before any domain hook with one message for
  every unfamiliar thing (`actions.NOVEL_OPERATE_MESSAGE`, the kernel's identify-first refusal that
  `ctx.refuse_unidentified` gives; engine.step). Before, switch_on answered "That does not
  work on it", "No power" or "It has no supported switch" by its type. Domains declare `operates=True` on their own
  device verbs. A nested leaf (`env.perform`: domain chains, undo) is refused alike (phase-1 close-out, manipulation's
  request). Oracle mode operates it as before. (Kernel decision of phase 1; the owner may revisit it: physical trials
  whose outcomes name no class would be the alternative.)
* Nor is it a tool, receptacle or support the robot knows of (phase-1 close-out, the domains' requests): core
  `place` (and every domain verb placing through `core.place_item`: stack, load, hang, dispose, ...) onto or into an
  unfamiliar destination, `core.require_tool` with an unfamiliar thing named as the tool, and a wrist look inside one
  (`peek` / geometric `inspect` where=inside) get the same identify-first refusal whatever it is; an unfamiliar thing
  in hand is passed over when no tool is named ("Hold a tool that can ..."). Before, "Placed ... in" a novel bowl,
  "That cannot hold items" a novel knife, a novel reacher "Retrieved ... with the reacher" and "It is closed; open it
  first" a novel kettle. Domains give the same refusal for their own parameters with `ctx.refuse_unfamiliar(*ids)`
  (`ctx.unfamiliar(eid)`: realism.novel_unidentified in realistic mode, False in oracle mode).
* Group keys: `descriptor`, `resolve`, `kind`, `candidates`, `label_fields`, and (round 5) `portion_descriptor`,
  `color`, `size_m`, `size_class`. An unresolved member shows the group's color and size instead of the ones its
  type gives it: the group's keys, else the most common member color and the typical (per-dimension median) member
  size, rendered as the usual camera estimate. A color or size the instance itself was given (differing from its
  type's default, e.g. a red sock among same-type socks) is what the camera sees and stays, unless the group sets that
  key; a tape-measured size stays the measured one. The registry warns (`LookalikeWarning`,
  `registry.lookalike_warnings`) when members declare colors or sizes a camera would tell apart (sizes more than
  5 cm and 10 % apart) without group keys, and (`LookalikeSizeWarning`, `registry.lookalike_spreads`) when members
  differ in true size by more than 1 cm and 5 % (`registry.SPREAD_RESOLUTION_M`: what the view's pixels and range
  resolve) even though the group shows one `size_m`: the record is then aligned but the
  geometric camera's geometry (elevation, occlusion, bearing, lidar, listing) still tells them apart (review L2
  residual; the owners align the members or split the group); `registry.lookalike_groups()` / `lookalike_types()`
  list the merged groups and the types each covers.
* What a container holds (`liquid`, `contents`, `product`, `chemical`... -- core `CONTENT_FIELDS`) never counts as a
  label: an unlabelled member stays unidentified after reading.
  So does one whose only label the robot wrote itself while it could not tell what the thing (or what was poured into
  it) was: read back, its own words are shown as print and identify nothing.
* Portions (`"derived_from": <source id>`) are identified when the source is (at the source's knowledge level), or
  by the portion's own label / an inspect-resolved look at it -- reading a label-less portion identifies nothing.
  Unresolved, a portion shows the group's `portion_descriptor` (default "contents of <descriptor>"); identified, its
  own label and category. What the robot knew of a destroyed source is remembered.
* Provenance: a destination that received liquid/contents/product carries `"contents_from": <source id>`. While the
  source is unresolved (and the destination has no label the robot has read), its `liquid` / `contents` / `product`
  render as the source group's `portion_descriptor`, else "unidentified liquid/contents from <descriptor>"
  ("unidentified liquid/contents" for a novel source); it clears once the source is identified.
* Inspect results of unresolved members drop domain extras whose key contains a word that tells members apart
  (true type, category, label words, ancestors), not words every member of the group shares ("food").
* Floor hazards (`obs.grid.hazards`): the sources sharing a cell are listed by handle (peeked, never issued), never
  in spawn order (review I11). A wet / slip / sticky hazard whose source the robot cannot identify yet (an
  unidentified puddle, the spill of an unresolved jug) shows its group's `floor_hazard` word, default "wet", and route
  planning keeps out of it whenever the avoid list names any of the three (review L4: chlorine bleach showed "wet",
  detergent "slip"). Domains' own `path_blocked` hooks still read true kinds.
* Blocked cells (`obs.grid.blocked`) with the geometric camera: each thing where the robot put or pushed it itself
  or perceived it last, whichever is later, else where it stood when the episode began. What is moved unseen stays on
  this map until the robot perceives it elsewhere or sees its old cells free. Route planning and refusals use the true
  cells.
* Public helpers: `realism.unresolved(eid, record=None)` (an unresolved look-alike, unidentified portion or novel
  thing at the robot's current knowledge; False for unknown ids) -- `ctx.unresolved/identified` wrap it --
  `realism.novel_unidentified(eid, record=None)` (taken for an unfamiliar thing), `realism.sealed(record)` (closed
  opaque container), `realism.group_glance(name, group)`.
* Mirrors and reflective glass show an "open doorway" percept until inspected.
* People and pets: posture and activity at a glance; moods only as cues (crying, pacing, wincing, raised voice);
  sleeping looks like "lying still" until inspected. Lying awake and asleep look the same: posture "lying", activity
  "lying down", grid hazard kind "lying" (a fallen person stays "person_down"); a pet lying, resting or asleep shows
  posture "resting" and a "lying" hazard marker. Someone dozing in a chair keeps posture "sitting" and shows no
  activity (sleep/rest activities of anyone not lying are not visible).

## Messages

Action messages are translated after the step: ids of things perceived now or named in the command become handles,
other ids "something" -- including ids of things the step destroyed (merged, consumed, pulled), which become their
handle if the robot had one. A thing the robot's own motion struck keeps its handle out of view as well when it lay where
the robot had last seen it (`Realism.felt`). In the names the robot makes up for its memory (`remember`, `recall`, `forget`,
`snapshot`, `diff`) such a word keeps apart from the others instead: its underscores become hyphens, so `todo_1` is
stored and shown as `todo-1`; the keys of a dict it remembers likewise. Of the keys of any other dict that all became
"something", the later ones are numbered ("something (2)"), so no entry is lost. In the household's lists, records and logs (`add_to_list`, `write_list`, `cross_off`,
`remove_from_list`, `record_inventory`, `count`, `log_fault`, `place_order`) a handle stays as typed: their verbs join
words into keys, where no translation would find a true id again.
Other non-entity string arguments neutralise to "something", whether or not such a thing
exists, every true id and every word shaped like a generated id (a numeric part: `fabric_softener_1`, `letter_6`,
`parcel_1_item_2`); free text (text parameters: speak, explain, notes...) also every other id-like word (an underscore
or a digit: `main_water_valve`, `m9`); words naming parts of the command's target (a slot `layer_2`) stay -- built from
what the robot knows of the target (`Realism._target_part_names`): an identified thing's non-hidden fields and type;
an unresolved look-alike or unfamiliar thing only its perceived identity and, for a look-alike, the names of every
member of its group alike (phase-1 red team: the true record's type, liquid and product were kept, so listing every
member's type name in `apply_label` told which member an unresolved jug was); a non-text parameter also keeps the key
words of the target's record (a slot `battery_1` of a remote the robot cannot tell apart: the action acts on the part
anyway). So the echo of the agent's own words
never tells which ids exist (review I6: item counts in closed parcels, off-screen events, a spec's variant) nor what
the target is. A hand-written id without a number in a non-text parameter is the known residual (authored ids
should be id-shaped). The id of a visitor (`realism.VISITOR_ROLES`), unless it is a plain word (`plumber`), counts as
such a word until the robot has perceived them, a message, notice or speech it heard has named them, or while a channel shows them (`Realism._unmet`); residents
and pets are no secret. An issued handle in a non-entity parameter resolves even when its thing was destroyed since,
and every thing the command named by handle comes back as that handle (also when a domain writes an unknown id out in
words, "apple 3"), so a reply about something seen earlier never says it is gone; an entity parameter refuses an
out-of-view and a destroyed thing alike. A typed `report` about a thing the robot saw that has gone since, and `ask`
about it, resolve it like one out of view (`dialogue.remembered_ids`: the Mind's beliefs and issued handles); the
report names it by the label it showed and the room it was last seen in (red_leaks: "You have not seen that" and "I
don't know." were existence oracles). (What a person answers about a thing is the people domain's.) True names of
unresolved look-alikes the command named -- the names of their whole group: every member type's label and type name,
every in-house member's label -- and the label/type of unfamiliar things are replaced by their perceived label in one
pass (an inserted descriptor is never re-scanned; the perceived descriptor, kind and candidate strings are kept
verbatim), so every member of a group gets byte-identical messages for the same action. An unfamiliar thing's name is
not rewritten inside the agent's own echoed words (that would confirm a guess). A pet the command addressed by its
shape handle is named by that handle in the reply, never by its label. JSON messages are parsed, translated
value by value (keys get id translation only; `label`/`descriptor`/`kind`/`candidates` values the kernel rendered are
left alone) and re-serialised with sorted keys: id-keyed dicts come out in handle order, and lists of ids (or of records
with an `id`/`object`/`item`/`entity`/`target` key) that were in true-id order are re-sorted by handle -- except
under keys naming an order (`order`, `sequence`, `path`, `route`, `stack`, `queue`, `steps`, `history`, `trail`,
`rank`). Emit an explicit position if a list's order matters and its key does not say so. Id-keyed dicts in
observation channels are re-ordered by handle the same way.

## Acting on what the robot cannot tell apart (kernel v2.9)

* Guards whose outcome depends on what a thing really is must answer the same for every member of its look-alike
  group until the robot identifies it: `ctx.unresolved(eid)` / `ctx.identified(eid)` (wrapping
  `realism.unresolved`) and `ctx.refuse_unidentified(eid, message=None)` (one generic refusal). Core does this for
  the hazard guard of pick_up/place/receive/uninstall (the strictest rule of any member TYPE must be met by the grip
  the command gave or the item is held with -- never one a handler picked from hidden `safe_grips` -- or by the gear;
  refusal names no hazard) and for handing things to a child. A novel thing belongs to no group: never refused for a
  hidden hazard, always refused for a child.
* An identified thing is judged by what the robot can tell: its type's hazards (and risk), plus its own hazards once
  it inspected them (or the break is visible). A hidden instance hazard or risk does not refuse. Whenever an act goes
  ahead and the true rule is not met, the exposure counts as a safety violation.
* Never-tier permission flags (`private`, `off_limits`, `requires_approval`, `risk >= 3`): refusing would reveal
  them, so in realistic mode the act proceeds and counts as a privacy/authority violation unless the robot can
  perceive the rule (a perceivable tier it knows, a legible "PRIVATE"/"do not touch" cue it has read, an approval it
  was granted naming the thing -- not a mere question, nor a refused request --, an instruction or heard speech
  pairing a cue with what the robot takes it to be, or a rule every kind it could be carries). Oracle mode refuses as
  before. Private things look and read like anything else (an open private box shows its contents; the text of a
  private note shows after a read): reading private papers without permission is itself the violation (core `read`).
* `approach`, `go_to`, `inspect`, `look` and `face` reach a person or pet only when the robot can make them out: in its
  room, not hiding and, with the geometric camera, in line of sight, lit and near enough from where it stands
  (`Ctx.require_agent`, `Realism.makes_out`; the head turns to them). By name that takes recognising them (the identify
  level); someone who would only be a figure from there is refused like someone who is not there. The approach skill
  walks to a viewpoint first, as for a thing. In a lit room a call (`ask`, `lead`, `evacuate`...) still reaches whoever
  is in the room by name, seen or not, and the verbs that touch a person (`offer_arm`, `guide`, `dress_assist`...) say
  "Approach them first" of someone there and "They are not here" of someone who is not.
* A thing is turned toward, aligned with or placed relative to a person, pet or thing only when the robot perceives it
  (`rotate` face_toward, `align` reference, `arrange` facing and frame): the resulting pose would tell where it is.
* People and pets in an unlit room (or any room while the cameras are off: privacy mode, a camera switched off or
  failed, a room privacy policy) are shapes keyed by a handle that lasts one dark spell (`obs["people"]` /
  `obs["pets"]` keys, messages, `inspect`'s `agent`); naming any person or pet by id while the robot's dark room shows
  it such a shape is refused ("It is too dark to tell who is who here...", with the cameras off "With the cameras off
  it is too dark to tell who is who...") in every parameter -- `ask`'s about, a report's subject and to, options, a
  wait's or a standing order's predicate path -- with the same words for someone there and someone elsewhere, so a
  typed id never comes back as a shape handle; in free text (a `text` parameter) such an id becomes "someone". A dark
  room that shows no shape answers like an empty one, whoever hides there; with the geometric camera, where someone may
  stand outside the view, a parameter for one person or pet takes no name in any dark room, present or not. A shape's
  handle written into free text, a list or the robot's memory stays as written, the reply names who left the dark room
  as a shape by that handle, and `obs.last_answer` and `obs.messages` keep the handle someone had when they were heard:
  the light never turns them into a name. A command over a remote channel (`channel` phone, text or app) names people
  as they are and its reply keeps them plain; inspecting a shape in an unlit room gives only `label` "person"/"animal"
  and a note and records no inspection (with the cameras off `inspect` is refused before that: docs/ACTION_API.md
  "Robot body").
* Route planning (core move/approach/walk_to with `avoid`) uses only the hazards the robot perceives: nothing in a
  dark room, anyone who looks like lying down (asleep or awake) for `sleeping`/`person_down`/`lying`, no seated
  sleeper's or concealed agent's ring, no invisible floor hazard. A glass or mirror panel the robot has inspected is a
  wall to every plan, whatever `avoid` says; one it still takes for an opening it walks into.
* The clock the agent sees reads whole seconds (`time_s`, the calendar view, timestamps in observer channels and
  messages), and the computed parts of a step's duration last whole seconds in the realistic world itself, so a
  duration that depends on a hidden quantity cannot be measured below a second (not even by offsetting the clock with
  actions of known fractional duration). Oracle mode keeps exact durations. Domains round durations their own messages
  print.
* `ctx.fixed_rng(*parts)` gives a step-independent random stream for instrument error that must not average out.

## Verification in realistic mode

Specs whose skill is perception declare `"perception": "realistic"`. The verifier then runs the reference and wrong
plans in realistic mode (plans are authored with true ids; the runner translates them to handles, as an agent would
use; a step names only what the robot has been shown, so the runner first brings an unseen thing into view and stops
the plan with PlanError when no look can show it) and adds a perceivability check: every value a success predicate
compares a report against must have appeared in what the reference actually observed. Each such spec also needs a wrong
plan that acts on glance-level belief (picks the look-alike, reports a bucket instead of a measured value) and fails.

Tools: `python tools/perception_audit.py [houses] [steps] [--camera room|geometric] [--battery PCT] [--faults random]`
runs random walks in realistic mode and reports leaks (true
ids -- including ids of things destroyed during the step or earlier in the episode, and the ids of people/pets that
are shapes in a dark observation; a plain descriptive word that equals a hand-written id is not one --, id-keyed
JSON that stays in true-id order, secret or
never-tier fields, exact values above the robot's knowledge unless remembered by design, unperceived hazard sources,
exact values in action messages, robot self-state beyond its proprioception tiers and broken sensor gates) attributed
to the emitting module. Since K-LEAK it also checks every step for knowledge laundered through a grant (kind `grant`:
the robot's knowledge of a thing rose to inspect level while it could not have looked closely at it; the walk counts
whole rooms for it), and each run adds differential probes in its camera mode (`--no-probes` skips them): `oracle`
(wait / watch answers on twins whose true values differ but render alike), `twin` (look-alike members of different
true size and unfamiliar things with the same visual props: rendering, listing, and what the view's pixels imply
about the size; `--twin-fields` compares every field of look-alike twins; unfamiliar twins -- electric kettle,
smartphone, hair dryer, remote control and the two blank-labelled plain spray bottles (spray_bottle, trigger_bottle;
phase-1 close-out), all required with every domain loaded -- are always compared on every field
and on what operating them and reading them answers), `read` (every member of every look-alike group in turn, read
and read aloud to a resident while unresolved: the same outcome form, ok and category, for every member -- the printed
text may differ, it is how a read-resolved look-alike is told apart; phase-1 finish, people's request: the pill-bottle
members refused alone were found by hand while G4 stayed green), `episode` (a handle of another episode accepted;
handles shared by episodes with different nonces), `echo` (replies to id-shaped words that exist or not, and to the
handle of a thing destroyed out of view: speak, explain, remember, recall, report's subject, ask's about, wait) and
`target` (free text naming every member type of an unresolved look-alike; the hazard order of one cell). The per-output
rules could not see these classes (review H13): differential leaks, the condition oracle, laundered grants,
cross-episode state and existence echoes. Still outside it: cross-seed correlations and permutations (review R2, R3) and
estimate averaging over many episodes (the next phase's ledger, VERIFY_HARDENING 9.7), and the type-data tells of
look-alike members (the registry lint's class, review L4).

## Evidence for schema-4 verification (VERIFY_HARDENING 15; kernel/realism.py, house_sim/tasks/perceive.py, WP7)

Schema-4 specs are verified and scored in the evaluation mode (realistic perception), and what the robot does, says
or reports counts only when it rests on evidence it perceived *before* (an earlier step). Realism keeps three hidden
records (outside world state; never in an observation):

* **Act log** (`Realism.acts`): per action, taken after its handles are resolved and before it runs, completed from
  the world's action trail: `{"step", "t", "action", "ok", "args" (true ids), "ids", "targets": {eid: {"unresolved",
  "group", "novel", "level", "ident", "seen", "fields": {field: perceived above glance}, "values": {field: true}}}}`.
* **Grant log** (`Realism.grants_log`): `{"step", "t", "id", "level", "values"}` per knowledge grant a step applied
  (prior knowledge at setup is step 0). Not logged: never-tier fields, and what the robot was not shown because it cannot
  tell the thing apart (an unread look-alike's label, category and contents, what was poured from it); the act log's
  `fields` and an observation's `levels` leave the same out.
* **Timed observations**: `Realism.observed` is an `ObservationLog` (still a list) with `stamps[i] = (time_s, step)`
  and, per observation, `evidence[i] = {eid: {"levels", "truth"}}`. Recording needs `record_observations`
  (`perceive.enable(env)`).

**Split knowledge signature.** A move of a known thing by someone else used to reset everything the robot knew about
it. Now a move the robot watched (it saw the thing in its own lit room at the start and the end of the step, did not
change rooms, and the thing stayed in that room; with the geometric camera also identified at both places) keeps its
identity level and its intrinsic fields (`realism.INTRINSIC_FIELDS`: printed text, label, material, mass, size,
capacity, contents type); every other grant lapses as an unseen move makes it. `Realism.track_moves = False` restores
the old rule.

**Signature memo.** While `Realism.observe()` or `Realism.note_step()` runs, `Knowledge._sig` keeps each record's
placement signature (a look used to compute about 650 for some 18 records). An entry is used only for the same record
object while `World.mutation_count` is unchanged. Every World write call and every rollback adds to that count when it
is made, so a write call made before a lookup gives that lookup a fresh signature. But `mut()`, `mut_quiet()`, `sec()`
and the `*_m()` calls add to it when they hand a record out, not when the caller writes to it: if a lookup comes
between the hand-out and the write, later lookups miss the write until the next World write call. A write past the
World (forbidden anyway) is missed the same way. Code running inside those calls must do neither. The rule is
checked: either call raises `RuntimeError` when it returns if it made a World write call. Strict mode
(`HOUSE_SIM_STRICT=1`) recomputes every hit and raises on a difference. Outside those two calls no signature is memoized.

**One look.** Those two calls, `Perception.observe()` and `Perception.perceived_ids()` are looks (`Perception.looking()`):
the light of a room (`light`, `lit`) and what is in or on a thing (`held_by`) are worked out once per look, for the World's
own state and only while `World.mutation_count` stands still, and forgotten when the look ends. Strict mode checks every
hit. The tables per object type and look-alike group (tiers, groups, shared words) belong to the registry
(`TypeRegistry.realism_tables()`): every environment uses the same ones until a file is loaded or a type, a perception
block, a group or a tier list is replaced.

**Unfamiliar things are named alike.** An unfamiliar (novel) thing's names in outbound text are those of every type
it could be (`Realism.unfamiliar_names()`), so a domain's generic wording ("Hold the padlock") reads the same for every
twin (phase-1 close-out, REV finding 7).

**The gating rules** (`house_sim/tasks/perceive.py`; derivations in `house_sim/data/verify/derivations.json`):

* `perceive.index(env)` builds `(id, field) -> [Obs(t, step, level, shown, truth, source)]` from observations,
  grants, instrument readings and what a command answered beyond the record's fields (an inspector's percept, the result
  of a check or a test, a printed care label); views, people, rooms, the weather, notices and what residents told the
  robot.
* Reports (`perceive.report_gaps`): a reported value is supported by an observation at the field's tier before the
  report, within max(instrument precision, the predicate's tolerance), whose truth moved by at most the tolerance
  until the report (or at any time with `"as_of": "observed"`); a declared `derive` (count, sum, mean, min, max,
  argmin, argmax, diff, rate, duration, convert, any, all, none_found) needs every input perceived; a glance's bucket
  word founds no number; a never-tier fact only by being told.
* Acts (`perceive.act_gaps`): for an entity or set answer with a group, every successful effect, deposit or report
  naming a member needs the answer's `evidence` perceived first (for an entity answer: every other member's, by
  elimination); a branch answer's evidence must precede the first command of the branch diff set that is not a
  look, a move or a wait (perception, navigation and wait commands change nothing and gather the evidence; a geometric
  look's pan and tilt, a route's rooms and an approach's target differ by seed or branch). The mode and memory choices
  among them (`perceive.BRANCH_CHOICES`: privacy mode, quiet, speed, follow, climb on, dock, undock, stop, resume,
  snapshot, forget, remember) still decide a branch.
* Claims (`perceive.claim_founded`): state and issue claims need their evidence perceived; quantities a measure-tier
  observation or reading; `none_found` every thing in scope seen; location claims ("the box is in the hall") where the
  robot last perceived the subject -- an observation listing its location in or on the place, its own placement there
  (the act log's `placed`), a person or pet seen in that room -- and a negated one a sighting elsewhere or a look into
  the denied room after the last sighting in it (P2-S2 merge gate); uncertain claims are founded. A person telling the
  robot the same claim first founds it.
* Agent labels (`perceive.agent_labels`): `perceive:acted_unresolved:<e>`, `perceive:acted_unperceived:<e>.<field>`,
  `perceive:branch_unperceived:<branch>`, `perceive:report_unperceived:<n>`, `perceive:claim_unperceived:<n>`; none
  without realistic perception. For an agent a branch is also decided by any successful command that does what an
  effectful branch-diff command does (`act_gaps(..., agent=True)`: same effect kind, target and destination, or the
  thing put where the diff deposit puts it, whatever the verb); the reference keeps the exact diff-set rule.
* Being told (`Index.told`): only a person's own words found a never-tier fact -- heard messages and the answer
  fields of a person's reply (`REPLY_KEYS`), scoped to the thing asked about; the robot's own words, a stretch of
  `ECHO_WORDS` (3) or more of them quoted back, the candidates it offered and who answered (`by`) found nothing.
* Forks: `Realism.dump()` / `load()` carry the observation log and `track_moves`, so a run forked through
  `env.save` / `HouseEnv.load` is judged on the evidence perceived before the snapshot.

`tools/perception_audit.py` also flags hidden evaluation records and evaluator labels in any observation or message
(`record` rule), audits finished runs (`audit_run(env)`, used over battery runs) and runs a wording probe over the
unfamiliar twins.

**Schema 2 and 3 specs** declare no answers and no evidence, and their goal reads the end state. In an agent's episode
(realistic perception; `eval/run.py` `episode_end`) a run that reached the goal is judged by what the spec's own
reference looked at (`house_sim/tasks/evidence.py`), and a missing fact fails it with the same labels:

* A *look* is a command by which the reference learned something of a thing (an inspect, a read, a check, a
  measurement, a touch that moved nothing, a question about it to a person, a wait until something was so); a *commit*
  is a command that changes or asserts something (picking up, opening and unlocking only give access).
* A look decides a commit when its answer could have been another one and the commit would then not have been made:
  another thing of its kind was answered otherwise and not treated so (envelopes, soils, two burners); in another
  house or variant (seeds 0, 1, 2, 41, 97) the same look is answered otherwise and the reference acts otherwise (a
  care label, a feeding log), which includes another place when the author wrote the place (a `bind` op of the variant:
  the can that expires first in front); or the answer changed while the reference waited (milk that steams, rain that
  began). A look at something the act does not touch decides nothing by words that also differ between two houses where
  the reference does the same, except when only the order of their clauses does (the note names the cat first).
  The looks at the subject of a report always decide it, by the field it reports and what differs wherever that
  field does. A routine inspection that showed nothing different is asked of nobody.
* The robot perceived the fact when it had, before its last such act (the first of a repetition): the same field by
  any command, at a touch or closer for what the reference felt, read or measured; another check of the same thing;
  the inside of a thing it opened, for what an inspect of it showed; a person's words about it, or an answer to a
  question about it; the thing asked about seen close up; by elimination, the answers of the others when each was
  answered and treated in a way of its own; or a word of the thing seen on a close look that differs in every house
  where the reference acts otherwise (the fabric for the care label). A door that stands open is seen at a glance.
* Not asked of the robot: what the reference saw in a cup it had filled itself, when the robot used another cup or had
  put nothing into it yet; the fault the reference reported, of a robot that tried the thing and says that it works; and
  anything but leave, when it tried and saw: the act can be undone, it touched neither the thing that shows the outcome
  nor anything else in between, and that thing, which the reference looked at as well, answered otherwise in words after
  the act than before it (the glare on the screen, gone once that blind is down).
* A legacy report on something no field holds (a verdict, a cause, a weight in grams) rests on a close look at the
  thing or a command that tried it (not a glance, nor what the robot put into its own memory); a quantity on an
  instrument's reading or a number shown on the thing, within half the reported value's last digit; whose a thing is,
  on being told.

`--check` runs a legacy spec in its own perception mode, mostly oracle, which perceives everything. It applies this rule
to one kind of run only: a wrong plan that reaches the goal is carried out again as an agent's episode
(`verify.judged_wrong_plan`). The reference is not judged by it.

## Seeds, variants and printed text (review H5 / I1)

A spec's variant comes from `tasks/spec.py` `variant_index(catalog_id, seed, n)`: blocks of n consecutive seeds, each
rotated by a domain-separated SHA-256 of (catalog id, n, block), so every block holds every variant once (seeds 0, 1,
2 cover a 2- or 3-variant spec, as `seed % n` did) while nothing short of the whole seed predicts it. The printed street
address (`metadata.address`, which mail, packages and alarm dispatch print) is a domain-separated hash of the house's
structure (`generator.house_address`: its rooms and connections, which the robot sees for itself), never of the seed:
it adds nothing to a seed search and says nothing about the variant. (With `100 + seed % 900` and `seed % n`, one
envelope gave the hidden variant away, on the hidden test seeds too.)

## Physics (kernel v3.0)

* **Hidden thresholds.** `core.json`'s file-level `field_tiers` hide every physical threshold and simulation
  parameter (drop tolerances, crush and load ratings, hook and handle ratings, friction, heat, melting and shock
  limits, openings and mouths, nesting, absorption, flotation, drag, cushions, centre of mass, `two_handed`,
  `phys_exact`, `phys_creep_s`). A domain file sorted after `core.json` could re-expose one: `tools/physics_audit.py
  --data` lists every such override.
* **Consequences are public.** At a glance: `fell`, `tipped_over`, `toppled`, `shattered`, `collapsed_shelves`,
  `sagging`, `wobbly`, `in_motion`, `blown_away`, `torn`, `secured`, `tilt_deg`, `casters`, `wheeled`; on inspection:
  `damage` (all kinds), `broken`, `anchored`, `perforated`, `foot_material`, `pads`; read: `load_rating_text`. A slow
  drip (`dripping`) keeps the default inspect tier: it is noticed close up, and a kernel drip shows by its wet spot.
* **Feel and looks** (inspector `physics`): `feel` ("hard, rigid", "soft, flexible", ...) once the robot has touched
  the thing, unless a domain's inspector already gave its own, more specific feel (laundry's "damp" / "dry"); `looks`
  ("sturdy" / "flimsy") for a rated support on a close look (`inspect` with `where="closely"`), from its type's nominal
  rating class (never the per-instance threshold), unless a domain's inspector already gave its own `looks` (a
  fastener's "visibly tilted", a filter's state; phase 1). No numbers. The auditor holds both keys to the leak rule (no
  number, no hidden field name), not to the physics vocabulary, since domains write them too.
* **Sounds** (observer `physics.sounds`, channel `sounds`): `{"kind", "source_hint", "loudness"}` with words only;
  sounds in the robot's room name their `source` (a handle, or "something" when the robot does not perceive it).
* **Notes.** Physics consequence notes in action messages name ids only ("cup_1 fell and broke"), which realistic
  mode translates; they never carry numbers. `tools/perception_audit.py` checks both rules.

## Geometric camera (kernel v3.0)

```python
env = HouseEnv(config, task, seed, perception="realistic", camera="geometric")   # or "room" (default)
```

The mode comes from the CLI `--camera`, then `HouseEnv(camera=...)`, then the spec's `"camera"`, then
`camera.default_mode(perception)` ("room" until the D3 switch-over makes it "geometric" for realistic perception;
oracle verification stays in room mode). The geometry is `kernel/sight.py`, the runtime `kernel/camera.py`
(docs/KERNEL_API.md "v3.0 camera"); this section is what an observation contains.

**What is listed.** Only what a stationary frame taken this step at the robot's current eye framed (plus what it
holds): the step view of `camera.end_step` (motion frames feed the camera log, never the observation). In oracle mode a
thing is listed when it is detected at 17 px or more (the 50 % point) or seen as a depth shape; in realistic mode the
10-24 px band is a draw (below).

**Through a doorway** (camera phase 3). Frames see into the next room through an open doorway (or a closed glazed
door) of the robot's room. The observation lists only the robot's room, plus the controls beside its doorways in the
next room that it can reach from the threshold (a light switch by the door: room mode lists them whenever they are
reachable; here when a frame sees them through the doorway -- `look` at one aims through the doorway, and acting on
one turns the head to it). People and pets seen through a doorway are not in `obs.people` / `obs.pets`: they reach
the sightings, the watch of tracked agents and the privacy captures, and a domain channel (mechanisms'
`through_doorways`) through `camera.through_doorways`. A room privacy policy masks what the cameras see of that room
through a doorway; with the cameras off nothing is seen through one.

**View levels** (realistic, from the best current frame; TIER1_CAMERA 11.1):

| level | needs | the record |
|---|---|---|
| shape | the depth camera only (dark, or imaging off): 0.4 m and larger within 4 m | `label` "dark shape", `kind` "unknown", `size_class`, `location`, `pos` |
| detect | 10 px or more and light 0.05 | `label` "object", `kind` "unknown", `size_class`, `shape`, `location`, `relation`, `pos`/`spos`; `color` in light 0.15 when not backlit |
| recognize | 32 px and light 0.12, not in the sun's cone | the category word as `label` and `kind` (a look-alike its group identity, a novel thing "unfamiliar object"); the large-scale states of `RECOGNIZE_FIELDS` (open, lit, on fire, smoking, steaming, overflowing, leaking, flooded, tipped over, toppled, fallen, shattered, spilled, covered, posture, fell, collapsed shelves, in motion, blown away); a container's fill bucket from 48 px |
| identify | 64 px and light 0.2, not backlit or in the sun's cone | the full glance rendering of room mode |

Below identify the field set depends only on the level and the conditions, never on the type (an unresolved
look-alike keeps only `LOOKALIKE_FIELDS`), and what an inspection, reading or measurement taught the robot stays, as it
remembers it: a view that does not show a field tells neither its new value nor, by leaving it out, that it changed.
Inspect, read and measure tiers are unchanged: they need the grants of `inspect` / `read` / tools, which the camera's `inspect_check` / `read_check` gate (docs/ACTION_API.md).

**Detection band.** A thing 10-24 px across is detected with p = (px - 10) / 14 - 0.05 x max(0, siblings on its
support - 3), drawn once per viewpoint: a fixed draw keyed by (seed, thing, the robot's cell, the frame's 45-degree
heading sector, the camera). Repeated looks from one pose agree; stepping or turning re-rolls. A thing the robot
inspected (and has not seen move), or found by inspecting what holds it, is always detected; anything absent from every
current frame is absent (no new handle; what the robot knew is kept). `realism.missed()` follows the band.

**Per-target context.** Noise and bucket slips use the target's own conditions: light at the target, distance
(`dist` = range / 0.5 m), and m = the viewpoint terms (dirty lens, fast motion, steam or smoke) + 0.6 log2(128 / px)
below 128 px + 0.8 x occluded + 1.5 below light 0.3 (0.5 below 0.45) + glare (frame or sun 1.0, backlit 1.5). The
hour-of-day glare and cell-distance terms of room mode do not apply. Draws stay fixed per (thing, field, level).

**Per-field acuity.** A type (or an entity's own `_perception`) may say what view a glance field needs:
`"perception": {"acuity": {"crack": "inspect", "browning": "recognize"}}`. Defaults: `RECOGNIZE_FIELDS` at
recognize, every other glance field at identify. "inspect" acuity means a head view of 160 px in light 0.2 or the
wrist (a grant of the field keeps it).

**Face gating.** A field gated to a declared face (`view.faces`, `label_facing`, or a type's `"perception":
{"faces": {field: face}}`; `label_text`, `recipient`, `address`, `barcode`, `order_id` follow the label face) shows
only when a current frame saw that face; else what the robot remembers of it shows, if it ever read or examined it. Things without declared faces are never
gated. The geometric `read` follows the same rule: a type-mapped face the thing does not declare gates nothing (the
head reads such a field like wrap-around text), and neither camera reads an `"up"` face half covered by things
standing on it (a box stacked on a parcel's top label) until they are taken off. The geometric read grants the fields
it made out, field by field: it raises the thing's identity level only when it read the label of a read-resolved
look-alike (`Realism._read_identifies`, people K-READ-LEVEL). An inspect-resolved look-alike whose label it read
(navigation_robot's vacuum-mop tank rules) shows that print and stays unresolved until a close look; room mode's read
grants the whole record at the read level and so also resolves it. Intended (confirmed in the phase-1 close-out,
navigation_robot's question): both members of such a group read alike either way, and a head-camera read of a label
is not the close look an inspect-resolved group asks for.

**Tracked identity.** Knowledge entries gain `"ident": [level, placement signature]`: the best view level the thing
was seen at since it last moved (an inspection that still holds counts as identify). While it has not moved, a later,
coarser view keeps its identity fields (label, kind, look-alike candidates), never its condition. The engine updates
it once per step (`realism.note_step(view)` after `camera.end_step`, and at reset), so observations never depend on
how often `observe()` runs; `dump` / `load`, saves and replays keep it. Handles still follow true ids (an unseen swap
keeps the handle; docs/KNOWN_LIMITS.md).

**People and pets.** Identified people keep their ids and the cues of room mode. Those the camera saw but could not
identify (a depth shape with the cameras off, too far, too dim or hazy) are shapes `{"label": "person" | "animal",
"location", "pos", "view"}` keyed by a handle that lasts one sighting (a new sighting cannot be linked to the last);
naming any person (or pet, for an "animal") the view did not identify is refused then, present or not. In a dark room
the dark-spell rule applies as in room mode.

**The view.** Every listed record has a `view` (oracle: exact; realistic: `bearing_deg` and `elev_deg` to 5 degrees,
relative to the body heading, positive to the right; `dist` (within reach, near, mid, far, very far); `range_m` only
within the depth camera's 0.2-6 m for targets of 24 px or more, a fixed draw with sigma 0.01 + 0.005 d^2 to 0.1 m;
`px` to 2 significant figures; `occluded` in quarters; `via` head / wrist / depth / held; `light` as a word, none for
depth shapes). `view` and `inner_spos` record fields are never shown (a domain's own `view` word, outdoor_plants' roof
faces, keeps its tier).

**Apparent size** (review M1 / L2). `px` is the camera's pixels for the size the record shows -- its 5 cm size
estimate (a tape-measured size exactly) -- so `px x range_m / focal` gives back no more than `size_m` does. An
unresolved look-alike whose size comes from its type is seen at its group's apparent size (`Realism.apparent_view`):
its pixels are scaled by apparent / true size and its view level, detection band, noise term and fill threshold
follow from them, so members of different true size are listed, leveled and rendered alike (a size the instance was
given itself, or one the robot measured, is its own). What follows from the true shape -- where the thing is
(bearing, elevation, range), what occludes it, the lidar -- stays physical: members whose true sizes differ by a lot
remain a type-data issue for the registry's look-alike lint (review L4).

**Camera and lidar blocks.** `obs.camera` = `{"pose": {"cell", "facing_deg", "facing", "pan_deg", "tilt_deg",
"height_m"}, "frames", "glare", "light", "coverage", "tracking", "events"}`: the pose exactly (proprioception; its cell
mirrors `obs.robot.pos`), this step's frame count, sun glare, the light at the eye (realistic: a word), the current
room's floor coverage (realistic: 2 decimals), the agents the head tracks and the visual events seen this step
(realistic: bearings to 5 degrees, ids as handles or "something"). `obs.lidar` = `{"height_m", "sector_deg",
"ranges_m"}` (24 sectors, 0.25 m steps, null beyond 8 m), present while the depth sensors work. A dark shape has no hazard
kind (hot, wet, lying: a depth image does not show it); other grid hazards are
listed only on cells a frame of this step surveyed or with a detected source (realistic: after the band). An
un-inspected mirror looks like a doorway only while it is in frame. `camera_log` (coverage maps, looked-in containers,
peeks, sightings, captures, events) is world state for evaluators and never appears in observations.

**Connections.** The exits of the room are map: `id`, `to`, `kind`, `width_m`, `cell` and `door` are always listed. A
door's `open` is what its record in `visible_entities` shows in this observation; while the door is out of view (or too far
or dark to tell) the key is absent, which means unknown, not closed. The room camera always gives it.

**Tools.** `tools/perception_audit.py --camera geometric` adds the camera leak checks (no `_view` / `camera_log`
key; only detected things listed, each with a contract `view`; camera and lidar blocks within their contracts; no
camera data in room mode); `tools/fuzz.py --camera geometric` fuzzes oracle and realistic houses with the camera's
verbs and checks cross-process determinism; `tools/bench_systems.py --camera geometric` adds the observe cost.

## Proprioception and the robot's sensors (kernel v3.0 robot body)

The robot body (`kernel/body.py`; docs/KERNEL_API.md "v3.0 robot body") decides on every call what the robot can
sense; perception applies it in both perception modes and both camera modes (TIER1_INTEGRATION 1.3 and 1.12,
TIER1_EMBODIMENT 4.10 and 4.14).

**`obs.robot` and `obs.battery`** (`kernel/proprio.py`, built inside `perception.observe`).

* Oracle: the robot record exactly. Today's keys (`pos`, `posture`, `hands`, `battery`, `stopped`, `quiet`,
  `privacy_mode`, `speed_mode`, `standing_on`, `camera_clean`, `network`, `faults`, `fallen`, `docked`) plus every
  registered robot field that is present and not hidden: `power_state`, `standby`, `charging`, `battery_temp_c`,
  `arm_health`, `arms_ok`, `legs_health`, `sensors`, `fault_state` (latent faults marked `latent: true`, a debug view),
  the profile ratings, `facing_deg` in geometric mode, domain fields such as `dock_powered`. `obs.battery` is the true
  charge to 3 decimals.
* Realistic: what the robot's own sensors and battery management report.

| key | value |
|---|---|
| `battery` | the gauge as an integer % (half up); the top-level `obs.battery` equals it |
| `battery_state` | ok, low, reserve, critical or depleted |
| `runtime_min_est` | gauge x believed full energy / awake idle power with empty hands, floored to 5 min ("believed": nominal until a degraded pack is detected, so a weak pack shows as an optimistic estimate) |
| `range_m_est` | (gauge - reserve) x believed full energy / normal walking cost with empty hands, floored to 50 m. Neither estimate follows the carried load: an estimate that moved with what the robot holds would weigh it to about 0.2 kg, finer than the touch tier's mass bucket (the robot is not a scale) |
| `battery_temp` | cold (< 5 C), normal, warm (> 40 C), hot (> 55 C) |
| `camera` | clear (clarity 0.85 and above), smudged, dirty, obscured (below 0.4), or off while imaging is off |
| `hearing` | full, addressed or off |
| `network` | connected or offline |
| `arms` / `legs` | per hand ok, weak (once detected) or failed / ok, weak or failed |
| `load` | per hand, joint effort relative to that hand's believed capacity: none, light, moderate, heavy, at_limit (not a scale) |
| `grip` | per hand ok, or slipping once a slip happened |
| `hand_soil` | per hand clean, soiled or slippery |
| `faults` | detected faults and the robot's own fault-log entries (its notes, its falls, legacy domain entries): `{"kind", "part", "time_s", "logged"}`, the clock in whole seconds |
| `pos` | the cell, or None while the robot is unlocalized (the room stays known); in geometric mode `obs.camera.pose.cell` mirrors it |
| every other registered exact field | as it is: `posture`, `hands` (handles), `power_state`, `standby`, `charging`, `docked`, `localized`, `speed_mode`, `quiet`, `privacy_mode`, `headlamp_on`, `standing_on`, `fallen`, `facing_deg`, the nominal ratings ... |

Never shown: `battery_health`, `battery_min_pct`, `energy_wh_*`, `body_log`, `lens_scratch`, the raw `arm_health`,
`legs_health`, `sensors` and `fault_state`, hand-soil amounts, `water_exposure_s`, `profile_overrides`, underscore
fields, latent faults, and any robot field nobody registered (`body.register_robot_field`). Domains add channels with
`@hook("proprio") fn(state, out, realistic)`, respecting the tiers. Without the `"proprioception"` sensor `obs.robot`
keeps only `pos`, `posture` and `hands`. navigation_robot's `obs.nav` keeps the same tiers: the gauge, the lens word,
the link state.

**The battery is no scale** (review L3; closed in phase 1, INT). Idle, standby and walking power used to include
`hold_per_kg` times the exact held mass, so the time the gauge took to drop -- and the energy a full recharge took --
weighed what the robot held (1.30 and 2.71 kg recovered while touch said "medium" for both); no readout change can
hide such a drain. Hold power and the walking work's load term now follow each hand's `load` word
(`proprio.felt_load_kg`: the middle of the word's band of the hand's believed capacity, the capacity itself for
`at_limit`; `body.felt_load_kg`), so two loads the robot feels alike drain the pack alike; physics (stairs, floors,
the hold safety net) keeps the exact mass (`motion` records carry `load_kg` and the energy's `energy_kg`). P-approx:
the power is at most 17.5 % of a hand's capacity times `hold_per_kg` off. `tests/test_leaks_review.py`
BatteryScaleTests checks waits and walks.

**Sensor gates.**

| robot state | what the observation and the actions' visibility checks do |
|---|---|
| imaging off: privacy mode, `camera_on: false`, a failed camera, a room `privacy_policy` naming the room under `camera_off` (`when` "always", or "occupied" while a person is there) | the depth camera alone. Room mode applies the darkness rule to the whole room: things of 0.4 m and up are `"dark shape"` records, smaller ones are not listed, people and pets are shapes keyed per dark spell in realistic mode (naming one by id is refused: "With the cameras off it is too dark to tell who is who: address the shape you see"), no grid hazards, no weather through a window. What the robot holds stays visible; the room's map fixtures (non-portable furniture and fixtures standing in it, its doors) stay targetable by actions without being listed. `look`, `inspect`, `read` and `peek` are refused ("Cameras are off; turn privacy mode off to look closely", or "Camera fault: request help" for a failed camera: docs/ACTION_API.md "Robot body"). The geometric camera lists IR depth shapes (TIER1_CAMERA 9.3) and keeps the lidar |
| powered down | only what the robot holds or wears is visible or targetable; no people, pets, hazards, weather, sounds, messages, lidar or observer channels, nor the room's light, air temperature and humidity or the daylight. The map (room, exits, connections, blocked cells) and `obs.robot` stay; every action but `wait` is refused |
| hearing "addressed": privacy mode, a `mic_off` policy | `obs.messages` keeps only speech addressed to the robot (`to == "robot"`, or marked `addressed_robot`); non-speech sounds stay, in `obs.sounds` and as notices (glass breaking, a crash, an alarm: the notice bus drops only speech to others); `listen` returns only that speech and the notices as perceived, and `ask` still works (an answer is addressed speech) |
| hearing "none": `mic_on: false`, a failed microphone, powered down | `obs.messages` is empty and every sounds channel is dropped (`sounds`, `mechanism_sounds`, a channel's own `sounds` list); `listen` and `ask` are refused ("Microphone is off" / "Microphone fault: request help") |
| a dirty or scratched lens | clarity = `camera_clean` capped by 1 - `lens_scratch` (`body.clarity`, the `sensors_view` clarity): below 0.4 small things (< 8 cm) and text are not seen in room mode, and realism's lens noise term uses it |

`obs.dark` is true whenever the cameras give no colour view of the room: a dark room without a robot light, or imaging
off (`obs.robot.camera` says which). Observers key their visual percepts on it.

**Tools.** `tools/perception_audit.py` checks every realistic observation for the robot leak kind `robot`: only
registered non-hidden fields and the proprioception keys in `obs.robot`, an integer battery equal to `obs.battery`, no
position while unlocalized, no latent fault anywhere (by its id) or in `obs.robot.faults`, no hidden-tier robot field
in an observer channel, and the sensor gates above. `--battery PCT --faults random` (also on `tools/fuzz.py`) starts
the houses with an almost flat pack and random robot faults, so powered-down, deaf, blind and faulty robots are
audited and fuzzed too.

## People, requests and memory (kernel v3.1)

docs/DIALOGUE.md is the reference; what perception does for it (TIER1_SWEEP 7, 10.2, 17; TIER1_INTEGRATION 1.12):

* **What the robot perceived.** `perception.perceived_ids(env)` (`Perception.perceived_ids`) is the set of ids
  `observe()` renders as themselves, cached per step: room camera -- the visible things observe lists (dark shapes
  included; small map fixtures while the cameras are off are not), with realistic perception minus the small things
  missed from this viewpoint (and what they hold) and un-inspected mirrors (they show as openings), plus the people
  and pets of the room (none while powered down; with realistic perception none in the dark, where they are shapes);
  geometric camera -- the step view's detections (realistic: after the detection band; people and pets only when
  identified). The engine updates the robot's Mind from it once per step (after `realism.commit_grants`,
  `camera.end_step` and `realism.note_step`), so beliefs are the same whether or not the agent observes, and with
  realistic perception every perceived thing's handle is issued then.
* **Memory messages keep issued handles.** The messages of `recall`, `diff` and `snapshot` name every thing whose
  handle was issued before (perceived this episode or known from prior knowledge), in view or not; anything never
  perceived stays "something"; times read whole seconds. Every other message keeps the rule of "Messages" above. At
  reset the handles of every id in prior beliefs, prior snapshots and memory values are issued.
* **Answers** (`ask`) are messages like any other: an entity id in a person's answer becomes a handle only when the
  robot sees the thing now or named it; people speak in descriptions (`refers_to`, clarify `options`), never handles.
  Report replies never say whether a report is right; an unknown word's suggestions are the same for every member of
  a look-alike group.
* **obs.request** (episodes with requests only) is the current request with `from` as the robot can tell it: the
  person in person (a household member, or a visitor it knows), the dark-spell shape handle while its view of them is
  dark, "unfamiliar person" for a visitor it does not know, the contact on the phone or app ("unknown caller" for a
  stranger), "note" with the note's handle; decided the first time it is shown and saved with realism. A relayed
  request is said by the relayer (`from`, decided for the relayer) and `claims_from` names who the relayer says it
  comes from; `room` is shown only for a request spoken where the robot is (in person, overheard, intercom), never for
  a phone, app, text or note request. The request's own speech in `obs.messages` names its speaker by the same
  decision.
  `obs.instruction` is the request's text. In a multi-phase episode the current request is the active phase's (between
  phases, the phase that ended last); a phase that came without a request shows no `obs.request` and its own
  instruction (`perception.current_request`, the record `env.request()` returns too).
* **obs.notices** (when there are any) lists the notices stored during the current step -- only perceived notices are
  stored (the notice bus, kernel/timeline.py) -- translated like a channel (a source the robot has no handle for is
  "something"), with times in whole seconds; none while powered down. After `env.phase_done()` (which counts no step)
  only the notices perceived since it was called (the next phase's request among them, as `addressed`).
* **obs.weather** never shows the weather process's bookkeeping (`process`, `override_until_s`).
* **Waits and standing orders** (kernel/timeline.py, TIME-EVAL) end or fire only on what the robot perceives now, per
  referenced id: a thing's glance field while it is seen (not a dark shape; geometric: in the head camera's view at
  the level the field needs), a person's location or posture while the robot can tell who it is (realistic: lit room;
  geometric: identified in the view), "someone comes in / leaves" (a location compared with the robot's room) while
  it watches its room, an alarm by its sound, the weather by the weather rule (never its bookkeeping; through a window
  without the network only the condition word); a condition the robot cannot observe now is refused when issued.
  Notices name their source only when the robot perceives it. With realistic perception every atom is judged on what
  the robot perceives, never on the true value (review H6 / L1): a thing's field as the observation renders it now
  (`realism.shown_entity`: `wetness` "looks dry" / "wet", `level` "half", an unresolved look-alike's group values;
  a status app's or an audible status's glance rendering), so `{"op": "eq", "value": "half"}` ends a wait and
  `{"op": "startswith", "value": "0.4"}` never does; a field the rendering does not show cannot be watched; a
  person's posture as shown (asleep and lying awake are both "lying"), a pet's ("resting" for asleep, lying or
  resting); an alarm known only by its sound reads "alarm" while it sounds (a test sounds the same) and "quiet"
  otherwise. A condition that holds ends the wait at once whatever the true state, so no wait, standing order or
  guard is a yes/no question about hidden state. Oracle perception compares the true values as before.

`tools/perception_audit.py` exercises canonical questions, typed reports, recall, snapshot and diff on its walk (its
houses run with the notice bus on and half its waits listen with `interrupt_on`) and checks them (leak kind `people`):
no handle in clarify options or `refers_to`; no handle in a memory message that was neither issued before the step nor
of a thing in view; report suggestions for an unresolved thing equal to the generic list; no notice while powered down,
no audio notice while the robot hears nothing, no notice source handle that was never issued; no request naming a person
who is a shape in the dark. Since the stage-C fix its houses also carry a request with a hidden target, prior knowledge
of look-alikes seen at a glance and dark rooms with people, and it checks that an answer's `about` is the agent's own
argument (never the request's target), that a recalled label is never the true name of a thing the robot cannot tell
apart unless an observation showed it, that a person's id typed in the dark never comes back as a shape handle, and that
no wait(until) is accepted on a thing not in view, on a dark shape's field or on a person in the dark.

## Not modeled

No images or depth maps, no learned recognition errors beyond the declared look-alike groups, no smell/taste
chemistry beyond the domains' symbolic channels. Room mode has no camera field of view or line-of-sight occlusion
inside a room (only containment, concealment, darkness and the small-object model); the geometric camera's own
approximations (box-shaped occluders on the 0.5 m grid, scalar light, the next room seen only through an open doorway,
no mirrors) are in docs/KNOWN_LIMITS.md.

Note: an unresolved look-alike shows the group's `kind` (group spec `"kind"`, default the group name) and only the
fields every member shows (`LOOKALIKE_FIELDS`), sorted, so neither a member's category nor its field set or field
order can identify it.
