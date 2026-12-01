"""Realistic perception: a plan step names only what the robot has been shown (audit fix Phase 1.1).

The task runner used to translate every true id a step named into a handle (Realism.to_handles minted one), so a
reference plan could act on a thing the robot had never seen; the harness, which issues handles only for what was
perceived, refused those steps (T-442191e0145b6b-01's oracle diverged from step 3, and 71536f0 swapped the case out
of tools/benchmark.py's default workload). Runner.do now brings a named thing into view first (Runner._perceive:
walk to where it can be seen, look, inspect what holds it or peek inside it), and a step naming what no look can
show (a thing inside a closed container) stops the plan with PlanError. Skills that have another way ask
Runner.nameable first (go_room's own light for a doorway switch in a dark room, T-22bc2280c7e6be-01). The verifier
runs every authored spec's
reference and wrong plans through this runner (python -m house_sim --check FILE), so a spec that names an unseen
thing fails its check; tests/test_benchmark_tool.py runs the restored benchmark case.

    python -m unittest tests.test_perceive_before_naming
"""
import json
import os
import unittest
from unittest import mock

from house_sim.kernel import camera
from house_sim.kernel import realism as realism_module
from house_sim.kernel.engine import HouseEnv
from house_sim.tasks import skills
from house_sim.tasks.runner import PlanError, Runner, build, make_env
from house_sim.tasks.verify import run_wrong_plan
from house_sim.world import make_house, object_record

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def world(counter_room="room_1"):
    """Three rooms; the robot starts at [4, 0] of room_1 facing into the room. A jar on a counter at [7, 0], beside
    the robot and out of the head camera's frame at reset, and a tin in a closed cabinet in room_1."""
    c = make_house(3, 1, 3)
    c["goal"] = None
    ents = c["entities"]
    ents["counter_1"] = object_record("counter", counter_room, surface=True, accepts_items=True, size_m=[1.2, 0.6, 0.9],
                                      blocks_path=True, pos=[7, 0])
    ents["jar_1"] = object_record("jar", "counter_1", portable=True, size_m=[0.08, 0.08, 0.12], category="jar",
                                  relation="on")
    ents["cabinet_1"] = object_record("cabinet", "room_1", container=True, openable=True, open=False,
                                      accepts_items=True, size_m=[0.6, 0.5, 0.9], blocks_path=True, pos=[0, 2])
    ents["tin_1"] = object_record("tin", "cabinet_1", portable=True, size_m=[0.1, 0.1, 0.1], relation="in")
    for eid in ("jar_1", "tin_1"):
        ents[eid].pop("pos", None)
    return c


def realistic(config):
    env = HouseEnv(config, seed=0, perception="realistic", camera="geometric")
    env.reset()
    return env


class PerceiveBeforeNamingTests(unittest.TestCase):
    def setUp(self):
        self.env = realistic(world())
        self.issued = self.env.realism.handles.by_id

    def test_a_thing_inside_a_closed_container_cannot_be_named(self):
        self.assertNotIn("tin_1", self.issued)
        with self.assertRaisesRegex(PlanError, r"names tin_1 before the robot has perceived it \(it is inside the "
                                               r"closed cabinet_1\)"):
            Runner(self.env, {}).do("inspect", target="tin_1")
        self.assertNotIn("tin_1", self.issued)

    def test_what_stands_on_or_is_part_of_a_closed_container_is_shown(self):
        """Perception hides only what is IN a closed opaque container (perception.hides), not what stands on it or is
        part of it. The runner refused both as 'inside the closed cabinet_1' (T-8b457901ef8a04-01: the freezer
        compartment, part of the closed fridge, stopped the reference)."""
        config = world()
        ents = config["entities"]
        ents["jar_1"].update(location="cabinet_1", relation="on")
        ents["knob_1"] = object_record("knob", "cabinet_1", size_m=[0.04, 0.04, 0.03], relation="part")
        ents["knob_1"].pop("pos", None)
        env = realistic(config)
        for eid in ("jar_1", "knob_1"):
            self.assertTrue(Runner(env, {}).do("approach", target=eid)["ok"], eid)
            self.assertIn(eid, env.realism.handles.by_id)
        self.assertIs(env.world.s["entities"]["cabinet_1"]["open"], False)

    def test_a_thing_in_the_room_is_looked_at_first_and_no_handle_is_minted(self):
        self.assertNotIn("jar_1", self.issued)
        translate = realism_module.Realism.to_handles

        def no_minting(realism, value):
            before = dict(realism.handles.by_id)
            out = translate(realism, value)
            self.assertEqual(realism.handles.by_id, before, "the runner minted a handle")
            return out

        with mock.patch.object(realism_module.Realism, "to_handles", no_minting):
            result = Runner(self.env, {}).do("approach", target="jar_1")
        self.assertTrue(result["ok"], result)
        self.assertIn("jar_1", self.issued)

    def test_nameable_answers_without_stopping_the_plan(self):
        runner = Runner(self.env, {})
        self.assertFalse(runner.nameable("tin_1"))
        self.assertNotIn("jar_1", self.issued)
        self.assertTrue(runner.nameable("jar_1"))        # a look from where the robot stands shows it
        self.assertIn("jar_1", self.issued)
        self.assertEqual(self.env.world.s["robot"]["pos"], [4, 0])
        oracle = HouseEnv(world(), seed=0)
        oracle.reset()
        self.assertTrue(Runner(oracle, {}).nameable("tin_1"))     # oracle perception names every thing

    def test_nameable_does_not_leave_the_room(self):
        env = realistic(world(counter_room="room_2"))
        self.assertFalse(Runner(env, {}).nameable("jar_1"))
        self.assertEqual(env.world.s["robot"]["room"], "room_1")
        self.assertNotIn("jar_1", env.realism.handles.by_id)

    def test_after_looking_in_another_room_the_robot_is_back_in_its_pose(self):
        """T-c072906a11f55c-01 seed 2: people.ask faces the person, then its question names a hoodie in another room.
        Fetching that view used to bring the robot back to the room's doorway only, the person out of the head's
        frame, and the ask was refused ("You cannot tell who that is from here"). Now the cell, the body's yaw and
        the head's pan and tilt are restored."""
        env = realistic(world(counter_room="room_2"))
        runner = Runner(env, {})
        runner.do("face", deg=200)
        runner.do("look", pan=30, tilt=-10)

        def pose():
            state = env.world.s
            robot = state["robot"]
            return robot["room"], list(robot["pos"]), camera.facing(state), robot["view"].get("pan_deg"), \
                camera.head_tilt(state)

        before = pose()
        runner._perceive("jar_1", "inspect")
        self.assertIn("jar_1", env.realism.handles.by_id)
        self.assertEqual(pose(), before)


class AuthoredPlanTests(unittest.TestCase):
    def test_a_step_runs_from_where_the_plan_put_the_robot(self):
        """T-ae4fd543d7c772-01 seed 1: the wrong plan reads the use-by dates from across the kitchen, and one tub was
        never seen from there. The runner walks up to see it and back again, so the read still fails for being too
        far; staying by the tub made it succeed, and the wrong plan passed the task."""
        with open(os.path.join(ROOT, "tasks", "authored", "food__perception.json"), encoding="utf-8") as fh:
            spec = next(s for s in json.load(fh)["specs"] if s["catalog_id"] == "T-ae4fd543d7c772-01")
        config, task, oracle = build(spec, 1)
        env = make_env(config, task, 1)
        plan = next(w["plan"] for w in oracle["wrong"] if w["name"] == "reads_the_dates_from_across_the_kitchen")
        walks = []
        back = skills._walk_back

        def counted(r, cell):
            walks.append(tuple(cell))
            back(r, cell)

        with mock.patch.object(skills, "_walk_back", counted):
            runner, _, error = run_wrong_plan(env, plan, oracle["bindings"])
        self.assertIsNone(error)
        self.assertTrue(walks, "the plan named no tub it had not seen: this case no longer tests the walk back")
        self.assertFalse(env.evaluate()["success"])


class PeekTests(unittest.TestCase):
    def test_a_thing_in_an_open_tub_on_a_high_shelf_is_shown_by_a_wrist_peek(self):
        """The head cannot see over the walls of an open tub on a shelving unit's 1.15 m shelf to a pod against its
        near wall. The runner's last resort is the wrist looking straight down into the tub (inspect where=inside),
        which frames all round the nadir (sight.pole_caps). Review tests:3: T-28ff695081cd2c-01's laundry shelf."""
        config = world()
        ents = config["entities"]
        ents["shelf_unit_1"] = object_record("shelf_unit", "room_1", pos=[0, 4], rot=90, container=True,
                                             accepts_items=True, open_shelving=True,
                                             shelf_heights=[0.05, 0.6, 1.15, 1.7], inner_size_m=[0.95, 0.4, 0.5],
                                             size_m=[1.0, 0.45, 1.8], blocks_path=True,
                                             view={"porosity": 0.5})        # the shelving unit type's
        ents["pod_tub_1"] = object_record("pod_tub", "shelf_unit_1", relation="in", shelf=2, container=True,
                                          accepts_items=True, openable=True, open=True, portable=True,
                                          inner_size_m=[0.18, 0.18, 0.15], size_m=[0.2, 0.2, 0.18])
        ents["pod_1"] = object_record("detergent_pod", "pod_tub_1", relation="in", portable=True,
                                      size_m=[0.04, 0.04, 0.03])
        for eid in ("pod_tub_1", "pod_1"):
            ents[eid].pop("pos", None)
        env = realistic(config)
        runner = Runner(env, {})
        runner.do("approach", target="pod_tub_1")
        self.assertNotIn("pod_1", env.realism.handles.by_id)
        self.assertTrue(runner.do("pick_up", target="pod_1")["ok"])
        peeks = [(e["target"], e["skill"]) for e in runner.trace
                 if e["action"] == "inspect" and (e.get("args") or {}).get("where") == "inside"]
        self.assertEqual(peeks, [("pod_tub_1", "perceive")])


if __name__ == "__main__":
    unittest.main()
