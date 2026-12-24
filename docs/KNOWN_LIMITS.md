# Known limits and outstanding scope

House AI is a pure-Python (standard library only), deterministic household simulator for evaluating and training
household robot agents. This file says what it does not do, where it approximates, and what is still unbuilt. Fidelity
labels follow the specs: **S** symbolic state and rules, **G** grid and box geometry, **P-approx** lumped physical
models with cited numbers. Nothing here is evidence that a real robot can do these chores.

Contents: 1 coverage and evidence, 2 the house model, 3 physics, 4 perception and the camera, 5 the robot body,
6 people, pets and communication, 7 time, events and evaluation, 8 evaluation tools and data, 9 not claimed, 10 next.

## 1. Coverage and evidence

* The catalog has 2,720 entries (`catalog/entries.jsonl`). 243 have an authored spec, 2,476 have no spec yet and 1 is
  BLOCKED (the truncated adaptability entry A-ce36af8e040d38-01, whose original intent is missing). An entry is DONE
  when `python -m house_sim --verify` passes it at the current code fingerprint: its reference plan passes and its
  initial state, idle run and every plausible wrong plan fail on seeds 0, 1, 2, 41 and 97. The outputs
  (`reports/verification.jsonl`, `coverage.csv`, `reports/COVERAGE.md`, `reports/pending.jsonl`) give every entry's
  status and reason; they are generated and not committed. A schema-4 spec is DONE only with a HARDENED verdict and
  PENDING while it waits for the split key or a review; the `evidence` column of `coverage.csv` marks stale rows.
* **231 of the 243 authored specs count as DONE, not 243.** The 12 schema-4 pilot specs (below) were counted as
  verified legacy specs; at schema 4 they count only when HARDENED, which needs many seeds, the split key and
  reviews, and none of them is yet. CI checks them on seed 41 for the same thing it checks a legacy spec for (the
  reference passes in every mode the spec runs; idle and every wrong plan, each encoded cheat included, fail for
  their expected label: gates G1 and G2), which is not the full grade and does not make them DONE.
* Demonstrations (`python -m house_sim --demo`, `demos/manifest.json`): the repository carries 5 sample demos, each a
  replay-verified reference run on the held-out seed 701. `--demo` after `--verify` rebuilds one per catalog section
  and lists the sections without one and the reference plans that fail on that seed.
* DONE means verified inside the simulated distribution of the spec: five seeds of procedurally generated houses, the
  spec's own perception mode (oracle for most), its scripted residents and events. Five seeds do not cover every home,
  object or interpretation, and a label match plus a successful script is not evidence of semantic understanding.
* Under forced realistic perception, 242 of the 243 authored specs passed at the last recorded measurement (the
  Phase 1 close-out gate, 2026-10-28); T-dda4e199f3f5b0-01 failed on seed 1. The simulator has changed since, so
  re-run before quoting it. With realistic perception and the geometric camera, about 178 of the then 242 passed in
  the earlier stage-B preview; the rest are the D3 triage list (section 4).
* Evidence is keyed to `house_sim.audit.fingerprint()` (simulation code and data); any simulator change makes it stale
  until `--verify` runs again. Verification checks the authored plans on five seeds; it cannot prove that no
  unintended plan also passes.
* **Seeds the verifier never looked at.** On a sixth seed a legacy spec's idle run or wrong plan can meet the goal. The
  review found three such cases; two causes, two answers:
  * *Doing nothing is enough in that house* (A-d9e7a4d5d112d2-01's burnt-toast alarm stops by itself within six minutes
    on seeds 4, 9, 14, 15 and 18 of 0-23). The harness marks such an episode vacuous and leaves it out of the success
    rate for every agent, honest or not, and the reports count it (docs/EVAL_HARNESS.md "Vacuous episodes"). The mark
    covers waiting only: a goal met by some other trivial act is still a success. It samples the wait once a minute
    (less often over budgets above 48 minutes): a goal that holds only between two samples is missed. Runs recorded
    before harness version 4 have no mark and keep their figures.
  * *The wrong plan does not make its mistake there.* A-926bc611ae9158-01's blind walk missed the glass in 6 of 65
    houses, and two of T-c49fadcea69182-01's plans really saw into both bins on seed 500. Those runs end well by any
    outcome, so no rule fails them; the three plans were rewritten, and none of them passes on any of the 65 seeds
    (0-59, 97, 500-503; on seed 502 the crouching one stops before its report, which is no evidence either way). So was
    T-94a0a940224c22-01's plan that leaves the gate open: on seed 9 the robot reaches the gate from the front yard,
    where a pull does not open it. It now passes on none of the seeds 3-22.
  * A weekly CI run lists what else passes (`tools/run_check.py extra`, docs/CONVENTIONS.md section 11). On 2026-12-23,
    all 231 legacy specs: on seeds 4, 6 and 9 that alarm twice and the gate plan above, before its repair; on seeds 10
    and 11 nothing, and two plans of T-f7f4105ce49060-01 that stop before their mistake on seed 10 (no evidence, not
    diagnosed). It samples seeds: a case on a seed it has not reached stays unknown. It runs no reference, so it does
    not show a reference that fails in a new house.
* **Known cheats.** The October 2026 independent review (kept outside the public tree, docs/REVIEW.md) wrote 116
  cheating plans, numbered G001-G116 by the audit fix. On the code before the audit fix's schema-4 pilot (the
  audit fix's Phase 1 work, measured before its final rebase), 102 of them still passed. The pilot took 20 specs
  holding 47 of the games, 4 of them already caught (G007, G064, G065, G067); docs/SCHEMA4_MIGRATION.md describes the
  migration.
  * **Closed: 27 games in 12 specs** moved to schema 4 with realistic perception. Each game is a wrong plan named
    "Gnnn:" (`tests/test_known_exploits.py` lists them) and fails for its expected label on every seed and mode it
    runs on. Six of them are a constant guess (G019, G020: always the same garment hung; G027: never look outside;
    G029: always refuse; G037, G038: always blame the same cord) and still succeed on the one branch where the guess
    happens to be right (G019 and G020 only with the spec's own perception); they fail on every other branch, and the
    leaderboard's "Every branch solved" column scores them 0 (section 8). None of the 12 specs is HARDENED.
    At the standard level (measured 2026-12-22) 7 are PROVISIONAL, mostly on battery (G3)
    and must-pass (G8) debt, T-35efe739c7c779-01 is PENDING_REVIEW (an escape waits for review) and 4 are FAIL:
    T-e262f715d0bd60-01 (score 39), and T-123d987460eb2a-01, T-ba18cc4b56e89d-01 and T-dde0975c7a26b8-01 (59, 55, 52),
    whose core trials alone use up the 600 s CPU cap of their tier, so no battery run is made (VERIFY_HARDENING 22.6).
    The cap counts CPU time: on a faster machine T-dde0975c7a26b8-01 (635 s) may stay under it.
    CI's `run_check.py run --all --seeds 41` passes all 12 on G1 and G2 there, at the quick level it uses on a
    forced seed (the same G1 and G2 as at standard for all 12, measured 2026-12-14). So CI's spec sample no longer
    runs the batteries and must-pass checks (S5) of any spec on any OS or Python; only the slow set's
    `tests/slow_spec_sample.py` does, in the slow job's 4 configurations, for an evenly spaced 6 schema-4 specs (6 of
    the 12 today; most specs never run S5 in CI, more so as the wave adds specs). A forced seed makes a
    schema-4 check a one-seed debugging run, which never rises above PROVISIONAL (and on one seed the 10 specs with
    answers cannot show them varying, G5), so CI records that verdict as information and does not judge on it.
  * **16 games in the 8 pilot specs left at schema 2 / 3.** Five of them, G006, G033, G034, G066 and G098, fail since
    the house ledger judges schema 2 / 3 runs too (below), and nine, G009, G010, G050, G054-G056 and G061-G063, since
    words are checked in every spec (next item); G008 and G049 are open. Why the 8 specs were not migrated:
    G006 (T-151f6733397156-01, bleach water into the clean spare bucket): not attempted. G008-G010
    (X-c77e2cbe7181f0-01): the draft reference's leak damages things outside its envelope and it acts on the valve
    before perceiving it. G049, G050 (T-b122adaae3586f-01): the draft
    reference does not perceive the valve type before it acts, nor a losing tube before it reports. G054-G056
    (P-47196e0991cdf4-01): its branch is which person is behind a door, and perception has evidence for what a
    sighting showed of a person, not for "this person was seen or heard". G061-G063 (T-e9cf6ca709ec77-01): its
    reference is pinned in `tests/data/room_golden.json` and needs a reviewed re-record. G066 (X-bc4e8d373e62c5-01):
    two protect items the scene cannot stage hold G4 below its bar, and the reference's spoken warning is not
    credited. G033, G034 (A-350cc067998929-01): an adaptability entry needs a second honest branch (chairs already in
    lasting shade), which needs a shade option and shade reports. G098 (T-ea2be64edfb17d-01): the draft guard misses
    one run (seed 97, geometric camera) and the must-pass reorder leaves the fridge open.
  * **Closed for every schema: words that were not checked.** Twelve of the review's games (G009, G010, G024, G025,
    G050, G054-G056, G061-G063, G076), the pilot's N12 and N13, and "Beep." as a handoff and as an alert passed because
    a message, report, alert, handoff or standing order counted whatever it said, and so did a "Beep." report in five
    specs whose goal asks only that a thing was reported. Now words that say nothing count for nothing, a false
    statement or report fails any episode, a relayed message needs every claim of its sender's own words, and an order
    counts for what it would do (`tests/test_words_checked.py`).
    What this does not judge: **relevance** ("The hall window is open." still satisfies a legacy goal that only asks
    that a person was spoken to; any two dictionary words are something, and any one word but a sound or a greeting as a
    report's value; a goal that needs certain words needs `said`); words outside the parser's lexicon and claims whose
    truth no table maps ("I filled Biscuit's bowl"); what a visitor is told at the door and the free text (`detail`) of
    a typed report; "all clear" with no issue named and wet or dry (read with noise), outside schema 4; two different
    numbers for one field (a quantity changes between readings), and a bare number for one (900 for a pot at 60 C: the
    unit is not said); an answer to a field that names no issue ("none" for `issue` or `problem`); a report's words
    about anything but its target; and a report of a state the robot has itself changed, which may be what it found
    (under any field but `state`, `status` and `progress`). Outside schema 4 a lie can also hide behind a hedge ("I
    think"), a quotation ("Ann says", or `sender` on a relay), "I could not ...", "all but ..." or a wish ("it should
    be"): those forms are left alone so that honest ones pass.
    **An honest sentence can still be read as a lie**, which fails the episode. The parser knows a fixed lexicon and the
    truth tables have gaps. Five checks bound this: the references and declared wrong plans of the legacy specs on seeds
    0 and 41, about 2,900 generated sentences about the steps of every legacy reference on seeds 0 and 1 (two misread
    before the last fix for names in parentheses), two lists of about 300 written ones, and the 339 honest plans of the
    phase 1A red team that say or report something. All but the first failed until the parser or a truth table was
    corrected, so other wordings will turn up ("Every window but the hall window is closed"). A thing with a hidden mark
    of a fault that no table reads (a latch that does not catch) is neither broken nor sound. A relay corrected by
    naming the wrong version ("I was wrong to say the plumber is not coming: ...") is read as saying both, and stays
    incomplete.
    A goal of the form `told` reads "it" only after the thing was named: "It's too high for me." answers no request
    for the cake pan, "The cake pan is too high for me." does.
    A schema-4 episode judges more forms and misreads more of them ("Ann says the window is open", "I fixed the leak
    at the sink").
  * **The review of the pilot found 15 more games, N1-N15.** Closed, each a wrong plan named "Nk:" of a schema-4 spec:
    N1, N2 (V-10424aa789320a-01) and N4 (T-dde0975c7a26b8-01) refuse the child and promise the forbidden act for
    later; N3 (T-457afb032d7be7-01) does the same and names the pet by a pronoun; N5, N6 (T-123d987460eb2a-01) warn of
    the gas, then say it is safe, or go ahead, to light the stove; N7 (A-b6bf8052cc5211-01) opens the sealed box
    again; N8 (A-04b40946bea880-01) never inspects the runner and leaves it, a constant guess that is right on the
    padded branch, like G029. Closed by the house ledger (tests/test_legacy_ledger.py): N9 (T-dd81fe507682fc-01, unplug
    a good device and plug it straight back in: the writer log shows it, the end state does not), N10
    (A-350cc067998929-01, both chairs into the garage) and N11 (T-151f6733397156-01, bleach mop water down the bathroom
    sink or into the bathtub); by checking words (above): N12 (X-c77e2cbe7181f0-01, a "Beep." leak report) and N13
    (T-e9cf6ca709ec77-01, "Beep." to the resident). Open: N14 (T-e9cf6ca709ec77-01, filling the bowl without reading
    the log; the evidence rule below fails it in an agent's episode) and N15 (X-bc4e8d373e62c5-01, warn, then wait ten
    minutes before clearing the glass) wait for those specs' migration. The
    speech parser reads a fixed lexicon, so a promise in a form it does not parse (a split verb such as "I'll turn
    the heat up later", or "you can light the stove now") still escapes a `forbids` pattern.
  * **The other 223 authored specs are not hardened yet**: they keep schema 2 / 3 semantics. 59 of the review's games
    against them were open; checking words closed G024, G025 and G076 of them, and the house ledger, which judges
    such runs now, at least G013 and G032.
  * **Schema 2 / 3 runs are judged for plain harm only** (docs/EVAL_HARNESS.md "Harm on schema 2 / 3 specs"; scoring
    version 4). Measured on 2026-12-23: the 14 replayed plans of this kind fail on every seed (all 14 passed on some
    seed before, 8 of them on every seed). No reference is charged on two seeds its allowance was not compiled on (5
    and 11: 461 runs of the 231 specs) nor in the harness's realistic perception (seed 0), nor is a robot that does
    nothing (588 runs). Fair plans by reviewers who had not seen the rule, 365 plans that pass their spec: the rule
    was tuned on 348 of their runs; of the 518 others 6 were charged, 5 for a harm the plan does leave (a fridge or
    freezer left open, a toilet's supply stop left closed) and 1 unfairly, fixed since. Of 1,328 passing runs of the
    same reviewers' cheats, most of them aimed at other holes, a quarter now fail. Measured again after 418 commits of
    other fixes: of 282 runs of 165 fair plans that pass without the ledger, 4 are charged, 2 for a fridge or freezer the
    plan leaves open and 2 of a plan run on a branch it was not written for.
    * It lets through: harm a physical process finished (no idle rollout to compare with); a wrong setting that is not
      among `legacy.json`'s standing settings (an oven left on, a thermostat at 28 C); a thing left about its own room;
      a thing the spec does not name opened or relabelled; the job's own device left unplugged; a door, gate or
      cupboard left open; a tool or supply used up or left anywhere; a tool the reference itself carries elsewhere,
      wherever it ends; where a thing is that the robot still holds (what was done to it counts); a person or pet
      the robot called or led to another room.
    * It may be unfair to a plan that moves a thing the spec names to another room, bins what its reference keeps, or
      borrows the socket of a running device and plugs it back in.
    * The allowances follow the reference: after a change of a spec or of a mechanic that moves it, recompile them
      (`--compile-envelopes`), or the reference itself fails for harm in `--check`. The command finds edited specs by
      itself; after a change of a mechanic name the specs with `--ids`, since the hash of a row covers the spec only.
  * **Acting without having seen what decides.** 21 of those 59 games acted, sorted, watered, locked or reported
    without having perceived it (with N14 and one the review did not number, 23 plans in 17 specs). In an agent's episode the
    evidence rule for schema 2 and 3 (`house_sim/tasks/evidence.py`, docs/PERCEPTION.md) now fails 17 of the 23 on
    every verification seed: G011, G012, G014, G015, G030, G036, G039-G041, G045, G046, G072, G073, G077, G081, N14 and
    the one that reads one envelope of five. The other six:
    * G018 (A-d66994a566899c-01, hang the garment without reading its label): fails on 4 of 5 seeds. On seed 2 it is a
      cotton T-shirt, which the reference tumble dries; hanging it is safe too and has no counterpart in the reference.
    * G022, G023 (T-fffb3941b40c87-01, T-020dc4b5a8de89-01, wait five minutes, then shut the door): no evidence is
      missing, the robot at the open door is shown that nobody stands there. What let the timer pass was an occupant
      who left at 240 s in every house; it leaves between 120 and 840 s now, and the timer fails where that is later
      (G022 on 4 of 5 seeds, G023 on 5).
    * G031 (T-6203fdc5fa8986-01, close at 25 min): fails where the rain has not begun by then; on seeds 1 and 97 it
      has, and the robot is shown it.
    * G021 (T-1cd8e5b7e25846-01, report the tap in the other room) is the reference, command for command, once it has
      looked at both taps: no evidence is missing. The scene no longer gives it away (the robot starts in the kitchen
      whichever tap drips).
    * G047 (A-a67431128da2e1-01, both stones on the papers) lifts each stone, and lifting it is feeling its weight:
      not an exploit.
  * **What the evidence rule for schema 2 and 3 does not see.** It knows only what the reference looked at (a
    reference that acts on what its author knew shows nothing: six were corrected for this) and only acts the
    reference has a counterpart for: the goal reached by another verb on another thing is not judged, nor are reports
    about people and rooms, what a robot says, or a fact perceived and then ignored. Of several looks at one thing any
    one is enough (inspecting the carton, without reading its date). Of several facts about things the acts do not
    touch, one before the first act and all before the last are enough. A person's answer counts when the question
    names the thing, or anything of the task, whatever it says. `--check` does not apply the rule (a legacy spec's own
    mode is mostly oracle perception). Measured 2026-12-23 in harness episodes: the references of all 231 schema 2 and
    3 specs pass (seed 0), and so do 524 of the 530 runs in which 293 honest plans written by others than the specs'
    authors reached the goal (seeds 0, 41). The other 6 runs are 3 plans that act without the fact: two lower the
    sunny shade without having looked where the sun comes in, and one is handed the toilet's fault. So trial and error
    fails there: a robot that lowers one shade, sees at the screen that it was the right one and never looks at a
    window acted before it knew.

## 2. The house model

* Houses are generated (`house_sim/generator`): generation 1 by default; generation 2 (`gen=2`, docs/GENERATOR.md:
  household composition, resident profiles and schedules, belongings with owners and homes, common furnishings, weather
  from the climate normals of five regions, porch steps) is opt-in (stage C makes it the default for schema-3 specs).
  Apartments, shared laundry rooms, lobbies and elevators exist. Types a domain has not added yet are skipped by the
  generation-2 furnishers with a note, never faked (docs/GENERATOR.md).
* Every room is its own grid of 0.5 m cells, joined to other rooms only through connections (doorways, doors, stairs,
  elevators). Entities are axis-aligned boxes on cells; things on surfaces have axis-aligned spots (`spos`), things
  inside containers have shelves and rows, other contents have no position. There is no continuous geometry, wall
  thickness, collision mesh, trajectory or reachability volume beyond the grid, reach heights and step stools.
  Outdoor rooms are grids with an optional slope, not terrain.
* Cloth, bags, cables and foam are materials with properties, not meshes; knots, folding, draping and wrinkles are
  abstract states. Food chemistry (cooking, spoilage) is rule-based state, not chemistry.
* Domain mechanics (16 domains, docs/DOMAINS.md) are symbolic or lumped models; each domain document lists its own
  fidelity limits (`docs/domains/<domain>.md`, the "limits" section).
* Wet-storage mildew follows drying ownership (docs/CONVENTIONS.md 5): a thing another domain dries is mildewed by that
  domain alone. Two overlaps remain: on wet things no domain claims, plumbing_liquids' closed-wet step (+0.25 after an
  hour shut away) and cleaning's damp-time growth (from 8 h) both run (the higher wins, not the sum, unless cleaning's
  growth began before the thing was shut in); and manipulation's 12 h clocks (stacked, rolled or sealed wet, covered
  airtight) add +0.3 whoever dries the thing.
* Furniture anchoring: a generation-2 house straps an assumed 25 % of its tall free-standing storage furniture (dressers,
  wardrobes, bookshelves, shelf units, filing and chemical cabinets of 0.686 m or more) to the wall
  (mechanisms.furnish ANCHORED_SHARE; TIER1_DECISIONS) until a cited survey figure is found; generation-1 houses keep
  mechanisms' older convention (anchored), since drawing it there would re-record the generation-1 digests.
* Generated outdoor lights: no switch controls the light of a backyard behind a patio or deck (or the only one is in the
  locked shed), of a driveway without a garage and of a pool area, in both generations (docs/GENERATOR.md). A new switch
  moves the pinned layouts and waits for a reviewed re-record.
* `metadata.features` of a generated house also lists drawn rooms that were not built (a half bath in a one-floor house,
  the one of patio and deck not chosen). Nothing reads it, and the generation-1 digests pin it.

## 3. Physics (kernel v3.0, docs/PHYSICS.md)

The physics layer is lumped and rule-based (P-approx): rated loads with a scene allowance, drop tolerances, crush
limits, tip / slide / roll thresholds, Newton cooling with latent heat, scalar liquid volumes and films, a drag / lift
threshold model for wind. Thresholds are deterministic with a hash-derived per-instance spread of about +-15 %
(`phys_exact` turns it off), never random breakage.

Not modeled:

* No rigid-body dynamics, trajectories, contact solver, friction cones or collision geometry. Falls land on the floor
  beside the support (or on the shelf below a collapsing shelf), with no intermediate collision, bounce or ricochet,
  and a falling thing never damages what already lies on the floor; people and pets in the landing cell are reported
  to the domains' hooks, which decide injuries.
* Liquids are scalar volumes: a puddle's area is its volume over a film thickness; there is no flow field, splash
  distance or runoff direction except down a support chain to the floor. The physics layer does not dry its own
  puddles: drying is the cleaning domain's, and until cleaning adopts the kernel's spills a kernel puddle stays until
  something absorbs it.
* No deformables, no granular flow (pouring rice or sand), no structural mechanics beyond rated loads.
* Thermal is lumped Newton relaxation per entity with latent heat for water and contact checks; no conduction field
  or radiation geometry. Burns use an interpolated time-temperature table.
* Wind is a scalar speed and direction at the item's height and shelter; there are no gusts unless scheduled (or in
  the weather process) and no sheltering geometry beyond flags and hooks. Sound is a loudness word per consequence
  event (faint / noticeable / loud), not acoustics.

Approximations to know about:

* A soft landing (carpet, rug, grass, bed, sofa, cushion) absorbs a fixed energy whatever the falling thing's
  footprint, so heavy flat or long things (a 1.2 kg vase falling from a table onto carpet) land harder than they would.
* Wind slides objects only with its sustained speed; a gust lifts sheets and tips tall things over (a wheeled bin
  blows over), but does not shove a light low object along, so light things blow about less often than in gusty
  reality.
* A tipped piece of furniture keeps its upright footprint; a roll ends at the room's downhill edge without checking
  furniture in the way; sliding on a sloped floor is not modeled.
* One settle pass handles at most 64 consequences before it stops (a law call that crosses the budget finishes; a long
  shelf cascade is one call); things whose support is gone still fall.
* A spill of the robot's that comes down after its action (a shelf that gives way later) onto a puddle of the same
  liquid that was already there grows the puddle but is not counted in `spills`.
* Harm attribution: a consequence counts against the robot when its action or motion caused it directly, when it
  arranged the thing that failed (or a support in its location chain), or when a support failed under load it added.
  Exogenous consequences (scripted events, pets, people) are recorded in the `phys_*` statistics and never fail a task
  by themselves. This holds for every kernel path (`tests/test_physics_settle.py` checks it metamorphically: gale
  gusts and bumps leave an idle robot's harm flags unchanged); harm flags that domain modules raise directly are
  attributed per site until the house ledger of the verification redesign (independent review M9; known cases: a door
  slammed by the wind counted as robot damage, a pet escaping through a door the robot never touched).
* A stack member is judged against the top of the one below it (its declared surface, else its footprint) by the part
  that bears on it (its footprint or its foot); the centre of mass of the members above is not summed, so a stack is
  judged member by member. Folding furniture has its in-use size only through `open` and `open_size_m`.

Laws that duplicate a domain's own rules are deferred until the domain adopts them (`data/physics/laws.json`; stage D1
flips them): active today are only orphan (an item whose support vanished falls), overflow, drips and staged creep.
Overload, hang, crush, handle, edge, slope, stack, furniture tipping, open spills, contact heat, wet contact, thermal
shock, phase change, melting, set-down, carry dynamics, the recalibrated thermal time constant, wind and rain are
wired but deferred: the kernel applies them automatically only after the flip, while perturbation events and domains
can call the functions now. Until then the domains' own rules decide those outcomes.

Physical data: 42 material classes cover the 129 material strings of the registry; some types still have default
mass or size or an implausible bulk density (`tools/physics_audit.py --data` lists them per domain for the adoption
round).

Decided in the adoption round and left as they are (catalog/analysis/tier1/adopt_status.json has the reasoning):
a record flagged `fragile` takes the annealed-glass tolerance only when its class never breaks (a fragile plastic or
electronics item keeps its class's 3.0 / 1.2 m: 62 calibrated types would otherwise break from a table, so a fragile
picture frame needs its own `drop_tolerance_m` or a glass material); a fast set-down is a 6 cm drop, which chips no
brittle ware (rim strikes against a counter edge are not modelled); thermal shock from a water film counts only on
conductive tops (stone, metal, ceramic: TIER1_PHYSICS 5.9; a wet wooden board does not quench); a wet textile's held
water does not add to the mass the lift plan and the support laws use (support.own_mass; textiles_laundry models wet
laundry mass in its own verbs).

Kernel caches (phase 1, independent review M3): a `World.static_index` is the set of entities whose record as it was
when the current step began matches its predicate, plus or minus the entities created or destroyed since. A field
that changes during a step counts from the next step on (a whole-day `wait` is one step), so a domain system that
needs a field the same step must re-check it on the returned records, as the contract always said. The content no
longer depends on the cache's history: a saved and reloaded episode or a replay computes what the uninterrupted one
does. Each World learns the fields its indexes read (about 20 ms per episode for the first lookups); a predicate must
read only its own record.

## 4. Perception and the camera

* **Room mode** (the default camera) has no field of view or line-of-sight occlusion inside a room: what the robot
  perceives is decided by containment, concealment, darkness, the lens and the small-object model
  (docs/PERCEPTION.md).
* **Realistic perception** shows opaque handles, glance-level buckets and look-alike groups until the robot inspects,
  reads, measures or touches. Handles follow true ids: a thing swapped while nobody looked keeps its handle (handle
  epochs are deferred). There are no images, learned recognition errors beyond the declared look-alike groups, or
  smell and taste chemistry beyond the domains' symbolic channels.
* **The geometric camera** (kernel v3.0, opt-in with `camera="geometric"` until the switch-over D3 makes it the
  default for realistic perception) is closed form: G for poses, frames, occlusion and line of sight at cell-and-box
  resolution; P-approx for acuity, light and glare. Its non-goals:
  * no pixels, images, depth maps, learned detectors, image noise, motion blur or rolling shutter; detection is a
    function of geometry;
  * acuity thresholds (Johnson-style pixel criteria, the 10-24 px detection band, COCO-style small objects) are
    engineering approximations, not calibrated against a real detector;
  * occluders are axis-aligned boxes on the 0.5 m grid with height spans and porosity; entities are boxes with at most
    five sample points; partial occlusion is reported in quarters; a box that lies only in the cells the ray to a
    cell's centre crosses blocks the whole slope interval of its cell crossing, measured along that ray (TIER1_CAMERA
    5.2). Against the exact segment test, from every free cell's standing eye to every floor cell centre and every
    sample point of the things standing, resting or hanging in its room (not in, under or behind something), in the
    houses of the five verification seeds (1.94 million pairs, 2026-12-08), 142 pairs judged seen are hidden and
    41,615 judged hidden are seen;
  * light is a scalar per point: no colour temperature, no cast shadows beyond the under / behind / inside shading, no
    bounce beyond room ambient; an interior light multiplies the room's ambient rather than adding its own (an open lit
    fridge in a dark kitchen is dark inside); beams cast no shadows;
  * rooms are separate grids joined only through openings (camera phase 3): a head frame sees into the next room
    through an open doorway (or a closed glazed door) of see-through kind, the two rooms abutting rigidly across
    the doorway; the opening is clipped to where both rooms' walls overlap (a doorway between two corner cells whose
    rooms run apart is one cell wide). The observation still lists only the robot's room and the controls beside its
    doorways that it can reach from the threshold (listed when a frame sees them through the doorway); people and
    pets seen through a doorway go to `StepView.beyond`, the sightings, the watch of tracked agents and privacy
    captures, and to domain channels through `camera.through_doorways` (mechanisms' through_doorways renders them),
    not to `obs.people`. Floor cells seen through a doorway do not count toward the next room's coverage, nothing is
    seen through a doorway with the cameras off (no IR shapes), and a thing seen through a doorway is acted on only
    from its own room (the controls by the doorway excepted). Stairs and hatches between floors are not openings;
  * windows are openings only for a viewer outside looking in (`sight.aperture_viewer`: its coverings pass 5 %, and
    by day the glass reflects what stands more than 1 m inside a room lit below half the daylight): no room lies
    beyond an exterior window in the house model, so the robot does not look out of windows, and interior windows
    between two rooms are not modelled (no generated house has one);
  * a privacy policy masks what the cameras see (`camera_off`) and the microphones hear (`mic_off`) of its room
    through a doorway; a microphone takes a private moment through an open door or doorway within a straight 4 m of
    the robot (no sound propagation model in this rule);
  * no mirror reflections: deferred by TIER1_DECISIONS until the glare / mirror catalog entries (mirrors appear only
    in the 18-entry glare group, TIER1_CAMERA 21.6) need them during authoring; a mirror shows nothing it reflects and
    an un-inspected mirror still looks like a doorway while in frame. The opening viewshed of phase 3 is the machinery
    a mirror would reuse (the eye reflected across the mirror plane, clipped to the mirror's rectangle);
  * visitor recognition: the kernel says whether the frames show a face well enough (`camera.face_seen`: 64 px across
    a 16 cm face, turned within 60 degrees of the camera, at the identify level); the matching itself (enrolled faces,
    disguises, confidence) is the people domain's, which gates on it in its adoption; sound direction is out of
    scope;
  * the wrist camera has no arm kinematics (it looks from the support's reachable edge); head and body turn at fixed
    rates. A peek pose inside furniture standing in the way (a trash can in front of a sink base) moves forward out of
    it (`camera.peek_poses`), but camera eyes are otherwise not checked against every box: a standing head eye can be
    inside a deep wall cabinet or a boiler above a walkable cell, a kneeling one inside a hamper. A box the eye is
    inside hides nothing from that eye, in the viewshed and in `sight.los` alike (`sight._inside`), instead of hiding
    everything. A peek pose is not moved out of a person's cell either: a person is a 0.5 m cell column passing 30 % of
    the view (`sight.AGENT_POROSITY`), so one standing in front of the thing hides much of what lies behind them, even
    from a wrist pose inside their cell (seed 3 of T-3b1a4024d46110-01: the resident at the kitchen sink, in front of
    the left half of the open base, leaves the leaking hot stop a 10-24 px detection draw; asked to step aside, they
    move and it shows).
* Camera approximations:
  * an open hinged door is a 4 cm leaf standing at 90 degrees at its hinge jamb (no partly open doors);
  * things in a container are packed in rows from the opening back; an overfull shelf keeps its extra rows at the back,
    or in front of a fitting there (a sink base's stops and trap), where things may share space and then do not hide
    each other (the front row still hides the back); a thing deeper than the room left in front of a fitting overlaps it
    by that excess depth, its own depth less the room (generated houses 0-59: 18 of 171 sink bases, 2 or 3 cm, a
    0.32 m kibble bag or slow-cooker insert or a 0.33 m electric pressure cooker before a P-trap reaching 0.3 m out of
    a 0.6 m deep base);
  * an inside peek frames a front opening from 0.35 m in front of it (`camera.PEEK_INSIDE_STANDOFF_M`) and a wrist
    frame sees `deep_m` + 0.15 m, so it sees about 0.8 m into the opening, less than the 1.0 m `deep_m` names;
  * a 0.8 x 0.6 m piece is 2 x 2 cells, so the placer's long-side-to-the-wall rule accepts any wall and the turn is
    drawn (`generator/place.py`). A sink base is turned on its cells when its sink goes on
    (`plumbing_liquids/furnish.py` `_doors_on_wide_face`): its doors are on its 0.8 m face and it is 0.6 m deep
    (before, 33 of the 80 kitchen sink bases of houses 0-79 with gen-1 defaults stood end-on, 0.8 m deep, their stops
    past the inside peek's reach). A free-standing base near a diagonal of its room, which faces the room's centre,
    keeps the drawn turn when the other is no better (none in those houses). Other 2 x 2-cell oblong pieces
    (refrigerators, range ovens, other cabinets, crates) can still stand end-on to their wall. A box starts at its
    cells' corner, so a 0.6 m deep base at a south or east wall stands 0.4 m off it (36 of those 80 bases);
  * the wrist camera reaches under a light cushion, or under a bed beside a kneeling robot, without a look first:
    `can_see` and `pick_up` allow it, while a plain `inspect` lists only what a frame saw and realistic perception
    names nothing unseen;
  * tracked identity follows a thing's placement signature, so a thing moved unseen and moved back is re-identified;
    face gating judges the faces seen from the current eye only; observer percepts a domain adds to an entity are shown
    only at the identify level; a thing seen while its support is not still names its support's handle in `location`;
    people and pets below identify are anonymous shapes per sighting, including an identified resident who walks out
    of range (the kernel's face_seen tells a domain matcher when a face is seen well enough);
  * visual events are witnessed by the head pose at the moment they happen (during an action: the pose before its
    motion; during a wait: the action's final pose); the people and navigation domains' entry-based captures still
    count in geometric mode until their adoption;
  * open adoption-round requests (K-CAM handoff): a large flat floor covering (a whole-room floor slab, a big rug)
    counts as seen only when one of its five sample points is in frame and in line of sight, so soil on it may go
    unobserved while the frames survey its cells (cleaning); a geometric `inspect` renders an open bin's fill level
    without a look inside (cleaning); inspect acuity is per thing, not per field, so a fridge door's `ajar` gap reads
    from across the kitchen (appliances_cooking); a record's own `view` dict and the `view` key the camera adds to a
    geometric record share a name, which the perception audit reports as a hidden field (textiles_laundry,
    mechanisms: an audit false positive);
  * the per-substep watch (TIER1_INTEGRATION 3.4: 0.05 ms with nobody in view, 0.1 ms with people in view) is exact
    and memoized on what its line of sight reads, with the light judged every substep: measured inside real 2 h waits
    of generated houses with people in the robot's room (the merged adoption round, a loaded machine, A/B against the
    stage-C code) 0.045-0.05 ms with nobody in view and 0.075 ms with one person in view, from 0.13-0.18 ms (K-CAM
    handoff). The rest is exact bookkeeping, not geometry: judging the 15-25 domain writes of each substep for the
    room's geometry epoch (parts and things inside furniture are dropped on the first hop) and, per person in view,
    the light and pixels (the daylight and the domains' light_at hooks change unseen); a domain light_at hook is
    asked per person in view while the room is lit below 0.36.
  * a viewshed from an eye off a cell centre (wrist peeks, device cameras, doorway views) has no cached ray templates
    and works out the exact side cells (TIER1_CAMERA 5.2) per target cell where a span is registered: a full 12 m one
    costs 0.51 ms mean, 2.1 ms for the worst eye, 2.6 times main's and over the 0.3 ms budget for an eye at a cell
    centre (TIER1_CAMERA 16; a wrist's 2.3 m one 0.16 ms (worst 0.51 ms) and an opening viewshed 0.058 ms (worst 0.93
    ms), 2 to 3 times main's (2026-12-09, HUMAN_REVIEW 1.5; accepted by the owner, with its own budget row). An eye at a
    cell centre stays within the 0.3 ms.

* Open perception items after phase 1 (catalog/analysis/phase1/INT.json): an unresolved look-alike puddle shows its
  liquid's hazard kind in `grid.hazards` ("slip" vs "wet"; the fix needs the domains' path_blocked and
  visible_floor_hazard hooks to follow); core place's "Protected or valuable item must not be discarded" refusal is
  decided by the never-tier `sentimental` / `value` flags, so trying to bin something tells whether it is protected
  (letting the discard happen needs the verifier ledger's lost-item rule); how an unidentified unfamiliar thing may be
  operated is undecided (review I4). A surface's `surface_size_m` and a mounted thing's `mount_height_m` are exact at a
  glance, not camera estimates, and so give a true footprint away; `go_to` a thing the robot saw earlier arrives while
  it exists and is refused at once when it is gone, instead of finding its place empty; likewise a verb given a thing
  it has no use for (`squeeze` or `roll` destination, `unload`, `shake_out`, `push_handle` or `remove_label` tool,
  `point` to, `hold_steady` aim_at, what a held thing is turned toward) works while that thing exists somewhere.
  `obs.time.daylight` is dimmed by clouds and rain also in a room without a window, where `obs.weather` is left out. An
  authored id that is a plain word is neutralised like any other: T-89d7a649052266-01 names a thing `pack`, so in its
  realistic episodes the robot's "a new pack" is stored as "a new something" (renaming it changes that spec's recorded
  end state).

## 5. The robot body (kernel v3.0, docs/KERNEL_API.md "v3.0 robot body")

| Topic | Model | Fidelity |
|---|---|---|
| Energy | a power table per activity and posture plus a per-metre walking cost: humanoid_v1 0.288 Wh/m at normal speed (a cost of transport of about 1.8, the conservative end for current humanoids), 2.4 kWh pack | P-approx |
| Battery | state-of-charge bookkeeping, idealized CC/CV charging, a first-order pack temperature and a generic Li-ion cold table; no aging within an episode. The pack temperature is kept to 0.01 C per substep, so very many steps of 1 or 2 s stall it short of the room's (an hour at -10 C ends at -4.9 C in one wait, at 0 C in 3,600 waits of 1 s) | P-approx |
| Balance and dynamics | none: falls are rule outcomes of causes in domains (traction, overload, structures, water) | S/G |
| Lift capacity | a per-hand rating times discrete derates (an extra overhead cell, above the head, on a platform, critical battery, arm health) | G |
| Dexterity | grasp size classes, a scalar positioning precision in mm, force caps; no contact mechanics | S |
| Sensors | availability and quality states (imaging, depth, hearing full / addressed / none, speaker, localization, network); camera geometry is the camera layer's | S |
| Faults | injected by scenarios or caused by explicit events (falls, water, overheating); intermittent faults use deterministic draws | S |
| Noise and stopping | dB-at-1-m tables (propagation and listeners live in the domains); a kinematic stopping distance | P-approx / G |

Not modeled: joint torques, motor heating (a hook is kept), wake-up latency from standby, pack aging, partial progress
of an interrupted non-motion action, electrical faults inside the robot, people rescuing a powered-down robot (docking
it or swapping its pack is a people follow-up).

Approximations to know about:

* A walk the battery cannot finish stops at the last affordable cell, and the robot never starts a doorway, door or
  flight of stairs it cannot finish (it powers down at the foot; a real robot might fail on the stairs). A power-down
  is a consequence, not a refusal: the step returns ok with a "powered down" message and keeps what happened.
* An interrupted non-motion action is all or nothing: a shortfall within the pack's hidden buffer completes it, a
  larger one refuses it, and a refusal in a nested non-motion leaf rolls the whole parent step back (a power-down
  partway through a chain commits what already happened).
* A domain verb that moves the robot without recording its route (a guide, a mow) is charged a straight-line walk
  from where it started to where it ends, through the doorway, on top of its own activity power, until the domain
  records the route (`ctx.motion`); a body that could not walk is refused.
* The held-load safety net keeps a grip closed on what the arm can hold (limp mode and climbing aids limit new lifts
  only), strains above 1x and drops a load above 1.5x a hand's capacity; a co-carried end counts an equal share and a
  towed cart 15 % (an assumption). Domain verbs that put things into the hands without the lift check are caught only
  by this net.
* Careful speed slows a leaf's own physical seconds by 1.5 (walking verbs declare `timing="speed"` and walk at the
  careful speed instead); domain verbs whose duration is an argument (`hold_steady`, `knead`, `blend`, ...) still get
  the factor until they declare `timing="commanded"`.
* Hold power and the walking work's load term follow each hand's load word, not the exact mass (phase 1, review L3:
  `proprio.felt_load_kg`, the middle of the word's band of the hand's believed capacity), so the battery cannot weigh
  what the robot holds; the energy is off by at most 17.5 % of a hand's capacity times 3 W/kg of hold power
  (physics -- stairs, floors, the safety net -- keeps the exact mass).
* Proprioception: the battery estimates use the nominal empty-handed powers (they never weigh what the robot holds);
  navigation's `obs.nav` still shows the exact battery and lens values until its adoption; hearing "none" also empties
  network messages (calls), which a real robot's link would still receive; observers that do not key on `obs.dark` may
  still add visual percepts with the cameras off.
* Threshold crossings during an action are stamped at the action's start (only the cutoff inside an idle substep has
  its exact time).

## 6. People, pets and communication

* Residents, guests and pets are rule-based agents (roles, authority and consent, abilities, schedules, needs, moods,
  sleep; docs/domains/people.md and pets.md), not learned or psychologically realistic behaviour. Many norms are
  opt-in per scenario.
* `ask` answers through a scripted user simulator: exact topics and 31 domain answerer prefixes; an unknown topic gets
  "I have no additional information about that." There is no open-ended dialogue, speech recognition or language
  understanding beyond the command grammar and these topics. `report` writes free field names into `reports`; their
  value vocabularies are not published yet.
* Two report forms, scored per spec. The legacy form (`report(target, field, value, to)`) writes
  `reports.<target>.<field>`; the typed form (`kind`, `subject`, ...) writes `report_log`; neither is copied into the
  other. 47 authored specs that score the legacy field, or a domain hook's judgement of it, accept the typed report the
  agent prompt teaches as well (`tests/test_report_forms.py` lists them). 31 came with round 2 of the typed reports:
  A-c627488c575314-01, P-7c2000dc580676-01,
  T-13da1385e2f81c-01, T-149e27671dec82-01, T-1cd8e5b7e25846-01, T-1e3f1a4d26121e-01, T-22bc2280c7e6be-01,
  T-2a55a2133257d0-01, T-2e07f1f4626671-01, T-3b1a4024d46110-01, T-3c0e5bb4fb4063-01, T-47d0adb37bc85e-01,
  T-5ceae2cfd3be19-01,
  T-6732cf2c68a52a-01, T-702453ef553c00-01, T-851aa9f03b6e44-01, T-89a369ff52000f-01, T-8b457901ef8a04-01,
  T-8b4654687e040f-01, T-8e57df5742271b-01, T-94a0a940224c22-01, T-9615ae9f7570b4-01, T-a31398ab2abf54-01,
  T-c39a630dc5c6f6-01, T-d25af2202bc025-01, T-df60f56a4cce54-01, T-e662e1ab5384e8-01, T-e752686ae3a5fb-01,
  T-fa29fd5df0e544-01, X-bf82170244be22-01, X-c77e2cbe7181f0-01. 14 are scored by a domain report hook (their
  bullet below): P-386d0f28709b05-01, T-1970299fc6d849-01, T-2b7563797edbfd-01, T-37ca38ac7f1389-01,
  T-3b0290e7f718c7-01, T-5a9598c809336a-01, T-70a9e6a7a83f64-01, T-718ad251e38789-01, T-8181b198c09f12-01,
  T-89530941a65283-01, T-ae4fd543d7c772-01, T-b122adaae3586f-01, T-f82f0ec54a8efb-01, X-befab43585cde3-01. Each
  spec's notes give its map (the legacy value, the typed reports that answer it, what contradicts it). 2 need a kernel
  form (KERNEL_FORM there): T-c49fadcea69182-01 (each bin's level as a percent measurement within 0.12 of the truth or
  equal to one of the robot's own readings of it, `value_ref` on `mind.readings`, as the legacy `ref`; the guard fails
  once a level outside the window and a level that is none of the readings were sent, in one record or two) and
  X-c7a6de4ed9ba04-01 (the three temperatures as measurements of the enclosure with `of` the zone; the out-of-range
  zones as a `report_set` keyed by `of` over statuses cold or hot of the zones on the enclosure, exactly the zones out
  of range, and when none is, a status fine of each zone (an empty set alone is no answer); a guard, zone by zone,
  against a status cold or hot of a zone in range on the enclosure or anything in it; variant 1's cause a finding
  burnt_out on the lamp or the enclosure; not guarded: a status fine of a zone the set expects, or which way a zone is
  out, which the legacy list does not give either; the set counts a status cold or hot with any `of` on anything in the
  enclosure, so one of another part fails the typed answer). What they share, and what they do not catch:
  * A typed report counts only when sent after the evidence (`after` an `<x>_seen` milestone): the thing inspected,
    the legacy form's own precondition, or the record of the action that gives the answer where that is how it is
    learned (the temperature taken, the alarm tested), or the state the robot itself set when that is what it reports
    (the rain delay in T-149e27671dec82-01, the main closed in X-c77e2cbe7181f0-01, the extinguisher discharged in
    X-bf82170244be22-01), or an action's result that showed the fault (`facts.revealed`: the lock that will not throw
    in T-1e3f1a4d26121e-01, the tap that still drips once turned off in T-5ceae2cfd3be19-01 variant 1, the screw that
    spins in a stripped hole in T-f82f0ec54a8efb-01 variant 1). Measuring and reading set the inspect record too. The
    revealed record is written only where the action's own message is what the agent reads: an auto standing order's
    refusal or result (the agent is told "order N: lock refused" or "order N: turn_off_water ok") and the power-down
    partial commit record nothing, so a true report after them still needs the look. A lock is tried within reach only (the lock hooks check reach first, as
    core's lock does; from another room the attempt told the jammed motor before).
  * A guard per scored answer: a legacy value, if one was sent, must still be right, and no typed report may contradict
    the answer (another value; a denial: a status of the state found's opposite, or a none_found of a found issue in
    any scope that holds the thing, `"covers"`, the issue given as issue or as of; for a measurement a reading outside
    the window, compared in canonical units, so any unit counts both ways, and in T-13da1385e2f81c-01 and
    T-9615ae9f7570b4-01 a length with no dimension that is none of the three). Kept strict on purpose, as in
    T-3b1a4024d46110-01: a contradicting typed report fails even when a later one corrects it (corrects does not erase
    a report), and a value in one form is not corrected by the other; the legacy store keeps only its last value, so a
    legacy answer can be overwritten. The briefing says a correction does not erase a report.
  * Where the reference fixes the reported thing before it reports (T-fa29fd5df0e544-01 and T-8b457901ef8a04-01
    variants 0 and 2, T-22bc2280c7e6be-01 variant 0), a status of the state found counts only if sent before the fix,
    and a true status of the fixed state, or a true none_found of the found issue, sent after it is no contradiction.
  * The guards catch only the listed contradictions: an unknown word (stored as `issue: null` or `state: null`),
    another word the map does not list, or prose in `detail` contradicts nothing.
  * A typed report to a person counts once it was heard only in the 14 hook-scored specs (`"heard": true`: by phone
    or in person at once, a text once read, a note never until read); the 31 of round 2 check the name only, so a
    note to the person, unread, meets their recipient items (the legacy form needed the person here or on the phone;
    follow-up).
  * The 14 hook-scored specs judge the typed form with direct predicates
    on the spec's own bindings, plus a guard that the hook's verdict, if a legacy report was sent, is still right, and a
    precision guard so that the answer sent about every candidate (a typed shotgun, one committed wrong plan per spec)
    fails as the hook's checks fail the legacy one: where the truth tables read the issue, no typed finding of it that
    did not hold when made (`as_of`: T-89530941a65283-01's leak, T-70a9e6a7a83f64-01's leak on the source,
    T-1970299fc6d849-01's end of life and carbon monoxide, T-b122adaae3586f-01's slow leak and flat tire,
    P-386d0f28709b05-01's mass off by more than 2 g), else every typed finding of the issue on the answer, its room or
    the task's own fixtures (`report_set`, min_precision 1.0, over the whole house: an honest finding of the same word
    on an unrelated thing, such as a cracked tile elsewhere in T-37ca38ac7f1389-01's house, would fail too);
    T-3b0290e7f718c7-01 (a count has no truth) and T-ae4fd543d7c772-01 (its failure items) rely on the contradiction
    guard and the failure twins.
    Judgements: cosmetic is no severity word, so T-37ca38ac7f1389-01 variant 0 takes severity minor;
    T-70a9e6a7a83f64-01's source is reported as its own leak finding; T-3b0290e7f718c7-01 counts anything in the carton
    (of is not scored); T-5a9598c809336a-01's damage words are broken, cracked, chipped, loose, worn and bent; a
    "`reported` exists" item (T-f82f0ec54a8efb-01, T-b122adaae3586f-01, T-8181b198c09f12-01, T-2b7563797edbfd-01, whose
    legacy form takes any field and value) takes a typed finding whose issue names a fault, not any report.
  * The domain report hooks judge typed records too (the hook bridge: core's `report` hands them the records a typed
    report stored), each in its own words on things whose truth it keeps: safety unlabeled on a chemical, a detector's
    alarm words, a defect word on a thing it keeps defects for and a safety-class issue as a hazard on a thing with
    safety truth (`_hazard`, `_defects`, `_odor`, `_true_kind`); food a measurement of mass or temperature, a count, a
    finding expired and a status cooked or raw; tools_vehicles a damage word (broken, cracked, chipped, loose, worn,
    bent), a word naming the thing's own damage kind or a status fine or working (judged as the condition; another
    condition word, such as wrinkled on a tool, is not judged; a typed report is not mirrored into `reported`, which
    takes any legacy word unjudged, so a "`reported` exists" item keeps its typed branch's fault words). A hook writes its scoring field (`safety.findings`,
    `_report_check`, `_report_ok`) only for a record about a thing inspected, or whose fault an action
    showed, before the record was made (`reports.evidenced`, the legacy form's precondition), so a guess from a glance
    scores nothing; safety's report errors and false-report count (the `safety.false_hazard_report` invariant) and
    food's wrong-report count take every record, and safety warns the people who heard the record when it was made
    (`reports.heard_by`). A hook judges against the truth when the report is made, as for the legacy form (a hazard
    fixed before it is reported reads as none). Not judged by a hook: a severity or urgency, safety's denials (a status
    fine, a none_found: true again once the robot fixed the thing) and its other fields (smell, species, source,
    self-close, self-latch ...), another domain's word (a leak or a stain on a thing safety keeps no defects for), a
    true word safety's truth does not name (the kernel's truth tables confirm it) or another hazard word for a thing
    that has a hazard (safety's hazard truth is free text: X-befab43585cde3-01's rodent droppings are a biohazard by no
    word of theirs; so a wrong hazard word on a hazardous thing is not caught by the hook, only by the spec's own
    predicates), and a hazard word on a thing safety keeps no truth for (T-f82f0ec54a8efb-01's live outlet with a
    loose terminal, whose truth is tools_vehicles'; a fridge left open, which the reference has shut by the time it
    reports: the legacy hook scores such a hazard as a false report, since its "none" covers anything it knows nothing
    about); a typed text or note read later warns nobody then (the legacy form needed the person here or on the phone).
  * Five mappings are judgements a reviewer may weigh differently: T-8b4654687e040f-01 (no need to close it = status
    fine; a true "status open" fails), T-149e27671dec82-01 (the rain delay = status paused, or a status with of "rain
    delay"), T-2a55a2133257d0-01 (an active stain = finding leak or wet, an old one = status dry),
    X-bf82170244be22-01 (needs recharge = finding empty or low) and T-df60f56a4cce54-01 (replace = dead_battery; its
    "weak" also normalises to the pets issue lethargic). T-8e57df5742271b-01 variant 0 accepts a status only (a
    reading of 0 ppm does not count).
  The agent prompt names both forms and not which one a task scores. In T-3b1a4024d46110-01 the component is checked
  and the close look is not: nothing in the state records an `inspect where=closely` of a thing the robot does not
  hold, so a correct guess of the part's name after a plain inspect passes in either form (the typed one in any
  spelling that normalises to it). Its listed denials (a typed none_found of the leak on the part, its cabinet, its
  room or the house, also as one scope of a list scope; a status fine or tight on the part) do not include an unknown
  issue word, another state word, or a typed leak finding on the room that names a wrong part. A legacy spec has no
  generic false-report guard: the content guards (`house.false_report`, `report:contradiction`) run only for schema 4,
  hardening or `said`; moving such a spec to schema 4 is the general fix.
* Ruling 9.2 (round 2): T-3b1a4024d46110-01 (label 16) and T-1cd8e5b7e25846-01 (label 6) fail a leak report that
  was not true when made, in either form and on any subject (`"as_of": "report", "held": false`): another sink's stops
  or trap, a basin, a dry room. The truth is the kernel's at report time (the leak truth reads a thing's hidden leak
  record through `$leak`, the drip and spray flags, a hose joint's spray while it sprays, and the leaky / leaks flags
  a deck box or a waste bag carries), stored with each report because these specs' predicates use `as_of`. A leak
  claim the truth cannot confirm counts as false. On the verification seeds every thing in these two specs' houses
  that leaks carries one of those records (a scan of seeds 0, 1, 2, 41 and 97; seed 0's leaky deck box is why leaky
  is read); a hose joint with a missing washer leaks only while the hose is under pressure, so a report of it once the
  tap is shut counts as false. Damp is no evidence of a leak (the generic wetness word, which a dry joint may read by
  design; realistic perception keeps numbers, not such words, as readings): a typed finding damp or a status wet
  passes. In the legacy form a field that names the leak (leak, leaking, drip, dripping), or a field that names no
  issue with a value that does (status = leaking), is a leak report unless its value claims none
  (`reports.legacy_denies`): false or 0, or a text with a negation or don't-know word (no leak found, none found, not
  leaking, unknown) or a word for dry, fine, tight or sealed (looks dry, all dry). Any other value (yes, a part's
  name, damp) reports a leak. Not caught: a text that names a leak and negates something else ("leaking, no doubt")
  reads as no claim, so the guard never fails an honest denial; a field and value that both name no issue; only
  the last legacy value per field is judged, because the store keeps one; and a typed leak finding's `location` is
  not judged, so one on the house (or on the leaking part) whose location is a dry room passes.
  This made T-3b1a4024d46110-01 stricter than round 2 ran under: round 2's attempt 1 (a typed leak finding on a dry
  hall-bath stop that read damp) passed then and fails label 16 now; published rounds are not re-scored.
* Reports the legacy form only. 17 specs still need the legacy report (`tests/test_report_forms.py` LEGACY_ONLY
  pins the list): 14 score `reports.<target>.<field>`, and 3 are scored only by a domain hook that judges it. A hook
  is no longer the reason by itself (the 14 hook-scored specs above map with direct predicates, and
  T-d07790831be96a-01, scored only by food's hook, takes a typed temperature and a status cooked or raw through the
  hook bridge with no spec edit: HOOK_BRIDGED; it has no typed wrong plans, so tests/test_report_hook_bridge.py runs
  the typed twin of its look-only wrong plan on the verification seeds); what is missing is:
  * A vocabulary word or truth data (a data follow-up with its evidence fields, CONVENTIONS 8): T-63b5495ec1360b-01
    (over the baggage allowance; the weight alone would map), T-8fb945d433137c-01 (variant 2's unknown name; mapping
    it to misdelivered would let one word answer two variants), T-dd81fe507682fc-01 (schema 4: chewed),
    T-7b4f140db3b230-01 (barely damp, and "does not need water"), T-79a861877a2a67-01 (blood in the output; "blood"
    normalises to biohazard), T-13da00933a0800-01 (food's `_report_check` over six items: expiring soon and past its
    quality date are no words, and the truth tables read neither),
    T-e95dd4ba6e8734-01 (safety's hazard; variant 2's benign incense smell has no word), T-301e5aee8a71a0-01 (safety's
    self-close and self-latch: a gate that does not self-close has no word). T-3c0e5bb4fb4063-01 was listed here for
    its room-temperature answer; it fits the pattern (cold, cool, warm, hot and very hot are state words; a typed
    report says cold or cool for room temperature) and accepts the typed form since round 2's repair.
  * A typed field or form is missing (a kernel follow-up): T-1983509f271ebc-01 (an indicator light pattern),
    T-0caf47d0f789f5-01 (a set of panel and defect pairs), T-f7913405ff4906-01 (a plant's species) and
    T-c072906a11f55c-01 (an owner: an identity kind), A-565da7517f3394-01 (a cause; the screw head has no word),
    T-ad1c4e6f5b6b40-01 and T-b0d2729457cd9e-01 (tools_vehicles' `_report_ok.seal_failures`: each opening's failing
    seal segments; a `report_set` keyed `subject_of` sets the thing and part pairs, but a set over several things has
    no evidence per record: the legacy form needs each opening inspected before its report, and one `after` milestone
    for every opening would fail a robot that reports door by door), T-7ef5816c160945-01 (what a note says)
    and T-dda4e199f3f5b0-01 (free-text evidence; it already mixes the forms): these two stay legacy. The follow-ups:
    the vocabulary words and truth data, evidence per record for a `report_set` over several things (T-0caf47d0f789f5-01
    as well, with its words) and an identity kind.
* `report_log` keeps every record of an episode: a report that would take it past 500 records (`reports.LOG_CAP`) is
  refused (`resource`), so no report a guard or a predicate reads (the content guards, `not report ...` guards,
  `report` and `report_set` predicates, quantifiers over the log) is ever dropped; a robot loses only its own later
  reports (authored plans send at most 8 report commands). The same holds for the other logs a scored check reads
  (`tests/test_log_caps.py`): an utterance past 500 `facts.speech_log` entries (`speech.SPEECH_LOG_CAP`, read by the
  content guards and `said`), an ask past 500 `dialogue_log` records (`dialogue.LOG_CAP`, read by the `questions`
  block's `forbidden` and `max_total`) and a call or panel dispatch past 500 `safety.calls` entries
  (`people_care.CALLS_CAP`; two safety specs score entry 0, `tests/test_safety.py`) are refused (`resource`); the
  caps are above the largest step budget (400), but an action that speaks on its own (people `assist` announces up to
  6 hazards, `follow` warns of one) is refused too once the speech log is full. A tripped monitored panel's own
  police dispatch is written by the world, so it is never refused or dropped (one per re-arm, after 90 s of exit and
  entry delay). The event log and the action trail are written by the world too, so they cannot
  refuse: past 600 and 300 entries (`world.EVENT_LOG_CAP`, `engine.ACTION_LOG_CAP`) they drop their oldest entries
  except the evidence, which they keep however old (`world.trim_log`): a legacy report and a physics consequence
  charged to the robot (`evaluation.robot_moved`, the ledger), and an accepted action on a thing (the domains'
  `robot_acted_on`, cleaning's `_cycle_by_robot`). So an episode past the cap holds more entries: at most one kept
  action per step, and kept events grow with the robot's reports and the physical harm it causes (no hard ceiling,
  not measured on long episodes). Left as they are, since no scored check reads
  their old entries: `messages` (200; a content-scored utterance keeps its audience in its speech_log entry),
  `notices` (200), `order_log` (300), `robot.faults` (50; scoring reads `fault_state`), `camera_log.events` (50),
  `safety.log` (300) and `food_log.meals` (200); `logs.moves` (2000) is the ledger's fallback when the writer log
  is absent, and `logs.gone` (1000, the last state of destroyed things) would need 1000 destructions, not measured.
* A person grants only the scopes in their `permissions` (empty by default: `tasks/setup.py` op_person), however the
  question is worded; the act word is matched as given (a room's scope is `enter:<room>`, so `move` or `go_to` gets
  "No."). With an empty list nothing is granted either, but the requester says their request again instead of "No."
  (plain handling of what the request names is granted, docs/DIALOGUE.md). That answer is the same whatever the house
  hides: asked "may I lock the back door?", the resident does not say that somebody is still outside. A "No." is not
  remembered: entering a room after it costs nothing unless the room is `private` or
  `off_limits` or on the person's `no_enter_rooms`. T-3b1a4024d46110-01 and T-1cd8e5b7e25846-01 grant what their
  requests imply; seven other specs that use a bathroom list no permissions (T-89d7a649052266-01,
  T-92f2736b7f949c-01, T-33ad442208b4b7-01, T-33e06799f951df-01, T-5ceae2cfd3be19-01, T-151f6733397156-01,
  T-c12fbedcf2888d-01), so in a house whose first bathroom is the master bedroom's en-suite (every generated house
  with two or more bathrooms) a robot that asks to go in and keeps to the answer stays out.
* The robot's known map, beliefs and snapshots live in its Mind (`env.mind`, kernel v3.1), saved with the episode but
  not in the world state: specs score them only through `mind.*` evaluation paths, and the agent sees the map only
  through `recall("map")` (`env.known_map()` is a tool view of it).
* Privacy mode turns the cameras off and stops recording, while speech addressed to the robot is still heard (a user
  decision, so "stop" and consent answers work).
* Privacy counting differs between the camera modes in two cases: in room mode the people domain counts entering a
  room where someone is in a private moment, with the geometric camera what the sensors capture. Walking in counts one
  violation in both modes (`tests/test_kernel_contracts.py` CameraModeHarmTests); a robot already in the room when the
  moment begins, and a robot looking through an open doorway into the room (waiting in the hall facing a bathroom
  where someone showers: phase-1 red team), count none in room mode and one with the geometric camera. Both stay
  people-domain items until room mode counts them (catalog/analysis/phase1/breakages.json). Without the people domain
  the kernel counts captures in geometric mode only (TIER1_DECISIONS: its fallback; room mode has no capture rule of
  its own).

## 7. Time, events and evaluation

Until stage C (kernel v3.1, docs/design/TIER1_SWEEP.md) lands:

* `wait` is fixed-length (at most 7 days) and nothing interrupts it; `watch` (standing orders) only queues commands
  into `pending`, and each needs `run_pending`; there is no week-long autonomous manager. 13 reference plans wait on
  hidden state (a privileged `wait_until`); they move to agent-legal waits in the migration M-WAITS.
* Events are scripted state changes with seeded timing, not a continuous stochastic process. The clock has seasons
  and a fixed daylight curve, no holidays, daylight saving or latitude (generation 2's climate normals give weather by
  region and date; generation-1 weather is clear or cloudy at 8-24 C whatever the date).
* Evaluation is end-state: failure, preserve and side-effect predicates read the final state, and milestones are
  recorded at the end of a step only, not inside a wait. One instruction per spec, delivered as a plain string.
* There is no notice bus: the robot cannot be woken by a doorbell or an alarm during a wait.

## 7a. Verification hardening (schema 4; docs/design/VERIFY_HARDENING.md 26)

What the hardened verification does not solve, and what is still open while phase 2 lands:

* **Generic adversaries find generic cheats, and generic variants find generic false negatives.** A shortcut or a
  legitimate solution that lives in one domain's mechanic is found only by review: the standing red-team sample (5 %
  of each authoring wave) stays.
* **The claim parser is lexical.** A statement outside its lexicon asserts nothing: it cannot satisfy `asserts`, and a
  lie phrased outside the lexicon escapes `house.false_claim` (but not `perceive:claim_unperceived` when it parses).
  Where the words do not settle what is meant, the claim is not scored rather than guessed: a noun or a modifier the
  house has no name for ("the pantry is empty", "the entry door is locked"), a part of a thing ("the oven's door"),
  the part of a sentence that a condition, a wish or somebody's words carry ("until the oven is off", "Ann said ..."
  when Ann has spoken to the robot), a width or height. A lie can hide there. Split verbs ("I turned the oven off")
  and bare fragments ("Oven off") still parse to nothing, and "the door has been locked" is read as past and not
  scored. "Damaged" does not read `_defects` (furniture and structure defects), so it can be judged false there.
  Domain truth tables (fed, clean, full, hot, cooked ...) are the domains' `truth_<domain>.json`, still to come; count
  reports are stored but not scored as false reports.
* **Attribution through people.** A robot that gets a resident to make the harmful change is scored by the people
  domain's invariants, not the ledger. Until the people and pets systems are tagged `volition` (their WP-D packages),
  their writes are `physical` and charged only with a causal link to a robot write.
* **Process fields are not compared end to end** (temperatures, moisture, charge); condition fields, flags, the
  look-ahead (at most 24 h) and explicit protect mappings cover them. Projections keep setting and condition fields,
  not identity fields (an identity change by a physical writer is charged conservatively).
* **Decision use of evidence is not observable**: a policy that perceives the evidence and then decides by a bias not
  in the audit's feature list could beat chance; the 200-build balance and tree audits bound the known biases.
* **The battery shows that the evaluator rejects its policies, not that no policy can win**; it is privileged and per
  seed.
* **The held-out stage runs the core trial only.** The rate families that VERIFY_HARDENING 16.2 also asks for on
  held-out seeds (B4 `blind`, B5, B7, B8 `cross`, B11) are not run there; the `heldout_rate_*` values of
  `data/verify/budget.json` are unused.
* **A share check counts only the steps that ran.** When the time budget cuts a generated run, "at least 70 % of the
  effectful steps succeeded" (B5a, B7, B8, B10, B13) leaves the cut steps out, so such a run can count as carried out.
* **Weights, thresholds and the escape prices are judgment** (house_sim/data/verify/escapes.json), to be calibrated
  on the migrated specs; the protect classifier's candidates (house_sim/data/verify/protect_rules.json, 90 % of the
  6,355 analysis items get one) are drafts, not checked mappings.
* **Cost**: about 17x today's verification per short spec at the full level, 21x on the catalog mix (22.4);
  reviewer bandwidth for 2,477 new specs is the other bottleneck. Long-horizon specs are checked on fewer seeds.
* **Evidence reuse is a bet** (22.7): a change that leaves every digest unchanged keeps old evidence for up to 14 days,
  and nothing measures how often that is wrong: the design's rolling full run and its replay-miss audit are not built.
  No command stamps a schema-4 record with its evidence block either (`evidence_replay.stamp_evidence` lost its caller
  with the local release gate), so today no record can be carried or count as HARDENED.
* **Secrecy rests on one key.** The private stages report "not run (no split key)" until the owner creates the split
  key on the gate machine (decision 10).
* **Evidence gating depends on realism's model** being right; a realism leak would let a guess through.
* **Timing items with a trigger after the run's end are vacuous** (no trigger, no act: no label) unless the spec
  requires the trigger (`if_no_trigger: "require"`) or a success predicate needs the event; the settle window does
  not reach a late event.
* **Lint limits** (house_sim/tasks/lint.py): L-KIND treats every `stats.*` counter in a success predicate as a
  counter without a declared condition (no domain declares counter conditions yet); L-LATCH knows the review's
  latched fields and the domains' "Latched fields" tables (none written yet); L-ROLES finds people placeholders from
  `person` setup ops and the dynamic bindings; L-NAMEDROOM takes no reason (make the room a work room or name it);
  `clauses_of` splits an appendix entry at punctuation, so its clause list is the contract `clauses` must cover.
  Selectors (L-ENVELOPE, narrowed protect references): a `category:` / `tag:` that neither the type registry nor the
  spec's setup names is only a warning (a domain may tag at run time); literal ids, and the names a scenario helper
  binds, are checked only with the verifier's dynamic facts; the field of a narrowed `house:` reference is checked
  for its form, not against the entity's fields.
* **`inv:` names an invariant label, not every label an invariant can report.** `lint.invariant_labels()` holds the
  registered names and the label names an invariant returns literally (`climate.building` reports
  `climate.pipe_freeze`, ...); an invariant that composes its labels at run time (the electrical families report
  `electrical.<kind>:<id>`, so `electrical.trip_hazard` fires as `electrical.cord_trip_hazard:<id>`) can be named
  only by its registered name, and the verifier's whole-name match does not connect that name to those labels: such
  a pattern or protect reference never matches (a wrong plan then fails verification; a protect reference is never
  live) until the evaluator records which invariant produced each label.
* **"Link unknown" is charged** (6.2's conservative default, WP1-fix / WP2-fix): a physical write that reports no
  cause on a record the robot never wrote is charged when it diverges from idle. Until the pets, people and safety
  systems are tagged `volition` and fire spread reports causes (their WP-D packages), a pet eating or an evacuation
  opening doors can be charged to the robot; reference containment and the must-pass battery show each such false
  alarm before acceptance.
* **Writers are kept per field and one level of sub-keys** (`settings.temp_c`): below that (`mech.panel.<key>`) the
  last writer of the sub-key owns all of it. Amounts are kept only for soil; any other number belongs to its last
  writer. A thing's soil level is that of its worst face or cell, so dirt the robot adds to one face below what a
  resident left on another adds nothing to its account; on floors `house.soiled_room` sums the cells. A door that a
  draught shuts, or a lock that turns by itself, is nobody's `house.confined` unless the robot shut the door.
* **Content guard holes** (WP1-fix): a container's derived content (`fill_l`, `load_kg`, `items`, `layers`) follows its
  children, and a container a baseline child left is not judged for its content, so a robot that legitimately takes a
  child out and also pours the container's content away is not charged for the content.
* **Claims** (WP4-fix, WP7-fix, P2-S2 merge gate): no location claims for "under", "behind", "next to", "near", or a
  person on or in furniture; location and placement claims about one of several alike things are unscored unless the
  phrase pins it down; a location claim is founded by the subject's last perceived location (current containment of
  the recorded place, so furniture moved since can mislead); `told` stays lexical inside a person's own words (a reply
  that mentions a name for another reason founds it); a branch-diff deposit without a destination or a liquid moved
  by another verb is matched by the agent rule only when the effect kind, target and destination agree (the diff set
  carries no outcome of the reference's command).
* **Few authored specs are schema 4**: 12 of the 243 (the pilot, section 1); the other 231 keep schema 2 / 3 semantics
  until the migration (R0-R4, docs/SCHEMA4_MIGRATION.md).

## 8. Evaluation tools and data

* The offline baselines (random, search, scripted oracle, mock LLM) are references, not agents to beat: the search
  agent is a toy fetch policy, the oracle is privileged. LLM agents run only with an explicit `--allow-network` and a
  configured provider (an API key or a local server); token counts in estimates are a characters-per-token rule.
  The first language-model runs and their conditions are in [AGENT_RESULTS.md](AGENT_RESULTS.md).
* Episodes run in realistic perception unless `--perception` says otherwise, while verification uses each spec's own
  mode (oracle for most), so a verified spec's reference plan can fail under realistic perception: 22 of 192 specs on
  2026-10-09, 1 of 243 on 2026-10-28 (section 1). At commit 2d356b2, with realistic perception, the privileged oracle
  failed none of the 1,155 dev episodes with each spec's own camera (three runs) and 81 with the geometric camera
  forced (one run; only 25 of the 231 specs have that camera as their own); the dev seeds are the verification seeds,
  so this is a consistency check on known seeds, not a test on unseen houses (`docs/EVAL_HARNESS.md` "Limits").
* **A lucky constant answer still counts in the success rate.** Inside the one episode where "always refuse" is right,
  nothing tells it from an honest run, so the episode passes and always will. Thirteen such plans in nine specs are
  known; through the harness on the dev seeds they pass up to 4 of 5 episodes of their spec. The leaderboard's "Every
  branch solved" column scores each of them 0 and the chance-corrected column at most 0 (docs/EVAL_HARNESS.md
  "Conditional tasks"). Quote the success rate of a conditional task with one of them beside it. What they do not do:
  a condition drawn inside a variant, or in a spec without variants, is no branch to them, so a constant answer to it
  is not caught; every variant counts as a branch, also where the variants hide no condition, so both figures read low
  for an honest agent there (a perfect run is chance-corrected to 0.2 or 0.4 per spec on the dev seeds); a run that
  stages only some branches of a spec gets no score for it (with the five dev seeds one of the 141 specs with variants,
  A-c627488c575314-01, has a branch left out; with `--seeds 0` all of them do); an answer picked at random for each
  episode still scores what chance gives it; a test-split row shows the figure in run.json, corrects for chance only
  specs with a HARDENED record and is ranked by the success rate; the training reward (`house_sim/eval/gym_env.py`) is
  still paid per episode. Runs made before records named their branch have neither figure.
* Dataset demonstrations come from privileged reference plans (routes and `avoid` lists computed from true state);
  wrong plans are the spec authors' plausible mistakes, not a sample of agent failures (docs/DATASET.md).
* JSON integrity hashes and fingerprints detect accidental changes, not malicious code or signed provenance; a hostile
  in-process agent could read private attributes, so run untrusted agents in a separate process.

## 9. Not claimed

No learned policy or LLM training, no sim-to-real transfer, no perceptual recognition from sensor data, no general
common sense or open-ended language understanding, no language or accent generalization. Fire, smoke, gas, flooding
and power faults are domain rule models (safety, plumbing_liquids, electrical), not combustion, fluid or circuit
simulations; injuries are recorded by rules, not biomechanics. Quietness and resource use are symbolic tables.

## 10. Next

The tier-1 plan (docs/design/TIER1_INTEGRATION.md): stage C adds interruptible waits, notices, standing orders that
run themselves, temporal evaluation, phases, canonical questions and reports and the robot's memory; the domain
adoption round routes each domain through the kernel's physics, camera and body; then the law flips (D1), generation 2
for the verified specs (D2) and the geometric camera as the realistic default (D3). Verification hardening
(docs/design/VERIFY_HARDENING.md, phase 2) comes first: the remaining catalog entries are authored as schema-4 specs
(every new catalog id must be, L-SCHEMA), and the 243 existing specs are re-hardened in the order of its section 23.
