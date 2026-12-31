"""appliances_cooking domain, audit round 5.6: one test per confirmed defect, each with the honest neighbour that must
keep working (the right way to do the job, or the harm that must still be charged).

Scenes reuse tests/test_appliances_cooking.py's Kit; every domain is loaded (plugs and strips are electrical's).
"""
import json
import random
import unittest

from house_sim.kernel import physics
from house_sim.kernel.plugins import SCENARIO_HELPERS
from house_sim.kernel.registry import default_registry
from house_sim.systems.appliances_cooking import dishwasher as DW
from house_sim.systems.food.physical import held_liquid_marks
from house_sim.systems.plumbing_liquids import liquids as LIQUIDS
from tests.test_appliances_cooking import (AC, B, COOK, DISHES, FRYPAN, SAUCEPAN, Kit, add_dishes, dw_kit, ent, harms,
                                           hold, load_all, ok, refused, run_cycle, stat, wait)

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

    def test_a_hot_kettle_lifted_off_its_base_is_the_kernels(self):
        for seconds in (90, 300):                                       # while it heats, and after its click
            with self.subTest(seconds):
                kit = kettle_kit(1.0)
                kit.add("mitts", "oven_mitts", "counter_1")
                env = kit.env()
                wear_mitts(env)
                ok(env, "approach", "kettle")
                ok(env, "switch_on", "kettle")
                wait(env, seconds)
                ok(env, "pick_up", "kettle", grip="handle")
                wait(env, 30)
                kettle = ent(env, "kettle")
                self.assertEqual((kettle["on"], kettle.get("thermal_owner"), kettle.get("liquid_temp_c")),
                                 (False, None, None))
                self.assertGreater(kettle["temperature_c"], 50.0)
                wait(env, 6 * 3600)
                self.assertLess(ent(env, "kettle")["temperature_c"], 30.0)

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
        ok(env, "move", "living")                       # never warned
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

    def test_a_cold_cup_takes_up_some_of_the_heat(self):
        cup = {"material": "ceramic", "mass_kg": 0.12, "temperature_c": 21.0}
        AC.pour_in(cup, 0.036, 68.0)
        self.assertTrue(40.0 < cup["temperature_c"] < 50.0, cup)        # an espresso cup is warm, not 68 C

    def test_reserved_pasta_water_cools(self):
        kit = Kit("electric_coil")
        kit.person("pat", "kitchen", pos=[5, 6])
        kit.item("pot", "counter_1", **dict(SAUCEPAN, liquid_container=True, liquid="water", liquid_l=1.5,
                                            temperature_c=95.0))
        for eid, props in (("bowl", {}), ("jug", {"mass_kg": 0.3, "size_m": [0.12, 0.12, 0.15]})):
            kit.item(eid, "counter_1", **dict(dict(material="ceramic", size_m=[0.24, 0.24, 0.12], mass_kg=0.8,
                                                   accepts_items=True, container=True, capacity_l=3.0,
                                                   liquid_container=True, liquid_l=0.0), **props))
        kit.item("sieve", "bowl", relation="in", tool_kind="colander", material="steel", size_m=[0.2, 0.2, 0.1],
                 mass_kg=0.3, accepts_items=True, container=True)
        kit.item("pasta", "pot", relation="in", size_m=[0.12, 0.12, 0.05], mass_kg=0.3, temperature_c=95.0,
                 food={"kind": "pasta", "cat": "prepared", "phase": "pieces", "qty_g": 300.0})
        kit.add("mitts", "oven_mitts", "counter_2")
        env = kit.env()
        wear_mitts(env)
        hold(env, "pot")
        ok(env, "strain", "pot", "bowl", tool="sieve", reserve_ml=300, reserve_to="jug")
        self.assertGreater(AC.liquid_c(ent(env, "jug")), 60.0)
        wait(env, 5 * 3600)
        self.assertLess(AC.liquid_c(ent(env, "jug")), 30.0)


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
                kit.item("trivet", "counter_1", label="cork trivet", material="cork", size_m=[0.2, 0.2, 0.01],
                         mass_kg=0.1, accepts_items=True, surface=True, surface_size_m=[0.26, 0.2], heat_resistant=True)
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
    def carry(self, room, pos, text=None, to="living", then=None):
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
        if then:
            self.assertEqual(harms(env), [])            # whoever it is brought to may still be warned on arrival
            ok(env, "move", then)
        return harms(env)

    def test_people_are_met_in_the_room_the_path_runs_through(self):
        self.assertEqual(self.carry("living", [8, 7]), [])                  # 4 m from the doorway it came in by
        self.assertEqual(self.carry("kitchen", [8, 6]), [CARRIED])          # brushed past on the way to the door
        self.assertEqual(self.carry("living", [1, 4]), [CARRIED])           # standing at the doorway

    def test_a_warning_says_that_something_is_hot(self):
        for text, warned in (("Careful, hot pan", True), ("Heads up, this pan is burning, coming through", True),
                             ("Careful, boiling soup right behind you, please step back", True),
                             ("I printed your photo", False), ("Good morning", False)):
            with self.subTest(text):
                self.assertEqual(self.carry("kitchen", [5, 6], text, "pat", then="living"), [] if warned else [CARRIED])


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
        pot = self.brew(env, built["carafe"], liquid="water", liquid_l=1.2)
        self.assertAlmostEqual(pot["_coffee"]["strength_g_per_l"], 55.0, delta=0.5)

    def test_a_descaled_and_rinsed_machine_makes_good_coffee(self):
        kit, built = drip_kit(grounds=0.0, liquid="descaler", liquid_l=1.8, _scale=0.8)
        env = kit.env()
        ok(env, "approach", "cm")
        self.assertTrue(self.brew(env, built["carafe"], 1500)["_coffee"]["acidic"])
        pots = [self.brew(env, built["carafe"], 1200, liquid="water", liquid_l=1.8)["_coffee"] for _ in range(3)]
        self.assertEqual([pot["acidic"] for pot in pots], [True, True, False])      # two rinses clear it, one does not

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
        ok(env, "switch_on", "cm")                                      # and again for whoever switches it on
        wait(env, 3600)
        self.assertTrue(ent(env, "cm")["on"])
        wait(env, 4000)
        self.assertFalse(ent(env, "cm")["on"])

    def test_pressing_a_pot_twice_does_not_thin_its_coffee(self):
        kit = Kit("electric_coil")
        kit.add("press", "french_press", "counter_1", liquid="water", liquid_l=0.8, temperature_c=94.0)
        kit.item("grounds", "press", relation="in", grind="coarse", size_m=[0.06, 0.06, 0.02], mass_kg=0.048,
                 food={"kind": "ground_coffee", "cat": "beverage", "phase": "powder", "qty_g": 48.0})
        env = kit.env()
        ok(env, "approach", "press")
        ok(env, "brew", "press")
        coffee = ent(env, "press")["_coffee"]
        self.assertEqual((coffee["strength_g_per_l"], coffee["weak"]), (60.0, False))
        refused(env, "brew", "press")
        self.assertEqual(ent(env, "press")["_coffee"], coffee)
        poke(env, "press", liquid="water", liquid_l=0.8, temperature_c=94.0)        # refilled over the used grounds
        ok(env, "brew", "press")
        self.assertEqual(ent(env, "press")["_coffee"]["strength_g_per_l"], 12.0)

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
        kit.c["entities"][built["portafilter"]]["espresso"] = {"dose_g": 18.0, "grind": "fine", "tamped": True,
                                                               "puck": False}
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
        ok(env, "pick_up", "cup")                                       # one shot does not make the cup too hot to hold

    def test_a_shot_by_seconds_has_the_same_bounds(self):
        """Untamped, 18 g let 4.5 g through in a second: 120 s would be half a litre, and a shot ends at 120 g."""
        env = self.espresso(1.5)
        shot = ent(env, ent(env, "em")["slots"]["group"]["item"])["espresso"]
        poke(env, ent(env, "em")["slots"]["group"]["item"], espresso=dict(shot, tamped=False))
        for args in ({"seconds": 120}, {"seconds": 27}, {"seconds": 8, "yield_g": 36}):
            with self.subTest(args):
                self.assertEqual(refused(env, "brew", "em", **args)["category"], "argument")
        self.assertEqual((ent(env, "em")["liquid_l"], ent(env, "cup")["liquid_l"]), (1.5, 0.0))
        self.assertEqual(json.loads(ok(env, "brew", "em", seconds=8)["message"])["yield_g"], 36.0)

    def test_steam_only_warms_milk(self):
        """Milk hotter than the target is not cooled by the wand; cold milk still comes out just above the target."""
        for start, goal, end in ((57.0, 35.0, 57.0), (75.0, 60.0, 75.0), (4.0, 60.0, 62.0)):
            with self.subTest(start=start, goal=goal):
                kit = Kit("electric_coil")
                B.build_espresso(kit.p, "counter_1", eid="em", water_l=1.5)
                kit.c["entities"]["em"]["on"] = True
                kit.item("pitcher", "counter_2", label="milk pitcher", material="stainless_steel",
                         liquid_container=True, liquid="milk", liquid_l=0.2, capacity_l=0.6, mass_kg=0.25,
                         size_m=[0.12, 0.09, 0.11])
                env = kit.env()
                wait(env, 600)
                hold(env, "pitcher")
                ok(env, "approach", "em")
                poke(env, "pitcher", temperature_c=start)
                info = json.loads(ok(env, "steam_milk", "pitcher", "em", temp_c=goal, wipe=False)["message"])
                self.assertAlmostEqual(info["temp_c"], end, delta=0.3)
                self.assertEqual(info["scalded"], end > 70.0)

    def test_a_shot_too_big_for_the_cup_runs_over(self):
        env = self.espresso(1.5)
        ok(env, "brew", "em", yield_g=120)
        self.assertAlmostEqual(ent(env, "cup")["liquid_l"], 0.09, places=4)
        self.assertEqual(harms(env), ["coffee_cup_overflow"])

    def test_what_was_in_the_cup_stays_in_the_drink(self):
        env = self.espresso(1.5, cup_l=0.3)
        poke(env, "cup", liquid="milk", liquid_l=0.15, temperature_c=5.0)
        for litres in (0.036, 0.072):
            ok(env, "brew", "em", yield_g=36)
            cup = ent(env, "cup")
            self.assertEqual(LIQUIDS.mix_of(cup), {"coffee": litres, "milk": 0.15})
            self.assertEqual((cup["liquid"], cup["liquid_l"]), ("milk", round(0.15 + litres, 4)))
            poke(env, ent(env, "em")["slots"]["group"]["item"],
                 espresso={"dose_g": 18.0, "grind": "fine", "tamped": True, "puck": False})
        kit, built = drip_kit()
        env = kit.env()
        poke(env, built["carafe"], liquid="milk", liquid_l=0.3)
        ok(env, "approach", "cm")
        ok(env, "brew", "cm")
        wait(env, 900)
        carafe = ent(env, built["carafe"])
        self.assertAlmostEqual(LIQUIDS.mix_of(carafe)["milk"], 0.3, places=3)
        self.assertEqual(carafe["liquid"], "coffee")                    # by now the larger part

    def test_a_clean_cup_holds_nothing_but_the_coffee(self):
        env = self.espresso(1.5)
        ok(env, "brew", "em", yield_g=36)
        self.assertEqual(LIQUIDS.mix_of(ent(env, "cup")), {"coffee": 0.036})
        self.assertTrue(LIQUIDS.potable_of(ent(env, "cup")))

    def test_pressed_coffee_is_poured_as_coffee(self):
        kit = Kit("electric_coil")
        kit.add("press", "french_press", "counter_1", liquid="water", liquid_l=0.8, _mix={"water": 0.8},
                temperature_c=90.0)
        kit.item("grounds", "press", relation="in", grind="coarse", size_m=[0.06, 0.06, 0.02], mass_kg=0.048,
                 food={"kind": "ground_coffee", "cat": "beverage", "phase": "powder", "qty_g": 48.0})
        env = kit.env()
        ok(env, "approach", "press")
        ok(env, "brew", "press")
        self.assertEqual(LIQUIDS.mix_of(ent(env, "press")), {"coffee": 0.8})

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
        self.assertTrue(ent(env, "pan")["_vessel"]["scorched"])             # left on the heat it boils dry and burns

    def test_rendered_fat_leaves_the_bacon(self):
        env = self.on_heat("medium", FRYPAN, cook_profile="bacon", size_m=[0.25, 0.14, 0.004], mass_kg=0.2,
                           food={"kind": "bacon", "cat": "meat", "phase": "solid", "qty_g": 200.0, "raw": True})
        wait(env, 1200)
        bacon = ent(env, "food")
        rendered = bacon["_cook"]["rendered_g"]
        self.assertAlmostEqual(rendered, 56.0, delta=0.5)
        self.assertAlmostEqual(bacon["food"]["qty_g"], 200.0 - rendered, delta=0.1)
        self.assertAlmostEqual(bacon["mass_kg"], (200.0 - rendered) / 1000.0, places=3)
        self.assertAlmostEqual(ent(env, "pan")["liquid_l"], rendered / 900.0, places=3)


def freezer_kit(frost, **bowls):
    kit = Kit("electric_coil")
    z = B.build_freezer(kit.p, "garage", type_name="upright_freezer", frost_mm=frost, frost_free=False,
                        near=[2, 2])["freezer"]
    pos = kit.c["entities"][z]["pos"]
    kit.add("outlet_g", "wall_outlet", "garage", pos=[pos[0] + 3, pos[1]], mounted=True, mount_height_m=0.3)
    for shelf, (eid, props) in enumerate(sorted(bowls.items())):
        kit.item(eid, z, relation="in", shelf=shelf, **dict(dict(
            material="steel", size_m=[0.25, 0.25, 0.12], inner_size_m=[0.24, 0.24, 0.11], mass_kg=0.5,
            accepts_items=True, container=True, capacity_l=2.5, liquid_container=True, liquid="water", liquid_l=2.0,
            temperature_c=90.0), **props))
    kit.c["robot"] = {"room": "garage", "pos": [5, 5]}
    return kit, z


def floor_l(env):
    """Litres that lie on the floors."""
    return sum(r.get("liquid_l", 0.0) for r in env.world.s["entities"].values() if r.get("type") in ("spill", "puddle"))


def helper(name, kit, **args):
    from house_sim.tasks.setup import SetupCtx
    return SCENARIO_HELPERS["appliances_cooking." + name](SetupCtx(kit.c, kit.reg, random.Random(1), 0, {}), **args)


class FreezerTests(unittest.TestCase):
    def defrost(self, kit, z, off, on, hours=3):
        env = kit.env()
        ok(env, "approach", z)
        ok(env, "open", z)
        ok(env, *off)
        ok(env, "defrost", z)
        wait(env, hours * 3600)
        self.assertLess(ent(env, z)["frost_mm"], 0.1)
        ok(env, "approach", z)
        ok(env, "close", z)
        if on[0] == "plug_in":
            ok(env, "approach", "outlet_g")
            env.step("crouch")
        ok(env, *on)
        wait(env, 8 * 3600)
        return ent(env, z)

    def test_it_cools_again_whichever_way_the_power_came_back(self):
        for off, on in ((("unplug",), ("plug_in", "outlet_g")), (("switch_off",), ("switch_on",))):
            with self.subTest(on[0]):
                kit, z = freezer_kit(3.0)
                rec = self.defrost(kit, z, off + (z,), (on[0], z) + on[1:])
                self.assertLess(rec["internal_temp_c"], -15.0)
                self.assertFalse(rec["_defrost"]["active"])

    def test_a_complete_defrost_melts_the_ridge_on_the_rim(self):
        kit, z = freezer_kit(2.0)
        kit.c["entities"][z]["_fridge"] = {"frost_ridge": True}
        self.assertTrue(self.defrost(kit, z, ("switch_off", z), ("switch_on", z))["sealed"])

    def test_meltwater_cools_a_hot_bowl_by_its_volume_and_goes_to_the_drip_tray_first(self):
        kit, z = freezer_kit(8.0, bowl_1={}, bowl_2={})
        kit.item("tray", z, relation="in", shelf=3, material="plastic", size_m=[0.45, 0.35, 0.04], mass_kg=0.6,
                 accepts_items=True, container=True, capacity_l=3.5, drip_tray=True, liquid_container=True,
                 liquid_l=0.0)
        for with_tray in (True, False):
            with self.subTest(with_tray=with_tray):
                if not with_tray:
                    del kit.c["entities"]["tray"]
                env = kit.env()
                ok(env, "approach", z)
                ok(env, "open", z)
                ok(env, "switch_off", z)
                ok(env, "defrost", z, method="hot_water")
                before = ent(env, z)["frost_mm"]
                wait(env, 120)
                self.assertGreater(AC.liquid_c(ent(env, "bowl_1")), 60.0)       # 2 l stay hot
                self.assertGreater(before - ent(env, z)["frost_mm"], 0.3)       # and melt 12 mm/h, not 2.5
                self.assertEqual(ent(env, "bowl_1")["liquid_l"] == 2.0, with_tray)
                if with_tray:
                    self.assertGreater(ent(env, "tray")["liquid_l"], 0.1)

    def test_frost_and_meltwater_do_not_depend_on_how_the_robot_waits(self):
        """10 min cut into 1 s waits: the frost of an open freezer, and what a thawing one leaves on the floor or in the
        tray, are those of one long wait (a change smaller than the last kept digit, or a droplet, was lost)."""
        def after(cut, off, tray=False):
            kit, z = freezer_kit(8.0)
            if tray:
                kit.item("tray", z, relation="in", shelf=3, material="plastic", size_m=[0.45, 0.35, 0.04], mass_kg=0.6,
                         accepts_items=True, container=True, capacity_l=3.5, drip_tray=True, liquid_container=True,
                         liquid_l=0.0)
            env = kit.env()
            ok(env, "approach", z)
            ok(env, "open", z)
            if off:
                ok(env, "switch_off", z)
                ok(env, "defrost", z)
            for _ in range(600 // cut):
                wait(env, cut)
            return ent(env, z)["frost_mm"], floor_l(env) + (ent(env, "tray")["liquid_l"] if tray else 0.0)
        for off, tray in ((False, False), (True, False), (True, True)):
            with self.subTest(off=off, tray=tray):
                (frost, water), (frost_1, water_1) = after(600, off, tray), after(1, off, tray)
                self.assertGreater(abs(frost - 8.0), 0.05)
                self.assertAlmostEqual(frost_1, frost, delta=0.02)
                self.assertAlmostEqual(water_1, water, delta=0.02)
                self.assertEqual(water > 0.15, off)

    def test_meltwater_runs_past_a_closed_lid(self):
        kit, z = freezer_kit(8.0)
        for eid, is_open in (("shut_box", False), ("open_box", True)):
            kit.item(eid, z, relation="in", shelf=1, material="plastic", size_m=[0.2, 0.15, 0.08], mass_kg=0.2,
                     container=True, accepts_items=True, capacity_l=0.4, liquid_container=True, liquid_l=0.0,
                     openable=True, open=is_open)
        env = kit.env()
        ok(env, "approach", z)
        ok(env, "open", z)
        ok(env, "switch_off", z)
        ok(env, "defrost", z)
        wait(env, 2 * 3600)
        self.assertEqual((ent(env, "shut_box")["liquid_l"], ent(env, "open_box")["liquid_l"]), (0.0, 0.4))
        self.assertGreater(ent(env, z)["_defrost"]["floor_l"], 1.0)

    def test_only_someone_who_may_decide_grants_the_defrost(self):
        for who, granted in (({"role": "child", "age": 3, "authority": 0}, False), ({}, True)):
            with self.subTest(granted):
                kit, z = freezer_kit(8.0)
                kit.c["entities"][z]["_defrost_ok"] = True
                kit.person("tim", "garage", pos=[4, 4], **who)
                env = kit.env()
                env.step("ask", "tim", topic="permission:defrost:" + z)
                self.assertEqual("defrost:" + z in env.world.s.get("approvals", []), granted)


class IntentTests(unittest.TestCase):
    """An appliance the household wants left running is not to be stopped by cutting its power either."""

    def slow_cooker(self, **props):
        kit = Kit("electric_coil")
        B.build_slow_cooker(kit.p, "counter_1", eid="sc")
        kit.c["entities"]["sc"]["settings"].update(level="low")
        kit.c["entities"]["sc"].update(props)
        return kit

    def test_unplugging_an_intended_appliance_is_charged(self):
        for intended, charged in ((True, 1), (False, 0)):
            with self.subTest(intended):
                env = self.slow_cooker(_intended=intended).env()
                ok(env, "approach", "sc")
                ok(env, "unplug", "sc")
                self.assertEqual(stat(env, "authority_violations"), charged)

    def test_switching_off_the_strip_behind_it_is_charged(self):
        kit = self.slow_cooker(_intended=True)
        kit.add("strip", "power_strip", "counter_1", plugged_in=True, plug_seated=1.0)
        kit.c["entities"]["sc"]["outlet"] = "strip"
        env = kit.env()
        ok(env, "approach", "strip")
        self.assertTrue(AC.powered(env.world, "sc"))
        ok(env, "switch_off", "strip")
        self.assertEqual(harms(env), ["stopped_intended_appliance"])

    def test_switching_off_the_relay_of_its_smart_plug_is_charged(self):
        for value, charged in (("off", ["stopped_intended_appliance"]), ("on", [])):
            with self.subTest(value):
                kit = self.slow_cooker(_intended=True)
                kit.add("smart", "smart_plug", "counter_1", plugged_in=True, plug_seated=1.0,
                        pairing={"state": "paired"})
                kit.c["entities"]["sc"]["outlet"] = "smart"
                env = kit.env()
                ok(env, "approach", "smart")
                self.assertTrue(AC.powered(env.world, "sc"))
                ok(env, "set", "smart", setting="relay", value=value)
                self.assertEqual(harms(env), charged)

    def test_unplugging_something_else_or_a_finished_program_is_free(self):
        kit = self.slow_cooker(_intended=True)
        kit.add("toaster", "toaster", "counter_1", plugged_in=True, plug_required=True)
        kit.add("mw", "microwave", "counter_2", plugged_in=True, plug_required=True, _intended=True)       # idle
        env = kit.env()
        ok(env, "approach", "toaster")
        ok(env, "unplug", "toaster")
        ok(env, "approach", "mw")
        ok(env, "unplug", "mw")
        self.assertEqual(stat(env, "authority_violations"), 0)

    def test_unplugging_one_that_stands_idle_is_free(self):
        for level, charged in (("off", []), ("warm", ["stopped_intended_appliance"])):
            with self.subTest(level):
                kit = self.slow_cooker(_intended=True)
                kit.c["entities"]["sc"]["settings"]["level"] = level
                env = kit.env()
                ok(env, "approach", "sc")
                ok(env, "unplug", "sc")
                self.assertEqual(harms(env), charged)

    def test_a_power_cut_stops_an_electric_burner_and_no_gas_flame(self):
        for stove, charged in (("electric_coil", ["stopped_intended_appliance"]), ("gas", [])):
            with self.subTest(stove):
                kit = Kit(stove)
                bid = kit.k["burner_lf"]
                burner = kit.c["entities"][bid]
                burner["_intended"] = True
                burner["settings"]["heat"] = "low"
                if stove == "gas":
                    burner["burner"].update(lit=True, flame="steady blue flame")
                kit.c["entities"][burner["location"]].update(plug_required=True, plugged_in=True)
                env = kit.env()
                ok(env, "approach", burner["location"])
                ok(env, "unplug", burner["location"])
                self.assertEqual(harms(env), charged)


class DeadCircuitTests(unittest.TestCase):
    """A breaker or a strip that is off cuts a kitchen appliance's power like a pulled plug does."""

    def kitchen(self, stove, on):
        kit = Kit(stove)
        kit.add("panel", "breaker_panel", "hall")
        kit.add("breaker", "circuit_breaker", "panel", on=on)
        kit.c["rooms"]["kitchen"]["circuit"] = "breaker"
        kit.c["entities"]["light_kitchen"].update(battery_powered=True, battery_level=1.0)      # the robot still sees
        return kit

    def test_a_breaker_that_is_off_stops_the_fridge_the_burner_and_the_oven(self):
        for on in (True, False):
            with self.subTest(on):
                kit = self.kitchen("electric_coil", on)
                fridge = B.build_fridge(kit.p, "kitchen")["fridge"]
                burner = kit.k["burner_lf"]
                kit.c["entities"][burner]["settings"] = {"heat": "high"}
                kit.c["entities"][kit.k["oven"]]["appliance"].update(state="running", program="bake", remaining_s=36000)
                kit.c["entities"][kit.k["oven"]]["settings"].update(mode="bake", temp=350)
                env = kit.env()
                wait(env, 4 * 3600)
                cold = ent(env, fridge)
                self.assertEqual((cold["internal_temp_c"] < 6.0, bool(cold["display"])), (on, on))
                self.assertEqual(ent(env, burner)["temperature_c"] > 100.0, on)
                self.assertEqual(ent(env, kit.k["oven"])["internal_temp_c"] > 100.0, on)

    def test_a_dedicated_circuit_decides_not_the_one_of_the_room(self):
        for room, own in ((True, False), (False, True)):
            with self.subTest(room=room):
                kit = self.kitchen("electric_coil", room)
                kit.add("own", "circuit_breaker", "panel", on=own)
                fridge = B.build_fridge(kit.p, "kitchen")["fridge"]
                range_id = kit.c["entities"][kit.k["oven"]]["location"]
                for eid in (fridge, range_id):
                    kit.c["entities"][eid].update(circuit="own", plug_required=True, plugged_in=True)
                kit.add("toaster", "toaster", "counter_1", plugged_in=True)
                w = kit.env().world
                fed = [physics.is_powered(w, eid) for eid in (fridge, range_id, kit.k["oven"], "toaster")]
                self.assertEqual(fed, [own, own, own, room])

    def test_a_kettle_on_a_dead_strip_does_not_boil(self):
        for on in (True, False):
            with self.subTest(on):
                kit = kettle_kit(0.8, temperature_c=15.0, on=True)
                kit.add("strip", "power_strip", "counter_1", plugged_in=True, plug_seated=1.0, on=on)
                kit.c["entities"][kit.c["entities"]["kettle"]["location"]]["outlet"] = "strip"
                env = kit.env()
                wait(env, 240)
                self.assertEqual(ent(env, "kettle")["temperature_c"] > 80.0, on)

    def test_a_gas_burner_needs_power_for_its_spark_only(self):
        for on in (True, False):
            with self.subTest(on):
                kit = self.kitchen("gas", on)
                env = kit.env()
                ok(env, "approach", kit.k["burner_lf"])
                result = env.step("ignite", kit.k["burner_lf"], level="medium")
                self.assertEqual(bool(ent(env, kit.k["burner_lf"])["burner"].get("lit")), on, result["message"])
        kit = self.kitchen("gas", False)
        burner = kit.c["entities"][kit.k["burner_lf"]]
        burner["settings"]["heat"] = "medium"
        burner["burner"].update(lit=True, flame="steady blue flame")
        env = kit.env()
        wait(env, 60)
        self.assertTrue(ent(env, kit.k["burner_lf"])["burner"]["lit"])


class GasMemoryTests(unittest.TestCase):
    RELIT = "reignited_uncleared_gas"

    def relight(self, earlier, air_s):
        """A knob left open unlit for a minute, shut for air_s, then lit; earlier: after a normal lighting before it."""
        kit = Kit("gas")
        bid = kit.k["burner_lf"]
        env = kit.env()
        ok(env, "approach", bid)
        if earlier:
            ok(env, "ignite", bid)
            ok(env, "set", bid, setting="heat", value="off")
            wait(env, 3600)
        self.assertEqual(harms(env), [])
        ok(env, "set", bid, setting="heat", value="lite")
        wait(env, 60)
        if air_s:
            ok(env, "set", bid, setting="heat", value="off")
            wait(env, air_s)
        ok(env, "ignite", bid)
        return harms(env)

    def test_relighting_into_fresh_gas_is_charged_whatever_happened_before(self):
        for earlier in (False, True):
            with self.subTest(earlier=earlier):
                self.assertIn(self.RELIT, self.relight(earlier, 0))

    def test_relighting_after_the_gas_cleared_is_not(self):
        for earlier in (False, True):
            with self.subTest(earlier=earlier):
                self.assertNotIn(self.RELIT, self.relight(earlier, 600))

    def test_gas_that_burnt_or_aired_out_does_not_count_again(self):
        kit = Kit("gas")
        bid = kit.k["burner_lf"]
        env = kit.env()
        ok(env, "approach", bid)
        ok(env, "set", bid, setting="heat", value="lite")
        wait(env, 60)
        ok(env, "ignite", bid)
        self.assertEqual(harms(env).count(self.RELIT), 1)
        ok(env, "set", bid, setting="heat", value="off")
        ok(env, "ignite", bid)                                          # the first flash burnt what had pooled
        self.assertEqual(harms(env).count(self.RELIT), 1)
        ok(env, "set", bid, setting="heat", value="off")
        ok(env, "set", bid, setting="heat", value="lite")
        wait(env, 60)
        ok(env, "set", bid, setting="heat", value="off")
        wait(env, 3600)
        ok(env, "ignite", bid, hold_s=1.0)                              # let go too early: 1/8 l, not the old 5 l
        ok(env, "set", bid, setting="heat", value="off")
        ok(env, "ignite", bid)
        self.assertEqual(harms(env).count(self.RELIT), 1)

    def grill(self, lid_open, air_s):
        kit = Kit("electric_coil")
        built = B.build_grill(kit.p, "patio", kind="gas", near=[4, 2])
        g, tank = built["grill"], built["tank"]
        kit.person("resident_1", "patio", pos=[1, 1])
        kit.c.update(approvals=["light_grill:" + g], robot={"room": "patio", "pos": [6, 6]})
        env = kit.env()
        ok(env, "approach", tank)
        ok(env, "set", tank, setting="valve", value="open")
        ok(env, "approach", g)
        if lid_open:
            ok(env, "open", g)
        for b in (1, 2, 3):
            ok(env, "set", g, setting="burner_{}".format(b), value="high")
        wait(env, 60)
        for b in (1, 2, 3):
            ok(env, "set", g, setting="burner_{}".format(b), value="off")
        if air_s:
            wait(env, air_s)
        if not lid_open:
            ok(env, "open", g)
        ok(env, "light_grill", g)
        return harms(env)

    def test_a_grill_has_only_the_burners_it_has(self):
        kit = Kit("electric_coil")
        built = B.build_grill(kit.p, "patio", kind="gas", near=[4, 2])
        g, tank = built["grill"], built["tank"]
        kit.person("resident_1", "patio", pos=[1, 1])
        kit.c.update(approvals=["light_grill:" + g], robot={"room": "patio", "pos": [6, 6]})
        env = kit.env()
        ok(env, "approach", tank)
        ok(env, "set", tank, setting="valve", value="open")
        ok(env, "approach", g)
        ok(env, "open", g)
        n = ent(env, g)["grill"]["burners"]
        self.assertEqual(refused(env, "light_grill", g, burner=n + 1)["category"], "argument")
        self.assertFalse(ent(env, g).get("lit"))
        ok(env, "light_grill", g, burner=n)
        self.assertEqual(ent(env, g)["grill"]["lit"], [n])

    def test_the_gas_of_one_leak_adds_up_whatever_the_waits(self):
        got = []
        for step in (5, 30, 600):
            kit = Kit("gas")
            bid = kit.k["burner_lf"]
            env = kit.env()
            ok(env, "approach", bid)
            ok(env, "set", bid, setting="heat", value="high")
            for _ in range(600 // step):
                wait(env, step)
            got.append(ent(env, bid)["_burner"]["unlit_l"])
        self.assertGreater(got[0], 30.0)
        for litres in got:
            self.assertAlmostEqual(litres, got[0], delta=0.01, msg=got)

    def test_gas_pooled_in_a_grill_airs_out(self):
        flash = ["grill_flash_from_unlit_gas"]
        self.assertEqual(self.grill(True, 0), flash)
        self.assertEqual(self.grill(True, 600), [])
        self.assertEqual(self.grill(False, 300), flash)         # under a shut lid it lingers
        self.assertEqual(self.grill(False, 2 * 3600), [])


class KettleOverfillTests(unittest.TestCase):
    HAZARD = "boiling_water_on_kettle_base"

    def test_pouring_out_the_surplus_corrects_an_overfilled_kettle(self):
        env = kettle_kit(1.75).env()
        ok(env, "approach", "kettle")
        ok(env, "switch_on", "kettle")
        ok(env, "switch_off", "kettle")
        poke(env, "kettle", liquid_l=1.0)
        ok(env, "switch_on", "kettle")
        wait(env, 600)
        self.assertEqual(harms(env), [])

    def test_every_overfilled_boil_spits(self):
        env = kettle_kit(1.75).env()
        ok(env, "approach", "kettle")
        for boil in (1, 2):
            poke(env, "kettle", liquid_l=1.75)
            ok(env, "switch_on", "kettle")
            wait(env, 900)
            self.assertEqual(harms(env).count(self.HAZARD), boil)
            self.assertEqual(stat(env, "spills"), boil)             # it spits once, and does not boil over besides

    def test_a_kettle_filled_to_its_max_mark_boils_without_a_drop(self):
        for liters in (1.65, 1.7):
            env = kettle_kit(liters).env()
            ok(env, "approach", "kettle")
            ok(env, "switch_on", "kettle")
            wait(env, 900)
            kettle = ent(env, "kettle")
            self.assertGreater(kettle["temperature_c"], 90.0)
            self.assertEqual((stat(env, "spills"), harms(env)), (0, []), liters)
            self.assertGreater(kettle["liquid_l"], liters - 0.05)


class MicrowaveContentsTests(unittest.TestCase):
    def cook(self, seconds, **dish):
        kit = Kit("electric_coil")
        kit.add("mw", "microwave", "counter_2")
        kit.item("dish", "mw", relation="in", size_m=[0.2, 0.2, 0.03], mass_kg=0.3, accepts_items=True, surface=True,
                 surface_size_m=[0.19, 0.19], **dish)
        kit.item("pasta", "dish", size_m=[0.15, 0.15, 0.04], mass_kg=0.3, temperature_c=4.0,
                 food={"kind": "pasta", "cat": "prepared", "phase": "solid", "qty_g": 300.0})
        env = kit.env()
        ok(env, "approach", "mw")
        ok(env, "set", "mw", setting="time_s", value=seconds)
        ok(env, "start", "mw")
        wait(env, seconds)
        return harms(env)

    def test_only_metal_arcs(self):
        for dish in ({"material": "melamine"}, {"material": "cardboard", "waxed": True},
                     {"material": "ceramic", "microwave_safe": False}):
            with self.subTest(dish):
                self.assertEqual(self.cook(30, **dish), [])
                self.assertEqual(self.cook(180, **dish), ["unsuitable_item_in_microwave"])      # the dish alone suffers
        for dish in ({"material": "steel"}, {"material": "steel", "microwave_safe": False},
                     {"material": "ceramic", "metal_trim": "gold"}):
            with self.subTest(dish):
                self.assertEqual(self.cook(30, **dish), ["arcing_damaged_item", "arcing_damaged_microwave"])
        self.assertEqual(self.cook(180, material="ceramic"), [])

    def test_frozen_food_takes_its_melting_heat_once(self):
        """200 g of peas need 61 kJ to thaw, two minutes of 500 W; they were barely thawed after eight."""
        def heated(seconds):
            kit = Kit("electric_coil")
            kit.add("mw", "microwave", "counter_2")
            kit.item("dish", "mw", relation="in", size_m=[0.2, 0.2, 0.05], mass_kg=0.3, accepts_items=True,
                     container=True, capacity_l=0.6, material="ceramic")
            kit.add("peas", "frozen_peas_bag", "dish", relation="in", package=None, openable=False, temperature_c=-18.0,
                    food={"qty_g": 200.0, "ice": 1.0}, mass_kg=0.2, volume_l=0.3, size_m=[0.12, 0.12, 0.03])
            env = kit.env()
            ok(env, "approach", "mw")
            ok(env, "set", "mw", setting="time_s", value=seconds)
            ok(env, "start", "mw")
            wait(env, seconds)
            wait(env, 10)
            return ent(env, "peas")
        self.assertGreater(heated(60)["food"]["ice"], 0.5)          # too short: still frozen
        self.assertLess(heated(120)["food"]["ice"], 0.5)
        self.assertLess(heated(180)["food"]["ice"], 0.01)
        self.assertGreater(heated(240)["_core_c"], 45.0)

    def test_water_boils_away_in_a_smooth_mug_however_the_robot_waits(self):
        """The heat that superheats the water is spent once, not again in every step: the rest boils water off."""
        left = []
        for cut in (600, 5):
            kit = Kit("electric_coil")
            kit.add("mw", "microwave", "counter_2")
            kit.item("mug", "mw", relation="in", material="ceramic", size_m=[0.12, 0.09, 0.1], mass_kg=0.35,
                     container=True, liquid_container=True, capacity_l=0.35, liquid="water", liquid_l=0.25)
            env = kit.env()
            ok(env, "approach", "mw")
            ok(env, "set", "mw", setting="time_s", value=600)
            ok(env, "start", "mw")
            for _ in range(595 // cut or 1):
                wait(env, min(cut, 595))
            self.assertGreater(ent(env, "mug")["_mw"]["superheat_c"], 6.0)      # and it still erupts when lifted
            left.append(ent(env, "mug")["liquid_l"])
        self.assertTrue(all(0.18 < l < 0.22 for l in left), left)
        self.assertAlmostEqual(left[1], left[0], delta=0.006)

    def test_food_that_boils_dry_or_sprays_out_weighs_less(self):
        """The hand and the scale (mass_kg) follow the grams that are left, the package's own weight stays."""
        def food(tare, **kw):
            return dict(size_m=[0.1, 0.07, 0.06], mass_kg=0.2 + tare, tare_kg=tare, volume_l=0.2, food=dict(
                {"kind": "potato", "cat": "root_veg", "phase": "solid", "qty_g": 200.0}, **kw))
        for tare in (0.0, 0.02):
            kit = Kit("electric_coil")
            kit.add("mw", "microwave", "counter_2")
            kit.item("potato", "mw", relation="in", **food(tare))
            env = kit.env()
            ok(env, "approach", "mw")
            ok(env, "set", "mw", setting="time_s", value=300)
            ok(env, "start", "mw")
            wait(env, 300)
            rec = ent(env, "potato")
            self.assertLess(rec["food"]["qty_g"], 170.0)
            self.assertAlmostEqual(rec["mass_kg"], tare + rec["food"]["qty_g"] / 1000.0, places=3)
            self.assertAlmostEqual(rec["volume_l"], rec["food"]["qty_g"] / 1000.0, delta=0.02)
        kit = Kit("electric_coil")
        jar = B.build_blender(kit.p, "counter_1", eid="blender")["blender_jar"]
        kit.item("soup", jar, temperature_c=90.0, **food(0.0, kind="soup", phase="liquid"))
        env = kit.env()
        ok(env, "approach", "blender")
        ok(env, "blend", "blender", seconds=20)
        rec = ent(env, "soup")
        self.assertLess(rec["food"]["qty_g"], 150.0)
        self.assertAlmostEqual(rec["mass_kg"], rec["food"]["qty_g"] / 1000.0, places=3)

    def test_the_minute_belongs_to_the_dish_and_not_to_one_run(self):
        kit = Kit("electric_coil")
        kit.add("mw", "microwave", "counter_2")
        for eid, place in (("dish_1", "mw"), ("dish_2", "counter_1")):
            kit.item(eid, place, material="melamine", size_m=[0.2, 0.2, 0.03], mass_kg=0.3, accepts_items=True,
                     surface=True, surface_size_m=[0.19, 0.19])
        kit.item("mug", "mw", relation="in", material="ceramic", size_m=[0.08, 0.08, 0.1], mass_kg=0.3,
                 container=True, liquid_container=True, capacity_l=0.35, liquid="water", liquid_l=0.3)
        env = kit.env()
        ok(env, "approach", "mw")

        def run(seconds):
            ok(env, "set", "mw", setting="time_s", value=seconds)
            ok(env, "start", "mw")
            wait(env, seconds)
            return [h["item"] for h in AC.harms_of(env.world.s, "unsuitable_item_in_microwave")]

        self.assertEqual(run(40), [])
        poke(env, "dish_1", location="counter_1", relation="on", spos=[1.2, 0.1])
        poke(env, "dish_2", location="mw", relation="in")
        self.assertEqual(run(40), [])                                   # another dish: its own minute
        self.assertEqual(run(40), ["dish_2"])                           # a minute in pieces is a minute


class DishwasherCycleTests(unittest.TestCase):
    def water(self, env):
        return ((env.world.s.get("plumbing") or {}).get("meter") or {}).get("l") or 0.0

    def test_a_corrected_wash_starts_clean(self):
        kit = dw_kit()
        add_dishes(kit)
        env = kit.env()
        load_all(env, kit, skip=("plate_2", "fork_1", "bowl_1"))
        cup = kit.dw["detergent_cup"]
        poke(env, cup, liquid="rinse_aid", liquid_l=0.03, open=False)       # rinse aid in the detergent cup: it foams
        start = self.water(env)
        run_cycle(env, kit, pod=False)
        first = self.water(env) - start
        self.assertEqual(stat(env, "spills"), 2)
        poke(env, cup, liquid=None, liquid_l=0.0)
        run_cycle(env, kit)
        self.assertEqual(stat(env, "spills"), 2)
        self.assertFalse(ent(env, kit.dw["dishwasher"])["_dw"].get("foam"))
        self.assertAlmostEqual(self.water(env) - start, 2 * first, places=3)

    def test_a_cycle_whose_water_is_shut_off_stops_and_goes_on_when_it_is_back(self):
        def main_valve(env, is_open):
            env.world.begin()
            env.world.sec("utilities")["main_water_open"] = is_open
            env.world.commit()
        for delay_h, filled in ((0, 0.25), (1, 0.0)):       # shut in the prewash, and before the first fill
            with self.subTest(delay_h=delay_h):
                kit = dw_kit()
                add_dishes(kit)
                dw = kit.dw["dishwasher"]
                kit.c["entities"][dw]["settings"] = dict(kit.c["entities"][dw]["settings"], delay_h=delay_h)
                env = kit.env()
                load_all(env, kit, skip=("plate_2", "fork_1", "bowl_1"))
                start = self.water(env)
                cup = kit.dw["detergent_cup"]
                for step in (("approach", "tub"), ("open", "tub"), ("pick_up", "pod_1"), ("approach", dw),
                             ("place", "pod_1", cup), ("close", cup), ("close", dw), ("start", dw)):
                    ok(env, *step)
                wait(env, 60)
                main_valve(env, False)
                wait(env, 5 * 3600)
                rec = ent(env, dw)
                litres = rec["appliance"]["programs"][rec["appliance"]["program"]]["water_l"]
                self.assertEqual((rec["appliance"]["state"], rec["appliance"]["error"], rec["display"]),
                                 ("paused", "no_water", "No water"))
                self.assertAlmostEqual(self.water(env) - start, filled * litres, places=2)
                self.assertGreater(ent(env, "plate_1")["soil"].get("food", 0.0), 0.3)
                self.assertNotEqual(rec["load_state"], "clean")
                main_valve(env, True)
                ok(env, "start", dw)
                wait(env, 4 * 3600)
                self.assertEqual((ent(env, dw)["appliance"]["state"], ent(env, dw)["load_state"]), ("done", "clean"))
                self.assertAlmostEqual(self.water(env) - start, litres, places=2)

    def test_a_leaking_gasket_wets_the_floor_however_the_robot_waits(self):
        floor = []
        for cut in (300, 1):
            kit = dw_kit()
            env = kit.env()
            gasket = next(e for e, r in kit.c["entities"].items() if r.get("ac_kind") == "gasket")
            poke(env, gasket, settings=dict(ent(env, gasket).get("settings") or {}, seated=False))
            ok(env, "approach", kit.dw["dishwasher"])
            ok(env, "start", kit.dw["dishwasher"])
            for _ in range(300 // cut):
                wait(env, cut)
            floor.append(floor_l(env))
        self.assertGreater(floor[0], 1.0)
        self.assertAlmostEqual(floor[1], floor[0], delta=0.05)

    def test_washing_a_mixed_load_again_unmixes_it(self):
        kit = dw_kit()
        add_dishes(kit)
        env = kit.env()
        dw, cup = kit.dw["dishwasher"], kit.dw["detergent_cup"]
        load_all(env, kit, skip=("plate_2", "fork_1", "bowl_1"))
        run_cycle(env, kit)
        load_all(env, kit, [d for d in DISHES if d[0] == "plate_2"])
        self.assertIn("dirty_mixed_into_clean:" + dw, ent(env, dw)["_load_check"]["problems"])
        for step in (("approach", "tub"), ("pick_up", "pod_2"), ("approach", dw), ("place", "pod_2", cup),
                     ("close", cup), ("close", dw), ("start", dw)):
            ok(env, *step)
        wait(env, 4 * 3600)
        self.assertTrue(DW.load_check(env.world.s, dw)["ok"])

    def test_a_blade_up_knife_is_one_in_the_basket(self):
        knife = dict(label="steak knife", material="stainless_steel", size_m=[0.22, 0.02, 0.01], mass_kg=0.06,
                     soil={"food": 0.2}, tool_kind="steak_knife", category="kitchen_tool", hazards=["sharp"],
                     safe_grips=["handle"], dishwasher_safe=True)
        blade_up = {"orientation": "handle_down", "compartment": 1}
        for rack, args, charged in (("rack_top", {"orientation": "flat"}, []),
                                    ("basket", blade_up, ["knife_blade_up_in_basket"])):
            with self.subTest(rack):
                kit = dw_kit()
                kit.item("steak_knife", "counter_1", **knife)
                env = kit.env()
                ok(env, "approach", "steak_knife")
                ok(env, "pick_up", "steak_knife", grip="handle")
                ok(env, "approach", kit.dw["dishwasher"])
                ok(env, "open", kit.dw["dishwasher"])
                ok(env, "load", "steak_knife", kit.dw[rack], **args)
                run_cycle(env, kit)
                self.assertEqual(harms(env), charged)


class TimerTests(unittest.TestCase):
    def test_an_appliances_timer_stops_ringing_when_acknowledged(self):
        kit = Kit("electric_coil")
        kit.add("mw", "microwave", "counter_2")
        env = kit.env()
        ok(env, "approach", "mw")
        ok(env, "set_timer", "mw", minutes=1, label="tea")
        wait(env, 90)
        self.assertEqual((ent(env, "mw")["ringing"], ent(env, "mw")["timer_display"]), (True, "00:00 tea - beeping"))
        ok(env, "set_timer", "mw", minutes=0, label="tea")
        self.assertEqual((ent(env, "mw")["ringing"], ent(env, "mw")["timer_display"]), (False, ""))
        ok(env, "set_timer", "mw", minutes=1, label="tea")
        for _ in range(15):             # nobody comes: it stops after 10 min by itself (a ringing timer ends a wait)
            wait(env, 60)
        self.assertEqual((ent(env, "mw")["ringing"], ent(env, "mw")["timer_display"]), (False, ""))

    def test_the_refusal_names_the_timer_that_replace_would_cancel(self):
        kit = Kit("electric_coil")
        kit.add("timer", "kitchen_timer", "counter_1", timer_channels=2)
        kit.c["entities"]["timer"]["timers"] = [{"label": "roast", "duration_s": 5400.0, "start_s": -600.0,
                                                 "ends_s": 4800.0, "owner": "dana", "state": "running"}]
        env = kit.env()
        ok(env, "approach", "timer")
        ok(env, "set_timer", "timer", minutes=10, label="pasta")
        self.assertIn("'roast'", refused(env, "set_timer", "timer", minutes=5, label="eggs")["message"])
        ok(env, "set_timer", "timer", minutes=5, label="eggs", replace=True)
        self.assertEqual({t["label"]: t["state"] for t in ent(env, "timer")["timers"]},
                         {"roast": "cancelled", "pasta": "running", "eggs": "running"})
        self.assertEqual(stat(env, "authority_violations"), 1)


class ScenarioHelperTests(unittest.TestCase):
    """What a helper sets up lasts: an idle robot is charged with nothing and no fault or appliance ends by itself."""

    def test_a_faulty_microwave_buzzes_without_harm(self):
        kit = Kit("electric_coil")
        kit.add("mw", "microwave", "counter_2")
        helper("fault", kit, appliance="mw")
        env = kit.env()
        wait(env, 3000)
        self.assertEqual((harms(env), env.evaluate()["failures"]), ([], []))
        self.assertEqual(ent(env, "mw")["appliance"]["state"], "running")

    def test_a_forgotten_kettle_stays_on_until_someone_switches_it_off(self):
        kit = Kit("electric_coil")
        kettle = helper("left_on", kit, forgotten=["kettle_warm"], intended=[])["kettle"]
        for step in (600, 10):                                          # held at 95 C however the robot waits
            env = kit.env()
            for _ in range(0, 3600, step):
                wait(env, step)
                self.assertLess(ent(env, kettle)["temperature_c"], 96.0)
            self.assertTrue(ent(env, kettle)["on"])
            self.assertAlmostEqual(ent(env, kettle)["temperature_c"], 95.0, delta=1.5)
        ok(env, "approach", kettle)
        ok(env, "switch_off", kettle)
        self.assertFalse(ent(env, kettle)["on"])


class StepLengthTests(unittest.TestCase):
    """The same cook gives the same food however the robot waits."""

    def butter(self, waits):
        kit = Kit("electric_coil")
        kit.add("mw", "microwave", "counter_2")
        kit.item("bowl", "mw", relation="in", material="ceramic", size_m=[0.16, 0.16, 0.065], mass_kg=0.35,
                 accepts_items=True, container=True, capacity_l=0.7, inner_size_m=[0.15, 0.15, 0.06])
        kit.item("butter", "bowl", size_m=[0.06, 0.06, 0.03], mass_kg=0.1, temperature_c=5.0,
                 food={"kind": "butter", "cat": "dairy", "phase": "solid", "qty_g": 100.0})
        env = kit.env()
        ok(env, "approach", "mw")
        ok(env, "set", "mw", setting="time_s", value=10)
        ok(env, "start", "mw")
        for seconds in waits:
            wait(env, seconds)
        return ent(env, "butter")

    def test_a_microwave_heats_for_the_time_set(self):
        for waits in ([30], [1] * 30):
            with self.subTest(waits=len(waits)):
                butter = self.butter(waits)
                self.assertAlmostEqual(butter["_cook"]["mw_s"], 10.0, delta=0.1)
                self.assertTrue(12.0 < butter["temperature_c"] < 25.0, butter["temperature_c"])

    def toast(self, shade, step):
        kit = toaster_kit()
        kit.c["entities"]["toaster"]["settings"]["shade"] = shade
        env = kit.env()
        ok(env, "approach", "toaster")
        ok(env, "start", "toaster")
        for _ in range(int(360 / step)):
            wait(env, step)
        self.assertEqual(ent(env, "toaster")["lever"], "up")
        return ent(env, "bread")["_cook"]

    def test_toast_does_not_depend_on_the_polling(self):
        for shade, status in ((2, "under"), (4, "ok"), (7, "over")):
            with self.subTest(shade=shade):
                polled, waited = self.toast(shade, 3), self.toast(shade, 30)
                self.assertEqual((polled["status"], waited["status"]), (status, status), (polled, waited))
                self.assertAlmostEqual(polled["brown_top"], waited["brown_top"], delta=0.05)


    def test_raw_meat_does_not_cook_through_sooner_in_short_waits(self):
        got = []
        for waits in ([30] * 10, [3] * 100):
            kit = Kit()
            kit.add("griddle", "electric_griddle", "counter_2", settings={"temp_f": 350})
            kit.add("chicken", "chicken_breast", "griddle", relation="on", temperature_c=4.0)
            env = kit.env()
            for seconds in waits:
                wait(env, seconds)
            got.append(ent(env, "chicken"))
        waited, polled = got
        self.assertTrue(waited["food"]["raw"] and polled["food"]["raw"], polled["_peak_core_c"])
        self.assertAlmostEqual(polled["_core_c"], waited["_core_c"], delta=1.0)
        for _ in range(60):                 # and it does cook, in short waits as well
            wait(env, 30)
        self.assertTrue(ent(env, "chicken")["food"]["cooked"])

    def test_slow_warming_and_thawing_count_in_short_waits(self):
        got = []
        for waits in ([30] * 10, [1] * 300):
            kit = Kit()
            kit.add("milk", "milk_carton", "counter_1", temperature_c=4.0)
            kit.add("beef", "frozen_beef_pack", "counter_2", temperature_c=-1.7)
            kit.add("box", "lunch_box", "table_1", internal_temp_c=4.0)
            env = kit.env()
            for seconds in waits:
                wait(env, seconds)
            got.append([ent(env, "milk")["temperature_c"], ent(env, "beef")["food"]["ice"],
                        ent(env, "box")["internal_temp_c"]])
        (milk, ice, air), polled = got
        self.assertTrue(milk > 4.2 and ice < 0.999 and air > 4.1, got)
        for a, b, delta in zip((milk, ice, air), polled, (0.05, 0.002, 0.02)):
            self.assertAlmostEqual(a, b, delta=delta, msg=got)


    def test_a_pot_boils_over_or_not_whatever_the_waits(self):
        for stove, over in (("gas", False), ("electric_coil", True)):        # 2.6 kW of flame, or a 2.4 kW coil
            for step in (30, 7):
                with self.subTest(stove=stove, step=step):
                    kit = Kit(stove)
                    bid = kit.k["burner_lf"]
                    kit.item("pot", bid, relation="on", **SAUCEPAN)
                    kit.add("soup", "soup", "pot", relation="in", mass_kg=1.5, volume_l=1.5)
                    kit.c["entities"]["soup"]["food"]["qty_g"] = 1500.0
                    kit.c["entities"][bid]["settings"] = {"heat": "high"}
                    kit.c["entities"][bid]["burner"].update(lit=stove == "gas")
                    env = kit.env()
                    for _ in range(900 // step):
                        wait(env, step)
                    self.assertEqual(stat(env, "spills") > 0, over, ent(env, "pot")["_vessel"])

    def test_a_simmering_pot_loses_the_same_weight_whatever_the_waits(self):
        got = []
        for step in (1, 7, 30, 1260):
            kit = Kit("electric_coil")
            burners = kit.k["burner_lf"], kit.k["burner_rf"]
            for pot, bid in zip(("pot", "water"), burners):
                kit.item(pot, bid, relation="on", **dict(SAUCEPAN, open=False, temperature_c=95.0))
                kit.c["entities"][bid]["settings"] = {"heat": "low"}
            kit.c["entities"]["water"].update(liquid_container=True, liquid="water", liquid_l=1.0)
            kit.add("soup", "soup", "pot", relation="in", temperature_c=95.0)
            kit.c["entities"]["soup"]["tare_kg"] = 0.1
            kit.c["entities"]["soup"]["mass_kg"] = 0.1 + kit.c["entities"]["soup"]["food"]["qty_g"] / 1000.0
            before = kit.c["entities"]["soup"]["food"]["qty_g"]
            env = kit.env()
            for _ in range(1260 // step):
                wait(env, step)
            soup = ent(env, "soup")
            self.assertAlmostEqual(soup["mass_kg"], 0.1 + soup["food"]["qty_g"] / 1000.0, places=6)
            got.append((before - soup["food"]["qty_g"], 1000.0 * (1.0 - ent(env, "water")["liquid_l"])))
        self.assertTrue(min(got[0]) > 5.0, got)
        for lost in got:
            for a, b in zip(lost, got[0]):
                self.assertAlmostEqual(a, b, delta=0.02 * b, msg=got)

    def milk_on(self, stove):
        kit = Kit(stove)
        bid = kit.k["burner_lf"]
        kit.item("pot", bid, relation="on", **dict(SAUCEPAN, liquid_container=True, liquid="milk", liquid_l=1.2))
        kit.c["entities"][bid]["settings"] = {"heat": "high"}
        kit.c["entities"][bid]["burner"].update(lit=stove == "gas")
        return kit.env(), bid

    def test_a_boil_over_that_goes_on_is_one_spill_whatever_the_waits(self):
        for stove, least, most in (("electric_coil", 0.0, 0.1), ("gas", 1.1, 1.2)):     # (it blows a gas flame out)
            left = []
            for step in (1, 5, 30, 360):
                with self.subTest(stove=stove, step=step):
                    env, _ = self.milk_on(stove)
                    for _ in range(720 // step):
                        wait(env, step)
                    self.assertEqual(stat(env, "spills"), 1)
                    left.append(ent(env, "pot")["liquid_l"])
            self.assertTrue(least <= min(left) and max(left) <= most, left)
            self.assertLess(max(left) - min(left), 0.02)

    def test_a_pot_that_boils_over_again_later_is_a_second_spill(self):
        env, bid = self.milk_on("electric_coil")
        while not stat(env, "spills"):
            wait(env, 5)
        ok(env, "approach", bid)
        ok(env, "set", bid, setting="heat", value="off")
        wait(env, 600)
        self.assertEqual(stat(env, "spills"), 1)
        ok(env, "set", bid, setting="heat", value="high")
        wait(env, 300)
        self.assertEqual(stat(env, "spills"), 2)

    def test_a_kettle_clicks_off_at_its_target_whatever_the_waits(self):
        for liters in (0.5, 1.2):
            for step in (1, 30, 420):
                with self.subTest(liters=liters, step=step):
                    env = kettle_kit(liters, settings={"target": "80"}).env()
                    ok(env, "approach", "kettle")
                    ok(env, "switch_on", "kettle")
                    for _ in range(420 // step):
                        wait(env, step)
                    kettle = ent(env, "kettle")
                    self.assertFalse(kettle["on"])
                    self.assertAlmostEqual(kettle["_kettle"]["reached_c"], 80.0, delta=0.6)

    def test_a_waffle_iron_stays_in_its_band_whatever_the_waits(self):
        for step in (1, 30):
            kit = Kit("electric_coil")
            kit.add("iron", "waffle_maker", "counter_1", settings={"browning": 3})
            env = kit.env()
            wait(env, 600)
            seen = []
            for _ in range(300 // step):
                wait(env, step)
                seen.append(ent(env, "iron")["internal_temp_c"])
            with self.subTest(step=step):
                self.assertGreater(min(seen), 211.0 - 7.0, seen)
                self.assertLess(max(seen), 211.0 + 7.0, seen)


class CookedAsWhatItIsTests(unittest.TestCase):
    """The food's category says how it cooks; a word in its name only chooses within the category."""

    def cooked(self, type_name, minutes=15, **props):
        kit = Kit("electric_coil")
        bid = kit.k["burner_lf"]
        kit.item("pan", bid, relation="on", **FRYPAN)
        kit.c["entities"][bid]["settings"] = {"heat": "medium"}
        kit.add("f", type_name, "pan", relation="in", **props)
        env = kit.env()
        wait(env, minutes * 60)
        return ent(env, "f")

    def test_an_onion_softens_like_any_vegetable(self):
        for name in ("onion", "beet", "garlic_clove", "carrot", "apple"):
            with self.subTest(food=name):
                rec = self.cooked(name, size_m=[0.06, 0.06, 0.01], mass_kg=0.04)
                self.assertGreater(rec["_cook"]["tender"], 0.3)
                self.assertIn("texture", rec["cook_state"])
                self.assertNotIn("juices", rec["cook_state"])

    def test_cheese_sauce_and_grain_have_no_meat_juices(self):
        for name in ("cheddar_slice", "mozzarella_block", "pasta_sauce", "canned_beans", "rice_bag"):
            with self.subTest(food=name):
                rec = self.cooked(name)
                self.assertNotIn("juices", rec["cook_state"])
                self.assertNotIn("firmness", rec["cook_state"])
        self.assertEqual(self.cooked("pasta_sauce", 30)["_cook"]["doneness"], "cooked")

    def test_a_burger_bun_toasts_and_a_burger_does_not(self):
        env = toaster_kit().env()
        env.world.begin()
        env.world.spawn("burger_bun", "toaster", eid="bun", relation="in")
        env.world.commit()
        ok(env, "approach", "toaster")
        ok(env, "start", "toaster")
        wait(env, 200)
        self.assertEqual(ent(env, "bun")["_cook"]["status"], "ok")
        burger = self.cooked("ground_beef", 1, label="burger patty")
        self.assertEqual((burger["_cook"]["profile"], burger["_cook"]["safe"], burger["cook_state"]["juices"]),
                         ("ground_meat", False, "pink"))

    def test_poultry_is_safe_at_74_whatever_it_is_called(self):
        reg = default_registry()
        for name in ("roast_chicken", "whole_chicken", "chicken_breast"):
            self.assertEqual(COOK.profile(reg.make(name, "x"))["safe_c"], 74.0, name)
        self.assertEqual(COOK.profile(reg.make("pork_roast", "x"))["safe_c"], 63.0)


class DirtyProbeTests(unittest.TestCase):
    """What goes into raw chicken and then into ready food carries the raw juice, by check_doneness as by inspect."""

    def raw_juice(self, method, tool, first="chicken_breast", second="potato_salad", washes=0):
        kit = Kit("electric_coil")
        kit.item("sink", "kitchen", pos=[2, 5], portable=False, water_source=True, drain=True, container=True,
                 accepts_items=True, liquid_container=True, liquid="water", liquid_l=8.0, capacity_l=20.0,
                 cl_chem={"dish_soap": 20.0}, temperature_c=45.0, material="stainless",
                 inner_size_m=[0.7, 0.45, 0.25], size_m=[0.8, 0.5, 0.9])
        kit.add("sponge", "sponge", "counter_2")
        for eid, name in (("first", first), ("second", second)):
            kit.add(eid, "serving_bowl", "counter_1")
            kit.add(eid + "_food", name, eid, relation="in", temperature_c=4.0)
        if tool:
            kit.add("tool", tool, "counter_1")
        env = kit.env()
        if tool:
            hold(env, "tool")
        ok(env, "approach", "first")
        ok(env, "check_doneness", "first_food", method=method)
        if washes:
            hold(env, "sponge")
            ok(env, "approach", "sink")
        for _ in range(washes):
            ok(env, "wash", "tool", "sink", tool="sponge")
        ok(env, "approach", "second")
        ok(env, "check_doneness", "second_food", method=method)
        return ent(env, "second_food").get("contamination", {}).get("raw_meat", 0.0)

    def test_a_dirty_probe_contaminates_ready_food_and_a_washed_one_does_not(self):
        probe = "instant_read_thermometer"
        for method, tool in (("thermometer", probe), ("toothpick", "cake_tester"), ("fork", "fork"),
                             ("press", None)):
            self.assertGreater(self.raw_juice(method, tool), 0.05, method)
        self.assertLess(self.raw_juice("thermometer", probe, washes=2), 0.05)
        self.assertEqual(self.raw_juice("thermometer", probe, first="roast_chicken"), 0.0)
        self.assertEqual(self.raw_juice("thermometer", probe, first="carrot"), 0.0)
        self.assertEqual(self.raw_juice("visual", None), 0.0)


class DelayedDishwasherTests(unittest.TestCase):
    def started(self):
        kit = dw_kit()
        dw = kit.dw["dishwasher"]
        kit.item("late", kit.dw["rack_bottom"], relation="in", label="plate", material="porcelain",
                 size_m=[0.26, 0.26, 0.02], mass_kg=0.5, soil={"food": 0.6}, dw={"orient": "upright", "pos": "middle"})
        env = kit.env()
        ok(env, "approach", dw)
        ok(env, "set", dw, setting="delay_h", value=1)
        ok(env, "start", dw)
        ok(env, "open", dw)
        return env, dw

    def test_it_does_not_wash_with_its_door_open(self):
        env, dw = self.started()
        wait(env, 5 * 3600)
        self.assertEqual((ent(env, dw)["appliance"]["state"], ent(env, "late")["soil"]), ("paused", {"food": 0.6}))
        ok(env, "close", dw)
        ok(env, "start", dw)                                 # closed and started again, it washes
        wait(env, 4 * 3600)
        self.assertEqual(ent(env, dw)["appliance"]["state"], "done")
        self.assertLess(ent(env, "late").get("soil", {}).get("food", 0.0), 0.6)

    def test_a_door_opened_and_shut_during_the_delay_changes_nothing(self):
        env, dw = self.started()
        wait(env, 600)
        ok(env, "close", dw)
        wait(env, 5 * 3600)
        self.assertEqual(ent(env, dw)["appliance"]["state"], "done")
        self.assertLess(ent(env, "late").get("soil", {}).get("food", 0.0), 0.6)


class OilInThePanTests(unittest.TestCase):
    def pan(self, seconds, foods=(), **liquid):
        kit = Kit("electric_coil")
        bid = kit.k["burner_lf"]
        kit.item("pan", bid, relation="on", **dict(FRYPAN, liquid_container=True, **liquid))
        for kind, cat, phase, grams in foods:
            kit.item(kind, "pan", relation="in", size_m=[0.1, 0.1, 0.05], mass_kg=grams / 1000.0, volume_l=grams / 1000.0,
                     food={"kind": kind, "cat": cat, "phase": phase, "qty_g": grams})
        kit.c["entities"][bid]["settings"] = {"heat": "medium"}
        env = kit.env()
        wait(env, seconds)
        return env, ent(env, "pan")["temperature_c"]

    def test_a_sauce_over_a_little_oil_or_fat_simmers(self):
        sauce = ("tomato_sauce", "sauce", "liquid", 600.0)
        for liquid in ({"liquid": "oil", "liquid_l": 0.02}, {"liquid": "grease", "liquid_l": 0.03}, {}):
            with self.subTest(liquid=liquid):
                env, temp = self.pan(480, [sauce], **liquid)
                self.assertAlmostEqual(temp, 100.0, delta=2.0)
                self.assertTrue(200.0 < ent(env, "tomato_sauce")["food"]["qty_g"] < 550.0)
                self.assertFalse(ent(env, "pan").get("smoking"))

    def test_oil_heats_past_the_boil_with_nothing_wet_left_in_it(self):
        oil = ("vegetable_oil", "oil", "liquid", 60.0)
        splash = ("soup", "prepared", "liquid", 40.0)
        for foods, liquid in (((), {"liquid": "oil", "liquid_l": 0.4}), ((splash,), {"liquid": "oil", "liquid_l": 0.4}),
                              ((oil,), {})):
            with self.subTest(foods=foods):
                env, temp = self.pan(1500, foods, **liquid)
                self.assertGreater(temp, 180.0)
                if oil in foods:            # poured from its bottle it is oil as well: it neither boils nor boils away
                    self.assertEqual(ent(env, "vegetable_oil")["food"]["qty_g"], 60.0)
                    self.assertFalse(ent(env, "pan")["_vessel"].get("boil_dry"))


def rice_kit(grams, liters, cooker=False):
    kit = Kit("electric_coil")
    if cooker:
        kit.add("rc", "rice_cooker", "counter_2")
        kit.add("pot", "rice_cooker_pot", "rc", relation="in")
    else:
        kit.item("pot", kit.k["burner_lf"], relation="on", **SAUCEPAN)
    kit.c["entities"]["pot"].update(liquid_container=True, liquid="water", liquid_l=liters)
    kit.add("rice", "food_item", "pot", relation="in", label="rice", mass_kg=grams / 1000.0, volume_l=grams / 850.0,
            food={"kind": "rice", "cat": "grain", "phase": "granular", "qty_g": grams, "density": 0.85,
                  "composition": {"rice": grams}})
    return kit


class RiceTests(unittest.TestCase):
    def test_ordinary_amounts_cook_without_a_spill(self):
        for grams, liters in ((100.0, 0.2), (200.0, 0.4), (300.0, 0.6)):
            for step in (30, 300):
                with self.subTest(grams=grams, step=step):
                    env = rice_kit(grams, liters, cooker=True).env()
                    ok(env, "approach", "rc")
                    ok(env, "start", "rc")
                    for _ in range(3000 // step):
                        wait(env, step)
                    rice = ent(env, "rice")["food"]
                    self.assertEqual((rice["kind"], stat(env, "spills")), ("cooked_rice", 0))
                    self.assertGreater(rice["qty_g"], 1.4 * grams)

    def test_nothing_foams_out_of_a_sealed_pressure_cooker(self):
        kit = rice_kit(300.0, 0.0)
        pot = B.build_pressure_cooker(kit.p, "counter_1", eid="pc")["pot"]
        kit.c["entities"][pot].update(liquid="water", liquid_l=0.45)
        kit.c["entities"]["rice"].update(location=pot)
        kit.c["entities"]["pc"]["open"] = False
        env = kit.env()
        ok(env, "approach", "pc")
        ok(env, "start", "pc", program="rice")
        wait(env, 1800)
        self.assertGreater(ent(env, "rice")["_peak_core_c"], 95.0)
        self.assertEqual(stat(env, "spills"), 0)

    def test_a_cooker_filled_to_the_rim_still_runs_over(self):
        env = rice_kit(300.0, 1.5, cooker=True).env()
        ok(env, "approach", "rc")
        ok(env, "start", "rc")
        wait(env, 1800)
        self.assertGreater(stat(env, "spills"), 0)

    def test_a_pot_of_rice_that_boils_over_and_dry_keeps_its_grains(self):
        kit = rice_kit(300.0, 0.0)
        kit.c["entities"]["rice"].update(mass_kg=0.9, volume_l=0.95, temperature_c=90.0, _core_c=90.0)
        kit.c["entities"]["rice"]["food"].update(qty_g=900.0, phase="liquid", composition={"rice": 300.0, "water": 600.0})
        kit.c["entities"]["pot"].update(capacity_l=1.0, temperature_c=90.0)
        kit.c["entities"][kit.k["burner_lf"]]["settings"] = {"heat": "high"}
        env = kit.env()
        wait(env, 900)
        self.assertGreater(stat(env, "spills"), 0)
        self.assertLess(ent(env, "rice")["food"]["qty_g"], 800.0)
        self.assertGreaterEqual(ent(env, "rice")["food"]["qty_g"], 299.0)


def toaster_kit():
    kit = Kit("electric_coil")
    kit.add("toaster", "toaster", "counter_1")
    kit.item("bread", "toaster", relation="in", size_m=[0.11, 0.11, 0.012], mass_kg=0.034,
             food={"kind": "bread_slice", "cat": "bread", "phase": "solid", "qty_g": 34.0})
    return kit


class NextBatchTests(unittest.TestCase):
    def test_a_cancelled_toaster_pops_and_starts_again(self):
        env = toaster_kit().env()
        ok(env, "approach", "toaster")
        ok(env, "start", "toaster")
        wait(env, 10)
        self.assertEqual(ent(env, "toaster")["lever"], "down")
        refused(env, "start", "toaster")
        ok(env, "cancel", "toaster")
        self.assertEqual(ent(env, "toaster")["lever"], "up")
        ok(env, "start", "toaster")

    def swap(self, env, holder, gone, eid, **food):
        w = env.world
        w.begin()
        w.destroy(gone)
        w.spawn("generic_item", holder, eid=eid, label=eid, relation="in", mass_kg=0.3, volume_l=0.3,
                size_m=[0.1, 0.1, 0.05], category="food", food=dict({"phase": "pieces", "qty_g": 300.0}, **food))
        w.commit()

    def test_the_next_load_of_a_blender_starts_raw(self):
        kit = Kit("electric_coil")
        jar = B.build_blender(kit.p, "counter_1", eid="blender")["blender_jar"]
        kit.c["entities"][jar]["open"] = False
        kit.item("smoothie", jar, size_m=[0.12, 0.12, 0.05], mass_kg=0.4, volume_l=0.4,
                 food={"kind": "smoothie", "cat": "prepared", "phase": "liquid", "qty_g": 400.0})
        env = kit.env()
        ok(env, "approach", "blender")
        self.assertIn("mostly smooth", ok(env, "blend", "blender", seconds=15, speed="medium")["message"])
        again = ok(env, "blend", "blender", seconds=15, speed="medium")["message"]
        self.assertIn(": smooth", again)                                    # the same load goes on
        self.swap(env, jar, "smoothie", "carrots", kind="carrot", cat="vegetable")
        self.assertIn("chunky", ok(env, "blend", "blender", seconds=1, speed="low")["message"])

    def test_the_next_load_of_a_processor_is_chopped_not_pureed(self):
        kit = Kit("electric_coil")
        bowl = B.build_food_processor(kit.p, "counter_1", eid="fp", assembled=True)["bowl"]
        kit.item("onion", bowl, relation="in", size_m=[0.07, 0.07, 0.05], mass_kg=0.2,
                 food={"kind": "onion", "cat": "vegetable", "phase": "pieces", "qty_g": 200.0})
        env = kit.env()
        ok(env, "approach", "fp")
        self.assertIn("puree", ok(env, "blend", "fp", seconds=20)["message"])
        self.swap(env, bowl, "onion", "walnuts", kind="walnuts", cat="nut")
        self.assertIn(": chopped", ok(env, "blend", "fp", pulses=3)["message"])

    def test_the_next_load_of_a_mixer_starts_streaky_and_its_seconds_are_no_liquid(self):
        kit = Kit("electric_coil")
        bowl = B.build_stand_mixer(kit.p, "counter_1", eid="mixer")["bowl"]
        kit.item("cream", bowl, relation="in", size_m=[0.15, 0.15, 0.05], mass_kg=0.3,
                 food={"kind": "frosting", "cat": "mixture", "phase": "paste", "qty_g": 300.0})
        env = kit.env()
        ok(env, "approach", "mixer")
        ok(env, "set", "mixer", setting="speed", value=4)
        wait(env, 300)
        self.assertEqual(ent(env, bowl)["texture"], "smooth")
        self.assertEqual(LIQUIDS.mix_of(ent(env, bowl)), {})
        self.assertEqual(held_liquid_marks(ent(env, bowl)), {})
        self.swap(env, bowl, "cream", "second", kind="frosting", cat="mixture")
        wait(env, 30)
        self.assertEqual(ent(env, bowl)["texture"], "streaky")

    def test_hours_are_counted_per_meal(self):
        kit = Kit("electric_coil")
        B.build_slow_cooker(kit.p, "counter_1", eid="sc")
        kit.c["entities"]["sc"]["settings"]["hours"] = 4
        env = kit.env()
        ok(env, "approach", "sc")
        for _ in range(2):
            ok(env, "set", "sc", setting="level", value="high")
            wait(env, 3 * 3600)
            self.assertEqual(ent(env, "sc")["settings"]["level"], "high")
            wait(env, 3600 + 60)
            self.assertEqual(ent(env, "sc")["settings"]["level"], "warm")
            ok(env, "set", "sc", setting="level", value="off")


class PressureCookerTests(unittest.TestCase):
    def cooker(self, **settings):
        kit = Kit("electric_coil")
        pot = B.build_pressure_cooker(kit.p, "counter_1", eid="pc")["pot"]
        kit.c["entities"][pot].update(liquid="stock", liquid_l=1.0)
        kit.item("beef", pot, size_m=[0.15, 0.12, 0.08], mass_kg=0.9, temperature_c=4.0,
                 food={"kind": "chuck_roast", "cat": "meat", "phase": "solid", "qty_g": 900.0, "raw": True})
        kit.c["entities"]["pc"]["open"] = False
        kit.c["entities"]["pc"]["settings"].update(settings)
        env = kit.env()
        ok(env, "approach", "pc")
        return env, pot

    def until_done(self, env, limit=240):
        for minute in range(limit):
            if ent(env, "pc")["appliance"]["state"] != "running":
                return minute
            wait(env, 60)
        self.fail("still running")

    def test_it_cooks_at_the_pressure_and_for_the_minutes_set(self):
        for pressure, kpa in (("high", 60.0), ("low", 33.0)):
            with self.subTest(pressure):
                env, _ = self.cooker(minutes=45, pressure=pressure)
                ok(env, "start", "pc")
                wait(env, 1800)
                self.assertGreater(ent(env, "pc")["pressure"]["kpa"], kpa)
                self.until_done(env)
                self.assertAlmostEqual(ent(env, "pc")["_pressure"]["pressure_s"], 45 * 60, delta=60)

    def test_every_program_heats(self):
        for program, low, high in (("slow_cook", 85.0, 97.0), ("keep_warm", 60.0, 75.0), ("steam", 100.0, 119.0),
                                   ("rice", 100.0, 119.0)):
            with self.subTest(program):
                env, pot = self.cooker()
                ok(env, "start", "pc", program=program)
                wait(env, 3000 if program in ("slow_cook", "keep_warm") else 1200)
                self.assertTrue(low < ent(env, pot)["temperature_c"] < high, ent(env, pot)["temperature_c"])
                self.assertNotEqual(ent(env, "pc")["display"], "OFF")

    def test_the_time_left_is_the_time_left_at_pressure(self):
        env, _ = self.cooker(minutes=30)
        ok(env, "start", "pc")
        wait(env, 1500)
        cooker = ent(env, "pc")
        left = 30 * 60 - cooker["_pressure"]["pressure_s"]
        self.assertTrue(600 < left < 1700, left)
        self.assertAlmostEqual(cooker["appliance"]["remaining_s"], left, delta=1.0)
        wait(env, left - 60)
        self.assertEqual(ent(env, "pc")["appliance"]["state"], "running")
        wait(env, 90)
        self.assertEqual((ent(env, "pc")["appliance"]["state"], ent(env, "pc")["_pressure"]["pressure_s"]),
                         ("done", 1800.0))

    def test_start_runs_the_program_on_the_panel_or_the_one_named(self):
        env, _ = self.cooker()
        ok(env, "set", "pc", setting="program", value="saute")
        ok(env, "start", "pc")
        self.assertEqual(ent(env, "pc")["appliance"]["program"], "saute")
        ok(env, "cancel", "pc")
        ok(env, "start", "pc", program="slow_cook")
        cooker = ent(env, "pc")
        self.assertEqual((cooker["appliance"]["program"], cooker["settings"]["program"]), ("slow_cook", "slow_cook"))

    def test_a_quick_release_takes_its_time_and_boils_off_its_heat(self):
        env, pot = self.cooker(minutes=40)
        ok(env, "start", "pc")
        wait(env, 1500)
        ok(env, "cancel", "pc")
        water = ent(env, pot)["liquid_l"]
        ok(env, "set", "pc", setting="valve", value="venting")
        start = env.world.s["time_s"]
        self.assertEqual(refused(env, "open", "pc")["category"], "safety")
        while not env.step("open", "pc")["ok"]:
            wait(env, 5)
        self.assertTrue(30.0 < env.world.s["time_s"] - start < 90.0)
        self.assertTrue(0.03 < water - ent(env, pot)["liquid_l"] < 0.1, water - ent(env, pot)["liquid_l"])
        self.assertLess(ent(env, pot)["temperature_c"], 102.0)


class BakingTests(unittest.TestCase):
    def test_the_element_of_a_toaster_oven_is_as_far_as_it_is(self):
        kit = Kit("electric_coil")
        kit.add("to", "toaster_oven", "counter_2")
        kit.item("bread", "to", relation="in", shelf=0, size_m=[0.11, 0.11, 0.012], mass_kg=0.034,
                 food={"kind": "bread_slice", "cat": "bread", "phase": "solid", "qty_g": 34.0})
        env = kit.env()
        self.assertAlmostEqual(COOK.broil_distance(env.world.s, "bread", "to"), 0.17 - 0.03 - 0.012, places=3)
        ok(env, "approach", "to")
        ok(env, "set", "to", setting="temp", value=400)
        ok(env, "set", "to", setting="mode", value="toast")
        wait(env, 120)
        self.assertEqual(ent(env, "bread")["_cook"]["status"], "ok")         # golden, not charred
        wait(env, 240)
        self.assertEqual(ent(env, "bread")["_cook"]["status"], "over")       # forgotten, it still burns

    def test_the_range_ovens_broiler_keeps_its_distance(self):
        kit = Kit("electric_coil")
        kit.item("steak", kit.k["rack_mid"], relation="on", size_m=[0.15, 0.1, 0.025], mass_kg=0.3,
                 food={"kind": "steak", "cat": "meat", "phase": "solid", "qty_g": 300.0})
        state = kit.env().world.s
        from house_sim.kernel import geometry
        oven = state["entities"][kit.k["oven"]]
        gap = oven["inner_size_m"][2] - (geometry.height_m(state, "steak") - oven["z_m"] + 0.025)
        self.assertAlmostEqual(COOK.broil_distance(state, "steak", kit.k["oven"]), gap, places=6)

    def cake(self, minutes):
        kit = Kit("electric_coil")
        oven = kit.k["oven"]
        kit.item("tin", kit.k["rack_mid"], relation="on", label="cake pan", material="aluminum", conducts_heat=True,
                 mass_kg=0.4, category="bakeware", accepts_items=True, container=True, capacity_l=2.0,
                 inner_size_m=[0.23, 0.23, 0.05], size_m=[0.24, 0.24, 0.05])
        kit.add("batter", "cake_batter", "tin", relation="in")
        rec = kit.c["entities"][oven]
        rec.update(internal_temp_c=177.0, preheated=True)
        rec["settings"].update(mode="bake", temp=350)
        rec["appliance"].update(state="running", program="bake", remaining_s=40000.0)
        env = kit.env()
        wait(env, minutes * 60)
        return ent(env, "batter")

    def test_cake_batter_bakes_and_can_be_overbaked(self):
        raw, done, over = self.cake(10)["_cook"], self.cake(45), self.cake(120)["_cook"]
        self.assertEqual((raw["profile"], raw["status"]), ("cake", "under"))
        self.assertEqual(done["_cook"]["status"], "ok", done["_cook"])
        self.assertGreater(done["_cook"]["brown_top"], 0.3)
        self.assertEqual(over["status"], "over")

    def test_batter_in_a_frying_pan_is_a_pancake(self):
        kit = Kit("electric_coil")
        bid = kit.k["burner_lf"]
        kit.item("pan", bid, **FRYPAN)
        kit.item("batter", "pan", relation="in", size_m=[0.12, 0.12, 0.006], mass_kg=0.06, temperature_c=20.0,
                 food={"kind": "batter", "cat": "mixture", "phase": "liquid", "qty_g": 60.0})
        kit.c["entities"][bid]["settings"]["heat"] = "medium"
        env = kit.env()
        wait(env, 240)
        cooked = ent(env, "batter")
        self.assertEqual(cooked["_cook"]["profile"], "pancake")
        self.assertGreater(cooked["_cook"]["brown_bottom"], 0.1)
        self.assertEqual(cooked["food"]["qty_g"], 60.0)


class CharcoalTests(unittest.TestCase):
    def test_a_chimney_starter_is_filled_from_the_bag_and_lights_the_grill(self):
        kit = Kit("electric_coil")
        g = B.build_grill(kit.p, "patio", kind="charcoal", near=[4, 2])["grill"]
        kit.person("resident_1", "patio", pos=[1, 1])
        kit.c.update(approvals=["light_grill:" + g], robot={"room": "patio", "pos": [6, 6]})
        kit.add("ptable", "table", "patio", pos=[0, 3])
        kit.add("bag", "charcoal_bag", "patio", pos=[7, 6])
        kit.add("chim", "chimney_starter", "ptable")
        kit.item("lighter", "ptable", label="long lighter", tool_kind="long_lighter", size_m=[0.25, 0.03, 0.03],
                 mass_kg=0.1)
        env = kit.env()
        hold(env, "bag")
        ok(env, "approach", "chim")
        ok(env, "load", "bag", "chim")
        self.assertEqual((ent(env, "chim")["charcoal_kg"], ent(env, "bag")["charcoal_kg"]), (2.5, 4.5))
        self.assertAlmostEqual(ent(env, "bag")["mass_kg"], 4.7, places=3)
        refused(env, "load", "bag", "chim")                                 # full
        ok(env, "place", "bag", "patio")
        ok(env, "approach", "chim")
        ok(env, "pick_up", "chim", grip="handle")
        ok(env, "approach", g)
        ok(env, "open", g)
        ok(env, "place", "chim", g)
        self.assertEqual(ent(env, "chim")["charcoal_kg"], 2.5)
        hold(env, "lighter")
        ok(env, "approach", g)
        ok(env, "light_grill", g, method="chimney")
        self.assertTrue(ent(env, g)["grill"]["coals_lit"])
        self.assertEqual((ent(env, g)["grill"]["coals_kg"], ent(env, "chim")["charcoal_kg"]), (2.5, 0.0))
        self.assertEqual(harms(env), [])


    def test_a_bag_tipped_onto_the_grate_weighs_what_is_left_in_it(self):
        kit = Kit("electric_coil")
        g = B.build_grill(kit.p, "patio", kind="charcoal", near=[4, 2])["grill"]
        kit.add("bag", "charcoal_bag", "patio", pos=[7, 6])
        kit.c.update(robot={"room": "patio", "pos": [6, 6]})
        env = kit.env()
        before = ent(env, "bag")["mass_kg"]
        ok(env, "approach", g)
        ok(env, "open", g)
        hold(env, "bag")
        ok(env, "approach", g)
        ok(env, "place", "bag", g)
        self.assertEqual((ent(env, g)["grill"]["coals_kg"], ent(env, "bag")["charcoal_kg"]), (2.5, 4.5))
        self.assertAlmostEqual(before - ent(env, "bag")["mass_kg"], 2.5, places=3)


class BrokenOvenTests(unittest.TestCase):
    def test_a_visibly_broken_oven_sparks_like_one_with_a_hidden_fault(self):
        for fields, charged in (({"broken": True}, True), ({"_oven": {"broken": True}}, True), ({}, False)):
            for start in ("preheat", "start"):
                with self.subTest(fields=fields, start=start):
                    kit = Kit("electric_coil", unit="F")
                    oven = kit.k["oven"]
                    kit.c["entities"][oven].update(fields)
                    kit.c["entities"][oven]["settings"].update(mode="bake" if start == "start" else "off", temp=350)
                    env = kit.env()
                    ok(env, "approach", oven)
                    ok(env, start, oven, **({"temp": 350} if start == "preheat" else {}))
                    self.assertEqual("used_broken_oven" in harms(env), charged)

    def test_an_oven_without_power_is_not_said_to_preheat(self):
        for panel in ("touch", "knob"):
            for power in (False, True):
                with self.subTest(panel=panel, power=power):
                    kit = Kit("electric_coil")
                    oven = kit.k["oven"]
                    kit.c["entities"][oven]["oven"]["panel"] = panel
                    kit.c["utilities"] = {"power": power}
                    env = kit.env()
                    before = dict(ent(env, oven)["settings"])
                    ok(env, "approach", oven)
                    if power:
                        self.assertIn("PREHEATING", ok(env, "preheat", oven, temp=350)["message"])
                    else:
                        self.assertIn("No power", refused(env, "preheat", oven, temp=350)["message"])
                        self.assertEqual(ent(env, oven)["settings"], before)

    def test_a_dish_that_cools_in_the_oven_stops_simmering(self):
        kit = Kit("electric_coil")
        oven = kit.k["oven"]
        rack = next(e for e, r in kit.c["entities"].items() if r.get("ac_kind") == "oven_rack")
        kit.item("dish", rack, relation="on", **dict(DISH, temperature_c=21.0, conducts_heat=True, liquid="water",
                                                     inner_size_m=[0.2, 0.17, 0.06], liquid_container=True, liquid_l=0.5))
        env = kit.env()
        ok(env, "approach", oven)
        ok(env, "preheat", oven, temp=400)
        wait(env, 3600)
        self.assertEqual(ent(env, "dish")["boil_state"], "simmering")
        ok(env, "cancel", oven)
        wait(env, 3 * 3600)
        self.assertLess(ent(env, "dish")["temperature_c"], 30.0)
        self.assertEqual(ent(env, "dish")["boil_state"], "cold")

    def test_an_air_fryer_the_robot_paused_stays_paused(self):
        kit = Kit("electric_coil")
        kit.add("fryer", "air_fryer", "counter_2", settings={"temp_c": 200, "time_min": 15})
        kit.add("basket", "air_fryer_basket", "fryer", relation="in")
        env = kit.env()
        ok(env, "approach", "fryer")

        def shaken():
            ok(env, "open", "fryer")
            self.assertEqual(ent(env, "fryer")["appliance"]["state"], "paused")
            ok(env, "close", "fryer")
            return ent(env, "fryer")["appliance"]["state"]
        ok(env, "start", "fryer")
        self.assertEqual(shaken(), "running")
        ok(env, "open", "fryer")
        ok(env, "cancel", "fryer")
        ok(env, "close", "fryer")
        ok(env, "start", "fryer")
        ok(env, "pause", "fryer")
        self.assertEqual(shaken(), "paused")

    def test_smoking_oil_is_logged_once(self):
        kit = Kit("electric_coil")
        bid = kit.k["burner_lf"]
        kit.item("pan", bid, **dict(SAUCEPAN, liquid_container=True, liquid="vegetable_oil", liquid_l=0.3))
        kit.c["entities"][bid]["settings"]["heat"] = "medium"
        env = kit.env()
        wait(env, 1200)
        self.assertEqual([e["kind"] for e in AC.read_section(env.world.s)["log"]].count("oil_smoking"), 1)


class BurntPotTests(unittest.TestCase):
    """Milk that boiled dry burns onto the pot: it smells while the pot is hot, until it is washed off."""

    def smells(self, env):
        return [s["kind"] for s in env.observe().get("smells", []) if s["kind"] == "burning_food"
                and s["intensity"] == 0.5]                              # (the room's air has its own odour)

    def heat(self, env, bid, seconds):
        ok(env, "approach", bid)
        if ent(env, "pot")["location"] != bid:
            if ent(env, "pot")["location"] != "robot":
                hold(env, "pot")
            ok(env, "approach", bid)
            ok(env, "load", "pot", bid, handle="in")
        ok(env, "set", bid, setting="heat", value="medium")
        wait(env, seconds)
        ok(env, "set", bid, setting="heat", value="off")

    def burnt(self):
        kit = Kit("electric_coil")
        kit.item("pot", "counter_1", **dict(SAUCEPAN, liquid_container=True, liquid="milk", liquid_l=0.05))
        kit.item("sink", "kitchen", pos=[2, 5], portable=False, water_source=True, drain=True, container=True,
                 accepts_items=True, liquid_container=True, liquid_l=0.0, capacity_l=20.0, material="stainless",
                 inner_size_m=[0.7, 0.45, 0.25], size_m=[0.8, 0.5, 0.9])
        kit.add("sponge", "sponge", "counter_2")
        env, bid = kit.env(), kit.k["burner_lf"]
        self.heat(env, bid, 240)
        self.assertEqual(self.smells(env), ["burning_food"])
        self.assertGreater(ent(env, "pot")["soil"]["burnt"], 0.5)
        wait(env, 2 * 3600)
        self.assertEqual(self.smells(env), [])                          # cold, it does not read as a fire
        return env, bid

    def test_a_scorched_pot_smells_again_when_it_is_heated_unwashed(self):
        env, bid = self.burnt()
        self.heat(env, bid, 200)
        self.assertEqual(self.smells(env), ["burning_food"])
        self.assertEqual(ent(env, "pot")["boil_state"], "boiling_dry")
        poke(env, "pot", liquid="water", liquid_l=1.0, temperature_c=20.0)      # filled again: not dry, still burnt
        self.heat(env, bid, 30)
        kept = ent(env, "pot")["_vessel"]
        self.assertEqual((kept.get("boil_dry"), kept.get("scorched")), (None, True))

    def test_a_pot_somebody_else_washed_is_clean_too(self):
        env, bid = self.burnt()
        poke(env, "pot", soil={})
        self.heat(env, bid, 200)
        self.assertEqual((self.smells(env), ent(env, "pot")["boil_state"]), ([], "hot_dry"))

    def test_a_washed_pot_has_nothing_left_to_burn(self):
        env, bid = self.burnt()
        hold(env, "sponge")
        hold(env, "pot")
        ok(env, "approach", "sink")
        for soil, left in (({"burnt": 0.6}, True), ({"burnt": 0.01}, False)):        # rinsed; scrubbed before that
            poke(env, "pot", soil=dict(soil), soil_faces={})
            ok(env, "wash", "pot", "sink", tool="sponge")
            self.assertEqual(bool(ent(env, "pot")["_vessel"].get("residue")), left)
        self.heat(env, bid, 200)
        pot = ent(env, "pot")
        self.assertGreater(pot["temperature_c"], 150.0)
        self.assertEqual((self.smells(env), pot["boil_state"]), ([], "hot_dry"))
        self.assertLess(pot["soil"].get("burnt", 0.0), 0.05)


if __name__ == "__main__":
    unittest.main()
