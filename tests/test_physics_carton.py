"""house_physics round 4, task C: a broth carton poured into a measuring jug by a gantry hand with a tilting wrist,
judged by HOUSE's unchanged check (house_physics/tasks.py, carton_provider.py, pour.py; seam v3.4). The first class is
standard library; the second needs mujoco (Python >= 3.10) and skips cleanly without it."""
import unittest

from house_physics import PHYSICAL, bridge, scene, tasks, trial
from house_sim.compiler import load_authored
from house_sim.tasks.runner import capture_run, make_env

try:
    import mujoco  # noqa: F401
    HAVE_MUJOCO = True
except ImportError:
    HAVE_MUJOCO = False

_BUILT = []


def task_c():
    if not _BUILT:
        _BUILT.append(tasks.built("C"))
    return _BUILT[0]


class CartonWithoutEngineTests(unittest.TestCase):
    def test_the_judge_is_the_authored_check(self):
        authored = load_authored()[0][tasks.C_SPEC]
        spec = tasks.c_spec()
        for key in tasks.CHECK_KEYS:
            self.assertEqual(spec.get(key), authored.get(key), key)
        b = task_c()
        self.assertEqual((b["bindings"]["carton"], b["bindings"]["cup"], b["bindings"]["counter"], b["bindings"]["amount_l"]),
                         ("generic_item_1", "generic_item_2", "counter_2", 0.2))

    def test_symbolic_verdicts(self):
        b = task_c()
        for plan, ok in (("reference", True), (tasks.C_WRONG[0], False), (tasks.C_WRONG[1], False), (tasks.C_WRONG[2], False)):
            env = make_env(b["config"], b["task"], b["seed"])
            capture_run(env, b["plans"][plan], b["bindings"])
            self.assertEqual(env.evaluate()["success"], ok, plan)

    def test_a_diverged_run_gets_no_verdict_and_its_own_class(self):
        """bridge.Diverged stops the plan like an unmapped result (no verdict), but the run is classed apart."""
        self.assertTrue(issubclass(bridge.Diverged, bridge.Unmapped))
        self.assertEqual(trial.verdict(None, bridge.Diverged("x"))[0]["failures"], ["no_verdict:Diverged"])
        log = [{"verb": "pick_up", "label": PHYSICAL, "outcome": {"status": "success"}},
               {"verb": "pour", "label": PHYSICAL, "diverged": "MuJoCo instability warnings {'BADQVEL': 1}"}]
        self.assertEqual(trial.classify(log, {"tilt_deg": 0.0}, None), "diverged")

    def test_the_tilting_hand_leaves_the_plate_alone(self):
        self.assertNotIn("robot_tilt", "\n".join(scene.hand(3.0, 3.0)))
        tilted = "\n".join(scene.hand(3.0, 3.0, None, -0.03, tilt=True))
        self.assertIn('joint name="robot_tilt"', tilted)
        self.assertIn('position name="robot_at"', tilted)


@unittest.skipUnless(HAVE_MUJOCO, "needs mujoco (pip install mujoco==3.17.0, Python >= 3.10)")
class CartonWithEngineTests(unittest.TestCase):
    def test_the_provider_builds(self):
        """Construction only (no HOUSE plan): the carton weighs its HOUSE tare plus its broth, held at its centre."""
        from house_physics.carton_provider import CartonProvider
        b = task_c()
        bb = b["bindings"]
        env = make_env(b["config"], b["task"], b["seed"])
        prov = CartonProvider(env, bb["carton"], bb["cup"], bb["counter"])
        self.assertEqual(prov.m.nu, 5)
        self.assertAlmostEqual(float(prov.m.body_mass[prov.body]), 0.05 + 0.95, places=6)
        self.assertAlmostEqual(prov.held_above, 0.12 - scene.value("pad_clear_m"))

    def test_blown_up_numerics_never_reach_house(self):
        """The peak free-body speed is read each step; past V_DIVERGED, or once MuJoCo warns of bad qpos/qvel/qacc
        (it then resets the state and runs on), the verb raises bridge.Diverged before any outcome is mapped."""
        from house_physics import provider
        from house_physics.carton_provider import CartonProvider
        b = task_c()
        bb = b["bindings"]
        env = make_env(b["config"], b["task"], b["seed"])
        prov = CartonProvider(env, bb["carton"], bb["cup"], bb["counter"])
        prov._check_stable({})                              # as built: stable
        prov.d.qvel[prov.va:prov.va + 3] = (3.0, 0.0, -4.0)
        prov._measure(prov._acc())
        self.assertAlmostEqual(prov.v_peak, 5.0)
        prov._check_stable({})                              # 5 m/s: a fall, not a blow-up
        prov.v_peak = provider.V_DIVERGED + 0.1
        with self.assertRaises(bridge.Diverged):
            prov._check_stable({})
        prov.v_peak = 0.0
        prov.d.warning[int(mujoco.mjtWarning.mjWARN_BADQVEL)].number = 1
        entry = {}
        with self.assertRaises(bridge.Diverged):
            prov._check_stable(entry)
        self.assertIn("BADQVEL", entry["diverged"])
