"""What physically happened, apart from what was asked (owner's decision 2026-11-05; docs/KERNEL_API.md v3.3, v3.4).

Core pick_up, approach and place validate the command and plan it -- what was asked -- then call
measured(ctx, verb, plan) once, before they write or report. HouseEnv.outcome_provider is None by default: the
symbolic world, where a plan happens exactly as planned; measured() returns None and no caller branch runs, so every
write, message and second is today's.

A provider (a physics engine adapter, e.g. house_physics) is a callable provider(ctx, verb, plan) -> outcome, read-only
on ctx:
    {"status": one of ALLOWED[verb],
     "height_m": h    it fell h metres: "drop" to the floor (out of the hand, or off where it was set), any other
                      status a hard landing onto what it rests on (phys.impact.fall decides breakage: a rule),
     "spos": [x, y]   place, or a pick_up slip: where it measurably came to rest on its surface (metres, surface
                      corner frame),
     "hit": [ids]     entities the robot struck (stats.collisions)}
pick_up "slip": the grasp did not lift it (nothing taken). Outcomes reach the world only through the kernel's own
appliers (body_faults.drop_held, phys.impact.fall, stats), so every judge reads them as it reads everything else.

close (v3.4): core close calls measured(ctx, "close", {"target": id}) after validation. "success": shut and sealed;
"ajar": shut but not sealed; "open": it swung back open (it stays open). Optional "angle_deg" (>= 0): the measured
rest angle, reported. The cold-unit after-hook (appliances_cooking) reads ctx.data["measured_seal"] instead of its
obstruction rule. A provider answers None for a verb it leaves to HOUSE's rule: measured() then returns None too.

pour (v3.4): plumbing_liquids' pour calls measured(ctx, "pour", {"target", "destination", "want_l", "rate", "spout"})
once its request is planned. "delivered_l" and "spilled_l" (both required, finite, >= 0): what reached the destination
and what missed it; they replace the pour's error draw and its narrow-neck miss rule (the glug rule stays). "drop": the
source fell from the hand after the pour.
"""
import math

ALLOWED = {"pick_up": ("success", "slip", "drop"), "approach": ("success", "drop"), "place": ("success", "drop"),
           "close": ("success", "ajar", "open"), "pour": ("success", "drop")}


def measured(ctx, verb, plan):
    """None without a provider (symbolic); else the provider's outcome of `plan`, checked: a malformed outcome raises,
    so a provider bug is never silently a success."""
    provider = ctx.env.outcome_provider
    if provider is None:
        return None
    out = provider(ctx, verb, plan)
    if out is None:                 # the provider leaves this verb to HOUSE's rule
        return None
    if not isinstance(out, dict) or out.get("status") not in ALLOWED[verb]:
        raise ValueError("outcome provider: {} status must be one of {}".format(verb, ", ".join(ALLOWED[verb])))
    h = out.get("height_m", 0.0)
    if not (type(h) in (int, float) and math.isfinite(h) and h >= 0):
        raise ValueError("outcome provider: height_m must be a finite number >= 0")
    if "spos" in out and not (isinstance(out["spos"], list) and len(out["spos"]) == 2 and
                              all(type(v) in (int, float) and math.isfinite(v) for v in out["spos"])):
        raise ValueError("outcome provider: spos must be [x, y]")
    for key in ("delivered_l", "spilled_l") if verb == "pour" else ():
        v = out.get(key)
        if not (type(v) in (int, float) and math.isfinite(v) and v >= 0):
            raise ValueError("outcome provider: pour needs {} as a finite number >= 0".format(key))
    a = out.get("angle_deg", 0.0)
    if not (type(a) in (int, float) and math.isfinite(a) and a >= 0):
        raise ValueError("outcome provider: angle_deg must be a finite number >= 0")
    if not all(isinstance(e, str) for e in out.get("hit") or ()):
        raise ValueError("outcome provider: hit lists entity ids")
    return out


def consequences(ctx, out, target=None):
    """After the verb's writes: what the robot struck, a fall (target, else every held item) and a place's measured
    resting spot."""
    from . import body, body_faults
    from .phys import impact
    w = ctx.w
    for eid in out.get("hit") or ():
        w.stat("collisions")
        ctx.note("Struck " + eid)
    h = out.get("height_m")
    for eid in [target] if target else sorted(w.held_items()):
        if out["status"] == "drop":
            if ctx.holding(eid):
                body_faults.drop_held(w, eid, body.hand_drop_m(w.s) if h is None else float(h), "drop")
            else:
                impact.fall(w, eid, h, cause="drop", by="robot")
            ctx.note("{} dropped".format(eid))
        elif h is not None and not ctx.holding(eid):
            impact.fall(w, eid, float(h), cause="drop", onto=w.ent(eid).get("location"), by="robot")
    if "spos" in out and out["status"] != "drop" and target in w.s["entities"] and w.ent(target).get("relation") == "on":
        w.mut(target)["spos"] = [float(v) for v in out["spos"]]
