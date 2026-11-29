"""The MuJoCo outcome provider: HouseEnv.outcome_provider for one room (needs mujoco; Python >= 3.10).

Core pick_up, approach and place call it once each (house_sim/kernel/outcomes.py). It runs an open-loop scripted
controller that believes HOUSE's poses (plus a perception bias z_err), measures poses and contacts, and answers with a
seam outcome (bridge.outcome_for). HOUSE stays the source of truth for the world and the judge; this keeps only the
engine state, committed or undone with HOUSE's steps (bridge.StepSync). It draws no numbers from HOUSE's RNG.
"""
import copy
import hashlib
import math

import mujoco
import numpy as np

from house_sim.kernel import geometry
from house_sim.systems.manipulation import common as mcommon

from . import PHYSICAL, RULE, bridge, scene

V = scene.value
G = 9.81
FPS = 50


def cell(w):
    """MuJoCo (x, y) of the centre of the robot's grid cell."""
    pos = w.s["robot"].get("pos") or [0, 0]
    return (pos[0] + 0.5) * geometry.CELL, -(pos[1] + 0.5) * geometry.CELL


class MujocoProvider:
    def __init__(self, env, target, supports, mu=None, offset=(0.0, 0.0), z_err=0.0, frames=None):
        w = env.world
        self.target, self.supports, self.z_err = target, tuple(supports), float(z_err)
        self.room = w.s["entities"][supports[0]]["location"]
        self.xml = scene.build(w, target, self.supports, mu=mu, offset=offset)
        self.m = mujoco.MjModel.from_xml_string(self.xml)
        self.d = mujoco.MjData(self.m)
        self.names = [mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_GEOM, g) for g in range(self.m.ngeom)]
        self.tgt = self.names.index(target)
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
        self.sync = bridge.StepSync(lambda: copy.deepcopy(self.d), self._restore)
        self.log, self.frames = [], frames
        self.bodies = [b for b in range(1, self.m.nbody)]

    def _restore(self, saved):
        for e in self.log:                          # HOUSE rolled this step back: its physics is erased, say so
            if e["step"] == self.sync.open:
                e["undone"] = True
        self.d = copy.deepcopy(saved)

    # ----- the seam ---------------------------------------------------------------------------------------------
    def __call__(self, ctx, verb, plan):
        env = ctx.env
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
        aim = None if verb == "approach" else scene.mj_pose(ctx.w, self.target)[:2]
        t0, acc = self.d.time, self._acc()
        getattr(self, "_" + verb)(ctx, plan, acc)
        facts = self._facts(acc)
        entry = {"step": step, "verb": verb, "label": PHYSICAL, "t0": round(t0, 4), "t1": round(self.d.time, 4),
                 "facts": facts}
        if aim is not None:                     # no arm: how far the gantry reached from the robot's cell (a rule)
            entry["reach_m"] = round(math.dist(aim, cell(ctx.w)), 3)
        self.log.append(entry)
        try:
            out = bridge.outcome_for(verb, facts, source, plan.get("destination"), self.room)
        except bridge.Unmapped as exc:
            entry["unmapped"] = str(exc)
            raise
        if verb == "place":
            entry["planned_xy"] = list(aim)
        if (verb, out["status"]) in (("place", "success"), ("pick_up", "slip")):     # where it measurably rests
            surface = plan["destination"] if verb == "place" else source
            out["spos"] = bridge.spos_on(ctx.w, surface, self.target, *facts["xy"])
        entry["outcome"] = out
        return out

    def finish(self, env):
        """Commit the last step and return the final measured facts of the target."""
        self.sync.end(env)
        return self._facts(self._acc())

    def state_sha256(self):
        return hashlib.sha256(self.d.qpos.tobytes() + self.d.qvel.tobytes()).hexdigest()

    # ----- the scripted controller (it believes HOUSE's poses) ------------------------------------------------------
    def _pick_up(self, ctx, plan, acc):
        cap = bridge.pad_force_n(ctx.w, plan["grip"], plan["hands"])
        self.m.actuator_forcerange[3] = (-2.0 * cap, 2.0 * cap)    # two pads through the coupling: cap each
        x, y, _ = scene.mj_pose(ctx.w, self.target)
        z0 = geometry.height_m(ctx.w.s, self.target) + V("pad_clear_m") + self.z_err
        q = V("close_to_m")
        if float(self.m.actuator_gainprm[3][0]) * (scene.radius(ctx.w, self.target) - q) < 2.0 * cap:
            raise RuntimeError("house_physics: the grip cannot squeeze {} at the commanded {} N".format(self.target, cap))
        self._go(acc, x, y, self.travel, self.open_q)    # open on the way: a retry after a slip starts closed
        self._go(acc, x, y, z0)
        self._go(acc, x, y, z0, q, V("close_s"))
        self._go(acc, x, y, z0, q, V("squeeze_s"))
        self._go(acc, x, y, self.travel)

    def _approach(self, ctx, plan, acc):
        x, y, _ = scene.mj_pose(ctx.w, ctx.args["target"])
        self._go(acc, x, y, self.travel)

    def _place(self, ctx, plan, acc):
        x, y, _ = scene.mj_pose(ctx.w, self.target)     # the spot HOUSE's place chose (already written)
        z1 = geometry.height_m(ctx.w.s, self.target) + V("pad_clear_m") + self.z_err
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
        a = [float(v) for v in self.d.ctrl]
        b = [x, y, z, a[3] if q is None else q]
        if seconds is None:
            seconds = scene.transfer_s(math.dist(a[:3], b[:3]))
        n = max(1, int(round(seconds / self.m.opt.timestep)))
        for k in range(1, n + 1):
            s = k / n
            s = s * s * (3 - 2 * s)
            self.d.ctrl[:] = [p + (r - p) * s for p, r in zip(a, b)]
            mujoco.mj_step(self.m, self.d)
            self._measure(acc)

    # ----- measuring ------------------------------------------------------------------------------------------------
    def _acc(self):
        return {"touch": set(self._touching()), "landing": {}, "hits": set(), "max_tilt_held": 0.0, "steps": 0,
                "hand_peak": 0.0, "xy0": {e: self._xy(e) for e in self.start_xy if e != self.target}}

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
