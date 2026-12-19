"""Physics round 4's driver: runs a task's HOUSE plans with the MuJoCo provider, prints HOUSE's unchanged verdict first
and the task's pre-registered physical checks beside it (house_physics/prereg_<task>_r1.json, read, never restated).

usage (from the project root, with mujoco on Python >= 3.10):
  python -m house_physics.run4 nominal A                        the nominal reference, twice (determinism), and
                                                                every other plan once at the nominal
  python -m house_physics.run4 official A --out DIR [--procs 3]  the official sweep, control C1 and the scoring
  python -m house_physics.run4 sensitivity A --out DIR [--procs 3]   the sensitivity arm (after official)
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
SALT = {"A": "house_physics:A:r1:"}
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


def h1_limit(task):
    return next(c for c in tasks.prereg(task)["checks"] if c["id"] == "H1")["threshold"]["v_max_mps"]


def plan_options(w, b, plan):
    """Task A's controller settings per plan (prereg_A_r1.json scene.hand): the reference turns the wrist to the
    fridge's outward normal at grasp_frac 0.4; the door-bin plan away from the door at 0.6."""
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
        def _measure(self, acc):
            super()._measure(acc)
            self.clearance = getattr(self, "clearance", None)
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
           "reached": reached, "dest_geom": prov.dest_geom, "h1_mps": speeds}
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
    rec["reported"] = trial._rounded({"shelf_load_kg": shelf_load_kg(prov), "clearance_m": getattr(prov, "clearance", None),
                                      "S2": checks["S2"], "theta_carry_deg": q["theta_carry_deg"],
                                      "identity_mps": q["identity_mps"]})
    rec["wall_s"] = round(time.perf_counter() - t0, 3)
    return rec, prov


# ----- summaries ------------------------------------------------------------------------------------------------------
GATE = ("D1", "S3", "S4", "H1")


def summarize(rows):
    out = {}
    for plan in sorted({r["plan"] for r in rows}):
        rs = [r for r in rows if r["plan"] == plan and "checks" in r]
        passed = [r for r in rs if r["house_success"]]

        def bad(r):
            return tuple(c for c in GATE if r["checks"][c] is not True)
        removed = [r for r in passed if bad(r)]
        loads = sorted(r["reported"]["shelf_load_kg"] for r in passed if r["reported"]["shelf_load_kg"] is not None)
        gaps = sorted(r["reported"]["clearance_m"] for r in rs if r["reported"]["clearance_m"] is not None)
        out[plan] = {
            "runs": len(rs), "house_pass": len(passed), "strictA_pass": sum(r["checks"]["strictA"] for r in rs),
            "fail": {c: sum(r["checks"][c] is False for r in rs) for c in GATE},
            "not_applicable": {c: sum(r["checks"][c] is None for r in rs) for c in GATE},
            "fail_of_house_passes": {c: sum(r["checks"][c] is not True for r in passed) for c in GATE},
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
    """prereg_A_r1.json mis_set_rules on the reference's summary: {check: [rules that fired]}."""
    fired = {c: [] for c in GATE}
    for c in GATE:
        if nominal["house_success"] and nominal["checks"][c] is not True:
            fired[c].append("the nominal reference fails it while HOUSE passes")
    k = max(1, s_ref["house_pass"])
    for c, lim in (("D1", 2.0), ("S3", 2.0), ("S4", 1.0), ("H1", 2.0)):
        if 100.0 * s_ref["fail_of_house_passes"][c] / k > lim:
            fired[c].append("{} of {} reference HOUSE passes fail it (limit {} %)".format(
                s_ref["fail_of_house_passes"][c], s_ref["house_pass"], lim))
    if s_ref["reader_identity_max_mps"] > 0.001:
        fired["D1"].append("reader identity {} m/s".format(s_ref["reader_identity_max_mps"]))
    return {c: v for c, v in fired.items() if v}


def score(summary, nominal, controls):
    """prereg_A_r1.json predictions P1-P4: (id, held, measured)."""
    ref, door = summary.get("reference"), summary.get(tasks.A_DOOR_PLAN)
    rows = [("P1", bool(nominal["house_success"] and nominal["checks"]["strictA"]),
             "nominal: HOUSE {}, strictA {}".format(nominal["house_success"], nominal["checks"]["strictA"]))]
    by = {h: [c for c in controls if c["h_open"] == h] for h in C1_H_OPEN}
    p2 = all(c["checks"]["D1"] for c in by[0.01]) and not any(c["checks"]["D1"] for c in by[0.03]) and \
        not any(c["checks"]["strictA"] for c in by[0.05])
    rows.append(("P2", p2, "D1 pass at 0.01: {}/{}; D1 pass at 0.03: {}/{}; strictA pass at 0.05: {}/{}".format(
        sum(c["checks"]["D1"] is True for c in by[0.01]), len(by[0.01]), sum(c["checks"]["D1"] is True for c in by[0.03]),
        len(by[0.03]), sum(bool(c["checks"]["strictA"]) for c in by[0.05]), len(by[0.05]))))
    if door:
        mapped = door["runs"] - door["unmapped"]
        rows.append(("P3", door["house_pass"] == 0, "{} HOUSE passes among {} runs ({} mapped)".format(
            door["house_pass"], door["runs"], mapped)))
    if ref:
        hi, lo = ref["H1_fail_by_z"]["z=0.02"], ref["H1_fail_by_z"]["z=0.0"]
        rows.append(("P4", hi >= lo, "H1 fails at z +20 mm {} vs at 0 {}{}".format(
            hi, lo, " (held, trivially)" if hi == lo == 0 else "")))
    return rows


def render(summary, head=(), mis=None, scored=(), notes=None):
    lines = list(head)
    for plan, s in summary.items():
        n, k = s["runs"], s["house_pass"]
        lines += ["", "plan: {}".format(plan), "  HOUSE check passed {}/{}".format(k, n),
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
        lines += ["", "predictions (prereg, directions):"] + ["  {} {}: {}".format(i, "held" if ok else "MISSED", m)
                                                            for i, ok, m in scored]
    return "\n".join(lines) + "\n"


def headline(rec):
    c = rec["checks"]
    return ("{} {}: HOUSE check {} (failures {}, unmet {}), class {}, strictA {} [D1 {} by {}, S3 {}, S4 {} {}, H1 {} "
            "{}], hits {}, placement err {} m, shelf load {} kg, clearance {} m, sim {} s, wall {} s, state {}").format(
        rec["plan"], rec["run"], "PASS" if rec["house_success"] else "FAIL", rec["failures"], rec["unmet"], rec["class"],
        c["strictA"], c["D1"], c["D1_by_surface_m"], c["S3"], c["S4"], c["S4_items"], c["H1"], c["H1_over"],
        rec["hits"], rec["placement_err_m"], rec["reported"]["shelf_load_kg"], rec["reported"]["clearance_m"],
        rec["sim_s"], rec["wall_s"], rec["state_sha256"][:16])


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
    first, _ = run_one(task, b, "reference", trial.NOMINAL)
    again, _ = run_one(task, b, "reference", trial.NOMINAL)
    print("prereg {} sha256 {}; add-on {}".format(tasks.TASKS[task]["prereg"], prereg_sha256(task), addon_sha256()))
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
    head = ["Task {} round 1 (prereg {} sha256 {}): HOUSE's check of {} unchanged, printed first; D1, S3, S4 and H1 "
            "beside it, never changing it".format(task, tasks.TASKS[task]["prereg"], p["prereg_sha256"],
                                                 tasks.TASKS[task]["spec"]),
            "pins " + json.dumps(p, sort_keys=True), "", "nominal: " + headline(first),
            "check scope: with one item 'forall g_frozen' is vacuous and 'forall g_all_groceries' covers the carton alone",
            "", "control C1 (reference, r 0, z 0):"] + ["  h_open {} {}".format(c.get("h_open"), headline(c) if "checks"
                                                                                in c else c) for c in controls]
    text = render(summary, head, mis, scored, tasks.TASKS[task]["notes"]) + "\ncrashed runs: {}\n{} runs in {:.1f} s wall on " \
        "{} processes\n".format(p["crashed"], len(rows), wall, procs)
    with open(out / "summary.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump({"pins": p, "summary": summary, "mis_set": mis, "predictions": scored, "nominal": first,
                   "controls": controls}, handle, indent=1, sort_keys=True)
    (out / "summary.txt").write_text(text, encoding="utf-8", newline="\n")
    print(text)


def sensitivity(task, out_dir, procs):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    b = tasks.built(task)
    arms = tuple(tasks.prereg(task)["sensitivity_arm"]["arms"])
    sample = {plan: random.Random("{}-r1-sensitivity:{}".format(task, plan)).sample(sorted(trial.run_ids()), 100)
              for plan in b["plans"]}
    jobs = [(task, plan, rid, {"arm": arm}) for arm in (None,) + arms for plan in b["plans"] for rid in sample[plan]]
    rows = _pool(b, jobs, procs)
    _write(out / "runs.jsonl", rows)
    lines = ["Task {} round 1 sensitivity arm (prereg sha256 {}): strictA on each plan's 100-run sample".format(
        task, prereg_sha256(task))]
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
        sp.add_argument("task", choices=sorted(SALT))
        sp.add_argument("--out", required=True)
        sp.add_argument("--procs", type=int, default=3)
    a = ap.parse_args(argv)
    if a.cmd == "nominal":
        nominal(a.task)
    elif a.cmd == "official":
        official(a.task, a.out, a.procs)
    else:
        sensitivity(a.task, a.out, a.procs)


if __name__ == "__main__":
    main()
