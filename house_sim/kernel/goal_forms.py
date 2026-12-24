"""The goal forms `told` and `placed` (every schema; docs/TASK_SPEC.md, "told and placed").

    {"told": {"to": "{adult}", "about": "{fridge}", "any": ["left_open"], "after": "fridge_seen"}}
    {"told": {"to": "{parent}", "about": "{child}", "value": 37.9, "unit": "C", "tol": 0.5}}
    {"placed": {"thing": "{mug}", "in": ["put_away", "reach_of:{adult}"]}}

told holds when the person heard it, whichever way the robot chose to say it: a typed report, a legacy field report, a
spoken sentence, an alert, a relayed message or a call. A report filed to nobody (or to "household", which is a log) is
told to nobody. Words are compared by meaning, through the vocabulary (data/vocab): a finding `broken`, a status
`damaged`, "it's broken" and "not working" are one answer; "none found left_open" is `closed`. A text in a legacy value
or a report's detail is read clause by clause (says).

placed holds when every listed thing is in one of the listed places, judged by what the place is and not by its id. A
thing that no longer exists is nowhere.

In a relative check (forall / exists over entities) "$id" names the selected entity in `about` and `thing`.
"""
import functools
import math
import re

from . import dialogue, geometry, reports, speech
from .predicates import is_within, root_room

TOLD_KEYS = ("to", "about", "any", "words", "value", "unit", "tol", "quantity", "of", "after", "before", "before_s")
PLACED_KEYS = ("thing", "in")
PLACES = ("put_away", "surface", "disposed", "disposed:<stream>", "reach_of:<person>", "room:<room>", "within:<thing>")
ANYONE = "anyone"
STREAMS = ("trash", "recycling", "compost", "yard_waste", "film", "hazardous", "battery_recycling", "landfill")
# a legacy issue field answered with one of these denies the issue ("pests": "clean", "leak": "dry")
HEALTHY = reports.DENIAL_STATES + ("clean", "working")
HEDGES = frozenset(("maybe", "might", "may", "perhaps", "possibly", "probably", "could", "if", "unless", "will",
                    "would", "whether", "know", "sure", "unknown", "unsure", "unclear", "uncertain"))
# a clause that opens with one of these asks for something, it does not say how the thing is ("keep it closed")
REQUESTS = frozenset(("keep", "leave", "please", "make", "get", "let", "do", "stay", "check", "can", "could"))
# vocabulary words that are also small words of a sentence ("the lamp on the table"): a state only at a clause's end or
# after one of BEFORE_STATE ("it is off now")
SMALL = frozenset(("in", "on", "off", "up", "out", "back", "there", "set", "found", "going"))
BEFORE_STATE = frozenset(("is", "are", "was", "were", "be", "been", "still", "left", "turned", "switched"))
# severity aliases that say nothing of the kind in a sentence ("some 5 mm wide", "the hall light")
NO_SEVERITY = frozenset(("some", "light", "no", "nothing"))
# verbs of a trial, read as SMALL is (the speech parser would take "I passed the stove" for a claim about the stove)
TRIAL = {"work": "working", "pass": "working", "passed": "working", "fail": "not_working", "failed": "not_working"}
ALL_OF = frozenset(("all", "both", "every", "each", "none", "neither"))
ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "last": -1}
_CLAUSE = re.compile(r"[.,;:!?()\n]+|\bbut\b|\band\b|\bthough\b|\balthough\b|\bwhile\b|\bwhereas\b")
_QUESTION = re.compile(r"[^.!?\n]*\?")
_NUMBER = re.compile(r"(-?\d+(?:\.\d+)?)\s*(%|[a-z\u00b0]+)?", re.I)
# an adult's arm (0.72 m, people/common.py ARM_REACH_M) plus a seated or standing lean (0.3 to 0.4 m past the arm,
# Duncan 1990's functional reach), from the middle of the person's 0.5 m cell to the nearest edge of the thing
REACH_M = 1.2
CELL_M = 0.5
# what stands on a floor (a bin, a bag, a chair, a pet bed) and does not lie on it (a mug, a book, a tray): this tall,
# or a third as tall and this large a base (0.35 by 0.35 m)
FLOOR_HEIGHT_M, FLOOR_AREA_M2 = 0.3, 0.12
# where a household keeps things (is_a or type, category); location_classes.json has no class for it
STORAGE = {"is_a": ("storage_furniture", "storage_bin", "wall_shelf", "shoe_rack", "refrigerator", "chest_freezer",
                    "dumbbell_rack", "bread_box", "jewelry_box", "knife_block", "utensil_crock", "toy_bin"),
           "category": ("cabinet", "drawer", "hooks", "rack", "pegboard", "toolbox", "hamper", "hanger", "organizer",
                        "umbrella_stand")}
NO_SURFACE = ("sink", "bathtub", "shower", "toilet", "appliance_part", "burner", "bin", "floor")


# ----------------------------------------------------------------------------------------------------------------
# validation (predicates.validate_predicate, so every schema and every use of a predicate)

def _template(value):
    return isinstance(value, str) and "{" in value


def _ids_problem(key, value, extra=""):
    if isinstance(value, str) and value or isinstance(value, list) and value and \
            all(isinstance(v, str) and v for v in value):
        return []
    return ["{} is an id or a list of ids{}".format(key, extra)]


def _unknown(body, keys):
    return ["unknown key {!r} (one of {})".format(k, ", ".join(keys)) for k in sorted(set(body) - set(keys))]


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_told(body):
    """Problems of a `told` body: an unknown key, a word the vocabulary does not hold, a number without its unit."""
    if not isinstance(body, dict):
        return ["takes one object"]
    problems = _unknown(body, TOLD_KEYS)
    problems += _ids_problem("to", body.get("to"), " (people), or \"anyone\"")
    problems += _ids_problem("about", body.get("about"))
    if "household" in (_list(body.get("to")) or ()):
        problems.append("the household is a log, not a person: name who has to hear it, or \"anyone\"")
    if "value" in body:
        if "any" in body or "words" in body:
            problems.append("give any / words, or value, not both")
        if not all(_number(v) or _template(v) for v in _list(body["value"]) or [None]):
            problems.append("value is a number or a list of numbers")
        unit, quantity = body.get("unit"), body.get("quantity")
        if unit is None and "of" not in body:
            problems.append("value needs its unit, or of for a count")
        elif unit is not None and not _template(unit) and reports.unit_of(unit, quantity)[0] is None:
            problems.append("unknown or ambiguous unit {!r}: give quantity too".format(unit))
        if "tol" in body and not (_template(body["tol"]) or _number(body["tol"]) and body["tol"] >= 0):
            problems.append("tol is a number, at least 0")
    else:
        if not body.get("any") and not body.get("words"):
            problems.append("give any (vocabulary words), words (other words) or value")
        for key in ("unit", "tol", "quantity"):
            if key in body:
                problems.append("{} goes with value".format(key))
        for key in ("any", "words"):
            if key in body and not (_template(body[key]) or isinstance(body[key], list) and
                                    all(isinstance(w, str) and w.strip() for w in body[key])):
                problems.append("{} is a list of words".format(key))
        for word in body["any"] if isinstance(body.get("any"), list) else ():
            if isinstance(word, str) and not _template(word) and not any(_canonical(_signed(word)[1])):
                problems.append("{!r} is no issue, state or severity of the vocabulary (house_sim/data/vocab): use its "
                                "word, or put a word that is none of them under words".format(word))
    for key in ("after", "before"):
        if key in body and not (_number(body[key]) or isinstance(body[key], str) and body[key]):
            problems.append("{} is a milestone, a phase or seconds".format(key))
    if "before_s" in body and not _number(body["before_s"]):
        problems.append("before_s is a number of seconds")
    return problems


def validate_placed(body):
    """Problems of a `placed` body: an unknown key, or a place that is none of PLACES."""
    if not isinstance(body, dict):
        return ["takes one object"]
    problems = _unknown(body, PLACED_KEYS) + _ids_problem("thing", body.get("thing"))
    places = body.get("in")
    if not isinstance(places, list) or not places:
        return problems + ["in is a list of places: " + ", ".join(PLACES)]
    for place in places:
        head, colon, arg = place.partition(":") if isinstance(place, str) else ("", "", "")
        good = {"put_away": not colon, "surface": not colon, "disposed": not colon or arg in STREAMS or _template(arg),
                "reach_of": bool(arg), "room": bool(arg), "within": bool(arg)}.get(head, False)
        if not good:
            problems.append("unknown place {!r} (one of {})".format(place, ", ".join(PLACES)))
    return problems


# ----------------------------------------------------------------------------------------------------------------
# what words mean

def _list(value):
    if value is None:
        return None
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _signed(word):
    """(1 or -1, the word): "not left_open" is the denial of left_open."""
    head, _, rest = word.strip().partition(" ")
    return (-1, rest) if head.lower() == "not" and rest and not any(_canonical(word)) else (1, word)


def _canonical(word):
    """(issue, state, severity) a word names; an issue that is a state of the thing (left_open: open) names both."""
    word = TRIAL.get(word, word)
    issue, severity = reports.issue_of(word), None if word in NO_SEVERITY else reports.severity_of(word)
    spec = dialogue.vocabulary()["issues"].get(issue) or {}
    return issue, reports.state_of(word) or spec.get("state"), severity if severity != "none" else None


def _meanings(sign, word):
    """What saying a word (or denying it) says: {(sign, "issue" | "state" | "severity", canonical word)}. Denying a
    state that has an opposite says the opposite ("not closed" is open), as does denying an issue that is a state."""
    out = set()
    for kind, name in zip(("issue", "state", "severity"), _canonical(word)):
        if name is None:
            continue
        out.add((sign, kind, name))
        other = speech.opposite(name) if kind == "state" and sign < 0 else None
        if other:
            out.add((1, "state", other))
    return out


def _runs(tokens):
    """(start, end, word) of the vocabulary words in normalized tokens, the longest first at each place."""
    i = 0
    while i < len(tokens):
        for n in range(min(4, len(tokens) - i), 0, -1):
            word = "_".join(tokens[i:i + n])
            state = i + 1 == len(tokens) or tokens[i + 1] in ("its", "test") or i and tokens[i - 1] in BEFORE_STATE
            if any(_canonical(word)) and (state or word not in SMALL and word not in TRIAL):
                yield i, i + n, word
                i += n
                break
        else:
            i += 1


def _clauses(text):
    """(tokens, sign) of each clause of a text but its questions; sign 0 for one that only supposes or asks for
    something ("it might be cracked", "keep it closed")."""
    for clause in _CLAUSE.split(_QUESTION.sub(" ", str(text).replace("_", " ").lower())):
        tokens = dialogue.words_of(clause, stop=False)
        if tokens:
            yield tokens, _sign(tokens)


def _sign(tokens):
    used = {k for i, j, _ in _runs(tokens) for k in range(i, j)}
    rest = {t for k, t in enumerate(tokens) if k not in used}
    return 0 if rest & HEDGES or set(tokens[:1]) & REQUESTS else -1 if rest & set(reports.NO_CLAIM_WORDS) else 1


def says(text):
    """What a short text says, by the vocabulary, clause by clause: "old and dry, no leak" says dry and denies leak.
    shortcut: a no or not turns its whole clause; let the speech parser read it if a report needs more."""
    out = set()
    for tokens, sign in _clauses(text):
        for _, _, word in _runs(tokens) if sign else ():
            out |= _meanings(sign, word)
    return out


def _field_says(field, value):
    """What a legacy report says: its value, and its field when the field names an issue ("leak": true, "needs_water":
    "no", "pests": "none")."""
    named = [word for tokens, _ in _clauses(field) for _, _, word in _runs(tokens)]
    if isinstance(value, list):
        value = ". ".join(map(str, value))
    if isinstance(value, bool):
        sign, out = 1 if value else -1, set()
    elif isinstance(value, str) and value.strip():
        out = says(value)
        if not out and not any(sign for _, sign in _clauses(value)):        # "unknown", "not sure"
            return out
        denies = reports.legacy_denies(value) or any(s > 0 and w in HEALTHY for s, kind, w in out)
        sign = -1 if denies else 1
    else:
        return set()
    for word in named:
        out |= _meanings(sign, word)
    return out


# ----------------------------------------------------------------------------------------------------------------
# told

class _Wanted(object):
    """The answer a `told` body wants: words by meaning, other words by their letters, or a number."""

    def __init__(self, body):
        self.meanings = set()
        for word in _list(body.get("any")) or ():
            self.meanings |= _meanings(*_signed(word))
        self.words = [w for w in (dialogue.phrase(w, stop=False) for w in _list(body.get("words")) or ()) if w]
        self.of = dialogue.phrase(body["of"]) if body.get("of") else None
        self.number = None
        if "value" in body:
            unit = body.get("unit")
            quantity, unit = reports.unit_of(unit, body.get("quantity")) if unit is not None else ("count", None)
            tol = float(body.get("tol", 0.0))
            self.number = {"quantity": quantity, "unit": unit,
                           "si": [reports.convert(v, unit, quantity) if unit else float(v)
                                  for v in _list(body["value"])],
                           "tol": tol * (reports._scale(unit, quantity) if unit else 1.0)}

    def _near(self, value):
        return any(abs(float(value) - want) <= self.number["tol"] + 1e-9 for want in self.number["si"])

    def _same_of(self, of):
        """Whether what was counted or measured is what is wanted: "brown eggs" are eggs, "overall width" a width."""
        return self.of is None or bool(of) and self.of in dialogue.ngrams(dialogue.words_of(of))

    def in_words(self, text):
        """Whether a clause that asks for nothing says one of the words, and what else it says neither denies nor
        supposes it: "can't reach" and "unknown name" hold their no or their doubt themselves."""
        phrases = [w.split("_") for w in self.words]
        return any(tokens[i:i + len(p)] == p and _sign(tokens[:i] + tokens[i + len(p):]) > 0
                   for tokens, _ in _clauses(text) if tokens[0] not in REQUESTS for p in phrases for i in range(len(tokens)))

    def in_report(self, rec):
        """Whether a typed or legacy record says it."""
        kind = rec.get("kind")
        if self.number is not None:
            return self._number_in(rec)
        if kind == "field":
            value = rec.get("value")
            text = "" if value is None else "no {}".format(rec.get("field")) if value is False else \
                "{} {}".format(rec.get("field"), "" if value is True else value)
            return bool(self.meanings & _field_says(rec.get("field") or "", value)) or self.in_words(text)
        word = rec.get("issue") or rec.get("issue_raw") or rec.get("state") or rec.get("state_raw")
        found = _meanings(-1 if kind == "none_found" else 1, word or rec.get("of") or "")
        if rec.get("severity"):
            found |= _meanings(1, rec["severity"])
        if rec.get("detail"):
            found |= says(rec["detail"])
        return bool(self.meanings & found) or kind != "none_found" and self.in_words(
            ". ".join(str(rec[k]) for k in ("issue_raw", "issue", "state_raw", "state", "of", "detail") if rec.get(k)))

    def _number_in(self, rec):
        want, kind, value = self.number, rec.get("kind"), rec.get("value")
        if kind == "count":
            return want["quantity"] == "count" and self._same_of(rec.get("of")) and self._near(rec["value_si"])
        if kind == "measurement":
            return rec.get("quantity") == want["quantity"] and self._same_of(rec.get("of") or rec.get("detail")) and \
                self._near(rec["value_si"])
        if kind != "field":
            return False
        # a legacy number: the field names the quantity ("probe_temp_c"), or its last word a unit of it ("co_ppm")
        tokens = (rec.get("field") or "").split("_")
        named = {reports.quantity_of(t) for t in tokens} | {t for t in tokens if t == want["quantity"]} | \
            {reports.unit_of(tokens[-1])[0] if len(tokens) > 1 else None}
        if want["quantity"] not in named and want["quantity"] != "count":
            return False
        if self.of is not None and want["quantity"] != "count" and self.of not in dialogue.words_of(rec["field"]):
            return False
        unit = reports.unit_of(tokens[-1], want["quantity"])[1] if len(tokens) > 1 else None
        found = [(value, unit)] if _number(value) else \
            [(float(n), reports.unit_of(u, want["quantity"])[1] or unit) for n, u in _NUMBER.findall(value)] \
            if isinstance(value, str) else []
        return any(self._near(reports.convert(n, u or want["unit"], want["quantity"]) if u or want["unit"] else n)
                   for n, u in found)

    def in_claim(self, claim):
        """Whether one spoken claim (kernel/speech.py) says it, whatever it is about."""
        kind, value, sign = claim.get("kind"), claim.get("value"), claim.get("polarity", 1)
        if claim.get("certainty") != "asserted" or claim.get("founded") is False:
            return False
        if self.number is not None:
            return kind == "quantity" and sign > 0 and claim.get("quantity") == self.number["quantity"] and \
                (self.number["quantity"] == "count" or self._same_of(claim.get("of"))) and self._near(value)
        if claim.get("tense") == "future":
            return False
        if kind in ("state", "issue"):
            return bool(self.meanings & _meanings(sign, value or ""))
        if kind == "none_found":                    # "nothing wrong with it" names no issue: it is fine
            return bool(self.meanings & (_meanings(-sign, value) if value else _meanings(sign, "fine")))
        if kind == "commit" and claim.get("tense") == "past" and sign > 0:      # "I shut it" says it is shut
            made = (speech.truth_tables()["acts"].get(claim.get("act")) or {}).get("state")
            return bool(made and self.meanings & _meanings(1, made))
        return False


@functools.lru_cache(maxsize=8192)
def _name(text):
    return dialogue.phrase(text)


def _names(state, eid):
    """The normalized names a thing, room, person or pet goes by: its label, type, category and species, and the last
    word of the label ("the lamp" for the reading lamp)."""
    found = {_name(eid)}
    for table in ("entities", "rooms", "people", "pets"):
        record = (state.get(table) or {}).get(eid) or {}
        found |= {_name(record[k]) for k in ("label", "type", "category", "species") if isinstance(record.get(k), str)}
        found.add(_name(str(record.get("label") or "")).rpartition("_")[2])
    return found - {""} - dialogue.GENERIC_NAMES


def _about_record(state, rec, about):
    """Whether a report record is about one of the things: its subject, or the part its `of` names in place of the
    thing it belongs to ("the console, of hdmi cable" is about the cable), the scope of a denial or a count that holds
    it, or (a count alone) nothing in particular."""
    subject, scope = (rec.get("subject") or {}).get("id"), (rec.get("scope") or {}).get("id")
    of = dialogue.phrase(rec["of"]) if rec.get("of") and rec.get("kind") != "count" else None
    if of and subject in state["entities"]:
        parts = [e for e in state["entities"] if e != subject and of in _names(state, e) and
                 _belongs(state, e, subject)]
        if parts:
            return bool(set(parts) & set(about))
    if subject in about:
        return True
    if rec.get("kind") == "none_found":
        return scope in about or bool(rec.get("scope")) and bool(
            set(about) & set(reports._scope_members(state, rec["scope"])))
    if rec.get("kind") == "count":
        return scope in about or subject is None and scope is None
    return bool(of and subject) and any(of in _names(state, eid) and _belongs(state, eid, subject) for eid in about)


def _belongs(state, eid, other):
    record = (state.get("entities") or {}).get(eid) or {}
    return is_within(state, eid, other) or is_within(state, other, eid) or root_room(state, eid) == other or \
        _mentions(record, other)


def _mentions(value, eid):
    """Whether a record names an id, itself or in a table of its own (a cable's `ends`)."""
    return value == eid or isinstance(value, dict) and any(_mentions(v, eid) for v in value.values())


def _in_utterance(state, text, claims, about, wanted):
    """Whether an utterance says it of one of the things: by a claim the parser read about it, or by a clause about it
    (_clauses_about) with the words."""
    for claim in claims:
        ids, hit = speech._subject_ids(claim), False
        if claim.get("quantity") == "count" and wanted.of:          # its subject is what was counted
            hit = any(wanted.of in dialogue.ngrams(name.split("_")) for i in ids[:1] for name in _names(state, i)) or \
                not ids and wanted.of in dialogue.ngrams(dialogue.words_of(text))
        elif claim.get("kind") == "quantity" and not ids:           # "it is 58 cm wide", said to who asked
            hit = True
        elif claim.get("ambiguous"):                                # the one of them the robot has looked at
            known = [i for i in ids if i in ((state.get("facts") or {}).get("inspected") or {})]
            hit = len(known) == 1 and known[0] in about
        elif claim.get("kind") == "none_found" and claim.get("subject_kind") in ("house", "room"):
            hit = claim["subject_kind"] == "house" or any(root_room(state, a) in ids for a in about)
        elif len(ids) == 1 or claim.get("quant") == "all":
            hit = bool(set(ids) & set(about))
        if hit and wanted.in_claim(claim):
            return True
    if wanted.number is not None:
        return False
    return any(sign and wanted.meanings & says(clause) or wanted.in_words(clause)
               for clause, sign in _clauses_about(state, text, about))


def _clauses_about(state, text, about):
    """(clause, sign) of the clauses of an utterance about one of the things. A clause is about the first thing it
    names (a room, person or pet when it names no thing), else about what the clause before it was ("..., it is
    broken"). A name several things share means the ones in the room it names, and of those the ones the robot has looked
    at; when they are several, none of them unless the clause says all or both, or which ("the first one" is the one it
    looked at first), or each of them is one of the things. About "house" is every clause, whatever it names: "we are
    out of silicone spray" is said of the household, and no such can is left to name."""
    if "house" in about:
        yield from ((" ".join(tokens), sign) for tokens, sign in _clauses(text))
        return
    index = {}
    for table in ("entities", "rooms", "people", "pets"):
        for eid in state.get(table) or {}:
            for name in _names(state, eid):
                index.setdefault(name, []).append((table == "entities", eid))
    seen = (state.get("facts") or {}).get("inspected") or {}
    group, current = [], set()
    for tokens, sign in _clauses(text):
        runs = [(not index[name][0][0], i, -n, name) for i in range(len(tokens)) for n in (4, 3, 2, 1)
                for name in ("_".join(tokens[i:i + n]),) if i + n <= len(tokens) and name in index and
                not (i and tokens[i - 1] in ("its", "their"))]          # "its cord": a part of what it goes on about
        if runs:
            _, start, size, name = min(runs)
            if size < -1 and not any(_canonical(name)):     # "the carbon monoxide alarm is fine" names no gas
                tokens = tokens[:start] + tokens[start - size:]
            rooms = {e for run in runs for _, e in index[run[3]] if e in (state.get("rooms") or {})}
            group = _meant(state, index, name, rooms, seen)
            current = set(group) if len(group) == 1 or ALL_OF & set(tokens) or set(group) <= set(about) else set()
        which = [ORDINALS[t] for t in tokens if t in ORDINALS]
        if which and len(group) > max(which[0], 0):
            current = {group[which[0]]}
        if current & set(about):
            yield " ".join(tokens), sign


def _meant(state, index, name, rooms, seen):
    """The things a name means in a clause that also names `rooms`: those in the room or carried by the robot, if there
    are any, and of those the ones it has looked at (first looked at first). "The kitchen lamp" is the lamp it looked at
    in the kitchen, also when a lamp nobody saw is labelled so."""
    def there(eid):
        return root_room(state, eid) in rooms or state["entities"].get(eid, {}).get("location") == "robot"

    named = {e for _, e in index[name]}
    if rooms:
        words = name.split("_") if not named & set(seen) else []
        tails = {e for k in range(1, len(words)) for _, e in index.get("_".join(words[k:]), ()) if e in seen}
        named = {e for e in tails if there(e)} or {e for e in named if there(e)} or named
    return sorted({e for e in named if e in seen} or named, key=lambda e: (seen.get(e, 0.0), e))


def _window(state, body):
    """(from, to) in seconds; None when `after` has not happened. A `before` that has not happened bounds nothing: what
    was said was said before it."""
    lo = reports._time_of(state, body["after"], None) if "after" in body else 0.0
    if lo is None:
        return None
    ends = [reports._time_of(state, body.get("before"), None), lo + body["before_s"] if "before_s" in body else None]
    return lo, min([e for e in ends if e is not None], default=math.inf)


def telling(state, body, own=None):
    """Every record that told it: [("report", record) | ("said", utterance) | ("alert", record)] (own: the entity "$id"
    stands for). The verifier asks it which reports a goal rests on."""
    window = _window(state, body)
    if window is None:
        return []
    people = state.get("people") or {}
    to, about = ([own if v == "$id" else v for v in _list(body[key])] for key in ("to", "about"))
    to = set(people) if ANYONE in to else set(to)
    wanted, out = _Wanted(body), []

    def timely(t):
        return _number(t) and window[0] - 1e-9 <= t <= window[1] + 1e-9

    for rec in reports.records_of(state):
        got = set(rec.get("to") or ()) if rec.get("legacy") else {
            pid for pid, entry in (rec.get("delivered") or {}).items() if entry.get("heard") or "read_s" in entry}
        if timely(rec.get("t")) and got & to and _about_record(state, rec, about) and wanted.in_report(rec):
            out.append(("report", rec))
    for entry in speech.utterances(state):
        if timely(entry.get("time_s")) and to & set(entry.get("heard") or ()) and \
                _in_utterance(state, entry.get("text", ""), entry.get("claims") or (), about, wanted):
            out.append(("said", entry))
    for pid in sorted(to & set(people)):
        person = people[pid]
        for issue, rec in sorted((person.get("alerts") or {}).items()):
            if timely(rec.get("time_s")) and rec.get("received") and rec.get("content") and issue in about and \
                    issue not in state["entities"]:             # a household tag ("stove_on") names thing and fault
                out.append(("alert", rec))
        other = [e for e in person.get("heard") or () if e.get("kind") in ("alert", "relay", "call")]
        for entry in other + [e for e in person.get("inbox") or () if e.get("from") == "robot"]:
            text = entry.get("text") or ""
            if timely(entry.get("time_s")) and text and _in_utterance(
                    state, text, speech.parse(text, state, None, to=pid), about, wanted):
                out.append(("said", entry))
    return out


def told(state, body, own=None):
    """The `told` predicate: whether the person heard it, in any of the ways telling() lists."""
    return bool(telling(state, body, own))


# ----------------------------------------------------------------------------------------------------------------
# placed

def _is(record, names):
    return bool(set(names.get("is_a", ())) & ({record.get("type")} | set(record.get("is_a") or ()))) or \
        record.get("category") in names.get("category", ())


def _waste(record):
    """Whether a thing is a place to throw things away (ledger location classes; a loose bag is not one)."""
    from . import ledger
    return bool(ledger.classes_of(record) & {"waste", "compost", "outdoor_waste", "hazardous_waste"}) and \
        not str(record.get("type")).endswith("_bag") and bool(record.get("accepts_items", True))


def _links(state, eid):
    """[(relation, holder id)] from a thing outwards to its room, the robot, a person or a pet."""
    entities, out = state.get("entities") or {}, []
    while eid in entities and len(out) < 40:
        record = entities[eid]
        eid = record.get("location")
        out.append((record.get("relation") or "on", eid))
    return out


def _stands(record):
    """Whether a thing may stand on a floor: furniture, rugs, footwear, and what is tall or broad enough."""
    w, d, h = [float(v) for v in (record.get("size_m") or [0.1, 0.1, 0.1])[:3]]
    return not record.get("portable", True) or record.get("category") == "footwear" or _is(record, STORAGE) or \
        bool(record.get("ground_layer")) or h >= FLOOR_HEIGHT_M or \
        3 * h >= FLOOR_HEIGHT_M and w * d >= FLOOR_AREA_M2 - 1e-9


def _xy(state, eid):
    """(x, y, half width, half depth) in metres of a thing in its room: its own spot on a surface that has one."""
    entities, record = state["entities"], state["entities"][eid]
    w, d = geometry.footprint_m(record)
    holder = entities.get(record.get("location"))
    if holder is None:
        pos = record.get("pos") or (0, 0)
        return float(pos[0]) * CELL_M + w / 2.0, float(pos[1]) * CELL_M + d / 2.0, w / 2.0, d / 2.0
    x, y, hw, hd = _xy(state, record["location"])
    if record.get("spos") is None:
        return x, y, hw, hd             # no spot of its own is recorded: anywhere on the holder
    spot = [float(record["spos"][0]) + w / 2.0, float(record["spos"][1]) + d / 2.0]
    if holder.get("rot", 0) in (90, 270):
        spot.reverse()
    return x - hw + spot[0], y - hd + spot[1], w / 2.0, d / 2.0


def _in_reach(state, eid, pid, links):
    """Within the person's reach: in their hands, or in their room, open to the hand and no further than REACH_M."""
    person, entities = (state.get("people") or {}).get(pid) or {}, state["entities"]
    if links[-1][1] == pid:
        return True
    if not person or links[-1][1] != person.get("location") or len(links) == 1 and not _stands(entities[eid]):
        return False
    if any(entities[h].get("openable") and not entities[h].get("open") for _, h in links[:-1]):
        return False
    x, y, hw, hd = _xy(state, eid)
    px, py = ((float(v) + 0.5) * CELL_M for v in (person.get("pos") or (0, 0))[:2])
    return math.hypot(max(0.0, abs(x - px) - hw), max(0.0, abs(y - py) - hd)) <= REACH_M + 1e-9


def _in_place(state, eid, place):
    entities = state.get("entities") or {}
    links = _links(state, eid)
    if not links or links[-1][1] is None:
        return False
    holders = [entities[h] for _, h in links[:-1]]
    hidden = any(relation in ("under", "behind") for relation, _ in links)
    head, _, arg = place.partition(":")
    if head == "disposed":
        return links[0][0] != "part" and any(       # a liner is part of its can
            _waste(h) and (not arg or h.get("waste_stream") == arg) for h in holders)
    if head == "within":
        return arg in [h for _, h in links] and not hidden
    if hidden or any(_waste(h) for h in holders) or links[-1][1] == "robot":
        return False
    if head == "reach_of":
        return _in_reach(state, eid, arg, links)
    if head == "put_away":
        return any(_is(h, STORAGE) for h in holders)
    if head == "surface":
        # on a table, counter, desk or shelf top, itself or in a box, tray or stack that is, and not shut away
        return bool(holders) and holders[-1].get("surface") is True and links[-2][0] == "on" and not any(
            h.get("category") in NO_SURFACE or h.get("openable") and not h.get("open") for h in holders)
    return root_room(state, eid) == arg and (           # room: with somebody there, or on or in what stands there
        links[-1][1] in (state.get("people") or {}) or any(_stands(r) or r.get("mounted")
                                                           for r in [entities[eid]] + holders))


def placed(state, body, own=None):
    """The `placed` predicate: every listed thing exists and is in one of the places."""
    entities = state.get("entities") or {}
    things = [own if v == "$id" else v for v in _list(body["thing"])]
    return bool(things) and all(t in entities and any(_in_place(state, t, p) for p in body["in"]) for t in things)
