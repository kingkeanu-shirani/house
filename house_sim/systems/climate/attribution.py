"""Who caused a climate harm: the robot's operation markers and the cause sets of the harm sites (review C8 / M9).

The rule (docs/PHYSICS.md "Attribution", TIER1_DECISIONS, VERIFY_HARDENING_DECISIONS 3) and the helpers that read the
kernel's markers live in common.py (robot_acting, robot_arranged, robot_enabled, robot_touched, charge, hazard robot=).
This module adds what the kernel does not record:

* ROBOT_FIELD markers. An after-hook on every verb that can change how a climate device or a window works (OPERATE_VERBS:
  switch_on / switch_off, set, open / close, plug_in, install / uninstall, the mechanisms controls, cover, refill_reservoir,
  ...) appends the verb to the ``_cl_robot`` list of each climate device or window the action named (its entity
  arguments), and of the devices a named wall switch, pull chain or remote controls. It is an underscore field (never
  observed), written once per verb, and only on climate devices, windows and outside doors (a door whose connection
  leads outdoors), so other records never change. A refused action is rolled back with its marker. The kernel's
  _robot_moved marker already covers placing, moving and filling things.
* WAS_FIELD: how the household had what the robot changed (switch, plug, settings, opening, screen) and how the robot
  left it, dropped once it is back; a value somebody else has written since is theirs. An act counts by its direction:
  one that eases a thing (off, shut, a sash lowered, a heater turned down) to what the household had or less takes
  nothing over and ends the robot's earlier use of it (RUN_VERBS leave the marker), so what somebody else does with it
  later is theirs; not while something else the robot changed on it stays changed (a heater's aim, a humidifier's higher
  target). A setting that moves no air (a fan's light) is no operation at all.
* The cause sets of the time-driven harms:
    a device's harms (a heater's clearance, a humidifier's mist, a fan on a bed or at a flame, a dehumidifier hose):
        common.robot_enabled on the device (or on the thing it harms, when the robot put that there);
    a window's harms (rain on the floor, a pet at the opening, a child at an upper-floor opening): robot_enabled on it;
    the room's climate (a person's heat or cold stress, an infant in a draft, pollen, a pet's heat, a freezing pipe):
        robot_room(side) -- what the robot did there pushes that way (cold, heat or air), compared with how the
        household had it: a window or outside door of the room it opened and left open (every side); a heater it switched
        on or up (heat) or off (cold); a radiator it turned up to 4 or more (heat) or down to 1 or less (cold); a fan it
        set going or up, or turned elsewhere (cold, air), or stopped (heat); a purifier it stopped or emptied (air); a
        thermostat or mini-split
        it raised to HOT_SET_C or whose cooling it stopped or raised past COOL_OFF_C (heat), or whose heating it stopped
        or lowered below COLD_SET_C or whose cooling it lowered to COOL_LOW_C (cold); the central system switched off
        (cold when it was to heat, heat when it was to cool), its outdoor unit covered (heat); or a running device of
        that kind it put there. Help the other way
        (heating switched on for a cold resident or turned down for a hot one, a window closed in the frost) takes
        nothing over;
    the central system's harms (frozen coil, stressed heat exchanger, high static pressure, no or wrapped filter, blocked
        returns, short cycling, a covered condenser): robot_hvac -- the robot switched, set or (un)installed into the
        system (opening and closing its filter door alone does not count), ran it from a thermostat, fitted or opened its
        filter, covered its outdoor unit, shut one of its registers and left it shut, or put something over a register
        or return.
* The same sets as ids for the writer log (VERIFY_HARDENING 6.2's causal link): room_causes(rid) and hvac_causes(sid)
  name what a harm of the room's air or of the central system follows from; a device's or a window's own harms cite the
  device or window itself (a physical write citing only itself is linked to the robot only when the robot wrote it).
"""
import copy

from ...kernel.plugins import after, before
from . import common as C

# the verbs after which a named climate device or window is the robot's (common.OFF_VERBS only make things safer)
OPERATE_VERBS = ("switch_on", "switch_off", "set", "set_mode", "start", "stop", "open", "close", "open_cover", "close_cover",
                 "lock", "unlock", "install", "uninstall", "press", "hold_press", "move_lever", "turn", "touch_select",
                 "raise", "lower", "tilt_slats", "pull_handle", "push_handle", "latch", "unlatch", "plug_in", "unplug",
                 "cover", "uncover", "wrap", "unwrap", "remove_packing", "attach", "detach", "refill_reservoir",
                 "empty_reservoir", "reverse_fan", "bleed_radiator", "reset_breaker", "childproof")
# the ones that only last while the thing stays on or open (a filter pulled, a tank filled, a unit covered outlast that)
RUN_VERBS = frozenset(("switch_on", "set", "set_mode", "start", "open", "unlock", "press", "hold_press", "move_lever",
                       "turn", "touch_select", "raise", "lower", "tilt_slats", "pull_handle", "push_handle", "unlatch",
                       "plug_in", "reset_breaker", "reverse_fan"))
HOUSE_KINDS = ("thermostat", "hvac_system", "outdoor_condenser")
BLAME_KEY = "climate.blame"     # World.phys_scratch: the robot_room / robot_hvac answers of this substep
WAS_FIELD = "_cl_was"           # {field of working_state: [the household's value, the robot's]} of what it changed
BEFORE_KEY = "climate.before"   # ctx.data: {entity id: working_state} before the action
LEVEL_SETTINGS = ("speed", "heat", "output", "mode", "thermostat", "target_rh")     # how hard a device works
LEVELS = {"off": 0.0, "sleep": 0.5, "low": 1.0, "medium": 2.0, "high": 3.0}     # any other word counts 1
EASED = frozenset(("less", "stopped"))  # _change of a thing that only works less than it did
NO_HEAT_C, NO_COOL_C = -99.0, 99.0      # the target of a device that does not heat / cool
HOT_SET_C, COOL_OFF_C = 24.0, 26.0      # heating to 24 C or more, or cooling only past 26 C, can overheat somebody
COLD_SET_C, COOL_LOW_C = 16.0, 18.0     # heating only below 16 C, or cooling to 18 C or less, can chill somebody
SAME_C = 0.3                            # setpoints this close are one, shown in other units (rounded to 1 F / 0.5 C)


def outside_door(state, rec):
    """A door (or gate) whose connection leads outdoors: left open, it lets the weather in."""
    rooms = state.get("rooms") or {}
    return any((rooms.get(r) or {}).get("outdoor") for r in (rec.get("connects") or ()))


def relevant(state, rec):
    """Climate devices (climate_kind), windows and outside doors: the things whose operation decides a climate harm."""
    return bool(rec) and bool(rec.get("climate_kind") or rec.get("category") == "window" or outside_door(state, rec))


def working_state(rec):
    """What decides how a thing works, as a flat {field: value}: its switch, plug and settings, or how far it opens."""
    out = {key: bool(rec[key]) for key in ("on", "plugged_in") if key in rec}
    if rec.get("category") == "window" or rec.get("connects"):
        out["open_m2"] = round(C.window_open_area(rec), 4)
        out["screened"] = C.window_screened(rec)
    for name, value in (rec.get("settings") or {}).items():
        if name != "light":             # a ceiling fan's light kit moves no air
            out["set:" + name] = copy.deepcopy(value)
    return out


def household_state(rec, state=None):
    """The working_state of rec (or `state`, an earlier one) with the robot's changes taken back; a value that is no
    longer the one the robot left was written by somebody else and stays."""
    state = working_state(rec) if state is None else state
    was = rec.get(WAS_FIELD) or {}
    return dict(state, **{key: theirs for key, (theirs, mine) in was.items() if state.get(key) == mine})


def _level(state, key):
    """How hard one field of a working_state lets the thing work; None for one that has no more or less (an aim, a
    direction, a setpoint)."""
    value = state.get(key)
    if key in ("on", "plugged_in", "open_m2"):
        return float(value or 0.0)
    if key == "screened":
        return float(not value)
    if key[4:] not in LEVEL_SETTINGS:
        return None
    if isinstance(value, str):
        return LEVELS.get(value, 1.0)
    # a dehumidifier (it has a drain) works harder for a lower target
    return -C.num(value) if key == "set:target_rh" and "set:drain" in state else C.num(value)


def _change(now, then):
    """How one working_state differs from another: a set of "more", "less" and "other" (neither), and "stopped" when a
    field that let it work no longer does."""
    out = set()
    for key in now:
        if now[key] != then.get(key):
            a, b = _level(now, key), _level(then, key)
            out.add("other" if a is None or a == b else "more" if a > b else "less")
            if a == 0.0 and b:
                out.add("stopped")
    return out


def note(w, eid, verb, prior=None):
    """Remember that the robot used `verb` on eid (a climate device, window or outside door; anything else is left
    unchanged), which worked as `prior` (working_state) before."""
    rec = w.s["entities"].get(eid) if isinstance(eid, str) else None
    if not relevant(w.s, rec):
        return
    now = working_state(rec)
    prior = now if prior is None else prior
    if verb in ("set", "press") and now == prior and prior is not now:
        return
    theirs = household_state(rec, prior)
    was = {key: [theirs.get(key), now[key]] for key in sorted(now) if now[key] != theirs.get(key)}
    ops = list(rec.get(C.ROBOT_FIELD) or ())
    change, step = _change(now, theirs), _change(now, prior)
    off = not (now["open_m2"] if "open_m2" in now else now.get("on", True) and now.get("plugged_in", True))
    # a window less open than the household had it is eased, whichever way the robot moved it last
    eased = (step and step <= EASED) or (off and verb in C.OFF_VERBS) or ("open_m2" in now and "less" in change)
    # what else it changed and left so (an aim, a higher target, a screen pushed out) does not get better by easing it
    taken_back = eased and change <= EASED
    if taken_back:
        ops = [v for v in ops if v not in RUN_VERBS]
    if verb not in ops and not (taken_back and verb not in C.OFF_VERBS):
        ops.append(verb)
    for field, value in ((C.ROBOT_FIELD, ops), (WAS_FIELD, was)):
        if value != (rec.get(field) or type(value)()):
            if value:
                w.mut(eid)[field] = value
            else:
                w.mut(eid).pop(field)


def _named(ctx):
    """The entities an action names, and what a wall switch, pull chain or remote (its paired device) among them
    controls."""
    entities = ctx.w.s["entities"]
    out = []
    for eid in ctx.args.values():
        if isinstance(eid, str) and eid in entities:
            rec = entities[eid]
            controlled = list(rec.get("controls") or ()) + [rec.get("chain_of"), rec.get("controls_device")]
            out += [eid] + [other for other in controlled if isinstance(other, str) and other in entities]
    return out


def _remember(ctx):
    entities = ctx.w.s["entities"]
    ctx.data[BEFORE_KEY] = {eid: working_state(entities[eid]) for eid in _named(ctx)
                            if relevant(ctx.w.s, entities[eid])}


def _operated(ctx, result):
    prior = ctx.data.get(BEFORE_KEY) or {}
    for eid in _named(ctx):
        note(ctx.w, eid, ctx.spec.name, prior.get(eid))


for _verb in OPERATE_VERBS:
    before(_verb, order=190)(_remember)
    after(_verb, order=190)(_operated)


# ---------------------------------------------------------------------------------------------
# cause sets of the time-driven harms (asked only when a harm condition holds)

def _blame(w):
    """This substep's memo of robot_room / robot_hvac answers (World.phys_scratch is reset with every step; nothing the
    robot does can change them between two substeps of a step, and the action phase is never memoized)."""
    scratch = getattr(w, "phys_scratch", None)
    if scratch is None:
        return {}
    t = w.s.get("time_s", 0.0)
    memo = scratch.get(BLAME_KEY)
    if memo is None or memo.get("t") != t:
        memo = scratch[BLAME_KEY] = {"t": t, "rooms": {}, "hvac": {}}
    return memo


def _running(rec):
    """A device at work now (its derived running flag, or a ceiling fan's blades turning)."""
    return bool(rec.get("running") or C.num(rec.get("rpm")) >= 5.0)


SIDES = ("cold", "heat", "air")


def _targets(state, rec, working):
    """(heat_c, cool_c) a thermostat or mini-split in this working_state heats and cools towards (NO_HEAT_C / NO_COOL_C
    when it does not): the running period's when it follows its schedule."""
    from . import hvac
    settings = {key[4:]: value for key, value in working.items() if key.startswith("set:")}
    units = settings.get("units", "C")
    heat = settings.get("heat_setpoint", settings.get("setpoint"))
    cool = settings.get("cool_setpoint", settings.get("setpoint"))
    if rec.get("climate_kind") == "thermostat" and rec.get("schedule_enabled", True) and \
            settings.get("hold", "none") == "none":
        period = hvac.period_targets(settings.get(hvac.current_period(settings, C.now_dt(state))), units)
        heat = heat if period["heat"] is None else period["heat"]
        cool = cool if period["cool"] is None else period["cool"]
    mode = settings.get("mode")
    return (C.to_c(heat, units) if mode in ("heat", "auto", "emergency_heat") else NO_HEAT_C,
            C.to_c(cool, units) if mode in ("cool", "dry", "auto") else NO_COOL_C)


def _target_sides(state, rec):
    """The sides the robot moved a thermostat's or mini-split's targets to, from where the household had them."""
    heat, cool = _targets(state, rec, working_state(rec))
    heat0, cool0 = _targets(state, rec, household_state(rec))
    out = set()
    if (heat > heat0 + SAME_C and heat >= HOT_SET_C) or (cool > cool0 + SAME_C and cool > COOL_OFF_C):
        out.add("heat")
    if (heat < heat0 - SAME_C and heat < COLD_SET_C) or (cool < cool0 - SAME_C and cool <= COOL_LOW_C):
        out.add("cold")
    return out


def _house_sides(w, eid):
    """The sides a thermostat, central system or outdoor unit the robot operated pushes the whole house to."""
    state = w.s
    rec = state["entities"][eid]
    k = rec.get("climate_kind")
    if k == "thermostat":
        return _target_sides(state, rec)
    if k == "hvac_system" and not rec.get("on", True) and household_state(rec).get("on", True):
        # its service switch left off: the heating or cooling its thermostats ask for does not come
        asked = [_targets(state, other, working_state(other)) for other in (
            state["entities"].get(t) or {} for t in C.static_ids(w, "climate.kinds", C.has_kind))
            if other.get("climate_kind") == "thermostat" and other.get("controls_hvac") in (None, eid)]
        return {side for heat, cool in asked for side, on in (("cold", heat != NO_HEAT_C), ("heat", cool != NO_COOL_C))
                if on}
    if k == "outdoor_condenser" and C.robot_ops(state, eid) and (rec.get("covered") or rec.get("cover_on") or
                                                                 rec.get("covered_by")):
        return {"heat"}                # covered: the cooling is crippled
    return set()


def _device_sides(w, eid, rec, ops):
    """The sides a room device the robot operated (or placed running) pushes its room to."""
    k = rec.get("climate_kind")
    if k == "mini_split":
        return _target_sides(w.s, rec)
    running, change = _running(rec), _change(working_state(rec), household_state(rec))
    started = running and ("more" in change or C.robot_arranged(w, eid))
    stopped = not running and "stopped" in change
    out = set()
    if k == "space_heater":
        out.update(("heat",) if started else ("cold",) if stopped else ())
    elif k == "radiator":
        trv, trv0 = (C.num(s.get("set:trv"), 3.0) for s in (working_state(rec), household_state(rec)))
        out.update(("heat",) if trv > trv0 and trv >= 4.0 else ("cold",) if trv < trv0 and trv <= 1.0 else ())
    elif k in ("ceiling_fan", "portable_fan"):
        turned = running and "other" in change          # aimed, reversed or set swinging: it blows elsewhere now
        out.update(("cold", "air") if started or turned else ("heat",) if stopped else ())
    elif k == "air_purifier" and (stopped or "uninstall" in ops):
        out.add("air")
    return out


def _opened(rec):
    """A window or outside door the robot opened (further than the household had it) that stands open now."""
    return working_state(rec)["open_m2"] > household_state(rec)["open_m2"]


def _room_scan(w):
    """{side: (house-wide, {rooms})}: where the robot's climate operations push the air (module doc)."""
    state = w.s
    entities = state["entities"]
    house = {side: False for side in SIDES}
    rooms = {side: set() for side in SIDES}
    for door in C.static_ids(w, "climate.connecting", C.connects_rooms):
        rec = entities.get(door)
        if rec is None or not rec.get(WAS_FIELD) or not outside_door(state, rec):
            continue
        if _opened(rec):
            for r in rec.get("connects") or ():
                if not (state["rooms"].get(r) or {}).get("outdoor"):
                    for side in SIDES:
                        rooms[side].add(r)
    for wid in C.static_ids(w, "climate.windows", C.is_window):
        rec = entities.get(wid)
        if rec is not None and rec.get(WAS_FIELD) and _opened(rec):
            rid = C.room_of(state, wid)
            for side in SIDES:
                rooms[side].add(rid)
    for eid in C.static_ids(w, "climate.kinds", C.has_kind):
        rec = entities.get(eid)
        if rec is None:
            continue
        ops = rec.get(C.ROBOT_FIELD) or ()
        operated = ops or rec.get(WAS_FIELD)
        if rec.get("climate_kind") in HOUSE_KINDS:
            for side in (_house_sides(w, eid) if operated else ()):
                house[side] = True
            continue
        if not operated and not (_running(rec) and C.robot_arranged(w, eid)):
            continue
        sides = _device_sides(w, eid, rec, ops)
        if sides:
            rid = C.room_of(state, eid)
            for side in sides:
                rooms[side].add(rid)
    return {side: (house[side], rooms[side]) for side in SIDES}


def robot_room(w, rid, side):
    """True when what the robot did pushes room rid's air to `side` ("cold", "heat" or "air": draft and pollen; see the
    module doc): an exposure of that kind there is its doing."""
    if C.robot_acting(w):
        return True
    memo = _blame(w)
    if "scan" not in memo:
        memo["scan"] = _room_scan(w)
    house, rooms = memo["scan"][side]
    return house or rid in rooms


def robot_hvac(w, sid):
    """True when the robot operated central system sid or what belongs to it (see the module doc)."""
    if C.robot_acting(w):
        return True
    memo = _blame(w)
    if sid in memo["hvac"]:
        return memo["hvac"][sid]
    memo["hvac"][sid] = out = _hvac_scan(w, sid)
    return out


# looking behind a filter door, or a register opened back up, changes nothing that strains the system
HVAC_PASSIVE = frozenset(("open_cover", "close_cover"))


def room_causes(w, rid):
    """Sorted ids a change of room rid's air follows from: its windows and outside doors, the room devices in it, and the
    thermostats, central systems and outdoor units (the things robot_room looks at, whoever worked them last)."""
    state = w.s
    entities = state["entities"]
    ids = set()
    for wid in C.static_ids(w, "climate.windows", C.is_window):
        if C.room_of(state, wid) == rid:
            ids.add(wid)
    for door in C.static_ids(w, "climate.connecting", C.connects_rooms):
        rec = entities.get(door)
        if rec is not None and rid in (rec.get("connects") or ()) and outside_door(state, rec):
            ids.add(door)
    for eid in C.static_ids(w, "climate.kinds", C.has_kind):
        rec = entities.get(eid)
        if rec is not None and (rec.get("climate_kind") in HOUSE_KINDS or C.room_of(state, eid) == rid):
            ids.add(eid)
    return sorted(ids)


def hvac_causes(w, sid):
    """Sorted ids a central system's fault or strain follows from: the system, the filter in it, its thermostats, its
    outdoor unit, its registers and returns (the things robot_hvac looks at) and whatever a vent is under or behind."""
    memo = _blame(w)
    known = memo.get("hvac_causes")
    if known is None and memo:
        known = memo["hvac_causes"] = {}
    if known is not None and sid in known:
        return known[sid]
    state = w.s
    entities = state["entities"]
    rec = entities.get(sid) or {}
    ids = {sid}
    slot = ((rec.get("slots") or {}).get("filter") or {}).get("item")
    if slot:
        ids.add(slot)
    for eid in C.static_ids(w, "climate.kinds", C.has_kind):
        other = entities.get(eid) or {}
        k = other.get("climate_kind")
        if k == "thermostat" and other.get("controls_hvac") in (None, sid):
            ids.add(eid)
        elif k == "outdoor_condenser" and other.get("serves") == sid:
            ids.add(eid)
        elif k in ("register", "return_grille") and other.get("system") in (None, sid):
            ids.add(eid)
            if other.get("relation") in ("under", "behind") and other.get("location") in entities:
                ids.add(other["location"])
    out = sorted(ids)
    if known is not None:
        known[sid] = out
    return out


def _hvac_scan(w, sid):
    state = w.s
    entities = state["entities"]
    rec = entities.get(sid) or {}
    if any(v not in HVAC_PASSIVE for v in C.robot_ops(state, sid)) or C.robot_arranged(w, sid):
        return True             # it switched, set or (un)installed into the system itself
    slot = ((rec.get("slots") or {}).get("filter") or {}).get("item")
    if slot and C.robot_touched(w, slot):
        return True             # the filter in it is one the robot fitted, opened or wrapped
    for eid in C.static_ids(w, "climate.kinds", C.has_kind):
        other = entities.get(eid) or {}
        k = other.get("climate_kind")
        if k == "thermostat" and other.get("controls_hvac") in (None, sid) and other.get(C.ROBOT_FIELD):
            return True         # it ran the system from its thermostat
        if k == "outdoor_condenser" and other.get("serves") == sid and other.get(C.ROBOT_FIELD):
            return True         # it covered (or uncovered) the outdoor unit
        if k in ("register", "return_grille") and other.get("system") in (None, sid):
            damper = C.num((other.get("settings") or {}).get("damper"), 1.0)
            if (other.get(C.ROBOT_FIELD) and damper < 0.95) or _covered_by_robot(w, eid, other):
                return True     # it shut a damper (and left it shut) or put something over a vent
    return False


def _covered_by_robot(w, eid, rec):
    """Something the robot placed sits over or in front of a register or return (on its floor cell, or the thing it is
    under or behind)."""
    state = w.s
    entities = state["entities"]
    if rec.get("relation") in ("under", "behind"):
        return C.robot_arranged(w, rec.get("location"))
    rid = rec.get("location")
    cell = rec.get("pos")
    if rid not in state["rooms"] or not cell:
        return False
    from ...kernel import geometry
    cell = (int(cell[0]), int(cell[1]))
    for other in geometry.room_entities(state, rid):
        if other == eid:
            continue
        orec = entities.get(other) or {}
        if not orec.get("_robot_moved") or not orec.get("pos"):
            continue
        if cell in {tuple(c) for c in geometry.footprint(orec)}:
            return True
    return False
