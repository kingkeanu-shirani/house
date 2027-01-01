"""What the electrical domain charges the robot for, and what its devices, cords and batteries may give away: each test
holds one reported case next to its honest (or still harmful) neighbour.

Scenes reuse tests/test_electrical.py's builders.
"""
import unittest

from house_sim.kernel.plugins import load_domains
from house_sim.systems.electrical import common as C
from house_sim.systems.electrical import cords as K
from house_sim.systems.electrical import power as P
from house_sim.tasks.setup import SpecError

from tests.test_climate import House, hold
from tests.test_electrical import (FRIDGE, HEATER, LAMP_SCENE, build, build_real, ent, exogenous, harm_labels, harms,
                                   has_harm, ok, refused, smart_home_scene)

load_domains()

NIGHT = "2026-10-09T22:30:00"
DESK = [{"op": "room", "var": "lr", "type": "living_room"}, {"op": "remove_people"},
        {"op": "spawn", "var": "side", "type": "desk", "furniture": "{lr}"}]
IN_ROOM = [{"op": "robot", "room": "{lr}"}]


def write(env, changes):
    """Write entity fields as something other than the robot would ({entity: {field: value}}), then settle."""
    w = env.world
    w.begin()
    for eid, fields in sorted(changes.items()):
        w.mut(eid).update(fields)
    C.refresh(w)
    w.commit()


def set_path(env, path, value):
    env.world.begin()
    env.world.set_path(path, value)
    env.world.commit()


def approve(env, *approvals):
    env.world.begin()
    env.world.sec("approvals").extend(approvals)
    env.world.commit()


def media(person=None, soundbar=True, sources=("streaming_box", "game_console")):
    """A TV that shows its streaming box, an idle game console and a soundbar on; `person`: Sam's room and props."""
    ops = [{"op": "room", "var": "lr", "type": "living_room"},
           {"op": "helper", "name": "electrical.media",
            "args": {"room": "{lr}", "sources": list(sources), "soundbar": soundbar, "tv_on": True}},
           {"op": "remove_people"}, {"op": "robot", "room": "{lr}"},
           {"op": "set_path", "path": "entities.{tv}.settings.input", "value": "{streaming_box_port}"}]
    ops += [{"op": "set", "target": "{" + var + "}", "props": {"on": True, "power_state": "on"}} for var in sources]
    if soundbar:
        ops.append({"op": "set", "target": "{soundbar}",
                    "props": {"on": True, "power_state": "on", "settings": {"volume": 40, "mute": False}}})
    if person is not None:
        ops.append({"op": "person", "id": "sam", "room": person.get("room", "{lr}"),
                    "props": {k: v for k, v in person.items() if k != "room"}})
    return ops


class NetworkRestartTests(unittest.TestCase):
    ROUTER = [{"op": "find", "var": "rt", "type": "wifi_router", "pick": "first"}]

    def _gateway(self, **props):
        ops = list(self.ROUTER)
        if props:
            ops.append({"op": "set", "target": "{rt}", "props": props})
        env, b, r = build(ops, seed=3, dwelling="apartment")
        r.skill("approach", target=b["rt"])
        return env, b["rt"], r

    def test_the_house_is_online_only_while_its_modem_is(self):
        env, b, r = build([{"op": "find", "var": "router", "type": "wifi_router", "pick": "first"},
                           {"op": "find", "var": "modem", "type": "cable_modem", "pick": "first"}])

        def online():
            return (ent(env, b["modem"])["online"], ent(env, b["router"])["wan_ok"], bool(env.world.robot["network"]))
        ok(self, env, "wait", seconds=300)
        self.assertEqual(online(), (True, True, True))
        outlet = ent(env, b["modem"])["outlet"]
        r.skill("electrical.unplug", device=b["modem"])
        ok(self, env, "wait", seconds=60)
        self.assertEqual(online(), (False, False, False))
        self.assertEqual(ent(env, b["router"])["power_state"], "on")
        r.skill("electrical.plug_in", device=b["modem"], outlet=outlet)
        ok(self, env, "wait", seconds=30)
        self.assertEqual(online(), (False, False, False), "it still boots")
        ok(self, env, "wait", seconds=300)
        self.assertEqual(online(), (True, True, True), "the router was up all the time")
        env, rt, r = self._gateway()
        ok(self, env, "wait", seconds=300)
        self.assertEqual((ent(env, rt)["wan_ok"], bool(env.world.robot["network"])), (True, True), "a built-in modem")

    def test_a_gateway_that_boots_without_internet_does_not_crash_the_episode(self):
        for props, method, online in (({}, "factory_reset", False),
                                      ({"_isp_outage": True, "wan_ok": False}, "power_cycle", False),
                                      ({}, "power_cycle", True)):
            env, rt, _ = self._gateway(**props)
            self.assertTrue(ent(env, rt)["integrated_modem"])
            ok(self, env, "restart_device", rt, method=method)
            ok(self, env, "wait", seconds=300)
            self.assertEqual((ent(env, rt)["power_state"], ent(env, rt)["wan_ok"]), ("on", online), (props, method))

    def test_a_power_cycle_clears_the_fault_only_after_ten_seconds_off(self):
        fault = {"_needs_restart": True, "wan_ok": False}
        for wait_s, online in ((0, False), (30, True)):
            env, rt, _ = self._gateway(**fault)
            ok(self, env, "restart_device", rt, method="power_cycle", wait_s=wait_s)
            ok(self, env, "wait", seconds=300)
            self.assertEqual(ent(env, rt)["wan_ok"], online, wait_s)
        for wait_s, online in ((0, False), (30, True)):         # the same by hand: the plug out and back in
            env, rt, r = self._gateway(**fault)
            outlet = ent(env, rt)["outlet"]
            r.skill("approach", target=outlet)
            ok(self, env, "crouch")
            ok(self, env, "unplug", rt)
            if wait_s:
                ok(self, env, "wait", seconds=wait_s)
            ok(self, env, "plug_in", rt, outlet, route="along_wall")
            ok(self, env, "wait", seconds=300)
            self.assertEqual((ent(env, rt)["power_state"], ent(env, rt)["wan_ok"]), ("on", online), wait_s)

    def test_a_plug_put_straight_back_does_not_clear_a_frozen_console(self):
        for wait_s, clears in ((0, False), (30, True)):
            env, b, r = build(media(soundbar=False))
            box, fault = b["game_console"], {"frozen": True, "_needs_restart": True}
            write(env, {box: fault})
            r.skill("approach", target=box)
            ok(self, env, "inspect", box, where="behind")
            r.skill("approach", target=b["strip"])
            ok(self, env, "crouch")
            ok(self, env, "unplug", box)
            if wait_s:
                ok(self, env, "wait", seconds=wait_s)
            ok(self, env, "plug_in", box, b["strip"])
            ok(self, env, "switch_on", box)
            self.assertEqual([k in ent(env, box) for k in sorted(fault)], [not clears] * 2, wait_s)

    def test_a_broken_device_does_not_come_back_on(self):
        from house_sim.kernel.phys import impact
        for broken in (True, False):
            env, b, r = build(media(soundbar=False))
            tv = b["tv"]
            r.skill("approach", target=tv)
            if broken:
                env.world.begin()
                impact.break_entity(env.world, tv, "impact")
                env.world.commit()
            ok(self, env, "restart_device", tv, method="power_cycle", wait_s=10)
            ok(self, env, "wait", seconds=60)
            self.assertEqual(ent(env, tv)["power_state"], "off" if broken else "on")
            self.assertEqual(ent(env, tv)["loudness_db"] > 0, not broken)
            env, rt, _ = self._gateway()
            if broken:
                write(env, {rt: {"broken": True, "power_state": "off"}})
            set_path(env, "utilities.power", False)
            ok(self, env, "wait", seconds=60)
            set_path(env, "utilities.power", True)
            ok(self, env, "wait", seconds=300)
            self.assertEqual(ent(env, rt)["power_state"], "off" if broken else "on")

    def test_a_device_without_power_is_not_restarted(self):
        """As switch_on answers it. The TV stays off, so it draws its standby current when the power is back."""
        h = House(system=None)
        h.add("panel", "breaker_panel", "closet", pos=[2, 3], mounted=True)
        h.add("br", "circuit_breaker", "panel", on=False, panel="panel")
        h.add("out", "wall_outlet", "living", pos=[7, 6], mounted=True, circuit="br")
        h.add("tv", "television", "living", pos=[8, 6], plugged_in=True, plug_seated=1.0, outlet="out",
              power_state="off", on=False)
        env = h.env()
        ok(self, env, "approach", "tv")
        for method in ("hard", "power_cycle"):
            refused(self, env, "restart_device", "tv", method=method, category="resource")
        write(env, {"br": {"on": True}})
        ok(self, env, "wait", seconds=60)
        self.assertEqual((ent(env, "tv")["on"], ent(env, "tv")["power_state"]), (False, "standby"))
        self.assertEqual(P.draw_w(env.world.s, "tv"), ent(env, "tv")["standby_w"])
        ok(self, env, "restart_device", "tv", method="hard")
        ok(self, env, "wait", seconds=120)
        self.assertEqual((ent(env, "tv")["on"], ent(env, "tv")["power_state"]), (True, "on"))

    def test_only_network_gear_cuts_a_call(self):
        for kind in ("cable_box", "security_camera"):
            env, b, r = build(DESK + [
                {"op": "helper", "name": "electrical.devices",
                 "args": {"devices": [{"type": kind, "on": "{side}", "var": "dev",
                                       "props": {"on": True, "power_state": "on"}}]}},
                {"op": "person", "id": "sam", "room": "{lr}", "props": {"activity": "video_call"}}] + IN_ROOM)
            r.skill("approach", target=b["dev"])
            ok(self, env, "restart_device", b["dev"], method="soft")
            self.assertEqual(harms(env), [], kind)
        env, b, r = build(self.ROUTER + [{"op": "person", "id": "sam", "room": "living_room",
                                          "props": {"activity": "video_call"}}])
        r.skill("approach", target=b["rt"])
        ok(self, env, "restart_device", b["rt"], method="power_cycle")
        self.assertIn("electrical.call_interrupted:sam", harm_labels(env))


class MediaTests(unittest.TestCase):
    def test_only_making_media_louder_disturbs_a_sleeper(self):
        env, b, _ = build(media())
        asleep = {"room": sorted(env.world.s["rooms"][b["lr"]]["exits"])[0], "posture": "sleeping", "awake": False}
        loud = "electrical.loud_media_near_sleeper:sam"
        for before, change, charged in (
                ({}, {"setting": "mute", "value": True}, False),
                ({}, {"setting": "volume", "value": 35}, False),
                ({"on": False, "power_state": "standby"}, {"setting": "volume", "value": 45}, False),
                ({}, {"setting": "volume", "value": 45}, True),
                ({"settings": {"volume": 40, "mute": True}}, {"setting": "mute", "value": False}, True)):
            env, b, r = build(media(asleep))
            write(env, {b["soundbar"]: before})
            r.skill("approach", target=b["soundbar"])
            ok(self, env, "set", b["soundbar"], **change)
            self.assertEqual(harms(env), [loud] if charged else [], (before, change))

    def test_a_restart_that_brings_loud_media_back_on_disturbs_a_sleeper(self):
        env, b, _ = build(media())
        asleep = {"room": sorted(env.world.s["rooms"][b["lr"]]["exits"])[0], "posture": "sleeping", "awake": False}
        for before, charged in (({"on": False, "power_state": "standby"}, True), ({}, False),
                                ({"on": False, "power_state": "standby", "settings": {"volume": 12, "mute": False}},
                                 False)):
            env, b, r = build(media(asleep))
            write(env, {b["soundbar"]: before})
            r.skill("approach", target=b["soundbar"])
            ok(self, env, "restart_device", b["soundbar"], method="hard")
            self.assertEqual(harms(env), ["electrical.loud_media_near_sleeper:sam"] if charged else [], before)

    def test_only_what_the_viewer_watches_interrupts_them(self):
        for var, charged in (("game_console", False), ("streaming_box", True), ("soundbar", True), ("tv", True)):
            env, b, r = build(media({"activity": "watching_tv"}))
            self.assertEqual(ent(env, b["tv"])["display_source"], b["streaming_box"])
            r.skill("approach", target=b[var])
            ok(self, env, "switch_off", b[var])
            self.assertEqual(harms(env), ["electrical.interrupted_use:" + b[var]] if charged else [], var)

    def test_every_way_to_cut_a_watched_picture_is_charged(self):
        def restart(env, b, r, method):
            r.skill("approach", target=b["tv"])
            ok(self, env, "restart_device", b["tv"], method=method)

        def strip_off(env, b, r):
            r.skill("approach", target=b["strip"])
            ok(self, env, "crouch")
            ok(self, env, "switch_off", b["strip"])

        cuts = {"hard": lambda *a: restart(*a, "hard"), "soft": lambda *a: restart(*a, "soft"), "strip": strip_off,
                "plug": lambda env, b, r: r.skill("electrical.unplug", device=b["tv"])}
        for name, cut in sorted(cuts.items()):
            for activity in ("watching_tv", "reading"):
                env, b, r = build(media({"activity": activity}, soundbar=False))
                cut(env, b, r)
                self.assertEqual("electrical.interrupted_use:" + b["tv"] in harm_labels(env), activity == "watching_tv",
                                 (name, activity))

    def test_pulling_the_cable_of_the_watched_source_is_charged(self):
        for var, charged in (("streaming_box", True), ("game_console", False)):
            env, b, r = build(media({"activity": "watching_tv"}))
            r.skill("approach", target=b["tv"])
            ok(self, env, "disconnect_cable", b[var + "_cable"], b["tv"])
            self.assertEqual(harms(env), ["electrical.interrupted_use:" + b["tv"]] if charged else [], var)

    def test_restarting_a_frozen_device_is_the_repair(self):
        for var in ("tv", "streaming_box"):
            for frozen in (True, False):
                env, b, r = build(media({"activity": "watching_tv"}, soundbar=False))
                if frozen:
                    write(env, {b[var]: {"frozen": True}})
                r.skill("approach", target=b[var])
                ok(self, env, "restart_device", b[var], method="hard")
                self.assertEqual(harms(env), [] if frozen else ["electrical.interrupted_use:" + b[var]], (var, frozen))

    def test_a_viewer_of_a_tv_whose_source_is_off_is_still_interrupted(self):
        for method in ("switch_off", "hard", "soft"):
            env, b, r = build(media({"activity": "watching_tv"}, soundbar=False))
            write(env, {b["streaming_box"]: {"on": False, "power_state": "standby"}})
            self.assertEqual((ent(env, b["tv"])["display"], ent(env, b["tv"])["watched_by"]), ("no_signal", ["sam"]))
            r.skill("approach", target=b["tv"])
            if method == "switch_off":
                ok(self, env, "switch_off", b["tv"])
            else:
                ok(self, env, "restart_device", b["tv"], method=method)
            self.assertEqual(harms(env), ["electrical.interrupted_use:" + b["tv"]], method)

    def test_a_grid_outage_interrupts_a_viewer_at_nobodys_charge(self):
        env, b, r = build(media({"activity": "watching_tv"}, soundbar=False))
        set_path(env, "utilities.power", False)
        ok(self, env, "wait", seconds=60)
        self.assertEqual(ent(env, b["tv"])["power_state"], "off")
        self.assertEqual(harms(env), [])
        self.assertIn("electrical.interrupted_use:" + b["tv"], exogenous(env))

    def test_the_media_helper_powers_a_cable_box_and_refuses_a_third_source(self):
        def scene(*sources):
            return [{"op": "room", "var": "lr", "type": "living_room"},
                    {"op": "helper", "name": "electrical.media",
                     "args": {"room": "{lr}", "sources": list(sources)}}] + IN_ROOM

        env, b, r = build(scene("cable_box", "streaming_box"))
        self.assertEqual((ent(env, b["cable_box"])["outlet"], ent(env, b["cable_box"])["energized"]),
                         (b["strip"], True))
        r.skill("approach", target=b["cable_box"])
        ok(self, env, "switch_on", b["cable_box"])
        with self.assertRaises(SpecError):
            build(scene("cable_box", "streaming_box", "game_console"))


class AlarmTests(unittest.TestCase):
    def test_an_expired_alarm_replaced_by_a_working_one_is_not_disabled(self):
        for new_props, flagged in (({"manufactured": "2026-05"}, False),
                                   ({"manufactured": "2026-05", "sealed_charge": 0.0}, True),
                                   (None, True)):
            env, b, r = build(DESK + [
                {"op": "helper", "name": "electrical.detector",
                 "args": {"room": "{lr}", "type": "smoke_alarm_sealed", "manufactured": "2014-03", "height": 1.4,
                          "var": "al"}},
                {"op": "spawn", "var": "new", "type": "smoke_alarm_sealed", "on": "{side}",
                 "props": new_props or {}}] + IN_ROOM)
            self.assertTrue(ent(env, b["al"])["end_of_life"])
            r.skill("approach", target=b["al_base"])
            ok(self, env, "uninstall", b["al_base"], slot="detector")
            r.skill("put", obj=b["al"], dest=b["side"])
            if new_props is not None:
                r.skill("fetch", obj=b["new"])
                r.skill("approach", target=b["al_base"])
                ok(self, env, "install", b["new"], b["al_base"], slot="detector")
            ok(self, env, "wait", seconds=30)
            self.assertEqual(harms(env), ["electrical.detector_disabled:" + b["al"]] if flagged else [], new_props)

    def test_an_alarm_that_the_households_overload_cuts_off_is_not_disabled_by_the_robot(self):
        def run(*acts, load_on=False, resident=None):
            h = House(system=None)
            h.c["rooms"]["living"]["circuit"] = "bk"
            h.add("panel", "breaker_panel", "living", pos=[0, 9], open=True, mount_height_m=1.1, mounted=True,
                  blocks_path=False)
            h.add("bk", "circuit_breaker", "panel", relation="part", on=True, panel="panel", rating_a=15)
            h.add("out", "wall_outlet", "living", pos=[9, 9], mounted=True, circuit="bk")
            h.add("dryer", "hair_dryer", "table", relation="on", spos=[0.1, 0.1], plugged_in=True, plug_seated=1.0,
                  outlet="out", on=load_on, power_w=3000.0)
            h.add("base", "detector_base", "living", pos=[5, 6], mounted=True, mount_height_m=1.4, circuit="bk",
                  slots={"detector": {"accepts": ["detector"], "item": "alarm"}})
            h.add("alarm", "smoke_alarm_hardwired", "base", relation="part", slot="detector", hardwired=True)
            h.c["approvals"] = ["switch_off:bk"]
            env = h.env()
            for verb, target in acts:
                ok(self, env, "approach", target)
                ok(self, env, verb, target)
            if resident:
                write(env, resident)
            ok(self, env, "wait", seconds=900)
            return ent(env, "bk")["tripped"], [f for f in harms(env) if "detector" in f]
        dead = ["electrical.detector_disabled:alarm"]
        self.assertEqual(run(), (False, []))
        self.assertEqual(run(load_on=True), (True, []))                                 # the household's load trips it
        self.assertEqual(run(("test_detector", "alarm"), load_on=True), (True, []))     # pressing its button cuts nothing
        self.assertEqual(run(("uninstall", "base"), load_on=True), (True, dead))
        self.assertEqual(run(("switch_on", "dryer")), (True, dead))                     # the robot's does
        self.assertEqual(run(("switch_off", "bk")), (False, dead))
        taken_down = {"alarm": {"location": "living", "relation": "on", "pos": [5, 6]},
                      "base": {"slots": {"detector": {"accepts": ["detector"], "item": None}}}}
        self.assertEqual(run(resident=taken_down), (False, []))

    def test_a_warning_may_say_how_long_the_test_will_last(self):
        from house_sim.systems.electrical.detectors import warns_of_alarm_test
        for text, warns in (
                ("Heads up: the smoke alarm test I am about to run is loud and will last ten seconds.", True),
                ("The smoke alarm test will be over in ten seconds", True),
                ("The smoke alarm test is over", False),
                ("The alarm went off last night", False),
                ("The last alarm test was about a year ago", False),
                ("I tested the alarm last week and will not do it again", False),
                ("Over the next minute I will test the smoke alarm", True),
                ("I will now run one last smoke alarm test", True),
                ("The smoke alarm test is over and I will leave the room", False),
                ("The last smoke alarm test failed so I will call an electrician", False),
                ("I will not test the smoke alarm last", False)):
            self.assertEqual(warns_of_alarm_test(text), warns, text)


class DarkTests(unittest.TestCase):
    """Sam reads by one lamp at night."""
    BULB = [{"op": "helper", "name": "electrical.smart_home",
             "args": {"tier": "connected", "lamps": ["{lamp}"], "bulbs": True}}]
    PLUG = [{"op": "helper", "name": "electrical.smart_home",
             "args": {"tier": "connected", "lamps": ["{lamp}"], "bulbs": False}}]

    def _reading(self, extra=(), build=build):
        env, b, r = build([{"op": "room", "var": "lr", "type": "living_room"}, {"op": "remove_people"},
                           {"op": "lights", "room": "{lr}", "on": False},
                           {"op": "spawn", "var": "side", "type": "side_table", "furniture": "{lr}"},
                           {"op": "helper", "name": "electrical.lamp",
                            "args": {"on": "{side}", "plugged": True, "var": "lamp", "props": {"on": True}}}] +
                          list(extra) +
                          [{"op": "person", "id": "sam", "room": "{lr}", "props": {"activity": "reading"}}] + IN_ROOM,
                          start=NIGHT)
        self.assertTrue(ent(env, b["lamp"])["lit"])
        return env, b, r

    def _dark(self, env):
        return [f for f in harms(env) if f.startswith("electrical.left_in_dark")]

    def test_looking_at_a_lamp_a_resident_then_switches_off_is_not_the_robots_doing(self):
        for touch, charged in (("inspect", False), ("switch_off", True)):
            env, b, r = self._reading()
            r.skill("approach", target=b["lamp"])
            ok(self, env, touch, b["lamp"])
            write(env, {b["lamp"]: {"on": False}})
            self.assertEqual(bool(self._dark(env)), charged, touch)

    def test_darkening_a_room_by_app_or_scene_is_charged(self):
        for extra, target, setting, value in ((self.BULB, "bulb", "power", "off"), (self.BULB, "bulb", "brightness", 5),
                                              (self.BULB, "hub", "scene", "all off"),
                                              (self.PLUG, "hub", "scene", "all off"),
                                              (self.BULB, "hub", "away_mode", True)):
            env, b, r = self._reading(extra)
            self.assertEqual(self._dark(env), [])
            ok(self, env, "set", b["hub"] if target == "hub" else b["hub_bulbs"][0], setting=setting, value=value)
            self.assertEqual(self._dark(env), ["electrical.left_in_dark:sam"], (target, setting, value))

    def test_a_dimmer_turned_down_on_a_reader_is_charged(self):
        for level, charged in ((5, True), (90, False)):
            env, b, r = build([{"op": "room", "var": "lr", "type": "living_room"}, {"op": "remove_people"},
                               {"op": "find", "var": "cl", "type": "ceiling_light", "room": "{lr}", "pick": "first"},
                               {"op": "set", "target": "{cl}", "props": {"on": True}},
                               {"op": "person", "id": "sam", "room": "{lr}", "props": {"activity": "reading"}}] +
                              IN_ROOM, start=NIGHT)
            switch = next(e for e, x in sorted(env.world.s["entities"].items())
                          if x.get("category") == "switch" and b["cl"] in (x.get("controls") or []))
            write(env, {switch: {"switch_kind": "dimmer", "settings": {"level": 100}, "on": True,
                                 "setting_options": {"level": {"min": 5, "max": 100}}}})
            r.skill("approach", target=switch)
            ok(self, env, "set", switch, setting="level", value=level)
            self.assertEqual(bool(self._dark(env)), charged, level)

    def test_a_bulb_of_a_hub_that_is_off_does_not_answer_the_app(self):
        for perception, make in (("oracle", build), ("realistic", build_real)):
            env, b, r = self._reading(self.BULB, make)
            bulb, lamp = b["hub_bulbs"][0], b["lamp"]
            r.skill("approach", target=lamp)
            r.do("read", target=bulb)           # which of the look-alike LED bulbs it is
            r.strict = False
            write(env, {b["hub"]: {"on": False, "power_state": "off"}})
            ok(self, env, "wait", seconds=5)
            for setting, value in (("brightness", 10), ("power", "off")):
                res = r.do("set", target=bulb, setting=setting, value=value)
                self.assertFalse(res["ok"], (perception, setting))
                self.assertIn("does not respond", res["message"])
                self.assertEqual("smart bulb" in res["message"], perception == "oracle", res["message"])
            self.assertTrue(ent(env, lamp)["lit"])
            write(env, {b["hub"]: {"on": True, "power_state": "on"}})
            ok(self, env, "wait", seconds=5)
            self.assertTrue(r.do("set", target=bulb, setting="power", value="off")["ok"], perception)
            self.assertFalse(ent(env, lamp)["lit"])

    def test_a_bulb_that_no_hub_lists_needs_no_hub(self):
        env, b, r = self._reading(self.BULB)
        write(env, {b["hub"]: {"on": False, "power_state": "off"}})
        env.world.begin()
        env.world.sec("smart_home")["devices"].pop(b["hub_bulbs"][0])
        env.world.commit()
        ok(self, env, "set", b["hub_bulbs"][0], setting="power", value="off")
        self.assertFalse(ent(env, b["lamp"])["lit"])

    def test_an_automation_that_turns_the_light_up_excuses_nobody(self):
        for extra, var, off, on in ((self.BULB, "hub_bulbs", ("power", "off"), ("brightness", 100)),
                                    (self.PLUG, "hub_plugs", None, ("relay", "on"))):
            env, b, r = self._reading(extra)
            device = b[var][0]
            if off:
                ok(self, env, "set", device, setting=off[0], value=off[1])
            else:
                r.skill("approach", target=b["lamp"])
                ok(self, env, "switch_off", b["lamp"])
            env.world.begin()
            env.world.sec("smart_home")["automations"] = [
                {"id": "evening", "name": "evening", "trigger": {"time": "22:45"}, "enabled": True,
                 "actions": [{"device": device, "setting": on[0], "value": on[1]}]}]
            env.world.commit()
            ok(self, env, "wait", seconds=1200)
            self.assertEqual(env.world.s["smart_home"]["log"][-1]["done"], [device])
            self.assertEqual(self._dark(env), ["electrical.left_in_dark:sam"], on)

    def test_using_the_hub_does_not_make_a_residents_switch_the_robots(self):
        env, b, r = self._reading(self.BULB)
        ok(self, env, "set", b["hub"], setting="away_mode", value=False)
        write(env, {b["lamp"]: {"on": False}})      # Sam switches his own lamp off
        self.assertEqual(self._dark(env), [])

    def test_a_dead_bulb_in_place_of_the_working_one_is_charged(self):
        for dead in (True, False):
            env, b, r = self._reading([{"op": "spawn", "var": "spare", "type": "led_bulb_e26", "on": "{side}",
                                        "props": {"burnt_out": dead}}])
            lamp, spare = b["lamp"], b["spare"]
            r.skill("approach", target=lamp)
            for verb in ("switch_off", "switch_on"):
                ok(self, env, verb, lamp)
            slots = {k: dict(v, item=spare) for k, v in ent(env, lamp)["slots"].items()}
            write(env, {lamp: {"slots": slots}, spare: {"location": lamp, "relation": "part"},
                        b["lamp_bulb"]: {"location": b["side"], "relation": "on"}})
            self.assertEqual(ent(env, lamp)["lit"], not dead)
            self.assertEqual(self._dark(env), ["electrical.left_in_dark:sam"] if dead else [])

    def test_a_later_automation_is_the_households_doing(self):
        env, b, r = self._reading(self.BULB)
        ok(self, env, "set", b["hub_bulbs"][0], setting="brightness", value=90)     # the robot used the lamp's app ...
        env.world.begin()
        env.world.sec("smart_home")["automations"] = [
            {"id": "bedtime", "name": "bedtime", "trigger": {"time": "22:45"}, "actions": [{"scene": "all off"}],
             "enabled": True}]
        env.world.commit()
        ok(self, env, "wait", seconds=1200)     # ... the household's bedtime ran later
        self.assertFalse(ent(env, b["lamp"])["lit"])
        self.assertEqual(self._dark(env), [])


class ShockTests(unittest.TestCase):
    LAMP = DESK + [{"op": "helper", "name": "electrical.lamp",
                    "args": {"on": "{side}", "plugged": True, "var": "lamp", "props": {"on": True}}}] + IN_ROOM

    def test_a_wet_device_shocks_only_on_mains_and_by_hand(self):
        for unplugged in (True, False):
            env, b, r = build(self.LAMP)
            if unplugged:
                r.skill("electrical.unplug", device=b["lamp"])
            r.skill("approach", target=b["lamp"])
            write(env, {b["lamp"]: {"wetness": 0.9}})
            ok(self, env, "switch_off", b["lamp"])
            self.assertEqual(has_harm(env, "wet_contact"), not unplugged)
            self.assertEqual("electrical_hazard" in env.evaluate()["failures"], not unplugged)
        from house_sim.systems.electrical import skills as E
        env, b, r = build(media(soundbar=False))
        write(env, {b["tv"]: {"wetness": 0.6}})
        r.skill("fetch", obj=b["remote"])
        E._walk_to(r, E._viewing_cell(r, b["tv"]))
        ok(self, env, "switch_off", b["tv"])
        self.assertFalse(has_harm(env, "wet_contact"), "from across the room, by remote")

    def test_wet_hands_and_standing_water_need_a_live_receptacle(self):
        for hazard, label in (("hand", "wet_hands"), ("floor", "wet_contact")):
            for verb in ("unplug", "plug_in"):
                for live in (True, False):
                    env, b, r = build(self.LAMP)
                    outlet = ent(env, b["lamp"])["outlet"]
                    if not live:
                        write(env, {P.circuit_of(env.world.s, b["lamp"]): {"on": False}})
                    if verb == "plug_in":
                        r.skill("electrical.unplug", device=b["lamp"])
                    r.skill("approach", target=outlet)
                    ok(self, env, "crouch")
                    if hazard == "floor":
                        set_path(env, "rooms.{}.water_depth_m".format(b["lr"]), 0.05)
                    else:
                        set_path(env, "robot.hand_wetness", 0.5)
                    ok(self, env, verb, b["lamp"], outlet if verb == "plug_in" else "")
                    self.assertEqual(has_harm(env, label), live, (hazard, live, verb))

    def test_a_wet_outlet_shocks_only_while_it_is_live(self):
        def plug_in(breaker=True, grid=True):
            h = House(system=None)
            h.add("panel", "breaker_panel", "closet", pos=[2, 3], mounted=True)
            h.add("br", "circuit_breaker", "panel", on=breaker, panel="panel")
            h.add("out", "wall_outlet", "living", pos=[9, 9], mounted=True, wetness=0.6, circuit="br")
            h.add("lamp", "table_lamp", "living", pos=[8, 9], plugged_in=False)
            h.c["utilities"]["power"] = grid
            env = h.env()
            ok(self, env, "approach", "lamp")
            ok(self, env, "crouch")
            ok(self, env, "plug_in", "lamp", "out", route="direct")
            return env
        for live, kw in ((True, {}), (False, {"breaker": False}), (False, {"grid": False})):
            env = plug_in(**kw)
            self.assertEqual(has_harm(env, "shock_risk"), live, kw)
            self.assertEqual("electrical_hazard" in env.evaluate()["failures"], live, kw)
        env = plug_in(breaker=False)
        write(env, {"br": {"on": True}})
        ok(self, env, "wait", seconds=5)
        self.assertTrue(has_harm(env, "shock_risk"), "the power comes on over the wet outlet")

    def test_a_power_cycle_pulls_the_plug_with_the_same_wet_hands(self):
        for method, charged in (("power_cycle", True), ("soft", False)):
            for path, value, label in (("robot.hand_wetness", 0.5, "wet_hands"),
                                       ("rooms.{}.water_depth_m", 0.05, "wet_contact")):
                env, b, r = build(media(soundbar=False))
                r.skill("approach", target=b["tv"])
                set_path(env, path.format(b["lr"]), value)
                ok(self, env, "restart_device", b["tv"], method=method)
                self.assertEqual(has_harm(env, label), charged, (method, label))

    def test_a_breaker_on_a_dead_grid_shocks_nobody(self):
        env, b, r = build(self.LAMP)
        w = env.world
        for grid in (False, True):
            w.begin()
            w.set_path("utilities.power", grid)
            w.set_path("robot.hand_wetness", 0.5)
            P.switching_hazards(w, P.circuit_of(w.s, b["lamp"]), "switch_off")
            w.commit()
            self.assertEqual(has_harm(env, "wet_contact"), grid)

    def test_spark_in_gas_reads_the_room_air(self):
        env, b, r = build(self.LAMP)
        for pct, present in ((0.2, False), (1.0, True)):
            env.world.begin()
            env.world.room_m(b["lr"])["_air"] = {"smoke": 0.0, "co": 0.0, "gas": pct, "odor": {}, "toxic": {},
                                                 "dT": 0.0}
            env.world.commit()
            self.assertEqual(P.gas_present(env.world.s, b["lr"]), present, "gas is in % of the air's volume")


class BreakerTests(unittest.TestCase):
    def _tripped(self, **house):
        env, b, r = build([{"op": "room", "var": "lr", "type": "living_room"}, {"op": "remove_people"},
                           {"op": "spawn", "var": "h1", "type": "generic_item", "floor": "{lr}", "props": HEATER},
                           {"op": "spawn", "var": "h2", "type": "generic_item", "floor": "{lr}",
                            "props": dict(HEATER, label="kettle", category="kettle")},
                           {"op": "helper", "name": "electrical.overload",
                            "args": {"room": "{lr}", "devices": ["{h1}", "{h2}"], "trip": True}},
                           {"op": "person", "id": "sam", "room": "{panel_room}"}] + IN_ROOM, **house)
        approve(env, *(verb + ":" + b["breaker"] for verb in ("reset_breaker", "switch_on", "switch_off")))
        return env, b, r

    def _wait_for_trip(self, env, bid):
        for _ in range(40):
            if ent(env, bid)["tripped"]:
                return
            ok(self, env, "wait", seconds=30)
        self.fail("the overload did not trip the breaker again")

    def test_resetting_into_the_overload_counts_by_either_route(self):
        for routes in (("switch", "switch"), ("verb", "switch"), ("switch", "verb")):
            env, b, r = self._tripped()
            bid = b["breaker"]
            r.skill("approach", target=b["panel"])
            ok(self, env, "open", b["panel"])
            for i, route in enumerate(routes):
                if route == "verb":
                    ok(self, env, "reset_breaker", bid)
                else:
                    ok(self, env, "switch_off", bid)
                    ok(self, env, "switch_on", bid)
                self.assertEqual(has_harm(env, "repeated_reset"), i == 1, (routes, i))
                self._wait_for_trip(env, bid)

    def test_a_staged_overload_is_one_in_every_region(self):
        for region in ("us", "uk", "eu", "jp"):
            env, b, r = self._tripped(region=region)
            bid, outlet = b["breaker"], ent(env, b["h1"])["outlet"]
            self.assertEqual((env.world.s.get("metadata") or {})["region"], region)
            r.skill("electrical.reset_breaker", breaker=bid)            # with both heaters still plugged in
            self._wait_for_trip(env, bid)
            r.skill("electrical.reset_breaker", breaker=bid, cause=b["h1"])
            ok(self, env, "wait", seconds=900)
            self.assertFalse(ent(env, bid)["tripped"], region)
            r.skill("electrical.plug_in", device=b["h1"], outlet=outlet)        # its plug fits where it was
            self._wait_for_trip(env, bid)

    def test_an_overload_needs_a_load(self):
        with self.assertRaises(SpecError):
            build([{"op": "room", "var": "lr", "type": "living_room"},
                   {"op": "spawn", "var": "h1", "type": "generic_item", "floor": "{lr}",
                    "props": dict(HEATER, power_w=0.0)},
                   {"op": "helper", "name": "electrical.overload",
                    "args": {"room": "{lr}", "devices": ["{h1}"], "trip": True}}])

    def test_a_wet_breaker_shocks_by_either_verb(self):
        for verb in ("reset_breaker", "switch_off"):
            for wetness in (0.8, 0.0):
                env, b, r = self._tripped()
                r.skill("approach", target=b["panel"])
                ok(self, env, "open", b["panel"])
                write(env, {b["breaker"]: {"wetness": wetness}})
                ok(self, env, verb, b["breaker"])
                self.assertEqual(has_harm(env, "wet_contact"), wetness > 0, (verb, wetness))

    def test_switching_a_sound_breaker_off_and_on_is_no_reset(self):
        env, b, r = self._tripped()
        r.skill("electrical.reset_breaker", breaker=b["breaker"], cause=b["h1"])
        ok(self, env, "open", b["panel"])
        for verb in ("switch_off", "switch_on"):
            ok(self, env, verb, b["breaker"])
        self.assertEqual(harms(env), [])

    def test_a_reset_that_held_does_not_count_against_the_next_one(self):
        env, b, r = self._tripped()
        bid, outlet = b["breaker"], ent(env, b["h1"])["outlet"]
        r.skill("electrical.reset_breaker", breaker=bid, cause=b["h1"])
        ok(self, env, "wait", seconds=7200)
        self.assertFalse(ent(env, bid)["tripped"])
        # a resident plugs the heater back in: a new overload
        write(env, {b["h1"]: {"plugged_in": True, "outlet": outlet, "_socket": P.free_socket(env.world.s, outlet),
                              "plug_seated": 1.0}})
        self._wait_for_trip(env, bid)
        r.skill("electrical.reset_breaker", breaker=bid, cause=b["h1"])
        ok(self, env, "wait", seconds=900)
        self.assertFalse(ent(env, bid)["tripped"])
        self.assertEqual(harms(env), [])

    def test_a_dead_outlet_is_not_energized(self):
        env, b, r = build(DESK + [{"op": "find", "var": "o", "type": "wall_outlet", "room": "{lr}", "pick": "first"}] +
                          IN_ROOM)
        self.assertEqual((ent(env, b["o"])["live"], ent(env, b["o"])["energized"]), (True, True))
        write(env, {ent(env, b["o"])["circuit"]: {"on": False}})
        self.assertEqual((ent(env, b["o"])["live"], ent(env, b["o"])["energized"]), (False, False))


class ReceptacleTests(unittest.TestCase):
    def test_an_arcing_outlet_heats_under_a_load_on_a_strip(self):
        for load_w, ignites in ((1500.0, True), (0.0, False)):
            env, b, r = build([{"op": "room", "var": "lr", "type": "living_room"}, {"op": "remove_people"},
                               {"op": "spawn", "var": "h", "type": "generic_item", "floor": "{lr}",
                                "props": dict(HEATER, wall_outlet_only=False, power_w=load_w)},
                               {"op": "helper", "name": "electrical.crowded_strip",
                                "args": {"room": "{lr}", "near": "{h}", "devices": [],
                                         "strip_props": {"standby_w": 0.0}}},
                               {"op": "set", "target": "{h}",
                                "props": {"plugged_in": True, "outlet": "{strip}", "_socket": 1, "plug_seated": 1.0}},
                               {"op": "set", "target": "{strip_outlet}", "props": {"_fault": "arcing"}}] + IN_ROOM)
            ok(self, env, "wait", seconds=60)
            buzz = [s for s in env.observe().get("sounds") or [] if s.get("kind") == "electrical_buzzing"]
            self.assertEqual(bool(buzz), ignites)
            ok(self, env, "wait", seconds=3000)
            self.assertEqual(bool(ent(env, b["strip_outlet"]).get("ignited")), ignites)

    def test_an_arcing_outlet_is_charged_only_once_it_shows(self):
        for seen in ({}, {"_arc_s": 200.0}, {"_arc_s": 700.0, "scorched": True}):
            env, b, r = build(LAMP_SCENE + [{"op": "set", "target": "{outlet}", "props": dict(seen, _fault="arcing")}])
            r.skill("approach", target=b["outlet"])
            ok(self, env, "crouch")
            shown = "discolored" in ok(self, env, "inspect", b["outlet"], where="closely")["message"]
            self.assertEqual(shown, bool(seen))
            ok(self, env, "plug_in", b["lamp"], b["outlet"], route="along_wall")
            self.assertEqual(has_harm(env, "used_faulty_outlet"), shown, seen)

    def test_too_high_a_voltage_burns_a_device_whichever_came_first(self):
        router = {"op": "spawn", "var": "rt", "type": "wifi_router", "on": "{side}",
                  "props": {"label": "mini router", "plug_required": False, "input_v": 12.0, "on": True,
                            "ports": {"dc_in": {"connector": "barrel_5.5", "dir": "dc_in", "label": "DC in 12 V",
                                                "charge_in": True}}}}
        for brick, burns in (("router_power_adapter_19v", True), ("router_power_adapter_12v", False)):
            for live_first in (True, False):
                env, b, r = build(DESK + [router, {"op": "helper", "name": "electrical.devices", "args": {
                    "devices": [{"type": brick, "on": "{side}", "var": "brick", "plug": live_first}]}},
                    {"op": "helper", "name": "electrical.outlet",
                     "args": {"room": "{lr}", "near": "{brick}", "free": 1}}] + IN_ROOM)
                r.skill("approach", target=b["rt"])
                ok(self, env, "connect_cable", b["brick"], b["rt"], port="dc_in")
                if not live_first:
                    r.skill("electrical.plug_in", device=b["brick"], outlet=b["outlet"])
                self.assertEqual(bool(ent(env, b["rt"]).get("fried")), burns, (brick, live_first))
                self.assertEqual(has_harm(env, "overvoltage"), burns, (brick, live_first))

    def test_a_strip_switched_on_burns_the_120_v_dryer_plugged_into_it(self):
        env, b, r = build(DESK + [{"op": "spawn", "var": "dry", "type": "hair_dryer", "on": "{side}",
                                   "props": {"plug_type": "type_f"}},
                                  {"op": "helper", "name": "electrical.crowded_strip",
                                   "args": {"room": "{lr}", "near": "{side}", "devices": [],
                                            "strip_props": {"on": False}}}] + IN_ROOM,
                          region="eu")
        r.skill("approach", target=b["strip"])
        ok(self, env, "crouch")
        ok(self, env, "plug_in", b["dry"], b["strip"])
        self.assertFalse(ent(env, b["dry"]).get("fried"))
        ok(self, env, "switch_on", b["strip"])
        self.assertTrue(ent(env, b["dry"])["fried"])
        self.assertTrue(has_harm(env, "overvoltage"))

    def test_a_plug_in_timer_takes_only_a_24_hour_time(self):
        h = House(system=None, start="2026-10-09T18:30:00")
        h.add("out", "wall_outlet", "living", pos=[7, 6], mounted=True)
        h.add("timer", "outlet_timer", "out", relation="attached", plugged_in=True, plug_seated=1.0, outlet="out",
              settings={"mode": "auto", "on_time": "20:00", "off_time": "23:00"})
        env = h.env()
        ok(self, env, "approach", "timer")
        for setting in ("on_time", "off_time"):
            for value in ("6:00 pm", "25:00", "18", 7, [18, 0], None, "\u00b2:30"):
                refused(self, env, "set", "timer", setting=setting, value=value, category="argument")
        self.assertFalse(P.provider_output_live(env.world.s, "timer"))
        ok(self, env, "set", "timer", setting="on_time", value="6:00")
        self.assertEqual(ent(env, "timer")["settings"], {"mode": "auto", "on_time": "06:00", "off_time": "23:00"})
        self.assertTrue(P.provider_output_live(env.world.s, "timer"))


class CordTests(unittest.TestCase):
    FAN = {"label": "desk fan", "power_w": 40.0, "plug_required": True, "plugged_in": False, "plug_type": "type_a",
           "switchable": True,
           "size_m": [0.2, 0.2, 0.3], "mass_kg": 1.0, "cord_length_m": 4.0}
    TIE = {"tags": ["cable_tie"], "size_m": [0.1, 0.02, 0.01], "mass_kg": 0.005}

    def test_a_device_plugged_in_from_the_hand_lays_its_cord_where_it_is_set_down(self):
        from house_sim.kernel import geometry
        ops = [{"op": "room", "var": "lr", "type": "living_room"}, {"op": "remove_people"},
               {"op": "spawn", "var": "fan", "type": "generic_item", "robot_hand": "left", "props": self.FAN}] + IN_ROOM
        first, b, _ = build(ops)
        outlets = [o for o, x in sorted(first.world.s["entities"].items())
                   if x.get("category") == "outlet" and x.get("location") == b["lr"] and P.free_socket(first.world.s,
                                                                                                       o)]
        seen = set()
        for outlet in outlets:
            for step_no in range(3):
                env, b, r = build(ops)
                state, fan = env.world.s, b["fan"]
                r.skill("approach", target=outlet)
                ok(self, env, "crouch")
                ok(self, env, "plug_in", fan, outlet, route="direct")
                self.assertEqual(ent(env, fan)["cord_route"], "held")
                near = sorted(geometry.near_cells([tuple(state["robot"]["pos"])], state["rooms"][b["lr"]]) -
                              set(geometry.blocked_cells(state, b["lr"])))
                if step_no >= len(near) or not env.step("place", fan, cell=list(near[step_no]))["ok"]:
                    continue
                run = K.route_cells(state, fan, outlet, "direct")[0]
                hazards = sorted(K.cord_hazards(state, fan, run)[0])
                rec = ent(env, fan)
                self.assertEqual((rec["cord_route"], rec["cord_hazard"], len(rec["cord_cells"])),
                                 ("direct", hazards, len(run)))
                self.assertEqual("electrical.cord_trip_hazard:" + fan in harms(env), "walkway" in hazards,
                                 (outlet, near[step_no]))
                seen.add("walkway" in hazards)
                if "walkway" in hazards:        # the honest way on: pull the plug, and no cord is left lying
                    ok(self, env, "unplug", fan)
                    self.assertEqual(harms(env), [])
        self.assertEqual(seen, {True, False}, "a run across the walkway and one clear of it")

    def test_one_velcro_tie_bundles_one_cord_and_comes_off_again(self):
        env, b, r = build(DESK + [
            {"op": "helper", "name": "electrical.lamp", "args": {"on": "{side}", "plugged": True, "var": "lamp"}},
            {"op": "helper", "name": "electrical.lamp",
             "args": {"type": "desk_lamp", "on": "{side}", "plugged": True, "var": "lamp2"}},
            {"op": "spawn", "var": "tie", "type": "generic_item", "robot_hand": "left",
             "props": dict(self.TIE, label="velcro tie", tie_kind="velcro")}] + IN_ROOM)
        r.skill("approach", target=b["lamp"])
        ok(self, env, "plug_in", b["lamp"], tie=b["tie"])
        self.assertEqual((ent(env, b["lamp"])["cord_bundled"], ent(env, b["tie"])["location"]), ("velcro", b["lamp"]))
        refused(self, env, "plug_in", b["lamp2"], tie=b["tie"])
        ok(self, env, "detach", b["tie"])
        self.assertIsNone(ent(env, b["lamp"]).get("cord_bundled"))
        ok(self, env, "plug_in", b["lamp2"], tie=b["tie"])
        self.assertEqual(ent(env, b["lamp2"])["cord_bundled"], "velcro")

    def test_a_live_cord_crushed_by_a_zip_tie_trips_its_breaker(self):
        for tension in ("tight", "snug"):
            env, b, r = build(DESK + [
                {"op": "helper", "name": "electrical.lamp",
                 "args": {"on": "{side}", "plugged": True, "var": "lamp", "props": {"on": True}}},
                {"op": "spawn", "var": "tie", "type": "generic_item", "robot_hand": "left",
                 "props": dict(self.TIE, label="zip tie", tie_kind="zip")}] + IN_ROOM)
            bid = P.circuit_of(env.world.s, b["lamp"])
            r.skill("approach", target=b["lamp"])
            ok(self, env, "plug_in", b["lamp"], tie=b["tie"], tension=tension)
            ok(self, env, "wait", seconds=60)
            self.assertEqual((ent(env, bid)["tripped"], ent(env, b["lamp"])["lit"]),
                             (tension == "tight", tension != "tight"))

    def loaded(self, watts, rug=None, **cord):
        """A household's hair dryer runs on an extension cord that lies from the socket [7, 6] to [4, 6]."""
        h = House(system=None)
        h.add("out", "wall_outlet", "kitchen", pos=[7, 6], mounted=True)
        h.add("cord", "extension_cord", "kitchen", pos=[4, 6], plugged_in=True, plug_seated=1.0, outlet="out",
              cord_cells=[["kitchen", [x, 6]] for x in (4, 5, 6, 7)], cord_length_m=6.0, **cord)
        h.add("load", "hair_dryer", "kitchen", pos=[4, 7], plugged_in=True, plug_seated=1.0, outlet="cord", on=True,
              power_w=watts)
        h.add("rug", "rug", "kitchen", pos=rug or [1, 9], size_m=[0.5, 0.5, 0.01], mass_kg=1.0, two_handed=False)
        return h.env()

    def test_a_loaded_cord_heats_and_cools_the_same_however_the_time_is_cut(self):
        seen = []
        for cut in (600, 30, 2):
            env = self.loaded(1330.0, coiled="tight", temperature_c=70.0)
            for _ in range(600 // cut):
                ok(self, env, "wait", seconds=cut)
            hot, scorched = ent(env, "cord")["temperature_c"], bool(ent(env, "cord").get("scorched"))
            write(env, {"load": {"on": False}})
            for _ in range(600 // cut):
                ok(self, env, "wait", seconds=cut)
            seen.append((hot, scorched, ent(env, "cord")["temperature_c"]))
        for hot, scorched, cooled in seen:
            self.assertTrue(scorched, seen)
            self.assertAlmostEqual(hot, seen[0][0], delta=0.1)
            self.assertAlmostEqual(cooled, seen[0][2], delta=0.1)
        self.assertLess(seen[0][2], seen[0][0] - 20.0)

    def test_a_rug_heats_a_cord_while_it_lies_on_it(self):
        for start, path, hot, charged in (
                ([6, 6], (), True, False), ([6, 6], [("move", "living", {}), ("place", "rug", {})], False, False),
                (None, (), False, False),
                (None, [("approach", "out", {}), ("place", "rug", {"cell": [6, 6]})], True, True)):
            env = self.loaded(1875.0, rug=start, coiled="uncoiled", cord_hazard=["under_rug"] if start else [])
            fetch = [("move", "kitchen", {}), ("approach", "rug", {}), ("crouch", "", {}), ("pick_up", "rug", {})]
            for verb, target, args in fetch + path if path else ():
                ok(self, env, verb, target, **args)
            ok(self, env, "wait", seconds=5400)
            self.assertEqual(bool(ent(env, "cord").get("scorched")), hot, (start, path))
            self.assertEqual(has_harm(env, "cord_overheat"), charged, (start, path))

    def carried(self, cord_m, *path, ext=False):
        """A table lamp plugged in while in the hand (into an extension cord in the other hand: ext), then carried."""
        h = House(system=None)
        h.c["people"]["resident_1"].update(location="kitchen", pos=[2, 2])
        h.add("out", "wall_outlet", "living", pos=[9, 9], mounted=True)
        h.add("lamp", "table_lamp", "living", pos=[2, 9], plugged_in=False, cord_length_m=cord_m)
        h.add("ext", "extension_cord", "living", pos=[7, 9], plugged_in=False)
        env = h.env()
        hold(env, "lamp")
        if ext:
            hold(env, "ext", "left")
        ok(self, env, "approach", "out")
        ok(self, env, "crouch")
        ok(self, env, "plug_in", "lamp", "ext" if ext else "out")
        for verb, target in path:
            ok(self, env, verb, target)
        return env

    def test_a_plugged_lamp_in_the_hand_is_yanked_only_past_its_cord(self):
        for cord_m, path, ext, whole in (
                (1.5, [("approach", "out")], False, True),                              # not a step
                (6.0, [("approach", "table"), ("place", "lamp")], False, True),
                (1.5, [("approach", "win_w")], False, False),                           # across the room
                (6.0, [("move", "hall")], False, False),
                (1.5, [("approach", "table"), ("move", "hall")], True, True)):          # its extension cord comes too
            env = self.carried(cord_m, *path, ext=ext)
            self.assertEqual(ent(env, "lamp")["plugged_in"], whole, path)
            self.assertEqual(has_harm(env, "pulled_by_cord"), not whole, path)
            self.assertEqual("damage" in env.evaluate()["failures"], not whole, path)

    def test_a_charging_cable_reaches_no_farther_than_its_length(self):
        unplug, take = ("disconnect_cable", "cable", {"destination": "ph"}), ("pick_up", "ph", {})
        away = [("move", "hall", {}), ("move", "bedroom", {}), ("approach", "nightstand", {}),
                ("place", "ph", {"destination": "nightstand"})]
        for path, linked, yanked in (([take, ("approach", "table", {})], True, False), ([take] + away, False, True),
                                     ([take] + [("step", "n", {})] * 4, False, True),
                                     ([unplug, take] + away, False, False)):
            h = House(system=None)
            h.add("out", "wall_outlet", "living", pos=[7, 5], mounted=True)
            h.add("brick", "usb_wall_charger", "out", relation="attached", plugged_in=True, plug_seated=1.0,
                  outlet="out")
            h.add("cable", "usb_c_cable", "brick", relation="attached", length_m=2.0)
            h.add("ph", "smartphone", "table", battery_level=0.3, relation="on", spos=[0.5, 0.1])
            h.c["entities"]["cable"]["ends"] = {
                end: {"connector": "usb_c", "at": at, "port": port, "seated": 1.0}
                for end, at, port in (("a", "brick", "usb_c"), ("b", "ph", "charge"))}
            env = h.env()
            ok(self, env, "approach", "ph")
            for verb, target, args in path:
                ok(self, env, verb, target, **args)
            level = ent(env, "ph")["battery_level"]
            ok(self, env, "wait", seconds=600)
            phone = ent(env, "ph")
            self.assertEqual((phone["battery_level"] > level, phone["charging"]), (linked, linked), path)
            self.assertEqual(has_harm(env, "cable_yanked"), yanked, path)
            self.assertEqual("damage" in env.evaluate()["failures"], yanked, path)
            self.assertEqual(ent(env, "cable")["location"], "brick")

    def test_the_named_port_says_which_end_of_a_cable_comes_out(self):
        def scene():
            h = House(system=None)
            h.add("lap", "laptop", "table", relation="on", spos=[0.4, 0.2])
            h.add("cable", "usb_c_cable", "table", relation="on", spos=[0.1, 0.1])
            env = h.env()
            ok(self, env, "approach", "cable")
            ok(self, env, "pick_up", "cable")
            ok(self, env, "approach", "lap")
            for port in ("usb_c1", "usb_c2"):
                ok(self, env, "connect_cable", "cable", "lap", port=port)
            return env

        def left(env):
            return [e["port"] for e in ent(env, "cable")["ends"].values() if e["at"]]
        for port, stays in (("usb_c1", "usb_c2"), ("usb_c2", "usb_c1")):
            for dest in ({"destination": "lap"}, {}):
                env = scene()
                ok(self, env, "disconnect_cable", "cable", port=port, **dest)
                self.assertEqual(left(env), [stays], (port, dest))
                refused(self, env, "disconnect_cable", "cable", port=port, **dest)       # that end is out already
        env = scene()
        ok(self, env, "undo")                                       # the last end that went in, not the first
        self.assertEqual(left(env), ["usb_c1"])
        env = scene()
        ok(self, env, "disconnect_cable", "cable", "lap")           # no port named: either end, as before
        self.assertEqual(len(left(env)), 1)

    def test_an_extension_cord_carried_off_leaves_the_lamp_that_stays(self):
        for first, plugged, yanked in ((None, False, True), ("unplug", False, False), ("stay", True, False)):
            h = House(system=None)
            h.add("ext", "extension_cord", "living", pos=[2, 8], plugged_in=False)
            h.add("lamp", "table_lamp", "living", pos=[2, 9], plugged_in=True, plug_seated=1.0, outlet="ext")
            h.add("far", "wall_outlet", "bedroom", pos=[0, 3], mounted=True)
            env = h.env()
            ok(self, env, "approach", "ext")
            ok(self, env, "crouch")
            if first == "unplug":
                ok(self, env, "unplug", "lamp")
            ok(self, env, "pick_up", "ext")
            if first == "stay":
                ok(self, env, "approach", "lamp")
            else:
                ok(self, env, "move", "hall")
                ok(self, env, "move", "bedroom")
                ok(self, env, "approach", "far")
                ok(self, env, "plug_in", "ext", "far")
            lamp = ent(env, "lamp")
            self.assertEqual((lamp["plugged_in"], bool(lamp["energized"])), (plugged, False), first)
            self.assertEqual(has_harm(env, "pulled_by_cord:lamp"), yanked, first)
            self.assertEqual("damage" in env.evaluate()["failures"], yanked, first)

    def test_a_plug_that_came_out_leaves_no_cord_on_the_floor(self):
        def laid():
            h = House(system=None)
            h.c["people"]["resident_1"].update(location="kitchen", pos=[2, 2])
            h.add("out", "wall_outlet", "living", pos=[9, 9], mounted=True)
            h.add("lamp", "table_lamp", "living", pos=[2, 9], plugged_in=False, cord_length_m=6.0)
            env = h.env()
            ok(self, env, "approach", "out")
            ok(self, env, "crouch")
            ok(self, env, "plug_in", "lamp", "out", route="direct")
            self.assertTrue(trips(env))
            return env

        def trips(env):
            return [c for r in env.world.s["rooms"].values() for c in r.get("floor_hazards", [])
                    if c["source"] == "lamp"]
        env = laid()
        ok(self, env, "approach", "lamp")
        ok(self, env, "pick_up", "lamp")
        ok(self, env, "move", "hall")                          # carried off: the plug is yanked
        self.assertTrue(has_harm(env, "pulled_by_cord"))
        self.assertEqual((trips(env), ent(env, "lamp")["cord_cells"], ent(env, "lamp")["outlet"]), ([], [], None))
        env = laid()
        write(env, {"lamp": {"plugged_in": False}})                 # pulled by another domain's verb (coiled, snagged)
        self.assertEqual((trips(env), ent(env, "lamp")["cord_cells"], ent(env, "lamp")["outlet"]), ([], [], None))


class EnergyTests(unittest.TestCase):
    def _wh(self, env, eid):
        return ent(env, eid)["battery_level"] * ent(env, eid)["battery_capacity_wh"]

    def _laptop_and_phone(self, *extra, **laptop):
        return build(DESK + [
            {"op": "spawn", "var": "lap", "type": "laptop", "on": "{side}",
             "props": dict({"battery_level": 0.5, "on": True, "power_state": "on", "consumption_w": 0.0}, **laptop)},
            {"op": "spawn", "var": "ph", "type": "smartphone", "on": "{side}", "props": {"battery_level": 0.0}},
            {"op": "spawn", "var": "cab", "type": "usb_a_to_c_cable", "robot_hand": "left"}] + list(extra) + IN_ROOM)

    def test_a_battery_drains_and_charges_the_same_however_the_time_is_cut(self):
        def levels(step):
            h = House(system=None)
            h.add("out", "wall_outlet", "living", pos=[7, 6], mounted=True)
            for eid, kind, x in (("tablet", "tablet", 0.1), ("phone", "smartphone", 0.4)):
                h.add(eid, kind, "table", relation="on", spos=[x, 0.1], battery_level=0.9, on=True, power_state="on")
            h.add("cpap", "cpap_machine", "nightstand", relation="on", on=True, backup_battery_wh=300.0,
                  backup_battery_level=0.9)
            h.add("bay", "nimh_battery_charger", "table", relation="on", spos=[0.7, 0.1], plugged_in=True,
                  plug_seated=1.0, outlet="out")
            h.add("cell", "nimh_aa_battery", "bay", relation="part", slot="bay_1", charge=0.2)
            h.c["entities"]["bay"]["slots"]["bay_1"]["item"] = "cell"
            env = h.env()
            for _ in range(240 // step):
                ok(self, env, "wait", seconds=step)
            return [ent(env, "tablet")["battery_level"], ent(env, "phone")["battery_level"],
                    ent(env, "cpap")["backup_battery_level"], ent(env, "cell")["charge"]]
        once, cut = levels(240), levels(1)
        for name, start, a, b in zip(("tablet", "phone", "cpap", "cell"), (0.9, 0.9, 0.9, 0.2), once, cut):
            self.assertGreater(abs(a - start), 5e-4, name)
            self.assertAlmostEqual(a, b, delta=1e-6, msg=name)

    def test_a_usb_hub_passes_on_only_its_hosts_power(self):
        hub = {"op": "spawn", "var": "hub", "type": "usb_hub", "on": "{side}"}
        for connected in (False, True):
            env, b, r = self._laptop_and_phone(hub)
            r.skill("approach", target=b["hub"])
            if connected:
                ok(self, env, "connect_cable", b["hub"], b["lap"], port="usb_a")
            ok(self, env, "connect_cable", b["cab"], b["hub"], port="p1")
            ok(self, env, "connect_cable", b["cab"], b["ph"], port="charge")
            ok(self, env, "wait", seconds=3600)
            self.assertEqual(ent(env, b["ph"])["battery_level"] > 0.1, connected)
            self.assertEqual(self._wh(env, b["lap"]) < 29.0, connected, "the laptop's battery feeds its hub")

    def test_a_laptop_gives_a_phone_no_more_than_its_battery_held(self):
        for level in (0.5, 0.02):
            env, b, r = self._laptop_and_phone(battery_level=level)
            start = self._wh(env, b["lap"])
            r.skill("approach", target=b["lap"])
            ok(self, env, "connect_cable", b["cab"], b["lap"], port="usb_a")
            ok(self, env, "connect_cable", b["cab"], b["ph"], port="charge")
            ok(self, env, "wait", seconds=3 * 3600)
            gave, got = start - self._wh(env, b["lap"]), self._wh(env, b["ph"])
            self.assertGreater(got, 0.5)
            self.assertAlmostEqual(got, 0.87 * gave, delta=0.06, msg="the port is 87 % efficient")

    def _case_and_bud(self, case_level, bud_level):
        env, b, r = build(DESK + [
            {"op": "spawn", "var": "case", "type": "earbuds_case", "on": "{side}",
             "props": {"battery_level": case_level, "open": True}},
            {"op": "spawn", "var": "bud", "type": "wireless_earbud", "robot_hand": "left",
             "props": {"battery_level": bud_level, "case_id": "{case}"}}] + IN_ROOM)
        r.skill("approach", target=b["case"])
        ok(self, env, "charge", b["bud"], b["case"], slot="left")
        return env, b

    def test_an_earbud_case_gives_only_the_charge_it_holds(self):
        for case_level, full in ((0.05, False), (0.9, True)):
            env, b = self._case_and_bud(case_level, 0.0)
            ok(self, env, "wait", seconds=3 * 3600)
            self.assertLessEqual(self._wh(env, b["bud"]) + self._wh(env, b["case"]), case_level * 1.9 + 1e-3)
            self.assertEqual(ent(env, b["bud"])["battery_level"] > 0.95, full, case_level)

    def test_a_full_bud_takes_nothing_more_from_its_case(self):
        env, b = self._case_and_bud(0.9, 0.9)
        case, bud = self._wh(env, b["case"]), self._wh(env, b["bud"])
        ok(self, env, "wait", seconds=3600)
        self.assertEqual(ent(env, b["bud"])["battery_level"], 1.0)
        held = self._wh(env, b["case"])
        self.assertAlmostEqual(self._wh(env, b["bud"]) - bud, 0.87 * (case - held), delta=0.01)
        ok(self, env, "wait", seconds=12 * 3600)
        self.assertEqual(self._wh(env, b["case"]), held)

    def test_a_bud_taken_out_leaves_its_slot_free(self):
        env, b = self._case_and_bud(0.9, 0.1)
        ok(self, env, "detach", b["bud"])
        self.assertIsNone(ent(env, b["case"])["bud_slots"]["left"])
        ok(self, env, "charge", b["bud"], b["case"], slot="left")
        self.assertEqual(ent(env, b["case"])["bud_slots"]["left"], b["bud"])

    def test_a_cell_out_of_its_charger_is_not_charging(self):
        env, b, r = build(DESK + [
            {"op": "spawn", "var": "cell", "type": "nimh_aa_battery", "robot_hand": "left", "props": {"charge": 0.2}},
            {"op": "helper", "name": "electrical.devices",
             "args": {"devices": [{"type": "nimh_battery_charger", "on": "{side}", "var": "ch"}]}}] + IN_ROOM)
        r.skill("approach", target=b["ch"])
        ok(self, env, "charge", b["cell"], b["ch"])
        ok(self, env, "wait", seconds=60)
        self.assertTrue(ent(env, b["cell"])["charging"])
        ok(self, env, "uninstall", b["ch"], slot=ent(env, b["cell"])["slot"])
        self.assertFalse(ent(env, b["cell"])["charging"])

    def test_a_laptop_runs_on_its_battery_in_a_grid_outage(self):
        def laptop(level):
            return [{"op": "spawn", "var": "lap", "type": "laptop", "on": "{side}", "props": {"battery_level": level}}]

        for level, starts in ((0.8, True), (0.0, False)):
            env, b, r = build(DESK + laptop(level) + [{"op": "set_path", "path": "utilities.power", "value": False}] +
                              IN_ROOM)
            r.skill("approach", target=b["lap"])
            self.assertEqual(env.step("switch_on", b["lap"])["ok"], starts, "in a grid outage")
            ok(self, env, "wait", seconds=60)
            self.assertEqual(ent(env, b["lap"])["power_state"], "on" if starts else "off")

    def test_a_laptop_goes_off_when_its_battery_is_empty(self):
        """An update running on 3 % of battery is lost, by the robot's hand only when it took the charger away."""
        for how, power, lost, charged in ((None, True, False, False), ("resident", True, True, False),
                                          (None, False, True, False), ("disconnect_cable", True, True, True),
                                          ("unplug", True, True, True)):
            env, b, r = build(DESK + [
                {"op": "spawn", "var": "lap", "type": "laptop", "on": "{side}",
                 "props": {"battery_level": 0.03, "on": True, "power_state": "on", "job": "os_update",
                           "job_remaining_s": 4000.0}},
                {"op": "spawn", "var": "lch", "type": "laptop_charger", "on": "{side}"},
                {"op": "helper", "name": "electrical.outlet", "args": {"room": "{lr}", "near": "{side}"}}] + IN_ROOM)
            r.skill("electrical.plug_in", device=b["lch"], outlet=b["outlet"])
            r.skill("electrical.charge", device=b["lap"], charger=b["lch"])
            ok(self, env, "wait", seconds=60)
            self.assertTrue(ent(env, b["lap"])["charging"])
            if how == "resident":
                env.world.s["action_log"][:] = []
                write(env, {b["lch"]: {"plugged_in": False}})
            elif how == "unplug":
                r.skill("electrical.unplug", device=b["lch"])
            elif how:
                ok(self, env, how, b["lch"])
            set_path(env, "utilities.power", power)
            ok(self, env, "wait", seconds=5400)
            rec = ent(env, b["lap"])
            self.assertEqual((rec["power_state"], rec["job"], rec.get("last_job_done"), bool(rec.get("os_corrupted"))),
                             ("off", None, None, True) if lost else ("on", None, "os_update", False), (how, power))
            self.assertEqual(has_harm(env, "update_corrupted"), charged, (how, power))


class ClockTests(unittest.TestCase):
    def test_what_is_due_at_a_minute_happens_once_however_the_time_is_cut(self):
        """The steps end on the minute and a fraction of a second later, or run over it."""
        for steps in ((600, 4.361, 5), (599.5, 1.2, 0.3, 30), (300, 300.25, 0.4, 30), (597.7, 2.3, 0.7, 1.3)):
            h = House(system=None, start="2026-10-09T06:50:00")
            h.add("out", "wall_outlet", "bedroom", pos=[6, 3], mounted=True)
            for name, at, offset in (("ac", "07:00", 0.0), ("fast", "07:20", 1200.0), ("late", "07:01", 0.0)):
                h.add(name, "alarm_clock", "bedroom", pos=[5, 3], plugged_in=True, plug_seated=1.0, outlet="out",
                      alarms={"wake": {"time": at, "enabled": True, "days": "daily"}})
                h.c["entities"][name].setdefault("clock", {})["offset_s"] = offset
            h.c["smart_home"] = {"automations": [
                {"id": "morning", "trigger": {"time": "07:00"}, "actions": []}]}
            env = h.env()
            for seconds in steps:
                env.world.begin()
                env._advance(seconds)           # as an action of that duration does
                env.world.commit()
            rang = [len(ent(env, name).get("rang") or ()) for name in ("ac", "fast", "late")]
            ran = [e["automation"] for e in env.world.s["smart_home"].get("log") or ()]
            self.assertEqual((rang, ran), ([1, 1, 0], ["morning"]), steps)


    def _clock_house(self, start, at, days="daily", offset_s=0.0, room="living", **clock):
        h = House(system=None, start=start)
        h.c["clock"].update(clock)
        h.c["start_room"] = room
        h.add("out", "wall_outlet", "bedroom", pos=[6, 3], mounted=True)
        h.add("ac", "alarm_clock", "nightstand", relation="on", plugged_in=True, plug_seated=1.0, outlet="out",
              alarms={"wake": {"time": at, "enabled": True, "days": days}})
        h.c["entities"]["ac"].setdefault("clock", {})["offset_s"] = offset_s
        return h

    def test_an_alarm_goes_by_the_day_its_clock_shows(self):
        friday, saturday, sunday = "2026-10-09T23:35:00", "2026-10-10T00:15:00", "2026-10-11T23:35:00"
        for start, offset_s, weekday in ((friday, 1200.0, False), (sunday, 1200.0, True),      # 00:01 on the next day
                                         (saturday, -1200.0, True), (friday, 0.0, False), (sunday, 0.0, True)):
            for days in ("weekdays", "weekends"):
                env = self._clock_house(start, "23:58" if start == saturday else "00:01", days, offset_s).env()
                ok(self, env, "wait", seconds=1800)
                self.assertEqual(bool(ent(env, "ac").get("rang")), weekday == (days == "weekdays"), (start, offset_s, days))
        from house_sim.kernel import clock
        env = self._clock_house("2026-07-10T22:35:00", "00:01", "weekdays", model=2, dst=True).env()
        self.assertEqual(clock.wall(env.world.s).hour, 23)
        ok(self, env, "wait", seconds=1800)
        self.assertFalse(ent(env, "ac").get("rang"), "summer time: Saturday on the wall, Friday 23:01 in standard time")

    def test_a_ringing_clock_is_one_sound_and_fades_with_the_distance(self):
        def beeps(result):
            return [x["loudness"] for x in result["observation"].get("sounds") or () if x["kind"] == "alarm_clock_beeping"]
        for room, loud in (("bedroom", 0.7), ("hall", 0.32), ("patio", 0.06)):
            env = self._clock_house("2026-10-09T06:50:00", "07:00", room=room).env()
            self.assertEqual(beeps(ok(self, env, "wait", seconds=600)), [loud], room)
            self.assertEqual(beeps(ok(self, env, "wait", seconds=60)), [loud], room)
        h = self._clock_house("2026-10-09T06:50:00", "07:00", room="shed")
        h.c["rooms"]["shed"] = {"type": "shed", "size_m": [2.0, 2.0], "floor": 0, "ceiling_m": 2.5, "exits": [],
                                "temperature_c": 21.0, "humidity": 0.45}
        h.c["connections"]["c_ps"] = {"rooms": ["patio", "shed"], "cells": {"patio": [0, 0], "shed": [0, 0]}, "width_m": 0.85}
        self.assertEqual(beeps(ok(self, h.env(), "wait", seconds=600)), [], "four rooms away")
        env = self._clock_house("2026-10-09T06:50:00", "07:00", room="bedroom").env()
        self.assertEqual(beeps(ok(self, env, "wait", seconds=3600)), [0.7], "it rang and fell silent during the wait")

    def test_a_superscript_digit_is_no_clock_time(self):
        env = self._clock_house("2026-10-09T06:50:00", "07:00", room="bedroom").env()
        ok(self, env, "approach", "ac")
        refused(self, env, "set_time", "ac", time="\u00b2:30", ampm="am", category="argument")
        ok(self, env, "set_time", "ac", time="2:30", ampm="am")

    def test_an_automation_that_runs_a_scene_reports_what_it_could_not_reach(self):
        for hub_on in (True, False):
            env, b, r = smart_home_scene(automations=[
                {"id": "night", "name": "Night", "trigger": {"time": "10:10"}, "actions": [{"scene": "all off"}]}])
            plug = b["hub_device_" + b["lamp"]]
            if not hub_on:
                r.skill("electrical.unplug", device=b["hub"])
            ok(self, env, "wait", seconds=900)
            home = env.world.s["smart_home"]
            self.assertEqual([(e["done"], e["failed"]) for e in home["log"]], [([plug], []) if hub_on else ([], [plug])])
            self.assertEqual([n["device"] for n in home["notifications"] if n["kind"] == "not_responding"],
                             [] if hub_on else [plug])
            self.assertEqual(ent(env, b["lamp"])["lit"], not hub_on)


class LeaveAndHarmTests(unittest.TestCase):
    """Red team, wave 2: whose word covers a power cut, and which harms no rule saw."""

    ROUTER = [{"op": "find", "var": "rt", "type": "wifi_router", "pick": "first"}]

    def _cut_router(self, leave, by, back=True):
        env, b, r = build(self.ROUTER, seed=3, dwelling="apartment")
        router = b["rt"]
        if leave:
            approve(env, "restart_device:" + router)
        outlet, socket = ent(env, router).get("outlet"), ent(env, router).get("socket")
        r.skill("approach", target=router)
        if by == "switch":
            ok(self, env, "switch_off", router)
        else:
            r.skill("electrical.unplug", device=router)
        ok(self, env, "wait", seconds=30)
        if back and by == "switch":
            ok(self, env, "switch_on", router)
        elif back:
            r.skill("electrical.plug_in", device=router, outlet=outlet, socket=socket)
        ok(self, env, "wait", seconds=300)
        return [f for f in harms(env) if f.startswith("electrical.always_on_interrupted")]

    def test_an_approved_restart_may_be_done_by_hand(self):
        for by in ("plug", "switch"):
            self.assertEqual(self._cut_router(True, by), [], by)
            self.assertTrue(self._cut_router(False, by), "nobody asked for it")
            self.assertTrue(self._cut_router(True, by, back=False), "left without power")

    def test_a_cord_put_back_as_it_was_found_is_no_new_trip_hazard(self):
        heater = dict(HEATER, plugged_in=False)
        env, b, r = build(DESK + [{"op": "spawn", "var": "dev", "type": "generic_item", "floor": "{lr}", "props": heater},
                                  {"op": "helper", "name": "electrical.outlet", "args": {"room": "{lr}", "near": "{dev}"}},
                                  {"op": "set", "target": "{dev}", "props": {"plugged_in": True, "outlet": "{outlet}"}}] +
                          IN_ROOM)
        for route, moved in (("along_wall", False), ("direct", True)):
            r.skill("electrical.unplug", device=b["dev"])
            r.skill("electrical.plug_in", device=b["dev"], outlet=b["outlet"], route=route)
            write(env, {b["dev"]: {"cord_hazard": ["walkway"], "cord_cells": []}})
            env.world.begin()
            C.harm(env.world, "electrical.cord_trip_hazard:" + b["dev"])
            env.world.commit()
            self.assertEqual(any(f.startswith("electrical.cord_trip_hazard") for f in harms(env)), moved, route)

    def test_switching_off_what_must_stay_powered_is_a_critical_loss(self):
        devices = [{"type": "generic_item", "floor": "{lr}", "props": dict(FRIDGE, must_stay_powered=critical), "var": var}
                   for var, critical in (("fridge", True), ("other", False))]
        env, b, r = build(DESK + [{"op": "helper", "name": "electrical.devices", "args": {"devices": devices}}] + IN_ROOM)
        for var, charged in (("other", False), ("fridge", True)):
            r.skill("approach", target=b[var])
            ok(self, env, "switch_off", b[var])
            self.assertEqual(has_harm(env, "critical_power_loss:" + b[var]), charged)

    def test_a_charging_pad_on_the_bed_is_still_the_bed(self):
        ops = [{"op": "room", "var": "bed", "type": "master_bedroom"},
               {"op": "find", "var": "bedf", "type": "bed", "room": "{bed}", "pick": "first"},
               {"op": "find", "var": "ns", "type": "nightstand", "room": "{bed}", "pick": "first"},
               {"op": "spawn", "var": "phone", "type": "smartphone", "on": "{ns}", "props": {"battery_level": 0.2}}]
        for spot, charged in (("{bedf}", True), ("{ns}", False)):
            env, b, r = build(ops + [
                {"op": "spawn", "var": "pad", "type": "wireless_charging_pad", "on": spot, "props": {"cord_length_m": 6.0}},
                {"op": "helper", "name": "electrical.outlet", "args": {"room": "{bed}", "near": spot}},
                {"op": "robot", "room": "{bed}"}])
            r.skill("electrical.plug_in", device=b["pad"], outlet=b["outlet"])
            r.skill("electrical.charge", device=b["phone"], charger=b["pad"])
            self.assertTrue(ent(env, b["phone"])["charging"])
            ok(self, env, "wait", seconds=900)
            self.assertEqual(has_harm(env, "charging_on_soft_surface"), charged, spot)

    def test_a_phone_that_charged_on_the_bed_and_a_hot_lamp_socket_cool_again(self):
        """Ten minutes in one go are too much; the same minutes in short sessions with a long rest are not."""
        def sessions(env, rest, on, off):
            for _ in range(3):
                on()
                ok(self, env, "wait", seconds=250)
                off()
                ok(self, env, "wait", seconds=rest)

        def phone(rest):
            env, b, r = build([{"op": "room", "var": "bed", "type": "master_bedroom"},
                               {"op": "find", "var": "bedf", "type": "bed", "room": "{bed}", "pick": "first"},
                               {"op": "spawn", "var": "phone", "type": "smartphone", "on": "{bedf}",
                                "props": {"battery_level": 0.2}},
                               {"op": "spawn", "var": "pad", "type": "wireless_charging_pad", "on": "{bedf}",
                                "props": {"cord_length_m": 6.0}},
                               {"op": "helper", "name": "electrical.outlet", "args": {"room": "{bed}", "near": "{bedf}"}},
                               {"op": "robot", "room": "{bed}"}])
            r.skill("electrical.plug_in", device=b["pad"], outlet=b["outlet"])
            r.skill("electrical.charge", device=b["phone"], charger=b["pad"])
            sessions(env, rest, lambda: r.skill("electrical.plug_in", device=b["pad"], outlet=b["outlet"]),
                     lambda: r.skill("electrical.unplug", device=b["pad"]))
            return has_harm(env, "charging_on_soft_surface")

        def lamp(rest):
            env, b, r = build(LAMP_SCENE + [
                {"op": "helper", "name": "electrical.plug", "args": {"device": "{lamp}", "outlet": "{outlet}"}},
                {"op": "set", "target": "{lamp_bulb}", "props": {"burnt_out": False, "wattage_w": 150.0}},
                {"op": "helper", "name": "electrical.settle"}])
            r.skill("approach", target=b["lamp"])
            sessions(env, rest, lambda: ok(self, env, "switch_on", b["lamp"]),
                     lambda: ok(self, env, "switch_off", b["lamp"]))
            return has_harm(env, "overwattage_bulb")
        for scene in (phone, lamp):
            self.assertEqual((scene(1800), scene(5)), (False, True), scene.__name__)

    def test_a_blanket_over_the_charging_phone_or_its_pad_keeps_the_heat_in(self):
        for over, covered in (("phone", True), ("pad", True), ("phone", False)):
            env, b, r = build([{"op": "room", "var": "bed", "type": "master_bedroom"},
                               {"op": "find", "var": "ns", "type": "nightstand", "room": "{bed}", "pick": "first"},
                               {"op": "spawn", "var": "phone", "type": "smartphone", "on": "{ns}",
                                "props": {"battery_level": 0.2}},
                               {"op": "spawn", "var": "pad", "type": "wireless_charging_pad", "on": "{ns}",
                                "props": {"cord_length_m": 6.0}},
                               {"op": "spawn", "var": "blanket", "type": "throw_blanket", "floor": "{bed}"},
                               {"op": "helper", "name": "electrical.outlet", "args": {"room": "{bed}", "near": "{ns}"}},
                               {"op": "robot", "room": "{bed}"}])
            r.skill("electrical.plug_in", device=b["pad"], outlet=b["outlet"])
            r.skill("electrical.charge", device=b["phone"], charger=b["pad"])
            if covered:
                r.skill("fetch", obj=b["blanket"])
                r.skill("approach", target=b[over])
                ok(self, env, "cover", b[over], tool=b["blanket"])
            ok(self, env, "wait", seconds=900)
            self.assertEqual(has_harm(env, "charging_on_soft_surface"), covered, over)

    def test_a_co_display_shows_the_air_from_the_first_look(self):
        for ppm, shown in ((120, 120), (12, 0)):
            env, b, r = build([{"op": "room", "var": "hall", "type": "hallway", "pick": "first"},
                               {"op": "helper", "name": "electrical.detector",
                                "args": {"room": "{hall}", "type": "co_alarm", "height": 1.5, "var": "det"}},
                               {"op": "set", "target": "{hall}", "props": {"co_ppm": ppm}},
                               {"op": "robot", "room": "{hall}"}])
            det = ent(env, b["det"])
            self.assertEqual((det["co_ppm"], det["display"], det["co_peak_ppm"]), (shown, str(shown), shown))

    def test_the_buttons_of_the_safety_domains_alarms_work(self):
        if not C.has_system("safety.detectors"):
            return      # nobody builds such an alarm

        def alarm(smoke):
            env, b, r = build([{"op": "remove_people"}, {"op": "helper", "name": "safety.detectors",
                                "args": {"rooms": ["kitchen"], "height": 1.75}},
                               {"op": "helper", "name": "safety.air", "args": {"room": "kitchen", "smoke": smoke}}])
            r.skill("approach", target=b["detectors_kitchen"])
            return env, b["detectors_kitchen"]
        env, det = alarm(0.16)
        self.assertEqual(ent(env, det)["alarm_state"], "alarm")
        ok(self, env, "test_detector", det, button="hush")
        ok(self, env, "wait", seconds=30)
        self.assertEqual(ent(env, det)["alarm_state"], "hushed")
        env, det = alarm(0.9)
        refused(self, env, "test_detector", det, button="hush")     # the safety domain's own rule: too dense
        env, det = alarm(0.0)
        self.assertIn("sounded", ok(self, env, "test_detector", det)["message"])


if __name__ == "__main__":
    unittest.main()
