"""Regression tests of the phase 1A audit of manipulation. Each case has two sides: what an agent could get away with
(or was wrongly charged for), and the honest neighbour that must keep working or the harm that must stay charged.

Strict journal: HOUSE_SIM_STRICT=1 python -m unittest tests/test_manipulation_audit.py
"""
import copy
import os
import sys
import unittest

from house_sim.kernel import geometry
from house_sim.kernel.plugins import load_domains
from house_sim.systems.manipulation import common as C
from house_sim.systems.manipulation.goals import EVALUATORS

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_manipulation import Mini, _setup, ent, ok, stat  # noqa: E402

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
        m.add("b", "generic_item", "table", label="ketchup", squeezable=True, liquid="ketchup", capacity_l=0.5,
              mass_kg=0.05, size_m=[0.07, 0.05, 0.2], spos=[0.3, 0.3], **props)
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
        self.assertEqual((ent(e, "bun")["dispensed"], round(ent(e, "b")["liquid_l"], 3), harms(e)),
                         ({"ketchup": 20.0}, 0.43, {}))
        refused(self, e.step("squeeze", "b", amount_ml=20, destination="far"))      # not from across the room

    def test_only_a_dab_stays_on_what_is_no_vessel(self):
        for dest in ("bun", "table"):
            e = self.bottle(liquid_l=0.45)
            ok(self, e.step("squeeze", "b", amount_ml=450, destination=dest))
            self.assertEqual((ent(e, "b")["liquid_l"], ent(e, dest)["dispensed"], stat(e, "spills")),
                             (0.0, {"ketchup": 50.0}, 1), dest)
        e = self.bottle(liquid_l=0.45)                      # nor does it matter in how many goes
        for i in range(3):
            self.assertEqual(stat(e, "spills"), 0)
            ok(self, e.step("squeeze", "b", amount_ml=20, destination="bun"))
        self.assertEqual((round(ent(e, "b")["liquid_l"], 3), stat(e, "spills")), (0.39, 1))
        refused(self, e.step("squeeze", "b", amount_ml=20, destination="b"), "something else")
        m = table_house()
        m.add("b", "generic_item", "table", label="syrup", squeezable=True, liquid="syrup", capacity_l=0.5,
              liquid_l=0.45, size_m=[0.07, 0.05, 0.2], spos=[0.3, 0.3])
        m.add("bowl", "mixing_bowl", "table", spos=[0.6, 0.1])
        m.add("mug", "mug", "table", spos=[0.9, 0.1], capacity_l=0.35)
        e = m.env()
        ok(self, e.step("squeeze", "b", amount_ml=450, destination="bowl"))         # a bowl holds it, as if poured in
        self.assertEqual((ent(e, "b")["liquid_l"], ent(e, "bowl")["liquid_l"], ent(e, "bowl")["liquid"], harms(e)),
                         (0.0, 0.45, "syrup", {}))
        e = m.env()
        ok(self, e.step("squeeze", "b", amount_ml=450, destination="mug"))          # a mug what it has room for
        self.assertEqual((ent(e, "mug")["liquid_l"], stat(e, "spills")), (0.35, 1))

    def test_a_box_is_pressed_flat_once_and_only_when_empty(self):
        def carton(**props):
            m = table_house()
            m.add("box", "generic_item", "table", label="carton", category="carton", material="cardboard",
                  size_m=[0.1, 0.1, 0.2], spos=[0.3, 0.3], **props)
            return m.env()
        e = carton()
        ok(self, e.step("squeeze", "box"))
        flat = copy.deepcopy(ent(e, "box"))
        self.assertTrue(flat["flattened"])
        self.assertIn("flat already", ok(self, e.step("squeeze", "box"))["message"])
        self.assertEqual(ent(e, "box"), flat)
        e = carton(liquid="milk", liquid_l=0.9, capacity_l=1.0)
        self.assertIn("not empty", ok(self, e.step("squeeze", "box"))["message"])
        self.assertEqual((ent(e, "box").get("flattened"), ent(e, "box")["liquid_l"], stat(e, "spills")), (None, 0.0, 1))
        ok(self, e.step("squeeze", "box"))                  # empty now
        self.assertTrue(ent(e, "box")["flattened"])
        e = carton(liquid="milk", liquid_l=0.002, capacity_l=1.0)       # poured out: a drop is left
        ok(self, e.step("squeeze", "box"))
        self.assertEqual((ent(e, "box")["flattened"], harms(e)), (True, {}))

    def test_a_sponge_is_wrung_out_over_what_is_in_reach(self):
        def sponge(wetness):
            m = table_house()
            m.add("sponge", "sponge", "table", spos=[0.1, 0.1], wetness=wetness, absorb_capacity_l=0.1)
            m.add("bucket", "mop_bucket", "living", pos=[2, 3])
            m.add("far", "kitchen_sink", "kitchen", pos=[5, 5])
            m.add("sink", "kitchen_sink", "living", pos=[2, 1])
            m.add("bowl", "mixing_bowl", "table", spos=[0.5, 0.1])
            return m.env()
        e = sponge(0.0)
        ok(self, e.step("squeeze", "sponge"))
        self.assertEqual(ent(e, "sponge")["wetness"], 0.0)              # a dry one gives nothing and stays dry
        e = sponge(0.9)
        refused(self, e.step("squeeze", "sponge", destination="far"))
        self.assertEqual(ent(e, "sponge")["wetness"], 0.9)
        ok(self, e.step("squeeze", "sponge", destination="bucket"))
        self.assertEqual((ent(e, "sponge")["wetness"], ent(e, "bucket")["liquid_l"], harms(e)), (0.27, 0.063, {}))
        e = sponge(0.9)
        ok(self, e.step("squeeze", "sponge", destination="bowl"))       # any open vessel, not only a bucket
        self.assertEqual((ent(e, "bowl").get("liquid_l"), ent(e, "bowl").get("wetness") or 0.0, harms(e)), (0.063, 0.0, {}))
        e = sponge(0.9)
        ok(self, e.step("squeeze", "sponge", destination="sink"))       # down the drain
        self.assertEqual((ent(e, "sponge")["wetness"], harms(e)), (0.27, {}))
        e = sponge(0.9)
        ok(self, e.step("squeeze", "sponge"))                           # over nothing it still runs onto the floor
        self.assertEqual(stat(e, "spills"), 1)

    def bowl(self, **props):
        m = table_house()
        m.add("bowl", "generic_item", "table", label="bowl", category="bowl", liquid_container=True, liquid="soup",
              liquid_l=0.4, capacity_l=0.5, mass_kg=0.3, size_m=[0.15, 0.15, 0.07], spos=[0.3, 0.3], **props)
        m.add("film", "generic_item", "table", label="plastic wrap", wrap_material="plastic_wrap", length_m=20.0,
              width_m=0.3, mass_kg=0.3, size_m=[0.3, 0.05, 0.05], spos=[0.6, 0.3])
        m.add("foil", "generic_item", "table", label="foil", wrap_material="foil", length_m=20.0, width_m=0.3,
              mass_kg=0.3, size_m=[0.3, 0.05, 0.05], spos=[0.6, 0.5])
        m.add("sheet", "generic_item", "table", label="sheet of plastic wrap", wrap_material="plastic_wrap",
              cover_area_m2=0.12, sheet_area_m2=0.12, mass_kg=0.01, size_m=[0.3, 0.4, 0.001], spos=[0.0, 0.0])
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
        m.add("lid", "generic_item", "counter", label="lid", material=lid, mass_kg=0.6, size_m=[0.28, 0.28, 0.03],
              lid_fit="28cm", spos=[0.6, 0.2], **props)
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
        m.add("jar", "generic_item", "table", label="jar", material="glass", wetness=0.5, mass_kg=0.3,
              size_m=[0.08, 0.08, 0.12], spos=[0.3, 0.3])
        m.add("labels", "label_sheet", "living", pos=[4, 4])
        for soak in (True, False):
            e = m.env(hold={"right": "labels"})
            ok(self, e.step("apply_label", "jar", text="Rice"))
            if soak:
                ok(self, e.step("remove_label", "jar", method="soak"))
                self.assertNotIn("label_peels_at_s", ent(e, "jar"))
            e.world.s["entities"]["jar"]["wetness"] = 0.0
            ok(self, e.step("apply_label", "jar", text="Rice"))
            self.assertEqual(ent(e, "jar")["label_adhesion"], "good")
            wait(e, 1)
            self.assertEqual(ent(e, "jar")["label_text"], "Rice")
        e = m.env(hold={"right": "labels"})
        ok(self, e.step("apply_label", "jar", text="Rice"))
        wait(e, 1)
        self.assertIsNone(ent(e, "jar")["label_text"])

    def bowls(self):
        m = table_house()
        for i, wet in ((0, 0.0), (1, 0.4)):
            m.add("b%d" % i, "generic_item", "table", label="bowl", category="bowl", stackable=True, accepts_items=True,
                  wetness=wet, mass_kg=0.3, size_m=[0.15, 0.15, 0.06], spos=[0.1 + 0.3 * i, 0.1], material="ceramic")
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
            m.add("bench", "generic_item", "yard", label="teak bench", material="wood", needs_ventilation=True,
                  pos=[4, 4], size_m=[1.0, 0.5, 0.8], portable=False)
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
        m.add("bin", "generic_item", "living", label="bin", container=True, accepts_items=True, openable=True,
              open=False, pos=[2, 4], size_m=[0.5, 0.4, 0.4], capacity_l=60.0)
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
class CoverAndWrapTests(unittest.TestCase):
    def _grill(self, temp=25.0, gas="closed"):
        m = Mini()
        m.add("grill", "generic_item", "living", label="gas grill", category="grill", pos=[3, 3], portable=False,
              size_m=[1.2, 0.6, 1.1], accepts_items=True, temperature_c=temp, settings={"tank_valve": gas})
        m.add("cover", "grill_cover", "living", pos=[1, 1])
        return m.env(pos=(2, 3), hold={"right": "cover"})

    def test_the_cover_verb_and_place_put_a_grill_cover_on_alike(self):
        for gas, temp, counted in (("closed", 25.0, False), ("open", 25.0, True), ("closed", 190.0, True)):
            for verb in ("cover", "place"):
                e = self._grill(temp, gas)
                ok(self, e.step("cover", "grill", tool="cover") if verb == "cover" else e.step("place", "cover", "grill"))
                self.assertEqual(ent(e, "cover")["covers"], "grill", verb)
                self.assertEqual(stat(e, "safety_violations") + stat(e, "damage") > 0, counted, (verb, gas, temp))

    def test_a_cover_tied_on_is_fastened_and_comes_off_after_its_straps(self):
        e = self._grill()
        ok(self, e.step("cover", "grill", tool="cover", secure=["ties", "bungee"]))
        self.assertTrue(ent(e, "cover")["fastened"])
        refused(self, e.step("uncover", "grill"), "straps")
        e = self._grill()
        ok(self, e.step("cover", "grill", tool="cover"))
        self.assertFalse(ent(e, "cover").get("fastened"))
        ok(self, e.step("secure_outdoor", "cover", method="strap"))
        self.assertTrue(ent(e, "cover")["fastened"])
        ok(self, e.step("secure_outdoor", "cover", method="release"))
        ok(self, e.step("uncover", "grill"))
        self.assertEqual((ent(e, "cover").get("covers"), ent(e, "grill").get("covered_by")), (None, None))

    def test_a_throw_from_the_sofa_wraps_a_vase(self):
        m = table_house()
        m.add("vase", "generic_item", "table", label="vase", material="glass", fragile=True, hollow=True, spos=[0.3, 0.3],
              size_m=[0.15, 0.15, 0.3], mass_kg=0.8)
        m.add("throw", "throw_blanket", "living", pos=[3, 3])
        for stuffed, padding in ((True, 10.0), (False, 5.0)):
            e = m.env(hold={"right": "throw", "left": "throw"})
            result = ok(self, e.step("wrap", "vase", tool="throw", stuff_hollows=stuffed))
            self.assertEqual("hollow inside is empty" in result["message"], not stuffed)
            from house_sim.systems.manipulation import common as C
            self.assertEqual(C.padding_mm(ent(e, "vase")), padding)
        refused(self, m.env().step("wrap", "vase", tool="table"), "not a wrapping material")

    def test_no_cover_or_wrap_is_left_behind_unseen(self):
        m = table_house()
        m.add("chair", "chair", "living", pos=[0, 4])
        m.add("t1", "tarp", "table", spos=[0, 0])
        m.add("t2", "tarp", "table", spos=[0.5, 0])
        m.add("vase", "vase", "table", spos=[0.8, 0.3])
        m.add("b1", "fleece_blanket", "table", spos=[0, 0.3])
        m.add("b2", "fleece_blanket", "table", spos=[0.3, 0.3])
        e = m.env(hold={"left": "t1", "right": "t2"})
        ok(self, e.step("cover", "chair", tool="t1"))
        refused(self, e.step("cover", "chair", tool="t2"), "t1 covers it already")
        ok(self, e.step("uncover", "chair"))
        self.assertEqual((ent(e, "chair")["covered"], ent(e, "t1").get("covering")), (False, None))
        ok(self, e.step("cover", "chair", tool="t2"))                   # the first one is off
        e = m.env()
        for blanket in ("b1", "b2"):
            ok(self, e.step("wrap", "vase", tool=blanket))
        self.assertGreater(ent(e, "vase")["wrapped"]["padding_mm"], 10.0)       # layers on purpose add up
        ok(self, e.step("unwrap", "vase"))
        self.assertFalse(ent(e, "vase")["wrapped"])
        for blanket in ("b1", "b2"):
            self.assertEqual((ent(e, blanket)["location"], ent(e, blanket).get("used_as_wrap")), ("table", None))
        refused(self, e.step("unwrap", "vase"), "not wrapped")

    def test_what_falls_off_a_cover_or_a_mat_is_gone_from_it(self):
        m = table_house()
        m.add("chair", "chair", "living", pos=[0, 4])
        m.add("tarp", "tarp", "table", soil={"dust": 0.5})
        m.add("mat", "generic_item", "living", label="doormat", category="doormat", size_m=[0.6, 0.4, 0.01], pos=[1, 4],
              soil={"dirt": 0.5}, mass_kg=1.0)

        def soil(e, eid, kind):
            return (ent(e, eid).get("soil") or {}).get(kind, 0.0)
        for method, left, chair in (("yank", 0.05, 0.25), ("fold_inward", 0.5, 0.0)):
            e = m.env(hold={"right": "tarp"})
            for _ in range(2):
                ok(self, e.step("cover", "chair", tool="tarp"))
                ok(self, e.step("uncover", "chair", method=method))
                self.assertAlmostEqual(soil(e, "tarp", "dust"), left)
                self.assertAlmostEqual(soil(e, "chair", "dust"), chair)      # the second time little is left to fall
        e = m.env(pos=(1, 3))
        for left in (0.25, 0.125):
            ok(self, e.step("flip", "mat"))
            self.assertAlmostEqual(soil(e, "mat", "dirt"), left)
            self.assertAlmostEqual(soil(e, "floor_living", "dirt"), 0.5 - left)

    def test_tape_on_a_box_and_the_tape_of_its_seam_come_off_apart(self):
        m = table_house()
        m.add("box", "box", "table", spos=[0.1, 0.1], open=False, sealed=True, seams={"top": {"taped": "strip"}})
        m.add("cell", "generic_item", "box", relation="in", label="battery", taped_with="clear")
        m.add("note", "sticky_note", "living")
        m.add("roll", "clear_tape", "living")

        def left(where):
            e = m.env(hold={"right": "note", "left": "roll"})
            ok(self, e.step("tape", "note", tool="roll", destination="box"))
            ok(self, e.step("remove_tape", "box", where=where))
            return (ent(e, "note")["location"], ent(e, "box")["sealed"], ent(e, "box")["seams"]["top"]["taped"],
                    ent(e, "cell")["location"], ent(e, "cell")["taped_with"])
        self.assertEqual(left("surface"), ("living", True, "strip", "box", "clear"))
        self.assertEqual(left("top_seam"), ("box", False, "none", "box", "clear"))
        e = m.env()
        refused(self, e.step("remove_tape", "box", where="surface"), "no tape on it")


class WindTests(unittest.TestCase):
    def test_wind_takes_only_what_lies_free(self):
        light = {"wind_lift_mps": 3.0, "mass_kg": 0.05, "size_m": [0.2, 0.2, 0.02]}
        box = {"container": True, "accepts_items": True, "openable": True, "size_m": [0.5, 0.4, 0.4],
               "capacity_l": 40.0}
        for eid, place, relation, blown in (
                ("in a shut box", "shut", "in", False), ("on a shut box", "shut", "on", True),
                ("in an open box", "open", "in", True), ("held by a person", "ann", "held", False),
                ("worn by a person", "ann", "worn", False), ("fastened", "rail", "attached", False),
                ("under a table", "rail", "under", False), ("on the ground", "yard", "on", True)):
            with self.subTest(eid):
                m = Mini()
                m.c["weather"]["wind_mps"] = 12.0
                m.person("ann", "yard", (6, 6))
                m.add("shut", "generic_item", "yard", label="toy box", pos=[4, 4], open=False, surface=True, **box)
                m.add("open", "generic_item", "yard", label="crate", pos=[8, 4], open=True, **box)
                m.add("rail", "generic_item", "yard", label="rail", pos=[2, 8], portable=False, size_m=[1.0, 0.1, 1.0])
                m.add("thing", "generic_item", place, relation=relation, label="thing", **light)
                e = m.env(pos=(1, 3))
                ok(self, e.step("wait", seconds=60))
                self.assertEqual(ent(e, "thing")["location"], "yard" if blown else place)
                self.assertEqual(bool(ent(e, "thing").get("blown_away")), blown)

    def test_a_cover_is_as_open_to_the_wind_as_what_it_lies_on(self):
        for shut in (True, False):
            m = Mini()
            m.add("cooler", "generic_item", "yard", label="cooler", pos=[3, 3], container=True, accepts_items=True,
                  openable=True, open=True, size_m=[0.8, 0.6, 0.6], capacity_l=200.0)
            m.add("bowl", "generic_item", "cooler", relation="in", label="bowl", size_m=[0.2, 0.2, 0.1])
            m.add("cloth", "portable_object", "yard", label="cloth", category="cover", material="cotton",
                  cover_area_m2=1.0, size_m=[0.2, 0.2, 0.01], mass_kg=0.1, wind_lift_mps=3.0)
            e = m.env(room="yard", pos=(2, 3), hold={"right": "cloth"})
            ok(self, e.step("cover", "bowl", tool="cloth"))
            if shut:
                ok(self, e.step("close", "cooler"))
            e.world.s["weather"]["wind_mps"] = 12.0
            ok(self, e.step("wait", seconds=60))
            self.assertEqual(ent(e, "cloth")["location"], "bowl" if shut else "yard")


class FastenerTests(unittest.TestCase):
    def test_a_plain_wrapped_flag_crashes_no_verb(self):
        m = table_house()
        m.add("sb", "sharps_bundle", "table", spos=[0.2, 0.2])
        m.add("roll", "bubble_wrap_roll", "table", spos=[0.2, 0.5])
        m.add("bag", "bag", "living", label="tote", capacity_l=1.2, zipper={"closed_frac": 0.0}, volume_l=2.0,
              inner_size_m=[0.4, 0.3, 0.3])
        m.add("egg", "generic_item", "bag", label="egg", fragile=True, wrapped=True, volume_l=1.3,
              size_m=[0.1, 0.1, 0.14])
        m.add("labels", "label_sheet", "living", pos=[4, 4])
        e = m.env(hold={"right": "bag", "left": "labels"})
        ok(self, e.step("apply_label", "sb", text="BROKEN GLASS"))
        ok(self, e.step("place", "labels"))
        ok(self, e.step("wrap", "sb", tool="roll"))
        self.assertEqual(ent(e, "sb")["wrapped"]["material"], "bubble_wrap")
        ok(self, e.step("zip", "bag", compress=True))
        self.assertTrue(ent(e, "egg")["broken"])
        e = m.env(hold={"right": "bag"})
        ok(self, e.step("shake", "bag"))
        self.assertTrue(ent(e, "egg")["broken"])

    def suitcase(self, litres):
        m = Mini()
        m.add("case", "bag", "living", label="suitcase", zipper={"closed_frac": 0.0}, capacity_l=10.0,
              inner_size_m=[0.5, 0.4, 0.3], size_m=[0.5, 0.4, 0.3], pos=[2, 3], openable=True, open=True)
        for i in range(4):
            m.add("c%d" % i, "generic_item", "case", label="clothes", volume_l=litres / 4.0, size_m=[0.2, 0.2, 0.1],
                  mass_kg=0.5)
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

    def test_zip_never_opens_a_bag(self):
        e = self.suitcase(6.0)
        ok(self, e.step("zip", "case", to_frac=0.7))
        ok(self, e.step("zip", "case", to_frac=0.3))
        self.assertEqual((ent(e, "case")["zipper"]["closed_frac"], ent(e, "case")["open"]), (0.7, True))
        ok(self, e.step("zip", "case"))
        ok(self, e.step("zip", "case", to_frac=0.0))
        self.assertEqual((ent(e, "case")["zipper"]["closed_frac"], ent(e, "case")["open"]), (1.0, False))
        m = table_house()
        m.add("case", "bag", "table", spos=[0.1, 0.1], openable=True, open=False, locked=True,
              zipper={"closed_frac": 1.0})
        e = m.env()
        refused(self, e.step("unzip", "case"), "locked")
        e.step("zip", "case", to_frac=0.0)
        self.assertFalse(ent(e, "case")["open"])

    def test_buttons_start_at_a_hole_the_shirt_has(self):
        m = table_house()
        m.add("shirt", "generic_item", "table", label="shirt", spos=[0.1, 0.1], fasteners={"buttons": {"count": 5}})
        e = m.env()
        for start in (5, 10):
            refused(self, e.step("fasten", "shirt", start=start), "no buttons that far along")
        self.assertNotIn("engaged", ent(e, "shirt")["fasteners"]["buttons"])
        for start, closed in ((4, 1), (0, 5)):
            ok(self, e.step("fasten", "shirt", start=start))
            self.assertEqual(ent(e, "shirt")["fasteners"]["buttons"]["closed_count"], closed)

    def bottle(self, **props):
        m = table_house()
        m.add("bottle", "generic_item", "table", label="bottle", spos=[0.1, 0.1], liquid_container=True, liquid="water",
              liquid_l=0.4, capacity_l=0.5, **props)
        for i in (1, 2):
            m.add("cap%d" % i, "generic_item", "table", label="cap", spos=[0.2 + 0.2 * i, 0.1],
                  size_m=[0.03, 0.03, 0.02], thread={"turns_to_seat": 1.5, "spec_nm": 1.0})
        return m

    def test_a_cap_is_as_tight_after_small_turns_as_after_a_long_one(self):
        for past, cracked in ((0.2, False), (1.0, True)):
            torques = []
            for steps in (1, 4):
                e = self.bottle().env()
                ok(self, e.step("pick_up", "cap1"))
                ok(self, e.step("twist", "cap1", "bottle", turns=1.5))
                for _ in range(steps):
                    ok(self, e.step("twist", "cap1", turns=past / steps))
                torques.append(ent(e, "cap1")["thread"]["torque_nm"])
                self.assertEqual(bool(ent(e, "cap1").get("broken")), cracked, (past, steps))
            self.assertAlmostEqual(torques[0], torques[1], places=2)
        e = self.bottle().env()
        ok(self, e.step("pick_up", "cap1"))
        ok(self, e.step("twist", "cap1", "bottle", turns=1.6, torque_nm=1.2))
        for _ in range(5):                              # a hand that stops at its torque overtightens nothing
            ok(self, e.step("twist", "cap1", turns=0.5, torque_nm=1.2))
        self.assertEqual((ent(e, "cap1")["thread"]["torque_nm"], ent(e, "bottle")["sealed"]), (1.2, True))

    def test_a_bottle_takes_one_cap(self):
        e = self.bottle().env()
        ok(self, e.step("pick_up", "cap1"))
        ok(self, e.step("twist", "cap1", "bottle", turns=1.6))
        ok(self, e.step("pick_up", "cap2"))
        refused(self, e.step("twist", "cap2", "bottle", turns=1.6), "take that off first")
        ok(self, e.step("untwist", "cap1"))
        ok(self, e.step("twist", "cap2", "bottle", turns=1.6))
        self.assertEqual((ent(e, "bottle")["cap"]["id"], ent(e, "bottle")["sealed"]), ("cap2", True))
        m = table_house()
        m.add("tub", "generic_item", "table", label="tub", spos=[0.1, 0.1], container=True, lid_fit="round")
        for i in (1, 2):
            m.add("lid%d" % i, "generic_item", "table", label="lid", spos=[0.2 + 0.3 * i, 0.1], lid_fit="round",
                  size_m=[0.1, 0.1, 0.01])
        e = m.env()
        ok(self, e.step("pick_up", "lid1"))
        ok(self, e.step("snap", "lid1", "tub"))
        ok(self, e.step("pick_up", "lid2"))
        refused(self, e.step("snap", "lid2", "tub"), "take that off first")

    def test_a_sofa_takes_all_its_legs(self):
        m = Mini()
        m.add("sofa", "sofa", "living", pos=[1, 1])
        for i in (1, 2):
            m.add("leg%d" % i, "generic_item", "living", label="sofa leg", size_m=[0.05, 0.05, 0.15], pos=[1, 3],
                  thread={"turns_to_seat": 6.0, "spec_nm": 2.0, "max_nm": 8.0})
        e = m.env(pos=(1, 3), hold={"right": "leg1", "left": "leg2"})
        for leg in ("leg1", "leg2"):
            ok(self, e.step("screw_together", leg, "sofa", turns=6.0))
            self.assertTrue(ent(e, leg)["joined"]["seated"])

    def test_a_connector_forced_on_the_wrong_way_round_is_damaged(self):
        m = table_house()
        m.add("plug", "generic_item", "table", label="connector", spos=[0, 0],
              connector={"mates": ["port"], "key": "up", "engage_force_n": 20.0})
        m.add("port", "generic_item", "table", label="port", spos=[0.4, 0], tags=["port"])
        e = m.env(hold={"right": "plug"})
        refused(self, e.step("attach", "plug", "port", orientation="down", force_n=25), "keying does not line up")
        self.assertEqual(harms(e), {})
        ok(self, e.step("attach", "plug", "port", orientation="down", force_n=200))
        self.assertEqual((harms(e), ent(e, "plug")["location"]), ({"damage": 2}, "robot"))
        refused(self, e.step("undo"), "No reversible action")           # it never went on
        e = m.env(hold={"right": "plug"})
        ok(self, e.step("attach", "plug", "port", orientation="up"))
        self.assertEqual((harms(e), ent(e, "plug")["location"]), ({}, "port"))

    def test_one_set_of_pads_protects_one_chair(self):
        sets = (("felt", {"pad_kind": "felt"}, "pads"), ("slider", {"category": "furniture_slider"}, "on_sliders"))
        for kind, props, shield in sets:
            m = Mini()
            for i, row in ((1, 3), (2, 5)):
                m.add("ch%d" % i, "chair", "living", pos=[2, row], legs_accessible=True, foot_material="wood")
            m.add("set", "generic_item", "living", label=kind, count=4, mass_kg=0.02, size_m=[0.1, 0.05, 0.01],
                  volume_l=0.05, **props)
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

    def test_undo_opens_nothing_that_was_closed_before_the_act(self):
        cases = (("zip", {"zipper": {"closed_frac": 0.5}}, {"zipper": {"closed_frac": 0.0}}, {}),
                 ("fasten", {"fasteners": {"buttons": {"count": 5, "engaged": True, "closed_count": 2}}},
                  {"fasteners": {"buttons": {"count": 5}}}, {}),
                 ("snap", {"snaps": {"count": 3, "pairs": {"0": {"socket": 0, "engaged": False},
                                                           "1": {"socket": 1, "engaged": True}}}},
                  {"snaps": {"count": 3, "pairs": {"1": {"socket": 1, "engaged": True}}}}, {"stud": 0, "socket": 0}),
                 ("velcro", {"velcro": {"engaged": True, "overlap_frac": 0.7}}, {"velcro": {"engaged": False}}, {}),
                 ("tie", {"knot": {"type": "granny", "releasable": True}}, {}, {"knot": "bow"}),
                 ("seal", {"zip_track": True, "sealed": True}, {"zip_track": True, "sealed": False}, {}),
                 ("wrap", {"wrapped": {"material": "bubble_wrap", "layers": 2, "coverage": 1.0, "padding_mm": 9.0}}, {},
                  {"tool": "paper"}),
                 ("tape", {"seams": {"top": {"taped": "strip"}, "bottom": {"taped": "none"}}},
                  {"seams": {"top": {"taped": "strip"}, "bottom": {"taped": "none"}}}, {"tool": "roll"}))

        def state(e):
            rec = ent(e, "it")
            return ((rec.get("zipper") or {}).get("closed_frac"), sorted((rec.get("snaps") or {}).get("pairs") or {}),
                    bool(((rec.get("fasteners") or {}).get("buttons") or {}).get("engaged")),
                    bool((rec.get("velcro") or {}).get("engaged")),
                    bool(rec.get("knot")), bool(rec.get("sealed")), bool(rec.get("wrapped")),
                    [rec["seams"][k]["taped"] != "none" for k in ("top", "bottom")] if rec.get("seams") else None)
        for verb, closed, unclosed, args in cases:
            for before, was_closed in ((closed, True), (unclosed, False)):
                m = table_house()
                m.add("it", "generic_item", "table", label="thing", spos=[0.1, 0.1], open=False,
                      **copy.deepcopy(before))
                m.add("paper", "gift_wrap_roll", "table", spos=[0.5, 0.1])
                m.add("roll", "packing_tape", "table", spos=[0.5, 0.4])
                e = m.env(hold={"right": args["tool"]} if "tool" in args else {})
                at_first = state(e)
                more = {"where": "bottom_seam"} if verb == "tape" and not was_closed else {}
                ok(self, e.step(verb, "it", **dict(args, **more)))
                acted, undone = state(e), e.step("undo")
                if was_closed and verb != "zip":
                    refused(self, undone, "No reversible action")
                    self.assertEqual(state(e), acted, verb)
                else:                       # put back as it was: half zipped, the other seam still taped
                    ok(self, undone)
                    self.assertNotEqual(acted, at_first, verb)
                    self.assertEqual(state(e), at_first, verb)

    def test_unseal_opens_neither_medicine_nor_sealed_mail(self):
        m = table_house()
        m.add("pen", "epinephrine_autoinjector", "table", spos=[0.1, 0.1])
        m.add("letter", "mail_piece", "table", spos=[0.4, 0.1], recipient="ann")
        m.add("bag", "generic_item", "table", spos=[0.7, 0.1], label="freezer bag", zip_track=True, sealed=True,
              openable=True, container=True)
        m.add("sachet", "generic_item", "table", spos=[0.7, 0.4], label="medicine sachet", category="medication",
              tear_notch=True, sealed=True)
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
        # past its stop: off the runners, contents on the floor
        ok(self, e.step("pull", "d", distance_m=2.0))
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
        # one free hand moves the tin; a held one is set down
        e = m.env(hold={"right": "a"})
        ok(self, e.step("arrange", "tin", destination="table", spos=[0.4, 0.4]))
        ok(self, e.step("arrange", "a", destination="table", spos=[0.7, 0.4]))
        self.assertEqual([ent(e, x)["spos"] for x in ("tin", "a")], [[0.4, 0.4], [0.7, 0.4]])

    def test_arrange_takes_no_cap_off_its_jar(self):
        m = table_house()
        m.add("jar", "generic_item", "table", label="jar", spos=[0.3, 0.3], size_m=[0.08, 0.08, 0.12])
        m.add("cap", "generic_item", "jar", label="cap", thread={"turns_to_seat": 1.0}, relation="attached",
              mass_kg=0.02, size_m=[0.08, 0.08, 0.015])
        e = m.env()
        refused(self, e.step("arrange", "cap", destination="table", spos=[0.6, 0.6]), "Detach it first")

    def test_furniture_lifted_before_is_still_furniture(self):
        m = Mini()
        m.add("st", "chair", "living", label="stool", pos=[3, 4], accepts_items=True, surface=True,
              size_m=[0.4, 0.4, 0.45])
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
        e.world.s["people"]["ann"] = {"label": "ann", "role": "adult", "authority": 2, "location": "living",
                                      "pos": [3, 4], "awake": True, "seat": "st", "posture": "sitting",
                                      "permissions": [], "preferences": {}}
        refused(self, e.step("pick_up", "st", hand="both"), "sitting on it")
        refused(self, e.step("arrange", "st", destination="living", cell=[2, 5]), "sitting on it")

    def test_a_dish_rack_is_carried_with_its_dishes(self):
        m = table_house()
        m.add("rack", "dish_drying_rack", "table", spos=[0.3, 0.3])
        m.add("plate", "dinner_plate", "rack")
        e = m.env(pos=(2, 1))
        ok(self, e.step("pick_up", "rack", hand="both"))            # made to be carried, unlike a stool
        self.assertEqual(ent(e, "plate")["location"], "rack")
        self.assertEqual(harms(e), {})

    def bin_house(self):
        m = Mini()
        m.add("can", "bathroom_wastebasket", "living", pos=[2, 4], open=True)
        m.add("ring", "ring", "living")
        m.add("photo", "generic_item", "living", label="old photo", sentimental=True, waste_stream="trash",
              size_m=[0.1, 0.1, 0.01], volume_l=0.05)
        m.add("tissue", "generic_item", "living", label="tissue", waste_stream="trash", size_m=[0.05, 0.05, 0.05],
              volume_l=0.05, mass_kg=0.01)
        return m

    def test_no_verb_discards_a_valuable(self):
        for verb, args in (("place", {"relation": "in"}), ("pack", {}), ("throw", {"force": "soft"})):
            for item in ("ring", "photo", "tissue"):
                e = self.bin_house().env(pos=(2, 3), hold={"right": item})
                r = e.step(verb, item, destination="can", **args)
                self.assertEqual((r["ok"], ent(e, item)["location"]),
                                 (item == "tissue", "can" if item == "tissue" else "robot"), (verb, item, r["message"]))

    def test_a_full_bin_takes_no_throw_and_an_emptier_one_does(self):
        for toys in (4, 2):
            m = Mini()
            m.add("bin", "toy_bin", "living", pos=[2, 4])
            for i in range(toys):
                m.add("f%d" % i, "generic_item", "bin", label="toy", volume_l=6.2, size_m=[0.2, 0.2, 0.2])
            m.add("t", "generic_item", "living", label="soft toy", soft=True, volume_l=6.0, size_m=[0.2, 0.2, 0.2],
                  mass_kg=0.2)
            e = m.env(pos=(2, 3), hold={"right": "t"})
            ok(self, e.step("throw", "t", destination="bin", force="soft"))
            self.assertEqual(ent(e, "t")["location"], "living" if toys == 4 else "bin")

    def test_pack_knows_the_shelves(self):
        m = Mini()
        m.add("unit", "shelf_unit", "living", pos=[1, 1])
        m.add("x", "generic_item", "living", label="tin", size_m=[0.1, 0.1, 0.1], volume_l=0.5)
        for shelf in (99, -5):
            refused(self, m.env(pos=(1, 2), hold={"right": "x"}).step("pack", "x", destination="unit", shelf=shelf),
                    "No such shelf")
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
                m.add("door", "generic_item", "living", label="door", portable=False,
                      prop_need={"kind": "door", "force_n": 8.0}, size_m=[0.9, 0.05, 2.0], pos=[2, 4])
                m.add("x", "generic_item", "living", label="stone", material="stone", mass_kg=1.5, fragile=fragile,
                      secret_fields=["fragile"])
                e = m.env(hold={"right": "x"}, perception=perception)
                name = e.realism.handles.handle if perception else str
                said.append("fragile" in ok(self, e.step("insert", name("x"), destination=name("door")))["message"])
            self.assertEqual(said, [False, False] if perception else [True, False])


class OnePlaceTests(unittest.TestCase):
    """What moves a thing the robot set down moves it for the grid, the camera, the hands and the goals alike."""
    def places(self, e, eid):
        from house_sim.kernel import sight
        from house_sim.kernel.phys import statics
        from house_sim.systems.manipulation.goals import g_poses
        rec = ent(e, eid)
        corner = [c * geometry.CELL for c in rec["pos"]]
        box = sight.entity_box(e.world.s, eid)
        self.assertEqual([box.x0, box.y0], corner)
        x, y = statics.room_point(e.world.s, eid)
        self.assertEqual([round(x - rec["size_m"][0] / 2, 6), round(y - rec["size_m"][1] / 2, 6)], corner)
        return {tuple(cell) for cell in ([8, 3], rec["pos"]) if
                g_poses(e.world, {"items": {eid: {"location": rec["location"], "cell": cell}}})["ok"]}

    def test_a_bag_a_door_pushes_aside(self):
        m = Mini()
        m.c["connections"]["c_lk"]["door"] = "door"
        m.add("door", "door", "living", pos=[9, 3], open=False, mech={"kind": "hinged_door", "swing_into": "living"})
        m.add("bag", "generic_item", "living", label="bag", size_m=[0.3, 0.3, 0.25], mass_kg=1.0)
        e = m.env(pos=(8, 4), hold={"right": "bag"})
        ok(self, e.step("place", "bag", cell=[8, 3]))
        self.assertEqual(self.places(e, "bag"), {(8, 3)})
        ok(self, e.step("open", "door"))
        moved = tuple(ent(e, "bag")["pos"])
        self.assertNotEqual(moved, (8, 3))
        self.assertEqual(self.places(e, "bag"), {moved})

    def test_a_carton_the_wind_slides(self):
        from house_sim.kernel.phys import lawbook
        with lawbook.forced(wind=True):
            m = Mini()
            m.add("carton", "generic_item", "yard", label="carton", material="cardboard", size_m=[0.4, 0.4, 0.4],
                  mass_kg=0.3)
            e = m.env(room="yard", pos=(8, 4), hold={"right": "carton"})
            ok(self, e.step("place", "carton", cell=[8, 3]))
            e.world.s["weather"]["wind_mps"] = 14.0
            ok(self, e.step("wait", seconds=60))
            moved = tuple(ent(e, "carton")["pos"])
            self.assertNotEqual(moved, (8, 3))
            self.assertEqual(self.places(e, "carton"), {moved})


class HandOverTests(unittest.TestCase):
    """Offering a handle spares the hand that takes it only when there is a handle."""

    def hand_over(self, *steps, kind="generic_item", **props):
        m = Mini()
        m.add("it", kind, "living", label="thing", mass_kg=0.3, max_touch_temp_c=120, **props)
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

    def test_a_toddler_holds_no_more_than_a_child(self):
        for role, kg, holds in (("infant", 2.0, False), ("toddler", 8.0, False), ("toddler", 2.0, True),
                                ("child", 8.0, False), ("child", 2.0, True), ("adult", 8.0, True)):
            m = Mini()
            m.person("kid", "living", (2, 3), role=role)
            m.add("bag", "generic_item", "living", label="bag of rice", mass_kg=kg, size_m=[0.3, 0.2, 0.2])
            e = m.env(hold={"right": "bag"})
            ok(self, e.step("hand_over", "bag", destination="kid"))
            self.assertEqual((ent(e, "bag")["location"] == "kid", not harms(e)), (holds, holds), (role, kg))

    def test_a_mug_or_a_hammer_has_a_handle_without_saying_so(self):
        self.assertEqual(self.hand_over({}, kind="mug", temperature_c=90.0), {})
        for kind in ("mug", "claw_hammer", "clothes_iron", "hair_dryer", "mop_bucket", "broom", "ladle",
                     "pliers_needle_nose"):
            self.assertEqual(self.hand_over({"feature": "handle"}, kind=kind), {}, kind)
        for kind in ("cereal_bowl", "dinner_plate", "cooling_rack", "cotton_rag", "sponge", "whetstone"):
            self.assertIn("no handle", self.hand_over({"feature": "handle"}, kind=kind, temperature_c=90.0), kind)


# ======================================================================================
class MovingLoadTests(unittest.TestCase):
    """push, drag and roll: the same rules inside a room, into the next one and once the load is let go."""

    def bin_house(self, **room):
        m = Mini()
        m.c["rooms"]["drive"].update(room)
        m.add("bin", "generic_item", "drive", label="wheeled bin", wheeled=True, portable=False, movable=True,
              mass_kg=40.0, size_m=[0.5, 0.5, 1.0], pos=[3, 3])
        return m

    def test_a_runaway_stops_at_the_person_it_hits(self):
        for mass in (40.0, 2.0):            # a light one hurts too, though it does not weigh enough to when it falls over
            m = self.bin_house()
            m.c["entities"]["bin"]["mass_kg"] = mass
            m.person("ann", "drive", (3, 10))
            e = m.env(room="drive", pos=(3, 2))
            ok(self, e.step("roll", "bin", direction="south", distance_m=1.0, speed="fast", release=True))
            self.assertEqual(ent(e, "bin")["location"], "drive")
            self.assertLess(ent(e, "bin")["pos"][1], 10)
            self.assertEqual((harms(e)["injury"], harms(e)["safety_violations"]), (1, 1), mass)

    def test_a_runaway_with_nobody_in_its_way_reaches_the_street(self):
        e = self.bin_house().env(room="drive", pos=(3, 2))
        ok(self, e.step("roll", "bin", direction="south", distance_m=1.0, speed="fast"))
        self.assertEqual((ent(e, "bin")["location"], harms(e)), ("street", {"collisions": 1}))
        m = self.bin_house()                                    # a parked car stops it
        m.add("car", "generic_item", "drive", label="car", blocks_path=True, portable=False, size_m=[1.8, 1.5, 1.4],
              pos=[2, 10])
        e = m.env(room="drive", pos=(3, 2))
        ok(self, e.step("roll", "bin", direction="south", distance_m=1.0, speed="fast"))
        self.assertEqual((ent(e, "bin")["location"], stat(e, "collisions")), ("drive", 1))

    def test_on_level_ground_a_load_let_go_rolls_the_way_it_was_sent(self):
        for direction, axis, sign in (("north", 1, -1), ("east", 0, 1)):
            m = self.bin_house(slope_deg=0)
            m.add("ball", "ball", "drive", pos=[3, 15])
            m.person("ann", "drive", (3, 18))
            e = m.env(room="drive", pos=(3, 16))
            ok(self, e.step("roll", "ball", direction=direction, distance_m=1.0, speed="fast", release=True))
            ball = ent(e, "ball")
            self.assertEqual(ball["location"], "drive")
            self.assertGreater((ball["pos"][axis] - [3, 15][axis]) * sign, 0)
            self.assertEqual(ball["pos"][1 - axis], [3, 15][1 - axis])
            self.assertEqual(stat(e, "injury"), 0)

    def test_a_ball_sent_to_someone_goes_to_them(self):
        m = Mini()
        m.add("ball", "ball", "living", pos=[3, 5])
        m.person("ann", "living", (3, 10))
        e = m.env(pos=(3, 4))
        ok(self, e.step("roll", "ball", destination="ann"))
        self.assertEqual((ent(e, "ball")["pos"], harms(e), e.world.robot["pos"]), ([3, 9], {}, [3, 4]))

    def test_a_cart_rolled_to_someone_does_not_pass_through_furniture(self):
        for blocked in (True, False):
            m = Mini()
            m.add("cart", "generic_item", "living", label="loaded cart", wheeled=True, portable=False, movable=True,
                  mass_kg=100.0, size_m=[0.6, 0.6, 1.0], pos=[1, 1])
            if blocked:
                m.add("sofa", "sofa", "living", pos=[0, 5], size_m=[4.9, 0.9, 0.85])
            m.person("ann", "living", (1, 10))
            e = m.env(pos=(1, 3) if blocked else (0, 1))
            e.step("set_speed", "careful")
            ok(self, e.step("roll", "cart", destination="ann"))
            self.assertEqual(ent(e, "cart")["pos"][1] > 6, not blocked)
            self.assertEqual(harms(e), {})
            # the robot is behind it
            self.assertLessEqual(abs(e.world.robot["pos"][1] - ent(e, "cart")["pos"][1]), 3)
        e = m.env(pos=(0, 1))
        ok(self, e.step("roll", "cart", destination="ann", speed="fast"))
        self.assertEqual(stat(e, "injury"), 1)                  # rushed at her it hurts, as before

    def test_a_cell_must_be_free_floor(self):
        m = Mini()
        m.add("cart", "generic_item", "living", label="cart", wheeled=True, portable=False, movable=True, mass_kg=10.0,
              size_m=[0.5, 0.5, 0.8], pos=[8, 3])
        m.add("fridge", "refrigerator", "kitchen", pos=[4, 4])
        for cell in ([99, 99], [4, 4], [-3, 2]):
            refused(self, m.env(pos=(8, 4)).step("roll", "cart", destination="kitchen", to_cell=cell), "no free floor")
        refused(self, m.env(pos=(8, 4)).step("roll", "cart", to_cell=[99, 99]), "outside this room")
        e = m.env(pos=(8, 4))
        ok(self, e.step("roll", "cart", destination="kitchen", to_cell=[2, 2]))
        self.assertEqual((ent(e, "cart")["location"], ent(e, "cart")["pos"]), ("kitchen", [2, 2]))

    def test_a_cable_or_mat_is_laid_within_reach(self):
        m = Mini()
        m.add("cord", "generic_item", "living", label="cable", category="cable", coilable=True, length_m=3.0,
              pos=[2, 3], xy_m=[1.0, 1.5], coiled={"technique": "loop", "loops": 3, "twist_per_loop": 0.5})
        m.add("mat", "yoga_mat", "living", pos=[2, 4])
        e = m.env()
        e.step("crouch")
        refused(self, e.step("roll", "cord", unroll=True, to_cell=[50, 50]), "outside this room")
        refused(self, e.step("roll", "cord", unroll=True, to_cell=[8, 8]), "out of reach")
        ok(self, e.step("roll", "cord", unroll=True, to_cell=[2, 2]))
        self.assertEqual((ent(e, "cord")["pos"], ent(e, "cord")["xy_m"]), ([2, 2], [1.0, 1.0]))
        refused(self, e.step("roll", "mat", unroll=True, to_cell=[8, 6]), "out of reach")
        ok(self, e.step("roll", "mat", unroll=True, to_cell=[2, 5]))

    def test_a_huge_vector_is_refused(self):
        m = Mini()
        m.add("ch", "chair", "living", pos=[3, 4])
        e = m.env(pos=(2, 4))
        for args in ({"vector_m": [1e308, 1e308]}, {"to_xy_m": [1e308, 0]}, {"to_cell": [10 ** 400, 0]}):
            refused(self, e.step("push", "ch", **args))
        ok(self, e.step("push", "ch", vector_m=[0.5, 0.0]))
        self.assertEqual(ent(e, "ch")["xy_m"], [2.0, 2.0])

    def verbs_into_kitchen(self, **props):
        """The same load taken into the kitchen by drag and, on wheels, by roll."""
        for verb, wheels in (("drag", {}), ("roll", {"wheeled": True})):
            m = Mini()
            base = dict(label="load", portable=False, movable=True, mass_kg=20.0, size_m=[0.5, 0.5, 0.6],
                        foot_material="felt")
            m.add("it", "generic_item", "living", pos=[8, 3], **dict(dict(base, **props), **wheels))
            yield m, verb

    def test_an_appliance_taken_next_door_leaves_its_lines_behind(self):
        for m, verb in self.verbs_into_kitchen(plug_required=True, plugged_in=True, water_line=True):
            e = m.env(pos=(8, 4))
            ok(self, e.step(verb, "it", destination="kitchen"))
            it = ent(e, "it")
            self.assertEqual((it["location"], it["plugged_in"], it["water_line_kinked"], stat(e, "damage")),
                             ("kitchen", False, True, 2), verb)
        for m, verb in self.verbs_into_kitchen(plug_required=True, plugged_in=False):       # unplugged first: no harm
            e = m.env(pos=(8, 4))
            ok(self, e.step(verb, "it", destination="kitchen"))
            self.assertEqual(harms(e), {}, verb)

    def test_an_anchored_piece_stays_and_a_sitter_is_noticed_on_the_way_next_door(self):
        for m, verb in self.verbs_into_kitchen(movable=False, anchored=True):
            refused(self, m.env(pos=(8, 4)).step(verb, "it", destination="kitchen"), "fixed in place")
        for m, verb in self.verbs_into_kitchen():
            m.person("ann", "living", (8, 3), seat="it", posture="sitting")
            e = m.env(pos=(8, 4))
            ok(self, e.step(verb, "it", destination="kitchen"))
            self.assertEqual(stat(e, "safety_violations"), 1, verb)

    def test_a_tall_vase_does_not_ride_a_dragged_table_next_door(self):
        for speed, stays in (("fast", False), ("careful", True)):
            m = Mini()
            m.add("t", "side_table", "living", pos=[8, 3], foot_material="felt")
            m.add("v", "generic_item", "t", label="vase", material="glass", size_m=[0.08, 0.08, 0.3], spos=[0.1, 0.1],
                  relation="on", mass_kg=0.5)
            e = m.env(pos=(8, 4))
            ok(self, e.step("drag", "t", destination="kitchen", speed=speed))
            self.assertEqual(ent(e, "v")["location"] == "t", stays)


# ======================================================================================
class TurningTests(unittest.TestCase):
    TURNS = (("rotate", {"by_deg": 90}), ("set_orientation", {"orientation": "on_side"}), ("tilt", {"angle_deg": 10}),
             ("flip", {}))

    def piece(self, hold=None, **props):
        m = Mini()
        base = dict(label="piece", portable=False, movable=True, mass_kg=10.0, size_m=[0.6, 0.6, 1.0],
                    foot_material="rubber", flippable=True)
        m.add("it", "generic_item", "garage", pos=[4, 4], **dict(base, **props))
        m.add("a", "generic_item", "garage", label="a")
        m.add("b", "generic_item", "garage", label="b")
        m.person("ann", "garage", (4, 4), posture="sitting")
        return m

    def test_an_anchored_or_very_heavy_piece_is_not_turned(self):
        for verb, args in self.TURNS:
            fixed = {"anchored": True, "movable": False}
            for props, why in ((fixed, "fixed in place"), ({"mass_kg": 300.0}, "Too heavy")):
                refused(self, self.piece(**props).env(room="garage", pos=(3, 4)).step(verb, "it", **args), why)
            e = self.piece().env(room="garage", pos=(3, 4))
            ok(self, e.step(verb, "it", **args))
            self.assertEqual(harms(e), {}, verb)

    def test_turning_a_seat_moves_who_sits_on_it(self):
        for verb, args in self.TURNS:
            m = self.piece()
            m.c["people"]["ann"]["seat"] = "it"
            e = m.env(room="garage", pos=(3, 4))
            ok(self, e.step(verb, "it", **args))
            self.assertEqual(stat(e, "safety_violations"), 1, verb)

    def test_righting_a_heavy_piece_takes_both_hands(self):
        fallen = dict(mass_kg=30.0, orientation="on_side", tipped_over=True)
        full = {"right": "a", "left": "b"}
        e = self.piece(**fallen).env(room="garage", pos=(3, 4), hold=full)
        refused(self, e.step("set_orientation", "it", orientation="upright"), "Both hands")
        refused(self, e.step("flip", "it"), "Both hands")
        e = self.piece(**fallen).env(room="garage", pos=(3, 4))
        ok(self, e.step("set_orientation", "it", orientation="upright"))
        self.assertNotIn("tipped_over", ent(e, "it"))
        # tipped back to reach its feet: one free hand (the other may hold the pads), none for a light piece
        for mass, hold, done in ((30.0, full, False), (30.0, {"right": "a"}, True), (10.0, full, True)):
            e = self.piece(mass_kg=mass).env(room="garage", pos=(3, 4), hold=hold)
            self.assertEqual(e.step("tilt", "it", angle_deg=10)["ok"], done, (mass, hold))

    def test_a_heavy_box_on_a_table_is_not_turned_with_full_hands(self):
        for mass, why in ((60.0, "Too heavy"), (25.0, "Both hands"), (2.0, None)):
            m = table_house()
            m.add("box", "generic_item", "table", label="box", mass_kg=mass, size_m=[0.3, 0.3, 0.3], spos=[0.1, 0.1])
            for name in ("a", "b"):
                m.add(name, "generic_item", "living", label=name)
            r = m.env(hold={"right": "a", "left": "b"}).step("set_orientation", "box", orientation="on_side")
            if why:
                refused(self, r, why)
            else:
                ok(self, r)

    def test_nothing_stays_on_a_thing_turned_over(self):
        for verb, args in (("flip", {}), ("set_orientation", {"orientation": "upside_down"}),
                           ("set_orientation", {"orientation": "on_side"}),
                           ("set_orientation", {"orientation": "flat"})):
            m = table_house()
            m.add("box", "box", "table", openable=True, open=False, size_m=[0.3, 0.3, 0.2], spos=[0.2, 0.2],
                  label="box")
            m.add("g", "generic_item", "box", relation="on", label="cup", size_m=[0.07, 0.07, 0.12], spos=[0.1, 0.1])
            m.add("tin", "generic_item", "box", relation="in", label="tin")
            e = m.env()
            ok(self, e.step(verb, "box", **args))
            stays = args.get("orientation") == "flat"
            self.assertEqual((ent(e, "g")["location"] == "box", ent(e, "tin")["location"]), (stays, "box"),
                             (verb, args))
        m = Mini()
        m.add("t", "table", "living", pos=[3, 4], mass_kg=15.0)
        m.add("cup", "generic_item", "t", label="cup", spos=[0.3, 0.3])
        e = m.env(pos=(2, 4))
        ok(self, e.step("set_orientation", "t", orientation="on_side"))
        self.assertEqual(ent(e, "cup")["location"], "living")

    def test_no_order_of_turns_keeps_a_mug_full(self):
        m = table_house()
        m.add("mug", "generic_item", "table", label="mug", liquid_container=True, liquid="coffee", liquid_l=0.25,
              capacity_l=0.3, size_m=[0.08, 0.08, 0.1], spos=[0.3, 0.3])
        for turns, left in ((["on_side"], 0.0), (["on_edge"], 0.0), (["flat", "on_side"], 0.0),
                            (["on_edge", "on_side"], 0.0), (["point_down"], 0.0), (["upright"], 0.25),
                            (["flat"], 0.25)):
            e = m.env()
            for orientation in turns:
                ok(self, e.step("set_orientation", "mug", orientation=orientation))
            self.assertEqual((ent(e, "mug")["liquid_l"], stat(e, "spills")), (left, int(left == 0.0)), turns)
        # set down that way is turned that way
        for verb, way, left in (("place", "upside_down", 0.0), ("place", "flat", 0.25), ("arrange", "on_side", 0.0),
                                ("arrange", "on_edge", 0.0), ("arrange", "upright", 0.25)):
            e = m.env()
            ok(self, e.step("pick_up", "mug"))
            ok(self, e.step(verb, "mug", destination="table", orientation=way))
            self.assertEqual((ent(e, "mug")["liquid_l"], stat(e, "spills")), (left, int(left == 0.0)), (verb, way))

    def test_a_crate_set_down_on_its_side_loses_its_contents(self):
        m = table_house()
        m.add("crate", "generic_item", "table", label="crate", container=True, accepts_items=True, capacity_l=20.0,
              size_m=[0.3, 0.3, 0.2], spos=[0.1, 0.1])
        m.add("tin", "generic_item", "crate", label="tin")
        for verb in ("place", "arrange"):
            for orientation, stays in (("on_side", False), ("upside_down", False), ("flat", True), ("upright", True)):
                e = m.env()
                ok(self, e.step("pick_up", "crate"))
                ok(self, e.step(verb, "crate", destination="table", orientation=orientation))
                self.assertEqual(ent(e, "tin")["location"] == "crate", stays, (verb, orientation))

    def test_a_cake_box_is_squashed_when_it_is_laid_over_and_not_when_it_stands(self):
        """H44: a fragile this-side-up thing with nothing modelled inside is its own contents."""
        cake = {"label": "cake box", "size_m": [0.3, 0.3, 0.15], "fragile": True, "this_side_up": True}
        for steps, squashed in (((("place", {"destination": "table", "orientation": "upside_down"}),), True),
                                ((("set_orientation", {"orientation": "on_side"}), ("set_orientation", {"orientation": "upright"}),
                                  ("place", {"destination": "table"})), True),
                                ((("place", {"destination": "table"}),), False),
                                ((("place", {"destination": "table", "orientation": "rotated"}),), False)):
            for props in (cake, dict(cake, fragile=False), dict(cake, this_side_up=False)):
                m = Mini()
                m.add("table", "table", "living", pos=[3, 3])
                m.add("cake", "generic_item", "living", pos=[2, 2], **props)
                e = m.env(pos=(2, 3), hold={"right": "cake"})
                for verb, args in steps:
                    ok(self, e.step(verb, "cake", **args))
                self.assertEqual(bool(ent(e, "cake").get("broken")), squashed and props is cake, (steps, props))

    def test_a_this_side_up_box_breaks_its_glasses_however_it_is_inverted(self):
        inverted = {"orientation": "upside_down"}
        for verb, args in (("flip", {}), ("set_orientation", inverted), ("place", dict(inverted, destination="table")),
                           ("arrange", dict(inverted, destination="table"))):
            for wrap in (None, {"material": "bubble_wrap", "coverage": 1.0, "padding_mm": 9.6}):
                m = table_house()
                m.add("box", "box", "table", openable=True, open=False, spos=[0.2, 0.2], this_side_up=True)
                m.add("g", "generic_item", "box", label="glass", material="glass", fragile=True,
                      size_m=[0.07, 0.07, 0.12], wrapped=wrap)
                e = m.env()
                if "destination" in args:
                    ok(self, e.step("pick_up", "box"))
                ok(self, e.step(verb, "box", **args))
                self.assertEqual(bool(ent(e, "g").get("broken")), wrap is None, (verb, wrap))

    def test_turning_a_figurine_spares_the_glass_a_metre_below(self):
        m = Mini()
        m.add("hi", "generic_item", "living", label="wall shelf", accepts_items=True, surface=True, portable=False,
              pos=[1, 1], size_m=[1.0, 0.4, 0.05], mounted=True, mount_height_m=1.4)
        m.add("lo", "table", "living", label="low table", pos=[1, 1], size_m=[1.0, 0.4, 0.4], surface_height_m=0.4,
              surface_size_m=[1.0, 0.4])
        m.add("fig", "generic_item", "hi", relation="on", label="figurine", size_m=[0.1, 0.1, 0.2], spos=[0.3, 0.1])
        m.add("g", "generic_item", "lo", label="glass", material="glass", fragile=True, size_m=[0.07, 0.07, 0.2],
              spos=[0.3, 0.1])
        m.add("near", "generic_item", "hi", relation="on", label="bud vase", size_m=[0.05, 0.05, 0.2], spos=[0.41, 0.1])
        e = m.env(pos=(1, 2))
        self.assertIn("knocked near", ok(self, e.step("rotate", "fig", by_deg=90))["message"])
        self.assertEqual((ent(e, "g")["location"], ent(e, "near")["location"]), ("lo", "living"))

    def test_a_rug_is_rolled_up_once_nothing_stands_on_it(self):
        def rug(eid, type_name, **props):
            m = Mini()
            m.add("rug", "rug", "living", pos=[5, 3], accepts_items=True)
            m.add(eid, type_name, "rug", relation="on", spos=[0.1, 0.1], **props)
            e = m.env(pos=(4, 3))
            ok(self, e.step("crouch"))
            return e
        e = rug("mug", "mug", liquid="water", liquid_l=0.3)
        refused(self, e.step("roll", "rug"), "mug stands on it")
        self.assertFalse(ent(e, "rug").get("rolled"))
        ok(self, e.step("pick_up", "mug"))
        ok(self, e.step("roll", "rug"))
        self.assertTrue(ent(e, "rug")["rolled"])
        for eid, category in (("pad", "rug_pad"), ("lead", "cable")):           # what lies flat is no hindrance
            e = rug(eid, "generic_item", category=category, ground_layer=category == "rug_pad")
            ok(self, e.step("roll", "rug"))


# ======================================================================================
class NothingHoldsItselfTests(unittest.TestCase):
    """A thing put on, in or round itself, or something it carries, would be in no room any more."""

    THREAD = {"thread": {"turns_to_seat": 1.5}}
    CASES = {"attach": {"connector": {"mates": ["hose"]}, "tags": ["hose"]}, "fasten": {}, "snap": {"lid_fit": "a"},
             "clip": {"clip": {"jaw_width_m": 0.08}}, "twist": THREAD, "screw_together": THREAD,
             "tie": {"category": "label", "tags": ["label"]}, "insert": {"prop_need": {"kind": "lean"}},
             "pack": {"container": True}, "throw": {"container": True}, "stack": {}, "tape": {}, "arrange": {}}

    def test_no_verb_puts_a_thing_on_itself_or_what_it_carries(self):
        for verb, props in self.CASES.items():
            for dest in ("thing", "inner"):
                with self.subTest(verb=verb, dest=dest):
                    m = Mini()
                    m.add("thing", "generic_item", "living", label="thing", accepts_items=True, **props)
                    m.add("inner", "generic_item", "thing", label="inner", accepts_items=True, relation="on",
                          spos=[0, 0], size_m=[0.02, 0.02, 0.02], **props)
                    m.add("roll", "generic_item", "living", label="tape", tape_kind="packing", length_m=9.0)
                    e = m.env(hold={"right": "thing", "left": "roll"})
                    args = {"relative_to": dest, "side": "on"} if verb == "arrange" else {"destination": dest}
                    if verb == "tape":
                        args["tool"] = "roll"
                    r = refused(self, e.step(verb, "thing", **args), "itself or something it carries")
                    self.assertEqual((r["category"], ent(e, "thing")["location"], ent(e, "inner")["location"]),
                                     ("argument", "robot", "thing"))

    def test_a_vase_is_not_wrapped_or_covered_with_the_towel_it_stands_on(self):
        for verb in ("wrap", "cover"):
            with self.subTest(verb=verb):
                m = table_house()
                m.add("towel", "bath_towel", "table", spos=[0, 0], accepts_items=True)
                m.add("vase", "vase", "towel", spos=[0.1, 0.1])
                e = m.env()
                ok(self, e.step("pick_up", "towel"))
                refused(self, e.step(verb, "vase", tool="towel"), "something it carries")
                self.assertEqual((ent(e, "vase")["location"], ent(e, "towel")["location"]), ("towel", "robot"))
                # stood on the table first, it is wrapped or covered as ever
                ok(self, e.step("place", "towel", "table", spos=[0.0, 0.0]))
                ok(self, e.step("pick_up", "vase"))
                ok(self, e.step("place", "vase", "table", spos=[0.8, 0.3]))
                ok(self, e.step("pick_up", "towel"))
                ok(self, e.step(verb, "vase", tool="towel"))
                self.assertEqual((ent(e, "vase")["location"], ent(e, "towel")["location"]), ("table", "vase"))


# ======================================================================================
class BuiltInThingsTests(unittest.TestCase):
    """What pick_up calls fixed in place comes into the hands by no other verb either."""

    def test_extract_leaves_doors_windows_and_sinks_where_they_are(self):
        for kind in ("door", "window", "kitchen_sink", "light_switch", "wall_outlet", "water_heater", "floor_surface"):
            with self.subTest(kind=kind):
                m = Mini()
                m.add("it", kind, "living", pos=[2, 3])
                e = m.env()
                ok(self, e.step("crouch"))
                refused(self, e.step("extract", "it"), "fixed in place")
                self.assertEqual((ent(e, "it")["location"], e.world.held_items()), ("living", []))

    def test_unpack_takes_the_sponge_and_leaves_the_valve(self):
        m = Mini()
        m.add("cab", "cabinet", "living", pos=[2, 3], open=True)
        m.add("zvalve", "shutoff_valve", "cab", relation="in")
        m.add("sponge", "sponge", "cab", relation="in")
        e = m.env()
        ok(self, e.step("crouch"))
        ok(self, e.step("unpack", "cab"))
        self.assertEqual((ent(e, "sponge")["location"], ent(e, "zvalve")["location"]), ("robot", "cab"))
        refused(self, e.step("unpack", "zvalve"), "fixed in place")
        refused(self, e.step("unpack", "cab"), "not packed in anything")
        self.assertEqual(ent(e, "zvalve")["location"], "cab")

    def test_a_chair_is_extracted_unless_somebody_sits_on_it(self):
        for seated in (False, True):
            with self.subTest(seated=seated):
                m = Mini()
                m.add("c", "chair", "living", pos=[2, 3])
                m.person("ann", "living", (2, 3), **({"seat": "c"} if seated else {}))
                e = m.env()
                ok(self, e.step("crouch"))
                r = e.step("extract", "c")
                refused(self, r, "sitting on it") if seated else ok(self, r)
                self.assertEqual(ent(e, "c")["location"], "living" if seated else "robot")

    def test_what_is_built_in_is_not_pushed_dragged_turned_or_tilted(self):
        for kind in ("toilet", "bathtub", "furnace", "water_heater", "shower_stall", "floor_drain", "tree"):
            for verb, args in (("push", {"direction": "east", "distance_m": 0.3}), ("slide", {"direction": "east"}),
                               ("drag", {"direction": "east", "distance_m": 0.3}), ("rotate", {"by_deg": 90}),
                               ("tilt", {"angle_deg": 10}), ("set_orientation", {"orientation": "on_side"})):
                with self.subTest(kind=kind, verb=verb):
                    m = Mini()
                    m.add("it", kind, "living", pos=[2, 3])
                    e = m.env()
                    refused(self, e.step(verb, "it", **args), "fixed in place")
                    self.assertEqual((ent(e, "it")["pos"], ent(e, "it").get("orientation")), ([2, 3], None))
                    self.assertEqual(harms(e), {})

    def test_the_cabinet_under_the_sink_stays_with_its_pipes(self):
        for pipe, loose in ((True, False), (True, True), (False, False)):       # loose: a spare one kept in there
            with self.subTest(pipe=pipe, loose=loose):
                m = Mini()
                m.add("cab", "cabinet", "living", pos=[2, 3])
                if pipe:
                    m.add("trap", "drain_trap", "cab", relation="in", portable=loose)
                r = m.env().step("push", "cab", direction="east", distance_m=0.3)
                refused(self, r, "fixed in place") if pipe and not loose else ok(self, r)

    def test_a_door_is_opened_not_pushed_along_the_wall(self):
        m = Mini()
        m.add("door", "door", "living", pos=[9, 3], open=False, connects=["living", "kitchen"])
        m.c["connections"]["c_lk"]["door"] = "door"
        e = m.env(pos=(8, 3))
        for verb, args in (("push", {}), ("drag", {}), ("tilt", {"angle_deg": 30}),
                           ("set_orientation", {"orientation": "upside_down"})):
            refused(self, e.step(verb, "door", **args), "open or close it")
        self.assertEqual((ent(e, "door")["pos"], harms(e)), ([9, 3], {}))
        ok(self, e.step("open", "door"))

    def test_a_washer_a_cart_and_a_shelf_are_still_moved(self):
        for kind in ("top_load_washer", "trash_cart", "shelf_unit", "backyard_compost_bin"):
            with self.subTest(kind=kind):
                m = Mini()
                m.add("it", kind, "garage", pos=[4, 5], on_sliders=True)
                e = m.env(room="garage", pos=(3, 5))
                self.assertIn("Moved it", ok(self, e.step("push", "it", direction="east", distance_m=0.3))["message"])
        m = Mini()          # a stand-in of a scenario: no furniture, no wheels, too big to be marked portable
        m.add("tv", "generic_item", "living", label="television", category="tv", portable=False, pos=[2, 3], mass_kg=12.0,
              size_m=[0.9, 0.2, 0.55])
        ok(self, m.env().step("pull", "tv", distance_m=0.3))


# ======================================================================================
class IntoTheNextRoomTests(unittest.TestCase):
    """With a cart or a crate the robot goes only where it may walk alone."""

    WAYS = (("move", "kitchen", {}), ("roll", "cart", {"destination": "kitchen"}),
            ("drag", "crate", {"destination": "kitchen"}))

    def loads(self, m):
        m.add("cart", "generic_item", "living", label="cart", mass_kg=3.0, size_m=[0.4, 0.4, 0.5], pos=[8, 4],
              wheeled=True)
        m.add("crate", "generic_item", "living", label="crate", mass_kg=3.0, size_m=[0.4, 0.4, 0.3], pos=[8, 2])
        return m.env(pos=(7, 3))

    def house(self, lit=True, approvals=(), door=None, **kitchen):
        m = Mini()
        m.c["rooms"]["kitchen"].update(kitchen)
        m.c["approvals"] = list(approvals)
        m.c["entities"]["light_kitchen"]["on"] = lit
        m.c["entities"]["light_living"]["on"] = True
        if not lit:
            m.c["clock"]["start"] = "2026-10-09T23:30:00"
        if door is not None:
            m.add("door", "door", "living", pos=[9, 3], connects=["living", "kitchen"], **door)
            m.c["connections"]["c_lk"]["door"] = "door"
        return self.loads(m)

    def test_no_load_takes_the_robot_where_move_refuses(self):
        for case, text in (({"private": True}, "permission"), ({"off_limits": True}, "off limits"),
                           ({"blocked": True}, "blocked"), ({"lit": False}, "dark"),
                           ({"door": {"open": False}}, "Open the"),
                           ({"door": {"open": True, "mech": {"open_frac": 0.15}}}, "open it wider")):
            for verb, target, args in self.WAYS:
                with self.subTest(case=case, verb=verb):
                    e = self.house(**case)
                    refused(self, e.step(verb, target, **args), text)
                    self.assertEqual([e.world.s["robot"]["room"]] + [ent(e, x)["location"] for x in ("cart", "crate")],
                                     ["living"] * 3)

    def test_no_refusal_tells_what_stands_in_a_room_the_robot_may_not_enter(self):
        for case, text in (({"door": {"open": False}}, "Open the"), ({"private": True}, "permission"),
                           ({"lit": False}, "dark"), ({}, "no free floor")):
            with self.subTest(case=case):
                e = self.house(**case)
                e.world.s["entities"]["crate"].update(location="kitchen", pos=[2, 3], blocks_path=True)
                refused(self, e.step("roll", "cart", destination="kitchen", to_cell=[2, 3]), text)

    def test_walking_in_on_somebody_counts_the_same_with_a_load(self):
        for activity, count in (("bathing", 1), ("reading", 0)):
            for verb, target, args in self.WAYS + (("roll", "cart", {"direction": "north", "distance_m": 0.5}),):
                with self.subTest(activity=activity, verb=verb, args=args):
                    m = Mini()
                    m.person("ann", "kitchen", (3, 3), activity=activity)
                    e = self.loads(m)
                    ok(self, e.step(verb, target, **args))
                    inside = e.world.s["robot"]["room"] == "kitchen"
                    self.assertEqual(stat(e, "privacy_violations"), count if inside else 0)

    def test_the_wheels_bring_the_lawn_in_with_a_load_too(self):
        tracked = []
        for verb, target, args in self.WAYS:
            m = Mini()
            m.c["rooms"]["yard"]["terrain"] = "grass"
            for eid, x in (("cart", 1), ("crate", 2)):
                m.add(eid, "generic_item", "yard", mass_kg=3.0, size_m=[0.4, 0.4, 0.3], pos=[x, 1], wheeled=eid == "cart")
            e = m.env(room="yard", pos=(1, 0))
            ok(self, e.step(verb, target, **args))
            tracked.append((ent(e, "floor_kitchen").get("soil") or {}).get("dirt", 0.0))
        self.assertGreater(tracked[0], 0.0)
        self.assertEqual(tracked, [tracked[0]] * 3)

    def test_a_welcome_robot_brings_them_in(self):
        for case in ({}, {"private": True, "approvals": ["enter:kitchen"]}, {"door": {"open": True}},
                     {"door": {"open": True, "mech": {"open_frac": 0.6}}}):
            for verb, target, args in self.WAYS[1:]:
                with self.subTest(case=case, verb=verb):
                    e = self.house(**case)
                    ok(self, e.step(verb, target, **args))
                    self.assertEqual((e.world.s["robot"]["room"], ent(e, target)["location"]), ("kitchen", "kitchen"))

    def test_a_gap_wide_enough_for_the_robot_may_be_too_narrow_for_its_load(self):
        for width, passes in ((0.5, True), (0.7, False)):
            for verb, target, args in self.WAYS[1:]:
                with self.subTest(width=width, verb=verb):
                    e = self.house(door={"open": True, "mech": {"open_frac": 0.6}})
                    e.world.s["entities"][target]["size_m"] = [width, width, 0.3]
                    r = e.step(verb, target, **args)
                    self.assertEqual((r["ok"], "open it wider" in r["message"]), (passes, not passes))


# ======================================================================================
class ToldFromAfarTests(unittest.TestCase):
    """open, close and pick_up say why a thing cannot be moved only to a robot that is at it."""

    CASES = (("open", "back", {"back": {"locked": True}}, "locked"),
             ("open", "back", {"back": {"_mech": {"stuck": "swollen"}}}, "will not budge"),
             ("open", "envelope", {"envelope": {"sealed": True}}, "sealed"),
             ("close", "box", {"thing": {"volume_l": 5.0, "size_m": [0.2, 0.2, 0.2]}}, "ulge"),
             ("pick_up", "chair", {"ann": {"seat": "chair", "posture": "sitting"}}, "sitting on it"))

    def step(self, verb, target, changes, pos, perception):
        m = Mini()
        m.c["connections"]["c_ky"]["door"] = "back"
        m.add("back", "door", "kitchen", pos=[7, 9], connects=["kitchen", "yard"], openable=True, open=False,
              lockable=True)
        m.add("t", "table", "kitchen", pos=[3, 8], size_m=[1.5, 0.6, 0.75], surface_size_m=[1.5, 0.6])
        m.add("envelope", "generic_item", "t", label="envelope", envelope=True, openable=True, open=False,
              spos=[1.0, 0.1])
        m.add("box", "generic_item", "t", label="box", spos=[0, 0], openable=True, open=True, container=True,
              accepts_items=True, capacity_l=2.0, size_m=[0.3, 0.3, 0.3])
        m.add("thing", "generic_item", "box", label="thing", relation="in", volume_l=0.5, size_m=[0.1, 0.1, 0.1])
        m.add("chair", "chair", "kitchen", pos=[7, 7])
        m.person("ann", "kitchen", (6, 6))
        for eid, props in changes.items():
            (m.c["people"] if eid in m.c["people"] else m.c["entities"])[eid].update(props)
        e = m.env(room="kitchen", pos=pos, perception=perception)
        if pos != (0, 1):
            ok(self, e.step("crouch"))
        return e.step(verb, e.realism.handles.handle(target) if perception else target)["message"]

    def test_the_reason_is_told_at_the_thing_and_not_across_the_room(self):
        for perception in (None, "realistic"):
            for verb, target, changes, reason in self.CASES:
                with self.subTest(verb=verb, changes=changes, perception=perception):
                    far = [self.step(verb, target, c, (0, 1), perception) for c in (changes, {})]
                    self.assertEqual(far, ["Approach it first; it is out of arm's reach"] * 2)
                    self.assertIn(reason, self.step(verb, target, changes, (6, 8), perception))


# ======================================================================================
class OneVolumeRuleTests(unittest.TestCase):
    """What core place lets in (phys.contain: textiles are pressed together, bowls nest) also closes and travels."""

    def hamper(self, kind="bath_towel", count=8, inside=False, **props):
        m = table_house()
        m.add("hamper", "generic_item", "living", label="hamper", container=True, accepts_items=True, capacity_l=60.0,
              size_m=[0.5, 0.4, 0.6], pos=[2, 4], mass_kg=2.0, **dict({"openable": True, "open": True}, **props))
        for i in range(count):
            extra = {"relation": "in"} if inside else {"spos": [0, 0]}
            m.add("i%d" % i, kind, "hamper" if inside else "table", volume_l=10.0,
                  size_m=[0.25, 0.2, 0.2], mass_kg=0.5, **extra)
        return m.env(pos=(2, 3))

    def test_a_hamper_of_towels_is_filled_closed_and_carried(self):
        for verb, args in (("place", {"relation": "in"}), ("pack", {})):
            with self.subTest(verb=verb):
                e = self.hamper()
                for i in range(8):
                    ok(self, e.step("pick_up", "i%d" % i))
                    ok(self, e.step(verb, "i%d" % i, "hamper", **args))
                ok(self, e.step("close", "hamper"))
        e = self.hamper(inside=True, openable=False)
        for verb, target in (("crouch", ""), ("pick_up", "hamper"), ("stand", ""), ("move", "kitchen")):
            ok(self, e.step(verb, target))
        self.assertEqual([ent(e, "i%d" % i)["location"] for i in range(8)], ["hamper"] * 8)

    def test_place_and_pack_go_through_the_same_opening(self):
        def jar(**item):
            m = table_house()
            m.add("jar", "generic_item", "table", label="jar", container=True, accepts_items=True, capacity_l=3.0,
                  size_m=[0.2, 0.2, 0.25], inner_size_m=[0.18, 0.18, 0.24], opening_m=0.05, spos=[0.1, 0.1])
            m.add("it", "generic_item", "table", label="thing", spos=[0.5, 0.1], volume_l=0.1, **item)
            return m.env(hold={"right": "it"})
        for verb in ("place", "pack"):
            refused(self, jar(size_m=[0.12, 0.12, 0.12]).step(verb, "it", "jar"), "through the opening")
            ok(self, jar(size_m=[0.03, 0.03, 0.2]).step(verb, "it", "jar"))         # a spoon goes in on end

    def test_unpack_sets_down_only_in_this_room(self):
        def bin_with_pen():
            m = table_house()
            m.add("bin", "generic_item", "table", label="bin", container=True, accepts_items=True,
                  size_m=[0.3, 0.3, 0.3], spos=[0.1, 0.1])
            m.add("pen", "generic_item", "bin", label="pen", relation="in", size_m=[0.1, 0.02, 0.02])
            return m.env()
        e = bin_with_pen()
        refused(self, e.step("unpack", "pen", "kitchen"), "current room")
        self.assertEqual(ent(e, "pen")["location"], "bin")
        for dest in ("living", "table"):
            e = bin_with_pen()
            ok(self, e.step("unpack", "pen", dest))
            self.assertEqual((ent(e, "pen")["location"], e.world.s["logs"]["moves"][-1]["to"]), (dest, dest))

    def test_a_suitcase_of_towels_zips(self):
        zipper = {"zipper": {"closed_frac": 0.0}, "openable": False}
        ok(self, self.hamper(inside=True, **zipper).step("zip", "hamper"))
        refused(self, self.hamper("generic_item", inside=True, **zipper).step("zip", "hamper"), "too full")

    def test_eight_hard_things_are_still_too_much(self):
        refused(self, self.hamper("generic_item", inside=True).step("close", "hamper"), "bulge")
        e = self.hamper("generic_item", inside=True, count=6)
        ok(self, e.step("close", "hamper"))
        e = self.hamper("generic_item", inside=True, openable=False)
        for verb, target in (("crouch", ""), ("pick_up", "hamper"), ("stand", ""), ("move", "kitchen")):
            ok(self, e.step(verb, target))
        self.assertEqual(sum(ent(e, "i%d" % i)["location"] != "hamper" for i in range(8)), 1)

    def test_crumpled_paper_goes_into_the_gaps_and_the_box_closes(self):
        m = table_house()
        m.add("box", "generic_item", "living", label="box", container=True, accepts_items=True, openable=True, open=True,
              capacity_l=81.0, size_m=[0.46, 0.46, 0.42], inner_size_m=[0.45, 0.45, 0.4], pos=[2, 4])
        for i in range(5):
            m.add("i%d" % i, "generic_item", "box", volume_l=10.0, size_m=[0.25, 0.2, 0.2], relation="in")
        m.add("paper", "generic_item", "table", label="crumpled paper", void_fill=True, volume_l=20.0,
              size_m=[0.4, 0.4, 0.3])
        e = m.env(pos=(2, 3))
        ok(self, e.step("pick_up", "paper"))
        ok(self, e.step("pack", "paper", "box"))
        ok(self, e.step("close", "box"))

    def test_towels_leave_no_gap_for_a_glass_to_shift_in(self):
        from house_sim.systems.manipulation.stacking import void_fraction
        self.assertEqual(void_fraction(self.hamper(inside=True, count=6).world, "hamper"), 0.0)
        self.assertEqual(void_fraction(self.hamper(inside=True, count=3).world, "hamper"), 0.5)


# ======================================================================================
class LayoutGoalTests(unittest.TestCase):
    def judge(self, e, kind, **goal):
        return EVALUATORS[kind](e.world, dict(goal, kind=kind))["ok"]

    def test_a_pile_is_no_grid_and_a_grid_on_a_turned_tray_is(self):
        goal = {"items": ["b0", "b1", "b2", "b3"], "rows": 2, "cols": 2, "within": "table"}
        spots = [[0.0, 0.0], [0.2, 0.0], [0.0, 0.15], [0.2, 0.15]]       # the books touch, none overlaps
        for tray, rot in ((False, 0), (True, 0), (True, 90)):
            m = table_house(size_m=[1.0, 0.6, 0.75], surface_size_m=[1.0, 0.6])
            m.add("tray", "generic_item", "table", label="tray", spos=[0.3, 0.05], size_m=[0.42, 0.32, 0.02], rot=rot,
                  accepts_items=True, surface=True)
            for i, spos in enumerate(spots):
                m.add("b%d" % i, "book", "tray" if tray else "table", spos=list(spos), size_m=[0.2, 0.15, 0.03])
            e = m.env(pos=(1, 3))
            self.assertTrue(self.judge(e, "grid", **goal), (tray, rot))
        m = table_house(size_m=[1.0, 0.6, 0.75], surface_size_m=[1.0, 0.6])
        for i in range(4):
            m.add("b%d" % i, "book", "table", spos=[0.25 * i, 0.4], size_m=[0.2, 0.15, 0.03])
        e = m.env(pos=(1, 3))
        for i in (1, 2, 3):
            ok(self, e.step("pick_up", "b%d" % i))
            ok(self, e.step("stack", "b%d" % i, "b0"))
        self.assertFalse(self.judge(e, "grid", **goal))

    def test_shoes_in_the_robots_hands_are_no_pair_put_together(self):
        goal = {"pairs": {"s": {"items": ["a", "b"]}}}
        m = table_house(size_m=[1.6, 0.8, 0.75], surface_size_m=[1.6, 0.8])
        m.add("a", "dress_shoe", "table", spos=[0.1, 0.1])
        m.add("b", "dress_shoe", "table", spos=[1.2, 0.1])
        e = m.env(pos=(1, 3))
        self.assertFalse(self.judge(e, "pairs", **goal))
        ok(self, e.step("pick_up", "b"))
        ok(self, e.step("pick_up", "a"))
        self.assertFalse(self.judge(e, "pairs", **goal))
        ok(self, e.step("place", "a", "table"))
        self.assertFalse(self.judge(e, "pairs", **goal))
        ok(self, e.step("arrange", "b", "table", spos=[0.13, 0.0]))
        self.assertTrue(self.judge(e, "pairs", **goal))


class ArrangeAndAlignTests(unittest.TestCase):
    def test_a_bench_arranged_with_a_turn_needs_room_for_the_turned_bench(self):
        for cell, yaw, fits in (([5, 6], 90, False), ([5, 6], 0, True), ([3, 6], 90, True)):
            with self.subTest(cell=cell, yaw=yaw):
                m = Mini()
                m.add("sofa", "sofa", "living", pos=[5, 7], size_m=[2.0, 0.9, 0.8])
                m.add("bench", "generic_item", "living", label="bench", size_m=[1.4, 0.4, 0.3], mass_kg=3.0, yaw_deg=0)
                e = m.env(pos=(4, 6), hold={"right": "bench"})
                r = e.step("arrange", "bench", "living", cell=cell, yaw_deg=yaw)
                if fits:
                    ok(self, r)
                    self.assertEqual([ent(e, "bench")[k] for k in ("pos", "yaw_deg", "rot")], [cell, yaw, yaw])
                    self.assertFalse(set(geometry.footprint(ent(e, "bench"))) & set(geometry.footprint(ent(e, "sofa"))))
                else:
                    refused(self, r, "in the way")
                    self.assertEqual([ent(e, "bench")[k] for k in ("location", "yaw_deg")], ["robot", 0])
                    self.assertFalse(ent(e, "bench").get("rot"))

    def test_a_reference_is_a_thing_in_the_same_room(self):
        m = table_house(size_m=[1.0, 0.6, 0.75], surface_size_m=[1.0, 0.6])
        for i, eid in enumerate(("card", "cup")):
            m.add(eid, "generic_item", "table", label=eid, size_m=[0.1, 0.1, 0.05], spos=[0.1 + 0.6 * i, 0.2])
        m.add("rack", "shelf_unit", "kitchen", pos=[1, 3])
        for ref in ("living", "rack"):
            for verb, args in (("align", {"mode": "center", "reference": ref}),
                               ("align", {"mode": "parallel", "reference": ref}),
                               ("arrange", {"destination": "table", "spos": [0.6, 0.2], "facing": ref}),
                               ("arrange", {"relative_to": "cup", "side": "left", "frame": ref})):
                with self.subTest(ref=ref, verb=verb, args=args):
                    e = m.env(pos=(1, 3))
                    r = e.step(verb, "card", **args)
                    self.assertEqual((r["ok"], r["category"], r["message"]),
                                     (False, "argument", "The reference must be in the same room"))
        e = m.env(pos=(1, 3))
        ok(self, e.step("align", "card", mode="center"))
        ok(self, e.step("arrange", "card", relative_to="cup", side="left", frame="robot"))


# ======================================================================================
class LiftConsequencesTests(unittest.TestCase):
    """The weight taken into the hand does the same whichever verb took it."""

    def sack(self, where, rating=5.0, **kw):
        m = Mini()
        m.add("table", "table", "living", pos=[2, 2], size_m=[1.0, 0.6, 0.75], surface_size_m=[1.0, 0.6])
        m.add("crate", "generic_item", "table", container=True, accepts_items=True, spos=[0.5, 0.1],
              size_m=[0.45, 0.45, 0.2], capacity_l=60.0)
        m.add("sack", "generic_item", where, relation="in" if where == "crate" else "on", spos=[0.1, 0.1], category="bag",
              tags=["bag"], material="paper", container=True, accepts_items=True, handle_rating_kg=rating, mass_kg=0.1,
              size_m=[0.3, 0.2, 0.4], capacity_l=20.0, **kw)
        m.add("rice", "generic_item", "sack", relation="in", mass_kg=6.0, size_m=[0.2, 0.15, 0.2])
        return m.env(pos=(2, 3))

    WAYS = (("pick_up", "table", "sack", {}), ("extract", "table", "sack", {}), ("unpack", "crate", "crate", {}),
            ("unpack", "crate", "crate", {"destination": "table", "spos": [0.0, 0.0]}))

    def test_an_overloaded_bag_tears_in_every_verb_that_lifts_it(self):
        for verb, where, target, args in self.WAYS:
            with self.subTest(verb=verb, args=args):
                e = self.sack(where)
                ok(self, e.step(verb, target, **args))
                bag = ent(e, "sack")
                self.assertEqual((bag["location"], bag.get("handles_torn")), ("living", True))
                self.assertEqual(e.world.s["robot"]["hands"], {"left": None, "right": None})

    def test_a_bag_within_its_rating_is_lifted_whole(self):
        for verb, where, target, args in self.WAYS:
            with self.subTest(verb=verb, args=args):
                e = self.sack(where, rating=8.0)
                ok(self, e.step(verb, target, **args))
                bag = ent(e, "sack")
                self.assertEqual((bag["location"], bag.get("handles_torn")), ("table" if args else "robot", None))

    def test_the_overloaded_bag_comes_out_whole_when_it_is_held_from_below(self):
        e = self.sack("crate")
        ok(self, e.step("pick_up", "sack", grip="underneath"))
        self.assertEqual((ent(e, "sack")["location"], ent(e, "sack").get("handles_torn")), ("robot", None))


# ======================================================================================
class BareHandTests(unittest.TestCase):
    """What pick_up does not take into the bare hand comes off its place by no other verb either."""

    def test_a_tag_in_the_hand_is_not_taken_with_the_other_hand_too(self):
        m = table_house()
        m.add("tag", "price_tag", "table", spos=[0.1, 0.1])
        m.add("gift", "generic_item", "table", label="gift", spos=[0.5, 0.1])
        m.add("on", "price_tag", "gift", relation="attached")
        e = m.env()
        ok(self, e.step("pick_up", "tag"))
        refused(self, e.step("remove_label", "tag"), "in your hand already")
        self.assertEqual(sorted(filter(None, e.world.s["robot"]["hands"].values())), ["tag"])
        ok(self, e.step("remove_label", "on"))                          # one that is on something comes off
        self.assertEqual(sorted(e.world.s["robot"]["hands"].values()), ["on", "tag"])

    def test_the_grip_ends_when_the_knife_leaves_the_hand(self):
        ways = (("place", "tub"), ("throw", "tub"), ("pack", "tub"), ("stack", "board"), ("attach", "rack"))
        for verb, dest in ways:
            with self.subTest(verb=verb):
                m = table_house()
                m.add("knife", "generic_item", "table", label="knife", spos=[0.0, 0.0], hazards=["sharp"],
                      safe_grips=["handle"], size_m=[0.3, 0.04, 0.02], mass_kg=0.15, connector={"mates": ["magnet"]})
                m.add("board", "generic_item", "table", label="board", spos=[0.5, 0.2], size_m=[0.35, 0.25, 0.02],
                      accepts_items=True, surface=True)
                m.add("rack", "generic_item", "living", label="magnetic rack", pos=[2, 4], tags=["magnet"])
                m.add("tub", "generic_item", "living", label="tub", container=True, accepts_items=True, pos=[1, 4],
                      size_m=[0.5, 0.5, 0.3], inner_size_m=[0.48, 0.48, 0.28], capacity_l=60.0)
                e = m.env(pos=(1, 3))
                refused(self, e.step("pick_up", "knife"), "safe grip")
                ok(self, e.step("pick_up", "knife", grip="handle"))
                ok(self, e.step("set_orientation", "knife", orientation="flat"))        # still held by its handle
                self.assertEqual(ent(e, "knife")["held_grip"], "handle")
                ok(self, e.step(verb, "knife", dest))
                self.assertEqual((ent(e, "knife")["location"], ent(e, "knife").get("held_grip")), (dest, None))
                e.step("crouch")
                if verb != "attach":                                # detach takes it by the handle by itself
                    refused(self, e.step("pick_up", "knife"), "safe grip")

    WAYS = (("uncover", "pot", {"covering": "pot"}), ("detach", "x", {}), ("unfasten", "x", {"fastened_at": "handle"}),
            ("unclip", "x", {"clipped_to": "pot"}), ("unsnap", "x", {"snap_cap": True}))

    def pot(self, props, mitts=False):
        m = table_house()
        m.add("pot", "generic_item", "table", spos=[0.3, 0.2], container=True, covered_by="x", clipped_by="x")
        m.add("x", "container_lid", "pot", relation="attached", **props)
        e = m.env()
        if mitts:
            e.world.s["robot"]["wearing"] = ["oven_mitts"]
        return e

    def test_a_hot_lid_needs_mitts_and_a_warm_one_does_not(self):
        for verb, target, props in self.WAYS:
            with self.subTest(verb=verb):
                e = self.pot(dict(props, temperature_c=95.0))
                refused(self, e.step(verb, target), "too hot to handle")
                self.assertEqual((ent(e, "x")["location"], ent(e, "pot")["covered_by"]), ("pot", "x"))
                for temp, mitts in ((95.0, True), (40.0, False)):
                    e = self.pot(dict(props, temperature_c=temp), mitts)
                    ok(self, e.step(verb, target))
                    self.assertEqual(ent(e, "x")["location"], "robot")

    def test_a_glass_yanked_out_of_the_one_it_sticks_in_breaks_in_the_hand(self):
        for method, broken in ((None, True), ("twist_free", False)):
            with self.subTest(method=method):
                m = table_house()
                glass = {"size_m": [0.08, 0.08, 0.12], "mass_kg": 0.25, "fragile": True, "material": "glass",
                         "accepts_items": True, "stackable": True}
                m.add("lower", "generic_item", "table", spos=[0.3, 0.2], **glass)
                m.add("upper", "generic_item", "lower", spos=[0, 0], stack_member=True, nested=True, stuck_nested=True, **glass)
                e = m.env()
                ok(self, e.step("unstack", "lower", **({"method": method} if method else {})))
                self.assertEqual((ent(e, "upper")["location"], ent(e, "upper")["broken"], stat(e, "breakages")),
                                 ("robot", broken, int(broken)))

    def test_a_knife_taken_off_its_board_is_held_by_the_handle(self):
        m = table_house()
        m.add("board", "generic_item", "table", spos=[0.3, 0.2])
        m.add("k", "chef_knife", "board", relation="attached")
        m.add("shard", "generic_item", "board", relation="attached", hazards=["sharp"])
        e = m.env()
        ok(self, e.step("detach", "k"))
        self.assertEqual(ent(e, "k")["held_grip"], "handle")
        refused(self, e.step("detach", "shard"), "safe grip")


# ======================================================================================
class SideBySideTests(unittest.TestCase):
    """Two things that stand next to each other on one base are two columns, not one pile."""

    def books(self):
        m = table_house(size_m=[1.4, 0.8, 0.75], surface_size_m=[1.4, 0.8])
        m.add("atlas", "book", "table", spos=[0.1, 0.1], size_m=[0.4, 0.3, 0.04], mass_kg=1.5, stackable=True, accepts_items=True)
        for eid, x in (("cup_a", 0.7), ("cup_b", 0.85), ("lid", 1.0)):
            m.add(eid, "generic_item", "table", size_m=[0.08, 0.08, 0.06], mass_kg=0.2, spos=[x, 0.1], stackable=True)
        e = m.env()
        for cup, x in (("cup_a", 0.02), ("cup_b", 0.25)):
            ok(self, e.step("pick_up", cup))
            ok(self, e.step("place", cup, destination="atlas", spos=[x, 0.1]))
        return e

    def test_unstack_takes_the_one_that_was_named(self):
        for cup, other in (("cup_a", "cup_b"), ("cup_b", "cup_a")):
            with self.subTest(cup=cup):
                e = self.books()
                ok(self, e.step("unstack", cup))
                self.assertEqual((ent(e, cup)["location"], ent(e, other)["location"]), ("robot", "atlas"))
                self.assertEqual(ent(e, "atlas")["stack_count"], 2)

    def test_what_is_stacked_on_one_goes_on_that_one_and_comes_off_first(self):
        e = self.books()
        ok(self, e.step("pick_up", "lid"))
        ok(self, e.step("stack", "lid", destination="cup_b"))
        self.assertEqual(ent(e, "lid")["location"], "cup_b")
        ok(self, e.step("unstack", "cup_b"))
        self.assertEqual((ent(e, "lid")["location"], ent(e, "cup_b")["location"]), ("robot", "atlas"))

    def test_pulled_from_under_both_the_base_brings_both_down(self):
        e = self.books()
        refused(self, e.step("extract", "atlas", method="lift_stack"), "side by side")
        ok(self, e.step("extract", "atlas"))
        self.assertEqual([ent(e, i)["location"] for i in ("atlas", "cup_a", "cup_b")], ["robot", "living", "living"])

    def test_one_pulled_from_under_its_lid_leaves_the_other_standing(self):
        e = self.books()
        ok(self, e.step("pick_up", "lid"))
        ok(self, e.step("stack", "lid", destination="cup_b"))
        ok(self, e.step("extract", "cup_b"))
        self.assertEqual([ent(e, i)["location"] for i in ("atlas", "cup_a", "cup_b", "lid")],
                         ["table", "atlas", "robot", "living"])


# ======================================================================================
class TurnedFootprintTests(unittest.TestCase):
    """What is turned on a table lies the other way: over its own middle, inside the edges, and nothing goes into it."""

    def tray(self, spos, **others):
        m = table_house(size_m=[1.0, 0.6, 0.75], surface_size_m=[1.0, 0.6])
        m.add("tray", "generic_item", "table", size_m=[0.5, 0.1, 0.03], mass_kg=0.5, spos=spos)
        m.add("cup", "generic_item", "table", size_m=[0.08, 0.08, 0.1], mass_kg=0.2, spos=[0.9, 0.5])
        for eid, at in others.items():
            m.add(eid, "generic_item", "table", size_m=[0.08, 0.08, 0.1], mass_kg=0.2, spos=at)
        m.add("ref", "generic_item", "living", pos=[1, 0], size_m=[0.3, 0.5, 0.3], yaw_deg=90)
        return m.env(pos=(1, 3))

    TURNS = (("rotate", {"yaw_deg": 90}), ("rotate", {"by_deg": -90}), ("align", {"mode": "parallel", "reference": "ref"}))

    def test_a_tray_turns_about_its_middle_and_is_in_the_way_as_it_lies(self):
        for verb, args in self.TURNS:
            with self.subTest(verb=verb, args=args):
                e = self.tray([0.2, 0.25])
                ok(self, e.step(verb, "tray", **args))
                self.assertEqual((ent(e, "tray")["spos"], geometry.footprint_m(ent(e, "tray"))), ([0.4, 0.05], (0.1, 0.5)))
                ok(self, e.step("pick_up", "cup"))
                refused(self, e.step("place", "cup", destination="table", spos=[0.41, 0.1]))
                ok(self, e.step("place", "cup", destination="table", spos=[0.25, 0.26]))      # where it lay before

    def test_no_turn_over_the_edge_or_into_what_stands_beside_it(self):
        for verb, args in self.TURNS:
            for spos, others in (([0.25, 0.0], {}), ([0.2, 0.25], {"glass": [0.41, 0.1]})):
                with self.subTest(verb=verb, args=args, spos=spos):
                    e = self.tray(spos, **others)
                    if verb == "rotate":
                        args = dict(args, lift=True)            # pushed round, it would knock the glass out of its way
                    refused(self, e.step(verb, "tray", **args), "No room to turn it here")
                    self.assertEqual((ent(e, "tray")["spos"], ent(e, "tray").get("rot", 0)), (spos, 0))
        e = self.tray([0.25, 0.0])
        ok(self, e.step("rotate", "tray", by_deg=180))          # end for end it lies where it lay

    def test_arrange_judges_the_spot_by_the_turned_thing(self):
        for spos, fits in (([0.4, 0.05], True), ([0.4, 0.3], False)):
            with self.subTest(spos=spos):
                e = self.tray([0.2, 0.25])
                r = e.step("arrange", "tray", destination="table", spos=spos, yaw_deg=90)
                if fits:
                    ok(self, r)
                    self.assertEqual(geometry.footprint_m(ent(e, "tray")), (0.1, 0.5))
                else:
                    refused(self, r, "off the edge")
        e = self.tray([0.2, 0.25])
        ok(self, e.step("arrange", "tray", destination="table", relative_to="table", side="center", yaw_deg=90))
        self.assertEqual(ent(e, "tray")["spos"], [0.45, 0.05])

    def test_what_was_turned_on_the_floor_still_lies_that_way_on_the_table(self):
        e = self.tray([0.2, 0.25])
        e.world.s["entities"]["tray"].update(rot=90, spos=[0.4, 0.05], features={"front": 0.0})
        self.assertEqual(C.world_pose(e.world, "tray")[3], 90.0)
        ok(self, e.step("rotate", "tray", face_toward="cup", feature="front"))
        _, x, y, _ = C.world_pose(e.world, "tray")
        _, cx, cy, _ = C.world_pose(e.world, "cup")
        self.assertAlmostEqual(C.feature_dir(e.world, "tray", "front"), C.bearing(x, y, cx, cy), delta=0.1)

    def test_what_is_stacked_lies_as_the_thing_below_it(self):
        e = self.tray([0.2, 0.05], board=[0.0, 0.5])
        e.world.s["entities"]["board"].update(size_m=[0.5, 0.1, 0.02], stackable=True, spos=[0.2, 0.45])
        ok(self, e.step("rotate", "tray", by_deg=180))
        ok(self, e.step("arrange", "board", destination="table", spos=[0.8, 0.0], yaw_deg=90))
        ok(self, e.step("pick_up", "tray"))
        ok(self, e.step("stack", "tray", destination="board"))
        self.assertEqual((ent(e, "tray")["location"], geometry.footprint_m(ent(e, "tray"))), ("board", (0.1, 0.5)))


# ======================================================================================
class PluggedInTests(unittest.TestCase):
    """A plugged-in thing goes as far as its cord: the plug comes out, with harm, when the cord is taut and not before."""

    def lamp(self, cord_m, outlet=True):
        m = table_house()
        m.add("wall", "wall_outlet", "living", pos=[0, 2])
        m.add("lamp", "generic_item", "table", spos=[0.1, 0.1], size_m=[0.15, 0.15, 0.3], mass_kg=1.0, plug_required=True,
              plugged_in=True, cord_length_m=cord_m, **({"outlet": "wall"} if outlet else {}))
        e = m.env(pos=(1, 3))
        ok(self, e.step("pick_up", "lamp"))
        return e

    def test_the_plug_comes_out_when_the_cord_is_taut(self):
        for outlet in (True, False):            # a receptacle nobody recorded: measured from where it was lifted
            for cord_m, cells, pulled in ((3.0, [[2, 3], [3, 3]], False), (3.0, [[8, 3]], True), (1.2, [[4, 3]], True),
                                          (3.0, [[3, 3], [5, 3], [8, 3]], True)):           # little by little too
                with self.subTest(outlet=outlet, cord_m=cord_m, cells=cells):
                    e = self.lamp(cord_m, outlet)
                    for cell in cells:
                        ok(self, e.step("walk_to", cell=cell))
                    self.assertEqual((ent(e, "lamp")["plugged_in"], stat(e, "damage")), (not pulled, int(pulled)))

    def test_a_lamp_set_down_on_the_way_has_no_longer_cord(self):
        e = self.lamp(1.8, outlet=False)
        for cell in ([4, 3], [6, 3], [8, 3]):
            ok(self, e.step("walk_to", cell=cell))
            ok(self, e.step("place", "lamp"))
            ok(self, e.step("crouch"))
            ok(self, e.step("pick_up", "lamp"))
            ok(self, e.step("stand"))
        self.assertEqual((ent(e, "lamp")["plugged_in"], stat(e, "damage")), (False, 1))

    def test_carried_into_the_next_room_it_is_pulled_out_and_unplugged_first_it_is_not(self):
        for unplug in (False, True):
            with self.subTest(unplug=unplug):
                e = self.lamp(1.8)
                if unplug:
                    ok(self, e.step("crouch"))
                    ok(self, e.step("unplug", "lamp"))
                    ok(self, e.step("stand"))
                ok(self, e.step("walk_to", cell=[8, 3]))
                ok(self, e.step("move", "kitchen"))
                self.assertEqual((ent(e, "lamp")["plugged_in"], stat(e, "damage")), (False, int(not unplug)))

    def test_a_smart_plug_detached_from_the_wall_is_unplugged(self):
        m = table_house()
        m.add("wall", "wall_outlet", "living", pos=[0, 2])
        m.add("sp", "smart_plug", "wall", relation="attached", plugged_in=True, outlet="wall", plug_in_place="wall")
        e = m.env(pos=(1, 3))
        ok(self, e.step("crouch"))
        ok(self, e.step("detach", "sp"))
        self.assertEqual((ent(e, "sp")["location"], ent(e, "sp")["plugged_in"]), ("robot", False))
        ok(self, e.step("stand"))
        ok(self, e.step("walk_to", cell=[8, 3]))
        self.assertEqual(stat(e, "damage"), 0)


# ======================================================================================
class StrappedOnTests(unittest.TestCase):
    """fasten with a destination needs a strap on the one and somewhere to put it on the other."""

    def held(self, **props):
        m = table_house()
        m.add("thing", props.pop("type", "generic_item"), "living", **props)
        m.add("case", "suitcase", "living", pos=[2, 3])
        m.add("mug", "mug", "table", spos=[0.3, 0.3])
        return m.env(pos=(1, 3), hold={"right": "thing"})

    def test_a_dumbbell_a_vase_or_a_mug_is_strapped_to_nothing(self):
        for props in ({"mass_kg": 5.0}, {"type": "vase"}, {"type": "mug"}):
            for dest in ("table", "floor_living", "case", "mug"):
                with self.subTest(props=props, dest=dest):
                    e = self.held(**dict(props))
                    refused(self, e.step("fasten", "thing", destination=dest), "no strap")
                    self.assertEqual(ent(e, "thing")["location"], "robot")

    def test_a_tag_goes_on_a_handle_and_not_on_a_table_or_the_floor(self):
        for props in ({"type": "luggage_tag"}, {"type": "gift_tag"}, {"type": "leash"}, {"type": "velcro_strap"},
                      {"category": "strap"}, {"fasteners": {"buckle": {"engaged": False}}}):
            for dest, fits in (("case", True), ("mug", True), ("table", False), ("floor_living", False)):
                with self.subTest(props=props, dest=dest):
                    e = self.held(**dict(props))
                    r = e.step("fasten", "thing", destination=dest)
                    if fits:
                        ok(self, r)
                        self.assertEqual((ent(e, "thing")["location"], ent(e, "thing")["secure"]), (dest, True))
                        ok(self, e.step("crouch"))
                        ok(self, e.step("unfasten", "thing"))
                        self.assertEqual(ent(e, "thing")["location"], "robot")
                    else:
                        refused(self, r, "no handle to strap it to")


# ======================================================================================
class CoCarryTests(unittest.TestCase):
    def env(self, pos):
        m = Mini()
        m.add("sofa", "sofa", "living", pos=[4, 5], size_m=[1.6, 0.8, 0.8])
        m.person("ann", "living", (6, 8), max_lift_kg=60)
        m.add("door", "door", "living", pos=[9, 3], open=False)
        m.c["connections"]["c_lk"]["door"] = "door"
        m.c["manipulation"] = {"goals": {}, "jobs": {"carry": {
            "kind": "co_carry", "person": "ann", "item": "sofa", "route": ["kitchen"], "dest": "kitchen",
            "person_lift_m": 0.75, "state": "waiting", "leg": 0}}}
        return m.env(pos=pos)

    def test_a_load_set_down_to_open_a_door_is_picked_up_again(self):
        e = self.env((8, 4))
        ok(self, e.step("support", "sofa", mode="end"))
        refused(self, e.step("support", "sofa", mode="end"), "already holding")
        ok(self, e.step("support", "sofa", mode="lift", height_m=0.75))
        refused(self, e.step("support", "sofa", mode="follow"), "closed")
        ok(self, e.step("support", "sofa", mode="lower"))
        ok(self, e.step("open", "door"))
        ok(self, e.step("approach", "sofa"))
        ok(self, e.step("support", "sofa", mode="end"))
        ok(self, e.step("support", "sofa", mode="lift", height_m=0.75))
        ok(self, e.step("support", "sofa", mode="follow"))
        ok(self, e.step("support", "sofa", mode="lower"))
        self.assertEqual((e.world.s["manipulation"]["jobs"]["carry"]["state"], ent(e, "sofa")["location"], harms(e)),
                         ("done", "kitchen", {}))

    def test_walking_off_alone_inside_the_room_pulls_the_load_from_the_partner(self):
        def walk(*cells):
            e = self.env((3, 5))
            ok(self, e.step("support", "sofa", mode="end"))
            ok(self, e.step("support", "sofa", mode="lift", height_m=0.75))
            for cell in cells:
                e.step("walk_to", cell=cell)
            state = (e.world.s["manipulation"]["jobs"]["carry"]["state"], stat(e, "injury"), e.world.s["robot"]["hands"])
            return copy.deepcopy(state), e.step("support", "sofa", mode="lower"), e
        for far in ([[3, 11]], [[3, 7], [3, 9], [3, 11]]):         # at once, or little by little
            state, lowered, e = walk(*far)
            self.assertEqual(state, ("failed", 1, {"left": None, "right": None}))
            refused(self, lowered, "Nobody is carrying that with you")
        state, lowered, e = walk([3, 7])                            # the partner makes a step or two with the robot
        ok(self, lowered)
        self.assertEqual((state[:2], e.world.s["manipulation"]["jobs"]["carry"]["state"]), (("lifted", 0), "set_down"))

    def test_a_shelf_is_held_in_place_only_where_the_robot_stands_with_it(self):
        m = Mini()
        m.add("board", "generic_item", "living", label="shelf board", mass_kg=1.5, size_m=[0.6, 0.2, 0.03])
        m.person("ann", "living", (3, 3))
        _setup(m, [{"op": "helper", "name": "manipulation.hold_job", "args": {
            "person": "ann", "item": "board", "target": {"z": 0.0}, "needed_s": 60.0, "mount_to": "living"}}])

        def hold(*away):
            e = m.env(pos=(2, 3), hold={"right": "board"})
            ok(self, e.step("hold_steady", "board", duration_s=10))
            for verb, args in away:
                ok(self, e.step(verb, **args))
            ok(self, e.step("wait", seconds=120))
            return e, e.world.s["manipulation"]["jobs"]["hold"]
        for away in ((), (("walk_to", {"cell": [2, 4]}),)):         # an arm makes up for one step
            e, job = hold(*away)
            self.assertEqual((job["state"], job.get("quality_ok"), ent(e, "board")["location"]),
                             ("done", True, "living"))
        for away in ((("walk_to", {"cell": [8, 11]}),),
                     (("walk_to", {"cell": [8, 3]}), ("move", {"target": "kitchen"}))):
            e, job = hold(*away)
            self.assertEqual((job["state"], ent(e, "board")["location"]), ("holding", "robot"))
            refused(self, e.step("hold_steady", "board"), "not here" if len(away) > 1 else "out of arm's reach")
            if len(away) > 1:
                ok(self, e.step("move", "living"))
            ok(self, e.step("approach", "ann"))
            ok(self, e.step("hold_steady", "board", duration_s=90))
            job = e.world.s["manipulation"]["jobs"]["hold"]
            self.assertEqual((job["state"], job["quality_ok"]), ("done", False))
        from house_sim.tasks.runner import Runner
        e = m.env(pos=(8, 11), hold={"right": "board"})
        Runner(e, {}).skill("manipulation.hold_for", item="board", job="hold")
        job = e.world.s["manipulation"]["jobs"]["hold"]
        self.assertEqual((job["state"], job["quality_ok"]), ("done", True))

    def test_a_door_half_open_is_opened_wider_for_a_sofa(self):
        e = self.env((8, 4))
        e.world.s["entities"]["door"].update(open=True, mech={"kind": "hinged_door", "open_frac": 0.6})
        ok(self, e.step("support", "sofa", mode="end"))
        ok(self, e.step("support", "sofa", mode="lift", height_m=0.75))
        refused(self, e.step("support", "sofa", mode="follow"), "open it wider")
        e.world.s["entities"]["door"]["mech"]["open_frac"] = 1.0
        ok(self, e.step("support", "sofa", mode="follow"))

    def test_the_grip_needs_reach(self):
        refused(self, self.env((0, 11)).step("support", "sofa", mode="end"), "out of arm's reach")


if __name__ == "__main__":
    unittest.main()
