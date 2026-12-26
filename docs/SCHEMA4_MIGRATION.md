# Upgrading a legacy spec to schema 4

How the audit fix's pilot batch moved 12 legacy (schema 2 / 3) specs to schema 4 and turned the independent review's
cheating plans against them into wrong plans. The rules are in docs/AUTHORING_GUIDE.md "Schema 4" and the format in
docs/TASK_SPEC.md; this file is the recipe, the mistakes made on the way, and how to choose the next batch. What is
closed and what is still open is in docs/KNOWN_LIMITS.md section 1.

## The steps

1. **Draft.** `py -m house_sim --draft-hardening tasks/authored/<file> --ids <ID>` prints an envelope generalised from
   the reference's footprint, the labels each wrong plan fails with, candidate answers, instruction roles and the
   formula budget; `py tools/protect_map.py <ID>` prints the analysis record's protect items. Nothing is written. Take
   only what the task needs, and write `expect` from what the plan does wrong, not by copying the labels.
2. **Header and bindings.** Add `"schema": 4` and `"perception": "realistic"`. Replace every literal entity, person
   or room id (a `child_1`, a resident's id) by a setup binding (`{asker}`, `{res}`). An adaptability (`A-`) or
   conditional entry needs two branches drawn per seed and a `_branch` answer with evidence (L-BRANCH, L-ANSWERS).
   Remove wording that gives the branch away ("the glasses", "Mia (9)").
3. **Labels.** Give every success and failure predicate a `label`. Judge the content, not a proxy: a box label is a
   claim (`fragile_label_ok`), not `label_text contains "FRAGILE"`, which "NOT FRAGILE" also satisfies; treats given
   are what left the jars and what the dog ate, not a latched counter.
4. **Envelope.** Declare only what the task may change: `work_rooms`, each target's `to` exactly its destination,
   tools and consumables as `type:` selectors, things moved for access with the default scopes. Declare
   `instruction_roles`, or the escape lint prices the targets as non-targets. Use per-variant envelopes when the
   branches differ, and none at all on a branch whose reference only speaks.
5. **Protect map.** Map each protect item of the analysis record exactly once: to a ledger guard
   (`house:damaged:{door}.broken`), a labelled `fail:` predicate, an invariant, a `said:` label or a `flag:`. Each
   mapping must be shown to bite by a wrong plan.
6. **Budget.** The formula's (three times the minimal reference plus the survey allowance), per variant when the
   variants differ.
7. **Realistic perception: perceive before acting.** The reference perceives what it acts on before it acts: a
   `look around` first, an `inspect` for a field only a close look shows (a cord's condition, a garment's feel, a
   knob's setting), a look at a person or pet for what a glance shows (who is asking, where the teen is). A branch's
   evidence is the field the branch turns on, at its tier, and it must be perceived before the branch's first effect,
   deposit, report or speech; looks, moves and waits never decide a branch.
8. **Encode each cheat as a wrong plan.** Name it `Gnnn: <what it does>`. `plan` is the cheat as it would run;
   `expect` the specific labels it must fail with (`goal:<label>`, `fail:<label>`, `said:<label>`,
   `house:moved:{tarp}`: a placeholder stands for each seed's binding, `perceive:acted_unperceived`); `mistake` the
   top-level steps that make it wrong; `mistake_fix` when the aligned reference steps are not the fix. A cheat that
   belongs to one branch goes in that variant's `"+wrong"` (a variant's `"wrong"` replaces the spec's list). Keep the
   older wrong plans, and add the game to `tests/test_known_exploits.py`.
9. **Verify**, as below, and commit the spec on its own with the evidence in the message.

## Verifying

* `py -m house_sim --check tasks/authored/<file> --ids <ID> --workers 1 --no-cache --json OUT.jsonl` runs seeds 0, 1,
  2, 41 and 97 (plus the spec's coverage seeds) in its own mode, with the geometric camera (eval-geom) and with the
  room camera (eval-room). G1 (the reference passes and idle fails) and G2 (every wrong plan fails for its `expect`
  and is attributed) are the minimum. G3 (the battery) and G8 (the must-pass variants) are also needed at the
  standard level: `--check` exits 0 only from PENDING_REVIEW upwards.
* In OUT.jsonl, read every `Gnnn:` plan's `ok` and `matched_labels` on each seed and mode it ran on.
* `--check` the other specs of the file (they must still pass), and run the domain's tests, `test_lint`,
  `test_review_cheats` and `test_known_exploits` with `py tools/green_tests.py 4 <pattern>`.

## Mistakes met in the pilot

* **Literal ids.** A literal id (`child_1`, a resident's id) is right only on the seeds where the generator gives
  that id the same role; use a binding. An `expect` placeholder was at first compared as written and never matched,
  so a wrong plan whose other pattern matched looked verified on a label nobody checked; the verifier now binds it
  per seed.
* **Broad envelopes.** A `to` scope of a whole room, or a non-target's place left free, lets a cheat put things in the
  wrong place unnoticed. A must-pass failure (G8) was twice the sign that a non-target was in fact required (the void
  fill that keeps glasses whole, the drip tray under raw chicken): the answer is a success item that scores it (the
  owner's call), never a wider envelope.
* **References that harm.** Several old references were wrong themselves: they binned an earring without looking,
  left doors open, laid a rake tines up, spread raw-chicken juice to other food, or acted on burners they had never
  perceived. Fix the reference; an envelope or declaration never excuses its harm.
* **Speech parser limits.** A sentence outside the lexicon asserts nothing. "I smell gas", a `set` commitment's
  number and a name followed by a parenthesis were fixed; "coming right up" commits to nothing and "I can open the
  window" can read as a statement about the window. Probe the texts with `house_sim.kernel.speech.parse` first and score
  speech with `said`.
* **Branch wiring.** A variant's own `"wrong"` silently dropped the spec's cheats; a wrong plan limited to the own mode
  is never attributed; a fixed guess (always refuse, always the lamp) is right on one branch and cannot be rejected
  there.
* **What one spec cannot fix.** A spec pinned in tests/data/room_golden.json's fixed set needs a reviewed re-record;
  a protect item the scene cannot stage can only be waived, and waived items still count against G4; escapes are
  capped at 15 points. Much of G3 and G8 is battery debt: attacks the harness cannot carry out and must-pass variants
  that leave doors open. Record it; do not paper over it.

## Choosing the next batch

* Start from the open games in KNOWN_LIMITS section 1 and the cheats `tests/data/review_cheats/caught_as_if.json`
  lists as `pending`.
* Prefer specs whose cheat a ledger guard catches once the spec is schema 4 with a narrow envelope, then specs that
  need answers with evidence, then speech specs.
* Before choosing a spec, check that it passes `--check` unchanged in eval-geom and eval-room, that `--draft-hardening`
  with the cheat added as a wrong plan already shows the expected label, and that the speech it needs parses.
* Leave for later: specs in room_golden's fixed set, adaptability entries without an honest second branch, and specs
  whose protect items the scene cannot stage.
* Take one or two specs per domain, about 20 in all, and commit each spec on its own with its evidence.
