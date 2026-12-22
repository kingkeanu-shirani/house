"""Regression tests of the outdoor_plants audit: work an agent could be paid for without doing it, harm charged to a robot
that did none, harm that went uncharged, and matter that appeared or vanished. Each class holds the wrong case and its
honest neighbour (the proper way to do the job, or the harm that must still count).

Strict journal: HOUSE_SIM_STRICT=1 python -m unittest tests.test_outdoor_plants_audit
"""
import json
import unittest

from house_sim.kernel.plugins import load_domains
from tests.only_systems import only_systems
from tests.test_outdoor_plants_hardening import CAN, Yard, do

load_domains()
from house_sim.systems.outdoor_plants import common as C  # noqa: E402
from house_sim.systems.outdoor_plants import compost as K  # noqa: E402
from house_sim.systems.outdoor_plants import hardening as H  # noqa: E402
from house_sim.systems.outdoor_plants import patio as Pt  # noqa: E402
from house_sim.systems.outdoor_plants import weather as W  # noqa: E402

SHEET = {"label": "cardboard sheet", "material": "cardboard", "mass_kg": 2.0, "size_m": [0.3, 0.2, 0.05], "volume_l": 3.0}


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
        for props in ({"label": "leaf shine spray"}, {"label": "cloth", "liquid": "olive_oil"}, {"label": "rag", "product": {"kind": "furniture_polish"}}):
            env = self.clean_with("microfiber_cloth", **props)
            self.assertTrue(ent(env, "fern").get("oiled"), props)
            self.assertEqual(stat(env, "plant_harm"), 1, props)


class GranularSupplyTests(Case):
    LIME = {"kind": "lime", "qty": 9.0, "unit": "kg", "rate_g_m2": 100.0}

    def lawn_grams(self, env, lawn, field):
        grid = ent(env, lawn)["grid"]
        return sum(grid[field]) + sum(grid["stray"])

    def test_the_lawn_gets_no_more_than_the_hopper_holds(self):
        y = Yard()
        y.hold("sp", "drop_spreader", hand="right", hopper={"kind": "grass_seed", "kg": 0.02, "product": {"kind": "grass_seed", "variety": "sun"}})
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
    CHAIR = {"label": "patio chair", "category": "seat", "seat": True, "portable": True, "mass_kg": 4.0, "size_m": [0.5, 0.5, 0.8], "stackable": True}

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

    def test_a_stack_does_not_close_a_loop(self):
        env = self.chairs().env()
        do(self, env, "secure_outdoor", "chair", method="stack", destination="other")
        self.refused(env, "secure_outdoor", "other", method="stack", destination="chair")
        self.refused(env, "secure_outdoor", "chair", method="weight", destination="other")

    def test_ballast_is_lifted_like_anything_else(self):
        y = Yard()
        y.add("grill", "generic_item", "yard", pos=[5, 5], label="grill", mass_kg=45.0, size_m=[1.2, 0.6, 1.1], portable=False)
        y.add("rock", "generic_item", "yard", pos=[7, 5], label="boulder", mass_kg=45.0, size_m=[0.3, 0.3, 0.3], portable=True)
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


if __name__ == "__main__":
    unittest.main()
