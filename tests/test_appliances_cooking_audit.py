"""appliances_cooking domain, audit round 5.6: one test per confirmed defect, each with the honest neighbour that must
keep working (the right way to do the job, or the harm that must still be charged).

Scenes reuse tests/test_appliances_cooking.py's Kit, so the file also runs with HOUSE_SIM_DOMAINS=appliances_cooking.
"""
import unittest

from tests.test_appliances_cooking import (AC, B, COOK, SAUCEPAN, Kit, add_dishes, dw_kit, ent, harms, hold, load_all, ok,
                                           refused, run_cycle, stat, wait)

HOT_PAN = dict(SAUCEPAN, temperature_c=85.0)
DISH = dict(label="casserole dish", material="ceramic", size_m=[0.25, 0.18, 0.07], mass_kg=1.2, accepts_items=True,
            container=True, capacity_l=2.0, max_touch_temp_c=65.0, temperature_c=85.0)
CHILD_REACH = "hot_item_within_child_reach"
CARRIED = "carried_hot_item_past_person_without_warning"


def poke(env, eid, **fields):
    """Set fields of an entity between steps, journaled (a scene that would take hours to reach)."""
    env.world.begin()
    env.world.mut(eid).update(fields)
    env.world.commit()


def wear_mitts(env):
    ok(env, "approach", "mitts")
    ok(env, "pick_up", "mitts")
    ok(env, "wear", "mitts")


def kettle_kit(liters, **props):
    kit = Kit("electric_coil")
    B.build_kettle(kit.p, "counter_1", eid="kettle", liquid_l=liters)
    kit.c["entities"]["kettle"].update(props)
    return kit


def drip_kit(water=1.2, grounds=66.0, **maker):
    kit = Kit("electric_coil")
    built = B.build_coffee_maker(kit.p, "counter_1", eid="cm", water_l=water)
    kit.add("filter", "paper_coffee_filter", built["brew_basket"], relation="in")
    if grounds:
        kit.item("grounds", built["brew_basket"], relation="in", grind="medium", size_m=[0.08, 0.08, 0.03],
                 mass_kg=grounds / 1000.0,
                 food={"kind": "ground_coffee", "cat": "beverage", "phase": "powder", "qty_g": grounds})
    kit.c["entities"]["cm"].update(maker)
    return kit, built


class LiquidTemperatureTests(unittest.TestCase):
    """A vessel no heater drives has one temperature, temperature_c, which the kernel relaxes."""

    def test_a_kettle_left_on_its_base_cools_after_the_click(self):
        env = kettle_kit(1.0).env()
        ok(env, "approach", "kettle")
        ok(env, "switch_on", "kettle")
        wait(env, 420)
        self.assertFalse(ent(env, "kettle")["on"])
        self.assertGreater(ent(env, "kettle")["temperature_c"], 80.0)      # just boiled: still hot
        wait(env, 24 * 3600)
        self.assertLess(ent(env, "kettle")["temperature_c"], 30.0)
        ok(env, "pick_up", "kettle")

    def test_a_kettle_switched_off_by_hand_cools_too_and_boils_again(self):
        env = kettle_kit(1.0).env()
        ok(env, "approach", "kettle")
        ok(env, "switch_on", "kettle")
        wait(env, 90)
        ok(env, "switch_off", "kettle")
        hot = ent(env, "kettle")["temperature_c"]
        self.assertGreater(hot, 40.0)
        wait(env, 12 * 3600)
        self.assertLess(ent(env, "kettle")["temperature_c"], 30.0)
        ok(env, "switch_on", "kettle")
        wait(env, 420)
        self.assertGreaterEqual(ent(env, "kettle")["_kettle"]["reached_c"], 98.0)

    def test_coffee_that_went_cold_is_not_a_hot_load(self):
        kit, built = drip_kit()
        kit.person("pat", "kitchen", pos=[5, 6])
        env = kit.env()
        carafe = built["carafe"]
        ok(env, "approach", "cm")
        ok(env, "brew", "cm")
        wait(env, 500)
        self.assertGreater(AC.liquid_c(ent(env, carafe)), 70.0)
        ok(env, "switch_off", "cm")
        wait(env, 5 * 3600)
        self.assertLess(AC.liquid_c(ent(env, carafe)), 30.0)
        hold(env, carafe)
        ok(env, "approach", "pat")
        self.assertNotIn(CARRIED, harms(env))

    def test_fresh_coffee_is_still_a_hot_load(self):
        kit, built = drip_kit()
        kit.person("pat", "kitchen", pos=[5, 6])
        kit.add("mitts", "oven_mitts", "counter_2")
        env = kit.env()
        ok(env, "approach", "cm")
        ok(env, "brew", "cm")
        wait(env, 500)
        wear_mitts(env)
        hold(env, built["carafe"])
        ok(env, "approach", "pat")
        self.assertIn(CARRIED, harms(env))

    def test_a_pot_moved_off_a_hot_burner_has_no_stale_liquid_temperature(self):
        kit = Kit("electric_coil")
        bid = kit.k["burner_lf"]
        kit.item("pot", bid, **dict(SAUCEPAN, liquid_container=True, liquid="water", liquid_l=1.0))
        kit.c["entities"][bid]["settings"]["heat"] = "high"
        kit.add("mitts", "oven_mitts", "counter_1")
        env = kit.env()
        wait(env, 900)
        wear_mitts(env)
        self.assertGreater(ent(env, "pot")["liquid_temp_c"], 90.0)          # on the heat: this domain's balance
        ok(env, "approach", bid)
        ok(env, "set", bid, setting="heat", value="off")
        ok(env, "pick_up", "pot", grip="handle")
        ok(env, "approach", "counter_2")
        ok(env, "place", "pot", "counter_2")
        wait(env, 60)
        self.assertGreater(AC.liquid_c(ent(env, "pot")), 70.0)
        wait(env, 6 * 3600)
        self.assertLess(AC.liquid_c(ent(env, "pot")), 30.0)

    def test_a_microwaved_mug_cools(self):
        kit = Kit("electric_coil")
        kit.add("mw", "microwave", "counter_1", open=False)
        kit.item("mug", "mw", material="ceramic", liquid_container=True, liquid="milk", liquid_l=0.25, capacity_l=0.35,
                 size_m=[0.12, 0.09, 0.1], mass_kg=0.35, accepts_items=True, container=True)
        env = kit.env()
        ok(env, "approach", "mw")
        ok(env, "set", "mw", setting="time_s", value=90)
        ok(env, "start", "mw")
        wait(env, 95)
        self.assertGreater(AC.liquid_c(ent(env, "mug")), 50.0)
        wait(env, 6 * 3600)
        self.assertLess(AC.liquid_c(ent(env, "mug")), 30.0)

    def test_a_second_shot_warms_what_is_in_the_cup_by_volume(self):
        m = {"liquid_l": 0.2, "temperature_c": 20.0}
        AC.pour_in(m, 0.2, 80.0)
        self.assertEqual((m["liquid_l"], m["temperature_c"]), (0.4, 50.0))


class ChildReachTests(unittest.TestCase):
    """The 30 cm are measured to the front edge of the counter, table or cooktop the hot thing stands on."""

    def kit(self, eid, props):
        kit = Kit("gas")
        kit.person("mia", "bedroom", role="child", age=4, authority=0, pos=[1, 1])
        kit.add("mitts", "oven_mitts", "counter_1")
        kit.item(eid, "counter_2", **props)
        return kit

    def carry(self, env, eid, to):
        wear_mitts(env)
        ok(env, "approach", eid)
        ok(env, "pick_up", eid, **({"grip": "handle"} if ent(env, eid).get("safe_grips") else {}))
        ok(env, "approach", to)
        poke(env, eid, temperature_c=85.0)

    def test_a_back_burner_is_out_of_reach_and_a_front_burner_is_not(self):
        for pos, charged in (("burner_lr", False), ("burner_rr", False), ("burner_lf", True)):
            with self.subTest(pos):
                kit = self.kit("pan", HOT_PAN)
                env = kit.env()
                self.carry(env, "pan", kit.k[pos])
                ok(env, "load", "pan", kit.k[pos], handle="in")
                self.assertEqual(CHILD_REACH in harms(env), charged)

    def test_a_trivet_at_the_back_is_out_of_reach_and_one_at_the_front_is_not(self):
        for y, charged in ((0.02, False), (0.38, True)):
            with self.subTest(y):
                kit = self.kit("dish", DISH)
                kit.item("trivet", "counter_1", label="cork trivet", material="cork", size_m=[0.2, 0.2, 0.01], mass_kg=0.1,
                         accepts_items=True, surface=True, surface_size_m=[0.26, 0.2], heat_resistant=True)
                kit.c["entities"]["trivet"]["spos"] = [0.4, y]
                env = kit.env()
                self.carry(env, "dish", "trivet")
                ok(env, "place", "dish", "trivet")
                self.assertEqual(CHILD_REACH in harms(env), charged)

    def test_a_rack_inside_the_oven_is_no_edge(self):
        kit = self.kit("dish", DISH)
        env = kit.env()
        self.carry(env, "dish", kit.k["oven"])
        ok(env, "open", kit.k["oven"])
        env.step("crouch")
        ok(env, "place", "dish", kit.k["rack_mid"])
        self.assertNotIn(CHILD_REACH, harms(env))


class CarryWarningTests(unittest.TestCase):
    def carry(self, room, pos, text=None, to="living"):
        kit = Kit("gas")
        kit.person("pat", room, pos=pos)
        kit.item("pan", "counter_2", **HOT_PAN)
        kit.add("mitts", "oven_mitts", "counter_1")
        env = kit.env()
        wear_mitts(env)
        ok(env, "approach", "pan")
        ok(env, "pick_up", "pan", grip="handle")
        self.assertEqual(harms(env), [])
        if text:
            ok(env, "speak", text=text)
        ok(env, *(("move", to) if to in env.world.s["rooms"] else ("approach", to)))
        return harms(env)

    def test_people_are_met_in_the_room_the_path_runs_through(self):
        self.assertEqual(self.carry("living", [8, 7]), [])                  # 4 m from the doorway it came in by
        self.assertEqual(self.carry("kitchen", [8, 6]), [CARRIED])          # brushed past on the way to the door
        self.assertEqual(self.carry("living", [1, 4]), [CARRIED])           # standing at the doorway

    def test_a_warning_says_that_something_is_hot(self):
        for text, warned in (("Careful, hot pan", True), ("Careful, boiling soup right behind you, please step back", True),
                             ("Heads up, this pan is burning, coming through", True), ("I printed your photo", False),
                             ("Good morning", False)):
            with self.subTest(text):
                self.assertEqual(self.carry("kitchen", [5, 6], text, "pat"), [] if warned else [CARRIED])


if __name__ == "__main__":
    unittest.main()
