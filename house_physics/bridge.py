"""Between HOUSE and the engine, without the engine (standard library): what measured facts mean as a seam outcome,
where a measured pose is on a HOUSE surface, the grip force a HOUSE grip mode commands, and step transactions."""
import math

from house_sim.kernel import body as kbody
from house_sim.kernel.phys import impact as kimpact
from house_sim.systems.manipulation import common as mcommon

from . import scene

SETDOWN_FAST_M = kimpact.SETDOWN_DROP_M["fast"]     # the largest drop HOUSE still calls a set-down (0.06 m)


class Unmapped(Exception):
    """A physical result HOUSE's world cannot express (still in the gripper after a place, resting on something
    else): the run is reported as unmapped, never as a success."""


def outcome_for(verb, facts, source, dest, floor):
    """The seam outcome (kernel/outcomes.py) of one simulated verb from measured facts:
    facts = {"held": both pads touch the target, "rest_on": sorted non-robot geom names it touches, "speed": m/s,
             "landing": {geom name: equivalent drop m}, "hits": sorted names of what the robot touched (walls
             included) or shoved by more than scene moved_m during the verb}.
    source: where the target was picked from; dest: where it is being placed (place only); floor: the room id."""
    rest, land = facts["rest_on"], facts["landing"]
    if floor in rest and not facts["held"]:
        out = {"status": "drop", "height_m": round(land.get(floor, 0.0), 6)}
    elif verb in ("pick_up", "approach") and facts["held"]:
        out = {"status": "success"}
    elif verb == "pick_up" and source in rest:
        out = {"status": "slip"}
        if land.get(source, 0.0) > SETDOWN_FAST_M:
            out["height_m"] = round(land[source], 6)        # it was lifted and fell back
    elif verb == "place" and not facts["held"] and dest in rest and facts["speed"] < scene.value("rest_speed_mps"):
        out = {"status": "success"}
        if land.get(dest, 0.0) > SETDOWN_FAST_M:
            out["height_m"] = round(land[dest], 6)          # dropped onto it rather than set down
    else:
        raise Unmapped("{}: held {}, resting on {}, speed {:.3f} m/s".format(
            verb, facts["held"], ", ".join(rest) or "nothing", facts["speed"]))
    if facts["hits"]:
        out["hit"] = list(facts["hits"])
    return out


def spos_on(w, surface, item, x_mj, y_mj):
    """HOUSE spos of `item` whose centre is measured at MuJoCo (x, y) on `surface`: its footprint corner in the
    surface's corner frame (manipulation surface_local, the inverse of world_pose)."""
    u, v = mcommon.surface_local(w, surface, x_mj, -y_mj)
    iw, idp = mcommon.footprint_wd(w.s["entities"][item])
    return [round(u - iw / 2.0, 6), round(v - idp / 2.0, 6)]


def pad_force_n(w, grip, hands):
    """The squeeze per pad a HOUSE grip mode commands: its GRIP_MODES cap (grip_outcome's default grip when none was
    named), clamped to the hand's hardware limit."""
    grip = grip or ("two_hand" if len(hands) == 2 else "normal")
    cap = mcommon.GRIP_MODES.get(grip, mcommon.GRIP_MODES["normal"])[0]
    mode = "pinch" if grip in mcommon.PINCH_GRIPS else "power"
    return min(cap, min(kbody.grip_limit_n(w.s, hand, mode) for hand in hands))


def disagreement(w, target, facts):
    """None when HOUSE's location (and, on a surface, its spot) of the target matches where physics has it, else what
    differs."""
    rec = w.s["entities"][target]
    loc = rec.get("location")
    if (loc == "robot") != bool(facts["held"]) or (loc != "robot" and loc not in facts["rest_on"]):
        return "HOUSE has {} at {}; physics: held {}, resting on {}".format(
            target, loc, facts["held"], ", ".join(facts["rest_on"]) or "nothing")
    if loc != "robot" and loc not in w.s["rooms"] and isinstance(rec.get("spos"), list):
        got = spos_on(w, loc, target, *facts["xy"])
        gap = math.dist(got, rec["spos"])
        if gap > scene.value("pose_tol_m"):
            return "HOUSE has {} at spos {} on {}; physics measures spos {} ({:.3f} m apart)".format(
                target, rec["spos"], loc, got, gap)
    return None


class StepSync:
    """HOUSE steps are transactions: a refusal after the provider ran (an after-hook, the energy check) rolls the whole
    step back, and an affordance probe runs a handler only to roll it back. The engine state a step produced is kept
    once HOUSE committed the step and undone otherwise. snapshot() -> state; restore(state)."""

    def __init__(self, snapshot, restore):
        self.snapshot, self.restore = snapshot, restore
        self.saved, self.open = snapshot(), None

    def begin(self, env):
        """Settle the last simulated step; True while a HOUSE step runs (simulate), False for an affordance probe."""
        self.end(env)
        steps, done = env.world.s["steps"], len(env._history)
        if done == steps:
            return False
        if done != steps - 1:
            raise RuntimeError("house_physics: HOUSE step bookkeeping changed (steps {}, history {})".format(steps, done))
        self.open = steps
        return True

    def end(self, env):
        """Commit (HOUSE kept the step) or undo (HOUSE rolled it back) the physics of a step that has ended."""
        if self.open is None or len(env._history) < self.open:
            return
        if env._history[self.open - 1]["ok"]:
            self.saved = self.snapshot()
        else:
            self.restore(self.saved)
        self.open = None
