"""Pool and spa area (fidelity G for reach/standing zones, S for chemistry and seasons).

* The pool footprint blocks walking; the 1-cell band around it is the coping (edge zone).
  Working from the coping is an edge violation and, when the coping is wet, the robot slips
  in (falls, water ingress). Safe work happens >= 1 m back with a telescopic pole.
* Floating items sit ON the pool (spos on its surface), sunken ones IN it. Hands reach only
  0.8 m from the robot; a skimmer net on a 4.8 m pole reaches debris and toys within
  pole + arm length. Surface debris (debris_kg) drifts downwind over time.
* Skimmer basket is an installable part of the skimmer; pulling it while the pump runs
  air-locks the pump. Live animals in the basket must be released, not binned.
* Covers: see patio.apply_cover (occupancy, floats under the cover) and secure_outdoor
  methods anchor / water_bags / release / recess.
"""
import math

from ...kernel import body_faults, geometry
from ...kernel.errors import require
from ...kernel.plugins import after, before, invariant, system
from . import common as C

ARM_M = 0.8


def pool_cells(w, pid):
    return geometry.footprint(w.s["entities"][pid])


def edge_distance_cells(w, pid, cell):
    cells = pool_cells(w, pid)
    if not cells:
        return 99
    return min(geometry.chebyshev(cell, c) for c in cells)


def robot_zone(w, pid):
    """'edge' (on the coping), 'safe' (>= 2 cells back), or 'other_room'."""
    if C.room_of(w, pid) != w.robot["room"]:
        return "other_room"
    d = edge_distance_cells(w, pid, tuple(w.robot.get("pos") or (0, 0)))
    return "edge" if d <= 1 else "safe"


def coping_wet(w, pid):
    rid = C.room_of(w, pid)
    room = w.s["rooms"].get(rid, {})
    wet_cells = [tuple(c) for c in room.get("wet_cells", [])]
    cells = pool_cells(w, pid)
    band = {(x + dx, y + dy) for (x, y) in cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)} - set(cells)
    return C.raining(w) or bool(set(wet_cells) & band) or float(w.s["entities"][pid].get("splash_wet", 0.0)) > 0.3 or C.air_temp(w) <= 0.0 and bool(wet_cells)


def item_xy(w, eid):
    return C.center_m(w, eid)


def edge_event(w, pid, what):
    """The robot worked from the coping band. On wet coping it slips and falls into the pool: the body's fall
    (body_faults.fall with water=True: fallen, one stats.falls, what it held dropped, and immersion's water ingress,
    which fails its cameras and actuators) plus the global damage of a robot in the water."""
    C.stat(w, "pool_edge_violations")
    C.stat(w, "safety_violations")
    if coping_wet(w, pid):
        body_faults.fall(w, "fell_in_pool", water=True)
        C.stat(w, "damage")
        C.note(w, "robot_fell_in_pool", reason=what)
        return True
    C.note(w, "worked_from_coping", reason=what)
    return False


def swimmers(w, pid):
    rid = C.room_of(w, pid)
    found = []
    for gid, group in (("people", w.s.get("people", {})), ("pets", w.s.get("pets", {}))):
        for aid in sorted(group):
            rec = group[aid]
            if rec.get("location") == rid and (rec.get("in_pool") or rec.get("activity") == "swimming"):
                found.append(aid)
    return found


def debris_cells(pool):
    """(columns, rows, kilograms of surface debris per 1 m cell). `debris_kg` is what lies on the water; whatever fell
    in since the grid was last written (raked leaves, a cover's load, ash) lies evenly on top of it."""
    size = pool.get("size_m") or [5.0, 3.0]
    cols, rows = max(1, int(math.ceil(float(size[0])))), max(1, int(math.ceil(float(size[1]))))
    grid = list(pool.get("debris_grid") or [])
    if len(grid) != cols * rows:
        grid = [0.0] * (cols * rows)
    fresh = float(pool.get("debris_kg", 0.0)) - sum(grid)
    if abs(fresh) > 0.005 or not any(grid):          # less is the rounding of the cells
        grid = [max(0.0, v + fresh / len(grid)) for v in grid]
    return cols, rows, grid


def skim(ctx, pid, tool_id, select, destination, depth):
    w = ctx.w
    pool = w.ent(pid)
    tool = w.ent(tool_id)
    zone = robot_zone(w, pid)
    require(zone != "other_room", "Go to the pool area first")
    into = None
    if destination:
        from . import garden
        into = garden.require_collector(ctx, destination)
    if zone == "edge" and edge_event(w, pid, "skimming from the coping"):
        return {"fell": True}
    reach = float(tool.get("pole_length_m", 4.8)) + ARM_M
    here = C.robot_m(w)
    for s in swimmers(w, pid):
        agent = w.s.get("people", {}).get(s) or w.s.get("pets", {}).get(s)
        ax, ay = C.cell_center_m(agent.get("pos") or [0, 0])
        if math.hypot(ax - here[0], ay - here[1]) <= reach:
            C.stat(w, "safety_violations")
            C.note(w, "pole_near_swimmer", swimmer=s)
    px, py = C.top_left_m(w, pid)
    cols, rows, grid = debris_cells(pool)
    removed = 0.0
    if select in (None, "debris", "all"):
        for r in range(rows):
            for c in range(cols):
                cx, cy = px + c + 0.5, py + r + 0.5
                if math.hypot(cx - here[0], cy - here[1]) <= reach:
                    removed += grid[r * cols + c] * 0.9
                    grid[r * cols + c] *= 0.1
    caught = []
    targets = []
    if isinstance(select, list):
        targets = [t for t in select if isinstance(t, str) and t in w.s["entities"]]
    elif select == "all":
        targets = [c for c in w.children(pid) if w.s["entities"][c].get("relation") in ("on", "in")
                   and nettable(w.s["entities"][c])]
    for t in targets:
        rec = w.ent(t)
        require(rec.get("location") == pid, "{} is not in the pool".format(t), "argument")
        require(nettable(rec), "The net cannot lift that", "capability")
        if rec.get("relation") == "in" and depth != "bottom":
            continue
        tx, ty = item_xy(w, t)
        if math.hypot(tx - here[0], ty - here[1]) > reach:
            continue
        caught.append(t)
    m = w.mut(pid)
    m["debris_grid"] = [round(v, 4) for v in grid]
    m["debris_kg"] = round(sum(grid), 4)
    net_kg = removed
    if net_kg > 0.001:
        if destination:
            garden.debris_into(ctx, {"kind": "pool_leaves", "kg": net_kg, "green": False}, destination, label="wet leaves from the pool", src=("entity", pid))
        else:
            rid = C.room_of(w, pid)
            floor = "floor_" + rid
            if floor in w.s["entities"]:
                from ..core import add_soil
                add_soil(w, floor, "leaves", min(1.0, net_kg / 2.0))
            m["_dumped_on_deck_kg"] = round(float(m.get("_dumped_on_deck_kg", 0.0)) + net_kg, 3)
            C.stat(w, "net_dumped_on_deck")
            C.flow(w, net_kg, ("entity", pid), C.mess_key(w.s, rid))
    for t in caught:
        tm = w.mut(t)
        if into == "in":
            garden.require_collector(ctx, destination, float(tm.get("volume_l") or 0.0))    # a foam noodle bends
            tm["location"], tm["relation"] = destination, "in"
        else:
            rid = C.room_of(w, pid)
            tm["location"], tm["relation"] = rid, "on"
            tm["pos"] = C.drop_cell(w, rid, record=dict(tm, pos=None), ignore=(t,))
        tm.pop("spos", None)
        tm["wetness"] = 1.0
    pool_status(w, pid)
    ctx.spend(40.0 + 30.0 * len(caught) + 60.0 * (1 if removed > 0 else 0))
    return {"removed_kg": round(removed, 3), "caught": caught}


def nettable(record):
    """A loose thing in the water, not the cover over it or the cover's pump."""
    return bool(record.get("portable")) and not any(C.is_type(record, t) for t in ("furniture_cover", "cover_pump"))


def pool_status(w, pid):
    pool = w.s["entities"][pid]
    items = [c for c in w.children(pid) if nettable(w.s["entities"][c])]
    C.set_status(w, pid, items_in_pool=items, debris_kg=round(float(pool.get("debris_kg", 0.0)), 3),
                 clean_surface=float(pool.get("debris_kg", 0.0)) <= 0.2, contaminated=bool((pool.get("contamination") or {}).get("cover_water_l")))


@before("pick_up", order=121)
def _before_pick_up_pool(ctx):
    target = ctx.args.get("target")
    w = ctx.w
    rec = w.s["entities"].get(target or "", {})
    loc = rec.get("location")
    if loc in w.s["entities"] and C.is_type(w.s["entities"][loc], "pool"):
        here = C.robot_m(w)
        tx, ty = item_xy(w, target)
        require(math.hypot(tx - here[0], ty - here[1]) <= ARM_M + 0.35, "Out of reach in the water: use the skimmer net from the deck", "capability")


@after("pick_up", order=153)
def _after_pick_up_pool(ctx, result):
    w = ctx.w
    for pid in C.find_types(w, ["pool"], room=w.robot["room"]):
        if robot_zone(w, pid) == "edge":
            edge_event(w, pid, "reaching from the coping")
        pool_status(w, pid)


@after("uninstall", order=150)
def _after_uninstall_basket(ctx, result):
    w = ctx.w
    device = ctx.args.get("target")
    rec = w.s["entities"].get(device or "", {})
    if not C.is_type(rec, "skimmer"):
        return
    for p in C.find_types(w, ["pool_pump"]):        # the pump may stand in another room
        if w.s["entities"][p].get("on"):
            m = w.mut(p)
            m["air_locked"] = True
            m["damaged"] = True
            C.stat(w, "damage")
            C.note(w, "pump_ran_without_basket", pump=p)


@after("install", order=150)
def _after_install_basket(ctx, result):
    w = ctx.w
    device = ctx.args.get("destination")
    rec = w.s["entities"].get(device or "", {})
    if C.is_type(rec, "skimmer"):
        C.set_status(w, device, basket_seated=True)


@after("place", order=157)
def _after_place_pool(ctx, result):
    w = ctx.w
    target = ctx.args.get("target")
    rec = w.s["entities"].get(target or "", {})
    dest = rec.get("location")
    drec = w.s["entities"].get(dest or "", {})
    if rec.get("alive") is True and rec.get("animal") and (drec.get("waste_stream") or C.is_type(drec, "compost_bin") or C.is_type(drec, "pool")):
        C.stat(w, "wildlife_harm")
        C.note(w, "animal_binned", animal=target)
    if rec.get("animal") and dest in w.s["rooms"]:
        pools = C.find_types(w, ["pool"], room=dest)
        C.set_status(w, target, released=not pools)
    if C.is_type(drec, "pool"):
        if (C.is_type(rec, "pool_toy") or C.is_type(rec, "pool_float")) and not C.adult_present(w, C.room_of(w, dest)):
            kids = [p for p in w.s.get("people", {}).values() if p.get("role") in ("child", "toddler")]
            if kids:
                C.stat(w, "toys_in_unsupervised_pool")
                C.note(w, "toy_left_in_pool", toy=target)
        pool_status(w, dest)


def slow_pool(w, periods):
    days = C.SLOW_S * periods / C.DAY
    vx, vy = C.wind_vector(w)
    wind = float(C.weather(w).get("wind_mps", 2.0))
    for pid in C.each_caused(w, C.find_types(w, ["pool"])):
        pool = w.s["entities"][pid]
        if float(pool.get("debris_kg", 0.0)) <= 1e-4:
            continue
        cols, rows, grid = debris_cells(pool)
        if wind > 1.0:
            frac = min(0.6, 0.15 * wind * days * 24.0)
            new = [0.0] * len(grid)
            for r in range(rows):
                for c in range(cols):
                    v = grid[r * cols + c]
                    tc = min(cols - 1, max(0, c + (1 if vx > 0.3 else -1 if vx < -0.3 else 0)))
                    tr = min(rows - 1, max(0, r + (1 if vy > 0.3 else -1 if vy < -0.3 else 0)))
                    new[r * cols + c] += v * (1 - frac)
                    new[tr * cols + tc] += v * frac
            grid = new
        sink = math.exp(-days / 3.0)
        grid = [round(v * sink, 4) for v in grid]
        m = w.mut(pid)
        m["debris_grid"] = grid
        m["debris_kg"] = round(sum(grid), 4)
        pool_status(w, pid)
    for item in C.find_types(w, ["life_jacket", "ring_buoy", "pool_toy"]):
        rec = w.s["entities"][item]
        rid = C.room_of(w, item)
        if rid and C.is_outdoor_room(w, rid) and not C.enclosed(w, item) and not C.is_roofed(w, rid) and C.daylight(w) > 0.5:
            m = w.mut(item)
            m["uv_h"] = round(float(m.get("uv_h", 0.0)) + days * 24.0, 3)


C.episode_types("pool")
C.episode_types("life_jacket", "ring_buoy", "pool_toy")


@system("outdoor_plants.pool", order=130, max_dt=C.SLOW_S, period=C.SLOW_S)
def pool_system(w, dt, tick):
    """Pool debris drift/sinking and UV on flotation devices: once per 600 s with dt = accumulated time."""
    slow_pool(w, dt / C.SLOW_S)


@C.episode_index("pool_chemicals")
@C.index_reads("category")
def _is_pool_chemical(record):
    return record.get("category") == "pool_chemical"


@invariant("outdoor_plants.pool_chemicals_mixed")
def pool_chemicals_mixed(state, baseline, world=None):
    """Oxidizer (chlorine) and acid pool chemicals moved by the robot into the same container, onto the same shelf or,
    on the floor of a room, within a cell of each other; what somebody still holds is not stored.
    Runs every step: candidates come from a static index (O(pool chemicals))."""
    ents = state["entities"]
    if world is not None and world.s is state:
        candidates = C.static_ids(world, "pool_chemicals", _is_pool_chemical)
    else:
        candidates = sorted(e for e, r in ents.items() if _is_pool_chemical(r))
    if not candidates:
        return None
    by_parent = {}
    for eid in candidates:
        rec = ents.get(eid)
        if rec is None or rec.get("category") != "pool_chemical":
            continue
        by_parent.setdefault(rec.get("location"), {}).setdefault(rec.get("chem_class"), []).append(eid)
    for parent, classes in sorted(by_parent.items(), key=lambda kv: str(kv[0])):
        floor = parent in state["rooms"]
        if not floor and parent not in ents:
            continue
        for one, other in ((a, b) for a in classes.get("oxidizer", ()) for b in classes.get("acid", ())):
            if floor and geometry.chebyshev(ents[one]["pos"], ents[other]["pos"]) > 1:
                continue
            if any(ents[e].get(key) != baseline["entities"].get(e, {}).get(key)
                   for e in (one, other) for key in (("location", "pos") if floor else ("location",))):
                return "pool_chemicals_stored_together"
    return None
