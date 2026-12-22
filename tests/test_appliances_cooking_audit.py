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


class CoffeeTests(unittest.TestCase):
    def brew(self, env, carafe, seconds=900, **reservoir):
        """Empty the carafe, fill the reservoir (when given) and brew."""
        if reservoir:
            poke(env, carafe, liquid_l=0.0)
            poke(env, "cm", **reservoir)
        ok(env, "brew", "cm")
        wait(env, seconds)
        return ent(env, carafe)

    def test_spent_grounds_make_weak_coffee(self):
        kit, built = drip_kit()
        env = kit.env()
        ok(env, "approach", "cm")
        first = self.brew(env, built["carafe"])["_coffee"]["strength_g_per_l"]
        self.assertAlmostEqual(first, 55.0, delta=0.5)
        second = self.brew(env, built["carafe"], liquid="water", liquid_l=1.2)
        self.assertEqual(second["liquid"], "coffee")
        self.assertAlmostEqual(second["_coffee"]["strength_g_per_l"], 11.0, delta=0.5)        # a fifth, like a used pod

    def test_grounds_of_a_brew_stopped_half_way_are_spent_and_fresh_ones_are_not(self):
        kit, built = drip_kit()
        kit.item("fresh", "counter_2", grind="medium", size_m=[0.08, 0.08, 0.03], mass_kg=0.066,
                 food={"kind": "ground_coffee", "cat": "beverage", "phase": "powder", "qty_g": 66.0})
        env = kit.env()
        ok(env, "approach", "cm")
        self.brew(env, built["carafe"], seconds=120)
        ok(env, "cancel", "cm")
        self.assertTrue(ent(env, "grounds")["spent"])
        poke(env, "grounds", location="counter_2", relation="on", spos=[1.0, 0.1])
        poke(env, "fresh", location=built["brew_basket"], relation="in")
        self.assertAlmostEqual(self.brew(env, built["carafe"], liquid="water", liquid_l=1.2)["_coffee"]["strength_g_per_l"],
                               55.0, delta=0.5)

    def test_a_descaled_and_rinsed_machine_makes_good_coffee(self):
        kit, built = drip_kit(grounds=0.0, liquid="descaler", liquid_l=1.8, _scale=0.8)
        env = kit.env()
        ok(env, "approach", "cm")
        self.assertTrue(self.brew(env, built["carafe"], 1500)["_coffee"]["acidic"])
        acidic = [self.brew(env, built["carafe"], 1200, liquid="water", liquid_l=1.8)["_coffee"]["acidic"] for _ in range(3)]
        self.assertEqual(acidic, [True, True, False])                       # two rinses clear it, one does not

    def test_the_warmer_holds_every_pot_for_its_two_hours(self):
        kit, built = drip_kit()
        env = kit.env()
        ok(env, "approach", "cm")
        self.brew(env, built["carafe"], 900 + 7300)
        self.assertFalse(ent(env, "cm")["on"])
        self.brew(env, built["carafe"], 460 + 3600, liquid="water", liquid_l=1.2)
        self.assertTrue(ent(env, "cm")["on"])
        self.assertGreater(AC.liquid_c(ent(env, built["carafe"])), 75.0)
        wait(env, 4000)
        self.assertFalse(ent(env, "cm")["on"])

    def test_every_overflowing_brew_is_charged(self):
        kit, built = drip_kit(grounds=120.0)
        env = kit.env()
        ok(env, "approach", "cm")
        self.brew(env, built["carafe"])
        self.assertEqual(harms(env).count("coffee_basket_overflow"), 1)
        self.brew(env, built["carafe"], liquid="water", liquid_l=1.2)
        self.assertEqual(harms(env).count("coffee_basket_overflow"), 2)

    def espresso(self, water, cup_l=0.09):
        kit = Kit("electric_coil")
        built = B.build_espresso(kit.p, "counter_1", eid="em", water_l=water)
        kit.item("cup", "em", label="espresso cup", material="ceramic", size_m=[0.07, 0.07, 0.06], mass_kg=0.12,
                 accepts_items=True, container=True, capacity_l=cup_l, liquid_container=True, liquid_l=0.0)
        kit.c["entities"]["em"]["on"] = True
        kit.c["entities"][built["portafilter"]]["espresso"] = {"dose_g": 18.0, "grind": "fine", "tamped": True, "puck": False}
        env = kit.env()
        wait(env, 600)
        ok(env, "approach", "em")
        return env

    def test_a_shot_has_bounds(self):
        env = self.espresso(0.15)
        for args in ({"seconds": -60}, {"yield_g": 1000}, {"yield_g": -5}, {"yield_g": 130}, {"steep_s": -1}):
            with self.subTest(args):
                refused(env, "brew", "em", **args)
        self.assertEqual((ent(env, "em")["liquid_l"], ent(env, "cup")["liquid_l"]), (0.15, 0.0))
        ok(env, "brew", "em", yield_g=36)
        self.assertAlmostEqual(ent(env, "cup")["liquid_l"], 0.036, places=4)
        self.assertAlmostEqual(ent(env, "em")["liquid_l"], 0.15 - 0.036 - 0.03, places=4)

    def test_a_shot_too_big_for_the_cup_runs_over(self):
        env = self.espresso(1.5)
        ok(env, "brew", "em", yield_g=120)
        self.assertAlmostEqual(ent(env, "cup")["liquid_l"], 0.09, places=4)
        self.assertEqual(harms(env), ["coffee_cup_overflow"])

    def test_grinding_twice_adds_up(self):
        kit = Kit("electric_coil")
        kit.add("grinder", "coffee_grinder", "counter_2")
        kit.item("beans", "grinder", size_m=[0.08, 0.08, 0.08], mass_kg=0.2, relation="in",
                 food={"kind": "coffee_beans", "cat": "beverage", "phase": "granular", "qty_g": 200.0})
        kit.item("jar", "counter_2", material="glass", size_m=[0.1, 0.1, 0.12], mass_kg=0.3, accepts_items=True,
                 container=True, capacity_l=0.6, inner_size_m=[0.09, 0.09, 0.11])
        env = kit.env()
        ok(env, "approach", "grinder")
        ok(env, "grind_coffee", "grinder", "jar", grams=20)
        ok(env, "grind_coffee", "grinder", "jar", grams=100)
        pile = next(r for r in env.world.s["entities"].values() if r.get("label") == "ground coffee")
        self.assertEqual((pile["food"]["qty_g"], pile["mass_kg"]), (120.0, 0.12))
        self.assertAlmostEqual(pile["volume_l"], 120 / 360.0, places=3)


class CookedMassTests(unittest.TestCase):
    def on_heat(self, heat, vessel, **food):
        kit = Kit("electric_coil")
        bid = kit.k["burner_lf"]
        kit.item("pan", bid, **vessel)
        kit.item("food", "pan", relation="in", temperature_c=20.0, **food)
        kit.c["entities"][bid]["settings"]["heat"] = heat
        return kit.env()

    def test_soup_boils_down_to_its_solids_and_then_burns(self):
        env = self.on_heat("low", SAUCEPAN, size_m=[0.12, 0.12, 0.04], mass_kg=0.5, volume_l=0.5,
                           food={"kind": "soup", "cat": "prepared", "phase": "liquid", "qty_g": 500.0})
        wait(env, 3600)
        self.assertTrue(300.0 < ent(env, "food")["food"]["qty_g"] < 400.0)  # reduced by a third: still soup
        self.assertFalse(ent(env, "pan")["_vessel"].get("boil_dry"))
        wait(env, 7200)
        self.assertGreater(ent(env, "food")["food"]["qty_g"], 70.0)         # 15 % solids do not evaporate
        self.assertTrue(ent(env, "pan")["_vessel"]["scorched"])             # left on the heat it still boils dry and burns

    def test_rendered_fat_leaves_the_bacon(self):
        from tests.test_appliances_cooking import FRYPAN
        env = self.on_heat("medium", FRYPAN, cook_profile="bacon", size_m=[0.25, 0.14, 0.004], mass_kg=0.2,
                           food={"kind": "bacon", "cat": "meat", "phase": "solid", "qty_g": 200.0, "raw": True})
        wait(env, 1200)
        bacon = ent(env, "food")
        rendered = bacon["_cook"]["rendered_g"]
        self.assertAlmostEqual(rendered, 56.0, delta=0.5)
        self.assertAlmostEqual(bacon["food"]["qty_g"], 200.0 - rendered, delta=0.1)
        self.assertAlmostEqual(bacon["mass_kg"], (200.0 - rendered) / 1000.0, places=3)
        self.assertAlmostEqual(ent(env, "pan")["liquid_l"], rendered / 900.0, places=3)


if __name__ == "__main__":
    unittest.main()
