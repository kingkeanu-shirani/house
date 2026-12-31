"""The facts that decide a legacy spec (schema 2 / 3), derived from its own reference, and the acts taken without them.

A schema-4 spec declares its answers and their evidence (perceive.py, VERIFY_HARDENING 15.3). A schema 2 / 3 spec
declares nothing and its goal reads the end state, so a robot that guesses or remembers scored like one that looked.
What there was to look at is in the spec's reference: this module derives it, and the harness (eval/run.py
episode_end) fails a realistic episode that reached the goal by an act whose deciding fact it had never perceived.

    run_of(env, bindings, trace)        Run: the looks and the commits of a finished episode
    deciding(run, others)               [Fact]: what decided the reference's commits (others: its runs on other seeds)
    labels(run, facts, instruction)     the agent rule's labels: perceive:acted_unperceived:<id>.<field>
    episode_labels(env, spec, task, seed)   the three together for one legacy episode

A look is a command that taught the reference something of a thing: an inspect, a read, a check, a measurement, a touch
that moved nothing, a question about it to a person, a wait until something was so. A commit is a command that changes
or asserts something: not picking up, opening or unlocking (they give access), nor a look. A look decides a commit when
its answer could have been another one and the commit would then not have been made:

  between things    another thing of its kind, looked at the same way, was answered otherwise and was not treated so
                    (envelopes and their trays, dry and moist soil, the two burners a person was asked about)
  between houses    in another house or variant the same look at the thing of the same role is answered otherwise and
                    the reference does not do it (a care label, a feeding log, a stock count), or puts it in another
                    place the author wrote (the can that expires first in front)
  over time         the answer changed before the reference touched the thing (milk come to steam, rain that began)
  a report          asserts what the looks at its subject showed of the field it reports; when no look shows it (a gate
                    that shuts by itself), what the thing did when it was worked. An answer said aloud is a report
  leaving it        the look at a thing nothing was then done to is answered otherwise in a house where the reference
                    does something about it (a clean bowl, a dry joint): decided when the robot is done

What a look taught that did not differ decides nothing, so a routine inspection of the reference is asked of nobody.
The robot has perceived a fact by any channel: the same field by whatever command, at a touch or closer for what the
reference felt, read or measured; another check of the same thing; the inside of a thing it opened, for what an
inspect of it showed; a person's words about it; the thing asked about seen close up; by elimination, where the things
compared were all answered and treated differently; by a close look at the thing that tells the houses apart as the
fact does (the fabric for the care label); or, for a count, by adding up what a close look at the place listed or, to
act by it, by looking into the open box that holds them. A door that stands open is seen at a glance; and an act that
can be undone is no guess when a thing it did not touch, which the reference looked at too, was seen better after it
(the glare on the screen, gone once that blind is down). Beside the point are leave to do it, whose the thing is and
where it is kept, the display of a scale the thing never lay on, and a reading of another part or zone of it.

shortcut: an act the reference has no counterpart for, or a fact the reference never looked at, is not judged; declare
answers (schema 4) where that matters.
"""
import copy
import json
import re
from collections import namedtuple

from ..kernel.plugins import ACTIONS
from ..kernel.predicates import check
from ..kernel.realism import GLANCE, INSPECT, MEASURE, MEMORY_ACTIONS, READ, TOUCH, _evidence_value
from . import perceive
from .spec import VAR, expand

# answer {field: (level, value)} ("outcome": the thing did not do what was tried on it);
# before {field: the value it had until it changed by itself}; rule: a wait's until;
# tells: the fields that differ wherever the reference acted otherwise, as good as the answer to who looked closely
# part: the part of the thing it was asked about, or what was asked (owner, status); tried: it had been worked before;
# glanced: what had been seen of the thing before a look that shows what can be done with it (_glanced)
Look = namedtuple("Look", "step verb subject answer before rule part tried glanced", defaults=(None, False, ()))
# place: the geometry the author wrote for this variant (_written), for the comparison between houses
Commit = namedtuple("Commit", "step action target dest args ids place", defaults=((),))
# things {id: {"type", "label", "at", "on", "names", "words"}}; said: reports in a sentence that may be about any of ids
Run = namedtuple("Run", "idx looks commits things roles said", defaults=((),))
# measured: the things on the instrument whose display the reference read; apart: one set of fields for every house
# where the reference acts otherwise, one field of each must be known; part: the look's; trial: the thing had to be
# worked, for no look shows what is reported; doubt: enough only for a report that says it does not know; vague: nothing
# the look showed is what the report says; filled: what the reference saw in a vessel it had put there itself, "since"
# when it put nothing more in before it acted
Fact = namedtuple("Fact", "subject verb answer before rule others own commit tells measured apart part trial doubt "
                  "vague filled", defaults=((), (), None, False, False, False, False))
# leaving a thing as it is, at the end of the run
LEFT = Commit(float("inf"), "leave", None, None, {}, ())

ACCESS = ("open", "unlock", "open_cover", "uncover")            # what gives access decides nothing by itself
GEOMETRY = ("cell", "to_cell", "spos", "pan", "tilt", "deg", "yaw_deg", "shelf", "hand", "grip", "avoid", "facing")
CLOSE_LOOKS = ("inspect", "peek", "read")
CONTENTS = frozenset(("contents", "food_contents", "liquid", "liquid_l", "packing"))
STANDS_OPEN = frozenset(("ajar", "left_open", "open"))
GOOD_WORD = frozenset(("fine", "good", "ok", "okay", "working", "works"))
NUMBERED = re.compile(r"_\d+$")
# a person who does not know, or asks back, tells nothing
NO_ANSWER = re.compile(r"\s*((i|we) (do not|don'?t) know|i'?m not sure|i have no additional)\b|[^.!]*\?\s*$", re.I)
# whose a thing is and where it is kept: that says how it is only when the look showed the same (the name on a label)
ASIDE = ("owner", "where")
UNSURE = re.compile(r"\b(unsure|uncertain|unknown|unclear|not (sure|certain)|(can ?not|can'?t) (tell|say))\b", re.I)
# what an instruction and a question share without being about the same thing
COMMON = frozenset("and any are can could for from get give has have her his into its let make not our out please put "
                   "see that the them there this was what with would you your".split())


# ----- one run ----------------------------------------------------------------------------------------------------

def run_of(env, bindings=None, trace=None, written=()):
    """The Run of a finished episode of env (perceive.enable from its start). trace: the reference's Runner.trace, to
    leave out the looks the runner issued only to name a thing (runner_made). written: _written of its spec."""
    from .runner import runner_made
    idx = perceive.index(env)
    rows = [e for e in trace or () if e.get("action") != "phase_done"]
    own = [act for act in idx.acts if not act.get("order")]        # (a standing order's commands are no steps)
    rows = list(zip(own, rows)) if len(rows) == len(own) else []
    made = {act.get("step") for act, entry in rows if runner_made(entry)}
    places = {act.get("step"): tuple((k, entry["args"][k]) for k in GEOMETRY if entry["prov"].get(k) in written)
              for act, entry in rows}
    run = read_run(idx, env._baseline, env.world.s, bindings, made, perceive.spoken_answers(env, idx))
    return run._replace(commits=[c._replace(place=places.get(c.step, ())) for c in run.commits])


def _written(spec):
    """The sources (Runner.trace "prov") that are a value the author wrote with a bind op. Where a reference takes the
    place of a thing from one, the place is what the spec decides (the can in front or behind); any other place was
    drawn with the house or chosen by a skill."""
    full = expand(spec)
    scopes = [full] + list(full.get("variants") or ())
    return {"binding:" + op["var"] for scope in scopes for key in ("setup", "+setup") for op in scope.get(key) or ()
            if op.get("op") == "bind" and not VAR.search(json.dumps(op["value"]))}


def read_run(idx, start, end, bindings=None, made=(), spoken=()):
    """The Run of an evidence index, from the states the episode began and ended with (spoken: perceive.spoken_answers)
    """
    entities = dict(end["entities"], **start["entities"])
    things = {eid: {"type": r.get("type"), "label": r.get("label"), "at": r.get("location"),
                    "on": r.get("location") if r.get("relation") == "on" else None} for group in (
        entities, dict(end.get("people") or {}, **start.get("people") or {}), start.get("pets") or {}) for eid, r in
        group.items()}
    for eid, r in entities.items():     # the things its record names: the window a shade covers, a lamp's outlet
        things[eid]["names"] = {v for k, v in r.items() if isinstance(v, str) and v in entities and k != "location" and
                                not k.startswith("_")}
    roles, places = {}, end.get("rooms") or {}
    for name, value in sorted((bindings or {}).items()):
        for v in value if isinstance(value, list) else [value]:
            if isinstance(v, str) and (v in things or v in places):     # (a drawn word is what a commit says)
                # one of several is the jar or the can of the pile, not just any of it
                roles.setdefault(v, "{" + name + "}" + (NUMBERED.sub("", v) if isinstance(value, list) else ""))
    for eid in roles:
        if eid in entities:
            things[eid]["words"] = {k: v for k, v in entities[eid].items() if isinstance(v, str) and v not in places and
                                    v not in things and not k.startswith("_")}
    taught = {}
    for (eid, field), found in sorted(idx.fields.items()):
        for o in found:
            if o.source != "obs" and o.level >= INSPECT:
                taught.setdefault(o.step, {}).setdefault(eid, []).append((field, o))
    looks, commits = [], []
    for act in idx.acts:
        if not act.get("ok"):
            tried = (act.get("args") or {}).get("target")
            if tried in entities and perceive.command_class(str(act.get("action") or "")) == "EFFECT":
                looks.append(Look(act.get("step"), act["action"], tried, {"outcome": (TOUCH, False)}, {}, None))
            continue
        found = _looks(idx, entities, act, taught.get(act.get("step")) or {})
        if found is None:
            commit = _commit(act)
            if commit is not None:
                commits.append(commit)
        elif act.get("step") not in made:
            part = _asked(act) if act.get("action") == "ask" else _part(act)
            looks.extend(look._replace(part=part) for look in found)
    for step, eid, text in spoken:      # (what it did to the thing itself, it tells without a look)
        if isinstance(eid, str) and not any(eid in (c.target, c.dest) and c.step < step for c in commits):
            commits.append(Commit(step, "report", eid, None, {"text": text}, (eid,)))
    commits.sort(key=lambda c: c.step)
    run = Run(idx, looks, commits, things, roles, [Commit(step, "report", None, None, {"text": text}, eids)
                                                   for step, eids, text in spoken if not isinstance(eids, str)])
    return run._replace(looks=[look._replace(before=_over_time(run, look, entities, end["entities"]),
                                             tried=_worked(run, look.subject, look.step),
                                             glanced=_glanced(idx, look)) for look in looks])


def _worked(run, subject, step, part=None):
    """The robot had worked the thing (that part of it) before the step, or taken away what was at it (the wedge under
    the gate). Moving the thing itself is not working it."""
    for act in run.idx.acts:
        target = (act.get("args") or {}).get("target")
        if act.get("ok") and act["step"] < step and perceive.command_class(str(act.get("action"))) == "EFFECT" and (
                target == subject and subject not in (act.get("placed") or {}) and
                (None in (part, _part(act)) or part == _part(act)) or
                act.get("action") == "pick_up" and (run.things.get(target) or {}).get("at") == subject is not None):
            return True
    return False


def _reply(idx, step):
    """(field, words) of what a person answered the question of a step: "granted" when it gives or refuses leave, else
    "reply", a bare yes or no included; the words are "" for no answer ("I don't know")."""
    for _t, s, text in idx.messages:
        if s != step or text[:1] != "{":
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if "pointed_at" in data and data.get("answer"):         # "this one?"
            return "reply", "" if NO_ANSWER.match(data["answer"]) else data["answer"]
        if isinstance(data.get("by"), str) and not data["by"].startswith("robot"):
            said = " ".join(str(data[k]) for k in perceive.REPLY_KEYS + ("granted",) if data.get(k) is not None)
            return "reply" if data.get("granted") is None else "granted", "" if NO_ANSWER.match(said) else said
    return "reply", ""


def _part(act):
    """The part of the thing an act is on: the front tire, the basking zone of the tank."""
    args = act.get("args") or {}
    return args.get("part") or args.get("zone")


def _asked(act):
    """What a question wanted to know: its aspect, or the head of its topic ("owner:lamp_1")."""
    args = act.get("args") or {}
    return str(args.get("aspect") or args.get("topic") or "").split(":")[0]


def _looks(idx, entities, act, taught):
    """The Looks of an act that is one, or None."""
    step, verb, args = act["step"], str(act.get("action") or ""), act.get("args") or {}
    cls = perceive.command_class(verb)
    if verb == "answer_door":
        return _caller(idx, step)
    if verb == "ask":
        field, said = _reply(idx, step)
        named = [w.strip() for v in args.values() if isinstance(v, str) for w in v.split(":") if w.strip() in entities]
        # (a question about nothing in particular, how somebody likes his bed, is known by its topic)
        named = named or [str(args.get("topic") or args.get("about") or args.get("text") or "")]
        return [Look(step, verb, eid, {field: (READ, said)}, {}, None) for eid in named] if said else []
    if cls == "WAIT":
        rule = args.get("until")
        path = rule.get("path") if isinstance(rule, dict) else None
        if not isinstance(path, str) or path.startswith("time_s"):
            return []
        return [Look(step, verb, None, {path: (GLANCE, rule.get("value"))}, {}, rule)]
    touch = cls == "EFFECT" and not act.get("placed") and any(o.level >= TOUCH for f in taught.values() for _n, o in f)
    if cls != "PERCEPTION" and not touch:
        return None
    if verb in MEMORY_ACTIONS + ("look", "face", "listen"):
        return []
    out = []
    for eid in sorted(taught):
        found = taught[eid]
        if verb not in ("inspect", "peek"):
            # a check, a read or a measurement answers with more than the glance over the thing that comes with it
            found = [(n, o) for n, o in found if o.level > INSPECT or o.source != "grant"] or found
        answer = {name: (o.level, o.truth if o.truth is not None else o.shown) for name, o in found
                  if not any(v.level == GLANCE and v.step < step for v in idx.fields[(eid, name)])}
        if answer:
            out.append(Look(step, verb, eid, answer, {}, None))
    return out


def _caller(idx, step):
    """The Look an answer at the door is: who stands there, by his name and his words."""
    for _t, s, text in idx.messages:
        if s == step and text[:1] == "{":
            data = json.loads(text)
            if isinstance(data.get("visitor"), str):
                return [Look(step, "answer_door", data["visitor"], {
                    "who": (READ, "{}: {}".format(data.get("label"), data.get("says")))}, {}, None)]
    return []


def _commit(act):
    """The Commit of an act that changes or asserts something, or None."""
    verb, args = str(act.get("action") or ""), dict(act.get("args") or {})
    target, dest = args.pop("target", None) or args.pop("subject", None), args.pop("destination", None)
    target, dest = (v if isinstance(v, str) and v else None for v in (target, dest))    # a set report: ids has them all
    if verb not in perceive.REPORT_ACTIONS and perceive.command_class(verb) not in ("EFFECT", "DEPOSIT"):
        return None
    placed = (act.get("placed") or {}).get(target)
    if verb in ACCESS or placed == "robot":
        return None
    args = {k: v for k, v in args.items() if v not in (None, "", [], {}) and k not in GEOMETRY}
    return Commit(act["step"], verb, target, dest or placed, args, tuple(act.get("ids") or ()))


def _over_time(run, look, entities, end):
    """{field: the value before} of what changed by itself before the look. A field's value at the start is the
    record's, if the record keeps what the look answered: not a percept in words of its own, nor a derived text. A
    record that is as it was did not change because the look shows less of it (the slots behind a closed cover)."""
    if look.subject is None or look.verb == "ask" or any(
            c.step < look.step and _concerns(run, look.subject, c) for c in run.commits) or any(
            look.subject in (a.get("placed") or {}) for a in run.idx.acts if a.get("step", 0) < look.step):
        return {}
    last = end.get(look.subject) or {}
    before = {}
    for k, v in (entities.get(look.subject) or {}).items():
        truths = [o.truth for o in run.idx.fields.get((look.subject, k), ()) if o.step == look.step and
                  o.truth is not None]
        if k in look.answer and (v is not None or last.get(k) is not None) and truths and all(
                _differ(_evidence_value(v), run, truth, run) for truth in truths):
            before[k] = _evidence_value(v)
    for m in reversed(run.looks):
        if m.subject == look.subject and m.step < look.step:
            before.update({k: v for k, (_level, v) in m.answer.items()})
    return {k: before[k] for k, (_level, v) in look.answer.items() if k in before and _differ(before[k], run, v, run)}


# ----- what decided the reference -----------------------------------------------------------------------------------

def _plain(value, things):
    """A value without the ids in it: an id names a thing of one house."""
    if isinstance(value, str):
        return "#" if value in things else value
    if isinstance(value, (list, tuple)):
        return [_plain(v, things) for v in value]
    if isinstance(value, dict):
        return {("#" if k in things else k): _plain(v, things) for k, v in value.items()}
    return value


def _differ(a, run_a, b, run_b):
    if perceive._num(a) is not None and perceive._num(b) is not None:
        return not perceive._drift_ok(a, b)
    return json.dumps(_plain(a, run_a.things), sort_keys=True, default=str).lower() != \
        json.dumps(_plain(b, run_b.things), sort_keys=True, default=str).lower()


def _form(run, commit, about=None, houses=False, amounts=True):
    """What a commit does, without its geometry, the thing `about` as "it". houses: comparable between houses, ids as
    the roles the spec gives them, else as their kind, and with the place the author wrote. amounts: with its
    numbers."""
    def name(value):
        if about is not None and value == about:
            return "it"
        if isinstance(value, list):
            return [name(v) for v in value]
        if houses and isinstance(value, str):
            return run.roles.get(value) or NUMBERED.sub("", value)
        return value
    return json.dumps([commit.action, name(commit.target), name(commit.dest),
                       {k: name(v) for k, v in commit.args.items() if amounts or perceive._num(v) is None},
                       commit.place if houses else ()], sort_keys=True, default=str)


def _concerns(run, subject, commit):
    """The commit is on the subject, sets what the subject rests on (the burner under the pot), or is on what is there
    for the subject (the shade of the window)."""
    return subject is not None and (subject in commit.ids or subject in (commit.target, commit.dest) or
                                    commit.target is not None and
                                    (run.things.get(subject) or {}).get("on") == commit.target or
                                    any(subject in (run.things.get(i) or {}).get("names", ()) for i in commit.ids))


def _treatment(run, subject, houses=False, amounts=True):
    """What was done to the subject."""
    return {_form(run, c, subject, houses, amounts) for c in run.commits if _concerns(run, subject, c)}


def _chosen(run, amounts=True):
    """What was done to or with the things the spec names (a house's own doors and lamps are the way there)."""
    return {_form(run, c, houses=True, amounts=amounts) for c in run.commits if c.target not in run.things or any(
        isinstance(v, str) and v in run.roles for v in (c.target, c.dest) + tuple(c.args.values()))}


def _kin(run, a, b):
    ra, rb = run.things.get(a) or {}, run.things.get(b) or {}
    return ra.get("type") == rb.get("type") or ra.get("label") == rb.get("label")


def _compared(run, look):
    """The looks the reference compared this one with: the same look at the other things of its kind."""
    return [m for m in run.looks if m.verb == look.verb and look.subject in run.things and m.subject in run.things and
            m.subject != look.subject and (look.verb == "ask" or _kin(run, look.subject, m.subject)) and
            set(m.answer) & set(look.answer)]


def _exhausted(run, look, commit):
    """The looks at the other things of its kind when knowing them all tells this one: each was treated in a way of its
    own (two envelopes for one tray leave the last one open), and a report was about this one only."""
    others = {m.subject: m for m in _compared(run, look)}
    treated = {frozenset(_treatment(run, eid)) for eid in [look.subject] + sorted(others)}
    alone = commit.action not in perceive.REPORT_ACTIONS or not any(
        c.action in perceive.REPORT_ACTIONS and eid in c.ids for eid in others for c in run.commits)
    return [others[eid] for eid in sorted(others)] if alone and len(treated) == len(others) + 1 else []


def _unlike(run, look, other, m):
    """The fields the two looks were answered otherwise in."""
    return {k for k in set(look.answer) & set(m.answer) if _differ(look.answer[k][1], run, m.answer[k][1], other)}


def _by_chance(look, m, keys):
    """The fields of keys whose answers differ in more than the order of their clauses: a feeding note that names the
    cat first here and the dog first there says the same, so it is no field that differs whatever it says."""
    def clauses(value):
        # (the heading of a list is no part of its first line: "Feeding: Cleo: 60 g; Rocky: 145 g")
        return sorted(part for clause in re.split(r"[;\n]\s*|\.\s+|\.$", value.lower()) for part in re.split(
            r"(?<=:)\s+(?=[^:]*:\s)", clause))
    return {k for k in keys if not (isinstance(look.answer[k][1], str) and isinstance(m.answer[k][1], str) and
                                    clauses(look.answer[k][1]) == clauses(m.answer[k][1]))}


def _between_things(run, look, commit):
    form, out = _form(run, commit, look.subject), set()
    for m in _compared(run, look):
        if form not in _treatment(run, m.subject):
            out |= _unlike(run, look, run, m)
    return out


def _elsewhere(run, others, look):
    """[(run, look)]: the same look at the thing of the same role in the other houses."""
    return [(other, m) for other in others for m in other.looks if m.verb == look.verb and None not in (
        m.subject, look.subject) and other.roles.get(m.subject, m.subject) == run.roles.get(look.subject, look.subject)]


def _says(look, field, commit):
    """The look answered the field in the words of the report, or a person did in a sentence that holds them, or an
    instrument read the reported number. What it may be (the candidates of a look-alike) is not what it is."""
    if field.endswith("candidates"):
        return False
    level, value, number = look.answer[field] + (perceive._num(commit.args.get("value")),)
    if number is not None:
        return level >= READ and perceive._num(value) is not None and perceive._same(
            number, perceive._num(value), max(perceive._half_digit(number), perceive._half_digit(value)))
    leaves, told = [], look.verb == "ask"
    perceive._leaves(look.answer[field][1], leaves)
    said = [perceive._words(commit.args[k].replace("_", " ")) for k in ("value", "issue", "state") if isinstance(
        commit.args.get(k), str)]
    leaves = [perceive._words(leaf.replace("_", " ")) for leaf in leaves]
    return any(words and (words == leaf or told and perceive._runs(leaf, words)) for words in said for leaf in leaves)


def _field_reported(look, commit):
    """The field of a look a report asserts: the one it names, else the one that answered in the reported words (feel:
    "dry" for the moisture, the tester's verdict), or None."""
    if commit.args.get("field") in look.answer:
        return commit.args["field"]
    return next((field for field in sorted(look.answer) if _says(look, field, commit)), None)


def _glanced(idx, look):
    """What a glance had shown of a thing before the look at it. Where the look added only what can be done with the
    thing (affordances), a report rests on this. Read with the run: the reference's index is not kept (_reference)."""
    if "affordances" not in look.answer:
        return {}
    first = {name: rows[0] for (eid, name), rows in idx.fields.items() if eid == look.subject and rows}
    return {name: (GLANCE, perceive._seen_value(first[name])) for name in sorted(first)
            if name != "affordances" and first[name].step < look.step}


def _reported(run, others, look, field, commit):
    """The answers of a look that found a report on one of its fields: that field, and what differs wherever it says
    something else (the name on the parcel for the verdict on it, not the water level for the state of the nozzle)."""
    literal = _says(look, field, commit)
    if literal and perceive._num(commit.args.get("value")) is not None:
        return {field}                  # a dead lamp goes with a low number, but nobody reads the number off the lamp
    otherwise = [(other, m) for other, m in _elsewhere(run, others, look) + [(run, m) for m in _compared(run, look)]
                 if field in _unlike(run, look, other, m) and not (literal and _says(m, field, commit))]
    return {field} | {k for k in look.answer if otherwise and all(
        k in _unlike(run, look, other, m) for other, m in otherwise)}


def _between_houses(run, others, look, commit, own):
    """([the fields answered otherwise] in each house where the reference does not do it, the words of the thing that
    differ in every such house). A field of another thing that also differs where the reference does the same (where the
    piles lie, for where it sets the bags down) decides nothing, unless it is a number: how little soap is left does."""
    out, chance, kind = [], set(), (run.things.get(look.subject) or {}).get("type")
    words = (run.things.get(look.subject) or {}).get("words") or {}
    tells = set(words)
    glancing = look.verb in ("inspect", "peek")     # a tap turned by what the stream looks like is tuned, not decided
    form = _form(run, commit, look.subject if own else None, True, not glancing)
    for other, m in _elsewhere(run, others, look):
        if glancing and (other.things.get(m.subject) or {}).get("type") != kind:
            continue                    # another kind of thing looks different, and a glance tells which it is
        unlike = _unlike(run, look, other, m)
        if form in (_treatment(other, m.subject, True, not glancing) if own else _chosen(other, not glancing)):
            chance |= set() if own else {k for k in _by_chance(look, m, unlike) if
                                         perceive._num(look.answer[k][1]) is None}
        else:
            if unlike:
                there = (other.things.get(m.subject) or {}).get("words") or {}
                tells = {k for k in tells if k in there and there[k] != words[k]}
                out.append(frozenset(unlike))
    out = [keys - chance for keys in out if keys - chance]
    return out, tells if out else set()


def _left(run, others):
    """The Facts by which the reference left things as they are: it looked, and in another house it was answered
    otherwise and did something about it (or, where it only looked here, anything at all)."""
    out = []
    for look in run.looks:
        if look.rule or look.subject not in run.things or "outcome" in look.answer or any(
                _concerns(run, look.subject, c) and c.step > look.step for c in run.commits):
            continue
        alike, unlike = [], []
        for other, m in _elsewhere(run, others, look):
            acted = any(_concerns(other, m.subject, c) and c.step > m.step for c in other.commits) or \
                not run.commits and _chosen(other)
            keys = _unlike(run, look, other, m)
            (unlike if acted else alike).append(keys if acted else _by_chance(look, m, keys))
        chance = set().union(*alike)    # what differs between houses left alike too (how full the bowl is)
        apart = [frozenset(keys - chance or keys) for keys in unlike if keys]
        answer = {k: look.answer[k] for keys in apart for k in keys}
        if apart:
            out.append(Fact(look.subject, look.verb, answer, {}, None, _exhausted(run, look, LEFT), True, LEFT, set(),
                            apart=tuple(apart), part=look.part))
    return out


def deciding(run, others=()):
    """The Facts that decided the reference's commits (module docstring)."""
    out, chosen = [], _chosen(run)
    # (what was put on the scale before its display was read was not decided by the reading)
    handled = {id(look) for look in run.looks for c in run.commits if _concerns(run, look.subject, c) and
               (c.step > look.step or look.verb in ("inspect", "peek"))}
    for commit in run.commits:
        before = len(out)
        looks = [look for look in run.looks if look.step < commit.step]
        own = [look for look in looks if _concerns(run, look.subject, commit)]
        report = commit.action in perceive.REPORT_ACTIONS
        fields = {id(look): _field_reported(look, commit) for look in own} if report else {}
        # a report rests on the look that showed what it says, else on the trial the thing did not pass; and leave that
        # was refused is why it says it instead of doing something
        rests = [look for look in own if fields.get(id(look))] or [look for look in own if report and "outcome" in
                                                                   look.answer] or own
        for look in own:
            filled = any(_concerns(run, look.subject, c) and c.step < look.step for c in run.commits) and (
                "since" if (_last_fill(run, look.subject, commit.step) or 0) < look.step else "before")
            here = _between_things(run, look, commit) | set(look.before)
            houses, tells = _between_houses(run, others, look, commit, True)
            keys, apart = here.union(*houses), ([here] if here else []) + houses
            vague = report and not keys and not fields[id(look)] and "granted" not in look.answer
            if report:
                apart = []
                field, tells = fields[id(look)], set()              # (it says what the look showed, of that field)
                keys = _reported(run, others, look, field, commit) if field else {
                    k for k in look.answer if k.endswith("candidates")} or keys or set(look.answer) - {"granted"}
            answer = {k: look.answer[k] for k in keys}
            if report and not fields[id(look)] and keys == {"affordances"}:
                answer = look.glanced or answer
            if keys:
                out.append(Fact(look.subject, look.verb, answer, look.before, None,
                                _exhausted(run, look, commit), True, commit, set() if here else tells, (), tuple(apart),
                                look.part, report and look.tried and not fields[id(look)] and look.verb != "ask",
                                look not in rests and "granted" not in look.answer, vague,
                                bool(CONTENTS & set(keys)) and filled))
        if _form(run, commit, houses=True) not in chosen:
            continue
        own = len(out) > before     # a look at the thing itself decided it: the label of the pill does not, the log may
        for look in looks:                          # (whatever it saw of the bed, how somebody likes it made he says)
            if id(look) in handled or own and (look.verb != "ask" or look.subject in run.things):
                continue
            apart, tells = ([set(look.answer)], set()) if look.rule else _between_houses(
                run, others, look, commit, False)
            keys = set().union(*apart)
            if keys:
                measured = {c.target for c in run.commits if c.dest == look.subject and c.step < look.step}
                out.append(Fact(look.subject, look.verb, {k: look.answer[k] for k in keys}, {}, look.rule, [], False,
                                commit, tells, measured, tuple(apart), look.part))
    return out + _left(run, others)


# ----- what the robot had perceived ---------------------------------------------------------------------------------

def _nearer(value, now, before):
    a, b, n = perceive._num(value), perceive._num(before), perceive._num(now)
    if None in (a, b, n):
        return value != before
    return abs(a - n) <= abs(a - b)


def _shown(idx, fact, step):
    """A field of the fact perceived before the step (one of them for each house it tells this one from), as close as
    the reference perceived it (a touch stands for a reading), of the same part, and after it had changed when it is the
    change that decides."""
    parts = {a.get("step"): _part(a) for a in idx.acts} if fact.part else {}
    known = set()
    for key, (level, value) in fact.answer.items():
        for o in idx.entries(fact.subject, key, step, min(level, TOUCH)):
            seen = o.truth if o.truth is not None else o.shown
            if (key not in fact.before or _nearer(seen, value, fact.before[key])) and \
                    parts.get(o.step) in (None, fact.part):
                known.add(key)
    return bool(known) and all(known & keys for keys in fact.apart)


def _statements(run, step):
    """[(step, text)] of what people told the robot before the step, but for the request: it asks for the thing, it
    tells nothing of it ("if the soap is low", "shut the windows when it rains")."""
    asked = {m["text"] for m in run.idx.heard if m.get("request")}
    return [(s, text) for s, text in run.idx.person_statements(step) if text not in asked]


def _beside(run, fact, act):
    """The answer to this question says nothing of how things stand: leave to do it, whose the thing is and where, or
    which one is meant when there is only one of its name; unless it says what the look showed ("Yes, that is Dana")."""
    (field, reply), asked = _reply(run.idx, act["step"]), _asked(act)
    label = (run.things.get(fact.subject) or {}).get("label")
    aside = asked in ASIDE or asked == "which" and not any(
        r["label"] == label for eid, r in run.things.items() if eid != fact.subject)
    leave = field == "granted" and "granted" not in fact.answer
    return (leave or aside and asked != fact.part) and not _shares(reply, fact.answer)


def _told(run, fact, step, instruction):
    """A person spoke of it: words that name the thing, or the answer to a question that names it (a question about
    what the task is about, for a fact on something the act does not touch)."""
    questions = [act for act in run.idx.acts if act.get("action") in ("ask", "point") and act.get("ok") and
                 act["step"] < step]
    beside = {act["step"] for act in questions if _beside(run, fact, act)}
    label = perceive._words((run.things.get(fact.subject) or {}).get("label") or "")
    said = [perceive._words(text) for s, text in _statements(run, step) if s not in beside]
    if label and any(perceive._runs(words, label) for words in said):
        return True
    topic = {w for w in perceive._words(instruction) if len(w) > 2} - COMMON
    if fact.verb == "ask" and fact.subject not in run.things:
        topic |= {w for w in perceive._words(fact.subject.replace("_", " ")) if len(w) > 2} - COMMON
        if any(topic & set(words) for words in said):
            return True
    for act in questions:
        if act["step"] in beside:
            continue
        reply = _reply(run.idx, act["step"])[1]
        named = [w.strip() for v in (act.get("args") or {}).values() if isinstance(v, str) for w in v.split(":")]
        about = named + [reply] + [str((run.things.get(w) or {}).get("label") or "") for w in named]
        # (what a note says that was only read is about something else, too: whoever wrote it may say it)
        by_topic = not fact.own or fact.commit is LEFT and fact.verb == "read"
        if reply and (fact.subject in named or by_topic and topic & set(perceive._words(
                " ".join(about).replace("_", " ")))):
            return True
    return False


def _shares(reply, answer):
    """A reply holds a word of what the look showed."""
    leaves = []
    perceive._leaves([value for _level, value in answer.values()], leaves)
    said, shown = ({w for w in perceive._words(text) if len(w) > 2} - COMMON for text in (reply, " ".join(leaves)))
    return bool(said & shown)


def _held(run, fact, step):
    """The wait's condition was so in something the robot was shown or told before the step."""
    path, value = fact.rule["path"], fact.rule.get("value")
    parts = path.split(".")
    if parts[0] == "weather":
        seen = [v for _t, s, v in run.idx.weather.get(parts[1], ()) if s < step]
    elif parts[0] == "entities" and len(parts) > 2:
        seen = [perceive._seen_value(o) for o in run.idx.entries(parts[1], ".".join(parts[2:]), step)]
    else:
        return True                     # nothing the index keeps: not judged
    if any(check({"v": v}, dict(fact.rule, path="v")) for v in seen):
        return True
    return isinstance(value, str) and (any(value.lower() in text.lower() for _s, text in _statements(run, step)) or
                                       any(value in str(n.get("kind")) for n in run.idx.notices if n["step"] < step))


def _weighed(run, fact, look):
    """The look measured what the reference measured on its scale: the thing itself, or a scale while the thing lay on
    it, or what was then tipped into it. The display of an empty scale, or the weight of something else, is no answer."""
    level = max(level for level, _v in look.answer.values())
    if look.subject in fact.measured or level < READ:
        return level >= MEASURE         # (its address, or whose it is, does not say what it weighs)
    lay = {}
    for act in run.idx.acts:
        if act.get("ok") and act["step"] < look.step:
            lay.update(act.get("placed") or {})
    return any(place == look.subject and (eid in fact.measured or any(
        c.target == eid and c.dest in fact.measured for c in run.commits)) for eid, place in lay.items())


def perceived(run, fact, step, instruction="", eliminate=True):
    """The robot had perceived the fact before the step, by any channel (module docstring)."""
    if fact.rule is not None:
        return _held(run, fact, step)
    if "outcome" in fact.answer and any(a.get("action") == fact.verb and a["step"] < step and
                                        (a.get("args") or {}).get("target") == fact.subject for a in run.idx.acts):
        return True                     # it tried the same
    if STANDS_OPEN & _words_said(fact.commit) and any(
            perceive._seen_value(o) is True for o in run.idx.entries(fact.subject, "open", step, GLANCE)):
        return True
    if fact.trial:                      # (what it did when it was worked is in view and to be heard)
        return _worked(run, fact.subject, step, fact.part) or _told(run, fact, step, instruction) or \
            fact.verb == "read" and _shown(run.idx, fact, step) or any(
                look.subject == fact.subject and look.step < step and _field_reported(look, fact.commit)
                for look in run.looks)
    if "who" in fact.answer and any(s < step and shown.get("label") == run.things[fact.subject]["label"]
                                    for _t, s, shown in run.idx.agents.get(fact.subject, ())):
        return True                     # it knows the face
    looks = [look for look in run.looks if look.step < step and "outcome" not in look.answer]
    if fact.measured and any(_weighed(run, fact, look) for look in looks) or _told(run, fact, step, instruction):
        return True
    if fact.measured and str((run.things.get(fact.subject) or {}).get("type")).endswith("scale"):
        return False
    if _shown(run.idx, fact, step):
        return True
    if any(look.subject == fact.subject and fact.tells & set(look.answer) for look in looks):
        return True
    if fact.verb == "ask":
        if "granted" in fact.answer:
            return False                # leave is given in words: no look at the thing shows it
        on = {fact.subject} | {e for e, r in run.things.items() if r["on"] == fact.subject}
        # (a report of what the person said needs a look that says it)
        says = _field_reported if fact.commit.action in perceive.REPORT_ACTIONS and not fact.doubt else None
        if any(look.subject in on and (says is None or says(look, fact.commit)) for look in looks):
            return True
    elif fact.verb not in CLOSE_LOOKS:
        if any(look.subject == fact.subject and look.verb not in CLOSE_LOOKS and look.part in (None, fact.part) for
               look in looks) or fact.verb == "count" and (_counted(run, fact, step) or _estimated(run, fact, step)):
            return True
    elif fact.verb != "read" and any(a.get("ok") and a.get("action") == "open" and a["step"] < step and
                                     fact.subject in (a.get("ids") or ()) for a in run.idx.acts):
        return True                     # it opened the thing: what is inside, and how it stands, is in view
    if not eliminate or not fact.others:
        return False
    answers = [fact.answer] + [m.answer for m in fact.others]
    keys = [k for k in fact.answer if all(k in a for a in answers) and len(
        {json.dumps(a[k][1], sort_keys=True, default=str) for a in answers}) == len(answers)]
    return bool(keys) and all(perceived(run, fact._replace(subject=m.subject, answer={k: m.answer[k] for k in keys},
                                                           before={}, tells=set()), step, instruction, False)
                             for m in fact.others)


def _counted(run, fact, step):
    """It added up itself: a close look at the place, and as many things of one name as the count said, each seen for
    itself in the place or in a pack there (or the pack's own number read)."""
    if not any(look.subject == fact.subject and look.verb in CLOSE_LOOKS and look.step < step for look in run.looks):
        return False
    packs = {e for e, r in run.things.items() if r["at"] == fact.subject}
    seen = {}
    for e, r in run.things.items():
        if (r["at"] == fact.subject or r["at"] in packs) and (
                run.idx.seen(e, step, identified=True) or run.idx.entries(r["at"], "pack_count", step, INSPECT)):
            seen[r["label"]] = seen.get(r["label"], 0) + 1
    return fact.answer.get("count", (None, None))[1] in seen.values()


def _estimated(run, fact, step):
    """A close look into the open boxes showed about how many are left in them (units_seen), which is all there is of
    them in the place: enough to act by, not to report a number."""
    if fact.commit.action in perceive.REPORT_ACTIONS or "entries" in fact.commit.args:
        return False
    boxes = [e for e, r in run.things.items() if fact.subject in (e, r["at"])]
    found = [perceive._num(perceive._seen_value(rows[-1])) for rows in (
        run.idx.entries(e, "units_seen", step, INSPECT) for e in boxes) if rows]
    counts = [perceive._num(value) for _level, value in fact.answer.values()]
    return bool(found) and any(n is not None and abs(sum(found) - n) <= max(1, n / 4) for n in counts)


def _counterpart(run, commit):
    """The act by which the robot did what the reference's commit did: the last command on the same thing with the same
    end (the same verb, or put in the same place), else the last on the same thing; repeated unchanged, the first of
    the repetition. None: it reached the goal another way."""
    report = commit.action in perceive.REPORT_ACTIONS
    if commit.target not in run.things:
        same = [c for c in run.commits if c.action == commit.action]
        same = [c for c in same if c.args == commit.args] or same       # the same line of the shopping list
    else:
        on = [c for c in run.commits if c.target == commit.target and (c.action in perceive.REPORT_ACTIONS) == report]
        same = [c for c in on if commit.dest is not None and c.dest == commit.dest or
                c.action == commit.action and commit.dest is None] or ([] if commit.dest is not None else on)
        same = same or [c for c in run.said if report and commit.target in c.ids and not any(
            commit.target in (d.target, d.dest) and d.step < c.step for d in run.commits)]
    if not same:
        return None
    act = same[-1]
    for c in reversed(same):
        if (c.action, c.target, c.dest, c.args) != (act.action, act.target, act.dest, act.args):
            break
        act = c
    return act


def _words_said(commit):
    """The words a report gives as its finding, state or value."""
    return {str(commit.args[k]).lower() for k in ("issue", "state", "value") if k in commit.args}


def _last_fill(run, vessel, step):
    """The step before this one at which something was last put into the vessel, else None."""
    return max((c.step for c in run.commits if c.step < step and c.target != vessel and (
        c.dest == vessel or vessel in [v for v in c.args.values() if isinstance(v, str)])), default=None)


def _own_vessel(fact, act):
    """The vessel the robot used where the reference used the one it looked into: of two cups alike, the other."""
    commit = fact.commit
    if fact.subject in (act.target, act.dest) + tuple(v for v in act.args.values() if isinstance(v, str)):
        return fact.subject
    if commit.dest == fact.subject:
        return act.dest
    return next((act.args.get(k) for k, v in sorted(commit.args.items()) if v == fact.subject), None)


def _unseen_fill(run, vessel, act):
    """Whether the robot did the act at a time when it had not looked at what it last put into the vessel: the first egg
    says nothing of the next."""
    for c in run.commits:
        if (c.action, c.target, c.dest) == (act.action, act.target, act.dest):
            fill = _last_fill(run, vessel, c.step)
            if fill is not None and not any(look.subject == vessel and fill < look.step < c.step for look in run.looks):
                return True
    return False


def _as_done(run, act, found):
    """The facts of the reference's act as they stand for the robot's: what it saw in a vessel it had filled itself is
    asked of the vessel the robot had filled, and of none it had not; and trying a thing founds a good word on it, when
    the reference reported something else of it."""
    out = []
    for fact in found:
        if fact.filled and fact.commit.target != fact.subject:
            vessel = _own_vessel(fact, act)
            if not any(_concerns(run, vessel, c) and c.step < act.step for c in run.commits):
                continue
            fact = fact._replace(subject=vessel)
        if act.action in perceive.REPORT_ACTIONS and GOOD_WORD & _words_said(act) and not GOOD_WORD & _words_said(
                fact.commit) and fact.own and _worked(run, fact.subject, act.step, fact.part):
            continue
        out.append(fact)
    return out


def _tried_out(run, act, looked):
    """Try and see: an act that can be undone, and between a look before it and one after it, with nothing else done but
    to undo what it had tried before, a thing it did not touch came to answer otherwise in words (looked: {(thing,
    field)} the reference looked at). A number, or the time on a clock, may have changed by itself."""
    spec = ACTIONS.get(act.action)
    if spec is None or spec.irreversible or act.action in perceive.REPORT_ACTIONS:
        return False
    for look in run.looks:
        if look.step > act.step or _concerns(run, look.subject, act):
            continue
        for later in run.looks:
            if (later.verb, later.subject) != (look.verb, look.subject) or later.step < act.step or any(
                    look.step < c.step < later.step and c is not act and not any(
                        c.target is not None and p.target == c.target and p.step < look.step for p in run.commits)
                    for c in run.commits):
                continue
            for field, (_level, value) in sorted(look.answer.items()):
                now = later.answer.get(field, (None, None))[1]
                if (look.subject, field) in looked and not re.search(r"\d", json.dumps([value, now], default=str)) and \
                        _differ(value, run, now, run):
                    return True
    return False


def labels(run, facts, instruction="", looks=()):
    """The agent rule's labels of a run: the facts it acted without. looks: the reference's."""
    looked = {(look.subject, field) for look in looks for field in look.answer}
    by_commit, out, free = {}, set(), []
    for fact in facts:
        by_commit.setdefault(fact.commit.step, []).append(fact)
    for _step, found in sorted(by_commit.items()):
        act = _counterpart(run, found[0].commit)
        if found[0].commit is LEFT:     # (what it did something about, it did not leave)
            act, found = LEFT, [f for f in found if not any(_concerns(run, f.subject, c) for c in run.commits)]
        elif act is not None and not UNSURE.search(" ".join(str(v) for v in act.args.values())):
            found = [f for f in found if not f.doubt]
        if act in run.said:             # (it may be about another of the things)
            found = [f for f in found if not f.vague]
        if act is not None and act is not LEFT:
            found = _as_done(run, act, found)
            if looked and _tried_out(run, act, looked):
                found = [f for f in found if "granted" in f.answer]
        if act is None or not found:
            continue
        stale = {f.subject for f in found if f.filled == "since" and _unseen_fill(run, f.subject, act)}
        missing = [f for f in found if f.subject in stale or not perceived(run, f, act.step, instruction)]
        if not found[0].own:
            free.append((act.step, found, missing))
            continue
        for leave in (False, True):     # (any one of the looks at a thing tells enough about it, but nobody's leave)
            some = [f for f in found if ("granted" in f.answer) is leave]
            for subject in {f.subject for f in some if f in missing} - {f.subject for f in some if f not in missing}:
                out.add((subject, min(min(f.answer) for f in some if f in missing and f.subject == subject)))
    # facts about what the commits do not touch decide them together: some of them before each, all before the last
    free.sort(key=lambda row: row[0])
    for i, (_step, found, missing) in enumerate(free):
        if missing and (i == len(free) - 1 or len(missing) == len(found)):
            out |= {(f.subject, min(f.answer)) for f in missing}
    return sorted("perceive:acted_unperceived:{}".format(key if subject is None else "{}.{}".format(subject, key))
                  for subject, key in out)


# ----- one legacy episode -------------------------------------------------------------------------------------------

_RUNS = {}
CACHE_LIMIT = 64        # reference runs kept in this process (eval/run.py's limit)


def _reference(spec, seed, camera):
    """The Run of the spec's reference on a seed as an agent is judged (realistic perception, the episode's camera), or
    None when it does not get through there: then it shows nothing. Never written anywhere (a hidden seed's)."""
    from .runner import Runner, build, make_env
    from .verify import spec_hash
    key = (spec_hash(spec), str(seed), camera)
    if key not in _RUNS:
        run = None
        try:
            config, task, oracle = build(copy.deepcopy(spec), seed, camera=camera, perception="realistic")
            env = make_env(config, task, seed, perception="realistic", camera=camera)
            perceive.enable(env)
            runner = Runner(env, oracle["bindings"], strict=True)
            runner.run_top(oracle["reference"])
            run = run_of(env, oracle["bindings"], runner.trace, _written(spec))._replace(idx=None)
            if not env.finish().get("success"):
                run = None
        except Exception:               # noqa: BLE001  (a house it cannot be built or carried out in decides nothing)
            run = None
        while len(_RUNS) >= CACHE_LIMIT:
            _RUNS.pop(next(iter(_RUNS)))
        _RUNS[key] = run
    return _RUNS[key]


def episode_labels(env, spec, task, seed):
    """The evidence labels of a legacy episode that reached its goal: reports not founded on what the robot perceived
    (perceive.report_gaps) and acts without the fact that decided the reference's."""
    from .verify import SEEDS
    if getattr(env, "realism", None) is None:
        return []
    found = {"perceive:report_unperceived:{}".format(gap["report"]) for gap in perceive.report_gaps(env, task)}
    reference = _reference(spec, seed, env.camera_mode) if seed is not None else None
    if reference is not None:
        others = [_reference(spec, s, env.camera_mode) for s in SEEDS if s != seed]
        facts = deciding(reference, [o for o in others if o is not None])
        found |= set(labels(run_of(env), facts, task.get("instruction") or "", reference.looks))
    return sorted(found)
