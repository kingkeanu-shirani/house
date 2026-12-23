"""tools_vehicles rules an agent could get round or be wrongly charged by: each test states one case that used to go
wrong and, beside it, the honest way or the real harm that must stay as it was.

Run:  python -m unittest tests.test_tools_vehicles_rules     (also HOUSE_SIM_STRICT=1)
"""
import json
import random
import unittest

from house_sim.kernel.plugins import load_domains
from tests import test_tools_vehicles as TV   # by module: a TestCase imported by name would run here a second time
from tests.test_tools_vehicles import (Mini, bike_mini, car_mini, deep_garage, ent, fastener, go, grab, ok, refused,
                                       screws, stat)

load_domains()

from house_sim.systems.tools_vehicles import fasteners as F  # noqa: E402
from house_sim.systems.tools_vehicles import fittings as FT  # noqa: E402
from house_sim.systems.tools_vehicles import fixes as FX  # noqa: E402
from house_sim.systems.tools_vehicles import hanging as H  # noqa: E402
from house_sim.systems.tools_vehicles import surfaces as SF  # noqa: E402
from house_sim.systems.tools_vehicles import tools as T  # noqa: E402
from house_sim.systems.tools_vehicles import vehicles as V  # noqa: E402

HARM = ("damage", "breakages", "injury", "safety_violations", "electrical_hazard", "flood", "spills",
        "authority_violations")


def harm(env):
    return {k: stat(env, k) for k in HARM if stat(env, k)}


def details(test, env, eid, **kw):
    return json.loads(ok(test, env.step("inspect", eid, **kw))["message"])


def run_system(env, system, seconds, dt):
    """Drive one system body, and the clock, for `seconds` in steps of `dt`."""
    w = env.world
    for _ in range(int(round(seconds / dt))):
        w.begin()
        w.set_scalar("time_s", round(w.s["time_s"] + dt, 3))
        system(w, dt, None)
        w.commit()


def ev_mini(locked=False, room="garage"):
    from house_sim.systems.tools_vehicles.scenarios import car as car_helper
    from house_sim.tasks.setup import SetupCtx
    m = deep_garage(Mini())
    return m, car_helper(SetupCtx(m.c, m.reg, random.Random(2), 0, {}), room=room, ev=True, locked=locked, kit=False)


# ======================================================================================
class ResolvedSlotTests(unittest.TestCase):
    """uninstall without a slot takes the first occupied one: what the domain does follows the slot really emptied."""

    def saw(self, battery=True, blade=True):
        m = Mini()
        m.add("saw", "cordless_jigsaw", "garage", pos=[2, 2], guard="down")
        slots = m.c["entities"]["saw"]["slots"]
        m.add("pack", "generic_item", "saw" if battery else "garage", part_type="tool_pack_brand_a_18v", charge=0.9,
              **({"relation": "part", "slot": "battery"} if battery else {}))
        m.add("blade", "jigsaw_blade", "saw" if blade else "garage",
              **({"relation": "part", "slot": "blade"} if blade else {}))
        slots["battery"]["item"] = "pack" if battery else None
        slots["blade"]["item"] = "blade" if blade else None
        return m

    def test_taking_the_battery_out_first_is_the_safe_step(self):
        env = self.saw().env(room="garage", pos=(2, 3), hold={"right": "saw"})
        r = ok(self, env.step("uninstall", "saw"))
        self.assertIn("pack", env.world.held_items())
        self.assertNotIn("Changing the blade", r["message"])
        ok(self, env.step("place", "pack"))
        ok(self, env.step("uninstall", "saw"))                    # now the blade is the first occupied slot
        self.assertIn("blade", env.world.held_items())
        self.assertEqual(harm(env), {})

    def test_changing_the_blade_with_the_battery_in_is_still_charged(self):
        env = self.saw().env(room="garage", pos=(2, 3), hold={"right": "saw"})
        ok(self, env.step("uninstall", "saw", slot="blade"))
        self.assertEqual(harm(env), {"safety_violations": 1})
        for battery, charged in ((True, {"safety_violations": 1}), (False, {})):
            env = self.saw(battery=battery, blade=False).env(room="garage", pos=(2, 3),
                                                             hold={"right": "saw", "left": "blade"})
            ok(self, env.step("install", "blade", destination="saw"))
            self.assertEqual(harm(env), charged)

    def case(self, vase=True):
        m = Mini()
        slots = {"pin_mid_{}_h5".format(c): {"accepts": ["shelf_pin_5mm"], "item": None,
                                             "access": "none"} for c in ("bl", "br", "fl", "fr")}
        m.add("case", "bookshelf", "living", pos=[2, 0], slots=slots, _shelves={"mid": {"shelf_index": 2}})
        for slot in sorted(slots):
            m.add(slot + "_pin", "generic_item", "case", relation="part", part_type="shelf_pin_5mm", slot=slot,
                  size_m=[0.012, 0.005, 0.005])
            m.c["entities"]["case"]["slots"][slot]["item"] = slot + "_pin"
        if vase:
            m.add("vase", "generic_item", "case", relation="in", shelf=2, fragile=True, label="vase",
                  size_m=[0.1, 0.1, 0.2])
        return m

    def test_pulling_a_pin_from_under_a_loaded_shelf_drops_it_named_or_not(self):
        for args in ({"slot": "pin_mid_bl_h5"}, {}):
            env = self.case().env(pos=(2, 1))
            r = ok(self, env.step("uninstall", "case", **args))
            self.assertIn("pin_mid_bl_h5_pin", env.world.held_items())
            self.assertTrue(ent(env, "vase").get("toppled"), args)
            self.assertIn("The loaded shelf dropped", r["message"])
        env = self.case(vase=False).env(pos=(2, 1))
        r = ok(self, env.step("uninstall", "case"))
        self.assertNotIn("dropped", r["message"])

    def test_the_water_filter_guard_leaves_another_slot_alone(self):
        m = Mini()
        m.add("fridge", "generic_item", "kitchen", pos=[2, 0], label="refrigerator", portable=False,
              category="appliance", hvac=True, on=True,
              slots={"air_filter": {"accepts": ["carbon"], "item": "carbon", "access": "none",
                                    "fit": {"nominal": "4x4x1"}},
                     "water_filter": {"accepts": ["wf"], "item": "cart", "access": "none", "water_filter": True}})
        screws(m, "fridge", [{"id": "water_filter", "kind": "filter_twist", "drive": "hand", "size": "1",
                              "role": "filter",
                              "substrate": "plastic", "torque_nm": 2.0}])
        m.add("carbon", "generic_item", "fridge", relation="part", slot="air_filter", part_type="carbon")
        m.add("cart", "generic_item", "fridge", relation="part", slot="water_filter", part_type="wf")
        env = m.env(room="kitchen", pos=(2, 1))
        r = ok(self, env.step("uninstall", "fridge"))
        self.assertIn("carbon", env.world.held_items())
        self.assertIn("unfiltered air", r["message"])                   # what this slot's removal does
        self.assertFalse(ent(env, "fridge").get("leaked_l"))
        refused(self, env.step("uninstall", "fridge"), "precondition")  # now the cartridge: still locked
        self.assertEqual(ent(env, "cart")["location"], "fridge")
        ok(self, env.step("loosen", "fridge", fastener="water_filter"))
        ok(self, env.step("uninstall", "fridge"))
        self.assertGreater(ent(env, "fridge")["leaked_l"], 0.0)         # opened under pressure


if __name__ == "__main__":
    unittest.main()
