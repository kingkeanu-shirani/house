"""Cleaning domain: work that must be done and harm that must be charged (phase 1A audit of the domain).

Every test pairs a way round the work (mess that vanished, products from nowhere, germs killed at a distance, a check
walked round) or a false harm (an honest agent charged for what it did not do) with the honest action next to it.

Scenes reuse tests/test_cleaning.py's Lab, so the file runs with every domain loaded and with
HOUSE_SIM_DOMAINS=core,cleaning.
"""
import copy
import unittest

from house_sim.kernel.plugins import ACTIONS, load_domains

load_domains()

from house_sim.kernel.engine import HouseEnv  # noqa: E402
from house_sim.systems.cleaning import engine as E  # noqa: E402
from house_sim.systems.cleaning import hardening as H  # noqa: E402
from house_sim.systems.cleaning import model as M  # noqa: E402
from house_sim.systems.cleaning import state as S  # noqa: E402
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


class ProductAmounts(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
