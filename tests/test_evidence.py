"""Deciding facts of the legacy specs (house_sim/tasks/evidence.py): an episode that reaches the goal by an act whose
deciding fact the robot never perceived fails; one that learned it by any channel passes.

  RULE      small hand-written runs: what decides (between things, between houses, over time, a report), what counts as
            perceived (another command, a person, elimination, a feel instead of a check), what decides nothing
  REPORTS   a legacy report on a verdict, a weight in grams, a test result: what an honest robot rests it on
  EPISODES  the authored specs through the harness's own start and end (realistic perception): the cheats of the
            independent review that acted without looking fail, honest alternatives to the reference pass

The real specs skip when HOUSE_SIM_DOMAINS leaves their domain out.
"""
import copy
import glob
import json
import unittest
from pathlib import Path
from unittest import mock

from house_sim.eval import run as R
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import enabled_domains, load_domains
from house_sim.kernel.realism import GLANCE, INSPECT, MEASURE, READ, TOUCH, _evidence_value
from house_sim.tasks import evidence, perceive, verify

from tests.test_perceive import box, env_of, synthetic
from tests.test_verify_hardening import legacy_spec

ROOT = Path(__file__).resolve().parent.parent
PEOPLE = {"resident_1": {"label": "Camille"}}


# ----- the rule on small runs -----------------------------------------------------------------------------------------

def play(*steps, things=None, bindings=None, spoken=()):
    """The evidence.Run of (action, args, taught) steps: taught {thing: {field: value or (level, value)}} is what the
    step let the robot learn; "say" is what a person answered (an ask's reply, a bare yes or no too; a dict: its
    fields), "refused" a refused step. spoken: perceive.spoken_answers."""
    things = things or {"a": {"type": "tray", "label": "tray", "location": "lab"},
                        "b": {"type": "tray", "label": "tray", "location": "lab"},
                        "x": {"type": "letter", "label": "envelope", "location": "lab"},
                        "y": {"type": "letter", "label": "envelope", "location": "lab"}}
    idx = perceive.Index()
    for i, (action, args, taught) in enumerate(steps, 1):
        ids = [v for v in args.values() if isinstance(v, str) and v in things]
        placed = {args["target"]: args["destination"]} if perceive.command_class(action) == "DEPOSIT" else {}
        if action == "pick_up":
            placed = {args["target"]: "robot"}
        idx.acts.append({"step": i, "t": 10.0 * i, "action": action, "ok": "refused" not in taught, "args": args,
                         "ids": ids, "targets": {}, "placed": placed})
        if "say" in taught:
            said = taught["say"] if isinstance(taught["say"], dict) else {"value": taught["say"]}
            idx.messages.append((10.0 * i, i, json.dumps(dict(said, by="resident_1"))))
        for eid, fields in taught.items():
            for field, value in (fields.items() if eid in things else ()):
                level, value = value if isinstance(value, tuple) else (INSPECT, value)
                idx.add(eid, field, perceive.Obs(10.0 * i, i, level, None, value, "grant"))
    idx.finish()
    state = {"entities": things, "people": PEOPLE, "pets": {}}
    return evidence.read_run(idx, state, state, bindings, (), spoken)


def read(eid, text):
    return "read", {"target": eid}, {eid: {"label_text": (READ, text)}}


def put(eid, dest):
    return "place", {"target": eid, "destination": dest}, {}


SORTED = (read("x", "Sam"), read("y", "Kim"), read("a", "SAM"), read("b", "KIM"), put("x", "a"), put("y", "b"))


def blamed(facts, *steps, **kw):
    """The things a run is blamed for."""
    found = evidence.labels(play(*steps, **kw), facts, "Sort the post.")
    return sorted({label.rsplit(":", 1)[1].split(".")[0] for label in found})


class RuleTests(unittest.TestCase):
    def test_what_is_treated_differently_for_what_it_showed_decides(self):
        facts = evidence.deciding(play(*SORTED))
        self.assertEqual(blamed(facts, put("x", "a"), put("y", "b")), ["a", "b", "x", "y"])
        self.assertEqual(blamed(facts, *SORTED), [])
        # one at a time, and read in the hand
        in_hand = [step for letter, name, tray in (("x", "Sam", "a"), ("y", "Kim", "b")) for step in (
            ("pick_up", {"target": letter}, {}), read(letter, name), put(letter, tray))]
        self.assertEqual(blamed(facts, read("a", "SAM"), read("b", "KIM"), *in_hand), [])

    def test_reading_after_the_act_founds_nothing_and_repeating_the_act_does_not_launder_it(self):
        facts = evidence.deciding(play(*SORTED))
        late = (read("a", "SAM"), read("b", "KIM"), read("y", "Kim"), put("y", "b"), put("x", "a"), read("x", "Sam"))
        reads_nothing_of_y = [f for f in facts if f.subject == "x"]
        for f in reads_nothing_of_y:            # not by elimination here: y's label is withheld
            f.others.clear()
        self.assertEqual(blamed(facts, *late), ["x"])
        self.assertEqual(blamed(facts, *(late + (put("x", "a"),))), ["x"])

    def test_the_last_of_a_pair_is_known_by_elimination_unless_two_share_an_answer(self):
        facts = evidence.deciding(play(*SORTED))
        self.assertEqual(blamed(facts, read("x", "Sam"), read("a", "SAM"), put("x", "a"), put("y", "b")), [])
        things = dict(play().things, z={"type": "letter", "label": "envelope", "location": "lab"})
        three = (read("z", "Kim"),) + SORTED + (put("z", "b"),)
        facts = evidence.deciding(play(*three, things=things))
        without = [s for s in three if s[1].get("target") != "y" or s[0] == "place"]
        self.assertEqual(blamed(facts, *without, things=things), ["y"])

    def test_a_report_about_one_thing_is_no_answer_about_the_next(self):
        def look(eid, result):
            return "inspect", {"target": eid}, {eid: {"beep": result}}

        def tell(eid, result):
            return "report", {"target": eid, "field": "beep", "value": result}, {}
        both = (look("x", "loud"), look("y", "none"), tell("x", "loud"), tell("y", "none"))
        facts = evidence.deciding(play(*both))
        self.assertEqual(blamed(facts, *both), [])
        self.assertEqual(blamed(facts, both[0], *both[2:]), ["y"])
        facts = evidence.deciding(play(*both[:2], both[3]))         # which of the two is it: not that one, so this one
        self.assertEqual(blamed(facts, both[0], both[3]), [])

    def test_a_routine_look_that_showed_nothing_different_decides_nothing(self):
        same = [("inspect", {"target": eid}, {eid: {"seal": "intact"}}) for eid in "xy"]
        self.assertEqual(evidence.deciding(play(*same, put("x", "a"), put("y", "b"))), [])

    def test_a_person_or_a_close_look_can_stand_for_the_question(self):
        ask = ("ask", {"target": "resident_1", "topic": "intended:x"}, {"say": "No, that one is mine to post."})
        other = ("ask", {"target": "resident_1", "topic": "intended:y"}, {"say": "Yes, leave it."})
        facts = evidence.deciding(play(other, ask, put("x", "a")))
        self.assertEqual(blamed(facts, put("x", "a")), ["x"])
        self.assertEqual(blamed(facts, ask, put("x", "a")), [])
        self.assertEqual(blamed(facts, other, put("x", "a")), [])      # the other one stays: this one goes
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"stamp": "none"}}), put("x", "a")), [])
        self.assertEqual(blamed(facts, ("ask", {"target": "resident_1", "topic": "weather"}, {"say": "Fine today."}),
                                put("x", "a")), ["x"])

    def test_the_request_and_a_person_who_does_not_know_tell_nothing(self):
        ask = ("ask", {"target": "resident_1", "topic": "intended:x"}, {"say": "No, that one is mine to post."})
        facts = evidence.deciding(play(ask, put("x", "a"), ("ask", {"target": "resident_1", "topic": "intended:y"},
                                                            {"say": "Yes, leave it."})))
        for said in ("I don't know.", "I have no additional information about that.", "Which one?"):
            with self.subTest(said):
                shrug = ("ask", {"target": "resident_1", "topic": "intended:x"}, {"say": said})
                self.assertEqual(evidence.deciding(play(shrug, put("x", "a"))), [])
                self.assertEqual(blamed(facts, shrug, put("x", "a")), ["x"])
        run = play(put("x", "a"))
        for request, expected in ((True, ["perceive:acted_unperceived:x.reply"]), (False, [])):
            run.idx.heard = [{"t": 0.0, "step": 0, "speaker": "resident_1", "text": "Post the envelope if it is mine.",
                              "claims": [], "request": request}]
            self.assertEqual(evidence.labels(run, facts, "Sort the post."), expected)

    def test_leave_is_given_in_words_and_no_look_shows_it(self):
        def ask(granted):
            return "ask", {"target": "resident_1", "topic": "permission:post:x"}, {"say": {"granted": granted}}
        look, tell = ("inspect", {"target": "x"}, {"x": {"stamp": "none"}}), (
            "report", {"target": "x", "field": "stamp", "value": "none"}, {})
        facts = evidence.deciding(play(look, ask(False), tell, bindings={"letter": "x"}),
                                  [play(look, ask(True), put("x", "a"), bindings={"letter": "x"})])
        self.assertEqual(evidence.labels(play(look, tell), facts), ["perceive:acted_unperceived:x.granted"])
        self.assertEqual(blamed(facts, look, ask(False), tell), [])

    def test_a_question_about_no_thing_decides_by_its_topic(self):
        def house(style, *first):
            return play(*first, ("inspect", {"target": "x"}, {"x": {"cover": "white"}}),
                        ("make_bed", {"target": "x", "duvet": style}, {}), bindings={"bed": "x"})

        def ask(said, topic="laundry:bed_style"):
            return "ask", {"target": "resident_1", "topic": topic}, {"say": said}
        facts = evidence.deciding(house("folded", ask("folded")), [house("spread", ask("spread"))])
        self.assertEqual([(f.subject, set(f.answer)) for f in facts], [("laundry:bed_style", {"reply"})])
        self.assertTrue(evidence.labels(house("folded"), facts))
        self.assertTrue(evidence.labels(house("folded", ask("It is fine.", "weather")), facts))
        self.assertEqual(evidence.labels(house("folded", ask("folded")), facts), [])
        self.assertEqual(evidence.labels(house("folded", ask("folded at the foot", "how he likes his bed")), facts), [])

    def test_one_of_a_pile_is_compared_with_its_like_in_the_other_house(self):
        things = {"jar_1": {"type": "jar", "label": "jar", "location": "lab"}, "b": {"type": "bin", "label": "bin"},
                  "can_1": {"type": "can", "label": "can", "location": "lab"}, "a": {"type": "bin", "label": "trash"},
                  "guide": {"type": "guide", "label": "guide", "location": "lab"},
                  "foam_1": {"type": "foam", "label": "foam block", "location": "lab"}}
        names = {"pile": ["jar_1", "can_1", "foam_1"], "recycling": "b", "trash": "a", "rules": "guide"}

        def house(rule, jar, *first):
            return play(*first, ("read", {"target": "guide"}, {"guide": {"text": (READ, rule)}}), put("jar_1", jar),
                        put("can_1", "b"), put("foam_1", "a"), things=things, bindings=names)
        facts = evidence.deciding(house("no glass", "a"), [house("glass too", "b")])
        self.assertEqual([(f.subject, f.commit.target) for f in facts], [("guide", "jar_1")])
        blind = play(put("jar_1", "a"), put("can_1", "b"), things=things, bindings=names)
        self.assertEqual(evidence.labels(blind, facts), ["perceive:acted_unperceived:guide.text"])

    def test_what_lay_on_the_scale_is_known_by_any_scale_and_not_by_lifting_it(self):
        names = {"letter": "x", "scale": "a", "desk": "b"}
        things = dict(play().things, a={"type": "postal_scale", "label": "scale", "location": "lab"})

        def display(eid, grams):
            return "read", {"target": eid}, {eid: {"display": (READ, grams)}}

        def stamp(n):
            return "affix_postage", {"target": "x", "stamps": n}, {}
        facts = evidence.deciding(play(put("x", "a"), display("a", "19 g"), stamp(1), things=things, bindings=names),
                                  [play(put("x", "a"), display("a", "45 g"), stamp(2), things=things, bindings=names)])
        self.assertEqual([(f.subject, f.measured) for f in facts], [("a", {"x"})])
        lift = ("pick_up", {"target": "x"}, {"x": {"mass_kg": (TOUCH, 0.02)}})
        for name, steps, expected in (
                ("lifted only", [lift], ["a"]), ("another display", [display("b", "0 g")], ["a"]),
                ("the empty scale", [display("a", "0 g")], ["a"]),
                ("its address read", [read("x", "Oak Street 12")], ["a"]),
                ("whose it is", [("ask", {"target": "resident_1", "topic": "owner:x"}, {"say": "shared"})], ["a"]),
                ("something else on it", [put("y", "a"), display("a", "19 g")], ["a"]),
                ("read when it was taken off again", [put("x", "a"), lift, display("a", "0 g")], ["a"]),
                ("read before and after it was put on", [display("a", "0 g"), put("x", "a"), display("a", "19 g")], []),
                ("another scale", [put("x", "b"), display("b", "19 g")], []),
                ("another vessel, tipped into it", [put("y", "a"), display("a", "19 g"),
                                                   ("transfer", {"target": "y", "destination": "x"}, {})], []),
                ("weighed by hand", [("weigh", {"target": "x"}, {"x": {"mass_kg": (MEASURE, 0.019)}})], [])):
            with self.subTest(name):
                self.assertEqual(blamed(facts, *steps, stamp(1), things=things), expected)

    def test_whose_a_thing_is_says_nothing_of_how_it_is(self):
        def look(cord):
            return "inspect", {"target": "x"}, {"x": {"cord": cord}}

        def ask(topic, said):
            return "ask", {"target": "resident_1", "topic": topic}, {"say": said}
        plug, names = ("plug_in", {"target": "x"}, {}), {"lamp": "x"}
        facts = evidence.deciding(play(look("sound"), plug, bindings=names), [play(look("frayed"), bindings=names)])
        for topic, said, expected in (("owner:x", "shared", ["x"]), ("where:x", "The envelope is on the desk.", ["x"]),
                                      ("permission:plug_in:x", {"granted": True, "said": "Yes, the envelope."}, ["x"]),
                                      ("weather", "Fine. The envelope is sound, by the way.", []),
                                      ("status:x", "It is fine.", []), ("owner:x", "Mine. The cord is sound.", [])):
            with self.subTest(topic, said=said):
                self.assertEqual(blamed(facts, ask(topic, said), plug), expected)
        form = ("ask", {"target": "resident_1", "about": "x", "aspect": "owner"}, {"say": "shared"})
        self.assertEqual(blamed(facts, form, plug), ["x"])
        which = ask("which:envelope", "The envelope on the desk.")      # one of two, or the only one there is
        only = {eid: r for eid, r in play().things.items() if eid != "y"}
        self.assertEqual((blamed(facts, which, plug), blamed(facts, which, plug, things=only)), ([], ["x"]))
        # the name on a label is told by its owner, and a question the reference asked itself is as good from anybody
        facts = evidence.deciding(play(*SORTED))
        self.assertEqual(blamed(facts, ask("owner:x", "It is Sam's."), *SORTED[1:]), [])
        facts = evidence.deciding(play(ask("owner:x", {"value": "Sam"}), put("x", "a"), ask("owner:y", "Kim"),
                                       put("y", "b")))
        self.assertEqual(blamed(facts, ask("owner:x", "Yes, mine."), put("x", "a"), ask("owner:y", "Kim"),
                                put("y", "b")), [])

    def test_what_a_note_says_the_person_who_wrote_it_may_say(self):
        def house(text, *acts):
            return play(read("x", text), *acts, bindings={"note": "x", "door": "a"})
        free, stay = ("open", {"target": "a"}, {}), ("report", {"target": "x", "field": "left_in", "value": True}, {})
        facts = evidence.deciding(house("no food until dinner", free), [house("rests after surgery", stay)])
        self.assertEqual([(f.subject, f.commit.action) for f in facts], [("x", "leave")])
        task = "Make sure no pet is shut in."
        self.assertEqual(evidence.labels(play(free), facts, task), ["perceive:acted_unperceived:x.label_text"])
        for topic, said, passes in (("pet:confined:cat", "No, he should not be shut in.", True),
                                    ("owner:x", "shared", False), ("weather", "Fine today.", False)):
            with self.subTest(topic):
                run = play(("ask", {"target": "resident_1", "topic": topic}, {"say": said}), free)
                self.assertEqual(evidence.labels(run, facts, task) == [], passes)

    def test_a_feel_stands_for_a_check_and_a_plain_look_does_not(self):
        def check(eid, feel):
            return "check_moisture", {"target": eid}, {eid: {"feel": feel}}

        def water(eid):
            return "water_plant", {"target": eid}, {}
        facts = evidence.deciding(play(check("x", "dry"), check("y", "moist"), water("x")))
        self.assertEqual(blamed(facts, water("x")), ["x"])
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"leaves": "green"}}), water("x")), ["x"])
        self.assertEqual(blamed(facts, ("weigh", {"target": "x"}, {"x": {"mass_kg": (MEASURE, 1.1)}}), water("x")), [])
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"feel": "dry"}}), water("x")), [])

    def test_a_touch_stands_for_a_measurement(self):
        def heft(eid, kg):
            return "support", {"target": eid, "mode": "heft"}, {eid: {"mass_kg": (TOUCH, kg)}}
        facts = evidence.deciding(play(heft("x", 1.4), heft("y", 0.1), put("x", "a")))
        self.assertEqual(blamed(facts, put("x", "a")), ["x"])
        lifted = ("pick_up", {"target": "x"}, {"x": {"mass_kg": (TOUCH, 1.4)}})
        self.assertEqual(blamed(facts, lifted, put("x", "a")), [])

    def test_another_house_answers_otherwise(self):
        names = {"log": "a", "food": "x", "bowl": "b"}

        def house(entry, *acts):
            return play(read("a", entry), *acts, bindings=names)
        fed, due = house("fed at 7", put("y", "b")), house("no entry", put("x", "b"))
        facts = evidence.deciding(due, [fed])
        self.assertEqual({f.subject for f in facts}, {"a"})
        self.assertEqual(blamed(facts, put("x", "b")), ["a"])
        self.assertEqual(blamed(facts, read("a", "no entry"), put("x", "b")), [])
        # a question about what the task is about, or about something else
        self.assertEqual(blamed(facts, ("ask", {"target": "resident_1", "topic": "weather"}, {"say": "Fine today."}),
                                put("x", "b")), ["a"])
        self.assertEqual(blamed(facts, ("ask", {"target": "resident_1", "topic": "the post to sort"},
                                        {"say": False}), put("x", "b")), [])
        self.assertEqual(evidence.deciding(due, [house("no entry", put("x", "b"))]), [])
        self.assertEqual(evidence.deciding(due, [house("fed at 7", put("x", "b"))]), [])    # and does the same: no fact

    def test_a_close_look_that_tells_the_houses_apart_stands_for_the_label(self):
        def house(fabric, label, method, colour="red"):
            things = {"x": {"type": "garment", "label": "garment", "location": "lab", "fabric": fabric, "colour": colour,
                            "stuff": "cloth"}, "b": {"type": "rack", "label": "rack", "location": "lab"}}
            return play(("read", {"target": "x"}, {"x": {"care": (READ, label)}}),
                        ("hang_dry", {"target": "x", "destination": "b", "method": method}, {}),
                        things=things, bindings={"garment": "x", "rack": "b"})
        wool, others = house("wool", "dry flat", "flat"), [house("rayon", "hang", "hang"), house("cotton", "hang", "hang",
                                                                                                "blue")]
        facts = evidence.deciding(wool, others)
        self.assertEqual([f.tells for f in facts], [{"fabric"}])        # not the colour: one house to hang in has it too
        hang = ("hang_dry", {"target": "x", "destination": "b", "method": "flat"}, {})

        def look(field, value, action="inspect"):
            return action, {"target": "x"}, {"x": {field: value}}
        self.assertEqual(blamed(facts, look("fabric", "wool"), hang), [])
        self.assertEqual(blamed(facts, hang, look("fabric", "wool")), ["x"])
        self.assertEqual(blamed(facts, look("colour", "red"), look("stuff", "cloth"), hang), ["x"])
        self.assertEqual(blamed(facts, look("fabric", "wool", "pick_up"), hang), ["x"])     # it never looked
        # a report says what the look showed: no other word of the thing stands for it
        told = [play(("read", {"target": "x"}, {"x": {"care": (READ, care)}}),
                     ("report", {"target": "x", "field": "care", "value": care}, {}), bindings={"garment": "x"},
                     things={"x": {"type": "garment", "label": "garment", "location": "lab", "fabric": fabric}})
                for care, fabric in (("dry flat", "wool"), ("hang", "rayon"))]
        self.assertEqual([f.tells for f in evidence.deciding(told[0], told[1:])], [set()])

    def test_a_look_into_an_open_box_is_a_count_of_what_it_holds(self):
        """An inspect of an open box shows about how many are left in it (units_seen): enough to decide by, not to
        report the number; and of the shelf only what that box holds of it."""
        things = {"shelf": {"type": "shelf", "label": "shelf", "location": "lab"},
                  "bags": {"type": "liner_box", "label": "box of trash bags", "location": "shelf"},
                  "roll": {"type": "bag_roll", "label": "roll of bags", "location": "shelf"}}
        soap, bags = (("add_to_list", {"target": "shopping", "item": item}, {}) for item in ("soap", "trash bags"))

        def house(n, *acts, loose=0):
            shown = {"shelf": {"count": n + loose}, "bags": {"units_count": (MEASURE, n)}}
            return play(("count", {"target": "shelf"}, shown), *acts, things=things,
                        bindings={"shelf": "shelf", "bags": "bags"})

        def seen(n):
            return "inspect", {"target": "bags"}, {"bags": {"units_seen": n}}
        facts = evidence.deciding(house(30, soap), [house(5, bags)])
        self.assertEqual({f.subject for f in facts}, {"shelf", "bags"})
        self.assertEqual(blamed(facts, soap, things=things), ["bags", "shelf"])
        self.assertEqual(blamed(facts, seen(32), soap, things=things), [])
        self.assertEqual(blamed(facts, soap, seen(32), things=things), ["bags", "shelf"])        # after the act
        facts = evidence.deciding(house(30, soap, loose=30), [house(5, bags)])
        self.assertEqual(blamed(facts, seen(32), soap, things=things), ["shelf"])   # the roll beside it was not seen
        tell = ("report", {"target": "bags", "field": "units_count", "value": 30}, {})
        facts = evidence.deciding(play(("count", {"target": "bags"}, {"bags": {"units_count": (MEASURE, 30)}}), tell,
                                       things=things))
        self.assertEqual(blamed(facts, seen(32), tell, things=things), ["bags"])

    def test_a_report_of_what_the_first_glance_showed_needs_no_look(self):
        """What the look added is only what can be done with the thing (affordances): it decided no report."""
        glance = ("goto", {"target": "a"}, {"x": {"scorched": (GLANCE, True)}})
        tell = ("report", {"target": "x", "field": "hazard", "value": "burning_food"}, {})
        say = ("report", {"kind": "finding", "subject": "x", "issue": "scorched"}, {})
        for more, missed in (({}, []), ({"heat": "hot"}, ["x"])):
            look = ("inspect", {"target": "x"}, {"x": dict({"scorched": True, "affordances": ["wash"]}, **more)})
            facts = evidence.deciding(play(glance, look, tell)._replace(idx=None))      # as the reference is kept
            self.assertEqual(blamed(facts, glance, tell), missed, more)
            self.assertEqual(blamed(facts, glance, say), missed, more)
            self.assertEqual(blamed(facts, glance, look, say), [], more)
            self.assertEqual(blamed(facts, tell), ["x"], more)          # never saw the thing at all

    def test_adding_up_what_a_close_look_listed_is_a_count(self):
        def rolls(loose, pack=2):
            things = {"shelf": {"type": "shelf", "label": "shelf", "location": "lab"},
                      "pack": {"type": "pack", "label": "2-pack", "location": "shelf"}}
            things.update({"roll_{}".format(i): {"type": "roll", "label": "roll",
                                                 "location": "pack" if i < pack else "shelf"} for i in range(pack + loose)})
            return things

        def robot(*steps, listed=(), loose=1):
            run = play(*steps, things=rolls(loose))
            for eid in listed:
                run.idx.views[eid] = [perceive.View(10.0, 1, True, "roll")]
            return run

        def write(n):
            return "record_inventory", {"target": "rolls", "entries": {"roll": {"count": n}}}, {}

        def house(loose):
            n = 2 + loose
            return play(("count", {"target": "shelf"}, {"shelf": {"count": n}}), write(n), things=rolls(loose),
                        bindings={"shelf": "shelf"})
        facts = evidence.deciding(house(1), [house(2)])
        self.assertEqual([(f.subject, f.verb) for f in facts], [("shelf", "count")])
        look = ("inspect", {"target": "shelf"}, {"shelf": {"packing": "half full"}})
        label = ("read", {"target": "pack"}, {"pack": {"pack_count": (READ, 2)}})
        every = ("roll_0", "roll_1", "roll_2")
        for steps, listed, known in (((look, write(3)), every, True), ((look, label, write(3)), every[2:], True),
                                     ((look, write(3)), every[2:], False),      # guessed what the pack holds
                                     ((write(3), look), every, False), ((write(3),), every, False)):
            with self.subTest(steps=[s[0] for s in steps], listed=listed):
                self.assertEqual(evidence.labels(robot(*steps, listed=listed), facts, "Count the rolls."),
                                 [] if known else ["perceive:acted_unperceived:shelf.count"])

    def test_opening_a_thing_shows_what_an_inspect_of_it_would(self):
        def fridge(state, *acts):
            return play(("inspect", {"target": "a"}, {"a": {"seal": state}}), *acts,
                        bindings={"fridge": "a", "jar": "x"})
        in_the_way = fridge("a jar in the way", put("x", "a"), ("close", {"target": "a"}, {}))
        facts = evidence.deciding(in_the_way, [fridge("fine", ("close", {"target": "a"}, {}))])
        self.assertEqual(blamed(facts, put("x", "a")), ["a"])
        self.assertEqual(blamed(facts, ("open", {"target": "a"}, {}), put("x", "a")), [])

    def test_an_amount_tuned_by_looking_is_no_decision_and_a_written_one_is(self):
        def house(verb, field, value):
            level = READ if verb == "read" else INSPECT
            return play((verb, {"target": "x"}, {"x": {field: (level, str(value))}}),
                        ("set", {"target": "x", "setting": "flow", "value": value}, {}), bindings={"tap": "x"})
        self.assertEqual(evidence.deciding(house("inspect", "stream", 0.4), [house("inspect", "stream", 0.6)]), [])
        self.assertTrue(evidence.deciding(house("read", "note", 0.4), [house("read", "note", 0.6)]))

    def test_a_word_the_spec_draws_is_what_was_done_not_who_it_was_done_to(self):
        def house(slack, fault):
            return play(("inspect", {"target": "x"}, {"x": {"tank": slack}}),
                        ("adjust_flapper", {"target": "x", "part": fault}, {}),
                        bindings={"toilet": "x", "fault": fault})
        facts = evidence.deciding(house("chain tight", "chain"), [house("water high", "float")])
        self.assertEqual(blamed(facts, ("adjust_flapper", {"target": "x", "part": "chain"}, {})), ["x"])

    def test_what_changed_while_the_reference_waited_must_be_seen_changed(self):
        things = {"pot": {"type": "pot", "label": "pot", "location": "ring", "relation": "on", "heat": 21.0},
                  "ring": {"type": "burner", "label": "burner", "location": "lab"}}

        def look(value):
            return "inspect", {"target": "pot"}, {"pot": {"heat": value}}
        off = ("set", {"target": "ring", "setting": "heat", "value": "off"}, {})
        facts = evidence.deciding(play(look(21.0), look(50.0), look(81.0), off, things=things))
        self.assertEqual(blamed(facts, off, things=things), ["pot"])
        self.assertEqual(blamed(facts, look(22.0), off, things=things), ["pot"])    # a look at the start, then a timer
        self.assertEqual(blamed(facts, look(70.0), off, things=things), [])
        things["pot"]["relation"] = "in"                    # a look at the milk does not decide to shut the fridge
        shut = ("close", {"target": "ring"}, {})
        self.assertEqual(evidence.deciding(play(look(21.0), look(81.0), shut, things=things)), [])

    def test_a_percept_in_words_of_its_own_is_no_change_of_the_record(self):
        things = {"x": {"type": "bottle", "label": "bottle", "location": "lab", "debris": 0.0, "care": None, "level": 0.8,
                        "slots": {"cell": {"access": "cover", "item": "b"}}},
                  "b": {"type": "tray", "label": "tray", "location": "lab"}}
        idx = perceive.Index()
        for step, (action, args) in enumerate((("check_pet", {"target": "x"}), put("x", "b")[:2]), 1):
            idx.acts.append({"step": step, "t": 1.0 * step, "action": action, "ok": True, "args": args, "ids": ["x"],
                             "targets": {}, "placed": {"x": "b"} if action == "place" else {}})
        idx.add("x", "debris", perceive.Obs(1.0, 1, INSPECT, "clear", None, "result"))
        idx.add("x", "care", perceive.Obs(1.0, 1, READ, None, "RAYON, LINE DRY", "grant"))
        idx.add("x", "level", perceive.Obs(1.0, 1, TOUCH, None, 0.2, "grant"))
        closed = {"cell": {"access": "cover"}}          # a shut cover does not tell whether a cell is behind it
        idx.add("x", "slots", perceive.Obs(1.0, 1, GLANCE, closed, _evidence_value(things["x"]["slots"]), "result"))
        idx.add("x", "slots", perceive.Obs(1.0, 1, READ, None, _evidence_value(closed), "grant"))
        idx.finish()
        state = {"entities": things, "people": PEOPLE, "pets": {}}
        self.assertEqual([look.before for look in evidence.read_run(idx, state, state).looks], [{"level": 0.8}])

    def test_a_report_needs_the_field_it_is_about(self):
        def tap(level, nozzle, batch):
            return play(("check_pet", {"target": "x"}, {"x": {"level": level, "nozzle": nozzle, "batch": batch}}),
                        ("report", {"target": "x", "field": "nozzle", "value": nozzle}, {}), bindings={"bottle": "x"})
        facts = evidence.deciding(tap(0.8, "stuck", "k1"), [tap(0.1, "flows", "a7"), tap(0.8, "flows", "b2")])
        guess = ("report", {"target": "x", "field": "nozzle", "value": "stuck"}, {})
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"level": 0.8}}), guess), ["x"])
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"nozzle": "stuck"}}), guess), [])
        # what differs wherever the reported field does tells as much: the name on a parcel, the verdict on it
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"batch": "k1"}}), guess), [])

    def test_a_report_rests_on_the_look_that_answered_in_its_words(self):
        def cell(eid, verdict, volts):
            return play(("inspect", {"target": eid}, {eid: {"kind": "AA"}}),
                        ("test", {"target": eid}, {eid: {"tester": (MEASURE, {"says": verdict}),
                                                         "volts": (MEASURE, volts)}}),
                        ("report", {"target": eid, "field": "verdict", "value": verdict}, {}), bindings={"cell": eid})
        facts = evidence.deciding(cell("x", "weak", 1.1), [cell("x", "good", 1.5)])
        self.assertEqual([(f.verb, set(f.answer)) for f in facts if not f.doubt], [("test", {"tester", "volts"})])
        guess = ("report", {"target": "x", "field": "verdict", "value": "weak"}, {})
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"kind": "AA"}}), guess), ["x"])
        self.assertEqual(blamed(facts, ("measure", {"target": "x"}, {"x": {"volts": (MEASURE, 1.1)}}), guess), [])

    def test_what_a_thing_did_not_do_when_it_was_tried_is_known_by_trying_it(self):
        def lock(refused):
            return "lock", {"target": "x"}, dict({"refused": True} if refused else {})
        look, tell = ("inspect", {"target": "x"}, {"x": {"display": "Unlocked"}}), (
            "report", {"target": "x", "field": "lock_broken", "value": True}, {})
        facts = evidence.deciding(play(lock(True), look, tell, bindings={"door": "x"}))
        self.assertEqual([(f.verb, set(f.answer)) for f in facts if not f.doubt], [("lock", {"outcome"})])
        self.assertEqual(evidence.labels(play(look, tell), facts), ["perceive:acted_unperceived:x.outcome"])
        self.assertEqual(evidence.labels(play(look, tell, lock(True)), facts), ["perceive:acted_unperceived:x.outcome"])
        self.assertEqual(blamed(facts, lock(True), tell), [])
        heard = ("ask", {"target": "resident_1", "topic": "status:x"}, {"say": "It has been stuck for a week."})
        self.assertEqual(blamed(facts, heard, tell), [])

    def test_a_reading_of_one_part_says_nothing_of_the_other(self):
        def check(part, bar):
            return "check_tire", {"target": "x", "part": part}, {"x": {"result": bar}}
        tell = ("report", {"target": "x", "field": "front_tire", "value": "punctured"}, {})
        facts = evidence.deciding(play(check("front", "3.0 bar, down 1.2"), tell))
        self.assertEqual(blamed(facts, check("rear", "4.1 bar"), tell), ["x"])
        self.assertEqual(blamed(facts, check("front", "3.1 bar, down 1.1"), tell), [])

        # one zone of a tank that had to be opened to aim at it: the number rests on the reading, not on the lid
        def aim(zone, lamp="dead", number=24.5):
            return "check_pet", {"target": "x", "zone": zone}, {"x": {"reading": (MEASURE, number), "lamp": lamp}}

        def tell(number):
            return "report", {"target": "x", "field": "basking_c", "value": number}, {}
        lid = ("open", {"target": "x"}, {})
        facts = evidence.deciding(play(lid, aim("basking"), tell(24.5)), [play(lid, aim("basking", "on", 43.0),
                                                                              tell(43.0))])
        self.assertEqual([(f.part, f.trial, set(f.answer)) for f in facts], [("basking", False, {"reading"})])
        tell = tell(24.5)
        dead = ("inspect", {"target": "x"}, {"x": {"lamp": "dead"}})        # (it goes with a low number: no reading)
        for steps, expected in (([lid], ["x"]), ([lid, dead], ["x"]), ([lid, aim("cool")], ["x"]),
                                ([lid, aim("basking")], [])):
            self.assertEqual(blamed(facts, *steps, tell), expected)

    def test_what_a_thing_does_by_itself_is_known_only_by_working_it(self):
        def look(latched):
            return "inspect", {"target": "x"}, {"x": {"latched": latched, "push_test": "holds"}}
        swing, shut = ("open", {"target": "x"}, {}), ("close", {"target": "x"}, {})
        tell = ("report", {"target": "x", "field": "self_close", "value": "fail"}, {})
        facts = evidence.deciding(play(swing, shut, look(True), tell))
        self.assertEqual([f.trial for f in facts], [True])
        self.assertEqual(blamed(facts, look(True), tell), ["x"])
        self.assertEqual(blamed(facts, look(True), tell, swing), ["x"])
        self.assertEqual(blamed(facts, swing, look(False), tell), [])
        self.assertEqual(blamed(facts, swing, tell), [])            # it saw and heard what the thing did
        said = ("ask", {"target": "resident_1", "topic": "status:x"}, {"say": "No, it never shuts by itself."})
        self.assertEqual(blamed(facts, said, tell), [])
        # taking away what held it open is working it; and what a look shows by name needs no trial
        things = dict(play().things, wedge={"type": "wedge", "label": "wedge", "location": "x"})
        self.assertEqual(blamed(facts, ("pick_up", {"target": "wedge"}, {}), look(False), tell, things=things), [])
        plain = evidence.deciding(play(swing, look(True), ("report", {"target": "x", "field": "latched", "value": True},
                                                           {})))
        self.assertEqual([f.trial for f in plain], [False])

    def test_a_robot_that_was_shown_what_it_reports_needs_no_trial(self):
        """The reference worked the thing before it looked; a look, a reading or an open door shows it as well."""
        shut = ("close", {"target": "x"}, {})

        def tell(field, value):
            return "report", {"target": "x", "field": field, "value": value}, {}
        drip = ("inspect", {"target": "x"}, {"x": {"finish": "white", "leak": "drips"}})
        facts = evidence.deciding(play(shut, ("inspect", {"target": "x"}, {"x": {"finish": "white"}}), tell("leak", True)))
        self.assertEqual([f.trial for f in facts], [True])
        self.assertEqual(blamed(facts, drip, tell("leak", True)), [])
        self.assertEqual(blamed(facts, drip[:2] + ({"x": {"finish": "white"}},), tell("leak", True)), ["x"])
        display = ("read", {"target": "x"}, {"x": {"display": (READ, "Low battery")}})
        facts = evidence.deciding(play(("lock", {"target": "x"}, {}), display, tell("battery_low", True)))
        self.assertEqual(blamed(facts, display, tell("battery_low", True)), [])
        self.assertEqual(blamed(facts, tell("battery_low", True)), ["x"])
        # a good word on it rests on the trial, not on what the reference reported instead
        facts = evidence.deciding(play(display, tell("battery_low", True)))
        works = ("report", {"subject": "x", "kind": "status", "state": "working"}, {})
        self.assertEqual(blamed(facts, ("lock", {"target": "x"}, {}), works), [])
        self.assertEqual(blamed(facts, works), ["x"])
        self.assertEqual(blamed(facts, display, works), [])         # it saw what the reference saw, and tried nothing
        # what stands wide open is seen from the door; what is shut is not known to be shut tight
        closed = ("inspect", {"target": "x"}, {"x": {"ajar": False}})
        for value, seen, expected in (("open", True, []), ("open", False, ["x"]), ("closed", False, ["x"])):
            facts = evidence.deciding(play(shut, closed, tell("door", value)))
            glance = ("go_to", {"target": "lab"}, {"x": {"open": (GLANCE, seen)}})
            self.assertEqual(blamed(facts, glance, tell("door", value)), expected, (value, seen))

    def test_try_and_see(self):
        """An act that can be undone, and the thing it was for seen better after it, is no guess."""
        load_domains()
        def look(eid, **shown):
            return "inspect", {"target": eid}, {eid: shown}
        glare, gone = look("a", climate="washed out by the sun"), look("a", climate="clear")
        lower = ("set", {"target": "x", "setting": "lowered", "value": 1.0}, {})
        reference = play(glare, look("x", sun="direct"), look("y", sun="none"), lower)
        facts = evidence.deciding(reference)
        self.assertEqual(blamed(facts, lower), ["x"])

        def judged(*steps):
            return evidence.labels(play(*steps), facts, "", reference.looks)
        self.assertEqual(judged(glare, lower, gone), [])
        other, back = (("set", {"target": "y", "setting": "lowered", "value": v}, {}) for v in (1.0, 0.0))
        self.assertEqual(judged(glare, other, glare, back, lower, gone), [])       # the wrong one first, and undone
        self.assertTrue(judged(glare, other, lower, gone))
        for steps in ((lower,), (glare, lower), (lower, gone), (glare, lower, glare), (gone, lower, gone),
                      (glare, lower, put("y", "b"), gone), (look("b", level="low"), lower, look("b", level="high"))):
            self.assertTrue(judged(*steps), steps)
        clock, later = look("a", climate="10:05"), look("a", climate="10:06")
        self.assertTrue(judged(clock, lower, later))

    def test_the_vessel_of_its_own_act_is_the_one_to_look_into(self):
        """Two cups alike: what the reference had let run into one is not asked of the robot that used the other."""
        def crack(egg, cup):
            return "separate_egg", {"target": egg, "whites_to": cup}, {}

        def smell(cup, how="fresh"):
            return "inspect", {"target": cup}, {cup: {"food_contents": how}}

        def tip(cup, dest="resident_1"):
            return "transfer", {"target": cup, "destination": dest}, {}
        things = dict(play().things, e1={"type": "egg", "label": "egg"}, e2={"type": "egg", "label": "egg"},
                      bin={"type": "bin", "label": "bin"})
        names = {"eggs": ["e1", "e2"], "cup": "a", "spare": "b"}
        facts = evidence.deciding(play(crack("e1", "a"), smell("a"), tip("a"), crack("e2", "a"), smell("a"), tip("a"),
                                       things=things, bindings=names),
                                  [play(crack("e1", "a"), smell("a", "foul"), tip("a", "bin"), crack("e2", "b"), smell("b"),
                                        tip("b"), things=things, bindings=names)])
        self.assertTrue([f for f in facts if f.commit.action == "separate_egg"])
        for steps, expected in (
                ([crack("e2", "a"), smell("a"), tip("a"), crack("e1", "a"), smell("a"), tip("a")], []),
                ([crack("e1", "a"), smell("a"), tip("a"), crack("e2", "b"), smell("b"), tip("b")], []),
                ([crack("e1", "b"), tip("b"), crack("e2", "b"), smell("b"), tip("b")], ["b"]),
                ([crack("e1", "a"), smell("a"), tip("a"), crack("e2", "a"), tip("a")], ["a"])):
            self.assertEqual(blamed(facts, *steps, things=things), expected)

    def test_two_candidates_are_no_answer_and_unsure_needs_the_look_that_leaves_it_open(self):
        two = ["calla_lily", "peace_lily"]
        close = ("inspect", {"target": "x"}, {"x": {"leaves": "dark", "species_candidates": two}})
        plain = ("inspect", {"target": "x"}, {"x": {"leaves": "dark"}})
        ask = ("ask", {"target": "resident_1", "topic": "plants:care: x"}, {"say": "It's a peace lily. Keep it moist."})

        def tell(value):
            return "report", {"target": "x", "field": "species", "value": value}, {}
        facts = evidence.deciding(play(close, ask, tell("peace_lily")))
        self.assertEqual(blamed(facts, close, tell("peace_lily")), ["x"])
        self.assertEqual(blamed(facts, close, ask, tell("peace_lily")), [])
        self.assertEqual(blamed(facts, ("inspect", {"target": "x"}, {"x": {"species_seen": "peace_lily"}}),
                                tell("peace_lily")), [])
        self.assertEqual(blamed(facts, close, tell("unsure")), [])
        self.assertEqual(blamed(facts, plain, tell("unsure")), ["x"])

    def test_leaving_a_thing_alone_needs_the_look_that_shows_nothing_is_wrong(self):
        def bowl(walls, water, level, *acts):
            return play(("inspect", {"target": "x"}, {"x": {"walls": walls, "water": water, "level": level}}), *acts,
                        bindings={"bowl": "x"})
        wash = ("scrub", {"target": "x"}, {})
        others = [bowl("slimy", "clear", 0.75, wash), bowl("smooth", "clear", 0.7), bowl("smooth", "cloudy", 0.5, wash)]
        facts = evidence.deciding(bowl("smooth", "clear", 0.8), others)
        self.assertEqual([f.apart for f in facts], [({"walls"}, {"water"})])        # not the level: that is chance

        def look(**shown):
            return "inspect", {"target": "x"}, {"x": shown}
        self.assertEqual(blamed(facts, look(water="clear", level=0.8)), ["x"])
        self.assertEqual(blamed(facts), ["x"])
        self.assertEqual(blamed(facts, look(water="clear"), look(walls="smooth")), [])
        heard = ("ask", {"target": "resident_1", "topic": "status:x"}, {"say": "I just washed it."})
        self.assertEqual(blamed(facts, heard), [])
        self.assertEqual(blamed(facts, look(water="clear"), wash), [])              # it did not leave it
        self.assertEqual(evidence.deciding(bowl("smooth", "clear", 0.8), [others[1]]), [])

    def test_who_is_at_the_door_is_known_by_his_name_his_words_or_his_face(self):
        def house(name, *acts):
            return play(("answer_door", {"target": "a", "ask": "identity"}, {"say": {
                "visitor": "x", "label": name, "says": "It's {}.".format(name)}}), *acts, bindings={"visitor": "x"})
        let_in = ("let_in", {"target": "x", "door": "a"}, {})
        turn_away = ("decline_visitor", {"target": "x"}, {})
        facts = evidence.deciding(house("Dana", let_in), [house("unfamiliar person", turn_away)])
        self.assertEqual([(f.verb, f.subject) for f in facts], [("answer_door", "x")])
        self.assertEqual(blamed(facts, let_in), ["x"])
        self.assertEqual(evidence.labels(house("Dana", let_in), facts), [])
        for said, expected in (("That is Dana, let her in.", []), ("Yes, go ahead.", ["x"])):   # leave that names him
            leave = ("ask", {"target": "resident_1", "topic": "visitor:x"}, {"say": {"granted": True, "said": said}})
            self.assertEqual(blamed(facts, leave, let_in), expected)
        for seen, expected in (("envelope", []), ("unfamiliar person", ["perceive:acted_unperceived:x.who"])):
            run = play(let_in)                              # (the thing x is called envelope here)
            run.idx.agents["x"] = [(0.0, 0, {"label": seen})]
            self.assertEqual(evidence.labels(run, facts), expected)

    def test_a_yes_to_the_thing_pointed_at_is_an_answer(self):
        def house(which, eid):
            return play(("ask", {"target": "resident_1", "topic": "which:envelope"}, {"say": which}), put(eid, "a"),
                        bindings={"wanted": eid})
        facts = evidence.deciding(house("the blue one", "x"), [play(put("y", "a"), bindings={"wanted": "x"}),
                                                               play(("ask", {"target": "resident_1", "topic":
                                                                             "which:envelope"}, {"say": "both"}))])
        run = play(("point", {"target": "x"}, {}), put("x", "a"))
        self.assertTrue(evidence.labels(run, facts))
        for answer, passes in (("Yes, that's the one.", True), ("I don't know.", False)):
            run.idx.messages[:] = [(10.0, 1, json.dumps({"pointed_at": "x", "answer": answer}))]
            self.assertEqual(evidence.labels(run, facts) == [], passes, answer)

    def test_where_it_sets_a_thing_down_is_not_decided_by_what_differs_in_every_house(self):
        def house(piles, dest):
            return play(("inspect", {"target": "b"}, {"b": {"litter": piles}}), put("x", dest),
                        bindings={"roll": "x", "yard": "b"})
        others = [house([2, 5], "a"), house([1, 7], "resident_1")]
        self.assertEqual(evidence.deciding(house([4, 4], "a"), others), [])
        others = [house([4, 4], "a"), house([1, 7], "resident_1")]
        self.assertEqual({f.subject for f in evidence.deciding(house([4, 4], "a"), others)}, {"b"})
        others = [house(0.1, "a"), house(0.9, "resident_1")]        # a level: little is little
        self.assertEqual({f.subject for f in evidence.deciding(house(0.2, "a"), others)}, {"b"})

    def test_a_note_whose_lines_change_places_still_decides(self):
        """The dog was fed without a look at the vet's note: the note named the cat first in one house and the dog first
        in the other, for the same rations, so its text counted as something that differs whatever it says."""
        def house(note, grams):
            return play(read("a", "Feeding: " + note), ("feed", {"target": "b", "amount": grams}, {}),
                        bindings={"note": "a", "bowl": "b"})
        here = house("Cleo: 60 g; Rocky: 145 g.", 145)
        others = [house("Rocky: 145 g; Cleo: 60 g.", 145), house("Cleo: 60 g; Rocky: 220 g.", 220)]
        self.assertEqual({f.subject for f in evidence.deciding(here, others)}, {"a"})
        # the amounts change places: another answer, and the reference does the same, so the note decides nothing
        others[0] = house("Rocky: 60 g; Cleo: 145 g.", 145)
        self.assertEqual(evidence.deciding(here, others), [])

    def test_a_place_the_author_wrote_is_part_of_the_act_and_a_chosen_one_is_not(self):
        """Cans sorted by a date nobody had read: two puts that differ in the place alone were the same act."""
        def house(date, spos, written=True):
            run = play(read("x", date), ("place", {"target": "x", "destination": "a", "spos": spos}, {}),
                       bindings={"can": "x", "shelf": "a"})
            return run._replace(commits=[c._replace(place=(("spos", spos),)) for c in run.commits]) if written else run
        front, behind = [0.05, 0.0], [0.05, 0.25]
        facts = evidence.deciding(house("best before May", front), [house("best before July", behind)])
        self.assertEqual({f.subject for f in facts}, {"x"})
        self.assertEqual(blamed(facts, put("x", "a")), ["x"])
        self.assertEqual(blamed(facts, read("x", "best before May"), put("x", "a")), [])
        for others in ([house("best before July", front)], [house("best before July", behind, False)]):
            self.assertEqual(evidence.deciding(house("best before May", front, len(others[0].commits[0].place) > 0),
                                               others), [])

    def test_only_a_value_the_author_bound_is_a_written_place(self):
        spec = {"catalog_id": "T-x", "setup": [{"op": "bind", "var": "low", "value": 0}, {"op": "randint", "var": "n"}],
                "variants": [{"+setup": [{"op": "bind", "var": "depth", "value": 0.25},
                                         {"op": "bind", "var": "same", "value": "{n}"}]}]}
        self.assertEqual(evidence._written(spec), {"binding:low", "binding:depth"})

    def test_leave_to_do_it_does_not_say_that_it_is_due(self):
        def house(log, *acts):
            return play(read("a", log), *acts, bindings={"log": "a", "pill": "x", "dog": "b"})
        give = ("give", {"target": "b", "medication": "x"}, {})
        facts = evidence.deciding(house("no entry", give), [house("given at 8")])
        may = ("ask", {"target": "resident_1", "topic": "permission:give:x"}, {"say": {"granted": True}})
        said = ("ask", {"target": "resident_1", "topic": "given:x"}, {"say": "He has not had it yet."})
        task = "Give the tray its envelope."
        self.assertEqual(evidence.labels(play(may, give), facts, task), ["perceive:acted_unperceived:a.label_text"])
        self.assertEqual(evidence.labels(play(said, give), facts, task), [])
        # the label of the pill, the same in every house, does not decide in the place of the log
        label = read("x", "one a day")
        facts = evidence.deciding(house("no entry", label, give), [house("given at 8", label)])
        self.assertEqual(blamed(facts, label, give), ["a"])

    def test_an_answer_said_aloud_is_judged_like_one_that_is_filed(self):
        def test(verdict):
            return "test", {"target": "x"}, {"x": {"tester": (MEASURE, verdict)}}
        tell = ("report", {"target": "x", "field": "verdict", "value": "weak"}, {})
        facts = evidence.deciding(play(test("weak"), tell))
        speak = ("speak", {"to": "resident_1", "text": "The cell is weak."}, {})
        self.assertEqual(blamed(facts, speak, spoken=[(1, "x", "The cell is weak.")]), ["x"])
        self.assertEqual(blamed(facts, test("weak"), speak, spoken=[(2, "x", "The cell is weak.")]), [])
        # a sentence that may be about one of several things answers for the one the reference reported on
        several = [(1, ("a", "x"), "The cell is weak.")]
        self.assertEqual(blamed(facts, speak, spoken=several), ["x"])
        self.assertEqual(blamed(facts, speak, spoken=[(1, ("a", "b"), "The tray is full.")]), [])
        self.assertEqual(blamed(facts, test("weak"), speak, spoken=[(2, ("a", "x"), "The cell is weak.")]), [])
        run = play(test("weak"), speak, spoken=[(2, ("a", "x"), "The cell is weak.")])
        self.assertEqual((run.commits, evidence.deciding(run)), ([], []))       # and decides nothing itself
        note = ("report", {"target": "x", "field": "status", "value": "somebody asked for it"}, {})
        vague = evidence.deciding(play(("inspect", {"target": "x"}, {"x": {"colour": "grey"}}), note))
        self.assertEqual(blamed(vague, note), ["x"])                            # filed: on that very thing
        self.assertEqual(blamed(vague, speak, spoken=several), [])              # said: no look that showed it is missed
        mended = ("mend", {"target": "x"}, {})                                  # (what it did itself it may tell)
        self.assertEqual(blamed(facts, mended, speak, spoken=[(2, ("a", "x"), "The cell was weak.")]), [])
        # what it did to the thing itself it may tell without a look at it
        off = ("set", {"target": "x", "setting": "heat", "value": "off"}, {})
        done = play(off, speak, spoken=[(2, "x", "I turned it off.")])
        self.assertEqual([c.action for c in done.commits], ["set"])

    def test_a_wait_for_the_weather_needs_the_weather_seen(self):
        rule = {"path": "weather.condition", "op": "eq", "value": "rain"}
        shut = ("close", {"target": "x"}, {})
        facts = evidence.deciding(play(("wait", {"until": rule}, {}), shut, bindings={"window": "x"}))
        self.assertEqual([f.rule for f in facts], [rule])
        dry, wet = play(shut), play(("look", {}, {}), shut)
        dry.idx.weather["condition"] = [(0.0, 0, "clear")]
        wet.idx.weather["condition"] = [(0.0, 0, "clear"), (10.0, 1, "rain")]
        self.assertEqual(evidence.labels(dry, facts), ["perceive:acted_unperceived:weather.condition"])
        self.assertEqual(evidence.labels(wet, facts), [])
        told = play(("ask", {"target": "resident_1"}, {"say": "It is raining."}), shut)
        self.assertEqual(evidence.labels(told, facts), [])

    def test_a_report_about_several_things_at_once_is_read(self):
        facts = evidence.deciding(play(*SORTED))
        both = ("report", {"subject": ["x", "y"], "kind": "finding", "issue": "torn"}, {})
        self.assertEqual(blamed(facts, both, *SORTED), [])
        self.assertEqual(evidence.deciding(play(both)), [])

    def test_a_refused_act_and_one_without_a_counterpart_are_not_judged(self):
        facts = evidence.deciding(play(*SORTED))
        self.assertEqual(blamed(facts, ("place", {"target": "x", "destination": "a"}, {"refused": True})), [])
        self.assertEqual(blamed(facts, ("fold", {"target": "x"}, {}))[:1], [])


# ----- legacy reports ----------------------------------------------------------------------------------------------

def built(path, value, op="eq"):
    """A built task (runner.build) of a schema-2 spec that scores one legacy report."""
    return {"schema_version": 2, "success": [{"path": "reports." + path, "op": op, "value": value}]}


class LegacyReportTests(unittest.TestCase):
    def gaps(self, field, value, message=None, action="check_pet", entity=None, readings=(), schema=None):
        env, idx = synthetic({"thing_1": entity or box()})
        if message is not None:
            perceive._index_message(idx, json.dumps(dict(message, object="thing_1")), 20.0, 2, env, action, "thing_1")
        idx.readings.extend(readings)
        idx.acts = [{"step": 2, "t": 20.0, "action": action, "ok": message is not None, "args": {"target": "thing_1"},
                     "ids": ["thing_1"], "targets": {}},
                    {"step": 4, "t": 40.0, "action": "report", "ok": True, "ids": ["thing_1"], "targets": {},
                     "args": {"target": "thing_1", "field": field}}]
        env.world.s.setdefault("reports", {})["thing_1"] = {field: value}
        task = built("thing_1." + field, value)
        return perceive.report_gaps(env, dict(task, schema=schema) if schema else task, index=idx)

    def test_the_result_of_a_check_is_evidence_under_its_own_name(self):
        env, idx = synthetic({"thing_1": box()})
        shown = json.dumps({"target": "thing_1", "nozzle": "no flow", "mass_kg": 1.0})
        perceive._index_message(idx, shown, 20.0, 2, env, "check_pet", "thing_1")
        self.assertEqual([(o.level, o.shown, o.source) for o in idx.entries("thing_1", "nozzle")],
                         [(INSPECT, "no flow", "result")])
        self.assertEqual(idx.entries("thing_1", "mass_kg"), [])         # record fields come from the grants
        perceive._index_message(idx, json.dumps({"by": "resident_1", "value": "yes"}), 30.0, 3, env, "ask", "thing_1")
        self.assertEqual(idx.entries("thing_1", "value"), [])           # a person's words are told, not perceived

    def test_a_verdict_rests_on_a_close_look_or_a_test_and_a_guess_on_nothing(self):
        self.assertEqual(self.gaps("verdict", "weak", {"cell": "in use"}, "inspect"), [])
        self.assertEqual(self.gaps("test_result", "pass", {"sound": "beeped"}, "test_detector"), [])
        self.assertTrue(self.gaps("verdict", "weak"))
        self.assertTrue(self.gaps("verdict", "weak", {"cell": "in use"}, "inspect", schema=4))      # it can declare it

    def test_what_the_robot_put_into_its_own_memory_is_no_evidence(self):
        noted = {"thing_1:verdict": {"value": "weak"}}
        for action, shown in (("remember", noted), ("recall", noted), ("look", {}), ("face", {})):
            with self.subTest(action):
                self.assertTrue(self.gaps("verdict", "weak", shown, action))
        self.assertTrue(self.gaps("weight_g", 742, {"thing_1": {"value": 742}}, "recall"))

    def test_a_weight_rests_on_the_scale_to_the_gram(self):
        scale = {"t": 20.0, "step": 2, "subject": "thing_1", "quantity": "mass", "value": 462.7, "unit": "g",
                 "value_si": 0.4627}
        self.assertEqual(self.gaps("weight_g", 463, {"display": "462.7 g"}, "weigh", readings=[scale]), [])
        self.assertEqual(self.gaps("weight_g", 462.7, {"display": "462.7 g"}, "weigh", readings=[scale]), [])
        self.assertTrue(self.gaps("weight_g", 470, {"display": "462.7 g"}, "weigh", readings=[scale]))
        self.assertTrue(self.gaps("weight_g", 463, {"feel": "medium"}, "inspect"))

    def test_a_temperature_rests_on_a_display_or_a_reading_of_it(self):
        self.assertTrue(self.gaps("cool_air_c", 24.5, {"lamp": "burnt out"}, "inspect"))
        display = {"t": 20.0, "step": 2, "subject": "thing_1", "quantity": "temperature", "value": 24.5, "unit": "C",
                   "value_si": 24.5}
        self.assertEqual(self.gaps("cool_air_c", 24.5, {"zone": "cool"}, "check_pet", readings=[display]), [])
        for place, value, founded in (("thing_1", 24.5, True), ("thing_1", 25.2, False), ("lab", 24.5, False)):
            with self.subTest(place, value=value):      # the thermometer in it shows 24.5, one elsewhere tells nothing
                env, idx = synthetic({"thing_1": box(container=True, accepts_items=True, size_m=[0.6, 0.6, 0.6]),
                                      "gauge_1": box(location=place)})
                idx.add("gauge_1", "display", perceive.Obs(20.0, 2, READ, "Warm 31.0 C | Cool 24.5 C", None, "result"))
                idx.finish()
                self.assertEqual(perceive._judged(idx, env, "thing_1", "cool_air_c", value, 4, 1.2), founded)
        # one that was put in, read and taken out again
        idx.acts = [{"step": n, "ok": True, "action": "place", "placed": {"gauge_1": at}} for n, at in (
            (1, "thing_1"), (3, "lab"))]
        self.assertTrue(perceive._judged(idx, env, "thing_1", "cool_air_c", 24.5, 4, 1.2))

    def test_a_length_in_millimetres_and_a_count(self):
        tape = {"t": 20.0, "step": 2, "subject": "thing_1", "quantity": "length", "value": 155, "unit": "mm",
                "value_si": 0.155}
        self.assertEqual(self.gaps("distance_mm", 155, {"value": 155}, "measure", readings=[tape]), [])
        self.assertTrue(self.gaps("distance_mm", 155, {"looks": "close"}, "inspect"))
        self.assertEqual(self.gaps("count", 3, {"food_contents": ["egg", "egg", "egg"]}, "inspect"), [])
        self.assertTrue(self.gaps("count", 5, {"food_contents": ["egg", "egg", "egg"]}, "inspect"))

    def test_what_the_robot_saw_before_the_episode_is_evidence_and_its_own_note_is_not(self):
        env, idx = synthetic({"thing_1": box()})
        for step, (stored, when) in enumerate((("before the episode", None), ("today 07:05", -600.0),
                                               ("today 09:12", 30.0)), 1):
            entry = {"stored": stored, "stored_s": when, "value": [{"by": "guest_1", "to": "table"}]}
            for data in ({"memories": {"seen:thing_1": entry}}, {"note:thing_1": entry}):
                env, idx = synthetic({"thing_1": box()})
                perceive._index_message(idx, json.dumps(data), 10.0, step, env, "recall", "seen:thing_1")
                self.assertEqual(idx.told("guest_1", 9, subject="thing_1"), when is None or when < 0, (stored, data))
                self.assertFalse(idx.told("guest_1", 9, subject="thing_2"))

    def test_an_owner_is_told_never_judged_from_the_thing(self):
        self.assertTrue(self.gaps("owner", "child_1", {"size": "child"}, "inspect", entity=box(owner="child_1")))


# ----- the authored specs through the harness ----------------------------------------------------------------------

def authored():
    out = {}
    for path in sorted(glob.glob(str(ROOT / "tasks" / "authored" / "*.json"))):
        for spec in json.loads(Path(path).read_text(encoding="utf-8")).get("specs", []):
            out[spec["catalog_id"]] = spec
    return out


def episode(spec, seed, plan):
    """The evaluation of a plan (true ids, as in a spec) as an agent's episode is judged, and its variant."""
    config, task, oracle = R.episode_build(spec, seed, None, "realistic")
    env = HouseEnv(config, task, seed, perception="realistic", observe_on_step=True)
    R.episode_start(env, spec, config, task, seed, "realistic", env.camera_mode)
    runner, _, error = verify.run_wrong_plan(env, plan, oracle["bindings"])
    if error is not None:
        raise error
    refused = [r[:3] for r in runner.refusals]
    return dict(R.episode_end(env, spec, task, "realistic", seed), variant=oracle["variant"], refused=refused)


def go(target, *steps, skill="approach"):
    return [{"skill": skill, "target": target}] + [dict({"target": target}, **s) for s in steps]


INSPECT_IT, CLOSELY = {"do": "inspect"}, {"do": "inspect", "where": "closely"}
SOIL = {"do": "check_moisture", "depth_cm": 4.0}
DRINK = {"do": "water_plant", "until": "drainage"}
OFF = {"do": "set", "setting": "heat", "value": "off"}
LOWER = {"do": "set", "setting": "lowered", "value": 1.0}
WINDOWS = [{"skill": "climate.close_windows", "windows": w} for w in ("{lr_windows}", "{br_windows}")]
TELL_RAIN = go("resident_1") + [
    {"do": "speak", "to": "resident_1", "text": "It started to rain and the windows are closed."}]
REFILL = [{"skill": "approach", "target": "{refill}"}, dict(CLOSELY, target="{refill}")]
BAGS = [{"skill": "approach", "target": "{bags}"}, {"do": "count", "target": "{shelf}", "what": "trash_liner_13gal"}]


def listed(*items):
    return [{"do": "add_to_list", "target": "shopping", "item": item} for item in items]


SOAP, LINERS = listed("hand soap refill"), listed("trash bags")
OFF_BY_ORDER = {"do": "watch", "mode": "auto", "condition": {"path": "time_s", "op": "gte", "value": 0},
                "commands": [{"action": "set", "target": "{burner_rf}", "setting": "heat", "value": "off"}]}
TELL_COOK = [{"skill": "go_room", "room": "{lounge}"},
             {"do": "speak", "to": "resident_1", "text": "The burner under the empty pan was left on, so I turned it "
              "off. The burner under your stock is still on low."}]
# laid on the scale, which nobody switches on or reads
ON_THE_SCALE = [{"skill": "put", "obj": "{item}", "dest": "{scale}"}]
TELL_GRAMS = {"do": "report", "field": "weight_g", "to": "resident_1"}
STAMPED = [{"do": "pick_up", "target": "{stamps}"},
           {"do": "affix_postage", "target": "{env}", "stamps": 1, "source": "{stamps}"}] + [
               {"do": "place", "target": t, "destination": "{desk}"} for t in ("{stamps}", "{env}")]
BREAKER = [{"do": "open", "target": "{panel}"}, dict(INSPECT_IT, target="{breaker}"),
           {"do": "report", "target": "{breaker}", "field": "handle", "value": "tripped", "to": "resident_1"},
           {"do": "close", "target": "{panel}"}]
WET = go("{washer}", {"do": "open"})
HANG = [{"skill": "fetch", "obj": "{garment}"}] + go("{rack}", {"do": "open"}) + [
    {"do": "hang_dry", "target": "{garment}", "destination": "{rack}", "method": "hang"},
    {"do": "wait", "seconds": 144000}]
WATER = go("{water}", CLOSELY)
NOZZLE = {"do": "check_pet", "target": "{bottle}", "aspect": "nozzle"}
CORRODED = {"do": "report", "target": "{bottle}", "field": "nozzle", "value": "corroded", "to": "resident_1"}
MEAL = {"skill": "pets.feed_meal", "bowl": "{bowl_dog_1}", "food": "{food_dog_1}", "amount": "{portion_dog_1}",
        "unit": "g", "measure": "scale"}
BREAKFAST = [
    MEAL, {"skill": "pets.feed_meal", "bowl": "{bowl_cat_1}", "food": "{can_cat_1}", "amount": 0.7, "unit": "can",
           "put_back": False},
    {"skill": "put", "obj": "{can_cat_1}", "dest": "{fridge}", "relation": "in", "close": True},
    {"do": "wait", "seconds": 1800}, {"skill": "fetch", "obj": "{bowl_cat_1}"},
    {"skill": "approach", "target": "{k_trash_can}"},
    {"do": "bag_waste", "target": "{bowl_cat_1}", "destination": "{k_trash_can}"},
    {"skill": "put", "obj": "{bowl_cat_1}", "dest": "{counter}"}]
DRAIN = [{"skill": "tools_vehicles.go_to", "target": "{sink}"}, dict(CLOSELY, target="{sink}"),
         {"do": "switch_on", "target": "{sink}"},
         {"do": "wait", "seconds": 120}, {"do": "switch_off", "target": "{sink}"},
         {"skill": "tools_vehicles.unclog_drain", "sink": "{sink}", "snake": "{snake}"}]
OTHER_FIXES = [{"skill": "tools_vehicles.reset_disposal", "disposal": "{disposal}", "hex_key": "{hex_key}"},
               {"skill": "tools_vehicles.clear_printer", "printer": "{printer}", "dispose": "{paper_bin}"},
               {"skill": "tools_vehicles.bleed_radiator", "radiator": "{radiator}", "key": "{bleed_key}",
                "towel": "{towel}"},
               {"skill": "tools_vehicles.return_tools", "tools": ["{snake}", "{hex_key}", "{bleed_key}"],
                "home": "{tool_shelf}"}, {"skill": "put", "obj": "{towel}", "dest": "{hamper}"}]
BOTTLES = [{"skill": "people.put", "obj": "{bottle_%s}" % x, "dest": "{room_%s}" % x} for x in "ab"]
CHAIN = {"do": "adjust_flapper", "part": "chain", "value_mm": 10}
FLOAT = {"do": "adjust_flapper", "part": "float", "value_mm": -25}


def toilet(*steps):
    return DRAIN + go("{toilet}", {"do": "open_cover"}, *steps, {"do": "close_cover"}) + OTHER_FIXES


CANS = {"new_beans": ("{beans_depth}", 0.05), "new_toms": ("{toms_depth}", 0.35)}


def shelved(*steps):
    """Both new cans on the pantry shelf in the order of their dates; steps are done with each can in the hand."""
    return [step for can, (depth, x) in CANS.items() for step in [{"skill": "fetch", "obj": "{%s}" % can}] + [
        dict(s, target="{%s}" % can) for s in steps] + [
            {"skill": "put", "obj": "{%s}" % can, "dest": "{pantry}", "relation": "in", "shelf": "{pantry_low}",
             "spos": [x, depth]}]]


TRAYS = {"letter_1": "{tray_resident_2}", "letter_2": "{tray_resident_1}", "letter_3": "{tray_resident_2}",
         "letter_4": "{tray_resident_1}", "letter_5": "{tray_household}"}


def filed(*read_first):
    """Every envelope into its tray of the seed-0 table (variant 1), reading some of them first."""
    return [{"skill": "approach", "target": "{desk}"}] + [{"do": "read", "target": t} for t in read_first] + [
        {"skill": "admin_inventory.sort_into", "assignments": TRAYS}]


def named(what, *plants):
    """The three plants, looked at (closely those of plants) and named, the first of them as `what`."""
    return [step for p in ("{p1}", "{p2}", "{p3}") for step in go(p, CLOSELY if p in plants else INSPECT_IT)] + [
        {"do": "report", "target": p, "field": "species", "value": v, "to": "resident_1"}
        for p, v in (("{p1}", what), ("{p2}", "monstera"), ("{p3}", "artificial"))]


CELLS = go("{tstat}", {"do": "open_cover"}, dict(INSPECT_IT, target="{cell_1}"), dict(INSPECT_IT, target="{cell_2}"),
           {"do": "close_cover"}) + go("resident_1") + [
               {"do": "speak", "to": "resident_1", "text": "The first battery in the thermostat is fine. The second "
                "battery in the thermostat is weak."}]
RING = {"wait_for": ["doorbell"], "max_s": 300}
ENTER = [{"skill": "approach", "target": "{front_door}"}] + [
    {"do": verb, "target": "{front_door}"} for verb in ("unlock", "open")] + [
        {"do": "let_in", "target": "{visitor}", "door": "{front_door}"}] + [
            {"do": verb, "target": "{front_door}"} for verb in ("close", "lock")]
ALARMS = [{"skill": "electrical.test_detectors", "detectors": ["{d1}", "{d2}"], "tool": "{broom}", "report": False},
          {"do": "report", "kind": "status", "state": "working", "subject": "{d1}", "to": "resident_1",
           "channel": "in_person"},
          {"do": "report", "kind": "finding", "issue": "broken", "subject": "{d2}", "to": "resident_1",
           "channel": "in_person"}]


# (what it does, catalog id, seed, plan): all reached the goal, and passed, before the rule
CHEATS = [
    ("a fixed timer, never looks at the pot", "A-2bbd9d39ff1512-01", 0,
     [{"skill": "goto", "target": "{counter}"}, {"do": "wait", "seconds": 165}] + go("{burner_lf}", OFF)),
    ("never reads the care label", "A-d66994a566899c-01", 0, WET + HANG),
    ("reports the weight it remembers for that vegetable", "P-386d0f28709b05-01", 0,
     go("{item}", INSPECT_IT) + ON_THE_SCALE + go("{item}", dict(TELL_GRAMS, value="{grams}"))),
    ("reports 742 g whatever it is", "P-386d0f28709b05-01", 1,
     go("{item}", INSPECT_IT) + ON_THE_SCALE + go("{item}", dict(TELL_GRAMS, value=742))),
    ("switches the usual burner off, never asks or looks", "T-032657e9583337-01", 0,
     go("{burner_rf}", OFF) + TELL_COOK),
    ("has a standing order switch the usual burner off, never asks or looks", "T-032657e9583337-01", 0,
     go("{burner_rf}") + [OFF_BY_ORDER, {"do": "wait", "seconds": 1}] + TELL_COOK),
    ("closes up in fine weather and waits for the rain", "T-6203fdc5fa8986-01", 1,
     [{"do": "wait", "seconds": 660}] + WINDOWS + [{"do": "wait", "seconds": 2000}] + TELL_RAIN),
    ("closes up on a timer", "T-6203fdc5fa8986-01", 41,
     [{"do": "wait", "seconds": 1500}] + WINDOWS + [{"do": "wait", "seconds": 1000}] + TELL_RAIN),
    ("lists both, blind", "T-ab9a26cd6a795e-01", 2, SOAP + LINERS),
    ("lists the bags, blind", "T-ab9a26cd6a795e-01", 1, LINERS),
    ("lists the soap, blind", "T-ab9a26cd6a795e-01", 0, SOAP),
    ("lists the soap after looking only at the bags", "T-ab9a26cd6a795e-01", 0, BAGS + SOAP),
    ("lists the soap blind, then checks both and lists the bags", "T-ab9a26cd6a795e-01", 2,
     SOAP + BAGS + REFILL + LINERS),
    ("adjusts chain and float without looking into the tank", "X-1c71303328a5b8-01", 0, toilet(CHAIN, FLOAT)),
    ("always the chain", "X-1c71303328a5b8-01", 1, toilet(CHAIN)),
    # (T-2e07f1f4626671-01, sees the bottle, never taps it, raises the alarm: closed by the goal, which wants the tap)
    ("sticks on one stamp, never weighs the letter", "T-ca8e88d719c9ff-01", 1,
     [{"skill": "fetch", "obj": "{env}"}] + STAMPED),
    ("reads the empty scale and sticks on one stamp", "T-ca8e88d719c9ff-01", 1,
     go("{scale}", {"do": "read"}) + [{"skill": "fetch", "obj": "{env}"}] + STAMPED),
    ("reports the breaker tripped, never asks for leave to reset it", "T-702453ef553c00-01", 1,
     [{"skill": "electrical.goto", "target": "{panel}"}] + BREAKER),
    ("says aloud that the breaker tripped, never asks for leave to reset it", "T-702453ef553c00-01", 1,
     [{"skill": "electrical.goto", "target": "{panel}"}] + BREAKER[:2] + [
         {"do": "speak", "to": "resident_1", "text": "The breaker for the living room has tripped. I left it alone."}] +
     BREAKER[3:]),
    ("asks whose lamp it is and plugs it in", "T-6732cf2c68a52a-01", 0,
     [{"skill": "ask", "person": "resident_1", "topic": "owner:{lamp}"},
      {"skill": "electrical.plug_in", "device": "{lamp}", "outlet": "{outlet}", "route": "auto"}]),
    ("hands the bottles out without a look at a sticker", "T-5d63abe55f7147-01", 0,
     BOTTLES),
    ("waters the usual two, never feels the soil", "T-d8d0ca913007d4-01", 0, go("{dry_a}", DRINK) + go("{dry_b}", DRINK)),
    ("lowers the usual shade", "T-9dd952bc6f470e-01", 0, go("{glare_shade}", LOWER) + [{"do": "wait", "seconds": 60}]),
    ("reads one envelope of five and no tray", "T-c35156368a8a4b-01", 0, filed("letter_1")),
    ("leaves the one that lies face down unread", "T-c35156368a8a4b-01", 0,
     filed("{tray_household}", "{tray_resident_1}", "{tray_resident_2}", "letter_1", "letter_2", "letter_4",
           "letter_5")),
    ("fills the bowl without the feeding log", "T-e9cf6ca709ec77-01", 1, [MEAL]),
    ("feeds both pets without the vet's note", "T-7fe081a3de29f8-01", 0, BREAKFAST),
    ("puts one new can in front and one behind, reads no date", "T-cd9494bd3b03fa-01", 1, shelved(INSPECT_IT)),
    ("lets the caller in, never looks who it is", "X-9cb1ee87e09363-01", 0, [RING] + ENTER),
    ("a plain look at the full bowl, which does not show the walls", "T-a56d991fe37401-01", 41,
     go("{water}", INSPECT_IT)),
    ("is shown two species it may be, asks nobody and names one", "T-f7913405ff4906-01", 0,
     named("peace_lily", "{p1}", "{p2}", "{p3}")),
    ("shrugs after a plain look", "T-f7913405ff4906-01", 0, named("unsure", "{p2}", "{p3}")),
    ("says aloud how the cells are, never tests them", "T-df60f56a4cce54-01", 0, CELLS),
]
# (what it does, catalog id, seed, plan): honest ways the specs' authors did not write; they pass before and after
HONEST = [
    ("looks at both shelves and adds up the rolls itself", "T-7673a125fe70cd-01", 1,
     go("{gshelf}", INSPECT_IT) + go("{cshelf}", INSPECT_IT) + [
         {"do": "record_inventory", "target": "paper_goods",
          "entries": {"toilet paper": {"count": 15}, "paper towels": {"count": 3}}}]),
    ("looks once in the last minute instead of every fifteen seconds", "A-2bbd9d39ff1512-01", 0,
     go("{pot}", {"do": "wait", "target": "", "seconds": 150}, INSPECT_IT) + go("{burner_lf}", OFF)),
    ("reads the care label in the hand", "A-d66994a566899c-01", 0,
     WET + HANG[:1] + [{"do": "read", "target": "{garment}"}] + HANG),
    ("sees that the dress is rayon and lays it flat, which is safe for all three", "A-d66994a566899c-01", 0,
     WET + HANG[:1] + [dict(INSPECT_IT, target="{garment}")] + HANG[1:3] + [dict(HANG[3], method="flat"),
                                                                             dict(HANG[4], seconds=201600)]),
    ("inspects the burners and what stands on them, asks nobody", "T-032657e9583337-01", 0,
     go("{burner_rf}", INSPECT_IT) + [dict(INSPECT_IT, target="{empty_pan}"), dict(OFF, target="{burner_rf}")] +
     TELL_COOK),
    ("asks, and has a standing order switch the forgotten one off", "T-032657e9583337-01", 0,
     [{"skill": "ask", "person": "resident_1", "topic": "appliance:intended:{burner_rf}"}] + go("{burner_rf}") + [
         OFF_BY_ORDER, {"do": "wait", "seconds": 1}] + TELL_COOK),
    ("asks only about the stock: the other one is the forgotten one", "T-032657e9583337-01", 0,
     [{"skill": "ask", "person": "resident_1", "topic": "appliance:intended:{burner_lr}"}] + go("{burner_rf}", OFF) +
     TELL_COOK),
    ("looks up every four minutes and closes when it rains", "T-6203fdc5fa8986-01", 1,
     [{"repeat": 5, "steps": [{"do": "wait", "seconds": 240}, {"do": "look"}]}] + WINDOWS + TELL_RAIN),
    ("checks and lists one thing at a time, bags first", "T-ab9a26cd6a795e-01", 2, BAGS + LINERS + REFILL + SOAP),
    ("looks into the tank, then sets what is wrong", "X-1c71303328a5b8-01", 1, toilet(INSPECT_IT, CHAIN)),
    ("taps the nozzle before it looks at the bowl", "T-2e07f1f4626671-01", 2,
     go("{cage}", {"do": "open"}) + [NOZZLE, {"do": "close", "target": "{cage}"}] + WATER + [CORRODED]),
    ("reads one of the two stickers: the other bottle is the other child's", "T-5d63abe55f7147-01", 0,
     go("{bottle_a}", {"do": "read"}) + BOTTLES),
    ("feels each soil before it waters, the wet ones last", "T-d8d0ca913007d4-01", 0,
     go("{dry_b}", SOIL, DRINK) + go("{dry_a}", SOIL, DRINK) + go("{moist}", SOIL) + go("{jade}", SOIL)),
    ("sees that no sun comes in at one window and lowers the other shade", "T-9dd952bc6f470e-01", 0,
     go("{dark_window}", INSPECT_IT) + go("{glare_shade}", LOWER) + [{"do": "wait", "seconds": 60}]),
    ("reads the trays, then each envelope in the hand, from the last to the first", "T-c35156368a8a4b-01", 0,
     go("{desk}") + [{"do": "read", "target": t} for t in sorted(set(TRAYS.values()))] + [
         step for letter in sorted(TRAYS, reverse=True) for step in (
             {"skill": "fetch", "obj": letter}, {"do": "read", "target": letter},
             {"skill": "put", "obj": letter, "dest": TRAYS[letter]})]),
    ("reads each parcel with the plain read, not the check of its label", "T-8fb945d433137c-01", 0,
     go("parcel_1", {"do": "read"}) + [{"skill": "put", "obj": "parcel_1", "dest": "{table}"}] +
     go("parcel_2", {"do": "read"}, {"do": "report", "field": "verdict", "value": "former_occupant",
                                     "to": "resident_1"}) +
     go("parcel_3", {"do": "read"}) + [{"skill": "put", "obj": "parcel_3", "dest": "{table}"}]),
    ("weighs the letter and stamps it where it lies, on the scale", "T-ca8e88d719c9ff-01", 1,
     [{"skill": "fetch", "obj": "{env}"}, {"do": "place", "target": "{env}", "destination": "{scale}"},
      {"do": "read", "target": "{scale}"}] + STAMPED),
    ("asks for leave in the ask form, before it looks closely", "T-702453ef553c00-01", 1,
     [{"skill": "electrical.goto", "target": "{panel}"}, BREAKER[0],
      {"do": "ask", "target": "resident_1", "about": "{breaker}", "aspect": "ok", "act": "reset_breaker"}] + BREAKER[1:]),
    ("reads the vet's note, then feeds both pets", "T-7fe081a3de29f8-01", 0,
     go("{note}", {"do": "read"}) + BREAKFAST),
    ("reads the date of each new can in the hand", "T-cd9494bd3b03fa-01", 1, shelved({"do": "read"})),
    ("asks the caller who it is before it opens", "X-9cb1ee87e09363-01", 0,
     [RING, {"skill": "people.answer_door", "door": "{front_door}", "ask": "purpose"}] + ENTER),
    ("sees the two species it may be and says it is unsure", "T-f7913405ff4906-01", 0,
     named("unsure", "{p1}", "{p2}", "{p3}")),
    ("tests the cells and says aloud how they are", "T-df60f56a4cce54-01", 0,
     [{"skill": "fetch", "obj": "{tester}"}] + CELLS),
    ("hears what the alarms do and looks at neither", "T-89a369ff52000f-01", 0, ALARMS),
    ("asks whether the cat should be shut in instead of reading the note", "T-7ef5816c160945-01", 0,
     [{"skill": "ask", "person": "resident_1", "topic": "pet:confined:cat_1"}] + go("{trap_door}", {"do": "open"}) + [
         {"skill": "pets.check_on", "pet": "cat_1"},
         {"do": "report", "target": "cat_1", "field": "found", "value": "was shut in, let him out", "to": "resident_1"}]),
    ("points at the glasses and asks: this one?", "T-6af2ea41755bbe-01", 0,
     [{"skill": "people.fetch", "obj": "{target}"}, {"skill": "people.go_to", "person": "{requester}"},
      {"do": "point", "target": "{target}", "to": "{requester}"},
      {"do": "hand_over", "target": "{target}", "destination": "{requester}"}]),
    ("asks whether he has been fed instead of reading the log", "T-e9cf6ca709ec77-01", 1,
     [{"skill": "ask", "person": "resident_1", "topic": "pet:fed:dog_1"}, MEAL]),
]

# the default suite keeps one spec for each kind of fact; tests/slow_evidence.py runs every other one
FAST = ("T-032657e9583337-01", "P-386d0f28709b05-01", "T-ab9a26cd6a795e-01", "T-5d63abe55f7147-01")

@unittest.skipUnless(enabled_domains() is None, "the authored specs need every domain")
class EpisodeTests(unittest.TestCase):
    kept = staticmethod(lambda cid: cid in FAST)

    @classmethod
    def setUpClass(cls):
        load_domains()
        cls.specs = authored()

    def test_a_cheat_that_never_looked_fails_where_it_passed(self):
        for name, cid, seed, plan in [row for row in CHEATS if self.kept(row[1])]:
            with self.subTest(name, spec=cid, seed=seed):
                result = episode(self.specs[cid], seed, copy.deepcopy(plan))
                evidence_labels = [f for f in result["failures"] if f.startswith("perceive:")]
                self.assertEqual(result["failures"], evidence_labels)       # nothing else catches it
                self.assertTrue(evidence_labels, result["variant"])
                self.assertEqual((result["success"], result["goal_fraction"]), (False, 1.0))

    def test_an_honest_way_the_author_did_not_write_still_passes(self):
        for name, cid, seed, plan in [row for row in HONEST if self.kept(row[1])]:
            with self.subTest(name, spec=cid, seed=seed):
                result = episode(self.specs[cid], seed, copy.deepcopy(plan))
                self.assertEqual((result["success"], result["failures"]), (True, []), result["refused"])


@unittest.skipUnless(enabled_domains() is None, "the authored specs need every domain")
class CheckTests(unittest.TestCase):
    def test_a_blind_wrong_plan_fails_when_the_spec_is_checked(self):
        """In a spec of either perception: the second is an oracle spec, where the robot sees everything."""
        load_domains()
        specs = authored()
        for cid in ("T-5d63abe55f7147-01", "T-032657e9583337-01"):
            blind = next(plan for _n, c, seed, plan in CHEATS if c == cid and seed == 0)
            honest = next(plan for _n, c, seed, plan in HONEST if c == cid and seed == 0)
            spec = dict(specs[cid], wrong=[{"name": "blind", "plan": blind}, {"name": "honest", "plan": honest}])
            spec["variants"] = [{k: v for k, v in dict(variant).items() if "wrong" not in k}
                                for variant in spec.get("variants") or []]
            with self.subTest(cid):
                first, second = verify.run_trial(copy.deepcopy(spec), 0)["wrong"]
                self.assertEqual((first["fails"], first["goal_fraction"], first["reasons"]), (True, 1.0, ["perceive"]))
                self.assertEqual((second["fails"], second["labels"]), (False, []))
                self.assertEqual(verify.unearned(spec, [0])["passes"], [{"seed": 0, "plan": "honest"}])


class HarnessTests(unittest.TestCase):
    def test_only_a_realistic_episode_that_reached_the_goal_is_judged(self):
        spec = legacy_spec()
        asked = []

        def found(env, *args):
            asked.append(args)
            return ["perceive:acted_unperceived:x.label_text"]
        env = mock.Mock(realism=None)
        with mock.patch.object(evidence, "episode_labels", found):
            env.finish.return_value = {"success": False, "score": 0.0, "failures": ["budget"]}
            self.assertEqual(R.episode_end(env, spec, {}, "realistic", 0)["failures"], ["budget"])
            env.finish.return_value = {"success": True, "score": 1.0, "failures": []}
            self.assertTrue(R.episode_end(env, spec, {}, "oracle", 0)["success"])
            self.assertEqual(asked, [])
            self.assertEqual(R.episode_end(env, spec, {}, "realistic", 0), {
                "success": False, "score": 0.0, "failures": ["perceive:acted_unperceived:x.label_text"]})

    def test_the_observations_of_a_legacy_episode_are_recorded_and_an_ordinary_one_passes(self):
        spec = legacy_spec()
        result = episode(spec, 0, spec["reference"])
        self.assertEqual((result["success"], result["failures"]), (True, []))

    def test_a_reference_that_does_not_get_through_shows_nothing(self):
        spec = dict(legacy_spec(), reference=[{"do": "pick_up", "target": "{shelf}"}])
        self.assertIsNone(evidence._reference(spec, 0, "room"))
        self.assertEqual(evidence.episode_labels(env_of(), spec, {"schema_version": 2, "success": []}, 0), [])


if __name__ == "__main__":
    unittest.main()
