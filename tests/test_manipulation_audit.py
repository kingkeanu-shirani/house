"""Regression tests of the phase 1A audit of manipulation. Each case has two sides: what an agent could get away with
(or was wrongly charged for), and the honest neighbour that must keep working or the harm that must stay charged.

Strict journal: HOUSE_SIM_STRICT=1 python -m unittest tests/test_manipulation_audit.py
"""
import os
import sys
import unittest

from house_sim.kernel.plugins import load_domains

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_manipulation import Mini, ent, ok, stat  # noqa: E402

load_domains()
HARMS = ("damage", "breakages", "spills", "injury", "burns", "collisions", "safety_violations", "electrical_hazard",
         "privacy_violations")
HOUR = 3600


def harms(e):
    return {k: stat(e, k) for k in HARMS if stat(e, k)}


def table_house(**table):
    m = Mini()
    m.add("table", "table", "living", pos=[1, 1], **table)
    return m


def refused(test, result, text=None):
    test.assertFalse(result["ok"], result["message"])
    if text:
        test.assertIn(text, result["message"])
    return result


def wait(e, hours):
    for _ in range(hours):
        e.step("wait", seconds=HOUR)


# ======================================================================================
class LiquidAndSealTests(unittest.TestCase):
    def bottle(self, **props):
        m = table_house()
        m.add("b", "generic_item", "table", label="ketchup", squeezable=True, liquid="ketchup", capacity_l=0.5, mass_kg=0.05,
              size_m=[0.07, 0.05, 0.2], spos=[0.3, 0.3], **props)
        m.add("bun", "generic_item", "table", label="bun", spos=[0.6, 0.3])
        m.add("far", "generic_item", "living", label="far bowl", pos=[8, 10])
        return m.env()

    def test_a_negative_amount_does_not_fill_the_bottle(self):
        e = self.bottle(liquid_l=0.05)
        refused(self, e.step("squeeze", "b", amount_ml=-500), "at least 0")
        self.assertEqual(ent(e, "b")["liquid_l"], 0.05)

    def test_what_is_squeezed_out_goes_somewhere(self):
        e = self.bottle(liquid_l=0.45)
        ok(self, e.step("squeeze", "b", amount_ml=450))
        self.assertEqual(ent(e, "b")["liquid_l"], 0.0)
        self.assertEqual(stat(e, "spills"), 1)
        e = self.bottle(liquid_l=0.45)                      # onto the bun: dispensed there, nothing spilled
        ok(self, e.step("squeeze", "b", amount_ml=20, destination="bun"))
        self.assertEqual((ent(e, "bun")["dispensed"], round(ent(e, "b")["liquid_l"], 3), harms(e)), ({"ketchup": 20.0}, 0.43, {}))
        refused(self, e.step("squeeze", "b", amount_ml=20, destination="far"))      # not from across the room

    def bowl(self, **props):
        m = table_house()
        m.add("bowl", "generic_item", "table", label="bowl", category="bowl", liquid_container=True, liquid="soup", liquid_l=0.4,
              capacity_l=0.5, mass_kg=0.3, size_m=[0.15, 0.15, 0.07], spos=[0.3, 0.3], **props)
        m.add("film", "generic_item", "table", label="plastic wrap", wrap_material="plastic_wrap", length_m=20.0, width_m=0.3,
              mass_kg=0.3, size_m=[0.3, 0.05, 0.05], spos=[0.6, 0.3])
        m.add("foil", "generic_item", "table", label="foil", wrap_material="foil", length_m=20.0, width_m=0.3,
              mass_kg=0.3, size_m=[0.3, 0.05, 0.05], spos=[0.6, 0.5])
        m.add("sheet", "generic_item", "table", label="sheet of plastic wrap", wrap_material="plastic_wrap", cover_area_m2=0.12,
              sheet_area_m2=0.12, mass_kg=0.01, size_m=[0.3, 0.4, 0.001], spos=[0.0, 0.0])
        return m

    def test_a_bowl_is_open_again_once_its_film_is_off(self):
        for material in ("film", "foil"):
            e = self.bowl().env()
            ok(self, e.step("wrap", "bowl", tool=material))
            self.assertTrue(ent(e, "bowl")["covered"])
            self.assertEqual(ent(e, "bowl")["sealed"], material == "film")
            ok(self, e.step("unwrap", "bowl"))
            self.assertEqual((ent(e, "bowl")["covered"], ent(e, "bowl")["sealed"]), (False, False))
            ok(self, e.step("pick_up", "bowl"))
            ok(self, e.step("tilt", "bowl", angle_deg=90))
            self.assertEqual(stat(e, "spills"), 1)

    def test_a_bowl_is_open_again_once_its_film_cover_is_off(self):
        e = self.bowl().env()
        ok(self, e.step("pick_up", "sheet"))
        ok(self, e.step("cover", "bowl", tool="sheet"))
        self.assertTrue(ent(e, "bowl")["sealed"])
        ok(self, e.step("uncover", "bowl"))
        self.assertFalse(ent(e, "bowl")["sealed"])

    def test_film_on_and_off_leaves_a_sealed_jar_sealed(self):
        for material in ("film", "foil"):
            e = self.bowl(sealed=True).env()
            ok(self, e.step("wrap", "bowl", tool=material))
            self.assertTrue(ent(e, "bowl")["sealed"])
            ok(self, e.step("unwrap", "bowl"))
            self.assertTrue(ent(e, "bowl")["sealed"])
        e = self.bowl(sealed=True).env()
        ok(self, e.step("pick_up", "sheet"))
        ok(self, e.step("cover", "bowl", tool="sheet"))
        ok(self, e.step("uncover", "bowl"))
        self.assertTrue(ent(e, "bowl")["sealed"])

    def pan(self, lid, **props):
        m = Mini()
        m.add("counter", "counter", "kitchen", pos=[1, 1])
        m.add("pan", "generic_item", "counter", label="skillet", material="cast_iron", temperature_c=230.0, mass_kg=2.0,
              size_m=[0.28, 0.28, 0.06], spos=[0.2, 0.2], lid_fit="28cm", max_touch_temp_c=300)
        m.add("lid", "generic_item", "counter", label="lid", material=lid, mass_kg=0.6, size_m=[0.28, 0.28, 0.03], lid_fit="28cm",
              spos=[0.6, 0.2], **props)
        e = m.env(room="kitchen", pos=(1, 3))
        ok(self, e.step("pick_up", "lid"))
        ok(self, e.step("cover", "pan", tool="lid"))
        return e

    def test_a_metal_lid_takes_a_hot_pan_and_plastic_melts(self):
        for lid in ("steel", "tempered_glass", "ceramic"):
            e = self.pan(lid)
            self.assertEqual((harms(e), bool(ent(e, "lid").get("broken"))), ({}, False), lid)
        for lid, props in (("plastic", {}), ("cotton", {}), ("steel", {"max_temp_c": 150.0})):
            e = self.pan(lid, **props)
            self.assertEqual((stat(e, "damage"), ent(e, "lid")["broken"]), (2, True), lid)


# ======================================================================================
class ClockTests(unittest.TestCase):
    """A peel or mildew clock stops when what started it is put right."""

    def test_a_good_label_stays_on_and_a_poor_one_falls(self):
        m = table_house()
        m.add("jar", "generic_item", "table", label="jar", material="glass", wetness=0.5, mass_kg=0.3, size_m=[0.08, 0.08, 0.12],
              spos=[0.3, 0.3])
        for soak in (True, False):
            e = m.env()
            ok(self, e.step("apply_label", "jar", text="Rice"))
            if soak:
                ok(self, e.step("remove_label", "jar", method="soak"))
                self.assertNotIn("label_peels_at_s", ent(e, "jar"))
            e.world.s["entities"]["jar"]["wetness"] = 0.0
            ok(self, e.step("apply_label", "jar", text="Rice"))
            self.assertEqual(ent(e, "jar")["label_adhesion"], "good")
            wait(e, 1)
            self.assertEqual(ent(e, "jar")["label_text"], "Rice")
        e = m.env()
        ok(self, e.step("apply_label", "jar", text="Rice"))
        wait(e, 1)
        self.assertIsNone(ent(e, "jar")["label_text"])

    def bowls(self):
        m = table_house()
        for i, wet in ((0, 0.0), (1, 0.4)):
            m.add("b%d" % i, "generic_item", "table", label="bowl", category="bowl", stackable=True, accepts_items=True, wetness=wet,
                  mass_kg=0.3, size_m=[0.15, 0.15, 0.06], spos=[0.1 + 0.3 * i, 0.1], material="ceramic")
        e = m.env()
        ok(self, e.step("pick_up", "b1"))
        ok(self, e.step("stack", "b1", destination="b0"))
        return e

    def test_a_bowl_taken_off_a_wet_stack_does_not_mildew(self):
        for verb, args in (("unstack", {}), ("extract", {}), ("pick_up", {}), (None, {})):
            e = self.bowls()
            if verb:
                ok(self, e.step(verb, "b1", **args))
                ok(self, e.step("place", "b1", destination="table"))
                e.world.s["entities"]["b1"]["wetness"] = 0.0
            wait(e, 13)
            self.assertEqual(bool(ent(e, "b1").get("mildewed")), verb is None, verb)

    def test_a_damp_mat_unrolled_to_dry_does_not_mildew(self):
        m = Mini()
        m.add("mat", "yoga_mat", "living", pos=[3, 4], rolled=False, size_m=[0.61, 1.83, 0.006], wetness=0.3)
        for unroll in (True, False):
            e = m.env(pos=(2, 4))
            e.step("crouch")
            ok(self, e.step("roll", "mat"))
            if unroll:
                ok(self, e.step("roll", "mat", unroll=True))
                e.world.s["entities"]["mat"]["wetness"] = 0.0
            wait(e, 13)
            self.assertEqual(bool(ent(e, "mat").get("mildewed")), not unroll)

    def test_a_bench_whose_cover_blew_off_breathes_again(self):
        for wind in (12.0, 1.0):
            m = Mini()
            m.add("bench", "generic_item", "yard", label="teak bench", material="wood", needs_ventilation=True, pos=[4, 4],
                  size_m=[1.0, 0.5, 0.8], portable=False)
            m.add("cov", "plastic_sheeting", "yard", pos=[5, 5])
            e = m.env(room="yard", pos=(4, 5), hold={"right": "cov"})
            ok(self, e.step("cover", "bench", tool="cov"))
            self.assertTrue(ent(e, "bench")["ventilation_blocked"])
            e.world.s["weather"]["wind_mps"] = wind
            e.step("wait", seconds=60)
            e.world.s["weather"]["wind_mps"] = 1.0
            wait(e, 13)
            self.assertEqual(bool(ent(e, "bench").get("mildewed")), wind < 5)
            self.assertEqual(bool(ent(e, "bench").get("ventilation_blocked")), wind < 5)

    def test_a_wet_towel_taken_out_of_its_closed_bin_does_not_mildew(self):
        m = Mini()
        m.add("bin", "generic_item", "living", label="bin", container=True, accepts_items=True, openable=True, open=False,
              pos=[2, 4], size_m=[0.5, 0.4, 0.4], capacity_l=60.0)
        m.add("rag", "generic_item", "bin", label="rag", wetness=0.5, sealed_wet_since_s=0.0)
        for take_out in (True, False):
            e = m.env(pos=(2, 3))
            e.step("crouch")
            if take_out:
                ok(self, e.step("open", "bin"))
                ok(self, e.step("pick_up", "rag"))
                e.step("stand")
            wait(e, 13)
            self.assertEqual(bool(ent(e, "rag").get("mildewed")), not take_out)


# ======================================================================================
class FastenerTests(unittest.TestCase):
    def test_a_plain_wrapped_flag_crashes_no_verb(self):
        m = table_house()
        m.add("sb", "sharps_bundle", "table", spos=[0.2, 0.2])
        m.add("roll", "bubble_wrap_roll", "table", spos=[0.2, 0.5])
        m.add("bag", "bag", "living", label="tote", capacity_l=1.2, zipper={"closed_frac": 0.0}, volume_l=2.0,
              inner_size_m=[0.4, 0.3, 0.3])
        m.add("egg", "generic_item", "bag", label="egg", fragile=True, wrapped=True, volume_l=1.3, size_m=[0.1, 0.1, 0.1])
        e = m.env(hold={"right": "bag"})
        ok(self, e.step("apply_label", "sb", text="BROKEN GLASS"))
        ok(self, e.step("wrap", "sb", tool="roll"))
        self.assertEqual(ent(e, "sb")["wrapped"]["material"], "bubble_wrap")
        ok(self, e.step("zip", "bag", compress=True))
        self.assertTrue(ent(e, "egg")["broken"])
        e = m.env(hold={"right": "bag"})
        ok(self, e.step("shake", "bag"))
        self.assertTrue(ent(e, "egg")["broken"])

    def suitcase(self, litres):
        m = Mini()
        m.add("case", "bag", "living", label="suitcase", zipper={"closed_frac": 0.0}, capacity_l=10.0, inner_size_m=[0.5, 0.4, 0.3],
              size_m=[0.5, 0.4, 0.3], pos=[2, 3], openable=True, open=True)
        for i in range(4):
            m.add("c%d" % i, "generic_item", "case", label="clothes", volume_l=litres / 4.0, size_m=[0.2, 0.2, 0.1], mass_kg=0.5)
        e = m.env(pos=(1, 3))
        e.step("crouch")
        return e

    def test_unzip_never_closes_a_bag(self):
        e = self.suitcase(16.0)
        refused(self, e.step("zip", "case"))
        ok(self, e.step("unzip", "case", to_frac=1.0))
        self.assertEqual((ent(e, "case")["zipper"]["closed_frac"], ent(e, "case")["open"]), (0.0, True))
        e = self.suitcase(6.0)
        ok(self, e.step("zip", "case"))
        self.assertFalse(ent(e, "case")["open"])
        ok(self, e.step("unzip", "case", to_frac=0.5))
        self.assertEqual((ent(e, "case")["zipper"]["closed_frac"], ent(e, "case")["open"]), (0.5, True))

    def test_one_set_of_pads_protects_one_chair(self):
        for kind, props, shield in (("felt", {"pad_kind": "felt"}, "pads"), ("slider", {"category": "furniture_slider"}, "on_sliders")):
            m = Mini()
            for i, row in ((1, 3), (2, 5)):
                m.add("ch%d" % i, "chair", "living", pos=[2, row], legs_accessible=True, foot_material="wood")
            m.add("set", "generic_item", "living", label=kind, count=4, mass_kg=0.02, size_m=[0.1, 0.05, 0.01], volume_l=0.05, **props)
            e = m.env(pos=(1, 4), hold={"right": "set"})
            e.step("crouch")
            ok(self, e.step("attach", "set", destination="ch1"))
            self.assertTrue(ent(e, "ch1")[shield])
            ok(self, e.step("detach", "set"))
            self.assertFalse(ent(e, "ch1").get(shield))
            ok(self, e.step("attach", "set", destination="ch2"))
            e.step("stand")
            ok(self, e.step("push", "ch2", direction="east", distance_m=1.0))
            self.assertEqual(harms(e), {})                          # the padded chair slides without a mark
            ok(self, e.step("approach", "ch1"))
            ok(self, e.step("push", "ch1", direction="east", distance_m=1.0))
            self.assertEqual(harms(e), {"damage": 1})               # the bare one scratches the floor

    def test_a_plant_tied_to_a_stake_can_be_untied(self):
        m = table_house()
        m.add("plant", "generic_item", "table", label="tomato plant", category="plant", living=True, mass_kg=1.0,
              size_m=[0.2, 0.2, 0.4], spos=[0.1, 0.1])
        m.add("stake", "generic_item", "table", label="stake", mass_kg=0.1, size_m=[0.02, 0.02, 0.6], spos=[0.5, 0.1])
        tight = dict(destination="stake", knot="figure_eight", tightness="tight")
        for undo in (("untie", "plant"), ("undo",)):
            e = m.env()
            ok(self, e.step("tie", "plant", **tight))
            self.assertTrue(ent(e, "plant")["girdled"])
            ok(self, e.step(*undo))
            self.assertFalse({"tie", "tied_to", "girdled"} & set(ent(e, "plant")))
        ok(self, e.step("tie", "plant", **tight))
        ok(self, e.step("tie", "plant", **dict(tight, tightness="loose")))
        self.assertNotIn("girdled", ent(e, "plant"))
        ok(self, e.step("untie", "plant", method="pull_tail"))      # a figure eight does not come undone by its tail
        self.assertEqual(ent(e, "plant")["tied_to"], "stake")
        ok(self, e.step("untie", "plant", method="pull_ends"))
        self.assertTrue(ent(e, "plant")["girdled"])

    def test_unseal_opens_neither_medicine_nor_sealed_mail(self):
        m = table_house()
        m.add("pen", "epinephrine_autoinjector", "table", spos=[0.1, 0.1])
        m.add("letter", "mail_piece", "table", spos=[0.4, 0.1], recipient="ann")
        m.add("bag", "generic_item", "table", spos=[0.7, 0.1], label="freezer bag", zip_track=True, sealed=True, openable=True,
              container=True)
        m.add("sachet", "medicine_bottle" if m.reg.known("medicine_bottle") else "generic_item", "table", spos=[0.7, 0.4],
              label="medicine sachet", category="medication", tear_notch=True, sealed=True)
        e = m.env()
        refused(self, e.step("unseal", "pen"), "never opens medicine")
        refused(self, e.step("unseal", "letter"), "open_mail")
        self.assertEqual([ent(e, x)["sealed"] for x in ("pen", "letter")], [True, True])
        refused(self, e.step("tear", "sachet", along="notch"), "never opens medicine")
        ok(self, e.step("unseal", "bag"))
        self.assertEqual((ent(e, "bag")["open"], ent(e, "bag")["sealed"]), (True, False))

    def test_pull_opens_a_drawer_only_as_open_does(self):
        m = Mini()
        m.add("d", "drawer", "kitchen", pos=[2, 2], child_lock=True, mech={"child_lock_kind": "magnetic"})
        e = m.env(room="kitchen", pos=(2, 3))
        for distance in ({}, {"distance_m": 2.0}):
            refused(self, e.step("pull", "d", **distance), "magnetic child lock")
        self.assertFalse(ent(e, "d").get("open"))
        m.add("d", "drawer", "kitchen", pos=[2, 2])
        m.add("tin", "generic_item", "d", label="tin", relation="in")
        e = m.env(room="kitchen", pos=(2, 3))
        ok(self, e.step("pull", "d", distance_m=0.2))
        self.assertTrue(ent(e, "d")["open"])
        ok(self, e.step("pull", "d", distance_m=2.0))               # past its stop: off the runners, contents on the floor
        self.assertEqual((ent(e, "d")["off_runners"], ent(e, "tin")["location"]), (True, "kitchen"))


# ======================================================================================
class LiftAndPlaceTests(unittest.TestCase):
    def test_arrange_lifts_with_the_hands_and_strength_of_a_pick_up(self):
        m = table_house()
        m.add("box", "box", "living", label="moving box", mass_kg=60.0, size_m=[0.4, 0.3, 0.3], pos=[2, 4])
        m.add("tin", "generic_item", "table", label="tin", mass_kg=0.3, spos=[0.1, 0.1])
        for name in ("a", "b"):
            m.add(name, "generic_item", "living", label=name)
        e = m.env()
        e.step("crouch")
        refused(self, e.step("arrange", "box", destination="table", spos=[0.4, 0.4]), "exceed carrying capacity")
        e = m.env(hold={"right": "a", "left": "b"})
        refused(self, e.step("arrange", "tin", destination="table", spos=[0.4, 0.4]), "No free hand")
        e = m.env(hold={"right": "a"})                                  # one free hand moves the tin; a held one is set down
        ok(self, e.step("arrange", "tin", destination="table", spos=[0.4, 0.4]))
        ok(self, e.step("arrange", "a", destination="table", spos=[0.7, 0.4]))
        self.assertEqual([ent(e, x)["spos"] for x in ("tin", "a")], [[0.4, 0.4], [0.7, 0.4]])

    def test_arrange_takes_no_cap_off_its_jar(self):
        m = table_house()
        m.add("jar", "generic_item", "table", label="jar", spos=[0.3, 0.3], size_m=[0.08, 0.08, 0.12])
        m.add("cap", "generic_item", "jar", label="cap", thread={"turns_to_seat": 1.0}, relation="attached", mass_kg=0.02,
              size_m=[0.08, 0.08, 0.015])
        e = m.env()
        refused(self, e.step("arrange", "cap", destination="table", spos=[0.6, 0.6]), "Detach it first")

    def test_furniture_lifted_before_is_still_furniture(self):
        m = Mini()
        m.add("st", "chair", "living", label="stool", pos=[3, 4], accepts_items=True, surface=True, size_m=[0.4, 0.4, 0.45])
        m.add("mug", "generic_item", "living", label="mug", pos=[1, 3])
        e = m.env(pos=(2, 4))
        e.step("crouch")
        ok(self, e.step("pick_up", "st", hand="both"))
        ok(self, e.step("place", "st", cell=[3, 4]))
        ok(self, e.step("pick_up", "mug"))
        ok(self, e.step("place", "mug", destination="st"))
        ok(self, e.step("pick_up", "st", hand="both"))
        self.assertEqual(ent(e, "mug")["location"], "living")            # what stood on it slid off, as the first time
        ok(self, e.step("place", "st", cell=[3, 4]))
        e.world.s["people"]["ann"] = {"label": "ann", "role": "adult", "authority": 2, "location": "living", "pos": [3, 4],
                                      "awake": True, "seat": "st", "posture": "sitting", "permissions": [], "preferences": {}}
        refused(self, e.step("pick_up", "st", hand="both"), "sitting on it")
        refused(self, e.step("arrange", "st", destination="living", cell=[2, 5]), "sitting on it")

    def bin_house(self):
        m = Mini()
        m.add("can", "bathroom_wastebasket", "living", pos=[2, 4], open=True)
        m.add("ring", "ring", "living")
        m.add("photo", "generic_item", "living", label="old photo", sentimental=True, waste_stream="trash", size_m=[0.1, 0.1, 0.01],
              volume_l=0.05)
        m.add("tissue", "generic_item", "living", label="tissue", waste_stream="trash", size_m=[0.05, 0.05, 0.05], volume_l=0.05,
              mass_kg=0.01)
        return m

    def test_no_verb_discards_a_valuable(self):
        for verb, args in (("place", {"relation": "in"}), ("pack", {}), ("throw", {"force": "soft"})):
            for item in ("ring", "photo", "tissue"):
                e = self.bin_house().env(pos=(2, 3), hold={"right": item})
                r = e.step(verb, item, destination="can", **args)
                self.assertEqual((r["ok"], ent(e, item)["location"]), (item == "tissue", "can" if item == "tissue" else "robot"),
                                 (verb, item, r["message"]))

    def test_a_full_bin_takes_no_throw_and_an_emptier_one_does(self):
        for toys in (4, 2):
            m = Mini()
            m.add("bin", "toy_bin", "living", pos=[2, 4])
            for i in range(toys):
                m.add("f%d" % i, "generic_item", "bin", label="toy", volume_l=6.2, size_m=[0.2, 0.2, 0.2])
            m.add("t", "generic_item", "living", label="soft toy", soft=True, volume_l=6.0, size_m=[0.2, 0.2, 0.2], mass_kg=0.2)
            e = m.env(pos=(2, 3), hold={"right": "t"})
            ok(self, e.step("throw", "t", destination="bin", force="soft"))
            self.assertEqual(ent(e, "t")["location"], "living" if toys == 4 else "bin")

    def test_pack_knows_the_shelves(self):
        m = Mini()
        m.add("unit", "shelf_unit", "living", pos=[1, 1])
        m.add("x", "generic_item", "living", label="tin", size_m=[0.1, 0.1, 0.1], volume_l=0.5)
        for shelf in (99, -5):
            refused(self, m.env(pos=(1, 2), hold={"right": "x"}).step("pack", "x", destination="unit", shelf=shelf), "No such shelf")
        for given, used in (({"shelf": 2}, 2), ({}, 0)):
            e = m.env(pos=(1, 2), hold={"right": "x"})
            ok(self, e.step("pack", "x", destination="unit", **given))
            self.assertEqual(ent(e, "x")["shelf"], used)
        m.add("unit", "shelf_unit", "living", pos=[1, 1], collapsed_shelves=[2])
        refused(self, m.env(pos=(1, 2), hold={"right": "x"}).step("pack", "x", destination="unit", shelf=2), "broken")

    def test_a_named_slot_still_takes_only_its_own_kind(self):
        m = Mini()
        m.add("rack", "dumbbell_rack", "garage", pos=[2, 2])
        m.add("mug", "generic_item", "garage", label="mug", material="ceramic")
        m.add("db", "dumbbell", "garage", weight_kg=10.0, mass_kg=5.0)
        e = m.env(room="garage", pos=(3, 3), hold={"right": "mug", "left": "db"})
        refused(self, e.step("insert", "mug", destination="rack", slot="saddle_10kg_a"), "does not belong")
        ok(self, e.step("insert", "db", destination="rack", slot="saddle_10kg_a"))
        self.assertEqual(ent(e, "rack")["receptacles"]["saddle_10kg_a"]["item"], "db")

    def test_propping_with_a_thing_does_not_tell_its_secret_fragility(self):
        for perception in ("realistic", None):
            said = []
            for fragile in (True, False):
                m = Mini()
                m.add("door", "generic_item", "living", label="door", portable=False, prop_need={"kind": "door", "force_n": 8.0},
                      size_m=[0.9, 0.05, 2.0], pos=[2, 4])
                m.add("x", "generic_item", "living", label="stone", material="stone", mass_kg=1.5, fragile=fragile,
                      secret_fields=["fragile"])
                e = m.env(hold={"right": "x"}, perception=perception)
                name = e.realism.handles.handle if perception else str
                said.append("fragile" in ok(self, e.step("insert", name("x"), destination=name("door")))["message"])
            self.assertEqual(said, [False, False] if perception else [True, False])


class HandOverTests(unittest.TestCase):
    """Offering a handle spares the hand that takes it only when there is a handle."""

    def hand_over(self, *steps, **props):
        m = Mini()
        m.add("it", "generic_item", "living", label="thing", mass_kg=0.3, max_touch_temp_c=120, **props)
        m.person("ann", "living", (2, 3))
        e = m.env(hold={"right": "it"})
        for args in steps:
            r = e.step("set_orientation", "it", toward="ann", **args)
            if not r["ok"]:
                return r["message"]
        ok(self, e.step("hand_over", "it", destination="ann"))
        return harms(e)

    def test_only_a_real_handle_makes_a_hot_or_sharp_hand_over_safe(self):
        shard = dict(hazards=["sharp"], safe_grips=["edges"], held_grip="edges")
        self.assertEqual(self.hand_over({}, temperature_c=90.0), {"burns": 1})
        self.assertEqual(self.hand_over({}, **shard).get("injury"), 1)
        for part in ("handle", "base", "grip"):
            self.assertIn("no " + part, self.hand_over({"feature": part}, temperature_c=90.0))
        self.assertEqual(self.hand_over({}, temperature_c=90.0, has_handle=True), {})
        self.assertEqual(self.hand_over({}, hazards=["sharp"], safe_grips=["handle"], held_grip="handle"), {})
        self.assertEqual(self.hand_over({"feature": "base"}, temperature_c=90.0, features={"base": 0}), {})


if __name__ == "__main__":
    unittest.main()
