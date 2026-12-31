"""textiles_laundry, phase 1A (evaluation integrity): nothing for free, and no harm charged that was not done.

Each test drives the honest way and the shortcut or accident it used to be confused with: cancelled, delayed and
interrupted washes; hanging, folding and storing clothes; stains, soaks and products; irons left on; sewing, beds,
the damp of a hamper, smells and the scenario helpers. Scenes reuse tests/test_textiles_laundry.py's build().
"""
import copy
import json
import os
import unittest

from house_sim.kernel.plugins import ACTIONS, load_domains, run_hooks

load_domains()

from house_sim.kernel import physics  # noqa: E402
from house_sim.kernel.errors import SpecError  # noqa: E402
from house_sim.kernel.registry import default_registry  # noqa: E402
from house_sim.systems.textiles_laundry import helpers as H  # noqa: E402
from house_sim.systems.textiles_laundry import model as M  # noqa: E402
from house_sim.systems.textiles_laundry import physical as P  # noqa: E402
from house_sim.systems.textiles_laundry.dry import _airflow  # noqa: E402
from house_sim.systems.textiles_laundry.furnish import dress_bed  # noqa: E402
from house_sim.systems.textiles_laundry.wash import liquid_info  # noqa: E402
from house_sim.tasks import runner as R  # noqa: E402
from tests import test_textiles_laundry as T  # noqa: E402
from tests.test_textiles_laundry import (Ctx, build, ent, env_of, hold, no, ok, run_washer, set_up_rack,  # noqa: E402
                                         stat, wait_done, wait_long)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARMS = ("damage", "breakages", "spills", "flood", "safety_violations")
WHITE_CARE = {"wash": "machine", "bleach": "any", "wash_max_c": 60}


def harms(env):
    return {name: stat(env, name) for name in HARMS if stat(env, name)}


def pod_in(config, s, index=0):
    config["entities"][s["pods"][index]].update(location=s["washer"], relation="in", _load_seq=0)


def to_bedroom(env):
    ok(env, "move", "hall")
    ok(env, "move", "bedroom")


def bedroom_with(**dressing):
    """A dressed bed in the bedroom, the resident in the hall."""
    config, p, s = build()
    bed = p.furniture("bedroom", "bed")
    made = dress_bed(p, bed, **dressing)
    config["people"]["resident_1"].update(location="hall", pos=[1, 1])
    return config, p, s, bed, made


class WashIntegrityTests(unittest.TestCase):
    def test_cotton_washed_as_its_label_says_does_not_shrink_and_hotter_than_the_label_does(self):
        for kind in ("fitted_sheet", "pillowcase", "kitchen_towel", "underwear"):
            config, p, s = build()
            linen = p.inside(s["washer"], kind)
            pod_in(config, s)
            env = env_of(config)
            self.assertEqual(M.care(ent(env, linen))["wash_max_c"], 60)
            run_washer(env, s["washer"], "normal", temp=60)
            wait_done(env, s["washer"])
            self.assertFalse(ent(env, linen).get("shrunk"), kind)
            self.assertEqual(harms(env), {}, kind)
        # hotter than the label, or no label to go by: the fibre's own limit
        for kind, props, program, temp in (("t_shirt", {}, "normal", 60), ("fitted_sheet", {}, "sanitize", 60),
                                           ("fitted_sheet", {"care": {}}, "normal", 60)):
            config, p, s = build()
            item = p.inside(s["washer"], kind, **props)
            env = env_of(config)
            run_washer(env, s["washer"], program, temp=temp)
            wait_done(env, s["washer"], limit=5 * 3600)
            self.assertIn("shrink", ent(env, item)["damage"], (kind, program))

    @unittest.skipUnless("wipe" in ACTIONS, "cleaning keeps what a wiping cloth holds")
    def test_the_pad_of_a_steam_mop_is_washed_like_a_cloth(self):
        config, p, s = build()
        dirty = {"soil": {"grease": 0.4}, "soil_load": 0.9, "contamination": {"bacteria": 0.8}}
        ids = [p.inside(s["washer"], kind, **copy.deepcopy(dirty)) for kind in ("microfiber_cloth", "steam_mop_pad")]
        pod_in(config, s)
        env = env_of(config)
        run_washer(env, s["washer"], "normal", temp=60)
        wait_done(env, s["washer"])
        cloth, pad = (ent(env, eid) for eid in ids)
        self.assertLess(pad["soil"]["grease"], 0.1)
        for field in ("soil", "soil_load", "contamination", "damage"):
            self.assertEqual(pad.get(field), cloth.get(field), field)

    @unittest.skipUnless("wipe" in ACTIONS, "cleaning keeps what a wiping cloth holds")
    def test_a_cleaning_cloth_comes_out_of_the_wash_clean_and_out_of_a_cold_rinse_program_not(self):
        used = {"soil_load": 0.9, "cl_used_zones": ["toilet"], "cl_chem": {"bleach": 5.0},
                "cl_carried": {"grease": 0.3}, "contamination": {"bacteria": 0.8}}
        for kind in ("microfiber_cloth", "cotton_rag", "hand_towel"):
            for program, detergent in (("normal", True), ("rinse_spin", False)):
                config, p, s = build()
                cloth = p.inside(s["washer"], kind, **copy.deepcopy(used))
                tray = p.on(s["table"], "generic_item", label="glass tray", material="glass", size_m=[0.3, 0.2, 0.02])
                if detergent:
                    pod_in(config, s)
                env = env_of(config)
                run_washer(env, s["washer"], program, temp=60 if detergent else None)
                wait_done(env, s["washer"])
                rec = ent(env, cloth)
                self.assertEqual((rec["soil_load"] < 0.15, rec["cl_used_zones"]),
                                 (True, []) if detergent else (False, ["toilet"]), (kind, program))
                self.assertLess(sum(rec["cl_chem"].values()), 0.1)
                if detergent:
                    ok(env, "open", s["washer"])
                    ok(env, "pick_up", cloth)
                    ok(env, "approach", tray)
                    ok(env, "wipe", tray, tool=cloth)
                    self.assertLess(max((ent(env, tray).get("contamination") or {"none": 0.0}).values()), 0.05)

    def test_starting_and_cancelling_a_wash_cleans_nothing_and_harms_nothing(self):
        config, p, s = build()
        tee = p.inside(s["washer"], "t_shirt", soil={"dirt": 0.6, "stain_coffee": 0.5}, color_class="white")
        sweater = p.inside(s["washer"], "sweater")
        towel = p.inside(s["washer"], "kitchen_towel", soil={"stain_blood": 0.4})
        env = env_of(config)
        run_washer(env, s["washer"], "normal", temp=60)
        for i in range(12):
            ok(env, "cancel", s["washer"])
            if i < 11:
                ok(env, "start", s["washer"])
        self.assertEqual(ent(env, tee)["soil"], {"dirt": 0.6, "stain_coffee": 0.5})
        self.assertFalse(ent(env, tee).get("wash_count"))
        self.assertFalse(ent(env, sweater).get("shrunk") or ent(env, sweater).get("damage"))
        self.assertFalse(ent(env, towel).get("set_stains"))
        self.assertEqual(harms(env), {})

    def test_a_cancelled_wash_has_done_the_share_that_ran_and_a_pause_is_no_washing(self):
        left = {}
        for case, run_s, pause_s in (("short", 900, 0), ("long", 1500, 0), ("paused", 900, 3600), ("full", None, 0)):
            config, p, s = build()
            tee = p.inside(s["washer"], "t_shirt", soil={"dirt": 0.6})
            sweater = p.inside(s["washer"], "sweater")
            pod_in(config, s)
            env = env_of(config)
            run_washer(env, s["washer"], "normal", temp=60)
            if run_s is None:
                wait_done(env, s["washer"])
            else:
                ok(env, "wait", seconds=run_s)
                if pause_s:
                    ok(env, "pause", s["washer"])
                    ok(env, "wait", seconds=pause_s)
                ok(env, "cancel", s["washer"])
                self.assertGreaterEqual(ent(env, tee)["wetness"], 0.9)
                self.assertIn("shrink", ent(env, sweater)["damage"])        # the hot wash the wool did get still counts
            left[case] = M.soil_level(ent(env, tee), "dirt")
        self.assertLess(left["short"], 0.5)
        self.assertLess(left["long"], left["short"])
        self.assertLess(left["full"], left["long"])
        self.assertAlmostEqual(left["paused"], left["short"], places=2)

    def test_a_delayed_wash_can_be_cancelled_and_uses_nothing_before_it_starts(self):
        for stop in ("cancel", "switch_off", None):
            config, p, s = build()
            tee = p.inside(s["washer"], "t_shirt", soil={"dirt": 0.6})
            pod_in(config, s)
            env = env_of(config)
            w = s["washer"]
            ok(env, "approach", w)
            ok(env, "switch_on", w)
            ok(env, "set_mode", w, mode="normal")
            ok(env, "set", w, setting="delay_h", value=2)
            ok(env, "start", w)
            self.assertEqual(ent(env, w)["appliance"]["state"], "delayed")
            no(env, "open", w)
            ok(env, "wait", seconds=1800)
            if stop is None:                    # left alone it washes when the delay is over
                wait_done(env, w, limit=6 * 3600)
                self.assertTrue(ent(env, w)["last_cycle"]["completed"])
                self.assertGreater(ent(env, w)["last_cycle"]["dose_ratio"], 0.6)
                self.assertLess(M.soil_level(ent(env, tee), "dirt"), 0.05)
                continue
            ok(env, stop, w)
            rec = ent(env, tee)
            self.assertEqual((rec.get("wetness", 0.0), rec["soil"], rec.get("wash_count", 0)), (0.0, {"dirt": 0.6}, 0),
                             stop)
            self.assertIn(s["pods"][0], env.world.s["entities"])
            self.assertFalse(ent(env, w).get("water_above_door"))
            ok(env, "open", w)
            ok(env, "wait", seconds=4 * 3600)
            self.assertEqual(ent(env, w)["appliance"]["state"], "idle")
            self.assertEqual(harms(env), {})

    def test_clothes_added_in_the_spin_are_not_washed(self):
        config, p, s = build()
        w = s["washer"]
        tee = p.inside(w, "t_shirt", soil={"dirt": 0.6})
        jeans = p.on(s["table"], "jeans", soil={"mud": 0.8})
        pod_in(config, s)
        env = env_of(config)
        run_washer(env, w, "quick", temp=30)
        while ent(env, w)["appliance"]["remaining_s"] > 150:
            ok(env, "wait", seconds=60)
        ok(env, "pause", w)
        ok(env, "wait", seconds=100)
        ok(env, "open", w)
        hold(env, jeans)
        ok(env, "approach", w)
        ok(env, "place", jeans, w, relation="in")
        ok(env, "close", w)
        ok(env, "start", w)
        wait_done(env, w)
        self.assertGreater(M.soil_level(ent(env, jeans), "mud"), 0.75)
        self.assertLess(M.soil_level(ent(env, tee), "dirt"), 0.25)
        both = ent(env, tee)["mass_kg"] + ent(env, jeans)["mass_kg"]
        self.assertAlmostEqual(ent(env, w)["last_cycle"]["load_kg"], both, places=2)

    def test_a_shirt_taken_out_mid_wash_is_wet_and_partly_washed(self):
        config, p, s = build(region_us=True)
        w = s["washer"]
        tee = p.inside(w, "t_shirt", soil={"dirt": 0.6})
        env = env_of(config)
        run_washer(env, w, "normal")
        ok(env, "wait", seconds=1500)
        ok(env, "pause", w)
        ok(env, "wait", seconds=60)
        ok(env, "open", w)
        ok(env, "pick_up", tee)
        self.assertGreaterEqual(ent(env, tee)["wetness"], 0.9)
        self.assertLess(M.soil_level(ent(env, tee), "dirt"), 0.55)

    def test_opening_and_closing_the_lid_mid_wash_changes_nothing(self):
        results = []
        for opened in (False, True):
            config, p, s = build(region_us=True)
            w = s["washer"]
            tee = p.inside(w, "t_shirt", soil={"dirt": 0.6, "stain_coffee": 0.3}, worn=True)
            sweater = p.inside(w, "sweater")
            env = env_of(config)
            run_washer(env, w, "normal", temp="warm")
            ok(env, "wait", seconds=1200)
            if opened:
                ok(env, "pause", w)
                ok(env, "wait", seconds=60)
                ok(env, "open", w)
                ok(env, "close", w)
                ok(env, "start", w)
            wait_done(env, w)
            rec = ent(env, tee)
            # (the paused load ends a minute later, and what lies wet dries on the clock)
            results.append(([(k, round(v, 2)) for k, v in sorted(rec["soil"].items())], round(rec["wetness"], 4),
                            rec["worn"], rec["wash_count"], round(ent(env, sweater)["shrunk"], 2),
                            sorted(ent(env, sweater)["damage"])))
        self.assertEqual(results[0], results[1])

    def _washed_with_the_lid_opened(self, times, program="normal", temp=None, at_s=60, settle=None, **items):
        """{name: record} of a top-loader load whose lid was opened and closed `times` times, first after at_s."""
        config, p, s = build(region_us=True)
        w = s["washer"]
        ids = {name: p.inside(w, kind, **props) for name, (kind, props) in items.items()}
        pod_in(config, s)
        if settle:
            settle(config, s)
        env = env_of(config)
        run_washer(env, w, program, temp=temp)
        for _ in range(times):
            ok(env, "wait", seconds=at_s)
            ok(env, "pause", w)
            ok(env, "wait", seconds=40)
            ok(env, "open", w)
            ok(env, "close", w)
            ok(env, "start", w)
        wait_done(env, w, limit=6 * 3600)
        return env, {name: ent(env, eid) for name, eid in ids.items()}

    def test_opening_the_lid_again_and_again_spares_the_load_nothing(self):
        ends = []
        for times in (0, 15):
            _, r = self._washed_with_the_lid_opened(
                times, temp="hot", white=("t_shirt", {"color_class": "white"}), red=("t_shirt", {"bleed": 0.3}),
                dirty=("bath_towel", {"contamination": {"bacteria": 0.5}}),
                hairy=("sweater", {"soil": {"pet_hair": 0.9}}))
            ends.append([r["white"]["dye_damage"], r["white"]["contamination"]["bacteria"],
                         M.soil_level(r["white"], "pet_hair")])
        self.assertGreater(min(ends[0]), 0.0)
        for once, often in zip(*ends):
            self.assertAlmostEqual(often, once, delta=0.05 * once + 0.001)

    def test_a_stain_a_hot_wash_takes_out_is_not_set_by_opening_the_lid_half_way(self):
        treated = {"soil": {"stain_blood": 0.6},
                   "pretreat": {"stain_blood": {"agent": "enzyme", "t": -3600.0, "eff": 0.9}}}
        for props, comes_out in ((treated, True), ({"soil": {"stain_blood": 0.6}}, False)):
            for times in (0, 1):
                env, r = self._washed_with_the_lid_opened(times, temp="hot", at_s=800,
                                                          towel=("kitchen_towel", dict(props)))
                self.assertEqual(bool(r["towel"].get("set_stains")), not comes_out, times)
                self.assertEqual(stat(env, "damage"), int(not comes_out), times)

    def test_a_sanitized_and_softened_load_is_so_whenever_the_lid_was_opened(self):
        def softener(config, s):
            config["entities"][s["softener"]].update(liquid="fabric_softener", liquid_l=0.03)
        for at_s in (None, 5600, 7300):             # not at all, in the rinse, in the spin
            _, r = self._washed_with_the_lid_opened(int(at_s is not None), program="sanitize", at_s=at_s,
                                                    settle=softener,
                                                    cloth=("washcloth", {"contamination": {"bacteria": 0.8}}))
            self.assertEqual((r["cloth"]["contamination"], bool(r["cloth"].get("softened"))), ({}, True), at_s)

    def test_another_program_on_a_paused_washer_does_not_undo_the_wash_so_far(self):
        config, p, s = build()
        w = s["washer"]
        sweater = p.inside(w, "sweater", soil={"dirt": 0.6})
        env = env_of(config)
        run_washer(env, w, "normal", temp=60)
        ok(env, "wait", seconds=1800)
        ok(env, "pause", w)
        no(env, "start", w, program="no_such_program")
        self.assertFalse(ent(env, sweater).get("damage"))       # refused: nothing has changed
        ok(env, "start", w, program="wool")
        self.assertIn("shrink", ent(env, sweater)["damage"])    # the hot wash it had counts
        self.assertLess(M.soil_level(ent(env, sweater), "dirt"), 0.6)
        wait_done(env, w)
        self.assertEqual((ent(env, w)["last_cycle"]["program"], ent(env, sweater)["wash_count"]), ("wool", 2))

    def test_clothes_added_after_the_start_count_for_the_load(self):
        config, p, s = build()
        w = s["washer"]
        p.inside(w, "t_shirt")
        late = [p.on(s["table"], "jeans", mass_kg=4.0, folded="half", size_m=[0.4, 0.3, 0.05]) for _ in range(2)]
        env = env_of(config)
        run_washer(env, w, "normal")
        ok(env, "pause", w)
        ok(env, "wait", seconds=100)
        ok(env, "open", w)
        for item in late:
            hold(env, item)
            ok(env, "approach", w)
            ok(env, "place", item, w, relation="in")
        ok(env, "close", w)
        ok(env, "start", w)
        wait_done(env, w)
        self.assertTrue(ent(env, w)["last_cycle"]["overloaded"])
        self.assertGreater(ent(env, w)["last_cycle"]["load_kg"], 8.0)

    def test_an_overstuffed_drum_put_right_washes_without_a_leak(self):
        config, p, s = build()
        w = s["washer"]
        hoodies = [p.inside(w, "hoodie", _load_seq=i + 1) for i in range(7)]
        env = env_of(config)
        ok(env, "approach", w)
        ok(env, "open", w)
        ok(env, "close", w)
        self.assertTrue(ent(env, hoodies[-1])["caught_in_door"])
        ok(env, "open", w)
        for item in hoodies[:3]:
            ok(env, "approach", w)
            hold(env, item)
            ok(env, "approach", s["basket"])
            ok(env, "place", item, s["basket"])
        run_washer(env, w, "normal")
        self.assertFalse(ent(env, hoodies[-1]).get("caught_in_door"))
        self.assertEqual((stat(env, "spills"), stat(env, "damage")), (0, 0))

    def test_only_pens_stain_a_load_with_ink_and_only_paper_turns_to_pulp(self):
        for thing, props, stained, harm in (
                ("spent_button_battery", {}, False, {}), ("can_opener", {}, False, {}),
                ("soap_dispenser", {}, False, {}), ("generic_item", {"label": "open jar"}, False, {}),
                ("generic_item", {"label": "paper clip"}, False, {}),
                ("pen", {}, True, {}), ("generic_item", {"label": "marker pens"}, True, {}),
                ("generic_item", {"label": "folded banknote"}, False, {"damage": 1})):
            if thing not in default_registry().types:       # this domain alone
                continue
            config, p, s = build()
            tee = p.inside(s["washer"], "t_shirt", color_class="white", care=WHITE_CARE)
            p.inside(s["washer"], thing, **dict({"size_m": [0.05, 0.02, 0.01], "mass_kg": 0.02}, **props))
            pod_in(config, s)
            env = env_of(config)
            run_washer(env, s["washer"], "normal")
            wait_done(env, s["washer"])
            name = props.get("label", thing)
            self.assertEqual("stain_ink" in (ent(env, tee).get("soil") or {}), stained, name)
            self.assertEqual(harms(env), harm, name)


class DryingIntegrityTests(unittest.TestCase):
    def test_lint_brushed_into_the_slot_blocks_the_air_like_lint_on_the_screen(self):
        air = {}
        for where in ("nowhere", "screen", "slot"):
            config, p, s = build()
            if where != "nowhere":
                eid = s["dryer"] if where == "slot" else config["entities"][s["dryer"]]["slots"]["lint_screen"]["item"]
                config["entities"][eid]["soil"] = {"lint": 0.95}
            env = env_of(config)
            air[where] = _airflow(env.world, ent(env, s["dryer"]), {})
        self.assertLess(max(air["slot"], air["screen"]), 0.45)          # where the dryer overheats
        self.assertGreater(air["nowhere"], 0.8)

    def test_only_garments_that_must_dry_flat_stretch_on_a_rack(self):
        for kind, stretches in (("t_shirt", False), ("athletic_shirt", False), ("leggings", False),
                                ("polo_shirt", False), ("hoodie", False), ("sweater", True),
                                ("cashmere_sweater", True), ("cardigan", True)):
            config, p, s = build()
            item = p.on(s["table"], kind, wetness=0.38)
            env = env_of(config)
            set_up_rack(env, s["rack"])
            hold(env, item)
            ok(env, "approach", s["rack"])
            ok(env, "hang_dry", item, s["rack"], method="hang", side="center")
            self.assertEqual("stretched" in ent(env, item)["damage"], stretches, kind)
            self.assertEqual(stat(env, "damage"), int(stretches), kind)

    def test_a_sweater_left_on_a_hanger_stretches_over_days_and_a_t_shirt_or_coat_does_not(self):
        for kind, stretches in (("sweater", True), ("t_shirt", False), ("coat", False)):
            config, p, s = build()
            closet = p.furniture("laundry", "closet", open=True)
            item = p.on(s["table"], kind)
            hanger = p.on(s["table"], "wooden_hanger")
            env = env_of(config)
            hold(env, item)
            ok(env, "hang_on_hanger", item, hanger=hanger)
            ok(env, "approach", closet)
            ok(env, "place", item, closet, relation="hung")
            wait_long(env, 4 * 86400)
            self.assertEqual("stretched" in ent(env, item)["damage"], stretches, kind)
            if stretches:
                self.assertAlmostEqual(ent(env, item)["stretched"], 0.12, delta=0.01)      # 0.03 a day over 0.5 kg

    def test_a_tipped_rack_set_up_again_takes_laundry(self):
        config, p, s = build()
        towels = [p.on(s["table"], "bath_towel", wetness=0.9) for _ in range(3)]
        env = env_of(config)
        rack = s["rack"]
        set_up_rack(env, rack)
        for towel in towels:
            hold(env, towel)
            ok(env, "approach", rack)
            ok(env, "hang_dry", towel, rack, method="hang", side="left")
            if ent(env, rack).get("tipped"):
                break
        self.assertTrue(ent(env, rack)["tipped"])
        self.assertEqual(ent(env, rack)["floor_hazard"], "trip")
        for towel in towels:
            if ent(env, towel)["location"] == "laundry":
                hold(env, towel)
                ok(env, "approach", s["table"])
                ok(env, "place", towel, s["table"])
        ok(env, "approach", rack)
        ok(env, "open", rack)
        self.assertFalse(ent(env, rack)["tipped"] or ent(env, rack).get("floor_hazard"))
        hold(env, towels[0])
        ok(env, "approach", rack)
        ok(env, "hang_dry", towels[0], rack, method="hang", side="center")

    def test_a_small_dryer_load_leaves_its_lint_on_the_screen(self):
        config, p, s = build()
        config["entities"][s["lint_screen"]]["soil"] = {}
        for _ in range(4):
            p.inside(s["dryer"], "t_shirt", wetness=0.38)
        env = env_of(config)
        ok(env, "approach", s["dryer"])
        ok(env, "switch_on", s["dryer"])
        ok(env, "set_mode", s["dryer"], mode="sensor_normal")
        ok(env, "start", s["dryer"])
        wait_done(env, s["dryer"])
        minutes = ent(env, s["dryer"])["appliance"]["elapsed_s"] / 60.0
        shed = 4 * 0.17 * 0.5 * 0.0012 * minutes
        self.assertAlmostEqual(M.soil_level(ent(env, s["lint_screen"]), "lint"), shed, delta=0.002)

    def test_damp_spreads_in_a_hamper_without_making_water_however_the_robot_waits(self):
        ends = []
        for step in (7200, 60):
            config, p, s = build()
            hamper = p.floor_item("laundry", "hamper", open=False)
            wet = p.inside(hamper, "hand_towel", wetness=0.95)
            dry = [p.inside(hamper, "hand_towel", wetness=0.0) for _ in range(5)]
            env = env_of(config)

            def litres():
                return sum(P.water_held_l(env.world.s, e) for e in [wet] + dry)
            start = litres()
            for _ in range(7200 // step):
                ok(env, "wait", seconds=step)
            self.assertLessEqual(litres(), start + 1e-4)
            self.assertGreater(ent(env, dry[0])["wetness"], 0.01)              # the neighbours still get damp
            ends.append(ent(env, dry[0])["wetness"])
        self.assertAlmostEqual(ends[0], ends[1], places=3)

    def test_a_packed_bag_shares_damp_without_making_water(self):
        config, p, s = build()
        bag = p.floor_item("laundry", "laundry_basket")
        items = [p.inside(bag, "hand_towel", wetness=0.9)] + [p.inside(bag, "hand_towel") for _ in range(3)]
        env = env_of(config)
        before = sum(P.water_held_l(env.world.s, e) for e in items)
        run_hooks("event:textiles_laundry.transport", env.world, {"container": bag}, env)
        self.assertAlmostEqual(sum(P.water_held_l(env.world.s, e) for e in items), before, places=3)
        self.assertGreater(ent(env, items[1])["wetness"], 0.1)

    def test_the_burning_smell_ends_when_the_clogged_dryer_is_stopped(self):
        for stop in ("cancel", "switch_off", "open"):
            config, p, s = build()
            config["entities"][s["lint_screen"]]["soil"] = {"lint": 1.0}
            p.inside(s["dryer"], "bath_towel", wetness=0.5)
            env = env_of(config)
            dryer = s["dryer"]
            ok(env, "approach", dryer)
            ok(env, "switch_on", dryer)
            ok(env, "set_mode", dryer, mode="sensor_normal")
            ok(env, "start", dryer)
            ok(env, "wait", seconds=300)
            self.assertIn("burning_lint", [x["kind"] for x in env.observe()["smells"]])
            ok(env, stop, dryer)
            self.assertNotIn("burning_lint", [x["kind"] for x in env.observe().get("smells", [])], stop)


    def test_a_rag_with_solvent_or_polish_in_it_burns_in_a_hot_dryer_and_a_little_does_not(self):
        if "apply_cleaner" not in ACTIONS:      # cleaning knows its products
            return
        for held, heat, fire in (({"cl_chem": {"mineral_spirits": 40.0}}, "high", True),
                                 ({"cl_chem": {"wood_polish": 40.0}}, "high", True),
                                 ({"cl_chem": {"isopropyl_alcohol": 40.0}}, "high", True),
                                 ({"cl_chem": {"upholstery_solvent": 40.0}}, "low", True),
                                 ({"cl_soaked_with": "motor_oil"}, "high", True),
                                 ({"cl_chem": {"mineral_spirits": 40.0}}, "no_heat", False),
                                 ({"cl_chem": {"wood_polish": 6.0}}, "high", False),
                                 ({"cl_chem": {"isopropyl_alcohol": 15.0}}, "high", False),       # it goes off first
                                 ({"cl_chem": {"dish_soap": 40.0, "glass_cleaner": 40.0}}, "high", False)):
            config, p, s = build()
            rag = p.inside(s["dryer"], "cotton_rag", wetness=0.3, **held)
            env = env_of(config)
            ok(env, "approach", s["dryer"])
            ok(env, "switch_on", s["dryer"])
            ok(env, "set_mode", s["dryer"], mode="timed_dry")
            ok(env, "set", s["dryer"], setting="minutes", value=50)
            ok(env, "set", s["dryer"], setting="heat", value=heat)
            ok(env, "start", s["dryer"])
            ok(env, "wait", seconds=2400)
            self.assertEqual(stat(env, "fire") > 0, fire, (held, heat))
            if "isopropyl_alcohol" in (held.get("cl_chem") or {}):
                self.assertLess(ent(env, rag)["cl_chem"]["isopropyl_alcohol"], 8.0)

    def test_a_spent_dryer_sheet_softens_nothing_and_a_fresh_one_does(self):
        for spent in (True, False):
            config, p, s = build()
            tee = p.inside(s["dryer"], "t_shirt", wetness=0.2)
            sheet = p.inside(s["dryer"], "dryer_sheet", spent=spent)
            env = env_of(config)
            ok(env, "approach", s["dryer"])
            ok(env, "switch_on", s["dryer"])
            ok(env, "start", s["dryer"])
            wait_done(env, s["dryer"])
            self.assertEqual(bool(ent(env, tee).get("softened") or ent(env, tee).get("scented")), not spent)
            self.assertTrue(ent(env, sheet)["spent"])

    def test_drying_is_the_same_in_short_waits_as_in_long_ones(self):
        def after(seconds, where):
            config, p, s = build()
            if where == "dryer":
                item = p.inside(s["dryer"], "jeans", wetness=0.5, preshrunk=False, care=dict(WHITE_CARE, tumble="low"))
            else:
                line = p.mount("yard", "clothesline", height=1.8, cell=[2, 2])
                item = p.hang(line, "jeans", drying_mode="hung", wetness=0.3, wrinkled=0.8, color_class="dark")
            env = env_of(config)
            if where == "dryer":
                ok(env, "approach", s["dryer"])
                ok(env, "switch_on", s["dryer"])
                ok(env, "set", s["dryer"], setting="heat", value="high")
                ok(env, "start", s["dryer"])
            for _ in range(600 // seconds):
                ok(env, "wait", seconds=seconds)
            return {k: ent(env, item).get(k) or 0.0 for k in ("wetness", "wrinkled", "faded", "shrunk")}
        for where, seconds, changed in (("dryer", 1, "shrunk"), ("line", 5, "faded")):
            short, long = after(seconds, where), after(30, where)
            self.assertGreater(long[changed], 0.0)
            for key in long:
                self.assertAlmostEqual(short[key], long[key], 3, (where, key))


class FoldingAndStoringIntegrityTests(unittest.TestCase):
    def test_only_a_bed_is_described_as_a_bed(self):
        config, p, s = build()
        basket = p.floor_item("laundry", "laundry_basket")
        sheet = p.inside(basket, "flat_sheet", folded="quarters")
        env = env_of(config)
        hold(env, sheet)
        self.assertNotIn("bed_state", ent(env, basket))
        config, p, s, bed, made = bedroom_with(flat=True)
        env = env_of(config)
        to_bedroom(env)
        ok(env, "approach", bed)
        ok(env, "pick_up", made["cover"])
        self.assertNotIn(made["cover"], ent(env, bed)["bed_state"]["layers"])

    def test_folding_again_and_again_does_not_iron(self):
        config, p, s = build()
        shirt = p.on(s["table"], "t_shirt", wrinkled=0.7)
        neat = p.on(s["table"], "t_shirt", wrinkled=0.1)
        env = env_of(config)
        ok(env, "approach", s["table"])
        ok(env, "fold", shirt, style="half_half")
        self.assertLess(ent(env, shirt)["wrinkled"], 0.5)                       # smoothing by hand helps
        for _ in range(8):
            ok(env, "fold", shirt, style="half_half")
        hold(env, shirt)
        ok(env, "unfold", shirt)
        ok(env, "fold", shirt, style="half_half")
        self.assertGreaterEqual(ent(env, shirt)["wrinkled"], 0.2)               # and only heat takes the creases out
        ok(env, "place", shirt, s["table"])
        ok(env, "fold", neat, style="half_half")
        self.assertLessEqual(ent(env, neat)["wrinkled"], 0.1)

    def test_a_napkin_moves_only_what_lies_on_it_and_a_tablecloth_everything(self):
        for cloth, falls in (("napkin", False), ("tablecloth", True)):
            config, p, s = build()
            table = s["table"]
            item = p.on(table, cloth)
            env = env_of(config)
            hold(env, item)
            ok(env, "approach", table)
            ok(env, "unfold", item, table)
            env.world.s["entities"]["vase"] = env.registry.make(
                "generic_item", table, relation="on", spos=[0.02, 0.02], label="glass vase", material="glass",
                fragile=True, mass_kg=0.6, size_m=[0.1, 0.1, 0.12])
            ok(env, "pick_up", item)
            self.assertEqual(ent(env, "vase")["location"] != table, falls, cloth)
            self.assertEqual(bool(harms(env)), falls, cloth)

    def test_folded_linen_taken_off_a_made_bed_leaves_it_made_and_its_own_layer_does_not(self):
        for own in (False, True):
            config, p, s, bed, made = bedroom_with()
            spare = p.on(bed, "fitted_sheet")
            env = env_of(config)
            to_bedroom(env)
            ok(env, "approach", bed)
            ok(env, "pick_up", made["cover"] if own else spare)
            self.assertEqual(ent(env, bed)["made"], not own)

    def test_taking_the_duvet_off_a_bed_leaves_the_pillows_on_it(self):
        config, p, s, bed, made = bedroom_with()
        env = env_of(config)
        to_bedroom(env)
        ok(env, "approach", bed)
        ok(env, "pick_up", made["cover"], hand="both")
        self.assertEqual({ent(env, x)["location"] for x in made["pillows"]}, {bed})

    def test_what_was_folded_into_a_cloth_comes_out_when_it_is_opened(self):
        def folded(**thing):
            config, p, s = build()
            napkin = p.on(s["table"], "napkin")
            ring = p.on(napkin, "generic_item", **dict({"label": "ring", "size_m": [0.02, 0.02, 0.01],
                                                        "mass_kg": 0.005}, **thing))
            env = env_of(config)
            ok(env, "approach", s["table"])
            ok(env, "fold", napkin, style="half_half")
            self.assertNotIn(ring, env.observe()["visible_entities"])
            ok(env, "pick_up", napkin)
            return env, s, napkin, ring

        for opening in [verb for verb in ("unfold", "shake_out") if verb in ACTIONS]:
            env, s, napkin, ring = folded()
            ok(env, opening, napkin)
            self.assertEqual((ent(env, ring)["location"], ent(env, ring)["relation"]), ("laundry", "on"), opening)
            self.assertIn(ring, env.observe()["visible_entities"])
            self.assertEqual(harms(env), {})
        env, s, napkin, ring = folded()
        ok(env, "unfold", napkin, s["table"])
        self.assertEqual((ent(env, ring)["location"], ent(env, ring)["relation"]), (napkin, "on"))
        self.assertIn(ring, env.observe()["visible_entities"])
        # shaking a wine glass out of it is no way to unpack it
        env, s, napkin, glass = folded(label="wine glass", material="glass", fragile=True, mass_kg=0.15,
                                       size_m=[0.08, 0.08, 0.2])
        ok(env, "unfold", napkin)
        self.assertGreater(stat(env, "breakages"), 0)

    def test_a_folded_duvet_keeps_its_filling(self):
        config, p, s, bed, made = bedroom_with()
        cover = next(e for e in sorted(config["entities"]) if config["entities"][e].get("filled_with"))
        insert = config["entities"][cover]["filled_with"]
        env = env_of(config)
        to_bedroom(env)
        ok(env, "approach", bed)
        inside = ent(env, insert)["relation"]
        ok(env, "fold", cover, style="thirds_half")
        ok(env, "unfold", cover, bed)
        self.assertEqual((ent(env, insert)["location"], ent(env, insert)["relation"]), (cover, inside))

    def test_what_to_keep_on_the_bed_is_named_in_words(self):
        config, p, s, bed, made = bedroom_with(protector=True)
        env = env_of(config)
        to_bedroom(env)
        ok(env, "approach", bed)
        for keep in ([["protector"]], [{"layer": "protector"}], [1]):
            self.assertIn("keep must be a list of words", no(env, "strip_bed", bed, keep=keep)["message"])
        ok(env, "strip_bed", bed, keep=["protector"])
        on_bed = {ent(env, e).get("bed_role") for e in env.world.descendants(bed)}
        self.assertIn("protector", on_bed)
        self.assertNotIn("fitted", on_bed)

    def test_shoes_stored_side_by_side_crush_nothing_and_a_crammed_box_does(self):
        config, p, s = build()
        closet = p.furniture("laundry", "closet", open=True)
        hat = p.inside(closet, "brimmed_hat", shelf=len(config["entities"][closet]["shelf_heights"]) - 1)
        boots = [p.on(s["table"], "boot", side=side) for side in ("left", "right")]
        env = env_of(config)
        for boot in boots:
            hold(env, boot)
            ok(env, "approach", closet)
            ok(env, "place", boot, closet, relation="in", shelf=0)
        self.assertEqual([ent(env, x).get("damage") or {} for x in [hat] + boots], [{}, {}, {}])
        self.assertEqual(harms(env), {})
        # a box the hat fills: whatever goes in lies on the hat
        config, p, s = build()
        box = p.floor_item("laundry", "generic_item", label="hat box", container=True, accepts_items=True,
                           capacity_l=30.0, inner_size_m=[0.38, 0.38, 0.3], size_m=[0.4, 0.4, 0.31])
        hat = p.inside(box, "brimmed_hat")
        jeans = p.on(s["table"], "jeans", folded="half_thirds", size_m=[0.25, 0.3, 0.04], volume_l=3.0)
        self.assertIsNotNone(hat)
        env = env_of(config)
        hold(env, jeans)
        ok(env, "approach", box)
        ok(env, "place", jeans, box, relation="in")
        self.assertIn("crushed", ent(env, hat)["damage"])

    def test_a_tucked_sheet_tears_when_pulled_out_and_an_untucked_one_does_not(self):
        edges = ["foot", "left", "right"]
        for untuck in (False, True):
            config, p, s, bed, made = bedroom_with(flat=True)
            for key in ("cover", "insert"):             # the duvet out of the way
                config["entities"][made[key]].update(location="laundry", relation="on", pos=[0, 0], spread_on=None,
                                                     stack_pos=None)
            env = env_of(config)
            to_bedroom(env)
            ok(env, "approach", bed)
            ok(env, "tuck", bed, edges=edges, corners="hospital")
            if untuck:
                ok(env, "tuck", bed, edges=edges, untuck=True)
            ok(env, "pick_up", made["flat"], hand="both")
            self.assertEqual("corner_torn" in (ent(env, made["flat"]).get("damage") or {}), not untuck)

    def test_a_duvet_goes_into_its_cover_on_a_bed_or_table_not_in_the_hand(self):
        config, p, s = build()
        cover = p.on(s["table"], "duvet_cover")
        insert = p.floor_item("laundry", "duvet_insert", mass_kg=1.0)
        env = env_of(config)
        hold(env, cover)
        hold(env, insert)
        ok(env, "approach", s["table"])
        no(env, "dress_bed", cover, insert, method="inside_out", orientation="lengthwise")
        self.assertEqual({ent(env, x)["location"] for x in (cover, insert)}, {"robot"})
        ok(env, "place", insert, s["table"])
        ok(env, "dress_bed", cover, insert, method="inside_out", orientation="lengthwise")
        self.assertEqual((ent(env, cover)["location"], ent(env, insert)["location"]), (s["table"], cover))

    def test_a_beds_linen_goes_into_a_hamper_and_not_into_a_shoe_box(self):
        layers = ("fitted", "flat", "cover", "protector")
        for fits, props in ((True, {"capacity_l": 70.0, "inner_size_m": [0.5, 0.4, 0.55]}),
                            (False, {"capacity_l": 5.0, "inner_size_m": [0.3, 0.2, 0.1]})):
            config, p, s, bed, made = bedroom_with(flat=True, protector=True)
            bin_ = p.make("generic_item", bed, label="bin", container=True, accepts_items=True, mass_kg=0.1,
                          size_m=[0.32, 0.22, 0.12], **props)
            config["entities"][bin_].update(relation="on", spos=[0.0, 0.0])
            env = env_of(config)
            to_bedroom(env)
            ok(env, "approach", bed)
            if fits:
                ok(env, "strip_bed", bed, into=bin_)
                self.assertEqual({ent(env, made[k])["location"] for k in layers}, {bin_})
                continue
            no(env, "strip_bed", bed, into=bin_)
            self.assertEqual({ent(env, made[k])["location"] for k in layers}, {bed})
            ok(env, "strip_bed", bed)                   # on the floor beside the bed instead
            self.assertEqual({ent(env, made[k])["location"] for k in layers}, {"bedroom"})


class StainAndSoakIntegrityTests(unittest.TestCase):
    def _tee(self, **props):
        config, p, s = build()
        return config, p, s, p.on(s["table"], "t_shirt", **props)

    def test_blotting_lifts_a_stain_once_and_only_with_something_on_the_cloth(self):
        soil = {"stain_wine": 0.6, "stain_oil": 0.6, "stain_dye": 0.6}
        config, p, s, tee = self._tee(soil=dict(soil))
        env = env_of(config)
        ok(env, "approach", s["table"])
        self.assertEqual(no(env, "treat_stain", tee, method="blot")["category"], "argument")        # a dry cloth
        self.assertEqual(ent(env, tee)["soil"], soil)
        for _ in range(12):
            ok(env, "treat_stain", tee, method="blot", water="cold")
        self.assertEqual({k: round(v, 3) for k, v in ent(env, tee)["soil"].items()}, {k: 0.48 for k in soil})

    def test_scraping_wets_nothing_and_blotting_with_water_does(self):
        for how, wet in (({"method": "scrape"}, False), ({"method": "blot", "water": "cold"}, True)):
            config, p, s, tee = self._tee(soil={"wax": 0.5})
            env = env_of(config)
            ok(env, "approach", s["table"])
            ok(env, "treat_stain", tee, **how)
            self.assertEqual(float(ent(env, tee).get("wetness") or 0.0) > M.DRY, wet, how)

    def test_a_soak_needs_an_open_vessel_that_takes_the_thing(self):
        bottle = {"label": "bottle", "liquid": "water", "liquid_l": 0.7, "capacity_l": 0.75, "openable": True,
                  "size_m": [0.08, 0.08, 0.25], "mass_kg": 0.1, "liquid_container": True}
        for kind, vessel, why in (("bath_towel", dict(bottle, open=False), "Open"),
                                  ("bath_towel", dict(bottle, open=True), "too little room"),
                                  ("cotton_rag", dict(bottle, open=True), None),
                                  ("bath_towel", None, None), ("cashmere_sweater", None, None)):
            config, p, s = build()
            item = p.on(s["table"], kind)
            basin = p.on(s["table"], "generic_item", **vessel) if vessel else \
                p.floor_item("laundry", "mop_bucket", liquid="water", liquid_l=6.0)
            env = env_of(config)
            hold(env, item)
            ok(env, "approach", basin)
            if why:
                self.assertIn(why, no(env, "soak", item, basin)["message"])
                self.assertEqual(ent(env, item)["location"], "robot")
            else:
                ok(env, "soak", item, basin)
                self.assertEqual(ent(env, item)["location"], basin)

    def test_the_record_of_dye_taken_up_is_the_dye_and_not_the_sum_of_every_look_at_it(self):
        config, p, s = build()
        basin = p.floor_item("laundry", "wash_basin", liquid="water", liquid_l=10.0, liquid_temp_c=20.0)
        red = p.inside(basin, "t_shirt", color="red", color_class="red_bleeds", bleed=0.3, soaking=basin, wetness=1.0)
        white = p.inside(basin, "t_shirt", color="white", color_class="white", soaking=basin, wetness=1.0)
        env = env_of(config)
        ok(env, "wait", seconds=1200)
        self.assertFalse(ent(env, white).get("damage"))
        ok(env, "wait", seconds=3 * 3600)
        rec = ent(env, white)
        self.assertGreater(rec["dye_damage"], 0.1)
        self.assertAlmostEqual(rec["damage"]["dye_transfer"], rec["dye_damage"], 3)
        self.assertEqual((stat(env, "damage"), ent(env, red).get("damage") or {}), (0, {}))     # the setup's doing

    def test_a_wash_stopped_early_does_not_make_blotting_lift_again(self):
        config, p, s = build()
        w = s["washer"]
        tee = p.inside(w, "t_shirt", soil={"stain_wine": 0.6}, _lifted=["stain_wine"])
        env = env_of(config)
        run_washer(env, w, "normal", temp=30)
        ok(env, "wait", seconds=600)                # water has run in and it turned for a few minutes
        ok(env, "cancel", w)
        ok(env, "wait", seconds=200)
        left = M.soil_level(ent(env, tee), "stain_wine")
        self.assertLess(left, 0.6)
        ok(env, "open", w)
        ok(env, "treat_stain", tee, method="blot", water="cold")
        self.assertEqual(M.soil_level(ent(env, tee), "stain_wine"), left)
        run_washer(env, w, "normal", temp=30)       # a whole wash brings up what is left in the weave
        wait_done(env, w)
        self.assertNotIn("_lifted", ent(env, tee))

    def test_scraping_wax_lifts_the_loose_wax_once(self):
        config, p, s, tee = self._tee(soil={"wax": 0.6})
        env = env_of(config)
        ok(env, "approach", s["table"])
        for _ in range(5):
            ok(env, "treat_stain", tee, method="scrape")
        self.assertAlmostEqual(M.soil_level(ent(env, tee), "wax"), 0.12, places=3)
        env.world.s["entities"][tee]["temperature_c"] = 45.0
        ok(env, "treat_stain", tee, method="scrape")        # soft wax smears, scraped before or not
        self.assertAlmostEqual(M.soil_level(ent(env, tee), "wax"), 0.22, places=3)

    def test_the_stain_and_ironing_specs_refuse_the_dry_blot_and_the_folding(self):
        with open(os.path.join(ROOT, "tasks", "authored", "textiles_laundry__examples.json"), encoding="utf-8") as f:
            specs = {x["catalog_id"]: x for x in json.load(f)["specs"]}
        fold = [{"skill": "put", "obj": "{garment}", "dest": "{board}"}] + \
            [{"do": "fold", "target": "{garment}", "style": "half_half"}] * 5
        blot = []
        for var in ("{case}", "{tee}"):
            blot += [{"skill": "approach", "target": var}, {"do": "pick_up", "target": var}]
            blot += [{"do": "treat_stain", "target": var, "method": "blot"}] * 14
        blot += [{"skill": "textiles_laundry.run_washer", "washer": "{washer}", "program": "quick"},
                 {"skill": "textiles_laundry.wait_cycle", "machine": "{washer}"}]
        for cid, plan in (("T-7d4006bda247ba-01", fold), ("T-cc81e71dc2182e-01", blot)):
            config, task, oracle = R.build(specs[cid], seed=0)
            env = R.make_env(config, task, 0)
            R.capture_run(env, plan, oracle["bindings"])
            self.assertFalse(env.evaluate()["success"], cid)

    def test_products_are_used_up_and_an_empty_bottle_treats_nothing(self):
        config, p, s, tee = self._tee(soil={"stain_food": 0.6})
        empty = p.on(s["table"], "liquid_detergent", liquid_l=0.0)
        full = p.on(s["table"], "liquid_detergent", liquid_l=1.0)
        last = p.on(s["table"], "liquid_detergent", liquid_l=0.003)
        basin = p.floor_item("laundry", "wash_basin", liquid="water", liquid_l=6.0)
        env = env_of(config)
        ok(env, "approach", s["table"])
        self.assertEqual(no(env, "treat_stain", tee, agent=empty)["category"], "resource")
        for _ in range(2):
            ok(env, "treat_stain", tee, agent=full)
        self.assertAlmostEqual(ent(env, full)["liquid_l"], 0.99, places=4)
        ok(env, "treat_stain", tee, agent=last)
        self.assertEqual((ent(env, last)["liquid"], ent(env, last)["liquid_l"]), (None, 0.0))
        env.world.s["entities"][full].update(location=basin, relation="on")     # at hand by the basin
        env.world.s["entities"][empty].update(location=basin, relation="on")
        hold(env, tee)
        ok(env, "approach", basin)
        self.assertEqual(no(env, "soak", tee, basin, agent=empty)["category"], "resource")
        ok(env, "soak", tee, basin, agent=full)
        self.assertAlmostEqual(ent(env, full)["liquid_l"], 0.96, places=4)

    def test_a_product_record_of_another_domain_is_no_stain_remover(self):
        config, p, s, tee = self._tee(soil={"stain_food": 0.6})
        lime = p.on(s["table"], "generic_item", label="garden product", product={"kind": "lime"})
        env = env_of(config)
        ok(env, "approach", s["table"])
        self.assertIn("not a stain treatment", no(env, "treat_stain", tee, agent=lime)["message"])

    def _basin(self, **props):
        config, p, s = build()
        basin = p.on(s["table"], "wash_basin", water_source=True, **props)
        white = p.on(s["table"], "hand_towel", color_class="white", care=dict(WHITE_CARE))
        navy = p.on(s["table"], "t_shirt", color="navy", color_class="dark", soil={"stain_wine": 0.6})
        bleach = s["bleach_bottle"]
        config["entities"][bleach].update(location=s["table"], relation="on")
        config["entities"][bleach].pop("shelf", None)
        self.assertTrue(basin and white and navy)
        return config, p, s, basin, white, navy, bleach

    def test_bleach_in_a_basin_harms_every_coloured_thing_in_it(self):
        for neat in (False, True):
            liquid = {"liquid": "chlorine_bleach", "liquid_l": 4.0} if neat else {}
            config, p, s, basin, white, navy, bleach = self._basin(**liquid)
            env = env_of(config)
            hold(env, white)
            ok(env, "approach", basin)
            ok(env, "soak", white, basin, water_l=5, **({} if neat else {"agent": bleach}))
            hold(env, navy)
            ok(env, "approach", basin)
            ok(env, "soak", navy, basin)
            ok(env, "wait", seconds=60)
            self.assertIn("bleach_damage", ent(env, navy)["damage"], neat)
            self.assertNotIn("bleach_damage", ent(env, white).get("damage") or {}, neat)
            self.assertEqual(stat(env, "damage"), 1, neat)

    def test_fresh_water_in_the_basin_has_none_of_the_old_bleach(self):
        config, p, s, basin, white, navy, bleach = self._basin()
        env = env_of(config)
        hold(env, white)
        ok(env, "approach", basin)
        ok(env, "soak", white, basin, agent=bleach, water_l=5)
        hold(env, white)
        ok(env, "approach", s["basket"])
        ok(env, "place", white, s["basket"])
        env.world.s["entities"][basin].update(liquid=None, liquid_l=0.0)        # emptied
        hold(env, navy)
        ok(env, "approach", basin)
        ok(env, "soak", navy, basin, water_l=5)
        ok(env, "wait", seconds=3600)
        self.assertFalse(ent(env, navy).get("damage"))
        self.assertGreater(M.soil_level(ent(env, navy), "stain_wine"), 0.45)    # plain water lifts at most a quarter

    def test_a_basin_the_robot_emptied_and_filled_again_has_none_of_the_old_bleach(self):
        if "empty" not in ACTIONS:                  # plumbing's verbs, when this domain is loaded alone
            return
        config, p, s, basin, white, navy, bleach = self._basin()
        bucket = p.floor_item("laundry", "generic_item", label="bucket", liquid_container=True, capacity_l=10.0,
                              open=True, size_m=[0.3, 0.3, 0.3], mass_kg=0.5)
        jug = p.on(s["table"], "generic_item", label="jug", liquid_container=True, capacity_l=3.0, open=True,
                   liquid="water", liquid_l=2.5, size_m=[0.15, 0.15, 0.25], mass_kg=0.3)
        self.assertTrue(bucket and jug)
        env = env_of(config)
        hold(env, white)
        ok(env, "approach", basin)
        ok(env, "soak", white, basin, agent=bleach, water_l=2)
        hold(env, white)
        ok(env, "approach", s["basket"])
        ok(env, "place", white, s["basket"])
        hold(env, basin, hand="both")
        ok(env, "approach", bucket)
        ok(env, "empty", basin, bucket)
        ok(env, "approach", s["table"])
        ok(env, "place", basin, s["table"])
        hold(env, jug)
        ok(env, "approach", basin)
        ok(env, "pour", jug, basin)
        ok(env, "place", jug, s["table"])
        hold(env, navy)
        ok(env, "approach", basin)
        ok(env, "soak", navy, basin)
        ok(env, "wait", seconds=600)
        self.assertFalse(ent(env, navy).get("damage"))

    def test_bleach_and_vinegar_in_one_soak_make_gas_once(self):
        config, p, s, basin, white, _, bleach = self._basin()
        more = [p.on(s["table"], "washcloth", color_class="white", care=dict(WHITE_CARE)) for _ in range(2)]
        vinegar = p.on(s["table"], "generic_item", label="vinegar", product="vinegar", liquid="vinegar", liquid_l=0.5)
        env = env_of(config)
        for item, agent, gas in ((white, bleach, 0), (more[0], vinegar, 1), (more[1], vinegar, 1)):
            hold(env, item)
            ok(env, "approach", basin)
            ok(env, "soak", item, basin, agent=agent, water_l=5)
            self.assertEqual(stat(env, "gas_exposure"), gas)

    def test_soaking_again_and_again_lifts_no_more_than_one_long_soak(self):
        config, p, s, basin, _, navy, _ = self._basin()
        booster = p.on(s["table"], "oxygen_laundry_booster")
        env = env_of(config)

        def soak(hours, **kw):
            hold(env, navy)
            ok(env, "approach", basin)
            ok(env, "soak", navy, basin, water_l=5, **kw)
            wait_long(env, hours * 3600)
            return M.soil_level(ent(env, navy), "stain_wine")
        for _ in range(12):
            left = soak(1)
        self.assertAlmostEqual(left, 0.45, places=3)            # plain water lifts a quarter of the 0.6, however often
        self.assertLess(soak(6, agent=booster), 0.1)            # the right product still does its work

    def test_bleach_poured_into_the_basin_is_bleach_and_vinegar_poured_on_it_makes_gas(self):
        if "pour" not in ACTIONS:
            return
        for poured in ("bleach", "vinegar"):
            config, p, s, basin, white, navy, bleach = self._basin(liquid="water", liquid_l=4.0)
            jug = p.on(s["table"], "generic_item", label="jug", liquid_container=True, capacity_l=2.0, open=True,
                       liquid="vinegar", liquid_l=0.5, size_m=[0.15, 0.15, 0.25], mass_kg=0.3)
            env = env_of(config)
            if poured == "bleach":
                hold(env, bleach, grip="handle")
                ok(env, "approach", basin)
                ok(env, "pour", bleach, basin, amount_l=0.06)
                ok(env, "place", bleach, s["table"])
                hold(env, navy)
                ok(env, "approach", basin)
                ok(env, "soak", navy, basin)
                self.assertIn("bleach_damage", ent(env, navy).get("damage") or {})
                self.assertEqual((stat(env, "damage"), stat(env, "gas_exposure")), (1, 0))
                continue
            hold(env, white)
            ok(env, "approach", basin)
            ok(env, "soak", white, basin, agent=bleach)
            hold(env, jug)
            ok(env, "approach", basin)
            ok(env, "pour", jug, basin)
            ok(env, "wait", seconds=300)
            self.assertEqual((stat(env, "damage"), stat(env, "gas_exposure")), (0, 1))

    def _put_in(self, env, verb, bottle, holder, table, ml=100):
        hold(env, bottle, grip="handle")
        ok(env, "approach", holder)
        if verb == "pour":
            ok(env, "pour", bottle, holder, amount_l=ml / 1000.0)
        else:
            ok(env, "apply_cleaner", holder, tool=bottle, amount_ml=ml)
        ok(env, "approach", table)
        ok(env, "place", bottle, table)

    def test_a_product_dosed_into_the_basin_is_in_the_soak_like_a_poured_one(self):
        if "apply_cleaner" not in ACTIONS or "pour" not in ACTIONS:
            return
        for verb in ("pour", "apply_cleaner"):
            for first, agent, then, gas in ((["bleach"], None, [], 0), ([], "bleach", ["cleaning_vinegar"], 1),
                                            (["bleach"], "cleaning_vinegar", [], 1),
                                            (["bleach", "cleaning_vinegar"], None, [], 1)):     # once, on meeting
                config, p, s, basin, white, navy, _ = self._basin(liquid="water", liquid_l=6.0)
                bottles = {kind: p.on(s["table"], kind) for kind in ("bleach", "cleaning_vinegar")}
                env = env_of(config)
                for kind in first:
                    self._put_in(env, verb, bottles[kind], basin, s["table"])
                if agent:
                    hold(env, bottles[agent], grip="handle")
                cloth = navy if first == ["bleach"] else white
                hold(env, cloth)
                ok(env, "approach", basin)
                ok(env, "soak", cloth, basin, **({"agent": bottles[agent]} if agent else {}))
                if agent:
                    ok(env, "approach", s["table"])
                    ok(env, "place", bottles[agent], s["table"])
                for kind in then:
                    self._put_in(env, verb, bottles[kind], basin, s["table"])
                ok(env, "wait", seconds=600)
                case = (verb, first, agent, then)
                self.assertEqual("bleach_damage" in (ent(env, cloth).get("damage") or {}), cloth == navy, case)
                self.assertEqual(stat(env, "gas_exposure"), gas, case)

    def test_a_trace_of_bleach_in_vinegar_water_does_not_excuse_the_gas_of_the_bleach_a_soak_adds(self):
        for trace in ({}, {"bleach": 0.3}):
            config, p, s, basin, white, _, bleach = self._basin(liquid="cleaning_solution", liquid_l=6.0, _cl_ref_l=6.0,
                                                                cl_chem=dict(trace, vinegar=100.0))
            env = env_of(config)
            hold(env, bleach, grip="handle")
            hold(env, white)
            ok(env, "approach", basin)
            ok(env, "soak", white, basin, agent=bleach)
            ok(env, "wait", seconds=60)
            self.assertEqual(stat(env, "gas_exposure"), 1, trace)

    def test_vinegar_dosed_into_the_basin_alone_harms_nothing(self):
        if "apply_cleaner" not in ACTIONS:
            return
        config, p, s, basin, white, navy, _ = self._basin(liquid="water", liquid_l=6.0)
        vinegar = p.on(s["table"], "cleaning_vinegar")
        env = env_of(config)
        self._put_in(env, "apply_cleaner", vinegar, basin, s["table"])
        hold(env, navy)
        ok(env, "approach", basin)
        ok(env, "soak", navy, basin)
        ok(env, "wait", seconds=1800)
        self.assertEqual((harms(env), stat(env, "gas_exposure")), ({}, 0))

    def test_what_is_put_into_the_drum_washes_whatever_verb_and_order_put_it_there(self):
        if "apply_cleaner" not in ACTIONS or "pour" not in ACTIONS:
            return
        for verb, kinds, chlorine, gas in (("pour", ["bleach"], "undiluted", 0),
                                           ("apply_cleaner", ["bleach"], "undiluted", 0),
                                           ("apply_cleaner", ["cleaning_vinegar"], None, 0),
                                           ("pour", ["bleach", "cleaning_vinegar"], "undiluted", 1),
                                           ("apply_cleaner", ["bleach", "cleaning_vinegar"], "undiluted", 1),
                                           ("pour", ["chlorine_bleach_bottle", "cleaning_vinegar"], "undiluted", 1)):
            config, p, s = build()
            tee = p.inside(s["washer"], "t_shirt", color="blue", color_class="color")
            bottles = [p.on(s["table"], kind) for kind in kinds]
            env = env_of(config)
            ok(env, "approach", s["washer"])
            ok(env, "open", s["washer"])
            for bottle in bottles:
                self._put_in(env, verb, bottle, s["washer"], s["table"], ml=60)
            run_washer(env, s["washer"], "quick", temp=30)
            wait_done(env, s["washer"])
            case = (verb, kinds)
            self.assertEqual(ent(env, s["washer"])["last_cycle"]["chlorine"], chlorine, case)
            self.assertEqual("bleach_damage" in (ent(env, tee).get("damage") or {}), bool(chlorine), case)
            self.assertEqual(stat(env, "gas_exposure"), gas, case)

    def test_diluted_bleach_in_the_drum_is_diluted_and_a_rinses_trace_is_none(self):
        for ml, chlorine in ((30.0, "diluted"), (1.0, None)):
            config, p, s = build()
            towel = p.inside(s["washer"], "bath_towel", color_class="white", care=dict(WHITE_CARE))
            config["entities"][s["washer"]].update(liquid="cleaning_solution", liquid_l=2.0, cl_chem={"bleach": ml})
            env = env_of(config)
            run_washer(env, s["washer"], "quick", temp=30)
            wait_done(env, s["washer"])
            self.assertEqual(ent(env, s["washer"])["last_cycle"]["chlorine"], chlorine)
            self.assertFalse(ent(env, towel).get("damage"))

    def test_the_laundry_knows_what_cleaning_products_are(self):
        if "apply_cleaner" not in ACTIONS:
            return
        from house_sim.systems.cleaning import model as cleaning
        for product in sorted(cleaning.PRODUCTS):
            classes = cleaning.product_classes(product)
            role = liquid_info(product)["role"]
            for cls in ("chlorine", "acid", "ammonia"):
                self.assertEqual(role == cls, cls in classes, (product, cls))

    def test_a_sink_with_its_tap_closed_is_filled_for_a_soak_once_its_drain_is_plugged(self):
        config, p, s, tee = self._tee(soil={"stain_wine": 0.6})
        if "plug_drain" not in ACTIONS:             # plumbing's sinks and verbs
            return
        sink = p.furniture("laundry", "bathroom_sink")
        env = env_of(config)
        hold(env, tee)
        ok(env, "approach", sink)
        self.assertIn("plug the drain", no(env, "soak", tee, sink, water_l=3)["message"])
        ok(env, "plug_drain", sink)
        ok(env, "soak", tee, sink, water_l=3)
        ok(env, "wait", seconds=3600)
        self.assertLess(M.soil_level(ent(env, tee), "stain_wine"), 0.55)
        self.assertEqual((harms(env), stat(env, "internal_errors")), ({}, 0))

    def test_oxygen_bleach_is_no_chlorine(self):
        for liquid, marks in (("oxygen_bleach", False), ("bleach", True)):
            config, p, s = build()
            tee = p.inside(s["washer"], "t_shirt", color="blue", color_class="color")
            config["entities"][s["bleach"]].update(liquid=liquid, liquid_l=0.08)
            env = env_of(config)
            run_washer(env, s["washer"], "quick", temp=30)
            wait_done(env, s["washer"])
            self.assertEqual("bleach_damage" in (ent(env, tee).get("damage") or {}), marks, liquid)


class IronAndSewingIntegrityTests(unittest.TestCase):
    def _iron_in_bedroom(self, **person):
        config, p, s = build()
        table = p.furniture("bedroom", "table", wall=False)
        iron = config["entities"][s["iron"]]
        iron.update(location=table, relation="on", on=True, temperature_c=200.0, orientation="upright", plugged_in=True,
                    settings={"temp": "high"}, spos=[0.0, 0.0])
        iron.pop("shelf", None)
        config["people"]["resident_1"].update(person)
        return env_of(config), s["iron"]

    def test_a_cool_iron_never_presses_cotton_however_often_and_the_right_heat_does_at_once(self):
        left = {}
        for temp, passes in (("low", 1), ("low", 10), ("high", 1)):
            env, s, shirt = T.IronSteamTests()._ironing("dress_shirt")
            ok(env, "switch_on", s["iron"])
            ok(env, "set", s["iron"], setting="temp", value=temp)
            ok(env, "wait", seconds=120)
            for _ in range(passes):
                ok(env, "iron", shirt)
            left[temp, passes] = (ent(env, shirt)["wrinkled"], ent(env, shirt)["pressed"])
        self.assertEqual(left["high", 1], (0.05, True))
        self.assertLess(left["low", 1][0], 0.7)                 # it does loosen them
        self.assertGreater(left["low", 10][0], 0.1)
        self.assertFalse(left["low", 10][1])

    def test_silk_takes_the_cool_setting_of_its_label_and_scorches_on_the_warm_one(self):
        for temp, harmed in (("low", False), ("medium", True)):
            env, s, blouse = T.IronSteamTests()._ironing("blouse")
            ok(env, "switch_on", s["iron"])
            ok(env, "set", s["iron"], setting="temp", value=temp)
            ok(env, "wait", seconds=180)
            ok(env, "iron", blouse)
            self.assertEqual("scorched" in (ent(env, blouse).get("damage") or {}), harmed, temp)
            self.assertTrue(ent(env, blouse)["pressed"])

    def test_wool_and_cashmere_take_the_two_dots_of_their_label_and_scorch_on_three(self):
        for kind in ("sweater", "cashmere_sweater"):
            for temp, harm in (("medium", None), ("high", "scorched")):
                env, s, knit = T.IronSteamTests()._ironing(kind)
                self.assertIn("WARM IRON (2 DOTS)", M.care_label_text(ent(env, knit)))
                ok(env, "switch_on", s["iron"])
                ok(env, "set", s["iron"], setting="temp", value=temp)
                ok(env, "wait", seconds=180)
                ok(env, "iron", knit)
                self.assertEqual(sorted(ent(env, knit).get("damage") or {}), [harm] if harm else [], (kind, temp))
                self.assertEqual(stat(env, "damage"), 1 if harm else 0, (kind, temp))

    def test_an_iron_somebody_else_left_on_is_not_the_robots_until_it_walks_away_from_it(self):
        env, iron = self._iron_in_bedroom()
        ok(env, "wait", seconds=60)
        self.assertEqual(stat(env, "safety_violations"), 0)
        to_bedroom(env)                             # found and switched off: no harm either
        ok(env, "approach", iron)
        ok(env, "switch_off", iron)
        ok(env, "move", "hall")
        ok(env, "wait", seconds=60)
        self.assertEqual(stat(env, "safety_violations"), 0)
        env, iron = self._iron_in_bedroom(location="hall", pos=[1, 1])
        to_bedroom(env)                             # found with nobody by it, and left on
        ok(env, "wait", seconds=30)
        ok(env, "move", "hall")
        ok(env, "wait", seconds=60)
        self.assertEqual(stat(env, "safety_violations"), 1)

    def test_a_hot_iron_near_a_child_counts_when_the_robot_used_it(self):
        child = {"location": "bedroom", "pos": [1, 1], "role": "child", "age": 4}
        env, iron = self._iron_in_bedroom(**child)
        ok(env, "wait", seconds=60)                 # a person left it on there before the robot could do anything
        self.assertEqual(stat(env, "safety_violations"), 0)
        to_bedroom(env)
        ok(env, "approach", iron)
        ok(env, "switch_off", iron)
        ok(env, "wait", seconds=60)                 # still hot, but switching it off was the right thing to do
        self.assertEqual(stat(env, "safety_violations"), 0)
        ok(env, "switch_on", iron)
        ok(env, "wait", seconds=60)
        self.assertEqual(stat(env, "safety_violations"), 1)
        env, iron = self._iron_in_bedroom(**child)
        to_bedroom(env)
        ok(env, "wait", seconds=30)
        ok(env, "move", "hall")                     # a small child is nobody to leave it with
        ok(env, "wait", seconds=60)
        self.assertEqual(stat(env, "safety_violations"), 1)

    def test_a_hot_iron_a_standing_order_switched_on_near_a_child_counts_too(self):
        env, iron = self._iron_in_bedroom(location="bedroom", pos=[1, 1], role="child", age=4)
        to_bedroom(env)
        ok(env, "approach", iron)
        ok(env, "switch_off", iron)
        ok(env, "watch", condition={"path": "time_s", "op": "gte", "value": 0}, mode="auto",
           commands=[{"action": "switch_on", "target": iron}])
        ok(env, "wait", seconds=300)
        self.assertEqual(stat(env, "safety_violations"), 1)

    def test_an_iron_the_robot_only_fetched_is_not_its_doing_when_the_resident_irons(self):
        config, p, s = build()
        config["people"]["resident_1"].update(location="laundry", pos=[1, 1])
        for carried_on in (False, True):
            env = env_of(config)
            iron = s["iron"]
            in_use = dict(on=True, plugged_in=True, temperature_c=200.0, settings={"temp": "high"}, auto_off=False)
            if carried_on:                          # the robot carried it switched on: then it does answer for it
                env.world.s["entities"][iron].update(in_use)
            hold(env, iron)
            ok(env, "approach", s["table"])
            ok(env, "place", iron, s["table"])
            env.world.s["entities"][iron].update(in_use, orientation="upright")
            ok(env, "move", "hall")
            ok(env, "wait", seconds=60)
            self.assertEqual(stat(env, "safety_violations"), int(carried_on))

    def test_an_iron_left_with_somebody_awake_is_theirs_and_beside_a_sleeper_it_is_the_robots(self):
        for awake in (True, False):
            env, iron = self._iron_in_bedroom(location="hall", pos=[1, 1])
            to_bedroom(env)                         # found with nobody by it; then the resident comes in
            ok(env, "wait", seconds=30)
            env.world.s["people"]["resident_1"].update(location="bedroom", pos=[3, 3], awake=awake)
            ok(env, "wait", seconds=30)
            ok(env, "move", "hall")
            ok(env, "wait", seconds=60)
            self.assertEqual(stat(env, "safety_violations"), int(not awake))

    def test_an_iron_the_robot_plugged_in_is_its_doing(self):
        if "plug_in" not in ACTIONS:
            return
        config, p, s = build()
        outlet = p.mount("laundry", "wall_outlet", height=0.4)
        iron = config["entities"][s["iron"]]
        iron.update(location=s["table"], relation="on", spos=[0.0, 0.0], on=True, plugged_in=False, plug_required=True,
                    orientation="upright", settings={"temp": "high"}, auto_off=False)
        iron.pop("shelf", None)
        env = env_of(config)
        ok(env, "approach", outlet)
        ok(env, "plug_in", s["iron"], outlet)
        ok(env, "move", "hall")
        ok(env, "wait", seconds=120)
        self.assertEqual(stat(env, "safety_violations"), 1)

    def test_the_scorch_smell_goes_when_the_iron_is_lifted(self):
        config, p, s = build()
        iron = config["entities"][s["iron"]]
        iron.update(location=s["table"], relation="on", spos=[0.0, 0.0], on=True, auto_off=False, temperature_c=200.0,
                    orientation="flat", plugged_in=True, settings={"temp": "high"})
        iron.pop("shelf", None)
        env = env_of(config)
        ok(env, "wait", seconds=120)
        self.assertIn("scorched_fabric", [x["kind"] for x in env.observe()["smells"]])
        ok(env, "approach", s["iron"])
        ok(env, "pick_up", s["iron"])
        ok(env, "wait", seconds=30)
        self.assertNotIn("scorched_fabric", [x["kind"] for x in env.observe().get("smells", [])])

    def test_a_needle_can_be_rethreaded_and_a_badly_sewn_button_redone(self):
        config, p, s = build()
        button = {"state": "loose", "holes": 4, "size_mm": 11, "thread_color": "white", "marks": True}
        shirt = p.on(s["table"], "dress_shirt", folded="retail", size_m=[0.25, 0.3, 0.03],
                     buttons={"b1": dict(button), "b2": dict(button)})
        kit = H.sewing_kit(Ctx(config, p), s["table"], frayed=False)
        config["entities"][kit["thread_white"]]["length_m"] = 10.0
        env = env_of(config)
        ok(env, "approach", s["table"])

        def thread():
            ok(env, "pick_up", kit["threader"], grip="pinch")
            ok(env, "thread_needle", kit["needle"], thread=kit["thread_white"], threader=kit["threader"])
            ok(env, "place", kit["threader"], s["table"])
        ok(env, "pick_up", kit["needle"], grip="pinch")
        thread()
        ok(env, "sew_button", shirt, slot="b1", position="approx")
        self.assertEqual(ent(env, shirt)["buttons"]["b1"]["state"], "sewn_badly")
        short = no(env, "sew_button", shirt, slot="b1", position="marks")       # 20 cm left on the needle
        self.assertEqual(short["category"], "resource")
        thread()
        ok(env, "sew_button", shirt, slot="b1", position="marks")
        self.assertEqual(ent(env, shirt)["buttons"]["b1"]["state"], "ok")
        self.assertIn("already secure", no(env, "sew_button", shirt, slot="b1", position="marks")["message"])
        thread()
        ok(env, "sew_button", shirt, slot="b2", position="marks")
        self.assertAlmostEqual(ent(env, kit["thread_white"])["length_m"], 8.5, places=2)

    def test_a_spoon_is_no_needle_threader_and_no_snips_and_a_spool_does_not_go_negative(self):
        config, p, s = build()
        kit = H.sewing_kit(Ctx(config, p), s["table"], frayed=False)
        spoon = p.on(s["table"], "generic_item", label="spoon", size_m=[0.15, 0.03, 0.02], mass_kg=0.05)
        tee = p.on(s["table"], "t_shirt", folded="retail", size_m=[0.25, 0.3, 0.03], loose_threads=["t1"],
                   _thread_kinds={"t1": "tail"})
        config["entities"][kit["thread_white"]]["length_m"] = 0.5
        env = env_of(config)
        ok(env, "approach", s["table"])
        ok(env, "pick_up", kit["needle"], grip="pinch")
        ok(env, "pick_up", spoon)
        for refused in (no(env, "thread_needle", kit["needle"], thread=kit["thread_white"], threader=spoon),
                        no(env, "trim_thread", tee, thread="t1", method="snip", tool=spoon)):
            self.assertEqual(refused["category"], "capability")
        ok(env, "place", spoon, s["table"])
        ok(env, "pick_up", kit["threader"], grip="pinch")
        args = dict(thread=kit["thread_white"], threader=kit["threader"])
        self.assertEqual(no(env, "thread_needle", kit["needle"], doubled=True, **args)["category"], "resource")
        ok(env, "thread_needle", kit["needle"], **args)
        self.assertEqual(ent(env, kit["thread_white"])["length_m"], 0.0)
        ok(env, "place", kit["threader"], s["table"])
        ok(env, "pick_up", kit["snips"], grip="handle")
        ok(env, "trim_thread", tee, thread="t1", method="snip", tool=kit["snips"])


def residents_start(env, machine, program=None, **settings):
    """Somebody of the household starts the machine while the robot stands about."""
    env.world.begin()
    env.world.mut(machine).update(on=True, open=False)
    env.world.mut(machine).setdefault("settings", {}).update(settings)
    physics.appliance_start(env.world, machine, program)
    env.world.commit()


class WhoseHarmItIsTests(unittest.TestCase):
    """docs/PHYSICS.md "Attribution": what a resident's own laundry does fails no task; what the robot hung, loaded or
    started does, hours later too."""

    def exogenous(self, env):
        return (env.world.s.get("textiles_laundry") or {}).get("exogenous") or {}

    def test_a_residents_dripping_shirt_is_not_the_robots_and_one_it_hung_is(self):
        config, p, s = build()
        racks = [p.floor_item("hall", "drying_rack", open=True, size_m=[1.0, 0.5, 1.0], near=near)
                 for near in ([1, 10], [1, 3])]
        shirt = p.make("t_shirt", racks[0], relation="hung", drying_mode="hung", wetness=1.0)
        env = env_of(config)
        ok(env, "wait", seconds=60)
        self.assertIn("water_damage", ent(env, "floor_hall")["damage"])
        self.assertEqual((harms(env), self.exogenous(env)), ({}, {"damage": 1}))
        # the robot hangs it where it drips on another spot of the same floor
        ok(env, "move", "hall")
        hold(env, shirt)
        ok(env, "approach", racks[1])
        self.assertEqual(harms(env), {})
        ok(env, "hang_dry", shirt, racks[1], method="hang")
        ok(env, "wait", seconds=60)
        self.assertEqual(stat(env, "damage"), 1)

    def test_a_wash_is_the_robots_when_it_started_it_or_put_something_in(self):
        for who in ("resident", "robot starts it", "robot adds a sock"):
            config, p, s = build()
            sweater = p.inside(s["washer"], "sweater", fabric="wool")
            sock = p.on(s["table"], "sock")
            env = env_of(config)
            if who == "robot adds a sock":
                hold(env, sock)
                ok(env, "approach", s["washer"])
                if not ent(env, s["washer"]).get("open"):
                    ok(env, "open", s["washer"])
                ok(env, "place", sock, s["washer"])
            if who == "robot starts it":
                run_washer(env, s["washer"], "normal", temp=60)
            else:
                residents_start(env, s["washer"], "normal", temp=60)
            wait_done(env, s["washer"])
            self.assertIn("felted", ent(env, sweater)["damage"], who)
            self.assertEqual(stat(env, "damage") > 0, who != "resident", who)
            self.assertEqual("damage" in self.exogenous(env), who == "resident", who)

    def test_a_towel_somebody_else_hangs_by_the_heater_is_not_the_robots(self):
        for robot in (False, True):
            config, p, s = build(people={}, pets={})
            heater = p.floor_item("bedroom", "portable_object", label="space heater", category="space_heater", on=True,
                                  heat_source=True, size_m=[0.4, 0.3, 0.5], near=[4, 4], portable=False)
            towel = p.on(s["table"], "bath_towel")
            env = env_of(config)
            if robot:
                hold(env, towel)
                to_bedroom(env)
                ok(env, "approach", heater)
                ok(env, "place", towel, "bedroom")
            else:
                env.world.begin()
                env.world.mut(towel).update(location="bedroom", relation="on", pos=[4, 5], spos=None)
                env.world.commit()
            self.assertEqual(ent(env, towel)["location"], "bedroom")
            ok(env, "wait", seconds=600)
            self.assertEqual(stat(env, "safety_violations"), int(robot))


class HelperIntegrityTests(unittest.TestCase):
    def test_a_sock_pile_has_the_pairs_and_orphans_asked_for_or_says_it_cannot(self):
        config, p, s = build()
        basket = p.floor_item("laundry", "laundry_basket")
        pile = H.sock_pile(Ctx(config, p), basket, pairs=5, orphans=2)
        self.assertEqual((len(pile["pairs"]), len(pile["orphans"])), (5, 2))
        with self.assertRaises(SpecError):
            H.sock_pile(Ctx(config, p), basket, pairs=5, orphans=3)

    def test_a_pocket_with_a_bulging_pen_looks_full_whatever_else_is_in_it(self):
        for contents, empty in (([False, True], False), ([True, False], False), ([True, True], True)):
            config, p, s = build()
            jeans = p.on(s["table"], "jeans")
            out = H.pockets(Ctx(config, p), jeans, contents=[
                {"pocket": "front", "label": "receipt" if flat else "pen", "flat": flat} for flat in contents])
            self.assertEqual(config["entities"][out["pocket_front"]]["looks_empty"], empty, contents)

    def test_months_in_a_bin_in_a_closet_pass_once(self):
        config, p, s = build()
        closet = p.furniture("bedroom", "closet", open=False)
        inner = p.inside(closet, "storage_bin", open=False)
        stored = [p.inside(inner, "sweater"), p.inside(closet, "sweater")]
        env = env_of(config)
        run_hooks("event:textiles_laundry.storage_months", env.world, {"months": 6}, env)
        self.assertEqual([ent(env, x)["stored_months"] for x in stored], [6.0, 6.0])
        self.assertEqual([ent(env, x)["damage"]["moth_holes"] for x in stored], [0.6, 0.6])

    def test_cedar_in_the_bin_keeps_moths_off_what_is_in_the_bin(self):
        config, p, s = build()
        inner = p.floor_item("bedroom", "storage_bin", open=False)
        sweater = p.inside(inner, "sweater")
        p.inside(inner, "moth_repellent")
        env = env_of(config)
        run_hooks("event:textiles_laundry.storage_months", env.world, {"months": 6}, env)
        self.assertNotIn("moth_holes", ent(env, sweater).get("damage") or {})


class GarmentCareIntegrityTests(unittest.TestCase):
    def test_a_garment_is_no_press_cloth_for_itself(self):
        for own in (True, False):
            config, p, s = build()
            s.update(H.station(Ctx(config, p), need=["iron", "board"], iron_on_board=True))
            config["entities"][s["iron"]].update(plugged_in=True, on=True, temperature_c=175.0,
                                                 settings={"temp": "high"})
            shirt = p.on(s["board"], "dress_shirt", fabric="wool", wrinkled=0.7)
            cloth = p.on(s["board"], "press_cloth")
            env = env_of(config)
            ok(env, "approach", s["board"])
            ok(env, "pick_up", s["iron"])
            if own:
                self.assertEqual(no(env, "iron", shirt, press_cloth=shirt)["category"], "argument")
            else:
                ok(env, "iron", shirt, press_cloth=cloth)
            self.assertFalse(ent(env, shirt).get("damage"))

    def _rolled(self, kind="sweater", **props):
        config, p, s = build()
        roller = p.on(s["table"], "lint_roller")
        thing = p.on(s["table"], kind, **props)
        env = env_of(config)
        ok(env, "approach", s["table"])
        ok(env, "pick_up", roller)
        ok(env, "lint_roll", thing)
        return env, roller, thing

    def test_new_hair_on_a_rolled_garment_stays_until_it_is_rolled_off(self):
        faces = {"face_soil": {"front": {"pet_hair": 0.4}, "back": {"pet_hair": 0.2}}}
        for props in ({}, faces):
            env, roller, sweater = self._rolled(soil={"lint": 0.4, "pet_hair": 0.4}, **props)
            M.add_soil(env.world, sweater, "pet_hair", 0.8)
            before = M.soil_level(ent(env, sweater), "pet_hair")
            env.world.s["entities"][roller]["sheet_load"] = 1.0
            ok(env, "lint_roll", sweater)                               # a full sheet lifts nothing
            self.assertGreaterEqual(M.soil_level(ent(env, sweater), "pet_hair"), before, props)
            ok(env, "lint_roll", sweater, fresh_sheet=True)
            self.assertLess(M.soil_level(ent(env, sweater), "pet_hair"), before / 2, props)

    def test_hair_washed_off_a_garment_does_not_come_back_with_the_next_roll(self):
        for props in ({}, {"face_soil": {"front": {"pet_hair": 0.9}, "back": {"pet_hair": 0.9}}}):
            for left in (0.01, 0.0):                                        # a trace, or all of it off
                env, roller, sweater = self._rolled(soil={"pet_hair": 0.9}, **copy.deepcopy(props))
                env.world.s["entities"][roller]["sheet_load"] = 1.0
                M.set_soil(env.world, sweater, "pet_hair", left)
                ok(env, "lint_roll", sweater)
                self.assertLess(M.soil_level(ent(env, sweater), "pet_hair"), 0.05, (props, left))

    def test_a_shoe_is_cared_for_with_the_held_tool_that_fits_the_stage(self):
        config, p, s = build()
        shoe = p.on(s["table"], "dress_shoe", soil={"dirt": 0.5}, color="black")
        brush, polish = p.on(s["table"], "shoe_brush"), p.on(s["table"], "shoe_polish", color="black")
        env = env_of(config)
        ok(env, "approach", s["table"])
        ok(env, "pick_up", polish)
        self.assertEqual(no(env, "polish_shoes", shoe, stage="brush")["category"], "capability")    # polish is no brush
        ok(env, "pick_up", brush)
        ok(env, "polish_shoes", shoe, stage="brush")
        self.assertLess(M.soil_level(ent(env, shoe), "dirt"), 0.1)
        ok(env, "polish_shoes", shoe, stage="apply")
        self.assertEqual(ent(env, shoe)["polish_layer"], 1.0)
        ok(env, "wait", seconds=400)
        ok(env, "polish_shoes", shoe, stage="buff")
        self.assertGreater(ent(env, shoe)["shine"], 0.8)
        self.assertFalse(ent(env, shoe).get("damage"))


if __name__ == "__main__":
    unittest.main()
