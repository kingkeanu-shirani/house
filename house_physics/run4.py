"""Physics round 4's driver: runs a task's HOUSE plans with the MuJoCo provider, prints HOUSE's unchanged verdict first
and the task's pre-registered physical checks beside it (house_physics/prereg_<task>_r<ROUND>.json, read, never restated).
A run whose MuJoCo numerics blew up (bridge.Diverged) gets no verdict and is counted apart from every rate: a post-hoc
exclusion added after round 2's sweeps, printed as such. Over the 800-line soft ceiling on purpose: each prereg pins this
file's sha256 (code_at_freeze), so the drivers stay in one place and a post-freeze change reads as one diff.

usage (from the project root, with mujoco on Python >= 3.10):
  python -m house_physics.run4 nominal A                        the nominal reference, twice (determinism), and
                                                                every other plan once at the nominal
  python -m house_physics.run4 official A --out DIR [--procs 3]  the official sweep, control C1 and the scoring
  python -m house_physics.run4 sensitivity A --out DIR [--procs 3]   the sensitivity arm (after official)
  python -m house_physics.run4 nominal B / official B --out DIR [--procs 3]   task B (its gasket arm is in official)
  python -m house_physics.run4 nominal C / official C --out DIR [--procs 3]   task C
"""
import argparse
import hashlib
import json
import math
import random
import sys
import time
from pathlib import Path

from house_sim.tasks.runner import capture_run, make_env

from . import PHYSICAL, RULE, bridge, fridge, scene, tasks, trial

ROOT = Path(__file__).resolve().parent
ROUND = 2                               # round 1's runs came from commits 527c6d9 (A), 9c77783 (B), f4cb5d9 (C)
SALT = {"A": "house_physics:A:r2:", "B": None, "C": "house_physics:C:r2:"}   # task B draws nothing
C1_H_OPEN = (0.01, 0.03, 0.05)
LABELS = {"verdict": "HOUSE check, unchanged (printed first)",
          "open_close": RULE + " (HOUSE's open and close; the door stands static at its assumed angle)",
          "zone": RULE + " (HOUSE's storage-zone rule decides where the milk belongs)",
          "walk_and_time": RULE + " (HOUSE grid walk and declared durations; the robot base is not simulated)",
          "hand": "assumed gantry side hand: no arm and no reach limit, a scripted open-loop path"}


def prereg_sha256(task):
    return hashlib.sha256((ROOT / tasks.TASKS[task]["prereg"]).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def addon_sha256():
    h = hashlib.sha256()
    for path in sorted(ROOT.glob("*.py")) + sorted(ROOT.glob("prereg_*.json")):
        h.update(path.name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def changes_after_freeze(task):
    """One line: the files the task's prereg pinned at its freeze (code_at_freeze) whose bytes differ now."""
    frozen = tasks.prereg(task)["code_at_freeze"]
    changed = []
    for path, sha in sorted(frozen["sha256"].items()):
        now = hashlib.sha256((ROOT.parent / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if now != sha:
            changed.append("{} ({} at the freeze, {} now)".format(path, sha[:8], now[:8]))
    return "changes after the freeze ({}): {}".format(frozen["commit"].split()[0], "; ".join(changed) or "none")


def word(ok):
    return {True: "held", False: "MISSED", None: "NOT TESTED"}[ok]


def claim(*groups):
    """A prediction about every run of each group (True: the run did as predicted): held, missed when a run broke it,
    None (not tested) when no run broke it but a group has no run to test it."""
    if not all(all(g) for g in groups):
        return False
    return True if all(groups) else None


def nominal_claim(rec, strict):
    """P1 of each task: the nominal reference passes HOUSE and its strict check (a diverged run tests nothing)."""
    return claim([] if rec.get("class") == "diverged" else [bool(rec["house_success"] and rec["checks"][strict])])


def diverged_note(n):
    return ("diverged runs: {} (MuJoCo's numerics blew up: no HOUSE verdict, kept out of every rate and prediction "
            "above; a post-hoc exclusion added after round 2's sweeps, provider.V_DIVERGED)".format(n))


def h1_limit(task):
    return next(c for c in tasks.prereg(task)["checks"] if c["id"] == "H1")["threshold"]["v_max_mps"]


def plan_options(w, b, plan):
    """Task A's controller settings per plan (prereg_A_r2.json scene.hand): the reference turns the wrist to the
    fridge's outward normal at fridge.ASSUMED grasp_frac (0.6 in round 2, 0.4 in round 1); the door-bin plan away from
    the door at 0.6."""
    if plan != tasks.A_DOOR_PLAN:
        return {}
    bb = b["bindings"]
    yaw = fridge.door_pose(w, bb["fridge"], bb["counter"], fridge.value("door_open_deg"))[2]
    return {"side_yaw": yaw + 180.0, "grasp_frac": 0.6}


def make_provider(task, env, b, plan, p, h_open=0.0, arm=None, frames=None):
    from .fridge_provider import FridgeProvider
    bb, t = b["bindings"], tasks.TASKS[task]

    class Reading(FridgeProvider):
        """FridgeProvider plus task A's reported clearance (prereg reported_not_gating.clearance_m)."""
        clearance = None
        stepped = FridgeProvider.stepped + ("clearance",)

        def _measure(self, acc):
            super()._measure(acc)
            dm = fridge.dims(env.world, self.unit)
            if self.shelf is None or self.shelf + 1 >= len(dm["shelves"]):
                return
            fr = fridge.frame(env.world, self.unit)
            x, y, z = (float(v) for v in self.d.qpos[self.qa:self.qa + 3])
            c, s = math.cos(math.radians(fr[2])), math.sin(math.radians(fr[2]))
            lx = (x - fr[0]) * c + (y - fr[1]) * s
            r, hh = (float(v) for v in self.m.geom_size[self.tgt][:2])
            if lx - r < dm["x_front"]:
                tilt = math.radians(self._tilt())
                top = z + hh * math.cos(tilt) + r * math.sin(tilt)
                gap = dm["shelves"][self.shelf + 1] - fridge.value("shelf_thickness_m") - top
                self.clearance = gap if self.clearance is None else min(self.clearance, gap)

    return Reading(env, bb[t["target"]], bb[t["source"]], bb[t["unit"]], mu=p["mu"], offset=p["offset"],
                   z_err=p["z_err"], frames=frames, h_open=h_open, arm=arm, **plan_options(env.world, b, plan))


def shelf_load_kg(prov):
    """Summed world +z force the destination geom exerts on what rests on it, over g (kg)."""
    import mujoco
    import numpy as np
    if prov.dest_geom is None:
        return None
    g, f6, total = prov.names.index(prov.dest_geom), np.zeros(6), 0.0
    for i in range(prov.d.ncon):
        g1, g2 = int(prov.d.contact.geom1[i]), int(prov.d.contact.geom2[i])
        if g not in (g1, g2):
            continue
        mujoco.mj_contactForce(prov.m, prov.d, i, f6)
        force = prov.d.contact.frame[i].reshape(3, 3).T @ f6[:3]       # on geom2
        total += float(force[2]) if g == g1 else -float(force[2])
    return total / 9.81


def run_one(task, b, plan, run_id, salt=None, h_open=0.0, arm=None, frames=None):
    p = trial.perturbation(run_id, SALT[task] if salt is None else salt)
    t0 = time.perf_counter()
    env = make_env(b["config"], b["task"], b["seed"])
    prov = make_provider(task, env, b, plan, p, h_open, arm, frames)
    env.outcome_provider = prov
    house_t = env.world.s.get("time_s", 0.0)
    _, reached, exc = capture_run(env, b["plans"][plan], b["bindings"])
    final = prov.finish(env)
    ev, left = trial.verdict(env, exc)
    disagree = bridge.disagreement(env.world, prov.target, final)
    if env.world.s["entities"][prov.target].get("relation") == "in":
        disagree = None             # r2: HOUSE keeps no spot inside a container; r1 compared one and called it disagree
    simulated = {e["step"] for e in prov.log if e["label"] == PHYSICAL}
    steps = []
    for i, h in enumerate(env._history):
        steps.append({"step": i + 1, "action": h["command"]["action"], "ok": h["ok"],
                      "label": PHYSICAL if i + 1 in simulated else RULE, "house_s": round(h["time_s"] - house_t, 3)})
        house_t = h["time_s"]
    place = [e for e in prov.log if e["verb"] == "place" and "planned_xy" in e]
    facts = [e["facts"] for e in prov.log if "facts" in e and not e.get("undone")]
    speeds = {}
    for fct in facts:
        for k, v in fct.get("h1_mps", {}).items():
            speeds[k] = max(speeds.get(k, 0.0), v)
    rec = {"task": task, "plan": plan, "run": run_id, "mu": p["mu"], "r": float(run_id.split(",")[1][2:]),
           "z_err": p["z_err"], "theta_deg": p["theta_deg"], "h_open": h_open, "arm": arm,
           "house_success": ev["success"], "failures": ev["failures"], "unmet": left,
           "class": trial.classify(prov.log, final, disagree), "disagree": disagree,
           "error": None if exc is None or isinstance(exc, bridge.Unmapped) else "{}: {}".format(
               type(exc).__name__, exc)[:300],
           "steps": steps, "final": final, "labels": LABELS,
           "placement_err_m": round(math.dist(final["xy"], place[-1]["planned_xy"]), 5) if place else None,
           "hits": sorted({h for f in facts for h in f["hits"]}),
           "events": [{k: e.get(k) for k in ("step", "verb", "label", "t0", "t1", "outcome", "unmapped", "undone")}
                      for e in prov.log],
           "sim_s": round(float(prov.d.time), 3), "wall_s": None, "state_sha256": prov.state_sha256(),
           "reached": reached, "dest_geom": prov.dest_geom, "h1_mps": speeds, "v_peak_mps": round(prov.v_peak, 4)}
    tgt = env.world.s["entities"][prov.target]      # P3: where HOUSE has it and why its storage clause fails
    rec["storage"] = {"location": tgt.get("location"), "in_door_bin": tgt.get("location") in prov.bins,
                      "zone": tgt.get("_zone"), "issue": tgt.get("_storage_issue")}
    if rec["error"] and rec["class"] != "unmapped":
        rec["class"] = "provider_error"
    bb, t = b["bindings"], tasks.TASKS[task]
    q, rest = prov.round2(), prov.r2.at_rest(prov.d)
    dest_id = bridge.fridge_rest(prov.dest_geom, prov.unit, prov.bins, prov.shelf) if prov.dest_geom else None
    on_dest = dest_id is not None and dest_id in final["rest_on"]
    checks = trial.judge3(q, rest, on_dest, ev["success"], bb[t["source"]], prov.dest_geom, prov.room)
    ok, over = bridge.h1(speeds, h1_limit(task))
    checks.update(H1=ok, H1_over=over, strictA=bool(checks["strict3"]) and ok)
    rec["checks"] = trial._rounded(checks)
    rec["rest"] = trial._rounded(rest)
    rec["reported"] = trial._rounded({"shelf_load_kg": shelf_load_kg(prov), "clearance_m": prov.clearance,
                                      "S2": checks["S2"], "theta_carry_deg": q["theta_carry_deg"],
                                      "identity_mps": q["identity_mps"]})
    rec["wall_s"] = round(time.perf_counter() - t0, 3)
    return rec, prov


# ----- summaries ------------------------------------------------------------------------------------------------------
GATE = ("D1", "S3", "S4", "H1")
A_SCOPE = ("HOUSE's check reads where HOUSE has the carton (location, shelf, storage zone) and keeps no measured pose or "
           "tilt: a HOUSE pass is not evidence of an upright placement")


def summarize(rows):
    out, up = {}, scene.value("upright_deg")
    for plan in sorted({r["plan"] for r in rows}):
        every = [r for r in rows if r["plan"] == plan and "checks" in r]
        rs = [r for r in every if r["class"] != "diverged"]
        passed = [r for r in rs if r["house_success"]]
        mapped = [r for r in rs if r["class"] not in ("unmapped", "provider_error")]
        by_zone = [r for r in mapped if not r["house_success"] and r["storage"]["issue"] == "warm_door_zone"]

        def bad(r):
            return tuple(c for c in GATE if r["checks"][c] is not True)
        removed = [r for r in passed if bad(r)]
        loads = sorted(r["reported"]["shelf_load_kg"] for r in passed if r["reported"]["shelf_load_kg"] is not None)
        gaps = sorted(r["reported"]["clearance_m"] for r in rs if r["reported"]["clearance_m"] is not None)
        out[plan] = {
            "runs": len(rs), "diverged": len(every) - len(rs), "house_pass": len(passed),
            "strictA_pass": sum(r["checks"]["strictA"] for r in rs),
            "fail": {c: sum(r["checks"][c] is False for r in rs) for c in GATE},
            "not_applicable": {c: sum(r["checks"][c] is None for r in rs) for c in GATE},
            "fail_of_house_passes": {c: sum(r["checks"][c] is not True for r in passed) for c in GATE},
            "tilted_among_failing_passes": {c: sum(r["checks"][c] is not True and r["final"]["tilt_deg"] >= up
                                                   for r in passed) for c in GATE},
            "zone_rule": {"mapped": len(mapped), "fail_by_zone": len(by_zone),
                          "in_door_bin": sum(r["storage"]["in_door_bin"] for r in mapped),
                          "in_door_bin_fail_by_zone": sum(r["storage"]["in_door_bin"] for r in by_zone),
                          "storage_issues": trial._tally(str(r["storage"]["issue"]) for r in mapped)},
            "D1_fail_of_house_passes_by_surface": {k: sum(k in r["checks"]["D1_fails_on"] for r in passed)
                                                   for k in ("table", "source", "floor", "other")},
            "unique_removals": {c: sum(bad(r) == (c,) for r in removed) for c in GATE},
            "removed_by_failing_checks": trial._tally("+".join(bad(r)) for r in removed),
            "classes": trial._tally(r["class"] for r in rs),
            "house_failures": trial._tally(f for r in rs for f in r["failures"]),
            "strictA_by_mu_z": {"mu={} z={}".format(mu, z): "{}/{}".format(
                sum(r["checks"]["strictA"] for r in rs if r["mu"] == mu and r["z_err"] == z),
                sum(1 for r in rs if r["mu"] == mu and r["z_err"] == z)) for mu in trial.GRID["mu"] for z in trial.GRID["z"]},
            "house_by_mu_z": {"mu={} z={}".format(mu, z): trial._rate([r for r in rs if r["mu"] == mu and r["z_err"] == z])
                              for mu in trial.GRID["mu"] for z in trial.GRID["z"]},
            "strictA_by_r": {"r={}".format(rr): "{}/{}".format(sum(r["checks"]["strictA"] for r in rs if r["r"] == rr),
                                                               sum(1 for r in rs if r["r"] == rr)) for rr in trial.GRID["r"]},
            "runs_by_z": {"z={}".format(z): sum(r["z_err"] == z for r in rs) for z in trial.GRID["z"]},
            "H1_fail_by_z": {"z={}".format(z): sum(r["checks"]["H1"] is False for r in rs if r["z_err"] == z)
                             for z in trial.GRID["z"]},
            "H1_geoms": trial._tally(g for r in rs for g in r["checks"]["H1_over"]),
            "S4_items": trial._tally(n for r in rs for n in r["checks"]["S4_items"]),
            "S2_fail_of_house_passes": sum(r["checks"]["S2"] is False for r in passed),
            "shelf_load_kg_median_of_passes": trial._median(loads), "shelf_load_kg_max": loads[-1] if loads else None,
            "clearance_m_min": gaps[0] if gaps else None, "clearance_m_median": trial._median(gaps),
            "reader_identity_max_mps": max([r["reported"]["identity_mps"] for r in rs] or [0.0]),
            "unmapped": sum(r["class"] == "unmapped" for r in rs),
            "wall_s_median": trial._median([r["wall_s"] for r in rs]),
        }
    return out


def mis_set(s_ref, nominal):
    """prereg_A_r1/r2.json mis_set_rules on the reference's summary: {check: [rules that fired]}."""
    fired, tilt = {c: [] for c in GATE}, nominal["final"]["tilt_deg"]
    tipped = "" if tilt < scene.value("upright_deg") else (
        " (the nominal carton ended tilted {} deg: the check caught a real tip-over by the controller, not a threshold "
        "shown wrong; HOUSE's check keeps no pose)".format(tilt))
    for c in GATE:
        if nominal["house_success"] and nominal["checks"][c] is not True:
            fired[c].append("the nominal reference fails it while HOUSE passes" + tipped)
    k = max(1, s_ref["house_pass"])
    for c, lim in (("D1", 2.0), ("S3", 2.0), ("S4", 1.0), ("H1", 2.0)):
        if 100.0 * s_ref["fail_of_house_passes"][c] / k > lim:
            fired[c].append("{} of {} reference HOUSE passes fail it (limit {} %; {} of them ended tilted)".format(
                s_ref["fail_of_house_passes"][c], s_ref["house_pass"], lim, s_ref["tilted_among_failing_passes"][c]))
    if s_ref["reader_identity_max_mps"] > 0.001:
        fired["D1"].append("reader identity {} m/s".format(s_ref["reader_identity_max_mps"]))
    return {c: v for c, v in fired.items() if v}


def score(summary, nominal, controls):
    """prereg_A_r1/r2.json predictions P1-P4: (id, held, measured)."""
    ref, door = summary.get("reference"), summary.get(tasks.A_DOOR_PLAN)
    rows = [("P1", nominal_claim(nominal, "strictA"),
             "nominal: HOUSE {}, strictA {}".format(nominal["house_success"], nominal["checks"]["strictA"]))]
    by = {h: [c for c in controls if c["h_open"] == h and c["class"] != "diverged"] for h in C1_H_OPEN}
    p2 = claim([bool(c["checks"]["D1"]) for c in by[0.01]], [not c["checks"]["D1"] for c in by[0.03]],
               [not c["checks"]["strictA"] for c in by[0.05]])
    rows.append(("P2", p2, "D1 pass at 0.01: {}/{}; D1 pass at 0.03: {}/{}; strictA pass at 0.05: {}/{}".format(
        sum(c["checks"]["D1"] is True for c in by[0.01]), len(by[0.01]), sum(c["checks"]["D1"] is True for c in by[0.03]),
        len(by[0.03]), sum(bool(c["checks"]["strictA"]) for c in by[0.05]), len(by[0.05]))))
    if door:     # as written: every run whose place maps (no Unmapped) fails HOUSE by the zone rule (warm_door_zone)
        z = door["zone_rule"]
        rows.append(("P3", z["fail_by_zone"] == z["mapped"] if z["mapped"] else None,
                     "{} of {} runs whose place maps fail HOUSE by the zone rule (storage issues {}); {} of them ended in "
                     "a door bin, {} of those failing by the zone rule (a carton not in the bin cannot test it)".format(
                         z["fail_by_zone"], z["mapped"], json.dumps(z["storage_issues"]), z["in_door_bin"],
                         z["in_door_bin_fail_by_zone"])))
    if ref:
        hi, lo = ref["H1_fail_by_z"]["z=0.02"], ref["H1_fail_by_z"]["z=0.0"]
        p4 = hi >= lo if ref["runs_by_z"]["z=0.02"] and ref["runs_by_z"]["z=0.0"] else None
        rows.append(("P4", p4, "H1 fails at z +20 mm {} vs at 0 {}{}".format(
            hi, lo, " (held, trivially)" if p4 and hi == lo == 0 else "")))
    return rows


def render(summary, head=(), mis=None, scored=(), notes=None):
    lines = list(head)
    for plan, s in summary.items():
        n, k = s["runs"], s["house_pass"]
        lines += ["", "plan: {}".format(plan), "  HOUSE check passed {}/{} (no verdict, unmapped: {} of the {}; diverged "
                                               "{}, kept out)".format(k, n, s["unmapped"], n, s["diverged"]),
                  "  strictA (HOUSE and D1 and S3 and S4 and H1) {}/{}".format(s["strictA_pass"], n)
                  + ("  NOTE: " + notes[plan] if notes and plan in notes else ""),
                  "  classes " + json.dumps(s["classes"]) + "; HOUSE failures " + json.dumps(s["house_failures"]),
                  "  fails over all runs " + json.dumps(s["fail"]) + "; not applicable " + json.dumps(s["not_applicable"]),
                  "  fails among the {} HOUSE passes {}; D1 by surface {}".format(
                      k, json.dumps(s["fail_of_house_passes"]), json.dumps(s["D1_fail_of_house_passes_by_surface"])),
                  "  unique removals {}; removed passes by failing checks {}".format(
                      json.dumps(s["unique_removals"]), json.dumps(s["removed_by_failing_checks"])),
                  "  H1 fails by z_err {}; fridge geoms over the limit {}; S4 items {}".format(
                      json.dumps(s["H1_fail_by_z"]), json.dumps(s["H1_geoms"]), json.dumps(s["S4_items"])),
                  "  reported, never gating: S2 fails among HOUSE passes {}; shelf load median {} kg (max {}) among "
                  "HOUSE passes, HOUSE rates this shelf None; clearance to the shelf above min {} m, median {} m; "
                  "reader identity max {} m/s; unmapped {}; wall median {} s".format(
                      s["S2_fail_of_house_passes"], s["shelf_load_kg_median_of_passes"], s["shelf_load_kg_max"],
                      s["clearance_m_min"], s["clearance_m_median"], s["reader_identity_max_mps"], s["unmapped"],
                      s["wall_s_median"]),
                  "  strictA by offset r: " + json.dumps(s["strictA_by_r"]),
                  "  strictA by friction x grasp-height bias:"] + trial._grid(s["strictA_by_mu_z"]) + \
                 ["  HOUSE by friction x grasp-height bias:"] + trial._grid(s["house_by_mu_z"])
    if mis is not None:
        lines += ["", "mis-set rules (prereg): " + (json.dumps(mis) if mis else "none fired")]
    if scored:
        lines += ["", "predictions (prereg, directions):"] + ["  {} {}: {}".format(i, word(ok), m) for i, ok, m in scored]
    return "\n".join(lines) + "\n"


def headline(rec):
    c = rec["checks"]
    return ("{} {}: HOUSE check {} (failures {}, unmet {}, storage {}), class {}, strictA {} [D1 {} by {}, S3 {}, S4 {} "
            "{}, H1 {} {}], final tilt {} deg, hits {}, placement err {} m, shelf load {} kg, clearance {} m, fastest "
            "free body {} m/s, sim {} s, wall {} s, state {}").format(
        rec["plan"], rec["run"], "PASS" if rec["house_success"] else "FAIL", rec["failures"], rec["unmet"],
        rec["storage"], rec["class"], c["strictA"], c["D1"], c["D1_by_surface_m"], c["S3"], c["S4"], c["S4_items"],
        c["H1"], c["H1_over"], rec["final"]["tilt_deg"], rec["hits"], rec["placement_err_m"],
        rec["reported"]["shelf_load_kg"], rec["reported"]["clearance_m"], rec["v_peak_mps"], rec["sim_s"],
        rec["wall_s"], rec["state_sha256"][:16])


# ----- task B: the close --------------------------------------------------------------------------------------------
B_P = (0.005, 0.01, 0.02, 0.04)
B_NOMINAL = "mu=0.4,r=0.0,z=0.0,rep=0,p=0.02"
B_GASKET_ARM = (20.0, 80.0)


def b_run_ids():
    for p in B_P:
        for mu in trial.GRID["mu"]:
            for z in trial.GRID["z"]:
                yield "mu={},r=0.0,z={},rep=0,p={}".format(mu, z, p)


def run_one_b(b, plan, run_id, gasket_n=None, arm=None, frames=None):
    """One task B episode: HOUSE's verdict, the measured close and D1(jar), S4 (prereg_B_r1/r2.json)."""
    from .door_provider import DoorProvider
    q = dict(kv.split("=") for kv in run_id.split(","))
    mu, z, pp = float(q["mu"]), float(q["z"]), float(q["p"])
    t0 = time.perf_counter()
    env = make_env(b["config"], b["task"], b["seed"])
    bb = b["bindings"]
    prov = DoorProvider(env, bb["culprit"], bb["counter"], bb["fridge"], pp, mu=mu, z_err=z, gasket_n=gasket_n,
                        arm=arm, frames=frames)
    env.outcome_provider = prov
    _, reached, exc = capture_run(env, b["plans"][plan], b["bindings"])
    final = prov.finish(env)
    ev, left = trial.verdict(env, exc)
    closes = [e for e in prov.log if e["verb"] == "close" and e["label"] == PHYSICAL and not e.get("undone")]
    c = closes[-1] if closes else None
    fx = c["facts"] if c else {}
    rec = {"task": "B", "plan": plan, "run": run_id, "mu": mu, "z_err": z, "p": pp, "gasket_n": prov.gasket_n,
           "arm": arm, "house_success": ev["success"], "failures": ev["failures"], "unmet": left,
           "class": "diverged" if any("diverged" in e for e in prov.log) else
           "unmapped" if any("unmapped" in e for e in prov.log) else "closed" if c else "not_simulated",
           "error": None if exc is None or isinstance(exc, bridge.Unmapped) else "{}: {}".format(
               type(exc).__name__, exc)[:300],
           "steps": [{"step": i + 1, "action": h["command"]["action"], "ok": h["ok"], "message": str(h.get("message"))[:80]}
                     for i, h in enumerate(env._history)],
           "events": [{k: e.get(k) for k in ("step", "verb", "label", "target", "outcome", "unmapped", "undone",
                                             "theta0_deg", "jar_moved_by_rule")} for e in prov.log],
           "close": None if c is None else {k: fx.get(k) for k in ("theta_rest_deg", "gap_m", "gasket_engaged",
                                                                     "edge_speed_at_gasket_mps", "jar_peak_contact_n",
                                                                     "jar_xy", "rest_on", "hits")},
           "status": (c.get("outcome") or {}).get("status") if c else None,
           "fridge": {k: env.world.s["entities"][bb["fridge"]].get(k) for k in ("open", "ajar", "sealed")},
           "sim_s": round(float(prov.d.time), 3), "state_sha256": prov.state_sha256(), "reached": reached,
           "v_peak_mps": round(prov.v_peak, 4)}
    if rec["error"]:
        rec["class"] = "provider_error"
    if c and fx.get("gap_m") is not None:
        g, en = fx["gap_m"], fx["gasket_engaged"]
        rec["reclassified"] = {"seal_0.001": bridge.close_status(g, en, 0.001), "seal_0.004": bridge.close_status(g, en, 0.004),
                               "ajar_0.015": bridge.close_status(g, en, 0.002, 0.015),
                               "ajar_0.05": bridge.close_status(g, en, 0.002, 0.05)}
    if prov.teleported and c:
        rec["jar_roll_m"] = round(math.dist(prov.teleported[:2], fx["jar_xy"]), 5)
    qq, rest = prov.round2(), prov.r2.at_rest(prov.d)
    checks = trial.judge3(qq, rest, False, ev["success"], prov.bin, prov.dest_geom, prov.room)
    checks["S4_riders"] = prov.rider_moved()            # r2: the door's riders in the door's frame
    checks["S4"] = bool(checks["S4"]) and not checks["S4_riders"]
    checks["strictB"] = bool(ev["success"]) and checks["D1"] and checks["S4"]
    rec["checks"] = trial._rounded(checks)
    rec["identity_mps"] = qq["identity_mps"]
    rec["wall_s"] = round(time.perf_counter() - t0, 3)
    return rec, prov


def summarize_b(rows):
    out = {}
    for plan in sorted({r["plan"] for r in rows}):
        for pp in sorted({r["p"] for r in rows if r["plan"] == plan}):
            every = [r for r in rows if r["plan"] == plan and r["p"] == pp and "checks" in r]
            rs = [r for r in every if r["class"] != "diverged"]
            passed = [r for r in rs if r["house_success"]]
            out["{} | p={}".format(plan, pp)] = {
                "runs": len(rs), "diverged": len(every) - len(rs), "house_pass": len(passed),
                "unmapped": sum(r["class"] == "unmapped" for r in rs), "strictB_pass": sum(r["checks"]["strictB"] for r in rs),
                "status": trial._tally(str(r["status"]) for r in rs), "classes": trial._tally(r["class"] for r in rs),
                "fail": {k: sum(r["checks"][k] is False for r in rs) for k in ("D1", "S4")},
                "fail_of_house_passes": {k: sum(r["checks"][k] is False for r in passed) for k in ("D1", "S4")},
                "D1_by_surface_fails": trial._tally(x for r in rs for x in r["checks"]["D1_fails_on"]),
                "S4_items": trial._tally(n for r in rs for n in r["checks"]["S4_items"]),
                "S4_riders": trial._tally(n for r in rs for n in r["checks"]["S4_riders"]),
                "theta_rest_deg_median": trial._median([r["close"]["theta_rest_deg"] for r in rs if r["close"]]),
                "gap_m_max": max([r["close"]["gap_m"] for r in rs if r["close"]] or [None], key=lambda v: -1 if v is None else v),
                "edge_speed_median": trial._median([r["close"]["edge_speed_at_gasket_mps"] for r in rs if r["close"] and
                                                    r["close"]["edge_speed_at_gasket_mps"] is not None]),
                "jar_peak_contact_n_max": max([r["close"]["jar_peak_contact_n"] for r in rs if r["close"]] or [0.0]),
                "jar_roll_m_max": max([r.get("jar_roll_m", 0.0) for r in rs] or [0.0]),
                "reclassified": {k: trial._tally(r["reclassified"][k] for r in rs if "reclassified" in r)
                                 for k in ("seal_0.001", "seal_0.004", "ajar_0.015", "ajar_0.05")},
                "strictB_by_mu_z": {"mu={} z={}".format(mu, z): "{}/{}".format(
                    sum(r["checks"]["strictB"] for r in rs if r["mu"] == mu and r["z_err"] == z),
                    sum(1 for r in rs if r["mu"] == mu and r["z_err"] == z)) for mu in trial.GRID["mu"] for z in trial.GRID["z"]},
                "identity_max_mps": max([r["identity_mps"] for r in rs] or [0.0]),
                "wall_s_median": trial._median([r["wall_s"] for r in rs]),
            }
    return out


def score_b(rows, nominal, wrong1):
    w2 = tasks.B_WRONG[1]
    by = {pp: [r for r in rows if r["plan"] == w2 and r["p"] == pp and "checks" in r] for pp in B_P}
    ref = {pp: [r for r in rows if r["plan"] == "reference" and r["p"] == pp and "checks" in r] for pp in B_P}
    unshut = {pp: [r["status"] in ("ajar", "open") for r in by[pp]] for pp in B_P}
    shut = {pp: [r["status"] == "success" for r in by[pp]] for pp in B_P}
    control = {pp: [r["status"] == "success" for r in ref[pp]] for pp in B_P}
    out = [("P1", nominal_claim(nominal, "strictB"),
            "nominal: HOUSE {}, strictB {}, status {}".format(nominal["house_success"], nominal["checks"]["strictB"],
                                                             nominal["status"]))]
    out.append(("P2", claim(*(unshut[pp] for pp in (0.01, 0.02, 0.04))), "ajar or open: " + ", ".join(
        "p {} {}/{}".format(pp, sum(unshut[pp]), len(by[pp])) for pp in (0.01, 0.02, 0.04))))
    opened = {pp: sum(r["status"] == "open" for r in by[pp]) for pp in B_P}
    out.append(("P3", claim(shut[0.005], shut[0.01], unshut[0.02], unshut[0.04]) and opened[0.04] > opened[0.02],
                "sealed {}; ajar or open {}; open {}".format(
                    {pp: "{}/{}".format(sum(shut[pp]), len(by[pp])) for pp in B_P},
                    {pp: "{}/{}".format(sum(unshut[pp]), len(by[pp])) for pp in B_P}, opened)))
    out.append(("P4", wrong1["class"] == "not_simulated" and not wrong1["house_success"],
                "class {}, HOUSE {}".format(wrong1["class"], wrong1["house_success"])))
    out.append(("P5", claim(*control.values()), "reference success " + ", ".join(
        "p {} {}/{}".format(pp, sum(control[pp]), len(control[pp])) for pp in B_P)))
    if any(control.values()) and not any(map(any, control.values())):       # the reference ran and never sealed
        note = " (not informative: the door does not seal without the jar either; the reference sealed in 0 of {} runs)"
        out = [(i, ok, m + note.format(sum(map(len, control.values()))) if i in ("P2", "P3") else m)
               for i, ok, m in out]
    return out


def headline_b(r):
    c = r["checks"]
    return ("{} {}: HOUSE check {} (failures {}, unmet {}), class {}, measured close {} {}, fridge {}, strictB {} "
            "[D1 {} by {}, S4 {} {}, door-bin riders past S4 in the door's frame {}], jar roll {} m, fastest free body "
            "{} m/s, sim {} s, wall {} s, state {}").format(
        r["plan"], r["run"], "PASS" if r["house_success"] else "FAIL", r["failures"], r["unmet"], r["class"],
        r["status"], r["close"], r["fridge"], c["strictB"], c["D1"], c["D1_by_surface_m"], c["S4"], c["S4_items"],
        c["S4_riders"], r.get("jar_roll_m"), r["v_peak_mps"], r["sim_s"], r["wall_s"], r["state_sha256"][:16])


def _job_b(args):
    plan, run_id, opts = args
    try:
        return run_one_b(_B, plan, run_id, **opts)[0]
    except Exception as exc:  # noqa: BLE001  (a crash is a result, never a silent success)
        return {"task": "B", "plan": plan, "run": run_id, "class": "provider_error",
                "error": "{}: {}".format(type(exc).__name__, exc)[:300], **opts}


def official_b(out_dir, procs):
    import multiprocessing
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    b = tasks.built("B")
    t = time.perf_counter()
    first, _ = run_one_b(b, "reference", B_NOMINAL)
    again, _ = run_one_b(b, "reference", B_NOMINAL)
    assert first["state_sha256"] == again["state_sha256"], "the nominal run is not deterministic"
    wrong1, _ = run_one_b(b, tasks.B_WRONG[0], B_NOMINAL)
    jobs = [(plan, rid, {}) for plan in ("reference", tasks.B_WRONG[1]) for rid in b_run_ids()]
    jobs += [(plan, "mu=0.4,r=0.0,z=0.0,rep=0,p={}".format(pp), {"gasket_n": g}) for g in B_GASKET_ARM
             for plan in ("reference", tasks.B_WRONG[1]) for pp in B_P]
    with multiprocessing.Pool(procs, initializer=_init, initargs=(b,), maxtasksperchild=1) as pool:
        rows = pool.map(_job_b, jobs, chunksize=1)
    wall = time.perf_counter() - t
    _write(out / "runs.jsonl", [first, again, wrong1] + rows)
    grid = [r for r in rows if not r.get("gasket_n") or r.get("gasket_n") == fridge.value("gasket_n")]
    grid = [r for r in grid if "checks" in r and r["run"] in set(b_run_ids())]
    arm = [r for r in rows if r.get("gasket_n") in B_GASKET_ARM]
    summary = summarize_b(grid)
    scored = score_b([r for r in grid if r["class"] != "diverged"], first, wrong1)
    mis = []
    if first["house_success"] and not (first["checks"]["D1"] and first["checks"]["S4"]):
        mis.append("the nominal reference fails D1(jar) or S4 while HOUSE passes")
    ref_pass = [r for r in grid if r["plan"] == "reference" and r["house_success"]]
    if ref_pass and 100.0 * sum(r["checks"]["D1"] is False for r in ref_pass) / len(ref_pass) > 2.0:
        mis.append("more than 2 % of the reference's HOUSE passes fail D1(jar)")
    p = dict(pins("B", b), wall_s=round(wall, 1), procs=procs, nominal_state_sha256=first["state_sha256"],
             runs=len(rows) + 3, crashed=sum("checks" not in r for r in rows))
    lines = ["Task B round {} ({} sha256 {}): HOUSE's check of {} (variant 0) unchanged, printed "
             "first; the measured close decides open, ajar and sealed through HOUSE's code; D1(jar) and S4 beside it".format(
                 ROUND, tasks.TASKS["B"]["prereg"], p["prereg_sha256"], tasks.B_SPEC), "pins " + json.dumps(p, sort_keys=True),
             changes_after_freeze("B")] + ([
                 "disclosed: round 2 stopped passing the door-bin riders to HOUSE as robot collisions (prereg "
                 "round2_changes.S4), which removed a HOUSE failure cause after round 1's data had been seen; their "
                 "motion in the door's frame is S4's riders below"] if tasks.prereg("B").get("round2_changes") else []) + ["",
             "nominal: " + headline_b(first), "wrong plan 1 at the nominal: " + headline_b(wrong1), ""]
    for key, s in summary.items():
        lines += ["{}: HOUSE {}/{} (no verdict, unmapped: {}; diverged {}, kept out), strictB {}/{}, measured close {}, "
                  "classes {}".format(key, s["house_pass"], s["runs"], s["unmapped"], s["diverged"], s["strictB_pass"],
                                      s["runs"], json.dumps(s["status"]), json.dumps(s["classes"])),
            "  fails {} (among HOUSE passes {}); D1 fails by surface {}; S4 items {}; S4 door-bin riders {}".format(
                json.dumps(s["fail"]), json.dumps(s["fail_of_house_passes"]), json.dumps(s["D1_by_surface_fails"]),
                json.dumps(s["S4_items"]), json.dumps(s["S4_riders"])),
            "  reported: theta_rest median {} deg, largest gap {} m, edge speed at the gasket median {} m/s, jar peak "
            "contact {} N (HOUSE crush force 40 N), jar roll max {} m, reclassified {}, identity max {} m/s, wall median "
            "{} s".format(s["theta_rest_deg_median"], s["gap_m_max"], s["edge_speed_median"], s["jar_peak_contact_n_max"],
                          s["jar_roll_m_max"], json.dumps(s["reclassified"]), s["identity_max_mps"], s["wall_s_median"])]
    lines += ["", "gasket arm (mu 0.4, z 0):"] + ["  gasket {} N: {}".format(r.get("gasket_n"), headline_b(r) if "checks" in r
                                                                         else r) for r in arm]
    lines += ["", "mis-set rules (prereg): " + (json.dumps(mis) if mis else "none fired"), "",
              "predictions (prereg, directions):"] + ["  {} {}: {}".format(i, word(ok), m) for i, ok, m in scored]
    lines += ["", "crashed runs: {}; {} runs in {:.1f} s wall on {} processes".format(p["crashed"], p["runs"], wall, procs),
              diverged_note(sum(s["diverged"] for s in summary.values()))]
    text = "\n".join(lines) + "\n"
    with open(out / "summary.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump({"pins": p, "summary": summary, "predictions": scored, "mis_set": mis, "nominal": first,
                   "wrong1": wrong1, "gasket_arm": arm}, handle, indent=1, sort_keys=True)
    (out / "summary.txt").write_text(text, encoding="utf-8", newline="\n")
    print(text)


# ----- task C: the pour ---------------------------------------------------------------------------------------------
C_NOMINAL = "mu=0.45,r=0.0,z=0.0,rep=0"
C_REPS = 3


def c_run_ids():
    for mu in trial.GRID["mu"]:
        for r in trial.GRID["r"]:
            for z in trial.GRID["z"]:
                for rep in range(C_REPS if r else 1):
                    yield "mu={},r={},z={},rep={}".format(mu, r, z, rep)


def run_one_c(b, plan, run_id, arm=None, frames=None):
    """One task C episode: HOUSE's verdict, the rule's liquid over measured poses, D1(carton) and S4."""
    from .carton_provider import CartonProvider
    p = trial.perturbation(run_id, SALT["C"])
    t0 = time.perf_counter()
    env = make_env(b["config"], b["task"], b["seed"])
    bb = b["bindings"]
    prov = CartonProvider(env, bb["carton"], bb["cup"], bb["counter"], mu=p["mu"], offset=p["offset"], z_err=p["z_err"],
                          arm=arm, frames=frames)
    env.outcome_provider = prov
    _, reached, exc = capture_run(env, b["plans"][plan], b["bindings"])
    final = prov.finish(env)
    ev, left = trial.verdict(env, exc)
    pours = [e for e in prov.log if e["verb"] == "pour" and not e.get("undone")]
    liquid = pours[-1]["liquid"] if pours else None
    w = env.world
    cup = w.s["entities"][bb["cup"]]
    spills = sorted(e for e, r in w.s["entities"].items() if r.get("category") == "spill")
    rec = {"task": "C", "plan": plan, "run": run_id, "mu": p["mu"], "r": float(run_id.split(",")[1][2:]),
           "z_err": p["z_err"], "theta_deg": p["theta_deg"], "house_success": ev["success"], "failures": ev["failures"],
           "unmet": left, "class": "diverged" if any("diverged" in e for e in prov.log) else
           trial.classify([e for e in prov.log if e["verb"] != "pour"], final, None),
           "error": None if exc is None or isinstance(exc, bridge.Unmapped) else "{}: {}".format(
               type(exc).__name__, exc)[:300],
           "events": [{k: e.get(k) for k in ("step", "verb", "label", "outcome", "unmapped", "undone")} for e in prov.log],
           "liquid": liquid, "jug_l": cup.get("liquid_l"), "amount_l": bb["amount_l"],
           "overshoot_ml": None if cup.get("liquid_l") is None else round(1000.0 * (cup["liquid_l"] - bb["amount_l"]), 2),
           "house_spills": len(spills), "spill_l": round(sum(float(w.s["entities"][e].get("liquid_l") or 0.0) for e in spills), 5),
           "final": final, "sim_s": round(float(prov.d.time), 3), "state_sha256": prov.state_sha256(), "reached": reached,
           "v_peak_mps": round(prov.v_peak, 4)}
    if rec["error"]:
        rec["class"] = "provider_error"
    q, rest = prov.round2(), prov.r2.at_rest(prov.d)
    src = bb["counter"]
    checks = trial.judge3(q, rest, src in final["rest_on"], ev["success"], src, src, prov.room)
    checks["strictC"] = bool(ev["success"]) and checks["D1"] and checks["S4"]
    rec["checks"] = trial._rounded(checks)
    rec["identity_mps"] = q["identity_mps"]
    rec["wall_s"] = round(time.perf_counter() - t0, 3)
    return rec, prov


def headline_c(r):
    c, lq = r["checks"], r["liquid"] or {}
    return ("{} {}: HOUSE check {} (failures {}, unmet {}), class {}, jug {} L for {} L (overshoot {} ml), rule: "
            "delivered {} L, spilled {} L, landing max {} m, tilt max {} deg; HOUSE spills {}; strictC {} [D1 {} by {}, "
            "S4 {} {}], fastest free body {} m/s, sim {} s, wall {} s, state {}").format(
        r["plan"], r["run"], "PASS" if r["house_success"] else "FAIL", r["failures"], r["unmet"], r["class"], r["jug_l"],
        r["amount_l"], r["overshoot_ml"], round(lq.get("delivered_l", 0.0), 5), round(lq.get("spilled_l", 0.0), 5),
        round(lq.get("landing_max_m", 0.0), 4), round(lq.get("tilt_max_deg", 0.0), 2), r["house_spills"], c["strictC"],
        c["D1"], c["D1_by_surface_m"], c["S4"], c["S4_items"], r["v_peak_mps"], r["sim_s"], r["wall_s"],
        r["state_sha256"][:16])


def _job_c(args):
    plan, run_id = args
    try:
        return run_one_c(_B, plan, run_id)[0]
    except Exception as exc:  # noqa: BLE001  (a crash is a result, never a silent success)
        return {"task": "C", "plan": plan, "run": run_id, "class": "provider_error",
                "error": "{}: {}".format(type(exc).__name__, exc)[:300]}


def _mean_ml(litres):
    return round(1000.0 * sum(litres) / len(litres), 3) if litres else None


def summarize_c(rows):
    out = {}
    for plan in sorted({r["plan"] for r in rows}):
        every = [r for r in rows if r["plan"] == plan and "checks" in r]
        rs = [r for r in every if r["class"] != "diverged"]
        passed = [r for r in rs if r["house_success"]]
        over = [abs(r["overshoot_ml"]) for r in rs if r["overshoot_ml"] is not None]
        out[plan] = {
            "runs": len(rs), "diverged": len(every) - len(rs), "house_pass": len(passed),
            "no_verdict": sum(any(f.startswith("no_verdict") for f in r["failures"]) for r in rs),
            "strictC_pass": sum(r["checks"]["strictC"] for r in rs),
            "v_peak_mps_max": max([r["v_peak_mps"] for r in rs] or [0.0]),
            "classes": trial._tally(r["class"] for r in rs), "house_failures": trial._tally(f for r in rs for f in r["failures"]),
            "unmet": trial._tally(str(u) for r in rs for u in r["unmet"]),
            "fail": {k: sum(r["checks"][k] is False for r in rs) for k in ("D1", "S4")},
            "fail_of_house_passes": {k: sum(r["checks"][k] is False for r in passed) for k in ("D1", "S4")},
            "S4_items": trial._tally(n for r in rs for n in r["checks"]["S4_items"]),
            "abs_overshoot_ml_median": trial._median(over), "overshoot_ml_signed_median": trial._median(
                [r["overshoot_ml"] for r in rs if r["overshoot_ml"] is not None]),
            "rule_spilled_ml_mean_by_r": {"r={}".format(rr): _mean_ml([
                (r["liquid"] or {}).get("spilled_l", 0.0) for r in rs if r["r"] == rr]) for rr in trial.GRID["r"]},
            "runs_with_house_spill": sum(r["house_spills"] > 0 for r in rs),
            "runs_with_rule_jet_spill": sum(((r["liquid"] or {}).get("spilled_l") or 0.0) > 0 for r in rs),
            "landing_max_m": max([(r["liquid"] or {}).get("landing_max_m", 0.0) for r in rs] or [0.0]),
            "strictC_by_r": {"r={}".format(rr): "{}/{}".format(sum(r["checks"]["strictC"] for r in rs if r["r"] == rr),
                                                               sum(1 for r in rs if r["r"] == rr)) for rr in trial.GRID["r"]},
            "house_by_mu_z": {"mu={} z={}".format(mu, z): trial._rate([r for r in rs if r["mu"] == mu and r["z_err"] == z])
                              for mu in trial.GRID["mu"] for z in trial.GRID["z"]},
            "identity_max_mps": max([r["identity_mps"] for r in rs] or [0.0]),
            "wall_s_median": trial._median([r["wall_s"] for r in rs]),
        }
    return out


def score_c(summary, first):
    """prereg_C_r1/r2.json predictions P1-P3: (id, held, measured)."""
    ref, fast = summary.get("reference", {}), summary.get(tasks.C_WRONG[0], {})
    over = [s.get("abs_overshoot_ml_median") for s in (fast, ref)]
    by_r = ref.get("rule_spilled_ml_mean_by_r", {})
    spill = [by_r.get(r) for r in ("r=0.03", "r=0.0")]
    return [("P1", nominal_claim(first, "strictC"), headline_c(first)),
            ("P2", None if None in over else over[0] > over[1],
             "median |overshoot| fast {} ml vs reference {} ml (runs that did not diverge: {} and {})".format(
                 over[0], over[1], fast.get("runs"), ref.get("runs"))),
            ("P3", None if None in spill else spill[0] >= spill[1],
             "reference rule spill mean by r {}".format(json.dumps(by_r)))]


def official_c(out_dir, procs):
    import multiprocessing
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    b = tasks.built("C")
    t = time.perf_counter()
    first, _ = run_one_c(b, "reference", C_NOMINAL)
    again, _ = run_one_c(b, "reference", C_NOMINAL)
    assert first["state_sha256"] == again["state_sha256"], "the nominal run is not deterministic"
    once = [run_one_c(b, plan, C_NOMINAL)[0] for plan in tasks.C_WRONG[1:]]
    jobs = [(plan, rid) for plan in ("reference", tasks.C_WRONG[0]) for rid in c_run_ids()]
    with multiprocessing.Pool(procs, initializer=_init, initargs=(b,), maxtasksperchild=1) as pool:
        rows = pool.map(_job_c, jobs, chunksize=1)
    wall = time.perf_counter() - t
    _write(out / "runs.jsonl", [first, again] + once + rows)
    summary = summarize_c([r for r in rows if "checks" in r])
    scored = score_c(summary, first)
    mis = ["the nominal reference fails D1(carton) or S4 while HOUSE passes"] if first["house_success"] and not (
        first["checks"]["D1"] and first["checks"]["S4"]) else []
    p = dict(pins("C", b), wall_s=round(wall, 1), procs=procs, nominal_state_sha256=first["state_sha256"],
             runs=len(rows) + 4, crashed=sum("checks" not in r for r in rows))
    lines = ["Task C round {} ({} sha256 {}): HOUSE's check of {} unchanged, printed first; the "
             "poses are physics-judged, the liquid is a rule; D1(carton) and S4 beside it".format(
                 ROUND, tasks.TASKS["C"]["prereg"], p["prereg_sha256"], tasks.C_SPEC),
             "pins " + json.dumps(p, sort_keys=True), changes_after_freeze("C"), "", "nominal: " + headline_c(first)] + [
        "once at the nominal: " + headline_c(r) for r in once]
    for plan, s in summary.items():
        lines += ["", "plan: {}".format(plan), "  HOUSE check passed {}/{} (no verdict: {} of the {}; diverged {}, kept "
                                               "out); strictC {}/{}".format(s["house_pass"], s["runs"], s["no_verdict"],
                                                                            s["runs"], s["diverged"], s["strictC_pass"],
                                                                            s["runs"]),
            "  classes {}; HOUSE failures {}; unmet {}".format(json.dumps(s["classes"]), json.dumps(s["house_failures"]),
                                                               json.dumps(s["unmet"])),
            "  fails {} (among HOUSE passes {}); S4 items {}".format(json.dumps(s["fail"]), json.dumps(s["fail_of_house_passes"]),
                                                                     json.dumps(s["S4_items"])),
            "  reported: |overshoot| median {} ml, signed median {} ml; rule jet spill mean ml by r {}; runs with a jet "
            "spill {}, with a HOUSE spill entity {}; landing max {} m; identity max {} m/s; fastest free body max {} "
            "m/s; wall median {} s".format(
                s["abs_overshoot_ml_median"], s["overshoot_ml_signed_median"], json.dumps(s["rule_spilled_ml_mean_by_r"]),
                s["runs_with_rule_jet_spill"], s["runs_with_house_spill"], s["landing_max_m"], s["identity_max_mps"],
                s["v_peak_mps_max"], s["wall_s_median"]),
            "  strictC by r {}".format(json.dumps(s["strictC_by_r"])), "  HOUSE by friction x height bias:"] + \
            trial._grid(s["house_by_mu_z"])
    lines += ["", "mis-set rules (prereg): " + (json.dumps(mis) if mis else "none fired"), "",
              "predictions (prereg, directions):"] + ["  {} {}: {}".format(i, word(ok), m) for i, ok, m in scored]
    lines += ["", "crashed runs: {}; {} runs in {:.1f} s wall on {} processes".format(p["crashed"], p["runs"], wall, procs),
              diverged_note(sum(s["diverged"] for s in summary.values()))]
    text = "\n".join(lines) + "\n"
    with open(out / "summary.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump({"pins": p, "summary": summary, "predictions": scored, "mis_set": mis, "nominal": first, "once": once},
                  handle, indent=1, sort_keys=True)
    (out / "summary.txt").write_text(text, encoding="utf-8", newline="\n")
    print(text)


# ----- commands -------------------------------------------------------------------------------------------------------
def pins(task, b):
    import mujoco
    import numpy
    from house_sim import audit
    return {"engine": "mujoco " + mujoco.__version__, "numpy": numpy.__version__, "python": sys.version.split()[0],
            "spec": tasks.TASKS[task]["spec"], "house_seed": b["seed"], "salt": SALT[task],
            "prereg_sha256": prereg_sha256(task), "addon_sha256": addon_sha256(),
            "house_fingerprint": audit.fingerprint(), "grid": trial.GRID, "reps": trial.REPS,
            "determinism": "bitwise on this machine and build only (MuJoCo does not promise it across them)"}


def nominal(task):
    b = tasks.built(task)
    if task == "C":
        first, _ = run_one_c(b, "reference", C_NOMINAL)
        again, _ = run_one_c(b, "reference", C_NOMINAL)
        print("prereg {} sha256 {}; add-on {}".format(tasks.TASKS["C"]["prereg"], prereg_sha256("C"), addon_sha256()))
        print(changes_after_freeze("C"))
        print(headline_c(first))
        print("determinism: second run state {} ({})".format(again["state_sha256"][:16], "same" if again[
            "state_sha256"] == first["state_sha256"] else "DIFFERENT"))
        for plan in tasks.C_WRONG:
            print(headline_c(run_one_c(b, plan, C_NOMINAL)[0]))
        return None
    if task == "B":
        first, _ = run_one_b(b, "reference", B_NOMINAL)
        again, _ = run_one_b(b, "reference", B_NOMINAL)
        print("prereg {} sha256 {}; add-on {}".format(tasks.TASKS["B"]["prereg"], prereg_sha256("B"), addon_sha256()))
        print(changes_after_freeze("B"))
        print(headline_b(first))
        print("determinism: second run state {} ({})".format(again["state_sha256"][:16], "same" if again[
            "state_sha256"] == first["state_sha256"] else "DIFFERENT"))
        for plan in tasks.B_WRONG:
            print(headline_b(run_one_b(b, plan, B_NOMINAL)[0]))
        return None
    first, _ = run_one(task, b, "reference", trial.NOMINAL)
    again, _ = run_one(task, b, "reference", trial.NOMINAL)
    print("prereg {} sha256 {}; add-on {}".format(tasks.TASKS[task]["prereg"], prereg_sha256(task), addon_sha256()))
    print(changes_after_freeze(task))
    print(A_SCOPE)
    print(headline(first))
    print("determinism: second run state {} ({})".format(again["state_sha256"][:16],
                                                         "same" if again["state_sha256"] == first["state_sha256"] else
                                                         "DIFFERENT"))
    others = [run_one(task, b, plan, trial.NOMINAL)[0] for plan in b["plans"] if plan != "reference"]
    for rec in others:
        print(headline(rec))
    return [first, again] + others


_B = None


def _init(b):
    global _B
    _B = b


def _job(args):
    task, plan, run_id, opts = args
    try:
        return run_one(task, _B, plan, run_id, **opts)[0]
    except Exception as exc:  # noqa: BLE001  (a crash is a result, never a silent success)
        return {"task": task, "plan": plan, "run": run_id, "class": "provider_error",
                "error": "{}: {}".format(type(exc).__name__, exc)[:300], **opts}


def _pool(b, jobs, procs):
    import multiprocessing
    with multiprocessing.Pool(procs, initializer=_init, initargs=(b,), maxtasksperchild=1) as pool:
        return pool.map(_job, jobs, chunksize=1)


def _write(path, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for r in rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")


def official(task, out_dir, procs):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    b = tasks.built(task)
    t = time.perf_counter()
    first, _ = run_one(task, b, "reference", trial.NOMINAL)
    again, _ = run_one(task, b, "reference", trial.NOMINAL)
    assert first["state_sha256"] == again["state_sha256"], "the nominal run is not deterministic"
    jobs = [(task, plan, rid, {}) for plan in b["plans"] for rid in trial.run_ids()]
    jobs += [(task, "reference", "mu={},r=0.0,z=0.0,rep=0".format(mu), {"h_open": h}) for h in C1_H_OPEN
             for mu in trial.GRID["mu"]]
    rows = _pool(b, jobs, procs)
    wall = time.perf_counter() - t
    sweep = [r for r in rows if not r.get("h_open")]
    controls = [r for r in rows if r.get("h_open")]
    _write(out / "runs.jsonl", rows)
    good = [r for r in sweep if "checks" in r]
    summary = summarize(good)
    mis = mis_set(summary["reference"], first) if "reference" in summary else {}
    scored = score(summary, first, [c for c in controls if "checks" in c])
    p = dict(pins(task, b), wall_s=round(wall, 1), procs=procs, nominal_state_sha256=first["state_sha256"],
             runs=len(rows), crashed=len(rows) - len([r for r in rows if "checks" in r]))
    head = ["Task {} round {} (prereg {} sha256 {}): HOUSE's check of {} unchanged, printed first; D1, S3, S4 and H1 "
            "beside it, never changing it".format(task, ROUND, tasks.TASKS[task]["prereg"], p["prereg_sha256"],
                                                 tasks.TASKS[task]["spec"]),
            "pins " + json.dumps(p, sort_keys=True), changes_after_freeze(task), "", "nominal: " + headline(first),
            "check scope: with one item 'forall g_frozen' is vacuous and 'forall g_all_groceries' covers the carton alone",
            A_SCOPE,
            "", "control C1 (reference, r 0, z 0):"] + ["  h_open {} {}".format(c.get("h_open"), headline(c) if "checks"
                                                                                in c else c) for c in controls]
    text = render(summary, head, mis, scored, tasks.TASKS[task]["notes"]) + "\ncrashed runs: {}\n{}\n{} runs in {:.1f} s " \
        "wall on {} processes\n".format(p["crashed"], diverged_note(sum(r["class"] == "diverged" for r in rows)),
                                         len(rows), wall, procs)
    with open(out / "summary.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump({"pins": p, "summary": summary, "mis_set": mis, "predictions": scored, "nominal": first,
                   "controls": controls}, handle, indent=1, sort_keys=True)
    (out / "summary.txt").write_text(text, encoding="utf-8", newline="\n")
    print(text)


def sensitivity_sample(plan):
    """The run ids of task A's sensitivity arm, by the seed text its prereg froze ("A-r1-..." in round 2 as well: the
    arm is unchanged)."""
    return random.Random("A-r1-sensitivity:" + plan).sample(sorted(trial.run_ids()), 100)


def sensitivity(task, out_dir, procs):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    b = tasks.built(task)
    arms = tuple(tasks.prereg(task)["sensitivity_arm"]["arms"])
    sample = {plan: sensitivity_sample(plan) for plan in b["plans"]}
    jobs = [(task, plan, rid, {"arm": arm}) for arm in (None,) + arms for plan in b["plans"] for rid in sample[plan]]
    rows = _pool(b, jobs, procs)
    _write(out / "runs.jsonl", rows)
    lines = ["Task {} round {} sensitivity arm (prereg sha256 {}): strictA on each plan's 100-run sample".format(
        task, ROUND, prereg_sha256(task))]
    for plan in b["plans"]:
        base = {r["run"]: r for r in rows if r["plan"] == plan and r.get("arm") is None and "checks" in r}
        n0 = sum(r["checks"]["strictA"] for r in base.values())
        lines.append("plan {}: as built HOUSE {}/{} strictA {}/{}".format(
            plan, sum(r["house_success"] for r in base.values()), len(base), n0, len(base)))
        for arm in arms:
            rs = [r for r in rows if r["plan"] == plan and r.get("arm") == arm and "checks" in r]
            n = sum(r["checks"]["strictA"] for r in rs)
            shift = 100.0 * (n / max(1, len(rs)) - n0 / max(1, len(base)))
            agree = sum(r["checks"]["strictA"] == base[r["run"]]["checks"]["strictA"] for r in rs if r["run"] in base)
            lines.append("  arm {}: HOUSE {}/{} strictA {}/{} (shift {:+.1f} points{}); per-run agreement {}/{}".format(
                arm, sum(r["house_success"] for r in rs), len(rs), n, len(rs), shift,
                ", SOLVER-DEPENDENT IN THIS MODEL" if abs(shift) > 5.0 else "", agree, len(rs)))
    text = "\n".join(lines) + "\n"
    (out / "sensitivity.txt").write_text(text, encoding="utf-8", newline="\n")
    print(text)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m house_physics.run4", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    no = sub.add_parser("nominal")
    no.add_argument("task", choices=sorted(SALT))
    for name in ("official", "sensitivity"):
        sp = sub.add_parser(name)
        sp.add_argument("task", choices=["A"] if name == "sensitivity" else sorted(SALT))   # only A registered that arm
        sp.add_argument("--out", required=True)
        sp.add_argument("--procs", type=int, default=3)
    a = ap.parse_args(argv)
    if a.cmd == "nominal":
        nominal(a.task)
    elif a.cmd == "official":
        {"B": official_b, "C": official_c}.get(a.task, lambda o, n: official(a.task, o, n))(a.out, a.procs)
    else:
        sensitivity(a.task, a.out, a.procs)


if __name__ == "__main__":
    main()
