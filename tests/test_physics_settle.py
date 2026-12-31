"""Tier-1 physics integration (PHYS-INT, kernel v3.0): the World touch log, the settle pass in the engine, attribution,
notes and the undo rule, the deferred laws switched on with lawbook.forced, the Ctx helpers and motion records, the
sounds observer and the physics inspector, determinism and replays, and the cost budgets
(docs/design/TIER1_PHYSICS.md 6.1, 7.2, 7.6, 9, 11, 12.5; docs/design/TIER1_INTEGRATION.md 1.4, 1.8-1.10).

Every scene is built from core types (and generic items with explicit physical fields), so the file passes with
HOUSE_SIM_DOMAINS=core as well as with every domain loaded, normal and HOUSE_SIM_STRICT=1.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

from house_sim.kernel import geometry, plugins
from house_sim.kernel.actions import Ctx, motion_record, motion_records
from house_sim.kernel.engine import HouseEnv
from house_sim.kernel.phys import impact, lawbook, observe, processes, settle
from house_sim.kernel.predicates import MISSING, digest
from house_sim.kernel.registry import default_registry
from house_sim.kernel.world import World

ROOT = Path(__file__).resolve().parent.parent
REG = default_registry()


# ----- scenes -----------------------------------------------------------------------------------------------------------

def room(floor, size, exits, **extra):
    out = {"label": extra.pop("label", "room"), "size_m": list(size), "floor_material": floor, "exits": list(exits)}
    out.update(extra)
    return out


def make(type_name, location, **props):
    return REG.make(type_name, location, **props)


def item(location, **props):
    """A generic item with explicit physical fields (phys_exact: no per-instance variation)."""
    props.setdefault("phys_exact", True)
    return REG.make("generic_item", location, **props)


def glass(location, **props):
    base = dict(label="drinking glass", material="glass", mass_kg=0.25, size_m=[0.08, 0.08, 0.12], shape="cylinder")
    base.update(props)
    return item(location, **base)


def egg(location, **props):
    base = dict(label="egg", material="eggshell", mass_kg=0.06, size_m=[0.045, 0.045, 0.06])
    base.update(props)
    return item(location, **base)


def mug(location, **props):
    base = dict(label="mug", material="ceramic", mass_kg=0.35, size_m=[0.09, 0.09, 0.1], shape="cylinder",
                capacity_l=0.35, container=True, accepts_items=True)
    base.update(props)
    return item(location, **base)


def config(entities=None, floor="tile", robot=None, events=None, **rooms_extra):
    """kitchen (5 x 4 m, lit) - hall (3 x 2 m, hardwood, lit) - yard (6 x 6 m, grass, outdoor)."""
    cfg = {"schema_version": 2, "start_room": "kitchen",
           "rooms": {"kitchen": room(floor, (5.0, 4.0), ["hall"], type="kitchen", label="kitchen"),
                     "hall": room("hardwood", (3.0, 2.0), ["kitchen", "yard"], type="hallway", label="hall"),
                     "yard": room("grass", (6.0, 6.0), ["hall"], type="backyard", label="yard", outdoor=True)},
           "entities": {}, "robot": dict(robot or {"room": "kitchen", "pos": [1, 1]}), "people": {}, "pets": {},
           "events": list(events or [])}
    cfg["rooms"]["kitchen"].update(rooms_extra)
    for rid in ("kitchen", "hall"):
        cfg["entities"]["light_" + rid] = make("generic_item", rid, label="ceiling light", category="light", on=True,
                                               mounted=True, portable=False, mount_height_m=2.4, pos=[0, 0])
    for eid, record in (entities or {}).items():
        cfg["entities"][eid] = record
    return cfg


def env_of(entities=None, perception="oracle", **kw):
    return HouseEnv(config(entities, **kw), seed=0, perception=perception)


def table_scene(**extra):
    scene = {"table": make("table", "kitchen", pos=[2, 1])}
    scene.update(extra)
    return scene


def ok(test, env, *args, **kw):
    result = env.step(*args, **kw)
    test.assertTrue(result["ok"], (args, kw, result["message"]))
    return result


def phys_events(env, kind=None):
    return [e for e in env.world.s["event_log"] if str(e.get("kind")).startswith("phys.")
            and (kind is None or e["kind"] == kind)]


# ----- the World's transient bookkeeping ------------------------------------------------------------------------------------

def tiny_world():
    state = {"rooms": {"r": {"size_m": [4.0, 4.0]}}, "entities": {"a": {"location": "r"}, "b": {"location": "r"}},
             "robot": {"room": "r", "pos": [0, 0], "hands": {}}, "steps": 0, "time_s": 0.0, "stats": {}}
    w = World(state)
    w.begin()
    return w


class WorldTouchLogTests(unittest.TestCase):
    def test_every_entity_write_is_a_touch_and_only_entity_writes(self):
        w = tiny_world()
        w.mut("a")
        w.mut("a")                                        # journaled once, touched twice
        w.create("c", {"location": "r"})
        w.destroy("b")
        w.room_m("r")["lit"] = True
        w.set_scalar("time_s", 1.0)
        w.sec("stats")["x"] = 1
        self.assertEqual(w._touched, ["a", "a", "c", "b"])
        self.assertEqual(w.journal_before("entities", "c"), MISSING)
        self.assertEqual(w.journal_before("entities", "a"), {"location": "r"})
        self.assertIsNone(w.journal_before("entities", "zz"))

    def test_mut_quiet_journals_without_touching(self):
        w = tiny_world()
        count = w.mutation_count
        w.mut_quiet("a")["temperature_c"] = 30.0
        self.assertEqual(w._touched, [])
        self.assertEqual(w.mutation_count, count + 1)
        self.assertIn(("entities", "a"), w.journal_keys())
        w.rollback()
        self.assertNotIn("temperature_c", w.s["entities"]["a"])        # rolled back like any journaled write

    def test_mutation_count_counts_every_journaled_write_and_rollback_and_never_drops(self):
        w = tiny_world()
        seen = [w.mutation_count]
        for write in (lambda: w.mut("a"), lambda: w.room_m("r"), lambda: w.sec("stats"), lambda: w.robot_m(),
                      lambda: w.set_scalar("steps", 1), lambda: w.set_path("entities.a.x", 1),
                      lambda: w.create("c", {"location": "r"}), lambda: w.destroy("c"), w.rollback):
            write()
            seen.append(w.mutation_count)
        self.assertEqual(seen, sorted(seen))
        self.assertTrue(all(b > a for a, b in zip(seen, seen[1:])), seen)

    def test_begin_and_rollback_clear_the_step_bookkeeping(self):
        w = tiny_world()
        w.mut("a")
        w.phys_scratch["x"] = 1
        w._power_down_step = 3
        w.touched_since(0, "settle")
        w.begin()
        self.assertEqual((w._touched, w.phys_scratch, w._power_down_step), ([], {}, None))
        self.assertEqual(w._touch_readers, {"settle": 0})
        w.mut("b")
        w.phys_scratch["y"] = 2
        w.rollback()
        self.assertEqual((w._touched, w.phys_scratch), ([], {}))

    def test_cursors_are_absolute_and_trimming_keeps_unread_touches(self):
        w = tiny_world()
        w.mut("a")
        ids, cursor = w.touched_since(0, "settle")
        self.assertEqual((ids, cursor), (["a"], 1))
        w.mut("b")
        w.touched_since(0, "monitor")                      # a second reader that read everything
        w.mut("a")
        w.trim_touched()                                   # settle has read 1, monitor 2: the first touch goes
        self.assertEqual(w._touched, ["b", "a"])
        self.assertEqual(w.touched_since(cursor)[0], ["b", "a"])
        ids, cursor = w.touched_since(cursor, "settle")
        self.assertEqual(cursor, 3)
        w.touched_since(0, "monitor")
        w.trim_touched()
        self.assertEqual(w._touched, [])
        self.assertEqual(w.touched_since(3), ([], 3))

    def test_the_touch_log_stays_bounded_over_a_week_long_wait(self):
        """Risk 11 of TIER1_INTEGRATION: without trim_touched a week-long wait would pile up ids. A leaking jug
        touches itself every substep for the whole week; the log holds no more than the touches since its slowest
        named reader last read. With only per-substep readers that is a substep's touches; a periodic idle probe (the
        adoption round's textiles_laundry.fabric_idle reads every 300 s) keeps up to its period's worth, which is still
        a constant: the log never grows with the length of the wait."""
        scene = table_scene(tank=item("table", relation="on", spos=[0.1, 0.1], label="water tank", material="plastic",
                                      mass_kg=2.0, size_m=[0.4, 0.3, 0.5], capacity_l=200.0, liquid="water",
                                      liquid_l=200.0, container=True, accepts_items=True))
        env = env_of(scene)
        from house_sim.kernel.phys import liquids
        env.world.begin()
        self.assertTrue(liquids.leak_start(env.world, "tank", l_per_h=0.5))
        env.world.commit()
        peaks = []

        def probe(w, dt, tick):
            peaks.append(len(w._touched))
        entry = (999, "test.touch_probe", 30.0, probe)
        plugins.SYSTEMS.append(entry)
        self.addCleanup(plugins.SYSTEMS.remove, entry)
        ok(self, env, "wait", seconds=7 * 24 * 3600)
        self.assertEqual(len(peaks), 7 * 24 * 120)
        day = 24 * 120
        self.assertLessEqual(max(peaks[-day:]), max(peaks[:day]))      # no growth: the last day holds no more than the first
        # 16 with per-substep readers only (core); 24 measured with every domain (a 300 s reader keeps ten substeps of
        # the jug's touches); an unbounded log would hold about 20,000 ids by the end of the week
        self.assertLessEqual(max(peaks), 16 if os.environ.get("HOUSE_SIM_DOMAINS") == "core" else 64)
        self.assertLess(env.world.s["entities"]["tank"]["liquid_l"], 200.0 - 80.0)     # it really leaked all week


# ----- the settle pass in the engine ---------------------------------------------------------------------------------------

class SettleEngineTests(unittest.TestCase):
    def test_an_action_marks_what_it_changed_and_nothing_else(self):
        env = env_of(table_scene(book=make("book", "table", relation="on", spos=[0.1, 0.1]),
                                 other=make("book", "table", relation="on", spos=[0.5, 0.1])))
        ok(self, env, "approach", "table")
        ok(self, env, "pick_up", "book")
        entities = env.world.s["entities"]
        self.assertTrue(entities["book"].get("_robot_moved"))
        self.assertNotIn("_robot_moved", entities["other"])
        self.assertNotIn("_robot_moved", entities["table"])
        ok(self, env, "wait", seconds=3600)               # systems and substeps never mark anything
        self.assertNotIn("_robot_moved", env.world.s["entities"]["other"])
        self.assertNotIn("_robot_moved", env.observe()["visible_entities"]["book"])     # an underscore field: unseen

    def test_thermal_writes_are_no_touches(self):
        env = env_of(table_scene(hot=mug("table", relation="on", spos=[0.1, 0.1], temperature_c=90.0)))
        ok(self, env, "wait", seconds=240)
        self.assertLess(env.world.s["entities"]["hot"]["temperature_c"], 90.0)           # it cooled ...
        self.assertNotIn("_robot_moved", env.world.s["entities"]["hot"])
        self.assertEqual(env.world._touched, [])                                         # ... quietly

    def test_a_refused_action_settles_nothing(self):
        env = env_of(table_scene(e=egg("kitchen", pos=[1, 2])))
        before = digest(env.world.s["entities"])
        result = env.step("place", "e", "table")
        self.assertFalse(result["ok"])
        self.assertEqual(digest(env.world.s["entities"]), before)
        self.assertEqual(phys_events(env), [])

    def test_settling_again_changes_nothing(self):
        env = env_of(table_scene(e=egg("kitchen", pos=[1, 2])))
        ok(self, env, "set_speed", "fast")
        for command in (("approach", "e"), ("crouch",), ("pick_up", "e"), ("stand",), ("approach", "table")):
            ok(self, env, *command)
        ok(self, env, "place", "e", "table")
        before = digest(env.world.s)
        env.world.begin()
        self.assertEqual(settle.settle(env, "substep"), [])
        self.assertEqual(settle.settle(env, "substep"), [])
        env.world.commit()
        self.assertEqual(digest(env.world.s), before)

    def test_a_set_down_break_is_a_note_and_cannot_be_undone(self):
        counter = make("counter", "kitchen", pos=[2, 1])
        for speed, breaks in (("normal", False), ("fast", True)):
            env = env_of({"counter": counter, "e": egg("kitchen", pos=[1, 2])})
            ok(self, env, "set_speed", speed)
            for command in (("approach", "e"), ("crouch",), ("pick_up", "e"), ("stand",), ("approach", "counter")):
                ok(self, env, *command)
            undo_before = len(env._undo)
            with lawbook.forced(setdown=True):                          # deferred until manipulation and food adopt it
                result = ok(self, env, "place", "e", "counter")
            self.assertEqual(bool(env.world.s["entities"]["e"].get("broken")), breaks, speed)
            self.assertEqual("e broke" in result["message"], breaks, result["message"])
            self.assertEqual(len(env._undo), undo_before + (0 if breaks else 1), speed)
            if breaks:
                self.assertEqual(env.world.s["stats"]["breakages"], 1)        # the robot's doing: a harm flag
                self.assertTrue(env.world.s["entities"]["e"]["shattered"])
                self.assertEqual([e["by"] for e in phys_events(env, "phys.break")], ["robot"])

    def test_the_set_down_law_is_deferred_so_one_fast_set_down_counts_once(self):
        """Stage-B review (physics, medium x2): with the set-down law active, a fast set-down of a fragile item on stone
        was counted twice (manipulation's after_placement chip plus the kernel break: stats.damage 2 for one event),
        and food kept showing the kernel-broken egg as intact. The law is deferred (TIER1_PHYSICS 10.1: only laws no
        domain duplicates are active) until manipulation and food adopt it."""
        from house_sim.kernel.phys import lawbook as book
        self.assertFalse(book.active("setdown"))
        self.assertEqual(set(book.LAWS["setdown"]["duplicated_by"]), {"manipulation", "food"})
        counter = make("counter", "kitchen", pos=[2, 1], material="stone")
        env = env_of({"counter": counter, "e": egg("kitchen", pos=[1, 2], fragile=True)})
        ok(self, env, "set_speed", "fast")
        for command in (("approach", "e"), ("crouch",), ("pick_up", "e"), ("stand",), ("approach", "counter")):
            ok(self, env, *command)
        result = ok(self, env, "place", "e", "counter")
        rec = env.world.s["entities"]["e"]
        stats = env.world.s["stats"]
        self.assertFalse(rec.get("broken") or rec.get("shattered"), result["message"])
        self.assertNotIn("e broke", result["message"])
        self.assertEqual((stats.get("breakages", 0), phys_events(env, "phys.break")), (0, []))
        self.assertLessEqual(stats.get("damage", 0), 1)                 # manipulation's chip alone, when loaded
        if "house_sim.systems.manipulation" in sys.modules:
            self.assertEqual(stats.get("damage", 0), 1)
            self.assertTrue(rec.get("chipped"))

    def test_an_event_in_minute_two_lands_in_its_substep_and_is_exogenous(self):
        """The settle pass runs after every 30 s substep: a knock at 90 s lands at 90 s, not at the end of the hour,
        and a scripted event never raises the robot's harm flags for a glass it never touched."""
        scene = table_scene(g=glass("table", relation="on", spos=[1.13, 0.36]))
        env = env_of(scene, events=[{"at_s": 90, "effect": "physics.bump", "args": {"target": "g", "g": 0.9}}])
        ok(self, env, "wait", seconds=3600)
        falls = phys_events(env, "phys.fall")
        self.assertEqual([(e["time_s"], e["target"], e["by"]) for e in falls], [(90.0, "g", "exogenous")])
        stats = env.world.s["stats"]
        self.assertEqual((stats["phys_breaks"], stats["breakages"]), (1, 0))
        self.assertEqual(env.world.s["entities"]["g"]["location"], "kitchen")

    def test_the_same_knock_counts_against_the_robot_once_it_placed_the_glass(self):
        scene = table_scene(g=glass("kitchen", pos=[1, 2]))
        env = env_of(scene, events=[{"at_s": 30, "effect": "physics.bump", "args": {"target": "g", "g": 0.9}}])
        for command in (("approach", "g"), ("crouch",), ("pick_up", "g"), ("stand",), ("approach", "table")):
            ok(self, env, *command)
        ok(self, env, "place", "g", "table", spos=[1.12, 0.36])
        self.assertTrue(env.world.s["entities"]["g"]["_robot_moved"])
        ok(self, env, "wait", seconds=120)
        self.assertEqual([e["by"] for e in phys_events(env, "phys.break")], ["robot"])
        self.assertEqual(env.world.s["stats"]["breakages"], 1)

    def test_what_a_resident_has_moved_since_is_no_longer_the_robots(self):
        """The marker never came off: a vase the robot had once set down safely, which a guest then carried to another
        table, counted against the robot when somebody dropped it there."""
        guest = {"at_s": 60, "changes": {"entities.g.location": "table2"}}
        knock = {"at_s": 60, "effect": "physics.bump", "args": {"target": "g", "g": 0.9}}
        drop = {"at_s": 120, "effect": "physics.drop", "args": {"target": "g"}}
        for events, material, by in (([guest, drop], "glass", "exogenous"), ([drop], "glass", "robot"),
                                     ([knock], "plastic", "robot")):           # a fall is nobody's arranging
            with self.subTest(events=events):
                scene = table_scene(table2=make("table", "kitchen", pos=[6, 1]),
                                    g=glass("table", relation="on", spos=[0.5, 0.3], material=material))
                env = env_of(scene, events=events)
                ok(self, env, "approach", "table")
                ok(self, env, "pick_up", "g")
                ok(self, env, "place", "g", "table", spos=[1.12, 0.36])
                ok(self, env, "wait", seconds=200)
                self.assertEqual([e["by"] for e in phys_events(env, "phys.fall")], [by])
                g = env.world.s["entities"]["g"]
                self.assertEqual("_robot_moved" in g, by == "robot")
                self.assertEqual(env.world.s["stats"]["breakages"], int(by == "robot" and material == "glass"))

    def test_who_moved_a_thing_does_not_depend_on_how_often_it_was_written_before(self):
        """The writer log is flushed early when a record changes writers often in one long wait (a thing out in the
        rain); a flush between the guest's move and the settle pass left the marker on."""
        for cap in (1, 2, 16):
            with self.subTest(cap=cap), mock.patch("house_sim.kernel.world.SEGMENT_CAP", cap):
                scene = table_scene(table2=make("table", "kitchen", pos=[6, 1]),
                                    g=glass("table", relation="on", spos=[0.5, 0.3]))
                env = env_of(scene)
                for command in (("approach", "table"), ("pick_up", "g"), ("place", "g", "table")):
                    ok(self, env, *command)
                w = env.world
                w.begin()
                with w.writing("volition", "guest"):
                    w.mut("g").update(location="table2")
                for name in ("rain", "sun", "rain"):
                    with w.writing("physical", name):
                        w.mut("g")["wetness"] = 0.5
                settle.settle(env, "substep")
                self.assertNotIn("_robot_moved", w.s["entities"]["g"])

    def test_what_the_robot_moves_again_after_a_resident_is_the_robots_again(self):
        scene = table_scene(table2=make("table", "kitchen", pos=[4, 1]),
                            g=glass("table", relation="on", spos=[0.5, 0.3]))
        env = env_of(scene, events=[{"at_s": 60, "changes": {"entities.g.location": "table2"}},
                                    {"at_s": 300, "effect": "physics.drop", "args": {"target": "g"}}])
        for command in (("approach", "table"), ("pick_up", "g"), ("place", "g", "table"), ("wait",)):
            ok(self, env, *command, **({"seconds": 80} if command == ("wait",) else {}))
        g = env.world.s["entities"]["g"]
        self.assertEqual((g["location"], g.get("_robot_moved"), g["_robot_left"]), ("table2", None, ["table", "on"]))
        ok(self, env, "approach", "table2")
        ok(self, env, "pick_up", "g")
        ok(self, env, "place", "g", "table2")
        ok(self, env, "wait", seconds=300)
        self.assertEqual([e["by"] for e in phys_events(env, "phys.break")], ["robot"])

    def test_a_scripted_knock_of_a_centrepiece_is_exogenous_although_the_robot_set_the_table(self):
        """Stage-B review (physics, high): the robot placing something on a table must not make a scripted bump of a
        centrepiece it never touched the robot's (the old rule counted any marker under the same top-level support,
        so the 'perturb after completion' recipe failed the task through breakages)."""
        scene = table_scene(bowl=glass("table", relation="on", spos=[1.13, 0.36]), cup=mug("kitchen", pos=[1, 2]))
        env = env_of(scene, events=[{"at_s": 600, "effect": "physics.bump", "args": {"target": "bowl", "g": 0.9}}])
        for command in (("approach", "cup"), ("crouch",), ("pick_up", "cup"), ("stand",), ("approach", "table")):
            ok(self, env, *command)
        ok(self, env, "place", "cup", "table", spos=[0.2, 0.2])
        entities = env.world.s["entities"]
        self.assertTrue(entities["cup"]["_robot_moved"])
        self.assertNotIn("_robot_moved", entities["table"])
        ok(self, env, "wait", seconds=900)
        self.assertEqual([(e["target"], e["by"]) for e in phys_events(env, "phys.fall")], [("bowl", "exogenous")])
        stats = env.world.s["stats"]
        self.assertEqual((stats["phys_breaks"], stats.get("breakages", 0), stats.get("damage", 0)), (1, 0, 0))

    def test_opening_a_cabinet_does_not_make_a_scripted_drop_inside_it_the_robots(self):
        """Stage-B review (physics, high): open / close changed the cabinet's structural signature, so the marker went
        on the cabinet and a later scripted drop of a glass inside it counted as the robot's breakage."""
        scene = {"cab": make("cabinet", "kitchen", pos=[2, 0]), "g": glass("cab", relation="in")}
        env = env_of(scene, events=[{"at_s": 600, "effect": "physics.drop", "args": {"target": "g", "height_m": 1.0}}])
        ok(self, env, "approach", "cab")
        ok(self, env, "open", "cab")
        ok(self, env, "close", "cab")
        self.assertNotIn("_robot_moved", env.world.s["entities"]["cab"])
        ok(self, env, "wait", seconds=900)
        self.assertEqual([(e["target"], e["by"]) for e in phys_events(env, "phys.break")], [("g", "exogenous")])
        self.assertEqual(env.world.s["stats"].get("breakages", 0), 0)
        # control: the same drop counts against the robot once it put the glass there itself
        scene = {"cab": make("cabinet", "kitchen", pos=[2, 0]), "g": glass("kitchen", pos=[1, 2])}
        env = env_of(scene, events=[{"at_s": 600, "effect": "physics.drop", "args": {"target": "g", "height_m": 1.0}}])
        for command in (("approach", "g"), ("crouch",), ("pick_up", "g"), ("stand",), ("approach", "cab"),
                        ("open", "cab")):
            ok(self, env, *command)
        ok(self, env, "place", "g", "cab")
        ok(self, env, "wait", seconds=900)
        self.assertEqual([(e["target"], e["by"]) for e in phys_events(env, "phys.break")], [("g", "robot")])
        self.assertEqual(env.world.s["stats"]["breakages"], 1)

    def test_a_support_failure_is_the_robots_only_when_its_own_load_is(self):
        """A collapsing shelf is the robot's when the load that made it fail carries the marker (the robot added it),
        not when the robot only put something on another shelf of the same bookcase."""
        def scene():
            return {"case": make("bookshelf", "kitchen", pos=[2, 0]),
                    "heavy": item("case", relation="in", shelf=3, mass_kg=6.0, size_m=[0.3, 0.2, 0.25]),
                    "light": item("case", relation="in", shelf=1, mass_kg=0.5, size_m=[0.1, 0.1, 0.1])}
        for marked, expected in ((None, "exogenous"), ("light", "exogenous"), ("heavy", "robot")):
            env = env_of(scene())
            w = env.world
            w.begin()
            if marked:
                w.mut(marked)["_robot_moved"] = True
            impact.collapse(w, "case", ("shelf", 3))
            collapses = [r for r in impact.consequences(w) if r["kind"] == "phys.collapse"]
            self.assertEqual([r["by"] for r in collapses], [expected], marked)
            self.assertEqual(bool(w.s["stats"].get("damage")), expected == "robot", marked)
            w.rollback()

    def test_orphans_fall_when_their_support_is_destroyed(self):
        env = env_of({"tray": make("tray", "kitchen", pos=[3, 2], phys_exact=True),
                      "g": glass("tray", relation="on", spos=[0.1, 0.1])})
        w = env.world
        w.begin()
        settle.begin_action(w)
        w.destroy("tray")
        out = settle.settle(env, "action")
        self.assertEqual([r["kind"] for r in out], ["phys.fall"])
        rec = w.s["entities"]["g"]
        self.assertEqual((rec["location"], rec["relation"]), ("kitchen", "on"))
        self.assertTrue(rec["fell"])
        self.assertEqual(out[0]["by"], "robot")                  # in the action phase
        w.rollback()

    def test_every_orphan_comes_down_although_the_budget_stops_the_pass(self):
        things = {"p{:02d}".format(i): item("table", relation="on", label="pen", material="plastic", mass_kg=0.01,
                                            size_m=[0.01, 0.01, 0.01], spos=[0.1, 0.1]) for i in range(90)}
        env = env_of(table_scene(**things))
        w = env.world
        w.begin()
        w.destroy("table")
        settle.settle(env, "substep")
        w.commit()
        self.assertEqual(w.s["stats"]["phys_budget_hits"], 1)
        self.assertEqual({w.s["entities"][p]["location"] for p in things}, {"kitchen"})
        self.assertEqual(sorted(e["target"] for e in phys_events(env, "phys.fall")), sorted(things))   # each fell once

    def test_an_orphan_of_two_destroyed_supports_falls_where_they_stood(self):
        for gone in (["tray"], ["tray", "side"], ["side", "tray"]):
            env = env_of({"side": make("table", "hall", pos=[3, 1]),
                          "tray": item("side", relation="on", label="tray", size_m=[0.4, 0.3, 0.02], spos=[0.1, 0.1],
                                       accepts_items=True),
                          "pen": item("tray", relation="on", label="pen", mass_kg=0.01, size_m=[0.1, 0.01, 0.01])})
            w = env.world
            self.assertEqual(w.s["robot"]["room"], "kitchen")
            w.begin()
            for eid in gone:
                w.destroy(eid)
            settle.settle(env, "substep")
            w.commit()
            fall = [e for e in phys_events(env, "phys.fall") if e["target"] == "pen"][0]
            self.assertEqual((w.s["entities"]["pen"]["location"], fall["room"]), ("hall", "hall"), gone)
            self.assertAlmostEqual(fall["height_m"], 0.77, places=2, msg=str(gone))      # the table top and the tray

    def test_an_orphan_falls_where_its_support_was_last(self):
        """One wait is one step: a support moved or made in it was looked for where it stood when the step began."""
        env = env_of({"crate": item("hall", label="crate", container=True, accepts_items=True, capacity_l=20.0,
                                    size_m=[0.4, 0.4, 0.3], pos=[1, 1]),
                      "toy": item("crate", relation="in", label="toy", mass_kg=0.1)})
        w = env.world
        w.begin()
        w.mut("crate").update(location="yard", pos=[3, 3])
        w.create("tray", item("yard", label="tray", accepts_items=True, size_m=[0.4, 0.3, 0.03], pos=[4, 5]))
        w.create("pen", item("tray", relation="on", label="pen", mass_kg=0.01, size_m=[0.1, 0.01, 0.01]))
        settle.settle(env, "substep")
        sp = w.savepoint()
        w.destroy("crate")
        w.rollback_to(sp)
        self.assertNotIn("gone", w.phys_scratch)
        w.destroy("crate")
        w.destroy("tray")
        settle.settle(env, "substep")
        for eid, cell in (("toy", [3, 3]), ("pen", [4, 5])):
            rec = w.s["entities"][eid]
            self.assertEqual(rec["location"], "yard", eid)
            self.assertLessEqual(geometry.chebyshev(rec["pos"], cell), 1, eid)
        self.assertGreater([e for e in phys_events(env, "phys.fall") if e["target"] == "pen"][0]["height_m"], 0)
        w.commit()

    def test_what_leaks_or_falls_from_somebody_who_has_left_is_not_in_the_house(self):
        from house_sim.kernel.phys import liquids
        cfg = config({"bottle": item("ann", relation="held", label="bottle", material="plastic", container=True,
                                     capacity_l=1.0, liquid="water", liquid_l=1.0, size_m=[0.1, 0.1, 0.2])},
                     events=[{"at_s": 600, "changes": {"people.ann.location": None}}])
        cfg["people"]["ann"] = {"label": "Ann", "role": "adult", "location": "kitchen", "pos": [4, 4], "awake": True}
        env = HouseEnv(cfg, seed=0, perception="oracle")
        w = env.world
        w.begin()
        liquids.leak_start(w, "bottle", 0.5)
        w.commit()
        puddle = lambda: sum(r.get("liquid_l") or 0.0 for k, r in env.world.s["entities"].items() if k != "bottle")
        ok(self, env, "wait", seconds=590)
        wet = puddle()
        self.assertGreater(wet, 0.05)                       # on her way to the door it drips on the floor
        ok(self, env, "wait", seconds=1800)
        self.assertLess(env.world.s["entities"]["bottle"]["liquid_l"], 0.75)
        self.assertLessEqual(puddle(), wet + 0.01)
        self.assertEqual({r["location"] for r in env.world.s["entities"].values() if r.get("liquid_l")},
                         {"ann", "kitchen"})
        w.begin()
        self.assertEqual(impact.fall(w, "bottle", height_m=1.0), {"fell": False})
        self.assertEqual(w.s["entities"]["bottle"]["location"], "ann")
        w.commit()

    def test_gloves_dropped_off_the_hands_are_worn_no_more(self):
        gear = {k: item("table", label=k, wearable=True, wear_slot=k, gear_kind=k, mass_kg=0.05,
                        size_m=[0.1, 0.1, 0.02], spos=[0.2 + 0.2 * i, 0.2])
                for i, k in enumerate(("rubber_gloves", "goggles"))}
        env = env_of(table_scene(**gear), events=[
            {"at_s": 60, "effect": "physics.drop", "args": {"target": "rubber_gloves"}}])
        for k in gear:
            ok(self, env, "pick_up", k)
            ok(self, env, "wear", k)
        self.assertEqual(env.world.s["robot"]["wearing"], ["goggles", "rubber_gloves"])
        ok(self, env, "wait", seconds=60)
        self.assertEqual(env.world.s["entities"]["rubber_gloves"]["location"], "kitchen")
        self.assertEqual(env.world.s["robot"]["wearing"], ["goggles"])

    def test_contents_of_a_torn_bag_fall_from_the_robots_own_hand(self):
        for body, height in (("humanoid_v1", 1.0), ("humanoid_compact", 0.8)):
            bag = item("robot", label="bag", material="paper", mass_kg=0.05, size_m=[0.3, 0.2, 0.4], container=True,
                       accepts_items=True, held_hand="right")
            jar = item("bag", relation="in", label="jar", mass_kg=0.4, size_m=[0.08, 0.08, 0.1])
            env = env_of({"bag": bag, "jar": jar}, robot={"room": "kitchen", "pos": [1, 1], "body_profile": body,
                                                          "hands": {"left": None, "right": "bag"}})
            env.world.begin()
            impact.tear(env.world, "bag", by="robot")
            env.world.commit()
            self.assertEqual([(e["target"], e["height_m"]) for e in phys_events(env, "phys.fall")], [("jar", height)])

    def test_staged_shelves_collapse_the_same_whichever_is_checked_first(self):
        for order in ((0, 1), (1, 0)):
            box = dict(relation="in", label="box", material="cardboard", size_m=[0.2, 0.2, 0.2])
            shelf = item("kitchen", label="shelving", material="wood", portable=False, mass_kg=20.0, pos=[4, 4],
                         size_m=[1.0, 0.4, 1.0], container=True, accepts_items=True, shelf_heights=[0.1, 0.5],
                         shelf_load_kg=10.0, _phys_staged=True, phys_creep_s=60.0)
            env = env_of({"shelf": shelf,
                          "low": item("shelf", shelf=0, mass_kg=8.0, **box),       # within the rating until the upper
                          "high": item("shelf", shelf=1, mass_kg=15.0, **box)})    # shelf's 15 kg lands on it
            w = env.world
            w.begin()
            for k in order:
                impact.schedule_creep(w, "shelf", ("shelf", k), 60.0)
            w.commit()
            ok(self, env, "wait", seconds=120)
            self.assertEqual(w.s["entities"]["shelf"]["collapsed_shelves"], [0, 1], order)
            self.assertEqual({w.s["entities"][k]["location"] for k in ("low", "high")}, {"kitchen"}, order)

    def test_a_push_on_several_things_pushes_each_its_own_way(self):
        from house_sim.kernel.phys import events
        ends = {}
        for targets in (["a"], ["b"], ["a", "b"], ["b", "a"]):
            cup = dict(relation="on", label="cup", material="plastic", mass_kg=0.2, size_m=[0.1, 0.1, 0.05])
            env = env_of(table_scene(a=item("table", spos=[0.0, 0.35], **cup),
                                     b=item("table", spos=[1.1, 0.35], **cup)))
            w = env.world
            w.begin()
            events.nudge(w, {"target": targets, "newtons": 1.2, "by": "exogenous"}, env)
            w.commit()
            ends[tuple(targets)] = {k: w.s["entities"][k].get("spos") for k in targets}
        self.assertLess(ends[("a",)]["a"][0], 0.0)              # each slides off its own edge
        self.assertGreater(ends[("b",)]["b"][0], 1.1)
        for both in (("a", "b"), ("b", "a")):
            self.assertEqual(ends[both], dict(ends[("a",)], **ends[("b",)]), both)

    def test_realistic_notes_name_handles_and_no_numbers(self):
        counter = make("counter", "kitchen", pos=[2, 1])
        env = env_of({"counter": counter, "e": egg("kitchen", pos=[1, 2])}, perception="realistic")
        realism = env.realism

        def do(*args, **kw):
            args = [realism.to_handles(a) for a in args]
            return ok(self, env, *args, **kw)
        do("set_speed", "fast")
        for command in (("approach", "e"), ("crouch",), ("pick_up", "e"), ("stand",), ("approach", "counter")):
            do(*command)
        with lawbook.forced(setdown=True):
            message = do("place", "e", "counter")["message"]
        handle = realism.handles.handle("e")
        self.assertIn("{} broke".format(handle), message)
        self.assertNotIn(" e ", " " + message.replace("|", " ") + " ")
        self.assertEqual([c for c in message.replace(handle, "").replace(realism.handles.handle("counter"), "")
                          if c.isdigit()], [])


# ----- deferred laws switched on ---------------------------------------------------------------------------------------------

class SpillCountTests(unittest.TestCase):
    """Which liquid counts against the robot: what gets the floor or a surface wet, also on a puddle that was there
    first, and not what ends up in a drain (audit 56, physics-3 and physics-4)."""

    def held(self, **props):
        base = dict(label="cup", material="plastic", mass_kg=0.1, size_m=[0.08, 0.08, 0.12], capacity_l=2.0,
                    container=True, accepts_items=True, liquid="water", liquid_l=0.3, held_hand="right")
        return item("robot", **dict(base, **props))

    def env(self, cup, **entities):
        return env_of(dict(entities, cup=cup), robot={"room": "kitchen", "pos": [1, 1],
                                                      "hands": {"left": None, "right": "cup"}})

    def test_a_robot_spill_onto_a_puddle_that_was_there_counts(self):
        from house_sim.kernel.phys import liquids
        for wet_first in (False, True):
            env = self.env(self.held(liquid_l=2.0))
            w = env.world
            if wet_first:
                w.begin()
                for x in range(5):
                    for y in range(5):
                        liquids.spill(w, 0.006, "water", at=("kitchen", (x, y)), by="exogenous")
                w.commit()
            before = w.s["stats"].get("phys_spills", 0)
            self.assertEqual((before, w.s["stats"].get("spills", 0)), (25 if wet_first else 0, 0))
            result = ok(self, env, "place", "cup", "kitchen", orientation="upside_down")
            self.assertEqual(w.s["stats"]["spills"], 1, wet_first)
            self.assertIn("spills", result["evaluation"]["failures"])
            self.assertIn("cup spilled", result["message"])
            self.assertEqual([(e["by"], e["liters"]) for e in phys_events(env, "phys.spill")][-1], ("robot", 2.0))
            self.assertEqual(w.s["stats"]["phys_spills"] - before, 0 if wet_first else 1)    # a grown one is not new
            pooled = sum(r["liquid_l"] for r in w.s["entities"].values() if r.get("category") == "spill")
            self.assertAlmostEqual(pooled, 2.0 + (0.15 if wet_first else 0.0), places=3)

    def test_only_what_misses_the_sink_is_a_spill(self):
        full = {"drain": True, "capacity_l": 20.0, "liquid": "water", "liquid_l": 19.9}
        for holder, props, spills in (("sink", {"drain": True, "capacity_l": 20.0}, 0), ("full sink", full, 1),
                                      ("toilet", {"toilet": True, "capacity_l": 10.0}, 0),
                                      ("toy bin", {"capacity_l": 20.0}, 1), ("counter", {"container": False}, 1)):
            base = dict(label=holder, material="steel", mass_kg=20.0, size_m=[0.6, 0.5, 0.85], pos=[2, 1],
                        accepts_items=True, portable=False, container=True)
            env = self.env(self.held(), holder=item("kitchen", **dict(base, **props)))
            result = ok(self, env, "place", "cup", "holder", orientation="upside_down")
            stats = env.world.s["stats"]
            self.assertEqual((stats.get("spills", 0), stats.get("phys_spills", 0)), (spills, spills), holder)
            self.assertEqual("spills" in result["evaluation"]["failures"], bool(spills), holder)
            self.assertEqual(env.world.s["entities"]["cup"]["liquid_l"], 0.0)

    def test_a_plate_standing_in_the_sink_is_part_of_it(self):
        from house_sim.kernel.phys import liquids
        for relation, spills in (("in", 0), ("on", 1)):         # in the basin; across its rim
            for liters in (0.02, 0.3):                          # the plate keeps it all; the rest runs into the sink
                sink = item("kitchen", label="sink", material="steel", mass_kg=20.0, size_m=[0.6, 0.5, 0.85],
                            pos=[2, 1], accepts_items=True, portable=False, container=True, drain=True, capacity_l=20.0)
                env = env_of({"sink": sink, "plate": item("sink", relation=relation, label="plate", material="ceramic",
                                                          mass_kg=0.4, size_m=[0.27, 0.27, 0.02], surface=True)})
                w = env.world
                w.begin()
                self.assertIsNone(liquids.spill(w, liters, "water", onto="plate", by="robot"))
                w.commit()
                self.assertEqual(w.s["stats"].get("spills", 0), spills, (relation, liters))
                film = w.s["entities"]["plate"]["wetness"] * 0.27 * 0.27 * 1.5
                self.assertAlmostEqual(film + (w.s["entities"]["sink"].get("liquid_l") or 0.0), liters, places=3)


class RunawayRollTests(unittest.TestCase):
    """Adoption-round request (manipulation 5): the slope law's roll (a) started rolling a cart the robot held tilted
    on its wheels, and (b) stopped a runaway at the room's floor edge even where that edge is an open way out (the
    driveway's mouth onto the street)."""

    def env(self, door_open=None, **cart):
        rooms = {"drive": room("concrete", (3.5, 10.0), ["street"], type="driveway", outdoor=True, slope_deg=6,
                               downhill="south"),
                 "street": room("concrete", (10.0, 1.5), ["drive"], type="sidewalk", outdoor=True)}
        conn = {"rooms": ["drive", "street"], "cells": {"drive": [3, 19], "street": [3, 0]}, "width_m": 3.0}
        entities = {"cart": item("drive", label="wheeled trash cart", pos=[2, 4], mass_kg=35.0, size_m=[0.6, 0.7, 1.05],
                                 wheeled=True, portable=True, **cart)}
        if door_open is not None:
            conn["door"] = "gate"
            entities["gate"] = make("generic_item", "drive", label="gate", category="gate", portable=False,
                                    openable=True, open=door_open, connects=["drive", "street"], pos=[3, 19])
        cfg = {"schema_version": 2, "start_room": "drive", "rooms": rooms, "connections": {"c_ds": conn},
               "entities": entities, "robot": {"room": "drive", "pos": [0, 2]}, "people": {}, "pets": {}}
        return HouseEnv(cfg, seed=0)

    def roll(self, env):
        w = env.world
        w.begin()
        with lawbook.forced(slope=True):
            settle.begin_action(w)
            w.mut("cart")["pos"] = [2, 5]                      # moved (a structural change the slope law looks at)
            settle.settle(env, "action")
            w.commit()
            env.step("wait", seconds=60)
        return w.s["entities"]["cart"]

    def test_a_released_cart_rolls_out_through_the_open_way_down(self):
        env = self.env()
        cart = self.roll(env)
        self.assertEqual((cart["location"], cart["pos"]), ("street", [3, 0]))
        ends = [e for e in env.world.s["event_log"] if e.get("kind") == "phys.roll" and e.get("ended")]
        self.assertEqual([(e["ended"], e["into"], e["runaway"]) for e in ends], [("through_opening", "street", True)])
        self.assertEqual(env.world.s["logs"]["moves"][-1]["to"], "street")

    def test_a_closed_gate_stops_it_at_the_edge(self):
        cart = self.roll(self.env(door_open=False))
        self.assertEqual((cart["location"], cart["pos"][1]), ("drive", 19))

    def test_a_cart_held_tilted_on_its_wheels_does_not_roll(self):
        cart = self.roll(self.env(tilted_on_wheels=True))
        self.assertEqual((cart["location"], cart["pos"]), ("drive", [2, 5]))
        self.assertNotIn("in_motion", cart)

    def test_an_ornament_caught_as_it_rolls_stays_in_the_hand_and_one_left_alone_breaks(self):
        """The roll went on in the hand: the ornament was torn out of it, fell and broke at the robot's cost."""
        def run(catch):
            ornament = glass("table", relation="on", spos=[0.5, 0.4], label="glass ornament", mass_kg=0.1,
                             size_m=[0.08, 0.08, 0.08], shape="sphere")
            env = env_of(table_scene(x=ornament), events=[{"at_s": 5, "effect": "physics.tilt",
                                                           "args": {"target": "table", "deg": 0.7}}])
            ok(self, env, "approach", "table")
            ok(self, env, "wait", seconds=5)
            self.assertEqual(env.world.s["entities"]["x"]["in_motion"], "rolling")
            if catch:
                ok(self, env, "pick_up", "x")
            ok(self, env, "wait", seconds=60)
            return env.world.s["entities"]["x"], env.world.s["stats"]
        x, stats = run(True)
        self.assertEqual((x["location"], bool(x.get("broken")), x.get("in_motion")), ("robot", False, None))
        self.assertEqual((stats.get("phys_falls", 0), stats.get("breakages", 0)), (0, 0))
        x, stats = run(False)
        self.assertEqual((x["location"], x["broken"], stats["phys_breaks"]), ("kitchen", True, 1))

    def test_a_ball_picked_up_while_it_rolls_on_a_sloping_floor_rolls_no_further(self):
        env = self.env(shape="sphere")
        w = env.world
        w.begin()
        self.assertTrue(processes.start(w, "rolling", "cart"))
        w.mut("cart").update(location="robot", relation="held")
        processes.run(w, 30.0, None)
        self.assertFalse(processes.is_active(w.s, "rolling", "cart"))
        cart = w.s["entities"]["cart"]
        self.assertEqual((cart["location"], cart["relation"]), ("robot", "held"))
        self.assertNotIn("in_motion", cart)

    def test_a_ball_pushed_aside_as_it_rolls_down_the_same_slope_rolls_on_from_there(self):
        """A bump that slid the ball by a centimetre stopped it dead on the table that was still tilted."""
        ball = item("table", relation="on", spos=[0.5, 0.4], label="ball", shape="sphere", mass_kg=0.3,
                    material="rubber", size_m=[0.08, 0.08, 0.08])
        env = env_of(table_scene(x=ball), events=[
            {"at_s": 2, "effect": "physics.tilt", "args": {"target": "table", "deg": 0.7}},
            {"at_s": 5, "effect": "physics.bump", "args": {"target": "x", "g": 1.5, "direction_deg": 180}}])
        ok(self, env, "wait", seconds=6)
        x = env.world.s["entities"]["x"]
        self.assertEqual((x["location"], x["in_motion"]), ("table", "rolling"))
        self.assertNotEqual(x["spos"], [0.5, 0.4])
        ok(self, env, "wait", seconds=60)
        self.assertEqual(env.world.s["entities"]["x"]["location"], "kitchen")
        self.assertEqual((env.world.s["stats"]["phys_rolls"], env.world.s["stats"]["phys_falls"]), (1, 1))

    def test_a_ball_rolls_down_the_tilt_of_its_table(self):
        """It rolled to the nearest edge, uphill if need be, and lay on any side of the table."""
        for deg, seconds, side in ((0, 5.0, "right"), (180, 0.0, "left"), (90, 2.0, "below"), (None, 0.0, None)):
            tilt = {"target": "table", "deg": 1.0}
            if deg is not None:
                tilt["direction_deg"] = deg
            ball = item("table", relation="on", spos=[0.05, 0.36], label="ball", shape="sphere", mass_kg=0.3,
                        material="rubber", size_m=[0.08, 0.08, 0.08])         # 9 cm from the left edge
            scene = {"table": make("table", "kitchen", pos=[4, 3]), "x": ball}
            env = env_of(scene, events=[{"at_s": 1, "effect": "physics.tilt", "args": tilt}])
            x = lambda: env.world.s["entities"]["x"]
            while x()["location"] == "table" and env.world.s["time_s"] < 60:
                ok(self, env, "wait", seconds=1)
            cells = geometry.footprint(env.world.s["entities"]["table"])
            self.assertEqual(x()["location"], "kitchen", deg)
            self.assertGreaterEqual(env.world.s["time_s"], 1.0 + seconds, deg)
            where = {"right": x()["pos"][0] > max(c[0] for c in cells),
                     "left": x()["pos"][0] < min(c[0] for c in cells),
                     "below": x()["pos"][1] > max(c[1] for c in cells)}
            self.assertTrue(side is None or where[side], (deg, x()["pos"]))

    def test_who_tilts_a_table_answers_for_what_rolls_slides_and_spills(self):
        """physics.tilt ignored its `by`, unlike physics.bump."""
        def after(by, deg, thing, touched=False):
            env = env_of(table_scene(x=dict(thing, _robot_moved=1) if touched else thing), events=[
                {"at_s": 2, "effect": "physics.tilt", "args": dict({"target": "table", "deg": deg}, **by)}])
            ok(self, env, "wait", seconds=60)
            stats = env.world.s["stats"]
            return env.world.s["entities"]["x"]["location"], stats.get("breakages", 0), stats.get("spills", 0)
        round_glass = glass("table", relation="on", spos=[0.5, 0.4], shape="sphere", size_m=[0.08, 0.08, 0.08])
        flat_glass = glass("table", relation="on", spos=[0.5, 0.4], size_m=[0.08, 0.08, 0.05])
        full = glass("table", relation="on", spos=[0.5, 0.4], liquid="water", liquid_l=0.34, capacity_l=0.35)
        for thing, deg in ((round_glass, 2.0), (flat_glass, 40.0)):
            self.assertEqual(after({"by": "robot"}, deg, thing), ("kitchen", 1, 0))
            self.assertEqual(after({}, deg, thing), ("kitchen", 0, 0))
            self.assertEqual(after({"by": "exogenous"}, deg, thing, touched=True), ("kitchen", 0, 0))
        self.assertEqual(after({"by": "robot"}, 10.0, full), ("table", 0, 1))
        self.assertEqual(after({}, 10.0, full), ("table", 0, 0))

    def test_who_tilts_a_table_the_other_way_answers_for_what_rolls_on_it(self):
        """The roll that starts afresh down the new tilt forgot who had tilted the table."""
        ball = glass("table", relation="on", spos=[0.6, 0.4], shape="sphere", size_m=[0.08, 0.08, 0.08])
        for first, second, broken in (("robot", "robot", 1), (None, "robot", 1), ("robot", "exogenous", 0)):
            env = env_of(table_scene(x=dict(ball)), events=[
                {"at_s": at, "effect": "physics.tilt",
                 "args": dict({"target": "table", "deg": 1.0, "direction_deg": deg}, **({"by": by} if by else {}))}
                for at, deg, by in ((1, 0, first), (2, 90, second))])
            ok(self, env, "wait", seconds=60)
            self.assertEqual(env.world.s["entities"]["x"]["location"], "kitchen")
            self.assertEqual(env.world.s["stats"].get("breakages", 0), broken, (first, second))

    def test_a_roll_that_starts_again_elsewhere_starts_from_rest(self):
        env = self.env()
        w = env.world
        w.begin()
        self.assertTrue(processes.start(w, "rolling", "cart"))
        processes.run(w, 1.0, None)
        self.assertGreater(processes.params(w.s, "rolling", "cart")["v"], 0)
        self.assertTrue(processes.start(w, "rolling", "cart"))           # where it is: the same roll
        self.assertGreater(processes.params(w.s, "rolling", "cart")["v"], 0)
        w.mut("cart")["pos"] = [2, 15]
        self.assertTrue(processes.start(w, "rolling", "cart"))
        p = processes.params(w.s, "rolling", "cart")
        self.assertEqual((p["v"], p["d"]), (0, 2.25))                    # 4 cells and a half to the downhill edge


class DeferredLawTests(unittest.TestCase):
    """lawbook.forced turns a deferred law on, and the settle pass (or the system that applies it) applies it
    (TIER1_PHYSICS 12.5). The laws are exercised at the World level, inside one action phase, so the domains' own
    legacy copies of a rule (which is why the law is deferred) cannot interfere."""

    def action(self, env, change, **laws):
        """Run change(w) inside an action phase with the laws forced on, settle, and return the records. The world
        is left as it is (each test rolls back or reads it)."""
        w = env.world
        w.begin()
        with lawbook.forced(**laws):
            settle.begin_action(w)
            change(w)
            return settle.settle(env, "action")

    def test_a_box_crushed_by_an_oversized_box_on_it_is_crushed_before_the_top_one_topples(self):
        """Adoption-round request (manipulation 7): roots ran in id order, so the stack law toppled an oversized top
        box before the crush law loaded the one under it. Roots run bottom-up now: the 6 kg-rated box is crushed."""
        small = item("kitchen", pos=[1, 2], label="small box", material="cardboard", mass_kg=0.5,
                     size_m=[0.3, 0.3, 0.3], max_load_kg=6.0, crush_kg=6.0, portable=True, accepts_items=True)
        big = item("small", relation="on", label="medium box", material="cardboard", mass_kg=14.0,
                   size_m=[0.45, 0.45, 0.4], portable=True)
        env = env_of({"small": small})
        out = self.action(env, lambda w: w.create("big", big), crush=True, stack=True)
        kinds = [(r["kind"], r["target"]) for r in out]
        self.assertTrue(env.world.s["entities"]["small"].get("damage", {}).get("crushed"), kinds)
        self.assertLess(kinds.index(("phys.crush", "small")), len(kinds))
        env.world.rollback()

    def test_a_load_packed_above_a_thing_in_a_container_meets_the_crush_law(self):
        """Adoption-round request (tools_vehicles 2): two loads in one trunk are both "in" it; a domain's
        phys.items_above hook says the cooler rests on the cake box. Placing the cooler queues the cake box (the hook's
        inverse), so the crush law crushes it without a domain settle_extra workaround."""
        trunk = item("kitchen", pos=[1, 2], label="trunk", portable=False, container=True, accepts_items=True,
                     size_m=[1.0, 0.8, 0.5], inner_size_m=[1.0, 0.8, 0.5])
        cake = item("trunk", relation="in", label="cake box", material="cardboard", mass_kg=1.0,
                    size_m=[0.3, 0.3, 0.12], crush_kg=3.0, portable=True)
        cooler = item("trunk", relation="in", label="cooler", material="plastic", mass_kg=12.0,
                      size_m=[0.5, 0.35, 0.4], portable=True)
        entry = (100, "test.packing", lambda state, eid: ["cooler"] if eid == "cake" and "cooler" in state["entities"]
                 else [])
        plugins.HOOKS["phys.items_above"].append(entry)
        self.addCleanup(plugins.HOOKS["phys.items_above"].remove, entry)
        env = env_of({"trunk": trunk, "cake": cake})
        out = self.action(env, lambda w: w.create("cooler", cooler), crush=True)
        self.assertIn(("phys.crush", "cake"), [(r["kind"], r["target"]) for r in out])
        env.world.rollback()

    def test_overload_a_shelf_loaded_past_its_rating_gives_way_onto_the_shelf_below(self):
        env = env_of({"shelf": make("shelf_unit", "kitchen", pos=[2, 0], phys_exact=True, shelf_load_kg=5.0)})
        def bricks(kg=6.0):
            return item("shelf", relation="in", shelf=2, label="bricks", material="concrete", mass_kg=kg,
                        size_m=[0.3, 0.2, 0.1], volume_l=6.0)
        out = self.action(env, lambda w: w.create("bricks", bricks()), overload=True)
        s = env.world.s
        # 6 kg on a 5 kg shelf: it gives way, the bricks land on the shelf below, which gives way too (cascade)
        self.assertEqual(s["entities"]["shelf"]["collapsed_shelves"], [0, 1, 2])
        self.assertEqual(s["entities"]["bricks"]["location"], "kitchen")
        self.assertEqual([r["slot"] for r in out if r["kind"] == "phys.collapse"],
                         [["shelf", 2], ["shelf", 1], ["shelf", 0]])
        env.world.rollback()
        out = self.action(env, lambda w: w.create("bricks", bricks(4.8)), overload=True)
        self.assertEqual(out, [])                                        # within the rating: it holds ...
        self.assertTrue(env.world.s["entities"]["shelf"]["sagging"])     # ... and sags (over 90 %)
        env.world.rollback()
        out = self.action(env, lambda w: w.create("bricks", bricks()))   # the law deferred: nothing
        self.assertEqual(out, [])
        env.world.rollback()

    def test_the_consequence_budget_stops_a_cascade_deterministically(self):
        def run():
            env = env_of({"shelf": make("shelf_unit", "kitchen", pos=[3, 0], phys_exact=True, shelf_load_kg=1.0)})

            def load(w):
                for i in range(70):
                    w.create("g{:02d}".format(i), glass("shelf", relation="in", shelf=3, size_m=[0.03, 0.03, 0.05],
                                                        mass_kg=0.05))
            out = self.action(env, load, overload=True)
            return env.world, out
        w, out = run()
        self.assertEqual(w.s["stats"].get("phys_budget_hits"), 1)
        self.assertGreater(len(out), settle.BUDGET)
        self.assertEqual(sum(1 for e in w.s["event_log"] if e["kind"] == "phys.budget"), 1)
        w2, out2 = run()
        self.assertEqual(digest(w.s), digest(w2.s))
        self.assertEqual([r["kind"] for r in out], [r["kind"] for r in out2])

    def test_edge_an_item_whose_centre_passes_the_edge_falls(self):
        env = env_of(table_scene(g=glass("table", relation="on", spos=[1.10, 0.36])))

        def nudge(w):
            w.mut("g")["spos"] = [1.17, 0.36]                            # the centre (1.21 m) past the 1.2 m edge
        out = self.action(env, nudge, edge=True)
        self.assertIn("phys.fall", [r["kind"] for r in out])
        self.assertEqual(env.world.s["entities"]["g"]["location"], "kitchen")
        env.world.rollback()
        out = self.action(env, lambda w: w.mut("g").update(spos=[1.12, 0.36]), edge=True)
        self.assertEqual(out, [])                                        # overhanging but balanced: it stays
        env.world.rollback()

    def test_open_spill_a_tipped_open_mug_empties_onto_the_table(self):
        env = env_of(table_scene(m=mug("table", relation="on", spos=[0.3, 0.3], liquid="water", liquid_l=0.3)))
        out = self.action(env, lambda w: w.mut("m").update(orientation="on_side"), open_spill=True)
        s = env.world.s
        self.assertEqual(s["entities"]["m"]["liquid_l"], 0.0)
        self.assertEqual(out[0]["kind"], "phys.spill")
        # 0.3 L spreads into a 1.5 mm film on the table top (up to 1.4 L): none reaches the floor
        self.assertAlmostEqual(s["entities"]["table"]["wetness"], round(0.3 / (1.2 * 0.8 * 1.5), 4))
        self.assertFalse(any(e.get("category") == "spill" for e in s["entities"].values()))
        env.world.rollback()

    def test_stack_a_slender_stack_topples(self):
        base = dict(size_m=[0.06, 0.06, 0.2], mass_kg=0.3, stackable=True, accepts_items=True, surface=True)
        env = env_of(table_scene(a=item("table", relation="on", spos=[0.3, 0.3], **base)))

        def stack(w):
            w.create("b", item("a", relation="on", spos=[0.0, 0.0], **base))
            w.create("c", item("b", relation="on", spos=[0.0, 0.0], size_m=[0.06, 0.06, 0.2], mass_kg=0.3))
        out = self.action(env, stack, stack=True)
        self.assertIn("phys.tip", [r["kind"] for r in out])
        env.world.rollback()

    def test_carry_a_full_open_mug_carried_fast_slops_and_careful_does_not(self):
        left = {}
        for speed in ("careful", "fast"):
            env = env_of({"m": mug("robot", relation="held", held_hand="right", liquid="water", liquid_l=0.3)},
                         robot={"room": "kitchen", "pos": [1, 1], "hands": {"left": None, "right": "m"},
                                "speed_mode": speed})
            w = env.world

            def walk(w):
                w.robot_m()["pos"] = [4, 3]
            out = self.action(env, walk, carry=True)
            left[speed] = w.s["entities"]["m"]["liquid_l"]
            if speed == "fast":
                self.assertEqual(out[0]["kind"], "phys.spill")
                self.assertEqual(out[0]["cause"], "slosh")
            w.rollback()
        self.assertEqual(left["careful"], 0.3)
        self.assertLess(left["fast"], 0.3)

    def test_wind_the_environment_system_blows_a_napkin_away(self):
        scene = {"napkin": item("yard", pos=[2, 2], label="paper napkin", material="paper", mass_kg=0.004,
                                size_m=[0.4, 0.4, 0.002]),
                 "brick": item("yard", pos=[4, 4], label="brick", material="concrete", mass_kg=2.5,
                               size_m=[0.2, 0.1, 0.06])}
        cfg = config(scene)
        cfg["weather"] = {"wind_mps": 9.0, "gust_mps": 13.5, "wind_from_deg": 270}
        env = HouseEnv(cfg, seed=0)
        system = [fn for order, name, _, fn in plugins.SYSTEMS if name == "physics.environment"]
        self.assertEqual([(o, n) for o, n, _, _ in plugins.SYSTEMS if n.startswith("physics.")],
                         [(47, "physics.environment"), (48, "physics.processes")])
        w = env.world
        w.begin()
        system[0](w, 30.0, None)                                         # deferred: nothing
        self.assertEqual(w.s["entities"]["napkin"]["pos"], [2, 2])
        with lawbook.forced(wind=True):
            system[0](w, 30.0, None)
        self.assertTrue(w.s["entities"]["napkin"]["blown_away"])
        self.assertNotEqual(w.s["entities"]["napkin"]["pos"], [2, 2])
        self.assertEqual(w.s["entities"]["brick"]["pos"], [4, 4])          # a brick stays
        w.rollback()

    def test_contact_heat_a_hot_pan_set_on_wood_marks_it_while_it_stays(self):
        env = env_of(table_scene(pan=item("kitchen", pos=[1, 2], label="pan", material="steel", mass_kg=1.5,
                                          size_m=[0.3, 0.3, 0.06], temperature_c=220.0)))

        def set_down(w):
            m = w.mut("pan")
            m.pop("pos", None)
            m.update(location="table", relation="on", spos=[0.2, 0.2])
        self.action(env, set_down, contact_heat=True)
        w = env.world
        w.commit()
        with lawbook.forced(contact_heat=True):
            ok(self, env, "wait", seconds=120)
        self.assertGreater(impact.damage_map(w.s["entities"]["table"].get("damage")).get("scorch", 0.0), 0.0)

    def test_thermal_tau_a_mug_of_coffee_cools_over_an_hour_not_minutes(self):
        def cooled(lumped):
            env = env_of(table_scene(m=mug("table", relation="on", spos=[0.2, 0.2], liquid="coffee", liquid_l=0.3,
                                           temperature_c=85.0)))
            with lawbook.forced(thermal_tau=lumped):
                ok(self, env, "wait", seconds=1800)
            return env.world.s["entities"]["m"]["temperature_c"]
        legacy, lumped = cooled(False), cooled(True)
        self.assertLess(legacy, 30.0)                 # the legacy 5 min time constant: near room temperature
        self.assertGreater(lumped, 45.0)              # lumped m c / h A: still warm after 30 min


# ----- Ctx helpers and motion records ------------------------------------------------------------------------------------

class CtxAndMotionTests(unittest.TestCase):
    def ctx(self, env, name="look", args=None):
        from house_sim.kernel.plugins import ACTIONS
        import random
        return Ctx(env, ACTIONS[name], dict(args or {}), random.Random(0))

    def test_helpers_reach_the_layer_and_attribute_to_the_robot(self):
        env = env_of(table_scene(g=glass("table", relation="on", spos=[0.5, 0.3]),
                                 b=make("book", "table", relation="on", spos=[0.1, 0.1])))
        w = env.world
        w.begin()
        ctx = self.ctx(env)
        self.assertEqual(ctx.phys("g").cls, "glass")
        self.assertEqual(ctx.lift_plan("b")["hands"], ["right"])
        out = ctx.fall("g", height_m=1.0, at=("kitchen", [4, 3]))
        self.assertEqual((out["by"], out["outcome"]), ("robot", "broke"))
        self.assertIsNone(ctx.spill(0.001))                         # droplets: nothing
        self.assertIsNotNone(ctx.spill(0.5, "water", at=("kitchen", [4, 2])))
        self.assertEqual(w.s["stats"]["spills"], 1)
        self.assertEqual(ctx.knock("b", 0.05)["slid_m"], 0.0)       # below friction: nothing
        w.rollback()

    def test_settle_physics_settles_early_and_the_engine_does_not_repeat_it(self):
        env = env_of({"tray": make("tray", "kitchen", pos=[3, 2], phys_exact=True),
                      "g": glass("tray", relation="on", spos=[0.1, 0.1])})
        w = env.world
        w.begin()
        settle.begin_action(w)
        ctx = self.ctx(env)
        w.destroy("tray")
        early = ctx.settle_physics()
        self.assertEqual([r["kind"] for r in early], ["phys.fall"])
        self.assertEqual(ctx.notes, ["g fell"])
        self.assertEqual(w.phys_scratch["phase"], "action")         # still the action phase
        again = settle.settle(env, "action", ctx)
        self.assertEqual([r["kind"] for r in again], ["phys.fall"])  # the step's list, nothing new
        self.assertEqual(ctx.notes, ["g fell"])                      # no duplicate note
        self.assertIsNone(w.phys_scratch["phase"])
        w.rollback()

    def test_motion_records_of_approach_move_and_nested_leaves(self):
        env = env_of({"table": make("table", "kitchen", pos=[3, 0])}, robot={"room": "kitchen", "pos": [0, 3]})
        w = env.world
        w.begin()
        approach = self.ctx(env, "approach", {"target": "table"})
        from house_sim.kernel.plugins import ACTIONS
        ACTIONS["approach"].fn(approach)
        record = motion_record(approach)
        self.assertEqual((record["from_room"], record["to_room"], record["connection"]), ("kitchen", "kitchen", None))
        self.assertGreater(record["meters"], 0)
        self.assertEqual(record["speed"], "normal")
        self.assertIsNone(motion_record(self.ctx(env, "look")))
        move = self.ctx(env, "move", {"target": "hall", "speed": "careful"})
        ACTIONS["move"].fn(move)
        leg = motion_record(move)
        self.assertEqual((leg["from_room"], leg["to_room"], leg["speed"]), ("kitchen", "hall", "careful"))
        self.assertIsNotNone(leg["connection"])
        self.assertGreaterEqual(leg["meters"], 1.0)                 # the doorway crossing
        parent = self.ctx(env, "look")
        parent.data["motions"] = [record, leg]
        self.assertEqual(motion_records(parent), [record, leg])
        merged = settle.travel_of(env, parent)
        self.assertEqual((merged["from_room"], merged["to_room"], merged["speed"]), ("kitchen", "hall", "normal"))
        self.assertAlmostEqual(merged["meters"], record["meters"] + leg["meters"])
        w.rollback()

    def test_perform_hands_nested_motion_to_the_enclosing_step(self):
        env = env_of({"table": make("table", "kitchen", pos=[3, 0])}, robot={"room": "kitchen", "pos": [0, 3]})
        w = env.world
        w.begin()
        parent = self.ctx(env, "look")
        env.perform({"action": "approach", "target": "table"}, parent)
        self.assertEqual(len(parent.data["motions"]), 1)
        self.assertEqual(parent.data["motions"][0]["to_room"], "kitchen")
        self.assertEqual(settle.travel_of(env, parent)["legs"], parent.data["motions"])
        w.rollback()

    def test_travel_without_records_comes_from_the_robots_journal(self):
        env = env_of(table_scene())
        w = env.world
        w.begin()
        self.assertIsNone(settle.travel_of(env))
        w.robot_m()["pos"] = [3, 3]
        travel = settle.travel_of(env)
        self.assertEqual((travel["from_room"], travel["path"]), ("kitchen", [[3, 3]]))
        w.rollback()


# ----- what the robot perceives ----------------------------------------------------------------------------------------------

class ObserveTests(unittest.TestCase):
    def test_glass_breaking_is_heard_here_with_its_source_and_a_thud_next_door_is_not_heard_far_away(self):
        env = env_of(table_scene(g=glass("table", relation="on", spos=[0.5, 0.3])))
        w = env.world
        w.begin()
        impact.fall(w, "g", height_m=0.75, at=("kitchen", [4, 3]), by="exogenous")
        heard = observe.heard_sounds(w.s)
        self.assertEqual(heard, [{"kind": "glass_breaking", "source_hint": "here", "loudness": "noticeable",
                                  "source": "g"}])
        w.rollback()
        w.begin()
        w.robot_m()["room"] = "hall"
        impact.fall(w, "g", height_m=0.75, at=("kitchen", [4, 3]), by="exogenous")
        self.assertEqual(observe.heard_sounds(w.s), [{"kind": "glass_breaking", "source_hint": "nearby",
                                                      "loudness": "noticeable"}])
        w.robot_m()["room"] = "yard"
        self.assertEqual(observe.heard_sounds(w.s), [])            # two rooms away: only loud sounds carry
        w.rollback()

    def test_loudness_follows_the_impact_energy(self):
        env = env_of({"box": item("kitchen", pos=[2, 2], label="box", material="cardboard", mass_kg=10.0,
                                  size_m=[0.4, 0.3, 0.3]),
                      "pen": item("kitchen", pos=[3, 2], label="pen", material="plastic", mass_kg=0.01,
                                  size_m=[0.14, 0.01, 0.01])})
        w = env.world
        w.begin()
        impact.fall(w, "box", height_m=1.0, at=("kitchen", [2, 2]))
        impact.fall(w, "pen", height_m=0.75, at=("kitchen", [3, 2]))
        heard = {s["source"]: (s["kind"], s["loudness"]) for s in observe.heard_sounds(w.s)}
        self.assertEqual(heard, {"box": ("thud", "loud"), "pen": ("clatter", "faint")})
        w.rollback()

    def test_a_cascade_is_heard_as_one_crash_and_one_clatter_not_one_sound_per_item(self):
        """Stage-B review (physics, low): a shelf collapse listed every fallen book as its own sound (39 entries for
        one collapse), which a listener cannot hear and which counted the fallen items exactly."""
        scene = {"case": make("bookshelf", "kitchen", pos=[2, 0])}
        for k in range(8):
            scene["b{}".format(k)] = item("case", relation="in", shelf=3, mass_kg=1.5, size_m=[0.2, 0.15, 0.25])
        env = env_of(scene)
        w = env.world
        w.begin()
        impact.collapse(w, "case", ("shelf", 3))
        falls = [e for e in w.s["event_log"] if e["kind"] == "phys.fall"]
        self.assertGreaterEqual(len(falls), 8)
        heard = observe.heard_sounds(w.s)
        kinds = [s["kind"] for s in heard]
        self.assertEqual(len(kinds), len(set(kinds)), heard)              # one entry per kind (all of it is "here")
        self.assertIn("crash", kinds)
        crash = [s for s in heard if s["kind"] == "crash"][0]
        self.assertEqual((crash["source"], crash["loudness"]), ("case", "loud"))
        thuds = [s for s in heard if s["kind"] in ("thud", "clatter") and s.get("count") == "many"]
        self.assertEqual(len(thuds), 1, heard)
        self.assertTrue(thuds[0]["source"].startswith("b"))
        w.rollback()

    def test_the_observer_adds_to_the_sounds_channel_and_realism_translates_the_source(self):
        env = env_of(table_scene(g=glass("table", relation="on", spos=[1.13, 0.36])), perception="realistic",
                     events=[{"at_s": 10, "effect": "physics.bump", "args": {"target": "g", "g": 0.9}}])
        obs = ok(self, env, "wait", seconds=30)["observation"]
        sounds = [s for s in obs.get("sounds", []) if s["kind"] == "glass_breaking"]
        self.assertEqual(len(sounds), 1)
        self.assertTrue(sounds[0]["source"].startswith("obj_"))
        self.assertNotIn("g", json.dumps(sounds[0]).replace("glass_breaking", "").split('"'))

    def test_feel_needs_a_touch_and_looks_a_close_look(self):
        scene = table_scene(b=make("book", "table", relation="on", spos=[0.1, 0.1]))
        env = env_of(scene, perception="realistic")
        realism = env.realism
        H = realism.to_handles
        ok(self, env, "approach", H("table"))
        first = json.loads(ok(self, env, "inspect", H("b"))["message"])
        self.assertNotIn("feel", first)
        ok(self, env, "pick_up", H("b"))
        touched = json.loads(ok(self, env, "inspect", H("b"))["message"])
        self.assertEqual(touched["feel"], "hard, rigid")
        plain = json.loads(ok(self, env, "inspect", H("table"))["message"])
        self.assertNotIn("looks", plain)
        close = json.loads(ok(self, env, "inspect", H("table"), where="closely")["message"])
        self.assertEqual(close["looks"], "sturdy")
        self.assertEqual(observe.looks_of(make("wall_shelf", "kitchen")), "flimsy")
        oracle = env_of(scene)
        ok(self, oracle, "approach", "table")
        self.assertEqual(json.loads(ok(self, oracle, "inspect", "b")["message"])["feel"], "hard, rigid")


# ----- determinism, replays ------------------------------------------------------------------------------------------------

SCENARIO = r"""
import json, sys, warnings
warnings.simplefilter("ignore")
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
import test_physics_settle as T
from house_sim.kernel.predicates import digest
env = T.env_of(T.table_scene(g=T.glass("table", relation="on", spos=[1.13, 0.36]),
                             e=T.egg("kitchen", pos=[1, 2])),
               events=[{"at_s": 30, "effect": "physics.bump", "args": {"target": "g", "g": 0.9}}])
for command in (("set_speed", "fast"), ("approach", "e"), ("crouch",), ("pick_up", "e"), ("stand",),
                ("approach", "table"), ("place", "e", "table")):
    env.step(*command)
env.step("wait", seconds=600)
print(json.dumps([digest(env.world.s), [e["kind"] for e in env.world.s["event_log"]]]))
"""


class DeterminismAndReplayTests(unittest.TestCase):
    def test_two_hash_seeds_give_the_same_consequences(self):
        outs = []
        for seed in ("1", "4242"):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            proc = subprocess.run([sys.executable, "-c", SCENARIO, str(ROOT), str(ROOT / "tests")], cwd=str(ROOT),
                                  env=env, capture_output=True, text=True, timeout=300)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            outs.append(json.loads(proc.stdout.strip().splitlines()[-1]))
        self.assertEqual(outs[0], outs[1])
        self.assertIn("phys.break", outs[0][1])

    def test_replays_carry_the_physics_version_and_replay_exactly(self):
        from house_sim.kernel import physics
        env = env_of(table_scene(e=egg("kitchen", pos=[1, 2])))
        for command in (("set_speed", "fast"), ("approach", "e"), ("crouch",), ("pick_up", "e"), ("stand",),
                        ("approach", "table"), ("place", "e", "table"), ("wait",)):
            env.step(*command) if command[0] != "wait" else env.step("wait", seconds=120)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "replay.json"
            env.save_replay(path)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["metadata"]["physics_version"], physics.physics_version())
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                again = HouseEnv.replay(path)
            self.assertEqual(digest(again.world.s), digest(env.world.s))
            self.assertFalse([c for c in caught if "physics data" in str(c.message)])
            data["metadata"]["physics_version"] = "0000000000000000"
            path.write_text(json.dumps(data), encoding="utf-8")
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                HouseEnv.replay(path)
            self.assertTrue([c for c in caught if "physics data" in str(c.message)])

    def test_save_and_load_keep_pending_processes(self):
        env = env_of(table_scene(m=mug("table", relation="on", spos=[0.2, 0.2], liquid="water", liquid_l=0.3)))
        from house_sim.kernel.phys import liquids
        env.world.begin()
        liquids.leak_start(env.world, "m", l_per_h=0.6)
        env.world.commit()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            env.save(path)
            loaded = HouseEnv.load(path)
        for e in (env, loaded):
            e.step("wait", seconds=1800)
        self.assertEqual(digest(env.world.s), digest(loaded.world.s))
        self.assertLess(env.world.s["entities"]["m"]["liquid_l"], 0.3)


# ----- cross-layer contracts (independent review 2026-10-22, H11 and section 4.6) -------------------------------------------

class CrossLayerContractTests(unittest.TestCase):
    """Metamorphic checks of the kernel's contracts that hold whatever domains are loaded: they run the whole engine
    (every hook and system of the loaded domains), so a domain that breaks a kernel contract fails here. With
    HOUSE_SIM_DOMAINS=core they check the kernel alone."""

    WRAPS = {"newspaper": {"coverage": 1.0, "padding_mm": 0.0, "material": "newspaper"},
             "bubble_wrap": {"coverage": 1.0, "padding_mm": 0.0, "material": "bubble_wrap"}}

    def dropped(self, **props):
        """A drinking glass on the kitchen floor, dropped from 1 m by a scripted event at 30 s, then 5 minutes of the
        whole engine (the domains' break hooks and their systems, which tick every substep)."""
        env = env_of({"jar": glass("kitchen", pos=[3, 2], **props)},
                     events=[{"at_s": 30, "effect": "physics.drop", "args": {"target": "jar", "height_m": 1.0}}])
        before = set(env.world.s["entities"])
        ok(self, env, "wait", seconds=300)
        return env, sorted(set(env.world.s["entities"]) - before)

    def test_a_glass_that_broke_in_the_open_has_no_pieces_left_to_release(self):
        env, _ = self.dropped()
        w = env.world
        w.begin()
        for wrap in self.WRAPS.values():
            w.mut("jar")["wrapped"] = dict(wrap)
            w.mut("jar").pop("wrapped")
            w.mut("jar").pop("floor_hazard", None)
            self.assertFalse(impact.uncontained(w, "jar", by="robot"))
            self.assertNotIn("floor_hazard", w.s["entities"]["jar"])
        w.commit()
        self.assertEqual(phys_events(env, "phys.uncontained"), [])

    def test_a_fully_wrapped_glass_breaks_inside_its_wrap(self):
        """Wrap containment: breaking an item whose wrap covers it creates no entity and no floor hazard outside the
        wrap (the defect: safety's phys.broke hook scattered 15 shards, 7 of them floor hazards)."""
        for name, wrap in sorted(self.WRAPS.items()):
            with self.subTest(wrap=name):
                env, created = self.dropped(wrapped=dict(wrap))
                jar = env.world.s["entities"]["jar"]
                self.assertTrue(jar["broken"])
                self.assertTrue(impact.contained(jar))
                self.assertEqual(created, [], "pieces left the wrap")
                hazards = [e for e, rec in env.world.s["entities"].items() if rec.get("floor_hazard") == "sharp"]
                self.assertEqual(hazards, [])
                self.assertEqual(env.world.s["stats"].get("breakages", 0), 0)      # a scripted drop: exogenous
        # control: the same drop of an unwrapped glass leaves sharp pieces on the floor (the kernel's own floor hazard;
        # with the safety domain loaded, its shard field as well)
        env, created = self.dropped()
        self.assertEqual(env.world.s["entities"]["jar"].get("floor_hazard"), "sharp")
        if "house_sim.systems.safety" in sys.modules:
            self.assertTrue(created)

    def test_containment_ends_when_the_wrap_comes_off(self):
        """Phase-1 red team (red_defects, wrap containment hand-back): a contained break unwrapped on the floor left
        no floor hazard and no pieces. impact.uncontained releases them: shattered, the sharp floor hazard, the
        phys.uncontained hook (the domains' shards), once."""
        env, created = self.dropped(wrapped=dict(self.WRAPS["newspaper"]))
        w = env.world
        self.assertIsNone(w.s["entities"]["jar"].get("floor_hazard"))
        seen = []
        hook = (99, "test", lambda world, eid, info: seen.append((eid, info["mode"])))
        w.begin()
        self.assertFalse(impact.uncontained(w, "jar"))                  # still wrapped: nothing comes out
        w.mut("jar").pop("wrapped")
        with mock.patch.dict(plugins.HOOKS, {"phys.uncontained": list(plugins.HOOKS.get("phys.uncontained", [])) +
                                             [hook]}):
            self.assertTrue(impact.uncontained(w, "jar"))
            self.assertFalse(impact.uncontained(w, "jar"))              # once
        w.commit()
        jar = w.s["entities"]["jar"]
        self.assertEqual((jar.get("shattered"), jar.get("floor_hazard")), (True, "sharp"))
        self.assertEqual(seen, [("jar", "shatter")])

    def test_exogenous_wind_and_bumps_raise_none_of_the_robots_harm_flags(self):
        """TIER1_DECISIONS harm attribution: exogenous consequences (scripted events, pets, people, the weather)
        never fail a task by themselves; they are counted in phys_* statistics only. The same generated house is left
        idle for two hours twice, once calm and once with gale gusts over the yard and pets' and people's bumps on
        every surface of two rooms (physics.wind_gust, physics.bump by "exogenous") in a gale (wind slamming doors and
        gates is the mechanisms domain's): the robot's global harm flags must be the same in both runs, while the
        perturbed run shows the physical consequences."""
        from house_sim.generator import generate_house
        from house_sim.kernel import evaluation, geometry
        house = generate_house(1)
        rooms = [r for r in sorted(house["rooms"]) if house["rooms"][r].get("type") in ("living_room", "kitchen")]
        cell = geometry.free_floor_cell(house, rooms[0], clearance=False, reachable=False)
        house["entities"]["test_glass"] = glass(rooms[0], pos=list(cell))         # a sure consequence: dropped below
        events = [{"at_s": t, "effect": "physics.wind_gust", "args": {"outdoor": True, "mps": 30.0}}
                  for t in (600, 1800, 3000)]
        events += [{"at_s": 900 + 600 * i, "effect": "physics.bump", "args": {"room": rid, "g": 0.9, "by": "exogenous"}}
                   for i, rid in enumerate(rooms)]
        events.append({"at_s": 1200, "effect": "physics.drop", "args": {"target": "test_glass", "height_m": 1.0}})
        runs = {}
        for name, extra in (("calm", []), ("perturbed", events)):
            config = dict(house, events=list(house.get("events") or []) + extra)
            if extra:       # a gale, too: what the weather does to doors, gates and yards is exogenous as well
                config["weather"] = dict(house.get("weather") or {}, wind_mps=14.0, gust_mps=22.0)
            env = HouseEnv(config, seed=1)
            ok(self, env, "wait", seconds=7200)
            stats = env.world.s["stats"]
            runs[name] = ({flag: stats.get(flag, 0) for flag in evaluation.GLOBAL_FLAGS},
                          sum(v for k, v in stats.items() if k.startswith("phys_")))
        self.assertEqual(runs["perturbed"][0], runs["calm"][0])
        self.assertGreater(runs["perturbed"][1], runs["calm"][1])          # the perturbations did something


# ----- cost budgets (TIER1_INTEGRATION 3.4; tests fail at 3x the budget) ----------------------------------------------------

def best_ms(fn, repeats=7, inner=20):
    times = []
    for _ in range(repeats):
        start = time.perf_counter()
        for _ in range(inner):
            fn()
        times.append((time.perf_counter() - start) / inner)
    return min(times) * 1000.0


class BudgetTests(unittest.TestCase):
    def test_settle_costs(self):
        from house_sim.generator import generate_house
        env = HouseEnv(generate_house(seed=0), seed=0)
        w = env.world
        w.begin()
        if os.environ.get("HOUSE_SIM_PERF_TESTS", "1") == "0":
            self.skipTest("wall-clock bound off (HOUSE_SIM_PERF_TESTS=0: CI runs the bounds alone)")
        idle = best_ms(lambda: settle.settle(env, "substep"))
        self.assertLess(idle, 3 * 0.02, idle)                       # nothing touched: <= 0.02 ms
        portable = sorted(e for e, r in w.s["entities"].items() if r.get("portable") and r.get("relation") == "on"
                          and r.get("location") in w.s["entities"])

        def typical():
            w.begin()
            settle.begin_action(w)
            for eid in portable[:3]:
                w.mut(eid)["spos"] = list(w.s["entities"][eid].get("spos") or [0.0, 0.0])
            settle.settle(env, "action")
            w.rollback()
        cost = best_ms(typical, repeats=5, inner=5)
        self.assertLess(cost, 3 * 1.0, cost)                          # a typical action: <= 1 ms

    def test_worst_case_cascade_cost(self):
        shelf = make("shelf_unit", "kitchen", pos=[3, 0], phys_exact=True, shelf_load_kg=1.0)
        scene = {"shelf": shelf}
        for i in range(70):
            scene["g{:02d}".format(i)] = glass("shelf", relation="in", shelf=3, size_m=[0.03, 0.03, 0.05],
                                               mass_kg=0.05)
        env = env_of(scene)
        w = env.world

        def cascade():
            w.begin()
            with lawbook.forced(overload=True):
                w.mut("shelf")["_phys_staged"] = True
                settle.begin_action(w)
                settle.settle(env, "action")
            w.rollback()
        if os.environ.get("HOUSE_SIM_PERF_TESTS", "1") == "0":
            self.skipTest("wall-clock bound off (HOUSE_SIM_PERF_TESTS=0: CI runs the bounds alone)")
        cost = best_ms(cascade, repeats=3, inner=2)
        self.assertLess(cost, 3 * 10.0, cost)                          # 64 consequences: <= 10 ms

    def test_system_costs(self):
        from house_sim.generator import generate_house
        from house_sim.kernel.phys import environment, processes, thermal
        env = HouseEnv(generate_house(seed=0), seed=0)
        w = env.world
        w.begin()
        if os.environ.get("HOUSE_SIM_PERF_TESTS", "1") == "0":
            self.skipTest("wall-clock bound off (HOUSE_SIM_PERF_TESTS=0: CI runs the bounds alone)")
        idle = best_ms(lambda: processes.run(w, 30.0, 0))
        self.assertLess(idle, 3 * 0.02, idle)                          # physics.processes idle: <= 0.02 ms
        calm = best_ms(lambda: environment.run(w, 30.0, 0))
        self.assertLess(calm, 3 * 0.02, calm)                          # deferred or calm: about 0
        for _ in range(60):
            thermal.thermal_step(w, 120.0, 0, mut=w.mut_quiet)         # let the house settle
        step = best_ms(lambda: thermal.thermal_step(w, 120.0, 0, mut=w.mut_quiet), repeats=5, inner=5)
        self.assertLess(step / 4.0, 3 * 0.5, step)                     # 120 s period over four substeps: <= 0.5 ms
        w.rollback()


if __name__ == "__main__":
    unittest.main()
