"""Round 4's MuJoCo provider for a kitchen with a fridge (needs mujoco; Python >= 3.10): the plate provider's seam,
step sync and measuring (provider.MujocoProvider, Reader) on fridge.py's scene, with a side-grasp controller that
carries an item from a counter and sets it on a fridge shelf or in a door bin. Open-loop: it believes HOUSE's poses
plus z_err. It also reads H1 (task A): the fastest approach of any robot geom to each fridge geom.
"""
import mujoco
import numpy as np

from house_sim.kernel import geometry
from house_sim.systems.manipulation import common as mcommon

from . import bridge, fridge, scene
from .provider import MujocoProvider, Reader, apply_arm, cell

V = fridge.value
SIDE_CLOSE_TO_M = -0.03     # side hand: fully closed past centre, so the grip saturates at a 0.095 m item's
                            # commanded force (kp 2000 x (0.0475 + 0.03) = 155 N >= twice two_hand's 60 N)


class FridgeProvider(MujocoProvider):
    close_to = SIDE_CLOSE_TO_M
    stepped = MujocoProvider.stepped + ("shelf", "dest_geom", "ignore")

    def __init__(self, env, target, source, unit, mu=None, offset=(0.0, 0.0), z_err=0.0, frames=None, h_open=0.0,
                 arm=None, side_yaw=None, grasp_frac=None, door_deg=None, hinged=False, protrude=None, readers=True,
                 top_down=False):
        w = env.world
        self.target, self.source, self.unit, self.z_err = target, source, unit, float(z_err)
        self.supports = (source,)
        self.room = w.s["entities"][unit]["location"]
        self.bins = fridge.parts(w, unit, "door_bin")
        self.door_deg = V("door_open_deg") if door_deg is None else door_deg
        self.side_yaw = None if top_down else fridge.frame(w, unit)[2] if side_yaw is None else side_yaw
        self.grasp = V("grasp_frac") if grasp_frac is None else float(grasp_frac)
        self.xml = fridge.build(w, target, source, unit, mu, offset, self.side_yaw, self.door_deg, hinged,
                                self.close_to, protrude)
        self.m = mujoco.MjModel.from_xml_string(self.xml)
        self.d = mujoco.MjData(self.m)
        self.names = [mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_GEOM, g) for g in range(self.m.ngeom)]
        self.tgt = self.names.index(target)
        apply_arm(self.m, self.names, self.tgt, arm)
        self.h_open = float(h_open)
        self.r2 = Reader(self.m, target, source, None) if readers else None
        self.pads = {self.names.index("robot_pad_l"), self.names.index("robot_pad_r")}
        self.sides = {g: n[-1] for g, n in enumerate(self.names) if n.startswith(("robot_pad_", "robot_link_"))}
        self.robot = {g for g, n in enumerate(self.names) if n.startswith("robot_")}
        self.unit_geoms = {g for g, n in enumerate(self.names) if n == unit or n.startswith(unit + "_")}
        self.f6 = np.zeros(6)
        self.ignore = {self.tgt, self.names.index(source)}
        joint = mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, target)
        self.qa, self.va = self.m.jnt_qposadr[joint], self.m.jnt_dofadr[joint]
        self.jq = [self.m.jnt_qposadr[mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_JOINT, n)]
                   for n in ("robot_x", "robot_y", "robot_z", "robot_fl", "robot_fr")]
        self.travel = fridge.travel_z(w, source, target, self.grasp)
        self.open_q = scene.radius(w, target) + V("open_extra_m")
        start = cell(w) + (self.travel, self.open_q)
        for adr, v in zip(self.jq, start + (self.open_q,)):
            self.d.qpos[adr] = v
        self.d.ctrl[:4] = start
        mujoco.mj_forward(self.m, self.d)
        free = [mujoco.mj_id2name(self.m, mujoco.mjtObj.mjOBJ_BODY, b) for b in range(1, self.m.nbody)
                if self.m.body_jntnum[b] == 1 and self.m.jnt_type[self.m.body_jntadr[b]] == mujoco.mjtJoint.mjJNT_FREE]
        self.start_xy = {e: self._xy(e) for e in free}
        self.sync = bridge.StepSync(self._snapshot, self._restore)
        self.log, self.frames = [], frames
        self.bodies = list(range(1, self.m.nbody))
        self.shelf, self.dest_geom = None, None

    # ----- where HOUSE's place sends it -----------------------------------------------------------------------------
    def _set_dest(self, geom):
        """The planned destination geom: the Reader's table (D1's landing surface, S3's support) and no hit."""
        g = self.names.index(geom)
        self.dest_geom = geom
        self.ignore.add(g)
        if self.r2:
            self.r2.dst = g
            self.r2.landing.add(g)

    def _target_point(self, ctx, dest):
        """(x, y, z of the floor it is set on) MuJoCo: a shelf's centre or a door bin's floor centre."""
        if dest in self.bins:
            x, y = fridge.bin_centre(ctx.w, self.unit, self.source, dest, self.door_deg)
            return x, y, fridge.bin_floor(ctx.w, self.unit, dest)
        return fridge.insert_point(ctx.w, self.unit, int(ctx.w.s["entities"][self.target].get("shelf") or 0))

    def _aim(self, ctx):
        dest = ctx.args.get("destination")
        if dest == self.unit or dest in self.bins:
            return list(self._target_point(ctx, dest)[:2])
        return super()._aim(ctx)

    # ----- the side-grasp controller --------------------------------------------------------------------------------
    def _grasp_z(self, ctx):
        """Pads at grasp_frac of the item's height above HOUSE's base of it, plus z_err."""
        return geometry.height_m(ctx.w.s, self.target) + self.grasp * mcommon.dims(ctx.w.ent(self.target))[2] + \
            self.z_err

    def _approach(self, ctx, plan, acc):
        if ctx.args["target"] in (self.unit,) + tuple(self.bins):
            x, y = fridge.outside_point(ctx.w, self.unit, self.target)
            self._go(acc, x, y, self.travel)
        else:
            super()._approach(ctx, plan, acc)

    def _place(self, ctx, plan, acc):
        dest = plan["destination"]
        if dest != self.unit and dest not in self.bins:
            return super()._place(ctx, plan, acc)
        h = mcommon.dims(ctx.w.ent(self.target))[2]
        x, y, z = self._target_point(ctx, dest)
        zp = z + V("pad_clear_m") + self.z_err + self.h_open + self.grasp * h
        if dest in self.bins:
            self._set_dest(dest)
            self._go(acc, x, y, self.travel)
            self._go(acc, x, y, zp)
            self._release(acc, x, y, zp)
            self._go(acc, x, y, self.travel)
        else:
            self.shelf = int(ctx.w.ent(self.target).get("shelf") or 0)
            self._set_dest("{}_shelf_{}".format(self.unit, self.shelf))
            ox, oy = fridge.outside_point(ctx.w, self.unit, self.target)
            self._go(acc, ox, oy, self.travel)
            self._go(acc, ox, oy, zp)
            self._go(acc, x, y, zp)                     # in along the fridge's depth
            self._release(acc, x, y, zp)
            self._go(acc, ox, oy, zp)                   # back out, the pads open
            self._go(acc, ox, oy, self.travel)
        self._go(acc, *self.d.ctrl[:3], None, V("settle_s"))
        waited = 0.0
        while self._speed() >= V("rest_speed_mps") and waited < V("settle_max_s"):
            self._go(acc, *self.d.ctrl[:3], None, 0.1)
            waited += 0.1

    def _release(self, acc, x, y, z):
        self._go(acc, x, y, z, None, V("hold_s"))
        self._go(acc, x, y, z, self.open_q, V("release_s"))

    # ----- measuring ------------------------------------------------------------------------------------------------
    def _acc(self):
        return dict(super()._acc(), h1={})

    def _measure(self, acc):
        super()._measure(acc)
        h1_speeds(self.d, self.robot, self.unit_geoms, self.names, acc["h1"])

    def _facts(self, acc):
        out = super()._facts(acc)
        rest = lambda n: bridge.fridge_rest(n, self.unit, self.bins, self.shelf)      # noqa: E731
        out["rest_on"] = sorted({rest(n) for n in out["rest_on"]})
        landing = {}
        for n, v in out["landing"].items():
            landing[rest(n)] = max(landing.get(rest(n), 0.0), v)
        out["landing"] = dict(sorted(landing.items()))
        out["hits"] = sorted({bridge.fridge_struck(n, self.unit, self.bins) for n in out["hits"]})
        out["h1_mps"] = {k: round(v, 6) for k, v in sorted(acc.get("h1", {}).items())}
        return out


def h1_speeds(d, robot, unit_geoms, names, into):
    """H1's reading of one step: for each contact of a robot geom with a fridge geom, its approach speed along the
    normal (-efc_vel at the contact's first row, the Reader's convention), kept as the largest per fridge geom name."""
    for i in range(d.ncon):
        g1, g2 = int(d.contact.geom1[i]), int(d.contact.geom2[i])
        for a, b in ((g1, g2), (g2, g1)):
            if a in robot and b in unit_geoms:
                adr = int(d.contact.efc_address[i])
                vn = -float(d.efc_vel[adr]) if adr >= 0 else 0.0
                into[names[b]] = max(into.get(names[b], 0.0), vn)
