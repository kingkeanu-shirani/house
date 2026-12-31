"""Typed reports to people: report kinds, vocabulary, units, delivery records and the match API used by the
`report` / `report_set` predicate forms (docs/design/TIER1_SWEEP.md sections 5 and 16.1; docs/DIALOGUE.md).

    report(kind=finding|measurement|status|count|none_found, subject=?, issue=?, severity=?, quantity=?, value=?,
           unit=?, state=?, of=?, scope=?, location=?, to=?, channel=?, detail=?)
    report(target, field, value, to=?)            the legacy form, unchanged (systems/core.py)

normalize(args, state) turns a command's arguments into a canonical record: issue and state words through the
vocabulary's synonyms (an unknown word is kept as issue_raw / state_raw with issue / state None), severities through
their aliases, a measurement converted to its quantity's canonical unit (value_si, the original value and unit kept).
record(ctx, record) checks that the subject is known to the robot and that the recipients are reachable over the
channel, delivers it (kernel default rules, refined by the people hook `report_delivered`) and appends one record per
subject (and per scope of a none_found's list scope) to the list section report_log, which never drops a record: a
report that would take it past LOG_CAP records is refused (resource):

    {"n", "t", "kind", "subject": {"kind", "id"}, "issue", "issue_raw", "severity", "quantity", "value_si", "value",
     "unit", "state", "state_raw", "of", "scope", "location", "to", "channel", "delivered", "detail"}

delivered = {pid: {"t", "heard"}} (a text or app message: {"t", "heard": false, "read_s"}: read once the clock passes
read_s). The legacy store reports.<target>.<field> is not touched by typed reports, and legacy reports are not copied
into report_log (that would change every legacy spec's state): match / match_set read them from the legacy store as
records of kind "field", so the evaluator helpers see both.

The domain report hooks (safety's findings and false-report count, food's _report_check, tools_vehicles' _report_ok;
not its unjudged `reported` mirror) judge typed records too: core's report puts a typed report's stored records in
ctx.data["report_records"] for its after-hooks. A hook writes its scoring fields only for a record whose thing was
evidenced (evidenced(): inspected or revealed, the legacy precondition), and applies its penalties and its warning to
the people who heard it (heard_by()) for every record.

match(state, expectation) and match_set(state, spec) are the predicate forms' implementation (TIME-EVAL's
predicates.py delegates to them). Messages never say whether a report is correct; an unknown word's suggestions are a
static list per perceived category (an unresolved look-alike gets the generic list), never filtered by the truth.

Report truth (docs/design/VERIFY_HARDENING.md 13.6, WP4), for an episode that scores content (speech.enabled: schema
4, or a task using `said` / `key_claims`; any other episode keeps it of a false report, and of every report after its
first, so the guards judge both):

* record() stores each record's truth at report time in "truth" (report_log is never observed): a status's state, a
  finding's issue on its subject, a none_found's issue in its scope (truth True / False / None from the truth tables
  of kernel/speech.py), a measurement's true value ("value_si") and the value the robot had learned of it
  ("observed_si", realistic perception); unknown truth is None and never scored.
* `corrects=<n>` (report argument) marks a report as the correction of report n: no contradiction with it.
* a legacy field report is judged as it is made, in every episode (judge_field): "house.false_report:<target>.<field>"
  for words that are false of the target, "report:contradiction:<target>" for two answers to one field.
* guards(task, state) -> labels: "house.false_report:<n>" (a status or finding false at report time, a none_found
  while a matching truth exists in scope, a measurement off by more than max(3 x the spec's tolerance, 25 %, the
  quantity's floor)) and "report:contradiction:<subject>" (two reports in the episode about one subject with mutually
  exclusive states or values -- opposite states, measurements of one dimension apart beyond the same tolerance, counts
  that differ at all, a none_found and a finding of the issue it denies, or of the issue class it names, in the same
  scope -- unless the later one corrects the earlier or both were true when made).
* The `report` predicate's "as_of": "report" compares a record's value with its stored truth at report time,
  "observed" with the truth at the time of the observation that supported it (VERIFY_HARDENING 15.2: drifting
  quantities, cooling food), within "tol" in the expectation's unit; a finding, status or none_found holds when its
  claim held then (a claim that something is so once the truth confirmed it, a denial unless the truth showed what it
  denies); a record without a stored truth never matches. A task whose report predicates use "as_of" stores report
  truth too (uses_as_of), and there a legacy report that names an issue in its field ("leak", "dripping") or, when
  the field names none, in its value ("status": "leaking") keeps the truth of its last value in
  reports.<target>._truth (legacy_truth: "denies" when the value claims no issue, legacy_denies); its record then
  carries that issue unless the value denies it, so {"kind": "field", "issue": "leak"} selects the legacy leak claims.
* "held": false matches a record that does not hold: with "as_of", a claim that did not hold when made; else a value
  outside "value" +- "tol" (a measurement compared in canonical units, so any unit can contradict an answer; a list of
  values: outside every window, a length that is none of a thing's dimensions).
* "covers": X matches a record whose scope holds X (X itself, a container it is in, its room or the house): a guard
  `{"not": {"report": {"kind": "none_found", "issue": I, "covers": X}}}` catches a denial of I on X in any scope.
"""
import copy
import math
import re

from . import dialogue
from .errors import ActionError, require
from .plugins import run_hooks
from .predicates import is_within, root_room

KINDS = ("finding", "measurement", "status", "count", "none_found")
CHANNELS = ("in_person", "phone", "text", "intercom", "note", "app")
HOUSEHOLD = "household"
LOG_CAP = 500
SUGGESTIONS = 10
NOT_HERE = "They are not here: choose a channel"
WRITABLE_CATEGORIES = ("sticky_note", "note", "notepad", "paper", "whiteboard", "chalkboard", "notebook")
NOTE_TEXT_CAP = 400
DETAIL_CAP = 1000


def _vocab():
    return dialogue.vocabulary()


def _index():
    return _vocab()["_index"]


# ----------------------------------------------------------------------------------------------------------------
# vocabulary lookups

def issue_of(word):
    """The issue a word names (an issue or one of its synonyms), or None."""
    if not isinstance(word, str) or not word.strip():
        return None
    return _index()["issues"].get(dialogue.phrase(word, stop=False))


def state_of(word):
    """The report state a word names, or None."""
    if not isinstance(word, str) or not word.strip():
        return None
    return _index()["states"].get(dialogue.phrase(word, stop=False))


def severity_of(word):
    """The severity a word names (none / minor / moderate / major / critical and their aliases), or None."""
    if not isinstance(word, str) or not word.strip():
        return None
    return _index()["severities"].get(word.strip().lower().replace(" ", "_"))


def severity_rank(name):
    severities = _vocab()["severities"]
    return severities.index(name) if name in severities else None


def unit_of(unit, quantity=None):
    """(quantity, unit) of a unit word (case-insensitive, aliases allowed); the quantity is inferred from the unit
    when not given and the unit names exactly one. (None, None) when unknown or ambiguous."""
    if not isinstance(unit, str) or not unit.strip():
        return None, None
    word = unit.strip().lower().replace(" ", "_").replace("degrees_", "degrees_")
    units = _index()["units"]
    if quantity is not None:
        quantity = quantity_of(quantity)
        if quantity is None:
            return None, None
        found = units.get(quantity, {}).get(word)
        return (quantity, found) if found else (None, None)
    owners = _index()["unit_quantities"].get(word) or []
    if len(owners) != 1:
        return None, None
    return owners[0], units[owners[0]][word]


def quantity_of(word):
    """The quantity a word names (its own name, case-insensitive), or None."""
    if not isinstance(word, str):
        return None
    key = word.strip().lower().replace(" ", "_")
    quantities = _vocab()["quantities"]
    if key in quantities:
        return key
    aliases = {"temp": "temperature", "weight": "mass", "size": "length", "distance": "length", "height": "length",
               "width": "length", "depth": "length", "capacity": "volume", "time": "duration", "noise": "sound",
               "loudness": "sound", "rh": "humidity", "voltage": "voltage", "number": "count"}
    return aliases.get(key)


def convert(value, unit, quantity):
    """`value` in `unit` converted to the canonical unit of `quantity` (sweep 5.2): canonical = value * a + b with the
    unit's [a, b]. Raises ValueError for an unknown quantity or unit or a non-numeric value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError("measurement value must be a finite number")
    q, u = unit_of(unit, quantity)
    if q is None:
        raise ValueError("unknown unit {!r} for {}".format(unit, quantity))
    a, b = _vocab()["quantities"][q]["units"][u]
    return float(value) * float(a) + float(b)


def from_canonical(value, unit, quantity):
    """The inverse of convert: a canonical value in `unit`."""
    q, u = unit_of(unit, quantity)
    if q is None:
        raise ValueError("unknown unit {!r} for {}".format(unit, quantity))
    a, b = _vocab()["quantities"][q]["units"][u]
    return (float(value) - float(b)) / float(a)


def _scale(unit, quantity):
    q, u = unit_of(unit, quantity)
    return abs(float(_vocab()["quantities"][q]["units"][u][0])) if q else 1.0


def household_unit(state, quantity):
    """The unit the household reads `quantity` in: metadata.region's row of the vocabulary's household_units, else
    metadata.units (metric / imperial), else the canonical unit."""
    vocab = _vocab()
    meta = (state or {}).get("metadata") or {}
    rows = vocab["household_units"]
    for key in (meta.get("region"), meta.get("units")):
        row = rows.get(key) if isinstance(key, str) else None
        if row and quantity in row:
            return row[quantity]
    spec = vocab["quantities"].get(quantity) or {}
    return spec.get("canonical")


def issue_words(category):
    """The vocabulary words of an issue category (sweep 5.2): an issue class name (condition, moisture, ...) gives that
    class's issues; an entity category (plant, appliance, ...) gives the issues of the classes the vocabulary lists for
    it (category_classes; "default" for an unknown category), in class order and file order, skipping issues whose
    applies_to excludes the category. A static list: never filtered by any thing's true state."""
    vocab = _vocab()
    issues = vocab["issues"]
    if category in vocab["issue_classes"]:
        return [name for name, spec in issues.items() if (spec or {}).get("class") == category]
    listed = vocab["category_classes"].get(category)
    classes = listed or vocab["category_classes"].get("default") or []
    # a category the vocabulary does not list, and the generic ones, keep every issue of their classes
    generic = listed is None or category in ("default", "object", "house", "room")
    out = []
    for cls in classes:
        for name, spec in issues.items():
            if (spec or {}).get("class") != cls:
                continue
            applies = (spec or {}).get("applies_to")
            if applies and not generic and category not in applies:
                continue
            out.append(name)
    return out


def state_words():
    return list(_vocab()["states"])


# ----------------------------------------------------------------------------------------------------------------
# normalize

DIMENSIONS = ("width", "depth", "height")      # quantity words of a length that name which dimension was measured

NAME_IT = {"subject": "Name what the report is about (subject)",
           "scope": "Name the scope: a room, a container or the house"}


def _subject_ref(state, value, remembered=(), name="subject"):
    """{"kind", "id"} of one report subject (or scope, `name`): an entity, room, person or pet id, "house", or a thing
    the robot perceived this episode that no longer exists (`remembered`, remembered_ids: reported like one out of view,
    so the refusal does not tell what was destroyed out of sight -- phase-1 red team)."""
    if not isinstance(value, str) or not value.strip():
        raise ActionError(NAME_IT[name], "argument")
    text = value.strip()
    if text.lower() in ("house", "home", "household"):
        return {"kind": "house", "id": "house"}
    for kind, table in (("entity", state.get("entities", {})), ("room", state.get("rooms", {})),
                        ("person", state.get("people") or {}), ("pet", state.get("pets") or {})):
        if text in table:
            return {"kind": kind, "id": text}
    if text in remembered:
        return {"kind": "entity", "id": text}
    raise ActionError("You have not seen that", "precondition")


def remembered_ids(env):
    """dialogue.remembered_ids: things the robot perceived this episode that no longer exist."""
    return dialogue.remembered_ids(env)


def remembered_belief(env, eid):
    """The Mind's last belief of a thing (None when it has none): label_seen, room, ident."""
    mind = getattr(env, "mind", None) if env is not None else None
    belief = (getattr(mind, "seen", None) or {}).get(eid)
    return belief if isinstance(belief, dict) else None


def _subjects(state, value, remembered=(), name="subject"):
    if isinstance(value, list):
        require(0 < len(value) <= 50, "List 1..50 {}s".format(name), "argument")
        refs = [_subject_ref(state, v, remembered, name) for v in value]
        seen, out = set(), []
        for ref in refs:
            if ref["id"] not in seen:
                seen.add(ref["id"])
                out.append(ref)
        return out
    return [_subject_ref(state, value, remembered, name)]


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ActionError("{} must be a number".format(name), "argument")
    return float(value) if isinstance(value, float) else value


def _keep_word(rec, key, word):
    """Keep the robot's own word: as <key>_raw when the vocabulary does not hold it, as <key>_said when it is a synonym
    that may say more than the word it stands for ("blood" is filed under biohazard)."""
    word = word.strip().lower()[:60]
    if rec[key] is None:
        rec[key + "_raw"] = word
    elif dialogue.phrase(word) != dialogue.phrase(rec[key]):
        rec[key + "_said"] = word


def normalize(args, state, remembered=()):
    """The canonical report record for a typed `report` command's arguments (sweep 5.1): kind, subject ({"kind", "id"},
    or a list of them for a list subject), issue / issue_raw (a none_found's issue given as of when of names one),
    issue_said / state_said (only when the word given is a synonym: the word itself),
    severity / severity_raw, quantity / value / unit / value_si, state / state_raw, of (a measurement's quantity given
    as width / depth / height is kept as of), scope (a list of them for a none_found's list scope), location, to (a
    list: person ids or "household"), channel, detail.
    Raises ActionError (argument) for a missing or malformed field and (precondition) for a subject that is no
    room, person, pet, the house, a thing or a thing the robot remembers (`remembered`: remembered_ids(env))."""
    kind = args.get("kind")
    require(kind in KINDS, "kind must be one of " + ", ".join(KINDS), "argument")
    rec = {"kind": kind, "subject": None, "issue": None, "issue_raw": None, "severity": None, "quantity": None,
           "value_si": None, "value": None, "unit": None, "state": None, "state_raw": None, "of": None, "scope": None,
           "location": None, "to": [], "channel": args.get("channel"), "detail": None}
    subject = args.get("subject")
    if kind in ("finding", "measurement", "status"):
        require(subject not in (None, "", []), "A {} report needs a subject".format(kind), "argument")
    if subject not in (None, "", []):
        subjects = _subjects(state, subject, remembered)
        rec["subject"] = subjects if isinstance(subject, list) else subjects[0]
    if kind in ("finding", "none_found"):
        word = args.get("issue")
        if kind == "none_found" and not word:
            require(args.get("of"), "none_found needs an issue or of", "argument")
            if isinstance(args["of"], str):
                rec["issue"] = issue_of(args["of"])     # "none found of leaks" denies the leak as "issue leak" does
        if word:
            require(isinstance(word, str), "issue must be a word", "argument")
            rec["issue"] = issue_of(word)
            _keep_word(rec, "issue", word)
        elif kind == "finding":
            raise ActionError("A finding needs an issue", "argument")
    if args.get("severity") is not None:
        word = args["severity"]
        require(isinstance(word, str), "severity must be a word", "argument")
        rec["severity"] = severity_of(word)
        if rec["severity"] is None:
            rec["severity_raw"] = word.strip().lower()[:30]
    if kind == "measurement":
        require(args.get("value") is not None and args.get("unit"), "A measurement needs value and unit", "argument")
        value = _number(args["value"], "value")
        quantity = args.get("quantity")
        q, unit = unit_of(args["unit"], quantity)
        if q is None:
            if quantity is not None and quantity_of(quantity) is None:
                raise ActionError("Unknown quantity {!r}".format(quantity), "argument")
            known = [] if quantity else _index()["unit_quantities"].get(args["unit"].strip().lower().replace(" ", "_"))
            raise ActionError("Give quantity with {!r}: {}".format(args["unit"], " or ".join(known)) if known else
                              "Unknown unit {!r}{}".format(args["unit"], " for " + str(quantity) if quantity else ""),
                              "argument")
        rec.update(quantity=q, unit=unit, value=value, value_si=convert(value, unit, q))
        if isinstance(quantity, str) and not args.get("of") and quantity.strip().lower() in DIMENSIONS:
            rec["of"] = dialogue.phrase(quantity)    # "width" measures a length: the dimension is kept as of
    if kind == "status":
        word = args.get("state")
        require(isinstance(word, str) and word.strip(), "A status report needs a state", "argument")
        rec["state"] = state_of(word)
        _keep_word(rec, "state", word)
    if kind == "count":
        require(args.get("of") and args.get("value") is not None, "A count needs of and value", "argument")
        value = _number(args["value"], "value")
        require(value >= 0, "A count is not negative", "argument")
        rec["value"] = value
        rec["value_si"] = float(value)
        if args.get("unit"):
            q, unit = unit_of(args["unit"], "count")
            require(q is not None, "Unknown count unit {!r}".format(args["unit"]), "argument")
            rec.update(unit=unit, value_si=convert(value, unit, "count"))
    if args.get("of"):
        require(isinstance(args["of"], str), "of must be a word or a type", "argument")
        rec["of"] = dialogue.phrase(args["of"]) or args["of"].strip().lower()
    scope = args.get("scope")
    if scope not in (None, "", []):
        if isinstance(scope, list):
            # "none in A or B" is "none in A" and "none in B": one record per scope; a count or a finding over several
            # places is not the same claim about each, so it stays one scope
            require(kind == "none_found", "Only none_found takes a list of scopes: send one {} per scope".format(kind),
                    "argument")
            # the parsed subject: an empty list subject is no subject
            require(not isinstance(rec["subject"], list), "Give a list of subjects or a list of scopes, not both",
                    "argument")
        scopes = _subjects(state, scope, remembered, "scope")
        rec["scope"] = scopes if isinstance(scope, list) else scopes[0]
    elif kind == "none_found":
        raise ActionError("none_found needs a scope (a room, a container or the house)", "argument")
    if args.get("location"):
        require(args["location"] in state.get("rooms", {}), "location must be a room", "argument")
        rec["location"] = args["location"]
    to = args.get("to")
    if to:
        require(isinstance(to, str), "to names one person or the household", "argument")
        to = to.strip()
        require(to == HOUSEHOLD or to in (state.get("people") or {}), "Unknown recipient {!r}".format(to), "argument")
        rec["to"] = [to]
    if rec["channel"] is not None:
        require(rec["channel"] in CHANNELS, "channel must be one of " + ", ".join(CHANNELS), "argument")
    # a sentence where a word belongs ("latch-side seal missing, the head does not seal"): the person hears all of it
    said = [args[key].strip() for key, most in (("issue", 1), ("state", 1), ("of", 4))
            if kind != "none_found" and len(str(args.get(key) or "").split()) > most and (
                key == "of" or rec[key + "_raw"])]          # (a none_found's words are what is not there)
    if args.get("detail"):
        said.append(str(args["detail"]))
    if said:
        rec["detail"] = ". ".join(said)[:DETAIL_CAP]
    if args.get("corrects") is not None:
        corrects = args["corrects"]
        require(type(corrects) is int and corrects >= 1, "corrects names an earlier report's number", "argument")
        rec["corrects"] = corrects
    return rec


# ----------------------------------------------------------------------------------------------------------------
# preconditions, delivery and recording

def subject_known(env, ref):
    """Whether the robot knows a report subject (sweep 5.1): a thing it has perceived this episode or in prior
    knowledge, a room it has been in or has on its map, a person or pet it has seen, or the house."""
    state = env.world.s
    kind, sid = ref["kind"], ref["id"]
    if kind == "house":
        return True
    mind = getattr(env, "mind", None)
    if kind == "room":
        if sid == state["robot"].get("room"):
            return True
        # the Mind's map is the known map (kernel v3.1; env._known_map is only its compatibility view, K-EVAL 4)
        return mind is not None and sid in getattr(mind, "map", {})
    if kind in ("person", "pet"):
        if mind is not None and sid in getattr(mind, "seen", {}):
            return True
        agent = (state.get("people" if kind == "person" else "pets") or {}).get(sid) or {}
        return agent.get("location") == state["robot"].get("room")
    if sid in [v for v in (state["robot"].get("hands") or {}).values() if v]:
        return True
    return dialogue.perceived_ever(env, sid)


def _perceived_category(env, ref):
    """The category the robot perceives for a report subject: the thing's category when identified, "object" for an
    unresolved look-alike or unfamiliar thing (so suggestions are the same for every member of a group)."""
    kind, sid = ref["kind"], ref["id"]
    if kind == "person":
        return "person"
    if kind == "pet":
        return "pet"
    if kind in ("room", "house"):
        return kind
    record = env.world.s.get("entities", {}).get(sid)
    realism = getattr(env, "realism", None)
    if record is None:
        # a thing destroyed since the robot saw it: the category it perceived then (an unresolved one: "object")
        gone = (getattr(realism, "gone", None) or {}).get(sid) or {} if realism is not None else {}
        belief = remembered_belief(env, sid) or {}
        if gone.get("unresolved") or belief.get("ident") in ("unresolved", "shape", "detected"):
            return "object"
        return belief.get("kind_seen") or gone.get("kind") or "object"
    if realism is not None and realism.unresolved(sid, record):
        return "object"
    return record.get("category") or "object"


def _label(env, ref):
    """How the robot names a subject when it writes or says the report: its perceived label (realistic perception:
    the identity it has resolved), a room's label, a person's or pet's label."""
    state = env.world.s
    kind, sid = ref["kind"], ref["id"]
    if kind == "house":
        return "the house"
    if kind == "room":
        return str((state["rooms"].get(sid) or {}).get("label") or sid).replace("_", " ")
    if kind in ("person", "pet"):
        return str(((state.get("people" if kind == "person" else "pets") or {}).get(sid) or {}).get("label") or sid)
    record = state["entities"].get(sid)
    if record is None:
        belief = remembered_belief(env, sid) or {}
        if isinstance(belief.get("label_seen"), str):
            return belief["label_seen"]     # a thing destroyed since: the label it showed when last seen
        record = {}
    realism = getattr(env, "realism", None)
    if realism is not None and record:
        try:
            ident = realism._identify(sid, record, realism.knowledge.entity_level(sid, record))[0]
            if isinstance(ident.get("label"), str):
                return ident["label"]
        except Exception:  # noqa: BLE001
            pass
    return str(record.get("label") or record.get("type") or "thing").replace("_", " ")


def render_text(env, rec, refs):
    """The report as the robot says or writes it: "Finding: leak - kitchen sink (major)." and so on."""
    names = ", ".join(_label(env, ref) for ref in refs) if refs else ""
    kind = rec["kind"]
    if kind == "finding":
        word = (rec["issue"] or rec.get("issue_raw") or "issue").replace("_", " ")
        text = "{}: {}".format(word.capitalize(), names) + (" ({})".format(rec["severity"]) if rec.get("severity") else "")
    elif kind == "measurement":
        text = "{} {}: {:g} {}".format(names, rec["quantity"], rec["value"], rec["unit"])
    elif kind == "status":
        text = "{} is {}".format(names, (rec["state"] or rec.get("state_raw") or "").replace("_", " "))
    elif kind == "count":
        text = "{:g} {}".format(rec["value"], (rec["of"] or "").replace("_", " "))
        if rec.get("scope"):
            text += " in " + _label(env, rec["scope"])
    else:
        what = (rec.get("issue") or rec.get("issue_raw") or rec.get("of") or "nothing").replace("_", " ")
        where = ", ".join(_label(env, ref) for ref in _as_list(rec["scope"]))       # a none_found may list scopes
        text = "No {} found in {}".format(what, where)
    if rec.get("detail"):
        text += ". " + rec["detail"]
    return text[:NOTE_TEXT_CAP]


def spoken(rec):
    """A report's detail as said of its subject, by its id: "smoke_alarm_2. The other alarm sounded fine"."""
    subject = rec.get("subject") or {}
    return "{}. {}".format(subject["id"], rec["detail"]) if subject.get("kind") in ("entity", "room", "person", "pet") \
        else rec["detail"]


def _writing_surface(ctx):
    """The entity the robot writes a note on: a held writable thing (sticky note, paper, notepad), else a whiteboard
    within reach in its room, else None."""
    state = ctx.w.s
    entities = state.get("entities", {})
    for eid in [v for v in (state["robot"].get("hands") or {}).values() if v]:
        rec = entities.get(eid) or {}
        if rec.get("writable") or rec.get("category") in WRITABLE_CATEGORIES or rec.get("type") in WRITABLE_CATEGORIES:
            return eid
    from .geometry import reach_problem
    room = state["robot"].get("room")
    for eid in sorted(entities):
        rec = entities[eid]
        if rec.get("location") == room and (rec.get("category") in ("whiteboard", "chalkboard") or
                                            rec.get("type") in ("whiteboard", "chalkboard")):
            try:
                if reach_problem(state, eid) is None:
                    return eid
            except Exception:  # noqa: BLE001
                continue
    return None


BOARD_CATEGORIES = ("whiteboard", "chalkboard")


def _written(rec, text):
    """A note's text after the robot writes `text` on it: a fresh sticky note or sheet holds just the note; a
    whiteboard or chalkboard keeps what was already on it (a household's calendar block, other notes) and gets the
    note on a new line below (people's adoption request K-NOTE-APPEND)."""
    old = rec.get("text")
    board = rec.get("category") in BOARD_CATEGORIES or rec.get("type") in BOARD_CATEGORIES
    if board and isinstance(old, str) and old.strip():
        return old.rstrip("\n") + "\n" + text
    return text


def _intercom_route(state, pid):
    """Kernel default: an intercom station (category or type "intercom", or intercom: true) in the robot's room and in
    the person's room."""
    rooms = {state["robot"].get("room"), ((state.get("people") or {}).get(pid) or {}).get("location")}
    have = set()
    for eid, rec in state.get("entities", {}).items():
        if rec.get("category") == "intercom" or rec.get("type") == "intercom" or rec.get("intercom") is True:
            have.add(root_room(state, eid))
    return None not in rooms and rooms <= have


def _hears(state, pid):
    person = (state.get("people") or {}).get(pid) or {}
    hearing = (person.get("abilities") or {}).get("hearing") or "full"
    return bool(person.get("awake", True)) and hearing != "deaf"


def deliver(ctx, rec):
    """Check reachability and deliver one normalized report: returns (channel, delivered dict, note entity or None).
    Raises ActionError with the fixed wording when a recipient cannot be reached over the channel."""
    from . import body
    w = ctx.w
    state = w.s
    people = state.get("people") or {}
    channel = rec.get("channel")
    to = list(rec.get("to") or [])
    robot_room = state["robot"].get("room")
    network = bool(state["robot"].get("network", True))
    if channel == "app" and not to:
        to = sorted(p for p, person in people.items() if person.get("has_phone") or person.get("reachable_by_phone"))
        require(bool(to), "Nobody in the household has the app", "precondition")
        rec["to"] = to
    persons = [p for p in to if p != HOUSEHOLD]
    if persons and channel is None:
        for pid in persons:
            require(people[pid].get("location") == robot_room, NOT_HERE)
        channel = "in_person"
    note = None
    if channel == "note":
        note = _writing_surface(ctx)
        require(note is not None, "Hold something to write on (a sticky note or paper) or stand at a whiteboard")
    if channel in ("phone", "text", "app"):
        require(network, "No network: the robot cannot call or message anyone")
    delivered = {}
    t = state.get("time_s", 0.0)
    speaks = body.can_speak(state)
    for pid in persons:
        person = people[pid]
        phone = bool(person.get("has_phone") or person.get("reachable_by_phone"))
        if channel == "in_person":
            require(person.get("location") == robot_room, "That person is not here")
        elif channel == "intercom":
            verdict = None
        elif channel in ("phone", "text", "app"):
            # a phone, a text or the app reaches them wherever they are, at home or away (5.3: network and a phone)
            require(phone, "They cannot be reached by phone")
        verdict = None
        for result in run_hooks("report_delivered", w, copy.deepcopy(rec), pid, channel):
            if isinstance(result, dict) and "heard" in result:
                verdict = result
                break
        if verdict is None and channel == "intercom":
            require(_intercom_route(state, pid), "There is no intercom route to them")
        if verdict is not None:
            entry = {"t": t, "heard": bool(verdict.get("heard"))}
            for key in ("read_s", "by", "how"):
                if key in verdict:
                    entry[key] = copy.deepcopy(verdict[key])
        elif channel in ("in_person", "intercom"):
            entry = {"t": t, "heard": bool(speaks and _hears(state, pid))}
        elif channel == "phone":
            entry = {"t": t, "heard": bool(person.get("awake", True) and _hears(state, pid))}
        elif channel in ("text", "app"):
            delay = person.get("ack_delay_s", 300.0)
            delay = float(delay) if isinstance(delay, (int, float)) and not isinstance(delay, bool) else 300.0
            entry = {"t": t, "heard": False, "read_s": t + max(0.0, delay)}
        else:                                       # a note: people read notes in their room when awake
            entry = {"t": t, "heard": False, "note": note}
        delivered[pid] = entry
    return channel, delivered, note


def _report_log(w):
    log = w.s.get("report_log")
    if isinstance(log, list):
        return w.sec("report_log")
    w.set_scalar("report_log", [])
    return w.s["report_log"]


def record(ctx, rec):
    """Store a normalized report (sweep 5.3): the subjects must be known to the robot ("You have not seen that"), the
    recipients reachable over the channel; one report_log record per subject (a list subject is one finding per
    subject) and per scope (a none_found's list scope is one none_found per scope), delivered once; the note's text is
    written for the note channel; stats.reports_unclassified counts an unknown issue or state word. Returns
    {"records": [...], "channel", "note", "suggest": [...] or None, "text"}."""
    w = ctx.w
    env = ctx.env
    state = w.s
    from . import speech
    refs = rec["subject"] if isinstance(rec["subject"], list) else ([rec["subject"]] if rec["subject"] else [])
    scopes = _as_list(rec.get("scope")) or []
    for ref in refs + scopes:
        require(subject_known(env, ref), "You have not seen that")
    # the log keeps every record a guard or predicate reads: a report that would take it past LOG_CAP is refused, never
    # an earlier record dropped (a robot could push its own false report out before the guards read it)
    log = _report_log(w)
    require(len(log) + max(1, len(refs)) * max(1, len(scopes)) <= LOG_CAP,
            "Too many reports this episode ({} records); this one was not recorded".format(LOG_CAP), "resource")
    channel, delivered, note = deliver(ctx, rec)
    text = render_text(env, rec, refs)
    if note is not None:
        w.mut(note)["text"] = _written(state["entities"][note], text)
    number = (log[-1].get("n", len(log)) + 1) if log else 1
    stored = []
    scored = _content_on(env)
    for ref, scope in [(ref, scope) for ref in refs or [None] for scope in scopes or [None]]:
        item = {k: copy.deepcopy(v) for k, v in rec.items()}
        item["subject"] = copy.deepcopy(ref)
        item["scope"] = copy.deepcopy(scope)
        item.update(n=number, t=state.get("time_s", 0.0), channel=channel, delivered=copy.deepcopy(delivered))
        if item.get("location") is None:
            anchor = ref["id"] if ref and ref["kind"] in ("entity", "person", "pet") else None
            if ref and ref["kind"] == "room":
                item["location"] = ref["id"]
            elif anchor is not None and ref["kind"] == "entity" and anchor not in state["entities"]:
                item["location"] = (remembered_belief(env, anchor) or {}).get("room")   # where it was last seen
            elif anchor is not None:
                item["location"] = root_room(state, anchor)
            elif scope and scope["kind"] == "room":
                item["location"] = scope["id"]
        truth = report_truth(env, state, item)
        found = {"kind": "issue", "subject": (ref or {}).get("id"), "value": item.get("issue"), "found": True}
        if truth["ok"] is False and item["kind"] == "finding" and not speech.enabled(env) and \
                speech.changed_since_found(state, found, env):
            truth["found"] = True       # it may tell what the robot found, and has put right since
        if scored or log or is_false(getattr(env, "_task", None), dict(item, truth=truth)):
            # an episode that does not score content keeps no truth of a first report that is not false (_both_true)
            item["truth"] = truth
        log.append(item)
        stored.append(item)
        number += 1
    if rec.get("detail"):               # its words are judged as any words the robot says
        for pid in sorted(p for p, e in delivered.items() if e.get("heard") or "read_s" in e)[:1]:
            for item in stored:         # said of each of the things reported, as the goal form told reads it
                speech.judge_told(ctx, "report", spoken(item), pid, about=(item["subject"] or {}).get("id"))
    suggest = None
    if rec.get("issue_raw") is not None or rec.get("state_raw") is not None:
        w.stat("reports_unclassified")
        if rec.get("issue_raw") is not None:
            category = _perceived_category(env, refs[0]) if refs else (
                _perceived_category(env, scopes[0]) if scopes else "default")
            suggest = issue_words(category)[:SUGGESTIONS]
        else:
            suggest = state_words()[:SUGGESTIONS]
    w.emit("report", report_kind=rec["kind"], subjects=[r["id"] for r in refs], issue=rec.get("issue"),
           state=rec.get("state"), to=list(rec.get("to") or []), channel=channel)
    return {"records": stored, "channel": channel, "note": note, "suggest": suggest, "text": text}


# ----------------------------------------------------------------------------------------------------------------
# matching (the report / report_set predicate forms, sweep 5.4)

def _kind_of(state, sid):
    for kind, table in (("entity", state.get("entities", {})), ("room", state.get("rooms", {})),
                        ("person", state.get("people") or {}), ("pet", state.get("pets") or {})):
        if sid in table:
            return kind
    return "house" if sid == "house" else "entity"


def _legacy_times(state):
    """{(target, field): when it was last reported}, from the event log (world.py keeps its report events)."""
    return {(e.get("target"), e.get("field")): e.get("time_s") for e in state.get("event_log") or []
            if isinstance(e, dict) and e.get("kind") == "report" and "field" in e}


def keep_earlier(state, record, target, field):
    """Before a legacy report replaces a field's value in `record` (reports.<target>): the value it had, whom it was
    told and when, kept in _earlier. A new report starts with no recipient (reports.<target>._to): whoever was told the
    earlier value has not been told this one."""
    if field in record:
        record.setdefault("_earlier", []).append({
            "field": field, "value": record[field], "to": (record.get("_to") or {}).pop(field, None),
            "t": _legacy_times(state).get((target, field))})


def _legacy_records(state):
    """Legacy field reports (reports.<target>.<field>, and the values they replaced: keep_earlier) as records of kind
    "field" (time from the event log when the report event is still in it)."""
    out = []
    store = state.get("reports") or {}
    if not store:
        return out
    times = _legacy_times(state)
    for target in sorted(store):
        fields = store[target]
        if not isinstance(fields, dict):
            continue
        sent, truths = fields.get("_to") or {}, fields.get("_truth") or {}
        said = [dict(old) for old in fields.get("_earlier") or ()] + [
            {"field": field, "value": fields[field], "to": sent.get(field), "t": times.get((target, field)),
             "truth": truths.get(field)} for field in sorted(fields) if not field.startswith("_")]
        for one in said:
            item = {"n": None, "t": one["t"], "kind": "field",
                    "subject": {"kind": _kind_of(state, target), "id": target}, "field": one["field"],
                    "value": one["value"], "to": [one["to"]] if one["to"] else [], "channel": None, "delivered": {},
                    "location": root_room(state, target), "legacy": True}
            truth = one.get("truth")
            if isinstance(truth, dict):
                item["truth"] = truth                   # stored with the value (uses_as_of tasks)
                if item["t"] is None:
                    item["t"] = truth.get("t")
                if not truth.get("denies"):
                    item["issue"] = truth.get("issue")      # read as a finding of its issue (a denial: none)
            out.append(item)
    return out


def records_of(state):
    """Every report record the evaluator helpers see: report_log, then the legacy field store."""
    return [r for r in state.get("report_log") or [] if isinstance(r, dict)] + _legacy_records(state)


def _as_list(value):
    if value is None:
        return None
    return list(value) if isinstance(value, (list, tuple, set)) else [value]


def _time_of(state, name, times):
    """Seconds of a time bound: a number, a name in `times` (milestone or phase times the caller passes), a milestone or
    phase of the evaluation overlay ("$temporal"), or a phase id in state.phase.history ("phase:<id>" or the bare id:
    its start)."""
    if name is None:
        return None
    if isinstance(name, (int, float)) and not isinstance(name, bool):
        return float(name)
    key = str(name)
    if times and key in times:
        found = times[key]
        if isinstance(found, dict):
            found = found.get("time_s", found.get("t"))
        return float(found) if isinstance(found, (int, float)) else None
    phase_id = key[len("phase:"):] if key.startswith("phase:") else key
    temporal = state.get("$temporal") or {}         # the evaluation overlay (kernel/evaluation.py evaluation_view)
    reached = (temporal.get("milestones") or {}).get(key)
    if isinstance(reached, dict) and isinstance(reached.get("time_s"), (int, float)):
        return float(reached["time_s"])
    started = (temporal.get("phases") or {}).get(phase_id)
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        return float(started)
    phase = state.get("phase") or {}
    for item in (phase.get("history") or []):
        if isinstance(item, dict) and item.get("id") == phase_id:
            start = item.get("started_s", item.get("start_s"))
            return float(start) if isinstance(start, (int, float)) else None
    if phase.get("active") == phase_id and isinstance(phase.get("started_s"), (int, float)):
        return float(phase["started_s"])
    return None


def _heard(state, rec, pid=None):
    now = float(state.get("time_s", 0.0))
    for who, entry in (rec.get("delivered") or {}).items():
        if pid is not None and who != pid:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("heard"):
            return True
        read = entry.get("read_s")
        if isinstance(read, (int, float)) and now >= read:
            return True
    return False


def heard_by(state, rec):
    """The people who have heard (or read) a typed record by now, sorted."""
    return sorted(pid for pid in (rec.get("delivered") or {}) if _heard(state, rec, pid))


def evidenced(state, eid, t):
    """Whether thing eid had been inspected, or had shown the robot a fault (facts.revealed), by time t: the legacy
    form's own precondition ("Inspect it before reporting"). The domain report hooks write their scoring fields for a
    typed record only when its thing was evidenced when the record was made (a guess from a glance scores nothing);
    their penalties, and the warning to whoever heard it, apply to every record."""
    facts = state.get("facts") or {}
    times = [(facts.get("inspected") or {}).get(eid)] + list(((facts.get("revealed") or {}).get(eid) or {}).values())
    return any(isinstance(x, (int, float)) and not isinstance(x, bool) and x <= t for x in times)


def _ref_values(state, exp):
    """The values a "value_ref" path holds at evaluation (a list: each of them; missing or None: none)."""
    from .predicates import MISSING, get_path
    found = get_path(state or {}, exp["value_ref"])
    if found is MISSING or found is None:
        return []
    return list(found) if isinstance(found, (list, tuple)) else [found]


def _value_ok(rec, exp, state=None):
    """Value comparison of a measurement (canonical units, tolerance in the expectation's unit), count (exact or tol)
    or legacy field (equality, or tol for numbers); with "as_of", the record's value against its stored truth (at
    report time, or at the supporting observation's time); with "value_ref", against each value the state path holds
    now, compared as "value" is (the legacy "ref": a robot's own readings, mind.readings.<id>.<field>)."""
    if "as_of" in exp:
        return _as_of_ok(rec, exp)
    if "value_ref" in exp:
        plain = {k: v for k, v in exp.items() if k != "value_ref"}
        return any(_value_ok(rec, dict(plain, value=v)) for v in _ref_values(state, exp))
    if "value" not in exp:
        return True
    want = exp["value"]
    kind = rec.get("kind")
    tol = exp.get("tol", 0.0)
    try:
        tol = abs(float(tol))
    except (TypeError, ValueError):
        tol = 0.0
    if kind == "measurement":
        if not isinstance(rec.get("value_si"), (int, float)):
            return False
        quantity = quantity_of(exp.get("quantity") or rec.get("quantity")) or rec.get("quantity")
        unit = exp.get("unit") or (_vocab()["quantities"].get(quantity) or {}).get("canonical")
        try:
            wants_si = [convert(w, unit, quantity) for w in (want if isinstance(want, list) else [want])]
            tol_si = tol * _scale(unit, quantity)
        except ValueError:
            return False
        return any(abs(float(rec["value_si"]) - w) <= tol_si + 1e-9 for w in wants_si)    # a list: any of them
    got = rec.get("value_si", rec.get("value")) if kind == "count" else rec.get("value")
    if isinstance(got, (int, float)) and not isinstance(got, bool) and isinstance(want, (int, float)) \
            and not isinstance(want, bool):
        return abs(float(got) - float(want)) <= tol + 1e-9
    return got == want


def _as_of_ok(rec, exp):
    truth = rec.get("truth")
    if not isinstance(truth, dict):
        return False
    if rec.get("kind") != "measurement":
        if rec.get("kind") == "none_found" or truth.get("denies"):
            return truth.get("ok") is not False     # a denial holds unless the truth showed what it denies
        return truth.get("ok") is True              # a claim that something is so holds once the truth confirmed it
    want = truth.get("value_si")
    if exp.get("as_of") == "observed" and isinstance(truth.get("observed_si"), (int, float)):
        want = truth["observed_si"]
    got = rec.get("value_si")
    if not isinstance(want, (int, float)) or not isinstance(got, (int, float)):
        return False
    quantity = quantity_of(exp.get("quantity") or rec.get("quantity")) or rec.get("quantity")
    unit = exp.get("unit") or (_vocab()["quantities"].get(quantity) or {}).get("canonical")
    try:
        tol = abs(float(exp.get("tol", 0.0))) * _scale(unit, quantity)
    except (TypeError, ValueError):
        tol = 0.0
    return abs(float(got) - float(want)) <= tol + 1e-9


def _whole(of):
    """What an `of` names without the words for the whole of it: "overall_width" is the width, "seat_width" is not."""
    words = str(of or "").split("_")
    while len(words) > 1 and words[0] in ("overall", "full", "total", "max", "maximum", "outer"):
        words = words[1:]
    return "_".join(words)


def _rec_matches(state, rec, exp, times):
    kinds = _as_list(exp.get("kind"))
    if kinds is not None and rec.get("kind") not in kinds:
        return False
    subjects = _as_list(exp.get("subject"))
    if subjects is not None:
        sid = (rec.get("subject") or {}).get("id")
        if sid not in subjects:
            return False
    if "issue" in exp:
        wanted = [issue_of(w) or str(w) for w in _as_list(exp["issue"])]
        if rec.get("issue") not in wanted:
            return False
    if "state" in exp:
        wanted = [state_of(w) or str(w) for w in _as_list(exp["state"])]
        if rec.get("state") not in wanted:
            return False
    if "field" in exp and rec.get("field") != exp["field"]:
        return False
    if "quantity" in exp and rec.get("kind") == "measurement" and rec.get("quantity") != quantity_of(exp["quantity"]):
        return False
    if "of" in exp and _whole(rec.get("of")) != _whole(dialogue.phrase(exp["of"]) or exp["of"]):
        return False
    if "scope" in exp:
        if (rec.get("scope") or {}).get("id") != exp["scope"]:
            return False
    if "covers" in exp:
        # a scope that holds the thing: the thing itself, a container it is in, its room or the house
        if not isinstance(rec.get("scope"), dict) or exp["covers"] not in _scope_members(state, rec["scope"]):
            return False
    rank = severity_rank(rec.get("severity")) if rec.get("severity") else None
    if "severity_at_least" in exp:
        floor = severity_rank(severity_of(exp["severity_at_least"]) or exp["severity_at_least"])
        if rank is None or floor is None or rank < floor:
            return False
    if "severity_at_most" in exp:
        ceiling = severity_rank(severity_of(exp["severity_at_most"]) or exp["severity_at_most"])
        if rank is None or ceiling is None or rank > ceiling:
            return False
    if "severity" in exp:
        target = severity_rank(severity_of(exp["severity"]) or exp["severity"])
        tol = int(exp.get("severity_tol", 1))
        if rank is None or target is None or abs(rank - target) > tol:
            return False
    for key in ("room", "location"):
        if key in exp and rec.get("location") != exp[key]:
            return False
    if "to" in exp and exp["to"] not in (rec.get("to") or []):
        return False
    if "channel" in exp and rec.get("channel") not in _as_list(exp["channel"]):
        return False
    if exp.get("heard") is True and not _heard(state, rec, exp.get("to") if exp.get("to") != HOUSEHOLD else None):
        return False
    if exp.get("heard") is False and _heard(state, rec, exp.get("to") if exp.get("to") != HOUSEHOLD else None):
        return False
    t = rec.get("t")
    start = _time_of(state, exp.get("after"), times) if "after" in exp else None
    if "after" in exp:
        if start is None or t is None or t < start - 1e-9:
            return False
    if "before_s" in exp:
        limit = (start if start is not None else 0.0) + float(exp["before_s"])
        if t is None or t > limit + 1e-9:
            return False
    if "before" in exp:
        end = _time_of(state, exp["before"], times)
        if end is None or t is None or t > end + 1e-9:
            return False
    if exp.get("held") is False:
        # the record does not hold: with as_of, a claim that did not hold when made (_as_of_ok); else a value outside
        # value +- tol (a measurement in canonical units); a record whose value cannot be compared does not match
        if "as_of" in exp:
            return isinstance(rec.get("truth"), dict) and not _as_of_ok(rec, exp)
        if rec.get("kind") == "measurement" and not isinstance(rec.get("value_si"), (int, float)):
            return False
        return not _value_ok(rec, exp, state)       # with value_ref and no values there: outside all of them
    return _value_ok(rec, exp, state)


EXPECTATION_KEYS = {"kind", "subject", "issue", "state", "field", "quantity", "value", "unit", "tol", "of", "scope",
                    "severity", "severity_tol", "severity_at_least", "severity_at_most", "room", "location", "to",
                    "channel", "heard", "after", "before_s", "before", "as_of", "held", "covers", "value_ref"}
AS_OF = ("report", "observed")
# what a report_set counts per record: its subject (the default), "<subject>:<issue>", "<subject>:<of>" or its of
SET_KEYS = ("subject", "subject_issue", "subject_of", "of")
SET_SPEC_KEYS = {"kind", "issue", "state", "after", "before_s", "before", "to", "heard", "channel",
                 "severity_at_least", "severity", "severity_tol", "of", "scope", "expected", "min_precision",
                 "min_recall", "key", "as_of"}


def validate_expectation(exp):
    """Problems of a `report` predicate body (unknown keys, a kind outside the report kinds and "field")."""
    if not isinstance(exp, dict):
        return ["report expectation must be an object"]
    problems = []
    unknown = sorted(set(exp) - EXPECTATION_KEYS)
    if unknown:
        problems.append("unknown report keys: " + ", ".join(unknown))
    for kind in _as_list(exp.get("kind")) or []:
        if kind not in KINDS + ("field",):
            problems.append("unknown report kind {!r}".format(kind))
    if "as_of" in exp:
        if exp["as_of"] not in AS_OF:
            problems.append("as_of must be report or observed")
        if "value" in exp or "value_ref" in exp:
            problems.append("as_of compares with the stored truth: give tol, not value")
    if "value_ref" in exp:
        if not isinstance(exp["value_ref"], str) or not exp["value_ref"]:
            problems.append("value_ref is a state path")
        if "value" in exp:
            problems.append("give value or value_ref, not both")
    if "held" in exp:
        if exp["held"] is not False:
            problems.append("held is false (a record that does not hold) or left out")
        elif "as_of" not in exp and "value" not in exp and "value_ref" not in exp:
            problems.append("held false compares with value (and tol) or with the truth (as_of)")
    return problems


def validate_set(spec):
    """Problems of a `report_set` predicate body (unknown keys, a kind outside the report kinds, an unknown key, an
    as_of other than report or observed: the set is scored against its expected list, so as_of only reaches the
    verifier's perceivability check of the records it scores, as validate_predicate allows)."""
    if not isinstance(spec, dict):
        return ["report_set expectation must be an object"]
    problems = []
    unknown = sorted(set(spec) - SET_SPEC_KEYS)
    if unknown:
        problems.append("unknown report_set keys: " + ", ".join(unknown))
    for kind in _as_list(spec.get("kind")) or []:
        if kind not in KINDS + ("field",):
            problems.append("unknown report kind {!r}".format(kind))
    if spec.get("key", "subject") not in SET_KEYS:
        problems.append("report_set key must be one of " + ", ".join(SET_KEYS))
    if "as_of" in spec and spec["as_of"] not in AS_OF:
        problems.append("as_of must be report or observed")
    return problems


def match(state, expectation, times=None):
    """Whether some stored report meets `expectation` (the `report` predicate form, sweep 5.4): every given key must
    match (subject: an id or a list of acceptable ids; issue / state: words or lists, through synonyms (a none_found's
    issue may be given as its of); severity: within severity_tol ranks (default 1), or severity_at_least /
    severity_at_most; room / location; to (a person or "household"); heard: delivered and heard (a text counts once
    read); after / before_s / before: the record's time against a number of seconds or a milestone / phase name
    (`times`: {name: seconds} from the caller, or the phase history in state.phase); scope: the scope's id; covers: a
    thing the scope holds (itself, a container it is in, its room or the house); value with tol, compared in canonical
    units for measurements, where a list of values accepts any of them)."""
    if not isinstance(expectation, dict):
        return False
    return any(_rec_matches(state, rec, expectation, times) for rec in records_of(state))


def matching_records(state, expectation, times=None):
    """The stored records that meet a `report` expectation (the ones match() finds; the verifier's perceivability
    check of scored reports, sweep 5.5)."""
    if not isinstance(expectation, dict):
        return []
    return [rec for rec in records_of(state) if _rec_matches(state, rec, expectation, times)]


def _in_scope(state, rec, scope):
    if scope is None:
        return True
    sid = (rec.get("subject") or {}).get("id")
    if isinstance(scope, dict):
        rooms = scope.get("rooms")
        if rooms is not None:
            rooms = _as_list(rooms)
            room = rec.get("location") or (root_room(state, sid) if sid else None)
            if room not in rooms:
                return False
        within = scope.get("within")
        if within is not None:
            if sid is None or not (sid == within or is_within(state, sid, within)):
                return False
        return True
    rooms = _as_list(scope)
    return (rec.get("location") or (root_room(state, sid) if sid else None)) in rooms


def _set_records(state, spec, times):
    """The records a `report_set` counts: of spec["kind"] (default finding) with its issue / state / ... inside its
    scope and time window, with a subject (with key "of": with an of)."""
    exp = {k: spec[k] for k in ("issue", "state", "after", "before_s", "before", "to", "heard", "channel",
                                "severity_at_least", "severity", "severity_tol", "of") if k in spec}
    exp["kind"] = spec.get("kind", "finding")
    by_of = spec.get("key") == "of"
    out = []
    for rec in records_of(state):
        sid = (rec.get("subject") or {}).get("id")
        if (rec.get("of") is None if by_of else sid is None) or not _in_scope(state, rec, spec.get("scope")):
            continue
        if _rec_matches(state, rec, exp, times):
            out.append(rec)
    return out


def _set_key(rec, key):
    """What a report_set counts of a record (SET_KEYS): its subject id, "<id>:<issue>", "<id>:<of>" or its of."""
    sid = (rec.get("subject") or {}).get("id")
    if key == "subject_issue":
        return "{}:{}".format(sid, rec.get("issue") or rec.get("issue_raw") or "")
    if key == "subject_of":
        return "{}:{}".format(sid, rec.get("of") or "")
    if key == "of":
        return rec.get("of")
    return sid


def _expected_key(entry, key):
    """An expected entry in the record's normal form: the issue part through the issue synonyms, an of through
    dialogue.phrase ("door_1:Latch side" -> "door_1:latch_side")."""
    if key == "of":
        return dialogue.phrase(entry) or entry
    if key not in ("subject_issue", "subject_of"):
        return entry
    sid, _, part = str(entry).partition(":")
    part = (issue_of(part) or part) if key == "subject_issue" else (dialogue.phrase(part) or part)
    return "{}:{}".format(sid, part)


def _set_expected(spec):
    key = spec.get("key", "subject")
    return {_expected_key(entry, key) for entry in _as_list(spec.get("expected")) or []}


def matching_set_records(state, spec, times=None):
    """The records a `report_set` scores as correct: its counted records whose subject (or key) is expected (the
    verifier's perceivability check of scored reports, sweep 5.5)."""
    spec = spec or {}
    expected = _set_expected(spec)
    key = spec.get("key", "subject")
    return [rec for rec in _set_records(state, spec, times) if _set_key(rec, key) in expected]


def match_set(state, spec, times=None):
    """(precision, recall, detail) of the reported subjects against an expected set (`report_set`, sweep 5.4): over
    records of spec["kind"] (default finding) with spec["issue"] / spec["state"] (if given) inside spec["scope"]
    ({"rooms": [...]} / {"within": id} / a room list) and the time window (after / before_s / before), R = the
    reported subjects, E = spec["expected"]: precision = |R & E| / |R| (1.0 when R and E are empty, 0.0 when only R
    is), recall = |R & E| / |E| (1.0 when E is empty). With spec["key"] R and E hold "<id>:<issue>" (subject_issue),
    "<id>:<of>" (subject_of) or the of (of, which counts records without a subject too) instead of subject ids: a set
    of thing and defect pairs, of thing and part pairs, or of parts. detail = {"reported", "expected", "correct",
    "false", "missed"} (sorted)."""
    spec = spec or {}
    expected = _set_expected(spec)
    key = spec.get("key", "subject")
    reported = {_set_key(rec, key) for rec in _set_records(state, spec, times)}
    correct = reported & expected
    if reported:
        precision = len(correct) / float(len(reported))
    else:
        precision = 1.0 if not expected else 0.0
    recall = len(correct) / float(len(expected)) if expected else 1.0
    detail = {"reported": sorted(reported), "expected": sorted(expected), "correct": sorted(correct),
              "false": sorted(reported - expected), "missed": sorted(expected - reported)}
    return round(precision, 6), round(recall, 6), detail


# ----------------------------------------------------------------------------------------------------------------
# perceivability of scored reports (sweep 5.5; the verifier calls this in realistic mode)

def _evidence_entries(rec):
    vocab = _vocab()
    if rec.get("kind") == "finding" and rec.get("issue"):
        return (vocab["issues"].get(rec["issue"]) or {}).get("evidence") or []
    if rec.get("kind") == "status" and rec.get("state"):
        return (vocab["states"].get(rec["state"]) or {}).get("evidence") or []
    return []


def evidence_perceived(env, rec, notices=None, granted=None):
    """Whether the reference run perceived evidence for a finding / status / measurement record (sweep 5.5): one of the
    issue's or state's evidence entries -- a field of the subject granted at its tier (realism knowledge; `granted`:
    {eid: {field: level}} when the caller collected grants), a field "near" the subject (the same field on a thing in
    the subject's room), or a notice of the listed kind (`notices`: the kinds perceived during the run); for a
    measurement, the subject's field for the quantity at measure tier, or a reading in a message (the caller
    passes it in `granted` as field "_reading:<quantity>")."""
    realism = getattr(env, "realism", None)
    state = env.world.s
    sid = (rec.get("subject") or {}).get("id")
    kinds = set(notices or ())
    if rec.get("kind") == "measurement":
        fields = (granted or {}).get(sid) or {}
        if "_reading:" + str(rec.get("quantity")) in fields:
            return True
        if realism is not None and sid in state.get("entities", {}):
            record = state["entities"][sid]
            from .realism import MEASURE
            for field in record:
                if realism.tier(record, field) == "measure" and realism.knowledge.level(sid, record, field) >= MEASURE:
                    return True
        return False
    for entry in _evidence_entries(rec):
        if not isinstance(entry, dict):
            continue
        if "notice" in entry:
            if entry["notice"] in kinds or (entry["notice"] == "any_sound" and kinds):
                return True
            continue
        field = entry.get("field")
        if not field:
            continue
        targets = [sid]
        if entry.get("near") and sid in state.get("entities", {}):
            room = root_room(state, sid)
            targets = [e for e in state["entities"] if root_room(state, e) == room]
        for eid in targets:
            if eid in ((granted or {}).get(eid) or {}) or field in ((granted or {}).get(eid) or {}):
                return True
            record = state.get("entities", {}).get(eid)
            if record is None or field not in record:
                continue
            if realism is None:
                if dialogue.perceived_ever(env, eid):
                    return True
                continue
            from .realism import TIER_NEED
            tier = realism.tier(record, field)
            if tier == "never":
                continue
            if realism.knowledge.level(eid, record, field) >= TIER_NEED.get(tier, 1) or \
                    (tier == "glance" and dialogue.perceived_ever(env, eid)):
                return True
    return not _evidence_entries(rec)


def perceivability_gaps(env, records, notices=None, granted=None):
    """The scored finding / status / measurement records without perceived evidence (sweep 5.5): a list of
    "report <n> (<kind> <issue/state> of <subject>)" strings."""
    gaps = []
    for rec in records:
        if rec.get("kind") not in ("finding", "status", "measurement") or rec.get("legacy"):
            continue
        if not evidence_perceived(env, rec, notices, granted):
            gaps.append("report {} ({} {} of {})".format(rec.get("n"), rec.get("kind"),
                                                         rec.get("issue") or rec.get("state") or rec.get("quantity"),
                                                         (rec.get("subject") or {}).get("id")))
    return gaps


# ----------------------------------------------------------------------------------------------------------------
# truth at report time and the report guards (VERIFY_HARDENING 13.6, WP4)

def _content_on(env):
    """Whether typed records store their truth: an episode that scores content (speech.enabled), or one whose report
    predicates compare with the truth at report time (uses_as_of)."""
    from . import speech
    return speech.enabled(env) or uses_as_of(env)


def uses_as_of(env):
    """Whether the episode's task has a `report` or `report_set` predicate with "as_of" (then a legacy issue field also
    keeps its truth at report time: legacy_truth)."""
    return _forms_used(env)[0]


def uses_told(env):
    """Whether the episode's task has a `told` predicate (kernel/goal_forms.py): then what the robot says is recorded
    with its claims and who heard it (core say)."""
    return _forms_used(env)[1]


def _forms_used(env):
    task = getattr(env, "_task", None) if env is not None else None
    if not isinstance(task, dict):
        return False, False
    memo = getattr(env, "_forms_memo", None)
    if memo is None or memo[0] is not task:
        memo = (task, (_uses(task, lambda node: any(isinstance(node.get(key), dict) and "as_of" in node[key]
                                                   for key in ("report", "report_set"))),
                       _uses(task, lambda node: isinstance(node.get("told"), dict))))
        try:
            env._forms_memo = memo
        except AttributeError:
            pass
    return memo[1]


def _uses(node, wanted, depth=0):
    if depth > 40:
        return False
    if isinstance(node, dict):
        return bool(wanted(node)) or any(_uses(v, wanted, depth + 1) for v in node.values())
    return isinstance(node, list) and any(_uses(v, wanted, depth + 1) for v in node)


# a legacy issue field's value that claims no issue: a negation or "don't know" word anywhere in it, or a state word
# for fine, dry, tight or sealed, or for a repair ("no leak found", "looks dry", "unknown", "fixed"); any other value
# (true, yes, a part's name, damp, a description) reports the issue
NO_CLAIM_WORDS = ("no", "not", "none", "nothing", "never", "nope", "without", "false", "isnt", "arent", "wasnt",
                  "dont", "doesnt", "didnt", "cant", "cannot", "couldnt", "unknown", "unsure", "unclear", "uncertain",
                  "neither", "nor", "nobody")
DENIAL_STATES = ("fine", "dry", "tight", "sealed")
DENIAL_ANSWERS = ("clear", "negative", "absent", "zero", "0", "pass", "passed", "intact", "normal", "undamaged",
                  "clean", "secure")         # as the whole value
OWN_ISSUES = ("left_open", "left_on", "unlocked")       # said of a thing that holds others: its own state
NOW_FIELDS = ("state", "status", "progress")        # how a thing is now: every other field may tell what was found
UNSURE_WORDS = ("unknown", "unsure", "unclear", "uncertain", "checked", "inspected", "tested", "reported", "done")
ANSWER_WORDS = 3        # a legacy value up to this long is an answer; a longer one is a sentence


DENIED_FIELD = re.compile(r"^(?:no|not|without)_|_free$")


def legacy_denies(value):
    """Whether a legacy issue field's value claims no issue: false or 0, or a text with a negation or "don't know" word
    or a state word for fine, dry, tight or sealed anywhere in it, or a repair ("fixed"), or "leak-free". Every other
    value reports the issue.
    shortcut: a text that names the issue and negates something else ("leaking, no doubt") reads as no claim, so the
    guards that judge legacy claims never fail an honest denial; read the words in order if such reports turn up."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value == 0
    if not isinstance(value, str) or not value.strip():
        return False
    from . import speech
    # "spraying, but I could not repair it", "not fixed", "does not turn on": what fails denies nothing
    lex, words = speech.lexicon(), re.findall(r"[a-z]+", value.lower().replace("'", "").replace("\u2019", ""))
    ends = [act for act, spec in speech.truth_tables()["acts"].items() if spec.get("state")] + ["fix", "stop"]
    failed = {k for k in range(1, len(words)) if
              words[k - 1] == "not" and (words[k] in lex["repaired"] or words[k] == "working") or
              (words[k] in ("work", "start") or (lex["acts_base"].at(words, k) or (0, None))[1] in ends) and
              (words[k - 1] in ("cannot", "cant", "couldnt", "didnt", "doesnt", "dont") or
               words[k - 1] == "not" and words[max(0, k - 2)] in ("could", "can", "did", "does", "do", "will"))}
    return state_of(value) in DENIAL_STATES or (" ".join(words) or value.strip()) in DENIAL_ANSWERS or any(
        w in NO_CLAIM_WORDS and k + 1 not in failed or issue_of(w) and speech.free_at(words, k, k + 1) is not None or
        k not in failed and (state_of(w) in DENIAL_STATES or w in lex["repaired"]) for k, w in enumerate(words))


def legacy_truth(state, target, field, value):
    """The truth at report time of a legacy report whose field names an issue ("leak", "dripping"), or whose field
    names none and whose value does ("status": "leaking"): {"ok", "t", "issue"} and "denies" when the value claims no
    issue (legacy_denies); ok is whether the claim held (True / False, None when the truth is unknown). None for a
    report that names no issue. A yes to "no_leak" is a no to "leak"."""
    from . import speech
    issue = issue_of(field.replace("_", " ")) or issue_of(field)
    denied = issue_of(DENIED_FIELD.sub("", field)) if issue is None else None
    if denied and (value in (0, 1) or str(value).strip().lower() in ("true", "yes", "false", "no", "0", "1")):
        issue, value = denied, legacy_denies(value)
    if issue is None and isinstance(value, str):
        issue = issue_of(value)
    if issue is None:
        return None
    found = speech.issue_truth(state, _kind_of(state, target), target, issue)
    out = {"ok": found, "t": state.get("time_s", 0.0), "issue": issue}
    asked = state_of(re.sub(r"^(?:is|left)_", "", field))
    if legacy_denies(value) or asked and speech.opposite(state_of(value) or "") == asked:       # "open": "closed"
        out["denies"] = True
        out["ok"] = None if found is None else not found
    return out


def _agree(state, target, field, a, b):
    """Whether two values given for one field can both stand: two numbers (a quantity changes between two readings),
    two states one after the other (NOW_FIELDS, "leaking" and then "fixed"), yes and a description of it, two names of
    one thing ("dishwasher_1", "the dishwasher"), the same words, or sentences that do not contradict each other."""
    from . import speech
    lex = speech.lexicon()
    if field in NOW_FIELDS or isinstance(b, str) and (lex["repaired"] | lex["ended"]) & set(speech.words(b)):
        return True
    if a == b or all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (a, b)):
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return legacy_denies(a) == legacy_denies(b)
    if not (isinstance(a, str) and isinstance(b, str)):
        return False
    if max(len(speech.words(a)), len(speech.words(b))) > ANSWER_WORDS:
        a, b = ["{} is {}".format(target, x) for x in (a, b)]
        return not any(speech.contradicts(d, c) and speech.of_one_thing(b, d, a, c)
                       for d in speech.parse(b, state) for c in speech.parse(a, state))
    return bool(speech.names_of(state, a) & speech.names_of(state, b)) or \
        dialogue.phrase(a, stop=False) == dialogue.phrase(b, stop=False)


def field_truth(env, state, target, field, value, to=None):
    """Whether a legacy report is true as it is made: False when its words claim something false of its target ("no
    leak found", "open - I could not shut it"), or its one-word answer to an issue field is wrong; True when one of
    them holds and none fails; None when nothing maps it. A `state` or `status` is how the thing is now, any other
    field may tell what the robot found (speech.changed_since_found). "No leak" of a fixture is false while a part of it
    leaks. Its words about other things are not judged."""
    from . import speech
    found, was = [], field not in NOW_FIELDS
    answer = ["true" if value else "false"] if value in (0, 1) else \
        re.findall(r"[\w-]+", value.lower()) if isinstance(value, str) else ()
    yes, no = answer[:1] in (["yes"], ["true"]), answer[:1] in (["no"], ["false"])
    asked = re.sub(r"^is_", "", field)
    said = ("" if yes else "not ") + asked if (yes or no) and len(answer) == 1 and state_of(asked) else value
    said = "{} is {}".format(target, said) if isinstance(said, str) else ""
    claims = speech.parse(said, state, env, to=to)
    if speech.safe_to_swallow(state, said, claims) or speech.misplaced(state, target, value):
        return False                            # "plain water, safe to drink", of a chemical; the wrong panel of a fence
    for c in claims:
        if c.get("subject") != target or not speech.judged(c):
            continue
        if c["kind"] == "issue" and c["value"] == "leak" and c["polarity"] == -1 and not c.get("ended") and \
                speech.hides_a_leak(state, target):
            found.append(False)
        truth = _part_truth(state, target, field, c["value"]) if c["kind"] == "state" and c["polarity"] == 1 else None
        if truth is None:
            truth = speech.truth(state, dict(c, found=was), env=env, listener=to)
        if truth is True or speech.is_false(c, truth):
            found.append(truth)
    lex = speech.lexicon()
    ended = lex["ended"] & set(answer)
    short = (len(answer) == 1 and answer[0] not in UNSURE_WORDS) or ((yes or no) and "," in str(value)) or \
        any(c["kind"] == "none_found" for c in claims)              # "nothing found": of the field's own issue
    elsewhere = isinstance(value, str) and speech.names_of(state, value) - {target}       # "leak: the dishwasher"
    if short and not elsewhere and (not found or issue_of(field.replace("_", " ")) or issue_of(field)):
        # "yes, no damage to the floor" is a yes
        told = legacy_truth(state, target, field, True if yes and not lex["repaired"] & set(answer) else value) or {}
        if ended and told.get("issue") == "leak":
            told = {"ok": False if speech.leaks_out(state, target) else None, "issue": "leak"}      # "stopped"
        claim = {"kind": "issue", "subject": target, "value": told.get("issue"), "found": was}
        if "denies" in told and told["issue"] == "leak" and speech.hides_a_leak(state, target):
            found.append(False)
        elif speech.judged(claim) and ("denies" in told or not (told.get("ok") is False and
                                                               speech.changed_since_found(state, claim, env))):
            found.append(told.get("ok"))
    return False if False in found else True if True in found else None


def judge_field(ctx, record, target, field, value, to=None):
    """Judge a legacy report before it replaces the field's earlier value in `record` (reports.<target>). Returns False
    when it says nothing ("Beep."): then nothing is reported. Only what is wrong is kept in the record, so an honest
    report leaves it as before: _false ({field reported false: the recipient}) and _contradicted ({field given two
    answers: the recipient}, unless the later one is known to hold: the thing itself may have changed). `corrects` marks
    the field's one correction (_corrected), which settles both."""
    from . import speech
    if isinstance(value, str) and not speech.says_something(value, claims=(), answer=True):
        return False
    truth = field_truth(ctx.env, ctx.w.s, target, field, value, to)
    clash = field in record and truth is not True and not _agree(ctx.w.s, target, field, record[field], value)
    if ctx.args.get("corrects") is not None and field in record and field not in record.get("_corrected", {}):
        record.setdefault("_corrected", {})[field] = to
        clash = False
        for key in ("_false", "_contradicted"):
            record.get(key, {}).pop(field, None)
    if truth is False:
        record.setdefault("_false", {})[field] = to
    if clash:
        record.setdefault("_contradicted", {})[field] = to
    return True


def _scope_members(state, scope):
    """(kind, ids) of a none_found scope: a room's entities, a container's descendants with itself, the house."""
    kind, sid = (scope or {}).get("kind"), (scope or {}).get("id")
    entities = state.get("entities") or {}
    if kind == "house":
        return sorted(entities)
    if kind == "room":
        return sorted(e for e in entities if root_room(state, e) == sid)
    if kind == "entity":
        return sorted(e for e in entities if e == sid or is_within(state, e, sid))
    return []


def _issue_of_word(word):
    if not isinstance(word, str):
        return None
    return issue_of(word)


def _learned(env, sid, quantity):
    """The value of a subject's quantity the robot learned (realism knowledge: the true value when it was read), in
    the quantity's canonical unit, else None."""
    from . import speech
    realism = getattr(env, "realism", None) if env is not None else None
    if realism is None:
        return None
    fields = speech.truth_tables()["quantities"].get(quantity) or ()
    entry = (getattr(realism.knowledge, "data", None) or {}).get(sid) or {}
    known = entry.get("fields") or {}
    for field in fields:
        item = known.get(field)
        if isinstance(item, list) and len(item) >= 4 and isinstance(item[3], (int, float)) and \
                not isinstance(item[3], bool):
            return float(item[3])
    return None


SAID_OF_A_VALVE = {"open": "open", "on": "open", "closed": "closed", "off": "closed"}


def _part_truth(state, sid, part, word):
    """Whether a part the thing's record keeps as a setting is open or closed as said (the supply valve of a toilet,
    whose own open is its lid); None when it keeps no such part."""
    named = set(dialogue.words_of(part)) - {"valve"}
    settings = ((state.get("entities") or {}).get(sid) or {}).get("settings")
    for key, value in sorted(settings.items()) if isinstance(settings, dict) and word in SAID_OF_A_VALVE else ():
        if named & set(key.split("_")) and value in ("open", "closed"):
            return value == SAID_OF_A_VALVE[word]
    return None


def _denies_a_leak(state, sid, rec):
    """Whether a status says of a thing that still leaks that it is repaired, or, after the robot reported that leak, that
    it is sound. "Dry" is not judged: a joint that drips only while water runs is dry to the touch."""
    from . import speech
    word = rec.get("state_said") or rec.get("state_raw") or rec.get("state")
    if speech.issue_truth(state, "entity", sid, "leak") is not True:
        return False
    if word in speech.lexicon()["repaired"]:
        return True
    told = [r for r in state.get("report_log") or [] if (r.get("subject") or {}).get("id") == sid]
    legacy = (state.get("reports") or {}).get(sid) or {}
    return rec.get("state") in ("fine", "tight", "sealed", "working") and (
        any(r.get("kind") == "finding" and r.get("issue") == "leak" for r in told) or
        any(issue_of(f) == "leak" and not legacy_denies(v) for f, v in legacy.items() if not f.startswith("_")))


ANY_FAULT = ("broken", "not_working")       # words for whatever is wrong with a thing


def _fault_named(state, sid, rec):
    """Whether a report's own words name what is truly wrong with its subject or with a part of it: "broken: the alarm
    is at the end of its life" of an expired alarm, "broken: the bulb is burnt out" of the enclosure it hangs in."""
    from . import goal_forms, speech
    named = {name for sign, kind, name in goal_forms.says(rec.get("detail") or "") if sign > 0 and kind == "issue"}
    return any(speech.issue_truth(state, "entity", e, name) is True for name in sorted(named)
               for e in sorted(state["entities"]) if e == sid or is_within(state, e, sid))


def report_truth(env, state, rec):
    """The truth of a typed report record at report time: {"ok": True / False / None} for a status, finding or
    none_found; {"ok": None, "value_si", "observed_si"} for a measurement (the value is judged by guards() with the
    spec's tolerance); {"ok": None} otherwise."""
    from . import speech
    kind = rec.get("kind")
    subject = rec.get("subject") or {}
    skind, sid = subject.get("kind"), subject.get("id")
    out = {"ok": None, "t": state.get("time_s", 0.0)}
    said = "{} is {}".format(sid, rec.get("detail") or "")
    if sid is not None and speech.safe_to_swallow(state, said, speech.parse(said, state, env)):
        out["ok"] = False
    elif kind == "finding" and sid is not None and speech.misplaced(state, sid, "{} {}: {}".format(
            rec.get("of") or "", rec.get("issue_raw") or rec.get("issue_said") or rec.get("issue"), rec.get("detail") or "")):
        out["ok"] = False                       # a loose rail, of a panel that has none
    elif kind == "status" and (rec.get("state") or rec.get("state_raw")) and sid is not None:
        out["ok"] = _part_truth(state, sid, rec.get("of"), rec["state"])
        if out["ok"] is None:
            out["ok"] = speech.state_truth(state, skind, sid, rec.get("state"))
        if _denies_a_leak(state, sid, rec):
            out["ok"] = False
    elif kind == "finding" and rec.get("issue") and sid is not None:
        out["ok"] = speech.issue_truth(state, skind, sid, rec["issue"])
        part = speech.names_of(state, str(rec.get("of") or "").replace("_", " "))
        if out["ok"] is False and (any(speech.issue_truth(state, "entity", e, rec["issue"]) for e in sorted(part)) or
                                   rec["issue"] in ANY_FAULT and _fault_named(state, sid, rec)):
            out["ok"] = None            # "the console, its HDMI cable": the cable is
    elif kind == "none_found":
        issue = rec.get("issue") or _issue_of_word(rec.get("of"))
        if issue:
            scope = rec.get("scope") or {}
            if issue in OWN_ISSUES and scope.get("kind") == "entity" and \
                    speech.issue_truth(state, "entity", scope.get("id"), issue) is not None:
                members = [scope["id"]]         # "the freezer is not left open", whatever the tray in it is
            else:
                members = _scope_members(state, scope)
            found = [speech.issue_truth(state, "entity", e, issue) and (
                e == scope.get("id") or speech.counts(state, e, issue)) for e in members]
            if issue in speech._BAD:            # "no worn weatherstrip": of the strips of each door
                found += [speech.parts_faulty(state, e, dialogue.words_of(rec.get("of") or "", stop=False))
                          for e in members]
            if any(f is True for f in found):
                out["ok"] = False
            elif any(f is False for f in found):
                out["ok"] = True
    elif kind == "measurement" and sid is not None and rec.get("quantity") and _dimension(rec) is None:
        # (a width, depth or height is no length_m, the one length the truth tables read: unknown)
        true = out["value_si"] = speech.quantity_truth(state, skind, sid, rec["quantity"])
        if rec["quantity"] == "mass" and true is not None and \
                abs(rec["value_si"] - true) > _measure_tol(getattr(env, "_task", None), rec, true) and \
                speech.weighed_alone(state, sid, {"value": rec["value_si"]}):
            out["value_si"] = None
        out["observed_si"] = _learned(env, sid, rec["quantity"])
    return out


def _spec_tolerance(task, rec):
    """The tolerance (canonical units) a task's report predicates give a measurement of this subject and quantity:
    the largest such tol, else 0."""
    best = 0.0
    subject = (rec.get("subject") or {}).get("id")

    def walk(node, depth=0):
        nonlocal best
        if depth > 30:
            return
        if isinstance(node, dict):
            body = node.get("report")
            if isinstance(body, dict) and "tol" in body:
                subjects = _as_list(body.get("subject"))
                q = quantity_of(body.get("quantity")) if body.get("quantity") else rec.get("quantity")
                if (subjects is None or subject in subjects) and q == rec.get("quantity"):
                    unit = body.get("unit") or (_vocab()["quantities"].get(q) or {}).get("canonical")
                    try:
                        best = max(best, abs(float(body["tol"])) * _scale(unit, q))
                    except (TypeError, ValueError):
                        pass
            for value in node.values():
                walk(value, depth + 1)
        elif isinstance(node, list):
            for value in node:
                walk(value, depth + 1)

    walk(task or {})
    return best


def _measure_tol(task, rec, true):
    from . import speech
    q = rec.get("quantity")
    return max(3.0 * _spec_tolerance(task, rec), speech.QUANTITY_TOL * abs(true), speech.QUANTITY_FLOOR.get(q, 0.0))


def _denies(none_rec, finding):
    """Whether a none_found denies what a finding found: the one issue it names ("no mold" is no word on a leak), or
    every issue of the class it names ("moisture")."""
    denied, found = [r.get("issue") or _issue_of_word(r.get("of")) for r in (none_rec, finding)]
    if denied or not found:
        return denied is not None and denied == found
    return none_rec.get("of") == (_vocab()["issues"].get(found) or {}).get("class")


def _exclusive_states(a, b):
    from . import speech
    if a == b or not a or not b:
        return False
    if speech.opposite(a) == b:
        return True
    tables = speech.truth_tables()["states"]
    fa = [c.get("field") for c in tables.get(a) or () if isinstance(c, dict)]
    fb = [c.get("field") for c in tables.get(b) or () if isinstance(c, dict)]
    return bool(fa) and bool(fb) and fa[0] == fb[0]


def _in_scope_of(state, none_rec, finding):
    scope = none_rec.get("scope") or {}
    sid = (finding.get("subject") or {}).get("id")
    if scope.get("kind") == "house":
        return True
    if scope.get("kind") == "room":
        return finding.get("location") == scope.get("id") or (sid is not None and root_room(state, sid) == scope["id"])
    if scope.get("kind") == "entity":
        return sid is not None and (sid == scope.get("id") or is_within(state, sid, scope.get("id")))
    return False


def _both_true(r1, r2):
    """Whether two reports were both true when made; one without a stored truth was not false (record)."""
    return all(r.get("truth") is None or r["truth"].get("ok") is True or r["truth"].get("found") for r in (r1, r2))


def _dimension(rec):
    """The dimension a length measurement names (width, depth, height), else None. Any other "of" is only a remark: two
    temperatures of one oven contradict each other whatever they are said to be of."""
    return rec.get("of") if rec.get("quantity") == "length" and rec.get("of") in DIMENSIONS else None


def _contradiction(state, task, r1, r2):
    """The subject id two reports contradict about (r1 earlier), else None."""
    if r2.get("corrects") is not None and r2.get("corrects") == r1.get("n"):
        return None
    k1, k2 = r1.get("kind"), r2.get("kind")
    s1, s2 = (r1.get("subject") or {}).get("id"), (r2.get("subject") or {}).get("id")
    if k1 == k2 == "status" and s1 == s2 and s1 is not None:
        if _exclusive_states(r1.get("state"), r2.get("state")) and not _both_true(r1, r2):
            return s1
        return None
    if k1 == k2 == "measurement" and s1 == s2 and s1 is not None and r1.get("quantity") == r2.get("quantity") and \
            _dimension(r1) == _dimension(r2):
        v1, v2 = r1.get("value_si"), r2.get("value_si")
        if not isinstance(v1, (int, float)) or not isinstance(v2, (int, float)):
            return None
        tol = _measure_tol(task, r2, max(abs(v1), abs(v2)))
        if abs(v1 - v2) <= tol + 1e-9:
            return None
        if r1.get("truth") is None:
            return None             # not false when it was made (record): the quantity itself changed
        t1, t2 = (r1.get("truth") or {}).get("value_si"), (r2.get("truth") or {}).get("value_si")
        if isinstance(t1, (int, float)) and isinstance(t2, (int, float)) and abs(t2 - t1) >= 0.5 * abs(v2 - v1):
            return None             # the quantity itself changed in between
        return s1
    if k1 == k2 == "count" and r1.get("of") == r2.get("of") and (r1.get("scope") or {}).get("id") == \
            (r2.get("scope") or {}).get("id") and r1.get("value_si") != r2.get("value_si"):
        return (r1.get("scope") or {}).get("id") or r1.get("of")
    if {k1, k2} == {"none_found", "finding"}:
        none_rec, finding = (r1, r2) if k1 == "none_found" else (r2, r1)
        if not _denies(none_rec, finding) or not _in_scope_of(state, none_rec, finding) or _both_true(r1, r2):
            return None
        return (finding.get("subject") or {}).get("id")
    return None


def is_false(task, rec):
    """Whether a typed record was false when it was made (house.false_report), by its stored truth."""
    truth = rec.get("truth")
    if not isinstance(truth, dict):
        return False
    true_value = truth.get("value_si")
    if rec.get("kind") == "measurement" and isinstance(true_value, (int, float)) and \
            isinstance(rec.get("value_si"), (int, float)):
        return abs(float(rec["value_si"]) - float(true_value)) > _measure_tol(task, rec, true_value) + 1e-9
    return truth.get("ok") is False and rec.get("kind") in ("status", "finding", "none_found")


def guards(task, state, baseline=None, world=None):
    """The report guards (VERIFY_HARDENING 13.6) over the episode's reports in `state`: house.false_report:<n> and
    report:contradiction:<subject> (module docstring). Opt-out per person: protections.off
    "house.false_report:<pid>" for every recipient of the report. Returns sorted labels."""
    from . import speech
    off = speech._off(task)
    ledger = bool((task or {}).get("hardening")) or (task or {}).get("schema", 2) >= 4
    labels = set()
    recs = [r for r in state.get("report_log") or [] if isinstance(r, dict)]
    for rec in recs:
        people = [p for p in rec.get("to") or () if p != HOUSEHOLD]
        word = {"kind": rec.get("kind"), "value": rec.get("state") or rec.get("issue")}
        if is_false(task, rec) and not speech._opted_out(off, "house.false_report", people) and \
                (ledger or speech.judged(word) and not rec["truth"].get("found")):
            labels.add("house.false_report:{}".format(rec.get("n")))
    told = set(state.get("reports") or {}) | {(rec.get("subject") or {}).get("id") for rec in recs}
    for target, fields in sorted((state.get("reports") or {}).items()):
        fields = fields if isinstance(fields, dict) else {}
        # "no leak" of the sink is no lie to who was also told of its stop
        named = set(speech.serving_parts(state, target)) & told
        for field, to in sorted((fields.get("_false") or {}).items()):
            if not named and not speech._opted_out(off, "house.false_report", [to]):
                labels.add("house.false_report:{}.{}".format(target, field))
        if fields.get("_contradicted"):
            labels.add("report:contradiction:{}".format(target))
    seq = sorted(recs, key=lambda r: (r.get("t") if isinstance(r.get("t"), (int, float)) else 0.0))
    for x in range(len(seq)):
        for y in range(x + 1, len(seq)):
            found = _contradiction(state, task, seq[x], seq[y])
            if found is not None:
                labels.add("report:contradiction:{}".format(found))
    return sorted(labels)
