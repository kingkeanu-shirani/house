"""The generator does what it is asked, or says it cannot (docs/GENERATOR.md): bugs found by the 2026-12 audit of
house_sim/generator, each with the legitimate behaviour next to it.

Run: python -m unittest tests/test_generator_audit.py   (also with HOUSE_SIM_STRICT=1)
"""
import datetime
import random
import types
import unittest

from house_sim.generator import REGIONS, generate_house, layout, profile
from house_sim.kernel.plugins import load_domains
from house_sim.kernel.registry import default_registry

load_domains()
SEEDS = (0, 1, 2, 3, 41, 97)


def structure(seed, **opts):
    """(room types, plan) of a house's structure."""
    b, plan, _, _, _ = layout.build_structure(seed, opts, default_registry())
    return [room["type"] for room in b.rooms.values()], plan


class PetNames(unittest.TestCase):
    """'Feed Miso' names one animal: a second cat called Miso made the honest robot wrong half the time."""

    def test_no_two_pets_of_a_house_share_a_name(self):
        several = 0
        for seed in range(600):
            comp = profile.compose(random.Random("profile:{}".format(seed)), {"region": sorted(REGIONS)[seed % 5]})
            labels = [p["label"] for p in comp["pets"]]
            several += len(labels) > 1
            self.assertEqual(len(set(labels)), len(labels), (seed, labels))
        self.assertGreater(several, 60)

    def test_only_a_taken_name_changes_to_the_next_free_one(self):
        pool = ["Miso", "Cleo", "Luna"]
        self.assertEqual(profile.unused_name("Cleo", pool, {"Miso"}), "Cleo")
        self.assertEqual(profile.unused_name("Cleo", pool, {"Cleo"}), "Luna")
        self.assertEqual(profile.unused_name("Luna", pool, {"Luna", "Miso"}), "Cleo")
        self.assertEqual(profile.unused_name("Luna", pool, set(pool)), "Luna")          # more pets than names

    def test_a_caged_pet_is_not_named_like_the_dog(self):
        from house_sim.systems.pets import gen2
        cage = {"type": "small_animal_cage", "location": "living_room_1", "pos": [2, 2]}
        for dog, expected in (("Biscuit", "Nibbles"), ("Max", "Biscuit")):
            ctx = types.SimpleNamespace(config={"entities": {"cage_1": dict(cage)},
                                                "pets": {"dog_1": {"species": "dog", "label": dog}}})
            draws = types.SimpleNamespace(choice=lambda options: "Biscuit", uniform=lambda lo, hi: lo)
            record = gen2._pet_record(ctx, "hamster_1", "hamster", "living_room_1", "cage_1", draws)
            self.assertEqual(record["label"], expected)


if __name__ == "__main__":
    unittest.main()
