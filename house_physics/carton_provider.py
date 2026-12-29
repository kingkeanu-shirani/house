"""Round 4 task C's MuJoCo provider (needs mujoco; Python >= 3.10): the plate provider's pick_up, approach and place of
a broth carton, held at its centre by a gantry hand with a tilting wrist (scene.hand tilt=True), and a measured pour.

The pour is a hybrid (house_physics/pour.py): MuJoCo moves the carton, the jug and everything they touch (PHYSICAL);
the liquid is a rule over the measured poses (RULE): Torricelli outflow from the carton's measured tilt and the volume
left in HOUSE's inner box, a ballistic jet from its opening, delivered when the jet crosses the jug's mouth disc. The
controller believes HOUSE's poses plus z_err; its stop signal is a privileged reading of what was delivered (no level
perception is simulated). Every verb it does not simulate (close, open) is HOUSE's rule (it answers None).
"""
import math

import mujoco
import numpy as np

from house_sim.kernel import geometry
from house_sim.systems.manipulation import common as mcommon
from house_sim.systems.plumbing_liquids import transfer

from . import PHYSICAL, bridge, pour, scene
from .provider import MujocoProvider

V = scene.value
DENSITY_KG_L = 1.0      # broth taken as water: an assumption (HOUSE has no density for it here)
SPOUT_ABOVE_RIM_M = 0.03
UNTILT_S, DRIP_S = 0.5, 0.5
FLOW_EVERY = 5          # steps between liquid-rule updates (10 ms at 2 ms steps)
TILT_EVERY = 50         # steps between tilt-target updates (100 ms)


class CartonProvider(MujocoProvider):
    close_to = -0.03        # past centre, as task A's side hand: the grip saturates at its cap on a 0.07 m face
    stepped = MujocoProvider.stepped + ("volume_l",)

    def __init__(self, env, carton, jug, counter, mu=None, offset=(0.0, 0.0), z_err=0.0, arm=None, frames=None):
        w = env.world
        rec, self.jug = w.s["entities"][carton], jug
        self.target, self.supports, self.z_err, self.h_open = carton, (counter,), float(z_err), 0.0
        self.room = w.s["entities"][counter]["location"]
        self.volume_l = float(rec.get("liquid_l") or 0.0)
        self.tare = float(rec.get("mass_kg") or 0.05)
        width, depth = (float(v) for v in w.s["rooms"][self.room]["size_m"][:2])
        body = [scene.free_body(w, e, scene.mj_pose(w, e), geometry.height_m(w.s, e), carton, mu, (0.0, 0.0),
                                self.tare + self.volume_l * DENSITY_KG_L if e == carton else None)
                for e in scene.modelled(w, (counter,))]
        self.xml = "\n".join(scene.shell(w.s, self.room) + [scene.support_body(w, counter)] + body +
                             scene.hand(width, depth, None, self.close_to, tilt=True)) + "\n"
        self.m = mujoco.MjModel.from_xml_string(self.xml)
        self.d = mujoco.MjData(self.m)
        self._common_init(env, carton, arm, frames)
        jq = int(self.m.jnt_qposadr[mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, jug)])
        self.d.qpos[jq:jq + 2] += np.array(offset)     # the jug stands off HOUSE's spot by r: the controller believes HOUSE
        mujoco.mj_forward(self.m, self.d)
        self.start_xy = {e: self._xy(e) for e in scene.modelled(w, (counter,))}
        h = mcommon.dims(rec)[2]
        self.held_above = h / 2.0 - V("pad_clear_m")    # held at its centre, so tilting needs no grip moment
        self.travel = scene.travel_z(w, (counter,)) + h / 2.0
        self.d.qpos[self.jq[2]] = self.d.ctrl[2] = self.travel
        mujoco.mj_forward(self.m, self.d)
        self.body = int(self.m.geom_bodyid[self.tgt])
        self.inner = [float(v) for v in rec["inner_size_m"]]        # x across, y deep, z up in the carton's frame
        self.spout_local = np.array([0.0, -mcommon.dims(rec)[1] / 2.0, h / 2.0])
        self.neck_mm = float(rec.get("neck_mm") or 30.0)

    def _common_init(self, env, target, arm, frames):
        from .provider import Reader, apply_arm, cell
        w, m = env.world, self.m
        self.names = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_GEOM, g) for g in range(m.ngeom)]
        self.tgt = self.names.index(target)
        apply_arm(m, self.names, self.tgt, arm)
        self.r2 = Reader(m, target, self.supports[0], self.supports[0])
        self.pads = {self.names.index("robot_pad_l"), self.names.index("robot_pad_r")}
        self.sides = {g: n[-1] for g, n in enumerate(self.names) if n.startswith(("robot_pad_", "robot_link_"))}
        self.robot = {g for g, n in enumerate(self.names) if n.startswith("robot_")}
        self.f6 = np.zeros(6)
        self.ignore = {self.tgt, self.names.index(self.supports[0])}
        joint = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, target)
        self.qa, self.va = m.jnt_qposadr[joint], m.jnt_dofadr[joint]
        self.jq = [m.jnt_qposadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n)]
                   for n in ("robot_x", "robot_y", "robot_z", "robot_fl", "robot_fr")]
        self.open_q = scene.radius(w, target) + V("open_extra_m")
        x, y = cell(w)
        for adr, v in zip(self.jq, (x, y, 1.5, self.open_q, self.open_q)):
            self.d.qpos[adr] = v
        self.d.ctrl[:4] = (x, y, 1.5, self.open_q)
        self.sync = bridge.StepSync(self._snapshot, self._restore)
        self.log, self.frames = [], frames
        self.bodies = list(range(1, m.nbody))

    def _restore(self, saved):
        super()._restore(saved)
        self._weigh()

    def _weigh(self):
        self.m.body_mass[self.body] = self.tare + self.volume_l * DENSITY_KG_L

    def _grasp_z(self, ctx):
        return geometry.height_m(ctx.w.s, self.target) + V("pad_clear_m") + self.held_above + self.z_err

    # ----- the seam -----------------------------------------------------------------------------------------------
    def __call__(self, ctx, verb, plan):
        if verb != "pour":
            return super().__call__(ctx, verb, plan)
        env = ctx.env
        if not self.sync.begin(env):
            return None
        step, t0, acc = env.world.s["steps"], self.d.time, self._acc()
        liquid = self._pour(ctx, plan, acc)
        facts = self._facts(acc)
        entry = {"step": step, "verb": verb, "label": PHYSICAL, "t0": round(t0, 4), "t1": round(self.d.time, 4),
                 "facts": facts, "r2": acc["r2"], "liquid": liquid}
        self.log.append(entry)
        self._check_stable(entry)
        out = {"status": "success" if facts["held"] else "drop", "delivered_l": round(liquid["delivered_l"], 6),
               "spilled_l": round(liquid["spilled_l"], 6)}
        if facts["hits"]:
            out["hit"] = list(facts["hits"])
        entry["outcome"] = out
        return out

    # ----- the pour -------------------------------------------------------------------------------------------------
    def _spout(self):
        """World position of the carton's opening, its outward axis (the carton's up) and its tilt (deg)."""
        rot = self.d.xmat[self.body].reshape(3, 3)
        up = rot[:, 2]
        return self.d.xpos[self.body] + rot @ self.spout_local, up, math.degrees(math.acos(max(-1.0, min(1.0, up[2]))))

    def _target_tilt(self, head):
        lx, ly, lz = self.inner
        return pour.tilt_for(head, self.volume_l / 1000.0, ly, lz, lx)

    def _pour(self, ctx, plan, acc):
        w = ctx.w
        rec = w.ent(self.target)
        cap = transfer.pour_lps(rec, plan["rate"], rec.get("liquid"))
        want, h_cap = float(plan["want_l"]), pour.head_for(cap, self.neck_mm)
        jx, jy, _ = scene.mj_pose(w, self.jug)                      # HOUSE's jug: the controller believes it
        rim = scene.top_of(w, self.jug)
        mouth_r = min(float(v) for v in w.ent(self.jug)["inner_size_m"][:2]) / 2.0
        jug_body = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, self.jug)
        tilt0 = self._target_tilt(h_cap)
        c, s = math.cos(math.radians(tilt0)), math.sin(math.radians(tilt0))
        sy, sz = self.spout_local[1] * c - self.spout_local[2] * s, self.spout_local[1] * s + self.spout_local[2] * c
        x, y, z = jx, jy - sy, rim + SPOUT_ABOVE_RIM_M - sz + self.z_err
        self._go(acc, x, y, self.travel)
        self._go(acc, x, y, z)
        got = {"delivered_l": 0.0, "spilled_l": 0.0, "landing_max_m": 0.0, "tilt_max_deg": 0.0, "rate": plan["rate"],
               "cap_lps": round(cap, 4), "privileged_stop": True}
        state = {"phase": "tilt", "k": 0, "untilt": 0}
        target = tilt0
        n_max = int(round((3.0 * want / max(cap, 1e-6) + 5.0) / self.m.opt.timestep))
        n_untilt, n_drip = int(round(UNTILT_S / self.m.opt.timestep)), int(round(DRIP_S / self.m.opt.timestep))
        held_at = None
        for k in range(n_max + n_untilt + n_drip):
            if state["phase"] == "tilt":
                if k % TILT_EVERY == 0:
                    target = self._target_tilt(h_cap)
                q = got["delivered_l"]
                if q >= want - cap * UNTILT_S / 2.0:
                    state["phase"], held_at = "untilt", (k, target)
            if state["phase"] == "untilt":
                u = min(1.0, (k - held_at[0]) / n_untilt)
                target = held_at[1] * (1.0 - u * u * (3 - 2 * u))
                if u >= 1.0 and k - held_at[0] > n_untilt + n_drip:
                    break
            if state["phase"] == "tilt" and k >= n_max:
                state["phase"], held_at = "untilt", (k, target)
            self.d.ctrl[4] = math.radians(target)
            mujoco.mj_step(self.m, self.d)
            self._measure(acc)
            if k % FLOW_EVERY:
                continue
            lx, ly, lz = self.inner
            spout, up, tilt = self._spout()
            got["tilt_max_deg"] = max(got["tilt_max_deg"], tilt)
            head = pour.head_m(self.volume_l / 1000.0, tilt, ly, lz, lx, 100, 40)
            lps = pour.outflow_lps(head, self.neck_mm, cap)
            dv = min(self.volume_l, lps * FLOW_EVERY * self.m.opt.timestep)
            if dv <= 0.0:
                continue
            speed = lps / 1000.0 / (pour.CD * math.pi * (self.neck_mm / 2000.0) ** 2)
            v0 = up * speed + self._body_velocity()        # the carton's own motion carries the jet too
            rim_now = float(self.d.xpos[jug_body][2]) + mcommon.dims(w.ent(self.jug))[2] / 2.0
            land = pour.jet_landing(tuple(spout), tuple(v0), rim_now)
            mouth = (float(self.d.xpos[jug_body][0]), float(self.d.xpos[jug_body][1]))
            if land is not None:
                got["landing_max_m"] = max(got["landing_max_m"], math.dist(land, mouth))
            got["delivered_l" if pour.delivered(land, mouth, mouth_r) else "spilled_l"] += dv
            self.volume_l -= dv
            self._weigh()
        self._go(acc, *self.d.ctrl[:3], None, 0.3)
        self._go(acc, self.d.ctrl[0], self.d.ctrl[1], self.travel)
        got.update(volume_left_l=round(self.volume_l, 6), mouth_r_m=mouth_r)
        return got

    def _body_velocity(self):
        vel = np.zeros(6)
        mujoco.mj_objectVelocity(self.m, self.d, mujoco.mjtObj.mjOBJ_BODY, self.body, vel, 0)
        return vel[3:]
