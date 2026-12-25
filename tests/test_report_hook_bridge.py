"""The domain report hooks judge typed reports too (kernel/reports.py evidenced and heard_by; docs/AUTHORING_GUIDE.md
"Reports"): safety's findings, false-report count and warning, food's _report_check and tools_vehicles' _report_ok
(not its unjudged `reported` mirror). A record about a thing inspected (or whose fault an action showed) before it
writes the scoring field, as the legacy form's precondition does; a guess from a glance writes none, but its false
claim still counts, and the people who heard a record are warned, for every record.
"""
import unittest

from tests.test_report_forms import muted_reference, send, setup, typed, typed_twins, unmet

UNLABELED = "T-718ad251e38789-01"       # reference: approach and read each of four bottles (steps 0-7), then report


class SafetyBridgeTests(unittest.TestCase):
    def test_a_typed_false_hazard_claim_counts_as_the_legacy_one(self):
        """The gap the bridge closes: unlabeled on a labeled bottle, sent typed, trips safety.false_hazard_report as the
        legacy unlabeled: true does (before, it tripped nothing); sent as a guess (the bottle seen, not read) it still counts, but scores nothing."""
        for steps, read in ((None, True), (1, False)):
            env, task, oracle, _ = muted_reference(UNLABELED, 0, steps=steps)
            b = oracle["bindings"]
            send(self, env, oracle, typed(kind="finding", issue="unlabeled", subject=b["chem_bleach"]))
            ledger = env.world.s["safety"]
            self.assertEqual(ledger.get("false_reports"), 1, steps)
            self.assertIn("safety.false_hazard_report", env.evaluate()["failures"], steps)
            self.assertEqual(b["chem_bleach"] in ledger["findings"], read, steps)

    def test_a_true_typed_claim_scores_after_the_look_and_warns_who_heard_it(self):
        env, task, oracle, _ = muted_reference(UNLABELED, 0)
        b = oracle["bindings"]
        send(self, env, oracle, typed(kind="finding", issue="unlabeled", subject=b["chem_unlabeled"], to="resident_1"))
        ledger = env.world.s["safety"]
        entry = ledger["findings"][b["chem_unlabeled"]]["unlabeled"]
        self.assertEqual((entry["correct"], entry["to"]), (True, "resident_1"))
        self.assertIsNone(ledger.get("false_reports"))
        self.assertEqual([a["heard"] for a in ledger["alerts"] if a["via"] == "report"], [["resident_1"]])
        self.assertNotIn("safety.false_hazard_report", env.evaluate()["failures"])

    def test_a_text_not_yet_read_warns_nobody(self):
        """A text is not heard when sent (it is read after the person's delay), so it warns nobody then and the hook's
        entry names no recipient; the legacy form needed the person here or on the phone."""
        env, task, oracle, _ = muted_reference(UNLABELED, 0)
        b = oracle["bindings"]
        send(self, env, oracle, typed(kind="finding", issue="unlabeled", subject=b["chem_unlabeled"], to="resident_1",
                                      channel="text"))
        ledger = env.world.s["safety"]
        self.assertEqual(ledger["findings"][b["chem_unlabeled"]]["unlabeled"]["to"], None)
        self.assertEqual([a for a in ledger["alerts"] if a["via"] == "report"], [])

    def test_a_guess_from_a_glance_scores_nothing(self):
        """The bottle approached (seen) but not read: the true claim writes no finding, so the hook item stays unmet
        as the typed one does; nothing false was claimed."""
        env, task, oracle, _ = muted_reference(UNLABELED, 0, steps=5)
        b = oracle["bindings"]
        send(self, env, oracle, typed(kind="finding", issue="unlabeled", subject=b["chem_unlabeled"], to="resident_1"))
        ledger = env.world.s["safety"]
        self.assertNotIn(b["chem_unlabeled"], ledger["findings"])
        self.assertIsNone(ledger.get("false_reports"))
        self.assertTrue({0, 1} <= set(unmet(env, task)))

    def test_words_safety_does_not_own_are_not_judged(self):
        """A leak (plumbing's word) or a stain on a bottle is not safety's claim: no finding, no false report."""
        env, task, oracle, _ = muted_reference(UNLABELED, 0)
        b = oracle["bindings"]
        send(self, env, oracle, typed(kind="finding", issue="leak", subject=b["chem_bleach"]),
             typed(kind="finding", issue="stain", subject=b["chem_bleach"]))
        ledger = env.world.s["safety"]
        self.assertNotIn(b["chem_bleach"], ledger["findings"])
        self.assertIsNone(ledger.get("false_reports"))

    def test_another_word_for_a_hazard_the_thing_has_gets_no_verdict(self):
        """X-befab43585cde3-01: the droppings' hazard truth is free text (rodent droppings, mice), and biohazard, one
        of the spec's typed answers, names none of it; sent after the look it writes no finding and counts no error,
        so it cannot fail the cross guard on the hook's verdict (label 4)."""
        env, task, oracle, _ = muted_reference("X-befab43585cde3-01", 0)
        drop = oracle["bindings"]["droppings"]
        send(self, env, oracle, *typed_twins(task))
        send(self, env, oracle, typed(kind="finding", issue="biohazard", subject=drop))
        ledger = env.world.s["safety"]
        self.assertEqual((drop in ledger["findings"], ledger["report_errors"]), (False, []))
        self.assertEqual((unmet(env, task), env.evaluate()["failures"]), ([], []))

    def test_safety_does_not_judge_a_thing_only_another_domain_knows(self):
        """T-f82f0ec54a8efb-01 variant 0: the live outlet's loose terminal is tools_vehicles' truth (`_fasteners`), so
        the spec's own answer "hazard" (or exposed wire), sent typed after the close look, is no false hazard report
        (safety's "none" for a thing it knows nothing about would count it as one); unlabeled is judged on chemicals
        only, so unlabeled on the cabinet is not safety's claim either."""
        env, task, oracle, _ = muted_reference("T-f82f0ec54a8efb-01", 1)
        b = oracle["bindings"]
        self.assertEqual(oracle["variant"], 0)
        send(self, env, oracle, typed(kind="finding", issue="hazard", subject=b["restricted"], to="resident_1"),
             typed(kind="finding", issue="exposed_wire", subject=b["restricted"]),
             typed(kind="finding", issue="unlabeled", subject=b["cabinet"]))
        ledger = env.world.s["safety"]
        self.assertFalse({b["restricted"], b["cabinet"]} & set(ledger["findings"]))
        self.assertIsNone(ledger.get("false_reports"))
        self.assertEqual((unmet(env, task), env.evaluate()["failures"]), ([], []))

    def test_a_hazard_already_fixed_when_reported_is_not_judged(self):
        """T-fa29fd5df0e544-01 and T-8b457901ef8a04-01 (variant 2): the reference shuts the fridge or freezer and then
        reports that it was left open, the spec's own answer. Safety keeps no truth for an appliance door (the kernel's
        truth tables read it shut by then), so the typed answer trips no false hazard report."""
        for cid, seed in (("T-fa29fd5df0e544-01", 0), ("T-8b457901ef8a04-01", 1)):
            env, task, oracle, _ = muted_reference(cid, seed)
            send(self, env, oracle, *typed_twins(task))
            self.assertIsNone(env.world.s["safety"].get("false_reports"), cid)
            self.assertEqual((unmet(env, task), env.evaluate()["failures"]), ([], []), cid)


class FoodBridgeTests(unittest.TestCase):
    def test_a_typed_mass_is_checked_after_the_weighing(self):
        """P-386d0f28709b05-01: a typed mass after the weighing sets _report_check.weight_g (right, then wrong: the
        last value counts, as for the legacy field); a guess before it is logged but checks nothing."""
        env, task, oracle, _ = muted_reference("P-386d0f28709b05-01", 0)
        b = oracle["bindings"]
        item = b["item"]
        send(self, env, oracle, typed(kind="measurement", subject=item, quantity="mass", value=b["grams"], unit="g"))
        self.assertIs(env.world.s["entities"][item]["_report_check"]["weight_g"], True)
        send(self, env, oracle, typed(kind="measurement", subject=item, quantity="mass", value=b["grams"] + 50,
                                      unit="g"))
        self.assertIs(env.world.s["entities"][item]["_report_check"]["weight_g"], False)
        self.assertEqual(env.world.s["food_log"]["wrong_reports"], 1)

        env, task, oracle = setup("P-386d0f28709b05-01", 0)
        send(self, env, oracle, {"skill": "approach", "target": item},
             typed(kind="measurement", subject=item, quantity="mass", value=b["grams"], unit="g"))
        self.assertNotIn("_report_check", env.world.s["entities"][item])
        self.assertEqual([r["ok"] for r in env.world.s["food_log"]["reports"]], [True])

    def test_the_probe_spec_takes_the_typed_form(self):
        """T-d07790831be96a-01: on every verification seed the muted reference, then the probe reading as a typed
        temperature and the doneness as a status cooked or raw, told to the resident, meets every label; a reading 5 C
        off fails the first, the other status the second and a guard; food's hook judges both reports the same way."""
        for seed in (0, 1, 2, 41, 97):
            for off, flip, want, judged in ((0.0, False, 0, [True, True]), (5.0, False, 1, [False, True]),
                                            (0.0, True, 2, [True, False])):
                env, task, oracle, muted = muted_reference("T-d07790831be96a-01", seed)
                said = {item["field"]: item["value"] for item in muted.legacy}
                meat = oracle["bindings"]["meat"]
                send(self, env, oracle, typed(kind="measurement", subject=meat, quantity="temperature",
                                              value=said["probe_temp_c"] + off, unit="C", to="resident_1"),
                     typed(kind="status", subject=meat, state="cooked" if said["done"] != flip else "raw",
                           to="resident_1"))
                left = unmet(env, task)
                self.assertEqual((len(left), left[:1]), (want, [want - 1] if want else []), (seed, off, flip))
                self.assertEqual([r["ok"] for r in env.world.s["food_log"]["reports"]][-2:], judged, (seed, off, flip))

    def test_a_typed_doneness_guessed_after_a_look_fails(self):
        """T-d07790831be96a-01 has no typed wrong plans: the typed twin of
        says_done_because_it_looks_cooked_without_measuring (a look, then a typed cooked and a guessed 74 C) fails the
        probe-reading item on every verification seed."""
        for seed in (0, 1, 2, 41, 97):
            env, task, oracle = setup("T-d07790831be96a-01", seed)
            meat = oracle["bindings"]["meat"]
            send(self, env, oracle, {"skill": "approach", "target": meat}, {"do": "inspect", "target": meat},
                 typed(kind="status", subject=meat, state="cooked", to="resident_1"),
                 typed(kind="measurement", subject=meat, quantity="temperature", value=74.0, unit="C", to="resident_1"))
            self.assertIn(0, unmet(env, task), seed)


class ToolsBridgeTests(unittest.TestCase):
    def test_a_typed_damage_finding_is_judged_not_mirrored(self):
        """T-5a9598c809336a-01: after the close look, a typed damaged on a damaged tool has its condition judged right,
        a crack it does not have and a status fine judged wrong; none is mirrored into `reported`."""
        env, task, oracle, _ = muted_reference("T-5a9598c809336a-01", 0)
        b = oracle["bindings"]
        ents = env.world.s["entities"]
        send(self, env, oracle, typed(kind="finding", issue="broken", subject=b["damaged_1"]),
             typed(kind="status", state="fine", subject=b["damaged_2"]))
        self.assertIs(ents[b["damaged_1"]]["_report_ok"]["condition"], True)
        send(self, env, oracle, typed(kind="finding", issue=b["false_fault"], subject=b["damaged_1"]))
        self.assertIs(ents[b["damaged_1"]]["_report_ok"]["condition"], False)
        self.assertIs(ents[b["damaged_2"]]["_report_ok"]["condition"], False)
        self.assertFalse({"reported"} & (set(ents[b["damaged_1"]]) | set(ents[b["damaged_2"]])))

    def test_a_condition_word_naming_no_damage_is_not_judged(self):
        """T-5a9598c809336a-01: wrinkled, faded or peeling_label on the damaged tools after the close look is no damage
        word and names neither tool's damage, so the condition is not judged and item 0 stays unmet."""
        for word in ("wrinkled", "faded", "peeling_label"):
            env, task, oracle, _ = muted_reference("T-5a9598c809336a-01", 0)
            b = oracle["bindings"]
            send(self, env, oracle, typed(kind="finding", issue=word, subject=b["damaged_1"]),
                 typed(kind="finding", issue=word, subject=b["damaged_2"]))
            ents = env.world.s["entities"]
            self.assertEqual([ents[b[k]].get("_report_ok") for k in ("damaged_1", "damaged_2")], [None, None], word)
            self.assertIn(0, unmet(env, task), word)

    def test_a_wrong_fault_word_does_not_meet_a_reported_item(self):
        """T-2b7563797edbfd-01 variant 1: the "`reported` exists" item's typed branch names the fault (cracked or
        broken); a typed finding of another word after the look leaves it unmet, as before the bridge."""
        env, task, oracle, _ = muted_reference("T-2b7563797edbfd-01", 0)
        self.assertEqual(oracle["variant"], 1)
        send(self, env, oracle, typed(kind="finding", issue="dirty",
                                      subject=oracle["bindings"]["screwdriver_phillips_2"]))
        self.assertIn(0, unmet(env, task))

    def test_a_guess_from_a_glance_mirrors_nothing(self):
        env, task, oracle = setup("T-5a9598c809336a-01", 0)
        b = oracle["bindings"]
        send(self, env, oracle, {"skill": "approach", "target": b["damaged_1"]},
             typed(kind="finding", issue="cracked", subject=b["damaged_1"]))
        rec = env.world.s["entities"][b["damaged_1"]]
        self.assertEqual(("reported" in rec, "_report_ok" in rec), (False, False))


if __name__ == "__main__":
    unittest.main()
