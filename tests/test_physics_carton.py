"""house_physics round 4, task C: a broth carton poured into a measuring jug by a gantry hand with a tilting wrist,
judged by HOUSE's unchanged check (house_physics/tasks.py, carton_provider.py, pour.py; seam v3.4). The first classes
are standard library; the last needs mujoco (Python >= 3.10) and skips cleanly without it."""
import importlib
import importlib.util
import sys
import types
import unittest
from unittest import mock

from house_physics import PHYSICAL, bridge, scene, tasks, trial
from house_sim.compiler import load_authored
from house_sim.tasks.runner import capture_run, make_env

try:
    import mujoco  # noqa: F401
    HAVE_MUJOCO = True
except ImportError:
    HAVE_MUJOCO = False

_BUILT = []


def provider_class(module, name):
    """A provider class, importable without the engine: what is not installed is an empty module, so only code that
    calls no engine function runs."""
    absent = {n: types.ModuleType(n) for n in ("mujoco", "numpy") if importlib.util.find_spec(n) is None}
    with mock.patch.dict(sys.modules, absent):
        return getattr(importlib.import_module("house_physics." + module), name)


def bare(cls, **state):
    """An instance without its engine scene, holding `state` and the step transactions."""
    prov = object.__new__(cls)
    prov.log, prov.frames = [], None
    vars(prov).update(state)
    prov.sync = bridge.StepSync(prov._snapshot, prov._restore)
    return prov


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


class UndoneStepTests(unittest.TestCase):
    """A step HOUSE rolls back after the provider simulated it leaves nothing behind in the provider."""

    def test_a_pour_house_refuses_leaves_the_carton_full(self):
        class Pouring(provider_class("carton_provider", "CartonProvider")):
            def __call__(self, ctx, verb, plan):        # the real pour's effects on the provider, without its engine
                if verb != "pour" or not self.sync.begin(ctx.env):
                    return None
                self.d["tilt"] = 80.0
                self.volume_l -= plan["want_l"]
                self.m.body_mass[self.body] = self.tare + self.volume_l
                self.log.append({"step": ctx.env.world.s["steps"], "verb": verb})
                return {"status": "success", "delivered_l": plan["want_l"], "spilled_l": 0.0}
        b = task_c()
        bb = b["bindings"]
        env = make_env(b["config"], b["task"], b["seed"])
        env.outcome_provider = prov = bare(Pouring, d={"tilt": 0.0}, body=1, tare=0.05, volume_l=0.95,
                                           m=types.SimpleNamespace(body_mass=[0.0, 1.0]))
        self.assertIsNone(capture_run(env, b["plans"]["reference"][:3], bb)[2])
        self.assertTrue(env.step("pick_up", target="salt_shaker_1")["ok"])
        prov.d["tilt"] = 1.0                                # set after the provider was built: a step starts from here
        pour = dict(target=bb["carton"], destination=bb["cup"], amount_l=bb["amount_l"], rate="slow")
        refused = env.step("pour", hold_lid=True, **pour)
        self.assertEqual((refused["ok"], refused["message"]), (False, "Holding the lid needs a free hand"))
        prov.sync.end(env)
        carton = env.world.s["entities"][bb["carton"]]
        self.assertEqual((carton["liquid_l"], prov.volume_l, prov.m.body_mass[1], prov.d["tilt"]),
                         (0.95, 0.95, 1.0, 1.0))
        self.assertTrue(prov.log[-1]["undone"])
        self.assertTrue(env.step("pour", **pour)["ok"])     # the pour HOUSE keeps stays poured
        prov.sync.end(env)
        self.assertAlmostEqual(prov.volume_l, 0.75)
        self.assertAlmostEqual(prov.m.body_mass[1], 0.8)
        self.assertNotIn("undone", prov.log[-1])

    def test_a_close_house_refuses_leaves_the_jar_to_be_moved(self):
        prov = bare(provider_class("door_provider", "DoorProvider"), d="in the bin", v_peak=0.5, shelf=None,
                    dest_geom=None, ignore={3}, teleported=None, frames=["f1"])
        start = prov._snapshot()
        env = types.SimpleNamespace(world=types.SimpleNamespace(s={"steps": 0}), _history=[])
        for kept in (False, True):
            env.world.s["steps"] += 1
            self.assertTrue(prov.sync.begin(env))
            prov.d, prov.v_peak, prov.shelf, prov.dest_geom = "on the shelf", 0.9, 1, "fridge_shelf_1"
            prov.ignore.add(7)
            prov.teleported = [1.0, 2.0, 1]
            prov.frames.append("f2")
            moved = prov._snapshot()
            env._history.append({"ok": kept})
            prov.sync.end(env)
            self.assertEqual(prov._snapshot(), moved if kept else start)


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

    def test_a_simulated_pour_house_refuses_is_undone(self):
        from house_physics.carton_provider import CartonProvider
        b = task_c()
        bb = b["bindings"]
        env = make_env(b["config"], b["task"], b["seed"])
        prov = CartonProvider(env, bb["carton"], bb["cup"], bb["counter"], frames=[])
        env.outcome_provider = prov
        self.assertIsNone(capture_run(env, b["plans"]["reference"][:3], bb)[2])
        prov.sync.end(env)
        env.outcome_provider = None                         # the other hand is filled by HOUSE's rule
        self.assertTrue(env.step("pick_up", target="salt_shaker_1")["ok"])
        env.outcome_provider = prov

        def state():
            return (prov.state_sha256(), float(prov.d.time), prov.v_peak, prov.volume_l,
                    float(prov.m.body_mass[prov.body]), len(prov.frames))
        before = state()
        refused = env.step("pour", target=bb["carton"], destination=bb["cup"], amount_l=bb["amount_l"], hold_lid=True)
        self.assertEqual((refused["ok"], refused["message"]), (False, "Holding the lid needs a free hand"))
        self.assertGreater(prov.d.time, before[1])          # it was simulated
        prov.sync.end(env)
        self.assertEqual(state(), before)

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
