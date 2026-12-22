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


if __name__ == "__main__":
    unittest.main()
