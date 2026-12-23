"""The MuJoCo outcome provider: HouseEnv.outcome_provider for one room (needs mujoco; Python >= 3.10).

Core pick_up, approach and place call it once each (house_sim/kernel/outcomes.py). It runs an open-loop scripted
controller that believes HOUSE's poses (plus a perception bias z_err), measures poses and contacts, and answers with a
seam outcome (bridge.outcome_for). HOUSE stays the source of truth for the world and the judge; this keeps only the
engine state, committed or undone with HOUSE's steps (bridge.StepSync). It draws no numbers from HOUSE's RNG.
Round 2's readers (Reader, house_physics/prereg_round2.json) only read: they never change the simulated physics.
"""
import collections
import copy
import hashlib
import math

import mujoco
import numpy as np

from house_sim.kernel import geometry

from . import PHYSICAL, RULE, bridge, scene

V = scene.value
G = 9.81
FPS = 50
V_EVAL = 0.05       # m/s: a target contact with a non-robot geom approaching faster makes an S1 step (prereg conventions)
LANDING_COS = math.cos(math.radians(45.0))   # round 3's D1: a landing contact's normal is within 45 deg of vertical
# Added after round 4's round-2 sweeps (a post-hoc validity rule, not a pass rule): no free body in these one-room scenes
# comes near 10 m/s (a fall from 3 m reaches 7.7 m/s; the hand's transfers peak near 1 m/s), so a faster one is
# blown-up numerics. MuJoCo's own warnings (UNSTABLE) fire only near 1e10 and then reset the state and run on.
V_DIVERGED = 10.0
UNSTABLE = ("mjWARN_BADQPOS", "mjWARN_BADQVEL", "mjWARN_BADQACC")


def unstable(d):
    """MuJoCo's instability warnings on d (NaN, Inf or huge qpos, qvel or qacc): {warning: count}, empty if none."""
    counts = {name[7:]: int(d.warning[int(getattr(mujoco.mjtWarning, name))].number) for name in UNSTABLE}
    return {k: n for k, n in counts.items() if n}


def cell(w):
    """MuJoCo (x, y) of the centre of the robot's grid cell."""
    pos = w.s["robot"].get("pos") or [0, 0]
    return (pos[0] + 0.5) * geometry.CELL, -(pos[1] + 0.5) * geometry.CELL


def apply_arm(m, names, tgt, arm):
    """A pre-registered sensitivity arm (scene.ARMS) on the compiled model; None leaves it as built."""
    if arm == "dt1":
        m.opt.timestep = 0.001
    elif arm in ("tor0025", "tor001"):
        m.geom_friction[tgt][1] = 0.0025 if arm == "tor0025" else 0.01     # the target's priority sets every contact's
    elif arm == "solref001":
        m.geom_solref[:, 0] = 0.01
    elif arm == "links_off":
        for name in ("robot_link_l", "robot_link_r"):
            m.geom_contype[names.index(name)] = m.geom_conaffinity[names.index(name)] = 0
    elif arm is not None:
        raise ValueError("unknown sensitivity arm {!r} (scene.ARMS)".format(arm))


SUMMED = ("steps", "evaluated_steps", "carry_steps", "link_only_steps")
FIRST = ("v_first", "v_com_first", "t_first")
PAIRED = {"h_KE_m": "h_KE_vz_m", "hand_force_scalar_sum_n": "momentum_residual"}   # taken where the key peaked


def empty():
    return {"steps": 0, "evaluated_steps": 0, "h_KE_m": 0.0, "h_KE_vz_m": None, "h_by_geom": {}, "vn_by_geom": {},
            "identity_mps": 0.0, "v_set": 0.0, "v_first": None, "v_com_first": None, "t_first": None,
            "theta_carry_deg": 0.0, "carry_steps": 0, "theta_link_only_deg": 0.0, "link_only_steps": 0,
            "squeeze_across_n": 0.0, "squeeze_across_20ms_n": 0.0, "press_down_n": 0.0, "geom_force_n": {},
            "hand_force_scalar_sum_n": 0.0, "momentum_residual": None, "others_moved_m": {}, "others_tilt_deg": {},
            "d1_by_geom": {}, "squirt_m": 0.0, "squirt_speed_mps": 0.0}


def merge(into, q):
    """Fold one step's (or one HOUSE step's) readings into an accumulator: maxima (per geom for dicts), sums, the first
    destination contact, and each PAIRED value where its key peaked. Keys starting with _ are the accumulator's own."""
    for k, v in q.items():
        if k.startswith("_") or k in PAIRED.values():
            continue
        if isinstance(v, dict):
            for name, x in v.items():
                into[k][name] = max(into[k].get(name, 0.0), x)
        elif k in SUMMED:
            into[k] += v
        elif k in FIRST:
            if into[k] is None:
                into[k] = v
        elif v > into[k]:
            into[k] = v
            if k in PAIRED:
                into[PAIRED[k]] = q[PAIRED[k]]
    return into


class Reader:
    """Round-2 readers (house_physics/prereg_round2.json) of one free target: read-only MuJoCo calls made after each
    mj_step, so d.contact, efc_*, xipos and cvel are that step's start (the prereg's measuring point) and qpos/qvel its
    end. step() folds a step into a per-HOUSE-step accumulator (new()); robot geoms are those named robot_*."""

    def __init__(self, m, target, source, dest):
        self.m = m
        self.names = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g) or "" for g in range(m.ngeom)]
        self.tgt = self.names.index(target)
        self.body = int(m.geom_bodyid[self.tgt])
        joint = int(m.body_jntadr[self.body])
        self.qa, self.va = int(m.jnt_qposadr[joint]), int(m.jnt_dofadr[joint])
        self.mass = float(m.body_mass[self.body])
        self.src, self.dst = (self.names.index(n) if n in self.names else -1 for n in (source, dest))
        self.robot = {g for g, n in enumerate(self.names) if n.startswith("robot_")}
        self.pads = sorted(g for g, n in enumerate(self.names) if n.startswith("robot_pad_"))
        self.links = {g for g, n in enumerate(self.names) if n.startswith("robot_link_")}
        self.side = {g: self.names[g][-1] for g in set(self.pads) | self.links}
        self.f6, self.res, self.res2 = np.zeros(6), np.zeros(6), np.zeros(6)
        # S4 (added after the freeze, trial.S4_LIMITS): every other free body, from where the first read finds it
        self.others = {b: mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) for b in range(1, m.nbody)
                       if b != self.body and m.body_jntnum[b] == 1 and
                       m.jnt_type[m.body_jntadr[b]] == mujoco.mjtJoint.mjJNT_FREE}
        self.pose0 = None
        # round 3's D1: surfaces the target lands on (its source, its destination, a floor plane), touched on top, are
        # struck by its motion toward them; anything else (items, walls, a support's side face) by all of it
        self.landing = {g for g in (self.src, self.dst) if g >= 0} | {
            g for g in range(m.ngeom) if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_PLANE}

    def new(self):
        return dict(empty(), _win=collections.deque(maxlen=max(1, int(round(0.02 / self.m.opt.timestep)))))

    def tilt(self, d):
        """provider._tilt of this target: its up axis against world +z, degrees."""
        qw, qx, qy, qz = (float(v) for v in d.qpos[self.qa + 3:self.qa + 7])
        return math.degrees(math.acos(max(-1.0, min(1.0, 1 - 2 * (qx * qx + qy * qy)))))

    def contacts(self, d):
        """(other geom, contact index, force on the target in the world frame, approach speed v_n, normal force) per
        target contact (prereg conventions: F = s frame.T f6[0:3], v_n = -efc_vel at the contact's first row)."""
        out = []
        for i in range(d.ncon):
            g1, g2 = int(d.contact.geom1[i]), int(d.contact.geom2[i])
            if self.tgt not in (g1, g2):
                continue
            mujoco.mj_contactForce(self.m, d, i, self.f6)
            force = (1.0 if g2 == self.tgt else -1.0) * (d.contact.frame[i].reshape(3, 3).T @ self.f6[:3])
            adr = int(d.contact.efc_address[i])
            out.append((g2 if g1 == self.tgt else g1, i, force, -float(d.efc_vel[adr]) if adr >= 0 else 0.0,
                        float(self.f6[0])))
        return out

    def _approach(self, d, i, other, w, v):
        """v_n rebuilt from the pre-step body velocities (the reader identity's other side): the target's point velocity
        at the contact minus the other body's (zero for a static geom), along the normal from geom1 to geom2."""
        pos = d.contact.pos[i]
        vel = v + np.cross(w, pos - d.xipos[self.body])
        b = int(self.m.geom_bodyid[other])
        if b:
            mujoco.mj_objectVelocity(self.m, d, mujoco.mjtObj.mjOBJ_BODY, b, self.res2, 0)
            vel = vel - self.res2[3:] - np.cross(self.res2[:3], pos - d.xipos[b])
        return (1.0 if int(d.contact.geom1[i]) == self.tgt else -1.0) * float(vel @ d.contact.frame[i][:3])

    def step(self, d, acc):
        m, q = self.m, empty()
        mujoco.mj_objectVelocity(m, d, mujoco.mjtObj.mjOBJ_BODY, self.body, self.res, 0)    # world axes, at the COM
        w, v = self.res[:3].copy(), self.res[3:].copy()
        cons = self.contacts(d)
        robot = [c for c in cons if c[0] in self.robot]
        other = [c for c in cons if c[0] not in self.robot]
        q["steps"] = 1
        for g, _, _, vn, _ in other:
            q["vn_by_geom"][self.names[g]] = max(q["vn_by_geom"].get(self.names[g], 0.0), vn)
        fast = [c for c in other if c[3] > V_EVAL]
        if fast:                                    # S1: the energy-equivalent drop height of this step
            mujoco.mj_objectVelocity(m, d, mujoco.mjtObj.mjOBJ_BODY, self.body, self.res, 1)   # inertial axes
            inertia = m.body_inertia[self.body]
            h = (0.5 * self.mass * float(v @ v) + 0.5 * float(inertia @ (self.res[:3] ** 2))) / (self.mass * G)
            # D1 on a landing contact: the downward COM speed and the rotation about horizontal axes (a spin about the
            # vertical moves no point toward the surface), in the inertial axes body_inertia is given in
            tumble = d.ximat[self.body].reshape(3, 3).T @ np.array([w[0], w[1], 0.0])
            h_down = (0.5 * self.mass * min(float(v[2]), 0.0) ** 2 + 0.5 * float(inertia @ (tumble ** 2))) / (self.mass * G)
            q.update(h_KE_m=h, h_KE_vz_m=0.5 * float(v[2]) ** 2 / G, evaluated_steps=1,
                     h_by_geom={self.names[c[0]]: h for c in fast},
                     identity_mps=max(abs(c[3] - self._approach(d, c[1], c[0], w, v)) for c in other))
            # D1 (round 3): sliding along a surface it lands on is not an impact on it (prereg_round3.json)
            for c in fast:
                top = c[0] in self.landing and abs(float(d.contact.frame[c[1]][2])) >= LANDING_COS
                name = self.names[c[0]]
                q["d1_by_geom"][name] = max(q["d1_by_geom"].get(name, 0.0), h_down if top else h)
        table = [c[3] for c in other if c[0] == self.dst]
        if table:
            q.update(v_set=max(0.0, max(table)), v_first=max(0.0, max(table)), t_first=float(d.time),
                     v_com_first=-float(d.qvel[self.va + 2]))
        touched = {c[0] for c in robot}
        if robot and not other:                     # S2: carried
            tilt = self.tilt(d)
            q.update(theta_carry_deg=tilt, carry_steps=1)
            if touched & self.links and not touched & set(self.pads):
                q.update(theta_link_only_deg=tilt, link_only_steps=1)
        squeeze = 0.0
        if robot:                                   # force columns (reported, never gating)
            per, finger, scalar = {}, {"l": np.zeros(3), "r": np.zeros(3)}, {"l": 0.0, "r": 0.0}
            for g, _, f, _, fn in robot:
                per[g] = per.get(g, 0.0) + f
                if g in self.side:
                    finger[self.side[g]] = finger[self.side[g]] + f
                    scalar[self.side[g]] += fn
            y = float(d.xipos[self.body][1])
            inward = [math.copysign(1.0, y - float(d.geom_xpos[p][1])) * float(finger[self.side[p]][1])
                      for p in self.pads]
            squeeze = min(inward) if len(inward) == 2 else 0.0
            forces = [c[2] for c in cons]
            resid = np.linalg.norm(sum(forces) + self.mass * m.opt.gravity - self.mass * d.qacc[self.va:self.va + 3])
            q.update(squeeze_across_n=squeeze, press_down_n=-sum(min(0.0, float(c[2][2])) for c in robot),
                     geom_force_n={self.names[g]: float(np.linalg.norm(f)) for g, f in per.items()},
                     hand_force_scalar_sum_n=max(scalar.values()),
                     momentum_residual=float(resid) / max([float(np.linalg.norm(f)) for f in forces] + [1e-9]))
        if self.pose0 is None:
            self.pose0 = {b: (d.xpos[b][:2].copy(), d.xmat[b][[2, 5, 8]].copy()) for b in self.others}
            self.xy0 = d.xipos[self.body][:2].copy()      # the squirt's start: where the first read finds the target
        for b, name in self.others.items():         # S4: horizontal shove and tip of each other item since the start
            xy0, up0 = self.pose0[b]
            q["others_moved_m"][name] = float(np.linalg.norm(d.xpos[b][:2] - xy0))
            q["others_tilt_deg"][name] = math.degrees(math.acos(max(-1.0, min(1.0, float(d.xmat[b][[2, 5, 8]] @ up0)))))
        if any(c[0] == self.src for c in other):   # the squirt (round 3, reported): pushed along its source
            q["squirt_m"] = float(np.linalg.norm(d.xipos[self.body][:2] - self.xy0))
            q["squirt_speed_mps"] = float(math.hypot(v[0], v[1]))
        acc["_win"].append(squeeze)
        if len(acc["_win"]) == acc["_win"].maxlen:
            q["squeeze_across_20ms_n"] = sum(acc["_win"]) / len(acc["_win"])
        merge(acc, q)

    def at_rest(self, d):
        """S3's facts in state d: tilt, the destination's share of m g (world +z of its contact forces on the target),
        and what else touches the target."""
        cons = self.contacts(d)
        return {"tilt_deg": self.tilt(d),
                "table_support_frac": sum(float(c[2][2]) for c in cons if c[0] == self.dst) / (self.mass * G),
                "side_touches": sorted({self.names[c[0]] for c in cons if c[0] not in self.robot and c[0] != self.dst}),
                "robot_touches": sorted({self.names[c[0]] for c in cons if c[0] in self.robot})}

    def still_moving(self, d, seconds=1.0):
        """Diagnostic, never gating: a deep copy of d stepped `seconds` with no applied force and the hand targets as
        they are (d is untouched): moved > 2 mm, tilt changed > 1 deg or speed at the end >= 0.01 m/s."""
        c = copy.deepcopy(d)
        xyz, tilt = c.qpos[self.qa:self.qa + 3].copy(), self.tilt(c)
        for _ in range(int(round(seconds / self.m.opt.timestep))):
            mujoco.mj_step(self.m, c)
        out = {"moved_m": float(np.linalg.norm(c.qpos[self.qa:self.qa + 3] - xyz)),
               "dtilt_deg": abs(self.tilt(c) - tilt), "speed_end": float(np.linalg.norm(c.qvel[self.va:self.va + 3]))}
        out["still_moving"] = out["moved_m"] > 0.002 or out["dtilt_deg"] > 1.0 or out["speed_end"] >= 0.01
        return out


class MujocoProvider:
    close_to = V("close_to_m")      # the fingers' close target (scene ASSUMED close_to_m)
    held_above = 0.0                # how far above pad_clear over its base the hand holds the target (the plate: 0)
    v_peak = 0.0                    # the fastest free body's linear speed so far, m/s (_measure; read-only)
    _free_lin = None
    stepped = ("d", "v_peak")       # what simulating a step changes, undone with HOUSE's step; a subclass adds its own

    def __init__(self, env, target, supports, mu=None, offset=(0.0, 0.0), z_err=0.0, frames=None, h_open=0.0,
                 arm=None, readers=True):
        w = env.world
        self.target, self.supports, self.z_err = target, tuple(supports), float(z_err)
        self.room = w.s["entities"][supports[0]]["location"]
        self.xml = scene.build(w, target, self.supports, mu=mu, offset=offset)
        self.m = mujoco.MjModel.from_xml_string(self.xml)
        self.d = mujoco.MjData(self.m)
        self.names = [mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_GEOM, g) for g in range(self.m.ngeom)]
        self.tgt = self.names.index(target)
        apply_arm(self.m, self.names, self.tgt, arm)
        self.h_open = float(h_open)                 # control C1: the pads open this far above the planned set-down
        self.r2 = Reader(self.m, target, self.supports[0], self.supports[-1]) if readers else None
        self.pads = {self.names.index("robot_pad_l"), self.names.index("robot_pad_r")}
        self.sides = {g: n[-1] for g, n in enumerate(self.names) if n.startswith(("robot_pad_", "robot_link_"))}
        self.robot = {g for g, n in enumerate(self.names) if n.startswith("robot_")}
        self.f6 = np.zeros(6)
        self.ignore = {self.tgt} | {self.names.index(s) for s in self.supports}
        joint = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, target)
        self.qa, self.va = self.m.jnt_qposadr[joint], self.m.jnt_dofadr[joint]
        self.jq = [self.m.jnt_qposadr[mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, n)]
                   for n in ("robot_x", "robot_y", "robot_z", "robot_fl", "robot_fr")]
        self.travel = scene.travel_z(w, self.supports)
        self.open_q = scene.radius(w, target) + V("open_extra_m")
        start = cell(w) + (self.travel, self.open_q)    # the hand starts over the robot's cell
        for adr, v in zip(self.jq, start + (self.open_q,)):
            self.d.qpos[adr] = v
        self.d.ctrl[:] = start
        mujoco.mj_forward(self.m, self.d)
        self.start_xy = {e: self._xy(e) for e in scene.modelled(w, self.supports)}
        self.sync = bridge.StepSync(self._snapshot, self._restore)
        self.log, self.frames = [], frames
        self.bodies = [b for b in range(1, self.m.nbody)]

    def _snapshot(self):
        return {name: copy.deepcopy(getattr(self, name)) for name in self.stepped}, len(self.frames or ())

    def _restore(self, saved):
        state, shown = saved
        for e in self.log:                          # HOUSE rolled this step back: its physics is erased, say so
            if e["step"] == self.sync.open:
                e["undone"] = True
        vars(self).update(state)
        if self.frames:                             # the replay shows the steps HOUSE kept
            del self.frames[shown:]

    # ----- the seam ---------------------------------------------------------------------------------------------
    def __call__(self, ctx, verb, plan):
        env = ctx.env
        if not hasattr(self, "_" + verb):           # a verb this provider leaves to HOUSE's rule (seam v3.4)
            self.log.append({"step": env.world.s["steps"], "verb": verb, "label": RULE})
            return None
        if getattr(env.world, "_layers", None):
            raise RuntimeError("house_physics: a seamed verb under a world savepoint (a standing order) is not supported")
        if not self.sync.begin(env):
            return {"status": "success"}            # an affordance probe: availability is validation only
        step = env.world.s["steps"]
        if verb == "approach" and (self.target not in ctx.w.held_items() or plan.get("cut")):
            self.log.append({"step": step, "verb": verb, "label": RULE})
            return {"status": "success"}            # nothing carried: the walk itself is HOUSE's rule
        if verb in ("pick_up", "place") and plan["target"] != self.target:
            raise RuntimeError("house_physics: only {} is simulated in this room".format(self.target))
        source = ctx.w.s["entities"][self.target].get("location")     # pick_up runs before HOUSE writes "held"
        # HOUSE's pose of the target (place: the spot it chose); a carried one has none
        aim = None if verb == "approach" else self._aim(ctx)
        t0, acc = self.d.time, self._acc()
        getattr(self, "_" + verb)(ctx, plan, acc)
        facts = self._facts(acc)
        entry = {"step": step, "verb": verb, "label": PHYSICAL, "t0": round(t0, 4), "t1": round(self.d.time, 4),
                 "facts": facts, "r2": acc["r2"]}
        if aim is not None:                     # no arm: how far the gantry reached from the robot's cell (a rule)
            entry["reach_m"] = round(math.dist(aim, cell(ctx.w)), 3)
        self.log.append(entry)
        self._check_stable(entry)
        try:
            out = bridge.outcome_for(verb, facts, source, plan.get("destination"), self.room)
        except bridge.Unmapped as exc:
            entry["unmapped"] = str(exc)
            raise
        if verb == "place":
            entry["planned_xy"] = list(aim)
        if (verb, out["status"]) in (("place", "success"), ("pick_up", "slip")) and \
                ctx.w.s["entities"][self.target].get("relation") == "on":     # where it measurably rests on a surface
            surface = plan["destination"] if verb == "place" else source
            out["spos"] = bridge.spos_on(ctx.w, surface, self.target, *facts["xy"])
        entry["outcome"] = out
        return out

    def _check_stable(self, entry):
        """Blown-up numerics never reach HOUSE as an outcome: raise bridge.Diverged when MuJoCo flagged the episode
        unstable or a free body outran V_DIVERGED during it."""
        bad = unstable(self.d)
        if bad or self.v_peak > V_DIVERGED:
            entry["diverged"] = "MuJoCo instability warnings {}, fastest free body {:.4g} m/s (bound {} m/s)".format(
                bad or "none", self.v_peak, V_DIVERGED)
            raise bridge.Diverged(entry["diverged"])

    def _aim(self, ctx):
        """MuJoCo (x, y) where HOUSE has the target (place: the spot it chose)."""
        return scene.mj_pose(ctx.w, self.target)[:2]

    def finish(self, env):
        """Commit the last step and return the final measured facts of the target."""
        self.sync.end(env)
        return self._facts(self._acc())

    def state_sha256(self):
        return hashlib.sha256(self.d.qpos.tobytes() + self.d.qvel.tobytes()).hexdigest()

    def round2(self):
        """Run-level round-2 readings over the HOUSE steps HOUSE kept: an undone step's readings are dropped."""
        out = empty()
        for e in self.log:
            if e.get("r2") and not e.get("undone"):
                merge(out, e["r2"])
        return out

    # ----- the scripted controller (it believes HOUSE's poses) ------------------------------------------------------
    def _pick_up(self, ctx, plan, acc):
        cap = bridge.pad_force_n(ctx.w, plan["grip"], plan["hands"])
        self.m.actuator_forcerange[3] = (-2.0 * cap, 2.0 * cap)    # two pads through the coupling: cap each
        x, y, _ = scene.mj_pose(ctx.w, self.target)
        z0 = self._grasp_z(ctx)
        q = self.close_to
        if float(self.m.actuator_gainprm[3][0]) * (scene.radius(ctx.w, self.target) - q) < 2.0 * cap:
            raise RuntimeError("house_physics: the grip cannot squeeze {} at the commanded {} N".format(self.target, cap))
        self._go(acc, x, y, self.travel, self.open_q)    # open on the way: a retry after a slip starts closed
        self._go(acc, x, y, z0)
        self._go(acc, x, y, z0, q, V("close_s"))
        self._go(acc, x, y, z0, q, V("squeeze_s"))
        self._go(acc, x, y, self.travel)

    def _grasp_z(self, ctx):
        """The pads' height for a grasp: they believe HOUSE's base of the target, plus z_err."""
        return geometry.height_m(ctx.w.s, self.target) + V("pad_clear_m") + self.z_err

    def _approach(self, ctx, plan, acc):
        x, y, _ = scene.mj_pose(ctx.w, ctx.args["target"])
        self._go(acc, x, y, self.travel)

    def _place(self, ctx, plan, acc):
        x, y, _ = scene.mj_pose(ctx.w, self.target)     # the spot HOUSE's place chose (already written)
        z1 = geometry.height_m(ctx.w.s, self.target) + V("pad_clear_m") + self.z_err + self.h_open + self.held_above
        self._go(acc, x, y, self.travel)
        self._go(acc, x, y, z1)
        self._go(acc, x, y, z1, None, V("hold_s"))
        self._go(acc, x, y, z1, self.open_q, V("release_s"))
        self._go(acc, x, y, self.travel)
        self._go(acc, x, y, self.travel, None, V("settle_s"))
        waited = 0.0
        while self._speed() >= V("rest_speed_mps") and waited < V("settle_max_s"):
            self._go(acc, x, y, self.travel, None, 0.1)
            waited += 0.1

    def _go(self, acc, x, y, z, q=None, seconds=None):
        """Smoothstep the actuator targets from where they are to (x, y, z, q), stepping and measuring."""
        a = [float(v) for v in self.d.ctrl[:4]]        # the hand's four actuators (a scene may add others after)
        b = [x, y, z, a[3] if q is None else q]
        if seconds is None:
            seconds = scene.transfer_s(math.dist(a[:3], b[:3]))
        n = max(1, int(round(seconds / self.m.opt.timestep)))
        for k in range(1, n + 1):
            s = k / n
            s = s * s * (3 - 2 * s)
            self.d.ctrl[:4] = [p + (r - p) * s for p, r in zip(a, b)]
            mujoco.mj_step(self.m, self.d)
            self._measure(acc)

    # ----- measuring ------------------------------------------------------------------------------------------------
    def _acc(self):
        return {"touch": set(self._touching()), "landing": {}, "hits": set(), "max_tilt_held": 0.0, "steps": 0,
                "hand_peak": 0.0, "xy0": {e: self._xy(e) for e in self.start_xy if e != self.target},
                "r2": self.r2.new() if self.r2 else None}

    def _hand_force(self):
        """The hand's force on the target (N): the larger side's summed contact normal force of pad and link. Holding
        it, that is the squeeze; a pad landing on top of it presses down and counts too."""
        side = {"l": 0.0, "r": 0.0}
        for i in range(self.d.ncon):
            g1, g2 = int(self.d.contact.geom1[i]), int(self.d.contact.geom2[i])
            other = g2 if g1 == self.tgt else g1 if g2 == self.tgt else None
            if other in self.sides:
                mujoco.mj_contactForce(self.m, self.d, i, self.f6)
                side[self.sides[other]] += float(self.f6[0])
        return max(side.values())

    def _touching(self):
        out = set()
        for i in range(self.d.ncon):
            g1, g2 = int(self.d.contact.geom1[i]), int(self.d.contact.geom2[i])
            if self.tgt in (g1, g2):
                out.add(g2 if g1 == self.tgt else g1)
        return out

    def _measure(self, acc):
        now = self._touching()
        vz = -float(self.d.qvel[self.va + 2])
        for g in now - acc["touch"] - self.robot:
            if vz > 0:
                name = self.names[g]
                acc["landing"][name] = max(acc["landing"].get(name, 0.0), vz * vz / (2 * G))
        acc["touch"] = now
        for i in range(self.d.ncon):
            g1, g2 = int(self.d.contact.geom1[i]), int(self.d.contact.geom2[i])
            for a, b in ((g1, g2), (g2, g1)):
                if a in self.robot and b not in self.robot and b not in self.ignore and self.names[b] != self.room:
                    acc["hits"].add(self.names[b])
        if now & self.pads:
            acc["max_tilt_held"] = max(acc["max_tilt_held"], self._tilt())
        if now & self.sides.keys():
            acc["hand_peak"] = max(acc["hand_peak"], self._hand_force())
        acc["steps"] += 1
        if self._free_lin is None:                  # every free joint's three linear dofs
            m = self.m
            self._free_lin = np.array([int(m.jnt_dofadr[j]) + k for j in range(m.njnt)
                                       if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_FREE for k in range(3)], dtype=int)
        if self._free_lin.size:
            self.v_peak = max(self.v_peak, float(np.linalg.norm(self.d.qvel[self._free_lin].reshape(-1, 3), axis=1).max()))
        if self.r2:
            self.r2.step(self.d, acc["r2"])
        if self.frames is not None and acc["steps"] % int(round(1.0 / FPS / self.m.opt.timestep)) == 0:
            self.frames.append(self.frame())

    def _xy(self, eid):
        b = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, eid)
        return float(self.d.xpos[b][0]), float(self.d.xpos[b][1])

    def _speed(self):
        return float(np.linalg.norm(self.d.qvel[self.va:self.va + 3]))

    def _tilt(self):
        qw, qx, qy, qz = (float(v) for v in self.d.qpos[self.qa + 3:self.qa + 7])
        return math.degrees(math.acos(max(-1.0, min(1.0, 1 - 2 * (qx * qx + qy * qy)))))

    def _facts(self, acc):
        now = self._touching()
        x, y, z = (float(v) for v in self.d.qpos[self.qa:self.qa + 3])
        moved = sorted(e for e, xy in self.start_xy.items() if e != self.target and
                       math.dist(xy, self._xy(e)) > V("moved_m"))
        shoved = sorted(e for e, xy in acc["xy0"].items() if math.dist(xy, self._xy(e)) > V("moved_m"))
        return {"held": self.pads <= now, "rest_on": sorted(self.names[g] for g in now - self.robot),
                "speed": round(self._speed(), 6), "tilt_deg": round(self._tilt(), 3), "xy": [round(x, 6), round(y, 6)],
                "z": round(z, 6), "landing": {k: round(v, 6) for k, v in sorted(acc["landing"].items())},
                "hits": sorted(acc["hits"] | set(shoved)), "shoved": shoved,
                "max_tilt_held_deg": round(acc["max_tilt_held"], 3), "moved": moved,
                "hand_force_n": round(self._hand_force(), 3), "hand_force_peak_n": round(acc["hand_peak"], 3)}

    # ----- replay export --------------------------------------------------------------------------------------------
    def frame(self):
        row = [round(float(self.d.time), 4)]
        for b in self.bodies:
            row += [round(float(v), 5) for v in self.d.xpos[b]] + [round(float(v), 6) for v in self.d.xquat[b]]
        return row

    def geoms(self):
        types = {int(mujoco.mjtGeom.mjGEOM_PLANE): "plane", int(mujoco.mjtGeom.mjGEOM_BOX): "box",
                 int(mujoco.mjtGeom.mjGEOM_CYLINDER): "cylinder"}
        out = []
        for g in range(self.m.ngeom):
            b = int(self.m.geom_bodyid[g])
            out.append({"name": self.names[g], "type": types[int(self.m.geom_type[g])],
                        "half_size": [float(v) for v in self.m.geom_size[g]],
                        "body": None if b == 0 else mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_BODY, b),
                        "pos": [float(v) for v in self.m.geom_pos[g]], "quat_wxyz": [float(v) for v in self.m.geom_quat[g]]})
        return out

    def body_names(self):
        return [mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_BODY, b) for b in self.bodies]
