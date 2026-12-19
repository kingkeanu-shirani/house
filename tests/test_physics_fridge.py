"""house_physics round 4, task A: the milk carton set on a fridge shelf by a simulated side-grasp hand, judged by
HOUSE's unchanged groceries check (house_physics/tasks.py, fridge.py, fridge_provider.py). The first class is standard
library and runs everywhere (CI included); the second needs mujoco (Python >= 3.10) and skips cleanly without it."""
import unittest
import xml.etree.ElementTree as ET

from house_physics import bridge, fridge, scene, tasks, trial
from house_sim.compiler import load_authored
from house_sim.tasks.runner import capture_run, make_env

try:
    import mujoco  # noqa: F401
    HAVE_MUJOCO = True
except ImportError:
    HAVE_MUJOCO = False

FRIDGE, COUNTER, CARTON, BIN = "refrigerator_1", "counter_2", "milk_carton_2", "refrigerator_1_door_bin_1"
_BUILT = []


def task_a():
    if not _BUILT:
        _BUILT.append(tasks.built("A"))
    return _BUILT[0]


def world():
    b = task_a()
    return make_env(b["config"], b["task"], b["seed"]).world


class FridgeWithoutEngineTests(unittest.TestCase):
    def test_the_judge_is_the_authored_check(self):
        authored = load_authored()[0][tasks.A_SPEC]
        spec = tasks.a_spec()
        for key in tasks.CHECK_KEYS:
            self.assertEqual(spec.get(key), authored.get(key), key)
        b = task_a()
        self.assertEqual((b["bindings"]["fridge"], b["bindings"]["counter"], b["bindings"]["g_milk_carton"],
                          b["bindings"]["door_bin"]), (FRIDGE, COUNTER, CARTON, BIN))
        self.assertEqual(b["bindings"]["g_all_groceries"], [CARTON])
        self.assertEqual(b["bindings"]["g_frozen"], [])            # the frozen clause is vacuous: reported

    def test_the_seed_rule(self):
        self.assertEqual(tasks.a_seed(), tasks.A_SEED)

    def test_symbolic_verdicts(self):
        b = task_a()
        for plan, ok in (("reference", True), (tasks.A_DOOR_PLAN, False)):
            env = make_env(b["config"], b["task"], b["seed"])
            capture_run(env, b["plans"][plan], b["bindings"])
            self.assertEqual(env.evaluate()["success"], ok, plan)

    def test_the_cabinet_is_house_data(self):
        w = world()
        rec = w.s["entities"][FRIDGE]
        root = ET.fromstring(fridge.build(w, CARTON, COUNTER, FRIDGE))
        geoms = {g.get("name"): g for g in root.iter("geom")}
        for k, h in enumerate(rec["shelf_heights"]):
            z, hz = float(geoms["{}_shelf_{}".format(FRIDGE, k)].get("pos").split()[2]), \
                float(geoms["{}_shelf_{}".format(FRIDGE, k)].get("size").split()[2])
            self.assertAlmostEqual(z + hz, h)                        # each shelf's top at HOUSE's height
        dm = fridge.dims(w, FRIDGE)
        self.assertEqual((dm["W"], dm["D"], dm["H"]), tuple(rec["size_m"]))
        self.assertAlmostEqual(dm["x_front"] - dm["x_back"], rec["inner_size_m"][1])
        self.assertEqual(fridge.frame(w, FRIDGE), (0.37, -1.42, 0.0))   # against the west wall, opening east
        self.assertEqual(fridge.hinge_side(w, FRIDGE, COUNTER), 1)        # the counter is south: hinge north
        for name in (BIN, BIN + "_lip", FRIDGE + "_door", FRIDGE + "_freezer"):
            self.assertIn(name, geoms)
        inside = {e for e, *_ in fridge.contents(w, FRIDGE)}
        self.assertIn("storage_container_medium_2", inside)               # the spec's leftovers box, on shelf 0
        self.assertNotIn("refrigerator_1_crisper_1", inside)
        self.assertGreater(fridge.mass_with_contents(w, "storage_container_medium_2"), 0.9)   # its soup

    def test_every_assumed_number_says_why(self):
        for name, entry in fridge.ASSUMED.items():
            self.assertEqual(len(entry), 2, name)
            self.assertTrue(isinstance(entry[1], str) and entry[1], name)

    def test_shelf_geoms_map_to_house(self):
        bins = (BIN,)
        self.assertEqual(bridge.fridge_rest(FRIDGE + "_shelf_1", FRIDGE, bins, 1), FRIDGE)
        self.assertEqual(bridge.fridge_rest(FRIDGE + "_shelf_2", FRIDGE, bins, 1), FRIDGE + "_shelf_2")
        self.assertEqual(bridge.fridge_rest(BIN + "_lip", FRIDGE, bins, 1), BIN)
        self.assertEqual(bridge.fridge_struck(FRIDGE + "_side_l", FRIDGE, bins), FRIDGE)
        self.assertEqual(bridge.fridge_struck("kitchen_1_wall_n", FRIDGE, bins), "kitchen_1_wall_n")
        planned = {"held": False, "rest_on": [FRIDGE], "speed": 0.0, "landing": {}, "hits": []}
        self.assertEqual(bridge.outcome_for("place", planned, COUNTER, FRIDGE, "kitchen_1")["status"], "success")
        other = dict(planned, rest_on=[FRIDGE + "_shelf_2"])
        with self.assertRaises(bridge.Unmapped):
            bridge.outcome_for("place", other, COUNTER, FRIDGE, "kitchen_1")

    def test_h1(self):
        self.assertEqual(bridge.h1({FRIDGE + "_side_l": 0.04}, 0.05), (True, []))
        self.assertEqual(bridge.h1({FRIDGE + "_side_l": 0.06, FRIDGE + "_top": 0.0}, 0.05), (False, [FRIDGE + "_side_l"]))

    def test_p3_is_scored_as_written(self):
        """P3: every door-plan run whose place maps fails HOUSE by the zone rule (warm_door_zone); a carton that fell
        to the floor fails HOUSE otherwise, so it counts against P3; nothing mapped is not tested."""
        from house_physics import run4
        nominal = {"house_success": False, "checks": {"strictA": False}}

        def p3(mapped, by_zone):
            z = {"mapped": mapped, "fail_by_zone": by_zone, "in_door_bin": by_zone, "in_door_bin_fail_by_zone": by_zone,
                 "storage_issues": {}}
            return next(ok for i, ok, _ in run4.score({tasks.A_DOOR_PLAN: {"zone_rule": z}}, nominal, []) if i == "P3")
        self.assertIsNone(p3(0, 0))
        self.assertFalse(p3(2, 1))
        self.assertTrue(p3(2, 2))

    def test_mis_set_says_when_the_carton_tipped(self):
        from house_physics import run4
        s_ref = {"house_pass": 1, "fail_of_house_passes": dict.fromkeys(run4.GATE, 0),
                 "tilted_among_failing_passes": dict.fromkeys(run4.GATE, 0), "reader_identity_max_mps": 0.0}
        nominal = {"house_success": True, "checks": {"D1": False, "S3": False, "S4": True, "H1": True},
                   "final": {"tilt_deg": 90.0}}
        fired = run4.mis_set(s_ref, nominal)
        self.assertEqual(sorted(fired), ["D1", "S3"])
        self.assertIn("real tip-over", fired["S3"][0])
        nominal["final"]["tilt_deg"] = 2.0
        self.assertNotIn("tip-over", run4.mis_set(s_ref, nominal)["D1"][0])

    def test_the_insertion_clears_the_cabinet(self):
        """Geometry only: the carton's leading face stands outside the opening before insertion, it fits the
        planned shelf's gap, and the palm stays inside the compartment's width."""
        w = world()
        dm = fridge.dims(w, FRIDGE)
        ox, _ = fridge.outside_point(w, FRIDGE, CARTON)
        front = fridge.to_world(fridge.frame(w, FRIDGE), dm["x_front"], 0.0)[0]
        self.assertAlmostEqual(ox - 0.0475 - front, fridge.value("standoff_m"))
        gap = dm["shelves"][2] - fridge.value("shelf_thickness_m") - dm["shelves"][1]
        self.assertGreater(gap, 0.25 + scene.value("pad_clear_m"))
        self.assertLess(0.21, dm["iw"] / 2.0)                              # the palm's half width

    def test_the_plate_scene_is_unchanged(self):
        """round 4 split scene.build into shell, support_body, free_body and hand: the plate's MJCF is byte-identical
        (sha256 recorded before the split)."""
        b = trial.built()
        w = make_env(b["config"], b["task"], trial.HOUSE_SEED).world
        bb = b["bindings"]
        self.assertEqual(scene.sha256(scene.build(w, bb["item"], (bb["src"], bb["dst"]))),
                         "7fff49ba00899088f456dbdedfcf9f31b58c2dfc65bd50afe6e3ba0720067ed3")
        self.assertEqual(scene.sha256(scene.build(w, bb["item"], (bb["src"], bb["dst"]), mu=0.3, offset=(0.01, -0.02))),
                         "02e3a0b8bb72cf12b1ce6fde3df20cc360c75f988bd9d3ded0034c50477fe1e2")


def tiny(bodies, side_yaw=0.0):
    """A tiny MJCF: a 3 x 3 m floor (named floor), the given body XML and the side hand."""
    return "\n".join(['<mujoco model="tiny"><compiler autolimits="true" angle="degree"/>',
                      '<option timestep="0.002" integrator="implicitfast" cone="elliptic" impratio="10"/>',
                      '<worldbody><geom name="floor" type="plane" pos="1.5 -1.5 0" size="1.5 1.5 0.1"/>'] + bodies +
                     scene.hand(3.0, 3.0, side_yaw, -0.03)) + "\n"


CARTON_XML = ('<body name="carton" pos="{} {} {}"><freejoint name="carton"/><geom name="carton" type="cylinder" '
              'size="0.0475 0.125" mass="1.99" friction="{} 0.005 0.0001" priority="1" condim="4"/></body>')


@unittest.skipUnless(HAVE_MUJOCO, "needs mujoco (pip install mujoco==3.17.0, Python >= 3.10)")
class FridgeWithEngineTests(unittest.TestCase):
    def model(self, xml, hand=(2.5, -2.5, 1.9, 0.0925)):
        m = mujoco.MjModel.from_xml_string(xml)
        d = mujoco.MjData(m)
        for j, v in zip(("robot_x", "robot_y", "robot_z", "robot_fl", "robot_fr"), hand + (hand[3],)):
            d.qpos[m.jnt_qposadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, j)]] = v
        d.ctrl[:] = hand
        mujoco.mj_forward(m, d)
        return m, d

    def read(self, m, d, seconds, target="carton", source="counter", dest="shelf"):
        from house_physics.provider import Reader
        r = Reader(m, target, source, dest)
        acc = r.new()
        for _ in range(int(round(seconds / m.opt.timestep))):
            mujoco.mj_step(m, d)
            r.step(d, acc)
        return r, acc

    def test_a_carton_released_2mm_above_a_shelf_passes_d1(self):
        xml = tiny(['<geom name="shelf" type="box" pos="1 -1 1.097" size="0.36 0.3 0.003"/>',
                    CARTON_XML.format(1, -1, 1.1 + 0.002 + 0.125, 0.5)])
        m, d = self.model(xml)
        r, acc = self.read(m, d, 1.0)
        rest = r.at_rest(d)
        got = trial.judge3(acc, rest, True, True, "counter", "shelf", "floor")
        self.assertTrue(got["D1"], got["D1_by_surface_m"])
        self.assertLess(acc["d1_by_geom"]["shelf"], 0.0213)
        self.assertTrue(got["S3"])

    def test_a_carton_driven_into_the_shelf_above_fails_d1(self):
        xml = tiny(['<geom name="shelf" type="box" pos="1 -1 1.097" size="0.36 0.3 0.003"/>',
                    '<geom name="shelf_above" type="box" pos="1 -1 1.391" size="0.36 0.3 0.003"/>',
                    CARTON_XML.format(1.36 + 0.0475 + 0.05, -1, 1.388 + 0.06 - 0.125, 0.5)])
        m, d = self.model(xml)
        d.qvel[0] = -1.2                                   # 1.2 m/s at the shelves, its top 6 cm above the gap
        mujoco.mj_forward(m, d)
        _, acc = self.read(m, d, 0.15)
        got = trial.judge3(acc, {"tilt_deg": 0.0, "table_support_frac": 1.0}, False, True, "counter", "shelf", "floor")
        self.assertFalse(got["D1"])
        self.assertIn("other", got["D1_fails_on"])
        self.assertGreater(acc["d1_by_geom"]["shelf_above"], 0.0213)

    def test_a_palm_driven_into_a_cabinet_wall_fails_h1(self):
        from house_physics.fridge_provider import h1_speeds
        xml = tiny(['<geom name="fridge_side_l" type="box" pos="1.0 -1.5 1.2" size="0.03 0.4 0.6"/>'])
        m, d = self.model(xml, hand=(1.3, -1.5, 1.2, 0.0925))
        names = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g) or "" for g in range(m.ngeom)]
        robot = {g for g, n in enumerate(names) if n.startswith("robot_")}
        speeds = {}
        for k in range(1, 501):                             # the gantry drives the hand 0.4 m west in 1 s
            d.ctrl[0] = 1.3 - 0.4 * min(1.0, k / 500.0)
            mujoco.mj_step(m, d)
            h1_speeds(d, robot, {names.index("fridge_side_l")}, names, speeds)
        ok, over = bridge.h1(speeds, 0.05)
        self.assertFalse(ok)
        self.assertEqual(over, ["fridge_side_l"])

    def test_the_side_grasp_lifts_the_carton(self):
        """The primitive (no HOUSE episode): pads at 40 % of the carton's height, 50 N per pad (normal), mu 0.5;
        lifted 0.3 m it stays in the hand."""
        xml = tiny(['<geom name="counter" type="box" pos="1 -1 0.45" size="0.3 0.3 0.45"/>',
                    CARTON_XML.format(1, -1, 0.9 + 0.125, 0.5)])
        m, d = self.model(xml, hand=(1.0, -1.0, 0.9 + 0.1, 0.0925))
        m.actuator_forcerange[3] = (-100.0, 100.0)
        z0 = float(d.xpos[1][2])
        for k in range(1, 1001):
            d.ctrl[3] = 0.0925 + (-0.03 - 0.0925) * min(1.0, k / 300.0)
            d.ctrl[2] = 1.0 + 0.3 * max(0.0, min(1.0, (k - 500) / 400.0))
            mujoco.mj_step(m, d)
        self.assertGreater(float(d.xpos[1][2]) - z0, 0.28)
