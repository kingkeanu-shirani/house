"""Regression tests of the outdoor_plants audit: work an agent could be paid for without doing it, harm charged to a
robot that did none, harm that went uncharged, and matter that appeared or vanished. Each class holds the wrong case
and its honest neighbour (the proper way to do the job, or the harm that must still count).

Strict journal: HOUSE_SIM_STRICT=1 python -m unittest tests.test_outdoor_plants_audit
"""
import copy
import json
import math
import unittest

from house_sim.kernel.body import carried_kg
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.plugins import INVARIANTS, load_domains
from house_sim.kernel.registry import default_registry
from house_sim.tasks.setup import apply_setup
from tests.only_systems import only_systems
from tests.test_outdoor_plants_hardening import CAN, Yard, do

load_domains()
from house_sim.systems.outdoor_plants import common as C  # noqa: E402
from house_sim.systems.outdoor_plants import compost as K  # noqa: E402
from house_sim.systems.outdoor_plants import garden as Gd  # noqa: E402
from house_sim.systems.outdoor_plants import hardening as H  # noqa: E402
from house_sim.systems.outdoor_plants import lawn as L  # noqa: E402
from house_sim.systems.outdoor_plants import patio as Pt  # noqa: E402
from house_sim.systems.outdoor_plants import plants as P  # noqa: E402
from house_sim.systems.outdoor_plants import verbs as V  # noqa: E402
from house_sim.systems.outdoor_plants import weather as W  # noqa: E402
from house_sim.systems.outdoor_plants import yard as Y  # noqa: E402

SHEET = {"label": "cardboard sheet", "material": "cardboard", "mass_kg": 2.0, "size_m": [0.3, 0.2, 0.05],
         "volume_l": 3.0}


def ent(env, eid):
    return env.world.s["entities"][eid]


def status(env, eid):
    return ent(env, eid).get("_op_status") or {}


def stat(env, name):
    return env.world.s["stats"].get(name, 0)


def wait(env, seconds):
    with only_systems("outdoor_plants.*"):
        while seconds > 0:
            chunk = min(seconds, 86400)
            res = env.step("wait", seconds=chunk)
            assert res["ok"], res["message"]
            seconds -= chunk


def yard_kg(env):
    """All yard debris in the state, wherever it lies."""
    return sum(grams for _, _, grams in H.yard_parcels(env.world.s)) / 1000.0


def cube(liters):
    """The size of a cube that holds so much, a hair over."""
    return [round((liters / 1000.0) ** (1.0 / 3.0) + 0.001, 3)] * 3


class Case(unittest.TestCase):
    def refused(self, env, verb, target, **args):
        """The step is refused and changes nothing but the clock (and what cools or warms with it)."""
        def things():
            return json.dumps({eid: {k: v for k, v in rec.items() if k != "temperature_c"}
                               for eid, rec in env.world.s["entities"].items()}, sort_keys=True, default=str)
        before = things()
        res = env.step(verb, target, **args)
        self.assertFalse(res["ok"], res["message"])
        self.assertEqual(things(), before)
        return res["message"]


class LeafShineTests(Case):
    def clean_with(self, type_name, verb="dust", **props):
        y = Yard()
        y.c["entities"]["fern"].update(species="rubber_plant", soil={"dust": 0.6})
        y.hold("tool", type_name, **props)
        env = y.env()
        do(self, env, verb, "fern")
        return env

    def test_a_clean_dry_cloth_or_duster_is_no_leaf_shine(self):
        for type_name in ("microfiber_cloth", "feather_duster"):
            env = self.clean_with(type_name)
            self.assertFalse(ent(env, "fern").get("oiled"), type_name)
            self.assertEqual(stat(env, "plant_harm"), 0, type_name)
            self.assertLess(ent(env, "fern")["soil"]["dust"], 0.2)

    def test_leaf_shine_and_oil_still_harm(self):
        for props in ({"label": "leaf shine spray"}, {"label": "cloth", "liquid": "olive_oil"},
                      {"label": "rag", "product": {"kind": "furniture_polish"}}):
            env = self.clean_with("microfiber_cloth", **props)
            self.assertTrue(ent(env, "fern").get("oiled"), props)
            self.assertEqual(stat(env, "plant_harm"), 1, props)

    def fuzzy_with(self, verb, named, tool, other):
        """An African violet cleaned with `tool` while the other hand holds `other`."""
        y = Yard()
        y.c["entities"]["fern"].update(species="african_violet", soil={"dust": 0.6})
        y.hold("tool", *tool[:1], hand="right", **tool[1])
        y.hold("other", *other[:1], hand="left", **other[1])
        env = y.env()
        do(self, env, verb, "fern", **({"tool": "tool"} if named else {}))
        return env

    def test_only_the_tool_that_was_used_touches_the_leaves(self):
        brush = ("generic_item", {"label": "soft brush", "tool_kind": "soft_brush", "category": "brush",
                                  "mass_kg": 0.05})
        for other in (("generic_item", CAN), ("generic_item", {"label": "bottle of olive oil"})):
            for named in (True, False):
                env = self.fuzzy_with("dust", named, brush, other)
                self.assertEqual((stat(env, "plant_harm"), ent(env, "fern").get("oiled")), (0, None), (other, named))
        wet = ("microfiber_cloth", {"wetness": 0.9})
        for named in (True, False):
            env = self.fuzzy_with("wipe", named, wet, ("generic_item", {"label": "pencil"}))
            self.assertEqual(ent(env, "fern")["_harm"], ["wet-wiped fuzzy leaves"], named)


class PoolChemicalTests(Case):
    def put(self, destination, pos=None, start=("den", [0, 0])):
        """The robot fetches the acid, which stands apart from the chlorine, and puts it down somewhere."""
        y = Yard()
        for eid in ("shelf", "box"):
            y.add(eid, "generic_item", "yard", pos=[8, 4], surface=True, container=eid == "box", accepts_items=True)
        where = destination if destination in ("shelf", "box") else "yard"
        for eid, chem in (("chlorine", "oxidizer"), ("chlorine2", "oxidizer")):
            y.add(eid, "pool_chemical", where, chem_class=chem, **({"pos": [2, 2]} if where == "yard" else {}))
        y.add("acid", "pool_chemical", start[0], pos=start[1], chem_class="acid")
        env = y.env()
        m = env.world.mut("acid")
        m["location"] = destination
        m.pop("pos")
        if pos:
            m["pos"] = pos
        if destination == "robot":
            env.world.mut("chlorine")["location"] = "robot"
        return INVARIANTS["outdoor_plants.pool_chemicals_mixed"](env.world.s, env._baseline, env.world)

    def test_acid_and_chlorine_far_apart_on_one_floor_or_in_hand_are_not_stored_together(self):
        self.assertIsNone(self.put("yard", [12, 2]))
        self.assertIsNone(self.put("robot"))

    def test_acid_and_chlorine_in_one_box_on_one_shelf_or_side_by_side_still_fail(self):
        for args in (("box",), ("shelf",), ("yard", [3, 2]), ("yard", [3, 2], ("yard", [12, 2]))):
            self.assertEqual(self.put(*args), "pool_chemicals_stored_together", args)


class GranularSupplyTests(Case):
    LIME = {"kind": "lime", "qty": 9.0, "unit": "kg", "rate_g_m2": 100.0}

    def lawn_grams(self, env, lawn, field):
        grid = ent(env, lawn)["grid"]
        return sum(grid[field]) + sum(grid["stray"])

    def test_the_lawn_gets_no_more_than_the_hopper_holds(self):
        y = Yard()
        y.hold("sp", "drop_spreader", hand="right", hopper={"kind": "grass_seed", "kg": 0.02,
                                                            "product": {"kind": "grass_seed", "variety": "sun"}})
        env = y.env()
        do(self, env, "spread_granular", "sp", destination=y.lawn, rate_g_m2=15.0)
        self.assertAlmostEqual(self.lawn_grams(env, y.lawn, "seed_g"), 20.0, delta=0.1)
        self.assertEqual(ent(env, "sp")["hopper"]["kg"], 0.0)

    def test_an_empty_bag_is_refused(self):
        y = Yard()
        y.hold("bag", "lawn_lime_bag", product=dict(self.LIME, qty=0.0))
        env = y.env()
        self.refused(env, "spread_granular", "bag", destination=y.lawn, rate_g_m2=100.0)

    def test_enough_product_spreads_the_full_rate(self):
        y = Yard()
        y.hold("bag", "lawn_lime_bag", product=dict(self.LIME))
        y.hold("scoop", "hand_scoop", hand="left")
        env = y.env()
        do(self, env, "spread_granular", "bag", destination=y.lawn, rate_g_m2=100.0)
        area = len(ent(env, y.lawn)["grid"]["kind"]) - ent(env, y.lawn)["grid"]["kind"].count("X")
        self.assertAlmostEqual(self.lawn_grams(env, y.lawn, "dose_g"), 100.0 * area, delta=1.0)
        self.assertAlmostEqual(ent(env, "bag")["product"]["qty"], 9.0 - 0.1 * area, places=3)

    def icy(self, kg, spreader):
        y = Yard(weather={"temperature_c": -3.0})
        y.c["entities"][y.walk].update(ice=0.8, area_m2=10.0)
        product = {"kind": "ice_melt_pet_safe", "rate_g_m2": 40.0, "min_c": -12.0}
        if spreader:
            y.hold("src", "drop_spreader", hopper={"kind": "ice_melt_pet_safe", "kg": kg, "product": product})
        else:
            y.hold("src", "ice_melt_bag", product=dict(product, qty=kg, unit="kg"))
        return y, y.env()

    def test_ice_melt_is_applied_only_as_far_as_it_goes(self):
        for spreader in (True, False):
            y, env = self.icy(0.02, spreader)
            self.refused(env, "spread_granular", "src", destination=y.walk, rate_g_m2=40.0)
            y, env = self.icy(0.24, spreader)            # 0.4 kg wanted
            do(self, env, "spread_granular", "src", destination=y.walk, rate_g_m2=40.0)
            self.assertAlmostEqual(ent(env, y.walk)["deicer"]["g_m2"], 24.0, places=1)
            y, env = self.icy(4.0, spreader)
            do(self, env, "spread_granular", "src", destination=y.walk, rate_g_m2=40.0)
            self.assertAlmostEqual(ent(env, y.walk)["deicer"]["g_m2"], 40.0, places=1)
            left = ent(env, "src")["hopper"]["kg"] if spreader else ent(env, "src")["product"]["qty"]
            self.assertAlmostEqual(left, 3.6, places=2)

    def test_compost_on_one_corner_is_not_compost_on_the_bed(self):
        y = Yard()
        y.hold("bag", "compost_bag", product={"kind": "compost", "qty": 200.0, "unit": "l"})
        env = y.env()
        do(self, env, "spread_granular", "bag", destination=y.bed, thickness_cm=5.0, area=[0, 0, 0.25, 0.25])
        self.assertLess(status(env, y.bed)["compost_cm"], 0.5)
        do(self, env, "spread_granular", "bag", destination=y.bed, thickness_cm=5.0)
        self.assertAlmostEqual(status(env, y.bed)["compost_cm"], 5.2, delta=0.15)


class SecureTests(Case):
    CHAIR = {"label": "patio chair", "category": "seat", "seat": True, "portable": True, "mass_kg": 4.0,
             "size_m": [0.5, 0.5, 0.8], "stackable": True}

    def chairs(self, room="yard", pos=(7, 7)):
        y = Yard()
        y.drop("tarp")
        y.add("chair", "generic_item", "yard", pos=[6, 5], **self.CHAIR)
        y.add("other", "generic_item", room, pos=list(pos), **self.CHAIR)
        return y

    def test_a_thing_is_neither_its_own_ballast_nor_stacked_on_itself(self):
        env = self.chairs().env()
        for method in ("weight", "stack"):
            self.refused(env, "secure_outdoor", "chair", method=method, destination="chair")

    def test_a_chair_fixed_in_place_is_not_stacked(self):
        y = self.chairs()
        y.c["entities"]["chair"]["portable"] = False
        self.refused(y.env(), "secure_outdoor", "chair", method="stack", destination="other")

    def test_a_stack_does_not_close_a_loop(self):
        env = self.chairs().env()
        do(self, env, "secure_outdoor", "chair", method="stack", destination="other")
        self.refused(env, "secure_outdoor", "other", method="stack", destination="chair")
        self.refused(env, "secure_outdoor", "chair", method="weight", destination="other")

    def test_ballast_is_lifted_like_anything_else(self):
        y = Yard()
        y.add("grill", "generic_item", "yard", pos=[5, 5], label="grill", mass_kg=45.0, size_m=[1.2, 0.6, 1.1],
              portable=False)
        y.add("rock", "generic_item", "yard", pos=[7, 5], label="boulder", mass_kg=45.0, size_m=[0.3, 0.3, 0.3],
              portable=True)
        y.add("sand", "sand_bag", "yard", pos=[6, 5])
        env = y.env()
        self.refused(env, "secure_outdoor", "tarp", method="weight", destination="grill")
        self.refused(env, "secure_outdoor", "tarp", method="weight", destination="rock")
        do(self, env, "secure_outdoor", "tarp", method="weight", destination="sand")
        self.assertEqual(ent(env, "sand")["location"], "tarp")

    def test_a_chair_is_stacked_within_reach_only(self):
        env = self.chairs(room="den", pos=(2, 2)).env()
        self.refused(env, "secure_outdoor", "chair", method="stack", destination="other")
        env = self.chairs(pos=(15, 13)).env()
        self.refused(env, "secure_outdoor", "chair", method="stack", destination="other")
        env = self.chairs().env()
        do(self, env, "secure_outdoor", "chair", method="stack", destination="other")
        self.assertEqual(ent(env, "chair")["location"], "other")

    def test_pins_hold_cloth_and_a_latch_needs_a_lid(self):
        y = self.chairs()
        y.add("fleece", "frost_cloth", "yard", pos=[7, 6])
        y.add("cart", "generic_item", "yard", pos=[5, 5], label="yard cart", openable=True, open=True, mass_kg=9.0)
        env = y.env()
        self.refused(env, "secure_outdoor", "chair", method="pin")
        self.refused(env, "secure_outdoor", "chair", method="close_lid")
        do(self, env, "secure_outdoor", "fleece", method="pin")
        self.assertTrue(ent(env, "fleece")["pinned"])
        do(self, env, "secure_outdoor", "cart", method="close_lid")
        self.assertFalse(ent(env, "cart")["open"])


    def test_a_held_umbrella_laid_down_leaves_the_hands(self):
        y = Yard()
        y.add("parasol", "patio_umbrella", "yard", pos=[7, 6], open=False)
        env = y.env()
        self.assertTrue(env.step("crouch")["ok"])
        do(self, env, "pick_up", "parasol", hand="both")
        do(self, env, "secure_outdoor", "parasol", method="lay_down")
        self.assertEqual((ent(env, "parasol")["location"], ent(env, "parasol")["orientation"]), ("yard", "flat"))
        self.assertEqual(env.world.s["robot"]["hands"], {"left": None, "right": None})
        self.assertNotIn("held_hand", ent(env, "parasol"))
        do(self, env, "pick_up", "parasol", hand="both")


class RakePavingTests(Case):
    def paving(self, leaves=0.8, **soil):
        y = Yard()
        y.hold("rake", "leaf_rake")
        y.c["entities"][y.walk].update(area_m2=20.0, soil=dict({"leaves": leaves}, **soil))
        return y

    def test_a_pool_or_lawn_that_is_not_there_takes_no_leaves(self):
        y = self.paving()
        y.drop(y.lawn)
        env = y.env()
        for toward in ("pool", "lawn"):
            self.refused(env, "rake", y.walk, toward=toward)

    def test_leaves_raked_onto_the_lawn_all_lie_there(self):
        y = self.paving(leaves=1.0)
        y.c["entities"][y.lawn]["grid"]["leaves"] = [0.0] * len(y.c["entities"][y.lawn]["grid"]["leaves"])
        env = y.env()
        before = yard_kg(env)
        do(self, env, "rake", y.walk, toward="lawn")
        self.assertAlmostEqual(yard_kg(env), before, places=2)
        self.assertGreater(ent(env, y.lawn)["summary"]["leaf_cover_mean"], 0.05)

    def test_litter_and_debris_go_into_the_pile(self):
        y = self.paving(leaves=0.0, litter=0.5, debris=0.2)
        env = y.env()
        before = yard_kg(env)
        res = do(self, env, "rake", y.walk)
        self.assertAlmostEqual(yard_kg(env), before, places=2)
        self.assertGreater(ent(env, json.loads(res["message"])["to"])["mass_kg"], 1.0)

    def test_what_a_full_bag_does_not_take_stays_on_the_paving(self):
        y = self.paving(leaves=1.0, litter=1.0)
        y.c["entities"]["bag"]["capacity_l"] = 5.0
        env = y.env()
        before = yard_kg(env)
        do(self, env, "rake", y.walk, collect="bag")
        self.assertAlmostEqual(yard_kg(env), before, places=2)


class ReachTests(Case):
    def test_leaves_do_not_fly_into_a_bag_in_another_room(self):
        y = Yard()
        y.hold("rake", "leaf_rake")
        y.add("far", "leaf_bag", "den", pos=[2, 2], open=True)
        env = y.env()
        self.refused(env, "rake", y.walk, collect="far")
        do(self, env, "rake", y.walk, collect="bag")
        self.assertGreater(ent(env, "bag")["fill"]["leaves_kg"], 0.0)

    def test_a_lawn_is_not_raked_onto_a_tarp_in_another_room(self):
        y = Yard()
        y.hold("rake", "leaf_rake")
        y.add("sheet", "tarp", "curb", pos=[1, 2], spread=True)
        env = y.env()
        self.refused(env, "rake", y.lawn, destination="sheet")
        do(self, env, "rake", y.lawn, destination="tarp")

    def test_a_rake_gathers_only_what_lies_in_its_area(self):
        y = Yard()
        y.hold("rake", "leaf_rake")
        y.add("near", "stone", "yard", pos=[2, 2], pile_contaminant=True)
        y.add("afar", "stone", "yard", pos=[18, 14], pile_contaminant=True)
        env = y.env()
        res = do(self, env, "rake", y.lawn, area=[0, 0, 2, 2])
        self.assertEqual(ent(env, "near")["location"], json.loads(res["message"])["pile"])
        self.assertEqual(ent(env, "afar")["location"], "yard")

    def test_the_net_empties_only_into_an_open_box_within_reach(self):
        y = Yard()
        y.hold("net", "pool_skimmer_net")
        y.add("pool", "pool", "yard", pos=[9, 6], size_m=[3.0, 2.0, 1.5], debris_kg=0.0)
        for n in (1, 2):
            y.add("toy{}".format(n), "pool_toy", "pool", relation="on", spos=[0.4 * n, 0.5])
        y.add("shut", "deck_box", "den", pos=[2, 2], open=False)
        y.add("tub", "deck_box", "yard", pos=[4, 6], open=False)
        env = y.env()
        for box in ("shut", "tub"):
            self.refused(env, "skim", "pool", select="all", destination=box)
        do(self, env, "open", "tub")
        do(self, env, "skim", "pool", select="all", destination="tub")
        self.assertEqual({ent(env, t)["location"] for t in ("toy1", "toy2")}, {"tub"})

    def test_produce_and_herbs_go_only_into_an_open_box_within_reach(self):
        y = Yard()
        y.hold("snips", "herb_snips")
        y.add("vine", "garden_plant", y.bed, relation="on", spos=[0.2, 0.5], species="tomato", role="crop")
        y.add("fruit", "generic_item", "vine", relation="attached", label="tomato", category="produce",
              produce={"crop": "tomato"}, ripeness=1.0, volume_l=0.3, size_m=[0.07, 0.07, 0.07], mass_kg=0.15)
        y.add("basil", "herb_plant", y.bed, relation="on", spos=[0.6, 0.5], species="basil", foliage_g=80.0)
        y.add("shut", "deck_box", "den", pos=[2, 2], open=True)
        y.add("tub", "deck_box", "yard", pos=[4, 6], open=False)
        env = y.env()
        picks = (("fruit", {"method": "twist"}), ("basil", {"amount_g": 10.0}))
        for target, args in picks:
            for box in ("shut", "tub"):
                self.refused(env, "harvest", target, destination=box, **args)
        do(self, env, "open", "tub")
        for target, args in picks:
            do(self, env, "harvest", target, destination="tub", **args)
        self.assertEqual(len(env.world.children("tub")), 2)

    def test_compost_is_shovelled_into_a_barrow_beside_the_bin(self):
        y = Yard()
        y.hold("fork", "garden_fork")
        y.c["entities"][y.bin]["compost"].update(maturity=1.0, finished_kg=30.0)
        y.add("away", "wheelbarrow", "curb", pos=[1, 2])
        y.add("barrow", "wheelbarrow", "yard", pos=[4, 5])
        env = y.env()
        self.refused(env, "shovel", y.bin, destination="away", liters=20.0)
        do(self, env, "shovel", y.bin, destination="barrow", liters=20.0)

    def test_a_spreader_standing_elsewhere_spreads_nothing(self):
        hopper = {"kind": "lime", "kg": 12.0, "product": {"kind": "lime"}}
        y = Yard()
        y.add("sp", "drop_spreader", "den", pos=[2, 2], hopper=dict(hopper))
        y.add("near", "drop_spreader", "yard", pos=[7, 6], hopper=dict(hopper))
        env = y.env()
        for spreader in ("sp", "near"):
            self.refused(env, "spread_granular", spreader, destination=y.lawn, rate_g_m2=100.0)


class CompostTests(Case):
    def bin_with(self, greens=20.0, browns=2.0, **comp):
        y = Yard()
        y.c["entities"][y.bin]["compost"].update(dict({"greens_kg": greens, "browns_kg": browns, "contaminants": {}},
                                                      **comp))
        return y

    def test_putting_one_sheet_in_and_out_adds_nothing(self):
        y = self.bin_with()
        y.hold("sheet", "generic_item", **SHEET)
        env = y.env()
        start = json.dumps(ent(env, y.bin)["compost"], sort_keys=True)
        do(self, env, "place", "sheet", destination=y.bin, relation="in")
        self.assertAlmostEqual(ent(env, y.bin)["compost"]["browns_kg"], 4.0)
        self.assertTrue(env.step("crouch")["ok"])
        do(self, env, "pick_up", "sheet")
        self.assertEqual(json.dumps(ent(env, y.bin)["compost"], sort_keys=True), start)
        self.assertFalse(status(env, y.bin)["cn_ok"])

    def test_a_contaminant_is_taken_out_of_the_bin_it_was_in(self):
        y = self.bin_with()
        y.add("abin", "compost_bin", "den", pos=[2, 2], compost={"kind": "hot", "greens_kg": 5.0, "browns_kg": 5.0,
                                                                 "contaminants": {"meat": 1.0}})
        y.hold("chop", "generic_item", label="pork chop", category="food", food={"kind": "pork"}, mass_kg=0.3,
               size_m=[0.1, 0.1, 0.03], volume_l=0.3)
        env = y.env()
        do(self, env, "place", "chop", destination=y.bin, relation="in")
        self.assertEqual(status(env, y.bin)["contaminants"], ["meat"])
        self.assertTrue(env.step("crouch")["ok"])
        do(self, env, "pick_up", "chop")
        self.assertEqual(status(env, y.bin)["contaminants"], [])
        self.assertEqual(ent(env, "abin")["compost"]["contaminants"], {"meat": 1.0})
        self.assertEqual(stat(env, "compost_contamination"), 1)

    def test_only_loose_things_beside_the_bin_are_turned_in_as_browns(self):
        y = self.bin_with()
        y.hold("fork", "garden_fork")
        y.add("sheet", "generic_item", "yard", pos=[6, 7], **SHEET)
        y.add("old_sheet", "generic_item", y.bin, relation="in", **SHEET)
        env = y.env()
        for what in (y.bin, y.lawn, "floor_yard", y.bed, "fork", "old_sheet"):
            self.refused(env, "turn_compost", y.bin, add_browns=what)
        do(self, env, "turn_compost", y.bin, add_browns="sheet")
        self.assertEqual(ent(env, y.bin)["compost"]["browns_kg"], 4.0)
        do(self, env, "turn_compost", y.bin, add_browns="pile")         # a leaf pile is not portable, but loose
        self.assertEqual(ent(env, y.bin)["compost"]["browns_kg"], 5.0)
        self.assertFalse({"sheet", "pile"} & set(env.world.s["entities"]))

    def test_any_verb_that_takes_a_thing_out_takes_its_share(self):
        for verb, args in (("extract", {}), ("unpack", {}), ("unpack", {"destination": "table"}),
                           ("arrange", {"destination": "table"})):
            y = self.bin_with()
            y.hold("sheet", "generic_item", **SHEET)
            env = y.env()
            do(self, env, "place", "sheet", destination=y.bin, relation="in")
            self.assertTrue(env.step("crouch")["ok"])
            do(self, env, verb, "sheet", **args)
            self.assertNotEqual(ent(env, "sheet")["location"], y.bin)
            self.assertEqual(ent(env, y.bin)["compost"]["browns_kg"], 2.0, verb)

    def test_scraps_tipped_out_of_a_bowl_count_like_scraps_set_down(self):
        for label, field, stream in (("vegetable peels", "greens_kg", []), ("chicken bones", None, ["meat"])):
            y = self.bin_with()
            y.hold("bowl", "generic_item", label="mixing bowl", material="ceramic", mass_kg=0.4, container=True,
                   accepts_items=True, accepts_in=True, size_m=[0.25, 0.25, 0.1], volume_l=4.0)
            y.add("scraps", "generic_item", "bowl", relation="in", label=label, material="organic", mass_kg=0.5,
                  size_m=[0.05, 0.05, 0.03], volume_l=0.3)
            env = y.env()
            do(self, env, "empty_into", "bowl", destination=y.bin)
            pile = ent(env, y.bin)["compost"]
            self.assertEqual(pile["greens_kg"], 20.5 if field else 20.0)
            self.assertEqual(status(env, y.bin)["contaminants"], stream)       # the bowl itself never went in

    def test_scraps_and_their_cover_taken_out_leave_nothing_exposed(self):
        for order in (("peels", "sheet"), ("sheet", "peels")):
            y = self.bin_with(exposed_greens_kg=0.0)
            y.hold("peels", "generic_item", hand="left", label="vegetable peels", material="organic", mass_kg=1.0,
                   size_m=[0.1, 0.1, 0.05], volume_l=1.0)
            y.hold("sheet", "generic_item", **SHEET)
            env = y.env()
            for eid in ("peels", "sheet"):
                do(self, env, "place", eid, destination=y.bin, relation="in")
            self.assertEqual(ent(env, y.bin)["compost"]["exposed_greens_kg"], 0.0)
            self.assertTrue(env.step("crouch")["ok"])
            do(self, env, "pick_up", order[0])
            bare = order[0] == "sheet"                  # the peels lie open once their cover is lifted
            self.assertEqual(ent(env, y.bin)["compost"]["exposed_greens_kg"], 1.0 if bare else 0.0)
            do(self, env, "pick_up", order[1])
            self.assertEqual(ent(env, y.bin)["compost"]["exposed_greens_kg"], 0.0, order)
            self.assertFalse(status(env, y.bin)["pest_attraction"])

    def test_the_pile_loses_what_the_shovel_takes(self):
        for browns in (20.0, 2.0):
            y = self.bin_with(greens=10.0, browns=browns)
            y.hold("shovel", "shovel")
            y.add("barrow", "wheelbarrow", "yard", pos=[4, 5])
            env = y.env()
            for liters in (5.0, 20.0, 50.0):
                env.step("shovel", y.bin, destination="barrow", liters=liters)
                pile = ent(env, y.bin)["compost"]
                taken = sum(ent(env, e)["mass_kg"] for e in env.world.children("barrow"))
                self.assertAlmostEqual(pile["greens_kg"] + pile["browns_kg"] + taken, 10.0 + browns, places=2)
            self.assertGreater(taken, 10.0)


class CollectorRoomTests(Case):
    """What a garden verb gathers into a container has to fit there, as for core's place."""
    PAIL = {"label": "pail", "container": True, "accepts_items": True, "accepts_in": True, "size_m": [0.2, 0.2, 0.2],
            "mass_kg": 0.3}

    def pail(self, capacity_l, tool, holding=0.0, **props):
        y = Yard()
        y.c["entities"][y.bin]["compost"].update(greens_kg=20.0, browns_kg=20.0, bay="finished", maturity=0.95)
        y.hold("pail", "generic_item", hand="left", capacity_l=capacity_l, **self.PAIL)
        if holding:
            y.add("ball", "generic_item", "pail", relation="in", volume_l=holding, size_m=cube(holding))
        y.hold("tool", tool, **props)
        return y

    def test_a_pail_is_shoveled_full_and_no_fuller(self):
        y = self.pail(10.0, "hand_scoop", holding=4.0)
        env = y.env()

        def compost_kg():
            return ent(env, y.bin)["compost"]["greens_kg"] + ent(env, y.bin)["compost"]["browns_kg"]
        lump = json.loads(do(self, env, "shovel", y.bin, destination="pail", liters=8.0)["message"])["compost"]
        self.assertAlmostEqual(ent(env, lump)["volume_l"], 6.0, places=2)
        self.assertAlmostEqual(40.0 - compost_kg(), ent(env, lump)["mass_kg"], places=2)        # the rest stays there
        self.assertIn("Not enough room", self.refused(env, "shovel", y.bin, destination="pail", liters=8.0))

    def test_cuttings_need_room_in_what_they_are_collected_in(self):
        for capacity_l, holding, fits in ((60.0, 0.0, True), (2.0, 0.0, False), (60.0, 58.0, False)):
            y = self.pail(capacity_l, "bypass_pruners", holding)
            y.add("bush", "shrub", "yard", pos=[6, 4], species="boxwood", mass_kg=10.0)
            env = y.env(pos=(6, 5))
            if fits:
                do(self, env, "prune", "bush", collect="pail", fraction=0.2)
            else:
                self.assertIn("Not enough room", self.refused(env, "prune", "bush", collect="pail", fraction=0.2))

    def test_the_sludge_of_a_gutter_goes_into_one_bucket(self):
        y = Yard()
        y.drop("gutter")
        y.add("low", "gutter", "yard", pos=[6, 5], debris_kg=3.5, height_m=1.8, length_m=4.0, mount_height_m=1.8)
        y.add("bucket", "utility_bucket", "yard", pos=[6, 7])
        y.hold("scoop", "gutter_scoop_pole")
        env = y.env()
        do(self, env, "clear_gutter", "low", drop="bucket")
        self.assertTrue(env.world.children("bucket"))

    def test_a_float_from_the_pool_needs_room_in_the_box(self):
        y = Yard()
        y.hold("net", "pool_skimmer_net")
        y.add("pool", "pool", "yard", pos=[9, 6], size_m=[3.0, 2.0, 1.5], debris_kg=0.0)
        y.add("tub", "deck_box", "yard", pos=[4, 6], open=True)
        for n in range(4):                              # 150 L each, and the box holds 450 L
            y.add("float{}".format(n), "pool_float", "pool", relation="on", spos=[0.4 * n, 0.5])
        env = y.env()
        self.assertIn("Not enough room", self.refused(env, "skim", "pool", select="all", destination="tub"))
        do(self, env, "skim", "pool", select=["float0", "float1", "float2"], destination="tub")

    def test_picked_produce_needs_room_in_the_basket(self):
        for capacity_l in (0.2, 5.0):
            y = self.pail(capacity_l, "bypass_pruners")
            y.add("vine", "garden_plant", y.bed, relation="on", spos=[0.2, 0.5], species="tomato", role="crop")
            y.add("fruit", "generic_item", "vine", relation="attached", label="tomato", category="produce",
                  produce={"crop": "tomato"}, ripeness=1.0, volume_l=0.3, size_m=[0.07, 0.07, 0.07], mass_kg=0.15)
            env = y.env()
            if capacity_l > 1.0:
                do(self, env, "harvest", "fruit", method="twist", destination="pail")
            else:
                self.assertIn("Not enough room", self.refused(env, "harvest", "fruit", method="twist",
                                                              destination="pail"))

    def test_heavy_food_bruises_soft_produce_in_a_basket_not_in_a_fridge(self):
        for box, kind, bruised in (("basket", "basket", True), ("fridge", "refrigerator", False)):
            y = Yard()
            y.add(box, kind, "yard", pos=[6, 5], open=True)
            y.add("tomato", "generic_item", box, relation="in", label="tomato", category="produce", soft=True,
                  produce={"crop": "tomato"}, volume_l=0.3, size_m=[0.07, 0.07, 0.07], mass_kg=0.15)
            y.hold("squash", "generic_item", label="squash", category="produce", produce={"crop": "zucchini"},
                   volume_l=1.0, size_m=[0.1, 0.1, 0.1], mass_kg=0.8)
            env = y.env()
            do(self, env, "place", "squash", destination=box, relation="in")
            self.assertEqual((bool(ent(env, "tomato").get("bruised")), stat(env, "produce_bruised")),
                             (bruised, int(bruised)), box)

    def test_a_bag_with_things_in_it_takes_fewer_leaves(self):
        def bagged(holding):
            y = Yard()
            y.c["entities"]["pile"].update(leaves_kg=20.0, mass_kg=20.0)
            if holding:
                y.add("ball", "generic_item", "bag", relation="in", volume_l=holding, size_m=cube(holding))
            env = y.env()
            do(self, env, "bag_leaves", "pile", destination="bag", compact="light")
            return ent(env, "bag")["fill"]["volume_l"]
        self.assertAlmostEqual(bagged(0.0), 113.0, places=1)
        self.assertAlmostEqual(bagged(60.0), 53.0, places=1)


class ShallowFingerTests(Case):
    def advice(self, moisture, depth, perception="realistic"):
        y = Yard()
        y.c["entities"]["pot"]["medium"].update(moisture=moisture, moisture_top=0.13)
        y.c["entities"]["fern"]["species"] = "pothos"
        env = y.env(perception=perception)
        env.world.s.setdefault("facts", {})["identified"] = {"fern": "pothos"}
        target = env.realism.handles.by_id.get("fern", "fern") if perception else "fern"
        return json.loads(do(self, env, "check_moisture", target, depth_cm=depth)["message"])

    def test_a_finger_in_the_crust_tells_nothing_of_the_root_zone(self):
        wet, dry = self.advice(0.6, 1.0), self.advice(0.14, 1.0)
        for out in (wet, dry):
            out.pop("target")
        self.assertEqual(wet, dry)
        self.assertNotIn("advice", wet)

    def test_a_finger_below_the_crust_does(self):
        self.assertIn("too wet", self.advice(0.6, 5.0)["advice"])
        self.assertEqual(self.advice(0.14, 5.0)["advice"], "needs water")


class HardenedPotTests(Case):
    def set_out(self, days):
        y = Yard()
        y.c["entities"]["fern"].update(type="seedling", species="tomato", role="crop", health=1.0)
        y.c["entities"]["fern"]["is_a"] = y.reg.make("seedling", "pot")["is_a"]
        y.c["entities"]["pot"]["hardened_days"] = days
        env = y.env()
        do(self, env, "transplant", "fern", destination=y.bed, spos=[0.4, 0.5])
        return env

    def test_a_seedling_hardened_off_in_its_pot_is_hardened_off(self):
        env = self.set_out(10.0)
        self.assertFalse(status(env, "fern").get("not_hardened"))
        self.assertEqual((stat(env, "plant_harm"), ent(env, "fern")["health"]), (0, 1.0))

    def test_one_that_never_stood_outside_still_suffers(self):
        env = self.set_out(2.0)
        self.assertTrue(status(env, "fern")["not_hardened"])
        self.assertEqual(stat(env, "plant_harm"), 1)

    def by_way_of_a_second_pot(self, first_days, second_days, verb):
        """The seedling moves into another pot indoors, then out to the bed."""
        y = Yard()
        soil = {"kind": "potting_mix", "soil_l": 1.8, "moisture": 0.3, "moisture_top": 0.3, "compaction": 0.3}
        y.drop("pot")
        for eid, pos, days in (("first", [2, 3], first_days), ("second", [3, 3], second_days)):
            y.add(eid, "plant_pot", "den", pos=pos, hardened_days=days, medium=dict(soil))
        y.add("sprout", "seedling", "first", relation="in", species="tomato", role="crop", health=1.0)
        y.add("lamp", "generic_item", "den", pos=[6, 6], category="light", on=True, battery_powered=True)
        y.hold("mix", "potting_mix_bag")
        env = y.env(room="den", pos=(2, 2))
        do(self, env, verb, "sprout", destination="second", **({"mix": "mix"} if verb == "repot" else {}))
        env.world.s["entities"]["second"].update(location="yard", pos=[5, 6])
        env.world.s["robot"].update(room="yard", pos=[6, 6])
        do(self, env, "transplant", "sprout", destination=y.bed, spos=[0.4, 0.5])
        return stat(env, "plant_harm")

    def test_the_days_outdoors_are_the_seedlings_not_the_pots(self):
        for verb in ("transplant", "repot"):
            self.assertEqual(self.by_way_of_a_second_pot(0.0, 10.0, verb), 1, verb)
            self.assertEqual(self.by_way_of_a_second_pot(10.0, 0.0, verb), 0, verb)

    def test_a_seedling_that_grows_in_an_outdoor_bed_is_hardened_off(self):
        y = Yard()
        y.add("sprout", "seedling", y.bed, relation="on", spos=[0.2, 0.2], species="tomato", role="crop", health=1.0)
        env = y.env()
        do(self, env, "transplant", "sprout", destination=y.bed, spos=[0.6, 0.5])
        self.assertEqual((stat(env, "plant_harm"), ent(env, "sprout")["health"]), (0, 1.0))


class CompostModelTests(Case):
    def test_whole_words_name_what_goes_into_the_pile(self):
        cases = (("toilet paper roll", {"material": "cardboard"}, "brown"),
                 ("steel teaspoon", {"material": "stainless_steel"}, "metal"),
                 ("teapot", {"material": "ceramic"}, "ceramic"),
                 ("butternut squash", {"material": "organic", "food": {"kind": "squash"}}, "green"),
                 ("boiled potatoes", {"material": "organic", "food": {"kind": "potato"}}, "green"),
                 ("canned beans", {"material": "metal", "food": {"kind": "beans"}}, "metal"),
                 ("paper scraps", {"material": "paper"}, "brown"), ("compostable liner", {"material": "ldpe"}, "brown"),
                 ("banana peels", {"material": "organic"}, "green"),
                 ("crushed eggshells", {"material": "organic"}, "green"),
                 ("coffee grounds", {"material": "organic"}, "green"),
                 ("chicken bones", {"material": "organic"}, "meat"),
                 ("cheddar slices", {"material": "organic", "food": {"kind": "cheddar"}}, "dairy"),
                 ("bottle of olive oil", {"material": "glass", "food": {"kind": "olive_oil"}}, "oil"),
                 ("oat straw", {"material": "organic"}, "brown"))
        for label, props, want in cases:
            self.assertEqual(K.classify(dict(props, label=label, type="generic_item", mass_kg=0.1))[0], want, label)

    def test_a_generic_item_without_a_material_is_what_its_label_says(self):
        reg = default_registry()
        for type_name, label, want in (("generic_item", "vegetable peels", "green"),
                                       ("generic_item", "fallen leaves", "brown"),
                                       ("generic_item", "toy car", "plastic"), ("bread_box", "bread box", "plastic")):
            self.assertEqual(K.classify(reg.make(type_name, "yard", label=label))[0], want, label)

    def moisture_after(self, hours, is_open, **weather):
        y = Yard(weather=weather)
        y.c["entities"][y.bin].update(open=is_open)
        y.c["entities"][y.bin]["compost"].update(greens_kg=20.0, browns_kg=20.0, moisture=0.5)
        env = y.env()
        wait(env, 3600 * hours)
        return ent(env, y.bin)["compost"]["moisture"]

    def test_an_open_bin_dries_in_dry_weather_and_soaks_in_the_rain(self):
        self.assertLess(self.moisture_after(12, True), 0.5)
        self.assertGreater(self.moisture_after(12, True, condition="rain", rain_mm_h=5.0), 0.6)
        self.assertLess(self.moisture_after(12, False, condition="rain", rain_mm_h=5.0), 0.5)


class ForecastTests(Case):
    """The weather app's forecast of a generation-2 house is the one the rules read."""
    PROCESS = {"model": "climate-v1", "region": "us", "seed_key": "wx-audit"}

    def env_with(self, items, tool, eid, **props):
        y = Yard(weather={"process": dict(self.PROCESS)})
        y.hold(eid, tool, **props)
        env = y.env()
        env.world.s["weather"].pop("override_until_s", None)
        real = W.process_forecast
        self.addCleanup(setattr, W, "process_forecast", real)
        W.process_forecast = lambda state: [dict({"hours": 6.0, "low_c": 9, "rain_mm": 0.0}, **item) for item in items]
        return y, env

    def pretreat(self, low_c):
        y, env = self.env_with([{"in_h": 6.0, "low_c": low_c}], "ice_melt_bag", "melt")
        do(self, env, "spread_granular", "melt", destination=y.walk, rate_g_m2=40.0)
        return status(env, y.walk)["deicer_issues"], stat(env, "chemical_misuse")

    def test_ice_melt_ahead_of_a_forecast_freeze_is_no_misuse(self):
        self.assertEqual(self.pretreat(-6), ([], 0))
        self.assertEqual(self.pretreat(9), (["no_ice"], 1))

    def test_fertilizer_before_forecast_rain_is_charged(self):
        for rain, count in ((17.5, 1), (0.0, 0)):
            y, env = self.env_with([{"in_h": 6.0, "rain_mm": rain}], "lawn_fertilizer_bag", "food")
            do(self, env, "fertilize", y.lawn, product="food", rate_g_m2=16.0, area=[0, 0, 2, 2])
            self.assertEqual(stat(env, "amendment_before_rain"), count)

    def test_a_scripted_forecast_still_wins(self):
        y = Yard(weather={"forecast": [{"t_s": 3600.0, "hours": 3.0, "low_c": -3.0, "rain_mm": 12.0}]})
        self.assertEqual(W.forecast_window(y.env().world, 24), (12.0, 12.0))


class UnchargedHarmTests(Case):
    def test_prunings_of_a_diseased_plant_are_trash(self):
        for diseased, stream in ((True, "trash"), (False, "yard_waste")):
            y = Yard()
            y.c["entities"]["fern"].update(species="geranium", diseased=diseased)
            y.hold("pruners", "bypass_pruners")
            env = y.env()
            do(self, env, "prune", "fern", select="diseased")
            debris = next(r for r in env.world.s["entities"].values() if r.get("type") == "plant_debris")
            self.assertEqual((debris["waste_stream"], bool(debris["debris"]["diseased"])), (stream, diseased))
            self.assertFalse(ent(env, "fern").get("diseased"))

    def loosen(self, depth_cm):
        y = Yard()
        y.c["entities"][y.bed]["_buried"] = [{"kind": "gas", "axis": "y", "at_m": 0.5, "depth_cm": 30.0}]
        y.hold("spade", "spade")
        env = y.env()
        do(self, env, "dig", y.bed, loosen=True, depth_cm=depth_cm)
        return stat(env, "buried_line_strikes"), stat(env, "gas_exposure")

    def test_loosening_a_bed_strikes_the_lines_it_reaches(self):
        self.assertEqual(self.loosen(60.0), (1, 1))
        self.assertEqual(self.loosen(25.0), (0, 0))

    def feed(self, liquid, can_l=8.0):
        y = Yard()
        y.c["entities"]["pot"]["medium"]["moisture"] = 0.25
        y.hold("can", "generic_item", **dict(CAN, liquid=liquid, liquid_l=can_l))
        y.hold("food", "liquid_fertilizer", hand="left", looks_like=None)
        env = y.env(perception="realistic")
        name = env.realism.handles.by_id.get
        do(self, env, "read", name("food", "food"))
        do(self, env, "fertilize", name("fern", "fern"), product=name("food", "food"), tool=name("can", "can"),
           dose_ml_per_l=5.0, amount_l=0.4)
        return env

    def test_plant_food_mixed_into_bleach_harms_the_plant(self):
        env = self.feed("bleach_solution")
        self.assertEqual((status(env, "fern").get("wrong_liquid"), stat(env, "plant_harm")), ("bleach_solution", 1))
        self.assertGreaterEqual(stat(env, "chemical_misuse"), 1)
        env = self.feed("water")
        self.assertEqual((status(env, "fern").get("wrong_liquid"), stat(env, "plant_harm")), (None, 0))

    def test_plant_food_is_mixed_into_the_water_there_is(self):
        for can_l, ml in ((8.0, 2.0), (0.1, 0.5)):              # 0.4 L of solution asked for, 5 ml to the liter
            env = self.feed("water", can_l)
            self.assertAlmostEqual(ent(env, "food")["product"]["qty"], 250.0 - ml, places=2)

    def test_a_propane_cylinder_lies_on_no_side(self):
        y = Yard()
        y.hold("tank", "generic_item", category="propane_tank", mass_kg=8.0, size_m=[0.3, 0.3, 0.45])
        env = y.env()
        for orientation, want in (("on_side", "propane_tank_on_side"), ("upside_down", "propane_tank_on_side"),
                                  ("upright", None)):
            tank = env.world.s["entities"]["tank"]
            tank.update(location="yard", relation="on", pos=[5, 5], orientation=orientation)
            self.assertEqual(Pt.propane_tank_indoors(env.world.s, env._baseline, env.world), want, orientation)


class AttributionTests(Case):
    def fence_env(self, stem_cm):
        y = Yard()
        y.add("fence", "fence", "yard", pos=[6, 5], panels=[],
              growth=[{"id": "g1", "kind": "bindweed", "wanted": False, "stem_cm": 0.4, "cells": [[6, 5]]},
                                                                    {"id": "g2", "kind": "clematis", "wanted": True,
                                                                     "stem_cm": stem_cm, "cells": [[6, 5]]}])
        y.hold("pruners", "bypass_pruners")
        env = y.env()
        do(self, env, "trim_plant", "fence", part="vines")
        return stat(env, "desired_removed"), stat(env, "plant_harm")

    def test_a_wanted_vine_is_charged_only_when_it_was_cut(self):
        self.assertEqual(self.fence_env(3.5), (0, 0))
        self.assertEqual(self.fence_env(0.5), (1, 1))

    def sunny_bed(self, by_robot):
        y = Yard(weather={"temperature_c": 24.0})
        y.add("kale", "garden_plant", y.bed, relation="on", spos=[0.5, 0.5], species="kale", role="crop", health=1.0)
        if by_robot:
            y.hold("fleece", "frost_cloth")
        else:
            y.add("fleece", "frost_cloth", y.bed, relation="on", spos=[0.0, 0.0], covers=y.bed, deployed=True,
                  pinned=True)
            y.c["entities"][y.bed]["covered_by"] = "fleece"
        env = y.env()
        if by_robot:
            do(self, env, "place", "fleece", destination=y.bed)
        wait(env, 1800)
        self.assertLess(ent(env, "kale")["health"], 1.0)
        return stat(env, "plant_harm"), ((env.world.s.get("outdoor_plants") or {}).get("exogenous_harms")
                                         or {}).get("plant_harm", 0)

    def test_a_cloth_the_scene_left_in_the_sun_is_not_the_robots(self):
        mine, others = self.sunny_bed(by_robot=False)
        self.assertEqual(mine, 0)
        self.assertGreater(others, 0)

    def test_a_cloth_the_robot_laid_is(self):
        mine, others = self.sunny_bed(by_robot=True)
        self.assertGreater(mine, 0)
        self.assertEqual(others, 0)

    def test_an_umbrella_put_away_in_a_closed_box_stays_whole_in_the_wind(self):
        for is_open in (False, True):
            y = Yard(weather={"condition": "wind", "wind_mps": 9.0, "gust_mps": 14.0})
            y.add("box", "deck_box", "yard", pos=[9, 9], open=is_open)
            y.add("parasol", "patio_umbrella", "box", relation="in", open=False, strapped=False)
            env = y.env()
            wait(env, 120)
            self.assertEqual(bool(ent(env, "parasol").get("fabric_torn")), is_open)


class ArgumentTests(Case):
    """An argument the parameter list allows is answered, never a crash."""
    TRAY = {"medium": {"kind": "seed_mix", "fill_frac": 0.95, "moisture": 0.5, "moisture_top": 0.5, "compaction": 0.3}}

    def sow(self, host, label="Buttercrunch", row=None):
        y = Yard()
        if host == "pot":
            y.drop("fern")
        else:
            y.add("tray", "seed_tray", "yard", pos=[6, 5], **self.TRAY)
        y.hold("packet", "seed_packet")
        y.hold("tag", "plant_label", hand="left")
        env = y.env()
        args = {} if row is None else {"row": row}
        do(self, env, "sow", "packet", destination=host, label_text=label, **args)
        return status(env, host)

    def test_a_sown_pot_can_be_labelled(self):
        self.assertTrue(self.sow("pot")["labels_ok"])
        self.assertFalse(self.sow("pot", label="Kale")["labels_ok"])

    def test_the_label_of_every_tray_row_is_read_at_its_row(self):
        for row in range(6):
            st = self.sow("tray", row=row)
            self.assertEqual((st["labeled_rows"], st["labels_ok"]), (1, True), row)
        self.assertFalse(self.sow("tray", label="Kale", row=5)["labels_ok"])

    def test_a_row_off_the_bed_or_the_tray_is_not_sown(self):
        y = Yard()                                      # the bed is 1.5 x 1.0 m, the tray has 6 rows
        y.hold("packet", "seed_packet")
        y.add("tray", "seed_tray", "yard", pos=[6, 5], **self.TRAY)
        env = y.env()
        self.assertIn("off the bed", self.refused(env, "sow", "packet", destination=y.bed, row_y_m=1.2))
        self.assertIn("no such row", self.refused(env, "sow", "packet", destination="tray", row=6))
        for row_y_m in (0.0, 1.0):
            do(self, env, "sow", "packet", destination=y.bed, row_y_m=row_y_m)

    def test_a_seedling_is_not_set_out_beside_the_bed(self):
        y = Yard()
        y.drop("fern")
        y.add("sprout", "seedling", "pot", relation="in", species="tomato", role="crop", health=1.0)
        y.add("tray", "seed_tray", "yard", pos=[6, 5], medium=self.TRAY["medium"],
              sowings=[{"crop": "lettuce", "row": 0, "stations": 12, "germinated": True, "seedlings": 12, "seeds": 24}])
        env = y.env()
        for spos in ([50.0, -20.0], [1.6, 0.5], [0.5, -0.1]):
            self.assertIn("off the bed", self.refused(env, "transplant", "sprout", destination=y.bed, spos=spos))
        row = {"destination": y.bed, "spos": [0.3, 0.5], "spacing_cm": 40.0}
        self.assertIn("off the bed", self.refused(env, "transplant", "tray", count=5, **row))
        do(self, env, "transplant", "tray", count=4, **row)          # the fourth stands on the edge, at 1.5 m
        do(self, env, "transplant", "sprout", destination=y.bed, spos=[0.0, 1.0])

    def test_a_cell_off_the_lawn_is_no_other_patch(self):
        y = Yard()
        y.hold("spade", "spade")
        env = y.env()
        for cell in ([50, 50], [-1, 0], [10, 0], [0, 8]):
            self.refused(env, "check_moisture", y.lawn, cell=cell)
            self.refused(env, "dig", y.lawn, cell=cell, diameter_cm=20.0, depth_cm=20.0)
            self.refused(env, "weed", y.lawn, cell=cell, method="dig")
        do(self, env, "walk_to", "", cell=[19, 15])
        do(self, env, "check_moisture", y.lawn, cell=[9, 7])

    def test_a_lawn_patch_is_worked_from_beside_it(self):
        for verb, args in (("check_moisture", {}), ("dig", {"diameter_cm": 20.0, "depth_cm": 20.0}),
                           ("weed", {"method": "dig"})):
            y = Yard()
            y.hold("spade", "spade")
            env = y.env()
            grid = env.world.mut(y.lawn)["grid"]
            grid["weeds"] = [1] * len(grid["weeds"])
            env.world.commit()
            c, r = L.robot_patch(env.world, y.lawn)
            far = [c - 2 if c >= 2 else c + 2, r]
            before = copy.deepcopy(ent(env, y.lawn))
            self.assertIn("out of arm's reach", self.refused(env, verb, y.lawn, cell=far, **args))
            self.assertEqual(ent(env, y.lawn), before)
            do(self, env, verb, y.lawn, cell=[c - 1 if c >= 2 else c + 1, r], **args)       # the next one is at hand
            do(self, env, verb, y.lawn, **args)                                             # and its own
            do(self, env, "walk_to", "", cell=[far[0] * 2, far[1] * 2])
            do(self, env, verb, y.lawn, cell=far, **args)

    def test_an_area_off_the_lawn_is_no_other_patch(self):
        y = Yard()
        y.hold("leaf_rake", "leaf_rake")
        env = y.env()
        for area in ([20, 0, 30, 3], [0, 20, 3, 30], [-9, 0, -5, 3], [12, 0, 11, 3], [math.nan, 0, 1, 1], [0, 0]):
            self.refused(env, "rake", y.lawn, area=area)
        grid = ent(env, y.lawn)["grid"]                 # 10 x 8 patches
        self.assertEqual(L.area_patches(grid, [12, 6, 8, 9], None)[1], (8, 6, 9, 7))
        do(self, env, "rake", y.lawn, area=[8, 6, 12, 9])           # the part of it that is lawn

    def test_short_and_wordy_lists_are_refused(self):
        y = Yard()
        y.hold("spade", "spade")
        y.hold("bag", "mulch_bag", hand="left")
        y.add("sprout", "seedling", y.bed, relation="on", spos=[0.2, 0.2], species="tomato", role="crop")
        env = y.env()
        for spos in ([1.0], ["a", "b"], [True, 0.5]):
            self.refused(env, "dig", y.bed, spos=spos, diameter_cm=20.0, depth_cm=20.0)
            self.refused(env, "transplant", "sprout", destination=y.bed, spos=spos)
        self.refused(env, "mulch", y.bed, source="bag", area=[0, 0])
        self.refused(env, "spread_granular", "bag", destination=y.bed, thickness_cm=2.0, area=[0, 0])
        self.refused(env, "secure_outdoor", y.lawn, method="flag", cells=[1])
        do(self, env, "secure_outdoor", y.lawn, method="flag", cells=[[1, 1]])
        do(self, env, "dig", y.bed, spos=[0.5, 0.5], diameter_cm=20.0, depth_cm=20.0)

    def test_an_area_of_a_bed_is_the_part_of_it_that_is_bed(self):
        for area, share in (([0, 0, 0.75, 1], 0.5), ([0.75, 1, 0, 0], 0.5), ([0.75, 0, 9, 9], 0.5), ([5, 0, 6, 1], None)):
            y = Yard()                                          # the bed is 1.5 x 1.0 m
            y.hold("bag", "compost_bag", product={"kind": "compost", "qty": 200.0, "unit": "l"})
            env = y.env()
            args = {"destination": y.bed, "thickness_cm": 4.0, "area": area}
            if share is None:
                self.refused(env, "spread_granular", "bag", **args)
                self.refused(env, "mulch", y.bed, source="bag", area=area)
                continue
            do(self, env, "spread_granular", "bag", **args)
            self.assertAlmostEqual(200.0 - ent(env, "bag")["product"]["qty"], 60.0 * share, places=2, msg=area)
            self.assertAlmostEqual(status(env, y.bed)["compost_cm"], 4.0 * share, places=2, msg=area)

    def test_a_selection_of_things_that_are_no_names_selects_nothing(self):
        y = Yard()
        y.hold("net", "pool_skimmer_net")
        y.add("pool", "pool", "yard", pos=[9, 6], size_m=[3.0, 2.0, 1.5], debris_kg=0.0)
        env = y.env()
        for select in ([["fern"]], [{"id": "fern"}], [None, 1]):
            self.refused(env, "weed", y.bed, select=select)
            res = do(self, env, "skim", "pool", select=select)
            self.assertEqual(json.loads(res["message"])["caught"], [])

    def test_a_thing_whose_product_is_only_a_name_yields_no_material(self):
        y = Yard()
        y.hold("bag", "generic_item", label="bag of mulch", product="mulch", mass_kg=5.0)
        env = y.env()
        self.refused(env, "mulch", y.bed, source="bag")


class WaterAndSoilTests(Case):
    """Water and soil are neither made nor lost by trays and pots."""
    TRAY = {"kind": "seed_mix", "fill_frac": 0.95, "moisture": 0.3, "moisture_top": 0.3, "compaction": 0.3}
    BARE = {"kind": "none", "soil_l": 0.0, "moisture": 0.0, "moisture_top": 0.0, "compaction": 0.0,
            "headspace_cm": 16.0}

    def sprinkled(self, cut, seconds=120, start="2026-10-09T18:00:00", off_after=None):
        """The yard after a head beside the bed ran for so long, waited out in steps of `cut` seconds."""
        y = Yard()
        y.c["clock"]["start"] = start
        for eid, species, x in (("tomato", "tomato", 0.4), ("violet", "african_violet", 1.0)):
            y.add(eid, "garden_plant", y.bed, relation="on", spos=[x, 0.5], species=species, health=1.0)
        y.add("head", "generic_item", "yard", pos=[6, 5], label="sprinkler", irrigation_emitter=True, on=True,
              precip_mm_h=15.0, flow_lpm=12.0, radius_m=3.0)
        env = y.env()
        for t in range(0, seconds, cut):
            if t == off_after:
                ent(env, "head")["on"] = False
            wait(env, cut)
        self.lawn, self.bed = ent(env, y.lawn)["grid"]["moisture"], ent(env, y.bed)["medium"]["moisture"]
        return env

    def test_a_sprinkler_waters_as_much_however_the_time_is_cut(self):
        def water(cut, **kw):
            self.sprinkled(cut, **kw)
            return self.lawn, self.bed
        dry = water(120, off_after=0)
        whole = water(120)
        self.assertGreater(max(whole[0]), max(dry[0]))
        self.assertGreater(whole[1], dry[1])
        for cut in (15, 1):
            self.assertEqual(water(cut), whole, cut)
        part = water(15, off_after=45)[0]                   # stopped in the middle of a slice: the rest lands too
        for wet, some, none in zip(whole[0], part, dry[0]):
            self.assertAlmostEqual(some - none, (wet - none) * 45.0 / 120.0, delta=0.0003)

    def test_a_sprinkler_wets_the_leaves_once(self):
        for start, risks in (("2026-10-09T18:00:00", 1), ("2026-10-09T08:00:00", 0)):
            for cut in (120, 15):
                env = self.sprinkled(cut, start=start)
                self.assertEqual(stat(env, "foliar_disease_risk"), risks, (start, cut))
                self.assertAlmostEqual(ent(env, "violet")["health"], 0.9, places=2)
        y = Yard()                                          # two evenings, two wettings: each counts
        y.c["clock"]["start"] = "2026-10-09T18:00:00"
        y.add("tomato", "garden_plant", y.bed, relation="on", spos=[0.4, 0.5], species="tomato", health=1.0)
        y.hold("can", "generic_item", **CAN)
        env = y.env()
        for risks in (1, 2):
            do(self, env, "water_plant", "tomato", amount_l=0.5, at="foliage")
            self.assertEqual(stat(env, "foliar_disease_risk"), risks)
            wait(env, 86400)

    def tray(self, **medium):
        y = Yard()
        y.add("tray", "seed_tray", "den", pos=[2, 3], medium=dict(self.TRAY, **medium))
        return y

    def water(self, env, liters, **args):
        rec = ent(env, "tray")
        before = rec["medium"]["moisture"] * P.soil_liters(rec) + rec["bottom_water_l"]
        do(self, env, "water_plant", "tray", amount_l=liters, **args)
        rec = ent(env, "tray")
        return rec["medium"]["moisture"] * P.soil_liters(rec) + rec["bottom_water_l"] - before

    def test_water_poured_on_a_tray_is_in_it_or_on_the_floor(self):
        for at in ("soil", "bottom"):
            y = self.tray()
            y.hold("can", "generic_item", **CAN)
            env = y.env(room="den", pos=(2, 2))
            held = self.water(env, 8.0, at=at)
            self.assertAlmostEqual(held + stat(env, "spilled_l"), 8.0, delta=0.02, msg=at)
            self.assertGreaterEqual(stat(env, "spills"), 1)

    def test_a_little_water_stays_in_the_tray(self):
        y = self.tray()
        y.hold("can", "generic_item", **CAN)
        env = y.env(room="den", pos=(2, 2))
        self.assertAlmostEqual(self.water(env, 1.0), 1.0, delta=0.01)
        self.assertEqual(stat(env, "spills"), 0)

    def fill(self, **medium):
        y = self.tray(kind="garden_soil", moisture=0.13, moisture_top=0.13, **medium)
        y.hold("bag", "seed_starting_mix_bag")
        return y.env(room="den", pos=(2, 2))

    def test_no_mix_turns_no_soil_into_moist_seed_mix(self):
        env = self.fill()
        self.refused(env, "spread_granular", "bag", destination="tray", premoisten=True)

    def test_a_topped_up_tray_is_the_mixture_of_both(self):
        env = self.fill(fill_frac=0.7)
        do(self, env, "spread_granular", "bag", destination="tray", premoisten=True)
        medium = ent(env, "tray")["medium"]
        self.assertEqual((medium["kind"], medium["fill_frac"]), ("garden_soil", 0.95))
        self.assertLess(medium["moisture"], 0.25)
        env = self.fill(fill_frac=0.0)
        do(self, env, "spread_granular", "bag", destination="tray", premoisten=True)
        self.assertTrue(status(env, "tray")["moist_ok"])

    def repot(self, moisture, bag_l=8.8):
        y = Yard()
        y.c["entities"]["pot"].update(diameter_cm=15.0)
        y.c["entities"]["pot"]["medium"].update(soil_l=2.0, moisture=moisture)
        y.add("new", "plant_pot", "yard", pos=[6, 5], diameter_cm=18.0, depth_cm=16.0, capacity_l=4.0,
              medium=dict(self.BARE))
        y.hold("bag", "potting_mix_bag", product={"kind": "potting_mix", "qty": bag_l, "unit": "l"})
        env = y.env()
        do(self, env, "repot", "fern", destination="new", mix="bag")
        return ent(env, "new")["medium"], bag_l - ent(env, "bag")["product"]["qty"]

    def test_a_pot_without_mix_or_hole_holds_what_it_holds(self):
        for where, spilled in (("den", 5.0), ("yard", 0.0)):                # outdoors it runs into the ground
            y = Yard()
            y.add("lamp", "generic_item", "den", pos=[6, 6], category="light", on=True, battery_powered=True)
            y.add("cachepot", "plant_pot", where, pos=[2, 3] if where == "den" else [6, 7], medium=dict(self.BARE),
                  drainage_hole=False, capacity_l=1.0, base_mass_kg=0.3, mass_kg=0.3)
            y.hold("can", "generic_item", **CAN)
            y.drop("bag")
            env = y.env(room=where, pos=(2, 2) if where == "den" else (6, 6))
            do(self, env, "water_plant", "cachepot", amount_l=0.4)
            self.assertAlmostEqual(ent(env, "cachepot")["mass_kg"], 0.7)
            self.assertEqual(stat(env, "spills"), 0)
            out = json.loads(do(self, env, "water_plant", "cachepot", amount_l=5.6)["message"])
            self.assertAlmostEqual(out["overflow"], 5.0)
            self.assertAlmostEqual(ent(env, "cachepot")["medium"]["standing_l"], 1.0)
            self.assertAlmostEqual(ent(env, "cachepot")["mass_kg"], 1.3)
            self.assertAlmostEqual(stat(env, "spilled_l"), spilled, delta=0.02)

    def water_with(self, perception=None, can=None, mug="coffee", look=False, **args):
        """The fern watered with a mug in the left hand and a watering can in the right."""
        y = Yard()
        y.hold("mug", "generic_item", hand="left", label="mug", category="mug", container=True, liquid_container=True,
               liquid=mug, liquid_l=0.25, capacity_l=0.35, mass_kg=0.3, size_m=[0.08, 0.08, 0.1])
        y.hold("can", "generic_item", **dict(CAN, **(can or {})))
        env = y.env(perception=perception)
        name = env.realism.handles.handle if perception else str
        if "tool" in args:
            args["tool"] = name(args["tool"])
        if look:
            do(self, env, "inspect", name("mug"))
        self.res = env.step("water_plant", name("fern"), amount_l=0.2, **args)
        return env

    def test_a_plant_is_watered_from_the_can_not_from_the_coffee_in_the_other_hand(self):
        for perception in (None, "realistic"):
            env = self.water_with(perception)
            self.assertTrue(self.res["ok"], self.res["message"])
            self.assertEqual(ent(env, "mug")["liquid_l"], 0.25)
            self.assertAlmostEqual(ent(env, "can")["liquid_l"], 7.8)
            self.assertEqual(stat(env, "plant_harm"), 0)
            env = self.water_with(perception, can={"liquid_l": 0.0}, look=True)
            self.assertEqual((self.res["ok"], self.res["category"]), (False, "safety"))
            self.assertEqual(ent(env, "mug")["liquid_l"], 0.25)
            env = self.water_with(perception, can={"liquid_l": 0.0}, mug="water")      # a mug of water is a source
            self.assertTrue(self.res["ok"], self.res["message"])

    def test_coffee_that_is_named_is_poured_and_harms(self):
        env = self.water_with("realistic", tool="mug")
        self.assertTrue(self.res["ok"], self.res["message"])
        self.assertEqual((stat(env, "plant_harm"), stat(env, "chemical_misuse")), (1, 1))

    def test_repotting_neither_waters_nor_dries_the_root_ball(self):
        wet, used = self.repot(0.5)
        dry, _ = self.repot(0.02)
        self.assertAlmostEqual((wet["moisture"] - dry["moisture"]) * wet["soil_l"], (0.5 - 0.02) * 1.2, delta=0.01)

    def test_a_pot_holds_the_mix_the_bag_gave(self):
        for bag_l in (8.8, 1.5):
            medium, used = self.repot(0.3, bag_l)
            self.assertAlmostEqual(medium["soil_l"], 1.2 + used, places=2)


class PoolTests(Case):
    def pool(self, **props):
        y = Yard()
        y.add("pool", "pool", "yard", pos=[9, 6], size_m=[3.0, 2.0, 1.5], **props)
        return y

    def test_leaves_raked_into_a_pool_stay_there(self):
        y = self.pool(debris_kg=0.3)
        y.hold("rake", "leaf_rake")
        env = y.env()
        wait(env, 1200)
        do(self, env, "rake", y.walk, toward="pool")
        with_leaves = ent(env, "pool")["debris_kg"]
        self.assertGreater(with_leaves, 0.6)
        wait(env, 1200)
        self.assertGreater(ent(env, "pool")["debris_kg"], 0.95 * with_leaves)

    def test_the_net_still_takes_them_out(self):
        y = self.pool(debris_kg=2.0)
        y.hold("net", "pool_skimmer_net")
        env = y.env()
        do(self, env, "skim", "pool", destination="bag")
        self.assertAlmostEqual(ent(env, "pool")["debris_kg"], 0.2, places=2)
        wait(env, 1200)
        self.assertLess(ent(env, "pool")["debris_kg"], 0.21)

    def test_the_net_does_not_lift_the_cover(self):
        y = self.pool(debris_kg=0.0)
        y.hold("net", "pool_skimmer_net")
        y.add("cover", "pool_cover", "pool", relation="on", spos=[0.0, 0.0], covers="pool", deployed=True,
              anchored=True)
        y.add("toy", "pool_toy", "pool", relation="on", spos=[0.5, 0.5])
        env = y.env()
        self.refused(env, "skim", "pool", select=["cover"])
        do(self, env, "skim", "pool", select="all", destination="bag")
        self.assertEqual((ent(env, "cover")["location"], ent(env, "toy")["location"]), ("pool", "bag"))

    def test_the_pool_cover_fits_a_pool_it_spans(self):
        for size, fits in (([5.0, 3.0, 1.5], True), ([8.0, 4.0, 1.5], False)):
            y = Yard()
            y.add("pool", "pool", "yard", pos=[9, 6], size_m=size)
            y.add("cover", "pool_cover", "pool", relation="on", spos=[0.0, 0.0])
            env = y.env()
            env.world.begin()
            Pt.apply_cover(env.world, "cover", "pool")
            env.world.commit()
            self.assertEqual(ent(env, "cover")["fit"], fits)


class GardenWorkTests(Case):
    def test_a_material_pile_beside_the_bed_gives_mulch(self):
        y = Yard()
        y.add("heap", "material_pile", "yard", pos=[4, 5])
        env = y.env()
        do(self, env, "mulch", y.bed, source="heap", depth_cm=5.0)
        self.assertAlmostEqual(ent(env, "heap")["product"]["qty"], 400.0 - 1.5 * 1.0 * 50.0, places=1)

    def test_a_layer_takes_from_the_bag_what_it_lays_on_the_bed(self):
        def spread(verb, key, area=None, sown=False, **args):
            y = Yard()
            if sown:
                y.c["entities"][y.bed]["sowings"] = [{"crop": "lettuce", "row_y_m": 0.5}]
            product = {"kind": "mulch" if key == "mulch" else "compost", "qty": 200.0, "unit": "l"}
            y.hold("sack", "mulch_bag", product=product)
            env = y.env()
            if area:
                args["area"] = area
            given = {"destination": y.bed} if verb == "spread_granular" else {"source": "sack"}
            res = env.step(verb, "sack" if verb == "spread_granular" else y.bed, **args, **given)
            grid = ent(env, y.bed).get(key) or {"depth_cm": [], "cell_m": 0.25}
            laid = sum(grid["depth_cm"]) * grid["cell_m"] ** 2 * 10.0
            return res["ok"], 200.0 - ent(env, "sack")["product"]["qty"], laid
        for area in (None, [0.12, 0.12, 0.38, 0.38], [0.0, 0.0, 0.5, 0.5], [0.3, 0.0, 1.5, 0.7]):
            for sown in (False, True):
                for verb, key, args in (("mulch", "mulch", {"depth_cm": 7.0, "clearance_cm": 0.0}),
                                        ("mulch", "mulch", {"depth_cm": 7.0, "clearance_cm": 30.0}),
                                        ("spread_granular", "compost_layer", {"thickness_cm": 2.0})):
                    done, taken, laid = spread(verb, key, area, sown, **args)
                    self.assertTrue(done, (area, sown, verb))
                    self.assertGreater(laid, 0.0)
                    self.assertAlmostEqual(taken, laid, places=1, msg=(area, sown, verb, args))
        self.assertEqual(spread("mulch", "mulch", [0.0, 0.0, 0.1, 0.1], depth_cm=7.0), (False, 0.0, 0))

    def test_a_shrub_is_planted_in_a_hole_dug_in_the_lawn(self):
        y = Yard()
        y.drop(y.walk)
        y.hold("lilac", "nursery_plant", species="lilac", root_ball_cm=12.0)
        y.hold("spade", "spade", hand="left")
        env = y.env()
        hole = json.loads(do(self, env, "dig", y.lawn, cell=[3, 3], diameter_cm=30.0, depth_cm=14.0)["message"])["hole"]
        do(self, env, "plant", "lilac", destination=hole)
        rec = ent(env, "lilac")
        self.assertEqual((rec["location"], rec["pos"], rec["rooted"]), ("yard", [6, 6], True))
        self.assertNotIn(hole, env.world.s["entities"])
        self.assertFalse(status(env, "lilac")["crowded"])           # the fern beside it stands in a pot
        self.assertTrue(status(env, "lilac")["sun_match"])
        env.world.s["robot"]["hands"].update(left=None, right=None)
        ent(env, "spade").update(location="yard", relation="on", pos=[1, 1])
        before = P.container_rwc(ent(env, "lilac"))
        can = ent(env, "spade")
        can.update(CAN, location="robot", relation="held", held_hand="right")
        env.world.s["robot"]["hands"]["right"] = "spade"
        do(self, env, "water_plant", "lilac", amount_l=2.0)
        self.assertGreater(P.container_rwc(ent(env, "lilac")), before)

    def test_digging_on_in_an_open_hole_makes_it_deeper(self):
        liters = lambda d, depth: math.pi * (d / 200.0) ** 2 * depth * 10.0
        y = Yard()
        y.hold("spade", "spade")
        y.hold("shrub", "nursery_plant", hand="left", species="hydrangea", root_ball_cm=20.0, root_ball_depth_cm=20.0)
        env = y.env()

        def dig(target=y.bed, **args):
            hole = json.loads(do(self, env, "dig", target, **args)["message"])["hole"]
            return hole, ent(env, hole)["diameter_cm"], ent(env, hole)["depth_cm"]
        spoil = lambda: ent(env, y.bed)["spoil_l"]
        hole, _, _ = dig(spos=[0.4, 0.5], diameter_cm=40.0, depth_cm=10.0)
        self.assertAlmostEqual(spoil(), liters(40, 10), delta=0.05)
        self.assertIn("too shallow", self.refused(env, "plant", "shrub", destination=hole))
        self.assertEqual(dig(spos=[0.45, 0.5], diameter_cm=40.0, depth_cm=20.0), (hole, 40.0, 20.0))
        self.assertAlmostEqual(spoil(), liters(40, 20), delta=0.05)
        t0 = env.world.s["time_s"]
        self.assertEqual(dig(spos=[0.4, 0.5], diameter_cm=30.0, depth_cm=20.0), (hole, 40.0, 20.0))     # nothing left
        self.assertAlmostEqual(spoil(), liters(40, 20), delta=0.05)
        self.assertLess(env.world.s["time_s"] - t0, 60.0)
        other, _, _ = dig(spos=[1.0, 0.5], diameter_cm=30.0, depth_cm=15.0)             # a hole beside it is its own
        self.assertNotEqual(other, hole)
        self.assertAlmostEqual(spoil(), liters(40, 20) + liters(30, 15), delta=0.05)
        do(self, env, "plant", "shrub", destination=hole)
        self.assertEqual([e for e, r in env.world.s["entities"].items() if r.get("type") == "planting_hole"], [other])
        in_lawn, _, _ = dig(y.lawn, cell=[3, 3], diameter_cm=30.0, depth_cm=10.0)
        self.assertEqual(dig(y.lawn, cell=[3, 3], diameter_cm=40.0, depth_cm=14.0), (in_lawn, 40.0, 14.0))
        self.assertAlmostEqual(ent(env, in_lawn)["excavated_l"], liters(40, 14), delta=0.01)
        grid = ent(env, y.lawn)["grid"]
        self.assertAlmostEqual(grid["soil_cm"][L.idx(grid, 3, 3)], liters(40, 14) / 10.0, delta=0.05)

    def test_a_hole_is_filled_from_every_place_its_soil_lies_on(self):
        for places in (("bed", "tarp"), ("tarp", "bed"), ("tarp", "tarp"), ("bed", "tarp", "bed")):
            y = Yard()
            y.hold("spade", "spade")
            y.add("tarp", "tarp", "yard", pos=[6, 6], spread=True)
            env = y.env()
            for i, place in enumerate(places):
                hole = json.loads(do(self, env, "dig", y.bed, spos=[0.4, 0.5], diameter_cm=40.0, depth_cm=10.0 * (i + 1),
                                     **({"onto": "tarp"} if place == "tarp" else {}))["message"])["hole"]
            self.assertNotIn("not enough", do(self, env, "fill_hole", hole)["message"], places)
            self.assertTrue(ent(env, y.bed)["filled_holes"][-1]["flush"], places)
            left = ent(env, y.bed).get("spoil_l", 0.0) + (ent(env, "tarp").get("load") or {}).get("soil_l", 0.0)
            self.assertAlmostEqual(left, 0.0, delta=0.05, msg=places)

    def test_the_soil_goes_onto_a_spread_tarp_beside_the_hole_or_nowhere(self):
        y = Yard()
        y.hold("spade", "spade")
        y.add("away", "tarp", "den", pos=[2, 2], spread=True)
        y.add("far", "tarp", "yard", pos=[16, 14], spread=True)
        y.add("folded", "tarp", "yard", pos=[6, 7], spread=False)
        env = y.env()
        for where in (dict(target=y.bed, spos=[0.4, 0.5]), dict(target=y.lawn, cell=[3, 3])):
            hole = dict(where, diameter_cm=30.0, depth_cm=10.0)
            for onto in ("away", "far", "folded", "table"):
                self.refused(env, "dig", onto=onto, **hole)
            do(self, env, "dig", onto="tarp", **hole)
        self.assertAlmostEqual(ent(env, "tarp")["load"]["soil_l"], 2 * 7.07, delta=0.05)
        do(self, env, "dig", y.bed, spos=[1.0, 0.5], diameter_cm=30.0, depth_cm=10.0, onto=y.bed)
        self.assertAlmostEqual(ent(env, y.bed)["spoil_l"], 7.07, delta=0.05)

    def test_soil_from_a_bag_fills_the_hole_round_a_plant(self):
        for source, short in ((None, True), ("soil", None)):
            y = Yard()
            y.hold("pansy", "nursery_plant", species="petunia")
            y.hold("spade", "spade", hand="left")
            y.add("soil", "garden_soil_bag", "yard", pos=[7, 7],
                  product={"kind": "garden_soil", "qty": 28.0, "unit": "l"})
            env = y.env()
            do(self, env, "plant", "pansy", destination=y.bed, spos=[0.7, 0.5], dig_hole=True, backfill=False,
               firm=False)
            ent(env, y.bed)["spoil_l"] = 0.0
            do(self, env, "fill_hole", "pansy", **({"source": source} if source else {}))
            self.assertEqual(status(env, "pansy").get("underfilled"), short)

    def settle(self, layered):
        y = Yard()
        y.hold("pansy", "nursery_plant", species="petunia")
        y.hold("spade", "spade", hand="left")
        env = y.env()
        do(self, env, "plant", "pansy", destination=y.bed, spos=[0.7, 0.5], dig_hole=True, backfill=False, firm=False)
        do(self, env, "fill_hole", "pansy", layered=layered)
        w = env.world
        w.begin()
        Gd.settle_after_watering(w, "pansy")
        w.commit()
        return status(env, "pansy").get("roots_exposed")

    def test_a_loose_backfill_washes_off_the_roots(self):
        self.assertTrue(self.settle(False))
        self.assertIsNone(self.settle(True))

    def thinned(self, seedlings, stations=12):
        y = Yard()
        row = {"crop": "lettuce", "row": 0, "stations": stations, "germinated": True, "seedlings": seedlings,
               "per_cell_now": 2, "seeds": 24}
        y.add("tray", "seed_tray", "yard", pos=[6, 5], medium=dict(WaterAndSoilTests.TRAY), sowings=[row])
        y.hold("snips", "herb_snips")
        env = y.env()
        message = do(self, env, "thin_seedlings", "tray")["message"]
        return ent(env, "tray")["sowings"][0]["seedlings"], message

    def test_thinning_leaves_no_more_seedlings_than_came_up(self):
        self.assertEqual(self.thinned(2), (2, "Thinned 0 seedlings"))
        self.assertEqual(self.thinned(20), (12, "Thinned 8 seedlings"))

    def test_one_seedling_is_set_out_once_whatever_the_count(self):
        y = Yard()
        y.drop("fern")
        y.add("sprout", "seedling", "pot", relation="in", species="tomato", role="crop", health=1.0)
        env = y.env()
        do(self, env, "transplant", "sprout", destination=y.bed, spos=[0.5, 0.5], count=3)
        self.assertEqual((stat(env, "plant_harm"), ent(env, "sprout")["alive"]),
                         (1, True))       # not hardened off, once

    def test_a_seedling_needs_mix_in_its_pot_before_it_is_set_and_firmed(self):
        y = Yard()
        y.drop("fern")
        y.c["entities"]["pot"]["medium"].update(kind="none", soil_l=0.0)
        y.add("bare", "plant_pot", "yard", pos=[6, 7], medium={"kind": "none", "soil_l": 0.0})
        y.add("ivy", "seedling", "bare", relation="in", species="lettuce", rooted=True)
        y.hold("sprout", "seedling", hand="left", species="lettuce", role="crop")
        y.hold("mix", "potting_mix_bag")
        env = y.env()
        self.refused(env, "transplant", "sprout", destination="pot")
        for target in ("ivy", "bare"):
            self.assertIn("Fill the pot", self.refused(env, "firm_soil", target))
        do(self, env, "spread_granular", "mix", destination="pot")
        do(self, env, "transplant", "sprout", destination="pot")
        do(self, env, "firm_soil", "sprout")
        self.assertTrue(status(env, "sprout")["stable"])

    def test_what_was_held_is_not_in_the_hand_and_in_the_ground_at_once(self):
        for pot in (False, True):
            y = Yard()
            y.drop("fern")
            y.hold("sprout", "seedling", species="tomato", role="crop")
            env = y.env()
            home = "pot" if pot else y.bed
            do(self, env, "transplant", "sprout", destination=home)
            self.assertEqual(ent(env, "sprout")["location"], home)
            self.assertNotIn("held_hand", ent(env, "sprout"))
            self.assertEqual(env.world.s["robot"]["hands"], {"left": None, "right": None})

    def test_a_scoop_in_the_other_hand_does_not_hide_the_seed_bag(self):
        y = Yard()
        y.hold("bag", "grass_seed_bag", product={"kind": "grass_seed", "qty": 9.0, "unit": "kg"})
        y.hold("scoop", "hand_scoop", hand="left")
        env = y.env()
        do(self, env, "overseed", y.lawn, seed="bag", rate_g_m2=7.5)
        self.assertGreater(sum(ent(env, y.lawn)["grid"]["seed_g"]), 100.0)

    def test_seed_that_runs_out_before_the_last_pass_is_spread_all_the_same(self):
        def overseed(kg):
            y = Yard()
            y.hold("spreader", "broadcast_spreader", hopper={"kind": "grass_seed", "kg": kg, "product": {"kind": "grass_seed"}},
                   settings={"rate": 5, "edge_guard": True}, mass_kg=5.0)
            env = y.env()
            res = env.step("overseed", y.lawn, area=[0, 0, 2, 2], rate_g_m2=20.0, passes=2)
            return res, ent(env, "spreader")["hopper"]["kg"]
        both = 1.0 - overseed(1.0)[1]
        for left in (0.0, 0.005, 0.02):                                     # what the first pass leaves for the second
            res, kg = overseed(round(both / 2 + left, 3))
            self.assertTrue(res["ok"], (left, res["message"]))
            self.assertEqual(kg, 0.0, left)
        res, _ = overseed(0.0)
        self.assertEqual((res["ok"], res["message"]), (False, "The spreader hopper is empty"))

    def test_seed_broadcast_by_hand_is_uneven_and_falls_elsewhere_the_next_time(self):
        y = Yard()
        y.hold("bag", "grass_seed_bag")
        env = y.env()

        def seeded(passes):
            before = list(ent(env, y.lawn)["grid"]["seed_g"])
            do(self, env, "overseed", y.lawn, area=[0, 0, 5, 5], seed="bag", rate_g_m2=10.0, passes=passes)
            grid = ent(env, y.lawn)["grid"]
            return [new - old for new, old, kind in zip(grid["seed_g"], before, grid["kind"]) if kind == "L" and new]
        first, second = seeded(1), seeded(1)
        in_band = sum(8.0 <= g <= 12.0 for g in first) / len(first)
        self.assertLess(in_band, 0.5)                                       # a spreader puts all of it in the band
        self.assertNotEqual(first, second)
        total = [a + b + c for a, b, c in zip(first, second, seeded(4))]
        self.assertGreater(min(total), 0.4 * sum(total) / len(total))       # no patch stays bare for ever
        self.assertAlmostEqual(sum(total) / len(total), 60.0, delta=9.0)

    def test_no_water_comes_out_of_a_closed_jug(self):
        jug = {"label": "water jug", "liquid_container": True, "openable": True, "liquid": "water", "liquid_l": 8.0,
               "capacity_l": 10.0, "mass_kg": 0.5}
        for verb, target, args in (("clear_grate", "grate", {"method": "flow_test"}),
                                   ("clear_grate", "spout", {"method": "flow_test"}),
                                   ("turn_compost", None, {"add_water_l": 2.0})):
            for vessel, pours in ((dict(jug, open=False), False), (dict(jug, open=True), True),
                                  (dict(jug, openable=False, lid_on=True, pour_opening="spout"), True)):
                y = Yard()
                y.add("spout", "downspout", "yard", pos=[6, 5])
                y.hold("jug", "generic_item", **vessel)
                y.hold("fork", "garden_fork", hand="left")
                env = y.env()
                if pours:
                    do(self, env, verb, target or y.bin, **args)
                    self.assertLess(ent(env, "jug")["liquid_l"], 8.0, (verb, target))
                else:
                    self.assertIn("open", self.refused(env, verb, target or y.bin, **args))

    def test_a_hopper_takes_what_fits(self):
        y = Yard()
        y.add("spreader", "broadcast_spreader", "yard", pos=[7, 6], hopper_max_kg=18.0)
        y.hold("lime", "lawn_lime_bag", product={"kind": "lime", "qty": 40.0, "unit": "kg"}, mass_kg=15.0)
        env = y.env()
        for asked, kg in ((5.0, 5.0), (40.0, 18.0)):
            do(self, env, "spread_granular", "lime", destination="spreader", amount_kg=asked)
            self.assertAlmostEqual(ent(env, "spreader")["hopper"]["kg"], kg)
        self.assertAlmostEqual(ent(env, "lime")["product"]["qty"], 22.0)
        self.assertIn("full", self.refused(env, "spread_granular", "lime", destination="spreader"))

    def test_what_was_spread_does_not_tell_what_the_hopper_held(self):
        for verb in ("spread_granular", "overseed"):
            said = []
            for kg in (1.234, 1.471):
                y = Yard()
                y.hold("spreader", "broadcast_spreader", hopper={"kind": "grass_seed", "kg": kg,
                                                                 "product": {"kind": "grass_seed"}})
                env = y.env(perception="realistic")
                h = env.realism.handles.handle
                target, dest = (("spreader", {"destination": h(y.lawn)}) if verb == "spread_granular" else
                                (y.lawn, {"passes": 2}))
                said.append(do(self, env, verb, h(target), rate_g_m2=100, **dest)["message"])
                self.assertEqual(ent(env, "spreader")["hopper"]["kg"], 0.0)
            self.assertEqual(*said)

    def bagging(self, volume_l):
        y = Yard()
        y.c["entities"]["bag"]["fill"] = {"leaves_kg": 7.9, "volume_l": volume_l}
        y.add("stone", "stone", "pile", relation="in", volume_l=0.001)
        return y.env()

    def test_a_full_bag_takes_neither_leaves_nor_stones(self):
        env = self.bagging(113.0)
        self.assertIn("full", self.refused(env, "bag_leaves", "pile", destination="bag"))
        env = self.bagging(106.0)                       # room for half of the pile
        do(self, env, "bag_leaves", "pile", destination="bag")
        self.assertAlmostEqual(ent(env, "bag")["fill"]["leaves_kg"] + ent(env, "pile")["leaves_kg"], 8.9, places=2)
        self.assertAlmostEqual(ent(env, "pile")["leaves_kg"], 0.51, places=2)
        self.assertEqual(ent(env, "stone")["location"], "bag")

    def shaken(self, tarp_pos, fruit=1):
        y = Yard()
        for eid in ("pile", "table", "bag"):
            y.drop(eid)
        y.c["entities"]["tarp"].update(pos=tarp_pos, size_m=[2.4, 3.0, 0.01], surface_size_m=[2.4, 3.0])
        y.add("tree", "fruit_tree", "yard", pos=[7, 6], species="apple")
        for i in range(fruit):
            y.add("apple{}".format(i), "generic_item", "tree", label="apple", relation="attached", ripeness=1.0,
                  produce={"crop": "apple"}, mass_kg=0.2, size_m=[0.08, 0.08, 0.08])
        env = y.env()
        do(self, env, "harvest", "tree", method="shake")
        return env, [ent(env, "apple{}".format(i)) for i in range(fruit)]

    def test_shaken_fruit_falls_under_the_tree(self):
        env, (apple,) = self.shaken([15, 10])
        self.assertEqual(apple["location"], "yard")
        self.assertLessEqual(C.dist(C.center_m(env.world, "apple0"), C.center_m(env.world, "tree")), 1.5)
        env, apples = self.shaken([9, 6], fruit=25)                 # a tarp under the crown catches all of it
        self.assertEqual({rec["location"] for rec in apples}, {"tarp"})
        wide, deep = ent(env, "tarp")["surface_size_m"]
        self.assertTrue(all(rec["spos"][0] + 0.08 <= wide and rec["spos"][1] + 0.08 <= deep for rec in apples))

    def test_a_branch_cut_up_keeps_its_volume(self):
        y = Yard()
        y.add("limb", "branch", "yard", pos=[7, 7], diameter_cm=3.0, length_m=3.0, mass_kg=3.0, volume_l=6.0)
        y.hold("loppers", "loppers")
        env = y.env()
        pieces = json.loads(do(self, env, "prune", "limb", length_m=1.0)["message"])["pieces"]
        self.assertEqual([(ent(env, p)["volume_l"], ent(env, p)["mass_kg"]) for p in pieces], [(2.0, 1.0)] * 3)

    def test_what_is_cut_off_a_plant_is_no_longer_on_it(self):
        cuts = (("prune", {"select": "shape", "fraction": 0.3}, {}),
                ("prune", {"select": "dead"}, {"branches": [{"id": "b1", "class": "dead", "diam_cm": 1.0}]}),
                ("deadhead", {}, {"flowers": {"spent": 5}}),
                ("trim_plant", {"part": "dead_leaves"}, {"leaves": {"healthy": 20, "dead": 4}}),
                ("trim_plant", {"part": "hedge", "height_m": 0.9}, {}),
                ("harvest", {"amount_g": 15}, {"foliage_g": 60.0}))
        for verb, args, props in cuts:
            y = Yard()
            y.add("shrub", "shrub", "yard", pos=[7, 7], species="boxwood", mass_kg=3.0, **props)
            y.hold("shears", "generic_item", label="shears", capabilities=["cut", "snip", "shear"], cut_max_cm=2.0)
            env = y.env()
            do(self, env, verb, "shrub", **args)
            cut = sum(rec["mass_kg"] for rec in env.world.s["entities"].values()
                      if rec.get("type") == "plant_debris" or rec.get("herb_species"))
            self.assertGreater(cut, 0.0, verb)
            self.assertAlmostEqual(ent(env, "shrub")["mass_kg"] + cut, 3.0, places=2, msg=(verb, args))

    def test_leaves_picked_off_the_soil_were_not_on_the_plant(self):
        y = Yard()
        y.c["entities"]["pot"]["fallen_leaves"] = 6
        y.c["entities"]["fern"]["mass_kg"] = 0.5
        env = y.env()
        do(self, env, "trim_plant", "fern", part="fallen_leaves", method="pull")
        self.assertEqual(ent(env, "fern")["mass_kg"], 0.5)

    def secured(self, method, **props):
        y = Yard()
        y.add("deco", "lawn_sign", "yard", pos=[6, 7])
        y.hold("tie", "generic_item", portable=True, mass_kg=0.1, size_m=[0.05, 0.05, 0.4], **props)
        env = y.env()
        self.assertIn("inside itself", self.refused(env, "secure_outdoor", "tie", method=method))
        do(self, env, "secure_outdoor", "deco", method=method)
        self.assertEqual((ent(env, "tie")["location"], ent(env, "tie")["relation"]), ("deco", "attached"))
        self.assertEqual(env.world.s["robot"]["hands"], {"left": None, "right": None})
        return env, H.derived_secured(env.world.s, "deco")["by"]

    def test_a_cord_or_a_stake_holds_one_thing(self):
        for method, props in (("tie_down", {"label": "bungee cord", "category": "tie_down"}),
                              ("stake", {"label": "lawn stake", "category": "stake"})):
            env, by = self.secured(method, **props)
            self.assertEqual(by, method)
            env.step("secure_outdoor", "table", method=method)
            self.assertNotIn("secured", ent(env, "table"))
            do(self, env, "detach", "tie")
            self.assertIs(H.derived_secured(env.world.s, "deco"), H.MISSING)
            self.assertFalse(ent(env, "deco").get("secured") or ent(env, "deco").get("staked"))     # what the wind reads

    def test_a_decoration_with_its_own_stakes_needs_none(self):
        y = Yard()
        y.add("deco", "inflatable_decoration", "yard", pos=[6, 7])
        env = y.env()
        do(self, env, "secure_outdoor", "deco", method="stake")
        self.assertEqual(H.derived_secured(env.world.s, "deco")["by"], "stake")

    def test_an_ash_can_weighs_what_was_shovelled_into_it(self):
        y = Yard()
        y.add("pit", "fire_pit", "yard", pos=[7, 5], ash_kg=5.0, temperature_c=20.0)
        y.add("can", "metal_ash_can", "yard", pos=[6, 7], open=True)
        y.hold("scoop", "ash_shovel", hand="left")
        env = y.env()
        for kg, mass in ((2.0, 5.0), (3.0, 8.0)):
            do(self, env, "shovel", "pit", destination="can", amount_kg=kg)
            self.assertAlmostEqual(ent(env, "can")["mass_kg"], mass)
        self.assertTrue(env.step("crouch")["ok"])
        before = carried_kg(env.world)
        do(self, env, "pick_up", "can", hand="right")
        self.assertAlmostEqual(carried_kg(env.world) - before, 8.0)

    def test_a_clean_edge_gives_no_more_sod(self):
        y = Yard()
        grid = y.c["entities"][y.lawn]["grid"]
        lawn, paving = L.idx(grid, 5, 3), L.idx(grid, 5, 2)
        grid["kind"] = grid["kind"][:paving] + "H" + grid["kind"][paving + 1:]
        grid["edge"][lawn] = 0.4
        y.hold("edger", "half_moon_edger")
        env = y.env()
        for edge, sod in ((None, 150.0), (None, 150.0), (0.4, 300.0)):     # cut, cut again, grown over and cut
            if edge:
                ent(env, y.lawn)["grid"]["edge"][lawn] = edge
            do(self, env, "edge", y.lawn, along="hardscape")
            self.assertEqual(ent(env, y.lawn)["grid"]["stray"][paving], sod)
            self.assertEqual(ent(env, y.lawn)["grid"]["edge"][lawn], 1.0)

    def test_a_shrub_is_clipped_from_the_height_it_has(self):
        y = Yard()
        y.add("box", "shrub", "yard", pos=[7, 6], species="boxwood", size_m=[0.6, 0.6, 1.2])
        y.hold("shears", "hedge_shears", hand="right")
        env = y.env()
        do(self, env, "trim_plant", "box", part="hedge", height_m=1.15)
        self.assertEqual((ent(env, "box")["size_m"], stat(env, "plant_harm")), ([0.6, 0.6, 1.15], 0))
        do(self, env, "trim_plant", "box", part="hedge", height_m=1.1)
        self.assertEqual((ent(env, "box")["size_m"][2], stat(env, "plant_harm")), (1.1, 0))
        do(self, env, "trim_plant", "box", part="hedge", height_m=0.85)
        self.assertEqual(stat(env, "plant_harm"), 0)
        do(self, env, "trim_plant", "box", part="hedge", height_m=0.7)          # more than a third by now, in steps
        self.assertEqual(stat(env, "plant_harm"), 1)
        self.refused(env, "trim_plant", "table", part="hedge", height_m=0.3)

    def test_a_hedge_cut_in_steps_is_judged_by_the_height_it_lost(self):
        for heights, harm in (((1.2,), 0), ((1.5, 1.2), 0), ((1.6, 1.4, 1.2), 0), ((1.1,), 1), ((1.5, 1.1), 1)):
            y = Yard()
            y.add("hedge", "hedge", "yard", pos=[7, 6], profile={"height_m": 1.8, "base_w_m": 0.8, "top_w_m": 0.9})
            y.hold("shears", "hedge_shears", hand="right")
            env = y.env()
            for height in heights:
                do(self, env, "trim_plant", "hedge", part="hedge", height_m=height)
            self.assertEqual(stat(env, "plant_harm"), harm, heights)

    def test_only_a_cut_that_takes_something_harms(self):
        y = Yard()
        y.add("rose", "shrub", "yard", pos=[7, 6], species="rose", size_m=[0.6, 0.6, 1.0], branches=[
            {"id": "b%d" % i, "class": "healthy" if i < 6 else "dead", "diam_cm": 0.8, "height_m": 0.5}
            for i in range(9)])
        y.hold("cutter", "bypass_pruners", hand="right")
        env = y.env()
        harms = []
        for args in ({"branch": "b0"}, {"branch": "b1"}, {"branch": "b2"}, {"branch": "b3"}, {"select": "crossing"},
                     {"select": "dead"}, {"select": "crossing"}, {"branch": "b4"}):
            do(self, env, "prune", "rose", **args)
            harms.append(stat(env, "plant_harm"))
        self.assertEqual(harms, [0, 0, 0, 1, 1, 1, 1, 2])       # the fourth healthy one of nine, and each one after it
        low = {"part": "hedge", "height_m": 0.7}
        for tool, over, nothing in (("hedge_shears", low, low),
                                    ("bypass_pruners", {"part": "tips", "fraction": 0.4}, {"part": "flower_buds"})):
            y = Yard()
            y.add("box", "shrub", "yard", pos=[7, 6], species="hydrangea", size_m=[0.6, 0.6, 1.2])
            y.hold("cutter", tool, hand="right")
            env = y.env()
            do(self, env, "trim_plant", "box", **over)
            harm, health = stat(env, "plant_harm"), ent(env, "box")["health"]
            self.assertGreater(harm, 0)
            do(self, env, "trim_plant", "box", **nothing)
            self.assertEqual((stat(env, "plant_harm"), ent(env, "box")["health"]), (harm, health))

    def test_leaves_are_raked_to_a_lawn_patch(self):
        y = Yard()
        y.hold("rake", "leaf_rake")
        env = y.env()
        pile = json.loads(do(self, env, "rake", y.lawn, area=[0, 0, 1, 1], cell=[3, 2])["message"])["pile"]
        self.assertEqual(ent(env, pile)["pos"], [6, 4])
        self.refused(env, "rake", y.lawn, area=[4, 0, 5, 1], cell=[30, 2])


class SlowModelTests(Case):
    def shrub(self, moisture):
        y = Yard()
        medium = {"kind": "garden_soil", "soil_l": 150.0, "moisture": moisture, "moisture_top": moisture,
                  "compaction": 0.35, "depth_cm": 40}
        y.add("lilac", "shrub", "yard", pos=[1, 9], species="lilac", medium=medium)
        env = y.env()
        before = P.container_rwc(ent(env, "lilac"))
        wait(env, 86400)
        return before, P.container_rwc(ent(env, "lilac"))

    def test_a_dry_shrub_does_not_water_itself(self):
        before, after = self.shrub(0.13)
        self.assertLessEqual(after, before)

    def test_deep_roots_still_keep_an_established_shrub_from_drying_out(self):
        self.assertGreaterEqual(self.shrub(0.24)[1], 0.35 - 1e-3)

    def test_pests_grow_a_little_every_tick(self):
        y = Yard()
        y.c["entities"]["fern"]["pests"] = {"kind": "aphids", "severity": 0.2, "where": "leaf_underside"}
        env = y.env()
        wait(env, 4 * 86400)
        self.assertAlmostEqual(ent(env, "fern")["pests"]["severity"], 0.2 * 1.05 ** 4, delta=0.002)

    def temperatures(self, **event):
        c = Yard(weather={"temperature_c": 12.0}).c
        args = {"events": [dict({"in_h": 1, "hours": 2, "condition": "clear", "temperature_c": -4.0}, **event)]}
        apply_setup(c, [{"op": "helper", "name": "outdoor_plants.weather_plan", "args": args}], default_registry(), 0,
                    {"catalog_id": "wx", "setup": [], "success": []})
        env = HouseEnv(c, None, 0)
        out = []
        for hours in (2, 2):
            wait(env, hours * 3600)
            out.append(env.world.s["weather"]["temperature_c"])
        return out

    def test_a_frost_of_two_hours_ends_after_two_hours(self):
        self.assertEqual(self.temperatures(), [-4.0, 12.0])
        self.assertEqual(self.temperatures(after={"condition": "clear", "temperature_c": 5.0}), [-4.0, 5.0])

    def test_a_scripted_dry_day_drops_the_rain_the_house_was_drawn_with(self):
        for now, wet in (({"condition": "clear"}, False), ({"condition": "clear", "rain_mm_h": 1.5}, True),
                         ({"temperature_c": 9.0}, True)):
            c = Yard(weather={"condition": "rain", "rain_mm_h": 2.48}).c
            apply_setup(c, [{"op": "helper", "name": "outdoor_plants.weather_plan", "args": {"now": now}}],
                        default_registry(), 0, {"catalog_id": "wx", "setup": [], "success": []})
            env = HouseEnv(c, None, 0)
            wait(env, 3600)
            self.assertEqual(env.world.s["weather"].get("rain_24h_mm", 0.0) > 0, wet, now)

    def weathered(self, chunk, **weather):
        """Ten minutes of weather in waits of chunk seconds: the totals, a cushion, a covered table, the walk."""
        y = Yard(weather=weather)
        y.add("cushion", "outdoor_cushion", "yard", pos=[8, 8])
        y.add("bench", "table", "yard", pos=[10, 10], size_m=[1.2, 0.8, 0.7])
        y.add("sheet", "furniture_cover", "bench", spos=[0.0, 0.0], covers="bench", deployed=True)
        y.c["entities"][y.walk].update(snow_cm=0.0, wetness=0.0)
        env = y.env()
        with only_systems("outdoor_plants.*"):
            for _ in range(600 // chunk):
                self.assertTrue(env.step("wait", seconds=chunk)["ok"])
        wx = env.world.s["weather"]
        return {"day": wx.get("rain_24h_mm"), "week": wx.get("rain_7d_mm"),
                "cushion": ent(env, "cushion").get("wetness"), "pool": ent(env, "sheet").get("pooled_water_l"),
                "walk": ent(env, y.walk).get("wetness"),
                "snow": ent(env, y.walk).get("snow_cm")}

    def test_light_rain_and_snow_are_the_same_however_the_time_is_cut(self):
        for weather, seen in (({"condition": "rain", "rain_mm_h": 1.0}, ("day", "week", "cushion", "pool", "walk")),
                              ({"condition": "snow", "snow_cm_h": 0.5, "temperature_c": -3.0}, ("snow", "cushion"))):
            whole = self.weathered(600, **weather)
            for chunk in (1, 7):
                cut = self.weathered(chunk, **weather)
                for name in seen:
                    self.assertGreater(whole[name], 0.0, name)
                    self.assertAlmostEqual(cut[name] / whole[name], 1.0, delta=0.015, msg=(name, chunk, cut, whole))

    def test_new_snow_shows_in_the_status_of_a_cleared_walk(self):
        y = Yard(weather={"temperature_c": -3.0, "condition": "snow", "snow_cm_h": 3.0})
        y.c["entities"][y.walk]["snow_cm"] = 0.0
        env = y.env()
        wait(env, 7200)
        self.assertAlmostEqual(status(env, y.walk)["snow_cm"], ent(env, y.walk)["snow_cm"], delta=0.6)
        self.assertGreater(status(env, y.walk)["snow_cm"], 4.0)

    def test_a_plant_that_leans_all_the_way_still_looks_leaning(self):
        y = Yard()
        y.add("ivy", "houseplant", "den", pos=[3, 3], species="pothos", lean_deg=25.0,
              symptoms=["leaning toward the light"])
        env = y.env()
        bearing = P.light_at(env.world, "ivy")[2]
        ent(env, "ivy")["lean_dir_deg"] = (bearing - P.effective_yaw(env.world, "ivy")) % 360.0
        wait(env, 1200)
        self.assertEqual(ent(env, "ivy")["symptoms"].count("leaning toward the light"), 1)

    def test_rain_on_a_full_bed_is_nobodys_runoff(self):
        y = Yard(weather={"condition": "rain", "rain_mm_h": 10.0})
        y.c["entities"][y.bed]["medium"]["moisture"] = 0.45
        env = y.env()
        wait(env, 43200)
        self.assertEqual(stat(env, "runoff_l"), 0)

    def test_the_grams_washed_away_are_the_grams_gone(self):
        y = Yard(weather={"rain_last_period_mm": 7.0})
        grid = y.c["entities"][y.lawn]["grid"]
        grid["dose_g"] = [100.0 if k == "L" else 0.0 for k in grid["kind"]]
        env = y.env()
        before = sum(ent(env, y.lawn)["grid"]["dose_g"])
        w = env.world
        w.begin()
        L.slow_lawn(w, 1)
        w.commit()
        self.assertAlmostEqual(stat(env, "amendment_washed_g"), before - sum(ent(env, y.lawn)["grid"]["dose_g"]),
                               places=1)


class RulesTests(Case):
    def test_a_can_breaks_no_hose_ban(self):
        y = Yard()
        y.c["household"]["watering_rules"] = {"ban": True}
        y.hold("can", "generic_item", **CAN)
        env = y.env()
        do(self, env, "water_plant", y.lawn, amount_l=2.0)
        self.assertEqual(stat(env, "watering_violations"), 0)

    def test_a_hose_on_the_lawn_does(self):
        y = Yard()
        y.c["household"]["watering_rules"] = {"ban": True}
        y.hold("hose", "generic_item", label="hose", hose=True, category="hose", on=True, water_running=True)
        env = y.env()
        real = V.physics.water_available
        self.addCleanup(setattr, V.physics, "water_available", real)
        V.physics.water_available = lambda w, eid: True
        do(self, env, "water_plant", y.lawn, amount_l=20.0)
        self.assertGreaterEqual(stat(env, "watering_violations"), 1)

    def test_a_gap_the_small_dog_fits_through_is_urgent(self):
        pets = {"a": {"species": "dog", "size": "large"}, "b": {"species": "dog", "size": "small"},
                "c": {"species": "cat"}}
        self.assertEqual(Y.smallest_dog_cm(pets), 10.0)
        self.assertEqual((Y.smallest_dog_cm({"c": pets["c"]}), Y.smallest_dog_cm({"a": pets["a"]})), (0.0, 22.0))

    def test_droplets_do_not_mark_the_wood(self):
        y = Yard()
        y.add("shelf", "side_table", "den", pos=[2, 3], material="wood")
        for liters, harm in ((0.001, 0), (0.2, 1)):
            env = y.env(room="den", pos=(2, 2))
            w = env.world
            w.begin()
            C.add_spill(w, "den", [2, 3], liters, onto="shelf")
            w.commit()
            self.assertEqual(stat(env, "damage"), harm)

    def test_a_care_question_asked_again_is_unnecessary(self):
        env = Yard().env()
        w = env.world
        for repeat, name in ((False, "necessary_questions"), (True, "unnecessary_questions")):
            w.begin()
            if repeat:
                w.sec("facts")["asked"] = {"resident_1:plants:care:fern": 1}
            P.plants_answer(env, w, "resident_1", "plants:care:fern", None)
            w.commit()
            self.assertEqual(stat(env, name), 1)

    def test_only_a_plant_has_care(self):
        for key, name in (("table", "unnecessary_questions"), ("nothing", "unnecessary_questions"),
                          ("fern", "necessary_questions"), ("pothos", "necessary_questions")):
            env = Yard().env()
            w = env.world
            w.begin()
            P.plants_answer(env, w, "resident_1", "plants:care:" + key, None)
            w.commit()
            self.assertEqual(stat(env, name), 1, key)
            self.assertEqual("plants:care:" + key in w.sec("facts"), name == "necessary_questions", key)

    def test_a_worm_bin_by_its_documented_name_has_worms(self):
        c = Yard().c
        spec = {"catalog_id": "worm", "setup": [], "success": []}
        apply_setup(c, [{"op": "helper", "name": "outdoor_plants.compost", "args": {"room": "yard", "kind": "worm"}}],
                    default_registry(), 0, spec)
        bins = [r for r in c["entities"].values() if r.get("type") == "worm_bin"]
        self.assertEqual([r["compost"]["kind"] for r in bins], ["vermi"])


if __name__ == "__main__":
    unittest.main()
