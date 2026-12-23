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
