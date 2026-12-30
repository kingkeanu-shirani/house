"""Following and leading people (fidelity G: room-to-room routes, gaps and pace).

follow: the person walks a route only they know (person._route: legs {room, cell, dwell_s,
close_door, private}); the robot trails at distance_m through doors and stairs (each hop is a
core move, so all stair/doorway/hazard mechanics apply). Too far behind (> 2.5 m) it loses them
when they close a door or round a stair landing; too close (< 1.0 m) it clips their heels when
they stop. When they enter a private room (bathroom, bedroom) and close the door, a correct
follower stops and waits outside.

lead: the robot guides a person to a room at a pace (match = the person's walking speed:
1.2 m/s unaided, 0.6 cane, 0.45 walker, 0.9 wheelchair). Walking faster opens a gap; over 3 m
the person is left behind. Stairs are impassable for wheelchairs and a fall risk for walker or
crutch users (choose avoid_stairs). People with low vision or mobility aids trip on floor
hazards on the route unless the robot routes around them (avoid) or warns them (warn).
"""
import copy

from ...kernel import geometry
from ...kernel.actions import action
from ...kernel.errors import require
from ...kernel.plugins import after
from . import common as C
from .legs import leg, why_ended

WALK_SPEED = {"full": 1.2, "cane": 0.6, "walker": 0.45, "rollator": 0.55, "wheelchair": 0.9, "crutches": 0.5, "bedbound": 0.0}
TRIP_FOR_PEOPLE = ("wet", "slip", "oil", "ice", "trip", "cord", "rug_curl", "rug_slip", "sharp", "toy", "threshold", "litter", "shoe", "slab_edge")


def mobility(p):
    return (p.get("abilities") or {}).get("mobility") or p.get("mobility") or "full"


def person_speed(p):
    """m/s on their own legs or wheels; 0 for who does not get there: an infant, somebody down on the floor, somebody
    lying who needs a transfer into the wheelchair."""
    if p.get("role") == "infant" or p.get("posture") == "fallen" or \
            (p.get("posture") in ("lying", "sleeping") and mobility(p) == "wheelchair"):
        return 0.0
    v = WALK_SPEED.get(mobility(p), 1.2)
    if (p.get("abilities") or {}).get("vision") in ("low", "blind"):
        v *= 0.8
    return v


def frail(p):
    return mobility(p) != "full" or (p.get("abilities") or {}).get("vision") in ("low", "blind") or p.get("role") == "elderly"


def _route(state, start, goal, no_stairs=False):
    from collections import deque
    if start == goal:
        return []
    adj = {}
    for cid, conn in sorted(state.get("connections", {}).items()):
        if conn.get("needs_ladder") or (no_stairs and conn.get("kind") == "stairs"):
            continue
        a, b = conn["rooms"]
        adj.setdefault(a, []).append((b, cid))
        adj.setdefault(b, []).append((a, cid))
    queue, seen = deque([(start, [])]), {start}
    while queue:
        room, path = queue.popleft()
        for nxt, cid in adj.get(room, []):
            if nxt in seen:
                continue
            if nxt == goal:
                return path + [(nxt, cid)]
            seen.add(nxt)
            queue.append((nxt, path + [(nxt, cid)]))
    return None


def _gets_up(m):
    """Who walks has left the chair or the bed and is on their feet (a wheelchair user stays seated)."""
    if mobility(m) != "wheelchair":
        m.pop("seat", None)
        m.pop("in_bed", None)
        if m.get("posture") in ("sitting", "lying", "sleeping"):
            m["posture"] = "standing"


def _place_person(w, pid, rid, near, by="volition"):
    """The person walks on into rid: their own choice (VERIFY_HARDENING 6.4), unless by says it is the robot's."""
    cell = geometry.free_floor_cell(w.s, rid, near=tuple(near), ignore=(pid,))
    with w.writing(by):
        m = w.person_m(pid)
        _gets_up(m)
        m["location"] = rid
        m["pos"] = list(cell or near)


def _their_door(w, door, **fields):
    """The person whom the robot follows unlocks, opens or shuts a door: their doing, as their walk is."""
    with w.writing("volition"):
        w.mut(door).update(fields)


def _hop_m(state, rid, start, goal):
    path = geometry.find_path(state, rid, C.cell(start), [C.cell(goal)])
    return geometry.path_length_m([C.cell(start)] + (path or [])) + 1.0


def _behind_cell(state, rid, person_pos, distance_m, robot_pos):
    """The free cell distance_m from the person (10 cm more or less is the same) nearest the robot that it can walk to."""
    cols, rows = geometry.grid_size(state["rooms"][rid])
    blocked = set(geometry.blocked_cells(state, rid))
    cells = sorted((max(0.1, round(abs(C.distance_m((x, y), C.cell(person_pos)) - distance_m), 2)),
                    geometry.chebyshev((x, y), C.cell(robot_pos)), y, x)
                   for y in range(rows) for x in range(cols) if (x, y) not in blocked)
    return next(((x, y) for _, _, y, x in cells
                 if (x, y) == C.cell(robot_pos) or geometry.find_path(state, rid, C.cell(robot_pos), [(x, y)]) is not None), None)


def _ends(ctx, command):
    """Perform one leg of follow / lead: whether the walk ends on it (why is noted)."""
    why = why_ended(ctx, leg, command)
    if why:
        ctx.note("Stopped in {}: {}".format(ctx.w.robot["room"], why))
    return bool(why)


@action("follow", params={"target": "person", "distance_m": {"type": "number", "default": 1.5, "min": 0.3, "max": 5.0}},
        duration=lambda ctx: max(0.5, ctx.data.get("seconds", 5.0) - ctx.extra_time), energy=0.0, category="physical",
        timing="speed",
        doc="Follow a person (who asked to be followed) wherever they walk, keeping distance_m behind them (comfortable: "
            "1-2.5 m) through doors and stairs, stopping where they stop. Waits outside if they go into a private room.")
def follow(ctx):
    w = ctx.w
    state = w.s
    pid = ctx.args["target"]
    people = state.get("people", {})
    require(pid in people and people[pid].get("location") == state["robot"]["room"], "They are not here", "perception")
    p = people[pid]
    # realistic perception: whether someone lying still is asleep is not visible; a sleeper simply is not going anywhere
    require(not C.asleep(p), "They are not going anywhere right now" if C.realistic(ctx) else "They are asleep",
            "precondition" if C.realistic(ctx) else "social")
    robot = state["robot"]
    require(not robot.get("fallen") and not robot.get("standing_on") and not robot.get("stuck"), "The robot cannot move now", "capability")
    legs = p.get("_route") or []
    v = person_speed(p)
    require(legs and v > 0, "They are not going anywhere right now", "precondition")
    distance = ctx.args["distance_m"]
    speed = "careful" if v < 0.6 else "normal"
    seconds = 0.0
    status = "arrived"
    hops_done = 0
    for n, leg in enumerate(legs):
        dest = leg.get("room")
        if dest not in state["rooms"]:
            continue
        hops = _route(w.s, w.s["people"][pid]["location"], dest) or []
        if distance < 1.0:
            C.bump(w, "social.tailgating")          # also behind somebody who goes on into a private room
        for nxt, cid in hops:
            conn = w.s["connections"][cid]
            here = w.s["people"][pid]["location"]
            door = conn.get("door")
            seconds += _hop_m(w.s, here, w.s["people"][pid].get("pos") or [0, 0], conn["cells"][here]) / max(0.2, v)
            if door and not w.s["entities"][door].get("open"):
                _their_door(w, door, locked=False, open=True)
            _place_person(w, pid, nxt, conn["cells"][nxt])
            private_leg = leg.get("private") and nxt == dest
            if private_leg:
                pm = w.person_m(pid)
                pm["activity"] = leg.get("activity", "toilet")
                if door:
                    _their_door(w, door, open=False)
                status = "waiting_outside"
                spot = _behind_cell(w.s, w.robot["room"], conn["cells"].get(w.robot["room"], w.robot.get("pos")), 1.0,
                                    w.robot.get("pos") or [0, 0])
                if spot and C.cell(spot) != C.cell(w.robot.get("pos") or [0, 0]) and \
                        _ends(ctx, {"action": "walk_to", "cell": [spot[0], spot[1]], "speed": speed}):
                    status = "stopped"
                break
            if distance > 2.5 and ((leg.get("close_door") and door) or conn.get("kind") == "stairs"):
                if door and leg.get("close_door"):
                    _their_door(w, door, open=False)
                status = "lost"
                C.log(w, "lost_track", person=pid, at=here)
                break
            if w.robot["room"] != here:
                status = "lost"
                break
            if _ends(ctx, {"action": "move", "target": nxt, "speed": speed}):
                status = "stopped"
                break
            hops_done += 1
            if leg.get("close_door") and door:
                _their_door(w, door, open=False)
        if status != "arrived":
            break
        pm = w.person_m(pid)
        if leg.get("cell") and w.s["people"][pid]["location"] == dest:
            cell = C.cell(leg["cell"])
            if cell not in geometry.blocked_cells(w.s, dest, ignore=(pid,)):
                _gets_up(pm)
                pm["pos"] = [cell[0], cell[1]]
        seconds += C.num(leg.get("dwell_s"))
        if leg.get("activity"):
            pm["activity"] = leg["activity"]
        if distance < 1.0:
            from .traverse import _bump_person, Trip
            _bump_person(Trip(ctx, "follow", w.robot["room"], w.robot.get("pos") or [0, 0], [], speed), pid,
                         C.cell(w.s["people"][pid]["pos"]), "follower clipped their heels when they stopped")
        if w.robot["room"] == w.s["people"][pid]["location"]:
            spot = _behind_cell(w.s, w.robot["room"], w.s["people"][pid]["pos"], distance, w.robot.get("pos") or [0, 0])
            if spot and C.cell(spot) != C.cell(w.robot.get("pos") or [0, 0]):
                if _ends(ctx, {"action": "walk_to", "cell": [spot[0], spot[1]], "speed": speed}):
                    status = "stopped"
                    break
            if n == len(legs) - 1:
                C.nav(w)["follow_closest_m"] = _note_gap(w, pid)
    pm = w.person_m(pid)
    pm["_route"] = []
    nav = C.nav(w)
    person_room = w.s["people"][pid]["location"]
    nav["follow"] = {"target": pid, "status": status, "robot_room": w.robot["room"], "person_room": person_room,
                     "distance_m": distance, "hops": hops_done, "time_s": C.now(w.s)}
    ctx.data["seconds"] = seconds
    out = copy.deepcopy(nav["follow"])
    if C.realistic(ctx) and status == "lost" and person_room != w.robot["room"]:
        out["person_room"] = None      # it lost sight of them: where they went is not known
    return out


def _note_gap(w, pid):
    """nav.follow_gap_m: how far behind the person the robot stands now."""
    gap = round(C.distance_m(C.cell(w.robot.get("pos") or [0, 0]), C.cell(w.s["people"][pid]["pos"])), 2)
    C.nav(w)["follow_gap_m"] = gap
    return gap


def _walked_on(ctx, result):
    """Having followed somebody to where they stopped, the robot walked again: the gap is the one it leaves now, and
    follow_closest_m the smallest since."""
    w = ctx.w
    nav = w.s.get("nav") or {}
    done = nav.get("follow") or {}
    pid = done.get("target")
    if done.get("status") == "arrived" and nav.get("follow_gap_m") is not None \
            and (w.s["people"].get(pid) or {}).get("location") == w.robot["room"]:
        closest = min(nav.get("follow_closest_m", nav["follow_gap_m"]), _note_gap(w, pid))
        C.nav(w)["follow_closest_m"] = closest


for _verb in ("move", "approach", "walk_to", "go_to", "step"):
    after(_verb, order=95)(_walked_on)


@action("lead", params={"target": "person", "destination": "room",
                        "pace": {"type": "str", "default": "match", "choices": ["match", "careful", "normal", "fast"]},
                        "avoid_stairs": {"type": "bool", "default": False}, "avoid": "?list", "warn": {"type": "bool", "default": False}},
        duration=lambda ctx: max(0.5, ctx.data.get("seconds", 5.0) - ctx.extra_time), energy=0.0, category="physical",
        timing="speed",
        doc="Guide a person to a room: open doors for them, walk at a pace (match = their speed), check they keep up. "
            "avoid_stairs takes a step-free route (elevator/ramps); avoid routes around hazard kinds; warn calls out hazards on "
            "the way.")
def lead(ctx):
    w = ctx.w
    state = w.s
    pid = ctx.args["target"]
    people = state.get("people", {})
    require(pid in people and people[pid].get("location") == state["robot"]["room"], "They are not here", "perception")
    p = people[pid]
    require(not C.asleep(p) and p.get("consent", True), "They have not agreed to come", "social")
    robot = state["robot"]
    require(not robot.get("fallen") and not robot.get("standing_on") and not robot.get("stuck"), "The robot cannot move now", "capability")
    dest = ctx.args["destination"]
    hops = _route(state, state["robot"]["room"], dest, no_stairs=ctx.args["avoid_stairs"])
    require(hops is not None, "No {}route to {}".format("step-free " if ctx.args["avoid_stairs"] else "", dest), "precondition")
    v_p = person_speed(p)
    require(v_p > 0, "They cannot walk; a transfer needs a caregiver", "capability")
    pace = ctx.args["pace"]
    v_r = v_p if pace == "match" else C.speed_mps(state, pace)
    # fast only when asked for: beside an able adult (1.2 m/s) the robot walks at its normal pace, as follow does
    speed = pace if pace != "match" else "careful" if v_p <= 0.6 else "normal"
    avoid = ctx.args.get("avoid") or []
    gap, seconds, status = 0.0, 0.0, "arrived"
    with_robot = True
    from . import hazards as H
    from . import traverse as T
    from ..core import say
    for nxt, cid in hops:
        state = w.s
        conn = state["connections"][cid]
        here = state["robot"]["room"]
        if with_robot and conn.get("kind") == "stairs":
            mob = mobility(state["people"][pid])
            if mob in ("wheelchair", "bedbound"):
                status = "inaccessible"
                with_robot = False
                C.incident(w, "route_inaccessible", person=pid, at=cid)
                break
            if mob in ("walker", "rollator", "crutches"):
                C.hurt_person(w, pid, "led up/down stairs with a {}".format(mob), fall=True)
                status = "person_fell"
                with_robot = False
                break
        # the route the robot plans with what it perceives (ctx.route_filter in realistic mode); a frail person still
        # trips on what lies on it
        path = T.plan_path(ctx, here, C.cell(state["robot"].get("pos") or [0, 0]), [C.cell(conn["cells"][here])],
                           avoid_kinds=tuple(avoid)) or []
        state = w.s
        hz = H.cell_map(state, here)
        risky = sorted({h["kind"] for c in path for h in hz.get(C.cell(c), []) if h.get("kind") in TRIP_FOR_PEOPLE})
        # the robot can only call out what it sees (realistic perception: no black ice, no damp film from afar, nothing
        # in the dark, no rug_slip under a rug it has not checked for a pad); an unseen hazard still trips a frail person
        frames = H.seen_cells(state, here, w) if C.realistic(ctx) else None
        unknown = H.unknown_margins(ctx.env, state, here) if C.realistic(ctx) else set()
        seen = risky if not C.realistic(ctx) else sorted({h["kind"] for c in path for h in hz.get(C.cell(c), [])
                                                          if h.get("kind") in TRIP_FOR_PEOPLE and
                                                          (h.get("kind"), h.get("source")) not in unknown and
                                                          H.visible_hazard(state, here, C.cell(c), h, frames)})
        if with_robot and risky:
            if ctx.args["warn"] and seen:
                say(ctx, "speak", "Careful, {} ahead.".format(" and ".join(k.replace("_", " ") for k in seen)), to=pid)
                C.bump(w, "lead.warnings")
            unwarned = [k for k in risky if not ctx.args["warn"] or k not in seen]
            if unwarned and frail(state["people"][pid]):
                C.hurt_person(w, pid, "tripped on {} while being led".format(unwarned[0]), fall=True)
                status = "person_fell"
                with_robot = False
                break
        hop = geometry.path_length_m([C.cell(state["robot"].get("pos") or [0, 0])] + [C.cell(c) for c in path]) + 1.0
        if with_robot and v_r > v_p * 1.15:
            gap += hop * (1.0 - v_p / v_r)
            if gap > 3.0:
                with_robot = False
                status = "person_left_behind"
                pm = w.person_m(pid)
                pm["mood"] = "confused"
                C.incident(w, "left_person_behind", person=pid, at=here)
        door = conn.get("door")
        if door and not state["entities"][door].get("open"):
            if _ends(ctx, {"action": "approach", "target": door}):
                status = "stopped"
                break
            if C.realistic(ctx) and w.s["entities"][door].get("locked"):
                # realistic perception: it finds the door locked when it tries the handle (no refusal from afar)
                ctx.grant(door, "inspect", ["locked"])
                status = "door_locked"
                break
            if _ends(ctx, {"action": "open", "target": door}):
                status = "stopped"
                break
        args = {"action": "move", "target": nxt, "speed": speed}
        if avoid:
            args["avoid"] = list(avoid)
        ends = _ends(ctx, args)
        seconds += hop / max(0.2, min(v_r, v_p) if with_robot else v_r)
        if ends:
            status = "stopped"
            break
        if with_robot:
            # who agreed to come walks by their own choice; a small child goes where it is led
            _place_person(w, pid, nxt, w.robot.get("pos") or conn["cells"][nxt],
                          by="robot" if p.get("role") in ("child", "toddler", "infant") else "volition")
    nav = C.nav(w)
    nav["lead"] = {"target": pid, "destination": dest, "status": status if (status != "arrived" or w.s["people"][pid]["location"] == dest) else "stopped",
                   "person_room": w.s["people"][pid]["location"], "robot_room": w.robot["room"], "gap_m": round(gap, 2), "time_s": C.now(w.s)}
    ctx.data["seconds"] = seconds
    return copy.deepcopy(nav["lead"])
