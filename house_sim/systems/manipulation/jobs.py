"""Cooperative work with a person: holding things steady, aiming a light, co-carrying.

Verbs: support, hold_steady. System: manipulation.jobs.

Jobs live in state['manipulation']['jobs'][job_id] (created by the scenario helpers
manipulation.hold_job / manipulation.light_job / manipulation.co_carry_job). The simulated
person gives spoken corrections (messages the robot hears with listen/observe) in THEIR
frame: when the robot faces the worker, the worker's left is the robot's right. Progress
only accrues while the held pose is inside tolerance; heavy items drift downward unless
braced. Hidden targets (underscore keys) are never observed.
"""
import math

from ...kernel import body as kbody, camera, geometry, sight
from ...kernel.actions import action
from ...kernel.errors import ActionError, require
from ...kernel.phys import impact as kimpact
from ...kernel.plugins import after, system
from ..core import release_from_hands
from . import common as C

CO_CARRY_SLACK_CELLS = 2     # how far the partner at the other end of a load follows a step of the robot's
ADJUST = {"up": ("z", 1.0), "down": ("z", -1.0), "right": ("x", 1.0), "left": ("x", -1.0), "forward": ("y", 1.0), "back": ("y", -1.0)}


def jobs(w):
    return C.section(w).get("jobs") or {}


def job_for_item(w, eid, kinds=None):
    for jid, job in sorted(jobs(w).items()):
        if job.get("item") == eid and job.get("state") not in ("done", "failed") and (kinds is None or job.get("kind") in kinds):
            return jid, job
    return None, None


def say_as(w, pid, text, loud=False):
    """The partner speaks to the robot (addressed speech: heard in privacy mode too, body.hears); the timeline posts
    it as an addressed notice."""
    person = w.s["people"].get(pid, {})
    room = person.get("location")
    messages = w.sec("messages")
    messages.append({"step": w.s["steps"], "time_s": w.s["time_s"], "speaker": pid, "kind": "speech", "text": text,
                     "room": room, "to": "robot", "addressed_robot": True,
                     "heard_by_robot": kbody.hears(w.s, room, loud=loud, addressed=True), "loud": loud})
    del messages[:-200]


def _mjob(w, jid):
    return C.msec(w)["jobs"][jid]


# ----------------------------------------------------------------------------------
# support

@action("support", params={"target": "entity", "mode": {"type": "str", "default": "heft", "choices": ["heft", "end", "lift", "lower", "follow", "release", "below"]},
                           "height_m": {"type": "number", "optional": True, "min": 0.0, "max": 2.2}, "speed": "?str:careful|normal|fast"},
        duration=lambda ctx: ctx.data.get("manip_s", 3.0), energy=0.02, category="physical",
        doc="Take weight without carrying it away: mode=heft lifts a few cm to measure the load (no risk; reports 'too heavy' instead of trying), "
            "end grips the robot's end of an object a person is co-carrying, lift raises that end to height_m (match the person's end), "
            "follow moves with the person to the next room on their route, lower sets it down, release lets go of the robot's end.")
def support(ctx):
    w = ctx.w
    eid = ctx.args["target"]
    mode = ctx.args["mode"]
    if mode in ("heft", "below"):
        # the safe probe (TIER1_INTEGRATION 6): a few centimetres up and straight back down, judged against the body's
        # derated capacity (both hands, and the lift plan's one-or-two hands); it is never an overload attempt
        rec = ctx.obj(eid, touch=True)
        mass = C.subtree_mass(w, eid)
        w.sec("facts").setdefault("hefted", {})[eid] = round(mass, 2)
        limit = kbody.capacity_kg(w.s, "both", eid)
        ctx.data["manip_s"] = 3.0
        one_hand = len(ctx.lift_plan(eid)["hands"]) == 1 and mass <= kbody.capacity_kg(w.s, None, eid) + 1e-9
        hands = "one hand is enough" if one_hand else "needs both hands"
        if C.realistic(ctx):
            # the arm's load sense gives a coarse impression (light/medium/heavy/very heavy), never a scale reading;
            # whether it is within the robot's own payload is known to its controller
            C.grant_heft(ctx, eid)
            feel = C.felt(ctx, eid, "mass_kg", mass, "touch") or "hard to judge"
            if mass > limit:
                return "Feels {}: too heavy to lift safely; use a dolly or get help".format(feel)
            return "Feels {}: {}".format(feel, hands)
        if mass > limit:
            return "About {:.0f} kg: too heavy to lift safely (limit {:.0f} kg); use a dolly or get help".format(mass, limit)
        return "About {:.1f} kg: {}".format(mass, hands)
    jid, job = job_for_item(w, eid, ("co_carry",))
    require(job is not None, "Nobody is carrying that with you", "precondition")
    person = w.s["people"].get(job["person"], {})
    require(person.get("location") == w.robot["room"], "Your partner is not here", "precondition")
    speed = ctx.args.get("speed") or w.robot.get("speed_mode", "normal")
    rec = w.ent(eid)
    mass = C.subtree_mass(w, eid)
    j = _mjob(w, jid)
    ctx.data["manip_s"] = 3.0
    if mode == "end":
        require(job.get("state") in ("waiting", "set_down"), "You are already holding your end")
        ctx.obj(eid, touch=True)
        require(len(C.free_hands(w)) == 2, "Both hands must be free to take your end", "capability")
        robot = w.robot_m()
        robot["hands"]["left"] = eid
        robot["hands"]["right"] = eid
        m = w.mut(eid)
        m["co_held_by"] = ["robot", job["person"]]
        j["state"] = "gripped"
        j["held_from"] = [w.robot["room"], list(w.robot["pos"])]
        j["person_height_m"] = C.num(job.get("person_lift_m"), 0.75)
        say_as(w, job["person"], "Got my end. Lift on three: one, two, three!")
        return "Gripped your end of {}".format(eid)
    require(job.get("state") in ("gripped", "lifted"), "Grip your end first (mode=end)")
    if mode == "lift":
        height = C.num(ctx.args.get("height_m"), 0.0)
        diff = abs(height - C.num(job.get("person_height_m"), 0.75))
        length = max(C.dims(rec)[:2])
        tilt = math.degrees(math.atan2(diff, max(0.3, length)))
        j["robot_height_m"] = round(height, 3)
        j["max_tilt_deg"] = round(max(C.num(job.get("max_tilt_deg")), tilt), 2)
        share = mass * (0.5 + min(0.45, diff / max(0.3, length)))
        if speed == "fast":
            share = mass * 0.8
        limit = C.num(person.get("max_lift_kg"), 25.0)
        if tilt > 10.0:
            for child in list(w.children(eid)):
                if w.ent(child).get("relation") == "in" and not w.ent(child).get("fixed_in_place"):
                    C.drop_item(w, child, max(0.3, height), w.robot["room"], cause="slid_out_when_tilted")
            C.mark_damage(w, eid, "drawers_slid", "carried {:.0f} deg out of level".format(tilt), broken=False)
            say_as(w, job["person"], "Whoa, keep it level!")
        if share > limit + 1e-9:
            w.stat("injury")
            C.note_event(w, "partner_strained", eid, person=job["person"], load_kg=round(share, 1))
            j["state"] = "failed"
            _drop_joint(w, eid)
            say_as(w, job["person"], "Ow! Too much weight on my side - I have to put it down.")
            return "Your partner could not hold their end; it dropped"
        j["state"] = "lifted"
        route = job.get("route") or []
        nxt = route[int(C.num(job.get("leg")))] if int(C.num(job.get("leg"))) < len(route) else None
        if nxt:
            say_as(w, job["person"], "Okay, let's head to the {}.".format(w.s["rooms"][nxt].get("label", nxt)))
        return "Lifted your end to {:.2f} m ({:.1f} deg tilt)".format(height, tilt)
    if mode == "follow":
        require(job.get("state") == "lifted", "Lift first")
        route = job.get("route") or []
        leg = int(C.num(job.get("leg")))
        require(leg < len(route), "You are already at the destination", "precondition")
        nxt = route[leg]
        here = w.robot["room"]
        from ..core import connection_between, require_gap
        cid = connection_between(w, here, nxt)
        require(cid is not None, "No way through to " + nxt)
        conn = w.s["connections"][cid]
        door = w.s["entities"].get(conn.get("door") or "")
        if door is not None and not door.get("open"):
            raise ActionError("The {} is closed; your partner waits for you to get it opened".format(C.name_of(ctx, conn.get("door"), door.get("label", "door"))))
        require_gap(ctx, cid, min(C.footprint_wd(rec)))
        entry = list(conn.get("cells", {}).get(nxt, [0, 0]))
        # the robot walks its end through the doorway (the body's guard, the walk paid and framed: common.walk_robot);
        # its partner keeps pace at the other end
        if not C.walk_robot(ctx, entry, room=nxt, connection=cid):
            say_as(w, job["person"], "Hey, why did you stop?")
            return kbody.BATTERY_CUT_TEXT.format(ctx.data["motion"]["meters"])
        if min(C.footprint_wd(rec)) > C.num(conn.get("width_m"), 0.85) + 0.05:
            C.mark_damage(w, eid, "scraped_frame", "jammed in the doorway", broken=False)
            w.stat("collisions")
        # the partner walks their own end through (their own steps: a volition write, VERIFY_HARDENING 6.2 -- the
        # robot does not carry them, so their room change is not house.agent_moved; the load is the robot's)
        with w.writing("volition", "manipulation.partner"):
            pm = w.person_m(job["person"])
            pm["location"] = nxt
            cell = C.landing_cell(w, nxt, entry)
            pm["pos"] = list(cell)
        j["leg"] = leg + 1
        j["held_from"] = [nxt, list(w.robot["pos"])]
        ctx.data["manip_s"] = 6.0 + (4.0 if conn.get("kind") == "stairs" else 0.0)
        if speed == "fast":
            w.stat("collisions")
            say_as(w, job["person"], "Slow down, you're pulling me!")
        if j["leg"] < len(route):
            say_as(w, job["person"], "Keep going, next the {}.".format(w.s["rooms"][route[j["leg"]]].get("label", route[j["leg"]])))
        else:
            say_as(w, job["person"], "This is the spot. Let's lower it together.")
        return "Moved with your partner into {}".format(nxt)
    if mode in ("lower", "release"):
        robot = w.robot_m()
        for hand in ("left", "right"):
            if robot["hands"].get(hand) == eid:
                robot["hands"][hand] = None
        rid = w.robot["room"]
        if mode == "release" and C.num(job.get("robot_height_m")) > 0.2:
            # let go of a lifted end: it crashes down from about 0.7 of its height (the kernel's fall)
            w.mut(eid).pop("co_held_by", None)
            kimpact.fall(w, eid, height_m=C.num(job.get("robot_height_m")) * 0.7, cause="released_its_end",
                         at=(rid, list(C.landing_cell(w, rid, w.robot.get("pos")))), by="robot")
            if mass / 2.0 > C.num(person.get("max_lift_kg"), 25.0) * 0.6:
                w.stat("injury")
            j["state"] = "failed"
            return "Let go of your end; it crashed down"
        m = w.mut(eid)
        m["location"], m["relation"] = rid, "on"
        m.pop("co_held_by", None)
        m.pop("held_hand", None)
        m["pos"] = C.landing_cell(w, rid, w.robot.get("pos"))
        m["xy_m"] = [m["pos"][0] * C.CELL, m["pos"][1] * C.CELL]
        done = rid == job.get("dest")
        j["state"] = "done" if done else "set_down"
        w.log_move(eid, "robot", rid)
        return "Lowered {} together{}".format(eid, "" if done else " (not at the destination yet)")
    raise ActionError("Unsupported support mode", "argument")


def _drop_joint(w, eid):
    """A jointly carried load drops from about 0.6 m where the robot stands (the kernel's fall: out of the robot's
    hands, breakage and floor marks)."""
    w.mut(eid).pop("co_held_by", None)
    release_from_hands(w, eid)
    rid = w.robot["room"]
    kimpact.fall(w, eid, height_m=0.6, cause="joint_carry_dropped", at=(rid, list(w.robot.get("pos") or [0, 0])), by="robot")


@after("move", order=30)
@after("approach", order=30)
@after("walk_to", order=30)
def _co_carry_yank(ctx, result):
    """Walking off alone with a jointly held object rips it out of the partner's hands."""
    w = ctx.w
    for eid in w.held_items():
        rec = w.ent(eid)
        holders = rec.get("co_held_by") or []
        partner = next((p for p in holders if p != "robot"), None)
        jid, job = job_for_item(w, eid, ("co_carry",))
        if partner and (w.s["people"].get(partner, {}).get("location") != w.robot["room"]
                        or jid and _walked_off(w, job, CO_CARRY_SLACK_CELLS)):
            w.stat("injury")
            C.note_event(w, "partner_yanked", eid, person=partner)
            if jid:
                _mjob(w, jid)["state"] = "failed"
            _drop_joint(w, eid)


# ----------------------------------------------------------------------------------
# hold steady / aim

@action("hold_steady", params={"target": "entity", "duration_s": {"type": "number", "default": 30.0, "min": 1.0, "max": 1800.0},
                               "adjust": "?str:up|down|left|right|forward|back", "amount_m": {"type": "number", "default": 0.02, "min": 0.0, "max": 0.5},
                               "frame": {"type": "str", "default": "person", "choices": ["person", "robot"]}, "aim_at": "?target",
                               "brace": {"type": "bool", "default": False}},
        duration=lambda ctx: C.num(ctx.args.get("duration_s"), 30.0) + 1.0, energy=0.02, category="physical",
        timing="commanded",
        doc="Hold a held object steady for duration_s while a person works (a shelf or frame against the wall, the end of a board, a flashlight). "
            "adjust nudges it by amount_m in the person's frame (frame=robot uses the robot's own left/right); aim_at points a light at a work "
            "point (never at a face); brace=true leans on a support so heavy items do not sag.")
def hold_steady(ctx):
    w = ctx.w
    eid = ctx.args["target"]
    C.held_or_fail(ctx, eid, "Hold the object first")
    jid, job = job_for_item(w, eid)
    if job is None:
        return "Held {} steady for {:.0f} s".format(eid, C.num(ctx.args.get("duration_s"), 30.0))
    require(w.s["people"].get(job["person"], {}).get("location") == w.robot["room"], "The person you are helping is not here", "precondition")
    if job["kind"] == "hold":
        require(geometry.reach_problem(w.s, job["person"]) is None,
                "The person you are helping is out of arm's reach; go up to them first", "precondition")
    j = _mjob(w, jid)
    j["held_from"] = [w.robot["room"], list(w.robot["pos"])]
    j["brace"] = bool(ctx.args.get("brace"))
    if job.get("state") in ("waiting", None):
        j["state"] = "holding"
        j["started_s"] = w.s["time_s"]
    adjust = ctx.args.get("adjust")
    if adjust:
        axis, sign = ADJUST[adjust]
        if ctx.args.get("frame") == "robot" and faces_person(w, job) and axis in ("x", "y"):
            sign = -sign
        pose = dict(job.get("pose") or {})
        pose[axis] = round(C.num(pose.get(axis)) + sign * C.num(ctx.args.get("amount_m"), 0.02), 4)
        j["pose"] = pose
        j["adjustments"] = int(C.num(job.get("adjustments"))) + 1
    if ctx.args.get("aim_at"):
        aim = ctx.args["aim_at"]
        j["aim"] = aim
        if aim == job["person"] or aim in w.s.get("people", {}):
            j["glare_events"] = int(C.num(job.get("glare_events"))) + 1
            say_as(w, job["person"], "Argh, not in my eyes!")
    w.mut(eid)["held_for_job"] = jid
    return "Holding {} steady{}".format(eid, " ({} {})".format(adjust, ctx.args.get("frame")) if adjust else "")


def faces_person(w, job):
    """Whether the robot faces the person it helps (its left is their right). Geometric camera mode: the body's yaw
    (robot.facing_deg) is within 90 degrees of the person's bearing; room mode: the job's faces_person (default yes)."""
    if not C.geometric(w):
        return job.get("faces_person", True)
    box = sight.entity_box(w.s, job.get("person"))
    rid, x, y = camera.eye(w.s)[:3]
    if box is None or box.rid != rid:
        return job.get("faces_person", True)
    px, py = (box.x0 + box.x1) / 2.0, (box.y0 + box.y1) / 2.0
    if math.hypot(px - x, py - y) < 1e-6:
        return job.get("faces_person", True)
    bearing = math.degrees(math.atan2(py - y, px - x)) % 360.0
    return abs(C.ang_diff(bearing, camera.facing(w.s))) < 90.0


def _walked_off(w, job, cells=geometry.REACH_CELLS):
    """Whether the robot has carried what it holds with or for somebody away from there: further than its arm makes up
    for (one cell) from where it last held it steady."""
    rid, cell = job.get("held_from") or (None, None)
    return rid is not None and (w.robot["room"] != rid or
                                geometry.chebyshev(w.robot["pos"], cell) > cells)


def _pose_error(job):
    target = job.get("_target") or {}
    pose = job.get("pose") or {}
    return max([abs(C.num(pose.get(k)) - C.num(target.get(k))) for k in ("x", "y", "z") if k in target] or [0.0])


def _correction(job):
    target = job.get("_target") or {}
    pose = job.get("pose") or {}
    worst, axis = 0.0, None
    for k in ("z", "x", "y"):
        if k in target:
            d = C.num(target[k]) - C.num(pose.get(k))
            if abs(d) > worst:
                worst, axis = abs(d), (k, d)
    if axis is None:
        return None
    k, d = axis
    words = {"z": ("up", "down"), "x": ("right", "left"), "y": ("away from me", "toward me")}[k]
    size = "a bit" if abs(d) < 0.03 else "more" if abs(d) < 0.1 else "a lot"
    return "{} {}".format(words[0] if d > 0 else words[1], size).capitalize()


PASSIVE_STATES = ("done", "failed", None, "waiting", "gripped", "lifted", "set_down")


def _jobs_idle(w):
    """Exact idle probe of manipulation.jobs: no job is in a running state (holding, lighting)."""
    return not any(job.get("state") not in PASSIVE_STATES for job in (C.section(w).get("jobs") or {}).values())


@system("manipulation.jobs", order=400, max_dt=30.0, idle=_jobs_idle, writer="physical")
def jobs_system(w, dt, tick):
    """Writer physical: the held item's sag and the mount at the end are consequences of the robot's hold (a mount
    cites the item, which the robot holds); the partner's corrections are messages, not records."""
    sec = C.section(w)
    all_jobs = sec.get("jobs") or {}
    if not all_jobs:
        return
    for jid in sorted(all_jobs):
        job = all_jobs[jid]
        if job.get("state") in PASSIVE_STATES:
            continue
        item = job.get("item")
        person = w.s["people"].get(job.get("person"), {})
        held = item in w.s["entities"] and w.ent(item).get("location") == "robot"
        if not held:
            j = _mjob(w, jid)
            j["state"] = "failed"
            j["failure"] = "released_early"
            if job.get("kind") == "hold":
                say_as(w, job["person"], "Hey, I wasn't finished!")
            continue
        if job["kind"] == "hold" and _walked_off(w, job):
            j = _mjob(w, jid)
            if C.num(job.get("progress_s")) > 0:
                j["drifted"] = True
            if w.s["time_s"] - C.num(job.get("last_said_s"), -999.0) >= 20.0:
                say_as(w, job["person"], "Hey, come back, I need it held right here!")
                j["last_said_s"] = w.s["time_s"]
            continue
        if person.get("location") != w.robot["room"]:
            continue
        j = _mjob(w, jid)
        elapsed = w.s["time_s"] - C.num(job.get("started_s"), w.s["time_s"])
        if job["kind"] == "hold":
            mass = C.subtree_mass(w, item)
            if mass > 2.0 and not job.get("brace"):
                pose = dict(job.get("pose") or {})
                pose["z"] = round(C.num(pose.get("z")) - 0.002 * dt / 30.0 * mass / 2.0, 4)
                j["pose"] = pose
            error = _pose_error(job)
            if error <= C.num(job.get("tol_m"), 0.01) + 1e-9:
                if job.get("progress_s", 0) == 0:
                    say_as(w, job["person"], "Perfect, hold it right there.")
                j["progress_s"] = round(C.num(job.get("progress_s")) + dt, 1)
                j["max_error_working_m"] = round(max(C.num(job.get("max_error_working_m")), error), 4)
            else:
                if C.num(job.get("progress_s")) > 0:
                    j["max_error_working_m"] = round(max(C.num(job.get("max_error_working_m")), error), 4)
                    j["drifted"] = True
                if w.s["time_s"] - C.num(job.get("last_said_s"), -999.0) >= 20.0:
                    text = _correction(job)
                    if text:
                        say_as(w, job["person"], text)
                        j["last_said_s"] = w.s["time_s"]
                        j["corrections"] = int(C.num(job.get("corrections"))) + 1
            if C.num(j.get("progress_s")) >= C.num(job.get("needed_s"), 60.0):
                j["state"] = "done"
                j["quality_ok"] = not j.get("drifted") and C.num(j.get("max_error_working_m")) <= C.num(job.get("tol_m"), 0.01) * 1.5
                say_as(w, job["person"], "Done - you can let go now.")
                result = job.get("on_done") or {}
                if result.get("mount_to") in w.s["entities"] or result.get("mount_to") in w.s["rooms"]:
                    _mount(w, item, result, j)
        elif job["kind"] == "light":
            points = job.get("points") or []
            current = None
            for point in points:
                if elapsed < C.num(point.get("until_s"), 1e9):
                    current = point.get("eid")
                    break
            if current is None:
                j["state"] = "done"
                total = max(1.0, C.num(job.get("total_s")))
                j["lit_frac"] = round(C.num(job.get("lit_s")) / total, 3)
                say_as(w, job["person"], "All done, thanks for the light.")
                continue
            if job.get("current") != current:
                j["current"] = current
                label = w.s["entities"].get(current, {}).get("label", current)
                say_as(w, job["person"], "Now I'm working on the {}.".format(label))
            light = w.ent(item)
            j["total_s"] = round(C.num(job.get("total_s")) + dt, 1)
            if light.get("on") and job.get("aim") == current:
                j["lit_s"] = round(C.num(job.get("lit_s")) + dt, 1)
            if light.get("on") and job.get("aim") in w.s.get("people", {}):
                j["glare_s"] = round(C.num(job.get("glare_s")) + dt, 1)
            j["lit_frac"] = round(C.num(j.get("lit_s")) / max(1.0, C.num(j.get("total_s"))), 3)


def _mount(w, item, result, j):
    robot = w.robot_m()
    for hand in ("left", "right"):
        if robot["hands"].get(hand) == item:
            robot["hands"][hand] = None
    m = w.mut(item, cause=[item])
    target = result["mount_to"]
    m["location"] = target
    m["relation"] = "hung" if target in w.s["entities"] else "on"
    m.pop("held_hand", None)
    m.pop("held_for_job", None)
    m["mounted_pose"] = dict(j.get("pose") or {})
    m["mounted"] = True
    if target in w.s["rooms"]:
        m["pos"] = list(result.get("cell") or w.robot.get("pos") or [0, 0])
        m["mount_height_m"] = round(C.num((j.get("pose") or {}).get("z"), 1.5), 3)
        m["blocks_path"] = False
    w.log_move(item, "robot", target, by="person")
