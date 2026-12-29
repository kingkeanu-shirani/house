"""Round 4 task B's MuJoCo provider (needs mujoco; Python >= 3.10): it judges core close of a fridge door on a hinge
with a magnetic gasket (fridge.py build(hinged=True)); every other seamed verb is HOUSE's rule (it answers None).

HOUSE's pick_up and place of the jar are rules here: before simulating a close, the provider stands the jar where
HOUSE has it (in its door bin, or lying on its side at the centre of the shelf HOUSE put it on), a RULE step labelled
so. The close itself is physical: one pad presses the door's free edge at the handle height along the arc from where
the door stands to shut over HOUSE's 2 s, holds, backs off 5 cm and lets it settle; the bridge reads the hinge angle.
The gasket is a closing torque the provider applies each step while the free edge is within its reach
(bridge.gasket_torque, fridge.ASSUMED gasket).
"""
import math

import mujoco
import numpy as np

from house_sim.systems.manipulation import common as mcommon

from . import PHYSICAL, RULE, bridge, fridge, scene
from .fridge_provider import FridgeProvider
from .provider import Reader

V = fridge.value
CLOSE_S = 2.0           # HOUSE's declared close duration (core close: duration=2.0)
HOLD_S, BACK_OFF_M, SETTLE_MAX_S = 0.3, 0.05, 3.0
PUSH_INSET_M = 0.011    # the hand's centre stands this far outside the door's outer face: its pads (0.015 m half
                        # extent across) press about 4 mm in, so the gantry leans on the door as it follows it


class DoorProvider(FridgeProvider):
    close_to = scene.value("close_to_m")
    stepped = FridgeProvider.stepped + ("teleported",)

    def __init__(self, env, jar, source, unit, p, mu=None, offset=(0.0, 0.0), z_err=0.0, gasket_n=None, arm=None,
                 frames=None):
        super().__init__(env, jar, source, unit, mu=mu, offset=offset, z_err=z_err, frames=frames, arm=arm,
                         hinged=True, protrude={jar: p}, top_down=True)
        w, m = env.world, self.m
        self.p = float(p)
        self.s = fridge.hinge_side(w, unit, source)
        joint = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, unit + "_hinge")
        self.hq, self.hv = int(m.jnt_qposadr[joint]), int(m.jnt_dofadr[joint])
        self.gasket_n = V("gasket_n") if gasket_n is None else float(gasket_n)
        self.width = fridge.dims(w, unit)["W"]
        door = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, unit + "_door")
        self.door_geoms = {g for g in range(m.ngeom) if int(m.geom_bodyid[g]) == door}
        self.ignore |= self.door_geoms                  # the pad presses the door: that is the verb, not a strike
        self.bin = w.s["entities"][jar]["location"]     # the jar's bin at the start
        self.travel = max(self.travel, fridge.dims(w, unit)["H"] + V("travel_margin_m") + 0.02)
        self.r2 = Reader(m, jar, self.bin, None)
        self.teleported, self.world = None, w
        # r2: items riding in the door's bins move with the door by design: no shove, no S4 in the room frame; their
        # pose in the door's frame is checked instead (rider_moved)
        bins = set(self.bins)
        self.riders = sorted(e for e, r in w.s["entities"].items() if r.get("location") in bins and e != jar)
        for e in self.riders:
            self.start_xy.pop(e, None)
        rid = {mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, e) for e in self.riders}
        self.r2.others = {b: n for b, n in self.r2.others.items() if b not in rid}
        self.door_body = door
        self.rider0 = self._riders_in_door()
        mujoco.mj_forward(m, self.d)

    # ----- the seam ---------------------------------------------------------------------------------------------
    def __call__(self, ctx, verb, plan):
        env = ctx.env
        if verb != "close" or plan.get("target") != self.unit:
            self.log.append({"step": env.world.s["steps"], "verb": verb, "label": RULE, "target": plan.get("target")})
            return None                                 # HOUSE's rule (pick_up, place, approach, the freezer's close)
        if getattr(env.world, "_layers", None):
            raise RuntimeError("house_physics: a seamed verb under a world savepoint (a standing order) is not supported")
        if not self.sync.begin(env):
            return None                                 # an affordance probe
        step, self.world = env.world.s["steps"], ctx.w
        t0, acc = self.d.time, self._acc()
        acc.update(gasket_first=None, jar_peak_n=0.0)
        moved = self._stand_jar_where_house_has_it(ctx)
        theta0 = self.angle()
        self._close(ctx, acc)
        facts = self._door_facts(ctx, acc)
        entry = {"step": step, "verb": verb, "label": PHYSICAL, "t0": round(t0, 4), "t1": round(self.d.time, 4),
                 "facts": facts, "r2": acc["r2"], "theta0_deg": round(theta0, 3), "jar_moved_by_rule": moved}
        self.log.append(entry)
        self._check_stable(entry)
        where = ctx.w.s["entities"][self.target]
        expected = self.bin if where.get("location") == self.bin else self.unit
        if expected not in facts["rest_on"]:
            entry["unmapped"] = "close: the jar rests on {} where HOUSE has it {}".format(
                ", ".join(facts["rest_on"]) or "nothing", expected)
            raise bridge.Unmapped(entry["unmapped"])
        out = {"status": bridge.close_status(facts["gap_m"], facts["gasket_engaged"]),
               "angle_deg": round(facts["theta_rest_deg"], 4)}
        if facts["hits"]:
            out["hit"] = list(facts["hits"])
        entry["outcome"] = out
        return out

    def angle(self):
        """The door's opening angle, degrees (0 shut)."""
        return abs(math.degrees(float(self.d.qpos[self.hq])))

    # ----- a RULE step: HOUSE moved the jar -------------------------------------------------------------------------
    def _stand_jar_where_house_has_it(self, ctx):
        rec = ctx.w.s["entities"][self.target]
        if rec.get("location") != self.unit or self.teleported:
            return None
        k = int(rec.get("shelf") or 0)
        self.shelf = k
        self._set_dest("{}_shelf_{}".format(self.unit, k))
        dm, fr = fridge.dims(ctx.w, self.unit), fridge.frame(ctx.w, self.unit)
        x, y = fridge.to_world(fr, (dm["x_back"] + dm["x_front"] - V("shelf_setback_m")) / 2.0, 0.0)
        r = mcommon.dims(rec)[0] / 2.0
        # lying on its side, its axis across the shelf: a quarter turn about the fridge's depth axis, then its yaw
        q_side = np.array([math.cos(math.pi / 4), math.sin(math.pi / 4), 0.0, 0.0])
        q_yaw = np.array([math.cos(math.radians(fr[2]) / 2), 0.0, 0.0, math.sin(math.radians(fr[2]) / 2)])
        quat = np.zeros(4)
        mujoco.mju_mulQuat(quat, q_yaw, q_side)
        self.d.qpos[self.qa:self.qa + 7] = [x, y, dm["shelves"][k] + r + 0.001] + list(quat)
        self.d.qvel[self.va:self.va + 6] = 0.0
        mujoco.mj_forward(self.m, self.d)
        self.teleported = [round(x, 4), round(y, 4), k]
        return {"label": RULE, "to": "{} shelf {} on its side".format(self.unit, k), "xy": self.teleported[:2]}

    # ----- the controller ---------------------------------------------------------------------------------------
    def _edge_point(self, theta_deg, inset=PUSH_INSET_M, out=0.0):
        """MuJoCo (x, y) outside the door's outer face, 0.03 m in from its free edge, with the door at theta_deg."""
        w = self.world
        dm = fridge.dims(w, self.unit)
        hx, hy, yaw = fridge.door_pose(w, self.unit, self.source, theta_deg)
        return fridge.to_world((hx, hy, yaw), inset + out, -self.s * (dm["W"] - 0.03))

    def _close(self, ctx, acc):
        self.world = ctx.w
        th0, z = self.angle(), V("handle_height_m") + self.z_err
        x, y = self._edge_point(th0)
        ox, oy = self._edge_point(th0, out=BACK_OFF_M)                  # r2: down 5 cm clear of the door, then in
        self._go(acc, *self.d.ctrl[:2], self.travel, self.close_to)     # up, over the door, the fingers shut
        self._go(acc, ox, oy, self.travel)
        self._go(acc, ox, oy, z)
        self._go(acc, x, y, z)                                          # beside its free edge
        n = max(1, int(round(CLOSE_S / self.m.opt.timestep)))
        for k in range(1, n + 1):                                       # along the arc to shut, smoothstep
            u = k / n
            th = th0 * (1.0 - u * u * (3 - 2 * u))
            self.d.ctrl[:3] = list(self._edge_point(th)) + [z]
            mujoco.mj_step(self.m, self.d)
            self._measure(acc)
        self._go(acc, *self.d.ctrl[:3], None, HOLD_S)
        bx, by = self._edge_point(0.0, out=BACK_OFF_M)
        self._go(acc, bx, by, z, None, 0.5)                             # back off 5 cm along the shut door's normal
        waited = 0.0
        while waited < SETTLE_MAX_S and (abs(float(self.d.qvel[self.hv])) > 1e-3 or self._speed() >= V("rest_speed_mps")):
            self._go(acc, bx, by, z, None, 0.1)
            waited += 0.1

    def _measure(self, acc):
        super()._measure(acc)
        self.d.qfrc_applied[self.hv] = bridge.gasket_torque(float(self.d.qpos[self.hq]), self.width, self.gasket_n,
                                                            V("gasket_reach_m"))   # for the next step
        engaged = self._engaged()
        if engaged and acc.get("gasket_first") is None and "gasket_first" in acc:
            acc["gasket_first"] = abs(float(self.d.qvel[self.hv])) * self.width
        f = 0.0
        for i in range(self.d.ncon):
            g1, g2 = int(self.d.contact.geom1[i]), int(self.d.contact.geom2[i])
            if self.tgt in (g1, g2) and not ({g1, g2} & self.robot):
                mujoco.mj_contactForce(self.m, self.d, i, self.f6)
                f += float(self.f6[0])
        if "jar_peak_n" in acc:
            acc["jar_peak_n"] = max(acc["jar_peak_n"], f)

    def _acc(self):
        acc = super()._acc()
        for e in getattr(self, "riders", ()):
            acc["xy0"].pop(e, None)
        return acc

    def _riders_in_door(self):
        """Each rider's position in the door's frame and its up axis there."""
        rot, pos = self.d.xmat[self.door_body].reshape(3, 3), self.d.xpos[self.door_body]
        out = {}
        for e in self.riders:
            b = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, e)
            out[e] = (rot.T @ (self.d.xpos[b] - pos), rot.T @ self.d.xmat[b].reshape(3, 3)[:, 2])
        return out

    def rider_moved(self, moved_m=0.002, tilt_deg=2.0):
        """S4 for the riders (r2): those that moved or tipped in the door's frame past round 3's S4 limits."""
        now = self._riders_in_door()
        out = []
        for e, (p0, u0) in self.rider0.items():
            p1, u1 = now[e]
            if np.linalg.norm(p1 - p0) > moved_m or math.degrees(math.acos(max(-1.0, min(1.0, float(u0 @ u1))))) > tilt_deg:
                out.append(e)
        return out

    def _engaged(self):
        """The gasket is engaged: the free edge is within its reach of shut (its pull is on)."""
        return self.width * math.sin(math.radians(self.angle())) <= V("gasket_reach_m")

    def _door_facts(self, ctx, acc):
        facts = self._facts(acc)
        th = self.angle()
        facts.update(theta_rest_deg=round(th, 4), gap_m=round(fridge.dims(ctx.w, self.unit)["W"] *
                                                                 math.sin(math.radians(th)), 6),
                     gasket_engaged=self._engaged(), edge_speed_at_gasket_mps=acc.get("gasket_first"),
                     jar_peak_contact_n=round(acc.get("jar_peak_n", 0.0), 3),
                     jar_xy=[round(float(v), 4) for v in self.d.qpos[self.qa:self.qa + 2]])
        return facts
