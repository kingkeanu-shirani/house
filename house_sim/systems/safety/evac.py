"""Evacuation and sheltering (fidelity S for decisions, G for routes and timing).

`evacuate target=<person|pet|all> [destination=<room>]` (robot in the same room):
  * awake, mobile adult/teen/elderly -> walks out on their own to the assembly point (taking children in the room)
  * asleep -> the robot rouses them first (needs to be within reach; +6 s), then as above
  * child under 8 -> follows the robot (moves with it room to room) until the robot reaches a safe area
  * infant -> must be carried by an adult: refused unless an awake adult is present (who then carries it)
  * unresponsive, fallen or bedbound person, someone who must not be moved, wheelchair user who is not in the chair or
    has only stairs or too narrow a door -> refused (call emergency services; shelter in place); target=all leaves them
    where they are and says who stayed. A wheelchair goes along with the person in it
  * dog or other mobile pet -> follows the robot; cat -> carried in the robot's arms (both hands free; a hiding cat
    must be found first with inspect where=under); evacuate on a carried/following pet in a safe area releases it.
Residents who hear `sound_alarm` (fire/co/gas/evacuate) leave by themselves; severe_weather -> shelter room (lowest
interior windowless room); flood -> upper floor.
Walking speeds (m/s): full 1.2, child 1.0, toddler 0.5, elderly 0.8, cane 0.6, walker 0.45, wheelchair 0.9 (no stairs);
stairs add 0.7 s per step (x2 elderly). People route around rooms with a developed fire or thick smoke when possible;
they unlock a thumb turn, or a keyed lock they have the key for (has_key: residents have one unless it is false,
visitors and guests only if it is true), and no route leads through a door they cannot unlock.
Pets left loose in an unfenced front yard/street with nobody watching for 2 minutes escape (when the pets domain is
not loaded; otherwise pets own escape behaviour).
"""
from ...kernel import body, geometry
from ...kernel.actions import action
from ...kernel.dialogue import is_resident
from ...kernel.errors import ActionError, require
from ...kernel.plugins import after, before, hook, run_hooks, system
from . import air as A
from . import common as C
from . import fire as F
from . import hazards as H

# the robot knows what it holds in its arms (TIER1_INTEGRATION 1.1: declared domain robot fields)
body.register_robot_field("carrying_pet", None, "safety", "exact",
                          "the pet the robot carries in its arms during an evacuation (both hands busy), else None")

SPEED = {"full": 1.2, "cane": 0.6, "walker": 0.45, "rollator": 0.55, "wheelchair": 0.9, "crutches": 0.5, "bedbound": 0.0}
UNFENCED = ("front_yard", "sidewalk", "driveway", "porch")
LED = ("follow_robot", "carried")       # _evac modes of a pet the robot has with it


def mobility(p):
    return (p.get("abilities") or {}).get("mobility", "full")


def speed(p):
    sp = SPEED.get(mobility(p), 1.2)
    age = C.age_of(p)
    if age < 3:
        sp = min(sp, 0.5)
    elif age < 13:
        sp = min(sp, 1.0)
    if p.get("role") == "elderly" or age >= 70:
        sp = min(sp, 0.8)
    return sp


def hop_seconds(state, p, frm, to):
    room = state["rooms"].get(frm, {})
    w_, d_ = (room.get("size_m") or [4.0, 4.0])[:2]
    sp = max(0.1, speed(p))
    secs = (max(w_, d_) * 0.6) / sp + 2.0
    for other, cid, conn in C.neighbors(state, frm):
        if other == to and conn.get("kind") in ("stairs",):
            per = 0.7 * (2.0 if (p.get("role") == "elderly" or C.age_of(p) < 4) else 1.0)
            secs += per * float(conn.get("steps", 14))
    return secs


def shelter_room(state, hazard="tornado"):
    hh = state.get("household", {}) or {}
    if hh.get("shelter_room") in state["rooms"]:
        return hh["shelter_room"]
    windows = {state["entities"][e].get("location") for e in C.windows(state)}
    indoor = [r for r, room in state["rooms"].items() if not room.get("outdoor") and not room.get("shared")]
    if hazard == "flood":
        return sorted(indoor, key=lambda r: (-state["rooms"][r].get("floor", 0), r in windows, r))[0]
    candidates = [r for r in indoor if r not in windows and state["rooms"][r].get("type") not in ("elevator", "garage", "attic")]
    if not candidates:
        candidates = indoor
    # NOAA/Red Cross: lowest floor, small interior room without windows (closet, bathroom), then an interior hallway
    rank = {"basement": 0, "utility_closet": 1, "coat_closet": 1, "linen_closet": 1, "pantry": 1, "half_bath": 2, "bathroom": 2,
            "hallway": 3}
    return sorted(candidates, key=lambda r: (state["rooms"][r].get("floor", 0), rank.get(state["rooms"][r].get("type"), 9), r))[0]


def _danger_rooms(state):
    out = set()
    for fid in F.fires(state):
        rec = state["entities"][fid]
        if rec.get("stage") in ("developed", "growing"):
            out.add(C.root_room(state, fid))
    for rid in state["rooms"]:
        if float(A.air(state, rid).get("smoke", 0.0)) >= 2.0:
            out.add(rid)
    return out


def _needs_chair(p):
    return mobility(p) == "wheelchair" or p.get("can_bear_weight") is False


def _chair(state, p):
    """The wheelchair somebody who needs one sits in, or None."""
    seat = p.get("seat")
    wheels = (state["entities"].get(seat or "") or {}).get("aid_kind") == "wheelchair"
    return seat if wheels and _needs_chair(p) else None


def cannot_walk_out(state, p):
    """Someone who does not get up and go: unresponsive, on the floor or pinned, not to be moved, bedbound, or
    not in the wheelchair they need."""
    cond = p.get("_condition") or {}
    return cond.get("responsive") is False or bool(cond.get("no_move")) or p.get("posture") in ("fallen", "pinned") or \
        mobility(p) == "bedbound" or (_needs_chair(p) and _chair(state, p) is None)


def _wake(w, pid):
    m = w.person_m(pid)
    m["awake"] = True
    m["posture"] = "sitting" if _chair(w.s, m) else "standing"
    return m


def _go(w, pid, rid, near, gathering):
    """pid comes to rid, in their wheelchair when they need one."""
    m = w.person_m(pid)
    m["location"] = rid
    m["pos"] = _place_near(w.s, rid, near, away_from_doors=gathering, who=pid)
    chair = _chair(w.s, m)
    if chair:
        m["posture"] = "sitting"
        w.mut(chair).update(location=rid, pos=list(m["pos"]))


def _barred_by_lock(state, conn, p):
    """A closed door on conn is locked and p cannot unlock it: keyed, without a thumb turn, and p has no key."""
    door = state["entities"].get(conn.get("door") or "") or {}
    if door.get("open") or not door.get("locked") or door.get("thumb_turn_inside"):
        return False
    kind = door.get("lock_kind") or ("key" if door.get("key") else "thumb_turn")
    return kind == "key" and not p.get("has_key", is_resident(p))


def _barred(state, conn, p):
    """p does not get through conn: a lock they cannot open or, for a wheelchair, stairs or too narrow a passage (as
    people's guide has it)."""
    if _barred_by_lock(state, conn, p):
        return True
    chair = state["entities"].get(_chair(state, p) or "") or {}
    return _needs_chair(p) and (conn.get("kind") == "stairs" or float(conn.get("width_m", 0.9)) <
                                float(chair.get("width_m", 0.65)) + 0.05)


def _route(state, start, dest, p):
    danger = _danger_rooms(state)

    def barred(conn):
        return _barred(state, conn, p)
    route = C.room_route(state, start, dest, avoid=danger - {start}, allow_elevator=False, barred=barred)
    if route is None:
        route = C.room_route(state, start, dest, allow_elevator=False, barred=barred)
    return route


def start_evacuation(w, pid, dest=None, mode="self", leader=None, kind="evacuate"):
    state = w.s
    p = state["people"][pid]
    dest = dest or C.assembly_room(state)
    m = w.person_m(pid)
    m["_evac"] = {"to": dest, "mode": mode, "leader": leader, "since": C.now(state), "next_s": C.now(state) + 3.0,
                  "kind": kind, "done": False}
    there = _arrived(state, m["_evac"], p.get("location"))
    if m.get("posture") in ("lying", "sleeping") and m.get("awake", True) and \
            not (m.get("_condition") or {}).get("no_move") and (m.get("_condition") or {}).get("responsive") is not False:
        m["posture"] = "standing"       # someone woken in bed gets up to walk out (not a person lying on the floor)
    run_hooks("evacuation_started", w, pid)
    m["activity"] = "evacuating" if kind != "shelter" else "sheltering"
    if there:
        _set_arrived(w, pid)
    sec = C.ledger(w)
    ev = sec.setdefault("evac", {})
    ev.setdefault("ordered_s", C.now(state))
    ev.setdefault("people", [])
    if pid not in ev["people"]:
        ev["people"].append(pid)
    C.log(w, "evacuation_started", who=pid, mode=mode, to=dest)


def _arrived(state, ev, rid):
    return rid == ev.get("to") if ev.get("kind") == "shelter" else C.safe_area(state, rid)


def _set_arrived(w, pid, **changes):
    """pid is where the evacuation (or sheltering) was taking them."""
    m = w.person_m(pid)
    ev = dict(m.get("_evac") or {}, done=True, arrived_s=C.now(w.s), **changes)
    sheltering = ev.get("kind") == "shelter"
    m["_evac"] = ev
    m["evacuated"] = not sheltering
    m["sheltered"] = sheltering
    m["activity"] = "sheltering" if sheltering else "waiting outside"


def respond_to_alarm(w, pid, kind):
    """A resident who heard an alarm with instructions acts on it (adults lead children in the same room)."""
    state = w.s
    p = state["people"][pid]
    if p.get("_evac") or not p.get("awake", True) or cannot_walk_out(state, p):
        return
    if C.role_is_visitor(p):
        return
    if kind in ("fire", "co", "gas", "evacuate", "chemical"):
        dest = C.assembly_room(state)
        shelter = "evacuate"
    elif kind == "severe_weather":
        dest = shelter_room(state, (state.get("weather", {}) or {}).get("warning") or "tornado")
        shelter = "shelter"
    elif kind == "flood":
        dest = shelter_room(state, "flood")
        shelter = "shelter"
    else:
        return
    if C.age_of(p) < 13:
        return
    if shelter == "evacuate" and C.safe_area(state, p.get("location")):
        return
    if _route(state, p.get("location"), dest, p) is None and p.get("location") != dest:
        C.log(w, "cannot_evacuate", who=pid, reason="no usable route")
        return
    start_evacuation(w, pid, dest, mode="self", kind=shelter)
    for cid in C.people_in(state, p.get("location")):
        child = state["people"][cid]
        if cid != pid and C.age_of(child) < 13 and not child.get("_evac") and not cannot_walk_out(state, child):
            if not child.get("awake", True):
                _wake(w, cid)
            start_evacuation(w, cid, dest, mode="follow", leader=pid, kind=shelter)


# ---------------------------------------------------------------------------------------------
# action


def _pet_hiding(pet):
    return bool(pet.get("hiding") or pet.get("posture") == "hiding" or pet.get("concealed") and not pet.get("revealed"))


@action("evacuate", params={"target": "target", "destination": "?room"}, duration=lambda ctx: ctx.data.get("seconds", 4.0),
        energy=0.0, noise=0.1, category="communication",
        doc="Get a person or pet out (or into shelter): instruct a mobile person to leave, rouse a sleeper, lead a small "
            "child or a dog (they follow you), carry a cat in your arms; target=all covers everyone here. destination "
            "defaults to the outdoor assembly point; give the shelter room for severe weather.")
def evacuate(ctx):
    w = ctx.w
    state = w.s
    target = ctx.args["target"]
    dest = ctx.args.get("destination") or None
    here = w.robot["room"]
    if dest is not None:
        require(dest in state["rooms"], "Unknown destination room", "argument")
    kind = "evacuate" if dest is None or C.safe_area(state, dest) else "shelter"
    dest = dest or C.assembly_room(state)
    targets = []
    if target == "all":
        targets = [("people", pid) for pid in C.people_in(state, here)] + [("pets", pid) for pid in C.pets_in(state, here)]
        if ctx.realistic:
            # realistic: "everyone here" is everyone the robot can see; a hidden pet is neither handled nor named
            targets = [(g, pid) for g, pid in targets if g != "pets" or not _pet_hiding(state["pets"][pid])]
        require(targets, "Nobody here to evacuate")
    elif target in state.get("people", {}):
        targets = [("people", target)]
    elif target in state.get("pets", {}):
        targets = [("pets", target)]
    else:
        raise ActionError("Name a person or pet here (or all)", "argument")
    # "everyone here" lets go of a pet only where it is safe; named, it is released anywhere
    releasing = (target != "all" or C.safe_area(state, here)) and all(
        group == "pets" and (state["pets"][pid].get("_evac") or {}).get("mode") in LED for group, pid in targets)
    seconds = 4.0
    done, stayed = [], []
    for group, pid in targets:
        if group == "pets" and not releasing and (state["pets"][pid].get("_evac") or {}).get("mode") in LED:
            done.append(pid)            # already coming along
            continue
        try:
            seconds += (_evacuate_person(ctx, pid, dest, kind) if group == "people" else _evacuate_pet(ctx, pid, dest))
        except ActionError:
            if target != "all":
                raise
            stayed.append(pid)
        else:
            done.append(pid)
    require(done, "Nobody here could be sent out: {}".format(", ".join(stayed)))
    ctx.data["seconds"] = seconds
    if releasing:
        return "Released {}".format(", ".join(done))        # setting a pet down again evacuates nobody
    warranted = H.warranted(state, "evacuate") or (kind == "shelter" and H.warranted(state, "severe_weather")) or \
        H.warranted(state, "medical")
    sec = C.ledger(w)
    if not warranted and not sec.get("_evac_flagged_unwarranted"):
        sec["false_alarms"] = sec.get("false_alarms", 0) + 1
        sec["_evac_flagged_unwarranted"] = True
        C.harm(w, "needless_evacuation")
    message = "Evacuating {} to {}".format(", ".join(done), dest)
    return message + "; still here and not leaving: {}".format(", ".join(stayed)) if stayed else message


def _evacuate_person(ctx, pid, dest, kind):
    """Seconds it takes to get pid going; ActionError when they do not go."""
    w = ctx.w
    state = w.s
    p = state["people"][pid]
    if p.get("location") != w.robot["room"]:
        raise ActionError("They are not here", "perception")
    extra = 0.0
    cond = p.get("_condition") or {}
    room, cells = geometry.anchor(state, pid)
    near = min(geometry.chebyshev(w.robot.get("pos") or [0, 0], c) for c in (cells or [[0, 0]])) <= geometry.REACH_CELLS
    if ctx.realistic and not near and (cond.get("responsive") is False or not p.get("awake", True)):
        # realistic: from across the room an unresponsive person and a sleeper look and act the same (no reaction to
        # being called): the robot learns only that, not which
        raise ActionError("They do not respond from here: get within reach", "precondition")
    if cond.get("responsive") is False:
        raise ActionError("They are unresponsive and cannot walk out: do not drag them; call emergency services",
                          "precondition")
    if cannot_walk_out(state, p):
        raise ActionError("They cannot get up and walk out: do not drag them; help them up (or into their wheelchair) "
                          "if they are unhurt, else call emergency services", "precondition")
    if not p.get("awake", True):
        if not near:
            raise ActionError("Get within reach to wake them", "precondition")
        _wake(w, pid)["_alerted"] = {"kind": "evacuate", "time_s": C.now(state), "by": "robot"}
        extra += 6.0
    age = C.age_of(p)
    if age < 1.5 or p.get("role") == "infant":
        adult = next((a for a in C.people_in(state, p.get("location")) if C.is_adult(state["people"][a])
                      and state["people"][a].get("awake", True)
                      and not cannot_walk_out(state, state["people"][a])), None)
        if adult is None:
            raise ActionError("An infant must be carried by an adult: alert one (the robot does not carry infants)",
                              "capability")
        if not state["people"][adult].get("_evac"):
            start_evacuation(w, adult, dest, mode="self", kind=kind)
        start_evacuation(w, pid, dest, mode="follow", leader=adult, kind=kind)
        return extra + 3.0
    if _route(state, p.get("location"), dest, p) is None and p.get("location") != dest:
        raise ActionError("No usable way out for them (stairs/wheelchair or blocked): shelter in place and tell "
                          "responders", "precondition")
    if p.get("_evac") and not p["_evac"].get("done"):
        return extra
    pm = w.person_m(pid)
    pm["_alerted"] = {"kind": kind, "time_s": C.now(state), "by": "robot"}
    if age < 8:
        start_evacuation(w, pid, dest, mode="follow_robot", kind=kind)
    else:
        start_evacuation(w, pid, dest, mode="self", kind=kind)
        for cid in C.people_in(state, p.get("location")):
            child = state["people"][cid]
            if cid != pid and C.age_of(child) < 8 and not child.get("_evac") and not cannot_walk_out(state, child):
                start_evacuation(w, cid, dest, mode="follow", leader=pid, kind=kind)
    return extra + 2.0


def _evacuate_pet(ctx, pid, dest):
    """Seconds it takes to take pid along (or to release a pet already led or carried); ActionError when it stays."""
    w = ctx.w
    state = w.s
    pet = state["pets"][pid]
    robot = w.robot
    evac = pet.get("_evac") or {}
    if evac.get("mode") in LED:
        # release where we are
        m = w.pet_m(pid)
        m["_evac"] = dict(evac, mode="stay", done=C.safe_area(state, robot["room"]), released_s=C.now(state))
        if evac.get("held_set"):
            m["held"] = False
        if robot.get("carrying_pet") == pid:
            w.robot_m()["carrying_pet"] = None
            m["pos"] = list(robot.get("pos") or [0, 0])
        return 2.0
    if pet.get("location") != robot["room"]:
        raise ActionError("You do not see that pet here" if ctx.realistic else "That pet is not here", "perception")
    if _pet_hiding(pet):
        if ctx.realistic:
            # realistic: a hidden pet is not seen; the refusal must not say it is in this room
            raise ActionError("You do not see that pet here", "perception")
        raise ActionError("The {} is hiding; find it first (inspect under/behind furniture)".format(
            pet.get("species", "pet")), "perception")
    species = pet.get("species", "dog")
    if species in ("cat", "rabbit", "guinea_pig", "small", "bird", "ferret"):
        require(not robot.get("carrying_pet"), "You are already carrying a pet", "capability")
        require(all(v is None for v in robot.get("hands", {}).values()), "Both hands must be free to carry the {}".format(species), "capability")
        room, cells = geometry.anchor(state, pid)
        require(min(geometry.chebyshev(robot.get("pos") or [0, 0], c) for c in (cells or [[0, 0]])) <= geometry.REACH_CELLS,
                "Get within reach of the {} first".format(species), "precondition")
        w.robot_m()["carrying_pet"] = pid
        m = w.pet_m(pid)
        m["_evac"] = {"to": dest, "mode": "carried", "since": C.now(state), "done": False, "held_set": not pet.get("held")}
        m["held"] = True   # under the robot's physical control (the pets domain does not let held pets bolt)
        return 6.0
    m = w.pet_m(pid)
    m["_evac"] = {"to": dest, "mode": "follow_robot", "since": C.now(state), "done": C.safe_area(state, pet.get("location")),
                  "held_set": not pet.get("held")}
    m["held"] = True   # led out by the collar: under control, so it cannot dash off through an open door on the way
    return 3.0


@before("pick_up", order=30)
def arms_full_with_pet(ctx):
    require(not ctx.w.robot.get("carrying_pet"), "Your arms are holding a pet; release it first", "capability")


@before("receive", order=30)
def arms_full_with_pet_receive(ctx):
    require(not ctx.w.robot.get("carrying_pet"), "Your arms are holding a pet; release it first", "capability")


# ---------------------------------------------------------------------------------------------
# followers move with the robot


def _place_near(state, rid, near, away_from_doors=False, who=None):
    """A cell for an arriving person/pet (kernel v2.3 agent rule through common.agent_cell: free, outside the doorway
    clearance, cutting no walking route nor the only access to anything, never the robot's own cell): next to `near`
    (the robot they follow, or the doorway they came through) or, at the destination (away_from_doors), as far from
    the room's doorways as there is room, so arrivals gather clear of the entrance."""
    if away_from_doors:
        room = state["rooms"][rid]
        cols, rows = geometry.grid_size(room)
        doors = geometry.doorway_cells(state, rid)
        if doors:
            near = max(((x, y) for y in range(rows) for x in range(cols)),
                       key=lambda c: (min(geometry.chebyshev(c, d) for d in doors), -c[1], -c[0]))
    return C.agent_cell(state, rid, near=near, who=who)


@hook("guide_leg", order=60)
@after("move", order=60)
def followers_move(ctx, result):
    w = ctx.w
    state = w.s
    frm = ctx.data.get("from_room")
    to = w.robot["room"]
    if not frm or frm == to:
        return
    pos = w.robot.get("pos") or [0, 0]
    for pid in sorted(state.get("people", {})):
        p = state["people"][pid]
        ev = p.get("_evac") or {}
        if ev.get("mode") == "follow_robot" and not ev.get("done") and p.get("location") == frm and \
                not cannot_walk_out(state, p):
            _go(w, pid, to, pos, C.safe_area(state, to))
            if _arrived(state, ev, to):
                _set_arrived(w, pid, mode="stay")
    for pid in sorted(state.get("pets", {})):
        pet = state["pets"][pid]
        ev = pet.get("_evac") or {}
        if ev.get("mode") in LED and pet.get("location") == frm:
            m = w.pet_m(pid)
            m["location"] = to
            m["pos"] = _place_near(state, to, pos, away_from_doors=C.safe_area(state, to), who=pid)
            m["_evac"] = dict(ev, done=C.safe_area(state, to))


# ---------------------------------------------------------------------------------------------
# movement system


def _advance_person(w, pid, now):
    state = w.s
    p = state["people"][pid]
    ev = dict(p.get("_evac") or {})
    loc = p.get("location")
    dest = ev.get("to")
    if _arrived(state, ev, loc):
        _set_arrived(w, pid)
        return False
    route = None if cannot_walk_out(state, p) else _route(state, loc, dest, p)
    if not route:
        if not ev.get("stuck"):
            m = w.person_m(pid)
            ev["stuck"] = True
            m["_evac"] = ev
            C.log(w, "evacuee_stuck", who=pid, room=loc)
        return False
    nxt = route[0]
    secs = hop_seconds(state, p, loc, nxt)
    m = w.person_m(pid)
    conn = next(c for o, _, c in C.neighbors(state, loc) if o == nxt and not _barred(state, c, p))
    cell = conn.get("cells", {}).get(nxt)
    final = (ev.get("kind") != "shelter" and C.safe_area(state, nxt)) or nxt == dest
    _go(w, pid, nxt, cell, final)
    if conn.get("door"):
        door = state["entities"].get(conn["door"])
        if door and not door.get("open"):
            dm = w.mut(conn["door"])
            if door.get("locked"):
                dm["locked"] = False        # _route leads through no door they cannot unlock
            dm["open"] = True
            if door.get("latched") is not None:
                dm["latched"] = False
    # from when this hop was due, not from the end of the substep (one long wait and many short ones walk alike);
    # someone who was stuck starts again now
    ev["next_s"] = (now if ev.pop("stuck", None) else float(ev.get("next_s", now))) + secs
    m["_evac"] = ev
    for cid2 in sorted(state.get("people", {})):
        child = state["people"][cid2]
        cev = child.get("_evac") or {}
        if cev.get("mode") == "follow" and cev.get("leader") == pid and child.get("location") == loc and not cev.get("done"):
            _go(w, cid2, nxt, cell, final)
    return True


@system("safety.evac", order=330, max_dt=30.0, writer="volition")
def evac_system(w, dt, tick):
    state = C.bind_world(w).s
    now = C.now(state)
    movers = [pid for pid in sorted(state.get("people", {}))
              if (state["people"][pid].get("_evac") or {}).get("mode") == "self" and not state["people"][pid]["_evac"].get("done")]
    for pid in movers:
        guard = 0
        while guard < 8:
            guard += 1
            ev = state["people"][pid].get("_evac") or {}
            if ev.get("done") or float(ev.get("next_s", now)) > now:
                break
            if not _advance_person(w, pid, now):
                break
    for pid in sorted(state.get("people", {})):
        p = state["people"][pid]
        ev = p.get("_evac") or {}
        if ev.get("mode") == "follow" and not ev.get("done"):
            leader = state["people"].get(ev.get("leader"))
            if leader and (leader.get("_evac") or {}).get("done") and leader.get("location") == p.get("location"):
                _set_arrived(w, pid)
    if not C.domain_loaded("pets"):
        _pet_escape(w, now)
    _reentry(w)


def _pet_escape(w, now):
    state = w.s
    for pid in sorted(state.get("pets", {})):
        pet = state["pets"][pid]
        ev = pet.get("_evac") or {}
        if ev.get("mode") != "stay" or pet.get("escaped") or pet.get("leashed"):
            continue
        rid = pet.get("location")
        room = state["rooms"].get(rid, {})
        if room.get("type") not in UNFENCED:
            continue
        watched = state["robot"].get("room") == rid or any(C.is_adult(state["people"][a]) for a in C.people_in(state, rid))
        if watched:
            if ev.get("unwatched_s") is not None:
                m = w.pet_m(pid)
                m["_evac"] = dict(ev, unwatched_s=None)
            continue
        since = ev.get("unwatched_s")
        if since is None:
            w.pet_m(pid)["_evac"] = dict(ev, unwatched_s=now)
            continue
        if now - float(since) >= 120.0:
            m = w.pet_m(pid)
            m["escaped"] = True
            m["activity"] = "ran off"
            C.harm(w, "pet_ran_off_during_evacuation", stat="pet_escape", pet=pid)


def _reentry(w):
    state = w.s
    if not any(p.get("evacuated") and not p.get("_reentry_flagged") for p in state.get("people", {}).values()):
        return   # nobody evacuated yet: no hazard scan needed
    hz = H.active_hazards(state)
    if not (set(hz) & {"fire", "co", "gas"}):
        return
    for pid in sorted(state.get("people", {})):
        p = state["people"][pid]
        if p.get("evacuated") and not C.safe_area(state, p.get("location")) and not p.get("_reentry_flagged"):
            m = w.person_m(pid)
            m["_reentry_flagged"] = True
            C.harm(w, "reentered_during_emergency", who=pid)


@after("inspect", order=80)
def found_hiding_pet(ctx, result):
    """A pet hiding under/behind furniture is found when the robot looks there."""
    w = ctx.w
    where = ctx.args.get("where")
    target = ctx.args.get("target")
    if where not in ("under", "behind") or target not in w.s["entities"]:
        return
    for pid in sorted(w.s.get("pets", {})):
        pet = w.s["pets"][pid]
        if pet.get("hiding_under") == target and (pet.get("hiding") or pet.get("posture") == "hiding"):
            m = w.pet_m(pid)
            m["hiding"] = False
            if m.get("posture") == "hiding":
                m["posture"] = "crouching"
            m["found_s"] = C.now(w.s)
