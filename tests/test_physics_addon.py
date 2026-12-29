"""house_physics, the optional MuJoCo add-on (route step 2): HOUSE's fragile-object check, unchanged, judging a plate
moved by a simulated hand. The first class is standard library and runs everywhere (CI included); the second needs
mujoco (Python >= 3.10) and skips cleanly without it. The room is house seed 16's kitchen (house_physics/trial.py)."""
import json
import math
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
GOAL = "manipulation.results.set_down.ok"       # upright, its whole base on the table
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
        self.assertEqual(plate()["task"]["success"][0], {"path": GOAL, "op": "is_true", "value": True})
        goal = fresh().world.s["manipulation"]["goals"]["set_down"]["items"][ITEM]
        self.assertEqual((goal["location"], goal["relation"], goal["lies_as"][0]), (DST, "on", "upright"))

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
        self.assertEqual(env.world.s["entities"][ITEM]["location"], DST)     # what judging it anyway would see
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
        self.assertEqual((ev["success"], unmet, plate_["location"]), (False, [GOAL], SRC))
        ev, unmet, plate_ = judged({"place": {"status": "drop", "height_m": 0.75}})
        self.assertFalse(ev["success"])
        self.assertIn("broke:" + ITEM, ev["failures"])
        self.assertEqual(plate_["location"], ROOM)
        ev, unmet, plate_ = judged({"place": {"status": "success", "hit": ["napkin_holder_1"]}})
        self.assertEqual(ev["failures"], ["collisions"])
        # HOUSE's impact rule: this ceramic plate landing on the wooden table from 0.5 m neither breaks nor chips; the
        # house ledger still charges the drop
        ev, unmet, plate_ = judged({"place": {"status": "success", "height_m": 0.5}})
        self.assertEqual((unmet, ev["failures"]), ([], ["house.damaged:{}.fell".format(ITEM)]))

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
        rolled_back = [dict(e, undone=True) for e in log(place={"status": "success"})]
        self.assertEqual(trial.classify(rolled_back, upright, None), "not_placed")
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
        pins_ = {k: None for k in ("engine", "numpy", "python", "platform", "options", "timestep_s_as_run",
                                   "round2_options", "mjcf_sha256_nominal", "addon_sha256", "house_fingerprint")}
        pins_.update(plate_spos=trial.PLATE_SPOS, crush_force_n=10.0)
        text = trial.render_summary(full, pins_, [trial.headline("plate at HOUSE's own spot", rec(False, "placed"))])
        self.assertTrue(text.startswith("nominal, plate at HOUSE's own spot: HOUSE check FAILED"))
        self.assertIn("setup override: the plate spawns at spos [1.3, 0.2]", text)
        self.assertIn("NOTE: " + trial.PLAN_NOTES["power grasp cracks it"], text)
        self.assertIn("peak 10.5 N over these runs; HOUSE's crush force of the plate 10.0 N (rule: approximate); HOUSE "
                      "passes whose peak was above it 2", text)

    def test_the_replay_is_one_file_whose_only_fetch_is_three_js(self):
        doc = {"bodies": [], "geoms": [], "frames": [[0.0]], "fps": 50, "record": {"note": "</script><b>&"}}
        page = trial.render_replay(doc)
        self.assertNotIn(trial.DATA_MARKER, page)
        self.assertEqual(re.findall(r'<script src="([^"]+)"', page), [trial.THREE_URL])
        data = re.search(r'<script type="application/json" id="replay-data">(.*?)</script>', page, re.S).group(1)
        self.assertEqual(json.loads(data), doc)

    def test_the_replay_carries_the_firm_plans_notes(self):
        firm = trial.replay_notes("power grasp cracks it")
        self.assertEqual(firm["plan"], trial.PLAN_NOTES["power grasp cracks it"])
        self.assertIn("S1-S3 measure handling, not that error", firm["round2"])
        self.assertIn("D1, S3 and S4 measure handling, not that error", firm["round3"])
        self.assertEqual(trial.replay_notes("reference"), {})

    # ----- round 2 (house_physics/prereg_round2.json), without the engine ---------------------------------------
    def test_round2_reads_the_frozen_thresholds(self):
        self.assertEqual(trial.prereg_sha256(), "9fe49ca4b19c064b71ce244b9f177445bb9f66ae7cc66e64183467df04ed421a")
        self.assertEqual(trial.LIMITS, {"S1": {"h_KE_max_m": 0.0213}, "S2": {"theta_max_deg": 10.0},
                                        "S3": {"tilt_max_deg": 2.0, "table_support_frac_min": 0.95}})

    def test_round2_judge_passes_and_fails_each_check(self):
        def judged2(house=True, on_dest=True, rest=None, **q):
            base = {"h_KE_m": 0.0201, "h_by_geom": {DST: 0.0201}, "theta_carry_deg": 9.9, "carry_steps": 5}
            base.update(q)
            got = trial.judge(base, rest or {"tilt_deg": 0.05, "table_support_frac": 0.999}, on_dest, house, SRC, DST)
            return got["S1"], got["S2"], got["S3"], got["strict"]
        self.assertEqual(judged2(), (True, True, True, True))
        self.assertEqual(judged2(house=False), (True, True, True, False))          # HOUSE's verdict comes first
        self.assertEqual(judged2(h_KE_m=0.0213)[0], True)                          # the thresholds are inclusive
        self.assertEqual(judged2(h_KE_m=0.0214), (False, True, True, False))
        self.assertEqual(judged2(theta_carry_deg=10.0)[1], True)
        self.assertEqual(judged2(theta_carry_deg=10.01), (True, False, True, False))
        self.assertEqual(judged2(carry_steps=0), (True, None, True, False))         # never carried: not applicable
        self.assertEqual(judged2(rest={"tilt_deg": 2.01, "table_support_frac": 1.0}), (True, True, False, False))
        self.assertEqual(judged2(rest={"tilt_deg": 0.0, "table_support_frac": 0.949}), (True, True, False, False))
        self.assertEqual(judged2(on_dest=False), (True, True, None, False))
        got = trial.judge({"h_KE_m": 0.03, "h_by_geom": {SRC: 0.03, "napkin_holder_1": 0.025, DST: 0.01},
                           "theta_carry_deg": 0.0, "carry_steps": 1}, {"tilt_deg": 0, "table_support_frac": 1}, True,
                          True, SRC, DST)
        self.assertEqual((got["S1_fails_on"], got["S1_by_surface_m"]),
                         (["other", "source"], {"table": 0.01, "source": 0.03, "other": 0.025}))

    def test_s4_is_beside_strict_never_in_it(self):
        def s4(moved=None, tilt=None, house=True):
            q = {"h_KE_m": 0.0, "h_by_geom": {}, "theta_carry_deg": 0.0, "carry_steps": 1,
                 "others_moved_m": moved or {}, "others_tilt_deg": tilt or {}}
            got = trial.judge(q, {"tilt_deg": 0.0, "table_support_frac": 1.0}, True, house, SRC, DST)
            return got["S4"], got["S4_items"], got["strict"], got["strict_s4"]
        self.assertEqual(trial.S4_LIMITS, {"moved_max_m": 0.002, "tilt_max_deg": 2.0})
        self.assertEqual(s4(), (True, [], True, True))                       # nothing else in the scene
        self.assertEqual(s4({"salt_shaker_1": 0.002}, {"salt_shaker_1": 2.0}), (True, [], True, True))   # inclusive
        self.assertEqual(s4({"salt_shaker_1": 0.0021, "fruit_bowl_1": 0.0}), (False, ["salt_shaker_1"], True, False))
        self.assertEqual(s4(tilt={"pepper_mill_1": 89.0}), (False, ["pepper_mill_1"], True, False))
        self.assertEqual(s4(house=False), (True, [], False, False))

    # ----- round 3 (house_physics/prereg_round3.json), without the engine ---------------------------------------
    def test_round3_reads_its_frozen_prereg(self):
        with open(os.path.join(os.path.dirname(trial.__file__), "prereg_round3_sha256.txt"), encoding="utf-8") as handle:
            anchor = handle.read().split()[0]
        self.assertEqual(trial.prereg_sha256(trial.PREREG3_PATH), anchor)
        self.assertEqual(trial.LIMITS3, {"D1": {"h_max_m": 0.0213}, "S3": {"tilt_max_deg": 2.0, "table_support_frac_min": 0.95},
                                         "S4": {"moved_max_m": 0.002, "tilt_max_deg": 2.0}})
        self.assertEqual(trial.prereg_sha256(), "9fe49ca4b19c064b71ce244b9f177445bb9f66ae7cc66e64183467df04ed421a")

    def test_round3_gate(self):
        def judged3(house=True, on_dest=True, rest=None, **q):
            base = {"d1_by_geom": {DST: 0.0213}, "theta_carry_deg": 30.0, "carry_steps": 5, "others_moved_m": {},
                    "others_tilt_deg": {}, "squirt_m": 0.2, "squirt_speed_mps": 1.0}
            base.update(q)
            got = trial.judge3(base, rest or {"tilt_deg": 0.0, "table_support_frac": 1.0}, on_dest, house, SRC, DST)
            return got["D1"], got["S3"], got["S4"], got["strict3"]
        # S2 (30 deg here) and a 20 cm squirt are reported, never gating; the D1 threshold is inclusive
        self.assertEqual(judged3(), (True, True, True, True))
        base = {"d1_by_geom": {}, "theta_carry_deg": 0.0, "carry_steps": 5, "others_moved_m": {}, "others_tilt_deg": {},
                "squirt_m": 0.2, "squirt_speed_mps": 1.0}
        self.assertEqual(trial.judge3(base, {"tilt_deg": 0.0, "table_support_frac": 1.0}, True, True, SRC, DST)
                         ["strict3_no_squirt"], False)              # the secondary rate beside strict3, never the headline
        self.assertEqual(judged3(house=False), (True, True, True, False))
        self.assertEqual(judged3(d1_by_geom={DST: 0.0214}), (False, True, True, False))
        self.assertEqual(judged3(d1_by_geom={SRC: 0.03})[0], False)
        self.assertEqual(judged3(rest={"tilt_deg": 2.01, "table_support_frac": 1.0}), (True, False, True, False))
        self.assertEqual(judged3(on_dest=False), (True, None, True, False))
        self.assertEqual(judged3(others_moved_m={"bread_box_1": 0.0021}), (True, True, False, False))
        got = trial.judge3({"d1_by_geom": {SRC: 0.03, "napkin_holder_1": 0.025, DST: 0.01}, "theta_carry_deg": 30.0,
                            "carry_steps": 5, "others_moved_m": {}, "others_tilt_deg": {}, "squirt_m": 0.0,
                            "squirt_speed_mps": 0.0}, {"tilt_deg": 0, "table_support_frac": 1}, True, True, SRC, DST)
        self.assertEqual((got["D1_fails_on"], got["D1_by_surface_m"], got["S2"]),
                         (["other", "source"], {"table": 0.01, "source": 0.03, "floor": 0.0, "other": 0.025}, False))

    def test_round3_summary_and_scored_predictions(self):
        def rec(run, ok, d1=True, s3=True, s4=True, fails_on=(), s2=True, squirt=0.0, slipped=False, mu=0.5, z=0.0):
            r3 = {"D1": d1, "S3": s3, "S4": s4, "S2": s2, "D1_fails_on": list(fails_on), "squirt_m": squirt,
                  "squirt_speed_mps": 10 * squirt, "strict3": bool(ok and d1 and s3 is True and s4),
                  "strict3_no_squirt": bool(ok and d1 and s3 is True and s4 and squirt <= 0.05)}
            events = [{"verb": "pick_up", "outcome": {"status": "slip" if slipped else "success"}}]
            return {"plan": trial.PLANS[1], "run": run, "house_success": ok, "mu": mu, "z_err": z, "r": 0.01,
                    "events": events, "round3": r3, "round2": {"readers": {"identity_mps": 1e-16}}}
        records = [rec("a", True, squirt=0.2, slipped=True), rec("b", True, d1=False, fails_on=["table"]),
                   rec("c", True, d1=False, s3=False, fails_on=["other"]), rec("d", True, s4=False, s2=False),
                   rec("e", True, s2=False, squirt=0.06), rec("f", False, s3=None)]
        s = trial.summarize_round3(records)[trial.PLANS[1]]
        self.assertEqual((s["runs"], s["house_pass"], s["strict3_pass"]), (6, 5, 2))
        self.assertEqual(s["fail_of_house_passes"], {"D1": 2, "S3": 1, "S4": 1})
        self.assertEqual(s["D1_fail_of_house_passes_by_surface"], {"table": 1, "source": 0, "floor": 0, "other": 1})
        self.assertEqual(s["unique_removals"], {"D1": 1, "S3": 0, "S4": 1})
        self.assertEqual(s["removed_by_failing_checks"], {"D1": 1, "D1+S3": 1, "S4": 1})
        self.assertEqual((s["S2_fail_of_house_passes"], s["S2_fail_among_strict3"]), (2, 1))
        self.assertEqual((s["squirt_over_5cm_of_house_passes"], s["squirt_over_5cm_after_a_slipped_first_grasp"]), (2, 1))
        self.assertEqual((s["strict3_no_squirt_pass"], s["squirt_m_median_of_squirts"]), (0, 0.13))   # both squirted
        scored = {k: (v, ok) for plan, k, v, rng, ok in trial.score3({trial.PLANS[1]: s})}
        self.assertEqual(scored["strict3_pct_of_house_passes"], (40.0, False))      # 2 of 5 HOUSE passes; range 87-95
        self.assertEqual(scored["D1_fail_pct.of_which_table"], (20.0, False))
        self.assertEqual(scored["unique_removals_pct.S4"], (20.0, False))
        self.assertEqual(scored["squirts_over_5cm_after_a_slipped_first_grasp_pct"], (50.0, False))
        none = trial.summarize_round3([rec("f", False, s3=None)])[trial.PLANS[1]]
        scored = {k: (v, trial.word(ok)) for plan, k, v, rng, ok in trial.score3({trial.PLANS[1]: none})}
        self.assertEqual(scored.pop("house_pass_pct_of_720"), (0.0, "MISSED"))
        self.assertEqual(set(scored.values()), {(None, "NOT TESTED")})      # no HOUSE pass to take a share of
        text = trial.render_round3(trial.summarize_round3(records))
        self.assertLess(text.index("HOUSE check passed 5/6"), text.index("strict3 (HOUSE and D1 and S3 and S4) 2/6"))

    def test_salt_draws_only_the_offset_direction(self):
        rid, zero = "mu=0.5,r=0.01,z=0.0,rep=3", "mu=0.5,r=0.0,z=0.0,rep=0"
        old, new = trial.perturbation(rid), trial.perturbation(rid, "a test salt:")
        self.assertNotEqual(old["theta_deg"], new["theta_deg"])
        self.assertAlmostEqual(sum(v * v for v in new["offset"]), 0.01 ** 2, places=12)
        self.assertEqual({k: v for k, v in old.items() if k not in ("offset", "theta_deg")},
                         {k: v for k, v in new.items() if k not in ("offset", "theta_deg")})
        self.assertEqual(trial.perturbation(zero)["offset"], trial.perturbation(zero, trial.SALT_ROUND2)["offset"])

    def test_round2_summary(self):
        def rec(run, ok, s1=True, s2=True, s3=True, cls="placed", held=0.0, fails_on=(), vz=0.0, support=1.0):
            r2 = {"S1": s1, "S2": s2, "S3": s3, "strict": bool(ok and s1 and s2 is True and s3 is True),
                  "S1_fails_on": list(fails_on), "rest": {"tilt_deg": 0.0, "table_support_frac": support},
                  "still_moving": {"still_moving": False},
                  "readers": {"identity_mps": 1e-16, "momentum_residual": 2e-4, "squeeze_across_20ms_n": 10.0,
                              "press_down_n": 3.0, "theta_link_only_deg": 0.0, "h_KE_vz_m": vz}}
            return {"plan": "reference", "run": run, "house_success": ok, "class": cls, "max_tilt_held_deg": held,
                    "mu": 0.5, "z_err": 0.0, "r": 0.0, "round2": r2}
        records = [rec("a", True), rec("b", True, s1=False, cls="dropped_onto_destination", fails_on=["table"], vz=0.03),
                   rec("c", True, s1=False, s3=False, fails_on=["source"], vz=0.0213, support=0.9),
                   rec("d", True, s2=False, held=20.0, support=0.98), rec("e", False, s2=None, support=0.93)]
        s = trial.summarize_round2(records)["reference"]
        # prereg S1 and S3 measurement_failure_modes: these runs are listed, over all runs (HOUSE fails included)
        self.assertEqual(s["S1_fails_vz_within_threshold"], ["c"])
        self.assertEqual(s["support_0.90_to_0.98"], ["c", "d", "e"])
        self.assertEqual((s["runs"], s["house_pass"], s["strict_pass"]), (5, 4, 1))
        self.assertEqual(s["fail_of_house_passes"], {"S1": 2, "S2": 1, "S3": 1})
        self.assertEqual(s["not_applicable"], {"S1": 0, "S2": 1, "S3": 0})
        self.assertEqual(s["S1_fail_of_house_passes_by_surface"], {"table": 1, "source": 1, "other": 0})
        self.assertEqual(s["unique_removals"], {"S1": 1, "S2": 1, "S3": 0})
        self.assertEqual(s["removed_by_failing_checks"], {"S1": 1, "S1+S3": 1, "S2": 1})
        self.assertEqual(s["increment_over_round1_flags"], 1)     # the dropped class and the 20 deg tilt were flagged
        self.assertEqual(s["strict_by_mu_z"]["mu=0.5 z=0.0"], "1/5")
        records[0]["round2"].update(S4=False, S4_items=["salt_shaker_1"], strict_s4=False)      # strict, shoved a shaker
        records[3]["round2"].update(S4=False, S4_items=["salt_shaker_1"], strict_s4=False)      # not strict anyway
        s = trial.summarize_round2(records)["reference"]
        self.assertEqual((s["S4_fail"], s["S4_fail_of_house_passes"], s["strict_s4_pass"], s["strict_pass"]), (2, 2, 0, 1))
        self.assertEqual((s["removed_by_S4_beyond_strict"], s["S4_items"]), (1, {"salt_shaker_1": 2}))
        text = trial.render_round2(trial.summarize_round2(records))
        self.assertLess(text.index("HOUSE check passed 4/5"), text.index("strict (HOUSE and S1 and S2 and S3) 1/5"))
        self.assertIn("NOT pre-registered, never in strict", text)
        self.assertIn('is within the threshold ["c"]; table support 0.90-0.98 ["c", "d", "e"]', text)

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

    def test_an_undone_step_leaves_no_round2_reading(self):
        from house_physics.provider import MujocoProvider
        env = fresh()
        prov = MujocoProvider(env, ITEM, (SRC, DST))
        env.outcome_provider = prov
        self.assertTrue(env.step("pick_up", ITEM, grip="gentle")["ok"])
        self.assertTrue(env.step("approach", DST)["ok"])
        self.assertTrue(env.step("crouch")["ok"])
        prov.finish(env)
        kept = prov.round2()
        with mock.patch.object(outcomes, "consequences", side_effect=ActionError("refused after the engine ran")):
            self.assertFalse(env.step("place", ITEM, DST)["ok"])
        prov.finish(env)
        place = prov.log[-1]
        self.assertTrue(place["undone"])
        self.assertIsNotNone(place["r2"]["v_first"])          # the readers saw the plate set down on the table
        self.assertIn(DST, place["r2"]["vn_by_geom"])
        self.assertIsNone(kept["v_first"])
        self.assertEqual(prov.round2(), kept)                  # and none of it counts

    def test_round2_beside_house_on_the_nominal_and_a_c1_release(self):
        rec, _ = trial.run_one(plate(), "reference", trial.NOMINAL)
        off, _ = trial.run_one(plate(), "reference", trial.NOMINAL, readers=False)
        self.assertEqual(rec["state_sha256"], off["state_sha256"])        # the readers only read
        self.assertEqual({k: v for k, v in rec.items() if k not in ("round2", "round3", "wall_s")},
                         {k: v for k, v in off.items() if k != "wall_s"})
        r3 = rec["round3"]
        self.assertEqual((r3["D1"], r3["S3"], r3["S4"], r3["strict3"]), (True, True, True, True))
        self.assertLess(r3["squirt_m"], 0.01)
        r2 = rec["round2"]
        self.assertEqual((r2["S1"], r2["S2"], r2["S3"], r2["strict"]), (True, True, True, True))
        # S4 reads every other free item of the scene; on the nominal they settle by under 0.1 mm and 0.1 deg
        self.assertEqual((r2["S4"], sorted(r2["readers"]["others_moved_m"])),
                         (True, ["bread_box_1", "fruit_bowl_1", "napkin_holder_1", "pepper_mill_1", "salt_shaker_1"]))
        self.assertLess(max(r2["readers"]["others_moved_m"].values()), 1e-4)
        self.assertLess(max(r2["readers"]["others_tilt_deg"].values()), 0.1)
        self.assertLess(r2["readers"]["theta_carry_deg"], 1.0)
        self.assertLess(r2["readers"]["identity_mps"], 1e-9)
        self.assertFalse(r2["still_moving"]["still_moving"])
        for k in ("v_set", "v_first", "v_com_first"):          # prereg S1 reported_not_gating: their v^2/2g
            self.assertAlmostEqual(r2["v2_2g_m"][k], r2["readers"][k] ** 2 / (2 * 9.81), delta=2e-6, msg=k)
        high, _ = trial.run_one(plate(), "reference", trial.NOMINAL, h_open=0.05)     # control C1: pads open 5 cm up
        self.assertEqual((high["round2"]["S1"], high["round2"]["S1_fails_on"]), (False, ["table"]))

    def test_the_reader_identity_at_static_geoms_is_the_prereg_wording(self):
        # prereg S1 mis_set_if words the identity against the plate's point velocity alone; Reader._approach subtracts
        # the other body's too. At a static geom that is zero: at every plate contact with one, the two are equal
        import numpy as np
        from house_physics import provider
        diff, orig = {}, provider.Reader.step

        def step(self, d, acc):
            mujoco.mj_objectVelocity(self.m, d, mujoco.mjtObj.mjOBJ_BODY, self.body, self.res, 0)
            w, v = self.res[:3].copy(), self.res[3:].copy()
            for g, i, _, vn, _ in self.contacts(d):
                if int(self.m.body_weldid[self.m.geom_bodyid[g]]) == 0:     # static: welded to the world
                    s = 1.0 if int(d.contact.geom1[i]) == self.tgt else -1.0
                    plate_only = s * float((v + np.cross(w, d.contact.pos[i] - d.xipos[self.body])) @ d.contact.frame[i][:3])
                    code, efc = diff.setdefault(self.names[g], [0.0, 0.0])
                    diff[self.names[g]] = [max(code, abs(self._approach(d, i, g, w, v) - plate_only)),
                                           max(efc, abs(vn - plate_only))]
            return orig(self, d, acc)
        with mock.patch.object(provider.Reader, "step", step):
            _, prov = trial.run_one(plate(), "reference", trial.NOMINAL)
        self.assertEqual(sorted(diff), [SRC, DST])
        for name, (code, efc) in diff.items():
            self.assertLess(code, 1e-12, name)
            self.assertLess(efc, 1e-9, name)       # and the prereg's literal identity holds there
        # the two forms can differ only at a moving non-robot geom: the scene's free items
        r = prov.r2
        self.assertEqual(sorted(r.names[g] for g in range(prov.m.ngeom) if int(prov.m.body_weldid[prov.m.geom_bodyid[g]])
                                and g != r.tgt and g not in r.robot),
                         ["bread_box_1", "fruit_bowl_1", "napkin_holder_1", "pepper_mill_1", "salt_shaker_1"])

    def test_a_sweep_pins_and_tables_what_it_ran(self):
        # an arm reaches the nominal lines, the determinism assert and their sha pin; round 1's solver pin stays and
        # round 2's options sit beside it; r = 0 replication rows are kept out of the r > 0 table (prereg combined)
        class Inline:                                   # multiprocessing.Pool in this process, one job at a time
            def __init__(self, procs, initializer, initargs, **kw):
                initializer(*initargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def map(self, fn, jobs, chunksize=1):
                return [fn(j) for j in jobs]
        ids = [trial.NOMINAL, "mu=0.5,r=0.01,z=0.0,rep=0"]      # round 1's salt: not a confirmatory run
        with tempfile.TemporaryDirectory() as tmp, mock.patch("multiprocessing.Pool", Inline), \
                mock.patch.object(trial, "PLANS", ("reference",)), mock.patch.object(trial, "run_ids", lambda: iter(ids)), \
                mock.patch("sys.stdout"):
            trial.sweep(tmp, 1, arm="dt1")
            with open(os.path.join(tmp, "summary.json"), encoding="utf-8") as handle:
                doc = json.load(handle)
            with open(os.path.join(tmp, "runs.jsonl"), encoding="utf-8") as handle:
                runs = {r["run"]: r for r in map(json.loads, handle)}
            with open(os.path.join(tmp, "summary.txt"), encoding="utf-8") as handle:
                text = handle.read()
        pins_ = doc["pins"]
        self.assertEqual(pins_["options"], {k: scene.value(k) for k in ("timestep_s", "integrator", "cone", "impratio")})
        self.assertEqual(pins_["round2_options"], {"salt": trial.SALT, "h_open": 0.0, "arm": "dt1"})
        self.assertEqual(pins_["timestep_s_as_run"], 0.001)
        self.assertIn('"round2_options": {"arm": "dt1"', text)
        self.assertEqual(doc["nominal"]["round2"]["options"]["arm"], "dt1")
        self.assertEqual(pins_["nominal_state_sha256"], runs[trial.NOMINAL]["state_sha256"])     # the same dt1 run
        self.assertTrue(text.startswith("nominal, plate at spos [1.3, 0.2] (setup override), under arm dt1 and h_open "
                                        "0.0 m: HOUSE check"), text[:200])
        self.assertEqual((doc["round2"]["reference"]["runs"], doc["round2_replication"]["reference"]["runs"]), (1, 1))
        self.assertEqual(doc["round2"]["reference"]["strict_by_r"]["r=0.0"], "0/0")
        self.assertIn("Round 2, r > 0 runs at salt 'house_physics:' (not the confirmatory set)", text)
        self.assertIn("Round 2, r = 0 replication rows (never scored)", text)
        self.assertIn("Round 3 checks, r > 0 runs at salt 'house_physics:' (not the confirmatory set)", text)
        self.assertEqual((doc["round3"]["reference"]["runs"], doc["round3_predictions"]), (1, []))

    def test_sensitivity_arms_change_only_their_number(self):
        from house_physics.provider import MujocoProvider
        base = MujocoProvider(fresh(), ITEM, (SRC, DST))
        tgt, links = base.tgt, [base.names.index(n) for n in ("robot_link_l", "robot_link_r")]
        arms = {a: MujocoProvider(fresh(), ITEM, (SRC, DST), arm=a).m for a in scene.ARMS}
        self.assertEqual((base.m.opt.timestep, arms["dt1"].opt.timestep), (0.002, 0.001))
        self.assertEqual([arms[a].geom_friction[tgt][1] for a in ("tor0025", "tor001")], [0.0025, 0.01])
        self.assertEqual(base.m.geom_friction[tgt][1], 0.005)
        self.assertEqual((set(base.m.geom_solref[:, 0]), set(arms["solref001"].geom_solref[:, 0])), ({0.02}, {0.01}))
        self.assertEqual(list(arms["solref001"].eq_solref[0]), list(base.m.eq_solref[0]))     # the fingers' 0.004 1
        self.assertEqual([(arms["links_off"].geom_contype[g], arms["links_off"].geom_conaffinity[g]) for g in links],
                         [(0, 0), (0, 0)])
        self.assertEqual(base.m.geom_contype[links[0]], 1)
        with self.assertRaises(ValueError):
            MujocoProvider(fresh(), ITEM, (SRC, DST), arm="dt05")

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
        self.assertEqual((doc["notes"], len(doc["set_down_xy"])), ({}, 2))
        self.assertEqual(doc["check_names"]["S4"], "other items undisturbed")
        self.assertGreater(doc["pins"]["crush_force_n"], doc["record"]["hand_force_peak_n"])
        self.assertTrue(doc["record"]["round2"]["strict_s4"] and doc["record"]["round3"]["strict3"])


R, HH, TOP = 0.135, 0.0125, 0.75          # the model plate (scene.build of dinner_plate_4) and the table top
TABLE = '<geom name="table_1" type="box" pos="0 0 0.375" size="0.6 0.4 0.375"/>'


def tiny(geoms, pos, euler=(0.0, 0.0, 0.0)):
    """A tiny world for round 2's readers: static geoms and one free plate named "plate", made as scene.build makes
    the target (cylinder, 0.6 kg, mu 0.5, priority 1, condim 4) under scene.ASSUMED's solver options."""
    from house_physics.provider import Reader
    xml = ('<mujoco><compiler angle="degree"/><option timestep="0.002" integrator="implicitfast" cone="elliptic" '
           'impratio="10"/><worldbody>{}<body name="plate" pos="{} {} {}" euler="{} {} {}"><freejoint/><geom '
           'name="plate" type="cylinder" size="{} {}" mass="0.6" friction="0.5 0.005 0.0001" priority="1" condim="4"/>'
           '</body></worldbody></mujoco>').format("".join(geoms), *(tuple(pos) + tuple(euler) + (R, HH)))
    m = mujoco.MjModel.from_xml_string(xml)
    return m, mujoco.MjData(m), Reader(m, "plate", SRC, DST)


def stepped(m, d, reader, seconds):
    acc = reader.new()
    for _ in range(int(round(seconds / m.opt.timestep))):
        mujoco.mj_step(m, d)
        reader.step(d, acc)
    return acc


def checked(q, reader, d, on_dest=True):
    return trial.judge(q, reader.at_rest(d), on_dest, True, SRC, DST)


@unittest.skipUnless(HAVE_MUJOCO, "needs mujoco (pip install mujoco==3.17.0, Python >= 3.10)")
class Round2TinyStateTests(unittest.TestCase):
    """Each round-2 check on tiny MuJoCo states it must pass and must fail (prereg_round2.json checks)."""

    def test_s1_a_flat_drop(self):
        got = {}
        for h in (0.01, 0.02, 0.05):
            m, d, r = tiny([TABLE], (0, 0, TOP + h + HH))
            q = stepped(m, d, r, 1.5)
            got[h] = q, checked(q, r, d)
        q, c = got[0.02]
        self.assertAlmostEqual(q["h_KE_m"], 0.0201, delta=0.0002)         # the prereg's lone-plate engine test
        self.assertLess(q["identity_mps"], 1e-9)
        self.assertGreater(q["evaluated_steps"], 0)
        self.assertEqual([got[h][1]["S1"] for h in (0.01, 0.02, 0.05)], [True, True, False])
        self.assertEqual(got[0.05][1]["S1_fails_on"], ["table"])
        # one rim on the table, the other released: the slap counts the spin, 0.5 w.I.w (probe: 0.0206 m at 9 deg,
        # 0.0229 m at 10 deg; without the spin term 10 deg reads 0.0183 m and passes, with it doubled 9 deg fails)
        for tilt, s1 in ((9.0, True), (10.0, False)):
            a = math.radians(tilt)
            m, d, r = tiny([TABLE], (0, 0, TOP + R * math.sin(a) + HH * math.cos(a) + 0.0001), (tilt, 0, 0))
            self.assertEqual(checked(stepped(m, d, r, 0.8), r, d)["S1"], s1, tilt)
        for name, where in ((SRC, "source"), ("napkin_holder_1", "other")):     # every non-robot surface counts
            m, d, r = tiny([TABLE.replace(DST, name)], (0, 0, TOP + 0.03 + HH))
            q = stepped(m, d, r, 0.5)
            self.assertEqual(checked(q, r, d, on_dest=False)["S1_fails_on"], [where], name)

    def test_s2_the_tilt_while_carried(self):
        def carried(name, tilt, extra=()):
            a = math.radians(tilt)
            c = 0.05 + HH - 0.0005                     # resting on a tilted robot box, 0.5 mm in: touching at once
            box = '<geom name="{}" type="box" size="0.2 0.2 0.05" euler="{} 0 0"/>'.format(name, tilt)
            m, d, r = tiny([box] + list(extra), (0, -math.sin(a) * c, math.cos(a) * c), (tilt, 0, 0))
            q = stepped(m, d, r, 0.01)
            return q, checked(q, r, d, on_dest=False)["S2"]
        q, s2 = carried("robot_pad_l", 15.0)
        self.assertEqual((q["carry_steps"], s2, q["link_only_steps"]), (5, False, 0))
        self.assertAlmostEqual(q["theta_carry_deg"], 15.0, delta=0.2)
        self.assertLess(q["momentum_residual"], 1e-6)        # the force reader's sign and frame (prereg reader_check)
        q, s2 = carried("robot_pad_l", 3.0)
        self.assertEqual((q["carry_steps"], s2), (5, True))
        q, s2 = carried("robot_link_l", 15.0)                # hanging on a link with no pad: carried, and reported
        self.assertEqual((q["link_only_steps"], s2), (5, False))
        self.assertAlmostEqual(q["theta_link_only_deg"], 15.0, delta=0.2)
        side = '<geom name="napkin_holder_1" type="box" pos="0.1445 0 0.062" size="0.01 0.01 0.01"/>'   # rim touches it
        q, s2 = carried("robot_pad_l", 0.0, [side])
        self.assertEqual((q["carry_steps"], s2), (0, None))  # never carried: not applicable

    def test_s3_flat_and_carried_by_the_table(self):
        def rested(geoms, pos, seconds=1.0):
            m, d, r = tiny(geoms, pos)
            q = stepped(m, d, r, seconds)
            return r.at_rest(d), checked(q, r, d)["S3"]
        rest, s3 = rested([TABLE], (0, 0, TOP + HH))
        self.assertTrue(s3)
        self.assertLess(rest["tilt_deg"], 0.1)
        self.assertAlmostEqual(rest["table_support_frac"], 1.0, delta=0.01)
        halves = ['<geom name="table_1" type="box" pos="-0.3 0 0.375" size="0.3 0.4 0.375"/>',
                  '<geom name="napkin_holder_1" type="box" pos="0.3 0 0.375" size="0.3 0.4 0.375"/>']
        rest, s3 = rested(halves, (0, 0, TOP + HH))         # flat, but the table carries only part of it
        self.assertFalse(s3)
        self.assertLess(rest["tilt_deg"], 2.0)
        self.assertLess(rest["table_support_frac"], 0.95)
        self.assertEqual(rest["side_touches"], ["napkin_holder_1"])
        block = '<geom name="napkin_holder_1" type="box" pos="0.2 0 0.765" size="0.1 0.1 0.015"/>'
        rest, s3 = rested([TABLE, block], (0, 0, TOP + 0.03 + HH + 0.001), 1.5)     # one rim up on a 3 cm block
        self.assertFalse(s3)
        self.assertGreater(rest["tilt_deg"], 2.0)

    def test_s4_another_item_shoved_or_tipped(self):
        def holder(push=None, seconds=0.5):          # a free 6 x 6 x 12 cm item 0.3 m from a plate resting on the table
            body = ('<body name="napkin_holder_1" pos="0.3 0 {}"><freejoint/><geom name="napkin_holder_1" type="box" '
                    'size="0.03 0.03 0.06" mass="0.2"/></body>').format(TOP + 0.06)
            m, d, r = tiny([TABLE, body], (0, 0, TOP + HH))
            acc = r.new()
            for k in range(int(round(seconds / m.opt.timestep))):
                mujoco.mj_step(m, d)
                r.step(d, acc)
                if k == 0 and push:                  # after the first read: S4's start is where the item stood
                    d.qvel[push[0]] = push[1]
            return checked(acc, r, d), acc
        c, q = holder()
        self.assertEqual((c["S4"], c["S4_items"]), (True, []))
        self.assertLess(q["others_moved_m"]["napkin_holder_1"], 1e-4)
        c, q = holder((0, 0.5))                       # slid 0.5 m/s along x: friction 1 stops it about 13 mm on
        self.assertEqual((c["S4"], c["S4_items"]), (False, ["napkin_holder_1"]))
        self.assertGreater(q["others_moved_m"]["napkin_holder_1"], 0.01)
        c, q = holder((4, 12.0), 1.0)                 # spun about y: it rocks up on an edge (about 9.5 deg)
        self.assertEqual((c["S4"], c["S4_items"]), (False, ["napkin_holder_1"]))
        self.assertGreater(q["others_tilt_deg"]["napkin_holder_1"], 5.0)

    def test_d1_counts_the_motion_toward_a_landing_surface(self):
        def thrown(name, vx, h, seconds=0.4):          # released h above a box named `name`, sliding along x at vx
            m, d, r = tiny([TABLE.replace(DST, name)], (0, 0, TOP + h + HH))
            d.qvel[0] = vx
            q = stepped(m, d, r, seconds)
            return q, trial.judge3(q, r.at_rest(d), name == DST, True, SRC, DST), checked(q, r, d, name == DST)
        for name, where in ((SRC, "source"), (DST, "table")):     # a 1 cm landing while sliding at 1.5 m/s
            q, c3, c2 = thrown(name, 1.5, 0.01)
            self.assertEqual((c3["D1"], c2["S1"]), (True, False), name)      # round 2's S1 read the slide as a drop
            self.assertAlmostEqual(c3["D1_by_surface_m"][where], 0.0104, delta=0.0006)
            self.assertGreater(q["h_KE_m"], 0.1)
        m, d, r = tiny([TABLE.replace(DST, SRC)], (0, 0, TOP + HH))     # the squirt reader: resting on its source and
        d.qvel[0] = 0.5                                                 # pushed along it, it slides to a stop
        q = stepped(m, d, r, 0.3)
        self.assertAlmostEqual(q["squirt_speed_mps"], 0.5, delta=0.01)
        self.assertAlmostEqual(q["squirt_m"], float(d.qpos[0]), delta=0.001)        # how far it was pushed along it
        self.assertAlmostEqual(q["squirt_m"], 0.5 ** 2 / (2 * 0.5 * 9.81), delta=0.002)
        q, c3, _ = thrown("napkin_holder_1", 1.5, 0.01)                      # an item is struck by all of the energy
        self.assertEqual((c3["D1"], c3["D1_fails_on"]), (False, ["other"]))
        self.assertEqual(q["squirt_m"], 0.0)
        m, d, r = tiny([TABLE.replace(DST, SRC)], (0, 0, TOP + 0.01 + HH))    # spinning about the vertical at 30 rad/s
        d.qvel[5] = 30.0                                                    # as it lands: the spin strikes nothing
        q = stepped(m, d, r, 0.2)
        c3 = trial.judge3(q, r.at_rest(d), False, True, SRC, DST)
        self.assertAlmostEqual(c3["D1_by_surface_m"]["source"], 0.0104, delta=0.0006)
        self.assertGreater(q["h_KE_m"], 0.04)
        m, d, r = tiny([TABLE.replace('pos="0 0 0.375"', 'pos="0.8 0 0.375"')], (0, 0, TOP - 0.05))     # driven at 2 m/s
        d.qvel[0], m.opt.gravity[2] = 2.0, 0.0                              # into table_1's side face: all of it counts
        q = stepped(m, d, r, 0.2)
        c3 = trial.judge3(q, r.at_rest(d), False, True, SRC, DST)
        self.assertEqual(c3["D1_fails_on"], ["table"])
        self.assertAlmostEqual(c3["D1_by_surface_m"]["table"], 2.0 ** 2 / (2 * 9.81), delta=0.01)
        q, c3, c2 = thrown(DST, 0.0, 0.03)                                    # a flat drop reads as round 2's
        self.assertEqual((c3["D1"], c3["D1_fails_on"], c2["S1"]), (False, ["table"], False))
        self.assertAlmostEqual(c3["D1_by_surface_m"]["table"], q["h_KE_m"], places=9)

    def test_still_moving_steps_a_copy(self):
        m, d, r = tiny([TABLE], (0, 0, TOP + HH))
        stepped(m, d, r, 0.5)
        self.assertFalse(r.still_moving(d)["still_moving"])
        d.qvel[0] = 0.3                                     # sliding along the table
        before = d.qpos.tolist()
        self.assertTrue(r.still_moving(d)["still_moving"])
        self.assertEqual(d.qpos.tolist(), before)          # d itself is untouched


if __name__ == "__main__":
    unittest.main()
