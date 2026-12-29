"""The legs of a composite walk: go_to, lead, follow, patrol and wait_aside perform core verbs one after another.

What happened on the way stays. Such a verb is refused (and rolled back whole) only while nothing has happened yet;
once the robot has walked or opened a door, a leg that cannot be done ends the walk where the robot stands, and so does
a leg on which it fell, got stuck, was stopped short or ran its battery out.
"""
from ...kernel import body
from ...kernel.errors import ActionError
from . import common as C


class Halted(Exception):
    """The walk ended on this leg; its text says why (robot_fell, battery_depleted, the incident that stopped it)."""


def leg(ctx, command):
    """Perform one leg and return its result. A refused leg undoes its own writes and raises the ActionError; a leg that
    left the robot lying, stuck or short of its goal raises Halted."""
    w = ctx.w
    incident = C.nav_read(w.s).get("last_incident")
    done = len(ctx.data.get("motions") or ())
    passed, spent = C.nav_read(w.s).get("last_pass"), ctx.extra_time
    sp = w.savepoint()
    try:
        result = ctx.env.perform(command, ctx)
    except ActionError:
        w.rollback_to(sp)
        raise
    w.release(sp)
    last = C.nav_read(w.s).get("last_pass")
    if spent and last != passed and "pet_due_s" in last:    # the leg began when the legs before it were walked
        C.nav(w)["last_pass"] = dict(last, pet_due_s=round(last["pet_due_s"] + spent, 3))
    if command["action"] not in ("approach", "walk_to"):    # those count once they moved the robot (its motions)
        ctx.data["under_way"] = True
    motions = (ctx.data.get("motions") or [])[done:]
    if cannot_go_on(w) or (motions and motions[-1].get("cut")) or \
            (command["action"] == "move" and w.robot["room"] != command["target"]):
        raise Halted(_why(w, incident))
    return result


def cannot_go_on(w):
    return bool(w.robot.get("fallen") or w.robot.get("stuck"))


def _why(w, incident_before):
    if not body.is_on(w.s):
        return "battery_depleted"
    if w.robot.get("fallen"):
        return "robot_fell"
    incident = C.nav_read(w.s).get("last_incident")
    return incident["kind"] if incident and incident != incident_before else "blocked"


def refused(ctx, exc):
    """A composite verb's answer to a refused leg: the refusal itself while nothing has happened yet (or the robot has
    powered down: the engine commits that partway), else the refusal's text, for the message of a walk that ends."""
    if not (ctx.data.get("under_way") or ctx.data.get("motions")) or not body.is_on(ctx.w.s):
        raise exc
    exc.apply(ctx.env)
    return str(exc)


def why_ended(ctx, part, *args):
    """Run part(ctx, *args), some legs of a composite walk: None when they were done, else why the walk ends there."""
    try:
        part(ctx, *args)
    except Halted as end:
        return str(end)
    except ActionError as exc:
        return refused(ctx, exc)
    return None
