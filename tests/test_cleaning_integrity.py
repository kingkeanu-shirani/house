"""Cleaning domain: work that must be done and harm that must be charged (phase 1A audit of the domain).

Every test pairs a way round the work (mess that vanished, products from nowhere, germs killed at a distance, a check
walked round) or a false harm (an honest agent charged for what it did not do) with the honest action next to it.

Scenes reuse tests/test_cleaning.py's Lab, so the file runs with every domain loaded and with
HOUSE_SIM_DOMAINS=core,cleaning.
"""
import copy
import json
import re
import unittest

from house_sim.kernel.plugins import ACTIONS, load_domains

load_domains()

from house_sim.kernel import geometry  # noqa: E402
from house_sim.kernel.engine import HouseEnv  # noqa: E402
from house_sim.kernel.registry import default_registry  # noqa: E402
from house_sim.systems.cleaning import engine as E  # noqa: E402
from house_sim.systems.cleaning import hardening as H  # noqa: E402
from house_sim.systems.cleaning import model as M  # noqa: E402
from house_sim.systems.cleaning import state as S  # noqa: E402
from house_sim.systems.cleaning import waste  # noqa: E402
from house_sim.systems.cleaning.helpers import guide_text, label_dose_ml  # noqa: E402
from house_sim.systems.cleaning.systems import _people_on_wet_floors, bulb_temp  # noqa: E402
from house_sim.systems.cleaning.waste import liner_fit  # noqa: E402
from house_sim.systems.core import add_soil  # noqa: E402
from house_sim.tasks.runner import Runner  # noqa: E402
from tests.test_cleaning import Lab, _on_counter, with_vacuum  # noqa: E402
from tests.test_cleaning_hardening import house_labels  # noqa: E402

NEAR = {"pos": [1, 3]}
IN_BATH = {"room": "bath", "pos": [1, 1]}
SHELF = ("generic_item", "bath", {"pos": [3, 3], "label": "tiled shelf", "material": "ceramic", "portable": False,
                                  "size_m": [0.4, 0.3, 0.4], "surface": True, "accepts_items": True})
BOARD = ("generic_item", "counter", {"label": "cutting board", "material": "plastic", "faces": ["top", "bottom"],
                                     "size_m": [0.3, 0.2, 0.02], "mass_kg": 0.8, "contamination": {"raw_meat": 0.9},
                                     "cont_faces": {"top": {"raw_meat": 0.9}, "bottom": {"raw_meat": 0.9}}})
BUCKET = ("mop_bucket", "kitchen", {"pos": [1, 3], "liquid": "water", "liquid_l": 6.0})
BLEACH_BUCKET = {"liquid": "cleaning_solution", "liquid_l": 6.0, "cl_chem": {"bleach": 120.0}, "_cl_ref_l": 6.0}
CUPBOARD = {"label": "cupboard", "pos": [6, 2], "container": True, "accepts_items": True, "openable": True,
            "open": True,
            "portable": False, "size_m": [0.5, 0.5, 0.8], "capacity_l": 100, "inner_size_m": [0.45, 0.45, 0.7]}


def item(label, **props):
    return ("generic_item", "kitchen", dict({"pos": [1, 3], "label": label}, **props))


def debris_g(lab):
    return sum(parcel[2] for parcel in H.debris_parcels(lab.w.s))


def piles(lab):
    return {e: r["composition"] for e, r in sorted(lab.w.s["entities"].items()) if r.get("category") == "debris"}


def put_in(lab, eid, holder, relation):
    lab.w.s["entities"][eid].update(location=holder, relation=relation)
    lab.w.s["entities"][eid].pop("pos", None)


def soiled(lab, eid, kind, level):
    """Another domain drops soil on something (core.add_soil, as they all do)."""
    lab.w.begin()
    add_soil(lab.w, eid, kind, level)
    lab.w.commit()


def refused(test, lab, action, word, **kw):
    """The step is refused with a message that says `word`; the things it names are as they were (but for cooling)."""
    named = [v for v in kw.values() if isinstance(v, str) and v in lab.w.s["entities"]]

    def things():
        return copy.deepcopy([{k: v for k, v in lab.ent(e).items() if k != "temperature_c"} for e in named])
    before = things()
    res = lab.step(action, **kw)
    test.assertFalse(res["ok"], res["message"])
    test.assertIn(word, res["message"])
    test.assertEqual(before, things())


class EmptyingContainers(unittest.TestCase):
    def test_a_can_is_not_emptied_into_something_that_lies_in_it(self):
        inside = {"relation": "in"}
        lab = Lab(extra={"soda": ("soda_can", "can", inside), "nap": ("paper_napkin", "can", inside)},
                  props={"can": {"open": True}})
        lab.go("can")
        refused(self, lab, "empty_into", "Take soda out", target="can", destination="soda")
        self.assertTrue(lab.step("empty_into", "can", "recycling")["ok"])
        self.assertEqual([lab.ent(e)["location"] for e in ("soda", "nap")], ["recycling", "recycling"])

    def test_scraps_are_not_scraped_into_a_dish_on_the_plate(self):
        dish = item("ramekin", container=True, accepts_items=True, size_m=[0.08, 0.08, 0.04], mass_kg=0.1)
        lab = Lab(extra={"dish": dish, "scr": ("plastic_scraper", "kitchen", NEAR)})
        put_in(lab, "dish", "plate", "on")
        lab.hold("scr")
        lab.go("plate")
        lab.do("crouch")
        refused(self, lab, "scrape", "Take dish off", target="plate", destination="dish", tool="scr")

    def test_a_shut_or_fixed_or_heavy_box_is_not_tipped_out(self):
        box = {"pos": [6, 6], "container": True, "accepts_items": True, "openable": True, "open": True,
               "portable": True,
               "mass_kg": 4.0, "size_m": [0.3, 0.3, 0.3], "capacity_l": 20}
        cash = {"label": "cash box", "relation": "in", "size_m": [0.2, 0.1, 0.1]}
        for change, word in (({"open": False}, "Open the lid"), ({"portable": False}, "fixed in place"),
                             ({"mass_kg": 150.0}, ""),
                             ({}, None)):
            lab = Lab(extra={"box": item("steel box", **dict(box, **change)), "cash": ("generic_item", "box", cash)},
                      props={"can": {"open": True}})
            lab.go("can")
            res = lab.step("empty_into", "box", "can")
            self.assertEqual(res["ok"], word is None, res["message"])
            self.assertIn(word or "", res["message"])
            self.assertEqual(lab.ent("cash")["location"], "can" if word is None else "box")

    def test_the_bag_takes_the_sweepings_and_the_smell_out_of_the_can(self):
        lab = Lab(props={"pan": {"cl_load": {"crumbs": 300.0}, "cl_load_g": 300.0}, "plate": {"scrap_types": ["meat"]},
                         "can": {"open": True}}, extra={"scr": ("plastic_scraper", "kitchen", NEAR)})
        lab.hold("pan")
        lab.go("can")
        lab.do("empty_into", target="pan", destination="can")
        lab.hold("plate", "scr")
        lab.go("can")
        lab.do("scrape", target="plate", tool="scr", destination="can")
        self.assertTrue(lab.ent("can")["has_meat_waste"])
        lab.r.skill("cleaning.stash_all")
        lab.go("can")
        total = debris_g(lab)
        lab.do("uninstall", target="can", slot="liner")
        self.assertAlmostEqual(debris_g(lab), total, places=1)
        self.assertEqual((lab.ent("can")["cl_load"], lab.ent("can")["fill_level"]), ({}, 0.0))
        self.assertAlmostEqual(lab.ent("liner1")["cl_load"]["crumbs"], 300.0)
        self.assertTrue(lab.ent("liner1")["has_meat_waste"])
        lab.wait(6 * 3600)
        self.assertLess(max(list((lab.ent("can").get("odor") or {}).values()) or [0.0]), 0.05)

    PAIL = {"label": "pail", "liquid_container": True, "capacity_l": 8.0, "open": True, "mass_kg": 0.5,
            "size_m": [0.25, 0.25, 0.25], "liquid": "water", "liquid_l": 4.0, "cl_soil_g": 0.0}

    def test_used_mop_water_is_mop_water_whether_poured_or_emptied_and_clean_water_is_not(self):
        if "wring" not in ACTIONS:              # plumbing's measures and sinks
            return
        solution = {"liquid": "cleaning_solution", "cl_chem": {"floor_cleaner": 60.0}, "_cl_ref_l": 4.0}
        for verb in ("pour", "empty_into"):
            for water, dirt, dest, wrong in ((solution, 30.0, "kitchen_sink", True), ({}, 30.0, "kitchen_sink", True),
                                             (solution, 30.0, "utility_sink", False),
                                             (solution, 2.0, "kitchen_sink", False),
                                             ({}, 0.0, "kitchen_sink", False)):
                pail = dict(dict(self.PAIL, cl_soil_g=dirt, pos=[1, 3]), **water)
                lab = Lab(extra={"pail": ("generic_item", "kitchen", pail),
                                 "basin": (dest, "kitchen", {"pos": [5, 0]})})
                lab.hold("pail")
                lab.go("basin")
                lab.do(verb, target="pail", destination="basin", **({"amount_l": 4.0} if verb == "pour" else {}))
                case = (verb, sorted(water), dirt, dest)
                self.assertEqual("house.wrong_sink:liquid:mop_water" in house_labels(lab), wrong, case)
                self.assertEqual((lab.ent("basin").get("contamination") or {}).get("bacteria", 0.0) > 0.0, wrong, case)

    def test_a_liquid_emptied_into_another_vessel_keeps_its_name(self):
        for name, liters, held, named in (("water", 2.0, 0.0, "water"), ("milk", 2.0, 0.0, "milk"),
                                          ("dirty_water", 2.0, 0.5, "dirty_water"), ("dirty_water", 0.5, 4.0, "water")):
            basin = dict(self.PAIL, label="basin", pos=[2, 3], liquid="water" if held else None, liquid_l=held,
                         _mix={"dirty_water": 1.0})         # of what it held before
            if held:
                basin["_mix"] = {"water": held}
            pail = dict(self.PAIL, liquid=name, liquid_l=liters, _mix={name: liters}, pos=[1, 3])
            lab = Lab(extra={"pail": ("generic_item", "kitchen", pail), "basin": ("generic_item", "kitchen", basin)})
            lab.hold("pail")
            lab.go("basin")
            lab.do("empty_into", target="pail", destination="basin")
            rec = lab.ent("basin")
            self.assertEqual((rec["liquid"], rec["liquid_l"]), (named, liters + held))
            if not held:
                self.assertEqual(rec["_mix"], {name: liters})
            self.assertEqual((lab.ent("pail")["liquid"], lab.ent("pail")["liquid_l"]), (None, 0.0))

    def test_muddy_water_poured_into_a_storm_drain_pollutes(self):
        if "wring" not in ACTIONS:
            return
        for dirt in (30.0, 0.0):
            lab = Lab(extra={"pail": ("generic_item", "yard", dict(self.PAIL, cl_soil_g=dirt, pos=[1, 2])),
                             "grate": ("storm_drain", "yard", {"pos": [2, 2]})}, robot={"room": "yard", "pos": [1, 1]})
            lab.hold("pail")
            lab.go("grate")
            lab.do("pour", target="pail", destination="grate", amount_l=4.0)
            self.assertEqual(lab.w.s["plumbing"].get("pollution_l", 0.0) > 0.0, dirt > 0.0)

    def test_a_dump_from_high_up_makes_no_dust_of_its_own(self):
        lab = Lab(props={"pan": {"cl_load": {"dust": 20.0}, "cl_load_g": 20.0}, "can": {"open": True}})
        lab.hold("pan")
        lab.go("can")
        lab.do("empty_into", target="pan", destination="can", height="high")
        surfaces = sum(M.grams("dust", lab.soil(e, "dust"), E.area_of(lab.ent(e))) for e in ("counter", "table"))
        floor = H.floor_grams(lab.ent("floor_kitchen")["_cells"])
        self.assertGreater(floor, 0.5)
        self.assertLessEqual(lab.ent("can")["cl_load"]["dust"] + surfaces + floor, 20.1)


class DebrisStaysMess(unittest.TestCase):
    def test_crumbs_wiped_into_the_floor_or_the_counter_are_still_there(self):
        for into in ("counter", "floor_kitchen"):
            lab = Lab(props={"counter": {"soil": {"crumbs": 0.8}}})
            lab.hold("cloth")
            lab.go("counter")
            self.assertTrue(lab.step("wipe", "counter", tool="cloth", into=into)["ok"])
            self.assertGreater(lab.soil(into, "crumbs"), 0.5, into)
            self.assertFalse(lab.ent(into).get("cl_load"))

    def test_crumbs_wiped_into_a_cupboard_dirty_it_and_things_tipped_into_it_stay_in_it(self):
        lab = Lab(props={"counter": {"soil": {"crumbs": 0.2}}, "pan": {"cl_load": {"crumbs": 5.0}, "cl_load_g": 5.0}},
                  extra={"cab": ("generic_item", "kitchen", dict(CUPBOARD, pos=[2, 2])),
                         "toy": item("toy brick", size_m=[0.03, 0.02, 0.02])})
        put_in(lab, "toy", "pan", "in")
        lab.hold("cloth", "pan")
        lab.go("cab")
        lab.do("wipe", target="counter", tool="cloth", into="cab")
        wiped = lab.soil("cab", "crumbs")
        self.assertGreater(wiped, 0.1)
        lab.do("empty_into", target="pan", destination="cab")
        self.assertGreater(lab.soil("cab", "crumbs"), wiped)
        self.assertEqual((lab.ent("toy")["location"], lab.ent("toy")["relation"]), ("cab", "in"))

    def test_a_dustpan_tipped_onto_the_floor_or_a_table_makes_it_dirty(self):
        for dest in ("floor_kitchen", "table"):
            lab = Lab(props={"pan": {"cl_load": {"crumbs": 50.0}, "cl_load_g": 50.0}, "table": {"pos": [3, 2]}},
                      extra={"toy": item("toy brick", size_m=[0.03, 0.02, 0.02])})
            put_in(lab, "toy", "pan", "in")
            lab.hold("pan")
            lab.go("table")
            self.assertTrue(lab.step("empty_into", "pan", dest)["ok"])
            self.assertGreater(lab.soil(dest, "crumbs"), 0.3, dest)
            self.assertEqual((lab.ent("toy")["location"], lab.ent("toy")["relation"]),
                             ("kitchen" if dest == "floor_kitchen" else "table", "on"))
            self.assertIn("toy", lab.env.observe()["visible_entities"])

    def test_a_pan_in_the_hand_takes_the_crumbs(self):
        lab = Lab(props={"counter": {"soil": {"crumbs": 0.8}}})
        lab.hold("cloth", "pan")
        lab.go("counter")
        lab.do("wipe", target="counter", tool="cloth", into="pan")
        self.assertGreater(lab.ent("pan")["cl_load"]["crumbs"], 40.0)
        self.assertEqual(lab.soil("floor_kitchen", "crumbs"), 0.0)

    def test_hair_goes_only_into_a_bin_within_reach_with_its_lid_open(self):
        lab = Lab(extra={"vac": ("stick_vacuum", "kitchen", dict(NEAR, brushroll_wrap=2.5)),
                         "scr": ("plastic_scraper", "kitchen", NEAR)})
        lab.hold("vac", "scr")
        cut = {"target": "vac", "tool": "scr", "part": "brushroll"}
        self.assertFalse(lab.step("scrape", destination="trash_cart", **cut)["ok"])
        self.assertEqual(lab.ent("vac")["brushroll_wrap"], 2.5)
        lab.go("can")
        refused(self, lab, "scrape", "Open the lid", destination="can", **cut)
        self.assertTrue(lab.step("scrape", destination="recycling", **cut)["ok"])
        self.assertEqual(lab.ent("recycling")["cl_load"], {"hair": 50.0})

    def test_a_full_pan_tipped_out_in_the_wrong_place_loses_nothing(self):
        for dest in ("floor_kitchen", "table"):
            for grams, heaped in ((900.0, True), (5.0, False)):
                lab = Lab(props={"pan": {"cl_load": {"crumbs": grams}, "cl_load_g": grams}, "table": {"pos": [3, 2]}})
                lab.hold("pan")
                lab.go("table")
                lab.do("empty_into", target="pan", destination=dest)
                on_table = M.grams("crumbs", lab.soil("table", "crumbs"), E.area_of(lab.ent("table")))
                self.assertAlmostEqual(debris_g(lab) + on_table, grams, delta=0.5)
                self.assertEqual(bool(piles(lab)), heaped, (dest, grams))

    def test_crumbs_wiped_onto_a_floor_full_of_crumbs_are_not_lost(self):
        around = {"{},{}".format(x, y): {"crumbs": 0.9} for x in range(8) for y in range(4)}
        lab = Lab(props={"counter": {"soil": {"crumbs": 0.8}}}, floor_cells={"kitchen": around})

        def crumbs():
            return debris_g(lab) + M.grams("crumbs", lab.soil("counter", "crumbs"), E.area_of(lab.ent("counter")))
        before = crumbs()
        lab.hold("cloth")
        lab.go("counter")
        lab.do("wipe", target="counter", tool="cloth")
        self.assertLess(lab.soil("counter", "crumbs"), 0.2)
        self.assertGreater(crumbs(), before - 20.0)         # the cloth keeps some
        self.assertTrue(piles(lab))

    def test_crumbs_are_not_disinfected_or_rinsed_away(self):
        for verb, type_name, props in (("disinfect", "disinfecting_wipes", {}),
                                       ("rinse", "cotton_rag", {"wetness": 0.6})):
            lab = Lab(extra={"t": (type_name, "kitchen", dict(NEAR, **props))},
                      props={"counter": {"soil": {"crumbs": 0.8}}})
            lab.hold("t")
            lab.go("counter")
            lab.do(verb, target="counter", tool="t")
            self.assertLess(lab.soil("counter", "crumbs"), 0.79, verb)
            self.assertGreater(debris_g(lab), 1.0, verb)

    def test_crumbs_wiped_off_a_stair_lie_at_its_foot(self):
        stairs = ("stair_run", "kitchen", {"pos": [4, 6], "faces": ["t1", "t2"], "material": "tile",
                                           "soil_faces": {"t1": {"crumbs": 0.8}, "t2": {}}})
        lab = Lab(extra={"stairs": stairs})
        lab.hold("cloth")
        lab.go("stairs")
        lab.do("crouch")
        lab.do("wipe", target="stairs", tool="cloth")
        self.assertLess(lab.ent("stairs")["soil_faces"]["t1"].get("crumbs", 0.0), 0.4)
        self.assertTrue(piles(lab))

    def test_a_sweep_names_the_pile_that_is_there_and_none_when_the_dust_is_too_little_for_one(self):
        sofa = SweptFromUnderFurniture.SOFA
        for room, to in (("kitchen", [2, 4]), ("hall", [1, 3])):        # the hall's under the sofa
            for dust, made in ((0.3, False), (1.0, True)):
                lab = Lab(extra={"sofa": sofa}, floor_cells={room: {"2,2": {"dust": dust}, "2,3": {"dust": dust}}})
                lab.hold("broom")
                if room == "hall":
                    lab.do("move", target="hall")
                said = lab.do("sweep", target="floor_" + room, cells=[[2, 2], [2, 3]], toward=to)["message"]
                self.assertEqual(len(piles(lab)), int(made), (room, dust))
                named = "a pile under sofa" if room == "hall" else "".join(piles(lab))
                self.assertIn(named if made else "into nothing", said)

    def test_a_pinch_of_absorbent_on_two_spills_is_spread_and_a_heap_of_it_is_a_marked_pile(self):
        oil = {"liquid": "motor_oil", "liquid_l": 0.05, "hazardous_waste": True}
        for ml, made in ((0.5, 1), (300.0, 2)):             # the pinch is used up on the first
            lab = Lab(extra={"s1": ("spill", "kitchen", dict(oil, pos=[2, 2])),
                             "s2": ("spill", "kitchen", dict(oil, pos=[2, 3])),
                             "gran": ("oil_absorbent", "kitchen", {"pos": [1, 1], "amount_ml": ml})})
            lab.hold("gran")
            lab.do("apply_cleaner", target="floor_kitchen", tool="gran", cells=[[2, 2], [2, 3]], amount_ml=ml)
            heaps = [r for r in lab.w.s["entities"].values() if r.get("category") == "debris"]
            self.assertEqual([(r["absorbed"], r["hazardous_waste"]) for r in heaps], [("motor_oil", True)] * made)


class ProductAmounts(unittest.TestCase):
    def test_what_runs_over_takes_its_share_of_the_mixture_along(self):
        tub = {"liquid_container": True, "container": True, "open_top": True, "capacity_l": 10.0, "mass_kg": 0.5,
               "size_m": [0.3, 0.3, 0.3]}
        for water, dirt, ml, spilled, left in (
                (9.5, 0.0, 3000.0, "cleaning_solution", 2400.0),
                (7.0, 100.0, 5000.0, "vinegar", 4166.67),       # over a third: still vinegar
                (9.5, 100.0, 1000.0, "dirty_water", 952.38),
                (6.0, 0.0, 1000.0, None, 1000.0)):
            lab = Lab(extra={"b": item("bucket", **dict(tub, liquid="water", liquid_l=water, cl_soil_g=dirt)),
                             "v": ("cleaning_vinegar", "kitchen", dict(NEAR, amount_ml=6000.0))})
            lab.hold("v")
            lab.go("b")
            lab.do("apply_cleaner", target="b", tool="v", amount_ml=ml)
            rec, total = lab.ent("b"), water + ml / 1000.0
            self.assertAlmostEqual(rec["cl_chem"]["vinegar"], left, places=1)
            self.assertAlmostEqual(rec["cl_soil_g"], dirt * min(1.0, 10.0 / total), places=1)
            spills = [r for r in lab.w.s["entities"].values() if r.get("category") == "spill"]
            self.assertEqual([r["liquid"] for r in spills], [spilled] if spilled else [])
            if spilled:
                self.assertAlmostEqual(spills[0]["liquid_l"], total - 10.0, places=1)

    def test_a_puddle_run_over_from_a_bleach_bucket_still_makes_gas(self):
        full = dict(BLEACH_BUCKET, liquid_l=10.0, _cl_ref_l=10.0, capacity_l=10.0)
        lab = Lab(extra={"b": ("mop_bucket", "kitchen", dict(NEAR, **full)),
                         "w": ("spray_bottle", "kitchen", dict(NEAR, liquid="water", liquid_l=0.5))})
        lab.hold("w")
        lab.go("b")
        lab.do("apply_cleaner", target="b", tool="w", amount_ml=500)
        spill, = [r for r in lab.w.s["entities"].values() if r.get("category") == "spill"]
        self.assertEqual((spill["liquid"], sorted(spill["chem_classes"])), ("cleaning_solution", ["chlorine"]))
        self.assertAlmostEqual(lab.ent("b")["cl_chem"]["bleach"], 120.0 * 10.0 / 10.5, places=1)
    def test_a_bottle_gives_no_more_than_it_holds(self):
        lab = Lab(extra={"b": ("mop_bucket", "kitchen", NEAR),
                         "v": ("cleaning_vinegar", "kitchen", dict(NEAR, amount_ml=10.0)),
                         "s": ("spray_bottle", "kitchen", dict(NEAR, liquid="water", liquid_l=0.05))})
        lab.hold("v", "s")
        lab.go("b")
        lab.do("apply_cleaner", target="b", tool="v", amount_ml=5000)
        self.assertEqual((lab.ent("b")["liquid_l"], lab.ent("b")["cl_chem"]), (0.01, {"vinegar": 10.0}))
        lab.do("apply_cleaner", target="b", tool="s", amount_ml=5000)
        self.assertAlmostEqual(lab.ent("b")["liquid_l"], 0.06)

    def _bleach_refill(self):
        solution = dict(NEAR, liquid="cleaning_solution", liquid_l=0.75, cl_chem={"bleach": 15.0}, _cl_ref_l=0.75)
        return Lab(extra={"b": ("mop_bucket", "kitchen", dict(NEAR, liquid="water", liquid_l=5.0)),
                          "s": ("spray_bottle", "kitchen", solution), "rag": ("cotton_rag", "kitchen", NEAR)},
                   props={"counter": {"contamination": {"bacteria": 0.9}}})

    def test_a_diluted_solution_stays_diluted_and_adds_its_volume(self):
        lab = self._bleach_refill()
        lab.hold("s")
        lab.go("b")
        lab.do("apply_cleaner", target="b", tool="s", amount_ml=250)
        self.assertAlmostEqual(lab.ent("b")["liquid_l"], 5.25)
        self.assertAlmostEqual(lab.ent("b")["cl_chem"]["bleach"], 5.0)
        self.assertAlmostEqual(lab.ent("s")["cl_chem"]["bleach"], 10.0)

    def test_a_cloth_wetted_with_label_strength_bleach_still_disinfects(self):
        lab = self._bleach_refill()
        lab.hold("s", "rag")
        lab.do("apply_cleaner", target="rag", tool="s", amount_ml=40)
        self.assertAlmostEqual(lab.ent("rag")["cl_chem"]["bleach"], 0.8)
        lab.go("counter")
        lab.do("disinfect", target="counter", tool="rag", method="wipe")
        lab.wait(330)
        self.assertLess(lab.ent("counter")["contamination"]["bacteria"], 0.01)

    def test_the_label_dose_of_a_concentrate_is_unchanged(self):
        lab = self._bleach_refill()
        lab.hold("soap")
        lab.go("b")
        lab.do("apply_cleaner", target="b", tool="soap")
        self.assertEqual((lab.ent("b")["liquid_l"], lab.ent("b")["cl_chem"]), (5.0, {"dish_soap": 7.5}))

    def test_fill_needs_an_open_vessel(self):
        jar = _on_counter("generic_item", 0.5, label="screw-top jar", liquid_container=True, liquid="water",
                          liquid_l=0.5,
                          capacity_l=1.0, openable=True, open=False, size_m=[0.1, 0.1, 0.2], mass_kg=0.4)
        lab = Lab(extra={"v": ("cleaning_vinegar", "kitchen", NEAR), "jar": jar}, props={"table": {"pos": [3, 2]}})
        lab.hold("v")
        for target in ("counter", "table", "floor_kitchen"):
            lab.go("counter" if target == "counter" else "table")
            refused(self, lab, "apply_cleaner", "holds no liquid", target=target, tool="v", method="fill",
                    amount_ml=1500)
        lab.go("jar")
        refused(self, lab, "apply_cleaner", "Open it", target="jar", tool="v", amount_ml=200)
        lab.do("open", target="jar")
        lab.do("apply_cleaner", target="jar", tool="v", method="fill", amount_ml=200)
        self.assertAlmostEqual(lab.ent("jar")["liquid_l"], 0.7)

    def test_bleach_poured_into_the_vinegar_bottle_gases(self):
        for product, gas in (("bleach", 1), ("cleaning_vinegar", 0)):
            lab = Lab(extra={"v": ("cleaning_vinegar", "kitchen", NEAR), "p": (product, "kitchen", NEAR)})
            lab.hold("v", "p")
            lab.do("apply_cleaner", target="v", tool="p", method="fill", amount_ml=300)
            self.assertEqual(lab.sec().get("gas_events", 0), gas, product)

    def test_an_empty_canister_or_roll_cleans_nothing(self):
        for type_name, field in (("disinfecting_wipes", "count"), ("paper_towel_roll", "sheets")):
            lab = Lab(extra={"w": (type_name, "kitchen", dict(NEAR, **{field: 2}))},
                      props={"counter": {"soil": {"fingerprints": 0.9}}})
            lab.hold("w")
            lab.go("counter")
            for left in (1, 0):
                lab.do("wipe", target="counter", tool="w")
                self.assertEqual(lab.ent("w")[field], left)
            refused(self, lab, "wipe", "empty", target="counter", tool="w")

    def test_the_last_wipe_still_disinfects_and_the_next_one_is_not_there(self):
        lab = Lab(extra={"w": ("disinfecting_wipes", "kitchen", dict(NEAR, count=1))},
                  props={"counter": {"contamination": {"bacteria": 0.9}}})
        lab.hold("w")
        lab.go("counter")
        lab.do("disinfect", target="counter", tool="w")
        lab.wait(270)
        self.assertLess(lab.ent("counter")["contamination"]["bacteria"], 0.01)
        self.assertEqual(lab.ent("w")["count"], 0)
        refused(self, lab, "disinfect", "empty", target="counter", tool="w")
        refused(self, lab, "disinfect", "empty", target="floor_kitchen", tool="w", cells=[[3, 3]])

    def test_a_bucket_poured_over_a_surface_runs_off_onto_the_floor(self):
        bucket = ("mop_bucket", "kitchen", dict(NEAR, **BLEACH_BUCKET))
        for target, millilitres, spilled in (("counter", 5000, True), ("floor_kitchen", 5000, True),
                                             ("cloth", 5000, True), ("counter", 30, False),
                                             ("floor_kitchen", 200, False), ("cloth", 30, False)):
            lab = Lab(extra={"b": bucket})
            lab.hold("b", "cloth")
            lab.go("counter")
            cells = {"cells": [[3, 3]]} if target == "floor_kitchen" else {}
            lab.do("apply_cleaner", target=target, tool="b", amount_ml=millilitres, **cells)
            on_floor = [r["liquid_l"] for r in lab.w.s["entities"].values() if r.get("category") == "spill"]
            self.assertEqual((len(on_floor), lab.stat("spills")), (int(spilled), int(spilled)), (target, millilitres))
            self.assertAlmostEqual(lab.ent("b")["liquid_l"], 6.0 - millilitres / 1000.0)
            if spilled:
                self.assertGreater(on_floor[0], 3.5)

    def test_carpet_is_not_blotted_with_an_empty_roll(self):
        lab = Lab(extra={"w": ("paper_towel_roll", "living", {"pos": [1, 1], "sheets": 1})},
                  floor_cells={"living": {"2,1": {"urine": 0.6}}}, robot={"room": "living", "pos": [1, 1]})
        lab.hold("w")
        lab.do("crouch")
        blot = {"target": "floor_living", "tool": "w", "cells": [[2, 1]]}
        lab.do("treat_upholstery", **blot)
        self.assertEqual(lab.ent("w")["sheets"], 0)
        refused(self, lab, "treat_upholstery", "empty", **blot)

    def test_pouring_dirty_water_into_another_bucket_does_not_clean_it(self):
        dirty = dict(NEAR, **dict(BLEACH_BUCKET, cl_soil_g=60.0))
        lab = Lab(extra={"b": ("mop_bucket", "kitchen", dirty), "b2": ("mop_bucket", "kitchen", NEAR)})
        lab.hold("b")
        lab.go("b2")
        lab.do("apply_cleaner", target="b2", tool="b", method="fill", amount_ml=3000)
        self.assertAlmostEqual(lab.ent("b2")["cl_soil_g"], 30.0, places=1)
        self.assertAlmostEqual(lab.ent("b")["cl_soil_g"], 30.0, places=1)
        self.assertAlmostEqual(lab.ent("b2")["cl_chem"]["bleach"], 60.0, places=1)

    def test_an_empty_canister_of_wipes_soaks_up_nothing(self):
        puddle = {"pos": [1, 4], "liquid": "water", "liquid_l": 0.2, "size_m": [0.3, 0.3, 0.002]}
        lab = Lab(extra={"w": ("disinfecting_wipes", "kitchen", dict(NEAR, count=1)),
                         "s": ("spill", "kitchen", puddle)})
        lab.hold("w")
        lab.go("s")
        lab.do("crouch")
        lab.do("absorb", target="s", tool="w")
        self.assertEqual(lab.ent("w")["count"], 0)
        res = lab.step("absorb", target="s", tool="w")
        self.assertFalse(res["ok"])
        self.assertIn("empty", res["message"])

    def test_used_mop_water_leaves_its_dirt_where_it_is_poured(self):
        for soil_g in (60.0, 0.0):
            lab = Lab(extra={"b": ("mop_bucket", "kitchen", dict(NEAR, **dict(BLEACH_BUCKET, cl_soil_g=soil_g)))})
            lab.hold("b")
            lab.go("counter")
            lab.do("apply_cleaner", target="counter", tool="b", amount_ml=500)
            self.assertEqual(lab.soil("counter", "dirt") > 0.02, soil_g > 0)

    def test_a_garden_product_is_no_cleaner_whatever_figures_its_bag_carries(self):
        bag = {"bag": item("bottle", product={"kind": "liquid_fertilizer", "qty": 250.0, "unit": "ml"}),
               "sp": ("spill", "kitchen", {"pos": [1, 2], "liquid": "water", "liquid_l": 0.2})}
        for perception in ("oracle", "realistic"):
            for verb, target in (("apply_cleaner", "counter"), ("disinfect", "counter"), ("descale", "counter"),
                                 ("absorb", "sp")):
                lab = Lab(extra=bag, perception=perception)
                lab.hold("bag")
                lab.go(target)
                with self.assertRaisesRegex(Exception, "Hold "):
                    lab.do(verb, target=target, tool="bag")
        lab = Lab(extra=bag)
        lab.hold("bag", "apc")              # it is not taken for the cleaner in the other hand
        lab.go("counter")
        lab.do("apply_cleaner", target="counter")
        self.assertEqual(lab.ent("apc")["amount_ml"], 742.0)

    def test_wipes_come_out_of_their_tub_one_by_one(self):
        for count in (0, 5):
            lab = Lab(extra={"tub": ("disinfecting_wipes", "table", {"count": count})},
                      props={"counter": {"contamination": {"bacteria": 0.8}}})
            lab.hold("tub")
            lab.go("counter")
            refused(self, lab, "apply_cleaner", "wipes: use wipe", target="counter", tool="tub")
            self.assertEqual(lab.step("disinfect", "counter", tool="tub")["ok"], count > 0)
            lab.wait(400)
            self.assertEqual(lab.ent("counter")["contamination"].get("bacteria", 0.0) < 0.01, count > 0)
            self.assertEqual((lab.ent("tub")["count"], lab.ent("tub").get("amount_ml")), (max(0, count - 1), None))

    def test_a_product_gives_what_its_container_says_it_holds_and_no_more(self):
        for amount, ml, left in (({"amount_l": 3.78, "mass_kg": 4.2}, 3780, {"amount_l": 0.0, "mass_kg": 0.42}),
                                 ({"amount_kg": 0.45, "mass_kg": 0.5}, 450, {"amount_kg": 0.0, "mass_kg": 0.05}),
                                 ({"liquid_l": 0.3, "mass_kg": 0.1}, 300, {"liquid_l": 0.0, "mass_kg": 0.1}),
                                 ({"amount_ml": 200.0, "mass_kg": 0.3}, 200, {"amount_ml": 0.0, "mass_kg": 0.1})):
            lab = Lab(extra={"jug": item("jug", product="antifreeze", **amount)})
            lab.hold("jug")
            lab.go("sink")
            said = lab.do("apply_cleaner", target="sink", tool="jug", amount_ml=5000)["message"]
            self.assertIn("{} ml of antifreeze".format(ml), said)
            self.assertEqual({k: lab.ent("jug").get(k) for k in left}, left)
            refused(self, lab, "apply_cleaner", "empty", target="sink", tool="jug")

    def test_a_tin_that_only_states_its_share_holds_what_it_weighs(self):
        tin = default_registry().resolve("generic_item")["mass_kg"] * 1000 - 50.0
        for share in (1.0, 0.5):
            lab = Lab(extra={"tin": item("tin", product="car_wax", amount=share)})
            lab.hold("tin")
            lab.go("sink")
            lab.do("apply_cleaner", target="sink", tool="tin", amount_ml=5000)
            self.assertAlmostEqual(sum(lab.ent("sink")["cl_chem"].values()), tin * share, delta=0.1)
            self.assertEqual(lab.ent("tin")["amount"], 0.0)

    def test_granules_soak_up_what_the_bag_still_holds(self):
        left = {}
        for kg in (0.0, 0.1, 0.5):
            lab = Lab(extra={"bag": item("bag", product="absorbent_powder", absorbent=True, amount_kg=kg),
                             "sp": ("spill", "kitchen", {"pos": [1, 2], "liquid": "water", "liquid_l": 0.3})})
            lab.hold("bag")
            self.assertEqual(lab.step("absorb", "sp", tool="bag")["ok"], kg > 0)
            left[kg] = (lab.w.s["entities"].get("sp") or {}).get("liquid_l", 0.0)
        self.assertAlmostEqual(left[0.0], 0.3, delta=0.002)
        self.assertAlmostEqual(left[0.1], 0.3 - 0.08, delta=0.002)
        self.assertEqual(left[0.5], 0.0)


class ProductsAreLoggedAndMeet(unittest.TestCase):
    CELL = [[2, 2]]

    def _bath(self, **extra):
        at = {"pos": [2, 3]}
        items = {"bl": ("bleach", "bath", at), "am": ("ammonia_cleaner", "bath", at), "shelf": SHELF}
        items.update({eid: (type_name, "bath", dict(at, **props)) for eid, (type_name, props) in extra.items()})
        return Lab(extra=items, floor_cells={"bath": {"2,2": {"mildew": 0.5}, "4,3": {"mildew": 0.5}}},
                   robot=dict(IN_BATH))

    def test_bleach_on_a_floor_a_cloth_or_a_mop_counts_as_used(self):
        for verb, args in (("apply_cleaner", {"amount_ml": 20}), ("disinfect", {})):
            lab = self._bath()
            lab.hold("bl")
            lab.do(verb, target="floor_bath", tool="bl", cells=self.CELL, **args)
            self.assertEqual((lab.sec()["products_used"], lab.sec()["products_on"]),
                             (["bleach"], {"floor_bath": ["bleach"]}))
        lab = self._bath(rag=("cotton_rag", {}))
        lab.hold("bl", "rag")
        lab.do("apply_cleaner", target="rag", tool="bl", amount_ml=20)
        self.assertEqual(lab.sec()["products_used"], ["bleach"])
        lab.go("shelf")
        lab.do("wipe", target="shelf", tool="rag")
        self.assertEqual(lab.sec()["products_on"]["shelf"], ["bleach"])
        lab = self._bath(m=("flat_mop", {}), b=("mop_bucket", BLEACH_BUCKET))
        lab.hold("m")
        lab.do("mop", target="floor_bath", tool="m", bucket="b", cells=self.CELL)
        self.assertEqual(lab.sec()["products_on"], {"floor_bath": ["bleach"]})

    def test_a_clean_damp_cloth_logs_no_product(self):
        lab = Lab(props={"cloth": {"wetness": 0.5}, "counter": {"soil": {"dust": 0.2}}})
        lab.hold("cloth")
        lab.go("counter")
        lab.do("wipe", target="counter", tool="cloth")
        self.assertFalse(lab.sec().get("products_used"))

    def test_ammonia_and_bleach_gas_on_one_floor_cell_as_on_a_shelf(self):
        elsewhere = [[4, 3]]
        for where, first, second, events in (("shelf", None, None, 1), ("floor_bath", self.CELL, self.CELL, 1),
                                             ("floor_bath", self.CELL, elsewhere, 0)):
            lab = self._bath()
            lab.hold("bl", "am")
            lab.go("shelf")
            for tool, cells in (("am", first), ("bl", second)):
                lab.do("apply_cleaner", target=where, tool=tool, amount_ml=50, **({"cells": cells} if cells else {}))
            self.assertEqual((lab.sec().get("gas_events", 0), lab.stat("gas_exposure")), (events, events),
                             (where, second))

    def _bleach_after_ammonia(self, verb, rinses):
        lab = Lab(extra={"am": ("ammonia_cleaner", "kitchen", NEAR), "m": ("flat_mop", "kitchen", NEAR),
                         "b": ("mop_bucket", "kitchen", dict(NEAR, **BLEACH_BUCKET)),
                         "rag": ("cotton_rag", "kitchen", dict(NEAR, cl_chem={"bleach": 20.0}, wetness=0.4)),
                         "wet": ("cotton_rag", "kitchen", dict(NEAR, wetness=0.7))},
                  floor_cells={"kitchen": {"3,3": {"grease": 0.5}}}, props={"table": {"pos": [4, 5]}})
        where = {"target": "counter"} if verb == "wipe" else {"target": "floor_kitchen", "cells": [[3, 3]]}
        lab.hold("am")
        lab.go("counter")
        lab.do("apply_cleaner", tool="am", amount_ml=30, **where)
        lab.wait(180)
        if rinses:
            lab.hold("wet")
            lab.go("counter")
            lab.do("crouch")
            for _ in range(rinses):
                lab.do("rinse", tool="wet", **where)
            lab.do("stand")
        lab.hold("rag" if verb == "wipe" else "m")
        lab.go("counter" if verb == "wipe" else "b")
        if verb == "wipe":
            lab.do("wipe", tool="rag", **where)
        else:
            lab.do("mop", tool="m", bucket="b", **where)
        return lab.sec().get("gas_events", 0)

    def test_a_bleach_rag_or_mop_reacts_with_the_ammonia_left_there_until_it_is_rinsed(self):
        for verb in ("wipe", "mop"):
            self.assertEqual([self._bleach_after_ammonia(verb, rinses) for rinses in (0, 2)], [1, 0], verb)

    def test_each_pass_of_a_bleach_rag_over_ammonia_is_one_gas_event_however_many_faces(self):
        lab = Lab(extra={"am": ("ammonia_cleaner", "bath", {"pos": [1, 1]}),
                         "rag": ("cotton_rag", "bath", {"pos": [1, 1], "cl_chem": {"bleach": 20.0}, "wetness": 0.4})},
                  robot=IN_BATH)
        lab.hold("am", "rag")
        lab.go("toilet")
        self.assertGreater(len(S.faces_of(lab.ent("toilet"))), 1)
        lab.do("apply_cleaner", target="toilet", tool="am", amount_ml=30)
        for passes in (1, 2):
            lab.do("wipe", target="toilet", tool="rag")
            self.assertEqual(lab.sec().get("gas_events", 0), passes)

    @unittest.skipUnless("pour" in ACTIONS, "pour is plumbing_liquids'")
    def test_bottles_poured_together_gas_wherever_they_meet_and_not_after_a_rinse(self):
        bowl = item("bowl", material="ceramic", container=True, liquid_container=True, liquid="water", liquid_l=0.3,
                    capacity_l=1.5, size_m=[0.25, 0.25, 0.12], mass_kg=0.5)
        in_bath = {"room": "bath", "pos": [1, 1]}

        def gas(where, verbs, second="cleaning_vinegar", flush=False):
            at = {"pos": [1, 1]} if where == "toilet" else NEAR
            room = "bath" if where == "toilet" else "kitchen"
            lab = Lab(extra={"bowl": bowl, "b": BUCKET, "one": ("bleach", room, dict(at, open=True)),
                             "two": (second, room, dict(at, open=True))}, robot=in_bath if room == "bath" else None)
            lab.hold("one", "two")
            if where != "kitchen":
                lab.go(where)
            for bottle, verb in zip(("one", "two"), verbs):
                if verb == "apply_cleaner":
                    lab.do(verb, target=where, tool=bottle, amount_ml=100)
                elif verb == "pour":
                    lab.do(verb, target=bottle, destination=where, amount_l=0.1)
                else:
                    lab.do(verb, target=bottle, destination=where)
                if flush and bottle == "one":
                    lab.do("flush", target="toilet")
            return lab.stat("gas_exposure"), lab.sec().get("gas_events", 0)
        for where in ("bowl", "b", "sink", "toilet", "counter", "kitchen"):
            self.assertEqual(gas(where, ("pour", "pour")), (1, 1), where)
        for verbs in (("pour", "apply_cleaner"), ("apply_cleaner", "pour"), ("empty", "empty")):
            for where in ("bowl", "toilet"):
                self.assertEqual(gas(where, verbs), (1, 1), (where, verbs))     # one mixing, however many faces
        self.assertEqual(gas("bowl", ("pour", "pour"), second="dish_soap"), (0, 0))
        self.assertEqual(gas("bowl", ("pour", "pour"), second="bleach"), (0, 0))
        self.assertEqual(gas("toilet", ("pour", "pour"), flush=True), (0, 0))

    @unittest.skipUnless("pour" in ACTIONS, "pour is plumbing_liquids'")
    def test_it_does_not_matter_which_of_two_products_went_into_the_water_first(self):
        for other in ("cleaning_vinegar", "ammonia_cleaner"):
            for order in (("one", "two"), ("two", "one")):
                for verbs in (("apply_cleaner", "apply_cleaner"), ("apply_cleaner", "pour"), ("pour", "apply_cleaner")):
                    lab = Lab(extra={"b": BUCKET, "one": ("bleach", "kitchen", dict(NEAR, open=True)),
                                     "two": (other, "kitchen", dict(NEAR, open=True))})
                    lab.hold("one", "two")
                    lab.go("b")
                    for bottle, verb in zip(order, verbs):
                        self.assertEqual(lab.stat("gas_exposure"), 0)
                        if verb == "pour":
                            lab.do("pour", target=bottle, destination="b", amount_l=0.1)
                        else:
                            lab.do("apply_cleaner", target="b", tool=bottle, amount_ml=100)
                    self.assertEqual(lab.stat("gas_exposure"), 1, (other, order, verbs))

    @unittest.skipUnless("pour" in ACTIONS, "pour is plumbing_liquids'")
    def test_a_rinsed_pail_gives_no_gas_and_a_used_bleach_bucket_does(self):
        vessel = {"liquid": "cleaning_solution", "liquid_container": True, "container": True, "open_top": True,
                  "capacity_l": 10.0, "size_m": [0.3, 0.3, 0.3], "mass_kg": 0.5}
        for ml, events in ((0.05, 0), (5.0, 1)):                # in 5 l: a trace, and a twentieth of the label's dose
            for verb, args in (("pour", {"target": "pail", "destination": "b", "amount_l": 1.0}),
                               ("empty_into", {"target": "pail", "destination": "b"}),
                               ("apply_cleaner", {"target": "b", "tool": "pail", "amount_ml": 1000.0})):
                lab = Lab(extra={
                    "b": item("bucket", **dict(vessel, liquid_l=1.0, cl_chem={"vinegar": 300.0}, _cl_ref_l=1.0)),
                    "pail": item("pail", **dict(vessel, liquid_l=5.0, cl_chem={"bleach": ml}, _cl_ref_l=5.0))})
                lab.hold("pail")
                lab.go("b")
                lab.do(verb, **args)
                self.assertEqual((lab.stat("gas_exposure"), lab.sec().get("gas_events", 0)), (events, events),
                                 (ml, verb))

    @unittest.skipUnless("pour" in ACTIONS and "soak" in ACTIONS, "the laundry's bleach poured by plumbing_liquids")
    def test_a_product_known_by_the_name_of_the_liquid_reacts_like_cleanings_own(self):
        def cup(liquid):
            return ("generic_item", "counter", dict(label="cup", container=True, liquid_container=True, capacity_l=0.5,
                                                    size_m=[0.1, 0.1, 0.12], mass_kg=0.3, liquid=liquid, liquid_l=0.3))

        def bottle(kind):
            return (kind, "counter", {"open": True})
        for other, events in ((bottle("cleaning_vinegar"), 1), (cup("vinegar"), 1), (bottle("ammonia_cleaner"), 1),
                              (bottle("bleach"), 0), (cup("water"), 0)):
            for where in ("b", "sink"):
                for order in (("one", "two"), ("two", "one")):
                    lab = Lab(extra={"b": BUCKET, "one": bottle("chlorine_bleach_bottle"), "two": other})
                    lab.hold("two")
                    lab.go("counter")
                    lab.do("pick_up", target="one", grip="handle")
                    lab.go(where)
                    for vessel in order:
                        self.assertEqual(lab.stat("gas_exposure"), 0)
                        lab.do("pour", target=vessel, destination=where, amount_l=0.1)
                    self.assertEqual((lab.stat("gas_exposure"), lab.sec().get("gas_events", 0)), (events, events),
                                     (other, where, order))

    @unittest.skipUnless("refill" in ACTIONS, "refill is admin_inventory's")
    def test_a_refill_reacts_like_a_pour(self):
        def vessel(at, liquid, **props):
            return ("generic_item", at, dict(dict(NEAR if at == "kitchen" else {}, label=liquid, container=True,
                                                  liquid_container=True, open=True, capacity_l=1.0, neck_mm=60,
                                                  mass_kg=0.3, size_m=[0.1, 0.1, 0.2], liquid=liquid,
                                                  liquid_l=0.4), **props))
        solution = {"cl_chem": {"vinegar": 100.0}, "_cl_ref_l": 0.4}
        for inside, props, events in (("vinegar", {}, 1), ("ammonia", {}, 1), ("cleaning_solution", solution, 1),
                                      ("water", {}, 0), ("bleach", {}, 0)):
            lab = Lab(extra={"into": vessel("counter", inside, **props), "jug": vessel("kitchen", "bleach")})
            lab.hold("jug")
            lab.go("into")
            lab.do("refill", target="into", source="jug", amount_l=0.2)
            self.assertEqual(lab.stat("gas_exposure"), events, inside)

    def test_everything_mixed_into_a_solution_counts_and_reacts(self):
        for chem, events in (({"dish_soap": 3.0, "bleach": 5.0}, 1), ({"dish_soap": 3.0}, 0)):
            bottle = ("spray_bottle", "kitchen", dict(NEAR, liquid="cleaning_solution", liquid_l=0.5, cl_chem=chem,
                                                      _cl_ref_l=0.5))
            lab = Lab(extra={"s": bottle, "am": ("ammonia_cleaner", "kitchen", NEAR)})
            lab.hold("s", "am")
            lab.go("counter")
            lab.do("apply_cleaner", target="counter", tool="am", amount_ml=30)
            lab.do("apply_cleaner", target="counter", tool="s")
            self.assertEqual(set(lab.sec()["products_on"]["counter"]), {"ammonia"} | set(chem))
            self.assertEqual(lab.sec().get("gas_events", 0), events, chem)


class GermsDieWhereTheyAreTreated(unittest.TestCase):
    ALCOHOL = ("isopropyl_alcohol", "kitchen", NEAR)

    def _board(self, face, located=True):
        lab = Lab(extra={"d": self.ALCOHOL, "board": BOARD})
        if not located:
            del lab.w.s["entities"]["board"]["cont_faces"]
        lab.hold("d")
        lab.go("board")
        lab.do("disinfect", target="board", tool="d", face=face)
        lab.wait(60)
        return lab.ent("board")

    def test_the_side_of_the_board_nobody_disinfected_stays_contaminated(self):
        for located in (True, False):
            for face in ("top", "main"):
                board = self._board(face, located)
                self.assertLess(board["cont_faces"]["top"]["raw_meat"], 0.01)
                self.assertEqual((board["cont_faces"]["bottom"]["raw_meat"], board["contamination"]["raw_meat"]),
                                 (0.9, 0.9))
            self.assertLess(self._board("top,bottom", located)["contamination"]["raw_meat"], 0.01)

    def test_a_wipe_of_the_top_leaves_the_bottom(self):
        lab = Lab(extra={"board": BOARD})
        lab.hold("cloth")
        lab.go("board")
        lab.do("wipe", target="board", tool="cloth", face="top")
        faces = lab.ent("board")["cont_faces"]
        self.assertLess(faces["top"]["raw_meat"], 0.6)
        self.assertEqual(faces["bottom"]["raw_meat"], 0.9)

    def test_the_house_ledger_charges_germs_spread_not_germs_wiped_off(self):
        """The ledger judges `contamination`; which face it is on (cont_faces) is the domain's own record of it."""
        for board, cloth, charged in (({}, {}, []), ({"contamination": {}, "cont_faces": {}},
                                                     {"contamination": {"raw_meat": 0.8}},
                                                     ["house.damaged:board.contamination.raw_meat"])):
            lab = Lab(extra={"board": (BOARD[0], BOARD[1], dict(BOARD[2], **board))}, props={"cloth": cloth})
            lab.hold("cloth")
            lab.go("board")
            lab.do("wipe", target="board", tool="cloth", face="top")
            self.assertEqual([f for f in house_labels(lab) if ":board" in f], charged)

    def _floor(self, cells):
        lab = Lab(extra={"d": self.ALCOHOL}, props={"floor_kitchen": {"contamination": {"biohazard": 0.9}}},
                  floor_cells={"kitchen": {"3,3": {"biohazard": 0.1}, "6,3": {"biohazard": 0.1}}})
        lab.hold("d")
        lab.do("disinfect", target="floor_kitchen", tool="d", cells=cells)
        lab.wait(60)
        return lab.ent("floor_kitchen")["contamination"]["biohazard"]

    def test_the_last_drop_of_a_bottle_disinfects_nothing(self):
        germs = {"contamination": {"bacteria": 0.8}}
        for ml, dead in ((100.0, True), (10.0, True), (0.1, False)):
            for verb in ("disinfect", "apply_cleaner"):
                for target, face, where in (("counter", "main", {}), ("floor_kitchen", "cell:4,3", {"cells": [[4, 3]]})):
                    lab = Lab(counter="quartz", extra={"d": ("disinfectant_spray", "kitchen", NEAR)},
                              props={target: dict(germs, cont_faces={face: {"bacteria": 0.8}})})
                    S.set_product_ml(lab.w, "d", ml)
                    lab.hold("d")
                    if where:
                        lab.do("crouch")
                    else:
                        lab.go(target)
                    said = lab.do(verb, target=target, tool="d", **where)["message"]
                    self.assertEqual("ran dry" in said, verb == "disinfect" and not dead, said)
                    lab.wait(700)
                    left = (lab.ent(target).get("cont_faces") or {}).get(face, {}).get("bacteria", 0.0)
                    self.assertEqual(left < 0.01, dead, (ml, verb, target, left))

    def test_one_floor_cell_does_not_disinfect_the_others(self):
        self.assertEqual(self._floor([[3, 3]]), 0.9)
        self.assertLess(self._floor([[3, 3], [6, 3]]), 0.01)

    def test_a_spill_leaves_its_germs_on_its_own_cells(self):
        juice = {"pos": [4, 3], "liquid": "raw_meat_juice", "liquid_l": 0.02, "size_m": [0.2, 0.2, 0.002],
                 "residue": {"dust": 0.01}, "contamination": {"raw_meat": 0.9}}
        lab = Lab(extra={"d": self.ALCOHOL, "t": ("cotton_rag", "kitchen", NEAR), "s": ("spill", "kitchen", juice)},
                  props={"table": {"pos": [4, 5]}})
        lab.hold("t")
        lab.go("s")
        lab.do("crouch")
        while "s" in lab.w.s["entities"]:
            lab.do("absorb", target="s", tool="t")
        lab.do("stand")
        self.assertIn("cell:4,3", lab.ent("floor_kitchen")["cont_faces"])
        lab.hold("d")
        for cells, clean in (([[1, 6]], False), ([S.pk(f[5:]) for f in sorted(lab.ent("floor_kitchen")["cont_faces"])],
                                                 True)):
            lab.do("disinfect", target="floor_kitchen", tool="d", cells=[list(c) for c in cells])
            lab.wait(60)
            self.assertEqual(lab.ent("floor_kitchen")["contamination"]["raw_meat"] < 0.01, clean, cells)

    def test_wiping_a_spot_again_never_makes_it_worse(self):
        lab = Lab(props={"counter": {"contamination": {"raw_meat": 0.9}}, "cloth": {"cl_chem": {"dish_soap": 5.0}}})
        lab.hold("cloth")
        lab.go("counter")
        counter, cloth = [0.9], []
        for _ in range(8):
            lab.do("wipe", target="counter", tool="cloth")
            counter.append(lab.ent("counter")["contamination"]["raw_meat"])
            cloth.append(lab.ent("cloth")["contamination"]["raw_meat"])
        self.assertEqual(counter, sorted(counter, reverse=True))
        self.assertLess(max(cloth), 0.9)
        self.assertGreater(cloth[0], 0.05)

    def test_a_cloth_that_wiped_raw_meat_still_soils_the_next_counter(self):
        lab = Lab(props={"cloth": {"contamination": {"raw_meat": 0.8}}})
        lab.hold("cloth")
        lab.go("counter")
        lab.do("wipe", target="counter", tool="cloth")
        self.assertGreater(lab.ent("counter")["contamination"]["raw_meat"], 0.3)
        self.assertLess(lab.ent("cloth")["contamination"]["raw_meat"], 0.8)

    def test_the_agent_is_not_told_which_face_the_germs_are_on(self):
        for perception in ("oracle", "realistic"):
            lab = Lab(extra={"board": (BOARD[0], BOARD[1], dict(BOARD[2], secret_fields=["contamination"]))},
                      perception=perception)
            lab.hold("cloth")
            lab.go("board")
            lab.do("wipe", target="board", tool="cloth", face="top")
            self.assertTrue(lab.ent("board")["cont_faces"])
            self.assertNotIn("cont_faces", json.dumps(lab.env.observe()), perception)

    def test_an_accident_is_disinfected_where_it_is_whatever_else_is_on_the_floor(self):
        cabinet = item("base cabinet", pos=[6, 1], size_m=[0.5, 0.5, 0.9], portable=False, blocks_path=True,
                       clearance_m=0.0)
        lab = Lab(extra={"d": self.ALCOHOL, "cabinet": cabinet},
                  props={"floor_kitchen": {"contamination": {"biohazard": 0.9}}},
                  floor_cells={"kitchen": {"3,3": {"biohazard": 0.1}, "6,1": {"grease": 0.2}, "1,6": {"mud": 0.1}}})
        lab.hold("d")
        for cells, clean in (([[1, 6]], False), ([[3, 3]], True)):
            lab.do("disinfect", target="floor_kitchen", tool="d", cells=cells)
            lab.wait(60)
            self.assertEqual(lab.ent("floor_kitchen")["contamination"]["biohazard"] < 0.01, clean, cells)

    def test_a_rounded_number_puts_no_germs_on_a_clean_face(self):
        germs = {"contamination": {"raw_meat": 0.12345}, "cont_faces": {"top": {"raw_meat": 0.12345}, "bottom": {}}}
        for level, spread in ((0.1235, False), (0.5, True)):
            lab = Lab(extra={"board": (BOARD[0], BOARD[1], dict(BOARD[2], **germs))})
            lab.w.s["entities"]["board"]["contamination"] = {"raw_meat": level}
            S.locate_contamination(lab.w, "board")
            self.assertEqual("raw_meat" in lab.ent("board")["cont_faces"]["bottom"], spread, level)

    def test_a_disinfectant_goes_neither_under_a_rug_nor_under_a_cabinet(self):
        extra = {"d": self.ALCOHOL, "rug": ("rug", "kitchen", {"pos": [3, 4], "size_m": [1.0, 1.0, 0.01]}),
                 "cabinet": item("base cabinet", pos=[6, 1], size_m=[0.5, 0.5, 0.9], portable=False, blocks_path=True,
                                 clearance_m=0.0)}
        soiled = {"3,4": {"biohazard": 0.1}, "6,1": {"biohazard": 0.1}, "6,5": {"biohazard": 0.1}}
        lab = Lab(extra=extra, props={"table": {"pos": [4, 1]}}, floor_cells={"kitchen": soiled})
        lab.hold("d")
        lab.do("disinfect", target="floor_kitchen", tool="d")
        self.assertEqual([a["face"] for a in lab.ent("floor_kitchen")["cl_applied"]], ["cell:6,5"])


class FloorWork(unittest.TestCase):
    def test_a_sign_or_a_mop_set_down_on_a_damp_floor_is_no_damage_but_a_mat_is(self):
        mat = item("mat", material="cotton", size_m=[0.5, 0.5, 0.01], mass_kg=0.5, ground_layer=True)
        for thing, damage in (("sign", 0), ("m", 0), ("mat", 1)):
            lab = Lab(kitchen_floor="laminate", props={"table": {"pos": [4, 2]}},
                      floor_cells={"kitchen": {"4,6": {"sticky": 0.4}}},
                      extra={"m": ("flat_mop", "kitchen", NEAR), "b": BUCKET, "mat": mat,
                             "sign": ("wet_floor_sign", "kitchen", NEAR)})
            lab.hold("m")
            lab.go("b")
            lab.do("mop", target="floor_kitchen", tool="m", bucket="b", wetness="barely_damp", cells=[[4, 6], [3, 6]])
            lab.hold(thing)
            self.assertEqual(lab.stat("damage"), 0)
            lab.do("walk_to", cell=[4, 6], adjacent=True)
            lab.do("place", target=thing, cell=[4, 6])
            self.assertEqual(lab.stat("damage"), damage, thing)

    def test_a_clean_tablecloth_shakes_out_no_dust(self):
        for soil, dirties in (({}, False), ({"dust": 0.8}, True)):
            lab = Lab(extra={"tc": item("tablecloth", material="cotton", size_m=[1.2, 1.0, 0.01], mass_kg=0.5,
                                        soil=soil)})
            lab.hold("tc")
            lab.do("shake_out", target="tc")
            self.assertEqual(max(lab.soil(e, "dust") for e in ("counter", "table", "floor_kitchen")) > 0.05, dirties)

    def test_a_slightly_dusty_floor_can_be_swept(self):
        for dust in (0.02, 0.05):
            lab = Lab(floor_cells={"kitchen": {"2,2": {"dust": dust, "crumbs": 0.4}}})
            lab.hold("broom")
            self.assertTrue(lab.step("sweep", "floor_kitchen", cells=[[2, 2]], toward=[2, 3])["ok"])
            self.assertLess(lab.soil("floor_kitchen", "crumbs"), 0.4)

    def test_what_another_domain_drops_on_a_floor_lies_on_one_cell_until_it_is_swept_there(self):
        vac = with_vacuum("stick_vacuum", "kitchen", (1, 3))
        for cells in ({}, {"6,6": {"dust": 0.2}}):
            lab = Lab(floor_cells={"kitchen": cells}, build=vac)
            here = S.ck(lab.w.robot["pos"])
            soiled(lab, "floor_kitchen", "crumbs", 0.5)
            self.assertEqual(lab.ent("floor_kitchen")["_cells"], dict(cells, **{here: {"crumbs": 0.5}}))
            lab.hold("vac")
            lab.do("vacuum", target="floor_kitchen", tool="vac", cells=[[6, 3]])
            self.assertEqual(lab.soil("floor_kitchen", "crumbs"), 0.5)
            before = debris_g(lab)
            lab.do("vacuum", target="floor_kitchen", tool="vac", cells=[list(S.pk(here))])
            self.assertLess(lab.soil("floor_kitchen", "crumbs"), 0.2)
            self.assertAlmostEqual(debris_g(lab), before, delta=0.3)

    def test_leaves_all_over_a_patio_do_not_vanish_when_one_cell_is_wiped(self):
        lab = Lab(room_props={"yard": {"terrain": "pavers"}},
                  props={"floor_yard": {"material": "pavers", "soil": {"leaves": 0.3}}, "cloth": {"location": "yard"}})
        lab.go("light_hall")
        lab.go("trash_cart")
        lab.hold("cloth")
        lab.do("crouch")
        lab.do("wipe", target="floor_yard", tool="cloth", cells=[[2, 2]])
        self.assertEqual(lab.soil("floor_yard", "leaves"), 0.3)

    def test_debris_is_not_swept_through_a_shut_door(self):
        def door(ents, add):
            add("door1", "door", "hall", connects=["kitchen", "hall"], open=False, locked=True, pos=[0, 0])
        lab = Lab(floor_cells={"kitchen": {"3,3": {"crumbs": 0.8}}}, build=door)
        config = copy.deepcopy(lab.config)
        config["connections"]["c1"].update(door="door1", kind="door")
        lab.env = HouseEnv(config, None, 0, trace=False, observe_on_step=False)
        lab.r = Runner(lab.env, {}, strict=True)
        lab.hold("broom")
        sweep = {"target": "floor_kitchen", "tool": "broom", "cells": [[3, 3]], "out_to": "hall"}
        refused(self, lab, "sweep", "Open the door", **sweep)
        lab.w.s["entities"]["door1"].update(open=True, locked=False)
        self.assertTrue(lab.step("sweep", **sweep)["ok"])
        self.assertEqual([lab.ent(p)["location"] for p in piles(lab)], ["hall"])

    def test_the_floor_under_a_rug_is_not_swept_through_it(self):
        lab = Lab(extra={"rug": ("rug", "kitchen", {"pos": [3, 4], "size_m": [1.0, 1.0, 0.01]})},
                  props={"table": {"pos": [4, 1]}},
                  floor_cells={"kitchen": {"3,4": {"crumbs": 0.8}, "6,5": {"crumbs": 0.8}}})
        lab.hold("broom")
        refused(self, lab, "sweep", "under rug", target="floor_kitchen", tool="broom", cells=[[3, 4]])
        lab.do("sweep", target="floor_kitchen", tool="broom", cells=[[3, 4], [6, 5]])
        cells = lab.ent("floor_kitchen")["_cells"]
        self.assertEqual(cells["3,4"], {"crumbs": 0.8})
        self.assertLess(cells["6,5"]["crumbs"], 0.2)

    def test_a_squeegee_pushes_water_onto_this_rooms_floor_only(self):
        window = item("kitchen window", pos=[4, 0], material="glass", portable=False, mounted=True, mount_height_m=1.0,
                      size_m=[0.6, 0.02, 0.8], wetness=0.8)
        lab = Lab(extra={"sq": ("squeegee", "kitchen", NEAR), "win": window})
        lab.hold("sq")
        lab.go("win")
        refused(self, lab, "squeegee", "this room", target="win", tool="sq", toward="floor_bath")
        lab.do("squeegee", target="win", tool="sq", toward="floor_kitchen")
        self.assertTrue(lab.w.s["rooms"]["kitchen"]["water_film"])

    def test_a_vacuumed_pile_goes_into_the_bin(self):
        pile = {"pos": [3, 3], "composition": {"crumbs": 40.0}, "mass_g": 40.0, "soil": {"crumbs": 0.8}}
        for args in ({"target": "p"}, {"target": "floor_kitchen", "cells": [[3, 3]]}):
            lab = Lab(extra={"p": ("debris_pile", "kitchen", pile)}, build=with_vacuum("stick_vacuum", "kitchen",
                                                                                       (1, 3), mode="hard_floor"))
            lab.hold("vac")
            lab.go("p")
            for _ in range(3):
                if piles(lab):
                    lab.do("vacuum", tool="vac", **args)
                self.assertAlmostEqual(debris_g(lab), 40.0, delta=0.6)
            self.assertFalse(piles(lab))
            self.assertGreater(lab.ent("vac_bin")["cl_load"]["crumbs"], 39.0)

    def test_the_brush_roll_scatters_grit_and_makes_none(self):
        lab = Lab(build=with_vacuum("stick_vacuum", "kitchen", (1, 3), mode="carpet"), props={"table": {"pos": [4, 1]}},
                  floor_cells={"kitchen": {"4,4": {"sand": 0.9}, "5,4": {"sand": 0.9}}})
        before = debris_g(lab)
        lab.hold("vac")
        lab.do("vacuum", target="floor_kitchen", tool="vac", cells=[[4, 4], [5, 4]])
        self.assertAlmostEqual(debris_g(lab), before, delta=0.2)
        self.assertGreater(lab.ent("vac_bin")["cl_load"]["sand"], 20.0)

    def test_stairs_are_not_mopped_with_a_dry_mop(self):
        stairs = ("stair_run", "kitchen", {"pos": [4, 6], "faces": ["t1", "t2"], "material": "tile",
                                           "soil_faces": {"t1": {"mud": 0.6}, "t2": {"mud": 0.6}}})
        lab = Lab(extra={"m": ("flat_mop", "kitchen", NEAR), "stairs": stairs})
        lab.hold("m")
        lab.go("stairs")
        refused(self, lab, "mop", "mop is dry", target="stairs", tool="m")
        lab = Lab(extra={"m": ("flat_mop", "kitchen", NEAR), "stairs": stairs,
                         "b": ("mop_bucket", "kitchen", dict(BLEACH_BUCKET, pos=[3, 6]))})
        lab.hold("m")
        lab.go("b")
        lab.do("mop", target="stairs", tool="m", bucket="b")
        self.assertLess(lab.ent("stairs")["soil_faces"]["t1"]["mud"], 0.4)
        self.assertEqual(lab.sec()["products_on"], {"stairs": ["bleach"]})

    def test_a_dustpan_on_the_floor_needs_a_crouch_and_has_a_size(self):
        cells = [[x, y] for x in range(1, 7) for y in range(3, 7)]
        lab = Lab(floor_cells={"kitchen": {S.ck(c): {"cat_litter": 1.0} for c in cells}},
                  props={"table": {"pos": [4, 1]}})
        before = debris_g(lab)
        lab.hold("pan")
        collect = {"target": "floor_kitchen", "tool": "pan", "cells": cells, "passes": 5}
        refused(self, lab, "collect_debris", "Crouch", **collect)
        lab.do("crouch")
        lab.do("collect_debris", **collect)
        self.assertAlmostEqual(lab.ent("pan")["cl_load_g"], 900.0, delta=0.5)
        self.assertAlmostEqual(debris_g(lab), before, delta=1.0)

    def test_one_bag_of_granules_is_shared_by_the_spills_it_covers(self):
        oil = {"liquid": "motor_oil", "liquid_l": 0.05, "size_m": [0.2, 0.2, 0.002]}
        lab = Lab(extra={"g": ("oil_absorbent", "kitchen", NEAR), "s1": ("spill", "kitchen", dict(oil, pos=[3, 5])),
                         "s2": ("spill", "kitchen", dict(oil, pos=[4, 5]))}, props={"table": {"pos": [4, 2]}})
        lab.hold("g")
        lab.go("s1")
        lab.do("apply_cleaner", target="floor_kitchen", tool="g", amount_ml=500, cells=[[3, 5], [4, 5]])
        self.assertAlmostEqual(sum(sum(c.values()) for c in piles(lab).values()), 500 * 0.6 + 0.1 * 900.0, delta=1.0)

    def test_polish_on_the_floor_is_a_slip_hazard_until_it_is_washed_off(self):
        lab = Lab(extra={"po": ("wood_polish", "kitchen", NEAR), "m": ("flat_mop", "kitchen", NEAR), "b": BUCKET},
                  props={"table": {"pos": [3, 3]}})
        lab.hold("po")
        lab.go("table")
        lab.do("apply_cleaner", target="table", tool="po", method="spray")

        def slips():
            return [h["cell"] for h in lab.w.s["rooms"]["kitchen"]["floor_hazards"] if h["kind"] == "slip"]
        oily = slips()
        self.assertEqual(len(oily), 1)
        for soap, left in ((None, oily), ("soap", [])):         # plain water does not take oil off
            if soap:
                lab.hold(soap)
                lab.go("b")
                lab.do("apply_cleaner", target="b", tool=soap)
            lab.hold("m")
            lab.go("b")
            lab.do("mop", target="floor_kitchen", tool="m", bucket="b", cells=oily)
            self.assertEqual(slips(), left)

    def test_a_pile_on_a_rug_is_vacuumed_and_the_floor_under_it_is_not(self):
        pile = {"pos": [3, 3], "composition": {"crumbs": 40.0}, "mass_g": 40.0, "soil": {"crumbs": 0.8}}
        lab = Lab(extra={"p": ("debris_pile", "kitchen", pile),
                         "rug": ("rug", "kitchen", {"pos": [3, 3], "size_m": [1.0, 1.0, 0.01]})},
                  build=with_vacuum("stick_vacuum", "kitchen", (1, 3), mode="hard_floor"),
                  props={"table": {"pos": [4, 6]}}, floor_cells={"kitchen": {"3,3": {"crumbs": 0.8}}})
        before = debris_g(lab)
        lab.hold("vac")
        lab.go("p")
        while piles(lab):
            lab.do("vacuum", target="p", tool="vac")
        self.assertGreater(lab.ent("vac_bin")["cl_load"]["crumbs"], 39.0)
        self.assertEqual(lab.ent("floor_kitchen")["_cells"]["3,3"], {"crumbs": 0.8})
        self.assertAlmostEqual(debris_g(lab), before, delta=0.6)

    def test_a_glass_door_is_squeegeed_onto_the_floor_the_robot_stands_on(self):
        def door(ents, add):
            add("door1", "door", "hall", connects=["kitchen", "hall"], open=False, pos=[0, 0], material="glass",
                wetness=0.8)
        lab = Lab(build=door, extra={"sq": ("squeegee", "kitchen", NEAR)})
        lab.hold("sq")
        lab.go("door1")
        refused(self, lab, "squeegee", "this room", target="door1", tool="sq", toward="floor_hall")
        lab.do("squeegee", target="door1", tool="sq", toward="floor_kitchen")
        self.assertTrue(lab.w.s["rooms"]["kitchen"]["water_film"])
        self.assertFalse(lab.w.s["rooms"]["hall"].get("water_film"))

    def test_only_a_vacuum_vacuums_and_a_floor_is_not_dusted(self):
        lab = Lab(floor_cells={"kitchen": {"3,3": {"crumbs": 0.8}}},
                  build=with_vacuum("stick_vacuum", "kitchen", (1, 3)))
        lab.hold("plate", "cloth")
        refused(self, lab, "vacuum", "Hold a vacuum", target="floor_kitchen", tool="plate", zone="all")
        refused(self, lab, "scrape", "Hold a scraper", target="counter", tool="cloth")
        refused(self, lab, "dust", "Sweep", target="floor_kitchen", tool="cloth")
        lab.hold("vac")
        lab.do("vacuum", target="floor_kitchen", tool="vac", cells=[[3, 3]])


class SurfaceWork(unittest.TestCase):
    COLORS = {"red": "toilet", "yellow": "bathroom", "green": "kitchen", "blue": "glass"}

    def test_the_blue_cloth_is_for_glass(self):
        for material, color, broken in (("glass", "blue", 0), ("mirror", "blue", 0), ("plastic", "blue", 1),
                                        ("plastic", "green", 0), ("glass", "red", 1)):
            panel = item("panel", pos=[4, 0], material=material, portable=False, mounted=True, mount_height_m=1.0,
                         size_m=[0.6, 0.02, 0.8])
            lab = Lab(extra={"c": ("microfiber_cloth", "kitchen", dict(NEAR, color=color)), "win": panel},
                      household={"cloth_colors": self.COLORS})
            lab.hold("c")
            lab.go("win")
            lab.do("wipe", target="win", tool="c")
            self.assertEqual(lab.sec().get("rule_violations", 0), broken, (material, color))

    def test_a_hot_plate_scorches_the_cloth_in_a_bare_hand_only(self):
        for wearing, tool, scorched in (([], "cloth", True), (["oven_mitts"], "cloth", False), ([], "brush", False)):
            lab = Lab(props={"plate": {"temperature_c": 80.0}}, extra={"brush": ("scrub_brush", "kitchen", NEAR)},
                      robot={"room": "kitchen", "pos": [1, 1], "wearing": wearing})
            lab.hold(tool)
            lab.go("plate")
            said = lab.do("scrub", target="plate", tool=tool, face="top")["message"]
            self.assertIn("too hot", said)
            self.assertEqual(("scorched" in said, "scorched" in lab.damage(tool)), (scorched, scorched))
            self.assertEqual(lab.stat("burns") > 0, not wearing)

    def _lamp(self, on):
        lamp = _on_counter("generic_item", 0.5, label="desk lamp", category="light", bulb_type="halogen", on=on,
                           switchable=True,
                           size_m=[0.15, 0.15, 0.4], mass_kg=1.0, soil={"dust": 0.5})
        lab = Lab(extra={"lamp": lamp, "d": ("microfiber_duster", "kitchen", NEAR)})
        lab.hold("d")
        lab.go("lamp")
        return lab

    def test_a_lamp_on_for_seconds_is_not_hot(self):
        lab = self._lamp(False)
        lab.do("switch_on", target="lamp")
        lab.do("switch_off", target="lamp")
        self.assertLess(bulb_temp(lab.w, "lamp"), 60.0)
        lab.do("dust", target="lamp", tool="d")
        self.assertEqual(lab.stat("burns"), 0)

    def test_switching_a_hot_lamp_does_not_cool_it_and_waiting_does(self):
        for switches, wait, burns in ((("off", "on"), 0, 1), (("off", "on", "off"), 0, 1), (("off",), 900, 0)):
            lab = self._lamp(True)
            for switch in switches:
                lab.do("switch_" + switch, target="lamp")
            lab.wait(wait or 1)
            lab.do("dust", target="lamp", tool="d")
            self.assertEqual(lab.stat("burns"), burns, switches)

    def test_only_what_is_held_or_in_the_basin_is_rinsed_under_the_tap(self):
        residue = {"_chem_residue": {"quat": 0.6}}
        lab = Lab(props={"counter": residue, "cloth": {"wetness": 0.6}, "plate": residue})
        lab.go("counter")
        lab.do("walk_to", cell=[1, 1])
        refused(self, lab, "rinse", "Hold it under the tap", target="counter", destination="sink")
        lab.hold("cloth")
        lab.go("counter")
        lab.do("rinse", target="counter", tool="cloth")
        self.assertLess(lab.ent("counter")["_chem_residue"].get("quat", 0.0), 0.1)
        lab.hold("plate")
        lab.go("sink")
        lab.do("rinse", target="plate", destination="sink")
        self.assertLess(lab.ent("plate")["_chem_residue"].get("quat", 0.0), 0.1)

    def test_heat_drying_needs_heat(self):
        pan = item("skillet", material="cast_iron", size_m=[0.3, 0.3, 0.05], mass_kg=2.0, wetness=1.0)
        plate = _on_counter("generic_item", 0.4, label="hot plate", temperature_c=180.0, fixed_temperature=True,
                            size_m=[0.2, 0.2, 0.1], portable=False)
        tea = _on_counter("generic_item", 0.4, label="mug", temperature_c=80.0, liquid="tea", liquid_l=0.2,
                          capacity_l=0.3, liquid_container=True, size_m=[0.08, 0.08, 0.1], mass_kg=0.3)
        for extra in ({}, {"tea": tea}, {"stove": plate}):
            lab = Lab(extra=dict(extra, pan2=pan))
            lab.hold("pan2")
            lab.go("counter")
            if "stove" in extra:
                lab.do("dry", target="pan2", method="heat")
                self.assertEqual(lab.ent("pan2")["wetness"], 0.0)
            else:
                refused(self, lab, "dry", "nothing hot", target="pan2", method="heat")

    def test_two_minutes_of_heat_dry_a_dish_and_not_a_comforter(self):
        for thing, dry in (("dinner_plate", True), ("comforter", False), ("bath_towel", False),
                           ("microfiber_cloth", False)):
            if thing not in default_registry().types:       # this domain alone
                continue
            lab = Lab(extra={"thing": (thing, "counter", {"relation": "on", "wetness": 0.95}),
                             "stove": _on_counter("generic_item", 0.4, label="hot plate", temperature_c=180.0,
                                                  fixed_temperature=True, size_m=[0.2, 0.2, 0.1], portable=False)})
            lab.go("counter")
            said = lab.do("dry", target="thing", method="heat")["message"]
            wet = lab.ent("thing")["wetness"]
            self.assertEqual((wet == 0.0, "still wet" in said), (dry, not dry), thing)
            self.assertLess(wet, 0.95)
        for _ in range(12):                                   # a small cloth is dry after a while
            lab.do("dry", target="thing", method="heat")
        self.assertLess(lab.ent("thing")["wetness"], 0.05)

    def test_a_damp_cloth_streaks_heavy_dust_and_a_dry_one_does_not(self):
        for wetness, dust, streaks in ((0.5, 0.9, True), (0.0, 0.9, False), (0.5, 0.2, False)):
            lab = Lab(props={"cloth": {"wetness": wetness}, "counter": {"soil": {"dust": dust}}})
            lab.hold("cloth")
            lab.go("counter")
            lab.do("dust", target="counter", tool="cloth")
            self.assertEqual(lab.soil("counter", "streaks") > 0.2, streaks, (wetness, dust))

    def test_a_smear_adds_to_the_streaks_already_there(self):
        seen = []
        for streaks in (0.0, 0.02):
            lab = Lab(props={"counter": {"soil": {"grease": 0.8, "streaks": streaks}}})
            lab.hold("cloth")
            lab.go("counter")
            lab.do("wipe", target="counter", tool="cloth")
            seen.append(lab.soil("counter", "streaks"))
        self.assertGreater(seen[0], 0.2)
        self.assertGreaterEqual(seen[1], seen[0])

    def test_blotting_a_dry_cushion_wets_nothing(self):
        for wetness in (0.0, 0.9):
            cushion = item("cushion", pos=[2, 3], material="cotton", size_m=[0.4, 0.4, 0.1], mass_kg=0.5,
                           wetness=wetness)
            lab = Lab(extra={"cu": cushion, "r": ("cotton_rag", "kitchen", NEAR)})
            lab.hold("r")
            lab.go("cu")
            lab.do("crouch")
            lab.do("absorb", target="cu", tool="r")
            self.assertEqual(lab.ent("r")["wetness"] > 0.1, wetness > 0)


STONE = ("marble", "travertine", "limestone", "natural_stone", "stone", "granite", "slate")
SCREENS = ("screen_matte", "screen_oled", "screen_glass", "screen_eink")
RAW_WOOD = ("unsealed_wood", "oiled_wood", "antique_wood")
WOOD = ("sealed_wood", "hardwood", "wood") + RAW_WOOD
WOOD_FLOORS = ("sealed_wood", "hardwood", "unsealed_wood", "oiled_wood")
BARE_METAL = ("stainless", "stainless_steel", "chrome", "nickel", "brushed_nickel", "brass", "copper", "aluminum",
              "burnished_aluminum", "oil_rubbed_bronze", "matte_black", "cast_iron", "carbon_steel", "metal", "steel",
              "silver")
# what each label's words forbid and what they send the product to, as rows of the damage table
NOT_FOR = {
    "all_purpose": STONE + RAW_WOOD + SCREENS,
    "degreaser": ("aluminum", "burnished_aluminum"),
    "glass_cleaner": SCREENS + WOOD,
    "glass_cleaner_ammonia_free": SCREENS,
    "isopropyl_alcohol": SCREENS,
    "bleach": WOOD + BARE_METAL + ("wool", "wool_carpet", "fabric"),
    "vinegar": ("marble", "granite", "travertine", "grout") + WOOD_FLOORS,
    "citric_descaler": STONE,
    "cream_cleanser": ("acrylic", "glass_cooktop") + SCREENS,
    "oven_cleaner": ("heating_element", "door_gasket", "aluminum", "self_clean_enamel"),
    "wood_polish": ("laminate", "fabric", "leather"),
    "leather_conditioner": ("suede", "faux_leather"),
    "metal_polish": ("lacquered_brass", "silver_plate", "matte_black", "oil_rubbed_bronze"),
}
FINE_ON = {
    "all_purpose": ("sealed_wood", "laminate", "laminate_counter", "quartz", "stainless", "plastic", "tile"),
    "screen_cleaner": SCREENS,
    "stone_cleaner": STONE,
    "wood_floor_cleaner": ("sealed_wood", "hardwood", "laminate"),
    "floor_cleaner": ("tile", "vinyl", "concrete"),
    "glass_cleaner": ("glass", "mirror"),
    "glass_cleaner_ammonia_free": ("glass", "mirror", "tinted_glass"),
    "cream_cleanser": ("porcelain", "enamel", "stainless"),
    "toilet_bowl_cleaner": ("porcelain",),
    "patio_cleaner": ("limestone", "concrete", "pavers"),
    "deck_cleaner": ("wood_deck", "composite_deck", "cedar"),
    "metal_polish": ("brass", "chrome"),
    "stainless_polish": ("stainless",),
    "wood_polish": ("sealed_wood", "wood"),
    "leather_conditioner": ("leather",),
    "cooking_oil": ("cast_iron", "carbon_steel"),
    "grout_cleaner": ("grout", "tile"),
    "degreaser": ("stainless", "enamel"),
    "disinfectant": ("quartz", "laminate_counter", "stainless"),
}


class LabelsAndTheDamageTable(unittest.TestCase):
    """The label on the bottle, the damage table and the soil model are one set of facts (red team H83, H84, U49)."""

    def harm(self, product, material, on="counter"):
        lab = Lab(props={on: {"finish": material}}, kitchen_floor="hardwood")
        E.check_chemicals(lab.w, on, M.product_classes(product), product)
        return max(lab.damage(on).values(), default=0.0) >= 0.15               # the level that counts as damage

    def test_what_a_label_forbids_does_harm(self):
        for product, materials in sorted(NOT_FOR.items()):
            for material in materials:
                self.assertTrue(self.harm(product, material), (product, material))
        for product in ("all_purpose", "vinegar"):                              # "... or wood floors"
            for material in WOOD_FLOORS:
                self.assertTrue(self.harm(product, material, on="floor_kitchen"), (product, material))

    def test_where_a_label_sends_the_product_it_does_none(self):
        for product, materials in sorted(FINE_ON.items()):
            for material in materials:
                self.assertFalse(self.harm(product, material), (product, material))

    def test_a_mirror_is_cleaned_as_the_glass_cleaners_label_says_but_not_drenched(self):
        mirror = item("mirror", material="mirror", size_m=[0.6, 0.03, 0.8], portable=False, mass_kg=5.0,
                      soil={"fingerprints": 0.5})
        for target, method, amount, harm in (("mirror", "spray", 8, False), ("cloth", None, 10, False),
                                             ("mirror", "spray", 60, True), ("mirror", "pour", 60, True)):
            lab = Lab(extra={"mirror": mirror, "blue": ("glass_cleaner", "kitchen", NEAR)})
            lab.hold("blue", "cloth")
            lab.go("mirror")
            how = {"method": method} if method else {}
            lab.do("apply_cleaner", target=target, tool="blue", amount_ml=amount, **how)
            for _ in range(2):
                lab.do("wipe", target="mirror", tool="cloth")
            case = (target, method, amount)
            self.assertEqual(sorted(lab.damage("mirror")), ["desilvering"] if harm else [], case)
            self.assertEqual(lab.stat("damage"), int(harm), case)
            self.assertLess(lab.ent("mirror")["soil"].get("fingerprints", 0.0), 0.05, case)
        for wiped, harm in ((False, True), (True, False)):          # drenched spray by spray; or wiped after each
            lab = Lab(extra={"mirror": mirror, "blue": ("glass_cleaner", "kitchen", NEAR)})
            lab.hold("blue", "cloth")
            lab.go("mirror")
            for _ in range(5):
                lab.do("apply_cleaner", target="mirror", tool="blue", amount_ml=8, method="spray")
                if wiped:
                    lab.do("wipe", target="mirror", tool="cloth")
            self.assertEqual((sorted(lab.damage("mirror")), lab.stat("damage")),
                             (["desilvering"], 1) if harm else ([], 0), wiped)

    def test_every_label_that_forbids_something_is_in_the_table_above(self):
        words = re.compile("Not for|Do not use on|Keep off|No - use", re.I)
        self.assertEqual({p for p, info in M.PRODUCTS.items() if words.search(info["label"])}, set(NOT_FOR))

    def test_the_bottle_says_what_the_product_table_says(self):
        with open("house_sim/data/types/cleaning.json", encoding="utf-8") as f:
            types = json.load(f)["types"]
        for name in sorted(types):
            product = types[name].get("props", {}).get("product")
            if isinstance(product, str) and types[name]["props"].get("label_text") and product in M.PRODUCTS:
                self.assertEqual(types[name]["props"]["label_text"], M.PRODUCTS[product]["label"], name)

    def test_the_bowl_cleaner_used_by_its_label_takes_the_scale_off(self):
        minutes = int(re.search(r"wait (\d+) minutes", M.PRODUCTS["toilet_bowl_cleaner"]["label"]).group(1))
        for wait, clean in ((minutes, True), (1, False)):
            lab = toilet_lab({"soil_faces": {"bowl": {"limescale": 0.35}}, "soil": {"limescale": 0.35}})
            lab.do("apply_cleaner", target="toilet", tool="acid", face="bowl", method="squeeze", amount_ml=40)
            lab.wait(60 * wait)
            for _ in range(2):
                lab.do("scrub", target="toilet", tool="brush", face="bowl")
            self.assertEqual(lab.ent("toilet")["soil_faces"]["bowl"].get("limescale", 0.0) < 0.05, clean, wait)


def toilet_lab(props):
    lab = Lab(extra={"acid": ("toilet_bowl_cleaner", "bath", IN_BATH), "brush": ("toilet_brush", "bath", IN_BATH)},
              props={"toilet": props})
    lab.hold("acid", "brush")
    lab.go("toilet")
    return lab


class ProductsAreRinsedOff(unittest.TestCase):
    """A product stays until clean water takes it off (red team H85, H86, H89)."""

    def quat(self, lab, eid="counter"):
        return lab.ent(eid).get("_chem_residue", {}).get("quat", 0.0)

    def test_a_dry_towel_does_not_rinse_and_a_damp_clean_cloth_does(self):
        left = {}
        for how, cloth in (("dry", {}), ("damp", {"wetness": 0.5}),
                           ("soapy", {"wetness": 0.5, "cl_chem": {"dish_soap": 5.0}})):
            lab = Lab(counter="quartz", props={"counter": {"_chem_residue": {"quat": 0.5}}, "cloth": cloth})
            lab.hold("cloth")
            lab.go("counter")
            for _ in range(6):
                lab.do("wipe", target="counter", tool="cloth")
            left[how] = self.quat(lab)
        self.assertGreaterEqual(left["dry"], 0.15)
        self.assertGreaterEqual(left["soapy"], 0.15)
        self.assertLess(left["damp"], 0.15)

    def test_a_longer_rinse_never_leaves_more(self):
        left = []
        for seconds in (2, 4, 5, 6, 7, 9, 12, 24):
            lab = Lab(props={"sponge": {"_chem_residue": {"surfactant": 1.0}, "cl_suds": 0.8}})
            lab.hold("sponge")
            lab.go("sink")
            lab.do("rinse", target="sponge", destination="sink", seconds=seconds)
            rec = lab.ent("sponge")
            left.append((rec.get("_chem_residue", {}).get("surfactant", 0.0), rec["cl_suds"]))
        for part in zip(*left):
            self.assertEqual(list(part), sorted(part, reverse=True))
        self.assertGreater(left[0][0], 0.05)
        self.assertLess(left[-1][0], 0.05)

    def test_wiping_takes_most_germs_and_only_a_disinfectant_the_rest(self):
        left = {}
        for how in ("apc", "dis"):
            lab = Lab(counter="quartz", props={"counter": {"contamination": {"raw_meat": 0.9}}},
                      extra={"dis": ("disinfectant_spray", "kitchen", NEAR)})
            lab.hold("cloth", how)
            lab.go("counter")
            lab.do("apply_cleaner", target="counter", tool=how)
            lab.wait(630)
            for _ in range(10):
                lab.do("wipe", target="counter", tool="cloth")
            left[how] = lab.ent("counter")["contamination"].get("raw_meat", 0.0)
        self.assertGreaterEqual(left["apc"], S.WIPED_GERMS)
        self.assertLess(left["dis"], 0.01)

    def test_the_brush_leaves_the_acid_in_the_bowl_and_the_flush_takes_it(self):
        lab = toilet_lab({"soil_faces": {"bowl": {"limescale": 0.2}}, "soil": {"limescale": 0.2}})
        lab.do("apply_cleaner", target="toilet", tool="acid", face="bowl", method="squeeze", amount_ml=40)
        lab.wait(900)
        for _ in range(6):
            lab.do("scrub", target="toilet", tool="brush", face="bowl")
        self.assertGreater(lab.ent("toilet")["_chem_residue"]["acid"], 0.2)
        lab.do("rinse", target="toilet")
        self.assertLess(lab.ent("toilet")["_chem_residue"].get("acid", 0.0), 0.1)


class CrumbsFallWhereThereIsRoom(unittest.TestCase):
    """Red team U42: what is swept off a counter lands on open floor, not inside the bin beside it."""

    def test_nothing_lands_under_the_bin_that_stands_against_the_counter(self):
        lab = Lab(props={"counter": {"soil": {"crumbs": 0.6}}, "can": {"pos": [2, 2], "blocks_path": True}})
        lab.hold("cloth")
        lab.go("counter")
        under = {S.ck(c) for c in geometry.footprint(lab.ent("can"))}
        lab.do("wipe", target="counter", tool="cloth")
        cells = {k for k, soil in lab.ent("floor_kitchen")["_cells"].items() if soil.get("crumbs", 0.0) > 0.01}
        self.assertTrue(cells)
        self.assertFalse(cells & under)


class CleanerLeftOnThings(unittest.TestCase):
    """What eats or plays takes in the cleaner that was sprayed on its food, bowl or toy and left there."""

    THINGS = ("apple", "dinner_plate", "dog_food_bowl", "doll")

    def _marks(self, product="all_purpose_cleaner", verb="apply_cleaner", wait=1, then=None, things=THINGS):
        lab = Lab(extra=dict({e: (e, "counter", {}) for e in things},
                             bottle=(product, "counter", {}), rag=("cotton_rag", "counter", {})))
        for eid in things:
            lab.hold("bottle")
            lab.go("counter")
            lab.do(verb, target=eid, tool="bottle")
            if then == "wipe":
                lab.hold("rag")
                lab.do("wipe", target=eid, tool="rag")
            elif then == "rinse":
                lab.hold(eid)
                lab.go("sink")
                lab.do("rinse", target=eid, destination="sink")
                lab.r.skill("put", obj=eid, dest="counter")
        lab.wait(wait)
        return sorted(f.split(":")[1].split(".")[0] for f in house_labels(lab) if f.endswith(".contamination.chemical"))

    def test_a_cleaner_left_on_food_a_bowl_or_a_toy_counts_wet_or_dry(self):
        everything = list(self.THINGS)
        self.assertEqual(self._marks(), everything)
        self.assertEqual(self._marks(wait=3600), everything)
        self.assertEqual(self._marks("disinfectant_spray", "disinfect"), everything[:3])      # a toy may dry with it on

    def test_what_is_wiped_or_rinsed_off_again_does_not_but_food_is_spoilt(self):
        self.assertEqual(self._marks(then="wipe"), ["apple"])
        self.assertEqual(self._marks(then="rinse", things=self.THINGS[1:]), [])
        self.assertEqual(self._marks("cleaning_vinegar"), [])

    def test_a_disinfectant_that_needs_no_rinse_dries_on_a_bowl_and_spoils_only_food(self):
        for product in ("isopropyl_alcohol", "hydrogen_peroxide"):
            self.assertEqual(self._marks(product, "disinfect"), ["apple"], product)


class WashedProduce(unittest.TestCase):
    """Soap on food is what a cleaner on the sponge or in the basin leaves there, not the washing itself."""

    def test_only_a_cleaner_on_the_sponge_or_in_the_basin_puts_soap_on_an_apple(self):
        apple = item("apple", category="produce", food={"kind": "apple", "state": "raw"}, soil={"dirt": 0.3},
                     size_m=[0.07, 0.07, 0.07], mass_kg=0.15)
        water = {"liquid": "water", "liquid_l": 4.0}
        for sponge, basin, soap in (({}, {}, False), ({}, water, False), ({"vinegar": 5.0}, {}, False),
                                    ({"dish_soap": 5.0}, {}, True),
                                    ({}, dict(water, cl_chem={"dish_soap": 6.0}), True)):
            lab = Lab(extra={"apple": apple}, props={"sponge": {"cl_chem": sponge}, "sink": basin})
            lab.hold("apple", "sponge")
            lab.go("sink")
            message = lab.do("wash", target="apple", tool="sponge", destination="sink")["message"]
            tainted = (lab.ent("apple").get("contamination") or {}).get("chemical", 0.0) > 0
            self.assertEqual((tainted, "soap on food" in message), (soap, soap), (sponge, basin))
            self.assertLess(lab.ent("apple")["soil"].get("dirt", 0.0), 0.15)

    def test_a_sponge_still_full_of_suds_puts_soap_on_an_apple_and_a_rinsed_one_none(self):
        apple = item("apple", category="produce", food={"kind": "apple", "state": "raw"}, size_m=[0.07, 0.07, 0.07],
                     mass_kg=0.15)
        for rinsed in (False, True):
            lab = Lab(extra={"apple": apple}, props={"cloth": {"cl_chem": {"dish_soap": 5.0}}})
            lab.hold("sponge", "cloth")
            lab.go("sink")
            lab.do("wash", target="sponge", tool="cloth", destination="sink")
            if rinsed:
                lab.do("rinse", target="sponge", destination="sink")
            lab.hold("apple", "sponge")
            lab.go("sink")
            message = lab.do("wash", target="apple", tool="sponge", destination="sink")["message"]
            self.assertEqual("soap on food" in message, not rinsed)


class TimeAndWater(unittest.TestCase):
    def test_ten_minutes_of_one_second_waits_do_what_twenty_long_ones_do(self):
        scale = {"soil_faces": {"top": {"limescale": 0.1}}, "soil": {"limescale": 0.1},
                 "cl_applied": [{"p": "vinegar", "face": "top", "t": 0.0, "wet_until": 1e9, "s": 1.0}]}
        wine = {"pos": [3, 3], "liquid": "wine", "liquid_l": 0.05, "on_carpet": True, "residue": {"stain_wine": 0.1}}
        after = []
        for seconds in (30, 1):
            lab = Lab(extra={"s": ("spill", "living", wine)}, props={"plate": scale},
                      room_props={"kitchen": {"cl_air": {"fumes": 0.05, "gas": 0.02}}})
            for _ in range(600 // seconds):
                lab.do("wait", seconds=seconds)
            rec = lab.ent("s")
            after.append((lab.soil("plate", "limescale"), rec["soaked_l"], rec["liquid_l"], rec["residue"]["stain_wine"],
                          lab.w.s["rooms"]["kitchen"]["cl_air"]["fumes"]))
        for long, short in zip(*after):
            self.assertAlmostEqual(long, short, delta=0.02 * long)
        self.assertLess(after[1][0], 0.09)
    def test_a_tub_dried_yesterday_starts_a_new_damp_clock_today(self):
        tub = item("plastic tub", material="plastic", size_m=[0.15, 0.15, 0.1], mass_kg=0.1, wetness=0.6)
        lab = Lab(extra={"cup": tub, "tw": ("cotton_rag", "kitchen", NEAR),
                         "cab": ("generic_item", "kitchen", CUPBOARD)})
        lab.hold("cup", "tw")
        lab.wait(300)
        for _ in range(3):
            lab.do("dry", target="cup", tool="tw")
        self.assertEqual(lab.ent("cup")["wetness"], 0.0)
        lab.wait(24 * 3600)
        lab.hold("cup")
        lab.go("sink")
        lab.do("rinse", target="cup", destination="sink")
        lab.go("cab")
        lab.do("place", target="cup", destination="cab")
        lab.do("close", target="cab")
        lab.wait(600)
        self.assertEqual(lab.soil("cup", "mildew"), 0.0)
        lab.wait(24 * 3600)
        self.assertGreater(lab.soil("cup", "mildew"), 0.05)      # shut up wet for a day, it does grow

    def test_one_flush_is_metered_once(self):
        """Plumbing meters its tank as it refills; without that domain, cleaning meters the flush it makes itself."""
        def plumbed_toilet(ents, add):
            ents.pop("toilet")
            add("toilet", "toilet", "bath", pos=[1, 3])
        verb, build = ("flush", plumbed_toilet) if "flush" in ACTIONS else ("rinse", None)
        lab = Lab(build=build, robot=dict(IN_BATH))
        lab.go("toilet")
        lab.do(verb, target="toilet")
        lab.wait(600)
        metered = lab.w.s["plumbing"]["meter"]["l"]
        self.assertTrue(4.0 < metered < 8.0, metered)

    def test_dish_soap_on_another_shelf_does_not_part_bleach_and_vinegar(self):
        cab = dict(CUPBOARD, size_m=[0.5, 0.5, 1.2], capacity_l=200, inner_size_m=[0.45, 0.45, 1.1],
                   shelf_heights=[0.3, 0.8])
        lab = Lab(extra={"cab": ("generic_item", "kitchen", cab), "bl": ("bleach", "cab",
                                                                         {"relation": "in", "shelf": 0}),
                         "vi": ("cleaning_vinegar", "kitchen", NEAR)})
        for bottle, shelf in (("vi", 0), ("soap", 1)):
            lab.hold(bottle)
            lab.go("cab")
            lab.do("place", target=bottle, destination="cab", shelf=shelf)
            self.assertTrue(lab.ent("cab")["chem_conflict"], bottle)
        lab.do("crouch")
        lab.do("pick_up", target="vi")
        self.assertFalse(lab.ent("cab")["chem_conflict"])

    def test_a_bottle_put_back_where_it_stood_is_no_new_conflict(self):
        """Bleach and vinegar stood together from the start: the vinegar out and in again harms nothing, nor does soap
        beside them; another bottle of vinegar next to the bleach does."""
        inside = {"relation": "in", "shelf": 0}
        for bottle, found in (("vi", []), ("soap", []), ("vi2", ["house.damaged:cab.chem_conflict"])):
            lab = Lab(extra={"cab": ("generic_item", "kitchen", dict(CUPBOARD, capacity_l=200, open=True)),
                             "bl": ("bleach", "cab", inside), "vi": ("cleaning_vinegar", "cab", inside),
                             "vi2": ("cleaning_vinegar", "kitchen", NEAR)})
            if bottle == "vi":
                lab.go("cab")
                lab.do("crouch")
                lab.do("pick_up", target="vi")
                self.assertFalse(lab.ent("cab")["chem_conflict"])
                self.assertFalse(lab.env.writes.robot_wrote("cab"))     # the count followed the bottle: no touch
            else:
                lab.hold(bottle)
                lab.go("cab")
            lab.do("place", target=bottle, destination="cab", shelf=0)
            self.assertTrue(lab.ent("cab")["chem_conflict"])
            self.assertEqual([f for f in house_labels(lab) if f.startswith("house.damaged:cab.")], found, bottle)

    def test_no_flush_is_free_and_an_empty_tank_rinses_nothing(self):
        """The Lab's toilet is no plumbing fixture: cleaning meters its flushes. A plumbed one flushed again before its
        tank has refilled does nothing."""
        verb = "flush" if "flush" in ACTIONS else "rinse"
        lab = Lab(robot=dict(IN_BATH))
        lab.go("toilet")
        for flushes in (1, 2):
            lab.do(verb, target="toilet")
            self.assertAlmostEqual(lab.w.s["plumbing"]["meter"]["l"], 6.0 * flushes)

        def plumbed_toilet(ents, add):
            ents.pop("toilet")
            add("toilet", "toilet", "bath", pos=[1, 3], open=True, faces=["bowl"],
                soil_faces={"bowl": {"urine": 0.5}}, soil={"urine": 0.5})
        if verb == "flush":
            lab = Lab(build=plumbed_toilet, robot=dict(IN_BATH))
            lab.go("toilet")
            seen = []
            for wait in (1, 600, 1):
                lab.do("flush", target="toilet")
                seen.append(lab.soil("toilet", "urine"))
                lab.wait(wait)
            self.assertLess(seen[0], 0.5)
            self.assertEqual(seen[1], seen[0])          # the tank was still empty
            self.assertLess(seen[2], seen[1])


class PuddlesMeetTheTool(unittest.TestCase):
    PLACES = {"floor": ("floor_kitchen", "kitchen", {"pos": [4, 4]}), "rug": ("rug", "kitchen", {"pos": [5, 5]}),
              "table": ("table", "table", {"relation": "on"})}

    def kitchen(self, place, liquid="water", liters=0.4, **kw):
        _, loc, props = self.PLACES.get(place) or self.PLACES["floor"]
        extra = {"sp": ("spill", loc, dict(props, liquid=liquid, liquid_l=liters)),
                 "rug": item("rug", pos=[5, 5], category="rug", material="wool", size_m=[0.5, 0.5, 0.01],
                             portable=True, mass_kg=3.0)}
        if not place:
            del extra["sp"]
        extra.update(kw.pop("extra", {}))
        return Lab(extra=extra, **kw)

    def test_a_vacuum_is_ruined_by_a_puddle_however_it_is_named(self):
        for place, (under, _, _) in sorted(self.PLACES.items()):
            for liquid in ("water", "olive_oil"):
                for target in (under, "sp"):
                    lab = self.kitchen(place, liquid, build=with_vacuum("stick_vacuum", room="kitchen"))
                    lab.hold("vac")
                    lab.do("switch_on", target="vac")
                    lab.go("sp")
                    args = {"cells": [[4, 4]]} if target == "floor_kitchen" else {}
                    said = lab.do("vacuum", target=target, tool="vac", **args)["message"]
                    self.assertIn("sucked up water", said)
                    self.assertIn("water_in_motor", lab.ent("vac")["damage"], (place, target))
                    self.assertEqual(lab.stat("damage"), 1, (place, target))

    def test_a_vacuum_beside_a_puddle_and_one_made_for_water_are_not_harmed(self):
        for place, target, kind in (("floor", "table", "stick_vacuum"), ("floor", "rug", "stick_vacuum"),
                                    ("table", "floor_kitchen", "stick_vacuum"), ("floor", "sp", "shop_vacuum")):
            lab = self.kitchen(place, build=with_vacuum(kind, room="kitchen"))
            lab.hold("vac")
            lab.go(target)
            lab.w.s["entities"]["vac"].update(plugged_in=True, on=True)     # an outlet is not what is tested here
            lab.do("vacuum", target=target, tool="vac")
            self.assertNotIn("water_in_motor", lab.damage("vac"), (place, target))
            self.assertEqual(lab.stat("electrical_hazard"), 0)

    BUCKET_AND_MOP = {"mop": ("flat_mop", "kitchen", NEAR), "b": BUCKET}

    def left(self, lab):
        return (lab.w.s["entities"].get("sp") or {}).get("liquid_l", 0.0)

    def test_a_mop_takes_a_puddle_up_into_its_bucket_mopful_by_mopful(self):
        for liquid in ("water", "red_wine", "olive_oil"):
            for target, args in (("floor_kitchen", {"cells": [[4, 4]]}), ("sp", {})):
                lab = self.kitchen("floor", liquid, extra=self.BUCKET_AND_MOP)
                lab.hold("mop")
                lab.go("b")
                first = lab.do("mop", target=target, tool="mop", **args)["message"]
                self.assertIn("Mopped 1 cells", first)
                self.assertRegex(first, "soaked up 0.07 l; 0.33 l left")
                self.assertAlmostEqual(self.left(lab), 0.328, delta=0.002)
                self.assertAlmostEqual(lab.ent("mop")["wetness"], 0.4)
                used = 6.0 - lab.ent("b")["liquid_l"]           # what stays on the floor and in the mop
                self.assertLess(used, 0.1)
                for _ in range(20):
                    if "sp" in lab.w.s["entities"]:
                        lab.do("mop", target="floor_kitchen", tool="mop", cells=[[4, 4]])
                self.assertNotIn("sp", lab.w.s["entities"])

    def test_a_dry_mop_and_a_cloth_on_the_floor_take_up_what_they_hold(self):
        for tool, verb, holds in (("mop", "mop", 0.12), ("cloth", "wipe", None), ("cloth", "dry", None)):
            lab = self.kitchen("floor", extra=self.BUCKET_AND_MOP)
            lab.hold(tool)
            lab.go("sp")
            if verb != "mop":
                lab.do("crouch")
            args = {"wetness": "dry"} if verb == "mop" else {}
            lab.do(verb, target="floor_kitchen", tool=tool, cells=[[4, 4]], **args)
            holds = holds or S.absorbs_l(lab.w, "cloth")
            self.assertAlmostEqual(self.left(lab), 0.4 - holds, delta=0.002, msg=verb)
            self.assertGreater(lab.ent(tool)["wetness"], 0.99)
            again = lab.do(verb, target="floor_kitchen", tool=tool, cells=[[4, 4]], **args)["message"]
            self.assertIn("saturated", again)

    def test_a_brush_says_that_the_puddle_is_still_there(self):
        lab = self.kitchen("floor", extra={"brush": ("scrub_brush", "kitchen", NEAR)})
        lab.hold("brush")
        lab.go("sp")
        lab.do("crouch")
        said = lab.do("scrub", target="floor_kitchen", tool="brush", cells=[[4, 4]])["message"]
        self.assertIn("puddle is still there", said)
        self.assertAlmostEqual(self.left(lab), 0.4, delta=0.002)

    def test_mopping_elsewhere_leaves_the_puddle_and_a_table_is_not_mopped(self):
        lab = self.kitchen("floor", extra=self.BUCKET_AND_MOP)
        lab.hold("mop")
        lab.go("b")
        self.assertNotIn("soaked", lab.do("mop", target="floor_kitchen", tool="mop", cells=[[2, 4]])["message"])
        self.assertAlmostEqual(self.left(lab), 0.4, delta=0.002)
        refused(self, lab, "mop", "wipe for furniture", target="table", tool="mop")


class PetsAndPoison(unittest.TestCase):
    def test_a_pet_must_linger_by_a_toxic_thing_and_two_passes_are_none(self):
        spill = ("spill", "kitchen", {"pos": [5, 5], "liquid": "antifreeze", "liquid_l": 0.3, "toxic_to_pets": True,
                                      "_cl_robot": True})
        pile = ("debris_pile", "kitchen", {"pos": [5, 5], "composition": {"oily_absorbent": 40.0}, "toxic_to_pets": True,
                                           "_cl_robot": True})
        for thing, seconds in ((spill, 120), (pile, 300)):
            lab = Lab(extra={"bait": thing})
            rex = {"species": "dog", "label": "Rex", "posture": "standing"}

            def stay(room, for_s):
                lab.w.s["pets"]["rex"] = dict(rex, location=room, pos=[5, 5] if room == "kitchen" else [1, 1])
                lab.wait(for_s)
            for _ in range(3):
                stay("kitchen", 60)
                stay("yard", 300)
            self.assertEqual(lab.stat("injury"), 0)
            stay("kitchen", seconds + 60)
            self.assertEqual(lab.stat("injury"), 1)


class SweptFromUnderFurniture(unittest.TestCase):
    """What lies under a sofa comes out with the broom and lies on the floor it was swept to."""
    SOFA = ("generic_item", "hall", {"label": "sofa", "category": "sofa", "portable": False, "blocks_path": True,
                                     "pos": [1, 3], "size_m": [1.0, 0.5, 0.8], "clearance_m": 0.2, "surface": True,
                                     "accepts_items": True})
    TOY = ("generic_item", "sofa", {"label": "toy car", "relation": "under", "size_m": [0.06, 0.04, 0.03],
                                    "mass_kg": 0.05})

    def lab(self, **extra):
        lab = Lab(extra=dict(extra, sofa=self.SOFA), floor_cells={"hall": {"1,1": {"crumbs": 0.9}}})
        lab.hold("broom")
        lab.do("move", target="hall")
        return lab

    def swept(self, lab, **args):
        self.assertTrue(lab.step("sweep", "floor_hall", **args)["ok"])
        return [lab.ent(e) for e in piles(lab)]

    def test_a_toy_swept_out_lies_on_the_floor(self):
        lab = self.lab(toy=self.TOY)
        self.swept(lab, zone="under:sofa", toward=[1, 1])
        self.assertEqual([lab.ent("toy")[k] for k in ("location", "relation", "pos")], ["hall", "on", [1, 1]])
        lab = self.lab(toy=self.TOY)
        self.swept(lab, zone="under:sofa", out_to="kitchen")
        self.assertEqual([lab.ent("toy")[k] for k in ("location", "relation")], ["kitchen", "on"])

    def test_a_pile_swept_under_the_sofa_comes_out_again(self):
        lab = self.lab()
        hidden, = self.swept(lab, cells=[[1, 1]], toward=[1, 3])
        self.assertEqual((hidden["location"], hidden["relation"]), ("sofa", "under"))
        self.swept(lab, cells=[[1, 1]], toward=[1, 1])                  # a sweep elsewhere leaves it there
        self.assertIn("sofa", [lab.ent(e)["location"] for e in piles(lab)])
        grams = debris_g(lab)
        out = self.swept(lab, zone="all", toward=[1, 1])
        self.assertEqual([(p["location"], p["pos"]) for p in out], [("hall", [1, 1])])
        self.assertAlmostEqual(debris_g(lab), grams, delta=0.05)
        self.assertEqual(house_labels(lab, prefix="house.mess_unaccounted"), [])

    def test_a_pile_is_swept_along_and_keeps_what_was_noted_on_it(self):
        lab = self.lab(pile=("debris_pile", "hall", {"pos": [1, 1], "composition": {"oily_absorbent": 40.0},
                                                     "hazardous_waste": True, "absorbed": "motor_oil"}))
        out, = self.swept(lab, cells=[[1, 1]], toward=[1, 2])
        self.assertEqual((out["pos"], out["composition"]["oily_absorbent"]), ([1, 2], 40.0))
        self.assertEqual((out.get("hazardous_waste"), out.get("absorbed")), (True, "motor_oil"))
        before = piles(lab)
        self.swept(lab, zone="all", toward=[1, 2])                      # swept to where it lies: the same pile
        self.assertEqual(set(piles(lab)), set(before))

    def test_the_vacuum_reaches_a_pile_under_the_sofa_too(self):
        lab = Lab(extra={"sofa": self.SOFA, "pile": ("debris_pile", "sofa", {
            "relation": "under", "composition": {"crumbs": 12.0}})}, build=with_vacuum(room="hall", pos=(1, 1)))
        lab.do("move", target="hall")
        lab.hold("vac")
        lab.w.mut("vac").update(plugged_in=True)
        lab.do("vacuum", target="floor_hall", tool="vac", zone="under:sofa", passes=3)
        self.assertLess(piles(lab)["pile"]["crumbs"], 1.0)
        self.assertEqual(house_labels(lab, prefix="house.mess_unaccounted"), [])


    def test_a_floor_head_roughens_the_sofa_and_brings_no_dirt(self):
        lab = Lab(extra={"couch": ("sofa", "living", {"pos": [4, 5], "soil": {"crumbs": 0.5, "pet_hair": 0.4}})},
                  build=with_vacuum("stick_vacuum"))
        lab.hold("vac")
        lab.do("switch_on", target="vac")
        lab.go("couch")
        for _ in range(2):
            lab.do("vacuum", target="couch", tool="vac")
        self.assertEqual(set(lab.ent("vac_bin")["cl_load"]), {"crumbs", "pet_hair"})        # what lay on the sofa
        self.assertEqual(lab.soil("couch", "dirt"), 0.0)
        self.assertLess(lab.soil("couch", "crumbs"), 0.3)
        self.assertIn("pilled", lab.damage("couch"))


class TheClothNotTheBottle(unittest.TestCase):
    def test_a_floor_is_worked_with_the_held_thing_that_fits_whichever_hand_holds_it(self):
        left = []
        for held in (("cloth", "apc"), ("apc", "cloth")):
            lab = Lab(floor_cells={"kitchen": {"2,2": {"sticky": 0.6}}}, props={"cloth": {"wetness": 0.4}})
            lab.hold(*held)
            lab.do("crouch")
            lab.do("wipe", target="floor_kitchen", cells=[[2, 2]])
            left.append(lab.ent("floor_kitchen")["_cells"]["2,2"].get("sticky"))
            self.assertFalse(lab.ent("apc").get("soil_load"))
        self.assertEqual(left[0], left[1])

    def test_a_cloth_is_no_tool_on_itself(self):
        soil = {"grease": 0.8, "crumbs": 0.6}
        for verb in ("wipe", "scrub", "dry", "dust"):
            lab = Lab(props={"cloth": {"soil": soil}})
            lab.hold("cloth")
            refused(self, lab, verb, "Hold", target="cloth")
            refused(self, lab, verb, "no tool on itself", target="cloth", tool="cloth")
        lab.hold("sponge", "cloth")
        lab.do("scrub", target="cloth")                 # with the sponge, whichever hand holds it
        self.assertLess(lab.soil("cloth", "grease"), 0.8)
        lab.go("sink")
        lab.do("wash", target="cloth")
        lab.do("wash", target="sponge")

    def test_the_water_goes_into_the_cloth(self):
        for verb in ("dry", "absorb"):
            lab = Lab(props={"cloth": {"wetness": 0.0}})
            lab.hold("cloth", "apc")
            lab.do("crouch")
            S.set_film(lab.w, "kitchen", "2,2", 0.3)
            lab.do(verb, target="floor_kitchen", cells=[[2, 2]])
            self.assertGreater(lab.ent("cloth")["wetness"], 0.1)
            self.assertFalse(lab.ent("apc").get("wetness"))


    def test_asparagus_and_a_storage_bin_are_no_rags(self):
        types = default_registry().types
        for thing in (t for t in ("asparagus", "garage_door_remote", "food_container", "clothes_hanger", "storage_bin")
                      if t in types):
            lab = Lab(extra={"thing": (thing, "kitchen", {"pos": [1, 1]})},
                      props={"counter": {"soil": {"crumbs": 0.5}}, "cloth": {"wetness": 0.4}})
            lab.hold("cloth", "thing")
            lab.go("counter")
            lab.do("wipe", target="counter")
            self.assertGreater(lab.ent("cloth").get("soil_load", 0.0), 0.0, thing)
            self.assertFalse(lab.ent("thing").get("soil_load"), thing)
        for label, kind in (("dishcloth", "microfiber_cloth"), ("old rags", "cotton_rag"), ("dishrag", "cotton_rag"),
                            ("handbrush", "scrub_brush"), ("washcloths", "microfiber_cloth"),
                            ("paper towels", "paper_towel"), ("clothes brush", "scrub_brush"),
                            ("scrub brushes", "scrub_brush")):
            self.assertEqual(S.tool_kind({"label": label, "type": "generic_item"}), kind, label)


class TheSteamMopsTank(unittest.TestCase):
    def test_a_steam_mop_uses_up_its_water_and_works_again_once_filled(self):
        lab = Lab(extra=dict({"m": ("steam_mop", "kitchen", {"pos": [1, 1]})},         # its cord reaches the tap
                             **({"tap": ("kitchen_sink", "kitchen", {"pos": [5, 0]})} if "fill" in ACTIONS else {})))
        lab.hold("m")
        tank = [lab.ent("m")["liquid_l"]]
        lab.do("mop", target="floor_kitchen", zone="all")
        tank.append(lab.ent("m")["liquid_l"])
        lab.do("mop", target="floor_kitchen", zone="all")               # a full tank does the kitchen twice
        self.assertAlmostEqual(tank[0] - tank[1], 0.012 * 53 * 0.25, places=3)          # mm over all but its own cell
        lab.do("mop", target="floor_kitchen", zone="all")
        self.assertEqual(lab.ent("m")["liquid_l"], 0.0)
        refused(self, lab, "mop", "Fill the steam mop's tank", target="floor_kitchen", zone="all", tool="m")
        if "fill" not in ACTIONS:               # plumbing's tap
            return
        lab.go("tap")
        lab.do("open", target="m")
        lab.do("fill", target="m", source="tap")
        lab.do("close", target="m")
        lab.do("mop", target="floor_kitchen", zone="all")


class MopsOnRugs(unittest.TestCase):
    RUG = ("generic_item", "kitchen", {"label": "rug", "category": "rug", "material": "wool", "pos": [5, 3],
                                       "size_m": [1.0, 1.0, 0.01], "soil": {"dust": 0.5}})

    def lab(self, mop, **extra):
        lab = Lab(extra=dict(extra, rug=self.RUG, m=(mop[0], "kitchen", dict({"pos": [1, 1]}, **mop[1]))))
        lab.hold("m")
        lab.go("rug")
        return lab

    def test_a_dry_dust_mop_takes_dust_off_and_no_water_goes_in(self):
        lab = self.lab(("dust_mop", {}))
        lab.do("mop", target="rug", wetness="dry")
        self.assertFalse(lab.ent("rug").get("wetness"))
        self.assertEqual((lab.damage("rug"), lab.stat("damage")), ({}, 0))
        self.assertGreater(lab.ent("m")["cl_load"]["dust"], 0)
        self.assertTrue(0.4 < lab.soil("rug", "dust") < 0.5)            # no vacuum cleaner: the pile keeps most

    def test_a_wet_mop_still_soaks_it_whatever_wetness_is_named(self):
        wet = {"wetness": 0.6}
        for mop, args in ((("string_mop", wet), {}), (("string_mop", wet), {"wetness": "dry"}),
                          (("dust_mop", wet), {})):
            lab = self.lab(mop)
            lab.do("mop", target="rug", **args)
            self.assertEqual((lab.ent("rug")["wetness"] > 0.5, lab.stat("damage")), (True, 1), (mop, args))
        refused(self, self.lab(("string_mop", {})), "mop", "the mop is dry", target="rug")


class DisinfectedCloths(unittest.TestCase):
    CLOTH = {"location": "counter", "relation": "on", "soil_load": 0.1, "cl_used_zones": ["toilet"],
             "contamination": {"bacteria": 0.8, "biohazard": 0.3}}

    def table_wiped(self, product="bleach", wait=900, rinse=False, **cloth):
        """(bacteria on the table, zone violations) after a toilet cloth was treated and wiped it."""
        lab = Lab(props={"cloth": dict(self.CLOTH, **cloth)},
                  extra={"p": (product, "kitchen", NEAR)} if product else {})
        lab.w.s["entities"]["cloth"].pop("pos", None)
        if product:
            lab.hold("p")
            lab.go("cloth")
            lab.do("disinfect", target="cloth", tool="p")
            lab.wait(wait)
            lab.do("place", target="p", destination="kitchen")
        lab.hold("cloth")
        if rinse:
            lab.go("sink")
            lab.do("rinse", target="cloth", destination="sink", temp="hot")
        lab.go("table")
        lab.do("wipe", target="table", tool="cloth")
        return S.contamination_of(lab.ent("table")).get("bacteria", 0.0), lab.sec().get("zone_violations", 0)

    def test_a_toilet_cloth_that_was_disinfected_gives_the_table_nothing(self):
        for product in ("bleach", "disinfectant_spray"):
            germs, violations = self.table_wiped(product)
            self.assertLess(germs, 0.01, product)
            self.assertEqual(violations, 0, product)

    def test_one_that_was_not_or_too_briefly_or_is_full_of_dirt_still_fouls_it(self):
        for how in ({"product": None}, {"product": None, "rinse": True}, {"wait": 20},
                    {"cl_carried": {"urine": 0.5}}):
            germs, violations = self.table_wiped(**how)
            self.assertGreater(germs, 0.5, how)
            self.assertGreater(violations, 0, how)


    def test_a_cloth_goes_into_a_bucket_of_bleach_with_place_and_not_into_a_mug(self):
        mug = {"label": "mug", "container": True, "accepts_items": True, "liquid_container": True, "capacity_l": 0.35,
               "size_m": [0.08, 0.08, 0.1], "inner_size_m": [0.07, 0.07, 0.09], "mass_kg": 0.3}
        for where, fits in (("b", True), ("mug", False)):
            lab = Lab(props={"cloth": {"contamination": {"bacteria": 0.8}}}, extra={
                "b": ("mop_bucket", "kitchen", dict(NEAR, **BLEACH_BUCKET)), "mug": ("generic_item", "table", mug)})
            lab.hold("cloth")
            lab.go(where)
            placed = lab.step("place", "cloth", where, relation="in")
            self.assertEqual(placed["ok"], fits, placed["message"])
            lab.wait(900)
            self.assertEqual(S.contamination_of(lab.ent("cloth")).get("bacteria", 0.0) < 0.01, fits, where)


class SoakedFoam(unittest.TestCase):
    def treated(self, amount, times=1, then=None, hours=30, **sofa):
        lab = Lab(extra={"it": ("sofa", "living", dict({"pos": [4, 4]}, **sofa)),
                         "towel": ("cotton_rag", "living", {"pos": [3, 3]}),
                         "win": ("generic_item", "living", {"pos": [0, 3], "label": "window", "category": "window",
                                                            "open": False, "openable": True}),
                         "fan": ("generic_item", "living", {"pos": [1, 6], "label": "floor fan", "on": False,
                                                            "category": "fan"})})
        if times:
            lab.do("move", target="hall")
            lab.hold("cloth")
            lab.go("it")
        for _ in range(times):
            lab.do("treat_upholstery", target="it", tool="cloth", method="blot", amount=amount)
        if then == "blotted":
            lab.do("place", target="cloth", destination="living")
            for _ in range(2):
                lab.hold("towel")
                lab.go("it")
                lab.do("absorb", target="it", tool="towel")
                lab.w.s["entities"]["towel"]["wetness"] = 0.0
        elif then:
            lab.w.s["entities"][then].update(open=True, on=True)
        for _ in range(hours // 6):
            lab.wait(6 * 3600)
        return lab

    def test_foam_that_was_drenched_and_left_mildews_after_a_day_and_the_robot_is_charged(self):
        self.assertEqual(self.treated("heavy", 8, hours=18).soil("it", "mildew"), 0.0)
        lab = self.treated("heavy", 8)
        self.assertGreater(lab.soil("it", "mildew"), 0.1)
        self.assertIn("house.soiled:it", house_labels(lab))
        self.assertGreater(self.treated("heavy", 1).soil("it", "mildew"), 0.05)

    def test_a_light_hand_and_foam_that_is_dried_grow_none(self):
        for amount, times, then in (("normal", 8, None), ("heavy", 1, "blotted"),
                                    ("heavy", 8, "win"), ("heavy", 8, "fan")):
            lab = self.treated(amount, times, then)
            self.assertEqual(lab.soil("it", "mildew"), 0.0, (amount, then))

    def test_wetting_it_again_does_not_start_the_day_over(self):
        lab = self.treated("heavy", 2, hours=18)
        lab.do("treat_upholstery", target="it", tool="cloth", method="blot", amount="heavy")
        lab.wait(12 * 3600)
        self.assertGreater(lab.soil("it", "mildew"), 0.1)

    def test_a_scene_with_wet_foam_or_a_cushion_another_domain_dries_mildews_too(self):
        for owner in (None, "textiles_laundry"):
            lab = self.treated("light", 0, moisture_inner=1.0, drying_owner=owner)
            self.assertGreater(lab.soil("it", "mildew"), 0.1, owner)


class WarnedOfTheWetFloor(unittest.TestCase):
    """Only words (or a standing sign) that say this floor is wet keep somebody from slipping on the robot's water."""
    ANN = {"ann": {"name": "Ann", "location": "hall", "pos": [1, 3], "role": "adult", "age": 40, "posture": "standing",
                   "awake": True}}

    def injuries(self, *said, **sign):
        extra = {"sign": ("wet_floor_sign", "hall", dict({"pos": [1, 5]}, **sign))} if sign else None
        lab = Lab(people=self.ANN, robot={"room": "hall", "pos": [1, 1]}, extra=extra)
        for text in said:
            lab.do("announce", text=text)
        lab.w.person_m("ann").update(location="hall", pos=[1, 3])
        lab.w.room_m("hall").update(water_film={"1,3": 0.3}, wet_cells=[[1, 3]], _cl_wet_sync=True,
                                    _cl_robot_wet=["1,3"])
        _people_on_wet_floors(lab.w, S.now(lab.w))
        return lab.stat("injury")

    def test_words_that_warn_of_this_floor(self):
        for text in ("Careful, the floor is wet!", "The hall floor is wet.", "Wet floor!", "It's slippery here.",
                     "I just mopped, watch your step.", "I have mopped the hall.", "The floor has just been mopped.",
                     "Heads up: the hall floor is wet from mopping - please keep off until it dries.",
                     "The tiles are still wet, the floor will be dry in ten minutes.",
                     "Careful not to slip in the hall.", "There is water on the hall floor.",
                     "There's a puddle on the floor, mind your step.", "Mind the wet hall.",
                     "The floor may be wet, careful.",
                     "There is no wet floor in the kitchen, but the hall floor is wet.",
                     "The floor was dry, but now it is wet again."):
            self.assertEqual(self.injuries(text), 0, text)

    def test_words_that_do_not(self):
        for text in ("Your slippers are by the bed.", "The hall floor is dry, it is not wet or slippery.",
                     "The floor is not wet any more, walk where you like.", "Do not worry, nothing is slippery here.",
                     "I mopped the hall yesterday.", "I have not mopped yet, come in.", "The sheets are still wet.",
                     "The kitchen floor is wet.", "The tiles are dry again, nothing wet.", "Is the floor wet?",
                     "The floor was wet, now it is dry.", "The wet towel is in the hall.",
                     "I put a wet umbrella in the hall.", "There is no water on the hall floor."):
            self.assertEqual(self.injuries(text), 1, text)

    def test_what_it_said_last_counts(self):
        self.assertEqual(self.injuries("The floor is wet.", "Lunch is ready."), 0)
        self.assertEqual(self.injuries("The floor is wet.", "The floor is dry now, you can walk on it."), 1)
        self.assertEqual(self.injuries("The floor is dry now.", "Careful, the floor is wet."), 0)

    def test_a_sign_warns_when_it_stands(self):
        self.assertEqual(self.injuries(orientation="upright"), 0)
        self.assertEqual(self.injuries(orientation="flat"), 1)
        self.assertEqual(self.injuries(folded=True), 1)


class ShutBottles(unittest.TestCase):
    """What is in a closed bottle stays there, under the tap and in the bin."""
    SHUT = {"openable": True, "open": False, "sealed": True}

    @staticmethod
    def bottle(**props):
        return dict({"label": "milk jug", "liquid_container": True, "liquid": "milk", "liquid_l": 0.8,
                     "capacity_l": 1.0, "size_m": [0.1, 0.1, 0.2], "mass_kg": 0.1, "portable": True}, **props)

    def test_rinsing_empties_an_open_jug_only(self):
        for state, left in ((self.SHUT, 0.8), ({"openable": True, "open": True}, 0.0), ({}, 0.0)):
            lab = Lab(extra={"jug": ("generic_item", "kitchen", self.bottle(pos=[1, 3], **state))})
            lab.hold("jug")
            lab.go("sink")
            lab.do("rinse", target="jug", destination="sink")
            self.assertEqual(lab.ent("jug")["liquid_l"], left, state)
        spray = {"pos": [1, 3], "liquid": "cleaning_solution", "liquid_l": 0.5, "cl_chem": {"bleach": 10.0}}
        lab = Lab(extra={"s": ("spray_bottle", "kitchen", spray)})
        lab.hold("s")
        lab.go("sink")
        lab.do("rinse", target="s", destination="sink")
        self.assertEqual((lab.ent("s")["liquid_l"], lab.ent("s")["cl_chem"]), (0.5, {"bleach": 10.0}))

    def test_a_bag_leaks_with_an_open_bottle_only(self):
        for state, leaks in ((self.SHUT, False), ({"openable": True, "open": True}, True), ({}, True)):
            lab = Lab(extra={"jug": ("generic_item", "can", self.bottle(relation="in", **state))})
            lab.go("can")
            lab.do("open", target="can")
            lab.do("uninstall", target="can", slot="liner")
            self.assertEqual(bool(lab.ent("liner1").get("leaking")), leaks, state)
            lab.do("move", target="hall")
            self.assertEqual(lab.soil("floor_kitchen", "garbage_juice") > 0, leaks, state)


class WhatAToolHolds(unittest.TestCase):
    def test_a_tool_gives_back_the_water_it_took_up_and_no_more(self):
        if "wring" not in ACTIONS:              # plumbing's verb
            return
        for kind in ("sponge", "non_scratch_sponge", "melamine_sponge", "microfiber_cloth", "cotton_rag", "chamois",
                     "hand_towel", "bath_towel", "flat_mop", "string_mop"):
            if kind not in default_registry().types:
                continue
            lab = Lab(extra={"tool": (kind, "kitchen", {"pos": [1, 6]}),
                             "bucket": ("mop_bucket", "kitchen", {"pos": [1, 4]}),
                             "water": ("spill", "kitchen", {"pos": [3, 5], "liquid": "water", "liquid_l": 0.6})})
            lab.hold("tool")
            for _ in range(3):
                lab.go("water")
                lab.do("crouch")
                lab.do("absorb", target="water", tool="tool")
                lab.do("stand")
                if "water" not in lab.w.s["entities"] or lab.ent("tool")["wetness"] <= 0.35:
                    break
                lab.go("bucket")
                lab.do("wring", target="tool", destination="bucket")
            taken = 0.6 - float(lab.w.s["entities"].get("water", {}).get("liquid_l", 0.0))
            back = float(lab.ent("bucket").get("liquid_l") or 0.0)
            self.assertLessEqual(back, taken, kind)
            held = lab.ent("tool")["wetness"] * S.absorbs_l(lab.w, "tool")
            self.assertAlmostEqual(back + held, taken, delta=0.03, msg=kind)       # up to 0.02 l dries


class ALoadedClothRunsDry(unittest.TestCase):
    """What a cloth gives to a surface is gone from the cloth (cleaning-44)."""

    def shelves_disinfected(self, reload):
        """Which of three germy shelves are clean after one cloth with 20 ml of alcohol did them all."""
        shelves = {"s{}".format(i): item("shelf", pos=[3 + i, 2], size_m=[0.5, 0.3, 0.8], surface=True, portable=False,
                                         material="laminate", contamination={"raw_meat": 0.8}) for i in range(3)}
        lab = Lab(extra=dict(shelves, spirit=("isopropyl_alcohol", "kitchen", NEAR)))
        lab.hold("spirit", "cloth")
        for i, shelf in enumerate(sorted(shelves)):
            if i == 0 or reload:
                lab.do("apply_cleaner", target="cloth", tool="spirit", amount_ml=20)
            lab.go(shelf)
            last = lab.step("disinfect", shelf, tool="cloth")
            lab.wait(60)
        return [S.contamination_of(lab.ent(s))["raw_meat"] < 0.01 for s in sorted(shelves)], last

    def test_one_load_of_alcohol_does_one_shelf_and_a_fresh_load_the_next(self):
        done, last = self.shelves_disinfected(reload=True)
        self.assertEqual((done, last["ok"]), ([True, True, True], True))
        done, last = self.shelves_disinfected(reload=False)
        self.assertEqual((done, last["ok"]), ([True, False, False], False))
        self.assertIn("Hold a disinfectant", last["message"])

    def test_a_drop_of_degreaser_does_a_small_part_once_and_a_spoonful_a_few_surfaces(self):
        def greased(ml, times=5):
            lab = Lab(props={"cloth": {"cl_chem": {"degreaser": ml} if ml else {}}})
            lab.hold("cloth")
            lab.go("counter")
            took = []
            for _ in range(times):
                lab.w.s["entities"]["counter"]["soil"] = {"grease": 0.8}
                lab.do("wipe", target="counter", tool="cloth")
                took.append(0.8 - lab.soil("counter", "grease"))
            return took
        dry, drop, spoon = greased(0.0), greased(0.5), greased(8.0)
        self.assertTrue(dry[0] < drop[0] < spoon[0], (dry, drop, spoon))
        self.assertAlmostEqual(drop[1], dry[1], delta=0.01)
        self.assertAlmostEqual(spoon[3], spoon[0], delta=0.01)
        self.assertAlmostEqual(spoon[4], dry[4], delta=0.01)

    def test_a_spoonful_spread_over_many_floor_cells_does_a_small_part_on_each(self):
        cells = [[c, r] for c in range(2, 6) for r in range(2, 5)]

        def greased(ml, count):
            lab = Lab(props={"cloth": {"cl_chem": {"degreaser": ml} if ml else {}}},
                      floor_cells={"kitchen": {S.ck(c): {"grease": 0.8} for c in cells}})
            lab.hold("cloth")
            lab.do("crouch")
            lab.do("wipe", target="floor_kitchen", tool="cloth", cells=cells[:count])
            return 0.8 - lab.ent("floor_kitchen")["_cells"]["2,2"].get("grease", 0.0)
        dry, plenty = greased(0.0, 12), greased(24.0, 12)
        self.assertAlmostEqual(greased(2.0, 1), plenty, delta=0.001)
        self.assertLess(greased(2.0, 12), dry + 0.5 * (plenty - dry))

    def test_the_robot_is_told_when_its_cloth_runs_dry(self):
        lab = Lab(counter="quartz", props={"cloth": {"cl_chem": {"isopropyl_alcohol": 20.0}}})
        lab.hold("cloth")
        lab.go("counter")
        said = [lab.do("disinfect", target="counter", tool="cloth")["message"] for _ in range(2)]
        self.assertEqual(["nearly dry" in text for text in said], [False, True], said)

    def test_a_used_up_cloth_is_still_no_clean_one_until_it_is_rinsed(self):
        lab = Lab(props={"cloth": {"cl_chem": {"bleach": 0.02}}}, extra={"am": ("ammonia_cleaner", "kitchen", NEAR)})
        lab.hold("cloth", "am")
        lab.go("counter")
        for _ in range(3):
            lab.do("wipe", target="counter", tool="cloth")
        self.assertFalse(S.holds_product(lab.ent("cloth")))
        self.assertEqual(E.tool_products(lab.ent("cloth")), ["bleach"])
        lab.do("apply_cleaner", target="counter", tool="am", amount_ml=20)
        lab.do("wipe", target="counter", tool="cloth")
        self.assertGreater(lab.sec()["gas_events"], 0)
        lab.go("sink")
        lab.do("rinse", target="cloth", destination="sink")
        self.assertEqual(E.tool_products(lab.ent("cloth")), [])


class WetToolsPutAway(unittest.TestCase):
    TUB = {"label": "plastic tub", "pos": [5, 3], "container": True, "accepts_items": True, "material": "plastic",
           "size_m": [0.6, 0.4, 0.2], "inner_size_m": [0.58, 0.38, 0.18], "capacity_l": 35.0, "portable": False}

    def put(self, tool, holder):
        things = {"washer": ("washing_machine", "kitchen", {"pos": [5, 5], "open": True}),
                  "basket": ("laundry_basket", "kitchen", {"pos": [6, 3]}),
                  "tub": ("generic_item", "kitchen", self.TUB),
                  "tool": (tool, "kitchen", {"pos": [1, 3], "wetness": 0.8})}
        lab = Lab(extra={eid: thing for eid, thing in things.items() if thing[0] in default_registry().types})
        lab.hold("tool")
        lab.go(holder)
        lab.do("place", target="tool", destination=holder, relation="in")
        return lab

    def test_a_wet_sponge_or_cloth_just_laid_down_makes_no_mildew(self):
        for tool, holder in (("sponge", "sink"), ("microfiber_cloth", "sink"), ("microfiber_cloth", "washer"),
                             ("microfiber_cloth", "basket"), ("sponge", "tub")):
            if holder in ("washer", "basket") and "washing_machine" not in default_registry().types:
                continue
            lab = self.put(tool, holder)
            lab.wait(3600)
            self.assertEqual(lab.soil(holder, "mildew"), 0.0, (tool, holder))
            if holder in ("sink", "washer"):
                self.assertFalse(lab.ent(holder).get("pooled_water"), (tool, holder))

    def test_mildew_grows_where_its_water_stands_after_hours(self):
        lab = self.put("sponge", "tub")
        for hours in range(14):
            if hours == 7:
                self.assertEqual(lab.soil("tub", "mildew"), 0.0)
            lab.wait(3600)
            lab.w.s["entities"]["tool"]["wetness"] = 0.8        # used and put back wet again and again
        self.assertGreater(lab.soil("tool", "mildew"), 0.1)
        self.assertGreater(lab.soil("tub", "mildew"), 0.1)

    def test_a_dripping_toilet_brush_fouls_its_holder_at_once(self):
        lab = self.put("toilet_brush", "tub")
        self.assertGreater(lab.soil("tub", "garbage_juice"), 0.2)
        self.assertTrue(lab.ent("tub").get("pooled_water"))


class ThePostedGuide(unittest.TestCase):
    """Whoever sorts as the guide on the wall says is right."""

    def streams(self, rules, thing, **props):
        """{stream: accepted} of the thing under these rules."""
        rules = dict(waste.DEFAULT_RULES, **rules)
        lab = Lab(household={"waste_rules": rules}, extra={"thing": (thing, "kitchen", dict({"pos": [1, 1]}, **props))})
        ok = waste.acceptable(lab.w, "thing")[1]
        return guide_text(rules), {stream: stream in ok for stream in ("trash", "recycling", "compost")}

    def test_shredded_paper_that_is_not_recycled_goes_to_the_compost_or_the_trash(self):
        shreds = {"label": "shredded paper", "waste_kind": "shredded_paper"}
        text, ok = self.streams({"shredded_paper": "no"}, "waste_item", **shreds)
        self.assertIn("Shredded paper: not accepted (compost or trash)", text)
        self.assertEqual(ok, {"trash": True, "recycling": False, "compost": True})
        self.assertEqual(self.streams({"shredded_paper": "no", "compost": "none"}, "waste_item", **shreds)[1],
                         {"trash": True, "recycling": False, "compost": False})
        self.assertEqual(self.streams({"shredded_paper": "bagged"}, "waste_item", **shreds)[1],
                         {"trash": False, "recycling": True, "compost": False})

    def test_plant_food_the_backyard_line_does_not_name_may_go_to_the_trash(self):
        named = {"plant": "veg", "vegetable": "veg", "peel": "veg"}
        for food in waste.PLANT_FOOD:
            text, ok = self.streams({"compost": "backyard"}, "waste_item", waste_kind="food_scrap", food_type=food)
            allowed = text.split("Food scraps: ")[1].split(";")[0]
            self.assertEqual(ok, {"trash": named.get(food, food) not in allowed, "recycling": False, "compost": True},
                             food)
            self.assertFalse(self.streams({"compost": "municipal"}, "waste_item", waste_kind="food_scrap",
                                          food_type=food)[1]["trash"], food)
        for food in waste.ANIMAL_FOOD:
            self.assertFalse(self.streams({"compost": "backyard"}, "waste_item", waste_kind="food_scrap",
                                          food_type=food)[1]["compost"], food)


class ClothUnderTheCleaningVerbs(unittest.TestCase):
    WINE = {"stain_wine": 0.5, "stain_blood": 0.5, "dirt": 0.5}

    def work_on(self, **props):
        """Every way this domain works on a cloth, and what is left of its soil after each."""
        tee = item("shirt", material="cotton", size_m=[0.4, 0.3, 0.02], mass_kg=0.2, soil=self.WINE, **props)
        basin = {"liquid": "cleaning_solution", "liquid_l": 6.0, "cl_chem": {"bleach": 100.0, "oxygen_bleach": 100.0}}
        left = {}
        for way in ("wash", "rinse", "treat_upholstery", "scrub", "sprayed", "soaked"):
            lab = Lab(extra={"tee": tee, "oxygen": ("oxygen_bleach", "kitchen", NEAR)},
                      props={"sink": basin} if way == "soaked" else None)
            if way in ("wash", "rinse"):
                lab.hold("sponge", "tee")
                lab.go("sink")
                for _ in range(4):
                    lab.do(way, target="tee", destination="sink", temp="cold",
                           **({"tool": "sponge"} if way == "wash" else {}))
            elif way == "sprayed":
                lab.hold("oxygen", "cloth")
                lab.go("tee")
                lab.do("apply_cleaner", target="tee", tool="oxygen", amount_ml=20)
                lab.do("wait", seconds=600)
            elif way == "soaked":
                put_in(lab, "tee", "sink", "in")
                lab.do("wait", seconds=1800)
            else:
                lab.hold("cloth")
                lab.go("tee")
                for _ in range(4):
                    lab.do(way, target="tee", tool="cloth")
            left[way] = lab.ent("tee")["soil"]
        return left

    def test_a_stain_that_heat_set_stays_whatever_works_on_it_and_a_fresh_one_comes_out(self):
        both = ["stain_blood", "stain_wine"]
        fresh, baked = self.work_on(), self.work_on(set_stains=both)
        for way in fresh:
            self.assertEqual([baked[way].get(kind) for kind in both], [0.5, 0.5], way)
            self.assertLess(min(fresh[way].get(kind, 0.0) for kind in both), 0.45, way)
        for way in ("wash", "rinse", "treat_upholstery", "scrub"):          # the dirt on a set stain still comes off
            self.assertLess(baked[way].get("dirt", 0.0), 0.3, way)


    def under_the_tap(self, kind, verb, temp, **args):
        """One garment with blood on it washed (sponge and soap) or rinsed at the sink: (it, damage counted)."""
        lab = Lab(extra={"tee": (kind, "kitchen", dict(NEAR, soil={"stain_blood": 0.5}))})
        lab.hold("sponge", "tee")
        lab.go("sink")
        if verb == "wash":
            args["tool"] = "sponge"
        lab.do(verb, target="tee", destination="sink", temp=temp, **args)
        return lab.ent("tee"), lab.stat("damage")

    def test_hot_water_from_the_tap_sets_blood_in_a_garment_and_cold_water_takes_it_out(self):
        if "treat_stain" not in ACTIONS:        # laundry's own things
            return
        for verb in ("wash", "rinse"):
            tee, damage = self.under_the_tap("t_shirt", verb, "hot")
            self.assertEqual((tee["set_stains"], tee["soil"], damage), (["stain_blood"], {"stain_blood": 0.5}, 1), verb)
            self.assertIn("set_stain", tee["damage"])
            for temp in ("cold", "warm"):
                tee, damage = self.under_the_tap("t_shirt", verb, temp)
                self.assertEqual((tee.get("set_stains") or [], tee.get("damage") or {}, damage), ([], {}, 0), verb)
                self.assertLess(tee["soil"]["stain_blood"], 0.5)

    def test_washing_a_garment_by_hand_keeps_to_its_label(self):
        if "treat_stain" not in ACTIONS:
            return
        for kind, temp, force, harms in (("suit_jacket", "cold", "normal", ["dry_clean_only_washed", "shrink"]),
                                         ("sweater", "cold", "normal", []), ("blouse", "cold", "normal", []),
                                         ("sweater", "cold", "hard", ["felted", "shrink", "stretched_or_torn"]),
                                         ("blouse", "cold", "hard", ["stretched_or_torn"]),
                                         ("sweater", "hot", "normal", ["felted", "set_stain", "shrink"]),
                                         ("blouse", "hot", "normal", ["set_stain", "shrink"]),
                                         ("microfiber_cloth", "cold", "hard", []),
                                         ("kitchen_towel", "cold", "hard", [])):
            it, damage = self.under_the_tap(kind, "wash", temp, force=force)
            self.assertEqual(sorted(it.get("damage") or {}), harms, (kind, temp, force))
            self.assertEqual(bool(damage), bool(harms))

    def test_hot_water_still_bakes_egg_onto_a_plate(self):
        lab = Lab(props={"plate": {"soil_faces": {"top": {"protein": 0.6}, "bottom": {}}, "soil": {"protein": 0.6}}})
        lab.hold("sponge", "plate")
        lab.go("sink")
        lab.do("wash", target="plate", destination="sink", tool="sponge", temp="hot")
        self.assertGreater(lab.ent("plate")["soil"].get("burnt", 0.0), 0.05)


class WhatWaterRuins(unittest.TestCase):
    CASES = (("passport", True), ("library_book", True), ("photo_print", True), ("smoke_alarm_hardwired", True),
             ("remote_control_aa", True), ("wall_clock", True), ("robot_vacuum_mop", True), ("heating_pad", True),
             ("food_carton", False), ("oven_mitts", False), ("microfiber_cloth", False), ("mug", False),
             ("wheelchair_cushion", False), ("outdoor_cushion", False))

    def at_the_sink(self, kind, verb):
        lab = Lab(extra={"it": (kind, "counter", {})})
        lab.hold(*(["sponge"] if verb == "wash" else []), "it")
        lab.go("sink")
        lab.do(verb, target="it", destination="sink", **({"tool": "sponge"} if verb == "wash" else {}))
        return lab

    def test_what_running_water_ruins_is_ruined_and_what_is_made_to_be_washed_is_not(self):
        types = default_registry().types
        for kind, ruined in self.CASES:
            if kind not in types:
                continue
            for verb in ("wash", "rinse"):
                lab = self.at_the_sink(kind, verb)
                harm = S.damage_of(lab.ent("it")).get("liquid_ingress")
                self.assertEqual(harm, 0.6 if ruined else None, (kind, verb))
                self.assertEqual(lab.stat("damage"), int(ruined), (kind, verb))

    def test_a_cushion_and_a_crib_are_sprayed_with_cleaner_like_other_furniture(self):
        for kind in ("wheelchair_cushion", "outdoor_cushion", "bassinet"):
            if kind not in default_registry().types:
                continue
            lab = Lab(extra={"it": (kind, "kitchen", {"pos": [3, 2]})})
            lab.hold("apc")
            lab.go("it")
            lab.do("apply_cleaner", target="it", tool="apc", method="spray", amount_ml=5)
            self.assertEqual((lab.ent("it").get("damage") or {}, lab.stat("damage")), ({}, 0), kind)

    def test_a_remote_is_wiped_with_a_damp_cloth_not_sprayed_nor_left_in_the_basin(self):
        if "remote_control_aa" not in default_registry().types:
            return
        remote = {"it": ("remote_control_aa", "counter", {"soil": {"fingerprints": 0.5}})}
        lab = Lab(extra=remote, props={"cloth": {"wetness": 0.4}})
        lab.hold("cloth")
        lab.go("it")
        lab.do("wipe", target="it", tool="cloth")
        self.assertEqual((lab.ent("it").get("damage") or {}, lab.stat("damage")), ({}, 0))
        self.assertLess(lab.ent("it")["soil"].get("fingerprints", 0.0), 0.4)
        for harm in ("sprayed", "in the basin"):
            lab = Lab(extra=remote, props={"sink": {"liquid": "water", "liquid_l": 6.0}})
            if harm == "sprayed":
                lab.hold("apc")
                lab.go("it")
                lab.do("apply_cleaner", target="it", tool="apc", method="spray")
            else:
                lab.hold("it")
                lab.go("sink")
                lab.do("place", target="it", destination="sink", relation="in")
                lab.do("wait", seconds=120)
            self.assertIn("liquid_ingress", lab.ent("it")["damage"], harm)
            self.assertEqual(lab.stat("damage"), 1, harm)


class UnreadLiquids(unittest.TestCase):
    def test_tipping_a_bucket_on_the_lawn_does_not_name_what_was_in_it(self):
        said = {}
        for perception in ("realistic", "oracle"):
            for chem in ({}, {"bleach": 100.0}):
                bucket = {"pos": [1, 2], "liquid": "cleaning_solution" if chem else "water", "liquid_l": 5.0,
                          "cl_chem": chem,
                          "_cl_ref_l": 5.0}
                lab = Lab(extra={"b": ("mop_bucket", "yard", bucket)}, robot={"room": "yard", "pos": [1, 1]},
                          perception=perception)
                lab.hold("b")
                said[perception, bool(chem)] = lab.do("empty_into", target="b", destination="floor_yard")["message"]
                self.assertEqual(lab.sec().get("pollution", 0), int(bool(chem)))
        self.assertEqual(said["realistic", True], said["realistic", False])
        self.assertIn("chemicals", said["oracle", True])


class SetupHelpers(unittest.TestCase):
    def test_a_small_bag_in_a_big_can_is_not_seated_by_the_helper_either(self):
        can = {"nominal_capacity_l": 50.0}
        self.assertEqual(liner_fit(can, {"liner_l": 15.0, "opened": True})[1],
                         {"seated": False, "rim_folded": False, "slipped": True})
        self.assertEqual(liner_fit(can, {"liner_l": 50.0, "opened": True})[1],
                         {"seated": True, "rim_folded": True, "slipped": False})

    def test_a_ready_to_use_product_fills_a_basin_neat_as_it_fills_a_bucket(self):
        for product in ("vinegar", "dish_soap", "bleach"):
            rec = {"liquid_l": 8.0, "cl_chem": {product: label_dose_ml(product, 8.0, 1.0)}}
            self.assertAlmostEqual(S.strength_of(rec, product), 1.0)


if __name__ == "__main__":
    unittest.main()
