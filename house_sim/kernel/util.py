"""Small pure helpers that several domains had copied verbatim (docs/KERNEL_API.md "Shared helpers").

What may go here: a function that reads only its arguments and builtins (this module imports nothing, keeps no state
and uses no randomness or clock), and only when every copy it replaces is the same code, so nothing behaves
differently. A domain keeps its own name through an import (`from ...kernel.util import time_s as now`), so
`C.now(w)` and `from .common import reads` still work. A same-name helper whose copies behave differently stays in its
domain under its own name: the num of climate, manipulation, people and pets, plumbing_liquids' robot_acting, the
domains' _room, notice, harm, log and add_damage.
"""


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
