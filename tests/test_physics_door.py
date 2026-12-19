"""house_physics round 4, task B: core close of a fridge door judged by a hinge, a gasket and HOUSE's unchanged
check (house_physics/tasks.py, fridge.py, door_provider.py; seam v3.4 in house_sim/kernel/outcomes.py). The first
class is standard library and runs everywhere (CI included); the second needs mujoco (Python >= 3.10) and skips
cleanly without it."""
import unittest
import xml.etree.ElementTree as ET

from house_physics import bridge, fridge, tasks
from house_sim.compiler import load_authored
from house_sim.tasks.runner import capture_run, make_env
from house_sim.tasks.spec import select_variant

try:
    import mujoco
    HAVE_MUJOCO = True
except ImportError:
    HAVE_MUJOCO = False

FRIDGE, COUNTER, JAR, BIN = "refrigerator_1", "counter_2", "generic_item_1", "refrigerator_1_door_bin_1"
_BUILT = []


def task_b():
    if not _BUILT:
        _BUILT.append(tasks.built("B"))
    return _BUILT[0]


class DoorWithoutEngineTests(unittest.TestCase):
    def test_the_judge_is_the_authored_check(self):
        base, _ = select_variant(load_authored()[0][tasks.B_SPEC], tasks.B_VARIANT)
        spec = tasks.b_spec()
        for key in tasks.CHECK_KEYS:
            self.assertEqual(spec.get(key), base.get(key), key)
        paths = [c.get("path") for c in spec["success"]]
        self.assertIn("entities.{fridge}.ajar", paths)
        self.assertIn("entities.{fridge}.sealed", paths)
        b = task_b()
        self.assertEqual((b["bindings"]["fridge"], b["bindings"]["counter"], b["bindings"]["culprit"]),
                         (FRIDGE, COUNTER, JAR))

    def test_the_seed_rule(self):
        self.assertEqual(tasks.b_seed(), tasks.B_SEED)

    def test_symbolic_verdicts(self):
        b = task_b()
        for plan, ok in (("reference", True), (tasks.B_WRONG[0], False), (tasks.B_WRONG[1], False)):
            env = make_env(b["config"], b["task"], b["seed"])
            capture_run(env, b["plans"][plan], b["bindings"])
            self.assertEqual(env.evaluate()["success"], ok, plan)

    def test_close_status_boundaries(self):
        self.assertEqual(bridge.close_status(0.002, True), "success")
        self.assertEqual(bridge.close_status(0.002, False), "ajar")
        self.assertEqual(bridge.close_status(0.0021, True), "ajar")
        self.assertEqual(bridge.close_status(0.025, True), "ajar")
        self.assertEqual(bridge.close_status(0.0251, True), "open")

    def test_the_hinged_scene(self):
        b = task_b()
        w = make_env(b["config"], b["task"], b["seed"]).world
        xml = fridge.build(w, JAR, COUNTER, FRIDGE, side_yaw=None, hinged=True, protrude={JAR: 0.02})
        root = ET.fromstring(xml)
        geoms = {g.get("name"): g for g in root.iter("geom")}
        self.assertIn(BIN + "_lip_2", geoms)                       # the lip opens over the jar
        hinge = next(j for j in root.iter("joint") if j.get("name") == FRIDGE + "_hinge")
        self.assertEqual((hinge.get("range"), hinge.get("ref")), ("0.0 110.0", "100.0"))
        shelf = geoms[FRIDGE + "_shelf_1"]
        x, hx = float(shelf.get("pos").split()[0]), float(shelf.get("size").split()[0])
        self.assertAlmostEqual(x + hx, fridge.dims(w, FRIDGE)["x_front"] - fridge.value("shelf_setback_m"))
        flat = fridge.build(w, JAR, COUNTER, FRIDGE, side_yaw=None)           # task A's door: no hinge, no gasket
        self.assertNotIn("_hinge", flat)

    def test_p2_and_p3_are_not_informative_when_the_reference_never_seals(self):
        """The reference takes the jar out first: if it never seals either, the wrong plan's ajar or open says nothing
        about the jar (P2 and P3 keep their held or missed and say so)."""
        from house_physics import run4
        rows = [{"plan": plan, "p": pp, "status": "open", "checks": {}} for plan in ("reference", tasks.B_WRONG[1])
                for pp in run4.B_P]
        nominal = {"house_success": False, "checks": {"strictB": False}, "status": "open"}
        wrong1 = {"class": "not_simulated", "house_success": False}
        out = {i: (ok, m) for i, ok, m in run4.score_b(rows, nominal, wrong1)}
        self.assertTrue(out["P2"][0])
        self.assertFalse(out["P3"][0])
        for i in ("P2", "P3"):
            self.assertIn("not informative", out[i][1])
        self.assertNotIn("not informative", out["P1"][1])
        rows[0]["status"] = "success"
        out = {i: m for i, _, m in run4.score_b(rows, nominal, wrong1)}
        self.assertNotIn("not informative", out["P2"])

    def test_the_gasket_pull(self):
        import math
        self.assertEqual(bridge.gasket_torque(math.radians(1.0), 0.84, 40.0, 0.005), 0.0)    # 14.7 mm: out of reach
        self.assertAlmostEqual(bridge.gasket_torque(math.radians(0.3), 0.84, 40.0, 0.005), -16.8)
        self.assertAlmostEqual(bridge.gasket_torque(-math.radians(0.3), 0.84, 40.0, 0.005), 16.8)
        self.assertEqual(bridge.gasket_torque(0.0, 0.84, 40.0, 0.005), 0.0)


def tiny_door(obstacle_p=None):
    """A cabinet face at x = 0, a 0.84 m door on a hinge at (0.05, 0.84); obstacle_p: a box on the cabinet sticking
    out that far, 0.64 m from the hinge along the door."""
    obstacle = '' if obstacle_p is None else \
        '<geom name="obstacle" type="box" pos="{} 0.2 0.5" size="{} 0.02 0.05"/>'.format(obstacle_p / 2.0, obstacle_p / 2.0)
    return """<mujoco><compiler autolimits="true" angle="degree"/>
<option timestep="0.002" integrator="implicitfast" cone="elliptic" impratio="10"/>
<worldbody><geom name="floor" type="plane" size="2 2 0.1"/>
<geom name="cab" type="box" pos="-0.3 0.42 0.55" size="0.3 0.42 0.45"/>{}
<body name="door" pos="0.05 0.84 0"><joint name="hinge" type="hinge" axis="0 0 1" range="0 110" damping="1"/>
<geom name="door" type="box" pos="-0.025 -0.42 0.55" size="0.025 0.42 0.45" mass="9"/></body></worldbody>
</mujoco>""".format(obstacle)


@unittest.skipUnless(HAVE_MUJOCO, "needs mujoco (pip install mujoco==3.17.0, Python >= 3.10)")
class DoorWithEngineTests(unittest.TestCase):
    def settle(self, xml, deg, gasket_n, torque=0.0, seconds=2.0):
        """The door released at deg, the gasket's pull (bridge.gasket_torque) and a closing torque applied each step:
        (its angle at the end, the gasket engaged)."""
        import math
        m = mujoco.MjModel.from_xml_string(xml)
        d = mujoco.MjData(m)
        d.qpos[0] = math.radians(deg)
        for _ in range(int(seconds / m.opt.timestep)):
            d.qfrc_applied[0] = -torque + bridge.gasket_torque(float(d.qpos[0]), 0.84, gasket_n, 0.005)
            mujoco.mj_step(m, d)
        return math.degrees(float(d.qpos[0])), 0.84 * math.sin(float(d.qpos[0])) <= 0.005

    def test_the_providers_build(self):
        """Both round-4 providers construct on their task's house (no HOUSE plan is run): task B's door stands at
        100 deg, task A's fridge has no hinge."""
        from house_physics.door_provider import DoorProvider
        from house_physics.fridge_provider import FridgeProvider
        b = task_b()
        env = make_env(b["config"], b["task"], b["seed"])
        prov = DoorProvider(env, JAR, COUNTER, FRIDGE, 0.02)
        self.assertAlmostEqual(prov.angle(), 100.0)
        a = tasks.built("A")
        env = make_env(a["config"], a["task"], a["seed"])
        prov = FridgeProvider(env, "milk_carton_2", COUNTER, FRIDGE)
        self.assertNotIn(FRIDGE + "_hinge", prov.xml)

    def test_the_gasket_pulls_a_door_shut_from_within_reach(self):
        import math
        shut, engaged = self.settle(tiny_door(), 0.3, 40.0)       # 4.4 mm at the free edge
        self.assertLessEqual(0.84 * math.sin(math.radians(shut)), 0.002)
        self.assertTrue(engaged)
        self.assertEqual(bridge.close_status(0.84 * math.sin(math.radians(shut)), engaged), "success")
        left, _ = self.settle(tiny_door(), 0.3, 0.0)
        self.assertGreater(left, 0.25)                             # without the gasket it stays ajar
        out, _ = self.settle(tiny_door(), 1.0, 40.0)               # 14.7 mm: out of the gasket's reach
        self.assertGreater(out, 0.9)

    def test_a_blocked_door_stops_where_its_geometry_says(self):
        import math
        got, _ = self.settle(tiny_door(0.02), 20.0, 40.0, torque=5.0)
        self.assertAlmostEqual(got, math.degrees(math.asin(0.02 / 0.64)), delta=0.3)
        # at the free edge the gap is 0.02 x 0.84 / 0.64 = 26 mm: past the 25 mm ajar limit, so "open"
        self.assertEqual(bridge.close_status(0.84 * math.sin(math.radians(got)), False), "open")
