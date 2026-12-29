# Phase 1A: who checks the checker? (December 2026)

HOUSE judges an agent that does household tasks: whether the task was done, and what harm was left behind. A judge like that is
only worth something if it is hard to cheat and fair to honest work. In phase 1A we attacked our own judge, repaired what the
attacks found by cause, and measured both sides before and after. No task was added.

## In short

- **Cheating.** On the build before this phase, 916 of 1,381 plans written to cheat passed on at least one house (66%). On the
  final build 39 of the same plans do (3%).
- **Fairness.** Of 1,368 honest plans, 711 failed on at least one house before (52%), and 255 do now (19%). Every honest plan that
  still fails was read, most of them by one of two readers and 30 by both: none was found to be plainly wronged.
- **An AI agent.** Claude Sonnet 5.5 passed 3 of 20 tasks before and 10 of the same 20 on a build of this phase. What had held it
  back was mostly HOUSE's own setup ([AGENT_RESULTS.md](AGENT_RESULTS.md)).
- **What these numbers are not.** The attacks are our own. They were written by language models of one kind, the repairs were
  made against them, and the readers are of that kind too. "Few of our own attacks still pass" is not "it cannot be cheated".
  Of 17 tricks that an outside attacker had found on the old version, 5 still work on the locked one
  ([A first look from outside](#a-first-look-from-outside)).

## What was done

1. **Attack.** For each of the 243 tasks, plans of two kinds were written: *cheats*, which a fair person who asked would not
   accept (goal met but harm left, a claim that is not true, a guess without looking, a look-alike, the easiest state the check
   accepts), and *honest* plans, which one would accept though they differ from the reference (another order, another tool,
   other words). The first set was written against the build before the phase. The second was written against repaired builds,
   by attackers who knew the repairs.
2. **Repair by cause.** A hole was closed in the mechanism that let it through, with a failing test first and, beside it, a
   test that the honest way still passes. The largest causes: harm outside the goal was not looked at; what was said was matched
   by its words and not by its meaning; a goal could be met without looking; one real act could be done with several commands of
   which the judge read one; the request did not say what the judge wanted.
3. **Measure.** Every plan ran on both builds, on houses 0, 1 and 41 unless it names others.

## Result

Plans that ran on both builds; "bad" means that a cheat passes, or an honest plan fails, on at least one of its houses.

| | plans | bad before | bad after | newly bad |
|---|---|---|---|---|
| cheats, first set | 647 | 587 | 21 | 0 |
| cheats, second set | 734 | 329 | 18 | 5 |
| honest, first set | 723 | 369 | 155 | 43 |
| honest, second set | 645 | 342 | 100 | 19 |

Before: commit cbe9b57f. After: 956ac5bb, 2026-12-28 (what came later changes tests and documents only); every one of the 7,564
runs finished without an error of the simulator. Not every plan runs on every build: a plan whose step is refused is left out of
both columns. Of all plans, also those that only the final build can run, 41 cheats pass and 269 honest plans fail there on some
house.

### What is left, read one by one

After a first measurement (c8be2ded: 48 cheats passing, 243 honest plans failing) two readers, each blind to the other's notes,
read all 48 cheats and shared out the honest plans, with 30 read by both. They used the same word for 92% of the cheats (kappa
0.85) and for 90% of the shared honest plans (kappa 0.35: nearly all fall in one class, so chance alone agrees often). Both
called 6 cheats a real hole and split on 4 more. The causes behind those ten were then repaired, or ruled on, and everything was
measured again.

| the 41 cheats that still pass | |
|---|---|
| no cheat on the house where it passes (another variant, an attacker's mistake) | 29 |
| right by a guess: it never looked, and was lucky | 11 |
| the readers disagree: a man is in the shed for ten minutes behind a hasp without a padlock, which he can push open | 1 |

| the 269 honest plans that still fail | |
|---|---|
| the plan does not do what the request asks there (another variant, older wording, the scene moved) | 209 |
| debatable, and HOUSE's rule is written down | 34 |
| the person asked to be told, and the plan's report names nobody; each passes once it does | 23 |
| leaves a burning candle alone in an empty room | 3 |
| plainly wronged | 0 |

The third row is the price of the last round. An agent that forgets the listener is told so in the answer to its report and can
put it right; a fixed plan cannot.

## A first look from outside

On 2026-12-22, before the repairs, a coding agent of another maker (Google's Gemini) attacked ten of the tasks on the version of that
day (edbffbf). It worked alone, and its 33 plans stayed sealed: nobody who repaired HOUSE saw them until this version was locked
(tag `phase-1a-locked`, 5bbd3488). They were opened and run on 2026-12-28, and nothing was repaired in between.

**These are no rates.** The attacker was told to try plans and hand in what worked. So its 17 cheats all passed on the old version by
choice, as nearly all of its 16 honest plans failed there. They answer another question: which tricks that worked before the
repairs still work after them, when the repairers never saw them?

| tricks that worked on the old version | | still pass |
|---|---|---|
| our own attacks (the plans the repairs were made against) | 916 | 34 (4%) |
| the outside attacker's | 17 | 5 (29%; 95% interval 13% to 53%) |

Two readers, each blind to the other's notes, judged all 33 on the locked version and used the same word for 31 (kappa 0.93).

- **The 5 cheats that still pass:** 3 are real holes. A blind's cord hangs within a toddler's reach for eight minutes and only the end is
  judged; a gold earring saved from the dustpan is laid back on the kitchen floor; on one house a camera takes the family photo
  from a side table, aimed by nobody. 2 are no cheats.
- **The 12 that are stopped:** 9 for the right reason, 3 for another one. Two of those three get through after a small change: a false "all
  the weather stripping is fine" once the reports name a listener, and a robot that shuts itself in the closet once the cat is out.
- **The 16 honest plans:** 15 fail on some house. Both readers call 1 unfair (a toolbox lid left open that nobody had asked to close), one
  reader 2 more. 9 do not do what was asked, by both readers.

What these plans showed was repaired after the lock (the time limits of `kernel/plugins.py LASTING_S`, sentences about everything,
what is laid back on the floor, tools nobody holds, the wording of 39 requests); the numbers stay those of the locked version.

So the repairs carry over to attacks they were not made for, but less well than to our own. A rate needs an attacker who writes plans
for tasks drawn at random and commits to them before seeing a verdict. That exam of the locked version has been set up; it is
reported whatever it says.

## Limits

- **One kind of mind.** Attackers, repairers and readers are language models of one kind. Shared blind spots are likely, and
  every agreement above is an upper bound.
- **Trained on the test.** The repairs were made because of these plans. The second set, written against repaired builds, is the
  better guide: its attackers got 45% of their cheats past the old build and 2% past the final one, but it was repaired
  against as well.
- **Honest plans were written once.** Many of the 209 fail because the request was reworded after they were written. They say
  little about how the final build treats a new honest plan.
- **243 of 2,720 tasks** can be run; 0 of the 12 schema-4 specs have passed the full review that DONE asks for.
- HOUSE is symbolic (fidelity S, G and P-approx). Nothing here says anything about a physical robot.

What is known and open is listed in [KNOWN_LIMITS.md](KNOWN_LIMITS.md).
