"""The MuJoCo scene of one HOUSE room, built only from HOUSE's own world data (standard library: runs without MuJoCo).

From HOUSE: every position (manipulation world_pose), size (size_m), mass (mass_kg), height (geometry.height_m plus
the support's surface height) and the target's friction (kernel Phys mu). Everything else is an assumption and lives
in ASSUMED with the reason, so a result can say which numbers it rests on. Frames: HOUSE's room frame is x east,
y south, heights up; MuJoCo's is x east, y north, z up, so y_mj = -y and yaw_mj = -yaw.
"""
import hashlib
import math

from house_sim.kernel import geometry
from house_sim.kernel.phys import props as kprops, support as ksupport
from house_sim.systems.manipulation import common as mcommon

# name -> (value, why). The controller (provider.py) reads its numbers from here too.
ASSUMED = {
    "timestep_s": (0.002, "MuJoCo probe: robust cases agree at 1, 2 and 4 ms; cases near a failure boundary do not"),
    "integrator": ("implicitfast", "MuJoCo probe"),
    "cone": ("elliptic", "MuJoCo probe"),
    "impratio": (10, "MuJoCo probe: with the default 1 a 20 N grasp creeps 144 mm in 10 s and loses the plate"),
    "shape": ("square footprint: upright cylinder of diameter size_m[0]; else a box of size_m",
              "HOUSE has boxes only (no rim, foot ring or wall thickness)"),
    "friction": ("every contact of the target uses the target's HOUSE mu (priority 1); other pairs MuJoCo's 1.0",
                 "MuJoCo takes one coefficient per contact; HOUSE's pair values for the plate are 0.45-0.55"),
    "torsional_rolling": ((0.005, 0.0001), "MuJoCo defaults; HOUSE has none"),
    "condim_target": (4, "sliding plus torsional friction (MuJoCo probe)"),
    "contact_softness": ("MuJoCo default solref/solimp", "HOUSE has no stiffness; ceramic on stone is stiffer"),
    "inertia": ("solid body of HOUSE's mass", "a real plate's mass sits nearer the rim"),
    "supports_fixed": (True, "the source and destination are static; HOUSE has table_1 movable at 20 kg"),
    "walls": ("the room's four walls: static boxes standing outside its size_m, as tall as its ceiling_m (HOUSE), "
              "0.1 m thick", "HOUSE rooms are rectangles without wall thickness; without walls a pad passed through "
                             "the wall at HOUSE's own plate spot and the run passed (critic-honesty/probe_default_spot.txt)"),
    "not_modelled": ("other furniture, items on other supports, the robot's body, arm, base and legs",
                     "the hand is a gantry; the walk itself stays HOUSE's rule"),
    "hand": ("gantry: slide x/y/z, kp 2000 N/m, kv 120, +-150 N, gravity compensated, no reach limit",
             "MuJoCo probe; HOUSE has no arm kinematics"),
    "fingers": ("two pads 3 x 1 x 2 cm closing along MuJoCo y, one actuator kp 2000 kv 40 coupled by a joint "
                "equality of solref 0.004 1 (twice the timestep); the links above the pads stand 4 mm back, so they "
                "touch a grasped item only when the pads sink in more than 4 mm (at firm 90 N the pads sink 4.5 mm "
                "and the links carry 5.5 N of each side's 90 N: the squeeze is measured over pads and links)",
                "MuJoCo probe (coupled variant, recommended there); with the default equality solref 0.02 a 180 N "
                "squeeze opened a 3.8 cm left/right asymmetry (probe_pad_force)"),
    "pad_force": ("per pad: the HOUSE GRIP_MODES cap of the commanded grip, at most the hand's hardware limit",
                  "HOUSE's own grip model assumes 4 contacts and an adaptive squeeze (4.6 N for the plate)"),
    "pad_clear_m": (0.0025, "planned gap between the pad bottoms and the surface under the item"),
    "open_extra_m": (0.045, "open pads stand this far outside the item's radius"),
    "close_to_m": (0.01, "the close target is the finger joints' lower limit (fully closed), so the grip actuator "
                         "saturates at the commanded force (provider checks it can); it was 35 mm inside the item's "
                         "radius, and the squeeze then stopped at 5 N (gentle) and 16 N (normal, firm) per pad, below "
                         "the commanded caps (design/probe_pad_force_before.txt)"),
    "travel_margin_m": (0.05, "transfers happen this high above the highest modelled top"),
    "peak_accel_mps2": (1.0, "smoothstep transfers, duration max(1 s, sqrt(6 D / a)): the MuJoCo probe's carry"),
    "squeeze_s": (0.4, "MuJoCo probe"), "close_s": (0.6, "MuJoCo probe"), "hold_s": (0.3, "MuJoCo probe"),
    "release_s": (0.5, "MuJoCo probe"), "settle_s": (1.0, "MuJoCo probe"),
    "settle_max_s": (3.0, "extra settling until the target is at rest, at most this long"),
    "rest_speed_mps": (0.01, "at rest below this speed"),
    "tilt_wrist": ("task C: the fingers and the palm (r2; r1 left the palm on the hand) hang from a hinge about MuJoCo x through the pads, +-150 deg, damping 0.5 N m s, position servo kp 60 "
                   "N m/rad, kv 4, +-15 N m", "the gantry has no wrist; a carton held at its centre needs about 1 N m"),
    "moved_m": (0.01, "an item that moves more than this during a simulated verb was struck by the robot or what it "
                      "carries: a HOUSE collision"),
    "pose_tol_m": (0.01, "HOUSE's spot of the target and the measured one agree within this; more is a disagreement"),
    "upright_deg": (10.0, "tilted at or above this angle"),
    "landing": ("v_down^2 / 2 g when a contact with a non-robot geom begins", "an equivalent free-fall height; "
                "HOUSE's own rule then applies the landing hardness and the item's drop tolerance"),
}

# round 2's pre-registered sensitivity arms (prereg_round2.json sensitivity_arm.arms), applied by provider.apply_arm
ARMS = {"dt1": "timestep 0.001 s", "tor0025": "the target's torsional coefficient 0.0025 m",
        "tor001": "the target's torsional coefficient 0.01 m",
        "solref001": "every geom's contact solref time constant 0.02 -> 0.01 s (the fingers' equality unchanged)",
        "links_off": "robot_link_l/_r non-colliding (contype = conaffinity = 0)"}


def value(name):
    return ASSUMED[name][0]


def f(v):
    return repr(float(v))


def mj_pose(w, eid):
    """(x, y, yaw_deg) of an entity's centre in MuJoCo's frame."""
    _, x, y, yaw = mcommon.world_pose(w, eid)
    return float(x), -float(y), -float(yaw)


def top_of(w, eid):
    """Height of an entity's top surface: its base height plus its surface height."""
    rec = w.s["entities"][eid]
    return geometry.height_m(w.s, eid) + ksupport.surface_height(rec)


def is_round(rec):
    wd = mcommon.dims(rec)
    return abs(wd[0] - wd[1]) < 1e-9


def modelled(w, supports):
    """The items the scene simulates: everything resting "on" a modelled support at a surface spot."""
    return sorted(e for e, r in w.s["entities"].items()
                  if r.get("location") in supports and r.get("relation") == "on" and isinstance(r.get("spos"), list))


def travel_z(w, supports):
    tops = [top_of(w, e) for e in tuple(supports) + tuple(modelled(w, supports))]
    return max(tops) + value("travel_margin_m")


def _geom(eid, rec, extra=""):
    wd, dd, hh = mcommon.dims(rec)
    if is_round(rec):
        shape = 'type="cylinder" size="{} {}"'.format(f(wd / 2.0), f(hh / 2.0))
    else:
        shape = 'type="box" size="{} {} {}"'.format(f(wd / 2.0), f(dd / 2.0), f(hh / 2.0))
    return '<geom name="{}" {} {}/>'.format(eid, shape, extra)


def build(w, target, supports, mu=None, offset=(0.0, 0.0)):
    """MJCF text: the floor of the supports' room (named by the room id), its walls (<room>_wall_n, _s, _w, _e: static,
    so a robot touching one is a hit), the supports as static geoms, every item on
    them as a free body (named by its entity id), the target with friction mu (default HOUSE's) moved by `offset`
    (MuJoCo x, y metres: an error the controller does not know), and the gantry hand (geoms named robot_*)."""
    s = w.s
    room = s["entities"][supports[0]]["location"]
    width, depth = (float(v) for v in s["rooms"][room]["size_m"][:2])
    out = shell(s, room)
    out += [support_body(w, eid) for eid in supports]
    out += [free_body(w, eid, mj_pose(w, eid), geometry.height_m(s, eid), target, mu, offset)
            for eid in modelled(w, supports)]
    return "\n".join(out + hand(width, depth)) + "\n"


def support_body(w, eid):
    """A static support (named by its entity id) of HOUSE's size at its HOUSE pose."""
    rec = w.s["entities"][eid]
    x, y, yaw = mj_pose(w, eid)
    base = geometry.height_m(w.s, eid)
    return '<body name="{}" pos="{} {} {}" euler="0 0 {}">{}</body>'.format(
        eid, f(x), f(y), f(base + mcommon.dims(rec)[2] / 2.0), f(yaw), _geom(eid, rec))


def free_body(w, eid, pose, base, target=None, mu=None, offset=(0.0, 0.0), mass=None):
    """A free body (named by its entity id) at pose (MuJoCo x, y, yaw) standing on height `base`; the target gets
    friction mu (default HOUSE's) and is moved by `offset`. mass: default HOUSE's mass_kg."""
    s = w.s
    rec = s["entities"][eid]
    x, y, yaw = pose
    z = base + mcommon.dims(rec)[2] / 2.0
    extra = 'mass="{}"'.format(f(mass or rec.get("mass_kg") or 0.1))
    if eid == target:
        tor, roll = value("torsional_rolling")
        x, y = x + offset[0], y + offset[1]
        m = kprops.props(s, eid).mu if mu is None else mu
        extra += ' friction="{} {} {}" priority="1" condim="{}"'.format(f(m), tor, roll, value("condim_target"))
    return '<body name="{}" pos="{} {} {}" euler="0 0 {}"><freejoint name="{}"/>{}</body>'.format(
        eid, f(x), f(y), f(z), f(yaw), eid, _geom(eid, rec, extra))


def shell(s, room):
    """The MJCF head, the room's floor plane (named by the room id) and its walls (<room>_wall_n, _s, _w, _e)."""
    width, depth = (float(v) for v in s["rooms"][room]["size_m"][:2])
    out = ['<mujoco model="house_one_room">', '<compiler autolimits="true" angle="degree"/>',
           '<option timestep="{}" integrator="{}" cone="{}" impratio="{}"/>'.format(
               value("timestep_s"), value("integrator"), value("cone"), value("impratio")),
           "<worldbody>",
           '<light pos="{} {} 3" dir="0 0 -1"/>'.format(f(width / 2), f(-depth / 2)),
           '<geom name="{}" type="plane" pos="{} {} 0" size="{} {} 0.1"/>'.format(
               room, f(width / 2), f(-depth / 2), f(width / 2), f(depth / 2))]
    ceiling, t = s["rooms"][room].get("ceiling_m"), 0.1
    if ceiling:                                     # an outdoor area has no ceiling and no walls
        h = float(ceiling) / 2.0
        for side, cx, cy, hx, hy in (("n", width / 2, t / 2, width / 2 + t, t / 2),
                                     ("s", width / 2, -depth - t / 2, width / 2 + t, t / 2),
                                     ("w", -t / 2, -depth / 2, t / 2, depth / 2),
                                     ("e", width + t / 2, -depth / 2, t / 2, depth / 2)):
            out.append('<geom name="{}_wall_{}" type="box" pos="{} {} {}" size="{} {} {}"/>'.format(
                room, side, f(cx), f(cy), f(h), f(hx), f(hy), f(h)))
    return out


def hand(width, depth, side_yaw=None, close_to=None, tilt=False):
    """The gantry hand and the rest of the MJCF (it closes the document). side_yaw None: top-down, the palm 0.15 m
    above the pads; a yaw in degrees: the side hand of house_physics/fridge.py, the same pads, links and palm turned
    so the palm stands 0.15 m beside the pads, toward MuJoCo yaw side_yaw (0 = +x), the pads still closing across.
    close_to: the fingers' lower joint limit (default ASSUMED close_to_m). tilt (task C): the fingers hang from a wrist
    hinge robot_tilt about MuJoCo x through the pads, driven by a fifth actuator robot_at (ASSUMED tilt_wrist)."""
    q = value("close_to_m") if close_to is None else close_to
    wrist = [] if side_yaw is None else ['<body name="robot_yaw" euler="0 0 {}">'.format(f(side_yaw)),
                                         '<body name="robot_wrist" euler="0 90 0">']
    # round 4 task C r2: the palm tilts with the fingers (in r1 it stayed on the hand body and the links jammed on it)
    tilted = ['<geom name="robot_hub" type="sphere" size="0.01" mass="0.05" contype="0" conaffinity="0"/>',
              '<body name="robot_tilt_body"><joint name="robot_tilt" type="hinge" axis="1 0 0" range="-150 150" '
              'damping="0.5"/>'] if tilt else []
    return ['<body name="robot_hand" gravcomp="1">',
            '<joint name="robot_x" type="slide" axis="1 0 0" range="0 {}"/>'.format(f(width)),
            '<joint name="robot_y" type="slide" axis="0 1 0" range="{} 0"/>'.format(f(-depth)),
            '<joint name="robot_z" type="slide" axis="0 0 1" range="0.3 2.0"/>'] + wrist + tilted + [
            '<geom name="robot_palm" type="box" pos="0 0 0.15" size="0.03 0.21 0.01" mass="2"/>'] + [
            '<body name="robot_finger_l" gravcomp="1">',
            '<joint name="robot_fl" type="slide" axis="0 -1 0" range="{} 0.3"/>'.format(f(q)),
            '<geom name="robot_pad_l" type="box" pos="0 0 0.01" size="0.015 0.005 0.01" mass="0.05"/>',
            '<geom name="robot_link_l" type="box" pos="0 -0.004 0.08" size="0.01 0.005 0.06" mass="0.05"/></body>',
            '<body name="robot_finger_r" gravcomp="1">',
            '<joint name="robot_fr" type="slide" axis="0 1 0" range="{} 0.3"/>'.format(f(q)),
            '<geom name="robot_pad_r" type="box" pos="0 0 0.01" size="0.015 0.005 0.01" mass="0.05"/>',
            '<geom name="robot_link_r" type="box" pos="0 0.004 0.08" size="0.01 0.005 0.06" mass="0.05"/></body>'] + [
            "</body>"] * (len(wrist) + (1 if tilt else 0) + 1) + ["</worldbody>",
            '<equality><joint joint1="robot_fr" joint2="robot_fl" polycoef="0 1 0 0 0" solref="0.004 1"/></equality>',
            "<actuator>",
            '<position name="robot_ax" joint="robot_x" kp="2000" kv="120" forcerange="-150 150"/>',
            '<position name="robot_ay" joint="robot_y" kp="2000" kv="120" forcerange="-150 150"/>',
            '<position name="robot_az" joint="robot_z" kp="2000" kv="120" forcerange="-150 150"/>',
            '<position name="robot_grip" joint="robot_fl" kp="2000" kv="40" forcerange="-20 20"/>'] + (
            ['<position name="robot_at" joint="robot_tilt" kp="60" kv="4" forcerange="-15 15"/>'] if tilt else []) + [
            "</actuator>", "</mujoco>"]


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def radius(w, eid):
    return mcommon.dims(w.s["entities"][eid])[0] / 2.0


def transfer_s(distance_m):
    """Duration of a smoothstep transfer: peak acceleration 6 D / T^2 at most peak_accel_mps2, never under 1 s."""
    return max(1.0, math.sqrt(6.0 * distance_m / value("peak_accel_mps2")))
