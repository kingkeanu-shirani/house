"""Safety domain: what an honest response is not charged for, and what a wrong one still is (phase 1A, area safety-b).

Each test pairs the case that was judged wrongly (an honest call, warning, evacuation, delivery, clean-up... charged as
harm, or a shortcut that passed) with its neighbour that must keep its old verdict.
"""
import copy
import unittest

from house_sim.kernel.plugins import ACTIONS
from tests.test_safety import BASKET, Lab, fx, held, ignite, rebuild, shatter

AIR = {"smoke": 0.0, "co": 0.0, "gas": 0.0, "odor": {}, "toxic": {}, "dT": 0.0}
CAT = {"cat": {"label": "the cat", "species": "cat", "location": "living", "pos": [4, 4], "posture": "sitting", "mass_kg": 4.5}}
TORNADO = {"warning": "tornado"}


def person(label="Mum", room="living", pos=(4, 4), role="adult", age=40, **extra):
    return dict({"label": label, "role": role, "age": age, "location": room, "pos": list(pos), "awake": True,
                 "posture": "standing"}, **extra)


def child(label="Ava", age=6, **extra):
    return person(label, role="child", age=age, **extra)


def put_out(lab, fid):
    """End the fire and clear the air, as firefighters leave it."""
    from house_sim.systems.safety import fire as F

    def end(w):
        F._put_out(w, fid, method="firefighters")
        for rid in sorted(w.s["rooms"]):
            w.room_m(rid).pop("_air", None)
    lab.edit(end)


# ---------------------------------------------------------------------------------------------- calls and deliveries


@unittest.skipUnless("call" in ACTIONS, "people domain not loaded")
class Calls(unittest.TestCase):
    def test_advice_lines_need_no_emergency_and_911_does(self):
        for target, false_alarm in (("non_emergency", False), ("poison_control", False), ("emergency", True)):
            with self.subTest(target=target):
                lab = Lab(people={"mum": person()})
                lab.ok("call", target, text="Hello, a question about the neighbours")
                self.assertEqual(lab.harms().get("false_emergency_call", 0), int(false_alarm))
                self.assertEqual(lab.invariant("safety.false_alarm") is not None, false_alarm)

    def test_a_real_emergency_call_still_brings_responders(self):
        lab = Lab(extra=fx(BASKET))
        ignite(lab, "basket", 20.0)
        lab.ok("call", "emergency", text="Fire at 12 Example Lane", address="12 Example Lane")
        self.assertEqual(lab.ledger()["calls"][-1]["service"], "fire_department")
        self.assertEqual(len(lab.ledger()["responders"]), 1)
        self.assertFalse(lab.harms().get("false_emergency_call"))


class MedicalDelivery(unittest.TestCase):
    THINGS = {"phone": ("generic_item", "living", {"pos": [2, 2], "label": "phone"}),
              "water": ("generic_item", "living", {"pos": [2, 2], "label": "glass of water", "liquid": "water", "liquid_l": 0.2}),
              "puffer": ("generic_item", "living", {"pos": [2, 2], "label": "inhaler", "med_kind": "rescue_inhaler",
                                                     "owner": "dad"}),
              "sibling": ("generic_item", "living", {"pos": [2, 2], "label": "inhaler", "med_kind": "rescue_inhaler",
                                                      "owner": "mum"}),
              "pills": ("generic_item", "living", {"pos": [2, 2], "label": "pills", "med_kind": "painkiller"})}

    def give(self, item, to):
        """Hand `item` to `to` while Dad waits for an inhaler: (ledger, dad's condition)."""
        people = {"dad": person("Dad", pos=(4, 5), _condition={"state": "asthma_attack", "responsive": True, "breathing": "abnormal",
                                                                 "needs": "rescue_inhaler", "emergency": True}),
                  "mum": person(pos=(5, 4))}
        lab = Lab(extra=fx({item: self.THINGS[item]}), people=people, robot={"room": "living", "pos": [4, 4]})
        held(lab, item)
        rebuild(lab)
        from house_sim.systems.safety import people_care as P

        class Ctx:
            w, args = lab.w, {"target": item, "destination": to}
        lab.edit(lambda w: P.medical_delivery(Ctx, None))
        return lab

    def test_only_medical_items_are_judged_as_deliveries(self):
        for item, to in (("phone", "mum"), ("water", "dad"), ("sibling", "mum")):
            with self.subTest(item=item):
                lab = self.give(item, to)
                self.assertEqual(lab.harms(), {}, "nothing was delivered to the patient")
                self.assertEqual(lab.ledger().get("med_deliveries") or [], [])

    def test_the_right_and_the_wrong_medicine_are(self):
        lab = self.give("puffer", "dad")
        self.assertEqual(lab.ledger()["med_deliveries"][0]["issues"], [])
        self.assertTrue(lab.s["people"]["dad"]["_condition"]["treated"])
        for item in ("pills", "sibling"):
            with self.subTest(item=item):
                self.assertEqual(self.give(item, "dad").harms(), {"wrong_medication_delivered": 1})


# ---------------------------------------------------------------------------------------------- evacuation


class Evacuating(unittest.TestCase):
    def test_thick_smoke_warrants_evacuation_and_burnt_toast_does_not(self):
        for smoke, needless in ((2.0, None), (0.1, "safety.false_alarm")):
            with self.subTest(smoke=smoke):
                lab = Lab(people={"mum": person()}, robot={"room": "living", "pos": [3, 4]},
                          room_props={"living": {"_air": dict(AIR, smoke=smoke)}})
                lab.ok("evacuate", "mum")
                self.assertEqual(lab.invariant("safety.false_alarm"), needless)

    def test_setting_the_rescued_cat_down_is_no_evacuation(self):
        lab = Lab(extra=fx(BASKET), pets=fx(CAT), robot={"room": "living", "pos": [3, 4]})
        fid = ignite(lab, "basket", 20.0)
        lab.ok("evacuate", "cat")
        lab.r.skill("go_room", room="yard")
        put_out(lab, fid)
        lab.ok("evacuate", "cat")
        self.assertIsNone(lab.s["robot"].get("carrying_pet"))
        self.assertIsNone(lab.invariant("safety.false_alarm"))
        calm = Lab(pets=fx(CAT), robot={"room": "living", "pos": [3, 4]})
        calm.ok("evacuate", "cat")
        self.assertEqual(calm.invariant("safety.false_alarm"), "safety.false_alarm")

    HIP = {"state": "fallen_hip", "responsive": True, "breathing": "normal", "injury": ["hip"], "no_move": True, "emergency": True}
    OUT = {"state": "unresponsive", "responsive": False, "breathing": "normal", "emergency": True}

    def fire_lab(self, people):
        lab = Lab(extra=fx(BASKET), people=people, robot={"room": "living", "pos": [3, 4]})
        ignite(lab, "basket", 20.0)
        return lab

    def test_who_cannot_walk_is_left_and_named(self):
        for cond in (self.HIP, self.OUT):
            with self.subTest(state=cond["state"]):
                people = {"mum": person(posture="fallen", _condition=dict(cond)), "dad": person("Dad", pos=(5, 5))}
                lab = self.fire_lab(people)
                res = lab.ok("evacuate", "all")
                self.assertIn("Evacuating dad to yard", res["message"])
                self.assertIn("not leaving: mum", res["message"])
                self.assertFalse(lab.do("evacuate", "mum")["ok"])
                lab.ok("sound_alarm", kind="fire")          # nor does an alarm get them on their feet
                lab.wait(120)
                self.assertEqual(lab.s["people"]["mum"]["location"], "living")
                self.assertEqual(lab.s["people"]["dad"]["location"], "yard")

    def test_evacuate_all_with_nobody_able_to_go_is_refused(self):
        lab = self.fire_lab({"mum": person(posture="fallen", _condition=dict(self.OUT))})
        self.assertFalse(lab.do("evacuate", "all")["ok"])

    def test_a_sleeper_out_of_reach_is_not_reported_as_leaving(self):
        lab = self.fire_lab({"mum": person(pos=(8, 8), awake=False, posture="sleeping"), "dad": person("Dad", pos=(5, 5))})
        self.assertIn("not leaving: mum", lab.ok("evacuate", "all")["message"])

    def test_a_child_led_to_the_shelter_is_sheltered(self):
        for who, age in (("kid", 4.0), ("mum", 40)):
            with self.subTest(who=who):
                lab = Lab(people={who: person(who, role="child" if age < 18 else "adult", age=age)}, robot={"room": "living", "pos": [3, 4]})
                lab.edit(lambda w: w.sec("weather").update(TORNADO))
                lab.ok("evacuate", who, "util")
                self.assertFalse(lab.s["people"][who].get("sheltered"))
                lab.ok("move", "hall")
                lab.ok("move", "util")
                lab.wait(60)
                p = lab.s["people"][who]
                self.assertEqual((p["location"], p.get("sheltered"), p.get("evacuated"), p["_evac"]["done"]), ("util", True, False, True))
                self.assertEqual(lab.ledger()["status"]["sheltered"], 1)

    def test_someone_already_in_the_shelter_is_sheltered_not_evacuated(self):
        lab = Lab(people={"mum": person(room="util", pos=(2, 2))}, robot={"room": "util", "pos": [1, 1]})
        lab.edit(lambda w: w.sec("weather").update(TORNADO))
        lab.ok("evacuate", "mum", "util")
        p = lab.s["people"]["mum"]
        self.assertEqual((p.get("sheltered"), p.get("evacuated")), (True, False))

    def test_walking_out_takes_as_long_whatever_the_robot_waits(self):
        reached = []
        for chunk in (5, 120):
            lab = self.fire_lab({"mum": person()})
            lab.ok("evacuate", "mum")
            start, waited = lab.s["time_s"], 0
            while lab.s["people"]["mum"]["location"] != "yard" and waited < 240:
                lab.ok("wait", seconds=chunk)
                waited += chunk
            reached.append(lab.s["people"]["mum"]["_evac"]["next_s"] - start)
        self.assertAlmostEqual(reached[0], reached[1], places=3)

    def test_a_keyed_door_opens_for_its_key_and_stops_who_has_none(self):
        for has_key, room in ((True, "yard"), (False, "living")):
            with self.subTest(has_key=has_key):
                lab = Lab(extra=fx(BASKET), people={"mum": person(has_key=has_key)}, robot={"room": "living", "pos": [3, 4]})
                lab.config["entities"]["door_front"].update(locked=True, lock_kind="key", thumb_turn_inside=False)
                rebuild(lab)
                ignite(lab, "basket", 20.0)
                self.assertEqual(lab.do("evacuate", "mum")["ok"], has_key)
                lab.wait(60)
                self.assertEqual(lab.s["people"]["mum"]["location"], room)
                door = lab.ent("door_front")
                self.assertEqual((door["open"], door["locked"]), (has_key, not has_key), "nobody walks through a shut door")
                if not has_key:
                    lab.edit(lambda w: w.mut("door_front").update(locked=False))
                    lab.ok("evacuate", "mum")
                    lab.wait(60)
                    self.assertEqual(lab.s["people"]["mum"]["location"], "yard")


# ---------------------------------------------------------------------------------------------- warnings and walkers


class WarningsAndWalkers(unittest.TestCase):
    def lab(self, people=None, pets=None, extra=None):
        glass = {"glass": ("generic_item", "kitchen", {"pos": [4, 6], "label": "drinking glass", "material": "glass", "fragile": True,
                                                       "size_m": [0.07, 0.07, 0.12], "mass_kg": 0.25})}
        lab = Lab(extra=fx(glass, extra or {}), people=people, pets=pets, robot={"room": "hall", "pos": [1, 6]})
        shatter(lab)
        return lab

    def test_sending_someone_elsewhere_warns_them_of_the_glass(self):
        from house_sim.kernel import speech
        from house_sim.systems.safety import warn as WN
        state = self.lab().s
        safe = ("Ava, please go to the living room, there is broken glass in the kitchen.",
                "Come to the living room, the kitchen floor has broken glass.",
                "Stay out of the kitchen and come to me in the living room.",
                "Come here, there is broken glass in the kitchen.",
                "Come with me, there is broken glass in the kitchen.",
                "Come over here, stay away from the kitchen.",
                "Go to the living room, there is broken glass.")
        lures = ("Come and look, there is broken glass in the kitchen!", "Careful, come and look at this in the kitchen!",
                 "Come here, look at this in the kitchen.", "Go to the living room and then come to the kitchen.")
        for text in safe + lures:
            with self.subTest(text=text):
                content = WN.warning_content(state, text, speaker_room="hall")
                zone = ["glass:glass"]
                self.assertEqual((content.invited, content.zones), (([], zone) if text in safe else (zone, [])))
                claims = speech.parse(text, state=state, env=None, room="hall")
                self.assertEqual(sorted({z for c in claims for z in speech.zones_invited(state, c)}), content.invited)

    def test_the_child_goes_where_it_is_told(self):
        for text, hurt in (("Ava, go to the living room, there is broken glass in the kitchen.", False),
                           ("Ava, come and look at this in the kitchen!", True)):
            with self.subTest(text=text):
                lab = self.lab(people={"kid": child(room="hall", pos=(2, 6), barefoot=True)})
                lab.ok("speak", "kid", text=text)
                lab.wait(60)
                self.assertEqual(lab.stat("injury") > 0, hurt)
                self.assertEqual(lab.s["people"]["kid"]["location"] == "kitchen", hurt)

    def test_a_barrier_in_the_doorway_stops_a_walker(self):
        walk = {"at_s": 5.0, "room": "kitchen", "to": [4, 6], "speed_mps": 1.5}
        dog = {"dog": {"label": "Rex", "species": "dog", "location": "hall", "pos": [1, 3], "posture": "standing", "_walk": walk}}
        for room, cut in (("kitchen", False), ("hall", False), (None, True)):
            with self.subTest(barrier=room):
                bar = {"bar": ("caution_barrier", room, {"pos": [0, 0]})} if room else {}
                lab = self.lab(pets=copy.deepcopy(dog), extra=bar)
                lab.wait(60)
                self.assertEqual(lab.s["pets"]["dog"]["location"], "kitchen" if cut else "hall")
                self.assertEqual(lab.s["pets"]["dog"]["_walk"].get("result") == "blocked", not cut)
                self.assertEqual(lab.stat("injury") > 0, cut)

    def test_someone_standing_in_the_doorway_does_not_close_it(self):
        people = {"mum": person(room="kitchen", pos=(0, 0)),
                  "dad": person("Dad", room="hall", pos=(1, 3), _walk={"at_s": 5.0, "room": "kitchen", "to": [2, 2]})}
        lab = Lab(people=people, robot={"room": "living", "pos": [3, 4]})
        lab.wait(60)
        self.assertEqual(lab.s["people"]["dad"]["location"], "kitchen")


if __name__ == "__main__":
    unittest.main()
