"""Small pure helpers that several domains had copied verbatim (docs/KERNEL_API.md "Shared helpers").

What may go here: a function that reads only its arguments and builtins (this module imports only math, keeps no
state and uses no randomness or clock), and only when every copy it replaces is the same code, so nothing behaves
differently. A domain keeps its own name through an import (`from ...kernel.util import time_s as now`), so
`C.now(w)` and `from .common import reads` still work. A same-name helper whose copies behave differently stays in its
domain under its own name: the num of climate, people and pets, plumbing_liquids' robot_acting, the domains' _room,
notice, harm, log and add_damage.
"""
import math


def num(value, default=0.0):
    """float(value), or float(default) for None, a bool, or a value float() rejects with TypeError or ValueError.
    NaN and inf pass through; an int too large for a float raises OverflowError."""
    try:
        if value is None or isinstance(value, bool):
            return float(default)
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def time_s(w):
    """The World's simulated time in seconds (the domains' now(w)). Not kernel.clock.now(state), the calendar
    datetime, nor pets' now(state), which reads time_s through pets' own num."""
    return float(w.s.get("time_s", 0.0))


def command_records(env):
    """The records ({"command", "ok", ...}) of what the robot did in the episode so far, in order: the steps of its history
    and, each before the step it ran in, the commands its auto standing orders carried out. None without a history."""
    history = getattr(env, "_history", None)
    if history is None:
        return None
    return [r for step in history for r in step.get("orders", []) + [step]] + getattr(env, "_order_records", [])


def robot_acting(w):
    """True while a robot action runs (the kernel's action phase until its settle ends, World.phys_scratch "phase"):
    whatever happens now is the robot's doing. Systems and scripted events run in substeps, never in it.
    plumbing_liquids' robot_acting differs: it is also False inside that domain's own time systems."""
    return (getattr(w, "phys_scratch", None) or {}).get("phase") == "action"


def geometric(state):
    """True in the geometric camera mode (the state carries robot.view). Unlike camera.mode it accepts a state
    without a robot."""
    return isinstance((state.get("robot") or {}).get("view"), dict)


def index_reads(*fields):
    """Declare every record field a static-index predicate can read, on every path (World.static_index reads=).
    With nothing journaled the World then evaluates the predicate on the plain record instead of a read view. Strict
    mode checks the declaration whenever the World evaluates through a view: a missing field would let the index go
    stale."""
    def deco(fn):
        fn.reads = tuple(fields)
        return fn
    return deco


def subject_entity(state, subject):
    """The entity record a dialogue Subject (kernel.dialogue.Subject) names, else None."""
    if subject is None or subject.kind != "entity" or not subject.id:
        return None
    return (state.get("entities") or {}).get(subject.id)


def finite_num(value, default=0.0):
    """value as a finite float, else default (domain records are not always clean). Unlike num: a bool converts,
    NaN and inf give default, and default comes back as given (manipulation's and kernel/phys's num)."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def state_time_s(state):
    """time_s read from a state dict (navigation_robot's and safety's now(state))."""
    return float(state.get("time_s", 0.0))


def entity_record(state, eid):
    """The entity's record, or {} (the hardening modules' _record / _rec)."""
    return (state.get("entities") or {}).get(eid) or {}


def is_number(value):
    """True for an int or a float, never a bool (the hardening modules' _number)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def realistic(ctx):
    """True when an action or inspector context runs realistic perception (ctx may be None)."""
    return ctx is not None and bool(getattr(ctx, "realistic", False))


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def rnd(x, n=3):
    return round(float(x), n)


def people_in(state, rid):
    """Sorted ids of the people whose location is rid."""
    return sorted(pid for pid, p in state.get("people", {}).items() if p.get("location") == rid)


def is_outdoor(state, rid):
    return bool((state["rooms"].get(rid) or {}).get("outdoor"))


def placer_first(p, type_name, room):
    """The first type_name a setup Placer finds in room, else None (the furnishers' _first)."""
    found = p.find(type_name, room)
    return found[0] if found else None


def setup_first(ctx, type_name, room=None, where=None):
    """The first type_name the setup context's placer finds, else None (the scenario helpers' _first)."""
    found = ctx.placer.find(type_name, room=room, where=where)
    return found[0] if found else None


def setup_state(ctx):
    """The state the setup context's placer builds (the scenario helpers' _state)."""
    return ctx.placer.state()
