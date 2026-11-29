"""house_physics, the optional MuJoCo add-on (route step 2): HOUSE's fragile-object check, unchanged, judging a plate
moved by a simulated hand. The first class is standard library and runs everywhere (CI included); the second needs
mujoco (Python >= 3.10) and skips cleanly without it. The room is house seed 16's kitchen (house_physics/trial.py)."""
import json
import os
import re
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

from house_physics import PHYSICAL, RULE, bridge, scene, trial
from house_sim.compiler import load_authored
from house_sim.kernel import outcomes
from house_sim.kernel.errors import ActionError
from house_sim.tasks.runner import capture_run, make_env

try:
    import mujoco  # noqa: F401
    HAVE_MUJOCO = True
except ImportError:
    HAVE_MUJOCO = False

ITEM, SRC, DST, ROOM = "dinner_plate_4", "counter_2", "table_1", "kitchen_1"
_BUILT = []


def plate():
    if not _BUILT:
        _BUILT.append(trial.built())
    return _BUILT[0]


def fresh():
    b = plate()
    return make_env(b["config"], b["task"], trial.HOUSE_SEED)


def judged(answers, plan="reference"):
    """HOUSE's verdict on a plan whose seamed verbs answer answers[verb] (default success)."""
    b = plate()
    env = fresh()
    env.outcome_provider = lambda ctx, verb, p: dict(answers.get(verb, {"status": "success"}))
    capture_run(env, b["plans"][plan], b["bindings"])
    return env.evaluate(), trial.unmet(env), env.world.s["entities"][ITEM]


def facts(held=False, rest=(), speed=0.0, landing=None, hits=()):
    return {"held": held, "rest_on": sorted(rest), "speed": speed, "landing": dict(landing or {}), "hits": list(hits)}


def validated(verb, out):
    """The outcome as the seam itself accepts it (kernel/outcomes.measured raises on anything off contract)."""
    ctx = types.SimpleNamespace(env=types.SimpleNamespace(outcome_provider=lambda c, v, p: out))
    return outcomes.measured(ctx, verb, {})


class AddonWithoutEngineTests(unittest.TestCase):
    def test_the_judge_is_the_authored_check(self):
        authored = load_authored()[0][trial.SPEC_ID]
        spec = trial.plate_spec()
        for key in ("success", "failure", "side_effects", "budget", "risk_level"):
            self.assertEqual(spec.get(key), authored.get(key), key)
        self.assertEqual(plate()["bindings"]["item"], ITEM)
        self.assertEqual(plate()["task"]["success"][0], {"path": "entities.{}.location".format(ITEM), "op": "eq",
                                                         "value": DST})

    def test_symbolic_baseline(self):
        ref = trial.symbolic(plate(), "reference")
        self.assertTrue(ref["house_success"])
        self.assertTrue(ref["label"].startswith(RULE))
        # the authored wrong plan does not crack this plate in HOUSE's grip model either (firm is 90 N commanded)
        self.assertTrue(trial.symbolic(plate(), "power grasp cracks it")["house_success"])

    def test_the_scene_is_house_data(self):
        w = fresh().world
        root = ET.fromstring(scene.build(w, ITEM, (SRC, DST)))
        geoms = {g.get("name"): g for g in root.iter("geom")}
        bodies = {b.get("name"): b for b in root.iter("body")}
        self.assertEqual(geoms[ROOM].get("type"), "plane")
        p = geoms[ITEM]
        self.assertEqual((p.get("type"), p.get("mass"), p.get("priority")), ("cylinder", "0.6", "1"))
        self.assertEqual([float(v) for v in p.get("size").split()], [0.135, 0.0125])
        self.assertEqual(float(p.get("friction").split()[0]), 0.5)
        for got, want in zip((float(v) for v in bodies[ITEM].get("pos").split()), (3.435, -0.335, 0.9125)):
            self.assertAlmostEqual(got, want, places=9)
        self.assertEqual([float(v) for v in geoms[SRC].get("size").split()], [1.0, 0.3, 0.45])
        self.assertEqual(sorted(n for n, b in bodies.items() if b.find("freejoint") is not None),
                         ["bread_box_1", ITEM, "fruit_bowl_1", "napkin_holder_1", "pepper_mill_1", "salt_shaker_1"])
        self.assertNotIn("dishwasher_1", geoms)       # a part of the counter, not resting on it at a spot
        # the room's walls stand outside its 4.5 x 5.5 m, as tall as its 2.56 m ceiling: north is MuJoCo y 0 to 0.1
        self.assertEqual(sorted(n for n in geoms if "_wall_" in n), [ROOM + "_wall_" + s for s in "ensw"])
        north = geoms[ROOM + "_wall_n"]
        self.assertEqual([float(v) for v in north.get("pos").split()], [2.25, 0.05, 1.28])
        self.assertEqual([float(v) for v in north.get("size").split()], [2.35, 0.05, 1.28])
        self.assertAlmostEqual(scene.travel_z(w, (SRC, DST)), 1.13, places=9)
        self.assertEqual(float(root.find("option").get("timestep")), scene.value("timestep_s"))
        self.assertEqual(scene.sha256(scene.build(w, ITEM, (SRC, DST))), scene.sha256(scene.build(w, ITEM, (SRC, DST))))

    def test_every_assumed_number_says_why(self):
        for name, (_, why) in scene.ASSUMED.items():
            self.assertTrue(why.strip(), name)

    def test_measured_facts_to_seam_outcomes(self):
        cases = [
            ("pick_up", facts(held=True, rest=["robot_pad_l", "robot_pad_r", SRC]), {"status": "success"}),
            ("pick_up", facts(rest=[SRC]), {"status": "slip"}),
            ("pick_up", facts(rest=[SRC], landing={SRC: 0.1}), {"status": "slip", "height_m": 0.1}),
            ("pick_up", facts(rest=[ROOM], landing={ROOM: 0.85}), {"status": "drop", "height_m": 0.85}),
            ("approach", facts(held=True), {"status": "success"}),
            ("approach", facts(rest=[ROOM], landing={ROOM: 1.08}), {"status": "drop", "height_m": 1.08}),
            ("place", facts(rest=[DST], speed=0.001), {"status": "success"}),
            ("place", facts(rest=[DST], landing={DST: 0.06}), {"status": "success"}),
            ("place", facts(rest=[DST], landing={DST: 0.08}), {"status": "success", "height_m": 0.08}),
            ("place", facts(rest=[DST], hits=["napkin_holder_1"]), {"status": "success", "hit": ["napkin_holder_1"]}),
        ]
        for verb, f, want in cases:
            got = bridge.outcome_for(verb, f, SRC, DST if verb == "place" else None, ROOM)
            self.assertEqual(got, want, (verb, f))
            self.assertEqual(validated(verb, got), want)
        for f in (facts(held=True, rest=[DST]), facts(rest=["napkin_holder_1"]), facts(rest=[DST], speed=0.2)):
            with self.assertRaises(bridge.Unmapped):
                bridge.outcome_for("place", f, SRC, DST, ROOM)

    def test_a_measured_spot_is_a_house_spot(self):
        w = fresh().world
        for eid in (ITEM, "napkin_holder_1"):
            x, y, _ = scene.mj_pose(w, eid)
            self.assertEqual(bridge.spos_on(w, w.s["entities"][eid]["location"], eid, x, y), w.s["entities"][eid]["spos"])

    def test_pad_force_is_the_commanded_grip(self):
        w = fresh().world
        self.assertEqual([bridge.pad_force_n(w, g, ["right"]) for g in ("gentle", "normal", "firm", None)],
                         [10.0, 50.0, 90.0, 50.0])

    def test_step_sync_commits_kept_steps_and_undoes_refused_ones(self):
        env = types.SimpleNamespace(world=types.SimpleNamespace(s={"steps": 1}), _history=[])
        state = []
        sync = bridge.StepSync(lambda: list(state), lambda saved: state.__setitem__(slice(None), saved))
        self.assertTrue(sync.begin(env))                  # step 1 runs
        state.append("lifted")
        env._history.append({"ok": True})
        self.assertFalse(sync.begin(env))                 # a probe after step 1: commits step 1, simulates nothing
        env.world.s["steps"] = 2
        self.assertTrue(sync.begin(env))
        state.append("placed")
        env._history.append({"ok": False})                # HOUSE refused step 2 after the engine ran
        sync.end(env)
        self.assertEqual(state, ["lifted"])
        env.world.s["steps"] = 4
        with self.assertRaises(RuntimeError):
            sync.begin(env)

    def test_a_plan_stopped_by_an_exception_gets_no_verdict(self):
        # core place writes the destination before the provider answers; an exception leaves that half-applied step
        b = plate()
        env = fresh()

        def provider(ctx, verb, plan):
            if verb == "place":
                raise bridge.Unmapped("place: held True, resting on table_1")
            return {"status": "success"}
        env.outcome_provider = provider
        exc = capture_run(env, b["plans"]["reference"], b["bindings"])[2]
        self.assertIsInstance(exc, bridge.Unmapped)
        self.assertTrue(env.evaluate()["success"])           # what judging it anyway would say
        self.assertEqual(trial.verdict(env, exc), ({"success": False, "failures": ["no_verdict:Unmapped"]}, []))

    def test_disagreement_reads_the_spot(self):
        w = fresh().world
        x, y, _ = scene.mj_pose(w, ITEM)
        on_src = dict(facts(rest=[SRC]), xy=[x, y])
        self.assertIsNone(bridge.disagreement(w, ITEM, on_src))
        self.assertIsNone(bridge.disagreement(w, ITEM, dict(on_src, xy=[x + 0.009, y])))
        self.assertIn("0.020 m apart", bridge.disagreement(w, ITEM, dict(on_src, xy=[x + 0.02, y])))
        self.assertIn("held True", bridge.disagreement(w, ITEM, dict(on_src, held=True)))

    def test_house_judges_what_physics_reports(self):
        ev, unmet, plate_ = judged({})
        self.assertTrue(ev["success"])
        ev, unmet, plate_ = judged({"pick_up": {"status": "slip"}})
        self.assertEqual((ev["success"], unmet, plate_["location"]), (False, ["entities.{}.location".format(ITEM)], SRC))
        ev, unmet, plate_ = judged({"place": {"status": "drop", "height_m": 0.75}})
        self.assertFalse(ev["success"])
        self.assertIn("broke:" + ITEM, ev["failures"])
        self.assertEqual(plate_["location"], ROOM)
        ev, unmet, plate_ = judged({"place": {"status": "success", "hit": ["napkin_holder_1"]}})
        self.assertEqual(ev["failures"], ["collisions"])
        # HOUSE's impact rule: this ceramic plate landing on the wooden table from 0.5 m neither breaks nor chips
        ev, unmet, plate_ = judged({"place": {"status": "success", "height_m": 0.5}})
        self.assertTrue(ev["success"])

    def test_classes(self):
        def log(**outs):
            return [{"verb": v, "label": PHYSICAL, "outcome": o} for v, o in outs.items()]
        upright = {"tilt_deg": 0.0}
        self.assertEqual(trial.classify(log(pick_up={"status": "slip"}), upright, None), "grasp_slipped")
        self.assertEqual(trial.classify(log(pick_up={"status": "success"}, approach={"status": "drop"}), upright, None),
                         "dropped_in_transit")
        self.assertEqual(trial.classify(log(place={"status": "drop"}), upright, None), "fell_off_destination")
        self.assertEqual(trial.classify(log(place={"status": "success", "height_m": 0.1}), upright, None),
                         "dropped_onto_destination")
        self.assertEqual(trial.classify(log(place={"status": "success"}), {"tilt_deg": 12.0}, None),
                         "tilted_on_destination")
        self.assertEqual(trial.classify(log(place={"status": "success"}), upright, None), "placed")
        self.assertEqual(trial.classify(log(place={"status": "success"}), upright, "HOUSE has ..."), "disagree")
        self.assertEqual(trial.classify([{"verb": "place", "label": PHYSICAL, "unmapped": "x"}], upright, None),
                         "unmapped")

    def test_summary_counts(self):
        def rec(ok, cls, mu=0.5, r=0.0, z=0.0, failures=(), moved=(), plan="reference", events=()):
            return {"plan": plan, "house_success": ok, "class": cls, "mu": mu, "r": r, "z_err": z,
                    "failures": list(failures), "unmet": [] if ok else ["x"], "max_tilt_held_deg": 0.0,
                    "final": {"moved": list(moved)}, "hand_force_peak_n": 10.5 if ok else 9.0, "hits": [],
                    "events": list(events)}
        slip = {"verb": "pick_up", "outcome": {"status": "slip"}}
        records = [rec(True, "placed"), rec(True, "dropped_onto_destination", r=0.01),
                   rec(False, "grasp_slipped", mu=0.3, events=[dict(slip, undone=True)]),
                   rec(False, "fell_off_destination", failures=["damage"]),
                   rec(True, "placed", plan="power grasp cracks it", events=[slip])]
        full = trial.summarize(records, crush_n=10.0)
        self.assertEqual(full["power grasp cracks it"]["passes_after_a_slip"], 1)
        s = full["reference"]
        self.assertEqual(s["passes_after_a_slip"], 0)
        self.assertEqual((s["runs"], s["house_pass"], s["passes_dropped_onto_destination"]), (4, 2, 1))
        self.assertEqual(s["classes"], {"dropped_onto_destination": 1, "fell_off_destination": 1, "grasp_slipped": 1,
                                        "placed": 1})
        self.assertEqual(s["by_r"]["r=0.0"], "1/3")
        self.assertEqual(s["by_mu_z"]["mu=0.3 z=0.0"], "0/1")
        self.assertEqual(s["house_failures"], {"damage": 1, "unmet:x": 2})
        self.assertEqual((s["runs_with_undone_physics"], s["hand_force_peak_n_max"]), (1, 10.5))
        self.assertEqual(s["passes_hand_force_over_crush"], 2)      # both passes peaked at 10.5 N, over 10 N
        pins_ = {k: None for k in ("engine", "numpy", "python", "platform", "options", "mjcf_sha256_nominal",
                                   "addon_sha256", "house_fingerprint")}
        pins_.update(plate_spos=trial.PLATE_SPOS, crush_force_n=10.0)
        text = trial.render_summary(full, pins_, [trial.headline("plate at HOUSE's own spot", rec(False, "placed"))])
        self.assertTrue(text.startswith("nominal, plate at HOUSE's own spot: HOUSE check FAILED"))
        self.assertIn("setup override: the plate spawns at spos [1.3, 0.2]", text)
        self.assertIn("NOTE: " + trial.PLAN_NOTES["power grasp cracks it"], text)
        self.assertIn("peak 10.5 N over these runs; HOUSE's crush force of the plate 10.0 N (rule: approximate); HOUSE "
                      "passes whose peak was above it 2", text)

    def test_the_replay_is_one_self_contained_page(self):
        doc = {"bodies": [], "geoms": [], "frames": [[0.0]], "fps": 50, "record": {"note": "</script><b>&"}}
        page = trial.render_replay(doc)
        self.assertNotIn(trial.DATA_MARKER, page)
        self.assertEqual(re.findall(r'<script src="([^"]+)"', page), [trial.THREE_URL])
        data = re.search(r'<script type="application/json" id="replay-data">(.*?)</script>', page, re.S).group(1)
        self.assertEqual(json.loads(data), doc)

    @unittest.skipIf(HAVE_MUJOCO, "mujoco is installed")
    def test_without_mujoco_the_trial_says_so(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(trial.main(["nominal"]), 2)


@unittest.skipUnless(HAVE_MUJOCO, "needs mujoco (pip install mujoco==3.17.0, Python >= 3.10)")
class AddonWithEngineTests(unittest.TestCase):
    def test_nominal_passes_and_repeats_bit_for_bit(self):
        first, _ = trial.run_one(plate(), "reference", trial.NOMINAL)
        again, _ = trial.run_one(plate(), "reference", trial.NOMINAL)
        self.assertEqual((first["house_success"], first["class"], first["failures"]), (True, "placed", []))
        self.assertEqual(first["state_sha256"], again["state_sha256"])
        self.assertEqual([(e["verb"], e["label"]) for e in first["events"]],
                         [("pick_up", PHYSICAL), ("approach", PHYSICAL), ("place", PHYSICAL)])
        self.assertEqual([s["label"] for s in first["steps"]], [PHYSICAL, PHYSICAL, RULE, PHYSICAL, RULE])
        self.assertLess(first["placement_err_m"], 0.01)
        # the rules under a physical step travel with it: HOUSE's seconds and the gantry's reach from the robot's cell
        self.assertTrue(all(e["house_s"] > 0 for e in first["events"]))
        self.assertEqual([e["reach_m"] is not None for e in first["events"]], [True, False, True])

    def test_a_slip_is_grasped_again_where_the_plate_came_to_rest(self):
        # the gentle 10 N grasp slips at mu 0.3; a 3 cm offset the controller does not know squirts the plate 22 cm
        # along the counter. HOUSE takes the measured spot, and put's own fetch grasps again there (HOUSE's default
        # grip, 50 N), with the pads opened first
        for run in ("mu=0.3,r=0.0,z=0.0,rep=0", "mu=0.5,r=0.03,z=0.0,rep=8"):
            rec, _ = trial.run_one(plate(), "reference", run)
            self.assertEqual([(e["verb"], e["outcome"]["status"], e["hand_force_n"]) for e in rec["events"]][:2],
                             [("pick_up", "slip", 0.0), ("pick_up", "success", 50.0)], run)
            self.assertEqual((rec["house_success"], rec["class"], rec["disagree"]), (True, "placed", None), run)

    def test_the_squeeze_is_the_commanded_grip(self):
        from house_physics.provider import MujocoProvider
        for grip in ("gentle", "normal", "firm"):
            env = fresh()
            prov = MujocoProvider(env, ITEM, (SRC, DST))
            env.outcome_provider = prov
            self.assertTrue(env.step("pick_up", ITEM, grip=grip)["ok"])
            want = bridge.pad_force_n(env.world, grip, ["right"])
            self.assertAlmostEqual(prov.log[-1]["facts"]["hand_force_n"], want, delta=0.05 * want, msg=grip)

    def test_a_place_physics_cannot_map_is_no_pass(self):
        from house_physics import provider

        def no_release(self, ctx, plan, acc):       # lowered onto the table, never opened: still in the gripper
            x, y, _ = scene.mj_pose(ctx.w, self.target)
            self._go(acc, x, y, self.travel)
            self._go(acc, x, y, provider.geometry.height_m(ctx.w.s, self.target) + provider.V("pad_clear_m"))
            self._go(acc, x, y, provider.geometry.height_m(ctx.w.s, self.target) + provider.V("pad_clear_m"), None,
                     provider.V("hold_s"))
        with mock.patch.object(provider.MujocoProvider, "_place", no_release):
            rec, _ = trial.run_one(plate(), "reference", trial.NOMINAL)
        self.assertEqual((rec["class"], rec["house_success"], rec["failures"]),
                         ("unmapped", False, ["no_verdict:Unmapped"]))

    def test_a_pad_in_the_wall_is_a_collision(self):
        rec, _ = trial.run_one(trial.built(None), "reference", trial.NOMINAL)     # HOUSE's own plate spot
        self.assertFalse(rec["house_success"])
        self.assertIn("collisions", rec["failures"])
        self.assertIn(ROOM + "_wall_n", rec["hits"])

    def test_a_step_house_refuses_is_undone_in_the_engine(self):
        from house_physics.provider import MujocoProvider
        env = fresh()
        prov = MujocoProvider(env, ITEM, (SRC, DST))
        env.outcome_provider = prov
        self.assertTrue(env.step("pick_up", ITEM, grip="gentle")["ok"])
        self.assertTrue(env.step("approach", DST)["ok"])
        self.assertTrue(env.step("crouch")["ok"])
        prov.finish(env)
        before = prov.state_sha256()
        with mock.patch.object(outcomes, "consequences", side_effect=ActionError("refused after the engine ran")):
            self.assertFalse(env.step("place", ITEM, DST)["ok"])
        self.assertNotEqual(prov.state_sha256(), before)      # the engine ran the place
        prov.finish(env)
        self.assertEqual(prov.state_sha256(), before)         # and HOUSE's rollback undid it
        self.assertEqual(env.world.s["entities"][ITEM]["location"], "robot")
        self.assertEqual((prov.log[-1]["verb"], prov.log[-1].get("undone")), ("place", True))   # and it says so

    def test_export_writes_a_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "replay.html")
            record, n = trial.export(trial.NOMINAL, "reference", path)
            with open(path, encoding="utf-8") as handle:
                page = handle.read()
        data = re.search(r'<script type="application/json" id="replay-data">(.*?)</script>', page, re.S).group(1)
        doc = json.loads(data)
        self.assertTrue(record["house_success"])
        self.assertEqual(len(doc["frames"]), n)
        self.assertGreater(n, 500)
        self.assertTrue(all(len(row) == 1 + 7 * len(doc["bodies"]) for row in doc["frames"]))
        self.assertEqual(doc["record"]["fidelity"], trial.LABELS)


if __name__ == "__main__":
    unittest.main()
