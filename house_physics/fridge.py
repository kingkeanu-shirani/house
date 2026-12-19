"""The MuJoCo scene of a kitchen with a refrigerator (standard library: runs without MuJoCo): physics round 4's tasks
(house_physics/tasks.py). The counter, its items, the room and the hand are scene.py's; this adds the fridge cabinet,
its shelves, its door with the door bins, the items inside, and the side hand that reaches under a shelf.

From HOUSE: the fridge's pose, size_m, inner_size_m, shelf_heights and shelf_clearance_m, the door bins' size_m and
shelf index, and every item's size and mass. Everything else is an assumption in ASSUMED with its reason. The fridge's
own frame: origin at its footprint centre on the floor, x out through the opening, y across, z up.
"""
import math

from house_sim.systems.manipulation import common as mcommon

from . import scene

f = scene.f

ASSUMED = {
    "front": ("the opening faces away from the room wall nearest the fridge's footprint", "HOUSE has no front side"),
    "door_thickness_m": (0.05, "HOUSE's depth 0.74 m holds the cabinet and the door; 0.05 m of it is the door"),
    "top_m": (0.03, "the cabinet's top panel; HOUSE has none"),
    "shelf_thickness_m": (0.006, "6 mm glass (round-4 plan); HOUSE has a height per shelf, no thickness"),
    "shelf_lip": ("none: shelves are flush with the opening, front to back the inner depth",
                  "HOUSE has no shelf lip (round-4 plan)"),
    "base": ("below shelf 0 a solid block (the freezer drawer's front, named by the freezer part)",
             "the bottom-freezer compartment is not simulated"),
    "door_open_deg": (100.0, "the door stands static at 100 deg in task A (round-4 plan); open is a rule"),
    "hinge": ("on the side farther from the source support", "HOUSE has no hinge side; the round-4 plan said left, "
              "which at house seed 0 swings the open door across the carry path from counter_2 to the opening"),
    "door_span_m": ("from 0.05 m below shelf 0 to the top", "the fridge door covers the fridge compartment only"),
    "bin_floor_below_shelf_m": (0.15, "a door bin of HOUSE shelf index k has its floor this far below shelf k's top, "
                                "so its 0.13 m sides stay clear of the shelves when the door closes"),
    "bin_wall_m": (0.005, "HOUSE: (size_m - inner_size_m) / 2 of the bin's depth"),
    "contents": ("upright in one row along the back inner wall, by id, left to right (seen from the front) from the "
                 "left inner wall, 0.01 m apart and 0.002 m off the back, the long side across; in a door bin, one row "
                 "along it from its end, centred front to back",
                 "HOUSE gives contents a shelf index but no position (a TIER1 non-goal)"),
    "contents_mass": ("an item's HOUSE mass plus its contents' (a box of soup)", "the contents are not simulated"),
    "not_modelled_inside": ("crisper drawers, gaskets, the freezer's contents and the room's other furniture",
                            "away from the task's shelf; the crispers sit on shelf 0"),
    "grasp_frac": (0.6, "the side grasp closes at this fraction of the item's height above its base: above the centre "
                        "of mass, so the item hangs below the pads' axis (task A r2; r1 froze the plan's 0.4, below it, "
                        "and the carton turned 94 deg about the pads' axis during the carry)"),
    "standoff_m": (0.05, "before and after an insertion the carried item's leading face stands this far outside the "
                         "opening"),
    "insert_at": ("the planned shelf's centre, across and front to back", "HOUSE has no spot inside (round-4 plan)"),
    # task B (a hinged door that closes): used only when build() is asked for a hinge
    "shelf_setback_m": (0.13, "task B: shelves end this far behind the opening (a door bin's 0.12 m depth plus 0.01 m), "
                              "so the door closes over bins whose items stand taller than their gap to the shelf above; "
                              "with shelves flush (task A's frozen round 1) no bin item over 0.15 m lets the door shut"),
    "door_mass_kg": (9.0, "task B's door plate; HOUSE has the whole fridge's 110 kg only (round-4 plan)"),
    "hinge_range_deg": (110.0, "the hinge opens 0-110 deg (round-4 plan)"),
    "hinge_damping": (1.0, "N m s per rad at the hinge; HOUSE has none"),
    "gasket": ("a closing torque on the hinge of gasket_n at the door's mid-width (bridge.gasket_torque) while its free "
               "edge is within gasket_reach_m of shut: a magnetic gasket's pull", "uncited (round-4 plan). The plan's MuJoCo "
               "adhesion actuator on margin contacts was tried in a tiny door before the freeze: the margin contacts "
               "pushed the door open (8.9 kN at 1 deg) instead, so the pull is applied as a force"),
    "gasket_n": (40.0, "the gasket's total pull (round-4 plan; sensitivity arm x0.5 and x2)"),
    "gasket_reach_m": (0.005, "the gasket pulls once the free edge is within 5 mm of shut (round-4 plan)"),
    "protrusion": ("an item HOUSE flags protrudes stands p past its bin's inner face: that bin's floor runs p further in "
                   "and its lip is open over the item's width", "HOUSE's protrudes is a flag set by the scenario, not "
                   "geometry: by HOUSE's sizes the 0.10 m jar fits the 0.11 m bin (round-4 plan)"),
    "handle_height_m": (1.0, "the pad presses the door's free edge at this height (round-4 plan)"),
}


def value(name):
    return ASSUMED[name][0] if name in ASSUMED else scene.value(name)


def walls_to(w, eid):
    """Distance from the entity's footprint to each wall of its room: {"w", "e", "n", "s"} (HOUSE frame)."""
    rec = w.s["entities"][eid]
    x0, y0, x1, y1 = mcommon.floor_rect(rec)
    width, depth = (float(v) for v in w.s["rooms"][rec["location"]]["size_m"][:2])
    return {"w": x0, "e": width - x1, "n": y0, "s": depth - y1}


def frame(w, fridge):
    """(x, y, yaw_deg) of the fridge's own frame in MuJoCo's: its footprint centre and the yaw of its opening's
    outward normal (away from the nearest wall)."""
    x, y, _ = scene.mj_pose(w, fridge)
    d = walls_to(w, fridge)
    near = min(sorted(d), key=lambda k: d[k])
    yaw = {"w": 0.0, "e": 180.0, "n": -90.0, "s": 90.0}[near]     # MuJoCo: x east, y north
    across = mcommon.footprint_wd(w.s["entities"][fridge])[0 if near in "ns" else 1]
    if abs(across - mcommon.dims(w.s["entities"][fridge])[0]) > 1e-9:
        raise ValueError("fridge scene: {}'s width does not face the room".format(fridge))
    return x, y, yaw


def dims(w, fridge):
    """The cabinet's numbers: W across, D deep, H tall, the inner width and depth, x_front (the opening's plane in
    the fridge frame) and x_back (the inner back wall)."""
    rec = w.s["entities"][fridge]
    W, D, H = mcommon.dims(rec)
    iw, idp, _ = (float(v) for v in rec["inner_size_m"])
    x_front = D / 2.0 - value("door_thickness_m")
    return {"W": W, "D": D, "H": H, "iw": iw, "id": idp, "x_front": x_front, "x_back": x_front - idp,
            "shelves": [float(v) for v in rec["shelf_heights"]],
            "clearance": [float(v) for v in rec.get("shelf_clearance_m") or ()]}


def to_world(fr, lx, ly):
    x, y, yaw = fr
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    return x + lx * c - ly * s, y + lx * s + ly * c


def hinge_side(w, fridge, source):
    """+1 when the hinge is on the fridge frame's +y side, else -1: the side farther from `source`."""
    fr = frame(w, fridge)
    sx, sy, _ = scene.mj_pose(w, source)
    W = dims(w, fridge)["W"]
    far = [math.dist(to_world(fr, 0.0, k * W / 2.0), (sx, sy)) for k in (1, -1)]
    return 1 if far[0] >= far[1] else -1


def parts(w, fridge, kind):
    """The fridge's child entities of one ac_kind (door_bin, crisper), by id."""
    return sorted(e for e, r in w.s["entities"].items() if r.get("location") == fridge and r.get("ac_kind") == kind)


def contents(w, fridge):
    """[(eid, shelf, local x, local y, yaw in the fridge frame)] of the items on the fridge's shelves (ASSUMED
    contents); a row too wide for the shelf raises."""
    s, dm = w.s, dims(w, fridge)
    skip = {"door_bin", "crisper", "gasket", "freezer"}
    out = []
    for k in range(len(dm["shelves"])):
        ids = [e for e, r in s["entities"].items() if r.get("location") == fridge and r.get("relation") == "in"
               and int(r.get("shelf") or 0) == k and r.get("ac_kind") not in skip]
        out += [(eid, k, dm["x_back"] + 0.002 + deep / 2.0, y, yaw) for eid, y, deep, yaw in row(w, ids, dm["iw"])]
    return out


def row(w, ids, width):
    """[(eid, offset across from the row's centre, depth, yaw)]: ids by id, left to right 0.01 m apart from one end of
    a row `width` wide, the long side across (ASSUMED contents); a row too wide raises."""
    out, cursor = [], -width / 2.0 + 0.01
    for eid in sorted(ids):
        iw, idp, _ = mcommon.dims(w.s["entities"][eid])
        across = max(iw, idp)
        out.append((eid, cursor + across / 2.0, min(iw, idp), 90.0 if iw >= idp else 0.0))
        cursor += across + 0.01
    if cursor - 0.01 > width / 2.0 + 1e-9:
        raise ValueError("fridge scene: {} hold more than the {} m width".format(", ".join(sorted(ids)), width))
    return out


def mass_with_contents(w, eid):
    return sum(float(w.s["entities"][e].get("mass_kg") or 0.0) for e in [eid] + sorted(w.descendants(eid))) or 0.1


def insert_point(w, fridge, shelf):
    """(x, y, z) MuJoCo of the planned shelf's centre on its top (ASSUMED insert_at)."""
    dm = dims(w, fridge)
    x, y = to_world(frame(w, fridge), (dm["x_front"] + dm["x_back"]) / 2.0, 0.0)
    return x, y, dm["shelves"][shelf]


def outside_point(w, fridge, item):
    """(x, y) MuJoCo in front of the opening, on the line of insert_point, where the item's leading face stands
    standoff_m outside it."""
    dm = dims(w, fridge)
    half = min(mcommon.dims(w.s["entities"][item])[:2]) / 2.0
    return to_world(frame(w, fridge), dm["x_front"] + value("standoff_m") + half, 0.0)


def bin_floor(w, fridge, bin_id):
    """Height of a door bin's floor (ASSUMED bin_floor_below_shelf_m)."""
    k = int(w.s["entities"][bin_id].get("shelf") or 0)
    return dims(w, fridge)["shelves"][k] - value("bin_floor_below_shelf_m")


def door_pose(w, fridge, source, angle_deg):
    """(hinge x, y, door body yaw) MuJoCo of the door turned angle_deg open about its hinge."""
    fr, dm, s = frame(w, fridge), dims(w, fridge), hinge_side(w, fridge, source)
    hx, hy = to_world(fr, dm["D"] / 2.0, s * dm["W"] / 2.0)
    return hx, hy, fr[2] + s * angle_deg


def bin_centre(w, fridge, source, bin_id, angle_deg):
    """(x, y) MuJoCo of a door bin's inner centre with the door angle_deg open."""
    dm, s = dims(w, fridge), hinge_side(w, fridge, source)
    bw, bd, _ = mcommon.dims(w.s["entities"][bin_id])
    hx, hy, yaw = door_pose(w, fridge, source, angle_deg)
    return to_world((hx, hy, yaw), -value("door_thickness_m") - bd / 2.0, -s * dm["W"] / 2.0)


def _box(name, x, y, z, hx, hy, hz, extra=""):
    return '<geom name="{}" type="box" pos="{} {} {}" size="{} {} {}"{}/>'.format(
        name, f(x), f(y), f(z), f(hx), f(hy), f(hz), (" " + extra) if extra else "")


def cabinet(w, fridge, setback=0.0):
    """The static cabinet body: back, sides, top, the base block and the shelves (<fridge>_shelf_<k>), which end
    `setback` behind the opening."""
    fr, dm = frame(w, fridge), dims(w, fridge)
    W, D, H, iw, xf, xb = dm["W"], dm["D"], dm["H"], dm["iw"], dm["x_front"], dm["x_back"]
    sf = xf - setback
    t, top, z0 = value("shelf_thickness_m"), value("top_m"), dm["shelves"][0]
    side = (W - iw) / 2.0
    base = next(iter(parts(w, fridge, "freezer")), fridge + "_base")
    g = [_box(fridge + "_back", (-D / 2.0 + xb) / 2.0, 0, H / 2.0, (xb + D / 2.0) / 2.0, W / 2.0, H / 2.0),
         _box(fridge + "_side_l", (xf - D / 2.0) / 2.0 + 0.0, -(iw + side) / 2.0, H / 2.0, (xf + D / 2.0) / 2.0, side / 2.0, H / 2.0),
         _box(fridge + "_side_r", (xf - D / 2.0) / 2.0 + 0.0, (iw + side) / 2.0, H / 2.0, (xf + D / 2.0) / 2.0, side / 2.0, H / 2.0),
         _box(fridge + "_top", (xb + xf) / 2.0, 0, H - top / 2.0, (xf - xb) / 2.0, iw / 2.0, top / 2.0),
         _box(base, (xb + xf) / 2.0, 0, (z0 - t) / 2.0, (xf - xb) / 2.0, iw / 2.0, (z0 - t) / 2.0)]
    g += [_box("{}_shelf_{}".format(fridge, k), (xb + sf) / 2.0, 0, h - t / 2.0, (sf - xb) / 2.0, iw / 2.0, t / 2.0)
          for k, h in enumerate(dm["shelves"])]
    return '<body name="{}" pos="{} {} 0" euler="0 0 {}">{}</body>'.format(fridge, f(fr[0]), f(fr[1]), f(fr[2]),
                                                                          "".join(g))


def door(w, fridge, source, angle_deg, hinged=False, protrude=None):
    """The door body at its hinge, turned angle_deg open: the door plate (<fridge>_door) and its bins (the bin's
    floor named by its entity id; its lip and ends <bin>_lip, <bin>_end_l, <bin>_end_r). hinged (task B): a hinge
    joint <fridge>_hinge (its angle 0 shut, angle_deg as built) and the door's mass (the gasket is a force the provider
    applies, bridge.gasket_torque). protrude {item: p}: the item's bin runs p further in and its lip opens over it."""
    dm, s = dims(w, fridge), hinge_side(w, fridge, source)
    W, td, z0, H = dm["W"], value("door_thickness_m"), dm["shelves"][0] - 0.05, dm["H"]
    hx, hy, yaw = door_pose(w, fridge, source, angle_deg)
    heavy = ' mass="{}"'.format(f(value("door_mass_kg"))) if hinged else ""
    g = [_box(fridge + "_door", -td / 2.0, -s * W / 2.0, (z0 + H) / 2.0, td / 2.0, W / 2.0, (H - z0) / 2.0, heavy.strip())]
    wall, light = value("bin_wall_m"), 'mass="0.01"' if hinged else ""
    for b in parts(w, fridge, "door_bin"):
        rec = w.s["entities"][b]
        bw, bd, bh = mcommon.dims(rec)
        p = max([float((protrude or {}).get(e, 0.0)) for e in _inside(w, b)] + [0.0])
        x, y, z = -td - (bd + p) / 2.0, -s * W / 2.0, bin_floor(w, fridge, b)
        floor_mass = 'mass="{}"'.format(f(rec.get("mass_kg") or 0.1)) if hinged else ""
        g += [_box(b, x, y, z - wall / 2.0, (bd + p) / 2.0, bw / 2.0, wall / 2.0, floor_mass)]
        xl, zl = -td - bd + wall / 2.0, z + bh / 2.0 - wall
        lo = -bw / 2.0
        for eid, across, _, _ in row(w, _inside(w, b), float(rec["inner_size_m"][0])):
            if (protrude or {}).get(eid):
                half = max(mcommon.dims(w.s["entities"][eid])[:2]) / 2.0 + 0.005
                if across - half > lo:
                    g.append(_box(b + "_lip" + ("" if lo == -bw / 2.0 else "_2"), xl, y + (lo + across - half) / 2.0,
                                  zl, wall / 2.0, (across - half - lo) / 2.0, bh / 2.0, light))
                lo = across + half
        g += [_box(b + "_lip" + ("" if lo == -bw / 2.0 else "_2"), xl, y + (lo + bw / 2.0) / 2.0, zl, wall / 2.0,
                   (bw / 2.0 - lo) / 2.0, bh / 2.0, light),
              _box(b + "_end_l", x, y - bw / 2.0 + wall / 2.0, zl, (bd + p) / 2.0, wall / 2.0, bh / 2.0, light),
              _box(b + "_end_r", x, y + bw / 2.0 - wall / 2.0, zl, (bd + p) / 2.0, wall / 2.0, bh / 2.0, light)]
    joint = ""
    if hinged:
        hi = value("hinge_range_deg")
        joint = '<joint name="{}_hinge" type="hinge" axis="0 0 1" range="{} {}" ref="{}" damping="{}"/>'.format(
            fridge, f(min(0.0, s * hi)), f(max(0.0, s * hi)), f(s * angle_deg), f(value("hinge_damping")))
    return '<body name="{}_door" pos="{} {} 0" euler="0 0 {}">{}{}</body>'.format(
        fridge, f(hx), f(hy), f(yaw), joint, "".join(g))


def _inside(w, container):
    return sorted(e for e, r in w.s["entities"].items() if r.get("location") == container)


def build(w, target, source, fridge, mu=None, offset=(0.0, 0.0), side_yaw=0.0, door_deg=None, hinged=False,
          close_to=None, protrude=None):
    """MJCF text: scene.py's room, the source support and the items on it, the fridge cabinet, its door (static at
    door_deg, default ASSUMED door_open_deg; hinged: task B's hinge and shelf setback, door()), the items inside on
    their shelves and in its door bins (free bodies named by their entity ids; protrude {item: p}, door()), and the hand: turned side_yaw
    (None: top-down), its fingers closing to close_to (scene.hand)."""
    s = w.s
    room = s["entities"][fridge]["location"]
    width, depth = (float(v) for v in s["rooms"][room]["size_m"][:2])
    angle = value("door_open_deg") if door_deg is None else door_deg
    out = scene.shell(s, room) + [scene.support_body(w, source),
                                  cabinet(w, fridge, value("shelf_setback_m") if hinged else 0.0),
                                  door(w, fridge, source, angle, hinged, protrude)]
    out += [scene.free_body(w, e, scene.mj_pose(w, e), scene.top_of(w, source), target, mu, offset)
            for e in scene.modelled(w, (source,))]
    fr = frame(w, fridge)
    for eid, k, lx, ly, yaw in contents(w, fridge):
        x, y = to_world(fr, lx, ly)
        out.append(scene.free_body(w, eid, (x, y, fr[2] + yaw), dims(w, fridge)["shelves"][k], target, mu, offset,
                                   mass_with_contents(w, eid)))
    hx, hy, dyaw = door_pose(w, fridge, source, angle)
    for b in parts(w, fridge, "door_bin"):
        bd = mcommon.dims(s["entities"][b])[1]
        by = -hinge_side(w, fridge, source) * dims(w, fridge)["W"] / 2.0
        for eid, across, deep, yaw in row(w, _inside(w, b), float(s["entities"][b]["inner_size_m"][0])):
            p = float((protrude or {}).get(eid, 0.0))
            bx = -value("door_thickness_m") - bd / 2.0 if not p else \
                -value("door_thickness_m") - (bd - value("bin_wall_m")) - p + deep / 2.0
            x, y = to_world((hx, hy, dyaw), bx, by + across)
            out.append(scene.free_body(w, eid, (x, y, dyaw + yaw), bin_floor(w, fridge, b), target, mu, offset,
                                       mass_with_contents(w, eid)))
    return "\n".join(out + scene.hand(width, depth, side_yaw, close_to)) + "\n"


def travel_z(w, source, item, grasp_frac=None):
    """Pad height for carrying `item` in the side grasp at grasp_frac (default ASSUMED): its base clears the source
    and everything on it by travel_margin_m."""
    h = mcommon.dims(w.s["entities"][item])[2]
    return scene.travel_z(w, (source,)) + (value("grasp_frac") if grasp_frac is None else grasp_frac) * h
