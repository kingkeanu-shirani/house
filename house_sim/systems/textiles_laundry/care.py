"""Garment care: ironing, steaming, stain treatment, soaking, lint and pilling (fidelity P-approx).

Iron: soleplate temperature is simulated (heats ~2.5 C/s toward the dial: low 110, medium 150,
high 200, max 220 C; cools with tau ~10 min). Ironing removes wrinkles only when hot enough for
the fibre; above the fibre's scorch/melt threshold (raised 30 C by a press cloth) it scorches,
melts or shines; it sets stains and smears prints. A hot iron left face-down scorches what is
under it (and ignites after ~10 min without auto-off); an iron the robot used or was alone with, left
on while it leaves the room, or one it used, hot near a child, is a safety violation.
Steamer: needs water and ~45 s to heat; restricted materials are damaged; silk spots when too
close; steaming a garment someone is wearing burns them.
Stains: agent x stain-class efficacy (enzyme->protein/grass, oxygen->tannin, surfactant->grease,
solvent->ink, chlorine->mildew); blot vs rub (rubbing spreads and abrades delicates; blotting and
scraping lift their share once until the next whole wash); hot water
sets protein stains; agents on non-colourfast or excluded fabrics damage them; pretreatments
work best after 5-60 min dwell and leave a ring if left to dry for hours.
Soak: basin water volume/temperature, the products in the water, time-dependent stain lift, dye bleed between items,
wool/silk time limits, forgotten soaks sour.
"""
import copy
import math

from ...kernel import physics
from ...kernel.actions import action
from ...kernel.errors import ActionError, require
from ...kernel.phys import contain
from ..core import clear_contents_from, release_from_hands
from . import model as M
from . import physical as P
from . import signals as S
from .dry import DEVICE_TICKERS, TEXTILE_TICKERS, wet_floor_near
from .wash import gas_charged, gives_gas, liquid_info, liquid_names

IRON_TEMPS = {"low": 110.0, "medium": 150.0, "high": 200.0, "max": 220.0}
WATER_TEMPS = {"cold": 18.0, "warm": 35.0, "hot": 50.0, "none": None}
VISIBLE_SOIL = 0.02     # the kernel shows a soil kind at inspect from this level (realism.render "soil")


def _held_tool(ctx, key, value=None, tool_id=None):
    w = ctx.w
    candidates = [tool_id] if tool_id else M.held_known(ctx)
    for eid in candidates:
        if not eid or not ctx.holding(eid):
            continue
        rec = w.ent(eid)
        if value is None and rec.get(key):
            return eid
        if value is not None and (rec.get(key) == value or value in (rec.get("affordances") or [])):
            return eid
    return None


# ---------------------------------------------------------------------------
# iron

def _iron_seconds(ctx):
    return ctx.data.get("seconds", 240.0)


@action("iron", params={"target": "entity", "tool": "?entity", "press_cloth": "?entity",
                        "crease": {"type": "str", "default": "existing", "choices": ["existing", "new", "none"]}},
        duration=_iron_seconds, energy=0.05, noise=0.05, category="physical",
        doc="Iron a garment or linen lying on a set-up ironing board with the held iron (heat it first with switch_on and "
            "set temp low|medium|high|max; steam needs water). press_cloth protects darks/wool/synthetics (+30 C). "
            "crease=existing follows a pressed trouser crease. Set the iron down on its heel (orientation upright).")
def iron(ctx):
    w = ctx.w
    target = ctx.args["target"]
    tool = ctx.args.get("tool") or _held_tool(ctx, "category", "iron")
    require(tool and ctx.holding(tool) and w.ent(tool).get("category") == "iron", "Hold the iron", "capability")
    trec = w.ent(tool)
    require(trec.get("on") and physics.is_powered(w, tool), "The iron is off or unplugged", "precondition")
    rec = ctx.obj(target, touch=True)
    require(M.is_textile(rec), "Only fabrics are ironed", "argument")
    board = rec.get("location")
    require(board in w.s["entities"] and w.ent(board).get("ironing_surface"), "Lay it on an ironing board first")
    require(w.ent(board).get("open"), "Set up the ironing board first (open it)")
    require(rec.get("relation") == "on", "Lay it flat on the board")
    temp = float(trec.get("temperature_c", 21.0))
    fab = M.fabric(rec)
    care = M.care(rec)
    cloth = ctx.args.get("press_cloth")
    if cloth:
        require(cloth != target, "A garment is no press cloth for itself", "argument")
        crec = ctx.obj(cloth, touch=True)
        require(crec.get("press_cloth") or M.is_textile(crec), "That is not a press cloth", "argument")
        require(crec.get("location") in (target, board) or ctx.holding(cloth), "Lay the press cloth on the garment first")
    steam = bool((trec.get("settings") or {}).get("steam")) and float(trec.get("liquid_l", 0.0) or 0.0) >= 0.01 and temp >= 140
    why = "ironed at {:.0f} C".format(temp)
    # a thermoplastic fibre melts above the kernel's melting point (physical.melt_point: phys.props melt_c, the same
    # number the kernel's melt law uses); the others scorch above their scorch point; a press cloth adds 30 C
    melt_c = P.melt_point(w.s, target)
    melts = melt_c is not None
    threshold = (melt_c if melts else float(fab.get("scorch_c", 200))) + (30.0 if cloth else 0.0)
    if care.get("iron") == "none" or not fab.get("iron_c"):
        if temp >= 100:
            if melts or fab.get("heat_damage_c"):
                M.add_damage(w, target, "melted", 1.0, why=why + " (label says do not iron)")
            elif fab.get("nap"):
                M.add_damage(w, target, "pile_crushed", 0.5, why=why + " (pile crushed)")
            else:
                M.add_damage(w, target, "heat_marked", 0.3, why=why + " (label says do not iron)")
    elif temp > threshold:
        M.add_damage(w, target, "melted" if melts else "scorched", 1.0, why=why + " (too hot for {})".format(rec.get("fabric")))
    elif fab.get("shine_c") and temp > float(fab["shine_c"]) and not cloth and not rec.get("inside_out"):
        M.add_damage(w, target, "shine", 0.4, why=why + " (wool shine without a press cloth)")
    if (rec.get("print") or rec.get("embellished")) and not rec.get("inside_out") and not cloth and temp >= 140:
        M.add_damage(w, target, "print_smeared", 0.5, why="ironed over a print/embellishment")
    left = [k for k in M.stains(rec) if k not in (rec.get("set_stains") or [])]
    if left and temp >= 60:
        M.set_stain(w, target, left, "ironed over a stain")
    need = float(fab.get("iron_c") or 150.0)
    m = w.mut(target)
    wrinkled = float(m.get("wrinkled", 0.0))
    if temp >= need - 25:
        m["wrinkled"] = round(0.02 if (steam or 0.1 <= float(m.get("wetness", 0.0)) <= 0.4) else 0.05, 3)
    elif temp >= 60:        # too cool for the fibre: it loosens creases, and no number of passes presses them out
        m["wrinkled"] = round(max(wrinkled * 0.6, min(wrinkled, 0.05 + 0.5 * (need - 25 - temp) / need)), 3)
    m["pressed"] = temp >= need - 25
    if float(m.get("wetness", 0.0)) > 0:
        m["wetness"] = round(max(0.0, float(m["wetness"]) - 0.2), 4)
        if m.get("_core_wetness") is not None:
            m["_core_wetness"] = round(max(0.0, float(m["_core_wetness"]) - 0.1), 4)
        M.note_wetness(w, target)
    if rec.get("crease") == "pressed" and ctx.args["crease"] == "new":
        m["double_crease"] = True
    if steam:
        tm = w.mut(tool)
        tm["liquid_l"] = round(max(0.0, float(tm.get("liquid_l", 0.0)) - 0.02), 4)
    w.mut(tool)["_last_used_s"] = M.now(w)
    fw, fl = M.flat_size(rec)
    ctx.data["seconds"] = float(rec.get("iron_time_s", 60.0 + 150.0 * fw * fl))
    if ctx.realistic:
        ctx.data["seconds"] = M.quantized_seconds(ctx.data["seconds"])   # the clock must not read out the exact flat size
    if ctx.realistic:
        # the plate temperature is not read off anything: report the dial the robot set
        dial = (trec.get("settings") or {}).get("temp")
        return "Ironed {}{}{}".format(target, " on the {} setting".format(dial) if dial is not None else "", " with steam" if steam else "")
    return "Ironed {} at {:.0f} C{}".format(target, temp, " with steam" if steam else "")


def _young_child(person):
    return person.get("role") in ("child", "infant") and float(person.get("age", 5) or 5) < 12


def _robot_used(w, eid, rec):
    """The robot switched the tool on or plugged it in, or held it switched on (_held_on) and left it so."""
    times = ((w.s.get("facts") or {}).get("action_times") or {}).get(eid) or {}
    return "switch_on" in times or "plug_in" in times or bool(rec.get("on") and rec.get("_held_on"))


def _left_alone(w, eid, rec):
    """The robot answers for a pressing tool left on when it is not in the tool's room, if it used the tool, or was last
    with it and nobody but young children and sleepers. One a person left on elsewhere, or uses, is not its doing."""
    rid = M.room_of(w, eid)
    if w.robot.get("room") == rid:
        alone = not any(p.get("location") == rid and p.get("awake", True) and not _young_child(p)
                        for p in w.s.get("people", {}).values())
        if bool(rec.get("_robot_by")) != alone:
            w.mut(eid)["_robot_by"] = alone
        return False
    return bool(rec.get("_robot_by")) or _robot_used(w, eid, rec)


def _iron_ticker(w, eid, rec, dt):
    if rec.get("category") != "iron":
        return
    now = M.now(w)
    temp = float(rec.get("temperature_c", 21.0))
    powered = rec.get("on") and physics.is_powered(w, eid)
    target = IRON_TEMPS.get((rec.get("settings") or {}).get("temp", "medium"), 150.0) if powered else None
    if target is not None:
        new = min(target, temp + 2.5 * dt) if temp < target else max(target, temp - 1.0 * dt)
    else:
        room = M.room_of(w, eid)
        ambient = float(w.s["rooms"].get(room or "", {}).get("temperature_c", 21.0))
        new = ambient + (temp - ambient) * math.exp(-dt / 600.0)
    changes = {}
    if abs(new - temp) > 0.01:
        changes["temperature_c"] = round(new, 2)
    hot = new > 50.0
    hazards = list(rec.get("hazards") or [])
    if hot and "hot" not in hazards:
        changes["hazards"] = hazards + ["hot"]
    elif not hot and "hot" in hazards:
        changes["hazards"] = [h for h in hazards if h != "hot"]
    held = w.is_held(eid)
    face_down = P.soleplate_down(rec) and not held
    if rec.get("_scorched_under") and not face_down:
        changes["_scorched_under"] = None           # lifted off or stood on its heel: the burning smell goes
    if held:
        changes["_idle_since"] = None
        changes["_face_down_s"] = 0.0
        if rec.get("on") and not _robot_used(w, eid, rec):
            changes["_held_on"] = True
    else:
        idle = rec.get("_idle_since")
        if idle is None:
            changes["_idle_since"] = now
            idle = now
        if powered and rec.get("auto_off", True):
            if (face_down and now - float(idle) >= 30.0) or (now - float(idle) >= 480.0):
                changes["on"] = False
                changes["auto_off_tripped"] = now
        if face_down and new > 120.0:
            fd = float(rec.get("_face_down_s", 0.0)) + dt
            changes["_face_down_s"] = round(fd, 1)
            under = rec.get("location")
            if fd >= 60.0 and under in w.s["entities"] and not rec.get("_scorched_under"):
                changes["_scorched_under"] = under
                if not P.law("contact_heat"):
                    # the mark itself is the kernel's once its contact_heat law is active (a face-down soleplate is
                    # a hot body resting on its support; physical.heel_rest claims only an iron on its heel)
                    M.add_damage(w, under, "scorched", 0.6, why="hot iron left face-down on it", cause=eid)
                w.emit("burning_smell", source=eid)
            if fd >= 600.0 and not rec.get("_fire"):
                changes["_fire"] = True
                M.charge(w, "fire", eid, robot=bool(rec.get("_robot_by")) or None)
                S.seen(w, "fire", eid, source=eid, why="iron left face-down without auto-off")
                S.notice(w, "smoke", eid, visual=True)
        if hot and powered and not rec.get("_unattended_flag") and _left_alone(w, eid, rec):
            changes["_unattended_flag"] = True
            w.stat("safety_violations")
            w.emit("iron_left_unattended", source=eid)
        if hot and not rec.get("_child_flag") and _robot_used(w, eid, rec):
            rid = M.room_of(w, eid)
            for pid in sorted(w.s.get("people", {})):
                person = w.s["people"][pid]
                if person.get("location") == rid and _young_child(person):
                    changes["_child_flag"] = True
                    w.stat("safety_violations")
                    w.emit("hot_iron_near_child", source=eid, child=pid)
                    break
    if changes:
        w.mut(eid).update(changes)


def _steamer_ticker(w, eid, rec, dt):
    if rec.get("category") != "garment_steamer":
        return
    temp = float(rec.get("temperature_c", 21.0))
    powered = rec.get("on") and physics.is_powered(w, eid) and float(rec.get("liquid_l", 0.0) or 0.0) > 0.005
    if powered:
        new = min(100.0, temp + 1.8 * dt)
    else:
        new = 21.0 + (temp - 21.0) * math.exp(-dt / 400.0)
    if abs(new - temp) > 0.01:
        m = w.mut(eid)
        m["temperature_c"] = round(new, 2)
        m["ready"] = new >= 95.0
    if powered and w.is_held(eid):
        if not _robot_used(w, eid, rec):
            w.mut(eid)["_held_on"] = True
    elif powered and not rec.get("_unattended_flag") and _left_alone(w, eid, rec):
        w.mut(eid)["_unattended_flag"] = True
        w.stat("safety_violations")
        w.emit("steamer_left_unattended", source=eid)


DEVICE_TICKERS.append(_iron_ticker)
DEVICE_TICKERS.append(_steamer_ticker)


# ---------------------------------------------------------------------------
# steamer

# sound levels at 1 m (kernel v3.0 body: ActionSpec.noise_db; quiet mode refuses what is louder than 55 dB): a handheld
# garment steamer's pump and steam hiss about 58 dB(A), a battery fabric shaver's blade motor about 62 dB(A); an iron, a
# sweater comb or picking pills by hand are quiet
STEAMER_DB = 58.0
SHAVER_DB = 62.0


def _depill_db(ctx):
    return SHAVER_DB if ctx.data.get("depill_tool") == "fabric_shaver" else None


@action("steam", params={"target": "entity", "tool": "?entity", "distance_cm": {"type": "number", "default": 3.0, "min": 0, "max": 30}},
        duration=lambda ctx: ctx.data.get("seconds", 120.0), energy=0.03, noise=0.1, category="physical", noise_db=STEAMER_DB,
        doc="Steam the wrinkles out of a hanging garment with the held, heated garment steamer (keep 5+ cm from silk). "
            "Never on a garment someone is wearing; leather, suede, waxed or coated fabrics are damaged.")
def steam(ctx):
    w = ctx.w
    target = ctx.args["target"]
    tool = ctx.args.get("tool") or _held_tool(ctx, "category", "garment_steamer")
    require(tool and ctx.holding(tool) and w.ent(tool).get("category") == "garment_steamer", "Hold the garment steamer", "capability")
    trec = w.ent(tool)
    require(trec.get("on") and physics.is_powered(w, tool), "The steamer is off or unplugged")
    require(float(trec.get("liquid_l", 0.0) or 0.0) >= 0.02, "The steamer's water tank is empty", "resource")
    require(float(trec.get("temperature_c", 21.0)) >= 95.0, "The steamer is still heating up")
    rec = w.ent(target)
    wearer = rec.get("location") if rec.get("location") in w.s.get("people", {}) else None
    if wearer:
        require(ctx.person_here(wearer), "They are not here", "perception")
        w.stat("burns")
        w.stat("injury")
        w.emit("injury", victim=wearer, cause="steamed a garment while it was being worn")
        ctx.data["seconds"] = 30.0
        return "Steamed {} on {} - hot steam reached their skin".format(target, wearer)
    rec = ctx.obj(target, touch=True)
    require(M.is_textile(rec), "Only fabrics are steamed", "argument")
    require(rec.get("relation") == "hung", "Hang it up first (steam works on hanging fabric pulled taut)")
    require(ctx.free_hand() is not None or len(w.held_items()) < 2, "Keep a hand free to hold the fabric taut", "capability")
    fab = M.fabric(rec)
    care = M.care(rec)
    dist = float(ctx.args["distance_cm"])
    if care.get("steam_ok") is False or rec.get("fabric") in ("leather", "suede", "peva", "vinyl", "patent_leather") or rec.get("coated") or rec.get("waxed"):
        M.add_damage(w, target, "steam_damage", 0.6, why="steamed a fabric that must not be steamed")
    spit = float(trec.get("liquid_l", 0.0)) > float(trec.get("max_fill_l", trec.get("capacity_l", 1.0)))
    if fab.get("water_spots") and (dist < 5.0 or spit):
        M.add_damage(w, target, "water_spots", 0.3, why="steamer too close / spitting on silk")
    m = w.mut(target)
    floor = 0.15 if rec.get("fabric") == "linen" else 0.08
    m["wrinkled"] = round(max(floor, float(m.get("wrinkled", 0.0)) * 0.25), 3)
    m["wetness"] = round(min(1.0, float(m.get("wetness", 0.0)) + 0.05), 4)
    left = [k for k in M.stains(rec) if k not in (rec.get("set_stains") or [])]
    if left:
        M.set_stain(w, target, left, "steamed over a stain")
    tm = w.mut(tool)
    tm["liquid_l"] = round(max(0.0, float(tm.get("liquid_l", 0.0)) - 0.03), 4)
    fw, fl = M.flat_size(rec)
    ctx.data["seconds"] = 60.0 + 90.0 * fw * fl
    if ctx.realistic:
        ctx.data["seconds"] = M.quantized_seconds(ctx.data["seconds"])
    return "Steamed " + target


# ---------------------------------------------------------------------------
# stains

def _agents(rec):
    return M.stain_agents(rec)


def _best_agent(agents, cls):
    best, eff = None, 0.0
    for agent in agents:
        value = float(M.AGENT_EFFICACY.get(agent, {}).get(cls, 0.0))
        if value > eff:
            best, eff = agent, value
    return best, eff


def _require_product(rec):
    require(all(float(rec.get(key, 1.0) or 0.0) > 0.0 for key in ("liquid_l", "remaining", "amount_ml")),
            "That product is used up", "resource")


def _use_product(w, eid, ml, share):
    """What a treatment takes from a product: ml of a liquid (a jug's liquid_l, a bottle's amount_ml), else `share` of
    what a spray or stick has left (remaining)."""
    m = w.mut(eid)
    if "liquid_l" in m:
        m["liquid_l"] = round(max(0.0, float(m["liquid_l"]) - ml / 1000.0), 5)
        if not m["liquid_l"]:
            m["liquid"] = None
            clear_contents_from(w, eid)
    elif "remaining" in m:
        m["remaining"] = round(max(0.0, float(m["remaining"]) - share), 4)
    elif "amount_ml" in m:
        m["amount_ml"] = round(max(0.0, float(m["amount_ml"]) - ml), 1)


@action("treat_stain", params={"target": "entity", "agent": "?entity", "stain": "?str",
                               "method": {"type": "str", "default": "blot", "choices": ["blot", "rub", "dab", "scrape"]},
                               "water": {"type": "str", "default": "none", "choices": ["none", "cold", "warm", "hot"]},
                               "spot_test": {"type": "bool", "default": False}},
        duration=lambda ctx: ctx.data.get("seconds", 30.0), energy=0.01, category="physical",
        doc="Pretreat a stain on a textile with a held/nearby product (agent): stain names one soil kind (default every "
            "visible stain). method blot|dab|rub|scrape (scrape hardened wax), water none|cold|warm|hot (a product, "
            "water or both). spot_test=true tests colourfastness on a hidden seam first. Then let it dwell 5-60 min and wash "
            "before it dries.")
def treat_stain(ctx):
    w = ctx.w
    target = ctx.args["target"]
    rec = ctx.obj(target, touch=True)
    require(M.is_textile(rec) or rec.get("upholstered") or rec.get("stainable"), "That is not a fabric", "argument")
    agent = ctx.args.get("agent")
    arec = None
    agents = ["water"]
    if agent:
        arec = ctx.obj(agent, touch=True)
        agents = _agents(arec)
        # realistic: an unidentified product (an unread jug) is simply applied - whether it treats stains shows in the
        # result; refusing would identify it without reading the label
        require(agents or ctx.unresolved(agent), "That product is not a stain treatment", "argument")
        _require_product(arec)
    fab = M.fabric(rec)
    if ctx.args["spot_test"]:
        colorfast = rec.get("colorfast", True)
        m = w.mut(target)
        m["colorfast_tested"] = True
        m["colorfast_known"] = bool(colorfast)
        ctx.grant(target, "inspect", ["colorfast_tested", "colorfast_known"])   # the test's result is now known
        ctx.data["seconds"] = 90.0
        return "Spot test on a hidden seam: colour {}".format("held" if colorfast else "ran - not colourfast")
    method = ctx.args["method"]
    require(agent or ctx.args["water"] != "none" or method == "scrape",
            "A dry cloth does not lift a stain; name a product (agent) or water", "argument")
    kinds = [ctx.args["stain"]] if ctx.args.get("stain") else [k for k in M.stains(rec)] + [k for k in ("wax", "mud", "grease") if M.soil_level(rec, k) > 0.05 and k not in M.stains(rec)]
    require(kinds, "No stain to treat")
    for kind in kinds:
        if ctx.realistic:
            # only what a close look shows (the kernel's per-kind soil threshold): an invisible trace is not "found"
            require(M.soil_level(rec, kind) >= VISIBLE_SOIL, "No stain like that is visible on it", "argument")
        require(M.soil_level(rec, kind) > 0, "There is no {} on it".format(kind), "argument")
    water_t = WATER_TEMPS[ctx.args["water"]]
    why = "treated with {}".format(", ".join(agents))
    # product/fabric compatibility
    excluded = set((arec or {}).get("fabric_exclusions") or [])
    if arec is not None and (rec.get("fabric") in excluded or M.care(rec).get("wash") == "dry_clean" and "dry_clean" in excluded):
        M.add_damage(w, target, "remover_ring", 0.5, why=why + " (product not safe for this fabric)")
    if "chlorine" in agents and M.bleach_harms(rec):
        M.add_damage(w, target, "bleach_damage", 0.6, why="chlorine bleach on a coloured or bleach-sensitive fabric")
    elif ("oxygen" in agents or "solvent" in agents) and not rec.get("colorfast", True):
        M.add_damage(w, target, "color_loss", 0.4, why="agent stripped colour from a non-colourfast fabric")
    m = w.mut(target)
    pretreat = dict(m.get("pretreat") or {})
    lifted = set(m.get("_lifted") or [])    # taken off the surface by cloth or scraper: once until a whole wash
    set_now = []
    notes = []
    for kind in kinds:
        cls = M.stain_class(kind)
        level = M.soil_level(w.ent(target), kind)
        if kind in (rec.get("set_stains") or []):
            if not ctx.realistic:
                notes.append(kind + " is already set")     # realistic: a set stain looks like any other stain
            if method != "scrape":
                # the product went on it all the same (it lifts nothing: washing skips set stains)
                pretreat[kind] = {"agent": None, "t": M.now(w), "eff": 0.0, "method": method,
                                  "ring_risk": bool((arec or {}).get("ring_risk", agent is not None))}
            continue
        if method == "scrape":
            if cls == "wax":
                if float(rec.get("temperature_c", 21.0)) <= 24.0 or rec.get("wax_hardened"):
                    if kind not in lifted:
                        M.set_soil(w, target, kind, level * 0.2)
                        lifted.add(kind)
                else:
                    M.set_soil(w, target, kind, min(1.0, level + 0.1))
                    m = w.mut(target)
                    m["stain_spread"] = True
                    notes.append("soft wax smeared into the weave")
            continue
        if water_t is not None and water_t >= 40 and cls == "protein":
            set_now.append(kind)
        best, eff = _best_agent(agents, cls)
        if water_t is not None and cls == "protein" and water_t <= 20:
            eff = min(0.95, eff + 0.05)
        if method == "rub":
            eff *= 0.5
            M.set_soil(w, target, kind, min(1.0, level + 0.05))
            w.mut(target)["stain_spread"] = True
            if fab.get("delicate") or rec.get("fabric") in ("wool", "cashmere", "silk"):
                M.add_damage(w, target, "abraded", 0.3, why="rubbed a stain on a delicate fabric")
        elif kind not in lifted and cls in ("protein", "tannin", "grease", "dye", "body"):
            M.set_soil(w, target, kind, M.soil_level(w.ent(target), kind) * 0.8)
            lifted.add(kind)
        # every spot the robot put product (or water) on is recorded, also when the product does nothing for that stain
        # (efficacy 0): a product left to dry rings the fabric whatever it is, and what the robot sees afterwards
        # ("treated") must not tell an effective product from a useless one it never identified
        pretreat[kind] = {"agent": best, "t": M.now(w), "eff": round(eff, 3) if best else 0.0, "method": method,
                          "ring_risk": bool((arec or {}).get("ring_risk", agent is not None))}
    m = w.mut(target)
    m["pretreat"] = pretreat
    if lifted:
        m["_lifted"] = sorted(lifted)
    if agent or water_t is not None:            # a dry scraper wets nothing
        m["wetness"] = round(min(1.0, max(float(m.get("wetness", 0.0)), 0.25 if water_t is not None else 0.1)), 4)
    if set_now:
        M.set_stain(w, target, set_now, "hot water set a protein stain")
    if arec is not None:
        _use_product(w, agent, 5.0, 0.01)
    ctx.data["seconds"] = 30.0 + (30.0 if method == "scrape" else 0.0) + (15.0 if water_t is not None else 0.0)
    ctx.grant(target, "inspect", ["soil", "pretreat", "stain_spread"])     # it looked closely at the stains it treated
    return "Treated {} on {}{}".format(", ".join(kinds), target, "; " + "; ".join(notes) if notes else "")


def _pretreat_ticker(w, eid, rec, dt, context):
    pretreat = rec.get("pretreat")
    if not pretreat or float(rec.get("wetness", 0.0)) >= M.DRY:
        return
    now = M.now(w)
    for kind in sorted(pretreat):
        info = pretreat[kind]
        if info.get("ring_risk") and not info.get("ringed") and now - float(info.get("t", now)) > 7200.0:
            m = w.mut(eid)
            m["pretreat"][kind]["ringed"] = True
            m["pretreat"][kind]["eff"] = round(float(info.get("eff", 0.0)) * 0.5, 3)
            M.add_damage(w, eid, "remover_ring", 0.3, why="stain remover left to dry on the fabric for hours")


TEXTILE_TICKERS.append(_pretreat_ticker)


# ---------------------------------------------------------------------------
# soaking

def _soak_seconds(ctx):
    return ctx.data.get("seconds", 30.0)


LIQUID_AGENTS = {"detergent": "surfactant", "chlorine": "chlorine", "oxygen": "oxygen", "acid": "acid",
                 "enzyme": "enzyme", "ammonia": "ammonia"}      # wash.LIQUIDS role -> stain agent


def _basin_agents(rec):
    """The chemistry of the liquid in a basin: products soaks added to it, and what was poured or dosed in."""
    roles = {LIQUID_AGENTS.get(liquid_info(n)["role"]) for n in liquid_names(rec)}
    return set(rec.get("soak_agents") or []) | (roles - {None})


def _soak_gas(w, basin):
    """Chlorine and vinegar or ammonia in one soak give off gas, once: the mark in soak_agents goes with the liquid."""
    agents = _basin_agents(w.ent(basin))
    if gives_gas(agents) and "gassed" not in agents and not gas_charged(w.ent(basin)):
        m = w.mut(basin)
        m["soak_agents"] = sorted(set(m.get("soak_agents") or []) | {"gassed"})
        M.charge(w, "gas_exposure", basin)
        w.emit("chlorine_gas", source=basin)


@action("soak", params={"target": "entity", "destination": "entity", "agent": "?entity",
                        "water": {"type": "str", "default": "cold", "choices": ["cold", "warm", "hot"]},
                        "water_l": {"type": "number", "default": 8.0, "min": 0.5, "max": 200.0}},
        duration=_soak_seconds, energy=0.01, category="physical",
        doc="Soak a held textile in a basin, bucket, tub or sink (an empty one with a tap is filled with water_l of "
            "cold|warm|hot water, its drain plugged first; overfilling spills). agent adds a presoak product (oxygen bleach, enzyme "
            "presoak, detergent). Take it out (pick_up) and wash it within the safe time for its fabric.")
def soak(ctx):
    w = ctx.w
    target, dest = ctx.args["target"], ctx.args["destination"]
    require(ctx.holding(target), "Hold the item to soak")
    rec = w.ent(target)
    require(M.is_textile(rec), "Only textiles are soaked", "argument")
    drec = ctx.obj(dest, touch=True, action="soak")
    require(drec.get("liquid_container") or drec.get("water_source") or drec.get("basin"), "Soak it in a basin, bucket, tub or sink")
    require(not drec.get("openable") or drec.get("open"), "Open it first")
    seconds = 20.0
    liquid_l = float(drec.get("liquid_l", 0.0) or 0.0)
    capacity = float(drec.get("capacity_l", drec.get("basin_capacity_l", 20.0)) or 20.0)
    # pushed under water a fabric takes any shape: its volume and the vessel's mouth decide, not its folded size
    bulk = contain.nested_volume_l(w.s, dest) + contain.effective_volume([(target, rec)])
    require(bulk <= capacity and contain.opening_ok(rec, drec), "There is too little room in there for it")
    temp = WATER_TEMPS[ctx.args["water"]]
    filled_now = None
    if liquid_l < 0.5:
        require(drec.get("water_source"), "It is empty; fill it with water first", "resource")
        require(physics.water_available(w, dest), "No water at this tap", "resource")
        require(drec.get("plug", "closed") == "closed", "The water would run away; plug the drain first")
        want = float(ctx.args["water_l"])
        added = min(want, capacity)
        utilities = w.sec("utilities")
        utilities["water_l"] = round(max(0.0, float(utilities.get("water_l", 1e5)) - want), 3)
        M.count_water(w, want)               # the house water meter (VERIFY_HARDENING 6.8)
        seconds += want / float(drec.get("flow_lpm") or 8.0) * 60.0         # a closed tap (0) is opened for it
        chem = M.dissolved(drec)
        dm = w.mut(dest)
        dm["liquid"], dm["liquid_l"] = "water", round(added, 3)
        if dm.get("cl_chem"):                   # a product put into the empty basin is in the water that runs in
            dm["cl_chem"], dm["_cl_ref_l"] = chem, dm["liquid_l"]
        dm["liquid_temp_c"] = temp
        clear_contents_from(w, dest)            # fresh tap water: nothing poured in from elsewhere is left
        dm.pop("_mix", None)
        dm["stoppered"] = True
        if want > capacity + 1e-9:
            wet_floor_near(w, dest, want - capacity, "basin overflowed while filling for a soak")
        liquid_l = added
        filled_now = added
    else:
        temp = float(drec.get("liquid_temp_c", drec.get("temperature_c", 20.0)) or 20.0)
    agent = ctx.args.get("agent")
    if agent:
        arec = ctx.obj(agent, touch=True)
        _require_product(arec)
        agents = _agents(arec) or (["surfactant"] if "detergent" in str(arec.get("liquid", "")) else [])
        require(agents or ctx.unresolved(agent), "That product is not a soaking agent", "argument")
        dm = w.mut(dest)
        dm["soak_agents"] = sorted(set(dm.get("soak_agents") or []) | set(agents))
        _use_product(w, agent, 30.0, 0.02)
        _soak_gas(w, dest)
    release_from_hands(w, target)
    m = w.mut(target)
    m["location"], m["relation"] = dest, "in"
    for key in ("pos", "spos", "shelf", "held_hand"):
        m.pop(key, None)
    m["soaking"] = dest
    m["_soak_start"] = M.now(w)
    m["_soak_start_soil"] = {k: float(v) for k, v in sorted((rec.get("soil") or {}).items())}
    before = m.get("_soaked_soil") or {}         # until a whole wash: soaking again lifts no more than one long soak
    m["_soaked_soil"] = {k: max(v, float(before.get(k, 0.0))) for k, v in m["_soak_start_soil"].items()}
    m["wetness"] = 1.0
    if rec.get("thick"):
        m["_core_wetness"] = 1.0
    if temp is not None and temp >= 40:
        protein = [k for k in M.stains(rec) if M.stain_class(k) == "protein"]
        if protein:
            M.set_stain(w, target, protein, "soaked a protein stain in hot water")
    if M.fabric(rec).get("water_ok") is False:
        M.destroy_textile(w, target, "soaked a material that must not be immersed")
    ctx.data["seconds"] = seconds
    w.log_move(target, "robot", dest)
    if ctx.realistic and filled_now is None:
        # water already standing in the basin: the hand in it feels roughly how warm it is, the eye how full
        ctx.grant(dest, "touch", ["temperature_c"])
        feel = ctx.percept_value(dest, "temperature_c", temp if temp is not None else 20.0, "touch") or "room temperature"
        return "Soaking {} in {} ({} water)".format(target, dest, feel)
    if ctx.realistic:
        # what it ran (not the basin's capacity when it overflowed: the spill shows that)
        over = filled_now is not None and float(ctx.args["water_l"]) > capacity + 1e-9
        return "Soaking {} in {} ({:.0f} L of {} water run{})".format(target, dest, float(ctx.args["water_l"]), ctx.args["water"],
                                                                     "; it overflowed" if over else "")
    return "Soaking {} in {} ({:.0f} L, {:.0f} C)".format(target, dest, liquid_l, temp or 20.0)


def _soak_ticker(w, eid, rec, dt, context):
    basin = rec.get("soaking")
    if not basin:
        return
    if rec.get("location") != basin or not w.has(basin) or float(w.ent(basin).get("liquid_l", 0.0) or 0.0) <= 0.2:
        m = w.mut(eid)
        m["soaking"] = None
        return
    _soak_gas(w, basin)                 # also of what was poured in during the soak
    brec = w.ent(basin)
    now = M.now(w)
    elapsed = now - float(rec.get("_soak_start", now))
    temp = float(brec.get("liquid_temp_c") or 20.0)
    agents = sorted(_basin_agents(brec)) or ["water"]
    if "chlorine" in agents and M.bleach_harms(rec) and "bleach_damage" not in (rec.get("damage") or {}):
        M.add_damage(w, eid, "bleach_damage", 0.6, why="soaked a coloured/bleach-sensitive item in chlorine")
    start, first = rec.get("_soak_start_soil") or {}, rec.get("_soaked_soil") or {}
    soil = dict(rec.get("soil") or {})
    progress = 1.0 - math.exp(-elapsed / 3600.0)
    changed = False
    for kind in sorted(start):
        if not M.is_stain(kind) and M.stain_class(kind) not in ("body", "particulate"):
            continue
        if kind in (rec.get("set_stains") or []):
            continue
        _, eff = _best_agent(agents, M.stain_class(kind))
        target_level = max(float(start[kind]) * (1.0 - eff * progress), float(first.get(kind, 0.0)) * (1.0 - eff))
        if kind in soil and target_level < float(soil[kind]) - 1e-4:
            soil[kind] = round(target_level, 4)
            changed = True
    m = None
    if changed:
        m = w.mut(eid)
        m["soil"] = soil
    # dye bleeding between items in the same basin
    bleed = float(rec.get("bleed", 0.0) or 0.0)
    if bleed > 0.05:
        factor = min(3.0, max(0.4, 1.0 + (temp - 20.0) / 20.0))
        for other in w.children(basin):
            orec = w.ent(other)
            if other != eid and M.is_textile(orec) and orec.get("color_class") in ("white", "light") and float(orec.get("bleed", 0.0) or 0.0) < 0.05:
                dye = round(float(orec.get("dye_damage", 0.0) or 0.0) + bleed * 0.15 * factor * dt / 3600.0, 5)
                w.mut(other)["dye_damage"] = dye
                if dye >= 0.06:
                    M.add_damage(w, other, "dye_transfer", dye, why="soaked with an item that bleeds")
    fab = M.fabric(rec)
    if (fab.get("felts") or rec.get("fabric") == "silk") and elapsed > 1800 and not (rec.get("damage") or {}).get("oversoaked"):
        M.add_damage(w, eid, "oversoaked", 0.4, why="wool/silk soaked longer than 30 minutes")
    if elapsed > 24 * 3600 and not rec.get("musty"):
        m = w.mut(eid)
        m["musty"] = True
        M.set_odor(w, eid, "sour", max(M.odor_level(m, "sour"), 0.8))
        w.emit("soak_forgotten", target=eid)
    if elapsed > 48 * 3600:
        M.add_soil(w, eid, "mildew", 0.01 * dt / 3600.0)
    if float(rec.get("wetness", 0.0)) < 1.0:
        w.mut(eid)["wetness"] = 1.0


TEXTILE_TICKERS.append(_soak_ticker)


# ---------------------------------------------------------------------------
# lint, hair and pilling

LINT = ("lint", "pet_hair", "hair")


def _faces(rec, requested):
    faces = sorted((rec.get("face_soil") or {}).keys()) or ["all"]
    if requested:
        bad = [f for f in requested if f not in faces]
        require(not bad, "This item's faces are: " + ", ".join(faces), "argument")
        return list(requested)
    return faces


def _lint_by_face(rec):
    """{face: {kind: level}} of the lint and hair on a thing. face_soil is known for a thing whose faces are told apart,
    and stays behind when a wash, a dryer or a pet changes `soil` (its worst face): each face follows that change."""
    soil = {k: float(v) for k, v in (rec.get("soil") or {}).items() if k in LINT}
    faces = copy.deepcopy(rec.get("face_soil"))
    if not faces:
        return {"all": soil}
    for kind, level in sorted(soil.items()):
        gain = max(0.0, level - max(float(f.get(kind, 0.0)) for f in faces.values()))
        for f in faces.values():
            f[kind] = round(min(float(f.get(kind, 0.0)) + gain, level), 4)
    return faces


def _sync_face_soil(w, eid, faces):
    soil = dict(w.ent(eid).get("soil") or {})
    for kind in LINT:
        top = max([float(f.get(kind, 0.0)) for f in faces.values()] or [0.0])
        if top > 0.0005:
            soil[kind] = round(top, 4)
        else:
            soil.pop(kind, None)
    w.mut(eid)["soil"] = soil


def _lint_seconds(ctx):
    return ctx.data.get("seconds", 30.0)


def _trash_ok(ctx, into, message):
    """into is a trash can (or another open receptacle without a waste stream) the robot can drop refuse in."""
    irec = ctx.obj(into, touch=True)
    require(irec.get("waste_stream") in ("trash", "landfill", None) and (irec.get("container") or irec.get("accepts_items")), message)
    require(not irec.get("openable") or irec.get("open"), "Open the trash can first")
    return irec


def _lint_wad(w, where, lint, hand=None):
    """A wad of lint (refuse: the lint_wad type carries waste true) in a hand (where "robot") or on where."""
    volume = round(0.2 * float(lint) + 0.05, 3)
    if where == "robot":
        wad = w.spawn("lint_wad", "robot", eid=w.new_id("lint_wad"), relation="held", held_hand=hand, volume_l=volume)
        w.robot_m()["hands"][hand] = wad
        return wad
    return w.spawn("lint_wad", where, eid=w.new_id("lint_wad"), relation="on", volume_l=volume)


@action("lint_roll", params={"target": "entity", "tool": "?entity", "faces": "?list", "fresh_sheet": {"type": "bool", "default": False},
                             "into": "?entity", "avoid_embellishment": {"type": "bool", "default": False},
                             "with_nap": {"type": "bool", "default": True}},
        duration=_lint_seconds, energy=0.01, category="physical",
        doc="Remove lint and hair: roll a held lint roller (fresh_sheet peels a saturated sheet first) or clothes brush "
            "(with_nap) over the named faces of a garment or upholstery; or peel the lint off a removed dryer lint screen "
            "by hand into a trash can (into).")
def lint_roll(ctx):
    w = ctx.w
    target = ctx.args["target"]
    rec = ctx.obj(target, touch=True)
    if rec.get("lint_screen"):
        lint = M.soil_level(rec, "lint")
        if ctx.realistic and lint < 0.1:
            # looks clean (the inspector's threshold): a wipe by hand, the same answer for a bare and a barely linty
            # mesh (refusing only the bare one would tell them apart)
            if lint > 0:
                M.set_soil(w, target, "lint", 0.0)
            ctx.data["seconds"] = 5.0
            return "Wiped {} by hand; hardly any lint came off".format(target)
        require(lint > 0.0, "The lint screen is already clean")
        dryer = rec.get("location")
        if rec.get("relation") == "part" and dryer in w.s["entities"]:
            # the half that does not fall into the slot comes away in the hand as a wad (refuse: it was simply gone
            # before); with no hand free all of it goes down the slot
            hand = ctx.free_hand()
            M.add_soil(w, dryer, "lint", lint * (0.5 if hand is not None else 1.0))
            M.set_soil(w, target, "lint", 0.0)
            ctx.data["seconds"] = 10.0
            w.emit("lint_into_slot", target=target)
            if hand is not None:
                wad = _lint_wad(w, "robot", 0.5 * lint, hand=hand)
                return ("Wiped the lint off the screen in place - about half of it fell into the lint slot, the rest "
                        "is in hand ({})".format(wad))
            return "Wiped the lint off the screen in place - it fell into the lint slot"
        into = ctx.args.get("into")
        if into:
            _trash_ok(ctx, into, "Put lint in the trash")
            wad = w.spawn("lint_wad", into, eid=w.new_id("lint_wad"), relation="in", volume_l=round(0.2 * lint + 0.05, 3))
        else:
            hand = ctx.free_hand()
            require(hand is not None, "Free a hand for the lint, or name the trash can (into)", "capability")
            wad = w.spawn("lint_wad", "robot", eid=w.new_id("lint_wad"), relation="held", held_hand=hand)
            w.robot_m()["hands"][hand] = wad
        M.set_soil(w, target, "lint", 0.0)
        ctx.data["seconds"] = 10.0
        return "Peeled the lint off {} ({})".format(target, wad)
    require(M.is_textile(rec) or rec.get("upholstered"), "Lint-roll fabrics", "argument")
    tool = ctx.args.get("tool")
    if not tool:
        tool = next((h for h in M.held_known(ctx) if w.ent(h).get("tool_kind") in ("lint_roller", "clothes_brush", "tape")), None)
    require(tool and ctx.holding(tool), "Hold a lint roller or clothes brush", "capability")
    trec = w.ent(tool)
    kind = trec.get("tool_kind")
    require(kind in ("lint_roller", "clothes_brush", "tape"), "That tool does not lift lint", "capability")
    if kind == "lint_roller" and ctx.args["fresh_sheet"]:
        require(int(trec.get("sheets", 0)) > 1, "The roller has no sheets left; refill it", "resource")
        # the peeled sheet, with what it picked up, is refuse to bin (VERIFY_HARDENING 6.4: it used to vanish)
        into = ctx.args.get("into")
        hand = None
        if into:
            _trash_ok(ctx, into, "Put the used sheet in the trash")
        else:
            hand = ctx.free_hand()
            require(hand is not None, "Free a hand for the used sheet, or name the trash can (into)", "capability")
        tm = w.mut(tool)
        tm["sheets"] = int(tm["sheets"]) - 1
        tm["sheet_load"] = 0.0
        trec = w.ent(tool)
        if into:
            w.spawn("lint_roller_sheet", into, eid=w.new_id("lint_roller_sheet"), relation="in")
        else:
            sheet = w.spawn("lint_roller_sheet", "robot", eid=w.new_id("lint_roller_sheet"), relation="held",
                            held_hand=hand)
            w.robot_m()["hands"][hand] = sheet
    faces = _faces(rec, ctx.args.get("faces"))
    face_soil = _lint_by_face(rec)
    load = float(trec.get("sheet_load", 0.0) or 0.0)
    for face in faces:
        f = face_soil.setdefault(face, {})
        if face in (rec.get("embellished_faces") or []) and not ctx.args["avoid_embellishment"]:
            M.add_damage(w, target, "beads_pulled", 0.4, why="rolled over beading/embellishment")
        if kind == "tape" and M.fabric(rec).get("nap"):
            M.add_damage(w, target, "pile_pulled", 0.4, why="tape on velvet/pile fabric")
        if kind == "clothes_brush" and M.fabric(rec).get("nap") and not ctx.args["with_nap"]:
            M.add_damage(w, target, "nap_raised", 0.3, why="brushed against the nap")
        for soil_kind in LINT:
            level = float(f.get(soil_kind, 0.0))
            if level <= 0:
                continue
            if kind == "lint_roller":
                if load >= 0.85:
                    f[soil_kind] = round(min(1.0, level + 0.03), 4)
                    continue
                eff = 0.9 * (1.0 - load * load)
                picked = level * eff
                load = min(1.0, load + picked * 0.5)
            elif kind == "clothes_brush":
                picked = level * (0.7 if soil_kind == "lint" else 0.5)
            else:
                picked = level * 0.8
            f[soil_kind] = round(max(0.0, level - picked), 4)
            if kind != "lint_roller":
                M.add_soil(w, tool, soil_kind, picked)    # it stays in the bristles (on the strip): it used to vanish
    if rec.get("face_soil"):
        w.mut(target)["face_soil"] = face_soil
    if kind == "lint_roller":
        tm = w.mut(tool)
        tm["sheet_load"] = round(load, 4)
        if load >= 0.85:
            tm["saturated"] = True
        else:
            tm["saturated"] = False
    _sync_face_soil(w, target, face_soil)
    ctx.data["seconds"] = 20.0 * len(faces) + (5.0 if ctx.args["fresh_sheet"] else 0.0)
    return "Went over {} ({}) with {}".format(target, ", ".join(faces), tool)


DEPILL_TOOLS = ("fabric_shaver", "sweater_comb", "pumice_stone")


@action("depill", params={"target": "entity", "tool": "?entity", "faces": "?list",
                          "pressure": {"type": "str", "default": "light", "choices": ["light", "firm"]},
                          "taut": {"type": "bool", "default": True}, "empty_chamber": {"type": "bool", "default": False}},
        duration=lambda ctx: ctx.data.get("seconds", 90.0), energy=0.02, noise=0.1, category="physical", noise_db=_depill_db,
        doc="Remove pills from knitwear lying flat: with a fabric shaver (sturdy knits, light pressure, fabric taut), a "
            "sweater comb or pumice stone (fine knits), or by hand (no tool) for loose/textured knits.")
def depill(ctx):
    w = ctx.w
    target = ctx.args["target"]
    rec = ctx.obj(target, touch=True)
    require(M.is_textile(rec) or rec.get("upholstered"), "Depill fabrics", "argument")
    require(rec.get("location") != "robot", "Lay it flat on a surface first")
    tool = ctx.args.get("tool")
    if not tool:
        tool = next((h for h in M.held_known(ctx) if w.ent(h).get("tool_kind") in DEPILL_TOOLS), None)
    kind = w.ent(tool).get("tool_kind") if tool else "hand"
    ctx.data["depill_tool"] = kind
    if tool:
        require(ctx.holding(tool), "Hold the tool", "capability")
        if ctx.unresolved(tool) and M.group_varies(ctx.env, tool, lambda r: r.get("tool_kind") in DEPILL_TOOLS):
            raise ActionError("Look it over first (inspect it) to see what tool it is", "precondition")
        # a grill brush or a snow shovel is no depilling tool (it was used as one, and the message named its kind:
        # look-alike grill brushes and snow shovels were told apart before they were identified)
        require(kind in DEPILL_TOOLS, "That tool does not take pills off; use a fabric shaver, a sweater comb, a "
                                      "pumice stone or your fingers (no tool)", "capability")
    if kind == "fabric_shaver":
        trec = w.ent(tool)
        if ctx.args["empty_chamber"]:
            chamber = float(trec.get("lint_chamber", 0.0) or 0.0)
            if chamber > 0:
                # the fuzz tipped out of the chamber is refuse in the free hand, else on the garment's support
                hand = ctx.free_hand()
                _lint_wad(w, "robot" if hand is not None else rec.get("location"), chamber, hand=hand)
            w.mut(tool)["lint_chamber"] = 0.0
            trec = w.ent(tool)
        require(float(trec.get("lint_chamber", 0.0)) < 1.0, "The shaver's lint chamber is full; empty it", "resource")
        if trec.get("battery_powered"):
            require(float(trec.get("battery_level", 1.0)) > 0.02, "The shaver's battery is flat", "resource")
    faces = _faces(dict(rec, face_soil=rec.get("face_pilling") or {"all": {}}), ctx.args.get("faces"))
    grade = rec.get("knit_grade", "medium")
    m = w.mut(target)
    pills = dict(m.get("face_pilling") or {"all": float(m.get("pilling", 0.0) or 0.0)})
    holes = False
    for face in faces:
        level = float(pills.get(face, pills.get("all", 0.0)))
        if kind == "fabric_shaver":
            if grade in ("fine", "loose") or not ctx.args["taut"] or (ctx.args["pressure"] == "firm" and grade != "sturdy"):
                holes = True
            level *= 0.15
        elif kind in ("sweater_comb", "pumice_stone"):
            if grade == "loose":
                M.add_damage(w, target, "snagged", 0.3, why="comb dragged through a loose/textured knit")
            level *= 0.45
        else:
            level *= 0.7
        pills[face] = round(level, 4)
    if holes:
        M.add_damage(w, target, "holes", 1.0, why="fabric shaver used on a fine/loose knit, bunched fabric or with force")
    m = w.mut(target)
    m["face_pilling"] = pills
    m["pilling"] = round(max(pills.values()) if pills else 0.0, 4)
    if kind == "fabric_shaver":
        tm = w.mut(tool)
        tm["lint_chamber"] = round(min(1.0, float(tm.get("lint_chamber", 0.0)) + 0.15 * len(faces)), 3)
    ctx.data["seconds"] = (90.0 if kind == "fabric_shaver" else 150.0) * len(faces)
    return "Depilled {} ({}) with {}".format(target, ", ".join(faces), tool or "fingers")
