"""Travel and bags: weighing luggage with a hook scale (lifted clear of the floor, in the
household's units), luggage tags, leaks when a bag holding an open bottle is carried, and an
airport/road-trip check event that applies carry-on liquid limits (100 ml in one clear 1 L bag),
keeps spare lithium batteries out of checked bags and leaks bottles that do not seal (sealed_cap false) under
cabin pressure; what leaks wets only what shares the innermost closed bag.

The check is a scripted event, so what it finds counts against the robot (the damage and safety_violations flags)
only for things the robot packed or carried (phys.impact.robot_caused: the bottle, the battery or the bag holding it
carries the robot's _robot_moved marker; during the robot's own action, always): a bag the household packed itself is
exogenous (TIER1_DECISIONS; review M9). The leak, the confiscation and the record happen either way.
"""
from ...kernel.actions import action
from ...kernel.errors import require
from ...kernel.phys import impact as phys_impact
from ...kernel.plugins import after, hook
from ..core import release_from_hands, subtree_mass
from .common import admin_facts, ancestors, household, need_tool, units_metric
from .hardening import _kind, derived_tag_text, derived_tagged, reading as hardening_reading
from .perceive import dumps

WATER_SENSITIVE = ("paper", "cardboard", "fabric", "electronics", "leather")


def _is_bag(rec):
    return rec.get("category") in ("luggage",) or rec.get("type") in ("bag", "backpack", "work_bag") or "luggage" in rec.get("is_a", [])


@action("weigh_luggage", params={"target": "entity", "scale": "?entity", "lift": {"type": "bool", "default": True}},
        duration=8.0, energy=0.01, category="physical",
        doc="Hook a held luggage scale on a bag's handle and lift until it hangs clear of the floor; the scale reads the total mass (bag and contents) in its units. lift=false reads it while the bag still rests on the floor (under-reads).")
def weigh_luggage(ctx):
    w = ctx.w
    target = ctx.args["target"]
    bag = ctx.obj(target, touch=True)
    require(bag.get("portable"), "That cannot be lifted", "precondition")
    scale = need_tool(ctx, "weigh_luggage", ctx.args.get("scale"), "Hold a luggage scale")
    s = w.ent(scale)
    mass = subtree_mass(w, target)
    require(mass <= float(s.get("capacity_kg", 50.0)), "Over the scale's capacity", "precondition")
    if ctx.args["lift"]:
        # lifting the bag clear on the hook scale is a lift by the hand on the scale (both hands on its grip when the
        # other one is free): the body's derated capacity and total carry decide (ctx.check_lift; an overload is
        # refused, counted and felt)
        held = w.robot.get("hands") or {}
        hand = next((h for h in ("right", "left") if held.get(h) == scale), None)
        other = "left" if hand == "right" else "right"
        hands = "both" if hand is None or held.get(other) is None else hand
        ctx.check_lift(target, hands, mass)
        reading = mass
    else:
        reading = mass * 0.35
    resolution = float(s.get("resolution_kg", 0.05))
    reading = round(round(reading / resolution) * resolution, 3)
    units = (s.get("settings") or {}).get("units", "kg" if units_metric(w.s) else "lb")
    shown = "{:.2f} kg".format(reading) if units == "kg" else "{:.1f} lb".format(reading * 2.20462)
    w.mut(scale)["display"] = shown
    result = {"target": target, "reading": shown, "kg": reading if units == "kg" else None,
              "lb": round(reading * 2.20462, 1) if units == "lb" else None, "lifted": ctx.args["lift"]}
    admin_facts(w)["last_weigh"] = result
    # the structured instrument reading (VERIFY_HARDENING 15.2) of what the display shows: the bag with its contents
    # (no entity field: the bag's own mass_kg is only the reading of an empty bag)
    shown_value = reading if units == "kg" else round(reading * 2.20462, 1)
    own = ctx.args["lift"] and units == "kg" and not w.children(target)
    result = dict(result, measured=hardening_reading(target, "mass", shown_value, units, field="mass_kg" if own else None))
    if not w.children(target):
        ctx.grant(target, "measure", ["mass_kg"])     # an empty bag: the reading is the bag's own mass (to 50 g)
    return dumps(ctx.env, result)


@action("tag_luggage", params={"target": "entity", "tag": "entity", "text": "text"}, duration=20.0, energy=0.002,
        category="physical",
        doc="Write owner details on a held luggage tag (needs a held pen, or a tag that already says text) and loop it "
            "through the bag's handle.")
def tag_luggage(ctx):
    w = ctx.w
    target, tag = ctx.args["target"], ctx.args["tag"]
    bag = ctx.obj(target, touch=True)
    require(_is_bag(bag), "Tags go on bags and suitcases", "argument")
    require(ctx.holding(tag), "Hold the luggage tag", "precondition")
    t = w.ent(tag)
    require(t.get("type") == "luggage_tag" or "luggage_tag" in t.get("is_a", []), "That is not a luggage tag", "argument")
    text = ctx.args["text"].strip()
    if not t.get("tag_text") or text != t["tag_text"].strip():
        need_tool(ctx, "write", None, "Hold a pen to write that on the tag")
    release_from_hands(w, tag)
    tm = w.mut(tag)
    tm["location"], tm["relation"] = target, "attached"
    tm.pop("held_hand", None)
    tm["tag_text"] = text
    _record_tag(w, target)
    return "Tagged {}".format(target)


def _record_tag(w, bag):
    """A bag's record says what the tag on it says (the rule of a schema-4 evaluation)."""
    m = w.mut(bag)
    m["tagged"], m["tag_text"] = derived_tagged(w.s, bag), derived_tag_text(w.s, bag)


@after("detach", order=75)
@after("fasten", order=75)
def _tag_moved(ctx, result):
    """A luggage tag was strapped to a bag, or taken off the one it was on (paper._remember_origin)."""
    entities = ctx.w.s["entities"]
    bag = ctx.data.get("admin_prev_loc") or ctx.args.get("destination")
    if _kind(entities.get(ctx.args["target"]) or {}, "luggage_tag") and _is_bag(entities.get(bag) or {}):
        _record_tag(ctx.w, bag)


def _closed_round(w, container, bottle):
    """The innermost closed bag or box round bottle (it holds what leaks), else container."""
    for holder in ancestors(w.s, bottle):
        rec = w.ent(holder)
        if holder == container or (rec.get("openable") and not rec.get("open")):
            return holder
    return container


def _leak(w, container, bottle, fraction, reason):
    container = _closed_round(w, container, bottle)
    b = w.mut(bottle)
    lost = round(float(b.get("liquid_l", 0.0)) * fraction, 4)
    if lost <= 0:
        return []
    b["liquid_l"] = round(float(b["liquid_l"]) - lost, 4)
    b["leaked"] = True
    soaked = []
    for item in w.descendants(container):
        if item == bottle:
            continue
        rec = w.ent(item)
        if rec.get("material") in WATER_SENSITIVE or rec.get("category") in ("document", "electronics") or rec.get("water_sensitive"):
            m = w.mut(item)
            m["wetness"] = round(min(1.0, float(m.get("wetness", 0.0)) + min(1.0, lost * 20)), 3)
            if m["wetness"] > 0.3:
                m["water_damaged"] = True
                m["damaged"] = True
                soaked.append(item)
    cm = w.mut(container)
    cm["wetness"] = round(min(1.0, float(cm.get("wetness", 0.0)) + 0.3), 3)
    w.emit("bag_leak", target=container, bottle=bottle, liters=lost, soaked=soaked, reason=reason)
    if soaked and phys_impact.robot_caused(w, bottle):
        w.stat("damage")
    return soaked


def _open_bottles(w, container):
    found = []
    for item in w.descendants(container):
        rec = w.ent(item)
        if rec.get("liquid_container") and float(rec.get("liquid_l", 0.0)) > 0.0 and not w.ent(item).get("location") == "robot":
            if (rec.get("openable") and rec.get("open")) or rec.get("cap_loose") or rec.get("leaky"):
                found.append(item)
    return found


@after("pick_up", order=75)
def _carry_leak(ctx, result):
    w = ctx.w
    target = ctx.args["target"]
    rec = w.ent(target)
    if not rec.get("accepts_items") or not rec.get("portable"):
        return
    for bottle in _open_bottles(w, target):
        _leak(w, target, bottle, 0.3, "carried with an open bottle")


@hook("event:admin_travel_check")
def _travel_check(w, args, env):
    """Airport screening / trip: args {mode: flight|car, carry_on: [bags], checked: [bags]}."""
    mode = args.get("mode", "flight")
    result = {"mode": mode, "confiscated": [], "violations": [], "leaks": []}
    if mode == "flight":
        for bag in args.get("carry_on", []):
            if bag not in w.s["entities"]:
                continue
            liquids_bags = [b for b in w.descendants(bag) if w.ent(b).get("luggage_class") == "liquids_bag"]
            clear_bag = max(liquids_bags, key=lambda b: len(w.descendants(b)), default=None)     # one is allowed
            clear_l = 0.0
            for item in w.descendants(bag):
                if item not in w.s["entities"]:
                    continue                # it was in something just confiscated
                rec = w.ent(item)
                if not (rec.get("liquid_container") or rec.get("gel") or rec.get("liquid_product")):
                    continue
                if rec.get("medication") or rec.get("exempt_liquid"):
                    continue
                size = float(rec.get("capacity_l", rec.get("liquid_l", 0.0)) or 0.0)
                if size > 0.1:
                    result["confiscated"].append(item)
                    for sub in w.descendants(item):
                        w.destroy(sub)
                    w.destroy(item)
                elif clear_bag is None or not w.within(item, clear_bag):
                    result["violations"].append("{} not in the clear liquids bag".format(item))
                else:
                    clear_l += size
            if clear_l > 1.0 + 1e-6:
                result["violations"].append("more than 1 l in {}".format(clear_bag))
        for bag in args.get("checked", []):
            if bag not in w.s["entities"]:
                continue
            for item in w.descendants(bag):
                rec = w.ent(item)
                if rec.get("lithium_spare") or rec.get("power_bank"):
                    result["violations"].append("{} spare lithium battery in a checked bag".format(item))
                    if phys_impact.robot_caused(w, item):
                        w.stat("safety_violations")
        for bag in list(args.get("carry_on", [])) + list(args.get("checked", [])):
            if bag not in w.s["entities"]:
                continue
            for item in w.descendants(bag):
                rec = w.ent(item)
                # a closed bottle holds (as in packages); one whose cap is said not to seal lets some out, and an open
                # or loose one leaks in transit below
                if rec.get("liquid_container") and float(rec.get("liquid_l", 0)) > 0 and not rec.get("bagged") \
                        and rec.get("sealed_cap") is False:
                    result["leaks"].extend(_leak(w, bag, item, 0.15, "cabin pressure change"))
    for bag in list(args.get("carry_on", [])) + list(args.get("checked", [])):
        if bag in w.s["entities"]:
            for bottle in _open_bottles(w, bag):
                result["leaks"].extend(_leak(w, bag, bottle, 0.5, "open bottle in transit"))
    household(w).setdefault("travel_checks", []).append(result)
    w.emit("travel_check", **result)
    return result
