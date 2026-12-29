"""One-room physics trial (route step 2): HOUSE's fragile-object check, unchanged, judges a dinner plate that a
MuJoCo-simulated hand moves from a kitchen counter to the kitchen table.

usage (from the project root; the commands that simulate need mujoco on Python >= 3.10):
  python -m house_physics.trial nominal                       the run at HOUSE's own numbers, at the trial's plate
                                                              spot and at HOUSE's own spot (records, pass or fail)
  python -m house_physics.trial sweep --out DIR [--procs 6]   every plan x every perturbation: runs.jsonl,
                                                              summary.json, summary.txt
  python -m house_physics.trial export --run RUN --out FILE.html [--plan NAME]   a browser replay: one HTML file with
                                                              the run embedded; it loads three.js from cdnjs (THREE_URL)
  python -m house_physics.trial official --out DIR --previous DIR2 [--procs 6]   round 3's official sweep
                                                              (prereg_round3.json official_sweep): sweep at its salt plus
                                                              the named, control and invariance rows, official.txt
  python -m house_physics.trial sensitivity --out DIR [--procs 6]   its sensitivity arm, after official: sensitivity.txt
RUN is a perturbation id such as "mu=0.5,r=0.02,z=0.01,rep=3" (sweep ids are in runs.jsonl). sweep and export take
  --salt S (the offset-direction salt; default round 1's, SALT), --h-open M (control C1: the pads open M metres above
  the planned set-down) and --arm NAME (a round-2 sensitivity arm, scene.ARMS).
Round 2 (prereg_round2.json, frozen before its code): every simulated run also carries record["round2"], the physical
checks S1-S3 printed beside HOUSE's unchanged verdict. They never change that verdict and never enter HOUSE's world.
S4 (S4_LIMITS, other items undisturbed) was added after the freeze: reported beside strict, never part of it.
Round 3 (prereg_round3.json, frozen before its code): record["round3"] holds its gate D1, S3 and S4 (strict3) beside
HOUSE's verdict, and S2 and the squirt, reported. record["round2"] stays for continuity.
"""
import argparse
import copy
import hashlib
import json
import math
import platform
import random
import sys
import time
from pathlib import Path

from house_sim.compiler import load_authored
from house_sim.kernel.predicates import check
from house_sim.tasks.runner import build, capture_run, make_env

from . import PHYSICAL, RULE, bridge, scene

SPEC_ID = "T-ce25a2474ffb3d-01"          # "Pick up a fragile object": its check is the judge, unchanged
HOUSE_SEED = 16                          # the first gen-2 house (seeds 0-99) whose kitchen has a table
# setup override: at HOUSE's own spot the open pad stands in the north wall (a collision: its own summary row)
PLATE_SPOS = [1.3, 0.2]
PLANS = ("reference", "power grasp cracks it")      # the toss plan throws: not a seamed verb, not run here
# a plan whose authored error the engine does not decide: its physical pass rate says nothing about that error
PLAN_NOTES = {"power grasp cracks it": "its error, crushing, is HOUSE's grip rule on the commanded grip (rule: "
                                      "approximate): this pass rate measures grasp robustness, not the plan's error"}
GRID = {"mu": (0.3, 0.5, 0.7, 1.0), "r": (0.0, 0.01, 0.02, 0.03), "z": (-0.005, 0.0, 0.005, 0.01, 0.015, 0.02)}
REPS = 10                                # per cell with an offset (its direction is drawn); offset 0 runs once
SALT = "house_physics:"                  # round 1's offset-direction salt, the default
SALT_ROUND2 = "house_physics:round2:"    # round 2's confirmatory salt: never run before the official sweep (prereg)
SALT_ROUND3 = "house_physics:round3:"    # round 3's confirmatory salt (prereg_round3.json): the same rule
NOMINAL = "mu=0.5,r=0.0,z=0.0,rep=0"     # HOUSE's own friction for the plate, no offset, no perception bias
LABELS = {"verdict": "HOUSE check {}, unchanged".format(SPEC_ID),
          "breakage": RULE + " (HOUSE impact rule: measured landing height x landing hardness vs drop tolerance)",
          "grip_crush": RULE + " (HOUSE grip_outcome of the commanded grip)",
          "walk_and_time": RULE + " (HOUSE grid walk and declared durations; the robot base is not simulated)",
          "hand": "assumed gantry hand: no arm and no reach limit (reach_m per event), a scripted path; the engine's "
                  "seconds are not HOUSE's (house_s per event)"}
ROOT = Path(__file__).resolve().parent
PREREG_PATH = ROOT / "prereg_round2.json"
PREREG = json.loads(PREREG_PATH.read_text(encoding="utf-8"))
LIMITS = {c["id"]: c["threshold"] for c in PREREG["checks"]}   # the frozen thresholds: read, never restated
CHECKS = ("S1", "S2", "S3")
PREREG3_PATH = ROOT / "prereg_round3.json"
PREREG3 = json.loads(PREREG3_PATH.read_text(encoding="utf-8"))
LIMITS3 = {c["id"]: c["threshold"] for c in PREREG3["checks"]}     # round 3's frozen gate: D1, S3, S4
CHECKS3 = tuple(LIMITS3)
SQUIRT_REPORT_M = 0.05      # prereg_round3.json reported_not_gating.squirt: squirts over 5 cm are counted
ROUND1_FLAGS = ("dropped_onto_destination", "tilted_on_destination")
# S4, other items undisturbed: NOT in the frozen prereg. Added 2026-12-04, its limits fixed before any confirmatory run,
# and kept out of "strict" (the prereg's HOUSE and S1-S3): it reports beside it as strict_s4. Every other free item's
# largest horizontal move and tilt change since the episode start, over every kept step. Basis: HOUSE already fails a
# run whose robot shoves an item more than scene moved_m (0.01 m) within one verb (a collision); S4 also catches
# smaller and cumulative shoves and a tipped item. 2 mm is the still_moving diagnostic's limit (an untouched item
# creeps 0.0002-0.0003 mm at zero force, critic_realism probe_push); 2 deg is S3's flat limit.
S4_LIMITS = {"moved_max_m": 0.002, "tilt_max_deg": 2.0}


def plate_spec(spos=PLATE_SPOS):
    """The authored spec with a one-room setup: the check (success, failure, side_effects, budget, and the goal its setup
    declares: upright, with its whole base on the table) is untouched.
    spos None: the plate at HOUSE's own spot."""
    specs, _ = load_authored()
    base = specs[SPEC_ID]
    spec = copy.deepcopy(base)
    goal = [op for op in spec.pop("variants")[0]["+setup"] if op.get("name") == "manipulation.goal"]
    spawn = {"op": "spawn", "var": "item", "type": "dinner_plate", "on": "{src}"}
    if spos is not None:
        spawn["spos"] = list(spos)
    spec["setup"] = [{"op": "room", "var": "k", "type": "kitchen"},
                     {"op": "bind", "var": "src", "value": "counter_2"},
                     {"op": "bind", "var": "dst", "value": "table_1"},
                     spawn] + goal + [{"op": "robot", "room": "{k}", "near": "{src}"}]
    spec["instruction"] = "Move the dinner plate from the counter to the kitchen table."
    spec["phrasings"] = [spec["instruction"]] * 3
    for key in ("success", "failure", "side_effects", "budget", "risk_level"):
        assert spec.get(key) == base.get(key), key
    return spec


def built(spos=PLATE_SPOS):
    config, task, oracle = build(plate_spec(spos), seed=HOUSE_SEED)
    plans = {"reference": oracle["reference"]}
    plans.update({x["name"]: x["plan"] for x in oracle["wrong"]})
    return {"config": config, "task": task, "bindings": oracle["bindings"], "plans": {p: plans[p] for p in PLANS}}


def run_ids():
    for mu in GRID["mu"]:
        for r in GRID["r"]:
            for z in GRID["z"]:
                for rep in range(REPS if r else 1):
                    yield "mu={},r={},z={},rep={}".format(mu, r, z, rep)


def perturbation(run_id, salt=SALT):
    """mu, offset (MuJoCo x, y; direction drawn from salt + run id, so any process reproduces it), z_err."""
    p = dict(kv.split("=") for kv in run_id.split(","))
    theta = random.Random(salt + run_id).uniform(0.0, 2.0 * math.pi)
    r = float(p["r"])
    return {"mu": float(p["mu"]), "offset": (r * math.cos(theta), r * math.sin(theta)), "z_err": float(p["z"]),
            "theta_deg": round(math.degrees(theta), 2)}


def unmet(env):
    return [p.get("path") for p in env._task.get("success") or () if not check(env.world.s, p)]


def verdict(env, exc):
    """(HOUSE's evaluation, unmet paths); none when the plan stopped on an exception: a step the exception left half
    applied (core place writes the destination before the provider answers) is never judged a success."""
    if exc is not None:
        return {"success": False, "failures": ["no_verdict:" + type(exc).__name__]}, []
    return env.evaluate(), unmet(env)


def word(ok):
    """How a scored prediction is printed; None: no run tested it."""
    return {True: "held", False: "MISSED", None: "NOT TESTED"}[ok]


def classify(log, final, disagree):
    for e in log:
        if "diverged" in e:                     # bridge.Diverged: no verdict, counted apart from every rate
            return "diverged"
        if "unmapped" in e:
            return "unmapped"
    if disagree:
        return "disagree"
    out = {e["verb"]: e.get("outcome") or {} for e in log if e["label"] == PHYSICAL and not e.get("undone")}
    if out.get("pick_up", {}).get("status") == "slip":
        return "grasp_slipped"
    if out.get("pick_up", {}).get("status") == "drop":
        return "dropped_at_lift"
    if out.get("approach", {}).get("status") == "drop":
        return "dropped_in_transit"
    place = out.get("place")
    if place is None:
        return "not_placed"
    if place["status"] == "drop":
        return "fell_off_destination"
    if "height_m" in place:
        return "dropped_onto_destination"
    if final["tilt_deg"] >= scene.value("upright_deg"):
        return "tilted_on_destination"
    return "placed"


def symbolic(b, plan_name):
    """The same plan with no provider: HOUSE's symbolic verdict (labelled rule)."""
    env = make_env(b["config"], b["task"], HOUSE_SEED)
    ev, left = verdict(env, capture_run(env, b["plans"][plan_name], b["bindings"])[2])
    return {"plan": plan_name, "label": RULE + " (symbolic HOUSE)", "house_success": ev["success"],
            "failures": ev["failures"], "unmet": left}


def judge(q, rest, on_dest, house_success, source, dest):
    """Round 2's checks on a run's readings (prereg_round2.json checks; LIMITS are its thresholds). q: provider.round2(),
    rest: Reader.at_rest at the end, on_dest: the target rests on dest at the end. None = not applicable. strict needs
    HOUSE's pass and all three; it never relabels HOUSE's verdict."""
    s1_max = LIMITS["S1"]["h_KE_max_m"]
    h = q["h_by_geom"]
    by = {"table": h.get(dest, 0.0), "source": h.get(source, 0.0),
          "other": max([v for g, v in h.items() if g not in (source, dest)] or [0.0])}
    s1 = q["h_KE_m"] <= s1_max
    s2 = q["theta_carry_deg"] <= LIMITS["S2"]["theta_max_deg"] if q["carry_steps"] else None
    s3 = _s3(rest, on_dest, LIMITS["S3"])
    strict = bool(house_success) and s1 and s2 is True and s3 is True
    s4_items = _shoved(q, S4_LIMITS)
    return {"S1": s1, "S2": s2, "S3": s3, "strict": strict,
            "S1_by_surface_m": by, "S1_fails_on": sorted(k for k, v in by.items() if v > s1_max),
            "S4": not s4_items, "S4_items": s4_items, "strict_s4": strict and not s4_items}


def _s3(rest, on_dest, lim):
    """Flat and carried by the table at the end; None when the target is not on it."""
    return (rest["tilt_deg"] <= lim["tilt_max_deg"] and rest["table_support_frac"] >= lim["table_support_frac_min"]
            ) if on_dest else None


def _shoved(q, lim):
    """The other items that moved or tipped past the limits since the episode start."""
    moved, tipped = q.get("others_moved_m", {}), q.get("others_tilt_deg", {})
    return sorted(n for n in set(moved) | set(tipped) if moved.get(n, 0.0) > lim["moved_max_m"] or
                  tipped.get(n, 0.0) > lim["tilt_max_deg"])


def judge3(q, rest, on_dest, house_success, source, dest, floor=None):
    """Round 3's gate (prereg_round3.json; LIMITS3 are its thresholds): D1, S3 and S4 beside HOUSE's verdict, which
    strict3 needs too; S2 and the squirt are reported, never gating. None = not applicable. floor: the room's id."""
    lim, h = LIMITS3["D1"]["h_max_m"], q["d1_by_geom"]
    by = {"table": h.get(dest, 0.0), "source": h.get(source, 0.0), "floor": h.get(floor, 0.0),
          "other": max([v for g, v in h.items() if g not in (source, dest, floor)] or [0.0])}
    d1, s3, items = max(by.values()) <= lim, _s3(rest, on_dest, LIMITS3["S3"]), _shoved(q, LIMITS3["S4"])
    return {"D1": d1, "D1_by_surface_m": by, "D1_fails_on": sorted(k for k, v in by.items() if v > lim),
            "S3": s3, "S4": not items, "S4_items": items,
            "S2": q["theta_carry_deg"] <= LIMITS["S2"]["theta_max_deg"] if q["carry_steps"] else None,
            "squirt_m": q["squirt_m"], "squirt_speed_mps": q["squirt_speed_mps"],
            "strict3": bool(house_success) and d1 and s3 is True and not items,
            "strict3_no_squirt": bool(house_success) and d1 and s3 is True and not items and q["squirt_m"] <= SQUIRT_REPORT_M}


def _rounded(v):
    if isinstance(v, dict):
        return {k: _rounded(x) for k, x in v.items()}
    if isinstance(v, float):
        return float("%.3g" % v) if 0 < abs(v) < 1e-3 else round(v, 6)
    return v


def run_one(b, plan_name, run_id, frames=None, salt=SALT, h_open=0.0, arm=None, readers=True):
    from .provider import G, MujocoProvider
    p = perturbation(run_id, salt)
    t = time.perf_counter()
    env = make_env(b["config"], b["task"], HOUSE_SEED)
    item, src, dst = b["bindings"]["item"], b["bindings"]["src"], b["bindings"]["dst"]
    prov = MujocoProvider(env, item, (src, dst), mu=p["mu"], offset=p["offset"], z_err=p["z_err"], frames=frames,
                          h_open=h_open, arm=arm, readers=readers)
    env.outcome_provider = prov
    house_t = env.world.s.get("time_s", 0.0)
    _, reached, exc = capture_run(env, b["plans"][plan_name], b["bindings"])
    final = prov.finish(env)
    ev, left = verdict(env, exc)
    disagree = bridge.disagreement(env.world, item, final)
    simulated = {e["step"] for e in prov.log if e["label"] == PHYSICAL}
    steps = []
    for i, h in enumerate(env._history):
        steps.append({"step": i + 1, "action": h["command"]["action"], "ok": h["ok"],
                      "label": PHYSICAL if i + 1 in simulated else RULE, "house_s": round(h["time_s"] - house_t, 3)})
        house_t = h["time_s"]
    house_s = {s["step"]: s["house_s"] for s in steps}
    kept = [e for e in prov.log if not e.get("undone")]
    place = [e for e in kept if e["verb"] == "place" and "planned_xy" in e]
    facts = [e["facts"] for e in kept if "facts" in e]
    record = {"plan": plan_name, "run": run_id, "mu": p["mu"], "r": float(run_id.split(",")[1][2:]),
              "z_err": p["z_err"], "theta_deg": p["theta_deg"],
              "house_success": ev["success"], "failures": ev["failures"], "unmet": left,
              "class": classify(prov.log, final, disagree), "disagree": disagree,
              "error": None if exc is None or isinstance(exc, bridge.Unmapped) else "{}: {}".format(
                  type(exc).__name__, exc)[:300],
              "steps": steps, "fidelity": LABELS, "final": final,
              "placement_err_m": round(math.dist(final["xy"], place[-1]["planned_xy"]), 5) if place else None,
              "max_tilt_held_deg": max([f["max_tilt_held_deg"] for f in facts] or [0.0]),
              "hand_force_peak_n": max([e["facts"]["hand_force_peak_n"] for e in kept
                                     if e["verb"] == "pick_up" and "facts" in e] or [0.0]),
              "hits": sorted({h for f in facts for h in f["hits"]}),
              "events": [dict({k: e.get(k) for k in ("step", "verb", "label", "t0", "t1", "outcome", "unmapped",
                                                     "reach_m", "undone")}, house_s=house_s.get(e["step"]),
                              hand_force_n=(e.get("facts") or {}).get("hand_force_n")) for e in prov.log],
              "sim_s": round(float(prov.d.time), 3), "wall_s": round(time.perf_counter() - t, 3),
              "state_sha256": prov.state_sha256(), "reached": reached}
    if record["error"] and record["class"] not in ("unmapped",):
        record["class"] = "provider_error"
    if prov.r2:     # after HOUSE's verdict and state_sha256: the still-moving copy steps a deep copy only
        q, rest = prov.round2(), prov.r2.at_rest(prov.d)
        checks = judge(q, rest, dst in final["rest_on"], ev["success"], src, dst)
        record["round2"] = dict(_rounded(checks), options={"salt": salt, "h_open": h_open, "arm": arm},
                                readers=_rounded(q), rest=_rounded(rest), still_moving=_rounded(prov.r2.still_moving(prov.d)),
                                v2_2g_m=_rounded({k: None if q[k] is None else q[k] ** 2 / (2 * G)     # S1 reported_not_gating
                                                  for k in ("v_set", "v_first", "v_com_first")}))
        record["round3"] = _rounded(judge3(q, rest, dst in final["rest_on"], ev["success"], src, dst, prov.room))
    return record, prov


def addon_sha256():
    h = hashlib.sha256()
    for path in sorted(ROOT.glob("*.py")) + [ROOT / "replay.html"]:
        h.update(path.name.encode() + b"\0" + path.read_bytes())
    return h.hexdigest()


def pins(b, arm=None):
    """options: the solver as built (scene.ASSUMED); timestep_s_as_run: the compiled model's after the arm, if any."""
    import mujoco
    import numpy
    from house_sim import audit
    from .provider import MujocoProvider
    from house_sim.systems.manipulation.common import crush_force
    env = make_env(b["config"], b["task"], HOUSE_SEED)
    bb = b["bindings"]
    prov = MujocoProvider(env, bb["item"], (bb["src"], bb["dst"]), arm=arm)
    return {"engine": "mujoco " + mujoco.__version__, "numpy": numpy.__version__, "python": sys.version.split()[0],
            "platform": platform.platform(), "options": {k: scene.value(k) for k in
                                                         ("timestep_s", "integrator", "cone", "impratio")},
            "timestep_s_as_run": float(prov.m.opt.timestep),
            "mjcf_sha256_nominal": scene.sha256(prov.xml), "addon_sha256": addon_sha256(),
            "house_fingerprint": audit.fingerprint(), "spec": SPEC_ID, "house_seed": HOUSE_SEED,
            "crush_force_n": crush_force(env.world, bb["item"]),
            "plate_spos": PLATE_SPOS, "grid": GRID, "reps": REPS, "labels": LABELS,
            "determinism": "bitwise on this machine and build only (MuJoCo does not promise it across them)"}


def summarize(records, baseline=None, crush_n=None):
    """Counts per plan: HOUSE pass, classes, HOUSE failure labels, diagnostics among HOUSE passes, pass by cell.
    crush_n: HOUSE's crush force of the target, to count passes whose measured hand force peaked above it."""
    out = {}
    for plan in sorted({r["plan"] for r in records}):
        rows = [r for r in records if r["plan"] == plan]
        passed = [r for r in rows if r["house_success"]]
        out[plan] = {
            "runs": len(rows), "house_pass": len(passed),
            "classes": _tally(r["class"] for r in rows),
            "house_failures": _tally(f for r in rows for f in r["failures"] + ["unmet:" + u for u in r["unmet"]]),
            "passes_dropped_onto_destination": sum(r["class"] == "dropped_onto_destination" for r in passed),
            "passes_tilted_on_destination": sum(r["class"] == "tilted_on_destination" for r in passed),
            "passes_grasp_tilt_over_15_deg": sum(r["max_tilt_held_deg"] > 15.0 for r in passed),
            "passes_moving_clutter": sum(bool(r["final"]["moved"]) for r in passed),
            "passes_after_a_slip": sum(any(e.get("verb") == "pick_up" and (e.get("outcome") or {}).get("status") == "slip"
                                           for e in r.get("events", ())) for r in passed),
            "runs_with_undone_physics": sum(any(e.get("undone") for e in r.get("events", ())) for r in rows),
            "hand_force_peak_n_max": max([r.get("hand_force_peak_n", 0.0) for r in rows] or [0.0]),
            # the judge cannot see these: crushing is HOUSE's grip rule on the commanded grip
            "passes_hand_force_over_crush": None if crush_n is None else
            sum(r.get("hand_force_peak_n", 0.0) > crush_n for r in passed),
            "by_mu_z": {"mu={} z={}".format(mu, z): _rate([r for r in rows if r["mu"] == mu and r["z_err"] == z])
                        for mu in GRID["mu"] for z in GRID["z"]},
            "by_r": {"r={}".format(rr): _rate([r for r in rows if r["r"] == rr]) for rr in GRID["r"]},
        }
        if baseline and plan in baseline:
            out[plan]["symbolic"] = baseline[plan]
    return out


def summarize_round2(records):
    """Round 2 beside HOUSE per plan (prereg combined.reported): HOUSE k/n first, strict k/n, each check's fails over all
    runs and over HOUSE passes (not applicable apart), S1 by surface, unique removals, removed passes by failing checks,
    the increment over round 1's flags, strict by mu x z_err and by r, the reader checks and the diagnostics."""
    out, s1_max = {}, LIMITS["S1"]["h_KE_max_m"]
    for plan in sorted({r["plan"] for r in records if "round2" in r}):
        rows = [r for r in records if r["plan"] == plan and "round2" in r]
        passed = [r for r in rows if r["house_success"]]
        removed = [r for r in passed if not r["round2"]["strict"]]

        def bad(r):
            return tuple(c for c in CHECKS if r["round2"][c] is not True)

        def worst(key):
            return max([r["round2"]["readers"][key] or 0.0 for r in rows] or [0.0])
        out[plan] = {
            "runs": len(rows), "house_pass": len(passed), "strict_pass": sum(r["round2"]["strict"] for r in rows),
            "fail": {c: sum(r["round2"][c] is False for r in rows) for c in CHECKS},
            "not_applicable": {c: sum(r["round2"][c] is None for r in rows) for c in CHECKS},
            "fail_of_house_passes": {c: sum(r["round2"][c] is False for r in passed) for c in CHECKS},
            "S1_fail_of_house_passes_by_surface": {k: sum(k in r["round2"]["S1_fails_on"] for r in passed)
                                                   for k in ("table", "source", "other")},
            "unique_removals": {c: sum(bad(r) == (c,) for r in removed) for c in CHECKS},
            "removed_by_failing_checks": _tally("+".join(bad(r)) for r in removed),
            "increment_over_round1_flags": sum(not (r["class"] in ROUND1_FLAGS or r["max_tilt_held_deg"] > 15.0)
                                               for r in removed),
            "strict_by_mu_z": {"mu={} z={}".format(mu, z): _strict([r for r in rows if r["mu"] == mu and r["z_err"] == z])
                               for mu in GRID["mu"] for z in GRID["z"]},
            "strict_by_r": {"r={}".format(rr): _strict([r for r in rows if r["r"] == rr]) for rr in GRID["r"]},
            "reader_identity_max_mps": worst("identity_mps"), "momentum_residual_max": worst("momentum_residual"),
            "squeeze_across_20ms_max_n": worst("squeeze_across_20ms_n"), "press_down_max_n": worst("press_down_n"),
            "runs_link_only_tilt_over_1_deg": sum(r["round2"]["readers"]["theta_link_only_deg"] > 1.0 for r in rows),
            "passes_still_moving": sum(r["round2"]["still_moving"]["still_moving"] for r in passed),
            "passes_ending_0.1_to_10_deg": sum(0.1 < r["round2"]["rest"]["tilt_deg"] < 10.0 for r in passed),
            "passes_support_0.90_to_0.98": sum(0.90 <= r["round2"]["rest"]["table_support_frac"] <= 0.98 for r in passed),
            # prereg S1 and S3 measurement_failure_modes: listed, over all runs
            "S1_fails_vz_within_threshold": [r["run"] for r in rows if r["round2"]["S1"] is False and
                                             r["round2"]["readers"]["h_KE_vz_m"] <= s1_max],
            "support_0.90_to_0.98": [r["run"] for r in rows if 0.90 <= r["round2"]["rest"]["table_support_frac"] <= 0.98],
            # S4 (not pre-registered): beside strict, never in it
            "S4_fail": sum(r["round2"].get("S4") is False for r in rows),
            "S4_fail_of_house_passes": sum(r["round2"].get("S4") is False for r in passed),
            "strict_s4_pass": sum(bool(r["round2"].get("strict_s4")) for r in rows),
            "removed_by_S4_beyond_strict": sum(r["round2"]["strict"] and r["round2"].get("S4") is False for r in rows),
            "S4_items": _tally(n for r in rows for n in r["round2"].get("S4_items", ())),
        }
    return out


def _strict(rows, key="round2", check="strict"):
    return "{}/{}".format(sum(r[key][check] for r in rows), len(rows))


def _grid(cells):
    """The mu x z_err table of a {"mu=M z=Z": "k/n"} dict."""
    lines = ["    mu \\ z_err " + " ".join("{:>8}".format("{:+.0f}mm".format(z * 1000)) for z in GRID["z"])]
    for mu in GRID["mu"]:
        lines.append("    {:<11} ".format(mu) + " ".join("{:>8}".format(cells["mu={} z={}".format(mu, z)]) for z in GRID["z"]))
    return lines


def _median(xs):
    xs = sorted(xs)
    return None if not xs else round((xs[len(xs) // 2] + xs[(len(xs) - 1) // 2]) / 2.0, 4)


def _first_grasp_slipped(r):
    grasps = [e for e in r.get("events", ()) if e.get("verb") == "pick_up"]
    return bool(grasps) and (grasps[0].get("outcome") or {}).get("status") == "slip"




def summarize_round3(records):
    """Round 3 beside HOUSE per plan (prereg_round3.json combined.reported, reported_not_gating): HOUSE k/n first, strict3
    k/n, each gate check's fails, D1 by surface, unique removals, the removed passes' failing checks, strict3 by
    mu x z_err and by r, S2 and the squirt."""
    out = {}
    for plan in sorted({r["plan"] for r in records if "round3" in r}):
        rows = [r for r in records if r["plan"] == plan and "round3" in r]
        passed = [r for r in rows if r["house_success"]]
        strict = [r for r in rows if r["round3"]["strict3"]]

        def bad(r):
            return tuple(c for c in CHECKS3 if r["round3"][c] is not True)
        removed = [r for r in passed if bad(r)]
        squirted = [r for r in passed if r["round3"]["squirt_m"] > SQUIRT_REPORT_M]
        out[plan] = {
            "runs": len(rows), "house_pass": len(passed), "strict3_pass": len(strict),
            "fail": {c: sum(r["round3"][c] is False for r in rows) for c in CHECKS3},
            "not_applicable": {c: sum(r["round3"][c] is None for r in rows) for c in CHECKS3},
            "fail_of_house_passes": {c: sum(r["round3"][c] is not True for r in passed) for c in CHECKS3},
            "D1_fail_of_house_passes_by_surface": {k: sum(k in r["round3"]["D1_fails_on"] for r in passed)
                                                   for k in ("table", "source", "floor", "other")},
            "unique_removals": {c: sum(bad(r) == (c,) for r in removed) for c in CHECKS3},
            "removed_by_failing_checks": _tally("+".join(bad(r)) for r in removed),
            "strict3_by_mu_z": {"mu={} z={}".format(mu, z): _strict([r for r in rows if r["mu"] == mu and r["z_err"] == z],
                                                                   "round3", "strict3")
                                for mu in GRID["mu"] for z in GRID["z"]},
            "strict3_by_r": {"r={}".format(rr): _strict([r for r in rows if r["r"] == rr], "round3", "strict3")
                             for rr in GRID["r"]},
            "S2_fail_of_house_passes": sum(r["round3"]["S2"] is False for r in passed),
            "S2_fail_among_strict3": sum(r["round3"]["S2"] is False for r in strict),
            "squirt_over_5cm_of_house_passes": len(squirted),
            "squirt_over_5cm_after_a_slipped_first_grasp": sum(map(_first_grasp_slipped, squirted)),
            "squirt_m_median_of_squirts": _median([r["round3"]["squirt_m"] for r in squirted]),
            "squirt_speed_median_of_squirts": _median([r["round3"]["squirt_speed_mps"] for r in squirted]),
            "strict3_no_squirt_pass": sum(bool(r["round3"]["strict3_no_squirt"]) for r in rows),
            "squirt_max_m": max([r["round3"]["squirt_m"] for r in rows] or [0.0]),
            "reader_identity_max_mps": max([r["round2"]["readers"]["identity_mps"] for r in rows] or [0.0]),
        }
    return out


def render_round3(summary, title="Round 3"):
    lines = ["{}: D1, S3 and S4 beside HOUSE's unchanged check (prereg_round3.json sha256 {}); they never change its "
             "verdict".format(title, prereg_sha256(PREREG3_PATH)),
             "gate thresholds (frozen): " + json.dumps(LIMITS3, sort_keys=True)]
    for plan, s in summary.items():
        n, k = s["runs"], s["house_pass"]
        lines += ["", "plan: {}".format(plan),
                  "  HOUSE check passed {}/{}".format(k, n),
                  "  strict3 (HOUSE and D1 and S3 and S4) {}/{}".format(s["strict3_pass"], n)
                  + ("  NOTE: " + PREREG3["combined"]["firm_plan_note"] if plan in PLAN_NOTES else ""),
                  "  beside it, never the headline: strict3 and no squirt over {} m {}/{}".format(
                      SQUIRT_REPORT_M, s["strict3_no_squirt_pass"], n),
                  "  fails over all runs " + json.dumps(s["fail"]) + "; not applicable " + json.dumps(s["not_applicable"]),
                  "  fails among the {} HOUSE passes {}; D1 by surface {}".format(
                      k, json.dumps(s["fail_of_house_passes"]), json.dumps(s["D1_fail_of_house_passes_by_surface"])),
                  "  unique removals {}; removed passes by failing checks {}".format(
                      json.dumps(s["unique_removals"]), json.dumps(s["removed_by_failing_checks"])),
                  "  reported, never gating: S2 fails among HOUSE passes {}, among strict3 passes {}; squirt over {} m in "
                  "{} HOUSE passes, {} of them after a slipped first grasp, median {} m at {} m/s; longest squirt {} m".format(
                      s["S2_fail_of_house_passes"], s["S2_fail_among_strict3"], SQUIRT_REPORT_M,
                      s["squirt_over_5cm_of_house_passes"], s["squirt_over_5cm_after_a_slipped_first_grasp"],
                      s["squirt_m_median_of_squirts"], s["squirt_speed_median_of_squirts"], s["squirt_max_m"]),
                  "  reader identity max {} m/s (reader bug above 0.001)".format(s["reader_identity_max_mps"]),
                  "  strict3 by offset r: " + json.dumps(s["strict3_by_r"]),
                  "  strict3 by friction x grasp-height bias:"] + _grid(s["strict3_by_mu_z"])
    return "\n".join(lines) + "\n"


def score3(summary):
    """Round 3's predictions (prereg_round3.json predictions) against a confirmatory summary: rows (plan, quantity,
    measured % rounded to 2 places, [low, high], inside the range); None and None when no run measured the quantity."""
    def pct(n, of):
        return 100.0 * n / of if of else None
    rows = []
    for plan, s in summary.items():
        k = s["house_pass"]
        got = {"house_pass_pct_of_720": pct(k, s["runs"]),
               "strict3_pct_of_house_passes": pct(s["strict3_pass"], k),
               "S2_fail_pct_reported": pct(s["S2_fail_of_house_passes"], k),
               "S2_among_strict3_passes_pct": pct(s["S2_fail_among_strict3"], s["strict3_pass"]),
               "squirt_over_5cm_pct_of_house_passes": pct(s["squirt_over_5cm_of_house_passes"], k),
               "squirts_over_5cm_after_a_slipped_first_grasp_pct": pct(s["squirt_over_5cm_after_a_slipped_first_grasp"],
                                                                       s["squirt_over_5cm_of_house_passes"]),
               "strict3_no_squirt_pct_of_house_passes": pct(s["strict3_no_squirt_pass"], k),
               "squirt_m_median_of_squirts": s["squirt_m_median_of_squirts"],
               "squirt_speed_mps_median_of_squirts": s["squirt_speed_median_of_squirts"]}
        got.update({c + "_fail_pct": pct(s["fail_of_house_passes"][c], k) for c in CHECKS3})
        for key, pred in PREREG3["predictions"].get(plan, {}).items():
            if key == "unique_removals_pct":
                rows += [(plan, "unique_removals_pct." + c, pct(s["unique_removals"][c], k), rng)
                         for c, rng in pred.items()]
                continue
            rows.append((plan, key, got[key], pred["range"]))
            by_surface = s["D1_fail_of_house_passes_by_surface"]
            rows += [(plan, key + "." + sub, pct(by_surface[sub[len("of_which_"):]], k), rng)
                     for sub, rng in pred.items() if sub.startswith("of_which_")]
    return [(plan, key, None, list(rng), None) if v is None else
            (plan, key, round(v, 2), list(rng), rng[0] <= round(v, 2) <= rng[1]) for plan, key, v, rng in rows]


def render_round2(summary, title="Round 2"):
    lines = ["{}: physical checks S1-S3 beside HOUSE's unchanged check (prereg_round2.json sha256 {}); they never change "
             "its verdict".format(title, prereg_sha256()),
             "thresholds (frozen): " + json.dumps(LIMITS, sort_keys=True)]
    for plan, s in summary.items():
        n, k = s["runs"], s["house_pass"]
        lines += ["", "plan: {}".format(plan),
                  "  HOUSE check passed {}/{}".format(k, n),
                  "  strict (HOUSE and S1 and S2 and S3) {}/{}".format(s["strict_pass"], n)
                  + ("  NOTE: " + PREREG["combined"]["firm_plan_note"] if plan in PLAN_NOTES else ""),
                  "  fails over all runs " + json.dumps(s["fail"]) + "; not applicable " + json.dumps(s["not_applicable"]),
                  "  fails among the {} HOUSE passes {}; S1 by surface {}".format(
                      k, json.dumps(s["fail_of_house_passes"]), json.dumps(s["S1_fail_of_house_passes_by_surface"])),
                  "  unique removals {}; removed passes by failing checks {}; increment over round 1's flags {}".format(
                      json.dumps(s["unique_removals"]), json.dumps(s["removed_by_failing_checks"]),
                      s["increment_over_round1_flags"]),
                  "  reader identity max {} m/s (reader bug above 0.001; v_n against the plate's point velocity minus the "
                  "other body's, the prereg's plate-only wording at a static geom); momentum residual max {} (forces "
                  "withdrawn above 0.2)".format(s["reader_identity_max_mps"], s["momentum_residual_max"]),
                  "  force columns: squeeze across (20 ms) max {} N, press-down max {} N".format(
                      s["squeeze_across_20ms_max_n"], s["press_down_max_n"]),
                  "  diagnostics: link-only tilt > 1 deg {} runs; HOUSE passes still moving {}, ending 0.1-10 deg {}, "
                  "table support 0.90-0.98 {}".format(s["runs_link_only_tilt_over_1_deg"], s["passes_still_moving"],
                                                       s["passes_ending_0.1_to_10_deg"], s["passes_support_0.90_to_0.98"]),
                  "  listed: S1 fails whose 0.5 v_z^2/g at the h_KE step is within the threshold {}; table support "
                  "0.90-0.98 {}".format(json.dumps(s["S1_fails_vz_within_threshold"]), json.dumps(s["support_0.90_to_0.98"])),
                  "  S4 other items undisturbed (added after the freeze, NOT pre-registered, never in strict; limits {}): "
                  "fails over all runs {}, among HOUSE passes {}; strict and S4 {}/{}; strict passes S4 removes {}; "
                  "items {}".format(json.dumps(S4_LIMITS, sort_keys=True), s["S4_fail"], s["S4_fail_of_house_passes"],
                                    s["strict_s4_pass"], n, s["removed_by_S4_beyond_strict"], json.dumps(s["S4_items"])),
                  "  strict by offset r: " + json.dumps(s["strict_by_r"]),
                  "  strict by friction x grasp-height bias:"] + _grid(s["strict_by_mu_z"])
    return "\n".join(lines) + "\n"


def prereg_sha256(path=PREREG_PATH):
    """sha256 of a frozen pre-registration with LF line ends (a Windows checkout may have made them CRLF)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _tally(items):
    out = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items()))


def _rate(rows):
    return "{}/{}".format(sum(r["house_success"] for r in rows), len(rows))


def headline(where, rec):
    """One line for a nominal run (HOUSE's own friction, no offset, no bias): pass or fail, it is printed."""
    return "nominal, {}: HOUSE check {}, class {}, failures {}, unmet {}, hits {}".format(
        where, "passed" if rec["house_success"] else "FAILED", rec["class"], rec["failures"], rec["unmet"], rec["hits"])


def render_summary(summary, pins_, head=()):
    lines = list(head) + [
        "One-room plate trial: HOUSE's check, unchanged, judging MuJoCo-measured outcomes",
        "setup override: the plate spawns at spos {} on its counter, not at HOUSE's own spot (see the nominal lines)"
        .format(pins_["plate_spos"]),
        "labels: motion and contact = " + PHYSICAL + "; " + "; ".join("{} = {}".format(k, v) for k, v in
                                                                    sorted(LABELS.items())),
        "pins: " + json.dumps({k: pins_[k] for k in ("engine", "numpy", "python", "platform", "options", "timestep_s_as_run",
                                                     "round2_options", "mjcf_sha256_nominal", "addon_sha256",
                                                     "house_fingerprint")},
                              sort_keys=True)]
    for plan, s in summary.items():
        sym = s.get("symbolic") or {}
        lines += ["", "plan: {}".format(plan)] + (["  NOTE: " + PLAN_NOTES[plan]] if plan in PLAN_NOTES else []) + [
                  "  symbolic HOUSE ({}): success {}".format(sym.get("label", RULE), sym.get("house_success")),
                  "  physical: HOUSE check passed {}/{} runs ({:.1f} %)".format(
                      s["house_pass"], s["runs"], 100.0 * s["house_pass"] / max(1, s["runs"])),
                  "  measured hand force on the plate during pick_up (per side, pads and links): peak {} N over these "
                  "runs; HOUSE's crush force of the plate {} N ({}); HOUSE passes whose peak was above it {}".format(
                      s["hand_force_peak_n_max"], pins_.get("crush_force_n"), RULE, s["passes_hand_force_over_crush"]),
                  "  runs whose physics HOUSE rolled back (undone): {}".format(s["runs_with_undone_physics"]),
                  "  physical outcome classes: " + json.dumps(s["classes"]),
                  "  HOUSE failure labels: " + json.dumps(s["house_failures"]),
                  "  among HOUSE passes: dropped onto the table (landing > {} m) {}, tilted >= {} deg {}, grasp tilt "
                  "> 15 deg {}, clutter moved {}, passed only on a retry after a slip {}".format(
                      bridge.SETDOWN_FAST_M, s["passes_dropped_onto_destination"], scene.value("upright_deg"),
                      s["passes_tilted_on_destination"], s["passes_grasp_tilt_over_15_deg"],
                      s["passes_moving_clutter"], s["passes_after_a_slip"]),
                  "  HOUSE pass by offset r: " + json.dumps(s["by_r"]),
                  "  HOUSE pass by friction x grasp-height bias (offsets pooled):"] + _grid(s["by_mu_z"])
    return "\n".join(lines) + "\n"


_B = None


def _init(b):
    global _B
    _B = b


def _job(args):
    """One episode: (plan, run_id) or (plan, run_id, run_one keyword options)."""
    plan, run_id, opts = (tuple(args) + ({},))[:3]
    try:
        return run_one(_B, plan, run_id, **opts)[0]
    except Exception as exc:  # noqa: BLE001  (a crash is a result, never a silent success)
        return {"plan": plan, "run": run_id, "class": "provider_error", "error": "{}: {}".format(type(exc).__name__, exc)}


def sweep(out_dir, procs, salt=SALT, h_open=0.0, arm=None):
    import multiprocessing
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    b = built()
    baseline = {plan: symbolic(b, plan) for plan in PLANS}
    opts = {"salt": salt, "h_open": h_open, "arm": arm}
    # the nominal lines, their determinism assert and their sha pin run under the same flags as the jobs
    under = "" if arm is None and not h_open else ", under arm {} and h_open {} m".format(arm, h_open)
    nominal, _ = run_one(b, "reference", NOMINAL, **opts)
    again, _ = run_one(b, "reference", NOMINAL, **opts)
    assert nominal["state_sha256"] == again["state_sha256"], "the nominal run is not deterministic"
    own, _ = run_one(built(None), "reference", NOMINAL, **opts)
    head = [headline("plate at spos {} (setup override){}".format(PLATE_SPOS, under), nominal),
            headline("plate at HOUSE's own spot (no override){}".format(under), own), ""]
    jobs = [(plan, rid, opts) for plan in PLANS for rid in run_ids()]
    t = time.perf_counter()
    # processes, never threads; a fresh process per episode
    with multiprocessing.Pool(procs, initializer=_init, initargs=(b,), maxtasksperchild=1) as pool:
        records = pool.map(_job, jobs, chunksize=1)
    wall = time.perf_counter() - t
    with open(out / "runs.jsonl", "w", encoding="utf-8", newline="\n") as handle:
        for rec in records:
            handle.write(json.dumps(rec, sort_keys=True) + "\n")
    p = pins(b, arm)
    p.update(wall_s=round(wall, 1), procs=procs, nominal_state_sha256=nominal["state_sha256"], round2_options=opts,
             prereg_round2_sha256=prereg_sha256(), prereg_round3_sha256=prereg_sha256(PREREG3_PATH))
    crashed = [r for r in records if "house_success" not in r]
    good = [r for r in records if "house_success" in r]
    summary = summarize(good, baseline, p["crush_force_n"])
    # prereg combined.reported: r > 0 runs (the confirmatory set at SALT_ROUND2) apart from the r = 0 replication rows
    round2 = summarize_round2([r for r in good if r["r"] > 0])
    replication = summarize_round2([r for r in good if r["r"] == 0])
    round3, replication3 = summarize_round3([r for r in good if r["r"] > 0]), summarize_round3([r for r in good if r["r"] == 0])
    scored = score3(round3) if salt == SALT_ROUND3 else []
    with open(out / "summary.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump({"pins": p, "summary": summary, "round2": round2, "round2_replication": replication,
                   "round3": round3, "round3_replication": replication3, "round3_predictions": scored,
                   "crashed": crashed, "nominal": nominal, "house_spot": own}, handle, indent=1, sort_keys=True)
    title = ("Round 2 confirmatory runs (r > 0, salt {!r})" if salt == SALT_ROUND2 else
             "Round 2, r > 0 runs at salt {!r} (not the confirmatory set)").format(salt)
    title3 = ("Round 3 confirmatory runs (r > 0, salt {!r})" if salt == SALT_ROUND3 else
              "Round 3 checks, r > 0 runs at salt {!r} (not the confirmatory set)").format(salt)
    text = render_round3(round3, title3) + "\n" + render_round3(replication3, "Round 3, r = 0 replication rows (never "
                                                                              "scored)") + "\n"
    if scored:
        text += "Round 3 predictions (prereg_round3.json), measured % of HOUSE passes unless named, against the range:\n" + \
            "".join("  {} | {}: {} in {}: {}\n".format(pl, k, v, rng, word(ok)) for pl, k, v, rng, ok in scored)
    text = render_summary(summary, p, head) + "\n" + text + "\n" + render_round2(round2, title) + "\n" + render_round2(
        replication, "Round 2, r = 0 replication rows (never scored)") + "\ncrashed runs (no HOUSE verdict): {}\n{} runs " \
        "in {:.1f} s wall on {} processes\n".format(len(crashed), len(records), wall, procs)
    _write(out / "summary.txt", text)
    print(text)


def _pool(procs, jobs):
    import multiprocessing
    with multiprocessing.Pool(procs, initializer=_init, initargs=(built(),), maxtasksperchild=1) as pool:
        return pool.map(_job, jobs, chunksize=1)


def _jsonl(path, rows=None):
    """Read (rows None) or write a runs file."""
    if rows is None:
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle]
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.writelines(json.dumps(r, sort_keys=True) + "\n" for r in rows)


def official(out_dir, procs, previous_dir):
    """prereg_round3.json official_sweep: sweep() at round 3's salt (1440 confirmatory runs, 48 replication rows), then
    the regression checks on seen runs (named round-1 runs, squirt controls, C1) and the reader-invariance draw
    (extras.jsonl, own tables), the reproduction against round 2's official folder (previous_dir: its runs.jsonl and
    extras.jsonl), the mis-set rules and the scored predictions (official.txt / .json). Round 2's own driver is in git
    history (2261f73)."""
    out, prev = Path(out_dir), Path(previous_dir)
    sweep(out, procs, SALT_ROUND3)

    def key(r):
        return r["plan"], r["run"]

    def r3(r):
        return r.get("round3") or {}
    prev_grid = {key(r): r for r in _jsonl(prev / "runs.jsonl")}
    prev_named = {key(r): r for r in _jsonl(prev / "extras.jsonl") if r["kind"] == "named"}
    grid = {key(r): r for r in _jsonl(out / "runs.jsonl")}
    ref, firm = PLANS
    seen = PREREG3["regression_checks_on_seen_runs"]
    named, squirts = PREREG["named_old_salt_runs"], [tuple(s.rsplit(" ", 1)) for s in seen["squirt_controls"]]
    pairs = random.Random("round3-invariance").sample(sorted(prev_grid), 10)
    jobs = ([("named", (firm, rid, {})) for rid in named["old_salt_extra_ids"]] +
            [("squirt", (p, rid, {"salt": seen["squirt_controls_salt"]})) for p, rid in squirts] +
            [("C1", (ref, "mu={},r=0.0,z=0.0,rep=0".format(mu), {"h_open": h})) for mu in GRID["mu"]
             for h in (0.01, 0.03, 0.05)] +
            [("on", (p, rid, {"salt": SALT_ROUND2})) for p, rid in pairs] +
            [("off", (p, rid, {"salt": SALT_ROUND2, "readers": False})) for p, rid in pairs + [(ref, NOMINAL)]])
    extras = [dict(r, kind=kind) for (kind, _), r in zip(jobs, _pool(procs, [j for _, j in jobs]))]
    _jsonl(out / "extras.jsonl", extras)
    of = {k: {key(r): r for r in extras if r["kind"] == k} for k in ("named", "squirt", "on", "off")}     # C1 ids repeat
    c1 = {h: [r for (_, _, o), r in zip([j for _, j in jobs], extras) if o.get("h_open") == h] for h in (0.01, 0.03, 0.05)}

    def facts(rid):                     # a named round-1 run: its r = 0 row of this sweep, else its round-1-salt rerun
        return (grid if ",r=0.0," in rid else of["named"]).get((firm, rid), {})

    def same(r, o):
        return all(o.get(k) == r.get(k) for k in ("house_success", "class", "state_sha256"))

    def gate_fails(r):
        return not all(r3(r).get(c) is True for c in CHECKS3)
    rows = ([(r, prev_grid.get(key(r), {})) for r in grid.values() if r.get("r") == 0.0] +
            [(r, prev_named.get(key(r), {})) for r in of["named"].values()] +
            [(r, prev_grid.get(key(r), {})) for r in of["squirt"].values()])
    nominal = json.loads((out / "summary.json").read_text(encoding="utf-8"))["nominal"]
    d1_fail = sum(r3(facts(rid)).get("D1") is False for rid in named["S1_positives"])
    s3_pass = [rid for rid in named["S3_positives"] if r3(facts(rid)).get("S3") is True]
    sq = [["{} | {}".format(p, rid), r3(r).get("D1"), r3(r).get("squirt_m")] for (p, rid), r in sorted(of["squirt"].items())]
    conf = summarize_round3([r for r in grid.values() if r.get("r", 0) > 0 and "round3" in r])
    rp, fp = conf[ref], conf[firm]

    def share(n, s):
        return n / max(1, s["house_pass"])
    doc = {
        "reproduction": {"rows": len(rows), "equal_round2": sum(same(r, o) for r, o in rows),
                         "differ": sorted("{} | {}".format(*key(r)) for r, o in rows if not same(r, o))},
        "reader_invariance": {"pairs": ["{} | {}".format(*p) for p in pairs],
                              "on_equals_off": sum(of["on"][p].get("state_sha256") == of["off"][p].get("state_sha256")
                                                   for p in pairs),
                              "on_equals_round2": sum(of["on"][p].get("state_sha256") == prev_grid[p]["state_sha256"]
                                                      for p in pairs),
                              "nominal_off_equals_on": of["off"][(ref, NOMINAL)].get("state_sha256") ==
                              nominal["state_sha256"]},
        # prereg_round3.json regression_checks_on_seen_runs: a miss is a code change, not a failed prediction
        "regression_checks": {
            "D1_positives_failing_D1": [d1_fail, len(named["S1_positives"])], "S3_positives_passing_S3": s3_pass,
            "squirt_controls_plan_run_D1_squirt_m": sq,
            "squirt_controls_all_pass_D1_and_read_over_0.1_m": all(d is True and (p or 0.0) > 0.1 for _, d, p in sq),
            "C1": {str(h): {"house_pass": sum(bool(r.get("house_success")) for r in rs),
                            "D1_pass": sum(r3(r).get("D1") is True for r in rs),
                            "D1_table_h_m": [(r3(r).get("D1_by_surface_m") or {}).get("table") for r in rs]}
                   for h, rs in c1.items()}},
        "mis_set": {"nominal_fails_a_gate_check": gate_fails(nominal),
                    "D1_table_over_2pct_of_ref_passes": share(rp["D1_fail_of_house_passes_by_surface"]["table"], rp) > 0.02,
                    "S3_over_2pct_of_ref_passes": share(rp["fail_of_house_passes"]["S3"], rp) > 0.02,
                    "S4_over_1pct_of_ref_passes": share(rp["fail_of_house_passes"]["S4"], rp) > 0.01,
                    "reader_identity_over_0.001": max(s["reader_identity_max_mps"] for s in conf.values()) > 0.001},
        "too_lenient": share(fp["house_pass"] - fp["strict3_pass"], fp) < 0.03,
        "too_strict": share(rp["house_pass"] - rp["strict3_pass"], rp) > 0.025 or gate_fails(nominal),
        "predictions": score3(conf)}
    with open(out / "official.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump(doc, handle, indent=1, sort_keys=True)
    text = ("Round 3 official sweep: the rows beside the confirmatory table (prereg_round3.json official_sweep)\n" +
            "\n".join("{}: {}".format(k, json.dumps(v, sort_keys=True)) for k, v in sorted(doc.items())) + "\n\n" +
            render_round3(summarize_round3([r for r in of["named"].values() if "round3" in r]),
                          "Named round-1 runs at round 1's salt") + "\n" +
            render_round3(summarize_round3([r for r in of["squirt"].values() if "round3" in r]),
                          "Squirt controls at round 2's salt") + "\n" +
            render_round3(summarize_round3([dict(r, plan="C1 controls") for r in extras if r["kind"] == "C1" and "round3" in r]),
                          "Control C1 (reported alone, never in the rates)"))
    _write(out / "official.txt", text)
    print(text)


def sensitivity(out_dir, procs):
    """prereg_round3.json sensitivity_arm, after official() into the same folder (its runs.jsonl are the runs as built):
    per plan 100 confirmatory runs, plus the firm plan's z +15 mm cell, under four solver arms; links_off on every firm
    confirmatory run whose as-built run had a link contact."""
    out = Path(out_dir)
    built_runs = {(r["plan"], r["run"]): r for r in _jsonl(out / "runs.jsonl")}
    ref, firm = PLANS
    ids = sorted(rid for rid in run_ids() if ",r=0.0," not in rid)
    sample = {p: random.Random("round3-sensitivity:" + p).sample(ids, 100) for p in PLANS}
    z15 = [rid for rid in run_ids() if ",z=0.015," in rid]
    links = [rid for rid in ids if any(n.startswith("robot_link") and f > 0 for n, f in
                                       ((built_runs[(firm, rid)].get("round2") or {}).get("readers") or {}).get("geom_force_n", {}).items())]
    runs = {ref: sample[ref], firm: sorted(set(sample[firm]) | set(z15))}
    jobs = [(p, rid, {"salt": SALT_ROUND3, "arm": arm}) for arm in ("dt1", "tor0025", "tor001", "solref001")
            for p in PLANS for rid in runs[p]] + [(firm, rid, {"salt": SALT_ROUND3, "arm": "links_off"}) for rid in links]
    t = time.perf_counter()
    recs = _pool(procs, jobs)
    _jsonl(out / "sensitivity_runs.jsonl", recs)

    def rate(rows, k):
        return sum(bool(r.get(k) if k == "house_success" else (r.get("round3") or {}).get(k)) for r in rows)
    lines = ["Round 3 sensitivity arm (prereg_round3.json sensitivity_arm; outside the rates): {} runs, {:.0f} s wall, "
             "crashed {}".format(len(recs), time.perf_counter() - t, sum("house_success" not in r for r in recs))]
    flags = []
    for arm in ("dt1", "tor0025", "tor001", "solref001", "links_off"):
        for plan in PLANS:
            got = {r["run"]: r for (p, _, o), r in zip(jobs, recs) if p == plan and o["arm"] == arm}
            if not got:
                continue
            base = {rid: built_runs[(plan, rid)] for rid in got}
            agree = {rid: rate([got[rid]], "strict3") == rate([base[rid]], "strict3") for rid in got}
            lines.append("{} / {}: {} runs; as built vs arm: HOUSE {}/{}, strict3 {}/{}; gate fails {}; S2 fails {}; "
                         "strict3 agreement {}/{}".format(
                             arm, plan, len(got), rate(base.values(), "house_success"), rate(got.values(), "house_success"),
                             rate(base.values(), "strict3"), rate(got.values(), "strict3"),
                             json.dumps({c: [sum((x.get("round3") or {}).get(c) is False for x in v.values())
                                             for v in (base, got)] for c in CHECKS3}),
                             [sum((x.get("round3") or {}).get("S2") is False for x in v.values()) for v in (base, got)],
                             sum(agree.values()), len(agree)))
            s = [rid for rid in sample[plan] if rid in got]
            if s:
                shift = 100.0 * (rate([got[r] for r in s], "strict3") - rate([base[r] for r in s], "strict3")) / len(s)
                house = 100.0 * (rate([got[r] for r in s], "house_success") - rate([base[r] for r in s], "house_success")) / len(s)
                lines.append("  on the plan's 100-run sample: strict3 shift {:+.1f} points (HOUSE {:+.1f})".format(shift, house))
                if abs(shift) > 5:
                    flags.append("{}: {} strict3 rate solver-dependent in this model ({:+.1f} points)".format(arm, plan, shift))
            for z in GRID["z"]:
                cell = [rid for rid in got if ",z={},".format(z) in rid]
                if len(cell) >= 10:
                    k = sum(agree[rid] for rid in cell)
                    lines.append("  z {:+.0f} mm: strict3 agreement {}/{}".format(z * 1000, k, len(cell)))
                    if k < 0.9 * len(cell):
                        flags.append("{}: {} z {:+.0f} mm cell's removed-pass cross-tab is one draw, not attributable "
                                     "to the plan ({}/{})".format(arm, plan, z * 1000, k, len(cell)))
            if arm == "links_off":
                n = [sum(bool(x.get("house_success")) and not (x.get("round3") or {}).get("strict3") for x in v.values())
                     for v in (base, got)]
                changed = sum(got[rid].get("state_sha256") != base[rid].get("state_sha256") for rid in got)
                lines.append("  HOUSE passes failing a gate check: as built {}, links_off {}; engine state changed in {} of "
                             "{} runs".format(n[0], n[1], changed, len(got)))
                if abs(n[1] - n[0]) > n[0] / 2.0:
                    flags.append("links_off: the firm strict3 rate is gripper-model dependent ({} -> {})".format(*n))
    text = "\n".join(lines + ["", "reading rules that fired:"] + (flags or ["none"])) + "\n"
    _write(out / "sensitivity.txt", text)
    print(text)


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


DATA_MARKER = "/*__REPLAY_DATA__*/"
THREE_URL = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"


def render_replay(doc):
    from house_sim.eval.viewer import embed_json
    template = (ROOT / "replay.html").read_text(encoding="utf-8")
    head, tail = template.split(DATA_MARKER, 1)
    return head + embed_json(doc) + tail


def replay_notes(plan):
    """The notes the replay prints beside a plan's verdict and beside each round's strict checks (none for the
    reference): the plan's own note and the preregs' firm-plan notes."""
    if plan not in PLAN_NOTES:
        return {}
    return {"plan": PLAN_NOTES[plan], "round2": PREREG["combined"]["firm_plan_note"],
            "round3": PREREG3["combined"]["firm_plan_note"]}


def export(run_id, plan, path, **opts):
    b = built()
    frames = []
    record, prov = run_one(b, plan, run_id, frames=frames, **opts)
    aims = [e["planned_xy"] for e in prov.log if "planned_xy" in e and not e.get("undone")]
    doc = {"format": "house-physics-replay/1", "units": "m", "up": "z", "quat_order": "wxyz", "fps": 50,
           "target": b["bindings"]["item"], "supports": [b["bindings"]["src"], b["bindings"]["dst"]],
           "bodies": prov.body_names(), "frame_layout": "t, then x y z qw qx qy qz per body", "geoms": prov.geoms(),
           "frames": frames, "record": {k: v for k, v in record.items() if k != "final"}, "pins": pins(b, opts.get("arm")),
           "notes": replay_notes(plan), "set_down_xy": aims[-1] if aims else None,     # HOUSE's chosen spot, last place
           "rule": RULE, "check_names": {c["id"]: c["name"].split(":")[0] for c in PREREG["checks"] + PREREG3["checks"]}}
    _write(path, render_replay(doc))
    return record, len(frames)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m house_physics.trial")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("nominal")
    opt = argparse.ArgumentParser(add_help=False)
    opt.add_argument("--salt", default=SALT)
    opt.add_argument("--h-open", type=float, default=0.0)
    opt.add_argument("--arm", choices=sorted(scene.ARMS))
    sw = sub.add_parser("sweep", parents=[opt])
    sw.add_argument("--out", required=True)
    sw.add_argument("--procs", type=int, default=6)
    of = sub.add_parser("official")
    of.add_argument("--out", required=True)
    of.add_argument("--previous", required=True, help="round 2's official folder (its runs.jsonl and extras.jsonl)")
    of.add_argument("--procs", type=int, default=6)
    se = sub.add_parser("sensitivity")
    se.add_argument("--out", required=True, help="the folder official wrote")
    se.add_argument("--procs", type=int, default=6)
    ex = sub.add_parser("export", parents=[opt])
    ex.add_argument("--run", default=NOMINAL)
    ex.add_argument("--plan", default="reference", choices=PLANS)
    ex.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        import mujoco  # noqa: F401
    except ImportError:
        print("house_physics needs mujoco (pip install mujoco==3.17.0 on Python >= 3.10)", file=sys.stderr)
        return 2
    if a.cmd == "nominal":      # printed as measured, pass or fail, and stamped with the code that produced it
        doc = {"addon_sha256": addon_sha256()}
        for key, spos in (("setup_override_spot", PLATE_SPOS), ("house_spot", None)):
            record, _ = run_one(built(spos), "reference", NOMINAL)
            doc[key] = {k: v for k, v in record.items() if k != "steps"}
        print(json.dumps(doc, indent=1, sort_keys=True))
    elif a.cmd == "sweep":
        sweep(a.out, a.procs, a.salt, a.h_open, a.arm)
    elif a.cmd == "official":
        official(a.out, a.procs, a.previous)
    elif a.cmd == "sensitivity":
        sensitivity(a.out, a.procs)
    else:
        record, n = export(a.run, a.plan, a.out, salt=a.salt, h_open=a.h_open, arm=a.arm)
        print("wrote", a.out, "frames", n, "class", record["class"], "HOUSE success", record["house_success"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
